# -*- coding: utf-8 -*-
# [ROLE]: FIFO Commit Train 2PC queue, Priority Barrier, CAS verification, and promotion.
"""Orchestratore Commit Train 2PC (queue FIFO, Priority Barrier, CAS) e helper pipeline 2PC."""

from __future__ import annotations

import importlib
import inspect
import json
import os
import sys
import tempfile  # noqa: F401
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import (
    CommitTrainOutcomeV1,
    has_commit_train_store,
    read_commit_train_head,
    set_commit_train_seqlock,
)
from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.lane_leases import get_process_create_time_epoch, is_pid_lease_alive
from _internal.nk_common.lane_registry import _parallel_root
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    ensure_nvme_local_dir,
    repo_path_hash12,
)  # noqa: F401
from _internal.nk_common.paths import resolve_staging_dir, validate_lane_id

from . import guards_ratchet as _ratchet_guards
from .constants import (
    TwoPhaseCommitError,
    _resolve_repo_root,
    _win_long_path,
    compute_sha256,
    get_repo_batch_mutex_name,
)
from .delta_regate import evaluate_occ_and_ast_gate, run_delta_regate
from .journal import _clear_orphaned_seqlock
from .mutex import Win32NamedMutex
from .tensor_session_guard import (
    close_active_tensor_session_post_commit,
    compute_staging_manifest_sha256,
    consolidate_post_commit,
    verify_staged_payloads_tensor_session,
)


def resolve_commit_train_queue_path(
    root: Union[str, Path],
    queue_path: Optional[Union[str, Path]] = None,
    *,
    create_dir: bool = True,
) -> Path:
    """Restituisce NK_PARALLEL_DIR/<repo12>/commit_train_queue.json o path esplicito."""
    if queue_path is not None:
        cand = Path(queue_path)
        if is_reparse_entry(cand) or is_reparse_entry(cand.parent):
            raise OSError(f"Reparse point vietato su queue_path: {cand}")
        return cand.resolve()
    base_dir = (
        _parallel_root(create_dir=create_dir)
        if "NK_PARALLEL_DIR" in os.environ
        else ensure_nvme_local_dir(
            Path(tempfile.gettempdir()) / "nk_parallel", "nk_parallel", create_dir=create_dir
        )
    )
    repo_dir = base_dir / repo_path_hash12(Path(root).resolve())
    if is_reparse_entry(repo_dir):
        raise OSError(f"Reparse point vietato su {repo_dir}")
    if create_dir:
        repo_dir.mkdir(parents=True, exist_ok=True)
    return repo_dir / "commit_train_queue.json"


def _queue_mutex(
    root: Union[str, Path], queue_path: Optional[Union[str, Path]] = None
) -> FailClosedNamedMutex:
    target = Path(queue_path).resolve() if queue_path is not None else Path(root).resolve()
    return FailClosedNamedMutex(
        f"Local\\NK_CommitTrainQueue_{repo_path_hash12(target)}", wait_ms=5000
    )


def _load_queue_unlocked(q_path: Path) -> Dict[str, Any]:
    if is_reparse_entry(q_path):
        raise OSError(f"Reparse point vietato su {q_path}")
    if not q_path.is_file():
        return {"version": 1, "items": []}
    raw = json.loads(q_path.read_text(encoding="utf-8-sig"))
    return (
        raw
        if isinstance(raw, dict) and isinstance(raw.get("items"), list)
        else {"version": 1, "items": []}
    )


def _save_queue_unlocked(q_path: Path, data: Dict[str, Any]) -> None:
    ok, err = atomic_write_json(
        q_path,
        data,
        indent=2,
        ensure_ascii=False,
        ensure_parent=True,
        fsync_data=False,
        reparse_check=is_reparse_entry,
    )
    if not ok:
        raise OSError(f"Scrittura atomica commit_train_queue fallita: {err}")


def _reap_dead_items(items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], bool]:
    kept, changed = [], False
    for item in items:
        if not isinstance(item, dict) or not item.get("lane_id"):
            changed = True
            continue
        if is_pid_lease_alive(int(item.get("pid", 0) or 0), item.get("process_create_time_epoch")):
            kept.append(item)
        else:
            changed = True
    return kept, changed


