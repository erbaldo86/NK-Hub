# [ROLE]: Brain transcript discovery, Context Sentry cache hit & warning formatting helpers.
"""Discovery transcript in brain/, lookup cache Context Sentry e messaggi di avviso semaforici."""

from __future__ import annotations

import copy
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..nk_common.host_adapter import HOST_TRANSCRIPT_FILENAME
from ..nk_common.transcript_guards import (
    is_subagent_transcript_head as _is_tv03_subagent_transcript_head,
)
from .constants import _valid_token_int

__all__ = (
    "_build_context_warning",
    "_cached_sentry_hit",
    "_classify_transcript_candidate",
    "_collect_brain_candidates",
    "_inspect_brain_dir_entry",
    "_is_newer_dir_entry",
    "_pick_best_transcript",
    "find_recent_transcript",
    "has_newer_brain_directory",
)


def _build_context_warning(
    status: str, step_count: int, est_tokens: int, res: Dict[str, Any]
) -> Optional[str]:
    """Costruisce il messaggio di avviso semaforico o di resilienza KV-Cache e RPC."""
    if status == "YELLOW":
        return f"Context warning: session at {step_count} steps (~{est_tokens:,} tokens)."
    if status == "WARN":
        eff_tok = _valid_token_int(res.get("effective_context_tokens"))
        tok_val = eff_tok if eff_tok and eff_tok > 0 else est_tokens
        return (
            f"Context advisory (WARN): session at {step_count} steps "
            f"(~{tok_val:,} tokens). Delegate heavy tasks or prepare /compact."
        )
    if status == "RED":
        eff_tok = _valid_token_int(res.get("effective_context_tokens"))
        tok_val = eff_tok if eff_tok and eff_tok > 0 else est_tokens
        return (
            f"CRITICAL context saturation: session at {step_count} steps "
            f"(~{tok_val:,} tokens). Execute /compact or nk_session_handoff.py."
        )
    if res.get("kv_cache_cold_risk") or res.get("rpc_stream_burst_risk"):
        return (
            "Advisory: KV-Cache cold risk or RPC burst detected. Batch <= 2 write_file per "
            "step or run /compact."
        )
    return None


def _cached_sentry_hit(
    self_obj: Any,
    cached: Optional[Dict[str, Any]],
    transcript_file: Path,
    t_mtime: float,
    t_size: int,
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


def _is_newer_dir_entry(
    entry: os.DirEntry[str], conv_name: str, cand_mtime: float, now: float, win: float
) -> bool:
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
    """Verifica se in brain/ esiste una dir conversazione piu recente del transcript in cache."""
    try:
        cand_mtime = cand_tp.stat().st_mtime
        conv_dir = cand_tp.parents[2] if len(cand_tp.parents) >= 3 else cand_tp.parent
        brain_dir = conv_dir.parent
        if not brain_dir.exists():
            return False
        now = time.time()
        with os.scandir(brain_dir) as it:
            return any(
                _is_newer_dir_entry(e, conv_dir.name, cand_mtime, now, recent_window_sec)
                for e in it
            )
    except (OSError, IndexError, ValueError):
        return False


def _inspect_brain_dir_entry(
    entry: os.DirEntry[str], now: float, fallback_window: float
) -> Tuple[Optional[tuple[float, Path]], float]:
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


def _collect_brain_candidates(
    brain_dir: Path, fallback_window: float
) -> Tuple[List[tuple[float, Path]], float]:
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
    has_real_user = any(
        self_obj._extract_user_prompt_from_line(ln) is not None
        for ln in head_bytes.splitlines()[:24]
    )
    return _is_tv03_subagent_transcript_head(cand) or (
        self_obj._is_subagent_transcript_head(head_bytes) and not has_real_user
    )


def _pick_best_transcript(
    self_obj: Any, candidates: List[tuple[float, Path]], newest_dir_ts: float
) -> Optional[Path]:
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
    chosen_mtime, chosen_file = (
        (best_mtime, best_file) if best_file is not None else (fb_mtime, fb_file)
    )
    return None if (newest_dir_ts > 0.0 and newest_dir_ts > chosen_mtime) else chosen_file


def find_recent_transcript(
    self_obj: Any, brain_dir: Path, max_age_seconds: float = 120.0
) -> Optional[Path]:
    """Individua il transcript attivo usando guardia TV-03 e presenza di USER_INPUT reali."""
    if self_obj.explicit_transcript_path and self_obj.explicit_transcript_path.exists():
        return self_obj.explicit_transcript_path
    if not brain_dir.exists():
        return None
    if self_obj.conversation_id:
        conv_tp = (
            brain_dir
            / self_obj.conversation_id
            / ".system_generated"
            / "logs"
            / HOST_TRANSCRIPT_FILENAME
        )
        return conv_tp if conv_tp.exists() else None
    try:
        candidates, newest_dir_ts = _collect_brain_candidates(
            brain_dir, min(float(max_age_seconds), 120.0)
        )
        return _pick_best_transcript(self_obj, candidates, newest_dir_ts) if candidates else None
    except (OSError, ValueError, TypeError):
        return None
