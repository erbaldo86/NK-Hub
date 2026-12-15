"""Costanti principali, risoluzione root, normalizzazione testo, STT, write-intent e contratti IPC lazy."""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional, Set, Tuple

from _internal.nk_common import ALL_ONBOARDING_TRIGGERS, ONBOARDING_TRIGGERS
from _internal.nk_common.epistemic_firewall_rules import (
    _ZERO_WIDTH_TRANS,
    strip_zero_width_chars as _strip_zero_width_chars,
)
from _internal.nk_common.paths import resolve_scripts_dir, resolve_workspace_root
from _internal.nk_common.prompt_routing_rules import is_pure_qa_readonly_prompt  # noqa: F401

_SCRIPT_DIR = Path(resolve_scripts_dir(__file__))
_DEFAULT_WORKSPACE_ROOT = Path(resolve_workspace_root(__file__))

for _cand_path in (_DEFAULT_WORKSPACE_ROOT, _SCRIPT_DIR):
    if _cand_path.exists():
        _cand_str = str(_cand_path)
        if _cand_str in sys.path:
            sys.path.remove(_cand_str)
        sys.path.insert(0, _cand_str)

MetaPromptGateContract: Any = None
RoutingIntentContract: Any = None


def _get_ipc_contracts() -> Tuple[Any, Any]:
    """Carica in modo lazy i contratti Pydantic per ridurre la latenza CLI sotto 140 ms."""
    global MetaPromptGateContract, RoutingIntentContract
    if MetaPromptGateContract is None or RoutingIntentContract is None:
        try:
            from schemas.nk_ipc_contracts import MetaPromptGateContract as _MPGC, RoutingIntentContract as _RIC

            MetaPromptGateContract, RoutingIntentContract = _MPGC, _RIC
        except Exception:
            try:
                from scripts.schemas.nk_ipc_contracts import MetaPromptGateContract as _MPGC, RoutingIntentContract as _RIC

                MetaPromptGateContract, RoutingIntentContract = _MPGC, _RIC
            except Exception:
                pass
        for _mod_name in ("vibe_sprint_router", "scripts.vibe_sprint_router"):
            _fmod = sys.modules.get(_mod_name)
            if _fmod is not None:
                setattr(_fmod, "MetaPromptGateContract", MetaPromptGateContract)
                setattr(_fmod, "RoutingIntentContract", RoutingIntentContract)
    return MetaPromptGateContract, RoutingIntentContract


_LARGE_PROMPT_THRESHOLD: int = 16384
_LAST_NORM_CACHE: Tuple[Optional[str], str] = (None, "")


def _normalize_input_text(raw_text: Optional[str]) -> str:
    """Applica normalizzazione Unicode NFKC e rimuove i caratteri zero-width invisibili."""
    global _LAST_NORM_CACHE
    if not raw_text:
        return ""
    if raw_text.isascii():
        return raw_text
    if _LAST_NORM_CACHE[0] is raw_text:
        return _LAST_NORM_CACHE[1]
    s = raw_text if unicodedata.is_normalized("NFKC", raw_text) else unicodedata.normalize("NFKC", raw_text)
    s = _strip_zero_width_chars(s)
    _LAST_NORM_CACHE = (raw_text, s)
    return s


def _normalize_explicit_mode(mode: Optional[str]) -> Optional[str]:
    """Normalizza il valore esplicito di --mode nei letterali canonici mode_a..mode_d o verify."""
    if not mode:
        return None
    norm_m = mode.strip().lower().replace("-", "_")
    if norm_m in ("mode_a", "mode_b", "mode_c", "mode_d", "verify"):
        return norm_m
    if norm_m in ("a", "b", "c", "d"):
        return f"mode_{norm_m}"
    return None


