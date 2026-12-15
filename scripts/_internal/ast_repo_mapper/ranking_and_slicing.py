"""Linking cross-modulo, Personalized PageRank, KarpathySurgicalSlicer e rendering STE100 per AST Repo-Map."""

from __future__ import annotations

import re
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.ast_repo_mapper import (
    AtomicCacheManager, EdgeType, PageRankResult, RepoMapConfig, SliceResult,
    SymbolEdge, SymbolGraph, SymbolNode, SymbolType, estimate_tokens,
)
from _internal.ast_repo_mapper.symbol_extractor import ResilientParser, SymbolExtractor
from _internal.nk_common.nvme_storage_guards import is_temp_workspace


def link_cross_module_edges_impl(graph: SymbolGraph) -> None:
    """Collega gli import ai simboli definiti in altri moduli del grafo."""
    name_to_defs: Dict[str, List[SymbolNode]] = {}
    module_stem_to_defs: Dict[str, List[SymbolNode]] = {}
    for node in graph.nodes.values():
        if node.symbol_type != SymbolType.IMPORT:
            name_to_defs.setdefault(node.name, []).append(node)
            module_stem_to_defs.setdefault(Path(node.module_path).stem, []).append(node)
    for node in list(graph.nodes.values()):
        if node.symbol_type != SymbolType.IMPORT:
            continue
        for target in list(name_to_defs.get(node.name, ())) + list(module_stem_to_defs.get(node.name, ())):
            if target.module_path != node.module_path:
                graph.add_edge(SymbolEdge(source_id=node.id, target_id=target.id, edge_type=EdgeType.IMPORT_USAGE, weight=1.2))


def link_cross_file_calls_impl(graph: SymbolGraph, scope_calls: Dict[str, Set[str]]) -> None:
    """Collega nella Passata 2 gli archi CALL verso simboli definiti nel progetto."""
    if not scope_calls:
        return
    name_to_ids: Dict[str, List[str]] = {}
    for node in graph.nodes.values():
        if node.symbol_type not in (SymbolType.IMPORT, SymbolType.CSS_RULE):
            name_to_ids.setdefault(node.name, []).append(node.id)
    existing_calls: Set[Tuple[str, str]] = {(e.source_id, e.target_id) for e in graph.edges if e.edge_type == EdgeType.CALL}
    for src_id, called_names in scope_calls.items():
        if src_id not in graph.nodes:
            continue
        for cname in called_names:
            for tgt_id in name_to_ids.get(cname, ()):
                if tgt_id != src_id and (src_id, tgt_id) not in existing_calls:
                    existing_calls.add((src_id, tgt_id))
                    graph.add_edge(SymbolEdge(source_id=src_id, target_id=tgt_id, edge_type=EdgeType.CALL, weight=1.5))


def _can_reuse_repo_map_cache(c_entry: Any, rel_str: str, file_path: Path) -> bool:
    """Valuta la validita del record cache inclusa sha256, racy-mtime e __init__.py."""
    from _internal.ast_repo_mapper.generator import internal_deps_still_valid, is_file_stamp_valid

    if not (
        isinstance(c_entry, dict) and c_entry.get("abs_path") == str(file_path)
        and "nodes" in c_entry and "edges" in c_entry and "scope_calls" in c_entry
        and is_file_stamp_valid(file_path, c_entry.get("mtime_ns"), c_entry.get("size"), c_entry.get("sha256"), cached_at_ns=c_entry.get("cached_at_ns"))
        and internal_deps_still_valid(c_entry)
    ):
        return False
    if rel_str.startswith("scripts/") and rel_str.endswith("/__init__.py"):
        return any(nd.get("symbol_type") != SymbolType.IMPORT.value for nd in c_entry.get("nodes", []))
    return True


