# -*- coding: utf-8 -*-
"""Bonifica GC work-conserving e reparse-safe per artefatti %TEMP% e .staging/lanes."""

from __future__ import annotations

import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.lane_leases import list_active_leases
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_session_bootstrap.temp_gc_diag import (
    clean_empty_sentinel_children as _clean_empty_sentinel_children,
    gc_diagnostics_impl,
    has_only_empty_or_sentinel_tree,
    latest_tree_mtime,
)
from _internal.nk_session_bootstrap.wal_hygiene import is_wal_filename, safe_remove_dir, safe_remove_file

_UUID_TAIL_RE = re.compile(r"_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", flags=re.IGNORECASE)
_TEMP_PREFIX_REPORTS = ("FORENSIC_INSPECTOR_", "PROMPT_A_", "PROMPT_B_")
_ORPHAN_TEMP_DIR_PREFIXES: Tuple[str, ...] = (
    "nk_g1_fast_vtpl_", "nk_g1_tc_tpl_", "nk_somega_ov_", "nk_pytest_iso_",
    "nk_cmd_iso_", "nk_audit_base_", "nk_audit_slots_", "nk_mut_bt_", "nk_mut_wbt_", "nk_sbfl_",
    "nk_r4a_verify_", "nk_r4_unified_", "nk_dast_stg_", "nk_pytest_run_",
    "nk_cprobe_", "nk_g1_", "nk_fe_shadow_", "nk_r5_auth_", "nk_2pc_journal_",
    "nk_v2_stills", "nk_meas_", "nk_post2pc_", "nk_pres_unpack",
    "nk_mem_cache", "nk_heal_snapshots", "nk_2pc_staging_quarantine",
)
_ACTIVE_PROTECTED_TEMP_DIRS: FrozenSet[str] = frozenset({
    "nk_hooks", "nk_2pc_wal", "nk_bootstrap", "nk_diagnostics",
    "nk_2pc_posix_locks", "nk_cache", "nk_parallel",
})
_ACTIVE_DIR_MIN_TTL_HOURS: float = 24.0
_SORTED_ORPHAN_PREFIXES: Tuple[str, ...] = tuple(
    sorted((p for p in _ORPHAN_TEMP_DIR_PREFIXES if p != "nk_2pc_journal_"), key=len, reverse=True)
)
_HOOKS_GC_KEEP_PREFIXES: Tuple[str, ...] = ("l0_gate_", "intake_seal_", "session_start_cache_", "acs_thresholds_cache")
_HOOKS_LONG_TTL_SEC, _HOOKS_ORCH_TTL_SEC, _HOOKS_BROWSER_TTL_SEC = 72.0 * 3600.0, 1800.0, 600.0
_PERIODIC_TEMP_GC_INTERVAL_SEC = 21600.0
_PERIODIC_TEMP_GC_BACKOFF: Tuple[float, ...] = (60.0, 300.0, 900.0, 3600.0, 21600.0)
_PERIODIC_TEMP_GC_STAMP: str = ".temp_gc_last_run.json"

_ORIG_TEMPFILE = tempfile
_ORIG_ATOMIC_WRITE_JSON = atomic_write_json
_ORIG_LIST_ACTIVE_LEASES = list_active_leases
_ORIG_LIST_ACTIVE_LANES = list_active_lanes


def _pf_mod() -> Optional[Any]:
    return sys.modules.get(f"{__package__}.preflight") if __package__ else None


def _compute_deadline(time_budget_sec: Optional[float]) -> Optional[float]:
    return None if time_budget_sec is None else time.perf_counter() + max(0.01, float(time_budget_sec))


def _slice_cat_deadline(total_deadline: Optional[float], rem_cats: int) -> Optional[float]:
    if total_deadline is None:
        return None
    now_pc = time.perf_counter()
    return now_pc + (max(0.0, total_deadline - now_pc) / max(1, rem_cats))


def _budget_exhausted(count: int, max_items: Optional[int], deadline: Optional[float]) -> bool:
    return (max_items is not None and count >= max_items) or (deadline is not None and time.perf_counter() >= deadline)


def _should_skip_prefix_entry(e: Any, prefix: str, skip_names: Set[str]) -> bool:
    return bool((prefix and not e.name.startswith(prefix)) or e.name.lower() in skip_names)


def _mark_trunc(acc: Optional[List[int]], count: int = 1) -> None:
    if acc is not None:
        acc[0], acc[1] = 1, acc[1] + max(1, count)


