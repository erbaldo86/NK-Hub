"""Lettura sicura delle ancore di sessione e promozioni 2PC per nk_acs_fastguard."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_acs_fastguard.constants import _is_safe_file
from _internal.nk_acs_fastguard.state_rmw import _is_valid_conv_id
from _internal.nk_common.constants import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES

_PLACEHOLDER_MILESTONES = PLACEHOLDER_MILESTONES


def _parse_anchor_iso_ts(rec: Dict[str, Any]) -> Optional[datetime]:
    for key in ("timestamp", "ts"):
        if isinstance(raw := rec.get(key), str) and raw.strip():
            try:
                dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    raw_ns = rec.get("timestamp_ns")
    return datetime.fromtimestamp(raw_ns / 1_000_000_000, tz=timezone.utc) if type(raw_ns) is int and raw_ns > 0 else None


def _allow_anchor_turn(rec: Dict[str, Any], conv_id: Optional[str], has_iso: bool, is_conv: bool, def_turn: int) -> bool:
    if def_turn != 0 or is_conv:
        return True
    rec_cid = str(rec.get("conversation_id") or "").strip()
    return (rec_cid == conv_id) if has_iso else (not rec_cid)


def _apply_anchor_rec(rec: Dict[str, Any], meta: Dict[str, Any], is_conv: bool, conv_id: Optional[str], has_iso: bool, def_turn: int, max_turn: int) -> None:
    """Aggiorna milestone_id e turn dall'ultimo record valido dell'ancora."""
    if not meta["milestone_id"] and (ms := str(rec.get("milestone_id") or rec.get("milestone") or "").strip()):
        rec_ts = _parse_anchor_iso_ts(rec)
        meta["milestone_id"], meta["ms_from_conv"] = ms, is_conv
        meta["sess_ms_ts"] = rec_ts if is_conv else None
        meta["ms_ts"] = rec_ts
    if not meta["found_turn"] and type(raw_t := rec.get("turn")) is int and 1 <= raw_t <= max_turn and _allow_anchor_turn(rec, conv_id, has_iso, is_conv, def_turn):
        meta["turn_val"], meta["found_turn"] = raw_t, True


def _parse_promo_rec(line: str) -> Optional[Tuple[str, Optional[datetime]]]:
    if not (s := line.strip()):
        return None
    try:
        rec = json.loads(s)
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(rec, dict) or str(rec.get("event") or rec.get("event_type") or "").strip() != "2PC_ATOMIC_PROMOTION":
        return None
    return str(rec.get("milestone_id") or rec.get("milestone") or "").strip(), _parse_anchor_iso_ts(rec)


def _extract_latest_promo(tail: List[str]) -> Tuple[str, Optional[datetime]]:
    best_ms, best_ts = "", None
    for line in reversed(tail):
        parsed = _parse_promo_rec(line)
        if parsed is None or not parsed[0] or parsed[0] in _PLACEHOLDER_MILESTONES:
            continue
        promo_ms, promo_ts = parsed
        if promo_ts is not None and (best_ts is None or promo_ts > best_ts):
            best_ms, best_ts = promo_ms, promo_ts
        elif promo_ts is None and not best_ms:
            best_ms = promo_ms
    return best_ms, best_ts


def _find_promo_ms_with_ts(tail: List[str], cur_ms: str, sess_ms_ts: Optional[datetime], from_conv: bool = True) -> Tuple[str, Optional[datetime]]:
    best_ms, best_ts = _extract_latest_promo(tail)
    if not best_ms:
        return cur_ms, sess_ms_ts
    if not cur_ms or cur_ms in _PLACEHOLDER_MILESTONES or not from_conv:
        return best_ms, best_ts
    return (best_ms, best_ts) if (best_ts is not None and (sess_ms_ts is None or best_ts > sess_ms_ts)) else (cur_ms, sess_ms_ts)


def _find_promo_ms(tail: List[str], cur_ms: str, sess_ms_ts: Optional[datetime], from_conv: bool = True) -> str:
    return _find_promo_ms_with_ts(tail, cur_ms, sess_ms_ts, from_conv=from_conv)[0]


def _extract_pn_frontmatter_ms(head: str) -> str:
    for line in head.splitlines():
        if line.strip().startswith("milestone_anchor_id:"):
            val = line.split(":", 1)[1].strip().strip("\"'")
            return val if (val and val not in _PLACEHOLDER_MILESTONES) else ""
    return ""


def _read_patch_notes_frontmatter_meta(root: str) -> Tuple[str, Optional[datetime]]:
    pn_path = os.path.join(root, "nk_genome", "PATCH_NOTES.md")
    if (sz := _is_safe_file(pn_path)) is None or sz <= 0:
        return "", None
    try:
        mtime = datetime.fromtimestamp(os.stat(pn_path).st_mtime, tz=timezone.utc)
        with open(pn_path, "r", encoding="utf-8", errors="replace") as fh:
            ms = _extract_pn_frontmatter_ms(fh.read(2048))
        return (ms, mtime) if ms else ("", None)
    except OSError:
        return "", None


def _prefer_patch_notes_ms(root: str, explicit_ms: str, meta: Dict[str, Any]) -> None:
    if explicit_ms:
        return
    pn_ms, pn_mtime = _read_patch_notes_frontmatter_meta(root)
    if not pn_ms:
        return
    cur_ms = meta["milestone_id"]
    if not cur_ms or cur_ms in _PLACEHOLDER_MILESTONES:
        meta["milestone_id"], meta["ms_ts"] = pn_ms, pn_mtime
        return
    if not meta.get("ms_from_conv", False) and (meta.get("ms_ts") is None or (pn_mtime is not None and pn_mtime > meta["ms_ts"])):
        meta["milestone_id"], meta["ms_ts"] = pn_ms, pn_mtime


def _read_tail_bytes(anchor: str, size: int, max_bytes: int) -> bytes:
    """Legge gli ultimi max_bytes di anchor scartando l'eventuale prima riga tronca."""
    with open(anchor, "rb") as f:
        if size <= max_bytes:
            return f.read()
        f.seek(size - max_bytes)
        raw = f.read(max_bytes)
    nl = raw.find(b"\n")
    return raw[nl + 1 :] if nl != -1 else b""


