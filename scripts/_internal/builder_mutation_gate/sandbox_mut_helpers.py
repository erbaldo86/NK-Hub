# [ROLE]: Diff-aware test reference filters and parallel NVMe sandbox mutation helpers.
"""Filtri diff-aware test TIA e helper di esecuzione parallela mutanti su ShadowSandbox NVMe."""

from __future__ import annotations

import contextlib
import shutil
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.dast_sandbox_runner.sandbox_fs import ShadowSandbox
from _internal.nk_common.command_ledger import WorkerBudgetSlot

from _internal.builder_mutation_gate import _read_optional_text, _run_pytest_fail_fast

from .ast_contracts import _GENERIC_STEMS, MutantOutcome
from .audit_mode import SharedBaseNVMeWorkerPool
from .mutant_ast_gen import MutantSpec


def _has_stem_ref(ws_root: Path, stg_dir: Path, rel_test: str, stem: str) -> bool:
    if not stem or stem in _GENERIC_STEMS or len(stem) < 4:
        return False
    cand = (stg_dir / rel_test) if (stg_dir / rel_test).is_file() else (ws_root / rel_test)
    return stem in (_read_optional_text(cand) or "")


def _owning_grid_test_set(ws_root: Path, stg_dir: Path, target_rel: str) -> Set[str]:
    from _internal.nk_common.grid_tia import load_grid_manifest, map_script_to_grid

    lane_id = stg_dir.name if stg_dir.parent.name == "lanes" else None
    try:
        manifest = load_grid_manifest(ws_root, lane_id=lane_id)
    except (FileNotFoundError, OSError, ValueError):
        return set()
    if (gid := map_script_to_grid(target_rel, manifest)) is None:
        return set()
    spec = manifest.grids[gid]
    return {
        str(t).replace("\\", "/").lstrip("./") for t in (*spec.fast_files, *spec.integration_files)
    }


def _has_pkg_submod_ref(ws_root: Path, stg_dir: Path, rel_test: str, target_rel: str) -> bool:
    if _has_stem_ref(ws_root, stg_dir, rel_test, Path(target_rel).stem):
        return True
    parent = Path(target_rel).parent.name
    if len(parent) < 4 or parent in ("scripts", "_internal", "tests", ".", "nk_common"):
        return False
    cand = (stg_dir / rel_test) if (stg_dir / rel_test).is_file() else (ws_root / rel_test)
    return parent in (_read_optional_text(cand) or "")


def _split_own_by_stem(
    ws_root: Path, stg_dir: Path, own_head: List[str], stem: str
) -> Tuple[List[str], List[str]]:
    own_stem = [t for t in own_head if _has_stem_ref(ws_root, stg_dir, t, stem)]
    return own_stem, [t for t in own_head if t not in own_stem]


def _to_mutant_outcome(mut: MutantSpec, rc: int, dur: float) -> MutantOutcome:
    is_timeout = rc in (-1, 124)
    return MutantOutcome(
        mutant_id=mut.mutant_id,
        operator=mut.operator,
        function_name=mut.function_name,
        line_number=mut.line_number,
        killed=(rc == 1),
        exit_code=rc,
        timed_out=is_timeout,
        crashed=(rc not in (0, 1)) and not is_timeout,
        duration_sec=dur,
    )


def _run_cloned_mutant_nvme(
    base_sb_dir: Path,
    rel_target: str,
    mut: MutantSpec,
    test_targets: Sequence[str],
    per_mutant_timeout: float,
    cancel_ev: Optional[threading.Event] = None,
) -> MutantOutcome:
    if cancel_ev is not None and cancel_ev.is_set():
        return _to_mutant_outcome(mut, -1, 0.0)
    with tempfile.TemporaryDirectory(prefix="nk_mut_wbt_") as wbt_tmp:
        with ShadowSandbox() as clone_sb:
            shutil.copytree(
                base_sb_dir, clone_sb.sandbox_dir, dirs_exist_ok=True, copy_function=shutil.copyfile
            )
            clone_sb.write_file(rel_target, mut.mutated_source)
            rc, dur = _run_pytest_fail_fast(
                clone_sb.sandbox_dir, test_targets, Path(wbt_tmp), per_mutant_timeout
            )
    return _to_mutant_outcome(mut, rc, dur)


