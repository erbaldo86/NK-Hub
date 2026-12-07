"""Lettura incrementale O(1), backscan 64 KB e delega unificata TV-03/TV-08 (pure stdlib)."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional, Tuple

from _internal.nk_acs_fastguard.constants import (
    _CHUNK_SIZE,
    _MAX_BACKSCAN_BYTES,
    _SMALL_FILE_THRESHOLD,
)
from _internal.nk_acs_fastguard.state_rmw import (
    _default_state,
    _reset_state_on_compaction,
)
from _internal.nk_common.transcript_guards import (
    extract_actual_tokens_from_record,
    has_compaction_candidate_bytes,
    is_subagent_transcript_head,
    is_verified_compaction,
)


def _has_compaction_marker(raw: bytes) -> bool:
    """Verifica la presenza di marker di compattazione nel buffer grezzo delegando a transcript_guards."""
    return has_compaction_candidate_bytes(raw)


def _is_subagent_transcript(tp_path: str) -> bool:
    """Delega TV-03 (incluso _SPOOF_ROLES) a nk_common.transcript_guards.is_subagent_transcript_head."""
    return is_subagent_transcript_head(tp_path, max_non_empty=5)


def _is_verified_compaction(rec: Dict[str, Any]) -> bool:
    """Delega TV-08 a nk_common.transcript_guards.is_verified_compaction."""
    return is_verified_compaction(rec)


_TOK_GUARD_KEYS = ("input_tokens", "prompt_tokens", "promptTokenCount", "cache_read_tokens", "cache_read_input_tokens", "cachedContentTokenCount")
_NESTED_TOK_BLOCKS = ("usage", "token_usage", "usageMetadata", "usagemetadata", "usage_metadata", "message", "metadata", "context_window")
_TRUNCATION_PRESERVE_KEYS = (
    "l0_pending_confirm_sha",
    "last_granted_prompt_sha",
    "verified_l0_prompt_sha",
    "grant_issued_prompt_sha",
    "last_granted_brief_id",
    "enforced_prompt_sha256",
    "enforced_epoch",
    "session_start_ns",
)


def _dict_has_bool_tok(mapping: Any) -> bool:
    return isinstance(mapping, dict) and any(isinstance(mapping.get(k), bool) for k in _TOK_GUARD_KEYS)


def _prepare_token_record(rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Respinge dizionari avvelenati da bool e normalizza usagemetadata lowercase per transcript_guards."""
    if not isinstance(rec, dict) or _dict_has_bool_tok(rec):
        return None
    if any(_dict_has_bool_tok(rec.get(k)) for k in _NESTED_TOK_BLOCKS):
        return None
    if "usagemetadata" not in rec or "usageMetadata" in rec:
        return rec
    norm_rec = dict(rec)
    norm_rec["usageMetadata"] = norm_rec.pop("usagemetadata")
    return norm_rec


def _extract_tokens(rec: Dict[str, Any]) -> Optional[int]:
    """Estrae i token di contesto delegando a nk_common.transcript_guards con guardia bool/lowercase."""
    prepared = _prepare_token_record(rec)
    return None if prepared is None else extract_actual_tokens_from_record(prepared)


