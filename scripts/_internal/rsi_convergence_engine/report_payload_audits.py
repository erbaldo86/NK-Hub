# -*- coding: utf-8 -*-
# [ROLE]: Fail-closed DAST, mutation, SAST, coverage, and injected test payload auditors.
"""Auditori fail-closed per payload report DAST, mutation, SAST, coverage e test iniettati."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple, Union

from _internal.nk_common.dast_contract import validate_dast_report_tristate
from _internal.nk_common.io import is_reparse_entry

from _internal.rsi_convergence_engine.lane_telemetry_helpers import verify_external_report_hmac

MIN_KILL_RATE_FLOOR: float = 0.80

_BENCH_COV_KEYS: Tuple[str, ...] = (
    "duration_s",
    "pytest_coverage_duration_s",
    "diff_branch_coverage_pct",
    "branch_coverage_pct",
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "combined_coverage_pct",
)


def _is_valid_num_dast(val: Any) -> bool:
    if isinstance(val, bool):
        return False
    if isinstance(val, int):
        return True
    return isinstance(val, float) and math.isfinite(val)


def _as_nonneg_int_dast(val: Any) -> Optional[int]:
    if not _is_valid_num_dast(val):
        return None
    fval = float(val)
    return int(fval) if fval >= 0.0 else None


def _exit_code_ok_dast(payload: Dict[str, Any], *, allow_none: bool = True) -> bool:
    if "exit_code" not in payload or payload["exit_code"] is None:
        return allow_none
    ec = payload["exit_code"]
    return isinstance(ec, int) and not isinstance(ec, bool) and ec == 0


_is_valid_num = _is_valid_num_dast
_as_nonneg_int = _as_nonneg_int_dast
_exit_code_ok = _exit_code_ok_dast


def audit_dast_report_payload_impl(
    dast_report: Optional[Any],
    load_fn: Callable[..., Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
    strict_ci: bool = False,
) -> Dict[str, Any]:
    """Valuta un report JSON o dict prodotto da dast_sandbox_runner (zero falso green)."""
    payload, early = load_fn(
        dast_report, "DAST", domain="dast", repo_root=repo_root, require_hmac=require_hmac
    )
    if early is not None:
        return {**early, "f_holdout": 0}
    if payload is None:
        return {
            "passed": False,
            "skipped": False,
            "f_holdout": 0,
            "high_findings": 1,
            "violations": ["DAST report assente."],
        }
    ok, f_holdout, err = validate_dast_report_tristate(
        payload, strict_ci=strict_ci, mode="rsi_sanitizer"
    )
    if ok:
        return {
            "passed": True,
            "skipped": False,
            "f_holdout": f_holdout,
            "high_findings": 0,
            "violations": [],
        }
    return {
        "passed": False,
        "skipped": False,
        "f_holdout": f_holdout,
        "high_findings": 1,
        "violations": [f"DAST report fallito o incompleto: {err}."],
    }


def _has_invalid_status(
    payload: Dict[str, Any], allowed: Tuple[str, ...] = ("PASS",)
) -> Tuple[bool, str]:
    if "status" not in payload:
        return False, ""
    raw = payload.get("status")
    if raw is None or not str(raw).strip():
        return True, "EMPTY_OR_NONE_STATUS"
    up = str(raw).strip().upper()
    return (up not in allowed), up


def _is_unsafe_or_missing_report_file(rep_path: Path) -> bool:
    return (
        is_reparse_entry(rep_path)
        or any(is_reparse_entry(p) for p in rep_path.parents)
        or not rep_path.is_file()
    )


def _load_json_report_dict(
    report: Optional[Any],
    label: str,
    *,
    domain: str = "",
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    if report is None:
        return None, {"passed": True, "skipped": True, "high_findings": 0, "violations": []}
    payload, from_file = report, isinstance(report, (str, Path))
    if from_file:
        rep_path = Path(report)
        if _is_unsafe_or_missing_report_file(rep_path):
            return None, {
                "passed": False,
                "skipped": False,
                "high_findings": 1,
                "violations": [f"{label} report non trovato o reparse: {rep_path}"],
            }
        try:
            payload = json.loads(rep_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, {
                "passed": False,
                "skipped": False,
                "high_findings": 1,
                "violations": [f"{label} report JSON invalido: {exc}"],
            }
    if not isinstance(payload, dict):
        return None, {
            "passed": False,
            "skipped": False,
            "high_findings": 1,
            "violations": [f"{label} report non valido: atteso dizionario JSON."],
        }
    if domain and (
        hmac_err := verify_external_report_hmac(
            domain, payload, repo_root, from_file=from_file, require_hmac=require_hmac
        )
    ):
        return None, {
            "passed": False,
            "skipped": False,
            "high_findings": 1,
            "violations": [hmac_err],
        }
    return payload, None


def _mutation_res(
    passed: bool, payload: Dict[str, Any], msg: Optional[str] = None
) -> Dict[str, Any]:
    return {
        "passed": passed,
        "skipped": False,
        "kill_rate": payload.get("kill_rate"),
        "mutants_killed": payload.get("mutants_killed", 0),
        "mutants_total": payload.get("mutants_total", 0),
        "high_findings": 0 if passed else 1,
        "violations": [] if msg is None else [msg],
    }


def _mutation_precondition_error(payload: Dict[str, Any]) -> Optional[str]:
    if payload.get("budget_exhausted") is True or payload.get("timed_out") is True:
        return "Mutation gate fallito: budget/timeout esaurito (fail-closed)."
    if payload.get("is_dry_run") is True or payload.get("dry_run") is True:
        return "Mutation gate fallito: dry-run non valido."
    bad_status, status_val = _has_invalid_status(payload, ("PASS", "OK", "CERTIFIED_PASS"))
    return f"Mutation gate fallito: status invalido ({status_val})." if bad_status else None


def _killed_counts_valid(k_rate: float, tot_f: float, mutants_killed: Any) -> bool:
    if not tot_f.is_integer() or mutants_killed is None or not _is_valid_num(mutants_killed):
        return False
    k_f = float(mutants_killed)
    if not k_f.is_integer() or k_f < 0.0 or k_f > tot_f:
        return False
    return abs(k_rate - (k_f / tot_f)) <= 0.02


def _mutation_metrics_valid(kill_rate: Any, mutants_total: Any, mutants_killed: Any) -> bool:
    if not (_is_valid_num(kill_rate) and _is_valid_num(mutants_total) and float(mutants_total) > 0):
        return False
    k_rate = float(kill_rate)
    if not (0.0 <= k_rate <= 1.0):
        return False
    return _killed_counts_valid(k_rate, float(mutants_total), mutants_killed)


def _evaluate_mutation_dict_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Valuta kill-rate, mutants_total e floor minimo hardcoded (0.80)."""
    if err := _mutation_precondition_error(payload):
        return _mutation_res(False, payload, err)
    kill_rate, mutants_total, mutants_killed = (
        payload.get("kill_rate"),
        payload.get("mutants_total"),
        payload.get("mutants_killed"),
    )
    raw_min_rate = payload.get("min_kill_rate", MIN_KILL_RATE_FLOOR)
    if not _is_valid_num(raw_min_rate):
        return _mutation_res(
            False, payload, "Mutation gate fallito: min_kill_rate non valido o non finito."
        )
    min_rate = max(MIN_KILL_RATE_FLOOR, float(raw_min_rate))
    if not _mutation_metrics_valid(kill_rate, mutants_total, mutants_killed):
        return _mutation_res(
            False,
            payload,
            "Mutation gate fallito: campi kill_rate/mutants_total mancanti, None, NaN o zero.",
        )
    if payload.get("passed") is True and float(kill_rate) >= min_rate:
        return _mutation_res(True, payload)
    return _mutation_res(
        False,
        payload,
        f"Mutation gate fallito: kill_rate={kill_rate} "
        f"(killed={mutants_killed}/{mutants_total}, soglia={min_rate}).",
    )


