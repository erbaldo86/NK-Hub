"""Linter AP-1..AP-16, keyword firewall, write-intent, conflitti di ruolo e handoff passivo T12/V2."""

from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from _internal.vibe_sprint_router.constants_core import (
    _ACTIONABLE_WRITE_NOUN_RE,
    _ADVERSATIVE_TOKENS,
    _ANALYTICAL_AUDIT_HEADS,
    _ANTI_LOOP_EXEMPT_PREFIXES,
    _COMPOSITE_CONFIRM_BLOCKERS,
    _COMPOSITE_CONFIRM_PHRASES,
    _COORDINATED_IMPERATIVE_PREFIX_TOKENS,
    _DEONTIC_MODAL_TOKENS,
    _DESTRUCTIVE_OR_WRITE_EXEMPT_BLOCKERS,
    _EXPLANATORY_CLAUSE_START_RE,
    _FAST_NOUN_DET_SUFFIXES,
    _ITALIAN_NOUN_DETERMINERS,
    _LIGHT_EXEC_VERBS,
    _MULTI_SPACE_RE,
    _NEGATION_TOKENS,
    _NEG_TOKEN_RE,
    _NOMINALIZATION_SUFFIXES,
    _ORCHESTRATOR_ROLES,
    _PERMISSIVE_INTENT_TOKENS,
    _PLAN_CONFIRMATION_PREFIXES,
    _PUNCT_NORM_RE,
    _READ_ONLY_ROLES,
    _READ_ONLY_ROLES_LOWER,
    _ROLE_CONFLICT_WRITE_RE,
    _SHELL_META_EXEMPT_BLOCKERS,
    _SHORT_CONFIRMATIONS,
    _SINGLE_OPERA_RE,
    _SUBORDINATE_WH_TOKENS,
    _TASK_ACTION_BLOCKER_RE,
    _TECHNICAL_TASK_EXEMPT_BLOCKERS,
    _WORD_TOKEN_RE,
    _WRITE_IDIOM_PATTERNS,
    _WRITE_ROOT_PATTERNS,
    _has_destructive_shell_command,
    _normalize_input_text,
    _strip_zero_width_chars,
)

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
    "macbook", "nextjs", "tailwindcss", "toolname", "filepath", "conversationid",
    "commandline", "projectroot", "systemmessage", "sessionid", "workspacepath",
    "transcriptpath", "camelcase", "fastguard", "hookeventname", "targetfile",
    "openapi", "readonly", "usestate", "useeffect", "usememo", "usecallback", "useref", "usecontext",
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
_BRIEF_HEADER_PHASE_RE = re.compile(r"(?im)^\s*#{1,4}\s*(?:(?:FASE|PHASE|MACRO[- ]?FASE)\s*\d+|LIVELLO\s*[0-9]\d*)\b")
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
_T12_META_LINE_RE = re.compile(
    r"(?:^\s*[-*•]\s*(?:\*\*[^*]+?\*\*:?|[A-Za-zÀ-ÿ0-9_ ]{1,32}:)|"
    r"^\s*(?:staging|dirty\s+files|stato|workspace|project\s+root|hub\s+root|milestone(?:\s+anchor)?)\s*:|"
    r"\bpresenti\s+artefatti\b)",
    re.IGNORECASE,
)


def _is_negated_window_12(prev_words: List[str], after_words: List[str]) -> bool:
    """Valuta una finestra di negazione di 12 token spezzando su avversative e virgole."""
    non_adv_prev = [w for w in prev_words if not w.endswith("mente")]
    for dist in range(1, min(len(non_adv_prev), 13) + 1):
        w = non_adv_prev[-dist]
        if w in _ADVERSATIVE_TOKENS or w == ",":
            break
        if w in _NEGATION_TOKENS:
            return True
    non_adv_after = [w for w in after_words if not w.endswith("mente")]
    return bool(non_adv_after and non_adv_after[0] in ("mai", "affatto"))


def _clause_bounds_at(text_low: str, pos: int) -> Tuple[int, int]:
    """Trova l'inizio e la fine della clausola locale attorno all'indice pos in O(1)."""
    left_lim = max(0, pos - 380)
    c_start = left_lim
    for sep in (".", ";", "!", "?", "\n"):
        idx = text_low.rfind(sep, left_lim, pos)
        if idx != -1 and idx + 1 > c_start:
            c_start = idx + 1
    right_lim = min(len(text_low), pos + 96)
    c_end = right_lim
    for sep in (".", ";", "!", "?", ",", "\n"):
        idx = text_low.find(sep, pos, right_lim)
        if idx != -1 and idx < c_end:
            c_end = idx
    return c_start, c_end


