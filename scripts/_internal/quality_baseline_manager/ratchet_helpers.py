# -*- coding: utf-8 -*-
"""Helper di sanitizzazione metriche, regressioni Ratchet e gate di aggiornamento per ratchet_core."""

from __future__ import annotations

import math
import operator
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from _internal.quality_baseline_manager.constants import (
    ALLOWED_GRID_IDS,
    BOUNDED_COUNT_KEYS,
    CONSTITUTIONAL_GOLDEN_FLOOR,
    LOWER_IS_BETTER_KEYS,
    MAX_P0_TESTS,
    MAX_PYTEST_COVERAGE_DURATION_CEIL,
    MAX_PYTEST_DURATION_CEIL,
    MAX_TESTS_PER_GRID,
    MAX_TOTAL_TESTS_CEIL,
    REQUIRED_RATCHET_KEYS,
    _extract_numeric_metric,
    find_non_finite_metric_keys,
)
from _internal.quality_baseline_manager.recalibrate_helpers import _allows_authorized_ratchet_down

_DIRECTION_SPECS = {
    "lower_is_better": ("threshold_max", operator.gt, "peggiorata", "<="),
    "higher_is_better": ("threshold_min", operator.lt, "regredita", ">="),
}
COVERAGE_JITTER_TOLERANCE_PCT = 0.05
_COVERAGE_JITTER_KEYS: FrozenSet[str] = frozenset({
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "combined_coverage_pct",
    "branch_coverage_pct",
})


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _non_finite_reg(metric_key: str, bound: Any, raw_val: Any, direction: str = "higher_is_better") -> Dict[str, Any]:
    return {
        "metric": metric_key, "baseline_value": bound, "current_value": repr(raw_val),
        "direction": direction, "error_code": "NON_FINITE_METRIC",
        "message": f"Metrica {metric_key} non finita (NaN/Inf): {raw_val!r}.",
    }


def _metric_bound(base_info: Any, bound_key: str, fallback: Any) -> Any:
    return base_info.get(bound_key, fallback) if isinstance(base_info, dict) else fallback


def _mirror_pass_rate_aliases(clean: Dict[str, Any]) -> None:
    if "pass_rate_pct" in clean and "unit_tests_pass_pct" not in clean:
        clean["unit_tests_pass_pct"] = clean["pass_rate_pct"]
    elif "unit_tests_pass_pct" in clean and "pass_rate_pct" not in clean:
        clean["pass_rate_pct"] = clean["unit_tests_pass_pct"]


def _sanitize_and_expand_metrics(current_metrics: Any) -> Dict[str, Any]:
    clean: Dict[str, Any] = {
        k: v
        for k, v in (current_metrics.items() if isinstance(current_metrics, dict) else [])
        if k not in ("__recalibrate_authorized__", "_recalibrated")
    }
    _mirror_pass_rate_aliases(clean)
    return clean


def _required_keys_for_eval(baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any]) -> List[str]:
    keys = list(REQUIRED_RATCHET_KEYS)
    mut_active = effective_metrics.get("mutation_active") is True
    has_mut = mut_active or "diff_mutation_kill_rate" in baseline_metrics
    if has_mut and (mut_active or "diff_mutation_kill_rate" in effective_metrics):
        keys.append("diff_mutation_kill_rate")
    return keys


def _is_key_applicable(req_key: str, baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any]) -> bool:
    if req_key in baseline_metrics:
        return True
    return req_key == "diff_mutation_kill_rate" and effective_metrics.get("mutation_active") is True


def _collect_missing_required_metrics(baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any]) -> List[Dict[str, Any]]:
    missing: List[Dict[str, Any]] = []
    for req_key in _required_keys_for_eval(baseline_metrics, effective_metrics):
        if _is_key_applicable(req_key, baseline_metrics, effective_metrics) and _extract_numeric_metric(effective_metrics, req_key) is None:
            base_info = baseline_metrics.get(req_key)
            base_val = base_info.get("value") if isinstance(base_info, dict) else base_info
            missing.append({
                "metric": req_key, "baseline_value": base_val, "current_value": None,
                "error_code": "MISSING_REQUIRED_METRIC", "message": f"MISSING_REQUIRED_METRIC: chiave obbligatoria '{req_key}' mancante.",
            })
    return missing


