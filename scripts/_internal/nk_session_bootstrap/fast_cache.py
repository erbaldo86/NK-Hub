#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cache Fast-Stat su memoria e disco con scrittura atomica e invalidazione granulare."""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ..nk_common import io as _nk_io
from ..nk_common.staging_manifest import is_reparse_entry
from . import compaction_and_head as _compaction
from . import constants as _consts
from . import transcript_prompt as _tp


def _finite_num(val: Any) -> Optional[float]:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    num = float(val)
    return num if math.isfinite(num) else None


def _mtime_matches(raw_val: Any, getter: Any) -> bool:
    if raw_val is None:
        return True
    num = _finite_num(raw_val)
    return num is not None and getter() == num


def atomic_write_json(target_path: Path, serialized: str) -> None:
    """Scrive un file JSON in modo atomico delegando a nk_common.io.atomic_write_text."""
    _nk_io.atomic_write_text(target_path, serialized, fsync_data=False)


def is_cache_entry_valid(
    self_obj: Any,
    data: Dict[str, Any],
    ws_key: str,
    now: Optional[float] = None,
) -> bool:
    """Verifica workspace, TTL 900s, root_mtime e staging_mtime senza mutare il record."""
    fast_ttl = float(
        _consts._get_facade_attr("FAST_CACHE_TTL_SECONDS", _consts.FAST_CACHE_TTL_SECONDS)
    )
    cached_ws = data.get("workspace_root")
    if cached_ws is not None and cached_ws != ws_key:
        return False
    now_ts = time.time() if now is None else now
    cached_time = _finite_num(data.get("timestamp_epoch")) or 0.0
    if cached_time <= 0.0 or (now_ts - cached_time) > fast_ttl:
        return False
    if not _mtime_matches(data.get("root_mtime"), self_obj._get_root_mtime):
        return False
    return _mtime_matches(data.get("staging_mtime"), self_obj._get_staging_mtime)


def _load_disk_fast_cache(
    self_obj: Any, ws_key: str, mem_key: str, now_ts: float
) -> Optional[Dict[str, Any]]:
    """Legge la cache veloce dai file disco evitando la seconda lettura se fast_cache e valido JSON."""
    for candidate in (self_obj.fast_cache_file, self_obj.state_file):
        try:
            raw = candidate.read_text(encoding="utf-8")
            data = json.loads(raw)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        try:
            is_valid = self_obj._is_cache_entry_valid(data, ws_key, now=now_ts)
        except (OSError, ValueError, TypeError, OverflowError):
            continue
        if is_valid:
            import copy

            self_obj._MEMORY_CACHE[mem_key] = copy.deepcopy(data)
            return copy.deepcopy(data)
        if candidate == self_obj.fast_cache_file:
            break
    return None


def _is_disk_cache_newer(self_obj: Any, mem_entry: Dict[str, Any]) -> bool:
    for disk_cand in (self_obj.fast_cache_file, self_obj.state_file):
        try:
            disk_mt = os.stat(disk_cand).st_mtime
            mem_ts = _finite_num(mem_entry.get("timestamp_epoch"))
            return mem_ts is None or disk_mt > mem_ts + 0.05
        except OSError:
            continue
    return False


def load_fast_cache(self_obj: Any) -> Optional[Dict[str, Any]]:
    """Carica la cache veloce isolata per conversazione da _MEMORY_CACHE o disco."""
    ws_key = str(self_obj.workspace_root)
    mem_key = getattr(self_obj, "_cache_mem_key", ws_key)
    now_ts = time.time()
    lock = _consts._get_facade_attr("_BOOTSTRAP_LOCK", _consts._BOOTSTRAP_LOCK)
    with lock:
        mem_entry = self_obj._MEMORY_CACHE.get(mem_key)
        if isinstance(mem_entry, dict):
            if not _is_disk_cache_newer(self_obj, mem_entry) and self_obj._is_cache_entry_valid(
                mem_entry, ws_key, now=now_ts
            ):
                import copy

                return copy.deepcopy(mem_entry)
        return _load_disk_fast_cache(self_obj, ws_key, mem_key, now_ts)