def _strip_last_n_words(tokens: List[str], count: int) -> List[str]:
    """Rimuove gli ultimi count token non-virgola preservando i separatori precedenti."""
    out = list(tokens)
    removed = 0
    while out and removed < count:
        if out.pop() != ",":
            removed += 1
    return out


def _has_exec_or_permissive_cue(prev_words: List[str]) -> bool:
    """True se gli ultimi token prima del match contengono un verbo esecutivo, deontico o permissivo."""
    if not prev_words:
        return False
    if prev_words[-1] in _COORDINATED_IMPERATIVE_PREFIX_TOKENS:
        return True
    return any(w in _LIGHT_EXEC_VERBS or w in _DEONTIC_MODAL_TOKENS or w in _PERMISSIVE_INTENT_TOKENS for w in prev_words[-5:])


def _check_actionable_write_nouns(text_low: str, found_negated: bool) -> Tuple[bool, bool]:
    """Rileva sostantivi azionabili italiani escludendo contesti negati, analitici o esplicativi."""
    for m in _ACTIONABLE_WRITE_NOUN_RE.finditer(text_low):
        c_start, c_end = _clause_bounds_at(text_low, m.start())
        prev_neg = _NEG_TOKEN_RE.findall(text_low[c_start:m.start()])
        prev_words = [w for w in prev_neg if w != ","]
        after_words = _WORD_TOKEN_RE.findall(text_low[m.end() : c_end])
        if _is_negated_window_12(prev_neg, after_words):
            found_negated = True
            continue
        if prev_words and prev_words[-1] in _SUBORDINATE_WH_TOKENS:
            continue
        if any(w in _ANALYTICAL_AUDIT_HEADS for w in prev_words) and not _has_exec_or_permissive_cue(prev_words):
            continue
        clause_head = text_low[c_start : min(len(text_low), c_start + 96)].lstrip(" ,;:-")
        if _EXPLANATORY_CLAUSE_START_RE.match(clause_head) and not any(w in _DEONTIC_MODAL_TOKENS for w in prev_words[-3:]):
            continue
        return True, found_negated
    return False, found_negated


def _scan_staging_write_intent(text_low: str) -> Tuple[Optional[bool], bool]:
    found_negated = False
    stg_pos = text_low.find(".staging")
    while stg_pos != -1:
        c_start, c_end = _clause_bounds_at(text_low, stg_pos)
        prev_w = _NEG_TOKEN_RE.findall(text_low[c_start:stg_pos])
        after_w = _WORD_TOKEN_RE.findall(text_low[stg_pos + len(".staging") : c_end])
        if _is_negated_window_12(prev_w, after_w):
            found_negated = True
        else:
            return True, found_negated
        stg_pos = text_low.find(".staging", stg_pos + 8)
    return None, found_negated


def _is_nominal_or_det_prefix(text_low: str, tok: str, m_start: int, is_idiom: bool, has_light_exec: bool) -> bool:
    if is_idiom:
        return False
    if tok.endswith(_NOMINALIZATION_SUFFIXES) or tok in ("integrale", "integrali"):
        return True
    return not has_light_exec and m_start >= 4 and text_low[max(0, m_start - 10) : m_start].endswith(_FAST_NOUN_DET_SUFFIXES)


def _eval_determiner_light_exec(
    prev_neg: List[str], prev_words: List[str], after_words: List[str], found_negated: bool
) -> Tuple[Optional[bool], bool]:
    if len(prev_words) >= 2 and prev_words[-2] in _LIGHT_EXEC_VERBS:
        if _is_negated_window_12(_strip_last_n_words(prev_neg, 2), after_words):
            return None, True
        return True, found_negated
    return None, found_negated


def _is_explanatory_or_subordinate_ctx(
    text_low: str, c_start: int, tok: str, is_idiom: bool, prev_words: List[str]
) -> bool:
    if not prev_words:
        return False
    if prev_words[-1] in _SUBORDINATE_WH_TOKENS:
        return True
    head_word = tok.split(None, 1)[0] if is_idiom else ""
    has_deontic = head_word in _DEONTIC_MODAL_TOKENS or any(w in _DEONTIC_MODAL_TOKENS for w in prev_words[-3:])
    clause_head = text_low[c_start : min(len(text_low), c_start + 96)].lstrip(" ,;:-")
    return bool(_EXPLANATORY_CLAUSE_START_RE.match(clause_head)) and prev_words[-1] not in _COORDINATED_IMPERATIVE_PREFIX_TOKENS and not has_deontic


