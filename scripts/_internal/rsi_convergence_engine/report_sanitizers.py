# -*- coding: utf-8 -*-
"""Sanitizzatori fail-closed per report mutation, SAST, coverage, DAST e cache sonde GT-14."""

from __future__ import annotations

import inspect
import json
import math
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import compute_staging_manifest_sha256
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.tas_ssot_io import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
    read_cached_evidence,
    write_cached_evidence,
)
from _internal.rsi_convergence_engine.profiles import verify_external_report_hmac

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

_DAST_FAIL_FLAG_REASONS: Tuple[Tuple[str, str], ...] = (
    ("timed_out", "TIMEOUT"),
    ("memory_exceeded", "MEMORY_EXCEEDED"),
    ("is_dry_run", "DRY_RUN"),
    ("dry_run", "DRY_RUN"),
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


def _inspect_nested_holdout(hv: Any) -> Tuple[int, bool]:
    if not isinstance(hv, dict):
        return 1, True
    for key in ("f_holdout", "holdout_failed", "holdout_failures", "deception_gaming_count", "unresolved_count"):
        if hv.get(key) is None:
            continue
        parsed = _as_nonneg_int_dast(hv[key])
        if parsed is None or parsed > 0:
            return (1 if parsed is None else parsed), True
    hv_status = str(hv.get("status", "")).strip().upper()
    if hv.get("passed") is False or hv_status in ("FAIL", "ERROR", "HALT", "TAMPERED"):
        return 1, True
    return 0, False


def _extract_dast_holdout(payload: Dict[str, Any]) -> Tuple[int, bool]:
    if payload.get("holdout_passed") is False:
        return 1, True
    for key in ("f_holdout", "holdout_failed", "holdout_failures"):
        if payload.get(key) is not None:
            parsed = _as_nonneg_int_dast(payload[key])
            return (1, True) if parsed is None else (parsed, parsed > 0)
    if payload.get("holdout_verification") is not None:
        return _inspect_nested_holdout(payload["holdout_verification"])
    return 0, False


def _has_dast_blockers(payload: Dict[str, Any], status_up: str) -> bool:
    for k in ("timed_out", "memory_exceeded"):
        if k in payload and payload.get(k) in (True, None):
            return True
    if payload.get("is_dry_run") is True or payload.get("dry_run") is True or status_up == "DRY_RUN":
        return True
    if "status" in payload and (payload.get("status") is None or status_up != "PASS"):
        return True
    return payload.get("passed") is False


def _dast_report_passed(payload: Dict[str, Any], status_up: str) -> bool:
    if _has_dast_blockers(payload, status_up):
        return False
    _, holdout_failed = _extract_dast_holdout(payload)
    if holdout_failed:
        return False
    if payload.get("passed") is True and payload.get("success") is not False:
        return "status" in payload and status_up == "PASS" and _exit_code_ok_dast(payload, allow_none=True)
    return (
        payload.get("success") is True
        and _exit_code_ok_dast(payload, allow_none=False)
        and payload.get("timed_out") is False
        and payload.get("memory_exceeded") is False
    )


def _dast_fail_detail(payload: Dict[str, Any], status_up: str) -> str:
    if "status" in payload and (payload.get("status") is None or not str(payload.get("status", "")).strip()):
        return "EMPTY_OR_NONE_STATUS"
    for flag_key, reason in _DAST_FAIL_FLAG_REASONS:
        if payload.get(flag_key) is True:
            return reason
    _, holdout_failed = _extract_dast_holdout(payload)
    if holdout_failed:
        return "HOLDOUT_FAILED"
    if status_up and status_up != "PASS":
        return status_up
    return f"exit_code={payload.get('exit_code')}" if "exit_code" in payload else "MISSING_PASS_EVIDENCE"


def audit_dast_report_payload_impl(
    dast_report: Optional[Any],
    load_fn: Callable[..., Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
) -> Dict[str, Any]:
    """Valuta un report JSON o dict prodotto da dast_sandbox_runner (zero falso green)."""
    payload, early = load_fn(dast_report, "DAST", domain="dast", repo_root=repo_root, require_hmac=require_hmac)
    if early is not None or payload is None:
        return {**early, "f_holdout": 0} if early is not None else {"passed": False, "skipped": False, "f_holdout": 0, "high_findings": 1, "violations": ["DAST report assente."]}
    raw_status = payload.get("status", "")
    status_up = "" if raw_status is None else str(raw_status).strip().upper()
    f_holdout, _ = _extract_dast_holdout(payload)
    if _dast_report_passed(payload, status_up):
        return {"passed": True, "skipped": False, "f_holdout": f_holdout, "high_findings": 0, "violations": []}
    return {"passed": False, "skipped": False, "f_holdout": f_holdout, "high_findings": 1, "violations": [f"DAST report fallito o incompleto: status={_dast_fail_detail(payload, status_up)}."]}


def _has_invalid_status(payload: Dict[str, Any], allowed: Tuple[str, ...] = ("PASS",)) -> Tuple[bool, str]:
    if "status" not in payload:
        return False, ""
    raw = payload.get("status")
    if raw is None or not str(raw).strip():
        return True, "EMPTY_OR_NONE_STATUS"
    up = str(raw).strip().upper()
    return (up not in allowed), up


def _load_json_report_dict(
    report: Optional[Any], label: str, *, domain: str = "", repo_root: Optional[Union[str, Path]] = None, require_hmac: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    if report is None:
        return None, {"passed": True, "skipped": True, "high_findings": 0, "violations": []}
    payload, from_file = report, isinstance(report, (str, Path))
    if from_file:
        rep_path = Path(report)
        if not rep_path.is_file():
            return None, {"passed": False, "skipped": False, "high_findings": 1, "violations": [f"{label} report non trovato: {rep_path}"]}
        try:
            payload = json.loads(rep_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, {"passed": False, "skipped": False, "high_findings": 1, "violations": [f"{label} report JSON invalido: {exc}"]}
    if not isinstance(payload, dict):
        return None, {"passed": False, "skipped": False, "high_findings": 1, "violations": [f"{label} report non valido: atteso dizionario JSON."]}
    if domain and (hmac_err := verify_external_report_hmac(domain, payload, repo_root, from_file=from_file, require_hmac=require_hmac)):
        return None, {"passed": False, "skipped": False, "high_findings": 1, "violations": [hmac_err]}
    return payload, None


def _mutation_res(passed: bool, payload: Dict[str, Any], msg: Optional[str] = None) -> Dict[str, Any]:
    return {
        "passed": passed, "skipped": False, "kill_rate": payload.get("kill_rate"),
        "mutants_killed": payload.get("mutants_killed", 0), "mutants_total": payload.get("mutants_total", 0),
        "high_findings": 0 if passed else 1, "violations": [] if msg is None else [msg],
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
    kill_rate, mutants_total, mutants_killed = payload.get("kill_rate"), payload.get("mutants_total"), payload.get("mutants_killed")
    raw_min_rate = payload.get("min_kill_rate", MIN_KILL_RATE_FLOOR)
    if not _is_valid_num(raw_min_rate):
        return _mutation_res(False, payload, "Mutation gate fallito: min_kill_rate non valido o non finito.")
    min_rate = max(MIN_KILL_RATE_FLOOR, float(raw_min_rate))
    if not _mutation_metrics_valid(kill_rate, mutants_total, mutants_killed):
        return _mutation_res(False, payload, "Mutation gate fallito: campi kill_rate/mutants_total mancanti, None, NaN o zero.")
    if payload.get("passed") is True and float(kill_rate) >= min_rate:
        return _mutation_res(True, payload)
    return _mutation_res(False, payload, f"Mutation gate fallito: kill_rate={kill_rate} (killed={mutants_killed}/{mutants_total}, soglia={min_rate}).")


def audit_mutation_report_payload(mutation_report: Optional[Any], *, repo_root: Optional[Union[str, Path]] = None, require_hmac: bool = False) -> Dict[str, Any]:
    """Valuta in modo fail-closed un report mutation (zero falso green)."""
    payload, early = _load_json_report_dict(mutation_report, "Mutation", domain="mut", repo_root=repo_root, require_hmac=require_hmac)
    if early is not None or payload is None:
        return early or {"passed": False, "skipped": False, "high_findings": 1, "violations": ["Mutation report assente."]}
    return _evaluate_mutation_dict_payload(payload)


def _extract_sast_count(payload: Dict[str, Any]) -> Tuple[Optional[int], Optional[str]]:
    for key in ("sast_critical", "sast_violations_count", "critical_count", "total_sast_violations"):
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


def _format_sast_result(count_val: int, taint_val: int) -> Dict[str, Any]:
    ok = count_val == 0 and taint_val == 0
    viols = ([f"SAST critici rilevati: {count_val}"] if count_val > 0 else []) + ([f"SAST taint rilevati: {taint_val}"] if taint_val > 0 else [])
    return {"passed": ok, "skipped": False, "sast_critical": count_val, "sast_taint": taint_val, "high_findings": 0 if ok else 1, "violations": viols}


def _evaluate_sast_dict_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    bad_status, status_val = _has_invalid_status(payload, ("PASS", "OK", "CLEAN"))
    if bad_status or payload.get("dry_run") is True or payload.get("is_dry_run") is True:
        return {"passed": False, "skipped": False, "sast_critical": 1, "sast_taint": 0, "high_findings": 1, "violations": [f"SAST report invalido: status={status_val or 'DRY_RUN'}."]}
    count_val, count_err = _extract_sast_count(payload)
    taint_val, taint_err = _extract_sast_taint(payload)
    err_msg = count_err or taint_err
    if err_msg or count_val is None or taint_val is None or payload.get("passed") is False:
        return {"passed": False, "skipped": False, "sast_critical": 1, "sast_taint": taint_val or 0, "high_findings": 1, "violations": [err_msg or "SAST report incompleto o failed."]}
    return _format_sast_result(count_val, taint_val)


def audit_sast_report_payload(sast_report: Optional[Any], *, repo_root: Optional[Union[str, Path]] = None, require_hmac: bool = False) -> Dict[str, Any]:
    """Valuta fail-closed un report SAST JSON rifiutando None, NaN e campi mancanti."""
    payload, early = _load_json_report_dict(sast_report, "SAST", domain="sast", repo_root=repo_root, require_hmac=require_hmac)
    if early is not None or payload is None:
        return {**early, "sast_critical": 1, "sast_taint": 0} if early is not None else {"passed": False, "skipped": False, "sast_critical": 1, "sast_taint": 0, "high_findings": 1, "violations": ["SAST report assente."]}
    return _evaluate_sast_dict_payload(payload)


def _cov_metric_ok(key: str, val: Any) -> bool:
    if key in ("duration_s", "pytest_coverage_duration_s"):
        return _is_valid_num(val) and float(val) >= 0.0
    return _pct_in_range(val)


def _has_injected_fail_flags(rep: Dict[str, Any]) -> bool:
    bad_flags = (("passed", False), ("success", False), ("timed_out", True), ("memory_exceeded", True), ("dry_run", True), ("is_dry_run", True))
    return any(rep.get(k) is v for k, v in bad_flags) or not _exit_code_ok(rep, allow_none=True)


def _all_cov_metrics_valid(test_report: Dict[str, Any]) -> bool:
    return all(_cov_metric_ok(k, test_report[k]) for k in _BENCH_COV_KEYS if k in test_report and test_report[k] is not None)


def parse_injected_counts_ext(test_report: Dict[str, Any]) -> Tuple[bool, str, Optional[Tuple[int, int, int, int, int]]]:
    """Estrae e valida (passed, failed, skipped, xfailed, deselected) da test_report iniettato."""
    if _has_injected_fail_flags(test_report):
        return False, "FAILED_OR_TIMED_OUT_OR_EXITCODE", None
    bad_status, status_val = _has_invalid_status(test_report, ("PASS", "OK", "CERTIFIED_PASS", "STATIC_PASS"))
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


def injected_check_passed_ext(counts: Tuple[int, int, int, int, int], raw_total: Any) -> Tuple[bool, int]:
    """Calcola b_total sanitizzato e verifica zero fail/skip/xfail/deselected e b_passed == b_total."""
    b_passed, b_failed, b_skipped, b_xfailed, b_desel = counts
    b_total = _as_nonneg_int(raw_total)
    b_total_i = -1 if b_total is None else b_total
    rep_ok = b_failed == 0 and b_skipped == 0 and b_xfailed == 0 and b_desel == 0 and b_passed > 0 and b_total_i > 0 and b_passed == b_total_i
    return rep_ok, max(0, b_total_i)


def _pct_in_range(val: Any) -> bool:
    return _is_valid_num(val) and 0.0 <= float(val) <= 100.0


def _validate_coverage_metrics(payload: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    branch_val = payload.get("true_branch_coverage_pct", payload.get("branch_coverage_pct"))
    stmt_val, comb_val = payload.get("statement_coverage_pct"), payload.get("combined_coverage_pct")
    if not _pct_in_range(branch_val) or (stmt_val is None and comb_val is None):
        return None, None, "Coverage report incompleto, NaN o fuori scala 0..100."
    if ("statement_coverage_pct" in payload and not _pct_in_range(stmt_val)) or ("combined_coverage_pct" in payload and not _pct_in_range(comb_val)):
        return None, None, "Coverage report contiene metriche None, NaN o fuori scala."
    diff_val = payload.get("diff_branch_coverage_pct")
    if diff_val is not None and not _pct_in_range(diff_val):
        return None, None, "Coverage report contiene diff_branch_coverage_pct NaN o fuori scala."
    return float(branch_val), (float(diff_val) if diff_val is not None else None), None


def audit_coverage_report_payload(coverage_report: Optional[Any], *, repo_root: Optional[Union[str, Path]] = None, require_hmac: bool = False) -> Dict[str, Any]:
    """Valuta fail-closed un report copertura rifiutando NaN/Inf, fuori scala o status=''."""
    payload, early = _load_json_report_dict(coverage_report, "Coverage", domain="cov", repo_root=repo_root, require_hmac=require_hmac)
    if early is not None or payload is None:
        return early or {"passed": False, "skipped": False, "high_findings": 1, "violations": ["Coverage report assente."]}
    bad_status, status_val = _has_invalid_status(payload, ("PASS", "OK"))
    if bad_status:
        return {"passed": False, "skipped": False, "high_findings": 1, "violations": [f"Coverage report status invalido: {status_val}."]}
    branch_f, diff_f, err = _validate_coverage_metrics(payload)
    if err is not None or branch_f is None:
        return {"passed": False, "skipped": False, "high_findings": 1, "violations": [err or "Coverage report invalido."]}
    ok = payload.get("passed") is not False
    out: Dict[str, Any] = {"passed": ok, "skipped": False, "true_branch_coverage_pct": branch_f, "high_findings": 0 if ok else 1, "violations": [] if ok else ["Coverage gate fallito."]}
    if diff_f is not None:
        out["diff_branch_coverage_pct"] = diff_f
    return out


def audit_dast_report_payload(dast_report: Optional[Any], *, repo_root: Optional[Union[str, Path]] = None, require_hmac: bool = False) -> Dict[str, Any]:
    """Valuta un report JSON o dict prodotto da dast_sandbox_runner."""
    return audit_dast_report_payload_impl(dast_report, _load_json_report_dict, repo_root=repo_root, require_hmac=require_hmac)


def _compute_probe_staging_sha_checked(stg_dir: Path, excl_lanes: Optional[bool]) -> Tuple[str, bool]:
    excl = (stg_dir.name == ".staging") if excl_lanes is None else bool(excl_lanes)
    try:
        return compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl), True
    except (OSError, ValueError):
        return "", False


def _build_probe_cache_key_checked(
    root: Path, stg_dir: Path, excl_lanes: Optional[bool], command_kind: str,
    targets: Sequence[str], args: Sequence[str], *, lane_id: Optional[str] = None, profile: str = "gt14",
) -> Tuple[str, str, bool]:
    stg_sha, hash_ok = _compute_probe_staging_sha_checked(stg_dir, excl_lanes)
    if not hash_ok:
        return "", "", False
    eff_excl = (stg_dir.name == ".staging") if excl_lanes is None else bool(excl_lanes)
    eff_args = [
        *(str(a) for a in args),
        f"stg_dir={Path(stg_dir).as_posix()}",
        f"excl_lanes={eff_excl}",
        f"profile={profile}",
    ]
    key = build_evidence_cache_key(
        repo_hash12=repo_path_hash12(root), lane_id=lane_id, staging_manifest_sha256=stg_sha,
        command_kind=command_kind, targets_hash=hash_sequence(targets), args_hash=hash_sequence(eff_args),
        profile=profile, prod_tree_fingerprint=compute_prod_tree_fingerprint(root),
    )
    return key, stg_sha, True


def build_probe_cache_key(
    root: Path, stg_dir: Path, excl_lanes: Optional[bool], command_kind: str,
    targets: Sequence[str], args: Sequence[str], *, lane_id: Optional[str] = None, profile: str = "gt14",
) -> Tuple[str, str]:
    """Costruisce (cache_key, staging_manifest_sha256) deterministico per le sonde GT-14."""
    key, stg_sha, _ok = _build_probe_cache_key_checked(
        root, stg_dir, excl_lanes, command_kind, targets, args, lane_id=lane_id, profile=profile,
    )
    return key, stg_sha


def read_cached_probe_result(
    root: Path, stg_dir: Path, excl_lanes: Optional[bool], command_kind: str,
    targets: Sequence[str], args: Sequence[str], *, lane_id: Optional[str] = None,
    profile: str = "gt14", strict_holdout: bool = False, verify_holdout: bool = False, no_cache: bool = False,
) -> Optional[Dict[str, Any]]:
    """Legge un risultato sonda firmato 'cache'; ritorna None su holdout/no_cache/miss/errore manifest."""
    eff_holdout = bool(strict_holdout or verify_holdout)
    if eff_holdout or no_cache:
        return None
    cache_key, stg_sha, hash_ok = _build_probe_cache_key_checked(
        root, stg_dir, excl_lanes, command_kind, targets, args, lane_id=lane_id, profile=profile,
    )
    if not hash_ok or not cache_key:
        return None
    cached = read_cached_evidence(
        root, cache_key, command_kind=command_kind,
        staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=eff_holdout, no_cache=no_cache,
    )
    if isinstance(cached, dict) and (cached.get("passed") is True or cached.get("status") == "PASS"):
        return dict(cached)
    return None


def write_cached_probe_result(
    root: Path, stg_dir: Path, excl_lanes: Optional[bool], command_kind: str,
    targets: Sequence[str], args: Sequence[str], payload: Dict[str, Any], *, lane_id: Optional[str] = None,
    profile: str = "gt14", strict_holdout: bool = False, verify_holdout: bool = False, no_cache: bool = False,
) -> bool:
    """Scrive un risultato sonda PASS firmato 'cache'; rifiuta sempre holdout, no_cache o errori manifest."""
    eff_holdout = bool(strict_holdout or verify_holdout)
    if eff_holdout or no_cache or not isinstance(payload, dict):
        return False
    if not (payload.get("passed") is True or payload.get("status") == "PASS"):
        return False
    cache_key, stg_sha, hash_ok = _build_probe_cache_key_checked(
        root, stg_dir, excl_lanes, command_kind, targets, args, lane_id=lane_id, profile=profile,
    )
    if not hash_ok or not cache_key:
        return False
    return write_cached_evidence(
        root, cache_key, payload, command_kind=command_kind,
        staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=eff_holdout, no_cache=no_cache,
    )


def _call_invoke_qbm_fn(
    invoke_qbm_fn: Callable[..., Any], root: Path, load_probe_fn: Callable[..., Any],
    lane_id: Optional[str], eff_no_cache: bool,
) -> Any:
    try:
        params = inspect.signature(invoke_qbm_fn).parameters
        accepts_nc = "no_cache" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        accepts_nc = False
    if accepts_nc:
        return invoke_qbm_fn(root, load_probe_fn, lane_id, no_cache=eff_no_cache)
    return invoke_qbm_fn(root, load_probe_fn, lane_id)


def cached_bundle_test_measure(
    root: Path, stg_dir: Path, excl_lanes: Optional[bool], strict_verify: bool,
    dast_test_report: Optional[Dict[str, Any]], needs_cov_fn: Callable[[bool, Optional[Dict[str, Any]]], bool],
    invoke_qbm_fn: Callable[[Path, Callable[..., Any], Optional[str]], Any],
    format_rep_fn: Callable[[Dict[str, Any]], Dict[str, Any]], load_probe_fn: Callable[..., Any],
    *, is_temp_ws: bool, lane_id: Optional[str] = None,
    strict_holdout: bool = False, verify_holdout: bool = False, no_cache: bool = False,
) -> Optional[Dict[str, Any]]:
    """Riutilizza test_report/coverage firmato 'cache' se holdout/strict_verify non sono attivi."""
    if is_temp_ws or not needs_cov_fn(strict_verify, dast_test_report):
        return dast_test_report
    eff_no_cache = bool(no_cache) or bool(strict_verify)
    args_toks = (f"lane={lane_id or ''}", "cov=True")
    cached = read_cached_probe_result(
        root, stg_dir, excl_lanes, "gt14_cov_test_report", ("tests",), args_toks,
        lane_id=lane_id, strict_holdout=strict_holdout, verify_holdout=verify_holdout, no_cache=eff_no_cache,
    )
    if isinstance(cached, dict) and int(cached.get("tests_total", 0)) > 0 and cached.get("status") == "PASS":
        return cached
    live = _call_invoke_qbm_fn(invoke_qbm_fn, root, load_probe_fn, lane_id, eff_no_cache)
    if not (isinstance(live, dict) and int(live.get("unit_tests_total", 0)) > 0):
        return dast_test_report
    formatted = format_rep_fn(live)
    write_cached_probe_result(
        root, stg_dir, excl_lanes, "gt14_cov_test_report", ("tests",), args_toks, formatted,
        lane_id=lane_id, strict_holdout=strict_holdout, verify_holdout=verify_holdout, no_cache=eff_no_cache,
    )
    return formatted


def cached_dast_overlay_probe(
    root: Path, stg_dir: Path, excl_lanes: Optional[bool], verify_holdout: bool,
    strict_holdout: bool, no_cache: bool,
    run_fn: Callable[[], Tuple[Dict[str, Any], Optional[Dict[str, Any]]]], *, lane_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Esegue DAST overlay con bypass cache obbligatorio su verify_holdout/strict_holdout."""
    args_toks = (f"lane={lane_id or ''}", "dast_overlay")
    cached = read_cached_probe_result(
        root, stg_dir, excl_lanes, "gt14_dast_overlay", ("tests",), args_toks,
        lane_id=lane_id, strict_holdout=strict_holdout, verify_holdout=verify_holdout, no_cache=no_cache,
    )
    if isinstance(cached, dict) and isinstance(cached.get("dast_res"), dict):
        return dict(cached["dast_res"]), cached.get("test_report")
    dast_res, test_rep = run_fn()
    if isinstance(dast_res, dict) and dast_res.get("passed") is True:
        write_cached_probe_result(
            root, stg_dir, excl_lanes, "gt14_dast_overlay", ("tests",), args_toks,
            {"passed": True, "status": "PASS", "dast_res": dast_res, "test_report": test_rep},
            lane_id=lane_id, strict_holdout=strict_holdout, verify_holdout=verify_holdout, no_cache=no_cache,
        )
    return dast_res, test_rep
