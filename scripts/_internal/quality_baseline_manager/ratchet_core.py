# [ROLE]: Quality baseline ratchet compliance evaluator, update gate, and recalibration.
"""
Valutazione conformita Ratchet Schema v2/v3/v4, CAS baseline mutex, oracle_lock, check read-only e
ricalibrazione.
"""

from __future__ import annotations

import inspect
import json
import math
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from _internal.quality_baseline_manager import (
    CONSTITUTIONAL_GOLDEN_FLOOR,
    DEFAULT_BASELINE_VERSION,
    EXTERNAL_APP_TESTS_FLOOR,
    LOWER_IS_BETTER_KEYS,
    PHANTOM_V1_METRIC_KEYS,
    SCHEMA_VERSION_V2,
    _atomic_write_baseline,
    _facade_attr,
    create_default_baseline,
    extract_baseline_metrics_v1_fallback,
    find_non_finite_metric_keys,
    get_profile_bounds,
    load_baseline,
    parse_schema_version_tuple,
    resolve_effective_floors,
    resolve_project_profile,
)
from _internal.quality_baseline_manager.baseline_writer import (  # noqa: F401
    BASELINE_CAS_CONFLICT,
    _authorize_ratchet_down_governance,
    _clamp_v4_duration_max,
    _is_default_or_unset_v4_cap,
    _ratchet_up_threshold_min,
    _read_finite_threshold_max,
    _resolve_write_schema_version,
    _sync_duration_threshold_max,
    _sync_recalibrated_threshold_min,
    _target_v4_duration_ceil,
    baseline_mutex,
    check_baseline_cas,
    compute_baseline_file_sha256,
)
from _internal.quality_baseline_manager.oracle_lock_audit import (  # noqa: F401
    _MANDATORY_SUB_LOCK_TARGETS,
    _check_combined_lock_sha,
    _check_mandatory_extra_hub_locks,
    _check_single_oracle_entry,
    _check_untracked_oracle_files,
    _collect_lock_items,
    _collect_missing_lock_anomalies,
    _is_full_hub_for_locks,
    _is_hex_sha256,
    _oracle_anom,
    _read_lock_target_field,
    _resolve_lock_target_for_ws,
    _resolve_locked_target_file,
    _verify_oracle_lock_coherence,
)
from _internal.quality_baseline_manager.profile_bounds import is_fe_only_external_app
from _internal.quality_baseline_manager.ratchet_helpers import (  # noqa: F401
    _DIRECTION_SPECS,
    _RATCHET_DOWN_COVERAGE_KEYS,
    _allows_authorized_ratchet_down,
    _build_and_apply_recalibration,
    _check_test_floor_and_rate,
    _check_zero_fail_and_skip,
    _collect_missing_required_metrics,
    _compare_metric_regressions,
    _eval_bounded_grid_count,
    _eval_per_grid_bounds,
    _eval_ratchet_or_bounded_grid,
    _eval_single_regression,
    _gate_fail,
    _is_key_applicable,
    _metric_bound,
    _mirror_pass_rate_aliases,
    _ratchet_allows_coverage_key,
    _ratchet_allows_test_count_key,
    _required_keys_for_eval,
    _sanitize_and_expand_metrics,
    _validate_legitimate_update_gate,
)


def _build_non_finite_compliance_err(bad_nf: List[str]) -> Tuple[dict, None]:
    return (
        {
            "status": "ERROR",
            "verdict": "FAIL",
            "message": f"Metriche non finite (NaN/Inf) rifiutate: {', '.join(bad_nf)}.",
            "regressions": [
                {
                    "metric": bad_nf[0],
                    "baseline_value": "FINITE",
                    "current_value": "NON_FINITE",
                    "error_code": "NON_FINITE_METRIC",
                    "message": f"Metrica {bad_nf[0]} non finita (NaN/Inf).",
                }
            ],
        },
        None,
    )


def _load_baseline_safe(
    load_fn: Callable[[str], Optional[dict]],
    baseline_path: str,
    preloaded_baseline: Optional[dict],
) -> Tuple[Optional[dict], Optional[dict]]:
    if preloaded_baseline is not None:
        return preloaded_baseline, None
    try:
        return load_fn(baseline_path), None
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        return None, {
            "status": "ERROR",
            "verdict": "FAIL",
            "message": f"Errore lettura baseline in {baseline_path}: {exc}",
            "regressions": [
                {"metric": "__corrupted_baseline__", "message": f"Baseline JSON corrotto: {exc}"}
            ],
        }


