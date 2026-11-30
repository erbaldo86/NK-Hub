# -*- coding: utf-8 -*-
"""Garbage collector fail-safe e reparse-safe per artefatti temporanei NK Hub."""

from __future__ import annotations

import fnmatch
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.lane_leases import list_active_leases
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import repo_path_hash12


def _is_preserved_diag_name(name: str, active_h12: str) -> bool:
    return name == "pytest_shard_timings.json" or name == f"repo_map_cache_{active_h12}.json" or fnmatch.fnmatch(name, "*_last*.json")


def _gc_diagnostics(tmp_root: Path, active_h12: str, cutoff_ts: float, keep_recent: int) -> List[str]:
    diag_dir = tmp_root / "nk_diagnostics"
    if not diag_dir.is_dir() or is_reparse_entry(diag_dir):
        return []
    candidates: List[Tuple[float, str, Path]] = []
    try:
        with os.scandir(diag_dir) as it:
            for entry in it:
                ep = Path(entry.path)
                if is_reparse_entry(ep) or not entry.is_file(follow_symlinks=False) or _is_preserved_diag_name(entry.name, active_h12):
                    continue
                try:
                    candidates.append((float(entry.stat(follow_symlinks=False).st_mtime), entry.name, ep))
                except OSError:
                    continue
    except OSError:
        return []
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    removed: List[str] = []
    for mtime, name, ep in candidates[max(0, int(keep_recent)) :]:
        if mtime <= cutoff_ts:
            try:
                ep.unlink(missing_ok=True)
                removed.append(name)
            except OSError:
                continue
    return removed


def _try_prune_base_cache_dir(entry: os.DirEntry[str], protected_h12s: Set[str], cutoff_ts: float) -> Optional[str]:
    dp = Path(entry.path)
    if is_reparse_entry(dp) or not entry.is_dir(follow_symlinks=False) or entry.name in protected_h12s:
        return None
    try:
        if entry.stat(follow_symlinks=False).st_mtime <= cutoff_ts and safe_rmtree(dp):
            return entry.name
    except OSError:
        return None
    return None


def _gc_base_cache(tmp_root: Path, protected_h12s: Set[str], cutoff_ts: float) -> List[str]:
    cache_dir = tmp_root / "nk_nvme_base_cache"
    if not cache_dir.is_dir() or is_reparse_entry(cache_dir):
        return []
    removed: List[str] = []
    try:
        with os.scandir(cache_dir) as it:
            for entry in it:
                if (name := _try_prune_base_cache_dir(entry, protected_h12s, cutoff_ts)):
                    removed.append(name)
    except OSError:
        return removed
    return removed


def _try_prune_journal_dir(entry: os.DirEntry[str], cutoff_ts: Optional[float] = None) -> Optional[str]:
    if not entry.name.startswith("nk_2pc_journal_"):
        return None
    jp = Path(entry.path)
    if is_reparse_entry(jp) or not entry.is_dir(follow_symlinks=False):
        return None
    try:
        children = list(jp.iterdir())
        if len(children) == 1 and children[0].name == "active_batches" and not is_reparse_entry(children[0]) and children[0].is_dir() and not any(children[0].iterdir()):
            children[0].rmdir()
            children = []
        if not children:
            jp.rmdir()
            return entry.name
        if cutoff_ts is not None and entry.stat(follow_symlinks=False).st_mtime <= cutoff_ts and safe_rmtree(jp):
            return entry.name
    except OSError:
        return None
    return None


def _gc_empty_journals(tmp_root: Path, cutoff_ts: Optional[float] = None) -> List[str]:
    removed: List[str] = []
    try:
        with os.scandir(tmp_root) as it:
            for entry in it:
                if (name := _try_prune_journal_dir(entry, cutoff_ts=cutoff_ts)):
                    removed.append(name)
    except OSError:
        return removed
    return removed


