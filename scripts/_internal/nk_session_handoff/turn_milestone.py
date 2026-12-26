# -*- coding: utf-8 -*-
# [ROLE]: Isolated FSM turn and milestone resolver across session_anchor, 2PC, and PATCH_NOTES.
"""Risoluzione turno FSM e milestone isolati da session_anchor, 2PC e PATCH_NOTES per
nk_session_handoff.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from _internal.nk_session_handoff import resume_from_anchor
from _internal.nk_session_handoff.constants import (
    DEFAULT_MILESTONE_ID,
    _extract_patch_notes_milestone,
    _is_fsm_checkpoint_rec,
    _is_meaningful_milestone,
    _iter_anchor_lines_reversed,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.ecosystem_scanner import (
    _clean_str,
    _load_json_dict,
    _read_tail_lines,
)
from _internal.nk_session_handoff.session_state import _parse_ts_ns_value


def _extract_2pc_promo_candidate(raw_ln: str) -> Optional[Tuple[str, int]]:
    rec = _load_json_dict(raw_ln)
    if (
        rec is None
        or _clean_str(rec.get("event") or rec.get("event_type")) != "2PC_ATOMIC_PROMOTION"
    ):
        return None
    ms = _clean_str(rec.get("milestone_id") or rec.get("milestone"))
    if not _is_meaningful_milestone(ms):
        return None
    return ms, _parse_ts_ns_value(rec.get("timestamp") or rec.get("ts") or rec.get("timestamp_ns"))


def _read_latest_2pc_promotion_milestone(target_root: Path) -> Tuple[str, int]:
    """Estrae l'ultimo milestone 2PC_ATOMIC_PROMOTION dalla coda dell'ancora globale."""
    anchor_file = Path(target_root).resolve() / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    best_ms, best_ts, seen_no_ts = "", 0, False
    for raw_ln in reversed(_read_tail_lines(anchor_file, max_bytes=65536)):
        if (cand := _extract_2pc_promo_candidate(raw_ln)) is None:
            continue
        ms, ts_ns = cand
        if ts_ns > best_ts:
            best_ms, best_ts = ms, ts_ns
        elif ts_ns == 0 and not best_ms and not seen_no_ts:
            best_ms, seen_no_ts = ms, True
    return best_ms, best_ts


def _resolve_own_anchor_milestone_with_ts(own_anchor: Optional[Path]) -> Tuple[str, int]:
    """Estrae (milestone_id, timestamp_ns) dell'ultimo record significativo nell'ancora locale."""
    if own_anchor is None or not own_anchor.is_file():
        return "", 0
    for raw_ln in reversed(_read_tail_lines(own_anchor, max_bytes=32768)):
        if (rec := _load_json_dict(raw_ln)) is not None and _is_meaningful_milestone(
            cand_ms := (rec.get("milestone_id") or rec.get("milestone"))
        ):
            return str(cand_ms).strip(), _parse_ts_ns_value(
                rec.get("timestamp") or rec.get("ts") or rec.get("timestamp_ns")
            )
    return "", 0


def _resolve_own_anchor_milestone(own_anchor: Optional[Path]) -> str:
    return _resolve_own_anchor_milestone_with_ts(own_anchor)[0]


def _extract_matching_global_turn(
    rec: Dict[str, Any], cid: str, norm_mode: str, proj_state_sha: str
) -> int:
    if _clean_str(rec.get("conversation_id")) != cid:
        return 0
    rt = rec.get("turn", 0)
    if not isinstance(rt, int) or isinstance(rt, bool) or not (1 <= rt <= 5):
        return 0
    saved_sha = _clean_str(rec.get("state_sha256"))
    return (
        rt
        if (norm_mode == "ACTIVE_CONTINUATION" or (saved_sha and saved_sha == proj_state_sha))
        else 0
    )


def _resolve_turn_from_global_anchor(
    proj_res: Path, cid: str, norm_mode: str, proj_state_sha: str
) -> int:
    global_anchor = proj_res / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    if not cid or not global_anchor.is_file():
        return 0
    for raw_ln in _iter_anchor_lines_reversed(global_anchor):
        try:
            rec = json.loads(raw_ln)
        except (ValueError, TypeError, json.JSONDecodeError):
            break
        if isinstance(rec, dict) and _is_fsm_checkpoint_rec(rec):
            return _extract_matching_global_turn(rec, cid, norm_mode, proj_state_sha)
    return 0


def _resolve_turn_val(
    proj_res: Path,
    cid: str,
    norm_mode: str,
    proj_state_sha: str,
    explicit_turn: Optional[int],
    own_res: Optional[Mapping[str, Any]],
    own_exists: bool,
) -> int:
    if explicit_turn is not None:
        return explicit_turn
    if (
        own_res is not None
        and own_res.get("status") in ("RESUMED", "DRIFT_DETECTED")
        and 1 <= (raw_t := int(own_res.get("turn", 0))) <= 5
    ):
        return raw_t
    return (
        0
        if own_exists
        else _resolve_turn_from_global_anchor(proj_res, cid, norm_mode, proj_state_sha)
    )


def _is_patch_notes_older(proj_res: Path, pn_head: Mapping[str, Any], latest_ts: int) -> bool:
    try:
        return (
            proj_res / str(pn_head.get("rel_path") or "nk_genome/PATCH_NOTES.md")
        ).stat().st_mtime_ns < latest_ts
    except OSError:
        return True


def _resolve_latest_ms_and_ts(latest_data: Mapping[str, Any]) -> Tuple[str, int, bool]:
    latest_ms = _clean_str(latest_data.get("milestone"))
    latest_man = (
        latest_data.get("manifest") if isinstance(latest_data.get("manifest"), Mapping) else {}
    )
    latest_ts = _parse_ts_ns_value(latest_man.get("timestamp") or latest_data.get("timestamp"))
    return latest_ms, latest_ts, (_is_meaningful_milestone(latest_ms) and latest_ts > 0)


def _pick_pn_or_latest(
    proj_res: Path,
    pn_head: Mapping[str, Any],
    pn_ms: str,
    latest_ms: str,
    latest_ts: int,
    latest_ok: bool,
) -> str:
    return (
        latest_ms if (latest_ok and _is_patch_notes_older(proj_res, pn_head, latest_ts)) else pn_ms
    )


def _should_use_pn_milestone(
    proj_res: Path, pn_head: Mapping[str, Any], pn_ms: str, promo_ms: str, promo_ts: int
) -> bool:
    return bool(pn_ms) and (
        not promo_ms or promo_ts <= 0 or not _is_patch_notes_older(proj_res, pn_head, promo_ts)
    )


def _resolve_milestone_from_promo_or_pn(
    proj_res: Path, primary_snap: Mapping[str, Any], latest_data: Mapping[str, Any]
) -> str:
    promo_ms, promo_ts = _read_latest_2pc_promotion_milestone(proj_res)
    pn_head = (
        primary_snap.get("patch_notes_head")
        if isinstance(primary_snap.get("patch_notes_head"), Mapping)
        else {}
    )
    pn_ms = _extract_patch_notes_milestone(pn_head)
    latest_ms, latest_ts, latest_ok = _resolve_latest_ms_and_ts(latest_data)
    if _should_use_pn_milestone(proj_res, pn_head, pn_ms, promo_ms, promo_ts):
        return _pick_pn_or_latest(proj_res, pn_head, pn_ms, latest_ms, latest_ts, latest_ok)
    if promo_ms:
        return latest_ms if (latest_ok and (promo_ts <= 0 or latest_ts > promo_ts)) else promo_ms
    return latest_ms if _is_meaningful_milestone(latest_ms) else DEFAULT_MILESTONE_ID


def _prefer_newer_promo(proj_res: Path, cand_ms: str, cand_ts_ns: int) -> str:
    """Restituisce l'ultimo milestone 2PC se piu recente del candidato di sessione."""
    promo_ms, promo_ts = _read_latest_2pc_promotion_milestone(proj_res)
    if promo_ms and promo_ts > 0 and (cand_ts_ns <= 0 or promo_ts > cand_ts_ns):
        return promo_ms
    return cand_ms


