# [ROLE]: Sandbox probe runners (AST Guard, signed SAST reuse, AppSec, Browser C6, FE dispatch).
"""Runner probe isolati (AST Guard, riuso SAST HMAC, AppSec, Browser C6, FE) per DAST E2E."""

from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.ast_guard_validator.appsec_engine import run_appsec_scan
from _internal.nk_common.command_ledger import verify_report_payload
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.paths import strip_staging_rel_parts
from _internal.nk_common.pytest_parallel import resolve_coverage_source

from _internal.dast_sandbox_runner import _facade_attr

from .cli_dispatch import _is_reusable_sast_payload
from .e2e_report_cache import _compute_dast_staging_sha
from .holdout_assets import _is_full_hub_repo
from .playwright_c6_runner import run_playwright_c6_probe
from .project_profile import detect_project_profile
from .sandbox_fs import _truncate_utf8_bytes
from .staging_overlay import evaluate_frontend_test_suite
from .staging_snapshot import allocate_dast_port
from .win32_types import DAST_MAX_OUTPUT_BYTES


def _single_proc_cov_args(
    sb_dir: Path,
    basetemp: Path,
    env: Dict[str, str],
    with_coverage: bool,
    cov_json_path: Optional[Path],
) -> Tuple[Tuple[str, ...], Dict[str, str]]:
    if not (with_coverage and cov_json_path is not None):
        return (), env
    eff_env = {**env, "COVERAGE_FILE": str(basetemp / ".coverage")}
    plug = ["-p", "pytest_cov"] if eff_env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
    cov_src = resolve_coverage_source(sb_dir)
    return (
        *plug,
        f"--cov={cov_src}",
        "--cov-branch",
        f"--cov-report=json:{cov_json_path.as_posix()}",
    ), eff_env


def _resolve_prod_ast_guard_path(staging_dir: Optional[Path] = None) -> Path:
    """Risolve sempre ast_guard_validator.py fidato di produzione, mai da .staging/."""
    _ = staging_dir
    facade_file = _facade_attr("__file__", None)
    raw_scripts_root = (
        Path(facade_file).resolve().parent if facade_file else Path(__file__).resolve().parents[2]
    )
    idx, _rel, _lane = strip_staging_rel_parts(raw_scripts_root.parts)
    return (
        (Path(*raw_scripts_root.parts[:idx]) / "scripts" / "ast_guard_validator.py")
        if idx > 0
        else (raw_scripts_root / "ast_guard_validator.py")
    )


def _build_ast_guard_cmd(
    guard_script: Path,
    sb_dir: Path,
    repo_root: Optional[Path],
    staging_dir: Optional[Path],
    sys_mod: Any,
) -> Tuple[List[str], Path]:
    """Compone il comando singolo di ast_guard_validator fidato contro la sandbox isolata sb_dir."""
    _ = repo_root, staging_dir
    return [sys_mod.executable, "-B", str(guard_script), "--target", "all", "--json"], sb_dir


def _parse_ast_guard_output(returncode: int, raw_out: str, raw_err: str) -> Dict[str, Any]:
    """Interpreta il report JSON (o testo di fallback) emesso da ast_guard_validator."""
    stripped, parsed_json = raw_out.strip(), None
    if stripped.startswith("{"):
        try:
            cand = json.loads(stripped)
            parsed_json = cand if isinstance(cand, dict) else None
        except ValueError:
            parsed_json = None
    if parsed_json is not None:
        passed = (returncode == 0) and bool(parsed_json.get("passed", False))
        files_checked, violations = (
            int(parsed_json.get("files_scanned", 0)),
            int(parsed_json.get("total_violations", 0)),
        )
        violations = 1 if (not passed and violations == 0) else violations
    else:
        passed = returncode == 0
        fail_lines = [ln for ln in raw_out.splitlines() if ln.strip().startswith("- [")]
        violations, files_checked = (0 if passed else max(1, len(fail_lines))), 0
    return {
        "executed": True,
        "passed": passed,
        "exit_code": returncode,
        "files_checked": files_checked,
        "violations": violations,
        "stdout": _truncate_utf8_bytes(raw_out, DAST_MAX_OUTPUT_BYTES),
        "stderr": _truncate_utf8_bytes(raw_err, DAST_MAX_OUTPUT_BYTES),
    }