def _resolve_compliance_floors(
    baseline: dict,
    baseline_path: str,
    effective_metrics: Dict[str, Any],
) -> Tuple[str, Any, int, float, float, float, bool, bool]:
    raw_sv = baseline.get("schema_version", 0)
    sv_tuple = parse_schema_version_tuple(raw_sv, (0, 0))
    profile = resolve_project_profile(baseline, baseline_path, metrics=effective_metrics)
    p_bounds = get_profile_bounds(profile, raw_sv)
    if sv_tuple >= (5, 0):
        return profile, raw_sv, 1, 0.0, 0.0, 0.0, False, False
    if profile == "external_app":
        tests_floor = (
            0 if is_fe_only_external_app(baseline, baseline_path) else EXTERNAL_APP_TESTS_FLOOR
        )
        return profile, raw_sv, tests_floor, 0.0, 0.0, 0.0, False, False
    min_t, min_c, min_b, grid_on = resolve_effective_floors(baseline_path, effective_metrics)
    min_stmt = p_bounds["statement_coverage_floor"] if sv_tuple >= (4, 1) else 0.0
    if sv_tuple >= (4, 1):
        min_b = max(min_b, p_bounds["branch_coverage_floor"])
    return (
        profile,
        raw_sv,
        min_t,
        min_c,
        min_b,
        min_stmt,
        grid_on,
        bool(p_bounds["monkeypatch_density_mandatory"]),
    )


def _evaluate_baseline_compliance(
    baseline_path: str,
    current_metrics: dict,
    project_name: str = "NK_Project",
    preloaded_baseline: Optional[dict] = None,
    allow_ratchet_down: bool = False,
    read_only: bool = False,
    *,
    duration_ceiling_s: Optional[float] = None,
) -> Tuple[dict, Optional[dict]]:
    load_fn = _facade_attr("load_baseline", load_baseline)
    write_fn = _facade_attr("_atomic_write_baseline", _atomic_write_baseline)
    lock_fn = _facade_attr("_verify_oracle_lock_coherence", _verify_oracle_lock_coherence)
    if duration_ceiling_s is not None and (
        isinstance(duration_ceiling_s, bool)
        or not isinstance(duration_ceiling_s, (int, float))
        or not math.isfinite(float(duration_ceiling_s))
        or float(duration_ceiling_s) <= 0.0
    ):
        return (
            {
                "status": "REJECTED",
                "verdict": "FAIL",
                "message": f"duration_ceiling_s non valido: {duration_ceiling_s!r}",
                "regressions": [
                    {"metric": "pytest_duration_s", "message": "duration_ceiling_s non valido"}
                ],
            },
            None,
        )
    if bad_nf := find_non_finite_metric_keys(current_metrics):
        return _build_non_finite_compliance_err(bad_nf)
    baseline, load_err = _load_baseline_safe(load_fn, baseline_path, preloaded_baseline)
    if load_err is not None:
        return load_err, None
    effective_metrics = _sanitize_and_expand_metrics(current_metrics)
    if baseline is None:
        if read_only:
            return (
                {
                    "status": "MISSING",
                    "verdict": "FAIL",
                    "message": f"Baseline assente in {baseline_path} (modalita check read-only).",
                    "regressions": [
                        {
                            "metric": "__missing_baseline__",
                            "message": f"Baseline non trovato: {baseline_path}",
                        }
                    ],
                },
                None,
            )
        new_baseline = create_default_baseline(project_name, effective_metrics)
        if (
            resolve_project_profile(
                None,
                baseline_path,
                metrics=current_metrics if isinstance(current_metrics, dict) else None,
            )
            == "external_app"
        ):
            new_baseline["project_profile"] = "external_app"
        write_fn(baseline_path, new_baseline)
        return (
            {
                "status": "INITIALIZED",
                "verdict": "PASS",
                "message": f"Nuovo baseline di qualita inizializzato in {baseline_path}",
                "regressions": [],
            },
            new_baseline,
        )
    if "metrics" in baseline and not isinstance(baseline.get("metrics"), dict):
        return (
            {
                "status": "ERROR",
                "verdict": "FAIL",
                "message": "Sezione metrics non valida nel file baseline.",
                "regressions": [{"metric": "metrics", "message": "Formato metrics non valido"}],
            },
            baseline,
        )
    profile, raw_sv, min_t, min_c, min_b, min_stmt, grid_on, mp_mand = _resolve_compliance_floors(
        baseline, baseline_path, effective_metrics
    )
    sv_tuple = parse_schema_version_tuple(raw_sv, (0, 0))
    is_v5 = sv_tuple >= (5, 0)
    is_v3, is_v4 = (sv_tuple >= (3, 0) and not is_v5), (sv_tuple >= (4, 0) and not is_v5)
    baseline_metrics = extract_baseline_metrics_v1_fallback(baseline)
    cov_dur_raw = _metric_bound(
        effective_metrics.get("pytest_coverage_duration_s"),
        "value",
        effective_metrics.get("pytest_coverage_duration_s"),
    )
    cov_only_pass = (
        isinstance(current_metrics, dict)
        and current_metrics.get("base_duration_source") == "coverage_pass"
        and current_metrics.get("pytest_duration_s") is None
        and isinstance(cov_dur_raw, (int, float))
        and not isinstance(cov_dur_raw, bool)
        and math.isfinite(float(cov_dur_raw))
    )
    regressions = _compare_metric_regressions(
        baseline_metrics,
        effective_metrics,
        allow_ratchet_down,
        grid_mode=grid_on,
        min_tests_floor=min_t,
        min_comb_floor=min_c,
        min_branch_floor=min_b,
        allow_coverage_jitter=bool(read_only),
        schema_v3_bounded=is_v3,
        schema_v4_lean=(is_v4 and profile == "hub_lean"),
        profile=profile,
        schema_version=raw_sv,
        min_stmt_floor=min_stmt,
        monkeypatch_mandatory=mp_mand,
        duration_ceiling_s=float(duration_ceiling_s) if duration_ceiling_s is not None else None,
        baseline_os=baseline.get("baseline_os"),
        cov_only_pass=cov_only_pass,
    )
    regressions.extend(lock_fn(baseline_path))
    verdict = "FAIL" if regressions else "PASS"
    details_str = (
        "; ".join(r.get("message", "") for r in regressions)
        if regressions
        else "Baseline e oracle_lock coerenti."
    )
    return (
        {
            "status": "SUCCESS",
            "verdict": verdict,
            "baseline_date": baseline.get("baseline_date"),
            "metrics_checked": len([k for k in effective_metrics if k in baseline_metrics]),
            "regressions": regressions,
            "details": details_str,
        },
        baseline,
    )


