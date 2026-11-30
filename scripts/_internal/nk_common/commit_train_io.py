# -*- coding: utf-8 -*-
"""Helper I/O, migrazione legacy->NVMe e repair history/head per commit_train_store (pure stdlib)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.commit_train_crypto import (
    _build_head_from_entry,
    resolve_commit_train_paths,
    resolve_legacy_commit_train_paths,
    verify_commit_train_signature,
)
from _internal.nk_common.io import atomic_write_bytes, atomic_write_json, win_long_path
from _internal.nk_common.staging_manifest import is_reparse_entry


def _has_store_files(head_p: Path, hist_p: Path) -> bool:
    return head_p.is_file() or hist_p.is_file()


def _effective_read_paths(resolved_root: Path) -> Tuple[Path, Path, Path]:
    nvme_dir, nvme_head, nvme_hist = resolve_commit_train_paths(resolved_root)
    if _has_store_files(nvme_head, nvme_hist):
        return nvme_dir, nvme_head, nvme_hist
    leg_dir, leg_head, leg_hist = resolve_legacy_commit_train_paths(resolved_root)
    if _has_store_files(leg_head, leg_hist):
        return leg_dir, leg_head, leg_hist
    return nvme_dir, nvme_head, nvme_hist


def _copy_and_verify_file(src_p: Path, dst_p: Path) -> None:
    src_bytes = win_long_path(src_p).read_bytes()
    src_sha = hashlib.sha256(src_bytes).hexdigest()
    ok_w, err_w = atomic_write_bytes(
        dst_p, src_bytes, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry
    )
    if not ok_w or is_reparse_entry(dst_p):
        raise OSError(f"Migrazione atomica commit_train fallita su {dst_p}: {err_w}")
    dst_sha = hashlib.sha256(win_long_path(dst_p).read_bytes()).hexdigest()
    if dst_sha != src_sha:
        raise OSError(f"Verifica SHA-256 post-migrazione fallita su {dst_p}: {dst_sha} != {src_sha}")


def _migrate_legacy_to_nvme_unlocked(resolved_root: Path) -> Tuple[Path, Path, Path]:
    nvme_dir, nvme_head, nvme_hist = resolve_commit_train_paths(resolved_root)
    if _has_store_files(nvme_head, nvme_hist):
        return nvme_dir, nvme_head, nvme_hist
    _leg_dir, leg_head, leg_hist = resolve_legacy_commit_train_paths(resolved_root)
    if not _has_store_files(leg_head, leg_hist):
        return nvme_dir, nvme_head, nvme_hist
    nvme_dir.mkdir(parents=True, exist_ok=True)
    for src_p, dst_p in ((leg_hist, nvme_hist), (leg_head, nvme_head)):
        if src_p.is_file():
            _copy_and_verify_file(src_p, dst_p)
    return nvme_dir, nvme_head, nvme_hist


def _read_last_history_entry(history_path: Path) -> Optional[Dict[str, Any]]:
    if not history_path.is_file():
        return None
    try:
        with open(win_long_path(history_path), "rb") as fh:
            fh.seek(0, os.SEEK_END)
            if (size := fh.tell()) <= 0:
                return None
            fh.seek(start := max(0, size - 8192))
            chunk = fh.read(8192)
    except OSError:
        return None
    if start > 0:
        if (nl_idx := chunk.find(b"\n")) < 0:
            return None
        chunk = chunk[nl_idx + 1 :]
    for raw_line in reversed(chunk.decode("utf-8-sig", errors="replace").splitlines()):
        if (clean := raw_line.strip()):
            try:
                return obj if isinstance((obj := json.loads(clean)), dict) else None
            except ValueError:
                return None
    return None


def _parse_history_line_unlocked(
    line: str, idx: int, last_idx: int, history_path: Path, allow_torn_tail: bool
) -> Optional[Dict[str, Any]]:
    if not (clean := line.strip()):
        return None
    try:
        obj = json.loads(clean)
    except ValueError:
        if allow_torn_tail and (idx - 1) == last_idx and not line.endswith("\n"):
            return None
        raise
    if not isinstance(obj, dict):
        raise ValueError(f"Riga non oggetto JSON in {history_path}:{idx}")
    return obj


def _load_history_entries_unlocked(history_path: Path, *, allow_torn_tail: bool = False) -> List[Dict[str, Any]]:
    if not history_path.exists():
        return []
    lines = win_long_path(history_path).read_text(encoding="utf-8-sig").splitlines(keepends=True)
    last_idx = max((i for i, ln in enumerate(lines) if ln.strip()), default=-1)
    entries: List[Dict[str, Any]] = []
    for idx, line in enumerate(lines, start=1):
        if (obj := _parse_history_line_unlocked(line, idx, last_idx, history_path, allow_torn_tail)) is not None:
            entries.append(obj)
    return entries


def _head_needs_crash_repair(h12: str, head_path: Path, last_seq: int, key_bytes: bytes) -> bool:
    if not head_path.exists():
        return True
    try:
        data = json.loads(win_long_path(head_path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return True
    if not isinstance(data, dict) or isinstance(data.get("seq"), bool) or not isinstance(data.get("seq"), int) or int(data["seq"]) < 0:
        return True
    if str(data.get("repo_hash12") or "") != h12 or int(data["seq"]) >= last_seq:
        return False
    return True if (int(data["seq"]) == 0 and not data.get("hmac_sha256")) else verify_commit_train_signature(data, key_bytes)


def _maybe_repair_head_unlocked(
    h12: str, head_path: Path, entries: List[Dict[str, Any]], key_bytes: bytes
) -> Optional[Dict[str, Any]]:
    if not entries:
        return None
    last = entries[-1]
    if int(last.get("seq", 0)) <= 0 or not _head_needs_crash_repair(h12, head_path, int(last.get("seq", 0)), key_bytes):
        return None
    repaired = _build_head_from_entry(h12, last, key_bytes)
    ok_w, err_w = atomic_write_json(head_path, repaired, indent=2, ensure_ascii=False, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok_w:
        raise OSError(f"Riparazione atomica head.json fallita: {err_w}")
    return repaired
