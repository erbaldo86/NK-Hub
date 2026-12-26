# [ROLE]: Pure-AST tautological assertion and control-flow nesting depth evaluators.
"""Valutatori pure-AST per asserzioni tautologiche, zero-assert e profondita di nesting."""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Sequence, Set, Tuple

_NESTED_SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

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


def find_test_assert_issues(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef, is_test_file: bool
) -> List[Tuple[str, int, str]]:
    """Rileva asserzioni tautologiche o funzioni di test prive di qualunque verifica."""
    if not is_test_file or not fn_node.name.startswith("test_"):
        return []
    issues: List[Tuple[str, int, str]] = []
    has_verify, stack = False, list(fn_node.body)
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.Assert):
            has_verify = True
            if _is_tautological_assert(node):
                ln = getattr(node, "lineno", fn_node.lineno)
                issues.append(
                    (
                        "QD-TAUTOLOGICAL-ASSERT",
                        ln,
                        f"Tautological assertion in '{fn_node.name}' at line {ln}.",
                    )
                )
        elif isinstance(node, ast.Call) and _is_test_verification_call(node):
            has_verify = True
        stack.extend(ast.iter_child_nodes(node))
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