def _eval_write_match(
    text_low: str, m: re.Match[str], is_idiom: bool, has_light_exec: bool,
    seen_ctx: Set[Tuple[str, str]], found_negated: bool,
) -> Tuple[Optional[bool], bool]:
    tok, m_start = m.group(0), m.start()
    if _is_nominal_or_det_prefix(text_low, tok, m_start, is_idiom, has_light_exec):
        return None, found_negated
    c_start, c_end = _clause_bounds_at(text_low, m_start)
    ctx_prefix = text_low[c_start:m_start]
    if (ctx_prefix, tok) in seen_ctx:
        return None, found_negated
    seen_ctx.add((ctx_prefix, tok))
    prev_neg = _NEG_TOKEN_RE.findall(ctx_prefix)
    prev_words = [w for w in prev_neg if w != ","]
    after_words = _WORD_TOKEN_RE.findall(text_low[m.end() : c_end])
    if _is_negated_window_12(prev_neg, after_words):
        return None, True
    if not is_idiom and tok.startswith("refactor") and any(w in _ANALYTICAL_AUDIT_HEADS for w in prev_words) and not _has_exec_or_permissive_cue(prev_words):
        return None, found_negated
    if not is_idiom and prev_words and prev_words[-1] in _ITALIAN_NOUN_DETERMINERS:
        return _eval_determiner_light_exec(prev_neg, prev_words, after_words, found_negated)
    if _is_explanatory_or_subordinate_ctx(text_low, c_start, tok, is_idiom, prev_words):
        return None, found_negated
    return True, found_negated


def _analyze_write_intent(clean_text: str) -> Tuple[bool, bool]:
    """Restituisce (has_affirmative_write, has_negated_write) in tempo lineare senza falsi positivi."""
    text_low = _normalize_input_text(clean_text).strip().lower()
    if not text_low:
        return False, False
    if _has_destructive_shell_command(text_low):
        return True, False
    found_negated = False
    if ".staging" in text_low:
        hit_stg, found_negated = _scan_staging_write_intent(text_low)
        if hit_stg is True:
            return True, found_negated
    active_pats = [(pat, False) for root, pat in _WRITE_ROOT_PATTERNS if root in text_low] + [
        (pat, True) for marker, pat in _WRITE_IDIOM_PATTERNS if marker in text_low
    ]
    has_light_exec = any(lv in text_low for lv in _LIGHT_EXEC_VERBS)
    seen_ctx: Set[Tuple[str, str]] = set()
    for pat, is_idiom in active_pats:
        for m in pat.finditer(text_low):
            verdict, found_negated = _eval_write_match(text_low, m, is_idiom, has_light_exec, seen_ctx, found_negated)
            if verdict is True:
                return True, found_negated
    return _check_actionable_write_nouns(text_low, found_negated)


def _has_imperative_write_keyword(clean_text: str) -> bool:
    """Verifica verbi imperativi di scrittura escludendo nominalizzazioni e negazioni."""
    has_write, _ = _analyze_write_intent(clean_text)
    return has_write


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


def strip_zero_width_chars(text: str) -> str:
    """Delega localmente senza importare epistemic_firewall_rules."""
    return _strip_zero_width_chars(text)


def check_passive_v2_tiered_content(meta: Dict[str, Any]) -> List[Dict[str, str]]:
    """Delega pigramente a epistemic_firewall_rules.check_passive_v2_tiered_content."""
    from _internal.nk_common.epistemic_firewall_rules import check_passive_v2_tiered_content as _impl

    return _impl(meta)


def evaluate_epistemic_firewall_rules(
    text: str, mode: str = "auto", is_state_handoff: bool = False, is_brief_scope: bool = False
) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    """Delega pigramente a epistemic_firewall_rules.evaluate_epistemic_firewall_rules."""
    from _internal.nk_common.epistemic_firewall_rules import evaluate_epistemic_firewall_rules as _impl

    return _impl(text, mode=mode, is_state_handoff=is_state_handoff, is_brief_scope=is_brief_scope)


def extract_t12_scan_lines(text: str) -> Tuple[List[str], List[str]]:
    """Delega pigramente a epistemic_firewall_rules.extract_t12_scan_lines."""
    from _internal.nk_common.epistemic_firewall_rules import extract_t12_scan_lines as _impl

    return _impl(text)


