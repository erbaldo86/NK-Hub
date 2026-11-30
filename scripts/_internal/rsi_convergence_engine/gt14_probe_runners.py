# -*- coding: utf-8 -*-
"""Runner delle sonde AST Guard, DAST overlay, Quality Baseline e mutation per GT-14."""

from __future__ import annotations

import importlib, importlib.util, inspect, sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.isolated_test_runner import is_temp_workspace
from _internal.rsi_convergence_engine.constants import _scripts_dir, _workspace_root
from _internal.rsi_convergence_engine.lane_audit_helpers import (
    build_lane_optional_kwargs, collect_lane_script_dirs, is_active_staged_py,
)
from _internal.rsi_convergence_engine.probe_cache_helpers import cached_bundle_test_measure, cached_dast_overlay_probe
from _internal.rsi_convergence_engine.vibe_report_helpers import audit_dast_report_payload


def _is_valid_staged_py(py_file: Path, stg_dir: Path, excl_lanes: Optional[bool] = None) -> bool:
    return is_active_staged_py(py_file, stg_dir, (stg_dir.name == ".staging") if excl_lanes is None else bool(excl_lanes))


def _collect_ast_guard_targets(root: Path, stg_dir: Path, excl_lanes: Optional[bool] = None) -> Tuple[List[Path], str]:
    """Raccoglie i file .py target da .staging/ o da produzione scripts/ e tests/."""
    staged_py = sorted(p for p in stg_dir.rglob("*.py") if _is_valid_staged_py(p, stg_dir, excl_lanes)) if stg_dir.is_dir() else []
    if staged_py:
        return staged_py, "staging"
    prod_py: List[Path] = []
    for sub in ("scripts", "tests"):
        sub_dir = root / sub
        if sub_dir.is_dir():
            prod_py.extend(sorted(p for p in sub_dir.rglob("*.py") if p.is_file() and "__pycache__" not in p.parts))
    return prod_py, "production_scripts_and_tests"


def _count_live_overlay_skills(root: Path, stg_dir: Path) -> int:
    """Conta le skill uniche presenti tra produzione e .staging/."""
    skill_names = set()
    for base in (root / ".agents" / "skills", stg_dir / ".agents" / "skills"):
        if base.is_dir():
            for sk in base.iterdir():
                if sk.is_dir() and (sk / "SKILL.md").is_file():
                    skill_names.add(sk.name)
    return len(skill_names)


