# -*- coding: utf-8 -*-
# [ROLE]: Parallel NVMe worker coverage combiner, pre-parser, and compact JSON report emitter.
"""Analisi coverage parallela per worker NVMe ed emissione report JSON compatto."""

from __future__ import annotations

import concurrent.futures
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import is_reparse_entry

_COV_CFG_NAMES: Tuple[str, ...] = (".coveragerc", "pyproject.toml", "setup.cfg", "tox.ini")
_COV_SOURCE_CANDIDATES = ("src_app", "backend", "backend/src", "src", "app", "scripts")
_NumTuple = Tuple[int, int, int, int, int, int, int, int]
_ChunkEntry = Tuple[str, str, Any]


def _dir_has_py_files(path: Path) -> bool:
    """Restituisce True se path contiene almeno un file .py ignorando
    __pycache__ e reparse point.
    """
    if not path.is_dir() or is_reparse_entry(path):
        return False
    for walk_root, dirs, files in os.walk(path, followlinks=False):
        wp = Path(walk_root)
        dirs[:] = [d for d in dirs if d != "__pycache__" and not is_reparse_entry(wp / d)]
        for fn in files:
            if fn.endswith(".py") and not is_reparse_entry(wp / fn):
                return True
    return False


def _resolve_safe_backend_subdir(ws: Path, clean: str) -> Optional[Path]:
    cur, ws_res = ws, ws.resolve()
    for part in clean.split("/"):
        cur = cur / part
        if is_reparse_entry(cur):
            return None
    try:
        return cur if cur.resolve().is_relative_to(ws_res) else None
    except OSError:
        return None


def _read_nk_project_backend_dir(ws: Path) -> Optional[str]:
    cfg_p = ws / "nk_project.json"
    if not cfg_p.is_file() or is_reparse_entry(cfg_p):
        return None
    try:
        data = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(raw_bd := data.get("backend_dir"), str):
        return None
    clean = raw_bd.strip().replace("\\", "/").strip("/")
    if (
        not clean
        or ":" in clean
        or "\x00" in clean
        or any(p in ("", ".", "..") for p in clean.split("/"))
    ):
        return None
    sub = _resolve_safe_backend_subdir(ws, clean)
    return clean if (sub is not None and _dir_has_py_files(sub)) else None


def resolve_coverage_source(workspace_root: Path) -> str:
    """Risolve il pacchetto sorgente coverage distinguendo Hub, nk_project.json e app esterne."""
    ws = Path(workspace_root)
    if (bd := _read_nk_project_backend_dir(ws)) is not None:
        return bd
    skills_dir = ws / ".agents" / "skills"
    if skills_dir.is_dir() and not is_reparse_entry(skills_dir):
        if (ws / "scripts").is_dir() and not is_reparse_entry(ws / "scripts"):
            return "scripts"
    for cand in _COV_SOURCE_CANDIDATES:
        if _dir_has_py_files(ws / cand):
            return cand
    return next(
        (c for c in _COV_SOURCE_CANDIDATES if (ws / c).is_dir() and not is_reparse_entry(ws / c)),
        "scripts",
    )


def _resolve_cov_config_file(mirror_dir: Path) -> Union[str, bool]:
    """Restituisce l'eventuale file configurazione coverage in mirror_dir oppure False."""
    for name in _COV_CFG_NAMES:
        cand = mirror_dir / name
        if cand.is_file():
            return str(cand)
    return False


