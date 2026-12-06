"""Matcher O(1) per domini, skill granulari e subagent nativi da manifesto SSOT."""

from __future__ import annotations

import json
from typing import Any, Dict

from _internal.vibe_sprint_router.constants_core import (
    _DEFAULT_WORKSPACE_ROOT,
    _LARGE_PROMPT_THRESHOLD,
    _ROUTER_MANIFEST_CACHE,
    _matches_kw_boundary,
    _normalize_input_text,
    _sanitize_tetralogia_filenames,
)
from _internal.vibe_sprint_router.constants_stt import (
    DASHBOARD_NODE_MAP,
    _MULTI_SPACE_RE,
    _PUNCT_NORM_RE,
    _SHORT_CONFIRMATIONS,
    _extract_primary_stt_clause,
    _parse_dashboard_selector,
)
from _internal.vibe_sprint_router.domain_matcher_helpers import (
    _rehydrate_router_manifest_shards,
    _resolve_shard_file_path,  # noqa: F401
    build_shortcut_domain_match,
)
from _internal.vibe_sprint_router.routing_helpers import (
    _has_audit_forensic_intent,
    _match_granular_skills,
    _resolve_native_subagent,
    _token_matches_keyword,
)


def load_registry_manifest_impl(self) -> Dict[str, Any]:
    """Carica nk_registry_manifest.json da staging o root con cache statica O(1) e shard."""
    candidates = (
        self.staging_dir / "nk_genome" / "nk_registry_manifest.json",
        self.workspace_root / "nk_genome" / "nk_registry_manifest.json",
        _DEFAULT_WORKSPACE_ROOT / ".staging" / "nk_genome" / "nk_registry_manifest.json",
        _DEFAULT_WORKSPACE_ROOT / "nk_genome" / "nk_registry_manifest.json",
    )
    for cand in candidates:
        if cand.exists() and cand.is_file():
            try:
                st = cand.stat()
                key = str(cand)
                cached = _ROUTER_MANIFEST_CACHE.get(key)
                if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                    return cached[2]
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    if "shards" in data:
                        data = _rehydrate_router_manifest_shards(cand, data)
                    _ROUTER_MANIFEST_CACHE[key] = (st.st_mtime_ns, st.st_size, data)
                    return data
            except Exception:
                pass
    return {}


def _match_explicit_domain_or_skill(
    domains: Dict[str, Any], skills_index: Dict[str, Any], scan_lower: str
) -> Dict[str, Any] | None:
    for dom_id, dom_meta in domains.items():
        dom_name_low = dom_meta.get("name", "").lower()
        if dom_id.lower() in scan_lower or (dom_name_low and dom_name_low in scan_lower):
            primary_sk = dom_meta.get("primary_skill", "NK-Orchestrator")
            return {
                "domain_id": dom_id, "domain_name": dom_meta.get("name", ""),
                "primary_skill": primary_sk, "matched_skills": [primary_sk],
                "native_subagent": _resolve_native_subagent(dom_id, matched_skill=primary_sk, text=scan_lower),
                "matched_triggers": [dom_id],
            }
    for sk_name, sk_meta in skills_index.items():
        if sk_name.lower() in scan_lower:
            dom_id = sk_meta.get("domain_id", "DOM-01")
            return {
                "domain_id": dom_id, "domain_name": sk_meta.get("domain_name", "GOV_AND_ROUTING"),
                "primary_skill": sk_name, "matched_skills": [sk_name],
                "native_subagent": _resolve_native_subagent(dom_id, matched_skill=sk_name, text=scan_lower),
                "matched_triggers": [sk_name],
            }
    return None


def _match_scripts_index(
    scan_lower: str, is_audit_forensic: bool, domains: Dict[str, Any], scripts_index: Dict[str, Any],
) -> Dict[str, Any] | None:
    for sc_name, sc_meta in scripts_index.items():
        if sc_name.lower() not in scan_lower:
            continue
        dom_id = sc_meta.get("domain_id", "DOM-03")
        if is_audit_forensic and dom_id == "DOM-03":
            return {
                "domain_id": "DOM-04", "domain_name": "AUDIT_DAST_AND_RCA",
                "primary_skill": "NK-Security-Auditor", "matched_skills": ["NK-Security-Auditor"],
                "native_subagent": "NK-Security-DAST-Auditor", "matched_triggers": [sc_name, "audit_forensic"],
            }
        primary_sk = domains.get(dom_id, {}).get("primary_skill", "NK-Python-Async-Builder")
        return {
            "domain_id": dom_id, "domain_name": sc_meta.get("domain_name", "BUILD_AND_HEAL"),
            "primary_skill": primary_sk, "matched_skills": [primary_sk],
            "native_subagent": _resolve_native_subagent(dom_id, matched_skill=primary_sk, text=scan_lower),
            "matched_triggers": [sc_name],
        }
    return None


