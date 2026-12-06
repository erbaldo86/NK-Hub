# -*- coding: utf-8 -*-
"""Consolidatore atomico multi sub-lane con barriera combinata e promozione 2PC/Commit Train."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.lane_paths import assert_safe_staging_ancestors, resolve_staging_dir, validate_lane_id
from _internal.nk_common.lane_registry import list_active_lanes, release_lane
from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.paths import strip_rel_dot_prefix  # noqa: F401
from _internal.nk_common.staging_manifest import LANE_CONTAINER_DIRNAME, is_reparse_entry  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401
from _internal.nk_common.win32_mutex import repo_path_hash12

from .commit_train_orchestrator import run_commit_train_promote
from .constants import TwoPhaseCommitError
from .io_and_paths import _resolve_repo_root, get_repo_batch_mutex_name  # noqa: F401
from .mutex import Win32NamedMutex
from .promoter import promote_staging_to_production
from .staging_guards import validate_staging_json_files
from .sublane_io import (  # noqa: F401
    _assert_no_reparse_in_chain,
    _collect_sublane_changes,
    _detect_and_collect_disjoint_merge,
    _materialize_parent_verified,
    _materialize_tmp_with_hashes,
    _parse_sublane_deletes,
    _resolve_explicit_sublanes,
    _restore_parent_staging_snapshot,
    _snapshot_parent_staging,
    discover_sublanes,
    is_sublane_of,
)
from .tensor_session_guard import close_active_tensor_session_post_commit


def _run_default_combined_gate(root: Path, tmp_merge: Path, norm_parent: str) -> Dict[str, Any]:
    from _internal.dast_sandbox_runner.e2e_and_audit import run_staging_shadow_verification

    _ = norm_parent
    return run_staging_shadow_verification(root, staging_dir=tmp_merge)


def _run_structural_merge_check(tmp_merge: Path, norm_parent: str) -> Dict[str, Any]:
    json_files = [p for p in sorted(tmp_merge.rglob("*.json")) if "__pycache__" not in p.parts]
    ok_j, errs = validate_staging_json_files(tmp_merge, json_files)
    return {"passed": bool(ok_j), "status": "STRUCTURAL_OK_REGATE_DELEGATED" if ok_j else "STRUCTURAL_JSON_FAILED", "parent_lane": norm_parent, "errors": errs}


def _resolve_merge_base_seq(root: Path, norm_parent: str, sub_names: List[str], base_seq: int) -> int:
    if isinstance(base_seq, bool):
        raise ValueError(f"base_seq non valido: {base_seq!r}")
    if base_seq is not None and int(base_seq) >= 0:
        return int(base_seq)
    try:
        active = list_active_lanes(root, redact_owner=True)
    except (OSError, ValueError):
        return -1
    seqs = [
        int(rec["base_repo_seq"]) for lid in [norm_parent, *sub_names]
        if isinstance((rec := active.get(lid)), dict) and isinstance(rec.get("base_repo_seq"), int)
        and not isinstance(rec.get("base_repo_seq"), bool) and int(rec["base_repo_seq"]) >= 0
    ]
    return min(seqs) if seqs else -1


def _cleanup_sublanes_entries(
    root: Path, sublanes: List[Tuple[str, Path]], cleanup_sublanes: bool, release_sublanes: bool,
) -> None:
    for _sub_id, sub_dir in sublanes:
        if cleanup_sublanes and sub_dir.exists():
            safe_rmtree(sub_dir)
    if not release_sublanes:
        return
    for sid, _ in sublanes:
        try:
            close_active_tensor_session_post_commit(root, lane_id=sid)
        except (OSError, ValueError, TwoPhaseCommitError):
            pass
        try:
            release_lane(root, sid, None, force=True)
        except (OSError, ValueError):
            pass


def _cleanup_after_promote(
    root: Path, norm_parent: str, sublanes: List[Tuple[str, Path]], cleanup_sublanes: bool, release_sublanes: bool
) -> None:
    _cleanup_sublanes_entries(root, sublanes, cleanup_sublanes, release_sublanes)
    try:
        close_active_tensor_session_post_commit(root, lane_id=norm_parent)
    except (OSError, ValueError, TwoPhaseCommitError):
        pass
    try:
        release_lane(root, norm_parent, None, force=True)
    except (OSError, ValueError):
        pass


def _promote_parent_tree(
    root: Path, norm_parent: str, *, base_seq: int, milestone: Optional[str], use_commit_train: bool,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    cached_gate_res: Optional[Dict[str, Any]],
    allow_governance_override: bool, governance_override_reason: Optional[str], governance_token: Optional[str],
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]], git_sync: bool, verify_baseline: bool,
    key_path: Optional[Union[str, Path]], queue_path: Optional[Union[str, Path]],
) -> Tuple[Dict[str, Any], bool]:
    if use_commit_train:
        used_cache = False

        def _adapted_gate(m_dir: Path, v_seq: int) -> Dict[str, Any]:
            nonlocal used_cache
            if (
                not used_cache
                and cached_gate_res is not None
                and base_seq >= 0
                and int(v_seq) == int(base_seq)
            ):
                used_cache = True
                return {**cached_gate_res, "validated_seq": v_seq}
            assert run_combined_gate_fn is not None
            return {**run_combined_gate_fn(m_dir, norm_parent), "validated_seq": v_seq}

        adapted_gate = _adapted_gate if run_combined_gate_fn is not None else None
        ct_res = run_commit_train_promote(
            repo_root=root, lane_id=norm_parent, base_seq=base_seq, milestone=milestone, git_sync=git_sync,
            verify_baseline=verify_baseline, cleanup_staging=True, run_gates_fn=adapted_gate,
            allow_governance_override=allow_governance_override, governance_override_reason=governance_override_reason,
            governance_token=governance_token, sandbox_report=sandbox_report, key_path=key_path, queue_path=queue_path,
        )
        return ct_res.model_dump(), bool(ct_res.passed)
    promo_res = promote_staging_to_production(
        repo_root=root, lane_id=norm_parent, milestone=milestone, git_sync=git_sync, verify_baseline=verify_baseline,
        cleanup_staging=True, allow_governance_override=allow_governance_override,
        governance_override_reason=governance_override_reason, governance_token=governance_token,
        sandbox_report=sandbox_report, enforce_nonce_replay=True,
    )
    return promo_res, bool(promo_res.get("passed", True))


def _materialize_snapshot_and_promote(
    root: Path, norm_parent: str, parent_stg: Path, sublanes: List[Tuple[str, Path]], tmp_merge: Path,
    merged_files: Dict[str, Tuple[str, Path]], merged_deletes: List[str], src_hashes: Dict[str, str], kw: Dict[str, Any],
) -> Tuple[Dict[str, Any], bool]:
    snap_dir = Path(tempfile.mkdtemp(prefix=f"nk_parent_snap_{norm_parent}_")).resolve()
    try:
        parent_existed = _snapshot_parent_staging(parent_stg, snap_dir)
        try:
            _materialize_parent_verified(root, parent_stg, norm_parent, tmp_merge, merged_files, merged_deletes, src_hashes)
            promo_res, promo_ok = _promote_parent_tree(
                root, norm_parent, base_seq=kw["base_seq"], milestone=kw["milestone"], use_commit_train=kw["use_commit_train"],
                run_combined_gate_fn=kw["run_combined_gate_fn"], cached_gate_res=kw["cached_gate_res"],
                allow_governance_override=kw["allow_governance_override"],
                governance_override_reason=kw["governance_override_reason"], governance_token=kw["governance_token"],
                sandbox_report=kw["sandbox_report"], git_sync=kw["git_sync"], verify_baseline=kw["verify_baseline"],
                key_path=kw["key_path"], queue_path=kw["queue_path"],
            )
        except Exception:
            _restore_parent_staging_snapshot(parent_stg, snap_dir, parent_existed)
            raise
        if not promo_ok:
            _restore_parent_staging_snapshot(parent_stg, snap_dir, parent_existed)
        else:
            _cleanup_after_promote(root, norm_parent, sublanes, kw["cleanup_sublanes"], kw["release_sublanes"])
        return promo_res, promo_ok
    finally:
        safe_rmtree(snap_dir)


def _materialize_parent_only_unlocked(
    root: Path, norm_parent: str, parent_stg: Path, sublanes: List[Tuple[str, Path]], tmp_merge: Path,
    merged_files: Dict[str, Tuple[str, Path]], merged_deletes: List[str], src_hashes: Dict[str, str],
    *, cleanup_sublanes: bool, release_sublanes: bool,
) -> None:
    assert_safe_staging_ancestors(root / ".staging", parent_stg, uses_lane=True)
    _assert_no_reparse_in_chain(root, parent_stg, "parent staging")
    snap_dir = Path(tempfile.mkdtemp(prefix=f"nk_parent_snap_{norm_parent}_")).resolve()
    try:
        parent_existed = _snapshot_parent_staging(parent_stg, snap_dir)
        try:
            _materialize_parent_verified(root, parent_stg, norm_parent, tmp_merge, merged_files, merged_deletes, src_hashes)
        except Exception:
            _restore_parent_staging_snapshot(parent_stg, snap_dir, parent_existed)
            raise
        _cleanup_sublanes_entries(root, sublanes, cleanup_sublanes, release_sublanes)
    finally:
        safe_rmtree(snap_dir)


def _materialize_and_promote_unlocked(
    root: Path, norm_parent: str, parent_stg: Path, sublanes: List[Tuple[str, Path]], tmp_merge: Path,
    merged_files: Dict[str, Tuple[str, Path]], merged_deletes: List[str], src_hashes: Dict[str, str], **kw: Any,
) -> Tuple[Dict[str, Any], bool]:
    assert_safe_staging_ancestors(root / ".staging", parent_stg, uses_lane=True)
    _assert_no_reparse_in_chain(root, parent_stg, "parent staging")
    return _materialize_snapshot_and_promote(root, norm_parent, parent_stg, sublanes, tmp_merge, merged_files, merged_deletes, src_hashes, kw)


def _collect_merge_sources(root: Path, norm_parent: str, sublanes: List[Tuple[str, Path]]) -> Tuple[Path, List[Tuple[str, Path]]]:
    _assert_no_reparse_in_chain(root, root / ".staging" / LANE_CONTAINER_DIRNAME / norm_parent, "parent staging")
    parent_stg, _ = resolve_staging_dir(root, lane_id=norm_parent)
    merge_sources = list(sublanes)
    if parent_stg.is_dir():
        p_writes, p_deletes = _collect_sublane_changes(root, norm_parent, parent_stg)
        if p_writes or p_deletes:
            merge_sources = [(norm_parent, parent_stg)] + merge_sources
    return parent_stg, merge_sources


def _evaluate_pre_promote_gate(
    root: Path, tmp_merge: Path, norm_parent: str, use_commit_train: bool,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]], merge_only: bool = False,
) -> Dict[str, Any]:
    if run_combined_gate_fn is not None:
        return run_combined_gate_fn(tmp_merge, norm_parent)
    if merge_only or use_commit_train:
        return _run_structural_merge_check(tmp_merge, norm_parent)
    return _run_default_combined_gate(root, tmp_merge, norm_parent)


def _consolidate_sublanes_unlocked(
    root: Path, norm_parent: str, *, sublane_ids: Optional[Sequence[str]], base_seq: int, milestone: Optional[str],
    use_commit_train: bool, run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    cleanup_sublanes: bool, release_sublanes: bool, allow_governance_override: bool,
    governance_override_reason: Optional[str], governance_token: Optional[str],
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]], git_sync: bool, verify_baseline: bool,
    key_path: Optional[Union[str, Path]], queue_path: Optional[Union[str, Path]], merge_only: bool,
) -> Dict[str, Any]:
    sublanes = _resolve_explicit_sublanes(root, norm_parent, sublane_ids) if sublane_ids is not None else discover_sublanes(root, norm_parent)
    sub_names = [sid for sid, _ in sublanes]
    if not sublanes:
        return {"passed": False, "status": "NO_SUBLANES_FOUND", "parent_lane": norm_parent, "sublanes": []}
    parent_stg, merge_sources = _collect_merge_sources(root, norm_parent, sublanes)
    merged_files, merged_deletes, conflicts = _detect_and_collect_disjoint_merge(root, merge_sources)
    if conflicts:
        return {"passed": False, "status": "SUBLANE_WRITE_CONFLICT", "parent_lane": norm_parent, "sublanes": sub_names, "conflicts": conflicts}
    eff_base_seq = _resolve_merge_base_seq(root, norm_parent, sub_names, base_seq)
    tmp_merge = Path(tempfile.mkdtemp(prefix=f"nk_sublane_merge_{norm_parent}_")).resolve()
    try:
        src_hashes = _materialize_tmp_with_hashes(root, tmp_merge, merged_files, merged_deletes)
        gate_res = _evaluate_pre_promote_gate(root, tmp_merge, norm_parent, use_commit_train, run_combined_gate_fn, merge_only=merge_only)
        if not bool(gate_res.get("passed")):
            return {"passed": False, "status": "COMBINED_GATE_FAILED", "parent_lane": norm_parent, "sublanes": sub_names, "gate_result": gate_res}
        if merge_only:
            _materialize_parent_only_unlocked(
                root, norm_parent, parent_stg, sublanes, tmp_merge, merged_files, merged_deletes, src_hashes,
                cleanup_sublanes=cleanup_sublanes, release_sublanes=release_sublanes,
            )
            return {
                "passed": True, "status": "MERGED_TO_PARENT_STAGING", "parent_lane": norm_parent,
                "sublanes": sub_names, "merged_files": sorted(merged_files.keys()),
                "merged_deletes": sorted(merged_deletes), "gate_result": gate_res, "promote_result": None,
            }
        promo_res, promo_ok = _materialize_and_promote_unlocked(
            root, norm_parent, parent_stg, sublanes, tmp_merge, merged_files, merged_deletes, src_hashes,
            base_seq=eff_base_seq, milestone=milestone, use_commit_train=use_commit_train,
            run_combined_gate_fn=run_combined_gate_fn, cached_gate_res=gate_res,
            cleanup_sublanes=cleanup_sublanes, release_sublanes=release_sublanes,
            allow_governance_override=allow_governance_override, governance_override_reason=governance_override_reason,
            governance_token=governance_token, sandbox_report=sandbox_report, git_sync=git_sync,
            verify_baseline=verify_baseline, key_path=key_path, queue_path=queue_path,
        )
    finally:
        safe_rmtree(tmp_merge)
    return {
        "passed": promo_ok, "status": "CONSOLIDATED_PROMOTED" if promo_ok else str(promo_res.get("status") or "PROMOTE_FAILED"),
        "parent_lane": norm_parent, "sublanes": sub_names, "merged_files": sorted(merged_files.keys()),
        "gate_result": gate_res, "promote_result": promo_res,
    }


def consolidate_sublanes_and_promote(
    repo_root: Optional[Union[str, Path]], parent_lane: str, *, sublane_ids: Optional[Sequence[str]] = None,
    base_seq: int = -1, milestone: Optional[str] = None, use_commit_train: bool = True,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]] = None,
    cleanup_sublanes: bool = True, release_sublanes: bool = True, allow_governance_override: bool = False,
    governance_override_reason: Optional[str] = None, governance_token: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None, git_sync: bool = False,
    verify_baseline: bool = False, key_path: Optional[Union[str, Path]] = None, queue_path: Optional[Union[str, Path]] = None,
    merge_only: bool = False,
) -> Dict[str, Any]:
    """Fonde le sub-lane disgiunte su NVMe sotto mutex atomico preservando parent_stg e verifica SHA-256."""
    root, norm_parent = _resolve_repo_root(repo_root), validate_lane_id(parent_lane)
    merge_mutex = f"Local\\NK_SublaneMerge_{repo_path_hash12(root)}_{norm_parent}"
    with Win32NamedMutex(merge_mutex, timeout_ms=15000, is_path=False):
        return _consolidate_sublanes_unlocked(
            root, norm_parent, sublane_ids=sublane_ids, base_seq=base_seq, milestone=milestone,
            use_commit_train=use_commit_train, run_combined_gate_fn=run_combined_gate_fn,
            cleanup_sublanes=cleanup_sublanes, release_sublanes=release_sublanes,
            allow_governance_override=allow_governance_override,
            governance_override_reason=governance_override_reason, governance_token=governance_token,
            sandbox_report=sandbox_report, git_sync=git_sync, verify_baseline=verify_baseline,
            key_path=key_path, queue_path=queue_path, merge_only=merge_only,
        )
