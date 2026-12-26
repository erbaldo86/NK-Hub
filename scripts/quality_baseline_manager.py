#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Quality ratchet baseline manager CLI and lazy API facade (Schema v2..v5).
"""
Gestore del Ratchet di qualita per NK Hub Generation 1.0.0-Generation (Schema v2/v3/v4).
Modulo: scripts/quality_baseline_manager.py.
@domain_id: DOM-05
Applica [RULE-01.10] e [RULE-HYBRID-CERT] con verifica oracle_lock.json.
"""

from __future__ import annotations

import importlib
import os as _os
import sys
from typing import Any, Dict, List, Tuple

__nk_domain__: str = "DOM-05"
__nk_role__: str = "facade"
__nk_facade__: str = "quality_baseline_manager"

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
if _PROD_SCRIPTS_DIR and _PROD_SCRIPTS_DIR not in sys.path and _os.path.isdir(_PROD_SCRIPTS_DIR):
    sys.path.insert(0, _PROD_SCRIPTS_DIR)

from _boot import boot_facade  # noqa: E402
from _internal.nk_common import make_lazy_getattr  # noqa: E402

boot_facade(__file__, pkg="quality_baseline_manager")

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "_scripts_dir": ("_internal.quality_baseline_manager", "_scripts_dir"),
    "BASELINE_FILENAME": ("_internal.quality_baseline_manager", "BASELINE_FILENAME"),
    "BASELINE_SCHEMA_VERSION": ("_internal.quality_baseline_manager", "BASELINE_SCHEMA_VERSION"),
    "DEFAULT_BASELINE_VERSION": ("_internal.quality_baseline_manager", "DEFAULT_BASELINE_VERSION"),
    "SCHEMA_VERSION_V2": ("_internal.quality_baseline_manager", "SCHEMA_VERSION_V2"),
    "SCHEMA_VERSION_V3": ("_internal.quality_baseline_manager", "SCHEMA_VERSION_V3"),
    "SCHEMA_VERSION_V4": ("_internal.quality_baseline_manager", "SCHEMA_VERSION_V4"),
    "SCHEMA_VERSION_V4_1": ("_internal.quality_baseline_manager", "SCHEMA_VERSION_V4_1"),
    "SCHEMA_VERSION_V4_2": ("_internal.quality_baseline_manager", "SCHEMA_VERSION_V4_2"),
    "SCHEMA_VERSION_V4_3": ("_internal.quality_baseline_manager", "SCHEMA_VERSION_V4_3"),
    "PROFILE_BOUNDS": ("_internal.quality_baseline_manager", "PROFILE_BOUNDS"),
    "parse_schema_version_tuple": (
        "_internal.quality_baseline_manager",
        "parse_schema_version_tuple",
    ),
    "resolve_project_profile": ("_internal.quality_baseline_manager", "resolve_project_profile"),
    "get_profile_bounds": ("_internal.quality_baseline_manager", "get_profile_bounds"),
    "EXTERNAL_APP_TESTS_FLOOR": ("_internal.quality_baseline_manager", "EXTERNAL_APP_TESTS_FLOOR"),
    "EXTERNAL_APP_TESTS_CEIL": ("_internal.quality_baseline_manager", "EXTERNAL_APP_TESTS_CEIL"),
    "V41_MIN_STATEMENT_COVERAGE_FLOOR": (
        "_internal.quality_baseline_manager",
        "V41_MIN_STATEMENT_COVERAGE_FLOOR",
    ),
    "V41_MIN_TRUE_BRANCH_COVERAGE_FLOOR": (
        "_internal.quality_baseline_manager",
        "V41_MIN_TRUE_BRANCH_COVERAGE_FLOOR",
    ),
    "LEAN_KERNEL_TESTS_FLOOR": ("_internal.quality_baseline_manager", "LEAN_KERNEL_TESTS_FLOOR"),
    "LEAN_KERNEL_TESTS_CEIL": ("_internal.quality_baseline_manager", "LEAN_KERNEL_TESTS_CEIL"),
    "LEAN_KERNEL_PYTEST_DURATION_CEIL": (
        "_internal.quality_baseline_manager",
        "LEAN_KERNEL_PYTEST_DURATION_CEIL",
    ),
    "MAX_MONKEYPATCH_DENSITY_CEIL": (
        "_internal.quality_baseline_manager",
        "MAX_MONKEYPATCH_DENSITY_CEIL",
    ),
    "MIN_GOLDEN_TESTS_FLOOR": ("_internal.quality_baseline_manager", "MIN_GOLDEN_TESTS_FLOOR"),
    "CONSTITUTIONAL_GOLDEN_FLOOR": (
        "_internal.quality_baseline_manager",
        "CONSTITUTIONAL_GOLDEN_FLOOR",
    ),
    "MAX_PYTEST_DURATION_CEIL": ("_internal.quality_baseline_manager", "MAX_PYTEST_DURATION_CEIL"),
    "MAX_PYTEST_FAST_DURATION_CEIL": (
        "_internal.quality_baseline_manager",
        "MAX_PYTEST_FAST_DURATION_CEIL",
    ),
    "REQUIRED_RATCHET_KEYS": ("_internal.quality_baseline_manager", "REQUIRED_RATCHET_KEYS"),
    "SCHEMA_V2_LIVE_KEYS": ("_internal.quality_baseline_manager", "SCHEMA_V2_LIVE_KEYS"),
    "PHANTOM_V1_METRIC_KEYS": ("_internal.quality_baseline_manager", "PHANTOM_V1_METRIC_KEYS"),
    "RECALIBRATED_COUNT_KEYS": ("_internal.quality_baseline_manager", "RECALIBRATED_COUNT_KEYS"),
    "LOWER_IS_BETTER_KEYS": ("_internal.quality_baseline_manager", "LOWER_IS_BETTER_KEYS"),
    "load_baseline": ("_internal.quality_baseline_manager", "load_baseline"),
    "create_default_baseline": ("_internal.quality_baseline_manager", "create_default_baseline"),
    "extract_baseline_metrics_v1_fallback": (
        "_internal.quality_baseline_manager",
        "extract_baseline_metrics_v1_fallback",
    ),
    "_atomic_write_baseline": ("_internal.quality_baseline_manager", "_atomic_write_baseline"),
    "_extract_numeric_metric": ("_internal.quality_baseline_manager", "_extract_numeric_metric"),
    "_resolve_workspace_root_from_baseline": (
        "_internal.quality_baseline_manager",
        "_resolve_workspace_root_from_baseline",
    ),
    "_resolve_default_baseline_path": (
        "_internal.quality_baseline_manager",
        "_resolve_default_baseline_path",
    ),
    "_is_hex_sha256": ("_internal.quality_baseline_manager", "_is_hex_sha256"),
    "_verify_oracle_lock_coherence": (
        "_internal.quality_baseline_manager.ratchet_core",
        "_verify_oracle_lock_coherence",
    ),
    "_count_live_skills_overlay": (
        "_internal.quality_baseline_manager.benchmark_runner",
        "_count_live_skills_overlay",
    ),
    "_extract_coverage_totals": (
        "_internal.quality_baseline_manager.benchmark_runner",
        "_extract_coverage_totals",
    ),
    "measure_live_pytest_metrics": (
        "_internal.quality_baseline_manager.benchmark_runner",
        "measure_live_pytest_metrics",
    ),
    "subprocess": ("_internal.quality_baseline_manager.benchmark_runner", "subprocess"),
    "_evaluate_baseline_compliance": (
        "_internal.quality_baseline_manager.ratchet_core",
        "_evaluate_baseline_compliance",
    ),
    "check_baseline_compliance": (
        "_internal.quality_baseline_manager.ratchet_core",
        "check_baseline_compliance",
    ),
    "_validate_legitimate_update_gate": (
        "_internal.quality_baseline_manager.ratchet_core",
        "_validate_legitimate_update_gate",
    ),
    "update_baseline_metrics": (
        "_internal.quality_baseline_manager.ratchet_core",
        "update_baseline_metrics",
    ),
    "recalibrate_baseline": (
        "_internal.quality_baseline_manager.ratchet_core",
        "recalibrate_baseline",
    ),
    "_build_cli_parser": ("_internal.quality_baseline_manager", "_build_cli_parser"),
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
    return importlib.import_module("_internal.quality_baseline_manager").main()


