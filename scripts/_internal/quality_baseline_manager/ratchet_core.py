# -*- coding: utf-8 -*-
"""Valutazione conformita Ratchet Schema v2/v3, CAS baseline mutex, check read-only e ricalibrazione."""

from __future__ import annotations

import inspect
import json
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from _internal.quality_baseline_manager.cas_guard import baseline_mutex, check_baseline_cas
from _internal.quality_baseline_manager.constants import (
    CONSTITUTIONAL_GOLDEN_FLOOR,
    DEFAULT_BASELINE_VERSION,
    LOWER_IS_BETTER_KEYS,
    PHANTOM_V1_METRIC_KEYS,
    SCHEMA_VERSION_V2,
    _atomic_write_baseline,
    _facade_attr,
    _verify_oracle_lock_coherence,
    create_default_baseline,
    extract_baseline_metrics_v1_fallback,
    load_baseline,
    resolve_effective_floors,
)
from _internal.quality_baseline_manager.ratchet_helpers import (  # noqa: F401
    _DIRECTION_SPECS,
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
    _required_keys_for_eval,
    _sanitize_and_expand_metrics,
    _validate_legitimate_update_gate,
)
from _internal.quality_baseline_manager.recalibrate_helpers import (  # noqa: F401
    _RATCHET_DOWN_COVERAGE_KEYS,
    _allows_authorized_ratchet_down,
    _build_and_apply_recalibration,
    _ratchet_allows_coverage_key,
    _ratchet_allows_test_count_key,
)


def _evaluate_baseline_compliance(
    baseline_path: str, current_metrics: dict, project_name: str = "NK_Project",
    preloaded_baseline: Optional[dict] = None, allow_ratchet_down: bool = False, read_only: bool = False,
) -> Tuple[dict, Optional[dict]]:
    load_fn = _facade_attr("load_baseline", load_baseline)
    write_fn = _facade_attr("_atomic_write_baseline", _atomic_write_baseline)
    lock_fn = _facade_attr("_verify_oracle_lock_coherence", _verify_oracle_lock_coherence)

    if preloaded_baseline is not None:
        baseline: Optional[dict] = preloaded_baseline
    else:
        try:
            baseline = load_fn(baseline_path)
        except (json.JSONDecodeError, ValueError, OSError) as exc:
            return ({"status": "ERROR", "verdict": "FAIL", "message": f"Errore lettura baseline in {baseline_path}: {exc}", "regressions": [{"metric": "__corrupted_baseline__", "message": f"Baseline JSON corrotto: {exc}"}]}, None)

    effective_metrics = _sanitize_and_expand_metrics(current_metrics)
    if baseline is None:
        if read_only:
            return ({"status": "MISSING", "verdict": "FAIL", "message": f"Baseline assente in {baseline_path} (modalita check read-only).", "regressions": [{"metric": "__missing_baseline__", "message": f"Baseline non trovato: {baseline_path}"}]}, None)
        new_baseline = create_default_baseline(project_name, effective_metrics)
        write_fn(baseline_path, new_baseline)
        return ({"status": "INITIALIZED", "verdict": "PASS", "message": f"Nuovo baseline di qualita inizializzato in {baseline_path}", "regressions": []}, new_baseline)

    if "metrics" in baseline and not isinstance(baseline.get("metrics"), dict):
        return ({"status": "ERROR", "verdict": "FAIL", "message": "Sezione metrics non valida nel file baseline.", "regressions": [{"metric": "metrics", "message": "Formato metrics non valido"}]}, baseline)

    min_t, min_c, min_b, grid_on = resolve_effective_floors(baseline_path, effective_metrics)
    baseline_metrics = extract_baseline_metrics_v1_fallback(baseline)
    regressions = _compare_metric_regressions(
        baseline_metrics, effective_metrics, allow_ratchet_down,
        grid_mode=grid_on, min_tests_floor=min_t, min_comb_floor=min_c, min_branch_floor=min_b,
    )
    regressions.extend(lock_fn(baseline_path))
    verdict = "FAIL" if regressions else "PASS"
    details_str = "; ".join(r.get("message", "") for r in regressions) if regressions else "Baseline e oracle_lock coerenti."
    return ({"status": "SUCCESS", "verdict": verdict, "baseline_date": baseline.get("baseline_date"), "metrics_checked": len([k for k in effective_metrics if k in baseline_metrics]), "regressions": regressions, "details": details_str}, baseline)


