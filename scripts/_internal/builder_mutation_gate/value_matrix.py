# -*- coding: utf-8 -*-
# [ROLE]: Grid kill-matrix builder, marginal test value U(t|G), and diff-aware mutation gate.
"""
Kill-Matrix per griglia, valore marginale U(t|G), selezione diff-aware e runner ShadowSandbox NVMe.
"""

from __future__ import annotations

import hashlib
import tempfile
import time
from concurrent.futures import Future, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from _internal.builder_mutation_gate import (  # noqa: F401
    _GENERIC_STEMS,
    MutantOutcome,
    MutationGateReport,
    _build_baseline_abort_report,
    _build_final_gate_report,
    _build_vacuous_pass_report,
    _check_ads_and_drive,
    _is_explicit_staged_target,
    _normalize_target_rel_path,
    _prepare_target_source,
    _read_optional_text,
    _run_pytest_fail_fast,
    _run_sandbox_pytest_cmd,
    _strip_workspace_prefixes,
    get_repo_snapshot_cache,
    safe_subprocess_run,
)
from _internal.builder_mutation_gate.audit_mode import (
    MutantSpec,
    SharedBaseNVMeWorkerPool,
    _purge_target_pyc,
    _restore_slot_target,
    _sign_report_model,
    find_touched_functions,
    generate_audit_mutants,  # noqa: F401
    generate_differential_mutants,
    has_executable_python_diff,
    run_full_module_audit,
)
from _internal.dast_sandbox_runner.sandbox_fs import (
    ShadowSandbox,
    _resolve_confined_sandbox_path,
)
from _internal.dast_sandbox_runner.staging_overlay import prepare_staging_overlay
from _internal.nk_common.io import atomic_write_bytes
from _internal.nk_common.paths import resolve_staging_dir

from .kill_matrix_math import (
    _add_killer_entries,  # noqa: F401
    _collect_mutants_for_targets,
    _eval_base,
    _evaluate_grid_rows,
    _format_nodeid_from_tc,  # noqa: F401
    _greedy_dominated_nodeids,  # noqa: F401
    _has_grid_cap_violation,  # noqa: F401
    _index_kills_by_test,  # noqa: F401
    _is_test_dominated,  # noqa: F401
    _parse_junit_root,  # noqa: F401
    _record_mutant_outcome,
    _resolve_kill_matrix_status,
    _run_pytest_kill_matrix,
    _scope_mutant_id,
    _sign_kill_matrix_payload,
    compute_marginal_values_and_dominated,
    extract_all_nodeids_from_junit,  # noqa: F401
    extract_killing_nodeids_from_junit,  # noqa: F401
    select_test_portfolio_action,  # noqa: F401
)
from .sandbox_mut_helpers import (
    _collect_parallel_futures,  # noqa: F401
    _compute_mut_timeouts,
    _evaluate_mutants_parallel,
    _has_pkg_submod_ref,
    _has_stem_ref,
    _owning_grid_test_set,
    _resolve_pool_baseline,
    _run_cloned_mutant_nvme,  # noqa: F401
    _run_cloned_mutant_with_cancel,  # noqa: F401
    _split_own_by_stem,
    _to_mutant_outcome,
    open_diff_pool,  # noqa: F401
)


def order_diff_aware_tests(
    ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str]
) -> List[str]:
    """
    Ordina i test TIA dando priorita ai file della griglia proprietaria, stem diretto e *_fast.py.
    """
    stem, dedup = Path(target_rel).stem, list(dict.fromkeys(matched))
    owning = _owning_grid_test_set(ws_root, stg_dir, target_rel)

    def _rank(rel_t: str) -> int:
        norm_t = rel_t.replace("\\", "/").lstrip("./")
        is_fast, is_own = Path(norm_t).name.endswith("_fast.py"), norm_t in owning
        has_ref = _has_stem_ref(ws_root, stg_dir, rel_t, stem)
        if is_own:
            return (0 if has_ref else 1) if is_fast else (2 if has_ref else 3)
        return 4 if (is_fast and has_ref) else (5 if is_fast else 6)

    return sorted(dedup, key=_rank)


