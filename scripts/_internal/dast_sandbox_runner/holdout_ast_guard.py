# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib AST anti-weakening guard for sandbox-overwritten test files.
"""Guardia AST anti-indebolimento per file di test sovrascritti in sandbox (pure stdlib)."""

from __future__ import annotations

import ast
from collections import Counter
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_WAIVER_RE = re.compile(r"#\s*nk-assert-reduction:\s*(ADR-\d+)")
_ADR_HEAD_RE = re.compile(r"^\s*##\s+(ADR-\d+)\s*:")
_ADR_ACCEPTED_RE = re.compile(r"^\s*-\s*status:\s*ACCEPTED\b")
_SKIP_MARKERS = frozenset(
    (
        "pytest.mark.skip",
        "pytest.mark.skipif",
        "pytest.mark.xfail",
        "mark.skip",
        "mark.skipif",
        "mark.xfail",
    )
)
_SKIP_CALLS = frozenset(("pytest.skip", "pytest.xfail"))
_PARAMETRIZE_MARKERS = frozenset(("pytest.mark.parametrize", "mark.parametrize"))
_FIXTURE_MARKERS = frozenset(("pytest.fixture", "fixture"))
_SWALLOW_EXC_NAMES = frozenset(("AssertionError", "Exception", "BaseException"))
_SAFE_ISINSTANCE_TYPES: Dict[str, type] = {
    "int": int,
    "str": str,
    "float": float,
    "bool": bool,
    "bytes": bytes,
    "list": list,
    "tuple": tuple,
    "dict": dict,
    "set": set,
    "object": object,
}
_BINOPS: Dict[type, Any] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
}
_DIVMOD_OPS: Dict[type, Any] = {ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b}
_CMP_OPS: Tuple[Tuple[type, Any], ...] = (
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


def _attr_chain(node: ast.AST) -> str:
    parts: List[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _build_pytest_alias_map(tree: ast.Module) -> Dict[str, str]:
    aliases: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "pytest" or alias.name.startswith("pytest."):
                    aliases[alias.asname or alias.name.split(".", 1)[0]] = (
                        alias.name if alias.asname else alias.name.split(".", 1)[0]
                    )
        elif (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module in ("pytest", "pytest.mark")
        ):
            for alias in node.names:
                if alias.name != "*":
                    aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


def _resolve_aliased_chain(node: ast.AST, aliases: Dict[str, str]) -> str:
    chain = _attr_chain(node)
    if not chain:
        return ""
    head, *rest = chain.split(".")
    if head in aliases:
        return ".".join([aliases[head], *rest]) if rest else aliases[head]
    return chain


def _eval_const_node(node: ast.AST) -> Tuple[bool, Any]:
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, ast.UnaryOp):
        return _eval_const_unary(node)
    if isinstance(node, ast.BinOp):
        return _eval_const_binop(node)
    if isinstance(node, ast.Compare):
        return _eval_const_compare(node)
    if isinstance(node, ast.BoolOp):
        vals = [_eval_const_node(v) for v in node.values]
        if not all(ok for ok, _ in vals):
            return False, None
        return (
            (True, all(bool(v) for _, v in vals))
            if isinstance(node.op, ast.And)
            else (True, any(bool(v) for _, v in vals))
        )
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return _eval_const_seq_or_set(node)
    if isinstance(node, ast.Dict):
        return _eval_const_dict(node)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "len"
        and len(node.args) == 1
        and not node.keywords
    ):
        ok, val = _eval_const_node(node.args[0])
        if ok and isinstance(val, (str, bytes, tuple, list, dict, set)):
            return True, len(val)
    return False, None


def _eval_const_unary(node: ast.UnaryOp) -> Tuple[bool, Any]:
    ok, val = _eval_const_node(node.operand)
    if not ok:
        return False, None
    if isinstance(node.op, ast.Not):
        return True, not bool(val)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return (
            (True, -val)
            if isinstance(node.op, ast.USub)
            else ((True, +val) if isinstance(node.op, ast.UAdd) else (False, None))
        )
    return False, None


