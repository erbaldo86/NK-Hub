# [ROLE]: Pytest pass/fail line-coverage plugin generator and batched SBFL runner.
"""Template plugin pytest sys.monitoring/settrace e raccolta batched CoverageRecord per SBFL."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.sbfl_pytest_bridge import (
    CoverageRecord,
    _ensure_staging_pkg,
    normalize_rel_hint,
)

_ensure_staging_pkg(Path(__file__).resolve().parent)

_PLUGIN_TEMPLATE = r"""from __future__ import annotations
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
_STATE: dict[str, object] = {
    "tid": None,
    "use_trace": False,
    "item_id": "",
    "setup_ok": False,
    "recorded": False,
}

def _is_ignored_test_file(rel_posix: str) -> bool:
    base = os.path.basename(rel_posix).lower()
    return base == "conftest.py" or base.startswith("test_") or base.endswith("_test.py")

def _matches_hint_path(rel_posix: str, hint_name: str) -> bool:
    rel_low = rel_posix.lower()
    if "/" in hint_name:
        return rel_low == hint_name or rel_low.endswith("/" + hint_name)
    return os.path.basename(rel_low) == hint_name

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
    bad_hint = _HINT_NAME is not None and not _matches_hint_path(rel, _HINT_NAME)
    ignored_test = _HINT_NAME is None and _is_ignored_test_file(rel)
    if rel == "." or rel.startswith("..") or bad_hint or ignored_test:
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
    out_targets: list[tuple[str, object]] = [(_OUT_JSON, _COUNTS)]
    if _RECORDS_JSON:
        out_targets.append((_RECORDS_JSON, _RECORDS))
    for path_str, data_obj in out_targets:
        tmp_p = f"{path_str}.tmp"
        with open(tmp_p, "w", encoding="utf-8") as fh:
            json.dump(data_obj, fh)
        os.replace(tmp_p, path_str)
"""


def _build_pass_cov_plugin_source(
    exec_root_posix: str,
    norm_hint_name: Optional[str],
    out_json_posix: str,
    *,
    prefer_settrace: bool = False,
    records_json_posix: Optional[str] = None,
    selected_nodeids: Optional[Sequence[str]] = None,
) -> str:
    """Genera il sorgente Python del plugin pytest temporaneo (setup + call, monitoring/trace)."""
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
        test_id, passed, stmts = (
            item.get("test_id"),
            item.get("passed"),
            item.get("executed_statements"),
        )
        if isinstance(test_id, str) and isinstance(passed, bool) and isinstance(stmts, list):
            records.append(
                CoverageRecord(
                    test_id=test_id,
                    passed=passed,
                    executed_statements=[str(s) for s in stmts if isinstance(s, str)],
                )
            )
    return records


def _select_pytest_cli_targets(
    selected: Sequence[str],
) -> Tuple[List[str], Optional[Sequence[str]]]:
    """Restituisce i target CLI compatti evitando il limite CreateProcess su suite grandi."""
    if sum(len(item) + 1 for item in selected) < 8000:
        return list(selected), None
    return list(dict.fromkeys(item.split("::", 1)[0] for item in selected)), selected


def _run_plugin_pass_fail_cov(
    selected: Sequence[str],
    exec_root: Path,
    run_fn: Any,
    norm_hint_name: Optional[str],
    timeout_sec: float,
    *,
    prefer_settrace: bool = False,
) -> Tuple[Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]]:
    """Esegue pytest con il plugin temporaneo raccogliendo conteggi n_ep e CoverageRecord."""
    cli_targets, nodeid_filter = _select_pytest_cli_targets(selected)
    with tempfile.TemporaryDirectory(prefix="nk_sbfl_mon_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        bt_dir, out_json, rec_json = (
            tmp_path / "bt",
            tmp_path / "pass_line_counts.json",
            tmp_path / "coverage_records.json",
        )
        plugin_src = _build_pass_cov_plugin_source(
            exec_root.resolve().as_posix(),
            norm_hint_name,
            out_json.resolve().as_posix(),
            prefer_settrace=prefer_settrace,
            records_json_posix=rec_json.resolve().as_posix(),
            selected_nodeids=nodeid_filter,
        )
        (tmp_path / "nk_pass_cov_plugin.py").write_text(plugin_src, encoding="utf-8")
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            *cli_targets,
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            "-p",
            "nk_pass_cov_plugin",
            f"--basetemp={bt_dir.as_posix()}",
        ]
        sub_env = {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": f"{tmp_path}{os.pathsep}{exec_root}",
        }
        run_fn(cmd=cmd, cwd=str(exec_root), timeout=max(5.0, float(timeout_sec)), env=sub_env)
        return _parse_pass_counts_json(out_json), _parse_coverage_records_json(rec_json)


def _run_plugin_pass_cov(
    selected: Sequence[str],
    exec_root: Path,
    run_fn: Any,
    norm_hint_name: Optional[str],
    timeout_sec: float,
    *,
    prefer_settrace: bool = False,
) -> Optional[Dict[Tuple[str, int], int]]:
    """Esegue pytest con il plugin temporaneo sys.monitoring / sys.settrace."""
    counts, _ = _run_plugin_pass_fail_cov(
        selected,
        exec_root,
        run_fn,
        norm_hint_name,
        timeout_sec,
        prefer_settrace=prefer_settrace,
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
    passed_test_names: Sequence[str],
    exec_root: Path,
    run_fn: Any,
    *,
    target_file_hint: Optional[str] = None,
    timeout_sec: float = 30.0,
    max_tests: int = 0,
) -> Optional[Dict[Tuple[str, int], int]]:
    """Esegue un solo processo pytest batched con sys.monitoring per calcolare n_ep."""
    selected = _limit_selected_tests(
        [t for t in passed_test_names if isinstance(t, str) and t.strip()], max_tests
    )
    if not selected:
        return {}
    return _run_plugin_pass_cov(
        selected,
        exec_root,
        run_fn,
        normalize_rel_hint(target_file_hint),
        timeout_sec,
        prefer_settrace=False,
    )


def collect_coverage_records_batched(
    test_names: Sequence[str],
    exec_root: Path,
    run_fn: Any,
    *,
    target_file_hint: Optional[str] = None,
    timeout_sec: float = 30.0,
    prefer_settrace: bool = False,
) -> Tuple[Optional[Dict[Tuple[str, int], int]], Optional[List[CoverageRecord]]]:
    """Raccoglie copertura pass/fail batched su tutti i test senza troncamenti."""
    selected = [t for t in test_names if isinstance(t, str) and t.strip()]
    if not selected:
        return {}, []
    return _run_plugin_pass_fail_cov(
        selected,
        exec_root,
        run_fn,
        normalize_rel_hint(target_file_hint),
        timeout_sec,
        prefer_settrace=prefer_settrace,
    )


__all__ = [
    "_PLUGIN_TEMPLATE",
    "_build_pass_cov_plugin_source",
    "_format_hint_filename",
    "_limit_selected_tests",
    "_parse_coverage_records_json",
    "_parse_pass_counts_json",
    "_run_plugin_pass_cov",
    "_run_plugin_pass_fail_cov",
    "_select_pytest_cli_targets",
    "collect_coverage_records_batched",
    "collect_passed_lines_batched",
]
