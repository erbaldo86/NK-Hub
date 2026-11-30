"""Helper di reidratazione shard JSON per domain_matcher."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def _resolve_shard_file_path(base_dir: Path, rel_path: str) -> Optional[Path]:
    """Risolve uno shard JSON in base_dir con fallback su nk_genome di produzione."""
    shard_file = base_dir / str(rel_path)
    if shard_file.is_file():
        return shard_file
    prod_genome_dir = next(
        (anc.parent / "nk_genome" for anc in base_dir.parents if anc.name == ".staging"),
        None,
    )
    if prod_genome_dir is not None:
        alt_file = prod_genome_dir / str(rel_path)
        if alt_file.is_file():
            return alt_file
    return None


def _unpack_shard_intent_table(raw_intent_tbl: Any) -> Dict[str, Any]:
    unpacked: Dict[str, Any] = {}
    if not isinstance(raw_intent_tbl, dict):
        return unpacked
    routes_grp = raw_intent_tbl.get("_routes")
    if isinstance(routes_grp, list):
        for item in routes_grp:
            if isinstance(item, list) and len(item) >= 3 and isinstance(item[2], list):
                for kw in item[2]:
                    unpacked[str(kw)] = [str(item[0]), str(item[1])]
    for kw, entry in raw_intent_tbl.items():
        if kw != "_routes":
            unpacked[kw] = entry
    return unpacked


def _merge_single_shard_into(
    shard_id: str, sdata: Dict[str, Any], slim_data: Dict[str, Any],
    domains_out: Dict[str, Dict[str, Any]], skills_out: Dict[str, Dict[str, Any]],
    scripts_out: Dict[str, Dict[str, Any]], dispatch_out: Dict[str, Dict[str, Any]],
) -> None:
    unpacked_intents = _unpack_shard_intent_table(sdata.get("intent_dispatch_table", {}))
    dom_obj = sdata.get("domain")
    dom_id = str(dom_obj.get("domain_id") or shard_id) if isinstance(dom_obj, dict) else shard_id
    dom_name = (
        str(dom_obj.get("name", ""))
        if isinstance(dom_obj, dict)
        else str(slim_data.get("domains", {}).get(dom_id, {}).get("name", ""))
    )
    dom_primary = str(dom_obj.get("primary_skill", "")) if isinstance(dom_obj, dict) else ""
    if isinstance(dom_obj, dict):
        domains_out[dom_id] = {
            **dom_obj,
            "keywords": list(dict.fromkeys(list(dom_obj.get("keywords", [])) + list(unpacked_intents.keys()))),
        }
    for sk_name, sk_meta in sdata.get("skills_index", {}).items():
        if isinstance(sk_meta, dict):
            skills_out[sk_name] = {
                "name": sk_name, "domain_id": dom_id, "domain_name": dom_name,
                "sector": sk_meta.get("sector", dom_name), **sk_meta,
            }
    for sc_name, sc_meta in sdata.get("scripts_index", {}).items():
        if isinstance(sc_meta, dict):
            scripts_out[sc_name] = {"name": sc_name, "domain_id": dom_id, "domain_name": dom_name, **sc_meta}
    for kw, entry in unpacked_intents.items():
        if isinstance(entry, list) and len(entry) >= 2:
            dispatch_out[kw] = {"domain_id": dom_id, "domain_name": dom_name, "primary_agent": str(entry[0]), "recommended_mode": str(entry[1])}
        elif isinstance(entry, str):
            dispatch_out[kw] = {"domain_id": dom_id, "domain_name": dom_name, "primary_agent": dom_primary, "recommended_mode": entry}
        elif isinstance(entry, dict):
            dispatch_out[kw] = entry


def _rehydrate_router_manifest_shards(
    manifest_path: Path, slim_data: Dict[str, Any]
) -> Dict[str, Any]:
    """Reidrata in O(1) i metadati shard DOM-01..DOM-05 per VibeSprintRouter."""
    shards_decl = slim_data.get("shards")
    if not isinstance(shards_decl, dict) or not shards_decl:
        return slim_data
    base_dir = manifest_path.parent
    merged: Dict[str, Any] = dict(slim_data)
    domains_out: Dict[str, Dict[str, Any]] = {}
    skills_out: Dict[str, Dict[str, Any]] = {}
    scripts_out: Dict[str, Dict[str, Any]] = {}
    dispatch_out: Dict[str, Dict[str, Any]] = {}
    for shard_id, rel_path in sorted(shards_decl.items()):
        if shard_id in ("DOM-00", "DOM-06"):
            continue
        shard_file = _resolve_shard_file_path(base_dir, str(rel_path))
        if shard_file is None:
            continue
        try:
            sdata = json.loads(shard_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(sdata, dict):
            _merge_single_shard_into(shard_id, sdata, slim_data, domains_out, skills_out, scripts_out, dispatch_out)
    for key, val in (
        ("domains", domains_out),
        ("skills_index", skills_out),
        ("scripts_index", scripts_out),
        ("intent_dispatch_table", dispatch_out),
    ):
        if val:
            merged[key] = val
    return merged


def build_shortcut_domain_match(
    raw_norm: str, dash_map: Tuple[Tuple[str, str, str, str, bool], ...],
    multi_space_re: Any, punct_norm_re: Any, short_confirmations: Any,
    parse_dashboard_fn: Any,
) -> Optional[Dict[str, Any]]:
    """Gestisce selettori dashboard [0..9] e conferme brevi in O(1)."""
    sel_idx = parse_dashboard_fn(raw_norm)
    if sel_idx is not None:
        sk_name, dom_id, dom_name, subagent, _is_ro = dash_map[sel_idx]
        return {
            "domain_id": dom_id, "domain_name": dom_name, "primary_skill": sk_name,
            "matched_skills": [sk_name], "native_subagent": subagent,
            "matched_triggers": [f"[{sel_idx}]"], "dashboard_node": sel_idx,
        }
    if len(raw_norm) <= 128:
        norm_fast = multi_space_re.sub(" ", punct_norm_re.sub(" ", raw_norm.lower())).strip()
        if norm_fast in short_confirmations:
            return {
                "domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL",
                "primary_skill": "NK-Python-Async-Builder",
                "matched_skills": ["NK-Python-Async-Builder"],
                "native_subagent": "NK-Builder-Agent", "matched_triggers": [],
            }
    return None
