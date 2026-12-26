# [ROLE]: Flow-sensitive branch, loop, try, and with AST visitors for static SQL safety.
"""Visitatori di flusso AST fail-closed (if/for/while/try/with) per sicurezza SQL statica."""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Sequence, Tuple

from _internal.ast_guard_validator.sast_sql_safety import (
    extract_target_names,
    is_safe_row_unpack_target,
    is_safe_static_sql_iterable,
)


def snapshot_sql_safety_state(checker: Any) -> Tuple[Any, ...]:
    """Acquisisce uno snapshot isolato dello stato SQL statico del checker."""
    return (
        set(getattr(checker, "_safe_sql_str_vars", ())),
        set(getattr(checker, "_safe_sql_list_vars", ())),
        set(getattr(checker, "_safe_sql_tuple_vars", ())),
        dict(getattr(checker, "_safe_sql_row_tuple_vars", {})),
        dict(getattr(checker, "_safe_sql_row_list_vars", {})),
        set(getattr(checker, "_unsafe_sql_vars", ())),
        set(getattr(checker, "_sql_keyword_vars", ())),
    )


def enter_nested_sql_safety_scope(checker: Any) -> None:
    """Isola le liste mutabili locali all'ingresso in una funzione/classe/lambda annidata."""
    if hasattr(checker, "_safe_sql_list_vars"):
        checker._safe_sql_list_vars = set()
    if hasattr(checker, "_safe_sql_row_list_vars"):
        checker._safe_sql_row_list_vars = {}


def restore_sql_safety_state(checker: Any, snap: Tuple[Any, ...]) -> None:
    """Ripristina uno snapshot dello stato SQL statico."""
    (
        checker._safe_sql_str_vars,
        checker._safe_sql_list_vars,
        checker._safe_sql_tuple_vars,
        checker._safe_sql_row_tuple_vars,
        checker._safe_sql_row_list_vars,
        checker._unsafe_sql_vars,
        checker._sql_keyword_vars,
    ) = snap


def _snapshot_sql_flow(checker: Any) -> Dict[str, Any]:
    const_keys = set(getattr(checker, "_const_str_vars", {}).keys())
    unsafe = set(getattr(checker, "_unsafe_sql_vars", ()))
    safe_str = set(getattr(checker, "_safe_sql_str_vars", ())) | (const_keys - unsafe)
    return {
        "safe_str": safe_str,
        "safe_list": set(getattr(checker, "_safe_sql_list_vars", ())),
        "safe_tuple": set(getattr(checker, "_safe_sql_tuple_vars", ())),
        "row_tuple": dict(getattr(checker, "_safe_sql_row_tuple_vars", {})),
        "row_list": dict(getattr(checker, "_safe_sql_row_list_vars", {})),
        "unsafe": unsafe,
        "sql_kw": set(getattr(checker, "_sql_keyword_vars", ())),
        "tainted": dict(getattr(checker, "_tainted_sql_vars", {})),
    }


def _restore_sql_flow(checker: Any, flow: Dict[str, Any]) -> None:
    checker._safe_sql_str_vars = set(flow["safe_str"])
    checker._safe_sql_list_vars = set(flow["safe_list"])
    checker._safe_sql_tuple_vars = set(flow["safe_tuple"])
    checker._safe_sql_row_tuple_vars = dict(flow["row_tuple"])
    checker._safe_sql_row_list_vars = dict(flow["row_list"])
    checker._unsafe_sql_vars = set(flow["unsafe"])
    checker._sql_keyword_vars = set(flow["sql_kw"])
    checker._tainted_sql_vars = dict(flow["tainted"])


def _intersect_row_dicts(dicts: Sequence[Dict[str, int]]) -> Dict[str, int]:
    if not dicts:
        return {}
    first = dicts[0]
    return {k: v for k, v in first.items() if all(d.get(k) == v for d in dicts[1:])}


