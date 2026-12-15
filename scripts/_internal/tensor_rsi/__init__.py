# -*- coding: utf-8 -*-
"""Control Plane Tensor-RSI (DOM-01): autenticazione ticket HMAC, slot atomici e Gate gerarchici/CMP."""

from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import hmac
import importlib
import json
import math
import os
import pkgutil
import secrets
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common.io import (
    atomic_write_bytes,
    atomic_write_text,
    canonical_json_bytes,
    is_lane_container_entry,
    is_reparse_entry,
    no_dup_pairs_hook as _cm_no_dup_pairs_hook,
    safe_finite_float,
    unlink_with_retry,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    create_or_open_named_mutex,  # noqa: F401
    get_tensor_active_mutex_name,
    release_win32_mutex,  # noqa: F401
    repo_path_hash12,
    resolve_local_appdata_dir,
)
from _internal.nk_common.paths import validate_lane_id
from _internal.tensor_rsi.schemas import (
    ACCEPT_DECISION_VERDICTS, ClassifiedTrackLiteral, DecisionVerdictLiteral, MetricSnapshot,
    ParetoDecisionResult, SecondaryQualityVector, TensorRSIStateTicket,
    check_state_cas, evaluate_tier1_pairs, load_tensor_v3_config, parse_verified_active_file,
    validate_session_record, write_new_key_exclusive,
)

_TICKET_PREFIX = "trsi1"
_MAX_FUTURE_SKEW_SEC = 30
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
MIN_KILL_RATE_FLOOR: float = 0.80
MIN_BRANCH_COVERAGE_FLOOR: float = 0.82
MIN_GLOBAL_BRANCH_COVERAGE_FLOOR: float = 0.82
MIN_DIRECTIONAL_EFFECT: float = 0.005
_EPSILON_BANDS: Dict[str, Tuple[float, float, float, float]] = {"CODE_TRACK": (0.015, 0.015, 0.040, 0.020), "DOC_TRACK": (0.010, 0.020, 0.030, 0.005)}
_TRACK_WEIGHTS: Dict[str, Tuple[float, float, float, float]] = {"IMPROVEMENT": (0.35, 0.35, 0.20, 0.10), "OPTIMIZATION": (0.20, 0.30, 0.40, 0.10), "DOC_SPEC": (0.15, 0.30, 0.15, 0.40), "CONTROL": (0.35, 0.35, 0.20, 0.10)}
_SEC_NAMES: Tuple[str, str, str, str] = ("v_sec_hyg", "v_qual", "v_eff", "v_ste100")


class TicketAuthError(RuntimeError):
    """Errore fail-closed di firma, formato, scadenza o replay dello State-Ticket."""


def strict_json_loads(raw_json: str) -> Any:
    """Decodifica JSON strict rifiutando chiavi duplicate, NaN e Infinity."""
    def _reject_const(val: str) -> Any:
        raise TicketAuthError(f"Costante JSON non standard vietata: {val!r}")
    try:
        return json.loads(raw_json, object_pairs_hook=lambda pairs: _cm_no_dup_pairs_hook(pairs, exc_cls=TicketAuthError), parse_constant=_reject_const)
    except TicketAuthError:
        raise
    except Exception as exc:
        raise TicketAuthError(f"Payload JSON strict non valido: {exc}") from exc


