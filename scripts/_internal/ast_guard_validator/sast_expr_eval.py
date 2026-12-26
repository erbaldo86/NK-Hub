# [ROLE]: Pure-AST constant folding, lexical scope binding, and 1-hop SQL taint evaluators.
"""
Valutatori costanti pure-AST, contesto target, scope lessicale, folding stringhe e taint SQL 1-hop
SAST.
"""

from __future__ import annotations

import ast
import re
from typing import Any, List, Optional, Sequence, Set

from _internal.ast_guard_validator.sast_const_eval import (  # noqa: F401
    ENV_VAR_NAMES_PATTERN,
    LITERAL_ENV_PATH_RE,
    SQL_INJ_KEYWORD_RE,
    _MAX_STR_REPEAT,
    _NUM_BINOPS,
    _OPS_CMP,
    _TRUTHY_CAST_SYMS,
    _apply_cmp_op,
    _eval_const_binop,
    _eval_const_container,
    _eval_const_operand,
    _eval_const_unary,
    _is_falsy_composite_expr,
    _is_hub_scripts_path,
    _is_self_validator_path,
    _is_test_target_path,
    _is_truthy_atom_or_call,
    _is_truthy_boolop,
    _is_truthy_not,
    _is_truthy_unary,
    classify_target_context,
    detect_sql_injection_kind,
    eval_const_compare,
    eval_const_mult_str,
    eval_int_or_none,
    extract_static_sql_fragments,
    is_falsy_constant_expr,
    is_safe_static_sql_iterable,
    is_safe_static_sql_str,
    is_truthy_constant_expr,
    resolve_tainted_sql_name,
    update_sql_taint_augassign,
    update_sql_taint_for_name,
)
from _internal.ast_guard_validator.sast_sql_flow import (
    enter_nested_sql_safety_scope,
    restore_sql_safety_state,
    snapshot_sql_safety_state,
)
from _internal.ast_guard_validator.sast_sql_safety import (
    bind_sql_safety_for_name,
    clear_sql_safety_name,
    track_sql_subscript_target,
)


def resolve_name_alias_with_shadow(checker: Any, node: ast.Name) -> Optional[str]:
    if node.id in ("eval", "compile") and is_param_shadowed(checker, node.id):
        return None
    cur, seen = node.id, set()
    for _ in range(8):
        if cur in seen:
            break
        seen.add(cur)
        nxt = checker._symbol_aliases.get(cur) or checker._imported_aliases.get(cur)
        if not nxt or nxt == cur:
            break
        cur = nxt
    return cur


def collect_param_names(args: ast.arguments) -> Set[str]:
    extras = [a for a in (args.vararg, args.kwarg) if a is not None]
    return {
        a.arg for a in (*getattr(args, "posonlyargs", ()), *args.args, *args.kwonlyargs, *extras)
    }


def is_param_shadowed(checker: Any, name: str) -> bool:
    for frame in reversed(getattr(checker, "_scope_stack", ())):
        if name in frame.get("params", ()):
            return True
        if name in frame.get("locals", ()):
            return False
    return False


