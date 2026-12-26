# [ROLE]: Deterministic lexical scope integrity checker for del/if merges and global/nonlocal.
"""Controllo deterministico integrita scope lessicale, branch del/if e global/nonlocal."""

from __future__ import annotations

import ast
import builtins
from typing import Any, List, Optional, Sequence, Set, Tuple

from _internal.ast_guard_validator import GuardViolation, ViolationType
from _internal.ast_guard_validator.signature_collector import (
    collect_func_local_bindings,
    collect_module_global_bindings,
    extract_deleted_names,
    extract_pattern_bindings,
    extract_target_names,
)

MODULE_DUNDERS: Set[str] = {
    "__name__",
    "__doc__",
    "__file__",
    "__package__",
    "__loader__",
    "__spec__",
    "__annotations__",
    "__builtins__",
    "__cached__",
}


def push_scope_frames(
    checker: Any,
    local_scope: Set[str],
    is_class: bool = False,
    all_bindings: Optional[Set[str]] = None,
    future_locals: Optional[Set[str]] = None,
    global_decls: Optional[Set[str]] = None,
    nonlocal_decls: Optional[Set[str]] = None,
) -> None:
    """Aggiunge un frame completo allo stack scope di ScopeIntegrityChecker."""
    checker.scope_stack.append(local_scope)
    checker.deleted_stack.append(set())
    checker.scope_is_class.append(is_class)
    checker.scope_all_bindings.append(set(local_scope) if all_bindings is None else all_bindings)
    checker.scope_future_locals.append(set() if future_locals is None else future_locals)
    checker.scope_global_decls.append(set() if global_decls is None else global_decls)
    checker.scope_nonlocal_decls.append(set() if nonlocal_decls is None else nonlocal_decls)


def register_shared_decl_in_scope(checker: Any, names: Sequence[str], is_global: bool) -> None:
    """Registra dichiarazioni global o nonlocal nel frame corrente."""
    decls = checker.scope_global_decls if is_global else checker.scope_nonlocal_decls
    for name in names:
        if decls:
            decls[-1].add(name)
        checker.scope_stack[-1].add(name)
        checker.deleted_stack[-1].discard(name)
        if checker.scope_future_locals:
            checker.scope_future_locals[-1].discard(name)


def bind_name_with_shared_decls(checker: Any, name: str) -> None:
    """Registra il binding di name nello scope corrente e nei frame global/nonlocal dichiarati."""
    checker.scope_stack[-1].add(name)
    checker.deleted_stack[-1].discard(name)
    if checker.scope_future_locals:
        checker.scope_future_locals[-1].discard(name)
    if len(checker.scope_stack) <= 1:
        return
    if checker.scope_global_decls and name in checker.scope_global_decls[-1]:
        checker.scope_stack[0].add(name)
        checker.deleted_stack[0].discard(name)
        checker.scope_all_bindings[0].add(name)
    elif checker.scope_nonlocal_decls and name in checker.scope_nonlocal_decls[-1]:
        for idx in range(len(checker.scope_stack) - 2, 0, -1):
            if checker.scope_is_class[idx]:
                continue
            if (
                name in checker.scope_all_bindings[idx]
                or name in checker.scope_stack[idx]
                or idx == 1
            ):
                checker.scope_stack[idx].add(name)
                checker.deleted_stack[idx].discard(name)
                checker.scope_future_locals[idx].discard(name)
                break


def visit_func_annotations_impl(
    checker: Any, node: ast.FunctionDef | ast.AsyncFunctionDef, type_params: Set[str]
) -> None:
    """Visita le annotazioni di parametri e ritorno se __future__.annotations non e attivo."""
    if checker._has_future_annotations:
        return
    if type_params:
        checker._push_scope(set(type_params))
    try:
        for arg in getattr(node.args, "posonlyargs", []) + node.args.args + node.args.kwonlyargs:
            if arg.annotation is not None:
                checker.visit(arg.annotation)
        for var_arg in (node.args.vararg, node.args.kwarg):
            if var_arg and var_arg.annotation is not None:
                checker.visit(var_arg.annotation)
        if node.returns is not None:
            checker.visit(node.returns)
    finally:
        if type_params:
            checker._pop_scope()


