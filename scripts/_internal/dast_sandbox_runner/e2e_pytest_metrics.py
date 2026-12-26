# [ROLE]: PEP 669 trace harness generator, pytest/coverage metrics, and concurrent probe runner.
"""Generator harness PEP 669, metriche pytest/coverage e bridge concorrente per DAST sandbox."""

from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.tas_ssot_io import parse_pytest_summary

from .sandbox_fs import CoverageTraceItem, _truncate_utf8_bytes
from .win32_types import DAST_MAX_OUTPUT_BYTES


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
                in_target = (
                    fpath is not None
                    and fpath.is_relative_to(sandbox_root)
                    and fpath in (target_exact, target_script)
                )
                matched = fpath.relative_to(sandbox_root).as_posix() if in_target else None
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
        cleanup_fns = (
            lambda: mon.set_events(tool_id, 0),
            lambda: mon.register_callback(tool_id, mon.events.LINE, None),
            lambda: mon.free_tool_id(tool_id),
        )
        for fn_call in cleanup_fns:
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
                valid_fn = filename and not filename.startswith("<")
                fpath = Path(filename).resolve() if valid_fn else None
            except OSError:
                continue
            in_target = (
                fpath is not None
                and fpath.is_relative_to(sandbox_root)
                and fpath in (target_exact, target_script)
            )
            if in_target:
                key = (fpath.relative_to(sandbox_root).as_posix(), int(lineno))
                counts[key] = counts.get(key, 0) + int(count)

def main():
    if len(sys.argv) < 3:
        usage = (
            "Usage: python _nk_trace_harness.py <coverage_out_json> <target_script> [args...]\\n"
        )
        sys.stderr.write(usage)
        sys.exit(1)
    cov_out_path, target_script = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    sys.argv = sys.argv[2:]
    raw_sb = os.environ.pop("_NK_TRACE_SANDBOX_ROOT", "")
    raw_tgt = os.environ.pop("_NK_TRACE_TARGET_PATH", "")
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
        mon_ok = _run_with_monitoring(
            code, global_dict, target_script, target_exact, sandbox_root, counts
        )
        if not mon_ok:
            _run_with_trace(code, global_dict, target_script, target_exact, sandbox_root, counts)
    finally:
        trace_data = [
            {"file_name": fname, "line_number": int(lineno), "execution_count": int(cnt)}
            for (fname, lineno), cnt in sorted(counts.items())
            if int(cnt) >= 1
        ]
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
    sandbox_dir: Path,
    args_seq: List[str],
    default_entry: Path,
    target_script_name: str,
    check_existing: bool,
    resolve_fn: Any,
) -> Tuple[Path, List[str]]:
    """Estrae e confina lo script di ingresso dagli argomenti del comando tracciato."""
    if not args_seq or args_seq[0].startswith("-"):
        return default_entry, args_seq
    first = args_seq[0]
    if first == target_script_name:
        return default_entry, args_seq[1:]
    if first.endswith(".py"):
        return _resolve_traced_entry_arg(sandbox_dir, first, resolve_fn), args_seq[1:]
    if (
        check_existing
        and (cand := _try_resolve_existing_entry(sandbox_dir, first, resolve_fn)) is not None
    ):
        return cand, args_seq[1:]
    return default_entry, args_seq


def _extract_re_int(pattern: str, text: str) -> int:
    """Estrae un contatore intero da pattern regex o restituisce 0."""
    m = re.search(pattern, text)
    return int(m.group(1)) if m else 0


def _count_dot_progress(pt_combined: str) -> int:
    """Conta i test superati espressi con progresso compatto a punti pytest."""
    return sum(
        m.group(1).count(".")
        for m in re.finditer(
            r"^([.sxXFE]+)\s+\[\s*\d+%\]", pt_combined.replace("\r\n", "\n"), flags=re.MULTILINE
        )
    )


def _extract_non_pass_counts(
    source: Union[str, Dict[str, Any]], returncode: int
) -> Tuple[int, int, int]:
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
    raw_stmt = _cov_pct_from_totals(
        totals, "percent_statements_covered", "covered_lines", "num_statements"
    )
    raw_branch = _cov_pct_from_totals(
        totals, "percent_branches_covered", "covered_branches", "num_branches"
    )
    raw_comb = totals.get("percent_covered")
    return {
        "statement_coverage_pct": round(raw_stmt, 2),
        "true_branch_coverage_pct": round(raw_branch, 2),
        "combined_coverage_pct": round(float(raw_branch if raw_comb is None else raw_comb), 2),
    }


