# [ROLE]: Pure-stdlib AST lazy-export extractor, dotted module resolver, and class export collector.
"""Estrattore AST lazy-export, resolver moduli puntati e raccoglitore ClassDef (pure stdlib)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

_CLASS_EXPORT_CACHE: Dict[Tuple[Path, int, int], List[str]] = {}


def _push_block_children(stmt: ast.stmt, stack: List[ast.stmt]) -> None:
    for attr in ("body", "orelse", "handlers", "finalbody"):
        for child in getattr(stmt, attr, None) or ():
            if isinstance(child, ast.ExceptHandler):
                stack.extend(child.body)
            elif isinstance(child, ast.stmt):
                stack.append(child)


def _iter_module_level_statements(tree: ast.AST) -> List[ast.stmt]:
    collected: List[ast.stmt] = []
    stack: List[ast.stmt] = list(getattr(tree, "body", []))
    while stack:
        stmt = stack.pop(0)
        collected.append(stmt)
        if isinstance(stmt, ast.If):
            t = stmt.test
            if (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (
                isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING"
            ):
                continue
            stack = list(stmt.body) + list(stmt.orelse) + stack
        elif isinstance(stmt, (ast.Try, ast.With, ast.AsyncWith)):
            _push_block_children(stmt, stack)
    return collected


def _parse_lazy_str_entry(export_name: str, raw_val: str) -> Optional[Tuple[str, str]]:
    if ":" not in raw_val:
        return (raw_val, export_name)
    mod_name, orig_name = raw_val.split(":", 1)
    clean_mod = mod_name.strip()
    return (clean_mod, orig_name.strip() or export_name) if clean_mod else None


def _parse_lazy_pair_entry(export_name: str, val_node: ast.AST) -> Optional[Tuple[str, str]]:
    if not isinstance(val_node, (ast.Tuple, ast.List)) or len(val_node.elts) != 2:
        return None
    mod_node, sym_node = val_node.elts
    if not (
        isinstance(mod_node, ast.Constant)
        and isinstance(mod_node.value, str)
        and isinstance(sym_node, ast.Constant)
        and isinstance(sym_node.value, str)
    ):
        return None
    clean_mod = mod_node.value.strip()
    return (clean_mod, sym_node.value.strip() or export_name) if clean_mod else None


def _parse_lazy_export_entry(export_name: str, val_node: ast.AST) -> Optional[Tuple[str, str]]:
    if isinstance(val_node, ast.Constant) and isinstance(val_node.value, str):
        if raw_val := val_node.value.strip():
            return _parse_lazy_str_entry(export_name, raw_val)
        return None
    return _parse_lazy_pair_entry(export_name, val_node)


def _extract_lazy_map_dict(stmt: ast.stmt) -> Optional[ast.Dict]:
    val_node: Optional[ast.AST] = None
    if isinstance(stmt, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == "_LAZY_EXPORT_MAP" for t in stmt.targets
    ):
        val_node = stmt.value
    elif (
        isinstance(stmt, ast.AnnAssign)
        and isinstance(stmt.target, ast.Name)
        and stmt.target.id == "_LAZY_EXPORT_MAP"
    ):
        val_node = stmt.value
    return val_node if isinstance(val_node, ast.Dict) else None


def extract_lazy_export_specs(tree: ast.AST) -> Dict[str, Tuple[str, str]]:
    """Estrae da AST la mappa simbolo_esportato -> (modulo_puntato, simbolo_origine)."""
    specs: Dict[str, Tuple[str, str]] = {}
    for stmt in _iter_module_level_statements(tree):
        if (val_node := _extract_lazy_map_dict(stmt)) is None:
            continue
        for k_node, v_node in zip(val_node.keys, val_node.values):
            if not (isinstance(k_node, ast.Constant) and isinstance(k_node.value, str)):
                continue
            if (export_name := k_node.value.strip()) and (
                parsed := _parse_lazy_export_entry(export_name, v_node)
            ) is not None:
                specs[export_name] = parsed
    return specs


def extract_lazy_export_map(tree: ast.AST) -> Dict[str, str]:
    """Estrae da AST la mappa simbolo_esportato -> modulo_puntato."""
    return {sym: mod_name for sym, (mod_name, _) in extract_lazy_export_specs(tree).items()}


def group_lazy_exports_by_module(tree: ast.AST) -> Dict[str, Set[str]]:
    """Raggruppa i simboli origine per modulo di destinazione."""
    grouped: Dict[str, Set[str]] = {}
    for _, (mod_name, orig_sym) in extract_lazy_export_specs(tree).items():
        grouped.setdefault(mod_name, set()).add(orig_sym)
    return grouped


def group_lazy_export_pairs_by_module(tree: ast.AST) -> Dict[str, List[Tuple[str, str]]]:
    """Raggruppa coppie (simbolo_origine, alias_esportato) per modulo."""
    grouped: Dict[str, List[Tuple[str, str]]] = {}
    for export_sym, (mod_name, orig_sym) in extract_lazy_export_specs(tree).items():
        grouped.setdefault(mod_name, []).append((orig_sym, export_sym))
    return grouped


def _resolve_rel_module_parts(
    clean_mod: str,
    search_roots: Sequence[Path],
    cur_dir: Optional[Path],
    eff_level: int,
    alias_name: Optional[str],
) -> Optional[List[str]]:
    if cur_dir is None:
        return None
    rel_cur: Optional[Path] = None
    for root in search_roots:
        try:
            rel_cur = cur_dir.resolve().relative_to(root.resolve())
            break
        except ValueError:
            continue
    if rel_cur is None or (up := eff_level - 1) > len(cur_parts := list(rel_cur.parts)):
        return None
    base_parts = cur_parts[: len(cur_parts) - up] if up > 0 else cur_parts
    mod_parts = [p for p in clean_mod.split(".") if p] if clean_mod else []
    if not mod_parts and alias_name and alias_name != "*":
        mod_parts = [alias_name]
    return [*base_parts, *mod_parts] if mod_parts else None


def _compute_module_rel_parts(
    clean_mod: str,
    search_roots: Sequence[Path],
    cur_dir: Optional[Path],
    eff_level: int,
    alias_name: Optional[str],
) -> Optional[List[str]]:
    if eff_level > 0:
        return _resolve_rel_module_parts(clean_mod, search_roots, cur_dir, eff_level, alias_name)
    if not clean_mod:
        return None
    parts = [p for p in clean_mod.split(".") if p]
    if not parts:
        return None
    return parts[1:] if (parts[0] == "scripts" and len(parts) > 1) else parts


def resolve_dotted_module_file(
    module_name: str,
    search_roots: Sequence[Path],
    cur_dir: Optional[Path] = None,
    level: int = 0,
    alias_name: Optional[str] = None,
) -> Optional[Path]:
    """Risolve un nome modulo puntato o relativo verso il file .py corrispondente."""
    clean_mod, eff_level = (module_name or "").split(":", 1)[0].strip(), level
    if clean_mod.startswith(".") and eff_level == 0:
        stripped = clean_mod.lstrip(".")
        eff_level, clean_mod = len(clean_mod) - len(stripped), stripped
    rel_parts = _compute_module_rel_parts(clean_mod, search_roots, cur_dir, eff_level, alias_name)
    if rel_parts is None:
        return None
    for root in search_roots:
        if (py_cand := root.joinpath(*rel_parts).with_suffix(".py")).is_file():
            return py_cand.resolve()
        if (pkg_cand := root.joinpath(*rel_parts, "__init__.py")).is_file():
            return pkg_cand.resolve()
    return None


def _add_unique_root_dir(cand: Path, roots: List[Path], seen: Set[Path]) -> None:
    if not cand.is_dir():
        return
    try:
        res = cand.resolve()
    except OSError:
        res = cand
    if res not in seen:
        seen.add(res)
        roots.append(cand)


def _collect_ancestor_script_roots(resolved: Path, roots: List[Path], seen: Set[Path]) -> None:
    for anc in (resolved.parent, *resolved.parent.parents):
        if anc.name == "scripts":
            in_stg = anc.parent.name == ".staging"
            _add_unique_root_dir(
                anc if in_stg else anc.parent / ".staging" / "scripts", roots, seen
            )
            _add_unique_root_dir(anc.parent.parent / "scripts" if in_stg else anc, roots, seen)
            return
        if anc.name == ".staging":
            _add_unique_root_dir(anc / "scripts", roots, seen)
            _add_unique_root_dir(anc.parent / "scripts", roots, seen)
            return


def resolve_scripts_search_roots(file_path: Path) -> List[Path]:
    """Restituisce le cartelle scripts overlay (staging prima di produzione) da file_path."""
    try:
        resolved = file_path.resolve()
    except OSError:
        resolved = file_path
    roots: List[Path] = []
    seen: Set[Path] = set()
    _collect_ancestor_script_roots(resolved, roots, seen)
    if not roots:
        _add_unique_root_dir(resolved.parent, roots, seen)
    return roots


def _load_local_mod_classes(
    mod_file: Path,
    wanted: Optional[Set[str]],
    roots: Sequence[Path],
    seen_visited: Set[Path],
    memo: Dict[Path, Set[str]],
) -> Set[str]:
    rp = mod_file.resolve()
    if rp in memo:
        return memo[rp] if wanted is None else (memo[rp] & wanted)
    if rp in seen_visited:
        return set()
    try:
        st = rp.stat()
        ckey = (rp, st.st_mtime_ns, st.st_size)
        if ckey in _CLASS_EXPORT_CACHE:
            memo[rp] = cls_set = set(_CLASS_EXPORT_CACHE[ckey])
            return cls_set if wanted is None else (cls_set & wanted)
        sub_tree = ast.parse(rp.read_text(encoding="utf-8-sig"), filename=rp.name)
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
        memo[rp] = set()
        return set()
    cls_set = set(
        collect_exported_class_names(
            sub_tree, rp, search_roots=roots, visited=seen_visited | {rp}, _memo=memo
        )
    )
    memo[rp], _CLASS_EXPORT_CACHE[ckey] = cls_set, sorted(cls_set)
    return cls_set if wanted is None else (cls_set & wanted)


def _merge_imported_aliases(
    aliases: List[ast.alias],
    avail: Set[str],
    seen_names: Set[str],
    result: List[str],
) -> None:
    for alias in aliases:
        if alias.name == "*":
            for cls_n in sorted(avail):
                if not cls_n.startswith("_") and cls_n not in seen_names:
                    seen_names.add(cls_n)
                    result.append(cls_n)
        elif alias.name in avail and (pub_name := alias.asname or alias.name) not in seen_names:
            seen_names.add(pub_name)
            result.append(pub_name)


def _is_local_nk_module(mod_name: str, *, level: int = 0, allow_dot: bool = False) -> bool:
    clean_mod = mod_name[8:] if mod_name.startswith("scripts.") else mod_name
    prefixes = ("_internal.", "schemas.", ".") if allow_dot else ("_internal.", "schemas.")
    return level > 0 or clean_mod.startswith(prefixes) or clean_mod in ("_internal", "schemas")


def _group_import_from_aliases(
    stmt: ast.ImportFrom, roots: List[Path], cur_dir: Path
) -> Dict[Path, List[ast.alias]]:
    grouped: Dict[Path, List[ast.alias]] = {}
    for alias in stmt.names:
        mf = resolve_dotted_module_file(
            stmt.module or "",
            roots,
            cur_dir=cur_dir,
            level=stmt.level,
            alias_name=alias.name if stmt.module is None else None,
        )
        if mf is not None:
            grouped.setdefault(mf, []).append(alias)
    return grouped


def _collect_imported_class_exports(
    tree: ast.AST,
    roots: List[Path],
    cur_dir: Path,
    seen_visited: Set[Path],
    memo: Dict[Path, Set[str]],
    seen_names: Set[str],
    result: List[str],
) -> None:
    for stmt in _iter_module_level_statements(tree):
        if not isinstance(stmt, ast.ImportFrom) or not _is_local_nk_module(
            stmt.module or "", level=stmt.level
        ):
            continue
        for mod_file, aliases in _group_import_from_aliases(stmt, roots, cur_dir).items():
            wanted = None if any(a.name == "*" for a in aliases) else {a.name for a in aliases}
            _merge_imported_aliases(
                aliases,
                _load_local_mod_classes(mod_file, wanted, roots, seen_visited, memo),
                seen_names,
                result,
            )


def _collect_lazy_class_exports(
    tree: ast.AST,
    roots: List[Path],
    cur_dir: Path,
    seen_visited: Set[Path],
    memo: Dict[Path, Set[str]],
    seen_names: Set[str],
    result: List[str],
) -> None:
    for mod_name, pairs in group_lazy_export_pairs_by_module(tree).items():
        if not _is_local_nk_module(mod_name, allow_dot=True):
            continue
        if (mod_file := resolve_dotted_module_file(mod_name, roots, cur_dir=cur_dir)) is None:
            continue
        avail = _load_local_mod_classes(
            mod_file, {orig for orig, _ in pairs}, roots, seen_visited, memo
        )
        for orig_sym, export_sym in pairs:
            if orig_sym in avail and export_sym not in seen_names:
                seen_names.add(export_sym)
                result.append(export_sym)


def collect_exported_class_names(
    tree: ast.AST,
    file_path: Path,
    search_roots: Optional[Sequence[Path]] = None,
    visited: Optional[Set[Path]] = None,
    _memo: Optional[Dict[Path, Set[str]]] = None,
) -> List[str]:
    """
    Raccoglie le ClassDef dirette e quelle riesportate localmente via ImportFrom o _LAZY_EXPORT_MAP.
    """
    memo, seen_visited = (_memo if _memo is not None else {}), set(visited or ())
    cur_resolved: Optional[Path] = None
    try:
        cur_resolved = file_path.resolve()
        if cur_resolved in memo:
            return sorted(memo[cur_resolved])
        seen_visited.add(cur_resolved)
    except OSError:
        pass
    roots, cur_dir = (
        (list(search_roots) if search_roots else resolve_scripts_search_roots(file_path)),
        file_path.parent,
    )
    result = [node.name for node in getattr(tree, "body", []) if isinstance(node, ast.ClassDef)]
    seen_names: Set[str] = set(result)
    _collect_imported_class_exports(tree, roots, cur_dir, seen_visited, memo, seen_names, result)
    _collect_lazy_class_exports(tree, roots, cur_dir, seen_visited, memo, seen_names, result)
    if cur_resolved is not None:
        memo[cur_resolved] = set(result)
    return result


__all__ = [
    "_CLASS_EXPORT_CACHE",
    "_collect_imported_class_exports",
    "_collect_lazy_class_exports",
    "_is_local_nk_module",
    "_iter_module_level_statements",
    "_load_local_mod_classes",
    "_merge_imported_aliases",
    "_parse_lazy_export_entry",
    "_push_block_children",
    "_resolve_rel_module_parts",
    "collect_exported_class_names",
    "extract_lazy_export_map",
    "extract_lazy_export_specs",
    "group_lazy_export_pairs_by_module",
    "group_lazy_exports_by_module",
    "resolve_dotted_module_file",
    "resolve_scripts_search_roots",
]
