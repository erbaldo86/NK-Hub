# -*- coding: utf-8 -*-
"""
Guardia sessioni Tensor-RSI attive, Git sync isolato e finalizzazione post-commit per il promoter 2PC.
Modulo: scripts/_internal/win32_2pc_engine/tensor_session_guard.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from _internal.nk_common.lane_paths import extract_lane_id_from_path, validate_lane_id
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_common.staging_manifest import (
    canonical_json_bytes,
    compute_payloads_manifest_sha256,
    compute_staging_manifest_sha256 as _ssot_compute_staging_manifest_sha256,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    safe_finite_float,
)
from _internal.nk_common.win32_mutex import get_tensor_active_mutex_name, repo_path_hash12

from .constants import TwoPhaseCommitError
from .io_and_paths import _unlink_with_retry, _win_long_path
from .mutex import Win32NamedMutex
from .tensor_session_helpers import (  # noqa: F401
    _PROTECTED_PRUNE_DIRS,
    _finalize_promotion_records,
    _is_safe_prunable_dir,
    _prune_deleted_parent_dirs,
    _run_git_sync_under_mutex,
    _try_remove_empty_dir,
    _wait_git_index_unlocked,
    build_namespaced_stash_ref,
    run_git_sync,
)

_MAX_ACTIVE_SKEW_SEC = 30


def resolve_slot_path_for_2pc(root: Path, lane_id: Optional[str] = None) -> Path:
    """Restituisce ACTIVE.json o nk_tracking/tensor_sessions/lanes/<lane_id>.json."""
    sessions_dir = root / "nk_tracking" / "tensor_sessions"
    if lane_id is None:
        return sessions_dir / "ACTIVE.json"
    return sessions_dir / "lanes" / f"{validate_lane_id(lane_id)}.json"


def resolve_slot_mutex_for_2pc(root: Path, lane_id: Optional[str] = None) -> str:
    """Restituisce il mutex della slot Tensor-RSI per 2PC (legacy o per-lane)."""
    if lane_id is None:
        return get_tensor_active_mutex_name(root)
    return f"Local\\NK_TensorLane_{repo_path_hash12(root)}_{validate_lane_id(lane_id)}"


def compute_staging_manifest_sha256(staging_dir: Path, *, exclude_lanes: Optional[bool] = None) -> str:
    """Calcola SHA-256 canonico di staging escludendo lanes/ in modalita legacy."""
    stg = Path(staging_dir)
    if exclude_lanes is None:
        exclude_lanes = extract_lane_id_from_path(stg) is None and stg.name == ".staging"
    try:
        return _ssot_compute_staging_manifest_sha256(
            stg, reject_symlinks=True, exclude_lanes=bool(exclude_lanes)
        )
    except (OSError, ValueError) as exc:
        raise TwoPhaseCommitError(f"Errore calcolo manifest SHA-256 in staging: {exc}") from exc


def _resolve_tensor_hmac_key_path() -> Path:
    """Risolve il percorso esterno della chiave HMAC Tensor-RSI fuori dal repository."""
    env_path = os.environ.get("NK_TENSOR_RSI_HMAC_KEY_PATH", "").strip()
    cand = (
        Path(env_path).expanduser()
        if env_path
        else resolve_local_appdata_dir() / "nk_hub" / "tensor_rsi_hmac.key"
    )
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise TwoPhaseCommitError(f"Reparse point vietato su chiave HMAC Tensor-RSI: {cand}")
    return cand.resolve()


def _read_tensor_hmac_key() -> bytes:
    """Legge la chiave HMAC Tensor-RSI fail-closed se assente, symlink o vuota."""
    key_path = _resolve_tensor_hmac_key_path()
    if key_path.is_symlink() or is_reparse_entry(key_path) or not key_path.is_file():
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: chiave HMAC Tensor-RSI assente ({key_path}).")
    raw = key_path.read_bytes().strip()
    if not raw:
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: chiave HMAC Tensor-RSI vuota ({key_path}).")
    return raw


def _reject_active_json_const(val: str) -> Any:
    """Rifiuta costanti JSON non standard (NaN, Infinity) in ACTIVE.json."""
    raise TwoPhaseCommitError(f"Costante JSON non valida in ACTIVE.json: {val!r}")


def _strict_loads_active_json(raw_text: str, active_path: Path) -> Dict[str, Any]:
    """Decodifica ACTIVE.json in modalita strict rifiutando chiavi duplicate e NaN."""
    try:
        payload = json.loads(
            raw_text,
            object_pairs_hook=lambda pairs: no_dup_pairs_hook(pairs, exc_cls=TwoPhaseCommitError),
            parse_constant=_reject_active_json_const,
        )
    except TwoPhaseCommitError:
        raise
    except (ValueError, UnicodeDecodeError) as exc:
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: ACTIVE.json illeggibile ({active_path}): {exc}") from exc
    if not isinstance(payload, dict):
        raise TwoPhaseCommitError("Promozione 2PC bloccata: ACTIVE.json deve contenere un oggetto JSON.")
    return payload


def _assert_active_path_not_reparse(active_path: Path) -> None:
    """Blocca symlink, junction e reparse point su ACTIVE.json o sua parent prima di exists()."""
    if active_path.is_symlink() or is_reparse_entry(active_path) or is_reparse_entry(active_path.parent):
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: symlink o reparse point rilevato su {active_path}.")


def _verify_active_hmac_and_ttl(payload: Dict[str, Any], *, now_ts: Optional[float] = None) -> None:
    """Verifica firma HMAC-SHA256 canonica e scadenza TTL (expires_at) di ACTIVE.json fail-closed."""
    sig_hex = payload.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        raise TwoPhaseCommitError("Promozione 2PC bloccata: firma hmac_sha256 mancante o non valida in ACTIVE.json.")
    unsigned_body = {k: v for k, v in payload.items() if k != "hmac_sha256"}
    canon_bytes = canonical_json_bytes(unsigned_body, exc_cls=TwoPhaseCommitError)
    expected_sig = hmac.new(_read_tensor_hmac_key(), canon_bytes, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, str(sig_hex).lower()):
        raise TwoPhaseCommitError("Promozione 2PC bloccata: verifica firma HMAC-SHA256 di ACTIVE.json fallita.")

    eff_now = time.time() if now_ts is None else float(now_ts)
    expires_at = safe_finite_float(payload.get("expires_at"), default=-1.0)
    if expires_at <= 0.0:
        raise TwoPhaseCommitError("Promozione 2PC bloccata: campo expires_at mancante o non valido in ACTIVE.json.")
    if eff_now > expires_at:
        raise TwoPhaseCommitError("Promozione 2PC bloccata: sessione Tensor-RSI scaduta (expires_at superato).")
    if "issued_at" in payload:
        issued_at = safe_finite_float(payload.get("issued_at"), default=-1.0)
        if issued_at <= 0.0 or issued_at > eff_now + _MAX_ACTIVE_SKEW_SEC:
            raise TwoPhaseCommitError("Promozione 2PC bloccata: issued_at non valido o nel futuro in ACTIVE.json.")


def _read_active_regular_text(active_path: Path) -> Optional[str]:
    """Verifica symlink/reparse e legge il testo di ACTIVE.json oppure restituisce None se assente."""
    _assert_active_path_not_reparse(active_path)
    active_lp = _win_long_path(active_path)
    if not active_lp.exists():
        return None
    if not active_lp.is_file():
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: ACTIVE.json non e un file regolare ({active_path}).")
    try:
        return active_lp.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: impossibile leggere {active_path}: {exc}") from exc


def _assert_slot_lane_match(payload: Dict[str, Any], lane_id: Optional[str]) -> Optional[str]:
    """Verifica anti-swap lane_id sullo slot attivo restituendo expected_lane normalizzata."""
    expected_lane = validate_lane_id(lane_id) if lane_id is not None else None
    stored_lane = payload.get("lane_id")
    if expected_lane is None and stored_lane not in (None, ""):
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: lane_id imprevisto ({stored_lane!r}) in ACTIVE.json.")
    if expected_lane is not None and stored_lane != expected_lane:
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: lane_id mismatch ({stored_lane!r} != {expected_lane!r}).")
    return expected_lane


def _assert_slot_repo_hash_match(payload: Dict[str, Any], root: Optional[Path]) -> None:
    if root is None or "repo_hash12" not in payload:
        return
    exp_repo = repo_path_hash12(root.resolve())
    if str(payload.get("repo_hash12") or "") != exp_repo:
        raise TwoPhaseCommitError(
            f"Promozione 2PC bloccata: cross-repo slot swap rilevato ({payload.get('repo_hash12')!r} != {exp_repo!r})."
        )


def _validate_active_session_body(
    raw_text: str,
    active_path: Path,
    staging_dir: Path,
    precomputed_sha: Optional[str],
    *,
    lane_id: Optional[str] = None,
    root: Optional[Path] = None,
) -> None:
    """Convalida schema strict, firma HMAC, TTL, anti-swap lane_id/repo_hash12, accepted e SHA-256."""
    payload = _strict_loads_active_json(raw_text, active_path)
    _verify_active_hmac_and_ttl(payload)
    expected_lane = _assert_slot_lane_match(payload, lane_id)
    _assert_slot_repo_hash_match(payload, root)
    if payload.get("accepted") is not True:
        sess_id = payload.get("session_id") or "UNKNOWN"
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: sessione Tensor-RSI '{sess_id}' non approvata (accepted != True).")
    expected_sha = str(payload.get("staging_manifest_sha256") or "").strip().lower()
    actual_sha = (
        precomputed_sha or compute_staging_manifest_sha256(staging_dir, exclude_lanes=(expected_lane is None))
    ).strip().lower()
    if not is_valid_sha256_hex(expected_sha) or not hmac.compare_digest(expected_sha, actual_sha):
        raise TwoPhaseCommitError("Promozione 2PC bloccata: staging_manifest_sha256 in ACTIVE.json diverso dallo staging corrente.")


def _verify_active_inside_mutex(
    active_path: Path, staging_dir: Path, precomputed_sha: Optional[str],
    *, lane_id: Optional[str] = None, root: Optional[Path] = None,
) -> bool:
    """Legge e verifica ACTIVE.json (o lane slot) sotto il lock mutex gia acquisito."""
    raw_text = _read_active_regular_text(active_path)
    if raw_text is None:
        return False
    _validate_active_session_body(raw_text, active_path, staging_dir, precomputed_sha, lane_id=lane_id, root=root)
    return True


def verify_active_tensor_session(
    root: Path, staging_dir: Path, *, precomputed_sha: Optional[str] = None, lane_id: Optional[str] = None
) -> bool:
    """Verifica sotto mutex lo slot Tensor-RSI (reparse, HMAC, TTL, lane_id, accepted, SHA-256)."""
    eff_lane = lane_id if lane_id is not None else extract_lane_id_from_path(staging_dir)
    active_path = resolve_slot_path_for_2pc(root, lane_id=eff_lane)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=eff_lane), timeout_ms=5000, is_path=False):
        return _verify_active_inside_mutex(active_path, staging_dir, precomputed_sha, lane_id=eff_lane, root=root)


def _resolve_payloads_stage_target(
    root: Path, lane_id: Optional[str], staging_dir: Optional[Path]
) -> Tuple[Optional[str], Path]:
    """Risolve (eff_lane, eff_stg) per verifica payload 2PC in memoria."""
    eff_lane = lane_id if lane_id is not None else (extract_lane_id_from_path(staging_dir) if staging_dir else None)
    eff_stg = staging_dir or (root / ".staging" / "lanes" / eff_lane if eff_lane else root / ".staging")
    return eff_lane, eff_stg


def verify_staged_payloads_tensor_session(
    root: Path, payloads_map: Mapping[str, bytes], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> bool:
    """Verifica anti-TOCTOU che i byte caricati in memoria corrispondano a staging_manifest_sha256."""
    eff_lane, eff_stg = _resolve_payloads_stage_target(root, lane_id, staging_dir)
    try:
        in_memory_sha = compute_payloads_manifest_sha256(payloads_map, exclude_lanes=(eff_lane is None))
    except ValueError as exc:
        raise TwoPhaseCommitError(f"Errore calcolo manifest payload in memoria: {exc}") from exc
    return verify_active_tensor_session(root, eff_stg, precomputed_sha=in_memory_sha, lane_id=eff_lane)


def assert_no_active_tensor_session_for_quarantine(root: Path, *, lane_id: Optional[str] = None) -> None:
    """Impedisce a quarantine_staging di cancellare .staging/ mentre esiste uno slot Tensor-RSI aperto."""
    active_path = resolve_slot_path_for_2pc(root, lane_id=lane_id)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=lane_id), timeout_ms=5000, is_path=False):
        _assert_active_path_not_reparse(active_path)
        if _win_long_path(active_path).exists():
            raise TwoPhaseCommitError(
                f"Quarantena staging bloccata: sessione Tensor-RSI aperta in {active_path}; "
                "chiudere o annullare prima la sessione Tensor-RSI."
            )


def close_active_tensor_session_post_commit(root: Path, *, lane_id: Optional[str] = None) -> bool:
    """Rimuove lo slot ACTIVE/lane dopo commit 2PC riuscito evitando stale-lock DoS."""
    active_path = resolve_slot_path_for_2pc(root, lane_id=lane_id)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=lane_id), timeout_ms=5000, is_path=False):
        _assert_active_path_not_reparse(active_path)
        active_lp = _win_long_path(active_path)
        if not active_lp.exists():
            return False
        if not active_lp.is_file():
            raise TwoPhaseCommitError(f"Pulizia post-commit bloccata: {active_path} non e un file regolare.")
        _unlink_with_retry(active_path)
        return True


def _resolve_tensor_nonce_enforce(root: Path, staging_dir: Path, enforce_nonce_replay: bool, *, lane_id: Optional[str] = None) -> bool:
    """Valida la sessione Tensor attiva e restituisce se attivare l'anti-replay nonce."""
    has_active = verify_active_tensor_session(root, staging_dir, lane_id=lane_id)
    return bool(enforce_nonce_replay or has_active)
