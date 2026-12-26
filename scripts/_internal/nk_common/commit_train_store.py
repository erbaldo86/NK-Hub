# -*- coding: utf-8 -*-
"""Store pure-stdlib hash-chained e HMAC per Commit Train con contratti opzionali Pydantic."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import (
    atomic_write_bytes,
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)

try:
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover - fallback solo in mode -I -S stdlib

    class BaseModel:  # type: ignore[no-redef]
        """Fallback minimale BaseModel solo per avvio -I -S stdlib."""

    def ConfigDict(**_kw: Any) -> Dict[str, Any]:  # type: ignore[no-redef]
        return {}

    def Field(*_args: Any, **kwargs: Any) -> Any:  # type: ignore[no-redef]
        return kwargs.get("default", None)


GENESIS_HASH: str = "0" * 64
COMMIT_TRAIN_DIR_REL: Tuple[str, str] = ("nk_tracking", "commit_train")
_TRAIN_STORE_MUTEX_WAIT_MS: int = 5000
_HMAC_KEY_MUTEX_NAME: str = "Local\\NK_CommitTrainHmacKey"


class CommitTrainOutcomeV1(BaseModel):
    """Esito finale dell'orchestrazione Commit Train 2PC per una lane."""

    model_config = ConfigDict(strict=True, extra="forbid")

    passed: bool
    status: str = Field(min_length=2)
    lane_id: str = Field(min_length=1, max_length=64)
    batch_id: str = ""
    committed_seq: int = Field(default=0, ge=0)
    rebase_attempts: int = Field(default=0, ge=0)
    priority_barrier_used: bool = False
    committed_files: List[str] = Field(default_factory=list)
    deleted_files: List[str] = Field(default_factory=list)
    message: str = ""


def _store_mutex_name(resolved_root: Path) -> str:
    return f"Local\\NK_CommitTrainStore_{repo_path_hash12(resolved_root)}"


