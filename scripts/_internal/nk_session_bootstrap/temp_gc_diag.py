# -*- coding: utf-8 -*-
# [ROLE]: Confined tree-mtime scanner and min-heap GC helpers for nk_diagnostics and lanes.
"""Helper di scansione albero e GC sicuro per nk_diagnostics e .staging/lanes."""

from __future__ import annotations

import fnmatch
import heapq
import os
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_session_bootstrap.wal_hygiene import safe_remove_dir, safe_remove_file

_CANONICAL_DIAG_FILES: Set[str] = {
    "pytest_shard_timings.json",
    "pytest_iso_last.json",
    "dast_last_report.json",
}
_DIAG_KEEP_LAST_K, _DIAG_KEEP_REPOMAP_K = 10, 3


def _entry_mtime_if_valid(e: os.DirEntry[str]) -> Optional[Tuple[float, Optional[Path]]]:
    """Restituisce (mtime, dir_path_se_directory) ignorando reparse point ed errori OS."""
    ep = Path(e.path)
    if is_reparse_entry(ep):
        return None
    try:
        st = e.stat(follow_symlinks=False)
    except OSError:
        return None
    return float(st.st_mtime), (ep if e.is_dir(follow_symlinks=False) else None)


def _resolve_initial_mtime(dp: Path, fallback_mtime: float) -> Optional[float]:
    if fallback_mtime >= 0.0:
        return float(fallback_mtime)
    try:
        return float(dp.stat(follow_symlinks=False).st_mtime)
    except OSError:
        return None


def _bounded_dir_step(
    cur: Path,
    depth: int,
    stack: List[Tuple[Path, int]],
    best: float,
    visited: int,
    deadline: Optional[float],
    max_entries: int,
    max_depth: int,
) -> Tuple[Optional[float], int]:
    """Scansiona una directory con limiti di budget; ritorna (None, visited) su fail-safe."""
    try:
        with os.scandir(cur) as it:
            if depth >= max_depth:
                return (None if any(True for _ in it) else best), visited
            for e in it:
                if (
                    deadline is not None and time.perf_counter() >= deadline
                ) or visited >= max_entries:
                    return None, visited
                visited += 1
                if (res := _entry_mtime_if_valid(e)) is None:
                    continue
                best = max(best, res[0])
                if res[1] is not None:
                    stack.append((res[1], depth + 1))
    except OSError:
        return best, visited
    return best, visited


def _walk_bounded_tree_mtime(
    dp: Path,
    fallback_mtime: float,
    deadline: Optional[float],
    max_entries: int,
    max_depth: int,
) -> float:
    if max_entries <= 0 or (deadline is not None and time.perf_counter() >= deadline):
        return time.time()
    best = _resolve_initial_mtime(dp, fallback_mtime)
    if best is None:
        return time.time()
    stack: List[Tuple[Path, int]] = [(dp, 0)]
    visited = 0
    while stack:
        cur_path, depth = stack.pop()
        next_best, visited = _bounded_dir_step(
            cur_path, depth, stack, best, visited, deadline, max_entries, max_depth
        )
        if next_best is None:
            return time.time()
        best = next_best
    return best


def latest_tree_mtime(
    dp: Path,
    fallback_mtime: float = -1.0,
    *,
    deadline: Optional[float] = None,
    max_entries: int = 64,
    max_depth: int = 3,
) -> float:
    """Calcola l'mtime piu recente iterativamente con cap O(1) e fail-safe su troncamento."""
    return _walk_bounded_tree_mtime(dp, fallback_mtime, deadline, max_entries, max_depth)


def remove_confined_diag_dir(ep: Path, diag_dir: Path, tmp_root: Path) -> bool:
    """Rimuove ricorsivamente una sottodirectory in nk_diagnostics solo se confinata in tmp_root."""
    try:
        if is_reparse_entry(ep):
            return False
        tmp_res, diag_res, ep_res = tmp_root.resolve(), diag_dir.resolve(), ep.resolve(strict=False)
        if (
            ep_res == diag_res
            or not ep_res.is_relative_to(diag_res)
            or not ep_res.is_relative_to(tmp_res)
        ):
            return False
        return safe_remove_dir(ep)
    except OSError:
        return False


def _dir_has_only_empty_or_sentinel(cur: Path, stack: List[Path]) -> bool:
    """Verifica una singola directory accodando sottodirectory reali (False su file non-.gitkeep o
    reparse).
    """
    try:
        with os.scandir(cur) as it:
            entries = list(it)
    except OSError:
        return False
    for e in entries:
        ep = Path(e.path)
        if is_reparse_entry(ep):
            return False
        if e.is_dir(follow_symlinks=False):
            stack.append(ep)
        elif not (e.is_file(follow_symlinks=False) and e.name == ".gitkeep"):
            return False
    return True