def stmts_terminate(stmts: Sequence[ast.stmt]) -> bool:
    """True se il blocco di statement termina sempre il controllo lineare."""
    for stmt in stmts:
        if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
            return True
        if (
            isinstance(stmt, ast.If)
            and stmt.orelse
            and stmts_terminate(stmt.body)
            and stmts_terminate(stmt.orelse)
        ):
            return True
        if type(stmt).__name__ in ("Try", "TryStar"):
            handlers, finalbody = getattr(stmt, "handlers", ()), getattr(stmt, "finalbody", ())
            if finalbody and stmts_terminate(finalbody):
                return True
            if (
                (
                    stmts_terminate(getattr(stmt, "body", ()))
                    or stmts_terminate(getattr(stmt, "orelse", ()))
                )
                and handlers
                and all(stmts_terminate(h.body) for h in handlers)
            ):
                return True
    return False


def _snapshot_scope_frames(checker: Any) -> Tuple[List[Set[str]], List[Set[str]], List[Set[str]]]:
    return (
        [set(s) for s in checker.scope_stack],
        [set(d) for d in checker.deleted_stack],
        [set(f) for f in checker.scope_future_locals],
    )


def _restore_scope_frames(
    checker: Any, snap: Tuple[List[Set[str]], List[Set[str]], List[Set[str]]]
) -> None:
    scopes, deleted, futures = snap
    checker.scope_stack, checker.deleted_stack, checker.scope_future_locals = (
        [set(s) for s in scopes],
        [set(d) for d in deleted],
        [set(f) for f in futures],
    )


def _merge_scope_snapshots(
    checker: Any, snaps: Sequence[Tuple[List[Set[str]], List[Set[str]], List[Set[str]]]]
) -> None:
    if not snaps:
        return
    depth = min(len(s[0]) for s in snaps)
    for idx in range(depth):
        merged_del = set.intersection(*(s[1][idx] for s in snaps))
        checker.deleted_stack[idx] = merged_del
        checker.scope_stack[idx] = set.union(*(s[0][idx] for s in snaps)) - merged_del
        checker.scope_future_locals[idx] = set.intersection(*(s[2][idx] for s in snaps))


def visit_if_with_branch_merge(checker: Any, node: ast.If) -> None:
    """Visita un nodo ast.If isolando binding e cancellazioni del tra rami if/else."""
    checker.visit(node.test)
    if not checker.scope_stack:
        for stmt in (*node.body, *node.orelse):
            checker.visit(stmt)
        return
    pre_snap = _snapshot_scope_frames(checker)
    for stmt in node.body:
        checker.visit(stmt)
    body_snap, body_term = _snapshot_scope_frames(checker), stmts_terminate(node.body)
    _restore_scope_frames(checker, pre_snap)
    for stmt in node.orelse:
        checker.visit(stmt)
    else_snap, else_term = (
        _snapshot_scope_frames(checker),
        (stmts_terminate(node.orelse) if node.orelse else False),
    )
    if body_term and not else_term:
        _restore_scope_frames(checker, else_snap)
        return
    if else_term and not body_term:
        _restore_scope_frames(checker, body_snap)
        return
    _merge_scope_snapshots(checker, (body_snap, else_snap))


def _is_unguarded_wildcard_case(case: Any) -> bool:
    if getattr(case, "guard", None) is not None:
        return False
    pat = getattr(case, "pattern", None)
    return type(pat).__name__ == "MatchAs" and getattr(pat, "pattern", None) is None


def _visit_match_case_branch(
    checker: Any,
    case: Any,
    pre_snap: Tuple[List[Set[str]], List[Set[str]], List[Set[str]]],
) -> Tuple[Optional[Tuple[List[Set[str]], List[Set[str]], List[Set[str]]]], bool]:
    _restore_scope_frames(checker, pre_snap)
    pattern_bindings: Set[str] = set()
    extract_pattern_bindings(case.pattern, pattern_bindings)
    for pb in pattern_bindings:
        checker._bind_name_in_current_scope(pb)
    if case.guard:
        checker.visit(case.guard)
    for stmt in case.body:
        checker.visit(stmt)
    snap = None if stmts_terminate(case.body) else _snapshot_scope_frames(checker)
    return snap, _is_unguarded_wildcard_case(case)


