# [ROLE]: GT-14 probe runners, diff/mutation resolution, and bundle assembly helpers.
"""Sonde GT-14 AST/DAST/QBM/mutation, normalizzazione kwargs verifica e costruzione bundle JSON."""

from __future__ import annotations

from dataclasses import dataclass
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.epistemic_firewall_rules import strip_l3_persuasive_narrative
from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.isolated_test_runner import is_temp_workspace
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.rsi_convergence_engine import load_staging_deleted_set_impl
from _internal.rsi_convergence_engine.blind_verifier_panel import (
    measure_monkeypatch_density_for_files,
)
from _internal.rsi_convergence_engine.ecosystem_verify import verify_ecosystem_impl
from _internal.rsi_convergence_engine.gt14_pytest_probes import _resolve_tests_subdir
from _internal.rsi_convergence_engine.profiles import (
    build_gt14_raw_bundle,
    build_lane_optional_kwargs,
    instantiate_with_lane,
    is_active_staged_py,
    resolve_gt14_bundle_path,
)
from _internal.rsi_convergence_engine.report_sanitizers import (
    audit_dast_report_payload,
    cached_dast_overlay_probe,
)

_EXT_VERIFY_KEYS = ("allowed_files", "scan_prod_frontend", "diff_aware", "profile", "lane_id")
_OPTIONAL_COV_KEYS = (
    "pytest_coverage_duration_s",
    "diff_branch_coverage_pct",
    "branch_coverage_pct",
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "combined_coverage_pct",
)


@dataclass(frozen=True)
class BundleVerifyRequest:
    """Parametri normalizzati per invocare verify_ecosystem durante la costruzione bundle GT-14."""

    engine: Any
    root: Path
    strict_verify: bool
    dast_test_report: Optional[Dict[str, Any]] = None
    dast_report: Optional[Union[str, Path]] = None
    mutation_report: Optional[Any] = None
    allowed_files: Optional[Union[str, Sequence[str]]] = None
    scan_prod_frontend: bool = False
    diff_aware: bool = False
    profile: Optional[str] = None
    lane_id: Optional[str] = None


@dataclass(frozen=True)
class BundleDiffMutContext:
    """Contesto per risolvere diff_aware e audit mutation automatico su staging .py."""

    root: Path
    stg_dir: Path
    excl_lanes: bool
    strict_verify: bool
    diff_aware: bool
    allowed_files: Optional[Union[str, Sequence[str]]]
    mutation_report: Optional[Any]
    load_probe_fn: Callable[..., Any]
    lane_id: Optional[str] = None


@dataclass(frozen=True)
class BundleEmissionInput:
    """Input finale per sanitizzare e scrivere atomicamente il bundle GT-14 su disco."""

    root: Path
    norm_lane: Optional[str]
    output_path: Optional[Union[str, Path]]
    elapsed_ms: float
    probes: Dict[str, Any]
    dast_res: Dict[str, Any]
    with_dast: bool
    strict_verify: bool


def _is_valid_staged_py(py_file: Path, stg_dir: Path, excl_lanes: Optional[bool] = None) -> bool:
    eff_excl = (stg_dir.name == ".staging") if excl_lanes is None else bool(excl_lanes)
    return is_active_staged_py(py_file, stg_dir, eff_excl)


def _collect_ast_guard_targets(
    root: Path, stg_dir: Path, excl_lanes: Optional[bool] = None
) -> Tuple[List[Path], str]:
    """Raccoglie i file .py target da .staging/ o da produzione scripts/ e tests/."""
    staged_py = (
        sorted(p for p in stg_dir.rglob("*.py") if _is_valid_staged_py(p, stg_dir, excl_lanes))
        if stg_dir.is_dir()
        else []
    )
    if staged_py:
        return staged_py, "staging"
    scan_dirs = resolve_project_layout(root, staging_dir=stg_dir)["ast_py_scan_dirs"]
    prod_py = [
        p
        for sub in scan_dirs
        if (sd := root / sub).is_dir()
        for p in sorted(sd.rglob("*.py"))
        if p.is_file() and "__pycache__" not in p.parts
    ]
    return prod_py, "production_scripts_and_tests"