def _parse_json_bytes(raw_line: bytes) -> Optional[Dict[str, Any]]:
    """Decodifica una riga JSONL restituendo un dict valido oppure None."""
    s = raw_line.strip()
    if not s:
        return None
    try:
        obj = json.loads(s.decode("utf-8", errors="replace"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _apply_backscan_compaction(
    state: Dict[str, Any],
    comp_offset: int,
    committed_end: int,
    earliest_post_tokens: int,
    from_truncation: bool,
) -> None:
    """Aggiorna lo stato di compattazione al termine del backscan evitando doppio incremento epoca su troncamento."""
    prev_cp = int(state.get("checkpoint_byte_offset", 0))
    if comp_offset > prev_cp or prev_cp > committed_end:
        new_epoch = (
            max(1, int(state.get("compaction_epoch", 1)))
            if from_truncation
            else max(1, int(state.get("compaction_epoch", 0)) + 1)
        )
        _reset_state_on_compaction(state, comp_offset, new_epoch=new_epoch)
        state["epoch_baseline_tokens"] = earliest_post_tokens
    else:
        state["compaction_epoch"] = max(1, int(state.get("compaction_epoch", 0)))
        if earliest_post_tokens > 0 and int(state.get("epoch_baseline_tokens", 0)) == 0:
            state["epoch_baseline_tokens"] = earliest_post_tokens


def _inspect_backscan_line(stripped: bytes) -> Tuple[bool, Optional[int]]:
    rec: Optional[Dict[str, Any]] = None
    if _has_compaction_marker(stripped):
        rec = _parse_json_bytes(stripped)
        if rec is not None and _is_verified_compaction(rec):
            return True, None
    if rec is None:
        rec = _parse_json_bytes(stripped)
    return False, (_extract_tokens(rec) if rec is not None else None)


def _cold_backscan_64kb(
    tp_path: str, file_size: int, state: Dict[str, Any], *, from_truncation: bool = False
) -> None:
    """Backscan iterativo a blocchi da 64 KB fino a 50 MB su cold start per file grandi."""
    min_pos = max(0, file_size - _MAX_BACKSCAN_BYTES)
    pos = file_size
    carry = b""
    committed_end = 0
    found_tokens = False
    found_compaction = False
    steps_post = 0
    latest_tokens = 0
    earliest_post_tokens = 0
    comp_offset = 0

    with open(tp_path, "rb") as f:
        while pos > min_pos and not found_compaction:
            read_start = max(min_pos, pos - _CHUNK_SIZE)
            f.seek(read_start)
            chunk = f.read(pos - read_start)
            buf = chunk + carry
            buf_base = read_start

            if committed_end == 0:
                last_nl = buf.rfind(b"\n")
                if last_nl == -1:
                    carry = buf
                    pos = read_start
                    continue
                committed_end = buf_base + last_nl + 1
                work = buf[:last_nl]
                work_base = buf_base
            else:
                work = buf
                work_base = buf_base

            first_nl = work.find(b"\n")
            if first_nl == -1 and read_start > min_pos:
                carry = work
                pos = read_start
                continue

            if read_start > min_pos and first_nl != -1:
                carry = work[:first_nl]
                complete_slice = work[first_nl + 1 :]
                slice_base = work_base + first_nl + 1
            else:
                carry = b""
                complete_slice = work
                slice_base = work_base

            lines = complete_slice.split(b"\n")
            cur_end = slice_base + len(complete_slice) + 1
            for raw_line in reversed(lines):
                line_end = cur_end
                cur_end -= len(raw_line) + 1
                stripped = raw_line.strip()
                if not stripped or not stripped.startswith(b"{"):
                    continue
                is_comp, tok = _inspect_backscan_line(stripped)
                if is_comp:
                    found_compaction = True
                    comp_offset = line_end
                    break
                steps_post += 1
                if tok is not None:
                    if not found_tokens:
                        latest_tokens = tok
                        found_tokens = True
                    if tok > 0:
                        earliest_post_tokens = tok
            pos = read_start

    if found_compaction:
        _apply_backscan_compaction(state, comp_offset, committed_end, earliest_post_tokens, from_truncation)
    state["byte_offset"] = committed_end
    state["steps"] = steps_post
    state["last_actual_tokens"] = latest_tokens


def _reset_state_on_truncation(state: Dict[str, Any]) -> int:
    """Resetta lo stato su troncamento transcript preservando grant L0 e avanzando epoca."""
    prev_epoch = int(state.get("compaction_epoch", 0))
    prev_reanchor_ep = int(state.get("reanchor_emitted_epoch", prev_epoch))
    preserved = {k: state[k] for k in _TRUNCATION_PRESERVE_KEYS if k in state}
    fresh = _default_state()
    state.clear()
    state.update(fresh)
    state.update(preserved)
    _reset_state_on_compaction(state, 0, new_epoch=prev_epoch + 1)
    state["byte_offset"] = 0
    state["reanchor_emitted_offset"] = -1
    state["reanchor_emitted_epoch"] = prev_reanchor_ep
    return 0


def _process_delta_lines(
    delta: bytes,
    byte_offset: int,
    last_nl: int,
    state: Dict[str, Any],
    *,
    consume_truncation_epoch: bool = False,
) -> None:
    """Elabora le righe JSONL complete dal delta incrementale aggiornando metriche ed epoca."""
    cur_off = byte_offset
    for raw_line in delta[:last_nl].split(b"\n"):
        cur_off += len(raw_line) + 1
        rec = _parse_json_bytes(raw_line)
        if rec is None:
            continue
        if _is_verified_compaction(rec):
            if consume_truncation_epoch:
                new_epoch = max(1, int(state.get("compaction_epoch", 1)))
                consume_truncation_epoch = False
            else:
                new_epoch = int(state.get("compaction_epoch", 0)) + 1
            _reset_state_on_compaction(state, cur_off, new_epoch=new_epoch)
            continue
        state["steps"] = int(state.get("steps", 0)) + 1
        tok = _extract_tokens(rec)
        if tok is not None:
            state["last_actual_tokens"] = tok
            if int(state.get("compaction_epoch", 0)) > 0 and int(state.get("epoch_baseline_tokens", 0)) == 0 and tok > 0:
                state["epoch_baseline_tokens"] = tok
    state["byte_offset"] = byte_offset + last_nl + 1


def _advance_cursor(tp_path: str, state: Dict[str, Any]) -> None:
    """Aggiorna lo stato leggendo O(1) solo righe complete terminate da b'\\n'."""
    try:
        file_size = os.stat(tp_path).st_size
    except OSError:
        return
    byte_offset = int(state.get("byte_offset", 0))
    from_truncation = file_size < byte_offset
    if from_truncation:
        byte_offset = _reset_state_on_truncation(state)
    if file_size == 0 or file_size == byte_offset:
        return
    if byte_offset == 0 and file_size > _SMALL_FILE_THRESHOLD:
        _cold_backscan_64kb(tp_path, file_size, state, from_truncation=from_truncation)
        return
    with open(tp_path, "rb") as f:
        f.seek(byte_offset)
        delta = f.read(file_size - byte_offset)
    if (last_nl := delta.rfind(b"\n")) != -1:
        _process_delta_lines(delta, byte_offset, last_nl, state, consume_truncation_epoch=from_truncation)