def _resolve_disk_cache_target(root_dir: Path, config: RepoMapConfig) -> Optional[Path]:
    """Risolve il path cache su disco escludendo workspace temporanei senza cache_dir."""
    if not (bool(config.cache_enabled) and (bool(config.cache_dir) or not is_temp_workspace(root_dir))):
        return None
    return Path(config.cache_dir) if config.cache_dir else AtomicCacheManager.get_default_cache_path(root_dir, lane_id=config.lane_id, polyglot=bool(config.polyglot))


class PersonalizedPageRank:
    """Calcola Personalized PageRank su un SymbolGraph con fattore di smorzamento d=0.85."""

    @staticmethod
    def _init_teleport_and_weights(graph: SymbolGraph, nodes: List[str], node_index: dict[str, int], target_symbol_ids: Optional[Set[str]]) -> Tuple[List[float], List[float]]:
        n = len(nodes)
        valid_targets = [tid for tid in (target_symbol_ids or set()) if tid in node_index]
        if valid_targets:
            v, tp = [0.0] * n, 1.0 / len(valid_targets)
            for tid in valid_targets:
                v[node_index[tid]] = tp
        else:
            v = [1.0 / n] * n
        out_weights = [0.0] * n
        for src_id, edges in graph.adjacency_out.items():
            if src_id in node_index:
                out_weights[node_index[src_id]] = sum(w for _, w in edges)
        return v, out_weights

    @staticmethod
    def _step_ppr(graph: SymbolGraph, nodes: List[str], node_index: dict[str, int], out_weights: List[float], p: List[float], v: List[float], damping: float) -> List[float]:
        n, p_next, dangling_sum = len(nodes), [0.0] * len(nodes), 0.0
        for i, node_id in enumerate(nodes):
            if out_weights[i] <= 0.0:
                dangling_sum += p[i]
                continue
            scale = damping * p[i] / out_weights[i]
            for target_id, weight in graph.adjacency_out.get(node_id, ()):
                if (t_idx := node_index.get(target_id)) is not None:
                    p_next[t_idx] += scale * weight
        teleport_contrib = (1.0 - damping) + damping * dangling_sum
        return [p_next[i] + teleport_contrib * v[i] for i in range(n)]

    @classmethod
    def compute(cls, graph: SymbolGraph, target_symbol_ids: Optional[Set[str]] = None, damping: float = 0.85, max_iter: int = 100, epsilon: float = 1e-6) -> PageRankResult:
        nodes = list(graph.nodes.keys())
        if not nodes:
            return PageRankResult(scores={}, ranked_symbols=[], iterations=0, converged=True)
        node_index = {node_id: idx for idx, node_id in enumerate(nodes)}
        v, out_weights = cls._init_teleport_and_weights(graph, nodes, node_index, target_symbol_ids)
        p, converged, iteration = list(v), False, 0
        for iteration in range(1, max_iter + 1):
            p_next = cls._step_ppr(graph, nodes, node_index, out_weights, p, v, damping)
            diff, p = sum(abs(p_next[i] - p[i]) for i in range(len(nodes))), p_next
            if diff < epsilon:
                converged = True
                break
        if (total_p := sum(p)) > 0.0:
            p = [x / total_p for x in p]
        scores = {nodes[i]: p[i] for i in range(len(nodes))}
        return PageRankResult(scores=scores, ranked_symbols=sorted(scores.items(), key=lambda item: item[1], reverse=True), iterations=iteration, converged=converged)


