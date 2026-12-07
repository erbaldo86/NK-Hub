#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Promozione atomica batch da .staging/[lanes/<id>/] alla produzione con Goldilocks Nonce e JournalV3."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import read_commit_train_head, set_commit_train_seqlock  # noqa: F401
from _internal.nk_common.lane_paths import resolve_staging_dir  # noqa: F401
from _internal.nk_common.paths import is_nk_proget_online_path  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401

from . import constants as _consts
from . import staging_guards as _guards
from .canary_preswap import run_golden_core_preswap_canary, run_hook_preswap_canary, run_post_swap_live_canary  # noqa: F401
from .constants import TwoPhaseCommitError, compute_crc32, compute_sha256  # noqa: F401
from .engine import TwoPhaseCommitEngine
from .governance_auth import authorize_governance_override  # noqa: F401
from .io_and_paths import get_repo_batch_mutex_name
from .journal import BatchJournalV2  # noqa: F401
from .journal_multi import MultiBatchJournalV3  # noqa: F401
from .lock_refreeze import acquire_impacted_oracle_mutexes, acquire_sorted_oracle_mutexes, prepare_refrozen_lock_payloads, verify_impacted_locks_pre_swap  # noqa: F401
from .mutex import Win32NamedMutex
from .nonce_store import flush_pending_batch_nonces, governance_batch_nonce_scope
from .post_commit_consolidator import _cleanup_roll_forward_staging, consolidate_post_commit  # noqa: F401
from .promoter_broker_helpers import (  # noqa: F401
    _assert_no_reparse_in_rel_chain, _assert_not_tier_b_forbidden_mutation, _attach_sandbox_sig_kw,
    _best_effort_flush_deferred_z2, _build_dry_run_result, _collect_tier_b_deletions, _collect_tier_b_payloads,
    _invoke_sandbox_evidence_gate, _is_broker_tier_a_only_batch, _prepare_batch_payloads_and_deletions,
    _run_post_commit_consolidation, _safe_reset_seqlock, _verify_broker_tier_b_attestation_strict,
)
from .promoter_helpers import (  # noqa: F401
    _assert_pre_swap_cas_and_subdirs, _assert_repo_not_readonly_online, _build_promote_result,
    _collect_staged_json_to_validate, _filter_to_promote_entries, _invoke_targeted_purge,
    _resolve_promote_context, _verify_in_memory_tensor_payloads, collect_staged_payloads,
    collect_validated_deletions, run_git_sync,
)
from .promoter_journal_helpers import (  # noqa: F401
    _begin_promote_journal, _clear_orphaned_seqlock, _close_promote_journal,
    _mark_batch_committed_fs, _recover_multi_batches_fail_closed,
)
from .promoter_swap_helpers import (  # noqa: F401
    _apply_fs_writes_and_deletes, _apply_fs_writes_under_seqlock, _apply_lock_co_swaps,
    _finalize_committed_batch, _make_batch_rollback_cb, _reset_seqlock_if_incomplete,
    _run_post_swap_canary_or_rollback, _run_rollback_and_reset_seqlock,
)
from .rollback_snapshots import save_durable_rollback_snapshot
from .tensor_session_guard import (  # noqa: F401
    _finalize_promotion_records, _resolve_tensor_nonce_enforce,
    close_active_tensor_session_post_commit, compute_staging_manifest_sha256,
    resolve_slot_path_for_2pc, verify_staged_payloads_tensor_session,
)
from .tier_classifier import classify_staging_tier  # noqa: F401


def _verify_preswap_locks_and_canary(
    root: Path, batch_targets: List[Tuple[str, Path]], *, post_commit_consolidate: bool,
    has_valid_gov_token: bool, attested_tier_b: bool, dry_run: bool, to_promote: List[Any],
    validated_deletions: Sequence[Tuple[str, Path]] = (), staging_dir: Optional[Path] = None,
    attested_tier_c: bool = False,
) -> None:
    if post_commit_consolidate:
        verify_impacted_locks_pre_swap(
            root, [str(rp) for rp, _ in batch_targets],
            has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c, staging_dir=staging_dir,
        )
    if not dry_run:
        run_hook_preswap_canary(root, to_promote, validated_deletions=validated_deletions)
        run_golden_core_preswap_canary(root, to_promote, validated_deletions=validated_deletions, is_tier_c=attested_tier_c)


