# -*- coding: utf-8 -*-
"""Keyword firewall, camelCase technical allowlist e regex splitting per vibe_sprint_router."""

from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, Set, Tuple

HANDOFF_V2_START_PASSIVE: str = "[NK-ANCHOR:START:HANDOFF_V2:PASSIVE_STANDBY]"
HANDOFF_V2_END_PASSIVE: str = "[NK-ANCHOR:END:HANDOFF_V2:PASSIVE_STANDBY]"
HANDOFF_V2_START_ACTIVE: str = "[NK-ANCHOR:START:HANDOFF_V2:ACTIVE_CONTINUATION]"
HANDOFF_V2_END_ACTIVE: str = "[NK-ANCHOR:END:HANDOFF_V2:ACTIVE_CONTINUATION]"
T12_START: str = "[NK-ANCHOR:START:PASSIVE_STATE_HANDOFF]"
T12_END: str = "[NK-ANCHOR:END:PASSIVE_STATE_HANDOFF]"

_LAZY_FIREWALL_REGEXES: FrozenSet[str] = frozenset((
    "_AGENT_DIRECTIVE_CUE_RE",
    "_OUTBOUND_CODE_EXCLUSION_RE",
    "_OUTBOUND_HANDOFF_RE",
))


def __getattr__(name: str) -> Any:
    if name in _LAZY_FIREWALL_REGEXES:
        from _internal.nk_common import epistemic_firewall_rules as _efr

        val = getattr(_efr, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_DOM04_TECHNICAL_AUDIT_KEYWORDS: Tuple[str, ...] = (
    "audit", "tas", "sast", "dast", "rca", "sbfl", "ochiai",
    "red team", "red-team", "refactoring", "incongruenze", "incongruenza",
    "valuta", "valutazione", "verifica", "controllo", "controlla",
    "debug", "bug", "errori", "test", "pytest", "coverage",
    "copertura", "oracolo", "oracle", "stress", "sandbox", "smoke",
    "sicurezza", "security", "bandit", "ruff", "mypy", "regressione", "fallback",
)
_INTRINSIC_BOOST_KEYWORDS: Tuple[str, ...] = (
    "compless", "multilivello", "multi-livello", "strategia", "valutazion",
    "confronta", "audit", "analisi", "ricerca", "benchmark", "ottimizza",
    "refactoring", "refactor", "architettura", "rsi", "swarm", "profond",
    "rigoros", "incongruenz",
)
_INTRINSIC_PLAN_KEYWORDS: Tuple[str, ...] = (
    "implementa", "crea", "sviluppa", "costruisci", "modifica", "sistema",
    "risolvi", "refactoring", "refactor", "piano", "implementation plan",
    "progetta", "ottimizza", "aggiorna", "aggiungi", "scrivi", "suite di test",
)
_TRUNCATED_STEM_KWS: FrozenSet[str] = frozenset((
    "compless", "valutazion", "profond", "rigoros", "incongruenz",
))
_KW_BOUNDARY_RE_CACHE: Dict[str, re.Pattern[str]] = {}
_TECH_CAMEL_ALLOWLIST: Set[str] = {
    "iphone", "ipad", "macos", "ebay", "jquery", "fastapi", "graphql", "devtools",
    "github", "gitlab", "javascript", "typescript", "postgresql", "sqlite",
    "pytorch", "openai", "deepmind", "powershell", "devops", "youtube",
    "macbook", "nextjs", "tailwindcss",
    "toolname", "filepath", "conversationid", "commandline", "projectroot",
    "systemmessage", "sessionid", "workspacepath", "transcriptpath",
    "camelcase", "fastguard", "hookeventname", "targetfile",
    "openapi", "readonly", "usestate", "useeffect", "usememo",
    "usecallback", "useref", "usecontext",
}
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:(?<!\bes)(?<!\becc)(?<!\bcfr)(?<!\bca)(?<!\bpag)(?<!\bart)(?<!\bfig)(?<!\bv\d)(?<!\be\.g)(?<!\bi\.e)\.(?=\s|$)|[;\n]+)(?:\s*\b(?:inoltre|poi)\b\s*,?)?"
    r"|(?:,\s*|\s+\b(?:e|ed|ma)\s+|\s+)\b(?:inoltre|poi)\b\s*,?",
    re.IGNORECASE,
)
_AP10_PASSIVE_SLASH_RE = re.compile(
    r"(?:puoi\s+(?:utilizzare|usare|attivare|lanciare|digitare|invocare|eseguire)(?:\s+anche)?(?:\s+il\s+comando)?"
    r"|digita(?:\s+manualmente)?(?:\s+il\s+comando)?"
    r"|basta\s+(?:digitare|usare|lanciare|invocare|eseguire)(?:\s+il\s+comando)?"
    r"|esegui\s+manualmente(?:\s+il\s+comando)?"
    r"|usa(?:\s+manualmente)?(?:\s+il\s+comando)?"
    r"|consigli[oa]\s+di\s+(?:utilizzare|usare|attivare|digitare|invocare|eseguire)"
    r"|ti\s+suggerisco\s+di\s+(?:utilizzare|usare|digitare|invocare))\s+[^\n]{0,60}/(?:goal|boost|plan|implementation)\b"
    r"|(?:in un unico passaggio|senza fermarti mai|non usare subagent)",
    re.IGNORECASE,
)
_AP10_PROHIBITION_CONTEXT_RE = re.compile(
    r"\b(?:vieta(?:to|ndo|re)?|proibit[oa]|nessun\s+agente|non\s+deve|non\s+(?:chiedere|suggerire|consigliare)|mai\s+(?:chiedere|suggerire)|senza\s+chiedere|ap-10)\b",
    re.IGNORECASE,
)
_STATE_HANDOFF_MARKERS: Tuple[str, ...] = (
    "[handoff stato sessione nk-hub]", "[passive state handoff / standby mode]",
    "template 12: passive_session_state_handoff", "[nk-anchor:start:passive_state_handoff]",
    "[nk-anchor:start:state_handoff", HANDOFF_V2_START_PASSIVE.lower(),
)
_PROHIBITION_LINE_RE = re.compile(
    r"\b(?:vieta(?:to|ndo|re)?|divieto|proibit[oa]|non\s+(?:attivare|invocare|generare|eseguire|proporre|avviare|modificare|devi|impone)|mai\s+(?:attivare|invocare)|nessun[oa]?\s+(?:pista|task|opzione))\b",
    re.IGNORECASE,
)
_AP12_IMPERATIVE_LEAK_RE = re.compile(
    r"\b(?:INTRINSIC_GOAL|INTRINSIC_PLAN|INTRINSIC_BOOST|invoke_subagent|define_subagent|ask_question)\b|(?:^|\n)\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*",
    re.IGNORECASE,
)
_AP13_COGNITIVE_TUNNELING_RE = re.compile(
    r"\b(?:Pista\s+(?:1[A-Z]?|2[A-Z]?|[A-C])\b|Opzione\s+[A-C]\s+da\s+accettare|Seleziona\s+quale\s+(?:task|pista|opzione)\s+avviare|Scegli\s+(?:quale\s+)?(?:pista|task|opzione)|Task\s+[1-9]\s*:)",
    re.IGNORECASE,
)
_SHA256_HEX64_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
_BRIEF_HEADER_PHASE_RE = re.compile(
    r"(?im)^\s*#{1,4}\s*(?:(?:FASE|PHASE|MACRO[- ]?FASE)\s*\d+|LIVELLO\s*[0-9]\d*)\b"
)
_HANDOFF_MUTATING_ORDER_RE = re.compile(
    r"(?:\b(?:cancella(?:re)?|elimina(?:re)?|rimuovi|rimuovere|sovrascrivi|sovrascrivere|formatta(?:re)?|drop\s+table|delete\s+from|set-content|remove-item|out-file|write_file|edit_file|write_to_file)\b|(?<![A-Za-z0-9_-])--promote-staging\b)",
    re.IGNORECASE,
)
_HANDOFF_START_PREFIXES: Tuple[str, ...] = (
    "[handoff stato sessione nk-hub]", "[passive state handoff / standby mode]",
    "passive_session_state_handoff", "template 12: passive_session_state_handoff",
    "[nk-anchor:start:passive_state_handoff]", "[nk-anchor:start:state_handoff",
    HANDOFF_V2_START_PASSIVE.lower(),
)