class KarpathySurgicalSlicer:
    """Esegue lo slicing chirurgico Karpathy con ricerca binaria semantica."""

    TOKEN_BUDGET: int = 780

    @classmethod
    def slice_module(cls, source_code: str, focal_symbol_names: List[str], module_path: str = "module.py", max_tokens: int = TOKEN_BUDGET) -> SliceResult:
        source_lines = source_code.splitlines(keepends=True)
        tree, _ = ResilientParser.parse_safe(source_code, filename=module_path)
        extractor = SymbolExtractor(module_path=module_path, source_lines=source_lines)
        if tree:
            extractor.visit(tree)
        graph, focal_ids = extractor.graph, set()
        for focal_name in focal_symbol_names:
            if focal_name in extractor.symbol_name_to_ids:
                focal_ids.update(extractor.symbol_name_to_ids[focal_name])
            elif focal_name in graph.nodes:
                focal_ids.add(focal_name)
            else:
                focal_ids.update(sid for sid in graph.nodes if focal_name in sid)
        pr_result = PersonalizedPageRank.compute(graph, target_symbol_ids=focal_ids)
        non_focal_ranked = [(sid, score) for sid, score in pr_result.ranked_symbols if sid not in focal_ids and graph.nodes[sid].symbol_type != SymbolType.IMPORT]
        best_slice, best_tokens, best_collapsed, best_omitted = None, 0, [], []
        for include_docs in (True, False):
            low, high = 0, len(non_focal_ranked)
            while low <= high:
                mid = (low + high) // 2
                candidate_text, collapsed, omitted = cls._render_slice_nodes(source_lines, graph, focal_ids, focal_ids | {sid for sid, _ in non_focal_ranked[:mid]}, include_docs)
                t_count = estimate_tokens(candidate_text)
                if t_count < max_tokens:
                    if best_slice is None or t_count > best_tokens or (mid > 0 and not best_collapsed):
                        best_slice, best_tokens, best_collapsed, best_omitted = candidate_text, t_count, collapsed, omitted
                    low = mid + 1
                else:
                    high = mid - 1
            if best_slice is not None and best_tokens < max_tokens:
                break
        if best_slice is None:
            best_slice, best_collapsed, best_omitted = cls._multi_focal_compress(graph, focal_ids, max_tokens)
            best_tokens = estimate_tokens(best_slice)
        return SliceResult(sliced_code=best_slice, token_count=best_tokens, focal_symbols=list(focal_ids), collapsed_symbols=best_collapsed, omitted_symbols=best_omitted, compression_ratio=round(len(best_slice) / max(len(source_code), 1), 4))

    @classmethod
    def _multi_focal_compress(cls, graph: SymbolGraph, focal_ids: Set[str], max_tokens: int) -> Tuple[str, List[str], List[str]]:
        rendered_parts, collapsed = [], []
        for fid in sorted(focal_ids):
            if node := graph.nodes.get(fid):
                fallback_sig = f"class {node.name}:" if node.symbol_type == SymbolType.CLASS else f"def {node.name}(): ..."
                rendered_parts.append(f"{node.signature or fallback_sig}\n    ...")
                collapsed.append(fid)
        text = "\n\n".join(rendered_parts) + "\n"
        if estimate_tokens(text) > max_tokens:
            text = "\n".join([f"# {graph.nodes[f].name}" for f in focal_ids if f in graph.nodes][:10]) + "\n"
        return text, collapsed, []

    @classmethod
    def _render_slice_nodes(cls, source_lines: List[str], graph: SymbolGraph, focal_ids: Set[str], retained_ids: Set[str], include_docs: bool) -> Tuple[str, List[str], List[str]]:
        _ = source_lines
        collapsed, omitted = [], []
        header_lines = [n.raw_source.rstrip() for n in graph.nodes.values() if n.symbol_type == SymbolType.IMPORT and n.raw_source]
        rendered_blocks: List[str] = ["\n".join(sorted(set(header_lines)))] if header_lines else []
        top_level_nodes = sorted([n for n in graph.nodes.values() if n.parent_id is None and n.symbol_type not in (SymbolType.IMPORT, SymbolType.MODULE)], key=lambda n: n.line_start)
        for t_node in top_level_nodes:
            children = [n for n in graph.nodes.values() if n.parent_id == t_node.id]
            if t_node.id in focal_ids and not children:
                rendered_blocks.append((t_node.raw_source or "").rstrip())
            elif (t_node.id in focal_ids and children) or t_node.id in retained_ids or any(c.id in focal_ids or c.id in retained_ids for c in children):
                if skeleton := cls._render_node_skeleton(t_node, graph, focal_ids, retained_ids, include_docs, collapsed, omitted):
                    rendered_blocks.append(skeleton)
            else:
                omitted.append(t_node.id)
        return "\n\n".join(rendered_blocks) + "\n", collapsed, omitted

    @staticmethod
    def _dedent_and_indent_member(child_src: str) -> str:
        dedented = textwrap.dedent(child_src).rstrip()
        return "\n".join("    " + ln if ln.strip() else "" for ln in dedented.splitlines())

    @classmethod
    def _render_class_children_lines(
        cls, node: SymbolNode, graph: SymbolGraph, focal_ids: Set[str], retained_ids: Set[str],
        include_docs: bool, collapsed_acc: List[str], omitted_acc: List[str],
    ) -> List[str]:
        body_lines: List[str] = []
        children = sorted([n for n in graph.nodes.values() if n.parent_id == node.id], key=lambda n: n.line_start)
        for child in children:
            if child.id in focal_ids:
                child_src = child.raw_source or (f"class {child.name}:\n    ..." if child.symbol_type == SymbolType.CLASS else f"def {child.name}(): ...")
                body_lines.append(cls._dedent_and_indent_member(child_src))
            elif child.id in retained_ids:
                collapsed_acc.append(child.id)
                fallback = f"class {child.name}:" if child.symbol_type == SymbolType.CLASS else f"def {child.name}():"
                body_lines.append(f"    {child.signature or fallback}")
                if include_docs and child.docstring:
                    body_lines.append(f'        """{child.docstring.strip()}"""')
                body_lines.append("        ...")
            else:
                omitted_acc.append(child.id)
        if not body_lines:
            body_lines.append("    ...")
        return body_lines

    @classmethod
    def _render_node_skeleton(cls, node: SymbolNode, graph: SymbolGraph, focal_ids: Set[str], retained_ids: Set[str], include_docs: bool, collapsed_acc: List[str], omitted_acc: List[str]) -> str:
        if node.symbol_type == SymbolType.CLASS:
            lines: List[str] = [node.signature or f"class {node.name}:"]
            if include_docs and node.docstring:
                lines.append(f'    """{node.docstring.strip()}"""')
            lines.extend(cls._render_class_children_lines(node, graph, focal_ids, retained_ids, include_docs, collapsed_acc, omitted_acc))
            return "\n".join(lines)
        if node.symbol_type in (SymbolType.FUNCTION, SymbolType.ASYNC_FUNCTION):
            collapsed_acc.append(node.id)
            lines = [node.signature or f"def {node.name}():"]
            if include_docs and node.docstring:
                lines.append(f'    """{node.docstring.strip()}"""')
            lines.append("    ...")
            return "\n".join(lines)
        return (node.signature or f"{node.name} = ...") if node.symbol_type == SymbolType.CONSTANT else ""


