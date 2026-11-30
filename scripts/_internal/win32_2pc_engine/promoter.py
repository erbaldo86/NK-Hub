#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Promozione atomica batch da .staging/[lanes/<id>/] alla produzione con Goldilocks Nonce e JournalV3."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import uuid

from _internal.nk_common.commit_train_store import read_commit_train_head, set_commit_train_seqlock  # noqa: F401
from _internal.nk_common.lane_paths import resolve_staging_dir  # noqa: F401
from _internal.nk_common.paths import is_nk_proget_online_path  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401

from . import constants as _consts
from . import staging_guards as _guards
from .canary_preswap import run_hook_preswap_canary
from .constants import TwoPhaseCommitError, compute_crc32, compute_sha256
from .engine import TwoPhaseCommitEngine
from .governance_auth import authorize_governance_override  # noqa: F401
from .io_and_paths import _unlink_with_retry, _win_long_path, get_repo_batch_mutex_name
from .journal import BatchJournalV2
from .journal_multi import MultiBatchJournalV3
from .lock_refreeze import verify_impacted_locks_pre_swap
from .mutex import Win32NamedMutex
from .nonce_store import flush_pending_batch_nonces, governance_batch_nonce_scope
from .post_commit_consolidator import _cleanup_roll_forward_staging, consolidate_post_commit  # noqa: F401
from .promoter_broker_helpers import (  # noqa: F401
    _assert_no_reparse_in_rel_chain,
    _assert_not_tier_b_forbidden_mutation,
    _attach_sandbox_sig_kw,
    _best_effort_flush_deferred_z2,
    _build_dry_run_result,
    _collect_tier_b_deletions,
    _collect_tier_b_payloads,
    _invoke_sandbox_evidence_gate,
    _is_broker_tier_a_only_batch,
    _prepare_batch_payloads_and_deletions,
    _run_post_commit_consolidation,
    _safe_reset_seqlock,
    _verify_broker_tier_b_attestation_strict,
)
from .promoter_helpers import (  # noqa: F401
    _assert_pre_swap_cas_and_subdirs, _assert_repo_not_readonly_online, _build_promote_result,
    _collect_staged_json_to_validate, _filter_to_promote_entries, _invoke_targeted_purge,
    _resolve_promote_context, _verify_in_memory_tensor_payloads, collect_staged_payloads,
    collect_validated_deletions, run_git_sync,
)
from .promoter_journal_helpers import (  # noqa: F401
    _begin_promote_journal, _clear_orphaned_seqlock, _close_promote_journal,
    _mark_batch_committed_fs, _recover_multi_batches_fail_closed, verify_broker_tier_b_attestation,
)
from .tensor_session_guard import (
    _finalize_promotion_records, _prune_deleted_parent_dirs, _resolve_tensor_nonce_enforce,
    close_active_tensor_session_post_commit, compute_staging_manifest_sha256,
    resolve_slot_path_for_2pc, verify_staged_payloads_tensor_session,  # noqa: F401
)
from .tier_classifier import classify_staging_tier  # noqa: F401


def _apply_fs_writes_and_deletes(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path,
    to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]], rollback_cb: Any,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    committed, deleted, failed = [], [], []
    for _stg_file, rel_path, prod_file, stg_bytes, stg_sha in to_promote:
        try:
            verdict = engine.atomic_write(prod_file, stg_bytes)
        except Exception as exc:
            failed.append({"relative_path": str(rel_path), "reason": str(exc), "tx_id": "tx_exception"})
            break
        if verdict.verdict == "COMMIT":
            committed.append({
                "relative_path": str(rel_path), "committed_path": verdict.committed_path,
                "sha256": stg_sha, "tx_id": verdict.transaction_id, "execution_time_ms": verdict.execution_time_ms,
            })
        else:
            failed.append({"relative_path": str(rel_path), "reason": verdict.reason, "tx_id": verdict.transaction_id})
            break
    if failed:
        rollback_cb()
        raise TwoPhaseCommitError(f"2PC Promotion aborted and rolled back: {len(failed)} files failed: {failed}")
    deleted_parents: List[Path] = []
    try:
        for _rel_del, del_target in validated_deletions:
            del_lp = _win_long_path(del_target)
            if del_lp.exists() and del_lp.is_file():
                del_bytes = del_lp.read_bytes()
                del_tx_id = f"tx_del_{uuid.uuid4().hex[:12]}"
                with Win32NamedMutex(del_target, timeout_ms=5000):
                    engine.wal.write_wal(
                        tx_id=del_tx_id, target_path=del_target, staging_path=del_target,
                        payload_sha256=compute_sha256(del_bytes), payload_crc32=compute_crc32(del_bytes), state="COMMITTED",
                    )
                    _unlink_with_retry(del_target)
                    engine.wal.purge_wal(del_target, del_tx_id)
                deleted.append(del_target.relative_to(root).as_posix())
                deleted_parents.append(del_target.parent)
        _prune_deleted_parent_dirs(deleted_parents, root, real_root)
    except Exception as exc:
        rollback_cb()
        raise TwoPhaseCommitError(f"2PC Deletion aborted and rolled back: {exc}") from exc
    return committed, deleted


