# [ROLE]: QBM ratchet regression comparison, authorized ratchet-down, and recalibration.
"""Regression comparison, authorized ratchet-down checks, and recalibration builder/applier."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from _internal.quality_baseline_manager import (
    LEAN_KERNEL_PYTEST_DURATION_CEIL,
    LOWER_IS_BETTER_KEYS,
    MAX_MONKEYPATCH_DENSITY_CEIL,
    MIN_COMBINED_COVERAGE_FLOOR,
    MIN_GOLDEN_TESTS_FLOOR,
    MIN_TRUE_BRANCH_COVERAGE_FLOOR,
    RECALIBRATED_COUNT_KEYS,
    V4_2_PYTEST_DURATION_CEIL,
    _extract_numeric_metric,
    _facade_attr,
    extract_baseline_metrics_v1_fallback,
    get_profile_bounds,
    load_baseline,
    parse_schema_version_tuple,
    resolve_effective_floors,
    resolve_project_profile,
)

from .ratchet_eval_bounds import (
    _RATCHET_DOWN_COVERAGE_KEYS,
    BoundEvalContext,
    ResolvedBound,
    _effective_coverage_jitter_pct,
    _effective_duration_ceil,
    _eval_coverage_duration_bound,
    _eval_monkeypatch_density_bound,
    _eval_per_grid_bounds,
    _eval_v5_diff_coverage_bounds,
    _has_passing_rate_and_zeros,
    _is_finite_num,
    _is_finite_number,
    _is_invalid_metric_val,
    _is_zero_py_fe_external_app,
    _make_reg,
    _metric_bound,
    _non_finite_reg,
    eval_grid_or_bound_regression_ctx,
    eval_v3_or_bounded_grid_ctx,
    resolve_reg_direction_and_bound_ctx,
)


@dataclass(frozen=True)
class RatchetDownPolicy:
    """Constitutional floors and schema flags governing authorized ratchet-down checks."""

    min_tests_floor: int = MIN_GOLDEN_TESTS_FLOOR
    min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR
    schema_v4_lean: bool = True
    schema_version: Any = "4.2"
    profile: str = "hub_lean"


@dataclass(frozen=True)
class RecalibrationRequest:
    """Structured recalibration payload parameters for Schema v2+ baseline updates."""

    baseline_path: str
    target_golden_tests: int
    allow_ratchet_down: bool
    pytest_duration_s: Optional[float] = None
    combined_coverage_pct: Optional[float] = None
    statement_coverage_pct: Optional[float] = None
    true_branch_coverage_pct: Optional[float] = None
    monkeypatch_density: Optional[float] = None
    reason: Optional[str] = None
    governance_token: Optional[str] = None
    require_governance_auth: bool = False
    governance_already_authorized: bool = False
    update_fn: Optional[Callable[..., dict]] = None


def _reject_payload(message: str) -> dict:
    return {"status": "REJECTED", "verdict": "FAIL", "message": message, "regressions": []}


def _required_keys_for_eval(
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    *,
    profile: str = "hub_lean",
    schema_version: Any = 4,
) -> List[str]:
    keys = list(get_profile_bounds(profile, schema_version)["required_keys"])
    mut_active = effective_metrics.get("mutation_active") is True
    in_base = mut_active or "diff_mutation_kill_rate" in baseline_metrics
    in_eff = mut_active or "diff_mutation_kill_rate" in effective_metrics
    if in_base and in_eff:
        keys.append("diff_mutation_kill_rate")
    return keys


def _is_key_applicable(
    req_key: str,
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    *,
    monkeypatch_mandatory: bool = False,
    cov_only_pass: bool = False,
) -> bool:
    if (
        cov_only_pass
        and req_key == "pytest_duration_s"
        and "pytest_coverage_duration_s" in effective_metrics
    ):
        return False
    if req_key in baseline_metrics:
        return True
    is_mut = (
        req_key == "diff_mutation_kill_rate" and effective_metrics.get("mutation_active") is True
    )
    return is_mut or (req_key == "monkeypatch_density" and monkeypatch_mandatory)


def _collect_missing_required_metrics(
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    *,
    profile: str = "hub_lean",
    schema_version: Any = 4,
    monkeypatch_mandatory: bool = False,
    cov_only_pass: bool = False,
) -> List[Dict[str, Any]]:
    missing: List[Dict[str, Any]] = []
    req_keys = _required_keys_for_eval(
        baseline_metrics, effective_metrics, profile=profile, schema_version=schema_version
    )
    for req_key in req_keys:
        applicable = _is_key_applicable(
            req_key,
            baseline_metrics,
            effective_metrics,
            monkeypatch_mandatory=monkeypatch_mandatory,
            cov_only_pass=cov_only_pass,
        )
        if applicable and _extract_numeric_metric(effective_metrics, req_key) is None:
            base_info = baseline_metrics.get(req_key)
            base_val = base_info.get("value") if isinstance(base_info, dict) else base_info
            msg = f"MISSING_REQUIRED_METRIC: chiave obbligatoria '{req_key}' mancante."
            missing.append(
                _make_reg(req_key, base_val, None, None, msg, error_code="MISSING_REQUIRED_METRIC")
            )
    return missing


def _append_unique_regressions(
    regressions: List[Dict[str, Any]], extra: List[Dict[str, Any]]
) -> None:
    seen = {str(r.get("metric") or "") for r in regressions}
    for item in extra:
        m = str(item.get("metric") or "")
        if not m or m not in seen:
            regressions.append(item)
            if m:
                seen.add(m)


def _is_below_floor(effective_metrics: Dict[str, Any], floor: float, *keys: str) -> bool:
    val = _extract_numeric_metric(effective_metrics, *keys)
    return val is not None and val < floor


def _has_passing_coverage_floors(
    effective_metrics: Dict[str, Any],
    min_comb_floor: float = MIN_COMBINED_COVERAGE_FLOOR,
    min_branch_floor: float = MIN_TRUE_BRANCH_COVERAGE_FLOOR,
) -> bool:
    """Verifica i floor costituzionali minimi di copertura se presenti nel payload."""
    return not (
        _is_below_floor(effective_metrics, min_comb_floor, "combined_coverage_pct")
        or _is_below_floor(effective_metrics, min_comb_floor, "statement_coverage_pct")
        or _is_below_floor(
            effective_metrics, min_branch_floor, "true_branch_coverage_pct", "branch_coverage_pct"
        )
    )


def _ratchet_allows_test_count_key(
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
    """Verifica i floor costituzionali dei test prima di autorizzare allow_ratchet_down."""
    if not _is_finite_number(current_val) or float(current_val) < min_tests_floor:
        return False
    tot_val = _extract_numeric_metric(effective_metrics, "total_golden_tests", "unit_tests_total")
    pass_val = _extract_numeric_metric(effective_metrics, "unit_tests_passed")
    if tot_val is not None and (
        tot_val < min_tests_floor or (pass_val is not None and pass_val != tot_val)
    ):
        return False
    rate_ok = _has_passing_rate_and_zeros(
        effective_metrics,
        schema_v4_lean=schema_v4_lean,
        profile=profile,
        min_tests_floor=min_tests_floor,
        schema_version=schema_version,
    )
    cov_ok = _has_passing_coverage_floors(
        effective_metrics, min_comb_floor=min_comb_floor, min_branch_floor=min_branch_floor
    )
    return rate_ok and cov_ok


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
    floor = (
        min_branch_floor
        if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct")
        else min_comb_floor
    )
    return float(current_val) >= floor


def allows_authorized_ratchet_down_ctx(
    metric_key: str,
    current_val: float,
    effective_metrics: Dict[str, Any],
    policy: RatchetDownPolicy,
) -> bool:
    """Consente allow_ratchet_down solo nel rispetto dei floor costituzionali attivi."""
    if not _is_finite_number(current_val):
        return False
    if metric_key == "skills_audited":
        return float(current_val) > 0
    if metric_key in RECALIBRATED_COUNT_KEYS:
        return _ratchet_allows_test_count_key(
            current_val,
            effective_metrics,
            min_tests_floor=policy.min_tests_floor,
            min_comb_floor=policy.min_comb_floor,
            min_branch_floor=policy.min_branch_floor,
            schema_v4_lean=policy.schema_v4_lean,
            schema_version=policy.schema_version,
            profile=policy.profile,
        )
    if metric_key == "pytest_duration_s":
        dur_ceil = (
            _effective_duration_ceil(policy.schema_v4_lean, schema_version=policy.schema_version)
            if policy.schema_v4_lean
            else V4_2_PYTEST_DURATION_CEIL
        )
        return 0.0 <= float(current_val) <= dur_ceil
    if metric_key in _RATCHET_DOWN_COVERAGE_KEYS:
        return _ratchet_allows_coverage_key(
            metric_key,
            current_val,
            effective_metrics,
            min_comb_floor=policy.min_comb_floor,
            min_branch_floor=policy.min_branch_floor,
        )
    return False


def eval_ratchet_or_bounded_grid_ctx(
    metric_key: str,
    current_val: Any,
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool,
    ctx: BoundEvalContext,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Short-circuit invalid values, negative durations, ratchet-down, and bounded grid."""
    if _is_invalid_metric_val(metric_key, current_val, baseline_metrics):
        return True, _non_finite_reg(metric_key, "FINITE", current_val)
    if not _is_finite_num(current_val) or metric_key not in baseline_metrics:
        return True, None
    if (
        metric_key in ("pytest_duration_s", "pytest_coverage_duration_s")
        and float(current_val) < 0.0
    ):
        msg = f"Durata negativa non consentita per {metric_key}: {current_val}."
        return True, _make_reg(metric_key, 0.0, current_val, "lower_is_better", msg)
    policy = RatchetDownPolicy(
        min_tests_floor=ctx.min_tests_floor,
        min_comb_floor=ctx.min_comb_floor,
        min_branch_floor=ctx.min_branch_floor,
        schema_v4_lean=ctx.schema_v4_lean,
        schema_version=ctx.schema_version,
        profile=ctx.profile,
    )
    if allow_ratchet_down and allows_authorized_ratchet_down_ctx(
        metric_key, float(current_val), effective_metrics, policy
    ):
        return True, None
    return eval_v3_or_bounded_grid_ctx(metric_key, current_val, effective_metrics, ctx)


