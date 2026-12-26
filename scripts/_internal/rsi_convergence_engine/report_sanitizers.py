# -*- coding: utf-8 -*-
# [ROLE]: Fail-closed report sanitizers (mutation/SAST/coverage/DAST) and GT-14 probe cache.
"""Sanitizzatori fail-closed per report mutation, SAST, coverage, DAST e cache sonde GT-14."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from _internal.nk_common.dast_contract import validate_dast_report_tristate  # noqa: F401
from _internal.nk_common.io import (  # noqa: F401
    compute_staging_manifest_sha256,
    is_reparse_entry,
)
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.tas_ssot_io import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
    read_cached_evidence,
    write_cached_evidence,
)
from _internal.rsi_convergence_engine.profiles import verify_external_report_hmac  # noqa: F401

from _internal.rsi_convergence_engine.report_payload_audits import (  # noqa: F401
    MIN_KILL_RATE_FLOOR,
    _BENCH_COV_KEYS,
    _all_cov_metrics_valid,
    _as_nonneg_int,
    _as_nonneg_int_dast,
    _cov_metric_ok,
    _evaluate_mutation_dict_payload,
    _evaluate_sast_dict_payload,
    _exit_code_ok,
    _exit_code_ok_dast,
    _extract_sast_count,
    _extract_sast_taint,
    _format_sast_result,
    _has_injected_fail_flags,
    _has_invalid_status,
    _is_allowed_sast_status,
    _is_unsafe_or_missing_report_file,
    _is_valid_num,
    _is_valid_num_dast,
    _killed_counts_valid,
    _load_json_report_dict,
    _mutation_metrics_valid,
    _mutation_precondition_error,
    _mutation_res,
    _pct_in_range,
    _sast_tri_state_outcome,
    _validate_coverage_metrics,
    audit_coverage_report_payload,
    audit_dast_report_payload,
    audit_dast_report_payload_impl,
    audit_mutation_report_payload,
    audit_sast_report_payload,
    injected_check_passed_ext,
    parse_injected_counts_ext,
)


def _compute_probe_staging_sha_checked(
    stg_dir: Path, excl_lanes: Optional[bool]
) -> Tuple[str, bool]:
    excl = (stg_dir.name == ".staging") if excl_lanes is None else bool(excl_lanes)
    try:
        return compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl), True
    except (OSError, ValueError):
        return "", False


def _build_probe_cache_key_checked(
    root: Path,
    stg_dir: Path,
    excl_lanes: Optional[bool],
    command_kind: str,
    targets: Sequence[str],
    args: Sequence[str],
    *,
    lane_id: Optional[str] = None,
    profile: str = "gt14",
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
        repo_hash12=repo_path_hash12(root),
        lane_id=lane_id,
        staging_manifest_sha256=stg_sha,
        command_kind=command_kind,
        targets_hash=hash_sequence(targets),
        args_hash=hash_sequence(eff_args),
        profile=profile,
        prod_tree_fingerprint=compute_prod_tree_fingerprint(root),
    )
    return key, stg_sha, True


def build_probe_cache_key(
    root: Path,
    stg_dir: Path,
    excl_lanes: Optional[bool],
    command_kind: str,
    targets: Sequence[str],
    args: Sequence[str],
    *,
    lane_id: Optional[str] = None,
    profile: str = "gt14",
) -> Tuple[str, str]:
    """Costruisce (cache_key, staging_manifest_sha256) deterministico per le sonde GT-14."""
    key, stg_sha, _ok = _build_probe_cache_key_checked(
        root,
        stg_dir,
        excl_lanes,
        command_kind,
        targets,
        args,
        lane_id=lane_id,
        profile=profile,
    )
    return key, stg_sha


def read_cached_probe_result(
    root: Path,
    stg_dir: Path,
    excl_lanes: Optional[bool],
    command_kind: str,
    targets: Sequence[str],
    args: Sequence[str],
    *,
    lane_id: Optional[str] = None,
    profile: str = "gt14",
    strict_holdout: bool = False,
    verify_holdout: bool = False,
    no_cache: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Legge un risultato sonda firmato 'cache'; ritorna None su holdout/no_cache/miss/errore manifest.
    """
    eff_holdout = bool(strict_holdout or verify_holdout)
    if eff_holdout or no_cache:
        return None
    cache_key, stg_sha, hash_ok = _build_probe_cache_key_checked(
        root,
        stg_dir,
        excl_lanes,
        command_kind,
        targets,
        args,
        lane_id=lane_id,
        profile=profile,
    )
    if not hash_ok or not cache_key:
        return None
    cached = read_cached_evidence(
        root,
        cache_key,
        command_kind=command_kind,
        staging_manifest_sha256=stg_sha,
        lane_id=lane_id,
        verify_holdout=eff_holdout,
        no_cache=no_cache,
    )
    if isinstance(cached, dict) and (
        cached.get("passed") is True or cached.get("status") == "PASS"
    ):
        return dict(cached)
    return None


