# -*- coding: utf-8 -*-
"""
Guardia sessioni Tensor-RSI attive, pruning directory vuote, Git sync e consolidamento post-commit.
Modulo: scripts/_internal/win32_2pc_engine/tensor_session_guard.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES
from _internal.nk_common.command_ledger import compute_live_chain_anchor_sha256
from _internal.nk_common.commit_train_store import append_commit_train_entry, read_commit_train_head, set_commit_train_seqlock
from _internal.nk_common.io import (
    canonical_json_bytes,
    compute_payloads_manifest_sha256,
    compute_staging_manifest_sha256 as _ssot_compute_staging_manifest_sha256,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    safe_finite_float,
)
from _internal.nk_common.lane_registry import release_lane
from _internal.nk_common.nvme_storage_guards import get_tensor_active_mutex_name, repo_path_hash12, resolve_local_appdata_dir
from _internal.nk_common.paths import extract_lane_id_from_path, validate_lane_id

from . import constants as _consts
from .canary_preswap import _cleanup_promoted_staging
from .constants import TwoPhaseCommitError, _atomic_write_bytes, _extract_patch_notes_headers, _is_reparse_point, _unlink_with_retry, _win_long_path
from .governance_auth import record_governance_override_audit, record_session_anchor_commit
from .lock_refreeze import REFREEZABLE_LOCKS, is_explicitly_promoted_lock_coherent, refreeze_impacted_locks_atomic
from .mutex import Win32NamedMutex

_MAX_ACTIVE_SKEW_SEC = 30
_PROTECTED_PRUNE_DIRS = frozenset({
    "", ".", ".agents", ".agents/plugins", ".agents/plugins/nk-gate", ".agents/skills",
    ".agents/agents", "scripts", "tests", "nk_tracking", "nk_tracking/reports_and_briefs", "nk_genome",
})


def resolve_slot_path_for_2pc(root: Path, lane_id: Optional[str] = None) -> Path:
    """Restituisce ACTIVE.json o nk_tracking/tensor_sessions/lanes/<lane_id>.json."""
    sessions_dir = root / "nk_tracking" / "tensor_sessions"
    return (sessions_dir / "ACTIVE.json") if lane_id is None else (sessions_dir / "lanes" / f"{validate_lane_id(lane_id)}.json")


def resolve_slot_mutex_for_2pc(root: Path, lane_id: Optional[str] = None) -> str:
    """Restituisce il mutex della slot Tensor-RSI per 2PC (legacy o per-lane)."""
    return get_tensor_active_mutex_name(root) if lane_id is None else f"Local\\NK_TensorLane_{repo_path_hash12(root)}_{validate_lane_id(lane_id)}"


def compute_staging_manifest_sha256(staging_dir: Path, *, exclude_lanes: Optional[bool] = None) -> str:
    """Calcola SHA-256 canonico di staging escludendo lanes/ in modalita legacy."""
    stg = Path(staging_dir)
    if exclude_lanes is None:
        exclude_lanes = extract_lane_id_from_path(stg) is None and stg.name == ".staging"
    try:
        return _ssot_compute_staging_manifest_sha256(stg, reject_symlinks=True, exclude_lanes=bool(exclude_lanes))
    except (OSError, ValueError) as exc:
        raise TwoPhaseCommitError(f"Errore calcolo manifest SHA-256 in staging: {exc}") from exc


def _resolve_tensor_hmac_key_path(repo_root: Optional[Union[str, Path]] = None) -> Path:
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    env_path = resolve_temp_only_env_override("NK_TENSOR_RSI_HMAC_KEY_PATH", repo_root=repo_root)
    cand = env_path if env_path is not None else (resolve_local_appdata_dir() / "nk_hub" / "tensor_rsi_hmac.key")
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise TwoPhaseCommitError(f"Reparse point vietato su chiave HMAC Tensor-RSI: {cand}")
    return cand.resolve()


def _read_tensor_hmac_key(repo_root: Optional[Union[str, Path]] = None) -> bytes:
    key_path = _resolve_tensor_hmac_key_path(repo_root=repo_root)
    if key_path.is_symlink() or is_reparse_entry(key_path) or not key_path.is_file():
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: chiave HMAC Tensor-RSI assente ({key_path}).")
    raw = key_path.read_bytes().strip()
    if not raw:
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: chiave HMAC Tensor-RSI vuota ({key_path}).")
    return raw


def _reject_active_json_const(val: str) -> Any:
    raise TwoPhaseCommitError(f"Costante JSON non valida in ACTIVE.json: {val!r}")


def _strict_loads_active_json(raw_text: str, active_path: Path) -> Dict[str, Any]:
    try:
        payload = json.loads(raw_text, object_pairs_hook=lambda pairs: no_dup_pairs_hook(pairs, exc_cls=TwoPhaseCommitError), parse_constant=_reject_active_json_const)
    except TwoPhaseCommitError:
        raise
    except (ValueError, UnicodeDecodeError) as exc:
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: ACTIVE.json illeggibile ({active_path}): {exc}") from exc
    if not isinstance(payload, dict):
        raise TwoPhaseCommitError("Promozione 2PC bloccata: ACTIVE.json deve contenere un oggetto JSON.")
    return payload


def _assert_active_path_not_reparse(active_path: Path) -> None:
    if active_path.is_symlink() or is_reparse_entry(active_path) or is_reparse_entry(active_path.parent):
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: symlink o reparse point rilevato su {active_path}.")


def _verify_active_hmac_and_ttl(payload: Dict[str, Any], *, now_ts: Optional[float] = None, root: Optional[Path] = None) -> None:
    sig_hex = payload.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        raise TwoPhaseCommitError("Promozione 2PC bloccata: firma hmac_sha256 mancante o non valida in ACTIVE.json.")
    canon_bytes = canonical_json_bytes({k: v for k, v in payload.items() if k != "hmac_sha256"}, exc_cls=TwoPhaseCommitError)
    if not hmac.compare_digest(hmac.new(_read_tensor_hmac_key(repo_root=root), canon_bytes, hashlib.sha256).hexdigest(), str(sig_hex).lower()):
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
    expected_lane, stored_lane = (validate_lane_id(lane_id) if lane_id is not None else None), payload.get("lane_id")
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
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: cross-repo slot swap rilevato ({payload.get('repo_hash12')!r} != {exp_repo!r}).")


def _validate_active_session_body(
    raw_text: str, active_path: Path, staging_dir: Path, precomputed_sha: Optional[str], *,
    lane_id: Optional[str] = None, root: Optional[Path] = None,
) -> None:
    payload = _strict_loads_active_json(raw_text, active_path)
    _verify_active_hmac_and_ttl(payload, root=root)
    expected_lane = _assert_slot_lane_match(payload, lane_id)
    _assert_slot_repo_hash_match(payload, root)
    if payload.get("accepted") is not True:
        raise TwoPhaseCommitError(f"Promozione 2PC bloccata: sessione Tensor-RSI '{payload.get('session_id') or 'UNKNOWN'}' non approvata (accepted != True).")
    expected_sha = str(payload.get("staging_manifest_sha256") or "").strip().lower()
    actual_sha = (precomputed_sha or compute_staging_manifest_sha256(staging_dir, exclude_lanes=(expected_lane is None))).strip().lower()
    if not is_valid_sha256_hex(expected_sha) or not hmac.compare_digest(expected_sha, actual_sha):
        raise TwoPhaseCommitError("Promozione 2PC bloccata: staging_manifest_sha256 in ACTIVE.json diverso dallo staging corrente.")


def _verify_active_inside_mutex(
    active_path: Path, staging_dir: Path, precomputed_sha: Optional[str], *, lane_id: Optional[str] = None, root: Optional[Path] = None,
) -> bool:
    raw_text = _read_active_regular_text(active_path)
    if raw_text is None:
        return False
    _validate_active_session_body(raw_text, active_path, staging_dir, precomputed_sha, lane_id=lane_id, root=root)
    return True


def verify_active_tensor_session(root: Path, staging_dir: Path, *, precomputed_sha: Optional[str] = None, lane_id: Optional[str] = None) -> bool:
    """Verifica sotto mutex lo slot Tensor-RSI (reparse, HMAC, TTL, lane_id, accepted, SHA-256)."""
    eff_lane = lane_id if lane_id is not None else extract_lane_id_from_path(staging_dir)
    active_path = resolve_slot_path_for_2pc(root, lane_id=eff_lane)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=eff_lane), timeout_ms=5000, is_path=False):
        return _verify_active_inside_mutex(active_path, staging_dir, precomputed_sha, lane_id=eff_lane, root=root)


def _compute_in_memory_manifest_sha(payloads_map: Mapping[str, bytes], exclude_lanes: bool) -> str:
    try:
        return compute_payloads_manifest_sha256(payloads_map, exclude_lanes=exclude_lanes)
    except ValueError as exc:
        raise TwoPhaseCommitError(f"Errore calcolo manifest payload in memoria: {exc}") from exc


def _resolve_payloads_scope(root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> Tuple[Optional[str], Path]:
    eff_lane = lane_id if lane_id is not None else (extract_lane_id_from_path(staging_dir) if staging_dir else None)
    eff_stg = staging_dir or (root / ".staging" / "lanes" / eff_lane if eff_lane else root / ".staging")
    return eff_lane, eff_stg


def verify_staged_payloads_tensor_session(root: Path, payloads_map: Mapping[str, bytes], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> bool:
    """Verifica anti-TOCTOU che i byte caricati in memoria corrispondano a staging_manifest_sha256."""
    eff_lane, eff_stg = _resolve_payloads_scope(root, lane_id, staging_dir)
    return verify_active_tensor_session(root, eff_stg, precomputed_sha=_compute_in_memory_manifest_sha(payloads_map, exclude_lanes=(eff_lane is None)), lane_id=eff_lane)


def assert_no_active_tensor_session_for_quarantine(root: Path, *, lane_id: Optional[str] = None) -> None:
    """Impedisce a quarantine_staging di cancellare .staging/ mentre esiste uno slot Tensor-RSI aperto."""
    active_path = resolve_slot_path_for_2pc(root, lane_id=lane_id)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=lane_id), timeout_ms=5000, is_path=False):
        _assert_active_path_not_reparse(active_path)
        if _win_long_path(active_path).exists():
            raise TwoPhaseCommitError(f"Quarantena staging bloccata: sessione Tensor-RSI aperta in {active_path}; chiudere o annullare prima la sessione Tensor-RSI.")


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
    has_active = verify_active_tensor_session(root, staging_dir, lane_id=lane_id)
    return bool(enforce_nonce_replay or has_active)


def _is_safe_prunable_dir(curr: Path, root: Path, real_root: Path) -> bool:
    if curr == root or curr == real_root or curr.parent == curr:
        return False
    try:
        rel_dir = curr.relative_to(root).as_posix().lower()
    except ValueError:
        return False
    if rel_dir in _PROTECTED_PRUNE_DIRS or _is_reparse_point(curr):
        return False
    real_curr = Path(os.path.realpath(str(curr)))
    return real_curr != real_root and real_root in real_curr.parents


def _try_rmdir_if_empty(curr_lp: Path) -> bool:
    try:
        with os.scandir(curr_lp) as dir_it:
            if next(dir_it, None) is not None:
                return False
        os.rmdir(curr_lp)
        return True
    except OSError:
        return False


def _prune_single_parent_chain(start_parent: Path, root: Path, real_root: Path) -> None:
    curr = start_parent
    while _is_safe_prunable_dir(curr, root, real_root):
        curr_lp = _win_long_path(curr)
        if not curr_lp.exists():
            curr = curr.parent
            continue
        if not curr_lp.is_dir() or _is_reparse_point(curr_lp) or not _try_rmdir_if_empty(curr_lp):
            break
        curr = curr.parent


def _prune_deleted_parent_dirs(deleted_parents: List[Path], root: Path, real_root: Path) -> None:
    for start_parent in sorted(set(deleted_parents), key=lambda p: len(p.parts), reverse=True):
        _prune_single_parent_chain(start_parent, root, real_root)


def build_namespaced_stash_ref(lane_id: Optional[str] = None) -> str:
    """Genera un riferimento stash isolato per lane e UUID senza collisioni parallele."""
    return f"nk_2pc_{validate_lane_id(lane_id) if lane_id else 'legacy'}_{uuid.uuid4().hex[:8]}"


def _wait_git_index_unlocked(root: Path, max_wait_s: float = 2.0) -> bool:
    idx_lock, deadline = root / ".git" / "index.lock", time.monotonic() + max_wait_s
    while idx_lock.exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _run_git_sync_under_mutex(git_exe: str, root: Path, committed: List[Dict[str, Any]], deleted: List[str]) -> bool:
    import subprocess

    with Win32NamedMutex(f"Local\\NK_GitSync_{repo_path_hash12(root)}", timeout_ms=10000, is_path=False):
        if (root / ".git").exists() and not _wait_git_index_unlocked(root):
            return False
        files_to_sync = [c["relative_path"] for c in committed]
        ok = subprocess.run([git_exe, "add", "--"] + files_to_sync, cwd=str(root), capture_output=True, text=True, check=False, timeout=15.0).returncode == 0 if files_to_sync else True
        if deleted:
            rm_rc = subprocess.run([git_exe, "rm", "--cached", "--ignore-unmatch", "--"] + deleted, cwd=str(root), capture_output=True, text=True, check=False, timeout=15.0).returncode
            ok = ok and (rm_rc == 0)
        return ok


def run_git_sync(root: Path, committed: List[Dict[str, Any]], deleted: List[str]) -> bool:
    """Esegue git add e git rm --cached sotto mutex dedicati rispettando .git/index.lock."""
    import shutil

    git_exe = shutil.which("git")
    if not git_exe:
        print("[WARN] Eseguibile 'git' non trovato nel PATH; sincronizzazione Git saltata.", file=sys.stderr)
        return False
    try:
        return _run_git_sync_under_mutex(git_exe, root, committed, deleted)
    except Exception:
        return False


def _extract_anchor_from_patch_notes(pn_path: Path) -> Optional[str]:
    try:
        if not (pn_path.is_file() and not _is_reparse_point(pn_path)):
            return None
        for line in pn_path.read_text(encoding="utf-8", errors="replace")[:2048].splitlines():
            if line.strip().startswith("milestone_anchor_id:"):
                val = line.split(":", 1)[1].strip().strip("\"'")
                return val if (val and val not in PLACEHOLDER_MILESTONES) else None
    except OSError:
        pass
    return None


def _resolve_promotion_milestone(root: Path, milestone: Optional[str]) -> str:
    clean = str(milestone or "").strip()
    if clean and clean not in PLACEHOLDER_MILESTONES:
        return clean
    return _extract_anchor_from_patch_notes(root / "nk_genome" / "PATCH_NOTES.md") or DEFAULT_MILESTONE_ID


def _finalize_promotion_records(
    root: Path, milestone: Optional[str], committed: List[Dict[str, Any]], deleted: List[str],
    overridden_paths: List[str], governance_override_reason: Optional[str], git_sync: bool,
) -> bool:
    eff_ms = _resolve_promotion_milestone(root, milestone)
    if ((root / "nk_tracking").is_dir() or milestone) and (committed or deleted or milestone):
        _consts._get_facade_attr("record_session_anchor_commit", record_session_anchor_commit)(root, eff_ms, committed, deleted)
    if overridden_paths:
        _consts._get_facade_attr("record_governance_override_audit", record_governance_override_audit)(root, eff_ms, str(governance_override_reason or ""), overridden_paths)
    return run_git_sync(root, committed, deleted) if git_sync else False


def _find_patch_notes_insert_index(lines: List[str]) -> int:
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                start_idx = idx + 1
                break
    for idx in range(start_idx, len(lines)):
        if lines[idx].lstrip().startswith("## "):
            return idx
    insert_at = start_idx
    while insert_at < len(lines) and (not lines[insert_at].strip() or lines[insert_at].strip().startswith(("# ", ">", "---"))):
        insert_at += 1
    return insert_at


def _collect_changelog_blocks(fragments: List[Path], existing_headers: set[str]) -> Tuple[List[str], List[str]]:
    new_blocks, consumed = [], []
    for frag in fragments:
        consumed.append(frag.name)
        if not (raw_frag := _win_long_path(frag).read_bytes().decode("utf-8-sig", errors="replace").strip()):
            continue
        frag_headers = _extract_patch_notes_headers(raw_frag)
        if frag_headers and all(h in existing_headers for h in frag_headers):
            continue
        new_blocks.append(raw_frag)
        existing_headers.update(frag_headers)
    return new_blocks, consumed


def materialize_changelog_fragments(root: Path, *, milestone: Optional[str] = None) -> List[str]:
    """Unisce atomicamente i frammenti changelog.d/*.md in PATCH_NOTES.md senza perderne lo storico."""
    _ = milestone
    res_root = Path(root).resolve()
    fragments = sorted(p for fdir in (res_root / "nk_genome" / "changelog.d", res_root / "changelog.d") if fdir.is_dir() for p in fdir.glob("*.md") if p.is_file())
    if not fragments:
        return []
    gen_pn = res_root / "nk_genome" / "PATCH_NOTES.md"
    pn_path = gen_pn if gen_pn.is_file() else (res_root / "PATCH_NOTES.md")
    existing_txt = _win_long_path(pn_path).read_bytes().decode("utf-8-sig", errors="replace") if pn_path.is_file() else "# Patch Notes\n\n"
    new_blocks, consumed = _collect_changelog_blocks(fragments, set(_extract_patch_notes_headers(existing_txt)))
    if new_blocks:
        lines = existing_txt.splitlines(keepends=True)
        insert_at = _find_patch_notes_insert_index(lines)
        head_part, tail_part = "".join(lines[:insert_at]).rstrip("\r\n"), "".join(lines[insert_at:]).lstrip("\r\n")
        merged = (f"{head_part}\n\n{'\n\n'.join(new_blocks)}\n\n{tail_part}" if head_part else f"{'\n\n'.join(new_blocks)}\n\n{tail_part}").rstrip() + "\n"
        _atomic_write_bytes(pn_path, merged.encode("utf-8"))
    for frag in fragments:
        _unlink_with_retry(frag)
    return consumed


def _is_idempotent_baseline_replay(bl_path: Path, batch_id: str) -> bool:
    if not batch_id or is_reparse_entry(bl_path) or not bl_path.is_file():
        return False
    try:
        data = json.loads(_win_long_path(bl_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    history = data.get("history") if isinstance(data, dict) else None
    return isinstance(history, list) and bool(history) and isinstance(history[-1], dict) and f"[batch:{batch_id}]" in str(history[-1].get("reason") or "")


def _apply_baseline_cas_update(
    res_root: Path, batch_id: str, milestone: Optional[str],
    baseline_metrics_update: Optional[Dict[str, Any]], expected_baseline_sha256: Optional[str],
) -> None:
    if baseline_metrics_update is None:
        return
    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics

    bl_path = res_root / "nk_tracking" / "quality_baseline.json"
    base_reason = str(milestone or "2PC_PROMOTE").strip() or "2PC_PROMOTE"
    reason = f"{base_reason} [batch:{batch_id}]" if batch_id else base_reason
    upd = update_baseline_metrics(str(bl_path), baseline_metrics_update, reason=reason, expected_baseline_sha256=expected_baseline_sha256)
    is_cas = upd.get("error_code") == "BASELINE_CAS_CONFLICT" or "BASELINE_CAS_CONFLICT" in str(upd.get("message") or "")
    if upd.get("verdict") != "PASS" and not (is_cas and _is_idempotent_baseline_replay(bl_path, batch_id)):
        raise TwoPhaseCommitError(f"Aggiornamento CAS quality_baseline fallito: {upd.get('message') or upd}")


def _clear_seqlock_if_active(res_root: Path, head: Dict[str, Any], key_path: Optional[Union[str, Path]]) -> None:
    sl_seq = head.get("seqlock_seq")
    if bool(head.get("seqlock_writing")) or (isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1):
        set_commit_train_seqlock(res_root, writing=False, key_path=key_path)


def _record_baseline_and_train(
    res_root: Path, *, batch_id: str, lane_id: Optional[str], milestone: Optional[str],
    committed_files: Sequence[str], deleted_files: Sequence[str], staging_manifest_sha256: str,
    baseline_metrics_update: Optional[Dict[str, Any]], expected_baseline_sha256: Optional[str],
    key_path: Optional[Union[str, Path]],
) -> Tuple[int, str, str]:
    head = read_commit_train_head(res_root, key_path=key_path)
    already_committed = bool(batch_id) and str(head.get("last_batch_id") or head.get("batch_id") or "") == str(batch_id)
    if not already_committed:
        _apply_baseline_cas_update(res_root, batch_id, milestone, baseline_metrics_update, expected_baseline_sha256)
    anchor_sha = compute_live_chain_anchor_sha256(res_root)
    if already_committed:
        _clear_seqlock_if_active(res_root, head, key_path)
        return int(head.get("seq", 0)), str(head.get("last_record_hash") or head.get("record_hash") or ""), anchor_sha
    entry, _ = append_commit_train_entry(res_root, batch_id=batch_id, lane_id=lane_id or "legacy", milestone=milestone or "2PC_PROMOTE", committed_files=list(committed_files), deleted_files=list(deleted_files), staging_manifest_sha256=staging_manifest_sha256, chain_anchor_sha256=anchor_sha, key_path=key_path)
    return int(entry["seq"]), str(entry["record_hash"]), anchor_sha


def _collect_skip_refreeze_locks(
    res_root: Path, pre_refrozen_locks: Sequence[str], committed_files: Sequence[str], deleted_files: Sequence[str],
) -> Tuple[List[str], List[str]]:
    already = [str(lk) for lk in pre_refrozen_locks if str(lk)]
    preserved = [lk for lk in REFREEZABLE_LOCKS if lk not in already and is_explicitly_promoted_lock_coherent(res_root, lk, committed_files, deleted_files)]
    return already, list(dict.fromkeys([*already, *preserved]))


def consolidate_post_commit(
    root: Path, *, batch_id: str, lane_id: Optional[str], milestone: Optional[str],
    committed_files: Sequence[str], deleted_files: Sequence[str], staging_manifest_sha256: str,
    baseline_metrics_update: Optional[Dict[str, Any]] = None, expected_baseline_sha256: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None, pre_lock_valid: bool = True, has_valid_gov_token: bool = False,
    attested_tier_b: bool = False, attested_tier_c: bool = False, refreeze_locks: bool = True,
    pre_refrozen_locks: Sequence[str] = (),
) -> Dict[str, Any]:
    """Esegue refreeze dei soli lock non co-swappati, CAS baseline e Commit Train PRIMA di changelog, poi chiude la lane."""
    res_root = Path(root).resolve()
    already_refrozen, skip_all = _collect_skip_refreeze_locks(res_root, pre_refrozen_locks, committed_files, deleted_files)
    extra_refrozen = refreeze_impacted_locks_atomic(res_root, committed_files, deleted_files, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, skip_locks=skip_all) if refreeze_locks else []
    committed_seq, record_hash, anchor_sha = _record_baseline_and_train(res_root, batch_id=batch_id, lane_id=lane_id, milestone=milestone, committed_files=committed_files, deleted_files=deleted_files, staging_manifest_sha256=staging_manifest_sha256, baseline_metrics_update=baseline_metrics_update, expected_baseline_sha256=expected_baseline_sha256, key_path=key_path)
    frags = materialize_changelog_fragments(res_root, milestone=milestone)
    close_active_tensor_session_post_commit(res_root, lane_id=lane_id)
    if lane_id is not None:
        release_lane(res_root, lane_id, conv_id=None, force=True)
    return {"committed_seq": committed_seq, "record_hash": record_hash, "materialized_fragments": frags, "chain_anchor_sha256": anchor_sha, "refrozen_locks": sorted(set(already_refrozen) | set(extra_refrozen))}


def _resolve_confined_stg_file(stg_dir: Path, real_stg: Path, raw_rel: Any) -> Optional[Path]:
    rel_p = Path(str(raw_rel))
    if rel_p.is_absolute() or ".." in rel_p.parts:
        return None
    cur = stg_dir
    if any(_is_reparse_point(cur := cur / part) for part in rel_p.parts):
        return None
    cand = cur.resolve()
    return cand if (not _is_reparse_point(cand) and real_stg in Path(os.path.realpath(str(cand))).parents) else None


def _cleanup_roll_forward_staging(meta: Dict[str, Any], root: Path) -> None:
    if not meta.get("cleanup_staging") or not meta.get("staging_dir"):
        return
    stg_dir = Path(str(meta["staging_dir"]))
    if _is_reparse_point(stg_dir) or _is_reparse_point(stg_dir.parent):
        return
    real_root, real_stg = Path(os.path.realpath(str(root))), Path(os.path.realpath(str(stg_dir)))
    if real_stg == real_root or real_root not in real_stg.parents or not stg_dir.is_dir():
        return
    rel_parts = real_stg.relative_to(real_root).parts
    if not (rel_parts and rel_parts[0].lower() == ".staging"):
        return
    promoted = [cand for raw_rel in meta.get("staging_files_rel", ()) if (cand := _resolve_confined_stg_file(stg_dir, real_stg, raw_rel)) is not None]
    del_man = stg_dir / ".deleted_files.json"
    _consts._get_facade_attr("_cleanup_promoted_staging", _cleanup_promoted_staging)(staging_dir=stg_dir, promoted_files=promoted, deleted_manifest=(del_man if (not _is_reparse_point(del_man) and del_man.exists()) else None))


def _roll_forward_committed_batch(manifest: Dict[str, Any], root: Path, ct_key: Optional[Union[str, Path]]) -> None:
    raw_meta, raw_lane = manifest.get("metadata"), manifest.get("lane_id")
    meta: Dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    norm_lane = None if raw_lane in (None, "", "legacy") else str(raw_lane)
    if meta.get("post_consolidate") is True:
        consolidate_post_commit(root, batch_id=str(manifest.get("batch_id") or ""), lane_id=norm_lane, milestone=manifest.get("milestone"), committed_files=list(meta.get("committed_files", ())), deleted_files=list(meta.get("deleted_files", ())), staging_manifest_sha256=str(meta.get("staging_manifest_sha256") or ("0" * 64)), baseline_metrics_update=meta.get("baseline_metrics_update"), expected_baseline_sha256=meta.get("expected_baseline_sha256"), key_path=ct_key, pre_lock_valid=bool(meta.get("pre_lock_valid", True)), has_valid_gov_token=bool(meta.get("has_valid_gov_token", False)), attested_tier_b=bool(meta.get("attested_tier_b", False)), attested_tier_c=bool(meta.get("attested_tier_c", False)), pre_refrozen_locks=list(meta.get("co_swapped_locks", ())))
    else:
        close_active_tensor_session_post_commit(Path(root).resolve(), lane_id=norm_lane)
    _cleanup_roll_forward_staging(meta, root)