def _verify_tp_delta_window(
    tp: Optional[Path],
    t_stat: Optional[os.stat_result],
    cached: Dict[str, Any],
    now: float,
    tp_max_age: float,
    tail_limit: int,
) -> bool:
    """Verifica freshness e assenza di compaction/trigger/prompt nel delta del transcript."""
    if tp is None:
        return True
    if is_reparse_entry(tp):
        return False
    if t_stat is None:
        try:
            t_stat = tp.stat()
        except OSError:
            return False
    if (now - t_stat.st_mtime) > tp_max_age:
        return False
    t_size = t_stat.st_size
    prev_size = int(cached.get("last_transcript_size", 0))
    if t_size < prev_size or (t_size - prev_size) > tail_limit:
        return False
    if t_size == prev_size:
        return True
    with open(tp, "rb") as bf:
        bf.seek(prev_size)
        appended = bf.read(t_size - prev_size)
    if _compaction.has_compaction_candidate_bytes(appended):
        return False
    triggers = _consts._get_facade_attr("ONBOARDING_TRIGGERS", _consts.ONBOARDING_TRIGGERS)
    low_app = appended.lower()
    if any(trig.encode("utf-8") in low_app for trig in triggers):
        return False
    return not any(_tp.extract_user_prompt_from_line(ln) is not None for ln in appended.splitlines())


def can_fast_pass(
    self_obj: Any, cached: Optional[Dict[str, Any]] = None
) -> bool:
    """Verifica validita di TTL, root_mtime, staging_mtime, prompt esplicito e delta transcript."""
    if cached is None:
        cached = self_obj._load_fast_cache()
    if not cached:
        return False
    try:
        fast_ttl = float(
            _consts._get_facade_attr(
                "FAST_CACHE_TTL_SECONDS", _consts.FAST_CACHE_TTL_SECONDS
            )
        )
        state_ttl = float(
            _consts._get_facade_attr(
                "STATE_CACHE_TTL_SECONDS", _consts.STATE_CACHE_TTL_SECONDS
            )
        )
        tp_max_age = float(
            _consts._get_facade_attr(
                "TRANSCRIPT_MAX_AGE_SECONDS", _consts.TRANSCRIPT_MAX_AGE_SECONDS
            )
        )
        tail_limit = int(
            _consts._get_facade_attr(
                "TAIL_READ_BYTES_LIMIT", _consts.TAIL_READ_BYTES_LIMIT
            )
        )

        now = time.time()
        cached_time = _finite_num(cached.get("timestamp_epoch")) or 0.0
        if (
            cached_time <= 0.0
            or (now - cached_time) > fast_ttl
            or (now - cached_time) > state_ttl
        ):
            return False

        if cached.get("status") != "PASS":
            return False

        if cached.get("root_hygiene_violations"):
            return False

        if self_obj.explicit_prompt is not None:
            norm_explicit = (
                _tp.strip_antigravity_envelope(str(self_obj.explicit_prompt)).strip()
                or None
            )
            raw_cached_p = cached.get(
                "latest_user_prompt", cached.get("cached_latest_user_prompt")
            )
            norm_cached_p = (
                str(raw_cached_p).strip()
                if isinstance(raw_cached_p, str) and raw_cached_p.strip()
                else None
            )
            if norm_explicit != norm_cached_p:
                return False
        elif bool(cached.get("explicit_prompt_used")):
            return False

        curr_root_mtime = self_obj._get_root_mtime()
        self_obj._last_root_mtime = curr_root_mtime
        cached_root_mtime = cached.get("root_mtime")
        if cached_root_mtime is None or not _mtime_matches(
            cached_root_mtime, lambda: curr_root_mtime
        ):
            return False

        if not _mtime_matches(cached.get("staging_mtime"), self_obj._get_staging_mtime):
            return False

        cached_conv = str(cached.get("conversation_id", "")).strip()
        last_tp = str(cached.get("last_transcript_path", ""))
        same_conv = bool(self_obj.conversation_id) and (
            cached_conv == self_obj.conversation_id
        )

        if (
            not same_conv
            and self_obj.explicit_transcript_path is None
            and (self_obj.conversation_id or cached_conv)
        ):
            return False
        if self_obj.explicit_transcript_path is not None and last_tp != str(
            self_obj.explicit_transcript_path
        ):
            return False

        tp: Optional[Path] = None
        if self_obj.explicit_transcript_path is not None:
            tp = self_obj.explicit_transcript_path
        elif same_conv and last_tp:
            tp = Path(last_tp)

        return _verify_tp_delta_window(tp, None, cached, now, tp_max_age, tail_limit)
    except Exception:
        return False