def _visit_match_cases_isolated(checker: Any, node: Any) -> None:
    pre_snap = _snapshot_scope_frames(checker)
    live_snaps: List[Tuple[List[Set[str]], List[Set[str]], List[Set[str]]]] = []
    has_catchall = False
    for case in node.cases:
        snap, is_catchall = _visit_match_case_branch(checker, case, pre_snap)
        if snap is not None:
            live_snaps.append(snap)
        has_catchall = has_catchall or is_catchall
    if not has_catchall:
        live_snaps.append(pre_snap)
    _merge_scope_snapshots(checker, live_snaps) if live_snaps else _restore_scope_frames(
        checker, pre_snap
    )


def visit_match_impl(checker: Any, node: Any) -> None:
    """Visita pattern e body di match/case Python 3.10+ con isolamento dei rami."""
    checker.visit(node.subject)
    if checker.scope_stack:
        _visit_match_cases_isolated(checker, node)
        return
    for case in node.cases:
        pattern_bindings: Set[str] = set()
        extract_pattern_bindings(case.pattern, pattern_bindings)
        for pb in pattern_bindings:
            checker._bind_name_in_current_scope(pb)
        if case.guard:
            checker.visit(case.guard)
        for stmt in case.body:
            checker.visit(stmt)


def visit_type_alias_impl(checker: Any, node: Any) -> None:
    """Registra i type alias PEP 695 e relativi type_params."""
    if hasattr(node, "name"):
        if isinstance(node.name, ast.Name):
            checker._bind_name_in_current_scope(node.name.id)
        elif isinstance(node.name, str):
            checker._bind_name_in_current_scope(node.name)
    for tp in getattr(node, "type_params", []):
        if hasattr(tp, "name"):
            checker._bind_name_in_current_scope(tp.name)
    if hasattr(node, "value"):
        checker.visit(node.value)


def visit_comprehension_common_impl(
    checker: Any, generators: List[ast.comprehension], visit_elts_fn: Any
) -> None:
    """Gestisce lo scope isolato di comprehension e generator expression."""
    if generators:
        checker.visit(generators[0].iter)
    comp_scope: Set[str] = set()
    checker._push_scope(comp_scope)
    checker._comp_depth += 1
    try:
        for idx, gen in enumerate(generators):
            if idx > 0:
                checker.visit(gen.iter)
            extract_target_names(gen.target, comp_scope)
            for if_expr in gen.ifs:
                checker.visit(if_expr)
        visit_elts_fn()
    finally:
        checker._comp_depth -= 1
        checker._pop_scope()


def visit_named_expr_impl(checker: Any, node: ast.NamedExpr) -> None:
    """Gestisce il walrus operator propagando il binding fuori dalle comprehension."""
    checker.visit(node.value)
    if not isinstance(node.target, ast.Name):
        return
    name = node.target.id
    checker._bind_name_in_current_scope(name)
    if checker._comp_depth > 0:
        target_idx = max(0, len(checker.scope_stack) - 1 - checker._comp_depth)
        checker.scope_stack[target_idx].add(name)
        checker.deleted_stack[target_idx].discard(name)
        if target_idx < len(checker.scope_future_locals):
            checker.scope_future_locals[target_idx].discard(name)
        if (
            checker.scope_global_decls
            and target_idx < len(checker.scope_global_decls)
            and name in checker.scope_global_decls[target_idx]
        ):
            checker.scope_stack[0].add(name)
            checker.deleted_stack[0].discard(name)
            checker.scope_all_bindings[0].add(name)


def _visit_except_handler_impl(checker: Any, node: ast.ExceptHandler) -> None:
    if node.type:
        checker.visit(node.type)
    had_state: Optional[Tuple[bool, bool, bool]] = None
    if node.name and checker.scope_stack:
        had_state = _capture_except_name_state(checker, node.name)
        checker._bind_name_in_current_scope(node.name)
    for stmt in node.body:
        checker.visit(stmt)
    if node.name and had_state is not None:
        _restore_except_name_state(checker, node.name, had_state)