def compact_sig_for_ste100_impl(sig: str, max_words: int = 16) -> str:
    """Garantisce che ogni firma renderizzata rispetti il limite di 20 parole STE100."""
    if len([w for w in sig.split() if any(ch.isalpha() for ch in w)]) <= max_words:
        return sig
    if m := re.match(r"^((?:async\s+)?def\s+[a-zA-Z0-9_]+)\((.*)\)(.*)$", sig):
        prefix, raw_args, suffix = m.group(1), m.group(2), m.group(3)
        arg_names = [a.split(":")[0].split("=")[0].strip() for a in raw_args.split(",") if a.strip()]
        short_args = ", ".join(arg_names[:6]) + (", ..." if len(arg_names) > 6 else "")
        short_sig = f"{prefix}({short_args}){suffix}"
        return short_sig if len([w for w in short_sig.split() if any(ch.isalpha() for ch in w)]) <= max_words else f"{prefix}({short_args})"
    return " ".join(sig.split()[:max_words])


def _safe_bt(text: str) -> str:
    return text.replace("`", "'")


def _is_canonical_script(mod: str) -> bool:
    return mod.startswith("scripts/") and mod.endswith(".py") and "/_internal/" not in mod


def _is_test_module(mod: str) -> bool:
    return mod.startswith("tests/") or "/tests/" in mod or Path(mod).name.startswith("test_")


