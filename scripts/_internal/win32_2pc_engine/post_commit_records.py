# -*- coding: utf-8 -*-
# [ROLE]: Post-commit directory pruning, Git sync, anchor records, and changelog materialization.
"""Helper post-commit foglia: pruning directory, Git sync, anchor commit e changelog.d/*.md."""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import validate_lane_id

from . import constants as _consts
from .constants import (
    _atomic_write_bytes,
    _extract_patch_notes_headers,
    _is_reparse_point,
    _unlink_with_retry,
    _win_long_path,
)
from .governance_auth import record_governance_override_audit, record_session_anchor_commit
from .mutex import Win32NamedMutex

_PROTECTED_PRUNE_DIRS = frozenset(
    {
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
    }
)


def _is_safe_prunable_dir(curr: Path, root: Path, real_root: Path) -> bool:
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


def _try_rmdir_if_empty(curr_lp: Path) -> bool:
    try:
        with os.scandir(curr_lp) as dir_it:
            if next(dir_it, None) is not None:
                return False
        os.rmdir(curr_lp)
        return True
    except OSError:
        return False


def _prune_single_parent_chain(start_parent: Path, root: Path, real_root: Path) -> None:
    curr = start_parent
    while _is_safe_prunable_dir(curr, root, real_root):
        curr_lp = _win_long_path(curr)
        if not curr_lp.exists():
            curr = curr.parent
            continue
        if not curr_lp.is_dir() or _is_reparse_point(curr_lp) or not _try_rmdir_if_empty(curr_lp):
            break
        curr = curr.parent


def _prune_deleted_parent_dirs(deleted_parents: List[Path], root: Path, real_root: Path) -> None:
    for start_parent in sorted(set(deleted_parents), key=lambda p: len(p.parts), reverse=True):
        _prune_single_parent_chain(start_parent, root, real_root)


def build_namespaced_stash_ref(lane_id: Optional[str] = None) -> str:
    """Genera un riferimento stash isolato per lane e UUID senza collisioni parallele."""
    return f"nk_2pc_{validate_lane_id(lane_id) if lane_id else 'legacy'}_{uuid.uuid4().hex[:8]}"


def _wait_git_index_unlocked(root: Path, max_wait_s: float = 2.0) -> bool:
    idx_lock, deadline = root / ".git" / "index.lock", time.monotonic() + max_wait_s
    while idx_lock.exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _run_git_sync_under_mutex(
    git_exe: str, root: Path, committed: List[Dict[str, Any]], deleted: List[str]
) -> bool:
    import subprocess

    with Win32NamedMutex(
        f"Local\\NK_GitSync_{repo_path_hash12(root)}", timeout_ms=10000, is_path=False
    ):
        if (root / ".git").exists() and not _wait_git_index_unlocked(root):
            return False
        files_to_sync = [c["relative_path"] for c in committed]
        ok = (
            subprocess.run(
                [git_exe, "add", "--"] + files_to_sync,
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
                timeout=15.0,
            ).returncode
            == 0
            if files_to_sync
            else True
        )
        if deleted:
            rm_rc = subprocess.run(
                [git_exe, "rm", "--cached", "--ignore-unmatch", "--"] + deleted,
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
                timeout=15.0,
            ).returncode
            ok = ok and (rm_rc == 0)
        return ok


def run_git_sync(root: Path, committed: List[Dict[str, Any]], deleted: List[str]) -> bool:
    """Esegue git add e git rm --cached sotto mutex dedicati rispettando .git/index.lock."""
    import shutil

    git_exe = shutil.which("git")
    if not git_exe:
        print(
            "[WARN] Eseguibile 'git' non trovato nel PATH; sincronizzazione Git saltata.",
            file=sys.stderr,
        )
        return False
    try:
        return _run_git_sync_under_mutex(git_exe, root, committed, deleted)
    except Exception:
        return False


def _extract_anchor_from_patch_notes(pn_path: Path) -> Optional[str]:
    try:
        if not (pn_path.is_file() and not _is_reparse_point(pn_path)):
            return None
        for line in pn_path.read_text(encoding="utf-8", errors="replace")[:2048].splitlines():
            if line.strip().startswith("milestone_anchor_id:"):
                val = line.split(":", 1)[1].strip().strip("\"'")
                return val if (val and val not in PLACEHOLDER_MILESTONES) else None
    except OSError:
        pass
    return None


