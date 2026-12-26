# [ROLE]: Win32 Job Object constants, ctypes structs, RSS state, and shared DAST constants.
"""Costanti Win32, strutture ctypes, stato RSS e costanti condivise per dast_sandbox_runner."""

from __future__ import annotations

import ctypes
import re
import threading
from ctypes import wintypes

from _internal.nk_common import NK_LOCK_FILENAMES

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
(
    CREATE_SUSPENDED,
    TH32CS_SNAPPROCESS,
    TH32CS_SNAPTHREAD,
    THREAD_SUSPEND_RESUME,
    RESUME_THREAD_ERROR,
) = 0x00000004, 0x00000002, 0x00000004, 0x0002, 0xFFFFFFFF
PROCESS_QUERY_INFORMATION, PROCESS_VM_READ, PROCESS_SET_QUOTA, PROCESS_TERMINATE = (
    0x0400,
    0x0010,
    0x0100,
    0x0001,
)
(
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS,
    JOB_OBJECT_LIMIT_JOB_MEMORY,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    JobObjectExtendedLimitInformation,
) = 0x00000008, 0x00000800, 0x00002000, 9
DAST_MAX_OUTPUT_BYTES = 2048

_BUILDER_STRIP_PATHS = tuple(f"nk_tracking/{name}" for name in NK_LOCK_FILENAMES) + (
    "nk_tracking/tensor_sessions",
    "nk_tracking/oracle_holdout",
    "nk_tracking/benchmark_suite",
    "tests/evals",
)
_SENSITIVE_ENV_TOKENS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PWD", "AUTH", "CREDENTIAL")
_BLOCKED_ENV_KEYS = {"NK_ALLOW_GOVERNANCE_OVERRIDE"}
_HARNESS_ERR_RE = re.compile(
    r"(?:^|\n)\s*(?:ModuleNotFoundError|ImportError|SyntaxError|IndentationError|TabError)(?::|\s|$)"
)


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        (n, ctypes.c_ulonglong)
        for n in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_char * 260),
    ]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", ctypes.c_long),
        ("tpDeltaPri", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _RSSMonitorState:
    """Stato locale protetto da lock per il campionamento RSS di una singola esecuzione."""

    def __init__(self) -> None:
        self.lock, self.peak_memory_bytes, self.last_scan_ts, self.rss_cache = (
            threading.Lock(),
            0,
            0.0,
            {},
        )

    def record_sample(self, rss_bytes: int) -> int:
        with self.lock:
            if rss_bytes > self.peak_memory_bytes:
                self.peak_memory_bytes = rss_bytes
            return self.peak_memory_bytes

    def get_peak(self) -> int:
        with self.lock:
            return self.peak_memory_bytes


__all__ = [
    "CREATE_SUSPENDED",
    "DAST_MAX_OUTPUT_BYTES",
    "INVALID_HANDLE_VALUE",
    "IO_COUNTERS",
    "JOBOBJECT_BASIC_LIMIT_INFORMATION",
    "JOBOBJECT_EXTENDED_LIMIT_INFORMATION",
    "JOB_OBJECT_LIMIT_ACTIVE_PROCESS",
    "JOB_OBJECT_LIMIT_JOB_MEMORY",
    "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
    "JobObjectExtendedLimitInformation",
    "PROCESSENTRY32",
    "PROCESS_MEMORY_COUNTERS",
    "PROCESS_QUERY_INFORMATION",
    "PROCESS_SET_QUOTA",
    "PROCESS_TERMINATE",
    "PROCESS_VM_READ",
    "RESUME_THREAD_ERROR",
    "TH32CS_SNAPPROCESS",
    "TH32CS_SNAPTHREAD",
    "THREADENTRY32",
    "THREAD_SUSPEND_RESUME",
    "_BLOCKED_ENV_KEYS",
    "_BUILDER_STRIP_PATHS",
    "_HARNESS_ERR_RE",
    "_RSSMonitorState",
    "_SENSITIVE_ENV_TOKENS",
]
