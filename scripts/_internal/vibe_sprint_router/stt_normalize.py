"""Normalizzazione STT, helper vocali, intent handoff, bypass gate, protocolli intrinseci, L0 e manifest loader."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import unpack_shard_intent_table as _unpack_shard_intent_table
from _internal.vibe_sprint_router.constants_core import (
    _ALL_ONBOARDING_TRIGGERS, _ANALYTICAL_INTERROGATIVE_PREFIXES, _BP_ANY_RE, _BP_DIRETTO_RE, _BP_RAW_RE,
    _CAMEL_GLUED_RE, _CODE_SPAN_RE, _DEFAULT_WORKSPACE_ROOT, _EXPLICIT_BYPASS_NEG_RES, _FIRST_WORD_RE,
    _MULTI_SPACE_RE, _NODE_SELECTIONS, _PUNCT_NORM_RE, _SALTA_GATE_RE,
    _SENT_SPLIT_RE, _SHELL_META_EXEMPT_BLOCKERS, _STT_CONFLICT_TOPIC_RES, _STT_CONSTRAINT_MODIFIER_START_RE,
    _STT_INDEPENDENT_ACTION_START_RE, _STT_PHONETIC_REPLACEMENTS,
    _VOICE_CORRECTION_PATTERNS, _VOICE_SELF_CORRECTION_MARKERS, _has_destructive_shell_command,
    _normalize_exact_stt_nkab, _normalize_explicit_mode, _normalize_input_text, _normalize_trigger_text,
    _parse_dashboard_selector, _strip_zero_width_chars, is_exact_stt_nkab,
)
from _internal.vibe_sprint_router.prompt_linter import (
    HANDOFF_V2_START_ACTIVE, HANDOFF_V2_START_PASSIVE, T12_START, _BRIEF_HEADER_PHASE_RE,
    _HANDOFF_MUTATING_ORDER_RE, _INTRINSIC_BOOST_KEYWORDS, _INTRINSIC_PLAN_KEYWORDS,
    _ROUTER_MANIFEST_CACHE, _TECH_CAMEL_ALLOWLIST, _has_imperative_write_keyword, _matches_kw_boundary,
)

_VOICE_TRIGGER_TOKENS: Tuple[str, ...] = ("scusa", "anzi", "meglio", "volevo", "praticamente", "cioè", "cioe")
_EXPLICIT_NEG_SELF_CORR_MARKERS: Tuple[str, ...] = ("anzi no", "anzi scusa", "scusa volevo dire", "scusami volevo dire", "cioè no", "cioe no")
_BYPASS_SHELL_METAS: Tuple[str, ...] = (";", "&&", "||", "`", "$(", "|")
_OUTBOUND_ANCHOR_BLOCK_MARKERS: Tuple[str, ...] = (
    "[nk-anchor:start:", "[handoff stato sessione nk-hub]", "passive_session_state_handoff", "handoff_v2:",
)


def __getattr__(name: str) -> Any:
    if name == "_OUTBOUND_CODE_EXCLUSION_RE":
        from _internal.nk_common.epistemic_firewall_rules import _OUTBOUND_CODE_EXCLUSION_RE
        return _OUTBOUND_CODE_EXCLUSION_RE
    if name == "_is_anti_loop_confirmation":
        from _internal.vibe_sprint_router.prompt_linter import _is_anti_loop_confirmation
        return _is_anti_loop_confirmation
    if name == "_safe_truncate_slice":
        from _internal.vibe_sprint_router.envelope_builder import _safe_truncate_slice
        return _safe_truncate_slice
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _mask_code_spans(text: str) -> Tuple[str, List[str]]:
    """Maschera gli span inline e fenced code con segnaposto reversibili."""
    if "`" not in text:
        return text, []
    code_spans: List[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        code_spans.append(match.group(0))
        return f"__NK_CODE_{len(code_spans) - 1}__"

    return _CODE_SPAN_RE.sub(_stash_code, text), code_spans


def _starts_with_analytical_word(text_low: str, check_prefix: bool = False) -> bool:
    """Rileva se il testo inizia con una parola interrogativa o analitica."""
    fw_m = _FIRST_WORD_RE.search(text_low[:64])
    return bool(fw_m and fw_m.group(0) in _ANALYTICAL_INTERROGATIVE_PREFIXES) or (
        check_prefix and text_low.startswith(_ANALYTICAL_INTERROGATIVE_PREFIXES)
    )


def _strip_voice_bypass_markers(masked: str) -> Tuple[str, bool]:
    """Estrae e rimuove i marcatori vocali di bypass (!diretto, !raw, salta gate)."""
    bypass_requested = False
    if "!diretto" in masked.lower() and _BP_DIRETTO_RE.search(masked):
        bypass_requested, masked = True, _BP_DIRETTO_RE.sub(" ", masked).strip()
    if "!raw" in masked.lower() and _BP_RAW_RE.search(masked):
        bypass_requested, masked = True, _BP_RAW_RE.sub(" ", masked).strip()
    masked_low = masked.lower()
    if "salta gate" in masked_low and not _starts_with_analytical_word(masked_low) and _SALTA_GATE_RE.search(masked):
        bypass_requested, masked = True, _SALTA_GATE_RE.sub(" ", masked).strip()
    return masked, bypass_requested


def _split_glued_camelcase(masked: str, voice_corrections: List[str], camelcase_splits: List[str]) -> str:
    """Separa i token CamelCase fusi dalla dettatura lasciando intatti i brand tecnici."""
    def _split_camel(match: re.Match[str]) -> str:
        orig = match.group(0)
        if orig.lower() in _TECH_CAMEL_ALLOWLIST:
            return orig
        rep = f"{match.group(1)} {match.group(2)}"
        camelcase_splits.append(f"{orig} -> {rep}")
        voice_corrections.append(f"{orig} -> {rep}")
        return rep

    return _CAMEL_GLUED_RE.sub(_split_camel, masked)


def _resolve_prefix_after_correction(prefix_sents: str, is_explicit_neg: bool, is_indep: bool, after_part: str) -> str:
    """Decide se conservare le frasi prefisso dopo un'auto-correzione vocale."""
    if not prefix_sents:
        return after_part
    if is_explicit_neg and is_indep and not _has_imperative_write_keyword(after_part) and _has_imperative_write_keyword(prefix_sents):
        return after_part
    return f"{prefix_sents} {after_part}".strip()