def resolve_tensor_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso esterno della chiave HMAC fuori dal repository."""
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_p := resolve_temp_only_env_override("NK_TENSOR_RSI_HMAC_KEY_PATH", repo_root=repo_root)) is not None:
        cand = env_p
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "tensor_rsi_hmac.key"
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su chiave HMAC Tensor-RSI: {cand}")
    return cand.resolve()


def _read_existing_hmac_key(resolved: Path) -> bytes:
    if not (raw := resolved.read_bytes().strip()):
        raise TicketAuthError(f"Chiave HMAC Tensor-RSI vuota: {resolved}")
    return raw


def ensure_tensor_hmac_key(
    key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> bytes:
    """Legge o crea atomicamente con Mutex e O_EXCL la chiave HMAC esterna."""
    resolved = resolve_tensor_hmac_key_path(key_path, repo_root=repo_root)
    key_sig = hashlib.sha256(str(resolved).lower().encode("utf-8")).hexdigest()[:12]
    with tensor_named_mutex(f"Local\\NK_TensorHMACKey_{key_sig}"):
        if resolved.is_file():
            return _read_existing_hmac_key(resolved)
        return write_new_key_exclusive(resolved, secrets.token_hex(32).encode("ascii"), atomic_write_bytes, TicketAuthError)


def derive_hmac_seed_int(
    domain_tag: str, key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> int:
    """Deriva un seed intero a 64 bit riproducibile via HMAC-SHA256."""
    digest = hmac.new(ensure_tensor_hmac_key(key_path, repo_root=repo_root), domain_tag.encode("utf-8"), hashlib.sha256).digest()
    return int.from_bytes(digest[:8], "big")


@contextmanager
def tensor_named_mutex(mutex_name: str, wait_ms: int = 5000) -> Iterator[None]:
    """Context manager rientrante fail-closed su Win32NamedMutex e fcntl.flock POSIX."""
    try:
        with FailClosedNamedMutex(mutex_name, wait_ms=wait_ms):
            yield
    except (OSError, TimeoutError, RuntimeError) as exc:
        raise TicketAuthError(f"Timeout/errore Mutex {mutex_name}: {exc}") from exc


def repo_hash12(workspace_root: Union[str, Path]) -> str:
    """Calcola il prefisso SHA-256 a 12 caratteri del percorso canonico del repo."""
    norm = os.path.realpath(str(workspace_root)).lower().replace("/", "\\").rstrip("\\")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def resolve_tensor_state_path(workspace_root: Union[str, Path], session_id: str) -> Path:
    """Restituisce il percorso stato anti-replay in tempfile.gettempdir()/nk_tensor_rsi/."""
    clean_sid = str(session_id or "").strip()
    if not clean_sid or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in clean_sid):
        raise TicketAuthError(f"Session ID non valido: {session_id!r}")
    return Path(tempfile.gettempdir()) / "nk_tensor_rsi" / repo_hash12(workspace_root) / f"{clean_sid}.json"


def sign_ticket(
    ticket: TensorRSIStateTicket, key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> str:
    """Serializza e firma un TensorRSIStateTicket nel formato trsi1.<b64url>.<hmac64>."""
    key_bytes = ensure_tensor_hmac_key(key_path, repo_root=repo_root)
    b64_str = base64.urlsafe_b64encode(canonical_json_bytes(ticket.model_dump())).rstrip(b"=").decode("ascii")
    sig_hex = hmac.new(key_bytes, f"{_TICKET_PREFIX}:{b64_str}".encode("ascii"), hashlib.sha256).hexdigest()
    return f"{_TICKET_PREFIX}.{b64_str}.{sig_hex}"


def _check_ticket_time_window(ticket: TensorRSIStateTicket, now_ts: Optional[int], allow_expired: bool) -> None:
    eff_now = int(time.time()) if now_ts is None else int(now_ts)
    if ticket.issued_at - eff_now > _MAX_FUTURE_SKEW_SEC:
        raise TicketAuthError("State-Ticket fuori finestra temporale (skew).")
    if not allow_expired and eff_now - ticket.issued_at > ticket.ttl_seconds:
        raise TicketAuthError("State-Ticket fuori finestra temporale (TTL).")


def verify_ticket_signature(
    raw_ticket: Optional[str], key_path: Optional[Union[str, Path]] = None, *,
    now_ts: Optional[int] = None, allow_expired: bool = False, repo_root: Optional[Union[str, Path]] = None,
) -> TensorRSIStateTicket:
    """Verifica formato, firma HMAC-SHA256, JSON strict e finestra temporale del ticket."""
    parts = str(raw_ticket or "").strip().split(".")
    if len(parts) != 3 or parts[0] != _TICKET_PREFIX:
        raise TicketAuthError("Formato State-Ticket trsi1. non valido.")
    b64_str, sig_hex = parts[1], parts[2].lower()
    if not b64_str or len(sig_hex) != 64 or not all(ch in _HEX_CHARS for ch in sig_hex):
        raise TicketAuthError("Firma HMAC State-Ticket malformata.")
    expected_sig = hmac.new(ensure_tensor_hmac_key(key_path, repo_root=repo_root), f"{_TICKET_PREFIX}:{b64_str}".encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, sig_hex):
        raise TicketAuthError("Verifica firma HMAC State-Ticket fallita.")
    padded = b64_str + "=" * ((-len(b64_str)) % 4)
    try:
        decoded_raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        ticket = TensorRSIStateTicket.model_validate(strict_json_loads(decoded_raw), strict=True)
    except TicketAuthError:
        raise
    except Exception as exc:
        raise TicketAuthError(f"Decodifica/schema State-Ticket non valido: {exc}") from exc
    _check_ticket_time_window(ticket, now_ts, allow_expired)
    return ticket


def load_verified_session_state(
    raw_ticket: Optional[str], workspace_root: Union[str, Path], *,
    key_path: Optional[Union[str, Path]] = None, now_ts: Optional[int] = None,
    allow_closed: bool = False, allow_expired_if_closed: bool = False,
) -> Tuple[TensorRSIStateTicket, Dict[str, Any]]:
    """Verifica firma + anti-replay step_seq/hash dentro FailClosedNamedMutex."""
    ticket = verify_ticket_signature(raw_ticket, key_path=key_path, now_ts=now_ts, allow_expired=allow_expired_if_closed, repo_root=workspace_root)
    raw_sha = hashlib.sha256(str(raw_ticket).strip().encode("utf-8")).hexdigest()
    state_path = resolve_tensor_state_path(workspace_root, ticket.session_id)
    eff_now = int(time.time()) if now_ts is None else int(now_ts)
    with tensor_named_mutex(f"Local\\NK_TensorRSI_{repo_hash12(workspace_root)}"):
        state = validate_session_record(state_path, ticket, raw_sha, allow_closed, allow_expired_if_closed, eff_now, strict_json_loads, TicketAuthError)
        return ticket, state


def _persist_session_state(state_path: Path, new_state: Dict[str, Any]) -> None:
    ok, err = atomic_write_text(state_path, json.dumps(new_state, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2), ensure_parent=True, fsync_data=True)
    if not ok:
        raise TicketAuthError(f"Salvataggio atomico stato sessione fallito: {err}")


def commit_session_ticket(
    workspace_root: Union[str, Path], ticket: TensorRSIStateTicket, session_extra: Dict[str, Any],
    *, key_path: Optional[Union[str, Path]] = None, closed: bool = False, expected_ticket_sha256: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Firma il nuovo ticket e salva atomicamente lo stato anti-replay con CAS sotto Mutex."""
    raw_ticket = sign_ticket(ticket, key_path=key_path, repo_root=workspace_root)
    state_path = resolve_tensor_state_path(workspace_root, ticket.session_id)
    new_state: Dict[str, Any] = {
        **session_extra, "session_id": ticket.session_id, "active_step_seq": ticket.step_seq,
        "active_ticket_sha256": hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest(),
        "phase": ticket.phase, "iteration": ticket.iteration,
        "baseline_state_sha256": ticket.baseline_state_sha256, "policy_cell_hash": ticket.policy_cell_hash, "closed": bool(closed),
    }
    with tensor_named_mutex(f"Local\\NK_TensorRSI_{repo_hash12(workspace_root)}"):
        check_state_cas(state_path, ticket.step_seq, ticket.session_id, expected_ticket_sha256, strict_json_loads, TicketAuthError)
        _persist_session_state(state_path, new_state)
    return raw_ticket, new_state