def has_only_empty_or_sentinel_tree(dp: Path) -> bool:
    """True se l'albero contiene solo dir vuote e/o file sentinella .gitkeep (zero reparse)."""
    stack = [dp]
    while stack:
        if not _dir_has_only_empty_or_sentinel(stack.pop(), stack):
            return False
    return True


def clean_empty_sentinel_children(dp: Path) -> List[Path]:
    """
    Rimuove ricorsivamente .gitkeep e sottodirectory vuote annidate, preservando reparse/file reali.
    """
    remaining: List[Path] = []
    try:
        with os.scandir(dp) as it:
            entries = list(it)
    except OSError:
        return remaining
    for entry in entries:
        child = Path(entry.path)
        if is_reparse_entry(child):
            remaining.append(child)
        elif entry.is_file(follow_symlinks=False):
            if entry.name == ".gitkeep":
                child.unlink(missing_ok=True)
            else:
                remaining.append(child)
        elif entry.is_dir(follow_symlinks=False):
            if not clean_empty_sentinel_children(child):
                child.rmdir()
            else:
                remaining.append(child)
        else:
            remaining.append(child)
    return remaining


def _push_heap(
    heap: List[Tuple[float, str, Path, bool]],
    k_limit: int,
    item: Tuple[float, str, Path, bool],
) -> Optional[Tuple[float, str, Path, bool]]:
    if k_limit <= 0:
        return item
    if len(heap) < k_limit:
        heapq.heappush(heap, item)
        return None
    return heapq.heappushpop(heap, item)


def _classify_diag_entry(
    e: os.DirEntry[str],
    keep_recent: int,
    *,
    deadline: Optional[float] = None,
) -> Optional[Tuple[str, int, Tuple[float, str, Path, bool]]]:
    """
    Classifica una entry diagnostica nel bucket min-heap restituendo None se protetta o non valida.
    """
    ep = Path(e.path)
    if is_reparse_entry(ep):
        return None
    is_dir = e.is_dir(follow_symlinks=False)
    if not is_dir and not e.is_file(follow_symlinks=False):
        return None
    n_low = e.name.lower()
    if not is_dir and n_low in _CANONICAL_DIAG_FILES:
        return None
    try:
        st_mtime = float(e.stat(follow_symlinks=False).st_mtime)
    except OSError:
        return None
    mtime = latest_tree_mtime(ep, st_mtime, deadline=deadline) if is_dir else st_mtime
    if not is_dir and (n_low.startswith("dast_last") or fnmatch.fnmatch(n_low, "pytest_*last*")):
        return "last", _DIAG_KEEP_LAST_K, (mtime, e.name, ep, is_dir)
    if not is_dir and n_low.startswith(("repo_map", "cov")):
        return "repomap", _DIAG_KEEP_REPOMAP_K, (mtime, e.name, ep, is_dir)
    return "other", max(0, int(keep_recent)), (mtime, e.name, ep, is_dir)


def _remove_or_record_diag(
    evicted: Tuple[float, str, Path, bool],
    diag_dir: Path,
    tmp_root: Path,
    dry_run: bool,
) -> bool:
    if dry_run:
        return True
    return (
        remove_confined_diag_dir(evicted[2], diag_dir, tmp_root)
        if evicted[3]
        else safe_remove_file(evicted[2])
    )


def _eval_diag_entry(
    entry: os.DirEntry[str],
    cutoff_ts: float,
    keep_recent: int,
    heaps: Dict[str, List[Tuple[float, str, Path, bool]]],
    removed: List[str],
    *,
    deadline: Optional[float],
    max_items: Optional[int],
    diag_dir: Path,
    tmp_root: Path,
    dry_run: bool,
) -> Optional[bool]:
    """Classifica ed eventualmente rimuove una entry; ritorna None se superato max_items."""
    if (cand := _classify_diag_entry(entry, keep_recent, deadline=deadline)) is None:
        return False
    evicted = _push_heap(heaps[cand[0]], cand[1], cand[2])
    if evicted is None or evicted[0] > cutoff_ts:
        return False
    if max_items is not None and len(removed) >= max_items:
        return None
    if _remove_or_record_diag(evicted, diag_dir, tmp_root, dry_run):
        removed.append(evicted[1])
        return True
    return False