def _recover_and_scan_staging(
    root: Path, real_root: Path, staging_dir: Path, subdirs: Optional[List[str]],
    commit_train_key_path: Optional[Union[str, Path]], dry_run: bool,
) -> Tuple[TwoPhaseCommitEngine, List[Path], Path]:
    engine = TwoPhaseCommitEngine()
    engine.wal.repo_root = real_root
    v3_norms = _recover_multi_batches_fail_closed(root, commit_train_key_path)
    engine.wal.recover(root, stale_age_sec=60.0, pre_rolled_back_norms=v3_norms)
    if not dry_run:
        _safe_reset_seqlock(root, commit_train_key_path, use_clear=True)
    staging_files = _consts._get_facade_attr("_scan_staging_canonical", _guards._scan_staging_canonical)(staging_dir, real_root, subdirs=subdirs)
    deleted_manifest = staging_dir / ".deleted_files.json"
    all_stg_json = _collect_staged_json_to_validate(staging_files, deleted_manifest, real_root, staging_dir)
    json_ok, json_errors = _consts._get_facade_attr("validate_staging_json_files", _guards.validate_staging_json_files)(staging_dir, all_stg_json)
    if not json_ok:
        raise TwoPhaseCommitError(f"Validazione JSON pre-commit fallita in staging: {json_errors}")
    return engine, staging_files, deleted_manifest


def _assert_subdirs_and_staging_ready(
    root: Path, norm_lane: Optional[str], subdirs: Optional[List[str]], staging_dir: Path,
) -> None:
    if subdirs and resolve_slot_path_for_2pc(root, lane_id=norm_lane).exists():
        raise TwoPhaseCommitError("Promozione parziale subdirs vietata con sessione Tensor-RSI attiva.")
    if not staging_dir.exists():
        raise FileNotFoundError(f"Staging directory does not exist: {staging_dir}")


def _cleanup_staging_and_close_journal(
    cleanup_staging: bool, staging_dir: Path, staging_files: List[Path], deleted_manifest: Path,
    *, use_multi: bool, jf: Optional[Path], jr: Optional[Path], bd: Optional[Path],
) -> None:
    if cleanup_staging:
        _consts._get_facade_attr("_cleanup_promoted_staging", _guards._cleanup_promoted_staging)(
            staging_dir=staging_dir, promoted_files=staging_files,
            deleted_manifest=deleted_manifest if deleted_manifest.exists() else None,
        )
    _close_promote_journal(use_multi=use_multi, jf=jf, jr=jr, bd=bd)


def _resolve_eff_sandbox_required(
    root: Path, staging_dir: Path, staging_files: List[Path], deleted_manifest: Path,
    sandbox_report: Any, attested_tier_b: bool,
) -> bool:
    if attested_tier_b and sandbox_report is None and _is_broker_tier_a_only_batch(root, staging_dir, staging_files, deleted_manifest):
        return False
    return bool(attested_tier_b)


def _collect_pre_lock_rels(
    staging_files: Sequence[Path], staging_dir: Path, deleted_manifest: Path,
) -> List[str]:
    rels = [p.relative_to(staging_dir).as_posix() for p in staging_files]
    if deleted_manifest.is_file():
        try:
            rels.extend(parse_deleted_files_manifest(deleted_manifest))
        except ValueError:
            pass
    return rels


def _prepare_preswap_co_swapped_locks(
    root: Path, batch_targets: List[Tuple[str, Path]],
    to_promote: List[Tuple[Path, Path, Path, bytes, str]], validated_deletions: Sequence[Tuple[str, Path]],
    *, post_commit_consolidate: bool, pre_lock_valid: bool, has_valid_gov_token: bool,
    attested_tier_b: bool, staging_dir: Path, attested_tier_c: bool = False,
) -> Tuple[List[Tuple[str, str, Path, bytes, str]], List[str], List[Tuple[str, Path]]]:
    if not (post_commit_consolidate and batch_targets):
        return [], [], list(batch_targets)
    prepared = prepare_refrozen_lock_payloads(
        root, [(rp.as_posix(), stg_bytes) for _, rp, _, stg_bytes, _ in to_promote], [rd for rd, _ in validated_deletions],
        pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
        attested_tier_c=attested_tier_c, staging_dir=staging_dir,
    )
    co_names = [lk_name for lk_name, _, _, _, _ in prepared]
    return prepared, co_names, list(batch_targets) + [(lk_rel, lk_file) for _, lk_rel, lk_file, _, _ in prepared]


