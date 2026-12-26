# [ROLE]: High-density AST repo-map orchestrator, facade resolver, and cross-module linker.
"""Orchestratore della High-Density AST Repo-Map, risoluzione facade e collegamento cross-modulo."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import hashlib
import os
import stat
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.ast_repo_mapper import (
    AtomicCacheManager,
    CACHE_SCHEMA_VERSION,
    DEFAULT_EXCLUDED_DIRS,
    EdgeType,  # noqa: F401
    RepoMapConfig,
    RepoMapResult,
    SymbolEdge,
    SymbolGraph,
    SymbolNode,
    SymbolType,
)
from _internal.ast_repo_mapper.ranking_and_slicing import (
    PersonalizedPageRank,
    _can_reuse_repo_map_cache,
    _resolve_disk_cache_target,
    link_cross_file_calls_impl,
    link_cross_module_edges_impl,
    render_expanded_module_impl,  # noqa: F401
    render_inline_compact_module_impl,  # noqa: F401
    render_two_tier_map_impl,
)
from _internal.ast_repo_mapper.symbol_extractor import (
    PolyglotExtractor,
    ResilientParser,
    SymbolExtractor,
)
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nvme_storage_guards import is_temp_workspace  # noqa: F401
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

try:
    from _internal.nk_common.catalog import group_lazy_exports_by_module, resolve_dotted_module_file
except ImportError:  # pragma: no cover
    import _internal.nk_common as _nk_common_pkg

    _stg_common_dir = str(Path(__file__).resolve().parent.parent / "nk_common")
    if hasattr(_nk_common_pkg, "__path__") and _stg_common_dir not in _nk_common_pkg.__path__:
        _nk_common_pkg.__path__.insert(0, _stg_common_dir)
    from _internal.nk_common.catalog import group_lazy_exports_by_module, resolve_dotted_module_file

RACY_MTIME_WINDOW_NS = 2_000_000_000


@dataclass
class _FacadeCollectCtx:
    """Contesto condiviso per la raccolta ricorsiva dei re-export _internal.* di una facade."""

    roots: List[Path]
    facade_rel_str: str
    nodes: Dict[str, SymbolNode]
    edges: List[SymbolEdge]
    scope_calls: Dict[str, Set[str]]
    dep_stamps: Dict[str, Tuple[int, int, str]]
    visited: Set[Tuple[Path, Tuple[str, ...]]] = field(default_factory=set)


def read_and_stamp_file(path: Path) -> Tuple[str, Tuple[int, int, str]]:
    """Legge i byte una sola volta e restituisce (testo_utf8, (mtime_ns, size, sha256))."""
    with path.open("rb") as fh:
        raw = fh.read()
        st = os.fstat(fh.fileno())
    return raw.decode("utf-8-sig", errors="replace"), (
        st.st_mtime_ns,
        st.st_size,
        hashlib.sha256(raw).hexdigest(),
    )


def is_file_stamp_valid(
    path: Path, mtime_ns: int, size: int, sha256: str, cached_at_ns: Optional[int] = None
) -> bool:
    """Valida uno stamp file con verifica SHA-256 nella finestra racy-mtime."""
    if (
        not isinstance(sha256, str)
        or not sha256
        or type(mtime_ns) is not int
        or type(size) is not int
    ):
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_mtime_ns != mtime_ns or st.st_size != size:
        return False
    eff_cached = cached_at_ns if type(cached_at_ns) is int else None
    needs_hash = (
        eff_cached is None
        or abs(eff_cached - st.st_mtime_ns) <= RACY_MTIME_WINDOW_NS
        or abs(time.time_ns() - st.st_mtime_ns) <= RACY_MTIME_WINDOW_NS
    )
    if not needs_hash:
        return True
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() == sha256
    except OSError:
        return False


def _resolve_lane_scripts_cand(root_dir: Optional[Path], lane_id: Optional[str]) -> Optional[Path]:
    if root_dir is None or not lane_id:
        return None
    return resolve_staging_dir(root_dir, lane_id=lane_id)[0] / "scripts"


def _candidate_scripts_roots(
    file_path: Path, root_dir: Optional[Path], lane_id: Optional[str] = None
) -> List[Path]:
    """Restituisce le radici candidate per risolvere package _internal."""
    roots: List[Path] = []
    seen: Set[Path] = set()
    cands: List[Path] = []
    if (lane_scripts := _resolve_lane_scripts_cand(root_dir, lane_id)) is not None:
        cands.append(lane_scripts)
    if root_dir is not None:
        cands.append(root_dir / ".staging" / "scripts")
    cands.append(file_path.parent)
    if root_dir is not None:
        cands.append(root_dir / "scripts")
    for cand in cands:
        try:
            res = cand.resolve()
        except OSError:
            res = cand
        if res not in seen and cand.is_dir():
            seen.add(res)
            roots.append(cand)
    return roots


def _resolve_internal_file(
    mod_name: str,
    roots: List[Path],
) -> Optional[Path]:
    """Mappa un nome modulo _internal.* sul file .py corrispondente."""
    clean = mod_name[len("scripts.") :] if mod_name.startswith("scripts.") else mod_name
    if clean != "_internal" and not clean.startswith("_internal."):
        return None
    return resolve_dotted_module_file(clean, roots)


def _resolve_relative_module(
    current_mod: str,
    node_mod: Optional[str],
    level: int,
    current_file: Path,
) -> str:
    """Risolve un import relativo rispetto al package corrente dentro _internal."""
    if level <= 0:
        return node_mod or ""
    parts = current_mod.split(".")
    pkg_parts = parts if current_file.name == "__init__.py" else parts[:-1]
    trim = max(0, level - 1)
    base_parts = pkg_parts[: len(pkg_parts) - trim] if trim <= len(pkg_parts) else []
    if node_mod:
        base_parts.extend(node_mod.split("."))
    return ".".join(base_parts)


def _is_internal_mod_name(mod_name: Optional[str]) -> bool:
    """Verifica se il nome modulo appartiene al namespace interno _internal.*."""
    return bool(
        mod_name
        and (mod_name.startswith("_internal.") or mod_name.startswith("scripts._internal."))
    )


def _resolve_and_parse_internal_subfile(
    mod_name: str, wanted_names: Optional[Set[str]], ctx: _FacadeCollectCtx
) -> Optional[Tuple[Path, ast.AST, List[str]]]:
    """Risolve, marca e analizza in AST un sottomodulo _internal non ancora visitato."""
    sub_file = _resolve_internal_file(mod_name, ctx.roots)
    if sub_file is None:
        return None
    try:
        resolved_sub = sub_file.resolve()
        sub_content, stamp = read_and_stamp_file(sub_file)
    except OSError:
        return None
    visit_key = (resolved_sub, tuple(sorted(wanted_names)) if wanted_names is not None else ("*",))
    if visit_key in ctx.visited:
        return None
    ctx.visited.add(visit_key)
    ctx.dep_stamps[str(sub_file)] = stamp
    sub_tree, _ = ResilientParser.parse_safe(sub_content, filename=ctx.facade_rel_str)
    return (sub_file, sub_tree, sub_content.splitlines(keepends=True)) if sub_tree else None


def _collect_kept_symbol_ids(
    sub_ext: SymbolExtractor, wanted_names: Optional[Set[str]]
) -> Tuple[Set[str], Set[str]]:
    """Seleziona gli ID dei simboli top-level richiesti e i rispettivi discendenti."""
    kept_ids: Set[str] = set()
    kept_top_names: Set[str] = set()
    for node in sub_ext.graph.nodes.values():
        if node.symbol_type != SymbolType.IMPORT and node.parent_id is None:
            if wanted_names is None or node.name in wanted_names:
                kept_ids.add(node.id)
                kept_top_names.add(node.name)
    changed = True
    while changed:
        changed = False
        for node in sub_ext.graph.nodes.values():
            if node.id not in kept_ids and node.parent_id in kept_ids:
                kept_ids.add(node.id)
                changed = True
    return kept_ids, kept_top_names


def _merge_kept_sub_graph(
    sub_ext: SymbolExtractor, kept_ids: Set[str], ctx: _FacadeCollectCtx
) -> None:
    """Unisce nodi, archi e chiamate filtrati nel grafo aggregato della facade."""
    for nid in kept_ids:
        ctx.nodes.setdefault(nid, sub_ext.graph.nodes[nid])
    for edge in sub_ext.graph.edges:
        if edge.source_id in kept_ids and edge.target_id in kept_ids:
            ctx.edges.append(edge)
    for sc_id, sc_vals in sub_ext.scope_calls.items():
        if sc_id in kept_ids:
            ctx.scope_calls.setdefault(sc_id, set()).update(sc_vals)


def _resolve_importfrom_wanted(
    stmt: ast.ImportFrom, remaining: Optional[Set[str]]
) -> Tuple[bool, Set[str]]:
    if any(a.name == "*" for a in stmt.names):
        return True, (remaining if remaining is not None else set())
    names = {a.name for a in stmt.names}
    sub_wanted = names if remaining is None else (names & remaining)
    return (True, sub_wanted) if sub_wanted else (False, set())


def _pending_importfrom_targets(
    sub_tree: ast.Module,
    mod_name: str,
    sub_file: Path,
    remaining: Optional[Set[str]],
) -> List[Tuple[str, Set[str]]]:
    """Estrae i re-export ImportFrom verso moduli _internal ancora da risolvere."""
    pending: List[Tuple[str, Set[str]]] = []
    for stmt in sub_tree.body:
        if not isinstance(stmt, ast.ImportFrom):
            continue
        tgt_mod = _resolve_relative_module(mod_name, stmt.module, stmt.level, sub_file)
        if not _is_internal_mod_name(tgt_mod):
            continue
        keep, sub_wanted = _resolve_importfrom_wanted(stmt, remaining)
        if keep:
            pending.append((tgt_mod, sub_wanted))
    return pending


def _pending_lazy_targets(
    sub_tree: ast.Module,
    mod_name: str,
    sub_file: Path,
    remaining: Optional[Set[str]],
) -> List[Tuple[str, Set[str]]]:
    """Estrae gli export lazy verso moduli _internal ancora da risolvere."""
    pending: List[Tuple[str, Set[str]]] = []
    for raw_lazy_mod, lazy_names in group_lazy_exports_by_module(sub_tree).items():
        if raw_lazy_mod.startswith("."):
            stripped = raw_lazy_mod.lstrip(".")
            tgt_mod = _resolve_relative_module(
                mod_name, stripped or None, len(raw_lazy_mod) - len(stripped), sub_file
            )
        else:
            tgt_mod = raw_lazy_mod
        if not _is_internal_mod_name(tgt_mod):
            continue
        sub_wanted_lazy = set(lazy_names) if remaining is None else (set(lazy_names) & remaining)
        if sub_wanted_lazy:
            pending.append((tgt_mod, sub_wanted_lazy))
    return pending


def _collect_from_internal_module(
    mod_name: str, wanted_names: Optional[Set[str]], ctx: _FacadeCollectCtx
) -> None:
    """Estrae simboli esportati da un modulo _internal mantenendo module_path della facade."""
    parsed = _resolve_and_parse_internal_subfile(mod_name, wanted_names, ctx)
    if parsed is None:
        return
    sub_file, sub_tree, sub_lines = parsed
    sub_ext = SymbolExtractor(module_path=ctx.facade_rel_str, source_lines=sub_lines)
    sub_ext.visit(sub_tree)

    kept_ids, kept_top_names = _collect_kept_symbol_ids(sub_ext, wanted_names)
    _merge_kept_sub_graph(sub_ext, kept_ids, ctx)

    remaining = None if wanted_names is None else (wanted_names - kept_top_names)
    if (remaining is None or remaining) and isinstance(sub_tree, ast.Module):
        pending_targets = _pending_importfrom_targets(sub_tree, mod_name, sub_file, remaining)
        pending_targets.extend(_pending_lazy_targets(sub_tree, mod_name, sub_file, remaining))
        for tgt_mod, target_wanted in pending_targets:
            _collect_from_internal_module(tgt_mod, target_wanted or remaining, ctx)


def _collect_facade_reexports(tree: ast.Module, ctx: _FacadeCollectCtx) -> None:
    """Raccoglie i simboli re-esportati da _internal.* per uno script facade canonico."""
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and _is_internal_mod_name(stmt.module):
            wanted = (
                None if any(a.name == "*" for a in stmt.names) else {a.name for a in stmt.names}
            )
            _collect_from_internal_module(stmt.module or "", wanted, ctx)
    for mod_name, lazy_names in group_lazy_exports_by_module(tree).items():
        if _is_internal_mod_name(mod_name):
            _collect_from_internal_module(mod_name, set(lazy_names), ctx)


def extract_python_module_symbols(
    file_path: Path,
    rel_str: str,
    content: str,
    root_dir: Optional[Path] = None,
    *,
    lane_id: Optional[str] = None,
) -> Tuple[List[SymbolNode], List[SymbolEdge], Dict[str, Set[str]], List[List[Any]]]:
    """Estrae nodi, archi e chiamate da un .py includendo re-export _internal e _LAZY_EXPORT_MAP."""
    lines = content.splitlines(keepends=True)
    tree, _ = ResilientParser.parse_safe(content, filename=rel_str)
    extractor = SymbolExtractor(module_path=rel_str, source_lines=lines)
    if tree:
        extractor.visit(tree)

    nodes_map: Dict[str, SymbolNode] = dict(extractor.graph.nodes)
    edges_list: List[SymbolEdge] = list(extractor.graph.edges)
    scope_calls_map: Dict[str, Set[str]] = {k: set(v) for k, v in extractor.scope_calls.items()}
    dep_stamps: Dict[str, Tuple[int, int, str]] = {}

    is_canonical_script = rel_str.startswith("scripts/") or file_path.parent.name in (
        "scripts",
        "schemas",
    )
    if is_canonical_script and isinstance(tree, ast.Module):
        ctx = _FacadeCollectCtx(
            roots=_candidate_scripts_roots(file_path, root_dir, lane_id=lane_id),
            facade_rel_str=rel_str,
            nodes=nodes_map,
            edges=edges_list,
            scope_calls=scope_calls_map,
            dep_stamps=dep_stamps,
        )
        _collect_facade_reexports(tree, ctx)

    deps_meta = [[p, m, s, h] for p, (m, s, h) in sorted(dep_stamps.items())]
    return list(nodes_map.values()), edges_list, scope_calls_map, deps_meta


def are_internal_deps_fresh(deps: Any, cached_at_ns: Optional[int] = None) -> bool:
    """Verifica freschezza delle dipendenze _internal con fail-closed sulle vecchie 3-tuple."""
    if deps is None:
        return True
    if not isinstance(deps, (list, tuple)):
        return False
    for item in deps:
        if not isinstance(item, (list, tuple)) or len(item) != 4:
            return False
        dep_path_str, dep_mtime_ns, dep_size, dep_sha256 = item
        if not is_file_stamp_valid(
            Path(str(dep_path_str)), dep_mtime_ns, dep_size, dep_sha256, cached_at_ns=cached_at_ns
        ):
            return False
    return True


def internal_deps_still_valid(c_entry: Dict[str, Any], cached_at_ns: Optional[int] = None) -> bool:
    """Verifica se eventuali dipendenze _internal memorizzate in cache sono ancora valide."""
    eff_cached = cached_at_ns if cached_at_ns is not None else c_entry.get("cached_at_ns")
    return are_internal_deps_fresh(c_entry.get("internal_deps", ()), cached_at_ns=eff_cached)


_STAGING_OVERLAY_SUBDIRS: Tuple[str, ...] = (
    "scripts",
    "tests",
    "src",
    "src_app",
    "app",
    "frontend",
    "backend",
    "packages",
    "apps",
    "prisma",
    "migrations",
    "web",
    "client",
    "server",
)


def _record_supported_file(
    p: Path,
    rel_base: Path,
    excluded_dirs: Set[str],
    supported_exts: Set[str],
    file_map: Dict[str, Path],
    *,
    require_is_file: bool = False,
) -> None:
    if is_reparse_entry(p) or p.suffix.lower() not in supported_exts:
        return
    if require_is_file and not p.is_file():
        return
    try:
        rel_path = p.relative_to(rel_base)
    except ValueError:
        return
    if not any(part in excluded_dirs for part in rel_path.parts):
        file_map[str(rel_path).replace("\\", "/")] = p


def _scan_supported_tree(
    scan_root: Path,
    rel_base: Path,
    excluded_dirs: Set[str],
    supported_exts: Set[str],
    file_map: Dict[str, Path],
    *,
    require_is_file: bool = False,
) -> None:
    for dirpath, dirnames, filenames in os.walk(scan_root, topdown=True, followlinks=False):
        dpath = Path(dirpath)
        dirnames[:] = [
            d for d in dirnames if d not in excluded_dirs and not is_reparse_entry(dpath / d)
        ]
        for fname in filenames:
            _record_supported_file(
                dpath / fname,
                rel_base,
                excluded_dirs,
                supported_exts,
                file_map,
                require_is_file=require_is_file,
            )


def _apply_deleted_manifest(staging_root: Path, file_map: Dict[str, Path]) -> None:
    del_manifest = staging_root / ".deleted_files.json"
    if not del_manifest.is_file() or is_reparse_entry(del_manifest):
        return
    try:
        for rel_del in parse_deleted_files_manifest(del_manifest):
            file_map.pop(str(rel_del).replace("\\", "/").lstrip("/"), None)
    except ValueError:
        pass


def _apply_staging_overlay_files(cls: type, staging_root: Path, file_map: Dict[str, Path]) -> None:
    if not staging_root.is_dir() or is_reparse_entry(staging_root):
        return
    non_staging_excluded = cls.EXCLUDED_DIRS - {".staging"}
    for sub_name in _STAGING_OVERLAY_SUBDIRS:
        sub_dir = staging_root / sub_name
        if sub_dir.is_dir() and not is_reparse_entry(sub_dir):
            _scan_supported_tree(
                sub_dir,
                staging_root,
                non_staging_excluded,
                cls.SUPPORTED_EXTS,
                file_map,
                require_is_file=True,
            )
    _apply_deleted_manifest(staging_root, file_map)


def _collect_repo_and_staging_files(
    cls: type, root_dir: Path, lane_id: Optional[str]
) -> Dict[str, Path]:
    file_map: Dict[str, Path] = {}
    _scan_supported_tree(root_dir, root_dir, cls.EXCLUDED_DIRS, cls.SUPPORTED_EXTS, file_map)
    staging_root, _ = resolve_staging_dir(root_dir, lane_id=lane_id)
    _apply_staging_overlay_files(cls, staging_root, file_map)
    return file_map


def _load_matching_cached_files(
    cache_path: Optional[Path], config: RepoMapConfig
) -> Dict[str, Any]:
    if cache_path is None:
        return {}
    cached_payload = AtomicCacheManager.load_safe(cache_path)
    if (
        isinstance(cached_payload, dict)
        and cached_payload.get("version") == CACHE_SCHEMA_VERSION
        and bool(cached_payload.get("polyglot", True)) == bool(config.polyglot)
    ):
        return cached_payload.get("files", {}) or {}
    return {}


def _restore_cached_file_entry(
    c_entry: Dict[str, Any], master_graph: SymbolGraph, all_scope_calls: Dict[str, Set[str]]
) -> None:
    for nd in c_entry.get("nodes", []):
        try:
            master_graph.add_node(SymbolNode.model_validate(nd))
        except (ValueError, TypeError):
            continue
    for ed in c_entry.get("edges", []):
        try:
            master_graph.add_edge(SymbolEdge.model_validate(ed))
        except (ValueError, TypeError):
            continue
    for sc_id, sc_list in c_entry.get("scope_calls", {}).items():
        all_scope_calls[sc_id] = set(sc_list)


def _maybe_add_empty_init_node(rel_str: str, file_nodes: List[SymbolNode]) -> None:
    if (
        rel_str.startswith("scripts/")
        and rel_str.endswith("/__init__.py")
        and not any(n.symbol_type != SymbolType.IMPORT for n in file_nodes)
    ):
        file_nodes.append(
            SymbolNode(
                id=f"{rel_str}:init",
                name="init",
                symbol_type=SymbolType.CONSTANT,
                module_path=rel_str,
                line_start=1,
                line_end=1,
                signature="init",
            )
        )


def _merge_file_symbols_into_graph(
    file_nodes: List[SymbolNode],
    file_edges: List[SymbolEdge],
    raw_sc: Dict[str, Set[str]],
    master_graph: SymbolGraph,
    all_scope_calls: Dict[str, Set[str]],
) -> Dict[str, List[str]]:
    file_scope_calls: Dict[str, List[str]] = {}
    for node in file_nodes:
        master_graph.add_node(node)
    for edge in file_edges:
        master_graph.add_edge(edge)
    for sc_id, sc_vals in raw_sc.items():
        all_scope_calls[sc_id] = set(sc_vals)
        file_scope_calls[sc_id] = sorted(sc_vals)
    return file_scope_calls


def _parse_and_cache_fresh_file(
    rel_str: str,
    file_path: Path,
    root_dir: Path,
    config: RepoMapConfig,
    master_graph: SymbolGraph,
    all_scope_calls: Dict[str, Set[str]],
) -> Optional[Dict[str, Any]]:
    try:
        content, (mtime_ns, size, sha256) = read_and_stamp_file(file_path)
    except Exception:
        return None
    cached_at_ns = time.time_ns()
    file_nodes: List[SymbolNode] = []
    file_edges: List[SymbolEdge] = []
    raw_sc: Dict[str, Set[str]] = {}
    internal_deps: List[List[Any]] = []
    if file_path.suffix.lower() == ".py":
        file_nodes, file_edges, raw_sc, internal_deps = extract_python_module_symbols(
            file_path=file_path,
            rel_str=rel_str,
            content=content,
            root_dir=root_dir,
            lane_id=config.lane_id,
        )
        _maybe_add_empty_init_node(rel_str, file_nodes)
    elif config.polyglot:
        file_nodes = PolyglotExtractor.extract_symbols(rel_str, content)
        file_edges, raw_sc = PolyglotExtractor.extract_call_edges(rel_str, content, file_nodes)
    file_scope_calls = _merge_file_symbols_into_graph(
        file_nodes, file_edges, raw_sc, master_graph, all_scope_calls
    )
    return {
        "abs_path": str(file_path),
        "mtime_ns": mtime_ns,
        "size": size,
        "sha256": sha256,
        "cached_at_ns": cached_at_ns,
        "internal_deps": internal_deps,
        "nodes": [n.model_dump() for n in file_nodes],
        "edges": [e.model_dump() for e in file_edges],
        "scope_calls": file_scope_calls,
    }


def _compute_focal_ids(master_graph: SymbolGraph, focal_files: List[str]) -> Set[str]:
    clean_focals = [f.replace("\\", "/") for f in focal_files]
    return {fid for fid in master_graph.nodes if any(cf in fid for cf in clean_focals)}


def generate_repo_map_impl(
    cls: type, root_dir: Path, config: Optional[RepoMapConfig] = None
) -> RepoMapResult:
    """Costruisce il grafo simbolico incrementale ed esegue il rendering a due livelli."""
    start_time = time.perf_counter()
    config = config or RepoMapConfig()
    cache_path = _resolve_disk_cache_target(root_dir, config)
    cached_files = _load_matching_cached_files(cache_path, config)
    file_map = _collect_repo_and_staging_files(cls, root_dir, config.lane_id)

    master_graph = SymbolGraph()
    new_cached_files: Dict[str, Any] = {}
    all_scope_calls: Dict[str, Set[str]] = {}
    hits = 0

    for rel_str, file_path in sorted(file_map.items()):
        c_entry = cached_files.get(rel_str)
        if _can_reuse_repo_map_cache(c_entry, rel_str, file_path):
            _restore_cached_file_entry(c_entry, master_graph, all_scope_calls)
            new_cached_files[rel_str] = c_entry
            hits += 1
            continue
        fresh_entry = _parse_and_cache_fresh_file(
            rel_str, file_path, root_dir, config, master_graph, all_scope_calls
        )
        if fresh_entry is not None:
            new_cached_files[rel_str] = fresh_entry

    cls._link_cross_module_edges(master_graph)
    cls._link_cross_file_calls(master_graph, all_scope_calls)

    if cache_path is not None:
        AtomicCacheManager.save_atomic(
            {
                "version": CACHE_SCHEMA_VERSION,
                "polyglot": bool(config.polyglot),
                "files": new_cached_files,
            },
            cache_path,
        )

    focal_ids = _compute_focal_ids(master_graph, config.focal_files)
    pr_result = PersonalizedPageRank.compute(master_graph, target_symbol_ids=focal_ids)
    formatted_map, final_tokens = cls._render_two_tier_map(
        root_dir=root_dir,
        graph=master_graph,
        pr_scores=pr_result.scores,
        focal_ids=focal_ids,
        max_tokens=config.max_tokens,
    )

    elapsed = round((time.perf_counter() - start_time) * 1000, 2)
    return RepoMapResult(
        content=formatted_map,
        token_count=final_tokens,
        files_scanned=len(file_map),
        cached_hits=hits,
        elapsed_ms=elapsed,
        focal_files=config.focal_files,
    )


class RepoMapGenerator:
    """
    Genera la High-Density AST Repo-Map.
    Coordina il parsing incrementale, PageRank con archi cross-modulo e clustering.
    """

    SUPPORTED_EXTS = {".py", ".js", ".ts", ".jsx", ".tsx", ".css", ".html", ".sql", ".prisma"}
    EXCLUDED_DIRS = set(DEFAULT_EXCLUDED_DIRS)

    @classmethod
    def build_map(cls, root_dir: Path, config: Optional[RepoMapConfig] = None) -> RepoMapResult:
        """Costruisce la mappa normalizzando i percorsi in formato POSIX."""
        return cls.generate(root_dir=root_dir, config=config)

    @classmethod
    def generate(cls, root_dir: Path, config: Optional[RepoMapConfig] = None) -> RepoMapResult:
        return generate_repo_map_impl(cls, root_dir=root_dir, config=config)

    @classmethod
    def _link_cross_module_edges(cls, graph: SymbolGraph) -> None:
        """Collega gli import ai simboli definiti in altri moduli del grafo."""
        link_cross_module_edges_impl(graph)

    @classmethod
    def _link_cross_file_calls(cls, graph: SymbolGraph, scope_calls: Dict[str, Set[str]]) -> None:
        """Collega nella Passata 2 gli archi CALL verso simboli definiti nel progetto."""
        link_cross_file_calls_impl(graph, scope_calls)

    @classmethod
    def _render_two_tier_map(
        cls,
        root_dir: Path,
        graph: SymbolGraph,
        pr_scores: Dict[str, float],
        focal_ids: Set[str],
        max_tokens: int,
    ) -> Tuple[str, int]:
        """
        Formatta la mappa ad alta densita con compattazione elastica a tre livelli.
        Garantisce un margine di sicurezza <= 82% di max_tokens.
        """
        return render_two_tier_map_impl(root_dir, graph, pr_scores, focal_ids, max_tokens)


__all__ = [
    "EdgeType",
    "RACY_MTIME_WINDOW_NS",
    "RepoMapGenerator",
    "are_internal_deps_fresh",
    "extract_python_module_symbols",
    "generate_repo_map_impl",
    "internal_deps_still_valid",
    "is_file_stamp_valid",
    "is_temp_workspace",
    "read_and_stamp_file",
    "render_expanded_module_impl",
    "render_inline_compact_module_impl",
]
