# -*- coding: utf-8 -*-
"""Stato del workspace, hash SHA-256, commit atomico e baseline per nk_session_handoff."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil  # noqa: F401
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.facade_boot import resolve_facade_attr
from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.lane_leases import get_active_leased_conversation_ids  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.win32_mutex import get_named_mutex_name, repo_path_hash12  # noqa: F401
from _internal.nk_session_handoff.constants import (  # noqa: F401
    _BASELINE_LOCK, _BASELINE_MEMO, _EXCLUDED_STATE_DIRS, _EXCLUDED_STATE_FILENAMES,
    _FILE_HASH_LOCK, _FILE_HASH_MEMO, _SAFE_SESSION_CONV_ID_RE,
    _SKIP_STATE_REL_DIRS, _SKIP_STATE_REL_FILES, _dir_latest_activity_ns,
    _entry_mtime_ns, _parse_optional_turn, _parse_ts_ns_value, _prune_handoff_memo_cache,
    _sanitize_ste100_inline, _scan_session_dir_candidate, _select_retained_session_names,
    _state_memo_cache_path, _workspace_root, resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.lane_isolation import (  # noqa: F401
    is_session_dir_protected,
    write_session_isolated_files,
)
from _internal.nk_session_handoff.session_state_helpers import (  # noqa: F401
    SESSION_RETENTION_LIMIT,
    _FACADES,
    _FLAT_TEST_KEYS,
    _METRIC_TEST_KEYS,
    _compute_staging_state_sha256,
    _extract_baseline_pair,
    _has_dirty_staging_inprocess,
    _hash_file_cached,
    _is_session_dir_removable,
    _read_baseline_data,
    _read_baseline_pass_rate,
    _read_baseline_tests_count,
    _read_fastguard_session_start_ns,
    get_handoff_state_mutex_name,
    prune_session_tracking_dirs,
    select_auto_checkpoint_template,
)

try:
    from win32_2pc_engine import TwoPhaseCommitEngine, Win32NamedMutex, get_repo_batch_mutex_name  # noqa: F401
except ImportError:
    from scripts.win32_2pc_engine import (  # type: ignore[no-redef]  # noqa: F401
        TwoPhaseCommitEngine, Win32NamedMutex, get_repo_batch_mutex_name,
    )


def _handoff_memo_mutex_name(cache_file: Path) -> str:
    key = cache_file.stem.removeprefix("nk_handoff_sha_memo_")
    return f"Local\\NK_HandoffMemo_{key}"


def _read_handoff_memo_locked(cache_file: Path) -> Dict[str, List[Any]]:
    try:
        with FailClosedNamedMutex(_handoff_memo_mutex_name(cache_file), wait_ms=5000):
            if cache_file.is_file():
                loaded = json.loads(cache_file.read_text(encoding="utf-8"))
                return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError, TypeError, json.JSONDecodeError, TimeoutError):
        return {}
    return {}


def _write_handoff_memo_locked(cache_file: Path, disk_memo: Dict[str, List[Any]]) -> bool:
    try:
        with FailClosedNamedMutex(_handoff_memo_mutex_name(cache_file), wait_ms=5000):
            ok, _ = atomic_write_text(
                cache_file,
                json.dumps(disk_memo, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
                fsync_data=False,
            )
            if ok:
                _prune_handoff_memo_cache(cache_file.parent, max_files=32)
            return bool(ok)
    except (OSError, ValueError, TypeError, json.JSONDecodeError, TimeoutError):
        return False


def _compute_workspace_state_sha256(root: Path) -> str:
    """Calcola l'hash SHA-256 deterministico dello stato dei file."""
    resolved = root.resolve()
    if not resolved.exists():
        return hashlib.sha256(b"{}").hexdigest()
    cache_file = _state_memo_cache_path(resolved)
    disk_memo = _read_handoff_memo_locked(cache_file)
    files_map: Dict[str, str] = {}
    memo_dirty, now_ns = False, time.time_ns()
    stack: List[Tuple[Path, str]] = [(resolved, "")]
    skip_dirs, skip_files = _SKIP_STATE_REL_DIRS, _SKIP_STATE_REL_FILES
    skip_prefixes = tuple(f"{d}/" for d in skip_dirs)
    while stack:
        cur_dir, rel_dir = stack.pop()
        try:
            entries = list(os.scandir(cur_dir))
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if name not in _EXCLUDED_STATE_DIRS:
                        sub_rel = f"{rel_dir}/{name}" if rel_dir else name
                        if sub_rel not in skip_dirs and not sub_rel.startswith(skip_prefixes):
                            stack.append((Path(entry.path), sub_rel))
                elif entry.is_file(follow_symlinks=False) and name not in _EXCLUDED_STATE_FILENAMES:
                    rel_file = f"{rel_dir}/{name}" if rel_dir else name
                    if rel_file in skip_files or rel_file.startswith(skip_prefixes):
                        continue
                    st = entry.stat(follow_symlinks=False)
                    mtime_ns, fsize, abs_key = st.st_mtime_ns, st.st_size, entry.path
                    is_settled = (now_ns - mtime_ns) > 2_000_000_000
                    with _FILE_HASH_LOCK:
                        memo_hit = _FILE_HASH_MEMO.get(abs_key)
                    if is_settled and memo_hit is not None and memo_hit[0] == mtime_ns and memo_hit[1] == fsize:
                        files_map[rel_file] = memo_hit[2]
                        continue
                    dh = disk_memo.get(rel_file)
                    if is_settled and isinstance(dh, list) and len(dh) == 3 and dh[0] == mtime_ns and dh[1] == fsize and isinstance(dh[2], str):
                        with _FILE_HASH_LOCK:
                            _FILE_HASH_MEMO[abs_key] = (mtime_ns, fsize, dh[2])
                        files_map[rel_file] = dh[2]
                        continue
                    digest = hashlib.sha256(Path(abs_key).read_bytes()).hexdigest()
                    with _FILE_HASH_LOCK:
                        _FILE_HASH_MEMO[abs_key] = (mtime_ns, fsize, digest)
                    disk_memo[rel_file] = [mtime_ns, fsize, digest]
                    memo_dirty, files_map[rel_file] = True, digest
            except OSError:
                continue
    if memo_dirty and len(files_map) >= 16:
        _write_handoff_memo_locked(cache_file, disk_memo)
    return hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()