def _resolve_turn_and_milestone(
    proj_res: Path,
    cid: str,
    norm_mode: str,
    proj_state_sha: str,
    primary_snap: Mapping[str, Any],
    latest_data: Mapping[str, Any],
    explicit_ms: Optional[str],
    explicit_turn: Optional[int],
) -> Tuple[int, str, str]:
    """Risolve turno isolato per CID e milestone senza contaminazione da altre sessioni."""
    sess_dir = resolve_session_tracking_dir(proj_res, cid)
    own_anchor = (sess_dir / "session_anchor.jsonl") if sess_dir is not None else None
    own_exists = own_anchor is not None and own_anchor.is_file()
    own_res = (
        resume_from_anchor(root=proj_res, conversation_id=cid, state_sha256_override=proj_state_sha)
        if own_exists
        else None
    )
    turn_val = _resolve_turn_val(
        proj_res, cid, norm_mode, proj_state_sha, explicit_turn, own_res, own_exists
    )
    turn_phase = f"TURN_{turn_val}" if 1 <= turn_val <= 5 else "IDLE_CHECKPOINT"
    if exp_ms := _clean_str(explicit_ms):
        return turn_val, turn_phase, exp_ms
    if own_res is not None and _is_meaningful_milestone(own_res.get("milestone_id")):
        return (
            turn_val,
            turn_phase,
            _prefer_newer_promo(
                proj_res,
                str(own_res["milestone_id"]).strip(),
                int(own_res.get("milestone_ts_ns") or 0),
            ),
        )
    own_ms, own_ts = _resolve_own_anchor_milestone_with_ts(own_anchor)
    if own_ms:
        return turn_val, turn_phase, _prefer_newer_promo(proj_res, own_ms, own_ts)
    return (
        turn_val,
        turn_phase,
        _resolve_milestone_from_promo_or_pn(proj_res, primary_snap, latest_data),
    )


__all__: list[str] = []
