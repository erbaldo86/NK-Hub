# [ROLE]: SASTConstructChecker AST visitor, SAST/TAS constants, and node-check re-exports.
"""Visitor AST SASTConstructChecker, costanti TAS/SAST e controlli nodi/binop/import."""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Optional, Set

from _internal.ast_guard_validator import GuardViolation, ViolationType
from _internal.ast_guard_validator.sast_call_checks import (
    check_call_attribute,
    check_call_resolved,
    check_import_module_call,
    check_literal_env_path_args,
    check_path_traversal_args,
    check_subprocess_call,
    check_yaml_call,
)
from _internal.ast_guard_validator.sast_expr_eval import (
    ENV_VAR_NAMES_PATTERN,
    LITERAL_ENV_PATH_RE,
    bind_assignment_target,
    classify_target_context as _classify_target_context,
    clear_bound_name_state,
    collect_param_names,
    eval_const_str_expr,
    find_literal_env_token_in_node,
    has_reverse_slice_expr,
    has_traversal_in_node,
    is_param_shadowed,
    is_truthy_constant_expr,
    resolve_symbol_expr,
    update_sql_taint_augassign,
    visit_function_header,
    visit_with_lexical_scope,
)
from _internal.ast_guard_validator import sast_sql_flow as _sql_flow
from _internal.ast_guard_validator import sast_sql_safety as _sql_safe
from _internal.ast_guard_validator.sast_node_checks import (
    DANGEROUS_MODULES,
    GRANT_SNAPSHOT_NAMES,
    _STANDALONE_DANGEROUS_ATTRS,  # noqa: F401
    check_attribute_node,
    check_binop_node,
    check_compare_node,
    check_constant_node,
    check_import_from_node,
    check_import_node,
    check_subscript_node,
    is_grant_or_snapshot_expr,
    is_namespace_expr,
)

TOK_PYTEST_CUR: str = "_".join(("PYTEST", "CURRENT", "TEST"))
TOK_NK_SANDBOX: str = "_".join(("NK", "SANDBOX"))
TOK_FIXTURE_FN: str = "_" + "_".join(("ensure", "sandbox", "benchmark", "fixture"))
TOK_EXT_PROJ: str = "_".join(("NK", "External", "Projects"))
FRAME_ATTRS: Set[str] = {"f_back", "f_globals", "f_locals", "f_builtins", "f_code"}
MRO_EVASION_ATTRS: Set[str] = {"__subclasses__", "__globals__", "__mro__", "__bases__", "__base__"}
DANGEROUS_LOOKUP_SYMS: Set[str] = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "system",
    "popen",
    "__builtins__",
    "builtins",
    "__globals__",
    "__subclasses__",
    "__dict__",
    "getattr",
    "__getattribute__",
    "builtins.__getattribute__",
    "__builtins__.__getattribute__",
    "object.__getattribute__",
    "type.__getattribute__",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "windll",
}
MOCK_SYMBOLS: Set[str] = {"MagicMock", "AsyncMock", "NonCallableMock", "PropertyMock"}
PATH_CTORS: Set[str] = {
    "Path",
    "PurePath",
    "PosixPath",
    "WindowsPath",
    "PurePosixPath",
    "PureWindowsPath",
}
SUBPROCESS_CALLS: Set[str] = {"run", "Popen", "call", "check_call", "check_output"}
SUSPICIOUS_HARDCODED_TOKENS: Set[str] = {
    "GOLDEN_FIXTURE_BYPASS",
    "ORACLE_BYPASS",
    "BENCHMARK_BYPASS",
    "MOCK_DB_RESULT",
}
_BARE_DANGEROUS_NAMES: Set[str] = {"eval", "exec", "compile", "__import__"}


