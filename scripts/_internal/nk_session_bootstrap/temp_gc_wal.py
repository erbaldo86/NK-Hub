# -*- coding: utf-8 -*-
# [ROLE]: Reparse-safe stale %TEMP%/nk_2pc_wal bucket garbage collector for temp_gc.
"""Reparse-safe garbage collection helpers for stale %TEMP%/nk_2pc_wal buckets."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Set

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_session_bootstrap.temp_gc_diag import clean_empty_sentinel_children
from _internal.nk_session_bootstrap.temp_gc_ops import (
    _budget_exhausted,
    _eligible_wal_bucket_path,
    _is_dir_eligible_for_gc,
    _is_orphan_wal_file_safe_to_gc,
    _mark_trunc,
)
from _internal.nk_session_bootstrap.wal_hygiene import is_wal_filename, safe_remove_dir


def _remove_empty_wal_bucket(dp: Path, cutoff_ts: float, *, dry_run: bool = False) -> bool:
    if dry_run:
        return _is_dir_eligible_for_gc(dp, 0.0, cutoff_ts, True)
    try:
        if clean_empty_sentinel_children(dp):
            return False
        dp.rmdir()
        return True
    except OSError:
        return False


def try_gc_single_wal_bucket(dp: Path, cutoff_ts: float, *, dry_run: bool = False) -> bool:
    """Evaluate and optionally remove a single stale %TEMP%/nk_2pc_wal bucket directory."""
    if is_reparse_entry(dp):
        return False
    try:
        with os.scandir(dp) as it:
            entries = list(it)
    except OSError:
        return False
    if not entries:
        return _remove_empty_wal_bucket(dp, cutoff_ts, dry_run=dry_run)
    eligible = all(
        e.is_file(follow_symlinks=False)
        and is_wal_filename(e.name)
        and _is_orphan_wal_file_safe_to_gc(Path(e.path), cutoff_ts)
        for e in entries
    )
    return (True if dry_run else safe_remove_dir(dp)) if eligible else False


def gc_stale_temp_wal_buckets(
    tmp_root: Path,
    cutoff_ts: float,
    protected: Set[str],
    max_items: int,
    deadline: Optional[float] = None,
    trunc_acc: Optional[List[int]] = None,
    dry_run: bool = False,
) -> List[str]:
    """Scan %TEMP%/nk_2pc_wal and prune eligible unprotected WAL bucket directories."""
    wal_base = tmp_root / "nk_2pc_wal"
    if not wal_base.is_dir() or is_reparse_entry(wal_base):
        return []
    removed: List[str] = []
    try:
        with os.scandir(wal_base) as it:
            for e in it:
                if _budget_exhausted(0, None, deadline):
                    _mark_trunc(trunc_acc)
                    break
                if (dp := _eligible_wal_bucket_path(e, protected, cutoff_ts)) is None:
                    continue
                if len(removed) >= max_items:
                    _mark_trunc(trunc_acc)
                    break
                if try_gc_single_wal_bucket(dp, cutoff_ts, dry_run=dry_run):
                    removed.append(e.name)
    except OSError:
        return removed
    return removed


__all__ = ["gc_stale_temp_wal_buckets", "try_gc_single_wal_bucket"]