def eval_single_regression_ctx(
    metric_key: str,
    raw_curr: Any,
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool,
    ctx: BoundEvalContext,
) -> Optional[Dict[str, Any]]:
    """Evaluate a single metric key against baseline bounds and ratchet rules."""
    current_val = _metric_bound(raw_curr, "value", raw_curr)
    is_pass_rate = metric_key in ("pass_rate_pct", "unit_tests_pass_pct")
    if (
        is_pass_rate
        and _is_zero_py_fe_external_app(effective_metrics, ctx.profile, ctx.min_tests_floor)
        and _is_finite_num(current_val)
        and float(current_val) == 0.0
    ):
        return None
    handled, short_res = eval_ratchet_or_bounded_grid_ctx(
        metric_key, current_val, baseline_metrics, effective_metrics, allow_ratchet_down, ctx
    )
    if handled:
        return short_res
    base_val, spec, bound, bound_err = resolve_reg_direction_and_bound_ctx(
        metric_key, baseline_metrics[metric_key], current_val, effective_metrics, ctx
    )
    if bound_err is not None or spec is None:
        return bound_err
    default_dir = "lower_is_better" if metric_key in LOWER_IS_BETTER_KEYS else "higher_is_better"
    direction = _metric_bound(baseline_metrics[metric_key], "direction", default_dir)
    resolved = ResolvedBound(base_val=base_val, spec=spec, bound=bound, direction=direction)
    return eval_grid_or_bound_regression_ctx(
        metric_key, current_val, resolved, allow_ratchet_down, ctx
    )


