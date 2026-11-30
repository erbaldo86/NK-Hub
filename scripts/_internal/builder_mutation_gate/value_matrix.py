# -*- coding: utf-8 -*-
"""Kill-Matrix per griglia (senza -x) e valore marginale submodulare U(t|G) per Grid-7."""

from __future__ import annotations

import hashlib
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import Future, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from _internal.builder_mutation_gate.audit_mode import (
    SharedBaseNVMeWorkerPool, _purge_target_pyc, _restore_slot_target,
)
from _internal.builder_mutation_gate.mutant_gen import MutantSpec, generate_audit_mutants
from _internal.builder_mutation_gate.target_prep import _prepare_target_source
from _internal.dast_sandbox_runner.sandbox_fs import (
    _build_sanitized_sandbox_env, _resolve_confined_sandbox_path,
)
from _internal.nk_common.io import atomic_write_bytes
from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.report_signing import sign_report_payload
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256

try:
    from platform_runner import safe_subprocess_run
except ImportError:
    from scripts.platform_runner import safe_subprocess_run


def _format_nodeid_from_tc(tc: ET.Element) -> str:
    cls_n, name = tc.attrib.get("classname", ""), tc.attrib.get("name", "")
    file_attr = tc.attrib.get("file", "").replace("\\", "/")
    if file_attr and name:
        parts = [p for p in cls_n.split(".") if p]
        cls_seg = parts[-1] if parts and parts[-1][:1].isupper() else ""
        return f"{file_attr}::{cls_seg}::{name}" if cls_seg else f"{file_attr}::{name}"
    if not cls_n:
        return name
    parts = cls_n.split(".")
    if len(parts) > 1 and parts[-1][:1].isupper():
        return f"{'/'.join(parts[:-1])}.py::{parts[-1]}::{name}"
    return f"{'/'.join(parts)}.py::{name}"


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
        if tc.find("failure") is not None or tc.find("error") is not None:
            nid = _format_nodeid_from_tc(tc)
            if nid and nid not in killed:
                killed.append(nid)
    return tuple(killed)


def extract_all_nodeids_from_junit(xml_path: Path) -> Tuple[str, ...]:
    """Estrae tutti i nodeid eseguiti (inclusi test a 0 kill) dal JUnit XML."""
    if (root := _parse_junit_root(xml_path)) is None:
        return ()
    seen: List[str] = []
    for tc in root.iter("testcase"):
        nid = _format_nodeid_from_tc(tc)
        if nid and nid not in seen:
            seen.append(nid)
    return tuple(seen)


def _run_pytest_kill_matrix(
    sandbox_dir: Path, test_targets: Sequence[str], basetemp_dir: Path, timeout_sec: float,
    *, collect_all: bool = False,
) -> Tuple[int, Tuple[str, ...], float]:
    """Esegue pytest SENZA -x su NVMe con JUnit XML per raccogliere tutti i test killer o totali."""
    junit_path = basetemp_dir / "junit_km.xml"
    targets = [str(t).strip() for t in test_targets if str(t).strip()]
    cmd = [
        sys.executable, "-B", "-m", "pytest", *targets,
        "-q", "--no-header", "-p", "no:cacheprovider",
        f"--basetemp={basetemp_dir.as_posix()}",
        f"--junitxml={junit_path.as_posix()}",
    ]
    hooks_iso = basetemp_dir / "nk_hooks_iso"
    hooks_iso.mkdir(parents=True, exist_ok=True)
    env = _build_sanitized_sandbox_env({
        "PYTHONPATH": str(sandbox_dir), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "NK_HOOKS_TEMP_DIR": str(hooks_iso),
    })
    t0 = time.perf_counter()
    rc, _, _ = safe_subprocess_run(cmd=cmd, cwd=str(sandbox_dir), timeout=timeout_sec, env=env, replace_env=True)
    elapsed = round(time.perf_counter() - t0, 4)
    if rc == 0 and collect_all:
        return rc, extract_all_nodeids_from_junit(junit_path), elapsed
    return rc, extract_killing_nodeids_from_junit(junit_path), elapsed


def _scope_mutant_id(rel_target: str, mutant_id: str) -> str:
    norm_rel = str(rel_target).replace("\\", "/").strip()
    return mutant_id if "::" in mutant_id or not norm_rel else f"{norm_rel}::{mutant_id}"


def _eval_mutant_in_pool(
    pool: SharedBaseNVMeWorkerPool, rel_target: str, mut: MutantSpec, test_targets: Sequence[str], timeout_sec: float,
) -> Tuple[str, Tuple[str, ...], int]:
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


def _index_kills_by_test(kill_matrix: Dict[str, Sequence[str]], all_tests: Sequence[str]) -> Dict[str, Set[str]]:
    test_to_muts: Dict[str, Set[str]] = {str(t): set() for t in all_tests}
    for mid, killers in kill_matrix.items():
        for t in killers:
            test_to_muts.setdefault(str(t), set()).add(str(mid))
    return test_to_muts


def _is_test_dominated(
    tid: str, t_muts: Set[str], unique_muts: Set[str], test_to_muts: Dict[str, Set[str]], ordered: Sequence[str], dominated: List[str], protected: Set[str],
) -> bool:
    if tid in protected:
        return False
    if not t_muts:
        return True
    return not unique_muts and any(t_muts.issubset(test_to_muts[o]) for o in ordered if o != tid and o not in dominated)