def _read_tail_8k(anchor: str, max_bytes: int = 8192) -> Optional[List[str]]:
    if (size := _is_safe_file(anchor)) is None:
        return None
    try:
        return _read_tail_bytes(anchor, size, max_bytes).decode("utf-8", errors="replace").splitlines()
    except (OSError, UnicodeDecodeError):
        return None


def _scan_anchor_candidate(anchor: str, is_conv: bool, meta: Dict[str, Any], conv_id: Optional[str], has_iso: bool, explicit_ms: str, def_turn: int, max_turn: int) -> None:
    if (tail := _read_tail_8k(anchor, 8192 if is_conv else 65536)) is None:
        return
    try:
        if (first_s := next((ln.strip() for ln in reversed(tail) if ln.strip()), "")) and isinstance(rec := json.loads(first_s), dict):
            _apply_anchor_rec(rec, meta, is_conv, conv_id, has_iso, def_turn, max_turn)
    except (json.JSONDecodeError, ValueError, TypeError):
        return
    if not (is_conv or explicit_ms):
        meta["milestone_id"], meta["ms_ts"] = _find_promo_ms_with_ts(tail, meta["milestone_id"], meta.get("ms_ts"), bool(meta.get("ms_from_conv", False)))


def _anchor_done(meta: Dict[str, Any], turn_ok: bool) -> bool:
    return bool(meta["milestone_id"]) and meta["milestone_id"] not in _PLACEHOLDER_MILESTONES and (meta["found_turn"] or turn_ok)


def _should_stop_root_scan(is_conv: bool, explicit_ms: str, meta: Dict[str, Any]) -> bool:
    return bool(is_conv and explicit_ms and meta["found_turn"])


def _scan_root_anchors(root: str, meta: Dict[str, Any], conv_id: Optional[str], has_iso: bool, explicit_ms: str, def_turn: int, max_turn: int) -> None:
    cands = ([(os.path.join(root, "nk_tracking", "sessions", conv_id, "session_anchor.jsonl"), True)] if has_iso and conv_id is not None else []) + [(os.path.join(root, "nk_tracking", "anchor", "session_anchor.jsonl"), False)]
    for anchor, is_conv in cands:
        _scan_anchor_candidate(anchor, is_conv, meta, conv_id, has_iso, explicit_ms, def_turn, max_turn)
        if _should_stop_root_scan(is_conv, explicit_ms, meta):
            break
    _prefer_patch_notes_ms(root, explicit_ms, meta)


def _read_anchor_meta(roots: List[str], payload: Dict[str, Any], conv_id: Optional[str] = None, default_turn: int = 1) -> Tuple[str, int]:
    """Legge milestone_id e turn dall'ancora isolata di sessione con fallback configurabile."""
    explicit_ms = str(payload.get("milestoneId") or payload.get("milestone_id") or os.environ.get("NK_MILESTONE_ID") or "").strip()
    meta: Dict[str, Any] = {"milestone_id": explicit_ms, "sess_ms_ts": None, "ms_ts": None, "ms_from_conv": False, "turn_val": int(default_turn), "found_turn": False}
    max_turn = 4 if default_turn == 0 else 5
    has_iso = bool(isinstance(conv_id, str) and not conv_id.startswith("default_") and _is_valid_conv_id(conv_id))
    for root in roots:
        _scan_root_anchors(root, meta, conv_id, has_iso, explicit_ms, default_turn, max_turn)
        if _anchor_done(meta, not has_iso):
            break
    return meta["milestone_id"] or DEFAULT_MILESTONE_ID, meta["turn_val"]
