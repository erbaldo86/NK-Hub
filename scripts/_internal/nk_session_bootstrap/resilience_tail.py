#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Analisi resilienza KV-Cache, burst RPC, Context Sentry, discovery transcript e tail unificato."""

from __future__ import annotations

import copy
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..nk_common.host_adapter import HOST_TRANSCRIPT_FILENAME, resolve_host_brain_dir
from ..nk_common.transcript_guards import (
    extract_actual_tokens_from_record as _shared_extract_actual_tokens,
    is_logical_step_record as _is_logical_step_record,
    is_subagent_transcript_head as _is_tv03_subagent_transcript_head,
)
from . import constants as _consts
from .constants import (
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
            if isinstance(sub := rec.get(sub_key), dict):
                s_in, s_cache = _extract_in_cache_pair(sub)
                if s_in is not None or s_cache is not None:
                    in_tok, cache_tok = s_in, s_cache
                    break
    shared_tot = _shared_extract_actual_tokens(rec)
    return in_tok, cache_tok, (shared_tot if (shared_tot is not None and shared_tot > 0) else 0)


def _analyze_step_record_resilience(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae timestamp, token reali, cold miss e burst di scrittura reale da un record."""
    src, rtype, role = str(rec.get("source") or "").strip().upper(), str(rec.get("type") or "").strip().upper(), str(rec.get("role") or "").strip().upper()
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
            if isinstance(tc, dict) and str(tc.get("name") or tc.get("toolName") or tc.get("tool_name") or "").strip().strip("\"'") in ("write_file", "write_to_file"):
                write_cnt += 1
    has_usage = total_ctx > 0 or (in_tok is not None and in_tok > 0) or (cache_tok is not None and cache_tok >= 0)
    return {"is_user": is_user, "is_compaction": is_compaction, "ts": ts, "total_ctx": total_ctx, "has_usage": has_usage, "cold_miss": cold_miss, "burst": write_cnt >= 3}


def _empty_tail_risks() -> Dict[str, Any]:
    return {"kv_cache_cold_risk": False, "rpc_stream_burst_risk": False, "idle_gap_seconds": 0.0, "effective_context_tokens": 0}


class _TailScanState:
    """Stato mutabile compatto per scansione unificata a ritroso in blocchi 64 KB."""

    __slots__ = ("f_size", "need_steps", "need_risks", "extract_prompt", "steps", "post_bytes", "compaction_reached", "compacted_steps", "compacted_post_bytes", "tail_recs_rev", "fallback_actual_ctx", "tail_has_ctx", "saw_compaction_in_tail", "risks_done", "latest_user_prompt", "prompt_done")

    def __init__(self, f_size: int, need_steps: bool, need_risks: bool, extract_prompt: bool) -> None:
        self.f_size, self.need_steps, self.need_risks, self.extract_prompt = f_size, need_steps, need_risks, extract_prompt
        self.steps = self.post_bytes = self.compacted_steps = self.compacted_post_bytes = self.fallback_actual_ctx = 0
        self.compaction_reached = self.tail_has_ctx = self.saw_compaction_in_tail = False
        self.tail_recs_rev: List[Dict[str, Any]] = []
        self.risks_done, self.latest_user_prompt, self.prompt_done = (not need_risks), None, (not extract_prompt)

    def all_done(self) -> bool:
        return (not self.need_steps or self.compaction_reached) and (not self.need_risks or self.risks_done) and (not self.extract_prompt or self.prompt_done)


def _record_tail_risk_info(state: _TailScanState, info: Dict[str, Any]) -> None:
    if len(state.tail_recs_rev) < 12:
        state.tail_recs_rev.append(info)
        if info.get("is_compaction"):
            state.saw_compaction_in_tail = True
        elif not state.saw_compaction_in_tail and int(info["total_ctx"]) > 0:
            state.tail_has_ctx = True
        if len(state.tail_recs_rev) >= 12 and (state.tail_has_ctx or state.saw_compaction_in_tail or state.fallback_actual_ctx > 0):
            state.risks_done = True
        return
    if state.saw_compaction_in_tail or state.tail_has_ctx or info.get("is_compaction"):
        state.risks_done = True
    elif int(info["total_ctx"]) > 0:
        state.fallback_actual_ctx = int(info["total_ctx"])
        state.risks_done = True


def _need_json_for_line(state: _TailScanState, stripped: bytes) -> bool:
    if not stripped.startswith(b"{"):
        return False
    return (
        (state.need_risks and not state.risks_done)
        or (state.extract_prompt and not state.prompt_done)
        or (state.need_steps and not state.compaction_reached and _consts.has_compaction_candidate_bytes(stripped))
    )


def _parse_tail_rec(stripped: bytes) -> Optional[Dict[str, Any]]:
    try:
        rec = json.loads(stripped.decode("utf-8", errors="replace"))
        return rec if isinstance(rec, dict) else None
    except Exception:
        return None


def _apply_tail_rec_to_state(state: _TailScanState, rec: Dict[str, Any]) -> None:
    if state.need_steps and not state.compaction_reached and _is_compaction_record_dict(rec):
        state.compaction_reached = True
        state.compacted_steps = state.steps
        state.compacted_post_bytes = min(state.f_size, max(1, state.post_bytes))
    if state.extract_prompt and not state.prompt_done:
        if (found_p := _consts.extract_user_prompt_from_rec(rec)) is not None:
            state.latest_user_prompt, state.prompt_done = found_p, True
    if state.need_risks and not state.risks_done:
        _record_tail_risk_info(state, _analyze_step_record_resilience(rec))


def _consume_unified_line(state: _TailScanState, raw_ln: bytes) -> bool:
    """Elabora una singola riga JSONL in ordine inverso aggiornando step, prompt e tail 12 record."""
    if not (stripped := raw_ln.strip()):
        return False
    if state.need_steps and not state.compaction_reached:
        state.post_bytes += len(raw_ln) + 1
    need_json = _need_json_for_line(state, stripped) or (state.need_steps and not state.compaction_reached and stripped.startswith(b"{"))
    if need_json and (rec := _parse_tail_rec(stripped)) is not None:
        if state.need_steps and not state.compaction_reached and not _is_compaction_record_dict(rec) and _is_logical_step_record(rec):
            state.steps += 1
        _apply_tail_rec_to_state(state, rec)
    elif state.need_steps and not state.compaction_reached and not stripped.startswith(b"{"):
        state.steps += 1
    return state.all_done()


def _step_risk_acc(info: Dict[str, Any], acc: Dict[str, Any]) -> None:
    if info.get("is_compaction"):
        acc["burst"] = acc["cold"] = False
        acc["gap"], acc["ctx"] = 0.0, 0
        acc["just_cmp"] = acc["cmp_final"] = True
        if info["ts"] > 0:
            acc["prev_ts"] = acc["last_ts"] = info["ts"]
        return
    if info["ts"] > 0:
        if info["is_user"] and acc["prev_ts"] > 0:
            acc["gap"] = max(acc["gap"], info["ts"] - acc["prev_ts"])
        acc["prev_ts"] = acc["last_ts"] = info["ts"]
    if int(info["total_ctx"]) > 0:
        acc["ctx"] = int(info["total_ctx"])
    if info["has_usage"]:
        acc["cold"] = False if acc["just_cmp"] else bool(info["cold_miss"])
        acc["just_cmp"] = False
    if info["burst"]:
        acc["burst"] = True


def _finalize_tail_risks(state: _TailScanState, est_tokens: int, f_mtime: float, cur_now: float) -> Dict[str, Any]:
    """Calcola kv_cache_cold_risk, rpc_stream_burst_risk, idle_gap e token effettivi."""
    acc: Dict[str, Any] = {"last_ts": 0.0, "prev_ts": 0.0, "gap": 0.0, "ctx": 0, "cold": False, "burst": False, "just_cmp": False, "cmp_final": False}
    for info in reversed(state.tail_recs_rev):
        _step_risk_acc(info, acc)
    actual_ctx = state.fallback_actual_ctx if (acc["ctx"] == 0 and not acc["cmp_final"] and state.fallback_actual_ctx > 0) else acc["ctx"]
    ref_last_ts = acc["last_ts"] if acc["last_ts"] > 0 else f_mtime
    idle_gap_s = max(0.0, cur_now - ref_last_ts, acc["gap"])
    eff_tok = actual_ctx if actual_ctx > 0 else est_tokens
    return {
        "kv_cache_cold_risk": bool(acc["cold"] or (eff_tok >= 50000 and idle_gap_s > 240.0)),
        "rpc_stream_burst_risk": bool(acc["burst"]),
        "idle_gap_seconds": round(idle_gap_s, 2),
        "effective_context_tokens": actual_ctx,
    }


def _disable_risks_if_subagent(head_bytes: bytes, state: _TailScanState) -> bool:
    if not (state.need_risks and is_subagent_transcript_head(head_bytes)):
        return False
    state.need_risks = False
    state.risks_done = True
    return not state.need_steps and not state.extract_prompt


def _scan_large_tail_chunks(bf: Any, state: _TailScanState, f_size: int, chunk_size: int, min_offset: int) -> None:
    offset, carry, done = f_size, b"", False
    while offset > min_offset and not done:
        read_len = min(chunk_size, offset - min_offset)
        offset -= read_len
        bf.seek(offset)
        parts = (bf.read(read_len) + carry).split(b"\n")
        carry, scan_lines = (parts[0], parts[1:]) if offset > min_offset else (b"", parts)
        for raw_ln in reversed(scan_lines):
            if _consume_unified_line(state, raw_ln):
                done = True
                break
    if not done and carry.strip():
        _consume_unified_line(state, carry)


def _scan_chunks_backward(bf: Any, state: _TailScanState, f_size: int, chunk_size: int, max_exact: int) -> int:
    """Esegue la scansione a ritroso in blocchi da 64 KB su file binario gia aperto."""
    min_offset = max(0, f_size - max_exact)
    if f_size <= chunk_size and min_offset == 0:
        buf = bf.read(f_size)
        if not _disable_risks_if_subagent(buf[:16384], state):
            for raw_ln in reversed(buf.split(b"\n")):
                if _consume_unified_line(state, raw_ln):
                    break
        return min_offset
    if not _disable_risks_if_subagent(bf.read(min(f_size, 16384)), state):
        _scan_large_tail_chunks(bf, state, f_size, chunk_size, min_offset)
    return min_offset


def _resolve_unified_counts(bf: Any, state: _TailScanState, f_size: int, chunk_size: int, min_offset: int) -> tuple[int, int]:
    if not state.need_steps:
        return 0, 0
    if state.compaction_reached:
        return state.compacted_steps, state.compacted_post_bytes
    if min_offset > 0:
        read_len = min(f_size, chunk_size)
        bf.seek(f_size - read_len)
        tail_lines = max(1, bf.read(read_len).count(b"\n"))
        return max(1, int(round((f_size / float(read_len)) * tail_lines))), f_size
    return max(1, state.steps), min(f_size, max(1, state.post_bytes))


def _read_stat_for_unified(transcript_file: Path, t_size: int, f_mtime: Optional[float]) -> Optional[tuple[int, float]]:
    try:
        if t_size <= 0 or f_mtime is None:
            st = transcript_file.stat()
            return (t_size if t_size > 0 else st.st_size), (st.st_mtime if f_mtime is None else f_mtime)
        return t_size, f_mtime
    except OSError:
        return None


def scan_transcript_tail_unified(
    transcript_file: Path, t_size: int = 0, est_tokens: Optional[int] = None,
    now_ts: Optional[float] = None, f_mtime: Optional[float] = None,
    *, extract_prompt: bool = False, need_steps: bool = True, need_risks: bool = True,
) -> Dict[str, Any]:
    """Singola open() e scansione a ritroso 64 KB per step/compaction, tail 12 record e prompt utente."""
    cur_now = now_ts if now_ts is not None else time.time()
    chunk_size = int(_consts._get_facade_attr("BINARY_CHUNK_SIZE", _consts.BINARY_CHUNK_SIZE))
    max_exact = int(_consts._get_facade_attr("MAX_EXACT_COUNT_BYTES", _consts.MAX_EXACT_COUNT_BYTES))
    stat_pair = _read_stat_for_unified(transcript_file, t_size, f_mtime)
    if stat_pair is None or stat_pair[0] <= 0:
        return {"step_count": 0, "post_bytes": 0, "latest_user_prompt": None, "tail_risks": _empty_tail_risks()}
    f_size, eff_mtime = stat_pair
    state = _TailScanState(f_size, need_steps, need_risks, extract_prompt)
    try:
        with open(transcript_file, "rb") as bf:
            min_offset = _scan_chunks_backward(bf, state, f_size, chunk_size, max_exact)
            final_steps, final_post = _resolve_unified_counts(bf, state, f_size, chunk_size, min_offset)
    except Exception:
        return {"step_count": 0, "post_bytes": 0, "latest_user_prompt": None, "tail_risks": {"kv_cache_cold_risk": False, "rpc_stream_burst_risk": False, "idle_gap_seconds": 0.0}}
    eff_est = est_tokens if est_tokens is not None else (max(1, final_post // 4) if final_post > 0 else 0)
    tail_risks = _finalize_tail_risks(state, eff_est, eff_mtime, cur_now) if state.need_risks else _empty_tail_risks()
    return {"step_count": final_steps, "post_bytes": final_post, "latest_user_prompt": state.latest_user_prompt, "tail_risks": tail_risks}


def _inspect_tail_resilience_risks(
    transcript_file: Path, t_size: int = 0, est_tokens: int = 0, now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Valuta kv_cache_cold_risk e rpc_stream_burst_risk con backscan 64 KB (<= 50 MB)."""
    return scan_transcript_tail_unified(
        transcript_file, t_size=t_size, est_tokens=est_tokens, now_ts=now_ts,
        extract_prompt=False, need_steps=False, need_risks=True,
    )["tail_risks"]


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


def _try_delta_steps_and_tokens(
    self_obj: Any, transcript_file: Path, t_size: int, cached: Optional[Dict[str, Any]]
) -> Optional[tuple[int, int]]:
    chunk_size = int(_consts._get_facade_attr("BINARY_CHUNK_SIZE", _consts.BINARY_CHUNK_SIZE))
    prev_size = int(cached.get("last_transcript_size", 0)) if cached else 0
    prev_steps = int(cached.get("last_step_count", 0)) if cached else 0
    prev_tokens = int((cached.get("checks", {}).get("context_sentry", {}) if cached else {}).get("estimated_tokens", 0))
    can_delta = (
        cached is not None and prev_size > 0 and prev_steps > 0
        and 0 <= (t_size - prev_size) <= chunk_size
        and cached.get("last_transcript_path") == str(transcript_file)
    )
    if not can_delta:
        return None
    delta_bytes = t_size - prev_size
    if delta_bytes <= 0:
        return prev_steps, prev_tokens
    with open(transcript_file, "rb") as bf:
        bf.seek(prev_size)
        tail_chunk = bf.read(delta_bytes)
    if not self_obj._has_compaction_candidate_bytes(tail_chunk):
        return prev_steps + tail_chunk.count(b"\n"), prev_tokens + max(1, delta_bytes // 4)
    return None


def _estimate_steps_and_tokens(
    self_obj: Any, transcript_file: Path, t_size: int, cached: Optional[Dict[str, Any]]
) -> tuple[int, int]:
    """Calcola (step_count, est_tokens) con delta incrementale quando possibile."""
    if (delta_res := _try_delta_steps_and_tokens(self_obj, transcript_file, t_size, cached)) is not None:
        return delta_res
    step_count, post_bytes = self_obj._count_post_compaction_binary(transcript_file, t_size)
    return step_count, (max(1, post_bytes // 4) if post_bytes > 0 else 0)


def _can_use_unified_tail_scan(self_obj: Any, inspect_fn: Any) -> bool:
    if inspect_fn is not _inspect_tail_resilience_risks:
        return False
    cls_fn = getattr(type(self_obj), "_count_post_compaction_binary", None)
    inst_fn = getattr(self_obj, "_count_post_compaction_binary", None)
    return (
        getattr(cls_fn, "__module__", "") == "_internal.nk_session_bootstrap.bootstrap"
        and getattr(inst_fn, "__func__", None) is getattr(cls_fn, "__func__", None)
    )


def _run_unified_tail_pass(self_obj: Any, transcript_file: Path, t_size: int) -> tuple[int, int, Dict[str, Any]]:
    extract_p = getattr(self_obj, "explicit_prompt", None) is None
    scan_meta = getattr(self_obj, "_prompt_scan_meta", None)
    f_mtime = scan_meta[1] if (isinstance(scan_meta, tuple) and len(scan_meta) >= 2 and scan_meta[0] == str(transcript_file)) else None
    unified = scan_transcript_tail_unified(
        transcript_file, t_size=t_size, est_tokens=None, f_mtime=f_mtime,
        extract_prompt=extract_p, need_steps=True, need_risks=True,
    )
    post_bytes = int(unified["post_bytes"])
    if extract_p and f_mtime is not None:
        self_obj._last_detected_user_prompt = unified["latest_user_prompt"]
        self_obj._prompt_scanned_tp = (str(transcript_file), f_mtime, t_size)
    return int(unified["step_count"]), (max(1, post_bytes // 4) if post_bytes > 0 else 0), unified["tail_risks"]


def _resolve_tail_metrics(
    self_obj: Any, transcript_file: Path, t_size: int, cached: Optional[Dict[str, Any]]
) -> tuple[int, int, Dict[str, Any]]:
    inspect_fn = _consts._get_facade_attr("_inspect_tail_resilience_risks", _inspect_tail_resilience_risks)
    if (delta_res := _try_delta_steps_and_tokens(self_obj, transcript_file, t_size, cached)) is not None:
        return delta_res[0], delta_res[1], inspect_fn(transcript_file, t_size=t_size, est_tokens=delta_res[1])
    if _can_use_unified_tail_scan(self_obj, inspect_fn):
        return _run_unified_tail_pass(self_obj, transcript_file, t_size)
    step_count, est_tokens = _estimate_steps_and_tokens(self_obj, transcript_file, t_size, cached)
    return step_count, est_tokens, inspect_fn(transcript_file, t_size=t_size, est_tokens=est_tokens)


def fast_tail_estimate(
    self_obj: Any, transcript_file: Path, t_size: int, cached: Optional[Dict[str, Any]], sentry: Any = None
) -> Dict[str, Any]:
    """Calcola step, token, rischi tail e prompt in singolo pass 64 KB o delta cache."""
    step_count, est_tokens, tail_risks = _resolve_tail_metrics(self_obj, transcript_file, t_size, cached)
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
    return resolve_host_brain_dir()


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
        self_obj._prompt_scan_meta = (str(transcript_file), t_mtime, t_size)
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
    cand = Path(entry.path) / ".system_generated" / "logs" / HOST_TRANSCRIPT_FILENAME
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
        conv_tp = brain_dir / self_obj.conversation_id / ".system_generated" / "logs" / HOST_TRANSCRIPT_FILENAME
        return conv_tp if conv_tp.exists() else None
    try:
        candidates, newest_dir_ts = _collect_brain_candidates(brain_dir, min(float(max_age_seconds), 120.0))
        return _pick_best_transcript(self_obj, candidates, newest_dir_ts) if candidates else None
    except (OSError, ValueError, TypeError):
        return None
