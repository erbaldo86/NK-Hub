"""Monitoraggio memoria RSS, tree-kill fallback e snapshot Toolhelp32 per DAST sandbox."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from typing import Any, Callable, Optional, Set

from .constants import (
    INVALID_HANDLE_VALUE,
    PROCESSENTRY32,
    PROCESS_MEMORY_COUNTERS,
    PROCESS_QUERY_INFORMATION,
    PROCESS_VM_READ,
    TH32CS_SNAPPROCESS,
    _RSSMonitorState,
    _facade_attr,
)

_FALLBACK_EXC = (OSError, RuntimeError, AttributeError, ValueError, TypeError)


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
) -> int:
    """Termina ricorsivamente l'albero dei processi tramite Toolhelp32 con attesa locale di 25 ms."""
    lookup = facade_attr_fn or _facade_attr
    sys_mod = lookup("sys", sys)
    k32 = lookup("_kernel32", default_k32)
    os_mod = lookup("os", os)
    time_mod = lookup("time", time)
    if not pid or sys_mod.platform != "win32" or k32 is None:
        return 0
    terminated = 0
    last_scan_ts = 0.0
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
                res = k32.K32GetProcessMemoryInfo(ctypes.c_void_p(h), ctypes.byref(counters), counters.cb)
            except _FALLBACK_EXC:
                res = 0
        if not res and psapi_dll is not None:
            try:
                res = psapi_dll.GetProcessMemoryInfo(ctypes.c_void_p(h), ctypes.byref(counters), counters.cb)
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
            if state.last_scan_ts > 0.0 and (now_scan - state.last_scan_ts) < 0.025 and pid in state.rss_cache:
                return state.rss_cache[pid]
            state.last_scan_ts = now_scan
        total_rss = sum(_query_single_pid_rss(k32, psapi_dll, p) for p in _collect_descendant_pids(k32, pid))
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
) -> int:
    """Calcola la memoria RSS totale per il processo radice e i figli con stato locale."""
    lookup = facade_attr_fn or _facade_attr
    has_psutil = lookup("_HAS_PSUTIL", default_has_psutil)
    sys_mod = lookup("sys", sys)
    k32 = lookup("_kernel32", default_k32)
    psapi_dll = lookup("_psapi", default_psapi)
    time_mod = lookup("time", time)
    if has_psutil and p_process is not None:
        if (psutil_mem := _sum_psutil_rss(p_process)) is not None:
            return psutil_mem
    if sys_mod.platform == "win32" and pid and k32 is not None:
        state = rss_state if rss_state is not None else _RSSMonitorState()
        return _fetch_win32_rss_cached(pid, k32, psapi_dll, time_mod, state)
    return 0
