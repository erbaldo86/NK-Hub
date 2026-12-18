# -*- coding: utf-8 -*-
"""Verifica ecosistema Guardia G6 con Overlay Union, Q_v2(S_k), firma report RSI e gate SAST/DAST/Mutation."""

from __future__ import annotations

import inspect
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.command_ledger import resolve_report_signing_hmac_key_path, sign_report_payload  # noqa: F401
from _internal.nk_common.io import compute_staging_manifest_sha256, is_lane_container_entry, safe_finite_float  # noqa: F401
from _internal.nk_common.lane_leases import is_active_2pc_dot_tmp, resolve_epistemic_conflict_paths  # noqa: F401
from _internal.rsi_convergence_engine import (
    RSIDefectVector,
    RSIIterationRecord,
    evaluate_benchmark_suite_gate,
    resolve_effective_staging,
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
    RSIProfileRegistry,
    build_lane_optional_kwargs,
    compute_fitness_v2,
    instantiate_with_lane,
    resolve_audit_staging_dir,
    verify_ste100_compliance,
)
from _internal.rsi_convergence_engine.report_sanitizers import (
    audit_dast_report_payload,  # noqa: F401
    audit_mutation_report_payload,  # noqa: F401
    audit_sast_report_payload,
)
from _internal.rsi_convergence_engine.sast_scanner import audit_tas_reports_impl


def _as_finite_float(val: Any) -> Optional[float]:
    parsed = safe_finite_float(val, default=float("nan"))
    return None if parsed != parsed else parsed


def extract_bench_signals_ext(bench_chk: Any, cov_chk: Any = None) -> Tuple[Optional[float], int, int, int]:
    """Estrae (c_branch_diff, skipped, xfailed, deselected) dai check test e coverage."""
    b_d = bench_chk if isinstance(bench_chk, dict) else {}
    c_d = cov_chk if (isinstance(cov_chk, dict) and cov_chk.get("passed", False)) else {}
    cov_vals = (_as_finite_float(src.get(k)) for k in ("diff_branch_coverage_pct", "true_branch_coverage_pct", "branch_coverage_pct") for src in (b_d, c_d))
    cov_num = next((v for v in cov_vals if v is not None), None)
    return ((cov_num / 100.0) if cov_num is not None else None), int(b_d.get("tests_skipped", 0)), int(b_d.get("xfailed_count", 0)), int(b_d.get("deselected_count", 0))


def _allowed_has_py(allowed_files: Optional[Union[str, Sequence[str]]]) -> bool:
    items = [p.strip() for p in allowed_files.split(",")] if isinstance(allowed_files, str) else [str(p).strip() for p in (allowed_files or ())]
    return any(p.lower().endswith(".py") for p in items if p)


def _is_active_staged_py_file(p: Path, stg_root: Path, is_base_stg: bool) -> bool:
    return p.suffix == ".py" and "__pycache__" not in p.parts and not (is_base_stg and is_lane_container_entry(p.relative_to(stg_root).parts))


