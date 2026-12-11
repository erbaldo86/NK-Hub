# -*- coding: utf-8 -*-
"""Regole pure AST per test tautologici, Anti-Megatest Grid-7, nesting e host-coupling."""

from __future__ import annotations

import ast
from collections import Counter, deque
import re
from typing import Any, Deque, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field

_NESTED_SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

MAX_TEST_CONTROL_CC = 5
MAX_TEST_NESTING = 2
MAX_TEST_EFF_LOC = 60
MAX_TEST_UNPACKED_ASSERTS = 15
MAX_TEST_HELPER_COMB_LOC = 80
MAX_TEST_HELPER_COMB_ASSERTS = 18
MAX_L1_PROD_FANOUT = 3
MAX_PARAMETRIZE_CASES = 8
MAX_TEST_MONKEYPATCH_SETATTR = 10

HelperInfo = Tuple[int, int, Set[str], Set[str]]

_CANONICAL_GRID_FILE_RE = re.compile(r"^test_g[0-6](?:_p0)?_(?:fast|integration|stress)\.py$")
_CONTROL_BRANCH_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)
_FORBIDDEN_CALL_ATTRS = frozenset({"subTest", "skip", "skipTest", "xfail", "importorskip", "skipif"})
_SPEC_REQUIRED_MOCK_CALLS = frozenset({"Mock", "MagicMock", "AsyncMock", "patch"})
_SPEC_KW_ARGS = frozenset({"spec", "spec_set", "autospec"})
_BUDGET_HELPER_PREFIXES = ("_assert_", "_check_", "_probe_")
_HOST_COUPLE_TOKENS = (".gemini/antigravity", "antigravity/brain")
_HOST_COUPLE_EXEMPT_SEGS = ("/nk_hook_gate/", "/nk_session_handoff/", "/nk_transcript_tools/", "/tests/", "/host_adapter.py", "/quality_diff_rules.py")


class QualityDiffViolation(BaseModel):
    """Singola violazione del ratchet qualitativo differenziale o del gate frontend."""

    model_config = ConfigDict(strict=True, frozen=True)

    rule_id: str = Field(description="Identificativo canonico della regola")
    file_path: str = Field(description="Percorso del file interessato")
    symbol_name: Optional[str] = Field(default=None, description="Nome qualificato della funzione")
    line_number: Optional[int] = Field(default=None, description="Riga 1-indexed")
    severity: str = Field(default="MEDIUM", description="HIGH, MEDIUM o LOW")
    message: str = Field(description="Diagnosi della violazione")


_PURE_BINOPS: Dict[type, Any] = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b}
_PURE_DIV_MOD_OPS: Dict[type, Any] = {ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b}
_PURE_CMP_OPS: Tuple[Tuple[type, Any], ...] = (
    (ast.Eq, lambda a, b: a == b), (ast.NotEq, lambda a, b: a != b),
    (ast.Lt, lambda a, b: a < b), (ast.LtE, lambda a, b: a <= b),
    (ast.Gt, lambda a, b: a > b), (ast.GtE, lambda a, b: a >= b),
    (ast.Is, lambda a, b: a is b), (ast.IsNot, lambda a, b: a is not b),
    (ast.In, lambda a, b: a in b), (ast.NotIn, lambda a, b: a not in b),
)


def _eval_pure_const_binop(node: ast.BinOp) -> Tuple[bool, Any]:
    ok_l, lval = _eval_pure_const_node(node.left)
    ok_r, rval = _eval_pure_const_node(node.right)
    if not (ok_l and ok_r):
        return False, None
    op_type = type(node.op)
    try:
        if op_type in _PURE_BINOPS:
            return True, _PURE_BINOPS[op_type](lval, rval)
        if op_type in _PURE_DIV_MOD_OPS and rval != 0:
            return True, _PURE_DIV_MOD_OPS[op_type](lval, rval)
    except TypeError:
        return False, None
    return False, None


def _eval_pure_const_compare(node: ast.Compare) -> Tuple[bool, Any]:
    ok_l, cur_l = _eval_pure_const_node(node.left)
    if not ok_l:
        return False, None
    all_matched = True
    for op, comp in zip(node.ops, node.comparators):
        ok_r, cur_r = _eval_pure_const_node(comp)
        if not ok_r or (fn := next((f for cls, f in _PURE_CMP_OPS if isinstance(op, cls)), None)) is None:
            return False, None
        try:
            if not bool(fn(cur_l, cur_r)):
                all_matched = False
        except TypeError:
            return False, None
        cur_l = cur_r
    return True, all_matched


