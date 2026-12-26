# [ROLE]: Thread-local mutex lock-ordering, canonical mutex naming, and scoped WAL guards.
"""Ordine gerarchico mutex, nomi canonici Win32/POSIX e guardie WAL scoped (pure stdlib)."""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import is_reparse_entry

_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_HELD_MUTEX_TL = threading.local()


def _held_mutex_counts() -> Dict[str, int]:
    counts = getattr(_HELD_MUTEX_TL, "counts", None)
    if counts is None:
        counts = {}
        _HELD_MUTEX_TL.counts = counts
    return counts


def register_held_mutex(name: str) -> None:
    """Registra l'acquisizione per-thread del mutex nominato."""
    clean = str(name or "").strip()
    if not clean:
        return
    counts = _held_mutex_counts()
    counts[clean] = counts.get(clean, 0) + 1


def unregister_held_mutex(name: str) -> None:
    """Rimuove o decrementa il conteggio per-thread del mutex nominato."""
    clean = str(name or "").strip()
    if not clean:
        return
    counts = _held_mutex_counts()
    cur = counts.get(clean, 0)
    if cur <= 1:
        counts.pop(clean, None)
    else:
        counts[clean] = cur - 1


def get_held_mutex_names() -> Tuple[str, ...]:
    """Restituisce i nomi dei mutex attualmente detenuti dal thread corrente."""
    return tuple(_held_mutex_counts().keys())


def _is_mutex_kind_held(marker: str, expected_name: Optional[str] = None) -> bool:
    held = _held_mutex_counts()
    if expected_name:
        return held.get(expected_name, 0) > 0
    return any(marker in k for k in held)


def is_repo_batch_lock_held(repo_root: Optional[Union[str, Path]] = None) -> bool:
    """True se il thread corrente detiene un lock NK_RepoBatchLock."""
    exp = get_repo_batch_mutex_name(repo_root) if repo_root is not None else None
    if exp and _is_mutex_kind_held("NK_RepoBatchLock_", exp):
        return True
    return _is_mutex_kind_held("NK_RepoBatchLock_")


def is_queue_lock_held(repo_root: Optional[Union[str, Path]] = None) -> bool:
    """True se il thread corrente detiene un lock NK_QueueLock."""
    exp = f"Local\\NK_QueueLock_{repo_path_hash12(repo_root)}" if repo_root is not None else None
    if exp and _is_mutex_kind_held("NK_QueueLock_", exp):
        return True
    return _is_mutex_kind_held("NK_QueueLock_")


def assert_lock_order_for_mutex(mutex_name: str) -> None:
    """Impone l'ordine gerarchico anti-deadlock Win32 tra NK_QueueLock e NK_RepoBatchLock."""
    if "NK_QueueLock_" in mutex_name and is_repo_batch_lock_held():
        raise RuntimeError(
            "LOCK_ORDER_VIOLATION: NK_RepoBatchLock must be released before acquiring NK_QueueLock"
        )
    if "NK_RepoBatchLock_" in mutex_name and is_queue_lock_held():
        raise RuntimeError(
            "LOCK_ORDER_VIOLATION: NK_QueueLock must be released before acquiring NK_RepoBatchLock"
        )


def clear_win32_last_error() -> None:
    """Azzera il codice di errore Win32 thread-local su piattaforme supportate."""
    if hasattr(ctypes, "set_last_error"):
        ctypes.set_last_error(0)


def get_win32_last_error() -> int:
    """Legge l'ultimo codice di errore Win32 thread-local su piattaforme supportate."""
    return int(ctypes.get_last_error()) if hasattr(ctypes, "get_last_error") else 0


def _strip_win_nt_prefix(raw_path: str) -> str:
    """Rimuove prefissi NT Win32 (\\\\?\\UNC\\, \\\\?\\, \\??\\) senza toccare device \\\\.\\."""
    norm = raw_path.replace("/", "\\")
    low = norm.lower()
    if low.startswith("\\\\?\\unc\\"):
        return "\\\\" + norm[8:]
    if low.startswith(("\\\\?\\", "\\??\\")):
        return norm[4:]
    return norm


def canonical_mutex_path(target_path: Union[str, Path]) -> str:
    """Normalizza il percorso canonico in lowercase Win32 per nomi Named Mutex deterministici."""
    return _strip_win_nt_prefix(os.path.realpath(str(target_path))).lower().rstrip("\\")


def repo_path_hash(target_path: Union[str, Path], *, chars: int = 16) -> str:
    """Restituisce il prefisso hex SHA-256 del percorso canonico lowercase."""
    return hashlib.sha256(canonical_mutex_path(target_path).encode("utf-8")).hexdigest()[
        : max(1, int(chars))
    ]


def repo_path_hash12(target_path: Union[str, Path]) -> str:
    """Restituisce i primi 12 caratteri esadecimali SHA-256 del percorso canonico lowercase."""
    return repo_path_hash(target_path, chars=12)


def get_named_mutex_name(target_path: Union[str, Path], prefix: str, *, chars: int = 12) -> str:
    """Restituisce un nome deterministico Win32NamedMutex per percorso e prefisso."""
    return f"{prefix}_{repo_path_hash(target_path, chars=chars)}"


def get_repo_batch_mutex_name(target_path: Union[str, Path]) -> str:
    """Restituisce il nome canonico Global\\NK_RepoBatchLock_<sha16> condiviso per 2PC."""
    return get_named_mutex_name(target_path, "Global\\NK_RepoBatchLock", chars=16)


