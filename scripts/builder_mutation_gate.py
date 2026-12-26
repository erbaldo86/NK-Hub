#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Differential AST mutation testing gate CLI and lazy API facade for NK Hub.
"""
Gate di Mutation Testing Differenziale AST per NK Hub Generation 1.0.0-Generation.
Modulo: scripts/builder_mutation_gate.py.
@domain_id: DOM-03
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

__nk_domain__: str = "DOM-03"
__nk_role__: str = "facade"
__nk_facade__: str = "builder_mutation_gate"

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROD_SCRIPTS = (
    _SCRIPT_DIR.parents[3] / "scripts"
    if len(_SCRIPT_DIR.parents) >= 4
    and _SCRIPT_DIR.parents[1].name == "lanes"
    and _SCRIPT_DIR.parents[2].name == ".staging"
    else (
        _SCRIPT_DIR.parent.parent / "scripts"
        if _SCRIPT_DIR.parent.name == ".staging"
        else _SCRIPT_DIR
    )
)
if str(_PROD_SCRIPTS) not in sys.path and _PROD_SCRIPTS.is_dir():
    sys.path.insert(0, str(_PROD_SCRIPTS))

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="builder_mutation_gate")
from _internal.nk_common.io import atomic_write_json  # noqa: E402
from _internal.nk_common.paths import reconfigure_streams  # noqa: E402


def _pop_staged_bmg_submodules() -> None:
    stg_pkg = _SCRIPT_DIR / "_internal" / "builder_mutation_gate"
    if _SCRIPT_DIR == _PROD_SCRIPTS or not stg_pkg.is_dir():
        return
    for _mk in [k for k in list(sys.modules) if k.startswith("_internal.builder_mutation_gate.")]:
        if (stg_pkg / f"{_mk.rsplit('.', 1)[-1]}.py").is_file():
            sys.modules.pop(_mk, None)


_pop_staged_bmg_submodules()

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "MutantOutcome": ("_internal.builder_mutation_gate.value_matrix", "MutantOutcome"),
    "MutantSpec": ("_internal.builder_mutation_gate.audit_mode", "MutantSpec"),
    "MutationGateReport": ("_internal.builder_mutation_gate.value_matrix", "MutationGateReport"),
    "SharedBaseNVMeWorkerPool": (
        "_internal.builder_mutation_gate.audit_mode",
        "SharedBaseNVMeWorkerPool",
    ),
    "find_touched_functions": (
        "_internal.builder_mutation_gate.audit_mode",
        "find_touched_functions",
    ),
    "generate_audit_mutants": (
        "_internal.builder_mutation_gate.audit_mode",
        "generate_audit_mutants",
    ),
    "generate_differential_mutants": (
        "_internal.builder_mutation_gate.audit_mode",
        "generate_differential_mutants",
    ),
    "run_full_module_audit": (
        "_internal.builder_mutation_gate.audit_mode",
        "run_full_module_audit",
    ),
    "run_multi_module_audit": (
        "_internal.builder_mutation_gate.audit_mode",
        "run_multi_module_audit",
    ),
    "run_mutation_gate": ("_internal.builder_mutation_gate.value_matrix", "run_mutation_gate"),
    "select_hotspot_functions": ("_internal.builder_mutation_gate", "select_hotspot_functions"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORT_MAP.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val = getattr(importlib.import_module(target[0]), target[1])
    globals()[name] = val
    return val


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="NK Hub Generation Differential AST Mutation Gate CLI"
    )
    parser.add_argument(
        "--audit-full-module",
        action="store_true",
        help="Esegue audit mutazione su hotspot dell'intero modulo",
    )
    parser.add_argument(
        "--audit-workers",
        type=int,
        default=4,
        help="Numero slot worker NVMe per audit full-module (1..4)",
    )
    parser.add_argument(
        "--diff-aware",
        action="store_true",
        help="Rileva automaticamente target .py in staging e test Grid corrispondenti",
    )
    parser.add_argument(
        "--json", action="store_true", help="Stampa il rapporto MutationGateReport in formato JSON"
    )
    parser.add_argument(
        "--lane-id", type=str, default=None, help="ID lane isolata in .staging/lanes/<id>/"
    )
    parser.add_argument(
        "--max-audit-mutants",
        type=int,
        default=16,
        help="Numero massimo mutanti AST in modalita audit (default: 16)",
    )
    parser.add_argument(
        "--max-mutants",
        type=int,
        default=8,
        help="Numero massimo K di mutanti AST differenziali (default: 8)",
    )
    parser.add_argument(
        "--min-kill-rate",
        type=float,
        default=0.80,
        help="Soglia minima di kill rate [0.0..1.0] (default: 0.80)",
    )
    parser.add_argument(
        "--out-map",
        type=str,
        default=None,
        help="Percorso JSON opzionale su cui salvare atomicamente il rapporto",
    )
    parser.add_argument(
        "--overlay-staging",
        action="store_true",
        help="Applica l'overlay di staging durante il gate",
    )
    parser.add_argument(
        "--per-mutant-timeout",
        type=float,
        default=None,
        help="Timeout massimo per singolo mutante (s)",
    )
    parser.add_argument(
        "--stage-dir",
        type=str,
        default=None,
        help="Cartella staging opzionale (default: <workspace-root>/.staging)",
    )
    parser.add_argument(
        "--target-file",
        type=str,
        default=None,
        help="Percorso relativo del file sorgente Python da mutare",
    )
    parser.add_argument(
        "--test-targets",
        nargs="+",
        default=None,
        help="Uno o piu file test pytest da eseguire sui mutanti",
    )
    parser.add_argument(
        "--total-budget", type=float, default=None, help="Budget massimo per singolo target (s)"
    )
    parser.add_argument(
        "--workspace-root",
        "--root",
        dest="workspace_root",
        type=str,
        default="NK_Hub",
        help="Root del repository target (default: NK_Hub)",
    )
    parser.add_argument(
        "--grid-gardener",
        action="store_true",
        help="Attiva il Governatore 3-Zone Grid-7 e Kill-Matrix",
    )
    parser.add_argument(
        "--audit-all-grids",
        action="store_true",
        help="Valuta tutte le griglie G0..G6 (--grid-gardener)",
    )
    parser.add_argument(
        "--grid",
        type=str,
        default=None,
        choices=("G0", "G1", "G2", "G3", "G4", "G5", "G6"),
        help="Griglia singola da analizzare (--grid-gardener)",
    )
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="Produce proposte di razionalizzazione (--grid-gardener)",
    )
    parser.add_argument(
        "--kill-matrix",
        action="store_true",
        help="Costruisce Kill-Matrix lazy per --grid senza -x (--grid-gardener)",
    )
    return parser


def _expand_test_targets(raw_targets: Sequence[str]) -> List[str]:
    expanded: List[str] = []
    for item in raw_targets:
        for piece in str(item).split(","):
            clean = piece.strip()
            if clean:
                expanded.append(clean)
    return expanded


def _apply_gate_timeout_kwargs(common_kw: Dict[str, Any], args: argparse.Namespace) -> None:
    if (pmt := getattr(args, "per_mutant_timeout", None)) is not None:
        common_kw["per_mutant_timeout"] = float(pmt)
    if (tbd := getattr(args, "total_budget", None)) is not None:
        common_kw["total_budget_sec"] = float(tbd)


def _apply_pool_kwargs(common_kw: Dict[str, Any], shared_pool: Any, baseline_cache: Any) -> None:
    if shared_pool is not None:
        common_kw.update({"shared_pool": shared_pool, "baseline_cache": baseline_cache})


def _resolve_gate_overlay_ctx(
    args: argparse.Namespace, ws_root: Path
) -> Tuple[Optional[Path], bool]:
    lane_id = getattr(args, "lane_id", None)
    raw_stg = getattr(args, "stage_dir", None)
    overlay = bool(
        getattr(args, "overlay_staging", False)
        or getattr(args, "diff_aware", False)
        or raw_stg
        or lane_id
    )
    stg_dir = _resolve_effective_stage_dir(ws_root, lane_id, raw_stg)[0] if overlay else None
    return stg_dir, overlay


def _diff_pool_cm(
    runner_mod: Any,
    ws_root: Path,
    stg_dir: Path,
    norm_lane: Optional[str],
    target_count: int,
    audit_full: bool,
) -> Any:
    if (
        runner_mod is None
        or target_count <= 1
        or audit_full
        or not hasattr(runner_mod, "open_diff_pool")
    ):
        return contextlib.nullcontext(None)
    return runner_mod.open_diff_pool(ws_root, stg_dir, lane_id=norm_lane)


def _run_gate_for_target(
    runner_mod: Any,
    args: argparse.Namespace,
    target_file: str,
    targets: List[str],
    *,
    shared_pool: Any = None,
    baseline_cache: Any = None,
) -> Any:
    ws_root = Path(args.workspace_root)
    stg_dir, overlay_staging = _resolve_gate_overlay_ctx(args, ws_root)
    common_kw: Dict[str, Any] = {
        "workspace_root": ws_root,
        "target_rel_path": target_file,
        "test_targets": targets,
        "stage_dir": stg_dir,
        "min_kill_rate": args.min_kill_rate,
        "lane_id": getattr(args, "lane_id", None),
        "overlay_staging": overlay_staging,
    }
    _apply_gate_timeout_kwargs(common_kw, args)
    if getattr(args, "audit_full_module", False):
        return runner_mod.run_mutation_gate(
            **common_kw,
            audit_full_module=True,
            max_audit_mutants=args.max_audit_mutants,
            audit_workers=args.audit_workers,
        )
    if getattr(args, "diff_aware", False):
        common_kw["auto_scale_timeout"] = True
    _apply_pool_kwargs(common_kw, shared_pool, baseline_cache)
    return runner_mod.run_mutation_gate(**common_kw, max_mutants=args.max_mutants)


def _run_gate_from_args(runner_mod: Any, args: argparse.Namespace, targets: List[str]) -> Any:
    return _run_gate_for_target(runner_mod, args, args.target_file, targets)


def _resolve_effective_stage_dir(
    ws_root: Path, lane_id: Optional[str], stage_dir: Optional[str]
) -> Tuple[Path, Optional[str]]:
    if lane_id is not None or stage_dir is not None:
        resolve_staging_dir = importlib.import_module(
            "_internal.nk_common.paths"
        ).resolve_staging_dir
        return resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir)
    return (ws_root / ".staging").resolve(), None


def _discover_staged_python_targets(stg_dir: Path, norm_lane: Optional[str]) -> List[str]:
    if not stg_dir.is_dir():
        return []
    excl_lanes = norm_lane is None and stg_dir.name == ".staging"
    targets: List[str] = []
    for path in sorted(stg_dir.rglob("*.py")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(stg_dir).as_posix()
        if (excl_lanes and rel.startswith("lanes/")) or rel.startswith("tests/"):
            continue
        targets.append(rel)
    return targets


def _discover_fallback_tests(ws_root: Path, stg_dir: Path) -> List[str]:
    found: List[str] = []
    seen: set[str] = set()
    for base in (stg_dir, ws_root):
        tests_dir = base / "tests"
        if not tests_dir.is_dir():
            continue
        for path in sorted(tests_dir.rglob("*.py")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if not (path.name.startswith("test_") or path.name.endswith("_test.py")):
                continue
            rel = path.relative_to(base).as_posix()
            if rel.startswith(("tests/stress/", "tests/holdout/")) or rel in seen:
                continue
            seen.add(rel)
            found.append(rel)
    return found


def _discover_diff_aware_tests(
    ws_root: Path, stg_dir: Path, target_rel: str, norm_lane: Optional[str]
) -> List[str]:
    merge_fn = importlib.import_module(
        "_internal.builder_mutation_gate"
    ).merge_diff_aware_candidates
    try:
        plan = importlib.import_module("_internal.nk_common.grid_tia").select_grid_targets(
            ws_root, [target_rel], tier="T1", lane_id=norm_lane
        )
        matched = [
            t for t in plan.target_test_files if (stg_dir / t).is_file() or (ws_root / t).is_file()
        ]
    except (FileNotFoundError, ImportError, OSError, ValueError):
        matched = []
    return merge_fn(
        ws_root, stg_dir, target_rel, matched, _discover_fallback_tests(ws_root, stg_dir)
    )


def _sign_diff_report(report: Any, ws_root: Path, stg_dir: Path, lane_id: Optional[str]) -> Any:
    sign_fn = importlib.import_module(
        "_internal.builder_mutation_gate.audit_mode"
    )._sign_report_model
    return sign_fn(report, ws_root, stg_dir, lane_id)


def _build_diff_status_report(
    ws_root: Path,
    stg_dir: Path,
    lane_id: Optional[str],
    *,
    status: str,
    passed: bool,
    target_file: str,
    min_kill_rate: float,
    t0: float,
    message: str,
) -> Any:
    report_cls = importlib.import_module("_internal.builder_mutation_gate").MutationGateReport
    rep = report_cls(
        status=status,
        passed=passed,
        baseline_passed=passed,
        target_file=target_file,
        touched_functions=[],
        mutants_total=0,
        mutants_killed=0,
        mutants_survived=0,
        mutants_timed_out=0,
        mutants_crashed=0,
        kill_rate=0.0,
        min_kill_rate=min_kill_rate,
        budget_exhausted=False,
        elapsed_sec=round(time.perf_counter() - t0, 4),
        outcomes=[],
        message=message,
    )
    return _sign_diff_report(rep, ws_root, stg_dir, lane_id)


def _is_const_only_unmeasured(report: Any) -> bool:
    """
    True per report UNMEASURED su diff di sole costanti/import (0 funzioni toccate, baseline PASS).
    """
    return (
        report.status == "UNMEASURED"
        and bool(report.baseline_passed)
        and report.mutants_total == 0
        and not report.touched_functions
    )


def _evaluate_diff_aggregate_pass(
    all_passed: bool,
    any_unm: bool,
    any_blocking_unm: bool,
    total: int,
    kill_rate: float,
    min_kill_rate: float,
) -> Tuple[bool, str]:
    """Valuta verdetto aggregato multi-file mantenendo fail-closed se total==0 o UNMEASURED su
    funzioni.
    """
    if total > 0:
        passed = all_passed and (not any_blocking_unm) and (kill_rate >= min_kill_rate)
    else:
        passed = all_passed and (not any_unm)
    return passed, ("PASS" if passed else "FAIL")


def _collect_aggregated_metrics(reports: List[Any], min_kill_rate: float) -> Dict[str, Any]:
    total = killed = survived = timed_out = crashed = 0
    touched: List[str] = []
    outcomes: List[Any] = []
    targets: List[str] = []
    all_passed = all_base = True
    any_unmeasured = any_blocking_unm = any_budget = False
    for r in reports:
        total += r.mutants_total
        killed += r.mutants_killed
        survived += r.mutants_survived
        timed_out += r.mutants_timed_out
        crashed += r.mutants_crashed
        targets.append(r.target_file)
        touched.extend(r.touched_functions)
        outcomes.extend(r.outcomes)
        const_unm = _is_const_only_unmeasured(r)
        all_passed = all_passed and (r.passed or const_unm)
        all_base = all_base and r.baseline_passed
        any_unmeasured = any_unmeasured or (r.status == "UNMEASURED")
        any_blocking_unm = any_blocking_unm or (r.status == "UNMEASURED" and not const_unm)
        any_budget = any_budget or r.budget_exhausted
    kill_rate = round(killed / total, 4) if total > 0 else 0.0
    passed, status = _evaluate_diff_aggregate_pass(
        all_passed,
        any_unmeasured,
        any_blocking_unm,
        total,
        kill_rate,
        min_kill_rate,
    )
    return {
        "status": status,
        "passed": passed,
        "baseline_passed": all_base,
        "target_file": ",".join(targets),
        "touched_functions": touched,
        "mutants_total": total,
        "mutants_killed": killed,
        "mutants_survived": survived,
        "mutants_timed_out": timed_out,
        "mutants_crashed": crashed,
        "kill_rate": kill_rate,
        "budget_exhausted": any_budget,
        "outcomes": outcomes,
        "message": (
            f"Diff-aware mutation gate {status}: {len(reports)} targets, "
            f"kill_rate={kill_rate:.2f} ({killed}/{total})."
        ),
    }


def _aggregate_diff_reports(
    reports: List[Any],
    ws_root: Path,
    stg_dir: Path,
    lane_id: Optional[str],
    min_kill_rate: float,
    t0: float,
) -> Any:
    if len(reports) == 1:
        return reports[0]
    report_cls = importlib.import_module("_internal.builder_mutation_gate").MutationGateReport
    metrics = _collect_aggregated_metrics(reports, min_kill_rate)
    rep = report_cls(
        **metrics, min_kill_rate=min_kill_rate, elapsed_sec=round(time.perf_counter() - t0, 4)
    )
    return _sign_diff_report(rep, ws_root, stg_dir, lane_id)


def _collect_diff_target_reports(
    runner_mod: Any,
    args: argparse.Namespace,
    ws_root: Path,
    stg_dir: Path,
    norm_lane: Optional[str],
    targets: List[str],
    explicit_tests: Optional[List[str]],
    pool: Any,
    t0: float,
) -> Tuple[List[Any], Optional[Any]]:
    reports: List[Any] = []
    b_cache: Dict[Tuple[str, ...], Tuple[bool, float]] = {}
    for rel_t in targets:
        tests_for_t = (
            explicit_tests
            if explicit_tests is not None
            else _discover_diff_aware_tests(ws_root, stg_dir, rel_t, norm_lane)
        )
        if not tests_for_t:
            return [], _build_diff_status_report(
                ws_root,
                stg_dir,
                norm_lane,
                status="FAIL",
                passed=False,
                target_file=rel_t,
                min_kill_rate=args.min_kill_rate,
                t0=t0,
                message=f"No matching test targets found for diff-aware target: {rel_t}",
            )
        p_kw: Dict[str, Any] = (
            {"shared_pool": pool, "baseline_cache": b_cache} if pool is not None else {}
        )
        reports.append(_run_gate_for_target(runner_mod, args, rel_t, tests_for_t, **p_kw))
    return reports, None


def _run_diff_aware_gate(runner_mod: Any, args: argparse.Namespace) -> Any:
    t0, ws_root = time.perf_counter(), Path(args.workspace_root).resolve()
    stg_dir, norm_lane = _resolve_effective_stage_dir(
        ws_root, getattr(args, "lane_id", None), getattr(args, "stage_dir", None)
    )
    targets = (
        [args.target_file]
        if args.target_file
        else _discover_staged_python_targets(stg_dir, norm_lane)
    )
    if not targets:
        return _build_diff_status_report(
            ws_root,
            stg_dir,
            norm_lane,
            status="PASS",
            passed=True,
            target_file="",
            min_kill_rate=args.min_kill_rate,
            t0=t0,
            message=(
                "No staged Python targets for diff-aware mutation gate (not applicable; "
                "kill_rate=0.0)."
            ),
        )
    explicit_tests = _expand_test_targets(args.test_targets) if args.test_targets else None
    with _diff_pool_cm(
        runner_mod,
        ws_root,
        stg_dir,
        norm_lane,
        len(targets),
        getattr(args, "audit_full_module", False),
    ) as pool:
        reports, err_rep = _collect_diff_target_reports(
            runner_mod, args, ws_root, stg_dir, norm_lane, targets, explicit_tests, pool, t0
        )
    return (
        err_rep
        if err_rep is not None
        else _aggregate_diff_reports(reports, ws_root, stg_dir, norm_lane, args.min_kill_rate, t0)
    )


def _write_out_map(out_map: Optional[str], report: Any) -> None:
    if not out_map or not str(out_map).strip():
        return
    payload = json.loads(report.model_dump_json())
    ok, err = atomic_write_json(
        Path(out_map), payload, indent=2, ensure_ascii=False, ensure_parent=True
    )
    if not ok:
        raise OSError(err or f"Atomic JSON write failed for {out_map}")


def _dispatch_cli_gate(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Any:
    if not (args.target_file and args.test_targets) and not getattr(args, "diff_aware", False):
        parser.error(
            "--target-file and --test-targets are required unless --diff-aware is specified."
        )
    runner_mod = importlib.import_module("_internal.builder_mutation_gate.value_matrix")
    if args.target_file and args.test_targets:
        return _run_gate_from_args(runner_mod, args, _expand_test_targets(args.test_targets))
    return _run_diff_aware_gate(runner_mod, args)


def main(argv: Optional[Sequence[str]] = None) -> int:
    reconfigure_streams()
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    if getattr(args, "grid_gardener", False):
        from _internal.nk_common import resolve_facade_workspace_root

        runner_mod = importlib.import_module("_internal.builder_mutation_gate.value_matrix")
        return int(
            runner_mod.run_grid_gardener_cli(args, Path(resolve_facade_workspace_root(__file__)))
        )
    report = _dispatch_cli_gate(parser, args)
    _write_out_map(getattr(args, "out_map", None), report)
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        tag = "[PASS]" if report.passed else "[FAIL]"
        print(f"{tag} {report.message} (elapsed={report.elapsed_sec}s)")
    return 0 if report.passed else 1


__all__ = [
    "MutantOutcome",
    "MutantSpec",
    "MutationGateReport",
    "SharedBaseNVMeWorkerPool",
    "find_touched_functions",
    "generate_audit_mutants",
    "generate_differential_mutants",
    "main",
    "run_full_module_audit",
    "run_multi_module_audit",
    "run_mutation_gate",
    "select_hotspot_functions",
]


if __name__ == "__main__":
    raise SystemExit(main())
