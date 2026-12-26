# [ROLE]: Resilient Python AST symbol extractor and polyglot frontend extractor facade.
"""Estrattore AST Python (SymbolExtractor) ed estrattore poliglotta JS/TS/CSS/HTML."""

from __future__ import annotations

import ast
import re
from typing import Dict, List, Optional, Set, Tuple

from _internal.ast_repo_mapper import (
    EdgeType,
    SymbolEdge,
    SymbolGraph,
    SymbolNode,
    SymbolType,
)
from _internal.ast_repo_mapper.polyglot_extractor import PolyglotExtractor  # noqa: F401


class SymbolExtractor(ast.NodeVisitor):
    """Estrae i simboli strutturati e le relazioni di dipendenza dall'AST."""

    def __init__(self, module_path: str, source_lines: List[str]):
        self.module_path = str(module_path).replace("\\", "/")
        self.source_lines = source_lines
        self.graph = SymbolGraph()
        self.current_class_id: Optional[str] = None
        self.current_scope_id: Optional[str] = None
        self.symbol_name_to_ids: Dict[str, Set[str]] = {}
        self.scope_calls: Dict[str, Set[str]] = {}
        self._extraction_pass: int = 0
        self._seen_edges: Set[Tuple[str, str, EdgeType]] = set()

    def _add_unique_edge(self, edge: SymbolEdge) -> None:
        key = (edge.source_id, edge.target_id, edge.edge_type)
        if key not in self._seen_edges:
            self._seen_edges.add(key)
            self.graph.add_edge(edge)

    def visit_Module(self, node: ast.Module) -> None:
        self._extraction_pass = 1
        self.generic_visit(node)
        self._extraction_pass = 2
        self.generic_visit(node)
        self._extraction_pass = 0

    def _register_name_mapping(self, name: str, symbol_id: str) -> None:
        self.symbol_name_to_ids.setdefault(name, set()).add(symbol_id)

    def _get_raw_source(self, start_line: int, end_line: int) -> str:
        return "".join(
            self.source_lines[max(0, start_line - 1) : min(len(self.source_lines), end_line)]
        )

    def _format_signature(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
        args_str = self._format_arguments(node.args)
        ret_ann = ""
        if node.returns:
            try:
                ret_ann = f" -> {ast.unparse(node.returns)}"
            except Exception:
                ret_ann = ""
        return f"{prefix}{node.name}({args_str}){ret_ann}"

    def _format_arg(self, arg: ast.arg, default_node: Optional[ast.expr] = None) -> str:
        ann = f": {ast.unparse(arg.annotation)}" if arg.annotation else ""
        if default_node is None:
            return f"{arg.arg}{ann}"
        try:
            return f"{arg.arg}{ann}={ast.unparse(default_node)}"
        except Exception:
            return f"{arg.arg}{ann}=..."

    def _format_arguments(self, args: ast.arguments) -> str:
        parts: List[str] = []
        posonly = getattr(args, "posonlyargs", [])
        for arg in posonly:
            parts.append(self._format_arg(arg))
        if posonly:
            parts.append("/")
        offset = len(args.args) - len(args.defaults)
        for i, arg in enumerate(args.args):
            d_idx = i - offset
            parts.append(
                self._format_arg(
                    arg, args.defaults[d_idx] if 0 <= d_idx < len(args.defaults) else None
                )
            )
        if args.vararg:
            parts.append("*" + self._format_arg(args.vararg))
        elif args.kwonlyargs:
            parts.append("*")
        for i, arg in enumerate(args.kwonlyargs):
            parts.append(self._format_arg(arg, args.kw_defaults[i]))
        if args.kwarg:
            parts.append("**" + self._format_arg(args.kwarg))
        return ", ".join(parts)

    def _record_import_node(
        self,
        node: ast.AST,
        sym_id: str,
        name: str,
        asname: Optional[str],
        signature: str,
    ) -> None:
        end_ln = getattr(node, "end_lineno", node.lineno)  # type: ignore[attr-defined]
        sym_node = SymbolNode(
            id=sym_id,
            name=name,
            symbol_type=SymbolType.IMPORT,
            module_path=self.module_path,
            line_start=node.lineno,
            line_end=end_ln,  # type: ignore[attr-defined]
            signature=signature + (f" as {asname}" if asname else ""),
            raw_source=self._get_raw_source(node.lineno, end_ln),  # type: ignore[attr-defined]
        )
        self.graph.add_node(sym_node)
        self._register_name_mapping(asname or name, sym_id)

    def visit_Import(self, node: ast.Import) -> None:
        if self._extraction_pass in (0, 1):
            for alias in node.names:
                self._record_import_node(
                    node,
                    f"{self.module_path}:import_{alias.name}",
                    alias.name,
                    alias.asname,
                    f"import {alias.name}",
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if self._extraction_pass in (0, 1):
            mod = node.module or ""
            for alias in node.names:
                self._record_import_node(
                    node,
                    f"{self.module_path}:import_{mod}.{alias.name}",
                    alias.name,
                    alias.asname,
                    f"from {mod} import {alias.name}",
                )
        self.generic_visit(node)

    def _record_single_constant(
        self, node: ast.AST, target: ast.expr, *, require_upper_in_class: bool
    ) -> None:
        if not isinstance(target, ast.Name):
            return
        if require_upper_in_class and self.current_class_id is not None and not target.id.isupper():
            return
        sym_id = (
            f"{self.current_class_id}.{target.id}"
            if self.current_class_id
            else f"{self.module_path}:{target.id}"
        )
        end_ln = getattr(node, "end_lineno", node.lineno)  # type: ignore[attr-defined]
        sym_node = SymbolNode(
            id=sym_id,
            name=target.id,
            symbol_type=SymbolType.CONSTANT,
            module_path=self.module_path,
            parent_id=self.current_class_id,
            line_start=node.lineno,
            line_end=end_ln,  # type: ignore[attr-defined]
            signature=f"{target.id} = ...",
            raw_source=self._get_raw_source(node.lineno, end_ln),  # type: ignore[attr-defined]
        )
        self.graph.add_node(sym_node)
        self._register_name_mapping(target.id, sym_id)
        if self.current_class_id:
            self._add_unique_edge(
                SymbolEdge(
                    source_id=self.current_class_id,
                    target_id=sym_id,
                    edge_type=EdgeType.CONTAINMENT,
                    weight=1.0,
                )
            )

    def _record_constant_targets(
        self,
        node: ast.AST,
        targets: List[ast.expr],
        *,
        require_upper_in_class: bool,
    ) -> None:
        """Registra costanti di modulo e campi annotati di classe come SymbolType.CONSTANT."""
        in_class_or_mod = (
            self.current_scope_id is None or self.current_scope_id == self.current_class_id
        )
        if self._extraction_pass in (0, 1) and in_class_or_mod:
            for target in targets:
                self._record_single_constant(
                    node, target, require_upper_in_class=require_upper_in_class
                )
        if self._extraction_pass in (0, 2):
            self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self._record_constant_targets(node, list(node.targets), require_upper_in_class=True)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """Estrae costanti tipizzate di modulo e campi BaseModel come SymbolType.CONSTANT."""
        self._record_constant_targets(node, [node.target], require_upper_in_class=False)

    def _record_class_node(self, node: ast.ClassDef, class_id: str) -> None:
        bases_str = ", ".join(ast.unparse(b) for b in node.bases) if node.bases else ""
        end_ln = getattr(node, "end_lineno", node.lineno)
        sym_node = SymbolNode(
            id=class_id,
            name=node.name,
            symbol_type=SymbolType.CLASS,
            module_path=self.module_path,
            parent_id=self.current_class_id,
            line_start=node.lineno,
            line_end=end_ln,
            signature=f"class {node.name}({bases_str}):" if bases_str else f"class {node.name}:",
            docstring=ast.get_docstring(node),
            raw_source=self._get_raw_source(node.lineno, end_ln),
        )
        self.graph.add_node(sym_node)
        self._register_name_mapping(node.name, class_id)
        if self.current_class_id:
            self._add_unique_edge(
                SymbolEdge(
                    source_id=self.current_class_id,
                    target_id=class_id,
                    edge_type=EdgeType.CONTAINMENT,
                    weight=1.5,
                )
            )

    def _link_base_tokens(self, class_id: str, base_name: str) -> None:
        for b_tok in dict.fromkeys([base_name] + re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", base_name)):
            for target_id in self.symbol_name_to_ids.get(b_tok, ()):
                if target_id != class_id:
                    self._add_unique_edge(
                        SymbolEdge(
                            source_id=class_id,
                            target_id=target_id,
                            edge_type=EdgeType.INHERITANCE,
                            weight=2.0,
                        )
                    )

    def _link_class_inheritance(self, node: ast.ClassDef, class_id: str) -> None:
        for base in node.bases:
            self._link_base_tokens(class_id, ast.unparse(base))

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        class_id = (
            f"{self.current_class_id}.{node.name}"
            if self.current_class_id
            else f"{self.module_path}:{node.name}"
        )
        if self._extraction_pass in (0, 1):
            self._record_class_node(node, class_id)
        if self._extraction_pass in (0, 2):
            self._link_class_inheritance(node, class_id)
        prev_class, prev_scope = self.current_class_id, self.current_scope_id
        self.current_class_id = class_id
        self.current_scope_id = class_id
        self.generic_visit(node)
        self.current_class_id, self.current_scope_id = prev_class, prev_scope

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._process_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._process_function(node, is_async=True)

    def _resolve_function_identity(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        is_async: bool,
    ) -> Tuple[str, SymbolType, Optional[str]]:
        fn_type = SymbolType.ASYNC_FUNCTION if is_async else SymbolType.FUNCTION
        if self.current_scope_id and self.current_scope_id != self.current_class_id:
            return f"{self.current_scope_id}.{node.name}", fn_type, self.current_scope_id
        if self.current_class_id:
            return f"{self.current_class_id}.{node.name}", SymbolType.METHOD, self.current_class_id
        return f"{self.module_path}:{node.name}", fn_type, None

    def _process_function(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool
    ) -> None:
        fn_id, sym_type, parent_id = self._resolve_function_identity(node, is_async)

        if self._extraction_pass in (0, 1):
            end_ln = getattr(node, "end_lineno", node.lineno)
            sym_node = SymbolNode(
                id=fn_id,
                name=node.name,
                symbol_type=sym_type,
                module_path=self.module_path,
                parent_id=parent_id,
                line_start=node.lineno,
                line_end=end_ln,
                signature=self._format_signature(node),
                docstring=ast.get_docstring(node),
                return_type=ast.unparse(node.returns) if node.returns else None,
                is_async=is_async,
                raw_source=self._get_raw_source(node.lineno, end_ln),
            )
            self.graph.add_node(sym_node)
            self._register_name_mapping(node.name, fn_id)
            if parent_id:
                self._add_unique_edge(
                    SymbolEdge(
                        source_id=parent_id,
                        target_id=fn_id,
                        edge_type=EdgeType.CONTAINMENT,
                        weight=1.5,
                    )
                )

        if self._extraction_pass in (0, 2):
            for arg in (
                node.args.args + getattr(node.args, "posonlyargs", []) + node.args.kwonlyargs
            ):
                if arg.annotation:
                    self._link_type_references(fn_id, ast.unparse(arg.annotation))
            if node.returns:
                self._link_type_references(fn_id, ast.unparse(node.returns))

        prev_scope = self.current_scope_id
        self.current_scope_id = fn_id
        self.generic_visit(node)
        if fn_id in self.scope_calls:
            self.scope_calls[fn_id].discard(node.name)
        self.current_scope_id = prev_scope

    def _link_type_references(self, source_id: str, type_str: str) -> None:
        for token_name in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", type_str):
            for target_id in self.symbol_name_to_ids.get(token_name, ()):
                if target_id != source_id:
                    self._add_unique_edge(
                        SymbolEdge(
                            source_id=source_id,
                            target_id=target_id,
                            edge_type=EdgeType.TYPE_REFERENCE,
                            weight=1.0,
                        )
                    )

    @staticmethod
    def _extract_callee_name(func: ast.expr) -> Optional[str]:
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
        return None

    def _link_scope_callee(self, scope_id: str, callee_name: str) -> None:
        self.scope_calls.setdefault(scope_id, set()).add(callee_name)
        for target_id in self.symbol_name_to_ids.get(callee_name, ()):
            if target_id != scope_id:
                self._add_unique_edge(
                    SymbolEdge(
                        source_id=scope_id, target_id=target_id, edge_type=EdgeType.CALL, weight=1.5
                    )
                )

    def visit_Call(self, node: ast.Call) -> None:
        if self._extraction_pass == 1:
            return
        callee_name = self._extract_callee_name(node.func)
        if self.current_scope_id and callee_name:
            self._link_scope_callee(self.current_scope_id, callee_name)
        self.generic_visit(node)


class ResilientParser:
    """Analizza il codice sorgente resistendo a errori intermedi di sintassi."""

    @classmethod
    def parse_safe(
        cls, source: str, filename: str = "<string>"
    ) -> Tuple[Optional[ast.AST], List[str]]:
        warnings: List[str] = []
        try:
            return ast.parse(source, filename=filename), warnings
        except SyntaxError as se:
            warnings.append(f"SyntaxError on line {se.lineno}, col {se.offset}: {se.msg}")
        return cls._recover_ast_chunks(source, filename, warnings), warnings

    @classmethod
    def _recover_ast_chunks(
        cls, source: str, filename: str, warnings: List[str]
    ) -> Optional[ast.AST]:
        lines = source.splitlines(keepends=True)
        if not lines:
            return ast.parse("")
        block_ranges: List[Tuple[int, int]] = []
        start_idx = 0
        for i in range(1, len(lines)):
            if lines[i] and not lines[i][0].isspace() and not lines[i].strip().startswith("#"):
                block_ranges.append((start_idx, i))
                start_idx = i
        block_ranges.append((start_idx, len(lines)))
        valid_nodes: List[ast.stmt] = []
        for b_start, b_end in block_ranges:
            block_code = "".join(lines[b_start:b_end])
            try:
                sub_tree = ast.parse(block_code, filename=filename)
                for node in sub_tree.body:
                    cls._offset_linenos(node, b_start)
                    valid_nodes.append(node)
            except SyntaxError as block_se:
                warnings.append(
                    f"Recovering malformed block at lines {b_start + 1}-{b_end}: {block_se.msg}"
                )
                valid_nodes.extend(cls._extract_stubs_from_broken_block(block_code, b_start))
        return ast.Module(body=valid_nodes, type_ignores=[])

    @classmethod
    def _offset_linenos(cls, node: ast.AST, offset: int) -> None:
        for child in ast.walk(node):
            if hasattr(child, "lineno"):
                child.lineno += offset  # type: ignore[misc]
            if hasattr(child, "end_lineno") and child.end_lineno is not None:
                child.end_lineno += offset  # type: ignore[misc]

    @classmethod
    def _extract_stubs_from_broken_block(cls, block_code: str, line_offset: int) -> List[ast.stmt]:
        stubs: List[ast.stmt] = []
        for idx, line in enumerate(block_code.splitlines()):
            stripped, cur_line = line.strip(), line_offset + idx + 1
            if fn_match := re.match(
                r"^(async\s+)?def\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\((.*?)(?:\)|:|$)", stripped
            ):
                is_async, fn_name, raw_params = (
                    bool(fn_match.group(1)),
                    fn_match.group(2),
                    fn_match.group(3).strip(),
                )
                try:
                    param_sig = ", ".join(
                        p
                        for p in (
                            x.split(":")[0].strip() for x in raw_params.split(",") if x.strip()
                        )
                        if re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", p)
                    )
                    fn_node = ast.parse(
                        f"{'async ' if is_async else ''}def {fn_name}({param_sig}): pass"
                    ).body[0]
                    fn_node.lineno, fn_node.end_lineno = cur_line, cur_line + 1
                    stubs.append(fn_node)
                except (SyntaxError, ValueError, IndexError, TypeError):
                    pass
                continue
            if cls_match := re.match(r"^class\s+([a-zA-Z_][a-zA-Z0-9_]*)(\(.*?\))?:", stripped):
                try:
                    c_node = ast.parse(f"class {cls_match.group(1)}: pass").body[0]
                    c_node.lineno, c_node.end_lineno = cur_line, cur_line + 1
                    stubs.append(c_node)
                except (SyntaxError, ValueError, IndexError, TypeError):
                    pass
        return stubs


__all__ = [
    "PolyglotExtractor",
    "ResilientParser",
    "SymbolExtractor",
]