def _record_diag_trunc(
    idx: int,
    rm_pass: int,
    dry_run: bool,
    trunc_acc: Optional[List[int]],
    cursor_out: Optional[List[int]],
    mark_trunc_fn: Callable[[Optional[List[int]], int], None],
) -> None:
    mark_trunc_fn(trunc_acc, 1)
    if cursor_out is not None:
        cursor_out[0] = max(0, idx - (0 if dry_run else rm_pass))


def _scan_diag_pass(
    diag_dir: Path,
    cutoff_ts: float,
    keep_recent: int,
    heaps: Dict[str, List[Tuple[float, str, Path, bool]]],
    removed: List[str],
    *,
    start_skip: int,
    stop_at: Optional[int],
    deadline: Optional[float],
    max_items: Optional[int],
    trunc_acc: Optional[List[int]],
    cursor_out: Optional[List[int]],
    tmp_root: Path,
    dry_run: bool,
    budget_fn: Callable[[int, Optional[int], Optional[float]], bool],
    mark_trunc_fn: Callable[[Optional[List[int]], int], None],
) -> Tuple[bool, int]:
    """Scansiona nk_diagnostics in streaming con os.scandir senza sort preventivo."""
    seen, rm_pass = 0, 0
    try:
        with os.scandir(diag_dir) as it:
            for idx, entry in enumerate(it):
                if stop_at is not None and idx >= stop_at:
                    break
                seen += 1
                if budget_fn(0, None, deadline):
                    _record_diag_trunc(idx, rm_pass, dry_run, trunc_acc, cursor_out, mark_trunc_fn)
                    return True, seen
                if idx < start_skip:
                    continue
                step = _eval_diag_entry(
                    entry,
                    cutoff_ts,
                    keep_recent,
                    heaps,
                    removed,
                    deadline=deadline,
                    max_items=max_items,
                    diag_dir=diag_dir,
                    tmp_root=tmp_root,
                    dry_run=dry_run,
                )
                if step is None:
                    _record_diag_trunc(idx, rm_pass, dry_run, trunc_acc, cursor_out, mark_trunc_fn)
                    return True, seen
                rm_pass += int(step)
    except OSError:
        return False, seen
    return False, seen


def gc_diagnostics_impl(
    tmp_root: Path,
    cutoff_ts: float,
    keep_recent: int,
    *,
    deadline: Optional[float],
    max_items: Optional[int],
    trunc_acc: Optional[List[int]],
    diag_cursor: int,
    cursor_out: Optional[List[int]],
    budget_fn: Callable[[int, Optional[int], Optional[float]], bool],
    mark_trunc_fn: Callable[[Optional[List[int]], int], None],
    dry_run: bool = False,
) -> List[str]:
    """Streaming O(K) min-heap GC per nk_diagnostics (file + subdir) con cursore rotante."""
    diag_dir = tmp_root / "nk_diagnostics"
    if not diag_dir.is_dir() or is_reparse_entry(diag_dir):
        return []
    heaps: Dict[str, List[Tuple[float, str, Path, bool]]] = {"last": [], "repomap": [], "other": []}
    removed: List[str] = []
    start_cur = max(0, int(diag_cursor))
    broke, seen = _scan_diag_pass(
        diag_dir,
        cutoff_ts,
        keep_recent,
        heaps,
        removed,
        start_skip=start_cur,
        stop_at=None,
        deadline=deadline,
        max_items=max_items,
        trunc_acc=trunc_acc,
        cursor_out=cursor_out,
        tmp_root=tmp_root,
        dry_run=dry_run,
        budget_fn=budget_fn,
        mark_trunc_fn=mark_trunc_fn,
    )
    if broke:
        return removed
    if start_cur > 0 and seen > 0:
        broke_wrap, _ = _scan_diag_pass(
            diag_dir,
            cutoff_ts,
            keep_recent,
            heaps,
            removed,
            start_skip=0,
            stop_at=start_cur,
            deadline=deadline,
            max_items=max_items,
            trunc_acc=trunc_acc,
            cursor_out=cursor_out,
            tmp_root=tmp_root,
            dry_run=dry_run,
            budget_fn=budget_fn,
            mark_trunc_fn=mark_trunc_fn,
        )
        if broke_wrap:
            return removed
    if cursor_out is not None:
        cursor_out[0] = 0
    return removed


__all__ = [
    "clean_empty_sentinel_children",
    "gc_diagnostics_impl",
    "has_only_empty_or_sentinel_tree",
    "latest_tree_mtime",
    "remove_confined_diag_dir",
]
