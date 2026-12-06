#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sentinella del contesto e motore anti-saturazione per NK Hub Generation 1.0.0-Generation.
Modulo: nk_context_sentry.py.
@domain_id: DOM-05
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Optional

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

init_nk_facade(__file__, pkg="nk_context_sentry")

_DYNAMIC_THRESHOLD_ATTRS = frozenset({
    "_THRESHOLDS_DATA",
    "_PROFILES_DATA",
    "_STD_CS",
    "_CARB_CS",
    "_GEN_CS",
    "_NEON_CS",
    "_PRO_CS",
    "_FLASH_CS",
})

_LAZY_EXPORT_MAP: Dict[str, tuple[str, str]] = {
    "NKContextSentry": ("_internal.nk_context_sentry.cli", "NKContextSentry"),
    "SWARM_MSG_MSS_CAP": ("_internal.nk_context_sentry.thresholds_proxy", "SWARM_MSG_MSS_CAP"),
    "SWARM_MSG_HARD_CAP": ("_internal.nk_context_sentry.thresholds_proxy", "SWARM_MSG_HARD_CAP"),
    "STANDARD_GREEN_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "STANDARD_GREEN_STEP_THRESHOLD"),
    "STANDARD_RED_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "STANDARD_RED_STEP_THRESHOLD"),
    "STANDARD_GREEN_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "STANDARD_GREEN_TOKEN_THRESHOLD"),
    "STANDARD_RED_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "STANDARD_RED_TOKEN_THRESHOLD"),
    "GENERATION_GREEN_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "GENERATION_GREEN_STEP_THRESHOLD"),
    "GENERATION_RED_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "GENERATION_RED_STEP_THRESHOLD"),
    "GENERATION_GREEN_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "GENERATION_GREEN_TOKEN_THRESHOLD"),
    "GENERATION_RED_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "GENERATION_RED_TOKEN_THRESHOLD"),
    "GENERATION_ACTUAL_WARN_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "GENERATION_ACTUAL_WARN_TOKENS"),
    "GENERATION_ACTUAL_RED_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "GENERATION_ACTUAL_RED_TOKENS"),
    "CARBON_GREEN_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "CARBON_GREEN_STEP_THRESHOLD"),
    "CARBON_RED_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "CARBON_RED_STEP_THRESHOLD"),
    "CARBON_GREEN_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "CARBON_GREEN_TOKEN_THRESHOLD"),
    "CARBON_RED_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "CARBON_RED_TOKEN_THRESHOLD"),
    "CARBON_ACTUAL_WARN_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "CARBON_ACTUAL_WARN_TOKENS"),
    "CARBON_ACTUAL_RED_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "CARBON_ACTUAL_RED_TOKENS"),
    "NEON_GREEN_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "NEON_GREEN_STEP_THRESHOLD"),
    "NEON_RED_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "NEON_RED_STEP_THRESHOLD"),
    "NEON_GREEN_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "NEON_GREEN_TOKEN_THRESHOLD"),
    "NEON_RED_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "NEON_RED_TOKEN_THRESHOLD"),
    "NEON_ACTUAL_WARN_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "NEON_ACTUAL_WARN_TOKENS"),
    "NEON_ACTUAL_RED_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "NEON_ACTUAL_RED_TOKENS"),
    "PRO_GREEN_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "PRO_GREEN_STEP_THRESHOLD"),
    "PRO_RED_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "PRO_RED_STEP_THRESHOLD"),
    "PRO_GREEN_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "PRO_GREEN_TOKEN_THRESHOLD"),
    "PRO_RED_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "PRO_RED_TOKEN_THRESHOLD"),
    "PRO_ACTUAL_WARN_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "PRO_ACTUAL_WARN_TOKENS"),
    "PRO_ACTUAL_RED_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "PRO_ACTUAL_RED_TOKENS"),
    "FLASH_GREEN_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "FLASH_GREEN_STEP_THRESHOLD"),
    "FLASH_RED_STEP_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "FLASH_RED_STEP_THRESHOLD"),
    "FLASH_GREEN_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "FLASH_GREEN_TOKEN_THRESHOLD"),
    "FLASH_RED_TOKEN_THRESHOLD": ("_internal.nk_context_sentry.thresholds_proxy", "FLASH_RED_TOKEN_THRESHOLD"),
    "FLASH_ACTUAL_WARN_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "FLASH_ACTUAL_WARN_TOKENS"),
    "FLASH_ACTUAL_RED_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "FLASH_ACTUAL_RED_TOKENS"),
    "ARGON_ACTUAL_WARN_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "ARGON_ACTUAL_WARN_TOKENS"),
    "ARGON_ACTUAL_RED_TOKENS": ("_internal.nk_context_sentry.thresholds_proxy", "ARGON_ACTUAL_RED_TOKENS"),
    "PLATFORM_COMPACTION_TOKEN_LIMIT": ("_internal.nk_context_sentry.thresholds_proxy", "PLATFORM_COMPACTION_TOKEN_LIMIT"),
    "COMPACTION_SUMMARY_MARKER": ("_internal.nk_context_sentry.thresholds_proxy", "COMPACTION_SUMMARY_MARKER"),
    "HIGH_CAPACITY_PROFILES": ("_internal.nk_context_sentry.thresholds_proxy", "HIGH_CAPACITY_PROFILES"),
    "CONTEXT_BACKSCAN_CHUNK_BYTES": ("_internal.nk_context_sentry.thresholds_proxy", "CONTEXT_BACKSCAN_CHUNK_BYTES"),
    "CONTEXT_MAX_SCAN_BYTES": ("_internal.nk_context_sentry.thresholds_proxy", "CONTEXT_MAX_SCAN_BYTES"),
    "_UNTRUSTED_COMPACTION_SOURCES": ("_internal.nk_context_sentry.thresholds_proxy", "_UNTRUSTED_COMPACTION_SOURCES"),
    "_UNTRUSTED_COMPACTION_TYPES": ("_internal.nk_context_sentry.thresholds_proxy", "_UNTRUSTED_COMPACTION_TYPES"),
    "_get_thresholds_data": ("_internal.nk_context_sentry.thresholds_proxy", "_get_thresholds_data"),
    "_contains_compaction_marker": ("_internal.nk_context_sentry.thresholds_proxy", "_contains_compaction_marker"),
    "load_saturation_thresholds": ("_internal.nk_context_sentry.thresholds_proxy", "load_saturation_thresholds"),
    "_safe_pos_int": ("_internal.nk_context_sentry.thresholds_proxy", "_safe_pos_int"),
    "reconfigure_streams": ("_internal.nk_context_sentry.thresholds_proxy", "reconfigure_streams"),
    "_workspace_root": ("_internal.nk_context_sentry.thresholds_proxy", "_workspace_root"),
    "locate_transcript": ("_internal.nk_transcript_tools.locate_and_compliance", "locate_transcript"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente soglie e simboli del pacchetto _internal/nk_context_sentry."""
    if name in _DYNAMIC_THRESHOLD_ATTRS:
        return importlib.import_module("_internal.nk_context_sentry.thresholds_proxy").get_lazy_threshold_attr(name)
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP) | _DYNAMIC_THRESHOLD_ATTRS)


def main(argv: Optional[List[str]] = None) -> int:
    """Punto di ingresso CLI delegato a _internal.nk_context_sentry.cli."""
    return importlib.import_module("_internal.nk_context_sentry.cli").main(argv)


if __name__ == "__main__":
    sys.exit(main())
