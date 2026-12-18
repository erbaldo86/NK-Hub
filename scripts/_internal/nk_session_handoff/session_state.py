# -*- coding: utf-8 -*-
"""Stato del workspace, hash SHA-256, commit atomico, retention e baseline per nk_session_handoff."""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple, Union

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.io import atomic_write_text, is_reparse_entry
from _internal.nk_common.lane_leases import get_active_leased_conversation_ids
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, get_named_mutex_name, repo_path_hash12, resolve_local_appdata_dir
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_session_handoff.constants import (  # noqa: F401
    _BASELINE_LOCK, _BASELINE_MEMO, _EXCLUDED_STATE_DIRS, _EXCLUDED_STATE_FILENAMES, _FILE_HASH_LOCK, _FILE_HASH_MEMO,
    _SAFE_SESSION_CONV_ID_RE, _SKIP_STATE_REL_DIRS, _SKIP_STATE_REL_FILES, _parse_optional_turn, _parse_ts_ns_value,
    _sanitize_ste100_inline, _workspace_root, resolve_session_tracking_dir,
)

try:
    from win32_2pc_engine import TwoPhaseCommitEngine, Win32NamedMutex, get_repo_batch_mutex_name  # noqa: F401
except ImportError:
    from scripts.win32_2pc_engine import TwoPhaseCommitEngine, Win32NamedMutex, get_repo_batch_mutex_name  # type: ignore[no-redef]  # noqa: F401

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_PARENT_MODS = ("_internal.nk_session_handoff.session_state", "scripts._internal.nk_session_handoff.session_state")
_METRIC_TEST_KEYS = ("unit_tests_total", "total_golden_tests", "tests_total", "tests_passed")
_FLAT_TEST_KEYS = ("total_tests", "golden_tests_count", "unit_tests_total", "tests_total", "passed_tests", "tests_passed")
_ORIG_WORKSPACE_ROOT = _workspace_root
_ORIG_SUBPROCESS = subprocess
SESSION_RETENTION_LIMIT: int = 5
_INACTIVE_TREE_STATUSES = frozenset(("DONE", "COMPLETED", "FAILED", "ABORTED", "CLOSED", "RELEASED", "CANCELLED"))
_ORCH_CID_KEYS = frozenset(("cid", "conversation_id", "conv_id", "worker_cid", "child_cid", "parent_cid", "owner_cid", "orchestrator_cid", "root_cid"))
_ORCH_LIST_KEYS = ("active_cids", "worker_cids", "child_cids", "children", "workers", "nodes", "tasks")
_DELEGATED_ES_PRIV = frozenset(("_read_fastguard_session_start_ns", "_read_fastguard_ts_from_file"))


