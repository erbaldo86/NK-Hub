# -*- coding: utf-8 -*-
"""
Helper per pruning sicuro directory vuote, Git sync isolato e finalizzazione post-commit 2PC.
Modulo: scripts/_internal/win32_2pc_engine/tensor_session_helpers.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from _internal.nk_common.constants import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES
from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.win32_mutex import repo_path_hash12

from . import constants as _consts
from . import staging_guards as _guards
from .io_and_paths import _is_reparse_point, _win_long_path
from .mutex import Win32NamedMutex

_PROTECTED_PRUNE_DIRS = frozenset({
    "",
    ".",
    ".agents",
    ".agents/plugins",
    ".agents/plugins/nk-gate",
    ".agents/skills",
    ".agents/agents",
    "scripts",
    "tests",
    "nk_tracking",
    "nk_tracking/reports_and_briefs",
    "nk_genome",
})


def _is_safe_prunable_dir(curr: Path, root: Path, real_root: Path) -> bool:
    """Verifica che curr sia interno a root, non protetto e non reparse point."""
    if curr == root or curr == real_root or curr.parent == curr:
        return False
    try:
        rel_dir = curr.relative_to(root).as_posix().lower()
    except ValueError:
        return False
    if rel_dir in _PROTECTED_PRUNE_DIRS or _is_reparse_point(curr):
        return False
    real_curr = Path(os.path.realpath(str(curr)))
    return real_curr != real_root and real_root in real_curr.parents


def _try_remove_empty_dir(curr_lp: Path) -> bool:
    """Rimuove curr_lp solo se esiste come directory reale vuota."""
    if not curr_lp.exists():
        return True
    if not curr_lp.is_dir() or _is_reparse_point(curr_lp):
        return False
    try:
        with os.scandir(curr_lp) as dir_it:
            if next(dir_it, None) is not None:
                return False
        os.rmdir(curr_lp)
    except OSError:
        return False
    return True


def _prune_deleted_parent_dirs(deleted_parents: List[Path], root: Path, real_root: Path) -> None:
    """Rimuove dal basso verso l'alto le cartelle svuotate non protette."""
    for start_parent in sorted(set(deleted_parents), key=lambda p: len(p.parts), reverse=True):
        curr = start_parent
        while _is_safe_prunable_dir(curr, root, real_root):
            if not _try_remove_empty_dir(_win_long_path(curr)):
                break
            curr = curr.parent


def build_namespaced_stash_ref(lane_id: Optional[str] = None) -> str:
    """Genera un riferimento stash isolato per lane e UUID senza collisioni parallele."""
    tag = validate_lane_id(lane_id) if lane_id else "legacy"
    return f"nk_2pc_{tag}_{uuid.uuid4().hex[:8]}"


def _wait_git_index_unlocked(root: Path, max_wait_s: float = 2.0) -> bool:
    idx_lock = root / ".git" / "index.lock"
    deadline = time.monotonic() + max_wait_s
    while idx_lock.exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _run_git_sync_under_mutex(git_exe: str, root: Path, committed: List[Dict[str, Any]], deleted: List[str]) -> bool:
    import subprocess

    with Win32NamedMutex(f"Local\\NK_GitSync_{repo_path_hash12(root)}", timeout_ms=10000, is_path=False):
        if (root / ".git").exists() and not _wait_git_index_unlocked(root):
            return False
        files_to_sync: List[str] = [c["relative_path"] for c in committed]
        ok = subprocess.run([git_exe, "add", "--"] + files_to_sync, cwd=str(root), capture_output=True, text=True, check=False, timeout=15.0).returncode == 0 if files_to_sync else True
        if deleted:
            subprocess.run([git_exe, "rm", "--cached", "--ignore-unmatch", "--"] + deleted, cwd=str(root), capture_output=True, text=True, check=False, timeout=15.0)
        return ok


def run_git_sync(root: Path, committed: List[Dict[str, Any]], deleted: List[str]) -> bool:
    """Esegue git add e git rm --cached sotto mutex dedicati rispettando .git/index.lock."""
    import shutil

    git_exe = shutil.which("git")
    if not git_exe:
        print("[WARN] Eseguibile 'git' non trovato nel PATH; sincronizzazione Git saltata.", file=sys.stderr)
        return False
    try:
        return _run_git_sync_under_mutex(git_exe, root, committed, deleted)
    except Exception:
        return False


def _parse_patch_notes_frontmatter_ms(head: str) -> str:
    for line in head.splitlines():
        if line.strip().startswith("milestone_anchor_id:"):
            val = line.split(":", 1)[1].strip().strip("\"'")
            return val if (val and val not in PLACEHOLDER_MILESTONES) else ""
    return ""


def _resolve_promotion_milestone(root: Path, milestone: Optional[str]) -> str:
    clean = str(milestone or "").strip()
    if clean and clean not in PLACEHOLDER_MILESTONES:
        return clean
    pn_path = root / "nk_genome" / "PATCH_NOTES.md"
    try:
        if pn_path.is_file() and not _is_reparse_point(pn_path):
            val = _parse_patch_notes_frontmatter_ms(pn_path.read_text(encoding="utf-8", errors="replace")[:2048])
            if val:
                return val
    except OSError:
        pass
    return DEFAULT_MILESTONE_ID


def _finalize_promotion_records(
    root: Path, milestone: Optional[str], committed: List[Dict[str, Any]], deleted: List[str],
    overridden_paths: List[str], governance_override_reason: Optional[str], git_sync: bool,
) -> bool:
    """Registra session anchor, eventuale audit override e esegue git sync sotto mutex."""
    tracking_dir = root / "nk_tracking"
    eff_ms = _resolve_promotion_milestone(root, milestone)
    if (tracking_dir.is_dir() or milestone) and (committed or deleted or milestone):
        anchor_fn = _consts._get_facade_attr("record_session_anchor_commit", _guards.record_session_anchor_commit)
        anchor_fn(root, eff_ms, committed, deleted)
    if overridden_paths:
        audit_fn = _consts._get_facade_attr("record_governance_override_audit", _guards.record_governance_override_audit)
        audit_fn(root, eff_ms, str(governance_override_reason or ""), overridden_paths)
    return run_git_sync(root, committed, deleted) if git_sync else False
