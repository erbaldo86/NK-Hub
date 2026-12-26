# [ROLE]: Pure-stdlib glob matching, AST import graph, cycle DFS, and symbol extraction helpers.
"""Helper pure-stdlib AST, glob e grafo cicli per il valutatore invarianti ADR (-I -S)."""

from __future__ import annotations

import ast
from fnmatch import fnmatch
from functools import lru_cache
import re
import threading
from typing import Dict, List, Optional, Sequence, Set, Tuple
import weakref

_GLOB_TOK_RE = re.compile(r"\*\*/|\*\*|\*|\?")
_GLOB_TOK_MAP = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
_AstCacheEntry = Tuple[Optional[ast.AST], Optional[SyntaxError]]
_TreeImports = List[Tuple[int, List[str]]]
_FrozenTreeImports = Tuple[Tuple[int, Tuple[str, ...]], ...]
_IMPORTS_CACHE_LOCK = threading.Lock()
_IMPORTS_CACHE: weakref.WeakKeyDictionary[ast.AST, Dict[Tuple[str, bool], _FrozenTreeImports]] = (
    weakref.WeakKeyDictionary()
)
_COMPOUND_CYCLE_NODES = (ast.If, ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While)


@lru_cache(maxsize=512)
def _compile_glob_re(pat_n: str) -> re.Pattern[str]:
    out, pos = ["^"], 0
    for m in _GLOB_TOK_RE.finditer(pat_n):
        if m.start() > pos:
            out.append(re.escape(pat_n[pos : m.start()]))
        out.append(_GLOB_TOK_MAP[m.group(0)])
        pos = m.end()
    if pos < len(pat_n):
        out.append(re.escape(pat_n[pos:]))
    return re.compile("".join(out) + "$")


def _glob_match(rel_posix: str, pattern: str) -> bool:
    rel_n = rel_posix.replace("\\", "/").strip("/")
    pat_n = pattern.replace("\\", "/").strip("/")
    return bool(_compile_glob_re(pat_n).match(rel_n))


def _parse_py_entry(
    code: str, rel: str, ast_cache: Optional[Dict[str, _AstCacheEntry]] = None
) -> _AstCacheEntry:
    if ast_cache is not None and rel in ast_cache:
        return ast_cache[rel]
    try:
        res: _AstCacheEntry = (ast.parse(code, filename=rel), None)
    except SyntaxError as exc:
        res = (None, exc)
    if ast_cache is not None:
        ast_cache[rel] = res
    return res


def _extract_call_import_targets(node: ast.Call) -> List[str]:
    fn = node.func
    is_imp = (isinstance(fn, ast.Name) and fn.id in ("__import__", "import_module")) or (
        isinstance(fn, ast.Attribute) and fn.attr == "import_module"
    )
    if not is_imp:
        return []
    arg0 = (
        node.args[0]
        if node.args
        else next((kw.value for kw in node.keywords if kw.arg == "name"), None)
    )
    return (
        [arg0.value.strip()]
        if (isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value.strip())
        else []
    )


def _resolve_import_from_names(node: ast.ImportFrom, rel: str) -> List[str]:
    mod_parts = [p for p in (node.module or "").split(".") if p]
    if node.level > 0:
        stem = rel[:-3] if rel.endswith(".py") else rel
        pkg_parts = [p for p in stem.split("/") if p][:-1]
        up = node.level - 1
        base_parts = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else []
        full_parts = base_parts + mod_parts
        base = ".".join(full_parts)
    else:
        base = node.module or ""
    return ([base] if base else []) + [f"{base}.{a.name}" if base else a.name for a in node.names]


def _is_type_checking_guard(test: ast.AST) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _child_cycle_stmts(node: ast.AST) -> List[ast.AST]:
    if isinstance(node, ast.ClassDef):
        return list(node.body)
    if not isinstance(node, _COMPOUND_CYCLE_NODES):
        return []
    children: List[ast.AST] = []
    for attr in ("body", "orelse", "finalbody"):
        if sub := getattr(node, attr, None):
            children.extend(sub)
    for handler in getattr(node, "handlers", ()) or ():
        children.extend(handler.body)
    return children


def _iter_cycle_ast_nodes(tree: ast.AST) -> List[ast.AST]:
    out: List[ast.AST] = []
    stack: List[ast.AST] = list(getattr(tree, "body", ()))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.If) and _is_type_checking_guard(node.test):
            stack.extend(node.orelse)
            continue
        out.append(node)
        stack.extend(_child_cycle_stmts(node))
    return out