def _append_chunked_items(lines: List[str], base_label: str, items: List[str]) -> None:
    for i in range(0, len(items), 8):
        label = base_label if i == 0 else f"{base_label} cont"
        lines.append(f"  `{_safe_bt(label)}`: `{_safe_bt(', '.join(items[i : i + 8]))}`")


def _group_remaining_by_dir(mods: List[str], *, collapse_tests: bool = False) -> Tuple[Dict[str, List[str]], bool]:
    groups, has_tests = {}, False
    for u in mods:
        if collapse_tests and _is_test_module(u):
            has_tests = True
            continue
        p_u = Path(u)
        groups.setdefault(p_u.parent.as_posix(), []).append(p_u.name)
    return groups, has_tests


def _dir_chunk_lines(d: str, fnames: List[str]) -> List[str]:
    prefix = "root/*" if (d == "." or not d) else f"{d}/*"
    return [f"- `{_safe_bt(prefix)}`: `{_safe_bt(', '.join(fnames[i : i + 8]))}`" for i in range(0, len(fnames), 8)]


def _compact_remaining_dir_lines(rem_groups: Dict[str, List[str]], t1_prefix: str, tier2_lines: List[str], target_budget: int) -> List[str]:
    full_chunks = [ln for d, fnames in rem_groups.items() for ln in _dir_chunk_lines(d, fnames)]
    if estimate_tokens(t1_prefix + "\n".join(tier2_lines + full_chunks)) <= target_budget:
        return full_chunks
    for preview_n in (3, 2, 1, 0):
        compact_lines: List[str] = []
        for d, fnames in rem_groups.items():
            prefix = "root/*" if (d == "." or not d) else f"{d}/*"
            sample = (f"{', '.join(fnames[:preview_n])}, ..." if len(fnames) > preview_n else ", ".join(fnames)) if preview_n > 0 else f"{len(fnames)} files"
            compact_lines.append(f"- `{_safe_bt(prefix)} ({len(fnames)})`: `{_safe_bt(sample)}`")
        if estimate_tokens(t1_prefix + "\n".join(tier2_lines + compact_lines)) <= target_budget:
            return compact_lines
    fitted: List[str] = []
    for d, fnames in rem_groups.items():
        cand = f"- `{_safe_bt('root/*' if (d == '.' or not d) else f'{d}/*')} ({len(fnames)})`: `{len(fnames)} files`"
        if estimate_tokens(t1_prefix + "\n".join(tier2_lines + fitted + [cand])) <= target_budget:
            fitted.append(cand)
    return fitted


def _truncate_with_marker(final_content: str, hard_cap: int) -> Tuple[str, int]:
    all_lines, trimmed = final_content.splitlines(), []
    omitted_start = len(all_lines)
    for idx, ln in enumerate(all_lines):
        if estimate_tokens("\n".join(trimmed + [ln]) + "\n") <= hard_cap:
            trimmed.append(ln)
        else:
            omitted_start = idx
            break
    if (len(all_lines) - omitted_start) > 0:
        while trimmed:
            marker = f"# [TRUNCATED: {len(all_lines) - len(trimmed)} lines omitted]"
            if estimate_tokens("\n".join(trimmed + [marker]) + "\n") <= hard_cap:
                trimmed.append(marker)
                break
            trimmed.pop()
        if not trimmed and estimate_tokens((marker := f"# [TRUNCATED: {len(all_lines)} lines omitted]") + "\n") <= hard_cap:
            trimmed.append(marker)
    res_txt = "\n".join(trimmed).strip() + "\n"
    return res_txt, estimate_tokens(res_txt)


def _render_expanded_class_block(cls_node: SymbolNode, syms: List[SymbolNode]) -> List[str]:
    lines = [f"  `{_safe_bt(compact_sig_for_ste100_impl(cls_node.signature or f'class {cls_node.name}:'))}`"]
    for m in [s for s in syms if s.parent_id == cls_node.id and s.symbol_type == SymbolType.METHOD]:
        lines.append(f"    `{_safe_bt(compact_sig_for_ste100_impl(m.signature or f'def {m.name}(): ...'))}`")
    return lines


