# -*- coding: utf-8 -*-
# [ROLE]: Session-isolated atomic writes, lane protection, and anchor commit-train coherence.
"""Isolamento scritture per sessione, protezione lane/fastguard e coerenza commit-train."""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple, Union

from _internal.nk_common.commit_train_store import read_commit_train_head
from _internal.nk_common.io import atomic_write_bytes, is_reparse_entry
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, get_named_mutex_name
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_session_handoff.constants import _idle_anchor_state_key
from _internal.nk_session_handoff.ecosystem_scanner import (
    _clean_str,
    _load_json_dict,
    _read_tail_lines,
)

_FASTGUARD_PROTECT_TTL_SEC: float = 3600.0


def _is_consecutive_idle_duplicate(dst: Path, record: Mapping[str, Any]) -> bool:
    """Verifica se l'ultima riga valida di dst e' un auto_checkpoint_idle identico per stato/SHA."""
    if _clean_str(record.get("event") or record.get("event_type")) != "auto_checkpoint_idle":
        return False
    if not (tail_lines := _read_tail_lines(dst, max_bytes=32768)):
        return False
    if (last_rec := _load_json_dict(tail_lines[-1])) is None or _clean_str(
        last_rec.get("event") or last_rec.get("event_type")
    ) != "auto_checkpoint_idle":
        return False
    return _idle_anchor_state_key(last_rec) == _idle_anchor_state_key(record)


def _entry_mtime_ns(item: os.DirEntry[str], default_ns: int = 0) -> int:
    """Restituisce st_mtime_ns di una DirEntry gestendo errori OS in modo piatto."""
    try:
        return item.stat(follow_symlinks=False).st_mtime_ns
    except OSError:
        return default_ns


def _dir_latest_activity_ns(dir_path: Path, base_mtime_ns: int) -> int:
    """Calcola il timestamp piu' recente tra la directory e i suoi artefatti diretti."""
    best_ns = base_mtime_ns
    try:
        with os.scandir(dir_path) as it:
            items = list(it)
    except OSError:
        return best_ns
    for item in items:
        best_ns = max(best_ns, _entry_mtime_ns(item, best_ns))
    return best_ns


def _scan_session_dir_candidate(
    entry: os.DirEntry[str], sessions_dir: Path
) -> Optional[Tuple[int, str, Path]]:
    """Valuta una singola directory in nk_tracking/sessions/ restituendo (mtime_ns, name, path)."""
    try:
        if not entry.is_dir(follow_symlinks=False):
            return None
        entry_res = Path(entry.path).resolve()
        if not entry_res.is_relative_to(sessions_dir):
            return None
        act_ns = _dir_latest_activity_ns(entry_res, entry.stat(follow_symlinks=False).st_mtime_ns)
        return (act_ns, entry.name, entry_res)
    except OSError:
        return None


def _select_retained_session_names(
    candidates: List[Tuple[int, str, Path]],
    active_conversation_id: Optional[str],
    max_sessions: int,
) -> Set[str]:
    """Seleziona fino a max_sessions nomi sessione da preservare inclusa quella attiva."""
    keep_names: Set[str] = set()
    active_clean = str(active_conversation_id or "").strip()
    if active_clean and any(row[1] == active_clean for row in candidates):
        keep_names.add(active_clean)
    for _, name, _ in candidates:
        if len(keep_names) >= max_sessions:
            break
        keep_names.add(name)
    return keep_names


def _atomic_write_checked(target: Path, payload_bytes: bytes, label: str) -> Path:
    if is_reparse_entry(target) or is_reparse_entry(target.parent):
        raise OSError(f"{label} ({target}): Reparse point vietato")
    resolved = target.resolve()
    ok, err = atomic_write_bytes(
        resolved, payload_bytes, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry
    )
    if not ok:
        raise OSError(f"{label} ({resolved}): {err}")
    return resolved


def write_session_isolated_files(
    root: Union[str, Path],
    sess_dir: Optional[Path],
    filename: str,
    payload_bytes: bytes,
    latest_file: Optional[Path] = None,
    *,
    already_locked: bool = False,
) -> Optional[Path]:
    """
    Scrive atomicamente in sessions/<cid>/<filename> e aggiorna latest_file sotto NK_HandoffState.
    """
    mutex_name = get_named_mutex_name(Path(root).resolve(), "Global\\NK_HandoffState", chars=16)
    sess_written: Optional[Path] = None
    lock_ctx = (
        contextlib.nullcontext()
        if already_locked
        else FailClosedNamedMutex(mutex_name, wait_ms=2000)
    )
    with lock_ctx:
        if sess_dir is not None:
            sess_written = _atomic_write_checked(
                Path(sess_dir) / filename, payload_bytes, "Scrittura isolata sessione fallita"
            )
        if latest_file is not None:
            _atomic_write_checked(
                Path(latest_file), payload_bytes, "Scrittura puntatore handoff fallita"
            )
    return sess_written


