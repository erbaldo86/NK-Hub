# [ROLE]: AST mutation contracts, operator lookup/apply tables, and gate report builders.
"""Contratti Pydantic, operatori di mutazione AST e builder di MutationGateReport."""

from __future__ import annotations

import ast
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict

CMP_FLIPS: Dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.GtE,
    ast.GtE: ast.Lt,
    ast.Gt: ast.LtE,
    ast.LtE: ast.Gt,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}
BINOP_FLIPS: Dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
    ast.FloorDiv: ast.Mult,
}
AUGOP_FLIPS: Dict[type[ast.operator], type[ast.operator]] = dict(BINOP_FLIPS)
OP_ORDER: Tuple[str, ...] = (
    "ComparisonFlip",
    "BoolOpFlip",
    "BinOpFlip",
    "AugAssignFlip",
    "UnaryNotDrop",
    "BoolReturnFlip",
    "ReturnNoneFlip",
    "BoundaryOffByOne",
)
PATH_HINT_TOKENS: Tuple[str, ...] = (
    "path",
    "dir",
    "root",
    "file",
    "folder",
    "base",
    "stage",
    "stg",
    "sandbox",
    "sb",
    "ws",
    "mirror",
    "tmp",
    "temp",
    "cwd",
)
_TYPE_ALIAS_NODE = getattr(ast, "TypeAlias", None)
_IGNORED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_BRANCH_NODES = (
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
_GENERIC_STEMS = frozenset(
    {
        "__init__",
        "cli",
        "constants",
        "models",
        "helpers",
        "engine",
        "schemas",
        "utils",
        "runner",
        "evaluator",
    }
)


class MutantOutcome(BaseModel):
    """Esito dell'esecuzione fail-fast su un singolo mutante AST."""

    model_config = ConfigDict(strict=True, extra="forbid")
    mutant_id: str
    operator: str
    function_name: str
    line_number: int
    killed: bool
    exit_code: int
    timed_out: bool
    crashed: bool = False
    duration_sec: float


class MutationGateReport(BaseModel):
    """Rapporto complessivo del gate di mutation testing differenziale."""

    model_config = ConfigDict(strict=True, extra="forbid")
    status: str = "PASS"
    passed: bool
    baseline_passed: bool
    target_file: str
    touched_functions: List[str]
    mutants_total: int
    mutants_killed: int
    mutants_survived: int
    mutants_timed_out: int = 0
    mutants_crashed: int = 0
    kill_rate: float
    min_kill_rate: float
    budget_exhausted: bool
    elapsed_sec: float
    outcomes: List[MutantOutcome]
    message: str
    report_signature: Optional[Dict[str, Any]] = None


def is_ignored_scope_node(node: ast.AST) -> bool:
    """True per definizioni annidate e TypeAlias esclusi dalla mutazione locale."""
    return isinstance(node, _IGNORED_SCOPES) or (
        _TYPE_ALIAS_NODE is not None and isinstance(node, _TYPE_ALIAS_NODE)
    )


def iter_owned_children(node: ast.AST) -> List[ast.AST]:
    """Restituisce i nodi figli eseguibili escludendo la type annotation di AnnAssign."""
    if isinstance(node, ast.AnnAssign):
        return [node.target, node.value] if node.value is not None else [node.target]
    return list(ast.iter_child_nodes(node))


def is_boundary_context(node: ast.AST, parent: Optional[ast.AST]) -> bool:
    """Verifica che la costante int sia un bound in ast.Compare o chiamata range()."""
    if (
        not isinstance(node, ast.Constant)
        or not isinstance(node.value, int)
        or isinstance(node.value, bool)
    ):
        return False
    return isinstance(parent, ast.Compare) or (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Name)
        and parent.func.id == "range"
    )


def _is_str_literal_expr(expr: ast.AST) -> bool:
    return isinstance(expr, ast.JoinedStr) or (
        isinstance(expr, ast.Constant) and isinstance(expr.value, str)
    )


def is_path_expr(expr: ast.AST) -> bool:
    """Riconosce espressioni pathlib per evitare mutazioni Path / 'x' -> Path * 'x'."""
    if _is_str_literal_expr(expr):
        return True
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
        return is_path_expr(expr.left) or is_path_expr(expr.right)
    if isinstance(expr, ast.Call):
        fn_name = (
            expr.func.id if isinstance(expr.func, ast.Name) else getattr(expr.func, "attr", "")
        )
        if fn_name in ("Path", "PurePath", "PosixPath", "WindowsPath", "resolve", "joinpath"):
            return True
    ident = (
        expr.id.lower()
        if isinstance(expr, ast.Name)
        else (expr.attr.lower() if isinstance(expr, ast.Attribute) else "")
    )
    return any(tok in ident for tok in PATH_HINT_TOKENS)


