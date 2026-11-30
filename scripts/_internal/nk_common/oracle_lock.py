# -*- coding: utf-8 -*-
"""Helper stdlib per snapshot, lock fail-closed e verifica SHA-256 di oracle_lock.json."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.staging_manifest import is_reparse_entry, is_valid_sha256_hex
from _internal.nk_common.win32_mutex import (
    create_or_open_named_mutex,
    get_named_mutex_name,
    release_win32_mutex,  # noqa: F401
)

_SCAN_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_SCAN_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_SCAN_IGNORED_NAMES = frozenset({
    *NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json",
    ".session_state.json", "session_anchor.jsonl",
})
_LF_SHA256_CACHE: Dict[Tuple[str, int, int], str] = {}
_LF_SHA256_CACHE_LOCK = threading.Lock()
_LF_SHA256_CACHE_MAX = 4096


def clear_lf_sha256_cache() -> None:
    """Svuota la cache memoizzata (path, mtime_ns, size) -> lf_sha256."""
    with _LF_SHA256_CACHE_LOCK:
        _LF_SHA256_CACHE.clear()


def _lookup_lf_cache(p_obj: Path) -> Tuple[Optional[Tuple[str, int, int]], Optional[str]]:
    try:
        st = p_obj.stat()
        key = (os.path.normcase(os.path.abspath(str(p_obj))), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None, None
    with _LF_SHA256_CACHE_LOCK:
        return key, _LF_SHA256_CACHE.get(key)


def _store_lf_cache(cache_key: Optional[Tuple[str, int, int]], digest: str) -> None:
    if cache_key is None:
        return
    with _LF_SHA256_CACHE_LOCK:
        if len(_LF_SHA256_CACHE) >= _LF_SHA256_CACHE_MAX:
            _LF_SHA256_CACHE.clear()
        _LF_SHA256_CACHE[cache_key] = digest


def compute_lf_sha256(file_path: Union[str, Path]) -> str:
    """Calcola lo SHA-256 del file normalizzando CRLF in LF con cache memoizzata su (path, mtime_ns, size)."""
    p_obj = Path(file_path)
    cache_key, cached = _lookup_lf_cache(p_obj)
    if cached is not None:
        return cached
    digest = hashlib.sha256(p_obj.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    _store_lf_cache(cache_key, digest)
    return digest


def sha256_eol_matches(file_path: Union[str, Path], expected_sha: str) -> bool:
    """Verifica la corrispondenza SHA-256 tollerando differenze CRLF e LF."""
    if not is_valid_sha256_hex(expected_sha):
        return False
    exp_low, p_obj = expected_sha.lower(), Path(file_path)
    if is_reparse_entry(p_obj) or not p_obj.is_file():
        return False
    try:
        if compute_lf_sha256(p_obj) == exp_low:
            return True
        lf_bytes = p_obj.read_bytes().replace(b"\r\n", b"\n")
        return hashlib.sha256(lf_bytes.replace(b"\n", b"\r\n")).hexdigest() == exp_low
    except OSError:
        return False


def _assert_non_reparse_dir(target_dir: Path) -> Path:
    raw_target = Path(target_dir)
    if is_reparse_entry(raw_target):
        raise ValueError(f"Reparse point vietato su directory oracle_lock: {raw_target}")
    resolved_dir = raw_target.resolve()
    if is_reparse_entry(resolved_dir):
        raise ValueError(f"Reparse point vietato su directory oracle_lock: {resolved_dir}")
    return resolved_dir


def has_oracle_sibling_scope(ws_root: Union[str, Path]) -> bool:
    """True solo per workspace dotati di directory scripts/ non-reparse (es. NK_Hub)."""
    scripts_dir = Path(ws_root) / "scripts"
    return not is_reparse_entry(scripts_dir) and scripts_dir.is_dir()


def scan_directory_lf_hashes(target_dir: Path) -> Dict[str, str]:
    """Scansiona deterministicamente una directory rifiutando symlink/reparse point."""
    resolved_dir = _assert_non_reparse_dir(target_dir)
    if not resolved_dir.is_dir():
        return {}
    hashes: Dict[str, str] = {}
    for item in sorted(resolved_dir.rglob("*")):
        rel_obj = item.relative_to(resolved_dir)
        if any(part in _SCAN_IGNORED_PARTS for part in rel_obj.parts):
            continue
        if is_reparse_entry(item):
            raise ValueError(f"Symlink o reparse point vietato in oracle_lock scan: {rel_obj.as_posix()}")
        if not item.is_file() or item.name in _SCAN_IGNORED_NAMES or item.suffix.lower() in _SCAN_IGNORED_SUFFIXES:
            continue
        hashes[rel_obj.as_posix()] = compute_lf_sha256(item)
    return hashes


def compute_combined_sha256(files_map: Dict[str, str]) -> str:
    """Calcola l'impronta combinata deterministica della mappa file."""
    return hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()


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


def _verify_oracle_lock_unlocked(
    lock_path: Path, resolved_target: Path, current_map: Optional[Dict[str, str]],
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


def verify_oracle_lock_manifest(
    lock_file: Union[str, Path], target_root: Union[str, Path], current_map: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Verifica integrita fail-closed di oracle_lock.json sotto mutex Win32/POSIX."""
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    return _run_under_oracle_mutex(
        resolved_target, lambda: _verify_oracle_lock_unlocked(lock_path, resolved_target, current_map), verify_mode=True,
    )


def _relative_oracle_target(resolved_target: Path, lock_path: Path) -> str:
    """Restituisce il percorso target relativo alla directory del lock file."""
    try:
        return os.path.relpath(resolved_target, lock_path.parent.resolve()).replace("\\", "/")
    except ValueError:
        return resolved_target.as_posix()


def write_oracle_lock_manifest(
    lock_file: Union[str, Path], target_root: Union[str, Path], files_map: Dict[str, str],
) -> Dict[str, Any]:
    """Scrive atomicamente oracle_lock.json sotto Named Mutex Win32/POSIX fail-closed."""
    if not files_map:
        return {"status": "ERROR", "passed": False, "error": "empty_files_map"}
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    combined = compute_combined_sha256(files_map)
    payload = {"target": _relative_oracle_target(resolved_target, lock_path), "files": files_map, "combined_sha256": combined}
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
