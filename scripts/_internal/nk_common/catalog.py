# -*- coding: utf-8 -*-
"""Facciata stdlib O(1) per manifesto, shard DOM-00..DOM-06, routing e AST export resolver."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common import unpack_shard_intent_table as _unpack_shard_intents
from _internal.nk_common.paths import resolve_workspace_root

__all__ = [
    "clear_catalog_cache", "collect_exported_class_names", "extract_lazy_export_map",
    "extract_lazy_export_specs", "get_catalog_counts", "get_dashboard_node_map",
    "get_skill_mode_map", "get_skill_priority_keywords_map", "get_skill_routing_rules",
    "group_lazy_export_pairs_by_module", "group_lazy_exports_by_module", "load_all_domain_shards",
    "load_domain_shard", "load_registry_manifest", "resolve_dotted_module_file",
    "resolve_scripts_search_roots", "validate_catalog_contracts",
]

_MANIFEST_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_SHARD_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_FM_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_CLASS_EXPORT_CACHE: Dict[Tuple[Path, int, int], List[str]] = {}
_SECTOR_BY_DOMAIN: Dict[str, str] = {
    "DOM-01": "GOV_AND_ROUTING", "DOM-02": "IDEATION_AND_ARCH", "DOM-03": "BUILD_AND_HEAL",
    "DOM-04": "AUDIT_DAST_AND_RCA", "DOM-05": "MEMORY_TELEMETRY_AND_DOCS",
}


def clear_catalog_cache() -> None:
    """Svuota le cache in memoria del catalogo manifesto e degli shard."""
    _MANIFEST_CACHE.clear()
    _SHARD_CACHE.clear()


def _resolve_base_root(workspace_root: Optional[Union[str, Path]]) -> Path:
    return Path(workspace_root).resolve() if workspace_root is not None else Path(resolve_workspace_root(__file__)).resolve()


def _read_json_cached(cand: Path, cache: Dict[str, Tuple[int, int, Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    if not cand.is_file():
        return None
    try:
        st, key = cand.stat(), str(cand)
        if (cached := cache.get(key)) is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return dict(cached[2])
        if isinstance(data := json.loads(cand.read_text(encoding="utf-8-sig")), dict):
            cache[key] = (st.st_mtime_ns, st.st_size, data)
            return dict(data)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return None


def load_domain_shard(domain_id: str, workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Carica uno shard DOM-0X.json privilegiando .staging/ rispetto alla produzione."""
    if not (clean_id := (domain_id or "").strip()):
        return {}
    fname = clean_id if clean_id.endswith(".json") else f"{clean_id}.json"
    base_root = _resolve_base_root(workspace_root)
    for cand in (base_root / ".staging" / "nk_genome" / "shards" / fname, base_root / "nk_genome" / "shards" / fname):
        if (data := _read_json_cached(cand, _SHARD_CACHE)) is not None:
            return data
    return {}


def load_all_domain_shards(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, Dict[str, Any]]:
    """Carica tutti gli shard disponibili da DOM-00 a DOM-06 in ordine crescente."""
    shards: Dict[str, Dict[str, Any]] = {}
    for idx in range(7):
        dom_id = f"DOM-0{idx}"
        if data := load_domain_shard(dom_id, workspace_root=workspace_root):
            shards[dom_id] = data
    return shards


def _merge_shard_indexes(
    sdata: Dict[str, Any], dom_id: str, dom_name: str,
    skills_out: Dict[str, Dict[str, Any]], scripts_out: Dict[str, Dict[str, Any]], agents_out: Dict[str, Dict[str, Any]],
) -> None:
    for sk_name, sk_meta in sdata.get("skills_index", {}).items():
        if isinstance(sk_meta, dict):
            skills_out[sk_name] = {"name": sk_name, "domain_id": dom_id, "domain_name": dom_name, "sector": sk_meta.get("sector", dom_name), **sk_meta}
    for sc_name, sc_meta in sdata.get("scripts_index", {}).items():
        if isinstance(sc_meta, dict):
            scripts_out[sc_name] = {"name": sc_name, "domain_id": dom_id, "domain_name": dom_name, "path": f"scripts/{sc_name}", **sc_meta}
    for ag_name, ag_meta in sdata.get("native_agents_index", {}).items():
        if isinstance(ag_meta, dict):
            agents_out[ag_name] = {"name": ag_name, "domain_id": dom_id, "domain_name": dom_name, **ag_meta}