def __getattr__(name: str) -> Any:
    """Delega in modo pigro i helper privati spostati in ecosystem_scanner o handoff_engine."""
    if name in _DELEGATED_ES_PRIV:
        return getattr(importlib.import_module("_internal.nk_session_handoff.ecosystem_scanner"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def is_session_dir_protected(root: Union[str, Path], cid: str, sess_path: Optional[Union[str, Path]] = None) -> bool:
    """Delega is_session_dir_protected a handoff_engine per compatibilita firme."""
    from _internal.nk_session_handoff.handoff_engine import is_session_dir_protected as _fn
    return _fn(root, cid, sess_path)


def write_session_isolated_files(root: Union[str, Path], sess_dir: Optional[Path], filename: str, payload_bytes: bytes, latest_file: Optional[Path] = None, *, already_locked: bool = False) -> Optional[Path]:
    """Delega write_session_isolated_files a handoff_engine per compatibilita firme."""
    from _internal.nk_session_handoff.handoff_engine import write_session_isolated_files as _fn
    return _fn(root, sess_dir, filename, payload_bytes, latest_file, already_locked=already_locked)


def verify_anchor_commit_train_coherence(root: Union[str, Path], anchor_rec: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Delega verify_anchor_commit_train_coherence a handoff_engine per compatibilita firme."""
    from _internal.nk_session_handoff.handoff_engine import verify_anchor_commit_train_coherence as _fn
    return _fn(root, anchor_rec)


def classify_lane_staging_rel(repo_root: Union[str, Path], rel_sub: str, own_cids: Iterable[str]) -> Optional[str]:
    """Delega classify_lane_staging_rel a ecosystem_scanner per compatibilita firme."""
    from _internal.nk_session_handoff.ecosystem_scanner import classify_lane_staging_rel as _fn
    return _fn(repo_root, rel_sub, own_cids)


def resolve_lane_prod_counterpart(repo_root: Union[str, Path], rel_sub: str) -> Path:
    """Delega resolve_lane_prod_counterpart a ecosystem_scanner per compatibilita firme."""
    from _internal.nk_session_handoff.ecosystem_scanner import resolve_lane_prod_counterpart as _fn
    return _fn(repo_root, rel_sub)


def _parent_attr(name: str, local_val: Any, orig_val: Any) -> Any:
    """Risolve un simbolo consentendo monkeypatch sia locale sia su session_state."""
    return local_val if local_val is not orig_val else resolve_facade_attr(_PARENT_MODS, name, local_val)


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _extract_pass_rate_from_baseline(metrics: Dict[str, Any], data: Dict[str, Any]) -> float:
    rp = metrics.get("unit_tests_pass_pct")
    if isinstance(rp, dict):
        pv = rp.get("value")
    elif _is_num(rp):
        pv = rp
    else:
        pv = next((data[k] for k in ("pass_rate_pct", "pass_rate") if data.get(k) is not None), 100.0)
    return float(pv) if _is_num(pv) else 100.0


def _extract_baseline_pair(data: Dict[str, Any]) -> Tuple[Optional[int], float]:
    """Estrae (tests_count, pass_rate_pct) da un dizionario quality_baseline.json."""
    if not data:
        return None, 100.0
    metrics = data.get("metrics", {}) if isinstance(data.get("metrics"), dict) else {}
    tot_v: Any = next(((rt.get("value") if isinstance(rt, dict) else rt) for k in _METRIC_TEST_KEYS if (rt := metrics.get(k)) is not None), None)
    if tot_v is None:
        tot_v = next((data.get(k) for k in _FLAT_TEST_KEYS if data.get(k) is not None), None)
    tot_i = int(tot_v) if (_is_num(tot_v) and int(tot_v) >= 0) else None
    return tot_i, _extract_pass_rate_from_baseline(metrics, data)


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
    for cand in (base / ".staging" / rel_p, base / rel_p, eff_ws_root / ".staging" / rel_p, eff_ws_root / rel_p):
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
    pair_fn = _parent_attr("_extract_baseline_pair", _extract_baseline_pair, _ORIG_EXTRACT_BASELINE_PAIR)
    tot, _ = pair_fn(read_fn(root_dir))
    return tot if tot is not None else 0


def _read_baseline_pass_rate(root_dir: Optional[Path] = None) -> float:
    """Estrae il pass rate da quality_baseline.json."""
    read_fn = _parent_attr("_read_baseline_data", _read_baseline_data, _ORIG_READ_BASELINE_DATA)
    pair_fn = _parent_attr("_extract_baseline_pair", _extract_baseline_pair, _ORIG_EXTRACT_BASELINE_PAIR)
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


def _scan_staging_dir_entries(cur_dir: Path, staging_dir: Path, stack: List[Path], rel_entries: List[Tuple[str, Path]]) -> None:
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
    return Path(tempfile.gettempdir()) / "nk_cache" / "handoff_memo" / f"nk_handoff_sha_memo_{key}.json"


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
    for _, _, stale in sorted(entries, key=lambda item: (item[0], item[1]), reverse=True)[max_files:]:
        try:
            stale.unlink()
        except OSError:
            pass


def get_handoff_state_mutex_name(target_path: Path) -> str:
    """Restituisce il nome mutex dedicato a handoff/anchor isolato da NK_RepoBatchLock."""
    return get_named_mutex_name(target_path, "Global\\NK_HandoffState", chars=16)


def _is_valid_active_cid(raw: Any) -> Optional[str]:
    clean = str(raw or "").strip() if isinstance(raw, str) else ""
    if not clean or clean.lower() == "auto" or clean.startswith("default_"):
        return None
    return clean if _SAFE_SESSION_CONV_ID_RE.fullmatch(clean) else None


def _add_valid_cid(raw: Any, out: Set[str]) -> bool:
    if (cid := _is_valid_active_cid(raw)) is not None:
        out.add(cid)
        return True
    return False


def _extract_cids_from_orch_node(node: Any, out: Set[str], depth: int = 0) -> None:
    if depth > 6 or node is None:
        return
    if isinstance(node, list):
        for item in node:
            if not _add_valid_cid(item, out) and isinstance(item, (dict, list)):
                _extract_cids_from_orch_node(item, out, depth + 1)
        return
    if not isinstance(node, dict):
        return
    status = str(node.get("status") or "").strip().upper()
    if node.get("active") is False or status in _INACTIVE_TREE_STATUSES:
        return
    for key in _ORCH_CID_KEYS:
        _add_valid_cid(node.get(key), out)
    for lkey in _ORCH_LIST_KEYS:
        if lkey in node:
            _extract_cids_from_orch_node(node.get(lkey), out, depth + 1)


def _iter_orch_tree_files(resolved_root: Path) -> List[Path]:
    dirs: List[Path] = list(iter_hooks_temp_dir_candidates())
    try:
        la_hub = resolve_local_appdata_dir() / "nk_hub"
        if la_hub.is_dir() and not is_reparse_entry(la_hub):
            dirs.append(la_hub)
    except OSError:
        pass
    trk = resolved_root / "nk_tracking"
    dirs.extend((trk, trk / "handoff", trk / "sessions"))
    files: List[Path] = []
    for base in dirs:
        if not base.is_dir() or is_reparse_entry(base):
            continue
        try:
            files.extend(c for c in base.glob("orch_tree_*.json") if c.is_file() and not is_reparse_entry(c))
        except OSError:
            continue
    return files


def _collect_orch_tree_active_cids(resolved_root: Path, filter_cids: Optional[Set[str]] = None) -> Set[str]:
    """Raccoglie i CID worker/swarm attivi dai file orch_tree_*.json validi."""
    found: Set[str] = set()
    for tf in _iter_orch_tree_files(resolved_root):
        try:
            raw = json.loads(tf.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        tree_cids: Set[str] = set()
        _extract_cids_from_orch_node(raw, tree_cids)
        if filter_cids is None or (tree_cids & filter_cids):
            found.update(tree_cids)
    return found


def _collect_active_lane_cids(resolved_root: Path) -> Set[str]:
    cids: Set[str] = set()
    try:
        lanes = list_active_lanes(resolved_root, redact_owner=False)
    except (OSError, ValueError, TimeoutError):
        return cids
    for rec in lanes.values():
        if not isinstance(rec, dict) or rec.get("active") is not True:
            continue
        for key in ("owner_cid", "parent_cid", "claimed_by"):
            _add_valid_cid(rec.get(key), cids)
        for lkey in ("authorized_cids", "child_cids"):
            for raw in (rec.get(lkey) or ()):
                _add_valid_cid(raw, cids)
    return cids


def _is_session_dir_removable(resolved_root: Path, name: str, dir_path: Path, keep_names: set[str]) -> bool:
    """True se la directory di sessione non e protetta da retention, lease o lane."""
    return name not in keep_names and not is_session_dir_protected(resolved_root, name, dir_path)


def _resolve_session_retention_keep(
    resolved_root: Path, candidates: List[Any], active_conversation_id: Optional[str], max_sessions: int, max_age_days: Optional[float],
) -> Optional[set[str]]:
    """Calcola i nomi sessione da preservare (retention count + TTL max_age_days + attive/lease/lane)."""
    from _internal.nk_session_handoff.handoff_engine import _select_retained_session_names
    has_ttl = max_age_days is not None and float(max_age_days) > 0.0
    if not has_ttl and len(candidates) <= max_sessions:
        return None
    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    cutoff_ns = int((time.time() - float(max_age_days) * 86400.0) * 1_000_000_000) if has_ttl else None  # type: ignore[arg-type]
    retain_pool = [row for row in candidates if cutoff_ns is None or row[0] >= cutoff_ns]
    keep_names = _select_retained_session_names(retain_pool, active_conversation_id, max_sessions)
    if active_clean := str(active_conversation_id or "").strip():
        keep_names.add(active_clean)
    keep_names.update(get_active_leased_conversation_ids(resolved_root))
    keep_names.update(_collect_active_lane_cids(resolved_root))
    keep_names.update(_collect_orch_tree_active_cids(resolved_root))
    return keep_names


def prune_session_tracking_dirs(
    target_root: Path,
    active_conversation_id: Optional[str] = None,
    max_sessions: int = SESSION_RETENTION_LIMIT,
    max_age_days: Optional[float] = None,
) -> List[str]:
    """Mantiene fino a max_sessions directory recenti (entro max_age_days se impostato) preservando attive, lease, lane e orch_tree."""
    from _internal.nk_session_handoff.handoff_engine import _scan_session_dir_candidate
    if max_sessions < 1:
        return []
    resolved_root = Path(target_root).resolve()
    sessions_dir = (resolved_root / "nk_tracking" / "sessions").resolve()
    if not sessions_dir.is_dir() or sessions_dir.is_symlink():
        return []
    try:
        with os.scandir(sessions_dir) as it:
            entries = list(it)
    except OSError:
        return []
    candidates = [cand for entry in entries if (cand := _scan_session_dir_candidate(entry, sessions_dir)) is not None]
    keep_names = _resolve_session_retention_keep(resolved_root, candidates, active_conversation_id, max_sessions, max_age_days)
    if keep_names is None:
        return []
    removed: List[str] = []
    for _, name, dir_path in candidates:
        if _is_session_dir_removable(resolved_root, name, dir_path, keep_names):
            shutil.rmtree(dir_path, ignore_errors=True)
            if not dir_path.exists():
                removed.append(name)
    return removed


def select_auto_checkpoint_template(dirty_staging: bool, turn: Optional[int] = None) -> str:
    """Seleziona Template 11 su dirty_staging o 1<=turn<=4, altrimenti Template 12."""
    turn_val = _parse_optional_turn(turn)
    return "Template 11" if (bool(dirty_staging) or (turn_val is not None and 1 <= turn_val <= 4)) else "Template 12"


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
            ok, _ = atomic_write_text(cache_file, json.dumps(disk_memo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", fsync_data=False)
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


def _atomic_commit_bytes(root: Path, dst: Path, raw_bytes: bytes, timeout_ms: int = 2000, *, already_locked: bool = False) -> None:
    """Scrive atomicamente artefatti handoff sotto mutex dedicato Global\\NK_HandoffState."""
    root_resolved, dst_resolved = Path(root).resolve(), Path(dst).resolve()
    state_ctx = contextlib.nullcontext() if already_locked else Win32NamedMutex(get_handoff_state_mutex_name(root_resolved), timeout_ms=timeout_ms, is_path=False)
    with state_ctx, Win32NamedMutex(dst_resolved, timeout_ms=timeout_ms, is_path=True):
        write_bytes_via_2pc_locked(dst_resolved, raw_bytes)


def _check_git_dirty_fast(repo_dir: Path, git_exe: str, stash_output_dir: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Controlla lo stato git su richiesta esplicita."""
    if not (repo_dir / ".git").exists():
        return _has_dirty_staging_inprocess(repo_dir), None
    git_env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(repo_dir.parent)}
    sp_mod = subprocess if subprocess is not _ORIG_SUBPROCESS else resolve_facade_attr(_FACADES, "subprocess", subprocess)
    try:
        status_out = sp_mod.check_output([git_exe, "-C", str(repo_dir), "status", "--porcelain", "--untracked-files=no"], universal_newlines=True, stderr=sp_mod.DEVNULL, env=git_env, timeout=15.0)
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


def resolve_baseline_verification_source(repo_root: Path, conversation_id: str, session_start_ns: int = 0) -> Tuple[int, float, bool, str]:
    """Verifica evidenza pytest live scoped per repository/sessione o baseline su disco."""
    from _internal.nk_session_handoff.ecosystem_scanner import _read_fastguard_session_start_ns
    repo_res, cid_s = Path(repo_root).resolve(), str(conversation_id or "").strip()
    sess_dir = resolve_session_tracking_dir(repo_res, cid_s)
    sess_start_ns = session_start_ns if (isinstance(session_start_ns, int) and not isinstance(session_start_ns, bool) and session_start_ns > 0) else 0
    if sess_start_ns <= 0 and cid_s:
        sess_start_ns = _read_fastguard_session_start_ns(repo_res, cid_s)
    cands: List[Path] = [sess_dir / n for n in ("pytest_iso_last.json", "pytest_result.json", "live_pytest_result.json")] if sess_dir is not None else []
    diag_env = os.environ.get("NK_DIAGNOSTICS_DIR", "").strip()
    diag_dir = Path(diag_env) if diag_env else (Path(tempfile.gettempdir()) / "nk_diagnostics")
    diag_repo_last, diag_last = diag_dir / f"pytest_iso_last_{repo_path_hash12(repo_res)}.json", diag_dir / "pytest_iso_last.json"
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