def _count_live_overlay_skills(root: Path, stg_dir: Path) -> int:
    """Conta le skill uniche presenti tra produzione e .staging/."""
    skill_names = {
        sk.name
        for base in (root / ".agents" / "skills", stg_dir / ".agents" / "skills")
        if base.is_dir()
        for sk in base.iterdir()
        if sk.is_dir() and (sk / "SKILL.md").is_file()
    }
    return len(skill_names)


def _run_ast_guard_probe(
    root: Path,
    stg_dir: Path,
    load_probe_fn: Callable[..., Any],
    *,
    lane_id: Optional[str] = None,
    excl_lanes: Optional[bool] = None,
) -> Dict[str, Any]:
    """Esegue la sonda AST Guard sui file staged o di produzione."""
    py_targets, ast_scope = _collect_ast_guard_targets(root, stg_dir, excl_lanes=excl_lanes)
    if not py_targets:
        return {
            "passed": True,
            "skipped": True,
            "files_scanned": 0,
            "scope": "empty",
            "reason": "no_python_files_found",
        }
    try:
        load_kw = build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id)
        agv_mod = load_probe_fn(root, "ast_guard_validator", **load_kw)
        validator_cls = agv_mod.ASTGuardValidator
        resolve_counter = getattr(agv_mod, "_resolve_production_counterpart")
        total_v, total_sast, ag_issues = 0, 0, []
        for py_file in py_targets:
            post_code = py_file.read_text(encoding="utf-8-sig")
            prod_counter = resolve_counter(py_file, root)
            pre_code = (
                prod_counter.read_text(encoding="utf-8-sig")
                if prod_counter is not None
                else post_code
            )
            rep = validator_cls.validate_code_edit(
                pre_code, post_code, target_file=py_file.as_posix()
            )
            total_sast += int(rep.metrics.get("sast_violations_count", 0))
            if not rep.is_valid:
                total_v += len(rep.violations)
                ag_issues.extend(f"{py_file.name}: {v.message}" for v in rep.violations[:5])
        return {
            "passed": total_v == 0,
            "skipped": False,
            "scope": ast_scope,
            "files_scanned": len(py_targets),
            "total_violations": total_v,
            "sast_critical": total_sast,
            "issues": ag_issues,
        }
    except Exception as exc:
        return {
            "passed": False,
            "skipped": False,
            "scope": ast_scope,
            "files_scanned": len(py_targets),
            "error": f"ast_guard error: {exc}",
        }


def _audit_external_dast_probe(
    dast_report: Optional[Union[str, Path]],
    *,
    repo_root: Optional[Path] = None,
    strict_verify: bool = False,
) -> Dict[str, Any]:
    """Audita un report DAST Shadow Sandbox esterno in modalita fail-closed (con HMAC)."""
    if dast_report is None:
        return {"passed": True, "skipped": True}
    ext_res = audit_dast_report_payload(
        dast_report, repo_root=repo_root, require_hmac=strict_verify
    )
    ext_res["source"] = "external_dast_report"
    return ext_res


def _build_dast_test_report(dast_res: Any) -> Optional[Dict[str, Any]]:
    """Estrae i campi test_report dal dizionario risultato di dast_sandbox_runner."""
    dast_pt = dast_res.get("pytest", {}) if isinstance(dast_res, dict) else {}
    if not (isinstance(dast_pt, dict) and dast_pt.get("executed")):
        return None
    rep: Dict[str, Any] = {
        "tests_passed": int(dast_pt.get("tests_passed", 0)),
        "tests_failed": int(dast_pt.get("tests_failed", 0)),
        "tests_skipped": int(dast_pt.get("tests_skipped", 0)),
        "tests_total": int(dast_pt.get("tests_total", 0)),
        "xfailed_count": int(dast_pt.get("xfailed_count", dast_pt.get("xfailed", 0))),
        "deselected_count": int(dast_pt.get("deselected_count", dast_pt.get("deselected", 0))),
    }
    opt_keys = ("duration_s", *_OPTIONAL_COV_KEYS)
    rep.update({k: dast_pt[k] for k in opt_keys if dast_pt.get(k) is not None})
    return rep