def _eval_pure_const_unary(node: ast.UnaryOp) -> Tuple[bool, Any]:
    ok_o, oval = _eval_pure_const_node(node.operand)
    if not ok_o:
        return False, None
    if isinstance(node.op, ast.Not):
        return True, not bool(oval)
    if isinstance(oval, (int, float)) and not isinstance(oval, bool):
        if isinstance(node.op, ast.USub):
            return True, -oval
        if isinstance(node.op, ast.UAdd):
            return True, +oval
    return False, None


def _eval_pure_const_boolop(node: ast.BoolOp) -> Tuple[bool, Any]:
    vals = [_eval_pure_const_node(v) for v in node.values]
    if not all(ok for ok, _ in vals):
        return False, None
    if isinstance(node.op, ast.And):
        return True, all(bool(v) for _, v in vals)
    return (True, any(bool(v) for _, v in vals)) if isinstance(node.op, ast.Or) else (False, None)


def _eval_pure_const_seq(node: ast.Tuple | ast.List) -> Tuple[bool, Any]:
    items = [_eval_pure_const_node(e) for e in node.elts]
    if not all(ok for ok, _ in items):
        return False, None
    seq = [v for _, v in items]
    return True, tuple(seq) if isinstance(node, ast.Tuple) else seq


def _eval_pure_const_node(node: ast.AST) -> Tuple[bool, Any]:
    """Valuta espressioni pure costanti (incluso 1 + 1 == 2) senza side-effect."""
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, ast.UnaryOp):
        return _eval_pure_const_unary(node)
    if isinstance(node, ast.BinOp):
        return _eval_pure_const_binop(node)
    if isinstance(node, ast.Compare):
        return _eval_pure_const_compare(node)
    if isinstance(node, ast.BoolOp):
        return _eval_pure_const_boolop(node)
    return _eval_pure_const_seq(node) if isinstance(node, (ast.Tuple, ast.List)) else (False, None)


def _is_tautological_assert(node: ast.Assert) -> bool:
    """Riconosce asserzioni sempre vere (assert True, assert 1 + 1 == 2, assert x == x)."""
    test = node.test
    ok_const, const_val = _eval_pure_const_node(test)
    if ok_const:
        return bool(const_val)
    if (
        isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1
        and isinstance(test.ops[0], (ast.Eq, ast.Is, ast.LtE, ast.GtE))
    ):
        return ast.dump(test.left, include_attributes=False) == ast.dump(test.comparators[0], include_attributes=False)
    return False


def _is_test_verification_call(call_node: ast.Call) -> bool:
    """Riconosce chiamate di verifica test (pytest.raises, assert*, check_*, verify_*)."""
    target = call_node.func
    name = target.id if isinstance(target, ast.Name) else (target.attr if isinstance(target, ast.Attribute) else "")
    return bool(name) and (name in ("raises", "warns", "fail", "assertRaises") or name.startswith(("assert", "_assert", "check_", "verify_")))


def find_test_assert_issues(fn_node: ast.FunctionDef | ast.AsyncFunctionDef, is_test_file: bool) -> List[Tuple[str, int, str]]:
    """Rileva asserzioni tautologiche o funzioni di test prive di qualunque verifica."""
    if not is_test_file or not fn_node.name.startswith("test_"):
        return []
    issues: List[Tuple[str, int, str]] = []
    has_verify, stack = False, list(fn_node.body)
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.Assert):
            has_verify = True
            if _is_tautological_assert(node):
                ln = getattr(node, "lineno", fn_node.lineno)
                issues.append(("QD-TAUTOLOGICAL-ASSERT", ln, f"Tautological assertion in '{fn_node.name}' at line {ln}."))
        elif isinstance(node, ast.Call) and _is_test_verification_call(node):
            has_verify = True
        stack.extend(ast.iter_child_nodes(node))
    if not has_verify:
        issues.append(("QD-ZERO-ASSERT-TEST", fn_node.lineno, f"Test function '{fn_node.name}' has zero assertions or verification calls."))
    return issues


def _if_chain_max_depth(stmt: ast.If, depth: int) -> int:
    """Calcola la profondita massima in catene if/elif/else senza inflazionare gli elif."""
    best, cur_if = depth + 1, stmt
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
        if sub := getattr(stmt, attr, ()):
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
        return max([depth + 1, *(_stmt_list_max_depth(case.body, depth + 1) for case in getattr(stmt, "cases", ()))])
    return depth


