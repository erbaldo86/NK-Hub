# -*- coding: utf-8 -*-
"""Primitive HMAC, hash-chain, chiavi e percorsi pure-stdlib per Commit Train."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from _internal.nk_common.io import win_long_path
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.staging_manifest import (
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
)
from _internal.nk_common.win32_mutex import repo_path_hash12

GENESIS_HASH: str = "0" * 64
COMMIT_TRAIN_DIR_REL: Tuple[str, str] = ("nk_tracking", "commit_train")
_TRAIN_STORE_MUTEX_WAIT_MS: int = 5000
_HMAC_KEY_MUTEX_NAME: str = "Local\\NK_CommitTrainHmacKey"


def _store_mutex_name(resolved_root: Path) -> str:
    return f"Local\\NK_CommitTrainStore_{repo_path_hash12(resolved_root)}"


def casefold_win32_rel(path_str: str) -> str:
    """Normalizza un percorso relativo in formato POSIX case-folded Win32."""
    raw = str(path_str or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/").lower()


def resolve_commit_train_hmac_key_path(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Risolve la chiave HMAC esterna Commit Train tramite SHGetFolderPathW/LOCALAPPDATA."""
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_p := os.environ.get("NK_COMMIT_TRAIN_HMAC_KEY_PATH", "").strip()):
        cand = Path(env_p).expanduser()
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "commit_train_hmac.key"
    if is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su chiave HMAC Commit Train: {cand}")
    return cand.resolve()


def _read_key_bytes(resolved: Path) -> bytes:
    if is_reparse_entry(resolved) or not resolved.is_file():
        raise ValueError(f"Chiave HMAC Commit Train assente o non valida: {resolved}")
    if not (raw := resolved.read_bytes().strip()):
        raise ValueError(f"Chiave HMAC Commit Train vuota: {resolved}")
    return raw


def _write_fd_all(fd: int, payload: bytes) -> None:
    view, written = memoryview(payload), 0
    while written < len(view):
        if (n_written := os.write(fd, view[written:])) <= 0:
            raise OSError("Short write su chiave HMAC Commit Train")
        written += n_written
    os.fsync(fd)


def _create_key_exclusive_unlocked(resolved: Path) -> None:
    win_long_path(resolved.parent).mkdir(parents=True, exist_ok=True)
    if is_reparse_entry(resolved.parent) or is_reparse_entry(resolved):
        raise OSError(f"Reparse point vietato su directory chiave Commit Train: {resolved.parent}")
    try:
        fd = os.open(
            str(win_long_path(resolved)),
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
            0o600,
        )
    except FileExistsError:
        _read_key_bytes(resolved)
        return
    try:
        _write_fd_all(fd, secrets.token_hex(32).encode("ascii"))
    finally:
        os.close(fd)


