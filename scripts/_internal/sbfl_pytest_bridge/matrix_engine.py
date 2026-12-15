"""Matrice binaria CoverageMatrix, template plugin SBFL, batched pass-cov e motore SBFLEngine unificato."""

from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.sbfl_pytest_bridge import (
    SBFL_MAX_TOKEN_BUDGET, CoverageRecord, SBFLScore, SpectrumCounts, _ensure_staging_pkg,
    _resolve_slice_source_text, calculate_dstar, calculate_ochiai, calculate_tarantula,
    calibrate_coincidental_correctness, matches_rel_hint, normalize_rel_hint, split_stmt, stmt_matches_hint,
)

_ensure_staging_pkg(Path(__file__).resolve().parent)

try:
    from schemas.nk_ipc_contracts import OchiaiDiagnosticPayload
except ImportError:
    from scripts.schemas.nk_ipc_contracts import OchiaiDiagnosticPayload


_PLUGIN_TEMPLATE = r'''from __future__ import annotations
import json, os, sys
import pytest

_EXEC_NORM = os.path.normcase(os.path.abspath(__EXEC_ROOT__))
_HINT_RAW = __HINT_RAW__
_HINT_NAME = _HINT_RAW.replace("\\", "/").lstrip("./").lower() if _HINT_RAW is not None else None
_OUT_JSON, _RECORDS_JSON = __OUT_JSON__, __RECORDS_JSON__
_SELECTED_FILTER, _PREFER_SETTRACE = set(__SELECTED_NODEIDS__), __PREFER_SETTRACE__
_FILE_CACHE: dict[str, str | None] = {}
_COUNTS: dict[str, int] = {}
_RECORDS: list[dict[str, object]] = []
_ACTIVE_LINES: set[tuple[str, int]] = set()
_MON = getattr(sys, "monitoring", None)
_DISABLE = getattr(_MON, "DISABLE", None) if _MON is not None else None
_STATE: dict[str, object] = {"tid": None, "use_trace": False, "item_id": "", "setup_ok": False, "recorded": False}

def _is_ignored_test_file(rel_posix: str) -> bool:
    base = os.path.basename(rel_posix).lower()
    return base == "conftest.py" or base.startswith("test_") or base.endswith("_test.py")

def _matches_hint_path(rel_posix: str, hint_name: str) -> bool:
    rel_low = rel_posix.lower()
    return (rel_low == hint_name or rel_low.endswith("/" + hint_name)) if "/" in hint_name else (os.path.basename(rel_low) == hint_name)

def _map_filename(co_filename: str) -> str | None:
    cached = _FILE_CACHE.get(co_filename, False)
    if cached is not False:
        return cached  # type: ignore[return-value]
    norm = os.path.normcase(os.path.abspath(co_filename))
    try:
        rel = os.path.relpath(norm, _EXEC_NORM).replace("\\", "/")
    except ValueError:
        _FILE_CACHE[co_filename] = None
        return None
    if rel == "." or rel.startswith("..") or (_HINT_NAME is not None and not _matches_hint_path(rel, _HINT_NAME)) or (_HINT_NAME is None and _is_ignored_test_file(rel)):
        _FILE_CACHE[co_filename] = None
        return None
    _FILE_CACHE[co_filename] = rel
    return rel

def _on_line_mon(code: object, lineno: int) -> object:
    rel = _map_filename(getattr(code, "co_filename", ""))
    if rel is not None:
        _ACTIVE_LINES.add((rel, int(lineno)))
    return _DISABLE

def _on_line_trace(frame: object, event: str, arg: object) -> object:
    if event == "line":
        code = getattr(frame, "f_code", None)
        rel = _map_filename(getattr(code, "co_filename", ""))
        if rel is not None:
            _ACTIVE_LINES.add((rel, int(getattr(frame, "f_lineno", 0))))
    return _on_line_trace

def _ensure_mon_tool_id() -> int | None:
    if _MON is None:
        return None
    if isinstance(cur := _STATE["tid"], int):
        return cur
    for tid in (3, 4, 2, 5):
        try:
            if _MON.get_tool(tid) is None:
                _MON.use_tool_id(tid, "nk_sbfl_pass_cov")
                _MON.register_callback(tid, _MON.events.LINE, _on_line_mon)
                _STATE["tid"] = tid
                return tid
        except ValueError:
            continue
    return None

def _reset_test_buffer(nodeid: str = "", *, setup_ok: bool = False) -> None:
    _ACTIVE_LINES.clear()
    _STATE.update({"item_id": nodeid, "setup_ok": setup_ok, "recorded": False})

def _start_tracing(restart: bool = False) -> None:
    if _PREFER_SETTRACE and sys.gettrace() is None:
        sys.settrace(_on_line_trace)
        _STATE["use_trace"] = True
        return
    if (tid := _ensure_mon_tool_id()) is not None and _MON is not None:
        _MON.set_events(tid, _MON.events.LINE)
        if restart and callable(restart_fn := getattr(_MON, "restart_events", None)):
            restart_fn()
        _STATE["use_trace"] = False
        return
    if sys.gettrace() is None:
        sys.settrace(_on_line_trace)
        _STATE["use_trace"] = True

def _stop_tracing() -> None:
    if isinstance(tid := _STATE["tid"], int) and _MON is not None:
        _MON.set_events(tid, 0)
    if _STATE.get("use_trace"):
        sys.settrace(None)
        _STATE["use_trace"] = False

def _record_item(passed: bool) -> None:
    if _STATE.get("recorded"):
        return
    _STATE["recorded"] = True
    stmts = sorted(f"{rel}:{lno}" for rel, lno in _ACTIVE_LINES)
    if nodeid := str(_STATE.get("item_id") or ""):
        _RECORDS.append({"test_id": nodeid, "passed": passed, "executed_statements": stmts})
    if passed:
        for rel, lno in _ACTIVE_LINES:
            key = f"{rel}::{lno}"
            _COUNTS[key] = _COUNTS.get(key, 0) + 1
    _ACTIVE_LINES.clear()
    _STATE.update({"item_id": "", "setup_ok": False})

def pytest_collection_modifyitems(items: list[object]) -> None:
    if _SELECTED_FILTER:
        items[:] = [it for it in items if getattr(it, "nodeid", "") in _SELECTED_FILTER]

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item: object) -> object:
    _reset_test_buffer(getattr(item, "nodeid", ""), setup_ok=False)
    _start_tracing(restart=True)
    try:
        outcome = yield
    finally:
        _stop_tracing()
    excinfo = getattr(outcome, "excinfo", None)
    if excinfo is None:
        _STATE["setup_ok"] = True
    elif getattr(excinfo[0], "__name__", "") not in ("Skipped", "XFailed"):
        _record_item(False)

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item: object) -> object:
    cur_id = getattr(item, "nodeid", "")
    if _STATE.get("item_id") != cur_id:
        _reset_test_buffer(cur_id, setup_ok=True)
        _start_tracing(restart=True)
    else:
        _start_tracing(restart=False)
    try:
        outcome = yield
    finally:
        _stop_tracing()
    excinfo = getattr(outcome, "excinfo", None)
    if excinfo is None:
        if _STATE.get("setup_ok", True):
            _record_item(True)
    elif getattr(excinfo[0], "__name__", "") not in ("Skipped", "XFailed"):
        _record_item(False)

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item: object) -> object:
    _stop_tracing()
    try:
        yield
    finally:
        _stop_tracing()
        _reset_test_buffer("", setup_ok=False)

def pytest_sessionfinish(session: object, exitstatus: int) -> None:
    _stop_tracing()
    _ACTIVE_LINES.clear()
    if isinstance(tid := _STATE["tid"], int) and _MON is not None:
        try:
            _MON.free_tool_id(tid)
        except ValueError:
            pass
        _STATE["tid"] = None
    for path_str, data_obj in ((_OUT_JSON, _COUNTS), *([(_RECORDS_JSON, _RECORDS)] if _RECORDS_JSON else [])):
        tmp_p = f"{path_str}.tmp"
        with open(tmp_p, "w", encoding="utf-8") as fh:
            json.dump(data_obj, fh)
        os.replace(tmp_p, path_str)
'''


