# -*- coding: utf-8 -*-
# [ROLE]: Unified preflight health diagnostics, WAL hygiene, temp GC integration, and CLI.
"""Diagnostica preflight unificata, WAL hygiene, temp GC e CLI per NK Session Bootstrap."""

from __future__ import annotations

import json
import locale
import os
import platform
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.lane_leases import gc_stale_nk_parallel_dirs
from _internal.nk_common.paths import reconfigure_streams, resolve_staging_dir
from _internal.nk_session_bootstrap.preflight_ssot import (
    CORE_HUB_MODULES,
    DEFAULT_VERSION,
    OPTIONAL_APP_MODULES,
    STANDARD_MODULES_TO_PROBE,
    THIRD_PARTY_MODULES_TO_PROBE,
    check_baseline_alignment,
    check_module_availability,
    check_ssot_governance,
    collect_agents_overlay,
    format_human_readable,
    get_expected_skills_count,
    resolve_overlay_file,
)
from _internal.nk_session_bootstrap.temp_gc import (
    _HOOKS_GC_KEEP_PREFIXES,  # noqa: F401
    _ORPHAN_TEMP_DIR_PREFIXES,  # noqa: F401
    _PERIODIC_TEMP_GC_INTERVAL_SEC,  # noqa: F401
    _PERIODIC_TEMP_GC_STAMP,  # noqa: F401
    _TEMP_PREFIX_REPORTS,
    _UUID_TAIL_RE,
    _budget_exhausted,  # noqa: F401
    _clean_empty_sentinel_children,  # noqa: F401
    _compute_deadline,  # noqa: F401
    _gc_dir_prefixes,  # noqa: F401
    _gc_diagnostics,  # noqa: F401
    _gc_extended_temp_dirs,  # noqa: F401
    _gc_extra_orphan_temp_dirs,  # noqa: F401
    _gc_single_prefix_dir,  # noqa: F401
    _gc_stale_flat_files,  # noqa: F401
    _gc_stale_temp_wal_buckets,  # noqa: F401
    _is_orphan_wal_file_safe_to_gc,  # noqa: F401
    _should_skip_prefix_entry,  # noqa: F401
    _try_gc_single_wal_bucket,  # noqa: F401
    _unlink_stale_diags,  # noqa: F401
    gc_stale_temp_artifacts,
    maybe_run_periodic_temp_gc,  # noqa: F401
)
from _internal.nk_session_bootstrap.wal_hygiene import (
    canonical_wal_directories,
    check_and_purge_stale_wals,
    check_ssot_anchor,
    is_committed_wal,
    is_wal_filename,
    safe_remove_dir,
    safe_remove_file,
    scan_workspace_once,
)


def run_preflight_conflicts_or_waves(
    mode: str, root: Path, plans_json: Optional[str] = None
) -> Dict[str, Any]:
    """LeanCore v5.1: dag_wave_scheduler ritirato; restituisce stub pulito compatibile."""
    _ = mode, root, plans_json
    return {"passed": True, "status": "PASS", "conflicts": [], "waves": []}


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
    if (
        auto_fix
        and stashes_dir.exists()
        and not any(stashes_dir.iterdir())
        and safe_remove_dir(stashes_dir)
    ):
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
        "passed": passed,
        "cleaned_directories": cleaned,
        "parallel_gc": gc_stale_nk_parallel_dirs(max_age_hours=24.0) if auto_fix else None,
        "temp_gc": gc_stale_temp_artifacts(checker.workspace_root, time_budget_sec=2.0)
        if auto_fix
        else None,
        "manifests_exists": checker.manifests_dir.exists(),
        "details": "Staging and stashes hygiene verified."
        if passed
        else f"Orphan items: {cleaned}",
    }


def _scan_shallow_report_dir(
    target_dir: Path, out: List[Path], subdirs: Optional[List[Path]] = None
) -> None:
    try:
        with os.scandir(target_dir) as it:
            for e in it:
                if (
                    e.is_file(follow_symlinks=False)
                    and e.name.endswith((".md", ".json"))
                    and not e.name.startswith(".")
                ):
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
                if (
                    e.is_file(follow_symlinks=False)
                    and ".bak" in e.name
                    and safe_remove_file(Path(e.path))
                ):
                    pruned.append(str(Path(e.path).relative_to(ws_root)))
    except OSError:
        pass
    return pruned


def _prune_bak_files(checker: Any) -> List[str]:
    if not checker.tracking_dir.is_dir():
        return []
    pruned: List[str] = []
    dirs = (
        checker.tracking_dir,
        checker.tracking_dir / "anchor",
        checker.tracking_dir / "handoff",
        checker.tracking_dir / "manifests",
        checker.reports_dir,
    )
    for tdir in dirs:
        if tdir.is_dir():
            pruned.extend(_prune_bak_in_dir(tdir, checker.workspace_root))
    return pruned


def _check_report_retention(
    checker: Any, auto_fix: bool, max_per_target: int = 3
) -> Dict[str, Any]:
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
    return {
        "passed": passed,
        "max_per_target": max_per_target,
        "pruned_count": len(pruned),
        "pruned_files": pruned,
    }


