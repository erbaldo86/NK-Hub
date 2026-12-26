# -*- coding: utf-8 -*-
# [ROLE]: Win32/POSIX NVMe named mutexes, cloud-mount detection, EX-06 perms, and WAL guards.
"""Guardie NVMe Win32, rilevamento cloud-mount, Named Mutex fail-closed e isolamento WAL."""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nvme_mutex_wal import (  # noqa: F401
    _FILE_ATTRIBUTE_REPARSE_POINT,
    _HELD_MUTEX_TL,
    _canon_wal_path,
    _harden_posix_dir,
    _held_mutex_counts,
    _is_mutex_kind_held,
    _is_safe_wal_dir,
    _resolve_wal_env_tmp,
    _strip_win_nt_prefix,
    _wal_dir_has_active_file,
    assert_lock_order_for_mutex,
    canonical_mutex_path,
    clear_win32_last_error,
    get_held_mutex_names,
    get_named_mutex_name,
    get_repo_batch_mutex_name,
    get_scoped_wal_dirs,
    get_tensor_active_mutex_name,
    get_win32_last_error,
    has_scoped_active_wal,
    is_queue_lock_held,
    is_repo_batch_lock_held,
    register_held_mutex,
    repo_path_hash,
    repo_path_hash12,
    repo_wal_bucket_hash,
    unregister_held_mutex,
)

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED_0 = 0x00000080
WAIT_TIMEOUT = 0x00000102
ERROR_ACCESS_DENIED = 5

_CSIDL_LOCAL_APPDATA = 0x001C
_DRIVE_REMOTE = 4
_CLOUD_MOUNT_SEGMENTS = frozenset(
    {
        "il mio drive",
        "my drive",
        "google drive",
        "googledrive",
        "onedrive",
        "dropbox",
        "icloud",
        "iclouddrive",
    }
)
_CLOUD_VOL_MARKERS = ("google", "drivefs", "rclone", "webdav")

_SHELL32_CACHE: Any = None
_KERNEL32_CACHE: Any = None
_DRIVE_K32_CACHE: Any = None
_DRIVE_CLOUD_CACHE: Dict[str, bool] = {}
_POSIX_LOCKS_GUARD = threading.Lock()
_POSIX_LOCKS: Dict[str, Tuple[int, int, int]] = {}


def get_kernel32() -> Any:
    """Inizializza in modo lazy kernel32 tramite ctypes.WinDLL(..., use_last_error=True)."""
    global _KERNEL32_CACHE
    if sys.platform != "win32":
        return None
    if _KERNEL32_CACHE is not None:
        return _KERNEL32_CACHE
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    dll.CreateMutexW.restype = ctypes.c_void_p
    dll.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    dll.WaitForSingleObject.restype = ctypes.c_uint32
    dll.ReleaseMutex.argtypes = [ctypes.c_void_p]
    dll.ReleaseMutex.restype = ctypes.c_bool
    dll.CloseHandle.argtypes = [ctypes.c_void_p]
    dll.CloseHandle.restype = ctypes.c_bool
    dll.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
    dll.OpenMutexW.restype = ctypes.c_void_p
    dll.GetLastError.argtypes = []
    dll.GetLastError.restype = ctypes.c_uint32
    dll.GetCurrentThreadId.argtypes = []
    dll.GetCurrentThreadId.restype = ctypes.c_uint32
    _KERNEL32_CACHE = dll
    return _KERNEL32_CACHE


def is_win32_handle_valid(handle: Optional[int]) -> bool:
    """Verifica se l'handle Win32 e un intero positivo valido (non None/bool)."""
    if handle is None or isinstance(handle, bool):
        return False
    try:
        return int(handle) > 0
    except (TypeError, ValueError):
        return False


def _close_handle_quietly(active_k32: Any, handle_val: Any) -> None:
    try:
        active_k32.CloseHandle(ctypes.c_void_p(int(handle_val)))
    except (OSError, TypeError, ValueError):
        pass


