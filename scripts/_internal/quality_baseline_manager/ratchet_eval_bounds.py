# [ROLE]: QBM ratchet bound evaluation, grid caps, and Schema v5.0 diff-coverage checks.
"""Bound evaluation, duration ceilings, grid caps, and Schema v5.0 diff-coverage helpers."""

from __future__ import annotations

import math
import operator
import os
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from _internal.quality_baseline_manager import (
    ALLOWED_GRID_IDS,
    BOUNDED_COUNT_KEYS,
    CONSTITUTIONAL_GOLDEN_FLOOR,
    EXTERNAL_APP_TESTS_CEIL,
    EXTERNAL_APP_TESTS_FLOOR,
    INVENTORY_COUNT_KEYS,
    LEAN_KERNEL_PYTEST_DURATION_CEIL,
    LEAN_KERNEL_TESTS_CEIL,
    LEAN_KERNEL_TESTS_FLOOR,
    LOWER_IS_BETTER_KEYS,
    MAX_MONKEYPATCH_DENSITY_CEIL,
    MAX_P0_TESTS,
    MAX_PYTEST_COVERAGE_DURATION_CEIL,
    MAX_PYTEST_DURATION_CEIL,
    MAX_TESTS_PER_GRID,
    MAX_TOTAL_TESTS_CEIL,
    V4_2_PYTEST_DURATION_CEIL,
    V4_2_TESTS_CEIL,
    _extract_numeric_metric,
    get_profile_bounds,
    parse_schema_version_tuple,
)

_DIRECTION_SPECS = {
    "lower_is_better": ("threshold_max", operator.gt, "peggiorata", "<="),
    "higher_is_better": ("threshold_min", operator.lt, "regredita", ">="),
}
COVERAGE_JITTER_TOLERANCE_PCT = 0.05
CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT = 0.50
_COVERAGE_JITTER_KEYS: FrozenSet[str] = frozenset(
    {
        "statement_coverage_pct",
        "true_branch_coverage_pct",
        "combined_coverage_pct",
        "branch_coverage_pct",
    }
)
_RATCHET_DOWN_COVERAGE_KEYS = {
    "combined_coverage_pct",
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "branch_coverage_pct",
}


@dataclass(frozen=True)
class BoundEvalContext:
    """Evaluation floors, ceilings, and schema flags shared across metric bound checks."""

    grid_mode: bool = False
    min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR
    min_comb_floor: float = 85.0
    min_branch_floor: float = 75.0
    min_stmt_floor: float = 0.0
    allow_coverage_jitter: bool = True
    coverage_jitter_pct: float = COVERAGE_JITTER_TOLERANCE_PCT
    schema_v3_bounded: bool = False
    schema_v4_lean: bool = False
    profile: str = "hub_lean"
    schema_version: Any = 4
    duration_ceiling_s: Optional[float] = None
    monkeypatch_mandatory: bool = False
    baseline_os: Optional[str] = None
    cov_only_pass: bool = False


@dataclass(frozen=True)
class ResolvedBound:
    """Resolved baseline metric value, operator spec, effective bound, and direction."""

    base_val: Any
    spec: Tuple[Any, ...]
    bound: Any
    direction: str


def _make_reg(
    metric: str,
    base_val: Any,
    curr_val: Any,
    direction: Optional[str],
    message: str,
    *,
    error_code: Optional[str] = None,
) -> Dict[str, Any]:
    reg: Dict[str, Any] = {"metric": metric, "baseline_value": base_val, "current_value": curr_val}
    if direction is not None:
        reg["direction"] = direction
    if error_code is not None:
        reg["error_code"] = error_code
    reg["message"] = message
    return reg


def _effective_coverage_jitter_pct(
    baseline_os: Optional[str] = None, *, current_os: Optional[str] = None
) -> float:
    norm_base = str(baseline_os or "").strip().lower()
    eff_os = (os.name if current_os is None else current_os).strip().lower()
    if norm_base and eff_os and norm_base != eff_os:
        return CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT
    return COVERAGE_JITTER_TOLERANCE_PCT


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


_is_finite_number = _is_finite_num


def _is_non_finite_scalar(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and not math.isfinite(float(val))
    )


def _non_finite_reg(
    metric_key: str, bound: Any, raw_val: Any, direction: str = "higher_is_better"
) -> Dict[str, Any]:
    msg = f"Metrica {metric_key} non finita (NaN/Inf): {raw_val!r}."
    return _make_reg(
        metric_key, bound, repr(raw_val), direction, msg, error_code="NON_FINITE_METRIC"
    )