def casefold_win32_rel(path_str: str) -> str:
    """Normalizza un percorso relativo in formato POSIX case-folded Win32."""
    raw = str(path_str or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/").lower()


def resolve_commit_train_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve la chiave HMAC esterna Commit Train tramite SHGetFolderPathW/LOCALAPPDATA."""
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (
        env_p := resolve_temp_only_env_override(
            "NK_COMMIT_TRAIN_HMAC_KEY_PATH", repo_root=repo_root
        )
    ) is not None:
        cand = env_p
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


def ensure_commit_train_hmac_key(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Crea la chiave HMAC Commit Train su NVMe con mutex foglia e creazione atomica O_EXCL."""
    resolved = resolve_commit_train_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(
        f"{_HMAC_KEY_MUTEX_NAME}_{repo_path_hash12(resolved)}", wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS
    ):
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
    """Restituisce (train_dir, head_path, history_path) su NVMe locale
    controllando i reparse point.
    """
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    h12 = repo_path_hash12(Path(root).resolve())
    env_dir = resolve_temp_only_env_override("NK_COMMIT_TRAIN_DIR", repo_root=root)
    base_dir = (
        env_dir
        if env_dir is not None
        else (resolve_local_appdata_dir() / "nk_hub" / "commit_train")
    )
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
    prev_i = (
        prev_seq
        if isinstance(prev_seq, int) and not isinstance(prev_seq, bool) and prev_seq >= 0
        else 0
    )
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


def _has_store_files(head_p: Path, hist_p: Path) -> bool:
    return head_p.is_file() or hist_p.is_file()


def _effective_read_paths(resolved_root: Path) -> Tuple[Path, Path, Path]:
    nvme_dir, nvme_head, nvme_hist = resolve_commit_train_paths(resolved_root)
    if _has_store_files(nvme_head, nvme_hist):
        return nvme_dir, nvme_head, nvme_hist
    leg_dir, leg_head, leg_hist = resolve_legacy_commit_train_paths(resolved_root)
    return (
        (leg_dir, leg_head, leg_hist)
        if _has_store_files(leg_head, leg_hist)
        else (nvme_dir, nvme_head, nvme_hist)
    )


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
        raise OSError(
            f"Verifica SHA-256 post-migrazione fallita su {dst_p}: {dst_sha} != {src_sha}"
        )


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
        if clean := raw_line.strip():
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


def _load_history_entries_unlocked(
    history_path: Path, *, allow_torn_tail: bool = False
) -> List[Dict[str, Any]]:
    if not history_path.exists():
        return []
    lines = win_long_path(history_path).read_text(encoding="utf-8-sig").splitlines(keepends=True)
    last_idx = max((i for i, ln in enumerate(lines) if ln.strip()), default=-1)
    entries: List[Dict[str, Any]] = []
    for idx, line in enumerate(lines, start=1):
        if (
            obj := _parse_history_line_unlocked(line, idx, last_idx, history_path, allow_torn_tail)
        ) is not None:
            entries.append(obj)
    return entries


def _head_needs_crash_repair(h12: str, head_path: Path, last_seq: int, key_bytes: bytes) -> bool:
    if not head_path.exists():
        return True
    try:
        data = json.loads(win_long_path(head_path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return True
    if (
        not isinstance(data, dict)
        or isinstance(data.get("seq"), bool)
        or not isinstance(data.get("seq"), int)
        or int(data["seq"]) < 0
    ):
        return True
    if str(data.get("repo_hash12") or "") != h12 or int(data["seq"]) >= last_seq:
        return False
    return (
        True
        if (int(data["seq"]) == 0 and not data.get("hmac_sha256"))
        else verify_commit_train_signature(data, key_bytes)
    )


def _maybe_repair_head_unlocked(
    h12: str, head_path: Path, entries: List[Dict[str, Any]], key_bytes: bytes
) -> Optional[Dict[str, Any]]:
    if not entries:
        return None
    last = entries[-1]
    if int(last.get("seq", 0)) <= 0 or not _head_needs_crash_repair(
        h12, head_path, int(last.get("seq", 0)), key_bytes
    ):
        return None
    repaired = _build_head_from_entry(h12, last, key_bytes)
    ok_w, err_w = atomic_write_json(
        head_path,
        repaired,
        indent=2,
        ensure_ascii=False,
        ensure_parent=True,
        fsync_data=True,
        reparse_check=is_reparse_entry,
    )
    if not ok_w:
        raise OSError(f"Riparazione atomica head.json fallita: {err_w}")
    return repaired


def has_commit_train_store(root: Union[str, Path]) -> bool:
    """Verifica in sola lettura se esiste uno store Commit Train NVMe o legacy per root."""
    resolved_root = Path(root).resolve()
    nvme_dir, nvme_head, nvme_hist = resolve_commit_train_paths(resolved_root)
    if _has_store_files(nvme_head, nvme_hist) or (nvme_dir.is_dir() and any(nvme_dir.iterdir())):
        return True
    _leg_dir, leg_head, leg_hist = resolve_legacy_commit_train_paths(resolved_root)
    return _has_store_files(leg_head, leg_hist)


def _read_head_raw_unlocked(
    resolved_root: Path,
    h12: str,
    head_path: Path,
    *,
    verify_hmac: bool = True,
    key_bytes: Optional[bytes] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    if not head_path.exists():
        return _genesis_head_dict(resolved_root)
    data = json.loads(win_long_path(head_path).read_text(encoding="utf-8-sig"))
    if (
        not isinstance(data, dict)
        or isinstance(data.get("seq"), bool)
        or not isinstance(data.get("seq"), int)
        or int(data["seq"]) < 0
    ):
        raise ValueError(f"head.json malformato in {head_path}")
    if str(data.get("repo_hash12") or "") != h12:
        raise ValueError(f"repo_hash12 mismatch in {head_path}")
    if verify_hmac:
        eff_key = (
            key_bytes
            if key_bytes is not None
            else _read_key_bytes(
                resolve_commit_train_hmac_key_path(key_path, repo_root=resolved_root)
            )
        )
        if not verify_commit_train_signature(data, eff_key):
            raise ValueError(f"Firma HMAC non valida in {head_path}")
    return data


def _try_fast_read_head_unlocked(
    resolved_root: Path,
    h12: str,
    head_path: Path,
    history_path: Path,
    verify_hmac: bool,
    key_path: Optional[Union[str, Path]],
) -> Optional[Dict[str, Any]]:
    if not head_path.exists() or (last := _read_last_history_entry(history_path)) is None:
        return None
    try:
        head = _read_head_raw_unlocked(
            resolved_root, h12, head_path, verify_hmac=verify_hmac, key_path=key_path
        )
        if int(head.get("seq", -1)) == int(last.get("seq", -2)) and str(
            head.get("last_record_hash") or ""
        ) == str(last.get("record_hash") or ""):
            return head
    except (OSError, ValueError, TypeError):
        return None
    return None


def _read_commit_train_head_unlocked(
    resolved_root: Path, *, verify_hmac: bool = True, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    h12, (_td, head_path, history_path), key_bytes = (
        repo_path_hash12(resolved_root),
        _effective_read_paths(resolved_root),
        None,
    )
    if history_path.exists():
        if (
            fast_head := _try_fast_read_head_unlocked(
                resolved_root, h12, head_path, history_path, verify_hmac, key_path
            )
        ) is not None:
            return fast_head
        try:
            entries = _load_history_entries_unlocked(history_path, allow_torn_tail=True)
        except (OSError, ValueError):
            entries = []
        if entries:
            try:
                key_bytes = _read_key_bytes(
                    resolve_commit_train_hmac_key_path(key_path, repo_root=resolved_root)
                )
            except (OSError, ValueError):
                if verify_hmac:
                    raise
            if key_bytes is not None and not _validate_chain_entries(
                entries, key_bytes, expected_repo_hash12=h12
            ):
                if (
                    repaired := _maybe_repair_head_unlocked(h12, head_path, entries, key_bytes)
                ) is not None:
                    return repaired
    return _read_head_raw_unlocked(
        resolved_root,
        h12,
        head_path,
        verify_hmac=verify_hmac,
        key_bytes=key_bytes,
        key_path=key_path,
    )


def read_commit_train_head(
    root: Union[str, Path], *, verify_hmac: bool = True, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Legge head.json verificandone HMAC o restituisce il record genesis se assente."""
    resolved_root = Path(root).resolve()
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        return _read_commit_train_head_unlocked(
            resolved_root, verify_hmac=verify_hmac, key_path=key_path
        )


def set_commit_train_seqlock(
    root: Union[str, Path], *, writing: bool, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Imposta seqlock_seq (dispari=writing, pari=idle) su head.json NVMe con firma HMAC-SHA256."""
    resolved_root = Path(root).resolve()
    key_p = ensure_commit_train_hmac_key(key_path, repo_root=resolved_root)
    key_bytes = _read_key_bytes(key_p)
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        _train_dir, head_path, _history_path = _migrate_legacy_to_nvme_unlocked(resolved_root)
        cur = _read_commit_train_head_unlocked(resolved_root, verify_hmac=True, key_path=key_p)
        raw_sl = cur.get("seqlock_seq")
        cur_sl = (
            raw_sl
            if isinstance(raw_sl, int) and not isinstance(raw_sl, bool) and raw_sl >= 0
            else int(cur.get("seq", 0)) * 2
        )
        even_base = (cur_sl // 2) * 2
        updated = {
            **cur,
            "seqlock_seq": (even_base + 1) if writing else (even_base + 2),
            "seqlock_writing": bool(writing),
            "updated_at": time.time(),
        }
        updated["hmac_sha256"] = sign_commit_train_payload(updated, key_bytes)
        ok_w, err_w = atomic_write_json(
            head_path,
            updated,
            indent=2,
            ensure_ascii=False,
            ensure_parent=True,
            fsync_data=True,
            reparse_check=is_reparse_entry,
        )
        if not ok_w:
            raise OSError(f"Aggiornamento atomico seqlock head.json fallito: {err_w}")
        return updated


def _resolve_chain_read_paths(
    resolved_root: Path, paths: Optional[Tuple[Path, Path, Path]]
) -> Tuple[Path, Path, Path]:
    return paths if paths is not None else _effective_read_paths(resolved_root)


def _verify_commit_train_chain_unlocked(
    resolved_root: Path,
    *,
    key_path: Optional[Union[str, Path]] = None,
    paths: Optional[Tuple[Path, Path, Path]] = None,
) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
    h12 = repo_path_hash12(resolved_root)
    _train_dir, head_path, history_path = _resolve_chain_read_paths(resolved_root, paths)
    if not history_path.exists() and not head_path.exists():
        return True, [], []
    try:
        key_bytes = _read_key_bytes(
            resolve_commit_train_hmac_key_path(key_path, repo_root=resolved_root)
        )
        entries = _load_history_entries_unlocked(history_path)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return False, [], [f"Errore lettura catena Commit Train: {exc}"]
    errors = _validate_chain_entries(entries, key_bytes, expected_repo_hash12=h12)
    if entries and not errors:
        try:
            _maybe_repair_head_unlocked(h12, head_path, entries, key_bytes)
        except OSError as exc:
            return False, entries, [f"Riparazione head.json fallita: {exc}"]
    try:
        head = _read_head_raw_unlocked(
            resolved_root, h12, head_path, verify_hmac=True, key_bytes=key_bytes
        )
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return False, entries, errors + [f"Verifica head.json fallita: {exc}"]
    if entries:
        last = entries[-1]
        if int(head.get("seq", -1)) != int(last.get("seq", -2)) or str(
            head.get("last_record_hash") or ""
        ) != str(last.get("record_hash") or ""):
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
    root: Union[str, Path],
    *,
    batch_id: str,
    lane_id: str,
    milestone: str,
    committed_files: Sequence[str],
    deleted_files: Sequence[str],
    staging_manifest_sha256: str,
    chain_anchor_sha256: str = "",
    key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Appende in modo idempotente un commit in history.jsonl su NVMe e aggiorna head.json."""
    resolved_root = Path(root).resolve()
    h12, key_p = (
        repo_path_hash12(resolved_root),
        ensure_commit_train_hmac_key(key_path, repo_root=resolved_root),
    )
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
                return existing, _read_commit_train_head_unlocked(
                    resolved_root, verify_hmac=True, key_path=key_p
                )
        prev_sl = _read_head_raw_unlocked(
            resolved_root, h12, head_path, verify_hmac=True, key_bytes=key_bytes
        ).get("seqlock_seq", 0)
        entry: Dict[str, Any] = {
            "seq": (int(entries[-1]["seq"]) if entries else 0) + 1,
            "repo_hash12": h12,
            "batch_id": str(batch_id),
            "lane_id": str(lane_id or "legacy"),
            "milestone": str(milestone or "2PC_PROMOTE"),
            "timestamp_utc": time.time(),
            "committed_files": [str(f).replace("\\", "/") for f in committed_files],
            "deleted_files": [str(f).replace("\\", "/") for f in deleted_files],
            "staging_manifest_sha256": str(staging_manifest_sha256).lower(),
            "chain_anchor_sha256": str(chain_anchor_sha256).lower(),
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
        ok_w, err_w = atomic_write_json(
            head_path,
            head,
            indent=2,
            ensure_ascii=False,
            ensure_parent=True,
            fsync_data=True,
            reparse_check=is_reparse_entry,
        )
        if not ok_w:
            raise OSError(f"Scrittura atomica head.json fallita: {err_w}")
        return entry, head


def _compute_changed_files_range_unlocked(
    resolved_root: Path,
    from_seq: int,
    to_seq: Optional[int] = None,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Set[str], Dict[str, str]]:
    ok, entries, errs = _verify_commit_train_chain_unlocked(resolved_root, key_path=key_path)
    if not ok:
        raise ValueError(f"Catena Commit Train non valida per OCC range: {errs}")
    eff_to, changed_cf, cf_to_canon = (
        (int(to_seq) if to_seq is not None else (int(entries[-1]["seq"]) if entries else 0)),
        set(),
        {},
    )
    for entry in entries:
        if int(from_seq) < int(entry.get("seq", 0)) <= eff_to:
            for raw_rel in list(entry.get("committed_files", ())) + list(
                entry.get("deleted_files", ())
            ):
                if cf := casefold_win32_rel(raw_rel):
                    changed_cf.add(cf)
                    cf_to_canon[cf] = str(raw_rel).replace("\\", "/").lstrip("/")
    return changed_cf, cf_to_canon


def compute_changed_files_range(
    root: Union[str, Path],
    from_seq: int,
    to_seq: Optional[int] = None,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Tuple[Set[str], Dict[str, str]]:
    """Restituisce file toccati in (from_seq, to_seq] con confronto case-folded Win32."""
    resolved_root = Path(root).resolve()
    with FailClosedNamedMutex(_store_mutex_name(resolved_root), wait_ms=_TRAIN_STORE_MUTEX_WAIT_MS):
        return _compute_changed_files_range_unlocked(
            resolved_root, from_seq, to_seq=to_seq, key_path=key_path
        )
