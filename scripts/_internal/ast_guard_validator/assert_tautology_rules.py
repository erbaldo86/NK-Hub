# [ROLE]: Pure-AST tautological assertion and control-flow nesting depth evaluators.
"""Valutatori pure-AST per asserzioni tautologiche, zero-assert e profondita di nesting."""

from __future__ import annotations

import ast
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

_NESTED_SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_NestedFuncNode = ast.FunctionDef | ast.AsyncFunctionDef
_CORO_RUNNER_ATTRS: FrozenSet[str] = frozenset(
    {
        "run",
        "run_until_complete",
        "create_task",
        "ensure_future",
        "gather",
        "wait",
        "wait_for",
        "shield",
    }
)
_CALLABLE_RUNNER_MODS: FrozenSet[str] = frozenset({"anyio", "trio"})

_PURE_BINOPS: Dict[type, Any] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
}
_PURE_DIV_MOD_OPS: Dict[type, Any] = {
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
}
_PURE_CMP_OPS: Tuple[Tuple[type, Any], ...] = (
    (ast.Eq, lambda a, b: a == b),
    (ast.NotEq, lambda a, b: a != b),
    (ast.Lt, lambda a, b: a < b),
    (ast.LtE, lambda a, b: a <= b),
    (ast.Gt, lambda a, b: a > b),
    (ast.GtE, lambda a, b: a >= b),
    (ast.Is, lambda a, b: a is b),
    (ast.IsNot, lambda a, b: a is not b),
    (ast.In, lambda a, b: a in b),
    (ast.NotIn, lambda a, b: a not in b),
)


def _eval_pure_const_binop(node: ast.BinOp) -> Tuple[bool, Any]:
    ok_l, lval = _eval_pure_const_node(node.left)
    ok_r, rval = _eval_pure_const_node(node.right)
    if not (ok_l and ok_r):
        return False, None
    op_type = type(node.op)
    try:
        if op_type in _PURE_BINOPS:
            return True, _PURE_BINOPS[op_type](lval, rval)
        if op_type in _PURE_DIV_MOD_OPS and rval != 0:
            return True, _PURE_DIV_MOD_OPS[op_type](lval, rval)
    except TypeError:
        return False, None
    return False, None


def _eval_pure_const_compare(node: ast.Compare) -> Tuple[bool, Any]:
    ok_l, cur_l = _eval_pure_const_node(node.left)
    if not ok_l:
        return False, None
    all_matched = True
    for op, comp in zip(node.ops, node.comparators):
        ok_r, cur_r = _eval_pure_const_node(comp)
        if (
            not ok_r
            or (fn := next((f for cls, f in _PURE_CMP_OPS if isinstance(op, cls)), None)) is None
        ):
            return False, None
        try:
            if not bool(fn(cur_l, cur_r)):
                all_matched = False
        except TypeError:
            return False, None
        cur_l = cur_r
    return True, all_matched


def _eval_pure_const_unary(node: ast.UnaryOp) -> Tuple[bool, Any]:
    ok_o, oval = _eval_pure_const_node(node.operand)
    if not ok_o:
        return False, None
    if isinstance(node.op, ast.Not):
        return True, not bool(oval)
    if isinstance(oval, (int, float)) and not isinstance(oval, bool):
        if isinstance(node.op, ast.USub):
            return True, -oval
        if isinstance(node.op, ast.UAdd):
            return True, +oval
    return False, None


def _eval_pure_const_boolop(node: ast.BoolOp) -> Tuple[bool, Any]:
    vals = [_eval_pure_const_node(v) for v in node.values]
    if not all(ok for ok, _ in vals):
        return False, None
    if isinstance(node.op, ast.And):
        return True, all(bool(v) for _, v in vals)
    return (True, any(bool(v) for _, v in vals)) if isinstance(node.op, ast.Or) else (False, None)


def _eval_pure_const_seq(node: ast.Tuple | ast.List) -> Tuple[bool, Any]:
    items = [_eval_pure_const_node(e) for e in node.elts]
    if not all(ok for ok, _ in items):
        return False, None
    seq = [v for _, v in items]
    return True, tuple(seq) if isinstance(node, ast.Tuple) else seq


