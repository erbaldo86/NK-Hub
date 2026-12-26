# -*- coding: utf-8 -*-
# [ROLE]: Pure-AST staging scanner for forbidden mocks, taint sinks, and syntax errors.
"""Scansione AST pura su .staging/ non-test per mock vietati, taint sink e SyntaxError."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.io import is_lane_container_entry
from _internal.rsi_convergence_engine import resolve_effective_staging

_MOCK_IMPORT_MODS: Set[str] = {"unittest.mock", "mock", "pytest_mock"}
_MOCK_FROM_NAMES: Set[str] = {"MagicMock", "AsyncMock", "NonCallableMock", "Mock", "patch"}
_MOCK_ATTR_OR_NAMES: Set[str] = {"MagicMock", "AsyncMock", "NonCallableMock"}
_SKIP_SCAN_PARTS: Set[str] = {"__pycache__", ".git", ".venv", "node_modules", ".pytest_cache"}
_SP_ALIAS_FUNCS = frozenset(("run", "Popen", "call", "check_output", "check_call"))
_BUILTIN_TAINT_FUNCS = frozenset(("eval", "exec"))


def _is_non_test_py(fpath: Path, rel_parts: Tuple[str, ...]) -> bool:
    if (
        fpath.suffix != ".py"
        or any(part in _SKIP_SCAN_PARTS for part in rel_parts)
        or "tests" in rel_parts
    ):
        return False
    return not (fpath.name.startswith("test_") or fpath.name.endswith("_test.py"))


def _is_dynamic_sql_arg(arg_node: ast.AST) -> bool:
    if isinstance(arg_node, ast.JoinedStr) or (
        isinstance(arg_node, ast.BinOp) and isinstance(arg_node.op, (ast.Add, ast.Mod))
    ):
        return True
    return (
        isinstance(arg_node, ast.Call)
        and isinstance(arg_node.func, ast.Attribute)
        and arg_node.func.attr == "format"
    )


def _reg_import_alias(
    node: ast.Import, os_mods: set[str], sp_mods: set[str], pk_funcs: set[str]
) -> None:
    for al in node.names:
        alias = al.asname or al.name.split(".", 1)[0]
        if al.name == "os":
            os_mods.add(alias)
        elif al.name == "subprocess":
            sp_mods.add(alias)
        elif al.name in ("pickle", "_pickle"):
            pk_funcs.add(f"{alias}.loads")
        elif al.name == "builtins":
            pk_funcs.update((f"{alias}.eval", f"{alias}.exec"))


def _reg_from_alias(
    node: ast.ImportFrom, os_funcs: set[str], sp_funcs: set[str], pk_funcs: set[str]
) -> None:
    mod = node.module or ""
    for al in node.names:
        local = al.asname or al.name
        if mod == "os" and al.name in ("system", "popen"):
            os_funcs.add(local)
        elif mod == "subprocess" and al.name in _SP_ALIAS_FUNCS:
            sp_funcs.add(local)
        elif (mod in ("pickle", "_pickle") and al.name == "loads") or (
            mod == "builtins" and al.name in _BUILTIN_TAINT_FUNCS
        ):
            pk_funcs.add(local)


def _collect_taint_aliases(
    tree: ast.AST,
) -> Tuple[set[str], set[str], set[str], set[str], set[str]]:
    os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs = (
        {"os"},
        set(),
        {"subprocess"},
        set(),
        {"pickle.loads", "_pickle.loads", "builtins.eval", "builtins.exec"},
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _reg_import_alias(node, os_mods, sp_mods, pk_funcs)
        elif isinstance(node, ast.ImportFrom):
            _reg_from_alias(node, os_funcs, sp_funcs, pk_funcs)
    return os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs


def _has_true_shell_kw(node: ast.Call) -> bool:
    return any(
        kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
        for kw in node.keywords
    )


def _attr_call_taint(
    node: ast.Call, func: ast.Attribute, os_mods: set[str], sp_mods: set[str], pk_funcs: set[str]
) -> int:
    base_id = func.value.id if isinstance(func.value, ast.Name) else ""
    if func.attr in ("execute", "executemany") and node.args and _is_dynamic_sql_arg(node.args[0]):
        return 1
    if (func.attr in ("system", "popen") and base_id in os_mods) or (
        func.attr in ("loads", "eval", "exec") and base_id and f"{base_id}.{func.attr}" in pk_funcs
    ):
        return 1
    return (
        1
        if (
            func.attr in _SP_ALIAS_FUNCS
            and (not base_id or base_id in sp_mods)
            and _has_true_shell_kw(node)
        )
        else 0
    )


def _count_call_taint_and_mock(
    node: ast.Call,
    os_mods: set[str],
    os_funcs: set[str],
    sp_mods: set[str],
    sp_funcs: set[str],
    pk_funcs: set[str],
) -> Tuple[int, int]:
    func = node.func
    if isinstance(func, ast.Attribute):
        return 0, _attr_call_taint(node, func, os_mods, sp_mods, pk_funcs)
    if isinstance(func, ast.Name):
        if func.id in _MOCK_ATTR_OR_NAMES:
            return 1, 0
        return 0, int(
            func.id in os_funcs
            or func.id in pk_funcs
            or func.id in _BUILTIN_TAINT_FUNCS
            or (func.id in sp_funcs and _has_true_shell_kw(node))
        )
    return 0, 0


def _count_import_from_mocks(node: ast.ImportFrom) -> int:
    mod = node.module or ""
    if mod in _MOCK_IMPORT_MODS or mod.startswith("unittest.mock."):
        return len(node.names)
    if mod == "unittest":
        return sum(1 for al in node.names if al.name == "mock")
    return (
        sum(1 for al in node.names if al.name in _MOCK_FROM_NAMES) if "mock" in mod.lower() else 0
    )


def _count_import_mocks(node: ast.AST) -> int:
    if isinstance(node, ast.Import):
        return sum(
            1
            for al in node.names
            if al.name in _MOCK_IMPORT_MODS or al.name.startswith("unittest.mock.")
        )
    return _count_import_from_mocks(node) if isinstance(node, ast.ImportFrom) else 0


def _collect_unittest_aliases(tree: ast.AST) -> set[str]:
    return {
        al.asname or al.name
        for n in ast.walk(tree)
        if isinstance(n, ast.Import)
        for al in n.names
        if al.name == "unittest"
    }


def _is_mock_attr(node: ast.Attribute, ut_mods: set[str]) -> bool:
    return node.attr in _MOCK_ATTR_OR_NAMES or (
        node.attr == "mock" and isinstance(node.value, ast.Name) and node.value.id in ut_mods
    )


def _scan_py_ast_for_mock_and_taint(tree: ast.AST) -> Tuple[int, int]:
    mocks, taint = 0, 0
    os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs = _collect_taint_aliases(tree)
    ut_mods = _collect_unittest_aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mocks += _count_import_mocks(node)
        elif isinstance(node, ast.Call):
            cm, ct = _count_call_taint_and_mock(
                node, os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs
            )
            mocks, taint = mocks + cm, taint + ct
        elif isinstance(node, ast.Attribute) and _is_mock_attr(node, ut_mods):
            mocks += 1
    return mocks, taint


def _is_active_non_test_py(
    fpath: Path, stg_root: Path, exclude_lanes: Optional[bool] = None
) -> bool:
    rel_parts = fpath.relative_to(stg_root).parts
    is_base = (stg_root.name == ".staging") if exclude_lanes is None else bool(exclude_lanes)
    return not (is_base and rel_parts and is_lane_container_entry(rel_parts)) and _is_non_test_py(
        fpath, rel_parts
    )


def _scan_staging_py_entry(
    fpath: Path, stg_root: Path, flagged: List[str], exclude_lanes: Optional[bool] = None
) -> Tuple[int, int, int]:
    if not _is_active_non_test_py(fpath, stg_root, exclude_lanes=exclude_lanes):
        return 0, 0, 0
    rel_str = fpath.relative_to(stg_root).as_posix()
    try:
        tree = ast.parse(
            fpath.read_text(encoding="utf-8-sig", errors="replace"), filename=str(fpath)
        )
    except SyntaxError as exc:
        flagged.append(f"{rel_str}:L{exc.lineno or 0}")
        return 0, 0, 1
    m_cnt, t_cnt = _scan_py_ast_for_mock_and_taint(tree)
    if m_cnt > 0 or t_cnt > 0:
        flagged.append(rel_str)
    return m_cnt, t_cnt, 0


def _append_ast_scan_violations(
    violations: List[str], flagged: List[str], mock_total: int, taint_total: int, syntax_total: int
) -> None:
    sample = ", ".join(flagged[:5])
    if mock_total > 0:
        violations.append(f"Mock vietati rilevati in .staging/ non-test: {mock_total} ({sample}).")
    if taint_total > 0:
        violations.append(
            f"Taint sink non sanitizzati rilevati in .staging/: {taint_total} ({sample})."
        )
    if syntax_total > 0:
        violations.append(
            f"SyntaxError AST rilevati in .staging/ non-test: {syntax_total} ({sample})."
        )


def scan_staging_ast_mock_and_taint_ext(
    root: Path,
    violations: List[str],
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona i .py non-test in .staging/ via AST puro per mock, taint sink e SyntaxError."""
    use_root_stg = root.name == ".staging" and staging_dir is None and lane_id is None
    stg_root = (
        root
        if use_root_stg
        else resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    )
    excl_lanes = lane_id is None and staging_dir is None and stg_root.name == ".staging"
    if not stg_root.is_dir():
        return {
            "passed": True,
            "skipped": True,
            "mock_count": 0,
            "sast_taint": 0,
            "syntax_errors": 0,
            "files": [],
        }
    mock_total, taint_total, syntax_total, flagged = 0, 0, 0, []
    for fpath in sorted(stg_root.rglob("*.py")):
        m_cnt, t_cnt, s_cnt = _scan_staging_py_entry(
            fpath, stg_root, flagged, exclude_lanes=excl_lanes
        )
        mock_total, taint_total, syntax_total = (
            mock_total + m_cnt,
            taint_total + t_cnt,
            syntax_total + s_cnt,
        )
    _append_ast_scan_violations(violations, flagged, mock_total, taint_total, syntax_total)
    return {
        "passed": (mock_total + taint_total + syntax_total) == 0,
        "skipped": False,
        "mock_count": mock_total,
        "sast_taint": taint_total,
        "syntax_errors": syntax_total,
        "files": flagged,
    }


__all__ = [
    "_BUILTIN_TAINT_FUNCS",
    "_MOCK_ATTR_OR_NAMES",
    "_MOCK_FROM_NAMES",
    "_MOCK_IMPORT_MODS",
    "_SKIP_SCAN_PARTS",
    "_SP_ALIAS_FUNCS",
    "_append_ast_scan_violations",
    "_attr_call_taint",
    "_collect_taint_aliases",
    "_collect_unittest_aliases",
    "_count_call_taint_and_mock",
    "_count_import_from_mocks",
    "_count_import_mocks",
    "_has_true_shell_kw",
    "_is_active_non_test_py",
    "_is_dynamic_sql_arg",
    "_is_mock_attr",
    "_is_non_test_py",
    "_reg_from_alias",
    "_reg_import_alias",
    "_scan_py_ast_for_mock_and_taint",
    "_scan_staging_py_entry",
    "scan_staging_ast_mock_and_taint_ext",
]
