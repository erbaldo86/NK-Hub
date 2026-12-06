# -*- coding: utf-8 -*-
"""Misurazione metriche Pytest reali (parser SSOT tas_ssot_io) e copertura branch NVMe."""

from __future__ import annotations

import inspect
import json
import math
import os  # noqa: F401 - preservato per compatibilita export facciata
import shutil  # noqa: F401 - preservato per compatibilita export facciata
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.evidence_cache import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
    read_cached_evidence,
    write_cached_evidence,
)
from _internal.nk_common.isolated_test_runner import (
    _kill_detached_tree,
    is_temp_workspace,
    mirror_workspace_to_nvme,
    safe_rmtree,
    win32_detached_flags,
)
from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.pytest_parallel import resolve_coverage_source, run_parallel_pytest_shards, should_use_parallel_shards
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest, parse_pytest_summary  # noqa: F401
from _internal.nk_common.win32_mutex import repo_path_hash12
from _internal.quality_baseline_manager.benchmark_helpers import (  # noqa: F401
    _TESTSUITES_TIME_RE,
    _assign_qbm_pythonpath,
    _build_qbm_env,
    _collect_overlay_py_scripts,
    _collect_overlay_tests,
    _compute_qbm_counts,
    _count_live_skills_overlay,
    _extract_coverage_totals,
    _extract_junit_wall_s,
    _format_qbm_live_result,
    _load_deleted_rel,
    _measure_live_sast_violations,
    _prepare_qbm_targets,
)
from _internal.quality_baseline_manager.constants import _facade_attr, _scripts_dir

_ORIG_SUBPROCESS_RUN = subprocess.run


def _can_use_qbm_parallel(is_real_ws: bool, overlay_len: int, sub_mod: Any) -> bool:
    """Abilita lo sharding NVMe solo su workspace reale con >=4 file e subprocess intatto."""
    return is_real_ws and overlay_len >= 4 and sub_mod is subprocess and getattr(sub_mod, "run", None) is _ORIG_SUBPROCESS_RUN


def _run_qbm_parallel_nvme(mirror_dir: Path, env: Dict[str, str], with_coverage: bool) -> Optional[Tuple[Dict[str, Any], Dict[str, float], float, int]]:
    """Esegue pytest parallelo su mirror NVMe restituendo metriche o None per fallback."""
    par_files = should_use_parallel_shards(["tests"], ("-q", "--tb=no"), mirror_dir, env)
    if not par_files:
        return None
    run_tmp_dir = Path(tempfile.mkdtemp(prefix="nk_qbm_par_"))
    try:
        cov_json, junit_xml = (run_tmp_dir / "cov.json") if with_coverage else None, run_tmp_dir / "junit.xml"
        par = run_parallel_pytest_shards(
            mirror_dir=mirror_dir, mirror_root=mirror_dir.parent, test_files=par_files, base_env=env,
            extra_args=("-q", "--tb=no"), timeout_sec=300.0 if with_coverage else 240.0,
            coverage=with_coverage, cov_json=cov_json, junit_xml_path=junit_xml,
            log_file=(run_tmp_dir / "par.log"), kill_tree_fn=_kill_detached_tree, detached_flags=win32_detached_flags(),
        )
        parsed = parse_pytest_summary(par["log_text"], "", junit_xml_path=junit_xml)
        cov_metrics = _facade_attr("_extract_coverage_totals", _extract_coverage_totals)(cov_json) if cov_json is not None else {}
        return parsed, cov_metrics, _extract_junit_wall_s(junit_xml, float(par["duration_s"])), int(par["rc"])
    finally:
        safe_rmtree(run_tmp_dir)