def _nums_to_summary(nums: Any, has_arcs: bool) -> Dict[str, Any]:
    """Serializza Numbers con le stesse chiavi di JsonReporter.make_summary/make_branch_summary."""
    out: Dict[str, Any] = {
        "covered_lines": nums.n_executed,
        "num_statements": nums.n_statements,
        "percent_covered": nums.pc_covered,
        "percent_covered_display": nums.pc_covered_str,
        "missing_lines": nums.n_missing,
        "excluded_lines": nums.n_excluded,
        "percent_statements_covered": nums.pc_statements,
        "percent_statements_covered_display": nums.pc_statements_str,
    }
    if has_arcs:
        out.update(
            {
                "num_branches": nums.n_branches,
                "num_partial_branches": nums.n_partial_branches,
                "covered_branches": nums.n_executed_branches,
                "missing_branches": nums.n_missing_branches,
                "percent_branches_covered": nums.pc_branches,
                "percent_branches_covered_display": nums.pc_branches_str,
            }
        )
    return out


def _nums_tuple(nums: Any) -> _NumTuple:
    return (
        int(nums.precision),
        int(nums.n_files),
        int(nums.n_statements),
        int(nums.n_excluded),
        int(nums.n_missing),
        int(nums.n_branches),
        int(nums.n_partial_branches),
        int(nums.n_missing_branches),
    )


def _safe_close_cov_data(obj: Any) -> None:
    close_fn = getattr(obj, "close", None)
    if not callable(close_fn):
        return
    try:
        close_fn(force=True)
    except TypeError:
        close_fn()
    except OSError:
        return


def _close_cov_handles(*covs: Any) -> None:
    for cov in covs:
        if cov is None:
            continue
        _safe_close_cov_data(getattr(cov, "_data", None))
        for extra in list(getattr(cov, "_data_to_close", ())):
            _safe_close_cov_data(extra)


def _pick_file_reporter(wcov: Any, fname: str, cached_fr: Any) -> Any:
    """Restituisce il FileReporter pre-parsato o lo ricava da Coverage."""
    return wcov._get_file_reporter(fname) if cached_fr is None else cached_fr


def _eval_cov_analysis(
    wcov: Any,
    fname: str,
    fr: Any,
    cached_fr: Any,
    analysis_from_fr: Any,
    data: Any,
    precision: int,
) -> Any:
    """Calcola l'oggetto Analysis usando il fast-path da reporter in cache quando disponibile."""
    return (
        analysis_from_fr(data, precision, fr, fname)
        if (cached_fr is not None and analysis_from_fr is not None)
        else wcov._analyze(fname, file_reporter=fr)
    )


def _analyze_single_cov_entry(
    wcov: Any,
    fname: str,
    rel_name: str,
    ignore_errors: bool,
    not_py_exc: Any,
    cov_exc: Any,
    *,
    cached_fr: Any = None,
    analysis_from_fr: Any = None,
    data: Any = None,
    precision: int = 0,
    include_lines: bool = False,
) -> Optional[Tuple[Any, ...]]:
    fr = _pick_file_reporter(wcov, fname, cached_fr)
    try:
        analysis = _eval_cov_analysis(wcov, fname, fr, cached_fr, analysis_from_fr, data, precision)
    except not_py_exc:
        if getattr(fr, "should_be_python", lambda: True)() and not ignore_errors:
            raise
        return None
    except cov_exc:
        if not ignore_errors:
            raise
        return None
    nt = _nums_tuple(analysis.numbers)
    if include_lines:
        return (
            rel_name,
            nt,
            sorted(getattr(analysis, "executed", ()) or ()),
            sorted(getattr(analysis, "missing", ()) or ()),
        )
    return (rel_name, nt)


def _analyze_cov_chunk(
    entries: Sequence[_ChunkEntry],
    has_arcs: bool,
    config_file: Union[str, bool],
    include_lines: bool = False,
) -> List[Tuple[Any, ...]]:
    """Analizza un sottoinsieme di file sorgente su istanza Coverage in-memory."""
    if not entries:
        return []
    import coverage
    from coverage.exceptions import CoverageException, NotPython

    wcov = coverage.Coverage(data_file=None, config_file=config_file, branch=has_arcs)
    try:
        wcov._init()
        wdata = wcov.get_data()
        if has_arcs:
            wdata.add_arcs({fn: (data_seq or []) for fn, _rn, data_seq in entries})
        else:
            wdata.add_lines({fn: (data_seq or []) for fn, _rn, data_seq in entries})
        ignore_errors = bool(wcov.config.ignore_errors)
        return [
            item
            for fname, rel_name, _data_seq in entries
            if (
                item := _analyze_single_cov_entry(
                    wcov,
                    fname,
                    rel_name,
                    ignore_errors,
                    NotPython,
                    CoverageException,
                    include_lines=include_lines,
                )
            )
            is not None
        ]
    finally:
        _close_cov_handles(wcov)


