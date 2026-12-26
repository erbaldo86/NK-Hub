# -*- coding: utf-8 -*-
"""Pacchetto interno per capsula di handoff, cursore transcript v2 e archivio anchor."""

from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import os
import pkgutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.transcript_guards import (
    extract_actual_tokens_from_record,
    is_logical_step_record,
    is_verified_compaction,
    valid_token_int,
)

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
ANCHOR_MAX_LINES: int = 200
ANCHOR_MAX_BYTES: int = 131072
_PROMO_DELEGATES = frozenset((
    "_extract_2pc_promo_candidate", "_is_consecutive_idle_duplicate",
    "_read_latest_2pc_promotion_milestone", "_resolve_own_anchor_milestone",
    "_resolve_own_anchor_milestone_with_ts",
))


def __getattr__(name: str) -> Any:
    """Delega i helper di promo/milestone spostati in handoff_engine per snellire __init__."""
    if name in _PROMO_DELEGATES:
        return getattr(_he(), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _c() -> Any:
    from _internal.nk_session_handoff import constants as mod

    return mod


def _ss() -> Any:
    from _internal.nk_session_handoff import session_state as mod

    return mod


def _he() -> Any:
    from _internal.nk_session_handoff import handoff_engine as mod

    return mod


def _format_safe_capsule_lines(raw_lines: List[str], max_chars: int = 2400) -> str:
    """Formatta le ultime righe del trascritto senza troncare JSON a meta."""
    safe_rows: List[str] = []
    used_chars = 0
    for raw_ln in reversed(raw_lines):
        if not (stripped := raw_ln.strip()):
            continue
        compact_ln = stripped
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                summary_obj = {k: obj[k] for k in ("step_index", "step", "source", "type", "status", "created_at") if k in obj}
                if "content" in obj and isinstance(obj["content"], str):
                    clean_c = obj["content"].replace("\r", " ").replace("\n", " ").strip()
                    summary_obj["content"] = clean_c[:160] + "..." if len(clean_c) > 160 else clean_c
                compact_ln = json.dumps(summary_obj or obj, ensure_ascii=False)
        except (ValueError, TypeError):
            if len(compact_ln) > 200:
                compact_ln = json.dumps({"raw_excerpt": compact_ln[:160] + "..."}, ensure_ascii=False)
        if used_chars + len(compact_ln) + 1 > max_chars:
            break
        safe_rows.append(compact_ln)
        used_chars += len(compact_ln) + 1
    safe_rows.reverse()
    return "\n".join(safe_rows) if safe_rows else "{}"


def _coerce_non_bool_int(value: Any) -> Optional[int]:
    """Delega la validazione intera non negativa a nk_common.transcript_guards."""
    return valid_token_int(value)


def _extract_actual_tokens_from_record(parsed: Dict[str, Any]) -> Optional[int]:
    """Delega l'estrazione token transcript a nk_common.transcript_guards."""
    return extract_actual_tokens_from_record(parsed)


def _is_compaction_checkpoint_record(stripped: str, parsed: Dict[str, Any]) -> bool:
    """Rileva checkpoint genuini bloccando spoofing source/role."""
    _ = stripped
    return is_verified_compaction(parsed)


def _format_scalar_ts(raw_ts: Any) -> str:
    """Converte un timestamp numerico o stringa in ISO-8601 compatto."""
    if raw_ts is None or isinstance(raw_ts, bool):
        return ""
    if isinstance(raw_ts, (int, float)):
        sec = float(raw_ts) / (1e9 if raw_ts >= 1e15 else (1e3 if raw_ts >= 1e12 else 1.0))
        try:
            return datetime.fromtimestamp(sec, tz=timezone.utc).isoformat() if sec > 0 else ""
        except (OSError, OverflowError, ValueError):
            return ""
    return str(raw_ts).strip()[:64] if isinstance(raw_ts, str) else ""


def _eval_transcript_line_full(raw_bytes: bytes) -> Tuple[str, bool, Optional[int], str, bool]:
    """Decodifica una riga JSONL verificando checkpoint, tokens, timestamp utente e passo logico 1x."""
    stripped = raw_bytes.decode("utf-8", errors="replace").strip()
    if not stripped:
        return "", False, None, "", False
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                is_cp = _is_compaction_checkpoint_record(stripped, parsed)
                is_step = False if is_cp else is_logical_step_record(parsed)
                tok = _extract_actual_tokens_from_record(parsed)
                src, typ, role = str(parsed.get("source") or "").strip().upper(), str(parsed.get("type") or "").strip().upper(), str(parsed.get("role") or "").strip().lower()
                u_ts = _format_scalar_ts(parsed.get("timestamp_ns") or parsed.get("created_at_ns") or parsed.get("created_at") or parsed.get("timestamp") or parsed.get("ts")) if (src in ("USER", "USER_EXPLICIT") or typ == "USER_INPUT" or role == "user") else ""
                return stripped, is_cp, tok, u_ts, is_step
        except (ValueError, TypeError):
            pass
    return stripped, False, None, "", False


def _eval_transcript_line(raw_bytes: bytes) -> Tuple[str, bool, Optional[int]]:
    """Decodifica una riga JSONL verificando compaction checkpoint e tokens."""
    stripped, is_cp, tok, _u_ts, _is_step = _eval_transcript_line_full(raw_bytes)
    return stripped, is_cp, tok


def _consume_resume_lines(
    lines: List[bytes], c_steps: int, c_bytes: int, c_tail: List[str],
    c_tokens: Optional[int], c_comp: int, c_user_ts: str,
) -> Tuple[int, int, List[str], Optional[int], int, str]:
    for raw_ln in lines:
        c_bytes += len(raw_ln) + 1
        stripped, is_cp, tok, u_ts, is_step = _eval_transcript_line_full(raw_ln)
        if not stripped:
            continue
        if u_ts:
            c_user_ts = u_ts
        if is_cp:
            c_comp += 1
            c_steps, c_bytes, c_tail, c_tokens = 0, 0, [stripped], None
        else:
            if is_step or not stripped.startswith("{"):
                c_steps += 1
            c_tail = (c_tail + [stripped])[-10:]
            if tok is not None:
                c_tokens = tok
    return c_steps, c_bytes, c_tail, c_tokens, c_comp, c_user_ts


def _try_resume_transcript_cursor(
    bf: Any, f_size: int, head_sha256: str, cache_key: str, prev: Dict[str, Any], consts: Any
) -> Tuple[int, int, str, Optional[int], int, str]:
    if f_size == int(prev.get("file_size", -1)):
        cached_full = prev.get("cached_full")
        if isinstance(cached_full, tuple) and len(cached_full) == 6:
            return cached_full
    prev_offset = int(prev["byte_offset"])
    bf.seek(prev_offset)
    delta = bf.read(f_size - prev_offset)
    last_nl = delta.rfind(b"\n")
    committed_part = delta[: last_nl + 1] if last_nl != -1 else b""
    pending_part = delta[last_nl + 1 :] if last_nl != -1 else delta
    c_steps, c_bytes, c_tail, c_tokens = int(prev["c_steps"]), int(prev["c_bytes"]), list(prev["c_tail"]), prev.get("c_tokens")
    c_comp, c_user_ts = int(prev.get("c_compactions", 0)), str(prev.get("c_last_user_ts", ""))
    new_offset = prev_offset + (last_nl + 1 if last_nl != -1 else 0)
    if committed_part:
        c_steps, c_bytes, c_tail, c_tokens, c_comp, c_user_ts = _consume_resume_lines(
            committed_part.split(b"\n")[:-1], c_steps, c_bytes, c_tail, c_tokens, c_comp, c_user_ts
        )
    out_steps, out_bytes, out_tail, out_tokens, out_comp, out_user_ts = c_steps, c_bytes, list(c_tail), c_tokens, c_comp, c_user_ts
    if pending_part:
        p_stripped, p_cp, p_tok, p_uts, p_step = _eval_transcript_line_full(pending_part)
        if p_stripped:
            out_user_ts = p_uts or out_user_ts
            if p_cp:
                out_comp, out_steps, out_bytes, out_tail, out_tokens = out_comp + 1, 0, 0, [p_stripped], None
            else:
                out_bytes += len(pending_part)
                if p_step or not p_stripped.startswith("{"):
                    out_steps += 1
                out_tail = (out_tail + [p_stripped])[-10:]
                out_tokens = p_tok if p_tok is not None else out_tokens
    res_full: Tuple[int, int, str, Optional[int], int, str] = (
        out_steps, max(0, out_bytes), _format_safe_capsule_lines(out_tail[-10:], max_chars=2400), out_tokens, out_comp, out_user_ts,
    )
    with consts._CURSOR_LOCK:
        consts._TRANSCRIPT_CURSOR_CACHE[cache_key] = {
            "file_size": f_size, "byte_offset": new_offset, "head_sha256": head_sha256,
            "c_steps": c_steps, "c_bytes": c_bytes, "c_tail": c_tail, "c_tokens": c_tokens,
            "c_compactions": c_comp, "c_last_user_ts": c_user_ts,
            "full_backscan_done": bool(prev.get("full_backscan_done", False)), "cached_result": res_full[:4], "cached_full": res_full,
        }
    return res_full


def _apply_backscan_line(raw_ln: bytes, st: Dict[str, Any], count_all: bool, *, add_nl: bool = True) -> bool:
    """Aggiorna stato backscan per una riga; True se occorre fermarsi sul checkpoint."""
    stripped, is_cp, tok, u_ts, is_step = _eval_transcript_line_full(raw_ln)
    if not stripped:
        return False
    st["last_uts"] = st["last_uts"] or u_ts
    st["comp_cnt"] += 1 if is_cp else 0
    if st["hit_cp"]:
        return False
    if is_cp:
        if len(st["rev"]) < 10:
            st["rev"].appendleft(stripped)
        st["hit_cp"] = True
        return not count_all
    st["post_bytes"] += len(raw_ln) + (1 if add_nl else 0)
    if st["last_tok"] is None and tok is not None:
        st["last_tok"] = tok
    if is_step or not stripped.startswith("{"):
        st["steps"] += 1
    if len(st["rev"]) < 10:
        st["rev"].appendleft(stripped)
    return False


def _backscan_transcript_chunks(
    bf: Any, f_size: int, count_all_compactions: bool, consts: Any
) -> Tuple[List[str], int, int, bool, Optional[int], int, str, Optional[int]]:
    pos, bytes_scanned, carry = f_size, 0, b""
    last_nl_offset: Optional[int] = None
    st: Dict[str, Any] = {"rev": collections.deque(maxlen=10), "steps": 0, "post_bytes": 0, "hit_cp": False, "last_tok": None, "comp_cnt": 0, "last_uts": ""}
    chunk_b, max_b = consts._TRANSCRIPT_BACKSCAN_CHUNK_BYTES, consts._TRANSCRIPT_BACKSCAN_MAX_BYTES
    while pos > 0 and bytes_scanned < max_b and (count_all_compactions or not st["hit_cp"]):
        read_size = min(chunk_b, pos, max_b - bytes_scanned)
        new_start = pos - read_size
        bf.seek(new_start)
        chunk = bf.read(read_size)
        if last_nl_offset is None and (nl_idx := chunk.rfind(b"\n")) != -1:
            last_nl_offset = new_start + nl_idx + 1
        buf, pos, bytes_scanned = chunk + carry, new_start, bytes_scanned + read_size
        parts = buf.split(b"\n")
        carry = parts[0]
        for raw_ln in reversed(parts[1:]):
            if _apply_backscan_line(raw_ln, st, count_all_compactions):
                break
    if carry and pos == 0 and (count_all_compactions or not st["hit_cp"]):
        _apply_backscan_line(carry, st, count_all_compactions, add_nl=False)
    return list(st["rev"]), st["steps"], st["post_bytes"], st["hit_cp"], st["last_tok"], st["comp_cnt"], st["last_uts"], last_nl_offset


def _store_backscan_cursor_cache(
    bf: Any, f_size: int, head_sha256: str, cache_key: str, count_all_compactions: bool, consts: Any,
    tail_lines: List[str], steps: int, total_chars: int, hit_checkpoint: bool,
    last_actual_tokens: Optional[int], comp_count: int, last_user_ts: str, last_nl_offset: Optional[int],
    res_full: Tuple[int, int, str, Optional[int], int, str],
) -> None:
    committed_offset = last_nl_offset if last_nl_offset is not None else 0
    if committed_offset == f_size:
        c_steps_val, c_bytes_val, c_tail_val, c_tokens_val, c_comp_val = steps, total_chars, tail_lines, last_actual_tokens, comp_count
    elif committed_offset == 0:
        c_steps_val, c_bytes_val, c_tail_val, c_tokens_val, c_comp_val = 0, 0, [], None, 0
    else:
        bf.seek(committed_offset)
        frag_raw = bf.read(f_size - committed_offset)
        f_stripped, f_cp, _, _, f_step = _eval_transcript_line_full(frag_raw)
        c_comp_val = max(0, comp_count - (1 if f_cp else 0))
        step_frag = 1 if (not f_cp and (f_step or not f_stripped.startswith("{"))) else 0
        if f_cp or not f_stripped or steps <= 0:
            c_steps_val, c_bytes_val, c_tail_val, c_tokens_val = steps, total_chars, tail_lines, last_actual_tokens
        else:
            c_steps_val, c_bytes_val, c_tail_val, c_tokens_val = max(0, steps - step_frag), max(0, total_chars - len(frag_raw)), tail_lines[:-1], last_actual_tokens
    with consts._CURSOR_LOCK:
        if len(consts._TRANSCRIPT_CURSOR_CACHE) > 32:
            consts._TRANSCRIPT_CURSOR_CACHE.clear()
        consts._TRANSCRIPT_CURSOR_CACHE[cache_key] = {
            "file_size": f_size, "byte_offset": committed_offset, "head_sha256": head_sha256,
            "c_steps": c_steps_val, "c_bytes": c_bytes_val, "c_tail": c_tail_val, "c_tokens": c_tokens_val,
            "c_compactions": c_comp_val, "c_last_user_ts": last_user_ts if committed_offset > 0 else "",
            "full_backscan_done": bool(count_all_compactions or not hit_checkpoint), "cached_result": res_full[:4], "cached_full": res_full,
        }


def _can_resume_cursor_cache(prev: Optional[Dict[str, Any]], f_size: int, head_sha256: str, count_all_compactions: bool, consts: Any) -> bool:
    if prev is None or head_sha256 != prev.get("head_sha256"):
        return False
    prev_off = int(prev.get("byte_offset", 0))
    return (
        f_size >= int(prev.get("file_size", 0)) and f_size >= prev_off
        and (f_size - prev_off) <= consts._TRANSCRIPT_BACKSCAN_MAX_BYTES
        and (not count_all_compactions or bool(prev.get("full_backscan_done", False)))
    )


def _scan_transcript_core(transcript_path: str, *, count_all_compactions: bool = False) -> Tuple[int, int, str, Optional[int], int, str]:
    """Scansiona il transcript in singola passata O(1) RAM con cache incrementale protetta."""
    if not transcript_path or not (tp := Path(transcript_path)).is_file():
        return 0, 0, "", None, 0, ""
    consts = _c()
    try:
        f_size = tp.stat().st_size
        if f_size <= 0:
            return 0, 0, "{}", None, 0, ""
        cache_key = str(tp.resolve())
        with open(tp, "rb") as bf:
            head_sha256 = hashlib.sha256(bf.read(min(f_size, 512))).hexdigest()
            with consts._CURSOR_LOCK:
                raw_prev = consts._TRANSCRIPT_CURSOR_CACHE.get(cache_key)
                prev = dict(raw_prev) if isinstance(raw_prev, dict) else None
            if _can_resume_cursor_cache(prev, f_size, head_sha256, count_all_compactions, consts) and prev is not None:
                return _try_resume_transcript_cursor(bf, f_size, head_sha256, cache_key, prev, consts)
            tail_lines, steps, post_bytes, hit_cp, last_tok, comp_cnt, last_uts, last_nl = _backscan_transcript_chunks(bf, f_size, count_all_compactions, consts)
            total_chars = max(1, min(f_size, post_bytes)) if hit_cp else f_size
            res_full = (steps, total_chars, _format_safe_capsule_lines(tail_lines, max_chars=2400), last_tok, comp_cnt, last_uts)
            _store_backscan_cursor_cache(bf, f_size, head_sha256, cache_key, count_all_compactions, consts, tail_lines, steps, total_chars, hit_cp, last_tok, comp_cnt, last_uts, last_nl, res_full)
            return res_full
    except (OSError, ValueError, TypeError):
        return 0, 0, "", None, 0, ""


def _inspect_transcript_fast(transcript_path: str) -> Tuple[int, int, str, Optional[int]]:
    """Estrae step, caratteri, capsula e actual_tokens con backscan 64KB e deque O(1)."""
    return _scan_transcript_core(transcript_path, count_all_compactions=False)[:4]


def _read_transcript_summary_fast(transcript_path: str) -> Tuple[int, int, str]:
    """Estrae rapidamente step, caratteri totali e capsula finale."""
    steps, total_chars, capsule, _ = _inspect_transcript_fast(transcript_path)
    return steps, total_chars, capsule


def extract_transcript_telemetry_v2(transcript_path: Optional[Path], fallback_cid: str = "") -> Dict[str, Any]:
    """Estrae solo metriche scalari dal trascritto in una singola passata O(1) RAM."""
    _ = fallback_cid
    zero_res = {"steps": 0, "tokens": 0, "actual_tokens": 0, "estimated_tokens": 0, "steps_tail_window": 0, "compaction_count": 0, "last_user_timestamp": ""}
    if transcript_path is None or not (tp := Path(transcript_path)).is_file():
        return zero_res
    steps, total_chars, _, actual_tok, compaction_count, last_user_ts = _scan_transcript_core(str(tp), count_all_compactions=True)
    est_tok = max(1, total_chars // 4) if total_chars > 0 else 0
    safe_actual = int(actual_tok) if (actual_tok is not None and actual_tok >= 0) else 0
    return {
        "steps": int(steps), "tokens": safe_actual if safe_actual > 0 else est_tok, "actual_tokens": safe_actual,
        "estimated_tokens": est_tok, "steps_tail_window": min(int(steps), 10),
        "compaction_count": compaction_count, "last_user_timestamp": last_user_ts,
    }


def _eff_ws_root() -> Path:
    return Path(resolve_facade_attr(_FACADES, "_workspace_root", _c()._workspace_root)).resolve()


def _select_rotated_anchor_lines(
    existing: List[str], line_b: int, eff_lines: int, eff_bytes: int,
) -> Tuple[List[str], List[str]]:
    kept: List[str] = []
    used_b = line_b
    tail_pool = existing[-(eff_lines - 1) :] if eff_lines > 1 else []
    for ln in reversed(tail_pool):
        ln_b = len(ln.encode("utf-8")) + 1
        if (used_b + ln_b) > eff_bytes:
            break
        kept.append(ln)
        used_b += ln_b
    kept.reverse()
    evicted_cnt = len(existing) - len(kept)
    return existing[:evicted_cnt], kept


def _assert_anchor_path_safe(path: Path) -> None:
    if is_reparse_entry(path) or is_reparse_entry(path.parent):
        raise OSError(f"Reparse point detected on anchor path: {path}")


def _archive_evicted_anchor_lines(dst: Path, evicted: List[str]) -> None:
    if not evicted:
        return
    arch_p = dst.parent / "archive" / f"{dst.stem}_archive.jsonl"
    _assert_anchor_path_safe(dst)
    _assert_anchor_path_safe(arch_p)
    arch_p.parent.mkdir(parents=True, exist_ok=True)
    _assert_anchor_path_safe(arch_p)
    needs_nl = arch_p.is_file() and arch_p.stat().st_size > 0 and not arch_p.read_bytes().endswith(b"\n")
    with open(arch_p, "a", encoding="utf-8", newline="\n") as afh:
        if needs_nl:
            afh.write("\n")
        afh.write("\n".join(evicted) + "\n")
        afh.flush()
        os.fsync(afh.fileno())


def _write_anchor_line_with_rotation(
    dst: Path, line_stripped: str, max_lines: int = ANCHOR_MAX_LINES, max_bytes: int = ANCHOR_MAX_BYTES,
) -> None:
    """Appende line_stripped su dst ruotando atomicamente su >= max_lines o > max_bytes senza perdere record validi."""
    clean_line = str(line_stripped or "").strip()
    if not clean_line or "\n" in clean_line or "\r" in clean_line:
        raise ValueError("Record JSONL anchor vuoto o multi-linea non consentito.")
    eff_lines = max(1, int(max_lines))
    eff_bytes = max(1, int(max_bytes))
    _assert_anchor_path_safe(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    _assert_anchor_path_safe(dst)
    needs_leading_nl = False
    if dst.is_file():
        raw_bytes = dst.read_bytes()
        needs_leading_nl = bool(raw_bytes) and not raw_bytes.endswith(b"\n")
        existing = [ln.rstrip("\r") for ln in raw_bytes.decode("utf-8-sig", errors="replace").split("\n") if ln.strip()]
        line_b = len(clean_line.encode("utf-8")) + 1
        eff_cur_bytes = len(raw_bytes) + (1 if needs_leading_nl else 0)
        if len(existing) >= eff_lines or (eff_cur_bytes + line_b) > eff_bytes:
            evicted, kept = _select_rotated_anchor_lines(existing, line_b, eff_lines, eff_bytes)
            _archive_evicted_anchor_lines(dst, evicted)
            kept.append(clean_line)
            _ss().write_bytes_via_2pc_locked(dst, ("\n".join(kept) + "\n").encode("utf-8"))
            return
    with open(dst, "a", encoding="utf-8", newline="\n") as fh:
        if needs_leading_nl:
            fh.write("\n")
        fh.write(clean_line + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _write_single_anchor_target(dst: Path, record: Mapping[str, Any], line_stripped: str) -> bool:
    """Appende il record al singolo file ancora sotto mutex se non e' duplicato consecutivo."""
    with _ss().Win32NamedMutex(dst.resolve(), timeout_ms=2000, is_path=True):
        if _he()._is_consecutive_idle_duplicate(dst, record):
            return False
        _write_anchor_line_with_rotation(dst, line_stripped, max_lines=ANCHOR_MAX_LINES, max_bytes=ANCHOR_MAX_BYTES)
        return True


def _append_anchor_record(
    record: Dict[str, Any], target_root: Path, conversation_id: Optional[str], *, already_locked: bool = False, session_only: bool = False,
) -> Dict[str, Any]:
    """Appende atomicamente un record JSONL in session_anchor.jsonl con isolamento opzionale per sessione."""
    ss = _ss()
    anchor_file = target_root / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    sess_dir = _c().resolve_session_tracking_dir(target_root, conversation_id)
    line_stripped = json.dumps(record, ensure_ascii=False)
    targets = [sess_dir / "session_anchor.jsonl"] if (session_only and sess_dir is not None) else ([anchor_file] + ([sess_dir / "session_anchor.jsonl"] if sess_dir is not None else []))
    lock_ctx = contextlib.nullcontext() if already_locked else ss.Win32NamedMutex(ss.get_handoff_state_mutex_name(target_root), timeout_ms=2000, is_path=False)
    with lock_ctx:
        wrote_flags = [_write_single_anchor_target(dst, record, line_stripped) for dst in targets]
        ss.prune_session_tracking_dirs(target_root, active_conversation_id=conversation_id, max_sessions=ss.SESSION_RETENTION_LIMIT)
    wrote_any = any(wrote_flags)
    out = {**record, "status": "RECORDED" if wrote_any else "DEDUP_SKIPPED", "deduplicated": not wrote_any, "passed": True, "anchor_path": str(targets[0])}
    if sess_dir is not None:
        out["session_anchor_path"] = str(sess_dir / "session_anchor.jsonl")
    return out


def _build_and_append_anchor(
    event_name: str, extra: Dict[str, Any], gate_status: str, milestone_id: str,
    root: Optional[Path], state_sha256_override: Optional[str], staging_state_sha256: Optional[str],
    conversation_id: Optional[str], *, already_locked: bool = False, session_only: bool = False,
) -> Dict[str, Any]:
    consts, ss = _c(), _ss()
    target_root = Path(root).resolve() if root is not None else _eff_ws_root()
    record: Dict[str, Any] = {
        "event": event_name, "type": event_name, "event_type": event_name, **extra,
        "gate_status": str(gate_status).strip(), "milestone_id": str(milestone_id or consts.DEFAULT_MILESTONE_ID).strip(),
        "state_sha256": state_sha256_override or ss._compute_workspace_state_sha256(target_root),
        "staging_state_sha256": staging_state_sha256 if staging_state_sha256 is not None else ss._compute_staging_state_sha256(target_root),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if conversation_id:
        record["conversation_id"] = str(conversation_id).strip()
    return _append_anchor_record(record, target_root, conversation_id, already_locked=already_locked, session_only=session_only)


def record_fsm_checkpoint(
    turn: int, gate_status: str, milestone_id: str = "", root: Optional[Path] = None,
    state_sha256_override: Optional[str] = None, staging_state_sha256: Optional[str] = None,
    conversation_id: Optional[str] = None, *, already_locked: bool = False, session_only: bool = False,
) -> Dict[str, Any]:
    """Registra un checkpoint del turno FSM protetto da mutex in session_anchor.jsonl."""
    if isinstance(turn, bool):
        raise ValueError(f"Il turno FSM non puo essere booleano: {turn}")
    try:
        turn_val = int(turn)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Il turno FSM deve essere un intero valido (1..5): {turn}") from exc
    if not (1 <= turn_val <= 5):
        raise ValueError(f"Il turno FSM deve essere compreso tra 1 e 5: {turn_val}")
    return _build_and_append_anchor("fsm_checkpoint", {"turn": turn_val}, gate_status, milestone_id, root, state_sha256_override, staging_state_sha256, conversation_id, already_locked=already_locked, session_only=session_only)


def record_idle_checkpoint_anchor(
    gate_status: str = "PASS", milestone_id: str = "", root: Optional[Path] = None,
    state_sha256_override: Optional[str] = None, staging_state_sha256: Optional[str] = None,
    conversation_id: Optional[str] = None, handoff_template: str = "Template 12", *, already_locked: bool = False, session_only: bool = False,
) -> Dict[str, Any]:
    """Registra una traccia passiva di auto-checkpoint garantendo template passivo conforme."""
    raw_tpl = str(handoff_template or "").strip()
    eff_tpl = "Template 12" if raw_tpl in ("", "Template 11") else raw_tpl
    return _build_and_append_anchor("auto_checkpoint_idle", {"turn_phase": "IDLE_CHECKPOINT", "template": eff_tpl}, gate_status, milestone_id, root, state_sha256_override, staging_state_sha256, conversation_id, already_locked=already_locked, session_only=session_only)


def record_wave_dispatch_anchor(
    wave_index: int, tasks: Sequence[Mapping[str, Any]], *, milestone_id: str = "", gate_status: str = "DISPATCHED",
    root: Optional[Path] = None, state_sha256_override: Optional[str] = None, staging_state_sha256: Optional[str] = None,
    conversation_id: Optional[str] = None, already_locked: bool = False,
) -> Dict[str, Any]:
    """Registra atomicamente una wave di dispatch parallelo nell'anchor JSONL."""
    if isinstance(wave_index, bool):
        raise ValueError(f"wave_index non puo essere booleano: {wave_index}")
    try:
        wave_val = int(wave_index)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"wave_index deve essere un intero >= 0: {wave_index}") from exc
    if wave_val < 0:
        raise ValueError(f"wave_index deve essere >= 0: {wave_val}")
    norm_tasks = [dict(t) for t in tasks]
    return _build_and_append_anchor(
        "wave_dispatch", {"wave_index": wave_val, "tasks": norm_tasks, "task_count": len(norm_tasks)},
        gate_status, milestone_id, root, state_sha256_override, staging_state_sha256, conversation_id, already_locked=already_locked,
    )


def record_wave_dispatch_from_raw(
    raw_spec: str, *, milestone_id: str = "", gate_status: str = "DISPATCHED", root: Optional[Path] = None,
    state_sha256_override: Optional[str] = None, staging_state_sha256: Optional[str] = None,
    conversation_id: Optional[str] = None, dry_run: bool = False, already_locked: bool = False,
) -> Dict[str, Any]:
    """Parsa un payload CLI --record-wave (JSON, path o indice) e registra l'anchor."""
    raw_s = str(raw_spec or "").strip()
    if raw_s.endswith(".json") and Path(raw_s).is_file():
        raw_s = Path(raw_s).read_text(encoding="utf-8")
    if raw_s.lstrip("+-").isdigit():
        wave_val, tasks, eff_gate = int(raw_s), [], gate_status
    else:
        parsed = json.loads(raw_s)
        if isinstance(parsed, dict):
            wave_val, tasks, eff_gate = parsed.get("wave_index", 0), list(parsed.get("tasks") or []), str(parsed.get("gate_status") or gate_status)
        elif isinstance(parsed, list):
            wave_val, tasks, eff_gate = 0, parsed, gate_status
        else:
            raise ValueError("Payload --record-wave deve essere dict, list o indice intero.")
    if dry_run:
        if isinstance(wave_val, bool) or int(wave_val) < 0:
            raise ValueError(f"wave_index non valido: {wave_val!r}")
        return {"status": "DRY_RUN", "dry_run": True, "passed": True, "event": "wave_dispatch", "wave_index": int(wave_val), "task_count": len(tasks)}
    return record_wave_dispatch_anchor(
        wave_val, tasks, milestone_id=milestone_id, gate_status=eff_gate, root=root,
        state_sha256_override=state_sha256_override, staging_state_sha256=staging_state_sha256,
        conversation_id=conversation_id, already_locked=already_locked,
    )


def _resolve_anchor_file_path(target_root: Path, conversation_id: Optional[str]) -> Path:
    sess_dir = _c().resolve_session_tracking_dir(target_root, conversation_id)
    sess_anchor = (sess_dir / "session_anchor.jsonl") if sess_dir is not None else None
    return sess_anchor if (sess_anchor is not None and sess_anchor.is_file()) else (target_root / "nk_tracking" / "anchor" / "session_anchor.jsonl")


def _scan_last_fsm_checkpoint(anchor_file: Path) -> Tuple[Optional[Dict[str, Any]], bool]:
    if not anchor_file.is_file():
        return None, False
    consts = _c()
    try:
        for raw_ln in consts._iter_anchor_lines_reversed(anchor_file):
            try:
                parsed = json.loads(raw_ln)
            except (ValueError, TypeError, json.JSONDecodeError):
                return None, True
            if not isinstance(parsed, dict):
                return None, True
            if consts._is_fsm_checkpoint_rec(parsed):
                return parsed, False
    except OSError:
        return None, True
    return None, False


def _parse_checkpoint_turn(last_cp: Mapping[str, Any]) -> Tuple[int, bool]:
    raw_turn = last_cp.get("turn", 0)
    if isinstance(raw_turn, bool):
        return 0, False
    try:
        parsed_turn = int(raw_turn)
    except (ValueError, TypeError):
        return 0, False
    return parsed_turn, (1 <= parsed_turn <= 5)


def resume_from_anchor(root: Optional[Path] = None, conversation_id: Optional[str] = None, state_sha256_override: Optional[str] = None) -> Dict[str, Any]:
    """Ripristina l'ultimo checkpoint FSM da session_anchor.jsonl via backscan 64KB."""
    consts, ss = _c(), _ss()
    target_root = Path(root).resolve() if root is not None else _eff_ws_root()
    last_cp, corrupted = _scan_last_fsm_checkpoint(_resolve_anchor_file_path(target_root, conversation_id))
    if corrupted:
        return consts._drift_response(gate_status="CORRUPTED")
    if last_cp is None:
        return consts._drift_response(gate_status="MISSING")
    parsed_turn, valid_turn = _parse_checkpoint_turn(last_cp)
    if not valid_turn:
        return consts._drift_response(turn=parsed_turn, gate_status="INVALID_TURN", milestone_id=str(last_cp.get("milestone_id", "")))
    current_sha256, saved_sha256 = state_sha256_override or ss._compute_workspace_state_sha256(target_root), str(last_cp.get("state_sha256", "")).strip()
    verified = bool(saved_sha256) and (current_sha256 == saved_sha256)
    return {
        "status": "RESUMED" if verified else "DRIFT_DETECTED", "passed": verified, "verified": verified, "state_drift": not verified,
        "turn": parsed_turn, "turn_phase": f"TURN_{parsed_turn}", "gate_status": str(last_cp.get("gate_status", "")),
        "milestone_id": str(last_cp.get("milestone_id", "")),
        "milestone_ts_ns": consts._parse_ts_ns_value(last_cp.get("timestamp") or last_cp.get("ts") or last_cp.get("timestamp_ns")),
        "state_sha256": current_sha256, "expected_state_sha256": saved_sha256,
        "commit_train_status": _he().verify_anchor_commit_train_coherence(target_root, last_cp),
    }
