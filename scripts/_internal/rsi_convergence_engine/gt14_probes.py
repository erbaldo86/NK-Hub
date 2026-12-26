# [ROLE]: GT-14 probes compatibility facade, benchmark suite entrypoint, and bundle emitter.
"""
Sonde individuali GT-14 (AST, DAST con verify_holdout=True, Quality Baseline), cache sonde e bundle.
"""

from __future__ import annotations

import inspect
from pathlib import Path
import subprocess
import time
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Union

from _internal.nk_common.io import atomic_write_text, is_lane_container_entry
from _internal.nk_common.isolated_test_runner import (
    _kill_detached_tree,
    is_temp_workspace,
    mirror_workspace_to_nvme,
    safe_rmtree,
    win32_detached_flags,
)
from _internal.nk_common.paths import resolve_staging_dir
from _internal.rsi_convergence_engine.gt14_bundle_builder import (
    BundleDiffMutContext,
    BundleEmissionInput,
    BundleVerifyRequest,
    _audit_external_dast_probe,
    _auto_resolve_bundle_diff_and_mut,
    _build_bundle_mutation_specs,
    _build_dast_test_report,
    _collect_ast_guard_targets,
    _collect_bundle_verify_kwargs,
    _collect_overlay_test_files,
    _collect_staged_py_files,
    _count_live_overlay_skills,
    _exec_dast_overlay_uncached,
    _extract_bench_live_fields,
    _extract_probe_live_metrics,
    _invoke_rsi_verify_for_bundle,
    _is_valid_staged_py,
    _pick_effective_dast_report,
    _pick_probe_num,
    _run_ast_guard_probe,
    _run_bundle_mutation_audit,
    _run_dast_probe,
    _run_quality_baseline_probe,
    assemble_and_write_gt14_bundle,
    run_registry_and_preflight_probes,
)
from _internal.rsi_convergence_engine.gt14_pytest_probes import (
    _ORIG_SUBPROCESS_RUN,
    _STDLIB_DEVNULL,
    _STDLIB_SUBPROCESS,
    BenchmarkExecContext,
    BenchmarkSuiteRequest,
    _append_fail_hint,
    _attach_cov_if_enabled,
    _build_nvme_mirror_kwargs,
    _build_pytest_outcome,
    _build_rsi_pytest_env,
    _collect_pytest_targets,
    _execute_prepared_benchmark,
    _extract_cov_totals_simple,
    _extract_fail_hint,
    _format_parsed_pytest_outcome,
    _load_probe_module,
    _map_mirror_target,
    _normalize_mirror_rel_targets,
    _pick_subprocess_mod,
    _prepare_pytest_execution,
    _resolve_benchmark_suite_path,
    _resolve_tests_subdir,
    _run_rsi_parallel_nvme,
    _run_single_proc_pytest,
    run_benchmark_suite_core,
)
from _internal.rsi_convergence_engine.profiles import (
    build_gt14_raw_bundle,
    build_lane_optional_kwargs,
    collect_lane_script_dirs,
    instantiate_with_lane,
    is_active_staged_py,
    resolve_audit_staging_dir,
    resolve_gt14_bundle_path,
    resolve_staging_with_excl,
)
from _internal.rsi_convergence_engine.report_sanitizers import (
    audit_dast_report_payload,
    cached_bundle_test_measure,
    cached_dast_overlay_probe,
)


