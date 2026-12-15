"""SBFLPytestBridge per esecuzione pytest su NVMe, parser traceback, localizzazione SBFL e CLI unificata SSOT."""

from __future__ import annotations

import argparse, importlib, inspect, json, os, re, shutil, sys, tempfile, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.sbfl_pytest_bridge import (
    CoverageRecord, OchiaiBridgeLocation, PytestRunSummary, SBFLScore, SpectrumCounts,  # noqa: F401
    _ensure_staging_pkg, _extract_summary_count, _path_suffix_matches, build_fallback_coverage_records,  # noqa: F401
    build_hybrid_fl_slices, calculate_ochiai, compute_ochiai, matches_rel_hint,  # noqa: F401
    normalize_rel_hint, split_stmt, tri_pass_voting_filter,  # noqa: F401
)

_ensure_staging_pkg(Path(__file__).resolve().parent)

from _internal.nk_common.isolated_test_runner import is_temp_workspace, mirror_workspace_to_nvme, safe_rmtree  # noqa: E402
from _internal.nk_common.paths import reconfigure_streams, resolve_staging_dir, validate_lane_id  # noqa: E402
from _internal.sbfl_pytest_bridge.matrix_engine import (  # noqa: E402
    CoverageMatrix, SBFLEngine, _classify_pytest_line, _extract_error_header,
    _format_hint_filename, _is_frame_boundary, _run_plugin_pass_cov,
    collect_coverage_records_batched, collect_passed_lines_batched, rank_bridge_coverage,
)

try:
    from platform_runner import safe_subprocess_run
except ImportError:
    from scripts.platform_runner import safe_subprocess_run

_PYTEST_CMD_RE = re.compile(r"(?:^|\s)(?:[\"']?[^\s\"']*[/\\])?pytest(?:\.exe)?(?=$|\s)|(?:^|\s)-m\s+pytest(?=$|\s)", re.IGNORECASE)
_QUIET_FLAG_RE = re.compile(r"^-q+$|^--quiet$")
_VERBOSE_FLAG_RE = re.compile(r"^-v+$|^--verbose$")
_TRACEBACK_FILE_RE = re.compile(
    r'(?:^(?:\s*(?:FAILED|ERROR|at)\s+)*|(?<=["\'\s]))(?!(?:FAILED|ERROR|at)\s)((?:[A-Za-z]:[\\/])?[A-Za-z0-9_.\-\\/]+(?: [A-Za-z0-9_.\-\\/]+)*\.py):(\d+):'
)


