# -*- coding: utf-8 -*-
"""Kill-Matrix per griglia, valore marginale U(t|G), selezione diff-aware e runner ShadowSandbox NVMe."""

from __future__ import annotations

import contextlib, hashlib, shutil, sys, tempfile, threading, time
import xml.etree.ElementTree as ET
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from _internal.builder_mutation_gate import (  # noqa: F401
    _GENERIC_STEMS, MutantOutcome, MutationGateReport, _build_baseline_abort_report, _build_final_gate_report,
    _build_vacuous_pass_report, _check_ads_and_drive, _is_explicit_staged_target, _normalize_target_rel_path,
    _prepare_target_source, _read_optional_text, _run_pytest_fail_fast, _run_sandbox_pytest_cmd, _strip_workspace_prefixes,
    get_repo_snapshot_cache, safe_subprocess_run,
)
from _internal.builder_mutation_gate.audit_mode import (
    MutantSpec, SharedBaseNVMeWorkerPool, _purge_target_pyc, _restore_slot_target, _sign_report_model,
    find_touched_functions, generate_audit_mutants, generate_differential_mutants, has_executable_python_diff,
    run_full_module_audit,
)
from _internal.dast_sandbox_runner.sandbox_fs import (
    ShadowSandbox, _build_sanitized_sandbox_env, _resolve_confined_sandbox_path,
)
from _internal.dast_sandbox_runner.staging_overlay import prepare_staging_overlay
from _internal.nk_common.command_ledger import WorkerBudgetSlot, sign_report_payload
from _internal.nk_common.io import atomic_write_bytes, compute_staging_manifest_sha256
from _internal.nk_common.paths import resolve_staging_dir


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
    return {str(t).replace("\\", "/").lstrip("./") for t in (*spec.fast_files, *spec.integration_files)}


def order_diff_aware_tests(ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str]) -> List[str]:
    """Ordina i test TIA dando priorita ai file della griglia proprietaria, stem diretto e *_fast.py."""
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


def _has_pkg_submod_ref(ws_root: Path, stg_dir: Path, rel_test: str, target_rel: str) -> bool:
    if _has_stem_ref(ws_root, stg_dir, rel_test, Path(target_rel).stem):
        return True
    parent = Path(target_rel).parent.name
    if len(parent) < 4 or parent in ("scripts", "_internal", "tests", ".", "nk_common"):
        return False
    cand = (stg_dir / rel_test) if (stg_dir / rel_test).is_file() else (ws_root / rel_test)
    return parent in (_read_optional_text(cand) or "")


def _split_own_by_stem(ws_root: Path, stg_dir: Path, own_head: List[str], stem: str) -> Tuple[List[str], List[str]]:
    own_stem = [t for t in own_head if _has_stem_ref(ws_root, stg_dir, t, stem)]
    return own_stem, [t for t in own_head if t not in own_stem]


def _pick_direct_pool(ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str]) -> List[str]:
    ordered = order_diff_aware_tests(ws_root, stg_dir, target_rel, matched)
    owning = _owning_grid_test_set(ws_root, stg_dir, target_rel)
    stem = Path(target_rel).stem
    own_head = [t for t in ordered if t.replace("\\", "/").lstrip("./") in owning]
    own_stem, own_rest = _split_own_by_stem(ws_root, stg_dir, own_head, stem)
    stem_pool = [t for t in ordered if _has_stem_ref(ws_root, stg_dir, t, stem)]
    base_pool = stem_pool or [t for t in ordered if _has_pkg_submod_ref(ws_root, stg_dir, t, target_rel)] or ordered
    pool = list(dict.fromkeys([*own_stem, *own_rest, *base_pool]))
    return pool if len(pool) <= 8 else ([t for t in pool if t in own_head or Path(t).name.endswith("_fast.py")] or pool)


def select_diff_aware_tests(ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str], *, max_tests: int = 8) -> List[str]:
    """Restringe i test TIA ai target piu mirati per evitare fan-out dell'intera suite."""
    dedup = list(dict.fromkeys(matched))
    if len(dedup) <= max_tests:
        return order_diff_aware_tests(ws_root, stg_dir, target_rel, dedup)
    return _pick_direct_pool(ws_root, stg_dir, target_rel, dedup)[:max(1, max_tests)]


