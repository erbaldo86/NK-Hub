# -*- coding: utf-8 -*-
"""Misurazione metriche Pytest reali (parser SSOT tas_ssot_io) e copertura branch NVMe."""

from __future__ import annotations

import inspect
import json
import math
import os  # noqa: F401 - preservato per compatibilita export facciata
import re
import shutil  # noqa: F401 - preservato per compatibilita export facciata
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.io import compute_staging_manifest_sha256
from _internal.nk_common.isolated_test_runner import (
    _kill_detached_tree, is_temp_workspace, mirror_workspace_to_nvme, safe_rmtree, win32_detached_flags,
)
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.pytest_parallel import resolve_coverage_source, run_parallel_pytest_shards, should_use_parallel_shards
from _internal.nk_common.tas_ssot_io import (
    build_evidence_cache_key, compute_prod_tree_fingerprint, hash_sequence,
    parse_deleted_files_manifest, parse_pytest_summary, read_cached_evidence, write_cached_evidence,
)
from _internal.quality_baseline_manager import _facade_attr, _scripts_dir

_TESTSUITES_TIME_RE = re.compile(r'<testsuites\b[^>]*\btime="([0-9]+(?:\.[0-9]+)?)"')
_ORIG_SUBPROCESS_RUN = subprocess.run


def _count_live_skills_overlay(
    ws_root: Path, deleted_rel: set[str], stg_dir: Optional[Path] = None, *, include_staging: bool = True,
) -> int:
    """Conta le skill canoniche con SKILL.md applicando overlay .staging/lane e tombstone."""
    skill_dirs: set[str] = set()
    prod_skills = ws_root / ".agents" / "skills"
    if prod_skills.is_dir():
        for sk_md in prod_skills.glob("*/SKILL.md"):
            if f".agents/skills/{sk_md.parent.name}/SKILL.md" not in deleted_rel:
                skill_dirs.add(sk_md.parent.name)
    if include_staging:
        stg_skills = (stg_dir or (ws_root / ".staging")) / ".agents" / "skills"
        if stg_skills.is_dir():
            for sk_md in stg_skills.glob("*/SKILL.md"):
                skill_dirs.add(sk_md.parent.name)
    return len(skill_dirs)