def enqueue_lane(
    root: Union[str, Path],
    lane_id: str,
    *,
    rebase_count: int = 0,
    staging_manifest_sha256: str = "",
    pid: Optional[int] = None,
    barrier_threshold: int = 2,
    queue_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Accoda o aggiorna una lane nella coda Commit Train sotto Named Mutex."""
    norm_lane, eff_pid = validate_lane_id(lane_id), int(pid if pid is not None else os.getpid())
    q_path, ctime = (
        resolve_commit_train_queue_path(root, queue_path),
        get_process_create_time_epoch(eff_pid),
    )
    with _queue_mutex(root, queue_path):
        data = _load_queue_unlocked(q_path)
        items, _ = _reap_dead_items(data["items"])
        for existing in items:
            if existing["lane_id"] == norm_lane:
                existing["pid"], existing["process_create_time_epoch"] = eff_pid, ctime
                existing["staging_manifest_sha256"] = str(
                    staging_manifest_sha256 or existing.get("staging_manifest_sha256", "")
                )
                data["items"] = items
                _save_queue_unlocked(q_path, data)
                return dict(existing)
        rc = max(0, int(rebase_count))
        rec: Dict[str, Any] = {
            "ticket_id": f"tk_{uuid.uuid4().hex[:10]}",
            "lane_id": norm_lane,
            "pid": eff_pid,
            "process_create_time_epoch": ctime,
            "enqueued_at": time.time(),
            "rebase_count": rc,
            "priority_barrier": rc >= max(1, int(barrier_threshold)),
            "staging_manifest_sha256": str(staging_manifest_sha256 or ""),
        }
        items.append(rec)
        data["items"] = items
        _save_queue_unlocked(q_path, data)
        return dict(rec)


def record_rebase_and_promote_barrier(
    root: Union[str, Path],
    lane_id: str,
    *,
    barrier_threshold: int = 2,
    queue_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Incrementa rebase_count e attiva priority_barrier oltre threshold anti-starvation."""
    norm_lane, q_path = validate_lane_id(lane_id), resolve_commit_train_queue_path(root, queue_path)
    with _queue_mutex(root, queue_path):
        data = _load_queue_unlocked(q_path)
        items, _ = _reap_dead_items(data["items"])
        for item in items:
            if item["lane_id"] == norm_lane:
                item["rebase_count"] = int(item.get("rebase_count", 0)) + 1
                if item["rebase_count"] >= max(1, int(barrier_threshold)):
                    item["priority_barrier"] = True
                data["items"] = items
                _save_queue_unlocked(q_path, data)
                return dict(item)
    return enqueue_lane(
        root, norm_lane, rebase_count=1, barrier_threshold=barrier_threshold, queue_path=queue_path
    )


def _resolve_ro_queue_if_present(
    root: Union[str, Path], queue_path: Optional[Union[str, Path]]
) -> Optional[Path]:
    q_path = resolve_commit_train_queue_path(root, queue_path, create_dir=False)
    if is_reparse_entry(q_path):
        raise OSError(f"Reparse point vietato su {q_path}")
    return q_path if q_path.is_file() else None


def is_lane_turn(
    root: Union[str, Path], lane_id: str, *, queue_path: Optional[Union[str, Path]] = None
) -> Tuple[bool, Optional[str]]:
    """Verifica se lane_id puo avanzare rispettando eventuali Priority Barrier Ticket."""
    norm_lane = validate_lane_id(lane_id)
    if (q_path := _resolve_ro_queue_if_present(root, queue_path)) is None:
        return True, None
    with _queue_mutex(root, queue_path):
        data = _load_queue_unlocked(q_path)
        items, changed = _reap_dead_items(data["items"])
        if changed:
            data["items"] = items
            _save_queue_unlocked(q_path, data)
    barriers = [it for it in items if bool(it.get("priority_barrier", False))]
    if barriers:
        leader = barriers[0]["lane_id"]
        return (leader == norm_lane), (None if leader == norm_lane else leader)
    return True, None


def dequeue_lane(
    root: Union[str, Path], lane_id: str, *, queue_path: Optional[Union[str, Path]] = None
) -> bool:
    """Rimuove lane_id dalla coda Commit Train al termine o abort definitivo."""
    norm_lane = validate_lane_id(lane_id)
    if (q_path := _resolve_ro_queue_if_present(root, queue_path)) is None:
        return False
    with _queue_mutex(root, queue_path):
        data = _load_queue_unlocked(q_path)
        before = len(data["items"])
        data["items"] = [
            it for it in data["items"] if isinstance(it, dict) and it.get("lane_id") != norm_lane
        ]
        removed = len(data["items"]) < before
        if removed:
            _save_queue_unlocked(q_path, data)
        return removed


def list_queue_items(
    root: Union[str, Path], *, queue_path: Optional[Union[str, Path]] = None
) -> List[Dict[str, Any]]:
    """Restituisce gli elementi vivi ordinati della coda Commit Train."""
    if (q_path := _resolve_ro_queue_if_present(root, queue_path)) is None:
        return []
    with _queue_mutex(root, queue_path):
        data = _load_queue_unlocked(q_path)
        items, changed = _reap_dead_items(data["items"])
        if changed:
            data["items"] = items
            _save_queue_unlocked(q_path, data)
        return [dict(it) for it in items]


def _fail_outcome(
    status: str, lane_id: str, msg: str, *, rebases: int = 0, barrier: bool = False
) -> CommitTrainOutcomeV1:
    return CommitTrainOutcomeV1(
        passed=False,
        status=status,
        lane_id=lane_id,
        rebase_attempts=rebases,
        priority_barrier_used=barrier,
        message=msg,
    )


def _lookup_lane_base_seq_checked(
    root: Path, norm_lane: str
) -> Tuple[Optional[int], Optional[Exception]]:
    try:
        from _internal.nk_common import lane_registry as _lr

        rec: Any = _lr.get_lane_record(root, norm_lane)
        if (
            isinstance(rec, dict)
            and isinstance((raw_seq := rec.get("base_repo_seq")), int)
            and not isinstance(raw_seq, bool)
            and raw_seq >= 0
        ):
            return int(raw_seq), None
    except (OSError, ValueError) as exc:
        return None, exc
    return None, None


def _lookup_lane_base_seq(root: Path, norm_lane: str) -> Optional[int]:
    return _lookup_lane_base_seq_checked(root, norm_lane)[0]


_ORIG_LOOKUP_LANE_BASE_SEQ = _lookup_lane_base_seq


def _lookup_lane_seq_fail_closed(root: Path, norm_lane: str) -> Optional[int]:
    lookup_exc: Optional[Exception] = None
    reg_seq, lookup_exc = (
        _lookup_lane_base_seq_checked(root, norm_lane)
        if _lookup_lane_base_seq is _ORIG_LOOKUP_LANE_BASE_SEQ
        else (_lookup_lane_base_seq(root, norm_lane), None)
    )
    if reg_seq is not None:
        return reg_seq
    if lookup_exc is not None:
        raise ValueError(
            f"Impossibile risolvere base_repo_seq per lane '{norm_lane}': "
            f"errore lettura lane_registry ({lookup_exc})."
        ) from lookup_exc
    if has_commit_train_store(root) and str(norm_lane or "").strip():
        raise ValueError(
            f"base_repo_seq mancante per lane '{norm_lane}' con Commit Train attivo: "
            "passare --base-seq o registrare la lane."
        )
    return None


def _resolve_effective_base_seq(
    root: Path, norm_lane: str, base_seq: int, *, key_path: Optional[Union[str, Path]]
) -> int:
    if isinstance(base_seq, bool):
        raise ValueError(f"base_seq non valido: {base_seq!r}")
    if base_seq is not None and int(base_seq) >= 0:
        return int(base_seq)
    if (reg_seq := _lookup_lane_seq_fail_closed(root, norm_lane)) is not None:
        return reg_seq
    return int(read_commit_train_head(root, key_path=key_path).get("seq", 0))


def _wait_for_priority_barrier_turn(
    root: Path, norm_lane: str, *, queue_path: Optional[Union[str, Path]], barrier_wait_sec: float
) -> Tuple[bool, Optional[str]]:
    turn_ok, blocker = is_lane_turn(root, norm_lane, queue_path=queue_path)
    if turn_ok or not (float(barrier_wait_sec) > 0.0):
        return turn_ok, blocker
    deadline = time.monotonic() + float(barrier_wait_sec)
    while not turn_ok:
        if (remaining := deadline - time.monotonic()) <= 0.0:
            break
        time.sleep(min(0.25, float(barrier_wait_sec), remaining))
        turn_ok, blocker = is_lane_turn(root, norm_lane, queue_path=queue_path)
    return turn_ok, blocker


def _execute_l1_cas_promote(
    root: Path,
    norm_lane: str,
    validated_seq: int,
    promote_kw: Dict[str, Any],
    *,
    key_path: Optional[Union[str, Path]],
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    from .promoter import promote_staging_to_production

    with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=15000, is_path=False):
        if int(read_commit_train_head(root, key_path=key_path).get("seq", 0)) != validated_seq:
            return True, None
        res = promote_staging_to_production(
            repo_root=root,
            lane_id=norm_lane,
            expected_head_seq=validated_seq,
            use_multi_journal=True,
            post_commit_consolidate=True,
            commit_train_key_path=key_path,
            flush_deferred=False,
            **promote_kw,
        )
    _best_effort_flush_deferred_z2(root)
    return False, res


def _build_success_outcome(
    norm_lane: str, res: Dict[str, Any], rebases: int, barrier_used: bool
) -> CommitTrainOutcomeV1:
    return CommitTrainOutcomeV1(
        passed=True,
        status="COMMITTED",
        lane_id=norm_lane,
        batch_id=str(res.get("batch_id") or ""),
        committed_seq=int(res.get("committed_seq", 0)),
        rebase_attempts=rebases,
        priority_barrier_used=barrier_used,
        committed_files=[str(c["relative_path"]) for c in res.get("committed_files", ())],
        deleted_files=list(res.get("deleted_files", ())),
        message="Promozione Commit Train completata con successo.",
    )


def run_commit_train_promote(
    repo_root: Optional[Union[str, Path]],
    *,
    lane_id: Optional[str] = None,
    base_seq: int = -1,
    milestone: Optional[str] = None,
    base_signatures: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
    max_rebases: int = 3,
    barrier_threshold: int = 2,
    barrier_wait_sec: float = 0.0,
    verify_baseline: bool = False,
    allow_governance_override: bool = False,
    governance_override_reason: Optional[str] = None,
    governance_token: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None,
    git_sync: bool = False,
    cleanup_staging: bool = True,
    run_gates_fn: Optional[Callable[[Path, int], Dict[str, Any]]] = None,
    baseline_metrics_update: Optional[Dict[str, Any]] = None,
    expected_baseline_sha256: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    queue_path: Optional[Union[str, Path]] = None,
) -> CommitTrainOutcomeV1:
    """Esegue OCC+AST pre-L1, Delta Re-Gate fuori da L1 e commit atomico CAS in L1."""
    if not lane_id or not str(lane_id).strip():
        return _fail_outcome("INVALID_LANE", "legacy", "Commit Train richiede --lane-id esplicito.")
    root = _resolve_repo_root(repo_root)
    staging_dir, norm_lane = resolve_staging_dir(root, lane_id=lane_id)
    assert norm_lane is not None
    eff_base_seq = _resolve_effective_base_seq(root, norm_lane, base_seq, key_path=key_path)
    enqueue_lane(
        root,
        norm_lane,
        staging_manifest_sha256=compute_staging_manifest_sha256(staging_dir, exclude_lanes=False),
        barrier_threshold=barrier_threshold,
        queue_path=queue_path,
    )
    promote_kw: Dict[str, Any] = {
        "milestone": milestone,
        "git_sync": git_sync,
        "verify_baseline": verify_baseline,
        "cleanup_staging": cleanup_staging,
        "allow_governance_override": allow_governance_override,
        "governance_override_reason": governance_override_reason,
        "sandbox_report": sandbox_report,
        "governance_token": governance_token,
        "baseline_metrics_update": baseline_metrics_update,
        "expected_baseline_sha256": expected_baseline_sha256,
    }
    rebases, barrier_used = 0, False
    try:
        for _attempt in range(max(0, int(max_rebases)) + 1):
            occ = evaluate_occ_and_ast_gate(
                root,
                staging_dir,
                base_seq=eff_base_seq,
                base_signatures=base_signatures,
                exclude_lanes=False,
                key_path=key_path,
            )
            if not occ["passed"]:
                return _fail_outcome(
                    str(occ["status"]),
                    norm_lane,
                    str(occ.get("unified_diff") or occ["status"])[:600],
                    rebases=rebases,
                    barrier=barrier_used,
                )
            regate = run_delta_regate(
                root, staging_dir, lane_id=norm_lane, run_gates_fn=run_gates_fn, key_path=key_path
            )
            if not regate["passed"]:
                return _fail_outcome(
                    "REGATE_FAILED",
                    norm_lane,
                    "; ".join(regate.get("violations", ())) or "REGATE_FAILED",
                    rebases=rebases,
                    barrier=barrier_used,
                )
            turn_ok, blocker = _wait_for_priority_barrier_turn(
                root, norm_lane, queue_path=queue_path, barrier_wait_sec=barrier_wait_sec
            )
            if not turn_ok:
                return _fail_outcome(
                    "BLOCKED_BY_PRIORITY_BARRIER",
                    norm_lane,
                    f"In attesa Priority Barrier Ticket della lane {blocker}.",
                    rebases=rebases,
                    barrier=barrier_used,
                )
            cas_advanced, res = _execute_l1_cas_promote(
                root, norm_lane, int(regate["validated_seq"]), promote_kw, key_path=key_path
            )
            if cas_advanced:
                q_item = record_rebase_and_promote_barrier(
                    root, norm_lane, barrier_threshold=barrier_threshold, queue_path=queue_path
                )
                rebases += 1
                barrier_used = barrier_used or bool(q_item.get("priority_barrier"))
                continue
            assert res is not None
            return _build_success_outcome(norm_lane, res, rebases, barrier_used)
        return _fail_outcome(
            "MAX_REBASES_EXCEEDED",
            norm_lane,
            f"Superato limite di {max_rebases} rebase concorrenti in Commit Train.",
            rebases=rebases,
            barrier=barrier_used,
        )
    finally:
        dequeue_lane(root, norm_lane, queue_path=queue_path)


def _filter_to_promote_entries(
    staged_payloads: List[Tuple[Path, Path, Path, bytes, str]], unchanged: List[str]
) -> List[Tuple[Path, Path, Path, bytes, str]]:
    to_promote: List[Tuple[Path, Path, Path, bytes, str]] = []
    for stg_file, rel_path, prod_file, stg_bytes, stg_sha in staged_payloads:
        prod_lp = _win_long_path(prod_file)
        if (
            prod_lp.exists()
            and prod_lp.is_file()
            and stg_sha == compute_sha256(prod_lp.read_bytes())
        ):
            unchanged.append(str(rel_path))
            continue
        to_promote.append((stg_file, rel_path, prod_file, stg_bytes, stg_sha))
    return to_promote


def _verify_in_memory_tensor_payloads(
    root: Path,
    staged_payloads: List[Tuple[Path, Path, Path, bytes, str]],
    deleted_manifest: Path,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    precomputed_deleted_bytes: Optional[bytes] = None,
) -> None:
    in_mem_payloads: Dict[str, bytes] = {
        rel_path.as_posix(): stg_bytes for _, rel_path, _, stg_bytes, _ in staged_payloads
    }
    if precomputed_deleted_bytes is not None:
        in_mem_payloads[".deleted_files.json"] = precomputed_deleted_bytes
    elif deleted_manifest.exists() and deleted_manifest.is_file():
        in_mem_payloads[".deleted_files.json"] = _win_long_path(deleted_manifest).read_bytes()
    verify_staged_payloads_tensor_session(
        root, in_mem_payloads, lane_id=lane_id, staging_dir=staging_dir
    )


def _invoke_targeted_purge(
    purge_fn: Any, root: Path, committed: List[Dict[str, Any]], deleted: List[str]
) -> None:
    touched_py = [
        str(c["relative_path"])
        for c in committed
        if str(c.get("relative_path", "")).lower().endswith(".py")
    ] + [str(d) for d in deleted if str(d).lower().endswith(".py")]
    try:
        params = inspect.signature(purge_fn).parameters
        accepts_touched = "touched_rel_paths" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts_touched = False
    purge_fn(root, touched_rel_paths=touched_py) if accepts_touched else purge_fn(root)


def _assert_pre_swap_cas_and_subdirs(
    root: Path,
    norm_lane: Optional[str],
    expected_head_seq: Optional[int],
    key_path: Optional[Union[str, Path]],
    *,
    post_consolidate: bool = False,
    bl_upd: Optional[Dict[str, Any]] = None,
    exp_bl_sha: Optional[str] = None,
) -> None:
    _ = norm_lane
    if expected_head_seq is not None:
        cur_seq = int(read_commit_train_head(root, key_path=key_path).get("seq", 0))
        if cur_seq != int(expected_head_seq):
            raise TwoPhaseCommitError(
                f"COMMIT_TRAIN_CAS_CONFLICT: head.seq {cur_seq} != {expected_head_seq}"
            )
    if post_consolidate and bl_upd is not None and exp_bl_sha is not None:
        from _internal.quality_baseline_manager.ratchet_core import check_baseline_cas

        cas_ok, _cur_sha, cas_err = check_baseline_cas(
            root / "nk_tracking" / "quality_baseline.json", exp_bl_sha
        )
        if not cas_ok and cas_err is not None:
            raise TwoPhaseCommitError(str(cas_err.get("message") or cas_err))


def _safe_reset_seqlock(
    root: Path, key_path: Optional[Union[str, Path]], *, use_clear: bool = False
) -> None:
    try:
        _clear_orphaned_seqlock(root, key_path) if use_clear else set_commit_train_seqlock(
            root, writing=False, key_path=key_path
        )
    except (OSError, ValueError, TimeoutError, TwoPhaseCommitError) as exc:
        sys.stderr.write(f"[2PC] Seqlock cleanup non critico fallito: {exc}\n")


def _run_post_commit_consolidation(
    root: Path,
    *,
    bid: str,
    post_consolidate: bool,
    norm_lane: Optional[str],
    milestone: Optional[str],
    committed: List[Dict[str, Any]],
    deleted: List[str],
    stg_sha: str,
    bl_upd: Optional[Dict[str, Any]],
    exp_bl_sha: Optional[str],
    ct_key: Optional[Union[str, Path]],
    pre_lock_valid: bool = True,
    has_valid_gov_token: bool = False,
    attested_tier_b: bool = False,
    attested_tier_c: bool = False,
    pre_refrozen_locks: Sequence[str] = (),
) -> Dict[str, Any]:
    if post_consolidate:
        return consolidate_post_commit(
            root,
            batch_id=bid or f"batch_{uuid.uuid4().hex[:8]}",
            lane_id=norm_lane,
            milestone=milestone,
            committed_files=[c["relative_path"] for c in committed],
            deleted_files=deleted,
            staging_manifest_sha256=stg_sha,
            baseline_metrics_update=bl_upd,
            expected_baseline_sha256=exp_bl_sha,
            key_path=ct_key,
            pre_lock_valid=pre_lock_valid,
            has_valid_gov_token=has_valid_gov_token,
            attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c,
            pre_refrozen_locks=pre_refrozen_locks,
        )
    close_active_tensor_session_post_commit(root, lane_id=norm_lane)
    return {}


def _best_effort_flush_deferred_z2(root: Path) -> bool:
    try:
        from _internal.nk_common.session_grant_store import flush_deferred_z2

        return bool(flush_deferred_z2(root))
    except RuntimeError as exc:
        if "LOCK_ORDER_VIOLATION" in str(exc):
            raise
        return False
    except (ImportError, OSError, ValueError):
        return False


def _attach_sandbox_sig_kw(
    kw: Dict[str, Any], params: Any, attested_tier_b: bool, sandbox_report: Any
) -> None:
    if attested_tier_b and sandbox_report is not None and "require_signature" in params:
        kw["require_signature"] = True


def _invoke_sandbox_evidence_gate(
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]],
    staging_files: List[Path],
    staging_dir: Path,
    root: Path,
    stg_manifest_sha: str,
    *,
    attested_tier_b: bool = False,
) -> None:
    if attested_tier_b and sandbox_report is None:
        raise TwoPhaseCommitError(
            "Promozione Broker Tier B richiede sandbox_report firmato obbligatorio."
        )
    fn = _ratchet_guards._validate_sandbox_evidence_in_batch
    params = inspect.signature(fn).parameters
    kw = {
        k: v
        for k, v in (("repo_root", root), ("staging_manifest_sha256", stg_manifest_sha))
        if k in params
    }
    _attach_sandbox_sig_kw(kw, params, attested_tier_b, sandbox_report)
    fn(sandbox_report, staging_files, staging_dir, **kw)


_LAZY_EXPORT_MAP = {
    "promote_staging_to_production": (
        "_internal.win32_2pc_engine.promoter",
        "promote_staging_to_production",
    )
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORT_MAP.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(target[0]), target[1])


__all__ = [
    "dequeue_lane",
    "enqueue_lane",
    "is_lane_turn",
    "list_queue_items",
    "promote_staging_to_production",
    "record_rebase_and_promote_barrier",
    "resolve_commit_train_queue_path",
    "run_commit_train_promote",
]
