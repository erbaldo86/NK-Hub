#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Promozione atomica batch da .staging/[lanes/<id>/] alla produzione con Goldilocks Nonce e JournalV3."""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import read_commit_train_head, set_commit_train_seqlock  # noqa: F401
from _internal.nk_common.governance_seal import (
    backup_governance_seal, cleanup_governance_seal_backup, restore_governance_seal_backup, write_governance_lock_seal,
)
from _internal.nk_common.io import canonical_json_bytes, is_lane_container_entry
from _internal.nk_common.nvme_storage_guards import is_repo_batch_lock_held
from _internal.nk_common.paths import is_nk_proget_online_path, resolve_staging_dir
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest, parse_deleted_files_manifest_bytes

from _internal.win32_2pc_engine import TwoPhaseCommitEngine
from . import canary_preswap as _canary_mod
from . import constants as _consts
from . import guards_ratchet as _ratchet_guards
from . import hooks_canary_validator as _hooks_canary_mod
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
from .governance_auth import authorize_governance_override, flush_pending_batch_nonces, governance_batch_nonce_scope  # noqa: F401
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
from .lock_refreeze import acquire_impacted_oracle_mutexes, acquire_sorted_oracle_mutexes, prepare_refrozen_lock_payloads, verify_impacted_locks_pre_swap  # noqa: F401
from .mutex import Win32NamedMutex
from .preswap_adr_gate import is_external_tier_c_batch, run_decisions_preswap_gate  # noqa: F401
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

_ORIG_EXT_CANARY = run_external_tier_c_preswap_canary


def _resolve_external_tier_c_canary() -> Any:
    prom_ext = _prom_attr("run_external_tier_c_preswap_canary", run_external_tier_c_preswap_canary)
    if prom_ext is not _ORIG_EXT_CANARY:
        return prom_ext
    return _canary_mod.run_external_tier_c_preswap_canary


