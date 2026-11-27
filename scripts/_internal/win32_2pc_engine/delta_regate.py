# -*- coding: utf-8 -*-
"""Delta Re-Gate pre-commit fuori da L1 su mirror NVMe Seqlock-coerente a T1."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import read_commit_train_head
from _internal.nk_common.isolated_test_runner import mirror_workspace_to_nvme, run_detached_pytest, safe_rmtree

from .constants import TwoPhaseCommitError


def _is_seqlock_pending(head: Dict[str, Any]) -> bool:
    seqlock_seq = head.get("seqlock_seq")
    odd_seq = isinstance(seqlock_seq, int) and not isinstance(seqlock_seq, bool) and (seqlock_seq % 2 == 1)
    return bool(head.get("seqlock_writing")) or odd_seq


def _heads_seqlock_consistent(head_pre: Dict[str, Any], head_post: Dict[str, Any]) -> bool:
    if _is_seqlock_pending(head_post):
        return False
    return (
        int(head_pre.get("seq", 0)) == int(head_post.get("seq", 0))
        and head_pre.get("record_hash") == head_post.get("record_hash")
        and head_pre.get("last_record_hash") == head_post.get("last_record_hash")
        and head_pre.get("chain_anchor_sha256") == head_post.get("chain_anchor_sha256")
    )


def build_seqlock_consistent_mirror(
    root: Path,
    staging_dir: Path,
    *,
    lane_id: Optional[str] = None,
    max_seqlock_retries: int = 3,
    key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Path, int, int]:
    """Costruisce un mirror NVMe overlay garantendo snapshot Seqlock coerente."""
    res_root = Path(root).resolve()
    attempts = max(1, int(max_seqlock_retries))
    for retry in range(attempts):
        head_pre = read_commit_train_head(res_root, key_path=key_path)
        if _is_seqlock_pending(head_pre):
            time.sleep(0.05)
            continue
        mirror_dir = mirror_workspace_to_nvme(
            res_root,
            staging_dir=staging_dir,
            prefix="nk_regate_",
            apply_overlay=True,
            mirror_siblings=False,
            lane_id=lane_id,
        )
        head_post = read_commit_train_head(res_root, key_path=key_path)
        if _heads_seqlock_consistent(head_pre, head_post):
            return mirror_dir, int(head_post.get("seq", 0)), retry
        safe_rmtree(mirror_dir.parent)
    raise TwoPhaseCommitError("SEQLOCK_RETRIES_EXHAUSTED: head.json avanzato durante il mirroring NVMe.")


def _collect_audit_targets(mirror_dir: Path) -> List[Tuple[Path, Path]]:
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


def _audit_scripts_tree(
    mirror_dir: Path,
    prod_root: Optional[Path] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Valida SAST/diff AST su mirror_dir/scripts confrontando prod_root/rel vs mirror_dir/rel."""
    targets = _collect_audit_targets(mirror_dir)
    if not targets:
        return {"passed": True, "violations": [], "sast_critical": 0}
    from ast_guard_validator import ASTGuardValidator

    res_prod = Path(prod_root).resolve() if prod_root is not None else None
    res_stg = Path(staging_dir).resolve() if staging_dir is not None else None
    violations: List[str] = []
    sast_crit = 0
    for mir_py, rel_py in targets:
        new_code = mir_py.read_text(encoding="utf-8-sig", errors="replace")
        old_code = _resolve_audit_old_code(res_prod, res_stg, rel_py, new_code)
        rep = ASTGuardValidator.validate_code_edit(old_code, new_code, target_file=mir_py.as_posix())
        sast_crit += _record_audit_report(rep, mir_py, violations)
        if len(violations) >= 5:
            break
    return {"passed": not violations, "violations": violations[:5], "sast_critical": sast_crit}


_COV_KEYS: Tuple[str, str, str] = ("statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct")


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


def _resolve_t2_regate_targets(mirror_dir: Path, staging_dir: Path) -> Tuple[Tuple[str, ...], List[str]]:
    """Usa selezione Grid TIA Tier 2 file-level quando test_g0_p0_fast.py e manifesto sono attivi."""
    p0_file = mirror_dir / "tests" / "test_g0_p0_fast.py"
    mf_file = mirror_dir / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json"
    if not (p0_file.is_file() and mf_file.is_file()):
        return ("tests",), ["-m", "fast", "-q"]
    from _internal.nk_common.grid_tia import select_grid_targets
    changed = [
        p.relative_to(staging_dir).as_posix()
        for p in sorted(staging_dir.rglob("*"))
        if p.is_file() and p.name not in (".gitkeep", ".deleted_files.json") and "__pycache__" not in p.parts
    ] if staging_dir.is_dir() else []
    plan = select_grid_targets(mirror_dir, changed, tier="T2", include_stress=False)
    return tuple(plan.target_test_files), ["-q"]