def compare_metric_regressions_ctx(
    baseline_metrics: Dict[str, Any],
    effective_metrics: Dict[str, Any],
    allow_ratchet_down: bool,
    ctx: BoundEvalContext,
) -> List[Dict[str, Any]]:
    """Compare effective metrics against baseline and collect all regressions."""
    cov_jitter = (
        _effective_coverage_jitter_pct(ctx.baseline_os)
        if ctx.baseline_os is not None
        else ctx.coverage_jitter_pct
    )
    eff_ctx = replace(ctx, coverage_jitter_pct=cov_jitter)
    regressions = _collect_missing_required_metrics(
        baseline_metrics,
        effective_metrics,
        profile=eff_ctx.profile,
        schema_version=eff_ctx.schema_version,
        monkeypatch_mandatory=eff_ctx.monkeypatch_mandatory,
        cov_only_pass=eff_ctx.cov_only_pass,
    )
    for metric_key, raw_curr in effective_metrics.items():
        reg = eval_single_regression_ctx(
            metric_key, raw_curr, baseline_metrics, effective_metrics, allow_ratchet_down, eff_ctx
        )
        if reg is not None:
            regressions.append(reg)
    _append_unique_regressions(
        regressions,
        _eval_coverage_duration_bound(
            effective_metrics, duration_ceiling_s=eff_ctx.duration_ceiling_s
        ),
    )
    _append_unique_regressions(
        regressions,
        _eval_monkeypatch_density_bound(
            effective_metrics,
            schema_v4_lean=eff_ctx.schema_v4_lean,
            profile=eff_ctx.profile,
            schema_version=eff_ctx.schema_version,
        ),
    )
    if parse_schema_version_tuple(eff_ctx.schema_version, (0, 0)) >= (5, 0):
        _append_unique_regressions(
            regressions,
            _eval_v5_diff_coverage_bounds(
                baseline_metrics,
                effective_metrics,
                profile=eff_ctx.profile,
                schema_version=eff_ctx.schema_version,
            ),
        )
    if eff_ctx.grid_mode or "per_grid_counts" in effective_metrics:
        regressions.extend(
            _eval_per_grid_bounds(effective_metrics, schema_version=eff_ctx.schema_version)
        )
    return regressions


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
    dur_ceil = (
        LEAN_KERNEL_PYTEST_DURATION_CEIL if (4, 0) <= sv_t < (4, 2) else V4_2_PYTEST_DURATION_CEIL
    )
    return min_c, min_b, dur_ceil