def _filter_report_morfs(cov: Any) -> List[Tuple[Any, Any]]:
    """Applica report_include / report_omit come get_analysis_to_report."""
    from coverage.files import GlobMatcher, prep_patterns

    fr_morfs = cov._get_file_reporters(None)
    cfg = cov.config
    if cfg.report_include:
        inc = GlobMatcher(prep_patterns(cfg.report_include), "report_include")
        fr_morfs = [(fr, m) for fr, m in fr_morfs if inc.match(fr.filename)]
    if cfg.report_omit:
        omit = GlobMatcher(prep_patterns(cfg.report_omit), "report_omit")
        fr_morfs = [(fr, m) for fr, m in fr_morfs if not omit.match(fr.filename)]
    return fr_morfs


def _entry_file_size(entry: _ChunkEntry) -> int:
    try:
        return os.path.getsize(entry[0])
    except OSError:
        return 0


def _collect_source_py_files(src_dir: Path) -> List[str]:
    if not src_dir.is_dir() or is_reparse_entry(src_dir):
        return []
    return sorted(
        str(p) for p in src_dir.rglob("*.py") if p.is_file() and "__pycache__" not in p.parts
    )


def _preparse_single_fr(
    cov: Any, fp: str, fr_map: Dict[str, Any], cov_exc: Any, not_py: Any
) -> None:
    try:
        fr = cov._get_file_reporter(fp)
        fr.lines()
        fr.arcs()
        fr.exit_counts()
        fr.excluded_lines()
        fr_map[os.path.normcase(fr.filename)] = fr
    except (OSError, ValueError, cov_exc, not_py):
        return


def _preparse_file_reporters(
    cov: Any,
    py_files: Sequence[str],
    fr_map: Dict[str, Any],
    stop_ev: threading.Event,
    cov_exc: Any,
    not_py: Any,
) -> None:
    for fp in py_files:
        if stop_ev.is_set():
            return
        _preparse_single_fr(cov, fp, fr_map, cov_exc, not_py)


def start_coverage_preparse(
    mirror_dir: Path,
    cov_source: Optional[str] = None,
    *,
    parallel_threshold: int = 24,
) -> Optional[Dict[str, Any]]:
    """Avvia in background il pre-parsing AST dei FileReporter coverage durante gli shard pytest."""
    mods = None if os.environ.get("NK_COV_COMBINE_SERIAL", "") == "1" else _load_coverage_modules()
    if mods is None or mods[3] is None:
        return None
    cov_mod, cov_exc, _nums_cls, analysis_from_fr = mods
    eff_source = cov_source or "scripts"
    src_dir = mirror_dir / eff_source
    if len(py_files := _collect_source_py_files(src_dir)) < parallel_threshold:
        return None
    try:
        from coverage.exceptions import NotPython

        cov = cov_mod.Coverage(
            data_file=None,
            config_file=_resolve_cov_config_file(mirror_dir),
            source=[str(src_dir)],
            branch=True,
        )
        cov._init()
        cov.get_data()
    except (ImportError, OSError, ValueError, RuntimeError, cov_exc):
        return None
    fr_map: Dict[str, Any] = {}
    stop_ev = threading.Event()
    thr = threading.Thread(
        target=_preparse_file_reporters,
        args=(cov, py_files, fr_map, stop_ev, cov_exc, NotPython),
        daemon=True,
    )
    thr.start()
    return {
        "cov": cov,
        "fr_map": fr_map,
        "thread": thr,
        "stop_ev": stop_ev,
        "mirror_dir": str(mirror_dir),
        "eff_source": eff_source,
        "analysis_from_fr": analysis_from_fr,
        "consumed": False,
    }


