# -*- coding: utf-8 -*-
"""Valutatore 8 invarianti zero-exec ADR (pure stdlib -I -S)."""

from __future__ import annotations

import ast
from fnmatch import fnmatch
from functools import lru_cache
import os
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union
import weakref

from _internal.adr_engine.chain_and_prompt import (
    _adr_numeric_id,
    _is_reparse_or_link,
    _read_effective_decisions,
    _safe_rel_posix,
    verify_decisions_chain,
)

_INV_TYPES = frozenset({
    "forbid_import", "forbid_path", "require_file", "max_loc",
    "max_package_loc", "forbid_import_cycle", "forbid_layer_dep", "require_symbol",
})
_GLOB_TOK_RE = re.compile(r"\*\*/|\*\*|\*|\?")
_GLOB_TOK_MAP = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
_SKIP_PARTS = frozenset({"__pycache__", ".git", ".pytest_cache", ".staging", "node_modules", ".next"})
_AstCacheEntry = Tuple[Optional[ast.AST], Optional[SyntaxError]]
_TreeImports = List[Tuple[int, List[str]]]
_FrozenTreeImports = Tuple[Tuple[int, Tuple[str, ...]], ...]
_IMPORTS_CACHE_LOCK = threading.Lock()
_IMPORTS_CACHE: weakref.WeakKeyDictionary[ast.AST, Dict[Tuple[str, bool], _FrozenTreeImports]] = (
    weakref.WeakKeyDictionary()
)


@lru_cache(maxsize=512)
def _compile_glob_re(pat_n: str) -> re.Pattern[str]:
    out, pos = ["^"], 0
    for m in _GLOB_TOK_RE.finditer(pat_n):
        if m.start() > pos:
            out.append(re.escape(pat_n[pos:m.start()]))
        out.append(_GLOB_TOK_MAP[m.group(0)])
        pos = m.end()
    if pos < len(pat_n):
        out.append(re.escape(pat_n[pos:]))
    return re.compile("".join(out) + "$")


def _glob_match(rel_posix: str, pattern: str) -> bool:
    rel_n = rel_posix.replace("\\", "/").strip("/")
    pat_n = pattern.replace("\\", "/").strip("/")
    return bool(_compile_glob_re(pat_n).match(rel_n))


def _scandir_sorted(cur_dir: Path) -> List[os.DirEntry[str]]:
    try:
        with os.scandir(cur_dir) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _is_deleted_rel(rel: str, deleted: set) -> bool:
    rl = rel.lower()
    return rl in deleted or any(rl.startswith(f"{d}/") for d in deleted)


def _enqueue_or_collect_entry(
    entry: os.DirEntry[str], prefix: str, deleted: set, skip_lanes: bool,
    stack: List[Tuple[Path, str]], files: Dict[str, Tuple[Path, Optional[str]]], is_staging: bool = False,
) -> None:
    name = entry.name
    if name in _SKIP_PARTS or (skip_lanes and prefix == "" and name == "lanes") or (is_staging and name == ".deleted_files.json") or _is_reparse_or_link(entry):
        return
    rel = f"{prefix}{name}"
    if entry.is_dir(follow_symlinks=False) and not _is_deleted_rel(rel, deleted):
        stack.append((Path(entry.path), f"{rel}/"))
    elif entry.is_file(follow_symlinks=False) and not _is_deleted_rel(rel, deleted):
        files[rel] = (Path(entry.path), None)


def _scan_dir_into_map(base_dir: Path, deleted: set, files: Dict[str, Tuple[Path, Optional[str]]], *, skip_lanes: bool = False, is_staging: bool = False) -> None:
    if not base_dir.is_dir() or _is_reparse_or_link(base_dir):
        return
    stack: List[Tuple[Path, str]] = [(base_dir.resolve(), "")]
    while stack:
        cur_dir, prefix = stack.pop()
        for entry in _scandir_sorted(cur_dir):
            _enqueue_or_collect_entry(entry, prefix, deleted, skip_lanes, stack, files, is_staging=is_staging)


