"""Collegamento cross-modulo e validazione cache per RepoMapGenerator."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.ast_repo_mapper.facade_resolver import (
    internal_deps_still_valid,
    is_file_stamp_valid,
)
from _internal.ast_repo_mapper.models import (
    RepoMapConfig,
    SymbolEdge,
    SymbolGraph,
    SymbolNode,
    SymbolType,
    EdgeType,
)
from _internal.ast_repo_mapper.polyglot_and_cache import AtomicCacheManager
from _internal.nk_common.nvme_storage_guards import is_temp_workspace


def link_cross_module_edges_impl(graph: SymbolGraph) -> None:
    """Collega gli import ai simboli definiti in altri moduli del grafo."""
    name_to_defs: Dict[str, List[SymbolNode]] = {}
    module_stem_to_defs: Dict[str, List[SymbolNode]] = {}

    for node in graph.nodes.values():
        if node.symbol_type != SymbolType.IMPORT:
            name_to_defs.setdefault(node.name, []).append(node)
            stem = Path(node.module_path).stem
            module_stem_to_defs.setdefault(stem, []).append(node)

    for node in list(graph.nodes.values()):
        if node.symbol_type != SymbolType.IMPORT:
            continue
        target_candidates: List[SymbolNode] = []
        if node.name in name_to_defs:
            target_candidates.extend(name_to_defs[node.name])
        if node.name in module_stem_to_defs:
            target_candidates.extend(module_stem_to_defs[node.name])

        for target in target_candidates:
            if target.module_path != node.module_path:
                graph.add_edge(
                    SymbolEdge(
                        source_id=node.id,
                        target_id=target.id,
                        edge_type=EdgeType.IMPORT_USAGE,
                        weight=1.2,
                    )
                )


def link_cross_file_calls_impl(
    graph: SymbolGraph, scope_calls: Dict[str, Set[str]]
) -> None:
    """Collega nella Passata 2 gli archi CALL verso simboli definiti nel progetto."""
    if not scope_calls:
        return
    name_to_ids: Dict[str, List[str]] = {}
    for node in graph.nodes.values():
        if node.symbol_type not in (SymbolType.IMPORT, SymbolType.CSS_RULE):
            name_to_ids.setdefault(node.name, []).append(node.id)

    existing_calls: Set[Tuple[str, str]] = {
        (e.source_id, e.target_id)
        for e in graph.edges
        if e.edge_type == EdgeType.CALL
    }

    for src_id, called_names in scope_calls.items():
        if src_id not in graph.nodes:
            continue
        for cname in called_names:
            for tgt_id in name_to_ids.get(cname, ()):
                if tgt_id != src_id and (src_id, tgt_id) not in existing_calls:
                    existing_calls.add((src_id, tgt_id))
                    graph.add_edge(
                        SymbolEdge(
                            source_id=src_id,
                            target_id=tgt_id,
                            edge_type=EdgeType.CALL,
                            weight=1.5,
                        )
                    )


def _can_reuse_repo_map_cache(
    c_entry: Any, rel_str: str, file_path: Path
) -> bool:
    """Valuta la validita del record cache inclusa sha256, racy-mtime e __init__.py."""
    if not (
        isinstance(c_entry, dict)
        and c_entry.get("abs_path") == str(file_path)
        and "nodes" in c_entry
        and "edges" in c_entry
        and "scope_calls" in c_entry
        and is_file_stamp_valid(
            file_path,
            c_entry.get("mtime_ns"),
            c_entry.get("size"),
            c_entry.get("sha256"),
            cached_at_ns=c_entry.get("cached_at_ns"),
        )
        and internal_deps_still_valid(c_entry)
    ):
        return False
    if rel_str.startswith("scripts/") and rel_str.endswith("/__init__.py"):
        return any(nd.get("symbol_type") != SymbolType.IMPORT.value for nd in c_entry.get("nodes", []))
    return True


def _resolve_disk_cache_target(root_dir: Path, config: RepoMapConfig) -> Optional[Path]:
    """Risolve il path cache su disco escludendo workspace temporanei senza cache_dir."""
    use_disk_cache = bool(config.cache_enabled) and (
        bool(config.cache_dir) or not is_temp_workspace(root_dir)
    )
    if not use_disk_cache:
        return None
    return Path(config.cache_dir) if config.cache_dir else AtomicCacheManager.get_default_cache_path(root_dir)