def _choose_self_corrected_text(marker: str, before_part: str, after_part: str, last_clause: str, prefix_sents: str) -> str:
    """Risolve la porzione testuale effettiva dopo un marcatore di auto-correzione."""
    is_indep = bool(_STT_INDEPENDENT_ACTION_START_RE.match(after_part))
    is_explicit_neg = marker in _EXPLICIT_NEG_SELF_CORR_MARKERS
    if not is_explicit_neg and _has_imperative_write_keyword(last_clause) and not _has_imperative_write_keyword(after_part):
        return f"{before_part} {after_part}".strip()
    if not after_part.split() or not (is_indep or len(last_clause.split()) <= 8):
        return f"{before_part} {after_part}".strip()
    return _resolve_prefix_after_correction(prefix_sents, is_explicit_neg, is_indep, after_part)


def _apply_constraint_modifier(before_part: str, after_part: str, voice_corrections: List[str]) -> str:
    """Preserva il soggetto rimuovendo eventuali clausole positive contraddette e annotando STT_CONFLICT."""
    cleaned_before = before_part
    for topic, neg_pat, pos_pat in _STT_CONFLICT_TOPIC_RES:
        if neg_pat.search(after_part) and pos_pat.search(cleaned_before):
            cleaned_before = pos_pat.sub(" ", cleaned_before).strip(" ,;:-")
            voice_corrections.append(f"STT_CONFLICT:{topic}")
    return f"{cleaned_before} {after_part}".strip()


def _apply_self_correction_marker(masked: str, marker: str, m_pat: re.Pattern[str], voice_corrections: List[str]) -> str:
    """Applica la regola di split su singolo marcatore di auto-correzione STT."""
    parts = m_pat.split(masked)
    if len(parts) < 2:
        return masked
    before_part, after_part = " ".join(parts[:-1]).strip(" ,;:-"), parts[-1].strip(" ,;:-")
    if not after_part:
        return masked
    if _STT_CONSTRAINT_MODIFIER_START_RE.match(after_part):
        voice_corrections.append(f"{marker} -> {after_part}")
        return _apply_constraint_modifier(before_part, after_part, voice_corrections)
    sent_parts = _SENT_SPLIT_RE.split(before_part)
    last_clause = sent_parts[-1].strip(" ,;:-.!?") if sent_parts else before_part
    voice_corrections.append(f"{last_clause or marker} -> {after_part}")
    return _choose_self_corrected_text(marker, before_part, after_part, last_clause, " ".join(sent_parts[:-1]).strip())


def _apply_phonetic_replacements(masked: str, voice_corrections: List[str]) -> str:
    """Corregge omofonie STT note preservando i code span gia mascherati."""
    low = masked.lower()
    if "disarm" not in low and "disworm" not in low:
        return masked
    for src_phrase, pat, target_phrase in _STT_PHONETIC_REPLACEMENTS:
        if pat.search(masked):
            masked = pat.sub(target_phrase, masked)
            voice_corrections.append(f"{src_phrase} -> {target_phrase}")
    return masked


