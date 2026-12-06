# -*- coding: utf-8 -*-
"""Helper di stato sessione, baseline, retention, hash staging e fastguard per session_state."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, List, Optional, Set

from _internal.nk_common.facade_boot import resolve_facade_attr  # noqa: F401
from _internal.nk_common.lane_leases import get_active_leased_conversation_ids
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import get_named_mutex_name
from _internal.nk_session_handoff.constants import (
    _SAFE_SESSION_CONV_ID_RE,
    _parse_optional_turn,
    _scan_session_dir_candidate,
    _select_retained_session_names,
    _workspace_root,  # noqa: F401
    resolve_session_tracking_dir,  # noqa: F401
)
from _internal.nk_session_handoff.lane_isolation import is_session_dir_protected
from _internal.nk_session_handoff.session_state_io import (  # noqa: F401
    _FACADES,
    _FLAT_TEST_KEYS,
    _METRIC_TEST_KEYS,
    _compute_staging_state_sha256,
    _extract_baseline_pair,
    _extract_pass_rate_from_baseline,
    _has_dirty_staging_inprocess,
    _hash_file_cached,
    _is_num,
    _read_baseline_data,
    _read_baseline_pass_rate,
    _read_baseline_tests_count,
    _read_fastguard_session_start_ns,
    _read_fastguard_ts_from_file,
    _scan_dirty_dir,
    _scan_staging_dir_entries,
)

SESSION_RETENTION_LIMIT: int = 5
_INACTIVE_TREE_STATUSES = frozenset(("DONE", "COMPLETED", "FAILED", "ABORTED", "CLOSED", "RELEASED", "CANCELLED"))
_ORCH_CID_KEYS = frozenset((
    "cid", "conversation_id", "conv_id", "worker_cid", "child_cid",
    "parent_cid", "owner_cid", "orchestrator_cid", "root_cid",
))
_ORCH_LIST_KEYS = ("active_cids", "worker_cids", "child_cids", "children", "workers", "nodes", "tasks")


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
            for cand in base.glob("orch_tree_*.json"):
                if cand.is_file() and not is_reparse_entry(cand):
                    files.append(cand)
        except OSError:
            continue
    return files


def _collect_orch_tree_active_cids(
    resolved_root: Path, filter_cids: Optional[Set[str]] = None,
) -> Set[str]:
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


def _is_session_dir_removable(
    resolved_root: Path, name: str, dir_path: Path, keep_names: set[str]
) -> bool:
    """True se la directory di sessione non e protetta da retention, lease o lane."""
    return name not in keep_names and not is_session_dir_protected(resolved_root, name, dir_path)


def prune_session_tracking_dirs(
    target_root: Path,
    active_conversation_id: Optional[str] = None,
    max_sessions: int = SESSION_RETENTION_LIMIT,
) -> List[str]:
    """Mantiene fino a max_sessions directory preservando sessione attiva, lease, lane e orch_tree."""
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
    if len(candidates) <= max_sessions:
        return []
    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    keep_names = _select_retained_session_names(candidates, active_conversation_id, max_sessions)
    keep_names.update(get_active_leased_conversation_ids(resolved_root))
    keep_names.update(_collect_active_lane_cids(resolved_root))
    keep_names.update(_collect_orch_tree_active_cids(resolved_root))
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
