# -*- coding: utf-8 -*-
"""Helper puri per raccolta target AST/TIA, metriche pytest e valutazione baseline Re-Gate."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.lane_paths import is_lane_container_entry
from _internal.nk_common.paths import strip_rel_dot_prefix
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

_COV_KEYS: Tuple[str, str, str] = (
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "combined_coverage_pct",
)


def _collect_staged_audit_targets(mirror_dir: Path, staging_dir: Path) -> List[Tuple[Path, Path]]:
    if not staging_dir.is_dir() or is_reparse_entry(staging_dir):
        return []
    excl_lanes = staging_dir.name == ".staging"
    targets: List[Tuple[Path, Path]] = []
    for py_f in sorted(staging_dir.rglob("*.py")):
        if "__pycache__" in py_f.parts or is_reparse_entry(py_f):
            continue
        rel_py = py_f.relative_to(staging_dir)
        if excl_lanes and is_lane_container_entry(rel_py.parts):
            continue
        if (mir_py := mirror_dir / rel_py).is_file() and not is_reparse_entry(mir_py):
            targets.append((mir_py, rel_py))
    return targets


def _collect_audit_targets(mirror_dir: Path, staging_dir: Optional[Path] = None) -> List[Tuple[Path, Path]]:
    if staging_dir is not None:
        return _collect_staged_audit_targets(mirror_dir, staging_dir)
    scripts_dir = mirror_dir / "scripts"
    if not scripts_dir.is_dir():
        return []
    return [
        (py_f, py_f.relative_to(mirror_dir))
        for py_f in sorted(scripts_dir.rglob("*.py"))
        if "__pycache__" not in py_f.parts
    ]


def _resolve_audit_old_code(
    res_prod: Optional[Path],
    res_stg: Optional[Path],
    rel_py: Path,
    new_code: str,
) -> str:
    if res_prod is not None:
        prod_py = res_prod / rel_py
        if prod_py.is_file():
            return prod_py.read_text(encoding="utf-8-sig", errors="replace")
        if res_stg is not None and (res_stg / rel_py).is_file():
            return ""
    return new_code


def _record_audit_report(rep: Any, mir_py: Path, violations: List[str]) -> int:
    m_rep = getattr(rep, "metrics", None)
    sast_add = int(m_rep.get("sast_violations_count", 0) or 0) if isinstance(m_rep, dict) else 0
    if not rep.is_valid:
        violations.extend(f"{mir_py.name}: {v.message}" for v in rep.violations[:3])
    return sast_add


def _extract_aux_test_counts(src: Dict[str, Any]) -> Tuple[int, int]:
    return int(src.get("xfailed", 0) or 0), int(src.get("deselected", 0) or 0)


def _extract_pytest_metrics(py_res: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae i contatori reali top-level (con fallback metrics) inclusi xfailed e deselected."""
    src = py_res.get("metrics") if isinstance(py_res.get("metrics"), dict) else py_res
    passed = int(src.get("passed", 0) or 0)
    failed = int(src.get("failed", 0) or 0) + int(src.get("errors", 0) or 0)
    skipped = int(src.get("skipped", 0) or 0)
    xfailed, deselected = _extract_aux_test_counts(src)
    duration_s = float(src.get("duration_s", py_res.get("duration_s", 0.0)) or 0.0)
    cov = py_res.get("coverage") if isinstance(py_res.get("coverage"), dict) else src.get("coverage")
    return {
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "xfailed": xfailed,
        "deselected": deselected,
        "total": passed + failed + skipped,
        "duration_s": duration_s,
        "coverage": cov if isinstance(cov, dict) else None,
    }


def _build_regate_metrics_dict(pm: Dict[str, Any], pytest_ok: bool, sast_crit: int) -> Dict[str, Any]:
    tot = int(pm["total"])
    pass_pct = (100.0 * int(pm["passed"]) / tot) if (tot > 0 and pytest_ok) else (0.0 if not pytest_ok else 100.0)
    return {
        "total_golden_tests": tot,
        "unit_tests_total": tot,
        "unit_tests_passed": int(pm["passed"]),
        "unit_tests_pass_pct": pass_pct,
        "pass_rate_pct": pass_pct,
        "failed_tests": int(pm["failed"]),
        "tests_skipped": int(pm["skipped"]),
        "pytest_duration_s": float(pm["duration_s"]),
        "sast_critical_violations": int(sast_crit),
    }