def _pick_direct_pool(
    ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str]
) -> List[str]:
    ordered = order_diff_aware_tests(ws_root, stg_dir, target_rel, matched)
    owning = _owning_grid_test_set(ws_root, stg_dir, target_rel)
    stem = Path(target_rel).stem
    own_head = [t for t in ordered if t.replace("\\", "/").lstrip("./") in owning]
    own_stem, own_rest = _split_own_by_stem(ws_root, stg_dir, own_head, stem)
    stem_pool = [t for t in ordered if _has_stem_ref(ws_root, stg_dir, t, stem)]
    base_pool = (
        stem_pool
        or [t for t in ordered if _has_pkg_submod_ref(ws_root, stg_dir, t, target_rel)]
        or ordered
    )
    pool = list(dict.fromkeys([*own_stem, *own_rest, *base_pool]))
    return (
        pool
        if len(pool) <= 8
        else ([t for t in pool if t in own_head or Path(t).name.endswith("_fast.py")] or pool)
    )


def select_diff_aware_tests(
    ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str], *, max_tests: int = 8
) -> List[str]:
    """Restringe i test TIA ai target piu mirati per evitare fan-out dell'intera suite."""
    dedup = list(dict.fromkeys(matched))
    if len(dedup) <= max_tests:
        return order_diff_aware_tests(ws_root, stg_dir, target_rel, dedup)
    return _pick_direct_pool(ws_root, stg_dir, target_rel, dedup)[: max(1, max_tests)]


def merge_diff_aware_candidates(
    ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str], fallback: List[str]
) -> List[str]:
    """Unisce i test TIA ai riferimenti diretti di fallback e applica select_diff_aware_tests."""
    if not matched:
        return select_diff_aware_tests(ws_root, stg_dir, target_rel, fallback)
    if any(_has_pkg_submod_ref(ws_root, stg_dir, t, target_rel) for t in matched):
        return select_diff_aware_tests(ws_root, stg_dir, target_rel, matched)
    extra = [
        t
        for t in fallback
        if t not in matched and _has_pkg_submod_ref(ws_root, stg_dir, t, target_rel)
    ]
    return select_diff_aware_tests(ws_root, stg_dir, target_rel, [*matched, *extra])


def _eval_mutant_in_pool(
    pool: SharedBaseNVMeWorkerPool,
    rel_target: str,
    mut: MutantSpec,
    test_targets: Sequence[str],
    timeout_sec: float,
) -> Tuple[str, Tuple[str, ...], int]:
    with pool._checkout_slot("km") as (slot, run_bt):
        target_path = _resolve_confined_sandbox_path(slot.workspace_dir, rel_target)
        orig_bytes = target_path.read_bytes()
        orig_sha = hashlib.sha256(orig_bytes).hexdigest()
        try:
            ok, err = atomic_write_bytes(
                target_path, mut.mutated_source.encode("utf-8"), fsync_data=False
            )
            if not ok:
                raise OSError(f"Atomic write failed for {mut.mutant_id}: {err}")
            _purge_target_pyc(target_path)
            rc, killer_ids, _ = _run_pytest_kill_matrix(
                slot.workspace_dir, test_targets, run_bt, timeout_sec
            )
        finally:
            _restore_slot_target(target_path, orig_bytes, orig_sha, rel_target)
        return _scope_mutant_id(rel_target, mut.mutant_id), killer_ids, rc


