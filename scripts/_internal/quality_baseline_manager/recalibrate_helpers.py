# -*- coding: utf-8 -*-
"""Helper per floor costituzionali di ricalibrazione Ratchet (allow_ratchet_down)."""

from __future__ import annotations

import inspect
import math
from typing import Any, Callable, Dict, Optional

from _internal.quality_baseline_manager.constants import (
    MAX_PYTEST_DURATION_CEIL,
    MIN_COMBINED_COVERAGE_FLOOR,
    MIN_GOLDEN_TESTS_FLOOR,
    MIN_TRUE_BRANCH_COVERAGE_FLOOR,
    RECALIBRATED_COUNT_KEYS,
    _extract_numeric_metric,
    _facade_attr,
    extract_baseline_metrics_v1_fallback,
    load_baseline,
    resolve_effective_floors,
)

_RATCHET_DOWN_COVERAGE_KEYS = {
    "combined_coverage_pct",
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "branch_coverage_pct",
}


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _is_below_floor(effective_metrics: Dict[str, Any], floor: float, *keys: str) -> bool:
    val = _extract_numeric_metric(effective_metrics, *keys)
    return val is not None and val < floor


def _has_passing_coverage_floors(
    effective_metrics: Dict[str, Any],
    min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR,
) -> bool:
    """Verifica i floor costituzionali minimi di copertura se presenti nel payload."""
    if _is_below_floor(effective_metrics, min_comb_floor, "combined_coverage_pct"):
        return False
    if _is_below_floor(effective_metrics, min_comb_floor, "statement_coverage_pct"):
        return False
    return not _is_below_floor(effective_metrics, min_branch_floor, "true_branch_coverage_pct", "branch_coverage_pct")


def _has_passing_rate_and_zeros(effective_metrics: Dict[str, Any]) -> bool:
    """Verifica pass_rate == 100%, zero failed_tests/tests_skipped e duration <= MAX_PYTEST_DURATION_CEIL."""
    rate_val = _extract_numeric_metric(effective_metrics, "pass_rate_pct", "unit_tests_pass_pct")
    if rate_val is not None and round(rate_val, 4) < 100.0:
        return False
    fail_val = _extract_numeric_metric(effective_metrics, "failed_tests", "tests_failed")
    skip_val = _extract_numeric_metric(effective_metrics, "tests_skipped", "skipped_tests")
    if (fail_val is not None and fail_val > 0) or (skip_val is not None and skip_val > 0):
        return False
    dur_val = _extract_numeric_metric(effective_metrics, "pytest_duration_s")
    return not (dur_val is not None and dur_val > MAX_PYTEST_DURATION_CEIL)


def _ratchet_allows_test_count_key(
    current_val: float,
    effective_metrics: Dict[str, Any],
    *,
    min_tests_floor: int = MIN_GOLDEN_TESTS_FLOOR,
    min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR,
) -> bool:
    """Verifica i floor costituzionali dei test prima di autorizzare allow_ratchet_down."""
    if not _is_finite_number(current_val) or float(current_val) < min_tests_floor:
        return False
    tot_val = _extract_numeric_metric(effective_metrics, "total_golden_tests", "unit_tests_total")
    pass_val = _extract_numeric_metric(effective_metrics, "unit_tests_passed")
    if tot_val is not None and (tot_val < min_tests_floor or (pass_val is not None and pass_val != tot_val)):
        return False
    return _has_passing_rate_and_zeros(effective_metrics) and _has_passing_coverage_floors(
        effective_metrics, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor,
    )


def _ratchet_allows_coverage_key(
    metric_key: str,
    current_val: float,
    effective_metrics: Dict[str, Any],
    *,
    min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR,
) -> bool:
    """Consente ricalibrazione coverage nel rispetto dei floor attivi."""
    if not _is_finite_number(current_val):
        return False
    comb_val = _extract_numeric_metric(effective_metrics, "combined_coverage_pct")
    if comb_val is not None and comb_val < min_comb_floor:
        return False
    if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct"):
        return float(current_val) >= min_branch_floor
    return float(current_val) >= min_comb_floor


def _allows_authorized_ratchet_down(
    metric_key: str,
    current_val: float,
    effective_metrics: Dict[str, Any],
    *,
    min_tests_floor: int = MIN_GOLDEN_TESTS_FLOOR,
    min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR,
) -> bool:
    """Consente allow_ratchet_down solo nel rispetto dei floor costituzionali attivi."""
    if not _is_finite_number(current_val):
        return False
    if metric_key == "skills_audited":
        return float(current_val) > 0
    if metric_key in RECALIBRATED_COUNT_KEYS:
        return _ratchet_allows_test_count_key(
            current_val, effective_metrics,
            min_tests_floor=min_tests_floor, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor,
        )
    if metric_key == "pytest_duration_s":
        return 0.0 <= float(current_val) <= MAX_PYTEST_DURATION_CEIL
    if metric_key in _RATCHET_DOWN_COVERAGE_KEYS:
        return _ratchet_allows_coverage_key(
            metric_key, current_val, effective_metrics,
            min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor,
        )
    return False


def _load_existing_base_metrics(baseline_path: str) -> Dict[str, Any]:
    load_fn = _facade_attr("load_baseline", load_baseline)
    try:
        baseline = load_fn(baseline_path)
    except (OSError, ValueError):
        return {}
    return extract_baseline_metrics_v1_fallback(baseline) if isinstance(baseline, dict) else {}


def _carry_clean_baseline_sast(base_metrics: Dict[str, Any], recal_metrics: Dict[str, Any]) -> None:
    sast_val = _extract_numeric_metric(base_metrics, "sast_critical_violations")
    if sast_val is not None and sast_val == 0:
        recal_metrics["sast_critical_violations"] = 0