def _check_baseline_compliance_ro(
    baseline_path: str,
    current_metrics: dict,
    project_name: str,
    allow_ratchet_down: bool,
    *,
    duration_ceiling_s: Optional[float] = None,
) -> dict:
    eval_fn = _facade_attr("_evaluate_baseline_compliance", _evaluate_baseline_compliance)
    try:
        params = inspect.signature(eval_fn).parameters
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        has_ro = "read_only" in params or has_kw
        has_dur = "duration_ceiling_s" in params or has_kw
    except (TypeError, ValueError):
        has_ro, has_dur = False, False
    kw: Dict[str, Any] = {"project_name": project_name, "allow_ratchet_down": allow_ratchet_down}
    if has_ro:
        kw["read_only"] = True
    if duration_ceiling_s is not None and has_dur:
        kw["duration_ceiling_s"] = duration_ceiling_s
    compliance, _ = eval_fn(baseline_path, current_metrics, **kw)
    return compliance


def check_baseline_compliance(
    baseline_path: str,
    current_metrics: dict,
    project_name: str = "NK_Project",
    allow_ratchet_down: bool = False,
    *,
    duration_ceiling_s: Optional[float] = None,
) -> dict:
    """Verifica rigorosamente read-only che nessuna metrica corrente sia regredita."""
    return _check_baseline_compliance_ro(
        baseline_path,
        current_metrics,
        project_name,
        allow_ratchet_down,
        duration_ceiling_s=duration_ceiling_s,
    )


def _write_v2_metric_entry(
    baseline: dict,
    metrics_section: dict,
    k: str,
    raw_v: Any,
    allow_ratchet_down: bool,
    min_comb_floor: float,
    min_branch_floor: float,
    *,
    schema_v4_lean: bool = False,
    schema_version: Any = 4,
) -> None:
    v = raw_v.get("value") if isinstance(raw_v, dict) else raw_v
    if k in baseline and not isinstance(baseline[k], dict):
        baseline[k] = v
    if isinstance(metrics_section.get(k), dict):
        metrics_section[k]["value"] = v
        if allow_ratchet_down:
            _sync_recalibrated_threshold_min(
                metrics_section[k], k, v, min_comb_floor, min_branch_floor
            )
        else:
            _ratchet_up_threshold_min(metrics_section[k], k, v)
    else:
        metrics_section[k] = {
            "value": v,
            "direction": "lower_is_better" if k in LOWER_IS_BETTER_KEYS else "higher_is_better",
        }
    _sync_duration_threshold_max(
        metrics_section[k], k, schema_v4_lean=schema_v4_lean, schema_version=schema_version
    )


