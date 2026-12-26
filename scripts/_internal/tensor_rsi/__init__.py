# -*- coding: utf-8 -*-
"""
Control Plane Tensor-RSI (DOM-01): autenticazione ticket HMAC, slot atomici e Gate gerarchici/CMP.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import math
import pkgutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Union

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common.io import (
    atomic_write_text,
    canonical_json_bytes,
    is_reparse_entry,
    safe_finite_float,
    unlink_with_retry,
)
from _internal.nk_common.nvme_storage_guards import (
    create_or_open_named_mutex,  # noqa: F401
    get_tensor_active_mutex_name,
    release_win32_mutex,  # noqa: F401
    repo_path_hash12,
)
from _internal.nk_common.paths import validate_lane_id
from _internal.tensor_rsi.pareto_gates import (  # noqa: F401
    MIN_BRANCH_COVERAGE_FLOOR,
    MIN_DIRECTIONAL_EFFECT,
    MIN_GLOBAL_BRANCH_COVERAGE_FLOOR,
    MIN_KILL_RATE_FLOOR,
    _EPSILON_BANDS,
    _SEC_NAMES,
    _TRACK_WEIGHTS,
    _check_code_hard_gates,
    _check_doc_hard_gates,
    _evaluate_tier1_ratchet,
    _has_active_staged_py,
    _keep_staged_walk_dir,
    _load_dual_track_floors,
    _load_track_rules,
    _resolve_staged_py_root,
    _resolve_tier2_verdict,
    _secondary_tuple,
    _t1_pair_deltas,
    _tier1_pairs,
    evaluate_pareto_decision,
    evaluate_tier0_hard_gates,
)
from _internal.tensor_rsi.schemas import (
    SecondaryQualityVector,
    parse_verified_active_file,
)
from _internal.tensor_rsi.ticket_auth import (  # noqa: F401
    _HEX_CHARS,
    _MAX_FUTURE_SKEW_SEC,
    _TICKET_PREFIX,
    TicketAuthError,
    _check_ticket_time_window,
    _persist_session_state,
    _read_existing_hmac_key,
    commit_session_ticket,
    derive_hmac_seed_int,
    ensure_tensor_hmac_key,
    load_verified_session_state,
    repo_hash12,
    resolve_tensor_hmac_key_path,
    resolve_tensor_state_path,
    sign_ticket,
    strict_json_loads,
    tensor_named_mutex,
    verify_ticket_signature,
)


def resolve_active_slot_path(
    workspace_root: Union[str, Path], lane_id: Optional[str] = None
) -> Path:
    """Restituisce ACTIVE.json legacy o nk_tracking/tensor_sessions/lanes/<lane_id>.json."""
    sessions_dir = Path(workspace_root).resolve() / "nk_tracking" / "tensor_sessions"
    return (
        (sessions_dir / "ACTIVE.json")
        if lane_id is None
        else (sessions_dir / "lanes" / f"{validate_lane_id(lane_id)}.json")
    )


def resolve_active_slot_mutex_name(
    workspace_root: Union[str, Path], lane_id: Optional[str] = None
) -> str:
    """Restituisce il mutex dedicato alla slot (legacy ACTIVE o per-lane NK_TensorLane)."""
    root = Path(workspace_root).resolve()
    return (
        get_tensor_active_mutex_name(root)
        if lane_id is None
        else f"Local\\NK_TensorLane_{repo_path_hash12(root)}_{validate_lane_id(lane_id)}"
    )


def _verify_slot_lane_and_repo(
    payload: Dict[str, Any], lane_id: Optional[str], workspace_root: Optional[Union[str, Path]]
) -> None:
    expected_lane = validate_lane_id(lane_id) if lane_id is not None else None
    stored_lane = payload.get("lane_id")
    if expected_lane is None and stored_lane not in (None, ""):
        raise TicketAuthError(
            f"ACTIVE_SESSION_CONFLICT: lane_id imprevisto ({stored_lane!r}) in ACTIVE.json."
        )
    if expected_lane is not None and stored_lane != expected_lane:
        raise TicketAuthError(
            "ACTIVE_SESSION_CONFLICT: file-swap rilevato "
            f"(atteso lane_id={expected_lane!r}, trovato {stored_lane!r})."
        )
    if workspace_root is not None and "repo_hash12" in payload:
        exp_repo = repo_path_hash12(Path(workspace_root).resolve())
        if str(payload.get("repo_hash12") or "") != exp_repo:
            raise TicketAuthError(
                "ACTIVE_SESSION_CONFLICT: cross-repo slot swap rilevato "
                f"({payload.get('repo_hash12')!r} != {exp_repo!r})."
            )


def verify_slot_payload_integrity(
    payload: Dict[str, Any],
    *,
    lane_id: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> None:
    """Verifica firma HMAC, campi TTL e legame anti-file-swap con lane e repo_hash12."""
    sig = str(payload.get("hmac_sha256", "")).strip().lower()
    if len(sig) != 64:
        raise TicketAuthError("ACTIVE_SESSION_CONFLICT: hmac_sha256 mancante o invalido.")
    body = {k: v for k, v in payload.items() if k != "hmac_sha256"}
    exp = hmac.new(
        ensure_tensor_hmac_key(key_path, repo_root=workspace_root),
        canonical_json_bytes(body),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(exp, sig):
        raise TicketAuthError("ACTIVE_SESSION_CONFLICT: firma HMAC ACTIVE/lane non valida.")
    if not all(k in payload for k in ("issued_at", "ttl_seconds", "expires_at")):
        raise TicketAuthError("ACTIVE_SESSION_CONFLICT: metadati TTL assenti nello slot.")
    _verify_slot_lane_and_repo(payload, lane_id, workspace_root)


def _read_slot_unlocked(
    slot_path: Path,
    *,
    lane_id: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    allow_expired: bool = False,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    if slot_path.is_symlink() or is_reparse_entry(slot_path) or is_reparse_entry(slot_path.parent):
        raise TicketAuthError(f"ACTIVE_SESSION_CONFLICT: symlink/reparse vietato su {slot_path}.")
    if not slot_path.exists():
        return None
    return parse_verified_active_file(
        slot_path,
        key_path,
        allow_expired,
        lambda p, kp: verify_slot_payload_integrity(
            p, lane_id=lane_id, key_path=kp, workspace_root=workspace_root
        ),
        unlink_with_retry,
        strict_json_loads,
        TicketAuthError,
    )


def assert_slot_owner_or_idle(
    payload: Optional[Dict[str, Any]], session_id: Optional[str], *, strict_owner: bool = False
) -> None:
    """Verifica che lo slot sia libero, accettato o di proprieta di session_id."""
    if payload is None:
        return
    existing_sid, is_accepted = (
        str(payload.get("session_id") or "").strip(),
        payload.get("accepted") is True,
    )
    if not is_accepted and (not session_id or existing_sid != session_id):
        raise TicketAuthError(
            f"ACTIVE_SESSION_CONFLICT: sessione attiva aperta ({existing_sid or 'UNKNOWN'})."
        )
    if strict_owner and session_id is not None and existing_sid and existing_sid != session_id:
        raise TicketAuthError(
            f"ACTIVE_SESSION_CONFLICT: slot appartiene alla sessione {existing_sid!r}."
        )


def read_active_slot(
    workspace_root: Union[str, Path],
    *,
    lane_id: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    allow_expired: bool = False,
) -> Optional[Dict[str, Any]]:
    """Legge e verifica uno slot ACTIVE/lane sotto il relativo Mutex nominato."""
    slot_p = resolve_active_slot_path(workspace_root, lane_id=lane_id)
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=lane_id)):
        return _read_slot_unlocked(
            slot_p,
            lane_id=lane_id,
            key_path=key_path,
            allow_expired=allow_expired,
            workspace_root=workspace_root,
        )


def ensure_slot_available(
    workspace_root: Union[str, Path],
    session_id: Optional[str] = None,
    *,
    lane_id: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> None:
    """Verifica sotto Mutex che non esista una sessione straniera non accettata nello slot."""
    slot_p = resolve_active_slot_path(workspace_root, lane_id=lane_id)
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=lane_id)):
        assert_slot_owner_or_idle(
            _read_slot_unlocked(
                slot_p, lane_id=lane_id, key_path=key_path, workspace_root=workspace_root
            ),
            session_id,
        )


def _sign_slot_body(
    body: Dict[str, Any],
    key_path: Optional[Union[str, Path]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    return {
        **body,
        "hmac_sha256": hmac.new(
            ensure_tensor_hmac_key(key_path, repo_root=repo_root),
            canonical_json_bytes(body),
            hashlib.sha256,
        ).hexdigest(),
    }


def _attach_optional_slot_fields(
    body: Dict[str, Any],
    norm_lane: Optional[str],
    base_repo_seq: Optional[int],
    conv_id: Optional[str],
) -> None:
    if norm_lane is not None:
        body["lane_id"] = norm_lane
    if base_repo_seq is not None:
        body["base_repo_seq"] = int(base_repo_seq)
    if conv_id is not None and str(conv_id).strip():
        body["conv_id"] = str(conv_id).strip()


def claim_active_session_slot(
    workspace_root: Union[str, Path],
    session_id: str,
    *,
    lane_id: Optional[str] = None,
    phase: str = "INTAKE",
    accepted: bool = False,
    staging_manifest_sha256: str = "",
    base_repo_seq: Optional[int] = None,
    key_path: Optional[Union[str, Path]] = None,
    ttl_seconds: int = 1800,
    write_file: bool = True,
    strict_verified: bool = False,
    conv_id: Optional[str] = None,
) -> Path:
    """Reclama atomicamente lo slot sotto Mutex eliminando race tra check e write (BS-04)."""
    norm_lane = validate_lane_id(lane_id) if lane_id is not None else None
    slot_p = resolve_active_slot_path(workspace_root, lane_id=norm_lane)
    now_ts, ttl_i = int(time.time()), max(60, min(7200, int(ttl_seconds)))
    body: Dict[str, Any] = {
        "session_id": session_id,
        "phase": phase,
        "accepted": bool(accepted),
        "strict_verified": bool(strict_verified),
        "staging_manifest_sha256": staging_manifest_sha256,
        "repo_hash12": repo_path_hash12(Path(workspace_root).resolve()),
        "issued_at": now_ts,
        "ttl_seconds": ttl_i,
        "expires_at": now_ts + ttl_i,
    }
    _attach_optional_slot_fields(body, norm_lane, base_repo_seq, conv_id)
    payload = _sign_slot_body(body, key_path, repo_root=workspace_root) if write_file else None
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=norm_lane)):
        assert_slot_owner_or_idle(
            _read_slot_unlocked(
                slot_p, lane_id=norm_lane, key_path=key_path, workspace_root=workspace_root
            ),
            session_id,
        )
        if write_file and payload is not None:
            ok, err = atomic_write_text(
                slot_p,
                canonical_json_bytes(payload).decode("utf-8"),
                ensure_parent=True,
                fsync_data=True,
                reparse_check=is_reparse_entry,
            )
            if not ok:
                raise OSError(f"Scrittura slot {slot_p.name} fallita: {err}")
    return slot_p


def close_active_slot(
    workspace_root: Union[str, Path],
    session_id: Optional[str] = None,
    *,
    lane_id: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> None:
    """Rimuove lo slot ACTIVE/lane solo se appartiene a session_id o non ci sono conflitti."""
    slot_p = resolve_active_slot_path(workspace_root, lane_id=lane_id)
    with tensor_named_mutex(resolve_active_slot_mutex_name(workspace_root, lane_id=lane_id)):
        payload = _read_slot_unlocked(
            slot_p,
            lane_id=lane_id,
            key_path=key_path,
            allow_expired=True,
            workspace_root=workspace_root,
        )
        if payload is not None:
            assert_slot_owner_or_idle(payload, session_id, strict_owner=True)
            unlink_with_retry(slot_p, raise_on_error=False)


def compute_secondary_vector(
    *,
    medium_findings: int = 0,
    low_findings: int = 0,
    dirty_orphans: int = 0,
    doc_drift: int = 0,
    semantic_drift: int = 0,
    duration_s: float = 0.0,
    loc_delta: int = 0,
    ste100_warnings: int = 0,
    latency_budget_s: float = 25.0,
) -> SecondaryQualityVector:
    """Calcola v(S) in [0,1]^4 escludendo high_findings e gestendo NaN/Inf fail-closed."""
    hyg_pen = (
        3 * max(0, medium_findings) + max(0, low_findings) + 2 * max(0, dirty_orphans)
    ) / 10.0
    delta_soft_t2 = (
        2 * max(0, medium_findings)
        + max(0, low_findings)
        + max(0, doc_drift)
        + 8 * max(0, semantic_drift)
    )
    eff_dur, eff_budget = (
        safe_finite_float(duration_s, default=float("nan")),
        safe_finite_float(latency_budget_s, default=float("nan")),
    )
    t_frac = (
        0.0
        if (not math.isfinite(eff_dur) or not math.isfinite(eff_budget) or eff_budget <= 0.0)
        else max(0.0, min(1.0, 1.0 - (max(0.0, eff_dur) / eff_budget)))
    )
    loc_frac = max(0.0, min(1.0, 1.0 - (float(max(0, loc_delta - 150)) / 450.0)))
    return SecondaryQualityVector(
        v_sec_hyg=round(1.0 / (1.0 + hyg_pen), 6),
        v_qual=round(1.0 / (1.0 + (float(delta_soft_t2) / 20.0)), 6),
        v_eff=round(0.5 * t_frac + 0.5 * loc_frac, 6),
        v_ste100=round(max(0.0, min(1.0, 1.0 - 0.1 * float(max(0, ste100_warnings)))), 6),
    )


from _internal.tensor_rsi.v4_gates import (  # noqa: E402, F401
    _DEFAULT_RSI_V4_CFG,
    _deterministic_pass_rate,
    evaluate_rsi_gate_1_pre_wave,
    evaluate_rsi_gate_2_intra_wave,
    evaluate_rsi_gate_3_post_mission,
    load_rsi_v4_config,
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
