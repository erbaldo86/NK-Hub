# [ROLE]: DAST diagnostic report persistence, HMAC signing, evidence cache, and tri-state verdict.
"""Persistenza report diagnostici DAST, firma HMAC, evidence cache e verdetto tri-stato."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.command_ledger import sign_report_payload
from _internal.nk_common.io import compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_common.tas_ssot_io import read_cached_evidence, write_cached_evidence

from _internal.dast_sandbox_runner import resolve_dast_report_path

from .holdout_verify import verify_sandbox_holdouts
from .sandbox_fs import _truncate_utf8_bytes
from .staging_snapshot import resolve_dast_lane_report_path
from .win32_types import DAST_MAX_OUTPUT_BYTES


def _reject_invalid_holdout_profile(
    root: Path,
    norm_prof: str,
    t0: float,
    time_mod: Any,
    *,
    verify_holdouts_fn: Any = None,
) -> Dict[str, Any]:
    """Costruisce il payload fail-closed quando --verify-holdout non usa profilo evaluator."""
    holdout_fn = verify_holdouts_fn or verify_sandbox_holdouts
    holdout_fail = holdout_fn(root, root, norm_prof, [], [])
    return {
        "status": "FAIL",
        "passed": False,
        "is_dry_run": False,
        "profile": norm_prof,
        "repo_root": str(root),
        "error": holdout_fail.get("error", "--verify-holdout richiede profilo evaluator"),
        "holdout_verification": holdout_fail,
        "duration_sec": round(time_mod.perf_counter() - t0, 4),
    }


def _prepare_diagnostic_report_paths(
    report_payload: Dict[str, Any], lane_id: Optional[str] = None, repo_root: Optional[Path] = None
) -> Tuple[Path, Path, Path]:
    """Pre-assegna report_file prima della firma HMAC evitando mutazioni post-firma."""
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    primary_out, lane_out = (
        resolve_dast_report_path(diag_dir),
        resolve_dast_lane_report_path(diag_dir, lane_id, repo_root=repo_root),
    )
    report_payload["report_file"] = str(primary_out)
    return diag_dir, primary_out, lane_out


def _sync_report_file_and_resign(
    report_payload: Dict[str, Any], target_p: Path, resign_fn: Any
) -> bool:
    if str(target_p) == str(report_payload.get("report_file", "")):
        return False
    report_payload["report_file"] = str(target_p)
    if callable(resign_fn):
        resign_fn()
    return True


def _write_primary_with_resync(
    report_payload: Dict[str, Any],
    write_rep_fn: Any,
    eff_dir: Path,
    out_p: Path,
    resign_fn: Any,
) -> None:
    if not str(report_payload.get("report_file") or "").strip():
        _sync_report_file_and_resign(report_payload, out_p, resign_fn)
    saved_p = Path(write_rep_fn(report_payload, eff_dir, explicit_output=out_p))
    if _sync_report_file_and_resign(report_payload, saved_p, resign_fn) and callable(resign_fn):
        write_rep_fn(report_payload, eff_dir, explicit_output=saved_p)


def _write_primary_and_lane_reports(
    report_payload: Dict[str, Any],
    write_rep_fn: Any,
    lane_id: Optional[str],
    repo_root: Optional[Path],
    diag_dir: Optional[Path],
    primary_out: Optional[Path],
    lane_out: Optional[Path],
    resign_fn: Any = None,
) -> None:
    eff_dir = diag_dir or (Path(tempfile.gettempdir()) / "nk_diagnostics")
    out_p, lane_p = (
        primary_out or resolve_dast_report_path(eff_dir),
        lane_out or resolve_dast_lane_report_path(eff_dir, lane_id, repo_root=repo_root),
    )
    _write_primary_with_resync(report_payload, write_rep_fn, eff_dir, out_p, resign_fn)
    write_rep_fn(report_payload, eff_dir, explicit_output=lane_p)


def _persist_diagnostic_report(
    report_payload: Dict[str, Any],
    write_rep_fn: Any,
    lane_id: Optional[str] = None,
    repo_root: Optional[Path] = None,
    *,
    diag_dir: Optional[Path] = None,
    primary_out: Optional[Path] = None,
    lane_out: Optional[Path] = None,
    resign_fn: Any = None,
) -> bool:
    """Salva il report diagnostico DAST in tempdir isolata; True se aggiunge diagnostic_warning."""
    try:
        _write_primary_and_lane_reports(
            report_payload,
            write_rep_fn,
            lane_id,
            repo_root,
            diag_dir,
            primary_out,
            lane_out,
            resign_fn=resign_fn,
        )
        return False
    except OSError as exc:
        report_payload["diagnostic_warning"] = str(exc)
        return True


def _compute_dast_staging_sha_checked(stg: Path, norm_lane: Optional[str]) -> Tuple[str, bool]:
    excl = norm_lane is None and stg.name == ".staging"
    try:
        return compute_staging_manifest_sha256(stg, exclude_lanes=excl), True
    except (OSError, ValueError):
        return "", False


def _compute_dast_staging_sha(stg: Path, norm_lane: Optional[str]) -> str:
    stg_sha, _ok = _compute_dast_staging_sha_checked(stg, norm_lane)
    return stg_sha


def _sign_dast_report(
    report_payload: Dict[str, Any], root: Path, stg: Path, norm_lane: Optional[str]
) -> None:
    """Calcola la firma HMAC domain='dast' associata a root e staging_manifest_sha256."""
    report_payload["report_signature"] = sign_report_payload(
        "dast", report_payload, root, _compute_dast_staging_sha(stg, norm_lane)
    )["report_signature"]


def _persist_and_resign_report(
    report_payload: Dict[str, Any],
    write_rep_fn: Any,
    root: Path,
    stg: Path,
    norm_lane: Optional[str],
    diag_dir: Path,
    primary_out: Path,
    lane_out: Path,
) -> None:
    def _resign() -> None:
        _sign_dast_report(report_payload, root, stg, norm_lane)

    if _persist_diagnostic_report(
        report_payload,
        write_rep_fn,
        lane_id=norm_lane,
        repo_root=root,
        diag_dir=diag_dir,
        primary_out=primary_out,
        lane_out=lane_out,
        resign_fn=_resign,
    ):
        _resign()


def _format_holdout_error_summary(holdout_res: Dict[str, Any]) -> str:
    holdout_errs = holdout_res.get("errors")
    return (
        "; ".join(str(e) for e in holdout_errs[:5])
        if isinstance(holdout_errs, list) and holdout_errs
        else ""
    )


def _extra_failure_tail_parts(extra_results: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(extra_results, dict):
        return []
    fe, ap, be = (
        extra_results.get("frontend") or {},
        extra_results.get("appsec") or {},
        extra_results.get("browser_e2e") or {},
    )
    return [
        str(fe.get("stderr", "")),
        str(fe.get("error", "")),
        str(ap.get("status", "")) if ap.get("passed") is False else "",
        str(be.get("error") or be.get("status") or "") if be.get("passed") is False else "",
    ]


def _attach_failure_tails(
    report_payload: Dict[str, Any],
    ast_guard_res: Dict[str, Any],
    pytest_res: Dict[str, Any],
    holdout_res: Dict[str, Any],
    *,
    extra_results: Optional[Dict[str, Any]] = None,
) -> None:
    """Allega la coda stderr (<= 2048 byte) senza duplicare stdout nei report di fallimento."""
    parts = (
        str(ast_guard_res.get("stderr", "")),
        str(ast_guard_res.get("error", "")),
        str(pytest_res.get("stderr", "")),
        str(pytest_res.get("error", "")),
        str(holdout_res.get("error", "")),
        _format_holdout_error_summary(holdout_res),
        *_extra_failure_tail_parts(extra_results),
    )
    report_payload["stderr_tail"] = _truncate_utf8_bytes(
        "\n".join(p for p in parts if p), DAST_MAX_OUTPUT_BYTES
    )


def _attach_holdout_verdict(
    report_payload: Dict[str, Any], holdout_res: Dict[str, Any], verify_holdout: bool
) -> None:
    """Allega esito nested e top-level holdout_passed/f_holdout quando verify_holdout e attivo."""
    if not verify_holdout:
        return
    ho_ok = bool(holdout_res.get("passed", False))
    report_payload["holdout_verification"] = holdout_res
    report_payload["holdout_passed"] = ho_ok
    report_payload["f_holdout"] = 0 if ho_ok else 1


def _read_dast_cache(
    root: Path,
    cache_key: str,
    stg_sha: str,
    verify_holdout: bool,
    eff_no_cache: bool,
    *,
    lane_id: Optional[str] = None,
    strict_ci: bool = False,
) -> Optional[Dict[str, Any]]:
    if eff_no_cache or verify_holdout or not cache_key:
        return None
    cached = read_cached_evidence(
        root,
        cache_key,
        command_kind="dast_shadow_verify",
        staging_manifest_sha256=stg_sha,
        lane_id=lane_id,
        verify_holdout=verify_holdout,
        no_cache=eff_no_cache,
    )
    return (
        dict(cached)
        if (
            isinstance(cached, dict)
            and cached.get("passed") is True
            and cached.get("status")
            in (("PASS",) if strict_ci else ("PASS", "PASS_WITH_UNVERIFIED"))
        )
        else None
    )


def _write_dast_cache(
    root: Path,
    cache_key: str,
    stg_sha: str,
    norm_lane: Optional[str],
    verify_holdout: bool,
    eff_no_cache: bool,
    overall_passed: bool,
    report_payload: Dict[str, Any],
) -> None:
    if eff_no_cache or verify_holdout or not overall_passed or not cache_key:
        return
    write_cached_evidence(
        root,
        cache_key,
        report_payload,
        command_kind="dast_shadow_verify",
        staging_manifest_sha256=stg_sha,
        lane_id=norm_lane,
        verify_holdout=verify_holdout,
        no_cache=eff_no_cache,
    )


def _persist_cached_dast_report(
    cached_rep: Dict[str, Any], write_rep_fn: Any, root: Path, stg: Path, norm_lane: Optional[str]
) -> Dict[str, Any]:
    """Persiste il file diagnostico DAST su cache hit preservando la firma HMAC valida."""
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    lane_out = resolve_dast_lane_report_path(diag_dir, norm_lane, repo_root=root)
    raw_rf = str(cached_rep.get("report_file") or "").strip()
    rf_path = Path(raw_rf) if raw_rf else None
    if (
        rf_path is not None
        and rf_path.parent.resolve() == diag_dir.resolve()
        and not is_reparse_entry(rf_path)
        and isinstance(cached_rep.get("report_signature"), dict)
    ):
        primary_out = rf_path
    else:
        diag_dir, primary_out, lane_out = _prepare_diagnostic_report_paths(
            cached_rep, lane_id=norm_lane, repo_root=root
        )
        _sign_dast_report(cached_rep, root, stg, norm_lane)
    _persist_and_resign_report(
        cached_rep, write_rep_fn, root, stg, norm_lane, diag_dir, primary_out, lane_out
    )
    return cached_rep


def _resolve_cov_run_flags(
    with_coverage: bool, cov_json_out: Optional[Path | str]
) -> Tuple[Optional[Path], bool]:
    eff_cov_out = Path(cov_json_out) if cov_json_out is not None else None
    return eff_cov_out, bool(with_coverage or eff_cov_out)


def _is_unverified_sub(sub: Dict[str, Any], *, required: bool = False) -> bool:
    if sub.get("status") in ("UNVERIFIED", "TOOL_MISSING") or sub.get("reason") in (
        "TOOL_MISSING",
        "OFFLINE",
        "0_TARGETS",
    ):
        return True
    return (sub.get("executed") is False and sub.get("passed") is None) or (
        required and sub.get("executed") is False
    )


def _merge_probe_unverified(key: str, sub: Any, req: bool, unverified: List[str]) -> bool:
    if not isinstance(sub, dict):
        return True
    if _is_unverified_sub(sub, required=req):
        if key not in unverified:
            unverified.append(key)
        return True
    return bool(sub.get("passed", True))


def _attach_extra_and_compute_overall(
    report_payload: Dict[str, Any],
    extra_results: Dict[str, Any],
    ast_guard_res: Dict[str, Any],
    pytest_res: Dict[str, Any],
    holdout_res: Dict[str, Any],
    sandbox_cleaned: bool,
    *,
    run_ast_guard: bool = False,
    run_pytest: bool = False,
) -> bool:
    extra_ok, unverified = True, list(report_payload.get("unverified_probes") or [])
    _merge_probe_unverified("ast_guard", ast_guard_res, run_ast_guard, unverified)
    _merge_probe_unverified("pytest", pytest_res, run_pytest, unverified)
    for key in ("frontend", "appsec", "browser_e2e"):
        if isinstance(sub := extra_results.get(key), dict):
            report_payload[key] = sub
            extra_ok = _merge_probe_unverified(key, sub, False, unverified) and extra_ok
    if unverified:
        report_payload["unverified_probes"] = unverified
    return (
        (ast_guard_res.get("passed") is not False)
        and (pytest_res.get("passed") is not False)
        and bool(holdout_res.get("passed", True))
        and extra_ok
        and sandbox_cleaned
    )


def _apply_tri_state_verdict(
    report_payload: Dict[str, Any], overall_passed: bool, strict_ci: bool
) -> None:
    unverified_list = report_payload.get("unverified_probes") or []
    failed = (not overall_passed) or bool(unverified_list and strict_ci)
    report_payload["status"] = (
        "FAIL" if failed else ("PASS_WITH_UNVERIFIED" if unverified_list else "PASS")
    )
    report_payload["passed"] = not failed
    if strict_ci:
        report_payload["strict_ci"] = True


__all__ = [
    "_apply_tri_state_verdict",
    "_attach_extra_and_compute_overall",
    "_attach_failure_tails",
    "_attach_holdout_verdict",
    "_compute_dast_staging_sha",
    "_compute_dast_staging_sha_checked",
    "_extra_failure_tail_parts",
    "_format_holdout_error_summary",
    "_is_unverified_sub",
    "_merge_probe_unverified",
    "_persist_and_resign_report",
    "_persist_cached_dast_report",
    "_persist_diagnostic_report",
    "_prepare_diagnostic_report_paths",
    "_read_dast_cache",
    "_reject_invalid_holdout_profile",
    "_resolve_cov_run_flags",
    "_sign_dast_report",
    "_sync_report_file_and_resign",
    "_write_dast_cache",
    "_write_primary_and_lane_reports",
    "_write_primary_with_resync",
]
