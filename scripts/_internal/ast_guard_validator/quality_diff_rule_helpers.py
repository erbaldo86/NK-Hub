# -*- coding: utf-8 -*-
"""Helper pure-AST per except silenziosi, valutazione costanti e asserzioni test."""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Optional, Sequence, Tuple

_NESTED_SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _is_broad_exception_type(exc_type: Optional[ast.expr]) -> bool:
    """Verifica se l'handler cattura qualsiasi eccezione (bare, Exception, BaseException)."""
    if exc_type is None:
        return True
    if isinstance(exc_type, ast.Name) and exc_type.id in ("Exception", "BaseException"):
        return True
    if isinstance(exc_type, ast.Tuple):
        return any(_is_broad_exception_type(elt) for elt in exc_type.elts)
    return False


def _is_noop_body(stmts: Sequence[ast.stmt]) -> bool:
    """Restituisce True se il blocco contiene solo pass, Ellipsis o docstring."""
    if not stmts:
        return True
    for st in stmts:
        if isinstance(st, ast.Pass):
            continue
        if (
            isinstance(st, ast.Expr)
            and isinstance(st.value, ast.Constant)
            and (st.value.value is Ellipsis or isinstance(st.value.value, str))
        ):
            continue
        return False
    return True


def find_silent_except_handlers(fn_node: ast.AST) -> List[int]:
    """Individua i numeri di riga di handler except silenziosi dentro la funzione."""
    lines: List[int] = []
    stack: List[ast.AST] = list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.ExceptHandler):
            if _is_broad_exception_type(node.type) and _is_noop_body(node.body):
                lines.append(getattr(node, "lineno", 1))
        stack.extend(ast.iter_child_nodes(node))
    return sorted(lines)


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
    (ast.Eq, lambda a, b: a == b), (ast.NotEq, lambda a, b: a != b),
    (ast.Lt, lambda a, b: a < b), (ast.LtE, lambda a, b: a <= b),
    (ast.Gt, lambda a, b: a > b), (ast.GtE, lambda a, b: a >= b),
    (ast.Is, lambda a, b: a is b), (ast.IsNot, lambda a, b: a is not b),
    (ast.In, lambda a, b: a in b), (ast.NotIn, lambda a, b: a not in b),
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
        if not ok_r:
            return False, None
        fn = next((f for cls, f in _PURE_CMP_OPS if isinstance(op, cls)), None)
        if fn is None:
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
    if isinstance(node.op, ast.Or):
        return True, any(bool(v) for _, v in vals)
    return False, None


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
    if isinstance(node, (ast.Tuple, ast.List)):
        return _eval_pure_const_seq(node)
    return False, None


def _is_tautological_assert(node: ast.Assert) -> bool:
    """Riconosce asserzioni sempre vere (assert True, assert 1 + 1 == 2, assert x == x)."""
    test = node.test
    ok_const, const_val = _eval_pure_const_node(test)
    if ok_const:
        return bool(const_val)
    if (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and len(test.comparators) == 1
        and isinstance(test.ops[0], (ast.Eq, ast.Is, ast.LtE, ast.GtE))
    ):
        left_dump = ast.dump(test.left, include_attributes=False)
        right_dump = ast.dump(test.comparators[0], include_attributes=False)
        return left_dump == right_dump
    return False


def _is_test_verification_call(call_node: ast.Call) -> bool:
    """Riconosce chiamate di verifica test (pytest.raises, assert*, check_*, verify_*)."""
    target = call_node.func
    name = ""
    if isinstance(target, ast.Name):
        name = target.id
    elif isinstance(target, ast.Attribute):
        name = target.attr
    if not name:
        return False
    return name in ("raises", "warns", "fail", "assertRaises") or name.startswith(
        ("assert", "_assert", "check_", "verify_")
    )


def find_test_assert_issues(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef, is_test_file: bool
) -> List[Tuple[str, int, str]]:
    """Rileva asserzioni tautologiche o funzioni di test prive di qualunque verifica."""
    if not is_test_file or not fn_node.name.startswith("test_"):
        return []
    issues: List[Tuple[str, int, str]] = []
    assert_count = 0
    check_calls = 0
    stack: List[ast.AST] = list(fn_node.body)
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.Assert):
            assert_count += 1
            if _is_tautological_assert(node):
                ln = getattr(node, "lineno", fn_node.lineno)
                issues.append(("QD-TAUTOLOGICAL-ASSERT", ln, f"Tautological assertion in '{fn_node.name}' at line {ln}."))
        elif isinstance(node, ast.Call) and _is_test_verification_call(node):
            check_calls += 1
        stack.extend(ast.iter_child_nodes(node))
    if assert_count == 0 and check_calls == 0:
        issues.append(("QD-ZERO-ASSERT-TEST", fn_node.lineno, f"Test function '{fn_node.name}' has zero assertions or verification calls."))
    return issues
