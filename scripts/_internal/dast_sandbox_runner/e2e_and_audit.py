"""Verifica end-to-end in Shadow Sandbox con overlay .staging/, AST Guard, pytest, FE dual-runner e AppSec."""

from __future__ import annotations

import inspect, json, os, sys, tempfile, time, uuid
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.ast_guard_validator.appsec_engine import run_appsec_scan
from _internal.nk_common.command_ledger import sign_report_payload, verify_report_payload
from _internal.nk_common.io import compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_common.isolated_test_runner import _kill_detached_tree, win32_detached_flags
from _internal.nk_common.lane_leases import release_runtime_lease
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.pytest_parallel import resolve_coverage_source, run_parallel_pytest_shards, should_use_parallel_shards
from _internal.nk_common.tas_ssot_io import build_evidence_cache_key, compute_prod_tree_fingerprint, hash_sequence, read_cached_evidence, write_cached_evidence
from _internal.dast_sandbox_runner import DAST_MAX_OUTPUT_BYTES, _facade_attr, _is_reusable_sast_payload, resolve_dast_report_path, write_atomic_dast_report
from .e2e_pytest_helpers import _build_parallel_pytest_metrics, _build_pytest_metrics, _build_sandbox_pytest_args, _count_dot_progress, _extract_re_int, _run_probes_concurrent, _run_probes_concurrent_bridge, parse_pytest_summary  # noqa: F401
from .holdout_verify import _is_full_hub_repo, verify_sandbox_holdouts
from .playwright_c6_runner import run_playwright_c6_probe
from .project_profile import detect_project_profile
from .sandbox_fs import ShadowSandbox, _build_sanitized_sandbox_env, _truncate_utf8_bytes
from .staging_overlay import allocate_dast_port, cleanup_nvme_staging_snapshot, evaluate_frontend_test_suite, nvme_staging_snapshot_ctx, prepare_staging_overlay, resolve_dast_lane_report_path
from .win32_job import _run_job_isolated_subprocess


def _single_proc_cov_args(
    sb_dir: Path, basetemp: Path, env: Dict[str, str], with_coverage: bool, cov_json_path: Optional[Path],
) -> Tuple[Tuple[str, ...], Dict[str, str]]:
    if not (with_coverage and cov_json_path is not None):
        return (), env
    eff_env = {**env, "COVERAGE_FILE": str(basetemp / ".coverage")}
    plug = ["-p", "pytest_cov"] if eff_env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
    cov_src = resolve_coverage_source(sb_dir)
    return (*plug, f"--cov={cov_src}", "--cov-branch", f"--cov-report=json:{cov_json_path.as_posix()}"), eff_env


def _exec_sandbox_pytest_inner(
    sb_dir: Path, basetemp: Path, env: Dict[str, str], timeout_sec: float,
    run_sub_fn: Any, sys_mod: Any, time_mod: Any, repo_name: Optional[str],
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
    *, with_coverage: bool = False, cov_json_out: Optional[Path] = None, tests_rel: str = "tests",
) -> Dict[str, Any]:
    """Esegue pytest parallelo (se eleggibile) o single-process dentro basetemp isolato."""
    extra_args = _build_sandbox_pytest_args(norm_prof=norm_prof, stripped_holdouts=stripped_holdouts)
    max_desel = 1 if (norm_prof == "builder" and stripped_holdouts and "tests/evals" in stripped_holdouts) else 0
    eff_cov_out = cov_json_out if cov_json_out is not None else ((basetemp / "cov_raw.json") if with_coverage else None)
    if run_sub_fn is _run_job_isolated_subprocess and os.environ.get("NK_DAST_PARALLEL_PYTEST", "1").strip() != "0" and (par_files := should_use_parallel_shards([tests_rel], extra_args, sb_dir, env)):
        junit_p = basetemp / "junit.xml"
        par = run_parallel_pytest_shards(mirror_dir=sb_dir, mirror_root=basetemp, test_files=par_files, base_env=env, extra_args=extra_args, timeout_sec=timeout_sec, coverage=bool(with_coverage), cov_json=eff_cov_out, junit_xml_path=junit_p, log_file=basetemp / "dast_pytest.log", kill_tree_fn=_kill_detached_tree, detached_flags=win32_detached_flags(), repo_key=repo_name)
        return _build_parallel_pytest_metrics(par, junit_p, max_allowed_deselected=max_desel, cov_json_path=eff_cov_out)
    pt_t0 = time_mod.perf_counter()
    cov_args, run_env = _single_proc_cov_args(sb_dir, basetemp, env, with_coverage, eff_cov_out)
    pt_cmd = [sys_mod.executable, "-B", "-m", "pytest", tests_rel, "-p", "no:cacheprovider", *cov_args, f"--basetemp={basetemp.as_posix()}", *extra_args]
    proc_pt = run_sub_fn(pt_cmd, cwd=sb_dir, env=run_env, timeout_sec=timeout_sec)
    return _build_pytest_metrics(proc_pt.returncode, proc_pt.stdout or "", proc_pt.stderr or "", time_mod.perf_counter() - pt_t0, max_allowed_deselected=max_desel, cov_json_path=eff_cov_out)


