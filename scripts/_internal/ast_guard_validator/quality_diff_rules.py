# -*- coding: utf-8 -*-
# [ROLE]: Pure-AST quality-diff rules for Anti-Megatest, host coupling, and test suites.
"""Regole pure AST per test tautologici, Anti-Megatest Grid-7, nesting e host-coupling."""

from __future__ import annotations

import ast
from collections import Counter, deque
import re
from typing import Any, Callable, Deque, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field

from _internal.ast_guard_validator.anti_goodhart_rules import (
    _collect_fixture_nodes,
    _iter_used_fixture_keys,
    collect_anti_goodhart_violations,
    collect_mock_import_aliases,
    find_forbidden_constructs as _find_forbidden_constructs,
    is_private_helper_fn as _is_private_helper_fn,
    match_spec_mock_name as _match_spec_mock_name,
    match_spec_mock_name_aliased,
)
from _internal.ast_guard_validator.assert_tautology_rules import (  # noqa: F401
    _NESTED_SCOPE_TYPES,
    _PURE_BINOPS,
    _PURE_CMP_OPS,
    _PURE_DIV_MOD_OPS,
    _compound_stmt_max_depth,
    _eval_pure_const_binop,
    _eval_pure_const_boolop,
    _eval_pure_const_compare,
    _eval_pure_const_node,
    _eval_pure_const_seq,
    _eval_pure_const_unary,
    _if_chain_max_depth,
    _is_allow_deny_literal_set,
    _is_tautological_assert,
    _is_tautological_compare,
    _is_tautological_isinstance_bool,
    _is_tautological_or_op,
    _is_test_verification_call,
    _stmt_list_max_depth,
    _try_max_depth,
    compute_max_nesting,
    find_test_assert_issues,
)

_CANONICAL_GRID_FILE_RE = re.compile(r"^test_g[0-6](?:_p0)?_(?:fast|integration|stress)\.py$")
_SPEC_KW_ARGS = frozenset({"spec", "spec_set", "autospec"})
_HOST_COUPLE_TOKENS = (".gemini/antigravity", "antigravity/brain")
_HOST_COUPLE_EXEMPT_SEGS = (
    "/nk_hook_gate/",
    "/tests/",
    "/host_adapter.py",
    "/quality_diff_rules.py",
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


def is_canonical_grid_test_path(target_file: str) -> bool:
    """Identifica i 18 file canonici Grid-7 test_g0..g6."""
    norm = str(target_file or "").replace("\\", "/").lower()
    return bool(_CANONICAL_GRID_FILE_RE.fullmatch(norm.rsplit("/", 1)[-1]))


def is_test_suite_file(target_file: str) -> bool:
    """True per qualunque file tests/**/test_*.py (o path Grid-7 canonico)."""
    norm = str(target_file or "").replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    base = parts[-1] if parts else ""
    return (
        base.startswith("test_")
        and base.endswith(".py")
        and ("tests" in parts or is_canonical_grid_test_path(target_file))
    )


def _find_called_local_helpers(
    fn_node: ast.AST, local_names: Set[str] | Dict[str, Set[str]]
) -> Set[str]:
    return {
        node.func.id
        for node in ast.walk(fn_node)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in local_names
    }


def _collect_local_helpers(tree: ast.AST) -> Dict[str, Set[str]]:
    """
    Indicizza gli helper privati a livello modulo mappando ogni helper agli helper locali chiamati.
    """
    raw_nodes = {
        node.name: node for node in getattr(tree, "body", ()) if _is_private_helper_fn(node)
    }
    raw_names = set(raw_nodes)
    return {
        name: _find_called_local_helpers(fn_node, raw_names) for name, fn_node in raw_nodes.items()
    }


def _collect_transitive_helpers(initial_calls: Set[str], helpers: Dict[str, Set[str]]) -> Set[str]:
    """Chiusura transitiva BFS cycle-safe sugli helper privati chiamati."""
    visited: Set[str] = set()
    queue: Deque[str] = deque(h for h in initial_calls if h in helpers)
    while queue:
        if (cur := queue.popleft()) in visited:
            continue
        visited.add(cur)
        for nxt in helpers[cur]:
            if nxt in helpers and nxt not in visited:
                queue.append(nxt)
    return visited


def _has_valid_spec_kwarg(call_node: ast.Call) -> bool:
    """True solo se esiste un kwarg spec/spec_set/autospec non falsy (None/False)."""
    for kw in call_node.keywords:
        if kw.arg not in _SPEC_KW_ARGS:
            continue
        if isinstance(kw.value, ast.Constant) and kw.value.value in (None, False):
            continue
        return True
    return False


def _check_test_mock_and_monkeypatch(
    fn_node: ast.AST,
    target_file: str,
    sym: str,
    ln: int,
) -> List[QualityDiffViolation]:
    """Rileva mock privi di spec/autospec."""
    viols: List[QualityDiffViolation] = []
    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Call):
            continue
        mock_name = _match_spec_mock_name(node.func)
        if mock_name is not None and not _has_valid_spec_kwarg(node):
            viols.append(
                QualityDiffViolation(
                    rule_id="QD-TEST-MOCK-NO-SPEC",
                    file_path=target_file,
                    symbol_name=sym,
                    line_number=int(getattr(node, "lineno", ln)),
                    severity="HIGH",
                    message=(
                        f"Mock call '{mock_name}(...)' in '{sym}' requires spec/spec_set/autospec."
                    ),
                )
            )
    return viols


