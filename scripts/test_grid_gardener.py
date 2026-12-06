#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Giardiniere deterministico Grid-7: Governatore 3-Zone, rho_g <= 3.0 e Kill-Matrix proposal-only."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if os.path.normcase(p) != os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import init_nk_facade, resolve_facade_workspace_root  # noqa: E402

init_nk_facade(__file__, pkg="test_grid_gardener")

from _internal.builder_mutation_gate.value_matrix import build_grid_kill_matrix  # noqa: E402
from _internal.nk_common.grid_tia import (  # noqa: E402
    _collect_overlay_scripts, audit_grid_caps, load_grid_manifest, map_script_to_grid,
)
from _internal.nk_common.tas_ssot_io import reconfigure_stdio_utf8  # noqa: E402
from _internal.tensor_rsi.cold_warm_bandit import select_test_portfolio_action  # noqa: E402
from schemas.test_grid_contracts import CANONICAL_GRID_IDS  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Grid-7 Portfolio Gardener & 3-Zone Governor (v1.0.0-Generation)")
    p.add_argument("--audit-all-grids", action="store_true", help="Valuta tutte le griglie G0..G6 rispetto a 3-Zone e rho_g")
    p.add_argument("--grid", type=str, default=None, choices=CANONICAL_GRID_IDS, help="Griglia singola da analizzare")
    p.add_argument("--analyze", action="store_true", help="Produce proposte di razionalizzazione (sola lettura/proposta)")
    p.add_argument("--kill-matrix", action="store_true", help="Costruisce Kill-Matrix lazy per --grid senza -x")
    p.add_argument("--lane-id", type=str, default=None, help="ID lane staging isolata")
    p.add_argument("--workspace-root", type=str, default=None, help="Root NK_Hub opzionale")
    p.add_argument("--json", action="store_true", help="Output JSON strict")
    return p


def _has_grid_cap_violation(violations: Sequence[str], target_grids: Sequence[str]) -> bool:
    for v in violations:
        text = str(v)
        for gid in target_grids:
            if text.startswith((f"GRID_CAP_EXCEEDED:{gid}:", f"GRID_TIER_CAP_EXCEEDED:{gid}:")):
                return True
    return False


def _evaluate_grid_rows(ws_root: Path, lane_id: Optional[str], grid_filter: Optional[str]) -> Dict[str, Any]:
    manifest = load_grid_manifest(ws_root, lane_id=lane_id)
    cap_rep = audit_grid_caps(ws_root, lane_id=lane_id)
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
        if act["cap_blocked"]:
            any_blocked = True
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


def _attach_kill_matrix(ws_root: Path, lane_id: Optional[str], grid_id: str, summary: Dict[str, Any]) -> None:
    manifest = load_grid_manifest(ws_root, lane_id=lane_id)
    spec = manifest.grids[grid_id]
    all_scripts = sorted(_collect_overlay_scripts(ws_root, lane_id=lane_id).keys())
    grid_scripts = [s for s in all_scripts if map_script_to_grid(s, manifest) == grid_id]
    grid_tests = [*spec.fast_files, *spec.integration_files]
    km = build_grid_kill_matrix(ws_root, grid_id, grid_scripts, grid_tests, lane_id=lane_id)
    summary["kill_matrix_analysis"] = km


def main(argv: Optional[Sequence[str]] = None) -> int:
    reconfigure_stdio_utf8()
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    ws_root = Path(args.workspace_root).resolve() if args.workspace_root else Path(resolve_facade_workspace_root(__file__)).resolve()
    grid_filter = args.grid if (args.grid and not args.audit_all_grids) else None
    report = _evaluate_grid_rows(ws_root, args.lane_id, grid_filter)
    if args.analyze and args.grid and args.kill_matrix:
        _attach_kill_matrix(ws_root, args.lane_id, args.grid, report)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"[GRID-GARDENER] status={report['status']} total={report['total_tests']} p0={report['p0_count']} grids={len(report['grids'])}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