def _format_qbm_as_test_report(live: Dict[str, Any]) -> Dict[str, Any]:
    """Converte l'output Schema v2 di measure_live_pytest_metrics in test_report RSI."""
    t_pass = int(live.get("unit_tests_passed", 0))
    t_fail = int(live.get("failed_tests", 0))
    t_skip = int(live.get("tests_skipped", 0))
    t_tot = int(live.get("unit_tests_total", 0))
    t_xfail = int(live.get("tests_xfailed", live.get("xfailed_count", live.get("xfailed", 0))))
    t_desel = int(
        live.get("tests_deselected", live.get("deselected_count", live.get("deselected", 0)))
    )
    all_ok = t_fail == 0 and t_skip == 0 and t_xfail == 0 and t_desel == 0 and t_pass == t_tot
    rep: Dict[str, Any] = {
        "status": "PASS" if all_ok else "FAIL",
        "tests_passed": t_pass,
        "tests_failed": t_fail,
        "tests_skipped": t_skip,
        "xfailed_count": t_xfail,
        "deselected_count": t_desel,
        "tests_total": t_tot,
    }
    if live.get("pytest_duration_s") is not None:
        rep["duration_s"] = live["pytest_duration_s"]
    cov_keys = (
        "pytest_coverage_duration_s",
        "diff_branch_coverage_pct",
        "statement_coverage_pct",
        "true_branch_coverage_pct",
        "combined_coverage_pct",
    )
    for cov_k in cov_keys:
        if live.get(cov_k) is not None:
            rep[cov_k] = live[cov_k]
    return rep


def _has_cov_metrics(report: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(report, dict):
        return False
    has_br = (
        report.get("true_branch_coverage_pct") is not None
        or report.get("branch_coverage_pct") is not None
    )
    has_st = (
        report.get("statement_coverage_pct") is not None
        or report.get("combined_coverage_pct") is not None
    )
    return has_br and has_st


def _needs_live_cov_measure(
    strict_verify: bool, dast_test_report: Optional[Dict[str, Any]]
) -> bool:
    has_cov = _has_cov_metrics(dast_test_report)
    return (strict_verify and (dast_test_report is None or not has_cov)) or (
        dast_test_report is not None and not has_cov
    )


def _supports_no_cache_kwarg(fn: Callable[..., Any]) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "no_cache" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _invoke_qbm_live_measure(
    root: Path, load_probe_fn: Callable[..., Any], lane_id: Optional[str], *, no_cache: bool = False
) -> Any:
    try:
        qbm_kw = build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id)
        qbm_mod = load_probe_fn(root, "quality_baseline_manager", **qbm_kw)
        measure_fn = getattr(qbm_mod, "measure_live_pytest_metrics", None)
        if not callable(measure_fn):
            return None
        base_kw: Dict[str, Any] = {"workspace_root": root, "with_coverage": True}
        if _supports_no_cache_kwarg(measure_fn):
            base_kw["no_cache"] = bool(no_cache)
        return measure_fn(**build_lane_optional_kwargs(measure_fn, base_kw, lane_id=lane_id))
    except (OSError, ImportError, AttributeError, ValueError):
        return None


def _measure_strict_bundle_test_report(
    root: Path,
    strict_verify: bool,
    dast_test_report: Optional[Dict[str, Any]],
    load_probe_fn: Callable[..., Any],
    lane_id: Optional[str] = None,
    *,
    stg_dir: Optional[Path] = None,
    excl_lanes: Optional[bool] = None,
    verify_holdout: bool = True,
) -> Optional[Dict[str, Any]]:
    """Misura pytest NVMe sharded + branch coverage con bypass su verify_holdout/strict_verify."""
    return cached_bundle_test_measure(
        root,
        stg_dir if stg_dir is not None else (root / ".staging"),
        excl_lanes,
        strict_verify,
        dast_test_report,
        _needs_live_cov_measure,
        _invoke_qbm_live_measure,
        _format_qbm_as_test_report,
        load_probe_fn,
        is_temp_ws=is_temp_workspace(root),
        lane_id=lane_id,
        verify_holdout=bool(verify_holdout),
        no_cache=bool(strict_verify),
    )