def save_state(self_obj: Any, report: Dict[str, Any]) -> None:
    """Salva atomicamente una copia immutabile dello stato in memoria e in state_file."""
    try:
        import copy

        report_to_save = copy.deepcopy(report)
        report_to_save["timestamp_epoch"] = time.time()
        report_to_save["workspace_root"] = str(self_obj.workspace_root)
        report_to_save["conversation_id"] = self_obj.conversation_id
        report_to_save["active_profile"] = self_obj.model_profile
        self_obj._last_root_mtime = self_obj._get_root_mtime()
        report_to_save["root_mtime"] = self_obj._last_root_mtime
        report_to_save["staging_mtime"] = self_obj._get_staging_mtime()
        report_to_save["root_hygiene_violations"] = list(
            self_obj._last_root_violations
        )
        report_to_save["root_hygiene"] = copy.deepcopy(
            report.get("checks", {}).get("project_isolation", {})
        )
        report_to_save["cached_latest_user_prompt"] = (
            self_obj._last_detected_user_prompt
        )
        report_to_save["latest_user_prompt"] = self_obj._last_detected_user_prompt
        report_to_save["explicit_prompt_used"] = self_obj.explicit_prompt is not None

        staging_baseline = (
            self_obj.workspace_root
            / ".staging"
            / "nk_tracking"
            / "quality_baseline.json"
        )
        prod_baseline = (
            self_obj.workspace_root / "nk_tracking" / "quality_baseline.json"
        )
        for b_cand in (staging_baseline, prod_baseline):
            try:
                bst = os.stat(b_cand)
                report_to_save["baseline_stat"] = [
                    str(b_cand),
                    bst.st_mtime_ns,
                    bst.st_size,
                ]
                break
            except OSError:
                continue

        cs_info = report.get("checks", {}).get("context_sentry", {})
        if isinstance(cs_info, dict):
            t_path = str(cs_info.get("last_transcript_path", ""))
            t_mtime = float(cs_info.get("transcript_mtime", 0.0))
            t_size = int(cs_info.get("transcript_size", 0))
            t_steps = int(cs_info.get("step_count", 0))
            report_to_save["last_transcript_path"] = t_path
            report_to_save["last_transcript_mtime"] = t_mtime
            report_to_save["last_transcript_size"] = t_size
            report_to_save["last_step_count"] = t_steps
            report_to_save["transcript_mtime"] = t_mtime
            report_to_save["transcript_size"] = t_size

        serialized = json.dumps(report_to_save, indent=2)
        lock = _consts._get_facade_attr("_BOOTSTRAP_LOCK", _consts._BOOTSTRAP_LOCK)
        mem_key = getattr(self_obj, "_cache_mem_key", str(self_obj.workspace_root))
        with lock:
            self_obj._MEMORY_CACHE[mem_key] = copy.deepcopy(
                report_to_save
            )
            self_obj._atomic_write_json(self_obj.state_file, serialized)
    except Exception:
        pass
