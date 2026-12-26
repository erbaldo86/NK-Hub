# [ROLE]: SBFLPytestBridge NVMe pytest runner, traceback parser, SBFL localizer, and CLI.
"""SBFLPytestBridge per esecuzione pytest su NVMe, parser traceback, localizzazione SBFL e CLI
unificata SSOT.
"""

from __future__ import annotations

import importlib
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.sbfl_pytest_bridge import (
    CoverageRecord,
    OchiaiBridgeLocation,
    PytestRunSummary,
    SBFLScore,
    SpectrumCounts,  # noqa: F401
    _ensure_staging_pkg,
    _extract_summary_count,
    _path_suffix_matches,
    build_fallback_coverage_records,  # noqa: F401
    build_hybrid_fl_slices,
    compute_ochiai,
    matches_rel_hint,  # noqa: F401
    normalize_rel_hint,
    split_stmt,
    tri_pass_voting_filter,  # noqa: F401
)

_ensure_staging_pkg(Path(__file__).resolve().parent)

from _internal.nk_common.isolated_test_runner import (
    is_temp_workspace,
    mirror_workspace_to_nvme,  # noqa: F401
    safe_rmtree,
)  # noqa: E402
from _internal.nk_common.paths import (  # noqa: E402
    reconfigure_streams,
    resolve_staging_dir,  # noqa: F401
    validate_lane_id,  # noqa: F401
)
from _internal.sbfl_pytest_bridge.bridge_helpers import (  # noqa: E402, F401
    _PYTEST_CMD_RE,
    _QUIET_FLAG_RE,
    _VERBOSE_FLAG_RE,
    _append_pytest_iso_flags,
    _build_cli_parser,
    _collect_passed_lines_trace_fallback,
    _compute_matrix_payload,
    _count_retained_errors,
    _create_nvme_mirror,
    _emit_bridge_result,
    _emit_hybrid_bridge_result,
    _emit_hybrid_matrix_cli,
    _init_sbfl_scope,
    _instantiate_sbfl_bridge,
    _is_pytest_command,
    _is_sbfl_facade_mod,
    _normalize_mirror_output,
    _replace_path_variants,
    _resolve_bridge_facade_attr,
    _resolve_hybrid_slices_from_bridge,
    _resolve_nvme_staging_arg,
    _rewrite_cmd_for_mirror,
    _run_matrix_cli,
    _split_tokens_keep_quotes,
    _strip_quiet_and_add_verbose,
)
from _internal.sbfl_pytest_bridge.matrix_engine import (  # noqa: E402
    CoverageMatrix,  # noqa: F401
    SBFLEngine,
    _classify_pytest_line,
    _extract_error_header,
    _format_hint_filename,  # noqa: F401
    _is_frame_boundary,
    _run_plugin_pass_cov,  # noqa: F401
    collect_coverage_records_batched,
    collect_passed_lines_batched,
    rank_bridge_coverage,
)

try:
    from platform_runner import safe_subprocess_run
except ImportError:
    from scripts.platform_runner import safe_subprocess_run

_TRACEBACK_FILE_RE = re.compile(
    r'(?:^(?:\s*(?:FAILED|ERROR|at)\s+)*|(?<=["\'\s]))'
    r"(?!(?:FAILED|ERROR|at)\s)"
    r"((?:[A-Za-z]:[\\/])?[A-Za-z0-9_.\-\\/]+(?: [A-Za-z0-9_.\-\\/]+)*\.py):(\d+):"
)


def _match_hinted_line_count(
    passed_line_counts: Dict[Tuple[str, int], int],
    norm_full: str,
    norm_base: str,
    has_sep: bool,
    target_line: int,
) -> int:
    qualified_cnt, base_match = 0, 0
    for (k_path, k_line), cnt in passed_line_counts.items():
        if k_line != target_line:
            continue
        k_norm = k_path.replace("\\", "/").lower()
        if k_norm == norm_full:
            return cnt
        if "/" in k_norm and has_sep and _path_suffix_matches(k_norm, norm_full):
            qualified_cnt = max(qualified_cnt, cnt)
        elif Path(k_norm).name == norm_base and ("/" not in k_norm or not has_sep):
            base_match = max(base_match, cnt)
    return qualified_cnt if qualified_cnt > 0 else base_match


