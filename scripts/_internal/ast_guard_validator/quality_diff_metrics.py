# -*- coding: utf-8 -*-
"""Helper di valutazione metriche AST differenziali per quality_diff_checker."""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation
from _internal.ast_guard_validator.validator_helpers import parse_ast_cached

MAX_NEW_FUNC_CC: int = 15
MAX_NEW_FUNC_NESTING: int = 4


def _is_test_path(target_file: str) -> bool:
    """Identifica i file test dai segmenti del percorso normalizzato."""
    norm = str(target_file or "").replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    base = parts[-1] if parts else ""
    return (
        base.startswith("test_")
        or base.endswith("_test.py")
        or "tests" in parts
    )


def _collect_new_silent_except_violations(
    qname: str,
    pre_lines: Sequence[int],
    post_lines: Sequence[int],
    target_file: str,
) -> List[QualityDiffViolation]:
    """Segnala ogni nuovo handler except ampio silenzioso introdotto rispetto al baseline."""
    new_count = len(post_lines) - len(pre_lines)
    if new_count <= 0:
        return []
    pre_set = set(pre_lines)
    unseen = [ln for ln in post_lines if ln not in pre_set]
    reported = (
        unseen[:new_count]
        if len(unseen) >= new_count
        else list(post_lines[-new_count:])
    )
    return [
        QualityDiffViolation(
            rule_id="QD-SILENT-EXCEPT",
            file_path=target_file,
            symbol_name=qname,
            line_number=exc_ln,
            severity="HIGH",
            message=f"New silent broad except handler introduced in '{qname}'.",
        )
        for exc_ln in reported
    ]


def _append_cc_and_nest_regressions(
    qname: str,
    pre_m: Dict[str, Any],
    post_m: Dict[str, Any],
    target_file: str,
    out: List[QualityDiffViolation],
) -> None:
    """Segnala regressioni di complessita e nesting escludendo le sole guardie difensive minime."""
    ln = int(post_m["lineno"])
    pre_cc, post_cc = int(pre_m["cc"]), int(post_m["cc"])
    pre_nest, post_nest = int(pre_m["nesting"]), int(post_m["nesting"])
    exempt_cc = post_cc <= 10 and (post_cc - pre_cc) <= 2 and post_nest <= max(pre_nest, 2)
    exempt_nest = pre_nest == 0 and post_nest == 1 and post_cc <= 10
    if post_cc > pre_cc and not exempt_cc:
        out.append(QualityDiffViolation(
            rule_id="QD-CC-REGRESSION", file_path=target_file, symbol_name=qname,
            line_number=ln, severity="MEDIUM",
            message=f"Cyclomatic complexity regressed in '{qname}' ({pre_cc} -> {post_cc}).",
        ))
    if post_nest > pre_nest and not exempt_nest:
        out.append(QualityDiffViolation(
            rule_id="QD-NESTING-REGRESSION", file_path=target_file, symbol_name=qname,
            line_number=ln, severity="MEDIUM",
            message=f"Max nesting regressed in '{qname}' ({pre_nest} -> {post_nest}).",
        ))


def _check_modified_function(
    qname: str,
    pre_m: Dict[str, Any],
    post_m: Dict[str, Any],
    target_file: str,
    *,
    skip_prod_cc: bool = False,
) -> List[QualityDiffViolation]:
    """Verifica che una funzione modificata non subisca regressioni di CC, nesting o except."""
    out: List[QualityDiffViolation] = []
    if pre_m["body_dump"] == post_m["body_dump"]:
        return out
    if not skip_prod_cc:
        _append_cc_and_nest_regressions(qname, pre_m, post_m, target_file, out)
    out.extend(
        _collect_new_silent_except_violations(
            qname, pre_m["silent_except_lines"], post_m["silent_except_lines"], target_file
        )
    )
    pre_taut = len(pre_m["test_assert_issues"])
    post_taut = post_m["test_assert_issues"]
    if len(post_taut) > pre_taut:
        for rid, issue_ln, msg in post_taut[pre_taut:]:
            out.append(
                QualityDiffViolation(
                    rule_id=rid,
                    file_path=target_file,
                    symbol_name=qname,
                    line_number=issue_ln,
                    severity="HIGH",
                    message=msg,
                )
            )
    return out


def _check_added_function(
    qname: str, post_m: Dict[str, Any], target_file: str, *, skip_prod_cc: bool = False
) -> List[QualityDiffViolation]:
    """Applica i tetti di complessita, nesting, silent except e tautologia alle funzioni nuove."""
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
                    f"New function '{qname}' exceeds CC limit "
                    f"({post_m['cc']} > {MAX_NEW_FUNC_CC})."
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
    for exc_ln in post_m["silent_except_lines"]:
        out.append(
            QualityDiffViolation(
                rule_id="QD-SILENT-EXCEPT",
                file_path=target_file,
                symbol_name=qname,
                line_number=exc_ln,
                severity="HIGH",
                message=f"Silent broad except handler in added function '{qname}'.",
            )
        )
    for rid, issue_ln, msg in post_m["test_assert_issues"]:
        out.append(
            QualityDiffViolation(
                rule_id=rid,
                file_path=target_file,
                symbol_name=qname,
                line_number=issue_ln,
                severity="HIGH",
                message=msg,
            )
        )
    return out


def _syntax_error_violation(
    target_file: str, syn_err: Optional[SyntaxError], label: str
) -> QualityDiffViolation:
    return QualityDiffViolation(
        rule_id="QD-SYNTAX-ERROR",
        file_path=target_file,
        symbol_name=None,
        line_number=getattr(syn_err, "lineno", None),
        severity="HIGH",
        message=f"{label} in '{target_file}': {getattr(syn_err, 'msg', str(syn_err or 'invalid syntax'))}",
    )


def _parse_diff_trees_or_error(
    pre_code: str, post_code: str, target_file: str
) -> Tuple[Optional[Tuple[ast.AST, ast.AST]], List[QualityDiffViolation]]:
    """Parsa pre/post AST tramite RepoSnapshotCache fail-closed con QD-SYNTAX-ERROR."""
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
    """Parsa pre/post tramite cache condivisa restituendo None su errori di sintassi."""
    pre_tree, pre_err = parse_ast_cached(pre_code, filename="<pre>")
    post_tree, post_err = parse_ast_cached(post_code, filename="<post>")
    if pre_err is not None or post_err is not None or pre_tree is None or post_tree is None:
        return None
    return pre_tree, post_tree