def create_or_open_named_mutex(
    name: str,
    wait_ms: int = 0,
    *,
    k32: Any = None,
) -> Tuple[Optional[int], bool, Optional[str]]:
    """Crea/apre e attende un Named Mutex Win32 fail-closed restituendo
    (handle, acquired, error).
    """
    if sys.platform != "win32":
        return None, False, "non_win32"
    active_k32 = k32 if k32 is not None else get_kernel32()
    if active_k32 is None:
        return None, False, "kernel32_unavailable"
    invalid_h = ctypes.c_void_p(-1).value
    handle: Any = None
    try:
        clear_win32_last_error()
        handle = active_k32.CreateMutexW(None, False, str(name))
        err = get_win32_last_error()
        if not handle or handle == invalid_h:
            return None, False, f"create_mutex_failed:{err}"
        h_int = int(handle)
        if h_int <= 0:
            return None, False, "invalid_mutex_handle"
        clear_win32_last_error()
        wait_rc = int(
            active_k32.WaitForSingleObject(
                ctypes.c_void_p(h_int), ctypes.c_uint32(max(0, int(wait_ms)))
            )
        )
        if wait_rc in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
            return h_int, True, None
        wait_err = get_win32_last_error()
        _close_handle_quietly(active_k32, h_int)
        return (
            (None, False, "timeout")
            if wait_rc == WAIT_TIMEOUT
            else (None, False, f"wait_failed:{wait_rc}:err={wait_err}")
        )
    except Exception as exc:
        if handle and handle != invalid_h:
            _close_handle_quietly(active_k32, handle)
        return None, False, f"win32_mutex_error:{exc}"


def try_acquire_mutex_nonblocking(name: str, *, k32: Any = None) -> Optional[int]:
    """Tenta l'acquisizione non bloccante: handle (>0) se ok, None se busy,
    -1 se errore/non-Win32.
    """
    if sys.platform != "win32":
        return -1
    handle, acquired, err = create_or_open_named_mutex(name, wait_ms=0, k32=k32)
    if acquired and handle is not None and int(handle) > 0:
        return int(handle)
    return None if err == "timeout" else -1


def _release_and_close_win32_handle(active_k32: Any, h_int: int) -> None:
    """Rilascia il mutex Win32 e chiude sempre l'handle nel blocco finally."""
    h_ptr = ctypes.c_void_p(h_int)
    try:
        active_k32.ReleaseMutex(h_ptr)
    finally:
        active_k32.CloseHandle(h_ptr)


def release_win32_mutex(handle: Optional[int], *, k32: Any = None) -> None:
    """Rilascia e chiude in sicurezza un handle mutex Win32 valido."""
    if sys.platform != "win32" or handle is None or isinstance(handle, bool):
        return
    try:
        h_int = int(handle)
    except (TypeError, ValueError):
        return
    if h_int <= 0:
        return
    active_k32 = k32 if k32 is not None else get_kernel32()
    if active_k32 is None:
        return
    try:
        _release_and_close_win32_handle(active_k32, h_int)
    except (OSError, TypeError, ValueError):
        pass


def _get_shell32() -> Any:
    global _SHELL32_CACHE
    if sys.platform != "win32":
        return None
    if _SHELL32_CACHE is None:
        _SHELL32_CACHE = ctypes.WinDLL("shell32", use_last_error=True)
    return _SHELL32_CACHE


def _get_kernel32() -> Any:
    global _DRIVE_K32_CACHE
    if sys.platform != "win32":
        return None
    if _DRIVE_K32_CACHE is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetDriveTypeW.argtypes, k32.GetDriveTypeW.restype = [ctypes.c_wchar_p], ctypes.c_uint32
        _DRIVE_K32_CACHE = k32
    return _DRIVE_K32_CACHE


def _win32_shell_local_appdata() -> Optional[Path]:
    if (shell32 := _get_shell32()) is None:
        return None
    try:
        buf = ctypes.create_unicode_buffer(260)
        if (
            shell32.SHGetFolderPathW(None, _CSIDL_LOCAL_APPDATA, None, 0, buf) == 0
            and buf.value.strip()
        ):
            cand = Path(buf.value.strip()).resolve()
            return None if is_cloud_mount_path(cand) else cand
    except (OSError, AttributeError, ValueError):
        return None
    return None


