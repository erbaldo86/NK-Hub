# [ROLE]: Win32 Job Object subprocess isolation, tree-kill fallback, and RSS memory sampler.
"""Gestione Win32 Job Object, sottoprocessi Job-isolated, tree-kill fallback e campionamento RSS."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

from _internal.nk_common.isolated_test_runner import win32_detached_flags
from _internal.nk_common.project_layout import resolve_windows_cmd_executable

from _internal.dast_sandbox_runner import (
    CREATE_SUSPENDED,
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
    PROCESS_VM_READ,
    RESUME_THREAD_ERROR,
    TH32CS_SNAPPROCESS,
    TH32CS_SNAPTHREAD,
    THREADENTRY32,
    THREAD_SUSPEND_RESUME,
    _RSSMonitorState,
    _facade_attr,
)

try:
    import psutil

    _HAS_PSUTIL = True
except ImportError:
    psutil = None
    _HAS_PSUTIL = False

_FALLBACK_EXC = (OSError, RuntimeError, AttributeError, ValueError, TypeError)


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
        (
            "SetInformationJobObject",
            [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
            wintypes.BOOL,
        ),
        ("AssignProcessToJobObject", [ctypes.c_void_p, ctypes.c_void_p], wintypes.BOOL),
    ):
        fn = getattr(k32, fn_name)
        fn.argtypes, fn.restype = argt, rest
    if hasattr(k32, "K32GetProcessMemoryInfo"):
        k32.K32GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    try:
        psapi_dll = ctypes.WinDLL("psapi", use_last_error=True)
        psapi_dll.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        psapi_dll.GetProcessMemoryInfo.restype = wintypes.BOOL
    except Exception:
        psapi_dll = None
    return k32, psapi_dll


def _load_nt_resume_process(k32: Any) -> Any:
    """Carica ntdll.NtResumeProcess su Win32 quando kernel32 e attivo."""
    if k32 is None:
        return None
    try:
        nt_fn = getattr(ctypes.WinDLL("ntdll", use_last_error=True), "NtResumeProcess")
        nt_fn.argtypes, nt_fn.restype = [ctypes.c_void_p], ctypes.c_long
        return nt_fn
    except (OSError, AttributeError):
        return None


_kernel32, _psapi = _init_win32_handles()
_nt_resume_process = _load_nt_resume_process(_kernel32)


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
        if k32.SetInformationJobObject(
            ctypes.c_void_p(h_job),
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            return True
    except Exception as exc:
        sys.stderr.write(f"[DAST_WIN32_WARN] SetInformationJobObject failed: {exc}\n")
    k32.CloseHandle(ctypes.c_void_p(h_job))
    return False


def _create_kill_on_close_job(
    max_memory_bytes: int = 0,
    max_active_processes: int = 64,
    *,
    kernel32: Any = None,
    platform_name: Optional[str] = None,
) -> Optional[int]:
    """Crea e configura un Job Object Win32 con limiti kill-on-close, processi e memoria."""
    sys_mod, k32 = (
        _facade_attr("sys", sys),
        kernel32 if kernel32 is not None else _facade_attr("_kernel32", _kernel32),
    )
    plat = platform_name if platform_name is not None else sys_mod.platform
    if plat != "win32" or k32 is None:
        return None
    try:
        h_job = k32.CreateJobObjectW(None, None)
        if not h_job or h_job == INVALID_HANDLE_VALUE:
            return None
        if not _configure_kill_on_close_job(
            k32,
            int(h_job),
            max_memory_bytes=max_memory_bytes,
            max_active_processes=max_active_processes,
        ):
            return None
        return int(h_job)
    except Exception:
        return None


def _assign_pid_to_job(
    job_handle: int,
    pid: int,
    *,
    kernel32: Any = None,
    platform_name: Optional[str] = None,
) -> bool:
    """Associa un PID esistente al Job Object Win32 specificato."""
    sys_mod, k32 = (
        _facade_attr("sys", sys),
        kernel32 if kernel32 is not None else _facade_attr("_kernel32", _kernel32),
    )
    plat = platform_name if platform_name is not None else sys_mod.platform
    if plat != "win32" or not job_handle or not pid or k32 is None:
        return False
    try:
        h_proc = k32.OpenProcess(
            PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_INFORMATION, False, pid
        )
        if not h_proc or h_proc == INVALID_HANDLE_VALUE:
            return False
        try:
            return bool(
                k32.AssignProcessToJobObject(ctypes.c_void_p(job_handle), ctypes.c_void_p(h_proc))
            )
        finally:
            k32.CloseHandle(ctypes.c_void_p(h_proc))
    except Exception:
        return False


def _try_nt_resume(k32: Any, kernel32: Any, proc_handle: Any) -> bool:
    """Tenta resume atomico via ntdll.NtResumeProcess sul processo appena sospeso."""
    return bool(
        kernel32 is None
        and k32 is _kernel32
        and proc_handle
        and _nt_resume_process is not None
        and _nt_resume_process(ctypes.c_void_p(int(proc_handle))) == 0
    )


def _resume_single_thread(k32: Any, tid: int) -> bool:
    """Apre il thread Win32 e decrementa il suspend count fino al riavvio."""
    h_thread = k32.OpenThread(THREAD_SUSPEND_RESUME, False, tid)
    if not h_thread or h_thread == INVALID_HANDLE_VALUE:
        return False
    resumed = False
    try:
        for _ in range(8):
            prev_cnt = k32.ResumeThread(ctypes.c_void_p(h_thread))
            if prev_cnt == RESUME_THREAD_ERROR:
                break
            resumed = True
            if prev_cnt <= 1:
                break
    finally:
        k32.CloseHandle(ctypes.c_void_p(h_thread))
    return resumed


def _resume_process_primary_thread(
    pid: int,
    *,
    kernel32: Any = None,
    platform_name: Optional[str] = None,
    proc_handle: Any = None,
) -> bool:
    """Riprende i thread sospesi del processo figlio creato con CREATE_SUSPENDED."""
    sys_mod, k32 = (
        _facade_attr("sys", sys),
        kernel32 if kernel32 is not None else _facade_attr("_kernel32", _kernel32),
    )
    plat = platform_name if platform_name is not None else sys_mod.platform
    if plat != "win32" or not pid or k32 is None:
        return False
    if _try_nt_resume(k32, kernel32, proc_handle):
        return True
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
                    if int(te.th32OwnerProcessID) == int(pid) and _resume_single_thread(
                        k32, te.th32ThreadID
                    ):
                        resumed_any = True
                    if not k32.Thread32Next(ctypes.c_void_p(snap), ctypes.byref(te)):
                        break
        finally:
            k32.CloseHandle(ctypes.c_void_p(snap))
    except Exception:
        return False
    return resumed_any


def _assign_to_kill_on_close_job(
    pid: int,
    *,
    kernel32: Any = None,
    platform_name: Optional[str] = None,
) -> Optional[int]:
    """Associa il processo a un Job Object Win32 con flag KILL_ON_JOB_CLOSE."""
    create_fn = _facade_attr("_create_kill_on_close_job", _create_kill_on_close_job)
    assign_fn = _facade_attr("_assign_pid_to_job", _assign_pid_to_job)
    k32 = kernel32 if kernel32 is not None else _facade_attr("_kernel32", _kernel32)
    job_handle = (
        create_fn()
        if kernel32 is None and platform_name is None
        else create_fn(kernel32=kernel32, platform_name=platform_name)
    )
    if job_handle is None:
        return None
    assigned = (
        assign_fn(job_handle, pid)
        if kernel32 is None and platform_name is None
        else assign_fn(job_handle, pid, kernel32=kernel32, platform_name=platform_name)
    )
    if assigned:
        return job_handle
    if k32 is not None:
        try:
            k32.CloseHandle(ctypes.c_void_p(job_handle))
        except Exception:
            pass
    return None


def _close_job_handle_safe(job_handle: Optional[int], *, kernel32: Any = None) -> None:
    """Chiude in sicurezza un handle di Job Object Win32 se valido."""
    k32 = kernel32 if kernel32 is not None else _facade_attr("_kernel32", _kernel32)
    if job_handle is not None and k32 is not None:
        try:
            k32.CloseHandle(ctypes.c_void_p(job_handle))
        except Exception:
            pass


def _collect_descendant_pids(k32: Any, root_pid: int) -> Set[int]:
    """Raccoglie root_pid e tutti i PID discendenti tramite Toolhelp32."""
    pids: Set[int] = {root_pid}
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return pids
    try:
        pe = PROCESSENTRY32()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32)
        entries = []
        if k32.Process32First(ctypes.c_void_p(snap), ctypes.byref(pe)):
            while True:
                entries.append((pe.th32ProcessID, pe.th32ParentProcessID))
                if not k32.Process32Next(ctypes.c_void_p(snap), ctypes.byref(pe)):
                    break
        changed = True
        while changed:
            changed = False
            for c_pid, p_pid in entries:
                if p_pid in pids and c_pid not in pids:
                    pids.add(c_pid)
                    changed = True
    finally:
        k32.CloseHandle(ctypes.c_void_p(snap))
    return pids


def _kill_pid_set(k32: Any, root_pid: int, os_mod: Any) -> int:
    count = 0
    for target_p in _collect_descendant_pids(k32, root_pid):
        try:
            os_mod.kill(target_p, 9)
            count += 1
        except _FALLBACK_EXC:
            continue
    return count


def _terminate_process_tree_fallback_impl(
    pid: int,
    default_k32: Any,
    facade_attr_fn: Optional[Callable[[str, Any], Any]] = None,
    *,
    platform_name: Optional[str] = None,
) -> int:
    """Termina ricorsivamente l'albero dei processi tramite Toolhelp32
    con attesa locale di 25 ms."""
    lookup = facade_attr_fn or _facade_attr
    sys_mod, k32 = lookup("sys", sys), lookup("_kernel32", default_k32)
    os_mod, time_mod = lookup("os", os), lookup("time", time)
    plat = platform_name if platform_name is not None else sys_mod.platform
    if not pid or plat != "win32" or k32 is None:
        return 0
    terminated, last_scan_ts = 0, 0.0
    for scan_idx in range(2):
        now = time_mod.perf_counter()
        elapsed = now - last_scan_ts
        if scan_idx > 0 or (last_scan_ts > 0.0 and elapsed < 0.025):
            time_mod.sleep(max(0.0, 0.025 - elapsed) if scan_idx == 0 else 0.025)
        last_scan_ts = time_mod.perf_counter()
        try:
            terminated += _kill_pid_set(k32, pid, os_mod)
        except _FALLBACK_EXC:
            break
    return terminated


def _query_single_pid_rss(k32: Any, psapi_dll: Any, pid: int) -> int:
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h or h == INVALID_HANDLE_VALUE:
        return 0
    try:
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        res = 0
        if hasattr(k32, "K32GetProcessMemoryInfo"):
            try:
                res = k32.K32GetProcessMemoryInfo(
                    ctypes.c_void_p(h), ctypes.byref(counters), counters.cb
                )
            except _FALLBACK_EXC:
                res = 0
        if not res and psapi_dll is not None:
            try:
                res = psapi_dll.GetProcessMemoryInfo(
                    ctypes.c_void_p(h), ctypes.byref(counters), counters.cb
                )
            except _FALLBACK_EXC:
                res = 0
        return int(counters.WorkingSetSize) if res else 0
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _sum_psutil_rss(p_process: Any) -> Optional[int]:
    try:
        mem = int(p_process.memory_info().rss)
        for child in p_process.children(recursive=True):
            try:
                mem += int(child.memory_info().rss)
            except _FALLBACK_EXC:
                continue
        return mem
    except _FALLBACK_EXC:
        return None


def _fetch_win32_rss_cached(
    pid: int, k32: Any, psapi_dll: Any, time_mod: Any, state: _RSSMonitorState
) -> int:
    try:
        with state.lock:
            now_scan = time_mod.perf_counter()
            if (
                state.last_scan_ts > 0.0
                and (now_scan - state.last_scan_ts) < 0.025
                and pid in state.rss_cache
            ):
                return state.rss_cache[pid]
            state.last_scan_ts = now_scan
        total_rss = sum(
            _query_single_pid_rss(k32, psapi_dll, p) for p in _collect_descendant_pids(k32, pid)
        )
        with state.lock:
            state.rss_cache[pid] = total_rss
        return total_rss
    except _FALLBACK_EXC:
        return 0


def _get_process_memory_rss_impl(
    pid: int,
    p_process: Optional[Any],
    rss_state: Optional[_RSSMonitorState],
    *,
    default_has_psutil: bool,
    default_k32: Any,
    default_psapi: Any,
    facade_attr_fn: Optional[Callable[[str, Any], Any]] = None,
    psutil_mod: Any = None,
    platform_name: Optional[str] = None,
) -> int:
    """Calcola la memoria RSS totale per il processo radice e i figli con stato locale."""
    lookup = facade_attr_fn or _facade_attr
    has_psutil = True if psutil_mod is not None else lookup("_HAS_PSUTIL", default_has_psutil)
    sys_mod = lookup("sys", sys)
    k32, psapi_dll, time_mod = (
        lookup("_kernel32", default_k32),
        lookup("_psapi", default_psapi),
        lookup("time", time),
    )
    eff_proc = (
        p_process
        if p_process is not None
        else (psutil_mod.Process(pid) if psutil_mod is not None and pid else None)
    )
    if has_psutil and eff_proc is not None:
        if (psutil_mem := _sum_psutil_rss(eff_proc)) is not None:
            return psutil_mem
    plat = platform_name if platform_name is not None else sys_mod.platform
    if plat == "win32" and pid and k32 is not None:
        return _fetch_win32_rss_cached(
            pid,
            k32,
            psapi_dll,
            time_mod,
            rss_state if rss_state is not None else _RSSMonitorState(),
        )
    return 0


def _terminate_process_tree_fallback(
    pid: int,
    *,
    kernel32: Any = None,
    platform_name: Optional[str] = None,
) -> int:
    """Termina ricorsivamente l'albero dei processi tramite Toolhelp32."""
    return _terminate_process_tree_fallback_impl(
        pid,
        kernel32 if kernel32 is not None else _kernel32,
        facade_attr_fn=_facade_attr,
        platform_name=platform_name,
    )