def _match_hinted_line_count(
    passed_line_counts: Dict[Tuple[str, int], int], norm_full: str, norm_base: str, has_sep: bool, target_line: int,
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


def _lookup_passed_line_count(passed_line_counts: Dict[Tuple[str, int], int], target_file: str, target_line: int) -> int:
    """Cerca il conteggio n_ep privilegiando relpath esatto prima del fallback basename."""
    if (exact := passed_line_counts.get((target_file, target_line))) is not None:
        return exact
    norm_full = target_file.replace("\\", "/").lower()
    matched = _match_hinted_line_count(passed_line_counts, norm_full, Path(target_file).name.lower(), "/" in norm_full, target_line)
    return matched if matched > 0 else passed_line_counts.get((Path(target_file).name, target_line), 0)


def _matches_target_hint(fpath: str, norm_hint: Optional[str]) -> bool:
    """Confronta il filename del traceback con norm_hint in modo relpath-aware su Windows."""
    if norm_hint:
        return matches_rel_hint(fpath, norm_hint)
    low = Path(fpath).name.lower()
    return low != "conftest.py" and "test_" not in low and not low.endswith("_test.py")


def _parse_traceback_diagnostics(
    lines: Sequence[str], norm_hint: Optional[str],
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
    ordered = sorted(frame_counts.keys(), key=lambda k: (frame_counts[k], last_seen[k]), reverse=True)
    return error_type, error_msg, ordered, frame_counts, frame_code_map


def _frame_code_matches(fpath: str, norm_t: str, norm_base: str, has_sep: bool) -> Tuple[bool, bool]:
    norm_f = fpath.replace("\\", "/").lower()
    return (norm_f == norm_t or (has_sep and _path_suffix_matches(norm_f, norm_t))), ((not has_sep) and (Path(norm_f).name == norm_base))


def _lookup_frame_code(frame_code_map: Dict[Tuple[str, int], str], target_file: str, target_line: int) -> str:
    """Cerca il sorgente '>' estratto per il frame privilegiando match relpath rispetto al basename."""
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


def _read_source_line(mirror_dir: Optional[Path], cwd: Path, target_file: str, target_line: int) -> str:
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


def _collect_passed_lines_trace_fallback(
    passed_test_names: Sequence[str], exec_root: Path, self_cwd: Path, run_fn: Any, norm_hint: Optional[str], timeout_sec: float,
) -> Dict[Tuple[str, int], int]:
    """Fallback pulito via temp pytest plugin sys.settrace/sys.monitoring senza trace CLI."""
    _ = self_cwd
    selected = [t for t in passed_test_names if t and t.strip()]
    if not selected:
        return {}
    return _run_plugin_pass_cov(selected, exec_root, run_fn, _format_hint_filename(norm_hint), timeout_sec, prefer_settrace=True) or {}


def _is_pytest_command(cmd_str: str) -> bool:
    return bool(_PYTEST_CMD_RE.search(cmd_str or ""))


def _split_tokens_keep_quotes(cmd_str: str) -> List[str]:
    tokens, buf, quote = [], [], None
    for ch in cmd_str:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf.clear()
        else:
            buf.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def _strip_quiet_and_add_verbose(cmd: Sequence[str] | str) -> Sequence[str] | str:
    if isinstance(cmd, str):
        tokens = [tok for tok in _split_tokens_keep_quotes(cmd) if not _QUIET_FLAG_RE.fullmatch(tok)]
        if not any(_VERBOSE_FLAG_RE.fullmatch(tok) for tok in tokens):
            tokens.append("-v")
        return " ".join(tokens)
    tokens_seq = [str(part) for part in cmd if not _QUIET_FLAG_RE.fullmatch(str(part))]
    if not any(_VERBOSE_FLAG_RE.fullmatch(tok) for tok in tokens_seq):
        tokens_seq.append("-v")
    return tokens_seq


def _append_pytest_iso_flags(cmd: Sequence[str] | str, basetemp_dir: Path) -> Sequence[str] | str:
    bt_flag = f"--basetemp={basetemp_dir.as_posix()}"
    if isinstance(cmd, str):
        parts = [cmd]
        if "no:cacheprovider" not in cmd:
            parts.append("-p no:cacheprovider")
        if "--basetemp" not in cmd:
            parts.append(bt_flag)
        return " ".join(parts)
    out = [str(part) for part in cmd]
    joined = " ".join(out)
    if "no:cacheprovider" not in joined:
        out.extend(["-p", "no:cacheprovider"])
    if "--basetemp" not in joined:
        out.append(bt_flag)
    return out


def _replace_path_variants(text: str, variants: Sequence[str], replacement: str) -> str:
    """Sostituisce varianti di percorso gestendo match case-insensitive su Windows via normcase."""
    if not text:
        return text
    ci = os.path.normcase("A") != "A"
    out, norm_out = text, (os.path.normcase(text) if ci else text)
    for v in variants:
        if not v:
            continue
        if ci and os.path.normcase(v) in norm_out:
            out = re.sub(re.escape(v), lambda _m, rep=replacement: rep, out, flags=re.IGNORECASE)
            norm_out = os.path.normcase(out)
        elif not ci and v in out:
            out = out.replace(v, replacement)
    return out


def _rewrite_cmd_for_mirror(cmd: Sequence[str] | str, src_root: Path, mirror_dir: Path) -> Sequence[str] | str:
    variants = tuple(dict.fromkeys((str(src_root), src_root.as_posix(), str(src_root).replace("/", "\\"))))
    mirror_posix = mirror_dir.as_posix()
    return _replace_path_variants(cmd, variants, mirror_posix) if isinstance(cmd, str) else [_replace_path_variants(str(part), variants, mirror_posix) for part in cmd]


def _normalize_mirror_output(text: str, mirror_dir: Path) -> str:
    if not text:
        return text
    return _replace_path_variants(text, (f"{mirror_dir.as_posix()}/", f"{str(mirror_dir)}\\", mirror_dir.as_posix(), str(mirror_dir)), "")


def _is_sbfl_facade_mod(mod: Any, direct_ids: Set[int]) -> bool:
    if id(mod) in direct_ids:
        return True
    mod_file = getattr(mod, "__file__", "") or ""
    return mod_file.endswith(("rsi_convergence_engine.py", "rsi_convergence_engine.pyc"))


def _resolve_bridge_facade_attr(attr_name: str, default_val: Any) -> Any:
    facade_names = ("rsi_convergence_engine", "scripts.rsi_convergence_engine")
    direct = [sys.modules[n] for n in facade_names if sys.modules.get(n) is not None]
    direct_ids = {id(m) for m in direct}
    for mod in (*direct, *reversed(list(sys.modules.values()))):
        if mod is None or not _is_sbfl_facade_mod(mod, direct_ids):
            continue
        try:
            mod_vars = vars(mod)
        except TypeError:
            continue
        if attr_name in mod_vars and (val := getattr(mod, attr_name)) is not None and val is not default_val:
            return val
    return default_val


def _resolve_safe_subprocess_run() -> Any:
    return _resolve_bridge_facade_attr("safe_subprocess_run", safe_subprocess_run)


def _resolve_nvme_staging_arg(ws_root: Path, stage_dir: Optional[Path], lane_id: Optional[str]) -> Tuple[Optional[Path], bool]:
    if lane_id is not None or stage_dir is not None:
        eff_stg, _ = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir)
        return eff_stg, bool(eff_stg.is_dir())
    return None, (ws_root / ".staging").is_dir()


def _init_sbfl_scope(stage_dir: Optional[Path], lane_id: Optional[str]) -> Tuple[Optional[str], Optional[Path]]:
    norm_lane = validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    return norm_lane, (Path(stage_dir).resolve() if stage_dir is not None else None)


def _create_nvme_mirror(ws_root: Path, *, stage_dir: Optional[Path] = None, lane_id: Optional[str] = None) -> Tuple[Path, Path]:
    """Crea un mirror NVMe temporaneo in TEMP (rispettando lane_id/stage_dir senza siblings)."""
    eff_stg, apply_ov = _resolve_nvme_staging_arg(ws_root, stage_dir, lane_id)
    mirror_dir = mirror_workspace_to_nvme(ws_root, staging_dir=eff_stg, prefix="nk_sbfl_iso_", apply_overlay=apply_ov, mirror_siblings=False, lane_id=lane_id)
    if ws_root.is_dir():
        for entry in ws_root.iterdir():
            if entry.is_file() and entry.suffix.lower() == ".py" and not (mirror_dir / entry.name).exists():
                shutil.copy2(entry, mirror_dir / entry.name)
    basetemp = mirror_dir.parent / "basetemp"
    basetemp.mkdir(parents=True, exist_ok=True)
    return mirror_dir, basetemp


def _count_retained_errors(last_summary: PytestRunSummary, flaky_set: Set[str], ret_fail: Sequence[str]) -> int:
    passed_tmp, failed_tmp, err_tests = [], [], []
    for line in last_summary.raw_stdout.splitlines():
        _classify_pytest_line(line.strip(), passed_tmp, failed_tmp, error_tests=err_tests)
    if err_tests:
        return max(0, last_summary.error_count - sum(1 for t in err_tests if t in flaky_set))
    return 0 if (not ret_fail and flaky_set) else last_summary.error_count


class SBFLPytestBridge:
    """Ponte che coordina esecuzione pytest su NVMe, CoverageMatrix e SBFLEngine."""

    compute_ochiai = staticmethod(compute_ochiai)
    TRACEBACK_FILE_RE = _TRACEBACK_FILE_RE

    def __init__(self, cwd: Optional[Path] = None, *, stage_dir: Optional[Path] = None, lane_id: Optional[str] = None):
        reconfigure_streams()
        self.cwd = Path(cwd).resolve() if cwd else Path.cwd()
        self.lane_id, self.stage_dir = _init_sbfl_scope(stage_dir, lane_id)
        self._active_mirror_dir: Optional[Path] = None
        self.last_ranked_scores: List[SBFLScore] = []
        self.last_diagnostic_payload: Optional[Any] = None
        self.last_hybrid_slices, self.last_flaky_test_ids, self.last_flaky_filtered_count = [], [], 0

    def parse_pytest_output(self, stdout: str, stderr: str, exit_code: int, duration_sec: float = 0.0) -> PytestRunSummary:
        passed_tests, failed_tests, skipped_tests, xfailed_tests, error_tests = [], [], [], [], []
        for line in stdout.splitlines():
            _classify_pytest_line(line.strip(), passed_tests, failed_tests, skipped_tests=skipped_tests, xfailed_tests=xfailed_tests, error_tests=error_tests)
        failed_cnt, passed_cnt = len(failed_tests), len(passed_tests)
        if failed_cnt == 0 and passed_cnt == 0:
            passed_cnt = _extract_summary_count(stdout, "passed") + _extract_summary_count(stdout, "xpassed")
            failed_cnt = _extract_summary_count(stdout, "failed")
        skipped_cnt = len(skipped_tests) or _extract_summary_count(stdout, "skipped")
        xfailed_cnt = len(xfailed_tests) or _extract_summary_count(stdout, "xfailed")
        err_cnt = max(len(error_tests), _extract_summary_count(stdout, "errors?"))
        if err_cnt == 0 and exit_code != 0 and failed_cnt == 0:
            err_cnt = 1
        return PytestRunSummary(
            total_tests=failed_cnt + passed_cnt + skipped_cnt + xfailed_cnt,
            passed_count=passed_cnt, failed_count=failed_cnt, error_count=err_cnt, skipped_count=skipped_cnt,
            xfailed_count=xfailed_cnt, exit_code=exit_code, duration_sec=duration_sec,
            failed_test_names=failed_tests, passed_test_names=passed_tests, raw_stdout=stdout, raw_stderr=stderr,
        )

    def collect_passed_line_counts(
        self, passed_test_names: Sequence[str], target_file_hint: Optional[str] = None, timeout_sec: float = 30.0,
    ) -> Dict[Tuple[str, int], int]:
        if not passed_test_names:
            return {}
        run_fn = _resolve_safe_subprocess_run()
        exec_root = self._active_mirror_dir or self.cwd
        own_mirror_root: Optional[Path] = None
        if self._active_mirror_dir is None and run_fn is safe_subprocess_run and not is_temp_workspace(exec_root):
            exec_root, _ = _create_nvme_mirror(self.cwd, stage_dir=self.stage_dir, lane_id=self.lane_id)
            own_mirror_root = exec_root.parent
        norm_hint = normalize_rel_hint(target_file_hint)
        try:
            if run_fn is safe_subprocess_run and (batched := collect_passed_lines_batched(passed_test_names, exec_root, run_fn, target_file_hint=norm_hint, timeout_sec=timeout_sec)) is not None:
                return batched
            return _collect_passed_lines_trace_fallback(passed_test_names, exec_root, self.cwd, run_fn, norm_hint, timeout_sec)
        finally:
            if own_mirror_root is not None:
                safe_rmtree(own_mirror_root)

    def _collect_run_coverage(
        self, exec_cwd: Path, run_fn: Any, summary: PytestRunSummary, target_file_hint: Optional[str], timeout_sec: float,
    ) -> Tuple[Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]]:
        all_tests = list(summary.passed_test_names) + list(summary.failed_test_names)
        if run_fn is safe_subprocess_run and all_tests:
            return collect_coverage_records_batched(all_tests, exec_cwd, run_fn, target_file_hint=normalize_rel_hint(target_file_hint), timeout_sec=timeout_sec)
        if summary.passed_test_names:
            return self.collect_passed_line_counts(summary.passed_test_names, target_file_hint=target_file_hint, timeout_sec=min(timeout_sec, 30.0)), None
        return None, None

    def extract_failure_location(
        self, summary: PytestRunSummary, target_file_hint: Optional[str] = None,
        passed_line_counts: Optional[Dict[Tuple[str, int], int]] = None, coverage_records: Optional[Sequence[CoverageRecord]] = None,
        *, flaky_filtered_count: int = 0,
    ) -> Optional[OchiaiBridgeLocation]:
        if summary.exit_code == 0:
            return None
        lines, norm_hint = (summary.raw_stdout + "\n" + summary.raw_stderr).splitlines(), normalize_rel_hint(target_file_hint)
        error_type, error_msg, ordered_locs, frame_counts, frame_code_map = _parse_traceback_diagnostics(lines, norm_hint)
        roots = [self._active_mirror_dir, self.cwd]
        top_score: Optional[SBFLScore] = None
        if coverage_records:
            best, ranked, payload = rank_bridge_coverage(coverage_records, norm_hint=norm_hint, preferred_locations=ordered_locs, search_roots=roots)
            if best is not None and best.spectrum.n_ef > 0:
                top_score, self.last_ranked_scores, self.last_diagnostic_payload = best, ranked, payload
        if top_score is not None:
            target_file, target_line = split_stmt(top_score.statement)
        else:
            target_file, target_line = ordered_locs[0] if ordered_locs else (str(target_file_hint) if target_file_hint else "unknown.py", 1)
            total_failed = max(1, summary.failed_count)
            cnt = frame_counts.get((target_file, target_line), 0)
            n_ef = total_failed if cnt == 0 else min(total_failed, cnt)
            n_ep = _lookup_passed_line_count(passed_line_counts, target_file, target_line) if passed_line_counts is not None else 0
            fb_recs = build_fallback_coverage_records(f"{target_file}:{target_line}", total_failed, n_ef, summary.passed_count, n_ep)
            top_score, self.last_ranked_scores, self.last_diagnostic_payload = rank_bridge_coverage(fb_recs, norm_hint=normalize_rel_hint(target_file), preferred_locations=ordered_locs, search_roots=roots)
        if flaky_filtered_count > 0 and self.last_ranked_scores:
            self.last_diagnostic_payload = SBFLEngine().generate_diagnostic_payload(self.last_ranked_scores, flaky_filtered_count=flaky_filtered_count)
        failing_code = _lookup_frame_code(frame_code_map, target_file, target_line) or _read_source_line(self._active_mirror_dir, self.cwd, target_file, target_line)
        spec = top_score.spectrum  # type: ignore[union-attr]
        return OchiaiBridgeLocation(
            file_path=target_file, line_number=target_line, suspiciousness=min(1.0, top_score.ochiai),  # type: ignore[union-attr]
            error_type=error_type, error_message=error_msg, failing_line_content=failing_code,
            total_failed_tests=spec.total_failed, n_ef=spec.n_ef, n_ep=spec.n_ep, n_nf=spec.n_nf, n_np=spec.n_np,
            tarantula=top_score.tarantula, dstar=top_score.dstar,  # type: ignore[union-attr]
        )

    def _capture_hybrid_slices_if_needed(self, loc: Optional[OchiaiBridgeLocation], mirror_dir: Optional[Path]) -> None:
        cands = [(*split_stmt(item.statement), float(item.ochiai)) for item in self.last_ranked_scores[:3]]
        if not cands and loc is not None:
            cands = [(str(loc.file_path), int(loc.line_number), float(loc.suspiciousness))]
        if cands:
            self.last_hybrid_slices = build_hybrid_fl_slices(cands, [mirror_dir, self.cwd], max_blocks=3, max_tokens=80)

    def _run_single_bridge_pass(self, effective_cmd: Sequence[str] | str, exec_cwd: Path, run_env: Dict[str, str], run_fn: Any, mirror_dir: Optional[Path], timeout_sec: float) -> PytestRunSummary:
        t0 = time.perf_counter()
        rc, stdout, stderr = run_fn(cmd=effective_cmd, cwd=str(exec_cwd), timeout=timeout_sec, env=run_env)
        if mirror_dir is not None:
            stdout, stderr = _normalize_mirror_output(stdout, mirror_dir), _normalize_mirror_output(stderr, mirror_dir)
        return self.parse_pytest_output(stdout, stderr, rc, time.perf_counter() - t0)

    def _synthesize_pass_records(self, summary: PytestRunSummary, target_file_hint: Optional[str]) -> List[CoverageRecord]:
        _, _, ordered, _, _ = _parse_traceback_diagnostics((summary.raw_stdout + "\n" + summary.raw_stderr).splitlines(), normalize_rel_hint(target_file_hint))
        f_stmt = f"{ordered[0][0]}:{ordered[0][1]}" if ordered else f"{target_file_hint or 'unknown.py'}:1"
        return [CoverageRecord(test_id=t, passed=True, executed_statements=[]) for t in summary.passed_test_names] + [
            CoverageRecord(test_id=t, passed=False, executed_statements=[f_stmt]) for t in summary.failed_test_names
        ]

    def _run_tri_pass_diagnosis(
        self, effective_cmd: Sequence[str] | str, exec_cwd: Path, run_env: Dict[str, str], run_fn: Any,
        mirror_dir: Optional[Path], timeout_sec: float, target_file_hint: Optional[str], collect_pass_coverage: bool, has_cov_flag: bool,
    ) -> Tuple[PytestRunSummary, Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]]:
        pass_runs, last_summary, eff_counts = [], None, None
        for _ in range(3):
            last_summary = self._run_single_bridge_pass(effective_cmd, exec_cwd, run_env, run_fn, mirror_dir, timeout_sec)
            p_recs = None
            if collect_pass_coverage and not has_cov_flag and last_summary.exit_code != 0:
                eff_counts, p_recs = self._collect_run_coverage(exec_cwd, run_fn, last_summary, target_file_hint, min(timeout_sec, 30.0))
            pass_runs.append(p_recs if p_recs else self._synthesize_pass_records(last_summary, target_file_hint))
        tri_res = tri_pass_voting_filter(pass_runs)
        self.last_flaky_test_ids, self.last_flaky_filtered_count = list(tri_res.flaky_test_ids), len(tri_res.flaky_test_ids)
        flaky_set = set(tri_res.flaky_test_ids)
        ret_fail = [t for t in last_summary.failed_test_names if t not in flaky_set]  # type: ignore[union-attr]
        ret_pass = [t for t in last_summary.passed_test_names if t not in flaky_set]  # type: ignore[union-attr]
        eff_err = _count_retained_errors(last_summary, flaky_set, ret_fail)  # type: ignore[arg-type]
        eff_rc = 0 if (not ret_fail and eff_err == 0) else last_summary.exit_code  # type: ignore[union-attr]
        return last_summary.model_copy(update={"failed_test_names": ret_fail, "passed_test_names": ret_pass, "failed_count": len(ret_fail), "passed_count": len(ret_pass), "error_count": eff_err, "exit_code": eff_rc}), eff_counts, tri_res.retained_records  # type: ignore[union-attr]

    def run_and_diagnose(
        self, test_cmd: Sequence[str] | str, target_file_hint: Optional[str] = None, timeout_sec: float = 60.0,
        passed_line_counts: Optional[Dict[Tuple[str, int], int]] = None, collect_pass_coverage: bool = True,
        *, tri_pass: bool = False, run_sub_fn: Any = None,
    ) -> Tuple[PytestRunSummary, Optional[OchiaiBridgeLocation]]:
        self.last_ranked_scores, self.last_diagnostic_payload, self.last_hybrid_slices = [], None, []
        self.last_flaky_test_ids, self.last_flaky_filtered_count = [], 0
        cmd_str = test_cmd if isinstance(test_cmd, str) else " ".join(str(part) for part in test_cmd)
        has_cov_flag, is_pytest = ("--cov" in cmd_str), _is_pytest_command(cmd_str)
        effective_cmd: Sequence[str] | str = _strip_quiet_and_add_verbose(test_cmd) if (collect_pass_coverage and is_pytest) else test_cmd
        run_fn = run_sub_fn or _resolve_safe_subprocess_run()
        mirror_dir, mirror_root, temp_bt = None, None, None
        try:
            if is_pytest and run_fn is safe_subprocess_run and not is_temp_workspace(self.cwd):
                mirror_dir, bt_dir = _create_nvme_mirror(self.cwd, stage_dir=self.stage_dir, lane_id=self.lane_id)
                mirror_root, exec_cwd, run_env, self._active_mirror_dir = mirror_dir.parent, mirror_dir, {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(mirror_dir)}, mirror_dir
                effective_cmd = _append_pytest_iso_flags(_rewrite_cmd_for_mirror(effective_cmd, self.cwd, mirror_dir), bt_dir)
            else:
                exec_cwd, run_env = self.cwd, {"PYTHONDONTWRITEBYTECODE": "1"}
                if is_pytest:
                    temp_bt = tempfile.TemporaryDirectory(prefix="nk_sbfl_bt_")
                    effective_cmd = _append_pytest_iso_flags(effective_cmd, Path(temp_bt.name))
            if tri_pass:
                summary, eff_passed_counts, eff_records = self._run_tri_pass_diagnosis(effective_cmd, exec_cwd, run_env, run_fn, mirror_dir, timeout_sec, target_file_hint, collect_pass_coverage, has_cov_flag)
            else:
                deadline = time.monotonic() + timeout_sec
                summary = self._run_single_bridge_pass(effective_cmd, exec_cwd, run_env, run_fn, mirror_dir, timeout_sec)
                eff_passed_counts, eff_records = passed_line_counts, None
                if eff_passed_counts is None and collect_pass_coverage and not has_cov_flag and summary.exit_code != 0:
                    eff_passed_counts, eff_records = self._collect_run_coverage(exec_cwd, run_fn, summary, target_file_hint, max(1.0, deadline - time.monotonic()))
            loc = self.extract_failure_location(summary, target_file_hint=target_file_hint, passed_line_counts=eff_passed_counts, coverage_records=eff_records, flaky_filtered_count=self.last_flaky_filtered_count)
            self._capture_hybrid_slices_if_needed(loc, mirror_dir)
            return summary, loc
        finally:
            self._active_mirror_dir = None
            if temp_bt is not None:
                temp_bt.cleanup()
            if mirror_root is not None:
                safe_rmtree(mirror_root)


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NK Hub Generation 1.0.0-Generation SSOT Pytest-SBFL Ochiai Bridge & Engine")
    for fl, kw in (
        ("--test-cmd", {"type": str, "default": None, "help": "Comando pytest da eseguire in modalita bridge"}),
        ("--target-file", {"type": str, "default": None, "help": "File sorgente target da localizzare"}),
        ("--cwd", {"type": str, "default": None, "help": "Directory di lavoro"}),
        ("--stage-dir", {"type": str, "default": None, "help": "Cartella staging opzionale"}),
        ("--lane-id", {"type": str, "default": None, "help": "ID lane isolata in .staging/lanes/<id>/"}),
        ("--collect-pass-coverage", {"action": argparse.BooleanOptionalAction, "default": True, "help": "Raccoglie copertura pass/fail per calibrare spettro"}),
        ("--records-file", {"type": str, "default": None, "help": "File JSON contenente una lista di CoverageRecord"}),
        ("--hybrid-fl", {"action": "store_true", "help": "Emette al massimo 3 slice AST/sorgente compatte"}),
        ("--tri-pass", {"action": "store_true", "help": "Esegue Tri-Pass Voting M-11 per filtrare test flaky"}),
        ("--json", {"action": "store_true", "help": "Stampa il payload JSON compatto"}),
    ):
        parser.add_argument(fl, **kw)
    return parser


