# [ROLE]: Constants, budget predicates, tmp-root scanners & adaptive stamp helpers for temp_gc.
"""Costanti, predicati budget/eleggibilita, scanner candidati %TEMP% e stamp adattivi temp_gc."""

from __future__ import annotations

import fnmatch
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_session_bootstrap.temp_gc_diag import has_only_empty_or_sentinel_tree

__all__ = (
    "_ACTIVE_DIR_MIN_TTL_HOURS",
    "_ACTIVE_PROTECTED_TEMP_DIRS",
    "_GC_POLICY_PATH",
    "_HOOKS_BROWSER_TTL_SEC",
    "_HOOKS_GC_KEEP_PREFIXES",
    "_HOOKS_LONG_TTL_SEC",
    "_HOOKS_ORCH_TTL_SEC",
    "_ORPHAN_TEMP_DIR_PREFIXES",
    "_PERIODIC_TEMP_GC_BACKOFF",
    "_PERIODIC_TEMP_GC_INTERVAL_SEC",
    "_PERIODIC_TEMP_GC_STAMP",
    "_PROTECTED_TEMP_DIR_PREFIXES",
    "_SORTED_ORPHAN_PREFIXES",
    "_TEMP_PREFIX_REPORTS",
    "_UUID_TAIL_RE",
    "_budget_exhausted",
    "_build_bootstrap_keep",
    "_build_periodic_gc_stamp_payload",
    "_classify_tmp_root_dir",
    "_collect_sub_orphan_cands",
    "_compute_deadline",
    "_eligible_flat_file_path",
    "_eligible_wal_bucket_path",
    "_extract_nonneg_int",
    "_filter_remaining_top_queues",
    "_is_dir_eligible_for_gc",
    "_is_matching_flat_orphan",
    "_is_orphan_wal_file_safe_to_gc",
    "_load_temp_gc_policy",
    "_mark_trunc",
    "_read_periodic_stamp_data",
    "_read_periodic_stamp_elapsed",
    "_scan_tmp_root_once",
    "_should_skip_prefix_entry",
    "_should_unlink_browser_loopback",
    "_slice_cat_deadline",
    "_unlink_stale_diags",
    "is_periodic_temp_gc_due",
)

_UUID_TAIL_RE = re.compile(
    r"_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", flags=re.IGNORECASE
)
_TEMP_PREFIX_REPORTS = ("FORENSIC_INSPECTOR_", "PROMPT_A_", "PROMPT_B_")
_ORPHAN_TEMP_DIR_PREFIXES: Tuple[str, ...] = (
    "nk_g1_fast_vtpl_",
    "nk_g1_tc_tpl_",
    "nk_somega_ov_",
    "nk_pytest_iso_",
    "nk_cmd_iso_",
    "nk_audit_base_",
    "nk_audit_slots_",
    "nk_mut_bt_",
    "nk_mut_wbt_",
    "nk_sbfl_",
    "nk_r4a_verify_",
    "nk_r4_unified_",
    "nk_dast_stg_",
    "nk_pytest_run_",
    "nk_cprobe_",
    "nk_g1_",
    "nk_fe_shadow_",
    "nk_r5_auth_",
    "nk_2pc_journal_",
    "nk_v2_stills",
    "nk_meas_",
    "nk_post2pc_",
    "nk_pres_unpack",
    "nk_mem_cache",
    "nk_heal_snapshots",
    "nk_2pc_staging_quarantine",
)
_ACTIVE_PROTECTED_TEMP_DIRS: FrozenSet[str] = frozenset(
    {
        "nk_hooks",
        "nk_2pc_wal",
        "nk_bootstrap",
        "nk_diagnostics",
        "nk_2pc_posix_locks",
        "nk_cache",
        "nk_parallel",
        "nk_canary_preswap",
    }
)
_PROTECTED_TEMP_DIR_PREFIXES: Tuple[str, ...] = (
    "nk_cabina_backup_pre_v4_",
    "nk_cabina_pre_passo2_backup_",
)
_GC_POLICY_PATH = Path(r"C:\Antigravity\index\gc_policy.json")
_ACTIVE_DIR_MIN_TTL_HOURS: float = 24.0
_SORTED_ORPHAN_PREFIXES: Tuple[str, ...] = tuple(
    sorted((p for p in _ORPHAN_TEMP_DIR_PREFIXES if p != "nk_2pc_journal_"), key=len, reverse=True)
)
_HOOKS_GC_KEEP_PREFIXES: Tuple[str, ...] = (
    "l0_gate_",
    "intake_seal_",
    "session_start_cache_",
    "acs_thresholds_cache",
)
_HOOKS_LONG_TTL_SEC, _HOOKS_ORCH_TTL_SEC, _HOOKS_BROWSER_TTL_SEC = 72.0 * 3600.0, 1800.0, 600.0
_PERIODIC_TEMP_GC_INTERVAL_SEC = 21600.0
_PERIODIC_TEMP_GC_BACKOFF: Tuple[float, ...] = (60.0, 300.0, 900.0, 3600.0, 21600.0)
_PERIODIC_TEMP_GC_STAMP: str = ".temp_gc_last_run.json"


