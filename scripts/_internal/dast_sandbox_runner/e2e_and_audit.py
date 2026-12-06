"""Verifica end-to-end in Shadow Sandbox con overlay .staging/, AST Guard, pytest e evidence cache."""

from __future__ import annotations

import inspect, json, sys, tempfile, time, uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.evidence_cache import (
    build_evidence_cache_key, compute_prod_tree_fingerprint, hash_sequence,
    read_cached_evidence, write_cached_evidence,
)
from _internal.nk_common.lane_leases import release_runtime_lease
from _internal.nk_common.lane_paths import resolve_staging_dir, strip_staging_rel_parts
from _internal.nk_common.report_signing import sign_report_payload
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_common.win32_mutex import repo_path_hash12

from .constants import DAST_MAX_OUTPUT_BYTES, _facade_attr
from .e2e_pytest_helpers import (  # noqa: F401
    _build_parallel_pytest_metrics, _build_pytest_metrics, _count_dot_progress,
    _exec_sandbox_pytest_inner, _extract_re_int, _run_pytest_on_sandbox,
    parse_pytest_summary, run_parallel_pytest_shards, should_use_parallel_shards, win32_detached_flags,
)
from .holdout_verify import verify_sandbox_holdouts
from .process_runner import _run_job_isolated_subprocess, resolve_dast_report_path, write_atomic_dast_report
from .sandbox_fs import ShadowSandbox, _build_sanitized_sandbox_env, _truncate_utf8_bytes
from .staging_overlay import (
    allocate_dast_port, cleanup_nvme_staging_snapshot, nvme_staging_snapshot_ctx,  # noqa: F401
    prepare_staging_overlay, resolve_dast_lane_report_path,
)


def _resolve_prod_ast_guard_path(staging_dir: Optional[Path] = None) -> Path:
    """Risolve sempre ast_guard_validator.py fidato di produzione, mai da .staging/."""
    _ = staging_dir
    facade_file = _facade_attr("__file__", None)
    raw_scripts_root = Path(facade_file).resolve().parent if facade_file else Path(__file__).resolve().parents[2]
    idx, _rel, _lane = strip_staging_rel_parts(raw_scripts_root.parts)
    return (Path(*raw_scripts_root.parts[:idx]) / "scripts" / "ast_guard_validator.py") if idx > 0 else (raw_scripts_root / "ast_guard_validator.py")


def _build_ast_guard_cmd(guard_script: Path, sb_dir: Path, repo_root: Optional[Path], staging_dir: Optional[Path], sys_mod: Any) -> Tuple[List[str], Path]:
    """Compone il comando singolo di ast_guard_validator fidato contro la sandbox isolata sb_dir."""
    _ = repo_root, staging_dir
    return [sys_mod.executable, "-B", str(guard_script), "--target", "all", "--json"], sb_dir


def _parse_ast_guard_output(returncode: int, raw_out: str, raw_err: str) -> Dict[str, Any]:
    """Interpreta il report JSON (o testo di fallback) emesso da ast_guard_validator."""
    stripped, parsed_json = raw_out.strip(), None
    if stripped.startswith("{"):
        try:
            cand = json.loads(stripped)
            parsed_json = cand if isinstance(cand, dict) else None
        except ValueError:
            parsed_json = None
    if parsed_json is not None:
        passed = (returncode == 0) and bool(parsed_json.get("passed", False))
        files_checked, violations = int(parsed_json.get("files_scanned", 0)), int(parsed_json.get("total_violations", 0))
        violations = 1 if (not passed and violations == 0) else violations
    else:
        passed = returncode == 0
        fail_lines = [ln for ln in raw_out.splitlines() if ln.strip().startswith("- [")]
        violations, files_checked = (0 if passed else max(1, len(fail_lines))), 0
    return {
        "executed": True, "passed": passed, "exit_code": returncode,
        "files_checked": files_checked, "violations": violations,
        "stdout": _truncate_utf8_bytes(raw_out, DAST_MAX_OUTPUT_BYTES),
        "stderr": _truncate_utf8_bytes(raw_err, DAST_MAX_OUTPUT_BYTES),
    }