__all__ = [
    "BASELINE_FILENAME",
    "BASELINE_SCHEMA_VERSION",
    "CONSTITUTIONAL_GOLDEN_FLOOR",
    "DEFAULT_BASELINE_VERSION",
    "EXTERNAL_APP_TESTS_CEIL",
    "EXTERNAL_APP_TESTS_FLOOR",
    "LEAN_KERNEL_PYTEST_DURATION_CEIL",
    "LEAN_KERNEL_TESTS_CEIL",
    "LEAN_KERNEL_TESTS_FLOOR",
    "LOWER_IS_BETTER_KEYS",
    "MAX_MONKEYPATCH_DENSITY_CEIL",
    "MAX_PYTEST_DURATION_CEIL",
    "MAX_PYTEST_FAST_DURATION_CEIL",
    "MIN_GOLDEN_TESTS_FLOOR",
    "PHANTOM_V1_METRIC_KEYS",
    "PROFILE_BOUNDS",
    "RECALIBRATED_COUNT_KEYS",
    "REQUIRED_RATCHET_KEYS",
    "SCHEMA_V2_LIVE_KEYS",
    "SCHEMA_VERSION_V2",
    "SCHEMA_VERSION_V3",
    "SCHEMA_VERSION_V4",
    "SCHEMA_VERSION_V4_1",
    "SCHEMA_VERSION_V4_2",
    "SCHEMA_VERSION_V4_3",
    "V41_MIN_STATEMENT_COVERAGE_FLOOR",
    "V41_MIN_TRUE_BRANCH_COVERAGE_FLOOR",
    "atomic_write_json",
    "check_baseline_compliance",
    "create_default_baseline",
    "extract_baseline_metrics_v1_fallback",
    "get_profile_bounds",
    "load_baseline",
    "load_registry_manifest",
    "main",
    "measure_live_pytest_metrics",
    "parse_schema_version_tuple",
    "recalibrate_baseline",
    "resolve_project_profile",
    "subprocess",
    "update_baseline_metrics",
]


if __name__ == "__main__":
    sys.exit(main())
