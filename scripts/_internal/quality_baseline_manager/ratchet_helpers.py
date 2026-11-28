# -*- coding: utf-8 -*-
"""Helper di sanitizzazione metriche, regressioni Ratchet e gate di aggiornamento per ratchet_core."""

from __future__ import annotations

import operator
from typing import Any, Dict, List, Optional, Tuple

from _internal.quality_baseline_manager.constants import (
    BOUNDED_COUNT_KEYS,
    CONSTITUTIONAL_GOLDEN_FLOOR,
    LOWER_IS_BETTER_KEYS,
    MAX_P0_TESTS,
    MAX_TESTS_PER_GRID,
    MAX_TOTAL_TESTS_CEIL,
    REQUIRED_RATCHET_KEYS,
    _extract_numeric_metric,
)
from _internal.quality_baseline_manager.recalibrate_helpers import _allows_authorized_ratchet_down

_DIRECTION_SPECS = {
    "lower_is_better": ("threshold_max", operator.gt, "peggiorata", "<="),
    "higher_is_better": ("threshold_min", operator.lt, "regredita", ">="),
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
    gt68_nested = clean.get("golden_tests_68")
    if isinstance(gt68_nested, dict):
        if "passed" in gt68_nested and "unit_tests_passed" not in clean:
            clean["unit_tests_passed"] = gt68_nested["passed"]
        if "total" in gt68_nested:
            clean.setdefault("unit_tests_total", gt68_nested["total"])
            clean.setdefault("total_golden_tests", gt68_nested["total"])
        if "pass_rate_pct" in gt68_nested:
            clean.setdefault("pass_rate_pct", gt68_nested["pass_rate_pct"])
            clean.setdefault("unit_tests_pass_pct", gt68_nested["pass_rate_pct"])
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


def _eval_bounded_grid_count(
    metric_key: str, current_val: float, min_floor: int
) -> Optional[Dict[str, Any]]:
    """Valida il conteggio test in modalita griglie chiuse [min_floor .. 1050]."""
    if min_floor <= current_val <= MAX_TOTAL_TESTS_CEIL:
        return None
    return {
        "metric": metric_key,
        "baseline_value": f"[{min_floor}..{MAX_TOTAL_TESTS_CEIL}]",
        "current_value": current_val,
        "direction": "bounded_interval",
        "message": f"Metrica {metric_key} fuori banda Grid-7 ({current_val} vs [{min_floor}..{MAX_TOTAL_TESTS_CEIL}]).",
    }


def _eval_ratchet_or_bounded_grid(
    metric_key: str, current_val: float, baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool, grid_mode: bool, min_tests_floor: int, min_comb_floor: float, min_branch_floor: float,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if not isinstance(current_val, (int, float)) or isinstance(current_val, bool) or metric_key not in baseline_metrics:
        return True, None
    if allow_ratchet_down and _allows_authorized_ratchet_down(
        metric_key, float(current_val), effective_metrics,
        min_tests_floor=min_tests_floor, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor,
    ):
        return True, None
    if grid_mode and metric_key in BOUNDED_COUNT_KEYS:
        return True, _eval_bounded_grid_count(metric_key, float(current_val), min_tests_floor)
    return False, None


def _eval_single_regression(
    metric_key: str, raw_curr: Any, baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any], allow_ratchet_down: bool,
    *, grid_mode: bool = False, min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    min_comb_floor: float = 85.0, min_branch_floor: float = 75.0,
) -> Optional[Dict[str, Any]]:
    current_val = _metric_bound(raw_curr, "value", raw_curr)
    handled, short_res = _eval_ratchet_or_bounded_grid(
        metric_key, current_val, baseline_metrics, effective_metrics, allow_ratchet_down, grid_mode, min_tests_floor, min_comb_floor, min_branch_floor
    )
    if handled:
        return short_res
    base_info = baseline_metrics[metric_key]
    base_val = _metric_bound(base_info, "value", base_info)
    default_dir = "lower_is_better" if metric_key in LOWER_IS_BETTER_KEYS else "higher_is_better"
    direction = _metric_bound(base_info, "direction", default_dir)
    if not (spec := _DIRECTION_SPECS.get(direction)):
        return None
    bound = _metric_bound(base_info, spec[0], base_val)
    if not spec[1](current_val, bound):
        return None
    return {"metric": metric_key, "baseline_value": bound, "current_value": current_val, "direction": direction, "message": f"Metrica {metric_key} {spec[2]}: {bound} -> {current_val} (atteso {spec[3]} {bound})"}


def _eval_per_grid_bounds(effective_metrics: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Verifica i tetti <= 150 per singola griglia e <= 30 per G0_P0 se presenti."""
    pgc = effective_metrics.get("per_grid_counts")
    if not isinstance(pgc, dict):
        return []
    out: List[Dict[str, Any]] = []
    for k, raw_cnt in pgc.items():
        if not isinstance(raw_cnt, (int, float)) or isinstance(raw_cnt, bool):
            continue
        cnt = int(raw_cnt)
        if str(k) == "G0_P0" and cnt > MAX_P0_TESTS:
            out.append({"metric": "per_grid_counts.G0_P0", "baseline_value": MAX_P0_TESTS, "current_value": cnt, "direction": "lower_is_better", "message": f"Sub-cap G0_P0 superato: {cnt} > {MAX_P0_TESTS}"})
        elif str(k) != "G0_P0" and cnt > MAX_TESTS_PER_GRID:
            out.append({"metric": f"per_grid_counts.{k}", "baseline_value": MAX_TESTS_PER_GRID, "current_value": cnt, "direction": "lower_is_better", "message": f"Cap griglia {k} superato: {cnt} > {MAX_TESTS_PER_GRID}"})
    return out


def _compare_metric_regressions(
    baseline_metrics: Dict[str, Any], effective_metrics: Dict[str, Any], allow_ratchet_down: bool,
    *, grid_mode: bool = False, min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    min_comb_floor: float = 85.0, min_branch_floor: float = 75.0,
) -> List[Dict[str, Any]]:
    regressions = _collect_missing_required_metrics(baseline_metrics, effective_metrics)
    for metric_key, raw_curr in effective_metrics.items():
        if (reg := _eval_single_regression(
            metric_key, raw_curr, baseline_metrics, effective_metrics, allow_ratchet_down,
            grid_mode=grid_mode, min_tests_floor=min_tests_floor,
            min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor,
        )) is not None:
            regressions.append(reg)
    if grid_mode:
        regressions.extend(_eval_per_grid_bounds(effective_metrics))
    return regressions


def _gate_fail(metric: str, base_val: Any, curr_val: Any, direction: str, msg: str, summary: str) -> dict:
    return {"status": "REJECTED", "verdict": "FAIL", "message": summary, "regressions": [{"metric": metric, "baseline_value": base_val, "current_value": curr_val, "direction": direction, "message": msg}]}


def _check_test_floor_and_rate(
    tot_val: Optional[float], pass_val: Optional[float], rate_val: Optional[float], min_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
) -> Optional[dict]:
    if tot_val is not None and tot_val < min_floor:
        return _gate_fail("total_golden_tests", min_floor, tot_val, "higher_is_better", f"total_tests ({int(tot_val)}) < {min_floor}", f"Aggiornamento rifiutato: total_tests={int(tot_val)} < {min_floor}.")
    if tot_val is not None and pass_val is not None and pass_val != tot_val:
        comp_rate = round((pass_val / tot_val) * 100.0, 2) if tot_val > 0 else 0.0
        return _gate_fail("pass_rate_pct", 100.0, comp_rate, "higher_is_better", "Richiesto pass_rate == 100.0%.", f"Aggiornamento rifiutato: pass_rate={comp_rate}% != 100.0%.")
    if rate_val is not None and round(rate_val, 4) < 100.0:
        return _gate_fail("pass_rate_pct", 100.0, rate_val, "higher_is_better", "Richiesto pass_rate == 100.0%.", f"Aggiornamento rifiutato: pass_rate={rate_val}% != 100.0%.")
    return None


def _check_zero_fail_and_skip(fail_val: Optional[float], skip_val: Optional[float]) -> Optional[dict]:
    if fail_val is not None and fail_val > 0:
        return _gate_fail("failed_tests", 0, fail_val, "lower_is_better", "Zero test falliti richiesti.", f"Aggiornamento rifiutato: failed_tests={int(fail_val)} > 0.")
    if skip_val is not None and skip_val > 0:
        return _gate_fail("tests_skipped", 0, skip_val, "lower_is_better", "Zero test skippati richiesti.", f"Aggiornamento rifiutato: tests_skipped={int(skip_val)} > 0.")
    return None


def _validate_legitimate_update_gate(metrics: dict, min_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR) -> Optional[dict]:
    if not isinstance(metrics, dict):
        return {"status": "REJECTED", "verdict": "FAIL", "message": "Metriche di aggiornamento non valide.", "regressions": []}
    tot_val = _extract_numeric_metric(metrics, "total_golden_tests", "unit_tests_total")
    pass_val = _extract_numeric_metric(metrics, "unit_tests_passed")
    rate_val = _extract_numeric_metric(metrics, "pass_rate_pct", "unit_tests_pass_pct", "unit_tests_pass_rate")
    fail_val = _extract_numeric_metric(metrics, "failed_tests", "tests_failed")
    skip_val = _extract_numeric_metric(metrics, "tests_skipped", "skipped_tests")
    return _check_test_floor_and_rate(tot_val, pass_val, rate_val, min_floor=min_floor) or _check_zero_fail_and_skip(fail_val, skip_val)