def _metric_bound(base_info: Any, bound_key: str, fallback: Any) -> Any:
    return base_info.get(bound_key, fallback) if isinstance(base_info, dict) else fallback


def _eval_bounded_grid_count(
    metric_key: str, current_val: float, min_floor: int, *, max_ceil: int = MAX_TOTAL_TESTS_CEIL
) -> Optional[Dict[str, Any]]:
    """Valida il conteggio test in modalita griglie chiuse [min_floor .. max_ceil]."""
    if min_floor <= current_val <= max_ceil:
        return None
    msg = f"Metrica {metric_key} fuori banda ({current_val} vs [{min_floor}..{max_ceil}])."
    return _make_reg(metric_key, f"[{min_floor}..{max_ceil}]", current_val, "bounded_interval", msg)


def _effective_duration_ceil(schema_v4_lean: bool = False, schema_version: Any = 4) -> float:
    sv_t = parse_schema_version_tuple(schema_version, (4, 0))
    if sv_t >= (5, 0) or (schema_v4_lean and sv_t >= (4, 2)):
        return V4_2_PYTEST_DURATION_CEIL
    return LEAN_KERNEL_PYTEST_DURATION_CEIL if schema_v4_lean else MAX_PYTEST_DURATION_CEIL


def _duration_ceil_for_pytest(
    current_val: Any,
    effective_metrics: Dict[str, Any],
    *,
    schema_v4_lean: bool = False,
    duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
) -> float:
    _ = current_val, effective_metrics
    if duration_ceiling_s is not None:
        return float(duration_ceiling_s)
    return _effective_duration_ceil(schema_v4_lean, schema_version=schema_version)


def _clamp_lean_duration_bound(bound: float, dur_ceil: float, schema_version: Any) -> float:
    sv_t = parse_schema_version_tuple(schema_version, (4, 0))
    if sv_t >= (4, 2) and math.isclose(bound, LEAN_KERNEL_PYTEST_DURATION_CEIL, abs_tol=1e-9):
        return dur_ceil
    return min(bound, dur_ceil)


def _resolve_pytest_duration_bound(
    bound: float,
    current_val: Any,
    effective_metrics: Dict[str, Any],
    *,
    schema_v4_lean: bool = False,
    duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
) -> float:
    dur_ceil = _duration_ceil_for_pytest(
        current_val,
        effective_metrics,
        schema_v4_lean=schema_v4_lean,
        duration_ceiling_s=duration_ceiling_s,
        schema_version=schema_version,
    )
    if duration_ceiling_s is not None:
        return dur_ceil
    if schema_v4_lean or parse_schema_version_tuple(schema_version, (0, 0)) >= (5, 0):
        return _clamp_lean_duration_bound(bound, dur_ceil, schema_version)
    return max(bound, dur_ceil)


def _resolve_cov_duration_bound(bound: float, duration_ceiling_s: Optional[float]) -> float:
    eff_ceil = (
        max(MAX_PYTEST_COVERAGE_DURATION_CEIL, float(duration_ceiling_s))
        if duration_ceiling_s is not None
        else MAX_PYTEST_COVERAGE_DURATION_CEIL
    )
    return max(bound, eff_ceil)


def _eval_coverage_duration_bound(
    effective_metrics: Dict[str, Any], *, duration_ceiling_s: Optional[float] = None
) -> List[Dict[str, Any]]:
    if "pytest_coverage_duration_s" not in effective_metrics:
        return []
    eff_ceil = (
        max(MAX_PYTEST_COVERAGE_DURATION_CEIL, float(duration_ceiling_s))
        if duration_ceiling_s is not None
        else MAX_PYTEST_COVERAGE_DURATION_CEIL
    )
    raw_entry = effective_metrics.get("pytest_coverage_duration_s")
    raw_val = _metric_bound(raw_entry, "value", raw_entry)
    if not _is_finite_num(raw_val):
        return [_non_finite_reg("pytest_coverage_duration_s", eff_ceil, raw_val, "lower_is_better")]
    fval = float(raw_val)
    if fval < 0.0 or fval > eff_ceil:
        msg = f"Metrica pytest_coverage_duration_s fuori budget (0..{eff_ceil}s): {fval}."
        return [_make_reg("pytest_coverage_duration_s", eff_ceil, fval, "lower_is_better", msg)]
    return []