_ORIG_WIN32_SHELL_APPDATA = _win32_shell_local_appdata
_INITIAL_XDG_DATA_HOME: str = str(os.environ.get("XDG_DATA_HOME", "")).strip()


def _posix_ex06_temp_roots(*, env: Optional[Mapping[str, str]] = None) -> Tuple[Path, ...]:
    src_env = env if env is not None else os.environ
    roots: List[Path] = [
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/var/tmp").resolve(),
    ]
    for env_k in ("TMPDIR", "TEMP", "TMP"):
        if ev := str(src_env.get(env_k, "")).strip():
            roots.append(Path(ev).expanduser().resolve())
    return tuple(roots)


def _resolve_posix_data_base(*, env: Optional[Mapping[str, str]] = None) -> Path:
    """Risolve base EX-06 POSIX (${XDG_DATA_HOME:-~/.local/share}) rifiutando /tmp e cloud-mount."""
    src_env = env if env is not None else os.environ
    raw_xdg = str(src_env.get("XDG_DATA_HOME", "")).strip()
    cand = Path(raw_xdg).expanduser() if raw_xdg else (Path.home() / ".local" / "share")
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su base POSIX EX-06: {cand}")
    resolved = cand.resolve()
    if is_cloud_mount_path(resolved):
        raise OSError(f"Base POSIX EX-06 non puo risiedere su cloud-mount: {resolved}")
    for t_root in _posix_ex06_temp_roots(env=src_env):
        if resolved == t_root or resolved.is_relative_to(t_root):
            raise OSError(f"Base POSIX EX-06 non puo risiedere in TEMP (/tmp): {resolved}")
    return resolved


def ensure_ex06_dir_permissions(dir_path: Path) -> None:
    """Crea directory EX-06 e applica chmod 0o700 su POSIX (incluso parent nk_hub)."""
    to_chmod: List[Path] = []
    cur = dir_path
    while (
        sys.platform != "win32" and cur != cur.parent and (not cur.exists() or cur.name == "nk_hub")
    ):
        to_chmod.append(cur)
        if cur.exists() and cur.name == "nk_hub":
            break
        cur = cur.parent
    dir_path.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        for p in to_chmod or [dir_path]:
            os.chmod(p, 0o700)


def _resolve_non_win32_appdata(
    src_env: Mapping[str, str], env: Any, platform_name: Any, shell_appdata_fn: Any
) -> Path:
    cur_xdg = str(src_env.get("XDG_DATA_HOME", "")).strip()
    if (
        env is None
        and platform_name is None
        and shell_appdata_fn is None
        and _win32_shell_local_appdata is not _ORIG_WIN32_SHELL_APPDATA
        and (not cur_xdg or cur_xdg == _INITIAL_XDG_DATA_HOME)
    ):
        if (patched := _win32_shell_local_appdata()) is not None:
            return patched
    return _resolve_posix_data_base(env=src_env)


def resolve_local_appdata_dir(
    *,
    env: Optional[Mapping[str, str]] = None,
    platform_name: Optional[str] = None,
    shell_appdata_fn: Optional[Callable[[], Optional[Path]]] = None,
) -> Path:
    """
    Risolve base EX-06 locale: SHGetFolderPathW/LOCALAPPDATA su Win32 o XDG/.local/share su POSIX.
    """
    plat = platform_name if platform_name is not None else sys.platform
    src_env = env if env is not None else os.environ
    if plat == "win32":
        shell_dir = (shell_appdata_fn or _win32_shell_local_appdata)()
        if shell_dir is not None:
            return shell_dir
        env_la = str(src_env.get("LOCALAPPDATA", "")).strip()
        if env_la:
            cand = Path(env_la).expanduser().resolve()
            if not is_cloud_mount_path(cand):
                return cand
        return Path(tempfile.gettempdir()).resolve()
    return _resolve_non_win32_appdata(src_env, env, platform_name, shell_appdata_fn)


def _probe_win32_drive_cloud(drive_root: str) -> bool:
    if (k32 := _get_kernel32()) is None:
        return False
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
    """True se il percorso ricade su drive o cartella cloud-mount (Google Drive/OneDrive/ecc.)."""
    raw = str(path or "").strip()
    if not raw:
        return False
    try:
        parts_low = [p.lower().strip() for p in Path(raw).parts if p]
    except (ValueError, TypeError):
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
        Path(v).resolve() for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k, "").strip())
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


