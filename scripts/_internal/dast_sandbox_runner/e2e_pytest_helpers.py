"""Harness PEP 669, metriche pytest/coverage e runner asincrono DASTSandboxRunner."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.isolated_test_runner import win32_detached_flags
from _internal.nk_common.pytest_parallel import resolve_coverage_source, run_parallel_pytest_shards, should_use_parallel_shards  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_pytest_summary  # noqa: F401

from _internal.dast_sandbox_runner import (
    CREATE_SUSPENDED,
    DAST_MAX_OUTPUT_BYTES,
    _RSSMonitorState,
    _facade_attr,
)
from _internal.dast_sandbox_runner.sandbox_fs import (
    CoverageTraceItem,
    SandboxConfig,
    SandboxTelemetryReport,
    ShadowSandbox,
    _build_sanitized_sandbox_env,
    _resolve_confined_sandbox_path,
    _strip_builder_holdouts_from_sandbox,
    _truncate_utf8_bytes,
)
from _internal.dast_sandbox_runner.staging_overlay import cleanup_nvme_staging_snapshot  # noqa: F401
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


def _generate_trace_harness_script() -> str:
    """Genera lo script Python con PEP 669 sys.monitoring (e fallback trace.Trace < 3.12)."""
    return '''"""Harness di tracciamento deterministico NK Hub (PEP 669 + fallback trace.Trace)."""
import json, os, sys
from pathlib import Path

def _run_with_monitoring(code, global_dict, target_script, target_exact, sandbox_root, counts):
    mon = getattr(sys, "monitoring", None)
    if mon is None or sys.version_info < (3, 12):
        return False
    tool_id = None
    for cand in (4, 3, 5, 1, 2):
        try:
            if mon.get_tool(cand) is None:
                mon.use_tool_id(cand, "nk_dast_trace")
                tool_id = cand
                break
        except ValueError:
            continue
    if tool_id is None:
        return False
    name_cache, disable_tok = {}, getattr(mon, "DISABLE", None)
    def _on_line(code_obj, lineno):
        fn = getattr(code_obj, "co_filename", "")
        matched = name_cache.get(fn, False)
        if matched is False:
            try:
                fpath = Path(fn).resolve() if (fn and not fn.startswith("<")) else None
                matched = fpath.relative_to(sandbox_root).as_posix() if (fpath is not None and fpath.is_relative_to(sandbox_root) and fpath in (target_exact, target_script)) else None
            except OSError:
                matched = None
            name_cache[fn] = matched
        if matched is not None and isinstance(lineno, int) and lineno >= 1:
            key = (matched, lineno)
            counts[key] = counts.get(key, 0) + 1
            return None
        return disable_tok
    try:
        mon.register_callback(tool_id, mon.events.LINE, _on_line)
        mon.set_events(tool_id, mon.events.LINE)
        exec(code, global_dict, global_dict)
    finally:
        for fn_call in (lambda: mon.set_events(tool_id, 0), lambda: mon.register_callback(tool_id, mon.events.LINE, None), lambda: mon.free_tool_id(tool_id)):
            try:
                fn_call()
            except Exception:
                pass
    return True

def _run_with_trace(code, global_dict, target_script, target_exact, sandbox_root, counts):
    import trace
    tracer = trace.Trace(count=True, trace=False, ignoredirs=[sys.prefix, sys.exec_prefix])
    try:
        tracer.runctx(code, global_dict, global_dict)
    finally:
        for (filename, lineno), count in tracer.results().counts.items():
            try:
                fpath = Path(filename).resolve() if (filename and not filename.startswith("<")) else None
            except OSError:
                continue
            if fpath is not None and fpath.is_relative_to(sandbox_root) and fpath in (target_exact, target_script):
                key = (fpath.relative_to(sandbox_root).as_posix(), int(lineno))
                counts[key] = counts.get(key, 0) + int(count)

def main():
    if len(sys.argv) < 3:
        sys.stderr.write("Usage: python _nk_trace_harness.py <coverage_out_json> <target_script> [args...]\\n")
        sys.exit(1)
    cov_out_path, target_script = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    sys.argv = sys.argv[2:]
    raw_sb, raw_tgt = os.environ.pop("_NK_TRACE_SANDBOX_ROOT", ""), os.environ.pop("_NK_TRACE_TARGET_PATH", "")
    sandbox_root = Path(raw_sb).resolve() if raw_sb else target_script.parent
    cand_tgt = Path(raw_tgt).resolve() if raw_tgt else target_script
    target_exact = cand_tgt if cand_tgt.is_relative_to(sandbox_root) else target_script
    if not target_script.is_relative_to(sandbox_root):
        target_script = target_exact
    dumps_fn, out_writer, counts = json.dumps, cov_out_path.write_text, {}
    with open(target_script, "rb") as f:
        code = compile(f.read(), str(target_script), "exec")
    global_dict = {"__name__": "__main__", "__file__": str(target_script)}
    try:
        if not _run_with_monitoring(code, global_dict, target_script, target_exact, sandbox_root, counts):
            _run_with_trace(code, global_dict, target_script, target_exact, sandbox_root, counts)
    finally:
        trace_data = [{"file_name": fname, "line_number": int(lineno), "execution_count": int(cnt)} for (fname, lineno), cnt in sorted(counts.items()) if int(cnt) >= 1]
        out_writer(dumps_fn(trace_data), encoding="utf-8")

if __name__ == "__main__":
    main()
'''


def _resolve_traced_entry_arg(sandbox_dir: Path, raw_arg: str, resolve_fn: Any) -> Path:
    """Confina sempre lo script di ingresso del trace harness dentro sandbox_dir."""
    cand = Path(raw_arg)
    if cand.is_absolute():
        sb_root, cand_resolved = sandbox_dir.resolve(), cand.resolve()
        if cand_resolved.is_relative_to(sb_root) and cand_resolved != sb_root:
            return resolve_fn(sandbox_dir, cand_resolved.relative_to(sb_root).as_posix())
    return resolve_fn(sandbox_dir, raw_arg)


def _try_resolve_existing_entry(sandbox_dir: Path, first: str, resolve_fn: Any) -> Optional[Path]:
    try:
        cand_resolved = _resolve_traced_entry_arg(sandbox_dir, first, resolve_fn)
        return cand_resolved if cand_resolved.is_file() else None
    except ValueError:
        return None


def _extract_traced_entry_and_args(
    sandbox_dir: Path, args_seq: List[str], default_entry: Path,
    target_script_name: str, check_existing: bool, resolve_fn: Any,
) -> Tuple[Path, List[str]]:
    """Estrae e confina lo script di ingresso dagli argomenti del comando tracciato."""
    if not args_seq or args_seq[0].startswith("-"):
        return default_entry, args_seq
    first = args_seq[0]
    if first == target_script_name:
        return default_entry, args_seq[1:]
    if first.endswith(".py"):
        return _resolve_traced_entry_arg(sandbox_dir, first, resolve_fn), args_seq[1:]
    if check_existing and (cand := _try_resolve_existing_entry(sandbox_dir, first, resolve_fn)) is not None:
        return cand, args_seq[1:]
    return default_entry, args_seq


def build_traced_command(
    sandbox_dir: Path, raw_cmd: List[str], target_script_name: Optional[str],
    trace_coverage: bool, env: Dict[str, str], cov_out_file: Path,
) -> List[str]:
    """Avvolge il comando nell'harness PEP 669/trace.Trace quando trace_coverage e target sono attivi."""
    if not (trace_coverage and target_script_name):
        return list(raw_cmd)
    sys_mod = _facade_attr("sys", sys)
    resolve_fn = _facade_attr("_resolve_confined_sandbox_path", _resolve_confined_sandbox_path)
    gen_fn = _facade_attr("_generate_trace_harness_script", _generate_trace_harness_script)

    is_py_cmd, py_arg_idx = False, 0
    if raw_cmd:
        is_py_cmd = os.path.normcase(raw_cmd[0]) == os.path.normcase(sys_mod.executable) or Path(raw_cmd[0]).stem.lower().startswith("python")
        if is_py_cmd:
            py_arg_idx = 1
            while py_arg_idx < len(raw_cmd) and raw_cmd[py_arg_idx] in ("-u", "-B", "-O", "-E", "-s", "-S", "-I"):
                py_arg_idx += 1

    harness_path = resolve_fn(sandbox_dir, "_nk_trace_harness.py")
    if not harness_path.exists():
        harness_path.write_text(gen_fn(), encoding="utf-8")

    env["_NK_TRACE_TARGET_PATH"] = str(resolve_fn(sandbox_dir, target_script_name).resolve())
    env["_NK_TRACE_SANDBOX_ROOT"] = str(sandbox_dir.resolve())
    entry_script_path, extra_args = resolve_fn(sandbox_dir, target_script_name), []
    if is_py_cmd:
        entry_script_path, extra_args = _extract_traced_entry_and_args(sandbox_dir, raw_cmd[py_arg_idx:], entry_script_path, target_script_name, True, resolve_fn)
    elif raw_cmd:
        entry_script_path, extra_args = _extract_traced_entry_and_args(sandbox_dir, raw_cmd, entry_script_path, target_script_name, False, resolve_fn)
    return [sys_mod.executable, "-B", str(harness_path), str(cov_out_file), str(entry_script_path), *extra_args]


