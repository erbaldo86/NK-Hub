# [ROLE]: Pure-AST constant/truthiness evaluators, target classification, and SQL taint helpers.
"""Valutatori costanti pure-AST, classificazione target e analisi taint SQL 1-hop SAST."""

from __future__ import annotations

import ast
import re
from typing import Any, List, Optional, Set, Tuple

from _internal.ast_guard_validator.sast_sql_safety import (
    is_safe_static_sql_iterable,
    is_safe_static_sql_str,
)

_MAX_STR_REPEAT: int = 4096
_TRUTHY_CAST_SYMS = ("bool", "int", "str", "builtins.bool", "builtins.int", "builtins.str")
SQL_INJ_KEYWORD_RE = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE|DROP|ALTER)\s", re.IGNORECASE)
ENV_VAR_NAMES_PATTERN: str = (
    "(?:" + "|".join(("TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")) + ")"
)
LITERAL_ENV_PATH_RE = re.compile(
    "(?:"
    + chr(37)
    + ENV_VAR_NAMES_PATTERN
    + chr(37)
    + r"|\$env:"
    + ENV_VAR_NAMES_PATTERN
    + r"\b|\$\{env:"
    + ENV_VAR_NAMES_PATTERN
    + r"\})",
    re.IGNORECASE,
)


def eval_int_or_none(node: Optional[ast.AST]) -> Tuple[bool, Optional[int]]:
    if node is None:
        return True, None
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
    ):
        return True, node.value
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, int)
    ):
        return True, -node.operand.value
    return False, None


def eval_const_mult_str(checker: Any, node: ast.BinOp) -> Optional[str]:
    """Valuta espressioni stringa moltiplicate per intero costante (es. '.' * 2)."""
    if not isinstance(node.op, ast.Mult):
        return None
    for str_node, count_node in ((node.left, node.right), (node.right, node.left)):
        base_s = checker._eval_const_str_expr(str_node)
        ok_n, count_n = eval_int_or_none(count_node)
        if base_s is not None and ok_n and count_n is not None:
            if count_n <= 0:
                return ""
            return (
                None
                if (count_n > _MAX_STR_REPEAT or len(base_s) * count_n > _MAX_STR_REPEAT)
                else (base_s * count_n)
            )
    return None


def _eval_const_unary(checker: Any, node: ast.UnaryOp) -> Tuple[bool, Any]:
    ok, val = _eval_const_operand(checker, node.operand)
    if not ok:
        return False, None
    if isinstance(node.op, ast.Not):
        return True, not bool(val)
    if isinstance(node.op, (ast.USub, ast.UAdd)) and isinstance(val, (int, float)):
        return True, (-val if isinstance(node.op, ast.USub) else +val)
    return (
        (True, ~val)
        if (isinstance(node.op, ast.Invert) and isinstance(val, int) and not isinstance(val, bool))
        else (False, None)
    )


def _eval_const_container(checker: Any, node: ast.AST) -> Tuple[bool, Any]:
    vals: List[Any] = []
    for elt in getattr(node, "elts", ()):
        ok, v = _eval_const_operand(checker, elt)
        if not ok:
            return False, None
        vals.append(v)
    if isinstance(node, (ast.Tuple, ast.List)):
        return True, (tuple(vals) if isinstance(node, ast.Tuple) else vals)
    try:
        return True, set(vals)
    except TypeError:
        return False, None


_NUM_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
}


def _eval_const_binop(checker: Any, node: ast.BinOp) -> Tuple[bool, Any]:
    if (const_s := checker._eval_const_str_expr(node)) is not None:
        return True, const_s
    ok_l, l_val = _eval_const_operand(checker, node.left)
    ok_r, r_val = _eval_const_operand(checker, node.right)
    fn = _NUM_BINOPS.get(type(node.op))
    if not (
        ok_l and ok_r and fn and isinstance(l_val, (int, float)) and isinstance(r_val, (int, float))
    ):
        return False, None
    return True, fn(l_val, r_val)


def _eval_const_name(checker: Any, name: str) -> Tuple[bool, Any]:
    if name in getattr(checker, "_const_str_vars", {}):
        return True, checker._const_str_vars[name]
    if name in getattr(checker, "_const_truthy_vars", {}):
        return True, True
    return (True, False) if name in getattr(checker, "_const_falsy_vars", ()) else (False, None)


