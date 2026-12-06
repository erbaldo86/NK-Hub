# -*- coding: utf-8 -*-
"""Guardie TV-03 (sub-agent transcript head) e TV-08 (verified compaction)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Union

SPOOF_SOURCES: FrozenSet[str] = frozenset(
    ("USER", "USER_EXPLICIT", "MODEL", "ASSISTANT", "TOOL", "GENERIC")
)
SPOOF_TYPES: FrozenSet[str] = frozenset(
    ("USER_INPUT", "PLANNER_RESPONSE", "TOOL_RESULT", "TOOL_OUTPUT", "GENERIC")
)
SPOOF_ROLES: FrozenSet[str] = frozenset(("user", "model", "assistant", "tool"))

_UNTRUSTED_COMPACTION_SOURCES: FrozenSet[str] = SPOOF_SOURCES | frozenset(
    ("USER_INPUT", "TOOL_RESULT", "TOOL_OUTPUT", "SYSTEM_SDK", "PLANNER_RESPONSE")
)
_UNTRUSTED_COMPACTION_TYPES: FrozenSet[str] = SPOOF_TYPES | frozenset(
    ("MODEL_RESPONSE", "TOOL_RESPONSE", "USER_MESSAGE")
)
_COMPACTION_TYPES: FrozenSet[str] = frozenset(
    ("CHECKPOINT", "COMPACTION", "CONTEXT_COMPACTION", "CONTEXT_SUMMARY")
)
_COMPACTION_ALLOWED_TYPES: FrozenSet[str] = frozenset(
    ("", "SYSTEM_MESSAGE", "COMPACTION", "CHECKPOINT", "CONTEXT_COMPACTION", "CONTEXT_SUMMARY")
)
_NESTED_TOKEN_KEYS = (
    "usage",
    "token_usage",
    "usageMetadata",
    "usage_metadata",
    "message",
    "metadata",
    "context_window",
)
_FALLBACK_TOKEN_KEYS = (
    "actual_context_tokens",
    "context_tokens",
    "prompt_tokens",
    "total_tokens",
)
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SENDER_TOKEN_RE = re.compile(r"(?:^|[\s\]])sender=([^\s,;\]<>\"']+)")


def valid_token_int(val: Any) -> Optional[int]:
    """Convalida un conteggio token intero >= 0 rifiutando i booleani."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if val >= 0 else None
    return None


def _first_valid_token(mapping: Dict[str, Any], keys: tuple[str, ...]) -> Optional[int]:
    """Restituisce il primo conteggio token valido tra le chiavi indicate."""
    for key in keys:
        val = valid_token_int(mapping.get(key))
        if val is not None:
            return val
    return None