def ensure_commit_train_hmac_key(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Crea la chiave HMAC Commit Train su NVMe con mutex foglia e creazione atomica O_EXCL."""
    resolved = resolve_commit_train_hmac_key_path(key_path)
    with FailClosedNamedMutex(_HMAC_KEY_MUTEX_NAME, wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        _read_key_bytes(resolved) if resolved.exists() else _create_key_exclusive_unlocked(resolved)
        return resolved


def sign_commit_train_payload(payload: Dict[str, Any], key_bytes: bytes) -> str:
    """Calcola firma HMAC-SHA256 canonica escludendo il campo hmac_sha256."""
    return hmac.new(
        key_bytes,
        canonical_json_bytes({k: v for k, v in payload.items() if k != "hmac_sha256"}),
        hashlib.sha256,
    ).hexdigest()


def verify_commit_train_signature(payload: Dict[str, Any], key_bytes: bytes) -> bool:
    """Verifica firma HMAC-SHA256 in tempo costante."""
    sig = payload.get("hmac_sha256")
    return is_valid_sha256_hex(sig) and hmac.compare_digest(
        sign_commit_train_payload(payload, key_bytes), str(sig).lower()
    )


def compute_entry_record_hash(entry: Dict[str, Any]) -> str:
    """Calcola record_hash SHA-256 della entry escludendo record_hash e hmac_sha256."""
    return hashlib.sha256(
        canonical_json_bytes(
            {k: v for k, v in entry.items() if k not in ("record_hash", "hmac_sha256")}
        )
    ).hexdigest()


def resolve_legacy_commit_train_paths(root: Union[str, Path]) -> Tuple[Path, Path, Path]:
    """Restituisce (train_dir, head_path, history_path) legacy in nk_tracking/commit_train."""
    train_dir = Path(root).resolve().joinpath(*COMMIT_TRAIN_DIR_REL)
    head_path, history_path = train_dir / "head.json", train_dir / "history.jsonl"
    for cand in (train_dir, head_path, history_path):
        if is_reparse_entry(cand):
            raise OSError(f"Reparse point vietato in commit_train legacy: {cand}")
    return train_dir, head_path, history_path


def resolve_commit_train_paths(root: Union[str, Path]) -> Tuple[Path, Path, Path]:
    """Restituisce (train_dir, head_path, history_path) su NVMe locale controllando reparse point."""
    resolved_root = Path(root).resolve()
    h12 = repo_path_hash12(resolved_root)
    if (env_dir := os.environ.get("NK_COMMIT_TRAIN_DIR", "").strip()):
        base_dir = Path(env_dir).expanduser()
    else:
        base_dir = resolve_local_appdata_dir() / "nk_hub" / "commit_train"
    if is_reparse_entry(base_dir):
        raise OSError(f"Reparse point vietato in commit_train base: {base_dir}")
    train_dir = base_dir.resolve() / h12
    head_path, history_path = train_dir / "head.json", train_dir / "history.jsonl"
    for cand in (train_dir, head_path, history_path):
        if is_reparse_entry(cand):
            raise OSError(f"Reparse point vietato in commit_train store: {cand}")
    return train_dir, head_path, history_path


def _genesis_head_dict(root: Union[str, Path]) -> Dict[str, Any]:
    return {
        "schema_version": "CommitTrainHeadV1",
        "repo_hash12": repo_path_hash12(Path(root).resolve()),
        "seq": 0,
        "seqlock_seq": 0,
        "seqlock_writing": False,
        "last_batch_id": "",
        "last_lane_id": "",
        "last_record_hash": GENESIS_HASH,
        "updated_at": 0.0,
        "hmac_sha256": "",
    }


def _next_even_seqlock(prev_seq: Any, entry_seq: int) -> int:
    prev_i = prev_seq if isinstance(prev_seq, int) and not isinstance(prev_seq, bool) and prev_seq >= 0 else 0
    return max(((prev_i // 2) * 2) + 2, int(entry_seq) * 2)


def _build_head_from_entry(
    h12: str, entry: Dict[str, Any], key_bytes: bytes, *, prev_seqlock_seq: Any = 0
) -> Dict[str, Any]:
    e_seq = int(entry["seq"])
    head: Dict[str, Any] = {
        "schema_version": "CommitTrainHeadV1",
        "repo_hash12": h12,
        "seq": e_seq,
        "seqlock_seq": _next_even_seqlock(prev_seqlock_seq, e_seq),
        "seqlock_writing": False,
        "last_batch_id": str(entry.get("batch_id") or ""),
        "last_lane_id": str(entry.get("lane_id") or ""),
        "last_record_hash": str(entry.get("record_hash") or ""),
        "updated_at": float(entry.get("timestamp_utc") or time.time()),
    }
    head["hmac_sha256"] = sign_commit_train_payload(head, key_bytes)
    return head


def _validate_chain_entries(
    entries: List[Dict[str, Any]], key_bytes: bytes, expected_repo_hash12: Optional[str] = None
) -> List[str]:
    errors, expected_prev = [], GENESIS_HASH
    for idx, item in enumerate(entries, start=1):
        if expected_repo_hash12 and str(item.get("repo_hash12") or "") != expected_repo_hash12:
            errors.append(f"repo_hash12 mismatch a seq={idx}")
        if item.get("seq") != idx:
            errors.append(f"seq non monotonico a riga {idx}: {item.get('seq')!r}")
        if item.get("prev_hash") != expected_prev:
            errors.append(f"prev_hash interrotto a seq={idx}")
        if item.get("record_hash") != compute_entry_record_hash(item):
            errors.append(f"record_hash manomesso a seq={idx}")
        if not verify_commit_train_signature(item, key_bytes):
            errors.append(f"hmac_sha256 non valido a seq={idx}")
        expected_prev = str(item.get("record_hash") or "")
    return errors