def _merge_shard_payload(
    shard_id: str, sdata: Dict[str, Any], slim_data: Dict[str, Any], buckets: Tuple[Dict[str, Dict[str, Any]], ...],
) -> None:
    domains_out, skills_out, scripts_out, agents_out, dispatch_out = buckets
    dom_obj = sdata.get("domain")
    is_dom = isinstance(dom_obj, dict)
    unpacked_intents = _unpack_shard_intents(sdata.get("intent_dispatch_table", {}))
    dom_id = str(dom_obj.get("domain_id") or shard_id) if is_dom else shard_id
    dom_name = str(dom_obj.get("name", "")) if is_dom else str(slim_data.get("domains", {}).get(dom_id, {}).get("name", ""))
    dom_primary = str(dom_obj.get("primary_skill", "")) if is_dom else ""
    if is_dom:
        domains_out[dom_id] = {**dom_obj, "keywords": list(dict.fromkeys([*dom_obj.get("keywords", []), *unpacked_intents.keys()]))}
    _merge_shard_indexes(sdata, dom_id, dom_name, skills_out, scripts_out, agents_out)
    for kw, entry in unpacked_intents.items():
        if isinstance(entry, list) and len(entry) >= 2:
            dispatch_out[kw] = {"domain_id": dom_id, "domain_name": dom_name, "primary_agent": str(entry[0]), "recommended_mode": str(entry[1])}
        elif isinstance(entry, str):
            dispatch_out[kw] = {"domain_id": dom_id, "domain_name": dom_name, "primary_agent": dom_primary, "recommended_mode": entry}
        elif isinstance(entry, dict):
            dispatch_out[kw] = entry


def _rehydrate_from_shards(slim_data: Dict[str, Any], workspace_root: Path) -> Dict[str, Any]:
    shards_decl = slim_data.get("shards")
    if not isinstance(shards_decl, dict) or not shards_decl:
        return slim_data
    merged: Dict[str, Any] = dict(slim_data)
    buckets: Tuple[Dict[str, Dict[str, Any]], ...] = ({}, {}, {}, {}, {})
    for shard_id in sorted(shards_decl):
        if not (sdata := load_domain_shard(shard_id, workspace_root=workspace_root)):
            continue
        if shard_id == "DOM-00":
            for k in ("global_hygiene_profile", "docs_and_setup_index", "milestone_anchor_id"):
                if sdata.get(k) if k == "milestone_anchor_id" else (k in sdata):
                    merged[k] = sdata[k]
        elif shard_id == "DOM-06":
            merged["release_meta"] = sdata
        else:
            _merge_shard_payload(shard_id, sdata, slim_data, buckets)
    for key, bucket in zip(("domains", "skills_index", "scripts_index", "native_agents_index", "intent_dispatch_table"), buckets):
        if bucket:
            merged[key] = bucket
    return merged


def load_registry_manifest(workspace_root: Optional[Union[str, Path]] = None, *, rehydrate: bool = True) -> Dict[str, Any]:
    """Carica nk_registry_manifest.json privilegiando .staging/ con fallback a dict vuoto."""
    base_root = _resolve_base_root(workspace_root)
    for cand in (base_root / ".staging" / "nk_genome" / "nk_registry_manifest.json", base_root / "nk_genome" / "nk_registry_manifest.json"):
        if (data := _read_json_cached(cand, _MANIFEST_CACHE)) is not None:
            return _rehydrate_from_shards(data, base_root) if (rehydrate and "shards" in data) else data
    return {}


def _parse_frontmatter_scalar(raw_val: str) -> Any:
    s = raw_val.strip()
    if not s:
        return ""
    if s.startswith(("[", "{", '"')):
        try:
            return json.loads(s)
        except (ValueError, json.JSONDecodeError, TypeError):
            return s
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1]
    if (low := s.lower()) in ("true", "false"):
        return low == "true"
    try:
        return int(s)
    except ValueError:
        return s