def _get_process_memory_rss(
    pid: int,
    p_process: Optional[Any] = None,
    rss_state: Optional[_RSSMonitorState] = None,
    *,
    psutil_mod: Any = None,
    kernel32: Any = None,
    platform_name: Optional[str] = None,
) -> int:
    """Calcola la memoria RSS totale per il processo radice e i figli."""
    return _get_process_memory_rss_impl(
        pid,
        p_process,
        rss_state,
        default_has_psutil=_HAS_PSUTIL,
        default_k32=kernel32 if kernel32 is not None else _kernel32,
        default_psapi=_psapi,
        facade_attr_fn=_facade_attr,
        psutil_mod=psutil_mod,
        platform_name=platform_name,
    )


def _close_handle_ref(handle_ref: List[Optional[int]], close_job_fn: Any) -> None:
    """Chiude l'handle Job Object Win32 una sola volta azzerando il riferimento."""
    h_job = handle_ref[0]
    if h_job is not None:
        handle_ref[0] = None
        close_job_fn(h_job)


def _close_proc_pipes(proc: Any) -> None:
    """Chiude in sicurezza stdout e stderr di proc ignorando errori I/O."""
    for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
        if pipe is not None:
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


def _kill_and_reap_proc(proc: Any) -> None:
    """Termina proc, attende reap breve e chiude le pipe stdout/stderr."""
    try:
        proc.kill()
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
        pass
    try:
        proc.wait(timeout=1.0)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    _close_proc_pipes(proc)