def _eval_const_operand(checker: Any, node: ast.AST) -> Tuple[bool, Any]:
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, ast.Name):
        return _eval_const_name(checker, node.id)
    if isinstance(node, ast.UnaryOp):
        return _eval_const_unary(checker, node)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return _eval_const_container(checker, node)
    return _eval_const_binop(checker, node) if isinstance(node, ast.BinOp) else (False, None)


_OPS_CMP = (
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


def _apply_cmp_op(op: ast.cmpop, left: Any, right: Any) -> Tuple[bool, bool]:
    fn = next((f for cls, f in _OPS_CMP if isinstance(op, cls)), None)
    if fn is None:
        return False, False
    try:
        return True, bool(fn(left, right))
    except TypeError:
        return False, False


def eval_const_compare(checker: Any, node: ast.Compare) -> Tuple[bool, bool]:
    """Valuta un nodo ast.Compare tra soli operandi costanti (es. 1 == 1)."""
    ok_l, cur_left = _eval_const_operand(checker, node.left)
    if not ok_l:
        return False, False
    for op, comp in zip(node.ops, node.comparators):
        ok_r, cur_right = _eval_const_operand(checker, comp)
        if not ok_r:
            return False, False
        ok_cmp, matched = _apply_cmp_op(op, cur_left, cur_right)
        if not ok_cmp:
            return False, False
        if not matched:
            return True, False
        cur_left = cur_right
    return True, True


def _is_truthy_not(checker: Any, operand: ast.AST) -> bool:
    if isinstance(operand, ast.Constant):
        return not bool(operand.value)
    if isinstance(operand, (ast.List, ast.Tuple, ast.Set)):
        return len(operand.elts) == 0
    if isinstance(operand, ast.Dict):
        return len(operand.keys) == 0
    if isinstance(operand, ast.Compare):
        ok_cmp, cmp_val = eval_const_compare(checker, operand)
        return bool(ok_cmp and not cmp_val)
    return False


def _is_truthy_unary(checker: Any, node: ast.UnaryOp) -> bool:
    if isinstance(node.op, ast.Not):
        return _is_truthy_not(checker, node.operand)
    if (
        isinstance(node.op, (ast.USub, ast.UAdd))
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, (int, float))
    ):
        return bool(-node.operand.value if isinstance(node.op, ast.USub) else +node.operand.value)
    if (
        isinstance(node.op, ast.Invert)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, int)
    ):
        return bool(~node.operand.value)
    return False


def _is_truthy_boolop(checker: Any, node: ast.BoolOp) -> bool:
    agg = any if isinstance(node.op, ast.Or) else (all if isinstance(node.op, ast.And) else None)
    return agg(is_truthy_constant_expr(checker, v) for v in node.values) if agg else False


def _is_truthy_atom_or_call(checker: Any, node: ast.AST) -> Tuple[bool, bool]:
    if isinstance(node, ast.Constant):
        return True, bool(node.value)
    if isinstance(node, ast.Name):
        return True, bool(checker._const_truthy_vars.get(node.id, False))
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return True, len(node.elts) > 0
    if isinstance(node, ast.Dict):
        return True, len(node.keys) > 0
    if isinstance(node, ast.JoinedStr):
        s = checker._eval_const_str_expr(node)
        return True, (bool(s) if s is not None else len(node.values) > 0)
    return False, False


def is_truthy_constant_expr(checker: Any, node: ast.AST) -> bool:
    """Determina se un nodo AST e una costante truthy preservando i parametri dinamici."""
    handled, atom_val = _is_truthy_atom_or_call(checker, node)
    if handled:
        return atom_val
    if isinstance(node, ast.Compare):
        ok_cmp, cmp_val = eval_const_compare(checker, node)
        return bool(ok_cmp and cmp_val)
    if isinstance(node, ast.UnaryOp):
        return _is_truthy_unary(checker, node)
    if isinstance(node, ast.BoolOp):
        return _is_truthy_boolop(checker, node)
    if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Constant):
        return is_truthy_constant_expr(checker, node.body if bool(node.test.value) else node.orelse)
    return bool(
        isinstance(node, ast.Call)
        and checker._resolve_symbol_expr(node.func) in _TRUTHY_CAST_SYMS
        and len(node.args) == 1
        and is_truthy_constant_expr(checker, node.args[0])
    )