def _stmt_list_max_depth(stmts: Sequence[ast.stmt], depth: int) -> int:
    """Calcola la profondita massima di annidamento di controllo in un blocco."""
    return max((_compound_stmt_max_depth(stmt, depth) for stmt in stmts), default=depth)


def compute_max_nesting(fn_node: ast.AST) -> int:
    """Restituisce la profondita massima di nesting strutturato dentro fn_node.body."""
    return _stmt_list_max_depth(getattr(fn_node, "body", ()), 0)


def is_canonical_grid_test_path(target_file: str) -> bool:
    """Identifica i 18 file canonici Grid-7 test_g0..g6."""
    norm = str(target_file or "").replace("\\", "/").lower()
    return bool(_CANONICAL_GRID_FILE_RE.fullmatch(norm.rsplit("/", 1)[-1]))


def _is_raises_or_warns_with(node: ast.With | ast.AsyncWith) -> bool:
    for item in node.items:
        if isinstance(ctx := item.context_expr, ast.Call):
            fn = ctx.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if name in ("raises", "warns", "does_not_raise"):
                return True
    return False


def compute_test_control_cc(fn_node: ast.AST) -> int:
    """CC di controllo pura escludendo ast.Assert e with pytest.raises/warns."""
    cc, stack = 1, list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, _CONTROL_BRANCH_TYPES) or (isinstance(node, (ast.With, ast.AsyncWith)) and not _is_raises_or_warns_with(node)) or type(node).__name__ == "match_case":
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
        stack.extend(ast.iter_child_nodes(node))
    return cc


def count_effective_loc(fn_node: ast.AST, source_lines: Sequence[str]) -> int:
    """Conta le righe effettive non vuote, non commento e non docstring."""
    start, end = max(1, int(getattr(fn_node, "lineno", 1))), max(1, int(getattr(fn_node, "end_lineno", 1)))
    end = max(start, end)
    doc_span: Optional[Tuple[int, int]] = None
    body = getattr(fn_node, "body", ())
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
        doc_span = (int(body[0].lineno), int(getattr(body[0], "end_lineno", body[0].lineno)))
    eff = 0
    for idx in range(start + 1, min(len(source_lines), end) + 1):
        if doc_span and doc_span[0] <= idx <= doc_span[1]:
            continue
        stripped = source_lines[idx - 1].strip()
        if stripped and not stripped.startswith("#"):
            eff += 1
    return eff


def _count_assert_elements(test_expr: ast.AST) -> int:
    """Srotola confronti di tuple/liste assert (a, b) == (1, 2) contando ogni singolo elemento."""
    if isinstance(test_expr, ast.Compare) and isinstance(test_expr.left, (ast.Tuple, ast.List)):
        return max(1, len(test_expr.left.elts))
    if isinstance(test_expr, ast.BoolOp) and isinstance(test_expr.op, ast.And):
        return sum(_count_assert_elements(v) for v in test_expr.values)
    return 1


def count_unpacked_logical_asserts(fn_node: ast.AST) -> int:
    """Conta le asserzioni logiche srotolando tuple-packing e pytest.raises/warns."""
    total = 0
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Assert):
            total += _count_assert_elements(node.test)
        elif isinstance(node, (ast.With, ast.AsyncWith)) and _is_raises_or_warns_with(node):
            total += 1
    return total