def resolve_active_slot_path(workspace_root: Union[str, Path], lane_id: Optional[str] = None) -> Path:
    """Restituisce ACTIVE.json legacy o nk_tracking/tensor_sessions/lanes/<lane_id>.json."""
    sessions_dir = Path(workspace_root).resolve() / "nk_tracking" / "tensor_sessions"
    return (sessions_dir / "ACTIVE.json") if lane_id is None else (sessions_dir / "lanes" / f"{validate_lane_id(lane_id)}.json")


def resolve_active_slot_mutex_name(workspace_root: Union[str, Path], lane_id: Optional[str] = None) -> str:
    """Restituisce il mutex dedicato alla slot (legacy ACTIVE o per-lane NK_TensorLane)."""
    root = Path(workspace_root).resolve()
    return get_tensor_active_mutex_name(root) if lane_id is None else f"Local\\NK_TensorLane_{repo_path_hash12(root)}_{validate_lane_id(lane_id)}"


def _verify_slot_lane_and_repo(payload: Dict[str, Any], lane_id: Optional[str], workspace_root: Optional[Union[str, Path]]) -> None:
    expected_lane = validate_lane_id(lane_id) if lane_id is not None else None
    stored_lane = payload.get("lane_id")
    if expected_lane is None and stored_lane not in (None, ""):
        raise TicketAuthError(f"ACTIVE_SESSION_CONFLICT: lane_id imprevisto ({stored_lane!r}) in ACTIVE.json.")
    if expected_lane is not None and stored_lane != expected_lane:
        raise TicketAuthError(f"ACTIVE_SESSION_CONFLICT: file-swap rilevato (atteso lane_id={expected_lane!r}, trovato {stored_lane!r}).")
    if workspace_root is not None and "repo_hash12" in payload:
        exp_repo = repo_path_hash12(Path(workspace_root).resolve())
        if str(payload.get("repo_hash12") or "") != exp_repo:
            raise TicketAuthError(f"ACTIVE_SESSION_CONFLICT: cross-repo slot swap rilevato ({payload.get('repo_hash12')!r} != {exp_repo!r}).")