def _eval_monkeypatch_density_bound(
    effective_metrics: Dict[str, Any],
    *,
    schema_v4_lean: bool = False,
    profile: str = "hub_lean",
    schema_version: Any = 0,
) -> List[Dict[str, Any]]:
    is_v4_plus = schema_v4_lean or parse_schema_version_tuple(schema_version, (0, 0)) >= (4, 0)
    if (
        not is_v4_plus
        or profile == "external_app"
        or "monkeypatch_density" not in effective_metrics
    ):
        return []
    raw_entry = effective_metrics.get("monkeypatch_density")
    raw_val = _metric_bound(raw_entry, "value", raw_entry)
    if not _is_finite_num(raw_val):
        return [
            _non_finite_reg(
                "monkeypatch_density", MAX_MONKEYPATCH_DENSITY_CEIL, raw_val, "lower_is_better"
            )
        ]
    fval = float(raw_val)
    if fval < 0.0 or fval > MAX_MONKEYPATCH_DENSITY_CEIL:
        msg = (
            f"Metrica monkeypatch_density fuori budget (0..{MAX_MONKEYPATCH_DENSITY_CEIL}): {fval}."
        )
        return [
            _make_reg(
                "monkeypatch_density", MAX_MONKEYPATCH_DENSITY_CEIL, fval, "lower_is_better", msg
            )
        ]
    return []


def _missing_v5_diff_cov_reg(
    key: str, floor: float, baseline_metrics: Dict[str, Any], in_eff: bool
) -> Optional[Dict[str, Any]]:
    in_base = key in baseline_metrics
    if not (in_base or (in_eff and float(floor) > 0.0)):
        return None
    base_val = (
        _metric_bound(baseline_metrics[key], "value", baseline_metrics[key])
        if in_base
        else float(floor)
    )
    msg = f"MISSING_REQUIRED_METRIC: chiave obbligatoria '{key}' mancante."
    return _make_reg(
        key, base_val, None, "higher_is_better", msg, error_code="MISSING_REQUIRED_METRIC"
    )