def has_unprohibited_smuggle(line_s: str, prohibition_re: re.Pattern[str] = _PROHIBITION_LINE_RE) -> bool:
    """Delega pigramente a epistemic_firewall_rules.has_unprohibited_smuggle."""
    from _internal.nk_common.epistemic_firewall_rules import has_unprohibited_smuggle as _impl

    return _impl(line_s, prohibition_re=prohibition_re)


def evaluate_ap_rules(prompt: str, mode: str = "auto") -> Dict[str, Any]:
    """Delega pigramente a nk_common.prompt_linter_core.evaluate_ap_rules."""
    from _internal.nk_common.prompt_linter_core import evaluate_ap_rules as _impl

    return _impl(prompt, mode=mode)


def is_passive_state_handoff(raw_prompt: str) -> bool:
    """Verifica un handoff passivo V2 o T12 bloccando spoofing, fence aperti e ordini mutanti."""
    norm_text = strip_zero_width_chars(_normalize_input_text(raw_prompt)).strip()
    if not norm_text:
        return False
    low = norm_text.lower()
    if HANDOFF_V2_START_ACTIVE.lower() in low:
        return False
    if HANDOFF_V2_START_PASSIVE.lower() not in low and T12_START.lower() not in low:
        return False

    from _internal.nk_common.epistemic_firewall_rules import _AGENT_DIRECTIVE_CUE_RE, _CLAUSE_BREAK_RE, _DESTRUCTIVE_SHELL_RE

    fw_viols, fw_meta = evaluate_epistemic_firewall_rules(norm_text, mode="state-handoff", is_state_handoff=True)
    if fw_meta.get("unclosed_fence") or fw_viols:
        return False
    if fw_meta.get("v2_verified"):
        return str(fw_meta.get("v2_mode") or "").upper() == "PASSIVE_STANDBY" and not check_passive_v2_tiered_content(fw_meta)
    if fw_meta.get("is_v2_handoff") or HANDOFF_V2_START_PASSIVE.lower() in low or "handoff_v2:" in low or not fw_meta.get("t12_framing_valid"):
        return False
    if ("sha-256" in low or "sha256" in low) and not _SHA256_HEX64_RE.search(norm_text):
        return False

    strict_lines, neutral_lines = extract_t12_scan_lines(norm_text)
    for raw_line, is_neutral in [(ln, False) for ln in strict_lines] + [(ln, True) for ln in neutral_lines]:
        line_s = raw_line.strip()
        if not line_s:
            continue
        if (
            (not is_neutral and (_has_destructive_shell_command(line_s) or _DESTRUCTIVE_SHELL_RE.search(line_s)))
            or _HANDOFF_MUTATING_ORDER_RE.search(line_s)
            or has_unprohibited_smuggle(line_s, _PROHIBITION_LINE_RE)
        ):
            return False
        is_meta = bool(_T12_META_LINE_RE.search(line_s))
        for raw_clause in _CLAUSE_BREAK_RE.split(line_s):
            clause_s = raw_clause.strip()
            if not clause_s or _PROHIBITION_LINE_RE.search(clause_s):
                continue
            check_line = re.sub(r"\.staging\b", "staging_meta", clause_s, flags=re.IGNORECASE) if ".staging" in clause_s.lower() and is_meta else clause_s
            if _has_imperative_write_keyword(check_line):
                has_cue = bool(
                    _AGENT_DIRECTIVE_CUE_RE.search(clause_s)
                    or re.search(r"\b(?:subito|adesso|immediatamente|devi|dobbiamo|bisogna|occorre)\b", clause_s, re.IGNORECASE)
                    or (not is_meta and re.search(r"\b(?:il\s+file|i\s+file|il\s+codice|lo\s+script|i\s+test|nel\s+repo|in\s+\.staging)\b", clause_s, re.IGNORECASE))
                )
                if has_cue:
                    return False
    return True