def render_expanded_module_impl(mod: str, syms: List[SymbolNode]) -> str:
    """Renderizza il modulo in formato esteso con classi, metodi e funzioni."""
    mod_lines = [f"## 📄 `{_safe_bt(mod)}`"]
    classes = [s for s in syms if s.symbol_type == SymbolType.CLASS]
    for cls_node in classes:
        mod_lines.extend(_render_expanded_class_block(cls_node, syms))
    functions = [s for s in syms if s.symbol_type in (SymbolType.FUNCTION, SymbolType.ASYNC_FUNCTION) and s.parent_id is None]
    for fn in functions:
        mod_lines.append(f"  `{_safe_bt(compact_sig_for_ste100_impl(fn.signature or f'def {fn.name}(): ...'))}`")
    if not classes and not functions:
        other_syms = [s for s in syms if s.symbol_type != SymbolType.IMPORT][:5]
        mod_lines.extend(f"  `{_safe_bt(compact_sig_for_ste100_impl(osym.signature or osym.name))}`" for osym in other_syms)
    return "\n".join([*mod_lines, ""])


def _filter_public_members(names: List[str], *, keep_init: bool = False, cap: int = 8) -> List[str]:
    if len(names) <= cap:
        return names
    filtered = [n for n in names if not n.startswith("_") or (keep_init and n == "__init__")]
    return filtered or names


def _render_inline_class_lines(cls_node: SymbolNode, syms: List[SymbolNode], lines: List[str]) -> None:
    methods = [s for s in syms if s.parent_id == cls_node.id and s.symbol_type == SymbolType.METHOD]
    if methods:
        _append_chunked_items(lines, f"class {cls_node.name}", _filter_public_members([m.name for m in methods], keep_init=True))
        return
    consts = [s for s in syms if s.parent_id == cls_node.id and s.symbol_type == SymbolType.CONSTANT]
    if consts:
        _append_chunked_items(lines, f"class {cls_node.name}", [c.name for c in consts])
        return
    lines.append(f"  `class {_safe_bt(cls_node.name)}`: `empty`")


def render_inline_compact_module_impl(mod: str, syms: List[SymbolNode]) -> str:
    """Renderizza il modulo in formato compatto inline su classi e funzioni."""
    lines = [f"## 📄 `{_safe_bt(mod)}`"]
    classes = [s for s in syms if s.symbol_type == SymbolType.CLASS]
    for cls_node in classes:
        _render_inline_class_lines(cls_node, syms, lines)
    functions = [s for s in syms if s.symbol_type in (SymbolType.FUNCTION, SymbolType.ASYNC_FUNCTION) and s.parent_id is None]
    if functions:
        _append_chunked_items(lines, "functions", _filter_public_members([fn.name for fn in functions]))
    elif not classes:
        other_syms = [s.name for s in syms if s.symbol_type != SymbolType.IMPORT][:5]
        if other_syms:
            lines.append(f"  `symbols`: `{_safe_bt(', '.join(other_syms))}`")
    return "\n".join([*lines, ""])


def _score_and_sort_modules(modules: Dict[str, List[SymbolNode]], pr_scores: Dict[str, float], focal_ids: Set[str]) -> Tuple[Dict[str, float], List[Tuple[str, float, bool]]]:
    mod_pr_map, module_scores = {}, []
    for mod, syms in modules.items():
        is_focal, base_pr = any(s.id in focal_ids for s in syms), max((pr_scores.get(s.id, 0.0) for s in syms), default=0.0)
        mod_pr_map[mod] = base_pr
        score = base_pr + (1000.0 if is_focal else 0.0) + (100.0 if _is_canonical_script(mod) else (10.0 if not _is_test_module(mod) else 0.0))
        if any(s.symbol_type == SymbolType.CLASS for s in syms):
            score += 0.01
        module_scores.append((mod, score, is_focal))
    module_scores.sort(key=lambda x: (x[1], x[0]), reverse=True)
    return mod_pr_map, module_scores