def _eval_single_v5_diff_cov_key(
    key: str, floor: float, baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    in_eff = key in effective_metrics
    if not in_eff and key not in baseline_metrics:
        return None
    raw_entry = effective_metrics.get(key)
    raw_val = _metric_bound(raw_entry, "value", raw_entry) if in_eff else None
    if raw_val is None:
        return _missing_v5_diff_cov_reg(key, floor, baseline_metrics, in_eff)
    if not _is_finite_num(raw_val):
        return _non_finite_reg(key, floor, raw_val, "higher_is_better")
    if float(raw_val) < float(floor):
        msg = f"Metrica {key} sotto soglia Schema 5.0: {float(raw_val)} < {float(floor)}."
        return _make_reg(key, float(floor), float(raw_val), "higher_is_better", msg)
    return None


def _eval_v5_diff_coverage_bounds(
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    *,
    profile: str = "hub_lean",
    schema_version: Any = "5.0",
) -> List[Dict[str, Any]]:
    """Valida floor diff line (>= 80.0%) e diff branch (>= 75.0%) per Schema 5.0."""
    p_bounds = get_profile_bounds(profile, schema_version)
    pairs = (
        ("diff_line_coverage_pct", p_bounds.get("diff_line_coverage_floor", 0.0)),
        ("diff_branch_coverage_pct", p_bounds.get("diff_branch_coverage_floor", 0.0)),
    )
    regs: List[Dict[str, Any]] = []
    for key, floor in pairs:
        if (
            reg := _eval_single_v5_diff_cov_key(
                key, float(floor), baseline_metrics, effective_metrics
            )
        ) is not None:
            regs.append(reg)
    return regs


def _is_invalid_metric_val(
    metric_key: str, current_val: Any, baseline_metrics: Dict[str, Any]
) -> bool:
    if _is_non_finite_scalar(current_val):
        return True
    if metric_key in baseline_metrics and current_val is not None:
        base_val = _metric_bound(
            baseline_metrics[metric_key], "value", baseline_metrics[metric_key]
        )
        return _is_finite_num(base_val) and not _is_finite_num(current_val)
    return False


def _resolve_grid_count_bounds(
    min_tests_floor: int,
    schema_v4_lean: bool,
    *,
    profile: str = "hub_lean",
    schema_version: Any = 4,
) -> Tuple[int, int]:
    if parse_schema_version_tuple(schema_version, (4, 0)) >= (5, 0):
        return 1, EXTERNAL_APP_TESTS_CEIL
    if profile == "external_app":
        return (0 if min_tests_floor == 0 else EXTERNAL_APP_TESTS_FLOOR), EXTERNAL_APP_TESTS_CEIL
    if schema_v4_lean:
        sv_t = parse_schema_version_tuple(schema_version, (4, 0))
        if sv_t >= (4, 3):
            ceil = EXTERNAL_APP_TESTS_CEIL
        elif sv_t >= (4, 2):
            ceil = V4_2_TESTS_CEIL
        else:
            ceil = LEAN_KERNEL_TESTS_CEIL
        return LEAN_KERNEL_TESTS_FLOOR, ceil
    return min_tests_floor, MAX_TOTAL_TESTS_CEIL


def _is_zero_py_fe_external_app(
    effective_metrics: Dict[str, Any], profile: str, min_tests_floor: int
) -> bool:
    if profile != "external_app" or min_tests_floor != 0:
        return False
    tot = _extract_numeric_metric(effective_metrics, "unit_tests_total", "total_golden_tests")
    fail_v = _extract_numeric_metric(effective_metrics, "failed_tests", "tests_failed") or 0
    skip_v = _extract_numeric_metric(effective_metrics, "tests_skipped", "skipped_tests") or 0
    return tot == 0 and fail_v == 0 and skip_v == 0


def _is_inventory_count_valid(
    metric_key: str, current_val: Any, bounded_v3: bool, passing_rate: bool
) -> bool:
    return bool(
        bounded_v3
        and passing_rate
        and metric_key in INVENTORY_COUNT_KEYS
        and float(current_val) >= 1.0
    )


def _has_passing_rate_and_zeros(
    effective_metrics: Dict[str, Any],
    *,
    schema_v4_lean: bool = False,
    duration_ceiling_s: Optional[float] = None,
    profile: str = "hub_lean",
    min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    schema_version: Any = 4,
) -> bool:
    """Verifica pass_rate == 100%, zero failed_tests/tests_skipped e duration entro budget."""
    rate_val = _extract_numeric_metric(effective_metrics, "pass_rate_pct", "unit_tests_pass_pct")
    zero_py_fe = _is_zero_py_fe_external_app(effective_metrics, profile, min_tests_floor)
    if rate_val is not None and round(rate_val, 4) < 100.0:
        if not (zero_py_fe and round(rate_val, 4) == 0.0):
            return False
    fail_val = _extract_numeric_metric(effective_metrics, "failed_tests", "tests_failed")
    skip_val = _extract_numeric_metric(effective_metrics, "tests_skipped", "skipped_tests")
    if (fail_val is not None and fail_val > 0) or (skip_val is not None and skip_val > 0):
        return False
    dur_val = _extract_numeric_metric(effective_metrics, "pytest_duration_s")
    if dur_val is None:
        return True
    dur_ceil = _duration_ceil_for_pytest(
        dur_val,
        effective_metrics,
        schema_v4_lean=schema_v4_lean,
        duration_ceiling_s=duration_ceiling_s,
        schema_version=schema_version,
    )
    return 0.0 <= dur_val <= dur_ceil


def eval_v3_or_bounded_grid_ctx(
    metric_key: str, current_val: Any, effective_metrics: Dict[str, Any], ctx: BoundEvalContext
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Evaluate bounded test counts and v3/v4/v5 inventory count rules."""
    bounded_v3 = ctx.schema_v3_bounded or ctx.schema_v4_lean
    is_v5 = parse_schema_version_tuple(ctx.schema_version, (4, 0)) >= (5, 0)
    passing_rate = _has_passing_rate_and_zeros(
        effective_metrics,
        schema_v4_lean=ctx.schema_v4_lean,
        duration_ceiling_s=ctx.duration_ceiling_s,
        profile=ctx.profile,
        min_tests_floor=ctx.min_tests_floor,
        schema_version=ctx.schema_version,
    )
    if _is_inventory_count_valid(metric_key, current_val, bounded_v3, passing_rate):
        return True, None
    bounded_mode = ctx.grid_mode or ctx.schema_v4_lean or ctx.profile == "external_app" or is_v5
    if not bounded_mode or metric_key not in BOUNDED_COUNT_KEYS:
        return False, None
    lo, hi = _resolve_grid_count_bounds(
        ctx.min_tests_floor,
        ctx.schema_v4_lean,
        profile=ctx.profile,
        schema_version=ctx.schema_version,
    )
    if (
        b_err := _eval_bounded_grid_count(metric_key, float(current_val), lo, max_ceil=hi)
    ) is not None:
        return True, b_err
    bypass_ok = (bounded_v3 or ctx.profile == "external_app" or is_v5) and passing_rate
    return (True, None) if bypass_ok else (False, None)


def _apply_floor_bound_adjustments(
    metric_key: str,
    bound: float,
    current_val: Any,
    effective_metrics: Dict[str, Any],
    ctx: BoundEvalContext,
) -> float:
    if metric_key == "pytest_duration_s":
        return _resolve_pytest_duration_bound(
            bound,
            current_val,
            effective_metrics,
            schema_v4_lean=ctx.schema_v4_lean,
            duration_ceiling_s=ctx.duration_ceiling_s,
            schema_version=ctx.schema_version,
        )
    if metric_key == "pytest_coverage_duration_s":
        return _resolve_cov_duration_bound(bound, ctx.duration_ceiling_s)
    floor_map = {
        "statement_coverage_pct": ctx.min_stmt_floor,
        "true_branch_coverage_pct": ctx.min_branch_floor,
        "branch_coverage_pct": ctx.min_branch_floor,
        "combined_coverage_pct": ctx.min_comb_floor,
    }
    floor_val = floor_map.get(metric_key, 0.0)
    return max(bound, float(floor_val)) if floor_val > 0.0 else bound


def resolve_reg_direction_and_bound_ctx(
    metric_key: str,
    base_info: Any,
    current_val: Any,
    effective_metrics: Dict[str, Any],
    ctx: BoundEvalContext,
) -> Tuple[Any, Optional[Tuple[Any, ...]], Any, Optional[Dict[str, Any]]]:
    """Resolve metric direction spec and effective bound with floor/ceiling adjustments."""
    base_val = _metric_bound(base_info, "value", base_info)
    default_dir = "lower_is_better" if metric_key in LOWER_IS_BETTER_KEYS else "higher_is_better"
    direction = _metric_bound(base_info, "direction", default_dir)
    if not (spec := _DIRECTION_SPECS.get(direction)):
        return base_val, None, None, None
    bound = _metric_bound(base_info, spec[0], base_val)
    if not _is_finite_num(bound):
        return base_val, spec, bound, _non_finite_reg(metric_key, bound, current_val, direction)
    eff_bound = _apply_floor_bound_adjustments(
        metric_key, float(bound), current_val, effective_metrics, ctx
    )
    return base_val, spec, eff_bound, None


def is_bound_violation_ctx(
    metric_key: str,
    current_val: Any,
    bound: Any,
    spec: Tuple[Any, ...],
    direction: str,
    ctx: BoundEvalContext,
) -> bool:
    """Check whether current_val violates bound while honoring coverage jitter tolerance."""
    can_jitter = (
        ctx.allow_coverage_jitter
        and direction == "higher_is_better"
        and metric_key in _COVERAGE_JITTER_KEYS
        and _is_finite_num(current_val)
        and _is_finite_num(bound)
    )
    if can_jitter:
        if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct"):
            const_floor = ctx.min_branch_floor
        elif metric_key == "statement_coverage_pct" and ctx.min_stmt_floor > 0.0:
            const_floor = ctx.min_stmt_floor
        else:
            const_floor = ctx.min_comb_floor
        eff_bound = max(float(const_floor), round(float(bound) - float(ctx.coverage_jitter_pct), 6))
        if float(current_val) >= eff_bound - 1e-9:
            return False
    return bool(spec[1](current_val, bound))


def eval_grid_or_bound_regression_ctx(
    metric_key: str,
    current_val: Any,
    resolved: ResolvedBound,
    allow_ratchet_down: bool,
    ctx: BoundEvalContext,
) -> Optional[Dict[str, Any]]:
    """Evaluate grid drop or directional bound violation for a resolved metric."""
    strict_grid_drop = (
        ctx.grid_mode
        and metric_key in BOUNDED_COUNT_KEYS
        and not allow_ratchet_down
        and not (ctx.schema_v3_bounded or ctx.schema_v4_lean)
        and _is_finite_num(resolved.base_val)
        and float(current_val) < float(resolved.base_val)
    )
    if strict_grid_drop:
        msg = (
            f"Metrica {metric_key} {resolved.spec[2]}: {resolved.base_val} -> {current_val} "
            f"(atteso >= {resolved.base_val})"
        )
        return _make_reg(metric_key, resolved.base_val, current_val, resolved.direction, msg)
    if not is_bound_violation_ctx(
        metric_key, current_val, resolved.bound, resolved.spec, resolved.direction, ctx
    ):
        return None
    msg = (
        f"Metrica {metric_key} {resolved.spec[2]}: {resolved.bound} -> {current_val} "
        f"(atteso {resolved.spec[3]} {resolved.bound})"
    )
    return _make_reg(metric_key, resolved.bound, current_val, resolved.direction, msg)


def _validate_single_grid_count(
    gid: str, raw_cnt: Any, *, enforce_grid_cap: bool = True
) -> Optional[Dict[str, Any]]:
    metric = f"per_grid_counts.{gid}"
    if gid not in ALLOWED_GRID_IDS:
        msg = f"Grid ID sconosciuto in per_grid_counts: {gid!r}."
        return _make_reg(metric, sorted(ALLOWED_GRID_IDS), gid, "bounded_interval", msg)
    if not _is_finite_num(raw_cnt):
        return _non_finite_reg(metric, "FINITE_NONNEG", raw_cnt, "lower_is_better")
    if (cnt_f := float(raw_cnt)) < 0.0:
        return _make_reg(
            metric, 0, cnt_f, "higher_is_better", f"Conteggio negativo {metric}: {cnt_f}."
        )
    cnt = int(cnt_f)
    if gid == "G0_P0" and cnt > MAX_P0_TESTS:
        return _make_reg(
            metric,
            MAX_P0_TESTS,
            cnt,
            "lower_is_better",
            f"Sub-cap G0_P0 superato: {cnt} > {MAX_P0_TESTS}",
        )
    if enforce_grid_cap and gid != "G0_P0" and cnt > MAX_TESTS_PER_GRID:
        msg = f"Cap griglia {gid} superato: {cnt} > {MAX_TESTS_PER_GRID}"
        return _make_reg(metric, MAX_TESTS_PER_GRID, cnt, "lower_is_better", msg)
    return None


def _eval_per_grid_bounds(
    effective_metrics: Dict[str, Any], *, schema_version: Any = 4
) -> List[Dict[str, Any]]:
    """Verifica i tetti <= 150 (solo < 4.3), <= 30 per G0_P0, chiavi note e valori finiti >= 0."""
    if (pgc := effective_metrics.get("per_grid_counts")) is None:
        return []
    if not isinstance(pgc, dict):
        msg = "per_grid_counts deve essere un dizionario."
        return [_make_reg("per_grid_counts", "DICT", type(pgc).__name__, "bounded_interval", msg)]
    enforce_grid_cap = parse_schema_version_tuple(schema_version, (4, 0)) < (4, 3)
    return list(
        filter(
            None,
            (
                _validate_single_grid_count(str(k), raw_cnt, enforce_grid_cap=enforce_grid_cap)
                for k, raw_cnt in pgc.items()
            ),
        )
    )


__all__ = [
    "BoundEvalContext",
    "COVERAGE_JITTER_TOLERANCE_PCT",
    "CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT",
    "ResolvedBound",
    "_COVERAGE_JITTER_KEYS",
    "_DIRECTION_SPECS",
    "_RATCHET_DOWN_COVERAGE_KEYS",
    "_clamp_lean_duration_bound",
    "_duration_ceil_for_pytest",
    "_effective_coverage_jitter_pct",
    "_effective_duration_ceil",
    "_eval_bounded_grid_count",
    "_eval_coverage_duration_bound",
    "_eval_monkeypatch_density_bound",
    "_eval_per_grid_bounds",
    "_eval_v5_diff_coverage_bounds",
    "_has_passing_rate_and_zeros",
    "_is_finite_num",
    "_is_finite_number",
    "_is_invalid_metric_val",
    "_is_inventory_count_valid",
    "_is_non_finite_scalar",
    "_is_zero_py_fe_external_app",
    "_make_reg",
    "_metric_bound",
    "_non_finite_reg",
    "_resolve_cov_duration_bound",
    "_resolve_grid_count_bounds",
    "_resolve_pytest_duration_bound",
    "_validate_single_grid_count",
    "eval_grid_or_bound_regression_ctx",
    "eval_v3_or_bounded_grid_ctx",
    "is_bound_violation_ctx",
    "resolve_reg_direction_and_bound_ctx",
]