MODE_D_KEYWORDS: Tuple[str, ...] = (
    "audit", "controllo tas", "audit tas", "incongruenze", "incongruenza", "benchmark",
    "discovery", "ricerca", "analizza", "analisi", "quanti bandi", "copertura", "censimento",
    "mappatura", "esplora", "read-only", "readonly", "report analitico", "stato dell'arte",
    "spiega", "spiegami", "descrivi", "descrivimi", "cos'è", "cos'e", "cosa è", "cosa e",
    "che cos'è", "che cos'e", "perché", "perche", "cosa fa", "come funziona", "review",
    "elenca", "dove", "quali", "quanti", "explain", "what is", "what are", "what does",
    "how does", "describe", "summarize",
)
MODE_D_LABEL: str = "Mode D (Analytical Discovery & Benchmark - 100% Read-Only + MCP/Web)"
DOMAIN_TO_NATIVE_SUBAGENT: Dict[str, str] = {
    "DOM-01": "Orchestrator-Direct", "DOM-02": "NK-Specifier-Agent",
    "DOM-03": "NK-Builder-Agent", "DOM-04": "NK-RSI-Auditor", "DOM-05": "NK-Scribe-Agent",
}
_READ_ONLY_ROLES: Tuple[str, ...] = (
    "NK-Oracle-Evaluator", "NK-Bug-Diagnostic-Engine", "NK-Ideator",
    "NK-Security-DAST-Auditor", "NK-Security-Auditor", "NK-RSI-Auditor", "NK-Arch-Specifier",
)
_ORCHESTRATOR_ROLES: Tuple[str, ...] = ("NK-Orchestrator",)
_RSI_AUDITOR_SKILLS = frozenset({"NK-Oracle-Evaluator", "NK-Security-Auditor"})
_RSI_AUDITOR_KEYWORDS: Tuple[str, ...] = ("rsi", "oracolo", "oracle", "cold review", "tetralogia")
_FORGE_OVERRIDE_KEYWORDS: Tuple[str, ...] = (
    "forgia", "forge", "playbook", "skill.md", "agent.md", "plugins/nk-gate/agents/", "strict_boundaries",
)
_AGENT_MD_CUE_RE = re.compile(r"\bnk-[a-z0-9-]+-(?:agent|auditor|specifier)\.md\b", re.IGNORECASE)


def has_agent_manifest_cue(text_low: str) -> bool:
    """Rileva riferimenti a manifesti sub-agenti Single-SSOT o legacy agent.md."""
    return "agent.md" in text_low or "plugins/nk-gate/agents/" in text_low or bool(_AGENT_MD_CUE_RE.search(text_low))


_NOMINALIZATION_SUFFIXES: Tuple[str, ...] = ("zione", "zioni", "mento", "menti")
_PROMPT_LINTER_FORWARD_EXPORTS: FrozenSet[str] = frozenset({
    "HANDOFF_V2_END_ACTIVE", "HANDOFF_V2_END_PASSIVE", "HANDOFF_V2_START_ACTIVE", "HANDOFF_V2_START_PASSIVE",
    "T12_END", "T12_START", "_AGENT_DIRECTIVE_CUE_RE", "_AP10_PASSIVE_SLASH_RE", "_AP10_PROHIBITION_CONTEXT_RE",
    "_AP12_IMPERATIVE_LEAK_RE", "_AP13_COGNITIVE_TUNNELING_RE", "_BRIEF_HEADER_PHASE_RE", "_CLAUSE_SPLIT_RE",
    "_DOM04_TECHNICAL_AUDIT_KEYWORDS", "_HANDOFF_MUTATING_ORDER_RE", "_HANDOFF_START_PREFIXES",
    "_INTRINSIC_BOOST_KEYWORDS", "_INTRINSIC_PLAN_KEYWORDS", "_OUTBOUND_CODE_EXCLUSION_RE",
    "_OUTBOUND_HANDOFF_RE", "_PROHIBITION_LINE_RE", "_ROUTER_MANIFEST_CACHE", "_SHA256_HEX64_RE",
    "_STATE_HANDOFF_MARKERS", "_TECH_CAMEL_ALLOWLIST", "_matches_kw_boundary",
})