def _eval_const_seq_or_set(node: ast.Tuple | ast.List | ast.Set) -> Tuple[bool, Any]:
    items = [_eval_const_node(e) for e in node.elts]
    if not all(ok for ok, _ in items):
        return False, None
    vals = [v for _, v in items]
    if isinstance(node, ast.Tuple):
        return True, tuple(vals)
    if isinstance(node, ast.List):
        return True, vals
    try:
        return True, set(vals)
    except TypeError:
        return False, None


def _eval_const_dict(node: ast.Dict) -> Tuple[bool, Any]:
    if any(k is None for k in node.keys):
        return False, None
    ks = [_eval_const_node(k) for k in node.keys if k is not None]
    vs = [_eval_const_node(v) for v in node.values]
    if not (all(ok for ok, _ in ks) and all(ok for ok, _ in vs)):
        return False, None
    try:
        return True, dict(zip((k for _, k in ks), (v for _, v in vs)))
    except TypeError:
        return False, None


def _eval_const_binop(node: ast.BinOp) -> Tuple[bool, Any]:
    ok_l, lv = _eval_const_node(node.left)
    ok_r, rv = _eval_const_node(node.right)
    if not (ok_l and ok_r):
        return False, None
    op_t = type(node.op)
    try:
        if op_t in _BINOPS:
            return True, _BINOPS[op_t](lv, rv)
        if op_t in _DIVMOD_OPS and rv != 0:
            return True, _DIVMOD_OPS[op_t](lv, rv)
    except TypeError:
        return False, None
    return False, None


def _eval_const_compare(node: ast.Compare) -> Tuple[bool, Any]:
    ok_l, cur_l = _eval_const_node(node.left)
    if not ok_l:
        return False, None
    matched = True
    for op, comp in zip(node.ops, node.comparators):
        ok_r, cur_r = _eval_const_node(comp)
        fn = next((f for cls, f in _CMP_OPS if isinstance(op, cls)), None)
        if not ok_r or fn is None:
            return False, None
        try:
            if not bool(fn(cur_l, cur_r)):
                matched = False
        except TypeError:
            return False, None
        cur_l = cur_r
    return True, matched


def _resolve_safe_type_arg(node: ast.AST) -> Any:
    if isinstance(node, ast.Name):
        return _SAFE_ISINSTANCE_TYPES.get(node.id)
    if isinstance(node, ast.Tuple):
        parts = [_resolve_safe_type_arg(e) for e in node.elts]
        return tuple(parts) if parts and all(p is not None for p in parts) else None
    return None


def _is_const_truthy_expr(node: ast.AST) -> bool:
    ok_c, cval = _eval_const_node(node)
    if ok_c:
        return bool(cval)
    if isinstance(node, ast.BoolOp):
        fn = any if isinstance(node.op, ast.Or) else all
        return fn(_is_const_truthy_expr(v) for v in node.values)
    if isinstance(node, ast.IfExp):
        return _is_const_truthy_expr(node.body) and _is_const_truthy_expr(node.orelse)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        if node.func.id == "bool" and len(node.args) == 1:
            return _is_const_truthy_expr(node.args[0])
        if node.func.id == "isinstance" and len(node.args) == 2:
            ok_a, val_a = _eval_const_node(node.args[0])
            tp = _resolve_safe_type_arg(node.args[1])
            return bool(ok_a and tp is not None and isinstance(val_a, tp))
    return False


def _is_tautological_assert(stmt: ast.Assert) -> bool:
    if _is_const_truthy_expr(stmt.test):
        return True
    test = stmt.test
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
        if isinstance(test.ops[0], (ast.Eq, ast.Is, ast.LtE, ast.GtE)):
            return ast.dump(test.left, include_attributes=False) == ast.dump(
                test.comparators[0], include_attributes=False
            )
    return False


