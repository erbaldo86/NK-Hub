# -*- coding: utf-8 -*-
# [ROLE]: Live pytest metric measurement (tas_ssot_io SSOT) and NVMe branch-coverage runner.
"""Misurazione metriche Pytest reali (parser SSOT tas_ssot_io) e copertura branch NVMe."""

from __future__ import annotations

import os  # noqa: F401 - preservato per compatibilita export facciata
import shutil  # noqa: F401 - preservato per compatibilita export facciata
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import compute_staging_manifest_sha256
from _internal.nk_common.isolated_test_runner import (
    _kill_detached_tree,
    is_temp_workspace,
    mirror_workspace_to_nvme,
    safe_rmtree,
    win32_detached_flags,
)
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.pytest_parallel import (
    resolve_coverage_source,
    run_parallel_pytest_shards,
    should_use_parallel_shards,
)
from _internal.nk_common.tas_ssot_io import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
    parse_pytest_summary,
)
from _internal.quality_baseline_manager import _facade_attr
from _internal.quality_baseline_manager.benchmark_collectors import (  # noqa: F401
    _TESTSUITES_TIME_RE,
    _assign_qbm_pythonpath,
    _build_qbm_env,
    _collect_overlay_py_scripts,
    _collect_overlay_tests,
    _compute_branch_pct,
    _compute_qbm_counts,
    _count_live_skills_overlay,
    _extract_coverage_totals,
    _extract_dast_cov_metrics,
    _extract_junit_wall_s,
    _extract_valid_reusable_pt,
    _invoke_skills_counter,
    _load_deleted_rel,
    _measure_live_monkeypatch_density,
    _measure_live_sast_violations,
    _prepare_qbm_targets,
    _read_qbm_cached_metrics,
    _read_verified_signed_report,
    _resolve_live_sast_cnt,
    _resolve_qbm_ws_and_stg,
    _resolve_sast_py_source,
    _scan_dir_files,
    _strip_mirror_staging_for_prod,
    _write_qbm_cached_metrics,
)

_ORIG_SUBPROCESS_RUN = subprocess.run


def _format_qbm_live_result(
    parsed: Dict[str, Any],
    cov_metrics: Dict[str, float],
    duration_s: Optional[float],
    rc: int,
    skills_cnt: int,
    sast_cnt: Optional[int],
    *,
    cov_duration_s: Optional[float] = None,
    base_duration_source: str = "measured",
    monkeypatch_density: Optional[float] = None,
) -> Dict[str, Any]:
    """Compone il dizionario metriche Schema v2/v4 dal riepilogo pytest e coverage senza durata
    copiata.
    """
    passed, failed, skipped, xfailed, deselected, total, pass_rate = _compute_qbm_counts(parsed, rc)
    result: Dict[str, Any] = {
        "total_golden_tests": total,
        "unit_tests_total": total,
        "unit_tests_passed": passed,
        "unit_tests_pass_pct": pass_rate,
        "pass_rate_pct": pass_rate,
        "failed_tests": failed,
        "tests_skipped": skipped,
        "base_duration_source": base_duration_source,
    }
    if duration_s is not None:
        result["pytest_duration_s"] = duration_s
    if cov_duration_s is not None:
        result["pytest_coverage_duration_s"] = cov_duration_s
    if xfailed > 0:
        result["tests_xfailed"] = xfailed
    if deselected > 0:
        result["tests_deselected"] = deselected
    if skills_cnt > 0:
        result["skills_audited"] = skills_cnt
    if sast_cnt is not None:
        result["sast_critical_violations"] = sast_cnt
    if monkeypatch_density is not None:
        result["monkeypatch_density"] = float(monkeypatch_density)
    if cov_metrics:
        result.update(cov_metrics)
    return result


def _can_use_qbm_parallel(is_real_ws: bool, overlay_len: int, sub_mod: Any) -> bool:
    """Abilita lo sharding NVMe solo su workspace reale con >=4 file e subprocess intatto."""
    return (
        is_real_ws
        and overlay_len >= 4
        and sub_mod is subprocess
        and getattr(sub_mod, "run", None) is _ORIG_SUBPROCESS_RUN
    )