def _resolve_promotion_milestone(root: Path, milestone: Optional[str]) -> str:
    clean = str(milestone or "").strip()
    if clean and clean not in PLACEHOLDER_MILESTONES:
        return clean
    return (
        _extract_anchor_from_patch_notes(root / "nk_genome" / "PATCH_NOTES.md")
        or DEFAULT_MILESTONE_ID
    )


def _finalize_promotion_records(
    root: Path,
    milestone: Optional[str],
    committed: List[Dict[str, Any]],
    deleted: List[str],
    overridden_paths: List[str],
    governance_override_reason: Optional[str],
    git_sync: bool,
) -> bool:
    eff_ms = _resolve_promotion_milestone(root, milestone)
    if ((root / "nk_tracking").is_dir() or milestone) and (committed or deleted or milestone):
        _consts._get_facade_attr("record_session_anchor_commit", record_session_anchor_commit)(
            root, eff_ms, committed, deleted
        )
    if overridden_paths:
        _consts._get_facade_attr(
            "record_governance_override_audit", record_governance_override_audit
        )(root, eff_ms, str(governance_override_reason or ""), overridden_paths)
    return run_git_sync(root, committed, deleted) if git_sync else False


def _find_patch_notes_insert_index(lines: List[str]) -> int:
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                start_idx = idx + 1
                break
    for idx in range(start_idx, len(lines)):
        if lines[idx].lstrip().startswith("## "):
            return idx
    insert_at = start_idx
    while insert_at < len(lines) and (
        not lines[insert_at].strip() or lines[insert_at].strip().startswith(("# ", ">", "---"))
    ):
        insert_at += 1
    return insert_at


def _collect_changelog_blocks(
    fragments: List[Path], existing_headers: set[str]
) -> Tuple[List[str], List[str]]:
    new_blocks, consumed = [], []
    for frag in fragments:
        consumed.append(frag.name)
        if not (
            raw_frag := _win_long_path(frag)
            .read_bytes()
            .decode("utf-8-sig", errors="replace")
            .strip()
        ):
            continue
        frag_headers = _extract_patch_notes_headers(raw_frag)
        if frag_headers and all(h in existing_headers for h in frag_headers):
            continue
        new_blocks.append(raw_frag)
        existing_headers.update(frag_headers)
    return new_blocks, consumed


def materialize_changelog_fragments(root: Path, *, milestone: Optional[str] = None) -> List[str]:
    """Unisce atomicamente changelog.d/*.md in PATCH_NOTES.md senza perderne lo storico."""
    _ = milestone
    res_root = Path(root).resolve()
    fragments = sorted(
        p
        for fdir in (res_root / "nk_genome" / "changelog.d", res_root / "changelog.d")
        if fdir.is_dir()
        for p in fdir.glob("*.md")
        if p.is_file()
    )
    if not fragments:
        return []
    gen_pn = res_root / "nk_genome" / "PATCH_NOTES.md"
    pn_path = gen_pn if gen_pn.is_file() else (res_root / "PATCH_NOTES.md")
    existing_txt = (
        _win_long_path(pn_path).read_bytes().decode("utf-8-sig", errors="replace")
        if pn_path.is_file()
        else "# Patch Notes\n\n"
    )
    new_blocks, consumed = _collect_changelog_blocks(
        fragments, set(_extract_patch_notes_headers(existing_txt))
    )
    if new_blocks:
        lines = existing_txt.splitlines(keepends=True)
        insert_at = _find_patch_notes_insert_index(lines)
        head_part, tail_part = (
            "".join(lines[:insert_at]).rstrip("\r\n"),
            "".join(lines[insert_at:]).lstrip("\r\n"),
        )
        joined_blocks = "\n\n".join(new_blocks)
        merged = (
            f"{head_part}\n\n{joined_blocks}\n\n{tail_part}"
            if head_part
            else f"{joined_blocks}\n\n{tail_part}"
        ).rstrip() + "\n"
        _atomic_write_bytes(pn_path, merged.encode("utf-8"))
    for frag in fragments:
        _unlink_with_retry(frag)
    return consumed


__all__ = [
    "_PROTECTED_PRUNE_DIRS",
    "_collect_changelog_blocks",
    "_extract_anchor_from_patch_notes",
    "_finalize_promotion_records",
    "_find_patch_notes_insert_index",
    "_is_safe_prunable_dir",
    "_prune_deleted_parent_dirs",
    "_prune_single_parent_chain",
    "_resolve_promotion_milestone",
    "_run_git_sync_under_mutex",
    "_try_rmdir_if_empty",
    "_wait_git_index_unlocked",
    "build_namespaced_stash_ref",
    "materialize_changelog_fragments",
    "run_git_sync",
]