def prepare_posix_lock_path(mutex_name: str) -> str:
    """
    Prepara in modo fail-closed nk_2pc_posix_locks[_<uid>]/<sha16>.lock verificando reparse e UID.
    """
    uid = os.getuid() if hasattr(os, "getuid") else None
    lock_dir = Path(tempfile.gettempdir()) / (
        f"nk_2pc_posix_locks_{uid}" if uid is not None else "nk_2pc_posix_locks"
    )
    _harden_posix_dir(lock_dir, create=True, label="POSIX lock")
    h16 = hashlib.sha256(mutex_name.lower().encode("utf-8")).hexdigest()[:16]
    lock_path_obj = lock_dir / f"{h16}.lock"
    if is_reparse_entry(lock_dir) or is_reparse_entry(lock_path_obj):
        raise OSError(f"Reparse point vietato su POSIX lock: {lock_path_obj}")
    return str(lock_path_obj)


_prepare_posix_lock_path = prepare_posix_lock_path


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
        self._posix_lock_path, self._posix_fd = lock_path, entry[1]
        self._posix_depth += 1
        self._acquired = True
        return True

    def _try_open_posix_lock(self, lock_path: str, tid: int) -> bool:
        if is_reparse_entry(Path(lock_path)):
            raise OSError(f"Reparse point vietato su lock file POSIX: {lock_path}")
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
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
        lock_path = prepare_posix_lock_path(self.mutex_name)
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
            self._posix_lock_path = self._posix_fd = None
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
        """Acquisisce il mutex Win32 o POSIX in modalita fail-closed."""
        assert_lock_order_for_mutex(self.mutex_name)
        if sys.platform != "win32":
            self._acquire_posix()
            register_held_mutex(self.mutex_name)
            return self
        handle, ok, err = create_or_open_named_mutex(self.mutex_name, wait_ms=self.wait_ms)
        if ok and handle is not None:
            self._handle = int(handle)
            self._acquired = True
            register_held_mutex(self.mutex_name)
            return self
        if err == "timeout":
            raise TimeoutError(f"Timeout acquisizione mutex {self.mutex_name} ({self.wait_ms}ms)")
        raise OSError(f"Errore mutex Win32 {self.mutex_name}: {err or 'unknown'}")

    def release(self) -> None:
        """Rilascia il mutex acquisito."""
        was_acquired = self._acquired
        if sys.platform != "win32":
            try:
                self._release_posix()
            finally:
                if was_acquired:
                    unregister_held_mutex(self.mutex_name)
            return
        try:
            if self._handle is not None:
                release_win32_mutex(self._handle)
                self._handle = None
        finally:
            self._acquired = False
            if was_acquired:
                unregister_held_mutex(self.mutex_name)

    def __enter__(self) -> "FailClosedNamedMutex":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()


__all__ = [
    "ERROR_ACCESS_DENIED",
    "FailClosedNamedMutex",
    "WAIT_ABANDONED_0",
    "WAIT_OBJECT_0",
    "WAIT_TIMEOUT",
    "assert_lock_order_for_mutex",
    "canonical_mutex_path",
    "clear_win32_last_error",
    "create_or_open_named_mutex",
    "ensure_ex06_dir_permissions",
    "ensure_nvme_local_dir",
    "get_held_mutex_names",
    "get_kernel32",
    "get_named_mutex_name",
    "get_repo_batch_mutex_name",
    "get_scoped_wal_dirs",
    "get_tensor_active_mutex_name",
    "get_win32_last_error",
    "has_scoped_active_wal",
    "is_cloud_mount_path",
    "is_queue_lock_held",
    "is_repo_batch_lock_held",
    "is_temp_workspace",
    "is_win32_handle_valid",
    "prepare_posix_lock_path",
    "register_held_mutex",
    "release_win32_mutex",
    "repo_path_hash",
    "repo_path_hash12",
    "repo_wal_bucket_hash",
    "resolve_local_appdata_dir",
    "try_acquire_mutex_nonblocking",
    "unregister_held_mutex",
]