def _eval_bounded_grid_count(metric_key: str, current_val: float, min_floor: int) -> Optional[Dict[str, Any]]:
    """Valida il conteggio test in modalita griglie chiuse [min_floor .. 1050]."""
    if min_floor <= current_val <= MAX_TOTAL_TESTS_CEIL:
        return None
    return {
        "metric": metric_key, "baseline_value": f"[{min_floor}..{MAX_TOTAL_TESTS_CEIL}]",
        "current_value": current_val, "direction": "bounded_interval",
        "message": f"Metrica {metric_key} fuori banda Grid-7 ({current_val} vs [{min_floor}..{MAX_TOTAL_TESTS_CEIL}]).",
    }


def _has_valid_coverage_duration(effective_metrics: Dict[str, Any]) -> bool:
    if "pytest_coverage_duration_s" not in effective_metrics:
        return False
    cov_dur = _extract_numeric_metric(effective_metrics, "pytest_coverage_duration_s")
    return cov_dur is not None and 0.0 <= cov_dur <= MAX_PYTEST_COVERAGE_DURATION_CEIL


def _duration_ceil_for_pytest(current_val: Any, effective_metrics: Dict[str, Any]) -> float:
    if not _is_finite_num(current_val) or not _has_valid_coverage_duration(effective_metrics):
        return MAX_PYTEST_DURATION_CEIL
    cov_dur = _extract_numeric_metric(effective_metrics, "pytest_coverage_duration_s")
    if cov_dur is not None and math.isclose(float(current_val), float(cov_dur), rel_tol=0.0, abs_tol=1e-6):
        return MAX_PYTEST_COVERAGE_DURATION_CEIL
    return MAX_PYTEST_DURATION_CEIL


def _eval_coverage_duration_bound(effective_metrics: Dict[str, Any]) -> List[Dict[str, Any]]:
    if "pytest_coverage_duration_s" not in effective_metrics:
        return []
    raw_val = _metric_bound(effective_metrics.get("pytest_coverage_duration_s"), "value", effective_metrics.get("pytest_coverage_duration_s"))
    if not _is_finite_num(raw_val):
        return [_non_finite_reg("pytest_coverage_duration_s", MAX_PYTEST_COVERAGE_DURATION_CEIL, raw_val, "lower_is_better")]
    fval = float(raw_val)
    if fval < 0.0 or fval > MAX_PYTEST_COVERAGE_DURATION_CEIL:
        return [{"metric": "pytest_coverage_duration_s", "baseline_value": MAX_PYTEST_COVERAGE_DURATION_CEIL, "current_value": fval, "direction": "lower_is_better", "message": f"Metrica pytest_coverage_duration_s fuori budget (0..{MAX_PYTEST_COVERAGE_DURATION_CEIL}s): {fval}."}]
    return []