def _match_granular_and_scripts(
    clean_text: str, scan_lower: str, is_audit_forensic: bool,
    domains: Dict[str, Any], scripts_index: Dict[str, Any],
) -> Dict[str, Any] | None:
    skill_matches = _match_granular_skills(clean_text)
    if skill_matches:
        chosen_match = skill_matches[0]
        if is_audit_forensic and chosen_match[1] == "DOM-03":
            non_builder = [m for m in skill_matches if m[1] in ("DOM-04", "DOM-01")]
            chosen_match = non_builder[0] if non_builder else (
                "NK-Security-Auditor", "DOM-04", "AUDIT_DAST_AND_RCA", "NK-Security-DAST-Auditor", ["audit_forensic"],
            )
        primary_sk, dom_id, dom_name, subagent, triggers = chosen_match
        matched_skills = [primary_sk] + [m[0] for m in skill_matches if m[0] != primary_sk]
        all_triggers = list(dict.fromkeys([*triggers, *(t for m in skill_matches for t in m[4])]))
        return {
            "domain_id": dom_id, "domain_name": dom_name, "primary_skill": primary_sk,
            "matched_skills": matched_skills, "native_subagent": subagent,
            "matched_triggers": all_triggers or triggers,
        }
    return _match_scripts_index(scan_lower, is_audit_forensic, domains, scripts_index)


def resolve_domain_from_manifest_impl(self, prompt: str) -> Dict[str, Any]:
    """Risolve in O(1) il dominio funzionale DOM-01..DOM-05 e le skill interrogando il manifesto SSOT."""
    raw_norm = _normalize_input_text(prompt).strip()
    if (shortcut := build_shortcut_domain_match(
        raw_norm, DASHBOARD_NODE_MAP, _MULTI_SPACE_RE, _PUNCT_NORM_RE, _SHORT_CONFIRMATIONS, _parse_dashboard_selector
    )) is not None:
        return shortcut

    text_lower = _extract_primary_stt_clause(raw_norm).lower()
    scan_lower = f"{text_lower[:12288]} {text_lower[-4096:]}" if len(text_lower) > _LARGE_PROMPT_THRESHOLD else text_lower
    is_audit_forensic = _has_audit_forensic_intent(scan_lower)
    manifest = self._load_registry_manifest()
    domains = manifest.get("domains", {})
    skills_index = manifest.get("skills_index", {})
    scripts_index = manifest.get("scripts_index", {})
    dispatch_table = manifest.get("intent_dispatch_table", {})

    if (hit := _match_explicit_domain_or_skill(domains, skills_index, scan_lower)) is not None:
        return hit
    clean_text = _sanitize_tetralogia_filenames(scan_lower)
    if (hit := _match_granular_and_scripts(clean_text, scan_lower, is_audit_forensic, domains, scripts_index)) is not None:
        return hit
    if is_audit_forensic:
        return {
            "domain_id": "DOM-04", "domain_name": "AUDIT_DAST_AND_RCA",
            "primary_skill": "NK-Security-Auditor", "matched_skills": ["NK-Security-Auditor"],
            "native_subagent": "NK-Security-DAST-Auditor", "matched_triggers": ["audit_forensic"],
        }

    best_dom_id, best_score, best_triggers = "", 0, []
    for dom_id, dom_meta in domains.items():
        hits = [kw for kw in dom_meta.get("keywords", []) if _token_matches_keyword(kw, clean_text, None, min_sub_len=4)]
        if len(hits) > best_score:
            best_score, best_dom_id, best_triggers = len(hits), dom_id, hits
    if best_dom_id and best_score > 0:
        dom_meta = domains[best_dom_id]
        primary_sk = dom_meta.get("primary_skill", "NK-Orchestrator")
        return {
            "domain_id": best_dom_id, "domain_name": dom_meta.get("name", ""),
            "primary_skill": primary_sk, "matched_skills": [primary_sk],
            "native_subagent": _resolve_native_subagent(best_dom_id, matched_skill=primary_sk, text=clean_text),
            "matched_triggers": best_triggers,
        }

    for kw, entry in dispatch_table.items():
        if _token_matches_keyword(kw, clean_text, None, min_sub_len=4):
            dom_id = entry.get("domain_id", "DOM-03")
            primary_sk = entry.get("primary_agent", "NK-Python-Async-Builder")
            return {
                "domain_id": dom_id, "domain_name": entry.get("domain_name", "BUILD_AND_HEAL"),
                "primary_skill": primary_sk, "matched_skills": [primary_sk],
                "native_subagent": _resolve_native_subagent(dom_id, matched_skill=primary_sk, text=clean_text),
                "matched_triggers": [kw],
            }

    if any(_matches_kw_boundary(kw, clean_text) for kw in self.DISCOVERY_KEYWORDS):
        return {
            "domain_id": "DOM-02", "domain_name": "IDEATION_AND_ARCH", "primary_skill": "NK-Ideator",
            "matched_skills": ["NK-Ideator"], "native_subagent": "NK-Arch-Specifier", "matched_triggers": [],
        }
    return {
        "domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL", "primary_skill": "NK-Python-Async-Builder",
        "matched_skills": ["NK-Python-Async-Builder"],
        "native_subagent": _resolve_native_subagent("DOM-03", matched_skill="NK-Python-Async-Builder", text=clean_text),
        "matched_triggers": [],
    }
