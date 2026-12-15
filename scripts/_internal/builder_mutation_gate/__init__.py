# -*- coding: utf-8 -*-
"""Pacchetto interno builder_mutation_gate: contratti, operatori AST, target_prep, hotspot e facciata."""

from __future__ import annotations

import ast, os, pkgutil, sys, time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple
from pydantic import BaseModel, ConfigDict

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.dast_sandbox_runner.sandbox_fs import _build_sanitized_sandbox_env
from _internal.nk_common import classify_decorator_role as _decorator_role
from _internal.nk_common.io import LANE_CONTAINER_DIRNAME
from _internal.nk_common.paths import strip_staging_rel_parts

try:
    from _internal.nk_common.nvme_base_cache import get_repo_snapshot_cache
except ImportError:
    get_repo_snapshot_cache = None  # type: ignore[assignment]

try:
    from platform_runner import safe_subprocess_run
except ImportError:
    from scripts.platform_runner import safe_subprocess_run

CMP_FLIPS: Dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt,
    ast.Gt: ast.LtE, ast.LtE: ast.Gt, ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In,
}
BINOP_FLIPS: Dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult, ast.FloorDiv: ast.Mult,
}
AUGOP_FLIPS: Dict[type[ast.operator], type[ast.operator]] = dict(BINOP_FLIPS)
OP_ORDER: Tuple[str, ...] = (
    "ComparisonFlip", "BoolOpFlip", "BinOpFlip", "AugAssignFlip",
    "UnaryNotDrop", "BoolReturnFlip", "ReturnNoneFlip", "BoundaryOffByOne",
)
PATH_HINT_TOKENS: Tuple[str, ...] = ("path", "dir", "root", "file", "folder", "base", "stage", "stg", "sandbox", "sb", "ws", "mirror", "tmp", "temp", "cwd")
_TYPE_ALIAS_NODE = getattr(ast, "TypeAlias", None)
_IGNORED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_BRANCH_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp, ast.Assert)
_GENERIC_STEMS = frozenset({"__init__", "cli", "constants", "models", "helpers", "engine", "schemas", "utils", "runner", "evaluator"})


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
    return isinstance(node, _IGNORED_SCOPES) or (_TYPE_ALIAS_NODE is not None and isinstance(node, _TYPE_ALIAS_NODE))


def iter_owned_children(node: ast.AST) -> List[ast.AST]:
    """Restituisce i nodi figli eseguibili escludendo la type annotation di AnnAssign."""
    if isinstance(node, ast.AnnAssign):
        return [node.target, node.value] if node.value is not None else [node.target]
    return list(ast.iter_child_nodes(node))


def is_boundary_context(node: ast.AST, parent: Optional[ast.AST]) -> bool:
    """Verifica che la costante int sia un bound in ast.Compare o chiamata range()."""
    if not isinstance(node, ast.Constant) or not isinstance(node.value, int) or isinstance(node.value, bool):
        return False
    return isinstance(parent, ast.Compare) or (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id == "range")


def _is_str_literal_expr(expr: ast.AST) -> bool:
    return isinstance(expr, ast.JoinedStr) or (isinstance(expr, ast.Constant) and isinstance(expr.value, str))


def is_path_expr(expr: ast.AST) -> bool:
    """Riconosce espressioni pathlib per evitare mutazioni Path / 'x' -> Path * 'x'."""
    if _is_str_literal_expr(expr):
        return True
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
        return is_path_expr(expr.left) or is_path_expr(expr.right)
    if isinstance(expr, ast.Call):
        fn_name = expr.func.id if isinstance(expr.func, ast.Name) else getattr(expr.func, "attr", "")
        if fn_name in ("Path", "PurePath", "PosixPath", "WindowsPath", "resolve", "joinpath"):
            return True
    ident = expr.id.lower() if isinstance(expr, ast.Name) else (expr.attr.lower() if isinstance(expr, ast.Attribute) else "")
    return any(tok in ident for tok in PATH_HINT_TOKENS)