def _collect_repo_files(repo_root: Path, overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]] = None) -> Dict[str, Tuple[Path, Optional[str]]]:
    root = overlay_ctx[0].resolve() if overlay_ctx else Path(repo_root).resolve()
    stg = overlay_ctx[1].resolve() if overlay_ctx else None
    deleted = {n.lower() for x in (overlay_ctx[2] if overlay_ctx else ()) if (n := _safe_rel_posix(x))}
    files: Dict[str, Tuple[Path, Optional[str]]] = {}
    _scan_dir_into_map(root, deleted, files, skip_lanes=False)
    if stg is not None:
        _scan_dir_into_map(stg, deleted, files, skip_lanes=True, is_staging=True)
    return files


def _normalize_py_item_rel(py_path: Path, root_res: Path) -> str:
    p_res = Path(py_path).resolve()
    rel = p_res.relative_to(root_res).as_posix() if p_res.is_relative_to(root_res) else p_res.name
    if rel.startswith(".staging/lanes/"):
        parts = rel.split("/", 3)
        return parts[3] if len(parts) == 4 else rel
    if rel.startswith(".staging/"):
        return rel[len(".staging/"):]
    return rel


def _build_py_map(repo_root: Path, files_map: Dict[str, Tuple[Path, Optional[str]]], py_items: Optional[Sequence[Tuple[Path, str, str]]]) -> Dict[str, str]:
    py_texts: Dict[str, str] = {}
    if py_items is not None:
        root_res = Path(repo_root).resolve()
        for py_path, _pre, code in py_items:
            py_texts[_normalize_py_item_rel(py_path, root_res)] = code
    for rel, (fp, _) in files_map.items():
        if rel.endswith(".py") and rel not in py_texts:
            py_texts[rel] = fp.read_text(encoding="utf-8-sig", errors="replace")
    return py_texts


def _inv_err(adr_id: str, msg: str, *, file_path: str = "DECISIONS.md", line: int = 1) -> Dict[str, Any]:
    return {"rule_id": "ADR-INVARIANT", "file_path": file_path, "line_number": line, "severity": "HIGH", "message": f"{adr_id}: {msg}"}


def _parse_py_entry(code: str, rel: str, ast_cache: Optional[Dict[str, _AstCacheEntry]] = None) -> _AstCacheEntry:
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
    is_imp = (isinstance(fn, ast.Name) and fn.id in ("__import__", "import_module")) or (isinstance(fn, ast.Attribute) and fn.attr == "import_module")
    if not is_imp:
        return []
    arg0 = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "name"), None)
    return [arg0.value.strip()] if (isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value.strip()) else []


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


_COMPOUND_CYCLE_NODES = (ast.If, ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While)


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


def _iter_tree_imports(tree: ast.AST, *, rel: str = "", top_level_only: bool = False) -> _TreeImports:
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


def _check_single_forbid_import(adr_id: str, mod_name: str, rel: str, code: str, ast_cache: Optional[Dict[str, _AstCacheEntry]]) -> Optional[Dict[str, Any]]:
    tree, syn_err = _parse_py_entry(code, rel, ast_cache)
    if syn_err is not None:
        return _inv_err(adr_id, f"SyntaxError impedisce verifica forbid_import '{mod_name}': {syn_err.msg}", file_path=rel, line=int(getattr(syn_err, "lineno", None) or 1))
    if tree is not None and (ln := _find_forbidden_import_in_tree(tree, mod_name, rel=rel)) is not None:
        return _inv_err(adr_id, f"vieta import '{mod_name}'", file_path=rel, line=ln)
    return None


def _check_forbid_import(adr_id: str, inv: Mapping[str, Any], py_texts: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]] = None) -> List[Dict[str, Any]]:
    mod_name, scope_glob = str(inv.get("module") or "").strip(), _safe_rel_posix(inv.get("scope_glob") or "scripts/**")
    if not mod_name or scope_glob is None:
        return [_inv_err(adr_id, "forbid_import invalido")]
    return [err for rel, code in sorted(py_texts.items()) if _glob_match(rel, scope_glob) and (err := _check_single_forbid_import(adr_id, mod_name, rel, code, ast_cache)) is not None]