def write_cached_probe_result(
    root: Path,
    stg_dir: Path,
    excl_lanes: Optional[bool],
    command_kind: str,
    targets: Sequence[str],
    args: Sequence[str],
    payload: Dict[str, Any],
    *,
    lane_id: Optional[str] = None,
    profile: str = "gt14",
    strict_holdout: bool = False,
    verify_holdout: bool = False,
    no_cache: bool = False,
) -> bool:
    """Scrive un risultato sonda PASS firmato 'cache'; rifiuta sempre holdout, no_cache o errori
    manifest.
    """
    eff_holdout = bool(strict_holdout or verify_holdout)
    if eff_holdout or no_cache or not isinstance(payload, dict):
        return False
    if not (payload.get("passed") is True or payload.get("status") == "PASS"):
        return False
    cache_key, stg_sha, hash_ok = _build_probe_cache_key_checked(
        root,
        stg_dir,
        excl_lanes,
        command_kind,
        targets,
        args,
        lane_id=lane_id,
        profile=profile,
    )
    if not hash_ok or not cache_key:
        return False
    return write_cached_evidence(
        root,
        cache_key,
        payload,
        command_kind=command_kind,
        staging_manifest_sha256=stg_sha,
        lane_id=lane_id,
        verify_holdout=eff_holdout,
        no_cache=no_cache,
    )


def _call_invoke_qbm_fn(
    invoke_qbm_fn: Callable[..., Any],
    root: Path,
    load_probe_fn: Callable[..., Any],
    lane_id: Optional[str],
    eff_no_cache: bool,
) -> Any:
    try:
        params = inspect.signature(invoke_qbm_fn).parameters
        accepts_nc = "no_cache" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts_nc = False
    if accepts_nc:
        return invoke_qbm_fn(root, load_probe_fn, lane_id, no_cache=eff_no_cache)
    return invoke_qbm_fn(root, load_probe_fn, lane_id)


def cached_bundle_test_measure(
    root: Path,
    stg_dir: Path,
    excl_lanes: Optional[bool],
    strict_verify: bool,
    dast_test_report: Optional[Dict[str, Any]],
    needs_cov_fn: Callable[[bool, Optional[Dict[str, Any]]], bool],
    invoke_qbm_fn: Callable[[Path, Callable[..., Any], Optional[str]], Any],
    format_rep_fn: Callable[[Dict[str, Any]], Dict[str, Any]],
    load_probe_fn: Callable[..., Any],
    *,
    is_temp_ws: bool,
    lane_id: Optional[str] = None,
    strict_holdout: bool = False,
    verify_holdout: bool = False,
    no_cache: bool = False,
) -> Optional[Dict[str, Any]]:
    """Riutilizza test_report/coverage firmato 'cache' se holdout/strict_verify non sono attivi."""
    if is_temp_ws or not needs_cov_fn(strict_verify, dast_test_report):
        return dast_test_report
    eff_no_cache = bool(no_cache) or bool(strict_verify)
    args_toks = (f"lane={lane_id or ''}", "cov=True")
    cached = read_cached_probe_result(
        root,
        stg_dir,
        excl_lanes,
        "gt14_cov_test_report",
        ("tests",),
        args_toks,
        lane_id=lane_id,
        strict_holdout=strict_holdout,
        verify_holdout=verify_holdout,
        no_cache=eff_no_cache,
    )
    if (
        isinstance(cached, dict)
        and int(cached.get("tests_total", 0)) > 0
        and cached.get("status") == "PASS"
    ):
        return cached
    live = _call_invoke_qbm_fn(invoke_qbm_fn, root, load_probe_fn, lane_id, eff_no_cache)
    if not (isinstance(live, dict) and int(live.get("unit_tests_total", 0)) > 0):
        return dast_test_report
    formatted = format_rep_fn(live)
    write_cached_probe_result(
        root,
        stg_dir,
        excl_lanes,
        "gt14_cov_test_report",
        ("tests",),
        args_toks,
        formatted,
        lane_id=lane_id,
        strict_holdout=strict_holdout,
        verify_holdout=verify_holdout,
        no_cache=eff_no_cache,
    )
    return formatted


def cached_dast_overlay_probe(
    root: Path,
    stg_dir: Path,
    excl_lanes: Optional[bool],
    verify_holdout: bool,
    strict_holdout: bool,
    no_cache: bool,
    run_fn: Callable[[], Tuple[Dict[str, Any], Optional[Dict[str, Any]]]],
    *,
    lane_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Esegue DAST overlay con bypass cache obbligatorio su verify_holdout/strict_holdout."""
    args_toks = (f"lane={lane_id or ''}", "dast_overlay")
    cached = read_cached_probe_result(
        root,
        stg_dir,
        excl_lanes,
        "gt14_dast_overlay",
        ("tests",),
        args_toks,
        lane_id=lane_id,
        strict_holdout=strict_holdout,
        verify_holdout=verify_holdout,
        no_cache=no_cache,
    )
    if isinstance(cached, dict) and isinstance(cached.get("dast_res"), dict):
        return dict(cached["dast_res"]), cached.get("test_report")
    dast_res, test_rep = run_fn()
    if isinstance(dast_res, dict) and dast_res.get("passed") is True:
        write_cached_probe_result(
            root,
            stg_dir,
            excl_lanes,
            "gt14_dast_overlay",
            ("tests",),
            args_toks,
            {"passed": True, "status": "PASS", "dast_res": dast_res, "test_report": test_rep},
            lane_id=lane_id,
            strict_holdout=strict_holdout,
            verify_holdout=verify_holdout,
            no_cache=no_cache,
        )
    return dast_res, test_rep


__all__ = [
    "MIN_KILL_RATE_FLOOR",
    "audit_coverage_report_payload",
    "audit_dast_report_payload",
    "audit_dast_report_payload_impl",
    "audit_mutation_report_payload",
    "audit_sast_report_payload",
    "build_probe_cache_key",
    "cached_bundle_test_measure",
    "cached_dast_overlay_probe",
    "injected_check_passed_ext",
    "is_reparse_entry",
    "parse_injected_counts_ext",
    "read_cached_probe_result",
    "validate_dast_report_tristate",
    "verify_external_report_hmac",
    "write_cached_probe_result",
]