def _has_staged_python_files(root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> bool:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    is_base_stg = lane_id is None and staging_dir is None and stg_root.name == ".staging"
    return stg_root.is_dir() and any(_is_active_staged_py_file(p, stg_root, is_base_stg) for p in stg_root.rglob("*.py"))


def has_python_diff_signal_ext(
    root: Path, canonical_profile: str, mut_chk: Any, diff_aware: bool = False,
    allowed_files: Optional[Union[str, Sequence[str]]] = None, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> bool:
    """Valuta segnali Python diff preservando il comportamento legacy con diff_aware=False."""
    stg_has_py = _has_staged_python_files(root, lane_id=lane_id, staging_dir=staging_dir)
    if diff_aware:
        return bool(stg_has_py or isinstance(mut_chk, dict) or _allowed_has_py(allowed_files))
    is_ext_app = any((root / d).is_dir() for d in ("src_app", "src", "app")) and not (root / ".agents" / "skills").is_dir()
    return bool(stg_has_py or isinstance(mut_chk, dict) or (canonical_profile not in ("ste100_rsi", "spec_rsi") and not is_ext_app and (root / "scripts").is_dir()))


def build_q_v2_kwargs_ext(
    root: Path, canonical_profile: str, defects: Any, checks: Dict[str, Any], unmeasured_components: List[str],
    ste100_warnings: List[str], strict_verify: bool, strict_unmeasured_gate: bool, diff_aware: bool,
    allowed_files: Optional[Union[str, Sequence[str]]], f_holdout: int, scope_creep_override: Optional[int],
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Assembla i kwargs completi per compute_fitness_v2 senza gonfiare ecosystem_verify."""
    mut_chk, dast_chk, sast_rep_chk, ast_scan = checks.get("mutation_gate"), checks.get("dast_report"), checks.get("sast_report"), checks.get("ast_mock_and_taint")
    has_python_diff = has_python_diff_signal_ext(root, canonical_profile, mut_chk, diff_aware=diff_aware, allowed_files=allowed_files, lane_id=lane_id, staging_dir=staging_dir)
    raw_k = _as_finite_float(mut_chk.get("kill_rate")) if isinstance(mut_chk, dict) else None
    raw_mut_tot = mut_chk.get("mutants_total") if isinstance(mut_chk, dict) else None
    raw_c, skipped, xfailed, deselected = extract_bench_signals_ext(checks.get("benchmark_suite"), checks.get("coverage_report"))
    ste100_score = 1.0 if not ste100_warnings else max(0.0, 1.0 - 0.1 * len(ste100_warnings))
    s_taint = (int(sast_rep_chk.get("sast_taint", 0)) if isinstance(sast_rep_chk, dict) else 0) + (int(ast_scan.get("sast_taint", 0)) if isinstance(ast_scan, dict) else 0)
    mock_cnt = int(ast_scan.get("mock_count", 0)) if isinstance(ast_scan, dict) else 0
    dast_ok = (1 if bool(dast_chk.get("passed", False)) else 0) if isinstance(dast_chk, dict) else (0 if strict_verify and has_python_diff else 1)
    bp_chk = checks.get("blind_verifier_panel")
    bp_ok = (1 if bool(bp_chk.get("passed", False)) else 0) if (isinstance(bp_chk, dict) and not bp_chk.get("skipped", False)) else 1
    return {
        "has_python_diff": has_python_diff, "k_mut_diff": raw_k, "c_branch_diff": raw_c,
        "mutants_total": int(raw_mut_tot) if isinstance(raw_mut_tot, int) else None, "tests_skipped": skipped, "s_taint": s_taint, "dast_passed": dast_ok,
        "blind_panel_passed": bp_ok,
        "mock_count": mock_cnt, "f_holdout": f_holdout, "scope_creep": int(defects.semantic_drift_findings) if scope_creep_override is None else int(scope_creep_override),
        "dry_run": 1 if "UNMEASURED_DRY_RUN" in unmeasured_components else 0, "ste100_score": ste100_score,
        "report_status": "UNMEASURED" if unmeasured_components else "PASS", "strict_unmeasured_gate": strict_unmeasured_gate, "xfailed_tests": xfailed, "deselected_tests": deselected,
    }


def _has_active_epistemic_conflict(root: Path, q_v2_res: Dict[str, Any], lane_id: Optional[str] = None) -> bool:
    if bool(q_v2_res.get("epistemic_conflict", False)):
        return True
    for rep in resolve_epistemic_conflict_paths(root, lane_id=lane_id):
        if not rep.is_file():
            continue
        try:
            data = json.loads(rep.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError):
            return True
        if isinstance(data, dict) and str(data.get("status", "")).strip().upper() == "HALT_EPISTEMIC_CONFLICT":
            return True
    return False


def _resolve_blind_panel_gov_fields(bp_chk: Any) -> Tuple[bool, bool, str]:
    """Estrae stato attivo, verificato e label governance dal check blind_verifier_panel."""
    if not isinstance(bp_chk, dict) or bp_chk.get("skipped", False):
        return False, False, "UNVERIFIED"
    bp_verified = bool(bp_chk.get("passed", False))
    bp_status = "VERIFIED" if bp_verified else str(bp_chk.get("blind_panel_status") or "FAIL")
    return True, bp_verified, bp_status


def _chk_gate_ok(chk: Any) -> int:
    """Restituisce 1 se il check e assente o passed=True, altrimenti 0."""
    return 1 if (not isinstance(chk, dict) or bool(chk.get("passed", True))) else 0


def _build_verify_governance_fields(root: Path, defects: Any, q_v2_res: Dict[str, Any], checks: Dict[str, Any], *, lane_id: Optional[str] = None) -> Dict[str, Any]:
    suite_chk, dast_chk = checks.get("benchmark_suite"), checks.get("dast_report")
    twin_chk, gt14_chk = checks.get("twin_manifest_parity"), checks.get("gt14_crit01_governance")
    bp_active, bp_verified, bp_status = _resolve_blind_panel_gov_fields(checks.get("blind_verifier_panel"))
    mismatches = twin_chk.get("mismatches", []) if isinstance(twin_chk, dict) else []
    out: Dict[str, Any] = {
        "failed_hard_gates": list(q_v2_res.get("failed_hard_gates", [])), "unmeasured_reasons": list(q_v2_res.get("unmeasured_reasons", [])),
        "epistemic_conflict": _has_active_epistemic_conflict(root, q_v2_res, lane_id=lane_id),
        "dast_high_findings": int(dast_chk.get("high_findings", 0)) if isinstance(dast_chk, dict) else 0,
        "twin_mismatches_count": len(mismatches) if isinstance(mismatches, list) else 0, "contract_violations_count": int(defects.contract_violations),
        "gt14_governance_ok": _chk_gate_ok(gt14_chk), "twin_parity_ok": _chk_gate_ok(twin_chk),
        "blind_panel_status": bp_status, "blind_panel_verified": bp_verified,
    }
    if bp_active:
        out["blind_panel_passed"] = 1 if bp_verified else 0
    if isinstance(suite_chk, dict) and suite_chk.get("duration_s") is not None:
        out["duration_s"] = suite_chk["duration_s"]
    return out


def finalize_ecosystem_verify_ext(
    engine: Any, root: Path, canonical_profile: str, defects: Any, delta_k: int, fitness_q: float,
    real_state_hash: str, q_v2_res: Dict[str, Any], status_str: str, passed: bool, persist_telemetry: bool,
    measured_components: List[str], unmeasured_components: List[str], checks: Dict[str, Any],
    violations: List[str], ste100_warnings: List[str], record_cls: Any, ts_now: int, *, lane_id: Optional[str] = None,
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
        engine.append_telemetry_record(record_cls(
            session_id=f"VERIFY-{ts_now}", iteration=0, mode="mode_a", defects=defects, delta_k=delta_k,
            fitness_q=fitness_q, state_hash=real_state_hash, verdict=status_str, rolled_back=False,
            q_v2=q_v2_res["q_v2"], g_hard=q_v2_res["g_hard"], delta_hard=q_v2_res["delta_hard"], certification_tier=q_v2_res["certification_tier"],
        ))
    out_payload: Dict[str, Any] = {
        "status": status_str, "passed": passed, "scope": str(root), "profile": canonical_profile, "delta_k": delta_k, "fitness_q": fitness_q,
        "q_v2": q_v2_res["q_v2"], "g_hard": q_v2_res["g_hard"], "delta_hard": q_v2_res["delta_hard"],
        "gaming_penalty": q_v2_res["gaming_penalty"], "certification_tier": q_v2_res["certification_tier"], "sort_key": q_v2_res["sort_key"],
        "has_python_diff": bool(q_v2_res.get("has_python_diff", False)), "state_hash": real_state_hash, "grounding_shield_active": True,
        "measured_components": measured_components, "unmeasured_components": unmeasured_components, "checks": checks, "violations": violations, "ste100_warnings": ste100_warnings,
    }
    out_payload.update(_build_verify_governance_fields(root, defects, q_v2_res, checks, lane_id=lane_id))
    return out_payload


_ORIG_MAP: Dict[str, Any] = {
    "is_active_2pc_dot_tmp": is_active_2pc_dot_tmp, "resolve_report_signing_hmac_key_path": resolve_report_signing_hmac_key_path,
    "sign_report_payload": sign_report_payload, "compute_staging_manifest_sha256": compute_staging_manifest_sha256,
    "_report_is_dry_run": _report_is_dry_run, "_audit_builder_ecosystem_gates": _audit_builder_ecosystem_gates,
    "build_q_v2_kwargs_ext": build_q_v2_kwargs_ext, "build_lane_optional_kwargs": build_lane_optional_kwargs,
    "resolve_audit_staging_dir": resolve_audit_staging_dir, "RSIProfileRegistry": RSIProfileRegistry,
    "compute_fitness_v2": compute_fitness_v2, "verify_ste100_compliance": verify_ste100_compliance, "audit_sast_report_payload": audit_sast_report_payload,
}


def _ev_attr(name: str, local_val: Any) -> Any:
    """Risolve dinamicamente simboli patchati su ecosystem_verify senza import circolare."""
    orig = _ORIG_MAP.get(name)
    if orig is not None and local_val is not orig:
        return local_val
    mod = sys.modules.get(f"{__package__}.ecosystem_verify") if __package__ else None
    return getattr(mod, name, local_val) if mod is not None else local_val


def _collect_overlay_rule_names(engine: Any, root: Path, cand_kw: Dict[str, Any]) -> List[str]:
    """Raccoglie i nomi file .md delle regole .agents/rules/ in Overlay Union."""
    stg_dir, _ = _ev_attr("resolve_audit_staging_dir", resolve_audit_staging_dir)(root, lane_id=cand_kw.get("lane_id"), staging_dir=cand_kw.get("staging_dir"))
    del_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(engine._load_staging_deleted_set, {}, lane_id=cand_kw.get("lane_id"), staging_dir=cand_kw.get("staging_dir"))
    deleted_rel = engine._load_staging_deleted_set(root, **del_kw) if hasattr(engine, "_load_staging_deleted_set") else set()
    rule_names: Set[str] = set()
    for base_d, is_prod in ((stg_dir / ".agents" / "rules", False), (root / ".agents" / "rules", True)):
        if not base_d.is_dir():
            continue
        for md_f in sorted(base_d.glob("*.md")):
            if not (is_prod and f".agents/rules/{md_f.name}" in deleted_rel):
                rule_names.add(md_f.name)
    return sorted(rule_names)


def _resolve_agents_rule_files(engine: Any, root: Path, cand_kw: Dict[str, Any]) -> List[Path]:
    """Risolve i path effettivi delle regole AGENTS e Root Bridge."""
    cands = [engine._resolve_candidate(root, f".agents/rules/{name}", **cand_kw) for name in _ev_attr("_collect_overlay_rule_names", _collect_overlay_rule_names)(engine, root, cand_kw)]
    if root.name == "NK_Hub":
        cands.append(root.parent / ".agents" / "AGENTS.md")
    return [p for p in cands if p.exists()]


def _audit_agents_md_budget(
    engine: Any, root: Path, verified_files: List[Path], measured_components: List[str],
    checks: Dict[str, Any], violations: List[str], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
    ste100_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> None:
    """Verifica il budget byte e la conformita STE100 di AGENTS.md."""
    cand_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
    agents_md = engine._resolve_candidate(root, ".agents/AGENTS.md", **cand_kw)
    if not agents_md.exists():
        return
    rule_files = _ev_attr("_resolve_agents_rule_files", _resolve_agents_rule_files)(engine, root, cand_kw)
    verified_files.extend([agents_md, *rule_files])
    measured_components.insert(0, "agents_md")
    agents_bytes = agents_md.stat().st_size
    combined_bytes = agents_bytes + sum(p.stat().st_size for p in rule_files)
    budget_ok = agents_bytes < 24000 and combined_bytes < 26000
    if not budget_ok:
        violations.append(f"AGENTS.md supera il limite di 24000 byte ({agents_bytes} B, combinato {combined_bytes} B).")
    agents_text = agents_md.read_text(encoding="utf-8", errors="replace")
    ste_res = (ste100_fn or _ev_attr("verify_ste100_compliance", verify_ste100_compliance))(agents_text)
    agents_ste_warnings = list(ste_res["violations"][:5]) if "[RULE-STE100]" in agents_text and not ste_res["passed"] else []
    checks["agents_md"] = {"passed": budget_ok, "agents_bytes": agents_bytes, "combined_bytes": combined_bytes, "ste100_passed": ste_res["passed"], "ste100_warnings": agents_ste_warnings}


def _scan_dirty_orphans(root: Path) -> List[str]:
    """Scansiona *.tmp/*.bak orfani esentando solo i dot-tmp 2PC < 15s con lease/write-set vivo."""
    probe_fn, dirty_orphans = _ev_attr("is_active_2pc_dot_tmp", is_active_2pc_dot_tmp), []
    scan_dirs = [d for d in (root, root / "nk_genome", root / "scripts", root / ".agents") if d.is_dir()]
    for scan_d, pat in ((d, p) for d in scan_dirs for p in ("*.tmp", "*.bak")):
        for fpath in sorted(scan_d.glob(pat)):
            if probe_fn(fpath, root):
                continue
            rel_orph = str(fpath.relative_to(root)).replace("\\", "/")
            if rel_orph not in dirty_orphans:
                dirty_orphans.append(rel_orph)
    return dirty_orphans


def _build_sast_report_kwargs(repo_root: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    """Costruisce i kwargs compatibili per audit_sast_report_payload."""
    sast_fn = _ev_attr("audit_sast_report_payload", audit_sast_report_payload)
    try:
        s_params = inspect.signature(sast_fn).parameters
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
    violations: List[str], sast_mojibake: Dict[str, Any], *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> None:
    """Valuta un report SAST esterno e aggiorna checks/violations."""
    if sast_report is None:
        return
    kw = _ev_attr("_build_sast_report_kwargs", _build_sast_report_kwargs)(repo_root, strict_verify)
    sast_fn = _ev_attr("audit_sast_report_payload", audit_sast_report_payload)
    sast_rep_chk = sast_fn(sast_report, **kw) if kw else sast_fn(sast_report)
    checks["sast_report"] = sast_rep_chk
    if sast_rep_chk.get("passed", False):
        return
    unmeasured_components.append("sast_report")
    sast_mojibake["sast_critical"] = max(int(sast_mojibake["sast_critical"]), int(sast_rep_chk.get("sast_critical", 1)))
    for sv in sast_rep_chk.get("violations", []):
        if sv not in violations:
            violations.append(sv)


def _call_scan_sast_compat(engine: Any, root: Path, sast_report: Optional[Path | str], lane_id: Optional[str], staging_dir: Optional[Path]) -> Dict[str, Any]:
    """Invoca engine._scan_sast_and_mojibake passando lane_id/staging_dir se supportati."""
    kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(engine._scan_sast_and_mojibake, {"sast_report": sast_report}, lane_id=lane_id, staging_dir=staging_dir)
    return engine._scan_sast_and_mojibake(root, **kw)


def _audit_sast_and_telemetry(
    engine: Any, root: Path, sast_report: Optional[Path | str], dast_report: Optional[Path | str],
    test_report: Optional[Dict[str, Any]], verified_files: List[Path], unmeasured_components: List[str],
    checks: Dict[str, Any], violations: List[str], lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, strict_verify: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    """Audita catena telemetrica, SAST/mojibake e flag dry-run dei report."""
    cand_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
    telemetry_file = engine._resolve_candidate(root, "nk_tracking/rsi_telemetry.jsonl", **cand_kw)
    if telemetry_file.exists():
        verified_files.append(telemetry_file)
    chain_ok, chain_count, chain_msg = engine.verify_telemetry_chain(telemetry_file)
    if not chain_ok:
        violations.append(chain_msg)
    checks["telemetry_chain"] = {"passed": chain_ok, "records_verified": chain_count, "details": chain_msg}
    sast_mojibake = _ev_attr("_call_scan_sast_compat", _call_scan_sast_compat)(engine, root, sast_report, lane_id, staging_dir)
    verified_files.extend(sast_mojibake.pop("scanned_files", []))
    _ev_attr("_apply_external_sast_report", _apply_external_sast_report)(sast_report, checks, unmeasured_components, violations, sast_mojibake, repo_root=root, strict_verify=strict_verify)
    checks["sast_and_mojibake"] = sast_mojibake
    dry_fn = _ev_attr("_report_is_dry_run", _report_is_dry_run)
    if dry_fn(sast_report) or dry_fn(dast_report) or dry_fn(test_report):
        unmeasured_components.append("UNMEASURED_DRY_RUN")
        violations.append("Report sandbox eseguito in modalita dry-run non certificabile.")
    for issue in sast_mojibake["sast_issues"]:
        if issue not in violations:
            violations.append(issue)
    violations.extend(f"{fname}: rilevato carattere di sostituzione U+FFFD vietato." for fname in sast_mojibake["mojibake_files"])
    violations.extend(f"JSON invalido: {jerr}" for jerr in sast_mojibake["invalid_json_files"])
    return chain_ok, sast_mojibake


def _compute_ecosystem_q_v2(
    root: Path, canonical_profile: str, defects: RSIDefectVector, checks: Dict[str, Any], unmeasured_components: List[str],
    ste100_warnings: List[str], *, strict_verify: bool = False, strict_unmeasured_gate: bool = False, diff_aware: bool = False,
    allowed_files: Optional[Union[str, Sequence[str]]] = None, f_holdout: int = 0, scope_creep_override: Optional[int] = None,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Calcola Q_v2(S_k) per l'ecosistema utilizzando build_q_v2_kwargs_ext."""
    kw = _ev_attr("build_q_v2_kwargs_ext", build_q_v2_kwargs_ext)(
        root, canonical_profile, defects, checks, unmeasured_components, ste100_warnings,
        strict_verify, strict_unmeasured_gate, diff_aware, allowed_files, f_holdout, scope_creep_override, lane_id=lane_id, staging_dir=staging_dir,
    )
    return _ev_attr("compute_fitness_v2", compute_fitness_v2)(defects, **kw)


def _resolve_ecosystem_status_and_pass(unmeasured_components: List[str], violations: List[str], delta_k: int, fitness_q: float, checks: Dict[str, Any], q_v2_res: Dict[str, Any], measured_components: Optional[List[str]] = None) -> Tuple[str, bool]:
    """Determina stato finale e booleano passed da G6 legacy e Q_v2."""
    if measured_components is not None and not measured_components:
        if "empty_measured_components" not in violations:
            violations.append("empty_measured_components")
        return "FAIL", False
    if unmeasured_components:
        return "UNMEASURED", False
    if violations or delta_k != 0 or fitness_q < 100.0 or not bool(checks["workspace_clean_hygiene"]["passed"]):
        return "REFINING", False
    if int(q_v2_res["g_hard"]) == 1 and float(q_v2_res.get("q_v2", 0.0)) >= 100.0 - 1e-9 and q_v2_res["certification_tier"] in ("CERTIFIED_PASS", "STATIC_PASS"):
        return "CONVERGED_OPTIMAL", True
    return ("UNMEASURED", False) if q_v2_res["certification_tier"] == "UNMEASURED" else ("REFINING", False)


def _resolve_canonical_profile(profile: str, strict_profile: bool) -> str:
    """Risolve il nome canonico del profilo RSI."""
    reg = _ev_attr("RSIProfileRegistry", RSIProfileRegistry)
    return (reg.get_strict(profile) if strict_profile else reg.get(profile)).name


def _build_builder_gate_kwargs(lane_id: Optional[str], staging_dir: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    """Costruisce i kwargs opzionali per _audit_builder_ecosystem_gates."""
    gate_fn = _ev_attr("_audit_builder_ecosystem_gates", _audit_builder_ecosystem_gates)
    builder_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(gate_fn, {}, lane_id=lane_id, staging_dir=staging_dir)
    if strict_verify:
        try:
            bg_params = inspect.signature(gate_fn).parameters
            if "strict_verify" in bg_params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in bg_params.values()):
                builder_kw["strict_verify"] = True
        except (TypeError, ValueError):
            pass
    return builder_kw


def _compute_overlay_staging_sha(root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> str:
    """Calcola SHA-256 deterministico del manifest staging overlay."""
    try:
        stg_p, norm_l = _ev_attr("resolve_audit_staging_dir", resolve_audit_staging_dir)(root, lane_id=lane_id, staging_dir=staging_dir)
        if not stg_p.is_dir():
            return ""
        return _ev_attr("compute_staging_manifest_sha256", compute_staging_manifest_sha256)(stg_p, reject_symlinks=True, exclude_lanes=(norm_l is None and stg_p.name == ".staging"))
    except (OSError, ValueError):
        return ""


def _attach_rsi_report_signature(
    out: Dict[str, Any], root: Path, *, strict_verify: bool, lane_id: Optional[str], staging_dir: Optional[Path],
    hmac_key_path: Optional[Union[str, Path]] = None, env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Applica firma HMAC al payload RSI rispettando --strict-verify."""
    eff_env = env if env is not None else os.environ
    env_key = bool(str(eff_env.get("NK_REPORT_SIGNING_HMAC_KEY_PATH", "")).strip())
    req_hmac = str(eff_env.get("NK_REQUIRE_RSI_REPORT_HMAC", "")).strip() == "1"
    try:
        key_fn = _ev_attr("resolve_report_signing_hmac_key_path", resolve_report_signing_hmac_key_path)
        key_p = key_fn(hmac_key_path) if hmac_key_path is not None else key_fn()
        key_exists = key_p.is_file()
    except (OSError, ValueError):
        key_exists = False
    if not (key_exists or env_key):
        if strict_verify and req_hmac:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append("Chiave HMAC report_signing assente per --strict-verify.")
        return out
    stg_sha = _ev_attr("_compute_overlay_staging_sha", _compute_overlay_staging_sha)(root, lane_id, staging_dir)
    try:
        return _ev_attr("sign_report_payload", sign_report_payload)("rsi", out, root, stg_sha)
    except (OSError, ValueError) as exc:
        if strict_verify:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append(f"Firma HMAC RSI fallita (fail-closed): {exc}")
        return out


_ORIG_MAP.update({
    "_collect_overlay_rule_names": _collect_overlay_rule_names, "_resolve_agents_rule_files": _resolve_agents_rule_files,
    "_build_sast_report_kwargs": _build_sast_report_kwargs, "_apply_external_sast_report": _apply_external_sast_report,
    "_call_scan_sast_compat": _call_scan_sast_compat, "_compute_overlay_staging_sha": _compute_overlay_staging_sha,
})


def _resolve_eval_root_and_flag(engine: Any, root_dir: Optional[Union[Path, bool]], run_pytest: bool) -> Tuple[bool, Path]:
    """Risolve flag pytest e workspace root compatibile con invocazione legacy bool."""
    if isinstance(root_dir, bool):
        return (bool(root_dir or run_pytest), engine.workspace_root)
    return (bool(run_pytest), Path(root_dir).resolve() if root_dir is not None else engine.workspace_root)


def _handle_missing_blind_panel(
    root: Path, strict_verify: bool, require_blind_panel: bool,
    checks: Dict[str, Any], violations: List[str], measured_components: List[str],
) -> None:
    """Gestisce il caso blind_panel_report is None in base a require_blind_panel."""
    if not require_blind_panel:
        checks["blind_verifier_panel"] = audit_blind_panel_report_payload(None, repo_root=root, require_hmac=strict_verify)
        return
    bp_chk: Dict[str, Any] = {
        "passed": False, "skipped": False, "panel_verdict": "FAIL",
        "blind_panel_status": "MISSING_REQUIRED", "blind_panel_verified": False,
        "high_findings": 1, "violations": ["Blind verifier panel obbligatorio mancante (require_blind_panel=True)."],
    }
    checks["blind_verifier_panel"] = bp_chk
    measured_components.append("blind_verifier_panel")
    violations.extend(v for v in bp_chk["violations"] if v not in violations)


def _record_blind_panel_violations(bp_chk: Dict[str, Any], violations: List[str]) -> None:
    """Appende le eventuali violazioni del blind panel evitando duplicati."""
    if not bp_chk.get("passed", False):
        violations.extend(bv for bv in bp_chk.get("violations", []) if bv not in violations)


def _audit_blind_panel_gate(
    root: Path, blind_panel_report: Optional[Any], strict_verify: bool,
    checks: Dict[str, Any], violations: List[str], measured_components: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, require_blind_panel: bool = False,
) -> None:
    if blind_panel_report is None:
        _handle_missing_blind_panel(root, strict_verify, require_blind_panel, checks, violations, measured_components)
        return
    exp_stg_sha = _ev_attr("_compute_overlay_staging_sha", _compute_overlay_staging_sha)(root, lane_id, staging_dir) or None
    bp_chk = audit_blind_panel_report_payload(
        blind_panel_report, repo_root=root, require_hmac=strict_verify, expected_staging_manifest_sha256=exp_stg_sha,
    )
    checks["blind_verifier_panel"] = bp_chk
    measured_components.append("blind_verifier_panel")
    _record_blind_panel_violations(bp_chk, violations)


def _run_gt14_governance_audit(
    root: Path, measured_components: List[str], violations: List[str], *,
    lane_id: Optional[str], staging_dir: Optional[Path], registry_indexer_cls: Optional[Any],
) -> Tuple[List[str], Dict[str, Any]]:
    if registry_indexer_cls is not None:
        idx_inst = instantiate_with_lane(registry_indexer_cls, root, lane_id=lane_id, staging_dir=staging_dir)
        gt14_chk = idx_inst.verify_gt14_crit01_governance()
        gt14_issues = list(gt14_chk.get("issues", []))
        violations.extend(gt14_issues)
        measured_components.append("gt14_crit01_governance")
        return gt14_issues, gt14_chk
    return _audit_gt14_governance(root, measured_components, violations, **build_lane_optional_kwargs(_audit_gt14_governance, {}, lane_id=lane_id, staging_dir=staging_dir))


def _audit_intake_and_density_gate(
    root: Path, intake_trace: bool, intake_spec: Optional[Union[str, Path]],
    checks: Dict[str, Any], violations: List[str], measured_components: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> None:
    if not intake_trace and intake_spec is None:
        return
    from _internal.rsi_convergence_engine.intake_trace import audit_intake_traceability, audit_overlay_monkeypatch_density

    stg_p, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    eff_stg = stg_p if stg_p.is_dir() else None
    tr_chk = audit_intake_traceability(root, staging_dir=eff_stg, intake_spec_path=intake_spec, require_spec=True)
    dn_chk = audit_overlay_monkeypatch_density(root, staging_dir=eff_stg)
    checks["intake_trace"], checks["monkeypatch_density"] = tr_chk, dn_chk
    measured_components.extend(("intake_trace", "monkeypatch_density"))
    for chk in (tr_chk, dn_chk):
        if not chk.get("passed", False):
            violations.extend(v for v in chk.get("violations", []) if v not in violations)


def verify_ecosystem_impl(
    engine: Any, root_dir: Optional[Path] = None, run_pytest: bool = False, profile: str = "code_rsi",
    benchmark_suite: Optional[str] = None, sast_report: Optional[Path | str] = None, strict_verify: bool = False,
    persist_telemetry: bool = False, test_report: Optional[Dict[str, Any]] = None, dast_report: Optional[Path | str] = None,
    mutation_report: Optional[Any] = None, allowed_files: Optional[Union[str, Sequence[str]]] = None, scan_prod_frontend: bool = False,
    coverage_report: Optional[Path | str] = None, strict_profile: bool = False, diff_aware: bool = False,
    allow_injected_test_report: bool = True, strict_unmeasured_gate: bool = False, lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None, with_coverage: bool = False, blind_panel_report: Optional[Any] = None,
    hmac_key_path: Optional[Union[str, Path]] = None, ste100_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    registry_indexer_cls: Optional[Any] = None, env: Optional[Mapping[str, str]] = None,
    require_blind_panel: bool = False, intake_trace: bool = False, intake_spec: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Esegue la verifica completa Guardia G6 sull'ecosistema con Overlay Union e Q_v2."""
    should_run_pytest, root = _resolve_eval_root_and_flag(engine, root_dir, run_pytest)
    canonical_profile = _resolve_canonical_profile(profile, strict_profile)
    violations, checks, verified_files, unmeasured_components = [], {}, [], []
    measured_components: List[str] = ["skills_and_markdown", "cli_flags_cove", "telemetry_chain", "sast_and_mojibake", "workspace_clean_hygiene"]
    _audit_agents_md_budget(engine, root, verified_files, measured_components, checks, violations, lane_id=lane_id, staging_dir=staging_dir, ste100_fn=ste100_fn)
    md_chk = _audit_markdown_docs(engine, root, canonical_profile, verified_files, violations, **build_lane_optional_kwargs(_audit_markdown_docs, {}, lane_id=lane_id, staging_dir=staging_dir))
    checks["skills_and_markdown"], broken_links = md_chk, md_chk["broken_links"]
    ste100_warnings = list(checks.get("agents_md", {}).get("ste100_warnings", [])) + list(md_chk.get("ste100_warnings", []))
    cove_res = engine.verify_cli_flags_cove(root, **build_lane_optional_kwargs(engine.verify_cli_flags_cove, {}, lane_id=lane_id, staging_dir=staging_dir))
    checks["cli_flags_cove"] = cove_res
    violations.extend(f"Flag CLI non valido: {inv}" for inv in cove_res["invalid_flags"])
    chain_ok, sast_mojibake = _audit_sast_and_telemetry(engine, root, sast_report, dast_report, test_report, verified_files, unmeasured_components, checks, violations, lane_id=lane_id, staging_dir=staging_dir, strict_verify=strict_verify)
    hallucinated_refs_count, tas_chk = audit_tas_reports_impl(engine, root, verified_files, violations, **build_lane_optional_kwargs(audit_tas_reports_impl, {}, lane_id=lane_id, staging_dir=staging_dir))
    checks["tas_report_grounding"] = tas_chk
    gt14_issues, gt14_chk = _run_gt14_governance_audit(root, measured_components, violations, lane_id=lane_id, staging_dir=staging_dir, registry_indexer_cls=registry_indexer_cls)
    checks["gt14_crit01_governance"] = gt14_chk
    builder_defects = _audit_builder_ecosystem_gates(root, mutation_report, measured_components, unmeasured_components, checks, violations, allowed_files=allowed_files, scan_prod_frontend=scan_prod_frontend, dast_report=dast_report, coverage_report=coverage_report, profile=canonical_profile, **_build_builder_gate_kwargs(lane_id, staging_dir, strict_verify))
    _audit_blind_panel_gate(root, blind_panel_report, strict_verify, checks, violations, measured_components, lane_id=lane_id, staging_dir=staging_dir, require_blind_panel=require_blind_panel)
    _audit_intake_and_density_gate(root, intake_trace, intake_spec, checks, violations, measured_components, lane_id=lane_id, staging_dir=staging_dir)
    f_holdout = evaluate_holdout_gate_ext(engine, root, strict_verify, checks.get("dast_report"), checks, violations, lane_id=lane_id, staging_dir=staging_dir)
    dirty_orphans = _scan_dirty_orphans(root)
    checks["workspace_clean_hygiene"] = {"passed": not dirty_orphans, "dirty_files": dirty_orphans}
    if dirty_orphans:
        violations.append(f"File temporanei/orfani rilevati nel workspace: {dirty_orphans}")
    bench_failed, bench_passed, bench_total = evaluate_benchmark_suite_gate(engine=engine, root=root, test_report=test_report, benchmark_suite=benchmark_suite, should_run_pytest=should_run_pytest, strict_verify=strict_verify, measured_components=measured_components, unmeasured_components=unmeasured_components, checks=checks, violations=violations, allow_injected_in_strict=allow_injected_test_report, lane_id=lane_id, staging_dir=staging_dir, with_coverage=with_coverage)
    ste100_drift = len(ste100_warnings) if strict_verify else 0
    if ste100_drift > 0:
        violations.extend(ste100_warnings)
    defects = RSIDefectVector(
        sast_critical=int(sast_mojibake["sast_critical"]), hallucinated_refs=hallucinated_refs_count, tests_failed=bench_failed, tests_passed=bench_passed, tests_total=bench_total,
        contract_violations=(len(cove_res["invalid_flags"]) + int(sast_mojibake["mojibake_count"]) + int(sast_mojibake["invalid_json_count"]) + len(gt14_issues) + len(dirty_orphans) + (0 if chain_ok else 1)),
        high_findings=builder_defects["high"], medium_findings=builder_defects["medium"], low_findings=builder_defects["low"], semantic_drift_findings=builder_defects["semantic_drift"],
        doc_drift=len(broken_links) + len(md_chk.get("phantom_scripts", [])) + ste100_drift, measured_components=measured_components, unmeasured_components=unmeasured_components,
    )
    delta_k, fitness_q, real_state_hash = engine.compute_delta(defects, profile=canonical_profile), engine.compute_fitness(defects, profile=canonical_profile), engine.compute_files_state_hash(verified_files)
    q_v2_res = _compute_ecosystem_q_v2(root, canonical_profile, defects, checks, unmeasured_components, ste100_warnings, strict_verify=strict_verify, strict_unmeasured_gate=strict_unmeasured_gate, diff_aware=diff_aware, allowed_files=allowed_files, f_holdout=f_holdout, scope_creep_override=builder_defects.get("scope_creep"), lane_id=lane_id, staging_dir=staging_dir)
    status_str, passed = _resolve_ecosystem_status_and_pass(unmeasured_components, violations, delta_k, fitness_q, checks, q_v2_res, measured_components=measured_components)
    out = finalize_ecosystem_verify_ext(engine, root, canonical_profile, defects, delta_k, fitness_q, real_state_hash, q_v2_res, status_str, passed, persist_telemetry, measured_components, unmeasured_components, checks, violations, ste100_warnings, RSIIterationRecord, int(time.time()), lane_id=lane_id)
    if lane_id is not None:
        out["lane_id"] = lane_id
    return _attach_rsi_report_signature(out, root, strict_verify=strict_verify, lane_id=lane_id, staging_dir=staging_dir, hmac_key_path=hmac_key_path, env=env)


__all__ = ["_audit_gt14_governance", "_audit_markdown_docs", "_audit_quality_and_frontend", "_audit_twin_manifest_parity", "_report_is_dry_run", "verify_ecosystem_impl"]
