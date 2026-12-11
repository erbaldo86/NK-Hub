"""Sottopacchetto interno modulare di vibe_sprint_router: matching granulare skill e domini."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple, Union

_SKILL_ROUTING_RULES_CACHE: Any = None
_NON_DOM04_PRIMARY_SKILLS: FrozenSet[str] = frozenset({
    "NK-Orchestrator", "NK-System-Architect", "NK-Python-Async-Builder", "NK-Ideator", "NK-Delta-Architect",
})
_RSI_CONVERGENCE_AUDIT_RE = re.compile(
    r"\b(?:convergenz[ae]\s+rsi|rsi\s+convergence|audit\s+rsi|rsi\s+audit|cold\s+review\s+rsi|oracolo\s+rsi)\b",
    re.IGNORECASE,
)
_MatchTuple = Tuple[int, int, int, int, int, int, str, str, str, str, List[str]]
_DOM03_BUILDER_SKILLS: Set[str] = {"NK-Python-Async-Builder", "NK-Delta-Architect"}
_DOMAIN_AFFINITY_CUES: dict[str, Tuple[str, ...]] = {
    "DOM-01": ("governance", "routing", "bootstrap", "2pc", "commit", "handoff", "session", "swarm"),
    "DOM-02": ("progetta", "specifica", "architettura", "schema", "design", "ui", "ux", "backend", "api", "modello", "ideazione", "openapi"),
    "DOM-03": ("implementa", "sviluppa", "codice", "modifica", "refactoring", "build", "fix", "correggi", "forgia", "crea", "endpoint", "async"),
    "DOM-04": ("audit", "verifica", "controlla", "sicurezza", "sast", "dast", "oracle", "oracolo", "sbfl", "rca", "valuta", "convergenza", "cold review", "delta_k"),
    "DOM-05": ("documentazione", "changelog", "sincronizza", "memoria", "memory", "recall", "scribe", "patch_notes"),
}


def _cc() -> Any:
    from _internal.vibe_sprint_router import constants_core as mod

    return mod


def _pl() -> Any:
    from _internal.vibe_sprint_router import prompt_linter as mod

    return mod


def get_skill_routing_rules(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[Tuple[str, str, str, str, Tuple[str, ...]], ...]:
    """Delega pigramente a nk_common.catalog.get_skill_routing_rules."""
    from _internal.nk_common.catalog import get_skill_routing_rules as _impl

    return _impl(workspace_root)


def _get_skill_routing_rules() -> Any:
    """Carica pigramente SKILL_ROUTING_RULES al primo utilizzo effettivo."""
    global _SKILL_ROUTING_RULES_CACHE
    if _SKILL_ROUTING_RULES_CACHE is None:
        _SKILL_ROUTING_RULES_CACHE = get_skill_routing_rules()
    return _SKILL_ROUTING_RULES_CACHE


def __getattr__(name: str) -> Any:
    if name == "SKILL_ROUTING_RULES":
        return _get_skill_routing_rules()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _has_audit_forensic_intent(text_low: str) -> bool:
    """Rileva intento di audit architetturale, forense, incongruenze o controllo TAS senza scritture."""
    cc = _cc()
    if not text_low or not cc._AUDIT_FORENSIC_WORD_RE.search(text_low):
        return False
    if cc.has_agent_manifest_cue(text_low) or any(
        k in text_low
        for k in ("copertura bandi", "quanti bandi", "ricerca competitor", "scamper", "ste100", "asd-ste100", "skill.md", "skill_golden_eval_set")
    ):
        return False
    return not _pl()._has_imperative_write_keyword(text_low)


def _is_write_override_active(text_low: str) -> bool:
    """Verifica se esiste un intento imperativo di scrittura reale non sovrascritto da audit."""
    return bool(text_low) and _pl()._has_imperative_write_keyword(text_low) and not _has_audit_forensic_intent(text_low)


def _resolve_write_flag(text_low: str, has_write: Optional[bool]) -> bool:
    """Risolve il flag opzionale di scrittura senza introdurre diramazioni nei caller."""
    return _is_write_override_active(text_low) if has_write is None else bool(has_write)


def _check_word_occurrence(
    kw_low: str, text_low: str, pos: int, min_sub_len: int, kw_is_nominal: bool,
) -> Tuple[bool, int]:
    """Verifica i confini lessicali di kw_low alla posizione pos restituendo (matched, word_end)."""
    n, klen = len(text_low), len(kw_low)
    ws = pos
    while ws > 0 and (text_low[ws - 1].isalnum() or text_low[ws - 1] == "_"):
        ws -= 1
    we = pos + klen
    while we < n and (text_low[we].isalnum() or text_low[we] == "_"):
        we += 1
    word = text_low[ws:we]
    if word == kw_low:
        return True, we
    if klen >= min_sub_len and "_" not in word and (kw_is_nominal or not word.endswith(_cc()._NOMINALIZATION_SUFFIXES)):
        return True, we
    return False, we


def _scan_token_boundary_matches(kw_low: str, text_low: str, min_sub_len: int) -> bool:
    cc = _cc()
    kw_is_nominal = kw_low.endswith(cc._NOMINALIZATION_SUFFIXES)
    start, checks, is_large = 0, 0, len(text_low) > cc._LARGE_PROMPT_THRESHOLD
    while True:
        pos = text_low.find(kw_low, start)
        if pos == -1:
            return False
        ok, we = _check_word_occurrence(kw_low, text_low, pos, min_sub_len, kw_is_nominal)
        if ok:
            return True
        start = we if we > pos else pos + 1
        checks += 1
        if is_large and checks >= 32:
            tail_pos = text_low.rfind(kw_low)
            return tail_pos > pos and _check_word_occurrence(kw_low, text_low, tail_pos, min_sub_len, kw_is_nominal)[0]


def _token_matches_keyword(
    kw: str, text_low: str, tokens: Optional[Set[str]] = None, min_sub_len: int = 4,
) -> bool:
    """Verifica il matching tra keyword e testo in C-speed senza scansioni quadratiche su token."""
    kw_low = kw.lower()
    if kw_low not in text_low:
        return False
    if " " in kw_low or "." in kw_low or "/" in kw_low or "-" in kw_low:
        return True
    if not all(c.isalnum() or c == "_" for c in kw_low):
        return bool(tokens and kw_low in tokens)
    if tokens is not None and len(tokens) <= 128 and kw_low in tokens:
        return True
    return _scan_token_boundary_matches(kw_low, text_low, min_sub_len)


def _compute_domain_affinity(dom_id: str, text_low: str) -> int:
    """Calcola l'affinita lessicale di dominio per risolvere pareggi tra skill."""
    affinity = 0
    for cue in _DOMAIN_AFFINITY_CUES.get(dom_id, ()):
        if _token_matches_keyword(cue, text_low, None, min_sub_len=(999 if len(cue) <= 5 else 6)):
            affinity += 1
    return affinity


