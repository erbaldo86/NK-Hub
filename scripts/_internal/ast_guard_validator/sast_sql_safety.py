# [ROLE]: Pure-AST static SQL constant/clause/placeholder safety predicates and bindings.
"""Analisi pure-AST fail-closed per composizioni SQL statiche sicure e contenitori clausole."""

from __future__ import annotations

import ast
from typing import Any, FrozenSet, Optional, Sequence, Set, Tuple

_SAFE_LIST_RO_METHODS: FrozenSet[str] = frozenset(
    {"clear", "pop", "remove", "reverse", "sort", "copy", "count", "index"}
)
_SAFE_ROW_LIST_RO_METHODS: FrozenSet[str] = frozenset(
    {"clear", "pop", "reverse", "sort", "copy", "count", "index"}
)
_SAFE_COUNT_CALLS: FrozenSet[str] = frozenset(
    {"len", "builtins.len", "int", "builtins.int", "max", "builtins.max", "min", "builtins.min"}
)
_SAFE_ITER_WRAPPER_CALLS: FrozenSet[str] = frozenset(
    {
        "tuple",
        "builtins.tuple",
        "list",
        "builtins.list",
        "sorted",
        "builtins.sorted",
        "reversed",
        "builtins.reversed",
    }
)
_SAFE_ARG_RO_CALLS: FrozenSet[str] = (
    _SAFE_COUNT_CALLS
    | _SAFE_ITER_WRAPPER_CALLS
    | frozenset(
        {
            "bool",
            "builtins.bool",
            "set",
            "builtins.set",
            "frozenset",
            "builtins.frozenset",
            "enumerate",
            "builtins.enumerate",
        }
    )
)


def init_sql_safety_state(checker: Any) -> None:
    """Inizializza lo stato di sicurezza statica SQL sul checker AST."""
    checker._safe_sql_str_vars = set()
    checker._safe_sql_list_vars = set()
    checker._safe_sql_tuple_vars = set()
    checker._safe_sql_row_tuple_vars = {}
    checker._safe_sql_row_list_vars = {}
    checker._unsafe_sql_vars = set()
    checker._sql_keyword_vars = set()


def clear_sql_safety_name(checker: Any, name: str, *, mark_unsafe: bool = False) -> None:
    """Rimuove un nome da tutti gli insiemi SQL sicuri (e opzionalmente lo marca unsafe)."""
    for attr in (
        "_safe_sql_str_vars",
        "_safe_sql_list_vars",
        "_safe_sql_tuple_vars",
        "_sql_keyword_vars",
    ):
        if (bucket := getattr(checker, attr, None)) is not None:
            bucket.discard(name)
    for attr in ("_safe_sql_row_tuple_vars", "_safe_sql_row_list_vars"):
        if (mapping := getattr(checker, attr, None)) is not None:
            mapping.pop(name, None)
    if (unsafe := getattr(checker, "_unsafe_sql_vars", None)) is not None:
        (unsafe.add if mark_unsafe else unsafe.discard)(name)


def invalidate_sql_mutable_list(checker: Any, name: str) -> None:
    """Invalida fail-closed una lista mutabile SQL in seguito a mutazione o aliasing."""
    if (safe_lists := getattr(checker, "_safe_sql_list_vars", None)) is not None:
        safe_lists.discard(name)
    if (row_lists := getattr(checker, "_safe_sql_row_list_vars", None)) is not None:
        row_lists.pop(name, None)


def extract_target_names(target: ast.AST) -> Set[str]:
    """Estrae tutti i nomi ast.Name contenuti in un target di assegnamento o loop."""
    return {sub.id for sub in ast.walk(target) if isinstance(sub, ast.Name)}


