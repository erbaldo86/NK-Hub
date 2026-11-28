# -*- coding: utf-8 -*-
"""Delta Re-Gate pre-commit fuori da L1 su mirror NVMe Seqlock-coerente a T1."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from _internal.nk_common.commit_train_store import read_commit_train_head
from _internal.nk_common.isolated_test_runner import mirror_workspace_to_nvme, run_detached_pytest, safe_rmtree
from _internal.nk_common.lane_paths import is_lane_container_entry  # noqa: F401
from _internal.nk_common.paths import strip_rel_dot_prefix  # noqa: F401
from _internal.nk_common.staging_manifest import is_reparse_entry  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401

from .constants import TwoPhaseCommitError
from .delta_regate_helpers import (  # noqa: F401
    _COV_KEYS,
    _build_regate_metrics_dict,
    _collect_audit_targets,
    _collect_staged_audit_targets,
    _collect_staged_changed_paths,
    _eval_fast_mode_invariants,
    _eval_regate_baseline,
    _extract_aux_test_counts,
    _extract_pytest_metrics,
    _has_complete_coverage,
    _has_filter_flags,
    _record_audit_report,
    _resolve_audit_old_code,
    _resolve_t2_regate_targets,
    _run_bl_compliance,
)
from .io_and_paths import get_repo_batch_mutex_name
from .mutex import Win32NamedMutex


def _is_seqlock_pending(head: Dict[str, Any]) -> bool:
    seqlock_seq = head.get("seqlock_seq")
    odd_seq = isinstance(seqlock_seq, int) and not isinstance(seqlock_seq, bool) and (seqlock_seq % 2 == 1)
    return bool(head.get("seqlock_writing")) or odd_seq


def _heads_seqlock_consistent(head_pre: Dict[str, Any], head_post: Dict[str, Any]) -> bool:
    if _is_seqlock_pending(head_pre) or _is_seqlock_pending(head_post):
        return False
    return (
        int(head_pre.get("seq", 0)) == int(head_post.get("seq", 0))
        and head_pre.get("seqlock_seq") == head_post.get("seqlock_seq")
        and head_pre.get("last_record_hash") == head_post.get("last_record_hash")
        and head_pre.get("hmac_sha256") == head_post.get("hmac_sha256")
    )


def _try_build_locked_mirror(
    res_root: Path, staging_dir: Path, lane_id: Optional[str], key_path: Optional[Union[str, Path]],
) -> Optional[Tuple[Path, int]]:
    with Win32NamedMutex(get_repo_batch_mutex_name(res_root), timeout_ms=15000, is_path=False):
        head_pre = read_commit_train_head(res_root, key_path=key_path)
        if _is_seqlock_pending(head_pre):
            return None
        mirror_dir = mirror_workspace_to_nvme(
            res_root, staging_dir=staging_dir, prefix="nk_regate_",
            apply_overlay=True, mirror_siblings=False, lane_id=lane_id,
        )
        head_post = read_commit_train_head(res_root, key_path=key_path)
        if _heads_seqlock_consistent(head_pre, head_post):
            return mirror_dir, int(head_post.get("seq", 0))
        safe_rmtree(mirror_dir.parent)
        return None


def build_seqlock_consistent_mirror(
    root: Path, staging_dir: Path, *, lane_id: Optional[str] = None,
    max_seqlock_retries: int = 3, key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Path, int, int]:
    """Costruisce un mirror NVMe overlay garantendo mutex batch 2PC e snapshot Seqlock coerente."""
    res_root = Path(root).resolve()
    attempts = max(1, int(max_seqlock_retries))
    for retry in range(attempts):
        if (built := _try_build_locked_mirror(res_root, staging_dir, lane_id, key_path)) is not None:
            return built[0], built[1], retry
        if retry + 1 < attempts:
            time.sleep(0.05)
    raise TwoPhaseCommitError("SEQLOCK_RETRIES_EXHAUSTED: head.json avanzato o seqlock pendente durante il mirroring NVMe.")


def _audit_scripts_tree(
    mirror_dir: Path,
    prod_root: Optional[Path] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Valida SAST/diff AST sui soli file .py staged confrontando prod_root/rel vs mirror_dir/rel."""
    targets = _collect_audit_targets(mirror_dir, staging_dir=staging_dir)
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