def _lookup_passed_line_count(
    passed_line_counts: Dict[Tuple[str, int], int], target_file: str, target_line: int
) -> int:
    """Cerca il conteggio n_ep privilegiando relpath esatto prima del fallback basename."""
    if (exact := passed_line_counts.get((target_file, target_line))) is not None:
        return exact
    norm_full = target_file.replace("\\", "/").lower()
    matched = _match_hinted_line_count(
        passed_line_counts, norm_full, Path(target_file).name.lower(), "/" in norm_full, target_line
    )
    return (
        matched if matched > 0 else passed_line_counts.get((Path(target_file).name, target_line), 0)
    )


def _matches_target_hint(fpath: str, norm_hint: Optional[str]) -> bool:
    """Confronta il filename del traceback con norm_hint in modo relpath-aware su Windows."""
    if norm_hint:
        return matches_rel_hint(fpath, norm_hint)
    low = Path(fpath).name.lower()
    return low != "conftest.py" and "test_" not in low and not low.endswith("_test.py")


def _parse_traceback_diagnostics(
    lines: Sequence[str],
    norm_hint: Optional[str],
) -> Tuple[str, str, List[Tuple[str, int]], Dict[Tuple[str, int], int], Dict[Tuple[str, int], str]]:
    """Estrae errore, frequenza frame e codice '>' associato per singolo frame."""
    error_type, error_msg = _extract_error_header(lines)
    frame_counts, last_seen, frame_code_map = {}, {}, {}
    pending_code, last_frame = "", None
    for idx, raw_line in enumerate(lines):
        line_str = raw_line.strip()
        if _is_frame_boundary(line_str):
            pending_code, last_frame = "", None
            continue
        if line_str.startswith(">"):
            code_txt = line_str.lstrip("> ").strip()
            if last_frame is not None and last_frame not in frame_code_map:
                frame_code_map[last_frame] = code_txt
            else:
                pending_code = code_txt
            continue
        if not (match := _TRACEBACK_FILE_RE.search(line_str)):
            continue
        fkey = (match.group(1).strip().replace("\\", "/"), int(match.group(2)))
        if pending_code and fkey not in frame_code_map:
            frame_code_map[fkey] = pending_code
        pending_code, last_frame = "", fkey
        if _matches_target_hint(fkey[0], norm_hint):
            frame_counts[fkey] = frame_counts.get(fkey, 0) + 1
            last_seen[fkey] = idx
    ordered = sorted(
        frame_counts.keys(), key=lambda k: (frame_counts[k], last_seen[k]), reverse=True
    )
    return error_type, error_msg, ordered, frame_counts, frame_code_map


def _frame_code_matches(
    fpath: str, norm_t: str, norm_base: str, has_sep: bool
) -> Tuple[bool, bool]:
    norm_f = fpath.replace("\\", "/").lower()
    return (norm_f == norm_t or (has_sep and _path_suffix_matches(norm_f, norm_t))), (
        (not has_sep) and (Path(norm_f).name == norm_base)
    )


def _lookup_frame_code(
    frame_code_map: Dict[Tuple[str, int], str], target_file: str, target_line: int
) -> str:
    """Cerca il sorgente '>' del frame privilegiando match relpath rispetto al basename."""
    if exact := frame_code_map.get((target_file, target_line)):
        return exact
    norm_t = target_file.replace("\\", "/").lower()
    has_sep, norm_base, base_fallback = ("/" in norm_t), Path(norm_t).name.lower(), ""
    for (fpath, lno), code_txt in frame_code_map.items():
        if lno != target_line or not code_txt:
            continue
        is_exact, is_base = _frame_code_matches(fpath, norm_t, norm_base, has_sep)
        if is_exact:
            return code_txt
        base_fallback = base_fallback or (code_txt if is_base else "")
    return base_fallback


def _read_source_line(
    mirror_dir: Optional[Path], cwd: Path, target_file: str, target_line: int
) -> str:
    """Legge la riga target da disco come fallback quando assente nel frame '>'."""
    base_dir = mirror_dir or cwd
    for cand in (base_dir / target_file, cwd / target_file, Path(target_file)):
        try:
            if cand.exists() and cand.is_file():
                flines = cand.read_text(encoding="utf-8-sig").splitlines()
                if 1 <= target_line <= len(flines):
                    return flines[target_line - 1].strip()
        except OSError:
            continue
    return ""


def _resolve_safe_subprocess_run() -> Any:
    return _resolve_bridge_facade_attr("safe_subprocess_run", safe_subprocess_run)


