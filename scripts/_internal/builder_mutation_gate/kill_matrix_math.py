# [ROLE]: JUnit kill-matrix parsing, marginal value U(t|G) dominance math, and grid governor.
"""Parsing JUnit XML, calcolo valore marginale U(t|G), dominanza e governatore 3-Zone Grid-7."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.command_ledger import sign_report_payload
from _internal.nk_common.io import compute_staging_manifest_sha256

from _internal.builder_mutation_gate import _prepare_target_source, _run_sandbox_pytest_cmd

from .audit_mode import SharedBaseNVMeWorkerPool
from .mutant_ast_gen import MutantSpec, generate_audit_mutants


def _format_nodeid_from_tc(tc: ET.Element) -> str:
    cls_n, name, file_attr = (
        tc.attrib.get("classname", ""),
        tc.attrib.get("name", ""),
        tc.attrib.get("file", "").replace("\\", "/"),
    )
    if file_attr and name:
        parts = [p for p in cls_n.split(".") if p]
        cls_seg = parts[-1] if parts and parts[-1][:1].isupper() else ""
        return f"{file_attr}::{cls_seg}::{name}" if cls_seg else f"{file_attr}::{name}"
    if not cls_n:
        return name
    parts = cls_n.split(".")
    return (
        f"{'/'.join(parts[:-1])}.py::{parts[-1]}::{name}"
        if (len(parts) > 1 and parts[-1][:1].isupper())
        else f"{'/'.join(parts)}.py::{name}"
    )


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
        if (
            (tc.find("failure") is not None or tc.find("error") is not None)
            and (nid := _format_nodeid_from_tc(tc))
            and nid not in killed
        ):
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


def _run_pytest_kill_matrix(
    sandbox_dir: Path,
    test_targets: Sequence[str],
    basetemp_dir: Path,
    timeout_sec: float,
    *,
    collect_all: bool = False,
) -> Tuple[int, Tuple[str, ...], float]:
    """Esegue pytest SENZA -x su NVMe con JUnit XML per raccogliere tutti i test killer o totali."""
    junit_path = basetemp_dir / "junit_km.xml"
    rc, elapsed = _run_sandbox_pytest_cmd(
        sandbox_dir,
        test_targets,
        basetemp_dir,
        timeout_sec,
        ("-q", f"--junitxml={junit_path.as_posix()}"),
    )
    return (
        (rc, extract_all_nodeids_from_junit(junit_path), elapsed)
        if (rc == 0 and collect_all)
        else (rc, extract_killing_nodeids_from_junit(junit_path), elapsed)
    )


def _scope_mutant_id(rel_target: str, mutant_id: str) -> str:
    norm_rel = str(rel_target).replace("\\", "/").strip()
    return mutant_id if "::" in mutant_id or not norm_rel else f"{norm_rel}::{mutant_id}"


def _add_killer_entries(
    test_to_muts: Dict[str, Set[str]], mid: str, killers: Sequence[str]
) -> None:
    for t in killers:
        t_str = str(t)
        if not t_str.startswith("<exit:"):
            test_to_muts.setdefault(t_str, set()).add(mid)


def _index_kills_by_test(
    kill_matrix: Dict[str, Sequence[str]], all_tests: Sequence[str]
) -> Dict[str, Set[str]]:
    test_to_muts: Dict[str, Set[str]] = {
        str(t): set() for t in all_tests if not str(t).startswith("<exit:")
    }
    for mid, killers in kill_matrix.items():
        _add_killer_entries(test_to_muts, str(mid), killers)
    return test_to_muts


def _is_test_dominated(
    tid: str,
    t_muts: Set[str],
    unique_muts: Set[str],
    test_to_muts: Dict[str, Set[str]],
    ordered: Sequence[str],
    dominated: List[str],
    protected: Set[str],
) -> bool:
    if tid in protected:
        return False
    return (
        True
        if not t_muts
        else (
            not unique_muts
            and any(
                t_muts.issubset(test_to_muts[o]) for o in ordered if o != tid and o not in dominated
            )
        )
    )


def _greedy_dominated_nodeids(
    test_to_muts: Dict[str, Set[str]], ordered: Sequence[str], protected: Set[str]
) -> List[str]:
    dominated: List[str] = []
    prune_order = sorted(
        ordered, key=lambda tid: (len(test_to_muts[tid]), 0 if tid in protected else 1, tid)
    )
    for tid in prune_order:
        if _is_test_dominated(
            tid, test_to_muts[tid], set(), test_to_muts, ordered, dominated, protected
        ):
            dominated.append(tid)
    return sorted(dominated)


def compute_marginal_values_and_dominated(
    kill_matrix: Dict[str, Sequence[str]],
    all_tests: Sequence[str],
    *,
    p0_pinned: Optional[Iterable[str]] = None,
    sole_contract_tests: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Calcola U(t|G), kill-set per test e i nodeid dominati (escludendo P0 e sole-contract)."""
    protected, test_to_muts = (
        (set(p0_pinned or ()) | set(sole_contract_tests or ())),
        _index_kills_by_test(kill_matrix, all_tests),
    )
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
    return {
        "marginal_values": marginal,
        "test_kill_counts": {k: len(v) for k, v in sorted(test_to_muts.items())},
        "dominated_nodeids": dominated,
        "protected_nodeids": sorted(protected & set(ordered)),
    }


