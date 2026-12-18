# -*- coding: utf-8 -*-
"""Analizzatore AST Anti-Goodhart per helper di test, packed asserts e patch/mock transitivi."""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

MAX_TEST_HELPER_LOC = 50
MAX_PACKED_COMPARE_ELTS = 6
MAX_TEST_MONKEYPATCH_SETATTR = 10
MAX_LAMBDA_TABLE_NODES = 8
MAX_FOR_ASSERT_PACK_ELTS = 6

_NESTED_SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_MUTATOR_ATTRS = frozenset({"setattr", "delattr", "setenv", "delenv", "setitem", "delitem", "chdir", "syspath_prepend"})
_ENV_MUT_METHODS = frozenset({"pop", "setdefault", "update", "clear"})
_MOCK_OR_PATCH_NAMES = frozenset({"MagicMock", "Mock", "AsyncMock", "patch", "MonkeyPatch"})
_PATCH_SUB_ATTRS = frozenset({"object", "dict", "multiple", "stopall"})
_WRAPPER_NAME_PREFIXES = ("_assert", "_check", "_expect", "_verify", "_must", "_require", "_eq", "_cmp", "_match")
_MEGA_RUNNER_PREFIXES = ("_run_", "_ext_")
_GLOBAL_MODULE_NAMES = frozenset({
    "sys", "os", "time", "shutil", "subprocess", "pathlib", "json", "importlib",
    "builtins", "io", "socket", "tempfile", "threading", "asyncio",
})


