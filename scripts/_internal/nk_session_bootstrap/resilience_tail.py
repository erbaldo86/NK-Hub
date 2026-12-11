#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Analisi resilienza KV-Cache, burst RPC, Context Sentry e discovery transcript."""

from __future__ import annotations

import copy
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..nk_common.transcript_guards import (
    extract_actual_tokens_from_record as _shared_extract_actual_tokens,
    is_subagent_transcript_head as _is_tv03_subagent_transcript_head,
)
from . import constants as _consts
from .constants import (
    BINARY_CHUNK_SIZE,
    MAX_EXACT_COUNT_BYTES,
    _is_compaction_record_dict,
    _parse_iso_epoch,
    _valid_token_int,
    is_subagent_transcript_head,
)


def _extract_in_cache_pair(mapping: Dict[str, Any]) -> tuple[Optional[int], Optional[int]]:
    """Estrae la coppia (input_tokens, cache_read_tokens) supportando anche chiavi Gemini."""
    in_tok = _valid_token_int(mapping.get("input_tokens"))
    if in_tok is None:
        in_tok = _valid_token_int(mapping.get("promptTokenCount"))
    cache_tok = _valid_token_int(mapping.get("cache_read_tokens"))
    if cache_tok is None:
        cache_tok = _valid_token_int(mapping.get("cache_read_input_tokens"))
    if cache_tok is None:
        cache_tok = _valid_token_int(mapping.get("cachedContentTokenCount"))
    return in_tok, cache_tok


def _extract_record_context_tokens(rec: Dict[str, Any]) -> tuple[Optional[int], Optional[int], int]:
    """Estrae (input_tokens, cache_read_tokens, total_ctx) delegando il totale a nk_common."""
    in_tok, cache_tok = _extract_in_cache_pair(rec)
    if in_tok is None and cache_tok is None:
        for sub_key in ("metadata", "usage", "token_usage", "usageMetadata", "usage_metadata", "context_window"):
            sub = rec.get(sub_key)
            if isinstance(sub, dict):
                s_in, s_cache = _extract_in_cache_pair(sub)
                if s_in is not None or s_cache is not None:
                    in_tok, cache_tok = s_in, s_cache
                    break
    shared_tot = _shared_extract_actual_tokens(rec)
    total_ctx = shared_tot if (shared_tot is not None and shared_tot > 0) else 0
    return in_tok, cache_tok, total_ctx