def _default_regate_checks(
    mirror_dir: Path,
    root: Path,
    staging_dir: Path,
    lane_id: Optional[str],
    validated_seq: int,
) -> Dict[str, Any]:
    """Esegue AST/SAST, pytest isolato NVMe, verify_ecosystem e ratchet compliance live."""
    from rsi_convergence_engine import RSIConvergenceEngine

    violations: List[str] = []
    ast_rep = _audit_scripts_tree(mirror_dir, prod_root=root, staging_dir=staging_dir)
    ast_ok = bool(ast_rep.get("passed", True))
    sast_crit = int(ast_rep.get("sast_critical", 0))
    if not ast_ok:
        violations.extend(str(v) for v in ast_rep.get("violations", [])[:5])

    py_targets, py_extra = _resolve_t2_regate_targets(mirror_dir, staging_dir)
    py_res = run_detached_pytest(
        mirror_dir,
        targets=py_targets,
        extra_args=py_extra,
        apply_overlay=False,
        timeout_sec=60.0,
        skip_mirror=True,
        lane_id=lane_id,
    )
    pytest_ok = int(py_res.get("exit_code", 1)) == 0
    if not pytest_ok:
        violations.append(f"Pytest fast Re-Gate fallito (rc={py_res.get('exit_code')})")

    pm = _extract_pytest_metrics(py_res)
    test_rep: Dict[str, Any] = {
        "status": "PASS" if pytest_ok else "FAIL",
        "passed": pytest_ok,
        "tests_passed": pm["passed"],
        "tests_failed": pm["failed"],
        "tests_skipped": pm["skipped"],
        "xfailed_count": pm["xfailed"],
        "deselected_count": pm["deselected"],
        "tests_total": pm["total"],
        "exit_code": int(py_res.get("exit_code", 1)),
        "duration_s": pm["duration_s"],
    }
    if _has_complete_coverage(pm.get("coverage")):
        test_rep.update({k: float(pm["coverage"][k]) for k in _COV_KEYS})
    engine = RSIConvergenceEngine(workspace_root=mirror_dir)
    eco = engine.verify_ecosystem(
        root_dir=mirror_dir, run_pytest=False, strict_verify=False, diff_aware=True, lane_id=lane_id, test_report=test_rep,
    )
    eco_ok = bool(eco.get("passed", False))
    if not eco_ok:
        violations.extend(str(v) for v in eco.get("violations", [])[:5])

    baseline_ok, bl_err = _eval_regate_baseline(
        root / "nk_tracking" / "quality_baseline.json",
        pm,
        pytest_ok,
        ast_ok,
        sast_crit,
        allow_deselected=_has_filter_flags(py_extra),
    )
    if not baseline_ok and bl_err:
        violations.append(bl_err)

    passed = ast_ok and pytest_ok and eco_ok and baseline_ok
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "validated_seq": validated_seq,
        "ast_passed": ast_ok,
        "pytest_passed": pytest_ok,
        "ecosystem_passed": eco_ok,
        "baseline_passed": baseline_ok,
        "violations": violations,
    }


def run_delta_regate(
    root: Path,
    staging_dir: Path,
    *,
    lane_id: Optional[str] = None,
    max_seqlock_retries: int = 3,
    run_gates_fn: Optional[Callable[[Path, int], Dict[str, Any]]] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Esegue Delta Re-Gate completo su mirror NVMe coerente pulendo TEMP in finally."""
    mirror_dir, validated_seq, retries = build_seqlock_consistent_mirror(
        root, staging_dir, lane_id=lane_id, max_seqlock_retries=max_seqlock_retries, key_path=key_path,
    )
    try:
        if run_gates_fn is not None:
            raw = run_gates_fn(mirror_dir, validated_seq)
        else:
            raw = _default_regate_checks(mirror_dir, root, staging_dir, lane_id, validated_seq)
        passed = bool(raw.get("passed", False))
        return {
            "passed": passed,
            "status": str(raw.get("status") or ("PASS" if passed else "FAIL")),
            "validated_seq": int(raw.get("validated_seq", validated_seq)),
            "seqlock_retries": retries,
            "ast_passed": bool(raw.get("ast_passed", passed)),
            "pytest_passed": bool(raw.get("pytest_passed", passed)),
            "ecosystem_passed": bool(raw.get("ecosystem_passed", passed)),
            "baseline_passed": bool(raw.get("baseline_passed", passed)),
            "violations": list(raw.get("violations", [])),
        }
    finally:
        safe_rmtree(mirror_dir.parent)