def _compute_deadline(time_budget_sec: Optional[float]) -> Optional[float]:
    return (
        None if time_budget_sec is None else time.perf_counter() + max(0.01, float(time_budget_sec))
    )


def _slice_cat_deadline(total_deadline: Optional[float], rem_cats: int) -> Optional[float]:
    if total_deadline is None:
        return None
    now_pc = time.perf_counter()
    return now_pc + (max(0.0, total_deadline - now_pc) / max(1, rem_cats))


def _budget_exhausted(count: int, max_items: Optional[int], deadline: Optional[float]) -> bool:
    return (max_items is not None and count >= max_items) or (
        deadline is not None and time.perf_counter() >= deadline
    )


def _should_skip_prefix_entry(e: Any, prefix: str, skip_names: Set[str]) -> bool:
    return bool((prefix and not e.name.startswith(prefix)) or e.name.lower() in skip_names)


def _mark_trunc(acc: Optional[List[int]], count: int = 1) -> None:
    if acc is not None:
        acc[0], acc[1] = 1, acc[1] + max(1, count)


def _unlink_stale_diags(
    cands: List[Tuple[float, str, Path]], cutoff_ts: float, deadline: Optional[float]
) -> List[str]:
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


def _is_dir_eligible_for_gc(dp: Path, mtime: float, cutoff_ts: float, remove_empty: bool) -> bool:
    return True if mtime <= cutoff_ts else (remove_empty and has_only_empty_or_sentinel_tree(dp))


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


def _eligible_wal_bucket_path(
    e: os.DirEntry[str], protected: Set[str], cutoff_ts: float
) -> Optional[Path]:
    low_name = e.name.lower()
    if low_name == "quarantine" or low_name in protected:
        return None
    dp = Path(e.path)
    if not e.is_dir(follow_symlinks=False) or is_reparse_entry(dp):
        return None
    if float(e.stat(follow_symlinks=False).st_mtime) > cutoff_ts:
        return None
    return dp


def _eligible_flat_file_path(
    e: os.DirEntry[str],
    keep_low: Tuple[str, ...],
    cutoff_ts: float,
    predicate: Any,
) -> Optional[Path]:
    ep = Path(e.path)
    if not e.is_file(follow_symlinks=False) or is_reparse_entry(ep):
        return None
    if keep_low and e.name.lower().startswith(keep_low):
        return None
    mtime = float(e.stat(follow_symlinks=False).st_mtime)
    should_rm = predicate(ep, e.name, mtime) if predicate is not None else (mtime <= cutoff_ts)
    return ep if should_rm else None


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


