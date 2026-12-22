# -*- coding: utf-8 -*-
"""Runner isolato NVMe per pytest detached, WorkerBudgetSlot e diff branch coverage."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from _internal.nk_common import parse_deleted_files_manifest  # noqa: F401
from _internal.nk_common.command_ledger import GLOBAL_WORKER_CAP, WorkerBudgetSlot, compute_fair_worker_budget  # noqa: F401
from _internal.nk_common.io import atomic_write_json, is_reparse_entry as _is_reparse_entry
from _internal.nk_common.nvme_base_cache import (  # noqa: F401
    _apply_staging_overlay_to_mirror, _build_mirror_ignore, _is_mirror_ignored_name,
    _is_mirror_root_file, _is_safe_local_dir, _is_sibling_projects_parent,
    _iter_mirror_subdir_names, _load_deleted_set, _MIRROR_DIRS, _MIRROR_EXCLUDED_SUFFIXES,
    _mirror_project_base, _resolve_mirror_targets, _ROOT_ALLOWED_SUFFIXES, _ROOT_FILES,
    _sync_staging_tests_for_pytest, clone_nvme_base_to_mirror, safe_rmtree, sync_nvme_base_cache,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex, is_cloud_mount_path, is_temp_workspace, repo_path_hash12, resolve_local_appdata_dir,
)
from _internal.nk_common.paths import (  # noqa: F401
    is_lane_container_entry, is_nk_proget_locale_path, normalize_rel_path, resolve_staging_dir, strip_rel_dot_prefix,
)
from _internal.nk_common.pytest_parallel import (
    resolve_coverage_source, run_parallel_pytest_shards, should_use_parallel_shards,
)
from _internal.nk_common.tas_ssot_io import parse_pytest_summary

__all__ = [
    "GLOBAL_WORKER_CAP", "WIN32_CREATE_NEW_PROCESS_GROUP", "WIN32_CREATE_NO_WINDOW", "WIN32_DETACHED_FLAGS",
    "WorkerBudgetSlot", "_MIRROR_DIRS", "_ROOT_FILES", "_ROOT_ALLOWED_SUFFIXES", "_MIRROR_EXCLUDED_SUFFIXES",
    "_is_safe_local_dir", "_is_mirror_ignored_name", "_build_mirror_ignore", "_apply_staging_overlay_to_mirror",
    "_sync_staging_tests_for_pytest", "_iter_mirror_subdir_names", "_is_sibling_projects_parent",
    "_is_mirror_root_file", "_mirror_project_base", "_load_deleted_set", "_resolve_mirror_targets",
    "compute_diff_branch_coverage", "compute_fair_worker_budget", "win32_detached_flags",
    "is_temp_workspace", "safe_rmtree", "mirror_workspace_to_nvme", "run_detached_pytest",
]

WIN32_CREATE_NEW_PROCESS_GROUP: int = 0x00000200
WIN32_CREATE_NO_WINDOW: int = 0x08000000
WIN32_DETACHED_FLAGS: int = (WIN32_CREATE_NEW_PROCESS_GROUP | WIN32_CREATE_NO_WINDOW) if sys.platform == "win32" else 0
_KNOWN_COV_PREFIXES: Tuple[str, ...] = ("scripts/", "src_app/", "backend/src/", "backend/", "src/", "app/")


def _safe_cleanup_mirror_root(mirror_root: Path) -> bool:
    """Esegue safe_rmtree solo se mirror_root non e un symlink o reparse point."""
    if _is_reparse_entry(mirror_root) or mirror_root.is_symlink():
        return False
    return safe_rmtree(mirror_root)


def _validate_cov_json_out_path(dst_cov: Path) -> None:
    """Valida che cov_json_out non contenga reparse point e sia un .json confinato in TEMP."""
    for anc in (dst_cov, *dst_cov.parents):
        if anc.is_symlink() or _is_reparse_entry(anc):
            raise ValueError(f"Reparse point vietato su cov_json_out: {anc}")
    if not is_temp_workspace(dst_cov.parent) or dst_cov.suffix.lower() != ".json":
        raise ValueError(f"cov_json_out deve essere un file .json confinato in TEMP: {dst_cov}")


def _atomic_export_cov_json(src_cov: Path, dst_cov: Path) -> bool:
    """Esporta atomicamente cov.json con fsync e os.replace rifiutando reparse/symlink e path fuori TEMP."""
    _validate_cov_json_out_path(dst_cov)
    if not src_cov.is_file() or _is_reparse_entry(src_cov):
        return False
    dst_cov.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cov_out_", suffix=".tmp", dir=str(dst_cov.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(src_cov.read_bytes())
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, dst_cov)
        return True
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _norm_cov_rel(raw_key: str, cov_source: Optional[str] = None) -> str:
    norm = str(raw_key or "").replace("\\", "/").strip()
    clean_src = str(cov_source or "").replace("\\", "/").strip("/")
    prefixes = (f"{clean_src}/", *_KNOWN_COV_PREFIXES) if clean_src else _KNOWN_COV_PREFIXES
    for pfx in prefixes:
        if norm.startswith(pfx):
            return norm
        pos = norm.rfind(f"/{pfx}")
        if pos >= 0:
            return norm[pos + 1:]
    return strip_rel_dot_prefix(norm)


def _sum_branch_counts(norm_map: Dict[str, Dict[str, Any]], targets: set[str]) -> tuple[int, int]:
    num_b = cov_b = 0
    for rel in targets:
        if (entry := norm_map.get(rel)) and isinstance(summary := entry.get("summary"), dict):
            num_b += int(summary.get("num_branches", 0) or 0)
            cov_b += int(summary.get("covered_branches", 0) or 0)
    return num_b, cov_b


def _lookup_fallback_counts(norm_map: Dict[str, Dict[str, Any]], fallback_grid_files: Optional[Iterable[str]], cov_source: Optional[str] = None) -> Optional[tuple[int, int]]:
    if not fallback_grid_files:
        return None
    matched = _sum_branch_counts(norm_map, {_norm_cov_rel(f, cov_source=cov_source) for f in fallback_grid_files if str(f).endswith(".py")})
    return matched if matched[0] > 0 else None


def _resolve_scoped_branch_counts(
    norm_map: Dict[str, Dict[str, Any]], totals: Any, changed_files: Sequence[str], fallback_grid_files: Optional[Iterable[str]],
    cov_source: Optional[str] = None,
) -> tuple[tuple[int, int], str]:
    targets = {_norm_cov_rel(f, cov_source=cov_source) for f in changed_files if str(f).endswith(".py")}
    if (matched_sum := _sum_branch_counts(norm_map, targets))[0] > 0:
        return matched_sum, "diff"
    if (fb_sum := _lookup_fallback_counts(norm_map, fallback_grid_files, cov_source=cov_source)) is not None:
        return fb_sum, "grid"
    if not targets and isinstance(totals, dict):
        return (int(totals.get("num_branches", 0) or 0), int(totals.get("covered_branches", 0) or 0)), "totals"
    return (0, 0), "diff"


def compute_diff_branch_coverage(
    cov_json_path: Path, changed_files: Sequence[str], fallback_grid_files: Optional[Iterable[str]] = None,
    *, cov_source: Optional[str] = None,
) -> Dict[str, Any]:
    """Calcola la branch coverage ristretta a changed_files (fallback griglia se 0 rami diff)."""
    if not cov_json_path.is_file():
        return {"found": False, "diff_branch_coverage_pct": None, "num_branches": 0, "covered_branches": 0, "scope": "missing"}
    try:
        data = json.loads(cov_json_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {"found": False, "diff_branch_coverage_pct": None, "num_branches": 0, "covered_branches": 0, "scope": "invalid"}
    files_map = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files_map, dict):
        return {"found": False, "diff_branch_coverage_pct": None, "num_branches": 0, "covered_branches": 0, "scope": "empty"}
    norm_map = {_norm_cov_rel(k, cov_source=cov_source): v for k, v in files_map.items() if isinstance(v, dict)}
    (num_b, cov_b), scope = _resolve_scoped_branch_counts(norm_map, data.get("totals"), changed_files, fallback_grid_files, cov_source=cov_source)
    pct = round((cov_b / num_b) * 100.0, 2) if num_b > 0 else None
    return {"found": True, "diff_branch_coverage_pct": pct, "num_branches": num_b, "covered_branches": cov_b, "scope": scope}


def win32_detached_flags(extra_flags: int = 0) -> int:
    """Restituisce i flag Win32 detached combinati con eventuali flag extra."""
    return (WIN32_DETACHED_FLAGS | int(extra_flags)) if sys.platform == "win32" else 0


def _kill_detached_tree(pid: int) -> None:
    """Termina processo figlio e discendenti su timeout senza bloccare conhost."""
    if pid <= 0:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win32_detached_flags(), timeout=2.0)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        import psutil
    except ImportError:
        return
    try:
        parent = psutil.Process(pid)
        for child in parent.children(recursive=True):
            try:
                child.kill()
            except (psutil.Error, OSError):
                pass
        parent.kill()
    except (psutil.Error, OSError):
        pass


def _parse_cov_totals(cov_json: Path) -> Optional[Dict[str, Any]]:
    try:
        tot = json.loads(cov_json.read_text(encoding="utf-8")).get("totals", {})
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(tot, dict) or not tot:
        return None
    ns, cl = float(tot.get("num_statements", 0) or 0), float(tot.get("covered_lines", 0) or 0)
    nb, cb = float(tot.get("num_branches", 0) or 0), float(tot.get("covered_branches", 0) or 0)
    sp, bp, cp = tot.get("percent_statements_covered"), tot.get("percent_branches_covered"), tot.get("percent_covered")
    stmt_pct = float(sp) if sp is not None else ((cl / ns) * 100.0 if ns else 0.0)
    br_pct = float(bp) if bp is not None else ((cb / nb) * 100.0 if nb else 0.0)
    return {"statement_coverage_pct": round(stmt_pct, 2), "true_branch_coverage_pct": round(br_pct, 2), "combined_coverage_pct": round(float(cp if cp is not None else 0.0), 2)}


def _attach_diff_branch_coverage(cov_metrics: Dict[str, Any], cov_json: Path, changed_files: Sequence[str], fallback_grid_files: Optional[Iterable[str]], cov_source: Optional[str] = None) -> None:
    diff_cov = compute_diff_branch_coverage(cov_json, changed_files, fallback_grid_files=fallback_grid_files, cov_source=cov_source)
    if diff_cov.get("found") and diff_cov.get("diff_branch_coverage_pct") is not None:
        cov_metrics["diff_branch_coverage_pct"] = float(diff_cov["diff_branch_coverage_pct"])
        cov_metrics["diff_branch_coverage_scope"] = str(diff_cov.get("scope") or "diff")


def _extract_pytest_metrics(
    log_text: str, cov_json: Optional[Path], junit_xml: Optional[Path] = None,
    changed_files: Sequence[str] = (), fallback_grid_files: Optional[Iterable[str]] = None,
    cov_source: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        summary = parse_pytest_summary(log_text, "", junit_xml_path=junit_xml)
    except (OSError, ValueError):
        summary = parse_pytest_summary(log_text, "", junit_xml_path=None)
    metrics: Dict[str, Any] = {k: int(summary.get(k, 0)) for k in ("passed", "failed", "errors", "skipped", "xfailed", "deselected")}
    if cov_json is not None and cov_json.is_file() and (cov_metrics := _parse_cov_totals(cov_json)):
        _attach_diff_branch_coverage(cov_metrics, cov_json, changed_files, fallback_grid_files, cov_source=cov_source)
        metrics["coverage"] = cov_metrics
    return metrics


def _resolve_junit_flag_path(extra_args: Sequence[str], default_junit: Path) -> Tuple[List[str], Optional[Path]]:
    for idx, arg in enumerate(extra_args):
        s_arg = str(arg)
        if s_arg.startswith("--junitxml="):
            return [], Path(s_arg.split("=", 1)[1])
        if s_arg == "--junitxml" and idx + 1 < len(extra_args):
            return [], Path(str(extra_args[idx + 1]))
    return [f"--junitxml={default_junit.as_posix()}"], default_junit


def _prepare_detached_env(mirror_dir: Path, apply_overlay: bool) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ANTIGRAVITY_")}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
    for k in ("COV_CORE_SOURCE", "COV_CORE_CONFIG", "COV_CORE_DATAFILE", "COVERAGE_PROCESS_START"):
        env.pop(k, None)
    has_conftest = (mirror_dir / "tests" / "conftest.py").is_file()
    py_parts = [str(mirror_dir)] if (has_conftest or apply_overlay or not (mirror_dir / ".staging").is_dir()) else [str(mirror_dir / ".staging"), str(mirror_dir)]
    env["PYTHONPATH"] = os.pathsep.join(py_parts)
    return env


def _build_single_pytest_cmd(
    norm_targets: List[str], basetemp: Path, junit_flags: List[str], extra_args: Sequence[str],
    coverage: bool, cov_json: Optional[Path], mirror_root: Path, mirror_dir: Path, env: Dict[str, str],
) -> List[str]:
    imp_args = [] if any(str(a).startswith("--import-mode") for a in extra_args) else ["--import-mode=importlib"]
    cmd: List[str] = [sys.executable, "-B", "-u", "-m", "pytest", *norm_targets, "-p", "no:cacheprovider", *imp_args, f"--basetemp={basetemp.as_posix()}", *junit_flags, *list(extra_args)]
    if coverage and cov_json is not None:
        env["COVERAGE_FILE"] = str(mirror_root / ".coverage")
        cov_p = ["-p", "pytest_cov"] if env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
        cmd.extend(cov_p + [f"--cov={resolve_coverage_source(mirror_dir)}", "--cov-branch", f"--cov-report=json:{cov_json.as_posix()}"])
    return cmd


def _write_scoped_diag_report(path: Optional[Path], mutex_name: str, wait_ms: int, payload: Dict[str, Any]) -> None:
    if path is None:
        return
    with FailClosedNamedMutex(mutex_name, wait_ms=wait_ms):
        ok, err = atomic_write_json(path, payload, indent=2, ensure_ascii=False, reparse_check=_is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura report diagnostico fallita su {path}: {err}")


def _assemble_detached_pytest_result(
    run_id: str, rc: int, timed_out: bool, duration_s: float, parsed: Dict[str, Any], norm_targets: List[str],
    mirror_dir: Path, mirror_cleaned: bool, log_file: Path, status_file: Path, repo_last_file: Path,
    last_file: Optional[Path], repo_hash: str, log_text: str,
) -> Dict[str, Any]:
    passed_ok = (rc == 0) and (not timed_out) and parsed["failed"] == 0 and parsed["errors"] == 0
    result: Dict[str, Any] = {
        "run_id": run_id, "status": "PASS" if passed_ok else ("TIMEOUT" if timed_out else "FAIL"),
        "success": passed_ok, "exit_code": rc, "timed_out": timed_out,
        "passed": parsed["passed"], "failed": parsed["failed"], "errors": parsed["errors"],
        "skipped": parsed["skipped"], "xfailed": parsed["xfailed"], "deselected": int(parsed.get("deselected", 0)),
        "duration_s": duration_s, "targets": norm_targets, "mirror_dir": str(mirror_dir),
        "mirror_cleaned": mirror_cleaned, "log_file": str(log_file), "status_file": str(status_file),
        "report_file": str(repo_last_file), "tail": "\n".join(log_text.splitlines()[-40:]),
    }
    if "coverage" in parsed:
        result["coverage"] = parsed["coverage"]
    ok_st, err_st = atomic_write_json(status_file, result, indent=2, ensure_ascii=False, reparse_check=_is_reparse_entry)
    if not ok_st:
        result["diag_write_warning"] = err_st or "atomic_write_json_failed"
    _write_scoped_diag_report(repo_last_file, f"Local\\NK_PytestIsoDiag_{repo_hash}", 3000, result)
    _write_scoped_diag_report(last_file, "Local\\NK_PytestIsoDiag_last", 2000, result)
    return result


def _collect_staged_py_rel_paths(ws_root: Path, staging_dir: Optional[Path], lane_id: Optional[str]) -> List[str]:
    stg_src, norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=staging_dir) if (lane_id is not None or staging_dir is not None) else ((ws_root / ".staging").resolve(), None)
    if not (stg_src.is_dir() and not _is_reparse_entry(stg_src)):
        return []
    excl_lanes = norm_lane is None and stg_src.name == ".staging"
    out: List[str] = []
    for fp in sorted(stg_src.rglob("*.py")):
        if not (fp.is_file() and "__pycache__" not in fp.parts and not _is_reparse_entry(fp)):
            continue
        rel = fp.relative_to(stg_src)
        if not (excl_lanes and is_lane_container_entry(rel.parts)):
            out.append(rel.as_posix())
    return out


def _copy_staging_to_mirror(mirror_dir: Path, ws_root: Path, staging_dir: Optional[Path], apply_overlay: bool, lane_id: Optional[str]) -> None:
    stg_src, norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=staging_dir) if (lane_id is not None or staging_dir is not None) else ((ws_root / ".staging").resolve(), None)
    excl_lanes = norm_lane is None and stg_src.name == ".staging"
    if not (stg_src.exists() and not _is_reparse_entry(stg_src) and stg_src.is_dir()):
        return
    stg_res = stg_src.resolve()
    if apply_overlay:
        _apply_staging_overlay_to_mirror(mirror_dir, stg_res, ws_root, exclude_lanes=excl_lanes)
    else:
        shutil.copytree(stg_res, mirror_dir / ".staging", ignore=_build_mirror_ignore(ws_root, exclude_lanes=excl_lanes, stg_dir=stg_res), dirs_exist_ok=True)


def _mirror_sibling_projects(mirror_root: Path, ws_root: Path, apply_overlay: bool, overlay_siblings: bool) -> None:
    if not _is_sibling_projects_parent(ws_root.parent):
        return
    for sib in ws_root.parent.iterdir():
        if sib != ws_root and not sib.name.startswith(".") and _is_safe_local_dir(sib, ws_root.parent):
            sib_dst = mirror_root / sib.name
            _mirror_project_base(sib, sib_dst)
            if apply_overlay and overlay_siblings and _is_safe_local_dir(sib_stg := sib / ".staging", sib):
                _apply_staging_overlay_to_mirror(sib_dst, sib_stg.resolve(), sib, exclude_lanes=True)


def _populate_mirror_workspace(
    mirror_root: Path, mirror_dir: Path, ws_root: Path, staging_dir: Optional[Path],
    apply_overlay: bool, mirror_siblings: bool, overlay_siblings: bool, lane_id: Optional[str],
) -> None:
    _mirror_project_base(ws_root, mirror_dir)
    _copy_staging_to_mirror(mirror_dir, ws_root, staging_dir, apply_overlay, lane_id)
    if mirror_siblings:
        _mirror_sibling_projects(mirror_root, ws_root, apply_overlay, overlay_siblings)


def mirror_workspace_to_nvme(
    workspace_root: Path, staging_dir: Optional[Path] = None, prefix: str = "nk_pytest_iso_",
    apply_overlay: bool = False, mirror_siblings: bool = False, overlay_siblings: bool = False, *, lane_id: Optional[str] = None,
) -> Path:
    """Crea una copia isolata del workspace su NVMe in TEMP restituendo mirror_dir."""
    ws_root = Path(workspace_root).resolve()
    mirror_root = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    mirror_dir = mirror_root / (ws_root.name or "NK_Hub")
    try:
        _populate_mirror_workspace(mirror_root, mirror_dir, ws_root, staging_dir, apply_overlay, mirror_siblings, overlay_siblings, lane_id)
    except Exception:
        _safe_cleanup_mirror_root(mirror_root)
        raise
    return mirror_dir


def _run_single_detached_proc(cmd: List[str], mirror_dir: Path, env: Dict[str, str], log_file: Path, timeout_sec: float) -> Tuple[int, bool, float, str]:
    timed_out, rc, t0 = False, 1, time.perf_counter()
    deadline = t0 + max(0.05, float(timeout_sec))
    with open(log_file, "w", encoding="utf-8", errors="replace") as log_fh:
        proc = subprocess.Popen(cmd, cwd=str(mirror_dir), env=env, stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT, creationflags=win32_detached_flags(), shell=False)
        while (polled := proc.poll()) is None:
            if time.perf_counter() >= deadline:
                timed_out, rc = True, -1
                _kill_detached_tree(proc.pid)
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except (OSError, subprocess.SubprocessError, ValueError):
                    rc = -1
                break
            time.sleep(0.05)
        else:
            rc = int(polled)
    return rc, timed_out, round(time.perf_counter() - t0, 3), (log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else "")


def _prepare_detached_mirror(ws_root: Path, staging_dir: Optional[Path], apply_overlay: bool, lane_id: Optional[str], skip_mirror: bool) -> Tuple[Path, Path]:
    if skip_mirror:
        if is_cloud_mount_path(ws_root) or not is_temp_workspace(ws_root):
            raise ValueError(f"[RULE-WIN32-ISOLATED-PYTEST] skip_mirror consentito solo in workspace TEMP locale: {ws_root}")
        return ws_root, Path(tempfile.mkdtemp(prefix="nk_pytest_run_")).resolve()
    mirror_dir = mirror_workspace_to_nvme(ws_root, staging_dir=staging_dir, apply_overlay=apply_overlay, lane_id=lane_id)
    if not apply_overlay and (mirror_dir / ".staging").is_dir():
        _sync_staging_tests_for_pytest(mirror_dir, ws_root)
    return mirror_dir, mirror_dir.parent


def _select_parallel_files_for_run(
    skip_mirror: bool, coverage: bool, cov_json_out: Optional[Path],
    norm_targets: List[str], extra_args: Sequence[str], mirror_dir: Path, env: Dict[str, str],
) -> List[str]:
    if skip_mirror or (coverage and cov_json_out is not None):
        return []
    return should_use_parallel_shards(norm_targets, extra_args, mirror_dir, env)


def _maybe_export_cov_json(coverage: bool, cov_json: Optional[Path], cov_json_out: Optional[Path]) -> bool:
    if not (coverage and cov_json_out is not None and cov_json is not None and cov_json.is_file()):
        return False
    return _atomic_export_cov_json(cov_json, Path(cov_json_out))


def _resolve_diag_last_file(diag_dir: Path, lane_id: Optional[str], skip_mirror: bool) -> Optional[Path]:
    return None if (lane_id or skip_mirror) else (diag_dir / "pytest_iso_last.json")


def _attach_run_extras(result: Dict[str, Any], skip_mirror: bool, cov_exported: bool, cov_json_out: Optional[Path]) -> Dict[str, Any]:
    result["skip_mirror"] = bool(skip_mirror)
    if cov_exported and cov_json_out is not None:
        result["cov_json_out"] = str(Path(cov_json_out))
    return result


def run_detached_pytest(
    workspace_root: Path, targets: Sequence[str] = ("tests",), extra_args: Sequence[str] = ("-q", "--tb=short"),
    timeout_sec: float = 180.0, coverage: bool = False, apply_overlay: bool = False, staging_dir: Optional[Path] = None,
    log_dir: Optional[Path] = None, keep_mirror: bool = False, *, lane_id: Optional[str] = None, skip_mirror: bool = False,
    cov_json_out: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue pytest in mirror NVMe su TEMP con sharding parallelo o fallback single-process."""
    eff_timeout_sec, ws_root = float(timeout_sec), Path(workspace_root).resolve()
    mirror_dir, mirror_root = _prepare_detached_mirror(ws_root, staging_dir, apply_overlay, lane_id, skip_mirror)
    run_id, repo_hash = uuid.uuid4().hex[:10], repo_path_hash12(ws_root)
    diag_dir = Path(log_dir).resolve() if log_dir is not None else (Path(tempfile.gettempdir()) / "nk_diagnostics")
    diag_dir.mkdir(parents=True, exist_ok=True)
    lane_sfx = f"_{lane_id}" if lane_id else ""
    log_file, status_file = diag_dir / f"pytest_iso_{run_id}.log", diag_dir / f"pytest_iso_{run_id}_status.json"
    repo_last_file, last_file = diag_dir / f"pytest_iso_last_{repo_hash}{lane_sfx}.json", _resolve_diag_last_file(diag_dir, lane_id, skip_mirror)
    (basetemp := mirror_root / "basetemp").mkdir(parents=True, exist_ok=True)
    norm_targets, cov_json = _resolve_mirror_targets(mirror_dir, ws_root, targets), ((mirror_root / "cov.json") if coverage else None)
    junit_flags, junit_xml_path = _resolve_junit_flag_path(extra_args, mirror_root / f"junit_{run_id}.xml")
    env = _prepare_detached_env(mirror_dir, apply_overlay)
    parallel_files = _select_parallel_files_for_run(skip_mirror, coverage, cov_json_out, norm_targets, extra_args, mirror_dir, env)
    changed_py = _collect_staged_py_rel_paths(ws_root, staging_dir, lane_id) if coverage else []
    timed_out, rc, duration_s, mirror_cleaned, cov_exported, log_text = False, 1, 0.0, False, False, ""
    parsed: Dict[str, Any] = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    try:
        if parallel_files:
            par = run_parallel_pytest_shards(
                mirror_dir=mirror_dir, mirror_root=mirror_root, test_files=parallel_files, base_env=env,
                extra_args=extra_args, timeout_sec=eff_timeout_sec, coverage=coverage, cov_json=cov_json,
                junit_xml_path=junit_xml_path, log_file=log_file, kill_tree_fn=_kill_detached_tree, detached_flags=win32_detached_flags(),
            )
            rc, timed_out, duration_s, log_text = int(par["rc"]), bool(par["timed_out"]), float(par["duration_s"]), str(par["log_text"])
        else:
            s_tmp, s_hooks = mirror_root / "single_tmp", mirror_root / "single_hooks"
            (single_basetemp := s_tmp / "basetemp").mkdir(parents=True, exist_ok=True)
            s_hooks.mkdir(parents=True, exist_ok=True)
            single_env = {**env, "TEMP": str(s_tmp), "TMP": str(s_tmp), "TMPDIR": str(s_tmp), "NK_HOOKS_TEMP_DIR": str(s_hooks)}
            cmd = _build_single_pytest_cmd(norm_targets, single_basetemp, junit_flags, extra_args, coverage, cov_json, mirror_root, mirror_dir, single_env)
            rc, timed_out, duration_s, log_text = _run_single_detached_proc(cmd, mirror_dir, single_env, log_file, eff_timeout_sec)
        parsed = _extract_pytest_metrics(log_text, cov_json, junit_xml=junit_xml_path, changed_files=changed_py, fallback_grid_files=parallel_files or norm_targets, cov_source=resolve_coverage_source(mirror_dir) if coverage else None)
        cov_exported = _maybe_export_cov_json(coverage, cov_json, cov_json_out)
    finally:
        if skip_mirror or not keep_mirror:
            mirror_cleaned = _safe_cleanup_mirror_root(mirror_root)
    result = _assemble_detached_pytest_result(run_id, rc, timed_out, duration_s, parsed, norm_targets, mirror_dir, mirror_cleaned, log_file, status_file, repo_last_file, last_file, repo_hash, log_text)
    return _attach_run_extras(result, skip_mirror, cov_exported, cov_json_out)
