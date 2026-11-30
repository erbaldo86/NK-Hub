"""Gestione Win32 Job Object, snapshot processi/thread e campionamento RSS."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Any, Optional

from .constants import (
    INVALID_HANDLE_VALUE,
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS,
    JOB_OBJECT_LIMIT_JOB_MEMORY,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JobObjectExtendedLimitInformation,
    PROCESSENTRY32,
    PROCESS_MEMORY_COUNTERS,
    PROCESS_QUERY_INFORMATION,
    PROCESS_SET_QUOTA,
    PROCESS_TERMINATE,
    RESUME_THREAD_ERROR,
    TH32CS_SNAPTHREAD,
    THREADENTRY32,
    THREAD_SUSPEND_RESUME,
    _RSSMonitorState,
    _facade_attr,
)
from .win32_rss_monitor import (
    _collect_descendant_pids,  # noqa: F401
    _get_process_memory_rss_impl,
    _terminate_process_tree_fallback_impl,
)

try:
    import psutil

    _HAS_PSUTIL = True
except ImportError:
    psutil = None
    _HAS_PSUTIL = False


def _init_win32_handles() -> tuple[Any, Any]:
    """Inizializza le librerie ctypes Win32 kernel32 e psapi con firme strict."""
    if sys.platform != "win32":
        return None, None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    for fn_name, argt, rest in (
        ("CreateToolhelp32Snapshot", [wintypes.DWORD, wintypes.DWORD], ctypes.c_void_p),
        ("Process32First", [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32)], wintypes.BOOL),
        ("Process32Next", [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32)], wintypes.BOOL),
        ("Thread32First", [ctypes.c_void_p, ctypes.POINTER(THREADENTRY32)], wintypes.BOOL),
        ("Thread32Next", [ctypes.c_void_p, ctypes.POINTER(THREADENTRY32)], wintypes.BOOL),
        ("OpenProcess", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], ctypes.c_void_p),
        ("OpenThread", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], ctypes.c_void_p),
        ("ResumeThread", [ctypes.c_void_p], wintypes.DWORD),
        ("CloseHandle", [ctypes.c_void_p], wintypes.BOOL),
        ("CreateJobObjectW", [ctypes.c_void_p, wintypes.LPCWSTR], ctypes.c_void_p),
        ("SetInformationJobObject", [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
        ("AssignProcessToJobObject", [ctypes.c_void_p, ctypes.c_void_p], wintypes.BOOL),
    ):
        fn = getattr(k32, fn_name)
        fn.argtypes = argt
        fn.restype = rest
    if hasattr(k32, "K32GetProcessMemoryInfo"):
        k32.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    try:
        psapi_dll = ctypes.WinDLL("psapi", use_last_error=True)
        psapi_dll.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        psapi_dll.GetProcessMemoryInfo.restype = wintypes.BOOL
    except Exception:
        psapi_dll = None
    return k32, psapi_dll


_kernel32, _psapi = _init_win32_handles()


def _configure_kill_on_close_job(
    k32: Any,
    h_job: int,
    *,
    max_memory_bytes: int = 0,
    max_active_processes: int = 64,
) -> bool:
    """Configura KILL_ON_JOB_CLOSE, ActiveProcessLimit e JobMemoryLimit sul Job Object."""
    try:
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        info.BasicLimitInformation.ActiveProcessLimit = max(1, int(max_active_processes))
        if int(max_memory_bytes) > 0:
            flags |= JOB_OBJECT_LIMIT_JOB_MEMORY
            info.JobMemoryLimit = int(max_memory_bytes)
        info.BasicLimitInformation.LimitFlags = flags
        ok_info = k32.SetInformationJobObject(
            ctypes.c_void_p(h_job),
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if ok_info:
            return True
    except Exception as exc:
        sys.stderr.write(f"[DAST_WIN32_WARN] SetInformationJobObject failed: {exc}\n")
    k32.CloseHandle(ctypes.c_void_p(h_job))
    return False


def _create_kill_on_close_job(
    max_memory_bytes: int = 0,
    max_active_processes: int = 64,
) -> Optional[int]:
    """Crea e configura un Job Object Win32 con limiti kill-on-close, processi e memoria."""
    sys_mod = _facade_attr("sys", sys)
    k32 = _facade_attr("_kernel32", _kernel32)
    if sys_mod.platform != "win32" or k32 is None:
        return None
    try:
        h_job = k32.CreateJobObjectW(None, None)
        if not h_job or h_job == INVALID_HANDLE_VALUE:
            return None
        if not _configure_kill_on_close_job(
            k32, int(h_job), max_memory_bytes=max_memory_bytes, max_active_processes=max_active_processes
        ):
            return None
        return int(h_job)
    except Exception:
        return None


def _assign_pid_to_job(job_handle: int, pid: int) -> bool:
    """Associa un PID esistente al Job Object Win32 specificato."""
    sys_mod = _facade_attr("sys", sys)
    k32 = _facade_attr("_kernel32", _kernel32)
    if sys_mod.platform != "win32" or not job_handle or not pid or k32 is None:
        return False
    try:
        h_proc = k32.OpenProcess(
            PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_INFORMATION,
            False,
            pid,
        )
        if not h_proc or h_proc == INVALID_HANDLE_VALUE:
            return False
        try:
            assigned = k32.AssignProcessToJobObject(
                ctypes.c_void_p(job_handle),
                ctypes.c_void_p(h_proc),
            )
            return bool(assigned)
        finally:
            k32.CloseHandle(ctypes.c_void_p(h_proc))
    except Exception:
        return False


def _resume_process_primary_thread(pid: int) -> bool:
    """Riprende i thread sospesi del processo figlio creato con CREATE_SUSPENDED."""
    sys_mod = _facade_attr("sys", sys)
    k32 = _facade_attr("_kernel32", _kernel32)
    if sys_mod.platform != "win32" or not pid or k32 is None:
        return False
    resumed_any = False
    try:
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return False
        try:
            te = THREADENTRY32()
            te.dwSize = ctypes.sizeof(THREADENTRY32)
            if k32.Thread32First(ctypes.c_void_p(snap), ctypes.byref(te)):
                while True:
                    if int(te.th32OwnerProcessID) == int(pid):
                        h_thread = k32.OpenThread(
                            THREAD_SUSPEND_RESUME,
                            False,
                            te.th32ThreadID,
                        )
                        if h_thread and h_thread != INVALID_HANDLE_VALUE:
                            try:
                                for _ in range(8):
                                    prev_cnt = k32.ResumeThread(ctypes.c_void_p(h_thread))
                                    if prev_cnt == RESUME_THREAD_ERROR:
                                        break
                                    resumed_any = True
                                    if prev_cnt <= 1:
                                        break
                            finally:
                                k32.CloseHandle(ctypes.c_void_p(h_thread))
                    if not k32.Thread32Next(ctypes.c_void_p(snap), ctypes.byref(te)):
                        break
        finally:
            k32.CloseHandle(ctypes.c_void_p(snap))
    except Exception:
        return False
    return resumed_any


def _assign_to_kill_on_close_job(pid: int) -> Optional[int]:
    """Associa il processo a un Job Object Win32 con flag KILL_ON_JOB_CLOSE."""
    create_fn = _facade_attr("_create_kill_on_close_job", _create_kill_on_close_job)
    assign_fn = _facade_attr("_assign_pid_to_job", _assign_pid_to_job)
    k32 = _facade_attr("_kernel32", _kernel32)
    job_handle = create_fn()
    if job_handle is None:
        return None
    if assign_fn(job_handle, pid):
        return job_handle
    if k32 is not None:
        try:
            k32.CloseHandle(ctypes.c_void_p(job_handle))
        except Exception:
            pass
    return None


def _close_job_handle_safe(job_handle: Optional[int]) -> None:
    """Chiude in sicurezza un handle di Job Object Win32 se valido."""
    k32 = _facade_attr("_kernel32", _kernel32)
    if job_handle is not None and k32 is not None:
        try:
            k32.CloseHandle(ctypes.c_void_p(job_handle))
        except Exception:
            pass


def _terminate_process_tree_fallback(pid: int) -> int:
    """Termina ricorsivamente l'albero dei processi delegando a win32_rss_monitor."""
    return _terminate_process_tree_fallback_impl(pid, _kernel32, facade_attr_fn=_facade_attr)


def _get_process_memory_rss(
    pid: int,
    p_process: Optional[Any] = None,
    rss_state: Optional[_RSSMonitorState] = None,
) -> int:
    """Calcola la memoria RSS totale delegando a win32_rss_monitor."""
    return _get_process_memory_rss_impl(
        pid, p_process, rss_state,
        default_has_psutil=_HAS_PSUTIL, default_k32=_kernel32, default_psapi=_psapi,
        facade_attr_fn=_facade_attr,
    )
