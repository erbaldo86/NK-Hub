# [ROLE]: Backward-compatible facade, sanitization, update gates, and QBM ratchet re-exports.
"""Helper di sanitizzazione metriche, regressioni Ratchet Schema v2..v5, gate e ricalibrazione."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from _internal.quality_baseline_manager import (
    CONSTITUTIONAL_GOLDEN_FLOOR,
    MIN_COMBINED_COVERAGE_FLOOR,
    MIN_GOLDEN_TESTS_FLOOR,
    MIN_TRUE_BRANCH_COVERAGE_FLOOR,
    _extract_numeric_metric,
    find_non_finite_metric_keys,
)

from .ratchet_eval_bounds import (
    _COVERAGE_JITTER_KEYS,
    _DIRECTION_SPECS,
    _RATCHET_DOWN_COVERAGE_KEYS,
    COVERAGE_JITTER_TOLERANCE_PCT,
    CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT,
    BoundEvalContext,
    ResolvedBound,
    _clamp_lean_duration_bound,
    _duration_ceil_for_pytest,
    _effective_coverage_jitter_pct,
    _effective_duration_ceil,
    _eval_bounded_grid_count,
    _eval_coverage_duration_bound,
    _eval_monkeypatch_density_bound,
    _eval_per_grid_bounds,
    _eval_v5_diff_coverage_bounds,
    _has_passing_rate_and_zeros,
    _is_finite_num,
    _is_finite_number,
    _is_invalid_metric_val,
    _is_inventory_count_valid,
    _is_non_finite_scalar,
    _is_zero_py_fe_external_app,
    _metric_bound,
    _non_finite_reg,
    _resolve_cov_duration_bound,
    _resolve_grid_count_bounds,
    _resolve_pytest_duration_bound,
    _validate_single_grid_count,
    eval_grid_or_bound_regression_ctx,
    eval_v3_or_bounded_grid_ctx,
    is_bound_violation_ctx,
    resolve_reg_direction_and_bound_ctx,
)
from .ratchet_recalibration import (
    RatchetDownPolicy,
    RecalibrationRequest,
    _append_unique_regressions,
    _attach_optional_cov_metrics,
    _check_single_cov_floor,
    _collect_missing_required_metrics,
    _has_passing_coverage_floors,
    _is_below_floor,
    _is_key_applicable,
    _load_existing_base_metrics,
    _ratchet_allows_coverage_key,
    _ratchet_allows_test_count_key,
    _reject_payload,
    _required_keys_for_eval,
    _resolve_recal_profile_floors_and_ceil,
    _resolve_recal_upd_kwargs,
    _validate_recal_scalar_inputs,
    allows_authorized_ratchet_down_ctx,
    build_and_apply_recalibration_ctx,
    compare_metric_regressions_ctx,
    eval_ratchet_or_bounded_grid_ctx,
    eval_single_regression_ctx,
)


def _mirror_pass_rate_aliases(clean: Dict[str, Any]) -> None:
    if "pass_rate_pct" in clean and "unit_tests_pass_pct" not in clean:
        clean["unit_tests_pass_pct"] = clean["pass_rate_pct"]
    elif "unit_tests_pass_pct" in clean and "pass_rate_pct" not in clean:
        clean["pass_rate_pct"] = clean["unit_tests_pass_pct"]


def _sanitize_and_expand_metrics(current_metrics: Any) -> Dict[str, Any]:
    ignored = (
        "__recalibrate_authorized__",
        "_recalibrated",
        "project_profile",
        "base_duration_source",
    )
    pairs = current_metrics.items() if isinstance(current_metrics, dict) else ()
    clean: Dict[str, Any] = {k: v for k, v in pairs if k not in ignored}
    _mirror_pass_rate_aliases(clean)
    return clean


def _gate_fail(
    metric: str, base_val: Any, curr_val: Any, direction: str, msg: str, summary: str
) -> dict:
    reg = {
        "metric": metric,
        "baseline_value": base_val,
        "current_value": curr_val,
        "direction": direction,
        "message": msg,
    }
    return {"status": "REJECTED", "verdict": "FAIL", "message": summary, "regressions": [reg]}


def _first_non_finite_gate(
    pairs: Tuple[Tuple[str, Any], ...], direction: str = "higher_is_better"
) -> Optional[dict]:
    for k_name, v_arg in pairs:
        if v_arg is not None and not _is_finite_num(v_arg):
            msg = f"Metrica {k_name} non finita (NaN/Inf): {v_arg!r}."
            summary = f"Aggiornamento rifiutato: {k_name} non finito ({v_arg!r})."
            return _gate_fail(k_name, "FINITE", repr(v_arg), direction, msg, summary)
    return None


def _is_fe_zero_pass_rate(
    min_floor: int, tot_val: Optional[float], pass_val: Optional[float], rate_val: Optional[float]
) -> bool:
    if min_floor != 0 or tot_val != 0:
        return False
    return (
        (pass_val is None or pass_val == 0) and rate_val is not None and round(rate_val, 4) == 0.0
    )


def _check_test_floor_and_rate(
    tot_val: Optional[float],
    pass_val: Optional[float],
    rate_val: Optional[float],
    min_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
) -> Optional[dict]:
    pairs = (
        ("total_golden_tests", tot_val),
        ("unit_tests_passed", pass_val),
        ("pass_rate_pct", rate_val),
    )
    if (nf := _first_non_finite_gate(pairs)) is not None:
        return nf
    if tot_val is not None and tot_val < min_floor:
        msg = f"total_tests ({int(tot_val)}) < {min_floor}"
        summary = f"Aggiornamento rifiutato: total_tests={int(tot_val)} < {min_floor}."
        return _gate_fail(
            "total_golden_tests", min_floor, tot_val, "higher_is_better", msg, summary
        )
    if tot_val is not None and pass_val is not None and pass_val != tot_val:
        comp_rate = round((pass_val / tot_val) * 100.0, 2) if tot_val > 0 else 0.0
        summary = f"Aggiornamento rifiutato: pass_rate={comp_rate}% != 100.0%."
        return _gate_fail(
            "pass_rate_pct",
            100.0,
            comp_rate,
            "higher_is_better",
            "Richiesto pass_rate == 100.0%.",
            summary,
        )
    if rate_val is not None and round(rate_val, 4) < 100.0:
        if not _is_fe_zero_pass_rate(min_floor, tot_val, pass_val, rate_val):
            summary = f"Aggiornamento rifiutato: pass_rate={rate_val}% != 100.0%."
            return _gate_fail(
                "pass_rate_pct",
                100.0,
                rate_val,
                "higher_is_better",
                "Richiesto pass_rate == 100.0%.",
                summary,
            )
    return None


def _check_zero_fail_and_skip(
    fail_val: Optional[float], skip_val: Optional[float]
) -> Optional[dict]:
    pairs = (("failed_tests", fail_val), ("tests_skipped", skip_val))
    if (nf := _first_non_finite_gate(pairs, "lower_is_better")) is not None:
        return nf
    if fail_val is not None and fail_val > 0:
        summary = f"Aggiornamento rifiutato: failed_tests={int(fail_val)} > 0."
        return _gate_fail(
            "failed_tests", 0, fail_val, "lower_is_better", "Zero test falliti richiesti.", summary
        )
    if skip_val is not None and skip_val > 0:
        summary = f"Aggiornamento rifiutato: tests_skipped={int(skip_val)} > 0."
        return _gate_fail(
            "tests_skipped",
            0,
            skip_val,
            "lower_is_better",
            "Zero test skippati richiesti.",
            summary,
        )
    return None


def _check_nonneg_durations_gate(metrics: dict) -> Optional[dict]:
    for dk in ("pytest_duration_s", "pytest_coverage_duration_s"):
        dv = _extract_numeric_metric(metrics, dk)
        if dv is not None and dv < 0.0:
            msg = f"Durata negativa vietata: {dk}={dv}."
            summary = f"Aggiornamento rifiutato: {dk}={dv} < 0.0."
            return _gate_fail(dk, 0.0, dv, "lower_is_better", msg, summary)
    return None


def _validate_legitimate_update_gate(
    metrics: dict, min_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR
) -> Optional[dict]:
    if not isinstance(metrics, dict):
        return _reject_payload("Metriche di aggiornamento non valide.")
    if bad_nf := find_non_finite_metric_keys(metrics):
        msg = f"Metrica {bad_nf[0]} non finita (NaN/Inf)."
        summary = f"Aggiornamento rifiutato: metriche non finite ({', '.join(bad_nf)})."
        return _gate_fail(bad_nf[0], "FINITE", "NON_FINITE", "higher_is_better", msg, summary)
    tot_val = _extract_numeric_metric(metrics, "total_golden_tests", "unit_tests_total")
    pass_val = _extract_numeric_metric(metrics, "unit_tests_passed")
    rate_val = _extract_numeric_metric(
        metrics, "pass_rate_pct", "unit_tests_pass_pct", "unit_tests_pass_rate"
    )
    fail_val = _extract_numeric_metric(metrics, "failed_tests", "tests_failed")
    skip_val = _extract_numeric_metric(metrics, "tests_skipped", "skipped_tests")
    return (
        _check_test_floor_and_rate(tot_val, pass_val, rate_val, min_floor=min_floor)
        or _check_zero_fail_and_skip(fail_val, skip_val)
        or _check_nonneg_durations_gate(metrics)
    )


def _eval_v3_or_bounded_grid(
    metric_key: str,
    current_val: Any,
    effective_metrics: Dict[str, Any],
    grid_mode: bool,
    min_tests_floor: int,
    schema_v3_bounded: bool,
    *,
    schema_v4_lean: bool = False,
    profile: str = "hub_lean",
    duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    ctx = BoundEvalContext(
        grid_mode=grid_mode,
        min_tests_floor=min_tests_floor,
        schema_v3_bounded=schema_v3_bounded,
        schema_v4_lean=schema_v4_lean,
        profile=profile,
        duration_ceiling_s=duration_ceiling_s,
        schema_version=schema_version,
    )
    return eval_v3_or_bounded_grid_ctx(metric_key, current_val, effective_metrics, ctx)


def _eval_ratchet_or_bounded_grid(
    metric_key: str,
    current_val: Any,
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool,
    grid_mode: bool,
    min_tests_floor: int,
    min_comb_floor: float,
    min_branch_floor: float,
    *,
    schema_v3_bounded: bool = False,
    schema_v4_lean: bool = False,
    profile: str = "hub_lean",
    duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    ctx = BoundEvalContext(
        grid_mode=grid_mode,
        min_tests_floor=min_tests_floor,
        min_comb_floor=min_comb_floor,
        min_branch_floor=min_branch_floor,
        schema_v3_bounded=schema_v3_bounded,
        schema_v4_lean=schema_v4_lean,
        profile=profile,
        duration_ceiling_s=duration_ceiling_s,
        schema_version=schema_version,
    )
    return eval_ratchet_or_bounded_grid_ctx(
        metric_key, current_val, baseline_metrics, effective_metrics, allow_ratchet_down, ctx
    )


def _resolve_reg_direction_and_bound(
    metric_key: str,
    base_info: Any,
    current_val: Any,
    effective_metrics: Dict[str, Any],
    *,
    schema_v4_lean: bool = False,
    min_stmt_floor: float = 0.0,
    min_branch_floor: float = 0.0,
    min_comb_floor: float = 0.0,
    duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
) -> Tuple[Any, Optional[Tuple[Any, ...]], Any, Optional[Dict[str, Any]]]:
    ctx = BoundEvalContext(
        schema_v4_lean=schema_v4_lean,
        min_stmt_floor=min_stmt_floor,
        min_branch_floor=min_branch_floor,
        min_comb_floor=min_comb_floor,
        duration_ceiling_s=duration_ceiling_s,
        schema_version=schema_version,
    )
    return resolve_reg_direction_and_bound_ctx(
        metric_key, base_info, current_val, effective_metrics, ctx
    )


def _is_bound_violation(
    metric_key: str,
    current_val: Any,
    bound: Any,
    spec: Tuple[Any, ...],
    direction: str,
    min_comb_floor: float,
    min_branch_floor: float,
    allow_coverage_jitter: bool = True,
    *,
    min_stmt_floor: float = 0.0,
    coverage_jitter_pct: float = COVERAGE_JITTER_TOLERANCE_PCT,
) -> bool:
    ctx = BoundEvalContext(
        min_comb_floor=min_comb_floor,
        min_branch_floor=min_branch_floor,
        allow_coverage_jitter=allow_coverage_jitter,
        min_stmt_floor=min_stmt_floor,
        coverage_jitter_pct=coverage_jitter_pct,
    )
    return is_bound_violation_ctx(metric_key, current_val, bound, spec, direction, ctx)


def _eval_grid_or_bound_regression(
    metric_key: str,
    current_val: Any,
    base_val: Any,
    spec: Tuple[Any, ...],
    bound: Any,
    direction: str,
    grid_mode: bool,
    allow_ratchet_down: bool,
    *,
    min_comb_floor: float = 85.0,
    min_branch_floor: float = 75.0,
    allow_coverage_jitter: bool = True,
    schema_v3_bounded: bool = False,
    min_stmt_floor: float = 0.0,
    coverage_jitter_pct: float = COVERAGE_JITTER_TOLERANCE_PCT,
) -> Optional[Dict[str, Any]]:
    resolved = ResolvedBound(base_val=base_val, spec=spec, bound=bound, direction=direction)
    ctx = BoundEvalContext(
        grid_mode=grid_mode,
        min_comb_floor=min_comb_floor,
        min_branch_floor=min_branch_floor,
        allow_coverage_jitter=allow_coverage_jitter,
        schema_v3_bounded=schema_v3_bounded,
        min_stmt_floor=min_stmt_floor,
        coverage_jitter_pct=coverage_jitter_pct,
    )
    return eval_grid_or_bound_regression_ctx(
        metric_key, current_val, resolved, allow_ratchet_down, ctx
    )


def _eval_single_regression(
    metric_key: str,
    raw_curr: Any,
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool,
    *,
    grid_mode: bool = False,
    min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    min_comb_floor: float = 85.0,
    min_branch_floor: float = 75.0,
    allow_coverage_jitter: bool = True,
    schema_v3_bounded: bool = False,
    schema_v4_lean: bool = False,
    profile: str = "hub_lean",
    min_stmt_floor: float = 0.0,
    duration_ceiling_s: Optional[float] = None,
    schema_version: Any = 4,
    coverage_jitter_pct: float = COVERAGE_JITTER_TOLERANCE_PCT,
) -> Optional[Dict[str, Any]]:
    ctx = BoundEvalContext(
        grid_mode=grid_mode,
        min_tests_floor=min_tests_floor,
        min_comb_floor=min_comb_floor,
        min_branch_floor=min_branch_floor,
        min_stmt_floor=min_stmt_floor,
        allow_coverage_jitter=allow_coverage_jitter,
        coverage_jitter_pct=coverage_jitter_pct,
        schema_v3_bounded=schema_v3_bounded,
        schema_v4_lean=schema_v4_lean,
        profile=profile,
        schema_version=schema_version,
        duration_ceiling_s=duration_ceiling_s,
    )
    return eval_single_regression_ctx(
        metric_key, raw_curr, baseline_metrics, effective_metrics, allow_ratchet_down, ctx
    )


def _compare_metric_regressions(
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool,
    *,
    grid_mode: bool = False,
    min_tests_floor: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    min_comb_floor: float = 85.0,
    min_branch_floor: float = 75.0,
    allow_coverage_jitter: bool = True,
    schema_v3_bounded: bool = False,
    schema_v4_lean: bool = False,
    profile: str = "hub_lean",
    schema_version: Any = 4,
    min_stmt_floor: float = 0.0,
    monkeypatch_mandatory: bool = False,
    duration_ceiling_s: Optional[float] = None,
    baseline_os: Optional[str] = None,
    cov_only_pass: bool = False,
) -> List[Dict[str, Any]]:
    ctx = BoundEvalContext(
        grid_mode=grid_mode,
        min_tests_floor=min_tests_floor,
        min_comb_floor=min_comb_floor,
        min_branch_floor=min_branch_floor,
        min_stmt_floor=min_stmt_floor,
        allow_coverage_jitter=allow_coverage_jitter,
        schema_v3_bounded=schema_v3_bounded,
        schema_v4_lean=schema_v4_lean,
        profile=profile,
        schema_version=schema_version,
        duration_ceiling_s=duration_ceiling_s,
        monkeypatch_mandatory=monkeypatch_mandatory,
        baseline_os=baseline_os,
        cov_only_pass=cov_only_pass,
    )
    return compare_metric_regressions_ctx(
        baseline_metrics, effective_metrics, allow_ratchet_down, ctx
    )


def _allows_authorized_ratchet_down(
    metric_key: str,
    current_val: float,
    effective_metrics: Dict[str, Any],
    *,
    min_tests_floor: int = MIN_GOLDEN_TESTS_FLOOR,
    min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR,
    schema_v4_lean: bool = True,
    schema_version: Any = "4.2",
    profile: str = "hub_lean",
) -> bool:
    """Consente allow_ratchet_down solo nel rispetto dei floor costituzionali attivi."""
    policy = RatchetDownPolicy(
        min_tests_floor=min_tests_floor,
        min_comb_floor=min_comb_floor,
        min_branch_floor=min_branch_floor,
        schema_v4_lean=schema_v4_lean,
        schema_version=schema_version,
        profile=profile,
    )
    return allows_authorized_ratchet_down_ctx(metric_key, current_val, effective_metrics, policy)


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
    monkeypatch_density: Optional[float] = None,
    reason: Optional[str] = None,
    governance_token: Optional[str] = None,
    require_governance_auth: bool = False,
    governance_already_authorized: bool = False,
) -> dict:
    """Costruisce il payload di ricalibrazione Schema v2 completo e aggiorna il baseline."""
    req = RecalibrationRequest(
        baseline_path=baseline_path,
        target_golden_tests=target_golden_tests,
        allow_ratchet_down=allow_ratchet_down,
        pytest_duration_s=pytest_duration_s,
        combined_coverage_pct=combined_coverage_pct,
        statement_coverage_pct=statement_coverage_pct,
        true_branch_coverage_pct=true_branch_coverage_pct,
        monkeypatch_density=monkeypatch_density,
        reason=reason,
        governance_token=governance_token,
        require_governance_auth=require_governance_auth,
        governance_already_authorized=governance_already_authorized,
        update_fn=update_fn,
    )
    return build_and_apply_recalibration_ctx(req)


__all__ = [
    "BoundEvalContext",
    "COVERAGE_JITTER_TOLERANCE_PCT",
    "CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT",
    "RatchetDownPolicy",
    "RecalibrationRequest",
    "ResolvedBound",
    "_COVERAGE_JITTER_KEYS",
    "_DIRECTION_SPECS",
    "_RATCHET_DOWN_COVERAGE_KEYS",
    "_allows_authorized_ratchet_down",
    "_append_unique_regressions",
    "_attach_optional_cov_metrics",
    "_build_and_apply_recalibration",
    "_check_nonneg_durations_gate",
    "_check_single_cov_floor",
    "_check_test_floor_and_rate",
    "_check_zero_fail_and_skip",
    "_clamp_lean_duration_bound",
    "_collect_missing_required_metrics",
    "_compare_metric_regressions",
    "_duration_ceil_for_pytest",
    "_effective_coverage_jitter_pct",
    "_effective_duration_ceil",
    "_eval_bounded_grid_count",
    "_eval_coverage_duration_bound",
    "_eval_grid_or_bound_regression",
    "_eval_monkeypatch_density_bound",
    "_eval_per_grid_bounds",
    "_eval_ratchet_or_bounded_grid",
    "_eval_single_regression",
    "_eval_v3_or_bounded_grid",
    "_eval_v5_diff_coverage_bounds",
    "_first_non_finite_gate",
    "_gate_fail",
    "_has_passing_coverage_floors",
    "_has_passing_rate_and_zeros",
    "_is_below_floor",
    "_is_bound_violation",
    "_is_finite_num",
    "_is_finite_number",
    "_is_invalid_metric_val",
    "_is_inventory_count_valid",
    "_is_key_applicable",
    "_is_non_finite_scalar",
    "_is_zero_py_fe_external_app",
    "_load_existing_base_metrics",
    "_metric_bound",
    "_mirror_pass_rate_aliases",
    "_non_finite_reg",
    "_ratchet_allows_coverage_key",
    "_ratchet_allows_test_count_key",
    "_required_keys_for_eval",
    "_resolve_cov_duration_bound",
    "_resolve_grid_count_bounds",
    "_resolve_pytest_duration_bound",
    "_resolve_recal_profile_floors_and_ceil",
    "_resolve_recal_upd_kwargs",
    "_resolve_reg_direction_and_bound",
    "_sanitize_and_expand_metrics",
    "_validate_legitimate_update_gate",
    "_validate_recal_scalar_inputs",
    "_validate_single_grid_count",
    "allows_authorized_ratchet_down_ctx",
    "build_and_apply_recalibration_ctx",
    "compare_metric_regressions_ctx",
    "eval_grid_or_bound_regression_ctx",
    "eval_ratchet_or_bounded_grid_ctx",
    "eval_single_regression_ctx",
    "eval_v3_or_bounded_grid_ctx",
    "is_bound_violation_ctx",
    "resolve_reg_direction_and_bound_ctx",
]