def _is_exact_kw_match(kw: str, text_low: str) -> bool:
    """Verifica se una keyword ha avuto corrispondenza esatta o multi-parola nel testo."""
    kw_low = kw.lower()
    if " " in kw_low or "." in kw_low or "/" in kw_low or "-" in kw_low:
        return True
    return _token_matches_keyword(kw_low, text_low, None, min_sub_len=999)


def _compute_kw_points(sk_name: str, kw_low: str, write_active: bool) -> int:
    """Calcola il peso simmetrico di una keyword per skill, dominio e intento di scrittura."""
    cc = _cc()
    if sk_name in ("NK-Agent-Instruction-Forge", "NK-Python-Async-Builder") and kw_low in cc._FORGE_OVERRIDE_KEYWORDS:
        return 3 if write_active else 1
    if kw_low in cc._DOM04_HIGH_PRIORITY_KWS:
        return 3
    if sk_name in _DOM03_BUILDER_SKILLS and write_active and kw_low in cc._DOM03_HIGH_PRIORITY_KWS:
        return 3
    return 2 if (len(kw_low) >= 10 or " " in kw_low) else 1


def _score_skill_rule(
    sk_name: str, kws: Sequence[str], text_low: str, has_write: Optional[bool] = None,
) -> Tuple[int, int, int, int, List[str]]:
    """Calcola punteggio e match keyword per una singola skill senza annidamenti elevati."""
    write_active = _resolve_write_flag(text_low, has_write)
    hits: List[str] = []
    score = multi_hits = exact_hits = max_kw_len = 0
    for kw in sorted(kws, key=len, reverse=True):
        if not _token_matches_keyword(kw, text_low, None, min_sub_len=(999 if len(kw) <= 5 else 6)):
            continue
        kw_low = kw.lower()
        subsumed = any(kw_low in prev.lower() and kw_low != prev.lower() for prev in hits)
        hits.append(kw)
        if subsumed:
            continue
        if " " in kw_low:
            multi_hits += 1
        if _is_exact_kw_match(kw_low, text_low):
            exact_hits += 1
        max_kw_len = max(max_kw_len, len(kw_low))
        score += _compute_kw_points(sk_name, kw_low, write_active)
    return score, multi_hits, exact_hits, max_kw_len, hits