def _collect_parallel_futures(
    futs: Sequence[Future[MutantOutcome]], total_budget_sec: float, t0: float
) -> Tuple[List[MutantOutcome], bool]:
    outcomes, budget_exhausted = [], False
    for fut in futs:
        if (rem := total_budget_sec - (time.perf_counter() - t0)) <= 0 and not fut.done():
            budget_exhausted = True
            break
        try:
            outcomes.append(fut.result(timeout=max(0.01, rem)))
        except FuturesTimeoutError:
            budget_exhausted = True
            break
    return outcomes, budget_exhausted


def _run_cloned_mutant_with_cancel(
    base_sb_dir: Path,
    rel_target: str,
    mut: MutantSpec,
    test_targets: Sequence[str],
    per_mutant_timeout: float,
    cancel_ev: threading.Event,
) -> MutantOutcome:
    return (
        _to_mutant_outcome(mut, -1, 0.0)
        if cancel_ev.is_set()
        else _run_cloned_mutant_nvme(base_sb_dir, rel_target, mut, test_targets, per_mutant_timeout)
    )


def _evaluate_mutants_parallel(
    sb: ShadowSandbox,
    rel_target: str,
    mutants: List[MutantSpec],
    test_targets: Sequence[str],
    t0: float,
    per_mutant_timeout: float,
    total_budget_sec: float,
) -> Tuple[List[MutantOutcome], bool]:
    futs: List[Future[MutantOutcome]] = []
    outcomes, budget_exhausted, cancel_ev = [], False, threading.Event()
    slot = WorkerBudgetSlot(requested=min(4, len(mutants))).__enter__()
    ex = ThreadPoolExecutor(max_workers=max(1, slot.workers))
    try:
        for mut in mutants:
            if (time.perf_counter() - t0) >= total_budget_sec:
                budget_exhausted = True
                break
            futs.append(
                ex.submit(
                    _run_cloned_mutant_with_cancel,
                    sb.sandbox_dir,
                    rel_target,
                    mut,
                    test_targets,
                    per_mutant_timeout,
                    cancel_ev,
                )
            )
        outcomes, fut_budget = _collect_parallel_futures(futs, total_budget_sec, t0)
        budget_exhausted = budget_exhausted or fut_budget
    finally:
        cancel_ev.set()
        for fut in futs:
            fut.cancel()
        ex.shutdown(wait=True, cancel_futures=True)
        slot.__exit__(None, None, None)
    return outcomes, budget_exhausted


def _compute_mut_timeouts(
    test_targets: Sequence[str],
    per_mutant_timeout: float,
    total_budget_sec: float,
    auto_scale_timeout: bool,
    *,
    base_dur: Optional[float] = None,
) -> Tuple[float, float]:
    if not auto_scale_timeout:
        return per_mutant_timeout, total_budget_sec
    if base_dur is None:
        return min(
            120.0, max(per_mutant_timeout, 25.0 * max(1, len(test_targets)))
        ), total_budget_sec
    eff_mut_to = min(120.0, max(per_mutant_timeout, base_dur * 1.6 + 5.0))
    return eff_mut_to, min(240.0, max(total_budget_sec, eff_mut_to * 3.0))


@contextlib.contextmanager
def open_diff_pool(
    ws_root: Path,
    stg_dir: Path,
    *,
    workers: int = 4,
    lane_id: Optional[str] = None,
    worker_pool_cls: Any = None,
) -> Any:
    """Apre un SharedBaseNVMeWorkerPool condiviso per valutare piu target staged."""
    pool_cls = worker_pool_cls or SharedBaseNVMeWorkerPool
    with pool_cls(ws_root, stage_dir=stg_dir, workers=workers, lane_id=lane_id) as pool:
        yield pool


def _resolve_pool_baseline(
    pool: Any,
    test_targets: Sequence[str],
    base_to: float,
    baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]],
    *,
    run_fn: Any = None,
) -> Tuple[bool, float]:
    cache_key = tuple(test_targets)
    if baseline_cache is not None and cache_key in baseline_cache:
        return baseline_cache[cache_key]
    base_rc, base_dur = pool.run_baseline(test_targets, run_fn or _run_pytest_fail_fast, base_to)
    res = (base_rc == 0, base_dur)
    if baseline_cache is not None:
        baseline_cache[cache_key] = res
    return res


__all__ = [
    "_collect_parallel_futures",
    "_compute_mut_timeouts",
    "_evaluate_mutants_parallel",
    "_has_pkg_submod_ref",
    "_has_stem_ref",
    "_owning_grid_test_set",
    "_resolve_pool_baseline",
    "_run_cloned_mutant_nvme",
    "_run_cloned_mutant_with_cancel",
    "_split_own_by_stem",
    "_to_mutant_outcome",
    "open_diff_pool",
]
