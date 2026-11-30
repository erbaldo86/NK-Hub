# -*- coding: utf-8 -*-
"""Sonde individuali GT-14 (AST, DAST con verify_holdout=True, Quality Baseline) e bundle."""

from __future__ import annotations

import inspect, json, time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple, Union

from _internal.nk_common.epistemic_firewall_rules import strip_l3_persuasive_narrative
from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.isolated_test_runner import is_temp_workspace
from _internal.nk_common.lane_paths import is_lane_container_entry, resolve_staging_dir  # noqa: F401
from _internal.rsi_convergence_engine.ecosystem_verify import verify_ecosystem_impl
from _internal.rsi_convergence_engine.gt14_probe_runners import (  # noqa: F401
    _audit_external_dast_probe,
    _build_bundle_mutation_specs,
    _build_dast_test_report,
    _collect_ast_guard_targets,
    _collect_staged_py_files,
    _count_live_overlay_skills,
    _exec_dast_overlay_uncached,
    _extract_bench_live_fields,
    _extract_probe_live_metrics,
    _format_qbm_as_test_report,
    _has_cov_metrics,
    _invoke_qbm_live_measure,
    _is_valid_staged_py,
    _load_probe_module,
    _measure_strict_bundle_test_report,
    _needs_live_cov_measure,
    _pick_probe_num,
    _run_ast_guard_probe,
    _run_bundle_mutation_audit,
    _run_dast_probe,
    _run_quality_baseline_probe,
    _supports_no_cache_kwarg,
)
from _internal.rsi_convergence_engine.lane_audit_helpers import (  # noqa: F401
    build_gt14_raw_bundle,
    build_lane_optional_kwargs,
    collect_lane_script_dirs,
    instantiate_with_lane,
    is_active_staged_py,
    resolve_audit_staging_dir,
    resolve_gt14_bundle_path,
    resolve_staging_with_excl,
)
from _internal.rsi_convergence_engine.probe_cache_helpers import (  # noqa: F401
    cached_bundle_test_measure,
    cached_dast_overlay_probe,
)
from _internal.rsi_convergence_engine.vibe_report_helpers import (  # noqa: F401
    audit_dast_report_payload,
)


def _collect_bundle_verify_kwargs(
    root: Path, strict_verify: bool, dast_test_report: Optional[Dict[str, Any]], dast_report: Optional[Union[str, Path]], mutation_report: Optional[Any],
    allowed_files: Optional[Union[str, Sequence[str]]], scan_prod_frontend: bool, diff_aware: bool, profile: Optional[str], lane_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], bool]:
    v_kwargs: Dict[str, Any] = {"root_dir": root, "run_pytest": bool(strict_verify and dast_test_report is None), "strict_verify": bool(strict_verify), "test_report": dast_test_report}
    for opt_k, opt_v in (("dast_report", dast_report), ("mutation_report", mutation_report), ("allowed_files", allowed_files), ("scan_prod_frontend", True if scan_prod_frontend else None), ("diff_aware", True if diff_aware else None), ("profile", profile), ("lane_id", lane_id)):
        if opt_v is not None:
            v_kwargs[opt_k] = opt_v
    return v_kwargs, any(k in v_kwargs for k in ("allowed_files", "scan_prod_frontend", "diff_aware", "profile", "lane_id"))