def _collect_mutants_for_targets(
    ws_root: Path, stg_dir: Path, target_files: Sequence[str], max_mutants_per_file: int
) -> List[Tuple[str, MutantSpec]]:
    collected: List[Tuple[str, MutantSpec]] = []
    for raw_t in target_files:
        rel_t, _pre, post_code, err_rep = _prepare_target_source(
            ws_root, stg_dir, str(raw_t), 0.0, time.perf_counter()
        )
        if err_rep is None and rel_t is not None and post_code is not None:
            collected.extend(
                (rel_t, mut)
                for mut in generate_audit_mutants(
                    rel_t, post_code, max_audit_mutants=max_mutants_per_file
                )
            )
    return collected


def _record_mutant_outcome(
    kill_matrix: Dict[str, List[str]], mid: str, killer_ids: Tuple[str, ...], rc: int
) -> None:
    kill_matrix[mid] = list(killer_ids) if killer_ids else ([f"<exit:{rc}>"] if rc == 1 else [])


def _resolve_kill_matrix_status(budget_exhausted: bool, planned_count: int, total: int) -> str:
    return (
        "FAIL"
        if (budget_exhausted or (planned_count > 0 and total < planned_count))
        else ("UNMEASURED" if total == 0 else "PASS")
    )


def _sign_kill_matrix_payload(
    payload: Dict[str, Any], stg_dir: Path, ws_root: Path, clean_lane: Optional[str]
) -> Dict[str, Any]:
    stg_sha = (
        compute_staging_manifest_sha256(
            stg_dir, exclude_lanes=(clean_lane is None and stg_dir.name == ".staging")
        )
        if stg_dir.is_dir()
        else ""
    )
    return sign_report_payload("mut", payload, ws_root, stg_sha)


def _eval_base(
    pool: SharedBaseNVMeWorkerPool, test_targets: Sequence[str], timeout_sec: float
) -> Tuple[int, Tuple[str, ...], float]:
    with pool._checkout_slot("base_km") as (slot, run_bt):
        return _run_pytest_kill_matrix(
            slot.workspace_dir, test_targets, run_bt, timeout_sec, collect_all=True
        )


def _has_grid_cap_violation(violations: Sequence[str], target_grids: Sequence[str]) -> bool:
    for v in violations:
        text = str(v)
        if any(
            text.startswith((f"GRID_CAP_EXCEEDED:{gid}:", f"GRID_TIER_CAP_EXCEEDED:{gid}:"))
            for gid in target_grids
        ):
            return True
    return False