def _run_mutants_in_pool(
    pool: SharedBaseNVMeWorkerPool,
    mut_pairs: Sequence[Tuple[str, MutantSpec]],
    test_targets: Sequence[str],
    per_mutant_timeout: float,
    total_budget_sec: float,
    t0: float,
) -> Tuple[Dict[str, List[str]], bool]:
    kill_matrix: Dict[str, List[str]] = {}
    if pool._executor is None:
        for rel_t, mut in mut_pairs:
            if (time.perf_counter() - t0) >= total_budget_sec:
                return kill_matrix, True
            mid, killer_ids, rc = _eval_mutant_in_pool(
                pool, rel_t, mut, test_targets, per_mutant_timeout
            )
            _record_mutant_outcome(kill_matrix, _scope_mutant_id(rel_t, mid), killer_ids, rc)
        return kill_matrix, False
    fut_pairs: List[Tuple[str, Future[Tuple[str, Tuple[str, ...], int]]]] = []
    early_budget = False
    for rel_t, mut in mut_pairs:
        if (time.perf_counter() - t0) >= total_budget_sec:
            early_budget = True
            break
        fut_pairs.append(
            (
                rel_t,
                pool._executor.submit(
                    _eval_mutant_in_pool, pool, rel_t, mut, test_targets, per_mutant_timeout
                ),
            )
        )
    fut_budget = False
    for rel_t, fut in fut_pairs:
        if (rem := total_budget_sec - (time.perf_counter() - t0)) <= 0.0 and not fut.done():
            fut_budget = True
            break
        try:
            mid, killer_ids, rc = fut.result(timeout=max(0.01, rem))
        except FuturesTimeoutError:
            fut_budget = True
            break
        _record_mutant_outcome(kill_matrix, _scope_mutant_id(rel_t, mid), killer_ids, rc)
    if fut_budget:
        for _, fut in fut_pairs:
            fut.cancel()
    return kill_matrix, (early_budget or fut_budget)


def build_grid_kill_matrix(
    workspace_root: Path | str,
    grid_id: str,
    target_files: Sequence[str],
    test_targets: Sequence[str],
    *,
    stage_dir: Optional[Path | str] = None,
    lane_id: Optional[str] = None,
    max_mutants_per_file: int = 8,
    per_mutant_timeout: float = 15.0,
    total_budget_sec: float = 90.0,
    p0_pinned: Optional[Iterable[str]] = None,
    sole_contract_tests: Optional[Iterable[str]] = None,
    worker_pool_cls: Any = None,
) -> Dict[str, Any]:
    """Costruisce la Kill-Matrix K^(g)_{t,m} lazy su NVMe senza -x e individua i test dominati."""
    t0, ws_root = time.perf_counter(), Path(workspace_root).resolve()
    stg_dir, clean_lane = (
        resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir)
        if (lane_id is not None or stage_dir is not None)
        else ((ws_root / ".staging").resolve(), None)
    )
    mut_pairs = _collect_mutants_for_targets(ws_root, stg_dir, target_files, max_mutants_per_file)
    pool_cls = worker_pool_cls or SharedBaseNVMeWorkerPool
    with pool_cls(ws_root, stage_dir=stg_dir, workers=2, lane_id=clean_lane) as pool:
        base_rc, base_nodeids, _ = _eval_base(pool, test_targets, per_mutant_timeout)
        if base_rc != 0:
            return {
                "status": "FAIL",
                "grid_id": grid_id,
                "baseline_passed": False,
                "base_failures": list(base_nodeids),
                "elapsed_sec": round(time.perf_counter() - t0, 4),
            }
        kill_matrix, budget_exhausted = _run_mutants_in_pool(
            pool, mut_pairs, test_targets, per_mutant_timeout, total_budget_sec, time.perf_counter()
        )
    killed, killer_tests = (
        sum(1 for v in kill_matrix.values() if v),
        {t for v in kill_matrix.values() for t in v if not t.startswith("<exit:")},
    )
    dom_info = compute_marginal_values_and_dominated(
        kill_matrix,
        sorted(set(base_nodeids) | killer_tests),
        p0_pinned=p0_pinned,
        sole_contract_tests=sole_contract_tests,
    )
    total = len(kill_matrix)
    payload: Dict[str, Any] = {
        "status": _resolve_kill_matrix_status(budget_exhausted, len(mut_pairs), total),
        "grid_id": grid_id,
        "baseline_passed": True,
        "mutants_total": total,
        "mutants_killed": killed,
        "kill_rate": round(killed / total, 4) if total > 0 else 0.0,
        "budget_exhausted": budget_exhausted,
        "kill_matrix": kill_matrix,
        **dom_info,
        "elapsed_sec": round(time.perf_counter() - t0, 4),
    }
    return _sign_kill_matrix_payload(payload, stg_dir, ws_root, clean_lane)


