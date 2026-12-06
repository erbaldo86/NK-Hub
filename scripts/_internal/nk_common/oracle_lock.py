# -*- coding: utf-8 -*-
"""Helper stdlib per snapshot, lock fail-closed e verifica SHA-256 di oracle_lock.json."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir  # noqa: F401
from _internal.nk_common.oracle_lock_helpers import (  # noqa: F401
    _GOV_LOCK_HMAC_DOMAIN,
    _GOV_LOCK_KEY_MUTEX,
    _LF_SHA256_CACHE,
    _LF_SHA256_CACHE_LOCK,
    _LF_SHA256_CACHE_MAX,
    _SCAN_IGNORED_NAMES,
    _SCAN_IGNORED_PARTS,
    _SCAN_IGNORED_SUFFIXES,
    _assert_non_reparse_dir,
    _is_strict_hmac_required,
    _lookup_lf_cache,
    _store_lf_cache,
    clear_lf_sha256_cache,
    compute_combined_sha256,
    compute_governance_lock_hmac,
    compute_lf_sha256,
    compute_lf_sha256_bytes,
    ensure_governance_lock_hmac_key,
    has_oracle_sibling_scope,
    resolve_governance_lock_hmac_key_path,
    scan_directory_lf_hashes,
    sha256_eol_matches,
    verify_governance_lock_hmac,
)
from _internal.nk_common.report_signing import _read_report_key_bytes
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex  # noqa: F401
from _internal.nk_common.win32_mutex import (
    create_or_open_named_mutex,
    get_named_mutex_name,
    release_win32_mutex,  # noqa: F401
)


def _lock_mutex(target_root: Path) -> FailClosedNamedMutex:
    return FailClosedNamedMutex(get_named_mutex_name(target_root.resolve(), "Local\\NK_OracleLock", chars=12), wait_ms=5000)


def _acquire_lock_mutex_state(target_root: Path) -> Tuple[Optional[int], bool, Optional[str]]:
    """Acquisisce il Named Mutex Win32 per oracle_lock.json (compatibilita nk_transcript_tools)."""
    if sys.platform != "win32":
        return None, True, None
    handle, acquired, err = create_or_open_named_mutex(get_named_mutex_name(target_root.resolve(), "Local\\NK_OracleLock", chars=12), wait_ms=5000)
    return handle, bool(acquired), err


def _collect_sibling_hashes(
    resolved_target: Path, saved_files: Dict[str, Any], live_map: Dict[str, str]
) -> List[str]:
    escape_errors: List[str] = []
    bound_root = resolved_target.parent.resolve()
    for raw_rel in saved_files:
        rel_str = str(raw_rel).replace("\\", "/")
        if not rel_str.startswith("../"):
            continue
        ext_raw = resolved_target / rel_str
        if is_reparse_entry(ext_raw):
            escape_errors.append(f"reparse:{rel_str}")
            continue
        ext_cand = ext_raw.resolve()
        if ext_cand != bound_root and bound_root not in ext_cand.parents:
            escape_errors.append(f"escaped:{rel_str}")
            continue
        if ext_cand.is_file():
            live_map[str(raw_rel)] = compute_lf_sha256(ext_cand)
    return escape_errors


def _collect_live_hash_map(
    resolved_target: Path, saved_files: Dict[str, Any], current_map: Optional[Dict[str, str]],
) -> Tuple[Dict[str, str], List[str]]:
    """Costruisce la mappa live corrente rilevando file aggiunti, reparse e sibling ../."""
    if current_map is not None:
        return dict(current_map), []
    if is_reparse_entry(resolved_target):
        return {}, [f"reparse:{resolved_target.name}"]
    if resolved_target.is_file():
        return {resolved_target.name: compute_lf_sha256(resolved_target)}, []
    try:
        live_map = scan_directory_lf_hashes(resolved_target)
    except ValueError as exc:
        return {}, [str(exc)]
    return live_map, _collect_sibling_hashes(resolved_target, saved_files, live_map)


def _resolve_safe_entry_path(
    resolved_target: Path, parent_bound: Path, rel: Any
) -> Tuple[Optional[Path], Optional[str]]:
    if resolved_target.is_file():
        return resolved_target, None
    rel_str = str(rel).replace("\\", "/")
    cand_raw = resolved_target / rel_str
    cand_path = cand_raw.resolve()
    bound = parent_bound if rel_str.startswith("../") else resolved_target
    if cand_path != bound and bound not in cand_path.parents:
        return None, f"escaped:{rel}"
    if is_reparse_entry(cand_raw) or is_reparse_entry(cand_path):
        return None, f"reparse:{rel}"
    return cand_path, None


def _check_saved_oracle_entry(
    rel: Any, old_sha: Any, resolved_target: Path, parent_bound: Path,
    live_map: Dict[str, str], effective_map: Dict[str, str], mismatches: List[str],
) -> None:
    if not is_valid_sha256_hex(old_sha):
        mismatches.append(f"invalid_digest:{rel}")
        return
    cand_path, err_tag = _resolve_safe_entry_path(resolved_target, parent_bound, rel)
    if err_tag is not None or cand_path is None:
        mismatches.append(err_tag or f"escaped:{rel}")
        return
    cur_sha = live_map.get(rel)
    if cur_sha is None:
        mismatches.append(f"deleted:{rel}")
    elif cur_sha.lower() != str(old_sha).lower():
        if sha256_eol_matches(cand_path, str(old_sha)):
            effective_map[rel] = str(old_sha)
        else:
            mismatches.append(f"modified:{rel}")


def _validate_oracle_entries_and_combined(
    resolved_target: Path, saved: Dict[str, Any], saved_files: Dict[str, Any],
    live_map: Dict[str, str], mismatches: List[str],
) -> bool:
    """Confronta digest per ogni voce salvata, aggiunte inattese e combined_sha256."""
    effective_map = dict(live_map)
    saved_combined = saved.get("combined_sha256")
    if not is_valid_sha256_hex(saved_combined):
        mismatches.append("invalid_combined_sha256")
    parent_bound = resolved_target.parent.resolve()
    for rel, old_sha in saved_files.items():
        _check_saved_oracle_entry(rel, old_sha, resolved_target, parent_bound, live_map, effective_map, mismatches)
    for rel in live_map:
        if rel not in saved_files:
            mismatches.append(f"added:{rel}")
    combined_eff = compute_combined_sha256(effective_map)
    return isinstance(saved_combined, str) and combined_eff != saved_combined.lower()


def _check_gov_lock_hmac_mismatch(
    lock_path: Path, saved: Dict[str, Any], mismatches: List[str],
    *, require_hmac: bool = False,
) -> None:
    strict_req = _is_strict_hmac_required(saved, None, require_hmac)
    if not (lock_path.name.lower() == "governance_lock.json" or strict_req or "hmac_sha256" in saved):
        return
    hmac_ok, hmac_reason = verify_governance_lock_hmac(saved, require_hmac=strict_req)
    if not hmac_ok:
        mismatches.append(f"governance_lock_hmac:{hmac_reason}")


def _verify_oracle_lock_unlocked(
    lock_path: Path, resolved_target: Path, current_map: Optional[Dict[str, str]],
    *, require_hmac: bool = False,
) -> Dict[str, Any]:
    """Legge e verifica oracle_lock.json assumendo mutex Local\\NK_OracleLock gia' acquisito."""
    if is_reparse_entry(lock_path) or not lock_path.is_file():
        return {"status": "FAIL: oracle_lock missing", "passed": False, "mismatches": ["Lock file not found"]}
    try:
        saved = json.loads(lock_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"status": "FAIL: oracle_lock corrupt", "passed": False, "mismatches": [f"Corrupt lock file: {exc}"]}
    if not isinstance(saved, dict) or not isinstance(saved.get("files"), dict):
        return {"status": "FAIL: oracle_lock invalid", "passed": False, "mismatches": ["Invalid lock schema"]}
    saved_files: Dict[str, Any] = saved["files"]
    if not saved_files:
        return {"status": "FAIL: oracle_lock empty", "passed": False, "mismatches": ["Empty oracle_lock files map"]}
    live_map, mismatches = _collect_live_hash_map(resolved_target, saved_files, current_map)
    combined_mismatch = _validate_oracle_entries_and_combined(resolved_target, saved, saved_files, live_map, mismatches)
    _check_gov_lock_hmac_mismatch(lock_path, saved, mismatches, require_hmac=require_hmac)
    if mismatches or combined_mismatch:
        return {"status": "FAIL: oracle_lock mismatch", "passed": False, "mismatches": mismatches or ["combined_sha256_mismatch"]}
    return {"status": "VERIFIED", "passed": True, "files_count": len(live_map), "mismatches": []}