_ROUTER_MANIFEST_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}


def _matches_kw_boundary(kw: str, text_low: str) -> bool:
    """Verifica il match lessicale su confini di parola o stem troncato."""
    if not kw or not text_low:
        return False
    kw_low = kw.lower()
    if kw_low not in text_low:
        return False
    pat = _KW_BOUNDARY_RE_CACHE.get(kw_low)
    if pat is None:
        escaped = re.escape(kw_low)
        pat = re.compile(rf"\b{escaped}\w*" if kw_low in _TRUNCATED_STEM_KWS else rf"\b{escaped}\b")
        _KW_BOUNDARY_RE_CACHE[kw_low] = pat
    return bool(pat.search(text_low))


__all__ = [
    "HANDOFF_V2_END_ACTIVE", "HANDOFF_V2_END_PASSIVE", "HANDOFF_V2_START_ACTIVE", "HANDOFF_V2_START_PASSIVE",
    "T12_END", "T12_START", "_AP10_PASSIVE_SLASH_RE", "_AP10_PROHIBITION_CONTEXT_RE",
    "_AP12_IMPERATIVE_LEAK_RE", "_AP13_COGNITIVE_TUNNELING_RE", "_BRIEF_HEADER_PHASE_RE", "_CLAUSE_SPLIT_RE",
    "_DOM04_TECHNICAL_AUDIT_KEYWORDS", "_HANDOFF_MUTATING_ORDER_RE", "_HANDOFF_START_PREFIXES",
    "_INTRINSIC_BOOST_KEYWORDS", "_INTRINSIC_PLAN_KEYWORDS",
    "_PROHIBITION_LINE_RE", "_ROUTER_MANIFEST_CACHE", "_SHA256_HEX64_RE", "_STATE_HANDOFF_MARKERS", "_TECH_CAMEL_ALLOWLIST",
    "_matches_kw_boundary",
]
