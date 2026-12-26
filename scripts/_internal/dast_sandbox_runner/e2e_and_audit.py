# [ROLE]: End-to-end Shadow Sandbox staging verifier with AST guard, pytest, FE, and AppSec.
"""Verifica end-to-end in Shadow Sandbox con overlay .staging/, AST Guard, pytest, FE dual-runner e
AppSec.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import uuid
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.isolated_test_runner import _kill_detached_tree, win32_detached_flags
from _internal.nk_common.lane_leases import release_runtime_lease
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.pytest_parallel import (
    run_parallel_pytest_shards,
    should_use_parallel_shards,
)
from _internal.nk_common.tas_ssot_io import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
)
from _internal.dast_sandbox_runner import (
    DAST_MAX_OUTPUT_BYTES,
    _facade_attr,
    write_atomic_dast_report,
)
from .e2e_probe_runners import (
    _allocate_tracked_dast_port,  # noqa: F401
    _build_ast_guard_cmd,  # noqa: F401
    _build_pytest_dispatch_kw,
    _build_shadow_probe_env,
    _compute_appsec_probe_if_needed,
    _maybe_run_dual_fe,
    _parse_ast_guard_output,  # noqa: F401
    _resolve_browser_target_url,  # noqa: F401
    _resolve_prod_ast_guard_path,  # noqa: F401
    _run_appsec_probe_if_needed,
    _run_ast_guard_on_sandbox,
    _run_browser_e2e_probe_if_needed,
    _run_fe_suite_recorded,
    _should_run_appsec_probe,  # noqa: F401
    _single_proc_cov_args,
    _try_reuse_signed_sast_report,
)
from .e2e_pytest_helpers import (
    _build_parallel_pytest_metrics,
    _build_pytest_metrics,
    _build_sandbox_pytest_args,
    _run_probes_concurrent_bridge,
)
from .e2e_report_cache import (
    _apply_tri_state_verdict,
    _attach_extra_and_compute_overall,
    _attach_failure_tails,
    _attach_holdout_verdict,
    _compute_dast_staging_sha,  # noqa: F401
    _compute_dast_staging_sha_checked,
    _extra_failure_tail_parts,  # noqa: F401
    _format_holdout_error_summary,  # noqa: F401
    _is_unverified_sub,  # noqa: F401
    _merge_probe_unverified,  # noqa: F401
    _persist_and_resign_report,
    _persist_cached_dast_report,
    _persist_diagnostic_report,  # noqa: F401
    _prepare_diagnostic_report_paths,
    _read_dast_cache,
    _reject_invalid_holdout_profile,
    _resolve_cov_run_flags,
    _sign_dast_report,
    _sync_report_file_and_resign,  # noqa: F401
    _write_dast_cache,
    _write_primary_and_lane_reports,  # noqa: F401
    _write_primary_with_resync,  # noqa: F401
)
from .holdout_verify import verify_sandbox_holdouts
from .project_profile import detect_project_profile
from .sandbox_fs import ShadowSandbox, _build_sanitized_sandbox_env, _truncate_utf8_bytes
from .staging_overlay import (
    cleanup_nvme_staging_snapshot,
    nvme_staging_snapshot_ctx,
    prepare_staging_overlay,
)
from .win32_job import _run_job_isolated_subprocess


def _exec_sandbox_pytest_inner(
    sb_dir: Path,
    basetemp: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_sub_fn: Any,
    sys_mod: Any,
    time_mod: Any,
    repo_name: Optional[str],
    norm_prof: str = "builder",
    stripped_holdouts: Optional[Sequence[str]] = None,
    *,
    with_coverage: bool = False,
    cov_json_out: Optional[Path] = None,
    tests_rel: str = "tests",
) -> Dict[str, Any]:
    """Esegue pytest parallelo (se eleggibile) o single-process dentro basetemp isolato."""
    extra_args = _build_sandbox_pytest_args(
        norm_prof=norm_prof, stripped_holdouts=stripped_holdouts
    )
    max_desel = (
        1
        if (norm_prof == "builder" and stripped_holdouts and "tests/evals" in stripped_holdouts)
        else 0
    )
    eff_cov_out = (
        cov_json_out
        if cov_json_out is not None
        else ((basetemp / "cov_raw.json") if with_coverage else None)
    )
    if (
        run_sub_fn is _run_job_isolated_subprocess
        and os.environ.get("NK_DAST_PARALLEL_PYTEST", "1").strip() != "0"
        and (par_files := should_use_parallel_shards([tests_rel], extra_args, sb_dir, env))
    ):
        junit_p = basetemp / "junit.xml"
        par = run_parallel_pytest_shards(
            mirror_dir=sb_dir,
            mirror_root=basetemp,
            test_files=par_files,
            base_env=env,
            extra_args=extra_args,
            timeout_sec=timeout_sec,
            coverage=bool(with_coverage),
            cov_json=eff_cov_out,
            junit_xml_path=junit_p,
            log_file=basetemp / "dast_pytest.log",
            kill_tree_fn=_kill_detached_tree,
            detached_flags=win32_detached_flags(),
            repo_key=repo_name,
        )
        return _build_parallel_pytest_metrics(
            par, junit_p, max_allowed_deselected=max_desel, cov_json_path=eff_cov_out
        )
    pt_t0 = time_mod.perf_counter()
    cov_args, run_env = _single_proc_cov_args(sb_dir, basetemp, env, with_coverage, eff_cov_out)
    pt_cmd = [
        sys_mod.executable,
        "-B",
        "-m",
        "pytest",
        tests_rel,
        "-p",
        "no:cacheprovider",
        *cov_args,
        f"--basetemp={basetemp.as_posix()}",
        *extra_args,
    ]
    proc_pt = run_sub_fn(pt_cmd, cwd=sb_dir, env=run_env, timeout_sec=timeout_sec)
    return _build_pytest_metrics(
        proc_pt.returncode,
        proc_pt.stdout or "",
        proc_pt.stderr or "",
        time_mod.perf_counter() - pt_t0,
        max_allowed_deselected=max_desel,
        cov_json_path=eff_cov_out,
    )


def _run_pytest_on_sandbox(
    sb_dir: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_sub_fn: Any,
    sys_mod: Any,
    time_mod: Any,
    repo_name: Optional[str] = None,
    norm_prof: str = "builder",
    stripped_holdouts: Optional[Sequence[str]] = None,
    *,
    with_coverage: bool = False,
    cov_json_out: Optional[Path] = None,
    tests_rel: str = "tests",
) -> Dict[str, Any]:
    """Esegue pytest isolato nella sandbox con basetemp dedicato e gate fail-closed."""
    if not (sb_dir / tests_rel).is_dir():
        return {
            "executed": True,
            "passed": False,
            "exit_code": 5,
            "no_tests_collected": True,
            "error": f"Cartella {tests_rel} mancante o rimossa (exit code 5)",
            "stdout": "",
            "stderr": "",
        }
    basetemp = Path(tempfile.mkdtemp(prefix="nk_dast_pt_")).resolve()
    try:
        return _exec_sandbox_pytest_inner(
            sb_dir,
            basetemp,
            env,
            timeout_sec,
            run_sub_fn,
            sys_mod,
            time_mod,
            repo_name,
            norm_prof=norm_prof,
            stripped_holdouts=stripped_holdouts,
            with_coverage=with_coverage,
            cov_json_out=cov_json_out,
            tests_rel=tests_rel,
        )
    except Exception as exc:
        err_str = str(exc)
        return {
            "executed": True,
            "passed": False,
            "exit_code": -1,
            "error": err_str,
            "stdout": "",
            "stderr": _truncate_utf8_bytes(err_str, DAST_MAX_OUTPUT_BYTES),
        }
    finally:
        cleanup_nvme_staging_snapshot(basetemp)


def _run_sandbox_suite_dispatch(
    sb_dir: Path,
    root: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_sub_fn: Any,
    sys_mod: Any,
    time_mod: Any,
    norm_lane: Optional[str],
    norm_prof: str = "builder",
    stripped_holdouts: Optional[Sequence[str]] = None,
    *,
    with_coverage: bool = False,
    cov_json_out: Optional[Path] = None,
    extra_results: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Esegue pytest, frontend shadow (C3 dual-runner) preservando la chiave pytest."""
    layout = resolve_project_layout(sb_dir)
    if not layout["has_python_tests"] and root != sb_dir:
        if (root_layout := resolve_project_layout(root))["has_python_tests"]:
            layout = root_layout
    has_py = bool(layout["has_python_tests"])
    prof = detect_project_profile(sb_dir)
    if has_py:
        pt_kw = _build_pytest_dispatch_kw(
            root, norm_prof, stripped_holdouts, with_coverage, cov_json_out
        )
        pt_res = _run_pytest_on_sandbox(
            sb_dir,
            env,
            timeout_sec,
            run_sub_fn,
            sys_mod,
            time_mod,
            tests_rel=layout["python_tests_dir"] or "tests",
            **pt_kw,
        )
        _maybe_run_dual_fe(sb_dir, env, timeout_sec, run_sub_fn, norm_lane, prof, extra_results)
        return pt_res
    if prof["has_frontend"]:
        return _run_fe_suite_recorded(
            sb_dir, env, timeout_sec, run_sub_fn, norm_lane, extra_results
        )
    return {"executed": False, "passed": True}