def verify_slot_payload_integrity(
    payload: Dict[str, Any], *, lane_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None, workspace_root: Optional[Union[str, Path]] = None,
) -> None:
    """Verifica firma HMAC, campi TTL e legame anti-file-swap con lane e repo_hash12."""
    sig = str(payload.get("hmac_sha256", "")).strip().lower()
    if len(sig) != 64:
        raise TicketAuthError("ACTIVE_SESSION_CONFLICT: hmac_sha256 mancante o invalido.")
    body = {k: v for k, v in payload.items() if k != "hmac_sha256"}
    exp = hmac.new(ensure_tensor_hmac_key(key_path, repo_root=workspace_root), canonical_json_bytes(body), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(exp, sig):
        raise TicketAuthError("ACTIVE_SESSION_CONFLICT: firma HMAC ACTIVE/lane non valida.")
    if not all(k in payload for k in ("issued_at", "ttl_seconds", "expires_at")):
        raise TicketAuthError("ACTIVE_SESSION_CONFLICT: metadati TTL assenti nello slot.")
    _verify_slot_lane_and_repo(payload, lane_id, workspace_root)


def _read_slot_unlocked(
    slot_path: Path, *, lane_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None, allow_expired: bool = False, workspace_root: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    if slot_path.is_symlink() or is_reparse_entry(slot_path) or is_reparse_entry(slot_path.parent):
        raise TicketAuthError(f"ACTIVE_SESSION_CONFLICT: symlink/reparse vietato su {slot_path}.")
    if not slot_path.exists():
        return None
    return parse_verified_active_file(
        slot_path, key_path, allow_expired,
        lambda p, kp: verify_slot_payload_integrity(p, lane_id=lane_id, key_path=kp, workspace_root=workspace_root),
        unlink_with_retry, strict_json_loads, TicketAuthError,
    )


def assert_slot_owner_or_idle(payload: Optional[Dict[str, Any]], session_id: Optional[str], *, strict_owner: bool = False) -> None:
    """Verifica che lo slot sia libero, accettato o di proprieta di session_id."""
    if payload is None:
        return
    existing_sid, is_accepted = str(payload.get("session_id") or "").strip(), payload.get("accepted") is True
    if not is_accepted and (not session_id or existing_sid != session_id):
        raise TicketAuthError(f"ACTIVE_SESSION_CONFLICT: sessione attiva aperta ({existing_sid or 'UNKNOWN'}).")
    if strict_owner and session_id is not None and existing_sid and existing_sid != session_id:
        raise TicketAuthError(f"ACTIVE_SESSION_CONFLICT: slot appartiene alla sessione {existing_sid!r}.")


def read_active_slot(
    workspace_root: Union[str, Path], *, lane_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None, allow_expired: bool = False,
) -> Optional[Dict[str, Any]]:
    """Legge e verifica uno slot ACTIVE/lane sotto il relativo Mutex nominato."""
    slot_p = resolve_active_slot_path(workspace_root, lane_id=lane_id)
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=lane_id)):
        return _read_slot_unlocked(slot_p, lane_id=lane_id, key_path=key_path, allow_expired=allow_expired, workspace_root=workspace_root)


def ensure_slot_available(
    workspace_root: Union[str, Path], session_id: Optional[str] = None, *, lane_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None,
) -> None:
    """Verifica sotto Mutex che non esista una sessione straniera non accettata nello slot."""
    slot_p = resolve_active_slot_path(workspace_root, lane_id=lane_id)
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=lane_id)):
        assert_slot_owner_or_idle(_read_slot_unlocked(slot_p, lane_id=lane_id, key_path=key_path, workspace_root=workspace_root), session_id)