def _is_safe_name_str(
    checker: Any, name: str, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    if name in extra_safe:
        return True
    if name in shadowed or name in getattr(checker, "_unsafe_sql_vars", ()):
        return False
    return name in getattr(checker, "_safe_sql_str_vars", ()) or name in getattr(
        checker, "_const_str_vars", {}
    )


def _has_unsafe_or_shadowed_name(checker: Any, node: ast.AST, shadowed: FrozenSet[str]) -> bool:
    unsafe_vars = getattr(checker, "_unsafe_sql_vars", ())
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and (sub.id in shadowed or sub.id in unsafe_vars):
            return True
    return False


def _is_safe_count_call(checker: Any, node: ast.Call) -> bool:
    return bool(
        checker._resolve_symbol_expr(node.func) in _SAFE_COUNT_CALLS
        and not any(isinstance(arg, ast.Starred) for arg in node.args)
    )


def _is_safe_count_expr(checker: Any, node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, int) and not isinstance(node.value, bool)
    if isinstance(node, ast.Name):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        return _is_safe_count_expr(checker, node.operand)
    if isinstance(node, ast.BinOp) and isinstance(
        node.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv)
    ):
        return _is_safe_count_expr(checker, node.left) and _is_safe_count_expr(checker, node.right)
    return _is_safe_count_call(checker, node) if isinstance(node, ast.Call) else False


def is_safe_row_unpack_target(
    checker: Any,
    target: ast.AST,
    iter_node: ast.AST,
    shadowed: FrozenSet[str] = frozenset(),
    extra_safe: FrozenSet[str] = frozenset(),
) -> bool:
    """True se target scompone esattamente k nomi su una sequenza statica di k-tuple sicure."""
    if not isinstance(target, (ast.Tuple, ast.List)) or not all(
        isinstance(elt, ast.Name) for elt in target.elts
    ):
        return False
    arity = get_safe_sql_row_arity(checker, iter_node, shadowed, extra_safe)
    return arity is not None and len(target.elts) == arity


def _eval_comp_bindings(
    checker: Any,
    generators: Sequence[ast.comprehension],
    shadowed: FrozenSet[str],
    extra_safe: FrozenSet[str],
) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    cur_sh, cur_ex = shadowed, extra_safe
    for gen in generators:
        tnames = extract_target_names(gen.target)
        is_single = isinstance(gen.target, ast.Name) and is_safe_static_sql_iterable(
            checker, gen.iter, cur_sh, cur_ex
        )
        if is_single or is_safe_row_unpack_target(checker, gen.target, gen.iter, cur_sh, cur_ex):
            cur_ex, cur_sh = cur_ex | tnames, cur_sh - tnames
        else:
            cur_sh, cur_ex = cur_sh | tnames, cur_ex - tnames
    return cur_sh, cur_ex


def _is_safe_seq_literal(
    checker: Any,
    node: ast.List | ast.Tuple | ast.Set,
    shadowed: FrozenSet[str],
    extra_safe: FrozenSet[str],
) -> bool:
    for elt in node.elts:
        if isinstance(elt, ast.Starred):
            if not is_safe_static_sql_iterable(checker, elt.value, shadowed, extra_safe):
                return False
        elif not is_safe_static_sql_str(checker, elt, shadowed, extra_safe):
            return False
    return True


