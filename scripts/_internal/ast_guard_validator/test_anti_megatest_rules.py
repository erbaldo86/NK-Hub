# -*- coding: utf-8 -*-
"""Regole AST Anti-Megatest (6 invarianti) per i file canonici Grid-7 in tests/."""

from __future__ import annotations

import ast
import re
from collections import deque
from typing import Deque, Dict, List, Optional, Sequence, Set, Tuple

from _internal.ast_guard_validator.quality_diff_rules import (
    QualityDiffViolation,
    _NESTED_SCOPE_TYPES,
    compute_max_nesting,
)

MAX_TEST_CONTROL_CC = 5
MAX_TEST_NESTING = 2
MAX_TEST_EFF_LOC = 60
MAX_TEST_UNPACKED_ASSERTS = 15
MAX_TEST_HELPER_COMB_LOC = 80
MAX_TEST_HELPER_COMB_ASSERTS = 18
MAX_L1_PROD_FANOUT = 3
MAX_PARAMETRIZE_CASES = 8

HelperInfo = Tuple[int, int, Set[str], Set[str]]

_CANONICAL_GRID_FILE_RE = re.compile(r"^test_g[0-6](?:_p0)?_(?:fast|integration|stress)\.py$")
_CONTROL_BRANCH_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)
_FORBIDDEN_CALL_ATTRS = frozenset({"subTest", "skip", "skipTest", "xfail", "importorskip", "skipif"})
_BUDGET_HELPER_PREFIXES = ("_assert_", "_check_", "_probe_")


def is_canonical_grid_test_path(target_file: str) -> bool:
    """Identifica i 18 file canonici Grid-7 test_g0..g6."""
    norm = str(target_file or "").replace("\\", "/").lower()
    base = norm.rsplit("/", 1)[-1]
    return bool(_CANONICAL_GRID_FILE_RE.fullmatch(base))


def _is_raises_or_warns_with(node: ast.With | ast.AsyncWith) -> bool:
    for item in node.items:
        ctx = item.context_expr
        if isinstance(ctx, ast.Call):
            fn = ctx.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if name in ("raises", "warns", "does_not_raise"):
                return True
    return False


def compute_test_control_cc(fn_node: ast.AST) -> int:
    """CC di controllo pura escludendo ast.Assert e with pytest.raises/warns."""
    cc = 1
    stack: List[ast.AST] = list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, _CONTROL_BRANCH_TYPES):
            cc += 1
        elif isinstance(node, (ast.With, ast.AsyncWith)) and not _is_raises_or_warns_with(node):
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
        elif type(node).__name__ == "match_case":
            cc += 1
        stack.extend(ast.iter_child_nodes(node))
    return cc


def count_effective_loc(fn_node: ast.AST, source_lines: Sequence[str]) -> int:
    """Conta le righe effettive non vuote, non commento e non docstring."""
    start = max(1, int(getattr(fn_node, "lineno", 1)))
    end = max(start, int(getattr(fn_node, "end_lineno", start)))
    doc_span: Optional[Tuple[int, int]] = None
    body = getattr(fn_node, "body", ())
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
        if isinstance(body[0].value.value, str):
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
        if attr != "parametrize" or len(dec.args) < 2:
            continue
        vals = dec.args[1]
        if isinstance(vals, (ast.List, ast.Tuple, ast.Set)):
            cases *= max(1, len(vals.elts))
    return cases