def __getattr__(name: str) -> Any:
    if name in _PROMPT_LINTER_FORWARD_EXPORTS:
        from _internal.vibe_sprint_router import prompt_linter as _pl

        return getattr(_pl, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _sanitize_tetralogia_filenames(text_low: str) -> str:
    """Protegge i nomi file della Pentad da falsi positivi di sottostringa."""
    if ".md" not in text_low:
        return text_low
    sanitized = text_low
    for fname in ("implementation_plan.md", "concept_map.md", "structural_tree.md", "repo_map.md"):
        sanitized = sanitized.replace(fname, " ")
    return sanitized


_DOM03_HIGH_PRIORITY_KWS = frozenset({
    "refactoring", "refactor", "surgical refactor", "refactoring chirurgico", "estrai modulo",
    "fastapi", "asyncio", "pydantic", "playwright", "react", "typescript", "tailwind", "nextjs", "next.js", "sqlite",
})
_DOM04_HIGH_PRIORITY_KWS = frozenset({
    "stress test", "sast", "dast", "rca", "red team", "red-team", "sbfl", "ochiai",
    "controllo tas", "audit tas", "audit forense", "audit architetturale", "audit multilivello",
    "audit multi-livello", "analizza refactoring", "analisi refactoring", "analizza il refactoring",
    "analisi del refactoring", "incongruenze", "incongruenza",
})
_AUDIT_FORENSIC_WORD_RE = re.compile(
    r"\b(?:audit|tas|incongruenz\w*|forens\w*)\b"
    r"|(?:analizz\w*|analisi|verific\w*|controll\w*)\s+(?:il\s+|la\s+|del\s+|della\s+|sul\s+|sulla\s+)?refactor\w*",
    re.IGNORECASE,
)
_USER_TRANSCRIPT_ROLES: Set[str] = {"user", "user_input", "user_explicit", "human"}
_SHORT_CONFIRMATIONS: Set[str] = {
    "ok", "si", "sì", "procedi", "procedi pure", "procedi con il piano",
    "procedi alla creazione dell implementation plan", "procedi alla creazione dell'implementation plan",
    "confermo", "vai", "proceed", "premi proceed", "ok procedi", "si procedi", "sì procedi",
    "si procedi pure", "sì procedi pure", "ok procedi pure", "vai pure", "confermo procedi",
    "approvo", "perfetto approvo",
}
_ANTI_LOOP_EXEMPT_PREFIXES: Tuple[str, ...] = (
    "ok procedi", "si procedi", "sì procedi", "procedi pure", "procedi con il piano",
    "procedi", "confermo", "vai avanti", "vai pure", "vai", "proceed", "premi proceed",
)
_PLAN_CONFIRMATION_PREFIXES: Tuple[str, ...] = (
    "procedi alla creazione dell implementation plan", "procedi con il piano",
)
_ONBOARDING_TRIGGERS: Set[str] = set(ONBOARDING_TRIGGERS)
_ALL_ONBOARDING_TRIGGERS: Set[str] = set(ALL_ONBOARDING_TRIGGERS)
_STT_NKAB_PUNCT_TRANS = str.maketrans("", "", "!.,")
_EXACT_STT_NKAB_TOKENS: FrozenSet[str] = frozenset(("nkab", "nk ab", "n k hub", "nk_hub", "nk hub"))
_STT_NKAB_META_BLOCKERS: Tuple[str, ...] = (";", "&&", "||", "`", "$(", "|", "/", "\\")
_NODE_SELECTIONS: Set[str] = {f"[{i}]" for i in range(5)} | {str(i) for i in range(5)}
DASHBOARD_NODE_MAP: Dict[int, Tuple[str, str, str, str, bool]] = {
    0: ("NK-System-Architect", "DOM-02", "IDEATION_AND_ARCH", "NK-Specifier-Agent", False),
    1: ("NK-Python-Async-Builder", "DOM-03", "BUILD_AND_HEAL", "NK-Builder-Agent", False),
    2: ("NK-Security-Auditor", "DOM-04", "AUDIT_DAST_AND_RCA", "NK-RSI-Auditor", True),
    3: ("NK-Oracle-Evaluator", "DOM-04", "AUDIT_DAST_AND_RCA", "NK-RSI-Auditor", True),
    4: ("NK-Scribe-Memory", "DOM-05", "MEMORY_TELEMETRY_AND_DOCS", "NK-Scribe-Agent", False),
}
_DASHBOARD_SELECTOR_RE = re.compile(r"^\s*(?:\[(\d{1,2})\]|(\d{1,2}))\s*$")


def _parse_dashboard_selector(text: Optional[str]) -> Optional[int]:
    """Risolve i selettori diretti 0..4 e [0]..[4] della dashboard NK-Orchestrator."""
    if not text or len(text) > 16:
        return None
    m = _DASHBOARD_SELECTOR_RE.match(text)
    if not m:
        return None
    val = int(m.group(1) if m.group(1) is not None else m.group(2))
    return val if 0 <= val <= 4 else None


_DESTRUCTIVE_OR_WRITE_EXEMPT_BLOCKERS: Set[str] = {
    "cancella", "cancellare", "elimina", "eliminare", "modifica", "modificare",
    "scrivi", "scrivere", "rimuovi", "rimuovere", "formatta", "formattare",
    "drop", "delete", "crea", "creare", "implementa", "implementare",
    "sovrascrivi", "aggiorna", "refactoring", "refactor",
}
_EXPLICIT_BYPASS_PHRASES: Tuple[str, ...] = ("salta gate", "disattiva prompt gate")
_ANALYTICAL_INTERROGATIVE_PREFIXES: Tuple[str, ...] = (
    "analizza", "verifica", "controlla", "spiega", "perche", "perché", "dove", "come", "mostra", "cerca",
)
_TECHNICAL_TASK_EXEMPT_BLOCKERS: Set[str] = {
    "log", "logs", "bug", "bugs", "errore", "errori", "file", "files", "codice",
    "script", "scripts", "test", "tests", "analisi", "modulo", "moduli",
    "controlla", "controllare", "verifica", "verificare", "analizza", "analizzare",
}
_SHELL_META_EXEMPT_BLOCKERS: Tuple[str, ...] = ("|", ";", "&&", ">", ">>", "`", "$(")
_COMPOSITE_CONFIRM_BLOCKERS: Set[str] = {
    "ma", "pero", "però", "tranne", "eccetto", "salvo", "prima", "poi", "inoltre", "anche", "tuttavia", "quindi", "mentre",
}
_COMPOSITE_CONFIRM_PHRASES: Tuple[str, ...] = ("solo se", "a patto")
_TASK_ACTION_BLOCKER_RE = re.compile(
    r"\b(?:analiz\w*|valut\w*|sandbox|task|reports?|bugs?|error[ei]|refactor\w*|controll\w*)\b", re.IGNORECASE,
)
_VOICE_SELF_CORRECTION_MARKERS: Tuple[str, ...] = (
    "scusa volevo dire", "scusami volevo dire", "anzi scusa", "anzi no", "cioè no", "cioe no", "cioè", "cioe", "o meglio", "volevo dire",
)
_VOICE_CORRECTION_MARKERS: Tuple[str, ...] = (*_VOICE_SELF_CORRECTION_MARKERS, "anzi", "scusa", "praticamente")
_VOICE_CORRECTION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (m, re.compile(rf"(?i)\b{r'[,\s]+'.join(re.escape(part) for part in m.split())}\b"))
    for m in _VOICE_CORRECTION_MARKERS
)
_STT_PHONETIC_REPLACEMENTS: Tuple[Tuple[str, re.Pattern[str], str], ...] = (
    ("agentic disarm", re.compile(r"\bagentic\s+disarm\b", re.IGNORECASE), "agentic swarm"),
    ("ai disarm", re.compile(r"\bai\s+disarm\b", re.IGNORECASE), "ai swarm"),
    ("disworm", re.compile(r"\bdisworm\b", re.IGNORECASE), "swarm"),
)
_VOICE_SELF_CORRECTION_SPLIT_RE = re.compile(
    r"\b(?:scusa(?:mi)?[,\s]+volevo\s+dire|anzi[,\s]+scusa|anzi[,\s]+no|cio[eè][,\s]+no|o\s+meglio|volevo\s+dire|cio[eè])\b", re.IGNORECASE
)
_STT_CONSTRAINT_MODIFIER_START_RE = re.compile(
    r"^(?:senza(?:\s+usare)?|ma\s+senza|con\s+solo|solo\s+(?:con|in|per)|ma\s+(?:solo|in)|non\s+(?:con|usare)|escludendo)\b",
    re.IGNORECASE,
)
_STT_CONFLICT_TOPIC_RES: Tuple[Tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    ("auth", re.compile(r"\b(?:senza|no|non\s+con|escludendo)\s+(?:il\s+|la\s+|un['’]?\s+|alcun[ao]?\s+|l['’]\s*)?(?:login|auth|autenticazione|oauth|jwt)\b", re.IGNORECASE), re.compile(r"\s*,?\s*\b(?:con|usando|con\s+sistema\s+di)\s+(?:il\s+|la\s+|un['’]?\s+|l['’]\s*)?(?:login|auth|autenticazione|oauth|jwt)\b", re.IGNORECASE)),
    ("db", re.compile(r"\b(?:senza|no|solo\s+in\s+memoria|escludendo)\s+(?:il\s+|un\s+|su\s+|in\s+)?(?:db|database|sql|postgres\w*|sqlite)\b", re.IGNORECASE), re.compile(r"\s*,?\s*\b(?:con|su|usando)\s+(?:il\s+|un\s+)?(?:db|database|sql|postgres\w*|sqlite)\b", re.IGNORECASE)),
    ("tenant", re.compile(r"\b(?:(?:senza|no|escludendo)\s+(?:il\s+|il\s+multi[- ]?)?(?:multi[- ]?tenant|tenant|aziende)|solo(?:\s+per\s+me|\s+(?:in\s+)?locale)|uso\s+personale|single[- ]?user)\b", re.IGNORECASE), re.compile(r"\s*,?\s*\b(?:(?:con|in\s+modalit[aà])\s+(?:il\s+)?(?:multi[- ]?tenant|tenant|b2b)|per\s+(?:pi[uù]\s+)?(?:aziende|team|clienti|organizzazioni))\b", re.IGNORECASE)),
)
_STT_INDEPENDENT_ACTION_START_RE = re.compile(
    r"^(?:(?:invece|piuttosto|adesso|ora|semplicemente|soltanto|solo|prima)\s+)?"
    r"(?:analizza|spiega|verifica|controlla|mostra|elenca|cerca|dimmi|illustra|descrivi|"
    r"leggi|esamina|ispeziona|valuta|stampa|riassumi|confronta|trova|fammi|dammi|puoi|potresti|"
    r"come|perch[eé]|dove|quali|quale|cosa|chi|quando|quanti|quanto|non|vietato|evita|"
    r"fermati|stop|annulla|lascia|ignora|esegui|fai|effettua|implementa|crea|modifica|aggiorna|"
    r"scrivi|correggi|aggiungi|sviluppa|progetta|forgia|sincronizza|allinea|cancella|elimina|"
    r"rimuovi|rifai|sistema|risolvi|applica|avvia|lancia|costruisci|genera|migra|sposta|rinomina|"
    r"inserisci|inserire|realizza|realizzare|integra|integrare|configura|configurare|"
    r"imposta|impostare|predisponi|predisporre|"
    r"dobbiamo|dovremo|bisogna|occorre|serve|servir[àa]|vorrei)\b", re.IGNORECASE,
)
_CODE_SPAN_RE = re.compile(r"(`{1,3}[\s\S]*?`{1,3})")
_BP_DIRETTO_RE = re.compile(r"(?i)(?:^\s*!diretto(?=\s|$|[.,;!?])|(?:^|\s)!diretto\s*[.,;!?]*$)")
_BP_RAW_RE = re.compile(r"(?i)(?:^\s*!raw(?=\s|$|[.,;!?])|(?:^|\s)!raw\s*[.,;!?]*$)")
_BP_ANY_RE = re.compile(r"(?i)(?:^\s*(?:!diretto|!raw)(?=\s|$|[.,;!?])|(?:^|\s)(?:!diretto|!raw)\s*[.,;!?]*$)")
_SALTA_GATE_RE = re.compile(r"(?i)(?<!\bnon\s)(?<!\bsenza\s)(?<!\bvietato\s)(?<!\bmai\s)(?:^|\s)salta gate(?=\s|$|[.,;!?])")
_CAMEL_GLUED_RE = re.compile(r"\b([a-zàèéìòù]{2,})([A-Z][a-zàèéìòù]+)\b")
_PUNCT_NORM_RE = re.compile(r"[,.;:!?\"']+")
_TRIGGER_SEP_RE = re.compile(r"[-_]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_FIRST_WORD_RE = re.compile(r"[a-zA-Z0-9àèéìòùÀÈÉÌÒÙ_]+")
_SENT_SPLIT_RE = re.compile(r"(?<=[.;\n])\s+")
_EXPLICIT_BYPASS_NEG_RES: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (phrase, re.compile(rf"\b(?:non|senza|vietato|mai)\s+(?:\w+\s+){{0,3}}{re.escape(phrase)}\b"))
    for phrase in _EXPLICIT_BYPASS_PHRASES
)


