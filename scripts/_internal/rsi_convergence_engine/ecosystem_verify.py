# -*- coding: utf-8 -*-
"""Verifica ecosistema Guardia G6 con Overlay Union, Q_v2(S_k) e gate SAST/DAST/Mutation."""

from __future__ import annotations

import inspect
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.lane_lease_probe import is_active_2pc_dot_tmp
from _internal.nk_common.report_signing import resolve_report_signing_hmac_key_path, sign_report_payload
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256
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
    build_q_v2_kwargs_ext,
    evaluate_holdout_gate_ext,
    extract_bench_signals_ext,  # noqa: F401
    finalize_ecosystem_verify_ext,
    has_python_diff_signal_ext,  # noqa: F401
)
from _internal.rsi_convergence_engine.lane_audit_helpers import build_lane_optional_kwargs, resolve_audit_staging_dir
from _internal.rsi_convergence_engine.profiles import RSIProfileRegistry, compute_fitness_v2, verify_ste100_compliance
from _internal.rsi_convergence_engine.sast_scanner import audit_tas_reports_impl
from _internal.rsi_convergence_engine.vibe_report_helpers import (
    audit_dast_report_payload,  # noqa: F401
    audit_mutation_report_payload,  # noqa: F401
    audit_sast_report_payload,
    evaluate_benchmark_suite_gate,
)


def _resolve_agents_rule_files(engine: Any, root: Path, cand_kw: Dict[str, Any]) -> List[Path]:
    cands = [engine._resolve_candidate(root, rel, **cand_kw) for rel in (".agents/rules/anti_crash_rules.md", ".agents/plugins/nk-gate/rules/AGENTS.md")]
    if root.name == "NK_Hub":
        cands.append(root.parent / ".agents" / "AGENTS.md")
    return [p for p in cands if p.exists()]