def run_benchmark_suite_impl(
    engine: Any,
    benchmark_suite: Path | str,
    root_dir: Optional[Path] = None,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    *,
    with_coverage: bool = False,
) -> Dict[str, Any]:
    """Esegue pytest reale isolato (-B, NVMe) mantenendo tests_skipped separato da tests_failed."""
    req = BenchmarkSuiteRequest(
        engine=engine,
        benchmark_suite=benchmark_suite,
        root_dir=root_dir,
        lane_id=lane_id,
        staging_dir=staging_dir,
        with_coverage=with_coverage,
        kill_tree_fn=_kill_detached_tree,
        subprocess_mod=subprocess,
    )
    return run_benchmark_suite_core(req)


def _invoke_rsi_verify_hook(
    custom_rsi_fn: Optional[Any], req: BundleVerifyRequest
) -> Dict[str, Any]:
    if custom_rsi_fn is None:
        return _invoke_rsi_verify_for_bundle(req)
    return custom_rsi_fn(
        req.engine,
        req.root,
        req.strict_verify,
        req.dast_test_report,
        req.dast_report,
        req.mutation_report,
        req.allowed_files,
        req.scan_prod_frontend,
        diff_aware=req.diff_aware,
        profile=req.profile,
        lane_id=req.lane_id,
    )


