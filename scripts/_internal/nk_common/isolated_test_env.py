# -*- coding: utf-8 -*-
"""Helper di ambiente, metriche JUnit/coverage e report diagnostici per isolated_test_runner."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from _internal.nk_common.diff_coverage import compute_diff_branch_coverage
from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.pytest_parallel import resolve_coverage_source
from _internal.nk_common.staging_manifest import is_reparse_entry as _is_reparse_entry
from _internal.nk_common.tas_ssot_io import parse_pytest_summary

WIN32_CREATE_NEW_PROCESS_GROUP: int = 0x00000200
WIN32_CREATE_NO_WINDOW: int = 0x08000000
WIN32_DETACHED_FLAGS: int = (
    (WIN32_CREATE_NEW_PROCESS_GROUP | WIN32_CREATE_NO_WINDOW)
    if sys.platform == "win32"
    else 0
)


def win32_detached_flags(extra_flags: int = 0) -> int:
    """Restituisce i flag Win32 detached combinati con eventuali flag extra."""
    return (WIN32_DETACHED_FLAGS | int(extra_flags)) if sys.platform == "win32" else 0


def _kill_detached_tree(pid: int) -> None:
    """Termina processo figlio e discendenti su timeout senza bloccare conhost."""
    if pid <= 0:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=win32_detached_flags(),
                timeout=2.0,
            )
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
    """Estrae le percentuali coverage dal file JSON di coverage."""
    try:
        tot = json.loads(cov_json.read_text(encoding="utf-8")).get("totals", {})
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(tot, dict) or not tot:
        return None
    ns = float(tot.get("num_statements", 0) or 0)
    cl = float(tot.get("covered_lines", 0) or 0)
    nb = float(tot.get("num_branches", 0) or 0)
    cb = float(tot.get("covered_branches", 0) or 0)
    sp = tot.get("percent_statements_covered")
    bp = tot.get("percent_branches_covered")
    cp = tot.get("percent_covered")
    stmt_pct = float(sp) if sp is not None else ((cl / ns) * 100.0 if ns else 0.0)
    br_pct = float(bp) if bp is not None else ((cb / nb) * 100.0 if nb else 0.0)
    return {
        "statement_coverage_pct": round(stmt_pct, 2),
        "true_branch_coverage_pct": round(br_pct, 2),
        "combined_coverage_pct": round(float(cp if cp is not None else 0.0), 2),
    }


def _attach_diff_branch_coverage(
    cov_metrics: Dict[str, Any],
    cov_json: Path,
    changed_files: Sequence[str],
    fallback_grid_files: Optional[Iterable[str]],
) -> None:
    diff_cov = compute_diff_branch_coverage(
        cov_json, changed_files, fallback_grid_files=fallback_grid_files
    )
    if diff_cov.get("found") and diff_cov.get("diff_branch_coverage_pct") is not None:
        cov_metrics["diff_branch_coverage_pct"] = float(diff_cov["diff_branch_coverage_pct"])
        cov_metrics["diff_branch_coverage_scope"] = str(diff_cov.get("scope") or "diff")


def _extract_pytest_metrics(
    log_text: str,
    cov_json: Optional[Path],
    junit_xml: Optional[Path] = None,
    changed_files: Sequence[str] = (),
    fallback_grid_files: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Estrae conteggi Pytest tramite SSOT JUnit XML/bottom-up e metriche coverage JSON (inclusa diff branch)."""
    try:
        summary = parse_pytest_summary(log_text, "", junit_xml_path=junit_xml)
    except (OSError, ValueError):
        summary = parse_pytest_summary(log_text, "", junit_xml_path=None)
    metrics: Dict[str, Any] = {
        "passed": int(summary.get("passed", 0)),
        "failed": int(summary.get("failed", 0)),
        "errors": int(summary.get("errors", 0)),
        "skipped": int(summary.get("skipped", 0)),
        "xfailed": int(summary.get("xfailed", 0)),
        "deselected": int(summary.get("deselected", 0)),
    }
    if cov_json is not None and cov_json.is_file():
        if cov_metrics := _parse_cov_totals(cov_json):
            _attach_diff_branch_coverage(cov_metrics, cov_json, changed_files, fallback_grid_files)
            metrics["coverage"] = cov_metrics
    return metrics


def _resolve_junit_flag_path(
    extra_args: Sequence[str], default_junit: Path
) -> Tuple[List[str], Optional[Path]]:
    """Prepara --junitxml se non gia specificato in extra_args evitando duplicazioni."""
    for idx, arg in enumerate(extra_args):
        s_arg = str(arg)
        if s_arg.startswith("--junitxml="):
            return [], Path(s_arg.split("=", 1)[1])
        if s_arg == "--junitxml" and idx + 1 < len(extra_args):
            return [], Path(str(extra_args[idx + 1]))
    return [f"--junitxml={default_junit.as_posix()}"], default_junit


