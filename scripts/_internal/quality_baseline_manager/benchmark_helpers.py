# -*- coding: utf-8 -*-
"""Helper di raccolta test, coverage, SAST live e formattazione per benchmark_runner."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

_TESTSUITES_TIME_RE = re.compile(r'<testsuites\b[^>]*\btime="([0-9]+(?:\.[0-9]+)?)"')


def _count_live_skills_overlay(
    ws_root: Path,
    deleted_rel: set[str],
    stg_dir: Optional[Path] = None,
    *,
    include_staging: bool = True,
) -> int:
    """Conta le skill canoniche con SKILL.md applicando overlay .staging/lane e tombstone."""
    skill_dirs: set[str] = set()
    prod_skills = ws_root / ".agents" / "skills"
    if prod_skills.is_dir():
        for sk_md in prod_skills.glob("*/SKILL.md"):
            if f".agents/skills/{sk_md.parent.name}/SKILL.md" not in deleted_rel:
                skill_dirs.add(sk_md.parent.name)
    if include_staging:
        eff_stg = stg_dir or (ws_root / ".staging")
        stg_skills = eff_stg / ".agents" / "skills"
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
        c_line = float(totals.get("covered_lines", 0) or 0)
        raw_stmt = (c_line / n_stmt) * 100.0 if n_stmt > 0 else 0.0
    raw_branch = totals.get("percent_branches_covered")
    if raw_branch is None:
        n_br = float(totals.get("num_branches", 0) or 0)
        c_br = float(totals.get("covered_branches", 0) or 0)
        raw_branch = (c_br / n_br) * 100.0 if n_br > 0 else 0.0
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


def _collect_overlay_tests(
    ws_root: Path,
    deleted_rel: set[str],
    stg_dir: Optional[Path] = None,
    *,
    include_staging: bool = True,
) -> Dict[str, Path]:
    """Raccoglie i file test_*.py attivi in overlay staging/lane > produzione."""
    prod_tests = ws_root / "tests"
    overlay_tests: Dict[str, Path] = {}
    if prod_tests.is_dir():
        for tf in sorted(prod_tests.rglob("test_*.py")):
            if "__pycache__" not in tf.parts:
                rel_k = tf.relative_to(prod_tests).as_posix()
                if f"tests/{rel_k}" not in deleted_rel:
                    overlay_tests[rel_k] = tf
    if include_staging:
        stg_tests = (stg_dir or (ws_root / ".staging")) / "tests"
        if stg_tests.is_dir():
            for tf in sorted(stg_tests.rglob("test_*.py")):
                if "__pycache__" not in tf.parts:
                    overlay_tests[tf.relative_to(stg_tests).as_posix()] = tf
    return overlay_tests


def _collect_overlay_py_scripts(
    ws_root: Path, eff_stg: Optional[Path], deleted_rel: set[str]
) -> Dict[str, Path]:
    """Raccoglie i file Python attivi in scripts/ combinando produzione ed eventuale staging/lane."""
    prod_scripts = ws_root / "scripts"
    py_map: Dict[str, Path] = {}
    if prod_scripts.is_dir():
        for pf in sorted(prod_scripts.rglob("*.py")):
            if "__pycache__" not in pf.parts:
                rel_k = pf.relative_to(ws_root).as_posix()
                if rel_k not in deleted_rel:
                    py_map[rel_k] = pf
    if eff_stg is not None:
        stg_scripts = eff_stg / "scripts"
        if stg_scripts.is_dir():
            for pf in sorted(stg_scripts.rglob("*.py")):
                if "__pycache__" not in pf.parts:
                    py_map[pf.relative_to(eff_stg).as_posix()] = pf
    return py_map


def _measure_live_sast_violations(
    ws_root: Path,
    deleted_rel: set[str],
    stg_dir: Optional[Path] = None,
    *,
    include_staging: bool = True,
) -> Optional[int]:
    """Conta in sola lettura le violazioni SAST live nei file Python attivi se scripts/ esiste."""
    eff_stg = (stg_dir or (ws_root / ".staging")) if include_staging else None
    has_stg_scripts = eff_stg is not None and (eff_stg / "scripts").is_dir()
    if not (ws_root / "scripts").is_dir() and not has_stg_scripts:
        return None
    try:
        from ast_guard_validator import ASTGuardValidator
    except ImportError:
        try:
            from scripts.ast_guard_validator import ASTGuardValidator
        except ImportError:
            return 1
    py_map = _collect_overlay_py_scripts(ws_root, eff_stg, deleted_rel)
    sast_cnt = 0
    for pf in py_map.values():
        try:
            txt = pf.read_text(encoding="utf-8-sig", errors="replace")
            sast_cnt += len(ASTGuardValidator.check_sast_constructs(txt, target_file=pf.as_posix()))
        except OSError:
            sast_cnt += 1
    return sast_cnt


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
    ws_root: Path,
    mirror_dir: Optional[Path],
    overlay_tests: Dict[str, Path],
    env: Dict[str, str],
    stg_dir: Optional[Path] = None,
    *,
    include_staging: bool = True,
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
    stg_tests_dir = eff_stg / "tests"
    tgts = [str(overlay_tests[k]) for k in sorted(overlay_tests)] if stg_tests_dir.is_dir() else [str(ws_root / "tests")]
    return ws_root, tgts


def _compute_qbm_counts(parsed: Dict[str, Any], rc: int) -> Tuple[int, int, int, int, int, int, float]:
    """Calcola (passed, failed, skipped, xfailed, deselected, total, pass_rate) includendo xfailed/deselected."""
    passed = int(parsed.get("passed", 0))
    raw_skipped, xfailed = int(parsed.get("skipped", 0)), int(parsed.get("xfailed", 0))
    deselected = int(parsed.get("deselected", 0))
    skipped = int(parsed.get("tests_skipped", raw_skipped + xfailed))
    if "tests_skipped" in parsed and "skipped" in parsed and "xfailed" in parsed:
        skipped = max(skipped, raw_skipped + xfailed)
    failed = int(parsed.get("failed", 0)) + int(parsed.get("errors", 0))
    failed = 1 if (rc != 0 and failed == 0) else failed
    total = passed + failed + skipped + deselected
    pass_rate = round((passed / total) * 100.0, 2) if total > 0 else 0.0
    return passed, failed, skipped, xfailed, deselected, total, pass_rate


def _format_qbm_live_result(
    parsed: Dict[str, Any], cov_metrics: Dict[str, float], duration_s: float, rc: int, skills_cnt: int, sast_cnt: Optional[int],
    *, cov_duration_s: Optional[float] = None,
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