def _run_qbm_single_nvme(run_cwd: Path, pytest_targets: List[str], env: Dict[str, str], with_coverage: bool, sub_mod: Any) -> Tuple[Dict[str, Any], Dict[str, float], float, int]:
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
            cov_plugin_args = ["-p", "pytest_cov"] if env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []
            cov_src = resolve_coverage_source(run_cwd)
            cmd = [sys.executable, "-B", "-u", "-m", "pytest", *pytest_targets, "-p", "no:cacheprovider", *cov_plugin_args, f"--cov={cov_src}", "--cov-branch", f"--cov-report=json:{cov_json.as_posix()}", f"--basetemp={cov_basetemp.as_posix()}", "-q", "--tb=no"]
        else:
            bt_tmp_dir = Path(tempfile.mkdtemp(prefix="nk_qbm_bt_"))
            cmd = [sys.executable, "-B", "-u", "-m", "pytest", *pytest_targets, "-p", "no:cacheprovider", f"--basetemp={bt_tmp_dir.as_posix()}", "-q", "--tb=no"]
        t0 = time.perf_counter()
        proc = sub_mod.run(cmd, cwd=str(run_cwd), env=env, stdin=getattr(sub_mod, "DEVNULL", subprocess.DEVNULL), creationflags=win32_detached_flags(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300 if with_coverage else 240, shell=False)
        duration_s = round(time.perf_counter() - t0, 2)
        if with_coverage:
            cov_metrics = _facade_attr("_extract_coverage_totals", _extract_coverage_totals)(cov_json)
    finally:
        for tmp_d in (cov_tmp_dir, bt_tmp_dir):
            if tmp_d is not None:
                safe_rmtree(tmp_d)
    return parse_pytest_summary(proc.stdout or "", proc.stderr or ""), cov_metrics, duration_s, int(proc.returncode)


def _run_qbm_pass(
    mirror_dir: Optional[Path], run_cwd: Path, pytest_targets: List[str],
    env: Dict[str, str], with_coverage: bool, can_par: bool, sub_mod: Any,
) -> Tuple[Dict[str, Any], Dict[str, float], float, int]:
    """Esegue una passata pytest su mirror parallelo o fallback single-process."""
    pass_env = dict(env)
    par_out = _run_qbm_parallel_nvme(mirror_dir, pass_env, with_coverage) if (can_par and mirror_dir is not None) else None
    if par_out is not None:
        return par_out
    return _run_qbm_single_nvme(run_cwd, pytest_targets, pass_env, with_coverage, sub_mod)


def _invoke_skills_counter(
    ws_root: Path, deleted_rel: set[str], stg_dir: Optional[Path], include_staging: bool
) -> int:
    skills_fn = _facade_attr("_count_live_skills_overlay", _count_live_skills_overlay)
    try:
        params = inspect.signature(skills_fn).parameters
        accepts_inc = "include_staging" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        accepts_inc = False
    eff_stg = stg_dir if include_staging else None
    if accepts_inc:
        return int(skills_fn(ws_root, deleted_rel, stg_dir=eff_stg, include_staging=include_staging))
    return int(skills_fn(ws_root, deleted_rel, stg_dir=eff_stg))


def _strip_mirror_staging_for_prod(mirror_dir: Optional[Path]) -> None:
    """Rimuove artefatti .staging nel mirror NVMe per misurazione produzione pura."""
    if mirror_dir is None:
        return
    mir_stg = mirror_dir / ".staging"
    if mir_stg.exists():
        safe_rmtree(mir_stg)
        mir_stg.mkdir(exist_ok=True)
        (mir_stg / ".gitkeep").write_text("", encoding="utf-8")


def _resolve_qbm_ws_and_stg(
    workspace_root: Optional[Path], lane_id: Optional[str], staging_dir: Optional[Path], include_staging: bool
) -> Tuple[Path, Optional[Path], Optional[str], set[str]]:
    if workspace_root is None:
        s_dir = Path(_facade_attr("_scripts_dir", _scripts_dir)).resolve()
        ws_root = s_dir.parent.parent if s_dir.parent.name == ".staging" else s_dir.parent
    else:
        ws_root = Path(workspace_root).resolve()
    if not include_staging:
        return ws_root, None, None, set()
    stg_dir, norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=staging_dir)
    return ws_root, stg_dir, norm_lane, _load_deleted_rel(stg_dir / ".deleted_files.json")


def _read_existing_pytest_duration(
    ws_root: Path, stg_dir: Optional[Path], include_staging: bool
) -> Optional[float]:
    """Legge il valore pytest_duration_s esistente dal baseline senza sovrascriverlo con coverage."""
    cands = ([stg_dir / "nk_tracking" / "quality_baseline.json"] if (include_staging and stg_dir is not None) else []) + [
        ws_root / "nk_tracking" / "quality_baseline.json"
    ]
    for cand in cands:
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        metrics = data.get("metrics") if isinstance(data, dict) else None
        if isinstance(metrics, dict) and "pytest_duration_s" in metrics:
            raw = metrics["pytest_duration_s"]
            val = raw.get("value") if isinstance(raw, dict) else raw
            if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)) and float(val) >= 0.0:
                return float(val)
    return None


def _build_qbm_cache_ctx(
    ws_root: Path, stg_dir: Optional[Path], norm_lane: Optional[str], include_staging: bool,
    with_coverage: bool, overlay_tests: Dict[str, Path], skills_cnt: int, sast_cnt: Optional[int], no_cache: bool,
    *, measure_base_duration: bool = False,
) -> Tuple[str, str]:
    if no_cache:
        return "", ""
    excl = norm_lane is None and stg_dir is not None and stg_dir.name == ".staging"
    try:
        stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl) if (include_staging and stg_dir is not None) else ""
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
        repo_path_hash12(ws_root), norm_lane, stg_sha, "qbm_live_pytest",
        hash_sequence(sorted(overlay_tests.keys())), hash_sequence(args_tokens),
        profile="qbm", prod_tree_fingerprint=compute_prod_tree_fingerprint(ws_root),
    )
    return key, stg_sha