def write_bytes_via_2pc_locked(dst: Path, raw_bytes: bytes) -> None:
    """Scrive atomicamente raw_bytes su dst via TwoPhaseCommitEngine assumendo mutex gia' acquisiti."""
    dst_resolved = Path(dst).resolve()
    dst_resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=dst_resolved.parent, prefix=f".tmp_{dst_resolved.name}_", suffix=".tmp", delete=False) as tf:
            tmp_path = Path(tf.name)
            tf.write(raw_bytes)
            tf.flush()
            os.fsync(tf.fileno())
        if not TwoPhaseCommitEngine()._execute_atomic_commit(tmp_path, dst_resolved):
            raise OSError(f"Atomic commit fallito su {dst_resolved}")
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _atomic_commit_bytes(
    root: Path, dst: Path, raw_bytes: bytes, timeout_ms: int = 2000, *, already_locked: bool = False
) -> None:
    """Scrive atomicamente artefatti handoff sotto mutex dedicato Global\\NK_HandoffState."""
    root_resolved, dst_resolved = Path(root).resolve(), Path(dst).resolve()
    state_ctx = (
        contextlib.nullcontext()
        if already_locked
        else Win32NamedMutex(get_handoff_state_mutex_name(root_resolved), timeout_ms=timeout_ms, is_path=False)
    )
    with (
        state_ctx,
        Win32NamedMutex(dst_resolved, timeout_ms=timeout_ms, is_path=True),
    ):
        write_bytes_via_2pc_locked(dst_resolved, raw_bytes)