def _prom_attr(name: str, default: Any) -> Any:
    """Risolve attributi eventualmente monkeypatchati sul modulo promoter."""
    for mod_name in ("_internal.win32_2pc_engine.promoter", "scripts._internal.win32_2pc_engine.promoter"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return default


def _assert_repo_not_readonly_online(root: Path, real_root: Path, staging_dir: Path) -> None:
    for cand in (root, real_root, staging_dir):
        if is_nk_proget_online_path(cand):
            raise TwoPhaseCommitError(f"[NK_PROGET_ONLINE_READONLY] Promozione 2PC vietata sul mirror read-only: {root}")


def _resolve_promote_context(repo_root: Optional[Union[str, Path]], staging_dirname: str, lane_id: Optional[str]) -> Tuple[Path, Path, Path, Optional[str], bool]:
    root = _resolve_repo_root(repo_root)
    real_root = Path(os.path.realpath(str(root)))
    staging_dir, norm_lane = resolve_staging_dir(root, lane_id=lane_id, staging_dir=(None if (lane_id is not None and staging_dirname == ".staging") else staging_dirname))
    _assert_repo_not_readonly_online(root, real_root, staging_dir)
    return root, real_root, staging_dir, norm_lane, (norm_lane is None and staging_dir.name == ".staging")


def _collect_staged_json_to_validate(staging_files: List[Path], deleted_manifest: Path, real_root: Path, staging_dir: Path) -> List[Path]:
    all_stg_json = [p for p in staging_files if p.suffix.lower() == ".json"]
    if deleted_manifest.exists() and deleted_manifest.is_file():
        _assert_no_external_reparse(deleted_manifest, real_root, stop_at=staging_dir)
        all_stg_json.append(deleted_manifest)
    return all_stg_json


def _build_promote_result(
    milestone: Optional[str], batch_id: str, committed: List[Dict[str, Any]], unchanged: List[str],
    deleted: List[str], effective_git_sync: bool, overridden_paths: List[str], norm_lane: Optional[str], cons_res: Dict[str, Any],
) -> Dict[str, Any]:
    out_res: Dict[str, Any] = {
        "status": "SUCCESS", "passed": True, "milestone": milestone, "batch_id": batch_id,
        "committed_files": committed, "unchanged_files": unchanged, "deleted_files": deleted,
        "git_sync": effective_git_sync, "governance_override_recorded": bool(overridden_paths),
    }
    if norm_lane is not None:
        out_res["lane_id"] = norm_lane
    for extra_k in ("committed_seq", "refrozen_locks"):
        if extra_k in cons_res:
            out_res[extra_k] = cons_res[extra_k]
    return out_res


def _build_dry_run_result(
    milestone: Optional[str], to_promote: List[Any], unchanged: List[str],
    validated_deletions: List[Tuple[str, Path]], overridden_paths: List[str], stg_manifest_sha: str,
) -> Dict[str, Any]:
    return {
        "status": "DRY_RUN_OK", "passed": True, "dry_run": True, "milestone": milestone,
        "to_promote": [str(rp) for _, rp, _, _, _ in to_promote], "unchanged_files": unchanged,
        "deleted_files": [str(rp) for rp, _ in validated_deletions], "overridden_paths": overridden_paths,
        "staging_manifest_sha256": stg_manifest_sha,
    }


def _apply_lock_co_swaps(engine: TwoPhaseCommitEngine, root: Path, lock_writes: Sequence[Tuple[str, str, Path, bytes, str]], rollback_cb: Any, seal_backup: Optional[List[Optional[Dict[str, Any]]]] = None) -> None:
    if not lock_writes:
        return
    with _prom_attr("acquire_sorted_oracle_mutexes", acquire_sorted_oracle_mutexes)(root, [lk_name for lk_name, _, _, _, _ in lock_writes]):
        try:
            if seal_backup is not None and any(lk_name == "governance_lock.json" for lk_name, _, _, _, _ in lock_writes):
                seal_backup[0] = backup_governance_seal(root)
            for lk_name, lk_rel, lk_file, lk_bytes, _lk_sha in lock_writes:
                verdict = engine.atomic_write(lk_file, lk_bytes)
                if verdict.verdict != "COMMIT":
                    raise TwoPhaseCommitError(f"Co-swap lock fallito su {lk_rel}: {verdict.reason}")
                if lk_name == "governance_lock.json":
                    seal_res = write_governance_lock_seal(root, lk_file)
                    if not seal_res.get("passed"):
                        raise TwoPhaseCommitError(f"Co-swap sigillo EX-06 fallito: {seal_res.get('error')}")
        except Exception as exc:
            rollback_cb()
            if isinstance(exc, TwoPhaseCommitError):
                raise
            raise TwoPhaseCommitError(f"2PC Lock co-swap aborted and rolled back: {exc}") from exc


def _apply_fs_writes_and_deletes(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path, to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]], rollback_cb: Any, *, lock_writes: Sequence[Tuple[str, str, Path, bytes, str]] = (), seal_backup: Optional[List[Optional[Dict[str, Any]]]] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    committed, deleted, failed = [], [], []
    for _stg_file, rel_path, prod_file, stg_bytes, stg_sha in to_promote:
        try:
            verdict = engine.atomic_write(prod_file, stg_bytes)
        except Exception as exc:
            failed.append({"relative_path": str(rel_path), "reason": str(exc), "tx_id": "tx_exception"})
            break
        if verdict.verdict == "COMMIT":
            committed.append({"relative_path": str(rel_path), "committed_path": verdict.committed_path, "sha256": stg_sha, "tx_id": verdict.transaction_id, "execution_time_ms": verdict.execution_time_ms})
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
                del_bytes, del_tx_id = del_lp.read_bytes(), f"tx_del_{uuid.uuid4().hex[:12]}"
                with Win32NamedMutex(del_target, timeout_ms=5000):
                    engine.wal.write_wal(tx_id=del_tx_id, target_path=del_target, staging_path=del_target, payload_sha256=compute_sha256(del_bytes), payload_crc32=compute_crc32(del_bytes), state="COMMITTED")
                    _unlink_with_retry(del_target)
                    engine.wal.purge_wal(del_target, del_tx_id)
                deleted.append(del_target.relative_to(root).as_posix())
                deleted_parents.append(del_target.parent)
        _prune_deleted_parent_dirs(deleted_parents, root, real_root)
    except Exception as exc:
        rollback_cb()
        raise TwoPhaseCommitError(f"2PC Deletion aborted and rolled back: {exc}") from exc
    _apply_lock_co_swaps(engine, root, lock_writes, rollback_cb, seal_backup=seal_backup)
    return committed, deleted


def _reset_seqlock_if_incomplete(committed_ok: bool, root: Path, key_path: Optional[Union[str, Path]], *, use_clear: bool) -> None:
    if not committed_ok:
        _prom_attr("_safe_reset_seqlock", _safe_reset_seqlock)(root, key_path, use_clear=use_clear)


def _apply_fs_writes_under_seqlock(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path, to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]], rollback_cb: Any, *, use_seqlock: bool, key_path: Optional[Union[str, Path]],
    lock_writes: Sequence[Tuple[str, str, Path, bytes, str]] = (), seal_backup: Optional[List[Optional[Dict[str, Any]]]] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    if not use_seqlock:
        return _apply_fs_writes_and_deletes(engine, root, real_root, to_promote, validated_deletions, rollback_cb, lock_writes=lock_writes, seal_backup=seal_backup)
    _prom_attr("set_commit_train_seqlock", set_commit_train_seqlock)(root, writing=True, key_path=key_path)
    committed_ok = False
    try:
        res = _apply_fs_writes_and_deletes(engine, root, real_root, to_promote, validated_deletions, rollback_cb, lock_writes=lock_writes, seal_backup=seal_backup)
        committed_ok = True
        return res
    finally:
        _reset_seqlock_if_incomplete(committed_ok, root, key_path, use_clear=False)