def _capture_except_name_state(checker: Any, name: str) -> Tuple[bool, bool, bool]:
    return (
        name in checker.scope_stack[-1],
        bool(checker.deleted_stack and name in checker.deleted_stack[-1]),
        bool(checker.scope_future_locals and name in checker.scope_future_locals[-1]),
    )


def _restore_except_name_state(checker: Any, name: str, had_state: Tuple[bool, bool, bool]) -> None:
    if had_state[0] or not checker.scope_stack:
        return
    checker.scope_stack[-1].discard(name)
    if had_state[1] and checker.deleted_stack:
        checker.deleted_stack[-1].add(name)
    if had_state[2] and checker.scope_future_locals:
        checker.scope_future_locals[-1].add(name)


def _visit_class_bases_with_type_params(checker: Any, node: ast.ClassDef) -> Set[str]:
    type_param_names = {tp.name for tp in getattr(node, "type_params", []) if hasattr(tp, "name")}
    if type_param_names:
        checker._push_scope(set(type_param_names))
    try:
        for expr in (*node.bases, *node.keywords):
            checker.visit(expr)
    finally:
        if type_param_names:
            checker._pop_scope()
    return type_param_names


class ScopeIntegrityChecker(ast.NodeVisitor):
    """Verifica che ogni variabile in lettura sia definita, non cancellata e non UnboundLocal."""

    def __init__(self, global_names: Set[str]) -> None:
        self.global_names = set(global_names) | MODULE_DUNDERS
        self.builtins_set = set(dir(builtins))
        self.scope_stack: List[Set[str]] = [set(self.global_names)]
        self.deleted_stack: List[Set[str]] = [set()]
        self.scope_is_class: List[bool] = [False]
        self.scope_all_bindings: List[Set[str]] = [set(self.global_names)]
        self.scope_future_locals: List[Set[str]] = [set()]
        self.scope_global_decls: List[Set[str]] = [set()]
        self.scope_nonlocal_decls: List[Set[str]] = [set()]
        self._comp_depth: int = 0
        self._has_future_annotations: bool = False
        self.violations: List[GuardViolation] = []

    def visit_Module(self, node: ast.Module) -> None:
        self.scope_all_bindings[0].update(collect_module_global_bindings(node))
        self.generic_visit(node)

    def _current_visible_names(self) -> Set[str]:
        names: Set[str] = set(self.builtins_set)
        last_idx = len(self.scope_stack) - 1
        for idx, s in enumerate(self.scope_stack):
            if idx < last_idx and self.scope_is_class[idx]:
                continue
            names.update(s)
            if idx < last_idx and idx < len(self.scope_all_bindings):
                names.update(self.scope_all_bindings[idx])
        return (names - self.deleted_stack[-1]) if self.deleted_stack else names

    def _bind_name_in_current_scope(self, name: str) -> None:
        bind_name_with_shared_decls(self, name)

    def _bind_target_names_in_current_scope(self, target_node: ast.AST) -> None:
        bound: Set[str] = set()
        self._extract_target_names(target_node, bound)
        for b_name in bound:
            self._bind_name_in_current_scope(b_name)

    def _visit_and_bind_target(self, target_node: ast.AST) -> None:
        if isinstance(target_node, (ast.Subscript, ast.Attribute)):
            self.visit(target_node)
        elif isinstance(target_node, (ast.Tuple, ast.List)):
            for elt in target_node.elts:
                self._visit_and_bind_target(elt)
        elif isinstance(target_node, ast.Starred):
            self._visit_and_bind_target(target_node.value)
        else:
            self._bind_target_names_in_current_scope(target_node)

    def _visit_and_delete_target(self, target_node: ast.AST) -> None:
        if isinstance(target_node, (ast.Subscript, ast.Attribute)):
            self.visit(target_node)
        elif isinstance(target_node, (ast.Tuple, ast.List)):
            for elt in target_node.elts:
                self._visit_and_delete_target(elt)
        else:
            deleted_names: Set[str] = set()
            self._extract_deleted_names(target_node, deleted_names)
            for d_name in deleted_names:
                self.scope_stack[-1].discard(d_name)
                self.deleted_stack[-1].add(d_name)

    def _extract_deleted_names(self, node: ast.AST, out: Set[str]) -> None:
        extract_deleted_names(node, out)

    def visit_Delete(self, node: ast.Delete) -> None:
        for target in node.targets:
            self._visit_and_delete_target(target)

    def visit_If(self, node: ast.If) -> None:
        visit_if_with_branch_merge(self, node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        for t in node.targets:
            self._visit_and_bind_target(t)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.annotation and not self._has_future_annotations:
            self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)
            self._visit_and_bind_target(node.target)

    def _record_undef(self, sym: str, node: ast.AST, message: str) -> None:
        self.violations.append(
            GuardViolation(
                violation_type=ViolationType.UNDEFINED_NAME,
                symbol_name=sym,
                line_number=node.lineno,
                column=node.col_offset,
                message=message,
            )
        )

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if isinstance(node.target, ast.Name):
            is_future = bool(
                self.scope_future_locals and node.target.id in self.scope_future_locals[-1]
            )
            if (
                node.target.id in self.deleted_stack[-1]
                or is_future
                or node.target.id not in self._current_visible_names()
            ):
                self._record_undef(
                    node.target.id,
                    node,
                    (
                        f"Undefined or deleted name '{node.target.id}' "
                        "referenced in augmented assignment."
                    ),
                )
        else:
            self.visit(node.target)
        self.visit(node.value)
        if isinstance(node.target, ast.Name):
            self._bind_name_in_current_scope(node.target.id)

    def _visit_for_common(self, node: ast.For | ast.AsyncFor) -> None:
        self.visit(node.iter)
        self._visit_and_bind_target(node.target)
        for stmt in (*node.body, *node.orelse):
            self.visit(stmt)

    def visit_For(self, node: ast.For) -> None:
        self._visit_for_common(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._visit_for_common(node)

    def _visit_with_common(self, node: ast.With | ast.AsyncWith) -> None:
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars:
                self._visit_and_bind_target(item.optional_vars)
        for stmt in node.body:
            self.visit(stmt)

    def visit_With(self, node: ast.With) -> None:
        self._visit_with_common(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._visit_with_common(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        _visit_except_handler_impl(self, node)

    def _push_scope(
        self,
        local_scope: Set[str],
        is_class: bool = False,
        all_bindings: Set[str] | None = None,
        future_locals: Set[str] | None = None,
        global_decls: Set[str] | None = None,
        nonlocal_decls: Set[str] | None = None,
    ) -> None:
        push_scope_frames(
            self,
            local_scope,
            is_class=is_class,
            all_bindings=all_bindings,
            future_locals=future_locals,
            global_decls=global_decls,
            nonlocal_decls=nonlocal_decls,
        )

    def _pop_scope(self) -> None:
        for st in (
            self.scope_nonlocal_decls,
            self.scope_global_decls,
            self.scope_future_locals,
            self.scope_all_bindings,
            self.scope_is_class,
            self.deleted_stack,
            self.scope_stack,
        ):
            st.pop()

    def _collect_signature_params(self, args: ast.arguments, scope: Set[str]) -> None:
        scope.update(
            arg.arg for arg in getattr(args, "posonlyargs", []) + args.args + args.kwonlyargs
        )
        scope.update(va.arg for va in (args.vararg, args.kwarg) if va)

    def _visit_func_annotations(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef, type_params: Set[str]
    ) -> None:
        visit_func_annotations_impl(self, node, type_params)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for d in (*node.args.defaults, *getattr(node.args, "kw_defaults", [])):
            if d is not None:
                self.visit(d)
        local_scope: Set[str] = set()
        self._collect_signature_params(node.args, local_scope)
        self._push_scope(local_scope)
        try:
            self.visit(node.body)
        finally:
            self._pop_scope()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for expr in node.decorator_list:
            self.visit(expr)
        type_param_names = _visit_class_bases_with_type_params(self, node)
        self._bind_name_in_current_scope(node.name)
        g_decls, nl_decls = set(), set()
        collect_func_local_bindings(
            list(node.body), set(), declared_globals=g_decls, declared_nonlocals=nl_decls
        )
        self._push_scope(
            set(type_param_names), is_class=True, global_decls=g_decls, nonlocal_decls=nl_decls
        )
        try:
            for child in node.body:
                self.visit(child)
        finally:
            self._pop_scope()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._process_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._process_func(node)

    def _process_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for expr in (
            *node.decorator_list,
            *(
                d
                for d in (*node.args.defaults, *getattr(node.args, "kw_defaults", []))
                if d is not None
            ),
        ):
            self.visit(expr)
        type_param_names = {
            tp.name for tp in getattr(node, "type_params", []) if hasattr(tp, "name")
        }
        self._visit_func_annotations(node, type_param_names)
        self._bind_name_in_current_scope(node.name)
        local_scope = set(type_param_names)
        self._collect_signature_params(node.args, local_scope)
        all_func_bindings, declared_shared, g_decls, nl_decls = (
            set(local_scope),
            set(),
            set(),
            set(),
        )
        collect_func_local_bindings(
            node.body,
            all_func_bindings,
            declared_shared,
            declared_globals=g_decls,
            declared_nonlocals=nl_decls,
        )
        local_scope.update(declared_shared)
        self._push_scope(
            local_scope,
            all_bindings=all_func_bindings,
            future_locals=all_func_bindings - local_scope,
            global_decls=g_decls,
            nonlocal_decls=nl_decls,
        )
        try:
            for child in node.body:
                self.visit(child)
        finally:
            self._pop_scope()

    def visit_Global(self, node: ast.Global) -> None:
        register_shared_decl_in_scope(self, node.names, is_global=True)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        register_shared_decl_in_scope(self, node.names, is_global=False)

    def _extract_target_names(self, node: ast.AST, target_set: Set[str]) -> None:
        extract_target_names(node, target_set)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname or alias.name
            self._bind_name_in_current_scope(name)
            self._bind_name_in_current_scope(name.split(".")[0])

    def _mark_future_annotations(self, node: ast.ImportFrom) -> None:
        if node.module == "__future__" and any(alias.name == "annotations" for alias in node.names):
            self._has_future_annotations = True

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._mark_future_annotations(node)
        for alias in node.names:
            self._bind_name_in_current_scope(alias.asname or alias.name)

    def visit_Match(self, node: Any) -> None:
        visit_match_impl(self, node)

    def visit_TypeAlias(self, node: Any) -> None:
        visit_type_alias_impl(self, node)

    def _visit_comprehension_common(
        self, generators: List[ast.comprehension], visit_elts_fn: Any
    ) -> None:
        visit_comprehension_common_impl(self, generators, visit_elts_fn)

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension_common(node.generators, lambda: self.visit(node.elt))

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension_common(node.generators, lambda: self.visit(node.elt))

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension_common(node.generators, lambda: self.visit(node.elt))

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension_common(
            node.generators, lambda: (self.visit(node.key), self.visit(node.value))
        )

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        visit_named_expr_impl(self, node)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            if self.deleted_stack and node.id in self.deleted_stack[-1]:
                self._record_undef(
                    node.id,
                    node,
                    f"Variable '{node.id}' referenced after 'del {node.id}' without re-binding.",
                )
            elif self.scope_future_locals and node.id in self.scope_future_locals[-1]:
                self._record_undef(
                    node.id,
                    node,
                    f"Local variable '{node.id}' referenced before assignment (UnboundLocalError).",
                )
            elif node.id not in self._current_visible_names():
                self._record_undef(
                    node.id,
                    node,
                    f"Undefined name '{node.id}' referenced without import or local binding.",
                )
        self.generic_visit(node)


__all__ = [
    "MODULE_DUNDERS",
    "ScopeIntegrityChecker",
    "bind_name_with_shared_decls",
    "push_scope_frames",
    "register_shared_decl_in_scope",
    "stmts_terminate",
    "visit_comprehension_common_impl",
    "visit_func_annotations_impl",
    "visit_if_with_branch_merge",
    "visit_match_impl",
    "visit_named_expr_impl",
    "visit_type_alias_impl",
]
