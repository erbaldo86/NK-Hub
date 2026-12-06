# -*- coding: utf-8 -*-
"""Helper di swap FS, seqlock, rollback batch e canary post-swap per promoter."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import uuid

from _internal.nk_common.commit_train_store import set_commit_train_seqlock

from . import constants as _consts
from . import staging_guards as _guards
from .canary_preswap import run_post_swap_live_canary
from .constants import TwoPhaseCommitError, compute_crc32, compute_sha256
from .engine import TwoPhaseCommitEngine
from .io_and_paths import _unlink_with_retry, _win_long_path
from .journal import BatchJournalV2
from .journal_multi import MultiBatchJournalV3
from .lock_refreeze import acquire_sorted_oracle_mutexes
from .mutex import Win32NamedMutex
from .promoter_broker_helpers import _run_post_commit_consolidation, _safe_reset_seqlock
from .promoter_helpers import _invoke_targeted_purge
from .promoter_journal_helpers import _mark_batch_committed_fs
from .tensor_session_guard import _prune_deleted_parent_dirs


def _prom_attr(name: str, default: Any) -> Any:
    """Risolve attributi eventualmente monkeypatchati sul modulo promoter."""
    for mod_name in ("_internal.win32_2pc_engine.promoter", "scripts._internal.win32_2pc_engine.promoter"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return default


def _apply_lock_co_swaps(
    engine: TwoPhaseCommitEngine, root: Path,
    lock_writes: Sequence[Tuple[str, str, Path, bytes, str]], rollback_cb: Any,
) -> None:
    if not lock_writes:
        return
    lock_names = [lk_name for lk_name, _, _, _, _ in lock_writes]
    with _prom_attr("acquire_sorted_oracle_mutexes", acquire_sorted_oracle_mutexes)(root, lock_names):
        try:
            for _lk_name, lk_rel, lk_file, lk_bytes, _lk_sha in lock_writes:
                verdict = engine.atomic_write(lk_file, lk_bytes)
                if verdict.verdict != "COMMIT":
                    raise TwoPhaseCommitError(f"Co-swap lock fallito su {lk_rel}: {verdict.reason}")
        except Exception as exc:
            rollback_cb()
            if isinstance(exc, TwoPhaseCommitError):
                raise
            raise TwoPhaseCommitError(f"2PC Lock co-swap aborted and rolled back: {exc}") from exc


def _apply_fs_writes_and_deletes(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path,
    to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]], rollback_cb: Any,
    *, lock_writes: Sequence[Tuple[str, str, Path, bytes, str]] = (),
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
    _apply_lock_co_swaps(engine, root, lock_writes, rollback_cb)
    return committed, deleted


def _reset_seqlock_if_incomplete(
    committed_ok: bool, root: Path, key_path: Optional[Union[str, Path]], *, use_clear: bool,
) -> None:
    if not committed_ok:
        _prom_attr("_safe_reset_seqlock", _safe_reset_seqlock)(root, key_path, use_clear=use_clear)


def _apply_fs_writes_under_seqlock(
    engine: TwoPhaseCommitEngine, root: Path, real_root: Path,
    to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]], rollback_cb: Any,
    *, use_seqlock: bool, key_path: Optional[Union[str, Path]],
    lock_writes: Sequence[Tuple[str, str, Path, bytes, str]] = (),
) -> Tuple[List[Dict[str, Any]], List[str]]:
    if not use_seqlock:
        return _apply_fs_writes_and_deletes(
            engine, root, real_root, to_promote, validated_deletions, rollback_cb, lock_writes=lock_writes,
        )
    _prom_attr("set_commit_train_seqlock", set_commit_train_seqlock)(root, writing=True, key_path=key_path)
    committed_ok = False
    try:
        res = _apply_fs_writes_and_deletes(
            engine, root, real_root, to_promote, validated_deletions, rollback_cb, lock_writes=lock_writes,
        )
        committed_ok = True
        return res
    finally:
        _reset_seqlock_if_incomplete(committed_ok, root, key_path, use_clear=False)


def _finalize_committed_batch(
    root: Path, *, eff_multi: bool, jf: Optional[Path], post_consolidate: bool, committed: List[Dict[str, Any]],
    deleted: List[str], stg_sha: str, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool,
    bl_upd: Optional[Dict[str, Any]], exp_bl_sha: Optional[str], cleanup_staging: bool, staging_dir: Path,
    staging_files: List[Path], bid: str, norm_lane: Optional[str], milestone: Optional[str], ct_key: Optional[Union[str, Path]],
    co_swapped_locks: Sequence[str] = (), attested_tier_c: bool = False,
) -> Dict[str, Any]:
    """Marca COMMITTED_FS, esegue purge bytecode e consolidamento pulendo seqlock su eccezione."""
    finalized_ok = False
    try:
        _prom_attr("_mark_batch_committed_fs", _mark_batch_committed_fs)(
            eff_multi, jf, post_consolidate=post_consolidate, committed=committed, deleted=deleted, stg_sha=stg_sha,
            pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
            bl_upd=bl_upd, exp_bl_sha=exp_bl_sha, cleanup_staging=cleanup_staging, staging_dir=staging_dir,
            staging_files=staging_files, co_swapped_locks=co_swapped_locks, attested_tier_c=attested_tier_c,
        )
        _prom_attr("_invoke_targeted_purge", _invoke_targeted_purge)(
            _consts._get_facade_attr("_purge_production_bytecode", _guards._purge_production_bytecode), root, committed, deleted,
        )
        res = _prom_attr("_run_post_commit_consolidation", _run_post_commit_consolidation)(
            root, bid=bid, post_consolidate=post_consolidate, norm_lane=norm_lane, milestone=milestone, committed=committed,
            deleted=deleted, stg_sha=stg_sha, bl_upd=bl_upd, exp_bl_sha=exp_bl_sha, ct_key=ct_key,
            pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c, pre_refrozen_locks=co_swapped_locks,
        )
        finalized_ok = True
        return res
    finally:
        if not finalized_ok and post_consolidate:
            _prom_attr("_safe_reset_seqlock", _safe_reset_seqlock)(root, ct_key, use_clear=True)


def _run_rollback_and_reset_seqlock(
    root: Path, rollback_cb: Any, commit_train_key_path: Optional[Union[str, Path]],
) -> None:
    try:
        rollback_cb()
    finally:
        _prom_attr("_safe_reset_seqlock", _safe_reset_seqlock)(root, commit_train_key_path, use_clear=False)


def _run_post_swap_canary_or_rollback(
    root: Path, *, attested_tier_c: bool, rollback_cb: Any, commit_train_key_path: Optional[Union[str, Path]],
) -> None:
    if not attested_tier_c:
        return
    try:
        _prom_attr("run_post_swap_live_canary", run_post_swap_live_canary)(root, is_tier_c=True)
    except Exception as exc:
        _run_rollback_and_reset_seqlock(root, rollback_cb, commit_train_key_path)
        raise TwoPhaseCommitError(f"POST_SWAP_CANARY_AUTO_ROLLBACK: {exc}") from exc


def _make_batch_rollback_cb(
    active_manifest: Optional[Dict[str, Any]], eff_multi: bool,
    jf: Optional[Path], jr: Optional[Path], bd: Optional[Path],
) -> Any:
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

    return _rollback_batch