def _build_pytest_metrics(
    returncode: int,
    raw_out: str,
    raw_err: str,
    duration: float,
    *,
    max_allowed_deselected: int = 0,
    cov_json_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Estrae conteggi pytest tramite parse_pytest_summary ed applica gate anti-gaming."""
    parsed = parse_pytest_summary(raw_out, raw_err)
    pt_passed_cnt = (
        0
        if (returncode != 0 and parsed.get("source") == "dot_progress")
        else int(parsed.get("passed", 0))
    )
    pt_skipped_cnt, pt_deselected_cnt, pt_failed_cnt = _extract_non_pass_counts(parsed, returncode)
    pt_total_cnt = pt_passed_cnt + pt_failed_cnt + pt_skipped_cnt + pt_deselected_cnt
    no_tests, allowed_desel = (
        (returncode == 5 or pt_total_cnt == 0),
        max(0, int(max_allowed_deselected)),
    )
    pt_passed = (
        returncode == 0
        and not no_tests
        and pt_skipped_cnt == 0
        and pt_deselected_cnt <= allowed_desel
        and pt_passed_cnt > 0
    )
    res: Dict[str, Any] = {
        "executed": True,
        "passed": pt_passed,
        "exit_code": returncode,
        "no_tests_collected": no_tests,
        "tests_passed": pt_passed_cnt,
        "tests_failed": pt_failed_cnt,
        "tests_skipped": pt_skipped_cnt,
        "tests_deselected": pt_deselected_cnt,
        "tests_total": pt_total_cnt,
        "duration_s": round(duration, 3),
        "stdout": _truncate_utf8_bytes(raw_out, DAST_MAX_OUTPUT_BYTES),
        "stderr": _truncate_utf8_bytes(raw_err, DAST_MAX_OUTPUT_BYTES),
    }
    res.update(_read_dast_cov_totals(cov_json_path))
    if no_tests:
        res["error"] = "Pytest exit code 5: nessun test raccolto (anti-gaming gate)"
    return res


def _build_parallel_pytest_metrics(
    par: Dict[str, Any],
    junit_p: Path,
    *,
    max_allowed_deselected: int = 0,
    cov_json_path: Optional[Path] = None,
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
    pt_passed = (
        rc == 0
        and not timed_out
        and not no_tests
        and skipped == 0
        and deselected <= max(0, int(max_allowed_deselected))
        and passed > 0
    )
    res: Dict[str, Any] = {
        "executed": True,
        "passed": pt_passed,
        "exit_code": rc,
        "no_tests_collected": no_tests,
        "tests_passed": passed,
        "tests_failed": failed,
        "tests_skipped": skipped,
        "tests_deselected": deselected,
        "tests_total": total,
        "duration_s": round(float(par.get("duration_s", 0.0) or 0.0), 3),
        "stdout": _truncate_utf8_bytes(log_txt, DAST_MAX_OUTPUT_BYTES),
        "stderr": "",
        "workers_used": int(par.get("workers_used", 0) or 0),
    }
    res.update(_read_dast_cov_totals(cov_json_path))
    if timed_out:
        res["error"] = f"Pytest parallelo timeout dopo {par.get('duration_s', '')}s"
    elif no_tests:
        res["error"] = "Pytest exit code 5: nessun test raccolto (anti-gaming gate)"
    return res


def _expected_builder_holdout_deselections(
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None
) -> int:
    """Restituisce 1 solo quando il profilo builder esclude il golden set evals (DYN-03)."""
    return (
        1
        if (norm_prof == "builder" and stripped_holdouts and "tests/evals" in stripped_holdouts)
        else 0
    )


def _build_sandbox_pytest_args(
    norm_prof: str = "builder", stripped_holdouts: Optional[Sequence[str]] = None
) -> Tuple[str, ...]:
    """Costruisce gli argomenti pytest sandbox gestendo DYN-03 per profilo builder."""
    args = ["-q", "--tb=short", "--import-mode=importlib"]
    if _expected_builder_holdout_deselections(
        norm_prof=norm_prof, stripped_holdouts=stripped_holdouts
    ):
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
            trace_item = CoverageTraceItem(
                file_name=item["file_name"],
                line_number=item["line_number"],
                execution_count=item["execution_count"],
            )
            statement_traces.append(trace_item)
            executed_statements.append(trace_item.statement_id)
        return sorted(statement_traces, key=lambda x: (x.file_name, x.line_number)), sorted(
            set(executed_statements)
        )
    except Exception:
        return [], []


def _resolve_sandbox_pythonpath(
    sandbox_dir: Path, existing_pypath: str, is_builder_profile: bool
) -> str:
    """
    Costruisce PYTHONPATH includendo la radice sandbox e preservando solo path confinati in builder.
    """
    sandbox_path_str = str(sandbox_dir)
    if not is_builder_profile:
        return (
            f"{sandbox_path_str}{os.pathsep}{existing_pypath}"
            if existing_pypath
            else sandbox_path_str
        )
    sb_resolved, confined_parts = sandbox_dir.resolve(), [sandbox_path_str]
    for raw_part in existing_pypath.split(os.pathsep):
        if not (part := raw_part.strip()):
            continue
        try:
            p_res = Path(part).resolve()
        except OSError:
            continue
        if (p_res == sb_resolved or p_res.is_relative_to(sb_resolved)) and str(
            p_res
        ) not in confined_parts:
            confined_parts.append(str(p_res))
    return os.pathsep.join(confined_parts)


def _run_probes_concurrent(
    ast_fn: Any,
    pt_fn: Optional[Any],
    appsec_fn: Optional[Any],
) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]]]:
    """Esegue AST Guard, suite test e AppSec scan in parallelo quando non mockati."""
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
    ast_fn: Any,
    pt_fn: Optional[Any],
    appsec_fn: Optional[Any],
    extra_results: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    ast_res, pt_res, ap_res = _run_probes_concurrent(ast_fn, pt_fn, appsec_fn)
    if ap_res is not None and extra_results is not None:
        extra_results["appsec"] = ap_res
    return ast_res, pt_res


__all__ = [
    "_build_parallel_pytest_metrics",
    "_build_pytest_metrics",
    "_build_sandbox_pytest_args",
    "_count_dot_progress",
    "_cov_pct_from_totals",
    "_expected_builder_holdout_deselections",
    "_extract_non_pass_counts",
    "_extract_re_int",
    "_extract_traced_entry_and_args",
    "_generate_trace_harness_script",
    "_parse_coverage_traces",
    "_read_dast_cov_totals",
    "_resolve_sandbox_pythonpath",
    "_resolve_traced_entry_arg",
    "_run_probes_concurrent",
    "_run_probes_concurrent_bridge",
    "_try_resolve_existing_entry",
]
