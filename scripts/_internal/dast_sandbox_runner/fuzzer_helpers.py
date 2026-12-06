# -*- coding: utf-8 -*-
"""Helper di parsing coverage, PYTHONPATH, Job Object Win32 e psutil per fuzzer."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .constants import CoverageTraceItem


def _parse_coverage_traces(
    cov_out_file: Any,
) -> tuple[List[CoverageTraceItem], List[str]]:
    """Carica e ordina in modo deterministico le tracce coverage emesse dall'harness."""
    if not cov_out_file.exists():
        return [], []
    statement_traces: List[CoverageTraceItem] = []
    executed_statements: List[str] = []
    try:
        raw_cov = json.loads(cov_out_file.read_text(encoding="utf-8"))
        for item in raw_cov:
            trace_item = CoverageTraceItem(
                file_name=item["file_name"],
                line_number=item["line_number"],
                execution_count=item["execution_count"],
            )
            statement_traces.append(trace_item)
            executed_statements.append(trace_item.statement_id)
        executed_statements = sorted(set(executed_statements))
        statement_traces.sort(key=lambda x: (x.file_name, x.line_number))
    except Exception:
        return [], []
    return statement_traces, executed_statements


def _resolve_sandbox_pythonpath(
    sandbox_dir: Path,
    existing_pypath: str,
    is_builder_profile: bool,
) -> str:
    """Costruisce PYTHONPATH includendo la radice sandbox e preservando solo path confinati in builder."""
    sandbox_path_str = str(sandbox_dir)
    if not is_builder_profile:
        return (
            f"{sandbox_path_str}{os.pathsep}{existing_pypath}"
            if existing_pypath
            else sandbox_path_str
        )
    sb_resolved = sandbox_dir.resolve()
    confined_parts: List[str] = [sandbox_path_str]
    for raw_part in existing_pypath.split(os.pathsep):
        part = raw_part.strip()
        if not part:
            continue
        try:
            p_res = Path(part).resolve()
        except OSError:
            continue
        if p_res == sb_resolved or p_res.is_relative_to(sb_resolved):
            p_str = str(p_res)
            if p_str not in confined_parts:
                confined_parts.append(p_str)
    return os.pathsep.join(confined_parts)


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
    asyncio_mod: Any, actual_cmd: List[str], sandbox_dir: Path, env: Dict[str, str],
    suspended_flags: int, devnull_in: Any, job_ref: List[Optional[int]],
    create_job_fn: Any, assign_job_fn: Any, resume_fn: Any,
) -> Any:
    """Avvia il processo in Job Object Win32 in modalita rigorosamente fail-closed."""
    job_handle = create_job_fn()
    job_ref[0] = job_handle
    if job_handle is None:
        raise RuntimeError("Creazione Win32 Job Object fallita (fail-closed)")
    proc = await asyncio_mod.create_subprocess_exec(
        *actual_cmd, cwd=str(sandbox_dir), stdin=devnull_in,
        stdout=asyncio_mod.subprocess.PIPE, stderr=asyncio_mod.subprocess.PIPE,
        env=env, creationflags=suspended_flags,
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
