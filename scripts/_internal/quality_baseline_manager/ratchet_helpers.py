# -*- coding: utf-8 -*-
"""Helper di sanitizzazione metriche, regressioni Ratchet Schema v2/v3/v4/v4.1/v4.2/v4.3, gate e ricalibrazione."""

from __future__ import annotations

import inspect
import math
import operator
import os
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Tuple

from _internal.quality_baseline_manager import (
    ALLOWED_GRID_IDS, BOUNDED_COUNT_KEYS, CONSTITUTIONAL_GOLDEN_FLOOR, EXTERNAL_APP_TESTS_CEIL,
    EXTERNAL_APP_TESTS_FLOOR, INVENTORY_COUNT_KEYS, LEAN_KERNEL_PYTEST_DURATION_CEIL, LEAN_KERNEL_TESTS_CEIL,
    LEAN_KERNEL_TESTS_FLOOR, LOWER_IS_BETTER_KEYS, MAX_MONKEYPATCH_DENSITY_CEIL, MAX_P0_TESTS,
    MAX_PYTEST_COVERAGE_DURATION_CEIL, MAX_PYTEST_DURATION_CEIL, MAX_TESTS_PER_GRID, MAX_TOTAL_TESTS_CEIL,
    MIN_COMBINED_COVERAGE_FLOOR, MIN_GOLDEN_TESTS_FLOOR, MIN_TRUE_BRANCH_COVERAGE_FLOOR,
    RECALIBRATED_COUNT_KEYS, V4_2_PYTEST_DURATION_CEIL, V4_2_TESTS_CEIL, _extract_numeric_metric, _facade_attr,
    extract_baseline_metrics_v1_fallback, find_non_finite_metric_keys, get_profile_bounds, load_baseline,
    parse_schema_version_tuple, resolve_effective_floors, resolve_project_profile,
)

_DIRECTION_SPECS = {"lower_is_better": ("threshold_max", operator.gt, "peggiorata", "<="), "higher_is_better": ("threshold_min", operator.lt, "regredita", ">=")}
COVERAGE_JITTER_TOLERANCE_PCT = 0.05
CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT = 0.50
_COVERAGE_JITTER_KEYS: FrozenSet[str] = frozenset({"statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct", "branch_coverage_pct"})
_RATCHET_DOWN_COVERAGE_KEYS = {"combined_coverage_pct", "statement_coverage_pct", "true_branch_coverage_pct", "branch_coverage_pct"}


def _effective_coverage_jitter_pct(baseline_os: Optional[str] = None, *, current_os: Optional[str] = None) -> float:
    norm_base = str(baseline_os or "").strip().lower()
    eff_os = (os.name if current_os is None else current_os).strip().lower()
    if norm_base and eff_os and norm_base != eff_os:
        return CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT
    return COVERAGE_JITTER_TOLERANCE_PCT


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


_is_finite_number = _is_finite_num


def _non_finite_reg(metric_key: str, bound: Any, raw_val: Any, direction: str = "higher_is_better") -> Dict[str, Any]:
    return {"metric": metric_key, "baseline_value": bound, "current_value": repr(raw_val), "direction": direction, "error_code": "NON_FINITE_METRIC", "message": f"Metrica {metric_key} non finita (NaN/Inf): {raw_val!r}."}


def _metric_bound(base_info: Any, bound_key: str, fallback: Any) -> Any:
    return base_info.get(bound_key, fallback) if isinstance(base_info, dict) else fallback


def _mirror_pass_rate_aliases(clean: Dict[str, Any]) -> None:
    if "pass_rate_pct" in clean and "unit_tests_pass_pct" not in clean:
        clean["unit_tests_pass_pct"] = clean["pass_rate_pct"]
    elif "unit_tests_pass_pct" in clean and "pass_rate_pct" not in clean:
        clean["pass_rate_pct"] = clean["unit_tests_pass_pct"]


def _sanitize_and_expand_metrics(current_metrics: Any) -> Dict[str, Any]:
    pairs = current_metrics.items() if isinstance(current_metrics, dict) else ()
    clean: Dict[str, Any] = {k: v for k, v in pairs if k not in ("__recalibrate_authorized__", "_recalibrated", "project_profile", "base_duration_source")}
    _mirror_pass_rate_aliases(clean)
    return clean


def _required_keys_for_eval(baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any], *, profile: str = "hub_lean", schema_version: Any = 4) -> List[str]:
    keys = list(get_profile_bounds(profile, schema_version)["required_keys"])
    mut_active = effective_metrics.get("mutation_active") is True
    if (mut_active or "diff_mutation_kill_rate" in baseline_metrics) and (mut_active or "diff_mutation_kill_rate" in effective_metrics):
        keys.append("diff_mutation_kill_rate")
    return keys


def _is_key_applicable(req_key: str, baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any], *, monkeypatch_mandatory: bool = False, cov_only_pass: bool = False) -> bool:
    if cov_only_pass and req_key == "pytest_duration_s" and "pytest_coverage_duration_s" in effective_metrics:
        return False
    if req_key in baseline_metrics:
        return True
    return (req_key == "diff_mutation_kill_rate" and effective_metrics.get("mutation_active") is True) or (req_key == "monkeypatch_density" and monkeypatch_mandatory)


def _collect_missing_required_metrics(
    baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any], *, profile: str = "hub_lean", schema_version: Any = 4, monkeypatch_mandatory: bool = False, cov_only_pass: bool = False,
) -> List[Dict[str, Any]]:
    missing: List[Dict[str, Any]] = []
    for req_key in _required_keys_for_eval(baseline_metrics, effective_metrics, profile=profile, schema_version=schema_version):
        if _is_key_applicable(req_key, baseline_metrics, effective_metrics, monkeypatch_mandatory=monkeypatch_mandatory, cov_only_pass=cov_only_pass) and _extract_numeric_metric(effective_metrics, req_key) is None:
            base_info = baseline_metrics.get(req_key)
            base_val = base_info.get("value") if isinstance(base_info, dict) else base_info
            missing.append({"metric": req_key, "baseline_value": base_val, "current_value": None, "error_code": "MISSING_REQUIRED_METRIC", "message": f"MISSING_REQUIRED_METRIC: chiave obbligatoria '{req_key}' mancante."})
    return missing