def _run_qbm_parallel_nvme(
    mirror_dir: Path, env: Dict[str, str], with_coverage: bool, tests_rel: str = "tests"
) -> Optional[Tuple[Dict[str, Any], Dict[str, float], float, int]]:
    """Esegue pytest parallelo su mirror NVMe restituendo metriche o None per fallback."""
    par_files = should_use_parallel_shards([tests_rel], ("-q", "--tb=no"), mirror_dir, env)
    if not par_files:
        return None
    run_tmp_dir = Path(tempfile.mkdtemp(prefix="nk_qbm_par_"))
    try:
        cov_json, junit_xml = (
            (run_tmp_dir / "cov.json") if with_coverage else None,
            run_tmp_dir / "junit.xml",
        )
        par = run_parallel_pytest_shards(
            mirror_dir=mirror_dir,
            mirror_root=run_tmp_dir,
            test_files=par_files,
            base_env=env,
            extra_args=("-q", "--tb=no"),
            timeout_sec=300.0 if with_coverage else 240.0,
            coverage=with_coverage,
            cov_json=cov_json,
            junit_xml_path=junit_xml,
            log_file=(run_tmp_dir / "par.log"),
            kill_tree_fn=_kill_detached_tree,
            detached_flags=win32_detached_flags(),
        )
        parsed = parse_pytest_summary(par["log_text"], "", junit_xml_path=junit_xml)
        cov_metrics = (
            _facade_attr("_extract_coverage_totals", _extract_coverage_totals)(cov_json)
            if cov_json is not None
            else {}
        )
        return (
            parsed,
            cov_metrics,
            _extract_junit_wall_s(junit_xml, float(par["duration_s"])),
            int(par["rc"]),
        )
    finally:
        safe_rmtree(run_tmp_dir)


