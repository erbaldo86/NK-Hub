# -*- coding: utf-8 -*-
# [ROLE]: Deterministic read-only intake traceability and overlay monkeypatch-density auditor.
"""Audit deterministico RO per tracciabilita intake (@pytest.mark.nk_trace / // @nk-trace) e
monkeypatch density.
"""

from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple, Union

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.project_layout import resolve_project_layout

__all__ = [
    "audit_intake_traceability",
    "audit_overlay_monkeypatch_density",
    "load_intake_spec_for_workspace",
]

_SKIP_DIRS = frozenset(
    (".staging", ".git", "node_modules", "__pycache__", ".next", "dist", "build")
)
_FENCED_JSON_RE = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)
_TS_TRACE_RE = re.compile(r"//\s*@nk-trace\s+([A-Za-z0-9_,\s-]+)")
_TS_SKIP_RE = re.compile(r"\b(?:it|test|describe)\.skip\b|\bxit\s*\(")
_TS_TRIVIAL_RE = re.compile(r"\bexpect\s*\(\s*true\s*\)\s*\.toBe\s*\(\s*true\s*\)", re.IGNORECASE)
_TS_ASSERT_RE = re.compile(r"\b(?:expect\s*\(|assert(?:\.|[\s(]))")
_TS_TEST_EXTS = (
    ".test.ts",
    ".test.tsx",
    ".test.js",
    ".test.jsx",
    ".spec.ts",
    ".spec.tsx",
    ".spec.js",
    ".spec.jsx",
)
_DEFAULT_PY_TEST_PREFIXES: Tuple[str, ...] = ("tests/", "backend/tests/")


def _safe_overlay_candidate(ws_root: Path, staging_dir: Optional[Path], rel: str) -> Optional[Path]:
    for cand in ((b / rel) for b in (staging_dir, ws_root) if b is not None):
        if is_reparse_entry(cand):
            return None
        if cand.is_file():
            return cand
    return None


def _parse_fenced_spec_from_md(text: str) -> Optional[Dict[str, Any]]:
    for block in _FENCED_JSON_RE.findall(text):
        try:
            obj = json.loads(block, object_pairs_hook=no_dup_pairs_hook)
        except ValueError:
            continue
        if isinstance(obj, dict) and (
            isinstance(obj.get("intake_spec"), dict)
            or "mandatory_ids" in obj
            or "requirements" in obj
        ):
            return dict(obj["intake_spec"]) if isinstance(obj.get("intake_spec"), dict) else obj
    return None


def _parse_spec_file(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if is_reparse_entry(path) or not path.is_file():
        return None, f"intake_spec_missing:{path}"
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"intake_spec_read_error:{exc}"
    if path.suffix.lower() == ".md":
        parsed_md = _parse_fenced_spec_from_md(text)
        return (
            (parsed_md, None) if parsed_md is not None else (None, f"intake_spec_invalid_md:{path}")
        )
    try:
        raw = json.loads(text, object_pairs_hook=no_dup_pairs_hook)
    except ValueError as exc:
        return None, f"intake_spec_invalid_json:{exc}"
    if not isinstance(raw, dict):
        return None, "intake_spec_invalid:expected_object"
    return dict(raw["intake_spec"] if isinstance(raw.get("intake_spec"), dict) else raw), None


def _parse_project_intake_spec(path: Path) -> Optional[Dict[str, Any]]:
    if is_reparse_entry(path) or not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("intake_spec"), dict):
        return None
    spec = dict(raw["intake_spec"])
    return spec if ("mandatory_ids" in spec or "requirements" in spec) else None


def _find_latest_intake_md(ws_root: Path, staging_dir: Optional[Path]) -> Optional[Path]:
    by_rel: Dict[str, Path] = {}
    for bdir in (
        (b / "nk_tracking" / "reports_and_briefs") for b in (ws_root, staging_dir) if b is not None
    ):
        if is_reparse_entry(bdir) or not bdir.is_dir():
            continue
        for item in sorted(bdir.glob("intake_*.md")):
            if item.is_file() and not is_reparse_entry(item):
                by_rel[item.name] = item
    return max(by_rel.values(), key=lambda p: (p.stat().st_mtime_ns, p.name)) if by_rel else None