def _exec_dast_overlay_uncached(
    root: Path,
    stg_dir: Path,
    load_probe_fn: Callable[..., Any],
    lane_id: Optional[str],
    verify_holdout: bool,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    try:
        load_kw = build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id)
        dast_mod = load_probe_fn(root, "dast_sandbox_runner", **load_kw)
        base_kw = {
            "repo_root": root,
            "staging_dir": stg_dir,
            "profile": "evaluator" if verify_holdout else "builder",
            "verify_holdout": verify_holdout,
            "with_coverage": True,
        }
        run_kw = build_lane_optional_kwargs(
            dast_mod.run_staging_shadow_verification, base_kw, lane_id=lane_id
        )
        dast_res = dast_mod.run_staging_shadow_verification(**run_kw)
        return dast_res, _build_dast_test_report(dast_res)
    except Exception as exc:
        return {"passed": False, "status": "ERROR", "error": f"dast_overlay error: {exc}"}, None


def _run_dast_probe(
    root: Path,
    stg_dir: Path,
    with_dast: bool,
    load_probe_fn: Callable[..., Any],
    dast_report: Optional[Union[str, Path]] = None,
    lane_id: Optional[str] = None,
    strict_verify: bool = False,
    *,
    verify_holdout: bool = True,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Esegue la sonda DAST overlay in shadow sandbox con verify_holdout=True esplicito."""
    if not with_dast:
        return _audit_external_dast_probe(
            dast_report, repo_root=root, strict_verify=strict_verify
        ), None
    return cached_dast_overlay_probe(
        root,
        stg_dir,
        None,
        bool(verify_holdout),
        bool(verify_holdout),
        bool(strict_verify),
        lambda: _exec_dast_overlay_uncached(
            root, stg_dir, load_probe_fn, lane_id, bool(verify_holdout)
        ),
        lane_id=lane_id,
    )


def _pick_probe_num(
    bench_res: Dict[str, Any], dast_report: Optional[Dict[str, Any]], key: str
) -> Optional[float]:
    val = bench_res.get(key)
    if val is None and isinstance(dast_report, dict):
        val = dast_report.get(key)
    return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None


def _extract_bench_live_fields(
    bench_res: Dict[str, Any], dast_test_report: Optional[Dict[str, Any]]
) -> Tuple[Dict[str, Any], float]:
    t_pass = int(bench_res.get("tests_passed", 0))
    t_fail = int(bench_res.get("tests_failed", 0))
    t_skip = int(bench_res.get("tests_skipped", bench_res.get("skipped_count", 0)))
    t_tot = int(bench_res.get("tests_total", t_pass + t_fail + t_skip))
    pass_rate = round((float(t_pass) / float(t_tot)) * 100.0, 2) if t_tot > 0 else 0.0
    out: Dict[str, Any] = {
        "total_golden_tests": t_tot,
        "unit_tests_total": t_tot,
        "unit_tests_passed": t_pass,
        "unit_tests_pass_pct": pass_rate,
        "pass_rate_pct": pass_rate,
        "failed_tests": t_fail,
        "tests_skipped": t_skip,
    }
    if (dur := _pick_probe_num(bench_res, dast_test_report, "duration_s")) is not None:
        out["pytest_duration_s"] = dur
    for opt_k in _OPTIONAL_COV_KEYS:
        if (opt_v := _pick_probe_num(bench_res, dast_test_report, opt_k)) is not None:
            out[opt_k] = opt_v
    return out, pass_rate


def _collect_overlay_test_files(root: Path, stg_dir: Path) -> List[Path]:
    deleted_rel = load_staging_deleted_set_impl(root, staging_dir=stg_dir)
    tests_rel = _resolve_tests_subdir(root, stg_dir)
    overlay: Dict[str, Path] = {}
    for base_d, is_prod in ((root / tests_rel, True), (stg_dir / tests_rel, False)):
        if not base_d.is_dir():
            continue
        for tf in sorted(base_d.rglob("test_*.py")):
            if "__pycache__" in tf.parts:
                continue
            rel_p = tf.relative_to(base_d).as_posix()
            if not (is_prod and f"{tests_rel}/{rel_p}" in deleted_rel):
                overlay[rel_p] = tf
    return [overlay[k] for k in sorted(overlay)]


def _extract_probe_live_metrics(
    root: Path,
    stg_dir: Path,
    probes: Dict[str, Any],
    dast_test_report: Optional[Dict[str, Any]],
    strict_verify: bool,
) -> Tuple[Dict[str, Any], bool, float]:
    """Estrae le metriche live misurate dalle sonde AST/RSI/DAST."""
    rsi_res = probes.get("rsi_verify", {})
    bench_res = (
        rsi_res.get("checks", {}).get("benchmark_suite", {}) if isinstance(rsi_res, dict) else {}
    )
    live_tests_measured = bool(isinstance(bench_res, dict) and bench_res.get("executed"))
    cur_metrics, pass_rate = (
        _extract_bench_live_fields(bench_res, dast_test_report)
        if live_tests_measured
        else ({}, 0.0)
    )
    if (skills_count := _count_live_overlay_skills(root, stg_dir)) > 0:
        cur_metrics["skills_audited"] = skills_count
    if mp_files := _collect_overlay_test_files(root, stg_dir):
        mp_res = measure_monkeypatch_density_for_files(mp_files)
        if int(mp_res.get("total_tests", 0)) > 0:
            cur_metrics["monkeypatch_density"] = float(mp_res["monkeypatch_density"])
    if not probes.get("ast_guard", {}).get("skipped", True):
        cur_metrics["sast_critical_violations"] = int(probes["ast_guard"].get("sast_critical", 0))
    if isinstance(rsi_res, dict) and "delta_k" in rsi_res:
        cur_metrics["rsi_residual_delta"] = int(rsi_res.get("delta_k", 0))
        if live_tests_measured or strict_verify:
            cur_metrics["rsi_convergence_score"] = float(rsi_res.get("fitness_q", 0.0))
    return cur_metrics, live_tests_measured, pass_rate


def _run_quality_baseline_probe(
    root: Path,
    stg_dir: Path,
    probes: Dict[str, Any],
    dast_test_report: Optional[Dict[str, Any]],
    load_probe_fn: Callable[..., Any],
    strict_verify: bool = False,
    *,
    lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica compliance dando priorita a quality_baseline.json di prod rispetto a .staging/."""
    try:
        load_kw = build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id)
        qbm_mod = load_probe_fn(root, "quality_baseline_manager", **load_kw)
        prod_bl = root / "nk_tracking" / "quality_baseline.json"
        stg_bl = stg_dir / "nk_tracking" / "quality_baseline.json"
        bl_path = prod_bl if prod_bl.is_file() else stg_bl
        if not bl_path.is_file():
            return {
                "passed": False,
                "status": "MISSING",
                "baseline_path": str(bl_path),
                "details": "quality_baseline.json non trovato.",
            }
        cur_metrics, live_measured, pass_rate = _extract_probe_live_metrics(
            root, stg_dir, probes, dast_test_report, strict_verify
        )
        comp_res = qbm_mod.check_baseline_compliance(
            str(bl_path), cur_metrics, allow_ratchet_down=False
        )
        qb_passed = bool(live_measured and pass_rate >= 100.0 and comp_res.get("verdict") == "PASS")
        unmeasured_msg = (
            "Suite test non misurata dal vivo: esegui con --strict-verify o --with-dast."
        )
        details = (
            unmeasured_msg
            if (not live_measured and comp_res.get("verdict") == "PASS")
            else comp_res.get("details", "")
        )
        return {
            "passed": qb_passed,
            "status": comp_res.get("status", "SUCCESS") if live_measured else "UNMEASURED",
            "verdict": comp_res.get("verdict", "FAIL") if live_measured else "UNMEASURED",
            "baseline_path": str(bl_path),
            "pass_rate_pct": pass_rate,
            "live_tests_measured": live_measured,
            "schema_valid": bool(cur_metrics),
            "metrics_checked": comp_res.get("metrics_checked", 0),
            "regressions": comp_res.get("regressions", []),
            "details": details,
        }
    except Exception as exc:
        return {"passed": False, "status": "ERROR", "details": f"quality_baseline error: {exc}"}


