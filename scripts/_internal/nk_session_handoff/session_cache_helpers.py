# -*- coding: utf-8 -*-
"""Helper memoizzazione cache SHA e retention sessioni per nk_session_handoff."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import List, Optional, Set, Tuple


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
    if len(entries) > max_files:
        for _, _, stale in sorted(entries, key=lambda item: (item[0], item[1]), reverse=True)[max_files:]:
            try:
                stale.unlink()
            except OSError:
                pass


def _entry_mtime_ns(item: os.DirEntry[str], default_ns: int = 0) -> int:
    """Restituisce st_mtime_ns di una DirEntry gestendo errori OS in modo piatto."""
    try:
        return item.stat(follow_symlinks=False).st_mtime_ns
    except OSError:
        return default_ns


def _dir_latest_activity_ns(dir_path: Path, base_mtime_ns: int) -> int:
    """Calcola il timestamp piu' recente tra la directory e i suoi artefatti diretti."""
    best_ns = base_mtime_ns
    try:
        with os.scandir(dir_path) as it:
            items = list(it)
    except OSError:
        return best_ns
    for item in items:
        best_ns = max(best_ns, _entry_mtime_ns(item, best_ns))
    return best_ns


def _scan_session_dir_candidate(entry: os.DirEntry[str], sessions_dir: Path) -> Optional[Tuple[int, str, Path]]:
    """Valuta una singola directory in nk_tracking/sessions/ restituendo (mtime_ns, name, path)."""
    try:
        if not entry.is_dir(follow_symlinks=False):
            return None
        entry_res = Path(entry.path).resolve()
        if not entry_res.is_relative_to(sessions_dir):
            return None
        act_ns = _dir_latest_activity_ns(entry_res, entry.stat(follow_symlinks=False).st_mtime_ns)
        return (act_ns, entry.name, entry_res)
    except OSError:
        return None


def _select_retained_session_names(
    candidates: List[Tuple[int, str, Path]],
    active_conversation_id: Optional[str],
    max_sessions: int,
) -> Set[str]:
    """Seleziona fino a max_sessions nomi sessione da preservare inclusa quella attiva."""
    keep_names: Set[str] = set()
    active_clean = str(active_conversation_id or "").strip()
    if active_clean and any(row[1] == active_clean for row in candidates):
        keep_names.add(active_clean)
    for _, name, _ in candidates:
        if len(keep_names) >= max_sessions:
            break
        keep_names.add(name)
    return keep_names