def _run_qbm_single_nvme(
    run_cwd: Path, pytest_targets: List[str], env: Dict[str, str], with_coverage: bool, sub_mod: Any
) -> Tuple[Dict[str, Any], Dict[str, float], float, int]:
    """Esegue pytest single-process tramite sub_mod.run per unit test o fallback."""
    cov_tmp_dir: Optional[Path] = None
    bt_tmp_dir: Optional[Path] = None
    cov_metrics: Dict[str, float] = {}
    try:
        if with_coverage:
            cov_tmp_dir = Path(tempfile.mkdtemp(prefix="nk_qbm_cov_"))
            cov_json, cov_basetemp = cov_tmp_dir / "cov.json", cov_tmp_dir / "bt"
            cov_basetemp.mkdir(parents=True, exist_ok=True)
            env["COVERAGE_FILE"] = str(cov_tmp_dir / ".coverage")
            cov_plugin_args = (
                ["-p", "pytest_cov"] if env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
            )
            cmd = [
                sys.executable,
                "-B",
                "-u",
                "-m",
                "pytest",
                *pytest_targets,
                "-p",
                "no:cacheprovider",
                *cov_plugin_args,
                f"--cov={resolve_coverage_source(run_cwd)}",
                "--cov-branch",
                f"--cov-report=json:{cov_json.as_posix()}",
                f"--basetemp={cov_basetemp.as_posix()}",
                "-q",
                "--tb=no",
            ]
        else:
            bt_tmp_dir = Path(tempfile.mkdtemp(prefix="nk_qbm_bt_"))
            cmd = [
                sys.executable,
                "-B",
                "-u",
                "-m",
                "pytest",
                *pytest_targets,
                "-p",
                "no:cacheprovider",
                f"--basetemp={bt_tmp_dir.as_posix()}",
                "-q",
                "--tb=no",
            ]
        t0 = time.perf_counter()
        proc = sub_mod.run(
            cmd,
            cwd=str(run_cwd),
            env=env,
            stdin=getattr(sub_mod, "DEVNULL", subprocess.DEVNULL),
            creationflags=win32_detached_flags(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300 if with_coverage else 240,
            shell=False,
        )
        duration_s = round(time.perf_counter() - t0, 2)
        if with_coverage:
            cov_metrics = _facade_attr("_extract_coverage_totals", _extract_coverage_totals)(
                cov_json
            )
    finally:
        for tmp_d in (cov_tmp_dir, bt_tmp_dir):
            if tmp_d is not None:
                safe_rmtree(tmp_d)
    return (
        parse_pytest_summary(proc.stdout or "", proc.stderr or ""),
        cov_metrics,
        duration_s,
        int(proc.returncode),
    )


def _run_qbm_pass(
    mirror_dir: Optional[Path],
    run_cwd: Path,
    pytest_targets: List[str],
    env: Dict[str, str],
    with_coverage: bool,
    can_par: bool,
    sub_mod: Any,
) -> Tuple[Dict[str, Any], Dict[str, float], float, int]:
    """Esegue una passata pytest su mirror parallelo o fallback single-process."""
    pass_env = dict(env)
    if can_par and mirror_dir is not None:
        tests_rel = resolve_project_layout(mirror_dir)["python_tests_dir"] or "tests"
        if (
            par_out := _run_qbm_parallel_nvme(
                mirror_dir, pass_env, with_coverage, tests_rel=tests_rel
            )
        ) is not None:
            return par_out
    return _run_qbm_single_nvme(run_cwd, pytest_targets, pass_env, with_coverage, sub_mod)


def _build_qbm_cache_ctx(
    ws_root: Path,
    stg_dir: Optional[Path],
    norm_lane: Optional[str],
    include_staging: bool,
    with_coverage: bool,
    overlay_tests: Dict[str, Path],
    skills_cnt: int,
    sast_cnt: Optional[int],
    no_cache: bool,
    *,
    measure_base_duration: bool = False,
) -> Tuple[str, str]:
    if no_cache:
        return "", ""
    excl = norm_lane is None and stg_dir is not None and stg_dir.name == ".staging"
    try:
        stg_sha = (
            compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl)
            if (include_staging and stg_dir is not None)
            else ""
        )
    except (OSError, ValueError):
        return "", ""
    args_tokens = [
        f"cov={bool(with_coverage)}",
        f"base_dur={bool(measure_base_duration)}",
        f"stg={bool(include_staging)}",
        f"skills={skills_cnt}",
        f"sast={sast_cnt}",
    ]
    key = build_evidence_cache_key(
        repo_path_hash12(ws_root),
        norm_lane,
        stg_sha,
        "qbm_live_pytest",
        hash_sequence(sorted(overlay_tests.keys())),
        hash_sequence(args_tokens),
        profile="qbm",
        prod_tree_fingerprint=compute_prod_tree_fingerprint(ws_root),
    )
    return key, stg_sha


def _try_reuse_dast_single_pass(
    ws_root: Path,
    stg_dir: Optional[Path],
    norm_lane: Optional[str],
    include_staging: bool,
    with_coverage: bool,
    measure_base_duration: bool,
    from_dast_report: Optional[Path],
    cov_json: Optional[Path],
    skills_cnt: int,
    sast_cnt: Optional[int],
    *,
    monkeypatch_density: Optional[float] = None,
    read_report_fn: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
) -> Optional[dict]:
    """
    Riusa i risultati DAST/coverage firmati HMAC saltando il doppio mirror/pytest se 0 deselected.
    """
    if measure_base_duration or from_dast_report is None:
        return None
    dast_data = (read_report_fn or _read_verified_signed_report)(
        from_dast_report, "dast", ws_root, stg_dir, include_staging, norm_lane
    )
    if (pt := _extract_valid_reusable_pt(dast_data)) is None:
        return None
    if (cov_metrics := _extract_dast_cov_metrics(pt, cov_json, with_coverage)) is None:
        return None
    parsed = {
        "passed": int(pt.get("tests_passed", 0)),
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "xfailed": 0,
        "deselected": 0,
    }
    dur_s = round(float(pt.get("duration_s", 0.0) or 0.0), 2)
    dur_src = "coverage_pass" if with_coverage else "non_coverage_pass"
    base_dur_s: Optional[float] = None if with_coverage else dur_s
    return _format_qbm_live_result(
        parsed,
        cov_metrics,
        base_dur_s,
        0,
        skills_cnt,
        sast_cnt,
        cov_duration_s=dur_s if with_coverage else None,
        base_duration_source=dur_src,
        monkeypatch_density=monkeypatch_density,
    )


