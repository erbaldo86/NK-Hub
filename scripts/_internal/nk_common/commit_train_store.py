# -*- coding: utf-8 -*-
"""Store pure-stdlib hash-chained e HMAC per Commit Train (zero pydantic, zero win32_2pc_engine)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.commit_train_crypto import (  # noqa: F401
    COMMIT_TRAIN_DIR_REL, GENESIS_HASH, _HMAC_KEY_MUTEX_NAME, _TRAIN_STORE_MUTEX_WAIT_MS,
    _build_head_from_entry, _create_key_exclusive_unlocked, _genesis_head_dict, _next_even_seqlock,
    _read_key_bytes, _store_mutex_name, _validate_chain_entries, _write_fd_all, casefold_win32_rel,
    compute_entry_record_hash, ensure_commit_train_hmac_key, resolve_commit_train_hmac_key_path,
    resolve_commit_train_paths, resolve_legacy_commit_train_paths, sign_commit_train_payload,
    verify_commit_train_signature,
)
from _internal.nk_common.commit_train_io import (
    _copy_and_verify_file,  # noqa: F401
    _effective_read_paths,
    _has_store_files,
    _head_needs_crash_repair,  # noqa: F401
    _load_history_entries_unlocked,
    _maybe_repair_head_unlocked,
    _migrate_legacy_to_nvme_unlocked,
    _parse_history_line_unlocked,  # noqa: F401
    _read_last_history_entry,
)
from _internal.nk_common.io import atomic_write_bytes, atomic_write_json, win_long_path  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir  # noqa: F401
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex  # noqa: F401
from _internal.nk_common.win32_mutex import repo_path_hash12


def has_commit_train_store(root: Union[str, Path]) -> bool:
    """Verifica in sola lettura se esiste uno store Commit Train NVMe o legacy per root."""
    resolved_root = Path(root).resolve()
    nvme_dir, nvme_head, nvme_hist = resolve_commit_train_paths(resolved_root)
    if _has_store_files(nvme_head, nvme_hist) or (nvme_dir.is_dir() and any(nvme_dir.iterdir())):
        return True
    _leg_dir, leg_head, leg_hist = resolve_legacy_commit_train_paths(resolved_root)
    return _has_store_files(leg_head, leg_hist)


def _read_head_raw_unlocked(
    resolved_root: Path, h12: str, head_path: Path,
    *, verify_hmac: bool = True, key_bytes: Optional[bytes] = None, key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    if not head_path.exists():
        return _genesis_head_dict(resolved_root)
    data = json.loads(win_long_path(head_path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or isinstance(data.get("seq"), bool) or not isinstance(data.get("seq"), int) or int(data["seq"]) < 0:
        raise ValueError(f"head.json malformato in {head_path}")
    if str(data.get("repo_hash12") or "") != h12:
        raise ValueError(f"repo_hash12 mismatch in {head_path}")
    if verify_hmac:
        eff_key = key_bytes if key_bytes is not None else _read_key_bytes(resolve_commit_train_hmac_key_path(key_path))
        if not verify_commit_train_signature(data, eff_key):
            raise ValueError(f"Firma HMAC non valida in {head_path}")
    return data


def _try_fast_read_head_unlocked(
    resolved_root: Path, h12: str, head_path: Path, history_path: Path,
    verify_hmac: bool, key_path: Optional[Union[str, Path]],
) -> Optional[Dict[str, Any]]:
    if not head_path.exists() or (last := _read_last_history_entry(history_path)) is None:
        return None
    try:
        head = _read_head_raw_unlocked(resolved_root, h12, head_path, verify_hmac=verify_hmac, key_path=key_path)
        if int(head.get("seq", -1)) == int(last.get("seq", -2)) and str(head.get("last_record_hash") or "") == str(last.get("record_hash") or ""):
            return head
    except (OSError, ValueError, TypeError):
        return None
    return None


def _read_commit_train_head_unlocked(
    resolved_root: Path, *, verify_hmac: bool = True, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    h12, (_td, head_path, history_path), key_bytes = repo_path_hash12(resolved_root), _effective_read_paths(resolved_root), None
    if history_path.exists():
        if (fast_head := _try_fast_read_head_unlocked(resolved_root, h12, head_path, history_path, verify_hmac, key_path)) is not None:
            return fast_head
        try:
            entries = _load_history_entries_unlocked(history_path, allow_torn_tail=True)
        except (OSError, ValueError):
            entries = []
        if entries:
            try:
                key_bytes = _read_key_bytes(resolve_commit_train_hmac_key_path(key_path))
            except (OSError, ValueError):
                if verify_hmac:
                    raise
            if key_bytes is not None and not _validate_chain_entries(entries, key_bytes, expected_repo_hash12=h12):
                if (repaired := _maybe_repair_head_unlocked(h12, head_path, entries, key_bytes)) is not None:
                    return repaired
    return _read_head_raw_unlocked(resolved_root, h12, head_path, verify_hmac=verify_hmac, key_bytes=key_bytes, key_path=key_path)


def read_commit_train_head(
    root: Union[str, Path], *, verify_hmac: bool = True, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Legge head.json verificandone HMAC o restituisce il record genesis se assente."""
    resolved_root = Path(root).resolve()
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        return _read_commit_train_head_unlocked(resolved_root, verify_hmac=verify_hmac, key_path=key_path)