def _finalize_committed_batch(
    root: Path, *, eff_multi: bool, jf: Optional[Path], post_consolidate: bool, committed: List[Dict[str, Any]], deleted: List[str],
    stg_sha: str, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool, bl_upd: Optional[Dict[str, Any]],
    exp_bl_sha: Optional[str], cleanup_staging: bool, staging_dir: Path, staging_files: List[Path], bid: str,
    norm_lane: Optional[str], milestone: Optional[str], ct_key: Optional[Union[str, Path]], co_swapped_locks: Sequence[str] = (), attested_tier_c: bool = False,
) -> Dict[str, Any]:
    finalized_ok = False
    try:
        _prom_attr("_mark_batch_committed_fs", _mark_batch_committed_fs)(eff_multi, jf, post_consolidate=post_consolidate, committed=committed, deleted=deleted, stg_sha=stg_sha, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, bl_upd=bl_upd, exp_bl_sha=exp_bl_sha, cleanup_staging=cleanup_staging, staging_dir=staging_dir, staging_files=staging_files, co_swapped_locks=co_swapped_locks, attested_tier_c=attested_tier_c)
        _prom_attr("_invoke_targeted_purge", _invoke_targeted_purge)(_consts._get_facade_attr("_purge_production_bytecode", _canary_mod._purge_production_bytecode), root, committed, deleted)
        res = _prom_attr("_run_post_commit_consolidation", _run_post_commit_consolidation)(root, bid=bid, post_consolidate=post_consolidate, norm_lane=norm_lane, milestone=milestone, committed=committed, deleted=deleted, stg_sha=stg_sha, bl_upd=bl_upd, exp_bl_sha=exp_bl_sha, ct_key=ct_key, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, pre_refrozen_locks=co_swapped_locks)
        finalized_ok = True
        return res
    finally:
        if not finalized_ok and post_consolidate:
            _prom_attr("_safe_reset_seqlock", _safe_reset_seqlock)(root, ct_key, use_clear=True)


def _run_rollback_and_reset_seqlock(root: Path, rollback_cb: Any, commit_train_key_path: Optional[Union[str, Path]]) -> None:
    try:
        rollback_cb()
    finally:
        _prom_attr("_safe_reset_seqlock", _safe_reset_seqlock)(root, commit_train_key_path, use_clear=False)


def _run_post_swap_canary_or_rollback(root: Path, *, attested_tier_c: bool, rollback_cb: Any, commit_train_key_path: Optional[Union[str, Path]]) -> None:
    if not attested_tier_c:
        return
    try:
        _prom_attr("run_post_swap_live_canary", run_post_swap_live_canary)(root, is_tier_c=True)
    except Exception as exc:
        _run_rollback_and_reset_seqlock(root, rollback_cb, commit_train_key_path)
        raise TwoPhaseCommitError(f"POST_SWAP_CANARY_AUTO_ROLLBACK: {exc}") from exc


def _make_batch_rollback_cb(active_manifest: Optional[Dict[str, Any]], eff_multi: bool, jf: Optional[Path], jr: Optional[Path], bd: Optional[Path], *, root: Optional[Path] = None, seal_backup: Optional[List[Optional[Dict[str, Any]]]] = None) -> Any:
    def _rollback_batch() -> None:
        if active_manifest is None:
            return
        ok_rb = False
        try:
            BatchJournalV2.rollback_from_manifest(active_manifest, bd)
            if root is not None and seal_backup is not None and seal_backup[0] is not None:
                restore_governance_seal_backup(root, seal_backup[0])
            ok_rb = True
        finally:
            if ok_rb and eff_multi and jf is not None:
                MultiBatchJournalV3.cleanup_batch(jf, bd)
            elif ok_rb and jr is not None:
                BatchJournalV2.cleanup_journal(jr, bd)

    return _rollback_batch


def _is_unattested_external_tier_c_batch(
    root: Path, batch_targets: List[Tuple[str, Path]], to_promote: List[Any],
    validated_deletions: Sequence[Tuple[str, Path]], staging_dir: Optional[Path], attested_tier_c: bool,
) -> bool:
    if attested_tier_c or _canary_mod._touches_hook_surface(to_promote, validated_deletions):
        return False
    cls_fn = _prom_attr("classify_staging_tier", classify_staging_tier)
    return is_external_tier_c_batch(root, batch_targets, staging_dir=staging_dir, classify_fn=cls_fn)


def _validate_external_tier_c_staged_syntax(to_promote: Sequence[Tuple[Any, ...]]) -> None:
    for entry in to_promote:
        rel_s, raw = _hooks_canary_mod._extract_ext_staged_entry(entry)
        _hooks_canary_mod._validate_ext_staged_syntax(rel_s, raw)