def _check_git_dirty_fast(repo_dir: Path, git_exe: str, stash_output_dir: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Controlla lo stato git su richiesta esplicita."""
    if not (repo_dir / ".git").exists():
        return _has_dirty_staging_inprocess(repo_dir), None
    git_env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(repo_dir.parent)}
    sp_mod = resolve_facade_attr(_FACADES, "subprocess", subprocess)
    try:
        status_out = sp_mod.check_output(
            [git_exe, "-C", str(repo_dir), "status", "--porcelain", "--untracked-files=no"],
            universal_newlines=True, stderr=sp_mod.DEVNULL, env=git_env, timeout=15.0,
        )
        if status_out.strip():
            stash_patch: Optional[str] = None
            if stash_output_dir:
                stash_dir = os.path.join(stash_output_dir, "stashes")
                os.makedirs(stash_dir, exist_ok=True)
                stash_patch = os.path.join(stash_dir, f"stash_{int(time.time())}.patch")
                with open(stash_patch, "w", encoding="utf-8") as patch_f:
                    sp_mod.call([git_exe, "-C", str(repo_dir), "diff"], stdout=patch_f, stderr=sp_mod.DEVNULL, env=git_env, timeout=15.0)
            return True, stash_patch
    except Exception:
        pass
    return _has_dirty_staging_inprocess(repo_dir), None


def resolve_baseline_verification_source(
    repo_root: Path, conversation_id: str, session_start_ns: int = 0
) -> Tuple[int, float, bool, str]:
    """Verifica evidenza pytest live scoped per repository/sessione o baseline su disco."""
    repo_res, cid_s = Path(repo_root).resolve(), str(conversation_id or "").strip()
    sess_dir = resolve_session_tracking_dir(repo_res, cid_s)
    sess_start_ns = session_start_ns if (isinstance(session_start_ns, int) and not isinstance(session_start_ns, bool) and session_start_ns > 0) else 0
    if sess_start_ns <= 0 and cid_s:
        sess_start_ns = _read_fastguard_session_start_ns(repo_res, cid_s)
    cands: List[Path] = [sess_dir / n for n in ("pytest_iso_last.json", "pytest_result.json", "live_pytest_result.json")] if sess_dir is not None else []
    diag_env = os.environ.get("NK_DIAGNOSTICS_DIR", "").strip()
    diag_dir = Path(diag_env) if diag_env else (Path(tempfile.gettempdir()) / "nk_diagnostics")
    diag_repo_last = diag_dir / f"pytest_iso_last_{repo_path_hash12(repo_res)}.json"
    diag_last = diag_dir / "pytest_iso_last.json"
    cands.extend([repo_res / "nk_tracking" / "diagnostics" / "pytest_iso_last.json", diag_repo_last, diag_last])
    for cand in cands:
        try:
            is_diag_shared = cand in (diag_repo_last, diag_last)
            if not cand.is_file() or (is_diag_shared and (sess_start_ns <= 0 or cand.stat().st_mtime_ns < sess_start_ns)):
                continue
            data = json.loads(cand.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or (data.get("mirror_dir") and Path(str(data["mirror_dir"])).name != repo_res.name):
                continue
            rc, passed = data.get("exit_code"), data.get("passed")
            if isinstance(rc, int) and not isinstance(rc, bool) and rc == 0 and isinstance(passed, int) and not isinstance(passed, bool) and passed > 0 and data.get("failed", 0) == 0 and data.get("errors", 0) == 0 and data.get("success") is True:
                return passed, 100.0, True, "LIVE_PYTEST_ARTIFACT"
        except Exception:
            continue
    for b_cand in (repo_res / ".staging" / "nk_tracking" / "quality_baseline.json", repo_res / "nk_tracking" / "quality_baseline.json"):
        try:
            if b_cand.is_file() and isinstance(b_data := json.loads(b_cand.read_text(encoding="utf-8")), dict):
                tot_i, pass_f = _extract_baseline_pair(b_data)
                if tot_i is not None:
                    return tot_i, pass_f, False, "DISK_BASELINE_UNVERIFIED_IN_SESSION"
        except Exception:
            continue
    return 0, 0.0, False, "FALLBACK_UNVERIFIED"