def _check_single_cov_floor(cov_k: str, cov_v: Any, cov_fl: float) -> Optional[dict]:
    if cov_v is not None and (not _is_finite_number(cov_v) or float(cov_v) < cov_fl):
        return _reject_payload(
            f"Ricalibrazione rifiutata: {cov_k}={cov_v} (< {cov_fl} o non finito)."
        )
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
    floor_checks = (
        ("combined_coverage_pct", combined_coverage_pct, min_comb_floor),
        ("statement_coverage_pct", statement_coverage_pct, min_comb_floor),
        ("true_branch_coverage_pct", true_branch_coverage_pct, min_branch_floor),
    )
    errs = (_check_single_cov_floor(k, v, fl) for k, v, fl in floor_checks)
    if (err := next(filter(None, errs), None)) is not None:
        return err
    attach_specs = (
        ("combined_coverage_pct", combined_coverage_pct, False),
        ("statement_coverage_pct", statement_coverage_pct, True),
        ("true_branch_coverage_pct", true_branch_coverage_pct, True),
    )
    for k, v, req_base in attach_specs:
        if v is not None and (not req_base or not base_metrics or k in base_metrics):
            recal_metrics[k] = float(v)
    return None


def _resolve_recal_upd_kwargs(
    upd_fn: Any,
    allow_ratchet_down: bool,
    reason: Optional[str],
    governance_token: Optional[str] = None,
    require_governance_auth: bool = False,
    governance_already_authorized: bool = False,
) -> Dict[str, Any]:
    params: Mapping[str, Any] = {}
    try:
        params = inspect.signature(upd_fn).parameters
        has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        has_var = False
    cand = (
        ("allow_ratchet_down", allow_ratchet_down, True),
        ("reason", reason, bool(reason)),
        ("governance_token", governance_token, governance_token is not None),
        ("require_governance_auth", True, require_governance_auth),
        ("governance_already_authorized", True, governance_already_authorized),
    )
    return {k: v for k, v, cond in cand if cond and (has_var or k in params)}