def _maybe_run_external_tier_c_canary(
    root: Path, batch_targets: List[Tuple[str, Path]], to_promote: List[Any],
    validated_deletions: Sequence[Tuple[str, Path]], staging_dir: Optional[Path], attested_tier_c: bool,
) -> None:
    if _is_unattested_external_tier_c_batch(root, batch_targets, to_promote, validated_deletions, staging_dir, attested_tier_c):
        _resolve_external_tier_c_canary()(root, to_promote, validated_deletions)


def _verify_preswap_locks_and_canary(
    root: Path, batch_targets: List[Tuple[str, Path]], *, post_commit_consolidate: bool, has_valid_gov_token: bool,
    attested_tier_b: bool, dry_run: bool, to_promote: List[Any], validated_deletions: Sequence[Tuple[str, Path]] = (),
    staging_dir: Optional[Path] = None, attested_tier_c: bool = False,
) -> None:
    if post_commit_consolidate:
        verify_impacted_locks_pre_swap(root, [str(rp) for rp, _ in batch_targets], has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir)
    run_decisions_preswap_gate(root, to_promote, validated_deletions=validated_deletions)
    if dry_run:
        if _is_unattested_external_tier_c_batch(root, batch_targets, to_promote, validated_deletions, staging_dir, attested_tier_c):
            _validate_external_tier_c_staged_syntax(to_promote)
        return
    if not attested_tier_c:
        run_hook_preswap_canary(root, to_promote, validated_deletions=validated_deletions)
    run_golden_core_preswap_canary(root, to_promote, validated_deletions=validated_deletions, is_tier_c=attested_tier_c)
    _maybe_run_external_tier_c_canary(root, batch_targets, to_promote, validated_deletions, staging_dir, attested_tier_c)
    run_code_shape_preswap_ratchet(root, to_promote, validated_deletions=validated_deletions)


def _recover_and_scan_staging(
    root: Path, real_root: Path, staging_dir: Path, subdirs: Optional[List[str]], commit_train_key_path: Optional[Union[str, Path]], dry_run: bool,
) -> Tuple[TwoPhaseCommitEngine, List[Path], Path]:
    engine = TwoPhaseCommitEngine()
    engine.wal.repo_root = real_root
    v3_norms = _recover_multi_batches_fail_closed(root, commit_train_key_path)
    engine.wal.recover(root, stale_age_sec=60.0, pre_rolled_back_norms=v3_norms)
    if not dry_run:
        _safe_reset_seqlock(root, commit_train_key_path, use_clear=True)
    staging_files = _consts._get_facade_attr("_scan_staging_canonical", _ratchet_guards._scan_staging_canonical)(staging_dir, real_root, subdirs=subdirs)
    deleted_manifest = staging_dir / ".deleted_files.json"
    all_stg_json = _collect_staged_json_to_validate(staging_files, deleted_manifest, real_root, staging_dir)
    json_ok, json_errors = _consts._get_facade_attr("validate_staging_json_files", _canary_mod.validate_staging_json_files)(staging_dir, all_stg_json)
    if not json_ok:
        raise TwoPhaseCommitError(f"Validazione JSON pre-commit fallita in staging: {json_errors}")
    return engine, staging_files, deleted_manifest


def _cleanup_staging_and_close_journal(cleanup_staging: bool, staging_dir: Path, staging_files: List[Path], deleted_manifest: Path, *, use_multi: bool, jf: Optional[Path], jr: Optional[Path], bd: Optional[Path]) -> None:
    if cleanup_staging:
        _consts._get_facade_attr("_cleanup_promoted_staging", _canary_mod._cleanup_promoted_staging)(staging_dir=staging_dir, promoted_files=staging_files, deleted_manifest=(deleted_manifest if deleted_manifest.exists() else None))
    _close_promote_journal(use_multi=use_multi, jf=jf, jr=jr, bd=bd)


def _is_broker_tier_a_only_batch(root: Path, staging_dir: Path, staging_files: Sequence[Path], deleted_manifest: Path) -> bool:
    if _is_reparse_point(deleted_manifest):
        return False
    deleted_rels: List[str] = []
    if deleted_manifest.exists():
        try:
            deleted_rels = list(parse_deleted_files_manifest(deleted_manifest))
        except ValueError:
            return False
    rel_paths = [p.relative_to(staging_dir).as_posix() for p in staging_files] + deleted_rels
    if not rel_paths:
        return False
    tr = classify_staging_tier(root, rel_paths, staging_dir=staging_dir)
    return tr.get("effective_tier") == "TIER_A" and not tr.get("tier_b_paths") and not tr.get("tier_c_paths") and not tr.get("tier_redline_paths")


def _move_staging_item_to_quarantine(item: Path, staging_dir: Path, quarantine_root: Path, excl_lanes: bool, shutil_mod: Any) -> Optional[str]:
    try:
        rel = item.relative_to(staging_dir)
        if excl_lanes and is_lane_container_entry(rel.parts):
            return None
        if _is_reparse_point(item):
            os.rmdir(_win_long_path(item)) if (item.is_dir() and not item.is_symlink()) else _unlink_with_retry(item)
            return None
        if not item.is_file() or item.name == ".gitkeep":
            return None
        dest = quarantine_root / rel
        _win_long_path(dest.parent).mkdir(parents=True, exist_ok=True)
        shutil_mod.move(str(_win_long_path(item)), str(_win_long_path(dest)))
        return rel.as_posix()
    except OSError:
        return None


