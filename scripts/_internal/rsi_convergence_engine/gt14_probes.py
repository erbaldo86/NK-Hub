# -*- coding: utf-8 -*-
"""Sonde individuali GT-14 (AST, DAST con verify_holdout=True, Quality Baseline), cache sonde e bundle."""

from __future__ import annotations

import importlib, importlib.util, inspect, json, os, subprocess, sys, tempfile, time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.epistemic_firewall_rules import strip_l3_persuasive_narrative
from _internal.nk_common.io import atomic_write_text, is_lane_container_entry  # noqa: F401
from _internal.nk_common.isolated_test_runner import _kill_detached_tree, is_temp_workspace, mirror_workspace_to_nvme, safe_rmtree, win32_detached_flags
from _internal.nk_common.paths import resolve_staging_dir  # noqa: F401
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.pytest_parallel import resolve_coverage_source, run_parallel_pytest_shards, should_use_parallel_shards
from _internal.nk_common.tas_ssot_io import parse_pytest_summary
from _internal.rsi_convergence_engine import _scripts_dir, _workspace_root, load_staging_deleted_set_impl, normalize_rel_for_root, resolve_effective_staging
from _internal.rsi_convergence_engine.blind_verifier_panel import measure_monkeypatch_density_for_files
from _internal.rsi_convergence_engine.ecosystem_verify import verify_ecosystem_impl
from _internal.rsi_convergence_engine.profiles import (  # noqa: F401
    build_gt14_raw_bundle, build_lane_optional_kwargs, collect_lane_script_dirs,
    instantiate_with_lane, is_active_staged_py, resolve_audit_staging_dir,
    resolve_gt14_bundle_path, resolve_staging_with_excl,
)
from _internal.rsi_convergence_engine.report_sanitizers import (  # noqa: F401
    audit_dast_report_payload, cached_bundle_test_measure, cached_dast_overlay_probe,
)

_STDLIB_SUBPROCESS, _STDLIB_DEVNULL, _ORIG_SUBPROCESS_RUN = subprocess, subprocess.DEVNULL, subprocess.run


def _resolve_tests_subdir(root: Path, stg_dir: Optional[Path] = None) -> str:
    return resolve_project_layout(root, staging_dir=stg_dir)["python_tests_dir"] or "tests"