def _apply_dom03_fullstack_aggregation(raw_matches: List[_MatchTuple], text_low: str) -> List[_MatchTuple]:
    """Aggrega i punteggi DOM-03 quando task full-stack di scrittura toccano backend e frontend."""
    if not _is_write_override_active(text_low):
        return raw_matches
    builder_idxs = [i for i, row in enumerate(raw_matches) if row[6] in _DOM03_BUILDER_SKILLS and row[0] > 0]
    if len(builder_idxs) < 2:
        return raw_matches
    dom03_sum = sum(raw_matches[i][0] for i in builder_idxs)
    best_i = max(builder_idxs, key=lambda i: raw_matches[i][:6])
    updated = list(raw_matches)
    updated[best_i] = (dom03_sum,) + updated[best_i][1:]
    return updated


def _match_granular_skills(text_low: str) -> List[Tuple[str, str, str, str, List[str]]]:
    """Valuta le regole granulari di skill restituendo le corrispondenze ordinate per punteggio."""
    write_active = _is_write_override_active(text_low)
    matches: List[_MatchTuple] = []
    for idx, (sk_name, dom_id, dom_name, subagent, kws) in enumerate(_get_skill_routing_rules()):
        score, multi_hits, exact_hits, max_kw_len, hits = _score_skill_rule(sk_name, kws, text_low, has_write=write_active)
        if hits:
            dom_affinity = _compute_domain_affinity(dom_id, text_low)
            matches.append((score, multi_hits, exact_hits, dom_affinity, max_kw_len, -idx, sk_name, dom_id, dom_name, subagent, hits))
    matches = _apply_dom03_fullstack_aggregation(matches, text_low)
    matches.sort(reverse=True)
    return [(sk_name, dom_id, dom_name, subagent, hits) for _, _, _, _, _, _, sk_name, dom_id, dom_name, subagent, hits in matches]


def _resolve_forge_subagent(matched_skill: Optional[str], text_low: str) -> Optional[str]:
    """Subordina l'instradamento Builder per keyword Forge alla presenza di intento di scrittura."""
    cc = _cc()
    write_active = _is_write_override_active(text_low)
    if matched_skill == "NK-Agent-Instruction-Forge":
        return "NK-Builder-Agent" if (not text_low or write_active) else "NK-RSI-Auditor"
    if write_active and (cc.has_agent_manifest_cue(text_low) or any(fk in text_low for fk in cc._FORGE_OVERRIDE_KEYWORDS)):
        return "NK-Builder-Agent"
    return None


def _should_hijack_rsi_auditor(domain_id: str, matched_skill: Optional[str], text_low: str) -> bool:
    """Valuta se un prompt con keyword RSI puo instradare a NK-RSI-Auditor senza hijack DOM-01..03."""
    if not text_low:
        return False
    if domain_id != "DOM-04" and matched_skill in _NON_DOM04_PRIMARY_SKILLS:
        return bool(_RSI_CONVERGENCE_AUDIT_RE.search(text_low))
    return True


