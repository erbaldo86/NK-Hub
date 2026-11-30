"""Esecuzione sottoprocessi Job-isolated (fail-closed su Win32) e scrittura atomica report."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.staging_manifest import is_reparse_entry

from .constants import CREATE_SUSPENDED, _facade_attr, win32_detached_flags
from .staging_overlay import resolve_dast_lane_report_path
from .trace_harness import (  # noqa: F401
    _extract_traced_entry_and_args,
    _generate_trace_harness_script,
    _resolve_traced_entry_arg,
    build_traced_command,
)
from .win32_job import (
    _assign_pid_to_job, _close_job_handle_safe, _create_kill_on_close_job,
    _resume_process_primary_thread, _terminate_process_tree_fallback,
)


def _resolve_explicit_report_path(explicit_output: Path | str) -> Optional[Path]:
    raw_str = str(explicit_output).strip()
    if not raw_str:
        return None
    out_p = Path(raw_str)
    if (out_p.exists() and out_p.is_dir()) or raw_str.endswith(("/", "\\")):
        return out_p / f"dast_report_{uuid.uuid4().hex[:8]}.json"
    return out_p


def resolve_dast_report_path(
    target_dir: Path | str = "",
    explicit_output: Optional[Path | str] = None,
    *,
    repo_root: Optional[Path | str] = None,
    lane_id: Optional[str] = None,
) -> Path:
    """Risolve il percorso report DAST isolato per repo_root/lane_id o dast_report_<uuid8>.json."""
    if explicit_output is not None and (resolved_exp := _resolve_explicit_report_path(explicit_output)) is not None:
        return resolved_exp
    has_target = bool(target_dir and str(target_dir).strip())
    if has_target and repo_root is None and lane_id is None:
        return Path(target_dir) / f"dast_report_{uuid.uuid4().hex[:8]}.json"
    base_dir = Path(target_dir) if has_target else (Path(tempfile.gettempdir()) / "nk_diagnostics")
    return resolve_dast_lane_report_path(base_dir, lane_id, repo_root=repo_root)


def write_atomic_dast_report(
    payload: Dict[str, Any], target_dir: Path | str = "", explicit_output: Optional[Path | str] = None,
    *, repo_root: Optional[Path | str] = None, lane_id: Optional[str] = None,
) -> Path:
    """Scrive atomicamente il report JSON DAST prevenendo collisioni concorrenti."""
    final_path = resolve_dast_report_path(
        target_dir, explicit_output=explicit_output, repo_root=repo_root, lane_id=lane_id
    )
    if is_reparse_entry(final_path) or is_reparse_entry(final_path.parent):
        raise OSError(f"Reparse point vietato su report DAST: {final_path}")
    write_fn = _facade_attr("atomic_write_json", atomic_write_json)
    ok, err_msg = write_fn(final_path, payload, indent=2, ensure_ascii=False)
    if not ok:
        raise OSError(f"Scrittura report DAST fallita su {final_path}: {err_msg}")
    return final_path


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
    cmd: Sequence[str], cwd: Path, env: Dict[str, str], handle_ref: List[Optional[int]],
    sub_mod: Any, devnull_in: Any, assign_job_fn: Any, resume_fn: Any,
    close_job_fn: Any, detached_flags: int, suspended_flags: int,
    *, require_job: bool = False,
) -> Any:
    """Avvia il sottoprocesso in Job Object Win32 con chiusura fail-closed su assegnazione/resume falliti."""
    if handle_ref[0] is None:
        if require_job:
            raise OSError("Creazione Win32 Job Object fallita (fail-closed)")
        return sub_mod.Popen(
            list(cmd), cwd=str(cwd), env=env, stdin=devnull_in, stdout=sub_mod.PIPE,
            stderr=sub_mod.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=detached_flags,
        )

    proc = sub_mod.Popen(
        list(cmd), cwd=str(cwd), env=env, stdin=devnull_in, stdout=sub_mod.PIPE,
        stderr=sub_mod.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=suspended_flags,
    )
    try:
        assigned = bool(proc.pid and assign_job_fn(handle_ref[0], proc.pid))
        if not assigned:
            raise OSError(f"AssignProcessToJobObject fallita su PID {proc.pid} (fail-closed)")
        resumed = bool(proc.pid and resume_fn(proc.pid))
        if not resumed:
            raise OSError(f"ResumeThread fallito su PID {proc.pid} (fail-closed)")
    except Exception:
        _kill_and_reap_proc(proc)
        _close_handle_ref(handle_ref, close_job_fn)
        raise
    return proc


def _kill_timed_out_job_proc(
    proc: Any, is_win: bool, sub_mod: Any, devnull_in: Any,
    detached_flags: int, term_fallback_fn: Any,
) -> None:
    """Termina l'albero di processi in caso di TimeoutExpired."""
    if is_win and proc.pid:
        try:
            sub_mod.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=devnull_in, stdout=sub_mod.DEVNULL, stderr=sub_mod.DEVNULL,
                creationflags=detached_flags, timeout=2.0,
            )
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            term_fallback_fn(proc.pid)
    _kill_and_reap_proc(proc)


def _run_job_isolated_subprocess(
    cmd: Sequence[str], cwd: Path, env: Dict[str, str], timeout_sec: float,
) -> subprocess.CompletedProcess[str]:
    """Esegue un sottoprocesso sincrono con CREATE_SUSPENDED e Job Object Win32 fail-closed."""
    sys_mod = _facade_attr("sys", sys)
    sub_mod = _facade_attr("subprocess", subprocess)
    create_job_fn = _facade_attr("_create_kill_on_close_job", _create_kill_on_close_job)
    assign_job_fn = _facade_attr("_assign_pid_to_job", _assign_pid_to_job)
    resume_fn = _facade_attr("_resume_process_primary_thread", _resume_process_primary_thread)
    close_job_fn = _facade_attr("_close_job_handle_safe", _close_job_handle_safe)
    term_fallback_fn = _facade_attr("_terminate_process_tree_fallback", _terminate_process_tree_fallback)

    is_win = sys_mod.platform == "win32"
    detached_flags = win32_detached_flags() if is_win else 0
    suspended_flags = win32_detached_flags(CREATE_SUSPENDED) if is_win else 0
    devnull_in = getattr(sub_mod, "DEVNULL", subprocess.DEVNULL)

    handle_ref: List[Optional[int]] = [None]
    proc: Any = None
    completed = False
    try:
        handle_ref[0] = create_job_fn() if is_win else None
        proc = _spawn_job_isolated_proc(
            cmd, cwd, env, handle_ref, sub_mod, devnull_in,
            assign_job_fn, resume_fn, close_job_fn, detached_flags, suspended_flags,
            require_job=is_win,
        )
        out_str, err_str = proc.communicate(timeout=timeout_sec)
        completed = True
        return sub_mod.CompletedProcess(
            args=list(cmd), returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=out_str, stderr=err_str,
        )
    except sub_mod.TimeoutExpired:
        if proc is not None:
            _kill_timed_out_job_proc(proc, is_win, sub_mod, devnull_in, detached_flags, term_fallback_fn)
        raise
    finally:
        if not completed and proc is not None:
            _kill_and_reap_proc(proc)
        _close_handle_ref(handle_ref, close_job_fn)
