# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib AST import/path closure BFS and overlay cache for tier_classifier.
"""Chiusura AST transitiva, estrazione import dinamici/lazy e cache stat (pure stdlib)."""

from __future__ import annotations

import ast
import hashlib
import os
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple, Union

_FILE_AST_CACHE: Dict[Tuple[str, int, int], Tuple[Tuple[str, ...], Tuple[str, ...], bool]] = {}
_CONTENT_AST_CACHE: Dict[Tuple[str, str], Tuple[Tuple[str, ...], Tuple[str, ...], bool]] = {}
_CLOSURE_BATCH_CACHE: Dict[
    Tuple[str, str, Tuple[str, ...]],
    Tuple[
        Tuple[Tuple[str, int, int], ...],
        Tuple[Tuple[str, int, int], ...],
        FrozenSet[str],
        Tuple[str, ...],
    ],
] = {}
_CACHE_LOCK = threading.Lock()
_DYN_IMPORT_KWS: Tuple[str, ...] = (
    "import_module",
    "__import__",
    "run_module",
    "spec_from_file_location",
    "run_path",
)
_DYN_PATH_SPECS: Dict[str, Tuple[int, Tuple[str, ...]]] = {
    "run_path": (0, ("path_name",)),
    "spec_from_file_location": (1, ("location",)),
}


@dataclass
class _ClosureBfsState:
    visited: Dict[str, str]
    queue: Deque[str]
    syn_errors: List[str]
    seen_mods: Set[str]
    exist_cache: Dict[str, bool]
    top_filter: Optional[Dict[str, FrozenSet[str]]]


def _resolve_overlay_file(root: Path, stg: Optional[Path], rel_posix: str) -> Optional[Path]:
    if stg is not None and (stg_cand := stg / rel_posix).is_file():
        return stg_cand
    prod_cand = root / rel_posix
    return prod_cand if prod_cand.is_file() else None


def _iter_overlay_files(root: Path, stg: Optional[Path], rel_posix: str) -> List[Path]:
    prod_cand = root / rel_posix
    out: List[Path] = [prod_cand] if prod_cand.is_file() else []
    if stg is not None and (stg_cand := stg / rel_posix).is_file() and stg_cand != prod_cand:
        out.append(stg_cand)
    return out


def _collect_top_names(base: Optional[Path]) -> FrozenSet[str]:
    if base is None or not base.is_dir():
        return frozenset()
    try:
        with os.scandir(base) as it:
            return frozenset(ent.name[:-3] if ent.name.endswith(".py") else ent.name for ent in it)
    except OSError:
        return frozenset()


def _build_top_filter(root: Path, stg: Optional[Path]) -> Dict[str, FrozenSet[str]]:
    return {
        "scripts/": _collect_top_names(root / "scripts")
        | _collect_top_names(stg / "scripts" if stg else None),
        "": _collect_top_names(root) | _collect_top_names(stg),
    }


def _build_dotted_rel_candidates(base: str, parts: List[str]) -> List[str]:
    cands: List[str] = ["scripts/__init__.py"] if base == "scripts/" else []
    cands.extend(f"{base}{'/'.join(parts[:idx])}/__init__.py" for idx in range(1, len(parts)))
    stem = f"{base}{'/'.join(parts)}"
    cands.extend((f"{stem}.py", f"{stem}/__init__.py"))
    return cands


def _overlay_rel_exists(
    root: Path, stg: Optional[Path], rel: str, cache: Optional[Dict[str, bool]]
) -> bool:
    if cache is None:
        return _resolve_overlay_file(root, stg, rel) is not None
    if rel not in cache:
        cache[rel] = _resolve_overlay_file(root, stg, rel) is not None
    return cache[rel]


def _dotted_to_rel_candidates(
    root: Path,
    stg: Optional[Path],
    dotted: str,
    cache: Optional[Dict[str, bool]] = None,
    top_filter: Optional[Dict[str, FrozenSet[str]]] = None,
) -> List[str]:
    clean = str(dotted or "").strip(".")
    if not clean:
        return []
    parts = [p for p in clean.split(".") if p]
    raw_prefs: Tuple[str, ...] = ("scripts/", "") if parts[0] != "scripts" else ("",)
    bases = (
        raw_prefs
        if top_filter is None
        else tuple(b for b in raw_prefs if parts[0] in top_filter.get(b, ()))
    )
    found: List[str] = []
    for base in bases:
        for rel in _build_dotted_rel_candidates(base, parts):
            if rel not in found and _overlay_rel_exists(root, stg, rel, cache):
                found.append(rel)
    return found


