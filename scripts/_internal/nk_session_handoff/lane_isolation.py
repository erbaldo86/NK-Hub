# -*- coding: utf-8 -*-
"""Primitive pure-leaf di isolamento lane e sessione per nk_session_handoff."""

from __future__ import annotations

import contextlib
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Union

from _internal.nk_common.commit_train_store import read_commit_train_head
from _internal.nk_common.io import atomic_write_bytes
from _internal.nk_common.lane_paths import strip_staging_rel_parts
from _internal.nk_common.lane_registry import list_active_lanes, verify_lane_access
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import get_named_mutex_name

_FASTGUARD_PROTECT_TTL_SEC: float = 3600.0


def _atomic_write_checked(target: Path, payload_bytes: bytes, label: str) -> Path:
    if is_reparse_entry(target) or is_reparse_entry(target.parent):
        raise OSError(f"{label} ({target}): Reparse point vietato")
    resolved = target.resolve()
    ok, err = atomic_write_bytes(resolved, payload_bytes, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"{label} ({resolved}): {err}")
    return resolved


def write_session_isolated_files(
    root: Union[str, Path], sess_dir: Optional[Path], filename: str,
    payload_bytes: bytes, latest_file: Optional[Path] = None,
    *, already_locked: bool = False,
) -> Optional[Path]:
    """Scrive atomicamente in sessions/<cid>/<filename> e aggiorna latest_file sotto NK_HandoffState."""
    mutex_name = get_named_mutex_name(Path(root).resolve(), "Global\\NK_HandoffState", chars=16)
    sess_written: Optional[Path] = None
    lock_ctx = contextlib.nullcontext() if already_locked else FailClosedNamedMutex(mutex_name, wait_ms=2000)
    with lock_ctx:
        if sess_dir is not None:
            sess_written = _atomic_write_checked(Path(sess_dir) / filename, payload_bytes, "Scrittura isolata sessione fallita")
        if latest_file is not None:
            _atomic_write_checked(Path(latest_file), payload_bytes, "Scrittura puntatore handoff fallita")
    return sess_written


def _cid_in_lane_record(rec: Mapping[str, Any], clean_cid: str) -> bool:
    """True se clean_cid possiede o e autorizzato sul record lane attivo."""
    if rec.get("active") is not True:
        return False
    if clean_cid in (rec.get("owner_cid"), rec.get("parent_cid"), rec.get("claimed_by")):
        return True
    return clean_cid in (rec.get("authorized_cids") or ()) or clean_cid in (rec.get("child_cids") or ())


def _has_active_lane_for_cid(root_res: Path, clean_cid: str) -> bool:
    try:
        lanes = list_active_lanes(root_res, redact_owner=False)
    except (OSError, ValueError, TimeoutError):
        return False
    return any(isinstance(rec, dict) and _cid_in_lane_record(rec, clean_cid) for rec in lanes.values())


def is_session_dir_protected(
    root: Union[str, Path], cid: str, sess_path: Optional[Union[str, Path]] = None
) -> bool:
    """True se cid possiede/autorizzato su una lane attiva o ha fastguard_<cid>.json recente (<3600s)."""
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
            if fg_file.is_file() and (now_ts - fg_file.stat().st_mtime) < _FASTGUARD_PROTECT_TTL_SEC:
                return True
        except OSError:
            continue
    return False


def classify_lane_staging_rel(
    repo_root: Union[str, Path], rel_sub: str, own_cids: Iterable[str]
) -> Optional[str]:
    """Classifica percorsi .staging/lanes/<id>/... senza degradarli per scrittori concorrenti."""
    norm = str(rel_sub or "").replace("\\", "/").lstrip("/")
    if norm.lower().startswith(".staging/"):
        norm = norm[len(".staging/") :]
    parts = [p for p in norm.split("/") if p]
    if not parts or parts[0].lower() != "lanes":
        return None
    if len(parts) < 3:
        return "EXTERNAL_CONCURRENT"
    lane_id, root_res = parts[1], Path(repo_root).resolve()
    for cid in own_cids:
        try:
            if verify_lane_access(root_res, lane_id, cid)[0]:
                return "OWN_SESSION"
        except (OSError, ValueError, PermissionError, TimeoutError):
            continue
    return "EXTERNAL_CONCURRENT"


def resolve_lane_prod_counterpart(repo_root: Union[str, Path], rel_sub: str) -> Path:
    """Risolve il file di produzione reale rimuovendo eventuale prefisso lanes/<id>/."""
    base = Path(repo_root).resolve()
    raw_parts = tuple(p for p in Path(str(rel_sub or "").replace("\\", "/").lstrip("/")).parts if p not in ("", "."))
    probe_parts = raw_parts if (raw_parts and raw_parts[0].lower() == ".staging") else (".staging", *raw_parts)
    _, clean_parts, _ = strip_staging_rel_parts(probe_parts)
    if not clean_parts or ".." in clean_parts:
        return base
    cand = (base.joinpath(*clean_parts)).resolve()
    return cand if cand.is_relative_to(base) else base


def _has_anchor_commit_mismatch(
    rec: Mapping[str, Any], head_seq: int, head_hash: str
) -> bool:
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
        return {"coherent": False, "status": "UNREADABLE", "head_seq": 0, "head_record_hash": "", "error": str(exc)}
    head_seq = int(head.get("seq", 0) or 0)
    head_hash = str(head.get("last_record_hash") or "").strip()
    rec = anchor_rec if isinstance(anchor_rec, Mapping) else {}
    coherent = not _has_anchor_commit_mismatch(rec, head_seq, head_hash)
    status = "DRIFT" if not coherent else ("GENESIS" if head_seq == 0 else "COHERENT")
    return {
        "coherent": coherent, "status": status, "head_seq": head_seq, "head_record_hash": head_hash,
        "last_batch_id": str(head.get("last_batch_id") or "").strip(),
        "last_lane_id": str(head.get("last_lane_id") or "").strip(),
    }