def _iter_tree_imports(
    tree: ast.AST, *, rel: str = "", top_level_only: bool = False
) -> _TreeImports:
    cache_key = (rel, top_level_only)
    with _IMPORTS_CACHE_LOCK:
        cached = _IMPORTS_CACHE.get(tree, {}).get(cache_key)
    if cached is not None:
        return [(ln, list(ns)) for ln, ns in cached]
    nodes = _iter_cycle_ast_nodes(tree) if top_level_only else list(ast.walk(tree))
    out: List[Tuple[int, Tuple[str, ...]]] = []
    for node in nodes:
        names: List[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = _resolve_import_from_names(node, rel)
        elif isinstance(node, ast.Call):
            names = _extract_call_import_targets(node)
        if names:
            out.append((int(getattr(node, "lineno", 1)), tuple(names)))
    frozen = tuple(out)
    with _IMPORTS_CACHE_LOCK:
        _IMPORTS_CACHE.setdefault(tree, {})[cache_key] = frozen
    return [(ln, list(ns)) for ln, ns in frozen]


def _matches_forbidden_mod(name: str, mod_name: str) -> bool:
    if not name:
        return False
    cands = (name, name[8:]) if name.startswith("scripts.") else (name,)
    return any(fnmatch(c, mod_name) or c.startswith(f"{mod_name}.") for c in cands)


def _find_forbidden_import_in_tree(tree: ast.AST, mod_name: str, *, rel: str = "") -> Optional[int]:
    for ln, names in _iter_tree_imports(tree, rel=rel):
        if any(_matches_forbidden_mod(n, mod_name) for n in names):
            return ln
    return None


def _find_forbidden_import_line(code: str, rel: str, mod_name: str) -> Optional[int]:
    tree, _syn = _parse_py_entry(code, rel)
    return _find_forbidden_import_in_tree(tree, mod_name, rel=rel) if tree is not None else None


def _rel_to_mod_candidates(rel: str) -> List[str]:
    stem = rel[:-3] if rel.endswith(".py") else rel
    parts = [p for p in stem.split("/") if p]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    cands = {".".join(parts)} if parts else set()
    if parts and parts[0] == "scripts" and len(parts) > 1:
        cands.add(".".join(parts[1:]))
    return sorted(cands)


def _visit_cycle_neighbors(
    u: str, graph: Dict[str, Set[str]], color: Dict[str, int], stack: List[Tuple[str, bool]]
) -> Optional[str]:
    for v in sorted(graph[u]):
        st_v = color.get(v, 0)
        if st_v == 1:
            return f"{u} -> {v}"
        if st_v == 0:
            stack.append((v, False))
    return None


def _dfs_import_cycle_from(
    start: str, graph: Dict[str, Set[str]], color: Dict[str, int]
) -> Optional[str]:
    stack: List[Tuple[str, bool]] = [(start, False)]
    while stack:
        u, done = stack.pop()
        if done:
            color[u] = 2
            continue
        if color.get(u, 0) != 0:
            continue
        color[u] = 1
        stack.append((u, True))
        if (cyc := _visit_cycle_neighbors(u, graph, color, stack)) is not None:
            return cyc
    return None


def _has_import_cycle(graph: Dict[str, Set[str]]) -> Optional[str]:
    color: Dict[str, int] = {}
    for start in sorted(graph):
        if (
            color.get(start, 0) == 0
            and (cyc := _dfs_import_cycle_from(start, graph, color)) is not None
        ):
            return cyc
    return None


def _add_tree_import_edges(
    rel: str, tree: ast.AST, mod_to_rel: Dict[str, str], graph: Dict[str, Set[str]]
) -> None:
    for _ln, names in _iter_tree_imports(tree, rel=rel, top_level_only=True):
        graph[rel].update(tgt for n in names if (tgt := mod_to_rel.get(n)) and tgt != rel)


def _extract_assign_exported_names(names_t: Sequence[str], value: Optional[ast.AST]) -> Set[str]:
    extra: Set[str] = set()
    if "_LAZY_EXPORT_MAP" in names_t and isinstance(value, ast.Dict):
        extra.update(
            k.value for k in value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)
        )
    if "__all__" in names_t and isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        extra.update(
            e.value for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)
        )
    return extra


def _collect_stmt_symbols(node: ast.AST) -> Set[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, ast.Import):
        return {a.asname or a.name.split(".", 1)[0] for a in node.names}
    if isinstance(node, ast.ImportFrom):
        return {a.asname or a.name for a in node.names if a.name != "*"}
    if isinstance(node, ast.Assign):
        names_t = [t.id for t in node.targets if isinstance(t, ast.Name)]
        return set(names_t) | _extract_assign_exported_names(names_t, node.value)
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        tid = node.target.id
        return {tid} | _extract_assign_exported_names((tid,), node.value)
    return set()


def _collect_module_top_symbols(tree: ast.AST) -> Set[str]:
    found: Set[str] = set()
    for node in getattr(tree, "body", ()):
        found.update(_collect_stmt_symbols(node))
    return found


__all__ = [
    "_AstCacheEntry",
    "_COMPOUND_CYCLE_NODES",
    "_FrozenTreeImports",
    "_GLOB_TOK_MAP",
    "_GLOB_TOK_RE",
    "_IMPORTS_CACHE",
    "_IMPORTS_CACHE_LOCK",
    "_TreeImports",
    "_add_tree_import_edges",
    "_child_cycle_stmts",
    "_collect_module_top_symbols",
    "_collect_stmt_symbols",
    "_compile_glob_re",
    "_dfs_import_cycle_from",
    "_extract_assign_exported_names",
    "_extract_call_import_targets",
    "_find_forbidden_import_in_tree",
    "_find_forbidden_import_line",
    "_glob_match",
    "_has_import_cycle",
    "_is_type_checking_guard",
    "_iter_cycle_ast_nodes",
    "_iter_tree_imports",
    "_matches_forbidden_mod",
    "_parse_py_entry",
    "_rel_to_mod_candidates",
    "_resolve_import_from_names",
    "_visit_cycle_neighbors",
]