def _run_pytest_on_sandbox(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float,
    run_sub_fn: Any, sys_mod: Any, time_mod: Any, repo_name: Optional[str] = None,
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
    *, with_coverage: bool = False, cov_json_out: Optional[Path] = None, tests_rel: str = "tests",
) -> Dict[str, Any]:
    """Esegue pytest isolato nella sandbox con basetemp dedicato e gate fail-closed."""
    if not (sb_dir / tests_rel).is_dir():
        return {"executed": True, "passed": False, "exit_code": 5, "no_tests_collected": True, "error": f"Cartella {tests_rel} mancante o rimossa (exit code 5)", "stdout": "", "stderr": ""}
    basetemp = Path(tempfile.mkdtemp(prefix="nk_dast_pt_")).resolve()
    try:
        return _exec_sandbox_pytest_inner(sb_dir, basetemp, env, timeout_sec, run_sub_fn, sys_mod, time_mod, repo_name, norm_prof=norm_prof, stripped_holdouts=stripped_holdouts, with_coverage=with_coverage, cov_json_out=cov_json_out, tests_rel=tests_rel)
    except Exception as exc:
        err_str = str(exc)
        return {"executed": True, "passed": False, "exit_code": -1, "error": err_str, "stdout": "", "stderr": _truncate_utf8_bytes(err_str, DAST_MAX_OUTPUT_BYTES)}
    finally:
        cleanup_nvme_staging_snapshot(basetemp)


def _resolve_prod_ast_guard_path(staging_dir: Optional[Path] = None) -> Path:
    """Risolve sempre ast_guard_validator.py fidato di produzione, mai da .staging/."""
    _ = staging_dir
    facade_file = _facade_attr("__file__", None)
    raw_scripts_root = Path(facade_file).resolve().parent if facade_file else Path(__file__).resolve().parents[2]
    idx, _rel, _lane = strip_staging_rel_parts(raw_scripts_root.parts)
    return (Path(*raw_scripts_root.parts[:idx]) / "scripts" / "ast_guard_validator.py") if idx > 0 else (raw_scripts_root / "ast_guard_validator.py")


def _build_ast_guard_cmd(guard_script: Path, sb_dir: Path, repo_root: Optional[Path], staging_dir: Optional[Path], sys_mod: Any) -> Tuple[List[str], Path]:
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
        files_checked, violations = int(parsed_json.get("files_scanned", 0)), int(parsed_json.get("total_violations", 0))
        violations = 1 if (not passed and violations == 0) else violations
    else:
        passed = returncode == 0
        fail_lines = [ln for ln in raw_out.splitlines() if ln.strip().startswith("- [")]
        violations, files_checked = (0 if passed else max(1, len(fail_lines))), 0
    return {
        "executed": True, "passed": passed, "exit_code": returncode,
        "files_checked": files_checked, "violations": violations,
        "stdout": _truncate_utf8_bytes(raw_out, DAST_MAX_OUTPUT_BYTES),
        "stderr": _truncate_utf8_bytes(raw_err, DAST_MAX_OUTPUT_BYTES),
    }