def _eval_pure_const_node(node: ast.AST) -> Tuple[bool, Any]:
    """Valuta espressioni pure costanti (incluso 1 + 1 == 2) senza side-effect."""
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, ast.UnaryOp):
        return _eval_pure_const_unary(node)
    if isinstance(node, ast.BinOp):
        return _eval_pure_const_binop(node)
    if isinstance(node, ast.Compare):
        return _eval_pure_const_compare(node)
    if isinstance(node, ast.BoolOp):
        return _eval_pure_const_boolop(node)
    return _eval_pure_const_seq(node) if isinstance(node, (ast.Tuple, ast.List)) else (False, None)


def _is_tautological_or_op(test: ast.BoolOp) -> bool:
    if not isinstance(test.op, ast.Or):
        return False
    pos_dumps: Set[str] = set()
    neg_dumps: Set[str] = set()
    for val in test.values:
        ok_v, c_val = _eval_pure_const_node(val)
        if ok_v and bool(c_val):
            return True
        if isinstance(val, ast.UnaryOp) and isinstance(val.op, ast.Not):
            neg_dumps.add(ast.dump(val.operand, include_attributes=False))
        else:
            pos_dumps.add(ast.dump(val, include_attributes=False))
    return bool(pos_dumps & neg_dumps)


def _is_allow_deny_literal_set(comp: ast.AST) -> bool:
    if not isinstance(comp, (ast.Tuple, ast.List, ast.Set)):
        return False
    if not all(isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in comp.elts):
        return False
    return {str(elt.value).lower() for elt in comp.elts} == {"allow", "deny"}


def _is_tautological_compare(test: ast.Compare) -> bool:
    if len(test.ops) != 1 or len(test.comparators) != 1:
        return False
    op, comp = test.ops[0], test.comparators[0]
    if isinstance(op, (ast.Eq, ast.Is, ast.LtE, ast.GtE)):
        return ast.dump(test.left, include_attributes=False) == ast.dump(
            comp, include_attributes=False
        )
    return isinstance(op, ast.In) and _is_allow_deny_literal_set(comp)


def _is_tautological_isinstance_bool(test: ast.AST) -> bool:
    if not (isinstance(test, ast.Call) and isinstance(test.func, ast.Name)):
        return False
    if test.func.id != "isinstance" or len(test.args) != 2:
        return False
    return isinstance(test.args[1], ast.Name) and test.args[1].id == "bool"


def _is_tautological_assert(node: ast.Assert) -> bool:
    """Riconosce asserzioni sempre vere (assert True, 1+1==2, x==x, x or not x, isinstance bool)."""
    test = node.test
    ok_const, const_val = _eval_pure_const_node(test)
    if ok_const:
        return bool(const_val)
    if isinstance(test, ast.BoolOp):
        return _is_tautological_or_op(test)
    if isinstance(test, ast.Compare):
        return _is_tautological_compare(test)
    return _is_tautological_isinstance_bool(test)


def _is_test_verification_call(call_node: ast.Call) -> bool:
    """Riconosce chiamate di verifica test (pytest.raises, assert*, check_*, verify_*)."""
    target = call_node.func
    name = (
        target.id
        if isinstance(target, ast.Name)
        else (target.attr if isinstance(target, ast.Attribute) else "")
    )
    return bool(name) and (
        name in ("raises", "warns", "fail", "assertRaises")
        or name.startswith(("assert", "_assert", "check_", "verify_"))
    )


def _is_coro_runner_call(call_node: ast.Call) -> bool:
    func = call_node.func
    if isinstance(func, ast.Attribute):
        return func.attr in _CORO_RUNNER_ATTRS
    return isinstance(func, ast.Name) and func.id in (_CORO_RUNNER_ATTRS - {"run"})


def _is_callable_runner_call(call_node: ast.Call) -> bool:
    func = call_node.func
    return bool(
        isinstance(func, ast.Attribute)
        and func.attr == "run"
        and isinstance(func.value, ast.Name)
        and func.value.id in _CALLABLE_RUNNER_MODS
    )


def _extract_coro_targets(expr: ast.AST, coro_vars: Dict[str, str]) -> List[str]:
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
        return [expr.func.id]
    if isinstance(expr, ast.Name) and expr.id in coro_vars:
        return [coro_vars[expr.id]]
    if isinstance(expr, ast.Starred):
        return _extract_coro_targets(expr.value, coro_vars)
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        out: List[str] = []
        for elt in expr.elts:
            out.extend(_extract_coro_targets(elt, coro_vars))
        return out
    return []