def _read_qbm_cached_metrics(
    ws_root: Path, cache_key: str, stg_sha: str, norm_lane: Optional[str], with_coverage: bool, no_cache: bool
) -> Optional[dict]:
    if no_cache or not cache_key:
        return None
    cached = read_cached_evidence(
        ws_root, cache_key, command_kind="qbm_live_pytest",
        staging_manifest_sha256=stg_sha, lane_id=norm_lane, verify_holdout=False, no_cache=no_cache,
    )
    if not isinstance(cached, dict) or cached.get("exit_code") != 0:
        return None
    metrics = cached.get("metrics")
    if not isinstance(metrics, dict) or (with_coverage and "true_branch_coverage_pct" not in metrics):
        return None
    return dict(metrics)


def _write_qbm_cached_metrics(
    ws_root: Path, cache_key: str, stg_sha: str, norm_lane: Optional[str], rc: int, result: dict, no_cache: bool
) -> None:
    if no_cache or not cache_key or rc != 0:
        return
    write_cached_evidence(
        ws_root, cache_key, {"exit_code": 0, "metrics": result}, command_kind="qbm_live_pytest",
        staging_manifest_sha256=stg_sha, lane_id=norm_lane, verify_holdout=False, no_cache=no_cache,
    )


def _resolve_effective_base_duration(
    duration_s: float, with_coverage: bool, ws_root: Path, stg_dir: Optional[Path], include_staging: bool
) -> float:
    if not with_coverage:
        return duration_s
    prev_dur = _read_existing_pytest_duration(ws_root, stg_dir, include_staging)
    return prev_dur if prev_dur is not None else duration_s


def _execute_qbm_nvme_passes(
    ws_root: Path, stg_dir: Optional[Path], norm_lane: Optional[str], include_staging: bool,
    with_coverage: bool, measure_base_duration: bool, overlay_tests: Dict[str, Path],
) -> Tuple[Dict[str, Any], Dict[str, float], float, Optional[float], int]:
    """Prepara mirror NVMe ed esegue passata pytest (piu passata base senza coverage se richiesta)."""
    env, sub_mod = _build_qbm_env(), _facade_attr("subprocess", subprocess)
    is_real_ws = not is_temp_workspace(ws_root)
    mirror_dir = (
        mirror_workspace_to_nvme(ws_root, staging_dir=stg_dir, prefix="nk_qbm_iso_", apply_overlay=include_staging, lane_id=norm_lane)
        if is_real_ws else None
    )
    if not include_staging:
        _strip_mirror_staging_for_prod(mirror_dir)
    base_pass_dur: Optional[float] = None
    try:
        run_cwd, pytest_targets = _prepare_qbm_targets(ws_root, mirror_dir, overlay_tests, env, stg_dir=stg_dir, include_staging=include_staging)
        can_par = _can_use_qbm_parallel(is_real_ws, len(overlay_tests), sub_mod)
        parsed, cov_metrics, duration_s, rc = _run_qbm_pass(mirror_dir, run_cwd, pytest_targets, env, with_coverage, can_par, sub_mod)
        if with_coverage and measure_base_duration and rc == 0:
            base_parsed, _, base_pass_dur, base_rc = _run_qbm_pass(mirror_dir, run_cwd, pytest_targets, env, False, can_par, sub_mod)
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
) -> dict:
    """Esegue pytest reale NVMe (solo produzione se include_staging=False, altrimenti overlay)."""
    ws_root, stg_dir, norm_lane, deleted_rel = _resolve_qbm_ws_and_stg(
        workspace_root, lane_id, staging_dir, include_staging
    )
    overlay_tests = _collect_overlay_tests(ws_root, deleted_rel, stg_dir=stg_dir, include_staging=include_staging)
    skills_cnt = _invoke_skills_counter(ws_root, deleted_rel, stg_dir, include_staging)
    sast_cnt = _measure_live_sast_violations(ws_root, deleted_rel, stg_dir=stg_dir, include_staging=include_staging)
    if not overlay_tests:
        return _format_qbm_live_result({}, {}, 0.0, 0, skills_cnt, sast_cnt)
    cache_key, stg_sha = _build_qbm_cache_ctx(
        ws_root, stg_dir, norm_lane, include_staging, with_coverage, overlay_tests, skills_cnt, sast_cnt, no_cache,
        measure_base_duration=measure_base_duration,
    )
    if (cached_metrics := _read_qbm_cached_metrics(ws_root, cache_key, stg_sha, norm_lane, with_coverage, no_cache)) is not None:
        return cached_metrics
    parsed, cov_metrics, duration_s, base_pass_dur, rc = _execute_qbm_nvme_passes(
        ws_root, stg_dir, norm_lane, include_staging, with_coverage, measure_base_duration, overlay_tests,
    )
    base_dur_s = (
        base_pass_dur
        if base_pass_dur is not None
        else _resolve_effective_base_duration(duration_s, with_coverage, ws_root, stg_dir, include_staging)
    )
    result = _format_qbm_live_result(
        parsed, cov_metrics, base_dur_s, rc, skills_cnt, sast_cnt,
        cov_duration_s=duration_s if with_coverage else None,
    )
    _write_qbm_cached_metrics(ws_root, cache_key, stg_sha, norm_lane, rc, result, no_cache)
    return result