def _unlink_stale_diags(cands: List[Tuple[float, str, Path]], cutoff_ts: float, deadline: Optional[float]) -> List[str]:
    removed: List[str] = []
    for mtime, name, ep in cands:
        if _budget_exhausted(0, None, deadline):
            break
        if mtime <= cutoff_ts:
            try:
                ep.unlink(missing_ok=True)
                removed.append(name)
            except OSError:
                continue
    return removed


def _gc_diagnostics(
    tmp_root: Path, active_h12: str, cutoff_ts: float, keep_recent: int,
    deadline: Optional[float] = None, max_items: Optional[int] = None, trunc_acc: Optional[List[int]] = None,
    diag_cursor: int = 0, cursor_out: Optional[List[int]] = None, dry_run: bool = False,
) -> List[str]:
    """Streaming O(K) min-heap GC per nk_diagnostics con cursore rotante e deadline."""
    del active_h12
    return gc_diagnostics_impl(
        tmp_root, cutoff_ts, keep_recent, deadline=deadline, max_items=max_items,
        trunc_acc=trunc_acc, diag_cursor=diag_cursor, cursor_out=cursor_out,
        budget_fn=_budget_exhausted, mark_trunc_fn=_mark_trunc, dry_run=dry_run,
    )


def _apply_prefix_dir_removal(dp: Path, mtime: float, cutoff_ts: float, remove_empty: bool, skipped_locked: Optional[List[str]] = None) -> bool:
    try:
        if remove_empty and not _clean_empty_sentinel_children(dp):
            dp.rmdir()
            return True
        if mtime <= cutoff_ts:
            if safe_remove_dir(dp):
                return True
            if skipped_locked is not None and dp.exists():
                skipped_locked.append(dp.name)
    except OSError as exc:
        if skipped_locked is not None and (getattr(exc, "winerror", None) in (32, 33) or isinstance(exc, PermissionError)):
            skipped_locked.append(dp.name)
        return False
    return False


def _gc_single_prefix_dir(
    dp: Path, mtime: float, cutoff_ts: float, remove_empty: bool, *, dry_run: bool = False, skipped_locked: Optional[List[str]] = None,
) -> bool:
    if dry_run:
        return _is_dir_eligible_for_gc(dp, mtime, cutoff_ts, remove_empty)
    return _apply_prefix_dir_removal(dp, mtime, cutoff_ts, remove_empty, skipped_locked=skipped_locked)


def _is_dir_eligible_for_gc(dp: Path, mtime: float, cutoff_ts: float, remove_empty: bool) -> bool:
    return True if mtime <= cutoff_ts else (remove_empty and has_only_empty_or_sentinel_tree(dp))


def _try_gc_prefix_dir_entry(
    e: os.DirEntry[str], cutoff_ts: float, remove_empty: bool, recursive_mtime: bool,
    max_items: Optional[int], removed: List[str], trunc_acc: Optional[List[int]],
    deadline: Optional[float] = None, dry_run: bool = False,
) -> Optional[bool]:
    """Valuta ed esegue il GC su una singola entry; ritorna None se raggiunto max_items."""
    dp = Path(e.path)
    if is_reparse_entry(dp) or not e.is_dir(follow_symlinks=False):
        return False
    mtime = float(e.stat(follow_symlinks=False).st_mtime)
    if recursive_mtime:
        mtime = latest_tree_mtime(dp, mtime, deadline=deadline)
    if not _is_dir_eligible_for_gc(dp, mtime, cutoff_ts, remove_empty):
        return False
    if max_items is not None and len(removed) >= max_items:
        _mark_trunc(trunc_acc)
        return None
    return _gc_single_prefix_dir(dp, mtime, cutoff_ts, remove_empty, dry_run=dry_run)


def _gc_dir_prefixes(
    base_dir: Path, cutoff_ts: float, *, prefix: str = "", skip_names: Set[str] = frozenset(),
    remove_empty: bool = False, max_items: Optional[int] = None, deadline: Optional[float] = None,
    trunc_acc: Optional[List[int]] = None, recursive_mtime: bool = False, dry_run: bool = False,
) -> List[str]:
    if not base_dir.is_dir() or is_reparse_entry(base_dir):
        return []
    removed: List[str] = []
    try:
        with os.scandir(base_dir) as it:
            for e in it:
                if _budget_exhausted(0, None, deadline):
                    _mark_trunc(trunc_acc)
                    break
                if _should_skip_prefix_entry(e, prefix, skip_names):
                    continue
                res = _try_gc_prefix_dir_entry(
                    e, cutoff_ts, remove_empty, recursive_mtime, max_items, removed, trunc_acc,
                    deadline=deadline, dry_run=dry_run,
                )
                if res is None:
                    break
                if res:
                    removed.append(e.name)
    except OSError:
        return removed
    return removed