def _select_sequential_ast_res(
    sb_dir: Path,
    root: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_ast_guard: bool,
    run_sub_fn: Any,
    sys_mod: Any,
    norm_lane: Optional[str],
    snap_stg: Path,
    sast_report: Optional[Path | str],
    orig_stg: Optional[Path],
    verify_report_fn: Any,
) -> Dict[str, Any]:
    if not run_ast_guard:
        return {"executed": False, "passed": True}
    if sast_report is not None:
        return _try_reuse_signed_sast_report(
            sast_report, root, orig_stg or snap_stg, norm_lane, verify_report_fn=verify_report_fn
        )
    return _run_ast_guard_on_sandbox(
        sb_dir, env, timeout_sec, run_sub_fn, sys_mod, repo_root=root, staging_dir=snap_stg
    )


def _execute_sandbox_probes(
    sb_dir: Path,
    root: Path,
    env: Dict[str, str],
    timeout_sec: float,
    run_ast_guard: bool,
    run_pytest: bool,
    run_sub_fn: Any,
    sys_mod: Any,
    time_mod: Any,
    norm_lane: Optional[str],
    snap_stg: Path,
    norm_prof: str = "builder",
    stripped_holdouts: Optional[Sequence[str]] = None,
    *,
    sast_report: Optional[Path | str] = None,
    orig_stg: Optional[Path] = None,
    with_coverage: bool = False,
    cov_json_out: Optional[Path] = None,
    extra_results: Optional[Dict[str, Any]] = None,
    run_browser_e2e: bool = False,
    verify_report_fn: Any = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Esegue AST Guard di produzione (o riusa report HMAC SAST), suite test, AppSec e Browser C6 nella
    sandbox.
    """
    pt_fn = (
        partial(
            _run_sandbox_suite_dispatch,
            sb_dir,
            root,
            env,
            timeout_sec,
            run_sub_fn,
            sys_mod,
            time_mod,
            norm_lane,
            norm_prof=norm_prof,
            stripped_holdouts=stripped_holdouts,
            with_coverage=with_coverage,
            cov_json_out=cov_json_out,
            extra_results=extra_results,
        )
        if run_pytest
        else None
    )
    if run_ast_guard and sast_report is None and run_sub_fn is _run_job_isolated_subprocess:
        ast_fn = partial(
            _run_ast_guard_on_sandbox,
            sb_dir,
            env,
            timeout_sec,
            run_sub_fn,
            sys_mod,
            repo_root=root,
            staging_dir=snap_stg,
        )
        ap_fn = (
            partial(_compute_appsec_probe_if_needed, sb_dir, True, run_pytest, True)
            if extra_results is not None
            else None
        )
        ast_guard_res, pytest_res = _run_probes_concurrent_bridge(
            ast_fn, pt_fn, ap_fn, extra_results
        )
    else:
        ast_guard_res = _select_sequential_ast_res(
            sb_dir,
            root,
            env,
            timeout_sec,
            run_ast_guard,
            run_sub_fn,
            sys_mod,
            norm_lane,
            snap_stg,
            sast_report,
            orig_stg,
            verify_report_fn,
        )
        pytest_res = pt_fn() if pt_fn is not None else {"executed": False, "passed": True}
        _run_appsec_probe_if_needed(sb_dir, run_ast_guard, run_pytest, extra_results)
    _run_browser_e2e_probe_if_needed(run_browser_e2e, env, root, extra_results)
    return ast_guard_res, pytest_res


def _build_dast_cache_ctx(
    root: Path,
    stg: Path,
    norm_prof: str,
    norm_lane: Optional[str],
    verify_holdout: bool,
    run_ast_guard: bool,
    run_pytest: bool,
    timeout_sec: float,
    no_cache: bool,
    *,
    with_coverage: bool = False,
    run_browser_e2e: bool = False,
    strict_ci: bool = False,
) -> Tuple[str, str, bool]:
    eff_no_cache = (
        bool(no_cache) or bool(verify_holdout) or bool(with_coverage) or bool(run_browser_e2e)
    )
    if eff_no_cache:
        return "", "", True
    stg_sha, hash_ok = _compute_dast_staging_sha_checked(stg, norm_lane)
    if not hash_ok:
        return "", "", True
    tgts_h = hash_sequence(
        [
            f"ast={bool(run_ast_guard)}",
            f"pytest={bool(run_pytest)}",
            f"cov={bool(with_coverage)}",
            f"browser_e2e={bool(run_browser_e2e)}",
        ]
    )
    args_h = hash_sequence(
        [
            f"profile={norm_prof}",
            "holdout=False",
            f"strict_ci={bool(strict_ci)}",
            f"timeout={float(timeout_sec):.1f}",
        ]
    )
    key = build_evidence_cache_key(
        repo_path_hash12(root),
        norm_lane,
        stg_sha,
        "dast_shadow_verify",
        tgts_h,
        args_h,
        profile=norm_prof,
        prod_tree_fingerprint=compute_prod_tree_fingerprint(root),
    )
    return key, stg_sha, False


def _run_shadow_session_body(
    root: Path,
    stg: Path,
    norm_prof: str,
    norm_lane: Optional[str],
    verify_holdout: bool,
    run_ast_guard: bool,
    run_pytest: bool,
    timeout_sec: float,
    sandbox_cls: Any,
    run_sub_fn: Any,
    env_fn: Any,
    sys_mod: Any,
    time_mod: Any,
    *,
    sast_report: Optional[Path | str] = None,
    with_coverage: bool = False,
    cov_json_out: Optional[Path] = None,
    extra_results: Optional[Dict[str, Any]] = None,
    run_browser_e2e: bool = False,
    verify_holdouts_fn: Any = None,
    verify_report_fn: Any = None,
    allow_governance_overlay: bool = False,
) -> Tuple[
    str, str, List[str], List[str], List[str], Dict[str, Any], Dict[str, Any], Dict[str, Any]
]:
    """Esegue overlay, holdout check e probe in Shadow Sandbox rilasciando il lease porta."""
    ast_guard_res: Dict[str, Any] = {"executed": False, "passed": True}
    pytest_res: Dict[str, Any] = {"executed": False, "passed": True}
    holdout_res: Dict[str, Any] = {"executed": False, "passed": True}
    holdout_fn = verify_holdouts_fn or verify_sandbox_holdouts
    port_lease_id = f"dast_port_{norm_lane or 'legacy'}_{uuid.uuid4().hex[:8]}"
    try:
        with (
            sandbox_cls() as sb,
            tempfile.TemporaryDirectory(prefix="nk_dast_hooks_") as hooks_iso_dir,
            nvme_staging_snapshot_ctx(stg, norm_lane) as snap_stg,
        ):
            sb_id, sb_dir_str = sb.sandbox_id, str(sb.sandbox_dir)
            overlay_files, deleted_applied, stripped_holdouts = prepare_staging_overlay(
                root, snap_stg, sb, norm_prof, lane_id=norm_lane
            )
            if verify_holdout:
                holdout_kw = {"allow_governance_overlay": True} if allow_governance_overlay else {}
                holdout_res = holdout_fn(
                    root, sb.sandbox_dir, norm_prof, overlay_files, deleted_applied, **holdout_kw
                )
            if not verify_holdout or bool(holdout_res.get("passed", False)):
                env = _build_shadow_probe_env(
                    env_fn,
                    hooks_iso_dir,
                    sb.sandbox_dir,
                    lane_id=norm_lane,
                    repo_root=root,
                    port_lease_id=port_lease_id,
                )
                ast_guard_res, pytest_res = _execute_sandbox_probes(
                    sb.sandbox_dir,
                    root,
                    env,
                    timeout_sec,
                    run_ast_guard,
                    run_pytest,
                    run_sub_fn,
                    sys_mod,
                    time_mod,
                    norm_lane,
                    snap_stg,
                    norm_prof=norm_prof,
                    stripped_holdouts=stripped_holdouts,
                    sast_report=sast_report,
                    orig_stg=stg,
                    with_coverage=with_coverage,
                    cov_json_out=cov_json_out,
                    extra_results=extra_results,
                    run_browser_e2e=run_browser_e2e,
                    verify_report_fn=verify_report_fn,
                )
    finally:
        release_runtime_lease(port_lease_id)
    return (
        sb_id,
        sb_dir_str,
        overlay_files,
        deleted_applied,
        stripped_holdouts,
        ast_guard_res,
        pytest_res,
        holdout_res,
    )


def run_staging_shadow_verification(
    repo_root: Path | str,
    staging_dir: Optional[Path | str] = None,
    timeout_sec: float = 120.0,
    run_pytest: bool = True,
    run_ast_guard: bool = True,
    profile: str = "builder",
    verify_holdout: bool = False,
    *,
    lane_id: Optional[str] = None,
    no_cache: bool = False,
    sast_report: Optional[Path | str] = None,
    with_coverage: bool = False,
    cov_json_out: Optional[Path | str] = None,
    run_browser_e2e: bool = False,
    verify_holdouts_fn: Any = None,
    verify_report_fn: Any = None,
    allow_governance_overlay: bool = False,
    strict_ci: bool = False,
) -> Dict[str, Any]:
    """Copia il progetto in Shadow Sandbox, sovrappone .staging/[lanes/<id>/] ed esegue AST Guard,
    pytest, FE, AppSec, Browser C6 e holdout.
    """
    time_mod, sys_mod = _facade_attr("time", time), _facade_attr("sys", sys)
    sandbox_cls, run_sub_fn = (
        _facade_attr("ShadowSandbox", ShadowSandbox),
        _facade_attr("_run_job_isolated_subprocess", _run_job_isolated_subprocess),
    )
    write_rep_fn, env_fn = (
        _facade_attr("write_atomic_dast_report", write_atomic_dast_report),
        _facade_attr("_build_sanitized_sandbox_env", _build_sanitized_sandbox_env),
    )
    t0, root, norm_prof = (
        time_mod.perf_counter(),
        Path(repo_root).resolve(),
        profile.strip().lower(),
    )
    if not root.exists():
        return {
            "status": "FAIL",
            "passed": False,
            "repo_root": str(root),
            "error": f"Root directory non trovata: {root}",
            "duration_sec": 0.0,
        }
    if verify_holdout and norm_prof != "evaluator":
        return _reject_invalid_holdout_profile(
            root, norm_prof, t0, time_mod, verify_holdouts_fn=verify_holdouts_fn
        )
    stg, norm_lane = resolve_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    eff_cov_out, eff_with_cov = _resolve_cov_run_flags(with_coverage, cov_json_out)
    cache_key, stg_sha, eff_no_cache = _build_dast_cache_ctx(
        root,
        stg,
        norm_prof,
        norm_lane,
        verify_holdout,
        run_ast_guard,
        run_pytest,
        timeout_sec,
        no_cache,
        with_coverage=eff_with_cov,
        run_browser_e2e=run_browser_e2e,
        strict_ci=strict_ci,
    )
    if (
        cached_rep := _read_dast_cache(
            root,
            cache_key,
            stg_sha,
            verify_holdout,
            eff_no_cache,
            lane_id=norm_lane,
            strict_ci=strict_ci,
        )
    ) is not None:
        return _persist_cached_dast_report(cached_rep, write_rep_fn, root, stg, norm_lane)
    extra_results: Dict[str, Any] = {}
    (
        sb_id,
        sb_dir_str,
        overlay_files,
        deleted_applied,
        stripped_holdouts,
        ast_guard_res,
        pytest_res,
        holdout_res,
    ) = _run_shadow_session_body(
        root,
        stg,
        norm_prof,
        norm_lane,
        verify_holdout,
        run_ast_guard,
        run_pytest,
        timeout_sec,
        sandbox_cls,
        run_sub_fn,
        env_fn,
        sys_mod,
        time_mod,
        sast_report=sast_report,
        with_coverage=eff_with_cov,
        cov_json_out=eff_cov_out,
        extra_results=extra_results,
        run_browser_e2e=run_browser_e2e,
        verify_holdouts_fn=verify_holdouts_fn,
        verify_report_fn=verify_report_fn,
        allow_governance_overlay=allow_governance_overlay,
    )
    sandbox_cleaned = not Path(sb_dir_str).exists()
    report_payload: Dict[str, Any] = {
        "status": "PASS",
        "passed": True,
        "is_dry_run": False,
        "profile": norm_prof,
        "lane_id": norm_lane,
        "sandbox_id": sb_id,
        "sandbox_dir": sb_dir_str,
        "sandbox_cleaned": sandbox_cleaned,
        "repo_root": str(root),
        "staging_dir": str(stg),
        "overlay_files_count": len(overlay_files),
        "overlay_files": overlay_files,
        "deleted_files": deleted_applied,
        "stripped_holdouts": stripped_holdouts,
        "ast_guard": ast_guard_res,
        "pytest": pytest_res,
        "duration_sec": round(time_mod.perf_counter() - t0, 4),
    }
    overall_passed = _attach_extra_and_compute_overall(
        report_payload,
        extra_results,
        ast_guard_res,
        pytest_res,
        holdout_res,
        sandbox_cleaned,
        run_ast_guard=run_ast_guard,
        run_pytest=run_pytest,
    )
    _apply_tri_state_verdict(report_payload, overall_passed, strict_ci)
    _attach_holdout_verdict(report_payload, holdout_res, verify_holdout)
    if not report_payload["passed"]:
        _attach_failure_tails(
            report_payload, ast_guard_res, pytest_res, holdout_res, extra_results=extra_results
        )
    diag_dir, primary_out, lane_out = _prepare_diagnostic_report_paths(
        report_payload, lane_id=norm_lane, repo_root=root
    )
    _sign_dast_report(report_payload, root, stg, norm_lane)
    _persist_and_resign_report(
        report_payload, write_rep_fn, root, stg, norm_lane, diag_dir, primary_out, lane_out
    )
    _write_dast_cache(
        root,
        cache_key,
        stg_sha,
        norm_lane,
        verify_holdout,
        eff_no_cache,
        report_payload["status"] in (("PASS",) if strict_ci else ("PASS", "PASS_WITH_UNVERIFIED")),
        report_payload,
    )
    return report_payload


__all__ = [
    "run_staging_shadow_verification",
]