def is_path_div_binop(node: ast.BinOp) -> bool:
    """Restituisce True quando l'operatore / e usato come join di percorsi Path."""
    return isinstance(node.op, ast.Div) and (is_path_expr(node.left) or is_path_expr(node.right))


def _match_compare(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    return "ComparisonFlip" if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP_FLIPS else None

def _match_boolop(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    return "BoolOpFlip" if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)) else None

def _match_binop(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if not isinstance(node, ast.BinOp) or type(node.op) not in BINOP_FLIPS or is_path_div_binop(node):
        return None
    if _is_str_literal_expr(node.left) or _is_str_literal_expr(node.right):
        return None
    return "BinOpFlip"

def _match_augassign(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if not isinstance(node, ast.AugAssign) or type(node.op) not in AUGOP_FLIPS:
        return None
    return None if ((isinstance(node.op, ast.Add) and _is_str_literal_expr(node.value)) or (isinstance(node.op, ast.Div) and (is_path_expr(node.target) or is_path_expr(node.value)))) else "AugAssignFlip"

def _match_unary(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    return "UnaryNotDrop" if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and parent is not None else None

def _match_return(node: ast.AST, _parent: Optional[ast.AST]) -> Optional[str]:
    if not isinstance(node, ast.Return) or node.value is None:
        return None
    return ("BoolReturnFlip" if isinstance(node.value.value, bool) else (None if node.value.value is None else "ReturnNoneFlip")) if isinstance(node.value, ast.Constant) else "ReturnNoneFlip"

def _match_constant(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    return "BoundaryOffByOne" if is_boundary_context(node, parent) else None


_NODE_MATCH_TABLE: Dict[type[ast.AST], Callable[[ast.AST, Optional[ast.AST]], Optional[str]]] = {
    ast.Compare: _match_compare, ast.BoolOp: _match_boolop, ast.BinOp: _match_binop,
    ast.AugAssign: _match_augassign, ast.UnaryOp: _match_unary, ast.Return: _match_return, ast.Constant: _match_constant,
}


def match_operator_for_node(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    """Classifica il singolo nodo AST tramite tabella di lookup (CC <= 2)."""
    return matcher(node, parent) if (matcher := _NODE_MATCH_TABLE.get(type(node))) is not None else None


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
    return (replaced if (replaced := replace_unary_not_child(parent, node)) else None) if isinstance(node, ast.UnaryOp) else None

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
    "ComparisonFlip": _apply_comparison_flip, "BoolOpFlip": _apply_boolop_flip, "BinOpFlip": _apply_binop_flip,
    "AugAssignFlip": _apply_augassign_flip, "UnaryNotDrop": _apply_unary_not_drop, "BoolReturnFlip": _apply_bool_return_flip,
    "ReturnNoneFlip": _apply_return_none_flip, "BoundaryOffByOne": _apply_boundary_off_by_one,
}


def apply_node_mutation(node: ast.AST, op_name: str, parent: Optional[ast.AST] = None) -> str:
    """Applica in-place la mutazione tramite tabella di dispatch (CC <= 3, nesting <= 1)."""
    if (applier := _MUTATION_APPLY_TABLE.get(op_name)) is None:
        return ast.unparse(node)
    return override if (override := applier(node, parent)) else ast.unparse(node)


def _parse_ast_cached(code: str) -> Optional[ast.Module]:
    """Esegue il parsing AST sfruttando RepoSnapshotCache se disponibile."""
    if get_repo_snapshot_cache is not None:
        tree, syn_err = get_repo_snapshot_cache().parse_source_cached(code)
        return tree if (syn_err is None and isinstance(tree, ast.Module)) else None
    try:
        parsed = ast.parse(code)
    except SyntaxError:
        return None
    return parsed if isinstance(parsed, ast.Module) else None


def _unique_func_qname(stmt: ast.FunctionDef | ast.AsyncFunctionDef, prefix: str, seen: Set[str]) -> str:
    """Calcola la chiave qualificata univoca disambiguando @property/setter e omonimi."""
    base_qname, role = (f"{prefix}.{stmt.name}" if prefix else stmt.name), _decorator_role(stmt)
    qname = f"{base_qname}[{role}]" if role in ("setter", "deleter") else base_qname
    if qname in seen:
        if role and f"{base_qname}[{role}]" not in seen:
            qname = f"{base_qname}[{role}]"
        else:
            idx = 2
            while f"{qname}#{idx}" in seen:
                idx += 1
            qname = f"{qname}#{idx}"
    seen.add(qname)
    return qname


def _strip_docstring_stmts(body: Sequence[ast.stmt]) -> List[ast.stmt]:
    items = list(body)
    if items and isinstance(items[0], ast.Expr) and isinstance(items[0].value, ast.Constant) and isinstance(items[0].value.value, str):
        return items[1:]
    return items


def _iter_top_and_class_funcs(tree: ast.AST) -> List[Tuple[str, ast.AST]]:
    found, seen = [], set()

    def _visit(body: Sequence[ast.stmt], prefix: str) -> None:
        for stmt in body:
            if isinstance(stmt, ast.ClassDef):
                _visit(stmt.body, f"{prefix}.{stmt.name}" if prefix else stmt.name)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append((_unique_func_qname(stmt, prefix, seen), stmt))

    if isinstance(tree, ast.Module):
        _visit(tree.body, "")
    return found


def _calc_if_nesting(stmt: ast.If, depth: int) -> int:
    best, cur = depth + 1, stmt
    while cur is not None:
        best = max(best, _calc_block_nesting(cur.body, depth + 1))
        if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If):
            cur = cur.orelse[0]
            continue
        if cur.orelse:
            best = max(best, _calc_block_nesting(cur.orelse, depth + 1))
        break
    return best


def _calc_try_or_match_nesting(stmt: ast.stmt, depth: int) -> Optional[int]:
    sname = type(stmt).__name__
    if sname in ("Try", "TryStar"):
        subs = [getattr(stmt, "body", ()), *(h.body for h in getattr(stmt, "handlers", ())), getattr(stmt, "orelse", ()), getattr(stmt, "finalbody", ())]
        return max((_calc_block_nesting(b, depth + 1) for b in subs if b), default=depth + 1)
    if sname == "Match":
        return max((_calc_block_nesting(c.body, depth + 1) for c in getattr(stmt, "cases", ())), default=depth + 1)
    return None


def _calc_stmt_nesting(stmt: ast.stmt, depth: int) -> int:
    if isinstance(stmt, _IGNORED_SCOPES):
        return depth
    if isinstance(stmt, ast.If):
        return _calc_if_nesting(stmt, depth)
    if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
        best = _calc_block_nesting(stmt.body, depth + 1)
        return max(best, _calc_block_nesting(stmt.orelse, depth + 1)) if stmt.orelse else best
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return _calc_block_nesting(stmt.body, depth + 1)
    return special if (special := _calc_try_or_match_nesting(stmt, depth)) is not None else depth


def _calc_block_nesting(stmts: Sequence[ast.stmt], depth: int) -> int:
    return max((_calc_stmt_nesting(st, depth) for st in stmts), default=depth)


def _calc_cc_and_loc(fn_node: ast.AST) -> Tuple[int, int]:
    cc, loc, stack = 1, 0, list(reversed(_strip_docstring_stmts(getattr(fn_node, "body", []))))
    while stack:
        node = stack.pop()
        if isinstance(node, _IGNORED_SCOPES):
            continue
        if isinstance(node, ast.stmt):
            loc += 1
        if isinstance(node, _BRANCH_NODES) or type(node).__name__ == "match_case":
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
        stack.extend(reversed(list(ast.iter_child_nodes(node))))
    return cc, loc


def _rank_hotspot_nodes(tree: ast.AST) -> List[Tuple[str, ast.AST]]:
    ranked: List[Tuple[int, int, str, ast.AST]] = []
    for qname, fn_node in _iter_top_and_class_funcs(tree):
        cc, loc = _calc_cc_and_loc(fn_node)
        if cc < 4 and loc < 40:
            continue
        nest = _calc_block_nesting(_strip_docstring_stmts(getattr(fn_node, "body", [])), 0)
        ranked.append((-(cc * max(1, nest)), int(getattr(fn_node, "lineno", 1)), qname, fn_node))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(qname, fn_node) for _neg_s, _ln, qname, fn_node in ranked]


def select_hotspot_functions(post_code: str) -> List[str]:
    """Restituisce i nomi qualificati delle funzioni hotspot ordinate per priorita."""
    post_tree = _parse_ast_cached(post_code)
    return [qname for qname, _fn in _rank_hotspot_nodes(post_tree)] if post_tree is not None else []


def _fail_empty_report(target_file: str, min_kill_rate: float, elapsed: float, message: str, *, touched: Optional[List[str]] = None, mutants_count: int = 0) -> MutationGateReport:
    return MutationGateReport(
        status="FAIL", passed=False, baseline_passed=False, target_file=target_file, touched_functions=touched or [],
        mutants_total=mutants_count, mutants_killed=0, mutants_survived=mutants_count, mutants_timed_out=0, mutants_crashed=0,
        kill_rate=0.0, min_kill_rate=min_kill_rate, budget_exhausted=False, elapsed_sec=elapsed, outcomes=[], message=message,
    )


def _build_missing_target_report(ws_root: Path, rel_target: str, staged_requested: bool, min_kill_rate: float, t0: float) -> MutationGateReport:
    msg = f"Target staged source file not found in staging: {rel_target}" if staged_requested and (ws_root / rel_target).is_file() else f"Target source file not found: {rel_target}"
    return _fail_empty_report(rel_target, min_kill_rate, round(time.perf_counter() - t0, 4), msg)


def _build_syntax_error_report(rel_target: str, syntax_exc: SyntaxError, min_kill_rate: float, t0: float) -> MutationGateReport:
    lineno, detail = (getattr(syntax_exc, "lineno", None) or 1), (getattr(syntax_exc, "msg", None) or str(syntax_exc))
    return _fail_empty_report(rel_target, min_kill_rate, round(time.perf_counter() - t0, 4), f"Mutation gate FAIL: SyntaxError in {rel_target} L{lineno}: {detail}")


def _build_baseline_abort_report(rel_target: str, touched: List[str], mutants_count: int, min_kill_rate: float, elapsed: float) -> MutationGateReport:
    return _fail_empty_report(rel_target, min_kill_rate, elapsed, "Mutation gate aborted: baseline tests failed in ShadowSandbox.", touched=touched, mutants_count=mutants_count)


def _build_vacuous_pass_report(stg_dir: Path, rel_target: str, touched: List[str], min_kill_rate: float, elapsed: float, executable_diff: bool = False) -> MutationGateReport:
    if executable_diff:
        return MutationGateReport(
            status="UNMEASURED", passed=False, baseline_passed=True, target_file=rel_target, touched_functions=touched,
            mutants_total=0, mutants_killed=0, mutants_survived=0, mutants_timed_out=0, mutants_crashed=0,
            kill_rate=0.0, min_kill_rate=min_kill_rate, budget_exhausted=False, elapsed_sec=elapsed, outcomes=[],
            message=f"Mutation Gate UNMEASURED: 0 mutants generated on executable Python diff in {rel_target}.",
        )
    if not touched:
        vac_msg = "No touched functions in staged diff (not applicable; kill_rate=0.0)." if (stg_dir / rel_target).is_file() else "Target not modified in staging; baseline verified (not applicable; kill_rate=0.0)."
    else:
        vac_msg = "No mutable AST operators in touched functions (not applicable; kill_rate=0.0)."
    return MutationGateReport(
        status="PASS", passed=True, baseline_passed=True, target_file=rel_target, touched_functions=touched,
        mutants_total=0, mutants_killed=0, mutants_survived=0, mutants_timed_out=0, mutants_crashed=0,
        kill_rate=0.0, min_kill_rate=min_kill_rate, budget_exhausted=False, elapsed_sec=elapsed, outcomes=[], message=vac_msg,
    )


def _count_outcome_stats(outcomes: List[MutantOutcome]) -> Tuple[int, int, int, int]:
    killed_cnt = sum(1 for i in outcomes if i.killed)
    timed_out_cnt = sum(1 for i in outcomes if i.timed_out)
    crashed_cnt = sum(1 for i in outcomes if i.crashed)
    survived_cnt = sum(1 for i in outcomes if not i.killed and not i.timed_out and not i.crashed)
    return killed_cnt, timed_out_cnt, crashed_cnt, survived_cnt


def _build_final_gate_report(rel_target: str, touched: List[str], mutants: Sequence[object] | List[object], outcomes: List[MutantOutcome], budget_exhausted: bool, min_kill_rate: float, elapsed: float) -> MutationGateReport:
    killed_cnt, timed_out_cnt, crashed_cnt, survived_cnt = _count_outcome_stats(outcomes)
    total_run = len(outcomes)
    kill_rate = round(killed_cnt / total_run, 4) if total_run > 0 else 0.0
    gate_ok = (not budget_exhausted) and total_run == len(mutants) and total_run > 0 and kill_rate >= min_kill_rate
    if gate_ok:
        msg = f"Mutation Gate PASS: kill_rate={kill_rate:.1%} ({killed_cnt}/{total_run})."
    elif budget_exhausted or total_run < len(mutants):
        msg = f"Mutation Gate FAIL: budget exhausted ({total_run}/{len(mutants)} mutants run, kill_rate={kill_rate:.1%})."
    else:
        msg = f"Mutation Gate FAIL: kill_rate={kill_rate:.1%} < {min_kill_rate:.1%} ({killed_cnt}/{total_run}, timed_out={timed_out_cnt}, crashed={crashed_cnt})."
    return MutationGateReport(
        status="PASS" if gate_ok else "FAIL", passed=gate_ok, baseline_passed=True, target_file=rel_target, touched_functions=touched,
        mutants_total=total_run, mutants_killed=killed_cnt, mutants_survived=survived_cnt,
        mutants_timed_out=timed_out_cnt, mutants_crashed=crashed_cnt, kill_rate=kill_rate, min_kill_rate=min_kill_rate,
        budget_exhausted=budget_exhausted, elapsed_sec=elapsed, outcomes=outcomes, message=msg,
    )


def _strip_workspace_prefixes(raw: str, workspace_root: Path) -> str:
    cleaned = raw[2:] if raw.startswith("./") else raw
    ws_name = workspace_root.resolve().name
    prefixes = ([f"{ws_name}/"] if ws_name else []) + (["NK_Hub/"] if ws_name != "NK_Hub" else [])
    for prefix in prefixes:
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    idx, rel_parts, _lane = strip_staging_rel_parts(Path(cleaned.lstrip("/")).parts)
    if idx == 0:
        return "/".join(rel_parts)
    return (cleaned[len(".staging/"):] if cleaned.startswith(".staging/") else cleaned).lstrip("/")


def _check_ads_and_drive(raw_clean: str, orig: str) -> None:
    has_drive = os.name == "nt" and len(raw_clean) >= 2 and raw_clean[0].isalpha() and raw_clean[1] == ":"
    if ":" in (raw_clean[2:] if has_drive else raw_clean):
        raise ValueError(f"NTFS ADS or invalid colon in target path: {orig!r}")
    if has_drive and (len(raw_clean) < 3 or raw_clean[2] not in ("/", "\\")):
        raise ValueError(f"Drive-relative target path forbidden: {orig!r}")


def _validate_raw_target_path(target_rel_path: str) -> str:
    raw_clean = str(target_rel_path).strip()
    if not raw_clean or "\x00" in raw_clean:
        raise ValueError(f"Target path empty or contains null byte: {target_rel_path!r}")
    if raw_clean.startswith(("\\\\", "//")):
        raise ValueError(f"UNC target path forbidden: {target_rel_path!r}")
    _check_ads_and_drive(raw_clean, target_rel_path)
    slash = raw_clean.replace("\\", "/")
    if ".." in [seg for seg in slash.split("/") if seg] or ".." in Path(raw_clean).parts:
        raise ValueError(f"Path traversal '..' forbidden: {target_rel_path!r}")
    return slash


def _ensure_confined_stripped_path(workspace_root: Path, ws_res: Path, rel_raw: str, target_rel_path: str) -> str:
    stripped = _strip_workspace_prefixes(rel_raw, workspace_root)
    if not stripped or stripped == ".staging":
        raise ValueError(f"Invalid normalized target path: {target_rel_path!r}")
    norm_res = (ws_res / stripped).resolve()
    if norm_res == ws_res or not norm_res.is_relative_to(ws_res):
        raise ValueError(f"Normalized target escapes workspace root: {target_rel_path!r}")
    return stripped


def _normalize_target_rel_path(workspace_root: Path, target_rel_path: str) -> str:
    slash, ws_res = _validate_raw_target_path(target_rel_path), workspace_root.resolve()
    cand = Path(slash)
    cand_res = cand.resolve() if cand.is_absolute() else (ws_res / cand).resolve()
    if cand_res == ws_res or not cand_res.is_relative_to(ws_res):
        raise ValueError(f"Target path escapes workspace root: {target_rel_path!r}")
    return _ensure_confined_stripped_path(workspace_root, ws_res, cand_res.relative_to(ws_res).as_posix() if cand.is_absolute() else slash, target_rel_path)


def _normalize_explicit_staged_abs(ws_root: Path, stg_dir: Path, cand: Path) -> Tuple[bool, Optional[str]]:
    res_cand = cand.resolve()
    if res_cand.is_relative_to(stg_dir.resolve()):
        return True, None
    try:
        return False, res_cand.relative_to(ws_root.resolve()).as_posix()
    except ValueError:
        return (".staging" in cand.parts), None


def _is_explicit_staged_target(ws_root: Path, stg_dir: Path, target_rel_path: str) -> bool:
    raw = str(target_rel_path).replace("\\", "/").strip()
    raw = raw[2:] if raw.startswith("./") else raw
    cand = Path(raw)
    if cand.is_absolute():
        matched, norm_rel = _normalize_explicit_staged_abs(ws_root, stg_dir, cand)
        if norm_rel is None:
            return matched
        raw = norm_rel
    idx, rel_parts, _lane = strip_staging_rel_parts(Path(raw).parts)
    if idx >= 0 and rel_parts:
        return True
    ws_name = ws_root.resolve().name
    staged_prefixes = [".staging/", "NK_Hub/.staging/"] + ([f"{ws_name}/.staging/"] if ws_name else [])
    return any(raw.startswith(pref) for pref in staged_prefixes) or f".staging/{LANE_CONTAINER_DIRNAME}/" in raw


def _read_text_via_cache(file_path: Path) -> str:
    return get_repo_snapshot_cache().get_text(file_path) if get_repo_snapshot_cache is not None else file_path.read_text(encoding="utf-8-sig", errors="replace")


def _read_optional_text(file_path: Path) -> Optional[str]:
    return _read_text_via_cache(file_path) if file_path.is_file() else None


def _check_source_syntax(post_code: str) -> Optional[SyntaxError]:
    if get_repo_snapshot_cache is not None:
        return get_repo_snapshot_cache().parse_source_cached(post_code)[1]
    try:
        ast.parse(post_code)
        return None
    except SyntaxError as exc:
        return exc


def _load_pre_and_post_source(
    ws_root: Path, stg_dir: Path, rel_target: str, require_staged: bool = False, *, overlay_staging: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    pre_code = _read_optional_text(ws_root / rel_target)
    if not overlay_staging and not require_staged:
        return pre_code, pre_code
    post_code = _read_optional_text(stg_dir / rel_target)
    return pre_code, (pre_code if (post_code is None and not require_staged) else post_code)


def _prepare_target_source(
    ws_root: Path, stg_dir: Path, target_rel_path: str, min_kill_rate: float, t0: float,
    *, require_staged: bool = False, overlay_staging: bool = True,
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[MutationGateReport]]:
    try:
        rel_target = _normalize_target_rel_path(ws_root, target_rel_path)
    except ValueError as exc:
        return None, None, None, _fail_empty_report(str(target_rel_path), min_kill_rate, round(time.perf_counter() - t0, 4), f"Invalid target path: {exc}")
    staged_req = bool(require_staged) or _is_explicit_staged_target(ws_root, stg_dir, target_rel_path)
    pre_code, post_code = _load_pre_and_post_source(ws_root, stg_dir, rel_target, require_staged=staged_req, overlay_staging=overlay_staging)
    if post_code is None:
        return None, None, None, _build_missing_target_report(ws_root, rel_target, staged_req, min_kill_rate, t0)
    if (syn_err := _check_source_syntax(post_code)) is not None:
        return None, None, None, _build_syntax_error_report(rel_target, syn_err, min_kill_rate, t0)
    return rel_target, pre_code, post_code, None


def _run_sandbox_pytest_cmd(sandbox_dir: Path, test_targets: Sequence[str], basetemp_dir: Path, timeout_sec: float, flags: Sequence[str]) -> Tuple[int, float]:
    targets = [str(t).strip() for t in test_targets if str(t).strip()]
    hooks_iso, sys_tmp = basetemp_dir / "nk_hooks_iso", basetemp_dir / "sys_tmp"
    pytest_bt = sys_tmp / "pytest_bt"
    cmd = [sys.executable, "-B", "-m", "pytest", *targets, *flags, "--no-header", "-p", "no:cacheprovider", f"--basetemp={pytest_bt.as_posix()}"]
    if not (sandbox_dir / "tests" / "evals").is_dir() and any(t.replace("\\", "/").endswith("test_g6_integration.py") for t in targets):
        cmd.extend(["-k", "not test_skill_evals_golden_set_and_contracts"])
    hooks_iso.mkdir(parents=True, exist_ok=True)
    sys_tmp.mkdir(parents=True, exist_ok=True)
    env = _build_sanitized_sandbox_env({"PYTHONPATH": str(sandbox_dir), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "NK_HOOKS_TEMP_DIR": str(hooks_iso), "TEMP": str(sys_tmp), "TMP": str(sys_tmp), "TMPDIR": str(sys_tmp)})
    t0 = time.perf_counter()
    rc, _, _ = safe_subprocess_run(cmd=cmd, cwd=str(sandbox_dir), timeout=timeout_sec, env=env, replace_env=True)
    return rc, round(time.perf_counter() - t0, 4)


def _run_pytest_fail_fast(sandbox_dir: Path, test_targets: Sequence[str], basetemp_dir: Path, timeout_sec: float) -> Tuple[int, float]:
    return _run_sandbox_pytest_cmd(sandbox_dir, test_targets, basetemp_dir, timeout_sec, ("-x", "-q"))


from _internal.builder_mutation_gate.audit_mode import (  # noqa: E402
    MutantSpec, SharedBaseNVMeWorkerPool, find_touched_functions, generate_audit_mutants,
    generate_differential_mutants, run_full_module_audit, run_multi_module_audit,
)
from _internal.builder_mutation_gate.value_matrix import (  # noqa: E402
    _has_pkg_submod_ref, _has_stem_ref, _pick_direct_pool,
    merge_diff_aware_candidates, order_diff_aware_tests, run_mutation_gate, select_diff_aware_tests,
)

__all__ = [
    "MutantOutcome", "MutantSpec", "MutationGateReport", "SharedBaseNVMeWorkerPool",
    "find_touched_functions", "generate_audit_mutants", "generate_differential_mutants",
    "merge_diff_aware_candidates", "order_diff_aware_tests", "run_full_module_audit",
    "run_multi_module_audit", "run_mutation_gate", "select_diff_aware_tests", "select_hotspot_functions",
]
