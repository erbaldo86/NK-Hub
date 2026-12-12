# -*- coding: utf-8 -*-
"""Diagnostica preflight unificata, WAL hygiene, temp GC e CLI per NK Session Bootstrap."""

from __future__ import annotations

import fnmatch
import json
import locale
import os
import platform
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.dag_wave_scheduler import run_preflight_conflicts_or_waves
from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.lane_leases import gc_stale_nk_parallel_dirs, list_active_leases
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import reconfigure_streams, resolve_staging_dir
from _internal.nk_session_bootstrap.preflight_ssot import (
    CORE_HUB_MODULES, DEFAULT_VERSION, OPTIONAL_APP_MODULES, STANDARD_MODULES_TO_PROBE,
    THIRD_PARTY_MODULES_TO_PROBE, check_baseline_alignment, check_module_availability,
    check_ssot_governance, collect_agents_overlay, format_human_readable,
    get_expected_skills_count, resolve_overlay_file,
)
from _internal.nk_session_bootstrap.wal_hygiene import (
    canonical_wal_directories, check_and_purge_stale_wals, check_ssot_anchor,
    is_committed_wal, is_wal_filename, safe_remove_dir, safe_remove_file, scan_workspace_once,
)

_UUID_TAIL_RE = re.compile(r"_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", flags=re.IGNORECASE)
_TEMP_PREFIX_REPORTS = ("FORENSIC_INSPECTOR_", "PROMPT_A_", "PROMPT_B_")
_ORPHAN_TEMP_DIR_PREFIXES: Tuple[str, ...] = (
    "nk_g1_fast_vtpl_", "nk_g1_tc_tpl_", "nk_somega_ov_", "nk_pytest_iso_",
    "nk_cmd_iso_", "nk_audit_base_", "nk_audit_slots_", "nk_mut_bt_", "nk_mut_wbt_", "nk_sbfl_",
)
_HOOKS_GC_KEEP_PREFIXES: Tuple[str, ...] = ("l0_gate_", "session_start_cache_", "acs_thresholds_cache")
_PERIODIC_TEMP_GC_INTERVAL_SEC: float = 21600.0
_PERIODIC_TEMP_GC_STAMP: str = ".temp_gc_last_run.json"

def _compute_deadline(time_budget_sec: Optional[float]) -> Optional[float]:
    return None if time_budget_sec is None else time.perf_counter() + max(0.01, float(time_budget_sec))

def _budget_exhausted(count: int, max_items: Optional[int], deadline: Optional[float]) -> bool:
    return (max_items is not None and count >= max_items) or (deadline is not None and time.perf_counter() >= deadline)

def _should_skip_prefix_entry(e: Any, prefix: str, skip_names: Set[str]) -> bool:
    return bool((prefix and not e.name.startswith(prefix)) or e.name.lower() in skip_names)

def _unlink_stale_diags(cands: List[Tuple[float, str, Path]], cutoff_ts: float, deadline: Optional[float]) -> List[str]:
    removed: List[str] = []
    for mtime, name, ep in cands:
        if _budget_exhausted(0, None, deadline):
            break
        if mtime <= cutoff_ts:
            try:
                ep.unlink(missing_ok=True)
                removed.append(name)
            except OSError:
                continue
    return removed

def _gc_diagnostics(
    tmp_root: Path, active_h12: str, cutoff_ts: float, keep_recent: int, deadline: Optional[float] = None,
) -> List[str]:
    diag_dir = tmp_root / "nk_diagnostics"
    if not diag_dir.is_dir() or is_reparse_entry(diag_dir):
        return []
    cands: List[Tuple[float, str, Path]] = []
    skip_diag = {"pytest_shard_timings.json", f"repo_map_cache_{active_h12}.json"}
    try:
        with os.scandir(diag_dir) as it:
            for e in it:
                ep = Path(e.path)
                if is_reparse_entry(ep) or not e.is_file(follow_symlinks=False):
                    continue
                if e.name in skip_diag or fnmatch.fnmatch(e.name, "*_last*.json"):
                    continue
                cands.append((float(e.stat(follow_symlinks=False).st_mtime), e.name, ep))
    except OSError:
        return []
    cands.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return _unlink_stale_diags(cands[max(0, int(keep_recent)) :], cutoff_ts, deadline)


