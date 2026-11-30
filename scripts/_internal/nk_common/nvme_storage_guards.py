# -*- coding: utf-8 -*-
"""Guardie NVMe Win32, rilevamento cloud-mount e Named Mutex fail-closed (pure stdlib)."""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import create_or_open_named_mutex, release_win32_mutex

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

_CSIDL_LOCAL_APPDATA = 0x001C
_DRIVE_REMOTE = 4
_CLOUD_MOUNT_SEGMENTS = frozenset(
    {"il mio drive", "my drive", "google drive", "googledrive", "onedrive", "dropbox", "icloud", "iclouddrive"}
)
_CLOUD_VOL_MARKERS = ("google", "drivefs", "rclone", "webdav")

_SHELL32_CACHE: Any = None
_KERNEL32_CACHE: Any = None
_DRIVE_CLOUD_CACHE: Dict[str, bool] = {}
_POSIX_LOCKS_GUARD = threading.Lock()
_POSIX_LOCKS: Dict[str, Tuple[int, int, int]] = {}


def _get_shell32() -> Any:
    global _SHELL32_CACHE
    if _SHELL32_CACHE is None:
        _SHELL32_CACHE = ctypes.WinDLL("shell32", use_last_error=True)
    return _SHELL32_CACHE


def _get_kernel32() -> Any:
    global _KERNEL32_CACHE
    if _KERNEL32_CACHE is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
        k32.GetDriveTypeW.restype = ctypes.c_uint32
        _KERNEL32_CACHE = k32
    return _KERNEL32_CACHE


def _win32_shell_local_appdata() -> Optional[Path]:
    try:
        buf = ctypes.create_unicode_buffer(260)
        hr = _get_shell32().SHGetFolderPathW(None, _CSIDL_LOCAL_APPDATA, None, 0, buf)
        if hr == 0 and buf.value.strip():
            cand = Path(buf.value.strip()).resolve()
            return None if is_cloud_mount_path(cand) else cand
    except (OSError, AttributeError, ValueError):
        return None
    return None


def resolve_local_appdata_dir() -> Path:
    if sys.platform == "win32":
        shell_dir = _win32_shell_local_appdata()
        if shell_dir is not None:
            return shell_dir
    env_la = os.environ.get("LOCALAPPDATA", "").strip()
    if env_la:
        cand = Path(env_la).expanduser().resolve()
        if not is_cloud_mount_path(cand):
            return cand
    return Path(tempfile.gettempdir()).resolve()


def _probe_win32_drive_cloud(drive_root: str) -> bool:
    k32 = _get_kernel32()
    if int(k32.GetDriveTypeW(drive_root)) == _DRIVE_REMOTE:
        return True
    vol_name, fs_name = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
    if k32.GetVolumeInformationW(drive_root, vol_name, 261, None, None, None, fs_name, 261):
        combined = f"{vol_name.value} {fs_name.value}".lower()
        return any(tok in combined for tok in _CLOUD_VOL_MARKERS)
    return False


def _win32_drive_is_cloud(drive_root: str) -> bool:
    if sys.platform != "win32" or not drive_root:
        return False
    cache_key = drive_root.upper()
    if cache_key in _DRIVE_CLOUD_CACHE:
        return _DRIVE_CLOUD_CACHE[cache_key]
    try:
        res = _probe_win32_drive_cloud(drive_root)
    except (OSError, AttributeError, ValueError):
        return False
    _DRIVE_CLOUD_CACHE[cache_key] = res
    return res


def is_cloud_mount_path(path: Union[str, Path]) -> bool:
    raw = str(path or "").strip()
    if not raw:
        return False
    try:
        parts_low = [p.lower().strip() for p in Path(raw).parts if p]
    except Exception:
        parts_low = []
    if any(seg in _CLOUD_MOUNT_SEGMENTS for seg in parts_low):
        return True
    low_norm = raw.replace("\\", "/").lower()
    if "google/drivefs" in low_norm or "onedrive -" in low_norm:
        return True
    if sys.platform == "win32":
        drive, _ = os.path.splitdrive(os.path.abspath(raw))
        if drive and _win32_drive_is_cloud(drive + "\\"):
            return True
    return False


def is_temp_workspace(path: Path) -> bool:
    """Verifica se un percorso risiede dentro una cartella temporanea locale."""
    cand = Path(path).resolve()
    roots = [Path(tempfile.gettempdir()).resolve()] + [
        Path(v).resolve()
        for k in ("TEMP", "TMP", "TMPDIR")
        if (v := os.environ.get(k, "").strip())
    ]
    if la := os.environ.get("LOCALAPPDATA", "").strip():
        roots.append((Path(la) / "Temp").resolve())
    return any(cand == r or cand.is_relative_to(r) for r in roots)


def _finalize_nvme_target_dir(target: Path, create_dir: bool) -> Path:
    if is_reparse_entry(target.parent) or is_reparse_entry(target):
        raise OSError(f"Reparse point vietato su directory NVMe: {target}")
    if create_dir:
        target.mkdir(parents=True, exist_ok=True)
        if is_reparse_entry(target):
            raise OSError(f"Reparse point rilevato dopo mkdir: {target}")
    return target


def ensure_nvme_local_dir(
    preferred: Union[str, Path], fallback_subdir: str, *, create_dir: bool = True
) -> Path:
    """Verifica reparse prima di resolve() e redirige cloud-mount su LOCALAPPDATA/nk_hub."""
    raw_pref = Path(preferred).expanduser()
    if is_reparse_entry(raw_pref) or is_reparse_entry(raw_pref.parent):
        raise OSError(f"Reparse point vietato su directory NVMe: {raw_pref}")
    pref_path = raw_pref.resolve()
    target = (
        (resolve_local_appdata_dir() / "nk_hub" / fallback_subdir).resolve()
        if is_cloud_mount_path(pref_path)
        else pref_path
    )
    return _finalize_nvme_target_dir(target, create_dir)