def _try_reuse_signed_sast_report(
    sast_report: Path | str,
    root: Optional[Path],
    stg_dir: Optional[Path],
    norm_lane: Optional[str],
    *,
    verify_report_fn: Any = None,
) -> Dict[str, Any]:
    """Verifica firma HMAC dominio 'sast' e binding manifest per riuso single-pass."""
    rep_p = Path(sast_report)
    if root is None or is_reparse_entry(rep_p) or not rep_p.is_file():
        return {
            "executed": True,
            "passed": False,
            "exit_code": 1,
            "files_checked": 0,
            "violations": 1,
            "error": f"Report SAST mancante o non sicuro: {rep_p}",
            "stdout": "",
            "stderr": "",
        }
    try:
        data = json.loads(rep_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return {
            "executed": True,
            "passed": False,
            "exit_code": 1,
            "files_checked": 0,
            "violations": 1,
            "error": f"Report SAST illeggibile: {exc}",
            "stdout": "",
            "stderr": "",
        }
    stg_sha = _compute_dast_staging_sha(stg_dir, norm_lane) if stg_dir is not None else ""
    verifier = verify_report_fn or verify_report_payload
    ok, reason = verifier("sast", data, root, stg_sha)
    if not ok or not _is_reusable_sast_payload(data):
        return {
            "executed": True,
            "passed": False,
            "exit_code": 1,
            "files_checked": int(data.get("files_scanned", 0)),
            "violations": max(1, int(data.get("total_violations", 0))),
            "error": f"Report SAST HMAC/esito non valido ({reason})",
            "stdout": "",
            "stderr": "",
        }
    return {
        "executed": True,
        "passed": True,
        "exit_code": 0,
        "files_checked": int(data.get("files_scanned", 0)),
        "violations": 0,
        "reused_sast_report": True,
        "stdout": "",
        "stderr": "",
    }


def _run_ast_guard_on_sandbox(
    sb_dir: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_sub_fn: Any,
    sys_mod: Any,
    repo_root: Optional[Path] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue una singola chiamata AST Guard fidata contro la directory isolata sb_dir."""
    guard_script = _resolve_prod_ast_guard_path(staging_dir=staging_dir)
    if not guard_script.is_file():
        return {"executed": False, "status": "UNVERIFIED", "reason": "TOOL_MISSING", "passed": None}
    cmd, run_cwd = _build_ast_guard_cmd(guard_script, sb_dir, repo_root, staging_dir, sys_mod)
    try:
        proc_ast = run_sub_fn(cmd, cwd=run_cwd, env=env, timeout_sec=min(timeout_sec, 150.0))
        return _parse_ast_guard_output(
            proc_ast.returncode, proc_ast.stdout or "", proc_ast.stderr or ""
        )
    except Exception as exc:
        err_str = str(exc)
        return {
            "executed": True,
            "passed": False,
            "exit_code": -1,
            "files_checked": 0,
            "violations": 1,
            "error": err_str,
            "stdout": "",
            "stderr": _truncate_utf8_bytes(err_str, DAST_MAX_OUTPUT_BYTES),
        }


def _allocate_tracked_dast_port(
    lane_id: Optional[str], repo_root: Optional[Path], port_lease_id: str
) -> int:
    params = inspect.signature(allocate_dast_port).parameters
    return (
        allocate_dast_port(lane_id, repo_root=repo_root, lease_id=port_lease_id)
        if "lease_id" in params
        else allocate_dast_port(lane_id, repo_root=repo_root)
    )


def _build_shadow_probe_env(
    env_fn: Any,
    hooks_iso_dir: str,
    sb_dir: Path,
    lane_id: Optional[str] = None,
    repo_root: Optional[Path] = None,
    port_lease_id: Optional[str] = None,
) -> Dict[str, str]:
    """Costruisce env sanitizzato isolato per i sottoprocessi AST Guard e pytest."""
    env = env_fn()
    env.pop("NK_CONVERSATION_ID", None)
    env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
    probe_tmp = Path(hooks_iso_dir) / "tmp"
    probe_tmp.mkdir(parents=True, exist_ok=True)
    sb_pp = os.pathsep.join(
        [str(sb_dir / "backend"), str(sb_dir)] if (sb_dir / "backend").is_dir() else [str(sb_dir)]
    )
    env.update(
        {
            "TEMP": str(probe_tmp),
            "TMP": str(probe_tmp),
            "TMPDIR": str(probe_tmp),
            "NK_HOOKS_TEMP_DIR": hooks_iso_dir,
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": sb_pp,
        }
    )
    port_str = str(
        _allocate_tracked_dast_port(lane_id, repo_root, port_lease_id)
        if port_lease_id
        else allocate_dast_port(lane_id, repo_root=repo_root)
    )
    env["NK_DAST_PORT"] = port_str
    if raw_url := str(env.get("NK_DAST_BROWSER_URL") or "").strip():
        env["NK_DAST_BROWSER_URL"] = raw_url.replace("{port}", port_str).replace(
            "{NK_DAST_PORT}", port_str
        )
    return env


def _build_pytest_dispatch_kw(
    root: Path,
    norm_prof: str,
    stripped_holdouts: Optional[Sequence[str]],
    with_coverage: bool,
    cov_json_out: Optional[Path],
) -> Dict[str, Any]:
    pt_kw: Dict[str, Any] = {
        "repo_name": root.name,
        "norm_prof": norm_prof,
        "stripped_holdouts": stripped_holdouts,
    }
    if with_coverage or cov_json_out is not None:
        pt_kw["with_coverage"] = bool(with_coverage)
        pt_kw["cov_json_out"] = cov_json_out
    return pt_kw


def _run_fe_suite_recorded(
    sb_dir: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_sub_fn: Any,
    norm_lane: Optional[str],
    extra_results: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    fe_res = evaluate_frontend_test_suite(sb_dir, env, timeout_sec, run_sub_fn, lane_id=norm_lane)
    if extra_results is not None:
        extra_results["frontend"] = fe_res
    if fe_res.get("passed") is None and fe_res.get("status") in ("UNVERIFIED", "TOOL_MISSING"):
        return {
            "executed": False,
            "passed": True,
            "status": fe_res.get("status"),
            "reason": fe_res.get("reason", ""),
        }
    return fe_res


def _maybe_run_dual_fe(
    sb_dir: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_sub_fn: Any,
    norm_lane: Optional[str],
    prof: Dict[str, Any],
    extra_results: Optional[Dict[str, Any]],
) -> None:
    if prof["has_frontend"] and extra_results is not None:
        extra_results["frontend"] = evaluate_frontend_test_suite(
            sb_dir, env, timeout_sec, run_sub_fn, lane_id=norm_lane
        )


def _should_run_appsec_probe(sb_dir: Path, run_ast_guard: bool, prof: Dict[str, Any]) -> bool:
    return (not _is_full_hub_repo(sb_dir)) and bool(
        run_ast_guard
        or prof["has_frontend"]
        or (sb_dir / "src").is_dir()
        or (sb_dir / "app").is_dir()
    )


def _compute_appsec_probe_if_needed(
    sb_dir: Path, run_ast_guard: bool, run_pytest: bool, want_appsec: bool
) -> Optional[Dict[str, Any]]:
    if not want_appsec or not (run_ast_guard or run_pytest):
        return None
    prof = detect_project_profile(sb_dir)
    return (
        run_appsec_scan(sb_dir, run_npm_audit=bool(prof["has_frontend"]))
        if _should_run_appsec_probe(sb_dir, run_ast_guard, prof)
        else None
    )


def _run_appsec_probe_if_needed(
    sb_dir: Path, run_ast_guard: bool, run_pytest: bool, extra_results: Optional[Dict[str, Any]]
) -> None:
    res = _compute_appsec_probe_if_needed(
        sb_dir, run_ast_guard, run_pytest, extra_results is not None
    )
    if res is not None and extra_results is not None:
        extra_results["appsec"] = res


def _resolve_browser_target_url(env: Dict[str, str], raw_port: str) -> str:
    raw_url = str(env.get("NK_DAST_BROWSER_URL") or "").strip()
    return (
        raw_url.replace("{port}", raw_port).replace("{NK_DAST_PORT}", raw_port)
        if (raw_url and raw_port)
        else raw_url
    )


def _run_browser_e2e_probe_if_needed(
    run_browser_e2e: bool,
    env: Dict[str, str],
    root: Path,
    extra_results: Optional[Dict[str, Any]],
) -> None:
    if not run_browser_e2e or extra_results is None:
        return
    probe_fn = _facade_attr("run_playwright_c6_probe", run_playwright_c6_probe)
    raw_port = str(env.get("NK_DAST_PORT", "")).strip()
    leased_port = int(raw_port) if raw_port.isdigit() else None
    extra_results["browser_e2e"] = probe_fn(
        target_url=_resolve_browser_target_url(env, raw_port),
        leased_port=leased_port,
        repo_root=root,
    )


__all__ = [
    "_allocate_tracked_dast_port",
    "_build_ast_guard_cmd",
    "_build_pytest_dispatch_kw",
    "_build_shadow_probe_env",
    "_compute_appsec_probe_if_needed",
    "_maybe_run_dual_fe",
    "_parse_ast_guard_output",
    "_resolve_browser_target_url",
    "_resolve_prod_ast_guard_path",
    "_run_appsec_probe_if_needed",
    "_run_ast_guard_on_sandbox",
    "_run_browser_e2e_probe_if_needed",
    "_run_fe_suite_recorded",
    "_should_run_appsec_probe",
    "_single_proc_cov_args",
    "_try_reuse_signed_sast_report",
]
