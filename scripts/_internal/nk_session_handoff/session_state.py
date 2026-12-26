# -*- coding: utf-8 -*-
# [ROLE]: Workspace state hashing, atomic 2PC commit, git dirty check, and baseline resolution.
"""Stato workspace, hash SHA-256, commit atomico, retention e baseline per nk_session_handoff."""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.io import (
    atomic_write_text,
    is_reparse_entry,  # noqa: F401
)
from _internal.nk_common.lane_leases import get_active_leased_conversation_ids  # noqa: F401
from _internal.nk_common.lane_registry import list_active_lanes  # noqa: F401
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    get_named_mutex_name,
    resolve_local_appdata_dir,  # noqa: F401
)
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates  # noqa: F401
from _internal.nk_session_handoff.baseline_evidence import (
    _FLAT_TEST_KEYS,  # noqa: F401
    _METRIC_TEST_KEYS,  # noqa: F401
    build_pytest_artifact_candidates,
    extract_baseline_pair,
    extract_pass_rate_from_baseline,
    extract_passing_pytest_count,
    is_finite_number,
    is_nonbool_int,
    read_disk_baseline_fallback,
    try_read_live_pytest_artifact,
)
from _internal.nk_session_handoff.constants import (  # noqa: F401
    _BASELINE_LOCK,
    _BASELINE_MEMO,
    _EXCLUDED_STATE_DIRS,
    _EXCLUDED_STATE_FILENAMES,
    _FILE_HASH_LOCK,
    _FILE_HASH_MEMO,
    _SAFE_SESSION_CONV_ID_RE,
    _SKIP_STATE_REL_DIRS,
    _SKIP_STATE_REL_FILES,
    _parse_optional_turn,
    _parse_ts_ns_value,
    _sanitize_ste100_inline,
    _workspace_root,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.session_retention import (  # noqa: F401
    SESSION_RETENTION_LIMIT,
    _INACTIVE_TREE_STATUSES,
    _ORCH_CID_KEYS,
    _ORCH_LIST_KEYS,
    _add_valid_cid,
    _collect_active_lane_cids,
    _collect_orch_tree_active_cids,
    _extract_cids_from_orch_dict,
    _extract_cids_from_orch_list,
    _extract_cids_from_orch_node,
    _is_session_dir_removable,
    _is_valid_active_cid,
    _iter_orch_tree_files,
    _resolve_session_retention_keep,
    prune_session_tracking_dirs,
)

try:
    from win32_2pc_engine import (  # noqa: F401
        TwoPhaseCommitEngine,
        Win32NamedMutex,
        get_repo_batch_mutex_name,
    )
except ImportError:
    from scripts.win32_2pc_engine import (  # type: ignore[no-redef]  # noqa: F401
        TwoPhaseCommitEngine,
        Win32NamedMutex,
        get_repo_batch_mutex_name,
    )

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_PARENT_MODS = (
    "_internal.nk_session_handoff.session_state",
    "scripts._internal.nk_session_handoff.session_state",
)
_ORIG_WORKSPACE_ROOT = _workspace_root
_ORIG_SUBPROCESS = subprocess
_DELEGATED_ES_PRIV = frozenset(("_read_fastguard_session_start_ns", "_read_fastguard_ts_from_file"))


def __getattr__(name: str) -> Any:
    """Delega in modo pigro i helper privati spostati in ecosystem_scanner o handoff_engine."""
    if name in _DELEGATED_ES_PRIV:
        return getattr(
            importlib.import_module("_internal.nk_session_handoff.ecosystem_scanner"), name
        )
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def is_session_dir_protected(
    root: Union[str, Path], cid: str, sess_path: Optional[Union[str, Path]] = None
) -> bool:
    """Delega is_session_dir_protected a handoff_engine per compatibilita firme."""
    from _internal.nk_session_handoff.handoff_engine import is_session_dir_protected as _fn

    return _fn(root, cid, sess_path)


def write_session_isolated_files(
    root: Union[str, Path],
    sess_dir: Optional[Path],
    filename: str,
    payload_bytes: bytes,
    latest_file: Optional[Path] = None,
    *,
    already_locked: bool = False,
) -> Optional[Path]:
    """Delega write_session_isolated_files a handoff_engine per compatibilita firme."""
    from _internal.nk_session_handoff.handoff_engine import write_session_isolated_files as _fn

    return _fn(root, sess_dir, filename, payload_bytes, latest_file, already_locked=already_locked)


def verify_anchor_commit_train_coherence(
    root: Union[str, Path], anchor_rec: Optional[Mapping[str, Any]]
) -> Dict[str, Any]:
    """Delega verify_anchor_commit_train_coherence a handoff_engine per compatibilita firme."""
    from _internal.nk_session_handoff.handoff_engine import (
        verify_anchor_commit_train_coherence as _fn,
    )

    return _fn(root, anchor_rec)


def classify_lane_staging_rel(
    repo_root: Union[str, Path], rel_sub: str, own_cids: Iterable[str]
) -> Optional[str]:
    """Delega classify_lane_staging_rel a ecosystem_scanner per compatibilita firme."""
    from _internal.nk_session_handoff.ecosystem_scanner import classify_lane_staging_rel as _fn

    return _fn(repo_root, rel_sub, own_cids)


def resolve_lane_prod_counterpart(repo_root: Union[str, Path], rel_sub: str) -> Path:
    """Delega resolve_lane_prod_counterpart a ecosystem_scanner per compatibilita firme."""
    from _internal.nk_session_handoff.ecosystem_scanner import resolve_lane_prod_counterpart as _fn

    return _fn(repo_root, rel_sub)


def _parent_attr(name: str, local_val: Any, orig_val: Any) -> Any:
    """Risolve un simbolo consentendo monkeypatch sia locale sia su session_state."""
    return (
        local_val
        if local_val is not orig_val
        else resolve_facade_attr(_PARENT_MODS, name, local_val)
    )


_is_num = is_finite_number
_extract_pass_rate_from_baseline = extract_pass_rate_from_baseline
_extract_baseline_pair = extract_baseline_pair
_is_nonbool_int = is_nonbool_int
_build_pytest_artifact_candidates = build_pytest_artifact_candidates
_extract_passing_pytest_count = extract_passing_pytest_count
_try_read_live_pytest_artifact = try_read_live_pytest_artifact
_read_disk_baseline_fallback = read_disk_baseline_fallback


_ORIG_EXTRACT_BASELINE_PAIR = _extract_baseline_pair


def _read_baseline_data(root_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Carica quality_baseline.json con memoizzazione breve protetta da lock."""
    ws_fallback = _parent_attr("_workspace_root", _workspace_root, _ORIG_WORKSPACE_ROOT)
    eff_ws_root = Path(resolve_facade_attr(_FACADES, "_workspace_root", ws_fallback))
    base = (root_dir or eff_ws_root).resolve()
    key, now = str(base), time.time()
    with _BASELINE_LOCK:
        cached = _BASELINE_MEMO.get(key)
        if cached is not None and (now - cached[0]) < 1.0:
            return cached[1]
    rel_p = Path("nk_tracking") / "quality_baseline.json"
    for cand in (
        base / ".staging" / rel_p,
        base / rel_p,
        eff_ws_root / ".staging" / rel_p,
        eff_ws_root / rel_p,
    ):
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            with _BASELINE_LOCK:
                _BASELINE_MEMO[key] = (now, data)
            return data
    return {}


_ORIG_READ_BASELINE_DATA = _read_baseline_data


def _read_baseline_tests_count(root_dir: Optional[Path] = None) -> int:
    """Legge il numero totale di Golden Tests da quality_baseline.json senza fallback obsoleti."""
    read_fn = _parent_attr("_read_baseline_data", _read_baseline_data, _ORIG_READ_BASELINE_DATA)
    pair_fn = _parent_attr(
        "_extract_baseline_pair", _extract_baseline_pair, _ORIG_EXTRACT_BASELINE_PAIR
    )
    tot, _ = pair_fn(read_fn(root_dir))
    return tot if tot is not None else 0


def _read_baseline_pass_rate(root_dir: Optional[Path] = None) -> float:
    """Estrae il pass rate da quality_baseline.json."""
    read_fn = _parent_attr("_read_baseline_data", _read_baseline_data, _ORIG_READ_BASELINE_DATA)
    pair_fn = _parent_attr(
        "_extract_baseline_pair", _extract_baseline_pair, _ORIG_EXTRACT_BASELINE_PAIR
    )
    return pair_fn(read_fn(root_dir))[1]


def _hash_file_cached(file_path: Path) -> str:
    """Calcola SHA-256 con memoizzazione thread-safe in-process (mtime_ns, fsize)."""
    abs_key = str(file_path)
    try:
        st = file_path.stat()
    except OSError:
        return ""
    with _FILE_HASH_LOCK:
        hit = _FILE_HASH_MEMO.get(abs_key)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    try:
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
    except OSError:
        return ""
    with _FILE_HASH_LOCK:
        _FILE_HASH_MEMO[abs_key] = (st.st_mtime_ns, st.st_size, digest)
    return digest


_ORIG_HASH_FILE_CACHED = _hash_file_cached


def _scan_staging_dir_entries(
    cur_dir: Path, staging_dir: Path, stack: List[Path], rel_entries: List[Tuple[str, Path]]
) -> None:
    try:
        with os.scandir(cur_dir) as it:
            entries = list(it)
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name in (".gitkeep", "__pycache__") or name.endswith((".pyc", ".pyo")):
            continue
        if entry.is_dir(follow_symlinks=False):
            stack.append(Path(entry.path))
        elif entry.is_file(follow_symlinks=False):
            ep = Path(entry.path)
            rel_entries.append((ep.relative_to(staging_dir).as_posix(), ep))


def _compute_staging_state_sha256(target_root: Path) -> str:
    """Calcola SHA-256 deterministico dei file correnti in .staging/."""
    staging_dir = target_root / ".staging"
    if not staging_dir.is_dir():
        return hashlib.sha256(b"CLEAN_STAGING").hexdigest()
    rel_entries: List[Tuple[str, Path]] = []
    stack: List[Path] = [staging_dir]
    while stack:
        _scan_staging_dir_entries(stack.pop(), staging_dir, stack, rel_entries)
    if not rel_entries:
        return hashlib.sha256(b"CLEAN_STAGING").hexdigest()
    hash_fn = _parent_attr("_hash_file_cached", _hash_file_cached, _ORIG_HASH_FILE_CACHED)
    hasher = hashlib.sha256()
    for rel_str, ep in sorted(rel_entries, key=lambda item: item[0]):
        hasher.update(f"{rel_str}\x00{hash_fn(ep)}\n".encode("utf-8"))
    return hasher.hexdigest()


def _scan_dirty_dir(cur_dir: Path, stack: List[Path]) -> bool:
    try:
        with os.scandir(cur_dir) as it:
            entries = list(it)
    except OSError:
        return False
    for entry in entries:
        if entry.name == ".gitkeep":
            continue
        if entry.is_file(follow_symlinks=False):
            return True
        if entry.is_dir(follow_symlinks=False):
            stack.append(Path(entry.path))
    return False


def _has_dirty_staging_inprocess(repo_dir: Path) -> bool:
    """Rileva in-process eventuali artefatti non promossi in .staging."""
    staging_dir = repo_dir / ".staging"
    if not staging_dir.is_dir():
        return False
    stack: List[Path] = [staging_dir]
    while stack:
        if _scan_dirty_dir(stack.pop(), stack):
            return True
    return False


def _state_memo_cache_path(resolved_root: Path) -> Path:
    """Restituisce il percorso in TEMP per la cache stat->sha256 del workspace."""
    norm = str(resolved_root).lower().replace("/", "\\").rstrip("\\")
    key = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return (
        Path(tempfile.gettempdir())
        / "nk_cache"
        / "handoff_memo"
        / f"nk_handoff_sha_memo_{key}.json"
    )


def _prune_handoff_memo_cache(cache_dir: Path, max_files: int = 32) -> None:
    """Mantiene al massimo max_files memo SHA piu' recenti nella directory cache."""
    entries: List[Tuple[int, str, Path]] = []
    try:
        for entry in cache_dir.glob("*.json"):
            try:
                entries.append((entry.stat().st_mtime_ns, entry.name, entry))
            except OSError:
                continue
    except OSError:
        return
    for _, _, stale in sorted(entries, key=lambda item: (item[0], item[1]), reverse=True)[
        max_files:
    ]:
        try:
            stale.unlink()
        except OSError:
            pass


def get_handoff_state_mutex_name(target_path: Path) -> str:
    """Restituisce il nome mutex dedicato a handoff/anchor isolato da NK_RepoBatchLock."""
    return get_named_mutex_name(target_path, "Global\\NK_HandoffState", chars=16)


def select_auto_checkpoint_template(dirty_staging: bool, turn: Optional[int] = None) -> str:
    """Seleziona Template 11 su dirty_staging o 1<=turn<=4, altrimenti Template 12."""
    turn_val = _parse_optional_turn(turn)
    return (
        "Template 11"
        if (bool(dirty_staging) or (turn_val is not None and 1 <= turn_val <= 4))
        else "Template 12"
    )


def _handoff_memo_mutex_name(cache_file: Path) -> str:
    return f"Local\\NK_HandoffMemo_{cache_file.stem.removeprefix('nk_handoff_sha_memo_')}"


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


def _match_disk_memo_digest(dh: Any, mtime_ns: int, fsize: int) -> Optional[str]:
    if (
        isinstance(dh, list)
        and len(dh) == 3
        and dh[0] == mtime_ns
        and dh[1] == fsize
        and isinstance(dh[2], str)
    ):
        return dh[2]
    return None


def _resolve_workspace_file_sha(
    entry: os.DirEntry[str],
    rel_file: str,
    now_ns: int,
    disk_memo: Dict[str, List[Any]],
) -> Tuple[str, bool]:
    st = entry.stat(follow_symlinks=False)
    mtime_ns, fsize, abs_key = st.st_mtime_ns, st.st_size, entry.path
    is_settled = (now_ns - mtime_ns) > 2_000_000_000
    with _FILE_HASH_LOCK:
        memo_hit = _FILE_HASH_MEMO.get(abs_key)
    if is_settled and memo_hit is not None and memo_hit[0] == mtime_ns and memo_hit[1] == fsize:
        return memo_hit[2], False
    if (
        is_settled
        and (disk_sha := _match_disk_memo_digest(disk_memo.get(rel_file), mtime_ns, fsize))
        is not None
    ):
        with _FILE_HASH_LOCK:
            _FILE_HASH_MEMO[abs_key] = (mtime_ns, fsize, disk_sha)
        return disk_sha, False
    digest = hashlib.sha256(Path(abs_key).read_bytes()).hexdigest()
    with _FILE_HASH_LOCK:
        _FILE_HASH_MEMO[abs_key] = (mtime_ns, fsize, digest)
    disk_memo[rel_file] = [mtime_ns, fsize, digest]
    return digest, True


def _process_workspace_state_entry(
    entry: os.DirEntry[str],
    rel_dir: str,
    skip_prefixes: Tuple[str, ...],
    now_ns: int,
    stack: List[Tuple[Path, str]],
    files_map: Dict[str, str],
    disk_memo: Dict[str, List[Any]],
) -> bool:
    name = entry.name
    sub_rel = f"{rel_dir}/{name}" if rel_dir else name
    if entry.is_dir(follow_symlinks=False):
        if (
            name not in _EXCLUDED_STATE_DIRS
            and sub_rel not in _SKIP_STATE_REL_DIRS
            and not sub_rel.startswith(skip_prefixes)
        ):
            stack.append((Path(entry.path), sub_rel))
        return False
    if not entry.is_file(follow_symlinks=False) or name in _EXCLUDED_STATE_FILENAMES:
        return False
    if sub_rel in _SKIP_STATE_REL_FILES or sub_rel.startswith(skip_prefixes):
        return False
    digest, dirty = _resolve_workspace_file_sha(entry, sub_rel, now_ns, disk_memo)
    files_map[sub_rel] = digest
    return dirty


def _scan_workspace_dir_state(
    cur_dir: Path,
    rel_dir: str,
    skip_prefixes: Tuple[str, ...],
    now_ns: int,
    stack: List[Tuple[Path, str]],
    files_map: Dict[str, str],
    disk_memo: Dict[str, List[Any]],
) -> bool:
    try:
        entries = list(os.scandir(cur_dir))
    except OSError:
        return False
    dirty = False
    for entry in entries:
        try:
            if _process_workspace_state_entry(
                entry, rel_dir, skip_prefixes, now_ns, stack, files_map, disk_memo
            ):
                dirty = True
        except OSError:
            continue
    return dirty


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
    skip_prefixes = tuple(f"{d}/" for d in _SKIP_STATE_REL_DIRS)
    while stack:
        cur_dir, rel_dir = stack.pop()
        if _scan_workspace_dir_state(
            cur_dir, rel_dir, skip_prefixes, now_ns, stack, files_map, disk_memo
        ):
            memo_dirty = True
    if memo_dirty and len(files_map) >= 16:
        _write_handoff_memo_locked(cache_file, disk_memo)
    return hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()


def write_bytes_via_2pc_locked(dst: Path, raw_bytes: bytes) -> None:
    """Scrive atomicamente raw_bytes su dst via TwoPhaseCommitEngine con mutex gia acquisiti."""
    dst_resolved = Path(dst).resolve()
    dst_resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dst_resolved.parent,
            prefix=f".tmp_{dst_resolved.name}_",
            suffix=".tmp",
            delete=False,
        ) as tf:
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
        else Win32NamedMutex(
            get_handoff_state_mutex_name(root_resolved), timeout_ms=timeout_ms, is_path=False
        )
    )
    with state_ctx, Win32NamedMutex(dst_resolved, timeout_ms=timeout_ms, is_path=True):
        write_bytes_via_2pc_locked(dst_resolved, raw_bytes)


