# -*- coding: utf-8 -*-
"""Verifica ecosistema Guardia G6 con Overlay Union, Q_v2(S_k) e gate SAST/DAST/Mutation."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.lane_lease_probe import is_active_2pc_dot_tmp  # noqa: F401
from _internal.nk_common.report_signing import resolve_report_signing_hmac_key_path, sign_report_payload  # noqa: F401
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256  # noqa: F401
from _internal.rsi_convergence_engine.constants import RSIDefectVector, RSIIterationRecord
from _internal.rsi_convergence_engine.eco_audits import (
    audit_gt14_governance_impl as _audit_gt14_governance,
    audit_markdown_docs_impl as _audit_markdown_docs,
    audit_quality_and_frontend_impl as _audit_quality_and_frontend,
    audit_twin_manifest_parity_impl as _audit_twin_manifest_parity,
    report_is_dry_run_impl as _report_is_dry_run,
)
from _internal.rsi_convergence_engine.ecosystem_gates_ext import (
    audit_builder_ecosystem_gates_ext as _audit_builder_ecosystem_gates,
    build_q_v2_kwargs_ext,  # noqa: F401
    evaluate_holdout_gate_ext,
    extract_bench_signals_ext,  # noqa: F401
    finalize_ecosystem_verify_ext,
    has_python_diff_signal_ext,  # noqa: F401
)
from _internal.rsi_convergence_engine.ecosystem_verify_helpers import (  # noqa: F401
    _apply_external_sast_report,
    _attach_rsi_report_signature,
    _audit_agents_md_budget,
    _audit_sast_and_telemetry,
    _build_builder_gate_kwargs,
    _build_sast_report_kwargs,
    _call_scan_sast_compat,
    _collect_overlay_rule_names,
    _compute_ecosystem_q_v2,
    _compute_overlay_staging_sha,
    _resolve_agents_rule_files,
    _resolve_canonical_profile,
    _resolve_ecosystem_status_and_pass,
    _scan_dirty_orphans,
)
from _internal.rsi_convergence_engine.lane_audit_helpers import build_lane_optional_kwargs, resolve_audit_staging_dir  # noqa: F401
from _internal.rsi_convergence_engine.profiles import RSIProfileRegistry, compute_fitness_v2, verify_ste100_compliance  # noqa: F401
from _internal.rsi_convergence_engine.sast_scanner import audit_tas_reports_impl
from _internal.rsi_convergence_engine.vibe_report_helpers import (
    audit_dast_report_payload,  # noqa: F401
    audit_mutation_report_payload,  # noqa: F401
    audit_sast_report_payload,  # noqa: F401
    evaluate_benchmark_suite_gate,
)


def _resolve_eval_root_and_flag(
    engine: Any, root_dir: Optional[Union[Path, bool]], run_pytest: bool,
) -> Tuple[bool, Path]:
    """Risolve flag pytest e workspace root compatibile con invocazione legacy bool."""
    if isinstance(root_dir, bool):
        return (bool(root_dir or run_pytest), engine.workspace_root)
    return (bool(run_pytest), Path(root_dir).resolve() if root_dir is not None else engine.workspace_root)


def verify_ecosystem_impl(
    engine: Any, root_dir: Optional[Path] = None, run_pytest: bool = False,
    profile: str = "code_rsi", benchmark_suite: Optional[str] = None,
    sast_report: Optional[Path | str] = None, strict_verify: bool = False,
    persist_telemetry: bool = False, test_report: Optional[Dict[str, Any]] = None,
    dast_report: Optional[Path | str] = None, mutation_report: Optional[Any] = None,
    allowed_files: Optional[Union[str, Sequence[str]]] = None, scan_prod_frontend: bool = False,
    coverage_report: Optional[Path | str] = None, strict_profile: bool = False,
    diff_aware: bool = False, allow_injected_test_report: bool = True,
    strict_unmeasured_gate: bool = False,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, with_coverage: bool = False,
) -> Dict[str, Any]:
    """Esegue la verifica completa Guardia G6 sull'ecosistema con Overlay Union e Q_v2."""
    should_run_pytest, root = _resolve_eval_root_and_flag(engine, root_dir, run_pytest)

    canonical_profile = _resolve_canonical_profile(profile, strict_profile)
    violations, checks, verified_files, unmeasured_components = [], {}, [], []
    measured_components: List[str] = ["skills_and_markdown", "cli_flags_cove", "telemetry_chain", "sast_and_mojibake", "workspace_clean_hygiene"]

    _audit_agents_md_budget(engine, root, verified_files, measured_components, checks, violations, lane_id=lane_id, staging_dir=staging_dir)
    md_kw = build_lane_optional_kwargs(_audit_markdown_docs, {}, lane_id=lane_id, staging_dir=staging_dir)
    md_chk = _audit_markdown_docs(engine, root, canonical_profile, verified_files, violations, **md_kw)
    checks["skills_and_markdown"], broken_links = md_chk, md_chk["broken_links"]
    ste100_warnings = list(checks.get("agents_md", {}).get("ste100_warnings", [])) + list(md_chk.get("ste100_warnings", []))

    cove_kw = build_lane_optional_kwargs(engine.verify_cli_flags_cove, {}, lane_id=lane_id, staging_dir=staging_dir)
    cove_res = engine.verify_cli_flags_cove(root, **cove_kw)
    checks["cli_flags_cove"] = cove_res
    violations.extend(f"Flag CLI non valido: {inv}" for inv in cove_res["invalid_flags"])

    chain_ok, sast_mojibake = _audit_sast_and_telemetry(
        engine, root, sast_report, dast_report, test_report, verified_files, unmeasured_components, checks, violations,
        lane_id=lane_id, staging_dir=staging_dir, strict_verify=strict_verify,
    )
    tas_kw = build_lane_optional_kwargs(audit_tas_reports_impl, {}, lane_id=lane_id, staging_dir=staging_dir)
    hallucinated_refs_count, tas_chk = audit_tas_reports_impl(engine, root, verified_files, violations, **tas_kw)
    checks["tas_report_grounding"] = tas_chk
    gt14_kw = build_lane_optional_kwargs(_audit_gt14_governance, {}, lane_id=lane_id, staging_dir=staging_dir)
    gt14_issues, gt14_chk = _audit_gt14_governance(root, measured_components, violations, **gt14_kw)
    checks["gt14_crit01_governance"] = gt14_chk

    builder_kw = _build_builder_gate_kwargs(lane_id, staging_dir, strict_verify)
    builder_defects = _audit_builder_ecosystem_gates(
        root, mutation_report, measured_components, unmeasured_components, checks, violations,
        allowed_files=allowed_files, scan_prod_frontend=scan_prod_frontend,
        dast_report=dast_report, coverage_report=coverage_report, profile=canonical_profile,
        **builder_kw,
    )
    f_holdout = evaluate_holdout_gate_ext(
        engine, root, strict_verify, checks.get("dast_report"), checks, violations, lane_id=lane_id, staging_dir=staging_dir
    )
    dirty_orphans = _scan_dirty_orphans(root)
    checks["workspace_clean_hygiene"] = {"passed": not dirty_orphans, "dirty_files": dirty_orphans}
    if dirty_orphans:
        violations.append(f"File temporanei/orfani rilevati nel workspace: {dirty_orphans}")

    bench_failed, bench_passed, bench_total = evaluate_benchmark_suite_gate(
        engine=engine, root=root, test_report=test_report, benchmark_suite=benchmark_suite,
        should_run_pytest=should_run_pytest, strict_verify=strict_verify, measured_components=measured_components,
        unmeasured_components=unmeasured_components, checks=checks, violations=violations,
        allow_injected_in_strict=allow_injected_test_report, lane_id=lane_id, staging_dir=staging_dir, with_coverage=with_coverage,
    )
    ste100_drift = len(ste100_warnings) if strict_verify else 0
    if ste100_drift > 0:
        violations.extend(ste100_warnings)

    defects = RSIDefectVector(
        sast_critical=int(sast_mojibake["sast_critical"]), hallucinated_refs=hallucinated_refs_count,
        tests_failed=bench_failed, tests_passed=bench_passed, tests_total=bench_total,
        contract_violations=(
            len(cove_res["invalid_flags"]) + int(sast_mojibake["mojibake_count"])
            + int(sast_mojibake["invalid_json_count"]) + len(gt14_issues) + len(dirty_orphans) + (0 if chain_ok else 1)
        ),
        high_findings=builder_defects["high"], medium_findings=builder_defects["medium"],
        low_findings=builder_defects["low"], semantic_drift_findings=builder_defects["semantic_drift"],
        doc_drift=len(broken_links) + len(md_chk.get("phantom_scripts", [])) + ste100_drift,
        measured_components=measured_components, unmeasured_components=unmeasured_components,
    )
    delta_k = engine.compute_delta(defects, profile=canonical_profile)
    fitness_q = engine.compute_fitness(defects, delta_k=delta_k, profile=canonical_profile)
    real_state_hash = engine.compute_files_state_hash(verified_files)
    q_v2_res = _compute_ecosystem_q_v2(
        root, canonical_profile, defects, checks, unmeasured_components, ste100_warnings,
        strict_verify=strict_verify, strict_unmeasured_gate=strict_unmeasured_gate,
        diff_aware=diff_aware, allowed_files=allowed_files,
        f_holdout=f_holdout, scope_creep_override=builder_defects.get("scope_creep"),
        lane_id=lane_id, staging_dir=staging_dir,
    )
    status_str, passed = _resolve_ecosystem_status_and_pass(unmeasured_components, violations, delta_k, fitness_q, checks, q_v2_res)
    out = finalize_ecosystem_verify_ext(
        engine, root, canonical_profile, defects, delta_k, fitness_q, real_state_hash, q_v2_res,
        status_str, passed, persist_telemetry, measured_components, unmeasured_components, checks,
        violations, ste100_warnings, RSIIterationRecord, int(time.time()), lane_id=lane_id,
    )
    if lane_id is not None:
        out["lane_id"] = lane_id
    return _attach_rsi_report_signature(out, root, strict_verify=strict_verify, lane_id=lane_id, staging_dir=staging_dir)


__all__ = [
    "_audit_gt14_governance", "_audit_markdown_docs", "_audit_quality_and_frontend",
    "_audit_twin_manifest_parity", "_report_is_dry_run", "verify_ecosystem_impl",
]