def _try_reuse_signed_sast_report(
    sast_report: Path | str, root: Optional[Path], stg_dir: Optional[Path], norm_lane: Optional[str],
    *, verify_report_fn: Any = None,
) -> Dict[str, Any]:
    """Verifica firma HMAC dominio 'sast' e binding manifest per riuso single-pass."""
    rep_p = Path(sast_report)
    if root is None or is_reparse_entry(rep_p) or not rep_p.is_file():
        return {"executed": True, "passed": False, "exit_code": 1, "files_checked": 0, "violations": 1, "error": f"Report SAST mancante o non sicuro: {rep_p}", "stdout": "", "stderr": ""}
    try:
        data = json.loads(rep_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return {"executed": True, "passed": False, "exit_code": 1, "files_checked": 0, "violations": 1, "error": f"Report SAST illeggibile: {exc}", "stdout": "", "stderr": ""}
    stg_sha = _compute_dast_staging_sha(stg_dir, norm_lane) if stg_dir is not None else ""
    verifier = verify_report_fn or verify_report_payload
    ok, reason = verifier("sast", data, root, stg_sha)
    if not ok or not _is_reusable_sast_payload(data):
        return {"executed": True, "passed": False, "exit_code": 1, "files_checked": int(data.get("files_scanned", 0)), "violations": max(1, int(data.get("total_violations", 0))), "error": f"Report SAST HMAC/esito non valido ({reason})", "stdout": "", "stderr": ""}
    return {"executed": True, "passed": True, "exit_code": 0, "files_checked": int(data.get("files_scanned", 0)), "violations": 0, "reused_sast_report": True, "stdout": "", "stderr": ""}


def _run_ast_guard_on_sandbox(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any, sys_mod: Any,
    repo_root: Optional[Path] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue una singola chiamata AST Guard fidata contro la directory isolata sb_dir."""
    guard_script = _resolve_prod_ast_guard_path(staging_dir=staging_dir)
    if not guard_script.is_file():
        return {"executed": False, "status": "UNVERIFIED", "reason": "TOOL_MISSING", "passed": None}
    cmd, run_cwd = _build_ast_guard_cmd(guard_script, sb_dir, repo_root, staging_dir, sys_mod)
    try:
        proc_ast = run_sub_fn(cmd, cwd=run_cwd, env=env, timeout_sec=min(timeout_sec, 150.0))
        return _parse_ast_guard_output(proc_ast.returncode, proc_ast.stdout or "", proc_ast.stderr or "")
    except Exception as exc:
        err_str = str(exc)
        return {"executed": True, "passed": False, "exit_code": -1, "files_checked": 0, "violations": 1, "error": err_str, "stdout": "", "stderr": _truncate_utf8_bytes(err_str, DAST_MAX_OUTPUT_BYTES)}


def _reject_invalid_holdout_profile(
    root: Path, norm_prof: str, t0: float, time_mod: Any, *, verify_holdouts_fn: Any = None,
) -> Dict[str, Any]:
    """Costruisce il payload fail-closed quando --verify-holdout non usa profilo evaluator."""
    holdout_fn = verify_holdouts_fn or verify_sandbox_holdouts
    holdout_fail = holdout_fn(root, root, norm_prof, [], [])
    return {
        "status": "FAIL", "passed": False, "is_dry_run": False, "profile": norm_prof,
        "repo_root": str(root), "error": holdout_fail.get("error", "--verify-holdout richiede profilo evaluator"),
        "holdout_verification": holdout_fail, "duration_sec": round(time_mod.perf_counter() - t0, 4),
    }


def _prepare_diagnostic_report_paths(report_payload: Dict[str, Any], lane_id: Optional[str] = None, repo_root: Optional[Path] = None) -> Tuple[Path, Path, Path]:
    """Pre-assegna report_file prima della firma HMAC evitando mutazioni post-firma."""
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    primary_out, lane_out = resolve_dast_report_path(diag_dir), resolve_dast_lane_report_path(diag_dir, lane_id, repo_root=repo_root)
    report_payload["report_file"] = str(primary_out)
    return diag_dir, primary_out, lane_out


def _sync_report_file_and_resign(report_payload: Dict[str, Any], target_p: Path, resign_fn: Any) -> bool:
    if str(target_p) == str(report_payload.get("report_file", "")):
        return False
    report_payload["report_file"] = str(target_p)
    if callable(resign_fn):
        resign_fn()
    return True


def _write_primary_with_resync(
    report_payload: Dict[str, Any], write_rep_fn: Any, eff_dir: Path, out_p: Path, resign_fn: Any,
) -> None:
    if not str(report_payload.get("report_file") or "").strip():
        _sync_report_file_and_resign(report_payload, out_p, resign_fn)
    saved_p = Path(write_rep_fn(report_payload, eff_dir, explicit_output=out_p))
    if _sync_report_file_and_resign(report_payload, saved_p, resign_fn) and callable(resign_fn):
        write_rep_fn(report_payload, eff_dir, explicit_output=saved_p)


def _write_primary_and_lane_reports(
    report_payload: Dict[str, Any], write_rep_fn: Any, lane_id: Optional[str], repo_root: Optional[Path],
    diag_dir: Optional[Path], primary_out: Optional[Path], lane_out: Optional[Path], resign_fn: Any = None,
) -> None:
    eff_dir = diag_dir or (Path(tempfile.gettempdir()) / "nk_diagnostics")
    out_p, lane_p = primary_out or resolve_dast_report_path(eff_dir), lane_out or resolve_dast_lane_report_path(eff_dir, lane_id, repo_root=repo_root)
    _write_primary_with_resync(report_payload, write_rep_fn, eff_dir, out_p, resign_fn)
    write_rep_fn(report_payload, eff_dir, explicit_output=lane_p)


def _persist_diagnostic_report(
    report_payload: Dict[str, Any], write_rep_fn: Any, lane_id: Optional[str] = None, repo_root: Optional[Path] = None,
    *, diag_dir: Optional[Path] = None, primary_out: Optional[Path] = None, lane_out: Optional[Path] = None, resign_fn: Any = None,
) -> bool:
    """Salva il report diagnostico DAST in tempdir isolata; True se aggiunge diagnostic_warning."""
    try:
        _write_primary_and_lane_reports(report_payload, write_rep_fn, lane_id, repo_root, diag_dir, primary_out, lane_out, resign_fn=resign_fn)
        return False
    except OSError as exc:
        report_payload["diagnostic_warning"] = str(exc)
        return True


def _persist_and_resign_report(
    report_payload: Dict[str, Any], write_rep_fn: Any, root: Path, stg: Path, norm_lane: Optional[str],
    diag_dir: Path, primary_out: Path, lane_out: Path,
) -> None:
    resign_cb = lambda: _sign_dast_report(report_payload, root, stg, norm_lane)
    if _persist_diagnostic_report(report_payload, write_rep_fn, lane_id=norm_lane, repo_root=root, diag_dir=diag_dir, primary_out=primary_out, lane_out=lane_out, resign_fn=resign_cb):
        resign_cb()


def _format_holdout_error_summary(holdout_res: Dict[str, Any]) -> str:
    holdout_errs = holdout_res.get("errors")
    return "; ".join(str(e) for e in holdout_errs[:5]) if isinstance(holdout_errs, list) and holdout_errs else ""


def _extra_failure_tail_parts(extra_results: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(extra_results, dict):
        return []
    fe, ap, be = extra_results.get("frontend") or {}, extra_results.get("appsec") or {}, extra_results.get("browser_e2e") or {}
    return [str(fe.get("stderr", "")), str(fe.get("error", "")), str(ap.get("status", "")) if ap.get("passed") is False else "", str(be.get("error") or be.get("status") or "") if be.get("passed") is False else ""]


def _attach_failure_tails(
    report_payload: Dict[str, Any], ast_guard_res: Dict[str, Any], pytest_res: Dict[str, Any], holdout_res: Dict[str, Any],
    *, extra_results: Optional[Dict[str, Any]] = None,
) -> None:
    """Allega la coda stderr (<= 2048 byte) senza duplicare stdout nei report di fallimento."""
    parts = (str(ast_guard_res.get("stderr", "")), str(ast_guard_res.get("error", "")), str(pytest_res.get("stderr", "")), str(pytest_res.get("error", "")), str(holdout_res.get("error", "")), _format_holdout_error_summary(holdout_res), *_extra_failure_tail_parts(extra_results))
    report_payload["stderr_tail"] = _truncate_utf8_bytes("\n".join(p for p in parts if p), DAST_MAX_OUTPUT_BYTES)


def _allocate_tracked_dast_port(lane_id: Optional[str], repo_root: Optional[Path], port_lease_id: str) -> int:
    params = inspect.signature(allocate_dast_port).parameters
    return allocate_dast_port(lane_id, repo_root=repo_root, lease_id=port_lease_id) if "lease_id" in params else allocate_dast_port(lane_id, repo_root=repo_root)


def _build_shadow_probe_env(
    env_fn: Any, hooks_iso_dir: str, sb_dir: Path, lane_id: Optional[str] = None,
    repo_root: Optional[Path] = None, port_lease_id: Optional[str] = None,
) -> Dict[str, str]:
    """Costruisce env sanitizzato isolato per i sottoprocessi AST Guard e pytest."""
    env = env_fn()
    env.pop("NK_CONVERSATION_ID", None)
    env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
    probe_tmp = Path(hooks_iso_dir) / "tmp"
    probe_tmp.mkdir(parents=True, exist_ok=True)
    sb_pp = os.pathsep.join([str(sb_dir / "backend"), str(sb_dir)] if (sb_dir / "backend").is_dir() else [str(sb_dir)])
    env.update({"TEMP": str(probe_tmp), "TMP": str(probe_tmp), "TMPDIR": str(probe_tmp), "NK_HOOKS_TEMP_DIR": hooks_iso_dir, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": sb_pp})
    port_str = str(_allocate_tracked_dast_port(lane_id, repo_root, port_lease_id) if port_lease_id else allocate_dast_port(lane_id, repo_root=repo_root))
    env["NK_DAST_PORT"] = port_str
    if raw_url := str(env.get("NK_DAST_BROWSER_URL") or "").strip():
        env["NK_DAST_BROWSER_URL"] = raw_url.replace("{port}", port_str).replace("{NK_DAST_PORT}", port_str)
    return env


def _build_pytest_dispatch_kw(
    root: Path, norm_prof: str, stripped_holdouts: Optional[Sequence[str]],
    with_coverage: bool, cov_json_out: Optional[Path],
) -> Dict[str, Any]:
    pt_kw: Dict[str, Any] = {"repo_name": root.name, "norm_prof": norm_prof, "stripped_holdouts": stripped_holdouts}
    if with_coverage or cov_json_out is not None:
        pt_kw["with_coverage"] = bool(with_coverage)
        pt_kw["cov_json_out"] = cov_json_out
    return pt_kw


def _run_fe_suite_recorded(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any,
    norm_lane: Optional[str], extra_results: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    fe_res = evaluate_frontend_test_suite(sb_dir, env, timeout_sec, run_sub_fn, lane_id=norm_lane)
    if extra_results is not None:
        extra_results["frontend"] = fe_res
    if fe_res.get("passed") is None and fe_res.get("status") in ("UNVERIFIED", "TOOL_MISSING"):
        return {"executed": False, "passed": True, "status": fe_res.get("status"), "reason": fe_res.get("reason", "")}
    return fe_res


def _maybe_run_dual_fe(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any,
    norm_lane: Optional[str], prof: Dict[str, Any], extra_results: Optional[Dict[str, Any]],
) -> None:
    if prof["has_frontend"] and extra_results is not None:
        extra_results["frontend"] = evaluate_frontend_test_suite(sb_dir, env, timeout_sec, run_sub_fn, lane_id=norm_lane)


def _run_sandbox_suite_dispatch(
    sb_dir: Path, root: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any, sys_mod: Any, time_mod: Any,
    norm_lane: Optional[str], norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
    *, with_coverage: bool = False, cov_json_out: Optional[Path] = None, extra_results: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Esegue pytest, frontend shadow (C3 dual-runner) preservando la chiave pytest."""
    layout = resolve_project_layout(sb_dir)
    if not layout["has_python_tests"] and root != sb_dir:
        if (root_layout := resolve_project_layout(root))["has_python_tests"]:
            layout = root_layout
    has_py = bool(layout["has_python_tests"])
    prof = detect_project_profile(sb_dir)
    if has_py:
        pt_kw = _build_pytest_dispatch_kw(root, norm_prof, stripped_holdouts, with_coverage, cov_json_out)
        pt_res = _run_pytest_on_sandbox(sb_dir, env, timeout_sec, run_sub_fn, sys_mod, time_mod, tests_rel=layout["python_tests_dir"] or "tests", **pt_kw)
        _maybe_run_dual_fe(sb_dir, env, timeout_sec, run_sub_fn, norm_lane, prof, extra_results)
        return pt_res
    if prof["has_frontend"]:
        return _run_fe_suite_recorded(sb_dir, env, timeout_sec, run_sub_fn, norm_lane, extra_results)
    return {"executed": False, "passed": True}


def _should_run_appsec_probe(sb_dir: Path, run_ast_guard: bool, prof: Dict[str, Any]) -> bool:
    return (not _is_full_hub_repo(sb_dir)) and bool(run_ast_guard or prof["has_frontend"] or (sb_dir / "src").is_dir() or (sb_dir / "app").is_dir())


def _compute_appsec_probe_if_needed(sb_dir: Path, run_ast_guard: bool, run_pytest: bool, want_appsec: bool) -> Optional[Dict[str, Any]]:
    if not want_appsec or not (run_ast_guard or run_pytest):
        return None
    prof = detect_project_profile(sb_dir)
    return run_appsec_scan(sb_dir, run_npm_audit=bool(prof["has_frontend"])) if _should_run_appsec_probe(sb_dir, run_ast_guard, prof) else None


def _run_appsec_probe_if_needed(sb_dir: Path, run_ast_guard: bool, run_pytest: bool, extra_results: Optional[Dict[str, Any]]) -> None:
    res = _compute_appsec_probe_if_needed(sb_dir, run_ast_guard, run_pytest, extra_results is not None)
    if res is not None and extra_results is not None:
        extra_results["appsec"] = res


def _resolve_browser_target_url(env: Dict[str, str], raw_port: str) -> str:
    raw_url = str(env.get("NK_DAST_BROWSER_URL") or "").strip()
    return raw_url.replace("{port}", raw_port).replace("{NK_DAST_PORT}", raw_port) if (raw_url and raw_port) else raw_url


def _run_browser_e2e_probe_if_needed(
    run_browser_e2e: bool, env: Dict[str, str], root: Path, extra_results: Optional[Dict[str, Any]],
) -> None:
    if not run_browser_e2e or extra_results is None:
        return
    probe_fn = _facade_attr("run_playwright_c6_probe", run_playwright_c6_probe)
    raw_port = str(env.get("NK_DAST_PORT", "")).strip()
    leased_port = int(raw_port) if raw_port.isdigit() else None
    extra_results["browser_e2e"] = probe_fn(target_url=_resolve_browser_target_url(env, raw_port), leased_port=leased_port, repo_root=root)


def _select_sequential_ast_res(
    sb_dir: Path, root: Path, env: Dict[str, str], timeout_sec: float, run_ast_guard: bool,
    run_sub_fn: Any, sys_mod: Any, norm_lane: Optional[str], snap_stg: Path,
    sast_report: Optional[Path | str], orig_stg: Optional[Path], verify_report_fn: Any,
) -> Dict[str, Any]:
    if not run_ast_guard:
        return {"executed": False, "passed": True}
    if sast_report is not None:
        return _try_reuse_signed_sast_report(sast_report, root, orig_stg or snap_stg, norm_lane, verify_report_fn=verify_report_fn)
    return _run_ast_guard_on_sandbox(sb_dir, env, timeout_sec, run_sub_fn, sys_mod, repo_root=root, staging_dir=snap_stg)


def _execute_sandbox_probes(
    sb_dir: Path, root: Path, env: Dict[str, str], timeout_sec: float, run_ast_guard: bool, run_pytest: bool,
    run_sub_fn: Any, sys_mod: Any, time_mod: Any, norm_lane: Optional[str], snap_stg: Path,
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
    *, sast_report: Optional[Path | str] = None, orig_stg: Optional[Path] = None,
    with_coverage: bool = False, cov_json_out: Optional[Path] = None, extra_results: Optional[Dict[str, Any]] = None,
    run_browser_e2e: bool = False, verify_report_fn: Any = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Esegue AST Guard di produzione (o riusa report HMAC SAST), suite test, AppSec e Browser C6 nella sandbox."""
    pt_fn = partial(_run_sandbox_suite_dispatch, sb_dir, root, env, timeout_sec, run_sub_fn, sys_mod, time_mod, norm_lane, norm_prof=norm_prof, stripped_holdouts=stripped_holdouts, with_coverage=with_coverage, cov_json_out=cov_json_out, extra_results=extra_results) if run_pytest else None
    if run_ast_guard and sast_report is None and run_sub_fn is _run_job_isolated_subprocess:
        ast_fn = partial(_run_ast_guard_on_sandbox, sb_dir, env, timeout_sec, run_sub_fn, sys_mod, repo_root=root, staging_dir=snap_stg)
        ap_fn = partial(_compute_appsec_probe_if_needed, sb_dir, True, run_pytest, True) if extra_results is not None else None
        ast_guard_res, pytest_res = _run_probes_concurrent_bridge(ast_fn, pt_fn, ap_fn, extra_results)
    else:
        ast_guard_res = _select_sequential_ast_res(sb_dir, root, env, timeout_sec, run_ast_guard, run_sub_fn, sys_mod, norm_lane, snap_stg, sast_report, orig_stg, verify_report_fn)
        pytest_res = pt_fn() if pt_fn is not None else {"executed": False, "passed": True}
        _run_appsec_probe_if_needed(sb_dir, run_ast_guard, run_pytest, extra_results)
    _run_browser_e2e_probe_if_needed(run_browser_e2e, env, root, extra_results)
    return ast_guard_res, pytest_res


def _attach_holdout_verdict(report_payload: Dict[str, Any], holdout_res: Dict[str, Any], verify_holdout: bool) -> None:
    """Allega esito nested e top-level holdout_passed/f_holdout quando verify_holdout e attivo."""
    if not verify_holdout:
        return
    ho_ok = bool(holdout_res.get("passed", False))
    report_payload["holdout_verification"] = holdout_res
    report_payload["holdout_passed"] = ho_ok
    report_payload["f_holdout"] = 0 if ho_ok else 1


def _compute_dast_staging_sha_checked(stg: Path, norm_lane: Optional[str]) -> Tuple[str, bool]:
    excl = norm_lane is None and stg.name == ".staging"
    try:
        return compute_staging_manifest_sha256(stg, exclude_lanes=excl), True
    except (OSError, ValueError):
        return "", False


def _compute_dast_staging_sha(stg: Path, norm_lane: Optional[str]) -> str:
    stg_sha, _ok = _compute_dast_staging_sha_checked(stg, norm_lane)
    return stg_sha


def _sign_dast_report(report_payload: Dict[str, Any], root: Path, stg: Path, norm_lane: Optional[str]) -> None:
    """Calcola la firma HMAC domain='dast' associata a root e staging_manifest_sha256."""
    report_payload["report_signature"] = sign_report_payload("dast", report_payload, root, _compute_dast_staging_sha(stg, norm_lane))["report_signature"]


def _build_dast_cache_ctx(
    root: Path, stg: Path, norm_prof: str, norm_lane: Optional[str], verify_holdout: bool,
    run_ast_guard: bool, run_pytest: bool, timeout_sec: float, no_cache: bool,
    *, with_coverage: bool = False, run_browser_e2e: bool = False, strict_ci: bool = False,
) -> Tuple[str, str, bool]:
    eff_no_cache = bool(no_cache) or bool(verify_holdout) or bool(with_coverage) or bool(run_browser_e2e)
    if eff_no_cache:
        return "", "", True
    stg_sha, hash_ok = _compute_dast_staging_sha_checked(stg, norm_lane)
    if not hash_ok:
        return "", "", True
    tgts_h = hash_sequence([f"ast={bool(run_ast_guard)}", f"pytest={bool(run_pytest)}", f"cov={bool(with_coverage)}", f"browser_e2e={bool(run_browser_e2e)}"])
    args_h = hash_sequence([f"profile={norm_prof}", "holdout=False", f"strict_ci={bool(strict_ci)}", f"timeout={float(timeout_sec):.1f}"])
    key = build_evidence_cache_key(repo_path_hash12(root), norm_lane, stg_sha, "dast_shadow_verify", tgts_h, args_h, profile=norm_prof, prod_tree_fingerprint=compute_prod_tree_fingerprint(root))
    return key, stg_sha, False


def _read_dast_cache(
    root: Path, cache_key: str, stg_sha: str, verify_holdout: bool, eff_no_cache: bool,
    *, lane_id: Optional[str] = None, strict_ci: bool = False,
) -> Optional[Dict[str, Any]]:
    if eff_no_cache or verify_holdout or not cache_key:
        return None
    cached = read_cached_evidence(root, cache_key, command_kind="dast_shadow_verify", staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=verify_holdout, no_cache=eff_no_cache)
    return dict(cached) if (isinstance(cached, dict) and cached.get("passed") is True and cached.get("status") in (("PASS",) if strict_ci else ("PASS", "PASS_WITH_UNVERIFIED"))) else None


def _write_dast_cache(
    root: Path, cache_key: str, stg_sha: str, norm_lane: Optional[str],
    verify_holdout: bool, eff_no_cache: bool, overall_passed: bool, report_payload: Dict[str, Any],
) -> None:
    if eff_no_cache or verify_holdout or not overall_passed or not cache_key:
        return
    write_cached_evidence(root, cache_key, report_payload, command_kind="dast_shadow_verify", staging_manifest_sha256=stg_sha, lane_id=norm_lane, verify_holdout=verify_holdout, no_cache=eff_no_cache)


def _persist_cached_dast_report(
    cached_rep: Dict[str, Any], write_rep_fn: Any, root: Path, stg: Path, norm_lane: Optional[str]
) -> Dict[str, Any]:
    """Persiste il file diagnostico DAST su cache hit preservando la firma HMAC valida."""
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    lane_out = resolve_dast_lane_report_path(diag_dir, norm_lane, repo_root=root)
    raw_rf = str(cached_rep.get("report_file") or "").strip()
    rf_path = Path(raw_rf) if raw_rf else None
    if rf_path is not None and rf_path.parent.resolve() == diag_dir.resolve() and not is_reparse_entry(rf_path) and isinstance(cached_rep.get("report_signature"), dict):
        primary_out = rf_path
    else:
        diag_dir, primary_out, lane_out = _prepare_diagnostic_report_paths(cached_rep, lane_id=norm_lane, repo_root=root)
        _sign_dast_report(cached_rep, root, stg, norm_lane)
    _persist_and_resign_report(cached_rep, write_rep_fn, root, stg, norm_lane, diag_dir, primary_out, lane_out)
    return cached_rep


def _run_shadow_session_body(
    root: Path, stg: Path, norm_prof: str, norm_lane: Optional[str], verify_holdout: bool,
    run_ast_guard: bool, run_pytest: bool, timeout_sec: float,
    sandbox_cls: Any, run_sub_fn: Any, env_fn: Any, sys_mod: Any, time_mod: Any,
    *, sast_report: Optional[Path | str] = None, with_coverage: bool = False,
    cov_json_out: Optional[Path] = None, extra_results: Optional[Dict[str, Any]] = None,
    run_browser_e2e: bool = False, verify_holdouts_fn: Any = None, verify_report_fn: Any = None,
    allow_governance_overlay: bool = False,
) -> Tuple[str, str, List[str], List[str], List[str], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Esegue overlay, holdout check e probe in Shadow Sandbox rilasciando il lease porta."""
    ast_guard_res: Dict[str, Any] = {"executed": False, "passed": True}
    pytest_res: Dict[str, Any] = {"executed": False, "passed": True}
    holdout_res: Dict[str, Any] = {"executed": False, "passed": True}
    holdout_fn = verify_holdouts_fn or verify_sandbox_holdouts
    port_lease_id = f"dast_port_{norm_lane or 'legacy'}_{uuid.uuid4().hex[:8]}"
    try:
        with sandbox_cls() as sb, tempfile.TemporaryDirectory(prefix="nk_dast_hooks_") as hooks_iso_dir, nvme_staging_snapshot_ctx(stg, norm_lane) as snap_stg:
            sb_id, sb_dir_str = sb.sandbox_id, str(sb.sandbox_dir)
            overlay_files, deleted_applied, stripped_holdouts = prepare_staging_overlay(root, snap_stg, sb, norm_prof, lane_id=norm_lane)
            if verify_holdout:
                holdout_kw = {"allow_governance_overlay": True} if allow_governance_overlay else {}
                holdout_res = holdout_fn(root, sb.sandbox_dir, norm_prof, overlay_files, deleted_applied, **holdout_kw)
            if not verify_holdout or bool(holdout_res.get("passed", False)):
                env = _build_shadow_probe_env(env_fn, hooks_iso_dir, sb.sandbox_dir, lane_id=norm_lane, repo_root=root, port_lease_id=port_lease_id)
                ast_guard_res, pytest_res = _execute_sandbox_probes(sb.sandbox_dir, root, env, timeout_sec, run_ast_guard, run_pytest, run_sub_fn, sys_mod, time_mod, norm_lane, snap_stg, norm_prof=norm_prof, stripped_holdouts=stripped_holdouts, sast_report=sast_report, orig_stg=stg, with_coverage=with_coverage, cov_json_out=cov_json_out, extra_results=extra_results, run_browser_e2e=run_browser_e2e, verify_report_fn=verify_report_fn)
    finally:
        release_runtime_lease(port_lease_id)
    return sb_id, sb_dir_str, overlay_files, deleted_applied, stripped_holdouts, ast_guard_res, pytest_res, holdout_res


def _resolve_cov_run_flags(with_coverage: bool, cov_json_out: Optional[Path | str]) -> Tuple[Optional[Path], bool]:
    eff_cov_out = Path(cov_json_out) if cov_json_out is not None else None
    return eff_cov_out, bool(with_coverage or eff_cov_out)


def _is_unverified_sub(sub: Dict[str, Any], *, required: bool = False) -> bool:
    if sub.get("status") in ("UNVERIFIED", "TOOL_MISSING") or sub.get("reason") in ("TOOL_MISSING", "OFFLINE", "0_TARGETS"):
        return True
    return (sub.get("executed") is False and sub.get("passed") is None) or (required and sub.get("executed") is False)


def _merge_probe_unverified(key: str, sub: Any, req: bool, unverified: List[str]) -> bool:
    if not isinstance(sub, dict):
        return True
    if _is_unverified_sub(sub, required=req):
        if key not in unverified:
            unverified.append(key)
        return True
    return bool(sub.get("passed", True))


def _attach_extra_and_compute_overall(
    report_payload: Dict[str, Any], extra_results: Dict[str, Any], ast_guard_res: Dict[str, Any],
    pytest_res: Dict[str, Any], holdout_res: Dict[str, Any], sandbox_cleaned: bool,
    *, run_ast_guard: bool = False, run_pytest: bool = False,
) -> bool:
    extra_ok, unverified = True, list(report_payload.get("unverified_probes") or [])
    _merge_probe_unverified("ast_guard", ast_guard_res, run_ast_guard, unverified)
    _merge_probe_unverified("pytest", pytest_res, run_pytest, unverified)
    for key in ("frontend", "appsec", "browser_e2e"):
        if isinstance(sub := extra_results.get(key), dict):
            report_payload[key] = sub
            extra_ok = _merge_probe_unverified(key, sub, False, unverified) and extra_ok
    if unverified:
        report_payload["unverified_probes"] = unverified
    return (ast_guard_res.get("passed") is not False) and (pytest_res.get("passed") is not False) and bool(holdout_res.get("passed", True)) and extra_ok and sandbox_cleaned


def _apply_tri_state_verdict(report_payload: Dict[str, Any], overall_passed: bool, strict_ci: bool) -> None:
    unverified_list = report_payload.get("unverified_probes") or []
    failed = (not overall_passed) or bool(unverified_list and strict_ci)
    report_payload["status"] = "FAIL" if failed else ("PASS_WITH_UNVERIFIED" if unverified_list else "PASS")
    report_payload["passed"] = not failed
    if strict_ci:
        report_payload["strict_ci"] = True


def run_staging_shadow_verification(
    repo_root: Path | str, staging_dir: Optional[Path | str] = None, timeout_sec: float = 120.0,
    run_pytest: bool = True, run_ast_guard: bool = True, profile: str = "builder",
    verify_holdout: bool = False, *, lane_id: Optional[str] = None, no_cache: bool = False,
    sast_report: Optional[Path | str] = None, with_coverage: bool = False, cov_json_out: Optional[Path | str] = None,
    run_browser_e2e: bool = False, verify_holdouts_fn: Any = None, verify_report_fn: Any = None,
    allow_governance_overlay: bool = False, strict_ci: bool = False,
) -> Dict[str, Any]:
    """Copia il progetto in Shadow Sandbox, sovrappone .staging/[lanes/<id>/] ed esegue AST Guard, pytest, FE, AppSec, Browser C6 e holdout."""
    time_mod, sys_mod = _facade_attr("time", time), _facade_attr("sys", sys)
    sandbox_cls, run_sub_fn = _facade_attr("ShadowSandbox", ShadowSandbox), _facade_attr("_run_job_isolated_subprocess", _run_job_isolated_subprocess)
    write_rep_fn, env_fn = _facade_attr("write_atomic_dast_report", write_atomic_dast_report), _facade_attr("_build_sanitized_sandbox_env", _build_sanitized_sandbox_env)
    t0, root, norm_prof = time_mod.perf_counter(), Path(repo_root).resolve(), profile.strip().lower()
    if not root.exists():
        return {"status": "FAIL", "passed": False, "repo_root": str(root), "error": f"Root directory non trovata: {root}", "duration_sec": 0.0}
    if verify_holdout and norm_prof != "evaluator":
        return _reject_invalid_holdout_profile(root, norm_prof, t0, time_mod, verify_holdouts_fn=verify_holdouts_fn)
    stg, norm_lane = resolve_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    eff_cov_out, eff_with_cov = _resolve_cov_run_flags(with_coverage, cov_json_out)
    cache_key, stg_sha, eff_no_cache = _build_dast_cache_ctx(root, stg, norm_prof, norm_lane, verify_holdout, run_ast_guard, run_pytest, timeout_sec, no_cache, with_coverage=eff_with_cov, run_browser_e2e=run_browser_e2e, strict_ci=strict_ci)
    if (cached_rep := _read_dast_cache(root, cache_key, stg_sha, verify_holdout, eff_no_cache, lane_id=norm_lane, strict_ci=strict_ci)) is not None:
        return _persist_cached_dast_report(cached_rep, write_rep_fn, root, stg, norm_lane)
    extra_results: Dict[str, Any] = {}
    sb_id, sb_dir_str, overlay_files, deleted_applied, stripped_holdouts, ast_guard_res, pytest_res, holdout_res = _run_shadow_session_body(root, stg, norm_prof, norm_lane, verify_holdout, run_ast_guard, run_pytest, timeout_sec, sandbox_cls, run_sub_fn, env_fn, sys_mod, time_mod, sast_report=sast_report, with_coverage=eff_with_cov, cov_json_out=eff_cov_out, extra_results=extra_results, run_browser_e2e=run_browser_e2e, verify_holdouts_fn=verify_holdouts_fn, verify_report_fn=verify_report_fn, allow_governance_overlay=allow_governance_overlay)
    sandbox_cleaned = not Path(sb_dir_str).exists()
    report_payload: Dict[str, Any] = {"status": "PASS", "passed": True, "is_dry_run": False, "profile": norm_prof, "lane_id": norm_lane, "sandbox_id": sb_id, "sandbox_dir": sb_dir_str, "sandbox_cleaned": sandbox_cleaned, "repo_root": str(root), "staging_dir": str(stg), "overlay_files_count": len(overlay_files), "overlay_files": overlay_files, "deleted_files": deleted_applied, "stripped_holdouts": stripped_holdouts, "ast_guard": ast_guard_res, "pytest": pytest_res, "duration_sec": round(time_mod.perf_counter() - t0, 4)}
    overall_passed = _attach_extra_and_compute_overall(report_payload, extra_results, ast_guard_res, pytest_res, holdout_res, sandbox_cleaned, run_ast_guard=run_ast_guard, run_pytest=run_pytest)
    _apply_tri_state_verdict(report_payload, overall_passed, strict_ci)
    _attach_holdout_verdict(report_payload, holdout_res, verify_holdout)
    if not report_payload["passed"]:
        _attach_failure_tails(report_payload, ast_guard_res, pytest_res, holdout_res, extra_results=extra_results)
    diag_dir, primary_out, lane_out = _prepare_diagnostic_report_paths(report_payload, lane_id=norm_lane, repo_root=root)
    _sign_dast_report(report_payload, root, stg, norm_lane)
    _persist_and_resign_report(report_payload, write_rep_fn, root, stg, norm_lane, diag_dir, primary_out, lane_out)
    _write_dast_cache(root, cache_key, stg_sha, norm_lane, verify_holdout, eff_no_cache, report_payload["status"] in (("PASS",) if strict_ci else ("PASS", "PASS_WITH_UNVERIFIED")), report_payload)
    return report_payload
