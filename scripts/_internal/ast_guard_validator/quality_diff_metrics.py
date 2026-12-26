# [ROLE]: Pure-AST quality-diff metrics, complexity/silent-except checks, and scope glob guards.
"""Metriche AST quality-diff, complessita ciclomatica, silent-except e guardie --allowed-files."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.ast_guard_validator.quality_diff_rules import (
    QualityDiffViolation,
    _NESTED_SCOPE_TYPES,
    compute_max_nesting,
    find_test_assert_issues,
)
from _internal.nk_common import classify_decorator_role as _metric_decorator_role

MAX_NEW_FUNC_CC: int = 15
MAX_NEW_FUNC_NESTING: int = 4
_BRANCH_NODE_TYPES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.IfExp,
    ast.Assert,
)


def _is_type_checking_guard(test_node: ast.AST) -> bool:
    return (isinstance(test_node, ast.Name) and test_node.id == "TYPE_CHECKING") or (
        isinstance(test_node, ast.Attribute) and test_node.attr == "TYPE_CHECKING"
    )


def _is_negated_type_checking_guard(test_node: ast.AST) -> bool:
    return (
        isinstance(test_node, ast.UnaryOp)
        and isinstance(test_node.op, ast.Not)
        and _is_type_checking_guard(test_node.operand)
    )


def _iter_compound_children(stmt: ast.AST) -> List[ast.AST]:
    """Estrae i figli eseguibili a runtime di statement composti escludendo TYPE_CHECKING."""
    if isinstance(stmt, ast.If):
        if _is_type_checking_guard(stmt.test):
            return list(stmt.orelse)
        if _is_negated_type_checking_guard(stmt.test):
            return list(stmt.body)
    children: List[ast.AST] = []
    for attr in ("body", "orelse", "handlers", "finalbody"):
        if isinstance((sub := getattr(stmt, attr, None)), list):
            for child in sub:
                children.extend(child.body) if isinstance(
                    child, ast.ExceptHandler
                ) else children.append(child)
    return children


def _iter_top_level_import_from(tree: ast.AST) -> List[ast.ImportFrom]:
    """Estrae i nodi ast.ImportFrom eseguiti al livello top-level escludendo TYPE_CHECKING."""
    collected: List[ast.ImportFrom] = []
    stack: List[ast.AST] = list(getattr(tree, "body", []))
    while stack:
        stmt = stack.pop(0)
        if isinstance(stmt, ast.ImportFrom):
            collected.append(stmt)
        elif isinstance(stmt, (ast.If, ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor)):
            stack.extend(_iter_compound_children(stmt))
    return collected


def _is_broad_exception_type(exc_type: Optional[ast.expr]) -> bool:
    if exc_type is None or (
        isinstance(exc_type, ast.Name) and exc_type.id in ("Exception", "BaseException")
    ):
        return True
    return isinstance(exc_type, ast.Tuple) and any(
        _is_broad_exception_type(elt) for elt in exc_type.elts
    )


def _is_noop_body(stmts: Sequence[ast.stmt]) -> bool:
    for st in stmts:
        if isinstance(st, ast.Pass) or (
            isinstance(st, ast.Expr)
            and isinstance(st.value, ast.Constant)
            and (st.value.value is Ellipsis or isinstance(st.value.value, str))
        ):
            continue
        return False
    return True


def find_silent_except_handlers(fn_node: ast.AST) -> List[int]:
    """Individua i numeri di riga di handler except silenziosi dentro la funzione."""
    lines, stack = [], list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if (
            isinstance(node, ast.ExceptHandler)
            and _is_broad_exception_type(node.type)
            and _is_noop_body(node.body)
        ):
            lines.append(getattr(node, "lineno", 1))
        stack.extend(ast.iter_child_nodes(node))
    return sorted(lines)


def _is_wildcard_match_case(node: ast.AST) -> bool:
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
    cc, stack = 1, list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, _BRANCH_NODE_TYPES) or (
            type(node).__name__ == "match_case" and not _is_wildcard_match_case(node)
        ):
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
        stack.extend(ast.iter_child_nodes(node))
    return cc


def _resolve_metric_qname(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef, prefix: str, existing: Dict[str, Dict[str, Any]]
) -> str:
    base_qname, role = (
        (f"{prefix}.{stmt.name}" if prefix else stmt.name),
        _metric_decorator_role(stmt),
    )
    qname = f"{base_qname}[{role}]" if role in ("setter", "deleter") else base_qname
    if qname in existing:
        qname = (
            f"{base_qname}[{role}]"
            if (role and f"{base_qname}[{role}]" not in existing)
            else f"{qname}@{stmt.lineno}"
        )
    return qname


def extract_function_metrics(
    tree: ast.AST, is_test_file: bool = False
) -> Dict[str, Dict[str, Any]]:
    """Estrae metriche qualitative pure-AST indicizzate per nome qualificato di funzione."""
    metrics: Dict[str, Dict[str, Any]] = {}

    def _visit_block(stmts: Sequence[ast.stmt], prefix: str) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                _visit_block(stmt.body, f"{prefix}.{stmt.name}" if prefix else stmt.name)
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


def _is_test_path(target_file: str) -> bool:
    parts = [p for p in str(target_file or "").replace("\\", "/").lower().split("/") if p]
    base = parts[-1] if parts else ""
    return base.startswith("test_") or base.endswith("_test.py") or "tests" in parts


def _collect_new_silent_except_violations(
    qname: str, pre_lines: Sequence[int], post_lines: Sequence[int], target_file: str
) -> List[QualityDiffViolation]:
    if (new_count := len(post_lines) - len(pre_lines)) <= 0:
        return []
    pre_set = set(pre_lines)
    unseen = [ln for ln in post_lines if ln not in pre_set]
    reported = unseen[:new_count] if len(unseen) >= new_count else list(post_lines[-new_count:])
    return [
        QualityDiffViolation(
            rule_id="QD-SILENT-EXCEPT",
            file_path=target_file,
            symbol_name=qname,
            line_number=ln,
            severity="HIGH",
            message=f"New silent broad except handler introduced in '{qname}'.",
        )
        for ln in reported
    ]


def _append_cc_and_nest_regressions(
    qname: str,
    pre_m: Dict[str, Any],
    post_m: Dict[str, Any],
    target_file: str,
    out: List[QualityDiffViolation],
) -> None:
    ln = int(post_m["lineno"])
    pre_cc, post_cc, pre_nest, post_nest = (
        int(pre_m["cc"]),
        int(post_m["cc"]),
        int(pre_m["nesting"]),
        int(post_m["nesting"]),
    )
    exempt_cc = post_cc <= 10 and (post_cc - pre_cc) <= 2 and post_nest <= max(pre_nest, 2)
    if post_cc > pre_cc and not exempt_cc:
        out.append(
            QualityDiffViolation(
                rule_id="QD-CC-REGRESSION",
                file_path=target_file,
                symbol_name=qname,
                line_number=ln,
                severity="MEDIUM",
                message=f"Cyclomatic complexity regressed in '{qname}' ({pre_cc} -> {post_cc}).",
            )
        )
    if post_nest > pre_nest and not (pre_nest == 0 and post_nest == 1 and post_cc <= 10):
        out.append(
            QualityDiffViolation(
                rule_id="QD-NESTING-REGRESSION",
                file_path=target_file,
                symbol_name=qname,
                line_number=ln,
                severity="MEDIUM",
                message=f"Max nesting regressed in '{qname}' ({pre_nest} -> {post_nest}).",
            )
        )


def _check_modified_function(
    qname: str,
    pre_m: Dict[str, Any],
    post_m: Dict[str, Any],
    target_file: str,
    *,
    skip_prod_cc: bool = False,
) -> List[QualityDiffViolation]:
    if pre_m["body_dump"] == post_m["body_dump"]:
        return []
    out: List[QualityDiffViolation] = []
    if not skip_prod_cc:
        _append_cc_and_nest_regressions(qname, pre_m, post_m, target_file, out)
    out.extend(
        _collect_new_silent_except_violations(
            qname, pre_m["silent_except_lines"], post_m["silent_except_lines"], target_file
        )
    )
    pre_taut, post_taut = len(pre_m["test_assert_issues"]), post_m["test_assert_issues"]
    if len(post_taut) > pre_taut:
        out.extend(
            QualityDiffViolation(
                rule_id=rid,
                file_path=target_file,
                symbol_name=qname,
                line_number=ln,
                severity="HIGH",
                message=msg,
            )
            for rid, ln, msg in post_taut[pre_taut:]
        )
    return out


def _check_added_function(
    qname: str, post_m: Dict[str, Any], target_file: str, *, skip_prod_cc: bool = False
) -> List[QualityDiffViolation]:
    out: List[QualityDiffViolation] = []
    ln = int(post_m["lineno"])
    if not skip_prod_cc and post_m["cc"] > MAX_NEW_FUNC_CC:
        out.append(
            QualityDiffViolation(
                rule_id="QD-CC-LIMIT",
                file_path=target_file,
                symbol_name=qname,
                line_number=ln,
                severity="MEDIUM",
                message=(
                    f"New function '{qname}' exceeds CC limit ({post_m['cc']} > {MAX_NEW_FUNC_CC})."
                ),
            )
        )
    if not skip_prod_cc and post_m["nesting"] > MAX_NEW_FUNC_NESTING:
        out.append(
            QualityDiffViolation(
                rule_id="QD-NESTING-LIMIT",
                file_path=target_file,
                symbol_name=qname,
                line_number=ln,
                severity="MEDIUM",
                message=(
                    f"New function '{qname}' exceeds nesting limit "
                    f"({post_m['nesting']} > {MAX_NEW_FUNC_NESTING})."
                ),
            )
        )
    out.extend(
        QualityDiffViolation(
            rule_id="QD-SILENT-EXCEPT",
            file_path=target_file,
            symbol_name=qname,
            line_number=exc_ln,
            severity="HIGH",
            message=f"Silent broad except handler in added function '{qname}'.",
        )
        for exc_ln in post_m["silent_except_lines"]
    )
    out.extend(
        QualityDiffViolation(
            rule_id=rid,
            file_path=target_file,
            symbol_name=qname,
            line_number=issue_ln,
            severity="HIGH",
            message=msg,
        )
        for rid, issue_ln, msg in post_m["test_assert_issues"]
    )
    return out


def _syntax_error_violation(
    target_file: str, syn_err: Optional[SyntaxError], label: str
) -> QualityDiffViolation:
    detail = getattr(syn_err, "msg", str(syn_err or "invalid syntax"))
    return QualityDiffViolation(
        rule_id="QD-SYNTAX-ERROR",
        file_path=target_file,
        symbol_name=None,
        line_number=getattr(syn_err, "lineno", None),
        severity="HIGH",
        message=f"{label} in '{target_file}': {detail}",
    )


def _parse_diff_trees_or_error(
    pre_code: str, post_code: str, target_file: str
) -> Tuple[Optional[Tuple[ast.AST, ast.AST]], List[QualityDiffViolation]]:
    from _internal.ast_guard_validator.validator import parse_ast_cached

    post_tree, post_err = parse_ast_cached(post_code, filename=target_file)
    if post_err is not None or post_tree is None:
        return None, [_syntax_error_violation(target_file, post_err, "SyntaxError")]
    if pre_code:
        pre_tree, pre_err = parse_ast_cached(pre_code, filename=target_file)
        if pre_err is not None or pre_tree is None:
            return None, [_syntax_error_violation(target_file, pre_err, "Baseline SyntaxError")]
    else:
        pre_tree = ast.Module(body=[], type_ignores=[])
    return (pre_tree, post_tree), []


def _parse_delta_trees(pre_code: str, post_code: str) -> Optional[Tuple[ast.AST, ast.AST]]:
    from _internal.ast_guard_validator.validator import parse_ast_cached

    pre_tree, pre_err = parse_ast_cached(pre_code, filename="<pre>")
    post_tree, post_err = parse_ast_cached(post_code, filename="<post>")
    return (
        None
        if (pre_err is not None or post_err is not None or pre_tree is None or post_tree is None)
        else (pre_tree, post_tree)
    )


def compute_file_delta_cc(pre_code: str, post_code: str) -> int:
    """Restituisce la somma netta delta_cc sulle funzioni modificate rispetto al baseline."""
    if (
        pre_code == post_code
        or not pre_code
        or (trees := _parse_delta_trees(pre_code, post_code)) is None
    ):
        return 0
    pre_funcs, post_funcs = extract_function_metrics(trees[0]), extract_function_metrics(trees[1])
    return sum(
        int(m["cc"]) - int(pre_funcs[q]["cc"])
        for q, m in post_funcs.items()
        if q in pre_funcs and pre_funcs[q]["body_dump"] != m["body_dump"]
    )


def _compile_segment_glob(norm_pat: str) -> re.Pattern[str]:
    parts, i, n = ["^"], 0, len(norm_pat)
    while i < n:
        if norm_pat.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif norm_pat.startswith("**", i):
            parts.append(".*")
            i += 2
        elif norm_pat[i] in ("*", "?"):
            parts.append("[^/]*" if norm_pat[i] == "*" else "[^/]")
            i += 1
        else:
            parts.append(re.escape(norm_pat[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _strip_rel_prefix(raw: str) -> str:
    clean = raw.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


def _single_pattern_matches(norm_rel: str, pat: str) -> bool:
    if not (norm_pat := _strip_rel_prefix(pat)):
        return False
    if norm_pat.endswith("/"):
        return (
            bool(_compile_segment_glob(norm_pat + "**").match(norm_rel))
            if ("*" in norm_pat or "?" in norm_pat)
            else norm_rel.startswith(norm_pat)
        )
    return True if norm_rel == norm_pat else bool(_compile_segment_glob(norm_pat).match(norm_rel))


def _matches_allowed_pattern(rel_posix: str, patterns: Sequence[str]) -> bool:
    norm_rel = _strip_rel_prefix(rel_posix)
    return any(_single_pattern_matches(norm_rel, pat) for pat in patterns)


def _resolve_rel_staged_posix(fpath: Path, base: Path) -> Optional[str]:
    try:
        return fpath.resolve().relative_to(base).as_posix()
    except (ValueError, OSError):
        return None


def check_allowed_files(
    staged_files: Sequence[Path], stage_dir: Path, allowed_patterns: Sequence[str]
) -> List[QualityDiffViolation]:
    """Segnala i file in staging fuori dal perimetro --allowed-files o fuori stage_dir."""
    if not (clean_patterns := [p.strip() for p in allowed_patterns if p.strip()]):
        return []
    violations, base = [], stage_dir.resolve()
    for fpath in staged_files:
        if fpath.name == ".gitkeep" or "__pycache__" in fpath.parts:
            continue
        if (rel_posix := _resolve_rel_staged_posix(fpath, base)) is None:
            violations.append(
                QualityDiffViolation(
                    rule_id="QD-SCOPE-CREEP",
                    file_path=fpath.as_posix(),
                    severity="HIGH",
                    message=(
                        f"Staged file '{fpath.as_posix()}' escapes stage directory "
                        f"'{base.as_posix()}'."
                    ),
                )
            )
        elif not _matches_allowed_pattern(rel_posix, clean_patterns):
            violations.append(
                QualityDiffViolation(
                    rule_id="QD-SCOPE-CREEP",
                    file_path=rel_posix,
                    severity="HIGH",
                    message=f"Staged file '{rel_posix}' is outside --allowed-files perimeter.",
                )
            )
    return violations


__all__ = [
    "MAX_NEW_FUNC_CC",
    "MAX_NEW_FUNC_NESTING",
    "check_allowed_files",
    "compute_cyclomatic_complexity",
    "compute_file_delta_cc",
    "extract_function_metrics",
    "find_silent_except_handlers",
]
