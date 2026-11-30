# -*- coding: utf-8 -*-
"""Scansione directory .wal canoniche e quarantena WAL scaduti per preflight_health_check."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import get_repo_batch_mutex_name

_WAL_JSON_EXC = (OSError, json.JSONDecodeError, ValueError, TypeError)


def safe_remove_dir(dir_path: Path) -> bool:
    """Rimuove un albero di directory scollegando prima junction e reparse point."""
    return safe_rmtree(dir_path)


def safe_remove_file(file_path: Path) -> bool:
    """Rimuove un singolo file gestendo i permessi su Windows."""
    if not file_path.exists():
        return True
    try:
        os.chmod(file_path, stat.S_IWRITE)
        file_path.unlink()
        return True
    except OSError:
        return not file_path.exists()


def canonical_wal_directories(workspace_root: Path) -> Tuple[Path, ...]:
    """Restituisce l'elenco chiuso delle directory .wal canoniche."""
    return (
        workspace_root / ".wal",
        workspace_root / "scripts" / ".wal",
        workspace_root / "scripts" / "schemas" / ".wal",
        workspace_root / "tests" / ".wal",
        workspace_root / "nk_genome" / ".wal",
        workspace_root / "nk_tracking" / ".wal",
        workspace_root / ".agents" / ".wal",
        workspace_root / ".staging" / ".wal",
    )


def is_wal_filename(fname: str) -> bool:
    """Restituisce True se il nome appartiene a un file WAL."""
    return fname.endswith(".wal") or fname.endswith(".wal_2pc.jsonl") or ".wal_tmp" in fname


def _is_regular_wal_entry(checker: Any, entry: os.DirEntry[str], quarantine_dir: Optional[Path]) -> Optional[Path]:
    if entry.is_dir(follow_symlinks=False) or not entry.is_file(follow_symlinks=False) or not checker._is_wal_filename(entry.name):
        return None
    fpath = Path(entry.path)
    if is_reparse_entry(fpath):
        return None
    if quarantine_dir is not None and fpath.parent.resolve() == quarantine_dir:
        return None
    return fpath


def _collect_dir_wal_files(
    checker: Any, target_dir: Path, quarantine_dir: Optional[Path], seen_files: Set[Path], wal_files: List[Path]
) -> None:
    try:
        with os.scandir(target_dir) as it:
            for entry in it:
                if (fpath := _is_regular_wal_entry(checker, entry, quarantine_dir)) and fpath not in seen_files:
                    seen_files.add(fpath)
                    wal_files.append(fpath)
    except OSError:
        return


def scan_workspace_once(checker: Any) -> Tuple[List[Path], List[Path], List[Path]]:
    """Scansiona con os.scandir piatto solo le directory .wal canoniche."""
    if checker._cached_walk is not None:
        return checker._cached_walk
    cache_dirs: List[Path] = []
    wal_files: List[Path] = []
    wal_dirs: List[Path] = []
    seen_files: Set[Path] = set()
    quarantine_dir = (checker.workspace_root / ".wal" / "quarantine").resolve()
    for wdir in checker._canonical_wal_directories():
        if wdir.exists() and wdir.is_dir() and not is_reparse_entry(wdir):
            wal_dirs.append(wdir)
            _collect_dir_wal_files(checker, wdir, quarantine_dir, seen_files, wal_files)
    for shallow_dir in (checker.workspace_root, checker.workspace_root / ".staging", checker.tracking_dir):
        if shallow_dir.exists() and shallow_dir.is_dir() and not is_reparse_entry(shallow_dir):
            _collect_dir_wal_files(checker, shallow_dir, None, seen_files, wal_files)
    checker._cached_walk = (cache_dirs, wal_files, wal_dirs)
    return checker._cached_walk


def is_committed_wal(wal_file: Path) -> bool:
    """Restituisce True solo se l'ultimo record valido del file WAL e COMMITTED."""
    try:
        raw = wal_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False
    if not raw:
        return False
    try:
        obj = json.loads(raw)
        return isinstance(obj, dict) and str(obj.get("state", "")).strip().upper() == "COMMITTED"
    except _WAL_JSON_EXC:
        obj = None
    for ln in reversed(raw.splitlines()):
        ln_s = ln.strip()
        if not ln_s:
            continue
        try:
            rec = json.loads(ln_s)
        except _WAL_JSON_EXC:
            return False
        return isinstance(rec, dict) and str(rec.get("state", "")).strip().upper() == "COMMITTED"
    return False