def _extract_coverage_totals(cov_json: Path) -> Dict[str, float]:
    """Estrae statement, true branch e combined coverage dal report JSON di pytest-cov."""
    if not cov_json.is_file():
        return {}
    try:
        cov_data = json.loads(cov_json.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    totals = cov_data.get("totals") if isinstance(cov_data, dict) else None
    if not isinstance(totals, dict) or not totals:
        return {}
    raw_stmt = totals.get("percent_statements_covered")
    if raw_stmt is None:
        n_stmt = float(totals.get("num_statements", 0) or 0)
        raw_stmt = (float(totals.get("covered_lines", 0) or 0) / n_stmt) * 100.0 if n_stmt > 0 else 0.0
    raw_branch = totals.get("percent_branches_covered")
    if raw_branch is None:
        n_br = float(totals.get("num_branches", 0) or 0)
        raw_branch = (float(totals.get("covered_branches", 0) or 0) / n_br) * 100.0 if n_br > 0 else 0.0
    raw_comb = totals.get("percent_covered")
    return {
        "statement_coverage_pct": round(float(raw_stmt), 2),
        "true_branch_coverage_pct": round(float(raw_branch), 2),
        "combined_coverage_pct": round(float(raw_branch if raw_comb is None else raw_comb), 2),
    }


def _load_deleted_rel(del_manifest: Path) -> set[str]:
    """Carica il set normalizzato dei percorsi rimossi tramite parse_deleted_files_manifest."""
    try:
        items = parse_deleted_files_manifest(del_manifest)
    except (OSError, ValueError):
        return set()
    return {str(item).replace("\\", "/").lstrip("/") for item in items if str(item).strip()}


def _scan_dir_files(base_dir: Path, pattern: str, rel_base: Path, deleted_rel: Optional[set[str]] = None, prefix: str = "") -> Dict[str, Path]:
    found: Dict[str, Path] = {}
    if not base_dir.is_dir():
        return found
    for pf in sorted(base_dir.rglob(pattern)):
        if "__pycache__" not in pf.parts:
            rel_k = pf.relative_to(rel_base).as_posix()
            if deleted_rel is None or f"{prefix}{rel_k}" not in deleted_rel:
                found[rel_k] = pf
    return found


def _collect_overlay_tests(
    ws_root: Path, deleted_rel: set[str], stg_dir: Optional[Path] = None, *, include_staging: bool = True,
) -> Dict[str, Path]:
    """Raccoglie i file test_*.py attivi in overlay staging/lane > produzione."""
    overlay_tests = _scan_dir_files(ws_root / "tests", "test_*.py", ws_root / "tests", deleted_rel, prefix="tests/")
    if include_staging:
        stg_tests = (stg_dir or (ws_root / ".staging")) / "tests"
        overlay_tests.update(_scan_dir_files(stg_tests, "test_*.py", stg_tests))
    return overlay_tests


def _collect_overlay_py_scripts(ws_root: Path, eff_stg: Optional[Path], deleted_rel: set[str]) -> Dict[str, Path]:
    """Raccoglie i file Python attivi in scripts/ combinando produzione ed eventuale staging/lane."""
    py_map = _scan_dir_files(ws_root / "scripts", "*.py", ws_root, deleted_rel)
    if eff_stg is not None:
        py_map.update(_scan_dir_files(eff_stg / "scripts", "*.py", eff_stg))
    return py_map


def _measure_live_sast_violations(
    ws_root: Path, deleted_rel: set[str], stg_dir: Optional[Path] = None, *, include_staging: bool = True,
) -> Optional[int]:
    """Conta in sola lettura le violazioni SAST live nei file Python attivi se scripts/ esiste."""
    eff_stg = (stg_dir or (ws_root / ".staging")) if include_staging else None
    if not (ws_root / "scripts").is_dir() and not (eff_stg is not None and (eff_stg / "scripts").is_dir()):
        return None
    try:
        from ast_guard_validator import ASTGuardValidator
    except ImportError:
        try:
            from scripts.ast_guard_validator import ASTGuardValidator
        except ImportError:
            return 1
    sast_cnt = 0
    for pf in _collect_overlay_py_scripts(ws_root, eff_stg, deleted_rel).values():
        try:
            sast_cnt += len(ASTGuardValidator.check_sast_constructs(pf.read_text(encoding="utf-8-sig", errors="replace"), target_file=pf.as_posix()))
        except OSError:
            sast_cnt += 1
    return sast_cnt


def _read_verified_signed_report(
    report_path: Optional[Path], domain: str, ws_root: Path, stg_dir: Optional[Path], include_staging: bool, norm_lane: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Carica e verifica firma HMAC + staging manifest di un report per riuso single-pass."""
    if report_path is None:
        return None
    from _internal.nk_common.command_ledger import verify_report_payload
    from _internal.nk_common.io import compute_staging_manifest_sha256, is_reparse_entry

    rep_p = Path(report_path)
    if is_reparse_entry(rep_p) or not rep_p.is_file():
        return None
    try:
        data = json.loads(rep_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    stg_sha = ""
    if include_staging and stg_dir is not None and stg_dir.is_dir():
        try:
            stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=(norm_lane is None and stg_dir.name == ".staging"))
        except (OSError, ValueError):
            return None
    ok, _ = verify_report_payload(domain, data, ws_root, stg_sha)
    return data if (ok and isinstance(data, dict)) else None


def _build_qbm_env() -> Dict[str, str]:
    """Costruisce l'ambiente base UTF-8 con plugin autoload disabilitato e parallelismo NVMe."""
    env = os.environ.copy()
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"})
    env.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    env.setdefault("NK_PYTEST_WORKERS", str(min(10, max(2, os.cpu_count() or 4))))
    for cov_env_k in ("COV_CORE_SOURCE", "COV_CORE_CONFIG", "COV_CORE_DATAFILE", "COVERAGE_PROCESS_START"):
        env.pop(cov_env_k, None)
    return env


def _extract_junit_wall_s(junit_xml: Path, fallback_s: float) -> float:
    """Estrae il wall-time parallelo reale dal tag root JUnit separandolo dal combine coverage."""
    try:
        head = junit_xml.read_text(encoding="utf-8-sig", errors="ignore")[:512] if junit_xml.is_file() else ""
    except OSError:
        head = ""
    if (match := _TESTSUITES_TIME_RE.search(head)) is not None and (val := float(match.group(1))) > 0.0:
        return round(val, 2)
    return round(float(fallback_s), 2)


def _assign_qbm_pythonpath(base_paths: List[str], env: Dict[str, str]) -> None:
    if existing_pp := env.get("PYTHONPATH", ""):
        base_paths.append(existing_pp)
    env["PYTHONPATH"] = os.pathsep.join(base_paths)


def _prepare_qbm_targets(
    ws_root: Path, mirror_dir: Optional[Path], overlay_tests: Dict[str, Path],
    env: Dict[str, str], stg_dir: Optional[Path] = None, *, include_staging: bool = True,
) -> Tuple[Path, List[str]]:
    """Configura PYTHONPATH e target pytest per mirror NVMe o workspace temporaneo."""
    if mirror_dir is not None:
        env["PYTHONPATH"] = str(mirror_dir)
        return mirror_dir, [str(mirror_dir / "tests")]
    if not include_staging:
        _assign_qbm_pythonpath([str(ws_root)], env)
        return ws_root, [str(ws_root / "tests")]
    eff_stg = stg_dir or (ws_root / ".staging")
    _assign_qbm_pythonpath(([str(eff_stg)] if eff_stg.is_dir() else []) + [str(ws_root)], env)
    tgts = [str(overlay_tests[k]) for k in sorted(overlay_tests)] if (eff_stg / "tests").is_dir() else [str(ws_root / "tests")]
    return ws_root, tgts


def _compute_qbm_counts(parsed: Dict[str, Any], rc: int) -> Tuple[int, int, int, int, int, int, float]:
    """Calcola (passed, failed, skipped, xfailed, deselected, total, pass_rate) includendo xfailed/deselected."""
    passed, raw_skipped, xfailed = int(parsed.get("passed", 0)), int(parsed.get("skipped", 0)), int(parsed.get("xfailed", 0))
    deselected = int(parsed.get("deselected", 0))
    skipped = int(parsed.get("tests_skipped", raw_skipped + xfailed))
    if "tests_skipped" in parsed and "skipped" in parsed and "xfailed" in parsed:
        skipped = max(skipped, raw_skipped + xfailed)
    failed = int(parsed.get("failed", 0)) + int(parsed.get("errors", 0))
    failed = 1 if (rc != 0 and failed == 0) else failed
    total = passed + failed + skipped + deselected
    return passed, failed, skipped, xfailed, deselected, total, (round((passed / total) * 100.0, 2) if total > 0 else 0.0)


def _format_qbm_live_result(
    parsed: Dict[str, Any], cov_metrics: Dict[str, float], duration_s: float, rc: int,
    skills_cnt: int, sast_cnt: Optional[int], *, cov_duration_s: Optional[float] = None,
) -> Dict[str, Any]:
    """Compone il dizionario metriche Schema v2 dal riepilogo pytest e coverage."""
    passed, failed, skipped, xfailed, deselected, total, pass_rate = _compute_qbm_counts(parsed, rc)
    result: Dict[str, Any] = {
        "total_golden_tests": total, "unit_tests_total": total, "unit_tests_passed": passed,
        "unit_tests_pass_pct": pass_rate, "pass_rate_pct": pass_rate,
        "failed_tests": failed, "tests_skipped": skipped, "pytest_duration_s": duration_s,
    }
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
    if cov_metrics:
        result.update(cov_metrics)
    return result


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
            cmd = [sys.executable, "-B", "-u", "-m", "pytest", *pytest_targets, "-p", "no:cacheprovider", *cov_plugin_args, f"--cov={resolve_coverage_source(run_cwd)}", "--cov-branch", f"--cov-report=json:{cov_json.as_posix()}", f"--basetemp={cov_basetemp.as_posix()}", "-q", "--tb=no"]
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
    if can_par and mirror_dir is not None and (par_out := _run_qbm_parallel_nvme(mirror_dir, pass_env, with_coverage)) is not None:
        return par_out
    return _run_qbm_single_nvme(run_cwd, pytest_targets, pass_env, with_coverage, sub_mod)


def _invoke_skills_counter(ws_root: Path, deleted_rel: set[str], stg_dir: Optional[Path], include_staging: bool) -> int:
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
    workspace_root: Optional[Path], lane_id: Optional[str], staging_dir: Optional[Path], include_staging: bool,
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


def _read_existing_pytest_duration(ws_root: Path, stg_dir: Optional[Path], include_staging: bool) -> Optional[float]:
    """Legge il valore pytest_duration_s esistente dal baseline senza sovrascriverlo con coverage."""
    cands = ([stg_dir / "nk_tracking" / "quality_baseline.json"] if (include_staging and stg_dir is not None) else []) + [ws_root / "nk_tracking" / "quality_baseline.json"]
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
    args_tokens = [f"cov={bool(with_coverage)}", f"base_dur={bool(measure_base_duration)}", f"stg={bool(include_staging)}", f"skills={skills_cnt}", f"sast={sast_cnt}"]
    key = build_evidence_cache_key(
        repo_path_hash12(ws_root), norm_lane, stg_sha, "qbm_live_pytest",
        hash_sequence(sorted(overlay_tests.keys())), hash_sequence(args_tokens),
        profile="qbm", prod_tree_fingerprint=compute_prod_tree_fingerprint(ws_root),
    )
    return key, stg_sha


def _read_qbm_cached_metrics(
    ws_root: Path, cache_key: str, stg_sha: str, norm_lane: Optional[str], with_coverage: bool, no_cache: bool,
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
    ws_root: Path, cache_key: str, stg_sha: str, norm_lane: Optional[str], rc: int, result: dict, no_cache: bool,
) -> None:
    if no_cache or not cache_key or rc != 0:
        return
    write_cached_evidence(
        ws_root, cache_key, {"exit_code": 0, "metrics": result}, command_kind="qbm_live_pytest",
        staging_manifest_sha256=stg_sha, lane_id=norm_lane, verify_holdout=False, no_cache=no_cache,
    )


def _resolve_effective_base_duration(
    duration_s: float, with_coverage: bool, ws_root: Path, stg_dir: Optional[Path], include_staging: bool,
) -> float:
    if not with_coverage:
        return duration_s
    prev_dur = _read_existing_pytest_duration(ws_root, stg_dir, include_staging)
    return prev_dur if prev_dur is not None else duration_s


def _extract_dast_cov_metrics(pt: Dict[str, Any], cov_json: Optional[Path], with_coverage: bool) -> Optional[Dict[str, float]]:
    if not with_coverage:
        return {}
    cov_m = _facade_attr("_extract_coverage_totals", _extract_coverage_totals)(Path(cov_json)) if cov_json is not None else {}
    if not cov_m:
        cov_m = {
            k: round(float(pt[k]), 2)
            for k in ("statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct")
            if isinstance(pt.get(k), (int, float)) and not isinstance(pt.get(k), bool)
        }
    return cov_m if "true_branch_coverage_pct" in cov_m else None


def _extract_valid_reusable_pt(dast_data: Optional[dict]) -> Optional[Dict[str, Any]]:
    if dast_data is None or dast_data.get("passed") is not True or dast_data.get("is_dry_run") or dast_data.get("dry_run"):
        return None
    pt = dast_data.get("pytest")
    if not isinstance(pt, dict) or pt.get("executed") is not True or pt.get("passed") is not True:
        return None
    if int(pt.get("tests_failed", 0)) != 0 or int(pt.get("tests_skipped", 0)) != 0 or int(pt.get("tests_deselected", 0)) != 0:
        return None
    return pt


def _try_reuse_dast_single_pass(
    ws_root: Path, stg_dir: Optional[Path], norm_lane: Optional[str], include_staging: bool,
    with_coverage: bool, measure_base_duration: bool, from_dast_report: Optional[Path],
    cov_json: Optional[Path], skills_cnt: int, sast_cnt: Optional[int],
) -> Optional[dict]:
    """Riusa i risultati DAST/coverage firmati HMAC saltando il doppio mirror/pytest se 0 deselected."""
    if measure_base_duration or from_dast_report is None:
        return None
    dast_data = _read_verified_signed_report(from_dast_report, "dast", ws_root, stg_dir, include_staging, norm_lane)
    if (pt := _extract_valid_reusable_pt(dast_data)) is None:
        return None
    if (cov_metrics := _extract_dast_cov_metrics(pt, cov_json, with_coverage)) is None:
        return None
    parsed = {"passed": int(pt.get("tests_passed", 0)), "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    dur_s = round(float(pt.get("duration_s", 0.0) or 0.0), 2)
    base_dur_s = _resolve_effective_base_duration(dur_s, with_coverage, ws_root, stg_dir, include_staging)
    return _format_qbm_live_result(parsed, cov_metrics, base_dur_s, 0, skills_cnt, sast_cnt, cov_duration_s=dur_s if with_coverage else None)


def _resolve_live_sast_cnt(
    ws_root: Path, deleted_rel: set[str], stg_dir: Optional[Path], include_staging: bool,
    norm_lane: Optional[str], sast_report: Optional[Path],
) -> Optional[int]:
    if sast_report is not None:
        sast_data = _read_verified_signed_report(sast_report, "sast", ws_root, stg_dir, include_staging, norm_lane)
        if sast_data is not None and sast_data.get("passed") is True:
            return int(sast_data.get("sast_critical", 0))
    return _measure_live_sast_violations(ws_root, deleted_rel, stg_dir=stg_dir, include_staging=include_staging)


def _execute_qbm_nvme_passes(
    ws_root: Path, stg_dir: Optional[Path], norm_lane: Optional[str], include_staging: bool,
    with_coverage: bool, measure_base_duration: bool, overlay_tests: Dict[str, Path],
) -> Tuple[Dict[str, Any], Dict[str, float], float, Optional[float], int]:
    """Prepara mirror NVMe ed esegue passata pytest (piu passata base senza coverage se richiesta)."""
    env, sub_mod = _build_qbm_env(), _facade_attr("subprocess", subprocess)
    is_real_ws = not is_temp_workspace(ws_root)
    mirror_dir = mirror_workspace_to_nvme(ws_root, staging_dir=stg_dir, prefix="nk_qbm_iso_", apply_overlay=include_staging, lane_id=norm_lane) if is_real_ws else None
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
    workspace_root: Optional[Path] = None, with_coverage: bool = False, *,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, include_staging: bool = True,
    no_cache: bool = False, measure_base_duration: bool = False,
    from_dast_report: Optional[Path] = None, cov_json: Optional[Path] = None, sast_report: Optional[Path] = None,
) -> dict:
    """Esegue pytest reale NVMe o riusa report DAST/cov firmati HMAC in single-pass."""
    ws_root, stg_dir, norm_lane, deleted_rel = _resolve_qbm_ws_and_stg(workspace_root, lane_id, staging_dir, include_staging)
    overlay_tests = _collect_overlay_tests(ws_root, deleted_rel, stg_dir=stg_dir, include_staging=include_staging)
    skills_cnt = _invoke_skills_counter(ws_root, deleted_rel, stg_dir, include_staging)
    sast_cnt = _resolve_live_sast_cnt(ws_root, deleted_rel, stg_dir, include_staging, norm_lane, sast_report)
    if not overlay_tests:
        return _format_qbm_live_result({}, {}, 0.0, 0, skills_cnt, sast_cnt)
    if (dast_reused := _try_reuse_dast_single_pass(
        ws_root, stg_dir, norm_lane, include_staging, with_coverage, measure_base_duration, from_dast_report, cov_json, skills_cnt, sast_cnt,
    )) is not None:
        return dast_reused
    cache_key, stg_sha = _build_qbm_cache_ctx(
        ws_root, stg_dir, norm_lane, include_staging, with_coverage, overlay_tests, skills_cnt, sast_cnt, no_cache, measure_base_duration=measure_base_duration,
    )
    if (cached_metrics := _read_qbm_cached_metrics(ws_root, cache_key, stg_sha, norm_lane, with_coverage, no_cache)) is not None:
        return cached_metrics
    parsed, cov_metrics, duration_s, base_pass_dur, rc = _execute_qbm_nvme_passes(
        ws_root, stg_dir, norm_lane, include_staging, with_coverage, measure_base_duration, overlay_tests,
    )
    base_dur_s = base_pass_dur if base_pass_dur is not None else _resolve_effective_base_duration(duration_s, with_coverage, ws_root, stg_dir, include_staging)
    result = _format_qbm_live_result(parsed, cov_metrics, base_dur_s, rc, skills_cnt, sast_cnt, cov_duration_s=duration_s if with_coverage else None)
    _write_qbm_cached_metrics(ws_root, cache_key, stg_sha, norm_lane, rc, result, no_cache)
    return result
