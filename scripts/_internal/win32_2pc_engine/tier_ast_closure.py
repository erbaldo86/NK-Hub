# -*- coding: utf-8 -*-
"""Chiusura AST transitiva e estrazione import dinamici/runpy per tier_classifier (pure stdlib -S)."""

from __future__ import annotations

import ast
from collections import deque
import threading
from pathlib import Path
from typing import Deque, Dict, FrozenSet, List, Optional, Sequence, Tuple, Union

_FILE_AST_CACHE: Dict[Tuple[str, int, int], Tuple[Tuple[str, ...], Tuple[str, ...], bool]] = {}
_CLOSURE_BATCH_CACHE: Dict[Tuple[str, str], Tuple[Tuple[Tuple[str, int, int], ...], Tuple[Tuple[str, int, int], ...], FrozenSet[str], Tuple[str, ...]]] = {}
_CACHE_LOCK = threading.Lock()


def _resolve_overlay_file(root: Path, stg: Optional[Path], rel_posix: str) -> Optional[Path]:
    if stg is not None and (stg_cand := stg / rel_posix).is_file():
        return stg_cand
    prod_cand = root / rel_posix
    return prod_cand if prod_cand.is_file() else None


def _iter_overlay_files(root: Path, stg: Optional[Path], rel_posix: str) -> List[Path]:
    out: List[Path] = []
    prod_cand = root / rel_posix
    if prod_cand.is_file():
        out.append(prod_cand)
    if stg is not None:
        stg_cand = stg / rel_posix
        if stg_cand.is_file() and stg_cand != prod_cand:
            out.append(stg_cand)
    return out


def _build_dotted_rel_candidates(base: str, parts: List[str]) -> List[str]:
    cands: List[str] = ["scripts/__init__.py"] if base == "scripts/" else []
    for idx in range(1, len(parts)):
        cands.append(f"{base}{'/'.join(parts[:idx])}/__init__.py")
    stem = f"{base}{'/'.join(parts)}"
    cands.extend((f"{stem}.py", f"{stem}/__init__.py"))
    return cands


def _dotted_to_rel_candidates(root: Path, stg: Optional[Path], dotted: str) -> List[str]:
    clean = str(dotted or "").strip(".")
    if not clean:
        return []
    parts = [p for p in clean.split(".") if p]
    prefixes = ("scripts/", "") if parts[0] != "scripts" else ("",)
    found: List[str] = []
    for base in prefixes:
        for rel in _build_dotted_rel_candidates(base, parts):
            if _resolve_overlay_file(root, stg, rel) is not None and rel not in found:
                found.append(rel)
    return found


def _resolve_relative_import_base(cur_rel: str, level: int) -> Optional[str]:
    parts = cur_rel.split("/")
    if parts and parts[0] == "scripts":
        parts = parts[1:]
    pkg_parts = parts[:-1]
    ascend = max(0, level - 1)
    if ascend > len(pkg_parts):
        return None
    return ".".join(pkg_parts[: len(pkg_parts) - ascend])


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
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                consts[stmt.targets[0].id] = stmt.value.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                consts[stmt.target.id] = stmt.value.value
    return consts


