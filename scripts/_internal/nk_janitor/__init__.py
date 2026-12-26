# [ROLE]: NK Janitor package orchestrator, hygiene stamp check, and backward-compatible exports.
"""NK Janitor: igiene ciclica 3-stadi, quarantena SHA-256, archiviazione chat LS e allowlist."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_session_bootstrap.temp_gc import gc_stale_temp_artifacts

from .chat_and_artifacts import (
    DEFAULT_ALLOWLIST,
    DEFAULT_EXTERNAL_REPORT_PATHS,
    _LS_METHOD_RE,
    _PBTXT_ARCHIVED_RE,
    _SKIP_PARTS,
    _UUID_RE,
    _chat_skip_reason,
    _collect_cabina_scan_roots,
    _collect_log_refs_text,
    _collect_static_import_stems,
    _git_tracked_set,
    _is_allowlisted,
    _list_ls_conversations,
    _load_archived_cache,
    _load_cabina_json_data,
    _ls_post,
    _NoRedirectHandler,
    _parse_ts,
    _read_pbtxt_archived_cids,
    _resolve_archived_cache_path,
    _save_archived_cache,
    _scan_disk_chat_uuids,
    _validate_loopback_ls,
    inspect_external_assets_report_only,
    load_cabina_allowlist,
    run_chat_archival,
    scan_stale_app_artifacts,
)
from .quarantine_and_gc import (
    DEFAULT_QUARANTINE_ROOT,
    _D4_SAFE_ENV_NAMES,
    _PROTECTED_ARCHIVE_MARKERS,
    _apply_quarantine,
    _has_ancestor_reparse,
    _has_ntfs_ads,
    _has_running_queue_file,
    _is_forbidden_restore_target,
    _is_locked_oserror,
    _is_protected_archive_path,
    _move_with_retry,
    _prune_expired_grants,
    _prune_orphan_state_dirs,
    _sha256_file,
    _subtree_latest_mtime,
    gc_localappdata_nk_hub,
    purge_quarantine,
    restore_quarantine,
)

HYGIENE_STAMP_REL = Path("nk_tracking") / "hygiene_stamp.json"


def _load_cabina_sweep_data(
    repo_root: Path, sweep_json_path: Optional[Path] = None
) -> Dict[str, Any]:
    if sweep_json_path is not None:
        try:
            return json.loads(sweep_json_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, TypeError) as exc:
            return {
                "l1_actions": [],
                "l2_proposals": [],
                "clean": False,
                "error": f"sweep_json_error:{exc}",
            }
    cab_sweep = repo_root.resolve().parent / "NK_Cabina" / "cabina_sweep.py"
    if not cab_sweep.is_file():
        return {"l1_actions": [], "l2_proposals": [], "clean": True, "sweep_available": False}
    try:
        cmd = [sys.executable, "-B", str(cab_sweep), "--check-only", "--json"]
        res = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", timeout=15.0, check=False
        )
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout)
        return {
            "l1_actions": [],
            "l2_proposals": [],
            "clean": False,
            "error": f"cabina_sweep_rc_{res.returncode}",
        }
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {
            "l1_actions": [],
            "l2_proposals": [],
            "clean": False,
            "error": f"cabina_sweep_exc:{exc}",
        }


def is_hygiene_due(repo_root: Path, *, min_interval_hours: float = 72.0) -> Dict[str, Any]:
    """Verifica se nk_tracking/hygiene_stamp.json manca o ha superato >=72h."""
    stamp_p = Path(repo_root).resolve() / HYGIENE_STAMP_REL
    if not stamp_p.is_file():
        return {"due": True, "reason": "missing_stamp", "stamp_path": str(stamp_p)}
    try:
        data = json.loads(stamp_p.read_text(encoding="utf-8-sig"))
        age_h = (time.time() - float(data.get("ts", 0.0))) / 3600.0
    except (OSError, ValueError, TypeError):
        return {"due": True, "reason": "invalid_stamp", "stamp_path": str(stamp_p)}
    return {
        "due": age_h >= float(min_interval_hours),
        "age_hours": round(age_h, 2),
        "min_interval_hours": min_interval_hours,
        "stamp_path": str(stamp_p),
    }


def _is_isolated_test_mode(
    local_appdata_root: Optional[Path],
    temp_root: Optional[Path],
    app_scan_dirs: Optional[Sequence[Path]],
    antigravity_dir: Optional[Path],
    cabina_sweep_json: Optional[Path],
) -> bool:
    if local_appdata_root is not None:
        return False
    return any(
        val is not None for val in (temp_root, app_scan_dirs, antigravity_dir, cabina_sweep_json)
    )


def _run_localappdata_gc_phase(
    root: Path,
    sweep_data: Dict[str, Any],
    cabina_json: Optional[Path],
    local_appdata_root: Optional[Path],
    dry_run: bool,
    test_isolated: bool,
) -> Dict[str, Any]:
    if test_isolated:
        return {"dry_run": True, "skipped": "ISOLATED_TEST_MODE"}
    prot_roots = [root, *_collect_cabina_scan_roots(root, sweep_data, cabina_json)]
    prot_hashes = {repo_path_hash12(p) for p in prot_roots}
    return gc_localappdata_nk_hub(
        local_appdata_root=local_appdata_root,
        max_age_hours=24.0,
        dry_run=dry_run,
        protected_repo_hashes=prot_hashes,
    )


def _write_hygiene_stamp(root: Path, mode: str, moved_count: int) -> str:
    stamp_p = root / HYGIENE_STAMP_REL
    payload = {
        "ts": time.time(),
        "utc": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "moved_count": moved_count,
    }
    ok_s, err_s = atomic_write_json(stamp_p, payload, ensure_parent=True, fsync_data=False)
    if not ok_s:
        raise OSError(err_s or f"Scrittura hygiene_stamp.json fallita su {stamp_p}")
    return str(stamp_p)


def run_janitor_cycle(
    repo_root: Path,
    *,
    mode: str = "dry_run",
    quarantine_root: Optional[Path] = None,
    antigravity_dir: Optional[Path] = None,
    cabina_json: Optional[Path] = None,
    cabina_sweep_json: Optional[Path] = None,
    app_scan_dirs: Optional[Sequence[Path]] = None,
    external_paths: Optional[Sequence[Path]] = None,
    chat_max_age_days: float = 15.0,
    app_max_age_days: float = 30.0,
    retention_days: float = 14.0,
    max_unlisted_probes: int = 50,
    chat_budget_sec: float = 20.0,
    write_stamp: bool = False,
    temp_root: Optional[Path] = None,
    local_appdata_root: Optional[Path] = None,
    archived_cache_path: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Esegue il ciclo completo di igiene NK Janitor (--dry-run o --quarantine)."""
    root = Path(repo_root).resolve()
    eff_env = os.environ if env is None else env
    q_root = Path(
        quarantine_root or eff_env.get("NK_QUARANTINE_ROOT", "") or DEFAULT_QUARANTINE_ROOT
    )
    dry_run = mode != "quarantine"
    allowlist = load_cabina_allowlist(root, cabina_json)
    temp_res = gc_stale_temp_artifacts(
        root, max_age_hours=24.0, time_budget_sec=2.0, temp_root=temp_root, dry_run=dry_run
    )
    sweep_data = _load_cabina_sweep_data(root, cabina_sweep_json)
    test_isolated = _is_isolated_test_mode(
        local_appdata_root, temp_root, app_scan_dirs, antigravity_dir, cabina_sweep_json
    )
    localappdata_res = _run_localappdata_gc_phase(
        root, sweep_data, cabina_json, local_appdata_root, dry_run, test_isolated
    )
    app_cands, app_skipped = scan_stale_app_artifacts(
        root,
        sweep_data=sweep_data,
        allowlist=allowlist,
        max_age_days=app_max_age_days,
        scan_dirs=app_scan_dirs,
        cabina_json=cabina_json,
    )
    chat_res = run_chat_archival(
        ag_dir=antigravity_dir,
        max_age_days=chat_max_age_days,
        apply_archive=not dry_run,
        max_unlisted_probes=max_unlisted_probes,
        chat_budget_sec=chat_budget_sec,
        env=eff_env,
        archived_cache_path=archived_cache_path,
        local_appdata_root=local_appdata_root,
    )
    default_ext = () if test_isolated else DEFAULT_EXTERNAL_REPORT_PATHS
    ext_report = inspect_external_assets_report_only(
        external_paths if external_paths is not None else default_ext
    )
    out: Dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "QUARANTINED",
        "passed": True,
        "dry_run": dry_run,
        "allowlist": list(allowlist),
        "temp_gc": temp_res,
        "localappdata_gc": localappdata_res,
        "cabina_sweep_clean": bool(sweep_data.get("clean", False)),
        "quarantine_candidates": app_cands,
        "skipped_items": app_skipped,
        "chats": chat_res,
        "external_assets_report_only": ext_report,
        "quarantine_id": None,
        "manifest_path": None,
        "moved_count": 0,
    }
    if not dry_run:
        qid, man_p, moved, q_skip = _apply_quarantine(
            app_cands, q_root, retention_days=retention_days
        )
        out.update(
            {
                "quarantine_id": qid if moved else None,
                "manifest_path": str(man_p) if man_p else None,
                "moved_count": len(moved),
                "moved_items": moved,
                "skipped_items": app_skipped + q_skip,
            }
        )
    if not dry_run or write_stamp:
        out["hygiene_stamp_path"] = _write_hygiene_stamp(root, mode, int(out["moved_count"]))
    return out


