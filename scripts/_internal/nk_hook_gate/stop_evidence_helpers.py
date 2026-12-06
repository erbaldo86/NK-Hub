"""Helper per metriche token, compaction epoch e metadati anchor di stop_evidence."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.constants import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES
from _internal.nk_common.transcript_guards import is_verified_compaction
from _internal.nk_hook_gate.constants import _SAFE_CONV_ID_RE
from _internal.nk_hook_gate.json_io import _is_path_reparse_point

_DEFAULT_ANCHOR_MILESTONES = PLACEHOLDER_MILESTONES


def _stop_is_verified_compaction(rec: Dict[str, Any]) -> bool:
    """Verifica TV-08 anti-spoof prima di resettare i token su compaction/CHECKPOINT."""
    return is_verified_compaction(rec)


def _stop_vint(v: Any) -> Optional[int]:
    return None if isinstance(v, bool) or not isinstance(v, int) or v < 0 else v


def _stop_extract_pair(mapping: Dict[str, Any], k_in: str, k_cr: str) -> Optional[int]:
    has_in, has_cr = k_in in mapping, k_cr in mapping
    raw_in, raw_cr = mapping.get(k_in), mapping.get(k_cr)
    if (has_in and isinstance(raw_in, bool)) or (has_cr and isinstance(raw_cr, bool)):
        return None
    in_t = _stop_vint(raw_in) if has_in else None
    cr_t = _stop_vint(raw_cr) if has_cr else None
    return (in_t or 0) + (cr_t or 0) if (in_t is not None or cr_t is not None) else None


def _stop_extract_tokens(rec: Dict[str, Any]) -> Optional[int]:
    """Estrae input/prompt + cache_read/cached tokens con fallback sicuro e rifiuto bool."""
    mappings: List[Dict[str, Any]] = [rec]
    for sub_k in ("usage", "usageMetadata", "usage_metadata"):
        if isinstance(sub := rec.get(sub_k), dict):
            mappings.append(sub)
    for mapping in mappings:
        for k_in, k_cr in (("input_tokens", "cache_read_tokens"), ("promptTokenCount", "cachedContentTokenCount")):
            if (pair_val := _stop_extract_pair(mapping, k_in, k_cr)) is not None:
                return pair_val
        for key in ("actual_context_tokens", "context_tokens", "prompt_tokens"):
            if (val := _stop_vint(mapping.get(key))) is not None:
                return val
    return None


def _stop_scan_lines_for_metrics(
    data: bytes, tokens: int, steps: int, epoch: int, absorb_trunc: bool
) -> Tuple[int, int, int]:
    """Scansiona le righe JSONL complete aggiornando token, step ed epoca senza doppio incremento su troncamento."""
    last_nl = data.rfind(b"\n")
    if last_nl == -1:
        return tokens, steps, epoch
    for raw_line in data[:last_nl].split(b"\n"):
        s = raw_line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        if _stop_is_verified_compaction(rec):
            if absorb_trunc:
                absorb_trunc = False
            else:
                epoch += 1
            steps = 0
            tokens = 0
            continue
        steps += 1
        tok = _stop_extract_tokens(rec)
        if tok is not None:
            tokens = tok
    return tokens, steps, epoch


def _stop_parse_iso_ns(rec: Dict[str, Any]) -> int:
    """Converte timestamp/timestamp_ns/ts del record ancora in nanosecondi UTC."""
    raw = rec.get("timestamp_ns") or rec.get("timestamp") or rec.get("ts")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return int(raw) if raw >= 1e15 else int(float(raw) * 1_000_000_000)
    if isinstance(raw, str) and (s := raw.strip()):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return max(0, int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1_000_000_000))
        except Exception:
            return 0
    return 0


def _stop_read_tail_dicts(anchor: Path, max_bytes: int = 32768) -> List[Dict[str, Any]]:
    """Legge in O(1) RAM i record JSON validi dalla coda di session_anchor.jsonl."""
    if not anchor.is_file() or _is_path_reparse_point(anchor):
        return []
    try:
        sz = anchor.stat().st_size
        if sz <= 0:
            return []
        with open(anchor, "rb") as f:
            if sz > max_bytes:
                f.seek(sz - max_bytes)
                raw = f.read(max_bytes)
                raw = raw[nl + 1 :] if (nl := raw.find(b"\n")) != -1 else raw
            else:
                raw = f.read()
        lines = [ln.strip() for ln in raw.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        if not lines or not isinstance(json.loads(lines[-1]), dict):
            return []
        out: List[Dict[str, Any]] = []
        for ln in lines:
            try:
                if isinstance(rec := json.loads(ln), dict):
                    out.append(rec)
            except Exception:
                continue
        return out
    except Exception:
        return []


def _pick_fallback_mid(glob_latest: str, local_mid: str) -> str:
    if glob_latest and glob_latest not in _DEFAULT_ANCHOR_MILESTONES:
        return glob_latest
    if local_mid and local_mid not in _DEFAULT_ANCHOR_MILESTONES:
        return local_mid
    return DEFAULT_MILESTONE_ID if (glob_latest or local_mid) else ""


def _scan_session_anchor_meta(
    root: Path, valid_cid: str, max_active_turn: int, found_turn: bool, turn_val: int
) -> Tuple[str, int, str, int, bool, int]:
    local_mid, local_ts, local_non_def, local_non_def_ts = "", 0, "", 0
    if not valid_cid:
        return local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val
    sess_recs = _stop_read_tail_dicts(root / "nk_tracking" / "sessions" / valid_cid / "session_anchor.jsonl", 32768)
    if not sess_recs:
        return local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val
    rt = sess_recs[-1].get("turn")
    if not found_turn and isinstance(rt, int) and not isinstance(rt, bool) and 1 <= rt <= max_active_turn:
        turn_val, found_turn = rt, True
    for r in reversed(sess_recs):
        cand = str(r.get("milestone_id") or r.get("milestone") or "").strip()
        if not cand:
            continue
        ts_ns = _stop_parse_iso_ns(r)
        if not local_mid:
            local_mid, local_ts = cand, ts_ns
        if cand not in _DEFAULT_ANCHOR_MILESTONES:
            local_non_def, local_non_def_ts = cand, ts_ns
            break
    return local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val


def _extract_global_turn(
    last_g: Dict[str, Any], valid_cid: str, default_turn: int, max_active_turn: int, found_turn: bool, turn_val: int
) -> Tuple[bool, int]:
    if found_turn:
        return True, turn_val
    rec_cid = str(last_g.get("conversation_id") or "").strip()
    allow_turn = True if default_turn != 0 else ((rec_cid == valid_cid) if valid_cid else (not rec_cid))
    rt = last_g.get("turn")
    if allow_turn and isinstance(rt, int) and not isinstance(rt, bool) and 1 <= rt <= max_active_turn:
        return True, rt
    return False, turn_val


def _find_latest_promo_mid(glob_recs: List[Dict[str, Any]]) -> Tuple[str, int]:
    promo_mid, promo_ts = "", 0
    for r in reversed(glob_recs):
        if str(r.get("event") or r.get("event_type") or "").strip() != "2PC_ATOMIC_PROMOTION":
            continue
        cand = str(r.get("milestone_id") or r.get("milestone") or "").strip()
        if cand and cand not in _DEFAULT_ANCHOR_MILESTONES:
            ts_ns = _stop_parse_iso_ns(r)
            if ts_ns > promo_ts or (ts_ns == 0 and not promo_mid):
                promo_mid, promo_ts = cand, ts_ns
    return promo_mid, promo_ts


def _scan_global_anchor_meta(
    root: Path, valid_cid: str, default_turn: int, max_active_turn: int, found_turn: bool, turn_val: int
) -> Tuple[str, int, str, bool, int]:
    glob_recs = _stop_read_tail_dicts(root / "nk_tracking" / "anchor" / "session_anchor.jsonl", 65536)
    if not glob_recs:
        return "", 0, "", found_turn, turn_val
    last_g = glob_recs[-1]
    found_turn, turn_val = _extract_global_turn(last_g, valid_cid, default_turn, max_active_turn, found_turn, turn_val)
    glob_latest_mid = str(last_g.get("milestone_id") or last_g.get("milestone") or "").strip()
    promo_mid, promo_ts = _find_latest_promo_mid(glob_recs)
    return promo_mid, promo_ts, glob_latest_mid, found_turn, turn_val


def _select_anchor_mid(
    local_non_def: str, local_non_def_ts: int, local_mid: str, local_ts: int,
    promo_mid: str, promo_ts: int, glob_latest_mid: str,
) -> str:
    if local_non_def:
        prefer_promo = promo_mid and promo_ts > 0 and (local_non_def_ts <= 0 or promo_ts > local_non_def_ts)
        return promo_mid if prefer_promo else local_non_def
    if promo_mid and (local_ts <= 0 or promo_ts >= local_ts or local_mid in _DEFAULT_ANCHOR_MILESTONES):
        return promo_mid
    return _pick_fallback_mid(glob_latest_mid, local_mid)


def _sanitize_anchor_conv_id(conv_id: Optional[str]) -> str:
    cid_raw = conv_id.strip() if isinstance(conv_id, str) else ""
    if not cid_raw or cid_raw.lower() == "auto" or cid_raw.startswith("default_"):
        return ""
    return cid_raw if _SAFE_CONV_ID_RE.fullmatch(cid_raw) else ""


def _stop_read_anchor_meta(
    roots: Sequence[Path], payload: Dict[str, Any], conv_id: Optional[str] = None, default_turn: int = 1
) -> Tuple[str, int]:
    """Estrae milestone_id (con fallback 2PC_ATOMIC_PROMOTION) e turn dall'ancora."""
    mid = str(payload.get("milestoneId") or payload.get("milestone_id") or os.environ.get("NK_MILESTONE_ID") or "").strip()
    turn_val = 0 if default_turn == 0 else 1
    max_active_turn = 4 if default_turn == 0 else 5
    found_turn = False
    valid_cid = _sanitize_anchor_conv_id(conv_id)

    for root in roots:
        local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val = _scan_session_anchor_meta(
            root, valid_cid, max_active_turn, found_turn, turn_val
        )
        promo_mid, promo_ts, glob_latest_mid, found_turn, turn_val = _scan_global_anchor_meta(
            root, valid_cid, default_turn, max_active_turn, found_turn, turn_val
        )
        if not mid:
            mid = _select_anchor_mid(local_non_def, local_non_def_ts, local_mid, local_ts, promo_mid, promo_ts, glob_latest_mid)
        if mid and (found_turn or not valid_cid):
            break
    return mid or "NK-ACS-AUTO", turn_val


def _stop_pick_acs(data: Any, prof: str) -> Optional[Dict[str, Any]]:
    """Estrae autonomous_context_shield per profilo con fallback sicuro."""
    if not isinstance(data, dict):
        return None
    profiles = data.get("profiles")
    if isinstance(profiles, dict):
        for key in dict.fromkeys((prof, "generation", "carbon", "neon")):
            cand = profiles.get(key)
            if isinstance(cand, dict) and isinstance(cand.get("autonomous_context_shield"), dict):
                return cand["autonomous_context_shield"]
    acs = data.get("autonomous_context_shield")
    return acs if isinstance(acs, dict) else None