def _validate_recal_scalar_inputs(
    target_golden_tests: int,
    pytest_duration_s: Optional[float],
    dur_ceil: float,
    monkeypatch_density: Optional[float],
) -> Optional[dict]:
    if not _is_finite_number(target_golden_tests):
        return _reject_payload("Ricalibrazione rifiutata: target_golden_tests non finito.")
    bad_dur = pytest_duration_s is not None and (
        not _is_finite_number(pytest_duration_s)
        or float(pytest_duration_s) < 0.0
        or float(pytest_duration_s) > dur_ceil
    )
    if bad_dur:
        return _reject_payload(
            f"Ricalibrazione rifiutata: pytest_duration_s={pytest_duration_s} "
            f"(< 0, > {dur_ceil}s o non finito)."
        )
    bad_mp = monkeypatch_density is not None and (
        not _is_finite_number(monkeypatch_density)
        or float(monkeypatch_density) < 0.0
        or float(monkeypatch_density) > MAX_MONKEYPATCH_DENSITY_CEIL
    )
    if bad_mp:
        return _reject_payload(
            f"Ricalibrazione rifiutata: monkeypatch_density={monkeypatch_density} "
            f"fuori banda [0..{MAX_MONKEYPATCH_DENSITY_CEIL}]."
        )
    return None


def build_and_apply_recalibration_ctx(req: RecalibrationRequest) -> dict:
    """Costruisce il payload di ricalibrazione Schema v2 completo e aggiorna il baseline."""
    min_comb_floor, min_branch_floor, dur_ceil = _resolve_recal_profile_floors_and_ceil(
        req.baseline_path
    )
    val_err = _validate_recal_scalar_inputs(
        req.target_golden_tests, req.pytest_duration_s, dur_ceil, req.monkeypatch_density
    )
    if val_err is not None:
        return val_err
    base_metrics = _load_existing_base_metrics(req.baseline_path)
    recal_metrics: Dict[str, Any] = {
        "total_golden_tests": req.target_golden_tests,
        "unit_tests_total": req.target_golden_tests,
        "unit_tests_passed": req.target_golden_tests,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
    }
    cov_err = _attach_optional_cov_metrics(
        recal_metrics,
        base_metrics,
        req.combined_coverage_pct,
        req.statement_coverage_pct,
        req.true_branch_coverage_pct,
        min_comb_floor,
        min_branch_floor,
    )
    if cov_err is not None:
        return cov_err
    sast_val = _extract_numeric_metric(base_metrics, "sast_critical_violations")
    if sast_val is not None and sast_val == 0:
        recal_metrics["sast_critical_violations"] = 0
    if req.pytest_duration_s is not None:
        recal_metrics["pytest_duration_s"] = float(req.pytest_duration_s)
    if req.monkeypatch_density is not None:
        recal_metrics["monkeypatch_density"] = float(req.monkeypatch_density)
    if (upd_fn := _facade_attr("update_baseline_metrics", req.update_fn)) is None:
        return _reject_payload("update_baseline_metrics non disponibile.")
    upd_kw = _resolve_recal_upd_kwargs(
        upd_fn,
        req.allow_ratchet_down,
        req.reason,
        req.governance_token,
        req.require_governance_auth,
        req.governance_already_authorized,
    )
    return upd_fn(req.baseline_path, recal_metrics, **upd_kw)


__all__ = [
    "RatchetDownPolicy",
    "RecalibrationRequest",
    "_append_unique_regressions",
    "_attach_optional_cov_metrics",
    "_check_single_cov_floor",
    "_collect_missing_required_metrics",
    "_has_passing_coverage_floors",
    "_is_below_floor",
    "_is_key_applicable",
    "_load_existing_base_metrics",
    "_ratchet_allows_coverage_key",
    "_ratchet_allows_test_count_key",
    "_reject_payload",
    "_required_keys_for_eval",
    "_resolve_recal_profile_floors_and_ceil",
    "_resolve_recal_upd_kwargs",
    "_validate_recal_scalar_inputs",
    "allows_authorized_ratchet_down_ctx",
    "build_and_apply_recalibration_ctx",
    "compare_metric_regressions_ctx",
    "eval_ratchet_or_bounded_grid_ctx",
    "eval_single_regression_ctx",
]