def _parse_max_loc_bounds(inv: Mapping[str, Any]) -> Optional[Tuple[str, int]]:
    scope_g = _safe_rel_posix(inv.get("scope_glob") or inv.get("glob") or "scripts/**/*.py")
    raw_limit = inv["limit"] if "limit" in inv else inv.get("max", 600)
    if isinstance(raw_limit, bool):
        return None
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError):
        return None
    return (scope_g, limit) if (scope_g is not None and limit >= 1) else None


def _line_count_rel(rel: str, files_map: Dict[str, Tuple[Path, Optional[str]]], py_texts: Dict[str, str]) -> int:
    txt = py_texts[rel] if rel in py_texts else files_map[rel][0].read_text(encoding="utf-8-sig", errors="replace")
    return len(txt.splitlines())


def _check_max_loc(adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]], py_texts: Dict[str, str]) -> List[Dict[str, Any]]:
    if (bounds := _parse_max_loc_bounds(inv)) is None:
        return [_inv_err(adr_id, "max_loc invalido")]
    scope_g, limit = bounds
    return [
        _inv_err(adr_id, f"limite max_loc={limit} superato ({loc})", file_path=rel, line=loc)
        for rel in sorted(set(py_texts) | set(files_map))
        if _glob_match(rel, scope_g) and (loc := _line_count_rel(rel, files_map, py_texts)) > limit
    ]


def _check_max_package_loc(adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]], py_texts: Dict[str, str]) -> List[Dict[str, Any]]:
    if (bounds := _parse_max_loc_bounds(inv)) is None:
        return [_inv_err(adr_id, "max_package_loc invalido")]
    scope_g, limit = bounds
    matched = [rel for rel in sorted(set(py_texts) | set(files_map)) if _glob_match(rel, scope_g)]
    if not matched:
        return [_inv_err(adr_id, f"max_package_loc='{scope_g}' non corrisponde ad alcun file", file_path="DECISIONS.md")]
    total = sum(_line_count_rel(rel, files_map, py_texts) for rel in matched)
    if total > limit:
        return [_inv_err(adr_id, f"max_package_loc={limit} superato ({total} in '{scope_g}')", file_path=matched[0])]
    return []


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


def _dfs_import_cycle_from(start: str, graph: Dict[str, Set[str]], color: Dict[str, int]) -> Optional[str]:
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
        if color.get(start, 0) == 0 and (cyc := _dfs_import_cycle_from(start, graph, color)) is not None:
            return cyc
    return None


def _add_tree_import_edges(
    rel: str, tree: ast.AST, mod_to_rel: Dict[str, str], graph: Dict[str, Set[str]]
) -> None:
    for _ln, names in _iter_tree_imports(tree, rel=rel, top_level_only=True):
        graph[rel].update(tgt for n in names if (tgt := mod_to_rel.get(n)) and tgt != rel)


def _build_import_cycle_graph(
    adr_id: str, scoped: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]]
) -> Tuple[Dict[str, Set[str]], List[Dict[str, Any]]]:
    mod_to_rel: Dict[str, str] = {m: rel for rel in scoped for m in _rel_to_mod_candidates(rel)}
    graph: Dict[str, Set[str]] = {rel: set() for rel in scoped}
    syn_errs: List[Dict[str, Any]] = []
    for rel, code in scoped.items():
        tree, syn_err = _parse_py_entry(code, rel, ast_cache)
        if syn_err is not None or tree is None:
            msg = syn_err.msg if syn_err else "parse"
            ln = int(getattr(syn_err, "lineno", None) or 1)
            syn_errs.append(_inv_err(adr_id, f"SyntaxError impedisce verifica forbid_import_cycle: {msg}", file_path=rel, line=ln))
            continue
        _add_tree_import_edges(rel, tree, mod_to_rel, graph)
    return graph, syn_errs