def _is_stale_sandbox_dir(entry: os.DirEntry[str], cutoff_ts: float) -> bool:
    if not entry.name.startswith("nk_sandbox_"):
        return False
    sp = Path(entry.path)
    if is_reparse_entry(sp) or not entry.is_dir(follow_symlinks=False):
        return False
    try:
        return entry.stat(follow_symlinks=False).st_mtime <= cutoff_ts
    except OSError:
        return False


def _gc_stale_sandboxes(tmp_root: Path, cutoff_ts: float) -> List[str]:
    removed: List[str] = []
    try:
        with os.scandir(tmp_root) as it:
            for entry in it:
                if _is_stale_sandbox_dir(entry, cutoff_ts) and safe_rmtree(Path(entry.path)):
                    removed.append(entry.name)
    except OSError:
        return removed
    return removed


def _try_prune_inactive_lane_dir(entry: os.DirEntry[str], active_lanes: Set[str]) -> Optional[str]:
    lp = Path(entry.path)
    if is_reparse_entry(lp) or not entry.is_dir(follow_symlinks=False) or entry.name.lower() in active_lanes:
        return None
    try:
        items = list(lp.iterdir())
        if len(items) == 1 and items[0].name == ".gitkeep" and items[0].is_file() and not is_reparse_entry(items[0]):
            items[0].unlink(missing_ok=True)
            items = []
        if not items:
            lp.rmdir()
            return entry.name
    except OSError:
        return None
    return None


def _gc_inactive_empty_lanes(ws_root: Path) -> List[str]:
    lanes_dir = ws_root / ".staging" / "lanes"
    if not lanes_dir.is_dir() or is_reparse_entry(lanes_dir):
        return []
    try:
        active_lanes = {k.lower() for k in list_active_lanes(ws_root, redact_owner=True).keys()}
    except OSError:
        return []
    removed: List[str] = []
    try:
        with os.scandir(lanes_dir) as it:
            for entry in it:
                if (name := _try_prune_inactive_lane_dir(entry, active_lanes)):
                    removed.append(name)
    except OSError:
        return removed
    return removed


def gc_stale_temp_artifacts(workspace_root: Path, *, max_age_hours: float = 24.0, diag_keep_recent: int = 40) -> Dict[str, Any]:
    """Ripulisce artefatti temporanei stantii in TEMP e .staging/lanes/ in modo reparse-safe."""
    ws_res, cutoff_ts = Path(workspace_root).resolve(), time.time() - max(0.0, float(max_age_hours)) * 3600.0
    active_h12 = repo_path_hash12(ws_res)
    protected_h12s: Set[str] = {active_h12}
    try:
        for lease in list_active_leases(prune_dead=True):
            if isinstance(lease, dict) and lease.get("repo_root"):
                protected_h12s.add(repo_path_hash12(str(lease["repo_root"])))
    except OSError:
        pass
    tmp_root = Path(tempfile.gettempdir())
    if is_reparse_entry(tmp_root) or not tmp_root.is_dir():
        diag_rm, base_rm, jrn_rm, sb_rm = [], [], [], []
    else:
        diag_rm = _gc_diagnostics(tmp_root, active_h12, cutoff_ts, diag_keep_recent)
        base_rm = _gc_base_cache(tmp_root, protected_h12s, cutoff_ts)
        jrn_rm = _gc_empty_journals(tmp_root, cutoff_ts=cutoff_ts)
        sb_rm = _gc_stale_sandboxes(tmp_root, cutoff_ts)
    lanes_rm = _gc_inactive_empty_lanes(ws_res)
    return {
        "diagnostics_removed": diag_rm,
        "base_cache_removed": base_rm,
        "journals_removed": jrn_rm,
        "sandboxes_removed": sb_rm,
        "lanes_removed": lanes_rm,
        "total_removed": len(diag_rm) + len(base_rm) + len(jrn_rm) + len(sb_rm) + len(lanes_rm),
    }
