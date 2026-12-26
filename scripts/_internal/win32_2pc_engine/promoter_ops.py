# -*- coding: utf-8 -*-
# [ROLE]: Staging quarantine, FS write/delete apply, and pre/post-swap helpers for promoter.
"""Helper operativi foglia per promozione 2PC: quarantena, FS write/delete, rollback e canary."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import set_commit_train_seqlock
from _internal.nk_common.governance_seal import restore_governance_seal_backup
from _internal.nk_common.io import is_lane_container_entry
from _internal.nk_common.paths import is_nk_proget_online_path, resolve_staging_dir
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

from _internal.win32_2pc_engine import TwoPhaseCommitEngine
from . import canary_preswap as _canary_mod
from . import constants as _consts
from . import guards_ratchet as _ratchet_guards
from . import hooks_canary_validator as _hooks_canary_mod
from .canary_preswap import run_external_tier_c_preswap_canary, run_post_swap_live_canary
from .constants import (
    TwoPhaseCommitError,
    _get_repo_hash16,
    _is_reparse_point,
    _resolve_repo_root,
    _unlink_with_retry,
    _win_long_path,
    compute_crc32,
    compute_sha256,
    get_repo_batch_mutex_name,
)
from .journal import (
    BatchJournalV2,
    MultiBatchJournalV3,
    _clear_orphaned_seqlock,
    _close_promote_journal,
    _recover_multi_batches_fail_closed,
    save_durable_rollback_snapshot,
)
from .lock_refreeze import prepare_refrozen_lock_payloads
from .mutex import Win32NamedMutex
from .preswap_adr_gate import is_external_tier_c_batch
from .promoter_locks import (
    _apply_lock_co_swaps,
    _collect_staged_json_to_validate,
    _prom_attr,
)
from .tensor_session_guard import (
    _prune_deleted_parent_dirs,
    assert_no_active_tensor_session_for_quarantine,
    resolve_slot_path_for_2pc,
)
from .tier_classifier import classify_staging_tier

_ORIG_EXT_CANARY = run_external_tier_c_preswap_canary


def _resolve_external_tier_c_canary() -> Any:
    prom_ext = _prom_attr("run_external_tier_c_preswap_canary", run_external_tier_c_preswap_canary)
    if prom_ext is not _ORIG_EXT_CANARY:
        return prom_ext
    return _canary_mod.run_external_tier_c_preswap_canary


def _assert_repo_not_readonly_online(root: Path, real_root: Path, staging_dir: Path) -> None:
    for cand in (root, real_root, staging_dir):
        if is_nk_proget_online_path(cand):
            raise TwoPhaseCommitError(
                f"[NK_PROGET_ONLINE_READONLY] Promozione 2PC vietata sul mirror read-only: {root}"
            )


def _resolve_promote_context(
    repo_root: Optional[Union[str, Path]], staging_dirname: str, lane_id: Optional[str]
) -> Tuple[Path, Path, Path, Optional[str], bool]:
    root = _resolve_repo_root(repo_root)
    real_root = Path(os.path.realpath(str(root)))
    staging_dir, norm_lane = resolve_staging_dir(
        root,
        lane_id=lane_id,
        staging_dir=(
            None if (lane_id is not None and staging_dirname == ".staging") else staging_dirname
        ),
    )
    _assert_repo_not_readonly_online(root, real_root, staging_dir)
    return (
        root,
        real_root,
        staging_dir,
        norm_lane,
        (norm_lane is None and staging_dir.name == ".staging"),
    )


def _build_promote_result(
    milestone: Optional[str],
    batch_id: str,
    committed: List[Dict[str, Any]],
    unchanged: List[str],
    deleted: List[str],
    *,
    meta: Dict[str, Any],
) -> Dict[str, Any]:
    out_res: Dict[str, Any] = {
        "status": "SUCCESS",
        "passed": True,
        "milestone": milestone,
        "batch_id": batch_id,
        "committed_files": committed,
        "unchanged_files": unchanged,
        "deleted_files": deleted,
        "git_sync": bool(meta.get("effective_git_sync")),
        "governance_override_recorded": bool(meta.get("overridden_paths")),
    }
    norm_lane = meta.get("norm_lane")
    if norm_lane is not None:
        out_res["lane_id"] = norm_lane
    cons_res = meta.get("cons_res") or {}
    for extra_k in ("committed_seq", "refrozen_locks"):
        if extra_k in cons_res:
            out_res[extra_k] = cons_res[extra_k]
    return out_res


def _apply_fs_writes_and_deletes(
    engine: TwoPhaseCommitEngine,
    root: Path,
    real_root: Path,
    to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]],
    rollback_cb: Any,
    *,
    lock_writes: Sequence[Tuple[str, str, Path, bytes, str]] = (),
    seal_backup: Optional[List[Optional[Dict[str, Any]]]] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    committed, deleted, failed = [], [], []
    for _stg_file, rel_path, prod_file, stg_bytes, stg_sha in to_promote:
        try:
            verdict = engine.atomic_write(prod_file, stg_bytes)
        except Exception as exc:
            failed.append(
                {"relative_path": str(rel_path), "reason": str(exc), "tx_id": "tx_exception"}
            )
            break
        if verdict.verdict == "COMMIT":
            committed.append(
                {
                    "relative_path": str(rel_path),
                    "committed_path": verdict.committed_path,
                    "sha256": stg_sha,
                    "tx_id": verdict.transaction_id,
                    "execution_time_ms": verdict.execution_time_ms,
                }
            )
        else:
            failed.append(
                {
                    "relative_path": str(rel_path),
                    "reason": verdict.reason,
                    "tx_id": verdict.transaction_id,
                }
            )
            break
    if failed:
        rollback_cb()
        raise TwoPhaseCommitError(
            f"2PC Promotion aborted and rolled back: {len(failed)} files failed: {failed}"
        )
    deleted_parents: List[Path] = []
    try:
        for _rel_del, del_target in validated_deletions:
            del_lp = _win_long_path(del_target)
            if del_lp.exists() and del_lp.is_file():
                del_bytes, del_tx_id = del_lp.read_bytes(), f"tx_del_{uuid.uuid4().hex[:12]}"
                with Win32NamedMutex(del_target, timeout_ms=5000):
                    engine.wal.write_wal(
                        tx_id=del_tx_id,
                        target_path=del_target,
                        staging_path=del_target,
                        payload_sha256=compute_sha256(del_bytes),
                        payload_crc32=compute_crc32(del_bytes),
                        state="COMMITTED",
                    )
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


def _default_reset_seqlock(
    root: Path, key_path: Optional[Union[str, Path]], *, use_clear: bool = False
) -> None:
    try:
        _clear_orphaned_seqlock(root, key_path) if use_clear else set_commit_train_seqlock(
            root, writing=False, key_path=key_path
        )
    except (OSError, ValueError, TimeoutError, TwoPhaseCommitError) as exc:
        sys.stderr.write(f"[2PC] Seqlock cleanup non critico fallito: {exc}\n")


def _reset_seqlock_if_incomplete(
    committed_ok: bool, root: Path, key_path: Optional[Union[str, Path]], *, use_clear: bool
) -> None:
    if not committed_ok:
        _prom_attr("_safe_reset_seqlock", _default_reset_seqlock)(
            root, key_path, use_clear=use_clear
        )


def _apply_fs_writes_under_seqlock(
    engine: TwoPhaseCommitEngine,
    root: Path,
    real_root: Path,
    to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: List[Tuple[str, Path]],
    rollback_cb: Any,
    *,
    seqlock_opts: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    use_seqlock = bool(seqlock_opts.get("use_seqlock"))
    key_path = seqlock_opts.get("key_path")
    lock_writes = seqlock_opts.get("lock_writes") or ()
    seal_backup = seqlock_opts.get("seal_backup")
    if not use_seqlock:
        return _apply_fs_writes_and_deletes(
            engine,
            root,
            real_root,
            to_promote,
            validated_deletions,
            rollback_cb,
            lock_writes=lock_writes,
            seal_backup=seal_backup,
        )
    _prom_attr("set_commit_train_seqlock", set_commit_train_seqlock)(
        root, writing=True, key_path=key_path
    )
    committed_ok = False
    try:
        res = _apply_fs_writes_and_deletes(
            engine,
            root,
            real_root,
            to_promote,
            validated_deletions,
            rollback_cb,
            lock_writes=lock_writes,
            seal_backup=seal_backup,
        )
        committed_ok = True
        return res
    finally:
        _reset_seqlock_if_incomplete(committed_ok, root, key_path, use_clear=False)


def _run_rollback_and_reset_seqlock(
    root: Path, rollback_cb: Any, commit_train_key_path: Optional[Union[str, Path]]
) -> None:
    try:
        rollback_cb()
    finally:
        _prom_attr("_safe_reset_seqlock", _default_reset_seqlock)(
            root, commit_train_key_path, use_clear=False
        )


def _run_post_swap_canary_or_rollback(
    root: Path,
    *,
    attested_tier_c: bool,
    rollback_cb: Any,
    commit_train_key_path: Optional[Union[str, Path]],
) -> None:
    if not attested_tier_c:
        return
    try:
        _prom_attr("run_post_swap_live_canary", run_post_swap_live_canary)(root, is_tier_c=True)
    except Exception as exc:
        _run_rollback_and_reset_seqlock(root, rollback_cb, commit_train_key_path)
        raise TwoPhaseCommitError(f"POST_SWAP_CANARY_AUTO_ROLLBACK: {exc}") from exc


def _make_batch_rollback_cb(
    active_manifest: Optional[Dict[str, Any]],
    eff_multi: bool,
    jf: Optional[Path],
    jr: Optional[Path],
    bd: Optional[Path],
    *,
    root: Optional[Path] = None,
    seal_backup: Optional[List[Optional[Dict[str, Any]]]] = None,
) -> Any:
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
    root: Path,
    batch_targets: List[Tuple[str, Path]],
    to_promote: List[Any],
    validated_deletions: Sequence[Tuple[str, Path]],
    staging_dir: Optional[Path],
    attested_tier_c: bool,
) -> bool:
    if attested_tier_c or _canary_mod._touches_hook_surface(to_promote, validated_deletions):
        return False
    cls_fn = _prom_attr("classify_staging_tier", classify_staging_tier)
    return is_external_tier_c_batch(
        root, batch_targets, staging_dir=staging_dir, classify_fn=cls_fn
    )


def _validate_external_tier_c_staged_syntax(to_promote: Sequence[Tuple[Any, ...]]) -> None:
    for entry in to_promote:
        rel_s, raw = _hooks_canary_mod._extract_ext_staged_entry(entry)
        _hooks_canary_mod._validate_ext_staged_syntax(rel_s, raw)


def _maybe_run_external_tier_c_canary(
    root: Path,
    batch_targets: List[Tuple[str, Path]],
    to_promote: List[Any],
    validated_deletions: Sequence[Tuple[str, Path]],
    staging_dir: Optional[Path],
    attested_tier_c: bool,
) -> None:
    if _is_unattested_external_tier_c_batch(
        root, batch_targets, to_promote, validated_deletions, staging_dir, attested_tier_c
    ):
        _resolve_external_tier_c_canary()(root, to_promote, validated_deletions)


def _recover_and_scan_staging(
    root: Path,
    real_root: Path,
    staging_dir: Path,
    subdirs: Optional[List[str]],
    commit_train_key_path: Optional[Union[str, Path]],
    dry_run: bool,
) -> Tuple[TwoPhaseCommitEngine, List[Path], Path]:
    engine = TwoPhaseCommitEngine()
    engine.wal.repo_root = real_root
    if not dry_run:
        v3_norms = _recover_multi_batches_fail_closed(root, commit_train_key_path)
        engine.wal.recover(root, stale_age_sec=60.0, pre_rolled_back_norms=v3_norms)
        _prom_attr("_safe_reset_seqlock", _default_reset_seqlock)(
            root, commit_train_key_path, use_clear=True
        )
    staging_files = _consts._get_facade_attr(
        "_scan_staging_canonical", _ratchet_guards._scan_staging_canonical
    )(staging_dir, real_root, subdirs=subdirs)
    deleted_manifest = staging_dir / ".deleted_files.json"
    all_stg_json = _collect_staged_json_to_validate(
        staging_files, deleted_manifest, real_root, staging_dir
    )
    json_ok, json_errors = _consts._get_facade_attr(
        "validate_staging_json_files", _canary_mod.validate_staging_json_files
    )(staging_dir, all_stg_json)
    if not json_ok:
        raise TwoPhaseCommitError(f"Validazione JSON pre-commit fallita in staging: {json_errors}")
    return engine, staging_files, deleted_manifest


def _cleanup_staging_and_close_journal(
    cleanup_staging: bool,
    staging_dir: Path,
    staging_files: List[Path],
    deleted_manifest: Path,
    *,
    use_multi: bool,
    jf: Optional[Path],
    jr: Optional[Path],
    bd: Optional[Path],
) -> None:
    if cleanup_staging:
        _consts._get_facade_attr(
            "_cleanup_promoted_staging", _canary_mod._cleanup_promoted_staging
        )(
            staging_dir=staging_dir,
            promoted_files=staging_files,
            deleted_manifest=(deleted_manifest if deleted_manifest.exists() else None),
        )
    _close_promote_journal(use_multi=use_multi, jf=jf, jr=jr, bd=bd)


def _is_broker_tier_a_only_batch(
    root: Path, staging_dir: Path, staging_files: Sequence[Path], deleted_manifest: Path
) -> bool:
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
    tr = _prom_attr("classify_staging_tier", classify_staging_tier)(
        root, rel_paths, staging_dir=staging_dir
    )
    return (
        tr.get("effective_tier") == "TIER_A"
        and not tr.get("tier_b_paths")
        and not tr.get("tier_c_paths")
        and not tr.get("tier_redline_paths")
    )


def _move_staging_item_to_quarantine(
    item: Path, staging_dir: Path, quarantine_root: Path, excl_lanes: bool, shutil_mod: Any
) -> Optional[str]:
    try:
        rel = item.relative_to(staging_dir)
        if excl_lanes and is_lane_container_entry(rel.parts):
            return None
        if _is_reparse_point(item):
            os.rmdir(_win_long_path(item)) if (
                item.is_dir() and not item.is_symlink()
            ) else _unlink_with_retry(item)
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


def quarantine_staging(
    repo_root: Optional[Union[str, Path]] = None,
    staging_dirname: str = ".staging",
    *,
    lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Sposta i contenuti correnti di .staging/ (o lane) in quarantena isolata in %TEMP%."""
    import shutil

    root = _resolve_repo_root(repo_root)
    staging_dir, norm_lane = resolve_staging_dir(
        root,
        lane_id=lane_id,
        staging_dir=(
            None if (lane_id is not None and staging_dirname == ".staging") else staging_dirname
        ),
    )
    excl_lanes = norm_lane is None and staging_dir.name == ".staging"
    quarantine_root = (
        Path(tempfile.gettempdir())
        / "nk_2pc_staging_quarantine"
        / f"{_get_repo_hash16(root)}_{norm_lane or 'legacy'}_{int(time.time() * 1000)}"
    )
    moved_files: List[str] = []
    with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=10000, is_path=False):
        assert_no_active_tensor_session_for_quarantine(root, lane_id=norm_lane)
        if not staging_dir.exists():
            _ensure_staging_gitkeep(staging_dir)
            return {
                "status": "SUCCESS",
                "passed": True,
                "lane_id": norm_lane,
                "quarantine_dir": None,
                "quarantined_count": 0,
                "quarantined_files": [],
            }
        moved_files = [
            rel_s
            for item in sorted(list(staging_dir.rglob("*")))
            if (
                rel_s := _move_staging_item_to_quarantine(
                    item, staging_dir, quarantine_root, excl_lanes, shutil
                )
            )
            is not None
        ]
        _canary_mod._rmdir_empty_staging_dirs(staging_dir, excl_lanes)
        _ensure_staging_gitkeep(staging_dir)
    return {
        "status": "SUCCESS",
        "passed": True,
        "lane_id": norm_lane,
        "quarantine_dir": str(quarantine_root) if moved_files else None,
        "quarantined_count": len(moved_files),
        "quarantined_files": moved_files,
    }