def _apply_voice_corrections(masked: str, voice_corrections: List[str]) -> str:
    """Rimuove i filler vocali e applica le auto-correzioni STT in sequenza."""
    masked = _apply_phonetic_replacements(masked, voice_corrections)
    masked_low = masked.lower()
    if not any(tok in masked_low for tok in _VOICE_TRIGGER_TOKENS):
        return masked
    for marker, m_pat in _VOICE_CORRECTION_PATTERNS:
        if not m_pat.search(masked):
            continue
        if marker in _VOICE_SELF_CORRECTION_MARKERS:
            masked = _apply_self_correction_marker(masked, marker, m_pat, voice_corrections)
        else:
            voice_corrections.append(f"{marker} -> (rimosso filler vocale)")
            masked = m_pat.sub(" ", masked)
    return masked


def _is_safe_env_capsule(text: str, text_low: str) -> bool:
    """Verifica che il blocco <env_capsule> sia singolo e privo di ordini mutanti."""
    is_wrapped = text_low.startswith("<env_capsule>") and text_low.endswith("</env_capsule>")
    return is_wrapped and text_low.count("<env_capsule>") == 1 and text_low.count("</env_capsule>") == 1 and not _HANDOFF_MUTATING_ORDER_RE.search(text)


def _is_unsafe_bypass_prompt(text: str) -> bool:
    """Rileva condizioni di rischio che bloccano i token espliciti di bypass."""
    if len(text) > 1500 or len(_BRIEF_HEADER_PHASE_RE.findall(text)) > 1 or any(meta in text for meta in _BYPASS_SHELL_METAS):
        return True
    return _has_imperative_write_keyword(text) or bool(_HANDOFF_MUTATING_ORDER_RE.search(text))


def _check_explicit_bypass_toggle(text: str, text_low: str) -> Optional[bool]:
    """Valuta i toggle di bypass espliciti (!diretto, !raw, salta gate)."""
    if ("!diretto" in text_low or "!raw" in text_low) and _BP_ANY_RE.search(text_low):
        return not _is_unsafe_bypass_prompt(text)
    if _starts_with_analytical_word(text_low, check_prefix=True):
        return None
    for toggle_marker, neg_re in _EXPLICIT_BYPASS_NEG_RES:
        if toggle_marker in text_low and not neg_re.search(text_low):
            return not _is_unsafe_bypass_prompt(text)
    return None


def _is_exempt_short_trigger(text_low: str) -> bool:
    """Valuta selettori brevi, trigger onboarding e conferme anti-loop."""
    if len(text_low) > 256 or any(meta in text_low for meta in _SHELL_META_EXEMPT_BLOCKERS):
        return False
    norm = _MULTI_SPACE_RE.sub(" ", _PUNCT_NORM_RE.sub(" ", text_low)).strip()
    if norm in _NODE_SELECTIONS or _normalize_trigger_text(text_low) in _ALL_ONBOARDING_TRIGGERS or is_exact_stt_nkab(text_low):
        return True
    from _internal.vibe_sprint_router.prompt_linter import _is_anti_loop_confirmation
    return _is_anti_loop_confirmation(text_low)


def is_pure_onboarding_request(
    norm_prompt: str, files: Any = None, changed_lines: Any = None, explicit_mode: Any = None,
) -> bool:
    """True solo per trigger onboarding puri senza file, diff, meta-token shell o verbi di scrittura."""
    if files or changed_lines not in (None, 0):
        return False
    if explicit_mode is not None and _normalize_explicit_mode(str(explicit_mode)) != "mode_d":
        return False
    text = _strip_zero_width_chars(_normalize_input_text(norm_prompt)).strip()
    if not text or len(text) > 128 or any(tok in text for tok in (*_BYPASS_SHELL_METAS, "/", "\\", ">")):
        return False
    text_low = text.lower()
    if _has_destructive_shell_command(text) or _has_imperative_write_keyword(text_low):
        return False
    return _normalize_trigger_text(text_low) in _ALL_ONBOARDING_TRIGGERS or is_exact_stt_nkab(text)