class PreflightHealthChecker:
    """Verificatore diagnostico e sanitizzatore preflight per l'Hub."""

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        *,
        lane_id: Optional[str] = None,
        stage_dir: Optional[Path] = None,
    ) -> None:
        if workspace_root is None:
            s_dir = Path(__file__).resolve().parent.parent.parent
            if s_dir.parent.name == ".staging":
                self.workspace_root = s_dir.parent.parent
            elif (
                s_dir.parent.parent.name == "lanes"
                and s_dir.parent.parent.parent.name == ".staging"
            ):
                self.workspace_root = s_dir.parent.parent.parent.parent
            else:
                self.workspace_root = s_dir.parent
        else:
            self.workspace_root = Path(workspace_root).resolve()
        self.stage_dir, self.lane_id = resolve_staging_dir(
            self.workspace_root, lane_id=lane_id, staging_dir=stage_dir
        )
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
            "status": "FAIL" if issues else "HEALTHY_GREEN",
            "version": DEFAULT_VERSION,
            "auto_fix": auto_fix,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "workspace_root": str(self.workspace_root),
            "checks": checks,
            "actions_taken": [],
            "issues_detected": issues,
            "elapsed_ms": round((time.time() - t0) * 1000, 2),
        }


def _run_gc_drain_cli(
    eff_root: Path,
    max_age_hours: float,
    gc_max_items: int,
    gc_budget_sec: float,
    temp_root: Optional[Path],
    lanes_fn: Any,
    dry_run: bool,
) -> Tuple[int, Dict[str, Any]]:
    try:
        res = gc_stale_temp_artifacts(
            eff_root,
            max_age_hours=float(max_age_hours),
            max_items_per_category=int(gc_max_items),
            time_budget_sec=float(gc_budget_sec),
            temp_root=temp_root,
            lanes_fn=lanes_fn,
            dry_run=dry_run,
        )
    except (ValueError, OSError) as exc:
        return 2, {"status": "FAIL", "mode": "gc-drain", "dry_run": dry_run, "error": str(exc)}
    res["dry_run"] = dry_run
    return (0 if (res.get("status") == "DRAINED" or dry_run) else 1), res


def run_preflight_cli(
    action: str = "check",
    *,
    root: Optional[Path] = None,
    check_only: bool = False,
    plans_json: Optional[str] = None,
    max_age_hours: float = 24.0,
    gc_budget_sec: float = 10.0,
    gc_max_items: int = 2048,
    temp_root: Optional[Path] = None,
    lanes_fn: Any = None,
) -> Tuple[int, Dict[str, Any]]:
    """Esegue --preflight {check,conflicts,waves,gc-drain} restituendo (exit_code, payload)."""
    eff_root = Path(root).resolve() if root is not None else PreflightHealthChecker().workspace_root
    if action == "gc-drain":
        return _run_gc_drain_cli(
            eff_root,
            max_age_hours,
            gc_max_items,
            gc_budget_sec,
            temp_root,
            lanes_fn,
            bool(check_only),
        )
    if action in ("conflicts", "waves"):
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
    os_sys, os_rel, os_ver, cpu_mach = (
        platform.system(),
        platform.release(),
        platform.version(),
        platform.machine(),
    )
    sys_low, is_64 = os_sys.lower(), sys.maxsize > (2**32)
    arch_bits = ("32bit", "64bit")[is_64]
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
            "version": sys.version,
            "version_major": sys.version_info.major,
            "version_minor": sys.version_info.minor,
            "version_micro": sys.version_info.micro,
            "releaselevel": sys.version_info.releaselevel,
            "serial": sys.version_info.serial,
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
            "prefix": sys.prefix,
            "base_prefix": sys.base_prefix,
            "is_64bit": is_64,
        },
        "os": {
            "system": os_sys,
            "release": os_rel,
            "version": os_ver,
            "platform": f"{os_sys}-{os_rel}-{cpu_mach}",
            "name": os.name,
            "is_windows": sys_low == "windows",
            "is_linux": sys_low == "linux",
            "is_darwin": sys_low == "darwin",
        },
        "encoding": {
            "default_encoding": sys.getdefaultencoding(),
            "filesystem_encoding": sys.getfilesystemencoding(),
            "preferred_encoding": locale.getpreferredencoding(False),
            "stdout_encoding": getattr(sys.stdout, "encoding", None),
            "stderr_encoding": getattr(sys.stderr, "encoding", None),
            "stdin_encoding": getattr(sys.stdin, "encoding", None),
        },
        "cpu": {
            "count": os.cpu_count(),
            "machine": cpu_mach,
            "processor": cpu_mach,
            "architecture": arch_bits,
        },
        "standard_modules": std_map,
        "third_party_modules": tp_map,
        "core_hub_modules": core_map,
        "optional_app_modules": opt_map,
        "summary": {
            "total_probed": total_probed,
            "available_count": total_avail,
            "missing_count": total_probed - total_avail,
            "all_standard_available": all_std_ok,
            "all_core_hub_available": all_core_ok,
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
    *,
    check_module: Optional[str] = None,
    export_path: Optional[str] = None,
    as_json: bool = False,
    strict: bool = False,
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


__all__ = [
    "PreflightHealthChecker",
    "check_staging_and_temp",
    "maybe_run_periodic_temp_gc",
    "probe_environment",
    "run_preflight_cli",
    "run_preflight_conflicts_or_waves",
    "run_probe_env_cli",
]
