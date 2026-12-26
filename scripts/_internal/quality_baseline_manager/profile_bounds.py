# -*- coding: utf-8 -*-
# [ROLE]: QBM schema v4.1-v5.0 profile bounds (hub_lean vs external_app) and version parser.
"""Profili QBM Schema v4.1/v4.2 (hub_lean vs external_app), parser versione major.minor e bound."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from _internal.nk_common.project_layout import resolve_project_layout

SCHEMA_VERSION_V4_1: str = "4.1"
SCHEMA_VERSION_V4_2: str = "4.2"
SCHEMA_VERSION_V4_3: str = "4.3"
SCHEMA_VERSION_V5_0: str = "5.0"
LEAN_KERNEL_TESTS_FLOOR: int = 120
LEAN_KERNEL_TESTS_CEIL: int = 500
V4_2_TESTS_CEIL: int = 1050
LEAN_KERNEL_PYTEST_DURATION_CEIL: float = 25.0
V4_2_PYTEST_DURATION_CEIL: float = 60.0
MAX_PYTEST_COVERAGE_DURATION_CEIL: float = 60.0
MAX_MONKEYPATCH_DENSITY_CEIL: float = 0.50
V41_MIN_STATEMENT_COVERAGE_FLOOR: float = 92.0
V41_MIN_TRUE_BRANCH_COVERAGE_FLOOR: float = 85.0
EXTERNAL_APP_TESTS_FLOOR: int = 1
EXTERNAL_APP_TESTS_CEIL: int = 100000

_SV_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?$")

_BASE_12_RATCHET_KEYS: Tuple[str, ...] = (
    "total_golden_tests",
    "unit_tests_total",
    "unit_tests_passed",
    "unit_tests_pass_pct",
    "pass_rate_pct",
    "failed_tests",
    "tests_skipped",
    "pytest_duration_s",
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "combined_coverage_pct",
    "sast_critical_violations",
)

PROFILE_BOUNDS: Dict[str, Dict[str, Any]] = {
    "hub_lean": {
        "tests_floor": LEAN_KERNEL_TESTS_FLOOR,
        "tests_ceil": LEAN_KERNEL_TESTS_CEIL,
        "duration_ceil_s": LEAN_KERNEL_PYTEST_DURATION_CEIL,
        "coverage_duration_ceil_s": MAX_PYTEST_COVERAGE_DURATION_CEIL,
        "monkeypatch_density_ceil": MAX_MONKEYPATCH_DENSITY_CEIL,
        "monkeypatch_density_mandatory": True,
        "statement_coverage_floor": 85.0,
        "branch_coverage_floor": 75.0,
        "combined_coverage_floor": 85.0,
        "v41_statement_coverage_floor": V41_MIN_STATEMENT_COVERAGE_FLOOR,
        "v41_branch_coverage_floor": V41_MIN_TRUE_BRANCH_COVERAGE_FLOOR,
        "required_keys": _BASE_12_RATCHET_KEYS + ("monkeypatch_density",),
    },
    "external_app": {
        "tests_floor": EXTERNAL_APP_TESTS_FLOOR,
        "tests_ceil": EXTERNAL_APP_TESTS_CEIL,
        "duration_ceil_s": 25.0,
        "coverage_duration_ceil_s": MAX_PYTEST_COVERAGE_DURATION_CEIL,
        "monkeypatch_density_ceil": MAX_MONKEYPATCH_DENSITY_CEIL,
        "monkeypatch_density_mandatory": False,
        "statement_coverage_floor": 0.0,
        "branch_coverage_floor": 0.0,
        "combined_coverage_floor": 0.0,
        "v41_statement_coverage_floor": 0.0,
        "v41_branch_coverage_floor": 0.0,
        "required_keys": _BASE_12_RATCHET_KEYS,
    },
}


def parse_schema_version_tuple(raw_sv: Any, default: Tuple[int, int] = (2, 0)) -> Tuple[int, int]:
    """
    Analizza schema_version (int, float o str '4.1') in tupla (major, minor) rifiutando bool/NaN.
    """
    if isinstance(raw_sv, bool) or raw_sv is None:
        return default
    if isinstance(raw_sv, int):
        return (raw_sv, 0) if raw_sv >= 0 else default
    if isinstance(raw_sv, float):
        if not math.isfinite(raw_sv) or raw_sv < 0.0:
            return default
        raw_str = f"{raw_sv:.6g}"
    elif isinstance(raw_sv, str):
        raw_str = raw_sv.strip().lower()
    else:
        return default
    if (m := _SV_RE.fullmatch(raw_str)) is None:
        return default
    return int(m.group(1)), int(m.group(2) or 0)


def _infer_ws_root_for_profile(baseline_path: Optional[str]) -> Optional[Path]:
    if not baseline_path:
        return None
    bp = Path(baseline_path).resolve()
    if ".staging" in bp.parts:
        idx = bp.parts.index(".staging")
        return (Path(*bp.parts[:idx]) if idx > 0 else Path(".")).resolve()
    return bp.parent.parent if bp.parent.name == "nk_tracking" else bp.parent


def resolve_project_profile(
    baseline: Optional[Mapping[str, Any]] = None,
    baseline_path: Optional[str] = None,
    explicit_profile: Optional[str] = None,
    metrics: Optional[Mapping[str, Any]] = None,
) -> str:
    """
    Risolve il profilo QBM ('hub_lean' o 'external_app') da esplicito, baseline o marker workspace.
    """
    for src_val in (
        explicit_profile,
        baseline.get("project_profile") if isinstance(baseline, Mapping) else None,
        baseline.get("profile") if isinstance(baseline, Mapping) else None,
        metrics.get("project_profile") if isinstance(metrics, Mapping) else None,
    ):
        if isinstance(src_val, str) and src_val.strip():
            norm = src_val.strip().lower()
            if norm not in PROFILE_BOUNDS:
                raise ValueError(f"Profilo QBM sconosciuto: {src_val!r}")
            return norm
    ws_root = _infer_ws_root_for_profile(baseline_path)
    if ws_root is not None and ws_root.is_dir():
        proj_name = (
            str(baseline.get("project", "")).strip() if isinstance(baseline, Mapping) else ""
        )
        if proj_name != "NK_Hub" and resolve_project_layout(ws_root)["is_external_app"]:
            return "external_app"
    return "hub_lean"


def is_fe_only_external_app(
    baseline: Optional[Mapping[str, Any]] = None,
    baseline_path: Optional[str] = None,
) -> bool:
    """True per app esterne frontend-only (template node-ts o FE senza test Python)."""
    if (
        isinstance(baseline, Mapping)
        and str(baseline.get("template") or "").strip().lower() == "node-ts"
    ):
        return True
    ws_root = _infer_ws_root_for_profile(baseline_path)
    if ws_root is None or not ws_root.is_dir():
        return False
    layout = resolve_project_layout(ws_root)
    if layout.get("template") == "node-ts":
        return True
    return bool(
        layout.get("is_external_app")
        and layout.get("has_frontend")
        and not layout.get("has_python_tests")
    )


def get_profile_bounds(profile: str = "hub_lean", schema_version: Any = 4) -> Dict[str, Any]:
    """Restituisce i bound effettivi per profilo e schema_version."""
    norm = (profile or "hub_lean").strip().lower()
    if norm not in PROFILE_BOUNDS:
        raise ValueError(f"Profilo QBM sconosciuto: {profile!r}")
    base = PROFILE_BOUNDS[norm]
    sv_tuple = parse_schema_version_tuple(schema_version, (4, 0))
    is_v5 = sv_tuple >= (5, 0)
    is_v4_1 = sv_tuple >= (4, 1) and not is_v5
    is_v4_2 = sv_tuple >= (4, 2) and not is_v5
    is_v4_3 = sv_tuple >= (4, 3) and not is_v5
    if norm == "hub_lean" and is_v5:
        return {
            "profile": norm,
            "schema_version_tuple": sv_tuple,
            "tests_floor": 1,
            "tests_ceil": EXTERNAL_APP_TESTS_CEIL,
            "duration_ceil_s": 60.0,
            "coverage_duration_ceil_s": MAX_PYTEST_COVERAGE_DURATION_CEIL,
            "monkeypatch_density_ceil": MAX_MONKEYPATCH_DENSITY_CEIL,
            "monkeypatch_density_mandatory": False,
            "statement_coverage_floor": 0.0,
            "branch_coverage_floor": 0.0,
            "combined_coverage_floor": 0.0,
            "diff_line_coverage_floor": 80.0,
            "diff_branch_coverage_floor": 75.0,
            "required_keys": (
                "unit_tests_total",
                "unit_tests_passed",
                "unit_tests_pass_pct",
                "pass_rate_pct",
                "failed_tests",
                "tests_skipped",
                "sast_critical_violations",
            ),
        }
    if norm == "hub_lean" and is_v4_3:
        tests_ceil = EXTERNAL_APP_TESTS_CEIL
    elif norm == "hub_lean" and is_v4_2:
        tests_ceil = V4_2_TESTS_CEIL
    else:
        tests_ceil = int(base["tests_ceil"])
    dur_ceil = (
        V4_2_PYTEST_DURATION_CEIL
        if (norm == "hub_lean" and is_v4_2)
        else float(base["duration_ceil_s"])
    )
    stmt_floor = (
        base["v41_statement_coverage_floor"] if is_v4_1 else base["statement_coverage_floor"]
    )
    branch_floor = base["v41_branch_coverage_floor"] if is_v4_1 else base["branch_coverage_floor"]
    return {
        "profile": norm,
        "schema_version_tuple": sv_tuple,
        "tests_floor": int(base["tests_floor"]),
        "tests_ceil": tests_ceil,
        "duration_ceil_s": dur_ceil,
        "coverage_duration_ceil_s": float(base["coverage_duration_ceil_s"]),
        "monkeypatch_density_ceil": float(base["monkeypatch_density_ceil"]),
        "monkeypatch_density_mandatory": bool(base["monkeypatch_density_mandatory"] and is_v4_1),
        "statement_coverage_floor": float(stmt_floor),
        "branch_coverage_floor": float(branch_floor),
        "combined_coverage_floor": float(base["combined_coverage_floor"]),
        "diff_line_coverage_floor": 0.0,
        "diff_branch_coverage_floor": 0.0,
        "required_keys": tuple(base["required_keys"]),
    }


__all__ = [
    "EXTERNAL_APP_TESTS_CEIL",
    "EXTERNAL_APP_TESTS_FLOOR",
    "LEAN_KERNEL_PYTEST_DURATION_CEIL",
    "LEAN_KERNEL_TESTS_CEIL",
    "LEAN_KERNEL_TESTS_FLOOR",
    "MAX_MONKEYPATCH_DENSITY_CEIL",
    "MAX_PYTEST_COVERAGE_DURATION_CEIL",
    "PROFILE_BOUNDS",
    "SCHEMA_VERSION_V4_1",
    "SCHEMA_VERSION_V4_2",
    "SCHEMA_VERSION_V4_3",
    "SCHEMA_VERSION_V5_0",
    "V41_MIN_STATEMENT_COVERAGE_FLOOR",
    "V41_MIN_TRUE_BRANCH_COVERAGE_FLOOR",
    "V4_2_PYTEST_DURATION_CEIL",
    "V4_2_TESTS_CEIL",
    "get_profile_bounds",
    "is_fe_only_external_app",
    "parse_schema_version_tuple",
    "resolve_project_profile",
]