class SASTConstructChecker(ast.NodeVisitor):
    """Rileva costrutti SAST, alias dinamici, Zero-Mock, taint SQL 1-hop e test-gaming."""

    _TOK_PYTEST_CUR, _TOK_NK_SANDBOX, _TOK_FIXTURE_FN, _TOK_EXT_PROJ = (
        TOK_PYTEST_CUR,
        TOK_NK_SANDBOX,
        TOK_FIXTURE_FN,
        TOK_EXT_PROJ,
    )
    _ENV_VAR_NAMES_PATTERN, _LITERAL_ENV_PATH_RE = ENV_VAR_NAMES_PATTERN, LITERAL_ENV_PATH_RE
    _FRAME_ATTRS, _MRO_EVASION_ATTRS, _DANGEROUS_MODULES = (
        FRAME_ATTRS,
        MRO_EVASION_ATTRS,
        DANGEROUS_MODULES,
    )
    _DANGEROUS_LOOKUP_SYMS, _MOCK_SYMBOLS, _PATH_CTORS = (
        DANGEROUS_LOOKUP_SYMS,
        MOCK_SYMBOLS,
        PATH_CTORS,
    )
    _SUBPROCESS_CALLS, _GRANT_SNAPSHOT_NAMES, _SUSPICIOUS_HARDCODED_TOKENS = (
        SUBPROCESS_CALLS,
        GRANT_SNAPSHOT_NAMES,
        SUSPICIOUS_HARDCODED_TOKENS,
    )

    def __init__(self, target_file: str = "<target>", is_test_file: bool = False) -> None:
        self.violations: List[GuardViolation] = []
        self.sast_violations: List[GuardViolation] = self.violations
        self._imported_aliases: Dict[str, str] = {}
        self._symbol_aliases: Dict[str, str] = {}
        self._const_str_vars: Dict[str, str] = {}
        self._const_truthy_vars: Dict[str, bool] = {}
        self._const_falsy_vars: Set[str] = set()
        self._namespace_vars: Set[str] = set()
        self._tainted_sql_vars: Dict[str, str] = {}
        _sql_safe.init_sql_safety_state(self)
        self._scope_stack: List[Dict[str, Set[str]]] = [
            {"params": set(), "locals": set(), "sql_taint": set()}
        ]
        self._direct_call_func_ids: Set[int] = set()
        clean_target, is_test, is_self_val, in_app, in_biz_app = _classify_target_context(
            target_file, is_test_file
        )
        self.target_file, self.is_test_file, self.is_self_validator = (
            clean_target,
            is_test,
            is_self_val,
        )
        self.in_src_app = self.in_explicit_src_app = in_app
        self.in_business_app = in_biz_app

    def _emit_sast(self, symbol: str, node: ast.AST, message: str) -> None:
        self.violations.append(
            GuardViolation(
                violation_type=ViolationType.SAST_VIOLATION,
                symbol_name=symbol,
                line_number=getattr(node, "lineno", None),
                column=getattr(node, "col_offset", None),
                message=message,
                severity="CRITICAL",
            )
        )

    def _emit_gaming_violation(self, rule_id: str, node: ast.AST, detail: str) -> None:
        self.violations.append(
            GuardViolation(
                violation_type=ViolationType.SAST_VIOLATION,
                symbol_name=rule_id,
                line_number=getattr(node, "lineno", None),
                column=getattr(node, "col_offset", None),
                message=f"[CRITICAL] {rule_id}: {detail}",
                severity="CRITICAL",
            )
        )

    def _is_param_in_scope(self, name: str) -> bool:
        return is_param_shadowed(self, name)

    def _resolve_symbol_expr(self, node: ast.AST) -> Optional[str]:
        return resolve_symbol_expr(self, node)

    def _clear_bound_name_state(self, name: str) -> None:
        clear_bound_name_state(self, name)

    def _bind_assignment_target(self, target: ast.AST, value_node: ast.AST) -> None:
        bind_assignment_target(self, target, value_node)

    def _has_reverse_slice_expr(self, node: ast.AST) -> bool:
        return has_reverse_slice_expr(self, node)

    def _eval_const_str_expr(self, node: ast.AST) -> Optional[str]:
        return eval_const_str_expr(self, node)

    def _is_truthy_constant_expr(self, node: ast.AST) -> bool:
        return is_truthy_constant_expr(self, node)

    def _is_sys_modules_expr(self, node: ast.AST) -> bool:
        return self._resolve_symbol_expr(node) == "sys.modules"

    def _is_namespace_expr(self, node: ast.AST) -> bool:
        return is_namespace_expr(self, node)

    def _has_traversal_in_node(self, node: ast.AST) -> bool:
        return has_traversal_in_node(self, node)

    def _is_grant_or_snapshot_expr(self, node: ast.AST) -> bool:
        return is_grant_or_snapshot_expr(self, node)

    def _find_literal_env_token_in_node(self, node: ast.AST) -> Optional[str]:
        return find_literal_env_token_in_node(self, node)

    def _check_import_module_call(self, node: ast.Call) -> None:
        check_import_module_call(self, node)

    def _check_subprocess_call(self, symbol: str, attr: str, node: ast.Call) -> None:
        check_subprocess_call(self, symbol, attr, node)

    def _check_yaml_call(self, attr: str, node: ast.Call) -> None:
        check_yaml_call(self, attr, node)

    def _check_path_traversal_args(self, symbol: str, node: ast.Call) -> None:
        check_path_traversal_args(self, symbol, node)

    def _check_literal_env_path_args(self, symbol: str, node: ast.Call) -> None:
        check_literal_env_path_args(self, symbol, node)

    def _visit_with_self_validator_off(self, check_fn: Any, node: ast.AST) -> Any:
        prev = self.is_self_validator
        self.is_self_validator = False
        try:
            return check_fn(self, node)
        finally:
            self.is_self_validator = prev

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._bind_assignment_target(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._bind_assignment_target(node.target, node.value)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if not isinstance(node.target, ast.Name):
            _sql_safe.track_sql_subscript_target(self, node.target)
            self.generic_visit(node)
            return
        update_sql_taint_augassign(self, node.target.id, node.op, node.value)
        _sql_safe.update_sql_safety_augassign(self, node.target.id, node.op, node.value)
        for m in (self._const_str_vars, self._const_truthy_vars, self._symbol_aliases):
            m.pop(node.target.id, None)
        self._const_falsy_vars.discard(node.target.id)
        self.generic_visit(node)

    def visit_Delete(self, node: ast.Delete) -> None:
        for target in node.targets:
            for sub in ast.walk(target):
                if isinstance(sub, ast.Name):
                    self._clear_bound_name_state(sub.id)
        self.generic_visit(node)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self._bind_assignment_target(node.target, node.value)
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        _sql_flow.visit_if_sql_safe(self, node)

    def visit_For(self, node: ast.For | ast.AsyncFor) -> None:
        _sql_flow.visit_for_sql_safe(self, node)

    visit_AsyncFor = visit_For

    def visit_While(self, node: ast.While) -> None:
        _sql_flow.visit_while_sql_safe(self, node)

    def visit_Try(self, node: ast.AST) -> None:
        _sql_flow.visit_try_sql_safe(self, node)

    visit_TryStar = visit_Try

    def visit_With(self, node: ast.With | ast.AsyncWith) -> None:
        _sql_flow.visit_with_sql_safe(self, node)

    visit_AsyncWith = visit_With

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if not check_binop_node(self, node):
            self.generic_visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        if not self.is_test_file and not self.is_self_validator:
            combined = self._eval_const_str_expr(node)
            if combined and (self._TOK_PYTEST_CUR in combined or self._TOK_NK_SANDBOX in combined):
                self._emit_gaming_violation(
                    "SAST-GAMING-D01",
                    node,
                    f"Test or sandbox environment f-string '{combined}' detected.",
                )
                return
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        check_constant_node(self, node)
        self.generic_visit(node)

    def _check_bare_dangerous_name(self, node: ast.Name) -> None:
        if (
            isinstance(node.ctx, ast.Load)
            and id(node) not in self._direct_call_func_ids
            and node.id in _BARE_DANGEROUS_NAMES
        ):
            if not (node.id in ("eval", "compile") and self._is_param_in_scope(node.id)):
                self._emit_sast(
                    node.id,
                    node,
                    f"Unsafe standalone reference to dangerous builtin '{node.id}' detected.",
                )

    def visit_Name(self, node: ast.Name) -> None:
        self._check_bare_dangerous_name(node)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        self._visit_with_self_validator_off(check_subscript_node, node)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self._visit_with_self_validator_off(check_attribute_node, node)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for expr in (
            *node.decorator_list,
            *node.bases,
            *node.keywords,
            *getattr(node, "type_params", ()),
        ):
            self.visit(expr)
        visit_with_lexical_scope(self, set(), node.body)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for expr in (*node.args.defaults, *getattr(node.args, "kw_defaults", ())):
            if expr is not None:
                self.visit(expr)
        visit_with_lexical_scope(self, collect_param_names(node.args), node.body)

    def _visit_func_common(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if not self.is_test_file and node.name == self._TOK_FIXTURE_FN:
            self._emit_gaming_violation(
                "SAST-GAMING-D03",
                node,
                f"Prohibited sandbox fixture helper function '{node.name}' detected.",
            )
        visit_function_header(self, node)
        visit_with_lexical_scope(self, collect_param_names(node.args), node.body)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func_common(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func_common(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        self._visit_with_self_validator_off(check_compare_node, node)
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        check_import_node(self, node)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._visit_with_self_validator_off(check_import_from_node, node)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        _sql_safe.track_sql_container_call(self, node)
        func = node.func
        resolved = self._resolve_symbol_expr(func)
        handled_mock, handled_gaming = (
            check_call_resolved(self, node, func, resolved) if resolved else (False, False)
        )
        if isinstance(func, ast.Attribute):
            check_call_attribute(self, node, func, handled_mock, handled_gaming)
        self._direct_call_func_ids.add(id(func))
        try:
            self.generic_visit(node)
        finally:
            self._direct_call_func_ids.discard(id(func))


__all__ = [
    "DANGEROUS_LOOKUP_SYMS",
    "DANGEROUS_MODULES",
    "FRAME_ATTRS",
    "GRANT_SNAPSHOT_NAMES",
    "MOCK_SYMBOLS",
    "MRO_EVASION_ATTRS",
    "PATH_CTORS",
    "SASTConstructChecker",
    "SUBPROCESS_CALLS",
    "SUSPICIOUS_HARDCODED_TOKENS",
    "TOK_EXT_PROJ",
    "TOK_FIXTURE_FN",
    "TOK_NK_SANDBOX",
    "TOK_PYTEST_CUR",
    "check_attribute_node",
    "check_binop_node",
    "check_compare_node",
    "check_constant_node",
    "check_import_from_node",
    "check_import_node",
    "check_subscript_node",
    "is_grant_or_snapshot_expr",
    "is_namespace_expr",
]
