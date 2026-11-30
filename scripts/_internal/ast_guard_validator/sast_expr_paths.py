"""Helper AST per chunk stringa parziali, path traversal ('..') e token env letterali."""

from __future__ import annotations

import ast
import re
from typing import Any, List, Optional

from _internal.ast_guard_validator.sast_constants import LITERAL_ENV_PATH_RE


def _collapse_joined_str_chunks(checker: Any, node: ast.JoinedStr) -> List[str]:
    chunks: List[str] = []
    acc: List[str] = []
    for part in node.values:
        val_node = part.value if isinstance(part, ast.FormattedValue) else part
        part_s = checker._eval_const_str_expr(val_node)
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


def collapse_partial_str_chunks(checker: Any, node: ast.AST) -> List[str]:
    """Raccoglie chunk stringa contigui valutando sotto-espressioni costanti (+, *, f-string)."""
    full_s = checker._eval_const_str_expr(node)
    if full_s is not None:
        return [full_s]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left_c = collapse_partial_str_chunks(checker, node.left)
        right_c = collapse_partial_str_chunks(checker, node.right)
        if left_c and right_c and left_c[-1] and right_c[0]:
            return left_c[:-1] + [left_c[-1] + right_c[0]] + right_c[1:]
        return [c for c in (*left_c, *right_c) if c]
    if isinstance(node, ast.JoinedStr):
        return _collapse_joined_str_chunks(checker, node)
    return [""]


def _has_partial_binop_traversal(checker: Any, node: ast.BinOp) -> bool:
    for chunk in collapse_partial_str_chunks(checker, node):
        if (
            "../" in chunk
            or "..\\" in chunk
            or chunk.endswith(("/..", "\\.."))
            or (chunk.strip() == ".." and isinstance(node.op, ast.Mult))
        ):
            return True
    return False


def _has_joined_str_traversal(checker: Any, node: ast.JoinedStr) -> bool:
    pieces: List[str] = []
    for part in node.values:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            pieces.append(part.value)
        elif isinstance(part, ast.FormattedValue):
            pieces.append(checker._eval_const_str_expr(part.value) or "")
    raw_parts = "".join(pieces)
    return (
        "../" in raw_parts
        or "..\\" in raw_parts
        or raw_parts.strip() == ".."
        or raw_parts.endswith(("/..", "\\.."))
    )


def has_traversal_in_node(checker: Any, node: ast.AST) -> bool:
    """Verifica se un argomento stringa costante o parziale (+, *, f-string) contiene '..'."""
    full_s = checker._eval_const_str_expr(node)
    if full_s is not None:
        segs = [seg for seg in re.split(r"[\\/]+", full_s.strip()) if seg]
        if ".." in segs:
            return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult)):
        return _has_partial_binop_traversal(checker, node)
    if isinstance(node, ast.JoinedStr):
        return _has_joined_str_traversal(checker, node)
    return False


def find_literal_env_token_in_node(checker: Any, node: ast.AST) -> Optional[str]:
    """Individua token env letterali non espansi in costanti o f-string."""
    full_s = checker._eval_const_str_expr(node)
    if full_s is not None:
        m = LITERAL_ENV_PATH_RE.search(full_s)
        return m.group(0) if m else None
    if isinstance(node, ast.JoinedStr):
        for part in node.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                m = LITERAL_ENV_PATH_RE.search(part.value)
                if m:
                    return m.group(0)
    return None
