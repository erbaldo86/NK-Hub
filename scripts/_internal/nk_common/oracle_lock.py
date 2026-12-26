# [ROLE]: Pure-stdlib LF SHA-256 directory scanner, oracle_lock facade, and night-queue re-exports.
"""Helper stdlib per snapshot, lock fail-closed SHA-256 e coda autonoma HMAC-SHA256."""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from _internal.nk_common import NK_LOCK_FILENAMES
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
    is_reparse_entry,
    is_reparse_stat,
    is_valid_sha256_hex,
    win_long_path,
)
from _internal.nk_common.night_queue_schema import (  # noqa: F401
    _DEFAULT_JOB_TIMEOUT_S,
    _ID_RE,
    _JOB_STATUSES,
    _KEY_MUTEX,
    _MAX_BATCH_SPAWNS,
    _MAX_PROMO,
    _NIGHT_BRANCH_RE,
    _PAUSED_STATUSES,
    _QUEUE_DOMAIN,
    _QUEUE_MODES,
    _SCHEMA_VERSIONS,
    _STATUSES,
    _TERMINAL_STATUSES,
    _WAIT_MS,
    _apply_outcome,
    _check_int,
    _check_ts,
    _next_queue_status,
    _norm_lanes,
    _normalize_jobs_list_v2,
    _normalize_queue_state,
    _normalize_queued_job_v2,
    _skip_paused_lane,
    _sync_job_outcome,
    _validate_queue_promo_bounds,
)
from _internal.nk_common.night_queue_store import (  # noqa: F401
    _acquire_queue_lock,
    _archive_unlocked,
    _assert_no_reparse,
    _ensure_hmac_key,
    _pause_queue,
    _queue_ctx,
    _queue_hmac,
    _read_env_unlocked,
    _with_verified_queue,
    _write_env_unlocked,
    advance_queue_lane,
    archive_queue_state,
    clear_stop_queue_sentinel,
    flush_queue_sync,
    is_stop_queue_requested,
    list_queue_archives_safe,
    load_queue_state,
    pause_queue_compact,
    pause_queue_ls_unreachable,
    pause_queue_tier_c,
    quarantine_corrupt_queue_file,
    read_queue_state,
    read_queue_status,
    resolve_queue_hmac_key_path,
    resolve_queue_path,
    resolve_stop_queue_sentinel_path,
    resume_queue,
    resume_queue_compact,
    resume_queue_tier_c,
    save_queue_state,
    stop_queue,
    write_stop_queue_sentinel,
)
from _internal.nk_common.nvme_storage_guards import (  # noqa: F401
    FailClosedNamedMutex,
    create_or_open_named_mutex,
    get_named_mutex_name,
    is_repo_batch_lock_held,
    release_win32_mutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)
from _internal.nk_common.oracle_lock_verify import (  # noqa: F401
    OracleVerifyOps,
    _check_gov_lock_hmac_mismatch,
    _is_commit_train_seqlock_writing,
    _is_safe_live_rel,
    _lock_mutex,
    _relative_oracle_target,
    _resolve_gov_repo_root,
    _run_under_oracle_mutex,
    _should_retry_seqlock,
    build_oracle_lock_payload_dict,
    compute_combined_sha256,
    verify_oracle_lock_with_ops,
    write_oracle_lock_with_ops,
)

_SCAN_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_SCAN_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_SCAN_IGNORED_NAMES = frozenset(
    {
        *NK_LOCK_FILENAMES,
        ".bootstrap_fast_cache.json",
        ".fast_stat_cache.json",
        ".session_state.json",
        "session_anchor.jsonl",
        "DECISIONS.md",
    }
)
_LF_SHA256_CACHE: Dict[Tuple[str, int, int], str] = {}
_LF_SHA256_CACHE_LOCK = threading.Lock()
_LF_SHA256_CACHE_MAX = 4096
_ORIG_IS_REPARSE_ENTRY = is_reparse_entry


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
    """Calcola lo SHA-256 del file normalizzando CRLF in LF con cache memoizzata su stat."""
    p_obj = Path(file_path)
    cache_key, cached = _lookup_lf_cache(p_obj)
    if cached is not None:
        return cached
    digest = compute_lf_sha256_bytes(p_obj.read_bytes())
    _store_lf_cache(cache_key, digest)
    return digest


_ORIG_COMPUTE_LF_SHA256 = compute_lf_sha256


def _compute_lf_sha256_from_stat(entry_path: str, st: os.stat_result) -> str:
    key: Tuple[str, int, int] = (
        os.path.normcase(os.path.abspath(entry_path)),
        int(st.st_mtime_ns),
        int(st.st_size),
    )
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


def _handle_scan_entry(
    entry: Any,
    prefix: str,
    hashes: Dict[str, str],
    stack: List[Tuple[str, str]],
    use_fast_rep: bool,
    use_fast_sha: bool,
) -> None:
    name = entry.name
    if name in _SCAN_IGNORED_PARTS:
        return
    rel, st = f"{prefix}{name}", entry.stat(follow_symlinks=False)
    is_rep = (
        (entry.is_symlink() or is_reparse_stat(st))
        if use_fast_rep
        else is_reparse_entry(Path(entry.path))
    )
    if is_rep:
        raise ValueError(f"Symlink o reparse point vietato in oracle_lock scan: {rel}")
    if stat.S_ISDIR(st.st_mode):
        stack.append((entry.path, f"{rel}/"))
    elif (
        stat.S_ISREG(st.st_mode)
        and name not in _SCAN_IGNORED_NAMES
        and os.path.splitext(name)[1].lower() not in _SCAN_IGNORED_SUFFIXES
    ):
        hashes[rel] = (
            _compute_lf_sha256_from_stat(entry.path, st)
            if use_fast_sha
            else compute_lf_sha256(Path(entry.path))
        )


