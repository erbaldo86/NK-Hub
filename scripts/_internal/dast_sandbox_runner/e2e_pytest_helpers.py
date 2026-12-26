# [ROLE]: PEP 669 tracing harness, pytest/coverage metrics, and async DASTSandboxRunner.
"""Harness PEP 669, metriche pytest/coverage e runner asincrono DASTSandboxRunner."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.isolated_test_runner import win32_detached_flags
from _internal.nk_common.pytest_parallel import (
    resolve_coverage_source,  # noqa: F401
    run_parallel_pytest_shards,  # noqa: F401
    should_use_parallel_shards,  # noqa: F401
)
from _internal.nk_common.tas_ssot_io import parse_pytest_summary  # noqa: F401

from _internal.dast_sandbox_runner import (
    CREATE_SUSPENDED,
    DAST_MAX_OUTPUT_BYTES,
    _RSSMonitorState,
    _facade_attr,
)
from _internal.dast_sandbox_runner.sandbox_fs import (
    CoverageTraceItem,  # noqa: F401
    SandboxConfig,
    SandboxTelemetryReport,
    ShadowSandbox,
    _build_sanitized_sandbox_env,
    _resolve_confined_sandbox_path,
    _strip_builder_holdouts_from_sandbox,
    _truncate_utf8_bytes,
)
from _internal.dast_sandbox_runner.staging_overlay import cleanup_nvme_staging_snapshot  # noqa: F401
from .e2e_pytest_metrics import (
    _build_parallel_pytest_metrics,  # noqa: F401
    _build_pytest_metrics,  # noqa: F401
    _build_sandbox_pytest_args,  # noqa: F401
    _count_dot_progress,  # noqa: F401
    _cov_pct_from_totals,  # noqa: F401
    _expected_builder_holdout_deselections,  # noqa: F401
    _extract_non_pass_counts,  # noqa: F401
    _extract_re_int,  # noqa: F401
    _extract_traced_entry_and_args,
    _generate_trace_harness_script,
    _parse_coverage_traces,
    _read_dast_cov_totals,  # noqa: F401
    _resolve_sandbox_pythonpath,
    _resolve_traced_entry_arg,  # noqa: F401
    _run_probes_concurrent,  # noqa: F401
    _run_probes_concurrent_bridge,  # noqa: F401
    _try_resolve_existing_entry,  # noqa: F401
)
from .win32_job import (
    _HAS_PSUTIL,
    _assign_pid_to_job,
    _close_job_handle_safe,
    _create_kill_on_close_job,
    _get_process_memory_rss,
    _resume_process_primary_thread,
    _terminate_process_tree_fallback,
    psutil,
)


def build_traced_command(
    sandbox_dir: Path,
    raw_cmd: List[str],
    target_script_name: Optional[str],
    trace_coverage: bool,
    env: Dict[str, str],
    cov_out_file: Path,
) -> List[str]:
    """
    Avvolge il comando nell'harness PEP 669/trace.Trace quando trace_coverage e target sono attivi.
    """
    if not (trace_coverage and target_script_name):
        return list(raw_cmd)
    sys_mod = _facade_attr("sys", sys)
    resolve_fn = _facade_attr("_resolve_confined_sandbox_path", _resolve_confined_sandbox_path)
    gen_fn = _facade_attr("_generate_trace_harness_script", _generate_trace_harness_script)

    is_py_cmd, py_arg_idx = False, 0
    if raw_cmd:
        is_py_cmd = os.path.normcase(raw_cmd[0]) == os.path.normcase(sys_mod.executable) or Path(
            raw_cmd[0]
        ).stem.lower().startswith("python")
        if is_py_cmd:
            py_arg_idx = 1
            while py_arg_idx < len(raw_cmd) and raw_cmd[py_arg_idx] in (
                "-u",
                "-B",
                "-O",
                "-E",
                "-s",
                "-S",
                "-I",
            ):
                py_arg_idx += 1

    harness_path = resolve_fn(sandbox_dir, "_nk_trace_harness.py")
    if not harness_path.exists():
        harness_path.write_text(gen_fn(), encoding="utf-8")

    env["_NK_TRACE_TARGET_PATH"] = str(resolve_fn(sandbox_dir, target_script_name).resolve())
    env["_NK_TRACE_SANDBOX_ROOT"] = str(sandbox_dir.resolve())
    entry_script_path, extra_args = resolve_fn(sandbox_dir, target_script_name), []
    if is_py_cmd:
        entry_script_path, extra_args = _extract_traced_entry_and_args(
            sandbox_dir,
            raw_cmd[py_arg_idx:],
            entry_script_path,
            target_script_name,
            True,
            resolve_fn,
        )
    elif raw_cmd:
        entry_script_path, extra_args = _extract_traced_entry_and_args(
            sandbox_dir, raw_cmd, entry_script_path, target_script_name, False, resolve_fn
        )
    return [
        sys_mod.executable,
        "-B",
        str(harness_path),
        str(cov_out_file),
        str(entry_script_path),
        *extra_args,
    ]


async def _kill_proc_async_safe(proc: Any) -> bool:
    """Termina un processo asyncio gestendo processi gia chiusi o non accessibili."""
    if proc is None:
        return False
    try:
        proc.kill()
        await proc.wait()
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


async def _spawn_win32_job_proc(
    asyncio_mod: Any,
    actual_cmd: List[str],
    sandbox_dir: Path,
    env: Dict[str, str],
    suspended_flags: int,
    devnull_in: Any,
    job_ref: List[Optional[int]],
    create_job_fn: Any,
    assign_job_fn: Any,
    resume_fn: Any,
) -> Any:
    """Avvia il processo in Job Object Win32 in modalita rigorosamente fail-closed."""
    job_handle = create_job_fn()
    job_ref[0] = job_handle
    if job_handle is None:
        raise RuntimeError("Creazione Win32 Job Object fallita (fail-closed)")
    proc = await asyncio_mod.create_subprocess_exec(
        *actual_cmd,
        cwd=str(sandbox_dir),
        stdin=devnull_in,
        stdout=asyncio_mod.subprocess.PIPE,
        stderr=asyncio_mod.subprocess.PIPE,
        env=env,
        creationflags=suspended_flags,
    )
    try:
        pid = proc.pid
        if not (pid and assign_job_fn(job_handle, pid)):
            raise RuntimeError(f"AssignProcessToJobObject fallita su PID {pid} (fail-closed)")
        if not (pid and resume_fn(pid)):
            raise RuntimeError(f"ResumeThread fallito su PID {pid} (fail-closed)")
    except Exception:
        await _kill_proc_async_safe(proc)
        raise
    return proc


def _resolve_psutil_proc(has_psutil: bool, psutil_mod: Any, pid: Optional[int]) -> Any:
    """Risolve un handle psutil.Process in sicurezza o restituisce None."""
    if not (has_psutil and psutil_mod is not None and pid):
        return None
    try:
        return psutil_mod.Process(pid)
    except Exception:
        return None


def _close_job_ref_safe(job_ref: List[Optional[int]], close_job_fn: Any) -> None:
    """Chiude l'handle del Job Object se presente azzerando il riferimento."""
    if job_ref[0] is not None:
        close_job_fn(job_ref[0])
        job_ref[0] = None