def _build_pass_cov_plugin_source(
    exec_root_posix: str, norm_hint_name: Optional[str], out_json_posix: str, *,
    prefer_settrace: bool = False, records_json_posix: Optional[str] = None,
    selected_nodeids: Optional[Sequence[str]] = None,
) -> str:
    """Genera il sorgente Python del plugin pytest temporaneo (setup + call, sys.monitoring/settrace)."""
    nodeids_tuple = tuple(selected_nodeids) if selected_nodeids else ()
    return (
        _PLUGIN_TEMPLATE.replace("__EXEC_ROOT__", repr(exec_root_posix))
        .replace("__HINT_RAW__", repr(norm_hint_name))
        .replace("__OUT_JSON__", repr(out_json_posix))
        .replace("__RECORDS_JSON__", repr(records_json_posix))
        .replace("__SELECTED_NODEIDS__", repr(nodeids_tuple))
        .replace("__PREFER_SETTRACE__", repr(bool(prefer_settrace)))
    )


def _parse_pass_counts_json(out_json: Path) -> Optional[Dict[Tuple[str, int], int]]:
    """Converte il JSON prodotto dal plugin in dizionario {(path_o_basename, line): count}."""
    if not out_json.exists():
        return None
    try:
        raw = json.loads(out_json.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    counts: Dict[Tuple[str, int], int] = {}
    for raw_key, raw_val in raw.items():
        if not isinstance(raw_key, str) or "::" not in raw_key:
            continue
        rel_part, lno_part = raw_key.rsplit("::", 1)
        try:
            lineno, cnt = int(lno_part), int(raw_val)
        except (TypeError, ValueError):
            continue
        if cnt <= 0 or lineno <= 0:
            continue
        rel_posix = rel_part.replace("\\", "/")
        counts[(rel_posix, lineno)] = cnt
        bname = Path(rel_posix).name
        if bname and bname != rel_posix:
            counts[(bname, lineno)] = max(counts.get((bname, lineno), 0), cnt)
    return counts


def _parse_coverage_records_json(records_json: Path) -> Optional[List[CoverageRecord]]:
    """Converte il JSON dei record per-test in lista di CoverageRecord strict."""
    if not records_json.exists():
        return None
    try:
        raw = json.loads(records_json.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, list):
        return None
    records: List[CoverageRecord] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        test_id, passed, stmts = item.get("test_id"), item.get("passed"), item.get("executed_statements")
        if isinstance(test_id, str) and isinstance(passed, bool) and isinstance(stmts, list):
            records.append(CoverageRecord(test_id=test_id, passed=passed, executed_statements=[str(s) for s in stmts if isinstance(s, str)]))
    return records


def _select_pytest_cli_targets(selected: Sequence[str]) -> Tuple[List[str], Optional[Sequence[str]]]:
    """Restituisce i target CLI compatti evitando il limite CreateProcess su suite grandi."""
    if sum(len(item) + 1 for item in selected) < 8000:
        return list(selected), None
    return list(dict.fromkeys(item.split("::", 1)[0] for item in selected)), selected


def _run_plugin_pass_fail_cov(
    selected: Sequence[str], exec_root: Path, run_fn: Any, norm_hint_name: Optional[str],
    timeout_sec: float, *, prefer_settrace: bool = False,
) -> Tuple[Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]]:
    """Esegue pytest con il plugin temporaneo raccogliendo conteggi n_ep e CoverageRecord."""
    cli_targets, nodeid_filter = _select_pytest_cli_targets(selected)
    with tempfile.TemporaryDirectory(prefix="nk_sbfl_mon_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        bt_dir, out_json, rec_json = tmp_path / "bt", tmp_path / "pass_line_counts.json", tmp_path / "coverage_records.json"
        plugin_src = _build_pass_cov_plugin_source(
            exec_root.resolve().as_posix(), norm_hint_name, out_json.resolve().as_posix(),
            prefer_settrace=prefer_settrace, records_json_posix=rec_json.resolve().as_posix(), selected_nodeids=nodeid_filter,
        )
        (tmp_path / "nk_pass_cov_plugin.py").write_text(plugin_src, encoding="utf-8")
        cmd = [
            sys.executable, "-B", "-m", "pytest", *cli_targets, "-q", "--no-header",
            "-p", "no:cacheprovider", "-p", "nk_pass_cov_plugin", f"--basetemp={bt_dir.as_posix()}",
        ]
        sub_env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": f"{tmp_path}{os.pathsep}{exec_root}"}
        run_fn(cmd=cmd, cwd=str(exec_root), timeout=max(5.0, float(timeout_sec)), env=sub_env)
        return _parse_pass_counts_json(out_json), _parse_coverage_records_json(rec_json)


def _run_plugin_pass_cov(
    selected: Sequence[str], exec_root: Path, run_fn: Any, norm_hint_name: Optional[str],
    timeout_sec: float, *, prefer_settrace: bool = False,
) -> Optional[Dict[Tuple[str, int], int]]:
    """Esegue pytest con il plugin temporaneo sys.monitoring / sys.settrace."""
    counts, _ = _run_plugin_pass_fail_cov(
        selected, exec_root, run_fn, norm_hint_name, timeout_sec, prefer_settrace=prefer_settrace,
    )
    return counts


def _format_hint_filename(norm_hint: Optional[str]) -> Optional[str]:
    """Normalizza norm_hint aggiungendo .py se privo di suffisso."""
    norm = normalize_rel_hint(norm_hint)
    return None if not norm else (norm if norm.endswith(".py") else f"{norm}.py")


def _limit_selected_tests(selected: List[str], max_tests: int = 0) -> List[str]:
    """Applica un eventuale tetto esplicito richiesto dal chiamante."""
    return selected[:max_tests] if max_tests > 0 else selected


def collect_passed_lines_batched(
    passed_test_names: Sequence[str], exec_root: Path, run_fn: Any, *,
    target_file_hint: Optional[str] = None, timeout_sec: float = 30.0, max_tests: int = 0,
) -> Optional[Dict[Tuple[str, int], int]]:
    """Esegue un solo processo pytest batched con sys.monitoring per calcolare n_ep."""
    selected = _limit_selected_tests([t for t in passed_test_names if isinstance(t, str) and t.strip()], max_tests)
    if not selected:
        return {}
    return _run_plugin_pass_cov(selected, exec_root, run_fn, normalize_rel_hint(target_file_hint), timeout_sec, prefer_settrace=False)


def collect_coverage_records_batched(
    test_names: Sequence[str], exec_root: Path, run_fn: Any, *,
    target_file_hint: Optional[str] = None, timeout_sec: float = 30.0, prefer_settrace: bool = False,
) -> Tuple[Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]]:
    """Raccoglie copertura pass/fail batched su tutti i test senza troncamenti."""
    selected = [t for t in test_names if isinstance(t, str) and t.strip()]
    if not selected:
        return {}, []
    return _run_plugin_pass_fail_cov(selected, exec_root, run_fn, normalize_rel_hint(target_file_hint), timeout_sec, prefer_settrace=prefer_settrace)