def _check_git_dirty_fast(
    repo_dir: Path, git_exe: str, stash_output_dir: Optional[str] = None
) -> Tuple[bool, Optional[str]]:
    """Controlla lo stato git su richiesta esplicita."""
    if not (repo_dir / ".git").exists():
        return _has_dirty_staging_inprocess(repo_dir), None
    git_env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(repo_dir.parent)}
    sp_mod = (
        subprocess
        if subprocess is not _ORIG_SUBPROCESS
        else resolve_facade_attr(_FACADES, "subprocess", subprocess)
    )
    try:
        status_out = sp_mod.check_output(
            [git_exe, "-C", str(repo_dir), "status", "--porcelain", "--untracked-files=no"],
            universal_newlines=True,
            stderr=sp_mod.DEVNULL,
            env=git_env,
            timeout=15.0,
        )
        if status_out.strip():
            stash_patch: Optional[str] = None
            if stash_output_dir:
                stash_dir = os.path.join(stash_output_dir, "stashes")
                os.makedirs(stash_dir, exist_ok=True)
                stash_patch = os.path.join(stash_dir, f"stash_{int(time.time())}.patch")
                with open(stash_patch, "w", encoding="utf-8") as patch_f:
                    sp_mod.call(
                        [git_exe, "-C", str(repo_dir), "diff"],
                        stdout=patch_f,
                        stderr=sp_mod.DEVNULL,
                        env=git_env,
                        timeout=15.0,
                    )
            return True, stash_patch
    except (OSError, subprocess.SubprocessError):
        return _has_dirty_staging_inprocess(repo_dir), None
    return _has_dirty_staging_inprocess(repo_dir), None


