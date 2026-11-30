"""Orchestratore della High-Density AST Repo-Map e collegamento cross-modulo."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.ast_repo_mapper.facade_resolver import (
    extract_python_module_symbols,
    internal_deps_still_valid,  # noqa: F401
    is_file_stamp_valid,  # noqa: F401
    read_and_stamp_file,
)
from _internal.ast_repo_mapper.graph_linker import (  # noqa: F401
    _can_reuse_repo_map_cache,
    _resolve_disk_cache_target,
    link_cross_file_calls_impl,
    link_cross_module_edges_impl,
)
from _internal.ast_repo_mapper.map_rendering import (
    compact_sig_for_ste100_impl,
    render_expanded_module_impl,  # noqa: F401
    render_inline_compact_module_impl,  # noqa: F401
    render_two_tier_map_impl,
)
from _internal.ast_repo_mapper.models import (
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
from _internal.ast_repo_mapper.polyglot_and_cache import (
    AtomicCacheManager,
    PolyglotExtractor,
)
from _internal.ast_repo_mapper.ranking_and_slicing import PersonalizedPageRank
from _internal.nk_common.nvme_storage_guards import is_temp_workspace  # noqa: F401


def generate_repo_map_impl(
    cls: type, root_dir: Path, config: Optional[RepoMapConfig] = None
) -> RepoMapResult:
    """Costruisce il grafo simbolico incrementale ed esegue il rendering a due livelli."""
    start_time = time.perf_counter()
    config = config or RepoMapConfig()
    cache_path = _resolve_disk_cache_target(root_dir, config)

    cached_payload = AtomicCacheManager.load_safe(cache_path) if cache_path is not None else None
    cached_files = (
        (cached_payload or {}).get("files", {})
        if (cached_payload or {}).get("version") == CACHE_SCHEMA_VERSION
        else {}
    )

    file_map: Dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(root_dir, topdown=True):
        dirnames[:] = [d for d in dirnames if d not in cls.EXCLUDED_DIRS]
        dpath = Path(dirpath)
        for fname in filenames:
            p = dpath / fname
            if p.suffix.lower() in cls.SUPPORTED_EXTS:
                try:
                    rel_parts = p.relative_to(root_dir).parts
                except ValueError:
                    rel_parts = p.parts
                if any(part in cls.EXCLUDED_DIRS for part in rel_parts):
                    continue
                rel_key = str(p.relative_to(root_dir)).replace("\\", "/")
                file_map[rel_key] = p

    staging_root = root_dir / ".staging"
    if staging_root.is_dir():
        non_staging_excluded = cls.EXCLUDED_DIRS - {".staging"}
        for sub_name in ("scripts", "tests", "src", "src_app", "app"):
            sub_dir = staging_root / sub_name
            if not sub_dir.is_dir():
                continue
            for p in sub_dir.rglob("*"):
                if p.is_file() and p.suffix.lower() in cls.SUPPORTED_EXTS:
                    rel_parts = p.relative_to(staging_root).parts
                    if any(part in non_staging_excluded for part in rel_parts):
                        continue
                    rel_key = str(p.relative_to(staging_root)).replace("\\", "/")
                    file_map[rel_key] = p

    master_graph = SymbolGraph()
    new_cached_files: Dict[str, Any] = {}
    all_scope_calls: Dict[str, Set[str]] = {}
    hits = 0

    for rel_str, file_path in sorted(file_map.items()):
        c_entry = cached_files.get(rel_str)
        if _can_reuse_repo_map_cache(c_entry, rel_str, file_path):
            for nd in c_entry.get("nodes", []):
                try:
                    master_graph.add_node(SymbolNode.model_validate(nd))
                except Exception:
                    pass
            for ed in c_entry.get("edges", []):
                try:
                    master_graph.add_edge(SymbolEdge.model_validate(ed))
                except Exception:
                    pass
            for sc_id, sc_list in c_entry.get("scope_calls", {}).items():
                all_scope_calls[sc_id] = set(sc_list)
            new_cached_files[rel_str] = c_entry
            hits += 1
            continue

        try:
            content, (mtime_ns, size, sha256) = read_and_stamp_file(file_path)
        except Exception:
            continue
        cached_at_ns = time.time_ns()

        file_nodes: List[SymbolNode] = []
        file_edges: List[SymbolEdge] = []
        file_scope_calls: Dict[str, List[str]] = {}
        internal_deps: List[List[Any]] = []
        if file_path.suffix.lower() == ".py":
            file_nodes, file_edges, raw_sc, internal_deps = extract_python_module_symbols(
                file_path=file_path,
                rel_str=rel_str,
                content=content,
                root_dir=root_dir,
            )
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
            for node in file_nodes:
                master_graph.add_node(node)
            for edge in file_edges:
                master_graph.add_edge(edge)
            for sc_id, sc_vals in raw_sc.items():
                all_scope_calls[sc_id] = set(sc_vals)
                file_scope_calls[sc_id] = sorted(sc_vals)
        elif config.polyglot:
            p_nodes = PolyglotExtractor.extract_symbols(rel_str, content)
            p_edges, p_calls = PolyglotExtractor.extract_call_edges(
                rel_str, content, p_nodes
            )
            for node in p_nodes:
                master_graph.add_node(node)
                file_nodes.append(node)
            for edge in p_edges:
                master_graph.add_edge(edge)
                file_edges.append(edge)
            for sc_id, sc_vals in p_calls.items():
                all_scope_calls[sc_id] = set(sc_vals)
                file_scope_calls[sc_id] = sorted(sc_vals)

        new_cached_files[rel_str] = {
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

    cls._link_cross_module_edges(master_graph)
    cls._link_cross_file_calls(master_graph, all_scope_calls)

    if cache_path is not None:
        AtomicCacheManager.save_atomic(
            {"version": CACHE_SCHEMA_VERSION, "files": new_cached_files}, cache_path
        )

    focal_ids: Set[str] = set()
    clean_focals = [f.replace("\\", "/") for f in config.focal_files]
    for fid in master_graph.nodes:
        if any(cf in fid for cf in clean_focals):
            focal_ids.add(fid)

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

    SUPPORTED_EXTS = {".py", ".js", ".ts", ".jsx", ".tsx", ".css", ".html"}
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
    def _link_cross_file_calls(
        cls, graph: SymbolGraph, scope_calls: Dict[str, Set[str]]
    ) -> None:
        """Collega nella Passata 2 gli archi CALL verso simboli definiti nel progetto."""
        link_cross_file_calls_impl(graph, scope_calls)

    @classmethod
    def _compact_sig_for_ste100(cls, sig: str, max_words: int = 16) -> str:
        """Garantisce che ogni firma renderizzata rispetti il limite di 20 parole STE100."""
        return compact_sig_for_ste100_impl(sig, max_words=max_words)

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