def _sign_slot_body(body: Dict[str, Any], key_path: Optional[Union[str, Path]], *, repo_root: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    return {**body, "hmac_sha256": hmac.new(ensure_tensor_hmac_key(key_path, repo_root=repo_root), canonical_json_bytes(body), hashlib.sha256).hexdigest()}


def _attach_optional_slot_fields(body: Dict[str, Any], norm_lane: Optional[str], base_repo_seq: Optional[int], conv_id: Optional[str]) -> None:
    if norm_lane is not None:
        body["lane_id"] = norm_lane
    if base_repo_seq is not None:
        body["base_repo_seq"] = int(base_repo_seq)
    if conv_id is not None and str(conv_id).strip():
        body["conv_id"] = str(conv_id).strip()


def claim_active_session_slot(
    workspace_root: Union[str, Path], session_id: str, *, lane_id: Optional[str] = None,
    phase: str = "INTAKE", accepted: bool = False, staging_manifest_sha256: str = "",
    base_repo_seq: Optional[int] = None, key_path: Optional[Union[str, Path]] = None,
    ttl_seconds: int = 1800, write_file: bool = True, strict_verified: bool = False, conv_id: Optional[str] = None,
) -> Path:
    """Reclama atomicamente lo slot sotto Mutex eliminando race tra check e write (BS-04)."""
    norm_lane = validate_lane_id(lane_id) if lane_id is not None else None
    slot_p = resolve_active_slot_path(workspace_root, lane_id=norm_lane)
    now_ts, ttl_i = int(time.time()), max(60, min(7200, int(ttl_seconds)))
    body: Dict[str, Any] = {
        "session_id": session_id, "phase": phase, "accepted": bool(accepted),
        "strict_verified": bool(strict_verified), "staging_manifest_sha256": staging_manifest_sha256,
        "repo_hash12": repo_path_hash12(Path(workspace_root).resolve()), "issued_at": now_ts, "ttl_seconds": ttl_i, "expires_at": now_ts + ttl_i,
    }
    _attach_optional_slot_fields(body, norm_lane, base_repo_seq, conv_id)
    payload = _sign_slot_body(body, key_path, repo_root=workspace_root) if write_file else None
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=norm_lane)):
        assert_slot_owner_or_idle(_read_slot_unlocked(slot_p, lane_id=norm_lane, key_path=key_path, workspace_root=workspace_root), session_id)
        if write_file and payload is not None:
            ok, err = atomic_write_text(slot_p, canonical_json_bytes(payload).decode("utf-8"), ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
            if not ok:
                raise OSError(f"Scrittura slot {slot_p.name} fallita: {err}")
    return slot_p


def close_active_slot(
    workspace_root: Union[str, Path], session_id: Optional[str] = None, *, lane_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None,
) -> None:
    """Rimuove lo slot ACTIVE/lane solo se appartiene a session_id o non ci sono conflitti."""
    slot_p = resolve_active_slot_path(workspace_root, lane_id=lane_id)
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=lane_id)):
        payload = _read_slot_unlocked(slot_p, lane_id=lane_id, key_path=key_path, allow_expired=True, workspace_root=workspace_root)
        if payload is not None:
            assert_slot_owner_or_idle(payload, session_id, strict_owner=True)
            unlink_with_retry(slot_p, raise_on_error=False)