def _run_ast_guard_on_sandbox(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any, sys_mod: Any,
    repo_root: Optional[Path] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue una singola chiamata AST Guard fidata contro la directory isolata sb_dir."""
    guard_script = _resolve_prod_ast_guard_path(staging_dir=staging_dir)
    if not guard_script.is_file():
        return {"executed": False, "passed": True}
    cmd, run_cwd = _build_ast_guard_cmd(guard_script, sb_dir, repo_root, staging_dir, sys_mod)
    try:
        proc_ast = run_sub_fn(cmd, cwd=run_cwd, env=env, timeout_sec=min(timeout_sec, 150.0))
        return _parse_ast_guard_output(proc_ast.returncode, proc_ast.stdout or "", proc_ast.stderr or "")
    except Exception as exc:
        err_str = str(exc)
        return {"executed": True, "passed": False, "exit_code": -1, "files_checked": 0, "violations": 1, "error": err_str, "stdout": "", "stderr": _truncate_utf8_bytes(err_str, DAST_MAX_OUTPUT_BYTES)}


def _reject_invalid_holdout_profile(root: Path, norm_prof: str, t0: float, time_mod: Any) -> Dict[str, Any]:
    """Costruisce il payload fail-closed quando --verify-holdout non usa profilo evaluator."""
    holdout_fail = verify_sandbox_holdouts(root, root, norm_prof, [], [])
    return {
        "status": "FAIL", "passed": False, "is_dry_run": False, "profile": norm_prof,
        "repo_root": str(root), "error": holdout_fail.get("error", "--verify-holdout richiede profilo evaluator"),
        "holdout_verification": holdout_fail, "duration_sec": round(time_mod.perf_counter() - t0, 4),
    }


def _prepare_diagnostic_report_paths(report_payload: Dict[str, Any], lane_id: Optional[str] = None, repo_root: Optional[Path] = None) -> Tuple[Path, Path, Path]:
    """Pre-assegna report_file prima della firma HMAC evitando mutazioni post-firma."""
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    primary_out, lane_out = resolve_dast_report_path(diag_dir), resolve_dast_lane_report_path(diag_dir, lane_id, repo_root=repo_root)
    report_payload["report_file"] = str(primary_out)
    return diag_dir, primary_out, lane_out


def _write_primary_and_lane_reports(
    report_payload: Dict[str, Any], write_rep_fn: Any, lane_id: Optional[str], repo_root: Optional[Path],
    diag_dir: Optional[Path], primary_out: Optional[Path], lane_out: Optional[Path],
) -> None:
    eff_dir = diag_dir or (Path(tempfile.gettempdir()) / "nk_diagnostics")
    out_p, lane_p = primary_out or resolve_dast_report_path(eff_dir), lane_out or resolve_dast_lane_report_path(eff_dir, lane_id, repo_root=repo_root)
    saved_p = Path(write_rep_fn(report_payload, eff_dir, explicit_output=out_p))
    if str(saved_p) != str(report_payload.get("report_file", "")):
        report_payload["report_file"] = str(saved_p)
    write_rep_fn(report_payload, eff_dir, explicit_output=lane_p)


def _persist_diagnostic_report(
    report_payload: Dict[str, Any], write_rep_fn: Any, lane_id: Optional[str] = None, repo_root: Optional[Path] = None,
    *, diag_dir: Optional[Path] = None, primary_out: Optional[Path] = None, lane_out: Optional[Path] = None,
) -> bool:
    """Salva il report diagnostico DAST in tempdir isolata; True se aggiunge diagnostic_warning."""
    try:
        _write_primary_and_lane_reports(report_payload, write_rep_fn, lane_id, repo_root, diag_dir, primary_out, lane_out)
        return False
    except OSError as exc:
        report_payload["diagnostic_warning"] = str(exc)
        return True

def _persist_and_resign_report(
    report_payload: Dict[str, Any], write_rep_fn: Any, root: Path, stg: Path, norm_lane: Optional[str],
    diag_dir: Path, primary_out: Path, lane_out: Path,
) -> None:
    if _persist_diagnostic_report(report_payload, write_rep_fn, lane_id=norm_lane, repo_root=root, diag_dir=diag_dir, primary_out=primary_out, lane_out=lane_out):
        _sign_dast_report(report_payload, root, stg, norm_lane)

def _format_holdout_error_summary(holdout_res: Dict[str, Any]) -> str:
    holdout_errs = holdout_res.get("errors")
    return "; ".join(str(e) for e in holdout_errs[:5]) if isinstance(holdout_errs, list) and holdout_errs else ""

def _attach_failure_tails(report_payload: Dict[str, Any], ast_guard_res: Dict[str, Any], pytest_res: Dict[str, Any], holdout_res: Dict[str, Any]) -> None:
    """Allega la coda stderr (<= 2048 byte) senza duplicare stdout nei report di fallimento."""
    parts = (str(ast_guard_res.get("stderr", "")), str(ast_guard_res.get("error", "")), str(pytest_res.get("stderr", "")), str(pytest_res.get("error", "")), str(holdout_res.get("error", "")), _format_holdout_error_summary(holdout_res))
    report_payload["stderr_tail"] = _truncate_utf8_bytes("\n".join(p for p in parts if p), DAST_MAX_OUTPUT_BYTES)


def _allocate_tracked_dast_port(lane_id: Optional[str], repo_root: Optional[Path], port_lease_id: str) -> int:
    params = inspect.signature(allocate_dast_port).parameters
    return allocate_dast_port(lane_id, repo_root=repo_root, lease_id=port_lease_id) if "lease_id" in params else allocate_dast_port(lane_id, repo_root=repo_root)


def _build_shadow_probe_env(
    env_fn: Any, hooks_iso_dir: str, sb_dir: Path, lane_id: Optional[str] = None,
    repo_root: Optional[Path] = None, port_lease_id: Optional[str] = None,
) -> Dict[str, str]:
    """Costruisce env sanitizzato isolato per i sottoprocessi AST Guard e pytest."""
    env = env_fn()
    env.pop("NK_CONVERSATION_ID", None)
    env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
    probe_tmp = Path(hooks_iso_dir) / "tmp"
    probe_tmp.mkdir(parents=True, exist_ok=True)
    env.update({
        "TEMP": str(probe_tmp), "TMP": str(probe_tmp), "TMPDIR": str(probe_tmp),
        "NK_HOOKS_TEMP_DIR": hooks_iso_dir, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(sb_dir),
    })
    env["NK_DAST_PORT"] = str(_allocate_tracked_dast_port(lane_id, repo_root, port_lease_id) if port_lease_id else allocate_dast_port(lane_id, repo_root=repo_root))
    return env


def _run_sandbox_suite_dispatch(
    sb_dir: Path, root: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any, sys_mod: Any, time_mod: Any,
    norm_lane: Optional[str], norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Seleziona runner pytest o frontend shadow evitando falsi fail exit_code 5 su TS/JS."""
    if (sb_dir / "tests").exists() or (root / "tests").exists():
        return _run_pytest_on_sandbox(sb_dir, env, timeout_sec, run_sub_fn, sys_mod, time_mod, repo_name=root.name, norm_prof=norm_prof, stripped_holdouts=stripped_holdouts)
    from .fe_shadow import detect_frontend_project, evaluate_frontend_test_suite
    return evaluate_frontend_test_suite(sb_dir, env, timeout_sec, run_sub_fn, lane_id=norm_lane) if detect_frontend_project(sb_dir)["is_frontend"] else {"executed": False, "passed": True}


def _execute_sandbox_probes(
    sb_dir: Path, root: Path, env: Dict[str, str], timeout_sec: float, run_ast_guard: bool, run_pytest: bool,
    run_sub_fn: Any, sys_mod: Any, time_mod: Any, norm_lane: Optional[str], snap_stg: Path,
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Esegue AST Guard di produzione e suite test nella sandbox isolata."""
    ast_guard_res: Dict[str, Any] = _run_ast_guard_on_sandbox(sb_dir, env, timeout_sec, run_sub_fn, sys_mod, repo_root=root, staging_dir=snap_stg) if run_ast_guard else {"executed": False, "passed": True}
    pytest_res: Dict[str, Any] = _run_sandbox_suite_dispatch(sb_dir, root, env, timeout_sec, run_sub_fn, sys_mod, time_mod, norm_lane, norm_prof=norm_prof, stripped_holdouts=stripped_holdouts) if run_pytest else {"executed": False, "passed": True}
    return ast_guard_res, pytest_res


def _attach_holdout_verdict(report_payload: Dict[str, Any], holdout_res: Dict[str, Any], verify_holdout: bool) -> None:
    """Allega esito nested e top-level holdout_passed/f_holdout quando verify_holdout e attivo."""
    if not verify_holdout:
        return
    ho_ok = bool(holdout_res.get("passed", False))
    report_payload["holdout_verification"] = holdout_res
    report_payload["holdout_passed"] = ho_ok
    report_payload["f_holdout"] = 0 if ho_ok else 1


def _compute_dast_staging_sha_checked(stg: Path, norm_lane: Optional[str]) -> Tuple[str, bool]:
    excl = norm_lane is None and stg.name == ".staging"
    try:
        return compute_staging_manifest_sha256(stg, exclude_lanes=excl), True
    except (OSError, ValueError):
        return "", False


def _compute_dast_staging_sha(stg: Path, norm_lane: Optional[str]) -> str:
    stg_sha, _ok = _compute_dast_staging_sha_checked(stg, norm_lane)
    return stg_sha


def _sign_dast_report(report_payload: Dict[str, Any], root: Path, stg: Path, norm_lane: Optional[str]) -> None:
    """Calcola la firma HMAC domain='dast' associata a root e staging_manifest_sha256."""
    report_payload["report_signature"] = sign_report_payload("dast", report_payload, root, _compute_dast_staging_sha(stg, norm_lane))["report_signature"]


def _build_dast_cache_ctx(
    root: Path, stg: Path, norm_prof: str, norm_lane: Optional[str], verify_holdout: bool,
    run_ast_guard: bool, run_pytest: bool, timeout_sec: float, no_cache: bool,
) -> Tuple[str, str, bool]:
    eff_no_cache = bool(no_cache) or bool(verify_holdout)
    if eff_no_cache:
        return "", "", True
    stg_sha, hash_ok = _compute_dast_staging_sha_checked(stg, norm_lane)
    if not hash_ok:
        return "", "", True
    tgts_h = hash_sequence([f"ast={bool(run_ast_guard)}", f"pytest={bool(run_pytest)}"])
    args_h = hash_sequence([f"profile={norm_prof}", "holdout=False", f"timeout={float(timeout_sec):.1f}"])
    key = build_evidence_cache_key(repo_path_hash12(root), norm_lane, stg_sha, "dast_shadow_verify", tgts_h, args_h, profile=norm_prof, prod_tree_fingerprint=compute_prod_tree_fingerprint(root))
    return key, stg_sha, False


def _read_dast_cache(
    root: Path, cache_key: str, stg_sha: str, verify_holdout: bool, eff_no_cache: bool,
    *, lane_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if eff_no_cache or verify_holdout or not cache_key:
        return None
    cached = read_cached_evidence(
        root, cache_key, command_kind="dast_shadow_verify",
        staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=verify_holdout, no_cache=eff_no_cache,
    )
    return dict(cached) if (isinstance(cached, dict) and cached.get("passed") is True and cached.get("status") == "PASS") else None


def _write_dast_cache(
    root: Path, cache_key: str, stg_sha: str, norm_lane: Optional[str],
    verify_holdout: bool, eff_no_cache: bool, overall_passed: bool, report_payload: Dict[str, Any],
) -> None:
    if eff_no_cache or verify_holdout or not overall_passed or not cache_key:
        return
    write_cached_evidence(root, cache_key, report_payload, command_kind="dast_shadow_verify", staging_manifest_sha256=stg_sha, lane_id=norm_lane, verify_holdout=verify_holdout, no_cache=eff_no_cache)


def _persist_cached_dast_report(
    cached_rep: Dict[str, Any], write_rep_fn: Any, root: Path, stg: Path, norm_lane: Optional[str]
) -> Dict[str, Any]:
    """Persiste il file diagnostico DAST su cache hit preservando la firma HMAC valida."""
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    lane_out = resolve_dast_lane_report_path(diag_dir, norm_lane, repo_root=root)
    raw_rf = str(cached_rep.get("report_file") or "").strip()
    rf_path = Path(raw_rf) if raw_rf else None
    if rf_path is not None and rf_path.parent.resolve() == diag_dir.resolve() and not is_reparse_entry(rf_path):
        primary_out = rf_path
    else:
        diag_dir, primary_out, lane_out = _prepare_diagnostic_report_paths(cached_rep, lane_id=norm_lane, repo_root=root)
        _sign_dast_report(cached_rep, root, stg, norm_lane)
    _persist_and_resign_report(cached_rep, write_rep_fn, root, stg, norm_lane, diag_dir, primary_out, lane_out)
    return cached_rep


def _run_shadow_session_body(
    root: Path, stg: Path, norm_prof: str, norm_lane: Optional[str], verify_holdout: bool,
    run_ast_guard: bool, run_pytest: bool, timeout_sec: float,
    sandbox_cls: Any, run_sub_fn: Any, env_fn: Any, sys_mod: Any, time_mod: Any,
) -> Tuple[str, str, List[str], List[str], List[str], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Esegue overlay, holdout check e probe in Shadow Sandbox rilasciando il lease porta."""
    ast_guard_res: Dict[str, Any] = {"executed": False, "passed": True}
    pytest_res: Dict[str, Any] = {"executed": False, "passed": True}
    holdout_res: Dict[str, Any] = {"executed": False, "passed": True}
    port_lease_id = f"dast_port_{norm_lane or 'legacy'}_{uuid.uuid4().hex[:8]}"
    try:
        with sandbox_cls() as sb, tempfile.TemporaryDirectory(prefix="nk_dast_hooks_") as hooks_iso_dir, nvme_staging_snapshot_ctx(stg, norm_lane) as snap_stg:
            sb_id, sb_dir_str = sb.sandbox_id, str(sb.sandbox_dir)
            overlay_files, deleted_applied, stripped_holdouts = prepare_staging_overlay(root, snap_stg, sb, norm_prof, lane_id=norm_lane)
            if verify_holdout:
                holdout_res = verify_sandbox_holdouts(root, sb.sandbox_dir, norm_prof, overlay_files, deleted_applied)
            if not verify_holdout or bool(holdout_res.get("passed", False)):
                env = _build_shadow_probe_env(env_fn, hooks_iso_dir, sb.sandbox_dir, lane_id=norm_lane, repo_root=root, port_lease_id=port_lease_id)
                ast_guard_res, pytest_res = _execute_sandbox_probes(
                    sb.sandbox_dir, root, env, timeout_sec, run_ast_guard, run_pytest,
                    run_sub_fn, sys_mod, time_mod, norm_lane, snap_stg, norm_prof=norm_prof, stripped_holdouts=stripped_holdouts,
                )
    finally:
        release_runtime_lease(port_lease_id)
    return sb_id, sb_dir_str, overlay_files, deleted_applied, stripped_holdouts, ast_guard_res, pytest_res, holdout_res


def run_staging_shadow_verification(
    repo_root: Path | str, staging_dir: Optional[Path | str] = None, timeout_sec: float = 120.0,
    run_pytest: bool = True, run_ast_guard: bool = True, profile: str = "builder",
    verify_holdout: bool = False, *, lane_id: Optional[str] = None, no_cache: bool = False,
) -> Dict[str, Any]:
    """Copia il progetto in Shadow Sandbox, sovrappone .staging/[lanes/<id>/] ed esegue AST Guard, pytest e holdout."""
    time_mod, sys_mod = _facade_attr("time", time), _facade_attr("sys", sys)
    sandbox_cls, run_sub_fn = _facade_attr("ShadowSandbox", ShadowSandbox), _facade_attr("_run_job_isolated_subprocess", _run_job_isolated_subprocess)
    write_rep_fn, env_fn = _facade_attr("write_atomic_dast_report", write_atomic_dast_report), _facade_attr("_build_sanitized_sandbox_env", _build_sanitized_sandbox_env)
    t0, root, norm_prof = time_mod.perf_counter(), Path(repo_root).resolve(), profile.strip().lower()
    if not root.exists():
        return {"status": "FAIL", "passed": False, "repo_root": str(root), "error": f"Root directory non trovata: {root}", "duration_sec": 0.0}
    if verify_holdout and norm_prof != "evaluator":
        return _reject_invalid_holdout_profile(root, norm_prof, t0, time_mod)

    stg, norm_lane = resolve_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    cache_key, stg_sha, eff_no_cache = _build_dast_cache_ctx(root, stg, norm_prof, norm_lane, verify_holdout, run_ast_guard, run_pytest, timeout_sec, no_cache)
    if (cached_rep := _read_dast_cache(root, cache_key, stg_sha, verify_holdout, eff_no_cache, lane_id=norm_lane)) is not None:
        return _persist_cached_dast_report(cached_rep, write_rep_fn, root, stg, norm_lane)

    sb_id, sb_dir_str, overlay_files, deleted_applied, stripped_holdouts, ast_guard_res, pytest_res, holdout_res = _run_shadow_session_body(
        root, stg, norm_prof, norm_lane, verify_holdout, run_ast_guard, run_pytest, timeout_sec, sandbox_cls, run_sub_fn, env_fn, sys_mod, time_mod,
    )
    sandbox_cleaned = not Path(sb_dir_str).exists()
    overall_passed = bool(ast_guard_res.get("passed", True)) and bool(pytest_res.get("passed", True)) and bool(holdout_res.get("passed", True)) and sandbox_cleaned
    report_payload: Dict[str, Any] = {
        "status": "PASS" if overall_passed else "FAIL", "passed": overall_passed, "is_dry_run": False,
        "profile": norm_prof, "lane_id": norm_lane, "sandbox_id": sb_id, "sandbox_dir": sb_dir_str,
        "sandbox_cleaned": sandbox_cleaned, "repo_root": str(root), "staging_dir": str(stg),
        "overlay_files_count": len(overlay_files), "overlay_files": overlay_files, "deleted_files": deleted_applied,
        "stripped_holdouts": stripped_holdouts, "ast_guard": ast_guard_res, "pytest": pytest_res,
        "duration_sec": round(time_mod.perf_counter() - t0, 4),
    }
    _attach_holdout_verdict(report_payload, holdout_res, verify_holdout)
    if not overall_passed:
        _attach_failure_tails(report_payload, ast_guard_res, pytest_res, holdout_res)
    diag_dir, primary_out, lane_out = _prepare_diagnostic_report_paths(report_payload, lane_id=norm_lane, repo_root=root)
    _sign_dast_report(report_payload, root, stg, norm_lane)
    _persist_and_resign_report(report_payload, write_rep_fn, root, stg, norm_lane, diag_dir, primary_out, lane_out)
    _write_dast_cache(root, cache_key, stg_sha, norm_lane, verify_holdout, eff_no_cache, overall_passed, report_payload)
    return report_payload
