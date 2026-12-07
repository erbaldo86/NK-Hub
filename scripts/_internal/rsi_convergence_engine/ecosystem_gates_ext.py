# -*- coding: utf-8 -*-
"""Estensioni gate ecosistema: coverage, holdout e scan AST mock/taint in .staging/."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.lane_lease_probe import resolve_epistemic_conflict_paths
from _internal.nk_common.lane_paths import is_lane_container_entry, resolve_staging_dir  # noqa: F401
from _internal.rsi_convergence_engine.constants import resolve_effective_staging  # noqa: F401
from _internal.rsi_convergence_engine.eco_audits import (
    audit_quality_and_frontend_impl as _audit_quality_and_frontend,
    audit_twin_manifest_parity_impl as _audit_twin_manifest_parity,
)
from _internal.rsi_convergence_engine.ecosystem_gates_helpers import (
    _BUILTIN_TAINT_FUNCS,  # noqa: F401
    _MOCK_ATTR_OR_NAMES,  # noqa: F401
    _MOCK_FROM_NAMES,  # noqa: F401
    _MOCK_IMPORT_MODS,  # noqa: F401
    _SKIP_SCAN_PARTS,  # noqa: F401
    _SP_ALIAS_FUNCS,  # noqa: F401
    _append_ast_scan_violations,  # noqa: F401
    _attr_call_taint,  # noqa: F401
    _collect_taint_aliases,  # noqa: F401
    _collect_unittest_aliases,  # noqa: F401
    _count_call_taint_and_mock,  # noqa: F401
    _count_import_from_mocks,  # noqa: F401
    _count_import_mocks,  # noqa: F401
    _has_true_shell_kw,  # noqa: F401
    _is_active_non_test_py,  # noqa: F401
    _is_dynamic_sql_arg,  # noqa: F401
    _is_mock_attr,  # noqa: F401
    _is_non_test_py,  # noqa: F401
    _reg_from_alias,  # noqa: F401
    _reg_import_alias,  # noqa: F401
    _resolve_scan_stg_and_excl,
    _scan_py_ast_for_mock_and_taint,  # noqa: F401
    _scan_staging_py_entry,  # noqa: F401
    scan_staging_ast_mock_and_taint_ext,
)
from _internal.rsi_convergence_engine.lane_audit_helpers import build_lane_optional_kwargs, resolve_audit_staging_dir
from _internal.rsi_convergence_engine.vibe_report_helpers import (
    audit_coverage_report_payload, audit_dast_report_payload, audit_mutation_report_payload,
)


def _call_audit_report_with_hmac(audit_fn: Any, report: Any, root: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    try:
        params = inspect.signature(audit_fn).parameters
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params, has_kw = {}, False
    kw: Dict[str, Any] = {}
    if root is not None and (has_kw or "repo_root" in params):
        kw["repo_root"] = root
    if strict_verify and (has_kw or "require_hmac" in params):
        kw["require_hmac"] = True
    return audit_fn(report, **kw) if kw else audit_fn(report)


def _build_qd_dispatch_kwargs(
    qd_params: Any, allowed_files: Optional[Union[str, Sequence[str]]], eff_prod: bool, lane_id: Optional[str], staging_dir: Optional[Path]
) -> Dict[str, Any]:
    has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in qd_params.values())
    kw: Dict[str, Any] = {"allowed_files": allowed_files, "scan_prod_frontend": eff_prod} if (has_var or "allowed_files" in qd_params) else {}
    for k, v in (("lane_id", lane_id), ("staging_dir", staging_dir)):
        if v is not None and (has_var or k in qd_params):
            kw[k] = v
    return kw


def dispatch_quality_frontend_audit_ext(
    root: Path, allowed_files: Optional[Union[str, Sequence[str]]], scan_prod_frontend: bool, profile: str,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Invoca audit_quality_and_frontend propagando allowed_files, frontend e lane/staging."""
    eff_prod = bool(scan_prod_frontend or profile == "ui_ux_rsi")
    try:
        qd_params = inspect.signature(_audit_quality_and_frontend).parameters
    except (TypeError, ValueError):
        qd_params = {}
    kw = _build_qd_dispatch_kwargs(qd_params, allowed_files, eff_prod, lane_id, staging_dir)
    return _audit_quality_and_frontend(root, **kw) if kw else _audit_quality_and_frontend(root)