def _has_complete_coverage(cov: Any) -> bool:
    return isinstance(cov, dict) and all(
        isinstance(cov.get(k), (int, float)) and not isinstance(cov.get(k), bool) for k in _COV_KEYS
    )


def _run_bl_compliance(check_fn: Any, bl_path: Path, metrics: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    bl_res = check_fn(str(bl_path), metrics)
    if bl_res.get("verdict") == "PASS":
        return True, None
    return False, f"Baseline compliance Re-Gate fallita: {bl_res.get('details', '')}"


def _has_filter_flags(extra_args: Sequence[str]) -> bool:
    """True se extra_args contiene selettori -m/-k che possono deselezionare test."""
    return any(a in ("-m", "-k") or str(a).startswith(("-m", "-k")) for a in extra_args)


def _eval_fast_mode_invariants(
    pm: Dict[str, Any], pytest_ok: bool, ast_ok: bool, sast_crit: int, *, allow_deselected: bool = False
) -> Tuple[bool, Optional[str]]:
    ok_fast = (
        pytest_ok
        and ast_ok
        and int(pm["passed"]) > 0
        and int(pm["failed"]) == 0
        and int(pm["skipped"]) == 0
        and int(pm.get("xfailed", 0)) == 0
        and (allow_deselected or int(pm.get("deselected", 0)) == 0)
        and int(sast_crit) == 0
    )
    return (True, None) if ok_fast else (False, "Baseline fast Re-Gate fallita: test/SAST invariant non rispettato")


def _eval_regate_baseline(
    bl_path: Path, pm: Dict[str, Any], pytest_ok: bool, ast_ok: bool, sast_crit: int, *, allow_deselected: bool = False
) -> Tuple[bool, Optional[str]]:
    """Valida il ratchet baseline: full 12-key se coverage presente, invarianti fail-closed se fast."""
    if not bl_path.is_file():
        return True, None
    from quality_baseline_manager import check_baseline_compliance, load_baseline

    metrics = _build_regate_metrics_dict(pm, pytest_ok, sast_crit)
    cov = pm.get("coverage")
    if _has_complete_coverage(cov) and isinstance(cov, dict):
        metrics.update({k: float(cov[k]) for k in _COV_KEYS})
        return _run_bl_compliance(check_baseline_compliance, bl_path, metrics)

    try:
        bl_data = load_baseline(str(bl_path)) or {}
    except Exception as exc:
        return False, f"Baseline illeggibile in Re-Gate: {exc}"
    bl_metrics = bl_data.get("metrics", {}) if isinstance(bl_data, dict) else {}
    if any(k in bl_metrics for k in _COV_KEYS):
        return _eval_fast_mode_invariants(pm, pytest_ok, ast_ok, sast_crit, allow_deselected=allow_deselected)
    return _run_bl_compliance(check_baseline_compliance, bl_path, metrics)


def _collect_staged_changed_paths(staging_dir: Path) -> List[str]:
    if not staging_dir.is_dir():
        return []
    excl_lanes = staging_dir.name == ".staging"
    changed = [
        p.relative_to(staging_dir).as_posix()
        for p in sorted(staging_dir.rglob("*"))
        if p.is_file()
        and p.name not in (".gitkeep", ".deleted_files.json")
        and "__pycache__" not in p.parts
        and not (excl_lanes and is_lane_container_entry(p.relative_to(staging_dir).parts))
    ]
    if (del_man := staging_dir / ".deleted_files.json").is_file():
        try:
            changed.extend(norm for d in parse_deleted_files_manifest(del_man) if (norm := strip_rel_dot_prefix(d)))
        except ValueError:
            changed.append(".deleted_files.json")
    return changed


def _resolve_t2_regate_targets(mirror_dir: Path, staging_dir: Path) -> Tuple[Tuple[str, ...], List[str]]:
    """Usa selezione Grid TIA Tier 2 file-level includendo .deleted_files.json quando attivo."""
    p0_file = mirror_dir / "tests" / "test_g0_p0_fast.py"
    mf_file = mirror_dir / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json"
    if not (p0_file.is_file() and mf_file.is_file()):
        return ("tests",), ["-m", "fast", "-q"]
    from _internal.nk_common.grid_tia import select_grid_targets

    plan = select_grid_targets(mirror_dir, _collect_staged_changed_paths(staging_dir), tier="T2", include_stress=False)
    return tuple(plan.target_test_files), ["-q"]