class CoverageMatrix:
    """Matrice binaria di copertura A e vettore degli esiti e."""

    def __init__(self, statements: Sequence[str], test_ids: Sequence[str], matrix: Sequence[Sequence[int]], outcomes: Sequence[int]) -> None:
        if len(test_ids) != len(matrix) or len(test_ids) != len(outcomes):
            raise ValueError(f"Row mismatch: test_ids={len(test_ids)}, matrix={len(matrix)}, outcomes={len(outcomes)}")
        num_cols = len(statements)
        for idx, row in enumerate(matrix):
            if len(row) != num_cols:
                raise ValueError(f"Column mismatch in row {idx}: expected {num_cols}, got {len(row)}")
            for val in row:
                if val not in (0, 1):
                    raise ValueError(f"Matrix elements must be binary (0 or 1), found {val}")
        for out in outcomes:
            if out not in (0, 1):
                raise ValueError(f"Outcome elements must be binary (0=PASS, 1=FAIL), found {out}")
        self._statements, self._test_ids = list(statements), list(test_ids)
        self._matrix, self._outcomes = [list(r) for r in matrix], list(outcomes)
        self._stmt_to_col: Dict[str, int] = {stmt: i for i, stmt in enumerate(self._statements)}
        self._test_to_row: Dict[str, int] = {t_id: i for i, t_id in enumerate(self._test_ids)}

    @property
    def statements(self) -> List[str]: return list(self._statements)
    @property
    def test_ids(self) -> List[str]: return list(self._test_ids)
    @property
    def num_tests(self) -> int: return len(self._test_ids)
    @property
    def num_statements(self) -> int: return len(self._statements)
    @property
    def matrix(self) -> List[List[int]]: return [list(r) for r in self._matrix]
    @property
    def outcomes(self) -> List[int]: return list(self._outcomes)

    @classmethod
    def from_records(cls, records: Sequence[CoverageRecord]) -> CoverageMatrix:
        """Costruisce la matrice di copertura dai CoverageRecord forniti."""
        all_stmts = {s for rec in records for s in rec.executed_statements}
        statements = sorted(all_stmts)
        stmt_to_idx = {stmt: idx for idx, stmt in enumerate(statements)}
        matrix: List[List[int]] = []
        for rec in records:
            row = [0] * len(statements)
            for stmt in rec.executed_statements:
                if stmt in stmt_to_idx:
                    row[stmt_to_idx[stmt]] = 1
            matrix.append(row)
        return cls(statements=statements, test_ids=[rec.test_id for rec in records], matrix=matrix, outcomes=[1 if not rec.passed else 0 for rec in records])

    def get_spectrum(self, statement: str) -> SpectrumCounts:
        """Calcola (n_ef, n_ep, n_nf, n_np) per una specifica istruzione."""
        if statement not in self._stmt_to_col:
            raise KeyError(f"Statement '{statement}' not found in coverage matrix")
        col_idx = self._stmt_to_col[statement]
        n_ef = n_ep = n_nf = n_np = 0
        for row_idx in range(self.num_tests):
            executed, failed = self._matrix[row_idx][col_idx] == 1, self._outcomes[row_idx] == 1
            if executed and failed:
                n_ef += 1
            elif executed and not failed:
                n_ep += 1
            elif not executed and failed:
                n_nf += 1
            else:
                n_np += 1
        return SpectrumCounts(n_ef=n_ef, n_ep=n_ep, n_nf=n_nf, n_np=n_np)