def _check_baseline_compliance_ro(baseline_path: str, current_metrics: dict, project_name: str, allow_ratchet_down: bool) -> dict:
    eval_fn = _facade_attr("_evaluate_baseline_compliance", _evaluate_baseline_compliance)
    try:
        params = inspect.signature(eval_fn).parameters
        has_ro = "read_only" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        has_ro = False
    if has_ro:
        compliance, _ = eval_fn(baseline_path, current_metrics, project_name=project_name, allow_ratchet_down=allow_ratchet_down, read_only=True)
    else:
        compliance, _ = eval_fn(baseline_path, current_metrics, project_name=project_name, allow_ratchet_down=allow_ratchet_down)
    return compliance


def check_baseline_compliance(baseline_path: str, current_metrics: dict, project_name: str = "NK_Project", allow_ratchet_down: bool = False) -> dict:
    """Verifica rigorosamente read-only che nessuna metrica corrente sia regredita."""
    return _check_baseline_compliance_ro(baseline_path, current_metrics, project_name, allow_ratchet_down)


def _sync_recalibrated_threshold_min(
    entry: Dict[str, Any], metric_key: str, raw_val: Any, min_comb_floor: float, min_branch_floor: float,
) -> None:
    """Aggiorna threshold_min su allow_ratchet_down per evitare fail al check successivo."""
    if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
        return
    if "threshold_min" not in entry or metric_key not in _RATCHET_DOWN_COVERAGE_KEYS:
        return
    floor = min_branch_floor if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct") else min_comb_floor
    entry["threshold_min"] = round(max(floor, float(raw_val) - 1.0), 2)


def _write_v2_metric_entry(
    baseline: dict, metrics_section: dict, k: str, raw_v: Any, allow_ratchet_down: bool, min_comb_floor: float, min_branch_floor: float,
) -> None:
    v = raw_v.get("value") if isinstance(raw_v, dict) else raw_v
    if k in baseline and not isinstance(baseline[k], dict):
        baseline[k] = v
    if isinstance(metrics_section.get(k), dict):
        metrics_section[k]["value"] = v
        if allow_ratchet_down:
            _sync_recalibrated_threshold_min(metrics_section[k], k, v, min_comb_floor, min_branch_floor)
    else:
        metrics_section[k] = {"value": v, "direction": "lower_is_better" if k in LOWER_IS_BETTER_KEYS else "higher_is_better"}


def _apply_v2_baseline_write(
    baseline_path: str, baseline: dict, new_metrics: dict, reason: Optional[str], write_fn: Any,
    *, allow_ratchet_down: bool = False, min_comb_floor: float = 85.0, min_branch_floor: float = 75.0,
) -> dict:
    clean_metrics = {
        k: v for k, v in new_metrics.items()
        if k not in ("__recalibrate_authorized__", "_recalibrated", "mutation_active", "grid_mode", "per_grid_counts") and k not in PHANTOM_V1_METRIC_KEYS
    }
    now_iso = datetime.now().isoformat()
    baseline["_version"] = DEFAULT_BASELINE_VERSION
    baseline["schema_version"] = SCHEMA_VERSION_V2
    baseline["last_updated"] = now_iso
    baseline.pop("_recalibrated", None)
    metrics_section = baseline.setdefault("metrics", {})
    if isinstance(metrics_section, dict):
        for p_key in [k for k in metrics_section if k in PHANTOM_V1_METRIC_KEYS]:
            metrics_section.pop(p_key, None)
        for k, raw_v in clean_metrics.items():
            _write_v2_metric_entry(baseline, metrics_section, k, raw_v, allow_ratchet_down, min_comb_floor, min_branch_floor)
    hist_entry: Dict[str, Any] = {"timestamp": now_iso, "metrics": clean_metrics}
    if reason:
        hist_entry["reason"] = str(reason).strip()
    baseline.setdefault("history", []).append(hist_entry)
    write_fn(baseline_path, baseline)
    return {"status": "UPDATED", "verdict": "PASS", "message": f"Quality Baseline Schema v2 aggiornato in {baseline_path}", "regressions": []}