def _collect_staged_py_files(stg_dir: Path, excl_lanes: bool) -> List[Path]:
    if not stg_dir.is_dir():
        return []
    return sorted(p for p in stg_dir.rglob("*.py") if _is_valid_staged_py(p, stg_dir, excl_lanes))


def _build_bundle_mutation_specs(
    root: Path, stg_dir: Path, staged_py: Sequence[Path], tgs: Any
) -> List[Tuple[str, List[str]]]:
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
    root: Path,
    stg_dir: Path,
    staged_py: Sequence[Path],
    load_probe_fn: Callable[..., Any],
    lane_id: Optional[str],
) -> Optional[Dict[str, Any]]:
    try:
        load_kw = build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id)
        tgs = load_probe_fn(root, "platform_runner", **load_kw)
        bmg = load_probe_fn(root, "builder_mutation_gate", **load_kw)
        specs = _build_bundle_mutation_specs(root, stg_dir, staged_py, tgs)
        if not specs:
            return None
        res = bmg.run_multi_module_audit(
            root,
            specs[:6],
            stage_dir=stg_dir,
            max_audit_mutants=4,
            total_budget_sec=45.0,
            lane_id=lane_id,
        )
        mods = res.get("modules", [])
        tot_m = sum(int(m.get("mutants_total", 0)) for m in mods)
        kil_m = sum(int(m.get("mutants_killed", 0)) for m in mods)
        if tot_m <= 0:
            return None
        return {
            "status": res.get("status", "PASS"),
            "passed": bool(res.get("passed", False)),
            "kill_rate": round(kil_m / tot_m, 4),
            "mutants_killed": kil_m,
            "mutants_total": tot_m,
        }
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, TypeError) as exc:
        return {"status": "ERROR", "passed": False, "error": str(exc)}