def build_onboarding_state(
    cleaned_prompt: str, eval_text: str = "", *, compact: bool = False, ux_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Costruisce lo stato envelope O(1) BYPASSED per richieste pure di onboarding senza ADR/intake I/O."""
    text_v = (eval_text or cleaned_prompt or "Avvia ambiente NK Hub").strip()
    reqs = [f"R1: {text_v}"]
    if compact:
        out_of_scope, mirror = ["Read-Only"], f"{text_v[:48]} (mode_d/NK-Orchestrator)."
        opt_prompt = f"[L0:mode_d:NK-Orchestrator] {text_v[:64]} | {reqs[0]}"
    else:
        out_of_scope = ["Qualsiasi modifica ai file del repository (esecuzione 100% Read-Only)", "Esecuzione di commit transazionali 2PC", "Bypass L0_GATE_ONLY: topologia 2-Tier (max 32 tool diretti) e .staging/ + 2PC restano obbligatori"]
        mirror = f"Obiettivo: {text_v} (Modalita: mode_d, Skill: NK-Orchestrator, Sub-Agente: Orchestrator-Direct, Protocolli: INTRINSIC_GOAL, INTRINSIC_BOOST). Regolamento NK: opera in sola lettura (Mode D) e verifica le fonti."
        opt_prompt = f"[META-PROMPT L0 | Mode: mode_d | Skill: NK-Orchestrator | BypassScope: L0_GATE_ONLY]\nObiettivo ad alto livello: {text_v}\nRequisiti: {reqs[0]}\nProtocolli Intrinseci Auto-Attivati: INTRINSIC_GOAL, INTRINSIC_BOOST\nRegolamento NK: opera in sola lettura (Mode D) e verifica le fonti."
    return {
        "fsm_state": "BYPASSED", "bypassed": True, "bypass_reason": "ONBOARDING_BYPASS_VERIFIED", "standby_mode": False, "auto_bypass_eligible": True,
        "rec_mode": "mode_d", "primary_ag": "NK-Orchestrator", "matched_skills": ["NK-Orchestrator"], "native_sub": "Orchestrator-Direct",
        "intrinsic_protocols": ["INTRINSIC_GOAL", "INTRINSIC_BOOST"], "slash_equivalence": {"goal": True, "boost": True, "plan": False, "implementation": False},
        "requirements_r_ids": reqs, "role_conflicts": [], "tools_allowed": ["read_file", "send_message"],
        "out_of_scope": out_of_scope, "conceptual_mirror": mirror, "optimized_meta_prompt": opt_prompt,
        "classified_track": "CONTROL", "intent_track": "CONTROL", "rsi_profile": "code_rsi",
        "recommended_regime": "R0", "regime_rationale": "Read-only/Mode D (DOM-01, files=0)", "quota_impact": "LOW",
        "execution_lane": "DIRECT_RO", "adr_mode": "ADR_NONE", "effective_tier": "TIER_A", "adr_context_passive": "",
        "ux_mode": ux_mode if ux_mode in ("vibe", "pro") else "pro", "mission_kind": "M6_EXPLAIN_RO", "intake": None,
    }


def _try_onboarding_state(
    active_v2_payload: Any, norm_prompt: str, cleaned_prompt: str, files: Any, changed_lines: Any, explicit_mode: Any,
    *, compact: bool = False, ux_mode: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if active_v2_payload is not None or not is_pure_onboarding_request(norm_prompt, files, changed_lines, explicit_mode):
        return None
    return build_onboarding_state(cleaned_prompt, cleaned_prompt, compact=compact, ux_mode=ux_mode)


def strip_zero_width_chars(text: str) -> str:
    """Delega localmente senza importare epistemic_firewall_rules."""
    return _strip_zero_width_chars(text)


def detect_outbound_handoff_intent_fast(text: str) -> str | None:
    """Delega pigramente a epistemic_firewall_rules.detect_outbound_handoff_intent_fast."""
    from _internal.nk_common.epistemic_firewall_rules import detect_outbound_handoff_intent_fast as _impl
    return _impl(text)


def parse_verified_handoff_v2_wire(text: str) -> Optional[Dict[str, Any]]:
    """Delega pigramente a epistemic_firewall_rules.parse_verified_handoff_v2_wire."""
    from _internal.nk_common.epistemic_firewall_rules import parse_verified_handoff_v2_wire as _impl
    return _impl(text)


def is_passive_state_handoff(raw_prompt: str) -> bool:
    """Delega pigramente a prompt_linter.is_passive_state_handoff dopo fast marker guard."""
    norm_low = _strip_zero_width_chars(_normalize_input_text(raw_prompt)).strip().lower()
    if not norm_low or (HANDOFF_V2_START_PASSIVE.lower() not in norm_low and T12_START.lower() not in norm_low):
        return False
    from _internal.vibe_sprint_router.prompt_linter import is_passive_state_handoff as _impl
    return _impl(raw_prompt)


def is_passive_state_handoff_impl(self, raw_prompt: str) -> bool:
    """Restituisce True se il prompt contiene un marker di Passive Session State Handoff."""
    return is_passive_state_handoff(raw_prompt)


def _parse_v2_wire_if_marked(clean: str) -> Optional[Dict[str, Any]]:
    if not clean or not clean.startswith((HANDOFF_V2_START_PASSIVE, HANDOFF_V2_START_ACTIVE)):
        return None
    return parse_verified_handoff_v2_wire(clean)


def _has_outbound_handoff_blocker(clean: str) -> bool:
    if _has_destructive_shell_command(clean):
        return True
    low = clean.lower()
    if any(marker in low for marker in _OUTBOUND_ANCHOR_BLOCK_MARKERS):
        return True
    if is_passive_state_handoff(clean):
        return True
    return _parse_v2_wire_if_marked(clean) is not None


def detect_outbound_handoff_intent_impl(text: str) -> Optional[str]:
    clean = _strip_zero_width_chars(_normalize_input_text(text)).strip()
    if not clean or "handoff" not in clean.lower() or _has_outbound_handoff_blocker(clean):
        return None
    from _internal.nk_common.epistemic_firewall_rules import _OUTBOUND_CODE_EXCLUSION_RE

    if _OUTBOUND_CODE_EXCLUSION_RE.search(clean):
        return None
    return detect_outbound_handoff_intent_fast(clean)


def detect_active_continuation_handoff_impl(text: str) -> Optional[Dict[str, Any]]:
    clean = _strip_zero_width_chars(_normalize_input_text(text)).strip()
    parsed = _parse_v2_wire_if_marked(clean)
    if not isinstance(parsed, dict):
        return None
    payload = parsed.get("payload") if isinstance(parsed.get("payload"), dict) else {}
    mode_val = str(payload.get("handoff_mode") or parsed.get("mode") or "").upper()
    return parsed if mode_val == "ACTIVE_CONTINUATION" else None


def _detect_intrinsic_protocol_flags(text_low: str, rec_mode: str) -> Tuple[bool, bool, bool]:
    boost_active = rec_mode in ("mode_a", "mode_d") or any(_matches_kw_boundary(kw, text_low) for kw in _INTRINSIC_BOOST_KEYWORDS)
    plan_active = rec_mode in ("mode_a", "mode_b") or any(_matches_kw_boundary(kw, text_low) for kw in _INTRINSIC_PLAN_KEYWORDS)
    return True, boost_active, plan_active


def resolve_intrinsic_vibe_protocols_impl(self, prompt: str, recommended_mode: str = "mode_c") -> Dict[str, Any]:
    text = _strip_zero_width_chars(_normalize_input_text(prompt)).strip()
    if is_passive_state_handoff_impl(self, text) or detect_outbound_handoff_intent_impl(text) is not None:
        return {
            "intrinsic_protocols": [],
            "autonomous_slash_equivalence": {"goal": False, "boost": False, "plan": False, "implementation": False},
            "goal": False, "boost": False, "plan": False, "implementation": False, "recommended_mode": "mode_d",
        }
    rec_mode = _normalize_explicit_mode(recommended_mode) or (recommended_mode or "mode_c").strip().lower()
    goal_active, boost_active, plan_active = _detect_intrinsic_protocol_flags(text.lower(), rec_mode)
    protocols = [name for name, active in (("INTRINSIC_GOAL", goal_active), ("INTRINSIC_BOOST", boost_active), ("INTRINSIC_PLAN", plan_active)) if active]
    slash_equivalence: Dict[str, bool] = {"goal": goal_active, "boost": boost_active, "plan": plan_active, "implementation": plan_active}
    return {
        "intrinsic_protocols": protocols, "autonomous_slash_equivalence": slash_equivalence,
        "goal": goal_active, "boost": boost_active, "plan": plan_active,
        "implementation": plan_active, "recommended_mode": rec_mode,
    }


def _normalize_voice_stt_body(raw_prompt: str, text: str) -> Dict[str, Any]:
    masked, code_spans = _mask_code_spans(text)
    voice_corrections: List[str] = []
    camelcase_splits: List[str] = []
    masked, bypass_requested = _strip_voice_bypass_markers(masked)
    masked = _split_glued_camelcase(masked, voice_corrections, camelcase_splits)
    masked = _apply_voice_corrections(masked, voice_corrections)
    masked = _MULTI_SPACE_RE.sub(" ", masked).strip()
    for idx, span in enumerate(code_spans):
        masked = masked.replace(f"__NK_CODE_{idx}__", span)
    return {"raw_prompt": raw_prompt, "cleaned_prompt": masked, "voice_corrections_applied": voice_corrections, "camelcase_splits": camelcase_splits, "bypass_requested": bypass_requested}


def normalize_voice_stt_input_impl(self, raw_prompt: str) -> Dict[str, Any]:
    text = _normalize_input_text(raw_prompt).strip()
    if not text:
        return {"raw_prompt": raw_prompt or "", "cleaned_prompt": "", "voice_corrections_applied": [], "camelcase_splits": [], "bypass_requested": False}
    if exact_res := _normalize_exact_stt_nkab(raw_prompt, text):
        return exact_res
    return _normalize_voice_stt_body(raw_prompt, text)


def _is_handoff_or_selector_exempt(text: str, text_low: str) -> Optional[bool]:
    if "[nk-anchor:" in text_low:
        return is_passive_state_handoff(text)
    if detect_active_continuation_handoff_impl(text) is not None:
        return False
    if is_passive_state_handoff(text) or detect_outbound_handoff_intent_impl(text) is not None:
        return True
    return True if _parse_dashboard_selector(text) is not None else None


def is_gate_exempt_impl(self, raw_prompt: str) -> bool:
    text = _strip_zero_width_chars(_normalize_input_text(raw_prompt)).strip()
    if not text:
        return True
    if _has_destructive_shell_command(text):
        return False
    text_low = text.lower()
    if (handoff_res := _is_handoff_or_selector_exempt(text, text_low)) is not None:
        return handoff_res
    if _is_safe_env_capsule(text, text_low):
        return True
    if (toggle_res := _check_explicit_bypass_toggle(text, text_low)) is not None:
        return toggle_res
    return _is_exempt_short_trigger(text_low)


def _resolve_markdown_protocols(envelope: Dict[str, Any]) -> str:
    if envelope.get("standby_mode"):
        return "NONE (STATE_HANDOFF_STANDBY)"
    if envelope.get("bypass_reason") == "EXECUTE_HANDOFF_SERIALIZE":
        return "NONE (EXECUTE_HANDOFF_SERIALIZE)"
    return ", ".join(envelope.get("intrinsic_protocols") or ()) or "INTRINSIC_GOAL"


def _join_envelope_list(envelope: Dict[str, Any], key: str, empty_label: str) -> str:
    items = envelope.get(key)
    return "; ".join(items) if items else empty_label


def _format_bypassed_l0_markdown(
    brief_id: str, fsm_state: str, intent_hash: str, mirror: str, reqs: List[str],
    rec_mode: str, primary_ag: str, native_sub: str, protos: str, out_scope: str, ambiguities: str,
    execution_lane: Optional[str] = None, adr_mode: Optional[str] = None, effective_tier: Optional[str] = None,
    adr_context_passive: str = "",
) -> str:
    """Formatta il blocco compatto L0 per lo stato BYPASSED con troncamento quote/Unicode-safe."""
    from _internal.vibe_sprint_router.envelope_builder import _safe_truncate_slice

    lines = [
        "### 🧭 [LIVELLO 0: SUPER META-PROMPT & INTENT BRIEF GATE]",
        f"- **Brief ID:** `{brief_id}` | **Stato FSM:** `{fsm_state}` | **Hash:** `{intent_hash[:12]}`",
        f"- **1. Intenzione:** {_safe_truncate_slice(mirror, 160)} ({reqs[0] if reqs else 'R1'})",
        f"- **2. Come Farlo:** `{rec_mode}` | **Skill:** `{primary_ag}` | **Sub-Agente:** `{native_sub}` | **Protocolli:** `{protos}`",
        f"- **3. Regole e Perimetro:** {_safe_truncate_slice(out_scope, 120)} | **Ambiguità:** {ambiguities}",
    ]
    if execution_lane or adr_mode or effective_tier:
        lines.append(f"- **Lane Operativa:** `{execution_lane or 'ORCHESTRATED'}` | **ADR Mode:** `{adr_mode or 'ADR_NONE'}` | **Tier:** `{effective_tier or 'TIER_A'}`")
    if adr_context_passive:
        lines.append(f"- **Contesto ADR (Solo Dati Passivi):**\n{adr_context_passive}")
    return "\n".join(lines)


def _format_regime_lines(
    regime: Optional[str], quota_impact: Optional[str], regime_rationale: Optional[str],
    execution_lane: Optional[str] = None, adr_mode: Optional[str] = None, effective_tier: Optional[str] = None,
) -> List[str]:
    lines: List[str] = []
    if regime:
        lines.append(f"- **Regime Auto-Selezionato:** `{regime}` | **Impatto Quota:** `{quota_impact or 'LOW'}` ({regime_rationale or 'Auto-selected'})")
    if execution_lane or adr_mode or effective_tier:
        lines.append(f"- **Lane Operativa:** `{execution_lane or 'ORCHESTRATED'}` | **ADR Mode:** `{adr_mode or 'ADR_NONE'}` | **Tier:** `{effective_tier or 'TIER_A'}`")
    return lines


def _format_full_l0_markdown(
    brief_id: str, fsm_state: str, intent_hash: str, mirror: str, reqs: List[str], voice_corrs: str,
    rec_mode: str, primary_ag: str, native_sub: str, protos: str, out_scope: str, ambiguities: str,
    regime: Optional[str] = None, quota_impact: Optional[str] = None, regime_rationale: Optional[str] = None,
    execution_lane: Optional[str] = None, adr_mode: Optional[str] = None, effective_tier: Optional[str] = None,
    adr_context_passive: str = "",
) -> str:
    req_lines = [f"  * {r}" for r in reqs] if reqs else ["  * R1: Eseguire il task richiesto"]
    lines = [
        "### 🧭 [LIVELLO 0: SUPER META-PROMPT & INTENT BRIEF GATE]",
        f"- **Brief ID:** `{brief_id}` | **Stato FSM:** `{fsm_state}`",
        f"- **Intent Hash SHA-256:** `{intent_hash}`",
        "- **1. Intenzione:**",
        f"- **Specchio Concettuale (Meta-Prompt Integrato):** {mirror}",
        "- **Requisiti Tracciabili (R1..Rn):**", *req_lines,
        f"- **Correzioni vocali recepite:** {voice_corrs}",
        "- **2. Come Farlo:**",
        f"- **Modalità Consigliata:** `{rec_mode}` | **Skill:** `{primary_ag}` | **Sub-Agente:** `{native_sub}`",
        *_format_regime_lines(regime, quota_impact, regime_rationale, execution_lane, adr_mode, effective_tier),
        f"- **Protocolli Intrinseci Auto-Attivati:** `{protos}`",
        "- **Flusso Post-Conferma L0:** 1) Creazione Brief in `nk_genome/` e `implementation_plan.md` confermato dall'utente (`RequestFeedback: true`) -> 2) Delega scrittura codice ai Builder in `.staging/` -> 3) Audit RSI e Commit 2PC.",
        "- **3. Regole e Perimetro:**",
        f"- **Fuori ambito:** {out_scope}",
        f"- **Ambiguità rilevate:** {ambiguities}",
        "- **Divieto 4° Blocco ([NO-RAW-META-PROMPT]):** Vietato stampare il campo interno optimized_meta_prompt ([META-PROMPT L0]) come 4° blocco separato; le intenzioni sono già integrate nei 3 passaggi.",
    ]
    if adr_context_passive:
        lines.append(f"- **Contesto ADR (Solo Dati Passivi):**\n{adr_context_passive}")
    if fsm_state == "AWAIT_CONFIRM":
        lines.append("- **Stop Pre-Esecuzione (`AWAIT_CONFIRM`):** Fermati subito dopo questo specchio e invoca `ask_question`. Vietato eseguire il task prima della conferma utente e vietato posticipare il Gate L0 a fine task.")
    lines.append("- [MANDATORY-VISIBLE-L0]: Mostra obbligatoriamente questo blocco nel campo content della risposta PRIMA o INSIEME a ask_question (vietato content_len=0).")
    return "\n".join(lines)


def format_meta_prompt_markdown_impl(self, envelope: Dict[str, Any]) -> str:
    from _internal.vibe_sprint_router.vibe_presenter import is_vibe_flag_enabled, render_vibe_l0_markdown

    if envelope.get("ux_mode") == "vibe" and is_vibe_flag_enabled("presenter_enabled", ws := getattr(self, "workspace_root", None)):
        return render_vibe_l0_markdown(envelope, workspace_root=ws)
    brief_id, fsm_state = str(envelope.get("brief_id", "IB-UNKNOWN")), str(envelope.get("fsm_state", "AWAIT_CONFIRM"))
    rec_mode, primary_ag = str(envelope.get("recommended_mode", "mode_c")), str(envelope.get("primary_agent", "NK-Python-Async-Builder"))
    native_sub, protos = str(envelope.get("native_subagent", "NK-Builder-Agent")), _resolve_markdown_protocols(envelope)
    intent_hash, mirror = str(envelope.get("intent_hash_sha256", "")), str(envelope.get("conceptual_mirror", ""))
    reqs = list(envelope.get("requirements_r_ids") or ())
    voice_corrs = _join_envelope_list(envelope, "voice_corrections_applied", "Nessuna")
    out_scope = _join_envelope_list(envelope, "out_of_scope", "Nessuno")
    ambiguities = _join_envelope_list(envelope, "ambiguities", "Nessuna")
    ex_lane, adr_m, eff_t = envelope.get("execution_lane"), envelope.get("adr_mode"), envelope.get("effective_tier")
    adr_ctx = str(envelope.get("adr_context_passive") or "").strip()
    if fsm_state == "BYPASSED":
        return _format_bypassed_l0_markdown(
            brief_id, fsm_state, intent_hash, mirror, reqs, rec_mode, primary_ag, native_sub, protos, out_scope, ambiguities,
            execution_lane=ex_lane, adr_mode=adr_m, effective_tier=eff_t, adr_context_passive=adr_ctx,
        )
    return _format_full_l0_markdown(
        brief_id, fsm_state, intent_hash, mirror, reqs, voice_corrs, rec_mode, primary_ag, native_sub, protos, out_scope, ambiguities,
        regime=envelope.get("recommended_regime"), quota_impact=envelope.get("quota_impact"), regime_rationale=envelope.get("regime_rationale"),
        execution_lane=ex_lane, adr_mode=adr_m, effective_tier=eff_t, adr_context_passive=adr_ctx,
    )


def _resolve_shard_file_path(base_dir: Path, rel_path: str) -> Optional[Path]:
    """Risolve uno shard JSON in base_dir con fallback su nk_genome di produzione."""
    shard_file = base_dir / str(rel_path)
    if shard_file.is_file():
        return shard_file
    prod_genome_dir = next((anc.parent / "nk_genome" for anc in base_dir.parents if anc.name == ".staging"), None)
    if prod_genome_dir is not None and (alt_file := prod_genome_dir / str(rel_path)).is_file():
        return alt_file
    return None


def _merge_single_shard_into(
    shard_id: str, sdata: Dict[str, Any], slim_data: Dict[str, Any],
    domains_out: Dict[str, Dict[str, Any]], skills_out: Dict[str, Dict[str, Any]],
    scripts_out: Dict[str, Dict[str, Any]], dispatch_out: Dict[str, Dict[str, Any]],
) -> None:
    unpacked_intents = _unpack_shard_intent_table(sdata.get("intent_dispatch_table", {}))
    dom_obj = sdata.get("domain")
    dom_id = str(dom_obj.get("domain_id") or shard_id) if isinstance(dom_obj, dict) else shard_id
    dom_name = str(dom_obj.get("name", "")) if isinstance(dom_obj, dict) else str(slim_data.get("domains", {}).get(dom_id, {}).get("name", ""))
    dom_primary = str(dom_obj.get("primary_skill", "")) if isinstance(dom_obj, dict) else ""
    if isinstance(dom_obj, dict):
        domains_out[dom_id] = {**dom_obj, "keywords": list(dict.fromkeys(list(dom_obj.get("keywords", [])) + list(unpacked_intents.keys())))}
    for sk_name, sk_meta in sdata.get("skills_index", {}).items():
        if isinstance(sk_meta, dict):
            skills_out[sk_name] = {"name": sk_name, "domain_id": dom_id, "domain_name": dom_name, "sector": sk_meta.get("sector", dom_name), **sk_meta}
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


def _rehydrate_router_manifest_shards(manifest_path: Path, slim_data: Dict[str, Any]) -> Dict[str, Any]:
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
        if shard_id in ("DOM-00", "DOM-06") or (shard_file := _resolve_shard_file_path(base_dir, str(rel_path))) is None:
            continue
        try:
            sdata = json.loads(shard_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(sdata, dict):
            _merge_single_shard_into(shard_id, sdata, slim_data, domains_out, skills_out, scripts_out, dispatch_out)
    for key, val in (("domains", domains_out), ("skills_index", skills_out), ("scripts_index", scripts_out), ("intent_dispatch_table", dispatch_out)):
        if val:
            merged[key] = val
    return merged


def load_registry_manifest_impl(self: Any) -> Dict[str, Any]:
    """Carica nk_registry_manifest.json da staging o root con cache statica O(1) e shard."""
    candidates = (
        self.staging_dir / "nk_genome" / "nk_registry_manifest.json",
        self.workspace_root / "nk_genome" / "nk_registry_manifest.json",
        _DEFAULT_WORKSPACE_ROOT / ".staging" / "nk_genome" / "nk_registry_manifest.json",
        _DEFAULT_WORKSPACE_ROOT / "nk_genome" / "nk_registry_manifest.json",
    )
    for cand in candidates:
        if not (cand.exists() and cand.is_file()):
            continue
        try:
            st = cand.stat()
            key = str(cand)
            if (cached := _ROUTER_MANIFEST_CACHE.get(key)) is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                return cached[2]
            data = json.loads(cand.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if "shards" in data:
                    data = _rehydrate_router_manifest_shards(cand, data)
                _ROUTER_MANIFEST_CACHE[key] = (st.st_mtime_ns, st.st_size, data)
                return data
        except (OSError, ValueError, TypeError):
            continue
    return {}