def _persist_tier_c_snapshot_if_needed(
    root: Path, batch_id: str, active_manifest: Optional[Dict[str, Any]], bd: Optional[Path], *, attested_tier_c: bool,
) -> None:
    if attested_tier_c and active_manifest is not None and bd is not None:
        save_durable_rollback_snapshot(root, batch_id, active_manifest, bd)


def _prepare_pre_swap_validated_batch(
    root: Path, real_root: Path, staging_dir: Path, staging_files: List[Path],
    deleted_manifest: Path, norm_lane: Optional[str], *, verify_baseline: bool,
    eff_allow_override: bool, governance_override_reason: Optional[str],
    overridden_paths: List[str], governance_token: Optional[str],
    stg_manifest_sha: str, attested_tier_b: bool, attested_tier_c: bool,
    broker_conv_id: Optional[str], expected_head_seq: Optional[int],
    commit_train_key_path: Optional[Union[str, Path]], post_commit_consolidate: bool,
    baseline_metrics_update: Optional[Dict[str, Any]], expected_baseline_sha256: Optional[str],
) -> Tuple[List[Tuple[str, Path]], List[Tuple[Path, Path, Path, bytes, str]]]:
    _guards._enforce_batch_baseline_ratchet(
        root, staging_dir, staging_files, verify_baseline, eff_allow_override,
        governance_override_reason, overridden_paths, governance_token=governance_token, staging_manifest_sha256=stg_manifest_sha,
    )
    validated_deletions, staged_payloads = _prepare_batch_payloads_and_deletions(
        root, real_root, staging_dir, staging_files, deleted_manifest,
        attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c,
        allow_governance_override=eff_allow_override, governance_override_reason=governance_override_reason,
        overridden_paths=overridden_paths, governance_token=governance_token,
        stg_manifest_sha=stg_manifest_sha, broker_conv_id=broker_conv_id,
    )
    _verify_in_memory_tensor_payloads(root, staged_payloads, deleted_manifest, lane_id=norm_lane, staging_dir=staging_dir)
    _assert_pre_swap_cas_and_subdirs(
        root, norm_lane, expected_head_seq, commit_train_key_path,
        post_consolidate=post_commit_consolidate, bl_upd=baseline_metrics_update, exp_bl_sha=expected_baseline_sha256,
    )
    return validated_deletions, staged_payloads