class SBFLPytestBridge:
    """Ponte che coordina esecuzione pytest su NVMe, CoverageMatrix e SBFLEngine."""

    compute_ochiai = staticmethod(compute_ochiai)
    TRACEBACK_FILE_RE = _TRACEBACK_FILE_RE

    def __init__(
        self,
        cwd: Optional[Path] = None,
        *,
        stage_dir: Optional[Path] = None,
        lane_id: Optional[str] = None,
    ):
        reconfigure_streams()
        self.cwd = Path(cwd).resolve() if cwd else Path.cwd()
        self.lane_id, self.stage_dir = _init_sbfl_scope(stage_dir, lane_id)
        self._active_mirror_dir: Optional[Path] = None
        self.last_ranked_scores: List[SBFLScore] = []
        self.last_diagnostic_payload: Optional[Any] = None
        self.last_hybrid_slices, self.last_flaky_test_ids, self.last_flaky_filtered_count = (
            [],
            [],
            0,
        )

    def parse_pytest_output(
        self, stdout: str, stderr: str, exit_code: int, duration_sec: float = 0.0
    ) -> PytestRunSummary:
        passed_tests, failed_tests, skipped_tests, xfailed_tests, error_tests = [], [], [], [], []
        for line in stdout.splitlines():
            _classify_pytest_line(
                line.strip(),
                passed_tests,
                failed_tests,
                skipped_tests=skipped_tests,
                xfailed_tests=xfailed_tests,
                error_tests=error_tests,
            )
        failed_cnt, passed_cnt = len(failed_tests), len(passed_tests)
        if failed_cnt == 0 and passed_cnt == 0:
            passed_cnt = _extract_summary_count(stdout, "passed") + _extract_summary_count(
                stdout, "xpassed"
            )
            failed_cnt = _extract_summary_count(stdout, "failed")
        skipped_cnt = len(skipped_tests) or _extract_summary_count(stdout, "skipped")
        xfailed_cnt = len(xfailed_tests) or _extract_summary_count(stdout, "xfailed")
        err_cnt = max(len(error_tests), _extract_summary_count(stdout, "errors?"))
        if err_cnt == 0 and exit_code != 0 and failed_cnt == 0:
            err_cnt = 1
        return PytestRunSummary(
            total_tests=failed_cnt + passed_cnt + skipped_cnt + xfailed_cnt,
            passed_count=passed_cnt,
            failed_count=failed_cnt,
            error_count=err_cnt,
            skipped_count=skipped_cnt,
            xfailed_count=xfailed_cnt,
            exit_code=exit_code,
            duration_sec=duration_sec,
            failed_test_names=failed_tests,
            passed_test_names=passed_tests,
            raw_stdout=stdout,
            raw_stderr=stderr,
        )

    def collect_passed_line_counts(
        self,
        passed_test_names: Sequence[str],
        target_file_hint: Optional[str] = None,
        timeout_sec: float = 30.0,
    ) -> Dict[Tuple[str, int], int]:
        if not passed_test_names:
            return {}
        run_fn = _resolve_safe_subprocess_run()
        exec_root = self._active_mirror_dir or self.cwd
        own_mirror_root: Optional[Path] = None
        if (
            self._active_mirror_dir is None
            and run_fn is safe_subprocess_run
            and not is_temp_workspace(exec_root)
        ):
            exec_root, _ = _create_nvme_mirror(
                self.cwd, stage_dir=self.stage_dir, lane_id=self.lane_id
            )
            own_mirror_root = exec_root.parent
        norm_hint = normalize_rel_hint(target_file_hint)
        try:
            if (
                run_fn is safe_subprocess_run
                and (
                    batched := collect_passed_lines_batched(
                        passed_test_names,
                        exec_root,
                        run_fn,
                        target_file_hint=norm_hint,
                        timeout_sec=timeout_sec,
                    )
                )
                is not None
            ):
                return batched
            return _collect_passed_lines_trace_fallback(
                passed_test_names, exec_root, self.cwd, run_fn, norm_hint, timeout_sec
            )
        finally:
            if own_mirror_root is not None:
                safe_rmtree(own_mirror_root)

    def _collect_run_coverage(
        self,
        exec_cwd: Path,
        run_fn: Any,
        summary: PytestRunSummary,
        target_file_hint: Optional[str],
        timeout_sec: float,
    ) -> Tuple[Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]]:
        all_tests = list(summary.passed_test_names) + list(summary.failed_test_names)
        if run_fn is safe_subprocess_run and all_tests:
            return collect_coverage_records_batched(
                all_tests,
                exec_cwd,
                run_fn,
                target_file_hint=normalize_rel_hint(target_file_hint),
                timeout_sec=timeout_sec,
            )
        if summary.passed_test_names:
            return self.collect_passed_line_counts(
                summary.passed_test_names,
                target_file_hint=target_file_hint,
                timeout_sec=min(timeout_sec, 30.0),
            ), None
        return None, None

    def extract_failure_location(
        self,
        summary: PytestRunSummary,
        target_file_hint: Optional[str] = None,
        passed_line_counts: Optional[Dict[Tuple[str, int], int]] = None,
        coverage_records: Optional[Sequence[CoverageRecord]] = None,
        *,
        flaky_filtered_count: int = 0,
    ) -> Optional[OchiaiBridgeLocation]:
        if summary.exit_code == 0:
            return None
        lines, norm_hint = (
            (summary.raw_stdout + "\n" + summary.raw_stderr).splitlines(),
            normalize_rel_hint(target_file_hint),
        )
        error_type, error_msg, ordered_locs, frame_counts, frame_code_map = (
            _parse_traceback_diagnostics(lines, norm_hint)
        )
        roots = [self._active_mirror_dir, self.cwd]
        top_score: Optional[SBFLScore] = None
        if coverage_records:
            best, ranked, payload = rank_bridge_coverage(
                coverage_records,
                norm_hint=norm_hint,
                preferred_locations=ordered_locs,
                search_roots=roots,
            )
            if best is not None and best.spectrum.n_ef > 0:
                top_score, self.last_ranked_scores, self.last_diagnostic_payload = (
                    best,
                    ranked,
                    payload,
                )
        if top_score is not None:
            target_file, target_line = split_stmt(top_score.statement)
        else:
            target_file, target_line = (
                ordered_locs[0]
                if ordered_locs
                else (str(target_file_hint) if target_file_hint else "unknown.py", 1)
            )
            total_failed = max(1, summary.failed_count)
            cnt = frame_counts.get((target_file, target_line), 0)
            n_ef = total_failed if cnt == 0 else min(total_failed, cnt)
            n_ep = (
                _lookup_passed_line_count(passed_line_counts, target_file, target_line)
                if passed_line_counts is not None
                else 0
            )
            fb_recs = build_fallback_coverage_records(
                f"{target_file}:{target_line}", total_failed, n_ef, summary.passed_count, n_ep
            )
            top_score, self.last_ranked_scores, self.last_diagnostic_payload = rank_bridge_coverage(
                fb_recs,
                norm_hint=normalize_rel_hint(target_file),
                preferred_locations=ordered_locs,
                search_roots=roots,
            )
        if flaky_filtered_count > 0 and self.last_ranked_scores:
            self.last_diagnostic_payload = SBFLEngine().generate_diagnostic_payload(
                self.last_ranked_scores, flaky_filtered_count=flaky_filtered_count
            )
        failing_code = _lookup_frame_code(
            frame_code_map, target_file, target_line
        ) or _read_source_line(self._active_mirror_dir, self.cwd, target_file, target_line)
        spec = top_score.spectrum  # type: ignore[union-attr]
        return OchiaiBridgeLocation(
            file_path=target_file,
            line_number=target_line,
            suspiciousness=min(1.0, top_score.ochiai),  # type: ignore[union-attr]
            error_type=error_type,
            error_message=error_msg,
            failing_line_content=failing_code,
            total_failed_tests=spec.total_failed,
            n_ef=spec.n_ef,
            n_ep=spec.n_ep,
            n_nf=spec.n_nf,
            n_np=spec.n_np,
            tarantula=top_score.tarantula,
            dstar=top_score.dstar,  # type: ignore[union-attr]
        )

    def _capture_hybrid_slices_if_needed(
        self, loc: Optional[OchiaiBridgeLocation], mirror_dir: Optional[Path]
    ) -> None:
        cands = [
            (*split_stmt(item.statement), float(item.ochiai))
            for item in self.last_ranked_scores[:3]
        ]
        if not cands and loc is not None:
            cands = [(str(loc.file_path), int(loc.line_number), float(loc.suspiciousness))]
        if cands:
            self.last_hybrid_slices = build_hybrid_fl_slices(
                cands, [mirror_dir, self.cwd], max_blocks=3, max_tokens=80
            )

    def _run_single_bridge_pass(
        self,
        effective_cmd: Sequence[str] | str,
        exec_cwd: Path,
        run_env: Dict[str, str],
        run_fn: Any,
        mirror_dir: Optional[Path],
        timeout_sec: float,
    ) -> PytestRunSummary:
        t0 = time.perf_counter()
        rc, stdout, stderr = run_fn(
            cmd=effective_cmd, cwd=str(exec_cwd), timeout=timeout_sec, env=run_env
        )
        if mirror_dir is not None:
            stdout, stderr = (
                _normalize_mirror_output(stdout, mirror_dir),
                _normalize_mirror_output(stderr, mirror_dir),
            )
        return self.parse_pytest_output(stdout, stderr, rc, time.perf_counter() - t0)

    def _synthesize_pass_records(
        self, summary: PytestRunSummary, target_file_hint: Optional[str]
    ) -> List[CoverageRecord]:
        _, _, ordered, _, _ = _parse_traceback_diagnostics(
            (summary.raw_stdout + "\n" + summary.raw_stderr).splitlines(),
            normalize_rel_hint(target_file_hint),
        )
        f_stmt = (
            f"{ordered[0][0]}:{ordered[0][1]}"
            if ordered
            else f"{target_file_hint or 'unknown.py'}:1"
        )
        return [
            CoverageRecord(test_id=t, passed=True, executed_statements=[])
            for t in summary.passed_test_names
        ] + [
            CoverageRecord(test_id=t, passed=False, executed_statements=[f_stmt])
            for t in summary.failed_test_names
        ]

    def _run_tri_pass_diagnosis(
        self,
        effective_cmd: Sequence[str] | str,
        exec_cwd: Path,
        run_env: Dict[str, str],
        run_fn: Any,
        mirror_dir: Optional[Path],
        timeout_sec: float,
        target_file_hint: Optional[str],
        collect_pass_coverage: bool,
        has_cov_flag: bool,
    ) -> Tuple[
        PytestRunSummary, Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]
    ]:
        pass_runs, last_summary, eff_counts = [], None, None
        for _ in range(3):
            last_summary = self._run_single_bridge_pass(
                effective_cmd, exec_cwd, run_env, run_fn, mirror_dir, timeout_sec
            )
            p_recs = None
            if collect_pass_coverage and not has_cov_flag and last_summary.exit_code != 0:
                eff_counts, p_recs = self._collect_run_coverage(
                    exec_cwd, run_fn, last_summary, target_file_hint, min(timeout_sec, 30.0)
                )
            pass_runs.append(
                p_recs if p_recs else self._synthesize_pass_records(last_summary, target_file_hint)
            )
        tri_res = tri_pass_voting_filter(pass_runs)
        self.last_flaky_test_ids, self.last_flaky_filtered_count = (
            list(tri_res.flaky_test_ids),
            len(tri_res.flaky_test_ids),
        )
        flaky_set = set(tri_res.flaky_test_ids)
        ret_fail = [t for t in last_summary.failed_test_names if t not in flaky_set]  # type: ignore[union-attr]
        ret_pass = [t for t in last_summary.passed_test_names if t not in flaky_set]  # type: ignore[union-attr]
        eff_err = _count_retained_errors(last_summary, flaky_set, ret_fail)  # type: ignore[arg-type]
        eff_rc = 0 if (not ret_fail and eff_err == 0) else last_summary.exit_code  # type: ignore[union-attr]
        return (
            last_summary.model_copy(
                update={
                    "failed_test_names": ret_fail,
                    "passed_test_names": ret_pass,
                    "failed_count": len(ret_fail),
                    "passed_count": len(ret_pass),
                    "error_count": eff_err,
                    "exit_code": eff_rc,
                }
            ),
            eff_counts,
            tri_res.retained_records,
        )  # type: ignore[union-attr]

    def run_and_diagnose(
        self,
        test_cmd: Sequence[str] | str,
        target_file_hint: Optional[str] = None,
        timeout_sec: float = 60.0,
        passed_line_counts: Optional[Dict[Tuple[str, int], int]] = None,
        collect_pass_coverage: bool = True,
        *,
        tri_pass: bool = False,
        run_sub_fn: Any = None,
    ) -> Tuple[PytestRunSummary, Optional[OchiaiBridgeLocation]]:
        self.last_ranked_scores, self.last_diagnostic_payload, self.last_hybrid_slices = (
            [],
            None,
            [],
        )
        self.last_flaky_test_ids, self.last_flaky_filtered_count = [], 0
        cmd_str = (
            test_cmd if isinstance(test_cmd, str) else " ".join(str(part) for part in test_cmd)
        )
        has_cov_flag, is_pytest = ("--cov" in cmd_str), _is_pytest_command(cmd_str)
        effective_cmd: Sequence[str] | str = (
            _strip_quiet_and_add_verbose(test_cmd)
            if (collect_pass_coverage and is_pytest)
            else test_cmd
        )
        run_fn = run_sub_fn or _resolve_safe_subprocess_run()
        mirror_dir, mirror_root, temp_bt = None, None, None
        try:
            if is_pytest and run_fn is safe_subprocess_run and not is_temp_workspace(self.cwd):
                mirror_dir, bt_dir = _create_nvme_mirror(
                    self.cwd, stage_dir=self.stage_dir, lane_id=self.lane_id
                )
                mirror_root, exec_cwd, run_env, self._active_mirror_dir = (
                    mirror_dir.parent,
                    mirror_dir,
                    {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(mirror_dir)},
                    mirror_dir,
                )
                effective_cmd = _append_pytest_iso_flags(
                    _rewrite_cmd_for_mirror(effective_cmd, self.cwd, mirror_dir), bt_dir
                )
            else:
                exec_cwd, run_env = self.cwd, {"PYTHONDONTWRITEBYTECODE": "1"}
                if is_pytest:
                    temp_bt = tempfile.TemporaryDirectory(prefix="nk_sbfl_bt_")
                    effective_cmd = _append_pytest_iso_flags(effective_cmd, Path(temp_bt.name))
            if tri_pass:
                summary, eff_passed_counts, eff_records = self._run_tri_pass_diagnosis(
                    effective_cmd,
                    exec_cwd,
                    run_env,
                    run_fn,
                    mirror_dir,
                    timeout_sec,
                    target_file_hint,
                    collect_pass_coverage,
                    has_cov_flag,
                )
            else:
                deadline = time.monotonic() + timeout_sec
                summary = self._run_single_bridge_pass(
                    effective_cmd, exec_cwd, run_env, run_fn, mirror_dir, timeout_sec
                )
                eff_passed_counts, eff_records = passed_line_counts, None
                if (
                    eff_passed_counts is None
                    and collect_pass_coverage
                    and not has_cov_flag
                    and summary.exit_code != 0
                ):
                    eff_passed_counts, eff_records = self._collect_run_coverage(
                        exec_cwd,
                        run_fn,
                        summary,
                        target_file_hint,
                        max(1.0, deadline - time.monotonic()),
                    )
            loc = self.extract_failure_location(
                summary,
                target_file_hint=target_file_hint,
                passed_line_counts=eff_passed_counts,
                coverage_records=eff_records,
                flaky_filtered_count=self.last_flaky_filtered_count,
            )
            self._capture_hybrid_slices_if_needed(loc, mirror_dir)
            return summary, loc
        finally:
            self._active_mirror_dir = None
            if temp_bt is not None:
                temp_bt.cleanup()
            if mirror_root is not None:
                safe_rmtree(mirror_root)


