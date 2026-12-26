# -*- coding: utf-8 -*-
# [ROLE]: DAST shadow sandbox runner CLI and lazy export facade for isolated staging verification.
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

_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = (
    os.path.join(_GD, "scripts")
    if os.path.basename(_PD) == ".staging"
    else (
        os.path.join(os.path.dirname(os.path.dirname(_GD)), "scripts")
        if os.path.basename(_GD) == "lanes" and os.path.basename(os.path.dirname(_GD)) == ".staging"
        else _SD
    )
)
if _PROD_SD not in sys.path and os.path.isdir(_PROD_SD):
    sys.path.insert(0, _PROD_SD)

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="dast_sandbox_runner")
from _internal.nk_common import make_lazy_getattr  # noqa: E402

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
    "PROCESS_QUERY_INFORMATION": ("_internal.dast_sandbox_runner", "PROCESS_QUERY_INFORMATION"),
    "PROCESS_VM_READ": ("_internal.dast_sandbox_runner", "PROCESS_VM_READ"),
    "PROCESS_SET_QUOTA": ("_internal.dast_sandbox_runner", "PROCESS_SET_QUOTA"),
    "PROCESS_TERMINATE": ("_internal.dast_sandbox_runner", "PROCESS_TERMINATE"),
    "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE": (
        "_internal.dast_sandbox_runner",
        "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
    ),
    "JobObjectExtendedLimitInformation": (
        "_internal.dast_sandbox_runner",
        "JobObjectExtendedLimitInformation",
    ),
    "_BUILDER_STRIP_PATHS": ("_internal.dast_sandbox_runner", "_BUILDER_STRIP_PATHS"),
    "_SENSITIVE_ENV_TOKENS": ("_internal.dast_sandbox_runner", "_SENSITIVE_ENV_TOKENS"),
    "_BLOCKED_ENV_KEYS": ("_internal.dast_sandbox_runner", "_BLOCKED_ENV_KEYS"),
    "JOBOBJECT_BASIC_LIMIT_INFORMATION": (
        "_internal.dast_sandbox_runner",
        "JOBOBJECT_BASIC_LIMIT_INFORMATION",
    ),
    "JOBOBJECT_EXTENDED_LIMIT_INFORMATION": (
        "_internal.dast_sandbox_runner",
        "JOBOBJECT_EXTENDED_LIMIT_INFORMATION",
    ),
    "PROCESSENTRY32": ("_internal.dast_sandbox_runner", "PROCESSENTRY32"),
    "_RSSMonitorState": ("_internal.dast_sandbox_runner", "_RSSMonitorState"),
    "SandboxConfig": ("_internal.dast_sandbox_runner", "SandboxConfig"),
    "CoverageTraceItem": ("_internal.dast_sandbox_runner", "CoverageTraceItem"),
    "SandboxTelemetryReport": ("_internal.dast_sandbox_runner", "SandboxTelemetryReport"),
    "psutil": ("_internal.dast_sandbox_runner.win32_job", "psutil"),
    "_create_kill_on_close_job": (
        "_internal.dast_sandbox_runner.win32_job",
        "_create_kill_on_close_job",
    ),
    "_assign_pid_to_job": ("_internal.dast_sandbox_runner.win32_job", "_assign_pid_to_job"),
    "_resume_process_primary_thread": (
        "_internal.dast_sandbox_runner.win32_job",
        "_resume_process_primary_thread",
    ),
    "_assign_to_kill_on_close_job": (
        "_internal.dast_sandbox_runner.win32_job",
        "_assign_to_kill_on_close_job",
    ),
    "_close_job_handle_safe": ("_internal.dast_sandbox_runner.win32_job", "_close_job_handle_safe"),
    "_terminate_process_tree_fallback": (
        "_internal.dast_sandbox_runner.win32_job",
        "_terminate_process_tree_fallback",
    ),
    "_get_process_memory_rss": (
        "_internal.dast_sandbox_runner.win32_job",
        "_get_process_memory_rss",
    ),
    "_resolve_confined_sandbox_path": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "_resolve_confined_sandbox_path",
    ),
    "_handle_remove_readonly": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "_handle_remove_readonly",
    ),
    "_strip_builder_holdouts_from_sandbox": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "_strip_builder_holdouts_from_sandbox",
    ),
    "_build_sanitized_sandbox_env": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "_build_sanitized_sandbox_env",
    ),
    "ShadowSandbox": ("_internal.dast_sandbox_runner.sandbox_fs", "ShadowSandbox"),
    "copy_script_package_context": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "copy_script_package_context",
    ),
    "prepare_staging_overlay": (
        "_internal.dast_sandbox_runner.staging_overlay",
        "prepare_staging_overlay",
    ),
    "atomic_write_json": ("_internal.nk_common.io", "atomic_write_json"),
    "resolve_dast_report_path": ("_internal.dast_sandbox_runner", "resolve_dast_report_path"),
    "write_atomic_dast_report": ("_internal.dast_sandbox_runner", "write_atomic_dast_report"),
    "_run_job_isolated_subprocess": (
        "_internal.dast_sandbox_runner.win32_job",
        "_run_job_isolated_subprocess",
    ),
    "_generate_trace_harness_script": (
        "_internal.dast_sandbox_runner.e2e_pytest_helpers",
        "_generate_trace_harness_script",
    ),
    "DASTSandboxRunner": ("_internal.dast_sandbox_runner.e2e_pytest_helpers", "DASTSandboxRunner"),
    "classify_poc_outcome": ("_internal.dast_sandbox_runner", "classify_poc_outcome"),
    "run_staging_shadow_verification": (
        "_internal.dast_sandbox_runner.e2e_and_audit",
        "run_staging_shadow_verification",
    ),
    "verify_sandbox_holdouts": (
        "_internal.dast_sandbox_runner.holdout_verify",
        "verify_sandbox_holdouts",
    ),
    "build_playwright_c6_launch_config": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "build_playwright_c6_launch_config",
    ),
    "configure_playwright_c6_context": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "configure_playwright_c6_context",
    ),
    "is_loopback_pinned_url": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "is_loopback_pinned_url",
    ),
    "run_playwright_c6_probe": (
        "_internal.dast_sandbox_runner.playwright_c6_runner",
        "run_playwright_c6_probe",
    ),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def __getattr__(name: str) -> Any:
    return _lazy_getattr(name)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per l'esecuzione isolata in Shadow Sandbox."""
    return importlib.import_module("_internal.dast_sandbox_runner").main(argv=argv)


__all__ = [
    "CREATE_SUSPENDED",
    "CoverageTraceItem",
    "DASTSandboxRunner",
    "INVALID_HANDLE_VALUE",
    "JOBOBJECT_BASIC_LIMIT_INFORMATION",
    "JOBOBJECT_EXTENDED_LIMIT_INFORMATION",
    "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
    "JobObjectExtendedLimitInformation",
    "PROCESSENTRY32",
    "PROCESS_QUERY_INFORMATION",
    "PROCESS_SET_QUOTA",
    "PROCESS_TERMINATE",
    "PROCESS_VM_READ",
    "SandboxConfig",
    "SandboxTelemetryReport",
    "ShadowSandbox",
    "TH32CS_SNAPPROCESS",
    "atomic_write_json",
    "build_playwright_c6_launch_config",
    "classify_poc_outcome",
    "configure_playwright_c6_context",
    "copy_script_package_context",
    "is_loopback_pinned_url",
    "main",
    "prepare_staging_overlay",
    "psutil",
    "resolve_dast_report_path",
    "run_playwright_c6_probe",
    "run_staging_shadow_verification",
    "verify_sandbox_holdouts",
    "write_atomic_dast_report",
]


if __name__ == "__main__":
    sys.exit(main())