def _record_coro_var_assign(node: ast.AST, coro_vars: Dict[str, str]) -> None:
    if isinstance(node, ast.Assign):
        targets, val = node.targets, node.value
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        targets, val = [node.target], node.value
    else:
        return
    callee = val.func.id if (isinstance(val, ast.Call) and isinstance(val.func, ast.Name)) else None
    for target in targets:
        if isinstance(target, ast.Name):
            if callee is not None:
                coro_vars[target.id] = callee
            else:
                coro_vars.pop(target.id, None)


def _record_call_invocations(
    call_node: ast.Call,
    active_defs: Dict[str, _NestedFuncNode],
    coro_vars: Dict[str, str],
    pending_calls: List[Tuple[str, bool, Optional[_NestedFuncNode]]],
) -> None:
    if _is_callable_runner_call(call_node) and call_node.args:
        if isinstance(arg0 := call_node.args[0], ast.Name):
            pending_calls.append((arg0.id, True, active_defs.get(arg0.id)))
    if _is_coro_runner_call(call_node):
        for arg in (*call_node.args, *(kw.value for kw in call_node.keywords)):
            for cname in _extract_coro_targets(arg, coro_vars):
                pending_calls.append((cname, True, active_defs.get(cname)))
    if isinstance(call_node.func, ast.Name):
        fname = call_node.func.id
        pending_calls.append((fname, False, active_defs.get(fname)))


def _resolve_invoked_helpers(
    pending_calls: Sequence[Tuple[str, bool, Optional[_NestedFuncNode]]],
    enclosing_defs: Dict[str, _NestedFuncNode],
    visible_defs: Dict[str, _NestedFuncNode],
    is_root: bool,
) -> List[_NestedFuncNode]:
    invoked: List[_NestedFuncNode] = []
    for name, allows_async, def_at_site in pending_calls:
        target = def_at_site or (enclosing_defs.get(name) if is_root else visible_defs.get(name))
        if target is None:
            continue
        if allows_async or isinstance(target, ast.FunctionDef):
            invoked.append(target)
    return invoked


def _inspect_scope_node(
    node: ast.AST,
    root_name: str,
    root_lineno: int,
    active_defs: Dict[str, _NestedFuncNode],
    coro_vars: Dict[str, str],
    pending_calls: List[Tuple[str, bool, Optional[_NestedFuncNode]]],
    issues: List[Tuple[str, int, str]],
) -> bool:
    if isinstance(node, ast.Assert):
        if _is_tautological_assert(node):
            ln = getattr(node, "lineno", root_lineno)
            issues.append(
                (
                    "QD-TAUTOLOGICAL-ASSERT",
                    ln,
                    f"Tautological assertion in '{root_name}' at line {ln}.",
                )
            )
        return True
    if isinstance(node, ast.Await):
        for cname in _extract_coro_targets(node.value, coro_vars):
            pending_calls.append((cname, True, active_defs.get(cname)))
        return False
    if isinstance(node, ast.Call):
        _record_call_invocations(node, active_defs, coro_vars, pending_calls)
        return _is_test_verification_call(node)
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        _record_coro_var_assign(node, coro_vars)
    return False


def _scan_function_scope(
    scope_node: _NestedFuncNode,
    root_name: str,
    root_lineno: int,
    enclosing_defs: Dict[str, _NestedFuncNode],
    is_root: bool,
) -> Tuple[bool, List[Tuple[str, int, str]], List[_NestedFuncNode], Dict[str, _NestedFuncNode]]:
    has_verify = False
    issues: List[Tuple[str, int, str]] = []
    active_defs: Dict[str, _NestedFuncNode] = {}
    coro_vars: Dict[str, str] = {}
    pending_calls: List[Tuple[str, bool, Optional[_NestedFuncNode]]] = []
    stack: List[ast.AST] = list(reversed(scope_node.body))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            active_defs[node.name] = node
            continue
        if isinstance(node, ast.ClassDef):
            continue
        if _inspect_scope_node(
            node, root_name, root_lineno, active_defs, coro_vars, pending_calls, issues
        ):
            has_verify = True
        if children := list(ast.iter_child_nodes(node)):
            stack.extend(reversed(children))
    visible_defs = {**enclosing_defs, **active_defs}
    invoked = _resolve_invoked_helpers(pending_calls, enclosing_defs, visible_defs, is_root)
    return has_verify, issues, invoked, visible_defs