class SBFLEngine:
    """Orchestratore per la diagnostica Spectrum-Based Fault Localization."""

    def __init__(self, alpha: float = 2.0, cc_gamma: float = 0.5) -> None:
        self.alpha, self.cc_gamma = alpha, cc_gamma

    def analyze(self, matrix: CoverageMatrix, def_use_weights: Optional[Dict[str, float]] = None) -> List[SBFLScore]:
        """Calcola tutte le metriche SBFL e restituisce la classifica ordinata."""
        weights, scores = def_use_weights or {}, []
        for stmt in matrix.statements:
            spectrum = matrix.get_spectrum(stmt)
            och = calculate_ochiai(spectrum)
            tar = calculate_tarantula(spectrum)
            dst = calculate_dstar(spectrum, alpha=self.alpha)
            cal_och = calibrate_coincidental_correctness(spectrum=spectrum, def_use_weight=weights.get(stmt, 0.0), gamma=self.cc_gamma)
            scores.append(SBFLScore(statement=stmt, ochiai=round(och, 6), tarantula=round(tar, 6), dstar=round(dst, 6), calibrated_ochiai=round(cal_och, 6), spectrum=spectrum, rank=1))
        scores.sort(key=lambda x: (x.calibrated_ochiai, x.ochiai, x.dstar), reverse=True)
        return [SBFLScore(statement=s.statement, ochiai=s.ochiai, tarantula=s.tarantula, dstar=s.dstar, calibrated_ochiai=s.calibrated_ochiai, spectrum=s.spectrum, rank=rank_idx) for rank_idx, s in enumerate(scores, start=1)]

    def generate_diagnostic_payload(
        self, ranked_scores: Sequence[SBFLScore], flaky_filtered_count: int = 0, top_k: int = 3,
    ) -> OchiaiDiagnosticPayload:
        """Genera il payload diagnostico compatto garantito sotto 80 token."""
        if not ranked_scores:
            return OchiaiDiagnosticPayload(top_fault="NONE:0", ochiai_score=0.0, spectrum_tuple=(0, 0, 0, 0), top_candidates=[], flaky_filtered_count=flaky_filtered_count)
        top_item = ranked_scores[0]
        spec = top_item.spectrum
        spec_tuple = (spec.n_ef, spec.n_ep, spec.n_nf, spec.n_np)
        payload = OchiaiDiagnosticPayload(
            top_fault=top_item.statement, ochiai_score=top_item.ochiai, spectrum_tuple=spec_tuple,
            top_candidates=[(item.statement, item.ochiai) for item in ranked_scores[:top_k]], flaky_filtered_count=flaky_filtered_count,
        )
        if payload.estimate_token_count() > SBFL_MAX_TOKEN_BUDGET:
            payload = OchiaiDiagnosticPayload(top_fault=top_item.statement, ochiai_score=top_item.ochiai, spectrum_tuple=spec_tuple, top_candidates=[(top_item.statement, top_item.ochiai)], flaky_filtered_count=flaky_filtered_count)
        return payload