def audit_mutation_report_payload(
    mutation_report: Optional[Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
) -> Dict[str, Any]:
    """Valuta in modo fail-closed un report mutation (zero falso green)."""
    payload, early = _load_json_report_dict(
        mutation_report, "Mutation", domain="mut", repo_root=repo_root, require_hmac=require_hmac
    )
    if early is not None or payload is None:
        return early or {
            "passed": False,
            "skipped": False,
            "high_findings": 1,
            "violations": ["Mutation report assente."],
        }
    return _evaluate_mutation_dict_payload(payload)


def _extract_sast_count(payload: Dict[str, Any]) -> Tuple[Optional[int], Optional[str]]:
    for key in (
        "sast_critical",
        "sast_violations_count",
        "critical_count",
        "total_sast_violations",
        "total_violations",
    ):
        if key in payload:
            val = _as_nonneg_int(payload[key])
            if val is None:
                return None, f"SAST report invalido: {key} invalido."
            return val, None
    if isinstance(payload.get("violations"), list):
        return len(payload["violations"]), None
    return None, "SAST report incompleto o failed."


def _extract_sast_taint(payload: Dict[str, Any]) -> Tuple[Optional[int], Optional[str]]:
    for key in ("sast_taint", "taint_findings", "taint_count", "s_taint"):
        if key in payload and payload[key] is not None:
            val = _as_nonneg_int(payload[key])
            if val is None:
                return None, f"SAST report invalido: {key} invalido."
            return val, None
    return 0, None


def _sast_tri_state_outcome(
    count_val: int, taint_val: int, status_val: str
) -> Tuple[Optional[bool], int, Optional[str]]:
    if status_val in ("UNVERIFIED", "TOOL_MISSING") and count_val == 0 and taint_val == 0:
        return None, 0, status_val
    ok = count_val == 0 and taint_val == 0
    return ok, (0 if ok else 1), None


def _format_sast_result(count_val: int, taint_val: int, status_val: str = "") -> Dict[str, Any]:
    ok, high_cnt, out_status = _sast_tri_state_outcome(count_val, taint_val, status_val)
    viols = ([f"SAST critici rilevati: {count_val}"] if count_val > 0 else []) + (
        [f"SAST taint rilevati: {taint_val}"] if taint_val > 0 else []
    )
    base: Dict[str, Any] = {
        "passed": ok,
        "skipped": False,
        "sast_critical": count_val,
        "sast_taint": taint_val,
        "high_findings": high_cnt,
        "violations": viols,
    }
    return {**base, "status": out_status} if out_status is not None else base


def _is_allowed_sast_status(
    payload: Dict[str, Any], *, strict_ci: bool = False
) -> Tuple[bool, str]:
    eff_strict = bool(strict_ci or payload.get("strict_ci") is True)
    allowed = (
        ("PASS", "OK", "CLEAN")
        if eff_strict
        else ("PASS", "OK", "CLEAN", "UNVERIFIED", "TOOL_MISSING")
    )
    return _has_invalid_status(payload, allowed)


def _evaluate_sast_dict_payload(
    payload: Dict[str, Any], *, strict_ci: bool = False
) -> Dict[str, Any]:
    bad_status, status_val = _is_allowed_sast_status(payload, strict_ci=strict_ci)
    if bad_status or payload.get("dry_run") is True or payload.get("is_dry_run") is True:
        return {
            "passed": False,
            "skipped": False,
            "sast_critical": 1,
            "sast_taint": 0,
            "high_findings": 1,
            "violations": [f"SAST report invalido: status={status_val or 'DRY_RUN'}."],
        }
    count_val, count_err = _extract_sast_count(payload)
    taint_val, taint_err = _extract_sast_taint(payload)
    err_msg = count_err or taint_err
    if err_msg or count_val is None or taint_val is None or payload.get("passed") is False:
        return {
            "passed": False,
            "skipped": False,
            "sast_critical": 1,
            "sast_taint": taint_val or 0,
            "high_findings": 1,
            "violations": [err_msg or "SAST report incompleto o failed."],
        }
    return _format_sast_result(count_val, taint_val, status_val)


def audit_sast_report_payload(
    sast_report: Optional[Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
    strict_ci: bool = False,
) -> Dict[str, Any]:
    """Valuta fail-closed un report SAST JSON rifiutando None, NaN e campi mancanti."""
    payload, early = _load_json_report_dict(
        sast_report, "SAST", domain="sast", repo_root=repo_root, require_hmac=require_hmac
    )
    if early is not None or payload is None:
        return (
            {**early, "sast_critical": 1, "sast_taint": 0}
            if early is not None
            else {
                "passed": False,
                "skipped": False,
                "sast_critical": 1,
                "sast_taint": 0,
                "high_findings": 1,
                "violations": ["SAST report assente."],
            }
        )
    return _evaluate_sast_dict_payload(payload, strict_ci=strict_ci)


def _cov_metric_ok(key: str, val: Any) -> bool:
    if key in ("duration_s", "pytest_coverage_duration_s"):
        return _is_valid_num(val) and float(val) >= 0.0
    return _pct_in_range(val)


def _has_injected_fail_flags(rep: Dict[str, Any]) -> bool:
    bad_flags = (
        ("passed", False),
        ("success", False),
        ("timed_out", True),
        ("memory_exceeded", True),
        ("dry_run", True),
        ("is_dry_run", True),
    )
    return any(rep.get(k) is v for k, v in bad_flags) or not _exit_code_ok(rep, allow_none=True)


def _all_cov_metrics_valid(test_report: Dict[str, Any]) -> bool:
    return all(
        _cov_metric_ok(k, test_report[k])
        for k in _BENCH_COV_KEYS
        if k in test_report and test_report[k] is not None
    )


def parse_injected_counts_ext(
    test_report: Dict[str, Any],
) -> Tuple[bool, str, Optional[Tuple[int, int, int, int, int]]]:
    """Estrae e valida (passed, failed, skipped, xfailed, deselected) da test_report iniettato."""
    if _has_injected_fail_flags(test_report):
        return False, "FAILED_OR_TIMED_OUT_OR_EXITCODE", None
    bad_status, status_val = _has_invalid_status(
        test_report, ("PASS", "OK", "CERTIFIED_PASS", "STATIC_PASS")
    )
    raw_vals = (
        test_report.get("tests_passed", test_report.get("passed_count", 0)),
        test_report.get("tests_failed", test_report.get("failed_count", 0)),
        test_report.get("tests_skipped", test_report.get("skipped_count", 0)),
        test_report.get("xfailed_count", test_report.get("xfailed", 0)),
        test_report.get("deselected_count", test_report.get("deselected", 0)),
    )
    parsed = tuple(_as_nonneg_int(v) for v in raw_vals)
    if bad_status or not _all_cov_metrics_valid(test_report) or any(v is None for v in parsed):
        return False, status_val or "INVALID_NUMERIC_OR_NONE", None
    return True, "", parsed  # type: ignore[return-value]


def injected_check_passed_ext(
    counts: Tuple[int, int, int, int, int], raw_total: Any
) -> Tuple[bool, int]:
    """Calcola b_total sanitizzato e verifica zero fail/skip/xfail/deselected
    con b_passed == b_total.
    """
    b_passed, b_failed, b_skipped, b_xfailed, b_desel = counts
    b_total = _as_nonneg_int(raw_total)
    b_total_i = -1 if b_total is None else b_total
    rep_ok = (
        b_failed == 0
        and b_skipped == 0
        and b_xfailed == 0
        and b_desel == 0
        and b_passed > 0
        and b_total_i > 0
        and b_passed == b_total_i
    )
    return rep_ok, max(0, b_total_i)


def _pct_in_range(val: Any) -> bool:
    return _is_valid_num(val) and 0.0 <= float(val) <= 100.0


def _validate_coverage_metrics(
    payload: Dict[str, Any],
) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    branch_val = payload.get("true_branch_coverage_pct", payload.get("branch_coverage_pct"))
    stmt_val, comb_val = payload.get("statement_coverage_pct"), payload.get("combined_coverage_pct")
    if not _pct_in_range(branch_val) or (stmt_val is None and comb_val is None):
        return None, None, "Coverage report incompleto, NaN o fuori scala 0..100."
    if ("statement_coverage_pct" in payload and not _pct_in_range(stmt_val)) or (
        "combined_coverage_pct" in payload and not _pct_in_range(comb_val)
    ):
        return None, None, "Coverage report contiene metriche None, NaN o fuori scala."
    diff_val = payload.get("diff_branch_coverage_pct")
    if diff_val is not None and not _pct_in_range(diff_val):
        return None, None, "Coverage report contiene diff_branch_coverage_pct NaN o fuori scala."
    return float(branch_val), (float(diff_val) if diff_val is not None else None), None


def audit_coverage_report_payload(
    coverage_report: Optional[Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
) -> Dict[str, Any]:
    """Valuta fail-closed un report copertura rifiutando NaN/Inf, fuori scala o status=''."""
    payload, early = _load_json_report_dict(
        coverage_report, "Coverage", domain="cov", repo_root=repo_root, require_hmac=require_hmac
    )
    if early is not None or payload is None:
        return early or {
            "passed": False,
            "skipped": False,
            "high_findings": 1,
            "violations": ["Coverage report assente."],
        }
    bad_status, status_val = _has_invalid_status(payload, ("PASS", "OK"))
    if bad_status:
        return {
            "passed": False,
            "skipped": False,
            "high_findings": 1,
            "violations": [f"Coverage report status invalido: {status_val}."],
        }
    branch_f, diff_f, err = _validate_coverage_metrics(payload)
    if err is not None or branch_f is None:
        return {
            "passed": False,
            "skipped": False,
            "high_findings": 1,
            "violations": [err or "Coverage report invalido."],
        }
    ok = payload.get("passed") is not False
    out: Dict[str, Any] = {
        "passed": ok,
        "skipped": False,
        "true_branch_coverage_pct": branch_f,
        "high_findings": 0 if ok else 1,
        "violations": [] if ok else ["Coverage gate fallito."],
    }
    if diff_f is not None:
        out["diff_branch_coverage_pct"] = diff_f
    return out


def audit_dast_report_payload(
    dast_report: Optional[Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
    strict_ci: bool = False,
) -> Dict[str, Any]:
    """Valuta un report JSON o dict prodotto da dast_sandbox_runner."""
    return audit_dast_report_payload_impl(
        dast_report,
        _load_json_report_dict,
        repo_root=repo_root,
        require_hmac=require_hmac,
        strict_ci=strict_ci,
    )


__all__ = [
    "MIN_KILL_RATE_FLOOR",
    "_BENCH_COV_KEYS",
    "_all_cov_metrics_valid",
    "_as_nonneg_int",
    "_as_nonneg_int_dast",
    "_cov_metric_ok",
    "_evaluate_mutation_dict_payload",
    "_evaluate_sast_dict_payload",
    "_exit_code_ok",
    "_exit_code_ok_dast",
    "_extract_sast_count",
    "_extract_sast_taint",
    "_format_sast_result",
    "_has_injected_fail_flags",
    "_has_invalid_status",
    "_is_allowed_sast_status",
    "_is_unsafe_or_missing_report_file",
    "_is_valid_num",
    "_is_valid_num_dast",
    "_killed_counts_valid",
    "_load_json_report_dict",
    "_mutation_metrics_valid",
    "_mutation_precondition_error",
    "_mutation_res",
    "_pct_in_range",
    "_sast_tri_state_outcome",
    "_validate_coverage_metrics",
    "audit_coverage_report_payload",
    "audit_dast_report_payload",
    "audit_dast_report_payload_impl",
    "audit_mutation_report_payload",
    "audit_sast_report_payload",
    "injected_check_passed_ext",
    "parse_injected_counts_ext",
]