def _is_falsy_composite_expr(checker: Any, node: ast.AST) -> bool:
    if isinstance(node, ast.BoolOp):
        agg = (
            any if isinstance(node.op, ast.And) else (all if isinstance(node.op, ast.Or) else None)
        )
        return agg(is_falsy_constant_expr(checker, v) for v in node.values) if agg else False
    if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Constant):
        return is_falsy_constant_expr(checker, node.body if bool(node.test.value) else node.orelse)
    if (
        isinstance(node, ast.Call)
        and checker._resolve_symbol_expr(node.func) in ("bool", "builtins.bool")
        and len(node.args) == 1
    ):
        return is_falsy_constant_expr(checker, node.args[0])
    return False


def is_falsy_constant_expr(checker: Any, node: ast.AST) -> bool:
    """Restituisce True SOLO se il nodo AST e staticamente garantito falsy."""
    if isinstance(node, ast.Constant):
        return not bool(node.value)
    if isinstance(node, ast.Name):
        return node.id in getattr(checker, "_const_falsy_vars", ())
    if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        return len(node.keys if isinstance(node, ast.Dict) else node.elts) == 0
    if isinstance(node, ast.Compare):
        ok_cmp, cmp_val = eval_const_compare(checker, node)
        return bool(ok_cmp and not cmp_val)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return is_truthy_constant_expr(checker, node.operand)
    return _is_falsy_composite_expr(checker, node)


def _is_test_target_path(basename: str, path_parts: List[str], explicit_flag: bool) -> bool:
    return (
        explicit_flag
        or basename == "conftest.py"
        or "tests" in path_parts
        or basename.startswith("test_")
        or basename.endswith("_test.py")
    )


def _is_self_validator_path(parent_parts: List[str], basename: str, has_app_parent: bool) -> bool:
    if has_app_parent:
        return False
    return (parent_parts[-1:] == ["scripts"] and basename == "ast_guard_validator.py") or (
        len(parent_parts) >= 3
        and parent_parts[-3:] == ["scripts", "_internal", "ast_guard_validator"]
    )


def _is_hub_scripts_path(parent_parts: List[str], app_segments: Set[str]) -> bool:
    scripts_idx = max((i for i, seg in enumerate(parent_parts) if seg == "scripts"), default=-1)
    if scripts_idx < 0:
        return False
    first_app_idx = min(
        (i for i, seg in enumerate(parent_parts) if seg in app_segments), default=-1
    )
    return first_app_idx < 0 or scripts_idx < first_app_idx


def classify_target_context(
    target_file: str, is_test_file_flag: bool
) -> Tuple[str, bool, bool, bool, bool]:
    """Classifica contesto test, self-validator, src_app e business app dal target."""
    norm_target = (str(target_file) if target_file is not None else "").strip().replace("\\", "/")
    path_parts = [p.lower() for p in norm_target.split("/") if p]
    basename, parent_parts = (
        (path_parts[-1] if path_parts else ""),
        (path_parts[:-1] if len(path_parts) > 1 else []),
    )
    is_test = _is_test_target_path(basename, path_parts, bool(is_test_file_flag))
    app_segments = {"src_app", "src", "app"}
    has_app_parent = any(seg in app_segments for seg in parent_parts)
    is_self_val = _is_self_validator_path(parent_parts, basename, has_app_parent)
    in_app = (
        has_app_parent
        and norm_target not in ("", "<target>", "<unknown>", "<string>")
        and not _is_hub_scripts_path(parent_parts, app_segments)
        and not is_test
        and not is_self_val
    )
    return (
        norm_target or "<target>",
        is_test,
        is_self_val,
        in_app,
        (in_app and any(seg in ("src_app", "app") for seg in parent_parts)),
    )


def _extract_name_sql_fragment(name: str, checker: Any) -> str:
    const_map = getattr(checker, "_const_str_vars", {})
    if name in const_map:
        return str(const_map[name])
    return "SELECT " if name in getattr(checker, "_sql_keyword_vars", ()) else ""