def _evaluate_mutants_sequential(
    sb: ShadowSandbox,
    rel_target: str,
    post_code: str,
    mutants: List[MutantSpec],
    test_targets: Sequence[str],
    bt_dir: Path,
    t0: float,
    per_mutant_timeout: float,
    total_budget_sec: float,
) -> Tuple[List[MutantOutcome], bool]:
    outcomes, budget_exhausted = [], False
    for mut in mutants:
        if (time.perf_counter() - t0) >= total_budget_sec:
            budget_exhausted = True
            break
        sb.write_file(rel_target, mut.mutated_source)
        try:
            rc, dur = _run_pytest_fail_fast(
                sb.sandbox_dir, test_targets, bt_dir, per_mutant_timeout
            )
        finally:
            sb.write_file(rel_target, post_code)
        outcomes.append(_to_mutant_outcome(mut, rc, dur))
    return outcomes, budget_exhausted


def _evaluate_mutants_in_sandbox(
    sb: ShadowSandbox,
    rel_target: str,
    post_code: str,
    mutants: List[MutantSpec],
    test_targets: Sequence[str],
    bt_dir: Path,
    t0: float,
    per_mutant_timeout: float,
    total_budget_sec: float,
) -> Tuple[List[MutantOutcome], bool]:
    if (time.perf_counter() - t0) >= total_budget_sec:
        return [], bool(mutants)
    return (
        _evaluate_mutants_sequential(
            sb,
            rel_target,
            post_code,
            mutants,
            test_targets,
            bt_dir,
            t0,
            per_mutant_timeout,
            total_budget_sec,
        )
        if len(mutants) <= 1
        else _evaluate_mutants_parallel(
            sb, rel_target, mutants, test_targets, t0, per_mutant_timeout, total_budget_sec
        )
    )


def _run_sandbox_session(
    ws_root: Path,
    stg_dir: Path,
    rel_target: str,
    post_code: str,
    mutants: List[MutantSpec],
    test_targets: Sequence[str],
    per_mutant_timeout: float,
    total_budget_sec: float,
    *,
    auto_scale_timeout: bool = False,
    run_fn: Any = None,
    overlay_staging: bool = True,
) -> Tuple[bool, List[MutantOutcome], bool]:
    outcomes, budget_exhausted, baseline_ok = [], False, False
    runner = run_fn or _run_pytest_fail_fast
    eff_stg = stg_dir if overlay_staging else (ws_root / ".__no_stg_overlay__")
    with tempfile.TemporaryDirectory(prefix="nk_mut_bt_") as bt_tmp:
        bt_dir = Path(bt_tmp)
        with ShadowSandbox() as sb:
            prepare_staging_overlay(ws_root, eff_stg, sb, norm_prof="builder")
            base_to, _ = _compute_mut_timeouts(
                test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout
            )
            base_rc, base_dur = runner(sb.sandbox_dir, test_targets, bt_dir, base_to)
            baseline_ok = base_rc == 0
            eff_to, eff_bud = _compute_mut_timeouts(
                test_targets,
                per_mutant_timeout,
                total_budget_sec,
                auto_scale_timeout,
                base_dur=base_dur,
            )
            if baseline_ok and mutants:
                outcomes, budget_exhausted = _evaluate_mutants_in_sandbox(
                    sb,
                    rel_target,
                    post_code,
                    mutants,
                    test_targets,
                    bt_dir,
                    time.perf_counter(),
                    eff_to,
                    eff_bud,
                )
    return baseline_ok, outcomes, budget_exhausted