def _parse_frontmatter_lines(raw_yaml: str) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    cur_list_key: Optional[str] = None
    for raw_line in raw_yaml.splitlines():
        if not (s := raw_line.strip()) or s.startswith("#"):
            continue
        if s.startswith("- ") and cur_list_key is not None:
            if isinstance(lst := meta.setdefault(cur_list_key, []), list):
                lst.append(_parse_frontmatter_scalar(s[2:]))
            continue
        if ":" in raw_line:
            k_part, v_part = raw_line.split(":", 1)
            k_clean, v_clean = k_part.strip(), v_part.strip()
            meta[k_clean] = [] if not v_clean else _parse_frontmatter_scalar(v_clean)
            cur_list_key = k_clean if not v_clean else None
    return meta


def _read_skill_frontmatter_cached(md_path: Path) -> Dict[str, Any]:
    try:
        st = md_path.stat()
    except OSError:
        return {}
    key = str(md_path)
    if (cached := _FM_CACHE.get(key)) is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return dict(cached[2])
    try:
        text = md_path.read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    if not text.startswith("---") or len(parts := text.split("---", 2)) < 3:
        return {}
    meta = _parse_frontmatter_lines(parts[1])
    _FM_CACHE[key] = (st.st_mtime_ns, st.st_size, meta)
    return dict(meta)


def _iter_overlay_skill_frontmatters(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, Dict[str, Any]]:
    base_root, skills = _resolve_base_root(workspace_root), {}
    for base in (base_root / ".staging" / ".agents" / "skills", base_root / ".agents" / "skills"):
        if not base.is_dir():
            continue
        for md_path in sorted(base.glob("*/SKILL.md")):
            if (sk_name := md_path.parent.name) not in skills and (fm := _read_skill_frontmatter_cached(md_path)):
                skills[sk_name] = fm
    return skills


def _pick_skill_meta(fm: Dict[str, Any], idx_meta: Dict[str, Any], key: str, default: Any = "") -> Any:
    return val if (val := fm.get(key)) else (idx_meta.get(key) or default)


def _build_skill_routing_entry(sk_name: str, fm: Dict[str, Any], idx_raw: Any) -> Optional[Tuple[str, str, str, str, Tuple[str, ...]]]:
    idx_meta = idx_raw if isinstance(idx_raw, dict) else {}
    if str(_pick_skill_meta(fm, idx_meta, "dashboard_node")) == "Hub":
        return None
    dom_id = str(_pick_skill_meta(fm, idx_meta, "domain_id", "DOM-03"))
    sector = str(_pick_skill_meta(fm, idx_meta, "sector", _SECTOR_BY_DOMAIN.get(dom_id, "BUILD_AND_HEAL")))
    subagent = str(_pick_skill_meta(fm, idx_meta, "native_subagent"))
    pkws, rkws = _pick_skill_meta(fm, idx_meta, "priority_keywords", ()), _pick_skill_meta(fm, idx_meta, "routing_keywords", ())
    merged_kws = tuple(dict.fromkeys(str(k).strip().lower() for k in (*pkws, *rkws) if str(k).strip()))
    return (sk_name, dom_id, sector, subagent, merged_kws) if (merged_kws and subagent) else None


def get_skill_routing_rules(workspace_root: Optional[Union[str, Path]] = None) -> Tuple[Tuple[str, str, str, str, Tuple[str, ...]], ...]:
    """Costruisce SKILL_ROUTING_RULES dinamicamente da manifest/shard e frontmatter SKILL.md."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = load_registry_manifest(base_root, rehydrate=True), _iter_overlay_skill_frontmatters(base_root)
    skills_idx = manifest.get("skills_index") if isinstance(manifest.get("skills_index"), dict) else {}
    return tuple(
        entry for sk_name in dict.fromkeys([*fm_map.keys(), *skills_idx.keys()])
        if (entry := _build_skill_routing_entry(sk_name, fm_map.get(sk_name, {}), skills_idx.get(sk_name))) is not None
    )


def get_skill_priority_keywords_map(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, Tuple[str, ...]]:
    """Restituisce la mappa skill -> priority_keywords normalizzate per pesatura routing."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = load_registry_manifest(base_root, rehydrate=True), _iter_overlay_skill_frontmatters(base_root)
    skills_idx = manifest.get("skills_index") if isinstance(manifest.get("skills_index"), dict) else {}
    out: Dict[str, Tuple[str, ...]] = {}
    for sk_name in dict.fromkeys(list(fm_map.keys()) + list(skills_idx.keys())):
        fm = fm_map.get(sk_name, {})
        idx_meta = skills_idx.get(sk_name, {}) if isinstance(skills_idx.get(sk_name), dict) else {}
        pkws = fm.get("priority_keywords") or idx_meta.get("priority_keywords") or []
        if cleaned := tuple(dict.fromkeys(str(k).strip().lower() for k in pkws if str(k).strip())):
            out[sk_name] = cleaned
    return out