def _collect_token_candidates(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Raccoglie il dizionario radice e i sotto-blocchi usage/metadata/context_window."""
    candidates: List[Dict[str, Any]] = [parsed]
    for key in _NESTED_TOKEN_KEYS:
        nested = parsed.get(key)
        if not isinstance(nested, dict):
            continue
        candidates.append(nested)
        for sub_key in ("usage", "token_usage", "usageMetadata", "usage_metadata"):
            sub_usage = nested.get(sub_key)
            if isinstance(sub_usage, dict):
                candidates.append(sub_usage)
    return candidates


def extract_actual_tokens_from_record(parsed: Dict[str, Any]) -> Optional[int]:
    """Estrae input + cache_read o chiavi di contesto fallback dai record JSONL senza bool."""
    if not isinstance(parsed, dict):
        return None
    candidates = _collect_token_candidates(parsed)
    saw_zero_pair = False
    for cand in candidates:
        in_tok = _first_valid_token(cand, ("input_tokens", "prompt_tokens", "promptTokenCount"))
        cache_tok = _first_valid_token(
            cand, ("cache_read_tokens", "cache_read_input_tokens", "cachedContentTokenCount")
        )
        if in_tok is not None or cache_tok is not None:
            pair_sum = (in_tok or 0) + (cache_tok or 0)
            if pair_sum > 0:
                return pair_sum
            saw_zero_pair = True

    for cand in candidates:
        for fb_key in _FALLBACK_TOKEN_KEYS:
            val = valid_token_int(cand.get(fb_key))
            if val is not None and val > 0:
                return val
    return 0 if saw_zero_pair else None


def estimate_tokens(text: str) -> int:
    """Stima rapida dei token lessicali per una stringa di testo."""
    if not text:
        return 0
    words = re.findall(r"\w+|[^\w\s]", text, re.UNICODE)
    return max(1, math.ceil(len(words) * 1.15))


def _content_has_subagent_marker(content: str) -> bool:
    if "<subagent_reminder>" in content or "<swarm_worker>" in content:
        return True
    if "<SYSTEM_MESSAGE>" in content and ("sender=" in content or "[Message]" in content):
        return True
    return "[Message]" in content and "sender=" in content and "<env_capsule>" in content


def _record_has_subagent_markers(data: Dict[str, Any]) -> bool:
    """Verifica i marker TV-03 reali evitando falsi positivi sulla sola riga SYSTEM iniziale."""
    src = str(data.get("source") or "").strip().upper()
    typ = str(data.get("type") or "").strip().upper()
    role = str(data.get("role") or "").strip().lower()
    if src in SPOOF_SOURCES or typ in SPOOF_TYPES or role in SPOOF_ROLES:
        return False
    raw_idx = data.get("step_index")
    step_idx = 1 if raw_idx is None else raw_idx
    if isinstance(step_idx, bool) or not isinstance(step_idx, int) or step_idx < 0:
        return False
    return _content_has_subagent_marker(str(data.get("content") or ""))


def _raw_head_has_subagent_markers(raw_text: str) -> bool:
    if '"source": "USER"' in raw_text or '"source":"USER"' in raw_text:
        return False
    return (
        ("<Agent System Instructions>" in raw_text and "<subagent_reminder>" in raw_text)
        or ("[Message]" in raw_text and "sender=" in raw_text and "<env_capsule>" in raw_text)
        or "<subagent_reminder>" in raw_text
        or "<swarm_worker>" in raw_text
    )


def is_subagent_head_bytes(head_bytes: bytes, max_non_empty: int = 40) -> bool:
    """Verifica TV-03 su byte di testa senza falsi positivi da singolo record source=SYSTEM."""
    if not head_bytes:
        return False
    limit = max(1, int(max_non_empty))
    non_empty = 0
    fallback_raw: List[str] = []
    for raw_ln in head_bytes.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        non_empty += 1
        if non_empty > limit:
            break
        txt = ln.decode("utf-8", errors="replace")
        try:
            data = json.loads(txt)
        except (ValueError, TypeError):
            fallback_raw.append(txt)
            continue
        if isinstance(data, dict) and _record_has_subagent_markers(data):
            return True
    return any(_raw_head_has_subagent_markers(item) for item in fallback_raw)


def is_subagent_transcript_head(
    tp_path: Union[str, Path], max_non_empty: int = 40
) -> bool:
    """Verifica TV-03: scansiona fino a max_non_empty righe nei primi 64 KB con step_index >= 0."""
    limit = max(1, int(max_non_empty))
    try:
        with open(tp_path, "rb") as f:
            head_chunk = f.read(65536)
        return is_subagent_head_bytes(head_chunk, max_non_empty=limit)
    except (OSError, ValueError, TypeError):
        return False


def _extract_record_content_str(data: Dict[str, Any]) -> str:
    raw = data.get("content")
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        parts = [str(p.get("text") or p.get("content") or "") for p in raw if isinstance(p, dict)]
        return "\n".join(parts)
    return str(raw or "")


def _is_trusted_system_record(data: Dict[str, Any]) -> bool:
    src = str(data.get("source") or "").strip().upper()
    typ = str(data.get("type") or "").strip().upper()
    role = str(data.get("role") or "").strip().lower()
    if src in SPOOF_SOURCES or typ in SPOOF_TYPES or role in SPOOF_ROLES:
        return False
    if src not in ("", "SYSTEM") or role not in ("", "system"):
        return False
    return typ in ("", "SYSTEM", "SYSTEM_MESSAGE")


def _extract_sender_cid_from_record(data: Dict[str, Any]) -> Optional[str]:
    if not _is_trusted_system_record(data):
        return None
    content = _extract_record_content_str(data)
    if "[Message]" not in content:
        return None
    for match in _SENDER_TOKEN_RE.finditer(content):
        cand = match.group(1)
        if _SAFE_CID_RE.fullmatch(cand) and not cand.lower().startswith("default_"):
            return cand
    return None


def extract_verified_parent_sender_cid(
    tp_path: Union[str, Path], max_non_empty: int = 40
) -> Optional[str]:
    """Estrae sender=<cid> verificato da record SYSTEM [Message] nei primi 64 KB."""
    limit = max(1, int(max_non_empty))
    try:
        with open(tp_path, "rb") as f:
            head_bytes = f.read(65536)
    except (OSError, ValueError, TypeError):
        return None
    non_empty = 0
    for raw_ln in head_bytes.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        non_empty += 1
        if non_empty > limit:
            break
        try:
            data = json.loads(ln.decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and (cid := _extract_sender_cid_from_record(data)):
            return cid
    return None


def _has_untrusted_compaction_origin(src: str, role_u: str, author_u: str, rtype: str) -> bool:
    if rtype in _UNTRUSTED_COMPACTION_TYPES:
        return True
    for val in (src, role_u, author_u):
        if val in _UNTRUSTED_COMPACTION_SOURCES or "USER" in val:
            return True
    return False


def is_verified_compaction(record: Dict[str, Any]) -> bool:
    """Verifica TV-08: accetta compattazione reale bloccando spoofing o testo prose."""
    if not isinstance(record, dict):
        return False
    src = str(record.get("source") or "").strip().upper()
    role_u = str(record.get("role") or "").strip().upper()
    author_u = str(record.get("author") or "").strip().upper()
    rtype = str(record.get("type") or "").strip().upper()
    if _has_untrusted_compaction_origin(src, role_u, author_u, rtype):
        return False
    raw_c = record.get("content") or record.get("text") or ""
    if isinstance(raw_c, str) and "[Message]" in raw_c and "sender=" in raw_c:
        return False
    if (src and src not in ("SYSTEM",)) or rtype not in _COMPACTION_ALLOWED_TYPES:
        return False
    if record.get("compacted") is True or rtype in _COMPACTION_TYPES:
        return True
    if not isinstance(raw_c, str) or not raw_c:
        return False
    return raw_c.lstrip().startswith(("<CONTEXT_SUMMARY>", "# Resuming from a compaction"))


def has_compaction_candidate_bytes(raw_bytes: bytes) -> bool:
    """Pre-filtro binario rapido per individuare possibili record di compattazione."""
    if not raw_bytes:
        return False
    low = raw_bytes.lower()
    return (
        b"checkpoint" in low
        or b"compact" in low
        or b"context_summary" in low
        or b"resuming from a compaction" in low
    )