def emit_gt14_bundle_impl(
    engine: Any,
    workspace_root: Optional[Union[str, Path]] = None,
    with_dast: bool = False,
    strict_verify: bool = False,
    output_path: Optional[Union[str, Path]] = None,
    mutation_report: Optional[Any] = None,
    dast_report: Optional[Union[str, Path]] = None,
    allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False,
    diff_aware: bool = False,
    profile: Optional[str] = None,
    lane_id: Optional[str] = None,
    *,
    probe_hooks: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Esegue in-process le sonde GT-14 (6 -> 1) e salva atomicamente il bundle JSON."""
    t0 = time.perf_counter()
    root = Path(workspace_root).resolve() if workspace_root else engine.workspace_root
    hk = probe_hooks or {}
    load_fn = hk.get("load_probe", _load_probe_module)
    ast_fn = hk.get("ast_guard", _run_ast_guard_probe)
    dast_fn = hk.get("dast", _run_dast_probe)
    qbm_fn = hk.get("quality_baseline", _run_quality_baseline_probe)
    custom_rsi_fn = hk.get("rsi_verify")
    stg_dir, norm_lane, excl_lanes = resolve_staging_with_excl(root, lane_id=lane_id)
    probes = run_registry_and_preflight_probes(root, stg_dir, norm_lane, load_fn)
    probes["ast_guard"] = ast_fn(root, stg_dir, load_fn, lane_id=norm_lane, excl_lanes=excl_lanes)
    dast_res, dast_test_report = dast_fn(
        root,
        stg_dir,
        bool(with_dast),
        load_fn,
        dast_report=dast_report,
        lane_id=norm_lane,
        strict_verify=bool(strict_verify),
    )
    probes["dast_overlay"] = dast_res
    dast_test_report = _measure_strict_bundle_test_report(
        root,
        bool(strict_verify),
        dast_test_report,
        load_fn,
        lane_id=norm_lane,
        stg_dir=stg_dir,
        excl_lanes=excl_lanes,
        verify_holdout=True,
    )
    eff_dast = _pick_effective_dast_report(bool(with_dast), dast_res, dast_report)
    diff_ctx = BundleDiffMutContext(
        root=root,
        stg_dir=stg_dir,
        excl_lanes=excl_lanes,
        strict_verify=bool(strict_verify),
        diff_aware=bool(diff_aware),
        allowed_files=allowed_files,
        mutation_report=mutation_report,
        load_probe_fn=load_fn,
        lane_id=norm_lane,
    )
    eff_diff, eff_mut = _auto_resolve_bundle_diff_and_mut(diff_ctx)
    verify_req = BundleVerifyRequest(
        engine=engine,
        root=root,
        strict_verify=bool(strict_verify),
        dast_test_report=dast_test_report,
        dast_report=eff_dast,
        mutation_report=eff_mut,
        allowed_files=allowed_files,
        scan_prod_frontend=scan_prod_frontend,
        diff_aware=eff_diff,
        profile=profile,
        lane_id=norm_lane,
    )
    try:
        probes["rsi_verify"] = _invoke_rsi_verify_hook(custom_rsi_fn, verify_req)
    except Exception as exc:
        probes["rsi_verify"] = {
            "passed": False,
            "status": "ERROR",
            "violations": [f"rsi_verify error: {exc}"],
        }
    probes["quality_baseline"] = qbm_fn(
        root,
        stg_dir,
        probes,
        dast_test_report,
        load_fn,
        strict_verify=bool(strict_verify),
        lane_id=norm_lane,
    )
    emission = BundleEmissionInput(
        root=root,
        norm_lane=norm_lane,
        output_path=output_path,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        probes=probes,
        dast_res=dast_res,
        with_dast=bool(with_dast),
        strict_verify=bool(strict_verify),
    )
    return assemble_and_write_gt14_bundle(emission)


__all__ = [
    "BenchmarkExecContext",
    "BenchmarkSuiteRequest",
    "BundleDiffMutContext",
    "BundleEmissionInput",
    "BundleVerifyRequest",
    "_ORIG_SUBPROCESS_RUN",
    "_STDLIB_DEVNULL",
    "_STDLIB_SUBPROCESS",
    "_append_fail_hint",
    "_attach_cov_if_enabled",
    "_audit_external_dast_probe",
    "_auto_resolve_bundle_diff_and_mut",
    "_build_bundle_mutation_specs",
    "_build_dast_test_report",
    "_build_nvme_mirror_kwargs",
    "_build_pytest_outcome",
    "_build_rsi_pytest_env",
    "_collect_ast_guard_targets",
    "_collect_bundle_verify_kwargs",
    "_collect_overlay_test_files",
    "_collect_pytest_targets",
    "_collect_staged_py_files",
    "_count_live_overlay_skills",
    "_exec_dast_overlay_uncached",
    "_execute_prepared_benchmark",
    "_extract_bench_live_fields",
    "_extract_cov_totals_simple",
    "_extract_fail_hint",
    "_extract_probe_live_metrics",
    "_format_parsed_pytest_outcome",
    "_format_qbm_as_test_report",
    "_has_cov_metrics",
    "_invoke_qbm_live_measure",
    "_invoke_rsi_verify_for_bundle",
    "_is_valid_staged_py",
    "_kill_detached_tree",
    "_load_probe_module",
    "_map_mirror_target",
    "_measure_strict_bundle_test_report",
    "_needs_live_cov_measure",
    "_normalize_mirror_rel_targets",
    "_pick_effective_dast_report",
    "_pick_probe_num",
    "_pick_subprocess_mod",
    "_prepare_pytest_execution",
    "_resolve_benchmark_suite_path",
    "_resolve_tests_subdir",
    "_run_ast_guard_probe",
    "_run_bundle_mutation_audit",
    "_run_dast_probe",
    "_run_quality_baseline_probe",
    "_run_rsi_parallel_nvme",
    "_run_single_proc_pytest",
    "_supports_no_cache_kwarg",
    "assemble_and_write_gt14_bundle",
    "atomic_write_text",
    "audit_dast_report_payload",
    "build_gt14_raw_bundle",
    "build_lane_optional_kwargs",
    "cached_bundle_test_measure",
    "cached_dast_overlay_probe",
    "collect_lane_script_dirs",
    "emit_gt14_bundle_impl",
    "instantiate_with_lane",
    "is_active_staged_py",
    "is_lane_container_entry",
    "is_temp_workspace",
    "mirror_workspace_to_nvme",
    "resolve_audit_staging_dir",
    "resolve_gt14_bundle_path",
    "resolve_staging_dir",
    "resolve_staging_with_excl",
    "run_benchmark_suite_core",
    "run_benchmark_suite_impl",
    "run_registry_and_preflight_probes",
    "safe_rmtree",
    "win32_detached_flags",
]