def _ensure_staging_gitkeep(staging_dir: Path) -> None:
    if not (gitkeep := staging_dir / ".gitkeep").exists():
        staging_dir.mkdir(parents=True, exist_ok=True)
        gitkeep.write_text("", encoding="utf-8")


def quarantine_staging(repo_root: Optional[Union[str, Path]] = None, staging_dirname: str = ".staging", *, lane_id: Optional[str] = None) -> Dict[str, Any]:
    """Sposta i contenuti correnti di .staging/ (o lane) in quarantena isolata in %TEMP%."""
    import shutil

    root = _resolve_repo_root(repo_root)
    staging_dir, norm_lane = resolve_staging_dir(root, lane_id=lane_id, staging_dir=(None if (lane_id is not None and staging_dirname == ".staging") else staging_dirname))
    excl_lanes = norm_lane is None and staging_dir.name == ".staging"
    quarantine_root = Path(tempfile.gettempdir()) / "nk_2pc_staging_quarantine" / f"{_get_repo_hash16(root)}_{norm_lane or 'legacy'}_{int(time.time() * 1000)}"
    moved_files: List[str] = []
    with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=10000, is_path=False):
        assert_no_active_tensor_session_for_quarantine(root, lane_id=norm_lane)
        if not staging_dir.exists():
            _ensure_staging_gitkeep(staging_dir)
            return {"status": "SUCCESS", "passed": True, "lane_id": norm_lane, "quarantine_dir": None, "quarantined_count": 0, "quarantined_files": []}
        moved_files = [rel_s for item in sorted(list(staging_dir.rglob("*"))) if (rel_s := _move_staging_item_to_quarantine(item, staging_dir, quarantine_root, excl_lanes, shutil)) is not None]
        _canary_mod._rmdir_empty_staging_dirs(staging_dir, excl_lanes)
        _ensure_staging_gitkeep(staging_dir)
    return {"status": "SUCCESS", "passed": True, "lane_id": norm_lane, "quarantine_dir": str(quarantine_root) if moved_files else None, "quarantined_count": len(moved_files), "quarantined_files": moved_files}


def _resolve_eff_sandbox_required(
    root: Path, staging_dir: Path, staging_files: List[Path], deleted_manifest: Path, sandbox_report: Any, attested_tier_b: bool,
    precomputed_tier_result: Optional[Dict[str, Any]] = None,
) -> bool:
    if attested_tier_b and sandbox_report is None:
        if precomputed_tier_result is not None:
            is_tier_a_only = (
                not _is_reparse_point(deleted_manifest)
                and precomputed_tier_result.get("effective_tier") == "TIER_A"
                and not precomputed_tier_result.get("tier_b_paths")
                and not precomputed_tier_result.get("tier_c_paths")
                and not precomputed_tier_result.get("tier_redline_paths")
            )
            return not is_tier_a_only
        if _is_broker_tier_a_only_batch(root, staging_dir, staging_files, deleted_manifest):
            return False
    return bool(attested_tier_b)


def _read_deleted_manifest_once(deleted_manifest: Path) -> Tuple[Optional[bytes], List[str], Optional[str]]:
    """Legge .deleted_files.json una sola volta in RAM evitando TOCTOU pre-swap."""
    if not deleted_manifest.exists() or _is_reparse_point(deleted_manifest) or not deleted_manifest.is_file():
        return None, [], None
    raw_bytes = _win_long_path(deleted_manifest).read_bytes()
    try:
        parsed_rels = parse_deleted_files_manifest_bytes(raw_bytes, manifest_label=deleted_manifest)
        return raw_bytes, parsed_rels, None
    except ValueError as exc:
        return raw_bytes, [], str(exc)


def _compute_batch_digests_and_manifest_sha(
    staging_dir: Path, staging_files: Sequence[Path], deleted_manifest: Path, subdirs: Optional[List[str]], excl_lanes: bool,
    *, deleted_raw_bytes: Optional[bytes] = None,
) -> Tuple[Dict[str, Tuple[bytes, str]], str]:
    """Legge e calcola SHA-256 una sola volta per ogni file in staging riusandolo sia per manifest che per 2PC."""
    precomputed: Dict[str, Tuple[bytes, str]] = {}
    for stg_file in staging_files:
        raw_b = _win_long_path(stg_file).read_bytes()
        precomputed[stg_file.relative_to(staging_dir).as_posix()] = (raw_b, compute_sha256(raw_b))
    if subdirs or compute_staging_manifest_sha256 is not _consts._get_facade_attr("compute_staging_manifest_sha256", compute_staging_manifest_sha256):
        return precomputed, compute_staging_manifest_sha256(staging_dir, exclude_lanes=excl_lanes)
    manifest: Dict[str, str] = {rel_k: pair[1] for rel_k, pair in precomputed.items()}
    if deleted_raw_bytes is not None:
        manifest[".deleted_files.json"] = compute_sha256(deleted_raw_bytes)
    elif deleted_manifest.exists() and not _is_reparse_point(deleted_manifest) and deleted_manifest.is_file():
        manifest[".deleted_files.json"] = compute_sha256(_win_long_path(deleted_manifest).read_bytes())
    ordered_manifest = {k: manifest[k] for k in sorted(manifest)}
    return precomputed, compute_sha256(canonical_json_bytes(ordered_manifest))


