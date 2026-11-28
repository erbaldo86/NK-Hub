# -*- coding: utf-8 -*-
"""Sostituzione atomica Win32 MoveFileExW + shadow-swap con retry backoff (pure stdlib)."""

from __future__ import annotations

import os
import random
import shutil
import time
from pathlib import Path
from typing import Any

MOVEFILE_REPLACE_EXISTING = 0x00000001
MOVEFILE_COPY_ALLOWED = 0x00000002
MOVEFILE_WRITE_THROUGH = 0x00000008

ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33

_RETRY_WIN32_ERRORS = (ERROR_SHARING_VIOLATION, ERROR_ACCESS_DENIED, ERROR_LOCK_VIOLATION)
_KERNEL32_MOVE_CACHE: Any = None


def _get_kernel32_move() -> Any:
    """Inizializza pigramente kernel32 con MoveFileExW e GetLastError su Windows."""
    global _KERNEL32_MOVE_CACHE
    if _KERNEL32_MOVE_CACHE is not None:
        return _KERNEL32_MOVE_CACHE
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    k32.MoveFileExW.restype = ctypes.c_bool
    k32.GetLastError.argtypes = []
    k32.GetLastError.restype = ctypes.c_uint32
    _KERNEL32_MOVE_CACHE = k32
    return _KERNEL32_MOVE_CACHE


def _move_file_ex_with_retry(
    src_str: str, dst_str: str, retries: int, os_mod: Any, time_mod: Any, k32: Any
) -> bool:
    """Tenta MoveFileExW con fallback os.replace e exponential backoff."""
    import ctypes

    flags = MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH | MOVEFILE_COPY_ALLOWED
    for attempt in range(retries):
        if k32.MoveFileExW(src_str, dst_str, flags):
            return True
        err = (ctypes.get_last_error() if hasattr(ctypes, "get_last_error") else 0) or k32.GetLastError()
        if err not in _RETRY_WIN32_ERRORS:
            try:
                os_mod.replace(src_str, dst_str)
                return True
            except OSError:
                pass
        time_mod.sleep(random.uniform(0.010, min(0.080 * (1.6 ** attempt), 1.500)))
    return False


def _shadow_swap_replace(
    src: Path,
    dst: Path,
    dst_str: str,
    retries: int,
    os_mod: Any,
    time_mod: Any,
) -> bool:
    """Fallback shadow-swap su file bloccati in lettura/scansione su Windows."""
    ts_tag = f"{os_mod.getpid()}_{int(time_mod.time() * 1000)}.tmp"
    shadow_tmp = dst.parent / f".shadow_{dst.name}_{ts_tag}"
    old_tmp = dst.parent / f".old_{dst.name}_{ts_tag}"
    for _ in range(retries):
        try:
            shutil.copy2(src, shadow_tmp)
            if dst.exists():
                try:
                    os_mod.replace(dst_str, str(old_tmp))
                except OSError:
                    pass
            os_mod.replace(str(shadow_tmp), dst_str)
            for stale_p in (old_tmp, src):
                try:
                    stale_p.unlink(missing_ok=True)
                except OSError:
                    pass
            return True
        except OSError:
            time_mod.sleep(random.uniform(0.010, 0.080))
    return False


def win32_atomic_replace_file(
    src_path: Path,
    dst_path: Path,
    *,
    max_retries: int = 8,
    os_mod: Any = None,
    time_mod: Any = None,
    kernel32: Any = None,
) -> None:
    """Sostituisce dst_path con src_path usando MoveFileExW, shadow-swap e fallback os.replace."""
    src, dst = Path(src_path), Path(dst_path)
    src_str, dst_str = str(src.resolve()), str(dst.resolve())
    eff_os = os_mod if os_mod is not None else os
    eff_time = time_mod if time_mod is not None else time
    retries = max(1, int(max_retries))
    if eff_os.name == "nt":
        eff_k32 = kernel32 if kernel32 is not None else _get_kernel32_move()
        if eff_k32 is not None:
            if _move_file_ex_with_retry(src_str, dst_str, retries, eff_os, eff_time, eff_k32):
                return
            if _shadow_swap_replace(src, dst, dst_str, retries, eff_os, eff_time):
                return
    eff_os.replace(src_str, dst_str)