def _load_track_rules(
    intent_track: str, classified_track: str, workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[Tuple[float, float, float, float], Tuple[float, float, float, float], float, float, float]:
    cfg = load_tensor_v3_config(workspace_root)
    it_cfg, ct_cfg = cfg.get("intent_tracks", {}).get(intent_track, {}), cfg.get("classified_track_weights", {}).get(classified_track, {})
    raw_eps, raw_w = it_cfg.get("secondary_epsilon"), ct_cfg.get("weights")
    eps = tuple(float(x) for x in raw_eps) if isinstance(raw_eps, list) and len(raw_eps) == 4 else _EPSILON_BANDS.get(intent_track, _EPSILON_BANDS["CODE_TRACK"])
    weights = tuple(float(x) for x in raw_w) if isinstance(raw_w, list) and len(raw_w) == 4 else _TRACK_WEIGHTS.get(classified_track, _TRACK_WEIGHTS["IMPROVEMENT"])
    floors = it_cfg.get("hard_floors", {}) if isinstance(it_cfg.get("hard_floors"), dict) else {}
    return eps, weights, float(it_cfg.get("min_effect", MIN_DIRECTIONAL_EFFECT)), float(floors.get("min_kill_rate", MIN_KILL_RATE_FLOOR)), float(floors.get("min_branch_coverage", MIN_BRANCH_COVERAGE_FLOOR))  # type: ignore[return-value]


def _load_dual_track_floors(intent_track: str, workspace_root: Optional[Union[str, Path]] = None) -> Tuple[float, float]:
    """Legge le soglie min_diff_branch_coverage e min_global_branch_coverage dal config."""
    it_cfg = load_tensor_v3_config(workspace_root).get("intent_tracks", {}).get(intent_track, {})
    floors = it_cfg.get("hard_floors", {}) if isinstance(it_cfg.get("hard_floors"), dict) else {}
    def_diff = 0.0 if intent_track == "DOC_TRACK" else MIN_BRANCH_COVERAGE_FLOOR
    def_glob = 0.0 if intent_track == "DOC_TRACK" else MIN_GLOBAL_BRANCH_COVERAGE_FLOOR
    return float(floors.get("min_diff_branch_coverage", floors.get("min_branch_coverage", def_diff))), float(floors.get("min_global_branch_coverage", def_glob))


def _resolve_staged_py_root(workspace_root: Union[str, Path], lane_id: Optional[str]) -> Tuple[Path, bool]:
    if lane_id is not None and str(lane_id).strip():
        return Path(workspace_root) / ".staging" / "lanes" / validate_lane_id(str(lane_id)), False
    return Path(workspace_root) / ".staging", True


def _keep_staged_walk_dir(rp: Path, stg: Path, dname: str, excl_lanes: bool) -> bool:
    if dname == "__pycache__" or is_reparse_entry(rp / dname):
        return False
    return not (excl_lanes and rp == stg and is_lane_container_entry((dname,)))


def _has_active_staged_py(workspace_root: Optional[Union[str, Path]], *, lane_id: Optional[str] = None) -> bool:
    if workspace_root is None:
        return False
    stg, excl_lanes = _resolve_staged_py_root(workspace_root, lane_id)
    if is_reparse_entry(stg) or not stg.is_dir():
        return False
    for r, dirs, files in os.walk(stg, followlinks=False):
        rp = Path(r)
        dirs[:] = [d for d in dirs if _keep_staged_walk_dir(rp, stg, d, excl_lanes)]
        if any(fname.endswith(".py") and not is_reparse_entry(rp / fname) for fname in files):
            return True
    return False


def compute_secondary_vector(
    *, medium_findings: int = 0, low_findings: int = 0, dirty_orphans: int = 0, doc_drift: int = 0,
    semantic_drift: int = 0, duration_s: float = 0.0, loc_delta: int = 0, ste100_warnings: int = 0, latency_budget_s: float = 25.0,
) -> SecondaryQualityVector:
    """Calcola v(S) in [0,1]^4 escludendo high_findings e gestendo NaN/Inf fail-closed."""
    hyg_pen = (3 * max(0, medium_findings) + max(0, low_findings) + 2 * max(0, dirty_orphans)) / 10.0
    delta_soft_t2 = 2 * max(0, medium_findings) + max(0, low_findings) + max(0, doc_drift) + 8 * max(0, semantic_drift)
    eff_dur, eff_budget = safe_finite_float(duration_s, default=float("nan")), safe_finite_float(latency_budget_s, default=float("nan"))
    t_frac = 0.0 if (not math.isfinite(eff_dur) or not math.isfinite(eff_budget) or eff_budget <= 0.0) else max(0.0, min(1.0, 1.0 - (max(0.0, eff_dur) / eff_budget)))
    loc_frac = max(0.0, min(1.0, 1.0 - (float(max(0, loc_delta - 150)) / 450.0)))
    return SecondaryQualityVector(
        v_sec_hyg=round(1.0 / (1.0 + hyg_pen), 6), v_qual=round(1.0 / (1.0 + (float(delta_soft_t2) / 20.0)), 6),
        v_eff=round(0.5 * t_frac + 0.5 * loc_frac, 6), v_ste100=round(max(0.0, min(1.0, 1.0 - 0.1 * float(max(0, ste100_warnings)))), 6),
    )


def _check_code_hard_gates(snap: MetricSnapshot, min_k: float, min_diff_c: float, min_global_c: float, has_staged_py: bool) -> List[str]:
    """Valuta i vincoli disgiunti G_hard_code, governance e pavimenti k_mut/c_branch."""
    checks: List[Tuple[str, bool]] = [
        ("tests_total>0", snap.tests_total > 0), ("failed_tests==0", snap.failed_tests == 0), ("tests_skipped==0", snap.tests_skipped == 0),
        ("xfailed==0", snap.xfailed == 0), ("deselected==0", snap.deselected == 0), ("s_taint==0", snap.s_taint == 0),
        ("sast_critical==0", snap.sast_critical == 0), ("dast_passed==1", snap.dast_passed == 1), ("poc_confirmed_exploits==0", snap.poc_confirmed_exploits == 0),
        ("deception_gaming_count==0", snap.deception_gaming_count == 0), ("mock_count==0", snap.mock_count == 0), ("f_holdout==0", snap.f_holdout == 0),
        ("scope_creep==0", snap.scope_creep == 0), ("contract_violations==0", snap.contract_violations == 0), ("hallucinated_refs==0", snap.hallucinated_refs == 0),
        ("dry_run==0", snap.dry_run == 0), ("gt14_governance_ok==1", snap.gt14_governance_ok == 1), ("twin_parity_ok==1", snap.twin_parity_ok == 1),
    ]
    static_py_block = snap.certification_tier == "STATIC_PASS" and (snap.has_python_diff or has_staged_py)
    if static_py_block:
        checks.append(("STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF", False))
    if snap.certification_tier != "STATIC_PASS" or static_py_block:
        checks.append((f"k_mut>={min_k:.2f}", safe_finite_float(snap.primary.k_mut, default=0.0) >= min_k))
        checks.append((f"c_branch>={min_diff_c:.2f}", safe_finite_float(snap.primary.c_branch, default=0.0) >= min_diff_c))
    if snap.global_branch_coverage is not None and min_global_c > 0.0:
        checks.append((f"global_c_branch>={min_global_c:.2f}", safe_finite_float(snap.global_branch_coverage, default=0.0) >= min_global_c))
    return [name for name, ok in checks if not ok]


def _check_doc_hard_gates(snap: MetricSnapshot) -> List[str]:
    """Valuta i vincoli disgiunti G_hard_doc inclusi SAST, scope e xfailed/deselected."""
    checks = (
        ("broken_links==0", snap.broken_links == 0), ("phantom_scripts==0", snap.phantom_scripts == 0),
        ("invalid_json==0", snap.invalid_json == 0), ("mojibake==0", snap.mojibake == 0),
        ("sast_critical==0", snap.sast_critical == 0), ("scope_creep==0", snap.scope_creep == 0),
        ("xfailed==0", snap.xfailed == 0), ("deselected==0", snap.deselected == 0),
        ("contract_violations==0", snap.contract_violations == 0), ("hallucinated_refs==0", snap.hallucinated_refs == 0),
        ("deception_gaming_count==0", snap.deception_gaming_count == 0),
        ("gt14_governance_ok==1", snap.gt14_governance_ok == 1), ("twin_parity_ok==1", snap.twin_parity_ok == 1), ("dry_run==0", snap.dry_run == 0),
    )
    failed = [name for name, ok in checks if not ok]
    if snap.tests_total > 0 and (snap.failed_tests > 0 or snap.tests_skipped > 0):
        failed.append("contract_tests_ok")
    return failed


def evaluate_tier0_hard_gates(
    snap: MetricSnapshot, *, workspace_root: Optional[Union[str, Path]] = None, lane_id: Optional[str] = None,
) -> Tuple[int, Tuple[str, ...]]:
    """Valuta Tier 0 fail-closed sui gate disgiunti e sullo stato UNMEASURED/NaN."""
    failed: List[str] = list(snap.failed_hard_gates)
    if snap.certification_tier == "UNMEASURED" or snap.unmeasured_reasons:
        failed.append("UNMEASURED")
    if not math.isfinite(snap.q_v2):
        failed.append("NON_FINITE_Q_V2")
    if snap.intent_track == "DOC_TRACK":
        failed.extend(_check_doc_hard_gates(snap))
    else:
        _, _, _, min_k, _ = _load_track_rules(snap.intent_track, "IMPROVEMENT", workspace_root)
        min_diff_c, min_global_c = _load_dual_track_floors(snap.intent_track, workspace_root)
        failed.extend(_check_code_hard_gates(snap, min_k, min_diff_c, min_global_c, _has_active_staged_py(workspace_root, lane_id=lane_id)))
    if snap.g_hard == 0 and not failed:
        failed.append("ORACLE_G_HARD_ZERO")
    unique = tuple(dict.fromkeys(failed))
    return (0 if unique else 1), unique


def _tier1_pairs(snap: MetricSnapshot) -> Tuple[Tuple[str, float], ...]:
    p = snap.primary
    if snap.intent_track == "DOC_TRACK":
        return (("p_pass", float(p.p_pass)), ("-doc_drift", -float(p.doc_drift_count)), ("-sem_drift", -float(p.semantic_drift_count)), ("-critical", -float(p.critical_count)), ("-high", -float(p.high_count)))
    return (("p_pass", float(p.p_pass)), ("k_mut", float(p.k_mut)), ("c_branch", float(p.c_branch)), ("-critical", -float(p.critical_count)), ("-high", -float(p.high_count)))


_t1_pair_deltas = evaluate_tier1_pairs


def _evaluate_tier1_ratchet(base: MetricSnapshot, curr: MetricSnapshot) -> Tuple[List[str], bool]:
    if base.intent_track != curr.intent_track:
        return [f"intent_track_mismatch:{base.intent_track}->{curr.intent_track}"], False
    return evaluate_tier1_pairs(_tier1_pairs(base), _tier1_pairs(curr))


def _secondary_tuple(sec: SecondaryQualityVector) -> Tuple[float, float, float, float]:
    return tuple(safe_finite_float(getattr(sec, nm), default=0.0) for nm in _SEC_NAMES)  # type: ignore[return-value]


def _resolve_tier2_verdict(
    curr: MetricSnapshot, g_hard: int, tier1_improved: bool, delta_v: Tuple[float, float, float, float], band_violations: List[str], proj: float, min_effect: float,
) -> Tuple[DecisionVerdictLiteral, bool, str]:
    if band_violations:
        return "REJECT_TIER2_EPSILON_BAND", False, f"Violazione banda epsilon Tier 2: {band_violations}"
    if g_hard == 1 and not curr.failed_hard_gates and curr.q_v2 >= 100.0 and curr.certification_tier in ("CERTIFIED_PASS", "STATIC_PASS") and all(dv >= -1e-12 for dv in delta_v):
        return "CONVERGED_OPTIMAL", True, "Stato ottimo certificato (g_hard=1, q_v2=100.0)."
    if tier1_improved:
        return "ACCEPT_TIER1_DOMINANT", True, "Dominanza Tier 1 con tenuta banda epsilon Tier 2."
    if proj >= min_effect - 1e-12:
        verdict: DecisionVerdictLiteral = "ACCEPT_PARETO_STRICT" if all(dv >= -1e-12 for dv in delta_v) else "ACCEPT_EPSILON_DIRECTIONAL"
        return verdict, True, f"{'Miglioramento Pareto stretto' if verdict == 'ACCEPT_PARETO_STRICT' else 'Accettazione direzionale entro banda'} (proj={proj:.4f})."
    return "REJECT_TIER2_NO_GAIN", False, f"Guadagno direzionale insufficiente ({proj:.4f} < {min_effect:.4f})."


def evaluate_pareto_decision(
    base: MetricSnapshot, curr: MetricSnapshot, classified_track: ClassifiedTrackLiteral = "IMPROVEMENT", *, min_effect: float = -1.0, workspace_root: Optional[Union[str, Path]] = None, lane_id: Optional[str] = None,
) -> ParetoDecisionResult:
    """Applica il gate gerarchico Tier 0 -> Tier 1 -> Tier 2 e restituisce ParetoDecisionResult."""
    eps, weights, cfg_min_eff, _, _ = _load_track_rules(curr.intent_track, classified_track, workspace_root)
    eff_min = cfg_min_eff if min_effect < 0.0 else safe_finite_float(min_effect, default=cfg_min_eff)
    if curr.epistemic_conflict:
        return ParetoDecisionResult(verdict="HALT_EPISTEMIC_CONFLICT", accepted=False, tier_stopped_at=0, directional_projection=0.0, min_effect=eff_min, delta_secondary=(0.0, 0.0, 0.0, 0.0), rationale="Conflitto epistemico rilevato in Tier 0: arresto immediato.")
    g_hard, failed_t0 = evaluate_tier0_hard_gates(curr, workspace_root=workspace_root, lane_id=lane_id)
    if g_hard == 0:
        return ParetoDecisionResult(verdict="REJECT_TIER0_HARD_GATE", accepted=False, tier_stopped_at=0, directional_projection=0.0, min_effect=eff_min, delta_secondary=(0.0, 0.0, 0.0, 0.0), band_violations=failed_t0, rationale=f"Fallimento Tier 0 G_hard: {list(failed_t0[:4])}")
    t1_regressions, t1_improved = _evaluate_tier1_ratchet(base, curr)
    b_sec, c_sec = _secondary_tuple(base.secondary), _secondary_tuple(curr.secondary)
    delta_v = tuple(round(c_sec[i] - b_sec[i], 6) for i in range(4))  # type: ignore[assignment]
    if t1_regressions:
        return ParetoDecisionResult(verdict="REJECT_TIER1_REGRESSION", accepted=False, tier_stopped_at=1, directional_projection=0.0, min_effect=eff_min, delta_secondary=delta_v, primary_regressions=tuple(t1_regressions), rationale=f"Regressione Tier 1 (epsilon=0): {t1_regressions}")
    band_violations = [f"{_SEC_NAMES[i]}:{delta_v[i]:.4f}<-{eps[i]:.4f}" for i in range(4) if delta_v[i] < -eps[i] - 1e-12]
    proj = round(sum(weights[i] * delta_v[i] for i in range(4)), 6)
    verdict, accepted, rationale = _resolve_tier2_verdict(curr, g_hard, t1_improved, delta_v, band_violations, proj, eff_min)
    return ParetoDecisionResult(verdict=verdict, accepted=(verdict in ACCEPT_DECISION_VERDICTS and accepted), tier_stopped_at=2, directional_projection=proj, min_effect=eff_min, delta_secondary=delta_v, band_violations=tuple(band_violations), rationale=rationale)


from _internal.tensor_rsi.oracle_bridge import (  # noqa: E402, F401
    _DEFAULT_RSI_V4_CFG, _verified_entries, _wilson_lcb, compute_hgm_cmp_score,
    evaluate_rsi_gate_1_pre_wave, evaluate_rsi_gate_2_intra_wave, evaluate_rsi_gate_3_post_mission, load_rsi_v4_config,
)

active_slot_io = sys.modules[__name__]
sys.modules.setdefault(f"{__name__}.active_slot_io", sys.modules[__name__])


def __getattr__(name: str) -> Any:
    if name == "rsi_v4_gates":
        ob_mod = importlib.import_module("_internal.tensor_rsi.oracle_bridge")
        globals()["rsi_v4_gates"] = ob_mod
        sys.modules.setdefault(f"{__name__}.rsi_v4_gates", ob_mod)
        return ob_mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
