#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestore del Ratchet di qualita per NK Hub Generation 1.0.0-Generation (Schema v2).
Modulo: scripts/quality_baseline_manager.py.
@domain_id: DOM-05
Applica [RULE-01.10] con soglia MIN_GOLDEN_TESTS_FLOOR = 93, 12 REQUIRED_RATCHET_KEYS e verifica oracle_lock.json.
"""

from __future__ import annotations

import importlib
import os as _os
import sys
from typing import Any, Dict, List, Tuple

__nk_domain__: str = "DOM-05"
__nk_role__: str = "facade"
__nk_facade__: str = "quality_baseline_manager"

_CLI_FLAGS: Tuple[str, ...] = (
    "--allow-ratchet-down",
    "--check",
    "--check-only",
    "--expected-baseline-sha256",
    "--file",
    "--governance-token",
    "--json",
    "--lane-id",
    "--live",
    "--metrics",
    "--no-coverage",
    "--out-report",
    "--overlay-staging",
    "--reason",
    "--recalibrate",
    "--target-tests",
    "--update",
    "--with-coverage",
)

_SCRIPT_DIR = _os.path.dirname(_os.path.realpath(__file__))
_PARENT_DIR = _os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = _os.path.dirname(_PARENT_DIR)
_GREAT_DIR = _os.path.dirname(_GRAND_DIR)
if _os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = _os.path.join(_GRAND_DIR, "scripts")
elif _os.path.basename(_GRAND_DIR) == "lanes" and _os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = _os.path.join(_os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and _os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = _os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = _os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and _os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if _os.path.normcase(p) != _os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import init_nk_facade, make_lazy_getattr  # noqa: E402

init_nk_facade(__file__, pkg="quality_baseline_manager")

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "_scripts_dir": ("_internal.quality_baseline_manager.constants", "_scripts_dir"),
    "BASELINE_FILENAME": ("_internal.quality_baseline_manager.constants", "BASELINE_FILENAME"),
    "BASELINE_SCHEMA_VERSION": ("_internal.quality_baseline_manager.constants", "BASELINE_SCHEMA_VERSION"),
    "DEFAULT_BASELINE_VERSION": ("_internal.quality_baseline_manager.constants", "DEFAULT_BASELINE_VERSION"),
    "SCHEMA_VERSION_V2": ("_internal.quality_baseline_manager.constants", "SCHEMA_VERSION_V2"),
    "MIN_GOLDEN_TESTS_FLOOR": ("_internal.quality_baseline_manager.constants", "MIN_GOLDEN_TESTS_FLOOR"),
    "CONSTITUTIONAL_GOLDEN_FLOOR": ("_internal.quality_baseline_manager.constants", "CONSTITUTIONAL_GOLDEN_FLOOR"),
    "MAX_PYTEST_DURATION_CEIL": ("_internal.quality_baseline_manager.constants", "MAX_PYTEST_DURATION_CEIL"),
    "MAX_PYTEST_FAST_DURATION_CEIL": ("_internal.quality_baseline_manager.constants", "MAX_PYTEST_FAST_DURATION_CEIL"),
    "REQUIRED_RATCHET_KEYS": ("_internal.quality_baseline_manager.constants", "REQUIRED_RATCHET_KEYS"),
    "SCHEMA_V2_LIVE_KEYS": ("_internal.quality_baseline_manager.constants", "SCHEMA_V2_LIVE_KEYS"),
    "PHANTOM_V1_METRIC_KEYS": ("_internal.quality_baseline_manager.constants", "PHANTOM_V1_METRIC_KEYS"),
    "RECALIBRATED_COUNT_KEYS": ("_internal.quality_baseline_manager.constants", "RECALIBRATED_COUNT_KEYS"),
    "LOWER_IS_BETTER_KEYS": ("_internal.quality_baseline_manager.constants", "LOWER_IS_BETTER_KEYS"),
    "load_baseline": ("_internal.quality_baseline_manager.constants", "load_baseline"),
    "create_default_baseline": ("_internal.quality_baseline_manager.constants", "create_default_baseline"),
    "extract_baseline_metrics_v1_fallback": ("_internal.quality_baseline_manager.constants", "extract_baseline_metrics_v1_fallback"),
    "_atomic_write_baseline": ("_internal.quality_baseline_manager.constants", "_atomic_write_baseline"),
    "_extract_numeric_metric": ("_internal.quality_baseline_manager.constants", "_extract_numeric_metric"),
    "_resolve_workspace_root_from_baseline": ("_internal.quality_baseline_manager.constants", "_resolve_workspace_root_from_baseline"),
    "_resolve_default_baseline_path": ("_internal.quality_baseline_manager.constants", "_resolve_default_baseline_path"),
    "_is_hex_sha256": ("_internal.quality_baseline_manager.constants", "_is_hex_sha256"),
    "_verify_oracle_lock_coherence": ("_internal.quality_baseline_manager.constants", "_verify_oracle_lock_coherence"),
    "_count_live_skills_overlay": ("_internal.quality_baseline_manager.benchmark_runner", "_count_live_skills_overlay"),
    "_extract_coverage_totals": ("_internal.quality_baseline_manager.benchmark_runner", "_extract_coverage_totals"),
    "measure_live_pytest_metrics": ("_internal.quality_baseline_manager.benchmark_runner", "measure_live_pytest_metrics"),
    "subprocess": ("_internal.quality_baseline_manager.benchmark_runner", "subprocess"),
    "shutil": ("_internal.quality_baseline_manager.benchmark_runner", "shutil"),
    "os": ("_internal.quality_baseline_manager.benchmark_runner", "os"),
    "time": ("_internal.quality_baseline_manager.benchmark_runner", "time"),
    "_evaluate_baseline_compliance": ("_internal.quality_baseline_manager.ratchet_core", "_evaluate_baseline_compliance"),
    "check_baseline_compliance": ("_internal.quality_baseline_manager.ratchet_core", "check_baseline_compliance"),
    "_validate_legitimate_update_gate": ("_internal.quality_baseline_manager.ratchet_core", "_validate_legitimate_update_gate"),
    "update_baseline_metrics": ("_internal.quality_baseline_manager.ratchet_core", "update_baseline_metrics"),
    "recalibrate_baseline": ("_internal.quality_baseline_manager.ratchet_core", "recalibrate_baseline"),
    "_build_cli_parser": ("_internal.quality_baseline_manager.cli", "_build_cli_parser"),
    "atomic_write_json": ("_internal.nk_common.io", "atomic_write_json"),
    "load_registry_manifest": ("_internal.nk_common.catalog", "load_registry_manifest"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli esportati da _internal.quality_baseline_manager."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    """Elenca i simboli pubblici ed esportati pigramente dalla facciata."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main() -> int:
    """Punto di ingresso CLI per il gestore del Ratchet di qualita."""
    init_nk_facade(__file__, pkg="quality_baseline_manager")
    return importlib.import_module("_internal.quality_baseline_manager.cli").main()


if __name__ == "__main__":
    sys.exit(main())