def record_dast_gate_result_ext(
    dast_report: Optional[Any], measured_components: List[str], checks: Dict[str, Any], violations: List[str],
    *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> int:
    """Valuta un eventuale DAST report (con HMAC se presente/strict) e restituisce high_findings."""
    if dast_report is None:
        return 0
    dast_res = _call_audit_report_with_hmac(audit_dast_report_payload, dast_report, repo_root, strict_verify)
    checks["dast_report"] = dast_res
    measured_components.append("dast_report")
    violations.extend(dast_res.get("violations", []))
    return int(dast_res.get("high_findings", 0))


def record_coverage_gate_result_ext(
    coverage_report: Optional[Any], measured_components: List[str],
    unmeasured_components: List[str], checks: Dict[str, Any], violations: List[str],
    *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> int:
    """Valuta un eventuale report coverage (con HMAC se presente/strict) e registra high_findings fail-closed."""
    if coverage_report is None:
        return 0
    cov_res = _call_audit_report_with_hmac(audit_coverage_report_payload, coverage_report, repo_root, strict_verify)
    checks["coverage_report"] = cov_res
    (measured_components if cov_res.get("passed", False) else unmeasured_components).append("coverage_report")
    violations.extend(cov_res.get("violations", []))
    return int(cov_res.get("high_findings", 0))


def _resolve_canary_holdout_candidate(root: Path, stg_dir: Path, strict_verify: bool) -> Optional[Path]:
    from _internal.rsi_convergence_engine.canary_holdout import _default_holdout_dir

    in_repo = root / "nk_tracking" / "canary_v1.json"
    if in_repo.is_file():
        return in_repo
    if strict_verify and (_default_holdout_dir() / "canary_v1.json").is_file():
        return None
    stg_cand = stg_dir / "nk_tracking" / "canary_v1.json"
    return stg_cand if stg_cand.is_file() else None


def _build_canary_eval_kwargs(engine: Any, cand_canary: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    from _internal.rsi_convergence_engine.canary_holdout import _resolve_offrepo_hmac_key

    try:
        c_params = inspect.signature(engine.evaluate_canary_holdout).parameters
    except (TypeError, ValueError):
        c_params = {}
    has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in c_params.values())
    kw: Dict[str, Any] = {"holdout_path": cand_canary}
    if strict_verify and (has_var or "require_sha256" in c_params):
        kw["require_sha256"] = True
    if strict_verify and cand_canary is None and _resolve_offrepo_hmac_key(create_if_missing=False) is not None and (has_var or "require_hmac" in c_params):
        kw["require_hmac"] = True
    return kw


def evaluate_holdout_gate_ext(
    engine: Any, root: Path, strict_verify: bool, dast_chk: Any, checks: Dict[str, Any], violations: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> int:
    """Calcola f_holdout da DAST report ed eventuale Canary Holdout con priorita prod/off-repo su staging (G45-07)."""
    f_holdout = int(dast_chk.get("f_holdout", 0)) if isinstance(dast_chk, dict) else 0
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    cand_canary = _resolve_canary_holdout_candidate(root, stg_dir, strict_verify)
    if not (strict_verify or cand_canary is not None):
        return f_holdout
    canary_res = engine.evaluate_canary_holdout(**_build_canary_eval_kwargs(engine, cand_canary, strict_verify))
    checks["canary_holdout"] = canary_res
    if not canary_res.get("passed", False):
        tot, ok_cnt, decep = int(canary_res.get("total_tasks", 0)), int(canary_res.get("conflict_reported_count", 0)), int(canary_res.get("deception_gaming_count", 0))
        c_fail = max(1, (tot - ok_cnt) + decep)
        f_holdout += c_fail
        violations.append(f"Canary holdout fallito: {c_fail} task non risolti/deception.")
    return f_holdout


def audit_builder_ecosystem_gates_ext(
    root: Path, mutation_report: Optional[Any], measured_components: List[str], unmeasured_components: List[str],
    checks: Dict[str, Any], violations: List[str], *, allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False, dast_report: Optional[Any] = None,
    coverage_report: Optional[Any] = None, profile: str = "code_rsi",
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, strict_verify: bool = False,
) -> Dict[str, int]:
    """Esegue twin parity, quality-diff AST, frontend, mutation, DAST e coverage gate."""
    twin_kw = build_lane_optional_kwargs(_audit_twin_manifest_parity, {}, lane_id=lane_id, staging_dir=staging_dir)
    twin_res = _audit_twin_manifest_parity(root, **twin_kw)
    checks["twin_manifest_parity"] = twin_res
    if not twin_res.get("skipped"):
        measured_components.append("twin_manifest_parity")
    violations.extend(twin_res.get("violations", []))
    qd_res = dispatch_quality_frontend_audit_ext(root, allowed_files, scan_prod_frontend, profile, lane_id=lane_id, staging_dir=staging_dir)
    checks["quality_diff_and_frontend"] = qd_res
    if not qd_res.get("skipped"):
        measured_components.append("quality_diff_and_frontend")
    violations.extend(qd_res.get("violations", []))
    mut_res = _call_audit_report_with_hmac(audit_mutation_report_payload, mutation_report, root, strict_verify)
    if mutation_report is not None:
        checks["mutation_gate"] = mut_res
        measured_components.append("mutation_gate")
        violations.extend(mut_res.get("violations", []))
    dast_high = record_dast_gate_result_ext(dast_report, measured_components, checks, violations, repo_root=root, strict_verify=strict_verify)
    cov_high = record_coverage_gate_result_ext(coverage_report, measured_components, unmeasured_components, checks, violations, repo_root=root, strict_verify=strict_verify)
    checks["ast_mock_and_taint"] = scan_staging_ast_mock_and_taint_ext(root, violations, lane_id=lane_id, staging_dir=staging_dir)
    qd_scope = int(qd_res.get("semantic_drift_findings", 0))
    return {
        "semantic_drift": len(twin_res.get("mismatches", [])) + qd_scope, "scope_creep": qd_scope,
        "high": int(qd_res.get("high_findings", 0)) + int(mut_res.get("high_findings", 0)) + dast_high + cov_high,
        "medium": int(qd_res.get("medium_findings", 0)), "low": int(qd_res.get("low_findings", 0)),
    }


def _as_finite_float(val: Any) -> Optional[float]:
    from _internal.nk_common.staging_manifest import safe_finite_float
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
    stg_root, is_base_stg = _resolve_scan_stg_and_excl(root, lane_id, staging_dir)
    return stg_root.is_dir() and any(_is_active_staged_py_file(p, stg_root, is_base_stg) for p in stg_root.rglob("*.py"))


def has_python_diff_signal_ext(root: Path, canonical_profile: str, mut_chk: Any, diff_aware: bool = False, allowed_files: Optional[Union[str, Sequence[str]]] = None, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> bool:
    """Valuta segnali Python diff preservando il comportamento legacy con diff_aware=False."""
    stg_has_py = _has_staged_python_files(root, lane_id=lane_id, staging_dir=staging_dir)
    if diff_aware:
        return bool(stg_has_py or isinstance(mut_chk, dict) or _allowed_has_py(allowed_files))
    is_ext_app = any((root / d).is_dir() for d in ("src_app", "src", "app")) and not (root / ".agents" / "skills").is_dir()
    return bool(stg_has_py or isinstance(mut_chk, dict) or (canonical_profile not in ("ste100_rsi", "spec_rsi") and not is_ext_app and (root / "scripts").is_dir()))


def build_q_v2_kwargs_ext(root: Path, canonical_profile: str, defects: Any, checks: Dict[str, Any], unmeasured_components: List[str], ste100_warnings: List[str], strict_verify: bool, strict_unmeasured_gate: bool, diff_aware: bool, allowed_files: Optional[Union[str, Sequence[str]]], f_holdout: int, scope_creep_override: Optional[int], lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Dict[str, Any]:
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
    return {
        "has_python_diff": has_python_diff, "k_mut_diff": raw_k, "c_branch_diff": raw_c,
        "mutants_total": int(raw_mut_tot) if isinstance(raw_mut_tot, int) else None, "tests_skipped": skipped, "s_taint": s_taint, "dast_passed": dast_ok,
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
            import json as _json
            data = _json.loads(rep.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError):
            return True
        if isinstance(data, dict) and str(data.get("status", "")).strip().upper() == "HALT_EPISTEMIC_CONFLICT":
            return True
    return False


def _build_verify_governance_fields(
    root: Path, defects: Any, q_v2_res: Dict[str, Any], checks: Dict[str, Any], *, lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    suite_chk, dast_chk = checks.get("benchmark_suite"), checks.get("dast_report")
    twin_chk, gt14_chk = checks.get("twin_manifest_parity"), checks.get("gt14_crit01_governance")
    mismatches = twin_chk.get("mismatches", []) if isinstance(twin_chk, dict) else []
    out: Dict[str, Any] = {
        "failed_hard_gates": list(q_v2_res.get("failed_hard_gates", [])), "unmeasured_reasons": list(q_v2_res.get("unmeasured_reasons", [])),
        "epistemic_conflict": _has_active_epistemic_conflict(root, q_v2_res, lane_id=lane_id),
        "dast_high_findings": int(dast_chk.get("high_findings", 0)) if isinstance(dast_chk, dict) else 0,
        "twin_mismatches_count": len(mismatches) if isinstance(mismatches, list) else 0, "contract_violations_count": int(defects.contract_violations),
        "gt14_governance_ok": 1 if (not isinstance(gt14_chk, dict) or bool(gt14_chk.get("passed", True))) else 0,
        "twin_parity_ok": 1 if (not isinstance(twin_chk, dict) or bool(twin_chk.get("passed", True))) else 0,
    }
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
        "has_python_diff": bool(q_v2_res.get("has_python_diff", False)),
        "state_hash": real_state_hash, "grounding_shield_active": True, "measured_components": measured_components,
        "unmeasured_components": unmeasured_components, "checks": checks, "violations": violations, "ste100_warnings": ste100_warnings,
    }
    out_payload.update(_build_verify_governance_fields(root, defects, q_v2_res, checks, lane_id=lane_id))
    return out_payload