def close_coverage_preparse(handle: Optional[Dict[str, Any]]) -> None:
    """Arresta in sicurezza un pre-parse coverage non consumato chiudendo gli handle."""
    if not isinstance(handle, dict) or handle.get("consumed"):
        return
    handle["consumed"] = True
    handle["stop_ev"].set()
    handle["thread"].join(timeout=5.0)
    _close_cov_handles(handle.get("cov"))


def _analyze_with_preparsed(
    cov: Any,
    fr_morfs: Sequence[Tuple[Any, Any]],
    fr_map: Mapping[str, Any],
    analysis_from_fr: Any,
) -> Optional[List[Tuple[str, _NumTuple]]]:
    from coverage.exceptions import CoverageException, NotPython

    data, precision, ignore_errors = (
        cov.get_data(),
        int(cov.config.precision),
        bool(cov.config.ignore_errors),
    )
    out: List[Tuple[str, _NumTuple]] = []
    for fr, _morf in fr_morfs:
        try:
            item = _analyze_single_cov_entry(
                cov,
                fr.filename,
                fr.relative_filename(),
                ignore_errors,
                NotPython,
                CoverageException,
                cached_fr=fr_map.get(os.path.normcase(fr.filename)),
                analysis_from_fr=analysis_from_fr,
                data=data,
                precision=precision,
            )
        except TypeError:
            return None
        if item is not None:
            out.append(item)
    return out


def _consume_matching_preparse(
    preparsed: Optional[Dict[str, Any]], mirror_dir: Path, eff_source: str
) -> Optional[Dict[str, Any]]:
    if not isinstance(preparsed, dict) or preparsed.get("consumed"):
        return None
    if preparsed.get("mirror_dir") != str(mirror_dir) or preparsed.get("eff_source") != eff_source:
        return None
    preparsed["consumed"] = True
    preparsed["thread"].join()
    return preparsed


def _run_chunked_analysis(
    entries: List[_ChunkEntry],
    has_arcs: bool,
    cfg_arg: Union[str, bool],
    parallel_threshold: int,
    include_lines: bool = False,
) -> List[Tuple[Any, ...]]:
    if len(entries) < parallel_threshold or os.environ.get("NK_COV_COMBINE_SERIAL", "") == "1":
        return _analyze_cov_chunk(entries, has_arcs, cfg_arg, include_lines=include_lines)
    n_w = min(6, max(2, os.cpu_count() or 2), len(entries))
    ordered = sorted(entries, key=_entry_file_size, reverse=True)
    chunks = [ordered[i::n_w] for i in range(n_w)]
    out: List[Tuple[Any, ...]] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=n_w) as pool:
        for part_res in pool.map(
            _analyze_cov_chunk, chunks, [has_arcs] * n_w, [cfg_arg] * n_w, [include_lines] * n_w
        ):
            out.extend(part_res)
    return out


def _load_coverage_modules() -> Optional[Tuple[Any, Any, Any, Any]]:
    try:
        import coverage as cov_mod
        from coverage.exceptions import CoverageException
        from coverage import results as _cov_results
    except ImportError:
        return None
    return (
        cov_mod,
        CoverageException,
        _cov_results.Numbers,
        getattr(_cov_results, "analysis_from_file_reporter", None),
    )