def _run_under_oracle_mutex(
    resolved_target: Path, action_fn: Callable[[], Dict[str, Any]], *, verify_mode: bool
) -> Dict[str, Any]:
    try:
        with _lock_mutex(resolved_target):
            return action_fn()
    except (TimeoutError, OSError) as exc:
        if verify_mode:
            return {"status": "FAIL: oracle_lock mutex", "passed": False, "mismatches": [f"mutex_acquire_failed:{exc}"]}
        return {"status": "ERROR", "passed": False, "error": f"mutex_acquire_failed:{exc}"}


def _is_commit_train_seqlock_writing(repo_root: Path) -> bool:
    """True se il Commit Train di repo_root riporta seqlock_writing=True."""
    try:
        from _internal.nk_common.commit_train_store import has_commit_train_store, read_commit_train_head

        if not has_commit_train_store(repo_root):
            return False
        head = read_commit_train_head(repo_root, verify_hmac=False)
        sl_seq = head.get("seqlock_seq")
        return bool(head.get("seqlock_writing")) or (
            isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1
        )
    except (OSError, ValueError, TypeError, TimeoutError):
        return False


def _should_retry_seqlock(
    attempt: int, current_map: Optional[Dict[str, str]], repo_root: Optional[Path],
) -> bool:
    return attempt < 3 and current_map is None and repo_root is not None and _is_commit_train_seqlock_writing(repo_root)


