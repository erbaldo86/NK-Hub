# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib O(1) catalog facade for manifest, DOM shards, routing, and AST exports.
"""Facciata stdlib O(1) per manifesto, shard DOM-00..DOM-06, routing e AST export resolver."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from _internal.nk_common import unpack_shard_intent_table as _unpack_shard_intents
from _internal.nk_common.catalog_ast_exports import (  # noqa: F401
    _CLASS_EXPORT_CACHE,
    _collect_imported_class_exports,
    _collect_lazy_class_exports,
    _is_local_nk_module,
    _iter_module_level_statements,
    _load_local_mod_classes,
    _merge_imported_aliases,
    _parse_lazy_export_entry,
    _push_block_children,
    _resolve_rel_module_parts,
    collect_exported_class_names,
    extract_lazy_export_map,
    extract_lazy_export_specs,
    group_lazy_export_pairs_by_module,
    group_lazy_exports_by_module,
    resolve_dotted_module_file,
    resolve_scripts_search_roots,
)
from _internal.nk_common.paths import resolve_workspace_root

__all__ = [
    "clear_catalog_cache",
    "collect_exported_class_names",
    "extract_lazy_export_map",
    "extract_lazy_export_specs",
    "get_catalog_counts",
    "get_dashboard_node_map",
    "get_skill_mode_map",
    "get_skill_priority_keywords_map",
    "get_skill_routing_rules",
    "group_lazy_export_pairs_by_module",
    "group_lazy_exports_by_module",
    "load_all_domain_shards",
    "load_domain_shard",
    "load_registry_manifest",
    "resolve_dotted_module_file",
    "resolve_scripts_search_roots",
    "validate_catalog_contracts",
]

_MANIFEST_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_SHARD_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_FM_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_SECTOR_BY_DOMAIN: Dict[str, str] = {
    "DOM-01": "GOV_AND_ROUTING",
    "DOM-02": "IDEATION_AND_ARCH",
    "DOM-03": "BUILD_AND_HEAL",
    "DOM-04": "AUDIT_DAST_AND_RCA",
    "DOM-05": "MEMORY_TELEMETRY_AND_DOCS",
}


def clear_catalog_cache() -> None:
    """Svuota le cache in memoria del catalogo manifesto e degli shard."""
    _MANIFEST_CACHE.clear()
    _SHARD_CACHE.clear()


def _resolve_base_root(workspace_root: Optional[Union[str, Path]]) -> Path:
    return (
        Path(workspace_root).resolve()
        if workspace_root is not None
        else Path(resolve_workspace_root(__file__)).resolve()
    )


def _read_json_cached(
    cand: Path, cache: Dict[str, Tuple[int, int, Dict[str, Any]]]
) -> Optional[Dict[str, Any]]:
    if not cand.is_file():
        return None
    try:
        st, key = cand.stat(), str(cand)
        if (
            (cached := cache.get(key)) is not None
            and cached[0] == st.st_mtime_ns
            and cached[1] == st.st_size
        ):
            return dict(cached[2])
        if isinstance(data := json.loads(cand.read_text(encoding="utf-8-sig")), dict):
            cache[key] = (st.st_mtime_ns, st.st_size, data)
            return dict(data)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return None


def load_domain_shard(
    domain_id: str, workspace_root: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Carica uno shard DOM-0X.json privilegiando .staging/ rispetto alla produzione."""
    if not (clean_id := (domain_id or "").strip()):
        return {}
    fname = clean_id if clean_id.endswith(".json") else f"{clean_id}.json"
    base_root = _resolve_base_root(workspace_root)
    for cand in (
        base_root / ".staging" / "nk_genome" / "shards" / fname,
        base_root / "nk_genome" / "shards" / fname,
    ):
        if (data := _read_json_cached(cand, _SHARD_CACHE)) is not None:
            return data
    return {}