def _exec_preswap_phase(
    root: Path, batch_targets: List[Tuple[str, Path]], to_promote: List[Any],
    validated_deletions: List[Tuple[str, Path]], *, post_commit_consolidate: bool,
    pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool,
    attested_tier_c: bool, staging_dir: Path, eff_multi: bool, norm_lane: Optional[str],
    milestone: Optional[str], unchanged: List[str], overridden_paths: List[str], stg_manifest_sha: str,
    dry_run: bool,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    _verify_preswap_locks_and_canary(
        root, batch_targets, post_commit_consolidate=post_commit_consolidate, has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, dry_run=dry_run, to_promote=to_promote,
        validated_deletions=validated_deletions, staging_dir=staging_dir,
    )
    if dry_run:
        return _build_dry_run_result(milestone, to_promote, unchanged, validated_deletions, overridden_paths, stg_manifest_sha), {}
    lock_writes, co_swapped_names, journal_targets = _prepare_preswap_co_swapped_locks(
        root, batch_targets, to_promote, validated_deletions, post_commit_consolidate=post_commit_consolidate,
        pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
        attested_tier_c=attested_tier_c, staging_dir=staging_dir,
    )
    batch_id, jf, jr, bd, active_manifest = _begin_promote_journal(root, journal_targets, use_multi=eff_multi, norm_lane=norm_lane, milestone=milestone or "")
    rollback_cb = _make_batch_rollback_cb(active_manifest, eff_multi, jf, jr, bd)
    try:
        _persist_tier_c_snapshot_if_needed(root, batch_id, active_manifest, bd, attested_tier_c=attested_tier_c)
        flush_pending_batch_nonces()
    except Exception:
        rollback_cb()
        raise
    return None, {
        "lock_writes": lock_writes, "co_swapped_names": co_swapped_names,
        "batch_id": batch_id, "jf": jf, "jr": jr, "bd": bd, "rollback_cb": rollback_cb,
    }


def _execute_locked_promote_pipeline(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path, staging_dir: Path, staging_files: List[Path],
    deleted_manifest: Path, norm_lane: Optional[str], *, verify_baseline: bool, eff_allow_override: bool,
    governance_override_reason: Optional[str], overridden_paths: List[str], governance_token: Optional[str],
    stg_manifest_sha: str, attested_tier_b: bool, attested_tier_c: bool, broker_conv_id: Optional[str],
    expected_head_seq: Optional[int], commit_train_key_path: Optional[Union[str, Path]],
    post_commit_consolidate: bool, baseline_metrics_update: Optional[Dict[str, Any]],
    expected_baseline_sha256: Optional[str], enforce_replay: bool, eff_multi: bool,
    milestone: Optional[str], unchanged: List[str], dry_run: bool, cleanup_staging: bool,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], List[str], Dict[str, Any], Dict[str, Any]]:
    with governance_batch_nonce_scope(enforce=enforce_replay, defer_commit=True):
        validated_deletions, staged_payloads = _prepare_pre_swap_validated_batch(
            root, real_root, staging_dir, staging_files, deleted_manifest, norm_lane, verify_baseline=verify_baseline,
            eff_allow_override=eff_allow_override, governance_override_reason=governance_override_reason,
            overridden_paths=overridden_paths, governance_token=governance_token, stg_manifest_sha=stg_manifest_sha,
            attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, broker_conv_id=broker_conv_id,
            expected_head_seq=expected_head_seq, commit_train_key_path=commit_train_key_path,
            post_commit_consolidate=post_commit_consolidate, baseline_metrics_update=baseline_metrics_update,
            expected_baseline_sha256=expected_baseline_sha256,
        )
        to_promote = _filter_to_promote_entries(staged_payloads, unchanged)
        batch_targets: List[Tuple[str, Path]] = [(str(rp), pf) for _, rp, pf, _, _ in to_promote] + list(validated_deletions)
        pre_lock_valid, has_valid_gov_token = True, bool(overridden_paths) and not any((attested_tier_b, attested_tier_c))
        dry_res, st = _exec_preswap_phase(
            root, batch_targets, to_promote, validated_deletions, post_commit_consolidate=post_commit_consolidate,
            pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c, staging_dir=staging_dir, eff_multi=eff_multi, norm_lane=norm_lane,
            milestone=milestone, unchanged=unchanged, overridden_paths=overridden_paths, stg_manifest_sha=stg_manifest_sha, dry_run=dry_run,
        )
        if dry_res is not None:
            return dry_res, [], [], {}, st
    committed, deleted = _apply_fs_writes_under_seqlock(
        engine, root, real_root, to_promote, validated_deletions, st["rollback_cb"],
        use_seqlock=post_commit_consolidate, key_path=commit_train_key_path, lock_writes=st["lock_writes"],
    )
    _run_post_swap_canary_or_rollback(
        root, attested_tier_c=attested_tier_c, rollback_cb=st["rollback_cb"], commit_train_key_path=commit_train_key_path,
    )
    cons_res = _finalize_committed_batch(
        root, eff_multi=eff_multi, jf=st["jf"], post_consolidate=post_commit_consolidate, committed=committed, deleted=deleted,
        stg_sha=stg_manifest_sha, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, bl_upd=baseline_metrics_update,
        exp_bl_sha=expected_baseline_sha256, cleanup_staging=cleanup_staging, staging_dir=staging_dir,
        staging_files=staging_files, bid=st["batch_id"], norm_lane=norm_lane, milestone=milestone,
        ct_key=commit_train_key_path, co_swapped_locks=st["co_swapped_names"],
    )
    return None, committed, deleted, cons_res, st