def _run_locked_baseline_update(
    baseline_path: str, new_metrics: dict, allow_ratchet_down: bool, reason: Optional[str],
    expected_baseline_sha256: Optional[str], write_fn: Any, eval_fn: Any,
) -> dict:
    with baseline_mutex(baseline_path):
        cas_ok, _cur_sha, cas_err = check_baseline_cas(baseline_path, expected_baseline_sha256)
        if not cas_ok and cas_err is not None:
            return cas_err
        compliance, baseline = eval_fn(baseline_path, new_metrics, allow_ratchet_down=allow_ratchet_down)
        if compliance.get("status") == "INITIALIZED":
            return compliance
        if compliance.get("verdict") == "FAIL" or compliance.get("status") == "ERROR":
            return {"status": "REJECTED", "verdict": "FAIL", "message": compliance.get("message", "Aggiornamento rifiutato per violazione Ratchet."), "regressions": compliance.get("regressions", [])}
        if baseline is None:
            return compliance
        _min_t, min_c, min_b, _g = resolve_effective_floors(baseline_path, new_metrics)
        return _apply_v2_baseline_write(
            baseline_path, baseline, new_metrics, reason, write_fn,
            allow_ratchet_down=allow_ratchet_down, min_comb_floor=min_c, min_branch_floor=min_b,
        )


def update_baseline_metrics(
    baseline_path: str, new_metrics: dict, allow_ratchet_down: bool = False, reason: Optional[str] = None,
    *, expected_baseline_sha256: Optional[str] = None,
) -> dict:
    """Verifica floor dinamico (legacy 93 / Grid-7 35), CAS SHA-256 sotto Win32NamedMutex, pass_rate 100% e Ratchet."""
    load_fn = _facade_attr("load_baseline", load_baseline)
    write_fn = _facade_attr("_atomic_write_baseline", _atomic_write_baseline)
    eval_fn = _facade_attr("_evaluate_baseline_compliance", _evaluate_baseline_compliance)

    min_floor, _, _, _ = resolve_effective_floors(baseline_path, new_metrics if isinstance(new_metrics, dict) else None)
    gate_err = _validate_legitimate_update_gate(new_metrics, min_floor=min_floor)
    if gate_err is not None:
        try:
            load_fn(baseline_path)
        except (json.JSONDecodeError, ValueError, OSError) as exc:
            return {"status": "REJECTED", "verdict": "FAIL", "message": f"Errore lettura baseline in {baseline_path}: {exc}", "regressions": [{"metric": "__corrupted_baseline__", "message": f"Baseline JSON corrotto: {exc}"}]}
        return gate_err

    return _run_locked_baseline_update(
        baseline_path, new_metrics, allow_ratchet_down, reason, expected_baseline_sha256, write_fn, eval_fn,
    )


def recalibrate_baseline(
    baseline_path: str, target_golden_tests: int = CONSTITUTIONAL_GOLDEN_FLOOR, allow_ratchet_down: bool = False,
    *, pytest_duration_s: Optional[float] = None, combined_coverage_pct: Optional[float] = None,
    statement_coverage_pct: Optional[float] = None, true_branch_coverage_pct: Optional[float] = None,
    reason: Optional[str] = None,
) -> dict:
    """Ricalibra il baseline rispettando floor dinamici (legacy 93 / Grid-7 35) e allow_ratchet_down."""
    min_floor, _, _, _ = resolve_effective_floors(baseline_path)
    if target_golden_tests < min_floor:
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Soglia {target_golden_tests} inferiore al minimo costituzionale ({min_floor}).", "regressions": []}
    return _build_and_apply_recalibration(
        baseline_path, target_golden_tests, allow_ratchet_down, pytest_duration_s, combined_coverage_pct,
        statement_coverage_pct=statement_coverage_pct, true_branch_coverage_pct=true_branch_coverage_pct,
        reason=reason, update_fn=update_baseline_metrics,
    )