def merge_diff_aware_candidates(ws_root: Path, stg_dir: Path, target_rel: str, matched: List[str], fallback: List[str]) -> List[str]:
    """Unisce i test TIA ai riferimenti diretti di fallback e applica select_diff_aware_tests."""
    if not matched:
        return select_diff_aware_tests(ws_root, stg_dir, target_rel, fallback)
    if any(_has_pkg_submod_ref(ws_root, stg_dir, t, target_rel) for t in matched):
        return select_diff_aware_tests(ws_root, stg_dir, target_rel, matched)
    extra = [t for t in fallback if t not in matched and _has_pkg_submod_ref(ws_root, stg_dir, t, target_rel)]
    return select_diff_aware_tests(ws_root, stg_dir, target_rel, [*matched, *extra])


def _format_nodeid_from_tc(tc: ET.Element) -> str:
    cls_n, name, file_attr = tc.attrib.get("classname", ""), tc.attrib.get("name", ""), tc.attrib.get("file", "").replace("\\", "/")
    if file_attr and name:
        parts = [p for p in cls_n.split(".") if p]
        cls_seg = parts[-1] if parts and parts[-1][:1].isupper() else ""
        return f"{file_attr}::{cls_seg}::{name}" if cls_seg else f"{file_attr}::{name}"
    if not cls_n:
        return name
    parts = cls_n.split(".")
    return f"{'/'.join(parts[:-1])}.py::{parts[-1]}::{name}" if (len(parts) > 1 and parts[-1][:1].isupper()) else f"{'/'.join(parts)}.py::{name}"


def _parse_junit_root(xml_path: Path) -> Optional[ET.Element]:
    if not xml_path.is_file():
        return None
    txt = xml_path.read_text(encoding="utf-8-sig", errors="replace")
    if "<!ENTITY" in txt.upper():
        raise ValueError(f"Dichiarazione XML ENTITY non consentita: {xml_path}")
    try:
        return ET.fromstring(txt)
    except ET.ParseError:
        return None


def extract_killing_nodeids_from_junit(xml_path: Path) -> Tuple[str, ...]:
    """Estrae tutti i nodeid che uccidono il mutante (failure o error) con guardia XXE."""
    if (root := _parse_junit_root(xml_path)) is None:
        return ()
    killed: List[str] = []
    for tc in root.iter("testcase"):
        if (tc.find("failure") is not None or tc.find("error") is not None) and (nid := _format_nodeid_from_tc(tc)) and nid not in killed:
            killed.append(nid)
    return tuple(killed)


def extract_all_nodeids_from_junit(xml_path: Path) -> Tuple[str, ...]:
    """Estrae tutti i nodeid eseguiti (inclusi test a 0 kill) dal JUnit XML."""
    if (root := _parse_junit_root(xml_path)) is None:
        return ()
    seen: List[str] = []
    for tc in root.iter("testcase"):
        if (nid := _format_nodeid_from_tc(tc)) and nid not in seen:
            seen.append(nid)
    return tuple(seen)


def _run_pytest_kill_matrix(sandbox_dir: Path, test_targets: Sequence[str], basetemp_dir: Path, timeout_sec: float, *, collect_all: bool = False) -> Tuple[int, Tuple[str, ...], float]:
    """Esegue pytest SENZA -x su NVMe con JUnit XML per raccogliere tutti i test killer o totali."""
    junit_path = basetemp_dir / "junit_km.xml"
    rc, elapsed = _run_sandbox_pytest_cmd(sandbox_dir, test_targets, basetemp_dir, timeout_sec, ("-q", f"--junitxml={junit_path.as_posix()}"))
    return (rc, extract_all_nodeids_from_junit(junit_path), elapsed) if (rc == 0 and collect_all) else (rc, extract_killing_nodeids_from_junit(junit_path), elapsed)


def _scope_mutant_id(rel_target: str, mutant_id: str) -> str:
    norm_rel = str(rel_target).replace("\\", "/").strip()
    return mutant_id if "::" in mutant_id or not norm_rel else f"{norm_rel}::{mutant_id}"


def _eval_mutant_in_pool(pool: SharedBaseNVMeWorkerPool, rel_target: str, mut: MutantSpec, test_targets: Sequence[str], timeout_sec: float) -> Tuple[str, Tuple[str, ...], int]:
    with pool._checkout_slot("km") as (slot, run_bt):
        target_path = _resolve_confined_sandbox_path(slot.workspace_dir, rel_target)
        orig_bytes = target_path.read_bytes()
        orig_sha = hashlib.sha256(orig_bytes).hexdigest()
        try:
            ok, err = atomic_write_bytes(target_path, mut.mutated_source.encode("utf-8"), fsync_data=False)
            if not ok:
                raise OSError(f"Atomic write failed for {mut.mutant_id}: {err}")
            _purge_target_pyc(target_path)
            rc, killer_ids, _ = _run_pytest_kill_matrix(slot.workspace_dir, test_targets, run_bt, timeout_sec)
        finally:
            _restore_slot_target(target_path, orig_bytes, orig_sha, rel_target)
        return _scope_mutant_id(rel_target, mut.mutant_id), killer_ids, rc