def set_commit_train_seqlock(
    root: Union[str, Path], *, writing: bool, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Imposta seqlock_seq (dispari=writing, pari=idle) su head.json NVMe con firma HMAC-SHA256."""
    resolved_root = Path(root).resolve()
    key_p = ensure_commit_train_hmac_key(key_path)
    key_bytes = _read_key_bytes(key_p)
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        _train_dir, head_path, _history_path = _migrate_legacy_to_nvme_unlocked(resolved_root)
        cur = _read_commit_train_head_unlocked(resolved_root, verify_hmac=True, key_path=key_p)
        raw_sl = cur.get("seqlock_seq")
        cur_sl = raw_sl if isinstance(raw_sl, int) and not isinstance(raw_sl, bool) and raw_sl >= 0 else int(cur.get("seq", 0)) * 2
        even_base = (cur_sl // 2) * 2
        updated = {**cur, "seqlock_seq": (even_base + 1) if writing else (even_base + 2), "seqlock_writing": bool(writing), "updated_at": time.time()}
        updated["hmac_sha256"] = sign_commit_train_payload(updated, key_bytes)
        ok_w, err_w = atomic_write_json(head_path, updated, indent=2, ensure_ascii=False, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
        if not ok_w:
            raise OSError(f"Aggiornamento atomico seqlock head.json fallito: {err_w}")
        return updated


def _resolve_chain_read_paths(
    resolved_root: Path, paths: Optional[Tuple[Path, Path, Path]]
) -> Tuple[Path, Path, Path]:
    return paths if paths is not None else _effective_read_paths(resolved_root)


def _verify_commit_train_chain_unlocked(
    resolved_root: Path, *, key_path: Optional[Union[str, Path]] = None, paths: Optional[Tuple[Path, Path, Path]] = None,
) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
    h12 = repo_path_hash12(resolved_root)
    _train_dir, head_path, history_path = _resolve_chain_read_paths(resolved_root, paths)
    if not history_path.exists() and not head_path.exists():
        return True, [], []
    try:
        key_bytes = _read_key_bytes(resolve_commit_train_hmac_key_path(key_path))
        entries = _load_history_entries_unlocked(history_path)
    except Exception as exc:
        return False, [], [f"Errore lettura catena Commit Train: {exc}"]
    errors = _validate_chain_entries(entries, key_bytes, expected_repo_hash12=h12)
    if entries and not errors:
        try:
            _maybe_repair_head_unlocked(h12, head_path, entries, key_bytes)
        except Exception as exc:
            return False, entries, [f"Riparazione head.json fallita: {exc}"]
    try:
        head = _read_head_raw_unlocked(resolved_root, h12, head_path, verify_hmac=True, key_bytes=key_bytes)
    except Exception as exc:
        return False, entries, errors + [f"Verifica head.json fallita: {exc}"]
    if entries:
        last = entries[-1]
        if int(head.get("seq", -1)) != int(last.get("seq", -2)) or str(head.get("last_record_hash") or "") != str(last.get("record_hash") or ""):
            errors.append("head mismatch rispetto all'ultima entry di history.jsonl")
    elif int(head.get("seq", 0)) != 0:
        errors.append("history.jsonl assente con head.seq > 0")
    return not errors, entries, errors


def verify_commit_train_chain(
    root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None
) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
    """Verifica crittograficamente history.jsonl e head.json in fail-closed."""
    resolved_root = Path(root).resolve()
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        return _verify_commit_train_chain_unlocked(resolved_root, key_path=key_path)


def append_commit_train_entry(
    root: Union[str, Path], *, batch_id: str, lane_id: str, milestone: str,
    committed_files: Sequence[str], deleted_files: Sequence[str], staging_manifest_sha256: str,
    chain_anchor_sha256: str = "", key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Appende in modo idempotente un commit in history.jsonl su NVMe e aggiorna head.json."""
    resolved_root = Path(root).resolve()
    h12, key_p = repo_path_hash12(resolved_root), ensure_commit_train_hmac_key(key_path)
    key_bytes = _read_key_bytes(key_p)
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        train_dir, head_path, history_path = _migrate_legacy_to_nvme_unlocked(resolved_root)
        ok, entries, errs = _verify_commit_train_chain_unlocked(
            resolved_root, key_path=key_p, paths=(train_dir, head_path, history_path)
        )
        if not ok:
            raise ValueError(f"Catena Commit Train corrotta prima di append: {errs}")
        for existing in entries:
            if existing.get("batch_id") == batch_id:
                return existing, _read_commit_train_head_unlocked(resolved_root, verify_hmac=True, key_path=key_p)
        prev_sl = _read_head_raw_unlocked(resolved_root, h12, head_path, verify_hmac=True, key_bytes=key_bytes).get("seqlock_seq", 0)
        entry: Dict[str, Any] = {
            "seq": (int(entries[-1]["seq"]) if entries else 0) + 1, "repo_hash12": h12, "batch_id": str(batch_id),
            "lane_id": str(lane_id or "legacy"), "milestone": str(milestone or "2PC_PROMOTE"), "timestamp_utc": time.time(),
            "committed_files": [str(f).replace("\\", "/") for f in committed_files], "deleted_files": [str(f).replace("\\", "/") for f in deleted_files],
            "staging_manifest_sha256": str(staging_manifest_sha256).lower(), "chain_anchor_sha256": str(chain_anchor_sha256).lower(),
            "prev_hash": str(entries[-1]["record_hash"]) if entries else GENESIS_HASH,
        }
        entry["record_hash"] = compute_entry_record_hash(entry)
        entry["hmac_sha256"] = sign_commit_train_payload(entry, key_bytes)
        train_dir.mkdir(parents=True, exist_ok=True)
        with open(win_long_path(history_path), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(canonical_json_bytes(entry).decode("utf-8") + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        head = _build_head_from_entry(h12, entry, key_bytes, prev_seqlock_seq=prev_sl)
        ok_w, err_w = atomic_write_json(head_path, head, indent=2, ensure_ascii=False, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
        if not ok_w:
            raise OSError(f"Scrittura atomica head.json fallita: {err_w}")
        return entry, head


def _compute_changed_files_range_unlocked(
    resolved_root: Path, from_seq: int, to_seq: Optional[int] = None, *, key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Set[str], Dict[str, str]]:
    ok, entries, errs = _verify_commit_train_chain_unlocked(resolved_root, key_path=key_path)
    if not ok:
        raise ValueError(f"Catena Commit Train non valida per OCC range: {errs}")
    eff_to, changed_cf, cf_to_canon = (int(to_seq) if to_seq is not None else (int(entries[-1]["seq"]) if entries else 0)), set(), {}
    for entry in entries:
        if int(from_seq) < int(entry.get("seq", 0)) <= eff_to:
            for raw_rel in list(entry.get("committed_files", ())) + list(entry.get("deleted_files", ())):
                if (cf := casefold_win32_rel(raw_rel)):
                    changed_cf.add(cf)
                    cf_to_canon[cf] = str(raw_rel).replace("\\", "/").lstrip("/")
    return changed_cf, cf_to_canon


def compute_changed_files_range(
    root: Union[str, Path], from_seq: int, to_seq: Optional[int] = None, *, key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Set[str], Dict[str, str]]:
    """Restituisce file toccati in (from_seq, to_seq] con confronto case-folded Win32."""
    resolved_root = Path(root).resolve()
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        return _compute_changed_files_range_unlocked(resolved_root, from_seq, to_seq=to_seq, key_path=key_path)