def _is_orphan_wal_file_safe_to_gc(wf: Path, cutoff_ts: float) -> bool:
    try:
        if float(wf.stat(follow_symlinks=False).st_mtime) > cutoff_ts:
            return False
        data = json.loads(wf.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    if str(data.get("state", "")).strip().upper() in ("COMMITTED", "COMMITTED_FS", "ABORTED"):
        return True
    raw_tgt = str(data.get("target_path", "")).strip()
    return bool(raw_tgt) and not Path(raw_tgt).exists()


def _try_gc_single_wal_bucket(dp: Path, cutoff_ts: float, *, dry_run: bool = False) -> bool:
    try:
        with os.scandir(dp) as it:
            entries = list(it)
    except OSError:
        return False
    if not entries:
        return _gc_single_prefix_dir(dp, 0.0, cutoff_ts, True, dry_run=dry_run)
    eligible = all(
        e.is_file(follow_symlinks=False) and is_wal_filename(e.name) and _is_orphan_wal_file_safe_to_gc(Path(e.path), cutoff_ts)
        for e in entries
    )
    return (True if dry_run else safe_remove_dir(dp)) if eligible else False


def _eligible_wal_bucket_path(e: os.DirEntry[str], protected: Set[str], cutoff_ts: float) -> Optional[Path]:
    low_name = e.name.lower()
    if low_name == "quarantine" or low_name in protected:
        return None
    dp = Path(e.path)
    if not e.is_dir(follow_symlinks=False) or is_reparse_entry(dp):
        return None
    if float(e.stat(follow_symlinks=False).st_mtime) > cutoff_ts:
        return None
    return dp


def _gc_stale_temp_wal_buckets(
    tmp_root: Path, cutoff_ts: float, protected: Set[str], max_items: int,
    deadline: Optional[float] = None, trunc_acc: Optional[List[int]] = None, dry_run: bool = False,
) -> List[str]:
    wal_base = tmp_root / "nk_2pc_wal"
    if not wal_base.is_dir() or is_reparse_entry(wal_base):
        return []
    removed: List[str] = []
    try:
        with os.scandir(wal_base) as it:
            for e in it:
                if _budget_exhausted(0, None, deadline):
                    _mark_trunc(trunc_acc)
                    break
                if (dp := _eligible_wal_bucket_path(e, protected, cutoff_ts)) is None:
                    continue
                if len(removed) >= max_items:
                    _mark_trunc(trunc_acc)
                    break
                if _try_gc_single_wal_bucket(dp, cutoff_ts, dry_run=dry_run):
                    removed.append(e.name)
    except OSError:
        return removed
    return removed


def _select_flat_remove_fn(dry_run: bool) -> Any:
    return (lambda _p: True) if dry_run else safe_remove_file


def _eligible_flat_file_path(
    e: os.DirEntry[str], keep_low: Tuple[str, ...], cutoff_ts: float, predicate: Any,
) -> Optional[Path]:
    ep = Path(e.path)
    if not e.is_file(follow_symlinks=False) or is_reparse_entry(ep):
        return None
    if keep_low and e.name.lower().startswith(keep_low):
        return None
    mtime = float(e.stat(follow_symlinks=False).st_mtime)
    should_rm = predicate(ep, e.name, mtime) if predicate is not None else (mtime <= cutoff_ts)
    return ep if should_rm else None


def _gc_stale_flat_files(
    target_dir: Path, cutoff_ts: float, keep_prefixes: Tuple[str, ...], max_items: int,
    deadline: Optional[float] = None, trunc_acc: Optional[List[int]] = None, predicate: Any = None,
    dry_run: bool = False, skipped_locked: Optional[List[str]] = None,
) -> List[str]:
    if not target_dir.is_dir() or is_reparse_entry(target_dir):
        return []
    removed: List[str] = []
    keep_low, rm_fn = tuple(p.lower() for p in keep_prefixes), _select_flat_remove_fn(dry_run)
    try:
        with os.scandir(target_dir) as it:
            for e in it:
                if _budget_exhausted(0, None, deadline):
                    _mark_trunc(trunc_acc)
                    break
                if (ep := _eligible_flat_file_path(e, keep_low, cutoff_ts, predicate)) is None:
                    continue
                if len(removed) >= max_items:
                    _mark_trunc(trunc_acc)
                    break
                if rm_fn(ep):
                    removed.append(e.name)
                elif skipped_locked is not None and not dry_run:
                    skipped_locked.append(e.name)
    except OSError:
        return removed
    return removed


def _should_unlink_browser_loopback(ep: Path, mtime: float, now_ts: float) -> bool:
    try:
        data = json.loads(ep.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return mtime <= (now_ts - _HOOKS_BROWSER_TTL_SEC)
    if isinstance(data, dict) and data.get("expires_at") is not None:
        try:
            exp = float(data["expires_at"])
            if math.isfinite(exp):
                return now_ts >= exp
        except (TypeError, ValueError):
            pass
    return mtime <= (now_ts - _HOOKS_BROWSER_TTL_SEC)


def _gc_hooks_dir(
    hooks_dir: Path, now_ts: float, cutoff_ts: float, max_age_hours: float,
    max_items: int, deadline: Optional[float] = None, trunc_acc: Optional[List[int]] = None,
    dry_run: bool = False,
) -> List[str]:
    long_cutoff = now_ts - max(float(max_age_hours) * 3600.0, _HOOKS_LONG_TTL_SEC)

    def _pred(ep: Path, name: str, mtime: float) -> bool:
        if name.startswith(_HOOKS_GC_KEEP_PREFIXES):
            return mtime <= long_cutoff
        if name.startswith("browser_loopback_"):
            return _should_unlink_browser_loopback(ep, mtime, now_ts)
        if name.startswith("orch_tree_"):
            return mtime <= (now_ts - _HOOKS_ORCH_TTL_SEC)
        return mtime <= cutoff_ts

    return _gc_stale_flat_files(
        hooks_dir, cutoff_ts, (), max_items, deadline=deadline, trunc_acc=trunc_acc, predicate=_pred, dry_run=dry_run,
    )


def _classify_tmp_root_dir(
    e: os.DirEntry[str],
    cutoff_ts: float,
    jrn_cands: List[Tuple[Path, str, float]],
    sb_cands: List[Tuple[Path, str, float]],
    orphan_buckets: Dict[str, List[Tuple[Path, str, float]]],
) -> None:
    if not e.name.startswith("nk_") or e.name.lower() in _ACTIVE_PROTECTED_TEMP_DIRS:
        return
    dp = Path(e.path)
    if is_reparse_entry(dp) or not e.is_dir(follow_symlinks=False):
        return
    mtime = float(e.stat(follow_symlinks=False).st_mtime)
    if e.name.startswith("nk_2pc_journal_"):
        if _is_dir_eligible_for_gc(dp, mtime, cutoff_ts, True):
            jrn_cands.append((dp, e.name, mtime))
        return
    if mtime > cutoff_ts:
        return
    if e.name.startswith("nk_sandbox_"):
        sb_cands.append((dp, e.name, mtime))
        return
    pfx = next((p for p in _SORTED_ORPHAN_PREFIXES if e.name.startswith(p)), None)
    if pfx is not None:
        orphan_buckets.setdefault(pfx, []).append((dp, e.name, mtime))


def _scan_tmp_root_once(
    tmp_root: Path, cutoff_ts: float, deadline: Optional[float], trunc_acc: Optional[List[int]] = None,
) -> Tuple[List[Tuple[Path, str, float]], List[Tuple[Path, str, float]], Dict[str, List[Tuple[Path, str, float]]]]:
    jrn_cands: List[Tuple[Path, str, float]] = []
    sb_cands: List[Tuple[Path, str, float]] = []
    orphan_buckets: Dict[str, List[Tuple[Path, str, float]]] = {}
    if not tmp_root.is_dir() or is_reparse_entry(tmp_root):
        return jrn_cands, sb_cands, orphan_buckets
    try:
        with os.scandir(tmp_root) as it:
            for e in it:
                if _budget_exhausted(0, None, deadline):
                    _mark_trunc(trunc_acc)
                    break
                _classify_tmp_root_dir(e, cutoff_ts, jrn_cands, sb_cands, orphan_buckets)
    except OSError:
        return jrn_cands, sb_cands, orphan_buckets
    return jrn_cands, sb_cands, orphan_buckets


def _collect_sub_orphan_cands(
    base_dir: Path, label: str, cutoff_ts: float, skip_names: Set[str], deadline: Optional[float], trunc_acc: Optional[List[int]] = None,
) -> List[Tuple[Path, str, float]]:
    out: List[Tuple[Path, str, float]] = []
    if not base_dir.is_dir() or is_reparse_entry(base_dir):
        return out
    try:
        with os.scandir(base_dir) as it:
            for e in it:
                if _budget_exhausted(0, None, deadline):
                    _mark_trunc(trunc_acc)
                    break
                dp = Path(e.path)
                if e.name.lower() in skip_names or is_reparse_entry(dp) or not e.is_dir(follow_symlinks=False):
                    continue
                mtime = float(e.stat(follow_symlinks=False).st_mtime)
                if mtime <= cutoff_ts:
                    out.append((dp, f"{label}/{e.name}", mtime))
    except OSError:
        pass
    return out


def _round_robin_remove_cands(
    buckets: Iterable[List[Tuple[Path, str, float]]], cutoff_ts: float, max_items: int,
    deadline: Optional[float], trunc_acc: Optional[List[int]] = None, dry_run: bool = False, skipped_locked: Optional[List[str]] = None,
) -> List[str]:
    """Rimuove in round-robin work-conserving senza starvation tra prefissi."""
    queues, removed = [list(b) for b in buckets if b], []
    while queues:
        next_queues: List[List[Tuple[Path, str, float]]] = []
        for q_idx, q in enumerate(queues):
            if _budget_exhausted(len(removed), max_items, deadline):
                _mark_trunc(trunc_acc, len(q) + sum(len(nq) for nq in next_queues) + sum(len(rq) for rq in queues[q_idx + 1 :]))
                return removed
            dp, label, mtime = q.pop(0)
            if _gc_single_prefix_dir(dp, mtime, cutoff_ts, False, dry_run=dry_run, skipped_locked=skipped_locked):
                removed.append(label)
            if q:
                next_queues.append(q)
        queues = next_queues
    return removed


def _drain_cand_list(
    cands: List[Tuple[Path, str, float]], cutoff_ts: float, max_items: int,
    deadline: Optional[float], remove_empty: bool = False, trunc_acc: Optional[List[int]] = None, dry_run: bool = False, skipped_locked: Optional[List[str]] = None,
) -> List[str]:
    removed: List[str] = []
    for idx, (dp, label, mtime) in enumerate(cands):
        if _budget_exhausted(len(removed), max_items, deadline):
            _mark_trunc(trunc_acc, len(cands) - idx)
            break
        if _gc_single_prefix_dir(dp, mtime, cutoff_ts, remove_empty, dry_run=dry_run, skipped_locked=skipped_locked):
            removed.append(label)
    return removed


def _gc_extra_orphan_temp_dirs(
    tmp_root: Path, cutoff_ts: float, protected: Set[str], max_items: int, deadline: Optional[float] = None, dry_run: bool = False,
) -> List[str]:
    _, _, orphan_buckets = _scan_tmp_root_once(tmp_root, cutoff_ts, deadline)
    rsi_c = _collect_sub_orphan_cands(tmp_root / "nk_tensor_rsi", "nk_tensor_rsi", cutoff_ts, protected, deadline)
    can_c = _collect_sub_orphan_cands(tmp_root / "nk_canary_preswap", "nk_canary_preswap", cutoff_ts, set(), deadline)
    queues = [orphan_buckets[p] for p in _SORTED_ORPHAN_PREFIXES if p in orphan_buckets] + [rsi_c, can_c]
    return _round_robin_remove_cands(queues, cutoff_ts, max_items, deadline, dry_run=dry_run)


def _gc_extended_temp_dirs(
    tmp_root: Path, active_h12: str, cutoff_ts: float, protected: Set[str], max_items: int,
    deadline: Optional[float] = None, dry_run: bool = False,
) -> Tuple[List[str], List[str], List[str], List[str]]:
    if is_reparse_entry(tmp_root) or not tmp_root.is_dir():
        return [], [], [], []
    return (
        _gc_stale_temp_wal_buckets(tmp_root, cutoff_ts, protected, max_items, deadline=deadline, dry_run=dry_run),
        _gc_hooks_dir(tmp_root / "nk_hooks", time.time(), cutoff_ts, 24.0, max_items, deadline=deadline, dry_run=dry_run),
        _gc_stale_flat_files(tmp_root / "nk_bootstrap", cutoff_ts, _build_bootstrap_keep(active_h12, protected), max_items, deadline=deadline, dry_run=dry_run),
        _gc_extra_orphan_temp_dirs(tmp_root, cutoff_ts, protected, max_items, deadline=deadline, dry_run=dry_run),
    )


def _read_periodic_stamp_data(stamp: Path) -> Optional[Dict[str, Any]]:
    if not stamp.is_file():
        return None
    try:
        raw = json.loads(stamp.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError):
        return None


def _read_periodic_stamp_elapsed(stamp: Path, interval_sec: float) -> Optional[float]:
    if not stamp.is_file():
        return None
    eff_interval, data = float(interval_sec), _read_periodic_stamp_data(stamp)
    if data:
        nxt = data.get("next_interval_sec")
        if isinstance(nxt, (int, float)) and not isinstance(nxt, bool) and math.isfinite(float(nxt)):
            eff_interval = min(eff_interval, max(0.0, float(nxt)))
    now_ts = time.time()
    try:
        mtime = float(stamp.stat().st_mtime)
    except OSError:
        return None
    ts_val = data.get("ts") if data else None
    stamp_ts = float(ts_val) if (abs(mtime - now_ts) > 3600.0 and isinstance(ts_val, (int, float)) and not isinstance(ts_val, bool) and float(ts_val) > 0.0) else mtime
    return eff_interval if (now_ts - stamp_ts) < eff_interval else None


def is_periodic_temp_gc_due(stamp_dir: Path, *, interval_sec: float = _PERIODIC_TEMP_GC_INTERVAL_SEC) -> bool:
    """True se lo stamp periodico del TEMP GC e assente o scaduto."""
    return _read_periodic_stamp_elapsed(Path(stamp_dir) / _PERIODIC_TEMP_GC_STAMP, interval_sec) is None


def _extract_nonneg_int(prev: Optional[Dict[str, Any]], key: str) -> int:
    raw = prev.get(key, 0) if prev else 0
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0


def _build_periodic_gc_stamp_payload(res: Dict[str, Any], interval_sec: float, prev_partial: int = 0) -> Dict[str, Any]:
    """Costruisce il payload JSON dello stamp adattivo post-GC con backoff esponenziale su PARTIAL_BACKLOG."""
    truncated = bool(res.get("truncated", False))
    if truncated:
        idx = min(max(0, int(prev_partial)), len(_PERIODIC_TEMP_GC_BACKOFF) - 1)
        next_int, consec_partial = min(_PERIODIC_TEMP_GC_BACKOFF[idx], float(interval_sec)), max(0, int(prev_partial)) + 1
    else:
        next_int, consec_partial = float(interval_sec), 0
    return {
        "ts": time.time(), "next_interval_sec": next_int, "status": res["status"], "truncated": truncated,
        "remaining_backlog": int(res.get("remaining_backlog", 0)), "diag_cursor": int(res.get("diag_cursor", 0)),
        "consecutive_partial": consec_partial,
    }


def maybe_run_periodic_temp_gc(
    workspace_root: Path, stamp_dir: Path, *, interval_sec: float = _PERIODIC_TEMP_GC_INTERVAL_SEC,
    max_age_hours: float = 24.0, max_items: int = 128, time_budget_sec: float = 0.40, dry_run: bool = False,
    temp_root: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Esegue la bonifica GC di %TEMP% con stamp adattivo post-GC (backoff esponenziale su PARTIAL_BACKLOG, 6h su DRAINED)."""
    stamp = Path(stamp_dir) / _PERIODIC_TEMP_GC_STAMP
    if _read_periodic_stamp_elapsed(stamp, interval_sec) is not None:
        return None
    prev_data = _read_periodic_stamp_data(stamp)
    eff_min = _ACTIVE_DIR_MIN_TTL_HOURS
    res = gc_stale_temp_artifacts(
        workspace_root, max_age_hours=max_age_hours, max_items_per_category=max_items,
        time_budget_sec=time_budget_sec, temp_root=temp_root,
        diag_cursor=_extract_nonneg_int(prev_data, "diag_cursor"), dry_run=dry_run,
        active_min_age_hours=eff_min,
    )
    if dry_run:
        return res
    payload = _build_periodic_gc_stamp_payload(res, interval_sec, _extract_nonneg_int(prev_data, "consecutive_partial"))
    write_fn = atomic_write_json if atomic_write_json is not _ORIG_ATOMIC_WRITE_JSON else getattr(_pf_mod(), "atomic_write_json", atomic_write_json)
    try:
        ok, _err = write_fn(stamp, payload, ensure_parent=True, fsync_data=False)
        return res if ok else None
    except OSError:
        return None


def _collect_protected_hashes(ws_res: Path, time_budget_sec: Optional[float] = None, *, dry_run: bool = False) -> Tuple[str, Set[str]]:
    active_h12 = repo_path_hash12(ws_res)
    protected: Set[str] = {active_h12.lower()}
    leases_fn = list_active_leases if list_active_leases is not _ORIG_LIST_ACTIVE_LEASES else getattr(_pf_mod(), "list_active_leases", list_active_leases)
    prune_dead = (not dry_run) and not (time_budget_sec is not None and float(time_budget_sec) <= 0.15)
    try:
        for lease in leases_fn(prune_dead=prune_dead):
            if isinstance(lease, dict) and lease.get("repo_root"):
                protected.add(repo_path_hash12(str(lease["repo_root"])).lower())
    except OSError:
        pass
    return active_h12, protected


def _build_bootstrap_keep(active_h12: str, protected: Set[str]) -> Tuple[str, ...]:
    items = [f"session_bootstrap_state_{active_h12}", f".bootstrap_fast_cache_{active_h12}", _PERIODIC_TEMP_GC_STAMP]
    for h12 in sorted(protected):
        items.extend((f"session_bootstrap_state_{h12}", f".bootstrap_fast_cache_{h12}"))
    return tuple(dict.fromkeys(items))


def _filter_remaining_top_queues(
    top_queues: List[List[Tuple[Path, str, float]]],
    extra_rm: Sequence[str],
    skipped_locked: Optional[Sequence[str]],
) -> List[List[Tuple[Path, str, float]]]:
    skip_set = set(extra_rm) | set(skipped_locked or ())
    return [q for q in ([item for item in pq if item[1] not in skip_set] for pq in top_queues) if q]


def _run_orphan_categories(
    tmp_root: Path, cutoff_ts: float, protected: Set[str], cap: int, total_dl: Optional[float],
    trunc_acc: List[int], dry_run: bool = False, skipped_locked: Optional[List[str]] = None,
) -> Tuple[List[str], List[str], List[str]]:
    dl_4 = _slice_cat_deadline(total_dl, 5)
    jrn_cands, sb_cands, orphan_buckets = _scan_tmp_root_once(tmp_root, cutoff_ts, dl_4, trunc_acc)
    jrn_rm = _drain_cand_list(jrn_cands, cutoff_ts, cap, dl_4, remove_empty=True, trunc_acc=trunc_acc, dry_run=dry_run, skipped_locked=skipped_locked)
    sb_rm = _drain_cand_list(sb_cands, cutoff_ts, cap, dl_4, trunc_acc=trunc_acc, dry_run=dry_run, skipped_locked=skipped_locked)
    has_sub = (tmp_root / "nk_tensor_rsi").is_dir() or (tmp_root / "nk_canary_preswap").is_dir()
    top_quota = max(1, cap // 2) if (has_sub and cap > 1) else cap
    top_queues = [orphan_buckets[p] for p in _SORTED_ORPHAN_PREFIXES if p in orphan_buckets]
    top_acc = [0, 0]
    extra_rm = _round_robin_remove_cands(top_queues, cutoff_ts, top_quota, dl_4, trunc_acc=top_acc, dry_run=dry_run, skipped_locked=skipped_locked)
    rem_top = _filter_remaining_top_queues(top_queues, extra_rm, skipped_locked)
    dl_5 = _slice_cat_deadline(total_dl, 4)
    rsi_c = _collect_sub_orphan_cands(tmp_root / "nk_tensor_rsi", "nk_tensor_rsi", cutoff_ts, protected, dl_5, trunc_acc)
    can_c = _collect_sub_orphan_cands(tmp_root / "nk_canary_preswap", "nk_canary_preswap", cutoff_ts, set(), dl_5, trunc_acc)
    sub_queues = [q for q in (rsi_c, can_c) if q] + rem_top
    extra_rm.extend(_round_robin_remove_cands(sub_queues, cutoff_ts, max(0, cap - len(extra_rm)), dl_5, trunc_acc=trunc_acc, dry_run=dry_run, skipped_locked=skipped_locked))
    if top_acc[0] and not sub_queues:
        _mark_trunc(trunc_acc, top_acc[1])
    return jrn_rm, sb_rm, extra_rm


def gc_stale_temp_artifacts(
    workspace_root: Path, *, max_age_hours: float = 24.0, diag_keep_recent: int = 40,
    max_items_per_category: int = 512, time_budget_sec: Optional[float] = None,
    temp_root: Optional[Path] = None, lanes_fn: Any = None, diag_cursor: int = 0,
    dry_run: bool = False, active_min_age_hours: Optional[float] = None,
) -> Dict[str, Any]:
    """Ripulisce artefatti temporanei stantii in TEMP e .staging/lanes/ con budget slicer work-conserving."""
    ws_res, now_ts = Path(workspace_root).resolve(), time.time()
    cutoff_ts = now_ts - max(0.0, float(max_age_hours)) * 3600.0
    eff_active_h = max(float(max_age_hours), float(active_min_age_hours)) if active_min_age_hours is not None else float(max_age_hours)
    active_cutoff_ts = now_ts - max(0.0, eff_active_h) * 3600.0
    cap, total_dl = max(1, int(max_items_per_category)), _compute_deadline(time_budget_sec)
    active_h12, protected = _collect_protected_hashes(ws_res, time_budget_sec=time_budget_sec, dry_run=dry_run)
    tf_mod = tempfile if tempfile is not _ORIG_TEMPFILE else getattr(_pf_mod(), "tempfile", tempfile)
    tmp_root = Path(temp_root) if temp_root is not None else Path(tf_mod.gettempdir())
    acc, cursor_out, skipped_locked = [0, 0], [0], []

    if is_reparse_entry(tmp_root) or not tmp_root.is_dir():
        diag_rm, hk_rm, wal_rm, jrn_rm, sb_rm, extra_rm, base_rm, boot_rm = [], [], [], [], [], [], [], []
    else:
        diag_rm = _gc_diagnostics(tmp_root, active_h12, active_cutoff_ts, diag_keep_recent, deadline=_slice_cat_deadline(total_dl, 8), max_items=cap, trunc_acc=acc, diag_cursor=diag_cursor, cursor_out=cursor_out, dry_run=dry_run)
        hk_rm = _gc_hooks_dir(tmp_root / "nk_hooks", now_ts, active_cutoff_ts, eff_active_h, cap, deadline=_slice_cat_deadline(total_dl, 7), trunc_acc=acc, dry_run=dry_run)
        wal_rm = _gc_stale_temp_wal_buckets(tmp_root, active_cutoff_ts, protected, cap, deadline=_slice_cat_deadline(total_dl, 6), trunc_acc=acc, dry_run=dry_run)
        jrn_rm, sb_rm, extra_rm = _run_orphan_categories(tmp_root, cutoff_ts, protected, cap, total_dl, acc, dry_run=dry_run, skipped_locked=skipped_locked)
        base_rm = _gc_dir_prefixes(tmp_root / "nk_nvme_base_cache", cutoff_ts, skip_names=protected, max_items=cap, deadline=_slice_cat_deadline(total_dl, 3), trunc_acc=acc, dry_run=dry_run)
        boot_rm = _gc_stale_flat_files(tmp_root / "nk_bootstrap", active_cutoff_ts, _build_bootstrap_keep(active_h12, protected), cap, deadline=_slice_cat_deadline(total_dl, 2), trunc_acc=acc, dry_run=dry_run, skipped_locked=skipped_locked)

    lanes_skipped: Optional[str] = None
    eff_lanes_fn = lanes_fn if lanes_fn is not None else (list_active_lanes if list_active_lanes is not _ORIG_LIST_ACTIVE_LANES else getattr(_pf_mod(), "list_active_lanes", list_active_lanes))
    try:
        act_lanes = {k.lower() for k in eff_lanes_fn(ws_res, redact_owner=True).keys()}
        lanes_rm = _gc_dir_prefixes(ws_res / ".staging" / "lanes", cutoff_ts, skip_names=act_lanes, remove_empty=True, max_items=cap, deadline=_slice_cat_deadline(total_dl, 1), trunc_acc=acc, recursive_mtime=True, dry_run=dry_run)
    except (OSError, RuntimeError, ValueError):
        lanes_rm, lanes_skipped = [], "registry_unavailable"

    truncated = bool(acc[0])
    backlog = max(1, acc[1]) if truncated else 0
    tot = sum(len(x) for x in (diag_rm, base_rm, jrn_rm, sb_rm, lanes_rm, wal_rm, hk_rm, boot_rm, extra_rm))
    res: Dict[str, Any] = {
        "status": "PARTIAL_BACKLOG" if truncated else "DRAINED", "truncated": truncated, "remaining_backlog": backlog,
        "diag_cursor": cursor_out[0], "dry_run": bool(dry_run), "diagnostics_removed": diag_rm,
        "base_cache_removed": base_rm, "journals_removed": jrn_rm, "sandboxes_removed": sb_rm,
        "lanes_removed": lanes_rm, "wal_buckets_removed": wal_rm, "hooks_files_removed": hk_rm,
        "bootstrap_files_removed": boot_rm, "orphan_temp_removed": extra_rm, "total_removed": tot, "skipped_locked": skipped_locked,
    }
    if lanes_skipped:
        res["lanes_gc_skipped"] = lanes_skipped
    return res