def _spawn_job_isolated_proc(
    cmd: Sequence[str],
    cwd: Path,
    env: Dict[str, str],
    handle_ref: List[Optional[int]],
    sub_mod: Any,
    devnull_in: Any,
    assign_job_fn: Any,
    resume_fn: Any,
    close_job_fn: Any,
    detached_flags: int,
    suspended_flags: int,
    *,
    require_job: bool = False,
) -> Any:
    """Avvia il sottoprocesso in Job Object Win32 con chiusura fail-closed su assegnazione/resume
    falliti.
    """
    if sub_mod is subprocess:
        cmd = resolve_windows_cmd_executable(cmd)
    if handle_ref[0] is None:
        if require_job:
            raise OSError("Creazione Win32 Job Object fallita (fail-closed)")
        return sub_mod.Popen(
            list(cmd),
            cwd=str(cwd),
            env=env,
            stdin=devnull_in,
            stdout=sub_mod.PIPE,
            stderr=sub_mod.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=detached_flags,
        )
    proc = sub_mod.Popen(
        list(cmd),
        cwd=str(cwd),
        env=env,
        stdin=devnull_in,
        stdout=sub_mod.PIPE,
        stderr=sub_mod.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=suspended_flags,
    )
    try:
        if not (proc.pid and assign_job_fn(handle_ref[0], proc.pid)):
            raise OSError(f"AssignProcessToJobObject fallita su PID {proc.pid} (fail-closed)")
        resumed = (
            resume_fn(proc.pid, proc_handle=getattr(proc, "_handle", None))
            if resume_fn is _resume_process_primary_thread
            else resume_fn(proc.pid)
        )
        if not (proc.pid and resumed):
            raise OSError(f"ResumeThread fallito su PID {proc.pid} (fail-closed)")
    except Exception:
        _kill_and_reap_proc(proc)
        _close_handle_ref(handle_ref, close_job_fn)
        raise
    return proc


