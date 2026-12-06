#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pipeline universale di auto-riparazione per NK Hub Generation 1.0.0-Generation.
Modulo: scripts/auto_heal_pipeline.py.
@domain_id: DOM-03
Centralizza snapshot binari puri, loop SBFL, KarpathySlicer, Strict Monotonic Fitness Gate e telemetria RSI.
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Tuple

__nk_domain__: str = "DOM-03"
__nk_role__: str = "facade"
__nk_facade__: str = "auto_heal_pipeline"

_CLI_FLAGS: Tuple[str, ...] = (
    "--cwd",
    "--diagnose-slice",
    "--fail-on-empty-staging",
    "--json",
    "--lane-id",
    "--max-cycles",
    "--stage-dir",
    "--target-file",
    "--test-cmd",
)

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

init_nk_facade(__file__, pkg="auto_heal_pipeline")

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "_scripts_dir": ("_internal.auto_heal_pipeline.models_and_slice", "_scripts_dir"),
    "_root_dir": ("_internal.auto_heal_pipeline.models_and_slice", "_root_dir"),
    "_LAZY_LOAD_LOCK": ("_internal.auto_heal_pipeline.models_and_slice", "_LAZY_LOAD_LOCK"),
    "_UNSET": ("_internal.auto_heal_pipeline.models_and_slice", "_UNSET"),
    "MAX_HEALING_CYCLES": ("_internal.auto_heal_pipeline.models_and_slice", "MAX_HEALING_CYCLES"),
    "OchiaiBridgeLocation": ("_internal.auto_heal_pipeline.models_and_slice", "OchiaiBridgeLocation"),
    "SBFLPytestBridge": ("_internal.auto_heal_pipeline.models_and_slice", "SBFLPytestBridge"),
    "RSIConvergenceEngine": ("_internal.auto_heal_pipeline.models_and_slice", "RSIConvergenceEngine"),
    "RSIDefectVector": ("_internal.auto_heal_pipeline.models_and_slice", "RSIDefectVector"),
    "RSIIterationRecord": ("_internal.auto_heal_pipeline.models_and_slice", "RSIIterationRecord"),
    "compute_delta": ("_internal.auto_heal_pipeline.models_and_slice", "compute_delta"),
    "compute_fitness": ("_internal.auto_heal_pipeline.models_and_slice", "compute_fitness"),
    "ASTGuardValidator": ("_internal.auto_heal_pipeline.models_and_slice", "ASTGuardValidator"),
    "_pin_staging_sys_path": ("_internal.auto_heal_pipeline.models_and_slice", "_pin_staging_sys_path"),
    "_ensure_sbfl_bridge_loaded": ("_internal.auto_heal_pipeline.models_and_slice", "_ensure_sbfl_bridge_loaded"),
    "_ensure_rsi_loaded": ("_internal.auto_heal_pipeline.models_and_slice", "_ensure_rsi_loaded"),
    "_ensure_ast_guard_loaded": ("_internal.auto_heal_pipeline.models_and_slice", "_ensure_ast_guard_loaded"),
    "CodeSlice": ("_internal.auto_heal_pipeline.models_and_slice", "CodeSlice"),
    "DiagnoseSliceReport": ("_internal.auto_heal_pipeline.models_and_slice", "DiagnoseSliceReport"),
    "trim_code_slice_tokens": ("_internal.auto_heal_pipeline.models_and_slice", "trim_code_slice_tokens"),
    "HealingCycleLog": ("_internal.auto_heal_pipeline.models_and_slice", "HealingCycleLog"),
    "HealingResult": ("_internal.auto_heal_pipeline.models_and_slice", "HealingResult"),
    "AutoHealSessionReport": ("_internal.auto_heal_pipeline.models_and_slice", "AutoHealSessionReport"),
    "KarpathySlicer": ("_internal.auto_heal_pipeline.models_and_slice", "KarpathySlicer"),
    "classify_failure": ("_internal.auto_heal_pipeline.models_and_slice", "classify_failure"),
    "normalize_test_command": ("_internal.auto_heal_pipeline.models_and_slice", "normalize_test_command"),
    "FitnessVerdict": ("_internal.auto_heal_pipeline.runner", "FitnessVerdict"),
    "HealingSnapshotManager": ("_internal.auto_heal_pipeline.runner", "HealingSnapshotManager"),
    "_build_defect_vector": ("_internal.auto_heal_pipeline.runner", "_build_defect_vector"),
    "_compute_rsi_metrics": ("_internal.auto_heal_pipeline.runner", "_compute_rsi_metrics"),
    "AutoHealPipeline": ("_internal.auto_heal_pipeline.runner", "AutoHealPipeline"),
    "_build_cli_parser": ("_internal.auto_heal_pipeline.cli", "_build_cli_parser"),
    "reconfigure_streams": ("_internal.nk_common.paths", "reconfigure_streams"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli esportati da _internal.auto_heal_pipeline."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    """Elenca i simboli pubblici ed esportati pigramente dalla facciata."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main() -> int:
    """Punto di ingresso CLI per la pipeline di auto-riparazione."""
    init_nk_facade(__file__, pkg="auto_heal_pipeline")
    return importlib.import_module("_internal.auto_heal_pipeline.cli").main()


if __name__ == "__main__":
    sys.exit(main())