def _compute_analyzed_entries(
    cov: Any,
    fr_morfs: Sequence[Tuple[Any, Any]],
    cfg_arg: Union[str, bool],
    parallel_threshold: int,
    active_pre: Optional[Dict[str, Any]],
    include_lines: bool = False,
) -> List[Tuple[Any, ...]]:
    if active_pre is not None and not include_lines:
        pre_res = _analyze_with_preparsed(
            cov, fr_morfs, active_pre["fr_map"], active_pre["analysis_from_fr"]
        )
        if pre_res is not None:
            return pre_res
    data = cov.get_data()
    has_arcs = bool(data.has_arcs())
    entries: List[_ChunkEntry] = [
        (
            fr.filename,
            fr.relative_filename(),
            data.arcs(fr.filename) if has_arcs else data.lines(fr.filename),
        )
        for fr, _morf in fr_morfs
    ]
    return _run_chunked_analysis(
        entries, has_arcs, cfg_arg, parallel_threshold, include_lines=include_lines
    )


def _prepare_cov_for_reporting(cov: Any) -> None:
    prep = getattr(cov, "_prepare_data_for_reporting", None)
    if callable(prep):
        prep()


def fast_combine_worker_coverage(
    cov_parts_dir: Path,
    mirror_dir: Path,
    cov_json: Path,
    cov_source: Optional[str] = None,
    *,
    parallel_threshold: int = 24,
    preparsed: Optional[Dict[str, Any]] = None,
    include_lines: bool = False,
) -> bool:
    """Combina i file .coverage.w* in RAM, calcola le metriche in parallelo e scrive cov_json."""
    mods = _load_coverage_modules()
    if mods is None:
        close_coverage_preparse(preparsed)
        return False
    cov_mod, cov_exc, nums_cls, _affr = mods
    parts = (
        sorted(p for p in cov_parts_dir.glob(".coverage.w*") if p.is_file())
        if cov_parts_dir.is_dir()
        else []
    )
    if not parts:
        close_coverage_preparse(preparsed)
        return False
    eff_source = cov_source or "scripts"
    cfg_arg = _resolve_cov_config_file(mirror_dir)
    active_pre = _consume_matching_preparse(preparsed, mirror_dir, eff_source)
    cov: Any = active_pre["cov"] if active_pre is not None else None
    try:
        if cov is None:
            cov = cov_mod.Coverage(
                data_file=None,
                config_file=cfg_arg,
                source=[str(mirror_dir / eff_source)],
                branch=True,
            )
        cov.combine(data_paths=[str(p) for p in parts], strict=False, keep=False)
        _prepare_cov_for_reporting(cov)
        fr_morfs = _filter_report_morfs(cov)
        if not fr_morfs:
            return False
        has_arcs = bool(cov.get_data().has_arcs())
        analyzed = _compute_analyzed_entries(
            cov, fr_morfs, cfg_arg, parallel_threshold, active_pre, include_lines=include_lines
        )
        precision = int(cov.config.precision)
        if include_lines:
            files_out = {
                row[0]: {
                    "summary": _nums_to_summary(nums_cls(*row[1]), has_arcs),
                    "executed_lines": row[2],
                    "missing_lines": row[3],
                }
                for row in analyzed
            }
        else:
            files_out = {
                row[0]: {"summary": _nums_to_summary(nums_cls(*row[1]), has_arcs)}
                for row in analyzed
            }
        tot_nums = sum((nums_cls(*row[1]) for row in analyzed), nums_cls(precision=precision))
        payload = {
            "meta": {"format": 3, "branch_coverage": has_arcs},
            "files": files_out,
            "totals": _nums_to_summary(tot_nums, has_arcs),
        }
        cov_json.parent.mkdir(parents=True, exist_ok=True)
        cov_json.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        return cov_json.is_file()
    except (OSError, ValueError, RuntimeError, cov_exc):
        return False
    finally:
        close_coverage_preparse(preparsed)
        _close_cov_handles(cov)


__all__ = [
    "close_coverage_preparse",
    "fast_combine_worker_coverage",
    "resolve_coverage_source",
    "start_coverage_preparse",
]