def get_tensor_active_mutex_name(root_path: Union[str, Path]) -> str:
    """Restituisce il nome mutex condiviso per nk_tracking/tensor_sessions/ACTIVE.json."""
    return get_named_mutex_name(root_path, "Local\\NK_TensorActive", chars=12)


def _canon_wal_path(target: Union[str, Path]) -> str:
    """Normalizza un percorso in formato canonico case-folded compatibile Win32/POSIX."""
    try:
        resolved = os.path.realpath(str(target))
    except OSError:
        resolved = os.path.abspath(str(target))
    return resolved.lower().replace("/", "\\").rstrip("\\")


def repo_wal_bucket_hash(root: Union[str, Path]) -> str:
    """Calcola il bucket hash SHA-256 canonico a 12 char per la root del repository."""
    return hashlib.sha256(_canon_wal_path(root).encode("utf-8")).hexdigest()[:12]


def _harden_posix_dir(dir_path: Path, *, create: bool = True, label: str = "POSIX") -> None:
    if is_reparse_entry(dir_path) or is_reparse_entry(dir_path.parent):
        raise OSError(f"Reparse point vietato su directory {label}: {dir_path}")
    if create:
        dir_path.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32" and dir_path.exists():
        if (uid := os.getuid() if hasattr(os, "getuid") else None) is not None and os.lstat(
            dir_path
        ).st_uid != uid:
            raise OSError(f"UID non proprietario su directory {label}: {dir_path}")
        os.chmod(dir_path, 0o700)
    if create and is_reparse_entry(dir_path):
        raise OSError(f"Reparse point vietato su directory {label}: {dir_path}")


def _resolve_wal_env_tmp() -> str:
    return next(
        (v for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k))), tempfile.gettempdir()
    )


def get_scoped_wal_dirs(
    roots: Sequence[Union[str, Path]], temp_root: Optional[Union[str, Path]] = None
) -> List[Path]:
    """Restituisce solo le cartelle WAL locali e temp-bucket delle root indicate."""
    base_tmp = Path(temp_root) if temp_root is not None else Path(_resolve_wal_env_tmp())
    temp_wal_base, scoped, seen = base_tmp / "nk_2pc_wal", [], set()
    if temp_wal_base.exists():
        _harden_posix_dir(temp_wal_base, create=False, label="nk_2pc_wal")
    for raw_root in roots:
        if not str(raw_root or "").strip():
            continue
        root_p = Path(raw_root)
        for cand in (root_p / ".wal", temp_wal_base / repo_wal_bucket_hash(root_p)):
            try:
                key = _canon_wal_path(cand)
            except OSError:
                continue
            if key not in seen:
                seen.add(key)
                scoped.append(cand)
    return scoped


def _is_safe_wal_dir(wal_dir: Path) -> bool:
    """Verifica che wal_dir esista e non sia symlink o reparse point."""
    try:
        if not wal_dir.exists() or not wal_dir.is_dir() or wal_dir.is_symlink():
            return False
        st = os.lstat(str(wal_dir))
        if sys.platform != "win32" and hasattr(os, "getuid") and st.st_uid != os.getuid():
            return False
        return (getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT) == 0
    except OSError:
        return False


def _wal_dir_has_active_file(wal_dir: Path, cutoff: float) -> bool:
    """True se wal_dir contiene almeno un file .wal recente e privo di reparse point."""
    try:
        with os.scandir(wal_dir) as it:
            for entry in it:
                if not entry.name.endswith(".wal") or entry.is_symlink():
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                is_reparse = (
                    getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
                ) != 0
                if not is_reparse and st.st_mtime >= cutoff:
                    return True
    except OSError:
        return False
    return False


def has_scoped_active_wal(
    roots: Sequence[Union[str, Path]],
    *,
    max_age_sec: float = 120.0,
    temp_root: Optional[Union[str, Path]] = None,
) -> bool:
    """True solo se almeno una directory WAL scoped contiene file .wal recenti non reparse."""
    cutoff = time.time() - max(0.0, float(max_age_sec))
    return any(
        _is_safe_wal_dir(wal_dir) and _wal_dir_has_active_file(wal_dir, cutoff)
        for wal_dir in get_scoped_wal_dirs(roots, temp_root=temp_root)
    )


__all__ = [
    "_FILE_ATTRIBUTE_REPARSE_POINT",
    "_HELD_MUTEX_TL",
    "_canon_wal_path",
    "_harden_posix_dir",
    "_held_mutex_counts",
    "_is_mutex_kind_held",
    "_is_safe_wal_dir",
    "_resolve_wal_env_tmp",
    "_strip_win_nt_prefix",
    "_wal_dir_has_active_file",
    "assert_lock_order_for_mutex",
    "canonical_mutex_path",
    "clear_win32_last_error",
    "get_held_mutex_names",
    "get_named_mutex_name",
    "get_repo_batch_mutex_name",
    "get_scoped_wal_dirs",
    "get_tensor_active_mutex_name",
    "get_win32_last_error",
    "has_scoped_active_wal",
    "is_queue_lock_held",
    "is_repo_batch_lock_held",
    "register_held_mutex",
    "repo_path_hash",
    "repo_path_hash12",
    "repo_wal_bucket_hash",
    "unregister_held_mutex",
]