def _add_killer_entries(test_to_muts: Dict[str, Set[str]], mid: str, killers: Sequence[str]) -> None:
    for t in killers:
        t_str = str(t)
        if not t_str.startswith("<exit:"):
            test_to_muts.setdefault(t_str, set()).add(mid)


def _index_kills_by_test(kill_matrix: Dict[str, Sequence[str]], all_tests: Sequence[str]) -> Dict[str, Set[str]]:
    test_to_muts: Dict[str, Set[str]] = {str(t): set() for t in all_tests if not str(t).startswith("<exit:")}
    for mid, killers in kill_matrix.items():
        _add_killer_entries(test_to_muts, str(mid), killers)
    return test_to_muts


def _is_test_dominated(tid: str, t_muts: Set[str], unique_muts: Set[str], test_to_muts: Dict[str, Set[str]], ordered: Sequence[str], dominated: List[str], protected: Set[str]) -> bool:
    if tid in protected:
        return False
    return True if not t_muts else (not unique_muts and any(t_muts.issubset(test_to_muts[o]) for o in ordered if o != tid and o not in dominated))


def _greedy_dominated_nodeids(test_to_muts: Dict[str, Set[str]], ordered: Sequence[str], protected: Set[str]) -> List[str]:
    dominated: List[str] = []
    prune_order = sorted(ordered, key=lambda tid: (len(test_to_muts[tid]), 0 if tid in protected else 1, tid))
    for tid in prune_order:
        if _is_test_dominated(tid, test_to_muts[tid], set(), test_to_muts, ordered, dominated, protected):
            dominated.append(tid)
    return sorted(dominated)