def get_dashboard_node_map(workspace_root: Optional[Union[str, Path]] = None) -> Dict[int, Tuple[str, str, str, str, bool]]:
    """Costruisce DASHBOARD_NODE_MAP dinamicamente dai frontmatter SKILL.md e dal manifesto."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = load_registry_manifest(base_root, rehydrate=True), _iter_overlay_skill_frontmatters(base_root)
    skills_idx = manifest.get("skills_index") if isinstance(manifest.get("skills_index"), dict) else {}
    node_map: Dict[int, Tuple[str, str, str, str, bool]] = {}
    for sk_name in sorted(set(fm_map) | set(skills_idx)):
        fm = fm_map.get(sk_name, {})
        idx_meta = skills_idx.get(sk_name, {}) if isinstance(skills_idx.get(sk_name), dict) else {}
        raw_node = fm.get("dashboard_node", idx_meta.get("dashboard_node"))
        if raw_node is None or str(raw_node) == "Hub":
            continue
        try:
            node_idx = int(str(raw_node))
        except ValueError:
            continue
        dom_id = str(fm.get("domain_id") or idx_meta.get("domain_id") or "DOM-03")
        sector = str(fm.get("sector") or idx_meta.get("sector") or _SECTOR_BY_DOMAIN.get(dom_id, "BUILD_AND_HEAL"))
        subagent = str(fm.get("native_subagent") or idx_meta.get("native_subagent") or "")
        node_map[node_idx] = (sk_name, dom_id, sector, subagent, bool(fm.get("read_only", idx_meta.get("read_only", False))))
    return dict(sorted(node_map.items()))


def get_skill_mode_map(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, str]:
    """Restituisce {skill_name: recommended_mode} da default_mode/read_only dei frontmatter SKILL.md."""
    fm_map = _iter_overlay_skill_frontmatters(_resolve_base_root(workspace_root))
    modes: Dict[str, str] = {}
    for sk_name, fm in fm_map.items():
        if bool(fm.get("read_only", False)):
            modes[sk_name] = "mode_d"
        elif (raw_mode := str(fm.get("default_mode", "") or "").strip().lower()) in ("mode_a", "mode_b", "mode_c", "mode_d"):
            modes[sk_name] = raw_mode
    return modes


def _count_agents_fallback(base_root: Path) -> int:
    plugin_names = {
        p.stem for base in (base_root / ".staging" / ".agents" / "plugins" / "nk-gate" / "agents", base_root / ".agents" / "plugins" / "nk-gate" / "agents")
        if base.is_dir() for p in base.glob("*.md")
    }
    if plugin_names:
        return len(plugin_names)
    return len({p.parent.name for base in (base_root / ".staging" / ".agents" / "agents", base_root / ".agents" / "agents") if base.is_dir() for p in base.glob("*/agent.md")})


def get_catalog_counts(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, int]:
    """Restituisce i conteggi dinamici di skill, sub-agenti e nodi dashboard dal catalogo SSOT."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = load_registry_manifest(base_root, rehydrate=True), _iter_overlay_skill_frontmatters(base_root)
    skills_n = len(fm_map) if fm_map else len(manifest.get("skills_index", {}))
    agents_n = len(manifest.get("native_agents_index", {})) or _count_agents_fallback(base_root)
    nodes_n = len(get_dashboard_node_map(base_root))
    if workspace_root is not None and skills_n == 0 and agents_n == 0 and (hub_root := _resolve_base_root(None)) != base_root:
        return get_catalog_counts(workspace_root=None)
    return {"skills": skills_n, "agents": agents_n, "dashboard_nodes": nodes_n}