def _collect_aliased_mock_violations(
    fn_node: ast.AST,
    target_file: str,
    sym: str,
    ln: int,
    aliases: Tuple[FrozenSet[str], FrozenSet[str], FrozenSet[str]],
) -> List[QualityDiffViolation]:
    """Rileva mock con import alias privi di spec/spec_set/autospec validi."""
    mod_al, patch_al, cls_al = aliases
    if not (mod_al or patch_al or cls_al):
        return []
    viols: List[QualityDiffViolation] = []
    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Call):
            continue
        mock_name = match_spec_mock_name_aliased(node.func, mod_al, patch_al, cls_al)
        if mock_name is not None and not _has_valid_spec_kwarg(node):
            viols.append(
                QualityDiffViolation(
                    rule_id="QD-TEST-MOCK-NO-SPEC",
                    file_path=target_file,
                    symbol_name=sym,
                    line_number=int(getattr(node, "lineno", ln)),
                    severity="HIGH",
                    message=(
                        f"Mock call '{mock_name}(...)' in '{sym}' requires spec/spec_set/autospec."
                    ),
                )
            )
    return viols


def _evaluate_single_test_fn(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    target_file: str,
    symbol_label: Optional[str] = None,
) -> List[QualityDiffViolation]:
    ln, sym = int(node.lineno), (symbol_label if symbol_label is not None else node.name)
    viols = _check_test_mock_and_monkeypatch(node, target_file, sym, ln)
    for bad_ln, bad_name in _find_forbidden_constructs(node):
        if bad_name != "subTest":
            viols.append(
                QualityDiffViolation(
                    rule_id="QD-TEST-FORBIDDEN-CONSTRUCT",
                    file_path=target_file,
                    symbol_name=sym,
                    line_number=bad_ln,
                    severity="HIGH",
                    message=f"Costrutto vietato nei test canonici: '{bad_name}'.",
                )
            )
    for a_rule, a_ln, a_msg in find_test_assert_issues(node, True):
        viols.append(
            QualityDiffViolation(
                rule_id=a_rule,
                file_path=target_file,
                symbol_name=sym,
                line_number=a_ln,
                severity="MEDIUM",
                message=a_msg,
            )
        )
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
        if (
            ex_path
            and ex_sym == qual_name
            and (norm_t == ex_path or short_t == ex_path or norm_t.endswith(f"/{ex_path}"))
        ):
            return True
    return False


