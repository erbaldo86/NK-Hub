#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestore canonico di snapshot binari di staging e rollback transazionale in NK Hub Generation 1.0.0-Generation.
Modulo: scripts/healing_snapshot_rollback.py.
@domain_id: DOM-03
"""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from typing import Any, Dict, List, Tuple

__nk_domain__: str = "DOM-03"
__nk_role__: str = "facade"
__nk_facade__: str = "healing_snapshot_rollback"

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

from _internal.nk_common.facade_boot import init_nk_facade, make_lazy_getattr  # noqa: E402

init_nk_facade(__file__, pkg="healing_snapshot_rollback")


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI senza importare Pydantic su --help."""
    parser = argparse.ArgumentParser(description="NK Hub Generation Staging Snapshot & Rollback Engine")
    parser.add_argument("--create", nargs="+", help="Crea lo snapshot dei file specificati")
    parser.add_argument("--rollback", type=str, help="Ripristina lo snapshot con l'ID specificato")
    parser.add_argument("--cleanup", action="store_true", help="Rimuove gli snapshot della lane o snapshot_id")
    parser.add_argument("--lane-id", type=str, default=None, help="ID lane isolata in TEMP/nk_heal_snapshots/lanes/<id>")
    parser.add_argument("--snapshot-id", type=str, default=None, help="Singolo snapshot ID da rimuovere con --cleanup")
    return parser


_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "_MANIFEST_LOCK": ("_internal.healing_snapshot_rollback.models_and_io", "_MANIFEST_LOCK"),
    "_scripts_dir": ("_internal.healing_snapshot_rollback.models_and_io", "_scripts_dir"),
    "_root_dir": ("_internal.healing_snapshot_rollback.models_and_io", "_root_dir"),
    "FitnessVerdict": ("_internal.healing_snapshot_rollback.models_and_io", "FitnessVerdict"),
    "FitnessReport": ("_internal.healing_snapshot_rollback.models_and_io", "FitnessReport"),
    "FileSnapshot": ("_internal.healing_snapshot_rollback.models_and_io", "FileSnapshot"),
    "SnapshotBundle": ("_internal.healing_snapshot_rollback.models_and_io", "SnapshotBundle"),
    "_atomic_write_bytes": ("_internal.healing_snapshot_rollback.models_and_io", "_atomic_write_bytes"),
    "_atomic_write_text": ("_internal.healing_snapshot_rollback.models_and_io", "_atomic_write_text"),
    "HealingSnapshotManager": ("_internal.healing_snapshot_rollback.manager_and_cli", "HealingSnapshotManager"),
    "atomic_write_bytes": ("_internal.nk_common.io", "atomic_write_bytes"),
    "atomic_write_text": ("_internal.nk_common.io", "atomic_write_text"),
    "reconfigure_streams": ("_internal.nk_common.paths", "reconfigure_streams"),
}

__all__ = [
    "_MANIFEST_LOCK", "FitnessVerdict", "FitnessReport", "FileSnapshot", "SnapshotBundle",
    "HealingSnapshotManager", "_atomic_write_bytes", "_atomic_write_text", "main",
]

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main() -> int:
    parser = _build_cli_parser()
    args = parser.parse_args()
    if not (args.create or args.rollback or args.cleanup):
        parser.print_help()
        return 0
    init_nk_facade(__file__, pkg="healing_snapshot_rollback")
    return importlib.import_module("_internal.healing_snapshot_rollback.manager_and_cli")._run_cli_args(args)


if __name__ == "__main__":
    sys.exit(main())