def is_path_div_binop(node: ast.BinOp) -> bool:
    """Restituisce True quando l'operatore / e usato come join di percorsi Path."""
    return isinstance(node.op, ast.Div) and (is_path_expr(node.left) or is_path_expr(node.right))


def _match_compare(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    return (
        "ComparisonFlip"
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP_FLIPS
        else None
    )


def _match_boolop(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    return (
        "BoolOpFlip"
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or))
        else None
    )


def _match_binop(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if (
        not isinstance(node, ast.BinOp)
        or type(node.op) not in BINOP_FLIPS
        or is_path_div_binop(node)
    ):
        return None
    if _is_str_literal_expr(node.left) or _is_str_literal_expr(node.right):
        return None
    return "BinOpFlip"


def _match_augassign(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if not isinstance(node, ast.AugAssign) or type(node.op) not in AUGOP_FLIPS:
        return None
    return (
        None
        if (
            (isinstance(node.op, ast.Add) and _is_str_literal_expr(node.value))
            or (
                isinstance(node.op, ast.Div)
                and (is_path_expr(node.target) or is_path_expr(node.value))
            )
        )
        else "AugAssignFlip"
    )


def _match_unary(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    return (
        "UnaryNotDrop"
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and parent is not None
        else None
    )


def _match_return(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if not isinstance(node, ast.Return) or node.value is None:
        return None
    return (
        (
            "BoolReturnFlip"
            if isinstance(node.value.value, bool)
            else (None if node.value.value is None else "ReturnNoneFlip")
        )
        if isinstance(node.value, ast.Constant)
        else "ReturnNoneFlip"
    )


def _match_constant(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    return "BoundaryOffByOne" if is_boundary_context(node, parent) else None


_NODE_MATCH_TABLE: Dict[type[ast.AST], Callable[[ast.AST, Optional[ast.AST]], Optional[str]]] = {
    ast.Compare: _match_compare,
    ast.BoolOp: _match_boolop,
    ast.BinOp: _match_binop,
    ast.AugAssign: _match_augassign,
    ast.UnaryOp: _match_unary,
    ast.Return: _match_return,
    ast.Constant: _match_constant,
}


def match_operator_for_node(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    """Classifica il singolo nodo AST tramite tabella di lookup (CC <= 2)."""
    return (
        matcher(node, parent)
        if (matcher := _NODE_MATCH_TABLE.get(type(node))) is not None
        else None
    )


def replace_unary_not_child(parent: Optional[ast.AST], target_unary: ast.UnaryOp) -> str:
    """Rimuove ast.Not sostituendo target_unary nel padre con il suo operando."""
    if parent is None:
        return ""
    for field_name, field_val in ast.iter_fields(parent):
        if field_val is target_unary:
            setattr(parent, field_name, target_unary.operand)
            return ast.unparse(target_unary.operand)
        if isinstance(field_val, list):
            for idx, item in enumerate(field_val):
                if item is target_unary:
                    field_val[idx] = target_unary.operand
                    return ast.unparse(target_unary.operand)
    return ""


def _apply_comparison_flip(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Compare):
        node.ops[0] = CMP_FLIPS[type(node.ops[0])]()
    return None


def _apply_boolop_flip(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.BoolOp):
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    return None


def _apply_binop_flip(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.BinOp):
        node.op = BINOP_FLIPS[type(node.op)]()
    return None


def _apply_augassign_flip(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.AugAssign):
        node.op = AUGOP_FLIPS[type(node.op)]()
    return None


def _apply_unary_not_drop(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    return (
        (replaced if (replaced := replace_unary_not_child(parent, node)) else None)
        if isinstance(node, ast.UnaryOp)
        else None
    )


def _apply_bool_return_flip(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant):
        node.value = ast.Constant(value=not bool(node.value.value))
    return None


def _apply_return_none_flip(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Return):
        node.value = ast.Constant(value=None)
    return None


def _apply_boundary_off_by_one(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        old_val = int(node.value)
        node.value = old_val + 1 if old_val == 0 else old_val - 1
    return None


_MUTATION_APPLY_TABLE: Dict[str, Callable[[ast.AST, Optional[ast.AST]], Optional[str]]] = {
    "ComparisonFlip": _apply_comparison_flip,
    "BoolOpFlip": _apply_boolop_flip,
    "BinOpFlip": _apply_binop_flip,
    "AugAssignFlip": _apply_augassign_flip,
    "UnaryNotDrop": _apply_unary_not_drop,
    "BoolReturnFlip": _apply_bool_return_flip,
    "ReturnNoneFlip": _apply_return_none_flip,
    "BoundaryOffByOne": _apply_boundary_off_by_one,
}


def apply_node_mutation(node: ast.AST, op_name: str, parent: Optional[ast.AST] = None) -> str:
    """Applica in-place la mutazione tramite tabella di dispatch (CC <= 3, nesting <= 1)."""
    if (applier := _MUTATION_APPLY_TABLE.get(op_name)) is None:
        return ast.unparse(node)
    return override if (override := applier(node, parent)) else ast.unparse(node)


def _fail_empty_report(
    target_file: str,
    min_kill_rate: float,
    elapsed: float,
    message: str,
    *,
    touched: Optional[List[str]] = None,
    mutants_count: int = 0,
) -> MutationGateReport:
    return MutationGateReport(
        status="FAIL",
        passed=False,
        baseline_passed=False,
        target_file=target_file,
        touched_functions=touched or [],
        mutants_total=mutants_count,
        mutants_killed=0,
        mutants_survived=mutants_count,
        mutants_timed_out=0,
        mutants_crashed=0,
        kill_rate=0.0,
        min_kill_rate=min_kill_rate,
        budget_exhausted=False,
        elapsed_sec=elapsed,
        outcomes=[],
        message=message,
    )


def _build_missing_target_report(
    ws_root: Path, rel_target: str, staged_requested: bool, min_kill_rate: float, t0: float
) -> MutationGateReport:
    msg = (
        f"Target staged source file not found in staging: {rel_target}"
        if staged_requested and (ws_root / rel_target).is_file()
        else f"Target source file not found: {rel_target}"
    )
    return _fail_empty_report(rel_target, min_kill_rate, round(time.perf_counter() - t0, 4), msg)


def _build_syntax_error_report(
    rel_target: str, syntax_exc: SyntaxError, min_kill_rate: float, t0: float
) -> MutationGateReport:
    lineno, detail = (
        (getattr(syntax_exc, "lineno", None) or 1),
        (getattr(syntax_exc, "msg", None) or str(syntax_exc)),
    )
    return _fail_empty_report(
        rel_target,
        min_kill_rate,
        round(time.perf_counter() - t0, 4),
        f"Mutation gate FAIL: SyntaxError in {rel_target} L{lineno}: {detail}",
    )


def _build_baseline_abort_report(
    rel_target: str, touched: List[str], mutants_count: int, min_kill_rate: float, elapsed: float
) -> MutationGateReport:
    return _fail_empty_report(
        rel_target,
        min_kill_rate,
        elapsed,
        "Mutation gate aborted: baseline tests failed in ShadowSandbox.",
        touched=touched,
        mutants_count=mutants_count,
    )


def _build_vacuous_pass_report(
    stg_dir: Path,
    rel_target: str,
    touched: List[str],
    min_kill_rate: float,
    elapsed: float,
    executable_diff: bool = False,
) -> MutationGateReport:
    if executable_diff:
        unmeasured_msg = (
            "Mutation Gate UNMEASURED: 0 mutants generated on executable Python diff "
            f"in {rel_target}."
        )
        return MutationGateReport(
            status="UNMEASURED",
            passed=False,
            baseline_passed=True,
            target_file=rel_target,
            touched_functions=touched,
            mutants_total=0,
            mutants_killed=0,
            mutants_survived=0,
            mutants_timed_out=0,
            mutants_crashed=0,
            kill_rate=0.0,
            min_kill_rate=min_kill_rate,
            budget_exhausted=False,
            elapsed_sec=elapsed,
            outcomes=[],
            message=unmeasured_msg,
        )
    if not touched:
        vac_msg = (
            "No touched functions in staged diff (not applicable; kill_rate=0.0)."
            if (stg_dir / rel_target).is_file()
            else (
                "Target not modified in staging; baseline verified (not applicable; kill_rate=0.0)."
            )
        )
    else:
        vac_msg = "No mutable AST operators in touched functions (not applicable; kill_rate=0.0)."
    return MutationGateReport(
        status="PASS",
        passed=True,
        baseline_passed=True,
        target_file=rel_target,
        touched_functions=touched,
        mutants_total=0,
        mutants_killed=0,
        mutants_survived=0,
        mutants_timed_out=0,
        mutants_crashed=0,
        kill_rate=0.0,
        min_kill_rate=min_kill_rate,
        budget_exhausted=False,
        elapsed_sec=elapsed,
        outcomes=[],
        message=vac_msg,
    )


def _count_outcome_stats(outcomes: List[MutantOutcome]) -> Tuple[int, int, int, int]:
    killed_cnt = sum(1 for i in outcomes if i.killed)
    timed_out_cnt = sum(1 for i in outcomes if i.timed_out)
    crashed_cnt = sum(1 for i in outcomes if i.crashed)
    survived_cnt = sum(1 for i in outcomes if not i.killed and not i.timed_out and not i.crashed)
    return killed_cnt, timed_out_cnt, crashed_cnt, survived_cnt


def _build_final_gate_report(
    rel_target: str,
    touched: List[str],
    mutants: Sequence[object] | List[object],
    outcomes: List[MutantOutcome],
    budget_exhausted: bool,
    min_kill_rate: float,
    elapsed: float,
) -> MutationGateReport:
    killed_cnt, timed_out_cnt, crashed_cnt, survived_cnt = _count_outcome_stats(outcomes)
    total_run = len(outcomes)
    kill_rate = round(killed_cnt / total_run, 4) if total_run > 0 else 0.0
    gate_ok = (
        (not budget_exhausted)
        and total_run == len(mutants)
        and total_run > 0
        and kill_rate >= min_kill_rate
    )
    if gate_ok:
        msg = f"Mutation Gate PASS: kill_rate={kill_rate:.1%} ({killed_cnt}/{total_run})."
    elif budget_exhausted or total_run < len(mutants):
        msg = (
            f"Mutation Gate FAIL: budget exhausted "
            f"({total_run}/{len(mutants)} mutants run, kill_rate={kill_rate:.1%})."
        )
    else:
        msg = (
            f"Mutation Gate FAIL: kill_rate={kill_rate:.1%} < {min_kill_rate:.1%} "
            f"({killed_cnt}/{total_run}, timed_out={timed_out_cnt}, crashed={crashed_cnt})."
        )
    return MutationGateReport(
        status="PASS" if gate_ok else "FAIL",
        passed=gate_ok,
        baseline_passed=True,
        target_file=rel_target,
        touched_functions=touched,
        mutants_total=total_run,
        mutants_killed=killed_cnt,
        mutants_survived=survived_cnt,
        mutants_timed_out=timed_out_cnt,
        mutants_crashed=crashed_cnt,
        kill_rate=kill_rate,
        min_kill_rate=min_kill_rate,
        budget_exhausted=budget_exhausted,
        elapsed_sec=elapsed,
        outcomes=outcomes,
        message=msg,
    )


__all__ = [
    "AUGOP_FLIPS",
    "BINOP_FLIPS",
    "CMP_FLIPS",
    "MutantOutcome",
    "MutationGateReport",
    "OP_ORDER",
    "PATH_HINT_TOKENS",
    "_BRANCH_NODES",
    "_GENERIC_STEMS",
    "_IGNORED_SCOPES",
    "_MUTATION_APPLY_TABLE",
    "_NODE_MATCH_TABLE",
    "_TYPE_ALIAS_NODE",
    "_apply_augassign_flip",
    "_apply_binop_flip",
    "_apply_bool_return_flip",
    "_apply_boolop_flip",
    "_apply_boundary_off_by_one",
    "_apply_comparison_flip",
    "_apply_return_none_flip",
    "_apply_unary_not_drop",
    "_build_baseline_abort_report",
    "_build_final_gate_report",
    "_build_missing_target_report",
    "_build_syntax_error_report",
    "_build_vacuous_pass_report",
    "_count_outcome_stats",
    "_fail_empty_report",
    "_is_str_literal_expr",
    "_match_augassign",
    "_match_binop",
    "_match_boolop",
    "_match_compare",
    "_match_constant",
    "_match_return",
    "_match_unary",
    "apply_node_mutation",
    "is_boundary_context",
    "is_ignored_scope_node",
    "is_path_div_binop",
    "is_path_expr",
    "iter_owned_children",
    "match_operator_for_node",
    "replace_unary_not_child",
]