def _normalize_trigger_text(text_low: str) -> str:
    """Normalizza punteggiatura e separatori -/_ per il matching trigger onboarding."""
    return _MULTI_SPACE_RE.sub(" ", _TRIGGER_SEP_RE.sub(" ", _PUNCT_NORM_RE.sub(" ", text_low))).strip()


def is_exact_stt_nkab(text: str) -> bool:
    """True solo quando l'intero prompt normalizzato (senza meta-token shell o path) e un alias STT nkab/nk hub."""
    if not isinstance(text, str) or not text.strip() or any(tok in text for tok in _STT_NKAB_META_BLOCKERS):
        return False
    norm = _MULTI_SPACE_RE.sub(
        " ", text.strip().lower().translate(_STT_NKAB_PUNCT_TRANS).replace("_", " ").replace("-", " ")
    ).strip()
    return norm in _EXACT_STT_NKAB_TOKENS


def _normalize_exact_stt_nkab(raw_prompt: str, text: str) -> Optional[Dict[str, Any]]:
    """Normalizza alias STT esatti nkab/nk hub senza riscrivere prompt multi-parola."""
    if not is_exact_stt_nkab(text):
        return None
    low_clean = _MULTI_SPACE_RE.sub(
        " ", text.lower().translate(_STT_NKAB_PUNCT_TRANS).replace("_", " ").replace("-", " ")
    ).strip()
    corrs = [f"{'nkab' if 'nkab' in low_clean else low_clean} -> nk hub"] if low_clean != "nk hub" else []
    return {"raw_prompt": raw_prompt, "cleaned_prompt": "nk hub", "voice_corrections_applied": corrs, "camelcase_splits": [], "bypass_requested": False}