def _compute_matrix_payload(records_file: Optional[str]) -> Tuple[Any, List[Any]]:
    if records_file:
        records = [CoverageRecord.model_validate(item) for item in json.loads(Path(records_file).read_text(encoding="utf-8-sig"))]
    else:
        records = [CoverageRecord(test_id="T1", passed=False, executed_statements=["module.py:10"]), CoverageRecord(test_id="T2", passed=True, executed_statements=["module.py:20"])]
    engine = SBFLEngine()
    ranked = engine.analyze(CoverageMatrix.from_records(records))
    return engine.generate_diagnostic_payload(ranked), ranked


def _run_matrix_cli(records_file: Optional[str]) -> int:
    payload, _ = _compute_matrix_payload(records_file)
    print(payload.to_compact_json())
    return 0


def _emit_hybrid_matrix_cli(records_file: Optional[str], cwd: Optional[str]) -> int:
    payload, ranked = _compute_matrix_payload(records_file)
    slices = build_hybrid_fl_slices([(*split_stmt(item.statement), float(item.ochiai)) for item in ranked[:3]], [Path(cwd).resolve() if cwd else Path.cwd()], max_blocks=3, max_tokens=80)
    out = json.loads(payload.to_compact_json())
    out["hybrid_slices"] = slices
    print(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    return 0


def _emit_bridge_result(summary: Any, loc: Any, as_json: bool) -> int:
    if as_json:
        print(loc.render_payload_json() if loc else json.dumps({"status": "PASSED", "total_tests": summary.total_tests}, separators=(",", ":"), ensure_ascii=False))
    elif loc:
        tar, dst = float(getattr(loc, "tarantula", 0.0)), float(getattr(loc, "dstar", 0.0))
        print(f"🔴 [SBFL-OCHIAI] Fault detected at {loc.file_path}:{loc.line_number} (Score: {loc.suspiciousness})")
        print(f"   SBFL: Ochiai={loc.suspiciousness:.4f} Tarantula={tar:.4f} DStar={dst:.4f} Spectrum=(ef={int(getattr(loc, 'n_ef', 0))}, ep={int(getattr(loc, 'n_ep', 0))}, nf={int(getattr(loc, 'n_nf', 0))}, np={int(getattr(loc, 'n_np', 0))})")
        print(f"   Error: {loc.error_type}: {loc.error_message}")
        if loc.failing_line_content:
            print(f"   Code:  {loc.failing_line_content}")
        print(f"   Compact Payload: {loc.render_payload_json()}")
    else:
        print(f"🟢 [SBFL-OCHIAI] All {summary.total_tests} tests PASSED.")
    return int(summary.exit_code)


def _resolve_hybrid_slices_from_bridge(bridge: Any, loc: Any) -> List[Dict[str, Any]]:
    if cached := getattr(bridge, "last_hybrid_slices", None):
        return list(cached)
    ranked = getattr(bridge, "last_ranked_scores", []) or []
    cands: List[Tuple[str, int, float]] = [(*split_stmt(item.statement), float(item.ochiai)) for item in ranked[:3]]
    if not cands and loc is not None:
        cands = [(str(loc.file_path), int(loc.line_number), float(loc.suspiciousness))]
    return build_hybrid_fl_slices(cands, [getattr(bridge, "_active_mirror_dir", None), getattr(bridge, "cwd", Path.cwd())], max_blocks=3, max_tokens=80)


def _emit_hybrid_bridge_result(summary: Any, loc: Any, bridge: Any, as_json: bool) -> int:
    slices = _resolve_hybrid_slices_from_bridge(bridge, loc)
    if as_json:
        base_obj = json.loads(loc.render_payload_json()) if loc else {"status": "PASSED", "total_tests": summary.total_tests}
        base_obj["hybrid_slices"] = slices
        print(json.dumps(base_obj, separators=(",", ":"), ensure_ascii=False))
        return int(summary.exit_code)
    rc = _emit_bridge_result(summary, loc, False)
    for idx, sl in enumerate(slices, start=1):
        print(f"   [HYBRID-FL #{idx} {sl['loc']} | {sl['tokens']} tok]\n{sl['slice']}")
    return rc


def _instantiate_sbfl_bridge(bridge_cls: Any, args: Any) -> Any:
    kw: dict[str, Any] = {"cwd": Path(args.cwd) if args.cwd else None}
    try:
        params = inspect.signature(bridge_cls).parameters
        has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        for k, v in (("lane_id", getattr(args, "lane_id", None)), ("stage_dir", Path(args.stage_dir) if getattr(args, "stage_dir", None) else None)):
            if v is not None and (has_var or k in params):
                kw[k] = v
    except (TypeError, ValueError):
        pass
    return bridge_cls(**kw)


def _dispatch_cli_args(args: Any) -> int:
    if not args.test_cmd:
        return _emit_hybrid_matrix_cli(args.records_file, args.cwd) if getattr(args, "hybrid_fl", False) else _run_matrix_cli(args.records_file)
    bridge_cls = importlib.import_module("_internal.sbfl_pytest_bridge.bridge_core").SBFLPytestBridge
    bridge = _instantiate_sbfl_bridge(bridge_cls, args)
    summary, loc = bridge.run_and_diagnose(
        test_cmd=args.test_cmd, target_file_hint=args.target_file,
        collect_pass_coverage=bool(args.collect_pass_coverage), tri_pass=bool(getattr(args, "tri_pass", False)),
    )
    if getattr(args, "hybrid_fl", False):
        return _emit_hybrid_bridge_result(summary, loc, bridge, bool(args.json))
    return _emit_bridge_result(summary, loc, bool(args.json))


def main(argv: Optional[Sequence[str]] = None) -> int:
    reconfigure_streams()
    return _dispatch_cli_args(_build_cli_parser().parse_args(argv))