def _cid_in_lane_record(rec: Mapping[str, Any], clean_cid: str) -> bool:
    """True se clean_cid possiede o e autorizzato sul record lane attivo."""
    if rec.get("active") is not True:
        return False
    if clean_cid in (rec.get("owner_cid"), rec.get("parent_cid"), rec.get("claimed_by")):
        return True
    return clean_cid in (rec.get("authorized_cids") or ()) or clean_cid in (
        rec.get("child_cids") or ()
    )


def _has_active_lane_for_cid(root_res: Path, clean_cid: str) -> bool:
    try:
        lanes = list_active_lanes(root_res, redact_owner=False)
    except (OSError, ValueError, TimeoutError):
        return False
    return any(
        isinstance(rec, dict) and _cid_in_lane_record(rec, clean_cid) for rec in lanes.values()
    )


def is_session_dir_protected(
    root: Union[str, Path], cid: str, sess_path: Optional[Union[str, Path]] = None
) -> bool:
    """
    True se cid possiede/autorizzato su una lane attiva o ha fastguard_<cid>.json recente (<3600s).
    """
    _ = sess_path
    clean_cid = str(cid or "").strip()
    if not clean_cid or clean_cid.lower() == "auto" or clean_cid.startswith("default_"):
        return False
    if _has_active_lane_for_cid(Path(root).resolve(), clean_cid):
        return True
    now_ts = time.time()
    for cand_dir in iter_hooks_temp_dir_candidates():
        fg_file = cand_dir / f"fastguard_{clean_cid}.json"
        try:
            if (
                fg_file.is_file()
                and (now_ts - fg_file.stat().st_mtime) < _FASTGUARD_PROTECT_TTL_SEC
            ):
                return True
        except OSError:
            continue
    return False


def _has_anchor_commit_mismatch(rec: Mapping[str, Any], head_seq: int, head_hash: str) -> bool:
    raw_seq = rec.get("commit_train_seq") if "commit_train_seq" in rec else rec.get("seq")
    if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) and raw_seq != head_seq:
        return True
    raw_hash = str(rec.get("commit_train_hash") or rec.get("last_record_hash") or "").strip()
    return bool(raw_hash and head_hash and raw_hash.lower() != head_hash.lower())


def verify_anchor_commit_train_coherence(
    root: Union[str, Path], anchor_rec: Optional[Mapping[str, Any]]
) -> Dict[str, Any]:
    """Verifica coerenza tra record ancora e head.json di commit_train_store (verify_hmac=False)."""
    try:
        head = read_commit_train_head(Path(root).resolve(), verify_hmac=False)
    except (OSError, ValueError) as exc:
        return {
            "coherent": False,
            "status": "UNREADABLE",
            "head_seq": 0,
            "head_record_hash": "",
            "error": str(exc),
        }
    head_seq = int(head.get("seq", 0) or 0)
    head_hash = str(head.get("last_record_hash") or "").strip()
    rec = anchor_rec if isinstance(anchor_rec, Mapping) else {}
    coherent = not _has_anchor_commit_mismatch(rec, head_seq, head_hash)
    status = "DRIFT" if not coherent else ("GENESIS" if head_seq == 0 else "COHERENT")
    return {
        "coherent": coherent,
        "status": status,
        "head_seq": head_seq,
        "head_record_hash": head_hash,
        "last_batch_id": str(head.get("last_batch_id") or "").strip(),
        "last_lane_id": str(head.get("last_lane_id") or "").strip(),
    }


__all__ = [
    "_FASTGUARD_PROTECT_TTL_SEC",
    "_atomic_write_checked",
    "_cid_in_lane_record",
    "_dir_latest_activity_ns",
    "_entry_mtime_ns",
    "_has_active_lane_for_cid",
    "_has_anchor_commit_mismatch",
    "_is_consecutive_idle_duplicate",
    "_scan_session_dir_candidate",
    "_select_retained_session_names",
    "is_session_dir_protected",
    "verify_anchor_commit_train_coherence",
    "write_session_isolated_files",
]