def _apply_v2_baseline_write(
    baseline_path: str,
    baseline: dict,
    new_metrics: dict,
    reason: Optional[str],
    write_fn: Any,
    *,
    allow_ratchet_down: bool = False,
    min_comb_floor: float = 85.0,
    min_branch_floor: float = 75.0,
) -> dict:
    clean_metrics = {
        k: v
        for k, v in new_metrics.items()
        if k
        not in (
            "__recalibrate_authorized__",
            "_recalibrated",
            "mutation_active",
            "grid_mode",
            "per_grid_counts",
            "project_profile",
            "base_duration_source",
        )
        and k not in PHANTOM_V1_METRIC_KEYS
    }
    now_iso = datetime.now().isoformat()
    sv_tuple = parse_schema_version_tuple(baseline.get("schema_version"), (SCHEMA_VERSION_V2, 0))
    if sv_tuple < (SCHEMA_VERSION_V2, 0):
        sv_tuple = (SCHEMA_VERSION_V2, 0)
    is_v4 = (sv_tuple >= (4, 0)) and (
        resolve_project_profile(baseline, baseline_path) == "hub_lean"
    )
    eff_sv = _resolve_write_schema_version(sv_tuple)
    baseline["_version"] = DEFAULT_BASELINE_VERSION
    baseline["schema_version"] = eff_sv
    baseline["last_updated"] = now_iso
    baseline.pop("_recalibrated", None)
    if (bds := new_metrics.get("base_duration_source")) is not None:
        baseline["base_duration_source"] = str(bds)
    metrics_section = baseline.setdefault("metrics", {})
    if isinstance(metrics_section, dict):
        metrics_section.pop("base_duration_source", None)
        for p_key in [k for k in metrics_section if k in PHANTOM_V1_METRIC_KEYS]:
            metrics_section.pop(p_key, None)
        for k, raw_v in clean_metrics.items():
            _write_v2_metric_entry(
                baseline,
                metrics_section,
                k,
                raw_v,
                allow_ratchet_down,
                min_comb_floor,
                min_branch_floor,
                schema_v4_lean=is_v4,
                schema_version=eff_sv,
            )
    hist_entry: Dict[str, Any] = {"timestamp": now_iso, "metrics": clean_metrics}
    if (bds_h := new_metrics.get("base_duration_source")) is not None:
        hist_entry["base_duration_source"] = str(bds_h)
    if reason:
        hist_entry["reason"] = str(reason).strip()
    baseline.setdefault("history", []).append(hist_entry)
    write_fn(baseline_path, baseline)
    return {
        "status": "UPDATED",
        "verdict": "PASS",
        "message": f"Quality Baseline Schema v{eff_sv} aggiornato in {baseline_path}",
        "regressions": [],
    }


def _run_locked_baseline_update(
    baseline_path: str,
    new_metrics: dict,
    allow_ratchet_down: bool,
    reason: Optional[str],
    expected_baseline_sha256: Optional[str],
    write_fn: Any,
    eval_fn: Any,
) -> dict:
    with baseline_mutex(baseline_path):
        cas_ok, _cur_sha, cas_err = check_baseline_cas(baseline_path, expected_baseline_sha256)
        if not cas_ok and cas_err is not None:
            return cas_err
        compliance, baseline = eval_fn(
            baseline_path, new_metrics, allow_ratchet_down=allow_ratchet_down
        )
        if compliance.get("status") == "INITIALIZED":
            return compliance
        if compliance.get("verdict") == "FAIL" or compliance.get("status") == "ERROR":
            return {
                "status": "REJECTED",
                "verdict": "FAIL",
                "message": compliance.get(
                    "message", "Aggiornamento rifiutato per violazione Ratchet."
                ),
                "regressions": compliance.get("regressions", []),
            }
        if baseline is None:
            return compliance
        _prof, _sv, _mt, min_c, min_b, _ms, _gr, _mp = _resolve_compliance_floors(
            baseline, baseline_path, _sanitize_and_expand_metrics(new_metrics)
        )
        return _apply_v2_baseline_write(
            baseline_path,
            baseline,
            new_metrics,
            reason,
            write_fn,
            allow_ratchet_down=allow_ratchet_down,
            min_comb_floor=min_c,
            min_branch_floor=min_b,
        )