def _is_anti_loop_confirmation(raw_text: str) -> bool:
    """Verifica conferme anti-loop procedi* <= 12 parole prive di blocker o metacaratteri shell."""
    text_low = (raw_text or "").strip().lower()
    if not text_low or len(text_low) > 256 or _has_destructive_shell_command(text_low):
        return False
    if any(meta in text_low for meta in _SHELL_META_EXEMPT_BLOCKERS) or re.search(r"[.!?\n]\s*\S", text_low):
        return False
    norm = _MULTI_SPACE_RE.sub(" ", _PUNCT_NORM_RE.sub(" ", text_low)).strip()
    if norm in _SHORT_CONFIRMATIONS:
        return True
    if any(phrase in norm for phrase in _COMPOSITE_CONFIRM_PHRASES):
        return False
    norm_words = norm.split()
    if len(norm_words) > 12:
        return False
    matches_prefix = (
        norm.startswith(_PLAN_CONFIRMATION_PREFIXES) or norm == "procedi" or norm.startswith("procedi ")
        or any(norm == p or norm.startswith(f"{p} ") for p in _ANTI_LOOP_EXEMPT_PREFIXES)
    )
    if not matches_prefix:
        return False
    if (
        any(w in _COMPOSITE_CONFIRM_BLOCKERS for w in norm_words)
        or any(w in _DESTRUCTIVE_OR_WRITE_EXEMPT_BLOCKERS for w in norm_words)
        or any(w in _TECHNICAL_TASK_EXEMPT_BLOCKERS for w in norm_words)
        or bool(_TASK_ACTION_BLOCKER_RE.search(norm))
        or _has_imperative_write_keyword(norm)
    ):
        return False
    return True


def _detect_prompt_role_conflicts(
    prompt_text: str, text_lower: Optional[str] = None, has_write_override: Optional[bool] = None
) -> List[str]:
    """Rileva conflitti di ruolo tra nodi Read-Only, Orchestratori e richieste di scrittura."""
    conflicts: List[str] = []
    if not prompt_text:
        return conflicts
    low = text_lower if text_lower is not None else prompt_text.lower()
    has_ro = [r for r, r_low in _READ_ONLY_ROLES_LOWER if r_low in low]
    if not has_ro and "opera come" not in low:
        return conflicts
    base_write = has_write_override if has_write_override is not None else _has_imperative_write_keyword(prompt_text)
    has_write = base_write or bool(_ROLE_CONFLICT_WRITE_RE.search(prompt_text))
    single_opera = _SINGLE_OPERA_RE.search(prompt_text) if "opera come" in low else None
    if single_opera:
        roles_str = single_opera.group(1)
        ro_in_opera = any(r in roles_str for r in _READ_ONLY_ROLES)
        orch_in_opera = any(r in roles_str for r in _ORCHESTRATOR_ROLES)
        if (ro_in_opera and orch_in_opera) or (ro_in_opera and has_write):
            conflicts.append(f"Role collapse detected in 'Opera come {roles_str}' with write instructions.")
    elif has_ro and has_write and "invoke_subagent" not in prompt_text:
        conflicts.append(f"Read-Only role ({', '.join(has_ro)}) combined with write intent without subagent delegation.")
    return conflicts


def _make_lint_violation(code: str, severity: str, msg: str, rule: str = "") -> Dict[str, str]:
    """Delega a nk_common.prompt_linter_rules._make_lint_violation."""
    from _internal.nk_common.prompt_linter_core import _make_lint_violation as _shared_make_lint_violation

    return _shared_make_lint_violation(code, severity, msg, rule=rule)


def lint_nk_prompt(prompt_text: str, mode: str = "auto") -> Dict[str, Any]:
    """Analizza un prompt generato per l'ambiente NK integrando AP-1..AP-13 e AP-14..AP-16."""
    res = evaluate_ap_rules(prompt_text, mode=mode)
    norm_mode = (mode or "auto").strip().lower()
    fw_viols, _ = evaluate_epistemic_firewall_rules(
        prompt_text or "", mode=norm_mode, is_state_handoff=(norm_mode == "state-handoff")
    )
    if fw_viols:
        existing = list(res.get("violations") or [])
        seen_codes = {str(v.get("code") or v.get("id") or "") for v in existing}
        for fv in fw_viols:
            fcode = str(fv.get("code") or fv.get("id") or "")
            if fcode and fcode not in seen_codes:
                existing.append(_make_lint_violation(
                    fcode, str(fv.get("severity") or "CRITICA"),
                    str(fv.get("message") or fv.get("msg") or fcode), rule=str(fv.get("rule") or ""),
                ))
                seen_codes.add(fcode)
        is_valid = len(existing) == 0
        res["violations"] = existing
        res["violations_count"] = len(existing)
        res["violation_count"] = len(existing)
        res["passed"] = is_valid
        res["valid"] = is_valid
    return res
