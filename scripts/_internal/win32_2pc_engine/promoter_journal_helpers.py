# -*- coding: utf-8 -*-
"""Helper transazionali MultiBatchJournalV3, seqlock e precondizioni Broker Tier B per promoter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.commit_train_store import read_commit_train_head, set_commit_train_seqlock

from .constants import TwoPhaseCommitError
from .io_and_paths import _win_long_path
from .journal import BatchJournalV2
from .journal_multi import MultiBatchJournalV3
from .post_commit_consolidator import _roll_forward_committed_batch


def _begin_promote_journal(
    root: Path, batch_targets: List[Tuple[str, Path]], *, use_multi: bool, norm_lane: Optional[str], milestone: str,
) -> Tuple[str, Optional[Path], Optional[Path], Optional[Path], Optional[Dict[str, Any]]]:
    if not batch_targets:
        return "", None, None, None, None
    if use_multi:
        bid, jf, bd = MultiBatchJournalV3.begin_batch(root, batch_targets, lane_id=norm_lane, milestone=milestone)
        return bid, jf, None, bd, json.loads(_win_long_path(jf).read_text(encoding="utf-8-sig"))
    bid, jr, bd = BatchJournalV2.begin_batch(root, batch_targets)
    return bid, None, jr, bd, json.loads(_win_long_path(jr / "active_batch.json").read_text(encoding="utf-8-sig"))


def _recover_multi_batches_fail_closed(root: Path, ct_key: Optional[Union[str, Path]]) -> Set[str]:
    """Esegue recovery MultiBatchJournalV3 fallendo chiuso e restituisce i path rolled-back."""
    v3_norms: Set[str] = set()
    outcomes = MultiBatchJournalV3.recover_all_batches(
        root, roll_forward_cb=lambda m: _roll_forward_committed_batch(m, root, ct_key),
        rolled_back_norms_out=v3_norms,
    )
    failed = [o for o in outcomes if o.get("action") in ("ERROR", "UNKNOWN_STATE_ERROR")]
    if failed:
        raise TwoPhaseCommitError(f"Recovery MultiBatchJournalV3 fallito (fail-closed): {failed[:3]}")
    return v3_norms


def _mark_batch_committed_fs(
    eff_multi: bool, jf: Optional[Path], *, post_consolidate: bool,
    committed: List[Dict[str, Any]], deleted: List[str], stg_sha: str,
    pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool,
    bl_upd: Optional[Dict[str, Any]], exp_bl_sha: Optional[str],
    cleanup_staging: bool, staging_dir: Path, staging_files: List[Path],
    co_swapped_locks: Sequence[str] = (), attested_tier_c: bool = False,
) -> None:
    if not (eff_multi and jf is not None):
        return
    MultiBatchJournalV3.transition_state(
        jf, "COMMITTED_FS",
        extra={
            "post_consolidate": bool(post_consolidate), "committed_files": [c["relative_path"] for c in committed],
            "deleted_files": deleted, "staging_manifest_sha256": stg_sha,
            "pre_lock_valid": bool(pre_lock_valid), "has_valid_gov_token": bool(has_valid_gov_token),
            "attested_tier_b": bool(attested_tier_b), "attested_tier_c": bool(attested_tier_c),
            "baseline_metrics_update": bl_upd, "expected_baseline_sha256": exp_bl_sha,
            "cleanup_staging": bool(cleanup_staging), "staging_dir": str(staging_dir),
            "staging_files_rel": [p.relative_to(staging_dir).as_posix() for p in staging_files],
            "co_swapped_locks": [str(lk) for lk in co_swapped_locks if str(lk)],
        },
    )


def _close_promote_journal(*, use_multi: bool, jf: Optional[Path], jr: Optional[Path], bd: Optional[Path]) -> None:
    if use_multi and jf is not None:
        MultiBatchJournalV3.transition_state(jf, "FINALIZED")
        MultiBatchJournalV3.cleanup_batch(jf, bd)
    elif jr is not None:
        BatchJournalV2.cleanup_journal(jr, bd)


def _clear_orphaned_seqlock(root: Path, key_path: Optional[Union[str, Path]]) -> None:
    """Ripulisce eventuali seqlock_writing/dispari orfani dopo recovery o eccezione post-swap."""
    head = read_commit_train_head(root, verify_hmac=False, key_path=key_path)
    sl_seq = head.get("seqlock_seq")
    if bool(head.get("seqlock_writing")) or (isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1):
        set_commit_train_seqlock(root, writing=False, key_path=key_path)
