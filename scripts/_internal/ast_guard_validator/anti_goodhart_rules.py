# -*- coding: utf-8 -*-
# [ROLE]: Anti-Goodhart AST analyzer for test helpers, packed asserts, and transitive mocks.
"""Analizzatore AST Anti-Goodhart per helper di test, packed asserts e patch/mock transitivi."""

from __future__ import annotations

import ast
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

_MUTATOR_ATTRS = frozenset(
    {"setattr", "delattr", "setenv", "delenv", "setitem", "delitem", "chdir", "syspath_prepend"}
)
_ENV_MUT_METHODS = frozenset({"pop", "setdefault", "update", "clear"})
_MOCK_OR_PATCH_NAMES = frozenset({"MagicMock", "Mock", "AsyncMock", "patch", "MonkeyPatch"})
_MOCK_NON_PATCH_NAMES = frozenset({"MagicMock", "Mock", "AsyncMock", "MonkeyPatch"})
_MOCK_PATCH_RECEIVERS = frozenset({"mock", "mocker"})
_PATCH_SUB_ATTRS = frozenset({"object", "dict", "multiple", "stopall"})
_GLOBAL_MODULE_NAMES = frozenset(
    {
        "sys",
        "os",
        "time",
        "shutil",
        "subprocess",
        "pathlib",
        "json",
        "importlib",
        "builtins",
        "io",
        "socket",
        "tempfile",
        "threading",
        "asyncio",
    }
)