def _clean_empty_sentinel_children(dp: Path) -> List[Path]:
    items = list(dp.iterdir())
    if len(items) != 1 or is_reparse_entry(items[0]):
        return items
    child = items[0]
    if child.name == ".gitkeep" and child.is_file():
        child.unlink(missing_ok=True)
        return []
    if child.name == "active_batches" and child.is_dir() and not any(child.iterdir()):
        child.rmdir()
        return []
    return items


def _gc_single_prefix_dir(dp: Path, mtime: float, cutoff_ts: float, remove_empty: bool) -> bool:
    try:
        if remove_empty and not _clean_empty_sentinel_children(dp):
            dp.rmdir()
            return True
        if mtime <= cutoff_ts:
            return safe_remove_dir(dp)
    except OSError:
        return False
    return False


def _gc_dir_prefixes(
    base_dir: Path, cutoff_ts: float, *, prefix: str = "", skip_names: Set[str] = frozenset(),
    remove_empty: bool = False, max_items: Optional[int] = None, deadline: Optional[float] = None,
) -> List[str]:
    if not base_dir.is_dir() or is_reparse_entry(base_dir):
        return []
    removed: List[str] = []
    try:
        with os.scandir(base_dir) as it:
            for e in it:
                if _budget_exhausted(len(removed), max_items, deadline):
                    break
                if _should_skip_prefix_entry(e, prefix, skip_names):
                    continue
                dp = Path(e.path)
                if is_reparse_entry(dp) or not e.is_dir(follow_symlinks=False):
                    continue
                mtime = float(e.stat(follow_symlinks=False).st_mtime)
                if _gc_single_prefix_dir(dp, mtime, cutoff_ts, remove_empty):
                    removed.append(e.name)
    except OSError:
        return removed
    return removed