def _run_pool_session(
    pool: Any,
    rel_target: str,
    mutants: List[MutantSpec],
    test_targets: Sequence[str],
    per_mutant_timeout: float,
    total_budget_sec: float,
    *,
    auto_scale_timeout: bool = False,
    baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]] = None,
    run_fn: Any = None,
) -> Tuple[bool, List[MutantOutcome], bool]:
    base_to, _ = _compute_mut_timeouts(
        test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout
    )
    baseline_ok, base_dur = _resolve_pool_baseline(
        pool, test_targets, base_to, baseline_cache, run_fn=run_fn
    )
    eff_to, eff_bud = _compute_mut_timeouts(
        test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout, base_dur=base_dur
    )
    if not baseline_ok or not mutants:
        return baseline_ok, [], False
    outcomes, budget_exhausted, err_msg = pool.evaluate_mutants(
        rel_target,
        mutants,
        test_targets,
        run_fn or _run_pytest_fail_fast,
        eff_to,
        eff_bud,
        time.perf_counter(),
    )
    return (
        (False, outcomes, budget_exhausted)
        if err_msg is not None
        else (True, outcomes, budget_exhausted)
    )


def _dispatch_sandbox_session(
    ws_root: Path,
    stg_dir: Path,
    rel_target: str,
    post_code: str,
    mutants: List[MutantSpec],
    test_targets: Sequence[str],
    per_mutant_timeout: float,
    total_budget_sec: float,
    auto_scale_timeout: bool,
    shared_pool: Any,
    baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]],
    *,
    run_fn: Any = None,
    overlay_staging: bool = True,
) -> Tuple[bool, List[MutantOutcome], bool]:
    if shared_pool is not None:
        return _run_pool_session(
            shared_pool,
            rel_target,
            mutants,
            test_targets,
            per_mutant_timeout,
            total_budget_sec,
            auto_scale_timeout=auto_scale_timeout,
            baseline_cache=baseline_cache,
            run_fn=run_fn,
        )
    return _run_sandbox_session(
        ws_root,
        stg_dir,
        rel_target,
        post_code,
        mutants,
        test_targets,
        per_mutant_timeout,
        total_budget_sec,
        auto_scale_timeout=auto_scale_timeout,
        run_fn=run_fn,
        overlay_staging=overlay_staging,
    )


def run_mutation_gate(
    workspace_root: Path | str,
    target_rel_path: str,
    test_targets: Sequence[str],
    *,
    stage_dir: Optional[Path | str] = None,
    max_mutants: int = 8,
    min_kill_rate: float = 0.80,
    per_mutant_timeout: float = 20.0,
    total_budget_sec: float = 60.0,
    require_staged: bool = False,
    audit_full_module: bool = False,
    max_audit_mutants: int = 16,
    audit_workers: int = 4,
    lane_id: Optional[str] = None,
    auto_scale_timeout: bool = False,
    shared_pool: Any = None,
    baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]] = None,
    run_fn: Any = None,
    overlay_staging: bool = True,
) -> MutationGateReport:
    """Valuta in ShadowSandbox NVMe la sensibilita dei test in modalita fail-closed."""
    t0, ws_root = time.perf_counter(), Path(workspace_root).resolve()
    stg_dir, _norm_lane = (
        resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir)
        if (lane_id is not None or stage_dir is not None)
        else ((ws_root / ".staging").resolve(), None)
    )
    if audit_full_module:
        return run_full_module_audit(
            ws_root,
            target_rel_path,
            test_targets,
            stage_dir=stg_dir,
            max_audit_mutants=max_audit_mutants,
            audit_workers=audit_workers,
            min_kill_rate=min_kill_rate,
            per_mutant_timeout=per_mutant_timeout,
            total_budget_sec=total_budget_sec,
            run_pytest_fn=run_fn or _run_pytest_fail_fast,
            lane_id=lane_id,
            overlay_staging=overlay_staging,
        )
    rel_target, pre_code, post_code, err_rep = _prepare_target_source(
        ws_root,
        stg_dir,
        target_rel_path,
        min_kill_rate,
        t0,
        require_staged=require_staged,
        overlay_staging=overlay_staging,
    )
    if err_rep is not None or rel_target is None or post_code is None:
        return _sign_report_model(err_rep, ws_root, stg_dir, lane_id)  # type: ignore[arg-type]
    touched, mutants = (
        sorted(find_touched_functions(pre_code, post_code)),
        generate_differential_mutants(rel_target, pre_code, post_code, max_mutants=max_mutants),
    )
    baseline_ok, outcomes, budget_exhausted = _dispatch_sandbox_session(
        ws_root,
        stg_dir,
        rel_target,
        post_code,
        mutants,
        test_targets,
        per_mutant_timeout,
        total_budget_sec,
        auto_scale_timeout,
        shared_pool,
        baseline_cache,
        run_fn=run_fn,
        overlay_staging=overlay_staging,
    )
    elapsed = round(time.perf_counter() - t0, 4)
    if not baseline_ok:
        rep = _build_baseline_abort_report(
            rel_target, touched, len(mutants), min_kill_rate, elapsed
        )
    elif not mutants:
        rep = _build_vacuous_pass_report(
            stg_dir,
            rel_target,
            touched,
            min_kill_rate,
            elapsed,
            executable_diff=has_executable_python_diff(pre_code, post_code),
        )
    else:
        rep = _build_final_gate_report(
            rel_target, touched, mutants, outcomes, budget_exhausted, min_kill_rate, elapsed
        )
    return _sign_report_model(rep, ws_root, stg_dir, lane_id)