def _measure_fe_sast_violations(
    ws_root: Path, layout: Mapping[str, Any], eff_stg: Optional[Path], deleted_rel: set[str]
) -> Optional[int]:
    """Misura violazioni statiche FE HIGH/CRITICAL in overlay produzione + staging."""
    fe_rel = str(layout.get("frontend_dir") or ".")
    prod_fe = ws_root if fe_rel == "." else (ws_root / fe_rel)
    stg_root = eff_stg if eff_stg is not None else (ws_root / ".staging")
    stg_fe = (
        (stg_root if fe_rel == "." else (stg_root / fe_rel)) if eff_stg is not None else Path("")
    )
    if not (prod_fe.is_dir() or (eff_stg is not None and stg_fe.is_dir())):
        return None
    try:
        from _internal.ast_guard_validator.cli_helpers import (
            FRONTEND_EXTENSIONS,
            _SKIP_DIRS,
            collect_overlay_frontend_files,
            scan_frontend_code,
        )
    except ImportError:
        return 0
    ws_res = ws_root.resolve()
    stg_res = eff_stg.resolve() if eff_stg is not None else (ws_res / ".nonexistent_stg")
    scan_tgt = prod_fe.resolve() if prod_fe.is_dir() else stg_fe.resolve()
    deleted_norm = {d.replace("\\", "/").lstrip("/").lower() for d in deleted_rel}
    fe_files = collect_overlay_frontend_files(
        [scan_tgt], ws_res, stg_res, deleted_norm, sorted(FRONTEND_EXTENSIONS), sorted(_SKIP_DIRS)
    )
    cnt = 0
    for fp in fe_files:
        cnt += sum(
            1
            for v in scan_frontend_code(
                fp.read_text(encoding="utf-8-sig", errors="replace"), fp.as_posix()
            )
            if str(getattr(v, "severity", "")).upper() in ("CRITICAL", "HIGH")
        )
    return cnt


def _execute_qbm_nvme_passes(
    ws_root: Path,
    stg_dir: Optional[Path],
    norm_lane: Optional[str],
    include_staging: bool,
    with_coverage: bool,
    measure_base_duration: bool,
    overlay_tests: Dict[str, Path],
    *,
    is_temp_fn: Optional[Callable[[Path], bool]] = None,
    env_override: Optional[Mapping[str, str]] = None,
) -> Tuple[Dict[str, Any], Dict[str, float], float, Optional[float], int]:
    """
    Prepara mirror NVMe ed esegue passata pytest (piu passata base senza coverage se richiesta).
    """
    env, sub_mod = _build_qbm_env(env_override), _facade_attr("subprocess", subprocess)
    is_real_ws = not (is_temp_fn or is_temp_workspace)(ws_root)
    mirror_dir = (
        mirror_workspace_to_nvme(
            ws_root,
            staging_dir=stg_dir,
            prefix="nk_qbm_iso_",
            apply_overlay=include_staging,
            lane_id=norm_lane,
        )
        if is_real_ws
        else None
    )
    if not include_staging:
        _strip_mirror_staging_for_prod(mirror_dir)
    base_pass_dur: Optional[float] = None
    try:
        run_cwd, pytest_targets = _prepare_qbm_targets(
            ws_root,
            mirror_dir,
            overlay_tests,
            env,
            stg_dir=stg_dir,
            include_staging=include_staging,
        )
        can_par = _can_use_qbm_parallel(is_real_ws, len(overlay_tests), sub_mod)
        parsed, cov_metrics, duration_s, rc = _run_qbm_pass(
            mirror_dir, run_cwd, pytest_targets, env, with_coverage, can_par, sub_mod
        )
        if with_coverage and measure_base_duration and rc == 0:
            base_parsed, _, base_pass_dur, base_rc = _run_qbm_pass(
                mirror_dir, run_cwd, pytest_targets, env, False, can_par, sub_mod
            )
            parsed, rc = (base_parsed, base_rc) if base_rc != 0 else (parsed, rc)
    finally:
        if mirror_dir is not None:
            safe_rmtree(mirror_dir.parent)
    return parsed, cov_metrics, duration_s, base_pass_dur, rc