def _extract_file_def_use_maps(src_text: str) -> Tuple[Dict[int, Set[str]], Dict[int, Set[str]]]:
    """Estrae definizioni (Store/arg) e usi (Load) per riga tramite AST Python."""
    defs_by_line, uses_by_line = {}, {}
    try:
        tree = ast.parse(src_text)
    except (SyntaxError, ValueError):
        return defs_by_line, uses_by_line
    for node in ast.walk(tree):
        lno = int(getattr(node, "lineno", 0) or 0)
        if lno <= 0:
            continue
        if isinstance(node, ast.Name):
            (defs_by_line if isinstance(node.ctx, ast.Store) else uses_by_line).setdefault(lno, set()).add(node.id)
        elif isinstance(node, ast.arg) and node.arg:
            defs_by_line.setdefault(lno, set()).add(node.arg)
    return defs_by_line, uses_by_line


def _score_stmt_def_use(
    lno: int, t_lines: Set[int], t_vars: Set[str], defs_m: Dict[int, Set[str]], uses_m: Dict[int, Set[str]],
) -> float:
    l_defs, l_uses = defs_m.get(lno, set()), uses_m.get(lno, set())
    if lno in t_lines and (l_defs or l_uses):
        return 1.0
    s_defs, s_uses = len(l_defs & t_vars), len(l_uses & t_vars)
    if s_defs > 0:
        return round(min(1.0, 0.6 + 0.2 * s_defs + 0.1 * s_uses), 6)
    return round(min(1.0, 0.3 + 0.15 * s_uses), 6) if s_uses > 0 else (0.1 if l_defs else 0.0)