def _eval_bounded_grid_count(metric_key: str, current_val: float, min_floor: int, *, max_ceil: int = MAX_TOTAL_TESTS_CEIL) -> Optional[Dict[str, Any]]:
    """Valida il conteggio test in modalita griglie chiuse [min_floor .. max_ceil]."""
    if min_floor <= current_val <= max_ceil:
        return None
    return {"metric": metric_key, "baseline_value": f"[{min_floor}..{max_ceil}]", "current_value": current_val, "direction": "bounded_interval", "message": f"Metrica {metric_key} fuori banda ({current_val} vs [{min_floor}..{max_ceil}])."}


def _effective_duration_ceil(schema_v4_lean: bool = False, schema_version: Any = 4) -> float:
    sv_t = parse_schema_version_tuple(schema_version, (4, 0))
    if sv_t >= (5, 0) or (schema_v4_lean and sv_t >= (4, 2)):
        return V4_2_PYTEST_DURATION_CEIL
    return LEAN_KERNEL_PYTEST_DURATION_CEIL if schema_v4_lean else MAX_PYTEST_DURATION_CEIL


def _is_coverage_duration_pass(current_val: Any, effective_metrics: Dict[str, Any]) -> bool:
    return False


def _duration_ceil_for_pytest(current_val: Any, effective_metrics: Dict[str, Any], *, schema_v4_lean: bool = False, duration_ceiling_s: Optional[float] = None, schema_version: Any = 4) -> float:
    _ = current_val, effective_metrics
    if duration_ceiling_s is not None:
        return float(duration_ceiling_s)
    return _effective_duration_ceil(schema_v4_lean, schema_version=schema_version)


def _clamp_lean_duration_bound(bound: float, dur_ceil: float, schema_version: Any) -> float:
    if parse_schema_version_tuple(schema_version, (4, 0)) >= (4, 2) and math.isclose(bound, LEAN_KERNEL_PYTEST_DURATION_CEIL, abs_tol=1e-9):
        return dur_ceil
    return min(bound, dur_ceil)


def _resolve_pytest_duration_bound(
    bound: float, current_val: Any, effective_metrics: Dict[str, Any], *,
    schema_v4_lean: bool = False, duration_ceiling_s: Optional[float] = None, schema_version: Any = 4,
) -> float:
    dur_ceil = _duration_ceil_for_pytest(current_val, effective_metrics, schema_v4_lean=schema_v4_lean, duration_ceiling_s=duration_ceiling_s, schema_version=schema_version)
    if duration_ceiling_s is not None:
        return dur_ceil
    if schema_v4_lean or parse_schema_version_tuple(schema_version, (0, 0)) >= (5, 0):
        return _clamp_lean_duration_bound(bound, dur_ceil, schema_version)
    return max(bound, dur_ceil)


def _eval_coverage_duration_bound(
    effective_metrics: Dict[str, Any], *, duration_ceiling_s: Optional[float] = None,
) -> List[Dict[str, Any]]:
    if "pytest_coverage_duration_s" not in effective_metrics:
        return []
    eff_ceil = (
        max(MAX_PYTEST_COVERAGE_DURATION_CEIL, float(duration_ceiling_s))
        if duration_ceiling_s is not None
        else MAX_PYTEST_COVERAGE_DURATION_CEIL
    )
    raw_val = _metric_bound(effective_metrics.get("pytest_coverage_duration_s"), "value", effective_metrics.get("pytest_coverage_duration_s"))
    if not _is_finite_num(raw_val):
        return [_non_finite_reg("pytest_coverage_duration_s", eff_ceil, raw_val, "lower_is_better")]
    fval = float(raw_val)
    if fval < 0.0 or fval > eff_ceil:
        return [{"metric": "pytest_coverage_duration_s", "baseline_value": eff_ceil, "current_value": fval, "direction": "lower_is_better", "message": f"Metrica pytest_coverage_duration_s fuori budget (0..{eff_ceil}s): {fval}."}]
    return []


def _eval_monkeypatch_density_bound(
    effective_metrics: Dict[str, Any], *, schema_v4_lean: bool = False, profile: str = "hub_lean", schema_version: Any = 0,
) -> List[Dict[str, Any]]:
    is_v4_plus = schema_v4_lean or parse_schema_version_tuple(schema_version, (0, 0)) >= (4, 0)
    if not is_v4_plus or profile == "external_app" or "monkeypatch_density" not in effective_metrics:
        return []
    raw_val = _metric_bound(effective_metrics.get("monkeypatch_density"), "value", effective_metrics.get("monkeypatch_density"))
    if not _is_finite_num(raw_val):
        return [_non_finite_reg("monkeypatch_density", MAX_MONKEYPATCH_DENSITY_CEIL, raw_val, "lower_is_better")]
    fval = float(raw_val)
    if fval < 0.0 or fval > MAX_MONKEYPATCH_DENSITY_CEIL:
        return [{"metric": "monkeypatch_density", "baseline_value": MAX_MONKEYPATCH_DENSITY_CEIL, "current_value": fval, "direction": "lower_is_better", "message": f"Metrica monkeypatch_density fuori budget (0..{MAX_MONKEYPATCH_DENSITY_CEIL}): {fval}."}]
    return []


