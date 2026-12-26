# -*- coding: utf-8 -*-
# [ROLE]: Read-only QBM overlay collectors, SAST/coverage/JUnit probes, and evidence cache I/O.
"""Collector read-only QBM: overlay test/skill/SAST, parsing coverage/JUnit e cache evidence."""

from __future__ import annotations

import inspect
import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.isolated_test_runner import safe_rmtree
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.pytest_parallel import resolve_coverage_source
from _internal.nk_common.tas_ssot_io import (
    parse_deleted_files_manifest,
    read_cached_evidence,
    write_cached_evidence,
)
from _internal.quality_baseline_manager import _facade_attr, _scripts_dir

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
        stg_skills = (stg_dir or (ws_root / ".staging")) / ".agents" / "skills"
        if stg_skills.is_dir():
            for sk_md in stg_skills.glob("*/SKILL.md"):
                skill_dirs.add(sk_md.parent.name)
    return len(skill_dirs)


def _compute_branch_pct(totals: Dict[str, Any], n_stmt: float) -> float:
    raw_branch = totals.get("percent_branches_covered")
    if raw_branch is not None:
        return float(raw_branch)
    n_br = float(totals.get("num_branches", 0) or 0)
    if n_br > 0:
        return (float(totals.get("covered_branches", 0) or 0) / n_br) * 100.0
    return 100.0 if n_stmt > 0 else 0.0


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
    n_stmt = float(totals.get("num_statements", 0) or 0)
    raw_stmt = totals.get("percent_statements_covered")
    if raw_stmt is None:
        raw_stmt = (
            (float(totals.get("covered_lines", 0) or 0) / n_stmt) * 100.0 if n_stmt > 0 else 0.0
        )
    raw_branch = _compute_branch_pct(totals, n_stmt)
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


def _scan_dir_files(
    base_dir: Path,
    pattern: str,
    rel_base: Path,
    deleted_rel: Optional[set[str]] = None,
    prefix: str = "",
) -> Dict[str, Path]:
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
    ws_root: Path,
    deleted_rel: set[str],
    stg_dir: Optional[Path] = None,
    *,
    include_staging: bool = True,
) -> Dict[str, Path]:
    """Raccoglie i file test_*.py attivi in overlay staging/lane > produzione."""
    eff_stg = (stg_dir or (ws_root / ".staging")) if include_staging else None
    tests_rel = resolve_project_layout(ws_root, staging_dir=eff_stg)["python_tests_dir"]
    if tests_rel is None:
        return {}
    overlay_tests = _scan_dir_files(
        ws_root / tests_rel, "test_*.py", ws_root / tests_rel, deleted_rel, prefix=f"{tests_rel}/"
    )
    if include_staging and eff_stg is not None:
        stg_tests = eff_stg / tests_rel
        overlay_tests.update(_scan_dir_files(stg_tests, "test_*.py", stg_tests))
    return overlay_tests


def _resolve_sast_py_source(ws_root: Path, eff_stg: Optional[Path]) -> str:
    """Risolve la directory sorgente Python per la scansione SAST live (scripts o external app)."""
    if (ws_root / "scripts").is_dir() or (eff_stg is not None and (eff_stg / "scripts").is_dir()):
        return "scripts"
    return resolve_coverage_source(ws_root)


def _collect_overlay_py_scripts(
    ws_root: Path, eff_stg: Optional[Path], deleted_rel: set[str]
) -> Dict[str, Path]:
    """Raccoglie i file Python attivi nella sorgente risolta combinando produzione ed eventuale
    staging/lane.
    """
    src_rel = _resolve_sast_py_source(ws_root, eff_stg)
    py_map = _scan_dir_files(ws_root / src_rel, "*.py", ws_root, deleted_rel)
    if eff_stg is not None:
        py_map.update(_scan_dir_files(eff_stg / src_rel, "*.py", eff_stg))
    return py_map


def _measure_live_sast_violations(
    ws_root: Path,
    deleted_rel: set[str],
    stg_dir: Optional[Path] = None,
    *,
    include_staging: bool = True,
) -> Optional[int]:
    """
    Conta in sola lettura le violazioni SAST live nei file Python attivi (scripts o app esterna).
    """
    eff_stg = (stg_dir or (ws_root / ".staging")) if include_staging else None
    src_rel = _resolve_sast_py_source(ws_root, eff_stg)
    if not (ws_root / src_rel).is_dir() and not (
        eff_stg is not None and (eff_stg / src_rel).is_dir()
    ):
        return None
    py_map = _collect_overlay_py_scripts(ws_root, eff_stg, deleted_rel)
    if src_rel != "scripts" and not py_map:
        return None
    try:
        from ast_guard_validator import ASTGuardValidator as _agv
    except ImportError:
        try:
            from scripts.ast_guard_validator import (  # type: ignore[no-redef]
                ASTGuardValidator as _agv,
            )
        except ImportError:
            return 1
    sast_cnt = 0
    for pf in py_map.values():
        try:
            sast_cnt += len(
                _agv.check_sast_constructs(
                    pf.read_text(encoding="utf-8-sig", errors="replace"), target_file=pf.as_posix()
                )
            )
        except OSError:
            sast_cnt += 1
    return sast_cnt


