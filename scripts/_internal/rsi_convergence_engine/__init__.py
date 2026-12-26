# -*- coding: utf-8 -*-
"""
Package core RSI Convergence Engine: costanti, overlay, lazy bridge, conflict AST e benchmark gate.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from _internal.nk_common.nvme_base_cache import get_repo_snapshot_cache
from _internal.nk_common.paths import (
    reconfigure_streams as _nk_reconfigure_streams,
    resolve_scripts_dir,
    resolve_workspace_root,
)

from _internal.rsi_convergence_engine.overlay_and_epistemic import (  # noqa: F401
    EXCLUDED_SCAN_DIRS,
    _FLIP_OP_MAP,
    _OP_MAP,
    _collect_overlay_md_files,
    _detect_assertion_epistemic_conflict,
    _extract_lhs_op_rhs,
    _is_excluded_rel_path,
    _is_literal_conflict,
    _literals_strictly_distinct,
    _numeric_bounds_disjoint,
    _parse_deleted_manifest_rels,
    _parse_single_assertion_ast,
    _safe_numeric_disjoint,
    _scan_md_tree,
    _should_include_md_entry,
    _strip_leading_prefix,
    _strip_root_and_staging_prefix,
    load_staging_deleted_set_impl,
    normalize_rel_for_root,
    resolve_candidate_impl,
    resolve_effective_staging,
)

_scripts_dir = Path(resolve_scripts_dir(__file__))
_workspace_root = Path(resolve_workspace_root(__file__))

for _p in (
    _workspace_root,
    _workspace_root / "scripts",
    _workspace_root / ".staging" / "scripts",
    _scripts_dir,
):
    if _p.exists() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
if str(_scripts_dir) in sys.path:
    sys.path.remove(str(_scripts_dir))
sys.path.insert(0, str(_scripts_dir))

_IPC_LOCK = threading.Lock()
_IPC_CACHE: Dict[str, Any] = {}
_HOOKS: Dict[str, Callable[..., Any]] = {}
_FALLBACK_STATE: Dict[str, Any] = {
    "reconfigured": False,
    "hsm_loaded": False,
    "hsm_cls": None,
    "agv_loaded": False,
    "agv_cls": None,
    "ste100_fn": None,
    "grounding_fn": None,
}
MODE_ITERATION_CAPS: Dict[str, int] = {
    "mode_d": 0,
    "d": 0,
    "discovery": 0,
    "mode_c": 2,
    "c": 2,
    "vibe": 2,
    "mode_b": 3,
    "b": 3,
    "fast": 3,
    "mode_a": 4,
    "a": 4,
    "sovereign": 4,
}
VIBE_SCAN_SUFFIXES: Tuple[str, ...] = (".py", ".md", ".json", ".ts", ".tsx", ".js", ".jsx", ".css")
_TELEMETRY_LOCK = threading.Lock()
_FILE_AST_CACHE: Dict[Tuple[str, int, int], Tuple[str, Optional[ast.AST]]] = {}


def _load_ipc_contract_tuple() -> Tuple[Any, Any, Any]:
    try:
        from schemas.nk_ipc_contracts import (
            RSIDefectVector as _vec,
            RSIIterationRecord as _rec,
            RSISessionReport as _rep,
        )
    except ImportError:
        from scripts.schemas.nk_ipc_contracts import (
            RSIDefectVector as _vec,
            RSIIterationRecord as _rec,
            RSISessionReport as _rep,
        )
    return _vec, _rec, _rep


def _get_ipc_contracts() -> Tuple[Any, Any, Any]:
    """Carica pigramente i contratti Pydantic RSI."""
    if "RSIDefectVector" in _IPC_CACHE:
        return (
            _IPC_CACHE["RSIDefectVector"],
            _IPC_CACHE["RSIIterationRecord"],
            _IPC_CACHE["RSISessionReport"],
        )
    with _IPC_LOCK:
        if "RSIDefectVector" not in _IPC_CACHE:
            _vec, _rec, _rep = _load_ipc_contract_tuple()
            _IPC_CACHE.update(
                {"RSIDefectVector": _vec, "RSIIterationRecord": _rec, "RSISessionReport": _rep}
            )
        return (
            _IPC_CACHE["RSIDefectVector"],
            _IPC_CACHE["RSIIterationRecord"],
            _IPC_CACHE["RSISessionReport"],
        )


def __getattr__(name: str) -> Any:
    """Risolve pigramente i contratti RSI Pydantic al primo accesso."""
    if name in ("RSIDefectVector", "DefectVector"):
        return _get_ipc_contracts()[0]
    if name == "RSIIterationRecord":
        return _get_ipc_contracts()[1]
    if name == "RSISessionReport":
        return _get_ipc_contracts()[2]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _get_cached_file_and_ast(file_path: Path) -> Tuple[str, Optional[ast.AST]]:
    """Restituisce (source_text, ast_tree) delegando a RepoSnapshotCache condivisa."""
    resolved = file_path.resolve()
    st = resolved.stat()
    key = (str(resolved), int(st.st_mtime_ns), int(st.st_size))
    if key in _FILE_AST_CACHE:
        return _FILE_AST_CACHE[key]
    source_text, ast_tree, _ = get_repo_snapshot_cache().get_text_and_ast(resolved)
    _FILE_AST_CACHE[key] = (source_text, ast_tree)
    return source_text, ast_tree


def register_lazy_hooks(
    *,
    reconfigure_fn: Callable[[], None],
    hsm_fn: Callable[[], Any],
    agv_fn: Callable[[], Any],
    ste100_fn: Callable[[], Callable[..., Dict[str, Any]]],
    grounding_fn: Callable[[], Optional[Callable[..., Dict[str, Any]]]],
) -> None:
    """Registra i callback lazy della facciata RSI."""
    _HOOKS.update(
        {
            "reconfigure": reconfigure_fn,
            "hsm": hsm_fn,
            "agv": agv_fn,
            "ste100": ste100_fn,
            "grounding": grounding_fn,
        }
    )


def _import_first_attr(candidates: Tuple[Tuple[str, str], ...]) -> Any:
    for mod_name, attr_name in candidates:
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, attr_name):
                return getattr(mod, attr_name)
        except ImportError:
            continue
    return None


def fallback_load_ntt_module(
    scripts_dir: Optional[Path] = None, workspace_root: Optional[Path] = None
) -> Any:
    """Carica esplicitamente scripts/nk_transcript_tools.py in assenza della facciata."""
    s_dir, ws_root = Path(scripts_dir or _scripts_dir), Path(workspace_root or _workspace_root)
    for cand in (
        s_dir / "nk_transcript_tools.py",
        ws_root / ".staging" / "scripts" / "nk_transcript_tools.py",
        ws_root / "scripts" / "nk_transcript_tools.py",
    ):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("_rsi_nk_transcript_tools_fallback", cand)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    return None


def get_reconfigure_streams() -> None:
    if callable(fn := _HOOKS.get("reconfigure")):
        fn()
    elif not _FALLBACK_STATE["reconfigured"]:
        _nk_reconfigure_streams()
        _FALLBACK_STATE["reconfigured"] = True


def _direct_load_hsm_cls() -> Any:
    if not _FALLBACK_STATE["hsm_loaded"]:
        _FALLBACK_STATE["hsm_loaded"] = True
        _FALLBACK_STATE["hsm_cls"] = _import_first_attr(
            (
                ("_internal.healing_snapshot_rollback", "HealingSnapshotManager"),
                ("healing_snapshot_rollback", "HealingSnapshotManager"),
                ("scripts.healing_snapshot_rollback", "HealingSnapshotManager"),
            )
        )
    return _FALLBACK_STATE["hsm_cls"]


def get_healing_snapshot_manager_cls() -> Any:
    return fn() if callable(fn := _HOOKS.get("hsm")) else _direct_load_hsm_cls()


def _direct_load_agv_cls() -> Any:
    if not _FALLBACK_STATE["agv_loaded"]:
        _FALLBACK_STATE["agv_loaded"] = True
        _FALLBACK_STATE["agv_cls"] = _import_first_attr(
            (
                ("ast_guard_validator", "ASTGuardValidator"),
                ("scripts.ast_guard_validator", "ASTGuardValidator"),
            )
        )
    return _FALLBACK_STATE["agv_cls"]


def get_ast_guard_validator() -> Any:
    return fn() if callable(fn := _HOOKS.get("agv")) else _direct_load_agv_cls()


def _direct_load_ste100_fn() -> Callable[..., Dict[str, Any]]:
    if _FALLBACK_STATE["ste100_fn"] is None:
        res = _import_first_attr(
            (
                ("nk_transcript_tools", "verify_ste100_compliance"),
                ("scripts.nk_transcript_tools", "verify_ste100_compliance"),
            )
        )
        if res is None and (mod := fallback_load_ntt_module()):
            res = getattr(mod, "verify_ste100_compliance", None)
        if res is None:
            raise RuntimeError("SSOT nk_transcript_tools.verify_ste100_compliance non disponibile.")
        _FALLBACK_STATE["ste100_fn"] = res
    return _FALLBACK_STATE["ste100_fn"]


def get_ste100_validator() -> Callable[..., Dict[str, Any]]:
    return fn() if callable(fn := _HOOKS.get("ste100")) else _direct_load_ste100_fn()


def _direct_load_grounding_fn() -> Optional[Callable[..., Dict[str, Any]]]:
    if _FALLBACK_STATE["grounding_fn"] is None:
        res = _import_first_attr(
            (
                ("nk_transcript_tools", "verify_report_grounding"),
                ("scripts.nk_transcript_tools", "verify_report_grounding"),
            )
        )
        if res is None and (mod := fallback_load_ntt_module()):
            res = getattr(mod, "verify_report_grounding", None)
        _FALLBACK_STATE["grounding_fn"] = res
    return _FALLBACK_STATE["grounding_fn"]


def get_report_grounding_validator() -> Optional[Callable[..., Dict[str, Any]]]:
    return fn() if callable(fn := _HOOKS.get("grounding")) else _direct_load_grounding_fn()


def facade_get_cached_attr(
    facade_ns: Dict[str, Any], flag_key: str, val_key: str, getter: Callable[[], Any]
) -> Any:
    """Helper stateless per mantenere CC=1 e nesting=0 nelle funzioni della facciata."""
    if flag_key and facade_ns.get(flag_key):
        return facade_ns.get(val_key)
    if not flag_key and facade_ns.get(val_key) is not None:
        return facade_ns[val_key]
    val = getter()
    facade_ns[val_key] = val
    if flag_key:
        facade_ns[flag_key] = True
    return val


def facade_ensure_exports_loaded(
    facade_ns: Dict[str, Any], export_map: Dict[str, Tuple[str, str]], **hook_fns: Any
) -> Dict[str, Any]:
    """Registra hook e popola gli export della facciata preservando CC=1 lato facciata."""
    if not facade_ns.get("_HOOKS_REGISTERED"):
        register_lazy_hooks(**hook_fns)
        facade_ns["_HOOKS_REGISTERED"] = True
    if not facade_ns.get("_EXPORTS_LOADED"):
        for exp_name, (mod_path, attr_name) in export_map.items():
            facade_ns[exp_name] = getattr(importlib.import_module(mod_path), attr_name)
        facade_ns["_EXPORTS_LOADED"] = True
    return facade_ns


def _has_auto_test_files(
    root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> bool:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    return any(
        cand.is_dir() and any(cand.rglob("test_*.py"))
        for cand in (root / "tests", stg_root / "tests")
    )


def _build_injected_check(
    test_report: Dict[str, Any], counts: Tuple[int, int, int, int, int]
) -> Dict[str, Any]:
    from _internal.rsi_convergence_engine.report_sanitizers import (
        _BENCH_COV_KEYS,
        injected_check_passed_ext,
    )

    b_passed, b_failed, b_skipped, b_xfailed, b_desel = counts
    raw_tot = test_report.get("tests_total", max(0, b_passed + b_failed + b_skipped))
    rep_ok, b_total_i = injected_check_passed_ext(counts, raw_tot)
    bench_cov = {
        k: test_report[k]
        for k in _BENCH_COV_KEYS
        if k in test_report and test_report[k] is not None
    }
    return {
        "executed": True,
        "injected": True,
        "passed": rep_ok,
        "tests_passed": b_passed,
        "tests_failed": b_failed,
        "tests_skipped": b_skipped,
        "xfailed_count": b_xfailed,
        "deselected_count": b_desel,
        "tests_total": b_total_i,
        **bench_cov,
        "details": (
            f"Injected test report: {b_passed}/{b_total_i} passed, "
            f"{b_skipped} skipped, {b_xfailed} xfailed, {b_desel} deselected."
        ),
    }


def _evaluate_injected_test_report(
    test_report: Dict[str, Any],
    measured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
) -> Tuple[int, int, int]:
    """Valuta un test_report iniettato rifiutando status='', campi None o non finiti."""
    from _internal.rsi_convergence_engine.report_sanitizers import parse_injected_counts_ext

    valid, bad_label, counts = parse_injected_counts_ext(test_report)
    if not valid or counts is None:
        violations.append(f"Injected test_report incompleto o status invalido ({bad_label}).")
        checks["benchmark_suite"] = {
            "executed": False,
            "injected": True,
            "passed": False,
            "tests_passed": 0,
            "tests_failed": 1,
            "tests_skipped": 0,
            "xfailed_count": 0,
            "deselected_count": 0,
            "tests_total": 0,
        }
        return 1, 0, 0
    measured_components.append("benchmark_suite")
    chk = _build_injected_check(test_report, counts)
    checks["benchmark_suite"] = chk
    if not chk["passed"]:
        violations.append(chk["details"])
    return int(counts[1]), int(counts[0]), int(chk["tests_total"])


def _eval_injected_or_block_strict(
    test_report: Dict[str, Any],
    strict_verify: bool,
    allow_injected_in_strict: bool,
    measured_components: List[str],
    unmeasured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
) -> Tuple[int, int, int]:
    if strict_verify and not allow_injected_in_strict:
        violations.append("test_report iniettato non consentito con verifica strict CLI.")
        checks["benchmark_suite"] = {
            "executed": False,
            "injected": True,
            "passed": False,
            "tests_passed": 0,
            "tests_failed": 1,
            "tests_skipped": 0,
            "tests_total": 0,
        }
        unmeasured_components.append("benchmark_suite")
        return 1, 0, 0
    return _evaluate_injected_test_report(test_report, measured_components, checks, violations)


def _build_bench_opt_kw(
    params: Any, lane_id: Optional[str], staging_dir: Optional[Path], with_coverage: bool
) -> Dict[str, Any]:
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    opts: Dict[str, Any] = {}
    for k, v in (
        ("lane_id", lane_id),
        ("staging_dir", staging_dir),
        ("with_coverage", True if with_coverage else None),
    ):
        if v is not None and (has_kw or k in params):
            opts[k] = v
    return opts


def _call_bench_suite(
    engine: Any,
    target: str,
    root: Path,
    lane_id: Optional[str],
    staging_dir: Optional[Path],
    with_coverage: bool = False,
) -> Dict[str, Any]:
    kw: Dict[str, Any] = {"root_dir": root}
    try:
        params = inspect.signature(engine.run_benchmark_suite).parameters
    except (TypeError, ValueError):
        params = {}
    kw.update(_build_bench_opt_kw(params, lane_id, staging_dir, with_coverage))
    return engine.run_benchmark_suite(target, **kw)


def _run_suite_with_strict_fallback(
    engine: Any,
    root: Path,
    benchmark_suite: Optional[str],
    strict_verify: bool,
    has_tests: bool,
    violations: List[str],
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    with_coverage: bool = False,
) -> Dict[str, Any]:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    prod_tests = root / "tests"
    default_dir = prod_tests if prod_tests.is_dir() else (stg_root / "tests")
    bench_res = _call_bench_suite(
        engine,
        benchmark_suite or str(default_dir),
        root,
        lane_id,
        staging_dir,
        with_coverage=with_coverage,
    )
    if (
        strict_verify
        and benchmark_suite
        and not bench_res.get("executed_pytest", False)
        and has_tests
    ):
        violations.append(bench_res.get("details", "Benchmark suite priva di pytest reale."))
        bench_res = _call_bench_suite(
            engine, str(default_dir), root, lane_id, staging_dir, with_coverage=with_coverage
        )
        bench_res["strict_fallback_pytest"] = True
    return bench_res


def evaluate_benchmark_suite_gate(
    engine: Any,
    root: Path,
    test_report: Optional[Dict[str, Any]],
    benchmark_suite: Optional[str],
    should_run_pytest: bool,
    strict_verify: bool,
    measured_components: List[str],
    unmeasured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
    allow_injected_in_strict: bool = True,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    with_coverage: bool = False,
) -> Tuple[int, int, int]:
    """Valuta test_report o suite pytest (CLI strict blocca test_report iniettato)."""
    if isinstance(test_report, dict):
        return _eval_injected_or_block_strict(
            test_report,
            strict_verify,
            allow_injected_in_strict,
            measured_components,
            unmeasured_components,
            checks,
            violations,
        )
    has_tests = _has_auto_test_files(root, lane_id=lane_id, staging_dir=staging_dir)
    if not (benchmark_suite or should_run_pytest or (strict_verify and has_tests)):
        unmeasured_components.append("benchmark_suite")
        if strict_verify:
            violations.append(
                f"Nessuna suite di test misurata in modalita --strict-verify per '{root}'."
            )
        return 0, 0, 0
    bench_res = _run_suite_with_strict_fallback(
        engine,
        root,
        benchmark_suite,
        strict_verify,
        has_tests,
        violations,
        lane_id=lane_id,
        staging_dir=staging_dir,
        with_coverage=with_coverage,
    )
    checks["benchmark_suite"] = bench_res
    target_bucket = (
        measured_components
        if (bench_res.get("executed_pytest", False) or bench_res.get("executed", False))
        else unmeasured_components
    )
    target_bucket.append("benchmark_suite")
    if not bench_res["passed"]:
        violations.append(bench_res["details"])
    return (
        int(bench_res.get("tests_failed", 0)),
        int(bench_res.get("tests_passed", 0)),
        int(bench_res.get("tests_total", 0)),
    )