def is_pytest_fixture(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True se la funzione e decorata con @pytest.fixture (o *.fixture)."""
    for dec in fn_node.decorator_list:
        fn = dec.func if isinstance(dec, ast.Call) else dec
        name = (
            fn.attr
            if isinstance(fn, ast.Attribute)
            else (fn.id if isinstance(fn, ast.Name) else "")
        )
        if name == "fixture":
            return True
    return False


def is_private_helper_fn(node: ast.AST) -> bool:
    """True per helper privati non-dunder e non-fixture."""
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    is_dunder = node.name.startswith("__") and node.name.endswith("__")
    return node.name.startswith("_") and not is_dunder and not is_pytest_fixture(node)


def _is_os_env_or_sys_mod(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and (
            (node.value.id == "os" and node.attr == "environ")
            or (node.value.id == "sys" and node.attr == "modules")
        )
    )


def _is_mock_patch_expr(node: ast.AST) -> bool:
    """True solo per patch, mock.patch, mocker.patch, *.mock.patch e *.mocker.patch."""
    if isinstance(node, ast.Name):
        return node.id == "patch"
    if not isinstance(node, ast.Attribute) or node.attr != "patch":
        return False
    recv = node.value
    if isinstance(recv, ast.Name):
        return recv.id in _MOCK_PATCH_RECEIVERS
    return isinstance(recv, ast.Attribute) and recv.attr in _MOCK_PATCH_RECEIVERS


def _is_patch_or_mock_call(func: ast.AST) -> bool:
    if _is_mock_patch_expr(func):
        return True
    if isinstance(func, ast.Name):
        return func.id in _MOCK_NON_PATCH_NAMES
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr in _MOCK_NON_PATCH_NAMES:
        return True
    if func.attr == "context":
        recv = func.value
        return (isinstance(recv, ast.Name) and recv.id == "MonkeyPatch") or (
            isinstance(recv, ast.Attribute) and recv.attr == "MonkeyPatch"
        )
    return func.attr in _PATCH_SUB_ATTRS and _is_mock_patch_expr(func.value)


def _is_direct_patch_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and func.id in ("setattr", "delattr"):
        return True
    if isinstance(func, ast.Attribute):
        if func.attr in _MUTATOR_ATTRS:
            return True
        if func.attr in _ENV_MUT_METHODS and _is_os_env_or_sys_mod(func.value):
            return True
    return _is_patch_or_mock_call(func)


def _collect_module_import_names(tree: ast.AST) -> Set[str]:
    names: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(al.asname or al.name.split(".")[0] for al in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(al.asname or al.name for al in node.names if al.name != "*")
    return names


def _collect_target_names(node: Optional[ast.AST], out: Set[str]) -> None:
    if isinstance(node, ast.Name):
        out.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            _collect_target_names(elt, out)


def _collect_fn_local_names(fn_node: ast.AST) -> Set[str]:
    if not isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return set()
    locals_set, non_local = _fn_param_names(fn_node) | {"self", "cls"}, set()
    for node in ast.walk(fn_node):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            non_local.update(node.names)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                _collect_target_names(tgt, locals_set)
        elif isinstance(node, (ast.AnnAssign, ast.For, ast.AsyncFor, ast.comprehension)):
            _collect_target_names(node.target, locals_set)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                _collect_target_names(item.optional_vars, locals_set)
    return locals_set - non_local


def _attr_root_name(node: ast.AST) -> Optional[str]:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _is_direct_mut_target(target: ast.AST, imported_names: Set[str], local_names: Set[str]) -> bool:
    if isinstance(target, ast.Subscript) and _is_os_env_or_sys_mod(target.value):
        return True
    if (
        not isinstance(target, ast.Attribute)
        or not (root := _attr_root_name(target.value))
        or root in ("self", "cls")
    ):
        return False
    return root in imported_names or root in _GLOBAL_MODULE_NAMES or root not in local_names


def _count_direct_env_mod_targets(
    node: ast.AST, imported_names: Set[str], local_names: Set[str]
) -> int:
    if isinstance(node, (ast.Assign, ast.Delete)):
        return sum(1 for t in node.targets if _is_direct_mut_target(t, imported_names, local_names))
    if isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        return 1 if _is_direct_mut_target(node.target, imported_names, local_names) else 0
    return 0


def _count_direct_patch_ops(fn_node: ast.AST, imported_names: Optional[Set[str]] = None) -> int:
    imp, loc = imported_names or set(), _collect_fn_local_names(fn_node)
    return sum(
        1
        if (isinstance(n, ast.Call) and _is_direct_patch_call(n))
        else _count_direct_env_mod_targets(n, imp, loc)
        for n in ast.walk(fn_node)
    )


def _collect_scope_fns(
    tree: ast.AST, pred: Any
) -> Dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    found: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for node in getattr(tree, "body", ()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and pred(node):
            found[node.name] = node
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for meth in node.body:
                if isinstance(meth, (ast.FunctionDef, ast.AsyncFunctionDef)) and pred(meth):
                    found[f"{node.name}.{meth.name}"] = meth
    return found


def _collect_private_helper_nodes(
    tree: ast.AST,
) -> Dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return _collect_scope_fns(tree, is_private_helper_fn)


def _collect_fixture_nodes(tree: ast.AST) -> Dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return _collect_scope_fns(tree, is_pytest_fixture)


def _iter_used_fixture_keys(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    fixture_keys: Set[str],
    class_name: Optional[str] = None,
) -> List[str]:
    names = list(_fn_param_names(fn_node))
    for dec in fn_node.decorator_list:
        if isinstance(dec, ast.Call):
            fn = dec.func
            if (
                fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            ) == "usefixtures":
                names.extend(
                    a.value
                    for a in dec.args
                    if isinstance(a, ast.Constant) and isinstance(a.value, str)
                )
    matched: List[str] = []
    for nm in names:
        cand = f"{class_name}.{nm}" if (class_name and f"{class_name}.{nm}" in fixture_keys) else nm
        if cand in fixture_keys and cand not in matched:
            matched.append(cand)
    return matched


def _iter_called_helper_keys(
    fn_node: ast.AST, helper_keys: Set[str], class_name: Optional[str] = None
) -> List[str]:
    called: List[str] = []
    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in helper_keys:
            called.append(node.func.id)
        elif (
            class_name is not None
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
        ):
            qual = f"{class_name}.{node.func.attr}"
            if qual in helper_keys:
                called.append(qual)
    return called


def _resolve_helper_transitive_ops(
    h_key: str,
    direct_map: Dict[str, int],
    call_sites_map: Dict[str, List[str]],
    memo: Dict[str, int],
    visiting: Set[str],
) -> int:
    if h_key in memo:
        return memo[h_key]
    if h_key in visiting:
        return 0
    visiting.add(h_key)
    total = direct_map[h_key] + sum(
        _resolve_helper_transitive_ops(c, direct_map, call_sites_map, memo, visiting)
        for c in call_sites_map.get(h_key, ())
    )
    visiting.remove(h_key)
    memo[h_key] = total
    return total


def _collect_test_fn_targets(
    tree: ast.AST,
) -> List[Tuple[str, Optional[str], ast.FunctionDef | ast.AsyncFunctionDef]]:
    targets: List[Tuple[str, Optional[str], ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for node in getattr(tree, "body", ()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            targets.append((node.name, None, node))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            targets.extend(
                (f"{node.name}::{m.name}", node.name, m)
                for m in node.body
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                and m.name.startswith("test_")
            )
    return targets


def _build_helper_ops_map(
    tree: ast.AST, imported_names: Set[str]
) -> Tuple[Dict[str, int], Set[str], Set[str]]:
    helpers, fixtures = _collect_private_helper_nodes(tree), _collect_fixture_nodes(tree)
    all_helpers, fixture_keys = {**helpers, **fixtures}, set(fixtures.keys())
    all_keys = set(all_helpers.keys())
    direct_map = {k: _count_direct_patch_ops(fn, imported_names) for k, fn in all_helpers.items()}
    call_sites_map: Dict[str, List[str]] = {}
    for k, fn in all_helpers.items():
        cls_nm = k.split(".", 1)[0] if "." in k else None
        callees = _iter_called_helper_keys(fn, all_keys, cls_nm)
        if k in fixture_keys:
            callees.extend(
                fk for fk in _iter_used_fixture_keys(fn, fixture_keys, cls_nm) if fk not in callees
            )
        call_sites_map[k] = callees
    helper_ops: Dict[str, int] = {}
    for k in all_helpers:
        _resolve_helper_transitive_ops(k, direct_map, call_sites_map, helper_ops, set())
    return helper_ops, all_keys, fixture_keys


def count_transitive_patch_ops(tree: ast.AST) -> Dict[str, Any]:
    """
    Analizzatore AST a 2 passate per patch/mock/env/sys.modules/attr diretti e transitivi (inclusi
    fixture).
    """
    imported_names = _collect_module_import_names(tree)
    helper_ops, all_keys, fixture_keys = _build_helper_ops_map(tree, imported_names)
    per_test, per_test_details, total_ops = {}, [], 0
    for sym, cls_name, fn_node in _collect_test_fn_targets(tree):
        direct = _count_direct_patch_ops(fn_node, imported_names)
        called, used_fix = (
            _iter_called_helper_keys(fn_node, all_keys, cls_name),
            _iter_used_fixture_keys(fn_node, fixture_keys, cls_name),
        )
        trans = sum(helper_ops.get(c, 0) for c in called) + sum(
            helper_ops.get(fk, 0) for fk in used_fix if fk not in called
        )
        ops = direct + trans
        per_test[sym], total_ops = ops, total_ops + ops
        per_test_details.append(
            {
                "symbol": sym,
                "lineno": int(fn_node.lineno),
                "direct": direct,
                "transitive": trans,
                "total": ops,
            }
        )
    return {
        "per_test": per_test,
        "per_test_details": per_test_details,
        "total_mock_refs": total_ops,
        "mock_refs": total_ops,
        "test_count": len(per_test_details),
        "patch_helpers": {k: v for k, v in helper_ops.items() if v > 0},
    }


def _fn_param_names(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> Set[str]:
    pos = [*fn_node.args.posonlyargs, *fn_node.args.args, *fn_node.args.kwonlyargs]
    names = {a.arg for a in pos if a.arg not in ("self", "cls")}
    if fn_node.args.vararg:
        names.add(fn_node.args.vararg.arg)
    if fn_node.args.kwarg:
        names.add(fn_node.args.kwarg.arg)
    return names


def _make_viol(
    rule_id: str, rel_path: str, symbol: str, line_number: int, severity: str, message: str
) -> Dict[str, Any]:
    return {
        "rule_id": rule_id,
        "file_path": rel_path,
        "symbol_name": symbol,
        "line_number": line_number,
        "severity": severity,
        "message": message,
    }


_FORBIDDEN_CALL_ATTRS = frozenset(
    {"subTest", "skip", "skipTest", "xfail", "importorskip", "skipif"}
)
_SPEC_REQUIRED_MOCK_CALLS = frozenset({"Mock", "MagicMock", "AsyncMock", "patch"})
_SPEC_MOCK_TYPES = frozenset({"Mock", "MagicMock", "AsyncMock"})


def find_forbidden_constructs(fn_node: ast.AST) -> List[Tuple[int, str]]:
    """Individua chiamate vietate (subTest, skip, xfail, etc.) nei test."""
    found: List[Tuple[int, str]] = []
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Call):
            fn = node.func
            name = (
                fn.attr
                if isinstance(fn, ast.Attribute)
                else (fn.id if isinstance(fn, ast.Name) else "")
            )
            if name in _FORBIDDEN_CALL_ATTRS:
                found.append((int(getattr(node, "lineno", 1)), name))
    return found


def match_spec_mock_name(fn: ast.AST) -> Optional[str]:
    """Identifica chiamate Mock/MagicMock/AsyncMock/patch/patch.object soggette a spec."""
    if _is_mock_patch_expr(fn):
        return "patch"
    if isinstance(fn, ast.Name):
        return fn.id if fn.id in _SPEC_MOCK_TYPES else None
    if not isinstance(fn, ast.Attribute):
        return None
    if fn.attr in _SPEC_MOCK_TYPES:
        return fn.attr
    return "patch.object" if (fn.attr == "object" and _is_mock_patch_expr(fn.value)) else None


_MOCK_MOD_NAMES = frozenset({"unittest.mock", "mock"})


def _record_mock_import_from(
    node: ast.ImportFrom,
    mod_aliases: Set[str],
    patch_aliases: Set[str],
    cls_aliases: Set[str],
) -> None:
    if node.level != 0 or node.module not in ("unittest", "unittest.mock", "mock"):
        return
    for al in node.names:
        if not al.asname:
            continue
        if node.module == "unittest":
            if al.name == "mock":
                mod_aliases.add(al.asname)
        elif al.name == "patch":
            patch_aliases.add(al.asname)
        elif al.name in _SPEC_MOCK_TYPES:
            cls_aliases.add(al.asname)


def collect_mock_import_aliases(
    tree: ast.AST,
) -> Tuple[FrozenSet[str], FrozenSet[str], FrozenSet[str]]:
    """Raccoglie alias di import per unittest.mock/mock, patch e classi Mock/MagicMock/AsyncMock."""
    mod_aliases: Set[str] = set()
    patch_aliases: Set[str] = set()
    cls_aliases: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mod_aliases.update(
                al.asname for al in node.names if al.asname and al.name in _MOCK_MOD_NAMES
            )
        elif isinstance(node, ast.ImportFrom):
            _record_mock_import_from(node, mod_aliases, patch_aliases, cls_aliases)
    return frozenset(mod_aliases), frozenset(patch_aliases), frozenset(cls_aliases)


def _is_aliased_mod_patch(node: ast.AST, mod_aliases: FrozenSet[str]) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "patch"
        and isinstance(node.value, ast.Name)
        and node.value.id in mod_aliases
    )


def _match_aliased_attr_mock(
    fn: ast.Attribute,
    mod_aliases: FrozenSet[str],
    patch_aliases: FrozenSet[str],
) -> Optional[str]:
    recv = fn.value
    if isinstance(recv, ast.Name):
        if recv.id in mod_aliases and fn.attr in _SPEC_REQUIRED_MOCK_CALLS:
            return fn.attr
        if fn.attr == "object" and recv.id in patch_aliases:
            return "patch.object"
        return None
    if fn.attr == "object" and _is_aliased_mod_patch(recv, mod_aliases):
        return "patch.object"
    return None


def match_spec_mock_name_aliased(
    fn: ast.AST,
    mod_aliases: FrozenSet[str],
    patch_aliases: FrozenSet[str],
    cls_aliases: FrozenSet[str],
) -> Optional[str]:
    """Identifica chiamate Mock/MagicMock/AsyncMock/patch/patch.object inclusi import con alias."""
    if (std := match_spec_mock_name(fn)) is not None:
        return std
    if isinstance(fn, ast.Name):
        if fn.id in patch_aliases:
            return "patch"
        return fn.id if fn.id in cls_aliases else None
    if isinstance(fn, ast.Attribute):
        return _match_aliased_attr_mock(fn, mod_aliases, patch_aliases)
    return None


def collect_anti_goodhart_violations(
    tree: ast.AST,
    *,
    filename: str = "<target>",
    rel_path: str = "<target>",
    source_code: Optional[str] = None,
    external_app: bool = False,
) -> List[Dict[str, Any]]:
    """LeanCore v5.1: fission/packing/monkeypatch-cap rules retired; enforces anti-tautology and
    zero-assert checks.
    """
    _ = filename, source_code, external_app
    from _internal.ast_guard_validator.quality_diff_rules import find_test_assert_issues

    viols: List[Dict[str, Any]] = []
    for sym, _cls_name, fn_node in _collect_test_fn_targets(tree):
        for rule_id, line_no, msg in find_test_assert_issues(fn_node, True):
            viols.append(_make_viol(rule_id, rel_path, sym, int(line_no), "MEDIUM", msg))
    return viols


__all__ = [
    "collect_anti_goodhart_violations",
    "collect_mock_import_aliases",
    "count_transitive_patch_ops",
    "find_forbidden_constructs",
    "is_private_helper_fn",
    "is_pytest_fixture",
    "match_spec_mock_name",
    "match_spec_mock_name_aliased",
]