def _collect_test_targets(
    tree: ast.AST,
) -> List[Tuple[ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]]:
    targets: List[Tuple[ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]] = []
    for node in getattr(tree, "body", ()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            targets.append((node, None))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            targets.extend(
                (meth, f"{node.name}::{meth.name}")
                for meth in node.body
                if isinstance(meth, (ast.FunctionDef, ast.AsyncFunctionDef))
                and meth.name.startswith("test_")
            )
    return targets


def _build_helper_callers_map(
    tree: ast.AST,
    helpers: Dict[str, Set[str]],
) -> Dict[str, Set[str]]:
    fixtures = _collect_fixture_nodes(tree)
    fix_keys = set(fixtures.keys())
    callers: Dict[str, Set[str]] = {k: set() for k in (*helpers, *fixtures)}
    for fn_node, sym_label in _collect_test_targets(tree):
        sym = sym_label if sym_label is not None else fn_node.name
        cls_nm = sym_label.split("::", 1)[0] if sym_label else None
        for h in _collect_transitive_helpers(_find_called_local_helpers(fn_node, helpers), helpers):
            callers[h].add(sym)
        for fk in _iter_used_fixture_keys(fn_node, fix_keys, cls_nm):
            callers[fk].add(sym)
    return callers


def _is_ag_viol_exempt(
    sym: str,
    norm_t: str,
    short_t: str,
    exemptions: Sequence[str],
    exempt_syms: Set[str],
    helper_callers: Dict[str, Set[str]],
) -> bool:
    if _is_test_exempt(norm_t, short_t, sym, exemptions):
        return True
    callers = helper_callers.get(sym)
    return bool(callers) and callers.issubset(exempt_syms)


def _evaluate_external_app_test_fn(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    target_file: str,
    symbol_label: Optional[str] = None,
) -> List[QualityDiffViolation]:
    ln, sym = int(node.lineno), (symbol_label if symbol_label is not None else node.name)
    viols = _check_test_mock_and_monkeypatch(node, target_file, sym, ln)
    for bad_ln, bad_name in _find_forbidden_constructs(node):
        viols.append(
            QualityDiffViolation(
                rule_id="QD-TEST-FORBIDDEN-CONSTRUCT",
                file_path=target_file,
                symbol_name=sym,
                line_number=bad_ln,
                severity="HIGH",
                message=f"Costrutto vietato nei test canonici: '{bad_name}'.",
            )
        )
    for a_rule, a_ln, a_msg in find_test_assert_issues(node, True):
        viols.append(
            QualityDiffViolation(
                rule_id=a_rule,
                file_path=target_file,
                symbol_name=sym,
                line_number=a_ln,
                severity="MEDIUM",
                message=a_msg,
            )
        )
    return viols


def _evaluate_target_with_aliases(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    target_file: str,
    sym_label: Optional[str],
    aliases: Tuple[FrozenSet[str], FrozenSet[str], FrozenSet[str]],
    *,
    external_app: bool = False,
) -> List[QualityDiffViolation]:
    viols = (
        _evaluate_external_app_test_fn(fn_node, target_file, sym_label)
        if external_app
        else _evaluate_single_test_fn(fn_node, target_file, sym_label)
    )
    sym = sym_label if sym_label is not None else fn_node.name
    seen = {(v.rule_id, v.symbol_name, v.line_number) for v in viols}
    for av in _collect_aliased_mock_violations(
        fn_node, target_file, sym, int(fn_node.lineno), aliases
    ):
        key = (av.rule_id, av.symbol_name, av.line_number)
        if key not in seen:
            seen.add(key)
            viols.append(av)
    return viols


def _append_unique_ag_violations(
    viols: List[QualityDiffViolation],
    ag_items: Sequence[Dict[str, Any]],
    is_exempt_fn: Optional[Callable[[str], bool]] = None,
) -> None:
    seen = {(v.rule_id, v.symbol_name, v.line_number) for v in viols}
    for ag in ag_items:
        sym = str(ag.get("symbol_name") or "")
        if is_exempt_fn is not None and is_exempt_fn(sym):
            continue
        key = (str(ag.get("rule_id") or ""), sym, int(ag.get("line_number", 1)))
        if key not in seen:
            seen.add(key)
            viols.append(QualityDiffViolation(**ag))


def check_test_file_anti_megatest(
    tree: ast.AST,
    source_code: str,
    target_file: str,
    exemptions: Sequence[str] = (),
    *,
    external_app: bool = False,
) -> List[QualityDiffViolation]:
    """Applica le regole AST Anti-Megatest e Anti-Goodhart su funzioni test_* e classi Test*."""
    norm_t = str(target_file).replace("\\", "/")
    short_t = _normalize_exemption_target(norm_t)
    helpers = _collect_local_helpers(tree)
    test_targets = _collect_test_targets(tree)
    aliases = collect_mock_import_aliases(tree)
    exempt_syms = {
        sym
        for fn_node, sym_label in test_targets
        if _is_test_exempt(
            norm_t,
            short_t,
            sym := (sym_label if sym_label is not None else fn_node.name),
            exemptions,
        )
    }
    viols: List[QualityDiffViolation] = []
    for fn_node, sym_label in test_targets:
        sym = sym_label if sym_label is not None else fn_node.name
        if sym not in exempt_syms:
            viols.extend(
                _evaluate_target_with_aliases(
                    fn_node, target_file, sym_label, aliases, external_app=external_app
                )
            )
    helper_callers = _build_helper_callers_map(tree, helpers) if exemptions else {}
    ag_items = collect_anti_goodhart_violations(
        tree,
        filename=target_file,
        rel_path=target_file,
        source_code=source_code,
        external_app=external_app,
    )
    exempt_fn = (
        (
            lambda sym: _is_ag_viol_exempt(
                sym, norm_t, short_t, exemptions, exempt_syms, helper_callers
            )
        )
        if exemptions
        else None
    )
    _append_unique_ag_violations(viols, ag_items, exempt_fn)
    return viols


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
    pre_code: str,
    post_code: str,
    target_file: str,
    *,
    pre_tree: Optional[ast.AST] = None,
    post_tree: Optional[ast.AST] = None,
) -> List[QualityDiffViolation]:
    """Rileva nuovi literal accoppiati all'host IDE aggiunti fuori da host_adapter.py
    (QD-HOST-COUPLING).
    """
    if pre_code == post_code or _is_host_coupling_exempt(target_file):
        return []
    try:
        t_post = post_tree if post_tree is not None else ast.parse(post_code, filename=target_file)
        t_pre = (
            pre_tree
            if pre_tree is not None
            else (
                ast.parse(pre_code, filename=target_file)
                if pre_code
                else ast.Module(body=[], type_ignores=[])
            )
        )
    except SyntaxError:
        return []
    pre_counts = Counter(val for val, _ in _extract_host_couple_hits(t_pre))
    out: List[QualityDiffViolation] = []
    for norm_s, ln in _extract_host_couple_hits(t_post):
        if pre_counts[norm_s] > 0:
            pre_counts[norm_s] -= 1
            continue
        out.append(
            QualityDiffViolation(
                rule_id="QD-HOST-COUPLING",
                file_path=target_file,
                line_number=ln,
                severity="HIGH",
                message=(
                    "Direct host-specific path literal outside host_adapter.py (use "
                    "nk_common.host_adapter)."
                ),
            )
        )
    return out


_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "find_silent_except_handlers": ("_internal.ast_guard_validator", "find_silent_except_handlers"),
    "compute_cyclomatic_complexity": (
        "_internal.ast_guard_validator",
        "compute_cyclomatic_complexity",
    ),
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


__all__ = [
    "QualityDiffViolation",
    "check_test_file_anti_megatest",
    "compute_cyclomatic_complexity",
    "compute_max_nesting",
    "extract_function_metrics",
    "find_host_coupling_violations",
    "find_silent_except_handlers",
    "find_test_assert_issues",
    "is_canonical_grid_test_path",
    "is_test_suite_file",
]