def _compute_map_budgets(module_scores: List[Tuple[str, float, bool]], max_tokens: int) -> Tuple[int, bool, int]:
    is_full = max_tokens >= 900 and max_tokens != 1024
    target_budget = min(max_tokens, int(max_tokens * (0.94 if is_full else 0.82)))
    non_test_count = sum(1 for m, _, _ in module_scores if not _is_test_module(m))
    prioritize_all_prod = max_tokens >= 900 and non_test_count >= 12
    tier1_budget = max(int(target_budget * 0.45), target_budget - (non_test_count * 23) - 45) if prioritize_all_prod else max(40, int(target_budget * 0.55))
    return target_budget, prioritize_all_prod, tier1_budget


def _trim_first_inline_block(inline_block: str, header: str, tier1_blocks: List[str], tier1_budget: int) -> Optional[str]:
    cand_lines = inline_block.splitlines()
    trimmed = [cand_lines[0]]
    for ln in cand_lines[1:]:
        if estimate_tokens(header + "\n".join(tier1_blocks + ["\n".join(trimmed + [ln, ""])])) > tier1_budget:
            break
        trimmed.append(ln)
    return "\n".join([*trimmed, ""]) if len(trimmed) > 1 else None


def _is_large_module(syms: List[SymbolNode]) -> bool:
    classes = sum(1 for s in syms if s.symbol_type == SymbolType.CLASS)
    methods = sum(1 for s in syms if s.symbol_type == SymbolType.METHOD)
    functions = sum(1 for s in syms if s.symbol_type in (SymbolType.FUNCTION, SymbolType.ASYNC_FUNCTION) and s.parent_id is None)
    return classes >= 3 or (classes >= 1 and methods >= 5) or (classes + functions >= 7)


def _build_tier1_section(
    module_scores: List[Tuple[str, float, bool]], modules: Dict[str, List[SymbolNode]],
    header: str, tier1_budget: int, prioritize_all_prod: bool,
) -> Tuple[List[str], Set[str]]:
    tier1_blocks: List[str] = []
    tier1_mods: Set[str] = set()
    if tier1_budget <= 0:
        return tier1_blocks, tier1_mods
    for mod, _score, is_focal in module_scores:
        if prioritize_all_prod and _is_test_module(mod):
            continue
        syms = modules[mod]
        if (not _is_large_module(syms) or is_focal) and estimate_tokens(header + "\n".join([*tier1_blocks, exp_b := render_expanded_module_impl(mod, syms)])) <= tier1_budget:
            tier1_blocks.append(exp_b); tier1_mods.add(mod); continue
        inline_b = render_inline_compact_module_impl(mod, syms)
        if estimate_tokens(header + "\n".join([*tier1_blocks, inline_b])) <= tier1_budget:
            tier1_blocks.append(inline_b); tier1_mods.add(mod)
        elif not tier1_blocks and (not prioritize_all_prod or tier1_budget >= 60):
            if (trimmed_b := _trim_first_inline_block(inline_b, header, tier1_blocks, tier1_budget)) is not None:
                tier1_blocks.append(trimmed_b); tier1_mods.add(mod)
    return tier1_blocks, tier1_mods


def _tier2_key_syms(classes: List[str], syms: List[SymbolNode]) -> List[str]:
    fns = [s.name for s in syms if s.symbol_type in (SymbolType.FUNCTION, SymbolType.ASYNC_FUNCTION) and s.parent_id is None]
    pub_fns = [f for f in fns if not f.startswith("_")] or fns
    return classes + pub_fns or [s.name for s in syms if s.symbol_type != SymbolType.IMPORT]


