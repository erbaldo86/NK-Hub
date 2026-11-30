"""Motore di interrogazione O(1) multi-entita per domini, skill, script e intent."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from _internal.nk_registry_indexer.lookup_helpers import (
    _MODE_A_CUES,  # noqa: F401
    _TETRALOGY_SANITIZE,  # noqa: F401
    _build_dispatch_intent_result,
    _count_rule_keyword_hits,  # noqa: F401
    _infer_granular_mode,  # noqa: F401
    _lookup_dispatch_fallback,
    _lookup_granular_skills,
    lookup_internal_or_asset_impl,
)
from _internal.nk_registry_indexer.taxonomy import SCRIPT_SKILL_MAP


def get_skill_routing_rules(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[Tuple[str, str, str, str, Tuple[str, ...]], ...]:
    """Delega pigramente a nk_common.catalog.get_skill_routing_rules."""
    from _internal.nk_common.catalog import get_skill_routing_rules as _impl

    return _impl(workspace_root)

_DOM_TO_NATIVE: Dict[str, str] = {
    "DOM-00": "Orchestrator-Direct",
    "DOM-01": "Orchestrator-Direct",
    "DOM-02": "NK-Specifier-Agent",
    "DOM-03": "NK-Builder-Agent",
    "DOM-04": "NK-Security-DAST-Auditor",
    "DOM-05": "NK-Scribe-Agent",
    "DOM-06": "NK-RSI-Auditor",
}


def _load_special_shard_domain(
    indexer: Any, dom_id: str, query: str, t0: float
) -> Optional[Dict[str, Any]]:
    """Carica DOM-00 o DOM-06 dagli shard su disco quando assenti da domains."""
    if indexer is None:
        return None
    cands = (
        indexer.stage_dir / "nk_genome" / "shards" / f"{dom_id}.json",
        indexer.workspace_root / "nk_genome" / "shards" / f"{dom_id}.json",
        indexer.workspace_root / "genome" / "shards" / f"{dom_id}.json",
    )
    sdata: Optional[Dict[str, Any]] = None
    for cand in cands:
        if cand.is_file():
            try:
                parsed = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    sdata = parsed
                    break
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
    if sdata is None:
        return None
    if dom_id == "DOM-00":
        dom_name = str(sdata.get("name", "ROOT_BRIDGE_AND_HOOKS"))
        primary_sk = "NK-Orchestrator"
        scripts_list: List[str] = list(sdata.get("plugin_mirrors", []))
    else:
        dom_name = str(sdata.get("name", "TESTS_LOCK_CI_RELEASE"))
        primary_sk = "NK-Oracle-Evaluator"
        scripts_list = list(sdata.get("test_suites", []))
    return {
        "found": True,
        "match_type": "domain",
        "query": query,
        "domain_id": dom_id,
        "domain_name": dom_name,
        "primary_skill": primary_sk,
        "matched_skills": [primary_sk],
        "native_subagent": _DOM_TO_NATIVE.get(dom_id, "Orchestrator-Direct"),
        "skills": [primary_sk],
        "scripts": scripts_list,
        "result": sdata,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _lookup_domain(
    domains: Dict[str, Any], q_upper: str, query: str, t0: float, indexer: Any = None
) -> Optional[Dict[str, Any]]:
    """Step 1: Lookup diretto per ID o nome del dominio (inclusi DOM-00 e DOM-06)."""
    matched_dom_id: Optional[str] = None
    if q_upper in domains:
        matched_dom_id = domains[q_upper]["domain_id"]
    else:
        for dom_id, dom_meta in domains.items():
            if dom_meta.get("name", "").upper() == q_upper:
                matched_dom_id = dom_id
                break
    if matched_dom_id is None:
        if q_upper in ("DOM-00", "ROOT_BRIDGE_AND_HOOKS"):
            return _load_special_shard_domain(indexer, "DOM-00", query, t0)
        if q_upper in ("DOM-06", "TESTS_LOCK_CI_RELEASE"):
            return _load_special_shard_domain(indexer, "DOM-06", query, t0)
        return None
    dom = domains[matched_dom_id]
    return {
        "found": True,
        "match_type": "domain",
        "query": query,
        "domain_id": matched_dom_id,
        "domain_name": dom["name"],
        "primary_skill": dom["primary_skill"],
        "matched_skills": [dom["primary_skill"]],
        "native_subagent": _DOM_TO_NATIVE.get(matched_dom_id, "NK-Builder-Agent"),
        "skills": dom["skills"],
        "scripts": dom["scripts"],
        "result": dom,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _lookup_skill(
    indexer: Any, domains: Dict[str, Any], skills_index: Dict[str, Any],
    q_lower: str, query: str, t0: float,
) -> Optional[Dict[str, Any]]:
    """Step 2: Lookup diretto case-insensitive su una skill."""
    for sk_name, sk_meta in skills_index.items():
        if sk_name.lower() == q_lower:
            dom_id = sk_meta["domain_id"]
            dom = domains.get(dom_id, {})
            return {
                "found": True,
                "match_type": "skill",
                "query": query,
                "domain_id": dom_id,
                "domain_name": sk_meta["domain_name"],
                "primary_skill": sk_name,
                "matched_skills": [sk_name],
                "native_subagent": indexer._resolve_skill_native_subagent(sk_name, dom_id),
                "skills": dom.get("skills", [sk_name]),
                "scripts": dom.get("scripts", []),
                "result": sk_meta,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            }
    return None


def _resolve_skills_for_native_agent(
    indexer: Any, skills_index: Dict[str, Any], ag_name: str, dom_id: str
) -> List[str]:
    """Raccoglie le skill associate a un sub-agente nativo da skills_index."""
    matched: List[str] = []
    for sk_name, sk_meta in skills_index.items():
        if not isinstance(sk_meta, dict):
            continue
        sk_ag = sk_meta.get("native_subagent") or indexer._resolve_skill_native_subagent(
            sk_name, sk_meta.get("domain_id", dom_id)
        )
        if sk_ag == ag_name:
            matched.append(sk_name)
    return matched


def _lookup_native_agent(
    indexer: Any, domains: Dict[str, Any], skills_index: Dict[str, Any],
    native_agents_index: Dict[str, Any], q_lower: str, query: str, t0: float,
) -> Optional[Dict[str, Any]]:
    """Step 2b: Lookup diretto su Sub-Agente Nativo con risoluzione skill associate."""
    for ag_name, ag_meta in native_agents_index.items():
        if ag_name.lower() != q_lower:
            continue
        dom_id = ag_meta.get("domain_id", "DOM-03")
        dom = domains.get(dom_id, {})
        dom_primary = dom.get("primary_skill", "")
        matched = _resolve_skills_for_native_agent(indexer, skills_index, ag_name, dom_id)
        primary_sk = (dom_primary if dom_primary in matched else matched[0]) if matched else dom_primary
        matched_out = matched or [dom_primary]
        return {
            "found": True,
            "match_type": "native_agent",
            "query": query,
            "domain_id": dom_id,
            "domain_name": ag_meta.get("domain_name", dom.get("name", "")),
            "primary_skill": primary_sk,
            "matched_skills": matched_out,
            "native_subagent": ag_name,
            "skills": dom.get("skills", []),
            "scripts": dom.get("scripts", []),
            "result": ag_meta,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }
    return None


def _lookup_script(
    indexer: Any, domains: Dict[str, Any], scripts_index: Dict[str, Any],
    q_lower: str, query: str, t0: float,
) -> Optional[Dict[str, Any]]:
    """Step 3: Lookup diretto su Script o Schema con mapping skill/sub-agente."""
    sc_candidate = q_lower if q_lower.endswith(".py") else f"{q_lower}.py"
    for sc_name, sc_meta in scripts_index.items():
        sc_low = sc_name.lower()
        sc_base = sc_low.split("/")[-1]
        if sc_low in (q_lower, sc_candidate) or sc_base in (q_lower, sc_candidate):
            dom_id = sc_meta["domain_id"]
            dom = domains.get(dom_id, {})
            sc_key_base = sc_name.split("/")[-1]
            primary_sk = (
                SCRIPT_SKILL_MAP.get(sc_name)
                or SCRIPT_SKILL_MAP.get(sc_key_base)
                or dom.get("primary_skill", "")
            )
            return {
                "found": True,
                "match_type": "script",
                "query": query,
                "domain_id": dom_id,
                "domain_name": sc_meta["domain_name"],
                "primary_skill": primary_sk,
                "matched_skills": [primary_sk],
                "native_subagent": indexer._resolve_skill_native_subagent(primary_sk, dom_id),
                "skills": dom.get("skills", []),
                "scripts": [sc_name],
                "cli_flags": sc_meta.get("cli_flags", []),
                "result": sc_meta,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            }
    return None


def _lookup_internal_or_asset(
    indexer: Any, manifest: Dict[str, Any], domains: Dict[str, Any],
    q_lower: str, query: str, t0: float,
) -> Optional[Dict[str, Any]]:
    """Step 3b: Lookup O(1) su moduli _internal, schemi, test e asset."""
    return lookup_internal_or_asset_impl(indexer, manifest, domains, q_lower, query, t0)


def _lookup_direct_entity(
    indexer: Any, manifest: Dict[str, Any], q_upper: str, q_lower: str, query: str, t0: float
) -> Optional[Dict[str, Any]]:
    """Esegue in cascata i lookup diretti per dominio, skill, native_agent, script e asset."""
    domains = manifest.get("domains", {})
    skills_index = manifest.get("skills_index", {})
    hit = _lookup_domain(domains, q_upper, query, t0, indexer=indexer)
    if hit is not None:
        return hit
    hit = _lookup_skill(indexer, domains, skills_index, q_lower, query, t0)
    if hit is not None:
        return hit
    hit = _lookup_native_agent(
        indexer, domains, skills_index, manifest["native_agents_index"], q_lower, query, t0
    )
    if hit is not None:
        return hit
    hit = _lookup_script(indexer, domains, manifest.get("scripts_index", {}), q_lower, query, t0)
    if hit is not None:
        return hit
    return _lookup_internal_or_asset(indexer, manifest, domains, q_lower, query, t0)


def _build_fallback_result(domains: Dict[str, Any], query: str, t0: float) -> Dict[str, Any]:
    """Restituisce il payload di fallback predefinito verso DOM-01."""
    return {
        "found": False,
        "match_type": "fallback",
        "query": query,
        "domain_id": "DOM-01",
        "domain_name": "GOV_AND_ROUTING",
        "primary_skill": "NK-Orchestrator",
        "matched_skills": ["NK-Orchestrator"],
        "native_subagent": "Orchestrator-Direct",
        "skills": domains.get("DOM-01", {}).get("skills", []),
        "scripts": domains.get("DOM-01", {}).get("scripts", []),
        "result": {},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def lookup_impl(self, query: str) -> Dict[str, Any]:
    """Esegue una ricerca O(1) nel manifesto per dominio, skill, native_agent, script o intento."""
    t0 = time.perf_counter()
    manifest = self.load_manifest()
    if manifest is None:
        manifest = self.build_manifest()

    q_clean = (query or "").strip()
    q_upper, q_lower = q_clean.upper(), q_clean.lower()
    native_agents = manifest.get("native_agents_index")
    if not isinstance(native_agents, dict) or not native_agents:
        manifest["native_agents_index"] = self.scan_native_agents()

    hit = _lookup_direct_entity(self, manifest, q_upper, q_lower, query, t0)
    if hit is not None:
        return hit
    domains = manifest.get("domains", {})
    dispatch_table = manifest.get("intent_dispatch_table", {})
    if q_lower in dispatch_table:
        return _build_dispatch_intent_result(self, domains, dispatch_table[q_lower], query, t0)
    hit = _lookup_granular_skills(self, domains, q_lower, query, t0)
    if hit is not None:
        return hit
    hit = _lookup_dispatch_fallback(self, domains, dispatch_table, q_lower, query, t0)
    if hit is not None:
        return hit
    return _build_fallback_result(domains, query, t0)
