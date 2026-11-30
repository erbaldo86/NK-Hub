# -*- coding: utf-8 -*-
"""Pulizia directory, igiene WAL e retention report per preflight_health_check."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from _internal.nk_common.constants import VERSION as _COMMON_VERSION
from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.nvme_mirror_helpers import safe_rmtree  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.parallel_cli_ops import gc_stale_nk_parallel_dirs
from _internal.nk_common.staging_manifest import is_reparse_entry  # noqa: F401
from _internal.nk_common.win32_mutex import (
    create_or_open_named_mutex,  # noqa: F401
    get_named_mutex_name,
    get_repo_batch_mutex_name,  # noqa: F401
    release_win32_mutex,  # noqa: F401
)
from _internal.preflight_health_check.temp_gc import gc_stale_temp_artifacts
from _internal.preflight_health_check.wal_hygiene import (  # noqa: F401
    _cleanup_empty_wal_dirs,
    _ensure_wal_quarantine_dir,
    _is_regular_wal_entry,
    _is_stale_uncommitted_wal,
    _purge_stale_wal_entries_locked,
    _quarantine_or_remove_wal,
    _quarantine_stale_wal_files,
    canonical_wal_directories,
    check_and_purge_stale_wals,
    is_committed_wal,
    is_wal_filename,
    safe_remove_dir,
    safe_remove_file,
    scan_workspace_once,
)

VERSION: str = _COMMON_VERSION
DEFAULT_VERSION: str = VERSION


def _resolve_anchor_root(anchor_path: Path, workspace_root: Optional[Path] = None) -> Path:
    if workspace_root is not None:
        return Path(workspace_root).resolve()
    resolved = Path(anchor_path).resolve()
    if resolved.parent.name == "anchor" and resolved.parent.parent.name == "nk_tracking":
        return resolved.parent.parent.parent
    return resolved.parent


def _write_anchor_atomic(anchor_path: Path, text: str, workspace_root: Optional[Path] = None) -> None:
    """Scrive session_anchor.jsonl in modo atomico sotto gerarchia NK_HandoffState -> NK_FileLock."""
    eff_root = _resolve_anchor_root(anchor_path, workspace_root)
    handoff_mtx = get_named_mutex_name(eff_root, "Global\\NK_HandoffState", chars=16)
    file_mtx = get_named_mutex_name(Path(anchor_path).resolve(), "Global\\NK_FileLock", chars=64)
    with FailClosedNamedMutex(handoff_mtx, wait_ms=2000), FailClosedNamedMutex(file_mtx, wait_ms=2000):
        ok, err = atomic_write_text(anchor_path, text)
        if not ok:
            raise OSError(err or f"Atomic write failed for {anchor_path}")


def check_ssot_anchor(checker: Any, auto_fix: bool) -> Dict[str, Any]:
    """Verifica l'esistenza e la validita JSONL di session_anchor.jsonl."""
    passed = True
    details: List[str] = []

    if not checker.anchor_file.exists():
        if auto_fix:
            checker.anchor_file.parent.mkdir(parents=True, exist_ok=True)
            init_entry = {
                "event": "PREFLIGHT_HEALTH_CHECK_INITIALIZED",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "status": "INITIALIZED",
            }
            _write_anchor_atomic(checker.anchor_file, json.dumps(init_entry) + "\n")
            details.append("Created canonical session_anchor.jsonl.")
        else:
            passed = False
            details.append("Canonical session_anchor.jsonl is missing.")
    else:
        try:
            raw_lines = checker.anchor_file.read_text(encoding="utf-8").splitlines()
            valid_lines: List[str] = []
            seen_lines = set()
            had_invalid = False
            for line in raw_lines:
                stripped = line.strip()
                if not stripped:
                    had_invalid = True
                    continue
                try:
                    json.loads(stripped)
                    if stripped not in seen_lines:
                        seen_lines.add(stripped)
                        valid_lines.append(stripped)
                    else:
                        had_invalid = True
                except json.JSONDecodeError:
                    had_invalid = True

            if had_invalid:
                if auto_fix and valid_lines:
                    _write_anchor_atomic(
                        checker.anchor_file, "\n".join(valid_lines) + "\n"
                    )
                    details.append("Sanitized session_anchor.jsonl.")
                elif not valid_lines:
                    passed = False
                    details.append("session_anchor.jsonl contains corrupted JSONL.")
                else:
                    passed = False
                    details.append("session_anchor.jsonl contains corrupted or duplicate JSONL entries.")
        except Exception as exc:
            passed = False
            details.append(f"Error reading session_anchor.jsonl: {exc}")

    rogue_root_anchor = checker.workspace_root / "session_anchor.jsonl"
    if rogue_root_anchor.exists():
        if auto_fix:
            safe_remove_file(rogue_root_anchor)
            details.append("Removed duplicate session_anchor.jsonl from workspace root.")
        else:
            passed = False
            details.append("Rogue session_anchor.jsonl found in workspace root.")

    return {
        "passed": passed,
        "canonical_path": str(checker.anchor_file),
        "details": details,
    }


def _maybe_gc_parallel(auto_fix: bool) -> Optional[Dict[str, Any]]:
    return gc_stale_nk_parallel_dirs(max_age_hours=24.0) if auto_fix else None


def _maybe_gc_temp(workspace_root: Path, auto_fix: bool) -> Optional[Dict[str, Any]]:
    return gc_stale_temp_artifacts(workspace_root) if auto_fix else None


def check_staging_and_temp(checker: Any, auto_fix: bool) -> Dict[str, Any]:
    """Pulisce cartelle temporanee orfane, .patch in stashes e garantisce manifests/."""
    orphan_dirs = [checker.workspace_root / ".commit_ready", checker.workspace_root / ".sandbox_tmp", checker.workspace_root / ".temp_sandbox"]
    cleaned: List[str] = []
    passed = True
    for d in orphan_dirs:
        if d.exists():
            if auto_fix:
                safe_remove_dir(d)
                cleaned.append(str(d.name))
            else:
                passed = False
                cleaned.append(f"Orphan found: {d.name}")
    if checker.stashes_dir.exists() and checker.stashes_dir.is_dir():
        for pf in sorted(checker.stashes_dir.glob("*.patch")):
            if auto_fix:
                if safe_remove_file(pf):
                    cleaned.append(f"handoff/stashes/{pf.name}")
            else:
                passed = False
                cleaned.append(f"Orphan patch found: handoff/stashes/{pf.name}")
        if auto_fix and checker.stashes_dir.exists() and not any(checker.stashes_dir.iterdir()):
            if safe_remove_dir(checker.stashes_dir):
                cleaned.append("handoff/stashes")
    if checker.tracking_dir.exists() and not checker.manifests_dir.exists() and auto_fix:
        checker.manifests_dir.mkdir(parents=True, exist_ok=True)
        cleaned.append("nk_tracking/manifests")
    staging_dir = checker.workspace_root / ".staging"
    if not staging_dir.exists() and auto_fix:
        staging_dir.mkdir(exist_ok=True)
        (staging_dir / ".gitkeep").touch(exist_ok=True)
    return {"passed": passed, "cleaned_directories": cleaned, "parallel_gc": _maybe_gc_parallel(auto_fix), "temp_gc": _maybe_gc_temp(checker.workspace_root, auto_fix), "manifests_exists": checker.manifests_dir.exists(), "details": "Staging and stashes hygiene verified." if passed else f"Orphan items: {cleaned}"}