def _invoke_rsi_verify_for_bundle(
    engine: Any, root: Path, strict_verify: bool, dast_test_report: Optional[Dict[str, Any]], dast_report: Optional[Union[str, Path]], mutation_report: Optional[Any],
    allowed_files: Optional[Union[str, Sequence[str]]], scan_prod_frontend: bool, diff_aware: bool = False, profile: Optional[str] = None, lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Invoca engine.verify_ecosystem o verify_ecosystem_impl propagando i report e flag opzionali."""
    v_kwargs, has_ext = _collect_bundle_verify_kwargs(root, strict_verify, dast_test_report, dast_report, mutation_report, allowed_files, scan_prod_frontend, diff_aware, profile, lane_id=lane_id)
    if not has_ext:
        return engine.verify_ecosystem(**v_kwargs)
    try:
        v_params = inspect.signature(engine.verify_ecosystem).parameters
    except (TypeError, ValueError):
        v_params = {}
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in v_params.values())
    if has_kw or all(k in v_params for k in ("allowed_files", "scan_prod_frontend", "diff_aware", "profile", "lane_id") if k in v_kwargs):
        return engine.verify_ecosystem(**v_kwargs)
    return verify_ecosystem_impl(engine, **v_kwargs)


def _auto_resolve_bundle_diff_and_mut(
    root: Path, stg_dir: Path, excl_lanes: bool, strict_verify: bool, diff_aware: bool,
    allowed_files: Optional[Union[str, Sequence[str]]], mutation_report: Optional[Any], load_probe_fn: Callable[..., Any], lane_id: Optional[str],
) -> Tuple[bool, Optional[Any]]:
    """Risolve diff_aware e auto-misura mutation su staging .py se --mutation-report e omesso."""
    if not strict_verify or mutation_report is not None:
        return bool(diff_aware), mutation_report
    staged_py = _collect_staged_py_files(stg_dir, excl_lanes)
    if not staged_py and allowed_files is None:
        return True, mutation_report
    if staged_py and not is_temp_workspace(root) and (auto_mut := _run_bundle_mutation_audit(root, stg_dir, staged_py, load_probe_fn, lane_id)) is not None:
        return bool(diff_aware), auto_mut
    return bool(diff_aware), mutation_report


def _pick_effective_dast_report(with_dast: bool, dast_res: Any, dast_report: Optional[Union[str, Path]]) -> Optional[Any]:
    return dast_report if dast_report is not None else (dast_res if (with_dast and isinstance(dast_res, dict) and (not dast_res.get("skipped") or not dast_res.get("passed", True))) else None)


def emit_gt14_bundle_impl(
    engine: Any, workspace_root: Optional[Union[str, Path]] = None, with_dast: bool = False,
    strict_verify: bool = False, output_path: Optional[Union[str, Path]] = None, mutation_report: Optional[Any] = None,
    dast_report: Optional[Union[str, Path]] = None, allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False, diff_aware: bool = False, profile: Optional[str] = None, lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Esegue in-process le sonde GT-14 (6 -> 1) e salva atomicamente il bundle JSON."""
    t0, root = time.perf_counter(), (Path(workspace_root).resolve() if workspace_root else engine.workspace_root)
    stg_dir, norm_lane, excl_lanes = resolve_staging_with_excl(root, lane_id=lane_id)
    probes: Dict[str, Any] = {}
    try:
        nri_cls = _load_probe_module(root, "nk_registry_indexer", lane_id=norm_lane).NKRegistryIndexer
        probes["registry_verify"] = instantiate_with_lane(nri_cls, root, lane_id=norm_lane, staging_dir=stg_dir).verify()
    except Exception as exc:
        probes["registry_verify"] = {"passed": False, "status": "ERROR", "issues": [f"registry_verify error: {exc}"]}
    try:
        pf_cls = _load_probe_module(root, "preflight_health_check", lane_id=norm_lane).PreflightHealthChecker
        pf_res = instantiate_with_lane(pf_cls, root, lane_id=norm_lane, staging_dir=stg_dir).run_full_check(auto_fix=False)
        probes["preflight_check"] = {**dict(pf_res), "passed": bool(pf_res.get("status") not in ("CRITICAL_FAIL", "FAIL") and not pf_res.get("issues_detected"))}
    except Exception as exc:
        probes["preflight_check"] = {"passed": False, "status": "ERROR", "issues_detected": [f"preflight_check error: {exc}"]}
    probes["ast_guard"] = _run_ast_guard_probe(root, stg_dir, _load_probe_module, lane_id=norm_lane, excl_lanes=excl_lanes)
    dast_res, dast_test_report = _run_dast_probe(root, stg_dir, bool(with_dast), _load_probe_module, dast_report=dast_report, lane_id=norm_lane, strict_verify=bool(strict_verify))
    probes["dast_overlay"] = dast_res
    dast_test_report = _measure_strict_bundle_test_report(
        root, bool(strict_verify), dast_test_report, _load_probe_module,
        lane_id=norm_lane, stg_dir=stg_dir, excl_lanes=excl_lanes, verify_holdout=True,
    )
    eff_dast = _pick_effective_dast_report(bool(with_dast), dast_res, dast_report)
    eff_diff, eff_mut = _auto_resolve_bundle_diff_and_mut(root, stg_dir, excl_lanes, bool(strict_verify), bool(diff_aware), allowed_files, mutation_report, _load_probe_module, norm_lane)
    try:
        probes["rsi_verify"] = _invoke_rsi_verify_for_bundle(engine, root, bool(strict_verify), dast_test_report, eff_dast, eff_mut, allowed_files, scan_prod_frontend, diff_aware=eff_diff, profile=profile, lane_id=norm_lane)
    except Exception as exc:
        probes["rsi_verify"] = {"passed": False, "status": "ERROR", "violations": [f"rsi_verify error: {exc}"]}
    probes["quality_baseline"] = _run_quality_baseline_probe(root, stg_dir, probes, dast_test_report, _load_probe_module, strict_verify=bool(strict_verify), lane_id=norm_lane)
    target_out = Path(output_path).resolve() if output_path is not None else resolve_gt14_bundle_path(root, lane_id=norm_lane)
    raw_bundle = build_gt14_raw_bundle(root, norm_lane, target_out, round((time.perf_counter() - t0) * 1000.0, 2), probes, dast_res, bool(with_dast), bool(strict_verify))
    bundle_payload = strip_l3_persuasive_narrative(raw_bundle)
    ok_w, err_w = atomic_write_text(target_out, json.dumps(bundle_payload, indent=2, ensure_ascii=False))
    if not ok_w:
        raise OSError(f"Impossibile scrivere il bundle GT-14 {target_out}: {err_w}")
    return bundle_payload


run_gt14_verification_bundle = emit_gt14_bundle_impl