def _attach_kill_matrix(
    ws_root: Path, lane_id: Optional[str], grid_id: str, summary: Dict[str, Any]
) -> None:
    from _internal.nk_common.grid_tia import (
        _collect_overlay_scripts,
        load_grid_manifest,
        map_script_to_grid,
    )

    manifest = load_grid_manifest(ws_root, lane_id=lane_id)
    spec = manifest.grids[grid_id]
    all_scripts = sorted(_collect_overlay_scripts(ws_root, lane_id=lane_id).keys())
    grid_scripts = [s for s in all_scripts if map_script_to_grid(s, manifest) == grid_id]
    summary["kill_matrix_analysis"] = build_grid_kill_matrix(
        ws_root, grid_id, grid_scripts, [*spec.fast_files, *spec.integration_files], lane_id=lane_id
    )


def run_grid_gardener_cli(args: Any, default_ws_root: Path) -> int:
    """Esegue --grid-gardener (Governatore 3-Zone, rho_g <= 3.0 e Kill-Matrix lazy)."""
    import json

    raw_ws = getattr(args, "workspace_root", None)
    if raw_ws and raw_ws != "NK_Hub":
        ws_root = Path(raw_ws).resolve()
    elif raw_ws and Path(raw_ws).is_dir():
        ws_root = Path(raw_ws).resolve()
    else:
        ws_root = Path(default_ws_root).resolve()
    lane_id = getattr(args, "lane_id", None)
    grid_arg = getattr(args, "grid", None)
    grid_filter = grid_arg if (grid_arg and not getattr(args, "audit_all_grids", False)) else None
    report = _evaluate_grid_rows(ws_root, lane_id, grid_filter)
    if getattr(args, "analyze", False) and grid_arg and getattr(args, "kill_matrix", False):
        _attach_kill_matrix(ws_root, lane_id, grid_arg, report)
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        summary_msg = (
            f"[GRID-GARDENER] status={report['status']} total={report['total_tests']} "
            f"p0={report['p0_count']} grids={len(report['grids'])}"
        )
        print(summary_msg)
    return 0 if report["passed"] else 1


__all__ = [
    "build_grid_kill_matrix",
    "extract_all_nodeids_from_junit",
    "extract_killing_nodeids_from_junit",
    "generate_audit_mutants",
    "get_repo_snapshot_cache",
    "merge_diff_aware_candidates",
    "open_diff_pool",
    "order_diff_aware_tests",
    "run_grid_gardener_cli",
    "run_mutation_gate",
    "safe_subprocess_run",
    "select_diff_aware_tests",
    "select_test_portfolio_action",
]