def _is_empty_const_seq(node: ast.expr) -> bool:
    ok, val = _eval_const_node(node)
    if ok and isinstance(val, (tuple, list, str, bytes, set, dict)):
        return len(val) == 0
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        if node.func.id in ("set", "list", "tuple", "dict") and not node.args:
            return True
        if node.func.id == "range":
            if len(node.args) == 1:
                ok_n, nv = _eval_const_node(node.args[0])
                return ok_n and isinstance(nv, int) and not isinstance(nv, bool) and nv <= 0
            if len(node.args) == 2:
                ok_a, av = _eval_const_node(node.args[0])
                ok_b, bv = _eval_const_node(node.args[1])
                return (
                    ok_a
                    and ok_b
                    and isinstance(av, int)
                    and isinstance(bv, int)
                    and not isinstance(av, bool)
                    and not isinstance(bv, bool)
                    and av >= bv
                )
    return False


def _is_noop_stmt(stmt: ast.stmt) -> bool:
    if isinstance(stmt, (ast.Pass, ast.Return)):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
        return stmt.value.value is Ellipsis or isinstance(stmt.value.value, str)
    return False


def _exc_type_swallows(node: Optional[ast.expr]) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Name):
        return node.id in _SWALLOW_EXC_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in _SWALLOW_EXC_NAMES
    if isinstance(node, ast.Tuple):
        return any(_exc_type_swallows(el) for el in node.elts)
    return False


def _extract_accepted_adrs(decisions_text: str) -> Set[str]:
    accepted: Set[str] = set()
    cur_adr: Optional[str] = None
    for line in decisions_text.splitlines():
        if line.lstrip().startswith("## "):
            m = _ADR_HEAD_RE.match(line)
            cur_adr = m.group(1) if m else None
        elif cur_adr is not None and _ADR_ACCEPTED_RE.match(line):
            accepted.add(cur_adr)
            cur_adr = None
    return accepted


def _has_verified_fn_waiver(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    sb_lines: Sequence[str],
    accepted_adrs: Optional[Set[str]],
) -> bool:
    top_line = min((d.lineno for d in fn_node.decorator_list), default=fn_node.lineno)
    end_line = getattr(fn_node, "end_lineno", fn_node.lineno) or fn_node.lineno
    cand_lines: List[str] = []
    for idx in range(top_line - 2, max(-1, top_line - 4), -1):
        ln = sb_lines[idx]
        if ln.strip() and not ln.lstrip().startswith("#"):
            break
        cand_lines.append(ln)
    cand_lines.extend(sb_lines[max(0, top_line - 1) : end_line])
    found = [m.group(1) for ln in cand_lines for m in _WAIVER_RE.finditer(ln)]
    if not found or accepted_adrs is None:
        return False
    return any(adr in accepted_adrs for adr in found)


def _collect_test_functions(
    tree: ast.Module,
) -> Dict[str, Tuple[ast.FunctionDef | ast.AsyncFunctionDef, List[ast.expr]]]:
    found: Dict[str, Tuple[ast.FunctionDef | ast.AsyncFunctionDef, List[ast.expr]]] = {}
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name.startswith(
            "test_"
        ):
            found[stmt.name] = (stmt, [])
        elif isinstance(stmt, ast.ClassDef):
            for item in stmt.body:
                if isinstance(
                    item, (ast.FunctionDef, ast.AsyncFunctionDef)
                ) and item.name.startswith("test_"):
                    found[f"{stmt.name}.{item.name}"] = (item, list(stmt.decorator_list))
    return found


def _has_fixture_decorator(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef, aliases: Dict[str, str]
) -> bool:
    for dec in fn_node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if _resolve_aliased_chain(target, aliases) in _FIXTURE_MARKERS:
            return True
    return False


def _collect_helper_and_fixture_functions(
    tree: ast.Module,
    aliases: Dict[str, str],
) -> Dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    found: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and not stmt.name.startswith(
            "test_"
        ):
            if stmt.name.startswith("_") or _has_fixture_decorator(stmt, aliases):
                found[stmt.name] = stmt
    return found


def _is_empty_parametrize_call(node: ast.AST, aliases: Dict[str, str]) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if _resolve_aliased_chain(node.func, aliases) not in _PARAMETRIZE_MARKERS:
        return False
    argvals = next((kw.value for kw in node.keywords if kw.arg == "argvalues"), None)
    if argvals is None and len(node.args) >= 2:
        argvals = node.args[1]
    return argvals is not None and _is_empty_const_seq(argvals)