def _extract_re_int(pattern: str, text: str) -> int:
    """Estrae un contatore intero da pattern regex o restituisce 0."""
    m = re.search(pattern, text)
    return int(m.group(1)) if m else 0


def _count_dot_progress(pt_combined: str) -> int:
    """Conta i test superati espressi con progresso compatto a punti pytest."""
    return sum(
        m.group(1).count(".")
        for m in re.finditer(r"^([.sxXFE]+)\s+\[\s*\d+%\]", pt_combined.replace("\r\n", "\n"), flags=re.MULTILINE)
    )


def _extract_non_pass_counts(source: Union[str, Dict[str, Any]], returncode: int) -> Tuple[int, int, int]:
    """Estrae (skipped, deselected, failed) da log testuale o dizionario JUnit normalizzato."""
    if isinstance(source, dict):
        skipped = int(source.get("skipped", 0)) + int(source.get("xfailed", 0))
        deselected = int(source.get("deselected", 0))
        failed = int(source.get("failed", 0)) + int(source.get("errors", 0))
    else:
        parsed = parse_pytest_summary(source, "")
        skipped = int(parsed.get("skipped", 0)) + int(parsed.get("xfailed", 0))
        deselected = int(parsed.get("deselected", 0))
        failed = int(parsed.get("failed", 0)) + int(parsed.get("errors", 0))
    if returncode != 0 and failed == 0:
        failed = 1
    return skipped, deselected, failed