def _check_forbid_import_cycle(adr_id: str, inv: Mapping[str, Any], py_texts: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]] = None) -> List[Dict[str, Any]]:
    if (scope_g := _safe_rel_posix(inv.get("scope_glob") or "scripts/**")) is None:
        return [_inv_err(adr_id, "forbid_import_cycle invalido")]
    scoped = {rel: code for rel, code in sorted(py_texts.items()) if _glob_match(rel, scope_g)}
    graph, syn_errs = _build_import_cycle_graph(adr_id, scoped, ast_cache)
    if syn_errs:
        return syn_errs
    cyc = _has_import_cycle(graph)
    return [_inv_err(adr_id, f"ciclo import rilevato: {cyc}", file_path=cyc.split(" -> ", 1)[0])] if cyc else []


def _check_forbid_layer_dep(adr_id: str, inv: Mapping[str, Any], py_texts: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]] = None) -> List[Dict[str, Any]]:
    from_g = _safe_rel_posix(inv.get("from_glob") or inv.get("scope_glob") or "")
    to_mod = str(inv.get("to_module") or inv.get("module") or "").strip()
    if not from_g or not to_mod:
        return [_inv_err(adr_id, "forbid_layer_dep invalido")]
    return _check_forbid_import(adr_id, {"module": to_mod, "scope_glob": from_g}, py_texts, ast_cache)


def _extract_assign_exported_names(names_t: Sequence[str], value: Optional[ast.AST]) -> Set[str]:
    extra: Set[str] = set()
    if "_LAZY_EXPORT_MAP" in names_t and isinstance(value, ast.Dict):
        extra.update(k.value for k in value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str))
    if "__all__" in names_t and isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        extra.update(e.value for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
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


def _check_require_symbol(adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]], py_texts: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]] = None) -> List[Dict[str, Any]]:
    req, sym = _safe_rel_posix(inv.get("path")), str(inv.get("symbol") or "").strip()
    if req is None or not sym:
        return [_inv_err(adr_id, "require_symbol invalido")]
    if req not in py_texts and req not in files_map:
        return [_inv_err(adr_id, f"file mancante per require_symbol '{sym}'", file_path=req)]
    code = py_texts[req] if req in py_texts else files_map[req][0].read_text(encoding="utf-8-sig", errors="replace")
    tree, syn_err = _parse_py_entry(code, req, ast_cache)
    if syn_err is not None or tree is None:
        return [_inv_err(adr_id, f"SyntaxError in require_symbol '{sym}'", file_path=req)]
    found = _collect_module_top_symbols(tree)
    return [] if sym in found else [_inv_err(adr_id, f"simbolo '{sym}' mancante in '{req}'", file_path=req)]


def _check_forbid_path(adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]]) -> List[Dict[str, Any]]:
    if (pat := _safe_rel_posix(inv.get("pattern"))) is None:
        return [_inv_err(adr_id, "forbid_path non confinato")]
    return [_inv_err(adr_id, f"vieta path '{pat}'", file_path=rel) for rel in sorted(files_map) if _glob_match(rel, pat)]


def _check_require_file(adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]]) -> List[Dict[str, Any]]:
    if (req := _safe_rel_posix(inv.get("path"))) is None:
        return [_inv_err(adr_id, "require_file non confinato")]
    return [] if req in files_map else [_inv_err(adr_id, f"richiede file '{req}'", file_path=req)]


def _check_single_invariant(
    adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]],
    py_texts: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]] = None,
) -> List[Dict[str, Any]]:
    handlers = {
        "forbid_import": lambda: _check_forbid_import(adr_id, inv, py_texts, ast_cache),
        "forbid_path": lambda: _check_forbid_path(adr_id, inv, files_map),
        "require_file": lambda: _check_require_file(adr_id, inv, files_map),
        "max_package_loc": lambda: _check_max_package_loc(adr_id, inv, files_map, py_texts),
        "forbid_import_cycle": lambda: _check_forbid_import_cycle(adr_id, inv, py_texts, ast_cache),
        "forbid_layer_dep": lambda: _check_forbid_layer_dep(adr_id, inv, py_texts, ast_cache),
        "require_symbol": lambda: _check_require_symbol(adr_id, inv, files_map, py_texts, ast_cache),
        "max_loc": lambda: _check_max_loc(adr_id, inv, files_map, py_texts),
    }
    itype = str(inv.get("type") or "").strip()
    return handlers[itype]() if itype in handlers else [_inv_err(adr_id, f"invariante non supportato '{itype}'")]


