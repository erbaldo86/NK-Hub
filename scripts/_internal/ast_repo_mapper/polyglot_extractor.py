# [ROLE]: Deterministic polyglot symbol and call-edge extractor (JS/TS/CSS/HTML/SQL/Prisma).
"""Estrattore poliglotta deterministico di simboli e archi CALL per file frontend e schema."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from _internal.ast_repo_mapper import (
    EdgeType,
    SymbolEdge,
    SymbolNode,
    SymbolType,
)


class PolyglotExtractor:
    """Estrae in modo deterministico i contratti frontend da JS, TS, CSS e HTML."""

    _JS_TS_KEYWORDS: Set[str] = {
        "if",
        "for",
        "while",
        "switch",
        "catch",
        "function",
        "return",
        "typeof",
        "import",
        "export",
        "super",
        "constructor",
        "await",
        "yield",
        "throw",
        "delete",
        "void",
    }
    _JS_STR_OR_COMMENT_RE = re.compile(
        r'("(?:\\.|[^"\\\r\n])*"|\'(?:\\.|[^\'\\\r\n])*\'|`(?:\\.|[^`\\])*`)'
        r"|(/\*[\s\S]*?\*/|//[^\r\n]*)"
    )
    _TS_METHOD_RE = re.compile(
        r"^\s+((?:(?:public|private|protected|static|readonly|async|override|get|set)\s+)*)"
        r"([a-zA-Z_$][a-zA-Z0-9_$]*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)(?:\s*:\s*([^{;]+))?\s*\{"
    )
    _JS_FN_RE = re.compile(
        r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+"
        r"([a-zA-Z_$][a-zA-Z0-9_$]*)\s*(?:<[^>]*>)?\s*\((.*?)\)"
    )
    _JS_CLS_RE = re.compile(
        r"^(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+"
        r"([a-zA-Z_$][a-zA-Z0-9_$]*)(?:<[^>]*>)?(?:\s+extends\s+([a-zA-Z_$][a-zA-Z0-9_$.]*))?"
    )
    _JS_CONST_RE = re.compile(
        r"^(?:export\s+)?const\s+([a-zA-Z_$][a-zA-Z0-9_$]*)(?:\s*:[^=]+)?"
        r"\s*=\s*(?:async\s*)?(?:<[^>]*>\s*)?\((.*?)\)(?:\s*:[^=]+)?\s*=>"
    )
    _JS_IFACE_RE = re.compile(
        r"^(?:export\s+)?(?:default\s+)?interface\s+"
        r"([a-zA-Z_$][a-zA-Z0-9_$]*)(?:<[^>]*>)?(?:\s+extends\s+([^{]+))?"
    )
    _JS_TYPE_RE = re.compile(r"^(?:export\s+)?type\s+([a-zA-Z_$][a-zA-Z0-9_$]*)(?:<[^>]*>)?\s*=")
    _JS_ENUM_RE = re.compile(r"^(?:export\s+)?(?:const\s+)?enum\s+([a-zA-Z_$][a-zA-Z0-9_$]*)")

    @classmethod
    def extract_symbols(cls, file_path: str, content: str) -> List[SymbolNode]:
        clean_path = file_path.replace("\\", "/")
        ext = Path(file_path).suffix.lower()
        if ext in (".js", ".ts", ".jsx", ".tsx"):
            return cls._extract_js_ts(clean_path, content)
        if ext == ".css":
            return cls._extract_css(clean_path, content)
        if ext in (".html", ".htm"):
            return cls._extract_html(clean_path, content)
        if ext == ".sql":
            return cls._extract_sql(clean_path, content)
        if ext == ".prisma":
            return cls._extract_prisma(clean_path, content)
        return []

    @staticmethod
    def _replace_js_comment(match: re.Match[str]) -> str:
        return match.group(1) if match.group(1) is not None else ("\n" * match.group(2).count("\n"))

    @classmethod
    def _strip_js_comments(cls, content: str) -> List[str]:
        return cls._JS_STR_OR_COMMENT_RE.sub(cls._replace_js_comment, content).splitlines()

    @staticmethod
    def _advance_js_brace_state(
        ln: str, opened: bool, brace_depth: int, paren_depth: int
    ) -> Tuple[bool, int, int, bool]:
        for ch in ln:
            if not opened:
                if ch == "(":
                    paren_depth += 1
                elif ch == ")" and paren_depth > 0:
                    paren_depth -= 1
                elif ch == "{" and paren_depth == 0:
                    brace_depth, opened = 1, True
            elif ch == "{":
                brace_depth += 1
            elif ch == "}":
                brace_depth -= 1
                if brace_depth <= 0:
                    return opened, brace_depth, paren_depth, True
        return opened, brace_depth, paren_depth, False

    @classmethod
    def _compute_js_block_end(
        cls, clean_lines: List[str], start_line: int, fallback_end: int
    ) -> int:
        brace_depth, paren_depth, opened = 0, 0, False
        for idx in range(start_line - 1, len(clean_lines)):
            opened, brace_depth, paren_depth, closed = cls._advance_js_brace_state(
                clean_lines[idx], opened, brace_depth, paren_depth
            )
            if closed:
                return idx + 1
            if not opened and idx >= fallback_end - 1:
                return fallback_end
        return fallback_end

    @classmethod
    def _extract_methods_for_class(
        cls,
        path: str,
        lines: List[str],
        clean_lines: List[str],
        cnode: SymbolNode,
        is_ts_file: bool,
    ) -> List[SymbolNode]:
        methods: List[SymbolNode] = []
        for idx in range(cnode.line_start + 1, min(len(lines) + 1, cnode.line_end + 1)):
            line = lines[idx - 1]
            if not (m := cls._TS_METHOD_RE.search(line)):
                continue
            mods, m_name, params_s, ret_raw = (
                m.group(1).strip(),
                m.group(2),
                m.group(3).strip(),
                (m.group(4) or "").strip(),
            )
            if m_name in cls._JS_TS_KEYWORDS or not (
                is_ts_file or mods or ":" in params_s or ret_raw
            ):
                continue
            sig = f"{m_name}({params_s}): {ret_raw}" if ret_raw else f"{m_name}({params_s})"
            end_ln = max(idx, cls._compute_js_block_end(clean_lines, idx, cnode.line_end))
            methods.append(
                SymbolNode(
                    id=f"{cnode.id}.{m_name}",
                    name=m_name,
                    symbol_type=SymbolType.METHOD,
                    module_path=path,
                    parent_id=cnode.id,
                    line_start=idx,
                    line_end=end_ln,
                    signature=sig,
                    raw_source=line.strip(),
                )
            )
        return methods

    @classmethod
    def _extract_ts_class_methods(
        cls,
        path: str,
        lines: List[str],
        clean_lines: List[str],
        class_nodes: List[SymbolNode],
    ) -> List[SymbolNode]:
        is_ts_file = Path(path).suffix.lower() == ".ts"
        methods: List[SymbolNode] = []
        for cnode in class_nodes:
            methods.extend(
                cls._extract_methods_for_class(path, lines, clean_lines, cnode, is_ts_file)
            )
        return methods

    @classmethod
    def _match_js_ts_def_line(
        cls, idx: int, line: str
    ) -> Optional[Tuple[int, str, SymbolType, str, str]]:
        raw_src = line.strip()
        hit: Optional[Tuple[int, str, SymbolType, str, str]] = None
        if m_fn := cls._JS_FN_RE.search(line):
            hit = (
                idx,
                m_fn.group(1),
                SymbolType.FUNCTION,
                f"function {m_fn.group(1)}({m_fn.group(2).strip()}): ...",
                raw_src,
            )
        elif m_cls := cls._JS_CLS_RE.search(line):
            parent = m_cls.group(2)
            sig = f"class {m_cls.group(1)}" + (f" extends {parent}" if parent else "") + ": ..."
            hit = (idx, m_cls.group(1), SymbolType.CLASS, sig, raw_src)
        elif m_const := cls._JS_CONST_RE.search(line):
            hit = (
                idx,
                m_const.group(1),
                SymbolType.FUNCTION,
                f"const {m_const.group(1)} = ({m_const.group(2).strip()}) => ...",
                raw_src,
            )
        elif m_if := cls._JS_IFACE_RE.search(line):
            ext_s = f" extends {m_if.group(2).strip()}" if m_if.group(2) else ""
            hit = (
                idx,
                m_if.group(1),
                SymbolType.TYPE_ALIAS,
                f"interface {m_if.group(1)}{ext_s} {{ ... }}",
                raw_src,
            )
        elif m_ty := cls._JS_TYPE_RE.search(line):
            hit = (
                idx,
                m_ty.group(1),
                SymbolType.TYPE_ALIAS,
                f"type {m_ty.group(1)} = ...",
                raw_src,
            )
        elif m_en := cls._JS_ENUM_RE.search(line):
            hit = (
                idx,
                m_en.group(1),
                SymbolType.TYPE_ALIAS,
                f"enum {m_en.group(1)} {{ ... }}",
                raw_src,
            )
        return hit

    @classmethod
    def _build_js_ts_nodes(
        cls,
        path: str,
        raw_defs: List[Tuple[int, str, SymbolType, str, str]],
        clean_lines: List[str],
        total_lines: int,
    ) -> Tuple[List[SymbolNode], List[SymbolNode]]:
        nodes: List[SymbolNode] = []
        class_nodes: List[SymbolNode] = []
        for i, (start_ln, name, stype, sig, raw_src) in enumerate(raw_defs):
            fallback = max(
                start_ln, raw_defs[i + 1][0] - 1 if i + 1 < len(raw_defs) else total_lines
            )
            if stype == SymbolType.TYPE_ALIAS and "{" not in clean_lines[start_ln - 1]:
                end_ln = start_ln
            else:
                end_ln = max(start_ln, cls._compute_js_block_end(clean_lines, start_ln, fallback))
            nd = SymbolNode(
                id=f"{path}:{name}",
                name=name,
                symbol_type=stype,
                module_path=path,
                line_start=start_ln,
                line_end=end_ln,
                signature=sig,
                raw_source=raw_src,
            )
            nodes.append(nd)
            if stype == SymbolType.CLASS:
                class_nodes.append(nd)
        return nodes, class_nodes

    @classmethod
    def _extract_js_ts(cls, path: str, content: str) -> List[SymbolNode]:
        lines = content.splitlines()
        clean_lines = cls._strip_js_comments(content)
        raw_defs = [
            hit
            for idx, line in enumerate(lines, start=1)
            if (hit := cls._match_js_ts_def_line(idx, line)) is not None
        ]
        nodes, class_nodes = cls._build_js_ts_nodes(path, raw_defs, clean_lines, max(1, len(lines)))
        if class_nodes:
            nodes.extend(cls._extract_ts_class_methods(path, lines, clean_lines, class_nodes))
        return nodes

    @classmethod
    def _collect_node_js_callees(
        cls,
        nd: SymbolNode,
        clean_lines: List[str],
        ext: str,
        call_pat: re.Pattern[str],
        jsx_pat: re.Pattern[str],
    ) -> Set[str]:
        segment = list(
            clean_lines[
                max(0, nd.line_start - 1) : min(len(clean_lines), max(nd.line_start, nd.line_end))
            ]
        )
        if not segment:
            return set()
        head = segment[0]
        segment[0] = (
            head.split("=>", 1)[1]
            if "=>" in head
            else (head.split("{", 1)[1] if "{" in head else "")
        )
        body_text = "\n".join(segment)
        callees = {
            c for c in call_pat.findall(body_text) if c not in cls._JS_TS_KEYWORDS and c != nd.name
        }
        if ext in (".jsx", ".tsx"):
            callees.update(c for c in jsx_pat.findall(body_text) if c != nd.name)
        return callees

    @classmethod
    def extract_call_edges(
        cls,
        file_path: str,
        content: str,
        nodes: Optional[List[SymbolNode]] = None,
    ) -> Tuple[List[SymbolEdge], Dict[str, Set[str]]]:
        """Estrae tramite regex leggera gli archi CALL nei file JS, TS, JSX e TSX."""
        clean_path, ext = file_path.replace("\\", "/"), Path(file_path).suffix.lower()
        if ext not in (".js", ".ts", ".jsx", ".tsx"):
            return [], {}
        sym_nodes = nodes if nodes is not None else cls.extract_symbols(clean_path, content)
        if not sym_nodes:
            return [], {}
        name_to_ids: Dict[str, Set[str]] = {}
        for nd in sym_nodes:
            name_to_ids.setdefault(nd.name, set()).add(nd.id)
        clean_lines = cls._strip_js_comments(content)
        call_pat = re.compile(r"\b([a-zA-Z_$][a-zA-Z0-9_$]*)\s*(?:<[^>\n;{}]*>)?\s*\(")
        jsx_pat = re.compile(r"<([A-Z][a-zA-Z0-9_$]*)\b")
        edges: List[SymbolEdge] = []
        seen_edges: Set[Tuple[str, str]] = set()
        scope_calls: Dict[str, Set[str]] = {}
        for nd in sym_nodes:
            callees = cls._collect_node_js_callees(nd, clean_lines, ext, call_pat, jsx_pat)
            if not callees:
                continue
            scope_calls[nd.id] = callees
            for tid in sorted(
                {tid for cname in callees for tid in name_to_ids.get(cname, ()) if tid != nd.id}
            ):
                if (nd.id, tid) not in seen_edges:
                    seen_edges.add((nd.id, tid))
                    edges.append(
                        SymbolEdge(
                            source_id=nd.id, target_id=tid, edge_type=EdgeType.CALL, weight=1.5
                        )
                    )
        return edges, scope_calls

    @classmethod
    def _extract_css(cls, path: str, content: str) -> List[SymbolNode]:
        nodes: List[SymbolNode] = []
        seen: Set[str] = set()
        for idx, rule in enumerate(re.findall(r"([.#][a-zA-Z0-9_-]+)\s*\{", content)[:30], start=1):
            if rule not in seen:
                seen.add(rule)
                nodes.append(
                    SymbolNode(
                        id=f"{path}:{rule}",
                        name=rule,
                        symbol_type=SymbolType.CSS_RULE,
                        module_path=path,
                        line_start=idx,
                        line_end=idx,
                        signature=f"{rule} {{ ... }}",
                        raw_source=f"{rule} {{ ... }}",
                    )
                )
        return nodes

    @classmethod
    def _extract_html(cls, path: str, content: str) -> List[SymbolNode]:
        nodes: List[SymbolNode] = []
        seen: Set[str] = set()
        for idx, elem_id in enumerate(
            re.findall(r'id=["\']([a-zA-Z0-9_-]+)["\']', content)[:20], start=1
        ):
            if elem_id not in seen:
                seen.add(elem_id)
                nodes.append(
                    SymbolNode(
                        id=f"{path}:#{elem_id}",
                        name=f"#{elem_id}",
                        symbol_type=SymbolType.JS_COMPONENT,
                        module_path=path,
                        line_start=idx,
                        line_end=idx,
                        signature=f'<... id="{elem_id}">',
                        raw_source=f'id="{elem_id}"',
                    )
                )
        return nodes

    @classmethod
    def _extract_sql(cls, path: str, content: str) -> List[SymbolNode]:
        sql_pat = re.compile(
            r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(?:UNIQUE\s+)?"
            r"(TABLE|VIEW|FUNCTION|INDEX)\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"\[\]\w.]+)",
            re.IGNORECASE,
        )
        kind_map = {
            "TABLE": SymbolType.CLASS,
            "VIEW": SymbolType.CLASS,
            "FUNCTION": SymbolType.FUNCTION,
            "INDEX": SymbolType.CONSTANT,
        }
        nodes: List[SymbolNode] = []
        for idx, line in enumerate(content.splitlines(), start=1):
            if not (m := sql_pat.search(line)):
                continue
            kind = m.group(1).upper()
            clean_name = m.group(2).strip('`"[]')
            short_name = clean_name.split(".")[-1]
            nodes.append(
                SymbolNode(
                    id=f"{path}:{clean_name}",
                    name=short_name,
                    symbol_type=kind_map[kind],
                    module_path=path,
                    line_start=idx,
                    line_end=idx,
                    signature=f"CREATE {kind} {clean_name}",
                    raw_source=line.strip(),
                )
            )
        return nodes

    @classmethod
    def _extract_prisma(cls, path: str, content: str) -> List[SymbolNode]:
        prisma_pat = re.compile(
            r"^\s*(model|enum|datasource|generator)\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\{"
        )
        kind_map = {
            "model": SymbolType.CLASS,
            "enum": SymbolType.TYPE_ALIAS,
            "datasource": SymbolType.CONSTANT,
            "generator": SymbolType.CONSTANT,
        }
        lines = content.splitlines()
        nodes: List[SymbolNode] = []
        for idx, line in enumerate(lines, start=1):
            if not (m := prisma_pat.search(line)):
                continue
            kind, name = m.group(1), m.group(2)
            end_ln = max(idx, cls._compute_js_block_end(lines, idx, len(lines)))
            nodes.append(
                SymbolNode(
                    id=f"{path}:{name}",
                    name=name,
                    symbol_type=kind_map[kind],
                    module_path=path,
                    line_start=idx,
                    line_end=end_ln,
                    signature=f"{kind} {name} {{ ... }}",
                    raw_source=line.strip(),
                )
            )
        return nodes


__all__ = ["PolyglotExtractor"]