def _verify_oracle_lock_with_seqlock_retry(
    lock_path: Path, resolved_target: Path, current_map: Optional[Dict[str, str]],
    *, require_hmac: bool = False,
) -> Dict[str, Any]:
    repo_root = lock_path.parent.parent if lock_path.parent.name == "nk_tracking" else None
    res: Dict[str, Any] = {"status": "FAIL: oracle_lock", "passed": False, "mismatches": []}
    for attempt in range(4):
        if _should_retry_seqlock(attempt, current_map, repo_root):
            time.sleep(0.05)
            continue
        res = _run_under_oracle_mutex(
            resolved_target,
            lambda: _verify_oracle_lock_unlocked(lock_path, resolved_target, current_map, require_hmac=require_hmac),
            verify_mode=True,
        )
        if res.get("passed") or not _should_retry_seqlock(attempt, current_map, repo_root):
            return res
        time.sleep(0.05)
    return res


def verify_oracle_lock_manifest(
    lock_file: Union[str, Path], target_root: Union[str, Path], current_map: Optional[Dict[str, str]] = None,
    *, require_hmac: bool = False,
) -> Dict[str, Any]:
    """Verifica integrita fail-closed di oracle_lock.json sotto mutex Win32/POSIX."""
    return _verify_oracle_lock_with_seqlock_retry(
        Path(lock_file), Path(target_root).resolve(), current_map, require_hmac=require_hmac,
    )


def _relative_oracle_target(resolved_target: Path, lock_path: Path) -> str:
    """Restituisce il percorso target relativo alla directory del lock file."""
    try:
        return os.path.relpath(resolved_target, lock_path.parent.resolve()).replace("\\", "/")
    except ValueError:
        return resolved_target.as_posix()


def build_oracle_lock_payload_dict(
    lock_file: Union[str, Path],
    target_root: Union[str, Path],
    files_map: Dict[str, str],
    *,
    sign_hmac: bool = False,
    hmac_key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Costruisce in RAM il dict manifest di un lock refreezabile con eventuale HMAC governance."""
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    payload: Dict[str, Any] = {
        "target": _relative_oracle_target(resolved_target, lock_path),
        "files": files_map,
        "combined_sha256": compute_combined_sha256(files_map),
    }
    if sign_hmac and lock_path.name.lower() == "governance_lock.json":
        key_bytes = _read_report_key_bytes(ensure_governance_lock_hmac_key(hmac_key_path))
        payload["hmac_required"] = True
        payload["hmac_sha256"] = compute_governance_lock_hmac(payload, key_bytes)
    return payload


def write_oracle_lock_manifest(
    lock_file: Union[str, Path],
    target_root: Union[str, Path],
    files_map: Dict[str, str],
    *,
    sign_hmac: bool = False,
    hmac_key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Scrive atomicamente oracle_lock.json sotto Named Mutex Win32/POSIX fail-closed."""
    if not files_map:
        return {"status": "ERROR", "passed": False, "error": "empty_files_map"}
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    payload = build_oracle_lock_payload_dict(
        lock_path, resolved_target, files_map, sign_hmac=sign_hmac, hmac_key_path=hmac_key_path,
    )
    combined = str(payload["combined_sha256"])
    raw_json = json.dumps(payload, indent=2, ensure_ascii=False)
    res = _run_under_oracle_mutex(
        resolved_target,
        lambda: (lambda ok_err: {"passed": ok_err[0], "error": ok_err[1]})(
            atomic_write_text(lock_path, raw_json, reparse_check=is_reparse_entry)
        ),
        verify_mode=False,
    )
    if not res.get("passed"):
        return {"status": "ERROR", "passed": False, "error": str(res.get("error") or "write_failed")}
    return {"status": "LOCKED", "passed": True, "files_count": len(files_map), "combined_sha256": combined}