def _quarantine_or_remove_wal(wf: Path, quarantine_dir: Path, can_quarantine: bool, stamp_ns: int, idx: int) -> Tuple[bool, bool]:
    if can_quarantine:
        try:
            dest = quarantine_dir / f"{wf.name}.{stamp_ns}_{idx}.quarantine"
            while dest.exists():
                idx += 1
                dest = quarantine_dir / f"{wf.name}.{stamp_ns}_{idx}.quarantine"
            os.replace(wf, dest)
            return True, True
        except OSError:
            pass
    return safe_remove_file(wf), False


def _ensure_wal_quarantine_dir(root_wal_dir: Path, quarantine_dir: Path, has_files: bool) -> bool:
    if not has_files or is_reparse_entry(root_wal_dir) or is_reparse_entry(quarantine_dir):
        return False
    try:
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        return not is_reparse_entry(quarantine_dir) and quarantine_dir.is_dir()
    except OSError:
        return False


def _quarantine_stale_wal_files(stale_wal_files: List[Path], root_wal_dir: Path) -> Tuple[int, int]:
    purged_count, quarantined_count = 0, 0
    quarantine_dir = root_wal_dir / "quarantine"
    q_resolved = quarantine_dir.resolve()
    can_quarantine = _ensure_wal_quarantine_dir(root_wal_dir, quarantine_dir, bool(stale_wal_files))
    stamp_ns = time.time_ns()
    for idx, wf in enumerate(stale_wal_files):
        if is_reparse_entry(wf) or wf.parent.resolve() == q_resolved:
            continue
        ok, did_quarantine = _quarantine_or_remove_wal(wf, quarantine_dir, can_quarantine, stamp_ns, idx)
        purged_count += int(ok)
        quarantined_count += int(ok and did_quarantine)
    return purged_count, quarantined_count


def _cleanup_empty_wal_dirs(stale_wal_dirs: List[Path], root_wal_dir: Path) -> None:
    for wd in stale_wal_dirs:
        try:
            if not is_reparse_entry(wd) and wd.resolve() != root_wal_dir and wd.exists() and not any(wd.iterdir()):
                safe_remove_dir(wd)
        except OSError:
            continue


def _purge_stale_wal_entries_locked(stale_wal_files: List[Path], stale_wal_dirs: List[Path], root_wal_dir: Path) -> Tuple[int, int]:
    purged_count, quarantined_count = _quarantine_stale_wal_files(stale_wal_files, root_wal_dir)
    _cleanup_empty_wal_dirs(stale_wal_dirs, root_wal_dir)
    return purged_count, quarantined_count


def _is_stale_uncommitted_wal(checker: Any, f_path: Path, quarantine_dir: Path, now: float, ttl_seconds: float) -> bool:
    try:
        if is_reparse_entry(f_path) or f_path.parent.resolve() == quarantine_dir or not f_path.exists():
            return False
        return (now - f_path.stat().st_mtime) > ttl_seconds and not checker._is_committed_wal(f_path)
    except OSError:
        return False


def check_and_purge_stale_wals(
    checker: Any, auto_fix: bool, ttl_seconds: float = 60.0
) -> Dict[str, Any]:
    """Scansiona le directory .wal canoniche e mette in quarantena i WAL scaduti sotto mutex L1."""
    now = time.time()
    root_wal_dir = (checker.workspace_root / ".wal").resolve()
    quarantine_dir = (root_wal_dir / "quarantine").resolve()
    _, wal_candidates, stale_wal_dirs = checker._scan_workspace_once()
    stale_wal_files = [
        f_path for f_path in wal_candidates if _is_stale_uncommitted_wal(checker, f_path, quarantine_dir, now, ttl_seconds)
    ]

    purged_count, quarantined_count = 0, 0
    if auto_fix and (stale_wal_files or stale_wal_dirs):
        with FailClosedNamedMutex(get_repo_batch_mutex_name(checker.workspace_root), wait_ms=3000):
            purged_count, quarantined_count = _purge_stale_wal_entries_locked(
                stale_wal_files, stale_wal_dirs, root_wal_dir
            )

    return {
        "passed": True if auto_fix else (len(stale_wal_files) == 0),
        "ttl_seconds": ttl_seconds,
        "stale_wals_detected": len(stale_wal_files),
        "purged_count": purged_count,
        "quarantined_count": quarantined_count,
    }
