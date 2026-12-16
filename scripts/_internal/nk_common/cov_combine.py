# -*- coding: utf-8 -*-
"""Analisi coverage parallela per worker NVMe ed emissione report JSON compatto."""

from __future__ import annotations

import concurrent.futures
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import is_reparse_entry

_COV_CFG_NAMES: Tuple[str, ...] = (".coveragerc", "pyproject.toml", "setup.cfg", "tox.ini")
_COV_SOURCE_CANDIDATES = ("src_app", "backend", "backend/src", "src", "app", "scripts")
_NumTuple = Tuple[int, int, int, int, int, int, int, int]
_ChunkEntry = Tuple[str, str, Any]


def _dir_has_py_files(path: Path) -> bool:
    """Restituisce True se path contiene almeno un file .py ignorando __pycache__ e reparse point."""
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
    if not clean or ":" in clean or "\x00" in clean or any(p in ("", ".", "..") for p in clean.split("/")):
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
    return next((c for c in _COV_SOURCE_CANDIDATES if (ws / c).is_dir() and not is_reparse_entry(ws / c)), "scripts")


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
        out.update({
            "num_branches": nums.n_branches,
            "num_partial_branches": nums.n_partial_branches,
            "covered_branches": nums.n_executed_branches,
            "missing_branches": nums.n_missing_branches,
            "percent_branches_covered": nums.pc_branches,
            "percent_branches_covered_display": nums.pc_branches_str,
        })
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


def _analyze_single_cov_entry(
    wcov: Any, fname: str, rel_name: str, ignore_errors: bool, not_py_exc: Any, cov_exc: Any,
) -> Optional[Tuple[str, _NumTuple]]:
    fr = wcov._get_file_reporter(fname)
    try:
        analysis = wcov._analyze(fname, file_reporter=fr)
    except not_py_exc:
        if getattr(fr, "should_be_python", lambda: True)() and not ignore_errors:
            raise
        return None
    except cov_exc:
        if not ignore_errors:
            raise
        return None
    return (rel_name, _nums_tuple(analysis.numbers))


def _analyze_cov_chunk(
    entries: Sequence[_ChunkEntry], has_arcs: bool, config_file: Union[str, bool],
) -> List[Tuple[str, _NumTuple]]:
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
            if (item := _analyze_single_cov_entry(wcov, fname, rel_name, ignore_errors, NotPython, CoverageException)) is not None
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


def _run_chunked_analysis(
    entries: List[_ChunkEntry], has_arcs: bool, cfg_arg: Union[str, bool], parallel_threshold: int,
) -> List[Tuple[str, _NumTuple]]:
    if len(entries) < parallel_threshold or os.environ.get("NK_COV_COMBINE_SERIAL", "") == "1":
        return _analyze_cov_chunk(entries, has_arcs, cfg_arg)
    n_w = min(4, max(2, os.cpu_count() or 2), len(entries))
    chunks = [entries[i::n_w] for i in range(n_w)]
    out: List[Tuple[str, _NumTuple]] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=n_w) as pool:
        for part_res in pool.map(_analyze_cov_chunk, chunks, [has_arcs] * n_w, [cfg_arg] * n_w):
            out.extend(part_res)
    return out


def _load_coverage_modules() -> Optional[Tuple[Any, Any, Any]]:
    try:
        import coverage as cov_mod
        from coverage.exceptions import CoverageException
        from coverage.results import Numbers
    except ImportError:
        return None
    return cov_mod, CoverageException, Numbers


def fast_combine_worker_coverage(
    cov_parts_dir: Path, mirror_dir: Path, cov_json: Path, cov_source: Optional[str] = None,
    *, parallel_threshold: int = 24,
) -> bool:
    """Combina i file .coverage.w* in RAM, calcola le metriche in parallelo e scrive cov_json."""
    mods = _load_coverage_modules()
    if mods is None:
        return False
    cov_mod, cov_exc, nums_cls = mods
    parts = sorted(p for p in cov_parts_dir.glob(".coverage.w*") if p.is_file()) if cov_parts_dir.is_dir() else []
    if not parts:
        return False
    eff_source = cov_source or "scripts"
    cfg_arg = _resolve_cov_config_file(mirror_dir)
    cov: Any = None
    try:
        cov = cov_mod.Coverage(
            data_file=None, config_file=cfg_arg, source=[str(mirror_dir / eff_source)], branch=True,
        )
        cov.combine(data_paths=[str(p) for p in parts], strict=False, keep=False)
        cov._prepare_data_for_reporting()
        fr_morfs = _filter_report_morfs(cov)
        if not fr_morfs:
            return False
        data = cov.get_data()
        has_arcs = bool(data.has_arcs())
        entries: List[_ChunkEntry] = [
            (fr.filename, fr.relative_filename(), data.arcs(fr.filename) if has_arcs else data.lines(fr.filename))
            for fr, _morf in fr_morfs
        ]
        analyzed = _run_chunked_analysis(entries, has_arcs, cfg_arg, parallel_threshold)
        precision = int(cov.config.precision)
        files_out = {rel: {"summary": _nums_to_summary(nums_cls(*nt), has_arcs)} for rel, nt in analyzed}
        tot_nums = sum((nums_cls(*nt) for _rel, nt in analyzed), nums_cls(precision=precision))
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
        _close_cov_handles(cov)
