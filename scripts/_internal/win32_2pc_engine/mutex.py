#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Reentrant RAII Win32NamedMutex with POSIX flock fallback for atomic 2PC locking.
"""Gestore RAII rientrante Win32NamedMutex con fallback POSIX flock."""

from __future__ import annotations

import ctypes
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from _internal.nk_common.nvme_storage_guards import (
    assert_lock_order_for_mutex,
    clear_win32_last_error as _common_clear_win32_last_error,
    is_win32_handle_valid,
    prepare_posix_lock_path,
    register_held_mutex,
    unregister_held_mutex,
)

from . import constants as _consts
from .constants import (  # noqa: F401
    Win32LockError,
    Win32LockTimeoutError,
    _StdlibIPCPointerReturn,
    _StdlibTwoPhaseCommitPrepare,
    _StdlibTwoPhaseCommitVerdict,
    _assert_finite_float,
    compute_sha256,
    get_mutex_name_for_path,
    load_ipc_contract_classes_for_dir,
)


def _clear_win32_last_error() -> None:
    """Azzera il codice di errore Win32 thread-local su piattaforme supportate."""
    _common_clear_win32_last_error()


class Win32NamedMutex:
    """Gestore di contesto RAII rientrante per Named Mutex di Windows con fallback POSIX flock."""

    def __init__(
        self,
        name_or_path: Union[str, Path],
        timeout_ms: int = 5000,
        is_path: bool = True,
    ) -> None:
        self.name = get_mutex_name_for_path(name_or_path) if is_path else str(name_or_path)
        self.timeout_ms = timeout_ms
        self.handle: Optional[int] = None
        self.acquired: bool = False
        self.abandoned: bool = False
        self.abandoned_recovered: bool = False
        self._owning_thread_id: Optional[int] = None
        self._reentry_depth: int = 0
        self._last_wait_result: Optional[int] = None

    def __enter__(self) -> "Win32NamedMutex":
        self.acquire()
        if self._last_wait_result == _consts.WAIT_ABANDONED_0 or self.abandoned:
            self.abandoned = True
            self.abandoned_recovered = True
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()

    def _get_posix_held_map(self) -> Dict[str, Tuple[int, int]]:
        held = getattr(_consts._POSIX_HELD_LOCKS, "locks", None)
        if held is None:
            held = {}
            _consts._POSIX_HELD_LOCKS.locks = held
        return held

    def _acquire_posix(self) -> None:
        fcntl_mod = _consts._fcntl
        if fcntl_mod is None:
            raise Win32LockError("Nessun backend mutex disponibile (kernel32/fcntl assenti).")
        current_thread, held_map = threading.get_ident(), self._get_posix_held_map()
        if self.name in held_map:
            self.handle, _ = held_map[self.name]
            held_map[self.name] = (self.handle, held_map[self.name][1] + 1)
            self.acquired, self.abandoned, self.abandoned_recovered = True, False, False
            self._owning_thread_id, self._reentry_depth, self._last_wait_result = (
                current_thread,
                1,
                _consts.WAIT_OBJECT_0,
            )
            return
        try:
            lock_file = prepare_posix_lock_path(self.name)
        except OSError as exc:
            raise Win32LockError(str(exc)) from exc
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        deadline = (
            None
            if self.timeout_ms == _consts.INFINITE
            else (time.monotonic() + max(0.0, float(self.timeout_ms)) / 1000.0)
        )
        while True:
            try:
                fcntl_mod.flock(fd, fcntl_mod.LOCK_EX | fcntl_mod.LOCK_NB)
                held_map[self.name] = (fd, 1)
                self.handle, self.acquired, self.abandoned, self.abandoned_recovered = (
                    fd,
                    True,
                    False,
                    False,
                )
                self._owning_thread_id, self._reentry_depth, self._last_wait_result = (
                    current_thread,
                    1,
                    _consts.WAIT_OBJECT_0,
                )
                return
            except (BlockingIOError, OSError):
                if deadline is not None and time.monotonic() >= deadline:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    raise Win32LockTimeoutError(
                        f"Timed out after {self.timeout_ms}ms waiting for mutex '{self.name}'"
                    )
                time.sleep(0.005)

    def acquire(self) -> None:
        """Acquisisce in modo rientrante l'handle e la proprieta del mutex con verifica thread."""
        assert_lock_order_for_mutex(self.name)
        k32 = _consts._get_active_kernel32()
        if self.acquired:
            curr_tid = threading.get_ident() if k32 is None else k32.GetCurrentThreadId()
            if self._owning_thread_id is not None and self._owning_thread_id != curr_tid:
                raise Win32LockError(
                    f"Named Mutex thread affinity violation: owned by "
                    f"{self._owning_thread_id}, requested by {curr_tid}."
                )
            self._reentry_depth += 1
            return
        if k32 is None:
            self._acquire_posix()
            register_held_mutex(self.name)
            return
        current_thread = k32.GetCurrentThreadId()
        _clear_win32_last_error()
        handle = k32.CreateMutexW(None, False, self.name)
        err = _consts._get_win32_last_error()
        if (
            not handle
            or handle == _consts.INVALID_HANDLE_VALUE
            or not is_win32_handle_valid(handle)
        ):
            raise Win32LockError(f"Failed to create/open mutex '{self.name}'. Win32 Error: {err}")
        self.handle = handle
        _clear_win32_last_error()
        wait_res = k32.WaitForSingleObject(self.handle, ctypes.c_uint32(self.timeout_ms))
        self._last_wait_result = wait_res
        if wait_res in (_consts.WAIT_OBJECT_0, _consts.WAIT_ABANDONED_0):
            is_abandoned = wait_res == _consts.WAIT_ABANDONED_0
            self.acquired, self.abandoned, self.abandoned_recovered = (
                True,
                is_abandoned,
                is_abandoned,
            )
            self._owning_thread_id, self._reentry_depth = current_thread, 1
            register_held_mutex(self.name)
        elif wait_res == _consts.WAIT_TIMEOUT:
            self._cleanup_handle()
            raise Win32LockTimeoutError(
                f"Timed out after {self.timeout_ms}ms waiting for mutex '{self.name}'"
            )
        else:
            last_err = _consts._get_win32_last_error()
            self._cleanup_handle()
            raise Win32LockError(
                f"WaitForSingleObject failed on mutex '{self.name}' with code {wait_res}. "
                f"Win32 Error: {last_err}"
            )

    def _release_posix(self) -> None:
        fcntl_mod, current_thread = _consts._fcntl, threading.get_ident()
        if not self.acquired:
            try:
                os.close(self.handle)  # type: ignore[arg-type]
            except OSError:
                pass
            self.handle = None
            return
        if self._owning_thread_id is not None and self._owning_thread_id != current_thread:
            raise Win32LockError(
                f"Named Mutex thread affinity violation: acquired by thread "
                f"{self._owning_thread_id} but released by thread {current_thread}."
            )
        if self._reentry_depth > 1:
            self._reentry_depth -= 1
            return
        held_map = self._get_posix_held_map()
        fd_entry = held_map.get(self.name)
        try:
            if fd_entry is not None and fd_entry[1] > 1:
                held_map[self.name] = (fd_entry[0], fd_entry[1] - 1)
            else:
                held_map.pop(self.name, None)
                if fcntl_mod is not None:
                    try:
                        fcntl_mod.flock(self.handle, fcntl_mod.LOCK_UN)  # type: ignore[arg-type]
                    except OSError:
                        pass
                try:
                    os.close(self.handle)  # type: ignore[arg-type]
                except OSError:
                    pass
        finally:
            self.acquired, self._reentry_depth, self._owning_thread_id, self.handle = (
                False,
                0,
                None,
                None,
            )
            unregister_held_mutex(self.name)

    def release(self) -> None:
        """Rilascia il mutex verificando la profondita di rientranza e l'affinita del thread."""
        k32 = _consts._get_active_kernel32()
        if self.handle is None:
            return
        if k32 is None:
            self._release_posix()
            return
        current_thread = k32.GetCurrentThreadId()
        if not self.acquired:
            self._cleanup_handle()
            return
        if self._owning_thread_id is not None and self._owning_thread_id != current_thread:
            raise Win32LockError(
                f"Win32 Named Mutex thread affinity violation: acquired by thread "
                f"{self._owning_thread_id} but released by thread {current_thread}."
            )
        if self._reentry_depth > 1:
            self._reentry_depth -= 1
            return
        try:
            k32.ReleaseMutex(self.handle)
        finally:
            self.acquired, self._reentry_depth, self._owning_thread_id = False, 0, None
            self._cleanup_handle()
            unregister_held_mutex(self.name)

    def _cleanup_handle(self) -> None:
        """Chiude l'handle nativo del kernel."""
        k32 = _consts._get_active_kernel32()
        if k32 is not None and self.handle and self.handle != _consts.INVALID_HANDLE_VALUE:
            k32.CloseHandle(self.handle)
            self.handle = None


__all__ = [
    "Win32LockError",
    "Win32LockTimeoutError",
    "Win32NamedMutex",
    "compute_sha256",
    "get_mutex_name_for_path",
    "load_ipc_contract_classes_for_dir",
]