def _is_pytest_fixture(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for dec in fn_node.decorator_list:
        fn = dec.func if isinstance(dec, ast.Call) else dec
        name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        if name == "fixture":
            return True
    return False


def _collect_l1_prod_modules(tree: ast.AST) -> Set[str]:
    mods: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            m = node.module.lower()
            if m.startswith(("_internal.", "scripts.")):
                parts = m.split(".")
                mods.add(".".join(parts[:3]) if len(parts) >= 3 else m)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                m = alias.name.lower()
                if m.startswith(("_internal.", "scripts.")):
                    mods.add(m)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("load_nk_script_module", "load_script_by_relpath"):
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                mods.add(node.args[0].value.lower())
    return mods


def _find_called_local_helpers(fn_node: ast.AST, local_names: Set[str] | Dict[str, HelperInfo]) -> Set[str]:
    called: Set[str] = set()
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in local_names:
            called.add(node.func.id)
    return called


def _is_private_helper_fn(node: ast.AST) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    name = node.name
    if not name.startswith("_") or (name.startswith("__") and name.endswith("__")):
        return False
    return not _is_pytest_fixture(node)


def _collect_local_helpers(tree: ast.AST, source_lines: Sequence[str]) -> Dict[str, HelperInfo]:
    """Indicizza gli helper privati a livello modulo (esclusi dunder e @pytest.fixture)."""
    raw_nodes: Dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {
        node.name: node for node in getattr(tree, "body", ()) if _is_private_helper_fn(node)
    }
    raw_names = set(raw_nodes)
    return {
        name: (
            count_effective_loc(fn_node, source_lines),
            count_unpacked_logical_asserts(fn_node),
            _collect_l1_prod_modules(fn_node),
            _find_called_local_helpers(fn_node, raw_names),
        )
        for name, fn_node in raw_nodes.items()
    }


def _collect_transitive_helpers(initial_calls: Set[str], helpers: Dict[str, HelperInfo]) -> Set[str]:
    """Chiusura transitiva BFS cycle-safe sugli helper privati chiamati."""
    visited: Set[str] = set()
    queue: Deque[str] = deque(h for h in initial_calls if h in helpers)
    while queue:
        cur = queue.popleft()
        if cur in visited:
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


def _append_basic_test_viols(
    node: ast.FunctionDef | ast.AsyncFunctionDef, target_file: str, lines: Sequence[str], sym: str, ln: int,
) -> Tuple[List[QualityDiffViolation], int, int]:
    ctrl_cc, nest, loc = compute_test_control_cc(node), compute_max_nesting(node), count_effective_loc(node, lines)
    asserts, cases = count_unpacked_logical_asserts(node), _count_parametrize_cases(node)
    viols: List[QualityDiffViolation] = []
    checks = (
        (ctrl_cc > MAX_TEST_CONTROL_CC, "QD-TEST-CONTROL-CC", f"Test '{sym}' control CC {ctrl_cc} > {MAX_TEST_CONTROL_CC}."),
        (nest > MAX_TEST_NESTING, "QD-TEST-NESTING", f"Test '{sym}' nesting {nest} > {MAX_TEST_NESTING}."),
        (loc > MAX_TEST_EFF_LOC, "QD-TEST-EFF-LOC", f"Test '{sym}' effective LOC {loc} > {MAX_TEST_EFF_LOC}."),
        (asserts > MAX_TEST_UNPACKED_ASSERTS, "QD-TEST-ASSERT-BUDGET", f"Test '{sym}' unpacked logical asserts {asserts} > {MAX_TEST_UNPACKED_ASSERTS}."),
        (cases > MAX_PARAMETRIZE_CASES, "QD-TEST-PARAM-LIMIT", f"Test '{sym}' parametrize cases {cases} > {MAX_PARAMETRIZE_CASES}."),
    )
    for hit, rule_id, msg in checks:
        if hit:
            viols.append(QualityDiffViolation(rule_id=rule_id, file_path=target_file, symbol_name=sym, line_number=ln, severity="MEDIUM", message=msg))
    return viols, loc, asserts


def _check_transitive_budget_and_fanout(
    node: ast.FunctionDef | ast.AsyncFunctionDef, target_file: str, norm_t: str, sym: str, ln: int,
    loc: int, asserts: int, helpers: Dict[str, HelperInfo],
) -> List[QualityDiffViolation]:
    viols: List[QualityDiffViolation] = []
    trans_h = _collect_transitive_helpers(_find_called_local_helpers(node, helpers), helpers)
    budget_h = [h for h in trans_h if h.startswith(_BUDGET_HELPER_PREFIXES) or helpers[h][1] > 0]
    comb_loc = loc + sum(helpers[h][0] for h in budget_h)
    comb_as = asserts + sum(helpers[h][1] for h in budget_h)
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
        ex_clean = str(raw_ex or "").strip().replace("\\", "/").lstrip("./")
        if "::" not in ex_clean:
            continue
        ex_path, ex_sym = ex_clean.split("::", 1)
        if not ex_path or ex_sym != qual_name:
            continue
        if norm_t == ex_path or short_t == ex_path or norm_t.endswith(f"/{ex_path}"):
            return True
    return False


def _collect_test_targets(tree: ast.AST) -> List[Tuple[ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]]:
    targets: List[Tuple[ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]] = []
    for node in getattr(tree, "body", ()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            targets.append((node, None))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for meth in node.body:
                if isinstance(meth, (ast.FunctionDef, ast.AsyncFunctionDef)) and meth.name.startswith("test_"):
                    targets.append((meth, f"{node.name}::{meth.name}"))
    return targets


def check_test_file_anti_megatest(
    tree: ast.AST, source_code: str, target_file: str, exemptions: Sequence[str] = ()
) -> List[QualityDiffViolation]:
    """Applica le 6 regole AST Anti-Megatest su funzioni test_* e classi Test* canoniche Grid-7."""
    norm_t = str(target_file).replace("\\", "/")
    short_t = _normalize_exemption_target(norm_t)
    lines = source_code.splitlines()
    helpers = _collect_local_helpers(tree, lines)
    viols: List[QualityDiffViolation] = []
    for fn_node, sym_label in _collect_test_targets(tree):
        q_sym = sym_label if sym_label is not None else fn_node.name
        if not _is_test_exempt(norm_t, short_t, q_sym, exemptions):
            viols.extend(_evaluate_single_test_fn(fn_node, target_file, norm_t, lines, helpers, sym_label))
    return viols
