# -*- coding: utf-8 -*-
# [ROLE]: Pre-L1 Delta Re-Gate on seqlock-consistent NVMe mirrors and OCC/AST gate checks.
"""Delta Re-Gate pre-commit fuori da L1 su mirror NVMe Seqlock-coerente e gate pre-L1 OCC/AST."""

from __future__ import annotations

import ast
import difflib
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.commit_train_store import (
    casefold_win32_rel,
    compute_changed_files_range,
    read_commit_train_head,
)
from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.isolated_test_runner import (
    mirror_workspace_to_nvme,
    run_detached_pytest,
    safe_rmtree,
)
from _internal.nk_common.paths import strip_rel_dot_prefix
from _internal.nk_common.tas_ssot_io import (
    extract_pytest_metrics_from_dict,
    parse_deleted_files_manifest,
)

from .constants import TwoPhaseCommitError, get_repo_batch_mutex_name
from .mutex import Win32NamedMutex

_COV_KEYS: Tuple[str, str, str] = (
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "combined_coverage_pct",
)


def _is_public_symbol(sym_key: str) -> bool:
    short = sym_key.split(".", 1)[-1].split("[", 1)[0]
    return short == "__init__" or not short.startswith("_")


def extract_public_signatures(source_code: str) -> Dict[str, Dict[str, Any]]:
    """Estrae le firme pubbliche di modulo/classe tramite SignatureCollector SSOT."""
    if not source_code.strip():
        return {}
    from _internal.ast_guard_validator.signature_collector import SignatureCollector

    collector = SignatureCollector()
    collector.visit(ast.parse(source_code))
    return {
        sym: {
            "is_async": snap.is_async,
            "posonly_args": list(snap.posonly_args),
            "pos_args": list(snap.pos_args),
            "vararg": snap.vararg,
            "kwonly_args": list(snap.kwonly_args),
            "kwarg": snap.kwarg,
            "defaults_count": int(snap.defaults_count),
            "kw_defaults_count": int(snap.kw_defaults_count),
            "annotations": dict(snap.annotations),
            "return_annotation": snap.return_annotation,
        }
        for sym, snap in collector.signatures.items()
        if _is_public_symbol(sym)
    }


