# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib Win32/POSIX owner PID validation and liveness probes for worker-fence.
"""Pure-stdlib Win32/POSIX owner PID validation and process liveness helpers for worker-fence/v1."""

from __future__ import annotations

import errno
import os
from typing import Any, Optional

_MAX_PID_VAL = 0x7FFFFFFF
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_STILL_ACTIVE = 259
_WIN_ERROR_INVALID_PARAMETER = 87
_WIN_KERNEL32: Any = None


def _get_win_kernel32() -> Any:
    global _WIN_KERNEL32
    if _WIN_KERNEL32 is not None:
        return _WIN_KERNEL32
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    k32.GetExitCodeProcess.restype = ctypes.c_bool
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_bool
    _WIN_KERNEL32 = k32
    return k32


def _is_pid_alive_win32(pid: int) -> bool:
    import ctypes

    k32 = _get_win_kernel32()
    invalid_h = ctypes.c_void_p(-1).value
    handle = k32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle or handle == invalid_h:
        return ctypes.get_last_error() != _WIN_ERROR_INVALID_PARAMETER
    try:
        exit_code = ctypes.c_ulong(0)
        if not k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return True
        return exit_code.value == _WIN_STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


def _is_pid_alive_posix(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH


def is_valid_owner_pid(val: Any) -> bool:
    """Return True iff val is a strictly positive 32-bit integer PID (excluding bool)."""
    return not isinstance(val, bool) and isinstance(val, int) and 0 < val <= _MAX_PID_VAL


def is_pid_alive(pid: Any) -> bool:
    """Return True if pid is alive or indeterminate (fail-safe: never mark live PID dead)."""
    if not is_valid_owner_pid(pid):
        return False
    try:
        return _is_pid_alive_win32(int(pid)) if os.name == "nt" else _is_pid_alive_posix(int(pid))
    except OSError:
        return True


def parse_owner_pid(raw_pid: Any, *, default_pid: Optional[int] = None) -> Optional[int]:
    """Validate optional owner_pid; return fallback PID when omitted/None, or None if invalid."""
    if raw_pid is None:
        eff = os.getpid() if default_pid is None else default_pid
        return int(eff) if is_valid_owner_pid(eff) else None
    return int(raw_pid) if is_valid_owner_pid(raw_pid) else None


def resolve_cli_owner_pid(explicit_pid: Any = None) -> int:
    """Resolve CLI owner_pid: explicit -> live parent PID -> current process PID."""
    if explicit_pid is not None:
        return int(explicit_pid)
    ppid = os.getppid()
    if is_valid_owner_pid(ppid) and is_pid_alive(ppid):
        return int(ppid)
    return int(os.getpid())


__all__ = [
    "is_pid_alive",
    "is_valid_owner_pid",
    "parse_owner_pid",
    "resolve_cli_owner_pid",
]