def compute_marginal_values_and_dominated(
    kill_matrix: Dict[str, Sequence[str]],
    all_tests: Sequence[str],
    *,
    p0_pinned: Optional[Iterable[str]] = None,
    sole_contract_tests: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Calcola U(t|G), kill-set per test e i nodeid dominati (escludendo P0 e sole-contract)."""
    protected = set(p0_pinned or ()) | set(sole_contract_tests or ())
    test_to_muts = _index_kills_by_test(kill_matrix, all_tests)
    ordered = sorted(test_to_muts.keys())
    dominated: List[str] = []
    marginal: Dict[str, int] = {}
    for tid in ordered:
        t_muts = test_to_muts[tid]
        others = set().union(*(test_to_muts[o] for o in ordered if o != tid and o not in dominated))
        unique_muts = t_muts - others
        marginal[tid] = len(unique_muts)
        if _is_test_dominated(tid, t_muts, unique_muts, test_to_muts, ordered, dominated, protected):
            dominated.append(tid)
    return {
        "marginal_values": marginal,
        "test_kill_counts": {k: len(v) for k, v in sorted(test_to_muts.items())},
        "dominated_nodeids": sorted(dominated),
        "protected_nodeids": sorted(protected & set(ordered)),
    }


def _collect_mutants_for_targets(
    ws_root: Path, stg_dir: Path, target_files: Sequence[str], max_mutants_per_file: int,
) -> List[Tuple[str, MutantSpec]]:
    collected: List[Tuple[str, MutantSpec]] = []
    for raw_t in target_files:
        rel_t, _pre, post_code, err_rep = _prepare_target_source(ws_root, stg_dir, str(raw_t), 0.0, time.perf_counter())
        if err_rep is not None or rel_t is None or post_code is None:
            continue
        for mut in generate_audit_mutants(rel_t, post_code, max_audit_mutants=max_mutants_per_file):
            collected.append((rel_t, mut))
    return collected


def _record_mutant_outcome(kill_matrix: Dict[str, List[str]], mid: str, killer_ids: Tuple[str, ...], rc: int) -> None:
    """Registra i killer reali; rc=2/crashed senza killer resta sopravvissuto ([])."""
    kill_matrix[mid] = list(killer_ids) if killer_ids else ([f"<exit:{rc}>"] if rc == 1 else [])


def _run_mutants_in_pool(
    pool: SharedBaseNVMeWorkerPool, mut_pairs: Sequence[Tuple[str, MutantSpec]], test_targets: Sequence[str],
    per_mutant_timeout: float, total_budget_sec: float, t0: float,
) -> Tuple[Dict[str, List[str]], bool]:
    """Valuta i mutanti in parallelo sul pool NVMe preservando ID file-scoped e budget."""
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
        rem = total_budget_sec - (time.perf_counter() - t0)
        if rem <= 0.0 and not fut.done():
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
    if budget_exhausted or (planned_count > 0 and total < planned_count):
        return "FAIL"
    return "UNMEASURED" if total == 0 else "PASS"


def _sign_kill_matrix_payload(payload: Dict[str, Any], stg_dir: Path, ws_root: Path, clean_lane: Optional[str]) -> Dict[str, Any]:
    stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=(clean_lane is None and stg_dir.name == ".staging")) if stg_dir.is_dir() else ""
    return sign_report_payload("mut", payload, ws_root, stg_sha)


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
) -> Dict[str, Any]:
    """Costruisce la Kill-Matrix K^(g)_{t,m} lazy su NVMe senza -x e individua i test dominati."""
    t0, ws_root = time.perf_counter(), Path(workspace_root).resolve()
    stg_dir, clean_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir) if (lane_id is not None or stage_dir is not None) else ((ws_root / ".staging").resolve(), None)
    mut_pairs = _collect_mutants_for_targets(ws_root, stg_dir, target_files, max_mutants_per_file)
    with SharedBaseNVMeWorkerPool(ws_root, stage_dir=stg_dir, workers=2, lane_id=clean_lane) as pool:
        base_rc, base_nodeids, _ = _eval_base(pool, test_targets, per_mutant_timeout)
        if base_rc != 0:
            return {"status": "FAIL", "grid_id": grid_id, "baseline_passed": False, "base_failures": list(base_nodeids), "elapsed_sec": round(time.perf_counter() - t0, 4)}
        mut_t0 = time.perf_counter()
        kill_matrix, budget_exhausted = _run_mutants_in_pool(pool, mut_pairs, test_targets, per_mutant_timeout, total_budget_sec, mut_t0)
    killed = sum(1 for v in kill_matrix.values() if v)
    killer_tests = {t for v in kill_matrix.values() for t in v if not t.startswith("<exit:")}
    all_tests = sorted(set(base_nodeids) | killer_tests)
    dom_info = compute_marginal_values_and_dominated(kill_matrix, all_tests, p0_pinned=p0_pinned, sole_contract_tests=sole_contract_tests)
    total = len(kill_matrix)
    status = _resolve_kill_matrix_status(budget_exhausted, len(mut_pairs), total)
    kill_rate = round(killed / total, 4) if total > 0 else 0.0
    payload: Dict[str, Any] = {
        "status": status, "grid_id": grid_id, "baseline_passed": True,
        "mutants_total": total, "mutants_killed": killed, "kill_rate": kill_rate,
        "budget_exhausted": budget_exhausted, "kill_matrix": kill_matrix, **dom_info,
        "elapsed_sec": round(time.perf_counter() - t0, 4),
    }
    return _sign_kill_matrix_payload(payload, stg_dir, ws_root, clean_lane)


def _eval_base(pool: SharedBaseNVMeWorkerPool, test_targets: Sequence[str], timeout_sec: float) -> Tuple[int, Tuple[str, ...], float]:
    with pool._checkout_slot("base_km") as (slot, run_bt):
        return _run_pytest_kill_matrix(slot.workspace_dir, test_targets, run_bt, timeout_sec, collect_all=True)