def _eval_v5_diff_coverage_bounds(
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    *,
    profile: str = "hub_lean",
    schema_version: Any = "5.0",
) -> List[Dict[str, Any]]:
    """Valida floor diff line (>= 80.0%) e diff branch (>= 75.0%) per Schema 5.0."""
    p_bounds = get_profile_bounds(profile, schema_version)
    regs: List[Dict[str, Any]] = []
    for key, floor in (
        ("diff_line_coverage_pct", p_bounds.get("diff_line_coverage_floor", 0.0)),
        ("diff_branch_coverage_pct", p_bounds.get("diff_branch_coverage_floor", 0.0)),
    ):
        in_eff = key in effective_metrics
        in_base = key in baseline_metrics
        if not in_eff and not in_base:
            continue
        raw_val = _metric_bound(effective_metrics.get(key), "value", effective_metrics.get(key)) if in_eff else None
        if raw_val is None:
            if in_base or (in_eff and float(floor) > 0.0):
                base_val = _metric_bound(baseline_metrics[key], "value", baseline_metrics[key]) if in_base else float(floor)
                regs.append({
                    "metric": key,
                    "baseline_value": base_val,
                    "current_value": None,
                    "direction": "higher_is_better",
                    "error_code": "MISSING_REQUIRED_METRIC",
                    "message": f"MISSING_REQUIRED_METRIC: chiave obbligatoria '{key}' mancante.",
                })
            continue
        if not _is_finite_num(raw_val):
            regs.append(_non_finite_reg(key, floor, raw_val, "higher_is_better"))
            continue
        if float(raw_val) < float(floor):
            regs.append({
                "metric": key,
                "baseline_value": float(floor),
                "current_value": float(raw_val),
                "direction": "higher_is_better",
                "message": f"Metrica {key} sotto soglia Schema 5.0: {float(raw_val)} < {float(floor)}.",
            })
    return regs


