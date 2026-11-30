# -*- coding: utf-8 -*-
"""Isolamento Win32 Job Object (KILL_ON_CLOSE), singleton kernel32 e spawn sicuro (pure stdlib -S)."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
from typing import Any, Dict, Optional, Sequence, Tuple

_JOB_EXTENDED_LIMIT_INFO = 9
_JOB_KILL_ON_CLOSE = 0x00002000
_CREATE_SUSPENDED = 0x00000004
_TH32CS_SNAPTHREAD = 0x00000004
_THREAD_SUSPEND_RESUME = 0x0002

_K32_LOCK = threading.Lock()
_K32_SINGLETON: Any = None
_K32_INITIALIZED = False


class _BasicLimitInfo(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOp", "WriteOp", "OtherOp", "ReadXfer", "WriteXfer", "OtherXfer")]


class _ExtendedLimitInfo(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInfo), ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _ThreadEntry32(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32),
        ("th32ThreadID", ctypes.c_uint32), ("th32OwnerProcessID", ctypes.c_uint32),
        ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long), ("dwFlags", ctypes.c_uint32),
    ]


def _win32_kernel32() -> Any:
    """Restituisce il singleton ctypes kernel32 configurato su Win32 o None altrove."""
    global _K32_SINGLETON, _K32_INITIALIZED
    if sys.platform != "win32":
        return None
    if _K32_INITIALIZED:
        return _K32_SINGLETON
    with _K32_LOCK:
        if _K32_INITIALIZED:
            return _K32_SINGLETON
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        k32.SetInformationJobObject.restype = ctypes.c_bool
        k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.AssignProcessToJobObject.restype = ctypes.c_bool
        k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.TerminateJobObject.restype = ctypes.c_bool
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_bool
        k32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        k32.Thread32First.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ThreadEntry32)]
        k32.Thread32First.restype = ctypes.c_bool
        k32.Thread32Next.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ThreadEntry32)]
        k32.Thread32Next.restype = ctypes.c_bool
        k32.OpenThread.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        k32.OpenThread.restype = ctypes.c_void_p
        k32.ResumeThread.argtypes = [ctypes.c_void_p]
        k32.ResumeThread.restype = ctypes.c_uint32
        _K32_SINGLETON = k32
        _K32_INITIALIZED = True
        return _K32_SINGLETON


def _create_kill_job(k32: Any) -> Optional[int]:
    """Crea un Job Object Win32 con terminazione automatica alla chiusura dell'handle."""
    if k32 is None or not (h_job := k32.CreateJobObjectW(None, None)):
        return None
    info = _ExtendedLimitInfo()
    info.BasicLimitInformation.LimitFlags = _JOB_KILL_ON_CLOSE
    if not k32.SetInformationJobObject(h_job, _JOB_EXTENDED_LIMIT_INFO, ctypes.byref(info), ctypes.sizeof(info)):
        k32.CloseHandle(h_job)
        return None
    return int(h_job)


def _close_job(k32: Any, h_job: Optional[int], terminate: bool = False) -> None:
    if k32 is None or not h_job:
        return
    if terminate:
        k32.TerminateJobObject(ctypes.c_void_p(h_job), 1)
    k32.CloseHandle(ctypes.c_void_p(h_job))


def _resume_single_thread(k32: Any, tid: int) -> bool:
    h_th = k32.OpenThread(_THREAD_SUSPEND_RESUME, False, tid)
    if not h_th:
        return False
    try:
        return k32.ResumeThread(ctypes.c_void_p(h_th)) != 0xFFFFFFFF
    finally:
        k32.CloseHandle(ctypes.c_void_p(h_th))


def _resume_process_threads(k32: Any, pid: int) -> bool:
    if k32 is None or pid <= 0:
        return False
    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return False
    resumed = False
    try:
        te = _ThreadEntry32()
        te.dwSize = ctypes.sizeof(_ThreadEntry32)
        ok = bool(k32.Thread32First(ctypes.c_void_p(snap), ctypes.byref(te)))
        while ok:
            if te.th32OwnerProcessID == pid and _resume_single_thread(k32, int(te.th32ThreadID)):
                resumed = True
            ok = bool(k32.Thread32Next(ctypes.c_void_p(snap), ctypes.byref(te)))
    finally:
        k32.CloseHandle(ctypes.c_void_p(snap))
    return resumed