def compute_marginal_values_and_dominated(
    kill_matrix: Dict[str, Sequence[str]], all_tests: Sequence[str], *,
    p0_pinned: Optional[Iterable[str]] = None, sole_contract_tests: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Calcola U(t|G), kill-set per test e i nodeid dominati (escludendo P0 e sole-contract)."""
    protected, test_to_muts = (set(p0_pinned or ()) | set(sole_contract_tests or ())), _index_kills_by_test(kill_matrix, all_tests)
    ordered = sorted(test_to_muts.keys())
    dominated = _greedy_dominated_nodeids(test_to_muts, ordered, protected)
    dom_set = set(dominated)
    kept = [tid for tid in ordered if tid not in dom_set]
    marginal: Dict[str, int] = {}
    for tid in ordered:
        if tid in dom_set:
            marginal[tid] = 0
        else:
            others = set().union(*(test_to_muts[o] for o in kept if o != tid))
            marginal[tid] = len(test_to_muts[tid] - others)
    return {"marginal_values": marginal, "test_kill_counts": {k: len(v) for k, v in sorted(test_to_muts.items())}, "dominated_nodeids": dominated, "protected_nodeids": sorted(protected & set(ordered))}


def _collect_mutants_for_targets(ws_root: Path, stg_dir: Path, target_files: Sequence[str], max_mutants_per_file: int) -> List[Tuple[str, MutantSpec]]:
    collected: List[Tuple[str, MutantSpec]] = []
    for raw_t in target_files:
        rel_t, _pre, post_code, err_rep = _prepare_target_source(ws_root, stg_dir, str(raw_t), 0.0, time.perf_counter())
        if err_rep is None and rel_t is not None and post_code is not None:
            collected.extend((rel_t, mut) for mut in generate_audit_mutants(rel_t, post_code, max_audit_mutants=max_mutants_per_file))
    return collected


def _record_mutant_outcome(kill_matrix: Dict[str, List[str]], mid: str, killer_ids: Tuple[str, ...], rc: int) -> None:
    kill_matrix[mid] = list(killer_ids) if killer_ids else ([f"<exit:{rc}>"] if rc == 1 else [])


def _run_mutants_in_pool(pool: SharedBaseNVMeWorkerPool, mut_pairs: Sequence[Tuple[str, MutantSpec]], test_targets: Sequence[str], per_mutant_timeout: float, total_budget_sec: float, t0: float) -> Tuple[Dict[str, List[str]], bool]:
    kill_matrix: Dict[str, List[str]] = {}
    if pool._executor is None:
        for rel_t, mut in mut_pairs:
            if (time.perf_counter() - t0) >= total_budget_sec:
                return kill_matrix, True
            mid, killer_ids, rc = _eval_mutant_in_pool(pool, rel_t, mut, test_targets, per_mutant_timeout)
            _record_mutant_outcome(kill_matrix, _scope_mutant_id(rel_t, mid), killer_ids, rc)
        return kill_matrix, False
    fut_pairs: List[Tuple[str, Future[Tuple[str, Tuple[str, ...], int]]]] = []
    early_budget = False
    for rel_t, mut in mut_pairs:
        if (time.perf_counter() - t0) >= total_budget_sec:
            early_budget = True
            break
        fut_pairs.append((rel_t, pool._executor.submit(_eval_mutant_in_pool, pool, rel_t, mut, test_targets, per_mutant_timeout)))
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


def _resolve_kill_matrix_status(budget_exhausted: bool, planned_count: int, total: int) -> str:
    return "FAIL" if (budget_exhausted or (planned_count > 0 and total < planned_count)) else ("UNMEASURED" if total == 0 else "PASS")


def _sign_kill_matrix_payload(payload: Dict[str, Any], stg_dir: Path, ws_root: Path, clean_lane: Optional[str]) -> Dict[str, Any]:
    stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=(clean_lane is None and stg_dir.name == ".staging")) if stg_dir.is_dir() else ""
    return sign_report_payload("mut", payload, ws_root, stg_sha)


def _eval_base(pool: SharedBaseNVMeWorkerPool, test_targets: Sequence[str], timeout_sec: float) -> Tuple[int, Tuple[str, ...], float]:
    with pool._checkout_slot("base_km") as (slot, run_bt):
        return _run_pytest_kill_matrix(slot.workspace_dir, test_targets, run_bt, timeout_sec, collect_all=True)


def build_grid_kill_matrix(
    workspace_root: Path | str, grid_id: str, target_files: Sequence[str], test_targets: Sequence[str], *,
    stage_dir: Optional[Path | str] = None, lane_id: Optional[str] = None, max_mutants_per_file: int = 8,
    per_mutant_timeout: float = 15.0, total_budget_sec: float = 90.0,
    p0_pinned: Optional[Iterable[str]] = None, sole_contract_tests: Optional[Iterable[str]] = None,
    worker_pool_cls: Any = None,
) -> Dict[str, Any]:
    """Costruisce la Kill-Matrix K^(g)_{t,m} lazy su NVMe senza -x e individua i test dominati."""
    t0, ws_root = time.perf_counter(), Path(workspace_root).resolve()
    stg_dir, clean_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir) if (lane_id is not None or stage_dir is not None) else ((ws_root / ".staging").resolve(), None)
    mut_pairs = _collect_mutants_for_targets(ws_root, stg_dir, target_files, max_mutants_per_file)
    pool_cls = worker_pool_cls or SharedBaseNVMeWorkerPool
    with pool_cls(ws_root, stage_dir=stg_dir, workers=2, lane_id=clean_lane) as pool:
        base_rc, base_nodeids, _ = _eval_base(pool, test_targets, per_mutant_timeout)
        if base_rc != 0:
            return {"status": "FAIL", "grid_id": grid_id, "baseline_passed": False, "base_failures": list(base_nodeids), "elapsed_sec": round(time.perf_counter() - t0, 4)}
        kill_matrix, budget_exhausted = _run_mutants_in_pool(pool, mut_pairs, test_targets, per_mutant_timeout, total_budget_sec, time.perf_counter())
    killed, killer_tests = sum(1 for v in kill_matrix.values() if v), {t for v in kill_matrix.values() for t in v if not t.startswith("<exit:")}
    dom_info = compute_marginal_values_and_dominated(kill_matrix, sorted(set(base_nodeids) | killer_tests), p0_pinned=p0_pinned, sole_contract_tests=sole_contract_tests)
    total = len(kill_matrix)
    payload: Dict[str, Any] = {
        "status": _resolve_kill_matrix_status(budget_exhausted, len(mut_pairs), total), "grid_id": grid_id,
        "baseline_passed": True, "mutants_total": total, "mutants_killed": killed,
        "kill_rate": round(killed / total, 4) if total > 0 else 0.0, "budget_exhausted": budget_exhausted,
        "kill_matrix": kill_matrix, **dom_info, "elapsed_sec": round(time.perf_counter() - t0, 4),
    }
    return _sign_kill_matrix_payload(payload, stg_dir, ws_root, clean_lane)


def _to_mutant_outcome(mut: MutantSpec, rc: int, dur: float) -> MutantOutcome:
    is_timeout = rc in (-1, 124)
    return MutantOutcome(mutant_id=mut.mutant_id, operator=mut.operator, function_name=mut.function_name, line_number=mut.line_number, killed=(rc == 1), exit_code=rc, timed_out=is_timeout, crashed=(rc not in (0, 1)) and not is_timeout, duration_sec=dur)


def _run_cloned_mutant_nvme(base_sb_dir: Path, rel_target: str, mut: MutantSpec, test_targets: Sequence[str], per_mutant_timeout: float, cancel_ev: Optional[threading.Event] = None) -> MutantOutcome:
    if cancel_ev is not None and cancel_ev.is_set():
        return _to_mutant_outcome(mut, -1, 0.0)
    with tempfile.TemporaryDirectory(prefix="nk_mut_wbt_") as wbt_tmp:
        with ShadowSandbox() as clone_sb:
            shutil.copytree(base_sb_dir, clone_sb.sandbox_dir, dirs_exist_ok=True, copy_function=shutil.copyfile)
            clone_sb.write_file(rel_target, mut.mutated_source)
            rc, dur = _run_pytest_fail_fast(clone_sb.sandbox_dir, test_targets, Path(wbt_tmp), per_mutant_timeout)
    return _to_mutant_outcome(mut, rc, dur)


def _evaluate_mutants_sequential(sb: ShadowSandbox, rel_target: str, post_code: str, mutants: List[MutantSpec], test_targets: Sequence[str], bt_dir: Path, t0: float, per_mutant_timeout: float, total_budget_sec: float) -> Tuple[List[MutantOutcome], bool]:
    outcomes, budget_exhausted = [], False
    for mut in mutants:
        if (time.perf_counter() - t0) >= total_budget_sec:
            budget_exhausted = True
            break
        sb.write_file(rel_target, mut.mutated_source)
        try:
            rc, dur = _run_pytest_fail_fast(sb.sandbox_dir, test_targets, bt_dir, per_mutant_timeout)
        finally:
            sb.write_file(rel_target, post_code)
        outcomes.append(_to_mutant_outcome(mut, rc, dur))
    return outcomes, budget_exhausted


def _collect_parallel_futures(futs: Sequence[Future[MutantOutcome]], total_budget_sec: float, t0: float) -> Tuple[List[MutantOutcome], bool]:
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


def _run_cloned_mutant_with_cancel(base_sb_dir: Path, rel_target: str, mut: MutantSpec, test_targets: Sequence[str], per_mutant_timeout: float, cancel_ev: threading.Event) -> MutantOutcome:
    return _to_mutant_outcome(mut, -1, 0.0) if cancel_ev.is_set() else _run_cloned_mutant_nvme(base_sb_dir, rel_target, mut, test_targets, per_mutant_timeout)


def _evaluate_mutants_parallel(sb: ShadowSandbox, rel_target: str, mutants: List[MutantSpec], test_targets: Sequence[str], t0: float, per_mutant_timeout: float, total_budget_sec: float) -> Tuple[List[MutantOutcome], bool]:
    futs: List[Future[MutantOutcome]] = []
    outcomes, budget_exhausted, cancel_ev = [], False, threading.Event()
    slot = WorkerBudgetSlot(requested=min(4, len(mutants))).__enter__()
    ex = ThreadPoolExecutor(max_workers=max(1, slot.workers))
    try:
        for mut in mutants:
            if (time.perf_counter() - t0) >= total_budget_sec:
                budget_exhausted = True
                break
            futs.append(ex.submit(_run_cloned_mutant_with_cancel, sb.sandbox_dir, rel_target, mut, test_targets, per_mutant_timeout, cancel_ev))
        outcomes, fut_budget = _collect_parallel_futures(futs, total_budget_sec, t0)
        budget_exhausted = budget_exhausted or fut_budget
    finally:
        cancel_ev.set()
        for fut in futs:
            fut.cancel()
        ex.shutdown(wait=True, cancel_futures=True)
        slot.__exit__(None, None, None)
    return outcomes, budget_exhausted


def _evaluate_mutants_in_sandbox(sb: ShadowSandbox, rel_target: str, post_code: str, mutants: List[MutantSpec], test_targets: Sequence[str], bt_dir: Path, t0: float, per_mutant_timeout: float, total_budget_sec: float) -> Tuple[List[MutantOutcome], bool]:
    if (time.perf_counter() - t0) >= total_budget_sec:
        return [], bool(mutants)
    return _evaluate_mutants_sequential(sb, rel_target, post_code, mutants, test_targets, bt_dir, t0, per_mutant_timeout, total_budget_sec) if len(mutants) <= 1 else _evaluate_mutants_parallel(sb, rel_target, mutants, test_targets, t0, per_mutant_timeout, total_budget_sec)


def _compute_mut_timeouts(test_targets: Sequence[str], per_mutant_timeout: float, total_budget_sec: float, auto_scale_timeout: bool, *, base_dur: Optional[float] = None) -> Tuple[float, float]:
    if not auto_scale_timeout:
        return per_mutant_timeout, total_budget_sec
    if base_dur is None:
        return min(120.0, max(per_mutant_timeout, 25.0 * max(1, len(test_targets)))), total_budget_sec
    eff_mut_to = min(120.0, max(per_mutant_timeout, base_dur * 1.6 + 5.0))
    return eff_mut_to, min(240.0, max(total_budget_sec, eff_mut_to * 3.0))


def _run_sandbox_session(ws_root: Path, stg_dir: Path, rel_target: str, post_code: str, mutants: List[MutantSpec], test_targets: Sequence[str], per_mutant_timeout: float, total_budget_sec: float, *, auto_scale_timeout: bool = False, run_fn: Any = None, overlay_staging: bool = True) -> Tuple[bool, List[MutantOutcome], bool]:
    outcomes, budget_exhausted, baseline_ok = [], False, False
    runner = run_fn or _run_pytest_fail_fast
    eff_stg = stg_dir if overlay_staging else (ws_root / ".__no_stg_overlay__")
    with tempfile.TemporaryDirectory(prefix="nk_mut_bt_") as bt_tmp:
        bt_dir = Path(bt_tmp)
        with ShadowSandbox() as sb:
            prepare_staging_overlay(ws_root, eff_stg, sb, norm_prof="builder")
            base_to, _ = _compute_mut_timeouts(test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout)
            base_rc, base_dur = runner(sb.sandbox_dir, test_targets, bt_dir, base_to)
            baseline_ok = base_rc == 0
            eff_to, eff_bud = _compute_mut_timeouts(test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout, base_dur=base_dur)
            if baseline_ok and mutants:
                outcomes, budget_exhausted = _evaluate_mutants_in_sandbox(sb, rel_target, post_code, mutants, test_targets, bt_dir, time.perf_counter(), eff_to, eff_bud)
    return baseline_ok, outcomes, budget_exhausted


@contextlib.contextmanager
def open_diff_pool(ws_root: Path, stg_dir: Path, *, workers: int = 4, lane_id: Optional[str] = None, worker_pool_cls: Any = None) -> Any:
    """Apre un SharedBaseNVMeWorkerPool condiviso per valutare piu target staged."""
    pool_cls = worker_pool_cls or SharedBaseNVMeWorkerPool
    with pool_cls(ws_root, stage_dir=stg_dir, workers=workers, lane_id=lane_id) as pool:
        yield pool


def _resolve_pool_baseline(pool: Any, test_targets: Sequence[str], base_to: float, baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]], *, run_fn: Any = None) -> Tuple[bool, float]:
    cache_key = tuple(test_targets)
    if baseline_cache is not None and cache_key in baseline_cache:
        return baseline_cache[cache_key]
    base_rc, base_dur = pool.run_baseline(test_targets, run_fn or _run_pytest_fail_fast, base_to)
    res = (base_rc == 0, base_dur)
    if baseline_cache is not None:
        baseline_cache[cache_key] = res
    return res


def _run_pool_session(pool: Any, rel_target: str, mutants: List[MutantSpec], test_targets: Sequence[str], per_mutant_timeout: float, total_budget_sec: float, *, auto_scale_timeout: bool = False, baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]] = None, run_fn: Any = None) -> Tuple[bool, List[MutantOutcome], bool]:
    base_to, _ = _compute_mut_timeouts(test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout)
    baseline_ok, base_dur = _resolve_pool_baseline(pool, test_targets, base_to, baseline_cache, run_fn=run_fn)
    eff_to, eff_bud = _compute_mut_timeouts(test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout, base_dur=base_dur)
    if not baseline_ok or not mutants:
        return baseline_ok, [], False
    outcomes, budget_exhausted, err_msg = pool.evaluate_mutants(rel_target, mutants, test_targets, run_fn or _run_pytest_fail_fast, eff_to, eff_bud, time.perf_counter())
    return (False, outcomes, budget_exhausted) if err_msg is not None else (True, outcomes, budget_exhausted)


def _dispatch_sandbox_session(ws_root: Path, stg_dir: Path, rel_target: str, post_code: str, mutants: List[MutantSpec], test_targets: Sequence[str], per_mutant_timeout: float, total_budget_sec: float, auto_scale_timeout: bool, shared_pool: Any, baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]], *, run_fn: Any = None, overlay_staging: bool = True) -> Tuple[bool, List[MutantOutcome], bool]:
    if shared_pool is not None:
        return _run_pool_session(shared_pool, rel_target, mutants, test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout=auto_scale_timeout, baseline_cache=baseline_cache, run_fn=run_fn)
    return _run_sandbox_session(ws_root, stg_dir, rel_target, post_code, mutants, test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout=auto_scale_timeout, run_fn=run_fn, overlay_staging=overlay_staging)


def run_mutation_gate(
    workspace_root: Path | str, target_rel_path: str, test_targets: Sequence[str], *,
    stage_dir: Optional[Path | str] = None, max_mutants: int = 8, min_kill_rate: float = 0.80,
    per_mutant_timeout: float = 20.0, total_budget_sec: float = 60.0, require_staged: bool = False,
    audit_full_module: bool = False, max_audit_mutants: int = 16, audit_workers: int = 4,
    lane_id: Optional[str] = None, auto_scale_timeout: bool = False, shared_pool: Any = None,
    baseline_cache: Optional[Dict[Tuple[str, ...], Tuple[bool, float]]] = None,
    run_fn: Any = None, overlay_staging: bool = True,
) -> MutationGateReport:
    """Valuta in ShadowSandbox NVMe la sensibilita dei test in modalita fail-closed."""
    t0, ws_root = time.perf_counter(), Path(workspace_root).resolve()
    stg_dir, _norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir) if (lane_id is not None or stage_dir is not None) else ((ws_root / ".staging").resolve(), None)
    if audit_full_module:
        return run_full_module_audit(ws_root, target_rel_path, test_targets, stage_dir=stg_dir, max_audit_mutants=max_audit_mutants, audit_workers=audit_workers, min_kill_rate=min_kill_rate, per_mutant_timeout=per_mutant_timeout, total_budget_sec=total_budget_sec, run_pytest_fn=run_fn or _run_pytest_fail_fast, lane_id=lane_id, overlay_staging=overlay_staging)
    rel_target, pre_code, post_code, err_rep = _prepare_target_source(ws_root, stg_dir, target_rel_path, min_kill_rate, t0, require_staged=require_staged, overlay_staging=overlay_staging)
    if err_rep is not None or rel_target is None or post_code is None:
        return _sign_report_model(err_rep, ws_root, stg_dir, lane_id)  # type: ignore[arg-type]
    touched, mutants = sorted(find_touched_functions(pre_code, post_code)), generate_differential_mutants(rel_target, pre_code, post_code, max_mutants=max_mutants)
    baseline_ok, outcomes, budget_exhausted = _dispatch_sandbox_session(ws_root, stg_dir, rel_target, post_code, mutants, test_targets, per_mutant_timeout, total_budget_sec, auto_scale_timeout, shared_pool, baseline_cache, run_fn=run_fn, overlay_staging=overlay_staging)
    elapsed = round(time.perf_counter() - t0, 4)
    if not baseline_ok:
        rep = _build_baseline_abort_report(rel_target, touched, len(mutants), min_kill_rate, elapsed)
    elif not mutants:
        rep = _build_vacuous_pass_report(stg_dir, rel_target, touched, min_kill_rate, elapsed, executable_diff=has_executable_python_diff(pre_code, post_code))
    else:
        rep = _build_final_gate_report(rel_target, touched, mutants, outcomes, budget_exhausted, min_kill_rate, elapsed)
    return _sign_report_model(rep, ws_root, stg_dir, lane_id)


def _has_grid_cap_violation(violations: Sequence[str], target_grids: Sequence[str]) -> bool:
    for v in violations:
        text = str(v)
        if any(text.startswith((f"GRID_CAP_EXCEEDED:{gid}:", f"GRID_TIER_CAP_EXCEEDED:{gid}:")) for gid in target_grids):
            return True
    return False


def select_test_portfolio_action(
    grid_id: str, tests_count: int, contracts_count: int, *, cap_per_grid: Optional[int] = None,
    green_max: int = 90, amber_t4_trigger: int = 105, red_audit_trigger: int = 120, max_rho: float = 3.0,
) -> Dict[str, Any]:
    """Governatore deterministico 3-Zone e vincolo rho_g <= max_rho per O3 TEST_PORTFOLIO_OPTIMIZE."""
    n, c = max(0, int(tests_count)), max(0, int(contracts_count))
    rho = round((float(n) / float(c)) if c > 0 else (float("inf") if n > 0 else 0.0), 4)
    rho_exceeded = rho > float(max_rho)
    cap_hit = cap_per_grid is not None and n >= cap_per_grid
    if n >= red_audit_trigger or cap_hit or rho_exceeded:
        zone, sub_op = "RED", "O3c_SET_COVER_COMPACT"
    elif n > green_max:
        zone, sub_op = "AMBER", ("O3b_REPLACE_DOMINATED" if n < amber_t4_trigger else "O3c_SET_COVER_COMPACT")
    else:
        zone, sub_op = "GREEN", "O3a_STRENGTHEN"
    return {
        "grid_id": str(grid_id), "operator": "TEST_PORTFOLIO_OPTIMIZE", "sub_operator": sub_op,
        "zone": zone, "tests_count": n, "contracts_count": c, "rho_g": rho,
        "rho_exceeded": rho_exceeded, "cap_blocked": bool(cap_hit or rho_exceeded),
        "t4_set_cover_recommended": bool(n >= amber_t4_trigger or rho_exceeded),
    }


def _evaluate_grid_rows(ws_root: Path, lane_id: Optional[str], grid_filter: Optional[str]) -> Dict[str, Any]:
    from _internal.nk_common.grid_tia import audit_grid_caps, load_grid_manifest
    from schemas.test_grid_contracts import CANONICAL_GRID_IDS

    manifest, cap_rep = load_grid_manifest(ws_root, lane_id=lane_id), audit_grid_caps(ws_root, lane_id=lane_id)
    gov = manifest.governor
    contracts_per_grid: Dict[str, int] = {gid: 0 for gid in CANONICAL_GRID_IDS}
    for c in manifest.contracts:
        if c.grid_id in contracts_per_grid:
            contracts_per_grid[c.grid_id] += 1
    target_grids = [grid_filter] if grid_filter else list(CANONICAL_GRID_IDS)
    rows: List[Dict[str, Any]] = []
    any_blocked = _has_grid_cap_violation(cap_rep.violations, target_grids)
    for gid in target_grids:
        spec = manifest.grids[gid]
        act = select_test_portfolio_action(
            gid, cap_rep.per_grid_counts.get(gid, 0), contracts_per_grid.get(gid, 0),
            cap_per_grid=spec.cap_per_grid, green_max=gov.green_max,
            amber_t4_trigger=gov.amber_t4_trigger, red_audit_trigger=gov.red_audit_trigger, max_rho=gov.max_rho_per_contract,
        )
        act["test_files"] = [*spec.fast_files, *spec.integration_files, *spec.stress_files]
        any_blocked = any_blocked or bool(act["cap_blocked"])
        rows.append(act)
    return {
        "status": "FAIL" if any_blocked else "PASS", "passed": not any_blocked, "proposal_only": True,
        "total_tests": cap_rep.total_tests, "p0_count": cap_rep.p0_count,
        "contracts_covered": cap_rep.contracts_covered, "contracts_total": cap_rep.contracts_total,
        "cap_violations": list(cap_rep.violations), "grids": rows,
    }


def _attach_kill_matrix(ws_root: Path, lane_id: Optional[str], grid_id: str, summary: Dict[str, Any]) -> None:
    from _internal.nk_common.grid_tia import _collect_overlay_scripts, load_grid_manifest, map_script_to_grid

    manifest = load_grid_manifest(ws_root, lane_id=lane_id)
    spec = manifest.grids[grid_id]
    all_scripts = sorted(_collect_overlay_scripts(ws_root, lane_id=lane_id).keys())
    grid_scripts = [s for s in all_scripts if map_script_to_grid(s, manifest) == grid_id]
    summary["kill_matrix_analysis"] = build_grid_kill_matrix(ws_root, grid_id, grid_scripts, [*spec.fast_files, *spec.integration_files], lane_id=lane_id)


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
        print(f"[GRID-GARDENER] status={report['status']} total={report['total_tests']} p0={report['p0_count']} grids={len(report['grids'])}")
    return 0 if report["passed"] else 1