def _is_non_finite_scalar(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and not math.isfinite(float(val))


def _is_invalid_metric_val(metric_key: str, current_val: Any, baseline_metrics: Dict[str, Any]) -> bool:
    if _is_non_finite_scalar(current_val):
        return True
    if metric_key in baseline_metrics and current_val is not None:
        base_val = _metric_bound(baseline_metrics[metric_key], "value", baseline_metrics[metric_key])
        return _is_finite_num(base_val) and not _is_finite_num(current_val)
    return False


def _resolve_grid_count_bounds(min_tests_floor: int, schema_v4_lean: bool, *, profile: str = "hub_lean", schema_version: Any = 4) -> Tuple[int, int]:
    if parse_schema_version_tuple(schema_version, (4, 0)) >= (5, 0):
        return 1, EXTERNAL_APP_TESTS_CEIL
    if profile == "external_app":
        return (0 if min_tests_floor == 0 else EXTERNAL_APP_TESTS_FLOOR), EXTERNAL_APP_TESTS_CEIL
    if schema_v4_lean:
        sv_t = parse_schema_version_tuple(schema_version, (4, 0))
        ceil = EXTERNAL_APP_TESTS_CEIL if sv_t >= (4, 3) else (V4_2_TESTS_CEIL if sv_t >= (4, 2) else LEAN_KERNEL_TESTS_CEIL)
        return LEAN_KERNEL_TESTS_FLOOR, ceil
    return min_tests_floor, MAX_TOTAL_TESTS_CEIL


def _is_zero_py_fe_external_app(effective_metrics: Dict[str, Any], profile: str, min_tests_floor: int) -> bool:
    if profile != "external_app" or min_tests_floor != 0:
        return False
    tot = _extract_numeric_metric(effective_metrics, "unit_tests_total", "total_golden_tests")
    fail_v = _extract_numeric_metric(effective_metrics, "failed_tests", "tests_failed") or 0
    skip_v = _extract_numeric_metric(effective_metrics, "tests_skipped", "skipped_tests") or 0
    return tot == 0 and fail_v == 0 and skip_v == 0


def _is_inventory_count_valid(metric_key: str, current_val: Any, bounded_v3: bool, passing_rate: bool) -> bool:
    return bool(bounded_v3 and passing_rate and metric_key in INVENTORY_COUNT_KEYS and float(current_val) >= 1.0)


def _eval_v3_or_bounded_grid(
    metric_key: str, current_val: Any, effective_metrics: Dict[str, Any], grid_mode: bool, min_tests_floor: int,
    schema_v3_bounded: bool, *, schema_v4_lean: bool = False, profile: str = "hub_lean", duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    bounded_v3 = schema_v3_bounded or schema_v4_lean
    is_v5 = parse_schema_version_tuple(schema_version, (4, 0)) >= (5, 0)
    passing_rate = _has_passing_rate_and_zeros(effective_metrics, schema_v4_lean=schema_v4_lean, duration_ceiling_s=duration_ceiling_s, profile=profile, min_tests_floor=min_tests_floor, schema_version=schema_version)
    if _is_inventory_count_valid(metric_key, current_val, bounded_v3, passing_rate):
        return True, None
    if not (grid_mode or schema_v4_lean or profile == "external_app" or is_v5) or metric_key not in BOUNDED_COUNT_KEYS:
        return False, None
    lo, hi = _resolve_grid_count_bounds(min_tests_floor, schema_v4_lean, profile=profile, schema_version=schema_version)
    if (b_err := _eval_bounded_grid_count(metric_key, float(current_val), lo, max_ceil=hi)) is not None:
        return True, b_err
    return (True, None) if ((bounded_v3 or profile == "external_app" or is_v5) and passing_rate) else (False, None)


def _eval_ratchet_or_bounded_grid(
    metric_key: str, current_val: Any, baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool, grid_mode: bool, min_tests_floor: int, min_comb_floor: float, min_branch_floor: float,
    *, schema_v3_bounded: bool = False, schema_v4_lean: bool = False, profile: str = "hub_lean", duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if _is_invalid_metric_val(metric_key, current_val, baseline_metrics):
        return True, _non_finite_reg(metric_key, "FINITE", current_val)
    if not _is_finite_num(current_val) or metric_key not in baseline_metrics:
        return True, None
    if metric_key in ("pytest_duration_s", "pytest_coverage_duration_s") and float(current_val) < 0.0:
        return True, {"metric": metric_key, "baseline_value": 0.0, "current_value": current_val, "direction": "lower_is_better", "message": f"Durata negativa non consentita per {metric_key}: {current_val}."}
    if allow_ratchet_down and _allows_authorized_ratchet_down(metric_key, float(current_val), effective_metrics, min_tests_floor=min_tests_floor, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor, schema_v4_lean=schema_v4_lean, schema_version=schema_version, profile=profile):
        return True, None
    return _eval_v3_or_bounded_grid(metric_key, current_val, effective_metrics, grid_mode, min_tests_floor, schema_v3_bounded, schema_v4_lean=schema_v4_lean, profile=profile, duration_ceiling_s=duration_ceiling_s, schema_version=schema_version)


def _resolve_cov_duration_bound(bound: float, duration_ceiling_s: Optional[float]) -> float:
    eff_ceil = max(MAX_PYTEST_COVERAGE_DURATION_CEIL, float(duration_ceiling_s)) if duration_ceiling_s is not None else MAX_PYTEST_COVERAGE_DURATION_CEIL
    return max(bound, eff_ceil)


def _resolve_reg_direction_and_bound(
    metric_key: str, base_info: Any, current_val: Any, effective_metrics: Dict[str, Any], *,
    schema_v4_lean: bool = False, min_stmt_floor: float = 0.0, min_branch_floor: float = 0.0,
    min_comb_floor: float = 0.0, duration_ceiling_s: Optional[float] = None, schema_version: Any = 4,
) -> Tuple[Any, Optional[Tuple[Any, ...]], Any, Optional[Dict[str, Any]]]:
    base_val = _metric_bound(base_info, "value", base_info)
    direction = _metric_bound(base_info, "direction", "lower_is_better" if metric_key in LOWER_IS_BETTER_KEYS else "higher_is_better")
    if not (spec := _DIRECTION_SPECS.get(direction)):
        return base_val, None, None, None
    bound = _metric_bound(base_info, spec[0], base_val)
    if not _is_finite_num(bound):
        return base_val, spec, bound, _non_finite_reg(metric_key, bound, current_val, direction)
    if metric_key == "pytest_duration_s":
        bound = _resolve_pytest_duration_bound(float(bound), current_val, effective_metrics, schema_v4_lean=schema_v4_lean, duration_ceiling_s=duration_ceiling_s, schema_version=schema_version)
    elif metric_key == "pytest_coverage_duration_s":
        bound = _resolve_cov_duration_bound(float(bound), duration_ceiling_s)
    elif metric_key == "statement_coverage_pct" and min_stmt_floor > 0.0:
        bound = max(float(bound), float(min_stmt_floor))
    elif metric_key in ("true_branch_coverage_pct", "branch_coverage_pct") and min_branch_floor > 0.0:
        bound = max(float(bound), float(min_branch_floor))
    elif metric_key == "combined_coverage_pct" and min_comb_floor > 0.0:
        bound = max(float(bound), float(min_comb_floor))
    return base_val, spec, bound, None


def _is_bound_violation(
    metric_key: str, current_val: Any, bound: Any, spec: Tuple[Any, ...], direction: str,
    min_comb_floor: float, min_branch_floor: float, allow_coverage_jitter: bool = True, *,
    min_stmt_floor: float = 0.0, coverage_jitter_pct: float = COVERAGE_JITTER_TOLERANCE_PCT,
) -> bool:
    if allow_coverage_jitter and direction == "higher_is_better" and metric_key in _COVERAGE_JITTER_KEYS and _is_finite_num(current_val) and _is_finite_num(bound):
        const_floor = min_branch_floor if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct") else (min_stmt_floor if (metric_key == "statement_coverage_pct" and min_stmt_floor > 0.0) else min_comb_floor)
        eff_bound = max(float(const_floor), round(float(bound) - float(coverage_jitter_pct), 6))
        if float(current_val) >= eff_bound - 1e-9:
            return False
    return bool(spec[1](current_val, bound))


def _eval_grid_or_bound_regression(
    metric_key: str, current_val: Any, base_val: Any, spec: Tuple[Any, ...], bound: Any, direction: str,
    grid_mode: bool, allow_ratchet_down: bool, *, min_comb_floor: float = 85.0, min_branch_floor: float = 75.0,
    allow_coverage_jitter: bool = True, schema_v3_bounded: bool = False, min_stmt_floor: float = 0.0,
    coverage_jitter_pct: float = COVERAGE_JITTER_TOLERANCE_PCT,
) -> Optional[Dict[str, Any]]:
    if grid_mode and metric_key in BOUNDED_COUNT_KEYS and not allow_ratchet_down and not schema_v3_bounded and _is_finite_num(base_val) and float(current_val) < float(base_val):
        return {"metric": metric_key, "baseline_value": base_val, "current_value": current_val, "direction": direction, "message": f"Metrica {metric_key} {spec[2]}: {base_val} -> {current_val} (atteso >= {base_val})"}
    if not _is_bound_violation(metric_key, current_val, bound, spec, direction, min_comb_floor, min_branch_floor, allow_coverage_jitter=allow_coverage_jitter, min_stmt_floor=min_stmt_floor, coverage_jitter_pct=coverage_jitter_pct):
        return None
    return {"metric": metric_key, "baseline_value": bound, "current_value": current_val, "direction": direction, "message": f"Metrica {metric_key} {spec[2]}: {bound} -> {current_val} (atteso {spec[3]} {bound})"}


def _eval_single_regression(
    metric_key: str, raw_curr: Any, baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any], allow_ratchet_down: bool,
    *, grid_mode: bool = False, min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR, min_comb_floor: float = 85.0,
    min_branch_floor: float = 75.0, allow_coverage_jitter: bool = True, schema_v3_bounded: bool = False,
    schema_v4_lean: bool = False, profile: str = "hub_lean", min_stmt_floor: float = 0.0, duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4, coverage_jitter_pct: float = COVERAGE_JITTER_TOLERANCE_PCT,
) -> Optional[Dict[str, Any]]:
    current_val = _metric_bound(raw_curr, "value", raw_curr)
    if metric_key in ("pass_rate_pct", "unit_tests_pass_pct") and _is_zero_py_fe_external_app(effective_metrics, profile, min_tests_floor) and _is_finite_num(current_val) and float(current_val) == 0.0:
        return None
    handled, short_res = _eval_ratchet_or_bounded_grid(metric_key, current_val, baseline_metrics, effective_metrics, allow_ratchet_down, grid_mode, min_tests_floor, min_comb_floor, min_branch_floor, schema_v3_bounded=schema_v3_bounded, schema_v4_lean=schema_v4_lean, profile=profile, duration_ceiling_s=duration_ceiling_s, schema_version=schema_version)
    if handled:
        return short_res
    base_val, spec, bound, bound_err = _resolve_reg_direction_and_bound(metric_key, baseline_metrics[metric_key], current_val, effective_metrics, schema_v4_lean=schema_v4_lean, min_stmt_floor=min_stmt_floor, min_branch_floor=min_branch_floor, min_comb_floor=min_comb_floor, duration_ceiling_s=duration_ceiling_s, schema_version=schema_version)
    if bound_err is not None or spec is None:
        return bound_err
    direction = _metric_bound(baseline_metrics[metric_key], "direction", "lower_is_better" if metric_key in LOWER_IS_BETTER_KEYS else "higher_is_better")
    return _eval_grid_or_bound_regression(metric_key, current_val, base_val, spec, bound, direction, grid_mode, allow_ratchet_down, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor, allow_coverage_jitter=allow_coverage_jitter, schema_v3_bounded=schema_v3_bounded or schema_v4_lean, min_stmt_floor=min_stmt_floor, coverage_jitter_pct=coverage_jitter_pct)


def _validate_single_grid_count(gid: str, raw_cnt: Any, *, enforce_grid_cap: bool = True) -> Optional[Dict[str, Any]]:
    if gid not in ALLOWED_GRID_IDS:
        return {"metric": f"per_grid_counts.{gid}", "baseline_value": sorted(ALLOWED_GRID_IDS), "current_value": gid, "direction": "bounded_interval", "message": f"Grid ID sconosciuto in per_grid_counts: {gid!r}."}
    if not _is_finite_num(raw_cnt):
        return _non_finite_reg(f"per_grid_counts.{gid}", "FINITE_NONNEG", raw_cnt, "lower_is_better")
    if (cnt_f := float(raw_cnt)) < 0.0:
        return {"metric": f"per_grid_counts.{gid}", "baseline_value": 0, "current_value": cnt_f, "direction": "higher_is_better", "message": f"Conteggio negativo per_grid_counts.{gid}: {cnt_f}."}
    cnt = int(cnt_f)
    if gid == "G0_P0" and cnt > MAX_P0_TESTS:
        return {"metric": "per_grid_counts.G0_P0", "baseline_value": MAX_P0_TESTS, "current_value": cnt, "direction": "lower_is_better", "message": f"Sub-cap G0_P0 superato: {cnt} > {MAX_P0_TESTS}"}
    if enforce_grid_cap and gid != "G0_P0" and cnt > MAX_TESTS_PER_GRID:
        return {"metric": f"per_grid_counts.{gid}", "baseline_value": MAX_TESTS_PER_GRID, "current_value": cnt, "direction": "lower_is_better", "message": f"Cap griglia {gid} superato: {cnt} > {MAX_TESTS_PER_GRID}"}
    return None


def _eval_per_grid_bounds(effective_metrics: Dict[str, Any], *, schema_version: Any = 4) -> List[Dict[str, Any]]:
    """Verifica i tetti <= 150 (solo < 4.3), <= 30 per G0_P0, chiavi note e valori finiti >= 0."""
    if (pgc := effective_metrics.get("per_grid_counts")) is None:
        return []
    if not isinstance(pgc, dict):
        return [{"metric": "per_grid_counts", "baseline_value": "DICT", "current_value": type(pgc).__name__, "direction": "bounded_interval", "message": "per_grid_counts deve essere un dizionario."}]
    enforce_grid_cap = parse_schema_version_tuple(schema_version, (4, 0)) < (4, 3)
    return list(filter(None, (_validate_single_grid_count(str(k), raw_cnt, enforce_grid_cap=enforce_grid_cap) for k, raw_cnt in pgc.items())))


def _append_unique_regressions(regressions: List[Dict[str, Any]], extra: List[Dict[str, Any]]) -> None:
    seen = {str(r.get("metric") or "") for r in regressions}
    for item in extra:
        m = str(item.get("metric") or "")
        if not m or m not in seen:
            regressions.append(item)
            if m:
                seen.add(m)


def _compare_metric_regressions(
    baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any], allow_ratchet_down: bool,
    *, grid_mode: bool = False, min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    min_comb_floor: float = 85.0, min_branch_floor: float = 75.0, allow_coverage_jitter: bool = True,
    schema_v3_bounded: bool = False, schema_v4_lean: bool = False, profile: str = "hub_lean",
    schema_version: Any = 4, min_stmt_floor: float = 0.0, monkeypatch_mandatory: bool = False,
    duration_ceiling_s: Optional[float] = None, baseline_os: Optional[str] = None, cov_only_pass: bool = False,
) -> List[Dict[str, Any]]:
    cov_jitter = _effective_coverage_jitter_pct(baseline_os)
    regressions = _collect_missing_required_metrics(baseline_metrics, effective_metrics, profile=profile, schema_version=schema_version, monkeypatch_mandatory=monkeypatch_mandatory, cov_only_pass=cov_only_pass)
    for metric_key, raw_curr in effective_metrics.items():
        if (reg := _eval_single_regression(metric_key, raw_curr, baseline_metrics, effective_metrics, allow_ratchet_down, grid_mode=grid_mode, min_tests_floor=min_tests_floor, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor, allow_coverage_jitter=allow_coverage_jitter, schema_v3_bounded=schema_v3_bounded, schema_v4_lean=schema_v4_lean, profile=profile, min_stmt_floor=min_stmt_floor, duration_ceiling_s=duration_ceiling_s, schema_version=schema_version, coverage_jitter_pct=cov_jitter)) is not None:
            regressions.append(reg)
    _append_unique_regressions(regressions, _eval_coverage_duration_bound(effective_metrics, duration_ceiling_s=duration_ceiling_s))
    _append_unique_regressions(regressions, _eval_monkeypatch_density_bound(effective_metrics, schema_v4_lean=schema_v4_lean, profile=profile, schema_version=schema_version))
    if parse_schema_version_tuple(schema_version, (0, 0)) >= (5, 0):
        _append_unique_regressions(regressions, _eval_v5_diff_coverage_bounds(baseline_metrics, effective_metrics, profile=profile, schema_version=schema_version))
    if grid_mode or "per_grid_counts" in effective_metrics:
        regressions.extend(_eval_per_grid_bounds(effective_metrics, schema_version=schema_version))
    return regressions


def _gate_fail(metric: str, base_val: Any, curr_val: Any, direction: str, msg: str, summary: str) -> dict:
    return {"status": "REJECTED", "verdict": "FAIL", "message": summary, "regressions": [{"metric": metric, "baseline_value": base_val, "current_value": curr_val, "direction": direction, "message": msg}]}


def _first_non_finite_gate(pairs: Tuple[Tuple[str, Any], ...], direction: str = "higher_is_better") -> Optional[dict]:
    for k_name, v_arg in pairs:
        if v_arg is not None and not _is_finite_num(v_arg):
            return _gate_fail(k_name, "FINITE", repr(v_arg), direction, f"Metrica {k_name} non finita (NaN/Inf): {v_arg!r}.", f"Aggiornamento rifiutato: {k_name} non finito ({v_arg!r}).")
    return None


def _check_test_floor_and_rate(tot_val: Optional[float], pass_val: Optional[float], rate_val: Optional[float], min_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR) -> Optional[dict]:
    if (nf := _first_non_finite_gate((("total_golden_tests", tot_val), ("unit_tests_passed", pass_val), ("pass_rate_pct", rate_val)))) is not None:
        return nf
    if tot_val is not None and tot_val < min_floor:
        return _gate_fail("total_golden_tests", min_floor, tot_val, "higher_is_better", f"total_tests ({int(tot_val)}) < {min_floor}", f"Aggiornamento rifiutato: total_tests={int(tot_val)} < {min_floor}.")
    if tot_val is not None and pass_val is not None and pass_val != tot_val:
        comp_rate = round((pass_val / tot_val) * 100.0, 2) if tot_val > 0 else 0.0
        return _gate_fail("pass_rate_pct", 100.0, comp_rate, "higher_is_better", "Richiesto pass_rate == 100.0%.", f"Aggiornamento rifiutato: pass_rate={comp_rate}% != 100.0%.")
    if rate_val is not None and round(rate_val, 4) < 100.0 and not (min_floor == 0 and tot_val == 0 and (pass_val is None or pass_val == 0) and round(rate_val, 4) == 0.0):
        return _gate_fail("pass_rate_pct", 100.0, rate_val, "higher_is_better", "Richiesto pass_rate == 100.0%.", f"Aggiornamento rifiutato: pass_rate={rate_val}% != 100.0%.")
    return None


def _check_zero_fail_and_skip(fail_val: Optional[float], skip_val: Optional[float]) -> Optional[dict]:
    if (nf := _first_non_finite_gate((("failed_tests", fail_val), ("tests_skipped", skip_val)), "lower_is_better")) is not None:
        return nf
    if fail_val is not None and fail_val > 0:
        return _gate_fail("failed_tests", 0, fail_val, "lower_is_better", "Zero test falliti richiesti.", f"Aggiornamento rifiutato: failed_tests={int(fail_val)} > 0.")
    if skip_val is not None and skip_val > 0:
        return _gate_fail("tests_skipped", 0, skip_val, "lower_is_better", "Zero test skippati richiesti.", f"Aggiornamento rifiutato: tests_skipped={int(skip_val)} > 0.")
    return None


def _check_nonneg_durations_gate(metrics: dict) -> Optional[dict]:
    for dk in ("pytest_duration_s", "pytest_coverage_duration_s"):
        dv = _extract_numeric_metric(metrics, dk)
        if dv is not None and dv < 0.0:
            return _gate_fail(dk, 0.0, dv, "lower_is_better", f"Durata negativa vietata: {dk}={dv}.", f"Aggiornamento rifiutato: {dk}={dv} < 0.0.")
    return None


def _validate_legitimate_update_gate(metrics: dict, min_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR) -> Optional[dict]:
    if not isinstance(metrics, dict):
        return {"status": "REJECTED", "verdict": "FAIL", "message": "Metriche di aggiornamento non valide.", "regressions": []}
    if bad_nf := find_non_finite_metric_keys(metrics):
        return _gate_fail(bad_nf[0], "FINITE", "NON_FINITE", "higher_is_better", f"Metrica {bad_nf[0]} non finita (NaN/Inf).", f"Aggiornamento rifiutato: metriche non finite ({', '.join(bad_nf)}).")
    tot_val = _extract_numeric_metric(metrics, "total_golden_tests", "unit_tests_total")
    pass_val = _extract_numeric_metric(metrics, "unit_tests_passed")
    rate_val = _extract_numeric_metric(metrics, "pass_rate_pct", "unit_tests_pass_pct", "unit_tests_pass_rate")
    fail_val = _extract_numeric_metric(metrics, "failed_tests", "tests_failed")
    skip_val = _extract_numeric_metric(metrics, "tests_skipped", "skipped_tests")
    return _check_test_floor_and_rate(tot_val, pass_val, rate_val, min_floor=min_floor) or _check_zero_fail_and_skip(fail_val, skip_val) or _check_nonneg_durations_gate(metrics)


def _is_below_floor(effective_metrics: Dict[str, Any], floor: float, *keys: str) -> bool:
    val = _extract_numeric_metric(effective_metrics, *keys)
    return val is not None and val < floor


def _has_passing_coverage_floors(effective_metrics: Dict[str, Any], min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR, min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR) -> bool:
    """Verifica i floor costituzionali minimi di copertura se presenti nel payload."""
    return not (
        _is_below_floor(effective_metrics, min_comb_floor, "combined_coverage_pct")
        or _is_below_floor(effective_metrics, min_comb_floor, "statement_coverage_pct")
        or _is_below_floor(effective_metrics, min_branch_floor, "true_branch_coverage_pct", "branch_coverage_pct")
    )


def _has_passing_rate_and_zeros(
    effective_metrics: Dict[str, Any], *, schema_v4_lean: bool = False, duration_ceiling_s: Optional[float] = None,
    profile: str = "hub_lean", min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR, schema_version: Any = 4,
) -> bool:
    """Verifica pass_rate == 100%, zero failed_tests/tests_skipped e duration entro budget non-negativo."""
    rate_val = _extract_numeric_metric(effective_metrics, "pass_rate_pct", "unit_tests_pass_pct")
    zero_py_fe = _is_zero_py_fe_external_app(effective_metrics, profile, min_tests_floor)
    if rate_val is not None and round(rate_val, 4) < 100.0 and not (zero_py_fe and round(rate_val, 4) == 0.0):
        return False
    fail_val = _extract_numeric_metric(effective_metrics, "failed_tests", "tests_failed")
    skip_val = _extract_numeric_metric(effective_metrics, "tests_skipped", "skipped_tests")
    if (fail_val is not None and fail_val > 0) or (skip_val is not None and skip_val > 0):
        return False
    if (dur_val := _extract_numeric_metric(effective_metrics, "pytest_duration_s")) is None:
        return True
    return 0.0 <= dur_val <= _duration_ceil_for_pytest(dur_val, effective_metrics, schema_v4_lean=schema_v4_lean, duration_ceiling_s=duration_ceiling_s, schema_version=schema_version)


def _ratchet_allows_test_count_key(
    current_val: float, effective_metrics: Dict[str, Any], *,
    min_tests_floor: int = MIN_GOLDEN_TESTS_FLOOR, min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR, schema_v4_lean: bool = True,
    schema_version: Any = "4.2", profile: str = "hub_lean",
) -> bool:
    """Verifica i floor costituzionali dei test prima di autorizzare allow_ratchet_down."""
    if not _is_finite_number(current_val) or float(current_val) < min_tests_floor:
        return False
    tot_val = _extract_numeric_metric(effective_metrics, "total_golden_tests", "unit_tests_total")
    pass_val = _extract_numeric_metric(effective_metrics, "unit_tests_passed")
    if tot_val is not None and (tot_val < min_tests_floor or (pass_val is not None and pass_val != tot_val)):
        return False
    return _has_passing_rate_and_zeros(effective_metrics, schema_v4_lean=schema_v4_lean, profile=profile, min_tests_floor=min_tests_floor, schema_version=schema_version) and _has_passing_coverage_floors(effective_metrics, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor)


def _ratchet_allows_coverage_key(metric_key: str, current_val: float, effective_metrics: Dict[str, Any], *, min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR, min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR) -> bool:
    """Consente ricalibrazione coverage nel rispetto dei floor attivi."""
    if not _is_finite_number(current_val):
        return False
    comb_val = _extract_numeric_metric(effective_metrics, "combined_coverage_pct")
    if comb_val is not None and comb_val < min_comb_floor:
        return False
    return float(current_val) >= (min_branch_floor if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct") else min_comb_floor)


def _allows_authorized_ratchet_down(
    metric_key: str, current_val: float, effective_metrics: Dict[str, Any], *,
    min_tests_floor: int = MIN_GOLDEN_TESTS_FLOOR, min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR, schema_v4_lean: bool = True,
    schema_version: Any = "4.2", profile: str = "hub_lean",
) -> bool:
    """Consente allow_ratchet_down solo nel rispetto dei floor costituzionali attivi."""
    if not _is_finite_number(current_val):
        return False
    if metric_key == "skills_audited":
        return float(current_val) > 0
    if metric_key in RECALIBRATED_COUNT_KEYS:
        return _ratchet_allows_test_count_key(current_val, effective_metrics, min_tests_floor=min_tests_floor, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor, schema_v4_lean=schema_v4_lean, schema_version=schema_version, profile=profile)
    if metric_key == "pytest_duration_s":
        dur_ceil = _effective_duration_ceil(schema_v4_lean, schema_version=schema_version) if schema_v4_lean else V4_2_PYTEST_DURATION_CEIL
        return 0.0 <= float(current_val) <= dur_ceil
    if metric_key in _RATCHET_DOWN_COVERAGE_KEYS:
        return _ratchet_allows_coverage_key(metric_key, current_val, effective_metrics, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor)
    return False


def _load_existing_base_metrics(baseline_path: str) -> Dict[str, Any]:
    try:
        baseline = _facade_attr("load_baseline", load_baseline)(baseline_path)
    except (OSError, ValueError):
        return {}
    return extract_baseline_metrics_v1_fallback(baseline) if isinstance(baseline, dict) else {}


def _resolve_recal_profile_floors_and_ceil(baseline_path: str) -> Tuple[float, float, float]:
    try:
        bl_obj = _facade_attr("load_baseline", load_baseline)(baseline_path)
    except (OSError, ValueError):
        bl_obj = None
    bl_dict = bl_obj if isinstance(bl_obj, dict) else None
    prof = resolve_project_profile(bl_dict, baseline_path)
    if prof == "external_app":
        return 0.0, 0.0, V4_2_PYTEST_DURATION_CEIL
    _min_t, min_c, min_b, _g = resolve_effective_floors(baseline_path)
    sv = bl_dict.get("schema_version") if bl_dict is not None else "4.2"
    sv_t = parse_schema_version_tuple(sv, (4, 2))
    dur_ceil = LEAN_KERNEL_PYTEST_DURATION_CEIL if (4, 0) <= sv_t < (4, 2) else V4_2_PYTEST_DURATION_CEIL
    return min_c, min_b, dur_ceil


def _check_single_cov_floor(cov_k: str, cov_v: Any, cov_fl: float) -> Optional[dict]:
    if cov_v is not None and (not _is_finite_number(cov_v) or float(cov_v) < cov_fl):
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Ricalibrazione rifiutata: {cov_k}={cov_v} (< {cov_fl} o non finito).", "regressions": []}
    return None


def _attach_optional_cov_metrics(
    recal_metrics: Dict[str, Any], base_metrics: Dict[str, Any], combined_coverage_pct: Optional[float],
    statement_coverage_pct: Optional[float], true_branch_coverage_pct: Optional[float], min_comb_floor: float, min_branch_floor: float,
) -> Optional[dict]:
    errs = (_check_single_cov_floor(k, v, fl) for k, v, fl in (("combined_coverage_pct", combined_coverage_pct, min_comb_floor), ("statement_coverage_pct", statement_coverage_pct, min_comb_floor), ("true_branch_coverage_pct", true_branch_coverage_pct, min_branch_floor)))
    if (err := next(filter(None, errs), None)) is not None:
        return err
    for k, v, req_base in (("combined_coverage_pct", combined_coverage_pct, False), ("statement_coverage_pct", statement_coverage_pct, True), ("true_branch_coverage_pct", true_branch_coverage_pct, True)):
        if v is not None and (not req_base or not base_metrics or k in base_metrics):
            recal_metrics[k] = float(v)
    return None


def _resolve_recal_upd_kwargs(
    upd_fn: Any, allow_ratchet_down: bool, reason: Optional[str], governance_token: Optional[str] = None,
    require_governance_auth: bool = False, governance_already_authorized: bool = False,
) -> Dict[str, Any]:
    params: Mapping[str, Any] = {}
    try:
        params = inspect.signature(upd_fn).parameters
        has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        has_var = False
    cand = (("allow_ratchet_down", allow_ratchet_down, True), ("reason", reason, bool(reason)), ("governance_token", governance_token, governance_token is not None), ("require_governance_auth", True, require_governance_auth), ("governance_already_authorized", True, governance_already_authorized))
    return {k: v for k, v, cond in cand if cond and (has_var or k in params)}


def _validate_recal_scalar_inputs(
    target_golden_tests: int, pytest_duration_s: Optional[float], dur_ceil: float, monkeypatch_density: Optional[float],
) -> Optional[dict]:
    if not _is_finite_number(target_golden_tests):
        return {"status": "REJECTED", "verdict": "FAIL", "message": "Ricalibrazione rifiutata: target_golden_tests non finito.", "regressions": []}
    if pytest_duration_s is not None and (not _is_finite_number(pytest_duration_s) or float(pytest_duration_s) < 0.0 or float(pytest_duration_s) > dur_ceil):
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Ricalibrazione rifiutata: pytest_duration_s={pytest_duration_s} (< 0, > {dur_ceil}s o non finito).", "regressions": []}
    if monkeypatch_density is not None and (not _is_finite_number(monkeypatch_density) or float(monkeypatch_density) < 0.0 or float(monkeypatch_density) > MAX_MONKEYPATCH_DENSITY_CEIL):
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Ricalibrazione rifiutata: monkeypatch_density={monkeypatch_density} fuori banda [0..{MAX_MONKEYPATCH_DENSITY_CEIL}].", "regressions": []}
    return None


def _build_and_apply_recalibration(
    baseline_path: str, target_golden_tests: int, allow_ratchet_down: bool, pytest_duration_s: Optional[float],
    combined_coverage_pct: Optional[float], update_fn: Optional[Callable[..., dict]] = None, *,
    statement_coverage_pct: Optional[float] = None, true_branch_coverage_pct: Optional[float] = None,
    monkeypatch_density: Optional[float] = None, reason: Optional[str] = None,
    governance_token: Optional[str] = None, require_governance_auth: bool = False, governance_already_authorized: bool = False,
) -> dict:
    """Costruisce il payload di ricalibrazione Schema v2 completo (incluse stmt/branch/monkeypatch) e aggiorna il baseline."""
    min_comb_floor, min_branch_floor, dur_ceil = _resolve_recal_profile_floors_and_ceil(baseline_path)
    if (val_err := _validate_recal_scalar_inputs(target_golden_tests, pytest_duration_s, dur_ceil, monkeypatch_density)) is not None:
        return val_err
    base_metrics = _load_existing_base_metrics(baseline_path)
    recal_metrics: Dict[str, Any] = {
        "total_golden_tests": target_golden_tests, "unit_tests_total": target_golden_tests,
        "unit_tests_passed": target_golden_tests, "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0,
    }
    if (cov_err := _attach_optional_cov_metrics(recal_metrics, base_metrics, combined_coverage_pct, statement_coverage_pct, true_branch_coverage_pct, min_comb_floor, min_branch_floor)) is not None:
        return cov_err
    sast_val = _extract_numeric_metric(base_metrics, "sast_critical_violations")
    if sast_val is not None and sast_val == 0:
        recal_metrics["sast_critical_violations"] = 0
    if pytest_duration_s is not None:
        recal_metrics["pytest_duration_s"] = float(pytest_duration_s)
    if monkeypatch_density is not None:
        recal_metrics["monkeypatch_density"] = float(monkeypatch_density)
    if (upd_fn := _facade_attr("update_baseline_metrics", update_fn)) is None:
        return {"status": "REJECTED", "verdict": "FAIL", "message": "update_baseline_metrics non disponibile.", "regressions": []}
    return upd_fn(baseline_path, recal_metrics, **_resolve_recal_upd_kwargs(upd_fn, allow_ratchet_down, reason, governance_token, require_governance_auth, governance_already_authorized))
