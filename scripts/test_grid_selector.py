#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selettore deterministico Grid TIA (T1/T2/T3) e verificatore cap/contratti per NK_Hub."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional, Sequence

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

init_nk_facade(__file__, pkg="test_grid_selector")

from _internal.nk_common.grid_tia import audit_grid_caps, load_grid_manifest as load_manifest, map_script_to_grid, select_grid_targets  # noqa: E402, F401
from _internal.nk_common.lane_paths import resolve_staging_dir, validate_lane_id  # noqa: E402
from _internal.nk_common.tas_ssot_io import reconfigure_stdio_utf8  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Grid TIA Selector & Cap Auditor (v1.0.0-Generation)")
    p.add_argument("--changed", nargs="*", default=[], help="Percorsi modificati relativi al repo")
    p.add_argument("--from-staging", action="store_true", help="Rileva i file modificati in .staging/[lanes/<id>/]")
    p.add_argument("--lane-id", type=str, default=None, help="ID lane staging isolata")
    p.add_argument("--tier", choices=("T1", "T2", "T3"), default="T1", help="Livello esecuzione T1/T2/T3")
    p.add_argument("--include-stress", action="store_true", help="Include test L3 tests/stress/ su T3")
    p.add_argument("--check-caps", action="store_true", help="Verifica cap <= 150/griglia, P0 <= 30, file e contratti")
    p.add_argument("--workspace-root", type=str, default=None, help="Root NK_Hub opzionale")
    p.add_argument("--json", action="store_true", help="Stampa output JSON strict")
    return p


def _is_collectable_staged_file(p: Path, stg_dir: Path, excl_lanes: bool) -> Optional[str]:
    if not p.is_file() or p.name in (".gitkeep", ".deleted_files.json") or "__pycache__" in p.parts:
        return None
    rel = p.relative_to(stg_dir).as_posix()
    return None if (excl_lanes and rel.startswith("lanes/")) else rel


def _collect_staged_changed(ws_root: Path, lane_id: Optional[str]) -> List[str]:
    clean_lane = validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    stg_dir, _ = resolve_staging_dir(ws_root, lane_id=clean_lane)
    if not stg_dir.is_dir():
        return []
    excl_lanes = clean_lane is None and stg_dir.name == ".staging"
    collected = (_is_collectable_staged_file(p, stg_dir, excl_lanes) for p in sorted(stg_dir.rglob("*")))
    return [rel for rel in collected if rel is not None]


def main(argv: Optional[Sequence[str]] = None) -> int:
    reconfigure_stdio_utf8()
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    ws_root = Path(args.workspace_root).resolve() if args.workspace_root else Path(resolve_facade_workspace_root(__file__)).resolve()

    if args.check_caps:
        rep = audit_grid_caps(ws_root, lane_id=args.lane_id)
        if args.json:
            print(rep.model_dump_json(indent=2))
        else:
            print(f"[GRID-CAPS] passed={rep.passed} total={rep.total_tests} p0={rep.p0_count} contracts={rep.contracts_covered}/{rep.contracts_total}")
        return 0 if rep.passed else 1

    changed = list(args.changed)
    if args.from_staging:
        changed.extend(_collect_staged_changed(ws_root, args.lane_id))
    plan = select_grid_targets(ws_root, changed, tier=args.tier, lane_id=args.lane_id, include_stress=bool(args.include_stress))
    if args.json:
        print(plan.model_dump_json(indent=2))
    else:
        print(f"[GRID-TIA] tier={plan.tier} mode={plan.mode} grids={list(plan.impacted_grids)} files={len(plan.target_test_files)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