def validate_catalog_contracts(records: list[Dict[str, Any]], model_cls: Any = None) -> Dict[str, Any]:
    """Valida opzionalmente i record frontmatter contro un modello Pydantic compile-time."""
    if model_cls is None:
        return {"passed": True, "errors": [], "validated": len(records)}
    errors: list[str] = []
    for idx, rec in enumerate(records):
        try:
            model_cls.model_validate(rec)
        except Exception as exc:
            errors.append(f"record[{idx}]: {exc}")
    return {"passed": not errors, "errors": errors, "validated": len(records)}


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
            if (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING"):
                continue
            stack = list(stmt.body) + list(stmt.orelse) + stack
        elif isinstance(stmt, (ast.Try, ast.With, ast.AsyncWith)):
            _push_block_children(stmt, stack)
    return collected


def _parse_lazy_export_entry(export_name: str, val_node: ast.AST) -> Optional[Tuple[str, str]]:
    if isinstance(val_node, ast.Constant) and isinstance(val_node.value, str) and (raw_val := val_node.value.strip()):
        if ":" in raw_val:
            mod_name, orig_name = raw_val.split(":", 1)
            return (mod_name.strip(), orig_name.strip() or export_name) if mod_name.strip() else None
        return (raw_val, export_name)
    if isinstance(val_node, (ast.Tuple, ast.List)) and len(val_node.elts) == 2:
        mod_node, sym_node = val_node.elts
        if isinstance(mod_node, ast.Constant) and isinstance(mod_node.value, str) and isinstance(sym_node, ast.Constant) and isinstance(sym_node.value, str):
            if mod_name := mod_node.value.strip():
                return (mod_name, sym_node.value.strip() or export_name)
    return None


def extract_lazy_export_specs(tree: ast.AST) -> Dict[str, Tuple[str, str]]:
    """Estrae da AST la mappa simbolo_esportato -> (modulo_puntato, simbolo_origine)."""
    specs: Dict[str, Tuple[str, str]] = {}
    for stmt in _iter_module_level_statements(tree):
        val_node: Optional[ast.AST] = None
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_LAZY_EXPORT_MAP" for t in stmt.targets):
            val_node = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "_LAZY_EXPORT_MAP":
            val_node = stmt.value
        if not isinstance(val_node, ast.Dict):
            continue
        for k_node, v_node in zip(val_node.keys, val_node.values):
            if isinstance(k_node, ast.Constant) and isinstance(k_node.value, str) and (export_name := k_node.value.strip()):
                if (parsed := _parse_lazy_export_entry(export_name, v_node)) is not None:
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


def _resolve_rel_module_parts(clean_mod: str, search_roots: Sequence[Path], cur_dir: Optional[Path], eff_level: int, alias_name: Optional[str]) -> Optional[List[str]]:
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


def resolve_dotted_module_file(
    module_name: str, search_roots: Sequence[Path], cur_dir: Optional[Path] = None, level: int = 0, alias_name: Optional[str] = None,
) -> Optional[Path]:
    """Risolve un nome modulo puntato o relativo verso il file .py corrispondente."""
    clean_mod, eff_level = (module_name or "").split(":", 1)[0].strip(), level
    if clean_mod.startswith(".") and eff_level == 0:
        stripped = clean_mod.lstrip(".")
        eff_level, clean_mod = len(clean_mod) - len(stripped), stripped
    if eff_level > 0:
        if (rel_parts := _resolve_rel_module_parts(clean_mod, search_roots, cur_dir, eff_level, alias_name)) is None:
            return None
    else:
        if not clean_mod or not (parts := [p for p in clean_mod.split(".") if p]):
            return None
        rel_parts = parts[1:] if (parts[0] == "scripts" and len(parts) > 1) else parts
    for root in search_roots:
        if (py_cand := root.joinpath(*rel_parts).with_suffix(".py")).is_file():
            return py_cand.resolve()
        if (pkg_cand := root.joinpath(*rel_parts, "__init__.py")).is_file():
            return pkg_cand.resolve()
    return None


def resolve_scripts_search_roots(file_path: Path) -> List[Path]:
    """Restituisce le cartelle scripts overlay (staging prima di produzione) da file_path."""
    try:
        resolved = file_path.resolve()
    except OSError:
        resolved = file_path
    roots, seen = [], set()

    def _add(cand: Path) -> None:
        if cand.is_dir():
            try:
                res = cand.resolve()
            except OSError:
                res = cand
            if res not in seen:
                seen.add(res)
                roots.append(cand)

    for anc in (resolved.parent, *resolved.parent.parents):
        if anc.name == "scripts":
            _add(anc if anc.parent.name == ".staging" else anc.parent / ".staging" / "scripts")
            _add(anc.parent.parent / "scripts" if anc.parent.name == ".staging" else anc)
            break
        if anc.name == ".staging":
            _add(anc / "scripts")
            _add(anc.parent / "scripts")
            break
    if not roots:
        _add(resolved.parent)
    return roots


def _load_local_mod_classes(
    mod_file: Path, wanted: Optional[Set[str]], roots: Sequence[Path], seen_visited: Set[Path], memo: Dict[Path, Set[str]],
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
    cls_set = set(collect_exported_class_names(sub_tree, rp, search_roots=roots, visited=seen_visited | {rp}, _memo=memo))
    memo[rp], _CLASS_EXPORT_CACHE[ckey] = cls_set, sorted(cls_set)
    return cls_set if wanted is None else (cls_set & wanted)


def _merge_imported_aliases(
    aliases: List[ast.alias], avail: Set[str], seen_names: Set[str], result: List[str],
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

def _collect_imported_class_exports(
    tree: ast.AST, roots: List[Path], cur_dir: Path, seen_visited: Set[Path], memo: Dict[Path, Set[str]], seen_names: Set[str], result: List[str],
) -> None:
    for stmt in _iter_module_level_statements(tree):
        if not isinstance(stmt, ast.ImportFrom) or not _is_local_nk_module(stmt.module or "", level=stmt.level):
            continue
        grouped: Dict[Path, List[ast.alias]] = {}
        for alias in stmt.names:
            mf = resolve_dotted_module_file(stmt.module or "", roots, cur_dir=cur_dir, level=stmt.level, alias_name=alias.name if stmt.module is None else None)
            if mf is not None:
                grouped.setdefault(mf, []).append(alias)
        for mod_file, aliases in grouped.items():
            wanted = None if any(a.name == "*" for a in aliases) else {a.name for a in aliases}
            _merge_imported_aliases(aliases, _load_local_mod_classes(mod_file, wanted, roots, seen_visited, memo), seen_names, result)

def _collect_lazy_class_exports(
    tree: ast.AST, roots: List[Path], cur_dir: Path, seen_visited: Set[Path], memo: Dict[Path, Set[str]], seen_names: Set[str], result: List[str],
) -> None:
    for mod_name, pairs in group_lazy_export_pairs_by_module(tree).items():
        if not _is_local_nk_module(mod_name, allow_dot=True):
            continue
        if (mod_file := resolve_dotted_module_file(mod_name, roots, cur_dir=cur_dir)) is None:
            continue
        avail = _load_local_mod_classes(mod_file, {orig for orig, _ in pairs}, roots, seen_visited, memo)
        for orig_sym, export_sym in pairs:
            if orig_sym in avail and export_sym not in seen_names:
                seen_names.add(export_sym)
                result.append(export_sym)

def collect_exported_class_names(
    tree: ast.AST, file_path: Path, search_roots: Optional[Sequence[Path]] = None,
    visited: Optional[Set[Path]] = None, _memo: Optional[Dict[Path, Set[str]]] = None,
) -> List[str]:
    """Raccoglie le ClassDef dirette e quelle riesportate localmente via ImportFrom o _LAZY_EXPORT_MAP."""
    memo, seen_visited = (_memo if _memo is not None else {}), set(visited or ())
    cur_resolved: Optional[Path] = None
    try:
        cur_resolved = file_path.resolve()
        if cur_resolved in memo:
            return sorted(memo[cur_resolved])
        seen_visited.add(cur_resolved)
    except OSError:
        pass
    roots, cur_dir = (list(search_roots) if search_roots else resolve_scripts_search_roots(file_path)), file_path.parent
    result = [node.name for node in getattr(tree, "body", []) if isinstance(node, ast.ClassDef)]
    seen_names: Set[str] = set(result)
    _collect_imported_class_exports(tree, roots, cur_dir, seen_visited, memo, seen_names, result)
    _collect_lazy_class_exports(tree, roots, cur_dir, seen_visited, memo, seen_names, result)
    if cur_resolved is not None:
        memo[cur_resolved] = set(result)
    return result