def _is_safe_mult_iterable(
    checker: Any, node: ast.BinOp, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    for seq_node, count_node in ((node.left, node.right), (node.right, node.left)):
        if (
            isinstance(seq_node, (ast.List, ast.Tuple))
            and _is_safe_seq_literal(checker, seq_node, shadowed, extra_safe)
            and _is_safe_count_expr(checker, count_node)
        ):
            return True
    return False


def _is_safe_binop_iterable(
    checker: Any, node: ast.BinOp, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    if isinstance(node.op, ast.Mult):
        return _is_safe_mult_iterable(checker, node, shadowed, extra_safe)
    if isinstance(node.op, ast.Add):
        return is_safe_static_sql_iterable(
            checker, node.left, shadowed, extra_safe
        ) and is_safe_static_sql_iterable(checker, node.right, shadowed, extra_safe)
    return False


def _is_safe_wrapper_iterable_call(
    checker: Any, node: ast.Call, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    return bool(
        checker._resolve_symbol_expr(node.func) in _SAFE_ITER_WRAPPER_CALLS
        and len(node.args) == 1
        and not node.keywords
        and is_safe_static_sql_iterable(checker, node.args[0], shadowed, extra_safe)
    )


def is_safe_static_sql_iterable(
    checker: Any,
    node: ast.AST,
    shadowed: FrozenSet[str] = frozenset(),
    extra_safe: FrozenSet[str] = frozenset(),
) -> bool:
    """True solo se ogni elemento prodotto dall'iterabile e una stringa SQL statica sicura."""
    if isinstance(node, ast.Name):
        if node.id in shadowed or node.id in getattr(checker, "_unsafe_sql_vars", ()):
            return False
        return node.id in getattr(checker, "_safe_sql_list_vars", ()) or node.id in getattr(
            checker, "_safe_sql_tuple_vars", ()
        )
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return _is_safe_seq_literal(checker, node, shadowed, extra_safe)
    if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
        sh, ex = _eval_comp_bindings(checker, node.generators, shadowed, extra_safe)
        return is_safe_static_sql_str(checker, node.elt, sh, ex)
    if isinstance(node, ast.BinOp):
        return _is_safe_binop_iterable(checker, node, shadowed, extra_safe)
    return (
        _is_safe_wrapper_iterable_call(checker, node, shadowed, extra_safe)
        if isinstance(node, ast.Call)
        else False
    )


def _literal_row_arity(
    checker: Any,
    node: ast.Tuple | ast.List,
    shadowed: FrozenSet[str],
    extra_safe: FrozenSet[str],
) -> Optional[int]:
    if not node.elts:
        return None
    arity: Optional[int] = None
    for elt in node.elts:
        if not isinstance(elt, (ast.Tuple, ast.List)) or not elt.elts:
            return None
        if arity is None:
            arity = len(elt.elts)
        elif len(elt.elts) != arity:
            return None
        if not all(
            is_safe_static_sql_str(checker, item, shadowed, extra_safe) for item in elt.elts
        ):
            return None
    return arity


def get_safe_sql_row_arity(
    checker: Any,
    node: ast.AST,
    shadowed: FrozenSet[str] = frozenset(),
    extra_safe: FrozenSet[str] = frozenset(),
) -> Optional[int]:
    """Restituisce l'arita k se node e una sequenza statica sicura di tuple/liste di k stringhe."""
    if isinstance(node, ast.Name):
        if node.id in shadowed or node.id in getattr(checker, "_unsafe_sql_vars", ()):
            return None
        row_tuples = getattr(checker, "_safe_sql_row_tuple_vars", {})
        if node.id in row_tuples:
            return int(row_tuples[node.id])
        row_lists = getattr(checker, "_safe_sql_row_list_vars", {})
        return int(row_lists[node.id]) if node.id in row_lists else None
    if isinstance(node, (ast.Tuple, ast.List)):
        return _literal_row_arity(checker, node, shadowed, extra_safe)
    return None


def _is_safe_join_call(
    checker: Any, node: ast.Call, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    return bool(
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "join"
        and len(node.args) == 1
        and not node.keywords
        and is_safe_static_sql_str(checker, node.func.value, shadowed, extra_safe)
        and is_safe_static_sql_iterable(checker, node.args[0], shadowed, extra_safe)
    )


def _is_safe_joined_str(
    checker: Any, node: ast.JoinedStr, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    for part in node.values:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            continue
        if (
            isinstance(part, ast.FormattedValue)
            and part.conversion == -1
            and part.format_spec is None
            and is_safe_static_sql_str(checker, part.value, shadowed, extra_safe)
        ):
            continue
        return False
    return True


def _is_safe_binop_str(
    checker: Any, node: ast.BinOp, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    if isinstance(node.op, ast.Add):
        return is_safe_static_sql_str(
            checker, node.left, shadowed, extra_safe
        ) and is_safe_static_sql_str(checker, node.right, shadowed, extra_safe)
    if isinstance(node.op, ast.Mult):
        return not _has_unsafe_or_shadowed_name(checker, node, shadowed) and (
            checker._eval_const_str_expr(node) is not None
        )
    return False


def _is_safe_call_or_sub_str(
    checker: Any, node: ast.AST, shadowed: FrozenSet[str], extra_safe: FrozenSet[str]
) -> bool:
    if isinstance(node, ast.Call):
        if _is_safe_join_call(checker, node, shadowed, extra_safe):
            return True
        return not _has_unsafe_or_shadowed_name(checker, node, shadowed) and (
            checker._eval_const_str_expr(node) is not None
        )
    if isinstance(node, ast.Subscript):
        return not _has_unsafe_or_shadowed_name(checker, node, shadowed) and (
            checker._eval_const_str_expr(node) is not None
        )
    return False


def is_safe_static_sql_str(
    checker: Any,
    node: ast.AST,
    shadowed: FrozenSet[str] = frozenset(),
    extra_safe: FrozenSet[str] = frozenset(),
) -> bool:
    """True solo se node e staticamente composto da soli letterali/clausole/placeholder sicuri."""
    while isinstance(node, ast.NamedExpr):
        node = node.value
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.Name):
        return _is_safe_name_str(checker, node.id, shadowed, extra_safe)
    if isinstance(node, ast.IfExp):
        return is_safe_static_sql_str(
            checker, node.body, shadowed, extra_safe
        ) and is_safe_static_sql_str(checker, node.orelse, shadowed, extra_safe)
    if isinstance(node, ast.JoinedStr):
        return _is_safe_joined_str(checker, node, shadowed, extra_safe)
    if isinstance(node, ast.BinOp):
        return _is_safe_binop_str(checker, node, shadowed, extra_safe)
    return _is_safe_call_or_sub_str(checker, node, shadowed, extra_safe)


def _bind_sql_immutable_alias(checker: Any, name: str, src_name: str) -> bool:
    if src_name in checker._safe_sql_tuple_vars:
        checker._safe_sql_tuple_vars.add(name)
        return True
    if src_name in checker._safe_sql_row_tuple_vars:
        checker._safe_sql_row_tuple_vars[name] = checker._safe_sql_row_tuple_vars[src_name]
        return True
    return False


def _bind_sql_container_for_name(checker: Any, name: str, value_node: ast.AST) -> bool:
    if isinstance(value_node, ast.Name):
        return _bind_sql_immutable_alias(checker, name, value_node.id)
    if isinstance(value_node, (ast.List, ast.Tuple, ast.Set)):
        if is_safe_static_sql_iterable(checker, value_node):
            bucket = (
                checker._safe_sql_list_vars
                if isinstance(value_node, ast.List)
                else checker._safe_sql_tuple_vars
            )
            bucket.add(name)
            return True
        if (
            isinstance(value_node, (ast.Tuple, ast.List))
            and (arity := get_safe_sql_row_arity(checker, value_node)) is not None
        ):
            row_map = (
                checker._safe_sql_row_list_vars
                if isinstance(value_node, ast.List)
                else checker._safe_sql_row_tuple_vars
            )
            row_map[name] = arity
            return True
    return False


def _has_sql_keyword_origin(
    checker: Any, value_node: ast.AST, extract_fn: Any, sql_keyword_re: Any
) -> bool:
    if isinstance(value_node, ast.Name) and value_node.id in getattr(
        checker, "_sql_keyword_vars", ()
    ):
        return True
    return bool(sql_keyword_re.search(extract_fn(value_node, checker)))


def bind_sql_safety_for_name(
    checker: Any, name: str, value_node: ast.AST, extract_fn: Any, sql_keyword_re: Any
) -> None:
    """Aggiorna lo stato di sicurezza statica SQL per un assegnamento a variabile locale/modulo."""
    if not hasattr(checker, "_safe_sql_str_vars"):
        return
    while isinstance(value_node, ast.NamedExpr):
        value_node = value_node.value
    if isinstance(value_node, ast.Name) and (
        value_node.id in checker._safe_sql_list_vars
        or value_node.id in checker._safe_sql_row_list_vars
    ):
        invalidate_sql_mutable_list(checker, value_node.id)
        clear_sql_safety_name(checker, name, mark_unsafe=True)
        return
    has_kw = _has_sql_keyword_origin(checker, value_node, extract_fn, sql_keyword_re)
    is_safe_str = is_safe_static_sql_str(checker, value_node)
    clear_sql_safety_name(checker, name, mark_unsafe=False)
    if is_safe_str:
        checker._safe_sql_str_vars.add(name)
    elif not _bind_sql_container_for_name(checker, name, value_node):
        checker._unsafe_sql_vars.add(name)
    if has_kw:
        checker._sql_keyword_vars.add(name)


def track_sql_subscript_target(checker: Any, target: ast.AST) -> None:
    """Invalida una lista SQL mutabile se modificata via subscript (es. clauses[0] = x)."""
    if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
        invalidate_sql_mutable_list(checker, target.value.id)


def _is_safe_list_method_call(checker: Any, method: str, node: ast.Call) -> bool:
    if method == "append":
        return (
            len(node.args) == 1
            and not node.keywords
            and is_safe_static_sql_str(checker, node.args[0])
        )
    if method == "extend":
        return (
            len(node.args) == 1
            and not node.keywords
            and is_safe_static_sql_iterable(checker, node.args[0])
        )
    if method == "insert":
        return (
            len(node.args) == 2
            and not node.keywords
            and is_safe_static_sql_str(checker, node.args[1])
        )
    return method in _SAFE_LIST_RO_METHODS


def _track_list_method_call(checker: Any, node: ast.Call) -> None:
    if not (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)):
        return
    recv, method = node.func.value.id, node.func.attr
    if recv in getattr(checker, "_safe_sql_list_vars", ()):
        if not _is_safe_list_method_call(checker, method, node):
            invalidate_sql_mutable_list(checker, recv)
    elif recv in getattr(checker, "_safe_sql_row_list_vars", ()):
        if method not in _SAFE_ROW_LIST_RO_METHODS:
            invalidate_sql_mutable_list(checker, recv)


def _is_readonly_list_arg_call(checker: Any, node: ast.Call) -> bool:
    if isinstance(node.func, ast.Attribute) and node.func.attr == "join":
        return True
    resolved = checker._resolve_symbol_expr(node.func)
    return bool(resolved and resolved in _SAFE_ARG_RO_CALLS)


def track_sql_container_call(checker: Any, node: ast.Call) -> None:
    """Traccia mutazioni di liste clausole SQL (.append/.extend) e passaggio a funzioni esterne."""
    if not hasattr(checker, "_safe_sql_list_vars"):
        return
    _track_list_method_call(checker, node)
    if _is_readonly_list_arg_call(checker, node):
        return
    for arg in (*node.args, *(kw.value for kw in node.keywords)):
        inner = arg.value if isinstance(arg, ast.Starred) else arg
        if isinstance(inner, ast.Name):
            invalidate_sql_mutable_list(checker, inner.id)


def update_sql_safety_augassign(
    checker: Any, name: str, op: ast.operator, value_node: ast.AST
) -> None:
    """Aggiorna lo stato SQL statico su += per stringhe SQL sicure e liste clausole."""
    if not hasattr(checker, "_safe_sql_str_vars"):
        return
    had_kw = name in checker._sql_keyword_vars
    if isinstance(op, ast.Add):
        if name in checker._safe_sql_list_vars:
            if not is_safe_static_sql_iterable(checker, value_node):
                invalidate_sql_mutable_list(checker, name)
                checker._unsafe_sql_vars.add(name)
            return
        if _is_safe_name_str(checker, name, frozenset(), frozenset()) and is_safe_static_sql_str(
            checker, value_node
        ):
            checker._safe_sql_str_vars.add(name)
            if had_kw:
                checker._sql_keyword_vars.add(name)
            return
    clear_sql_safety_name(checker, name, mark_unsafe=True)
    if had_kw:
        checker._sql_keyword_vars.add(name)


__all__ = [
    "bind_sql_safety_for_name",
    "clear_sql_safety_name",
    "extract_target_names",
    "get_safe_sql_row_arity",
    "init_sql_safety_state",
    "invalidate_sql_mutable_list",
    "is_safe_row_unpack_target",
    "is_safe_static_sql_iterable",
    "is_safe_static_sql_str",
    "track_sql_container_call",
    "track_sql_subscript_target",
    "update_sql_safety_augassign",
]