def _check_single_cov_floor(cov_k: str, cov_v: Any, cov_fl: float) -> Optional[dict]:
    if cov_v is None:
        return None
    if not _is_finite_number(cov_v) or float(cov_v) < cov_fl:
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Ricalibrazione rifiutata: {cov_k}={cov_v} (< {cov_fl} o non finito).", "regressions": []}
    return None


def _attach_optional_cov_metrics(
    recal_metrics: Dict[str, Any],
    base_metrics: Dict[str, Any],
    combined_coverage_pct: Optional[float],
    statement_coverage_pct: Optional[float],
    true_branch_coverage_pct: Optional[float],
    min_comb_floor: float,
    min_branch_floor: float,
) -> Optional[dict]:
    errs = (
        _check_single_cov_floor(cov_k, cov_v, cov_fl)
        for cov_k, cov_v, cov_fl in (
            ("combined_coverage_pct", combined_coverage_pct, min_comb_floor),
            ("statement_coverage_pct", statement_coverage_pct, min_comb_floor),
            ("true_branch_coverage_pct", true_branch_coverage_pct, min_branch_floor),
        )
    )
    if (err := next(filter(None, errs), None)) is not None:
        return err
    if combined_coverage_pct is not None:
        recal_metrics["combined_coverage_pct"] = float(combined_coverage_pct)
    if statement_coverage_pct is not None and (not base_metrics or "statement_coverage_pct" in base_metrics):
        recal_metrics["statement_coverage_pct"] = float(statement_coverage_pct)
    if true_branch_coverage_pct is not None and (not base_metrics or "true_branch_coverage_pct" in base_metrics):
        recal_metrics["true_branch_coverage_pct"] = float(true_branch_coverage_pct)
    return None


def _maybe_set_param(
    upd_kw: Dict[str, Any], params: Any, has_var: bool, key: str, val: Any, cond: bool = True,
) -> None:
    if cond and (has_var or key in params):
        upd_kw[key] = val


def _resolve_recal_upd_kwargs(
    upd_fn: Any,
    allow_ratchet_down: bool,
    reason: Optional[str],
    governance_token: Optional[str] = None,
    require_governance_auth: bool = False,
    governance_already_authorized: bool = False,
) -> Dict[str, Any]:
    try:
        params = inspect.signature(upd_fn).parameters
        has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params, has_var = {}, False
    upd_kw: Dict[str, Any] = {}
    _maybe_set_param(upd_kw, params, has_var, "allow_ratchet_down", allow_ratchet_down)
    _maybe_set_param(upd_kw, params, has_var, "reason", reason, bool(reason))
    _maybe_set_param(upd_kw, params, has_var, "governance_token", governance_token, governance_token is not None)
    _maybe_set_param(upd_kw, params, has_var, "require_governance_auth", True, require_governance_auth)
    _maybe_set_param(upd_kw, params, has_var, "governance_already_authorized", True, governance_already_authorized)
    return upd_kw


def _build_and_apply_recalibration(
    baseline_path: str,
    target_golden_tests: int,
    allow_ratchet_down: bool,
    pytest_duration_s: Optional[float],
    combined_coverage_pct: Optional[float],
    update_fn: Optional[Callable[..., dict]] = None,
    *,
    statement_coverage_pct: Optional[float] = None,
    true_branch_coverage_pct: Optional[float] = None,
    reason: Optional[str] = None,
    governance_token: Optional[str] = None,
    require_governance_auth: bool = False,
    governance_already_authorized: bool = False,
) -> dict:
    """Costruisce il payload di ricalibrazione Schema v2 completo (incluse stmt/branch) e aggiorna il baseline."""
    if not _is_finite_number(target_golden_tests):
        return {"status": "REJECTED", "verdict": "FAIL", "message": "Ricalibrazione rifiutata: target_golden_tests non finito.", "regressions": []}
    if pytest_duration_s is not None and (not _is_finite_number(pytest_duration_s) or float(pytest_duration_s) > MAX_PYTEST_DURATION_CEIL):
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Ricalibrazione rifiutata: pytest_duration_s={pytest_duration_s} (> {MAX_PYTEST_DURATION_CEIL}s o non finito).", "regressions": []}
    _min_t, min_comb_floor, min_branch_floor, _grid = resolve_effective_floors(baseline_path)
    base_metrics = _load_existing_base_metrics(baseline_path)
    recal_metrics: Dict[str, Any] = {
        "total_golden_tests": target_golden_tests, "unit_tests_total": target_golden_tests,
        "unit_tests_passed": target_golden_tests, "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0,
    }
    if (cov_err := _attach_optional_cov_metrics(
        recal_metrics, base_metrics, combined_coverage_pct, statement_coverage_pct, true_branch_coverage_pct, min_comb_floor, min_branch_floor
    )) is not None:
        return cov_err
    _carry_clean_baseline_sast(base_metrics, recal_metrics)
    if pytest_duration_s is not None:
        recal_metrics["pytest_duration_s"] = float(pytest_duration_s)
    upd_fn = _facade_attr("update_baseline_metrics", update_fn)
    if upd_fn is None:
        return {"status": "REJECTED", "verdict": "FAIL", "message": "update_baseline_metrics non disponibile.", "regressions": []}
    return upd_fn(
        baseline_path, recal_metrics,
        **_resolve_recal_upd_kwargs(
            upd_fn, allow_ratchet_down, reason, governance_token, require_governance_auth, governance_already_authorized,
        ),
    )
