# -*- coding: utf-8 -*-
# [ROLE]: Guard G6 ecosystem verifier with Overlay Union, Q_v2(S_k), HMAC signing, & gate checks.
"""Verifica ecosistema Guardia G6 con Overlay Union, Q_v2(S_k), firma report RSI e gate
SAST/DAST/Mutation.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import (  # noqa: F401
    resolve_report_signing_hmac_key_path,
    sign_report_payload,
)
from _internal.nk_common.io import (  # noqa: F401
    compute_staging_manifest_sha256,
    is_lane_container_entry,
    safe_finite_float,
)
from _internal.nk_common.lane_leases import (  # noqa: F401
    is_active_2pc_dot_tmp,
    resolve_epistemic_conflict_paths,
)
from _internal.rsi_convergence_engine import (
    RSIDefectVector,
    RSIIterationRecord,
    evaluate_benchmark_suite_gate,
    resolve_effective_staging,  # noqa: F401
)
from _internal.rsi_convergence_engine.blind_verifier_panel import audit_blind_panel_report_payload
from _internal.rsi_convergence_engine.eco_audits import (
    audit_builder_ecosystem_gates_ext as _audit_builder_ecosystem_gates,
    audit_gt14_governance_impl as _audit_gt14_governance,
    audit_markdown_docs_impl as _audit_markdown_docs,
    audit_quality_and_frontend_impl as _audit_quality_and_frontend,
    audit_twin_manifest_parity_impl as _audit_twin_manifest_parity,
    evaluate_holdout_gate_ext,
    report_is_dry_run_impl as _report_is_dry_run,
)
from _internal.rsi_convergence_engine.profiles import (
    RSIProfileRegistry,  # noqa: F401
    build_lane_optional_kwargs,
    compute_fitness_v2,
    instantiate_with_lane,  # noqa: F401
    resolve_audit_staging_dir,  # noqa: F401
    verify_ste100_compliance,
)
from _internal.rsi_convergence_engine.report_sanitizers import (
    audit_dast_report_payload,  # noqa: F401
    audit_mutation_report_payload,  # noqa: F401
    audit_sast_report_payload,  # noqa: F401
)
from _internal.rsi_convergence_engine.sast_scanner import audit_tas_reports_impl

from _internal.rsi_convergence_engine.ecosystem_verify_helpers import (  # noqa: F401
    _ORIG_MAP,
    _allowed_has_py,
    _apply_external_sast_report,
    _as_finite_float,
    _attach_rsi_report_signature,
    _audit_intake_and_density_gate,
    _build_builder_gate_kwargs,
    _build_sast_report_kwargs,
    _build_verify_governance_fields,
    _call_scan_sast_compat,
    _chk_gate_ok,
    _collect_overlay_rule_names,
    _compute_overlay_staging_sha,
    _ev_attr,
    _handle_missing_blind_panel,
    _has_active_epistemic_conflict,
    _has_staged_python_files,
    _is_active_staged_py_file,
    _record_blind_panel_violations,
    _resolve_agents_rule_files,
    _resolve_blind_panel_gov_fields,
    _resolve_canonical_profile,
    _resolve_ecosystem_status_and_pass,
    _resolve_eval_root_and_flag,
    _run_gt14_governance_audit,
    _scan_dirty_orphans,
    extract_bench_signals_ext,
    has_python_diff_signal_ext,
)


def build_q_v2_kwargs_ext(
    root: Path,
    canonical_profile: str,
    defects: Any,
    checks: Dict[str, Any],
    unmeasured_components: List[str],
    ste100_warnings: List[str],
    strict_verify: bool,
    strict_unmeasured_gate: bool,
    diff_aware: bool,
    allowed_files: Optional[Union[str, Sequence[str]]],
    f_holdout: int,
    scope_creep_override: Optional[int],
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Assembla i kwargs completi per compute_fitness_v2 senza gonfiare ecosystem_verify."""
    mut_chk, dast_chk, sast_rep_chk, ast_scan = (
        checks.get("mutation_gate"),
        checks.get("dast_report"),
        checks.get("sast_report"),
        checks.get("ast_mock_and_taint"),
    )
    has_python_diff = has_python_diff_signal_ext(
        root,
        canonical_profile,
        mut_chk,
        diff_aware=diff_aware,
        allowed_files=allowed_files,
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    raw_k = _as_finite_float(mut_chk.get("kill_rate")) if isinstance(mut_chk, dict) else None
    raw_mut_tot = mut_chk.get("mutants_total") if isinstance(mut_chk, dict) else None
    raw_c, skipped, xfailed, deselected = extract_bench_signals_ext(
        checks.get("benchmark_suite"), checks.get("coverage_report")
    )
    ste100_score = 1.0 if not ste100_warnings else max(0.0, 1.0 - 0.1 * len(ste100_warnings))
    s_taint = (int(sast_rep_chk.get("sast_taint", 0)) if isinstance(sast_rep_chk, dict) else 0) + (
        int(ast_scan.get("sast_taint", 0)) if isinstance(ast_scan, dict) else 0
    )
    mock_cnt = int(ast_scan.get("mock_count", 0)) if isinstance(ast_scan, dict) else 0
    dast_ok = (
        (1 if bool(dast_chk.get("passed", False)) else 0)
        if isinstance(dast_chk, dict)
        else (0 if strict_verify and has_python_diff else 1)
    )
    bp_chk = checks.get("blind_verifier_panel")
    bp_ok = (
        (1 if bool(bp_chk.get("passed", False)) else 0)
        if (isinstance(bp_chk, dict) and not bp_chk.get("skipped", False))
        else 1
    )
    return {
        "has_python_diff": has_python_diff,
        "k_mut_diff": raw_k,
        "c_branch_diff": raw_c,
        "mutants_total": int(raw_mut_tot) if isinstance(raw_mut_tot, int) else None,
        "tests_skipped": skipped,
        "s_taint": s_taint,
        "dast_passed": dast_ok,
        "blind_panel_passed": bp_ok,
        "mock_count": mock_cnt,
        "f_holdout": f_holdout,
        "scope_creep": int(defects.semantic_drift_findings)
        if scope_creep_override is None
        else int(scope_creep_override),
        "dry_run": 1 if "UNMEASURED_DRY_RUN" in unmeasured_components else 0,
        "ste100_score": ste100_score,
        "report_status": "UNMEASURED" if unmeasured_components else "PASS",
        "strict_unmeasured_gate": strict_unmeasured_gate,
        "xfailed_tests": xfailed,
        "deselected_tests": deselected,
    }


_ORIG_MAP["build_q_v2_kwargs_ext"] = build_q_v2_kwargs_ext


def finalize_ecosystem_verify_ext(
    engine: Any,
    root: Path,
    canonical_profile: str,
    defects: Any,
    delta_k: int,
    fitness_q: float,
    real_state_hash: str,
    q_v2_res: Dict[str, Any],
    status_str: str,
    passed: bool,
    persist_telemetry: bool,
    measured_components: List[str],
    unmeasured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
    ste100_warnings: List[str],
    record_cls: Any,
    ts_now: int,
    *,
    lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Persiste la telemetria opzionale e costruisce il payload finale verify_ecosystem."""
    if not measured_components:
        status_str, passed = "FAIL", False
        if "empty_measured_components" not in violations:
            violations.append("empty_measured_components")
    elif unmeasured_components:
        status_str = "UNMEASURED" if status_str == "CONVERGED_OPTIMAL" else status_str
        passed = False
    if persist_telemetry:
        engine.append_telemetry_record(
            record_cls(
                session_id=f"VERIFY-{ts_now}",
                iteration=0,
                mode="mode_a",
                defects=defects,
                delta_k=delta_k,
                fitness_q=fitness_q,
                state_hash=real_state_hash,
                verdict=status_str,
                rolled_back=False,
                q_v2=q_v2_res["q_v2"],
                g_hard=q_v2_res["g_hard"],
                delta_hard=q_v2_res["delta_hard"],
                certification_tier=q_v2_res["certification_tier"],
            )
        )
    out_payload: Dict[str, Any] = {
        "status": status_str,
        "passed": passed,
        "scope": str(root),
        "profile": canonical_profile,
        "delta_k": delta_k,
        "fitness_q": fitness_q,
        "q_v2": q_v2_res["q_v2"],
        "g_hard": q_v2_res["g_hard"],
        "delta_hard": q_v2_res["delta_hard"],
        "gaming_penalty": q_v2_res["gaming_penalty"],
        "certification_tier": q_v2_res["certification_tier"],
        "sort_key": q_v2_res["sort_key"],
        "has_python_diff": bool(q_v2_res.get("has_python_diff", False)),
        "state_hash": real_state_hash,
        "grounding_shield_active": True,
        "measured_components": measured_components,
        "unmeasured_components": unmeasured_components,
        "checks": checks,
        "violations": violations,
        "ste100_warnings": ste100_warnings,
    }
    out_payload.update(
        _build_verify_governance_fields(root, defects, q_v2_res, checks, lane_id=lane_id)
    )
    return out_payload


def _audit_agents_md_budget(
    engine: Any,
    root: Path,
    verified_files: List[Path],
    measured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    ste100_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> None:
    """Verifica il budget byte e la conformita STE100 di AGENTS.md."""
    cand_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(
        engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir
    )
    agents_md = engine._resolve_candidate(root, ".agents/AGENTS.md", **cand_kw)
    if not agents_md.exists():
        return
    rule_files = _ev_attr("_resolve_agents_rule_files", _resolve_agents_rule_files)(
        engine, root, cand_kw
    )
    verified_files.extend([agents_md, *rule_files])
    measured_components.insert(0, "agents_md")
    agents_bytes = agents_md.stat().st_size
    combined_bytes = agents_bytes + sum(p.stat().st_size for p in rule_files)
    budget_ok = agents_bytes < 24000 and combined_bytes < 26000
    if not budget_ok:
        violations.append(
            f"AGENTS.md supera il limite di 24000 byte "
            f"({agents_bytes} B, combinato {combined_bytes} B)."
        )
    agents_text = agents_md.read_text(encoding="utf-8", errors="replace")
    ste_res = (ste100_fn or _ev_attr("verify_ste100_compliance", verify_ste100_compliance))(
        agents_text
    )
    agents_ste_warnings = (
        list(ste_res["violations"][:5])
        if "[RULE-STE100]" in agents_text and not ste_res["passed"]
        else []
    )
    checks["agents_md"] = {
        "passed": budget_ok,
        "agents_bytes": agents_bytes,
        "combined_bytes": combined_bytes,
        "ste100_passed": ste_res["passed"],
        "ste100_warnings": agents_ste_warnings,
    }


def _audit_sast_and_telemetry(
    engine: Any,
    root: Path,
    sast_report: Optional[Path | str],
    dast_report: Optional[Path | str],
    test_report: Optional[Dict[str, Any]],
    verified_files: List[Path],
    unmeasured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    strict_verify: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    """Audita catena telemetrica, SAST/mojibake e flag dry-run dei report."""
    cand_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(
        engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir
    )
    telemetry_file = engine._resolve_candidate(root, "nk_tracking/rsi_telemetry.jsonl", **cand_kw)
    if telemetry_file.exists():
        verified_files.append(telemetry_file)
    chain_ok, chain_count, chain_msg = engine.verify_telemetry_chain(telemetry_file)
    if not chain_ok:
        violations.append(chain_msg)
    checks["telemetry_chain"] = {
        "passed": chain_ok,
        "records_verified": chain_count,
        "details": chain_msg,
    }
    sast_mojibake = _ev_attr("_call_scan_sast_compat", _call_scan_sast_compat)(
        engine, root, sast_report, lane_id, staging_dir
    )
    verified_files.extend(sast_mojibake.pop("scanned_files", []))
    _ev_attr("_apply_external_sast_report", _apply_external_sast_report)(
        sast_report,
        checks,
        unmeasured_components,
        violations,
        sast_mojibake,
        repo_root=root,
        strict_verify=strict_verify,
    )
    checks["sast_and_mojibake"] = sast_mojibake
    dry_fn = _ev_attr("_report_is_dry_run", _report_is_dry_run)
    if dry_fn(sast_report) or dry_fn(dast_report) or dry_fn(test_report):
        unmeasured_components.append("UNMEASURED_DRY_RUN")
        violations.append("Report sandbox eseguito in modalita dry-run non certificabile.")
    for issue in sast_mojibake["sast_issues"]:
        if issue not in violations:
            violations.append(issue)
    violations.extend(
        f"{fname}: rilevato carattere di sostituzione U+FFFD vietato."
        for fname in sast_mojibake["mojibake_files"]
    )
    violations.extend(f"JSON invalido: {jerr}" for jerr in sast_mojibake["invalid_json_files"])
    return chain_ok, sast_mojibake


def _compute_ecosystem_q_v2(
    root: Path,
    canonical_profile: str,
    defects: RSIDefectVector,
    checks: Dict[str, Any],
    unmeasured_components: List[str],
    ste100_warnings: List[str],
    *,
    strict_verify: bool = False,
    strict_unmeasured_gate: bool = False,
    diff_aware: bool = False,
    allowed_files: Optional[Union[str, Sequence[str]]] = None,
    f_holdout: int = 0,
    scope_creep_override: Optional[int] = None,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Calcola Q_v2(S_k) per l'ecosistema utilizzando build_q_v2_kwargs_ext."""
    kw = _ev_attr("build_q_v2_kwargs_ext", build_q_v2_kwargs_ext)(
        root,
        canonical_profile,
        defects,
        checks,
        unmeasured_components,
        ste100_warnings,
        strict_verify,
        strict_unmeasured_gate,
        diff_aware,
        allowed_files,
        f_holdout,
        scope_creep_override,
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    return _ev_attr("compute_fitness_v2", compute_fitness_v2)(defects, **kw)


def _audit_blind_panel_gate(
    root: Path,
    blind_panel_report: Optional[Any],
    strict_verify: bool,
    checks: Dict[str, Any],
    violations: List[str],
    measured_components: List[str],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    require_blind_panel: bool = False,
) -> None:
    if blind_panel_report is None:
        _handle_missing_blind_panel(
            root, strict_verify, require_blind_panel, checks, violations, measured_components
        )
        return
    exp_stg_sha = (
        _ev_attr("_compute_overlay_staging_sha", _compute_overlay_staging_sha)(
            root, lane_id, staging_dir
        )
        or None
    )
    bp_chk = audit_blind_panel_report_payload(
        blind_panel_report,
        repo_root=root,
        require_hmac=strict_verify,
        expected_staging_manifest_sha256=exp_stg_sha,
    )
    checks["blind_verifier_panel"] = bp_chk
    measured_components.append("blind_verifier_panel")
    _record_blind_panel_violations(bp_chk, violations)


def verify_ecosystem_impl(
    engine: Any,
    root_dir: Optional[Path] = None,
    run_pytest: bool = False,
    profile: str = "code_rsi",
    benchmark_suite: Optional[str] = None,
    sast_report: Optional[Path | str] = None,
    strict_verify: bool = False,
    persist_telemetry: bool = False,
    test_report: Optional[Dict[str, Any]] = None,
    dast_report: Optional[Path | str] = None,
    mutation_report: Optional[Any] = None,
    allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False,
    coverage_report: Optional[Path | str] = None,
    strict_profile: bool = False,
    diff_aware: bool = False,
    allow_injected_test_report: bool = True,
    strict_unmeasured_gate: bool = False,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    with_coverage: bool = False,
    blind_panel_report: Optional[Any] = None,
    hmac_key_path: Optional[Union[str, Path]] = None,
    ste100_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    registry_indexer_cls: Optional[Any] = None,
    env: Optional[Mapping[str, str]] = None,
    require_blind_panel: bool = False,
    intake_trace: bool = False,
    intake_spec: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Esegue la verifica completa Guardia G6 sull'ecosistema con Overlay Union e Q_v2."""
    should_run_pytest, root = _resolve_eval_root_and_flag(engine, root_dir, run_pytest)
    canonical_profile = _resolve_canonical_profile(profile, strict_profile)
    violations, checks, verified_files, unmeasured_components = [], {}, [], []
    measured_components: List[str] = [
        "skills_and_markdown",
        "cli_flags_cove",
        "telemetry_chain",
        "sast_and_mojibake",
        "workspace_clean_hygiene",
    ]
    _audit_agents_md_budget(
        engine,
        root,
        verified_files,
        measured_components,
        checks,
        violations,
        lane_id=lane_id,
        staging_dir=staging_dir,
        ste100_fn=ste100_fn,
    )
    md_chk = _audit_markdown_docs(
        engine,
        root,
        canonical_profile,
        verified_files,
        violations,
        **build_lane_optional_kwargs(
            _audit_markdown_docs, {}, lane_id=lane_id, staging_dir=staging_dir
        ),
    )
    checks["skills_and_markdown"], broken_links = md_chk, md_chk["broken_links"]
    ste100_warnings = list(checks.get("agents_md", {}).get("ste100_warnings", [])) + list(
        md_chk.get("ste100_warnings", [])
    )
    cove_res = engine.verify_cli_flags_cove(
        root,
        **build_lane_optional_kwargs(
            engine.verify_cli_flags_cove, {}, lane_id=lane_id, staging_dir=staging_dir
        ),
    )
    checks["cli_flags_cove"] = cove_res
    violations.extend(f"Flag CLI non valido: {inv}" for inv in cove_res["invalid_flags"])
    chain_ok, sast_mojibake = _audit_sast_and_telemetry(
        engine,
        root,
        sast_report,
        dast_report,
        test_report,
        verified_files,
        unmeasured_components,
        checks,
        violations,
        lane_id=lane_id,
        staging_dir=staging_dir,
        strict_verify=strict_verify,
    )
    hallucinated_refs_count, tas_chk = audit_tas_reports_impl(
        engine,
        root,
        verified_files,
        violations,
        **build_lane_optional_kwargs(
            audit_tas_reports_impl, {}, lane_id=lane_id, staging_dir=staging_dir
        ),
    )
    checks["tas_report_grounding"] = tas_chk
    gt14_issues, gt14_chk = _run_gt14_governance_audit(
        root,
        measured_components,
        violations,
        lane_id=lane_id,
        staging_dir=staging_dir,
        registry_indexer_cls=registry_indexer_cls,
    )
    checks["gt14_crit01_governance"] = gt14_chk
    builder_defects = _audit_builder_ecosystem_gates(
        root,
        mutation_report,
        measured_components,
        unmeasured_components,
        checks,
        violations,
        allowed_files=allowed_files,
        scan_prod_frontend=scan_prod_frontend,
        dast_report=dast_report,
        coverage_report=coverage_report,
        profile=canonical_profile,
        **_build_builder_gate_kwargs(lane_id, staging_dir, strict_verify),
    )
    _audit_blind_panel_gate(
        root,
        blind_panel_report,
        strict_verify,
        checks,
        violations,
        measured_components,
        lane_id=lane_id,
        staging_dir=staging_dir,
        require_blind_panel=require_blind_panel,
    )
    _audit_intake_and_density_gate(
        root,
        intake_trace,
        intake_spec,
        checks,
        violations,
        measured_components,
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    f_holdout = evaluate_holdout_gate_ext(
        engine,
        root,
        strict_verify,
        checks.get("dast_report"),
        checks,
        violations,
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    dirty_orphans = _scan_dirty_orphans(root)
    checks["workspace_clean_hygiene"] = {"passed": not dirty_orphans, "dirty_files": dirty_orphans}
    if dirty_orphans:
        violations.append(f"File temporanei/orfani rilevati nel workspace: {dirty_orphans}")
    bench_failed, bench_passed, bench_total = evaluate_benchmark_suite_gate(
        engine=engine,
        root=root,
        test_report=test_report,
        benchmark_suite=benchmark_suite,
        should_run_pytest=should_run_pytest,
        strict_verify=strict_verify,
        measured_components=measured_components,
        unmeasured_components=unmeasured_components,
        checks=checks,
        violations=violations,
        allow_injected_in_strict=allow_injected_test_report,
        lane_id=lane_id,
        staging_dir=staging_dir,
        with_coverage=with_coverage,
    )
    ste100_drift = len(ste100_warnings) if strict_verify else 0
    if ste100_drift > 0:
        violations.extend(ste100_warnings)
    defects = RSIDefectVector(
        sast_critical=int(sast_mojibake["sast_critical"]),
        hallucinated_refs=hallucinated_refs_count,
        tests_failed=bench_failed,
        tests_passed=bench_passed,
        tests_total=bench_total,
        contract_violations=(
            len(cove_res["invalid_flags"])
            + int(sast_mojibake["mojibake_count"])
            + int(sast_mojibake["invalid_json_count"])
            + len(gt14_issues)
            + len(dirty_orphans)
            + (0 if chain_ok else 1)
        ),
        high_findings=builder_defects["high"],
        medium_findings=builder_defects["medium"],
        low_findings=builder_defects["low"],
        semantic_drift_findings=builder_defects["semantic_drift"],
        doc_drift=len(broken_links) + len(md_chk.get("phantom_scripts", [])) + ste100_drift,
        measured_components=measured_components,
        unmeasured_components=unmeasured_components,
    )
    delta_k, fitness_q, real_state_hash = (
        engine.compute_delta(defects, profile=canonical_profile),
        engine.compute_fitness(defects, profile=canonical_profile),
        engine.compute_files_state_hash(verified_files),
    )
    q_v2_res = _compute_ecosystem_q_v2(
        root,
        canonical_profile,
        defects,
        checks,
        unmeasured_components,
        ste100_warnings,
        strict_verify=strict_verify,
        strict_unmeasured_gate=strict_unmeasured_gate,
        diff_aware=diff_aware,
        allowed_files=allowed_files,
        f_holdout=f_holdout,
        scope_creep_override=builder_defects.get("scope_creep"),
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    status_str, passed = _resolve_ecosystem_status_and_pass(
        unmeasured_components,
        violations,
        delta_k,
        fitness_q,
        checks,
        q_v2_res,
        measured_components=measured_components,
    )
    out = finalize_ecosystem_verify_ext(
        engine,
        root,
        canonical_profile,
        defects,
        delta_k,
        fitness_q,
        real_state_hash,
        q_v2_res,
        status_str,
        passed,
        persist_telemetry,
        measured_components,
        unmeasured_components,
        checks,
        violations,
        ste100_warnings,
        RSIIterationRecord,
        int(time.time()),
        lane_id=lane_id,
    )
    if lane_id is not None:
        out["lane_id"] = lane_id
    return _attach_rsi_report_signature(
        out,
        root,
        strict_verify=strict_verify,
        lane_id=lane_id,
        staging_dir=staging_dir,
        hmac_key_path=hmac_key_path,
        env=env,
    )


__all__ = [
    "_audit_gt14_governance",
    "_audit_markdown_docs",
    "_audit_quality_and_frontend",
    "_audit_twin_manifest_parity",
    "_report_is_dry_run",
    "verify_ecosystem_impl",
]