def _collect_pre_lock_rels(staging_files: Sequence[Path], staging_dir: Path, deleted_manifest: Path, precomputed_deleted_rels: Optional[Sequence[str]] = None) -> List[str]:
    rels = [p.relative_to(staging_dir).as_posix() for p in staging_files]
    if precomputed_deleted_rels is not None:
        rels.extend(precomputed_deleted_rels)
    elif deleted_manifest.is_file():
        try:
            rels.extend(parse_deleted_files_manifest(deleted_manifest))
        except ValueError:
            pass
    return rels


def _prepare_preswap_co_swapped_locks(
    root: Path, batch_targets: List[Tuple[str, Path]], to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: Sequence[Tuple[str, Path]], *, post_commit_consolidate: bool, pre_lock_valid: bool,
    has_valid_gov_token: bool, attested_tier_b: bool, staging_dir: Path, attested_tier_c: bool = False,
) -> Tuple[List[Tuple[str, str, Path, bytes, str]], List[str], List[Tuple[str, Path]]]:
    if not (post_commit_consolidate and batch_targets):
        return [], [], list(batch_targets)
    prepared = prepare_refrozen_lock_payloads(root, [(rp.as_posix(), stg_bytes) for _, rp, _, stg_bytes, _ in to_promote], [rd for rd, _ in validated_deletions], pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir)
    return prepared, [lk_name for lk_name, _, _, _, _ in prepared], list(batch_targets) + [(lk_rel, lk_file) for _, lk_rel, lk_file, _, _ in prepared]


def _persist_tier_c_snapshot_if_needed(
    root: Path, batch_id: str, active_manifest: Optional[Dict[str, Any]], bd: Optional[Path], *, attested_tier_c: bool,
) -> None:
    if attested_tier_c and active_manifest is not None and bd is not None:
        save_durable_rollback_snapshot(root, batch_id, active_manifest, bd)


