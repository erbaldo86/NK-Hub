# [ROLE]: GT-14 pytest target collection, trusted probe loader, and benchmark runners.
"""Sonde pytest isolate (target overlay, mirror NVMe, coverage) e caricatore moduli sonda fidati."""

from __future__ import annotations

from dataclasses import dataclass
import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from _internal.nk_common.isolated_test_runner import (
    is_temp_workspace,
    mirror_workspace_to_nvme,
    safe_rmtree,
    win32_detached_flags,
)
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.pytest_parallel import (
    resolve_coverage_source,
    run_parallel_pytest_shards,
    should_use_parallel_shards,
)
from _internal.nk_common.tas_ssot_io import parse_pytest_summary
from _internal.rsi_convergence_engine import (
    _scripts_dir,
    _workspace_root,
    load_staging_deleted_set_impl,
    normalize_rel_for_root,
    resolve_effective_staging,
)

_STDLIB_SUBPROCESS = subprocess
_STDLIB_DEVNULL = subprocess.DEVNULL
_ORIG_SUBPROCESS_RUN = subprocess.run


@dataclass(frozen=True)
class BenchmarkExecContext:
    """Contesto immutabile per eseguire una benchmark suite pytest preparata."""

    run_cwd: Path
    run_targets: List[str]
    basetemp: Path
    mirror_dir: Optional[Path]
    sp_mod: Any
    env: Dict[str, str]
    suite_path: Path
    with_coverage: bool = False
    kill_tree_fn: Optional[Callable[[int], None]] = None


@dataclass(frozen=True)
class BenchmarkSuiteRequest:
    """Parametri consolidati per eseguire una benchmark suite isolata."""

    engine: Any
    benchmark_suite: Path | str
    root_dir: Optional[Path] = None
    lane_id: Optional[str] = None
    staging_dir: Optional[Path] = None
    with_coverage: bool = False
    kill_tree_fn: Optional[Callable[[int], None]] = None
    subprocess_mod: Any = None


def _resolve_tests_subdir(root: Path, stg_dir: Optional[Path] = None) -> str:
    return resolve_project_layout(root, staging_dir=stg_dir)["python_tests_dir"] or "tests"