def compute_ast_def_use_weights(
    records: Sequence[CoverageRecord], search_roots: Sequence[Optional[Path]],
    preferred_locations: Optional[Sequence[Tuple[str, int]]] = None,
) -> Dict[str, float]:
    """Calcola pesi Def-Use AST [0.0..1.0] rispetto alle righe di fallimento/traceback."""
    stmts_by_file: Dict[str, List[Tuple[str, int]]] = {}
    fail_lines: Dict[str, Set[int]] = {}
    for rec in records:
        for stmt in rec.executed_statements:
            fpath, lno = split_stmt(stmt)
            stmts_by_file.setdefault(fpath, []).append((stmt, lno))
            if not rec.passed:
                fail_lines.setdefault(fpath, set()).add(lno)
    weights, prefs = {}, list(preferred_locations or ())
    for fpath, entries in stmts_by_file.items():
        if not (src_text := _resolve_slice_source_text(fpath, search_roots)):
            continue
        defs_m, uses_m = _extract_file_def_use_maps(src_text)
        if not defs_m and not uses_m:
            continue
        t_lines = {int(pl) for pf, pl in prefs if matches_rel_hint(fpath, normalize_rel_hint(pf))} or set(fail_lines.get(fpath, ()))
        t_vars = {v for ln in t_lines for v in (defs_m.get(ln, set()) | uses_m.get(ln, set()))}
        for stmt, lno in entries:
            if (w := _score_stmt_def_use(lno, t_lines, t_vars, defs_m, uses_m)) > 0.0:
                weights[stmt] = w
    return weights


def _score_matches_pref(score: SBFLScore, pref_file: str, pref_line: int) -> bool:
    """Confronta uno SBFLScore con un frame di traceback relpath-aware su Windows."""
    s_file, s_line = split_stmt(score.statement)
    return s_line == pref_line and matches_rel_hint(s_file, normalize_rel_hint(pref_file))


def _pick_top_score_with_traceback(ranked: Sequence[SBFLScore], preferred_locations: Sequence[Tuple[str, int]]) -> SBFLScore:
    """Seleziona il top SBFLScore preferendo il frame traceback in caso di parita."""
    top = ranked[0]
    top_key = (top.calibrated_ochiai, top.ochiai, top.dstar)
    tied = [s for s in ranked if (s.calibrated_ochiai, s.ochiai, s.dstar) == top_key]
    if len(tied) <= 1 or not preferred_locations:
        return top
    for pref_file, pref_line in preferred_locations:
        for cand in tied:
            if _score_matches_pref(cand, pref_file, pref_line):
                return cand
    return top


