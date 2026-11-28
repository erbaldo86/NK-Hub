# -*- coding: utf-8 -*-
"""Regole pure AST per metriche differenziali di complessita, nesting, except silenziosi e test tautologici."""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field

from _internal.ast_guard_validator.quality_diff_rule_helpers import (
    _NESTED_SCOPE_TYPES,
    _PURE_BINOPS,  # noqa: F401
    _PURE_CMP_OPS,  # noqa: F401
    _PURE_DIV_MOD_OPS,  # noqa: F401
    _eval_pure_const_binop,  # noqa: F401
    _eval_pure_const_boolop,  # noqa: F401
    _eval_pure_const_compare,  # noqa: F401
    _eval_pure_const_node,  # noqa: F401
    _eval_pure_const_seq,  # noqa: F401
    _eval_pure_const_unary,  # noqa: F401
    _is_broad_exception_type,  # noqa: F401
    _is_noop_body,  # noqa: F401
    _is_tautological_assert,  # noqa: F401
    _is_test_verification_call,  # noqa: F401
    find_silent_except_handlers,
    find_test_assert_issues,
)


class QualityDiffViolation(BaseModel):
    """Singola violazione del ratchet qualitativo differenziale o del gate frontend."""

    model_config = ConfigDict(strict=True, frozen=True)

    rule_id: str = Field(description="Identificativo canonico della regola")
    file_path: str = Field(description="Percorso del file interessato")
    symbol_name: Optional[str] = Field(default=None, description="Nome qualificato della funzione")
    line_number: Optional[int] = Field(default=None, description="Riga 1-indexed")
    severity: str = Field(default="MEDIUM", description="HIGH, MEDIUM o LOW")
    message: str = Field(description="Diagnosi della violazione")


_BRANCH_NODE_TYPES = (
    ast.If, ast.For, ast.AsyncFor, ast.While,
    ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp, ast.Assert,
)


def _is_wildcard_match_case(node: ast.AST) -> bool:
    """Restituisce True se il nodo match_case corrisponde a 'case _:' senza guard."""
    if getattr(node, "guard", None) is not None:
        return False
    pat = getattr(node, "pattern", None)
    return (
        type(pat).__name__ == "MatchAs"
        and getattr(pat, "pattern", None) is None
        and getattr(pat, "name", None) is None
    )


def compute_cyclomatic_complexity(fn_node: ast.AST) -> int:
    """Calcola la complessita ciclomatica pure-AST escludendo funzioni/classi annidate."""
    cc = 1
    stack: List[ast.AST] = list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, _BRANCH_NODE_TYPES):
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
        elif type(node).__name__ == "match_case" and not _is_wildcard_match_case(node):
            cc += 1
        stack.extend(ast.iter_child_nodes(node))
    return cc


def _if_chain_max_depth(stmt: ast.If, depth: int) -> int:
    """Calcola la profondita massima in catene if/elif/else senza inflazionare gli elif."""
    best = depth + 1
    cur_if: Optional[ast.If] = stmt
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
        sub = getattr(stmt, attr, ())
        if sub:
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
    if stmt_name == "Match":
        best = depth + 1
        for case in getattr(stmt, "cases", ()):
            best = max(best, _stmt_list_max_depth(case.body, depth + 1))
        return best
    return depth


def _stmt_list_max_depth(stmts: Sequence[ast.stmt], depth: int) -> int:
    """Calcola la profondita massima di annidamento di controllo in un blocco."""
    best = depth
    for stmt in stmts:
        best = max(best, _compound_stmt_max_depth(stmt, depth))
    return best


def compute_max_nesting(fn_node: ast.AST) -> int:
    """Restituisce la profondita massima di nesting strutturato dentro fn_node.body."""
    return _stmt_list_max_depth(getattr(fn_node, "body", ()), 0)


def _metric_decorator_role(stmt: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Estrae il ruolo @property/setter/deleter/getter dai decoratori."""
    for dec in stmt.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "property":
            return "property"
        if isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter", "getter"):
            return dec.attr
    return ""


def _resolve_metric_qname(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef,
    prefix: str,
    existing: Dict[str, Dict[str, Any]],
) -> str:
    """Calcola chiave metrica univoca disambiguando @property/setter/deleter."""
    base_qname = f"{prefix}.{stmt.name}" if prefix else stmt.name
    role = _metric_decorator_role(stmt)
    qname = f"{base_qname}[{role}]" if role in ("setter", "deleter") else base_qname
    if qname in existing:
        if role and f"{base_qname}[{role}]" not in existing:
            qname = f"{base_qname}[{role}]"
        else:
            qname = f"{qname}@{stmt.lineno}"
    return qname


def extract_function_metrics(
    tree: ast.AST, is_test_file: bool = False
) -> Dict[str, Dict[str, Any]]:
    """Estrae metriche qualitative pure-AST indicizzate per nome qualificato di funzione."""
    metrics: Dict[str, Dict[str, Any]] = {}

    def _visit_block(stmts: Sequence[ast.stmt], prefix: str) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                cls_prefix = f"{prefix}.{stmt.name}" if prefix else stmt.name
                _visit_block(stmt.body, cls_prefix)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qname = _resolve_metric_qname(stmt, prefix, metrics)
                metrics[qname] = {
                    "cc": compute_cyclomatic_complexity(stmt),
                    "nesting": compute_max_nesting(stmt),
                    "silent_except_lines": find_silent_except_handlers(stmt),
                    "test_assert_issues": find_test_assert_issues(stmt, is_test_file),
                    "lineno": stmt.lineno,
                    "body_dump": ast.dump(stmt, include_attributes=False),
                }
                _visit_block(stmt.body, qname)

    _visit_block(getattr(tree, "body", ()), "")
    return metrics