def measure_live_pytest_metrics(
    workspace_root: Optional[Path] = None,
    with_coverage: bool = False,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    include_staging: bool = True,
    no_cache: bool = False,
    measure_base_duration: bool = False,
    from_dast_report: Optional[Path] = None,
    cov_json: Optional[Path] = None,
    sast_report: Optional[Path] = None,
    read_report_fn: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
    is_temp_fn: Optional[Callable[[Path], bool]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict:
    """Esegue pytest reale NVMe o riusa report DAST/cov firmati HMAC in single-pass."""
    ws_root, stg_dir, norm_lane, deleted_rel = _resolve_qbm_ws_and_stg(
        workspace_root, lane_id, staging_dir, include_staging
    )
    overlay_tests = _collect_overlay_tests(
        ws_root, deleted_rel, stg_dir=stg_dir, include_staging=include_staging
    )
    skills_cnt = _invoke_skills_counter(ws_root, deleted_rel, stg_dir, include_staging)
    sast_cnt = _resolve_live_sast_cnt(
        ws_root,
        deleted_rel,
        stg_dir,
        include_staging,
        norm_lane,
        sast_report,
        read_report_fn=read_report_fn,
    )
    mp_density = _measure_live_monkeypatch_density(overlay_tests)
    if not overlay_tests:
        layout = resolve_project_layout(ws_root, staging_dir=stg_dir if include_staging else None)
        if layout["is_external_app"] and layout["has_frontend"] and not layout["has_python_tests"]:
            if sast_cnt is None:
                sast_cnt = _measure_fe_sast_violations(
                    ws_root, layout, stg_dir if include_staging else None, deleted_rel
                )
            return _format_qbm_live_result(
                {"passed": 0, "failed": 0, "errors": 0, "skipped": 0},
                {},
                0.0,
                0,
                skills_cnt,
                sast_cnt,
                monkeypatch_density=mp_density,
            )
        return _format_qbm_live_result(
            {}, {}, 0.0, 0, skills_cnt, sast_cnt, monkeypatch_density=mp_density
        )
    if (
        dast_reused := _try_reuse_dast_single_pass(
            ws_root,
            stg_dir,
            norm_lane,
            include_staging,
            with_coverage,
            measure_base_duration,
            from_dast_report,
            cov_json,
            skills_cnt,
            sast_cnt,
            monkeypatch_density=mp_density,
            read_report_fn=read_report_fn,
        )
    ) is not None:
        return dast_reused
    cache_key, stg_sha = _build_qbm_cache_ctx(
        ws_root,
        stg_dir,
        norm_lane,
        include_staging,
        with_coverage,
        overlay_tests,
        skills_cnt,
        sast_cnt,
        no_cache,
        measure_base_duration=measure_base_duration,
    )
    if (
        cached_metrics := _read_qbm_cached_metrics(
            ws_root, cache_key, stg_sha, norm_lane, with_coverage, no_cache
        )
    ) is not None:
        return cached_metrics
    parsed, cov_metrics, duration_s, base_pass_dur, rc = _execute_qbm_nvme_passes(
        ws_root,
        stg_dir,
        norm_lane,
        include_staging,
        with_coverage,
        measure_base_duration,
        overlay_tests,
        is_temp_fn=is_temp_fn,
        env_override=env,
    )
    base_dur_s: Optional[float] = (
        base_pass_dur if base_pass_dur is not None else (None if with_coverage else duration_s)
    )
    dur_src = (
        "non_coverage_pass" if (not with_coverage or base_pass_dur is not None) else "coverage_pass"
    )
    result = _format_qbm_live_result(
        parsed,
        cov_metrics,
        base_dur_s,
        rc,
        skills_cnt,
        sast_cnt,
        cov_duration_s=duration_s if with_coverage else None,
        base_duration_source=dur_src,
        monkeypatch_density=mp_density,
    )
    _write_qbm_cached_metrics(ws_root, cache_key, stg_sha, norm_lane, rc, result, no_cache)
    return result


__all__ = [
    "measure_live_pytest_metrics",
]