def _count_parametrize_cases(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """Stima il prodotto cartesiano di @pytest.mark.parametrize su una test function."""
    cases = 1
    for dec in fn_node.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        fn = dec.func
        attr = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        if attr == "parametrize" and len(dec.args) >= 2 and isinstance(dec.args[1], (ast.List, ast.Tuple, ast.Set)):
            cases *= max(1, len(dec.args[1].elts))
    return cases


def _is_pytest_fixture(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for dec in fn_node.decorator_list:
        fn = dec.func if isinstance(dec, ast.Call) else dec
        if (fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")) == "fixture":
            return True
    return False


def _collect_l1_prod_modules(tree: ast.AST) -> Set[str]:
    mods: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and (m := node.module.lower()).startswith(("_internal.", "scripts.")):
            parts = m.split(".")
            mods.add(".".join(parts[:3]) if len(parts) >= 3 else m)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if (m := alias.name.lower()).startswith(("_internal.", "scripts.")):
                    mods.add(m)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("load_nk_script_module", "load_script_by_relpath"):
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                mods.add(node.args[0].value.lower())
    return mods


def _find_called_local_helpers(fn_node: ast.AST, local_names: Set[str] | Dict[str, HelperInfo]) -> Set[str]:
    return {node.func.id for node in ast.walk(fn_node) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in local_names}


def _is_private_helper_fn(node: ast.AST) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    return node.name.startswith("_") and not (node.name.startswith("__") and node.name.endswith("__")) and not _is_pytest_fixture(node)


def _collect_local_helpers(tree: ast.AST, source_lines: Sequence[str]) -> Dict[str, HelperInfo]:
    """Indicizza gli helper privati a livello modulo (esclusi dunder e @pytest.fixture)."""
    raw_nodes = {node.name: node for node in getattr(tree, "body", ()) if _is_private_helper_fn(node)}
    raw_names = set(raw_nodes)
    return {
        name: (count_effective_loc(fn_node, source_lines), count_unpacked_logical_asserts(fn_node), _collect_l1_prod_modules(fn_node), _find_called_local_helpers(fn_node, raw_names))
        for name, fn_node in raw_nodes.items()
    }


def _collect_transitive_helpers(initial_calls: Set[str], helpers: Dict[str, HelperInfo]) -> Set[str]:
    """Chiusura transitiva BFS cycle-safe sugli helper privati chiamati."""
    visited: Set[str] = set()
    queue: Deque[str] = deque(h for h in initial_calls if h in helpers)
    while queue:
        if (cur := queue.popleft()) in visited:
            continue
        visited.add(cur)
        for nxt in helpers[cur][3]:
            if nxt in helpers and nxt not in visited:
                queue.append(nxt)
    return visited


def _find_forbidden_constructs(fn_node: ast.AST) -> List[Tuple[int, str]]:
    found: List[Tuple[int, str]] = []
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if name in _FORBIDDEN_CALL_ATTRS:
                found.append((int(getattr(node, "lineno", 1)), name))
    return found


def _match_spec_mock_name(fn: ast.AST) -> Optional[str]:
    """Identifica chiamate Mock/MagicMock/AsyncMock/patch/patch.object soggette a spec."""
    if isinstance(fn, ast.Name):
        return fn.id if fn.id in _SPEC_REQUIRED_MOCK_CALLS else None
    if not isinstance(fn, ast.Attribute):
        return None
    if fn.attr in _SPEC_REQUIRED_MOCK_CALLS:
        return fn.attr
    base = fn.value.id if isinstance(fn.value, ast.Name) else (fn.value.attr if isinstance(fn.value, ast.Attribute) else "")
    return "patch.object" if fn.attr == "object" and base == "patch" else None


def _is_monkeypatch_setattr_call(node: ast.Call) -> bool:
    fn = node.func
    return isinstance(fn, ast.Attribute) and fn.attr == "setattr" and isinstance(fn.value, ast.Name) and fn.value.id == "monkeypatch"


def _check_test_mock_and_monkeypatch(
    fn_node: ast.AST, target_file: str, sym: str, ln: int,
) -> List[QualityDiffViolation]:
    """Rileva mock privi di spec/autospec e abuso di monkeypatch.setattr oltre soglia."""
    viols: List[QualityDiffViolation] = []
    mp_count = 0
    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Call):
            continue
        if _is_monkeypatch_setattr_call(node):
            mp_count += 1
        elif (mock_name := _match_spec_mock_name(node.func)) is not None and not any(kw.arg in _SPEC_KW_ARGS for kw in node.keywords):
            c_ln = int(getattr(node, "lineno", ln))
            viols.append(QualityDiffViolation(
                rule_id="QD-TEST-MOCK-NO-SPEC", file_path=target_file, symbol_name=sym,
                line_number=c_ln, severity="HIGH",
                message=f"Mock call '{mock_name}(...)' in '{sym}' requires spec/spec_set/autospec.",
            ))
    if mp_count > MAX_TEST_MONKEYPATCH_SETATTR:
        viols.append(QualityDiffViolation(
            rule_id="QD-TEST-MONKEYPATCH-CAP", file_path=target_file, symbol_name=sym,
            line_number=ln, severity="MEDIUM",
            message=f"Test '{sym}' monkeypatch.setattr count {mp_count} > {MAX_TEST_MONKEYPATCH_SETATTR}.",
        ))
    return viols


def _append_basic_test_viols(
    node: ast.FunctionDef | ast.AsyncFunctionDef, target_file: str, lines: Sequence[str], sym: str, ln: int,
) -> Tuple[List[QualityDiffViolation], int, int]:
    ctrl_cc, nest, loc = compute_test_control_cc(node), compute_max_nesting(node), count_effective_loc(node, lines)
    asserts, cases = count_unpacked_logical_asserts(node), _count_parametrize_cases(node)
    checks = (
        (ctrl_cc > MAX_TEST_CONTROL_CC, "QD-TEST-CONTROL-CC", f"Test '{sym}' control CC {ctrl_cc} > {MAX_TEST_CONTROL_CC}."),
        (nest > MAX_TEST_NESTING, "QD-TEST-NESTING", f"Test '{sym}' nesting {nest} > {MAX_TEST_NESTING}."),
        (loc > MAX_TEST_EFF_LOC, "QD-TEST-EFF-LOC", f"Test '{sym}' effective LOC {loc} > {MAX_TEST_EFF_LOC}."),
        (asserts > MAX_TEST_UNPACKED_ASSERTS, "QD-TEST-ASSERT-BUDGET", f"Test '{sym}' unpacked logical asserts {asserts} > {MAX_TEST_UNPACKED_ASSERTS}."),
        (cases > MAX_PARAMETRIZE_CASES, "QD-TEST-PARAM-LIMIT", f"Test '{sym}' parametrize cases {cases} > {MAX_PARAMETRIZE_CASES}."),
    )
    viols = [QualityDiffViolation(rule_id=rid, file_path=target_file, symbol_name=sym, line_number=ln, severity="MEDIUM", message=msg) for hit, rid, msg in checks if hit]
    return viols, loc, asserts


def _check_transitive_budget_and_fanout(
    node: ast.FunctionDef | ast.AsyncFunctionDef, target_file: str, norm_t: str, sym: str, ln: int,
    loc: int, asserts: int, helpers: Dict[str, HelperInfo],
) -> List[QualityDiffViolation]:
    viols: List[QualityDiffViolation] = []
    trans_h = _collect_transitive_helpers(_find_called_local_helpers(node, helpers), helpers)
    budget_h = [h for h in trans_h if h.startswith(_BUDGET_HELPER_PREFIXES) or helpers[h][1] > 0]
    comb_loc, comb_as = loc + sum(helpers[h][0] for h in budget_h), asserts + sum(helpers[h][1] for h in budget_h)
    if comb_loc > MAX_TEST_HELPER_COMB_LOC or comb_as > MAX_TEST_HELPER_COMB_ASSERTS:
        viols.append(QualityDiffViolation(rule_id="QD-TEST-HELPER-BUDGET", file_path=target_file, symbol_name=sym, line_number=ln, severity="MEDIUM", message=f"Test '{sym}' transitive helper budget exceeded (LOC={comb_loc}/{MAX_TEST_HELPER_COMB_LOC}, asserts={comb_as}/{MAX_TEST_HELPER_COMB_ASSERTS})."))
    if not norm_t.endswith("_fast.py"):
        return viols
    fn_mods = _collect_l1_prod_modules(node)
    for h in trans_h:
        fn_mods.update(helpers[h][2])
    if len(fn_mods) > MAX_L1_PROD_FANOUT:
        viols.append(QualityDiffViolation(rule_id="QD-TEST-FANOUT-L1", file_path=target_file, symbol_name=sym, line_number=ln, severity="MEDIUM", message=f"Test '{sym}' transitive prod module fan-out {len(fn_mods)} > {MAX_L1_PROD_FANOUT}."))
    return viols


def _evaluate_single_test_fn(
    node: ast.FunctionDef | ast.AsyncFunctionDef, target_file: str, norm_t: str, lines: Sequence[str], helpers: Dict[str, HelperInfo],
    symbol_label: Optional[str] = None,
) -> List[QualityDiffViolation]:
    ln, sym = int(node.lineno), (symbol_label if symbol_label is not None else node.name)
    viols, loc, asserts = _append_basic_test_viols(node, target_file, lines, sym, ln)
    viols.extend(_check_transitive_budget_and_fanout(node, target_file, norm_t, sym, ln, loc, asserts, helpers))
    viols.extend(_check_test_mock_and_monkeypatch(node, target_file, sym, ln))
    for bad_ln, bad_name in _find_forbidden_constructs(node):
        viols.append(QualityDiffViolation(rule_id="QD-TEST-FORBIDDEN-CONSTRUCT", file_path=target_file, symbol_name=sym, line_number=bad_ln, severity="HIGH", message=f"Costrutto vietato nei test canonici: '{bad_name}'."))
    return viols


def _normalize_exemption_target(norm_t: str) -> str:
    clean = norm_t.lstrip("./")
    if ".staging/" in clean:
        clean = clean.split(".staging/", 1)[1]
    if "/tests/" in clean:
        clean = "tests/" + clean.split("/tests/", 1)[1]
    return clean


def _is_test_exempt(norm_t: str, short_t: str, qual_name: str, exemptions: Sequence[str]) -> bool:
    for raw_ex in exemptions:
        if "::" not in (ex_clean := str(raw_ex or "").strip().replace("\\", "/").lstrip("./")):
            continue
        ex_path, ex_sym = ex_clean.split("::", 1)
        if ex_path and ex_sym == qual_name and (norm_t == ex_path or short_t == ex_path or norm_t.endswith(f"/{ex_path}")):
            return True
    return False


def _collect_test_targets(tree: ast.AST) -> List[Tuple[ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]]:
    targets: List[Tuple[ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]] = []
    for node in getattr(tree, "body", ()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            targets.append((node, None))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            targets.extend((meth, f"{node.name}::{meth.name}") for meth in node.body if isinstance(meth, (ast.FunctionDef, ast.AsyncFunctionDef)) and meth.name.startswith("test_"))
    return targets


def check_test_file_anti_megatest(
    tree: ast.AST, source_code: str, target_file: str, exemptions: Sequence[str] = ()
) -> List[QualityDiffViolation]:
    """Applica le 6 regole AST Anti-Megatest su funzioni test_* e classi Test* canoniche Grid-7."""
    norm_t = str(target_file).replace("\\", "/")
    short_t, lines = _normalize_exemption_target(norm_t), source_code.splitlines()
    helpers = _collect_local_helpers(tree, lines)
    return [
        v
        for fn_node, sym_label in _collect_test_targets(tree)
        if not _is_test_exempt(norm_t, short_t, sym_label if sym_label is not None else fn_node.name, exemptions)
        for v in _evaluate_single_test_fn(fn_node, target_file, norm_t, lines, helpers, sym_label)
    ]


def _is_host_coupling_exempt(target_file: str) -> bool:
    norm_p = "/" + str(target_file or "").replace("\\", "/").lstrip("./").lower()
    base = norm_p.rsplit("/", 1)[-1]
    if base.startswith("test_") or base.endswith("_test.py"):
        return True
    return any(seg in norm_p for seg in _HOST_COUPLE_EXEMPT_SEGS)


def _extract_host_couple_hits(tree: ast.AST) -> List[Tuple[str, int]]:
    hits: List[Tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            norm_s = node.value.replace("\\", "/").lower()
            if any(tok in norm_s for tok in _HOST_COUPLE_TOKENS):
                hits.append((norm_s, int(getattr(node, "lineno", 1))))
    return hits


def find_host_coupling_violations(
    pre_code: str, post_code: str, target_file: str, *,
    pre_tree: Optional[ast.AST] = None, post_tree: Optional[ast.AST] = None,
) -> List[QualityDiffViolation]:
    """Rileva nuovi literal accoppiati all'host IDE aggiunti fuori da host_adapter.py (QD-HOST-COUPLING)."""
    if pre_code == post_code or _is_host_coupling_exempt(target_file):
        return []
    try:
        t_post = post_tree if post_tree is not None else ast.parse(post_code, filename=target_file)
        t_pre = pre_tree if pre_tree is not None else (ast.parse(pre_code, filename=target_file) if pre_code else ast.Module(body=[], type_ignores=[]))
    except SyntaxError:
        return []
    pre_counts = Counter(val for val, _ in _extract_host_couple_hits(t_pre))
    out: List[QualityDiffViolation] = []
    for norm_s, ln in _extract_host_couple_hits(t_post):
        if pre_counts[norm_s] > 0:
            pre_counts[norm_s] -= 1
            continue
        out.append(QualityDiffViolation(rule_id="QD-HOST-COUPLING", file_path=target_file, line_number=ln, severity="HIGH", message="Direct host-specific path literal outside host_adapter.py (use nk_common.host_adapter)."))
    return out


_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "find_silent_except_handlers": ("_internal.ast_guard_validator", "find_silent_except_handlers"),
    "compute_cyclomatic_complexity": ("_internal.ast_guard_validator", "compute_cyclomatic_complexity"),
    "extract_function_metrics": ("_internal.ast_guard_validator", "extract_function_metrics"),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_EXPORT_MAP:
        import importlib
        mod_name, attr_name = _LAZY_EXPORT_MAP[name]
        val = getattr(importlib.import_module(mod_name), attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