def _extract_str_ref(node: ast.AST, str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if str_consts and isinstance(node, ast.Name):
        return str_consts.get(node.id)
    return None


def _extract_call_arg_str(
    node: ast.Call, pos_idx: int, kw_names: Tuple[str, ...], str_consts: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    if len(node.args) > pos_idx and (val := _extract_str_ref(node.args[pos_idx], str_consts)) is not None:
        return val
    for kw in node.keywords:
        if kw.arg in kw_names and (val := _extract_str_ref(kw.value, str_consts)) is not None:
            return val
    return None


def _extract_call_package_literal(node: ast.Call, str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    raw_pkg = _extract_call_arg_str(node, 1, ("package",), str_consts)
    return raw_pkg.strip(".") if raw_pkg is not None else None


def _resolve_dynamic_relative_target(
    raw_mod: str, node: ast.Call, cur_rel: str, str_consts: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    if not raw_mod.startswith("."):
        return raw_mod
    level = len(raw_mod) - len(raw_mod.lstrip("."))
    tail = raw_mod[level:]
    pkg_lit = _extract_call_package_literal(node, str_consts)
    if pkg_lit is None:
        base = _resolve_relative_import_base(cur_rel, level)
    else:
        pkg_parts = [p for p in pkg_lit.split(".") if p]
        ascend = max(0, level - 1)
        base = None if ascend > len(pkg_parts) else ".".join(pkg_parts[: len(pkg_parts) - ascend])
    if base is None:
        return None
    return ".".join(p for p in (base, tail) if p) or None


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def _extract_dynamic_import(
    node: ast.Call, cur_rel: str = "", str_consts: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    cname = _call_name(node)
    if cname == "import_module":
        if (raw_m := _extract_call_arg_str(node, 0, ("name",), str_consts)) is not None:
            return _resolve_dynamic_relative_target(raw_m, node, cur_rel, str_consts)
    elif cname in ("__import__", "run_module"):
        kw_n = ("name",) if cname == "__import__" else ("mod_name",)
        if (raw_m := _extract_call_arg_str(node, 0, kw_n, str_consts)) is not None:
            return _resolve_dynamic_relative_target(raw_m, node, cur_rel, str_consts)
    elif cname == "spec_from_file_location":
        if (raw_m := _extract_call_arg_str(node, 0, ("name",), str_consts)) and "." in raw_m:
            return raw_m.strip(".")
    return None


def _extract_dynamic_file_paths(node: ast.Call, str_consts: Optional[Dict[str, str]] = None) -> List[str]:
    cname = _call_name(node)
    if cname == "run_path":
        raw_p = _extract_call_arg_str(node, 0, ("path_name",), str_consts)
        return [raw_p] if raw_p else []
    if cname == "spec_from_file_location":
        raw_p = _extract_call_arg_str(node, 1, ("location",), str_consts)
        return [raw_p] if raw_p else []
    return []


def _extract_lazy_export_map_modules(tree: ast.AST) -> List[str]:
    str_consts = _collect_top_level_str_consts(tree)
    mods: List[str] = []
    for stmt in getattr(tree, "body", ()):
        val_node: Optional[ast.expr] = None
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_LAZY_EXPORT_MAP" for t in stmt.targets):
            val_node = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "_LAZY_EXPORT_MAP":
            val_node = stmt.value
        if not isinstance(val_node, ast.Dict):
            continue
        for entry_val in val_node.values:
            target = entry_val.elts[0] if isinstance(entry_val, (ast.Tuple, ast.List)) and entry_val.elts else entry_val
            if (mod_s := _extract_str_ref(target, str_consts)) and mod_s.strip():
                mods.append(mod_s.strip())
    return mods


def _extract_import_modules_and_paths(cur_rel: str, tree: ast.AST) -> Tuple[List[str], List[str]]:
    str_consts = _collect_top_level_str_consts(tree)
    modules: List[str] = _extract_lazy_export_map_modules(tree)
    file_paths: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names if alias.name)
        elif isinstance(node, ast.ImportFrom):
            modules.extend(_extract_from_import(cur_rel, node))
        elif isinstance(node, ast.Call):
            if (dyn := _extract_dynamic_import(node, cur_rel, str_consts)):
                modules.append(dyn)
            file_paths.extend(_extract_dynamic_file_paths(node, str_consts))
    return modules, file_paths


def _extract_import_modules(cur_rel: str, tree: ast.AST) -> List[str]:
    return _extract_import_modules_and_paths(cur_rel, tree)[0]


def _build_safe_path_cands(cur_rel: str, raw_path: str) -> List[str]:
    clean = str(raw_path or "").replace("\\", "/").strip()
    while clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return []
    cur_parent = Path(cur_rel).parent.as_posix()
    raw_cands = [clean, f"scripts/{clean}"] + ([f"{cur_parent}/{clean}"] if cur_parent and cur_parent != "." else [])
    out: List[str] = []
    for cand in raw_cands:
        parts = [p for p in cand.split("/") if p and p != "."]
        if parts and ".." not in parts:
            out.append("/".join(parts))
    return out


def _resolve_file_path_candidates(root: Path, stg: Optional[Path], cur_rel: str, raw_path: str) -> List[str]:
    found: List[str] = []
    for norm in _build_safe_path_cands(cur_rel, raw_path):
        if _resolve_overlay_file(root, stg, norm) is not None and norm not in found:
            found.append(norm)
    return found


def _parse_cached_file_refs(fp: Path, cur: str) -> Tuple[Tuple[str, ...], Tuple[str, ...], bool]:
    try:
        st = fp.stat()
        key = (str(fp), int(st.st_mtime_ns), int(st.st_size))
        with _CACHE_LOCK:
            if (hit := _FILE_AST_CACHE.get(key)) is not None:
                return hit
    except OSError:
        key = None
    try:
        tree = ast.parse(fp.read_text(encoding="utf-8-sig", errors="replace"), filename=cur)
        mods, fpaths = _extract_import_modules_and_paths(cur, tree)
        res = (tuple(mods), tuple(fpaths), False)
    except SyntaxError:
        res = ((), (), True)
    if key is not None:
        with _CACHE_LOCK:
            if len(_FILE_AST_CACHE) >= 512:
                _FILE_AST_CACHE.clear()
            _FILE_AST_CACHE[key] = res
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
    root: Path, stg: Optional[Path], fp: Path, cur: str, visited: Dict[str, str],
    queue: Deque[str], syn_errors: List[str],
) -> None:
    mods, fpaths, had_syn = _parse_cached_file_refs(fp, cur)
    if had_syn and cur not in syn_errors:
        syn_errors.append(cur)
    for mod_name in mods:
        for cand in _dotted_to_rel_candidates(root, stg, mod_name):
            if cand.lower() not in visited:
                queue.append(cand)
    for raw_fp in fpaths:
        for cand in _resolve_file_path_candidates(root, stg, cur, raw_fp):
            if cand.lower() not in visited:
                queue.append(cand)


def _run_closure_bfs(
    root: Path, stg: Optional[Path], entrypoints: Sequence[str],
) -> Tuple[FrozenSet[str], Tuple[str, ...], Tuple[Tuple[str, int, int], ...]]:
    queue: Deque[str] = deque(ep for ep in entrypoints if _resolve_overlay_file(root, stg, ep) is not None)
    visited: Dict[str, str] = {}
    dep_stats: List[Tuple[str, int, int]] = []
    syn_errors: List[str] = []
    while queue:
        cur = queue.popleft()
        files = _iter_overlay_files(root, stg, cur)
        if cur.lower() in visited or not files:
            continue
        visited[cur.lower()] = cur
        for fp in files:
            dep_stats.append((str(fp), int(fp.stat().st_mtime_ns), int(fp.stat().st_size))) if fp.exists() else None
            _enqueue_refs(root, stg, fp, cur, visited, queue, syn_errors)
    return frozenset(visited.values()), tuple(syn_errors), tuple(dep_stats)


def compute_verifier_ast_closure_with_status(
    repo_root: Union[str, Path], entrypoints: Sequence[str], *, staging_dir: Optional[Union[str, Path]] = None,
) -> Tuple[FrozenSet[str], List[str]]:
    """Calcola la chiusura AST BFS con deque, cache batch e tracking SyntaxError fail-closed."""
    root = Path(repo_root).resolve()
    stg = Path(staging_dir).resolve() if staging_dir is not None else None
    batch_key, stg_snap = (str(root), str(stg) if stg is not None else ""), _snapshot_dir_py_stats(stg)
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