def is_pytest_fixture(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True se la funzione e decorata con @pytest.fixture (o *.fixture)."""
    for dec in fn_node.decorator_list:
        fn = dec.func if isinstance(dec, ast.Call) else dec
        name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        if name == "fixture":
            return True
    return False


def is_private_helper_fn(node: ast.AST) -> bool:
    """True per helper privati non-dunder e non-fixture."""
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    is_dunder = node.name.startswith("__") and node.name.endswith("__")
    return node.name.startswith("_") and not is_dunder and not is_pytest_fixture(node)


def count_effective_loc(fn_node: ast.AST, source_lines: Optional[Sequence[str]] = None) -> int:
    """Conta le righe effettive non vuote, non commento e non docstring."""
    if source_lines is None:
        unparsed = ast.unparse(fn_node).splitlines()
        return max(0, len(unparsed) - 1)
    start = max(1, int(getattr(fn_node, "lineno", 1)))
    end = max(start, int(getattr(fn_node, "end_lineno", 1)))
    doc_span: Optional[Tuple[int, int]] = None
    body = getattr(fn_node, "body", ())
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
        doc_span = (int(body[0].lineno), int(getattr(body[0], "end_lineno", body[0].lineno)))
    eff = 0
    for idx in range(start + 1, min(len(source_lines), end) + 1):
        if doc_span and doc_span[0] <= idx <= doc_span[1]:
            continue
        stripped = source_lines[idx - 1].strip()
        if stripped and not stripped.startswith("#"):
            eff += 1
    return eff


def _is_os_env_or_sys_mod(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and ((node.value.id == "os" and node.attr == "environ") or (node.value.id == "sys" and node.attr == "modules"))
    )


def _is_patch_or_mock_call(func: ast.AST) -> bool:
    if isinstance(func, ast.Name):
        return func.id in _MOCK_OR_PATCH_NAMES
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr in _MOCK_OR_PATCH_NAMES:
        return True
    if func.attr == "context":
        return (isinstance(func.value, ast.Name) and func.value.id == "MonkeyPatch") or (
            isinstance(func.value, ast.Attribute) and func.value.attr == "MonkeyPatch"
        )
    if func.attr in _PATCH_SUB_ATTRS:
        return (isinstance(func.value, ast.Name) and func.value.id == "patch") or (
            isinstance(func.value, ast.Attribute) and func.value.attr == "patch"
        )
    return False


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
    if not isinstance(target, ast.Attribute) or not (root := _attr_root_name(target.value)) or root in ("self", "cls"):
        return False
    return root in imported_names or root in _GLOBAL_MODULE_NAMES or root not in local_names


def _count_direct_env_mod_targets(node: ast.AST, imported_names: Set[str], local_names: Set[str]) -> int:
    if isinstance(node, (ast.Assign, ast.Delete)):
        return sum(1 for t in node.targets if _is_direct_mut_target(t, imported_names, local_names))
    if isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        return 1 if _is_direct_mut_target(node.target, imported_names, local_names) else 0
    return 0


def _count_direct_patch_ops(fn_node: ast.AST, imported_names: Optional[Set[str]] = None) -> int:
    imp, loc = imported_names or set(), _collect_fn_local_names(fn_node)
    return sum(
        1 if (isinstance(n, ast.Call) and _is_direct_patch_call(n)) else _count_direct_env_mod_targets(n, imp, loc)
        for n in ast.walk(fn_node)
    )


def _collect_scope_fns(tree: ast.AST, pred: Any) -> Dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    found: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for node in getattr(tree, "body", ()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and pred(node):
            found[node.name] = node
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for meth in node.body:
                if isinstance(meth, (ast.FunctionDef, ast.AsyncFunctionDef)) and pred(meth):
                    found[f"{node.name}.{meth.name}"] = meth
    return found


def _collect_private_helper_nodes(tree: ast.AST) -> Dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return _collect_scope_fns(tree, is_private_helper_fn)


def _collect_fixture_nodes(tree: ast.AST) -> Dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return _collect_scope_fns(tree, is_pytest_fixture)


def _iter_used_fixture_keys(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef, fixture_keys: Set[str], class_name: Optional[str] = None,
) -> List[str]:
    names = list(_fn_param_names(fn_node))
    for dec in fn_node.decorator_list:
        if isinstance(dec, ast.Call):
            fn = dec.func
            if (fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")) == "usefixtures":
                names.extend(a.value for a in dec.args if isinstance(a, ast.Constant) and isinstance(a.value, str))
    matched: List[str] = []
    for nm in names:
        cand = f"{class_name}.{nm}" if (class_name and f"{class_name}.{nm}" in fixture_keys) else nm
        if cand in fixture_keys and cand not in matched:
            matched.append(cand)
    return matched


def _iter_called_helper_keys(fn_node: ast.AST, helper_keys: Set[str], class_name: Optional[str] = None) -> List[str]:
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
    h_key: str, direct_map: Dict[str, int], call_sites_map: Dict[str, List[str]], memo: Dict[str, int], visiting: Set[str],
) -> int:
    if h_key in memo:
        return memo[h_key]
    if h_key in visiting:
        return 0
    visiting.add(h_key)
    total = direct_map[h_key] + sum(_resolve_helper_transitive_ops(c, direct_map, call_sites_map, memo, visiting) for c in call_sites_map.get(h_key, ()))
    visiting.remove(h_key)
    memo[h_key] = total
    return total


def _collect_test_fn_targets(tree: ast.AST) -> List[Tuple[str, Optional[str], ast.FunctionDef | ast.AsyncFunctionDef]]:
    targets: List[Tuple[str, Optional[str], ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for node in getattr(tree, "body", ()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            targets.append((node.name, None, node))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            targets.extend((f"{node.name}::{m.name}", node.name, m) for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test_"))
    return targets


def _build_helper_ops_map(tree: ast.AST, imported_names: Set[str]) -> Tuple[Dict[str, int], Set[str], Set[str]]:
    helpers, fixtures = _collect_private_helper_nodes(tree), _collect_fixture_nodes(tree)
    all_helpers, fixture_keys = {**helpers, **fixtures}, set(fixtures.keys())
    all_keys = set(all_helpers.keys())
    direct_map = {k: _count_direct_patch_ops(fn, imported_names) for k, fn in all_helpers.items()}
    call_sites_map: Dict[str, List[str]] = {}
    for k, fn in all_helpers.items():
        cls_nm = k.split(".", 1)[0] if "." in k else None
        callees = _iter_called_helper_keys(fn, all_keys, cls_nm)
        if k in fixture_keys:
            callees.extend(fk for fk in _iter_used_fixture_keys(fn, fixture_keys, cls_nm) if fk not in callees)
        call_sites_map[k] = callees
    helper_ops: Dict[str, int] = {}
    for k in all_helpers:
        _resolve_helper_transitive_ops(k, direct_map, call_sites_map, helper_ops, set())
    return helper_ops, all_keys, fixture_keys


def count_transitive_patch_ops(tree: ast.AST) -> Dict[str, Any]:
    """Analizzatore AST a 2 passate per patch/mock/env/sys.modules/attr diretti e transitivi (inclusi fixture)."""
    imported_names = _collect_module_import_names(tree)
    helper_ops, all_keys, fixture_keys = _build_helper_ops_map(tree, imported_names)
    per_test, per_test_details, total_ops = {}, [], 0
    for sym, cls_name, fn_node in _collect_test_fn_targets(tree):
        direct = _count_direct_patch_ops(fn_node, imported_names)
        called, used_fix = _iter_called_helper_keys(fn_node, all_keys, cls_name), _iter_used_fixture_keys(fn_node, fixture_keys, cls_name)
        trans = sum(helper_ops.get(c, 0) for c in called) + sum(helper_ops.get(fk, 0) for fk in used_fix if fk not in called)
        ops = direct + trans
        per_test[sym], total_ops = ops, total_ops + ops
        per_test_details.append({"symbol": sym, "lineno": int(fn_node.lineno), "direct": direct, "transitive": trans, "total": ops})
    return {
        "per_test": per_test, "per_test_details": per_test_details, "total_mock_refs": total_ops,
        "mock_refs": total_ops, "test_count": len(per_test_details), "patch_helpers": {k: v for k, v in helper_ops.items() if v > 0},
    }


def _seq_expr_len(node: Optional[ast.AST], depth: int = 0) -> int:
    if isinstance(node, (ast.Tuple, ast.List)):
        if depth >= 6:
            return len(node.elts)
        return sum(max(1, _seq_expr_len(e, depth + 1)) for e in node.elts)
    if isinstance(node, ast.Dict):
        if depth >= 6:
            return len(node.keys)
        return sum(max(1, _seq_expr_len(v, depth + 1)) for v in node.values)
    return 0


def _collect_local_seq_vars(fn_node: ast.AST, helper_ret_lens: Optional[Dict[str, int]] = None) -> Dict[str, int]:
    var_lens: Dict[str, int] = {}
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Assign):
            val_len = _resolve_expr_seq_len(node.value, var_lens, helper_ret_lens)
            if val_len > 0:
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        var_lens[tgt.id] = max(var_lens.get(tgt.id, 0), val_len)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            val_len = _resolve_expr_seq_len(node.value, var_lens, helper_ret_lens)
            if val_len > 0:
                var_lens[node.target.id] = max(var_lens.get(node.target.id, 0), val_len)
    return var_lens


def _resolve_expr_seq_len(expr: ast.AST, var_lens: Dict[str, int], helper_ret_lens: Optional[Dict[str, int]] = None) -> int:
    if (lit_len := _seq_expr_len(expr)) > 0:
        return lit_len
    if isinstance(expr, ast.Name):
        return var_lens.get(expr.id, 0)
    if helper_ret_lens and isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
        return helper_ret_lens.get(expr.func.id, 0)
    return 0


def compute_helper_return_seq_len(fn_node: ast.AST) -> Tuple[int, bool]:
    """Restituisce (max_returned_seq_len, returns_dict) per un helper locale."""
    var_lens = _collect_local_seq_vars(fn_node)
    max_len = 0
    returns_dict = False
    stack: List[ast.AST] = list(getattr(fn_node, "body", ()))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.Return) and node.value is not None:
            if isinstance(node.value, ast.Dict):
                returns_dict = True
            max_len = max(max_len, _resolve_expr_seq_len(node.value, var_lens))
        stack.extend(ast.iter_child_nodes(node))
    return max_len, returns_dict


def helper_raises_assertion_error(fn_node: ast.AST) -> bool:
    """True se il corpo della funzione solleva AssertionError."""
    stack: List[ast.AST] = list(getattr(fn_node, "body", ()))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.Raise) and node.exc is not None:
            exc = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            name = exc.id if isinstance(exc, ast.Name) else (exc.attr if isinstance(exc, ast.Attribute) else "")
            if name == "AssertionError":
                return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def _fn_param_names(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> Set[str]:
    pos = [*fn_node.args.posonlyargs, *fn_node.args.args, *fn_node.args.kwonlyargs]
    names = {a.arg for a in pos if a.arg not in ("self", "cls")}
    if fn_node.args.vararg:
        names.add(fn_node.args.vararg.arg)
    if fn_node.args.kwarg:
        names.add(fn_node.args.kwarg.arg)
    return names


def _is_assert_wrapper_helper(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> Tuple[bool, int]:
    """Rileva helper che sollevano AssertionError o wrappano ast.Assert sui propri parametri."""
    stack: List[ast.AST] = list(fn_node.body)
    assert_nodes: List[ast.Assert] = []
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.Assert):
            assert_nodes.append(node)
        stack.extend(ast.iter_child_nodes(node))
    if helper_raises_assertion_error(fn_node):
        return True, int(fn_node.lineno)
    if not assert_nodes:
        return False, 0
    low_name = fn_node.name.lower()
    if low_name.startswith(("_assert", "_must")):
        return True, int(assert_nodes[0].lineno)
    params = _fn_param_names(fn_node)
    if not params:
        return False, 0
    uses_param_in_assert = any(
        isinstance(sub, ast.Name) and sub.id in params
        for a_node in assert_nodes
        for sub in ast.walk(a_node.test)
    )
    if uses_param_in_assert or low_name.startswith(_WRAPPER_NAME_PREFIXES):
        return True, int(assert_nodes[0].lineno)
    return False, 0


def _make_viol(rule_id: str, rel_path: str, symbol: str, line_number: int, severity: str, message: str) -> Dict[str, Any]:
    return {"rule_id": rule_id, "file_path": rel_path, "symbol_name": symbol, "line_number": line_number, "severity": severity, "message": message}


def _collect_helper_goodhart_viols(
    helpers: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef], source_lines: Optional[Sequence[str]], rel_path: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    viols: List[Dict[str, Any]] = []
    helper_ret_lens: Dict[str, int] = {}
    for h_key, fn_node in helpers.items():
        eff_loc = count_effective_loc(fn_node, source_lines)
        ret_len, ret_dict = compute_helper_return_seq_len(fn_node)
        helper_ret_lens[h_key] = ret_len
        if "." not in h_key:
            helper_ret_lens[fn_node.name] = ret_len
        is_mega = fn_node.name.startswith(_MEGA_RUNNER_PREFIXES) and (eff_loc > 25 or ret_len >= 2 or ret_dict)
        if eff_loc > MAX_TEST_HELPER_LOC or is_mega:
            viols.append(_make_viol("QD-TEST-HELPER-MAX-LOC", rel_path, h_key, int(fn_node.lineno), "HIGH", f"Private test helper '{h_key}' violates helper limit (eff_loc={eff_loc}/{MAX_TEST_HELPER_LOC}, ret_len={ret_len})."))
        is_wrap, wrap_ln = _is_assert_wrapper_helper(fn_node)
        if is_wrap:
            viols.append(_make_viol("QD-TEST-ASSERT-WRAPPER", rel_path, h_key, wrap_ln, "HIGH", f"Private test helper '{h_key}' acts as an assertion/AssertionError wrapper."))
    return viols, helper_ret_lens


def _is_packed_assert_compare(node: ast.Assert, var_lens: Dict[str, int], helper_ret_lens: Dict[str, int]) -> bool:
    if not isinstance(node.test, ast.Compare):
        return False
    for side in (node.test.left, *node.test.comparators):
        if isinstance(side, (ast.Tuple, ast.List, ast.Dict)) and _seq_expr_len(side) > MAX_PACKED_COMPARE_ELTS:
            return True
        if isinstance(side, ast.Call) and isinstance(side.func, ast.Name) and helper_ret_lens.get(side.func.id, 0) > MAX_PACKED_COMPARE_ELTS:
            return True
        if isinstance(side, ast.Name) and var_lens.get(side.id, 0) > MAX_PACKED_COMPARE_ELTS:
            return True
    return False


def _collect_packed_assert_viols(tree: ast.AST, rel_path: str, helper_ret_lens: Dict[str, int]) -> List[Dict[str, Any]]:
    viols: List[Dict[str, Any]] = []
    for sym, _cls_name, fn_node in _collect_test_fn_targets(tree):
        var_lens = _collect_local_seq_vars(fn_node, helper_ret_lens)
        for node in ast.walk(fn_node):
            if isinstance(node, ast.Assert) and _is_packed_assert_compare(node, var_lens, helper_ret_lens):
                viols.append(_make_viol("QD-TEST-PACKED-ASSERT", rel_path, sym, int(getattr(node, "lineno", fn_node.lineno)), "MEDIUM", f"Packed assertion (> {MAX_PACKED_COMPARE_ELTS} elements) detected in '{sym}'."))
    return viols


def collect_l1_prod_modules(tree: ast.AST) -> Set[str]:
    """Raccoglie i moduli di produzione importati o caricati in un nodo AST."""
    mods: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and (m := node.module.lower()).startswith(("_internal.", "scripts.")):
            parts = m.split(".")
            mods.add(".".join(parts[:3]) if len(parts) >= 3 else m)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if (m := alias.name.lower()).startswith(("_internal.", "scripts.")):
                    mods.add(m)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("load_nk_script_module", "load_script_by_relpath"):
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                mods.add(node.args[0].value.lower())
    return mods


_FORBIDDEN_CALL_ATTRS = frozenset({"subTest", "skip", "skipTest", "xfail", "importorskip", "skipif"})
_SPEC_REQUIRED_MOCK_CALLS = frozenset({"Mock", "MagicMock", "AsyncMock", "patch"})


def find_forbidden_constructs(fn_node: ast.AST) -> List[Tuple[int, str]]:
    """Individua chiamate vietate (subTest, skip, xfail, etc.) nei test."""
    found: List[Tuple[int, str]] = []
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if name in _FORBIDDEN_CALL_ATTRS:
                found.append((int(getattr(node, "lineno", 1)), name))
    return found


def match_spec_mock_name(fn: ast.AST) -> Optional[str]:
    """Identifica chiamate Mock/MagicMock/AsyncMock/patch/patch.object soggette a spec."""
    if isinstance(fn, ast.Name):
        return fn.id if fn.id in _SPEC_REQUIRED_MOCK_CALLS else None
    if not isinstance(fn, ast.Attribute):
        return None
    if fn.attr in _SPEC_REQUIRED_MOCK_CALLS:
        return fn.attr
    base = fn.value.id if isinstance(fn.value, ast.Name) else (fn.value.attr if isinstance(fn.value, ast.Attribute) else "")
    return "patch.object" if fn.attr == "object" and base == "patch" else None


def _collect_fixture_goodhart_viols(
    fixtures: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef], source_lines: Optional[Sequence[str]], rel_path: str,
) -> List[Dict[str, Any]]:
    viols: List[Dict[str, Any]] = []
    for f_key, fn_node in fixtures.items():
        if (eff_loc := count_effective_loc(fn_node, source_lines)) > MAX_TEST_HELPER_LOC:
            viols.append(_make_viol("QD-TEST-HELPER-MAX-LOC", rel_path, f_key, int(fn_node.lineno), "HIGH", f"Pytest fixture '{f_key}' violates helper limit (eff_loc={eff_loc}/{MAX_TEST_HELPER_LOC})."))
        if (eff_loc > 5 or helper_raises_assertion_error(fn_node)) and (wrap := _is_assert_wrapper_helper(fn_node))[0]:
            viols.append(_make_viol("QD-TEST-ASSERT-WRAPPER", rel_path, f_key, wrap[1], "HIGH", f"Pytest fixture '{f_key}' acts as an assertion/AssertionError wrapper."))
    return viols


def _collect_lambda_table_viols(tree: ast.AST, rel_path: str) -> List[Dict[str, Any]]:
    viols: List[Dict[str, Any]] = []
    for stmt in getattr(tree, "body", ()):
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and (lam_cnt := sum(1 for n in ast.walk(stmt) if isinstance(n, ast.Lambda))) > MAX_LAMBDA_TABLE_NODES:
            tgt = stmt.target if isinstance(stmt, ast.AnnAssign) else stmt.targets[0]
            sym = tgt.id if isinstance(tgt, ast.Name) else ast.unparse(tgt)
            viols.append(_make_viol("QD-TEST-LAMBDA-TABLE", rel_path, sym, int(stmt.lineno), "MEDIUM", f"Module-level lambda table '{sym}' has {lam_cnt} lambdas (> {MAX_LAMBDA_TABLE_NODES})."))
    return viols


def _top_level_seq_len(expr: Optional[ast.AST], seq_vars: Dict[str, int]) -> int:
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        return len(expr.elts)
    if isinstance(expr, ast.Dict):
        return len(expr.keys)
    if isinstance(expr, ast.Name):
        return seq_vars.get(expr.id, 0)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "enumerate" and expr.args:
        return _top_level_seq_len(expr.args[0], seq_vars)
    return 0


def _collect_top_seq_vars(node: ast.AST, base_vars: Optional[Dict[str, int]] = None) -> Dict[str, int]:
    seq_vars = dict(base_vars or {})
    for sub in getattr(node, "body", ()) if isinstance(node, ast.Module) else ast.walk(node):
        if isinstance(sub, ast.Assign) and (ln := _top_level_seq_len(sub.value, seq_vars)) > 0:
            for tgt in sub.targets:
                if isinstance(tgt, ast.Name):
                    seq_vars[tgt.id] = max(seq_vars.get(tgt.id, 0), ln)
        elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and sub.value is not None and (ln := _top_level_seq_len(sub.value, seq_vars)) > 0:
            seq_vars[sub.target.id] = max(seq_vars.get(sub.target.id, 0), ln)
    return seq_vars


def _loop_has_assert(stmts: Sequence[ast.stmt]) -> bool:
    stack: List[ast.AST] = list(stmts)
    while stack:
        if isinstance((node := stack.pop()), _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.Assert):
            return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def _collect_for_assert_pack_viols(
    tree: ast.AST, rel_path: str, helpers: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef], fixtures: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
) -> List[Dict[str, Any]]:
    viols, mod_vars = [], _collect_top_seq_vars(tree)
    for sym, fn_node in [(s, f) for s, _c, f in _collect_test_fn_targets(tree)] + list(helpers.items()) + list(fixtures.items()):
        seq_vars, stack = _collect_top_seq_vars(fn_node, mod_vars), list(fn_node.body)
        while stack:
            if isinstance((node := stack.pop()), _NESTED_SCOPE_TYPES):
                continue
            if isinstance(node, (ast.For, ast.AsyncFor)) and (cnt := _top_level_seq_len(node.iter, seq_vars)) > MAX_FOR_ASSERT_PACK_ELTS and _loop_has_assert(node.body):
                viols.append(_make_viol("QD-TEST-FOR-ASSERT-PACK", rel_path, sym, int(node.lineno), "MEDIUM", f"Loop over {cnt} items (> {MAX_FOR_ASSERT_PACK_ELTS}) with assert in '{sym}'."))
            stack.extend(ast.iter_child_nodes(node))
    return viols


def collect_anti_goodhart_violations(
    tree: ast.AST, *, filename: str = "<target>", rel_path: str = "<target>", source_code: Optional[str] = None,
    external_app: bool = False,
) -> List[Dict[str, Any]]:
    """Raccoglie violazioni Anti-Goodhart su helper, fixture, lambda-table, for-assert-pack e monkeypatch."""
    eff_path = rel_path if rel_path != "<target>" else filename
    lines, helpers, fixtures = (source_code.splitlines() if source_code is not None else None), _collect_private_helper_nodes(tree), _collect_fixture_nodes(tree)
    viols, helper_ret_lens = _collect_helper_goodhart_viols(helpers, lines, eff_path)
    viols.extend(_collect_fixture_goodhart_viols(fixtures, lines, eff_path))
    viols.extend(_collect_packed_assert_viols(tree, eff_path, helper_ret_lens))
    if not external_app:
        viols.extend(_collect_lambda_table_viols(tree, eff_path))
        viols.extend(_collect_for_assert_pack_viols(tree, eff_path, helpers, fixtures))
        for item in count_transitive_patch_ops(tree)["per_test_details"]:
            if item["total"] > MAX_TEST_MONKEYPATCH_SETATTR:
                viols.append(_make_viol("QD-TEST-MONKEYPATCH-CAP", eff_path, item["symbol"], item["lineno"], "MEDIUM", f"Test '{item['symbol']}' transitive patch ops {item['total']} > {MAX_TEST_MONKEYPATCH_SETATTR}."))
    return viols