def _reorder_ranked_with_preferred(ranked: List[SBFLScore], preferred_locations: Sequence[Tuple[str, int]]) -> List[SBFLScore]:
    if not ranked or not preferred_locations:
        return ranked
    chosen = _pick_top_score_with_traceback(ranked, preferred_locations)
    if chosen is ranked[0]:
        return ranked
    reordered = [chosen, *(s for s in ranked if s is not chosen)]
    return [SBFLScore(statement=s.statement, ochiai=s.ochiai, tarantula=s.tarantula, dstar=s.dstar, calibrated_ochiai=s.calibrated_ochiai, spectrum=s.spectrum, rank=idx) for idx, s in enumerate(reordered, start=1)]


def rank_bridge_coverage(
    records: Sequence[CoverageRecord], norm_hint: Optional[str] = None, preferred_locations: Optional[Sequence[Tuple[str, int]]] = None,
    *, search_roots: Optional[Sequence[Optional[Path]]] = None,
) -> Tuple[Optional[SBFLScore], List[SBFLScore], OchiaiDiagnosticPayload]:
    """Costruisce CoverageMatrix e classifica con SBFLEngine + pesi AST Def-Use scegliendo il guasto top."""
    filtered = [CoverageRecord(test_id=rec.test_id, passed=rec.passed, executed_statements=[stmt for stmt in rec.executed_statements if stmt_matches_hint(stmt, norm_hint)]) for rec in records]
    matrix, engine = CoverageMatrix.from_records(filtered), SBFLEngine()
    if matrix.num_statements == 0:
        return None, [], engine.generate_diagnostic_payload([])
    weights = compute_ast_def_use_weights(filtered, search_roots or (), preferred_locations) if search_roots else None
    ranked = _reorder_ranked_with_preferred(engine.analyze(matrix, def_use_weights=weights), preferred_locations or ())
    return ranked[0], ranked, engine.generate_diagnostic_payload(ranked)


def _append_unique(items: Optional[List[str]], val: str) -> None:
    if items is not None and val and val not in items:
        items.append(val)


def _extract_nodeid_for_tag(clean_line: str, tag: str) -> Optional[str]:
    if tag not in clean_line:
        return None
    cand = clean_line.split(tag, 1)[0].strip()
    return cand if "::" in cand else None


def _classify_pytest_line(
    clean_line: str, passed_tests: List[str], failed_tests: List[str], *,
    skipped_tests: Optional[List[str]] = None, xfailed_tests: Optional[List[str]] = None, error_tests: Optional[List[str]] = None,
) -> None:
    """Classifica una riga verbose di pytest in PASSED, FAILED, SKIPPED, XFAIL, XPASS o ERROR."""
    for tag, tgt in ((" PASSED", passed_tests), (" FAILED", failed_tests), (" SKIPPED", skipped_tests), (" XFAIL", xfailed_tests), (" XPASS", passed_tests)):
        if (tname := _extract_nodeid_for_tag(clean_line, tag)) is not None:
            _append_unique(tgt, tname)
            return
    if (tname := _extract_nodeid_for_tag(clean_line, " ERROR")) is not None:
        _append_unique(failed_tests, tname)
        _append_unique(error_tests, tname)


def _extract_error_header(lines: Sequence[str]) -> Tuple[str, str]:
    """Estrae tipo e messaggio dell'ultima riga 'E   ' del traceback pytest."""
    for line in reversed(lines):
        line_str = line.strip()
        if line_str.startswith(("E   ", "E:  ")):
            err_content = line_str[4:].strip()
            if ":" in err_content:
                parts = err_content.split(":", 1)
                return parts[0].strip(), parts[1].strip()
            return "AssertionError", err_content
    return "TestFailure", "Test failed"


def _is_frame_boundary(line_str: str) -> bool:
    """Riconosce separatori di sezione o righe esito test pytest."""
    return line_str.startswith(("___", "_ _ _", "===")) or line_str.endswith((" PASSED", " FAILED", " ERROR", " SKIPPED", " XFAIL", " XPASS"))