def promote_staging_to_production(
    repo_root: Optional[Union[str, Path]] = None, milestone: Optional[str] = None, staging_dirname: str = ".staging",
    subdirs: Optional[List[str]] = None, git_sync: bool = False, verify_baseline: bool = False, cleanup_staging: bool = True,
    allow_governance_override: bool = False, governance_override_reason: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None, governance_token: Optional[str] = None,
    enforce_nonce_replay: bool = True, *, lane_id: Optional[str] = None, expected_head_seq: Optional[int] = None,
    use_multi_journal: bool = False, post_commit_consolidate: bool = False, commit_train_key_path: Optional[Union[str, Path]] = None,
    baseline_metrics_update: Optional[Dict[str, Any]] = None, expected_baseline_sha256: Optional[str] = None,
    dry_run: bool = False, attested_tier_b: bool = False, broker_conv_id: Optional[str] = None,
    attested_tier_c: bool = False,
) -> Dict[str, Any]:
    """Promuove in modo atomico i file da .staging/[lanes/<id>/] con Goldilocks Nonce e JournalV3."""
    root, real_root, staging_dir, norm_lane, excl_lanes = _resolve_promote_context(repo_root, staging_dirname, lane_id)
    eff_multi = bool(use_multi_journal or post_commit_consolidate or norm_lane is not None)
    broker_attested = any((attested_tier_b, attested_tier_c))
    eff_allow_override = False if broker_attested else bool(allow_governance_override)
    unchanged, overridden_paths = [], []

    with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=15000, is_path=False):
        _assert_subdirs_and_staging_ready(root, norm_lane, subdirs, staging_dir)
        engine, staging_files, deleted_manifest = _recover_and_scan_staging(
            root, real_root, staging_dir, subdirs, commit_train_key_path, dry_run,
        )
        stg_manifest_sha = compute_staging_manifest_sha256(staging_dir, exclude_lanes=excl_lanes)
        eff_sandbox_required = _resolve_eff_sandbox_required(
            root, staging_dir, staging_files, deleted_manifest, sandbox_report, broker_attested,
        )
        _invoke_sandbox_evidence_gate(sandbox_report, staging_files, staging_dir, root, stg_manifest_sha, attested_tier_b=eff_sandbox_required)
        enforce_replay = _resolve_tensor_nonce_enforce(root, staging_dir, enforce_nonce_replay, lane_id=norm_lane)
        pre_lock_rels = _collect_pre_lock_rels(staging_files, staging_dir, deleted_manifest)
        oracle_lock_ctx = acquire_impacted_oracle_mutexes(root, pre_lock_rels) if (post_commit_consolidate and pre_lock_rels) else contextlib.nullcontext()
        with oracle_lock_ctx:
            dry_res, committed, deleted, cons_res, st = _execute_locked_promote_pipeline(
                engine, root, real_root, staging_dir, staging_files, deleted_manifest, norm_lane,
                verify_baseline=verify_baseline, eff_allow_override=eff_allow_override,
                governance_override_reason=governance_override_reason, overridden_paths=overridden_paths,
                governance_token=governance_token, stg_manifest_sha=stg_manifest_sha,
                attested_tier_b=bool(attested_tier_b), attested_tier_c=bool(attested_tier_c),
                broker_conv_id=broker_conv_id, expected_head_seq=expected_head_seq, commit_train_key_path=commit_train_key_path,
                post_commit_consolidate=post_commit_consolidate, baseline_metrics_update=baseline_metrics_update,
                expected_baseline_sha256=expected_baseline_sha256, enforce_replay=enforce_replay, eff_multi=eff_multi,
                milestone=milestone, unchanged=unchanged, dry_run=dry_run, cleanup_staging=cleanup_staging,
            )
            if dry_res is not None:
                return dry_res
        effective_git_sync = _finalize_promotion_records(root, milestone, committed, deleted, overridden_paths, governance_override_reason, git_sync)
        _cleanup_staging_and_close_journal(cleanup_staging, staging_dir, staging_files, deleted_manifest, use_multi=eff_multi, jf=st["jf"], jr=st["jr"], bd=st["bd"])

    _best_effort_flush_deferred_z2(root)
    return _build_promote_result(milestone, st["batch_id"], committed, unchanged, deleted, effective_git_sync, overridden_paths, norm_lane, cons_res)
