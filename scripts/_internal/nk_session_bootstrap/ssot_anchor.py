# -*- coding: utf-8 -*-
# [ROLE]: Atomic session_anchor.jsonl JSONL integrity validation and rogue-file cleanup.
"""Atomic writer, JSONL validator, and root-rogue check for canonical session_anchor.jsonl."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from ..nk_common.io import atomic_write_text, is_reparse_entry
from ..nk_common.nvme_storage_guards import FailClosedNamedMutex, get_named_mutex_name


def _unlink_rogue_anchor_file(file_path: Path) -> bool:
    """Remove a rogue root anchor file handling Windows readonly attributes (reparse-safe)."""
    if is_reparse_entry(file_path):
        return False
    if not file_path.exists():
        return True
    try:
        os.chmod(file_path, stat.S_IWRITE)
        file_path.unlink()
        return True
    except OSError:
        return not file_path.exists()


def _write_anchor_atomic(anchor_path: Path, text: str, workspace_root: Path) -> None:
    h_mtx = get_named_mutex_name(workspace_root.resolve(), "Global\\NK_HandoffState", chars=16)
    f_mtx = get_named_mutex_name(anchor_path.resolve(), "Global\\NK_FileLock", chars=64)
    with FailClosedNamedMutex(h_mtx, wait_ms=2000), FailClosedNamedMutex(f_mtx, wait_ms=2000):
        ok, err = atomic_write_text(anchor_path, text)
        if not ok:
            raise OSError(err or f"Atomic write failed for {anchor_path}")


def _validate_anchor_jsonl(checker: Any, auto_fix: bool) -> Tuple[bool, List[str]]:
    valid: List[str] = []
    seen: Set[str] = set()
    had_invalid = False
    try:
        lines = checker.anchor_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return False, [f"Error reading session_anchor.jsonl: {exc}"]
    for line in lines:
        s = line.strip()
        if not s or s in seen:
            had_invalid = True
            continue
        try:
            json.loads(s)
            seen.add(s)
            valid.append(s)
        except json.JSONDecodeError:
            had_invalid = True
    if not had_invalid:
        return True, []
    if auto_fix and valid:
        _write_anchor_atomic(checker.anchor_file, "\n".join(valid) + "\n", checker.workspace_root)
        return True, ["Sanitized session_anchor.jsonl."]
    msg = (
        "session_anchor.jsonl contains corrupted JSONL."
        if not valid
        else "session_anchor.jsonl contains corrupted or duplicate JSONL entries."
    )
    return False, [msg]


def check_ssot_anchor(checker: Any, auto_fix: bool) -> Dict[str, Any]:
    """Verifica esistenza e validita JSONL di session_anchor.jsonl."""
    passed, details = True, []
    if not checker.anchor_file.exists():
        if auto_fix:
            checker.anchor_file.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "event": "PREFLIGHT_HEALTH_CHECK_INITIALIZED",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "status": "INITIALIZED",
            }
            _write_anchor_atomic(
                checker.anchor_file, json.dumps(entry) + "\n", checker.workspace_root
            )
            details.append("Created canonical session_anchor.jsonl.")
        else:
            passed, details = False, ["Canonical session_anchor.jsonl is missing."]
    else:
        passed, d_lines = _validate_anchor_jsonl(checker, auto_fix)
        details.extend(d_lines)
    rogue = checker.workspace_root / "session_anchor.jsonl"
    if rogue.exists() or rogue.is_symlink() or is_reparse_entry(rogue):
        if auto_fix:
            if _unlink_rogue_anchor_file(rogue):
                details.append("Removed duplicate session_anchor.jsonl from workspace root.")
            else:
                passed = False
                details.append("Failed to remove rogue session_anchor.jsonl (reparse or locked).")
        else:
            passed = False
            details.append("Rogue session_anchor.jsonl found in workspace root.")
    return {"passed": passed, "canonical_path": str(checker.anchor_file), "details": details}


__all__ = ["check_ssot_anchor"]