def _resolve_update_min_floor(load_fn: Any, baseline_path: str, new_metrics: Any) -> int:
    try:
        bl_obj = load_fn(baseline_path)
    except (OSError, ValueError, json.JSONDecodeError):
        bl_obj = None
    prof = resolve_project_profile(
        bl_obj if isinstance(bl_obj, dict) else None,
        baseline_path,
        metrics=new_metrics if isinstance(new_metrics, dict) else None,
    )
    if prof == "external_app":
        return (
            0
            if is_fe_only_external_app(bl_obj if isinstance(bl_obj, dict) else None, baseline_path)
            else EXTERNAL_APP_TESTS_FLOOR
        )
    return resolve_effective_floors(
        baseline_path, new_metrics if isinstance(new_metrics, dict) else None
    )[0]


def update_baseline_metrics(
    baseline_path: str,
    new_metrics: dict,
    allow_ratchet_down: bool = False,
    reason: Optional[str] = None,
    *,
    expected_baseline_sha256: Optional[str] = None,
    governance_token: Optional[str] = None,
    require_governance_auth: bool = False,
    governance_already_authorized: bool = False,
) -> dict:
    """Verifica floor dinamico (legacy 93 / Grid-7 35 / v4.1 120..500 / v4.2 120..1050 / v4.3
    120..100000 / external_app 1..100000), CAS SHA-256 e Ratchet.
    """
    load_fn = _facade_attr("load_baseline", load_baseline)
    write_fn = _facade_attr("_atomic_write_baseline", _atomic_write_baseline)
    eval_fn = _facade_attr("_evaluate_baseline_compliance", _evaluate_baseline_compliance)
    if (
        not governance_already_authorized
        and (
            auth_err := _authorize_ratchet_down_governance(
                allow_ratchet_down,
                reason,
                governance_token,
                require_governance_auth,
                baseline_path=baseline_path,
            )
        )
        is not None
    ):
        return auth_err
    min_floor = _resolve_update_min_floor(load_fn, baseline_path, new_metrics)
    gate_err = _validate_legitimate_update_gate(new_metrics, min_floor=min_floor)
    if gate_err is not None:
        try:
            load_fn(baseline_path)
        except (json.JSONDecodeError, ValueError, OSError) as exc:
            return {
                "status": "REJECTED",
                "verdict": "FAIL",
                "message": f"Errore lettura baseline in {baseline_path}: {exc}",
                "regressions": [
                    {
                        "metric": "__corrupted_baseline__",
                        "message": f"Baseline JSON corrotto: {exc}",
                    }
                ],
            }
        return gate_err
    return _run_locked_baseline_update(
        baseline_path,
        new_metrics,
        allow_ratchet_down,
        reason,
        expected_baseline_sha256,
        write_fn,
        eval_fn,
    )


def recalibrate_baseline(
    baseline_path: str,
    target_golden_tests: int = CONSTITUTIONAL_GOLDEN_FLOOR,
    allow_ratchet_down: bool = False,
    *,
    pytest_duration_s: Optional[float] = None,
    combined_coverage_pct: Optional[float] = None,
    statement_coverage_pct: Optional[float] = None,
    true_branch_coverage_pct: Optional[float] = None,
    monkeypatch_density: Optional[float] = None,
    reason: Optional[str] = None,
    governance_token: Optional[str] = None,
    require_governance_auth: bool = False,
) -> dict:
    """
    Ricalibra il baseline rispettando floor dinamici (legacy 93 / Grid-7 35) e allow_ratchet_down.
    """
    if (
        auth_err := _authorize_ratchet_down_governance(
            allow_ratchet_down,
            reason,
            governance_token,
            require_governance_auth,
            baseline_path=baseline_path,
        )
    ) is not None:
        return auth_err
    min_floor = _resolve_update_min_floor(
        _facade_attr("load_baseline", load_baseline), baseline_path, None
    )
    if target_golden_tests < min_floor:
        return {
            "status": "REJECTED",
            "verdict": "FAIL",
            "message": (
                f"Soglia {target_golden_tests} inferiore al minimo costituzionale ({min_floor})."
            ),
            "regressions": [],
        }
    return _build_and_apply_recalibration(
        baseline_path,
        target_golden_tests,
        allow_ratchet_down,
        pytest_duration_s,
        combined_coverage_pct,
        statement_coverage_pct=statement_coverage_pct,
        true_branch_coverage_pct=true_branch_coverage_pct,
        monkeypatch_density=monkeypatch_density,
        reason=reason,
        update_fn=update_baseline_metrics,
        governance_token=governance_token,
        require_governance_auth=False,
        governance_already_authorized=True,
    )


__all__ = [
    "BASELINE_CAS_CONFLICT",
    "baseline_mutex",
    "check_baseline_cas",
    "check_baseline_compliance",
    "compute_baseline_file_sha256",
    "recalibrate_baseline",
    "update_baseline_metrics",
]