def visit_function_header(checker: Any, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
    exprs = [
        *node.decorator_list,
        *getattr(node, "type_params", ()),
        *node.args.defaults,
        *getattr(node.args, "kw_defaults", ()),
    ]
    exprs.extend(
        a.annotation
        for a in (
            *getattr(node.args, "posonlyargs", ()),
            *node.args.args,
            *node.args.kwonlyargs,
            node.args.vararg,
            node.args.kwarg,
        )
        if a is not None
    )
    exprs.append(node.returns)
    for expr in exprs:
        if expr is not None:
            checker.visit(expr)


def visit_with_lexical_scope(
    checker: Any, params: Set[str], body: Sequence[ast.stmt] | ast.AST
) -> None:
    has_falsy_attr = hasattr(checker, "_const_falsy_vars")
    has_sql_safe = hasattr(checker, "_safe_sql_str_vars")
    snap = (
        dict(checker._imported_aliases),
        dict(checker._symbol_aliases),
        dict(checker._const_str_vars),
        dict(checker._const_truthy_vars),
        set(getattr(checker, "_const_falsy_vars", ())),
        set(checker._namespace_vars),
        dict(checker._tainted_sql_vars),
    )
    sql_safe_snap = snapshot_sql_safety_state(checker) if has_sql_safe else ()
    checker._scope_stack.append({"params": set(params), "locals": set(params), "sql_taint": set()})
    enter_nested_sql_safety_scope(checker)
    for pname in params:
        checker._clear_bound_name_state(pname)
    try:
        if isinstance(body, ast.AST):
            checker.visit(body)
        else:
            for stmt in body:
                checker.visit(stmt)
    finally:
        checker._scope_stack.pop()
        (
            checker._imported_aliases,
            checker._symbol_aliases,
            checker._const_str_vars,
            checker._const_truthy_vars,
            falsy_snap,
            checker._namespace_vars,
            checker._tainted_sql_vars,
        ) = snap
        if has_falsy_attr:
            checker._const_falsy_vars = falsy_snap
        if has_sql_safe:
            restore_sql_safety_state(checker, sql_safe_snap)


def _collapse_joined_str_chunks(checker: Any, node: ast.JoinedStr) -> List[str]:
    chunks, acc = [], []
    for part in node.values:
        part_s = checker._eval_const_str_expr(
            part.value if isinstance(part, ast.FormattedValue) else part
        )
        if part_s is not None:
            acc.append(part_s)
        else:
            if acc:
                chunks.append("".join(acc))
                acc.clear()
            chunks.append("")
    if acc:
        chunks.append("".join(acc))
    return chunks


def _merge_binop_chunks(left_c: List[str], right_c: List[str]) -> List[str]:
    if left_c and right_c and left_c[-1] and right_c[0]:
        return left_c[:-1] + [left_c[-1] + right_c[0]] + right_c[1:]
    return [*left_c, *right_c]


def _collapse_partial_str_chunks_impl(checker: Any, node: ast.AST) -> List[str]:
    if (full_s := checker._eval_const_str_expr(node)) is not None:
        return [full_s]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _merge_binop_chunks(
            _collapse_partial_str_chunks_impl(checker, node.left),
            _collapse_partial_str_chunks_impl(checker, node.right),
        )
    return _collapse_joined_str_chunks(checker, node) if isinstance(node, ast.JoinedStr) else [""]


def collapse_partial_str_chunks(checker: Any, node: ast.AST) -> List[str]:
    """Raccoglie chunk stringa contigui valutando sotto-espressioni costanti (+, *, f-string)."""
    return list(filter(None, _collapse_partial_str_chunks_impl(checker, node)))


def _chunk_has_traversal(chunk: str) -> bool:
    if not chunk:
        return False
    if (
        "../" in chunk
        or "..\\" in chunk
        or chunk.endswith(("/..", "\\.."))
        or chunk.strip() == ".."
    ):
        return True
    return ".." in [seg for seg in re.split(r"[\\/]+", chunk.strip()) if seg]


def _has_partial_binop_traversal(checker: Any, node: ast.BinOp) -> bool:
    return any(_chunk_has_traversal(c) for c in collapse_partial_str_chunks(checker, node))


def _has_joined_str_traversal(checker: Any, node: ast.JoinedStr) -> bool:
    return any(_chunk_has_traversal(c) for c in _collapse_joined_str_chunks(checker, node))


def _has_traversal_in_node_impl(checker: Any, node: ast.AST) -> bool:
    if (full_s := checker._eval_const_str_expr(node)) is not None and ".." in [
        seg for seg in re.split(r"[\\/]+", full_s.strip()) if seg
    ]:
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult)):
        return _has_partial_binop_traversal(checker, node)
    return _has_joined_str_traversal(checker, node) if isinstance(node, ast.JoinedStr) else False


def has_traversal_in_node(checker: Any, node: ast.AST) -> bool:
    """Verifica se un argomento stringa costante o parziale (+, *, f-string) contiene '..'."""
    return _has_traversal_in_node_impl(checker, node)


def _find_env_in_joined_str(node: ast.JoinedStr) -> Optional[str]:
    for part in node.values:
        if (
            isinstance(part, ast.Constant)
            and isinstance(part.value, str)
            and (m := LITERAL_ENV_PATH_RE.search(part.value))
        ):
            return m.group(0)
    return None


def _find_literal_env_token_impl(checker: Any, node: ast.AST) -> Optional[str]:
    if (full_s := checker._eval_const_str_expr(node)) is not None:
        return m.group(0) if (m := LITERAL_ENV_PATH_RE.search(full_s)) else None
    return _find_env_in_joined_str(node) if isinstance(node, ast.JoinedStr) else None


def find_literal_env_token_in_node(checker: Any, node: ast.AST) -> Optional[str]:
    """Individua token env letterali non espansi in costanti o f-string."""
    return _find_literal_env_token_impl(checker, node)