def _is_orphan_wal_file_safe_to_gc(wf: Path, cutoff_ts: float) -> bool:
    try:
        if float(wf.stat(follow_symlinks=False).st_mtime) > cutoff_ts:
            return False
        data = json.loads(wf.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    if str(data.get("state", "")).strip().upper() in ("COMMITTED", "COMMITTED_FS", "ABORTED"):
        return True
    raw_tgt = str(data.get("target_path", "")).strip()
    return bool(raw_tgt) and not Path(raw_tgt).exists()

def _try_gc_single_wal_bucket(dp: Path, cutoff_ts: float) -> bool:
    try:
        with os.scandir(dp) as it:
            entries = list(it)
    except OSError:
        return False
    if not entries:
        return _gc_single_prefix_dir(dp, 0.0, cutoff_ts, True)
    return safe_remove_dir(dp) if all(e.is_file(follow_symlinks=False) and is_wal_filename(e.name) and _is_orphan_wal_file_safe_to_gc(Path(e.path), cutoff_ts) for e in entries) else False

def _gc_stale_temp_wal_buckets(tmp_root: Path, cutoff_ts: float, protected: Set[str], max_items: int, deadline: Optional[float] = None) -> List[str]:
    wal_base = tmp_root / "nk_2pc_wal"
    if not wal_base.is_dir() or is_reparse_entry(wal_base):
        return []
    removed: List[str] = []
    try:
        with os.scandir(wal_base) as it:
            for e in it:
                if _budget_exhausted(len(removed), max_items, deadline):
                    break
                dp = Path(e.path)
                if e.name.lower() != "quarantine" and e.name.lower() not in protected and e.is_dir(follow_symlinks=False) and not is_reparse_entry(dp) and float(e.stat(follow_symlinks=False).st_mtime) <= cutoff_ts and _try_gc_single_wal_bucket(dp, cutoff_ts):
                    removed.append(e.name)
    except OSError:
        return removed
    return removed

def _gc_stale_flat_files(target_dir: Path, cutoff_ts: float, keep_prefixes: Tuple[str, ...], max_items: int, deadline: Optional[float] = None) -> List[str]:
    if not target_dir.is_dir() or is_reparse_entry(target_dir):
        return []
    removed: List[str] = []
    try:
        with os.scandir(target_dir) as it:
            for e in it:
                if _budget_exhausted(len(removed), max_items, deadline):
                    break
                ep = Path(e.path)
                if e.is_file(follow_symlinks=False) and not e.name.startswith(keep_prefixes) and not is_reparse_entry(ep) and float(e.stat(follow_symlinks=False).st_mtime) <= cutoff_ts and safe_remove_file(ep):
                    removed.append(e.name)
    except OSError:
        return removed
    return removed

def _gc_extra_orphan_temp_dirs(tmp_root: Path, cutoff_ts: float, protected: Set[str], max_items: int, deadline: Optional[float] = None) -> List[str]:
    removed: List[str] = []
    for pfx in _ORPHAN_TEMP_DIR_PREFIXES:
        if _budget_exhausted(len(removed), max_items, deadline):
            break
        removed.extend(_gc_dir_prefixes(tmp_root, cutoff_ts, prefix=pfx, max_items=max_items - len(removed), deadline=deadline))
    for sub_name, skip in (("nk_tensor_rsi", protected), ("nk_canary_preswap", frozenset())):
        if _budget_exhausted(len(removed), max_items, deadline):
            break
        removed.extend(f"{sub_name}/{n}" for n in _gc_dir_prefixes(tmp_root / sub_name, cutoff_ts, skip_names=skip, max_items=max_items - len(removed), deadline=deadline))
    return removed

def _gc_extended_temp_dirs(tmp_root: Path, active_h12: str, cutoff_ts: float, protected: Set[str], max_items: int, deadline: Optional[float] = None) -> Tuple[List[str], List[str], List[str], List[str]]:
    if is_reparse_entry(tmp_root) or not tmp_root.is_dir():
        return [], [], [], []
    boot_keep = (f"session_bootstrap_state_{active_h12}", f".bootstrap_fast_cache_{active_h12}", _PERIODIC_TEMP_GC_STAMP)
    return (
        _gc_stale_temp_wal_buckets(tmp_root, cutoff_ts, protected, max_items, deadline=deadline),
        _gc_stale_flat_files(tmp_root / "nk_hooks", cutoff_ts, _HOOKS_GC_KEEP_PREFIXES, max_items, deadline=deadline),
        _gc_stale_flat_files(tmp_root / "nk_bootstrap", cutoff_ts, boot_keep, max_items, deadline=deadline),
        _gc_extra_orphan_temp_dirs(tmp_root, cutoff_ts, protected, max_items, deadline=deadline),
    )

def maybe_run_periodic_temp_gc(
    workspace_root: Path, stamp_dir: Path, *, interval_sec: float = _PERIODIC_TEMP_GC_INTERVAL_SEC,
    max_age_hours: float = 24.0, max_items: int = 128, time_budget_sec: float = 0.25,
) -> Optional[Dict[str, Any]]:
    """Esegue la bonifica GC di %TEMP% al piu una volta per intervallo (default 6h)."""
    stamp = Path(stamp_dir) / _PERIODIC_TEMP_GC_STAMP
    try:
        if stamp.is_file() and (time.time() - float(stamp.stat().st_mtime)) < interval_sec:
            return None
        ok, _err = atomic_write_json(stamp, {"ts": time.time()}, ensure_parent=True, fsync_data=False)
        if not ok:
            return None
    except OSError:
        return None
    return gc_stale_temp_artifacts(workspace_root, max_age_hours=max_age_hours, max_items_per_category=max_items, time_budget_sec=time_budget_sec)


def gc_stale_temp_artifacts(
    workspace_root: Path, *, max_age_hours: float = 24.0, diag_keep_recent: int = 40,
    max_items_per_category: int = 512, time_budget_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """Ripulisce artefatti temporanei stantii in TEMP e .staging/lanes/ in modo reparse-safe."""
    ws_res = Path(workspace_root).resolve()
    cutoff_ts = time.time() - max(0.0, float(max_age_hours)) * 3600.0
    cap = max(1, int(max_items_per_category))
    deadline = _compute_deadline(time_budget_sec)
    active_h12 = repo_path_hash12(ws_res)
    protected: Set[str] = {active_h12.lower()}
    try:
        for lease in list_active_leases(prune_dead=True):
            if isinstance(lease, dict) and lease.get("repo_root"):
                protected.add(repo_path_hash12(str(lease["repo_root"])).lower())
    except OSError:
        pass
    tmp_root = Path(tempfile.gettempdir())
    if is_reparse_entry(tmp_root) or not tmp_root.is_dir():
        diag_rm, base_rm, jrn_rm, sb_rm = [], [], [], []
    else:
        diag_rm = _gc_diagnostics(tmp_root, active_h12, cutoff_ts, diag_keep_recent, deadline=deadline)
        base_rm = _gc_dir_prefixes(tmp_root / "nk_nvme_base_cache", cutoff_ts, skip_names=protected, max_items=cap, deadline=deadline)
        jrn_rm = _gc_dir_prefixes(tmp_root, cutoff_ts, prefix="nk_2pc_journal_", remove_empty=True, max_items=cap, deadline=deadline)
        sb_rm = _gc_dir_prefixes(tmp_root, cutoff_ts, prefix="nk_sandbox_", max_items=cap, deadline=deadline)
    wal_rm, hk_rm, boot_rm, extra_rm = _gc_extended_temp_dirs(tmp_root, active_h12, cutoff_ts, protected, cap, deadline=deadline)
    try:
        act_lanes = {k.lower() for k in list_active_lanes(ws_res, redact_owner=True).keys()}
    except OSError:
        act_lanes = set()
    lanes_rm = _gc_dir_prefixes(ws_res / ".staging" / "lanes", cutoff_ts + 10**9, skip_names=act_lanes, remove_empty=True)
    tot = sum(len(x) for x in (diag_rm, base_rm, jrn_rm, sb_rm, lanes_rm, wal_rm, hk_rm, boot_rm, extra_rm))
    return {
        "diagnostics_removed": diag_rm, "base_cache_removed": base_rm, "journals_removed": jrn_rm,
        "sandboxes_removed": sb_rm, "lanes_removed": lanes_rm, "wal_buckets_removed": wal_rm,
        "hooks_files_removed": hk_rm, "bootstrap_files_removed": boot_rm, "orphan_temp_removed": extra_rm, "total_removed": tot,
    }


def _clean_orphan_temp_dirs(workspace_root: Path, auto_fix: bool) -> Tuple[bool, List[str]]:
    cleaned: List[str] = []
    passed = True
    for name in (".commit_ready", ".sandbox_tmp", ".temp_sandbox"):
        d = workspace_root / name
        if not d.exists():
            continue
        if auto_fix:
            safe_remove_dir(d)
            cleaned.append(name)
        else:
            passed = False
            cleaned.append(f"Orphan found: {name}")
    return passed, cleaned


def _clean_orphan_stashes(stashes_dir: Path, auto_fix: bool) -> Tuple[bool, List[str]]:
    if not stashes_dir.is_dir():
        return True, []
    cleaned: List[str] = []
    passed = True
    for pf in sorted(stashes_dir.glob("*.patch")):
        if auto_fix and safe_remove_file(pf):
            cleaned.append(f"handoff/stashes/{pf.name}")
        elif not auto_fix:
            passed = False
            cleaned.append(f"Orphan patch found: handoff/stashes/{pf.name}")
    if auto_fix and stashes_dir.exists() and not any(stashes_dir.iterdir()) and safe_remove_dir(stashes_dir):
        cleaned.append("handoff/stashes")
    return passed, cleaned


def check_staging_and_temp(checker: Any, auto_fix: bool) -> Dict[str, Any]:
    """Pulisce cartelle temporanee orfane, .patch in stashes e garantisce manifests/."""
    p_dirs, c_dirs = _clean_orphan_temp_dirs(checker.workspace_root, auto_fix)
    p_stashes, c_stashes = _clean_orphan_stashes(checker.stashes_dir, auto_fix)
    passed = p_dirs and p_stashes
    cleaned = c_dirs + c_stashes
    if auto_fix and checker.tracking_dir.exists() and not checker.manifests_dir.exists():
        checker.manifests_dir.mkdir(parents=True, exist_ok=True)
        cleaned.append("nk_tracking/manifests")
    staging_dir = checker.workspace_root / ".staging"
    if auto_fix and not staging_dir.exists():
        staging_dir.mkdir(exist_ok=True)
        (staging_dir / ".gitkeep").touch(exist_ok=True)
    return {
        "passed": passed, "cleaned_directories": cleaned,
        "parallel_gc": gc_stale_nk_parallel_dirs(max_age_hours=24.0) if auto_fix else None,
        "temp_gc": gc_stale_temp_artifacts(checker.workspace_root, time_budget_sec=2.0) if auto_fix else None,
        "manifests_exists": checker.manifests_dir.exists(),
        "details": "Staging and stashes hygiene verified." if passed else f"Orphan items: {cleaned}",
    }


def _scan_shallow_report_dir(target_dir: Path, out: List[Path], subdirs: Optional[List[Path]] = None) -> None:
    try:
        with os.scandir(target_dir) as it:
            for e in it:
                if e.is_file(follow_symlinks=False) and e.name.endswith((".md", ".json")) and not e.name.startswith("."):
                    out.append(Path(e.path))
                elif subdirs is not None and e.is_dir(follow_symlinks=False):
                    subdirs.append(Path(e.path))
    except OSError:
        return


def _collect_report_files_shallow(reports_dir: Path) -> List[Path]:
    out: List[Path] = []
    if not reports_dir.is_dir():
        return out
    subdirs: List[Path] = []
    _scan_shallow_report_dir(reports_dir, out, subdirs=subdirs)
    for sd in subdirs:
        _scan_shallow_report_dir(sd, out)
    return out


def _classify_report_prefix(stem: str) -> str:
    if re.match(r"^IB-\d{8}-[0-9a-zA-Z_-]+$", stem, flags=re.IGNORECASE):
        return "IB_Brief"
    cp = next((c for c in ("TAS_Report", "DAST_Report", "RCA_Report") if stem.startswith(c)), None)
    if cp is not None:
        return cp
    return _UUID_TAIL_RE.sub("", re.sub(r"_\d{8}[_\d]*$", "", stem))


def _prune_bak_in_dir(tdir: Path, ws_root: Path) -> List[str]:
    pruned: List[str] = []
    try:
        with os.scandir(tdir) as it:
            for e in it:
                if e.is_file(follow_symlinks=False) and ".bak" in e.name and safe_remove_file(Path(e.path)):
                    pruned.append(str(Path(e.path).relative_to(ws_root)))
    except OSError:
        pass
    return pruned


def _prune_bak_files(checker: Any) -> List[str]:
    if not checker.tracking_dir.is_dir():
        return []
    pruned: List[str] = []
    dirs = (checker.tracking_dir, checker.tracking_dir / "anchor", checker.tracking_dir / "handoff", checker.tracking_dir / "manifests", checker.reports_dir)
    for tdir in dirs:
        if tdir.is_dir():
            pruned.extend(_prune_bak_in_dir(tdir, checker.workspace_root))
    return pruned


def _check_report_retention(checker: Any, auto_fix: bool, max_per_target: int = 3) -> Dict[str, Any]:
    if not checker.reports_dir.exists():
        return {"passed": True, "reports_pruned": 0, "pruned_count": 0, "pruned_files": []}
    pruned: List[str] = []
    groups: Dict[str, List[Path]] = {}
    passed = True
    for p in _collect_report_files_shallow(checker.reports_dir):
        if p.name.startswith(_TEMP_PREFIX_REPORTS):
            if auto_fix and safe_remove_file(p):
                pruned.append(str(p.relative_to(checker.workspace_root)))
            elif not auto_fix:
                passed = False
            continue
        groups.setdefault(_classify_report_prefix(p.stem), []).append(p)
    for plist in groups.values():
        if len(plist) <= max_per_target:
            continue
        plist.sort(key=lambda x: (x.stat().st_mtime, x.name), reverse=True)
        for old_f in plist[max_per_target:]:
            if auto_fix and safe_remove_file(old_f):
                pruned.append(str(old_f.relative_to(checker.workspace_root)))
    if auto_fix:
        pruned.extend(_prune_bak_files(checker))
    return {"passed": passed, "max_per_target": max_per_target, "pruned_count": len(pruned), "pruned_files": pruned}


class PreflightHealthChecker:
    """Verificatore diagnostico e sanitizzatore preflight per l'Hub."""

    def __init__(self, workspace_root: Optional[Path] = None, *, lane_id: Optional[str] = None, stage_dir: Optional[Path] = None) -> None:
        if workspace_root is None:
            s_dir = Path(__file__).resolve().parent.parent.parent
            if s_dir.parent.name == ".staging":
                self.workspace_root = s_dir.parent.parent
            elif s_dir.parent.parent.name == "lanes" and s_dir.parent.parent.parent.name == ".staging":
                self.workspace_root = s_dir.parent.parent.parent.parent
            else:
                self.workspace_root = s_dir.parent
        else:
            self.workspace_root = Path(workspace_root).resolve()
        self.stage_dir, self.lane_id = resolve_staging_dir(self.workspace_root, lane_id=lane_id, staging_dir=stage_dir)
        self.tracking_dir = self.workspace_root / "nk_tracking"
        self.anchor_file = self.tracking_dir / "anchor" / "session_anchor.jsonl"
        self.baseline_file = self.tracking_dir / "quality_baseline.json"
        self.reports_dir = self.tracking_dir / "reports_and_briefs"
        self.manifests_dir = self.tracking_dir / "manifests"
        self.stashes_dir = self.tracking_dir / "handoff" / "stashes"
        self.skills_dir = self.workspace_root / ".agents" / "skills"
        self._cached_walk: Optional[Tuple[List[Path], List[Path], List[Path]]] = None
        self._last_tombstone_error: Optional[str] = None
        self._tombstone_errors: List[str] = []

    def _canonical_wal_directories(self) -> Tuple[Path, ...]:
        return canonical_wal_directories(self.workspace_root)

    @staticmethod
    def _is_wal_filename(fname: str) -> bool:
        return is_wal_filename(fname)

    @staticmethod
    def _is_committed_wal(wal_file: Path) -> bool:
        return is_committed_wal(wal_file)

    def _scan_workspace_once(self) -> Tuple[List[Path], List[Path], List[Path]]:
        return scan_workspace_once(self)

    def _get_expected_skills_count(self) -> int:
        return get_expected_skills_count(self.workspace_root, stage_dir=self.stage_dir)

    def _collect_agents_overlay(self) -> Dict[str, Path]:
        return collect_agents_overlay(self)

    def _resolve_overlay_file(self, rel_path: str) -> Optional[Path]:
        return resolve_overlay_file(self.workspace_root, rel_path, stage_dir=self.stage_dir)

    def run_full_check(self, auto_fix: bool = True) -> Dict[str, Any]:
        """Esegue la verifica preflight completa applicando auto_fix se True."""
        t0 = time.time()
        self._cached_walk = None
        if auto_fix:
            try:
                if self.tracking_dir.exists():
                    self.manifests_dir.mkdir(parents=True, exist_ok=True)
                (self.workspace_root / ".staging").mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        checks = {
            "ssot_anchor": check_ssot_anchor(self, auto_fix),
            "staging_hygiene": check_staging_and_temp(self, auto_fix),
            "wal_hygiene": check_and_purge_stale_wals(self, auto_fix, ttl_seconds=60.0),
            "report_retention": _check_report_retention(self, auto_fix),
            "baseline_alignment": check_baseline_alignment(self),
            "ssot_governance": check_ssot_governance(self),
        }
        fallbacks = {
            "wal_hygiene": "Stale WAL files detected in check-only mode.",
            "report_retention": "Temporary prompt files detected in reports_and_briefs/.",
            "ssot_governance": "SSOT governance parity discrepancy.",
        }
        issues: List[str] = []
        for name, chk in checks.items():
            if chk["passed"]:
                continue
            d = chk.get("details")
            if isinstance(d, list):
                issues.extend(d)
            else:
                issues.append(str(d or fallbacks.get(name, f"{name} failed")))
        self._cached_walk = None
        return {
            "status": "FAIL" if issues else "HEALTHY_GREEN", "version": DEFAULT_VERSION,
            "auto_fix": auto_fix, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "workspace_root": str(self.workspace_root), "checks": checks,
            "actions_taken": [], "issues_detected": issues, "elapsed_ms": round((time.time() - t0) * 1000, 2),
        }


def run_preflight_cli(
    action: str = "check", *, root: Optional[Path] = None, check_only: bool = False, plans_json: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Esegue --preflight {check,conflicts,waves} restituendo (exit_code, payload)."""
    if action in ("conflicts", "waves"):
        eff_root = Path(root).resolve() if root is not None else PreflightHealthChecker().workspace_root
        try:
            res = run_preflight_conflicts_or_waves(action, eff_root, plans_json)
        except (ValueError, OSError) as exc:
            return 2, {"status": "FAIL", "mode": action, "error": str(exc)}
        return (0 if res.get("status") in ("PASS", "HEALTHY_GREEN") else 1), res
    if action != "check":
        return 2, {"status": "FAIL", "error": f"Unsupported preflight action: {action}"}
    res = PreflightHealthChecker(workspace_root=root).run_full_check(auto_fix=not check_only)
    return (0 if res["status"] in ("PASS", "HEALTHY_GREEN") else 1), res


def probe_environment() -> Dict[str, Any]:
    """Esegue la scansione completa dell'ambiente runtime e dei moduli installati."""
    reconfigure_streams()
    sys_low = platform.system().lower()
    std_map = {m: check_module_availability(m) for m in STANDARD_MODULES_TO_PROBE}
    tp_map = {m: check_module_availability(m) for m in THIRD_PARTY_MODULES_TO_PROBE}
    core_map = {m: tp_map.get(m, check_module_availability(m)) for m in CORE_HUB_MODULES}
    opt_map = {m: tp_map.get(m, check_module_availability(m)) for m in OPTIONAL_APP_MODULES}
    all_std_ok = all(info["available"] for info in std_map.values())
    all_core_ok = all(info["available"] for info in core_map.values())
    total_probed = len(std_map) + len(tp_map)
    total_avail = sum(1 for m in (*std_map.values(), *tp_map.values()) if m["available"])
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "python": {
            "version": sys.version, "version_major": sys.version_info.major,
            "version_minor": sys.version_info.minor, "version_micro": sys.version_info.micro,
            "releaselevel": sys.version_info.releaselevel, "serial": sys.version_info.serial,
            "implementation": platform.python_implementation(), "executable": sys.executable,
            "prefix": sys.prefix, "base_prefix": sys.base_prefix, "is_64bit": sys.maxsize > (2**32),
        },
        "os": {
            "system": platform.system(), "release": platform.release(), "version": platform.version(),
            "platform": platform.platform(), "name": os.name,
            "is_windows": sys_low == "windows", "is_linux": sys_low == "linux", "is_darwin": sys_low == "darwin",
        },
        "encoding": {
            "default_encoding": sys.getdefaultencoding(), "filesystem_encoding": sys.getfilesystemencoding(),
            "preferred_encoding": locale.getpreferredencoding(False),
            "stdout_encoding": getattr(sys.stdout, "encoding", None),
            "stderr_encoding": getattr(sys.stderr, "encoding", None),
            "stdin_encoding": getattr(sys.stdin, "encoding", None),
        },
        "cpu": {"count": os.cpu_count(), "machine": platform.machine(), "processor": platform.processor(), "architecture": platform.architecture()[0]},
        "standard_modules": std_map, "third_party_modules": tp_map, "core_hub_modules": core_map, "optional_app_modules": opt_map,
        "summary": {
            "total_probed": total_probed, "available_count": total_avail, "missing_count": total_probed - total_avail,
            "all_standard_available": all_std_ok, "all_core_hub_available": all_core_ok,
            "status": "PASS" if (all_std_ok and all_core_ok) else "DEGRADED",
        },
    }


def _export_probe_report(export_arg: str, report: Dict[str, Any], quiet: bool) -> None:
    export_path = Path(export_arg)
    ok, err_msg = atomic_write_json(export_path, report, indent=2, ensure_ascii=True)
    if not ok:
        raise OSError(f"Esportazione fallita su {export_path}: {err_msg}")
    if not quiet:
        print(f"[EXPORT] Report successfully written to: {export_path}")


def run_probe_env_cli(
    *, check_module: Optional[str] = None, export_path: Optional[str] = None, as_json: bool = False, strict: bool = False,
) -> int:
    """Esegue la sub-modalita --probe-env restituendo il codice di uscita."""
    reconfigure_streams()
    if check_module:
        mod_info = check_module_availability(check_module)
        if as_json:
            print(json.dumps(mod_info, indent=2))
        else:
            status = "AVAILABLE" if mod_info["available"] else "NOT AVAILABLE"
            ver_str = f" (v{mod_info['version']})" if mod_info["version"] else ""
            loc_str = f" from {mod_info['location']}" if mod_info["location"] else ""
            print(f"Module '{mod_info['module']}': {status}{ver_str}{loc_str}")
        return 0 if mod_info["available"] else 1
    report = probe_environment()
    if export_path:
        _export_probe_report(export_path, report, as_json)
    if as_json:
        print(json.dumps(report, indent=2))
    elif not export_path:
        print(format_human_readable(report))
    return 1 if (strict and report["summary"]["status"] != "PASS") else 0