def _collect_bundle_verify_kwargs(req: BundleVerifyRequest) -> Tuple[Dict[str, Any], bool]:
    v_kwargs: Dict[str, Any] = {
        "root_dir": req.root,
        "run_pytest": bool(req.strict_verify and req.dast_test_report is None),
        "strict_verify": bool(req.strict_verify),
        "test_report": req.dast_test_report,
    }
    opt_pairs = (
        ("dast_report", req.dast_report),
        ("mutation_report", req.mutation_report),
        ("allowed_files", req.allowed_files),
        ("scan_prod_frontend", True if req.scan_prod_frontend else None),
        ("diff_aware", True if req.diff_aware else None),
        ("profile", req.profile),
        ("lane_id", req.lane_id),
    )
    for opt_k, opt_v in opt_pairs:
        if opt_v is not None:
            v_kwargs[opt_k] = opt_v
    return v_kwargs, any(k in v_kwargs for k in _EXT_VERIFY_KEYS)


def _invoke_rsi_verify_for_bundle(req: BundleVerifyRequest) -> Dict[str, Any]:
    """Invoca engine.verify_ecosystem o verify_ecosystem_impl propagando report e flag opzionali."""
    v_kwargs, has_ext = _collect_bundle_verify_kwargs(req)
    if not has_ext:
        return req.engine.verify_ecosystem(**v_kwargs)
    try:
        v_params = inspect.signature(req.engine.verify_ecosystem).parameters
    except (TypeError, ValueError):
        v_params = {}
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in v_params.values())
    if has_kw or all(k in v_params for k in _EXT_VERIFY_KEYS if k in v_kwargs):
        return req.engine.verify_ecosystem(**v_kwargs)
    return verify_ecosystem_impl(req.engine, **v_kwargs)


def _auto_resolve_bundle_diff_and_mut(ctx: BundleDiffMutContext) -> Tuple[bool, Optional[Any]]:
    """Risolve diff_aware e auto-misura mutation su staging .py se --mutation-report e omesso."""
    if not ctx.strict_verify or ctx.mutation_report is not None:
        return bool(ctx.diff_aware), ctx.mutation_report
    staged_py = _collect_staged_py_files(ctx.stg_dir, ctx.excl_lanes)
    if not staged_py and ctx.allowed_files is None:
        return True, ctx.mutation_report
    if staged_py and not is_temp_workspace(ctx.root):
        auto_mut = _run_bundle_mutation_audit(
            ctx.root, ctx.stg_dir, staged_py, ctx.load_probe_fn, ctx.lane_id
        )
        if auto_mut is not None:
            return bool(ctx.diff_aware), auto_mut
    return bool(ctx.diff_aware), ctx.mutation_report