def _pick_tier2_top_syms(syms: List[SymbolNode], prioritize_all_prod: bool) -> List[str]:
    classes = [s.name for s in syms if s.symbol_type == SymbolType.CLASS]
    if len(classes) >= 3 and not prioritize_all_prod:
        return classes[:8]
    if len(classes) >= 2 and prioritize_all_prod:
        return classes[:2]
    return _tier2_key_syms(classes, syms)[:(2 if prioritize_all_prod else 3)]


def _format_tier2_mod_line(mod: str, syms: List[SymbolNode], prioritize_all_prod: bool) -> str:
    top_syms = _pick_tier2_top_syms(syms, prioritize_all_prod)
    return f"- `{_safe_bt(mod)}`: `{_safe_bt(', '.join(top_syms))}`" if top_syms else f"- `{_safe_bt(mod)}`: `module`"


def _build_tier2_section(
    tier2_mods: List[str], modules: Dict[str, List[SymbolNode]], t1_prefix: str, target_budget: int, prioritize_all_prod: bool,
) -> List[str]:
    tier2_lines, remaining_mods = [], []
    for idx, mod in enumerate(tier2_mods):
        line = _format_tier2_mod_line(mod, modules[mod], prioritize_all_prod)
        rem_groups, has_rem_tests = _group_remaining_by_dir(tier2_mods[idx + 1 :], collapse_tests=prioritize_all_prod)
        rem_lines = [ln for d, fnames in rem_groups.items() for ln in _dir_chunk_lines(d, fnames)] + (["- `tests/*`: `suite`"] if has_rem_tests else [])
        if estimate_tokens(t1_prefix + "\n".join(tier2_lines + [line] + rem_lines)) > target_budget:
            remaining_mods = tier2_mods[idx:]
            break
        tier2_lines.append(line)
    if remaining_mods:
        rem_groups, _ = _group_remaining_by_dir(remaining_mods, collapse_tests=False)
        tier2_lines.extend(_compact_remaining_dir_lines(rem_groups, t1_prefix, tier2_lines, target_budget))
    return tier2_lines


def render_two_tier_map_impl(root_dir: Path, graph: SymbolGraph, pr_scores: Dict[str, float], focal_ids: Set[str], max_tokens: int) -> Tuple[str, int]:
    """Formatta la mappa ad alta densita con compattazione elastica a tre livelli."""
    _ = root_dir
    modules: Dict[str, List[SymbolNode]] = {}
    for node in graph.nodes.values():
        if node.symbol_type != SymbolType.IMPORT:
            modules.setdefault(node.module_path, []).append(node)
    if not modules:
        return "# REPO-MAP (AST Snapshot)\n", estimate_tokens("# REPO-MAP (AST Snapshot)\n")
    mod_pr_map, module_scores = _score_and_sort_modules(modules, pr_scores, focal_ids)
    header = "# REPO-MAP (AST Snapshot)\n\n"
    target_budget, prioritize_all_prod, tier1_budget = _compute_map_budgets(module_scores, max_tokens)
    tier1_blocks, tier1_mods = _build_tier1_section(module_scores, modules, header, tier1_budget, prioritize_all_prod)
    tier2_mods = sorted([m for m, _, _ in module_scores if m not in tier1_mods], key=lambda m: (_is_canonical_script(m), not _is_test_module(m), any(s.symbol_type == SymbolType.CLASS for s in modules[m]), mod_pr_map.get(m, 0.0), m), reverse=True)
    tier2_header = "### Moduli Secondari\n" if tier2_mods else ""
    t1_prefix = header + "\n".join(tier1_blocks) + "\n" + tier2_header
    tier2_lines = _build_tier2_section(tier2_mods, modules, t1_prefix, target_budget, prioritize_all_prod)
    blocks = [header.rstrip(), "", *tier1_blocks, *([tier2_header.rstrip(), *tier2_lines] if (tier2_header and tier2_lines) else [])]
    final_content = "\n".join(blocks).strip() + "\n"
    final_tokens, hard_cap = estimate_tokens(final_content), (850 if max_tokens == 1024 else max_tokens)
    return _truncate_with_marker(final_content, hard_cap) if final_tokens > hard_cap else (final_content, final_tokens)
