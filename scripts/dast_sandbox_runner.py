# -*- coding: utf-8 -*-
"""
Facciata DAST Shadow Sandbox Runner per NK Hub Generation 1.0.0-Generation.
Modulo: dast_sandbox_runner.py.
Delega la logica ai sottomoduli _internal.dast_sandbox_runner.* mantenendo --help zero-pydantic.
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int

    _stg_int.__path__ = [_STG_INT_DIR] + [p for p in getattr(_stg_int, "__path__", ()) if os.path.normcase(p) != os.path.normcase(_STG_INT_DIR)]
    import _internal.nk_common as _stg_nkc

    _stg_nkc.__path__ = [_STG_NKC_DIR] + [p for p in getattr(_stg_nkc, "__path__", ()) if os.path.normcase(p) != os.path.normcase(_STG_NKC_DIR)]

from _internal.nk_common import init_nk_facade, make_lazy_getattr  # noqa: E402

init_nk_facade(__file__, pkg="dast_sandbox_runner")
importlib.import_module("_internal.dast_sandbox_runner").register_facade_module(__name__)


def _build_cli_parser() -> Any:
    """Costruisce il parser CLI senza importare pydantic su --help."""
    return importlib.import_module("_internal.dast_sandbox_runner")._build_cli_parser()


if __name__ == "__main__" and any(arg in ("-h", "--help") for arg in sys.argv[1:]):
    _build_cli_parser().parse_args()
    raise SystemExit(0)

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "INVALID_HANDLE_VALUE": ("_internal.dast_sandbox_runner", "INVALID_HANDLE_VALUE"),
    "CREATE_SUSPENDED": ("_internal.dast_sandbox_runner", "CREATE_SUSPENDED"),
    "TH32CS_SNAPPROCESS": ("_internal.dast_sandbox_runner", "TH32CS_SNAPPROCESS"),
    "TH32CS_SNAPTHREAD": ("_internal.dast_sandbox_runner", "TH32CS_SNAPTHREAD"),
    "THREAD_SUSPEND_RESUME": ("_internal.dast_sandbox_runner", "THREAD_SUSPEND_RESUME"),
    "RESUME_THREAD_ERROR": ("_internal.dast_sandbox_runner", "RESUME_THREAD_ERROR"),
    "PROCESS_QUERY_INFORMATION": ("_internal.dast_sandbox_runner", "PROCESS_QUERY_INFORMATION"),
    "PROCESS_VM_READ": ("_internal.dast_sandbox_runner", "PROCESS_VM_READ"),
    "PROCESS_SET_QUOTA": ("_internal.dast_sandbox_runner", "PROCESS_SET_QUOTA"),
    "PROCESS_TERMINATE": ("_internal.dast_sandbox_runner", "PROCESS_TERMINATE"),
    "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE": ("_internal.dast_sandbox_runner", "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE"),
    "JobObjectExtendedLimitInformation": ("_internal.dast_sandbox_runner", "JobObjectExtendedLimitInformation"),
    "_BUILDER_STRIP_PATHS": ("_internal.dast_sandbox_runner", "_BUILDER_STRIP_PATHS"),
    "_SENSITIVE_ENV_TOKENS": ("_internal.dast_sandbox_runner", "_SENSITIVE_ENV_TOKENS"),
    "_BLOCKED_ENV_KEYS": ("_internal.dast_sandbox_runner", "_BLOCKED_ENV_KEYS"),
    "IO_COUNTERS": ("_internal.dast_sandbox_runner", "IO_COUNTERS"),
    "JOBOBJECT_BASIC_LIMIT_INFORMATION": ("_internal.dast_sandbox_runner", "JOBOBJECT_BASIC_LIMIT_INFORMATION"),
    "JOBOBJECT_EXTENDED_LIMIT_INFORMATION": ("_internal.dast_sandbox_runner", "JOBOBJECT_EXTENDED_LIMIT_INFORMATION"),
    "PROCESSENTRY32": ("_internal.dast_sandbox_runner", "PROCESSENTRY32"),
    "THREADENTRY32": ("_internal.dast_sandbox_runner", "THREADENTRY32"),
    "PROCESS_MEMORY_COUNTERS": ("_internal.dast_sandbox_runner", "PROCESS_MEMORY_COUNTERS"),
    "_RSSMonitorState": ("_internal.dast_sandbox_runner", "_RSSMonitorState"),
    "SandboxConfig": ("_internal.dast_sandbox_runner", "SandboxConfig"),
    "CoverageTraceItem": ("_internal.dast_sandbox_runner", "CoverageTraceItem"),
    "SandboxTelemetryReport": ("_internal.dast_sandbox_runner", "SandboxTelemetryReport"),
    "_HAS_PSUTIL": ("_internal.dast_sandbox_runner.win32_job", "_HAS_PSUTIL"),
    "psutil": ("_internal.dast_sandbox_runner.win32_job", "psutil"),
    "_kernel32": ("_internal.dast_sandbox_runner.win32_job", "_kernel32"),
    "_psapi": ("_internal.dast_sandbox_runner.win32_job", "_psapi"),
    "_create_kill_on_close_job": ("_internal.dast_sandbox_runner.win32_job", "_create_kill_on_close_job"),
    "_assign_pid_to_job": ("_internal.dast_sandbox_runner.win32_job", "_assign_pid_to_job"),
    "_resume_process_primary_thread": ("_internal.dast_sandbox_runner.win32_job", "_resume_process_primary_thread"),
    "_assign_to_kill_on_close_job": ("_internal.dast_sandbox_runner.win32_job", "_assign_to_kill_on_close_job"),
    "_close_job_handle_safe": ("_internal.dast_sandbox_runner.win32_job", "_close_job_handle_safe"),
    "_terminate_process_tree_fallback": ("_internal.dast_sandbox_runner.win32_job", "_terminate_process_tree_fallback"),
    "_get_process_memory_rss": ("_internal.dast_sandbox_runner.win32_job", "_get_process_memory_rss"),
    "_resolve_confined_sandbox_path": ("_internal.dast_sandbox_runner.sandbox_fs", "_resolve_confined_sandbox_path"),
    "_handle_remove_readonly": ("_internal.dast_sandbox_runner.sandbox_fs", "_handle_remove_readonly"),
    "_strip_builder_holdouts_from_sandbox": ("_internal.dast_sandbox_runner.sandbox_fs", "_strip_builder_holdouts_from_sandbox"),
    "_build_sanitized_sandbox_env": ("_internal.dast_sandbox_runner.sandbox_fs", "_build_sanitized_sandbox_env"),
    "ShadowSandbox": ("_internal.dast_sandbox_runner.sandbox_fs", "ShadowSandbox"),
    "copy_script_package_context": ("_internal.dast_sandbox_runner.sandbox_fs", "copy_script_package_context"),
    "prepare_staging_overlay": ("_internal.dast_sandbox_runner.staging_overlay", "prepare_staging_overlay"),
    "atomic_write_json": ("_internal.nk_common.io", "atomic_write_json"),
    "resolve_dast_report_path": ("_internal.dast_sandbox_runner", "resolve_dast_report_path"),
    "write_atomic_dast_report": ("_internal.dast_sandbox_runner", "write_atomic_dast_report"),
    "_run_job_isolated_subprocess": ("_internal.dast_sandbox_runner.win32_job", "_run_job_isolated_subprocess"),
    "_generate_trace_harness_script": ("_internal.dast_sandbox_runner.e2e_pytest_helpers", "_generate_trace_harness_script"),
    "DASTSandboxRunner": ("_internal.dast_sandbox_runner.e2e_pytest_helpers", "DASTSandboxRunner"),
    "classify_poc_outcome": ("_internal.dast_sandbox_runner", "classify_poc_outcome"),
    "run_staging_shadow_verification": ("_internal.dast_sandbox_runner.e2e_and_audit", "run_staging_shadow_verification"),
    "verify_sandbox_holdouts": ("_internal.dast_sandbox_runner.holdout_verify", "verify_sandbox_holdouts"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def __getattr__(name: str) -> Any:
    return _lazy_getattr(name)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per l'esecuzione isolata in Shadow Sandbox."""
    return importlib.import_module("_internal.dast_sandbox_runner").main(argv=argv)


if __name__ == "__main__":
    sys.exit(main())