def _analyze_step_record_resilience(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae timestamp, token reali, cold miss e burst di scrittura reale da un record."""
    src = str(rec.get("source") or "").strip().upper()
    rtype = str(rec.get("type") or "").strip().upper()
    role = str(rec.get("role") or "").strip().upper()

    is_user = (rtype == "USER_INPUT") or (rtype == "" and ("USER" in src or "USER" in role))
    is_compaction = _is_compaction_record_dict(rec)
    ts = _parse_iso_epoch(rec.get("created_at") or rec.get("timestamp"))
    in_tok, cache_tok, total_ctx = _extract_record_context_tokens(rec)
    cold_miss = cache_tok == 0 and in_tok is not None and in_tok >= 50000

    is_model = (rtype in ("PLANNER_RESPONSE", "MODEL_RESPONSE")) or (
        rtype in ("", "MODEL") and (src in ("MODEL", "ASSISTANT") or role in ("MODEL", "ASSISTANT"))
    )
    write_cnt = 0
    if is_model and isinstance(rec.get("tool_calls"), list):
        for tc in rec["tool_calls"]:
            if isinstance(tc, dict):
                t_name = str(tc.get("name") or tc.get("toolName") or tc.get("tool_name") or "").strip().strip("\"'")
                if t_name in ("write_file", "write_to_file"):
                    write_cnt += 1

    has_usage = total_ctx > 0 or (in_tok is not None and in_tok > 0) or (cache_tok is not None and cache_tok >= 0)
    return {
        "is_user": is_user, "is_compaction": is_compaction, "ts": ts, "total_ctx": total_ctx,
        "has_usage": has_usage, "cold_miss": cold_miss, "burst": write_cnt >= 3,
    }


def _inspect_tail_resilience_risks(
    transcript_file: Path,
    t_size: int = 0,
    est_tokens: int = 0,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Valuta kv_cache_cold_risk e rpc_stream_burst_risk con backscan 64 KB (<= 50 MB)."""
    cur_now = now_ts if now_ts is not None else time.time()
    tail_recs_rev: List[Dict[str, Any]] = []
    fallback_actual_ctx = 0
    tail_has_ctx = False
    saw_compaction_in_tail = False

    def _consume_rev_line(rline_bytes: bytes) -> bool:
        nonlocal fallback_actual_ctx, tail_has_ctx, saw_compaction_in_tail
        stripped = rline_bytes.strip()
        if not stripped.startswith(b"{"):
            return False
        try:
            rec = json.loads(stripped.decode("utf-8", errors="replace"))
        except Exception:
            return False
        if not isinstance(rec, dict):
            return False
        info = _analyze_step_record_resilience(rec)
        if len(tail_recs_rev) < 12:
            tail_recs_rev.append(info)
            if info.get("is_compaction"):
                saw_compaction_in_tail = True
            elif not saw_compaction_in_tail and int(info["total_ctx"]) > 0:
                tail_has_ctx = True
            return False
        if saw_compaction_in_tail or tail_has_ctx or info.get("is_compaction"):
            return True
        if int(info["total_ctx"]) > 0:
            fallback_actual_ctx = int(info["total_ctx"])
            return True
        return False

    try:
        stat_res = transcript_file.stat()
        f_size = t_size if t_size > 0 else stat_res.st_size
        f_mtime = stat_res.st_mtime
        if f_size <= 0:
            return {"kv_cache_cold_risk": False, "rpc_stream_burst_risk": False, "idle_gap_seconds": 0.0, "effective_context_tokens": 0}
        with open(transcript_file, "rb") as bf:
            head_len = min(f_size, 16384)
            head_bytes = bf.read(head_len)
            if is_subagent_transcript_head(head_bytes):
                return {"kv_cache_cold_risk": False, "rpc_stream_burst_risk": False, "idle_gap_seconds": 0.0, "effective_context_tokens": 0}
            if f_size <= BINARY_CHUNK_SIZE:
                full_bytes = head_bytes if f_size <= head_len else head_bytes + bf.read(f_size - head_len)
                for raw_ln in reversed(full_bytes.splitlines()):
                    if _consume_rev_line(raw_ln):
                        break
            else:
                min_offset = max(0, f_size - MAX_EXACT_COUNT_BYTES)
                offset, carry, done = f_size, b"", False
                while offset > min_offset and not done:
                    read_len = min(BINARY_CHUNK_SIZE, offset - min_offset)
                    offset -= read_len
                    bf.seek(offset)
                    parts = (bf.read(read_len) + carry).split(b"\n")
                    carry, scan_lines = (parts[0], parts[1:]) if offset > min_offset else (b"", parts)
                    for raw_ln in reversed(scan_lines):
                        if _consume_rev_line(raw_ln):
                            done = True
                            break
                        if len(tail_recs_rev) >= 12 and (tail_has_ctx or saw_compaction_in_tail or fallback_actual_ctx > 0):
                            done = True
                            break
                if not done and carry.strip():
                    _consume_rev_line(carry)
    except Exception:
        return {"kv_cache_cold_risk": False, "rpc_stream_burst_risk": False, "idle_gap_seconds": 0.0}

    last_ts = prev_ts = max_user_gap = 0.0
    actual_ctx = 0
    last_cold_miss = burst_risk = just_compacted = compacted_final = False

    for info in reversed(tail_recs_rev):
        if info.get("is_compaction"):
            burst_risk = last_cold_miss = False
            max_user_gap, actual_ctx = 0.0, 0
            just_compacted = compacted_final = True
            if info["ts"] > 0:
                prev_ts = last_ts = info["ts"]
            continue
        if info["ts"] > 0:
            if info["is_user"] and prev_ts > 0:
                max_user_gap = max(max_user_gap, info["ts"] - prev_ts)
            prev_ts = last_ts = info["ts"]
        if int(info["total_ctx"]) > 0:
            actual_ctx = int(info["total_ctx"])
        if info["has_usage"]:
            last_cold_miss = False if just_compacted else bool(info["cold_miss"])
            just_compacted = False
        if info["burst"]:
            burst_risk = True

    if actual_ctx == 0 and not compacted_final and fallback_actual_ctx > 0:
        actual_ctx = fallback_actual_ctx

    ref_last_ts = last_ts if last_ts > 0 else f_mtime
    idle_gap_s = max(0.0, cur_now - ref_last_ts, max_user_gap)
    effective_size_tokens = actual_ctx if actual_ctx > 0 else est_tokens
    kv_cold = bool(last_cold_miss or (effective_size_tokens >= 50000 and idle_gap_s > 240.0))
    return {
        "kv_cache_cold_risk": kv_cold, "rpc_stream_burst_risk": burst_risk,
        "idle_gap_seconds": round(idle_gap_s, 2), "effective_context_tokens": actual_ctx,
    }


def _build_context_warning(status: str, step_count: int, est_tokens: int, res: Dict[str, Any]) -> Optional[str]:
    """Costruisce il messaggio di avviso semaforico o di resilienza KV-Cache e RPC."""
    if status == "YELLOW":
        return f"Context warning: session at {step_count} steps (~{est_tokens:,} tokens)."
    if status == "WARN":
        eff_tok = _valid_token_int(res.get("effective_context_tokens"))
        tok_val = eff_tok if eff_tok and eff_tok > 0 else est_tokens
        return f"Context advisory (WARN): session at {step_count} steps (~{tok_val:,} tokens). Delegate heavy tasks or prepare /compact."
    if status == "RED":
        eff_tok = _valid_token_int(res.get("effective_context_tokens"))
        tok_val = eff_tok if eff_tok and eff_tok > 0 else est_tokens
        return f"CRITICAL context saturation: session at {step_count} steps (~{tok_val:,} tokens). Execute /compact or nk_session_handoff.py."
    if res.get("kv_cache_cold_risk") or res.get("rpc_stream_burst_risk"):
        return "Advisory: KV-Cache cold risk or RPC burst detected. Batch <= 2 write_file per step or run /compact."
    return None


def _estimate_steps_and_tokens(
    self_obj: Any, transcript_file: Path, t_size: int, cached: Optional[Dict[str, Any]]
) -> tuple[int, int]:
    """Calcola (step_count, est_tokens) con delta incrementale quando possibile."""
    chunk_size = int(_consts._get_facade_attr("BINARY_CHUNK_SIZE", _consts.BINARY_CHUNK_SIZE))
    prev_size = int(cached.get("last_transcript_size", 0)) if cached else 0
    prev_steps = int(cached.get("last_step_count", 0)) if cached else 0
    prev_tokens = int((cached.get("checks", {}).get("context_sentry", {}) if cached else {}).get("estimated_tokens", 0))
    can_delta = (
        cached is not None and prev_size > 0 and prev_steps > 0
        and 0 <= (t_size - prev_size) <= chunk_size
        and cached.get("last_transcript_path") == str(transcript_file)
    )
    if can_delta:
        delta_bytes = t_size - prev_size
        if delta_bytes <= 0:
            return prev_steps, prev_tokens
        with open(transcript_file, "rb") as bf:
            bf.seek(prev_size)
            tail_chunk = bf.read(delta_bytes)
        if not self_obj._has_compaction_candidate_bytes(tail_chunk):
            return prev_steps + tail_chunk.count(b"\n"), prev_tokens + max(1, delta_bytes // 4)
    step_count, post_bytes = self_obj._count_post_compaction_binary(transcript_file, t_size)
    return step_count, (max(1, post_bytes // 4) if post_bytes > 0 else 0)


def fast_tail_estimate(
    self_obj: Any, transcript_file: Path, t_size: int, cached: Optional[Dict[str, Any]], sentry: Any = None
) -> Dict[str, Any]:
    """Calcola step e token post-compattazione sul transcript attivo con stima delta o a ritroso."""
    step_count, est_tokens = _estimate_steps_and_tokens(self_obj, transcript_file, t_size, cached)
    inspect_fn = _consts._get_facade_attr("_inspect_tail_resilience_risks", _inspect_tail_resilience_risks)
    tail_risks = inspect_fn(transcript_file, t_size=t_size, est_tokens=est_tokens)
    eff_ctx = int(tail_risks.get("effective_context_tokens", 0))
    actual_arg = eff_ctx if eff_ctx > 0 else None
    if sentry is not None:
        traffic = sentry.get_traffic_light_status(
            step_count, est_tokens, profile=self_obj.model_profile, actual_context_tokens=actual_arg
        )
        traffic["profile"] = self_obj.model_profile
    else:
        light_fn = _consts._get_facade_attr("_compute_fast_traffic_light", _consts._compute_fast_traffic_light)
        traffic = light_fn(step_count, est_tokens, profile=self_obj.model_profile, actual_context_tokens=actual_arg)
    traffic.update(tail_risks)
    return traffic


def _cached_sentry_hit(
    self_obj: Any, cached: Optional[Dict[str, Any]], transcript_file: Path, t_mtime: float, t_size: int
) -> Optional[Dict[str, Any]]:
    """Restituisce una copia profonda dello stato Context Sentry in cache se invariato."""
    if cached is None or str(cached.get("conversation_id", "")).strip() != self_obj.conversation_id:
        return None
    if (
        cached.get("last_transcript_path") != str(transcript_file)
        or cached.get("active_profile") != self_obj.model_profile
        or cached.get("transcript_mtime") != t_mtime
        or int(cached.get("transcript_size", 0) or 0) != t_size
    ):
        return None
    cached_cs = cached.get("checks", {}).get("context_sentry")
    if not isinstance(cached_cs, dict) or not cached_cs.get("passed"):
        return None
    cached_out = copy.deepcopy(cached_cs)
    cached_out.setdefault("actual_context_tokens", None)
    return cached_out


def _resolve_brain_dir() -> Path:
    raw_home = os.environ.get("USERPROFILE", "").strip()
    return (Path(raw_home) if raw_home else Path.home()) / ".gemini" / "antigravity" / "brain"


def _resolve_active_transcript_file(
    self_obj: Any, use_fast_cache: bool, cached: Optional[Dict[str, Any]]
) -> Optional[Path]:
    """Risolve il transcript attivo da path esplicito, cache recente o brain/."""
    if self_obj.explicit_transcript_path and self_obj.explicit_transcript_path.exists():
        return self_obj.explicit_transcript_path
    tp_max_age = float(_consts._get_facade_attr("TRANSCRIPT_MAX_AGE_SECONDS", _consts.TRANSCRIPT_MAX_AGE_SECONDS))
    if use_fast_cache and cached and str(cached.get("conversation_id", "")).strip() == self_obj.conversation_id:
        if cached_tp := cached.get("last_transcript_path", ""):
            cand_tp = Path(cached_tp)
            try:
                if cand_tp.exists() and (time.time() - cand_tp.stat().st_mtime) <= tp_max_age:
                    return cand_tp
            except OSError:
                pass
    return self_obj._find_recent_transcript(_resolve_brain_dir())


def verify_context_sentry(
    self_obj: Any, use_fast_cache: bool = False, cached: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Controlla il transcript vincolato o imposta CLI_STANDALONE / GREEN senza falsi positivi (BOOT-01)."""
    if self_obj.explicit_transcript_path is None and not self_obj.conversation_id:
        return {
            "passed": True, "status": "GREEN", "mode": "CLI_STANDALONE", "context_mode": "CLI_STANDALONE",
            "health_status": "PASS", "step_count": 0, "estimated_tokens": 0, "actual_context_tokens": None,
            "last_transcript_path": "", "transcript_mtime": 0.0, "transcript_size": 0,
            "active_profile": self_obj.model_profile, "kv_cache_cold_risk": False,
            "rpc_stream_burst_risk": False, "idle_gap_seconds": 0.0, "warning": None,
            "details": "CLI_STANDALONE: no active transcript bound; context status GREEN.",
        }
    if cached is None and use_fast_cache:
        cached = self_obj._load_fast_cache()
    transcript_file = _resolve_active_transcript_file(self_obj, use_fast_cache, cached)
    if not transcript_file or not transcript_file.exists():
        return {
            "passed": True, "status": "GREEN", "mode": "ACTIVE_SESSION", "step_count": 0,
            "estimated_tokens": 0, "actual_context_tokens": None, "last_transcript_path": "",
            "transcript_mtime": 0.0, "transcript_size": 0, "active_profile": self_obj.model_profile,
            "details": "No active transcript found. Fresh session assumed.",
        }
    try:
        t_stat = transcript_file.stat()
        t_mtime, t_size = t_stat.st_mtime, t_stat.st_size
        if (hit := _cached_sentry_hit(self_obj, cached, transcript_file, t_mtime, t_size)) is not None:
            return hit
        sentry_cls = _consts._get_facade_attr("NKContextSentry", _consts.NKContextSentry)
        injected_sentry = sentry_cls(workspace_root=self_obj.workspace_root, profile=self_obj.model_profile) if sentry_cls is not None else None
        res = self_obj._fast_tail_estimate(transcript_file, t_size, cached, sentry=injected_sentry)
        status = res.get("status", "GREEN")
        step_count, est_tokens = int(res.get("step_count", 0)), int(res.get("estimated_tokens", 0))
        eff_ctx = int(res.get("effective_context_tokens") or res.get("actual_context_tokens") or 0)
        warn_fn = _consts._get_facade_attr("_build_context_warning", _build_context_warning)
        return {
            "passed": True, "status": status, "mode": "ACTIVE_SESSION",
            "health_status": "WARN" if status in ("RED", "WARN") else "PASS",
            "step_count": step_count, "estimated_tokens": est_tokens,
            "actual_context_tokens": eff_ctx if eff_ctx > 0 else None,
            "last_transcript_path": str(transcript_file), "transcript_mtime": t_mtime,
            "transcript_size": t_size, "active_profile": self_obj.model_profile,
            "kv_cache_cold_risk": bool(res.get("kv_cache_cold_risk", False)),
            "rpc_stream_burst_risk": bool(res.get("rpc_stream_burst_risk", False)),
            "idle_gap_seconds": float(res.get("idle_gap_seconds", 0.0)),
            "warning": warn_fn(status, step_count, est_tokens, res),
            "details": f"Context status {status} ({step_count} steps).",
        }
    except Exception as exc:
        return {"passed": True, "status": "GREEN", "actual_context_tokens": None, "details": f"Context Sentry check error: {exc}"}


def _is_newer_dir_entry(entry: os.DirEntry[str], conv_name: str, cand_mtime: float, now: float, win: float) -> bool:
    """Verifica se entry corrisponde a una directory conversazione piu recente."""
    if not entry.is_dir(follow_symlinks=False) or entry.name == conv_name:
        return False
    try:
        st = entry.stat()
        dir_ts = max(getattr(st, "st_ctime", 0.0), st.st_mtime)
        return (now - dir_ts) <= win and dir_ts > cand_mtime
    except OSError:
        return False


def has_newer_brain_directory(cand_tp: Path, recent_window_sec: float = 60.0) -> bool:
    """Verifica se in brain/ esiste una directory conversazione piu recente del transcript in cache."""
    try:
        cand_mtime = cand_tp.stat().st_mtime
        conv_dir = cand_tp.parents[2] if len(cand_tp.parents) >= 3 else cand_tp.parent
        brain_dir = conv_dir.parent
        if not brain_dir.exists():
            return False
        now = time.time()
        with os.scandir(brain_dir) as it:
            return any(_is_newer_dir_entry(e, conv_dir.name, cand_mtime, now, recent_window_sec) for e in it)
    except (OSError, IndexError, ValueError):
        return False


def _inspect_brain_dir_entry(entry: os.DirEntry[str], now: float, fallback_window: float) -> Tuple[Optional[tuple[float, Path]], float]:
    """Valuta una singola sottocartella di brain_dir per transcript o dir unflushed."""
    cand = Path(entry.path) / ".system_generated" / "logs" / "transcript.jsonl"
    try:
        if not cand.exists():
            dst = entry.stat()
            dir_ts = max(getattr(dst, "st_ctime", 0.0), dst.st_mtime)
            return None, (dir_ts if (now - dir_ts) <= fallback_window else -1.0)
        cmtime = cand.stat().st_mtime
        return ((cmtime, cand) if (now - cmtime) <= fallback_window else None), -1.0
    except OSError:
        return None, -1.0


def _collect_brain_candidates(brain_dir: Path, fallback_window: float) -> Tuple[List[tuple[float, Path]], float]:
    """Raccoglie i transcript recenti in brain_dir e il timestamp dir non ancora flushata."""
    now, candidates, newest_dir_ts = time.time(), [], -1.0
    with os.scandir(brain_dir) as it:
        dirs = [e for e in it if e.is_dir(follow_symlinks=False)]
    for entry in dirs:
        cand_item, dir_ts = _inspect_brain_dir_entry(entry, now, fallback_window)
        if cand_item is not None:
            candidates.append(cand_item)
        if dir_ts > newest_dir_ts:
            newest_dir_ts = dir_ts
    return candidates, newest_dir_ts


def _classify_transcript_candidate(self_obj: Any, cand: Path) -> Optional[bool]:
    """Restituisce True se subagent, False se sessione principale, None su errore lettura."""
    try:
        with open(cand, "rb") as f:
            head_bytes = f.read(16384)
    except OSError:
        return None
    has_real_user = any(self_obj._extract_user_prompt_from_line(ln) is not None for ln in head_bytes.splitlines()[:24])
    return _is_tv03_subagent_transcript_head(cand) or (self_obj._is_subagent_transcript_head(head_bytes) and not has_real_user)


def _pick_best_transcript(self_obj: Any, candidates: List[tuple[float, Path]], newest_dir_ts: float) -> Optional[Path]:
    """Seleziona il transcript piu recente dando priorita alle sessioni non subagent."""
    candidates.sort(key=lambda item: item[0], reverse=True)
    best_file, best_mtime = None, -1.0
    fb_file, fb_mtime = None, -1.0
    for cmtime, cand in candidates[:8]:
        if (is_sub := _classify_transcript_candidate(self_obj, cand)) is None:
            continue
        if not is_sub and cmtime > best_mtime:
            best_mtime, best_file = cmtime, cand
        elif is_sub and cmtime > fb_mtime:
            fb_mtime, fb_file = cmtime, cand
    chosen_mtime, chosen_file = (best_mtime, best_file) if best_file is not None else (fb_mtime, fb_file)
    return None if (newest_dir_ts > 0.0 and newest_dir_ts > chosen_mtime) else chosen_file


def find_recent_transcript(self_obj: Any, brain_dir: Path, max_age_seconds: float = 120.0) -> Optional[Path]:
    """Individua il transcript attivo usando guardia TV-03 e presenza di USER_INPUT reali."""
    if self_obj.explicit_transcript_path and self_obj.explicit_transcript_path.exists():
        return self_obj.explicit_transcript_path
    if not brain_dir.exists():
        return None
    if self_obj.conversation_id:
        conv_tp = brain_dir / self_obj.conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
        return conv_tp if conv_tp.exists() else None
    try:
        candidates, newest_dir_ts = _collect_brain_candidates(brain_dir, min(float(max_age_seconds), 120.0))
        return _pick_best_transcript(self_obj, candidates, newest_dir_ts) if candidates else None
    except (OSError, ValueError, TypeError):
        return None