def _load_temp_gc_policy(
    policy_path: Optional[Path] = None,
) -> Tuple[Set[str], Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    """Carica dinamicamente regole extra di GC/protezione da gc_policy.json se presente."""
    cand = _GC_POLICY_PATH if policy_path is None else policy_path
    if not cand.is_file() or is_reparse_entry(cand):
        return set(), (), (), ()
    try:
        raw = json.loads(cand.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return set(), (), (), ()
    if not isinstance(raw, dict):
        return set(), (), (), ()

    def _clean_strs(key: str) -> List[str]:
        vals = raw.get(key)
        if not isinstance(vals, list):
            return []
        return [s for v in vals if isinstance(v, str) and (s := v.strip().lower())]

    return (
        set(_clean_strs("protected_dirs")),
        tuple(_clean_strs("protected_prefixes")),
        tuple(_clean_strs("extra_orphan_prefixes")),
        tuple(_clean_strs("extra_flat_file_patterns")),
    )


def _is_matching_flat_orphan(low_name: str, flat_patterns: Sequence[str]) -> bool:
    return bool(flat_patterns) and any(fnmatch.fnmatchcase(low_name, pat) for pat in flat_patterns)


def _classify_flat_orphan_entry(
    e: os.DirEntry[str],
    dp: Path,
    low_name: str,
    cutoff_ts: float,
    all_orphan_prefixes: Tuple[str, ...],
    flat_patterns: Sequence[str],
    orphan_buckets: Dict[str, List[Tuple[Path, str, float]]],
) -> None:
    if not _is_matching_flat_orphan(low_name, flat_patterns):
        return
    mtime = float(e.stat(follow_symlinks=False).st_mtime)
    if mtime <= cutoff_ts:
        flat_pfx = next(
            (p for p in all_orphan_prefixes if low_name.startswith(p)),
            low_name.split("_", 1)[0] + "_",
        )
        orphan_buckets.setdefault(flat_pfx, []).append((dp, e.name, mtime))


def _classify_tmp_dir_bucket(
    e: os.DirEntry[str],
    dp: Path,
    low_name: str,
    cutoff_ts: float,
    all_orphan_prefixes: Tuple[str, ...],
    jrn_cands: List[Tuple[Path, str, float]],
    sb_cands: List[Tuple[Path, str, float]],
    orphan_buckets: Dict[str, List[Tuple[Path, str, float]]],
) -> None:
    mtime = float(e.stat(follow_symlinks=False).st_mtime)
    if low_name.startswith("nk_2pc_journal_"):
        if _is_dir_eligible_for_gc(dp, mtime, cutoff_ts, True):
            jrn_cands.append((dp, e.name, mtime))
        return
    if mtime > cutoff_ts:
        return
    if low_name.startswith("nk_sandbox_"):
        sb_cands.append((dp, e.name, mtime))
        return
    pfx = next((p for p in all_orphan_prefixes if low_name.startswith(p)), None)
    if pfx is not None:
        orphan_buckets.setdefault(pfx, []).append((dp, e.name, mtime))


def _classify_tmp_root_dir(
    e: os.DirEntry[str],
    cutoff_ts: float,
    jrn_cands: List[Tuple[Path, str, float]],
    sb_cands: List[Tuple[Path, str, float]],
    orphan_buckets: Dict[str, List[Tuple[Path, str, float]]],
    *,
    policy: Optional[Tuple[Set[str], Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]] = None,
) -> None:
    ext_dirs, ext_prot_pfx, ext_orph_pfx, ext_flat_pats = policy or (set(), (), (), ())
    low_name = e.name.lower()
    if not low_name.startswith("nk_") or low_name in (_ACTIVE_PROTECTED_TEMP_DIRS | ext_dirs):
        return
    if any(low_name.startswith(p) for p in (_PROTECTED_TEMP_DIR_PREFIXES + ext_prot_pfx)):
        return
    dp = Path(e.path)
    if is_reparse_entry(dp):
        return
    all_orphan_prefixes = (
        tuple(sorted(set(_SORTED_ORPHAN_PREFIXES) | set(ext_orph_pfx), key=len, reverse=True))
        if ext_orph_pfx
        else _SORTED_ORPHAN_PREFIXES
    )
    if e.is_file(follow_symlinks=False):
        _classify_flat_orphan_entry(
            e, dp, low_name, cutoff_ts, all_orphan_prefixes, ext_flat_pats, orphan_buckets
        )
        return
    if e.is_dir(follow_symlinks=False):
        _classify_tmp_dir_bucket(
            e, dp, low_name, cutoff_ts, all_orphan_prefixes, jrn_cands, sb_cands, orphan_buckets
        )


def _scan_tmp_root_once(
    tmp_root: Path,
    cutoff_ts: float,
    deadline: Optional[float],
    trunc_acc: Optional[List[int]] = None,
    *,
    policy_path: Optional[Path] = None,
) -> Tuple[
    List[Tuple[Path, str, float]],
    List[Tuple[Path, str, float]],
    Dict[str, List[Tuple[Path, str, float]]],
]:
    jrn_cands: List[Tuple[Path, str, float]] = []
    sb_cands: List[Tuple[Path, str, float]] = []
    orphan_buckets: Dict[str, List[Tuple[Path, str, float]]] = {}
    if not tmp_root.is_dir() or is_reparse_entry(tmp_root):
        return jrn_cands, sb_cands, orphan_buckets
    policy = _load_temp_gc_policy(policy_path)
    try:
        with os.scandir(tmp_root) as it:
            for e in it:
                if _budget_exhausted(0, None, deadline):
                    _mark_trunc(trunc_acc)
                    break
                _classify_tmp_root_dir(
                    e, cutoff_ts, jrn_cands, sb_cands, orphan_buckets, policy=policy
                )
    except OSError:
        return jrn_cands, sb_cands, orphan_buckets
    return jrn_cands, sb_cands, orphan_buckets


def _collect_sub_orphan_cands(
    base_dir: Path,
    label: str,
    cutoff_ts: float,
    skip_names: Set[str],
    deadline: Optional[float],
    trunc_acc: Optional[List[int]] = None,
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
                if (
                    e.name.lower() in skip_names
                    or is_reparse_entry(dp)
                    or not e.is_dir(follow_symlinks=False)
                ):
                    continue
                mtime = float(e.stat(follow_symlinks=False).st_mtime)
                if mtime <= cutoff_ts:
                    out.append((dp, f"{label}/{e.name}", mtime))
    except OSError:
        pass
    return out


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
        if (
            isinstance(nxt, (int, float))
            and not isinstance(nxt, bool)
            and math.isfinite(float(nxt))
        ):
            eff_interval = min(eff_interval, max(0.0, float(nxt)))
    now_ts = time.time()
    try:
        mtime = float(stamp.stat().st_mtime)
    except OSError:
        return None
    ts_val = data.get("ts") if data else None
    stamp_ts = (
        float(ts_val)
        if (
            abs(mtime - now_ts) > 3600.0
            and isinstance(ts_val, (int, float))
            and not isinstance(ts_val, bool)
            and float(ts_val) > 0.0
        )
        else mtime
    )
    return eff_interval if (now_ts - stamp_ts) < eff_interval else None


def is_periodic_temp_gc_due(
    stamp_dir: Path, *, interval_sec: float = _PERIODIC_TEMP_GC_INTERVAL_SEC
) -> bool:
    """True se lo stamp periodico del TEMP GC e assente o scaduto."""
    return (
        _read_periodic_stamp_elapsed(Path(stamp_dir) / _PERIODIC_TEMP_GC_STAMP, interval_sec)
        is None
    )


def _extract_nonneg_int(prev: Optional[Dict[str, Any]], key: str) -> int:
    raw = prev.get(key, 0) if prev else 0
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0


def _build_periodic_gc_stamp_payload(
    res: Dict[str, Any], interval_sec: float, prev_partial: int = 0
) -> Dict[str, Any]:
    """Costruisce il payload JSON dello stamp adattivo post-GC con backoff esponenziale su
    PARTIAL_BACKLOG.
    """
    truncated = bool(res.get("truncated", False))
    if truncated:
        idx = min(max(0, int(prev_partial)), len(_PERIODIC_TEMP_GC_BACKOFF) - 1)
        next_int, consec_partial = (
            min(_PERIODIC_TEMP_GC_BACKOFF[idx], float(interval_sec)),
            max(0, int(prev_partial)) + 1,
        )
    else:
        next_int, consec_partial = float(interval_sec), 0
    return {
        "ts": time.time(),
        "next_interval_sec": next_int,
        "status": res["status"],
        "truncated": truncated,
        "remaining_backlog": int(res.get("remaining_backlog", 0)),
        "diag_cursor": int(res.get("diag_cursor", 0)),
        "consecutive_partial": consec_partial,
    }


def _build_bootstrap_keep(active_h12: str, protected: Set[str]) -> Tuple[str, ...]:
    items = [
        f"session_bootstrap_state_{active_h12}",
        f".bootstrap_fast_cache_{active_h12}",
        _PERIODIC_TEMP_GC_STAMP,
    ]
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