def _audit_agents_md_budget(
    engine: Any, root: Path, verified_files: List[Path],
    measured_components: List[str], checks: Dict[str, Any], violations: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> None:
    cand_kw = build_lane_optional_kwargs(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
    agents_md = engine._resolve_candidate(root, ".agents/AGENTS.md", **cand_kw)
    if not agents_md.exists():
        return
    rule_files = _resolve_agents_rule_files(engine, root, cand_kw)
    verified_files.extend([agents_md, *rule_files])
    measured_components.insert(0, "agents_md")
    agents_bytes = agents_md.stat().st_size
    crash_bytes = sum(p.stat().st_size for p in rule_files)
    combined_bytes = agents_bytes + crash_bytes
    budget_ok = agents_bytes < 24000 and combined_bytes < 26000
    if not budget_ok:
        violations.append(f"AGENTS.md supera il limite di 24000 byte ({agents_bytes} B, combinato {combined_bytes} B).")
    agents_text = agents_md.read_text(encoding="utf-8", errors="replace")
    ste_res = verify_ste100_compliance(agents_text)
    agents_ste_warnings = list(ste_res["violations"][:5]) if "[RULE-STE100]" in agents_text and not ste_res["passed"] else []
    checks["agents_md"] = {"passed": budget_ok, "agents_bytes": agents_bytes, "combined_bytes": combined_bytes, "ste100_passed": ste_res["passed"], "ste100_warnings": agents_ste_warnings}


def _scan_dirty_orphans(root: Path) -> List[str]:
    """Scansiona *.tmp/*.bak orfani esentando solo i dot-tmp 2PC < 15s con lease/write-set vivo."""
    dirty_orphans: List[str] = []
    for scan_d in (root, root / "nk_genome", root / "scripts", root / ".agents"):
        if not scan_d.is_dir():
            continue
        for pat in ("*.tmp", "*.bak"):
            for fpath in sorted(scan_d.glob(pat)):
                if is_active_2pc_dot_tmp(fpath, root):
                    continue
                rel_orph = str(fpath.relative_to(root)).replace("\\", "/")
                if rel_orph not in dirty_orphans:
                    dirty_orphans.append(rel_orph)
    return dirty_orphans


def _build_sast_report_kwargs(repo_root: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    try:
        s_params = inspect.signature(audit_sast_report_payload).parameters
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in s_params.values())
    except (TypeError, ValueError):
        s_params, has_kw = {}, False
    kw: Dict[str, Any] = {}
    if repo_root is not None and (has_kw or "repo_root" in s_params):
        kw["repo_root"] = repo_root
    if strict_verify and (has_kw or "require_hmac" in s_params):
        kw["require_hmac"] = True
    return kw


def _apply_external_sast_report(
    sast_report: Optional[Path | str], checks: Dict[str, Any], unmeasured_components: List[str],
    violations: List[str], sast_mojibake: Dict[str, Any],
    *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> None:
    if sast_report is None:
        return
    kw = _build_sast_report_kwargs(repo_root, strict_verify)
    sast_rep_chk = audit_sast_report_payload(sast_report, **kw) if kw else audit_sast_report_payload(sast_report)
    checks["sast_report"] = sast_rep_chk
    if sast_rep_chk.get("passed", False):
        return
    unmeasured_components.append("sast_report")
    sast_mojibake["sast_critical"] = max(int(sast_mojibake["sast_critical"]), int(sast_rep_chk.get("sast_critical", 1)))
    for sv in sast_rep_chk.get("violations", []):
        if sv not in violations:
            violations.append(sv)


def _call_scan_sast_compat(
    engine: Any, root: Path, sast_report: Optional[Path | str], lane_id: Optional[str], staging_dir: Optional[Path],
) -> Dict[str, Any]:
    kw = build_lane_optional_kwargs(
        engine._scan_sast_and_mojibake, {"sast_report": sast_report}, lane_id=lane_id, staging_dir=staging_dir
    )
    return engine._scan_sast_and_mojibake(root, **kw)


def _audit_sast_and_telemetry(
    engine: Any, root: Path, sast_report: Optional[Path | str], dast_report: Optional[Path | str],
    test_report: Optional[Dict[str, Any]], verified_files: List[Path], unmeasured_components: List[str],
    checks: Dict[str, Any], violations: List[str],
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, strict_verify: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    cand_kw = build_lane_optional_kwargs(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
    telemetry_file = engine._resolve_candidate(root, "nk_tracking/rsi_telemetry.jsonl", **cand_kw)
    if telemetry_file.exists():
        verified_files.append(telemetry_file)
    chain_ok, chain_count, chain_msg = engine.verify_telemetry_chain(telemetry_file)
    if not chain_ok:
        violations.append(chain_msg)
    checks["telemetry_chain"] = {"passed": chain_ok, "records_verified": chain_count, "details": chain_msg}

    sast_mojibake = _call_scan_sast_compat(engine, root, sast_report, lane_id, staging_dir)
    verified_files.extend(sast_mojibake.pop("scanned_files", []))
    _apply_external_sast_report(sast_report, checks, unmeasured_components, violations, sast_mojibake, repo_root=root, strict_verify=strict_verify)
    checks["sast_and_mojibake"] = sast_mojibake

    if _report_is_dry_run(sast_report) or _report_is_dry_run(dast_report) or _report_is_dry_run(test_report):
        unmeasured_components.append("UNMEASURED_DRY_RUN")
        violations.append("Report sandbox eseguito in modalita dry-run non certificabile.")
    for issue in sast_mojibake["sast_issues"]:
        if issue not in violations:
            violations.append(issue)
    violations.extend(f"{fname}: rilevato carattere di sostituzione U+FFFD vietato." for fname in sast_mojibake["mojibake_files"])
    violations.extend(f"JSON invalido: {jerr}" for jerr in sast_mojibake["invalid_json_files"])
    return chain_ok, sast_mojibake


def _compute_ecosystem_q_v2(
    root: Path, canonical_profile: str, defects: RSIDefectVector,
    checks: Dict[str, Any], unmeasured_components: List[str], ste100_warnings: List[str],
    *, strict_verify: bool = False, strict_unmeasured_gate: bool = False,
    diff_aware: bool = False, allowed_files: Optional[Union[str, Sequence[str]]] = None,
    f_holdout: int = 0, scope_creep_override: Optional[int] = None,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    kw = build_q_v2_kwargs_ext(
        root, canonical_profile, defects, checks, unmeasured_components, ste100_warnings,
        strict_verify, strict_unmeasured_gate, diff_aware, allowed_files, f_holdout, scope_creep_override,
        lane_id=lane_id, staging_dir=staging_dir,
    )
    return compute_fitness_v2(defects, **kw)


def _resolve_ecosystem_status_and_pass(
    unmeasured_components: List[str], violations: List[str], delta_k: int,
    fitness_q: float, checks: Dict[str, Any], q_v2_res: Dict[str, Any],
) -> Tuple[str, bool]:
    if unmeasured_components:
        return "UNMEASURED", False
    legacy_ok = (not violations) and delta_k == 0 and fitness_q >= 100.0 and bool(checks["workspace_clean_hygiene"]["passed"])
    if not legacy_ok:
        return "REFINING", False
    if int(q_v2_res["g_hard"]) == 1 and float(q_v2_res.get("q_v2", 0.0)) >= 100.0 - 1e-9 and q_v2_res["certification_tier"] in ("CERTIFIED_PASS", "STATIC_PASS"):
        return "CONVERGED_OPTIMAL", True
    if q_v2_res["certification_tier"] == "UNMEASURED":
        return "UNMEASURED", False
    return "REFINING", False


def _resolve_canonical_profile(profile: str, strict_profile: bool) -> str:
    return (RSIProfileRegistry.get_strict(profile) if strict_profile else RSIProfileRegistry.get(profile)).name


def _build_builder_gate_kwargs(lane_id: Optional[str], staging_dir: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    builder_kw = build_lane_optional_kwargs(_audit_builder_ecosystem_gates, {}, lane_id=lane_id, staging_dir=staging_dir)
    if strict_verify:
        try:
            bg_params = inspect.signature(_audit_builder_ecosystem_gates).parameters
            if "strict_verify" in bg_params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in bg_params.values()):
                builder_kw["strict_verify"] = True
        except (TypeError, ValueError):
            pass
    return builder_kw


def _compute_overlay_staging_sha(root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> str:
    try:
        stg_p, norm_l = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
        if not stg_p.is_dir():
            return ""
        excl = norm_l is None and stg_p.name == ".staging"
        return compute_staging_manifest_sha256(stg_p, reject_symlinks=True, exclude_lanes=excl)
    except (OSError, ValueError):
        return ""


def _attach_rsi_report_signature(
    out: Dict[str, Any], root: Path, *, strict_verify: bool, lane_id: Optional[str], staging_dir: Optional[Path],
) -> Dict[str, Any]:
    env_key = bool(os.environ.get("NK_REPORT_SIGNING_HMAC_KEY_PATH", "").strip())
    req_hmac = os.environ.get("NK_REQUIRE_RSI_REPORT_HMAC", "").strip() == "1"
    try:
        key_exists = resolve_report_signing_hmac_key_path().is_file()
    except (OSError, ValueError):
        key_exists = False
    if not (key_exists or env_key):
        if strict_verify and req_hmac:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append("Chiave HMAC report_signing assente per --strict-verify.")
        return out
    stg_sha = _compute_overlay_staging_sha(root, lane_id, staging_dir)
    try:
        return sign_report_payload("rsi", out, root, stg_sha)
    except (OSError, ValueError) as exc:
        if strict_verify:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append(f"Firma HMAC RSI fallita (fail-closed): {exc}")
        return out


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
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue la verifica completa Guardia G6 sull'ecosistema con Overlay Union e Q_v2."""
    if isinstance(root_dir, bool):
        should_run_pytest, root = root_dir or bool(run_pytest), engine.workspace_root
    else:
        should_run_pytest, root = bool(run_pytest), Path(root_dir).resolve() if root_dir else engine.workspace_root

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
        allow_injected_in_strict=allow_injected_test_report, lane_id=lane_id, staging_dir=staging_dir,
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