def _prepare_posix_lock_path(mutex_name: str) -> str:
    """Prepara in modo fail-closed nk_2pc_posix_locks/<sha16>.lock verificando reparse."""
    lock_dir = Path(tempfile.gettempdir()) / "nk_2pc_posix_locks"
    if is_reparse_entry(lock_dir) or is_reparse_entry(lock_dir.parent):
        raise OSError(f"Reparse point vietato su directory POSIX lock: {lock_dir}")
    lock_dir.mkdir(parents=True, exist_ok=True)
    h16 = hashlib.sha256(mutex_name.lower().encode("utf-8")).hexdigest()[:16]
    lock_path_obj = lock_dir / f"{h16}.lock"
    if is_reparse_entry(lock_dir) or is_reparse_entry(lock_path_obj):
        raise OSError(f"Reparse point vietato su POSIX lock: {lock_path_obj}")
    return str(lock_path_obj)


class FailClosedNamedMutex:
    """Context manager Named Mutex Win32 (o flock POSIX) rigorosamente fail-closed."""

    def __init__(self, mutex_name: str, *, wait_ms: int = 3000) -> None:
        self.mutex_name = str(mutex_name)
        self.wait_ms = max(0, int(wait_ms))
        self._handle: Optional[int] = None
        self._posix_fd: Optional[int] = None
        self._posix_lock_path: Optional[str] = None
        self._posix_depth: int = 0
        self._acquired = False

    def _try_reenter_posix(self, lock_path: str, tid: int) -> bool:
        entry = _POSIX_LOCKS.get(lock_path)
        if entry is None or entry[0] != tid:
            return False
        _POSIX_LOCKS[lock_path] = (tid, entry[1], entry[2] + 1)
        self._posix_lock_path = lock_path
        self._posix_fd = entry[1]
        self._posix_depth += 1
        self._acquired = True
        return True

    def _try_open_posix_lock(self, lock_path: str, tid: int) -> bool:
        if is_reparse_entry(Path(lock_path)):
            raise OSError(f"Reparse point vietato su lock file POSIX: {lock_path}")
        open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lock_path, open_flags, 0o600)
        try:
            if _fcntl is not None:
                _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            with _POSIX_LOCKS_GUARD:
                if lock_path not in _POSIX_LOCKS:
                    _POSIX_LOCKS[lock_path] = (tid, fd, 1)
                    self._posix_lock_path, self._posix_fd, self._acquired = lock_path, fd, True
                    self._posix_depth += 1
                    return True
            if _fcntl is not None:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
            os.close(fd)
            return False
        except OSError:
            os.close(fd)
            raise

    def _try_acquire_posix_once(self, lock_path: str, tid: int, deadline: float) -> bool:
        with _POSIX_LOCKS_GUARD:
            if self._try_reenter_posix(lock_path, tid):
                return True
            can_try = lock_path not in _POSIX_LOCKS
        try:
            if can_try and self._try_open_posix_lock(lock_path, tid):
                return True
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Mutex timeout POSIX: {self.mutex_name}") from exc
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Mutex timeout POSIX: {self.mutex_name}")
        return False

    def _acquire_posix(self) -> None:
        lock_path = _prepare_posix_lock_path(self.mutex_name)
        tid = threading.get_ident()
        deadline = time.monotonic() + (self.wait_ms / 1000.0)
        while not self._try_acquire_posix_once(lock_path, tid, deadline):
            time.sleep(0.01)

    def _release_posix(self) -> None:
        if self._posix_depth <= 0 or not self._posix_lock_path:
            self._acquired = False
            return
        lock_path = self._posix_lock_path
        self._posix_depth -= 1
        if self._posix_depth == 0:
            self._posix_lock_path = None
            self._posix_fd = None
            self._acquired = False
        fd_to_close: Optional[int] = None
        tid = threading.get_ident()
        with _POSIX_LOCKS_GUARD:
            entry = _POSIX_LOCKS.get(lock_path)
            if entry is not None and entry[0] == tid:
                if entry[2] > 1:
                    _POSIX_LOCKS[lock_path] = (tid, entry[1], entry[2] - 1)
                else:
                    _POSIX_LOCKS.pop(lock_path, None)
                    fd_to_close = entry[1]
        if fd_to_close is not None:
            try:
                if _fcntl is not None:
                    _fcntl.flock(fd_to_close, _fcntl.LOCK_UN)
            finally:
                os.close(fd_to_close)

    def acquire(self) -> "FailClosedNamedMutex":
        if sys.platform != "win32":
            self._acquire_posix()
            return self
        handle, ok, err = create_or_open_named_mutex(self.mutex_name, wait_ms=self.wait_ms)
        if ok and handle is not None:
            self._handle = int(handle)
            self._acquired = True
            return self
        if err == "timeout":
            raise TimeoutError(f"Timeout acquisizione mutex {self.mutex_name} ({self.wait_ms}ms)")
        raise OSError(f"Errore mutex Win32 {self.mutex_name}: {err or 'unknown'}")

    def release(self) -> None:
        if sys.platform != "win32":
            self._release_posix()
            return
        if self._handle is not None:
            release_win32_mutex(self._handle)
            self._handle = None
        self._acquired = False

    def __enter__(self) -> "FailClosedNamedMutex":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()