def _kill_timed_out_job_proc(
    proc: Any,
    is_win: bool,
    sub_mod: Any,
    devnull_in: Any,
    detached_flags: int,
    term_fallback_fn: Any,
) -> None:
    """Termina l'albero di processi in caso di TimeoutExpired."""
    if is_win and proc.pid:
        try:
            sub_mod.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=devnull_in,
                stdout=sub_mod.DEVNULL,
                stderr=sub_mod.DEVNULL,
                creationflags=detached_flags,
                timeout=2.0,
            )
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            term_fallback_fn(proc.pid)
    _kill_and_reap_proc(proc)


def _run_job_isolated_subprocess(
    cmd: Sequence[str],
    cwd: Path,
    env: Dict[str, str],
    timeout_sec: float,
    *,
    kernel32: Any = None,
    platform_name: Optional[str] = None,
) -> subprocess.CompletedProcess[str]:
    """Esegue un sottoprocesso sincrono con CREATE_SUSPENDED e Job Object Win32 fail-closed."""
    sys_mod, sub_mod = _facade_attr("sys", sys), _facade_attr("subprocess", subprocess)
    create_job_fn = _facade_attr("_create_kill_on_close_job", _create_kill_on_close_job)
    assign_job_fn = _facade_attr("_assign_pid_to_job", _assign_pid_to_job)
    resume_fn = _facade_attr("_resume_process_primary_thread", _resume_process_primary_thread)
    close_job_fn = _facade_attr("_close_job_handle_safe", _close_job_handle_safe)
    term_fallback_fn = _facade_attr(
        "_terminate_process_tree_fallback", _terminate_process_tree_fallback
    )

    is_win = (platform_name if platform_name is not None else sys_mod.platform) == "win32"
    detached_flags = win32_detached_flags() if is_win else 0
    suspended_flags = win32_detached_flags(CREATE_SUSPENDED) if is_win else 0
    devnull_in = getattr(sub_mod, "DEVNULL", subprocess.DEVNULL)

    use_close = close_job_fn if kernel32 is None else (lambda h: close_job_fn(h, kernel32=kernel32))
    use_term = (
        term_fallback_fn
        if kernel32 is None and platform_name is None
        else (lambda p: term_fallback_fn(p, kernel32=kernel32, platform_name=platform_name))
    )
    handle_ref: List[Optional[int]] = [None]
    proc: Any = None
    completed = False
    try:
        if is_win:
            handle_ref[0] = (
                create_job_fn()
                if kernel32 is None and platform_name is None
                else create_job_fn(kernel32=kernel32, platform_name=platform_name)
            )
        use_assign = (
            assign_job_fn
            if kernel32 is None and platform_name is None
            else (lambda h, p: assign_job_fn(h, p, kernel32=kernel32, platform_name=platform_name))
        )
        use_resume = (
            resume_fn
            if kernel32 is None and platform_name is None
            else (lambda p: resume_fn(p, kernel32=kernel32, platform_name=platform_name))
        )
        proc = _spawn_job_isolated_proc(
            cmd,
            cwd,
            env,
            handle_ref,
            sub_mod,
            devnull_in,
            use_assign,
            use_resume,
            use_close,
            detached_flags,
            suspended_flags,
            require_job=is_win,
        )
        out_str, err_str = proc.communicate(timeout=timeout_sec)
        completed = True
        return sub_mod.CompletedProcess(
            args=list(cmd),
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=out_str,
            stderr=err_str,
        )
    except sub_mod.TimeoutExpired:
        if proc is not None:
            _kill_timed_out_job_proc(proc, is_win, sub_mod, devnull_in, detached_flags, use_term)
        raise
    finally:
        if not completed and proc is not None:
            _kill_and_reap_proc(proc)
        _close_handle_ref(handle_ref, use_close)


__all__: list[str] = []