def find_test_assert_issues(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef, is_test_file: bool
) -> List[Tuple[str, int, str]]:
    """Rileva asserzioni tautologiche o funzioni di test prive di qualunque verifica."""
    if not is_test_file or not fn_node.name.startswith("test_"):
        return []
    issues: List[Tuple[str, int, str]] = []
    has_verify = False
    visited_ids: Set[int] = {id(fn_node)}
    queue: List[Tuple[_NestedFuncNode, Dict[str, _NestedFuncNode], bool]] = [(fn_node, {}, True)]
    while queue:
        cur_fn, enc_defs, is_root = queue.pop(0)
        scope_verify, scope_issues, invoked, visible_defs = _scan_function_scope(
            cur_fn, fn_node.name, fn_node.lineno, enc_defs, is_root
        )
        has_verify = has_verify or scope_verify
        issues.extend(scope_issues)
        for target in invoked:
            if id(target) not in visited_ids:
                visited_ids.add(id(target))
                queue.append((target, visible_defs, False))
    issues.sort(key=lambda item: (item[1], item[0]))
    if not has_verify:
        issues.append(
            (
                "QD-ZERO-ASSERT-TEST",
                fn_node.lineno,
                f"Test function '{fn_node.name}' has zero assertions or verification calls.",
            )
        )
    return issues


def _if_chain_max_depth(stmt: ast.If, depth: int) -> int:
    """Calcola la profondita massima in catene if/elif/else senza inflazionare gli elif."""
    best, cur_if = depth + 1, stmt
    while cur_if is not None:
        best = max(best, _stmt_list_max_depth(cur_if.body, depth + 1))
        if len(cur_if.orelse) == 1 and isinstance(cur_if.orelse[0], ast.If):
            cur_if = cur_if.orelse[0]
        else:
            if cur_if.orelse:
                best = max(best, _stmt_list_max_depth(cur_if.orelse, depth + 1))
            cur_if = None
    return best


def _try_max_depth(stmt: ast.AST, depth: int) -> int:
    """Calcola la profondita massima nei rami body/except/else/finally di un Try."""
    best = _stmt_list_max_depth(getattr(stmt, "body", ()), depth + 1)
    for handler in getattr(stmt, "handlers", ()):
        best = max(best, _stmt_list_max_depth(handler.body, depth + 1))
    for attr in ("orelse", "finalbody"):
        if sub := getattr(stmt, attr, ()):
            best = max(best, _stmt_list_max_depth(sub, depth + 1))
    return best


def _compound_stmt_max_depth(stmt: ast.stmt, depth: int) -> int:
    """Restituisce la profondita massima per singolo statement composto."""
    if isinstance(stmt, _NESTED_SCOPE_TYPES):
        return depth
    if isinstance(stmt, ast.If):
        return _if_chain_max_depth(stmt, depth)
    if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
        best = _stmt_list_max_depth(stmt.body, depth + 1)
        return max(best, _stmt_list_max_depth(stmt.orelse, depth + 1)) if stmt.orelse else best
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return _stmt_list_max_depth(stmt.body, depth + 1)
    stmt_name = type(stmt).__name__
    if stmt_name in ("Try", "TryStar"):
        return _try_max_depth(stmt, depth)
    return (
        max(
            [
                depth + 1,
                *(
                    _stmt_list_max_depth(case.body, depth + 1)
                    for case in getattr(stmt, "cases", ())
                ),
            ]
        )
        if stmt_name == "Match"
        else depth
    )


def _stmt_list_max_depth(stmts: Sequence[ast.stmt], depth: int) -> int:
    """Calcola la profondita massima di annidamento di controllo in un blocco."""
    return max((_compound_stmt_max_depth(stmt, depth) for stmt in stmts), default=depth)


def compute_max_nesting(fn_node: ast.AST) -> int:
    """Restituisce la profondita massima di nesting strutturato dentro fn_node.body."""
    return _stmt_list_max_depth(getattr(fn_node, "body", ()), 0)


__all__ = [
    "compute_max_nesting",
    "find_test_assert_issues",
]
