"""Helper granulari e fallback per lookup O(1) di nk_registry_indexer."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.catalog import get_skill_routing_rules
from _internal.nk_registry_indexer.taxonomy import (
    DOMAIN_TAXONOMY,
    SKILL_PRIMARY_SCRIPTS,
)

_TETRALOGY_SANITIZE: Tuple[str, ...] = (
    "implementation_plan.md",
    "concept_map.md",
    "structural_tree.md",
    "repo_map.md",
)
_MODE_A_CUES: Tuple[str, ...] = (
    "allinea 1:1",
    "turno 4",
    "cold review",
    "6 gate",
    "oracolo",
    "multi-file",
    "sast",
    "e2e",
)


def _build_dispatch_intent_result(
    indexer: Any, domains: Dict[str, Any], entry: Dict[str, Any], query: str, t0: float
) -> Dict[str, Any]:
    """Costruisce la risposta di dispatch risolvendo sub-agente nativo e script skill."""
    dom_id = entry["domain_id"]
    dom = domains.get(dom_id, {})
    primary_sk = entry["primary_agent"]
    resolved_scripts = (
        entry.get("scripts")
        or list(SKILL_PRIMARY_SCRIPTS.get(primary_sk, ()))
        or dom.get("scripts", DOMAIN_TAXONOMY.get(dom_id, {}).get("scripts", []))
    )
    scripts_list = list(resolved_scripts)
    return {
        "found": True,
        "match_type": "intent",
        "query": query,
        "domain_id": dom_id,
        "domain_name": entry["domain_name"],
        "primary_skill": primary_sk,
        "matched_skills": [primary_sk],
        "native_subagent": indexer._resolve_skill_native_subagent(primary_sk, dom_id),
        "recommended_mode": entry.get("recommended_mode", "mode_c"),
        "skills": dom.get("skills", []),
        "scripts": scripts_list,
        "result": {**entry, "scripts": scripts_list},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _count_rule_keyword_hits(
    kws: Tuple[str, ...], q_lower: str, tokens_raw: Set[str]
) -> int:
    """Conta quante keyword della regola granulare corrispondono a q_lower."""
    hit_count = 0
    for kw in kws:
        if " " in kw or "." in kw or "/" in kw or "-" in kw:
            if kw in q_lower:
                hit_count += 1
        elif kw in tokens_raw or (len(kw) >= 5 and kw in q_lower):
            hit_count += 1
    return hit_count


def _infer_granular_mode(primary_sk: str, q_lower: str) -> str:
    """Determina la modalita operativa raccomandata per i match granulari."""
    if primary_sk == "NK-Ideator" or (
        any(dk in q_lower for dk in ("read-only", "readonly", "stato dell'arte"))
        and not any(wk in q_lower for wk in (".staging", "refactoring", "implementa"))
    ):
        return "mode_d"
    if any(ak in q_lower for ak in _MODE_A_CUES):
        return "mode_a"
    if any(bk in q_lower for bk in ("sbfl", "ochiai", "causa radice", "rca")):
        return "mode_b"
    return "mode_c"


def _lookup_granular_skills(
    indexer: Any, domains: Dict[str, Any], q_lower: str, query: str, t0: float
) -> Optional[Dict[str, Any]]:
    """Step 4b: Regole granulari multi-skill per prompt testuali liberi o ibridi."""
    tokens_raw = set(re.findall(r"[a-z0-9_]+", q_lower))
    skill_matches: List[Tuple[int, int, str, str, str, str]] = []
    for idx, (sk_name, dom_id, dom_name, subagent, kws) in enumerate(
        get_skill_routing_rules(indexer.workspace_root)
    ):
        hit_count = _count_rule_keyword_hits(kws, q_lower, tokens_raw)
        if hit_count > 0:
            skill_matches.append((hit_count, -idx, sk_name, dom_id, dom_name, subagent))

    if not skill_matches:
        return None
    skill_matches.sort(reverse=True)
    _, _, primary_sk, dom_id, dom_name, subagent = skill_matches[0]
    matched_skills = [m[2] for m in skill_matches]
    dom = domains.get(dom_id, {})
    rec_mode = _infer_granular_mode(primary_sk, q_lower)
    return {
        "found": True,
        "match_type": "intent",
        "query": query,
        "domain_id": dom_id,
        "domain_name": dom_name,
        "primary_skill": primary_sk,
        "matched_skills": matched_skills,
        "native_subagent": subagent,
        "recommended_mode": rec_mode,
        "skills": dom.get("skills", matched_skills),
        "scripts": dom.get("scripts", []),
        "result": {
            "domain_id": dom_id,
            "domain_name": dom_name,
            "primary_agent": primary_sk,
            "matched_skills": matched_skills,
            "recommended_mode": rec_mode,
        },
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _lookup_dispatch_fallback(
    indexer: Any, domains: Dict[str, Any],
    dispatch_table: Dict[str, Dict[str, Any]], q_lower: str, query: str, t0: float,
) -> Optional[Dict[str, Any]]:
    """Step 4c: Fallback su intent_dispatch_table con sanitizzazione nomi file Pentad."""
    clean_q = q_lower
    for fname in _TETRALOGY_SANITIZE:
        clean_q = clean_q.replace(fname, " ")
    tokens = set(re.findall(r"[a-z0-9_]+", clean_q))
    best_kw = ""
    best_entry: Optional[Dict[str, Any]] = None
    for kw, entry in dispatch_table.items():
        if (kw in tokens or (len(kw) >= 4 and kw in clean_q)) and len(kw) > len(best_kw):
            best_kw = kw
            best_entry = entry
    if best_entry is None:
        return None
    return _build_dispatch_intent_result(indexer, domains, best_entry, query, t0)