def _extract_primary_stt_clause(text: str) -> str:
    """Estrae la clausola primaria successiva ad auto-correzioni STT preservando modificatori di vincolo."""
    if not text:
        return ""
    low = text if text.islower() else text.lower()
    if not any(tok in low for tok in ("anzi", "meglio", "volevo", "cioè", "cioe")) or not _VOICE_SELF_CORRECTION_SPLIT_RE.search(text):
        return text
    parts = _VOICE_SELF_CORRECTION_SPLIT_RE.split(text)
    if len(parts) < 2:
        return text
    before_part, after_part = parts[-2].strip(" ,;:-.!?"), parts[-1].strip(" ,;:-")
    if not after_part or _STT_CONSTRAINT_MODIFIER_START_RE.match(after_part):
        return text
    sent_parts = _SENT_SPLIT_RE.split(before_part)
    last_clause = sent_parts[-1].strip(" ,;:-.!?") if sent_parts else before_part
    return after_part if (_STT_INDEPENDENT_ACTION_START_RE.match(after_part) or len(last_clause.split()) <= 8) else text


_NEGATION_TOKENS: Set[str] = {
    "non", "senza", "né", "mai", "vietato", "evita", "evitando", "nessuna", "nessun", "nessuno", "niente", "nulla",
}
_ADVERSATIVE_TOKENS: Set[str] = {"ma", "però", "pero", "bensì", "bensi", "invece"}
_DEONTIC_MODAL_TOKENS: Set[str] = {
    "dobbiamo", "dovremo", "bisogna", "occorre", "serve", "servono", "servirà", "servira", "vorrei", "devi",
}
_ITALIAN_NOUN_DETERMINERS: Set[str] = {
    "il", "lo", "la", "i", "gli", "le", "l", "un", "uno", "una",
    "del", "dello", "della", "dei", "degli", "delle", "dell",
    "al", "allo", "alla", "ai", "agli", "alle", "all",
    "dal", "dallo", "dalla", "dai", "dagli", "dalle", "dall",
    "nel", "nello", "nella", "nei", "negli", "nelle", "nell",
    "sul", "sullo", "sulla", "sui", "sugli", "sulle", "sull",
    "questo", "questa", "questi", "queste", "quello", "quella", "quelli", "quelle", "quel",
    "ogni", "qualche", "tale", "tali", "eventuale", "eventuali", "ultima", "ultimo",
}
_LIGHT_EXEC_VERBS: Set[str] = {
    "fai", "fare", "applica", "applicare", "apporta", "apportare", "effettua", "effettuare", "esegui", "eseguire",
}
_ANALYTICAL_AUDIT_HEADS: Set[str] = {
    "analizza", "analizzare", "analisi", "audit", "verifica", "verificare", "controlla", "controllare", "controllo",
    "valuta", "valutare", "valutazione", "ispeziona", "ispezionare", "ispezione", "esamina", "esaminare",
    "individua", "individuare", "rileva", "rilevare", "trova", "trovare", "cerca", "cercare", "review",
}
_SUBORDINATE_WH_TOKENS: Set[str] = {
    "perché", "perche", "dove", "come", "quando", "cosa", "chi", "quale", "quali", "quanto", "quanti", "se", "mentre",
}
_COORDINATED_IMPERATIVE_PREFIX_TOKENS: Set[str] = {
    "e", "ed", "poi", "inoltre", "quindi", "ora", "adesso", "subito", "dopo",
}
_WORD_TOKEN_RE = re.compile(r"[a-z0-9_àèéìòù]+")
_NEG_TOKEN_RE = re.compile(r"[a-z0-9_àèéìòù]+|,")
_EXPLANATORY_CLAUSE_START_RE = re.compile(
    r"^(?:spiega|dimmi|illustra|descrivi|perch[eé]|dove|come\s+funziona|come\s+avviene|cosa\s+fa|cosa\s+succede|quali\b|quale\b|chi\b|quando\b)",
    re.IGNORECASE,
)
_DOS_DEL_ARG_TAIL = (
    r"(?:(?:/[qfsap]\b\s*)+|[\"']?[a-zA-Z]:\\[^\s\"']+"
    r"|[\"']?(?:\.\.?\\)?[\w\-.]*\\[\w\-.\\*]+|[\"']?[\w\-*]+\.[a-zA-Z0-9*]{1,8}(?=\s|$|[;&|\"']))"
)
_DOS_DEL_AT_START_RE = re.compile(rf"^del\s+{_DOS_DEL_ARG_TAIL}", re.IGNORECASE)
_DOS_DEL_AFTER_SEP_RE = re.compile(rf"(?:[;&|`\n]|\bcmd(?:\.exe)?\s+/c\s+)\s*del\s+{_DOS_DEL_ARG_TAIL}", re.IGNORECASE)
_DESTRUCTIVE_SHELL_CMD_RE = re.compile(
    r"(?:\brm\s+-[rf]{1,2}\b|\bremove-item\b|\brmdir\s+/s\b|\bdrop\s+(?:table|database)\b|\bdelete\s+from\b)",
    re.IGNORECASE,
)
_VERB_CONJ_TAIL = r"(?:re|ere|e|rò|rai|rà|remo|rete|ranno|ò|ai|à|emo|ete|anno|iamo|iate|ino|ano|r?(?:lo|la|li|le|ne|ci|vi))?\b"
_WRITE_ROOT_GROUPS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("implement", ("implementa", "implementi", "implementer")), ("svilupp", ("sviluppa", "sviluppi", "svilupper")),
    ("refactor", ("refactoring", "refactor")), ("modific", ("modifica", "modifichi", "modificher")),
    ("applic", ("applica", "applichi", "applicher")), ("miglior", ("migliora", "migliori", "migliorer")),
    ("risolv", ("risolvi", "risolva", "risolver", "risolv")), ("apport", ("apporta", "apporti", "apporter")),
    ("forgia", ("forgia",)), ("crea", ("crea",)), ("crei", ("crei",)), ("creer", ("creer",)),
    ("sincronizz", ("sincronizza", "sincronizzi")), ("alline", ("allinea", "allinei")),
    ("progett", ("progetta", "progetti")), ("aggiorn", ("aggiorna", "aggiorni", "aggiorner")),
    ("aggiung", ("aggiungi", "aggiunga", "aggiunger", "aggiung")), ("scriv", ("scrivi", "scriva", "scriver", "scriv")),
    ("corregg", ("correggi", "corregga", "corregger", "corregg")), ("sistem", ("sistema", "sistemi", "sistemer")),
    ("cancell", ("cancella",)), ("elimin", ("elimina",)), ("rimuov", ("rimuovi", "rimuov", "rimuover")),
    ("sovrascriv", ("sovrascrivi", "sovrascriv", "sovrascriver")), ("accorp", ("accorpa", "accorpi", "accorper")),
    ("aggiust", ("aggiusta", "aggiusti", "aggiuster")), ("modernizz", ("modernizza", "modernizzi")),
    ("snell", ("snellisci", "snellisc", "snellir")), ("ridu", ("riduci", "riduca", "ridur", "ridurr")),
    ("fix", ("fix", "fixa", "fixi")), ("spost", ("sposta", "sposti", "sposter")),
    ("rinomin", ("rinomina", "rinomini", "rinominer")), ("rifattorizz", ("rifattorizza", "rifattorizzi")),
    ("decompon", ("decomponi", "decomponga", "decompor")), ("certific", ("certifica", "certifichi")),
    ("inser", ("inseri", "inserisci", "inserisca", "inserir")), ("realizz", ("realizza", "realizzi", "realizzer")),
    ("integr", ("integra", "integri", "integrer")), ("configur", ("configura", "configuri", "configurer")),
    ("impost", ("imposta", "imposti", "imposter")), ("predispon", ("predisponi", "predisponga", "predispon")),
    ("predispor", ("predisporr", "predispor")), ("puli", ("pulisc", "pulir", "ripulisc", "ripulir")),
    ("bonific", ("bonifica", "bonifichi", "bonificher")), ("cleans", ("cleans", "cleanse")),
    ("sfolt", ("sfoltisc", "sfoltir")), ("consolid", ("consolida", "consolidi", "consolider")),
    ("unific", ("unifica", "unifichi", "unificher")), ("gener", ("genera", "generi", "generer", "generiam")),
    ("migr", ("migra", "migri", "migrer")),
)
_WRITE_ROOT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (root, re.compile(rf"\b(?:{'|'.join(re.escape(st) for st in stems)}){_VERB_CONJ_TAIL}"))
    for root, stems in _WRITE_ROOT_GROUPS
) + ((
    "ottimizz",
    re.compile(rf"\b(?:ottimizza|ottimizzi|ottimizzer){_VERB_CONJ_TAIL}(?!\s+con\s+analisi\s+(?:approfondita|multi-livello)\b)"),
),)
_ACTIONABLE_WRITE_NOUN_RE = re.compile(
    r"\b(?:snelliment[oi]|ottimizzazion[ei]|migliori[ae]|migliorament[oi]|"
    r"correzion[ei]|modific(?:a|he)|pulizia|bonifica|refactoring|rifattorizzazione|"
    r"rimozione|eliminazione|nuovo\s+checkpoint|aggiornamento)\b", re.IGNORECASE,
)
_WRITE_IDIOM_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("basi", re.compile(r"\b(?:mett(?:ere|i|iamo|ete|a|ano)|gett(?:are|a|i|iamo|ate|ino)|(?:mett|gett)er(?:[oòà]|emo|ete|anno))\s+(?:anche\s+|qui\s+)?(?:le|delle)\s+basi\b")),
    ("in piedi", re.compile(r"\bmett(?:ere|i|iamo|ete|a|ano|er(?:[oòà]|emo|ete|anno))\s+in\s+piedi\b")),
    ("servir", re.compile(r"\bservir[àa]\b(?:\s+[a-z0-9_àèéìòù'-]+){0,4}\s+(?:pagin[ae]|sezion[ei]|server|modul[oi])\b")),
    ("liber", re.compile(r"\bliber[oa]\s+di\b(?!\s+(?:analizz|spieg|legg|verific|controll|esamin|ispezion|valut)\w*\b)")),
    ("puoi", re.compile(
        r"\bpuoi\s+(?:anche\s+|pure\s+|subito\s+|tranquillamente\s+)?"
        r"(?:far(?:lo|la|li|le)|procedere|applicar\w*|corregger\w*|ottimizzar\w*|"
        r"modificar\w*|implementar\w*|migliorar\w*|risolver\w*|sistemar\w*|"
        r"apportar\w*|scriver\w*|aggiunger\w*|rimuover\w*|ridur\w*|eseguir\w*)\b"
    )),
)
_FAST_NOUN_DET_SUFFIXES: Tuple[str, ...] = (
    " il ", " lo ", " la ", " i ", " gli ", " le ", " l'", " un ", " uno ", " una ",
    " del ", " dello ", " della ", " dei ", " degli ", " delle ", " dell'", " al ", " dal ", " nel ", " sul ",
)
_ROLE_CONFLICT_WRITE_RE = re.compile(r"(applica(?:re)? la soluzione|crea un test|salva tutti i risultati|src_app/)", re.IGNORECASE)
_SINGLE_OPERA_RE = re.compile(r"Opera come\s+([^\n\.]+)", re.IGNORECASE)
_READ_ONLY_ROLES_LOWER: Tuple[Tuple[str, str], ...] = tuple((r, r.lower()) for r in _READ_ONLY_ROLES)
_PERMISSIVE_INTENT_TOKENS: Tuple[str, ...] = ("puoi", "libero", "libera")


def _has_dos_del_command(low: str) -> bool:
    if "del " not in low and "del\t" not in low:
        return False
    stripped = low[:128].lstrip()
    if stripped.startswith(("del ", "del\t")) and (m0 := _DOS_DEL_AT_START_RE.match(stripped)):
        seg0 = m0.group(0)
        if not ("/" not in seg0 and "\\" not in seg0 and low.rstrip().endswith("?")):
            return True
    return any(sep in low for sep in (";", "&", "|", "`", "\n", "cmd")) and bool(_DOS_DEL_AFTER_SEP_RE.search(low))


def _has_destructive_shell_command(text: str) -> bool:
    """Rileva comandi distruttivi shell evitando collisioni con la preposizione italiana del."""
    if not text:
        return False
    low = text if text.islower() else text.lower()
    if any(k in low for k in ("rm -", "remove-item", "rmdir ", "drop table", "drop database", "delete from")):
        if _DESTRUCTIVE_SHELL_CMD_RE.search(low):
            return True
    return _has_dos_del_command(low)
