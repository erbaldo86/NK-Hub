# -*- coding: utf-8 -*-
# [ROLE]: Anchor JSONL atomic rotation, append, and FSM checkpoint resume engine.
"""Gestione I/O, rotazione atomica e ripristino checkpoint FSM di session_anchor.jsonl."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.io import is_reparse_entry

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_PARENT_MODS = ("_internal.nk_session_handoff", "scripts._internal.nk_session_handoff")
_ORIG_IS_REPARSE_ENTRY = is_reparse_entry
ANCHOR_MAX_LINES: int = 200
ANCHOR_MAX_BYTES: int = 131072


def _c() -> Any:
    from _internal.nk_session_handoff import constants as mod

    return mod


def _ss() -> Any:
    from _internal.nk_session_handoff import session_state as mod

    return mod


def _he() -> Any:
    from _internal.nk_session_handoff import handoff_engine as mod

    return mod


def _eff_ws_root() -> Path:
    return Path(resolve_facade_attr(_FACADES, "_workspace_root", _c()._workspace_root)).resolve()


def _select_rotated_anchor_lines(
    existing: List[str],
    line_b: int,
    eff_lines: int,
    eff_bytes: int,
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
    reparse_fn = (
        is_reparse_entry
        if is_reparse_entry is not _ORIG_IS_REPARSE_ENTRY
        else resolve_facade_attr(_PARENT_MODS, "is_reparse_entry", is_reparse_entry)
    )
    if reparse_fn(path) or reparse_fn(path.parent):
        raise OSError(f"Reparse point detected on anchor path: {path}")


def _archive_evicted_anchor_lines(dst: Path, evicted: List[str]) -> None:
    if not evicted:
        return
    arch_p = dst.parent / "archive" / f"{dst.stem}_archive.jsonl"
    _assert_anchor_path_safe(dst)
    _assert_anchor_path_safe(arch_p)
    arch_p.parent.mkdir(parents=True, exist_ok=True)
    _assert_anchor_path_safe(arch_p)
    needs_nl = (
        arch_p.is_file() and arch_p.stat().st_size > 0 and not arch_p.read_bytes().endswith(b"\n")
    )
    with open(arch_p, "a", encoding="utf-8", newline="\n") as afh:
        if needs_nl:
            afh.write("\n")
        afh.write("\n".join(evicted) + "\n")
        afh.flush()
        os.fsync(afh.fileno())


def _write_anchor_line_with_rotation(
    dst: Path,
    line_stripped: str,
    max_lines: int = ANCHOR_MAX_LINES,
    max_bytes: int = ANCHOR_MAX_BYTES,
) -> None:
    """
    Appende line_stripped su dst ruotando atomicamente su >= max_lines o > max_bytes senza perdere
    record validi.
    """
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
        existing = [
            ln.rstrip("\r")
            for ln in raw_bytes.decode("utf-8-sig", errors="replace").split("\n")
            if ln.strip()
        ]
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
        _write_anchor_line_with_rotation(
            dst, line_stripped, max_lines=ANCHOR_MAX_LINES, max_bytes=ANCHOR_MAX_BYTES
        )
        return True


def _append_anchor_record(
    record: Dict[str, Any],
    target_root: Path,
    conversation_id: Optional[str],
    *,
    already_locked: bool = False,
    session_only: bool = False,
) -> Dict[str, Any]:
    """Appende atomicamente un record JSONL in session_anchor.jsonl con isolamento opzionale per
    sessione.
    """
    ss = _ss()
    anchor_file = target_root / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    sess_dir = _c().resolve_session_tracking_dir(target_root, conversation_id)
    line_stripped = json.dumps(record, ensure_ascii=False)
    targets = (
        [sess_dir / "session_anchor.jsonl"]
        if (session_only and sess_dir is not None)
        else ([anchor_file] + ([sess_dir / "session_anchor.jsonl"] if sess_dir is not None else []))
    )
    lock_ctx = (
        contextlib.nullcontext()
        if already_locked
        else ss.Win32NamedMutex(
            ss.get_handoff_state_mutex_name(target_root), timeout_ms=2000, is_path=False
        )
    )
    with lock_ctx:
        wrote_flags = [_write_single_anchor_target(dst, record, line_stripped) for dst in targets]
        ss.prune_session_tracking_dirs(
            target_root,
            active_conversation_id=conversation_id,
            max_sessions=ss.SESSION_RETENTION_LIMIT,
        )
    wrote_any = any(wrote_flags)
    out = {
        **record,
        "status": "RECORDED" if wrote_any else "DEDUP_SKIPPED",
        "deduplicated": not wrote_any,
        "passed": True,
        "anchor_path": str(targets[0]),
    }
    if sess_dir is not None:
        out["session_anchor_path"] = str(sess_dir / "session_anchor.jsonl")
    return out


def _resolve_anchor_file_path(target_root: Path, conversation_id: Optional[str]) -> Path:
    sess_dir = _c().resolve_session_tracking_dir(target_root, conversation_id)
    sess_anchor = (sess_dir / "session_anchor.jsonl") if sess_dir is not None else None
    return (
        sess_anchor
        if (sess_anchor is not None and sess_anchor.is_file())
        else (target_root / "nk_tracking" / "anchor" / "session_anchor.jsonl")
    )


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


def resume_from_anchor(
    root: Optional[Path] = None,
    conversation_id: Optional[str] = None,
    state_sha256_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Ripristina l'ultimo checkpoint FSM da session_anchor.jsonl via backscan 64KB."""
    consts, ss = _c(), _ss()
    target_root = Path(root).resolve() if root is not None else _eff_ws_root()
    last_cp, corrupted = _scan_last_fsm_checkpoint(
        _resolve_anchor_file_path(target_root, conversation_id)
    )
    if corrupted:
        return consts._drift_response(gate_status="CORRUPTED")
    if last_cp is None:
        return consts._drift_response(gate_status="MISSING")
    parsed_turn, valid_turn = _parse_checkpoint_turn(last_cp)
    if not valid_turn:
        return consts._drift_response(
            turn=parsed_turn,
            gate_status="INVALID_TURN",
            milestone_id=str(last_cp.get("milestone_id", "")),
        )
    current_sha256, saved_sha256 = (
        state_sha256_override or ss._compute_workspace_state_sha256(target_root),
        str(last_cp.get("state_sha256", "")).strip(),
    )
    verified = bool(saved_sha256) and (current_sha256 == saved_sha256)
    return {
        "status": "RESUMED" if verified else "DRIFT_DETECTED",
        "passed": verified,
        "verified": verified,
        "state_drift": not verified,
        "turn": parsed_turn,
        "turn_phase": f"TURN_{parsed_turn}",
        "gate_status": str(last_cp.get("gate_status", "")),
        "milestone_id": str(last_cp.get("milestone_id", "")),
        "milestone_ts_ns": consts._parse_ts_ns_value(
            last_cp.get("timestamp") or last_cp.get("ts") or last_cp.get("timestamp_ns")
        ),
        "state_sha256": current_sha256,
        "expected_state_sha256": saved_sha256,
        "commit_train_status": _he().verify_anchor_commit_train_coherence(target_root, last_cp),
    }


__all__ = [
    "ANCHOR_MAX_BYTES",
    "ANCHOR_MAX_LINES",
    "_append_anchor_record",
    "_archive_evicted_anchor_lines",
    "_assert_anchor_path_safe",
    "_eff_ws_root",
    "_parse_checkpoint_turn",
    "_resolve_anchor_file_path",
    "_scan_last_fsm_checkpoint",
    "_select_rotated_anchor_lines",
    "_write_anchor_line_with_rotation",
    "_write_single_anchor_target",
    "resume_from_anchor",
]