def _run_ast_guard_probe(
    root: Path, stg_dir: Path, load_probe_fn: Callable[..., Any], *, lane_id: Optional[str] = None, excl_lanes: Optional[bool] = None,
) -> Dict[str, Any]:
    """Esegue la sonda AST Guard sui file staged o di produzione."""
    py_targets, ast_scope = _collect_ast_guard_targets(root, stg_dir, excl_lanes=excl_lanes)
    if not py_targets:
        return {"passed": True, "skipped": True, "files_scanned": 0, "scope": "empty", "reason": "no_python_files_found"}
    try:
        agv_mod = load_probe_fn(root, "ast_guard_validator", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        validator_cls, total_v, total_sast, ag_issues = agv_mod.ASTGuardValidator, 0, 0, []
        for py_file in py_targets:
            post_code = py_file.read_text(encoding="utf-8")
            prod_counter = agv_mod._resolve_production_counterpart(py_file, root)
            pre_code = prod_counter.read_text(encoding="utf-8") if prod_counter is not None else post_code
            rep = validator_cls.validate_code_edit(pre_code, post_code, target_file=py_file.as_posix())
            total_sast += int(rep.metrics.get("sast_violations_count", 0))
            if not rep.is_valid:
                total_v += len(rep.violations)
                ag_issues.extend(f"{py_file.name}: {v.message}" for v in rep.violations[:5])
        return {"passed": total_v == 0, "skipped": False, "scope": ast_scope, "files_scanned": len(py_targets), "total_violations": total_v, "sast_critical": total_sast, "issues": ag_issues}
    except Exception as exc:
        return {"passed": False, "skipped": False, "scope": ast_scope, "files_scanned": len(py_targets), "error": f"ast_guard error: {exc}"}


def _audit_external_dast_probe(
    dast_report: Optional[Union[str, Path]], *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> Dict[str, Any]:
    """Audita un report DAST Shadow Sandbox esterno in modalita fail-closed (con HMAC)."""
    if dast_report is None:
        return {"passed": True, "skipped": True}
    ext_res = audit_dast_report_payload(dast_report, repo_root=repo_root, require_hmac=strict_verify)
    ext_res["source"] = "external_dast_report"
    return ext_res


def _build_dast_test_report(dast_res: Any) -> Optional[Dict[str, Any]]:
    """Estrae i campi test_report dal dizionario risultato di dast_sandbox_runner."""
    dast_pt = dast_res.get("pytest", {}) if isinstance(dast_res, dict) else {}
    if not (isinstance(dast_pt, dict) and dast_pt.get("executed")):
        return None
    rep: Dict[str, Any] = {
        "tests_passed": int(dast_pt.get("tests_passed", 0)), "tests_failed": int(dast_pt.get("tests_failed", 0)),
        "tests_skipped": int(dast_pt.get("tests_skipped", 0)), "tests_total": int(dast_pt.get("tests_total", 0)),
        "xfailed_count": int(dast_pt.get("xfailed_count", dast_pt.get("xfailed", 0))),
        "deselected_count": int(dast_pt.get("deselected_count", dast_pt.get("deselected", 0))),
    }
    for opt_k in ("duration_s", "pytest_coverage_duration_s", "diff_branch_coverage_pct", "branch_coverage_pct", "statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct"):
        if opt_k in dast_pt and dast_pt.get(opt_k) is not None:
            rep[opt_k] = dast_pt[opt_k]
    return rep


def _exec_dast_overlay_uncached(root: Path, stg_dir: Path, load_probe_fn: Callable[..., Any], lane_id: Optional[str], verify_holdout: bool) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    try:
        dast_mod = load_probe_fn(root, "dast_sandbox_runner", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        base_kw = {"repo_root": root, "staging_dir": stg_dir, "profile": "evaluator" if verify_holdout else "builder", "verify_holdout": verify_holdout}
        dast_res = dast_mod.run_staging_shadow_verification(**build_lane_optional_kwargs(dast_mod.run_staging_shadow_verification, base_kw, lane_id=lane_id))
        return dast_res, _build_dast_test_report(dast_res)
    except Exception as exc:
        return {"passed": False, "status": "ERROR", "error": f"dast_overlay error: {exc}"}, None


def _run_dast_probe(
    root: Path, stg_dir: Path, with_dast: bool, load_probe_fn: Callable[..., Any],
    dast_report: Optional[Union[str, Path]] = None, lane_id: Optional[str] = None, strict_verify: bool = False,
    *, verify_holdout: bool = True,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Esegue la sonda DAST overlay in shadow sandbox con verify_holdout=True esplicito."""
    if not with_dast:
        return _audit_external_dast_probe(dast_report, repo_root=root, strict_verify=strict_verify), None
    return cached_dast_overlay_probe(
        root, stg_dir, None, bool(verify_holdout), bool(verify_holdout), bool(strict_verify),
        lambda: _exec_dast_overlay_uncached(root, stg_dir, load_probe_fn, lane_id, bool(verify_holdout)),
        lane_id=lane_id,
    )


def _pick_probe_num(bench_res: Dict[str, Any], dast_report: Optional[Dict[str, Any]], key: str) -> Optional[float]:
    val = bench_res.get(key)
    if val is None and isinstance(dast_report, dict):
        val = dast_report.get(key)
    return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None


def _extract_bench_live_fields(bench_res: Dict[str, Any], dast_test_report: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], float]:
    t_pass, t_fail = int(bench_res.get("tests_passed", 0)), int(bench_res.get("tests_failed", 0))
    t_skip = int(bench_res.get("tests_skipped", bench_res.get("skipped_count", 0)))
    t_tot = int(bench_res.get("tests_total", t_pass + t_fail + t_skip))
    pass_rate = round((float(t_pass) / float(t_tot)) * 100.0, 2) if t_tot > 0 else 0.0
    out: Dict[str, Any] = {"total_golden_tests": t_tot, "unit_tests_total": t_tot, "unit_tests_passed": t_pass, "unit_tests_pass_pct": pass_rate, "pass_rate_pct": pass_rate, "failed_tests": t_fail, "tests_skipped": t_skip}
    if (dur := _pick_probe_num(bench_res, dast_test_report, "duration_s")) is not None:
        out["pytest_duration_s"] = dur
    for opt_k in ("pytest_coverage_duration_s", "diff_branch_coverage_pct", "branch_coverage_pct", "statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct"):
        if (opt_v := _pick_probe_num(bench_res, dast_test_report, opt_k)) is not None:
            out[opt_k] = opt_v
    return out, pass_rate


def _extract_probe_live_metrics(
    root: Path, stg_dir: Path, probes: Dict[str, Any], dast_test_report: Optional[Dict[str, Any]], strict_verify: bool
) -> Tuple[Dict[str, Any], bool, float]:
    """Estrae le metriche live misurate dalle sonde AST/RSI/DAST."""
    rsi_res = probes.get("rsi_verify", {})
    bench_res = rsi_res.get("checks", {}).get("benchmark_suite", {}) if isinstance(rsi_res, dict) else {}
    live_tests_measured = bool(isinstance(bench_res, dict) and bench_res.get("executed"))
    cur_metrics, pass_rate = _extract_bench_live_fields(bench_res, dast_test_report) if live_tests_measured else ({}, 0.0)
    skills_count = _count_live_overlay_skills(root, stg_dir)
    if skills_count > 0:
        cur_metrics["skills_audited"] = skills_count
    if not probes.get("ast_guard", {}).get("skipped", True):
        cur_metrics["sast_critical_violations"] = int(probes["ast_guard"].get("sast_critical", 0))
    if isinstance(rsi_res, dict) and "delta_k" in rsi_res:
        cur_metrics["rsi_residual_delta"] = int(rsi_res.get("delta_k", 0))
        if live_tests_measured or strict_verify:
            cur_metrics["rsi_convergence_score"] = float(rsi_res.get("fitness_q", 0.0))
    return cur_metrics, live_tests_measured, pass_rate


def _run_quality_baseline_probe(
    root: Path, stg_dir: Path, probes: Dict[str, Any], dast_test_report: Optional[Dict[str, Any]],
    load_probe_fn: Callable[..., Any], strict_verify: bool = False, *, lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica compliance dando priorita al quality_baseline.json di produzione rispetto a .staging/ (G45-07)."""
    try:
        qbm_mod = load_probe_fn(root, "quality_baseline_manager", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        prod_bl, stg_bl = root / "nk_tracking" / "quality_baseline.json", stg_dir / "nk_tracking" / "quality_baseline.json"
        bl_path = prod_bl if prod_bl.is_file() else stg_bl
        if not bl_path.is_file():
            return {"passed": False, "status": "MISSING", "baseline_path": str(bl_path), "details": "quality_baseline.json non trovato."}
        cur_metrics, live_tests_measured, pass_rate = _extract_probe_live_metrics(root, stg_dir, probes, dast_test_report, strict_verify)
        comp_res = qbm_mod.check_baseline_compliance(str(bl_path), cur_metrics, allow_ratchet_down=False)
        qb_passed = bool(live_tests_measured and pass_rate >= 100.0 and comp_res.get("verdict") == "PASS")
        details = "Suite test non misurata dal vivo: esegui con --strict-verify o --with-dast." if (not live_tests_measured and comp_res.get("verdict") == "PASS") else comp_res.get("details", "")
        return {
            "passed": qb_passed, "status": comp_res.get("status", "SUCCESS") if live_tests_measured else "UNMEASURED",
            "verdict": comp_res.get("verdict", "FAIL") if live_tests_measured else "UNMEASURED",
            "baseline_path": str(bl_path), "pass_rate_pct": pass_rate, "live_tests_measured": live_tests_measured,
            "schema_valid": bool(cur_metrics), "metrics_checked": comp_res.get("metrics_checked", 0),
            "regressions": comp_res.get("regressions", []), "details": details,
        }
    except Exception as exc:
        return {"passed": False, "status": "ERROR", "details": f"quality_baseline error: {exc}"}


def _load_probe_module(root: Path, mod_name: str, *, lane_id: Optional[str] = None) -> Any:
    """Carica un modulo sonda privilegiando lane/.staging/ rispetto alla produzione."""
    for d in collect_lane_script_dirs(root, _scripts_dir, _workspace_root, lane_id=lane_id):
        fpath = d / f"{mod_name}.py"
        if not fpath.is_file():
            continue
        if str(d) not in sys.path:
            sys.path.insert(0, str(d))
        existing = sys.modules.get(mod_name)
        if existing is not None and getattr(existing, "__file__", None):
            try:
                if Path(str(existing.__file__)).resolve() == fpath.resolve():
                    return existing
            except OSError:
                pass
        spec = importlib.util.spec_from_file_location(mod_name, str(fpath))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
            return mod
    return importlib.import_module(mod_name)


def _collect_staged_py_files(stg_dir: Path, excl_lanes: bool) -> List[Path]:
    return sorted(p for p in stg_dir.rglob("*.py") if _is_valid_staged_py(p, stg_dir, excl_lanes)) if stg_dir.is_dir() else []


def _build_bundle_mutation_specs(root: Path, stg_dir: Path, staged_py: Sequence[Path], tgs: Any) -> List[Tuple[str, List[str]]]:
    mf = tgs.load_manifest(root)
    specs: List[Tuple[str, List[str]]] = []
    for p in staged_py:
        rel = p.relative_to(stg_dir).as_posix()
        if not rel.startswith("scripts/") or rel.startswith("scripts/schemas/"):
            continue
        gid = tgs.map_script_to_grid(rel, mf)
        if not gid:
            continue
        tfile = f"tests/test_{str(gid).lower()}_fast.py"
        if (root / tfile).is_file() or (stg_dir / tfile).is_file():
            specs.append((rel, [tfile]))
    return specs


def _run_bundle_mutation_audit(
    root: Path, stg_dir: Path, staged_py: Sequence[Path], load_probe_fn: Callable[..., Any], lane_id: Optional[str]
) -> Optional[Dict[str, Any]]:
    try:
        tgs = load_probe_fn(root, "test_grid_selector", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        bmg = load_probe_fn(root, "builder_mutation_gate", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        specs = _build_bundle_mutation_specs(root, stg_dir, staged_py, tgs)
        if not specs:
            return None
        res = bmg.run_multi_module_audit(root, specs[:6], stage_dir=stg_dir, max_audit_mutants=4, total_budget_sec=45.0, lane_id=lane_id)
        mods = res.get("modules", [])
        tot_m, kil_m = sum(int(m.get("mutants_total", 0)) for m in mods), sum(int(m.get("mutants_killed", 0)) for m in mods)
        return None if tot_m <= 0 else {"status": res.get("status", "PASS"), "passed": bool(res.get("passed", False)), "kill_rate": round(kil_m / tot_m, 4), "mutants_killed": kil_m, "mutants_total": tot_m}
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, TypeError) as exc:
        return {"status": "ERROR", "passed": False, "error": str(exc)}


def _format_qbm_as_test_report(live: Dict[str, Any]) -> Dict[str, Any]:
    """Converte l'output Schema v2 di measure_live_pytest_metrics in test_report RSI."""
    t_pass, t_fail, t_skip, t_tot = int(live.get("unit_tests_passed", 0)), int(live.get("failed_tests", 0)), int(live.get("tests_skipped", 0)), int(live.get("unit_tests_total", 0))
    t_xfail, t_desel = int(live.get("xfailed_count", live.get("xfailed", 0))), int(live.get("deselected_count", live.get("deselected", 0)))
    all_ok = t_fail == 0 and t_skip == 0 and t_xfail == 0 and t_desel == 0 and t_pass == t_tot
    rep: Dict[str, Any] = {"status": "PASS" if all_ok else "FAIL", "tests_passed": t_pass, "tests_failed": t_fail, "tests_skipped": t_skip, "xfailed_count": t_xfail, "deselected_count": t_desel, "tests_total": t_tot}
    if live.get("pytest_duration_s") is not None:
        rep["duration_s"] = live["pytest_duration_s"]
    for cov_k in ("pytest_coverage_duration_s", "diff_branch_coverage_pct", "statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct"):
        if live.get(cov_k) is not None:
            rep[cov_k] = live[cov_k]
    return rep


def _has_cov_metrics(report: Optional[Dict[str, Any]]) -> bool:
    return isinstance(report, dict) and (report.get("true_branch_coverage_pct") is not None or report.get("branch_coverage_pct") is not None) and (report.get("statement_coverage_pct") is not None or report.get("combined_coverage_pct") is not None)


def _needs_live_cov_measure(strict_verify: bool, dast_test_report: Optional[Dict[str, Any]]) -> bool:
    has_cov = _has_cov_metrics(dast_test_report)
    return (strict_verify and (dast_test_report is None or not has_cov)) or (dast_test_report is not None and not has_cov)


def _supports_no_cache_kwarg(fn: Callable[..., Any]) -> bool:
    try:
        params = inspect.signature(fn).parameters
        return "no_cache" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        return False


def _invoke_qbm_live_measure(
    root: Path, load_probe_fn: Callable[..., Any], lane_id: Optional[str], *, no_cache: bool = False
) -> Any:
    try:
        qbm_mod = load_probe_fn(root, "quality_baseline_manager", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        measure_fn = getattr(qbm_mod, "measure_live_pytest_metrics", None)
        if not callable(measure_fn):
            return None
        base_kw: Dict[str, Any] = {"workspace_root": root, "with_coverage": True}
        if _supports_no_cache_kwarg(measure_fn):
            base_kw["no_cache"] = bool(no_cache)
        return measure_fn(**build_lane_optional_kwargs(measure_fn, base_kw, lane_id=lane_id))
    except Exception:
        return None


def _measure_strict_bundle_test_report(
    root: Path, strict_verify: bool, dast_test_report: Optional[Dict[str, Any]], load_probe_fn: Callable[..., Any], lane_id: Optional[str] = None,
    *, stg_dir: Optional[Path] = None, excl_lanes: Optional[bool] = None, verify_holdout: bool = True,
) -> Optional[Dict[str, Any]]:
    """Misura pytest NVMe sharded + branch coverage con bypass su verify_holdout/strict_verify."""
    return cached_bundle_test_measure(
        root, stg_dir if stg_dir is not None else (root / ".staging"), excl_lanes, strict_verify,
        dast_test_report, _needs_live_cov_measure, _invoke_qbm_live_measure, _format_qbm_as_test_report,
        load_probe_fn, is_temp_ws=is_temp_workspace(root), lane_id=lane_id,
        verify_holdout=bool(verify_holdout), no_cache=bool(strict_verify),
    )