def select_test_portfolio_action(
    grid_id: str,
    tests_count: int,
    contracts_count: int,
    *,
    cap_per_grid: Optional[int] = None,
    green_max: int = 90,
    amber_t4_trigger: int = 105,
    red_audit_trigger: int = 120,
    max_rho: float = 3.0,
) -> Dict[str, Any]:
    """Governatore deterministico 3-Zone e vincolo rho_g <= max_rho
    per O3 TEST_PORTFOLIO_OPTIMIZE."""
    n, c = max(0, int(tests_count)), max(0, int(contracts_count))
    rho = round((float(n) / float(c)) if c > 0 else (float("inf") if n > 0 else 0.0), 4)
    rho_exceeded = rho > float(max_rho)
    cap_hit = cap_per_grid is not None and n >= cap_per_grid
    if n >= red_audit_trigger or cap_hit or rho_exceeded:
        zone, sub_op = "RED", "O3c_SET_COVER_COMPACT"
    elif n > green_max:
        zone, sub_op = (
            "AMBER",
            ("O3b_REPLACE_DOMINATED" if n < amber_t4_trigger else "O3c_SET_COVER_COMPACT"),
        )
    else:
        zone, sub_op = "GREEN", "O3a_STRENGTHEN"
    return {
        "grid_id": str(grid_id),
        "operator": "TEST_PORTFOLIO_OPTIMIZE",
        "sub_operator": sub_op,
        "zone": zone,
        "tests_count": n,
        "contracts_count": c,
        "rho_g": rho,
        "rho_exceeded": rho_exceeded,
        "cap_blocked": bool(cap_hit or rho_exceeded),
        "t4_set_cover_recommended": bool(n >= amber_t4_trigger or rho_exceeded),
    }


def _evaluate_grid_rows(
    ws_root: Path, lane_id: Optional[str], grid_filter: Optional[str]
) -> Dict[str, Any]:
    from _internal.nk_common.grid_tia import audit_grid_caps, load_grid_manifest
    from schemas.test_grid_contracts import CANONICAL_GRID_IDS

    manifest, cap_rep = (
        load_grid_manifest(ws_root, lane_id=lane_id),
        audit_grid_caps(ws_root, lane_id=lane_id),
    )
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
            gid,
            cap_rep.per_grid_counts.get(gid, 0),
            contracts_per_grid.get(gid, 0),
            cap_per_grid=spec.cap_per_grid,
            green_max=gov.green_max,
            amber_t4_trigger=gov.amber_t4_trigger,
            red_audit_trigger=gov.red_audit_trigger,
            max_rho=gov.max_rho_per_contract,
        )
        act["test_files"] = [*spec.fast_files, *spec.integration_files, *spec.stress_files]
        any_blocked = any_blocked or bool(act["cap_blocked"])
        rows.append(act)
    return {
        "status": "FAIL" if any_blocked else "PASS",
        "passed": not any_blocked,
        "proposal_only": True,
        "total_tests": cap_rep.total_tests,
        "p0_count": cap_rep.p0_count,
        "contracts_covered": cap_rep.contracts_covered,
        "contracts_total": cap_rep.contracts_total,
        "cap_violations": list(cap_rep.violations),
        "grids": rows,
    }


__all__ = [
    "_add_killer_entries",
    "_collect_mutants_for_targets",
    "_eval_base",
    "_evaluate_grid_rows",
    "_format_nodeid_from_tc",
    "_greedy_dominated_nodeids",
    "_has_grid_cap_violation",
    "_index_kills_by_test",
    "_is_test_dominated",
    "_parse_junit_root",
    "_record_mutant_outcome",
    "_resolve_kill_matrix_status",
    "_run_pytest_kill_matrix",
    "_scope_mutant_id",
    "_sign_kill_matrix_payload",
    "compute_marginal_values_and_dominated",
    "extract_all_nodeids_from_junit",
    "extract_killing_nodeids_from_junit",
    "select_test_portfolio_action",
]