def capture_public_signatures_snapshot(
    root: Path, rel_py_paths: Sequence[str]
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Cattura le firme pubbliche T0 dei file .py monitorati (chiavi case-folded)."""
    base = Path(root).resolve()
    snap: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for raw_rel in rel_py_paths:
        cf = casefold_win32_rel(raw_rel)
        if cf.endswith(".py"):
            fpath = base / raw_rel
            snap[cf] = extract_public_signatures(
                fpath.read_text(encoding="utf-8-sig") if fpath.is_file() else ""
            )
    return snap


def collect_staged_write_set(
    staging_dir: Path, *, exclude_lanes: bool = False
) -> Tuple[Set[str], Dict[str, Path]]:
    """Raccoglie write-set normalizzato case-folded e mappa Path dei file staged/deleted."""
    stg, write_set, staged_map = Path(staging_dir), set(), {}
    if not stg.is_dir():
        return write_set, staged_map
    for fp in sorted(stg.rglob("*")):
        if not fp.is_file() or "__pycache__" in fp.parts or fp.name == ".gitkeep":
            continue
        rel_p = fp.relative_to(stg)
        if exclude_lanes and is_lane_container_entry(rel_p.parts):
            continue
        if rel_p.as_posix() == ".deleted_files.json":
            write_set.update(
                cf_d
                for del_rel in parse_deleted_files_manifest(fp)
                if (cf_d := casefold_win32_rel(del_rel))
            )
            continue
        if cf := casefold_win32_rel(rel_p.as_posix()):
            write_set.add(cf)
            staged_map[cf] = fp
    return write_set, staged_map


def _build_conflict_unified_diff(
    root: Path, conflicts: List[str], staged_map: Dict[str, Path], canon_map: Dict[str, str]
) -> str:
    chunks: List[str] = []
    for cf in conflicts[:5]:
        canon = canon_map.get(cf, cf)
        prod_p, stg_p = root / canon, staged_map.get(cf)
        prod_lines = (
            prod_p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            if prod_p.is_file()
            else []
        )
        stg_lines = (
            stg_p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            if (stg_p and stg_p.is_file())
            else []
        )
        chunks.extend(
            difflib.unified_diff(
                prod_lines, stg_lines, fromfile=f"prod/{canon}", tofile=f"staging/{canon}", n=2
            )
        )
    return "".join(chunks)[:4000]


def _detect_signature_drift(
    root: Path,
    changed_cf: Set[str],
    canon_map: Dict[str, str],
    base_signatures: Optional[Dict[str, Dict[str, Dict[str, Any]]]],
) -> Tuple[List[str], str]:
    if not base_signatures:
        return [], ""
    norm_base, drift_syms, diff_lines = (
        {casefold_win32_rel(k): v for k, v in base_signatures.items()},
        [],
        [],
    )
    for cf in sorted(changed_cf):
        if not cf.endswith(".py") or cf not in norm_base:
            continue
        canon = canon_map.get(cf, cf)
        prod_p = root / canon
        cur_sigs = extract_public_signatures(
            prod_p.read_text(encoding="utf-8-sig", errors="replace") if prod_p.is_file() else ""
        )
        for sym, old_sig in sorted(norm_base[cf].items()):
            if (new_sig := cur_sigs.get(sym)) != old_sig:
                drift_syms.append(f"{canon}::{sym}")
                diff_lines.append(
                    f"--- {canon}::{sym} (T0) {old_sig}\n+++ {canon}::{sym} (T1) {new_sig}\n"
                )
    return drift_syms, "".join(diff_lines)[:4000]


def evaluate_occ_and_ast_gate(
    root: Path,
    staging_dir: Path,
    *,
    base_seq: int,
    base_signatures: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
    exclude_lanes: Optional[bool] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Esegue controllo fail-fast pre-L1 per write conflict OCC e drift firme AST T0->T1."""
    res_root, stg = Path(root).resolve(), Path(staging_dir)
    excl = (stg.name == ".staging") if exclude_lanes is None else bool(exclude_lanes)
    head_seq = int(read_commit_train_head(res_root, key_path=key_path).get("seq", 0))
    if head_seq <= int(base_seq):
        return {
            "passed": True,
            "status": "OK",
            "base_seq": int(base_seq),
            "head_seq": head_seq,
            "conflicting_files": [],
            "ast_drift_symbols": [],
            "unified_diff": "",
        }
    changed_cf, canon_map = compute_changed_files_range(
        res_root, int(base_seq), head_seq, key_path=key_path
    )
    write_set, staged_map = collect_staged_write_set(stg, exclude_lanes=excl)
    if conflicts := sorted(write_set & changed_cf):
        return {
            "passed": False,
            "status": "OCC_WRITE_CONFLICT",
            "base_seq": int(base_seq),
            "head_seq": head_seq,
            "conflicting_files": [canon_map.get(c, c) for c in conflicts],
            "ast_drift_symbols": [],
            "unified_diff": _build_conflict_unified_diff(
                res_root, conflicts, staged_map, canon_map
            ),
        }
    drift_syms, drift_diff = _detect_signature_drift(
        res_root, changed_cf, canon_map, base_signatures
    )
    if drift_syms:
        return {
            "passed": False,
            "status": "AST_CONTRACT_DRIFT",
            "base_seq": int(base_seq),
            "head_seq": head_seq,
            "conflicting_files": [],
            "ast_drift_symbols": drift_syms,
            "unified_diff": drift_diff,
        }
    return {
        "passed": True,
        "status": "OK",
        "base_seq": int(base_seq),
        "head_seq": head_seq,
        "conflicting_files": [],
        "ast_drift_symbols": [],
        "unified_diff": "",
    }


def _collect_staged_audit_targets(mirror_dir: Path, staging_dir: Path) -> List[Tuple[Path, Path]]:
    if not staging_dir.is_dir() or is_reparse_entry(staging_dir):
        return []
    excl_lanes, targets = staging_dir.name == ".staging", []
    for py_f in sorted(staging_dir.rglob("*.py")):
        if "__pycache__" in py_f.parts or is_reparse_entry(py_f):
            continue
        rel_py = py_f.relative_to(staging_dir)
        if excl_lanes and is_lane_container_entry(rel_py.parts):
            continue
        if (mir_py := mirror_dir / rel_py).is_file() and not is_reparse_entry(mir_py):
            targets.append((mir_py, rel_py))
    return targets


def _collect_audit_targets(
    mirror_dir: Path, staging_dir: Optional[Path] = None
) -> List[Tuple[Path, Path]]:
    if staging_dir is not None:
        return _collect_staged_audit_targets(mirror_dir, staging_dir)
    scripts_dir = mirror_dir / "scripts"
    return (
        [
            (py_f, py_f.relative_to(mirror_dir))
            for py_f in sorted(scripts_dir.rglob("*.py"))
            if "__pycache__" not in py_f.parts
        ]
        if scripts_dir.is_dir()
        else []
    )


def _resolve_audit_old_code(
    res_prod: Optional[Path], res_stg: Optional[Path], rel_py: Path, new_code: str
) -> str:
    if res_prod is not None:
        prod_py = res_prod / rel_py
        if prod_py.is_file():
            return prod_py.read_text(encoding="utf-8-sig", errors="replace")
        if res_stg is not None and (res_stg / rel_py).is_file():
            return ""
    return new_code


def _extract_pytest_metrics(py_res: Dict[str, Any]) -> Dict[str, Any]:
    return extract_pytest_metrics_from_dict(py_res)


def _build_regate_metrics_dict(
    pm: Dict[str, Any], pytest_ok: bool, sast_crit: int
) -> Dict[str, Any]:
    tot = int(pm["total"])
    pass_pct = (
        (100.0 * int(pm["passed"]) / tot)
        if (tot > 0 and pytest_ok)
        else (0.0 if not pytest_ok else 100.0)
    )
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


def _run_bl_compliance(
    check_fn: Any, bl_path: Path, metrics: Dict[str, Any]
) -> Tuple[bool, Optional[str]]:
    bl_res = check_fn(str(bl_path), metrics)
    return (
        (True, None)
        if bl_res.get("verdict") == "PASS"
        else (False, f"Baseline compliance Re-Gate fallita: {bl_res.get('details', '')}")
    )


def _has_filter_flags(extra_args: Sequence[str]) -> bool:
    return any(a in ("-m", "-k") or str(a).startswith(("-m", "-k")) for a in extra_args)


def _eval_fast_mode_invariants(
    pm: Dict[str, Any],
    pytest_ok: bool,
    ast_ok: bool,
    sast_crit: int,
    *,
    allow_deselected: bool = False,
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
    return (
        (True, None)
        if ok_fast
        else (False, "Baseline fast Re-Gate fallita: test/SAST invariant non rispettato")
    )


def _eval_regate_baseline(
    bl_path: Path,
    pm: Dict[str, Any],
    pytest_ok: bool,
    ast_ok: bool,
    sast_crit: int,
    *,
    allow_deselected: bool = False,
) -> Tuple[bool, Optional[str]]:
    if not bl_path.is_file():
        return True, None
    from quality_baseline_manager import check_baseline_compliance, load_baseline

    metrics, cov = _build_regate_metrics_dict(pm, pytest_ok, sast_crit), pm.get("coverage")
    if _has_complete_coverage(cov) and isinstance(cov, dict):
        metrics.update({k: float(cov[k]) for k in _COV_KEYS})
        return _run_bl_compliance(check_baseline_compliance, bl_path, metrics)
    try:
        bl_data = load_baseline(str(bl_path)) or {}
    except Exception as exc:
        return False, f"Baseline illeggibile in Re-Gate: {exc}"
    bl_metrics = bl_data.get("metrics", {}) if isinstance(bl_data, dict) else {}
    return (
        _eval_fast_mode_invariants(
            pm, pytest_ok, ast_ok, sast_crit, allow_deselected=allow_deselected
        )
        if any(k in bl_metrics for k in _COV_KEYS)
        else _run_bl_compliance(check_baseline_compliance, bl_path, metrics)
    )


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
            changed.extend(
                norm
                for d in parse_deleted_files_manifest(del_man)
                if (norm := strip_rel_dot_prefix(d))
            )
        except ValueError:
            changed.append(".deleted_files.json")
    return changed


def _resolve_t2_regate_targets(
    mirror_dir: Path, staging_dir: Path
) -> Tuple[Tuple[str, ...], List[str]]:
    """Usa selezione Grid TIA Tier 2 file-level quando il manifest esiste, altrimenti fallback
    fast/unit/p0.
    """
    if not (
        (mirror_dir / "tests" / "test_g0_p0_fast.py").is_file()
        and (
            mirror_dir / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json"
        ).is_file()
    ):
        return ("tests",), ["-m", "fast or unit or p0", "-q"]
    from _internal.nk_common.grid_tia import select_grid_targets

    plan = select_grid_targets(
        mirror_dir, _collect_staged_changed_paths(staging_dir), tier="T2", include_stress=False
    )
    return tuple(plan.target_test_files), ["-q"]


def _is_seqlock_pending(head: Dict[str, Any]) -> bool:
    seqlock_seq = head.get("seqlock_seq")
    return bool(head.get("seqlock_writing")) or (
        isinstance(seqlock_seq, int)
        and not isinstance(seqlock_seq, bool)
        and (seqlock_seq % 2 == 1)
    )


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
    res_root: Path,
    staging_dir: Path,
    lane_id: Optional[str],
    key_path: Optional[Union[str, Path]],
) -> Optional[Tuple[Path, int]]:
    with Win32NamedMutex(get_repo_batch_mutex_name(res_root), timeout_ms=15000, is_path=False):
        head_pre = read_commit_train_head(res_root, key_path=key_path)
        if _is_seqlock_pending(head_pre):
            return None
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
            return mirror_dir, int(head_post.get("seq", 0))
        safe_rmtree(mirror_dir.parent)
        return None


def build_seqlock_consistent_mirror(
    root: Path,
    staging_dir: Path,
    *,
    lane_id: Optional[str] = None,
    max_seqlock_retries: int = 3,
    key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Path, int, int]:
    """Costruisce un mirror NVMe overlay garantendo mutex batch 2PC e snapshot Seqlock coerente."""
    res_root, attempts = Path(root).resolve(), max(1, int(max_seqlock_retries))
    for retry in range(attempts):
        if (
            built := _try_build_locked_mirror(res_root, staging_dir, lane_id, key_path)
        ) is not None:
            return built[0], built[1], retry
        if retry + 1 < attempts:
            time.sleep(0.05)
    raise TwoPhaseCommitError(
        (
            "SEQLOCK_RETRIES_EXHAUSTED: head.json avanzato o seqlock pendente durante il "
            "mirroring NVMe."
        )
    )


def _record_audit_report(rep: Any, mir_py: Path, violations: List[str]) -> int:
    m_rep = getattr(rep, "metrics", None)
    sast_add = int(m_rep.get("sast_violations_count", 0) or 0) if isinstance(m_rep, dict) else 0
    if not rep.is_valid:
        violations.extend(f"{mir_py.name}: {v.message}" for v in rep.violations[:3])
    return sast_add


def _audit_scripts_tree(
    mirror_dir: Path, prod_root: Optional[Path] = None, staging_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """Valida SAST/diff AST sui soli file .py staged (prod_root/rel vs mirror_dir/rel)."""
    targets = _collect_audit_targets(mirror_dir, staging_dir=staging_dir)
    if not targets:
        return {"passed": True, "violations": [], "sast_critical": 0}
    from ast_guard_validator import ASTGuardValidator

    res_prod, res_stg = (
        (Path(prod_root).resolve() if prod_root is not None else None),
        (Path(staging_dir).resolve() if staging_dir is not None else None),
    )
    violations, sast_crit = [], 0
    for mir_py, rel_py in targets:
        new_code = mir_py.read_text(encoding="utf-8-sig", errors="replace")
        rep = ASTGuardValidator.validate_code_edit(
            _resolve_audit_old_code(res_prod, res_stg, rel_py, new_code),
            new_code,
            target_file=mir_py.as_posix(),
        )
        sast_crit += _record_audit_report(rep, mir_py, violations)
        if len(violations) >= 5:
            break
    return {"passed": not violations, "violations": violations[:5], "sast_critical": sast_crit}


def _default_regate_checks(
    mirror_dir: Path, root: Path, staging_dir: Path, lane_id: Optional[str], validated_seq: int
) -> Dict[str, Any]:
    from rsi_convergence_engine import RSIConvergenceEngine

    violations: List[str] = []
    ast_rep = _audit_scripts_tree(mirror_dir, prod_root=root, staging_dir=staging_dir)
    ast_ok, sast_crit = bool(ast_rep.get("passed", True)), int(ast_rep.get("sast_critical", 0))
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
    eco = RSIConvergenceEngine(workspace_root=mirror_dir).verify_ecosystem(
        root_dir=mirror_dir,
        run_pytest=False,
        strict_verify=False,
        diff_aware=True,
        lane_id=lane_id,
        test_report=test_rep,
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
        root,
        staging_dir,
        lane_id=lane_id,
        max_seqlock_retries=max_seqlock_retries,
        key_path=key_path,
    )
    try:
        raw = (
            run_gates_fn(mirror_dir, validated_seq)
            if run_gates_fn is not None
            else _default_regate_checks(mirror_dir, root, staging_dir, lane_id, validated_seq)
        )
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


__all__ = [
    "build_seqlock_consistent_mirror",
    "capture_public_signatures_snapshot",
    "collect_staged_write_set",
    "evaluate_occ_and_ast_gate",
    "extract_public_signatures",
    "run_delta_regate",
]