def _read_verified_signed_report(
    report_path: Optional[Path],
    domain: str,
    ws_root: Path,
    stg_dir: Optional[Path],
    include_staging: bool,
    norm_lane: Optional[str],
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
            stg_sha = compute_staging_manifest_sha256(
                stg_dir, exclude_lanes=(norm_lane is None and stg_dir.name == ".staging")
            )
        except (OSError, ValueError):
            return None
    ok, _ = verify_report_payload(domain, data, ws_root, stg_sha)
    return data if (ok and isinstance(data, dict)) else None


def _measure_live_monkeypatch_density(overlay_tests: Dict[str, Path]) -> Optional[float]:
    """Calcola la monkeypatch_density live sui file test_*.py attivi in overlay."""
    if not overlay_tests:
        return None
    try:
        from _internal.rsi_convergence_engine.blind_verifier_panel import (
            measure_monkeypatch_density_for_files,
        )

        res = measure_monkeypatch_density_for_files(sorted(overlay_tests.values()))
        return float(res["monkeypatch_density"]) if int(res.get("total_tests", 0)) > 0 else None
    except (ImportError, OSError, ValueError):
        return None


def _build_qbm_env(base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """Costruisce l'ambiente base UTF-8 con plugin autoload disabilitato e parallelismo NVMe."""
    env = dict(base_env) if base_env is not None else os.environ.copy()
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"})
    env.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    env.setdefault("NK_PYTEST_WORKERS", str(min(12, max(2, os.cpu_count() or 4))))
    for cov_env_k in (
        "COV_CORE_SOURCE",
        "COV_CORE_CONFIG",
        "COV_CORE_DATAFILE",
        "COVERAGE_PROCESS_START",
    ):
        env.pop(cov_env_k, None)
    return env


def _extract_junit_wall_s(junit_xml: Path, fallback_s: float) -> float:
    """Estrae il wall-time parallelo reale dal tag root JUnit separandolo dal combine coverage."""
    try:
        head = (
            junit_xml.read_text(encoding="utf-8-sig", errors="ignore")[:512]
            if junit_xml.is_file()
            else ""
        )
    except OSError:
        head = ""
    if (match := _TESTSUITES_TIME_RE.search(head)) is not None and (
        val := float(match.group(1))
    ) > 0.0:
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
    eff_stg = (stg_dir or (ws_root / ".staging")) if include_staging else None
    eff_tests_rel = (
        resolve_project_layout(ws_root, staging_dir=eff_stg)["python_tests_dir"] or "tests"
    )
    if mirror_dir is not None:
        be_mir = mirror_dir / "backend"
        env["PYTHONPATH"] = os.pathsep.join(
            [str(be_mir), str(mirror_dir)] if be_mir.is_dir() else [str(mirror_dir)]
        )
        return mirror_dir, [str(mirror_dir / eff_tests_rel)]
    be_ws = [str(ws_root / "backend")] if (ws_root / "backend").is_dir() else []
    if not include_staging or eff_stg is None:
        _assign_qbm_pythonpath(be_ws + [str(ws_root)], env)
        return ws_root, [str(ws_root / eff_tests_rel)]
    be_stg = [str(eff_stg / "backend")] if (eff_stg / "backend").is_dir() else []
    _assign_qbm_pythonpath(
        ([str(eff_stg)] if eff_stg.is_dir() else []) + be_stg + be_ws + [str(ws_root)], env
    )
    tgts = (
        [str(overlay_tests[k]) for k in sorted(overlay_tests)]
        if (eff_stg / eff_tests_rel).is_dir()
        else [str(ws_root / eff_tests_rel)]
    )
    return ws_root, tgts


def _compute_qbm_counts(
    parsed: Dict[str, Any], rc: int
) -> Tuple[int, int, int, int, int, int, float]:
    """Calcola (passed, failed, skipped, xfailed, deselected, total, pass_rate) includendo
    xfailed/deselected.
    """
    passed, raw_skipped, xfailed = (
        int(parsed.get("passed", 0)),
        int(parsed.get("skipped", 0)),
        int(parsed.get("xfailed", 0)),
    )
    deselected = int(parsed.get("deselected", 0))
    skipped = int(parsed.get("tests_skipped", raw_skipped + xfailed))
    if "tests_skipped" in parsed and "skipped" in parsed and "xfailed" in parsed:
        skipped = max(skipped, raw_skipped + xfailed)
    failed = int(parsed.get("failed", 0)) + int(parsed.get("errors", 0))
    failed = 1 if (rc != 0 and failed == 0) else failed
    total = passed + failed + skipped + deselected
    return (
        passed,
        failed,
        skipped,
        xfailed,
        deselected,
        total,
        (round((passed / total) * 100.0, 2) if total > 0 else 0.0),
    )


def _invoke_skills_counter(
    ws_root: Path, deleted_rel: set[str], stg_dir: Optional[Path], include_staging: bool
) -> int:
    skills_fn = _facade_attr("_count_live_skills_overlay", _count_live_skills_overlay)
    try:
        params = inspect.signature(skills_fn).parameters
        accepts_inc = "include_staging" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts_inc = False
    eff_stg = stg_dir if include_staging else None
    if accepts_inc:
        return int(
            skills_fn(ws_root, deleted_rel, stg_dir=eff_stg, include_staging=include_staging)
        )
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
    workspace_root: Optional[Path],
    lane_id: Optional[str],
    staging_dir: Optional[Path],
    include_staging: bool,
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


def _read_qbm_cached_metrics(
    ws_root: Path,
    cache_key: str,
    stg_sha: str,
    norm_lane: Optional[str],
    with_coverage: bool,
    no_cache: bool,
) -> Optional[dict]:
    if no_cache or not cache_key:
        return None
    cached = read_cached_evidence(
        ws_root,
        cache_key,
        command_kind="qbm_live_pytest",
        staging_manifest_sha256=stg_sha,
        lane_id=norm_lane,
        verify_holdout=False,
        no_cache=no_cache,
    )
    if not isinstance(cached, dict) or cached.get("exit_code") != 0:
        return None
    metrics = cached.get("metrics")
    if not isinstance(metrics, dict) or (
        with_coverage and "true_branch_coverage_pct" not in metrics
    ):
        return None
    return dict(metrics)


def _write_qbm_cached_metrics(
    ws_root: Path,
    cache_key: str,
    stg_sha: str,
    norm_lane: Optional[str],
    rc: int,
    result: dict,
    no_cache: bool,
) -> None:
    if no_cache or not cache_key or rc != 0:
        return
    write_cached_evidence(
        ws_root,
        cache_key,
        {"exit_code": 0, "metrics": result},
        command_kind="qbm_live_pytest",
        staging_manifest_sha256=stg_sha,
        lane_id=norm_lane,
        verify_holdout=False,
        no_cache=no_cache,
    )


def _extract_dast_cov_metrics(
    pt: Dict[str, Any], cov_json: Optional[Path], with_coverage: bool
) -> Optional[Dict[str, float]]:
    if not with_coverage:
        return {}
    cov_m = (
        _facade_attr("_extract_coverage_totals", _extract_coverage_totals)(Path(cov_json))
        if cov_json is not None
        else {}
    )
    if not cov_m:
        cov_m = {
            k: round(float(pt[k]), 2)
            for k in ("statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct")
            if isinstance(pt.get(k), (int, float)) and not isinstance(pt.get(k), bool)
        }
    return cov_m if "true_branch_coverage_pct" in cov_m else None


def _extract_valid_reusable_pt(dast_data: Optional[dict]) -> Optional[Dict[str, Any]]:
    if (
        dast_data is None
        or dast_data.get("passed") is not True
        or dast_data.get("is_dry_run")
        or dast_data.get("dry_run")
    ):
        return None
    pt = dast_data.get("pytest")
    if not isinstance(pt, dict) or pt.get("executed") is not True or pt.get("passed") is not True:
        return None
    if (
        int(pt.get("tests_failed", 0)) != 0
        or int(pt.get("tests_skipped", 0)) != 0
        or int(pt.get("tests_deselected", 0)) != 0
    ):
        return None
    return pt


def _resolve_live_sast_cnt(
    ws_root: Path,
    deleted_rel: set[str],
    stg_dir: Optional[Path],
    include_staging: bool,
    norm_lane: Optional[str],
    sast_report: Optional[Path],
    *,
    read_report_fn: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
) -> Optional[int]:
    if sast_report is not None:
        sast_data = (read_report_fn or _read_verified_signed_report)(
            sast_report, "sast", ws_root, stg_dir, include_staging, norm_lane
        )
        if sast_data is not None and sast_data.get("passed") is True:
            return int(sast_data.get("sast_critical", 0))
    return _measure_live_sast_violations(
        ws_root, deleted_rel, stg_dir=stg_dir, include_staging=include_staging
    )


__all__ = [
    "_TESTSUITES_TIME_RE",
    "_assign_qbm_pythonpath",
    "_build_qbm_env",
    "_collect_overlay_py_scripts",
    "_collect_overlay_tests",
    "_compute_branch_pct",
    "_compute_qbm_counts",
    "_count_live_skills_overlay",
    "_extract_coverage_totals",
    "_extract_dast_cov_metrics",
    "_extract_junit_wall_s",
    "_extract_valid_reusable_pt",
    "_invoke_skills_counter",
    "_load_deleted_rel",
    "_measure_live_monkeypatch_density",
    "_measure_live_sast_violations",
    "_prepare_qbm_targets",
    "_read_qbm_cached_metrics",
    "_read_verified_signed_report",
    "_resolve_live_sast_cnt",
    "_resolve_qbm_ws_and_stg",
    "_resolve_sast_py_source",
    "_scan_dir_files",
    "_strip_mirror_staging_for_prod",
    "_write_qbm_cached_metrics",
]