def resolve_symbol_expr(checker: Any, node: ast.AST) -> Optional[str]:
    """Risolve ricorsivamente alias di importazione e assegnazioni dirette semplici."""
    if isinstance(node, ast.NamedExpr):
        return resolve_symbol_expr(checker, node.value)
    if isinstance(node, ast.Name):
        return resolve_name_alias_with_shadow(checker, node)
    if isinstance(node, ast.Attribute):
        return f"{base}.{node.attr}" if (base := resolve_symbol_expr(checker, node.value)) else None
    return None


def clear_bound_name_state(checker: Any, name: str) -> None:
    for m in (
        checker._symbol_aliases,
        checker._imported_aliases,
        checker._const_str_vars,
        checker._const_truthy_vars,
    ):
        m.pop(name, None)
    checker._namespace_vars.discard(name)
    if hasattr(checker, "_const_falsy_vars"):
        checker._const_falsy_vars.discard(name)
    if hasattr(checker, "_tainted_sql_vars"):
        checker._tainted_sql_vars.pop(name, None)
    if getattr(checker, "_scope_stack", None):
        checker._scope_stack[-1]["sql_taint"].discard(name)
    clear_sql_safety_name(checker, name, mark_unsafe=False)


def _bind_truthiness_state(checker: Any, name: str, value_node: ast.AST) -> None:
    is_truthy_c, is_falsy_c = (
        checker._is_truthy_constant_expr(value_node),
        is_falsy_constant_expr(checker, value_node),
    )
    falsy_set = getattr(checker, "_const_falsy_vars", None)
    if is_truthy_c:
        checker._const_truthy_vars[name] = True
    else:
        checker._const_truthy_vars.pop(name, None)
    if falsy_set is not None:
        (falsy_set.add if (not is_truthy_c and is_falsy_c) else falsy_set.discard)(name)


def bind_value_to_name(checker: Any, name: str, value_node: ast.AST) -> None:
    """Associa alias, costanti stringa/bool, namespace e taint SQL 1-hop al nome."""
    sym, const_s, is_ns = (
        checker._resolve_symbol_expr(value_node),
        checker._eval_const_str_expr(value_node),
        checker._is_namespace_expr(value_node),
    )
    if sym and sym != name:
        checker._symbol_aliases[name] = sym
        checker._imported_aliases.pop(name, None)
    elif sym is None:
        checker._symbol_aliases.pop(name, None)
        checker._imported_aliases.pop(name, None)
    if const_s is not None:
        checker._const_str_vars[name] = const_s
    else:
        checker._const_str_vars.pop(name, None)
    checker._namespace_vars.add(name) if is_ns else checker._namespace_vars.discard(name)
    _bind_truthiness_state(checker, name, value_node)
    update_sql_taint_for_name(checker, name, value_node)
    bind_sql_safety_for_name(
        checker, name, value_node, extract_static_sql_fragments, SQL_INJ_KEYWORD_RE
    )


def bind_assignment_target(checker: Any, target: ast.AST, value_node: ast.AST) -> None:
    """Propaga il binding SAST su target semplici o tuple/liste scompattate."""
    if isinstance(target, ast.Name):
        bind_value_to_name(checker, target.id, value_node)
    elif isinstance(target, ast.Subscript):
        track_sql_subscript_target(checker, target)
    elif (
        isinstance(target, (ast.Tuple, ast.List))
        and isinstance(value_node, (ast.Tuple, ast.List))
        and len(target.elts) == len(value_node.elts)
    ):
        for t_elt, v_elt in zip(target.elts, value_node.elts):
            bind_assignment_target(checker, t_elt, v_elt)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for sub in ast.walk(target):
            if isinstance(sub, ast.Name):
                clear_bound_name_state(checker, sub.id)