def _pick_effective_dast_report(
    with_dast: bool, dast_res: Any, dast_report: Optional[Union[str, Path]]
) -> Optional[Any]:
    if dast_report is not None:
        return dast_report
    is_active_dast = (
        with_dast
        and isinstance(dast_res, dict)
        and (not dast_res.get("skipped") or not dast_res.get("passed", True))
    )
    return dast_res if is_active_dast else None


def run_registry_and_preflight_probes(
    root: Path, stg_dir: Path, norm_lane: Optional[str], load_fn: Callable[..., Any]
) -> Dict[str, Any]:
    """Esegue le sonde registry_verify e preflight_check con gestione errori fail-closed."""
    probes: Dict[str, Any] = {}
    try:
        nri_cls = load_fn(root, "nk_session_handoff", lane_id=norm_lane).NKRegistryIndexer
        probes["registry_verify"] = instantiate_with_lane(
            nri_cls, root, lane_id=norm_lane, staging_dir=stg_dir
        ).verify()
    except Exception as exc:
        probes["registry_verify"] = {
            "passed": False,
            "status": "ERROR",
            "issues": [f"registry_verify error: {exc}"],
        }
    try:
        pf_cls = load_fn(root, "nk_session_bootstrap", lane_id=norm_lane).PreflightHealthChecker
        pf_res = instantiate_with_lane(
            pf_cls, root, lane_id=norm_lane, staging_dir=stg_dir
        ).run_full_check(auto_fix=False)
        pf_ok = bool(
            pf_res.get("status") not in ("CRITICAL_FAIL", "FAIL")
            and not pf_res.get("issues_detected")
        )
        probes["preflight_check"] = {**dict(pf_res), "passed": pf_ok}
    except Exception as exc:
        probes["preflight_check"] = {
            "passed": False,
            "status": "ERROR",
            "issues_detected": [f"preflight_check error: {exc}"],
        }
    return probes


def assemble_and_write_gt14_bundle(inp: BundleEmissionInput) -> Dict[str, Any]:
    """Assembla, sanitizza L3 e scrive atomicamente il payload JSON del bundle GT-14."""
    target_out = (
        Path(inp.output_path).resolve()
        if inp.output_path is not None
        else resolve_gt14_bundle_path(inp.root, lane_id=inp.norm_lane)
    )
    raw_bundle = build_gt14_raw_bundle(
        inp.root,
        inp.norm_lane,
        target_out,
        inp.elapsed_ms,
        inp.probes,
        inp.dast_res,
        inp.with_dast,
        inp.strict_verify,
    )
    bundle_payload = strip_l3_persuasive_narrative(raw_bundle)
    ok_w, err_w = atomic_write_text(
        target_out, json.dumps(bundle_payload, indent=2, ensure_ascii=False)
    )
    if not ok_w:
        raise OSError(f"Impossibile scrivere il bundle GT-14 {target_out}: {err_w}")
    return bundle_payload


__all__ = [
    "BundleDiffMutContext",
    "BundleEmissionInput",
    "BundleVerifyRequest",
    "_audit_external_dast_probe",
    "_auto_resolve_bundle_diff_and_mut",
    "_build_bundle_mutation_specs",
    "_build_dast_test_report",
    "_collect_ast_guard_targets",
    "_collect_bundle_verify_kwargs",
    "_collect_overlay_test_files",
    "_collect_staged_py_files",
    "_count_live_overlay_skills",
    "_exec_dast_overlay_uncached",
    "_extract_bench_live_fields",
    "_extract_probe_live_metrics",
    "_invoke_rsi_verify_for_bundle",
    "_is_valid_staged_py",
    "_pick_effective_dast_report",
    "_pick_probe_num",
    "_run_ast_guard_probe",
    "_run_bundle_mutation_audit",
    "_run_dast_probe",
    "_run_quality_baseline_probe",
    "assemble_and_write_gt14_bundle",
    "run_registry_and_preflight_probes",
]