def _resolve_relative_import_base(cur_rel: str, level: int) -> Optional[str]:
    parts = cur_rel.split("/")
    if parts and parts[0] == "scripts":
        parts = parts[1:]
    pkg_parts, ascend = parts[:-1], max(0, level - 1)
    return None if ascend > len(pkg_parts) else ".".join(pkg_parts[: len(pkg_parts) - ascend])


def _extract_from_import(cur_rel: str, node: ast.ImportFrom) -> List[str]:
    base = _resolve_relative_import_base(cur_rel, node.level) if node.level > 0 else ""
    if base is None:
        return []
    mod_name = ".".join(p for p in (base, node.module or "") if p)
    out: List[str] = [mod_name] if mod_name else []
    for alias in node.names:
        if alias.name and alias.name != "*":
            out.append(f"{mod_name}.{alias.name}" if mod_name else alias.name)
    return out


def _collect_top_level_str_consts(tree: ast.AST) -> Dict[str, str]:
    consts: Dict[str, str] = {}
    for stmt in getattr(tree, "body", ()):
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                consts[stmt.targets[0].id] = stmt.value.value
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.value is not None
        ):
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                consts[stmt.target.id] = stmt.value.value
    return consts


def _extract_str_ref(node: ast.AST, str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return str_consts.get(node.id) if (str_consts and isinstance(node, ast.Name)) else None


def _extract_call_arg_str(
    node: ast.Call,
    pos_idx: int,
    kw_names: Tuple[str, ...],
    str_consts: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    if (
        len(node.args) > pos_idx
        and (val := _extract_str_ref(node.args[pos_idx], str_consts)) is not None
    ):
        return val
    for kw in node.keywords:
        if kw.arg in kw_names and (val := _extract_str_ref(kw.value, str_consts)) is not None:
            return val
    return None


def _extract_call_package_literal(
    node: ast.Call, str_consts: Optional[Dict[str, str]] = None
) -> Optional[str]:
    raw_pkg = _extract_call_arg_str(node, 1, ("package",), str_consts)
    return raw_pkg.strip(".") if raw_pkg is not None else None


def _resolve_dynamic_relative_target(
    raw_mod: str, node: ast.Call, cur_rel: str, str_consts: Optional[Dict[str, str]] = None
) -> Optional[str]:
    if not raw_mod.startswith("."):
        return raw_mod
    level = len(raw_mod) - len(raw_mod.lstrip("."))
    tail, pkg_lit = raw_mod[level:], _extract_call_package_literal(node, str_consts)
    if pkg_lit is None:
        base = _resolve_relative_import_base(cur_rel, level)
    else:
        pkg_parts, ascend = [p for p in pkg_lit.split(".") if p], max(0, level - 1)
        base = None if ascend > len(pkg_parts) else ".".join(pkg_parts[: len(pkg_parts) - ascend])
    return None if base is None else (".".join(p for p in (base, tail) if p) or None)


def _call_name(node: ast.Call) -> str:
    return (
        node.func.id
        if isinstance(node.func, ast.Name)
        else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
    )


def _extract_dynamic_import(
    node: ast.Call, cur_rel: str = "", str_consts: Optional[Dict[str, str]] = None
) -> Optional[str]:
    cname = _call_name(node)
    if cname in ("import_module", "__import__", "run_module"):
        kw_n = ("mod_name",) if cname == "run_module" else ("name",)
        if (raw_m := _extract_call_arg_str(node, 0, kw_n, str_consts)) is not None:
            return _resolve_dynamic_relative_target(raw_m, node, cur_rel, str_consts)
    elif cname == "spec_from_file_location":
        if (raw_m := _extract_call_arg_str(node, 0, ("name",), str_consts)) and "." in raw_m:
            return raw_m.strip(".")
    return None


def _extract_dynamic_file_paths(
    node: ast.Call, str_consts: Optional[Dict[str, str]] = None
) -> List[str]:
    spec = _DYN_PATH_SPECS.get(_call_name(node))
    return (
        [raw_p]
        if (spec and (raw_p := _extract_call_arg_str(node, spec[0], spec[1], str_consts)))
        else []
    )


def _find_lazy_map_dict(stmt: ast.AST) -> Tuple[str, Optional[ast.Dict]]:
    targets = (
        stmt.targets
        if isinstance(stmt, ast.Assign)
        else ([stmt.target] if isinstance(stmt, ast.AnnAssign) else ())
    )
    val_node = getattr(stmt, "value", None)
    if not isinstance(val_node, ast.Dict):
        return "", None
    for target in targets:
        if isinstance(target, ast.Name) and target.id in ("_LAZY_EXPORT_MAP", "_LAZY_SUB_MAP"):
            return target.id, val_node
    return "", None


def _extract_lazy_map_entry(
    entry_val: ast.AST, target_name: str, pkg_base: str, str_consts: Dict[str, str]
) -> Optional[str]:
    target = (
        entry_val.elts[0]
        if isinstance(entry_val, (ast.Tuple, ast.List)) and entry_val.elts
        else entry_val
    )
    mod_s = _extract_str_ref(target, str_consts)
    clean_m = mod_s.strip() if mod_s else ""
    if not clean_m:
        return None
    if target_name == "_LAZY_SUB_MAP" and pkg_base and "." not in clean_m:
        return f"{pkg_base}.{clean_m}"
    return clean_m


def _extract_lazy_export_map_modules(tree: ast.AST, cur_rel: str = "") -> List[str]:
    str_consts = _collect_top_level_str_consts(tree)
    cur_parts = [p for p in str(cur_rel or "").replace("\\", "/").split("/") if p]
    if cur_parts and cur_parts[0] == "scripts":
        cur_parts = cur_parts[1:]
    pkg_base = ".".join(cur_parts[:-1]) if cur_parts and cur_parts[-1] == "__init__.py" else ""
    mods: List[str] = []
    for stmt in getattr(tree, "body", ()):
        target_name, val_node = _find_lazy_map_dict(stmt)
        if val_node is None:
            continue
        for entry_val in val_node.values:
            if resolved := _extract_lazy_map_entry(entry_val, target_name, pkg_base, str_consts):
                mods.append(resolved)
    return mods


def _iter_stmt_nodes(tree: ast.AST) -> List[ast.AST]:
    out: List[ast.AST] = []
    stack: List[ast.AST] = list(reversed(getattr(tree, "body", ())))
    while stack:
        cur = stack.pop()
        out.append(cur)
        for attr in ("cases", "handlers", "finalbody", "orelse", "body"):
            if sub := getattr(cur, attr, None):
                stack.extend(reversed(sub))
    return out


def _walk_ref_nodes(tree: ast.AST, scan_calls: bool) -> Tuple[Dict[str, str], Any]:
    return (
        (_collect_top_level_str_consts(tree), ast.walk(tree))
        if scan_calls
        else ({}, _iter_stmt_nodes(tree))
    )


def _visit_import_node(
    node: ast.AST,
    cur_rel: str,
    scan_calls: bool,
    str_consts: Dict[str, str],
    modules: List[str],
    file_paths: List[str],
) -> None:
    if isinstance(node, ast.Import):
        modules.extend(alias.name for alias in node.names if alias.name)
    elif isinstance(node, ast.ImportFrom):
        modules.extend(_extract_from_import(cur_rel, node))
    elif scan_calls and isinstance(node, ast.Call):
        if dyn := _extract_dynamic_import(node, cur_rel, str_consts):
            modules.append(dyn)
        file_paths.extend(_extract_dynamic_file_paths(node, str_consts))


def _extract_import_modules_and_paths(
    cur_rel: str, tree: ast.AST, *, scan_calls: bool = True
) -> Tuple[List[str], List[str]]:
    modules, file_paths = _extract_lazy_export_map_modules(tree, cur_rel=cur_rel), []
    str_consts, nodes = _walk_ref_nodes(tree, scan_calls)
    for node in nodes:
        _visit_import_node(node, cur_rel, scan_calls, str_consts, modules, file_paths)
    return modules, file_paths


def _build_safe_path_cands(cur_rel: str, raw_path: str) -> List[str]:
    clean = str(raw_path or "").replace("\\", "/").strip()
    while clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return []
    cur_parent = Path(cur_rel).parent.as_posix()
    raw_cands = [clean, f"scripts/{clean}"] + (
        [f"{cur_parent}/{clean}"] if cur_parent and cur_parent != "." else []
    )
    out: List[str] = []
    for cand in raw_cands:
        parts = [p for p in cand.split("/") if p and p != "."]
        if parts and ".." not in parts:
            out.append("/".join(parts))
    return out


def _resolve_file_path_candidates(
    root: Path, stg: Optional[Path], cur_rel: str, raw_path: str
) -> List[str]:
    return list(
        dict.fromkeys(
            n
            for n in _build_safe_path_cands(cur_rel, raw_path)
            if _resolve_overlay_file(root, stg, n) is not None
        )
    )


def _store_ast_cache_entry(
    key: Any, ckey: Tuple[str, str], res: Tuple[Tuple[str, ...], Tuple[str, ...], bool]
) -> None:
    with _CACHE_LOCK:
        if len(_CONTENT_AST_CACHE) >= 512:
            _CONTENT_AST_CACHE.clear()
        _CONTENT_AST_CACHE[ckey] = res
        if key is not None:
            if len(_FILE_AST_CACHE) >= 512:
                _FILE_AST_CACHE.clear()
            _FILE_AST_CACHE[key] = res


def _parse_raw_file_refs(
    raw_bytes: bytes, cur: str
) -> Tuple[Tuple[str, ...], Tuple[str, ...], bool]:
    try:
        src_text = raw_bytes.decode("utf-8-sig", errors="replace")
        has_dyn = (not src_text.isascii()) or any(kw in src_text for kw in _DYN_IMPORT_KWS)
        mods, fpaths = _extract_import_modules_and_paths(
            cur, ast.parse(src_text, filename=cur), scan_calls=has_dyn
        )
        return (tuple(mods), tuple(fpaths), False)
    except SyntaxError:
        return ((), (), True)


def _parse_cached_file_refs(fp: Path, cur: str) -> Tuple[Tuple[str, ...], Tuple[str, ...], bool]:
    try:
        st = fp.stat()
        key: Optional[Tuple[str, int, int]] = (str(fp), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        key = None
    with _CACHE_LOCK:
        if key is not None and (hit := _FILE_AST_CACHE.get(key)) is not None:
            return hit
    raw_bytes = fp.read_bytes()
    ckey = (cur, hashlib.sha256(raw_bytes).hexdigest())
    with _CACHE_LOCK:
        if (chit := _CONTENT_AST_CACHE.get(ckey)) is not None:
            if key is not None and len(_FILE_AST_CACHE) < 512:
                _FILE_AST_CACHE[key] = chit
            return chit
    res = _parse_raw_file_refs(raw_bytes, cur)
    _store_ast_cache_entry(key, ckey, res)
    return res


def _snapshot_dir_py_stats(base_dir: Optional[Path]) -> Tuple[Tuple[str, int, int], ...]:
    if base_dir is None or not base_dir.is_dir():
        return ()
    out: List[Tuple[str, int, int]] = []
    for fp in sorted(base_dir.rglob("*.py")):
        try:
            st = fp.stat()
            out.append((str(fp), int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            out.append((str(fp), -1, -1))
    return tuple(out)


def _stats_still_match(stats: Tuple[Tuple[str, int, int], ...]) -> bool:
    for fp_s, mtime_ns, size in stats:
        try:
            st = Path(fp_s).stat()
            if int(st.st_mtime_ns) != mtime_ns or int(st.st_size) != size:
                return False
        except OSError:
            return False
    return True


def _enqueue_refs(
    root: Path,
    stg: Optional[Path],
    fp: Path,
    cur: str,
    state: _ClosureBfsState,
) -> None:
    mods, fpaths, had_syn = _parse_cached_file_refs(fp, cur)
    if had_syn and cur not in state.syn_errors:
        state.syn_errors.append(cur)
    for mod_name in mods:
        if mod_name not in state.seen_mods:
            state.seen_mods.add(mod_name)
            state.queue.extend(
                c
                for c in _dotted_to_rel_candidates(
                    root, stg, mod_name, state.exist_cache, state.top_filter
                )
                if c.lower() not in state.visited
            )
    for raw_fp in fpaths:
        state.queue.extend(
            c
            for c in _resolve_file_path_candidates(root, stg, cur, raw_fp)
            if c.lower() not in state.visited
        )


def _run_closure_bfs(
    root: Path, stg: Optional[Path], entrypoints: Sequence[str]
) -> Tuple[FrozenSet[str], Tuple[str, ...], Tuple[Tuple[str, int, int], ...]]:
    state = _ClosureBfsState(
        visited={},
        queue=deque(ep for ep in entrypoints if _resolve_overlay_file(root, stg, ep) is not None),
        syn_errors=[],
        seen_mods=set(),
        exist_cache={},
        top_filter=_build_top_filter(root, stg),
    )
    dep_stats: List[Tuple[str, int, int]] = []
    while state.queue:
        cur = state.queue.popleft()
        files = _iter_overlay_files(root, stg, cur)
        if cur.lower() in state.visited or not files:
            continue
        state.visited[cur.lower()] = cur
        for fp in files:
            if fp.exists():
                dep_stats.append((str(fp), int(fp.stat().st_mtime_ns), int(fp.stat().st_size)))
            _enqueue_refs(root, stg, fp, cur, state)
    return frozenset(state.visited.values()), tuple(state.syn_errors), tuple(dep_stats)


def compute_verifier_ast_closure_with_status(
    repo_root: Union[str, Path],
    entrypoints: Sequence[str],
    *,
    staging_dir: Optional[Union[str, Path]] = None,
) -> Tuple[FrozenSet[str], List[str]]:
    """Calcola la chiusura AST BFS con deque, cache batch e tracking SyntaxError fail-closed."""
    root = Path(repo_root).resolve()
    stg = Path(staging_dir).resolve() if staging_dir is not None else None
    ep_key = tuple(entrypoints)
    batch_key, stg_snap = (
        (str(root), str(stg) if stg is not None else "", ep_key),
        _snapshot_dir_py_stats(stg),
    )
    with _CACHE_LOCK:
        cached = _CLOSURE_BATCH_CACHE.get(batch_key)
    if cached is not None and cached[0] == stg_snap and _stats_still_match(cached[1]):
        return cached[2], list(cached[3])
    closure_res, syn_tup, dep_stats = _run_closure_bfs(root, stg, entrypoints)
    with _CACHE_LOCK:
        if len(_CLOSURE_BATCH_CACHE) >= 16:
            _CLOSURE_BATCH_CACHE.clear()
        _CLOSURE_BATCH_CACHE[batch_key] = (stg_snap, dep_stats, closure_res, syn_tup)
    return closure_res, list(syn_tup)


__all__ = [
    "_CACHE_LOCK",
    "_CLOSURE_BATCH_CACHE",
    "_CONTENT_AST_CACHE",
    "_ClosureBfsState",
    "_DYN_IMPORT_KWS",
    "_DYN_PATH_SPECS",
    "_FILE_AST_CACHE",
    "_build_dotted_rel_candidates",
    "_build_safe_path_cands",
    "_build_top_filter",
    "_call_name",
    "_collect_top_level_str_consts",
    "_collect_top_names",
    "_dotted_to_rel_candidates",
    "_enqueue_refs",
    "_extract_call_arg_str",
    "_extract_call_package_literal",
    "_extract_dynamic_file_paths",
    "_extract_dynamic_import",
    "_extract_from_import",
    "_extract_import_modules_and_paths",
    "_extract_lazy_export_map_modules",
    "_extract_lazy_map_entry",
    "_extract_str_ref",
    "_find_lazy_map_dict",
    "_iter_overlay_files",
    "_iter_stmt_nodes",
    "_overlay_rel_exists",
    "_parse_cached_file_refs",
    "_parse_raw_file_refs",
    "_resolve_dynamic_relative_target",
    "_resolve_file_path_candidates",
    "_resolve_overlay_file",
    "_resolve_relative_import_base",
    "_run_closure_bfs",
    "_snapshot_dir_py_stats",
    "_stats_still_match",
    "_store_ast_cache_entry",
    "_visit_import_node",
    "_walk_ref_nodes",
    "compute_verifier_ast_closure_with_status",
]