def _safe_kill_proc(proc: subprocess.Popen[str]) -> None:
    try:
        proc.kill()
    except OSError:
        return


def _close_proc_pipes(proc: subprocess.Popen[str]) -> None:
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def _popen_sandboxed(
    cmd: Sequence[str], eff_cwd: str, env: Dict[str, str], cflags: int, stdin_text: Optional[str],
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        list(cmd), cwd=eff_cwd, env=env,
        stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace", shell=False, creationflags=cflags,
    )


def _abort_unassigned_proc(proc: subprocess.Popen[str], msg: str) -> None:
    try:
        _safe_kill_proc(proc)
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
    finally:
        _close_proc_pipes(proc)
    raise OSError(msg)


def _spawn_in_job(
    cmd: Sequence[str], eff_cwd: str, env: Dict[str, str], cflags: int,
    stdin_text: Optional[str], k32: Any, h_job: Optional[int],
) -> subprocess.Popen[str]:
    if sys.platform != "win32":
        return _popen_sandboxed(cmd, eff_cwd, env, cflags, stdin_text)
    if k32 is None or not h_job:
        raise OSError("Win32 Job Object creation failed (fail-closed).")
    proc = _popen_sandboxed(cmd, eff_cwd, env, cflags | _CREATE_SUSPENDED, stdin_text)
    proc_h = getattr(proc, "_handle", None)
    assigned = bool(proc_h and k32.AssignProcessToJobObject(ctypes.c_void_p(h_job), ctypes.c_void_p(int(proc_h))))
    if not assigned:
        _abort_unassigned_proc(proc, "AssignProcessToJobObject failed on suspended process (fail-closed).")
    if _resume_process_threads(k32, proc.pid):
        return proc
    try:
        _safe_kill_proc(proc)
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
    finally:
        _close_proc_pipes(proc)
    fb_proc = _popen_sandboxed(cmd, eff_cwd, env, cflags, stdin_text)
    fb_h = getattr(fb_proc, "_handle", None)
    fb_assigned = bool(fb_h and k32.AssignProcessToJobObject(ctypes.c_void_p(h_job), ctypes.c_void_p(int(fb_h))))
    if not fb_assigned:
        _abort_unassigned_proc(fb_proc, "AssignProcessToJobObject failed on fallback process (fail-closed).")
    return fb_proc


def exec_in_win32_job(
    cmd: Sequence[str], eff_cwd: str, env: Dict[str, str], cflags: int,
    timeout_sec: float, stdin_text: Optional[str] = None,
) -> Tuple[int, bool, str, str]:
    """Esegue un sottoprocesso in Job Object Win32 con cleanup deterministico e fail-closed."""
    k32 = _win32_kernel32()
    h_job = _create_kill_job(k32)
    proc: Optional[subprocess.Popen[str]] = None
    try:
        if sys.platform == "win32" and (k32 is None or not h_job):
            raise OSError("Win32 Job Object unavailable (fail-closed).")
        proc = _spawn_in_job(cmd, eff_cwd, env, cflags, stdin_text, k32, h_job)
        out_raw, err_raw = proc.communicate(input=stdin_text, timeout=timeout_sec)
        raw_rc = proc.returncode
        rc = 1 if raw_rc is None else int(raw_rc)
        return rc, False, out_raw or "", err_raw or ""
    except subprocess.TimeoutExpired:
        _close_job(k32, h_job, terminate=True)
        h_job = None
        if proc is None:
            return 124, True, "", "[TIMEOUT]"
        _safe_kill_proc(proc)
        try:
            rem_out, rem_err = proc.communicate(timeout=2.0)
        except subprocess.TimeoutExpired:
            _close_proc_pipes(proc)
            rem_out, rem_err = "", ""
        return 124, True, rem_out or "", f"{rem_err or ''}\n[TIMEOUT] Limite {timeout_sec}s superato.".strip()
    except OSError as exc:
        return 127, False, "", f"{type(exc).__name__}: {exc}"
    finally:
        _close_job(k32, h_job, terminate=False)