def _resolve_benchmark_suite_path(
    base_root: Path,
    engine: Any,
    benchmark_suite: Path | str,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Path:
    raw_p = Path(benchmark_suite)
    if raw_p.is_absolute():
        return raw_p
    norm_rel = normalize_rel_for_root(base_root, str(benchmark_suite))
    stg_root = resolve_effective_staging(base_root, lane_id=lane_id, staging_dir=staging_dir)
    if norm_rel == "tests":
        norm_rel = _resolve_tests_subdir(base_root, stg_root)
    candidates = (
        stg_root / norm_rel,
        base_root / norm_rel,
        engine.workspace_root / ".staging" / norm_rel,
    )
    for cand in candidates:
        if cand.exists():
            return cand.resolve()
    return (base_root / norm_rel).resolve()


def _normalize_suite_dir_target(
    suite_path: Path, base_root: Path, stg_root: Path, tests_rel: str
) -> Path:
    if suite_path.is_dir():
        return suite_path
    legacy_dirs = ((base_root / "tests").resolve(), (stg_root / "tests").resolve())
    if suite_path.resolve() not in legacy_dirs:
        return suite_path
    stg_tests, prod_tests = stg_root / tests_rel, base_root / tests_rel
    return stg_tests if stg_tests.is_dir() else prod_tests


def _collect_overlay_pytest_files(
    prod_tests: Path, stg_tests: Path, tests_rel: str, deleted_rel: Set[str]
) -> List[str]:
    overlay: Dict[str, Path] = {}
    if prod_tests.is_dir():
        for tf in sorted(prod_tests.rglob("test_*.py")):
            rel_pos = tf.relative_to(prod_tests).as_posix()
            if "__pycache__" not in tf.parts and f"{tests_rel}/{rel_pos}" not in deleted_rel:
                overlay[rel_pos] = tf
    for tf in sorted(stg_tests.rglob("test_*.py")):
        if "__pycache__" not in tf.parts:
            overlay[tf.relative_to(stg_tests).as_posix()] = tf
    return [str(overlay[k]) for k in sorted(overlay)]


def _collect_pytest_targets(
    suite_path: Path,
    base_root: Path,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> List[str]:
    if suite_path.is_file() and suite_path.suffix == ".py":
        return [str(suite_path.resolve())]
    stg_root = resolve_effective_staging(base_root, lane_id=lane_id, staging_dir=staging_dir)
    tests_rel = _resolve_tests_subdir(base_root, stg_root)
    eff_suite = _normalize_suite_dir_target(suite_path, base_root, stg_root, tests_rel)
    if not eff_suite.is_dir():
        return []
    stg_tests, prod_tests = stg_root / tests_rel, base_root / tests_rel
    is_root_tests = eff_suite.resolve() in (prod_tests.resolve(), stg_tests.resolve())
    if not is_root_tests or not stg_tests.is_dir():
        return [str(eff_suite.resolve())] if any(eff_suite.rglob("test_*.py")) else []
    deleted_rel = load_staging_deleted_set_impl(base_root, lane_id=lane_id, staging_dir=staging_dir)
    return _collect_overlay_pytest_files(prod_tests, stg_tests, tests_rel, deleted_rel)


def _map_mirror_target(
    t_str: str, base_root: Path, mirror_dir: Path, stg_root: Optional[Path] = None
) -> str:
    tp = Path(t_str).resolve()
    stg_res = (stg_root if stg_root is not None else (base_root / ".staging")).resolve()
    if tp.is_relative_to(stg_res):
        return str(mirror_dir / tp.relative_to(stg_res))
    if tp.is_relative_to(base_root.resolve()):
        return str(mirror_dir / tp.relative_to(base_root.resolve()))
    return t_str


def _build_nvme_mirror_kwargs(
    stg_root: Path, lane_id: Optional[str], staging_dir: Optional[Path]
) -> Dict[str, Any]:
    m_kw: Dict[str, Any] = {"prefix": "nk_rsi_iso_", "apply_overlay": True}
    if staging_dir is not None:
        m_kw["staging_dir"] = stg_root
    elif lane_id is not None:
        m_kw["lane_id"] = lane_id
    return m_kw


def _prepare_temp_ws_exec(
    base_root: Path, stg_root: Path, pytest_targets: List[str], env: Dict[str, str]
) -> Tuple[Path, List[str], Path, Optional[Path], Optional[Path]]:
    py_paths: List[str] = []
    if stg_root.is_dir():
        py_paths.append(str(stg_root))
    py_paths.append(str(base_root))
    if (base_root / "backend").is_dir():
        py_paths.append(str(base_root / "backend"))
    if existing_pp := env.get("PYTHONPATH", ""):
        py_paths.append(existing_pp)
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    bt_tmp_dir = Path(tempfile.mkdtemp(prefix="nk_rsi_bt_"))
    return base_root, pytest_targets, bt_tmp_dir, None, bt_tmp_dir


def _prepare_pytest_execution(
    base_root: Path,
    suite_path: Path,
    pytest_targets: List[str],
    env: Dict[str, str],
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Tuple[Path, List[str], Path, Optional[Path], Optional[Path]]:
    stg_root = resolve_effective_staging(base_root, lane_id=lane_id, staging_dir=staging_dir)
    if is_temp_workspace(base_root):
        return _prepare_temp_ws_exec(base_root, stg_root, pytest_targets, env)
    tests_rel = _resolve_tests_subdir(base_root, stg_root)
    stg_tests, prod_tests = stg_root / tests_rel, base_root / tests_rel
    mirror_dir = mirror_workspace_to_nvme(
        base_root, **_build_nvme_mirror_kwargs(stg_root, lane_id, staging_dir)
    )
    try:
        is_tests_dir = suite_path.is_dir() and suite_path.resolve() in (
            prod_tests.resolve(),
            stg_tests.resolve(),
        )
        targets = (
            [str(mirror_dir / tests_rel)]
            if is_tests_dir
            else [
                _map_mirror_target(t, base_root, mirror_dir, stg_root=stg_root)
                for t in pytest_targets
            ]
        )
        pp_parts = [str(mirror_dir / "backend"), str(mirror_dir)]
        env["PYTHONPATH"] = os.pathsep.join(
            pp_parts if (mirror_dir / "backend").is_dir() else [str(mirror_dir)]
        )
        basetemp = mirror_dir.parent / "bt"
        basetemp.mkdir(parents=True, exist_ok=True)
    except Exception:
        safe_rmtree(mirror_dir.parent)
        raise
    return mirror_dir, targets, basetemp, mirror_dir, None


def _build_rsi_pytest_env() -> Dict[str, str]:
    """Prepara ambiente UTF-8 isolato senza plugin autoload e senza residui coverage."""
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "NK_SKIP_PYTEST_MIRROR_HINT": "1",
    }
    env.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    env.setdefault("NK_PYTEST_WORKERS", str(min(10, max(2, os.cpu_count() or 4))))
    cov_keys = ("COV_CORE_SOURCE", "COV_CORE_CONFIG", "COV_CORE_DATAFILE", "COVERAGE_PROCESS_START")
    for cov_k in cov_keys:
        env.pop(cov_k, None)
    return env


def _calc_cov_pct(totals: Dict[str, Any], pct_key: str, num_key: str, cov_key: str) -> float:
    raw_pct = totals.get(pct_key)
    if raw_pct is not None:
        return round(float(raw_pct), 2)
    denom = float(totals.get(num_key, 0) or 0)
    if denom <= 0:
        return 0.0
    return round((float(totals.get(cov_key, 0) or 0) / denom) * 100.0, 2)


def _extract_cov_totals_simple(cov_json: Optional[Path]) -> Dict[str, float]:
    if cov_json is None or not cov_json.is_file():
        return {}
    try:
        totals = json.loads(cov_json.read_text(encoding="utf-8-sig")).get("totals")
    except (OSError, UnicodeDecodeError, ValueError, AttributeError):
        return {}
    if not isinstance(totals, dict) or not totals:
        return {}
    br_pct = _calc_cov_pct(totals, "percent_branches_covered", "num_branches", "covered_branches")
    st_pct = _calc_cov_pct(totals, "percent_statements_covered", "num_statements", "covered_lines")
    comb_pct = round(float(totals.get("percent_covered", br_pct)), 2)
    return {
        "true_branch_coverage_pct": br_pct,
        "statement_coverage_pct": st_pct,
        "combined_coverage_pct": comb_pct,
    }


def _extract_fail_hint(log_text: str) -> str:
    hits = [
        ln.strip()
        for ln in str(log_text or "").splitlines()
        if ln.lstrip().startswith(("FAILED ", "ERROR "))
    ]
    return f" | fails: {'; '.join(hits[:3])}" if hits else ""


def _append_fail_hint(t_fail: int, fail_hint: str) -> str:
    return fail_hint if (t_fail > 0 and fail_hint) else ""


def _build_outcome_dict(
    counts: Tuple[int, int, int, int, int, int],
    *,
    executed: bool,
    passed: bool,
    duration_s: Optional[float],
    suite_path: Path,
    details: str,
) -> Dict[str, Any]:
    t_pass, t_fail, t_skip, t_xfail, t_desel, t_total = counts
    eff_total = max(t_total, t_fail) if executed and t_total == 0 else t_total
    rate = round((float(t_pass) / float(t_total)) * 100.0, 2) if t_total > 0 else 0.0
    out: Dict[str, Any] = {
        "executed": executed,
        "executed_pytest": executed,
        "passed": passed,
        "pass_rate_pct": rate,
        "total": t_total,
        "passed_count": t_pass,
        "failed_count": t_fail,
        "skipped_count": t_skip,
        "tests_skipped": t_skip,
        "tests_failed": t_fail,
        "tests_passed": t_pass,
        "tests_total": eff_total,
        "duration_s": duration_s,
        "suite_path": str(suite_path),
        "details": details,
    }
    if executed:
        out["xfailed_count"] = t_xfail
        out["deselected_count"] = t_desel
    return out


def _format_parsed_pytest_outcome(
    parsed: Dict[str, Any],
    returncode: int,
    suite_path: Path,
    duration_s: float,
    *,
    fail_hint: str = "",
) -> Dict[str, Any]:
    """Compone l'esito normalizzato della benchmark suite dal riepilogo pytest."""
    t_pass = int(parsed.get("passed", 0))
    t_skip = int(parsed.get("tests_skipped", parsed.get("skipped", 0)))
    t_xfail = int(parsed.get("xfailed", 0))
    t_desel = int(parsed.get("deselected", 0))
    t_fail = int(parsed.get("failed", 0)) + int(parsed.get("errors", 0))
    if returncode != 0 and t_fail == 0:
        t_fail = 1
    t_total = t_pass + t_fail + t_skip
    if t_total == 0:
        return _build_outcome_dict(
            (0, 1, 0, t_xfail, t_desel, 0),
            executed=True,
            passed=False,
            duration_s=duration_s,
            suite_path=suite_path,
            details="Benchmark pytest: 0 test raccolti (suite vuota rifiutata).",
        )
    suite_ok = (
        t_fail == 0
        and t_skip == 0
        and t_xfail == 0
        and t_desel == 0
        and returncode == 0
        and t_pass > 0
    )
    hint = _append_fail_hint(t_fail, fail_hint)
    details = (
        f"Benchmark pytest: {t_pass} passed, {t_fail} failed, {t_skip} skipped, "
        f"{t_xfail} xfailed, {t_desel} deselected.{hint}"
    )
    return _build_outcome_dict(
        (t_pass, t_fail, t_skip, t_xfail, t_desel, t_total),
        executed=True,
        passed=suite_ok,
        duration_s=duration_s,
        suite_path=suite_path,
        details=details,
    )


def _build_pytest_outcome(proc: Any, suite_path: Path, duration_s: float) -> Dict[str, Any]:
    parsed = parse_pytest_summary(proc.stdout, proc.stderr)
    fail_hint = _extract_fail_hint(f"{proc.stdout}\n{proc.stderr}")
    return _format_parsed_pytest_outcome(
        parsed, int(proc.returncode), suite_path, duration_s, fail_hint=fail_hint
    )


def _normalize_mirror_rel_targets(mirror_dir: Path, run_targets: List[str]) -> List[str]:
    m_res = mirror_dir.resolve()
    rel_targets: List[str] = []
    for rt in run_targets:
        rtp = Path(rt).resolve()
        rel_targets.append(
            rtp.relative_to(m_res).as_posix() if rtp.is_relative_to(m_res) else str(rt)
        )
    return rel_targets or ["tests"]


def _attach_cov_if_enabled(out: Dict[str, Any], cov_json: Optional[Path]) -> Dict[str, Any]:
    if cov_json is not None:
        out.update(_extract_cov_totals_simple(cov_json))
    return out


def _run_rsi_parallel_nvme(ctx: BenchmarkExecContext) -> Optional[Dict[str, Any]]:
    """Esegue la suite pytest con sharding parallelo NVMe quando idoneo."""
    if ctx.mirror_dir is None:
        return None
    rel_targets = _normalize_mirror_rel_targets(ctx.mirror_dir, ctx.run_targets)
    par_files = should_use_parallel_shards(rel_targets, ("-q",), ctx.mirror_dir, ctx.env)
    if not par_files:
        return None
    par_tmp = Path(tempfile.mkdtemp(prefix="nk_rsi_par_"))
    try:
        junit_xml = par_tmp / "junit.xml"
        cov_json = (par_tmp / "cov.json") if ctx.with_coverage else None
        par = run_parallel_pytest_shards(
            mirror_dir=ctx.mirror_dir,
            mirror_root=ctx.mirror_dir.parent,
            test_files=par_files,
            base_env=ctx.env,
            extra_args=("-q",),
            timeout_sec=(300.0 if ctx.with_coverage else 240.0),
            coverage=ctx.with_coverage,
            cov_json=cov_json,
            junit_xml_path=junit_xml,
            log_file=(par_tmp / "par.log"),
            kill_tree_fn=ctx.kill_tree_fn,
            detached_flags=win32_detached_flags(),
        )
        parsed = parse_pytest_summary(par["log_text"], "", junit_xml_path=junit_xml)
        outcome = _format_parsed_pytest_outcome(
            parsed,
            int(par["rc"]),
            ctx.suite_path,
            round(float(par["duration_s"]), 2),
            fail_hint=_extract_fail_hint(par["log_text"]),
        )
        return _attach_cov_if_enabled(outcome, cov_json)
    finally:
        safe_rmtree(par_tmp)


def _pick_subprocess_mod(fallback_mod: Any = None) -> Any:
    mod_keys = (
        "_internal.rsi_convergence_engine.loop_and_cove",
        "_internal.rsi_convergence_engine.benchmark_and_vibe",
    )
    for mk in mod_keys:
        sub_m = getattr(sys.modules.get(mk), "subprocess", None)
        if sub_m is not None and sub_m is not _STDLIB_SUBPROCESS:
            return sub_m
    return fallback_mod if fallback_mod is not None else subprocess


def _run_single_proc_pytest(ctx: BenchmarkExecContext) -> Dict[str, Any]:
    cmd = [sys.executable, "-B", "-u", "-m", "pytest", *ctx.run_targets]
    cmd.extend(["-p", "no:cacheprovider", "--import-mode=importlib"])
    cmd.extend([f"--basetemp={ctx.basetemp.as_posix()}", "-q"])
    cov_tmp = Path(tempfile.mkdtemp(prefix="nk_rsi_cov_")) if ctx.with_coverage else None
    cov_json = (cov_tmp / "cov.json") if cov_tmp is not None else None
    run_env = (
        {**ctx.env, "COVERAGE_FILE": str(cov_tmp / ".coverage")} if cov_tmp is not None else ctx.env
    )
    if cov_json is not None:
        cov_p = ["-p", "pytest_cov"] if run_env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
        cmd.extend(
            [
                *cov_p,
                f"--cov={resolve_coverage_source(ctx.run_cwd)}",
                "--cov-branch",
                f"--cov-report=json:{cov_json.as_posix()}",
            ]
        )
    try:
        t0 = time.perf_counter()
        proc = ctx.sp_mod.run(
            cmd,
            cwd=str(ctx.run_cwd),
            env=run_env,
            stdin=getattr(ctx.sp_mod, "DEVNULL", _STDLIB_DEVNULL),
            creationflags=win32_detached_flags(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=(300 if ctx.with_coverage else 240),
            shell=False,
        )
        outcome = _build_pytest_outcome(proc, ctx.suite_path, round(time.perf_counter() - t0, 2))
        return _attach_cov_if_enabled(outcome, cov_json)
    finally:
        if cov_tmp is not None:
            safe_rmtree(cov_tmp)


def _execute_prepared_benchmark(ctx: BenchmarkExecContext) -> Dict[str, Any]:
    """Esegue la suite pytest in NVMe sharded o fallback single-process."""
    is_real_subproc = (
        ctx.mirror_dir is not None
        and ctx.sp_mod is _STDLIB_SUBPROCESS
        and getattr(ctx.sp_mod, "run", None) is _ORIG_SUBPROCESS_RUN
    )
    if is_real_subproc:
        par_res = _run_rsi_parallel_nvme(ctx)
        if par_res is not None:
            return par_res
    return _run_single_proc_pytest(ctx)


def run_benchmark_suite_core(req: BenchmarkSuiteRequest) -> Dict[str, Any]:
    """Esegue pytest reale isolato (-B, NVMe) mantenendo tests_skipped separato da tests_failed."""
    base_root = Path(req.root_dir).resolve() if req.root_dir else req.engine.workspace_root
    suite_path = _resolve_benchmark_suite_path(
        base_root,
        req.engine,
        req.benchmark_suite,
        lane_id=req.lane_id,
        staging_dir=req.staging_dir,
    )
    pytest_targets = _collect_pytest_targets(
        suite_path, base_root, lane_id=req.lane_id, staging_dir=req.staging_dir
    )
    if not pytest_targets:
        return _build_outcome_dict(
            (0, 0, 0, 0, 0, 0),
            executed=False,
            passed=False,
            duration_s=None,
            suite_path=suite_path,
            details=f"Suite pytest non valida o assente: {suite_path}",
        )
    env = _build_rsi_pytest_env()
    sp_mod = _pick_subprocess_mod(req.subprocess_mod)
    mirror_dir: Optional[Path] = None
    bt_tmp_dir: Optional[Path] = None
    try:
        run_cwd, run_targets, basetemp, mirror_dir, bt_tmp_dir = _prepare_pytest_execution(
            base_root,
            suite_path,
            pytest_targets,
            env,
            lane_id=req.lane_id,
            staging_dir=req.staging_dir,
        )
        ctx = BenchmarkExecContext(
            run_cwd=run_cwd,
            run_targets=run_targets,
            basetemp=basetemp,
            mirror_dir=mirror_dir,
            sp_mod=sp_mod,
            env=env,
            suite_path=suite_path,
            with_coverage=req.with_coverage,
            kill_tree_fn=req.kill_tree_fn,
        )
        return _execute_prepared_benchmark(ctx)
    except Exception as exc:
        out = {
            "executed": False,
            "executed_pytest": False,
            "passed": False,
            "tests_failed": 1,
            "tests_passed": 0,
            "tests_total": 1,
            "tests_skipped": 0,
            "duration_s": None,
            "suite_path": str(suite_path),
            "details": f"Errore esecuzione benchmark suite: {exc}",
        }
        return out
    finally:
        if bt_tmp_dir is not None:
            safe_rmtree(bt_tmp_dir)
        if mirror_dir is not None:
            safe_rmtree(mirror_dir.parent)


def _collect_trusted_probe_dirs(root: Path) -> List[Path]:
    prod_dirs: List[Path] = []
    candidates = (
        (root / "scripts").resolve(),
        Path(_scripts_dir).resolve(),
        (Path(_workspace_root) / "scripts").resolve(),
    )
    for cand in candidates:
        if any(part.lower() == ".staging" for part in cand.parts):
            continue
        if cand.is_dir() and cand not in prod_dirs:
            prod_dirs.append(cand)
    return prod_dirs


def _load_module_from_trusted_path(mod_name: str, fpath: Path) -> Optional[Any]:
    parent_dir = str(fpath.parent)
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
    existing = sys.modules.get(mod_name)
    if existing is not None and getattr(existing, "__file__", None):
        try:
            if Path(str(existing.__file__)).resolve() == fpath.resolve():
                return existing
        except OSError:
            pass
    spec = importlib.util.spec_from_file_location(mod_name, str(fpath))
    if not (spec and spec.loader):
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        if existing is not None:
            sys.modules[mod_name] = existing
        else:
            sys.modules.pop(mod_name, None)
        raise
    return mod


def _load_probe_module(root: Path, mod_name: str, *, lane_id: Optional[str] = None) -> Any:
    """Carica un modulo sonda solo da directory prod fidate (mai da .staging/ nel processo TCB)."""
    _ = lane_id
    for prod_dir in _collect_trusted_probe_dirs(root):
        fpath = prod_dir / f"{mod_name}.py"
        if not fpath.is_file():
            continue
        loaded = _load_module_from_trusted_path(mod_name, fpath)
        if loaded is not None:
            return loaded
    return importlib.import_module(mod_name)


__all__ = [
    "BenchmarkExecContext",
    "BenchmarkSuiteRequest",
    "_ORIG_SUBPROCESS_RUN",
    "_STDLIB_DEVNULL",
    "_STDLIB_SUBPROCESS",
    "_append_fail_hint",
    "_attach_cov_if_enabled",
    "_build_nvme_mirror_kwargs",
    "_build_outcome_dict",
    "_build_pytest_outcome",
    "_build_rsi_pytest_env",
    "_calc_cov_pct",
    "_collect_overlay_pytest_files",
    "_collect_pytest_targets",
    "_collect_trusted_probe_dirs",
    "_execute_prepared_benchmark",
    "_extract_cov_totals_simple",
    "_extract_fail_hint",
    "_format_parsed_pytest_outcome",
    "_load_module_from_trusted_path",
    "_load_probe_module",
    "_map_mirror_target",
    "_normalize_mirror_rel_targets",
    "_normalize_suite_dir_target",
    "_pick_subprocess_mod",
    "_prepare_pytest_execution",
    "_prepare_temp_ws_exec",
    "_resolve_benchmark_suite_path",
    "_resolve_tests_subdir",
    "_run_rsi_parallel_nvme",
    "_run_single_proc_pytest",
    "run_benchmark_suite_core",
]
