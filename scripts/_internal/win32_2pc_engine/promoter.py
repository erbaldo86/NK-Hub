#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Atomic batch staging-to-production promoter with Goldilocks Nonce and JournalV3.
"""
Promozione atomica batch da .staging/[lanes/<id>/] alla produzione con Goldilocks Nonce e JournalV3.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import (  # noqa: F401
    read_commit_train_head,
    set_commit_train_seqlock,
)
from _internal.nk_common.governance_seal import (  # noqa: F401
    backup_governance_seal,
    cleanup_governance_seal_backup,
    restore_governance_seal_backup,
    write_governance_lock_seal,
)
from _internal.nk_common.io import is_lane_container_entry  # noqa: F401
from _internal.nk_common.nvme_storage_guards import is_repo_batch_lock_held
from _internal.nk_common.paths import is_nk_proget_online_path, resolve_staging_dir  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401

from _internal.win32_2pc_engine import TwoPhaseCommitEngine
from . import canary_preswap as _canary_mod
from . import constants as _consts
from . import guards_ratchet as _ratchet_guards
from . import hooks_canary_validator as _hooks_canary_mod  # noqa: F401
from .canary_preswap import (  # noqa: F401
    _cleanup_promoted_staging,
    _purge_production_bytecode,
    run_code_shape_preswap_ratchet,
    run_external_tier_c_preswap_canary,
    run_golden_core_preswap_canary,
    run_hook_preswap_canary,
    run_post_swap_live_canary,
    validate_staging_json_files,
)
from .commit_train_orchestrator import (  # noqa: F401
    _assert_pre_swap_cas_and_subdirs,
    _attach_sandbox_sig_kw,
    _best_effort_flush_deferred_z2,
    _filter_to_promote_entries,
    _invoke_sandbox_evidence_gate,
    _invoke_targeted_purge,
    _run_post_commit_consolidation,
    _safe_reset_seqlock,
    _verify_in_memory_tensor_payloads,
)
from .constants import (  # noqa: F401
    TwoPhaseCommitError,
    _assert_no_external_reparse,
    _get_repo_hash16,
    _is_reparse_point,
    _resolve_repo_root,
    _unlink_with_retry,
    _win_long_path,
    compute_crc32,
    compute_sha256,
    get_repo_batch_mutex_name,
)
from .governance_auth import (  # noqa: F401
    authorize_governance_override,
    flush_pending_batch_nonces,
    governance_batch_nonce_scope,
)
from .guards_ratchet import _enforce_batch_baseline_ratchet, _scan_staging_canonical  # noqa: F401
from .journal import (  # noqa: F401
    BatchJournalV2,
    MultiBatchJournalV3,
    _begin_promote_journal,
    _clear_orphaned_seqlock,
    _close_promote_journal,
    _mark_batch_committed_fs,
    _recover_multi_batches_fail_closed,
    save_durable_rollback_snapshot,
)
from .lock_refreeze import (  # noqa: F401
    acquire_impacted_oracle_mutexes,
    acquire_sorted_oracle_mutexes,
    prepare_refrozen_lock_payloads,
    verify_impacted_locks_pre_swap,
)
from .mutex import Win32NamedMutex
from .preswap_adr_gate import is_external_tier_c_batch, run_decisions_preswap_gate  # noqa: F401
from .promoter_locks import (  # noqa: F401
    _apply_lock_co_swaps,
    _build_dry_run_result,
    _collect_pre_lock_rels,
    _collect_staged_json_to_validate,
    _compute_batch_digests_and_manifest_sha,
    _prom_attr,
    _read_deleted_manifest_once,
    _write_single_lock_co_swap,
)
from .promoter_ops import (  # noqa: F401
    _ORIG_EXT_CANARY,
    _apply_fs_writes_and_deletes,
    _apply_fs_writes_under_seqlock,
    _assert_repo_not_readonly_online,
    _assert_subdirs_and_staging_ready,
    _build_promote_result,
    _cleanup_staging_and_close_journal,
    _ensure_staging_gitkeep,
    _is_broker_tier_a_only_batch,
    _is_unattested_external_tier_c_batch,
    _make_batch_rollback_cb,
    _maybe_run_external_tier_c_canary,
    _move_staging_item_to_quarantine,
    _persist_tier_c_snapshot_if_needed,
    _prepare_preswap_co_swapped_locks,
    _recover_and_scan_staging,
    _reset_seqlock_if_incomplete,
    _resolve_eff_ct_key,
    _resolve_eff_sandbox_required,
    _resolve_external_tier_c_canary,
    _resolve_promote_context,
    _run_post_swap_canary_or_rollback,
    _run_rollback_and_reset_seqlock,
    _validate_external_tier_c_staged_syntax,
    quarantine_staging,
)
from .sublane_consolidator import (  # noqa: F401
    _assert_no_reparse_in_rel_chain,
    _assert_not_tier_b_forbidden_mutation,
    _collect_tier_b_deletions,
    _collect_tier_b_payloads,
    _enforce_staged_payload_governance,
    _prepare_batch_payloads_and_deletions,
    _verify_broker_tier_b_attestation_strict,
    collect_staged_payloads,
    collect_validated_deletions,
)
from .tensor_session_guard import (  # noqa: F401
    _cleanup_roll_forward_staging,
    _finalize_promotion_records,
    _prune_deleted_parent_dirs,
    _resolve_tensor_nonce_enforce,
    assert_no_active_tensor_session_for_quarantine,
    close_active_tensor_session_post_commit,
    compute_staging_manifest_sha256,
    consolidate_post_commit,
    resolve_slot_path_for_2pc,
    run_git_sync,
    verify_staged_payloads_tensor_session,
)
from .tier_classifier import classify_staging_tier  # noqa: F401


def _finalize_committed_batch(
    root: Path,
    *,
    eff_multi: bool,
    jf: Optional[Path],
    post_consolidate: bool,
    committed: List[Dict[str, Any]],
    deleted: List[str],
    stg_sha: str,
    pre_lock_valid: bool,
    has_valid_gov_token: bool,
    attested_tier_b: bool,
    bl_upd: Optional[Dict[str, Any]],
    exp_bl_sha: Optional[str],
    cleanup_staging: bool,
    staging_dir: Path,
    staging_files: List[Path],
    bid: str,
    norm_lane: Optional[str],
    milestone: Optional[str],
    ct_key: Optional[Union[str, Path]],
    co_swapped_locks: Sequence[str] = (),
    attested_tier_c: bool = False,
) -> Dict[str, Any]:
    finalized_ok = False
    try:
        _prom_attr("_mark_batch_committed_fs", _mark_batch_committed_fs)(
            eff_multi,
            jf,
            post_consolidate=post_consolidate,
            committed=committed,
            deleted=deleted,
            stg_sha=stg_sha,
            pre_lock_valid=pre_lock_valid,
            has_valid_gov_token=has_valid_gov_token,
            attested_tier_b=attested_tier_b,
            bl_upd=bl_upd,
            exp_bl_sha=exp_bl_sha,
            cleanup_staging=cleanup_staging,
            staging_dir=staging_dir,
            staging_files=staging_files,
            co_swapped_locks=co_swapped_locks,
            attested_tier_c=attested_tier_c,
        )
        _prom_attr("_invoke_targeted_purge", _invoke_targeted_purge)(
            _consts._get_facade_attr(
                "_purge_production_bytecode", _canary_mod._purge_production_bytecode
            ),
            root,
            committed,
            deleted,
        )
        res = _prom_attr("_run_post_commit_consolidation", _run_post_commit_consolidation)(
            root,
            bid=bid,
            post_consolidate=post_consolidate,
            norm_lane=norm_lane,
            milestone=milestone,
            committed=committed,
            deleted=deleted,
            stg_sha=stg_sha,
            bl_upd=bl_upd,
            exp_bl_sha=exp_bl_sha,
            ct_key=ct_key,
            pre_lock_valid=pre_lock_valid,
            has_valid_gov_token=has_valid_gov_token,
            attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c,
            pre_refrozen_locks=co_swapped_locks,
        )
        finalized_ok = True
        return res
    finally:
        if not finalized_ok and post_consolidate:
            _prom_attr("_safe_reset_seqlock", _safe_reset_seqlock)(root, ct_key, use_clear=True)


def _verify_preswap_locks_and_canary(
    root: Path,
    batch_targets: List[Tuple[str, Path]],
    *,
    post_commit_consolidate: bool,
    has_valid_gov_token: bool,
    attested_tier_b: bool,
    dry_run: bool,
    to_promote: List[Any],
    validated_deletions: Sequence[Tuple[str, Path]] = (),
    staging_dir: Optional[Path] = None,
    attested_tier_c: bool = False,
) -> None:
    if post_commit_consolidate:
        verify_impacted_locks_pre_swap(
            root,
            [str(rp) for rp, _ in batch_targets],
            has_valid_gov_token=has_valid_gov_token,
            attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c,
            staging_dir=staging_dir,
        )
    run_decisions_preswap_gate(root, to_promote, validated_deletions=validated_deletions)
    if dry_run:
        if _is_unattested_external_tier_c_batch(
            root, batch_targets, to_promote, validated_deletions, staging_dir, attested_tier_c
        ):
            _validate_external_tier_c_staged_syntax(to_promote)
        return
    if not attested_tier_c:
        run_hook_preswap_canary(root, to_promote, validated_deletions=validated_deletions)
    run_golden_core_preswap_canary(
        root, to_promote, validated_deletions=validated_deletions, is_tier_c=attested_tier_c
    )
    _maybe_run_external_tier_c_canary(
        root, batch_targets, to_promote, validated_deletions, staging_dir, attested_tier_c
    )
    run_code_shape_preswap_ratchet(root, to_promote, validated_deletions=validated_deletions)


def _exec_preswap_phase(
    root: Path,
    batch_targets: List[Tuple[str, Path]],
    to_promote: List[Any],
    validated_deletions: List[Tuple[str, Path]],
    *,
    post_commit_consolidate: bool,
    pre_lock_valid: bool,
    has_valid_gov_token: bool,
    attested_tier_b: bool,
    attested_tier_c: bool,
    staging_dir: Path,
    eff_multi: bool,
    norm_lane: Optional[str],
    milestone: Optional[str],
    unchanged: List[str],
    overridden_paths: List[str],
    stg_manifest_sha: str,
    dry_run: bool,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    _verify_preswap_locks_and_canary(
        root,
        batch_targets,
        post_commit_consolidate=post_commit_consolidate,
        has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b,
        attested_tier_c=attested_tier_c,
        dry_run=dry_run,
        to_promote=to_promote,
        validated_deletions=validated_deletions,
        staging_dir=staging_dir,
    )
    if dry_run:
        return _build_dry_run_result(
            milestone,
            to_promote,
            unchanged,
            validated_deletions,
            overridden_paths,
            stg_manifest_sha,
        ), {}
    lock_writes, co_swapped_names, journal_targets = _prepare_preswap_co_swapped_locks(
        root,
        batch_targets,
        to_promote,
        validated_deletions,
        lock_opts={
            "post_commit_consolidate": post_commit_consolidate,
            "pre_lock_valid": pre_lock_valid,
            "has_valid_gov_token": has_valid_gov_token,
            "attested_tier_b": attested_tier_b,
            "attested_tier_c": attested_tier_c,
            "staging_dir": staging_dir,
        },
    )
    batch_id, jf, jr, bd, active_manifest = _begin_promote_journal(
        root, journal_targets, use_multi=eff_multi, norm_lane=norm_lane, milestone=milestone or ""
    )
    seal_backup: List[Optional[Dict[str, Any]]] = [None]
    rollback_cb = _make_batch_rollback_cb(
        active_manifest, eff_multi, jf, jr, bd, root=root, seal_backup=seal_backup
    )
    try:
        _persist_tier_c_snapshot_if_needed(
            root, batch_id, active_manifest, bd, attested_tier_c=attested_tier_c
        )
        flush_pending_batch_nonces()
    except Exception:
        rollback_cb()
        raise
    return None, {
        "lock_writes": lock_writes,
        "co_swapped_names": co_swapped_names,
        "batch_id": batch_id,
        "jf": jf,
        "jr": jr,
        "bd": bd,
        "rollback_cb": rollback_cb,
        "seal_backup": seal_backup,
    }


def _execute_locked_promote_pipeline(
    engine: TwoPhaseCommitEngine,
    root: Path,
    real_root: Path,
    staging_dir: Path,
    staging_files: List[Path],
    deleted_manifest: Path,
    norm_lane: Optional[str],
    *,
    verify_baseline: bool,
    eff_allow_override: bool,
    governance_override_reason: Optional[str],
    overridden_paths: List[str],
    governance_token: Optional[str],
    stg_manifest_sha: str,
    attested_tier_b: bool,
    attested_tier_c: bool,
    broker_conv_id: Optional[str],
    expected_head_seq: Optional[int],
    commit_train_key_path: Optional[Union[str, Path]],
    post_commit_consolidate: bool,
    baseline_metrics_update: Optional[Dict[str, Any]],
    expected_baseline_sha256: Optional[str],
    enforce_replay: bool,
    eff_multi: bool,
    milestone: Optional[str],
    unchanged: List[str],
    dry_run: bool,
    cleanup_staging: bool,
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None,
    precomputed_tier_result: Optional[Dict[str, Any]] = None,
    precomputed_deleted_rels: Optional[Sequence[str]] = None,
    precomputed_deleted_bytes: Optional[bytes] = None,
) -> Tuple[
    Optional[Dict[str, Any]], List[Dict[str, Any]], List[str], Dict[str, Any], Dict[str, Any]
]:
    with governance_batch_nonce_scope(enforce=enforce_replay, defer_commit=True):
        _ratchet_guards._enforce_batch_baseline_ratchet(
            root,
            staging_dir,
            staging_files,
            verify_baseline,
            eff_allow_override,
            governance_override_reason,
            overridden_paths,
            governance_token=governance_token,
            staging_manifest_sha256=stg_manifest_sha,
        )
        validated_deletions, staged_payloads = _prepare_batch_payloads_and_deletions(
            root,
            real_root,
            staging_dir,
            staging_files,
            deleted_manifest,
            attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c,
            allow_governance_override=eff_allow_override,
            governance_override_reason=governance_override_reason,
            overridden_paths=overridden_paths,
            governance_token=governance_token,
            stg_manifest_sha=stg_manifest_sha,
            broker_conv_id=broker_conv_id,
            precomputed_digests=precomputed_digests,
            precomputed_tier_result=precomputed_tier_result,
            precomputed_deleted_rels=precomputed_deleted_rels,
        )
        _verify_in_memory_tensor_payloads(
            root,
            staged_payloads,
            deleted_manifest,
            lane_id=norm_lane,
            staging_dir=staging_dir,
            precomputed_deleted_bytes=precomputed_deleted_bytes,
        )
        _assert_pre_swap_cas_and_subdirs(
            root,
            norm_lane,
            expected_head_seq,
            commit_train_key_path,
            post_consolidate=post_commit_consolidate,
            bl_upd=baseline_metrics_update,
            exp_bl_sha=expected_baseline_sha256,
        )
        to_promote = _filter_to_promote_entries(staged_payloads, unchanged)
        batch_targets: List[Tuple[str, Path]] = [
            (str(rp), pf) for _, rp, pf, _, _ in to_promote
        ] + list(validated_deletions)
        pre_lock_valid, has_valid_gov_token = (
            True,
            bool(overridden_paths) and not any((attested_tier_b, attested_tier_c)),
        )
        dry_res, st = _exec_preswap_phase(
            root,
            batch_targets,
            to_promote,
            validated_deletions,
            post_commit_consolidate=post_commit_consolidate,
            pre_lock_valid=pre_lock_valid,
            has_valid_gov_token=has_valid_gov_token,
            attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c,
            staging_dir=staging_dir,
            eff_multi=eff_multi,
            norm_lane=norm_lane,
            milestone=milestone,
            unchanged=unchanged,
            overridden_paths=overridden_paths,
            stg_manifest_sha=stg_manifest_sha,
            dry_run=dry_run,
        )
        if dry_res is not None:
            return dry_res, [], [], {}, st
    committed, deleted = _apply_fs_writes_under_seqlock(
        engine,
        root,
        real_root,
        to_promote,
        validated_deletions,
        st["rollback_cb"],
        seqlock_opts={
            "use_seqlock": post_commit_consolidate,
            "key_path": commit_train_key_path,
            "lock_writes": st["lock_writes"],
            "seal_backup": st.get("seal_backup"),
        },
    )
    _run_post_swap_canary_or_rollback(
        root,
        attested_tier_c=attested_tier_c,
        rollback_cb=st["rollback_cb"],
        commit_train_key_path=commit_train_key_path,
    )
    cons_res = _finalize_committed_batch(
        root,
        eff_multi=eff_multi,
        jf=st["jf"],
        post_consolidate=post_commit_consolidate,
        committed=committed,
        deleted=deleted,
        stg_sha=stg_manifest_sha,
        pre_lock_valid=pre_lock_valid,
        has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b,
        attested_tier_c=attested_tier_c,
        bl_upd=baseline_metrics_update,
        exp_bl_sha=expected_baseline_sha256,
        cleanup_staging=cleanup_staging,
        staging_dir=staging_dir,
        staging_files=staging_files,
        bid=st["batch_id"],
        norm_lane=norm_lane,
        milestone=milestone,
        ct_key=commit_train_key_path,
        co_swapped_locks=st["co_swapped_names"],
    )
    cleanup_governance_seal_backup((st.get("seal_backup") or [None])[0])
    return None, committed, deleted, cons_res, st


def _classify_broker_tier_and_gate(
    root: Path,
    staging_dir: Path,
    staging_files: List[Path],
    deleted_manifest: Path,
    pre_lock_rels: List[str],
    stg_manifest_sha: str,
    sandbox_report: Any,
    broker_attested: bool,
) -> Optional[Dict[str, Any]]:
    tier = (
        classify_staging_tier(root, pre_lock_rels, staging_dir=staging_dir)
        if (broker_attested and pre_lock_rels and not _is_reparse_point(deleted_manifest))
        else None
    )
    sb_req = _resolve_eff_sandbox_required(
        root,
        staging_dir,
        staging_files,
        deleted_manifest,
        sandbox_report,
        broker_attested,
        precomputed_tier_result=tier,
    )
    _invoke_sandbox_evidence_gate(
        sandbox_report, staging_files, staging_dir, root, stg_manifest_sha, attested_tier_b=sb_req
    )
    return tier


def promote_staging_to_production(
    repo_root: Optional[Union[str, Path]] = None,
    milestone: Optional[str] = None,
    staging_dirname: str = ".staging",
    subdirs: Optional[List[str]] = None,
    git_sync: bool = False,
    verify_baseline: bool = False,
    cleanup_staging: bool = True,
    allow_governance_override: bool = False,
    governance_override_reason: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None,
    governance_token: Optional[str] = None,
    enforce_nonce_replay: bool = True,
    *,
    lane_id: Optional[str] = None,
    expected_head_seq: Optional[int] = None,
    use_multi_journal: bool = False,
    post_commit_consolidate: bool = False,
    commit_train_key_path: Optional[Union[str, Path]] = None,
    baseline_metrics_update: Optional[Dict[str, Any]] = None,
    expected_baseline_sha256: Optional[str] = None,
    dry_run: bool = False,
    attested_tier_b: bool = False,
    broker_conv_id: Optional[str] = None,
    attested_tier_c: bool = False,
    commit_train_dir: Optional[Union[str, Path]] = None,
    key_path: Optional[Union[str, Path]] = None,
    flush_deferred: bool = True,
) -> Dict[str, Any]:
    """Promuove atomicamente i file da .staging/[lanes/<id>/] con Nonce e JournalV3."""
    eff_ct_key = _resolve_eff_ct_key(commit_train_key_path, key_path, commit_train_dir)
    root, real_root, staging_dir, norm_lane, excl_lanes = _resolve_promote_context(
        repo_root, staging_dirname, lane_id
    )
    eff_multi, broker_attested = (
        bool(use_multi_journal or post_commit_consolidate or norm_lane is not None),
        any((attested_tier_b, attested_tier_c)),
    )
    eff_allow_override, unchanged, overridden_paths = (
        (False if broker_attested else bool(allow_governance_override)),
        [],
        [],
    )
    with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=15000, is_path=False):
        _assert_subdirs_and_staging_ready(root, norm_lane, subdirs, staging_dir)
        engine, staging_files, deleted_manifest = _recover_and_scan_staging(
            root, real_root, staging_dir, subdirs, eff_ct_key, dry_run
        )
        deleted_raw_bytes, deleted_rels, del_parse_err = _read_deleted_manifest_once(
            deleted_manifest
        )
        precomputed_digests, stg_manifest_sha = _compute_batch_digests_and_manifest_sha(
            staging_dir,
            staging_files,
            deleted_manifest,
            subdirs,
            excl_lanes,
            deleted_raw_bytes=deleted_raw_bytes,
        )
        pre_lock_rels = _collect_pre_lock_rels(
            staging_files, staging_dir, deleted_manifest, precomputed_deleted_rels=deleted_rels
        )
        precomputed_tier = _classify_broker_tier_and_gate(
            root,
            staging_dir,
            staging_files,
            deleted_manifest,
            pre_lock_rels,
            stg_manifest_sha,
            sandbox_report,
            broker_attested,
        )
        if del_parse_err is not None:
            raise TwoPhaseCommitError(del_parse_err)
        enforce_replay = _resolve_tensor_nonce_enforce(
            root, staging_dir, enforce_nonce_replay, lane_id=norm_lane
        )
        with (
            acquire_impacted_oracle_mutexes(root, pre_lock_rels)
            if (post_commit_consolidate and pre_lock_rels)
            else contextlib.nullcontext()
        ):
            dry_res, committed, deleted, cons_res, st = _execute_locked_promote_pipeline(
                engine,
                root,
                real_root,
                staging_dir,
                staging_files,
                deleted_manifest,
                norm_lane,
                verify_baseline=verify_baseline,
                eff_allow_override=eff_allow_override,
                governance_override_reason=governance_override_reason,
                overridden_paths=overridden_paths,
                governance_token=governance_token,
                stg_manifest_sha=stg_manifest_sha,
                attested_tier_b=bool(attested_tier_b),
                attested_tier_c=bool(attested_tier_c),
                broker_conv_id=broker_conv_id,
                expected_head_seq=expected_head_seq,
                commit_train_key_path=eff_ct_key,
                post_commit_consolidate=post_commit_consolidate,
                baseline_metrics_update=baseline_metrics_update,
                expected_baseline_sha256=expected_baseline_sha256,
                enforce_replay=enforce_replay,
                eff_multi=eff_multi,
                milestone=milestone,
                unchanged=unchanged,
                dry_run=dry_run,
                cleanup_staging=cleanup_staging,
                precomputed_digests=precomputed_digests,
                precomputed_tier_result=precomputed_tier,
                precomputed_deleted_rels=deleted_rels,
                precomputed_deleted_bytes=deleted_raw_bytes,
            )
            if dry_res is not None:
                return dry_res
        effective_git_sync = _finalize_promotion_records(
            root,
            milestone,
            committed,
            deleted,
            overridden_paths,
            governance_override_reason,
            git_sync,
        )
        _cleanup_staging_and_close_journal(
            cleanup_staging,
            staging_dir,
            staging_files,
            deleted_manifest,
            use_multi=eff_multi,
            jf=st["jf"],
            jr=st["jr"],
            bd=st["bd"],
        )
    if flush_deferred and not is_repo_batch_lock_held(root):
        _best_effort_flush_deferred_z2(root)
    return _build_promote_result(
        milestone,
        st["batch_id"],
        committed,
        unchanged,
        deleted,
        meta={
            "effective_git_sync": effective_git_sync,
            "overridden_paths": overridden_paths,
            "norm_lane": norm_lane,
            "cons_res": cons_res,
        },
    )


__all__ = [
    "BatchJournalV2",
    "MultiBatchJournalV3",
    "TwoPhaseCommitError",
    "acquire_impacted_oracle_mutexes",
    "acquire_sorted_oracle_mutexes",
    "assert_no_active_tensor_session_for_quarantine",
    "authorize_governance_override",
    "backup_governance_seal",
    "classify_staging_tier",
    "cleanup_governance_seal_backup",
    "close_active_tensor_session_post_commit",
    "collect_staged_payloads",
    "collect_validated_deletions",
    "compute_crc32",
    "compute_sha256",
    "compute_staging_manifest_sha256",
    "consolidate_post_commit",
    "flush_pending_batch_nonces",
    "get_repo_batch_mutex_name",
    "governance_batch_nonce_scope",
    "is_external_tier_c_batch",
    "is_lane_container_entry",
    "is_nk_proget_online_path",
    "parse_deleted_files_manifest",
    "prepare_refrozen_lock_payloads",
    "promote_staging_to_production",
    "quarantine_staging",
    "read_commit_train_head",
    "resolve_slot_path_for_2pc",
    "resolve_staging_dir",
    "restore_governance_seal_backup",
    "run_code_shape_preswap_ratchet",
    "run_decisions_preswap_gate",
    "run_external_tier_c_preswap_canary",
    "run_git_sync",
    "run_golden_core_preswap_canary",
    "run_hook_preswap_canary",
    "run_post_swap_live_canary",
    "save_durable_rollback_snapshot",
    "set_commit_train_seqlock",
    "validate_staging_json_files",
    "verify_impacted_locks_pre_swap",
    "verify_staged_payloads_tensor_session",
    "write_governance_lock_seal",
]