def _compute_joined_sql_flow(flows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    tainted: Dict[str, str] = {}
    for flow in flows:
        tainted.update(flow["tainted"])
    return {
        "safe_str": set.intersection(*(f["safe_str"] for f in flows)),
        "safe_list": set.intersection(*(f["safe_list"] for f in flows)),
        "safe_tuple": set.intersection(*(f["safe_tuple"] for f in flows)),
        "row_tuple": _intersect_row_dicts([f["row_tuple"] for f in flows]),
        "row_list": _intersect_row_dicts([f["row_list"] for f in flows]),
        "unsafe": set.union(*(f["unsafe"] for f in flows)),
        "sql_kw": set.union(*(f["sql_kw"] for f in flows)),
        "tainted": tainted,
    }


def _apply_joined_sql_flows(checker: Any, flows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    joined = _compute_joined_sql_flow(flows)
    joined["unsafe"] = joined["unsafe"] | (
        set(getattr(checker, "_const_str_vars", {}).keys()) - joined["safe_str"]
    )
    _restore_sql_flow(checker, joined)
    return joined


def _sql_flow_downgraded(before: Dict[str, Any], after: Dict[str, Any]) -> bool:
    return bool(
        (before["safe_str"] - after["safe_str"])
        or (before["safe_list"] - after["safe_list"])
        or (before["safe_tuple"] - after["safe_tuple"])
        or (set(before["row_tuple"]) - set(after["row_tuple"]))
        or (set(before["row_list"]) - set(after["row_list"]))
        or (set(after["tainted"]) - set(before["tainted"]))
    )


def _visit_stmts(checker: Any, stmts: Sequence[ast.stmt]) -> None:
    for stmt in stmts:
        checker.visit(stmt)


def _snapshot_checker_non_sql(checker: Any) -> Tuple[Any, ...]:
    return (
        dict(checker._imported_aliases),
        dict(checker._symbol_aliases),
        dict(checker._const_str_vars),
        dict(checker._const_truthy_vars),
        set(getattr(checker, "_const_falsy_vars", ())),
        set(checker._namespace_vars),
    )


def _restore_checker_non_sql(checker: Any, snap: Tuple[Any, ...]) -> None:
    (
        checker._imported_aliases,
        checker._symbol_aliases,
        checker._const_str_vars,
        checker._const_truthy_vars,
        checker._const_falsy_vars,
        checker._namespace_vars,
    ) = snap


def visit_if_sql_safe(checker: Any, node: ast.If) -> None:
    """Visita ast.If applicando join fail-closed sullo stato SQL statico tra i rami."""
    checker.visit(node.test)
    pre = _snapshot_sql_flow(checker)
    _visit_stmts(checker, node.body)
    then_flow = _snapshot_sql_flow(checker)
    if node.orelse:
        _restore_sql_flow(checker, pre)
        _visit_stmts(checker, node.orelse)
        else_flow = _snapshot_sql_flow(checker)
    else:
        else_flow = pre
    _apply_joined_sql_flows(checker, (then_flow, else_flow))


def _bind_for_target_sql_safety(checker: Any, target: ast.AST, iter_node: ast.AST) -> None:
    iter_safe = is_safe_static_sql_iterable(checker, iter_node)
    row_safe = is_safe_row_unpack_target(checker, target, iter_node)
    tnames = extract_target_names(target)
    for name in tnames:
        checker._clear_bound_name_state(name)
    if (isinstance(target, ast.Name) and iter_safe) or row_safe:
        for name in tnames:
            checker._safe_sql_str_vars.add(name)
            checker._unsafe_sql_vars.discard(name)
    else:
        for name in tnames:
            checker._unsafe_sql_vars.add(name)


def _visit_loop_body_fixpoint(checker: Any, body: Sequence[ast.stmt]) -> Dict[str, Any]:
    entry_flow = _snapshot_sql_flow(checker)
    entry_non_sql = _snapshot_checker_non_sql(checker)
    prev_viols = len(checker.violations)
    _visit_stmts(checker, body)
    body_flow = _snapshot_sql_flow(checker)
    iter_joined = _compute_joined_sql_flow((entry_flow, body_flow))
    if _sql_flow_downgraded(entry_flow, iter_joined):
        del checker.violations[prev_viols:]
        _restore_checker_non_sql(checker, entry_non_sql)
        _apply_joined_sql_flows(checker, (entry_flow, body_flow))
        _visit_stmts(checker, body)
        body_flow = _snapshot_sql_flow(checker)
    return body_flow


def visit_for_sql_safe(checker: Any, node: ast.For | ast.AsyncFor) -> None:
    """Visita ast.For/AsyncFor con binding sicuro su iterabili costanti e fixpoint backedge."""
    checker.visit(node.iter)
    pre_outer = _snapshot_sql_flow(checker)
    _bind_for_target_sql_safety(checker, node.target, node.iter)
    body_flow = _visit_loop_body_fixpoint(checker, node.body)
    _apply_joined_sql_flows(checker, (pre_outer, body_flow))
    if node.orelse:
        _visit_stmts(checker, node.orelse)


def visit_while_sql_safe(checker: Any, node: ast.While) -> None:
    """Visita ast.While con fixpoint backedge e join fail-closed su 0/N iterazioni."""
    checker.visit(node.test)
    pre_outer = _snapshot_sql_flow(checker)
    body_flow = _visit_loop_body_fixpoint(checker, node.body)
    _apply_joined_sql_flows(checker, (pre_outer, body_flow))
    if node.orelse:
        _visit_stmts(checker, node.orelse)


def visit_try_sql_safe(checker: Any, node: ast.AST) -> None:
    """Visita ast.Try/TryStar con join fail-closed tra body, except handlers e orelse."""
    pre = _snapshot_sql_flow(checker)
    _visit_stmts(checker, getattr(node, "body", ()))
    body_flow = _snapshot_sql_flow(checker)
    branch_flows: List[Dict[str, Any]] = [body_flow]
    handler_entry = _compute_joined_sql_flow((pre, body_flow))
    for handler in getattr(node, "handlers", ()):
        _restore_sql_flow(checker, handler_entry)
        if handler.type is not None:
            checker.visit(handler.type)
        if handler.name:
            checker._clear_bound_name_state(handler.name)
            checker._unsafe_sql_vars.add(handler.name)
        _visit_stmts(checker, handler.body)
        branch_flows.append(_snapshot_sql_flow(checker))
    if orelse := getattr(node, "orelse", ()):
        _restore_sql_flow(checker, body_flow)
        _visit_stmts(checker, orelse)
        branch_flows[0] = _snapshot_sql_flow(checker)
    _apply_joined_sql_flows(checker, branch_flows)
    if finalbody := getattr(node, "finalbody", ()):
        _visit_stmts(checker, finalbody)


def visit_with_sql_safe(checker: Any, node: ast.With | ast.AsyncWith) -> None:
    """Visita ast.With/AsyncWith azzerando i nomi legati da 'as' come non-statici."""
    for item in node.items:
        checker.visit(item.context_expr)
        if item.optional_vars is not None:
            for name in extract_target_names(item.optional_vars):
                checker._clear_bound_name_state(name)
                checker._unsafe_sql_vars.add(name)
            checker.visit(item.optional_vars)
    _visit_stmts(checker, node.body)


__all__ = [
    "enter_nested_sql_safety_scope",
    "restore_sql_safety_state",
    "snapshot_sql_safety_state",
    "visit_for_sql_safe",
    "visit_if_sql_safe",
    "visit_try_sql_safe",
    "visit_while_sql_safe",
    "visit_with_sql_safe",
]