def has_reverse_slice_expr(checker: Any, node: ast.AST) -> bool:
    """Rileva qualsiasi espressione con slice invertito [::-1] usata per offuscare simboli."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Slice):
            st = sub.slice.step
            if (
                isinstance(st, ast.UnaryOp)
                and isinstance(st.op, ast.USub)
                and isinstance(st.operand, ast.Constant)
                and st.operand.value == 1
            ) or (isinstance(st, ast.Constant) and st.value == -1):
                return True
        if isinstance(sub, ast.Call) and checker._resolve_symbol_expr(sub.func) in (
            "reversed",
            "builtins.reversed",
        ):
            return True
    return False


def _eval_const_slice_str(checker: Any, node: ast.Subscript) -> Optional[str]:
    if (
        not isinstance(node.slice, ast.Slice)
        or (base_s := eval_const_str_expr(checker, node.value)) is None
    ):
        return None
    (ok_l, low), (ok_u, up), (ok_s, st) = (
        eval_int_or_none(node.slice.lower),
        eval_int_or_none(node.slice.upper),
        eval_int_or_none(node.slice.step),
    )
    if not (ok_l and ok_u and ok_s):
        return None
    try:
        return base_s[slice(low, up, st)]
    except Exception:
        return None


def _eval_const_join_call(checker: Any, node: ast.Call) -> Optional[str]:
    if (
        not (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "join"
            and len(node.args) == 1
        )
        or (sep_s := eval_const_str_expr(checker, node.func.value)) is None
    ):
        return None
    arg0 = node.args[0]
    if isinstance(arg0, (ast.List, ast.Tuple, ast.Set)):
        items = [eval_const_str_expr(checker, elt) for elt in arg0.elts]
        return (
            sep_s.join(x for x in items if x is not None)
            if all(x is not None for x in items)
            else None
        )
    if (
        isinstance(arg0, ast.Call)
        and checker._resolve_symbol_expr(arg0.func) in ("reversed", "builtins.reversed")
        and len(arg0.args) == 1
    ):
        if (rev_s := eval_const_str_expr(checker, arg0.args[0])) is not None:
            return sep_s.join(reversed(rev_s))
    return None


def _eval_const_call_str(checker: Any, node: ast.Call) -> Optional[str]:
    if (joined := _eval_const_join_call(checker, node)) is not None:
        return joined
    if checker._resolve_symbol_expr(node.func) in ("chr", "builtins.chr") and len(node.args) == 1:
        if isinstance(arg0 := node.args[0], ast.Constant) and isinstance(arg0.value, int):
            try:
                return chr(arg0.value)
            except Exception:
                return None
    return None


def _eval_const_binop_str(checker: Any, node: ast.BinOp) -> Optional[str]:
    if isinstance(node.op, ast.Add):
        left_s, right_s = (
            eval_const_str_expr(checker, node.left),
            eval_const_str_expr(checker, node.right),
        )
        return (left_s + right_s) if (left_s is not None and right_s is not None) else None
    return eval_const_mult_str(checker, node) if isinstance(node.op, ast.Mult) else None


def _eval_const_joined_str(checker: Any, node: ast.JoinedStr) -> Optional[str]:
    parts = [
        eval_const_str_expr(checker, p.value if isinstance(p, ast.FormattedValue) else p)
        for p in node.values
    ]
    return "".join(p for p in parts if p is not None) if all(p is not None for p in parts) else None


def eval_const_str_expr(checker: Any, node: ast.AST) -> Optional[str]:
    """Esegue folding statico di stringhe da costanti, +, *, slice, join, chr e f-string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return checker._const_str_vars.get(node.id)
    if isinstance(node, ast.BinOp):
        return _eval_const_binop_str(checker, node)
    if isinstance(node, ast.Subscript):
        return _eval_const_slice_str(checker, node)
    if isinstance(node, ast.JoinedStr):
        return _eval_const_joined_str(checker, node)
    return _eval_const_call_str(checker, node) if isinstance(node, ast.Call) else None


__all__ = [
    "ENV_VAR_NAMES_PATTERN",
    "LITERAL_ENV_PATH_RE",
    "SQL_INJ_KEYWORD_RE",
    "bind_assignment_target",
    "bind_value_to_name",
    "classify_target_context",
    "clear_bound_name_state",
    "collapse_partial_str_chunks",
    "collect_param_names",
    "detect_sql_injection_kind",
    "eval_const_compare",
    "eval_const_mult_str",
    "eval_const_str_expr",
    "eval_int_or_none",
    "extract_static_sql_fragments",
    "find_literal_env_token_in_node",
    "has_reverse_slice_expr",
    "has_traversal_in_node",
    "is_falsy_constant_expr",
    "is_param_shadowed",
    "is_safe_static_sql_iterable",
    "is_safe_static_sql_str",
    "is_truthy_constant_expr",
    "resolve_name_alias_with_shadow",
    "resolve_symbol_expr",
    "resolve_tainted_sql_name",
    "update_sql_taint_augassign",
    "update_sql_taint_for_name",
    "visit_function_header",
    "visit_with_lexical_scope",
]
