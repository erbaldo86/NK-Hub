# -*- coding: utf-8 -*-
"""Helper stdlib per snapshot, lock fail-closed SHA-256 e coda autonoma HMAC-SHA256."""

from __future__ import annotations

import hashlib, hmac, json, math, os, re, stat, sys, threading, time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.governance_seal import (  # noqa: F401
    GOV_LOCK_EXTRA_REPO_FILES,
    GOV_MANIFEST_SCHEMA_VERSION,
    GOV_SEAL_SCHEMA_VERSION,
    build_governance_manifest_dict,
    collect_extra_governance_tcb_hashes,
    ensure_governance_lock_hmac_key,
    has_forbidden_inline_hmac,
    requires_governance_hmac,
    resolve_governance_hmac_key_path as resolve_governance_lock_hmac_key_path,
    resolve_temp_only_env_override,
    verify_governance_lock_seal,
    write_governance_lock_seal,
)
from _internal.nk_common.io import (
    atomic_write_json, atomic_write_text, canonical_json_bytes, is_reparse_entry, is_reparse_stat,
    is_valid_sha256_hex, no_dup_pairs_hook, win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (  # noqa: F401
    FailClosedNamedMutex, create_or_open_named_mutex, get_named_mutex_name,
    is_repo_batch_lock_held, release_win32_mutex, repo_path_hash12, resolve_local_appdata_dir,
)

_SCAN_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_SCAN_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_SCAN_IGNORED_NAMES = frozenset({*NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl", "DECISIONS.md"})
_LF_SHA256_CACHE: Dict[Tuple[str, int, int], str] = {}
_LF_SHA256_CACHE_LOCK = threading.Lock()
_LF_SHA256_CACHE_MAX = 4096
_ORIG_IS_REPARSE_ENTRY = is_reparse_entry

_QUEUE_DOMAIN = b"nk-queue-v1:"
_KEY_MUTEX, _WAIT_MS, _MAX_PROMO = "Local\\NK_SessionGrantHmacKey", 5000, 100
_STATUSES = frozenset(("IDLE", "RUNNING", "PAUSED_TIER_C", "PAUSED_COMPACT", "PAUSED_LS_UNREACHABLE", "COMPLETED", "FAILED", "REVOKED", "STOPPED"))
_TERMINAL_STATUSES = frozenset(("COMPLETED", "FAILED", "REVOKED", "STOPPED"))
_PAUSED_STATUSES = frozenset(("PAUSED_TIER_C", "PAUSED_COMPACT", "PAUSED_LS_UNREACHABLE"))
_SCHEMA_VERSIONS = frozenset(("v1", "v2"))
_JOB_STATUSES = frozenset(("PENDING", "RUNNING", "COMPLETED", "FAILED", "PAUSED_TIER_C", "SKIPPED"))
_QUEUE_MODES = frozenset(("A", "B", "AUTO"))
_DEFAULT_JOB_TIMEOUT_S = 900
_MAX_BATCH_SPAWNS = 10
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NIGHT_BRANCH_RE = re.compile(r"^night/[A-Za-z0-9_-]{1,64}$")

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

def compute_lf_sha256_bytes(raw_bytes: bytes) -> str:
    """Calcola lo SHA-256 da payload in memoria normalizzando CRLF in LF."""
    return hashlib.sha256(bytes(raw_bytes).replace(b"\r\n", b"\n")).hexdigest()

def compute_lf_sha256(file_path: Union[str, Path]) -> str:
    """Calcola lo SHA-256 del file normalizzando CRLF in LF con cache memoizzata su (path, mtime_ns, size)."""
    p_obj = Path(file_path)
    cache_key, cached = _lookup_lf_cache(p_obj)
    if cached is not None:
        return cached
    digest = compute_lf_sha256_bytes(p_obj.read_bytes())
    _store_lf_cache(cache_key, digest)
    return digest

_ORIG_COMPUTE_LF_SHA256 = compute_lf_sha256

def _compute_lf_sha256_from_stat(entry_path: str, st: os.stat_result) -> str:
    key: Tuple[str, int, int] = (os.path.normcase(os.path.abspath(entry_path)), int(st.st_mtime_ns), int(st.st_size))
    with _LF_SHA256_CACHE_LOCK:
        if (cached := _LF_SHA256_CACHE.get(key)) is not None:
            return cached
    digest = compute_lf_sha256_bytes(Path(entry_path).read_bytes())
    _store_lf_cache(key, digest)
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

def _handle_scan_entry(entry: Any, prefix: str, hashes: Dict[str, str], stack: List[Tuple[str, str]], use_fast_rep: bool, use_fast_sha: bool) -> None:
    name = entry.name
    if name in _SCAN_IGNORED_PARTS:
        return
    rel, st = f"{prefix}{name}", entry.stat(follow_symlinks=False)
    is_rep = (entry.is_symlink() or is_reparse_stat(st)) if use_fast_rep else is_reparse_entry(Path(entry.path))
    if is_rep:
        raise ValueError(f"Symlink o reparse point vietato in oracle_lock scan: {rel}")
    if stat.S_ISDIR(st.st_mode):
        stack.append((entry.path, f"{rel}/"))
    elif stat.S_ISREG(st.st_mode) and name not in _SCAN_IGNORED_NAMES and os.path.splitext(name)[1].lower() not in _SCAN_IGNORED_SUFFIXES:
        hashes[rel] = _compute_lf_sha256_from_stat(entry.path, st) if use_fast_sha else compute_lf_sha256(Path(entry.path))

def _scan_dir_step(cur_dir: str, prefix: str, hashes: Dict[str, str], stack: List[Tuple[str, str]], use_fast_rep: bool, use_fast_sha: bool) -> None:
    with os.scandir(win_long_path(cur_dir)) as it:
        for entry in it:
            _handle_scan_entry(entry, prefix, hashes, stack, use_fast_rep, use_fast_sha)

def scan_directory_lf_hashes(target_dir: Path) -> Dict[str, str]:
    """Scansiona deterministicamente una directory via os.scandir rifiutando symlink/reparse point."""
    resolved_dir = _assert_non_reparse_dir(target_dir)
    if not resolved_dir.is_dir():
        return {}
    hashes: Dict[str, str] = {}
    use_fast_rep, use_fast_sha = (is_reparse_entry is _ORIG_IS_REPARSE_ENTRY), (compute_lf_sha256 is _ORIG_COMPUTE_LF_SHA256)
    stack: List[Tuple[str, str]] = [(str(resolved_dir), "")]
    while stack:
        _scan_dir_step(*stack.pop(), hashes, stack, use_fast_rep, use_fast_sha)
    return dict(sorted(hashes.items()))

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

def _collect_sibling_hashes(resolved_target: Path, saved_files: Dict[str, Any], live_map: Dict[str, str], *, is_governance_lock: bool = False) -> List[str]:
    escape_errors: List[str] = []
    bound_root = resolved_target.parent.resolve()
    if is_governance_lock:
        try:
            live_map.update(collect_extra_governance_tcb_hashes(bound_root))
        except ValueError as exc:
            escape_errors.append(str(exc))
    for raw_rel in saved_files:
        rel_str = str(raw_rel).replace("\\", "/")
        if not rel_str.startswith("../") or rel_str in live_map:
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

def _collect_live_hash_map(resolved_target: Path, saved_files: Dict[str, Any], current_map: Optional[Dict[str, str]], *, is_governance_lock: bool = False) -> Tuple[Dict[str, str], List[str]]:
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
    return live_map, _collect_sibling_hashes(resolved_target, saved_files, live_map, is_governance_lock=is_governance_lock)

def _is_safe_live_rel(rel: Any) -> bool:
    return isinstance(rel, str) and bool(rel) and ":" not in rel and not (n := rel.replace("\\", "/")).startswith("/") and ".." not in n.split("/")

def _resolve_safe_entry_path(resolved_target: Path, parent_bound: Path, rel: Any, *, target_is_file: Optional[bool] = None, pre_resolved: bool = False) -> Tuple[Optional[Path], Optional[str]]:
    if resolved_target.is_file() if target_is_file is None else target_is_file:
        return resolved_target, None
    rel_str = str(rel).replace("\\", "/")
    cand_raw = resolved_target / rel_str
    cand_path = cand_raw.resolve()
    raw_b = parent_bound if rel_str.startswith("../") else resolved_target
    bound = raw_b if pre_resolved else raw_b.resolve()
    if cand_path != bound and bound not in cand_path.parents:
        return None, f"escaped:{rel}"
    if is_reparse_entry(cand_raw) or is_reparse_entry(cand_path):
        return None, f"reparse:{rel}"
    return cand_path, None

def _is_fast_verified_match(live_verified: bool, cur_sha: Optional[str], old_sha: Any, rel: Any) -> bool:
    return live_verified and cur_sha is not None and cur_sha.lower() == str(old_sha).lower() and _is_safe_live_rel(rel)

def _record_oracle_sha_diff(rel: Any, cur_sha: Optional[str], old_sha: Any, cand_path: Path, effective_map: Dict[str, str], mismatches: List[str]) -> None:
    if cur_sha is None:
        mismatches.append(f"deleted:{rel}")
    elif cur_sha.lower() != str(old_sha).lower():
        if sha256_eol_matches(cand_path, str(old_sha)):
            effective_map[rel] = str(old_sha)
        else:
            mismatches.append(f"modified:{rel}")

def _check_saved_oracle_entry(rel: Any, old_sha: Any, resolved_target: Path, parent_bound: Path, live_map: Dict[str, str], effective_map: Dict[str, str], mismatches: List[str], *, live_verified: bool = False, target_is_file: Optional[bool] = None, pre_resolved: bool = False) -> None:
    if not is_valid_sha256_hex(old_sha):
        mismatches.append(f"invalid_digest:{rel}")
        return
    cur_sha = live_map.get(rel)
    if _is_fast_verified_match(live_verified, cur_sha, old_sha, rel):
        return
    cand_path, err_tag = _resolve_safe_entry_path(resolved_target, parent_bound, rel, target_is_file=target_is_file, pre_resolved=pre_resolved)
    if err_tag is not None or cand_path is None:
        mismatches.append(err_tag or f"escaped:{rel}")
        return
    _record_oracle_sha_diff(rel, cur_sha, old_sha, cand_path, effective_map, mismatches)

def _validate_oracle_entries_and_combined(resolved_target: Path, saved: Dict[str, Any], saved_files: Dict[str, Any], live_map: Dict[str, str], mismatches: List[str], *, live_verified: bool = False, allow_pinned_subset: bool = False) -> bool:
    """Confronta digest per ogni voce salvata, aggiunte inattese (saltate in mode=pinned_subset) e combined_sha256."""
    is_pinned_subset = allow_pinned_subset and str(saved.get("mode") or "").strip().lower() == "pinned_subset"
    effective_map = {k: v for k, v in live_map.items() if k in saved_files} if is_pinned_subset else dict(live_map)
    saved_combined = saved.get("combined_sha256")
    if not is_valid_sha256_hex(saved_combined):
        mismatches.append("invalid_combined_sha256")
    res_target = resolved_target.resolve()
    parent_bound, target_is_file = res_target.parent.resolve(), res_target.is_file()
    for rel, old_sha in saved_files.items():
        _check_saved_oracle_entry(rel, old_sha, res_target, parent_bound, live_map, effective_map, mismatches, live_verified=live_verified, target_is_file=target_is_file, pre_resolved=True)
    if not is_pinned_subset:
        for rel in live_map:
            if rel not in saved_files:
                mismatches.append(f"added:{rel}")
    return isinstance(saved_combined, str) and compute_combined_sha256(effective_map) != saved_combined.lower()

def _resolve_gov_repo_root(lock_path: Path, resolved_target: Path) -> Path:
    return lock_path.resolve().parent.parent if lock_path.parent.name == "nk_tracking" else resolved_target.parent

def _check_gov_lock_hmac_mismatch(lock_path: Path, resolved_target: Path, saved: Dict[str, Any], mismatches: List[str], *, require_hmac: Optional[bool] = None, key_path: Optional[Union[str, Path]] = None) -> Tuple[bool, str]:
    is_gov = lock_path.name.lower() == "governance_lock.json"
    if not (is_gov or bool(require_hmac) or has_forbidden_inline_hmac(saved)):
        return False, "NOT_APPLICABLE"
    repo_root = _resolve_gov_repo_root(lock_path, resolved_target)
    strict_req = requires_governance_hmac(repo_root, lock_path) if require_hmac is None else bool(require_hmac)
    seal_ok, seal_reason = verify_governance_lock_seal(repo_root, saved, lock_path, key_path=key_path, require_seal=strict_req)
    if not seal_ok:
        mismatches.append(f"governance_lock_hmac:{seal_reason}")
        return False, "FAILED"
    return strict_req, ("VERIFIED" if strict_req else "UNVERIFIED_MANIFEST_ONLY")

def _verify_oracle_lock_unlocked(lock_path: Path, resolved_target: Path, current_map: Optional[Dict[str, str]], *, require_hmac: Optional[bool] = None) -> Dict[str, Any]:
    """Legge e verifica oracle_lock.json assumendo mutex Local\\NK_OracleLock gia' acquisito."""
    if is_reparse_entry(lock_path) or not lock_path.is_file():
        return {"status": "FAIL: oracle_lock missing", "passed": False, "mismatches": ["Lock file not found"]}
    try:
        saved = json.loads(lock_path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except Exception as exc:
        return {"status": "FAIL: oracle_lock corrupt", "passed": False, "mismatches": [f"Corrupt lock file: {exc}"]}
    if not isinstance(saved, dict) or not isinstance(saved.get("files"), dict):
        return {"status": "FAIL: oracle_lock invalid", "passed": False, "mismatches": ["Invalid lock schema"]}
    saved_files: Dict[str, Any] = saved["files"]
    if not saved_files:
        return {"status": "FAIL: oracle_lock empty", "passed": False, "mismatches": ["Empty oracle_lock files map"]}
    is_gov = lock_path.name.lower() == "governance_lock.json"
    live_map, mismatches = _collect_live_hash_map(resolved_target, saved_files, current_map, is_governance_lock=is_gov)
    combined_mismatch = _validate_oracle_entries_and_combined(resolved_target, saved, saved_files, live_map, mismatches, live_verified=(current_map is None), allow_pinned_subset=(lock_path.name.lower() == "oracle_lock.json"))
    seal_verified, hmac_status = _check_gov_lock_hmac_mismatch(lock_path, resolved_target, saved, mismatches, require_hmac=require_hmac)
    if mismatches or combined_mismatch:
        return {"status": "FAIL: oracle_lock mismatch", "passed": False, "hmac_status": hmac_status, "seal_verified": False, "mismatches": mismatches or ["combined_sha256_mismatch"]}
    out: Dict[str, Any] = {"status": "VERIFIED", "passed": True, "files_count": len(live_map), "mismatches": []}
    if is_gov:
        out["hmac_status"] = hmac_status
        out["seal_verified"] = seal_verified
    return out

def _run_under_oracle_mutex(resolved_target: Path, action_fn: Callable[[], Dict[str, Any]], *, verify_mode: bool) -> Dict[str, Any]:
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

def _should_retry_seqlock(attempt: int, current_map: Optional[Dict[str, str]], repo_root: Optional[Path]) -> bool:
    return attempt < 3 and current_map is None and repo_root is not None and _is_commit_train_seqlock_writing(repo_root)

def _verify_oracle_lock_with_seqlock_retry(lock_path: Path, resolved_target: Path, current_map: Optional[Dict[str, str]], *, require_hmac: Optional[bool] = None) -> Dict[str, Any]:
    repo_root = lock_path.parent.parent if lock_path.parent.name == "nk_tracking" else None
    res: Dict[str, Any] = {"status": "FAIL: oracle_lock", "passed": False, "mismatches": []}
    for attempt in range(4):
        if _should_retry_seqlock(attempt, current_map, repo_root):
            time.sleep(0.05)
            continue
        res = _run_under_oracle_mutex(resolved_target, lambda: _verify_oracle_lock_unlocked(lock_path, resolved_target, current_map, require_hmac=require_hmac), verify_mode=True)
        if res.get("passed") or not _should_retry_seqlock(attempt, current_map, repo_root):
            return res
        time.sleep(0.05)
    return res

def verify_oracle_lock_manifest(lock_file: Union[str, Path], target_root: Union[str, Path], current_map: Optional[Dict[str, str]] = None, *, require_hmac: Optional[bool] = None) -> Dict[str, Any]:
    """Verifica integrita fail-closed di oracle_lock.json sotto mutex Win32/POSIX."""
    return _verify_oracle_lock_with_seqlock_retry(Path(lock_file), Path(target_root).resolve(), current_map, require_hmac=require_hmac)

def _relative_oracle_target(resolved_target: Path, lock_path: Path) -> str:
    """Restituisce il percorso target relativo alla directory del lock file."""
    try:
        return os.path.relpath(resolved_target, lock_path.parent.resolve()).replace("\\", "/")
    except ValueError:
        return resolved_target.as_posix()

def build_oracle_lock_payload_dict(lock_file: Union[str, Path], target_root: Union[str, Path], files_map: Dict[str, str], *, sign_hmac: bool = False, hmac_key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Costruisce in RAM il dict manifest (gov-manifest-v2 puro SHA-256 per governance_lock.json)."""
    _ = sign_hmac, hmac_key_path
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    if lock_path.name.lower() == "governance_lock.json":
        return build_governance_manifest_dict(lock_path, resolved_target, files_map)
    return {"target": _relative_oracle_target(resolved_target, lock_path), "files": files_map, "combined_sha256": compute_combined_sha256(files_map)}

def write_oracle_lock_manifest(lock_file: Union[str, Path], target_root: Union[str, Path], files_map: Dict[str, str], *, sign_hmac: bool = False, hmac_key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Scrive atomicamente oracle_lock.json (e sigillo EX-06 gov-seal-v1 se sign_hmac su governance_lock)."""
    if not files_map:
        return {"status": "ERROR", "passed": False, "error": "empty_files_map"}
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    payload = build_oracle_lock_payload_dict(lock_path, resolved_target, files_map)
    combined, raw_json = str(payload["combined_sha256"]), json.dumps(payload, indent=2, ensure_ascii=False)
    res = _run_under_oracle_mutex(resolved_target, lambda: (lambda ok_err: {"passed": ok_err[0], "error": ok_err[1]})(atomic_write_text(lock_path, raw_json, reparse_check=is_reparse_entry)), verify_mode=False)
    if not res.get("passed"):
        return {"status": "ERROR", "passed": False, "error": str(res.get("error") or "write_failed")}
    if sign_hmac and lock_path.name.lower() == "governance_lock.json":
        seal_res = write_governance_lock_seal(_resolve_gov_repo_root(lock_path, resolved_target), lock_path, key_path=hmac_key_path)
        if not seal_res.get("passed"):
            return {"status": "ERROR", "passed": False, "error": str(seal_res.get("error") or "seal_write_failed")}
        return {"status": "LOCKED", "passed": True, "files_count": len(files_map), "combined_sha256": combined, "hmac_status": "VERIFIED", "seal_path": seal_res.get("seal_path")}
    return {"status": "LOCKED", "passed": True, "files_count": len(files_map), "combined_sha256": combined}

def _assert_no_reparse(paths: Sequence[Path]) -> None:
    for cand in paths:
        if is_reparse_entry(cand):
            raise OSError(f"Reparse point vietato: {cand}")

def _queue_ctx(repo_root: Union[str, Path]) -> Tuple[str, str]:
    h12 = repo_path_hash12(Path(repo_root).resolve())
    return h12, f"Local\\NK_QueueLock_{h12}"

def resolve_queue_path(repo_root: Union[str, Path]) -> Path:
    """Risolve active_queue.json su NVMe con override env e guardia reparse."""
    if (env_p := resolve_temp_only_env_override("NK_AUTONOMOUS_QUEUE_PATH", repo_root=repo_root)) is not None:
        _assert_no_reparse((env_p.parent, env_p))
        return (res / "active_queue.json") if (res := env_p.resolve()).is_dir() else res
    hub = resolve_local_appdata_dir() / "nk_hub"
    r_dir = hub / "queues" / repo_path_hash12(Path(repo_root).resolve())
    qp = r_dir / "active_queue.json"
    _assert_no_reparse((hub, r_dir.parent, r_dir, qp))
    return qp

def resolve_queue_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve la chiave HMAC condivisa su NVMe locale (pure stdlib -S)."""
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_p := (
        resolve_temp_only_env_override("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", repo_root=repo_root)
        or resolve_temp_only_env_override("NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=repo_root)
    )) is not None:
        cand = env_p
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "session_grant_hmac.key"
    _assert_no_reparse((cand.parent, cand))
    return cand.resolve()

def _ensure_hmac_key(key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None) -> Path:
    resolved = resolve_queue_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(_KEY_MUTEX, wait_ms=_WAIT_MS):
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(resolved)
        return resolved

def _check_int(val: Any, lo: int, hi: int, label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
        raise ValueError(f"{label} fuori range [{lo}, {hi}]: {val!r}")
    return int(val)

def _check_ts(rts: Any) -> float:
    if rts is None:
        return time.time()
    if isinstance(rts, bool) or not isinstance(rts, (int, float)) or not math.isfinite(float(rts)) or float(rts) <= 0.0:
        raise ValueError(f"updated_at non valido: {rts!r}")
    return float(rts)

def _norm_lanes(raw: Any, label: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{label} deve essere list/tuple")
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not (clean := item.strip()):
            raise ValueError(f"Lane non valida in {label}: {item!r}")
        if clean not in out:
            out.append(clean)
    return out

def _validate_queue_promo_bounds(raw: Mapping[str, Any]) -> Tuple[int, int]:
    used_p, max_p = _check_int(raw.get("used_promotions", 0), 0, _MAX_PROMO, "used_promotions"), _check_int(raw.get("max_promotions", _MAX_PROMO), 1, _MAX_PROMO, "max_promotions")
    if used_p > max_p:
        raise ValueError(f"used_promotions ({used_p}) > max_promotions ({max_p})")
    return used_p, max_p

def _normalize_queued_job_v2(raw_job: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw_job, Mapping):
        raise ValueError("Ogni elemento jobs V2 deve essere un mapping")
    jid = str(raw_job.get("job_id") or "").strip()
    lid = str(raw_job.get("lane_id") or jid).strip()
    if not _ID_RE.fullmatch(jid) or not _ID_RE.fullmatch(lid):
        raise ValueError(f"job_id/lane_id V2 non validi: job_id={jid!r}, lane_id={lid!r}")
    jst = str(raw_job.get("status") or "PENDING").strip().upper()
    if jst not in _JOB_STATUSES:
        raise ValueError(f"Stato job V2 non valido: {jst!r}")
    to_s = _check_int(raw_job.get("job_timeout_s", _DEFAULT_JOB_TIMEOUT_S), 30, 3600, "job_timeout_s")
    max_r = _check_int(raw_job.get("max_retries", 2), 0, 5, "max_retries")
    return {
        "job_id": jid, "lane_id": lid, "prompt": str(raw_job.get("prompt") or ""),
        "repo_root": str(raw_job.get("repo_root") or ""), "target_branch": str(raw_job.get("target_branch") or ""),
        "job_timeout_s": to_s, "max_retries": max_r, "status": jst,
        "worker_cid": str(raw_job.get("worker_cid") or ""), "tier": str(raw_job.get("tier") or ""), "summary": str(raw_job.get("summary") or ""),
    }

def _normalize_jobs_list_v2(raw_jobs: Any) -> List[Dict[str, Any]]:
    if raw_jobs is None:
        return []
    if not isinstance(raw_jobs, (list, tuple)):
        raise ValueError("jobs V2 deve essere list/tuple")
    seen_ids: set[str] = set()
    out: List[Dict[str, Any]] = []
    for item in raw_jobs:
        norm_j = _normalize_queued_job_v2(item)
        if norm_j["job_id"] in seen_ids:
            raise ValueError(f"job_id V2 duplicato: {norm_j['job_id']!r}")
        seen_ids.add(norm_j["job_id"])
        out.append(norm_j)
    return out

def _normalize_queue_state(raw: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("Payload coda deve essere un mapping")
    sv = str(raw.get("schema_version") or "v1").strip().lower()
    if sv not in _SCHEMA_VERSIONS:
        raise ValueError("schema_version coda deve essere 'v1' o 'v2'")
    qid, cid = str(raw.get("queue_id") or "").strip(), str(raw.get("conv_id") or "").strip()
    wave, status = str(raw.get("active_wave") or "W1").strip() or "W1", str(raw.get("status") or "IDLE").strip().upper()
    if not (1 <= len(qid) <= 64) or not _ID_RE.fullmatch(cid) or len(wave) > 32 or status not in _STATUSES:
        raise ValueError(f"Metadati coda non validi: qid={qid!r}, cid={cid!r}, status={status!r}")
    used_p, max_p = _validate_queue_promo_bounds(raw)
    v2_keys = ("jobs", "mode", "branch", "job_timeout_s", "spawn_count", "max_spawns_per_batch", "worker_cids", "night_mode_active")
    has_v2 = sv == "v2" or any(k in raw for k in v2_keys)
    jobs = _normalize_jobs_list_v2(raw.get("jobs")) if has_v2 else []
    pend = _norm_lanes(raw.get("pending_lanes"), "pending_lanes")
    if has_v2 and not pend and "pending_lanes" not in raw and jobs:
        pend = [j["lane_id"] for j in jobs if j["status"] in ("PENDING", "RUNNING", "PAUSED_TIER_C")]
    out: Dict[str, Any] = {
        "schema_version": sv, "queue_id": qid, "conv_id": cid, "active_wave": wave, "status": status,
        "pending_lanes": pend, "completed_lanes": _norm_lanes(raw.get("completed_lanes"), "completed_lanes"),
        "failed_lanes": _norm_lanes(raw.get("failed_lanes"), "failed_lanes"), "used_promotions": used_p, "max_promotions": max_p, "updated_at": _check_ts(raw.get("updated_at")),
    }
    if has_v2:
        mode = str(raw.get("mode") or "AUTO").strip().upper()
        if mode not in _QUEUE_MODES:
            raise ValueError(f"Modalita coda non valida: {mode!r}")
        branch = str(raw.get("branch") or "").strip()
        if branch and not _NIGHT_BRANCH_RE.fullmatch(branch):
            raise ValueError(f"Branch night non valido: {branch!r}")
        raw_wmap = raw.get("worker_cids")
        w_map: Dict[str, Any] = {}
        if isinstance(raw_wmap, Mapping):
            for wk, wv in raw_wmap.items():
                wk_s = str(wk or "").strip()
                if wk_s and _ID_RE.fullmatch(wk_s):
                    w_map[wk_s] = dict(wv) if isinstance(wv, Mapping) else str(wv or "")
        out.update({
            "mode": mode, "branch": branch,
            "job_timeout_s": _check_int(raw.get("job_timeout_s", _DEFAULT_JOB_TIMEOUT_S), 30, 3600, "job_timeout_s"),
            "spawn_count": _check_int(raw.get("spawn_count", 0), 0, _MAX_BATCH_SPAWNS, "spawn_count"),
            "max_spawns_per_batch": _check_int(raw.get("max_spawns_per_batch", _MAX_BATCH_SPAWNS), 1, _MAX_BATCH_SPAWNS, "max_spawns_per_batch"),
            "night_mode_active": bool(raw.get("night_mode_active", False)),
            "worker_cids": w_map,
            "jobs": jobs,
        })
    return out

def _queue_hmac(env: Mapping[str, Any], key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _QUEUE_DOMAIN + canonical_json_bytes({k: v for k, v in env.items() if k != "queue_hmac"}), hashlib.sha256).hexdigest()

def _write_env_unlocked(qp: Path, h12: str, st: Dict[str, Any], retries: Dict[str, int], reason: str, kp: Optional[Union[str, Path]], *, repo_root: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    kb = _read_report_key_bytes(_ensure_hmac_key(kp, repo_root=repo_root))
    env = {**st, "repo_hash12": h12, "lane_retries": dict(retries), "pause_reason": str(reason or "")}
    env["queue_hmac"] = _queue_hmac(env, kb)
    ok, err = atomic_write_json(qp, env, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura active_queue fallita: {err}")
    return dict(st)

def _read_env_unlocked(qp: Path, h12: str, kp: Optional[Union[str, Path]], *, repo_root: Optional[Union[str, Path]] = None) -> Optional[Tuple[Dict[str, Any], Dict[str, int], str]]:
    _assert_no_reparse((qp.parent, qp))
    if not qp.is_file():
        return None
    try:
        raw = json.loads(win_long_path(qp).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"active_queue.json corrotto: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("repo_hash12") != h12 or not is_valid_sha256_hex(raw.get("queue_hmac")):
        raise ValueError("Envelope active_queue non valido o manomesso")
    kb = _read_report_key_bytes(resolve_queue_hmac_key_path(kp, repo_root=repo_root))
    if not hmac.compare_digest(_queue_hmac(raw, kb), str(raw["queue_hmac"]).lower()):
        raise ValueError("Firma HMAC active_queue non valida (fail-closed)")
    raw_ret = raw.get("lane_retries") or {}
    if not isinstance(raw_ret, dict):
        raise ValueError("lane_retries non valido")
    retries = {str(k): int(v) for k, v in raw_ret.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    return _normalize_queue_state(raw), retries, str(raw.get("pause_reason") or "")

@contextmanager
def _acquire_queue_lock(repo_root: Union[str, Path]) -> Iterator[Tuple[str, Path]]:
    h12, m_name = _queue_ctx(repo_root)
    if is_repo_batch_lock_held(repo_root):
        raise RuntimeError("LOCK_ORDER_VIOLATION: NK_RepoBatchLock must be released before acquiring NK_QueueLock")
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        yield h12, resolve_queue_path(repo_root)

def resolve_stop_queue_sentinel_path(repo_root: Union[str, Path]) -> Path:
    """Restituisce il percorso del file sentinella STOP_QUEUE sotto la directory coda."""
    qp = resolve_queue_path(repo_root)
    _assert_no_reparse((qp.parent, qp.parent / "STOP_QUEUE"))
    return qp.parent / "STOP_QUEUE"

def is_stop_queue_requested(repo_root: Union[str, Path]) -> bool:
    """True se esiste il file sentinella STOP_QUEUE nella directory coda o nella root del repo."""
    try:
        sp = resolve_stop_queue_sentinel_path(repo_root)
        if sp.is_file() and not is_reparse_entry(sp):
            return True
    except OSError:
        return True
    repo_sp = Path(repo_root).resolve() / "STOP_QUEUE"
    return (repo_sp.exists() and not is_reparse_entry(repo_sp)) or is_reparse_entry(repo_sp)

def write_stop_queue_sentinel(repo_root: Union[str, Path], reason: str = "user_stop") -> Path:
    """Scrive atomicamente il file sentinella STOP_QUEUE per arrestare la coda notturna."""
    sp = resolve_stop_queue_sentinel_path(repo_root)
    payload = {"stop_queue": True, "reason": str(reason or "user_stop"), "requested_at": time.time()}
    ok, err = atomic_write_json(sp, payload, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura STOP_QUEUE fallita: {err}")
    return sp

def clear_stop_queue_sentinel(repo_root: Union[str, Path]) -> bool:
    """Rimuove il file sentinella STOP_QUEUE dalla directory coda se presente."""
    removed = False
    for cand in (resolve_stop_queue_sentinel_path(repo_root), Path(repo_root).resolve() / "STOP_QUEUE"):
        if cand.exists() and not is_reparse_entry(cand):
            cand.unlink(missing_ok=True)
            removed = True
    return removed

def save_queue_state(repo_root: Union[str, Path], state: Mapping[str, Any], *, key_path: Optional[Union[str, Path]] = None, lane_retries: Optional[Mapping[str, int]] = None, pause_reason: str = "") -> Dict[str, Any]:
    """Salva e firma HMAC-SHA256 lo stato AutonomousQueueStateV1/V2 sotto Named Mutex."""
    norm = _normalize_queue_state(state)
    retries = {str(k): int(v) for k, v in (lane_retries or {}).items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    with _acquire_queue_lock(repo_root) as (h12, qp):
        return _write_env_unlocked(qp, h12, norm, retries, pause_reason, key_path, repo_root=repo_root)

def load_queue_state(repo_root: Union[str, Path], conv_id: Optional[str] = None, *, key_path: Optional[Union[str, Path]] = None) -> Optional[Dict[str, Any]]:
    """Carica e verifica HMAC active_queue.json (None se assente, ValueError se manomesso)."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        parsed = _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)
    if parsed is None or (conv_id is not None and parsed[0]["conv_id"] != str(conv_id).strip()):
        return None
    return parsed[0]

def read_queue_status(repo_root: Union[str, Path], conv_id: Optional[str] = None) -> Dict[str, Any]:
    """Restituisce lo stato coda corrente o IDLE sicuro per nk-sovereign-mcp."""
    return {**st, "available": True} if (st := load_queue_state(repo_root, conv_id)) is not None else {"available": False, "status": "IDLE"}

def _next_queue_status(pend: List[str], fail: List[str]) -> str:
    if pend:
        return "RUNNING"
    return "FAILED" if fail else "COMPLETED"

def _sync_job_outcome(st: Dict[str, Any], lane: str, job_status: str) -> None:
    for job in st.get("jobs") or ():
        if isinstance(job, dict) and job.get("lane_id") == lane:
            job["status"] = job_status

def _apply_outcome(st: Dict[str, Any], retries: Dict[str, int], lane: str, out_s: str, max_ret: int, inc_p: bool) -> None:
    pend, comp, fail = list(st["pending_lanes"]), list(st["completed_lanes"]), list(st["failed_lanes"])
    if lane not in pend:
        raise ValueError(f"Lane non in pending_lanes: {lane!r}")
    if out_s in ("completed", "ok", "success"):
        pend.remove(lane)
        if lane not in comp:
            comp.append(lane)
        retries.pop(lane, None)
        _sync_job_outcome(st, lane, "COMPLETED")
        if inc_p:
            if int(st["used_promotions"]) >= int(st["max_promotions"]):
                raise ValueError("Quota max_promotions esaurita")
            st["used_promotions"] = int(st["used_promotions"]) + 1
        st["status"] = _next_queue_status(pend, fail)
    elif out_s in ("failed", "retry", "error"):
        retries[lane] = retries.get(lane, 0) + 1
        if retries[lane] > max(0, int(max_ret)):
            pend.remove(lane)
            if lane not in fail:
                fail.append(lane)
            _sync_job_outcome(st, lane, "FAILED")
        st["status"] = _next_queue_status(pend, fail)
    else:
        raise ValueError(f"Outcome non valido: {out_s!r}")
    st["pending_lanes"], st["completed_lanes"], st["failed_lanes"], st["updated_at"] = pend, comp, fail, time.time()

def _with_verified_queue(repo_root: Union[str, Path], key_path: Optional[Union[str, Path]], fn: Callable[[Dict[str, Any], Dict[str, int], str], Tuple[Dict[str, Any], Dict[str, int], str]]) -> Dict[str, Any]:
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            raise ValueError("Coda autonoma assente")
        return _write_env_unlocked(qp, h12, *fn(*parsed), key_path, repo_root=repo_root)

def _archive_unlocked(qp: Path, h12: str, st: Dict[str, Any], retries: Dict[str, int], reason: str, key_path: Optional[Union[str, Path]], repo_root: Union[str, Path]) -> Path:
    arch_dir = qp.parent / "queue_archives"
    _assert_no_reparse((qp.parent, arch_dir))
    arch_dir.mkdir(parents=True, exist_ok=True)
    ts_i = int(time.time())
    arch_path = arch_dir / f"{st['queue_id']}_{ts_i}.json"
    if arch_path.exists():
        arch_path = arch_dir / f"{st['queue_id']}_{time.time_ns()}.json"
    kb = _read_report_key_bytes(_ensure_hmac_key(key_path, repo_root=repo_root))
    env = {**st, "repo_hash12": h12, "lane_retries": dict(retries), "pause_reason": str(reason or ""), "archived_at": time.time()}
    env["queue_hmac"] = _queue_hmac(env, kb)
    ok, err = atomic_write_json(arch_path, env, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Archiviazione coda fallita: {err}")
    qp.unlink(missing_ok=True)
    return arch_path

def archive_queue_state(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """Archivia in queue_archives/ la coda terminale firmata HMAC e rimuove active_queue.json."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            return None
        st, ret, reason = parsed
        if st["status"] not in _TERMINAL_STATUSES:
            raise ValueError(f"Impossibile archiviare coda non terminale: {st['status']}")
        return _archive_unlocked(qp, h12, st, ret, reason, key_path, repo_root)

def advance_queue_lane(repo_root: Union[str, Path], lane_id: str, outcome: str = "completed", *, max_retries: int = 2, increment_promotion: bool = False, auto_archive: bool = False, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Avanza o gestisce retry limitati (<=max_retries) su una lane della coda verificata."""
    if not (clean_lane := str(lane_id or "").strip()):
        raise ValueError("lane_id obbligatorio")
    def _step(st: Dict[str, Any], retries: Dict[str, int], reason: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "RUNNING":
            raise ValueError(f"Coda non avanzabile in stato {st['status']}")
        _apply_outcome(st, retries, clean_lane, str(outcome or "completed").strip().lower(), max_retries, increment_promotion)
        return st, retries, reason
    res = _with_verified_queue(repo_root, key_path, _step)
    if auto_archive and res.get("status") in _TERMINAL_STATUSES:
        archive_queue_state(repo_root, key_path=key_path)
    return res

def _pause_queue(repo_root: Union[str, Path], target_status: str, reason: str, default_reason: str, key_path: Optional[Union[str, Path]]) -> Dict[str, Any]:
    def _step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] in _TERMINAL_STATUSES:
            raise ValueError(f"Stato terminale immutabile: {st['status']}")
        return {**st, "status": target_status, "updated_at": time.time()}, ret, str(reason or default_reason).strip()
    return _with_verified_queue(repo_root, key_path, _step)

def pause_queue_tier_c(repo_root: Union[str, Path], reason: str = "tier_c_approval_required", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_TIER_C firmando atomicamente sotto mutex."""
    return _pause_queue(repo_root, "PAUSED_TIER_C", reason, "tier_c_approval_required", key_path)

def pause_queue_compact(repo_root: Union[str, Path], reason: str = "context_saturation_compact", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_COMPACT per compattazione contesto firmando atomicamente."""
    return _pause_queue(repo_root, "PAUSED_COMPACT", reason, "context_saturation_compact", key_path)

def pause_queue_ls_unreachable(repo_root: Union[str, Path], reason: str = "ls_unreachable", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_LS_UNREACHABLE in attesa di ripresa umana."""
    return _pause_queue(repo_root, "PAUSED_LS_UNREACHABLE", reason, "ls_unreachable", key_path)

def resume_queue_compact(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Riprende la coda solo da PAUSED_COMPACT a RUNNING o COMPLETED azzerando pause_reason."""
    def _resume_step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "PAUSED_COMPACT":
            raise ValueError(f"Impossibile riprendere da stato {st['status']} (richiesto PAUSED_COMPACT)")
        return {**st, "status": "RUNNING" if st.get("pending_lanes") else "COMPLETED", "updated_at": time.time()}, ret, ""
    return _with_verified_queue(repo_root, key_path, _resume_step)

def _skip_paused_lane(st: Dict[str, Any], lane_id: Optional[str]) -> Dict[str, Any]:
    pend, fail = list(st["pending_lanes"]), list(st["failed_lanes"])
    target = str(lane_id or "").strip() or (pend[0] if pend else "")
    if target and target in pend:
        pend.remove(target)
        if target not in fail:
            fail.append(target)
        _sync_job_outcome(st, target, "SKIPPED")
    next_st = _next_queue_status(pend, fail)
    return {**st, "pending_lanes": pend, "failed_lanes": fail, "status": next_st, "updated_at": time.time()}

def resume_queue_tier_c(repo_root: Union[str, Path], *, lane_id: Optional[str] = None, skip_lane: bool = False, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Riprende la coda da PAUSED_TIER_C (opzionalmente saltando la lane bloccata)."""
    def _step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "PAUSED_TIER_C":
            raise ValueError(f"Impossibile riprendere da stato {st['status']} (richiesto PAUSED_TIER_C)")
        nxt = _skip_paused_lane(st, lane_id) if skip_lane else {**st, "status": _next_queue_status(list(st["pending_lanes"]), list(st["failed_lanes"])), "updated_at": time.time()}
        return nxt, ret, ""
    return _with_verified_queue(repo_root, key_path, _step)

def resume_queue(repo_root: Union[str, Path], *, lane_id: Optional[str] = None, skip_lane: bool = False, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Riprende la coda da uno stato PAUSED_* verso RUNNING/COMPLETED azzerando pause_reason."""
    def _step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] not in _PAUSED_STATUSES:
            raise ValueError(f"Impossibile riprendere da stato {st['status']} (richiesto stato PAUSED_*)")
        if skip_lane:
            return _skip_paused_lane(st, lane_id), ret, ""
        nxt = _next_queue_status(list(st["pending_lanes"]), list(st["failed_lanes"]))
        return {**st, "status": nxt, "updated_at": time.time()}, ret, ""
    return _with_verified_queue(repo_root, key_path, _step)

def stop_queue(repo_root: Union[str, Path], reason: str = "stop_queue_sentinel", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Scrive STOP_QUEUE e marca l'eventuale coda attiva come STOPPED sotto mutex."""
    sp = write_stop_queue_sentinel(repo_root, reason=reason)
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            return {"status": "STOPPED", "stop_queue_path": str(sp), "active_queue": False}
        st, ret, _old = parsed
        if st["status"] in _TERMINAL_STATUSES:
            return {**st, "stop_queue_path": str(sp), "active_queue": True}
        upd = {**st, "status": "STOPPED", "updated_at": time.time()}
        return {**_write_env_unlocked(qp, h12, upd, ret, str(reason or "stop_queue_sentinel"), key_path, repo_root=repo_root), "stop_queue_path": str(sp)}

def flush_queue_sync(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Esegue swap atomico con fsync sincrono sullo stato coda corrente (<400ms)."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            return False
        _write_env_unlocked(qp, h12, *parsed, key_path, repo_root=repo_root)
        return True

read_queue_state = load_queue_state
