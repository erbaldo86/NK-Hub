#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bridge Pytest e motore SSOT SBFL (Ochiai, Tarantula, DStar, Tri-Pass) per NK Hub Generation 1.0.0-Generation.
Modulo: scripts/sbfl_pytest_bridge.py.
@domain_id: DOM-04
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

__nk_domain__: str = "DOM-04"
__nk_role__: str = "facade"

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

init_nk_facade(__file__, pkg="sbfl_pytest_bridge")

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "SBFL_MAX_TOKEN_BUDGET": ("_internal.sbfl_pytest_bridge.models", "SBFL_MAX_TOKEN_BUDGET"),
    "estimate_token_count": ("_internal.sbfl_pytest_bridge.models", "estimate_token_count"),
    "is_monitoring_conflict_active": ("_internal.sbfl_pytest_bridge.models", "is_monitoring_conflict_active"),
    "collect_statements_with_monitoring": ("_internal.sbfl_pytest_bridge.models", "collect_statements_with_monitoring"),
    "compute_ochiai": ("_internal.sbfl_pytest_bridge.models", "compute_ochiai"),
    "SpectrumCounts": ("_internal.sbfl_pytest_bridge.models", "SpectrumCounts"),
    "CoverageRecord": ("_internal.sbfl_pytest_bridge.models", "CoverageRecord"),
    "SBFLScore": ("_internal.sbfl_pytest_bridge.models", "SBFLScore"),
    "SBFLLocation": ("_internal.sbfl_pytest_bridge.models", "SBFLLocation"),
    "TriPassFilterResult": ("_internal.sbfl_pytest_bridge.models", "TriPassFilterResult"),
    "PytestRunSummary": ("_internal.sbfl_pytest_bridge.models", "PytestRunSummary"),
    "OchiaiBridgeLocation": ("_internal.sbfl_pytest_bridge.models", "OchiaiBridgeLocation"),
    "calculate_ochiai": ("_internal.sbfl_pytest_bridge.models", "calculate_ochiai"),
    "calculate_tarantula": ("_internal.sbfl_pytest_bridge.models", "calculate_tarantula"),
    "calculate_dstar": ("_internal.sbfl_pytest_bridge.models", "calculate_dstar"),
    "calibrate_coincidental_correctness": ("_internal.sbfl_pytest_bridge.models", "calibrate_coincidental_correctness"),
    "tri_pass_voting_filter": ("_internal.sbfl_pytest_bridge.models", "tri_pass_voting_filter"),
    "CoverageMatrix": ("_internal.sbfl_pytest_bridge.matrix_engine", "CoverageMatrix"),
    "SBFLEngine": ("_internal.sbfl_pytest_bridge.matrix_engine", "SBFLEngine"),
    "OchiaiDiagnosticPayload": ("_internal.sbfl_pytest_bridge.matrix_engine", "OchiaiDiagnosticPayload"),
    "SBFLPytestBridge": ("_internal.sbfl_pytest_bridge.bridge_core", "SBFLPytestBridge"),
    "safe_subprocess_run": ("_internal.sbfl_pytest_bridge.bridge_core", "safe_subprocess_run"),
    "_build_cli_parser": ("_internal.sbfl_pytest_bridge.runner_and_cli", "_build_cli_parser"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main(argv: Optional[Sequence[str]] = None) -> int:
    return importlib.import_module("_internal.sbfl_pytest_bridge.runner_and_cli").main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