def load_all_domain_shards(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Carica tutti gli shard disponibili da DOM-00 a DOM-06 in ordine crescente."""
    shards: Dict[str, Dict[str, Any]] = {}
    for idx in range(7):
        dom_id = f"DOM-0{idx}"
        if data := load_domain_shard(dom_id, workspace_root=workspace_root):
            shards[dom_id] = data
    return shards


def _merge_shard_indexes(
    sdata: Dict[str, Any],
    dom_id: str,
    dom_name: str,
    skills_out: Dict[str, Dict[str, Any]],
    scripts_out: Dict[str, Dict[str, Any]],
    agents_out: Dict[str, Dict[str, Any]],
) -> None:
    for sk_name, sk_meta in sdata.get("skills_index", {}).items():
        if isinstance(sk_meta, dict):
            skills_out[sk_name] = {
                "name": sk_name,
                "domain_id": dom_id,
                "domain_name": dom_name,
                "sector": sk_meta.get("sector", dom_name),
                **sk_meta,
            }
    for sc_name, sc_meta in sdata.get("scripts_index", {}).items():
        if isinstance(sc_meta, dict):
            scripts_out[sc_name] = {
                "name": sc_name,
                "domain_id": dom_id,
                "domain_name": dom_name,
                "path": f"scripts/{sc_name}",
                **sc_meta,
            }
    for ag_name, ag_meta in sdata.get("native_agents_index", {}).items():
        if isinstance(ag_meta, dict):
            agents_out[ag_name] = {
                "name": ag_name,
                "domain_id": dom_id,
                "domain_name": dom_name,
                **ag_meta,
            }


def _merge_shard_payload(
    shard_id: str,
    sdata: Dict[str, Any],
    slim_data: Dict[str, Any],
    buckets: Tuple[Dict[str, Dict[str, Any]], ...],
) -> None:
    domains_out, skills_out, scripts_out, agents_out, dispatch_out = buckets
    dom_obj = sdata.get("domain")
    is_dom = isinstance(dom_obj, dict)
    unpacked_intents = _unpack_shard_intents(sdata.get("intent_dispatch_table", {}))
    dom_id = str(dom_obj.get("domain_id") or shard_id) if is_dom else shard_id
    dom_name = (
        str(dom_obj.get("name", ""))
        if is_dom
        else str(slim_data.get("domains", {}).get(dom_id, {}).get("name", ""))
    )
    dom_primary = str(dom_obj.get("primary_skill", "")) if is_dom else ""
    if is_dom:
        domains_out[dom_id] = {
            **dom_obj,
            "keywords": list(
                dict.fromkeys([*dom_obj.get("keywords", []), *unpacked_intents.keys()])
            ),
        }
    _merge_shard_indexes(sdata, dom_id, dom_name, skills_out, scripts_out, agents_out)
    for kw, entry in unpacked_intents.items():
        if isinstance(entry, list) and len(entry) >= 2:
            dispatch_out[kw] = {
                "domain_id": dom_id,
                "domain_name": dom_name,
                "primary_agent": str(entry[0]),
                "recommended_mode": str(entry[1]),
            }
        elif isinstance(entry, str):
            dispatch_out[kw] = {
                "domain_id": dom_id,
                "domain_name": dom_name,
                "primary_agent": dom_primary,
                "recommended_mode": entry,
            }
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
    for key, bucket in zip(
        (
            "domains",
            "skills_index",
            "scripts_index",
            "native_agents_index",
            "intent_dispatch_table",
        ),
        buckets,
    ):
        if bucket:
            merged[key] = bucket
    return merged


def load_registry_manifest(
    workspace_root: Optional[Union[str, Path]] = None, *, rehydrate: bool = True
) -> Dict[str, Any]:
    """Carica nk_registry_manifest.json privilegiando .staging/ con fallback a dict vuoto."""
    base_root = _resolve_base_root(workspace_root)
    for cand in (
        base_root / ".staging" / "nk_genome" / "nk_registry_manifest.json",
        base_root / "nk_genome" / "nk_registry_manifest.json",
    ):
        if (data := _read_json_cached(cand, _MANIFEST_CACHE)) is not None:
            return (
                _rehydrate_from_shards(data, base_root)
                if (rehydrate and "shards" in data)
                else data
            )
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
    if (
        (cached := _FM_CACHE.get(key)) is not None
        and cached[0] == st.st_mtime_ns
        and cached[1] == st.st_size
    ):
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


def _iter_overlay_skill_frontmatters(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Dict[str, Any]]:
    base_root, skills = _resolve_base_root(workspace_root), {}
    for base in (base_root / ".staging" / ".agents" / "skills", base_root / ".agents" / "skills"):
        if not base.is_dir():
            continue
        for md_path in sorted(base.glob("*/SKILL.md")):
            if (sk_name := md_path.parent.name) not in skills and (
                fm := _read_skill_frontmatter_cached(md_path)
            ):
                skills[sk_name] = fm
    return skills


def _pick_skill_meta(
    fm: Dict[str, Any], idx_meta: Dict[str, Any], key: str, default: Any = ""
) -> Any:
    return val if (val := fm.get(key)) else (idx_meta.get(key) or default)


def _build_skill_routing_entry(
    sk_name: str, fm: Dict[str, Any], idx_raw: Any
) -> Optional[Tuple[str, str, str, str, Tuple[str, ...]]]:
    idx_meta = idx_raw if isinstance(idx_raw, dict) else {}
    dom_id = str(_pick_skill_meta(fm, idx_meta, "domain_id", "DOM-03"))
    sector = str(
        _pick_skill_meta(fm, idx_meta, "sector", _SECTOR_BY_DOMAIN.get(dom_id, "BUILD_AND_HEAL"))
    )
    subagent = str(_pick_skill_meta(fm, idx_meta, "native_subagent"))
    pkws, rkws = (
        _pick_skill_meta(fm, idx_meta, "priority_keywords", ()),
        _pick_skill_meta(fm, idx_meta, "routing_keywords", ()),
    )
    merged_kws = tuple(
        dict.fromkeys(str(k).strip().lower() for k in (*pkws, *rkws) if str(k).strip())
    )
    return (sk_name, dom_id, sector, subagent, merged_kws) if (merged_kws and subagent) else None


def get_skill_routing_rules(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[Tuple[str, str, str, str, Tuple[str, ...]], ...]:
    """Costruisce SKILL_ROUTING_RULES dinamicamente da manifest/shard e frontmatter SKILL.md."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = (
        load_registry_manifest(base_root, rehydrate=True),
        _iter_overlay_skill_frontmatters(base_root),
    )
    skills_idx = (
        manifest.get("skills_index") if isinstance(manifest.get("skills_index"), dict) else {}
    )
    return tuple(
        entry
        for sk_name in dict.fromkeys([*fm_map.keys(), *skills_idx.keys()])
        if (
            entry := _build_skill_routing_entry(
                sk_name, fm_map.get(sk_name, {}), skills_idx.get(sk_name)
            )
        )
        is not None
    )


