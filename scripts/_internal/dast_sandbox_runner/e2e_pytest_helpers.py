"""Helper esecuzione pytest isolata e parsing metriche per ShadowSandbox E2E."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple, Union

from _internal.nk_common.isolated_test_runner import _kill_detached_tree, win32_detached_flags
from _internal.nk_common.pytest_parallel import run_parallel_pytest_shards, should_use_parallel_shards
from _internal.nk_common.tas_ssot_io import parse_pytest_summary

from .constants import DAST_MAX_OUTPUT_BYTES
from .process_runner import _run_job_isolated_subprocess
from .sandbox_fs import _truncate_utf8_bytes
from .staging_overlay import cleanup_nvme_staging_snapshot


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
        skipped = _extract_re_int(r"(\d+)\s+skipped", source) + _extract_re_int(r"(\d+)\s+xfailed", source)
        deselected = _extract_re_int(r"(\d+)\s+deselected", source)
        failed = _extract_re_int(r"(\d+)\s+failed", source) + _extract_re_int(r"(\d+)\s+errors?", source)
    if returncode != 0 and failed == 0:
        failed = 1
    return skipped, deselected, failed


def _build_pytest_metrics(
    returncode: int, raw_out: str, raw_err: str, duration: float, *, max_allowed_deselected: int = 0,
) -> Dict[str, Any]:
    """Estrae conteggi pytest ed applica gate anti-gaming su zero test, skip o deselected."""
    pt_combined = f"{raw_out}\n{raw_err}"
    pt_passed_cnt = _extract_re_int(r"(\d+)\s+passed", pt_combined)
    if pt_passed_cnt == 0 and returncode == 0:
        pt_passed_cnt = _count_dot_progress(pt_combined)
    pt_skipped_cnt, pt_deselected_cnt, pt_failed_cnt = _extract_non_pass_counts(pt_combined, returncode)
    pt_total_cnt = pt_passed_cnt + pt_failed_cnt + pt_skipped_cnt + pt_deselected_cnt
    no_tests = returncode == 5 or pt_total_cnt == 0
    allowed_desel = max(0, int(max_allowed_deselected))
    pt_passed = returncode == 0 and not no_tests and pt_skipped_cnt == 0 and pt_deselected_cnt <= allowed_desel and pt_passed_cnt > 0
    res: Dict[str, Any] = {
        "executed": True, "passed": pt_passed, "exit_code": returncode, "no_tests_collected": no_tests,
        "tests_passed": pt_passed_cnt, "tests_failed": pt_failed_cnt, "tests_skipped": pt_skipped_cnt,
        "tests_deselected": pt_deselected_cnt, "tests_total": pt_total_cnt, "duration_s": round(duration, 3),
        "stdout": _truncate_utf8_bytes(raw_out, DAST_MAX_OUTPUT_BYTES),
        "stderr": _truncate_utf8_bytes(raw_err, DAST_MAX_OUTPUT_BYTES),
    }
    if no_tests:
        res["error"] = "Pytest exit code 5: nessun test raccolto (anti-gaming gate)"
    return res


def _build_parallel_pytest_metrics(
    par: Dict[str, Any], junit_p: Path, *, max_allowed_deselected: int = 0,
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
    allowed_desel = max(0, int(max_allowed_deselected))
    pt_passed = rc == 0 and not timed_out and not no_tests and skipped == 0 and deselected <= allowed_desel and passed > 0
    res: Dict[str, Any] = {
        "executed": True, "passed": pt_passed, "exit_code": rc, "no_tests_collected": no_tests,
        "tests_passed": passed, "tests_failed": failed, "tests_skipped": skipped,
        "tests_deselected": deselected, "tests_total": total,
        "duration_s": round(float(par.get("duration_s", 0.0) or 0.0), 3),
        "stdout": _truncate_utf8_bytes(log_txt, DAST_MAX_OUTPUT_BYTES), "stderr": "",
        "workers_used": int(par.get("workers_used", 0) or 0),
    }
    if timed_out:
        res["error"] = f"Pytest parallelo timeout dopo {par.get('duration_s', '')}s"
    elif no_tests:
        res["error"] = "Pytest exit code 5: nessun test raccolto (anti-gaming gate)"
    return res


def _expected_builder_holdout_deselections(
    norm_prof: str = "builder",
    stripped_holdouts: Optional[Sequence[str]] = None,
) -> int:
    """Restituisce 1 solo quando il profilo builder esclude il golden set evals (DYN-03)."""
    return 1 if (norm_prof == "builder" and stripped_holdouts and "tests/evals" in stripped_holdouts) else 0


def _build_sandbox_pytest_args(
    norm_prof: str = "builder",
    stripped_holdouts: Optional[Sequence[str]] = None,
) -> Tuple[str, ...]:
    """Costruisce gli argomenti pytest sandbox gestendo DYN-03 per profilo builder."""
    args = ["-q", "--tb=short", "--import-mode=importlib"]
    if _expected_builder_holdout_deselections(norm_prof=norm_prof, stripped_holdouts=stripped_holdouts):
        args.extend(["-k", "not test_skill_evals_golden_set"])
    return tuple(args)


def _exec_sandbox_pytest_inner(
    sb_dir: Path, basetemp: Path, env: Dict[str, str], timeout_sec: float,
    run_sub_fn: Any, sys_mod: Any, time_mod: Any, repo_name: Optional[str],
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Esegue pytest parallelo (se eleggibile) o single-process dentro basetemp isolato."""
    extra_args = _build_sandbox_pytest_args(norm_prof=norm_prof, stripped_holdouts=stripped_holdouts)
    max_desel = _expected_builder_holdout_deselections(norm_prof=norm_prof, stripped_holdouts=stripped_holdouts)
    if (
        run_sub_fn is _run_job_isolated_subprocess
        and os.environ.get("NK_DAST_PARALLEL_PYTEST", "1").strip() != "0"
        and (par_files := should_use_parallel_shards(["tests"], extra_args, sb_dir, env))
    ):
        junit_p = basetemp / "junit.xml"
        par = run_parallel_pytest_shards(
            mirror_dir=sb_dir, mirror_root=basetemp, test_files=par_files, base_env=env,
            extra_args=extra_args, timeout_sec=timeout_sec, coverage=False,
            junit_xml_path=junit_p, log_file=basetemp / "dast_pytest.log",
            kill_tree_fn=_kill_detached_tree, detached_flags=win32_detached_flags(), repo_key=repo_name,
        )
        return _build_parallel_pytest_metrics(par, junit_p, max_allowed_deselected=max_desel)
    pt_t0 = time_mod.perf_counter()
    pt_cmd = [
        sys_mod.executable, "-B", "-m", "pytest", "tests",
        "-p", "no:cacheprovider", f"--basetemp={basetemp.as_posix()}", *extra_args,
    ]
    proc_pt = run_sub_fn(pt_cmd, cwd=sb_dir, env=env, timeout_sec=timeout_sec)
    return _build_pytest_metrics(
        proc_pt.returncode, proc_pt.stdout or "", proc_pt.stderr or "",
        time_mod.perf_counter() - pt_t0, max_allowed_deselected=max_desel,
    )


def _run_pytest_on_sandbox(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float,
    run_sub_fn: Any, sys_mod: Any, time_mod: Any, repo_name: Optional[str] = None,
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Esegue pytest isolato nella sandbox con basetemp dedicato e gate fail-closed."""
    if not (sb_dir / "tests").is_dir():
        return {"executed": True, "passed": False, "exit_code": 5, "no_tests_collected": True, "error": "Cartella tests mancante o rimossa (exit code 5)", "stdout": "", "stderr": ""}
    basetemp = Path(tempfile.mkdtemp(prefix="nk_dast_pt_"))
    try:
        return _exec_sandbox_pytest_inner(
            sb_dir, basetemp, env, timeout_sec, run_sub_fn, sys_mod, time_mod,
            repo_name, norm_prof=norm_prof, stripped_holdouts=stripped_holdouts,
        )
    except Exception as exc:
        err_str = str(exc)
        return {"executed": True, "passed": False, "exit_code": -1, "error": err_str, "stdout": "", "stderr": _truncate_utf8_bytes(err_str, DAST_MAX_OUTPUT_BYTES)}
    finally:
        cleanup_nvme_staging_snapshot(basetemp)