def _resolve_native_subagent(domain_id: str, matched_skill: Optional[str] = None, text: str = "") -> str:
    """Risolve il Sub-Agente Nativo instradando query RSI, Architettura ed Orchestrator."""
    cc = _cc()
    text_low = (text or "").strip().lower()
    if (forge_sub := _resolve_forge_subagent(matched_skill, text_low)) is not None:
        return forge_sub
    if matched_skill == "NK-Orchestrator":
        return "Orchestrator-Direct"
    if matched_skill and matched_skill in cc._RSI_AUDITOR_SKILLS:
        return "NK-RSI-Auditor"
    if _should_hijack_rsi_auditor(domain_id, matched_skill, text_low):
        for kw in cc._RSI_AUDITOR_KEYWORDS:
            if (" " in kw and kw in text_low) or (" " not in kw and _token_matches_keyword(kw, text_low, None, min_sub_len=999)):
                return "NK-RSI-Auditor"
    return cc.DOMAIN_TO_NATIVE_SUBAGENT.get(domain_id, "NK-Builder-Agent")


def build_shortcut_domain_match(
    raw_norm: str, dash_map: Tuple[Tuple[str, str, str, str, bool], ...],
    multi_space_re: Any, punct_norm_re: Any, short_confirmations: Any, parse_dashboard_fn: Any,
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
                "domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL", "primary_skill": "NK-Python-Async-Builder",
                "matched_skills": ["NK-Python-Async-Builder"], "native_subagent": "NK-Builder-Agent", "matched_triggers": [],
            }
    return None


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
                "native_subagent": "NK-RSI-Auditor", "matched_triggers": [sc_name, "audit_forensic"],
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
                "NK-Security-Auditor", "DOM-04", "AUDIT_DAST_AND_RCA", "NK-RSI-Auditor", ["audit_forensic"],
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


def _match_domain_keywords_or_dispatch(
    clean_text: str, domains: Dict[str, Any], dispatch_table: Dict[str, Any]
) -> Dict[str, Any] | None:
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
    return None


def resolve_domain_from_manifest_impl(self: Any, prompt: str) -> Dict[str, Any]:
    """Risolve in O(1) il dominio funzionale DOM-01..DOM-05 e le skill interrogando il manifesto SSOT."""
    cc = _cc()
    raw_norm = cc._normalize_input_text(prompt).strip()
    if (shortcut := build_shortcut_domain_match(
        raw_norm, cc.DASHBOARD_NODE_MAP, cc._MULTI_SPACE_RE, cc._PUNCT_NORM_RE, cc._SHORT_CONFIRMATIONS, cc._parse_dashboard_selector
    )) is not None:
        return shortcut
    text_lower = cc._extract_primary_stt_clause(raw_norm).lower()
    scan_lower = f"{text_lower[:12288]} {text_lower[-4096:]}" if len(text_lower) > cc._LARGE_PROMPT_THRESHOLD else text_lower
    is_audit_forensic = _has_audit_forensic_intent(scan_lower)
    manifest = self._load_registry_manifest()
    domains = manifest.get("domains", {})
    skills_index = manifest.get("skills_index", {})
    scripts_index = manifest.get("scripts_index", {})
    if (hit := _match_explicit_domain_or_skill(domains, skills_index, scan_lower)) is not None:
        return hit
    clean_text = cc._sanitize_tetralogia_filenames(scan_lower)
    if (hit := _match_granular_and_scripts(clean_text, scan_lower, is_audit_forensic, domains, scripts_index)) is not None:
        return hit
    if is_audit_forensic:
        return {
            "domain_id": "DOM-04", "domain_name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor",
            "matched_skills": ["NK-Security-Auditor"], "native_subagent": "NK-RSI-Auditor", "matched_triggers": ["audit_forensic"],
        }
    if (hit := _match_domain_keywords_or_dispatch(clean_text, domains, manifest.get("intent_dispatch_table", {}))) is not None:
        return hit
    if any(_pl()._matches_kw_boundary(kw, clean_text) for kw in self.DISCOVERY_KEYWORDS):
        return {
            "domain_id": "DOM-02", "domain_name": "IDEATION_AND_ARCH", "primary_skill": "NK-System-Architect",
            "matched_skills": ["NK-System-Architect"], "native_subagent": "NK-Specifier-Agent", "matched_triggers": [],
        }
    return {
        "domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL", "primary_skill": "NK-Python-Async-Builder",
        "matched_skills": ["NK-Python-Async-Builder"],
        "native_subagent": _resolve_native_subagent("DOM-03", matched_skill="NK-Python-Async-Builder", text=clean_text),
        "matched_triggers": [],
    }
