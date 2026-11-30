# -*- coding: utf-8 -*-
"""Backscan chunk compattazione e flag resilienza coda per nk_context_sentry."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, BinaryIO, Dict, Optional, Tuple

from _internal.nk_context_sentry.thresholds_proxy import (
    CONTEXT_BACKSCAN_CHUNK_BYTES,
    CONTEXT_MAX_SCAN_BYTES,
    _contains_compaction_marker,
    has_compaction_candidate_bytes,
)


def _find_marker_in_slice(scan_slice: bytes, slice_base: int) -> Optional[int]:
    pos = len(scan_slice)
    while pos > 0:
        nl = scan_slice.rfind(b"\n", 0, pos)
        line_start = (nl + 1) if nl != -1 else 0
        raw_line = scan_slice[line_start:pos].rstrip(b"\r\n")
        if raw_line and has_compaction_candidate_bytes(raw_line):
            line_str = raw_line.decode("utf-8", errors="replace").strip()
            try:
                data = json.loads(line_str)
            except (json.JSONDecodeError, ValueError, TypeError):
                data = None
            if isinstance(data, dict) and _contains_compaction_marker(line_str, data):
                return slice_base + line_start
        pos = nl if nl != -1 else 0
    return None


def _read_backscan_chunk(
    bf: BinaryIO, start: int, end: int, carry: bytes, min_offset: int
) -> Tuple[Optional[bytes], bytes, int, Optional[int]]:
    bf.seek(start)
    buf = bf.read(end - start) + carry
    if start <= 0:
        return buf, b"", 0, None
    first_nl = buf.find(b"\n")
    if first_nl == -1:
        fb = start if start <= min_offset else None
        return None, buf, start, fb
    return buf[first_nl + 1 :], buf[: first_nl + 1], start + first_nl + 1, None


def find_last_compaction_offset_core(
    transcript_path: Path,
    *,
    chunk_bytes: int = CONTEXT_BACKSCAN_CHUNK_BYTES,
    max_scan_bytes: int = CONTEXT_MAX_SCAN_BYTES,
) -> int:
    """Esegue un backscan a chunk configurabile (<= 50 MB) per l'ultimo checkpoint."""
    try:
        with open(transcript_path, "rb") as bf:
            bf.seek(0, 2)
            file_size = bf.tell()
            if file_size <= 0:
                return 0
            min_offset = max(0, file_size - max_scan_bytes)
            end, carry, fallback_start = file_size, b"", 0
            while end > min_offset:
                start = max(min_offset, end - max(1, chunk_bytes))
                scan_slice, carry, slice_base, early_fb = _read_backscan_chunk(
                    bf, start, end, carry, min_offset
                )
                if early_fb is not None:
                    fallback_start = early_fb
                    break
                if scan_slice is None:
                    end = start
                    continue
                if (hit := _find_marker_in_slice(scan_slice, slice_base)) is not None:
                    return hit
                if start <= min_offset:
                    fallback_start = slice_base if min_offset > 0 else 0
                    break
                end = start
            return fallback_start
    except (OSError, ValueError):
        return 0


def find_last_compaction_offset_impl(transcript_path: Path) -> int:
    """Wrapper predefinito con soglie globali di thresholds_proxy."""
    return find_last_compaction_offset_core(transcript_path)


def compute_tail_resilience_flags_impl(
    transcript_path: Path,
    estimated_tokens: int,
    actual_tokens: Optional[int],
) -> Dict[str, Any]:
    """Calcola kv_cache_cold_risk e rpc_stream_burst_risk sulla coda."""
    try:
        from nk_session_bootstrap import _inspect_tail_resilience_risks
    except ImportError:
        try:
            from scripts.nk_session_bootstrap import _inspect_tail_resilience_risks
        except ImportError:
            return {
                "kv_cache_cold_risk": False,
                "rpc_stream_burst_risk": False,
                "idle_gap_seconds": 0.0,
            }
    safe_actual = (
        actual_tokens
        if isinstance(actual_tokens, int) and not isinstance(actual_tokens, bool)
        else 0
    )
    eff_est = max(0, safe_actual) if safe_actual > 0 else estimated_tokens
    return _inspect_tail_resilience_risks(transcript_path, est_tokens=eff_est)