def _apply_fs_writes_under_seqlock(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path,
    to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]], rollback_cb: Any,
    *, use_seqlock: bool, key_path: Optional[Union[str, Path]],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    if not use_seqlock:
        return _apply_fs_writes_and_deletes(engine, root, real_root, to_promote, validated_deletions, rollback_cb)
    set_commit_train_seqlock(root, writing=True, key_path=key_path)
    try:
        return _apply_fs_writes_and_deletes(engine, root, real_root, to_promote, validated_deletions, rollback_cb)
    except Exception:
        _safe_reset_seqlock(root, key_path, use_clear=False)
        raise


def _finalize_committed_batch(
    root: Path, *, eff_multi: bool, jf: Optional[Path], post_consolidate: bool, committed: List[Dict[str, Any]],
    deleted: List[str], stg_sha: str, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool,
    bl_upd: Optional[Dict[str, Any]], exp_bl_sha: Optional[str], cleanup_staging: bool, staging_dir: Path,
    staging_files: List[Path], bid: str, norm_lane: Optional[str], milestone: Optional[str], ct_key: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    """Marca COMMITTED_FS, esegue purge bytecode e consolidamento pulendo seqlock su eccezione."""
    try:
        _mark_batch_committed_fs(
            eff_multi, jf, post_consolidate=post_consolidate, committed=committed, deleted=deleted, stg_sha=stg_sha,
            pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
            bl_upd=bl_upd, exp_bl_sha=exp_bl_sha, cleanup_staging=cleanup_staging, staging_dir=staging_dir, staging_files=staging_files,
        )
        _invoke_targeted_purge(_consts._get_facade_attr("_purge_production_bytecode", _guards._purge_production_bytecode), root, committed, deleted)
        return _run_post_commit_consolidation(
            root, bid=bid, post_consolidate=post_consolidate, norm_lane=norm_lane, milestone=milestone, committed=committed,
            deleted=deleted, stg_sha=stg_sha, bl_upd=bl_upd, exp_bl_sha=exp_bl_sha, ct_key=ct_key,
            pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
        )
    except Exception:
        if post_consolidate:
            _safe_reset_seqlock(root, ct_key, use_clear=True)
        raise


def _verify_preswap_locks_and_canary(
    root: Path, batch_targets: List[Tuple[str, Path]], *, post_commit_consolidate: bool,
    has_valid_gov_token: bool, attested_tier_b: bool, dry_run: bool, to_promote: List[Any],
    validated_deletions: Sequence[Tuple[str, Path]] = (), staging_dir: Optional[Path] = None,
) -> None:
    if post_commit_consolidate:
        verify_impacted_locks_pre_swap(
            root, [str(rp) for rp, _ in batch_targets],
            has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, staging_dir=staging_dir,
        )
    if not dry_run:
        run_hook_preswap_canary(root, to_promote, validated_deletions=validated_deletions)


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


def promote_staging_to_production(
    repo_root: Optional[Union[str, Path]] = None, milestone: Optional[str] = None, staging_dirname: str = ".staging",
    subdirs: Optional[List[str]] = None, git_sync: bool = False, verify_baseline: bool = False, cleanup_staging: bool = True,
    allow_governance_override: bool = False, governance_override_reason: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None, governance_token: Optional[str] = None,
    enforce_nonce_replay: bool = True, *, lane_id: Optional[str] = None, expected_head_seq: Optional[int] = None,
    use_multi_journal: bool = False, post_commit_consolidate: bool = False, commit_train_key_path: Optional[Union[str, Path]] = None,
    baseline_metrics_update: Optional[Dict[str, Any]] = None, expected_baseline_sha256: Optional[str] = None,
    dry_run: bool = False, attested_tier_b: bool = False, broker_conv_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Promuove in modo atomico i file da .staging/[lanes/<id>/] con Goldilocks Nonce e JournalV3."""
    root, real_root, staging_dir, norm_lane, excl_lanes = _resolve_promote_context(repo_root, staging_dirname, lane_id)
    eff_multi = bool(use_multi_journal or post_commit_consolidate or norm_lane is not None)
    eff_allow_override = False if attested_tier_b else bool(allow_governance_override)
    unchanged, overridden_paths = [], []

    with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=15000, is_path=False):
        _assert_subdirs_and_staging_ready(root, norm_lane, subdirs, staging_dir)
        engine, staging_files, deleted_manifest = _recover_and_scan_staging(
            root, real_root, staging_dir, subdirs, commit_train_key_path, dry_run,
        )

        stg_manifest_sha = compute_staging_manifest_sha256(staging_dir, exclude_lanes=excl_lanes)
        eff_sandbox_required = _resolve_eff_sandbox_required(
            root, staging_dir, staging_files, deleted_manifest, sandbox_report, bool(attested_tier_b),
        )
        _invoke_sandbox_evidence_gate(
            sandbox_report, staging_files, staging_dir, root, stg_manifest_sha,
            attested_tier_b=eff_sandbox_required,
        )
        enforce_replay = _resolve_tensor_nonce_enforce(root, staging_dir, enforce_nonce_replay, lane_id=norm_lane)

        with governance_batch_nonce_scope(enforce=enforce_replay, defer_commit=True):
            _guards._enforce_batch_baseline_ratchet(
                root, staging_dir, staging_files, verify_baseline, eff_allow_override,
                governance_override_reason, overridden_paths, governance_token=governance_token, staging_manifest_sha256=stg_manifest_sha,
            )
            validated_deletions, staged_payloads = _prepare_batch_payloads_and_deletions(
                root, real_root, staging_dir, staging_files, deleted_manifest,
                attested_tier_b=bool(attested_tier_b), allow_governance_override=eff_allow_override,
                governance_override_reason=governance_override_reason, overridden_paths=overridden_paths,
                governance_token=governance_token, stg_manifest_sha=stg_manifest_sha, broker_conv_id=broker_conv_id,
            )
            _verify_in_memory_tensor_payloads(root, staged_payloads, deleted_manifest, lane_id=norm_lane, staging_dir=staging_dir)
            _assert_pre_swap_cas_and_subdirs(
                root, norm_lane, expected_head_seq, commit_train_key_path,
                post_consolidate=post_commit_consolidate, bl_upd=baseline_metrics_update, exp_bl_sha=expected_baseline_sha256,
            )

            to_promote = _filter_to_promote_entries(staged_payloads, unchanged)
            batch_targets: List[Tuple[str, Path]] = [(str(rp), pf) for _, rp, pf, _, _ in to_promote] + list(validated_deletions)
            pre_lock_valid, has_valid_gov_token = True, bool(overridden_paths) and not attested_tier_b
            _verify_preswap_locks_and_canary(
                root, batch_targets, post_commit_consolidate=post_commit_consolidate,
                has_valid_gov_token=has_valid_gov_token, attested_tier_b=bool(attested_tier_b),
                dry_run=dry_run, to_promote=to_promote, validated_deletions=validated_deletions, staging_dir=staging_dir,
            )
            if dry_run:
                return _build_dry_run_result(milestone, to_promote, unchanged, validated_deletions, overridden_paths, stg_manifest_sha)
            batch_id, jf, jr, bd, active_manifest = _begin_promote_journal(root, batch_targets, use_multi=eff_multi, norm_lane=norm_lane, milestone=milestone or "")

            def _rollback_batch() -> None:
                if active_manifest is None:
                    return
                ok_rb = False
                try:
                    BatchJournalV2.rollback_from_manifest(active_manifest, bd)
                    ok_rb = True
                finally:
                    if ok_rb and eff_multi and jf is not None:
                        MultiBatchJournalV3.cleanup_batch(jf, bd)
                    elif ok_rb and jr is not None:
                        BatchJournalV2.cleanup_journal(jr, bd)

            try:
                flush_pending_batch_nonces()
            except Exception:
                _rollback_batch()
                raise

        committed, deleted = _apply_fs_writes_under_seqlock(
            engine, root, real_root, to_promote, validated_deletions, _rollback_batch,
            use_seqlock=post_commit_consolidate, key_path=commit_train_key_path,
        )
        cons_res = _finalize_committed_batch(
            root, eff_multi=eff_multi, jf=jf, post_consolidate=post_commit_consolidate,
            committed=committed, deleted=deleted, stg_sha=stg_manifest_sha,
            pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=bool(attested_tier_b),
            bl_upd=baseline_metrics_update, exp_bl_sha=expected_baseline_sha256,
            cleanup_staging=cleanup_staging, staging_dir=staging_dir, staging_files=staging_files,
            bid=batch_id, norm_lane=norm_lane, milestone=milestone, ct_key=commit_train_key_path,
        )
        effective_git_sync = _finalize_promotion_records(root, milestone, committed, deleted, overridden_paths, governance_override_reason, git_sync)
        _cleanup_staging_and_close_journal(
            cleanup_staging, staging_dir, staging_files, deleted_manifest,
            use_multi=eff_multi, jf=jf, jr=jr, bd=bd,
        )

    _best_effort_flush_deferred_z2(root)
    return _build_promote_result(milestone, batch_id, committed, unchanged, deleted, effective_git_sync, overridden_paths, norm_lane, cons_res)