def _resolve_benchmark_suite_path(base_root: Path, engine: Any, benchmark_suite: Path | str, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Path:
    if (raw_p := Path(benchmark_suite)).is_absolute():
        return raw_p
    norm_rel = normalize_rel_for_root(base_root, str(benchmark_suite))
    stg_root = resolve_effective_staging(base_root, lane_id=lane_id, staging_dir=staging_dir)
    if norm_rel == "tests":
        norm_rel = _resolve_tests_subdir(base_root, stg_root)
    for cand in (stg_root / norm_rel, base_root / norm_rel, engine.workspace_root / ".staging" / norm_rel):
        if cand.exists():
            return cand.resolve()
    return (base_root / norm_rel).resolve()


def _collect_pytest_targets(suite_path: Path, base_root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> List[str]:
    if suite_path.is_file() and suite_path.suffix == ".py":
        return [str(suite_path.resolve())]
    stg_root = resolve_effective_staging(base_root, lane_id=lane_id, staging_dir=staging_dir)
    tests_rel = _resolve_tests_subdir(base_root, stg_root)
    stg_tests, prod_tests = stg_root / tests_rel, base_root / tests_rel
    if not suite_path.is_dir() and suite_path.resolve() in ((base_root / "tests").resolve(), (stg_root / "tests").resolve()):
        suite_path = stg_tests if stg_tests.is_dir() else prod_tests
    if not suite_path.is_dir():
        return []
    if suite_path.resolve() not in (prod_tests.resolve(), stg_tests.resolve()) or not stg_tests.is_dir():
        return [str(suite_path.resolve())] if any(suite_path.rglob("test_*.py")) else []
    deleted_rel, overlay = load_staging_deleted_set_impl(base_root, lane_id=lane_id, staging_dir=staging_dir), {}
    if prod_tests.is_dir():
        for tf in sorted(prod_tests.rglob("test_*.py")):
            if "__pycache__" not in tf.parts and f"{tests_rel}/{tf.relative_to(prod_tests).as_posix()}" not in deleted_rel:
                overlay[tf.relative_to(prod_tests).as_posix()] = tf
    for tf in sorted(stg_tests.rglob("test_*.py")):
        if "__pycache__" not in tf.parts:
            overlay[tf.relative_to(stg_tests).as_posix()] = tf
    return [str(overlay[k]) for k in sorted(overlay)]


def _map_mirror_target(t_str: str, base_root: Path, mirror_dir: Path, stg_root: Optional[Path] = None) -> str:
    tp, stg_res = Path(t_str).resolve(), (stg_root if stg_root is not None else (base_root / ".staging")).resolve()
    if tp.is_relative_to(stg_res):
        return str(mirror_dir / tp.relative_to(stg_res))
    return str(mirror_dir / tp.relative_to(base_root.resolve())) if tp.is_relative_to(base_root.resolve()) else t_str


def _build_nvme_mirror_kwargs(stg_root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> Dict[str, Any]:
    m_kw: Dict[str, Any] = {"prefix": "nk_rsi_iso_", "apply_overlay": True}
    if staging_dir is not None:
        m_kw["staging_dir"] = stg_root
    elif lane_id is not None:
        m_kw["lane_id"] = lane_id
    return m_kw


def _prepare_pytest_execution(base_root: Path, suite_path: Path, pytest_targets: List[str], env: Dict[str, str], lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Tuple[Path, List[str], Path, Optional[Path], Optional[Path]]:
    stg_root = resolve_effective_staging(base_root, lane_id=lane_id, staging_dir=staging_dir)
    tests_rel = _resolve_tests_subdir(base_root, stg_root)
    stg_tests, prod_tests = stg_root / tests_rel, base_root / tests_rel
    if not is_temp_workspace(base_root):
        mirror_dir = mirror_workspace_to_nvme(base_root, **_build_nvme_mirror_kwargs(stg_root, lane_id, staging_dir))
        is_tests_dir = suite_path.is_dir() and suite_path.resolve() in (prod_tests.resolve(), stg_tests.resolve())
        targets = [str(mirror_dir / tests_rel)] if is_tests_dir else [_map_mirror_target(t, base_root, mirror_dir, stg_root=stg_root) for t in pytest_targets]
        env["PYTHONPATH"] = os.pathsep.join([str(mirror_dir / "backend"), str(mirror_dir)] if (mirror_dir / "backend").is_dir() else [str(mirror_dir)])
        basetemp = mirror_dir.parent / "bt"
        basetemp.mkdir(parents=True, exist_ok=True)
        return mirror_dir, targets, basetemp, mirror_dir, None
    py_paths = ([str(stg_root)] if stg_root.is_dir() else []) + [str(base_root)] + ([str(base_root / "backend")] if (base_root / "backend").is_dir() else [])
    if existing_pp := env.get("PYTHONPATH", ""):
        py_paths.append(existing_pp)
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    bt_tmp_dir = Path(tempfile.mkdtemp(prefix="nk_rsi_bt_"))
    return base_root, pytest_targets, bt_tmp_dir, None, bt_tmp_dir


def _build_rsi_pytest_env() -> Dict[str, str]:
    """Prepara ambiente UTF-8 isolato senza plugin autoload e senza residui coverage."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1", "NK_SKIP_PYTEST_MIRROR_HINT": "1"}
    env.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    env.setdefault("NK_PYTEST_WORKERS", str(min(10, max(2, os.cpu_count() or 4))))
    for cov_k in ("COV_CORE_SOURCE", "COV_CORE_CONFIG", "COV_CORE_DATAFILE", "COVERAGE_PROCESS_START"):
        env.pop(cov_k, None)
    return env


def _extract_cov_totals_simple(cov_json: Optional[Path]) -> Dict[str, float]:
    if cov_json is None or not cov_json.is_file():
        return {}
    try:
        totals = json.loads(cov_json.read_text(encoding="utf-8-sig")).get("totals")
    except (OSError, UnicodeDecodeError, ValueError, AttributeError):
        return {}
    if not isinstance(totals, dict) or not totals:
        return {}
    raw_br = totals.get("percent_branches_covered")
    if raw_br is None:
        n_br = float(totals.get("num_branches", 0) or 0)
        raw_br = (float(totals.get("covered_branches", 0) or 0) / n_br) * 100.0 if n_br > 0 else 0.0
    raw_st = totals.get("percent_statements_covered")
    if raw_st is None:
        n_st = float(totals.get("num_statements", 0) or 0)
        raw_st = (float(totals.get("covered_lines", 0) or 0) / n_st) * 100.0 if n_st > 0 else 0.0
    return {"true_branch_coverage_pct": round(float(raw_br), 2), "statement_coverage_pct": round(float(raw_st), 2), "combined_coverage_pct": round(float(totals.get("percent_covered", raw_br)), 2)}

def _extract_fail_hint(log_text: str) -> str:
    hits = [ln.strip() for ln in str(log_text or "").splitlines() if ln.lstrip().startswith(("FAILED ", "ERROR "))]
    return f" | fails: {'; '.join(hits[:3])}" if hits else ""

def _append_fail_hint(t_fail: int, fail_hint: str) -> str:
    return fail_hint if (t_fail > 0 and fail_hint) else ""

def _format_parsed_pytest_outcome(parsed: Dict[str, Any], returncode: int, suite_path: Path, duration_s: float, *, fail_hint: str = "") -> Dict[str, Any]:
    """Compone l'esito normalizzato della benchmark suite dal riepilogo pytest."""
    t_pass, t_skip = int(parsed.get("passed", 0)), int(parsed.get("tests_skipped", parsed.get("skipped", 0)))
    t_xfail, t_desel = int(parsed.get("xfailed", 0)), int(parsed.get("deselected", 0))
    t_fail = int(parsed.get("failed", 0)) + int(parsed.get("errors", 0))
    if returncode != 0 and t_fail == 0:
        t_fail = 1
    if (t_total := t_pass + t_fail + t_skip) == 0:
        return {"executed": True, "executed_pytest": True, "passed": False, "pass_rate_pct": 0.0, "total": 0, "passed_count": 0, "failed_count": 1, "skipped_count": 0, "tests_skipped": 0, "xfailed_count": t_xfail, "deselected_count": t_desel, "tests_failed": 1, "tests_passed": 0, "tests_total": 1, "duration_s": duration_s, "suite_path": str(suite_path), "details": "Benchmark pytest: 0 test raccolti (suite vuota rifiutata)."}
    suite_ok = t_fail == 0 and t_skip == 0 and t_xfail == 0 and t_desel == 0 and returncode == 0 and t_pass > 0
    return {"executed": True, "executed_pytest": True, "passed": suite_ok, "pass_rate_pct": round((float(t_pass) / float(t_total)) * 100.0, 2), "total": t_total, "passed_count": t_pass, "failed_count": t_fail, "skipped_count": t_skip, "tests_skipped": t_skip, "xfailed_count": t_xfail, "deselected_count": t_desel, "tests_failed": t_fail, "tests_passed": t_pass, "tests_total": t_total, "duration_s": duration_s, "suite_path": str(suite_path), "details": f"Benchmark pytest: {t_pass} passed, {t_fail} failed, {t_skip} skipped, {t_xfail} xfailed, {t_desel} deselected.{_append_fail_hint(t_fail, fail_hint)}"}

def _build_pytest_outcome(proc: Any, suite_path: Path, duration_s: float) -> Dict[str, Any]:
    return _format_parsed_pytest_outcome(parse_pytest_summary(proc.stdout, proc.stderr), int(proc.returncode), suite_path, duration_s, fail_hint=_extract_fail_hint(f"{proc.stdout}\n{proc.stderr}"))

def _normalize_mirror_rel_targets(mirror_dir: Path, run_targets: List[str]) -> List[str]:
    m_res = mirror_dir.resolve()
    rel_targets = [Path(rt).resolve().relative_to(m_res).as_posix() if Path(rt).resolve().is_relative_to(m_res) else str(rt) for rt in run_targets]
    return rel_targets or ["tests"]


def _attach_cov_if_enabled(out: Dict[str, Any], cov_json: Optional[Path]) -> Dict[str, Any]:
    if cov_json is not None:
        out.update(_extract_cov_totals_simple(cov_json))
    return out


def _run_rsi_parallel_nvme(mirror_dir: Path, run_targets: List[str], env: Dict[str, str], suite_path: Path, *, with_coverage: bool = False) -> Optional[Dict[str, Any]]:
    """Esegue la suite pytest con sharding parallelo NVMe quando idoneo."""
    if not (par_files := should_use_parallel_shards(_normalize_mirror_rel_targets(mirror_dir, run_targets), ("-q",), mirror_dir, env)):
        return None
    par_tmp = Path(tempfile.mkdtemp(prefix="nk_rsi_par_"))
    try:
        junit_xml, cov_json = par_tmp / "junit.xml", (par_tmp / "cov.json") if with_coverage else None
        par = run_parallel_pytest_shards(mirror_dir=mirror_dir, mirror_root=mirror_dir.parent, test_files=par_files, base_env=env, extra_args=("-q",), timeout_sec=(300.0 if with_coverage else 240.0), coverage=with_coverage, cov_json=cov_json, junit_xml_path=junit_xml, log_file=(par_tmp / "par.log"), kill_tree_fn=_kill_detached_tree, detached_flags=win32_detached_flags())
        return _attach_cov_if_enabled(_format_parsed_pytest_outcome(parse_pytest_summary(par["log_text"], "", junit_xml_path=junit_xml), int(par["rc"]), suite_path, round(float(par["duration_s"]), 2), fail_hint=_extract_fail_hint(par["log_text"])), cov_json)
    finally:
        safe_rmtree(par_tmp)


def _pick_subprocess_mod() -> Any:
    for mk in ("_internal.rsi_convergence_engine.loop_and_cove", "_internal.rsi_convergence_engine.benchmark_and_vibe"):
        sub_m = getattr(sys.modules.get(mk), "subprocess", None)
        if sub_m is not None and sub_m is not _STDLIB_SUBPROCESS:
            return sub_m
    return subprocess


def _run_single_proc_pytest(run_cwd: Path, run_targets: List[str], basetemp: Path, sp_mod: Any, env: Dict[str, str], suite_path: Path, with_coverage: bool) -> Dict[str, Any]:
    cmd = [sys.executable, "-B", "-u", "-m", "pytest", *run_targets, "-p", "no:cacheprovider", "--import-mode=importlib", f"--basetemp={basetemp.as_posix()}", "-q"]
    cov_tmp: Optional[Path] = Path(tempfile.mkdtemp(prefix="nk_rsi_cov_")) if with_coverage else None
    cov_json = (cov_tmp / "cov.json") if cov_tmp is not None else None
    run_env = {**env, "COVERAGE_FILE": str(cov_tmp / ".coverage")} if cov_tmp is not None else env
    if cov_json is not None:
        cov_p = ["-p", "pytest_cov"] if run_env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
        cmd.extend([*cov_p, f"--cov={resolve_coverage_source(run_cwd)}", "--cov-branch", f"--cov-report=json:{cov_json.as_posix()}"])
    try:
        t0 = time.perf_counter()
        proc = sp_mod.run(cmd, cwd=str(run_cwd), env=run_env, stdin=getattr(sp_mod, "DEVNULL", _STDLIB_DEVNULL), creationflags=win32_detached_flags(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=(300 if with_coverage else 240), shell=False)
        return _attach_cov_if_enabled(_build_pytest_outcome(proc, suite_path, round(time.perf_counter() - t0, 2)), cov_json)
    finally:
        if cov_tmp is not None:
            safe_rmtree(cov_tmp)


def _execute_prepared_benchmark(run_cwd: Path, run_targets: List[str], basetemp: Path, mirror_dir: Optional[Path], sp_mod: Any, env: Dict[str, str], suite_path: Path, *, with_coverage: bool = False) -> Dict[str, Any]:
    """Esegue la suite pytest in NVMe sharded o fallback single-process."""
    if mirror_dir is not None and sp_mod is subprocess and getattr(sp_mod, "run", None) is _ORIG_SUBPROCESS_RUN:
        if (par_res := _run_rsi_parallel_nvme(mirror_dir, run_targets, env, suite_path, with_coverage=with_coverage)) is not None:
            return par_res
    return _run_single_proc_pytest(run_cwd, run_targets, basetemp, sp_mod, env, suite_path, with_coverage)


def run_benchmark_suite_impl(engine: Any, benchmark_suite: Path | str, root_dir: Optional[Path] = None, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, *, with_coverage: bool = False) -> Dict[str, Any]:
    """Esegue pytest reale isolato (-B, NVMe) mantenendo tests_skipped separato da tests_failed."""
    base_root = Path(root_dir).resolve() if root_dir else engine.workspace_root
    suite_path = _resolve_benchmark_suite_path(base_root, engine, benchmark_suite, lane_id=lane_id, staging_dir=staging_dir)
    if not (pytest_targets := _collect_pytest_targets(suite_path, base_root, lane_id=lane_id, staging_dir=staging_dir)):
        return {"executed": False, "executed_pytest": False, "passed": False, "pass_rate_pct": 0.0, "total": 0, "passed_count": 0, "failed_count": 0, "skipped_count": 0, "tests_skipped": 0, "tests_failed": 0, "tests_passed": 0, "tests_total": 0, "duration_s": None, "suite_path": str(suite_path), "details": f"Suite pytest non valida o assente: {suite_path}"}
    env, sp_mod, mirror_dir, bt_tmp_dir = _build_rsi_pytest_env(), _pick_subprocess_mod(), None, None
    try:
        run_cwd, run_targets, basetemp, mirror_dir, bt_tmp_dir = _prepare_pytest_execution(base_root, suite_path, pytest_targets, env, lane_id=lane_id, staging_dir=staging_dir)
        return _execute_prepared_benchmark(run_cwd, run_targets, basetemp, mirror_dir, sp_mod, env, suite_path, with_coverage=with_coverage)
    except Exception as exc:
        return {"executed": False, "executed_pytest": False, "passed": False, "tests_failed": 1, "tests_passed": 0, "tests_total": 1, "tests_skipped": 0, "duration_s": None, "suite_path": str(suite_path), "details": f"Errore esecuzione benchmark suite: {exc}"}
    finally:
        if bt_tmp_dir is not None:
            safe_rmtree(bt_tmp_dir)
        if mirror_dir is not None:
            safe_rmtree(mirror_dir.parent)


def _is_valid_staged_py(py_file: Path, stg_dir: Path, excl_lanes: Optional[bool] = None) -> bool:
    return is_active_staged_py(py_file, stg_dir, (stg_dir.name == ".staging") if excl_lanes is None else bool(excl_lanes))


def _collect_ast_guard_targets(root: Path, stg_dir: Path, excl_lanes: Optional[bool] = None) -> Tuple[List[Path], str]:
    """Raccoglie i file .py target da .staging/ o da produzione scripts/ e tests/."""
    staged_py = sorted(p for p in stg_dir.rglob("*.py") if _is_valid_staged_py(p, stg_dir, excl_lanes)) if stg_dir.is_dir() else []
    if staged_py:
        return staged_py, "staging"
    scan_dirs = resolve_project_layout(root, staging_dir=stg_dir)["ast_py_scan_dirs"]
    prod_py = [p for sub in scan_dirs if (sd := root / sub).is_dir() for p in sorted(sd.rglob("*.py")) if p.is_file() and "__pycache__" not in p.parts]
    return prod_py, "production_scripts_and_tests"


def _count_live_overlay_skills(root: Path, stg_dir: Path) -> int:
    """Conta le skill uniche presenti tra produzione e .staging/."""
    return len({sk.name for base in (root / ".agents" / "skills", stg_dir / ".agents" / "skills") if base.is_dir() for sk in base.iterdir() if sk.is_dir() and (sk / "SKILL.md").is_file()})


def _run_ast_guard_probe(root: Path, stg_dir: Path, load_probe_fn: Callable[..., Any], *, lane_id: Optional[str] = None, excl_lanes: Optional[bool] = None) -> Dict[str, Any]:
    """Esegue la sonda AST Guard sui file staged o di produzione."""
    py_targets, ast_scope = _collect_ast_guard_targets(root, stg_dir, excl_lanes=excl_lanes)
    if not py_targets:
        return {"passed": True, "skipped": True, "files_scanned": 0, "scope": "empty", "reason": "no_python_files_found"}
    try:
        agv_mod = load_probe_fn(root, "ast_guard_validator", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        validator_cls, total_v, total_sast, ag_issues = agv_mod.ASTGuardValidator, 0, 0, []
        for py_file in py_targets:
            post_code = py_file.read_text(encoding="utf-8-sig")
            prod_counter = agv_mod._resolve_production_counterpart(py_file, root)
            rep = validator_cls.validate_code_edit(prod_counter.read_text(encoding="utf-8-sig") if prod_counter is not None else post_code, post_code, target_file=py_file.as_posix())
            total_sast += int(rep.metrics.get("sast_violations_count", 0))
            if not rep.is_valid:
                total_v += len(rep.violations)
                ag_issues.extend(f"{py_file.name}: {v.message}" for v in rep.violations[:5])
        return {"passed": total_v == 0, "skipped": False, "scope": ast_scope, "files_scanned": len(py_targets), "total_violations": total_v, "sast_critical": total_sast, "issues": ag_issues}
    except Exception as exc:
        return {"passed": False, "skipped": False, "scope": ast_scope, "files_scanned": len(py_targets), "error": f"ast_guard error: {exc}"}


def _audit_external_dast_probe(dast_report: Optional[Union[str, Path]], *, repo_root: Optional[Path] = None, strict_verify: bool = False) -> Dict[str, Any]:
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
        "xfailed_count": int(dast_pt.get("xfailed_count", dast_pt.get("xfailed", 0))), "deselected_count": int(dast_pt.get("deselected_count", dast_pt.get("deselected", 0))),
    }
    rep.update({k: dast_pt[k] for k in ("duration_s", "pytest_coverage_duration_s", "diff_branch_coverage_pct", "branch_coverage_pct", "statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct") if dast_pt.get(k) is not None})
    return rep


def _exec_dast_overlay_uncached(root: Path, stg_dir: Path, load_probe_fn: Callable[..., Any], lane_id: Optional[str], verify_holdout: bool) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    try:
        dast_mod = load_probe_fn(root, "dast_sandbox_runner", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        base_kw = {"repo_root": root, "staging_dir": stg_dir, "profile": "evaluator" if verify_holdout else "builder", "verify_holdout": verify_holdout, "with_coverage": True}
        dast_res = dast_mod.run_staging_shadow_verification(**build_lane_optional_kwargs(dast_mod.run_staging_shadow_verification, base_kw, lane_id=lane_id))
        return dast_res, _build_dast_test_report(dast_res)
    except Exception as exc:
        return {"passed": False, "status": "ERROR", "error": f"dast_overlay error: {exc}"}, None


def _run_dast_probe(
    root: Path, stg_dir: Path, with_dast: bool, load_probe_fn: Callable[..., Any],
    dast_report: Optional[Union[str, Path]] = None, lane_id: Optional[str] = None, strict_verify: bool = False, *, verify_holdout: bool = True,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Esegue la sonda DAST overlay in shadow sandbox con verify_holdout=True esplicito."""
    if not with_dast:
        return _audit_external_dast_probe(dast_report, repo_root=root, strict_verify=strict_verify), None
    return cached_dast_overlay_probe(root, stg_dir, None, bool(verify_holdout), bool(verify_holdout), bool(strict_verify), lambda: _exec_dast_overlay_uncached(root, stg_dir, load_probe_fn, lane_id, bool(verify_holdout)), lane_id=lane_id)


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


def _collect_overlay_test_files(root: Path, stg_dir: Path) -> List[Path]:
    deleted_rel, tests_rel = load_staging_deleted_set_impl(root, staging_dir=stg_dir), _resolve_tests_subdir(root, stg_dir)
    overlay: Dict[str, Path] = {}
    for base_d, is_prod in ((root / tests_rel, True), (stg_dir / tests_rel, False)):
        if not base_d.is_dir():
            continue
        for tf in sorted(base_d.rglob("test_*.py")):
            if "__pycache__" not in tf.parts:
                rel_p = tf.relative_to(base_d).as_posix()
                if not (is_prod and f"{tests_rel}/{rel_p}" in deleted_rel):
                    overlay[rel_p] = tf
    return [overlay[k] for k in sorted(overlay)]


def _extract_probe_live_metrics(root: Path, stg_dir: Path, probes: Dict[str, Any], dast_test_report: Optional[Dict[str, Any]], strict_verify: bool) -> Tuple[Dict[str, Any], bool, float]:
    """Estrae le metriche live misurate dalle sonde AST/RSI/DAST."""
    rsi_res = probes.get("rsi_verify", {})
    bench_res = rsi_res.get("checks", {}).get("benchmark_suite", {}) if isinstance(rsi_res, dict) else {}
    live_tests_measured = bool(isinstance(bench_res, dict) and bench_res.get("executed"))
    cur_metrics, pass_rate = _extract_bench_live_fields(bench_res, dast_test_report) if live_tests_measured else ({}, 0.0)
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
            "schema_valid": bool(cur_metrics), "metrics_checked": comp_res.get("metrics_checked", 0), "regressions": comp_res.get("regressions", []), "details": details,
        }
    except Exception as exc:
        return {"passed": False, "status": "ERROR", "details": f"quality_baseline error: {exc}"}


def _load_probe_module(root: Path, mod_name: str, *, lane_id: Optional[str] = None) -> Any:
    """Carica un modulo sonda solo da directory prod fidate (mai da .staging/ nel processo TCB)."""
    _ = lane_id
    prod_dirs: List[Path] = []
    for cand in ((root / "scripts").resolve(), Path(_scripts_dir).resolve(), (Path(_workspace_root) / "scripts").resolve()):
        if any(part.lower() == ".staging" for part in cand.parts):
            continue
        if cand.is_dir() and cand not in prod_dirs:
            prod_dirs.append(cand)
    for d in prod_dirs:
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
    mf, specs = tgs.load_manifest(root), []
    for p in staged_py:
        rel = p.relative_to(stg_dir).as_posix()
        if not rel.startswith("scripts/") or rel.startswith("scripts/schemas/"):
            continue
        if (gid := tgs.map_script_to_grid(rel, mf)) and ((root / (tfile := f"tests/test_{str(gid).lower()}_fast.py")).is_file() or (stg_dir / tfile).is_file()):
            specs.append((rel, [tfile]))
    return specs


def _run_bundle_mutation_audit(root: Path, stg_dir: Path, staged_py: Sequence[Path], load_probe_fn: Callable[..., Any], lane_id: Optional[str]) -> Optional[Dict[str, Any]]:
    try:
        tgs = load_probe_fn(root, "platform_runner", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        bmg = load_probe_fn(root, "builder_mutation_gate", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
        if not (specs := _build_bundle_mutation_specs(root, stg_dir, staged_py, tgs)):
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
    t_xfail, t_desel = int(live.get("tests_xfailed", live.get("xfailed_count", live.get("xfailed", 0)))), int(live.get("tests_deselected", live.get("deselected_count", live.get("deselected", 0))))
    rep: Dict[str, Any] = {"status": "PASS" if (t_fail == 0 and t_skip == 0 and t_xfail == 0 and t_desel == 0 and t_pass == t_tot) else "FAIL", "tests_passed": t_pass, "tests_failed": t_fail, "tests_skipped": t_skip, "xfailed_count": t_xfail, "deselected_count": t_desel, "tests_total": t_tot}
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


def _invoke_qbm_live_measure(root: Path, load_probe_fn: Callable[..., Any], lane_id: Optional[str], *, no_cache: bool = False) -> Any:
    try:
        qbm_mod = load_probe_fn(root, "quality_baseline_manager", **build_lane_optional_kwargs(load_probe_fn, {}, lane_id=lane_id))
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
    root: Path, strict_verify: bool, dast_test_report: Optional[Dict[str, Any]], load_probe_fn: Callable[..., Any],
    lane_id: Optional[str] = None, *, stg_dir: Optional[Path] = None, excl_lanes: Optional[bool] = None, verify_holdout: bool = True,
) -> Optional[Dict[str, Any]]:
    """Misura pytest NVMe sharded + branch coverage con bypass su verify_holdout/strict_verify."""
    return cached_bundle_test_measure(
        root, stg_dir if stg_dir is not None else (root / ".staging"), excl_lanes, strict_verify, dast_test_report,
        _needs_live_cov_measure, _invoke_qbm_live_measure, _format_qbm_as_test_report, load_probe_fn,
        is_temp_ws=is_temp_workspace(root), lane_id=lane_id, verify_holdout=bool(verify_holdout), no_cache=bool(strict_verify),
    )


def _collect_bundle_verify_kwargs(
    root: Path, strict_verify: bool, dast_test_report: Optional[Dict[str, Any]], dast_report: Optional[Union[str, Path]],
    mutation_report: Optional[Any], allowed_files: Optional[Union[str, Sequence[str]]], scan_prod_frontend: bool,
    diff_aware: bool, profile: Optional[str], lane_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], bool]:
    v_kwargs: Dict[str, Any] = {"root_dir": root, "run_pytest": bool(strict_verify and dast_test_report is None), "strict_verify": bool(strict_verify), "test_report": dast_test_report}
    for opt_k, opt_v in (("dast_report", dast_report), ("mutation_report", mutation_report), ("allowed_files", allowed_files), ("scan_prod_frontend", True if scan_prod_frontend else None), ("diff_aware", True if diff_aware else None), ("profile", profile), ("lane_id", lane_id)):
        if opt_v is not None:
            v_kwargs[opt_k] = opt_v
    return v_kwargs, any(k in v_kwargs for k in ("allowed_files", "scan_prod_frontend", "diff_aware", "profile", "lane_id"))


def _invoke_rsi_verify_for_bundle(
    engine: Any, root: Path, strict_verify: bool, dast_test_report: Optional[Dict[str, Any]], dast_report: Optional[Union[str, Path]],
    mutation_report: Optional[Any], allowed_files: Optional[Union[str, Sequence[str]]], scan_prod_frontend: bool,
    diff_aware: bool = False, profile: Optional[str] = None, lane_id: Optional[str] = None,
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
    *, probe_hooks: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Esegue in-process le sonde GT-14 (6 -> 1) e salva atomicamente il bundle JSON."""
    t0, root, hk = time.perf_counter(), (Path(workspace_root).resolve() if workspace_root else engine.workspace_root), (probe_hooks or {})
    load_fn, ast_fn = hk.get("load_probe", _load_probe_module), hk.get("ast_guard", _run_ast_guard_probe)
    dast_fn, qbm_fn, rsi_fn = hk.get("dast", _run_dast_probe), hk.get("quality_baseline", _run_quality_baseline_probe), hk.get("rsi_verify", _invoke_rsi_verify_for_bundle)
    stg_dir, norm_lane, excl_lanes = resolve_staging_with_excl(root, lane_id=lane_id)
    probes: Dict[str, Any] = {}
    try:
        nri_cls = load_fn(root, "nk_session_handoff", lane_id=norm_lane).NKRegistryIndexer
        probes["registry_verify"] = instantiate_with_lane(nri_cls, root, lane_id=norm_lane, staging_dir=stg_dir).verify()
    except Exception as exc:
        probes["registry_verify"] = {"passed": False, "status": "ERROR", "issues": [f"registry_verify error: {exc}"]}
    try:
        pf_cls = load_fn(root, "nk_session_bootstrap", lane_id=norm_lane).PreflightHealthChecker
        pf_res = instantiate_with_lane(pf_cls, root, lane_id=norm_lane, staging_dir=stg_dir).run_full_check(auto_fix=False)
        probes["preflight_check"] = {**dict(pf_res), "passed": bool(pf_res.get("status") not in ("CRITICAL_FAIL", "FAIL") and not pf_res.get("issues_detected"))}
    except Exception as exc:
        probes["preflight_check"] = {"passed": False, "status": "ERROR", "issues_detected": [f"preflight_check error: {exc}"]}
    probes["ast_guard"] = ast_fn(root, stg_dir, load_fn, lane_id=norm_lane, excl_lanes=excl_lanes)
    dast_res, dast_test_report = dast_fn(root, stg_dir, bool(with_dast), load_fn, dast_report=dast_report, lane_id=norm_lane, strict_verify=bool(strict_verify))
    probes["dast_overlay"] = dast_res
    dast_test_report = _measure_strict_bundle_test_report(root, bool(strict_verify), dast_test_report, load_fn, lane_id=norm_lane, stg_dir=stg_dir, excl_lanes=excl_lanes, verify_holdout=True)
    eff_dast = _pick_effective_dast_report(bool(with_dast), dast_res, dast_report)
    eff_diff, eff_mut = _auto_resolve_bundle_diff_and_mut(root, stg_dir, excl_lanes, bool(strict_verify), bool(diff_aware), allowed_files, mutation_report, load_fn, norm_lane)
    try:
        probes["rsi_verify"] = rsi_fn(engine, root, bool(strict_verify), dast_test_report, eff_dast, eff_mut, allowed_files, scan_prod_frontend, diff_aware=eff_diff, profile=profile, lane_id=norm_lane)
    except Exception as exc:
        probes["rsi_verify"] = {"passed": False, "status": "ERROR", "violations": [f"rsi_verify error: {exc}"]}
    probes["quality_baseline"] = qbm_fn(root, stg_dir, probes, dast_test_report, load_fn, strict_verify=bool(strict_verify), lane_id=norm_lane)
    target_out = Path(output_path).resolve() if output_path is not None else resolve_gt14_bundle_path(root, lane_id=norm_lane)
    bundle_payload = strip_l3_persuasive_narrative(build_gt14_raw_bundle(root, norm_lane, target_out, round((time.perf_counter() - t0) * 1000.0, 2), probes, dast_res, bool(with_dast), bool(strict_verify)))
    ok_w, err_w = atomic_write_text(target_out, json.dumps(bundle_payload, indent=2, ensure_ascii=False))
    if not ok_w:
        raise OSError(f"Impossibile scrivere il bundle GT-14 {target_out}: {err_w}")
    return bundle_payload
