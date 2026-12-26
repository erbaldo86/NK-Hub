# [ROLE]: Pure-stdlib schema constants, validators, and state-transition helpers for night queue.
"""Pure-stdlib (-I -S) schema normalizers and outcome transitions for AutonomousQueueStateV1/V2."""

from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

_QUEUE_DOMAIN = b"nk-queue-v1:"
_KEY_MUTEX = "Local\\NK_SessionGrantHmacKey"
_WAIT_MS = 5000
_MAX_PROMO = 100
_STATUSES = frozenset(
    (
        "IDLE",
        "RUNNING",
        "PAUSED_TIER_C",
        "PAUSED_COMPACT",
        "PAUSED_LS_UNREACHABLE",
        "COMPLETED",
        "FAILED",
        "REVOKED",
        "STOPPED",
    )
)
_TERMINAL_STATUSES = frozenset(("COMPLETED", "FAILED", "REVOKED", "STOPPED"))
_PAUSED_STATUSES = frozenset(("PAUSED_TIER_C", "PAUSED_COMPACT", "PAUSED_LS_UNREACHABLE"))
_SCHEMA_VERSIONS = frozenset(("v1", "v2"))
_JOB_STATUSES = frozenset(("PENDING", "RUNNING", "COMPLETED", "FAILED", "PAUSED_TIER_C", "SKIPPED"))
_QUEUE_MODES = frozenset(("A", "B", "AUTO"))
_DEFAULT_JOB_TIMEOUT_S = 900
_MAX_BATCH_SPAWNS = 10
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NIGHT_BRANCH_RE = re.compile(r"^night/[A-Za-z0-9_-]{1,64}$")
_V2_QUEUE_KEYS: Tuple[str, ...] = (
    "jobs",
    "mode",
    "branch",
    "job_timeout_s",
    "spawn_count",
    "max_spawns_per_batch",
    "worker_cids",
    "night_mode_active",
)


