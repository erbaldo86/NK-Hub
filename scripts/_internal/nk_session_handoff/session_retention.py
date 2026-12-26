# -*- coding: utf-8 -*-
# [ROLE]: Active CID discovery (orch_tree/lanes) and session tracking retention pruning.
"""Scoperta CID attivi da orch_tree/lane e potatura retention di nk_tracking/sessions/."""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.lane_leases import get_active_leased_conversation_ids
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_session_handoff.constants import _SAFE_SESSION_CONV_ID_RE

SESSION_RETENTION_LIMIT: int = 5
_INACTIVE_TREE_STATUSES = frozenset(
    ("DONE", "COMPLETED", "FAILED", "ABORTED", "CLOSED", "RELEASED", "CANCELLED")
)
_ORCH_CID_KEYS = frozenset(
    (
        "cid",
        "conversation_id",
        "conv_id",
        "worker_cid",
        "child_cid",
        "parent_cid",
        "owner_cid",
        "orchestrator_cid",
        "root_cid",
    )
)
_ORCH_LIST_KEYS = (
    "active_cids",
    "worker_cids",
    "child_cids",
    "children",
    "workers",
    "nodes",
    "tasks",
)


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


def _extract_cids_from_orch_list(items: List[Any], out: Set[str], depth: int) -> None:
    for item in items:
        if not _add_valid_cid(item, out) and isinstance(item, (dict, list)):
            _extract_cids_from_orch_node(item, out, depth + 1)


def _extract_cids_from_orch_dict(node: Dict[str, Any], out: Set[str], depth: int) -> None:
    status = str(node.get("status") or "").strip().upper()
    if node.get("active") is False or status in _INACTIVE_TREE_STATUSES:
        return
    for key in _ORCH_CID_KEYS:
        _add_valid_cid(node.get(key), out)
    for lkey in _ORCH_LIST_KEYS:
        if lkey in node:
            _extract_cids_from_orch_node(node.get(lkey), out, depth + 1)


def _extract_cids_from_orch_node(node: Any, out: Set[str], depth: int = 0) -> None:
    if depth > 6 or node is None:
        return
    if isinstance(node, list):
        _extract_cids_from_orch_list(node, out, depth)
    elif isinstance(node, dict):
        _extract_cids_from_orch_dict(node, out, depth)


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
            files.extend(
                c for c in base.glob("orch_tree_*.json") if c.is_file() and not is_reparse_entry(c)
            )
        except OSError:
            continue
    return files


def _collect_orch_tree_active_cids(
    resolved_root: Path, filter_cids: Optional[Set[str]] = None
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
            for raw in rec.get(lkey) or ():
                _add_valid_cid(raw, cids)
    return cids


def _is_session_dir_removable(
    resolved_root: Path, name: str, dir_path: Path, keep_names: set[str]
) -> bool:
    """True se la directory di sessione non e protetta da retention, lease o lane."""
    from _internal.nk_session_handoff.handoff_engine import is_session_dir_protected

    return name not in keep_names and not is_session_dir_protected(resolved_root, name, dir_path)


def _resolve_session_retention_keep(
    resolved_root: Path,
    candidates: List[Any],
    active_conversation_id: Optional[str],
    max_sessions: int,
    max_age_days: Optional[float],
) -> Optional[set[str]]:
    """
    Calcola i nomi sessione da preservare (retention count + TTL max_age_days + attive/lease/lane).
    """
    from _internal.nk_session_handoff.handoff_engine import _select_retained_session_names

    has_ttl = max_age_days is not None and float(max_age_days) > 0.0
    if not has_ttl and len(candidates) <= max_sessions:
        return None
    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    cutoff_ns = (
        int((time.time() - float(max_age_days) * 86400.0) * 1_000_000_000) if has_ttl else None
    )  # type: ignore[arg-type]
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
    """Mantiene fino a max_sessions directory recenti (entro max_age_days se impostato) preservando
    attive, lease, lane e orch_tree.
    """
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
    candidates = [
        cand
        for entry in entries
        if (cand := _scan_session_dir_candidate(entry, sessions_dir)) is not None
    ]
    keep_names = _resolve_session_retention_keep(
        resolved_root, candidates, active_conversation_id, max_sessions, max_age_days
    )
    if keep_names is None:
        return []
    removed: List[str] = []
    for _, name, dir_path in candidates:
        if _is_session_dir_removable(resolved_root, name, dir_path, keep_names):
            shutil.rmtree(dir_path, ignore_errors=True)
            if not dir_path.exists():
                removed.append(name)
    return removed


__all__ = [
    "SESSION_RETENTION_LIMIT",
    "_INACTIVE_TREE_STATUSES",
    "_ORCH_CID_KEYS",
    "_ORCH_LIST_KEYS",
    "_add_valid_cid",
    "_collect_active_lane_cids",
    "_collect_orch_tree_active_cids",
    "_extract_cids_from_orch_dict",
    "_extract_cids_from_orch_list",
    "_extract_cids_from_orch_node",
    "_is_session_dir_removable",
    "_is_valid_active_cid",
    "_iter_orch_tree_files",
    "_resolve_session_retention_keep",
    "prune_session_tracking_dirs",
]