def _cov_pct_from_totals(totals: Dict[str, Any], pct_key: str, num_key: str, den_key: str) -> float:
    raw = totals.get(pct_key)
    if raw is not None:
        return float(raw)
    den = float(totals.get(den_key, 0) or 0)
    return (float(totals.get(num_key, 0) or 0) / den) * 100.0 if den > 0 else 0.0


def _read_dast_cov_totals(cov_json_path: Optional[Path]) -> Dict[str, float]:
    if cov_json_path is None or not cov_json_path.is_file():
        return {}
    try:
        data = json.loads(cov_json_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    totals = data.get("totals") if isinstance(data, dict) else None
    if not isinstance(totals, dict) or not totals:
        return {}
    raw_stmt = _cov_pct_from_totals(totals, "percent_statements_covered", "covered_lines", "num_statements")
    raw_branch = _cov_pct_from_totals(totals, "percent_branches_covered", "covered_branches", "num_branches")
    raw_comb = totals.get("percent_covered")
    return {
        "statement_coverage_pct": round(raw_stmt, 2),
        "true_branch_coverage_pct": round(raw_branch, 2),
        "combined_coverage_pct": round(float(raw_branch if raw_comb is None else raw_comb), 2),
    }


def _build_pytest_metrics(
    returncode: int, raw_out: str, raw_err: str, duration: float, *, max_allowed_deselected: int = 0,
    cov_json_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Estrae conteggi pytest tramite parse_pytest_summary ed applica gate anti-gaming."""
    parsed = parse_pytest_summary(raw_out, raw_err)
    pt_passed_cnt = 0 if (returncode != 0 and parsed.get("source") == "dot_progress") else int(parsed.get("passed", 0))
    pt_skipped_cnt, pt_deselected_cnt, pt_failed_cnt = _extract_non_pass_counts(parsed, returncode)
    pt_total_cnt = pt_passed_cnt + pt_failed_cnt + pt_skipped_cnt + pt_deselected_cnt
    no_tests, allowed_desel = (returncode == 5 or pt_total_cnt == 0), max(0, int(max_allowed_deselected))
    pt_passed = returncode == 0 and not no_tests and pt_skipped_cnt == 0 and pt_deselected_cnt <= allowed_desel and pt_passed_cnt > 0
    res: Dict[str, Any] = {
        "executed": True, "passed": pt_passed, "exit_code": returncode, "no_tests_collected": no_tests,
        "tests_passed": pt_passed_cnt, "tests_failed": pt_failed_cnt, "tests_skipped": pt_skipped_cnt,
        "tests_deselected": pt_deselected_cnt, "tests_total": pt_total_cnt, "duration_s": round(duration, 3),
        "stdout": _truncate_utf8_bytes(raw_out, DAST_MAX_OUTPUT_BYTES),
        "stderr": _truncate_utf8_bytes(raw_err, DAST_MAX_OUTPUT_BYTES),
    }
    res.update(_read_dast_cov_totals(cov_json_path))
    if no_tests:
        res["error"] = "Pytest exit code 5: nessun test raccolto (anti-gaming gate)"
    return res


def _build_parallel_pytest_metrics(
    par: Dict[str, Any], junit_p: Path, *, max_allowed_deselected: int = 0, cov_json_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Aggrega i risultati degli shard pytest paralleli tramite JUnit XML e log combinato."""
    rc, log_txt = int(par.get("rc", 1)), str(par.get("log_text", "") or "")
    try:
        parsed = parse_pytest_summary(log_txt, "", junit_xml_path=junit_p)
    except (OSError, ValueError):
        parsed = parse_pytest_summary(log_txt, "", junit_xml_path=None)
    passed = int(parsed.get("passed", 0))
    skipped, deselected, failed = _extract_non_pass_counts(parsed, rc)
    total = passed + failed + skipped + deselected
    no_tests, timed_out = (rc == 5 or total == 0), bool(par.get("timed_out"))
    pt_passed = rc == 0 and not timed_out and not no_tests and skipped == 0 and deselected <= max(0, int(max_allowed_deselected)) and passed > 0
    res: Dict[str, Any] = {
        "executed": True, "passed": pt_passed, "exit_code": rc, "no_tests_collected": no_tests,
        "tests_passed": passed, "tests_failed": failed, "tests_skipped": skipped,
        "tests_deselected": deselected, "tests_total": total,
        "duration_s": round(float(par.get("duration_s", 0.0) or 0.0), 3),
        "stdout": _truncate_utf8_bytes(log_txt, DAST_MAX_OUTPUT_BYTES), "stderr": "",
        "workers_used": int(par.get("workers_used", 0) or 0),
    }
    res.update(_read_dast_cov_totals(cov_json_path))
    if timed_out:
        res["error"] = f"Pytest parallelo timeout dopo {par.get('duration_s', '')}s"
    elif no_tests:
        res["error"] = "Pytest exit code 5: nessun test raccolto (anti-gaming gate)"
    return res


def _expected_builder_holdout_deselections(norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None) -> int:
    """Restituisce 1 solo quando il profilo builder esclude il golden set evals (DYN-03)."""
    return 1 if (norm_prof == "builder" and stripped_holdouts and "tests/evals" in stripped_holdouts) else 0


def _build_sandbox_pytest_args(norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
    """Costruisce gli argomenti pytest sandbox gestendo DYN-03 per profilo builder."""
    args = ["-q", "--tb=short", "--import-mode=importlib"]
    if _expected_builder_holdout_deselections(norm_prof=norm_prof, stripped_holdouts=stripped_holdouts):
        args.extend(["-k", "not test_skill_evals_golden_set"])
    return tuple(args)


def _parse_coverage_traces(cov_out_file: Any) -> tuple[List[CoverageTraceItem], List[str]]:
    """Carica e ordina in modo deterministico le tracce coverage emesse dall'harness."""
    if not cov_out_file.exists():
        return [], []
    statement_traces: List[CoverageTraceItem] = []
    executed_statements: List[str] = []
    try:
        for item in json.loads(cov_out_file.read_text(encoding="utf-8")):
            trace_item = CoverageTraceItem(file_name=item["file_name"], line_number=item["line_number"], execution_count=item["execution_count"])
            statement_traces.append(trace_item)
            executed_statements.append(trace_item.statement_id)
        return sorted(statement_traces, key=lambda x: (x.file_name, x.line_number)), sorted(set(executed_statements))
    except Exception:
        return [], []


def _resolve_sandbox_pythonpath(sandbox_dir: Path, existing_pypath: str, is_builder_profile: bool) -> str:
    """Costruisce PYTHONPATH includendo la radice sandbox e preservando solo path confinati in builder."""
    sandbox_path_str = str(sandbox_dir)
    if not is_builder_profile:
        return f"{sandbox_path_str}{os.pathsep}{existing_pypath}" if existing_pypath else sandbox_path_str
    sb_resolved, confined_parts = sandbox_dir.resolve(), [sandbox_path_str]
    for raw_part in existing_pypath.split(os.pathsep):
        if not (part := raw_part.strip()):
            continue
        try:
            p_res = Path(part).resolve()
        except OSError:
            continue
        if (p_res == sb_resolved or p_res.is_relative_to(sb_resolved)) and str(p_res) not in confined_parts:
            confined_parts.append(str(p_res))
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
        stdout=asyncio_mod.subprocess.PIPE, stderr=asyncio_mod.subprocess.PIPE, env=env, creationflags=suspended_flags,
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
        self, sandbox: ShadowSandbox, command: Sequence[str], target_script_name: Optional[str], strip_fn: Any, env_fn: Any,
    ) -> Tuple[Dict[str, str], List[str], Path]:
        is_builder = _is_builder_profile(self.config.profile)
        if is_builder:
            strip_fn(sandbox.sandbox_dir)
        env = env_fn(self.config.env_vars)
        env["PYTHONPATH"] = _resolve_sandbox_pythonpath(sandbox.sandbox_dir, env.get("PYTHONPATH", ""), is_builder)
        cov_out_file = sandbox.sandbox_dir / "_nk_coverage_out.json"
        actual_cmd = build_traced_command(sandbox.sandbox_dir, list(command), target_script_name, self.config.trace_coverage, env, cov_out_file)
        return env, actual_cmd, cov_out_file

    async def _watch_sandbox_proc(
        self, proc: Any, pid: Optional[int], start_time: float, rss_state: _RSSMonitorState,
        flags: List[bool], asyncio_mod: Any, time_mod: Any, has_psutil: bool, psutil_mod: Any, get_rss_fn: Any,
    ) -> None:
        """Monitora timeout e RSS chiudendo l'albero al superamento delle soglie."""
        max_bytes, p_process = int(self.config.max_memory_mb * 1024 * 1024), _resolve_psutil_proc(has_psutil, psutil_mod, pid)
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
        self, proc: Any, start_time: float, rss_state: _RSSMonitorState,
        asyncio_mod: Any, time_mod: Any, has_psutil: bool, psutil_mod: Any, get_rss_fn: Any,
    ) -> Tuple[bytes, bytes, bool, bool]:
        pid, flags = proc.pid, [False, False, True]
        watchdog_task = asyncio_mod.create_task(self._watch_sandbox_proc(proc, pid, start_time, rss_state, flags, asyncio_mod, time_mod, has_psutil, psutil_mod, get_rss_fn))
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
        self, sandbox: ShadowSandbox, actual_cmd: List[str], cov_out_file: Path,
        proc: Any, stdout_bytes: bytes, stderr_bytes: bytes,
        timed_out: bool, memory_exceeded: bool, start_time: float, rss_state: _RSSMonitorState, time_mod: Any,
    ) -> SandboxTelemetryReport:
        peak_memory_bytes = rss_state.get_peak()
        with self._rss_lock:
            self._last_peak_memory_bytes = peak_memory_bytes
        exit_code = proc.returncode if proc.returncode is not None else -1
        statement_traces, executed_statements = _parse_coverage_traces(cov_out_file)
        return SandboxTelemetryReport(
            sandbox_id=sandbox.sandbox_id, sandbox_dir=str(sandbox.sandbox_dir), command=actual_cmd,
            exit_code=exit_code, duration_sec=round(time_mod.perf_counter() - start_time, 6),
            peak_memory_bytes=peak_memory_bytes, timed_out=timed_out, memory_exceeded=memory_exceeded,
            stdout=_truncate_utf8_bytes(stdout_bytes, DAST_MAX_OUTPUT_BYTES),
            stderr=_truncate_utf8_bytes(stderr_bytes, DAST_MAX_OUTPUT_BYTES),
            executed_statements=executed_statements, statement_traces=statement_traces,
            success=(exit_code == 0) and not timed_out and not memory_exceeded,
        )

    async def run_in_sandbox(
        self, sandbox: ShadowSandbox, command: Sequence[str], target_script_name: Optional[str] = None,
    ) -> SandboxTelemetryReport:
        """Avvia il comando nella sandbox con Job Object Win32 fail-closed e telemetria."""
        if not sandbox._is_active:
            sandbox.create()
        sys_mod, asyncio_mod, time_mod = _facade_attr("sys", sys), _facade_attr("asyncio", asyncio), _facade_attr("time", time)
        has_psutil, psutil_mod = _facade_attr("_HAS_PSUTIL", _HAS_PSUTIL), _facade_attr("psutil", psutil)
        create_job_fn, assign_job_fn = _facade_attr("_create_kill_on_close_job", _create_kill_on_close_job), _facade_attr("_assign_pid_to_job", _assign_pid_to_job)
        resume_fn, close_job_fn = _facade_attr("_resume_process_primary_thread", _resume_process_primary_thread), _facade_attr("_close_job_handle_safe", _close_job_handle_safe)
        get_rss_fn = _facade_attr("_get_process_memory_rss", _get_process_memory_rss)
        env, actual_cmd, cov_out_file = self._prepare_env_and_cmd(
            sandbox, command, target_script_name,
            _facade_attr("_strip_builder_holdouts_from_sandbox", _strip_builder_holdouts_from_sandbox),
            _facade_attr("_build_sanitized_sandbox_env", _build_sanitized_sandbox_env),
        )
        start_time, rss_state, is_win = time_mod.perf_counter(), _RSSMonitorState(), sys_mod.platform == "win32"
        detached_flags, suspended_flags = (win32_detached_flags() if is_win else 0), (win32_detached_flags(CREATE_SUSPENDED) if is_win else 0)
        devnull_in, job_ref = getattr(asyncio_mod.subprocess, "DEVNULL", subprocess.DEVNULL), [None]
        try:
            if is_win:
                proc = await _spawn_win32_job_proc(asyncio_mod, actual_cmd, sandbox.sandbox_dir, env, suspended_flags, devnull_in, job_ref, create_job_fn, assign_job_fn, resume_fn)
            else:
                proc = await asyncio_mod.create_subprocess_exec(*actual_cmd, cwd=str(sandbox.sandbox_dir), stdin=devnull_in, stdout=asyncio_mod.subprocess.PIPE, stderr=asyncio_mod.subprocess.PIPE, env=env, start_new_session=True)
            stdout_bytes, stderr_bytes, timed_out, memory_exceeded = await self._communicate_with_watchdog(proc, start_time, rss_state, asyncio_mod, time_mod, has_psutil, psutil_mod, get_rss_fn)
        finally:
            _close_job_ref_safe(job_ref, close_job_fn)
        return self._build_report(sandbox, actual_cmd, cov_out_file, proc, stdout_bytes, stderr_bytes, timed_out, memory_exceeded, start_time, rss_state, time_mod)

    def _kill_psutil_handles(self, parent: Optional[Any], children: Optional[List[Any]]) -> None:
        for p in (children or []) + [parent]:
            try:
                p.kill()
            except Exception:
                continue

    def _kill_process_tree(self, proc: Optional[asyncio.subprocess.Process] = None, parent: Optional[Any] = None, children: Optional[List[Any]] = None) -> None:
        """Termina l'intero albero dei processi partendo da taskkill /F /T."""
        sys_mod, sub_mod = _facade_attr("sys", sys), _facade_attr("subprocess", subprocess)
        has_psutil, psutil_mod = _facade_attr("_HAS_PSUTIL", _HAS_PSUTIL), _facade_attr("psutil", psutil)
        term_fallback_fn = _facade_attr("_terminate_process_tree_fallback", _terminate_process_tree_fallback)
        target_pid = proc.pid if (proc is not None and proc.pid) else getattr(parent, "pid", None)
        if sys_mod.platform == "win32" and target_pid:
            try:
                sub_mod.run(["taskkill", "/F", "/T", "/PID", str(target_pid)], stdin=getattr(sub_mod, "DEVNULL", subprocess.DEVNULL), stdout=sub_mod.DEVNULL, stderr=sub_mod.DEVNULL, creationflags=win32_detached_flags(), timeout=2.0)
            except Exception:
                term_fallback_fn(target_pid)
        if has_psutil and psutil_mod is not None and parent is not None:
            self._kill_psutil_handles(parent, children)
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                return

    def kill_process_tree(self, proc: Optional[asyncio.subprocess.Process] = None, parent: Optional[Any] = None, children: Optional[List[Any]] = None) -> bool:
        """Termina in modo idempotente l'albero dei processi gestendo gli errori di sistema."""
        try:
            self._kill_process_tree(proc=proc, parent=parent, children=children)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        return True


def _run_probes_concurrent(
    ast_fn: Any, pt_fn: Optional[Any], appsec_fn: Optional[Any],
) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]]]:
    """Esegue AST Guard, suite test e AppSec scan in parallelo quando non mockati."""
    from concurrent.futures import ThreadPoolExecutor

    workers = 1 + int(pt_fn is not None) + int(appsec_fn is not None)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        f_ast = pool.submit(ast_fn)
        f_pt = pool.submit(pt_fn) if pt_fn is not None else None
        f_ap = pool.submit(appsec_fn) if appsec_fn is not None else None
        ast_res = f_ast.result()
        pt_res = f_pt.result() if f_pt is not None else {"executed": False, "passed": True}
        ap_res = f_ap.result() if f_ap is not None else None
    return ast_res, pt_res, ap_res


def _run_probes_concurrent_bridge(
    ast_fn: Any, pt_fn: Optional[Any], appsec_fn: Optional[Any], extra_results: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    ast_res, pt_res, ap_res = _run_probes_concurrent(ast_fn, pt_fn, appsec_fn)
    if ap_res is not None and extra_results is not None:
        extra_results["appsec"] = ap_res
    return ast_res, pt_res