__all__ = [
    "DEFAULT_ALLOWLIST",
    "DEFAULT_EXTERNAL_REPORT_PATHS",
    "DEFAULT_QUARANTINE_ROOT",
    "HYGIENE_STAMP_REL",
    "_D4_SAFE_ENV_NAMES",
    "_LS_METHOD_RE",
    "_NoRedirectHandler",
    "_PBTXT_ARCHIVED_RE",
    "_PROTECTED_ARCHIVE_MARKERS",
    "_SKIP_PARTS",
    "_UUID_RE",
    "_apply_quarantine",
    "_chat_skip_reason",
    "_collect_cabina_scan_roots",
    "_collect_log_refs_text",
    "_collect_static_import_stems",
    "_git_tracked_set",
    "_has_ancestor_reparse",
    "_has_ntfs_ads",
    "_has_running_queue_file",
    "_is_allowlisted",
    "_is_forbidden_restore_target",
    "_is_locked_oserror",
    "_is_protected_archive_path",
    "_list_ls_conversations",
    "_load_archived_cache",
    "_load_cabina_json_data",
    "_load_cabina_sweep_data",
    "_ls_post",
    "_move_with_retry",
    "_parse_ts",
    "_prune_expired_grants",
    "_prune_orphan_state_dirs",
    "_read_pbtxt_archived_cids",
    "_resolve_archived_cache_path",
    "_save_archived_cache",
    "_scan_disk_chat_uuids",
    "_sha256_file",
    "_subtree_latest_mtime",
    "_validate_loopback_ls",
    "datetime",
    "gc_localappdata_nk_hub",
    "inspect_external_assets_report_only",
    "is_hygiene_due",
    "load_cabina_allowlist",
    "purge_quarantine",
    "restore_quarantine",
    "run_chat_archival",
    "run_janitor_cycle",
    "scan_stale_app_artifacts",
    "timezone",
]