def _prepare_detached_env(mirror_dir: Path, apply_overlay: bool) -> Dict[str, str]:
    """Prepara ambiente UTF-8 isolato e PYTHONPATH per esecuzione pytest su mirror."""
    env = os.environ.copy()
    env.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }
    )
    for k in ("COV_CORE_SOURCE", "COV_CORE_CONFIG", "COV_CORE_DATAFILE", "COVERAGE_PROCESS_START"):
        env.pop(k, None)
    has_conftest = (mirror_dir / "tests" / "conftest.py").is_file()
    py_parts = (
        [str(mirror_dir)]
        if (has_conftest or apply_overlay or not (mirror_dir / ".staging").is_dir())
        else [str(mirror_dir / ".staging"), str(mirror_dir)]
    )
    env["PYTHONPATH"] = os.pathsep.join(py_parts)
    return env


def _build_single_pytest_cmd(
    norm_targets: List[str],
    basetemp: Path,
    junit_flags: List[str],
    extra_args: Sequence[str],
    coverage: bool,
    cov_json: Optional[Path],
    mirror_root: Path,
    mirror_dir: Path,
    env: Dict[str, str],
) -> List[str]:
    """Costruisce la riga di comando pytest single-process su mirror NVMe."""
    imp_args = [] if any(str(a).startswith("--import-mode") for a in extra_args) else ["--import-mode=importlib"]
    cmd: List[str] = [
        sys.executable, "-B", "-u", "-m", "pytest", *norm_targets,
        "-p", "no:cacheprovider", *imp_args, f"--basetemp={basetemp.as_posix()}",
        *junit_flags, *list(extra_args),
    ]
    if coverage and cov_json is not None:
        env["COVERAGE_FILE"] = str(mirror_root / ".coverage")
        cov_p = ["-p", "pytest_cov"] if env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
        cmd.extend(
            cov_p + [
                f"--cov={resolve_coverage_source(mirror_dir)}",
                "--cov-branch",
                f"--cov-report=json:{cov_json.as_posix()}",
            ]
        )
    return cmd


def _write_scoped_diag_report(
    path: Optional[Path], mutex_name: str, wait_ms: int, payload: Dict[str, Any]
) -> None:
    """Scrive atomicamente un report diagnostico sotto Named Mutex Win32."""
    if path is None:
        return
    with FailClosedNamedMutex(mutex_name, wait_ms=wait_ms):
        ok, err = atomic_write_json(path, payload, indent=2, ensure_ascii=False, reparse_check=_is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura report diagnostico fallita su {path}: {err}")


def _assemble_detached_pytest_result(
    run_id: str,
    rc: int,
    timed_out: bool,
    duration_s: float,
    parsed: Dict[str, Any],
    norm_targets: List[str],
    mirror_dir: Path,
    mirror_cleaned: bool,
    log_file: Path,
    status_file: Path,
    repo_last_file: Path,
    last_file: Optional[Path],
    repo_hash: str,
    log_text: str,
) -> Dict[str, Any]:
    """Assemblea e salva atomicamente sotto mutex il verdetto detached pytest."""
    passed_ok = (rc == 0) and (not timed_out) and parsed["failed"] == 0 and parsed["errors"] == 0
    result: Dict[str, Any] = {
        "run_id": run_id,
        "status": "PASS" if passed_ok else ("TIMEOUT" if timed_out else "FAIL"),
        "success": passed_ok,
        "exit_code": rc,
        "timed_out": timed_out,
        "passed": parsed["passed"],
        "failed": parsed["failed"],
        "errors": parsed["errors"],
        "skipped": parsed["skipped"],
        "xfailed": parsed["xfailed"],
        "deselected": int(parsed.get("deselected", 0)),
        "duration_s": duration_s,
        "targets": norm_targets,
        "mirror_dir": str(mirror_dir),
        "mirror_cleaned": mirror_cleaned,
        "log_file": str(log_file),
        "status_file": str(status_file),
        "report_file": str(repo_last_file),
        "tail": "\n".join(log_text.splitlines()[-40:]),
    }
    if "coverage" in parsed:
        result["coverage"] = parsed["coverage"]
    ok_st, err_st = atomic_write_json(status_file, result, indent=2, ensure_ascii=False, reparse_check=_is_reparse_entry)
    if not ok_st:
        result["diag_write_warning"] = err_st or "atomic_write_json_failed"
    _write_scoped_diag_report(repo_last_file, f"Local\\NK_PytestIsoDiag_{repo_hash}", 3000, result)
    _write_scoped_diag_report(last_file, "Local\\NK_PytestIsoDiag_last", 2000, result)
    return result