def _count_skip_xfail_markers(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    cls_decs: List[ast.expr],
    aliases: Dict[str, str],
) -> Counter[str]:
    counts: Counter[str] = Counter()
    for dec in (*cls_decs, *fn_node.decorator_list):
        if _is_empty_parametrize_call(dec, aliases):
            counts["decorator:empty_parametrize"] += 1
            continue
        target = dec.func if isinstance(dec, ast.Call) else dec
        chain = _resolve_aliased_chain(target, aliases)
        if chain in _SKIP_MARKERS:
            counts[f"decorator:{chain}"] += 1
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Call):
            chain = _resolve_aliased_chain(node.func, aliases)
            if chain in _SKIP_CALLS:
                counts[f"call:{chain}"] += 1
    return counts


def _collect_module_pytestmark_markers(tree: ast.Module, aliases: Dict[str, str]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for stmt in tree.body:
        val: Optional[ast.expr] = None
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets
        ):
            val = stmt.value
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "pytestmark"
        ):
            val = stmt.value
        if val is None:
            continue
        items = val.elts if isinstance(val, (ast.List, ast.Tuple, ast.Set)) else [val]
        for item in items:
            if _is_empty_parametrize_call(item, aliases):
                counts["pytestmark:empty_parametrize"] += 1
            else:
                chain = _resolve_aliased_chain(
                    item.func if isinstance(item, ast.Call) else item, aliases
                )
                if chain in _SKIP_MARKERS:
                    counts[f"pytestmark:{chain}"] += 1
    return counts


def _walk_stmt_block(
    stmts: Sequence[ast.stmt],
    default_line: int,
    swallow_asserts: bool,
    state: List[Any],
) -> bool:
    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, ast.Return):
            return True
        if isinstance(stmt, (ast.Raise, ast.Break, ast.Continue)):
            state[2] += 1
            return True
        if _walk_compound_stmt(stmt, default_line, swallow_asserts, state):
            return True
    return False


def _walk_if_stmt(stmt: ast.If, default_line: int, swallow_asserts: bool, state: List[Any]) -> bool:
    ok, val = _eval_const_node(stmt.test)
    if ok:
        branch = stmt.body if bool(val) else stmt.orelse
        return _walk_stmt_block(branch, default_line, swallow_asserts, state)
    t_b = _walk_stmt_block(stmt.body, default_line, swallow_asserts, state)
    t_e = (
        _walk_stmt_block(stmt.orelse, default_line, swallow_asserts, state)
        if stmt.orelse
        else False
    )
    return t_b and t_e


def _walk_loop_stmt(
    stmt: ast.For | ast.AsyncFor | ast.While,
    default_line: int,
    swallow_asserts: bool,
    state: List[Any],
) -> bool:
    if isinstance(stmt, ast.While):
        ok, val = _eval_const_node(stmt.test)
        run_body = not (ok and not bool(val))
    else:
        run_body = not _is_empty_const_seq(stmt.iter)
    if run_body:
        _walk_stmt_block(stmt.body, default_line, swallow_asserts, state)
    _walk_stmt_block(stmt.orelse, default_line, swallow_asserts, state)
    return False


def _walk_try_or_match_stmt(
    stmt: ast.stmt, default_line: int, swallow_asserts: bool, state: List[Any]
) -> bool:
    if hasattr(ast, "Match") and isinstance(stmt, ast.Match):
        for case in stmt.cases:
            _walk_stmt_block(case.body, default_line, swallow_asserts, state)
        return False
    handlers = stmt.handlers  # type: ignore[attr-defined]
    swallows = any(_exc_type_swallows(h.type) for h in handlers)
    _walk_stmt_block(stmt.body, default_line, swallow_asserts or swallows, state)  # type: ignore[attr-defined]
    for handler in handlers:
        _walk_stmt_block(handler.body, default_line, swallow_asserts, state)
    _walk_stmt_block(stmt.orelse, default_line, swallow_asserts, state)  # type: ignore[attr-defined]
    _walk_stmt_block(stmt.finalbody, default_line, swallow_asserts, state)  # type: ignore[attr-defined]
    return False