def _is_non_finite_scalar(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and not math.isfinite(float(val))


def _is_invalid_metric_val(metric_key: str, current_val: Any, baseline_metrics: Dict[str, Any]) -> bool:
    if _is_non_finite_scalar(current_val):
        return True
    if metric_key in baseline_metrics and current_val is not None:
        base_val = _metric_bound(baseline_metrics[metric_key], "value", baseline_metrics[metric_key])
        return _is_finite_num(base_val) and not _is_finite_num(current_val)
    return False


def _eval_ratchet_or_bounded_grid(
    metric_key: str, current_val: Any, baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool, grid_mode: bool, min_tests_floor: int, min_comb_floor: float, min_branch_floor: float,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if _is_invalid_metric_val(metric_key, current_val, baseline_metrics):
        return True, _non_finite_reg(metric_key, "FINITE", current_val)
    if not _is_finite_num(current_val) or metric_key not in baseline_metrics:
        return True, None
    if allow_ratchet_down and _allows_authorized_ratchet_down(
        metric_key, float(current_val), effective_metrics,
        min_tests_floor=min_tests_floor, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor,
    ):
        return True, None
    if grid_mode and metric_key in BOUNDED_COUNT_KEYS:
        b_err = _eval_bounded_grid_count(metric_key, float(current_val), min_tests_floor)
        return (True, b_err) if b_err is not None else (False, None)
    return False, None


def _resolve_reg_direction_and_bound(
    metric_key: str, base_info: Any, current_val: Any, effective_metrics: Dict[str, Any],
) -> Tuple[Any, Optional[Tuple[Any, ...]], Any, Optional[Dict[str, Any]]]:
    base_val = _metric_bound(base_info, "value", base_info)
    default_dir = "lower_is_better" if metric_key in LOWER_IS_BETTER_KEYS else "higher_is_better"
    direction = _metric_bound(base_info, "direction", default_dir)
    if not (spec := _DIRECTION_SPECS.get(direction)):
        return base_val, None, None, None
    bound = _metric_bound(base_info, spec[0], base_val)
    if not _is_finite_num(bound):
        return base_val, spec, bound, _non_finite_reg(metric_key, bound, current_val, direction)
    if metric_key == "pytest_duration_s":
        bound = max(float(bound), _duration_ceil_for_pytest(current_val, effective_metrics))
    elif metric_key == "pytest_coverage_duration_s":
        bound = max(float(bound), MAX_PYTEST_COVERAGE_DURATION_CEIL)
    return base_val, spec, bound, None


def _is_bound_violation(
    metric_key: str, current_val: Any, bound: Any, spec: Tuple[Any, ...], direction: str,
    min_comb_floor: float, min_branch_floor: float, allow_coverage_jitter: bool = True,
) -> bool:
    if (
        allow_coverage_jitter
        and direction == "higher_is_better"
        and metric_key in _COVERAGE_JITTER_KEYS
        and _is_finite_num(current_val)
        and _is_finite_num(bound)
    ):
        const_floor = min_branch_floor if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct") else min_comb_floor
        eff_bound = max(float(const_floor), round(float(bound) - COVERAGE_JITTER_TOLERANCE_PCT, 6))
        if float(current_val) >= eff_bound - 1e-9:
            return False
    return bool(spec[1](current_val, bound))


def _eval_grid_or_bound_regression(
    metric_key: str, current_val: Any, base_val: Any, spec: Tuple[Any, ...], bound: Any,
    direction: str, grid_mode: bool, allow_ratchet_down: bool,
    *, min_comb_floor: float = 85.0, min_branch_floor: float = 75.0, allow_coverage_jitter: bool = True,
) -> Optional[Dict[str, Any]]:
    if grid_mode and metric_key in BOUNDED_COUNT_KEYS and not allow_ratchet_down and _is_finite_num(base_val) and float(current_val) < float(base_val):
        return {"metric": metric_key, "baseline_value": base_val, "current_value": current_val, "direction": direction, "message": f"Metrica {metric_key} {spec[2]}: {base_val} -> {current_val} (atteso >= {base_val})"}
    if not _is_bound_violation(metric_key, current_val, bound, spec, direction, min_comb_floor, min_branch_floor, allow_coverage_jitter=allow_coverage_jitter):
        return None
    return {"metric": metric_key, "baseline_value": bound, "current_value": current_val, "direction": direction, "message": f"Metrica {metric_key} {spec[2]}: {bound} -> {current_val} (atteso {spec[3]} {bound})"}


def _eval_single_regression(
    metric_key: str, raw_curr: Any, baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any], allow_ratchet_down: bool,
    *, grid_mode: bool = False, min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    min_comb_floor: float = 85.0, min_branch_floor: float = 75.0, allow_coverage_jitter: bool = True,
) -> Optional[Dict[str, Any]]:
    current_val = _metric_bound(raw_curr, "value", raw_curr)
    handled, short_res = _eval_ratchet_or_bounded_grid(
        metric_key, current_val, baseline_metrics, effective_metrics, allow_ratchet_down, grid_mode, min_tests_floor, min_comb_floor, min_branch_floor
    )
    if handled:
        return short_res
    base_val, spec, bound, bound_err = _resolve_reg_direction_and_bound(
        metric_key, baseline_metrics[metric_key], current_val, effective_metrics
    )
    if bound_err is not None or spec is None:
        return bound_err
    default_dir = "lower_is_better" if metric_key in LOWER_IS_BETTER_KEYS else "higher_is_better"
    direction = _metric_bound(baseline_metrics[metric_key], "direction", default_dir)
    return _eval_grid_or_bound_regression(
        metric_key, current_val, base_val, spec, bound, direction, grid_mode, allow_ratchet_down,
        min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor, allow_coverage_jitter=allow_coverage_jitter,
    )


def _validate_single_grid_count(gid: str, raw_cnt: Any) -> Optional[Dict[str, Any]]:
    if gid not in ALLOWED_GRID_IDS:
        return {"metric": f"per_grid_counts.{gid}", "baseline_value": sorted(ALLOWED_GRID_IDS), "current_value": gid, "direction": "bounded_interval", "message": f"Grid ID sconosciuto in per_grid_counts: {gid!r}."}
    if not _is_finite_num(raw_cnt):
        return _non_finite_reg(f"per_grid_counts.{gid}", "FINITE_NONNEG", raw_cnt, "lower_is_better")
    cnt_f = float(raw_cnt)
    if cnt_f < 0.0:
        return {"metric": f"per_grid_counts.{gid}", "baseline_value": 0, "current_value": cnt_f, "direction": "higher_is_better", "message": f"Conteggio negativo per_grid_counts.{gid}: {cnt_f}."}
    cnt = int(cnt_f)
    if gid == "G0_P0" and cnt > MAX_P0_TESTS:
        return {"metric": "per_grid_counts.G0_P0", "baseline_value": MAX_P0_TESTS, "current_value": cnt, "direction": "lower_is_better", "message": f"Sub-cap G0_P0 superato: {cnt} > {MAX_P0_TESTS}"}
    if gid != "G0_P0" and cnt > MAX_TESTS_PER_GRID:
        return {"metric": f"per_grid_counts.{gid}", "baseline_value": MAX_TESTS_PER_GRID, "current_value": cnt, "direction": "lower_is_better", "message": f"Cap griglia {gid} superato: {cnt} > {MAX_TESTS_PER_GRID}"}
    return None


def _eval_per_grid_bounds(effective_metrics: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Verifica i tetti <= 150 per singola griglia, <= 30 per G0_P0, chiavi note e valori finiti >= 0."""
    pgc = effective_metrics.get("per_grid_counts")
    if pgc is None:
        return []
    if not isinstance(pgc, dict):
        return [{"metric": "per_grid_counts", "baseline_value": "DICT", "current_value": type(pgc).__name__, "direction": "bounded_interval", "message": "per_grid_counts deve essere un dizionario."}]
    return list(filter(None, (_validate_single_grid_count(str(k), raw_cnt) for k, raw_cnt in pgc.items())))


def _compare_metric_regressions(
    baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any], allow_ratchet_down: bool,
    *, grid_mode: bool = False, min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    min_comb_floor: float = 85.0, min_branch_floor: float = 75.0, allow_coverage_jitter: bool = True,
) -> List[Dict[str, Any]]:
    regressions = _collect_missing_required_metrics(baseline_metrics, effective_metrics)
    for metric_key, raw_curr in effective_metrics.items():
        if (reg := _eval_single_regression(
            metric_key, raw_curr, baseline_metrics, effective_metrics, allow_ratchet_down,
            grid_mode=grid_mode, min_tests_floor=min_tests_floor,
            min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor,
            allow_coverage_jitter=allow_coverage_jitter,
        )) is not None:
            regressions.append(reg)
    regressions.extend(_eval_coverage_duration_bound(effective_metrics))
    if grid_mode or "per_grid_counts" in effective_metrics:
        regressions.extend(_eval_per_grid_bounds(effective_metrics))
    return regressions


def _gate_fail(metric: str, base_val: Any, curr_val: Any, direction: str, msg: str, summary: str) -> dict:
    return {"status": "REJECTED", "verdict": "FAIL", "message": summary, "regressions": [{"metric": metric, "baseline_value": base_val, "current_value": curr_val, "direction": direction, "message": msg}]}


def _check_finite_gate_arg(name: str, val: Any, direction: str = "higher_is_better") -> Optional[dict]:
    if val is None or _is_finite_num(val):
        return None
    return _gate_fail(name, "FINITE", repr(val), direction, f"Metrica {name} non finita (NaN/Inf): {val!r}.", f"Aggiornamento rifiutato: {name} non finito ({val!r}).")


def _first_non_finite_gate(pairs: Tuple[Tuple[str, Any], ...], direction: str = "higher_is_better") -> Optional[dict]:
    return next(filter(None, (_check_finite_gate_arg(k_name, v_arg, direction) for k_name, v_arg in pairs)), None)


def _check_test_floor_and_rate(
    tot_val: Optional[float], pass_val: Optional[float], rate_val: Optional[float], min_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
) -> Optional[dict]:
    if (nf := _first_non_finite_gate((("total_golden_tests", tot_val), ("unit_tests_passed", pass_val), ("pass_rate_pct", rate_val)))) is not None:
        return nf
    if tot_val is not None and tot_val < min_floor:
        return _gate_fail("total_golden_tests", min_floor, tot_val, "higher_is_better", f"total_tests ({int(tot_val)}) < {min_floor}", f"Aggiornamento rifiutato: total_tests={int(tot_val)} < {min_floor}.")
    if tot_val is not None and pass_val is not None and pass_val != tot_val:
        comp_rate = round((pass_val / tot_val) * 100.0, 2) if tot_val > 0 else 0.0
        return _gate_fail("pass_rate_pct", 100.0, comp_rate, "higher_is_better", "Richiesto pass_rate == 100.0%.", f"Aggiornamento rifiutato: pass_rate={comp_rate}% != 100.0%.")
    if rate_val is not None and round(rate_val, 4) < 100.0:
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
    return _check_test_floor_and_rate(tot_val, pass_val, rate_val, min_floor=min_floor) or _check_zero_fail_and_skip(fail_val, skip_val)