def _exec_preswap_phase(
    root: Path, batch_targets: List[Tuple[str, Path]], to_promote: List[Any], validated_deletions: List[Tuple[str, Path]], *,
    post_commit_consolidate: bool, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool, attested_tier_c: bool,
    staging_dir: Path, eff_multi: bool, norm_lane: Optional[str], milestone: Optional[str], unchanged: List[str],
    overridden_paths: List[str], stg_manifest_sha: str, dry_run: bool,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    _verify_preswap_locks_and_canary(root, batch_targets, post_commit_consolidate=post_commit_consolidate, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, dry_run=dry_run, to_promote=to_promote, validated_deletions=validated_deletions, staging_dir=staging_dir)
    if dry_run:
        return _build_dry_run_result(milestone, to_promote, unchanged, validated_deletions, overridden_paths, stg_manifest_sha), {}
    lock_writes, co_swapped_names, journal_targets = _prepare_preswap_co_swapped_locks(root, batch_targets, to_promote, validated_deletions, post_commit_consolidate=post_commit_consolidate, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir)
    batch_id, jf, jr, bd, active_manifest = _begin_promote_journal(root, journal_targets, use_multi=eff_multi, norm_lane=norm_lane, milestone=milestone or "")
    seal_backup: List[Optional[Dict[str, Any]]] = [None]
    rollback_cb = _make_batch_rollback_cb(active_manifest, eff_multi, jf, jr, bd, root=root, seal_backup=seal_backup)
    try:
        _persist_tier_c_snapshot_if_needed(root, batch_id, active_manifest, bd, attested_tier_c=attested_tier_c)
        flush_pending_batch_nonces()
    except Exception:
        rollback_cb()
        raise
    return None, {"lock_writes": lock_writes, "co_swapped_names": co_swapped_names, "batch_id": batch_id, "jf": jf, "jr": jr, "bd": bd, "rollback_cb": rollback_cb, "seal_backup": seal_backup}


def _execute_locked_promote_pipeline(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path, staging_dir: Path, staging_files: List[Path], deleted_manifest: Path,
    norm_lane: Optional[str], *, verify_baseline: bool, eff_allow_override: bool, governance_override_reason: Optional[str],
    overridden_paths: List[str], governance_token: Optional[str], stg_manifest_sha: str, attested_tier_b: bool, attested_tier_c: bool,
    broker_conv_id: Optional[str], expected_head_seq: Optional[int], commit_train_key_path: Optional[Union[str, Path]],
    post_commit_consolidate: bool, baseline_metrics_update: Optional[Dict[str, Any]], expected_baseline_sha256: Optional[str],
    enforce_replay: bool, eff_multi: bool, milestone: Optional[str], unchanged: List[str], dry_run: bool, cleanup_staging: bool,
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None, precomputed_tier_result: Optional[Dict[str, Any]] = None,
    precomputed_deleted_rels: Optional[Sequence[str]] = None, precomputed_deleted_bytes: Optional[bytes] = None,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], List[str], Dict[str, Any], Dict[str, Any]]:
    with governance_batch_nonce_scope(enforce=enforce_replay, defer_commit=True):
        _ratchet_guards._enforce_batch_baseline_ratchet(root, staging_dir, staging_files, verify_baseline, eff_allow_override, governance_override_reason, overridden_paths, governance_token=governance_token, staging_manifest_sha256=stg_manifest_sha)
        validated_deletions, staged_payloads = _prepare_batch_payloads_and_deletions(root, real_root, staging_dir, staging_files, deleted_manifest, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, allow_governance_override=eff_allow_override, governance_override_reason=governance_override_reason, overridden_paths=overridden_paths, governance_token=governance_token, stg_manifest_sha=stg_manifest_sha, broker_conv_id=broker_conv_id, precomputed_digests=precomputed_digests, precomputed_tier_result=precomputed_tier_result, precomputed_deleted_rels=precomputed_deleted_rels)
        _verify_in_memory_tensor_payloads(root, staged_payloads, deleted_manifest, lane_id=norm_lane, staging_dir=staging_dir, precomputed_deleted_bytes=precomputed_deleted_bytes)
        _assert_pre_swap_cas_and_subdirs(root, norm_lane, expected_head_seq, commit_train_key_path, post_consolidate=post_commit_consolidate, bl_upd=baseline_metrics_update, exp_bl_sha=expected_baseline_sha256)
        to_promote = _filter_to_promote_entries(staged_payloads, unchanged)
        batch_targets: List[Tuple[str, Path]] = [(str(rp), pf) for _, rp, pf, _, _ in to_promote] + list(validated_deletions)
        pre_lock_valid, has_valid_gov_token = True, bool(overridden_paths) and not any((attested_tier_b, attested_tier_c))
        dry_res, st = _exec_preswap_phase(root, batch_targets, to_promote, validated_deletions, post_commit_consolidate=post_commit_consolidate, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir, eff_multi=eff_multi, norm_lane=norm_lane, milestone=milestone, unchanged=unchanged, overridden_paths=overridden_paths, stg_manifest_sha=stg_manifest_sha, dry_run=dry_run)
        if dry_res is not None:
            return dry_res, [], [], {}, st
    committed, deleted = _apply_fs_writes_under_seqlock(engine, root, real_root, to_promote, validated_deletions, st["rollback_cb"], use_seqlock=post_commit_consolidate, key_path=commit_train_key_path, lock_writes=st["lock_writes"], seal_backup=st.get("seal_backup"))
    _run_post_swap_canary_or_rollback(root, attested_tier_c=attested_tier_c, rollback_cb=st["rollback_cb"], commit_train_key_path=commit_train_key_path)
    cons_res = _finalize_committed_batch(root, eff_multi=eff_multi, jf=st["jf"], post_consolidate=post_commit_consolidate, committed=committed, deleted=deleted, stg_sha=stg_manifest_sha, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, bl_upd=baseline_metrics_update, exp_bl_sha=expected_baseline_sha256, cleanup_staging=cleanup_staging, staging_dir=staging_dir, staging_files=staging_files, bid=st["batch_id"], norm_lane=norm_lane, milestone=milestone, ct_key=commit_train_key_path, co_swapped_locks=st["co_swapped_names"])
    cleanup_governance_seal_backup((st.get("seal_backup") or [None])[0])
    return None, committed, deleted, cons_res, st


def _assert_subdirs_and_staging_ready(root: Path, norm_lane: Optional[str], subdirs: Optional[List[str]], staging_dir: Path) -> None:
    if subdirs and resolve_slot_path_for_2pc(root, lane_id=norm_lane).exists():
        raise TwoPhaseCommitError("Promozione parziale subdirs vietata con sessione Tensor-RSI attiva.")
    if not staging_dir.exists():
        raise FileNotFoundError(f"Staging directory does not exist: {staging_dir}")