def resolve_baseline_verification_source(
    repo_root: Path, conversation_id: str, session_start_ns: int = 0
) -> Tuple[int, float, bool, str]:
    """Verifica evidenza pytest live scoped per repository/sessione o baseline su disco."""
    from _internal.nk_session_handoff.ecosystem_scanner import _read_fastguard_session_start_ns

    repo_res, cid_s = Path(repo_root).resolve(), str(conversation_id or "").strip()
    sess_dir = resolve_session_tracking_dir(repo_res, cid_s)
    sess_start_ns = (
        session_start_ns if (_is_nonbool_int(session_start_ns) and session_start_ns > 0) else 0
    )
    if sess_start_ns <= 0 and cid_s:
        sess_start_ns = _read_fastguard_session_start_ns(repo_res, cid_s)
    cands, shared_set = _build_pytest_artifact_candidates(repo_res, sess_dir)
    for cand in cands:
        if (
            passed := _try_read_live_pytest_artifact(
                cand, cand in shared_set, sess_start_ns, repo_res.name
            )
        ) is not None:
            return passed, 100.0, True, "LIVE_PYTEST_ARTIFACT"
    if (disk_pair := _read_disk_baseline_fallback(repo_res)) is not None:
        return disk_pair[0], disk_pair[1], False, "DISK_BASELINE_UNVERIFIED_IN_SESSION"
    return 0, 0.0, False, "FALLBACK_UNVERIFIED"


__all__ = [
    "SESSION_RETENTION_LIMIT",
    "TwoPhaseCommitEngine",
    "Win32NamedMutex",
    "build_pytest_artifact_candidates",
    "classify_lane_staging_rel",
    "extract_baseline_pair",
    "extract_pass_rate_from_baseline",
    "extract_passing_pytest_count",
    "get_active_leased_conversation_ids",
    "get_handoff_state_mutex_name",
    "get_repo_batch_mutex_name",
    "is_finite_number",
    "is_nonbool_int",
    "is_reparse_entry",
    "is_session_dir_protected",
    "iter_hooks_temp_dir_candidates",
    "list_active_lanes",
    "prune_session_tracking_dirs",
    "read_disk_baseline_fallback",
    "resolve_baseline_verification_source",
    "resolve_lane_prod_counterpart",
    "resolve_local_appdata_dir",
    "select_auto_checkpoint_template",
    "try_read_live_pytest_artifact",
    "verify_anchor_commit_train_coherence",
    "write_bytes_via_2pc_locked",
    "write_session_isolated_files",
]