def _scan_dir_step(
    cur_dir: str,
    prefix: str,
    hashes: Dict[str, str],
    stack: List[Tuple[str, str]],
    use_fast_rep: bool,
    use_fast_sha: bool,
) -> None:
    with os.scandir(win_long_path(cur_dir)) as it:
        for entry in it:
            _handle_scan_entry(entry, prefix, hashes, stack, use_fast_rep, use_fast_sha)


def scan_directory_lf_hashes(target_dir: Path) -> Dict[str, str]:
    """Scansiona deterministicamente una directory via os.scandir rifiutando symlink/reparse."""
    resolved_dir = _assert_non_reparse_dir(target_dir)
    if not resolved_dir.is_dir():
        return {}
    hashes: Dict[str, str] = {}
    use_fast_rep = is_reparse_entry is _ORIG_IS_REPARSE_ENTRY
    use_fast_sha = compute_lf_sha256 is _ORIG_COMPUTE_LF_SHA256
    stack: List[Tuple[str, str]] = [(str(resolved_dir), "")]
    while stack:
        _scan_dir_step(*stack.pop(), hashes, stack, use_fast_rep, use_fast_sha)
    return dict(sorted(hashes.items()))


def acquire_lock_mutex_state(target_root: Path) -> Tuple[Optional[int], bool, Optional[str]]:
    """Acquisisce il Named Mutex Win32 per oracle_lock.json (API pubblica cross-package)."""
    if sys.platform != "win32":
        return None, True, None
    mutex_name = get_named_mutex_name(target_root.resolve(), "Local\\NK_OracleLock", chars=12)
    handle, acquired, err = create_or_open_named_mutex(mutex_name, wait_ms=5000)
    return handle, bool(acquired), err


_acquire_lock_mutex_state = acquire_lock_mutex_state


def _current_verify_ops() -> OracleVerifyOps:
    return OracleVerifyOps(
        reparse_fn=is_reparse_entry,
        compute_sha_fn=compute_lf_sha256,
        eol_match_fn=sha256_eol_matches,
        scan_dir_fn=scan_directory_lf_hashes,
    )


def verify_oracle_lock_manifest(
    lock_file: Union[str, Path],
    target_root: Union[str, Path],
    current_map: Optional[Dict[str, str]] = None,
    *,
    require_hmac: Optional[bool] = None,
) -> Dict[str, Any]:
    """Verifica oracle_lock.json (e sigillo EX-06 gov-seal-v1 se governance_lock)."""
    raw_target = Path(target_root)
    ops = _current_verify_ops()
    if ops.reparse_fn(raw_target):
        return {
            "status": "FAIL: oracle_lock mismatch",
            "passed": False,
            "mismatches": [f"reparse_point_target_root:{raw_target}"],
        }
    return verify_oracle_lock_with_ops(
        Path(lock_file),
        raw_target.resolve(),
        current_map,
        ops,
        require_hmac=require_hmac,
    )


def write_oracle_lock_manifest(
    lock_file: Union[str, Path],
    target_root: Union[str, Path],
    files_map: Dict[str, str],
    *,
    sign_hmac: bool = False,
    hmac_key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Scrive atomicamente oracle_lock.json (e sigillo EX-06 gov-seal-v1 se governance_lock)."""
    return write_oracle_lock_with_ops(
        lock_file,
        target_root,
        files_map,
        _current_verify_ops(),
        sign_hmac=sign_hmac,
        hmac_key_path=hmac_key_path,
    )


__all__ = [
    "GOV_LOCK_EXTRA_REPO_FILES",
    "GOV_MANIFEST_SCHEMA_VERSION",
    "GOV_SEAL_SCHEMA_VERSION",
    "FailClosedNamedMutex",
    "OracleVerifyOps",
    "acquire_lock_mutex_state",
    "advance_queue_lane",
    "archive_queue_state",
    "build_governance_manifest_dict",
    "build_oracle_lock_payload_dict",
    "clear_lf_sha256_cache",
    "clear_stop_queue_sentinel",
    "collect_extra_governance_tcb_hashes",
    "compute_combined_sha256",
    "compute_lf_sha256",
    "compute_lf_sha256_bytes",
    "create_or_open_named_mutex",
    "ensure_governance_lock_hmac_key",
    "flush_queue_sync",
    "get_named_mutex_name",
    "has_forbidden_inline_hmac",
    "has_oracle_sibling_scope",
    "is_repo_batch_lock_held",
    "is_stop_queue_requested",
    "list_queue_archives_safe",
    "load_queue_state",
    "pause_queue_compact",
    "pause_queue_ls_unreachable",
    "pause_queue_tier_c",
    "quarantine_corrupt_queue_file",
    "read_queue_state",
    "read_queue_status",
    "release_win32_mutex",
    "repo_path_hash12",
    "requires_governance_hmac",
    "resolve_governance_lock_hmac_key_path",
    "resolve_local_appdata_dir",
    "resolve_queue_hmac_key_path",
    "resolve_queue_path",
    "resolve_stop_queue_sentinel_path",
    "resolve_temp_only_env_override",
    "resume_queue",
    "resume_queue_compact",
    "resume_queue_tier_c",
    "save_queue_state",
    "scan_directory_lf_hashes",
    "sha256_eol_matches",
    "stop_queue",
    "verify_governance_lock_seal",
    "verify_oracle_lock_manifest",
    "write_governance_lock_seal",
    "write_oracle_lock_manifest",
    "write_stop_queue_sentinel",
]