def load_intake_spec_for_workspace(
    ws_root: Path,
    *,
    staging_dir: Optional[Path] = None,
    intake_spec_path: Optional[Union[str, Path]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
    """Risolve intake_spec con precedenza: esplicito -> nk_project.json -> ultimo
    reports_and_briefs/intake_*.md.
    """
    root, stg = Path(ws_root), (Path(staging_dir) if staging_dir is not None else None)
    if intake_spec_path is not None and str(intake_spec_path).strip():
        cand = Path(str(intake_spec_path).strip())
        if not cand.is_absolute():
            cand = _safe_overlay_candidate(root, stg, cand.as_posix()) or (root / cand)
        spec, err = _parse_spec_file(cand)
        return spec, str(cand), err
    if (proj_file := _safe_overlay_candidate(root, stg, "nk_project.json")) is not None:
        if (proj_spec := _parse_project_intake_spec(proj_file)) is not None:
            return proj_spec, str(proj_file), None
    if (latest_md := _find_latest_intake_md(root, stg)) is None:
        return None, None, None
    spec, err = _parse_spec_file(latest_md)
    return spec, str(latest_md), err


def _extract_mandatory_ids(spec: Mapping[str, Any]) -> List[str]:
    ids: Set[str] = {str(x).strip() for x in (spec.get("mandatory_ids") or ()) if str(x).strip()}
    ids.update(
        str(r["id"]).strip()
        for r in (spec.get("requirements") or ())
        if isinstance(r, Mapping) and r.get("mandatory") is True and str(r.get("id") or "").strip()
    )
    return sorted(ids)


def _classify_overlay_test_kind(
    rel: str, fn: str, *, py_prefixes: Tuple[str, ...] = _DEFAULT_PY_TEST_PREFIXES
) -> Optional[str]:
    if (
        fn.endswith(".py")
        and (fn.startswith("test_") or fn.endswith("_test.py"))
        and rel.startswith(py_prefixes)
    ):
        return "py"
    return "ts" if fn.lower().endswith(_TS_TEST_EXTS) else None


def _walk_single_base_tests(
    base: Optional[Path],
    py_map: Dict[str, Path],
    ts_map: Dict[str, Path],
    py_prefixes: Tuple[str, ...] = _DEFAULT_PY_TEST_PREFIXES,
) -> None:
    if base is None or is_reparse_entry(base) or not base.is_dir():
        return
    for cur_root, dirs, files in os.walk(base, followlinks=False):
        cp = Path(cur_root)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not is_reparse_entry(cp / d))
        for fn in sorted(files):
            fp = cp / fn
            if is_reparse_entry(fp) or not fp.is_file():
                continue
            rel = fp.relative_to(base).as_posix()
            kind = _classify_overlay_test_kind(rel, fn, py_prefixes=py_prefixes)
            if kind == "py":
                py_map[rel] = fp
            elif kind == "ts":
                ts_map[rel] = fp


def _walk_overlay_tests(
    ws_root: Path, staging_dir: Optional[Path]
) -> Tuple[List[Path], List[Path]]:
    lay = resolve_project_layout(ws_root, staging_dir=staging_dir)
    dyn_dir = str(lay.get("python_tests_dir") or "").strip().strip("/")
    py_prefixes = tuple(
        dict.fromkeys((*_DEFAULT_PY_TEST_PREFIXES, *((f"{dyn_dir}/",) if dyn_dir else ())))
    )
    py_map: Dict[str, Path] = {}
    ts_map: Dict[str, Path] = {}
    _walk_single_base_tests(ws_root, py_map, ts_map, py_prefixes=py_prefixes)
    _walk_single_base_tests(staging_dir, py_map, ts_map, py_prefixes=py_prefixes)
    return [py_map[k] for k in sorted(py_map)], [ts_map[k] for k in sorted(ts_map)]


def _extract_py_trace_ids(
    fn_node: Union[ast.FunctionDef, ast.AsyncFunctionDef],
) -> Tuple[List[str], bool]:
    trace_ids: List[str] = []
    skipped_dec = False
    for dec in fn_node.decorator_list:
        tail = ast.unparse(dec.func if isinstance(dec, ast.Call) else dec).split(".")[-1].lower()
        if tail in ("skip", "skipif", "xfail"):
            skipped_dec = True
        if tail == "nk_trace" and isinstance(dec, ast.Call):
            vals = [*dec.args, *(kw.value for kw in dec.keywords)]
            trace_ids.extend(
                v.value.strip()
                for v in vals
                if isinstance(v, ast.Constant) and isinstance(v.value, str) and v.value.strip()
            )
    return trace_ids, skipped_dec


def _inspect_py_call_assertion(fn: ast.expr) -> Optional[bool]:
    if isinstance(fn, ast.Attribute):
        if fn.attr == "skip":
            return False
        return True if (fn.attr in ("raises", "warns") or fn.attr.startswith("assert")) else None
    return (
        True
        if (isinstance(fn, ast.Name) and (fn.id.startswith("assert") or fn.id == "expect"))
        else None
    )


def _inspect_py_stmt_assertion(sub: ast.AST) -> Optional[bool]:
    if isinstance(sub, ast.Assert):
        return True if not (isinstance(sub.test, ast.Constant) and bool(sub.test.value)) else None
    return _inspect_py_call_assertion(sub.func) if isinstance(sub, ast.Call) else None


def _py_test_has_real_assertion(fn_node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> bool:
    body = list(fn_node.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    verdicts = [
        v
        for node in body
        for sub in ast.walk(node)
        if (v := _inspect_py_stmt_assertion(sub)) is not None
    ]
    return bool(verdicts) and (False not in verdicts)


def _scan_python_trace_file(py_file: Path, covered_ids: Set[str], trivial_tests: List[str]) -> None:
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=str(py_file))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            ids, skipped_dec = _extract_py_trace_ids(node)
            if ids:
                (
                    trivial_tests.append(f"{py_file.name}::{node.name}")
                    if (skipped_dec or not _py_test_has_real_assertion(node))
                    else covered_ids.update(ids)
                )


def _scan_ts_trace_file(ts_file: Path, covered_ids: Set[str], trivial_tests: List[str]) -> None:
    try:
        lines = ts_file.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return
    for idx, line in enumerate(lines):
        if not (m := _TS_TRACE_RE.search(line)):
            continue
        ids = [tok.strip() for tok in re.split(r"[\s,]+", m.group(1)) if tok.strip()]
        win = lines[idx + 1 : idx + 36]
        cut = next((j for j, ln in enumerate(win) if _TS_TRACE_RE.search(ln)), len(win))
        window = "\n".join(win[:cut])
        has_assert = bool(_TS_ASSERT_RE.search(window)) and not _TS_TRIVIAL_RE.fullmatch(
            window.strip()
        )
        (
            trivial_tests.append(f"{ts_file.name}:L{idx + 1}")
            if (_TS_SKIP_RE.search(window) or _TS_TRIVIAL_RE.search(window) or not has_assert)
            else covered_ids.update(ids)
        )


def audit_intake_traceability(
    ws_root: Path,
    *,
    staging_dir: Optional[Path] = None,
    intake_spec_path: Optional[Union[str, Path]] = None,
    require_spec: bool = False,
) -> Dict[str, Any]:
    """Verifica che tutti i mandatory_ids in intake_spec siano coperti da test non-triviali."""
    root, stg = Path(ws_root), (Path(staging_dir) if staging_dir is not None else None)
    spec, spec_src, err = load_intake_spec_for_workspace(
        root, staging_dir=stg, intake_spec_path=intake_spec_path
    )
    empty = {
        "spec_source": spec_src,
        "mandatory_ids": [],
        "covered_ids": [],
        "missing_ids": [],
        "trivial_tests": [],
    }
    if err is not None:
        return {"passed": False, "status": "FAIL", "skipped": False, **empty, "violations": [err]}
    if spec is None:
        return (
            {
                "passed": False,
                "status": "FAIL",
                "skipped": False,
                **empty,
                "violations": ["intake_spec obbligatorio non trovato."],
            }
            if require_spec
            else {"passed": True, "status": "SKIPPED", "skipped": True, **empty, "violations": []}
        )
    mandatory = _extract_mandatory_ids(spec)
    py_files, ts_files = _walk_overlay_tests(root, stg)
    covered, trivial = set(), []
    for pf in py_files:
        _scan_python_trace_file(pf, covered, trivial)
    for tf in ts_files:
        _scan_ts_trace_file(tf, covered, trivial)
    missing = sorted(set(mandatory) - covered)
    viols = (
        [f"Requisiti intake obbligatori non coperti da test: {missing}"] if missing else []
    ) + ([f"Test intake triviali/skippati non validi: {trivial}"] if trivial else [])
    passed = (not missing) and (not trivial)
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "skipped": False,
        "spec_source": spec_src,
        "mandatory_ids": mandatory,
        "covered_ids": sorted(covered),
        "missing_ids": missing,
        "trivial_tests": trivial,
        "files_scanned": len(py_files) + len(ts_files),
        "violations": viols,
    }


def audit_overlay_monkeypatch_density(
    ws_root: Path,
    staging_dir: Optional[Path] = None,
    *,
    max_density: float = 0.50,
) -> Dict[str, Any]:
    """Misura la densita monkeypatch AST sui test Python in overlay e blocca sopra max_density."""
    from _internal.rsi_convergence_engine.blind_verifier_panel import (
        measure_monkeypatch_density_for_files,
    )

    py_files, _ = _walk_overlay_tests(
        Path(ws_root), Path(staging_dir) if staging_dir is not None else None
    )
    metrics = measure_monkeypatch_density_for_files(py_files)
    exceeded = metrics["total_tests"] > 0 and float(metrics["monkeypatch_density"]) > float(
        max_density
    )
    viols = (
        [f"Monkeypatch density troppo alta: {metrics['monkeypatch_density']} > {max_density}"]
        if exceeded
        else []
    )
    return {
        **metrics,
        "max_density": float(max_density),
        "passed": not exceeded,
        "status": "PASS" if not exceeded else "FAIL",
        "violations": viols,
    }