def _is_builder_profile(profile: str) -> bool:
    """True esclusivamente quando il profilo sandbox normalizzato equivale a 'builder'."""
    return bool(profile and profile.strip().lower() == "builder")


class DASTSandboxRunner:
    """Esegue codice reale dentro una ShadowSandbox con controllo di tempo e memoria."""

    def __init__(self, config: Optional[SandboxConfig] = None) -> None:
        self.config = config or SandboxConfig()
        self._rss_lock = threading.Lock()
        self._last_peak_memory_bytes: int = 0

    def _prepare_env_and_cmd(
        self,
        sandbox: ShadowSandbox,
        command: Sequence[str],
        target_script_name: Optional[str],
        strip_fn: Any,
        env_fn: Any,
    ) -> Tuple[Dict[str, str], List[str], Path]:
        is_builder = _is_builder_profile(self.config.profile)
        if is_builder:
            strip_fn(sandbox.sandbox_dir)
        env = env_fn(self.config.env_vars)
        env["PYTHONPATH"] = _resolve_sandbox_pythonpath(
            sandbox.sandbox_dir, env.get("PYTHONPATH", ""), is_builder
        )
        cov_out_file = sandbox.sandbox_dir / "_nk_coverage_out.json"
        actual_cmd = build_traced_command(
            sandbox.sandbox_dir,
            list(command),
            target_script_name,
            self.config.trace_coverage,
            env,
            cov_out_file,
        )
        return env, actual_cmd, cov_out_file

    async def _watch_sandbox_proc(
        self,
        proc: Any,
        pid: Optional[int],
        start_time: float,
        rss_state: _RSSMonitorState,
        flags: List[bool],
        asyncio_mod: Any,
        time_mod: Any,
        has_psutil: bool,
        psutil_mod: Any,
        get_rss_fn: Any,
    ) -> None:
        """Monitora timeout e RSS chiudendo l'albero al superamento delle soglie."""
        max_bytes, p_process = (
            int(self.config.max_memory_mb * 1024 * 1024),
            _resolve_psutil_proc(has_psutil, psutil_mod, pid),
        )
        while flags[2]:
            await asyncio_mod.sleep(self.config.poll_interval_sec)
            if not flags[2]:
                break
            if p_process is None:
                p_process = _resolve_psutil_proc(has_psutil, psutil_mod, pid)
            if (time_mod.perf_counter() - start_time) > self.config.timeout_sec:
                flags[0] = True
                self._kill_process_tree(proc, p_process)
                break
            current_mem = get_rss_fn(pid or 0, p_process, rss_state=rss_state)
            rss_state.record_sample(current_mem)
            if current_mem > max_bytes:
                flags[1] = True
                self._kill_process_tree(proc, p_process)
                break

    async def _communicate_with_watchdog(
        self,
        proc: Any,
        start_time: float,
        rss_state: _RSSMonitorState,
        asyncio_mod: Any,
        time_mod: Any,
        has_psutil: bool,
        psutil_mod: Any,
        get_rss_fn: Any,
    ) -> Tuple[bytes, bytes, bool, bool]:
        pid, flags = proc.pid, [False, False, True]
        watchdog_task = asyncio_mod.create_task(
            self._watch_sandbox_proc(
                proc,
                pid,
                start_time,
                rss_state,
                flags,
                asyncio_mod,
                time_mod,
                has_psutil,
                psutil_mod,
                get_rss_fn,
            )
        )
        stdout_bytes, stderr_bytes = b"", b""
        try:
            stdout_bytes, stderr_bytes = await proc.communicate()
        except Exception:
            self._kill_process_tree(proc, _resolve_psutil_proc(has_psutil, psutil_mod, pid))
        finally:
            flags[2] = False
            if not watchdog_task.done():
                watchdog_task.cancel()
                try:
                    await watchdog_task
                except asyncio_mod.CancelledError:
                    flags[2] = False
        return stdout_bytes, stderr_bytes, flags[0], flags[1]

    def _build_report(
        self,
        sandbox: ShadowSandbox,
        actual_cmd: List[str],
        cov_out_file: Path,
        proc: Any,
        stdout_bytes: bytes,
        stderr_bytes: bytes,
        timed_out: bool,
        memory_exceeded: bool,
        start_time: float,
        rss_state: _RSSMonitorState,
        time_mod: Any,
    ) -> SandboxTelemetryReport:
        peak_memory_bytes = rss_state.get_peak()
        with self._rss_lock:
            self._last_peak_memory_bytes = peak_memory_bytes
        exit_code = proc.returncode if proc.returncode is not None else -1
        statement_traces, executed_statements = _parse_coverage_traces(cov_out_file)
        return SandboxTelemetryReport(
            sandbox_id=sandbox.sandbox_id,
            sandbox_dir=str(sandbox.sandbox_dir),
            command=actual_cmd,
            exit_code=exit_code,
            duration_sec=round(time_mod.perf_counter() - start_time, 6),
            peak_memory_bytes=peak_memory_bytes,
            timed_out=timed_out,
            memory_exceeded=memory_exceeded,
            stdout=_truncate_utf8_bytes(stdout_bytes, DAST_MAX_OUTPUT_BYTES),
            stderr=_truncate_utf8_bytes(stderr_bytes, DAST_MAX_OUTPUT_BYTES),
            executed_statements=executed_statements,
            statement_traces=statement_traces,
            success=(exit_code == 0) and not timed_out and not memory_exceeded,
        )

    async def run_in_sandbox(
        self,
        sandbox: ShadowSandbox,
        command: Sequence[str],
        target_script_name: Optional[str] = None,
    ) -> SandboxTelemetryReport:
        """Avvia il comando nella sandbox con Job Object Win32 fail-closed e telemetria."""
        if not sandbox._is_active:
            sandbox.create()
        sys_mod, asyncio_mod, time_mod = (
            _facade_attr("sys", sys),
            _facade_attr("asyncio", asyncio),
            _facade_attr("time", time),
        )
        has_psutil, psutil_mod = (
            _facade_attr("_HAS_PSUTIL", _HAS_PSUTIL),
            _facade_attr("psutil", psutil),
        )
        create_job_fn, assign_job_fn = (
            _facade_attr("_create_kill_on_close_job", _create_kill_on_close_job),
            _facade_attr("_assign_pid_to_job", _assign_pid_to_job),
        )
        resume_fn, close_job_fn = (
            _facade_attr("_resume_process_primary_thread", _resume_process_primary_thread),
            _facade_attr("_close_job_handle_safe", _close_job_handle_safe),
        )
        get_rss_fn = _facade_attr("_get_process_memory_rss", _get_process_memory_rss)
        env, actual_cmd, cov_out_file = self._prepare_env_and_cmd(
            sandbox,
            command,
            target_script_name,
            _facade_attr(
                "_strip_builder_holdouts_from_sandbox", _strip_builder_holdouts_from_sandbox
            ),
            _facade_attr("_build_sanitized_sandbox_env", _build_sanitized_sandbox_env),
        )
        start_time, rss_state, is_win = (
            time_mod.perf_counter(),
            _RSSMonitorState(),
            sys_mod.platform == "win32",
        )
        suspended_flags = win32_detached_flags(CREATE_SUSPENDED) if is_win else 0
        devnull_in, job_ref = getattr(asyncio_mod.subprocess, "DEVNULL", subprocess.DEVNULL), [None]
        try:
            if is_win:
                proc = await _spawn_win32_job_proc(
                    asyncio_mod,
                    actual_cmd,
                    sandbox.sandbox_dir,
                    env,
                    suspended_flags,
                    devnull_in,
                    job_ref,
                    create_job_fn,
                    assign_job_fn,
                    resume_fn,
                )
            else:
                proc = await asyncio_mod.create_subprocess_exec(
                    *actual_cmd,
                    cwd=str(sandbox.sandbox_dir),
                    stdin=devnull_in,
                    stdout=asyncio_mod.subprocess.PIPE,
                    stderr=asyncio_mod.subprocess.PIPE,
                    env=env,
                    start_new_session=True,
                )
            (
                stdout_bytes,
                stderr_bytes,
                timed_out,
                memory_exceeded,
            ) = await self._communicate_with_watchdog(
                proc,
                start_time,
                rss_state,
                asyncio_mod,
                time_mod,
                has_psutil,
                psutil_mod,
                get_rss_fn,
            )
        finally:
            _close_job_ref_safe(job_ref, close_job_fn)
        return self._build_report(
            sandbox,
            actual_cmd,
            cov_out_file,
            proc,
            stdout_bytes,
            stderr_bytes,
            timed_out,
            memory_exceeded,
            start_time,
            rss_state,
            time_mod,
        )

    def _kill_psutil_handles(self, parent: Optional[Any], children: Optional[List[Any]]) -> None:
        for p in (children or []) + [parent]:
            try:
                p.kill()
            except Exception:
                continue

    def _kill_process_tree(
        self,
        proc: Optional[asyncio.subprocess.Process] = None,
        parent: Optional[Any] = None,
        children: Optional[List[Any]] = None,
    ) -> None:
        """Termina l'intero albero dei processi partendo da taskkill /F /T."""
        sys_mod, sub_mod = _facade_attr("sys", sys), _facade_attr("subprocess", subprocess)
        has_psutil, psutil_mod = (
            _facade_attr("_HAS_PSUTIL", _HAS_PSUTIL),
            _facade_attr("psutil", psutil),
        )
        term_fallback_fn = _facade_attr(
            "_terminate_process_tree_fallback", _terminate_process_tree_fallback
        )
        target_pid = proc.pid if (proc is not None and proc.pid) else getattr(parent, "pid", None)
        if sys_mod.platform == "win32" and target_pid:
            try:
                sub_mod.run(
                    ["taskkill", "/F", "/T", "/PID", str(target_pid)],
                    stdin=getattr(sub_mod, "DEVNULL", subprocess.DEVNULL),
                    stdout=sub_mod.DEVNULL,
                    stderr=sub_mod.DEVNULL,
                    creationflags=win32_detached_flags(),
                    timeout=2.0,
                )
            except Exception:
                term_fallback_fn(target_pid)
        if has_psutil and psutil_mod is not None and parent is not None:
            self._kill_psutil_handles(parent, children)
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                return

    def kill_process_tree(
        self,
        proc: Optional[asyncio.subprocess.Process] = None,
        parent: Optional[Any] = None,
        children: Optional[List[Any]] = None,
    ) -> bool:
        """Termina in modo idempotente l'albero dei processi gestendo gli errori di sistema."""
        try:
            self._kill_process_tree(proc=proc, parent=parent, children=children)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        return True


__all__ = [
    "CoverageTraceItem",
    "DASTSandboxRunner",
    "build_traced_command",
    "cleanup_nvme_staging_snapshot",
    "parse_pytest_summary",
    "resolve_coverage_source",
    "run_parallel_pytest_shards",
    "should_use_parallel_shards",
]