def _dispatch_cli_args(args: Any) -> int:
    if not args.test_cmd:
        return (
            _emit_hybrid_matrix_cli(args.records_file, args.cwd)
            if getattr(args, "hybrid_fl", False)
            else _run_matrix_cli(args.records_file)
        )
    bridge_cls = importlib.import_module(
        "_internal.sbfl_pytest_bridge.bridge_core"
    ).SBFLPytestBridge
    bridge = _instantiate_sbfl_bridge(bridge_cls, args)
    summary, loc = bridge.run_and_diagnose(
        test_cmd=args.test_cmd,
        target_file_hint=args.target_file,
        collect_pass_coverage=bool(args.collect_pass_coverage),
        tri_pass=bool(getattr(args, "tri_pass", False)),
    )
    if getattr(args, "hybrid_fl", False):
        return _emit_hybrid_bridge_result(summary, loc, bridge, bool(args.json))
    return _emit_bridge_result(summary, loc, bool(args.json))


def main(argv: Optional[Sequence[str]] = None) -> int:
    reconfigure_streams()
    return _dispatch_cli_args(_build_cli_parser().parse_args(argv))


__all__ = [
    "CoverageMatrix",
    "SBFLPytestBridge",
    "SpectrumCounts",
    "main",
    "mirror_workspace_to_nvme",
    "resolve_staging_dir",
    "validate_lane_id",
]