def get_skill_priority_keywords_map(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Tuple[str, ...]]:
    """Restituisce la mappa skill -> priority_keywords normalizzate per pesatura routing."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = (
        load_registry_manifest(base_root, rehydrate=True),
        _iter_overlay_skill_frontmatters(base_root),
    )
    skills_idx = (
        manifest.get("skills_index") if isinstance(manifest.get("skills_index"), dict) else {}
    )
    out: Dict[str, Tuple[str, ...]] = {}
    for sk_name in dict.fromkeys(list(fm_map.keys()) + list(skills_idx.keys())):
        fm = fm_map.get(sk_name, {})
        idx_meta = skills_idx.get(sk_name, {}) if isinstance(skills_idx.get(sk_name), dict) else {}
        pkws = fm.get("priority_keywords") or idx_meta.get("priority_keywords") or []
        if cleaned := tuple(dict.fromkeys(str(k).strip().lower() for k in pkws if str(k).strip())):
            out[sk_name] = cleaned
    return out


def get_dashboard_node_map(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[int, Tuple[str, str, str, str, bool]]:
    """Costruisce DASHBOARD_NODE_MAP dinamicamente dai frontmatter SKILL.md e dal manifesto."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = (
        load_registry_manifest(base_root, rehydrate=True),
        _iter_overlay_skill_frontmatters(base_root),
    )
    skills_idx = (
        manifest.get("skills_index") if isinstance(manifest.get("skills_index"), dict) else {}
    )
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
        sector = str(
            fm.get("sector")
            or idx_meta.get("sector")
            or _SECTOR_BY_DOMAIN.get(dom_id, "BUILD_AND_HEAL")
        )
        subagent = str(fm.get("native_subagent") or idx_meta.get("native_subagent") or "")
        node_map[node_idx] = (
            sk_name,
            dom_id,
            sector,
            subagent,
            bool(fm.get("read_only", idx_meta.get("read_only", False))),
        )
    return dict(sorted(node_map.items()))


def get_skill_mode_map(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, str]:
    """
    Restituisce {skill_name: recommended_mode} da default_mode/read_only dei frontmatter SKILL.md.
    """
    fm_map = _iter_overlay_skill_frontmatters(_resolve_base_root(workspace_root))
    modes: Dict[str, str] = {}
    for sk_name, fm in fm_map.items():
        if bool(fm.get("read_only", False)):
            modes[sk_name] = "mode_d"
        elif (raw_mode := str(fm.get("default_mode", "") or "").strip().lower()) in (
            "mode_a",
            "mode_b",
            "mode_c",
            "mode_d",
        ):
            modes[sk_name] = raw_mode
    return modes


def _count_agents_fallback(base_root: Path) -> int:
    plugin_names = {
        p.stem
        for base in (
            base_root / ".staging" / ".agents" / "plugins" / "nk-gate" / "agents",
            base_root / ".agents" / "plugins" / "nk-gate" / "agents",
        )
        if base.is_dir()
        for p in base.glob("*.md")
    }
    if plugin_names:
        return len(plugin_names)
    return len(
        {
            p.parent.name
            for base in (
                base_root / ".staging" / ".agents" / "agents",
                base_root / ".agents" / "agents",
            )
            if base.is_dir()
            for p in base.glob("*/agent.md")
        }
    )


def get_catalog_counts(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, int]:
    """Restituisce i conteggi dinamici di skill, sub-agenti e nodi dashboard dal catalogo SSOT."""
    base_root = _resolve_base_root(workspace_root)
    manifest, fm_map = (
        load_registry_manifest(base_root, rehydrate=True),
        _iter_overlay_skill_frontmatters(base_root),
    )
    skills_n = len(fm_map) if fm_map else len(manifest.get("skills_index", {}))
    agents_n = len(manifest.get("native_agents_index", {})) or _count_agents_fallback(base_root)
    nodes_n = len(get_dashboard_node_map(base_root))
    if (
        workspace_root is not None
        and skills_n == 0
        and agents_n == 0
        and _resolve_base_root(None) != base_root
    ):
        return get_catalog_counts(workspace_root=None)
    return {"skills": skills_n, "agents": agents_n, "dashboard_nodes": nodes_n}


def validate_catalog_contracts(
    records: list[Dict[str, Any]], model_cls: Any = None
) -> Dict[str, Any]:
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