def _check_missing_decisions_error(
    root_p: Path, dec_rel: str, overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]]
) -> List[Dict[str, Any]]:
    deleted_norm = {n.lower() for x in (overlay_ctx[2] if overlay_ctx else ()) if (n := _safe_rel_posix(x))}
    prod_dec = root_p / "DECISIONS.md"
    stg_dec = (overlay_ctx[1] / "DECISIONS.md") if overlay_ctx else None
    is_reparse = (os.path.lexists(prod_dec) and _is_reparse_or_link(prod_dec)) or (
        stg_dec is not None and os.path.lexists(stg_dec) and _is_reparse_or_link(stg_dec)
    )
    is_hub_sovereign = (root_p / ".agents" / "skills").is_dir() and (root_p / "scripts" / "adr_engine.py").is_file()
    if "decisions.md" not in deleted_norm and not is_reparse and not is_hub_sovereign:
        return []
    reason = "reparse/symlink" if is_reparse else ("cancellato nel manifest" if "decisions.md" in deleted_norm else "mancante su HUB_SOVEREIGN")
    return [{"rule_id": "ADR-CHAIN-MISSING", "file_path": dec_rel, "line_number": 1, "severity": "HIGH", "message": f"DECISIONS.md {reason}."}]


def _select_active_adrs(
    entries: Sequence[Dict[str, Any]], require_invariants_after_id: int
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    superseded = {sid for e in entries if e["status"] == "ACCEPTED" for sid in e["supersedes_list"]}
    accepted = [e for e in entries if e["status"] == "ACCEPTED" and e["adr_id"] not in superseded]
    empty_new = [
        _inv_err(e["adr_id"], "ADR ACCEPTED con invariants: [] non consentito; sposta note in nk_genome/PATCH_NOTES.md", line=e["start_line"])
        for e in accepted
        if not e["invariants"] and _adr_numeric_id(e["adr_id"]) > require_invariants_after_id
    ]
    return [e for e in accepted if e["invariants"]], empty_new


def evaluate_adr_invariants(
    repo_root: Union[str, Path], *, py_items: Optional[Sequence[Tuple[Path, str, str]]] = None,
    overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]] = None, require_invariants_after_id: int = 40,
) -> List[Dict[str, Any]]:
    """Valuta gli 8 invarianti zero-exec su tutti gli ADR ACCEPTED non superseded."""
    root_p = Path(repo_root)
    dec_text, dec_rel = _read_effective_decisions(root_p, overlay_ctx=overlay_ctx)
    if dec_text is None:
        return _check_missing_decisions_error(root_p, dec_rel, overlay_ctx)
    chain = verify_decisions_chain(dec_text)
    if not chain["valid"]:
        return [{"rule_id": "ADR-CHAIN-INVALID", "file_path": dec_rel, "line_number": 1, "severity": "HIGH", "message": err} for err in chain["errors"]]
    active, empty_new = _select_active_adrs(chain["entries"], require_invariants_after_id)
    if not active and not empty_new:
        return []
    files_map = _collect_repo_files(root_p, overlay_ctx=overlay_ctx)
    py_texts = _build_py_map(root_p, files_map, py_items)
    ast_cache: Dict[str, _AstCacheEntry] = {}
    out = list(empty_new)
    for ent in active:
        for inv in ent["invariants"]:
            out.extend(_check_single_invariant(ent["adr_id"], inv, files_map, py_texts, ast_cache))
    return out


def __getattr__(name: str) -> Any:
    if name in ("_build_parser", "_dispatch_cli", "_load_lane_deleted", "_parse_cli_invariants", "_run_cli_main", "_validate_adr_lane_id", "main"):
        from _internal.adr_engine import cli as _cli
        return getattr(_cli, name)
    raise AttributeError(name)
