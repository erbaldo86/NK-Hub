# [ROLE]: AST signature, class, and re-export collector with staging-overlay re-exports.
"""Collector AST per firme/classi/re-export e helper overlay staging su produzione."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

from _internal.ast_guard_validator import (
    FunctionSignatureSnapshot,
    _iter_top_level_import_from,
    _normalize_type_ast_node,
)
from _internal.ast_guard_validator.overlay_scan_resolver import (  # noqa: F401
    _DEFAULT_ROOT_CANDIDATES,
    _SCAN_ROOT_DIRS,
    _add_prod_py_tree,
    _add_stg_py_tree,
    _check_overlay_scan_roots,
    _collect_all_overlay,
    _infer_lane_prod_root,
    _is_dast_snapshot_root,
    _iter_py_entries,
    _merge_existing_overlay_target,
    _merge_subpath_py_overlay,
    _norm_rel,
    _resolve_base_prod_root,
    _resolve_explicit_overlay_roots,
    _resolve_single_overlay_target,
    is_deleted_rel_path,
    load_deleted_manifest_set,
    resolve_overlay_roots,
    resolve_overlay_scan_files,
)

try:
    from _internal.nk_common.catalog import (
        extract_lazy_export_specs,
        group_lazy_exports_by_module,
        resolve_dotted_module_file,
    )
except ImportError:  # pragma: no cover
    import _internal.nk_common as _nk_common_pkg

    _stg_common_dir = str(Path(__file__).resolve().parent.parent / "nk_common")
    if hasattr(_nk_common_pkg, "__path__") and _stg_common_dir not in _nk_common_pkg.__path__:
        _nk_common_pkg.__path__.insert(0, _stg_common_dir)
    from _internal.nk_common.catalog import (
        extract_lazy_export_specs,
        group_lazy_exports_by_module,
        resolve_dotted_module_file,
    )


def extract_deleted_names(node: ast.AST, out: Set[str]) -> None:
    """Estrae i nomi semplici destinati a cancellazione tramite del."""
    if isinstance(node, ast.Name):
        out.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            extract_deleted_names(elt, out)


def extract_target_names(node: ast.AST, target_set: Set[str]) -> None:
    """Estrae i nomi assegnati da target singoli, tuple, liste o starred."""
    if isinstance(node, ast.Name):
        target_set.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            extract_target_names(elt, target_set)
    elif isinstance(node, ast.Starred):
        extract_target_names(node.value, target_set)


def extract_pattern_bindings(pattern: Any, bindings: Set[str]) -> None:
    """Estrae i nomi associati nei pattern Python 3.10+ match/case."""
    if pattern is None:
        return
    p_type = type(pattern).__name__
    if p_type == "MatchAs":
        if getattr(pattern, "name", None):
            bindings.add(pattern.name)
        if getattr(pattern, "pattern", None):
            extract_pattern_bindings(pattern.pattern, bindings)
    elif p_type == "MatchStar" and getattr(pattern, "name", None):
        bindings.add(pattern.name)
    elif p_type == "MatchMapping":
        for p in getattr(pattern, "patterns", []):
            extract_pattern_bindings(p, bindings)
        if getattr(pattern, "rest", None):
            bindings.add(pattern.rest)
    elif p_type in ("MatchClass", "MatchSequence", "MatchOr"):
        for p in getattr(pattern, "patterns", []) + (
            getattr(pattern, "kwd_patterns", []) if p_type == "MatchClass" else []
        ):
            extract_pattern_bindings(p, bindings)


def _collect_walrus_in_comprehension(comp_node: ast.AST, local_scope: Set[str]) -> None:
    stack: List[ast.AST] = list(ast.iter_child_nodes(comp_node))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(cur, ast.NamedExpr):
            extract_target_names(cur.target, local_scope)
        stack.extend(ast.iter_child_nodes(cur))


def _record_match_or_with_bindings(child: ast.AST, local_scope: Set[str]) -> bool:
    if isinstance(child, (ast.With, ast.AsyncWith)):
        for item in child.items:
            if item.optional_vars:
                extract_target_names(item.optional_vars, local_scope)
        return True
    if type(child).__name__ == "Match":
        for case in getattr(child, "cases", []):
            extract_pattern_bindings(getattr(case, "pattern", None), local_scope)
        return True
    return False


def _record_shared_decl(
    child: ast.AST,
    local_scope: Set[str],
    declared_shared: Optional[Set[str]],
    declared_globals: Optional[Set[str]],
    declared_nonlocals: Optional[Set[str]],
) -> None:
    extra = declared_globals if isinstance(child, ast.Global) else declared_nonlocals
    for name in getattr(child, "names", ()):
        local_scope.add(name)
        if declared_shared is not None:
            declared_shared.add(name)
        if extra is not None:
            extra.add(name)


def _record_import_binding(child: ast.AST, out: Set[str]) -> None:
    if isinstance(child, ast.Import):
        for alias in child.names:
            name = alias.asname or alias.name
            out.update((name, name.split(".")[0]))
    elif isinstance(child, ast.ImportFrom):
        out.update(alias.asname or alias.name for alias in child.names)


def _record_stmt_binding(child: ast.AST, out: Set[str], *, check_ann_val: bool = False) -> None:
    if isinstance(child, ast.Assign):
        for t in child.targets:
            extract_target_names(t, out)
    elif isinstance(child, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
        if not check_ann_val or not isinstance(child, ast.AnnAssign) or child.value is not None:
            extract_target_names(child.target, out)
    elif isinstance(child, (ast.For, ast.AsyncFor)):
        extract_target_names(child.target, out)
    elif isinstance(child, ast.ExceptHandler) and child.name:
        out.add(child.name)
    elif isinstance(child, (ast.Import, ast.ImportFrom)):
        _record_import_binding(child, out)
    elif check_ann_val and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        out.add(child.name)


def collect_func_local_bindings(
    nodes: List[ast.stmt],
    local_scope: Set[str],
    declared_shared: Optional[Set[str]] = None,
    declared_globals: Optional[Set[str]] = None,
    declared_nonlocals: Optional[Set[str]] = None,
) -> None:
    """Raccoglie i simboli locali della funzione senza scendere in funzioni o classi annidate."""
    stack: List[ast.AST] = list(nodes)
    while stack:
        child = stack.pop()
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            local_scope.add(child.name)
            continue
        if isinstance(child, ast.Lambda):
            continue
        if isinstance(child, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            _collect_walrus_in_comprehension(child, local_scope)
            continue
        if not _record_match_or_with_bindings(child, local_scope):
            if isinstance(child, (ast.Global, ast.Nonlocal)):
                _record_shared_decl(
                    child, local_scope, declared_shared, declared_globals, declared_nonlocals
                )
            else:
                _record_stmt_binding(child, local_scope)
        stack.extend(ast.iter_child_nodes(child))


def _iter_same_scope_nodes(stmts: Sequence[ast.stmt]) -> List[ast.AST]:
    out, stack = [], list(stmts)
    while stack:
        cur = stack.pop()
        out.append(cur)
        if not isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(cur))
    return out


def collect_module_global_bindings(tree: ast.AST) -> Set[str]:
    """Individua nomi dichiarati global e assegnati in funzioni/classi per visibilita cross-func."""
    globals_bound: Set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        g_decls: Set[str] = set()
        collect_func_local_bindings(list(node.body), set(), declared_globals=g_decls)
        if not g_decls:
            continue
        strictly_assigned: Set[str] = set()
        for sub in _iter_same_scope_nodes(node.body):
            if not _record_match_or_with_bindings(sub, strictly_assigned):
                _record_stmt_binding(sub, strictly_assigned, check_ann_val=True)
        globals_bound.update(g_decls & strictly_assigned)
    return globals_bound


def _accessor_role_from_decorators(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    for dec in node.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "property":
            return "property"
        if isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter", "getter"):
            return dec.attr
    return ""


def _resolve_signature_key(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    current_class: Optional[str],
    existing: Dict[str, FunctionSignatureSnapshot],
) -> str:
    base_key, role = (
        (f"{current_class}.{node.name}" if current_class else node.name),
        _accessor_role_from_decorators(node),
    )
    if role in ("setter", "deleter"):
        return f"{base_key}[{role}]"
    return f"{base_key}[getter]" if (role == "getter" and base_key in existing) else base_key


class SignatureCollector(ast.NodeVisitor):
    """Raccoglie firme delle funzioni, classi, basi ereditarie e nomi globali di modulo."""

    def __init__(self) -> None:
        self.signatures, self.classes, self.class_bases = {}, set(), {}
        self.current_class, self.function_depth = None, 0
        self.imported_names, self.defined_globals = set(), set()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if self.function_depth == 0:
            self.classes.add(node.name)
            cls_key = f"{self.current_class}.{node.name}" if self.current_class else node.name
            self.class_bases[cls_key] = (
                []
                if getattr(self, "skip_unparse", False)
                else [_normalize_type_ast_node(b) for b in node.bases]
            )
            self.defined_globals.add(node.name)
            self.defined_globals.update(
                tp.name for tp in getattr(node, "type_params", []) if hasattr(tp, "name")
            )
        prev_class, self.current_class = self.current_class, node.name
        self.generic_visit(node)
        self.current_class = prev_class

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname or alias.name
            self.imported_names.add(name.split(".")[0])
            if self.function_depth == 0:
                self.defined_globals.update(
                    (name, alias.name.split(".")[0]) if alias.name else (name,)
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            name = alias.asname or alias.name
            self.imported_names.add(name)
            if self.function_depth == 0:
                self.defined_globals.add(name)
        self.generic_visit(node)

    def _extract_target_names(self, node: ast.AST, target_set: Set[str]) -> None:
        extract_target_names(node, target_set)

    def visit_Assign(self, node: ast.Assign) -> None:
        if self.current_class is None and self.function_depth == 0:
            for t in node.targets:
                extract_target_names(t, self.defined_globals)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if self.current_class is None and self.function_depth == 0:
            extract_target_names(node.target, self.defined_globals)
        self.generic_visit(node)

    def _visit_for_common(self, node: ast.For | ast.AsyncFor) -> None:
        if self.current_class is None and self.function_depth == 0:
            extract_target_names(node.target, self.defined_globals)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self._visit_for_common(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._visit_for_common(node)

    def _visit_with_common(self, node: ast.With | ast.AsyncWith) -> None:
        if self.current_class is None and self.function_depth == 0:
            for item in node.items:
                if item.optional_vars:
                    extract_target_names(item.optional_vars, self.defined_globals)
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        self._visit_with_common(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._visit_with_common(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if self.current_class is None and self.function_depth == 0 and node.name:
            self.defined_globals.add(node.name)
        self.generic_visit(node)

    def visit_TypeAlias(self, node: Any) -> None:
        if self.function_depth == 0 and hasattr(node, "name"):
            self.defined_globals.add(
                node.name.id if isinstance(node.name, ast.Name) else str(node.name)
            )
        self.generic_visit(node)

    def _visit_func_common(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool
    ) -> None:
        self._record_function(node, is_async=is_async)
        self.function_depth += 1
        self.generic_visit(node)
        self.function_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func_common(node, False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func_common(node, True)

    def _record_function(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool
    ) -> None:
        if self.function_depth > 0:
            return
        key = _resolve_signature_key(node, self.current_class, self.signatures)
        if self.current_class is None:
            self.defined_globals.add(node.name)
        posonly, pos_args, kwonly = (
            [a.arg for a in getattr(node.args, "posonlyargs", [])],
            [a.arg for a in node.args.args],
            [a.arg for a in node.args.kwonlyargs],
        )
        vararg, kwarg = (
            (node.args.vararg.arg if node.args.vararg else None),
            (node.args.kwarg.arg if node.args.kwarg else None),
        )
        kwonly_with_defaults = [
            a.arg for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults) if d is not None
        ]
        annotations, return_ann = {}, None
        if not getattr(self, "skip_unparse", False):
            for arg in [
                *getattr(node.args, "posonlyargs", []),
                *node.args.args,
                *node.args.kwonlyargs,
                node.args.vararg,
                node.args.kwarg,
            ]:
                if arg and arg.annotation:
                    annotations[arg.arg] = ast.unparse(arg.annotation)
            return_ann = ast.unparse(node.returns) if node.returns else None
        self.signatures[key] = FunctionSignatureSnapshot(
            name=node.name,
            is_async=is_async,
            posonly_args=posonly,
            pos_args=pos_args,
            vararg=vararg,
            kwonly_args=kwonly,
            kwarg=kwarg,
            defaults_count=len(node.args.defaults),
            kw_defaults_count=len([d for d in node.args.kw_defaults if d is not None]),
            kwonly_with_defaults=kwonly_with_defaults,
            annotations=annotations,
            return_annotation=return_ann,
            parent_class=self.current_class,
        )


def validate_pydantic_catalog_records(
    records: List[Dict[str, Any]], model_cls: Any
) -> Dict[str, Any]:
    """Valida in RAM una lista di record di catalogo contro un modello Pydantic ([RULE-02.5])."""
    errors, valid_count, validate_fn = [], 0, getattr(model_cls, "model_validate", None)
    for idx, rec in enumerate(records):
        try:
            validate_fn(rec) if callable(validate_fn) else model_cls(**rec)
            valid_count += 1
        except Exception as exc:
            errors.append({"index": idx, "error": str(exc)})
    return {
        "passed": len(errors) == 0,
        "total_records": len(records),
        "valid_records": valid_count,
        "invalid_records": len(errors),
        "errors": errors,
    }


def _resolve_import_from_module_file(
    node: ast.ImportFrom,
    search_roots: List[Path],
    cur_dir: Optional[Path],
    alias_name: Optional[str] = None,
) -> Optional[Path]:
    return resolve_dotted_module_file(
        node.module or "", search_roots, cur_dir=cur_dir, level=node.level, alias_name=alias_name
    )


def _merge_wildcard_symbols(
    src_collector: SignatureCollector, dst_collector: SignatureCollector
) -> None:
    for cls_name in list(src_collector.classes):
        if not cls_name.startswith("_"):
            _merge_symbol_from_collector(src_collector, cls_name, cls_name, dst_collector)
    for sig_key in list(src_collector.signatures):
        if "." not in sig_key and not sig_key.startswith("_"):
            _merge_symbol_from_collector(src_collector, sig_key, sig_key, dst_collector)
    dst_collector.defined_globals.update(
        g for g in list(src_collector.defined_globals) if not g.startswith("_")
    )


def _merge_class_symbol(
    src_collector: SignatureCollector,
    orig_name: str,
    as_name: str,
    dst_collector: SignatureCollector,
) -> None:
    dst_collector.classes.add(as_name)
    dst_collector.class_bases[as_name] = list(src_collector.class_bases.get(orig_name, []))
    prefix = f"{orig_name}."
    for sig_key, sig_val in src_collector.signatures.items():
        if sig_key.startswith(prefix):
            dst_collector.signatures[f"{as_name}.{sig_key[len(prefix) :]}"] = sig_val
    for nested_key, nested_bases in src_collector.class_bases.items():
        if nested_key.startswith(prefix):
            dst_collector.classes.add(nested_key.split(".")[-1])
            dst_collector.class_bases[f"{as_name}.{nested_key[len(prefix) :]}"] = list(nested_bases)


def _merge_symbol_from_collector(
    src_collector: SignatureCollector,
    orig_name: str,
    as_name: str,
    dst_collector: SignatureCollector,
) -> None:
    if orig_name == "*":
        _merge_wildcard_symbols(src_collector, dst_collector)
        return
    if orig_name in src_collector.classes or orig_name in src_collector.class_bases:
        _merge_class_symbol(src_collector, orig_name, as_name, dst_collector)
    if orig_name in src_collector.signatures:
        src_sig = src_collector.signatures[orig_name]
        dst_collector.signatures[as_name] = (
            src_sig.model_copy(update={"name": as_name}) if as_name != orig_name else src_sig
        )
    dst_collector.defined_globals.add(as_name)
    dst_collector.imported_names.add(as_name)


def _load_valid_module_ast(rp: Path) -> Optional[ast.AST]:
    from _internal.ast_guard_validator.validator import load_file_ast_cached

    tree, syn_err = load_file_ast_cached(rp)
    return tree if (syn_err is None and tree is not None) else None


def _collect_resolved_module(
    module_path: Path,
    search_roots: List[Path],
    skip_unparse: bool,
    visited: Set[Path],
    cache: Dict[Path, SignatureCollector],
) -> SignatureCollector:
    rp = module_path.resolve()
    if rp in cache:
        return cache[rp]
    mod_collector = SignatureCollector()
    if skip_unparse:
        mod_collector.skip_unparse = True  # type: ignore[attr-defined]
    if rp in visited:
        return mod_collector
    if (tree := _load_valid_module_ast(rp)) is None:
        cache[rp] = mod_collector
        return mod_collector
    mod_collector.visit(tree)
    _resolve_local_import_exports(
        tree=tree,
        collector=mod_collector,
        search_roots=search_roots,
        cur_dir=rp.parent,
        skip_unparse=skip_unparse,
        visited=visited | {rp},
        cache=cache,
    )
    cache[rp] = mod_collector
    return mod_collector


def _resolve_local_import_exports(
    tree: ast.AST,
    collector: SignatureCollector,
    search_roots: List[Path],
    cur_dir: Optional[Path],
    skip_unparse: bool,
    visited: Set[Path],
    cache: Dict[Path, SignatureCollector],
) -> None:
    """Arricchisce SignatureCollector con i re-export da moduli locali e _LAZY_EXPORT_MAP."""
    for imp_node in _iter_top_level_import_from(tree):
        for alias in imp_node.names:
            if (
                mod_file := _resolve_import_from_module_file(
                    imp_node,
                    search_roots,
                    cur_dir,
                    alias_name=alias.name if imp_node.module is None else None,
                )
            ) is not None:
                src_collector = _collect_resolved_module(
                    mod_file,
                    search_roots=search_roots,
                    skip_unparse=skip_unparse,
                    visited=visited,
                    cache=cache,
                )
                _merge_symbol_from_collector(
                    src_collector, alias.name, alias.asname or alias.name, collector
                )
    if not (lazy_by_mod := group_lazy_exports_by_module(tree)):
        return
    lazy_specs = extract_lazy_export_specs(tree)
    for mod_name, export_names in lazy_by_mod.items():
        if (
            mod_file := resolve_dotted_module_file(mod_name, search_roots, cur_dir=cur_dir)
        ) is None:
            continue
        src_collector = _collect_resolved_module(
            mod_file,
            search_roots=search_roots,
            skip_unparse=skip_unparse,
            visited=visited,
            cache=cache,
        )
        matched_pairs = [
            (orig_sym, as_sym)
            for as_sym, (spec_mod, orig_sym) in lazy_specs.items()
            if spec_mod == mod_name and orig_sym in export_names
        ] or [(sym, sym) for sym in sorted(export_names)]
        for orig_sym, as_sym in matched_pairs:
            _merge_symbol_from_collector(src_collector, orig_sym, as_sym, collector)


__all__ = [
    "SignatureCollector",
    "collect_func_local_bindings",
    "collect_module_global_bindings",
    "extract_deleted_names",
    "extract_pattern_bindings",
    "extract_target_names",
    "is_deleted_rel_path",
    "load_deleted_manifest_set",
    "resolve_overlay_roots",
    "resolve_overlay_scan_files",
    "validate_pydantic_catalog_records",
]