def promote_staging_to_production(
    repo_root: Optional[Union[str, Path]] = None, milestone: Optional[str] = None, staging_dirname: str = ".staging",
    subdirs: Optional[List[str]] = None, git_sync: bool = False, verify_baseline: bool = False, cleanup_staging: bool = True,
    allow_governance_override: bool = False, governance_override_reason: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None, governance_token: Optional[str] = None,
    enforce_nonce_replay: bool = True, *, lane_id: Optional[str] = None, expected_head_seq: Optional[int] = None,
    use_multi_journal: bool = False, post_commit_consolidate: bool = False, commit_train_key_path: Optional[Union[str, Path]] = None,
    baseline_metrics_update: Optional[Dict[str, Any]] = None, expected_baseline_sha256: Optional[str] = None,
    dry_run: bool = False, attested_tier_b: bool = False, broker_conv_id: Optional[str] = None, attested_tier_c: bool = False,
    commit_train_dir: Optional[Union[str, Path]] = None, key_path: Optional[Union[str, Path]] = None, flush_deferred: bool = True,
) -> Dict[str, Any]:
    """Promuove in modo atomico i file da .staging/[lanes/<id>/] con Goldilocks Nonce e JournalV3."""
    eff_ct_key = commit_train_key_path if commit_train_key_path is not None else (key_path if key_path is not None else (Path(commit_train_dir) / "commit_train_hmac.key" if commit_train_dir is not None else None))
    root, real_root, staging_dir, norm_lane, excl_lanes = _resolve_promote_context(repo_root, staging_dirname, lane_id)
    eff_multi, broker_attested = bool(use_multi_journal or post_commit_consolidate or norm_lane is not None), any((attested_tier_b, attested_tier_c))
    eff_allow_override, unchanged, overridden_paths = (False if broker_attested else bool(allow_governance_override)), [], []
    with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=15000, is_path=False):
        _assert_subdirs_and_staging_ready(root, norm_lane, subdirs, staging_dir)
        engine, staging_files, deleted_manifest = _recover_and_scan_staging(root, real_root, staging_dir, subdirs, eff_ct_key, dry_run)
        deleted_raw_bytes, deleted_rels, del_parse_err = _read_deleted_manifest_once(deleted_manifest)
        precomputed_digests, stg_manifest_sha = _compute_batch_digests_and_manifest_sha(staging_dir, staging_files, deleted_manifest, subdirs, excl_lanes, deleted_raw_bytes=deleted_raw_bytes)
        pre_lock_rels = _collect_pre_lock_rels(staging_files, staging_dir, deleted_manifest, precomputed_deleted_rels=deleted_rels)
        precomputed_tier = classify_staging_tier(root, pre_lock_rels, staging_dir=staging_dir) if (broker_attested and pre_lock_rels and not _is_reparse_point(deleted_manifest)) else None
        _invoke_sandbox_evidence_gate(sandbox_report, staging_files, staging_dir, root, stg_manifest_sha, attested_tier_b=_resolve_eff_sandbox_required(root, staging_dir, staging_files, deleted_manifest, sandbox_report, broker_attested, precomputed_tier_result=precomputed_tier))
        if del_parse_err is not None:
            raise TwoPhaseCommitError(del_parse_err)
        enforce_replay = _resolve_tensor_nonce_enforce(root, staging_dir, enforce_nonce_replay, lane_id=norm_lane)
        with (acquire_impacted_oracle_mutexes(root, pre_lock_rels) if (post_commit_consolidate and pre_lock_rels) else contextlib.nullcontext()):
            dry_res, committed, deleted, cons_res, st = _execute_locked_promote_pipeline(
                engine, root, real_root, staging_dir, staging_files, deleted_manifest, norm_lane,
                verify_baseline=verify_baseline, eff_allow_override=eff_allow_override, governance_override_reason=governance_override_reason,
                overridden_paths=overridden_paths, governance_token=governance_token, stg_manifest_sha=stg_manifest_sha,
                attested_tier_b=bool(attested_tier_b), attested_tier_c=bool(attested_tier_c), broker_conv_id=broker_conv_id,
                expected_head_seq=expected_head_seq, commit_train_key_path=eff_ct_key, post_commit_consolidate=post_commit_consolidate,
                baseline_metrics_update=baseline_metrics_update, expected_baseline_sha256=expected_baseline_sha256,
                enforce_replay=enforce_replay, eff_multi=eff_multi, milestone=milestone, unchanged=unchanged, dry_run=dry_run, cleanup_staging=cleanup_staging,
                precomputed_digests=precomputed_digests, precomputed_tier_result=precomputed_tier,
                precomputed_deleted_rels=deleted_rels, precomputed_deleted_bytes=deleted_raw_bytes,
            )
            if dry_res is not None:
                return dry_res
        effective_git_sync = _finalize_promotion_records(root, milestone, committed, deleted, overridden_paths, governance_override_reason, git_sync)
        _cleanup_staging_and_close_journal(cleanup_staging, staging_dir, staging_files, deleted_manifest, use_multi=eff_multi, jf=st["jf"], jr=st["jr"], bd=st["bd"])
    if flush_deferred and not is_repo_batch_lock_held(root):
        _best_effort_flush_deferred_z2(root)
    return _build_promote_result(milestone, st["batch_id"], committed, unchanged, deleted, effective_git_sync, overridden_paths, norm_lane, cons_res)