def _resolve_eff_sandbox_required(
    root: Path,
    staging_dir: Path,
    staging_files: List[Path],
    deleted_manifest: Path,
    sandbox_report: Any,
    attested_tier_b: bool,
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


def _prepare_preswap_co_swapped_locks(
    root: Path,
    batch_targets: List[Tuple[str, Path]],
    to_promote: List[Tuple[Path, Path, Path, bytes, str]],
    validated_deletions: Sequence[Tuple[str, Path]],
    *,
    lock_opts: Dict[str, Any],
) -> Tuple[List[Tuple[str, str, Path, bytes, str]], List[str], List[Tuple[str, Path]]]:
    if not (lock_opts.get("post_commit_consolidate") and batch_targets):
        return [], [], list(batch_targets)
    prep_fn = _prom_attr("prepare_refrozen_lock_payloads", prepare_refrozen_lock_payloads)
    prepared = prep_fn(
        root,
        [(rp.as_posix(), stg_bytes) for _, rp, _, stg_bytes, _ in to_promote],
        [rd for rd, _ in validated_deletions],
        pre_lock_valid=bool(lock_opts.get("pre_lock_valid")),
        has_valid_gov_token=bool(lock_opts.get("has_valid_gov_token")),
        attested_tier_b=bool(lock_opts.get("attested_tier_b")),
        attested_tier_c=bool(lock_opts.get("attested_tier_c", False)),
        staging_dir=lock_opts.get("staging_dir"),
    )
    return (
        prepared,
        [lk_name for lk_name, _, _, _, _ in prepared],
        list(batch_targets) + [(lk_rel, lk_file) for _, lk_rel, lk_file, _, _ in prepared],
    )


def _persist_tier_c_snapshot_if_needed(
    root: Path,
    batch_id: str,
    active_manifest: Optional[Dict[str, Any]],
    bd: Optional[Path],
    *,
    attested_tier_c: bool,
) -> None:
    if attested_tier_c and active_manifest is not None and bd is not None:
        save_durable_rollback_snapshot(root, batch_id, active_manifest, bd)


def _assert_subdirs_and_staging_ready(
    root: Path, norm_lane: Optional[str], subdirs: Optional[List[str]], staging_dir: Path
) -> None:
    if subdirs and resolve_slot_path_for_2pc(root, lane_id=norm_lane).exists():
        raise TwoPhaseCommitError(
            "Promozione parziale subdirs vietata con sessione Tensor-RSI attiva."
        )
    if not staging_dir.exists():
        raise FileNotFoundError(f"Staging directory does not exist: {staging_dir}")


def _resolve_eff_ct_key(
    ct_key: Optional[Union[str, Path]],
    key_p: Optional[Union[str, Path]],
    ct_dir: Optional[Union[str, Path]],
) -> Optional[Union[str, Path]]:
    if ct_key is not None:
        return ct_key
    return (
        key_p
        if key_p is not None
        else (Path(ct_dir) / "commit_train_hmac.key" if ct_dir is not None else None)
    )


__all__ = [
    "_ORIG_EXT_CANARY",
    "_apply_fs_writes_and_deletes",
    "_apply_fs_writes_under_seqlock",
    "_assert_repo_not_readonly_online",
    "_assert_subdirs_and_staging_ready",
    "_build_promote_result",
    "_cleanup_staging_and_close_journal",
    "_default_reset_seqlock",
    "_ensure_staging_gitkeep",
    "_is_broker_tier_a_only_batch",
    "_is_unattested_external_tier_c_batch",
    "_make_batch_rollback_cb",
    "_maybe_run_external_tier_c_canary",
    "_move_staging_item_to_quarantine",
    "_persist_tier_c_snapshot_if_needed",
    "_prepare_preswap_co_swapped_locks",
    "_recover_and_scan_staging",
    "_reset_seqlock_if_incomplete",
    "_resolve_eff_ct_key",
    "_resolve_eff_sandbox_required",
    "_resolve_external_tier_c_canary",
    "_resolve_promote_context",
    "_run_post_swap_canary_or_rollback",
    "_run_rollback_and_reset_seqlock",
    "_validate_external_tier_c_staged_syntax",
    "quarantine_staging",
]