def extract_static_sql_fragments(node: ast.AST, checker: Any = None) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and checker is not None:
        return _extract_name_sql_fragment(node.id, checker)
    if isinstance(node, ast.JoinedStr):
        return "".join(extract_static_sql_fragments(p, checker) for p in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return extract_static_sql_fragments(node.left, checker) + extract_static_sql_fragments(
            node.right, checker
        )
    return ""


def _classify_sql_inj_vector(checker: Any, sql_node: ast.AST) -> Tuple[str, str]:
    if isinstance(sql_node, ast.JoinedStr) and any(
        isinstance(p, ast.FormattedValue) for p in sql_node.values
    ):
        return extract_static_sql_fragments(sql_node, checker), "f-string"
    if isinstance(sql_node, ast.BinOp) and isinstance(sql_node.op, ast.Mod):
        return extract_static_sql_fragments(sql_node.left, checker), "%-formatting"
    if (
        isinstance(sql_node, ast.Call)
        and isinstance(sql_node.func, ast.Attribute)
        and sql_node.func.attr == "format"
    ):
        return extract_static_sql_fragments(sql_node.func.value, checker), ".format()"
    if (
        isinstance(sql_node, ast.BinOp)
        and isinstance(sql_node.op, ast.Add)
        and checker._eval_const_str_expr(sql_node) is None
    ):
        return extract_static_sql_fragments(sql_node, checker), "string concatenation"
    return "", ""


def detect_sql_injection_kind(checker: Any, sql_node: ast.AST) -> Optional[str]:
    """Identifica vettori SQL injection (f-string, %, .format(), +) su query SQL."""
    while isinstance(sql_node, ast.NamedExpr):
        sql_node = sql_node.value
    if is_safe_static_sql_str(checker, sql_node):
        return None
    raw_sql, kind = _classify_sql_inj_vector(checker, sql_node)
    return kind if (kind and SQL_INJ_KEYWORD_RE.search(raw_sql)) else None


def resolve_tainted_sql_name(checker: Any, name: str) -> Optional[str]:
    if name in (taint_map := getattr(checker, "_tainted_sql_vars", {})):
        return str(taint_map[name])
    for frame in reversed(getattr(checker, "_scope_stack", ())):
        if name in frame.get("sql_taint", ()):
            return "tainted variable"
        if name in frame.get("locals", ()):
            return None
    return None


def update_sql_taint_for_name(checker: Any, name: str, value_node: ast.AST) -> None:
    if not hasattr(checker, "_tainted_sql_vars"):
        return
    if scope_stack := getattr(checker, "_scope_stack", None):
        scope_stack[-1]["locals"].add(name)
    taint_kind = detect_sql_injection_kind(checker, value_node)
    if taint_kind is None and isinstance(value_node, ast.Name):
        taint_kind = resolve_tainted_sql_name(checker, value_node.id)
    if taint_kind:
        checker._tainted_sql_vars[name] = taint_kind
    else:
        checker._tainted_sql_vars.pop(name, None)
    if scope_stack:
        (scope_stack[-1]["sql_taint"].add if taint_kind else scope_stack[-1]["sql_taint"].discard)(
            name
        )


def update_sql_taint_augassign(
    checker: Any, name: str, op: ast.operator, value_node: ast.AST
) -> None:
    scope_stack = getattr(checker, "_scope_stack", None)
    if isinstance(op, ast.Add):
        if resolve_tainted_sql_name(checker, name):
            return
        if taint_kind := detect_sql_injection_kind(
            checker,
            ast.BinOp(left=ast.Name(id=name, ctx=ast.Load()), op=ast.Add(), right=value_node),
        ):
            checker._tainted_sql_vars[name] = taint_kind
            if scope_stack:
                scope_stack[-1]["sql_taint"].add(name)
            return
    checker._tainted_sql_vars.pop(name, None)
    if scope_stack:
        scope_stack[-1]["sql_taint"].discard(name)


__all__ = [
    "ENV_VAR_NAMES_PATTERN",
    "LITERAL_ENV_PATH_RE",
    "SQL_INJ_KEYWORD_RE",
    "classify_target_context",
    "detect_sql_injection_kind",
    "eval_const_compare",
    "eval_const_mult_str",
    "eval_int_or_none",
    "extract_static_sql_fragments",
    "is_falsy_constant_expr",
    "is_safe_static_sql_iterable",
    "is_safe_static_sql_str",
    "is_truthy_constant_expr",
    "resolve_tainted_sql_name",
    "update_sql_taint_augassign",
    "update_sql_taint_for_name",
]