def _check_int(val: Any, lo: int, hi: int, label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
        raise ValueError(f"{label} fuori range [{lo}, {hi}]: {val!r}")
    return int(val)


def _check_ts(rts: Any) -> float:
    if rts is None:
        return time.time()
    bad_num = (
        isinstance(rts, bool)
        or not isinstance(rts, (int, float))
        or not math.isfinite(float(rts))
        or float(rts) <= 0.0
    )
    if bad_num:
        raise ValueError(f"updated_at non valido: {rts!r}")
    return float(rts)


def _norm_lanes(raw: Any, label: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{label} deve essere list/tuple")
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not (clean := item.strip()):
            raise ValueError(f"Lane non valida in {label}: {item!r}")
        if clean not in out:
            out.append(clean)
    return out


def _validate_queue_promo_bounds(raw: Mapping[str, Any]) -> Tuple[int, int]:
    used_p = _check_int(raw.get("used_promotions", 0), 0, _MAX_PROMO, "used_promotions")
    max_p = _check_int(raw.get("max_promotions", _MAX_PROMO), 1, _MAX_PROMO, "max_promotions")
    if used_p > max_p:
        raise ValueError(f"used_promotions ({used_p}) > max_promotions ({max_p})")
    return used_p, max_p


def _normalize_queued_job_v2(raw_job: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw_job, Mapping):
        raise ValueError("Ogni elemento jobs V2 deve essere un mapping")
    jid = str(raw_job.get("job_id") or "").strip()
    lid = str(raw_job.get("lane_id") or jid).strip()
    if not _ID_RE.fullmatch(jid) or not _ID_RE.fullmatch(lid):
        raise ValueError(f"job_id/lane_id V2 non validi: job_id={jid!r}, lane_id={lid!r}")
    jst = str(raw_job.get("status") or "PENDING").strip().upper()
    if jst not in _JOB_STATUSES:
        raise ValueError(f"Stato job V2 non valido: {jst!r}")
    to_s = _check_int(
        raw_job.get("job_timeout_s", _DEFAULT_JOB_TIMEOUT_S), 30, 3600, "job_timeout_s"
    )
    max_r = _check_int(raw_job.get("max_retries", 2), 0, 5, "max_retries")
    return {
        "job_id": jid,
        "lane_id": lid,
        "prompt": str(raw_job.get("prompt") or ""),
        "repo_root": str(raw_job.get("repo_root") or ""),
        "target_branch": str(raw_job.get("target_branch") or ""),
        "job_timeout_s": to_s,
        "max_retries": max_r,
        "status": jst,
        "worker_cid": str(raw_job.get("worker_cid") or ""),
        "tier": str(raw_job.get("tier") or ""),
        "summary": str(raw_job.get("summary") or ""),
    }


def _normalize_jobs_list_v2(raw_jobs: Any) -> List[Dict[str, Any]]:
    if raw_jobs is None:
        return []
    if not isinstance(raw_jobs, (list, tuple)):
        raise ValueError("jobs V2 deve essere list/tuple")
    seen_ids: set[str] = set()
    out: List[Dict[str, Any]] = []
    for item in raw_jobs:
        norm_j = _normalize_queued_job_v2(item)
        if norm_j["job_id"] in seen_ids:
            raise ValueError(f"job_id V2 duplicato: {norm_j['job_id']!r}")
        seen_ids.add(norm_j["job_id"])
        out.append(norm_j)
    return out


def _normalize_worker_cids_v2(raw_wmap: Any) -> Dict[str, Any]:
    if not isinstance(raw_wmap, Mapping):
        return {}
    out: Dict[str, Any] = {}
    for wk, wv in raw_wmap.items():
        wk_s = str(wk or "").strip()
        if wk_s and _ID_RE.fullmatch(wk_s):
            out[wk_s] = dict(wv) if isinstance(wv, Mapping) else str(wv or "")
    return out


def _normalize_v2_fields(raw: Mapping[str, Any], jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
    mode = str(raw.get("mode") or "AUTO").strip().upper()
    if mode not in _QUEUE_MODES:
        raise ValueError(f"Modalita coda non valida: {mode!r}")
    branch = str(raw.get("branch") or "").strip()
    if branch and not _NIGHT_BRANCH_RE.fullmatch(branch):
        raise ValueError(f"Branch night non valido: {branch!r}")
    return {
        "mode": mode,
        "branch": branch,
        "job_timeout_s": _check_int(
            raw.get("job_timeout_s", _DEFAULT_JOB_TIMEOUT_S), 30, 3600, "job_timeout_s"
        ),
        "spawn_count": _check_int(raw.get("spawn_count", 0), 0, _MAX_BATCH_SPAWNS, "spawn_count"),
        "max_spawns_per_batch": _check_int(
            raw.get("max_spawns_per_batch", _MAX_BATCH_SPAWNS),
            1,
            _MAX_BATCH_SPAWNS,
            "max_spawns_per_batch",
        ),
        "night_mode_active": bool(raw.get("night_mode_active", False)),
        "worker_cids": _normalize_worker_cids_v2(raw.get("worker_cids")),
        "jobs": jobs,
    }


def _extract_queue_header(raw: Mapping[str, Any]) -> Tuple[str, str, str, str, str]:
    sv = str(raw.get("schema_version") or "v1").strip().lower()
    if sv not in _SCHEMA_VERSIONS:
        raise ValueError("schema_version coda deve essere 'v1' o 'v2'")
    qid = str(raw.get("queue_id") or "").strip()
    cid = str(raw.get("conv_id") or "").strip()
    wave = str(raw.get("active_wave") or "W1").strip() or "W1"
    status = str(raw.get("status") or "IDLE").strip().upper()
    invalid = (
        not (1 <= len(qid) <= 64)
        or not _ID_RE.fullmatch(cid)
        or len(wave) > 32
        or status not in _STATUSES
    )
    if invalid:
        raise ValueError(f"Metadati coda non validi: qid={qid!r}, cid={cid!r}, status={status!r}")
    return sv, qid, cid, wave, status


def _normalize_queue_state(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate and normalize an AutonomousQueueStateV1/V2 payload."""
    if not isinstance(raw, Mapping):
        raise ValueError("Payload coda deve essere un mapping")
    sv, qid, cid, wave, status = _extract_queue_header(raw)
    used_p, max_p = _validate_queue_promo_bounds(raw)
    has_v2 = sv == "v2" or any(k in raw for k in _V2_QUEUE_KEYS)
    jobs = _normalize_jobs_list_v2(raw.get("jobs")) if has_v2 else []
    pend = _norm_lanes(raw.get("pending_lanes"), "pending_lanes")
    if has_v2 and not pend and "pending_lanes" not in raw and jobs:
        pend = [
            j["lane_id"] for j in jobs if j["status"] in ("PENDING", "RUNNING", "PAUSED_TIER_C")
        ]
    out: Dict[str, Any] = {
        "schema_version": sv,
        "queue_id": qid,
        "conv_id": cid,
        "active_wave": wave,
        "status": status,
        "pending_lanes": pend,
        "completed_lanes": _norm_lanes(raw.get("completed_lanes"), "completed_lanes"),
        "failed_lanes": _norm_lanes(raw.get("failed_lanes"), "failed_lanes"),
        "used_promotions": used_p,
        "max_promotions": max_p,
        "updated_at": _check_ts(raw.get("updated_at")),
    }
    if has_v2:
        out.update(_normalize_v2_fields(raw, jobs))
    return out


def _next_queue_status(pend: List[str], fail: List[str]) -> str:
    if pend:
        return "RUNNING"
    return "FAILED" if fail else "COMPLETED"


def _sync_job_outcome(st: Dict[str, Any], lane: str, job_status: str) -> None:
    for job in st.get("jobs") or ():
        if isinstance(job, dict) and job.get("lane_id") == lane:
            job["status"] = job_status


def _apply_completed_outcome(
    st: Dict[str, Any],
    retries: Dict[str, int],
    lane: str,
    pend: List[str],
    comp: List[str],
    inc_p: bool,
) -> None:
    pend.remove(lane)
    if lane not in comp:
        comp.append(lane)
    retries.pop(lane, None)
    _sync_job_outcome(st, lane, "COMPLETED")
    if not inc_p:
        return
    if int(st["used_promotions"]) >= int(st["max_promotions"]):
        raise ValueError("Quota max_promotions esaurita")
    st["used_promotions"] = int(st["used_promotions"]) + 1


def _apply_failed_outcome(
    st: Dict[str, Any],
    retries: Dict[str, int],
    lane: str,
    pend: List[str],
    fail: List[str],
    max_ret: int,
) -> None:
    retries[lane] = retries.get(lane, 0) + 1
    if retries[lane] > max(0, int(max_ret)):
        pend.remove(lane)
        if lane not in fail:
            fail.append(lane)
        _sync_job_outcome(st, lane, "FAILED")


def _apply_outcome(
    st: Dict[str, Any],
    retries: Dict[str, int],
    lane: str,
    out_s: str,
    max_ret: int,
    inc_p: bool,
) -> None:
    """Apply a completed or failed/retry outcome to an active queue state in place."""
    pend = list(st["pending_lanes"])
    comp = list(st["completed_lanes"])
    fail = list(st["failed_lanes"])
    if lane not in pend:
        raise ValueError(f"Lane non in pending_lanes: {lane!r}")
    if out_s in ("completed", "ok", "success"):
        _apply_completed_outcome(st, retries, lane, pend, comp, inc_p)
    elif out_s in ("failed", "retry", "error"):
        _apply_failed_outcome(st, retries, lane, pend, fail, max_ret)
    else:
        raise ValueError(f"Outcome non valido: {out_s!r}")
    st["status"] = _next_queue_status(pend, fail)
    st["pending_lanes"] = pend
    st["completed_lanes"] = comp
    st["failed_lanes"] = fail
    st["updated_at"] = time.time()


def _skip_paused_lane(st: Dict[str, Any], lane_id: Optional[str]) -> Dict[str, Any]:
    pend, fail = list(st["pending_lanes"]), list(st["failed_lanes"])
    target = str(lane_id or "").strip() or (pend[0] if pend else "")
    if target and target in pend:
        pend.remove(target)
        if target not in fail:
            fail.append(target)
        _sync_job_outcome(st, target, "SKIPPED")
    next_st = _next_queue_status(pend, fail)
    return {
        **st,
        "pending_lanes": pend,
        "failed_lanes": fail,
        "status": next_st,
        "updated_at": time.time(),
    }


normalize_queue_state = _normalize_queue_state
apply_queue_outcome = _apply_outcome
skip_paused_lane = _skip_paused_lane

__all__ = [
    "apply_queue_outcome",
    "normalize_queue_state",
    "skip_paused_lane",
]