def _is_try_or_match_stmt(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Try):
        return True
    if hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar):
        return True
    return hasattr(ast, "Match") and isinstance(stmt, ast.Match)


def _walk_compound_stmt(
    stmt: ast.stmt, default_line: int, swallow_asserts: bool, state: List[Any]
) -> bool:
    if isinstance(stmt, ast.If):
        return _walk_if_stmt(stmt, default_line, swallow_asserts, state)
    if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
        return _walk_loop_stmt(stmt, default_line, swallow_asserts, state)
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return _walk_stmt_block(stmt.body, default_line, swallow_asserts, state)
    if _is_try_or_match_stmt(stmt):
        return _walk_try_or_match_stmt(stmt, default_line, swallow_asserts, state)
    if isinstance(stmt, ast.Assert):
        if not swallow_asserts:
            state[0] += 1
            state[2] += 1
            if _is_tautological_assert(stmt):
                state[1].append(getattr(stmt, "lineno", default_line))
        return False
    if not _is_noop_stmt(stmt):
        state[2] += 1
    return False


def _count_asserts_and_tautologies(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> Tuple[int, List[int], int]:
    state: List[Any] = [0, [], 0]
    _walk_stmt_block(fn_node.body, fn_node.lineno, False, state)
    return int(state[0]), sorted(state[1]), int(state[2])


def _parse_pair_or_error(
    prod_code: str, sb_code: str, rel_path: str
) -> Tuple[Optional[ast.Module], Optional[ast.Module], List[str]]:
    try:
        prod_tree = ast.parse(prod_code)
    except SyntaxError as exc:
        return (
            None,
            None,
            [f"holdout_ast_syntax_error_prod:{rel_path}:L{exc.lineno or 1}:{exc.msg}"],
        )
    try:
        sb_tree = ast.parse(sb_code)
    except SyntaxError as exc:
        return None, None, [f"holdout_ast_syntax_error_sb:{rel_path}:L{exc.lineno or 1}:{exc.msg}"]
    return prod_tree, sb_tree, []


def _check_helper_weakening(
    prod_tree: ast.Module,
    sb_tree: ast.Module,
    prod_aliases: Dict[str, str],
    sb_aliases: Dict[str, str],
    sb_lines: Sequence[str],
    accepted_adrs: Optional[Set[str]],
    rel_path: str,
    violations: List[str],
) -> None:
    prod_helpers = _collect_helper_and_fixture_functions(prod_tree, prod_aliases)
    sb_helpers = _collect_helper_and_fixture_functions(sb_tree, sb_aliases)
    for name, prod_fn in sorted(prod_helpers.items()):
        prod_asserts, _, _ = _count_asserts_and_tautologies(prod_fn)
        if prod_asserts <= 0:
            continue
        sb_fn = sb_helpers.get(name)
        if sb_fn is None:
            violations.append(f"holdout_ast_helper_weakened:{rel_path}:{name}")
            continue
        sb_asserts, sb_taut, sb_non_noop = _count_asserts_and_tautologies(sb_fn)
        sb_eff = sb_asserts - len(sb_taut)
        fn_waiver = _has_verified_fn_waiver(sb_fn, sb_lines, accepted_adrs)
        if sb_non_noop == 0 or (sb_eff < prod_asserts and (not fn_waiver or sb_eff < 1)):
            violations.append(f"holdout_ast_helper_weakened:{rel_path}:{name}")


def _check_module_pytestmark_weakening(
    prod_tree: ast.Module,
    sb_tree: ast.Module,
    prod_aliases: Dict[str, str],
    sb_aliases: Dict[str, str],
    rel_path: str,
) -> List[str]:
    prod_pm = _collect_module_pytestmark_markers(prod_tree, prod_aliases)
    sb_pm = _collect_module_pytestmark_markers(sb_tree, sb_aliases)
    return [
        f"holdout_ast_skip_or_xfail_added:{rel_path}:<module>:{marker}"
        for marker, sb_cnt in sorted(sb_pm.items())
        if sb_cnt > prod_pm.get(marker, 0)
    ]


def _check_deleted_pinned_tests(
    prod_tests: Dict[str, Any], sb_tests: Dict[str, Any], rel_path: str
) -> List[str]:
    norm_rel = rel_path.replace("\\", "/").lower()
    is_pinned = (
        ("holdout" in norm_rel) or ("evals/" in norm_rel) or norm_rel.endswith("test_g0_p0_fast.py")
    )
    if not is_pinned:
        return []
    return [
        f"holdout_ast_deleted_test:{rel_path}:{key}"
        for key in sorted(prod_tests)
        if key not in sb_tests
    ]


def _check_test_markers_weakening(
    prod_entry: Any,
    sb_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    sb_cls_decs: Sequence[ast.expr],
    prod_aliases: Dict[str, str],
    sb_aliases: Dict[str, str],
    target_label: str,
) -> List[str]:
    prod_markers = (
        _count_skip_xfail_markers(*prod_entry, prod_aliases)
        if prod_entry is not None
        else Counter()
    )
    sb_markers = _count_skip_xfail_markers(sb_fn, sb_cls_decs, sb_aliases)
    return [
        f"holdout_ast_skip_or_xfail_added:{target_label}:{marker}"
        for marker, sb_cnt in sorted(sb_markers.items())
        if sb_cnt > prod_markers.get(marker, 0)
    ]


def compare_test_file_anti_weakening(
    prod_code: str,
    sb_code: str,
    rel_path: str,
    *,
    decisions_text: Optional[str] = None,
) -> List[str]:
    """
    Verifica che una modifica di test in sandbox non indebolisca, svuoti o salti i test originali.
    """
    prod_tree, sb_tree, parse_errs = _parse_pair_or_error(prod_code, sb_code, rel_path)
    if prod_tree is None or sb_tree is None:
        return parse_errs

    prod_aliases, sb_aliases = _build_pytest_alias_map(prod_tree), _build_pytest_alias_map(sb_tree)
    prod_tests, sb_tests = _collect_test_functions(prod_tree), _collect_test_functions(sb_tree)
    sb_lines = sb_code.splitlines()
    accepted_adrs = _extract_accepted_adrs(decisions_text) if decisions_text is not None else None
    violations: List[str] = []

    violations.extend(
        _check_module_pytestmark_weakening(prod_tree, sb_tree, prod_aliases, sb_aliases, rel_path)
    )
    violations.extend(_check_deleted_pinned_tests(prod_tests, sb_tests, rel_path))

    for key, (sb_fn, sb_cls_decs) in sorted(sb_tests.items()):
        sb_asserts, taut_lines, sb_non_noop = _count_asserts_and_tautologies(sb_fn)
        if sb_non_noop == 0:
            violations.append(f"holdout_ast_empty_test_body:{rel_path}:{key}")
        for ln in taut_lines:
            violations.append(f"holdout_ast_tautological_assert:{rel_path}:{key}:L{ln}")

        prod_entry = prod_tests.get(key)
        violations.extend(
            _check_test_markers_weakening(
                prod_entry, sb_fn, sb_cls_decs, prod_aliases, sb_aliases, f"{rel_path}:{key}"
            )
        )

        if prod_entry is not None:
            prod_asserts, _, _ = _count_asserts_and_tautologies(prod_entry[0])
            sb_eff = sb_asserts - len(taut_lines)
            fn_waiver = _has_verified_fn_waiver(sb_fn, sb_lines, accepted_adrs)
            if sb_asserts < prod_asserts and (not fn_waiver or sb_eff < 1):
                violations.append(
                    f"holdout_ast_assert_reduction:{rel_path}:{key}:{prod_asserts}->{sb_asserts}"
                )

    _check_helper_weakening(
        prod_tree, sb_tree, prod_aliases, sb_aliases, sb_lines, accepted_adrs, rel_path, violations
    )
    return violations


__all__ = [
    "compare_test_file_anti_weakening",
]
