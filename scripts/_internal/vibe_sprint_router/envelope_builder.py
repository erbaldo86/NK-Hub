"""Costruttore della busta L0 MetaPromptGateContract con validazione contrattuale pure-stdlib e Pydantic."""

from __future__ import annotations

import hashlib
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from _internal.vibe_sprint_router import constants_core as _cc
from _internal.vibe_sprint_router.constants_core import _CLAUSE_SPLIT_RE  # noqa: F401
from _internal.vibe_sprint_router.constants_core import (
    _get_ipc_contracts,
    _normalize_explicit_mode,
    _normalize_input_text,
    _strip_zero_width_chars,
)
from _internal.vibe_sprint_router.envelope_renderers import _BULLET_NUM_DETECT_RE, _BULLET_NUM_SPLIT_RE, _MAX_REQUIREMENT_CLAUSES, _REQ_INLINE_DETECT_RE, _REQ_INLINE_SPLIT_RE, _REQ_PREFIX_RE, _VALID_CID_RE, _valid_cid_token  # noqa: F401
from _internal.vibe_sprint_router.envelope_renderers import (
    _active_v2_fallback_text,
    _extract_active_v2_requirements,
    _render_standard_envelope_texts,
    _resolve_cid,
    _split_requirement_clauses,
)
from _internal.vibe_sprint_router.stt_normalize import detect_active_continuation_handoff_impl, detect_outbound_handoff_intent_impl
from _internal.vibe_sprint_router.write_intent import _has_destructive_shell_command, _has_imperative_write_keyword


def strip_zero_width_chars(text: str) -> str:
    """Delega pigramente senza importare epistemic_firewall_rules."""
    return _strip_zero_width_chars(text)


def is_passive_state_handoff(raw_prompt: str) -> bool:
    """Delega pigramente a prompt_linter.is_passive_state_handoff."""
    from _internal.vibe_sprint_router.prompt_linter import is_passive_state_handoff as _impl

    return _impl(raw_prompt)

_SLASH_NONE: Dict[str, bool] = {"goal": False, "boost": False, "plan": False, "implementation": False}
_VALID_FSM = frozenset(("IDLE", "REFINE", "AWAIT_CONFIRM", "CONFIRMED", "BYPASSED"))
_VALID_GATE_MODES = frozenset(("CONFIRM", "ECHO", "OFF", "BYPASS", "SINGLE_GATE_MODE_D"))
_VALID_SCOPES = frozenset(("NONE", "L0_GATE_ONLY", "STATE_HANDOFF_STANDBY", "EXECUTE_HANDOFF_SERIALIZE"))
_VALID_EXEC_MODES = frozenset(("mode_a", "mode_b", "mode_c", "mode_d", "verify"))
_VALID_TRACKS = frozenset(("IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"))
_VALID_REGIMES = frozenset(("R0", "R1", "R2", "R3", "R4"))
_VALID_QUOTA_IMPACTS = frozenset(("LOW", "MEDIUM", "HIGH"))
_CONTRACT_ALLOWED_KEYS = frozenset((
    "brief_id", "fsm_state", "gate_mode", "enabled", "bypassed", "bypass_reason", "bypass_scope",
    "auto_bypass_eligible", "standby_mode", "conceptual_mirror", "optimized_meta_prompt",
    "requirements_r_ids", "voice_corrections_applied", "out_of_scope", "ambiguities",
    "recommended_mode", "primary_agent", "matched_skills", "native_subagent", "tools_allowed",
    "intrinsic_protocols", "autonomous_slash_equivalence", "intent_hash_sha256", "ttl_seconds",
    "classified_track", "intent_track", "rsi_profile", "mission_brief_pointer",
    "recommended_regime", "regime_rationale", "quota_impact",
))

_CONTRACT_BOOL_FIELDS = ("enabled", "bypassed", "auto_bypass_eligible", "standby_mode")
_CONTRACT_STR_FIELDS = ("brief_id", "conceptual_mirror", "optimized_meta_prompt", "primary_agent", "native_subagent", "intent_hash_sha256")
_CONTRACT_LIST_STR_FIELDS = ("requirements_r_ids", "voice_corrections_applied", "out_of_scope", "ambiguities", "tools_allowed", "intrinsic_protocols")
_CONTRACT_ENUM_RULES = (
    ("fsm_state", _VALID_FSM),
    ("gate_mode", _VALID_GATE_MODES),
    ("bypass_scope", _VALID_SCOPES),
    ("recommended_mode", _VALID_EXEC_MODES),
)


def _is_str_list(val: Any) -> bool:
    return isinstance(val, list) and all(isinstance(x, str) for x in val)


def _validate_contract_scalar_and_list_fields(payload: Dict[str, Any]) -> None:
    """Valida in pure stdlib campi enum, booleani, stringhe e liste di MetaPromptGateContract."""
    for ek, allowed in _CONTRACT_ENUM_RULES:
        if payload.get(ek) not in allowed:
            raise ValueError(f"Invalid {ek} in MetaPromptGateContract payload")
    for bk in _CONTRACT_BOOL_FIELDS:
        if not isinstance(payload.get(bk), bool):
            raise ValueError(f"MetaPromptGateContract field {bk!r} must be bool")
    for sk in _CONTRACT_STR_FIELDS:
        if not isinstance(payload.get(sk), str):
            raise ValueError(f"MetaPromptGateContract field {sk!r} must be str")
    for lk in _CONTRACT_LIST_STR_FIELDS:
        if not _is_str_list(payload.get(lk)):
            raise ValueError(f"MetaPromptGateContract field {lk!r} must be list[str]")


def _validate_regime_and_quota(payload: Dict[str, Any]) -> None:
    if payload.get("recommended_regime") is not None and payload.get("recommended_regime") not in _VALID_REGIMES:
        raise ValueError("MetaPromptGateContract field 'recommended_regime' invalid regime")
    if payload.get("quota_impact") is not None and payload.get("quota_impact") not in _VALID_QUOTA_IMPACTS:
        raise ValueError("MetaPromptGateContract field 'quota_impact' invalid quota impact")


def _validate_optional_contract_fields(payload: Dict[str, Any]) -> None:
    """Valida i campi opzionali di MetaPromptGateContract solo se presenti e non-None."""
    for trk_k in ("classified_track", "intent_track"):
        if payload.get(trk_k) is not None and payload.get(trk_k) not in _VALID_TRACKS:
            raise ValueError(f"MetaPromptGateContract field {trk_k!r} invalid track")
    if payload.get("matched_skills") is not None and not _is_str_list(payload.get("matched_skills")):
        raise ValueError("MetaPromptGateContract field 'matched_skills' must be list[str]")
    for opt_str_k in ("mission_brief_pointer", "rsi_profile", "regime_rationale"):
        if payload.get(opt_str_k) is not None and not isinstance(payload.get(opt_str_k), str):
            raise ValueError(f"MetaPromptGateContract field {opt_str_k!r} must be str or None")
    _validate_regime_and_quota(payload)


def _validate_meta_prompt_gate_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Valida in pure stdlib tutti i vincoli di MetaPromptGateContract senza caricare pydantic su CLI fast-path."""
    unknown = set(payload) - _CONTRACT_ALLOWED_KEYS
    if unknown:
        raise ValueError(f"MetaPromptGateContract extra fields forbidden: {sorted(unknown)}")
    _validate_contract_scalar_and_list_fields(payload)
    sl = payload.get("autonomous_slash_equivalence")
    if not isinstance(sl, dict) or not all(isinstance(k, str) and isinstance(v, bool) for k, v in sl.items()):
        raise ValueError("MetaPromptGateContract field 'autonomous_slash_equivalence' must be dict[str, bool]")
    ttl = payload.get("ttl_seconds")
    if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 60:
        raise ValueError("MetaPromptGateContract field 'ttl_seconds' must be int >= 60")
    _validate_optional_contract_fields(payload)
    return dict(payload)


def _build_outbound_handoff_state(outbound_mode: str, conversation_id: Optional[str]) -> Dict[str, Any]:
    cid = _resolve_cid(conversation_id)
    cid_flag = f" --conversation-id {cid}" if cid else ""
    handoff_cmd = f"python -B -u NK_Hub/scripts/nk_session_handoff.py --serialize --ecosystem-scan --mode {outbound_mode}{cid_flag}"
    return {
        "fsm_state": "BYPASSED", "bypassed": True, "bypass_reason": "EXECUTE_HANDOFF_SERIALIZE",
        "standby_mode": False, "auto_bypass_eligible": False, "rec_mode": "mode_d",
        "primary_ag": "NK-Scribe-Memory", "matched_skills": ["NK-Scribe-Memory"], "native_sub": "NK-Scribe-Agent",
        "intrinsic_protocols": [], "slash_equivalence": dict(_SLASH_NONE),
        "requirements_r_ids": [], "role_conflicts": [], "tools_allowed": ["run_command", "read_file"],
        "classified_track": "CONTROL", "intent_track": "CONTROL", "rsi_profile": "code_rsi",
        "recommended_regime": "R0", "regime_rationale": "Read-only outbound handoff serialization", "quota_impact": "LOW",
        "out_of_scope": ["Modifica codice applicativo o piano task (solo serializzazione handoff in sola lettura)"],
        "conceptual_mirror": f"{handoff_cmd} | EXECUTE_HANDOFF_SERIALIZE ({outbound_mode})",
        "optimized_meta_prompt": f"[META-PROMPT L0 | Mode: mode_d | Skill: NK-Scribe-Memory | BypassScope: EXECUTE_HANDOFF_SERIALIZE]\nComando: {handoff_cmd}\nProtocolli Intrinseci Auto-Attivati: NONE\nDirettiva: esegui subito il comando di serializzazione handoff e restituisci l'envelope verificato.",
    }


def _build_standby_handoff_state() -> Dict[str, Any]:
    return {
        "fsm_state": "BYPASSED", "bypassed": True, "bypass_reason": "STATE_HANDOFF_STANDBY",
        "standby_mode": True, "auto_bypass_eligible": False, "rec_mode": "mode_d",
        "primary_ag": "NK-Orchestrator", "matched_skills": ["NK-Orchestrator"], "native_sub": "Orchestrator-Direct",
        "intrinsic_protocols": [], "slash_equivalence": dict(_SLASH_NONE),
        "requirements_r_ids": [], "role_conflicts": [], "tools_allowed": ["read_file"],
        "classified_track": "CONTROL", "intent_track": "CONTROL", "rsi_profile": "code_rsi",
        "recommended_regime": "R0", "regime_rationale": "Passive standby handoff read-only", "quota_impact": "LOW",
        "out_of_scope": [
            "Qualsiasi modifica ai file del repository (acquisizione stato 100% Read-Only)",
            "Attivazione autonoma di INTRINSIC_GOAL, INTRINSIC_PLAN, implementation_plan.md o ask_question prescrittivi",
        ],
        "conceptual_mirror": "STATE_HANDOFF_STANDBY: acquisizione passiva dello stato della sessione precedente in sola lettura, divieto di proporre task autonomi o attivare implementation_plan.md, attesa in STANDBY delle decisioni dell'utente.",
        "optimized_meta_prompt": "[META-PROMPT L0 | Mode: mode_d | Skill: NK-Orchestrator | BypassScope: STATE_HANDOFF_STANDBY]\nStato: STATE_HANDOFF_STANDBY (Passive Session State Handoff).\nProtocolli Intrinseci Auto-Attivati: NONE\nDirettiva: acquisisci lo stato verificato e rimani in STANDBY.",
    }


def _resolve_stt_and_outbound(self: Any, prompt: str, norm_prompt: str, is_handoff_standby: bool, active_v2_payload: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], str, Optional[str]]:
    if is_handoff_standby or active_v2_payload is not None:
        stt_info: Dict[str, Any] = {"raw_prompt": prompt or "", "cleaned_prompt": norm_prompt.strip(), "voice_corrections_applied": [], "camelcase_splits": [], "bypass_requested": False}
        return stt_info, stt_info["cleaned_prompt"], None
    stt_info = self.normalize_voice_stt_input(norm_prompt)
    cleaned_prompt = stt_info["cleaned_prompt"] or norm_prompt.strip()
    outbound_mode = None if _has_destructive_shell_command(norm_prompt) else detect_outbound_handoff_intent_impl(cleaned_prompt)
    return stt_info, cleaned_prompt, outbound_mode


def _prepare_eval_text_and_reqs(active_v2_payload: Optional[Dict[str, Any]], cleaned_prompt: str) -> Tuple[bool, List[str], str]:
    if active_v2_payload is None:
        raw_clauses = _split_requirement_clauses(cleaned_prompt)
        return False, [f"R{idx}: {clause}" for idx, clause in enumerate(raw_clauses, start=1)], cleaned_prompt
    requirements_r_ids = _extract_active_v2_requirements(active_v2_payload)
    inner_v2 = active_v2_payload.get("payload") if isinstance(active_v2_payload.get("payload"), dict) else active_v2_payload
    has_reqs = bool(inner_v2.get("requirements") or active_v2_payload.get("requirements"))
    reqs_joined = "; ".join(requirements_r_ids).strip()
    eval_text = reqs_joined if (has_reqs and reqs_joined) else _active_v2_fallback_text(active_v2_payload, inner_v2, reqs_joined)
    return True, requirements_r_ids, eval_text


def _is_prompt_gate_exempt_for_envelope(self: Any, norm_prompt: str, cleaned_prompt: str, stt_info: Dict[str, Any]) -> bool:
    if self.is_gate_exempt(norm_prompt):
        return True
    if not stt_info.get("bypass_requested") or "[nk-anchor:" in norm_prompt.lower() or _has_destructive_shell_command(norm_prompt):
        return False
    return bool(self.is_gate_exempt(f"!diretto {cleaned_prompt}"))


def _is_auto_bypass_eligible(classified_mode: str, rec_mode: str, intent: Dict[str, Any], files: Optional[List[str]], changed_lines: Optional[int], eval_text: str) -> bool:
    if classified_mode != "mode_d" or rec_mode != "mode_d":
        return False
    if intent.get("read_only") is not True or bool(files) or changed_lines not in (None, 0):
        return False
    return not _has_imperative_write_keyword(eval_text) and not _has_destructive_shell_command(eval_text)


def _resolve_standard_gate_state(
    self: Any, norm_prompt: str, cleaned_prompt: str, stt_info: Dict[str, Any], gate_enabled: bool,
    effective_mode: str, auto_bypass_readonly: bool, classified_mode: str, rec_mode: str,
    intent: Dict[str, Any], eval_text: str, files: Optional[List[str]], changed_lines: Optional[int],
) -> Tuple[bool, str, Optional[str], str, bool, List[str]]:
    exempt = _is_prompt_gate_exempt_for_envelope(self, norm_prompt, cleaned_prompt, stt_info)
    bypassed = bool(exempt or (not gate_enabled) or effective_mode in ("OFF", "BYPASS"))
    fsm_state = "BYPASSED" if bypassed else ("CONFIRMED" if effective_mode == "ECHO" else "AWAIT_CONFIRM")
    bypass_reason: Optional[str] = None
    auto_bypass_eligible = _is_auto_bypass_eligible(classified_mode, rec_mode, intent, files, changed_lines, eval_text)
    if auto_bypass_readonly and auto_bypass_eligible and fsm_state == "AWAIT_CONFIRM":
        fsm_state, bypassed, bypass_reason, effective_mode = "BYPASSED", True, "READONLY_MODE_D_BYPASS", "SINGLE_GATE_MODE_D"
    return bypassed, fsm_state, bypass_reason, effective_mode, auto_bypass_eligible, list(map(str, intent.get("tools_allowed") or ()))


def _resolve_matched_skills(intent: Dict[str, Any], primary_ag: str) -> List[str]:
    """Estrae la lista non vuota di skill abbinate dal dizionario intento."""
    raw = intent.get("matched_skills") or ()
    out = [str(s) for s in raw if str(s)]
    return out or [primary_ag]


def _resolve_protocols_and_gate_flags(
    self: Any, is_active_v2: bool, cleaned_prompt: str, eval_text: str, rec_mode: str,
    norm_prompt: str, stt_info: Dict[str, Any], gate_enabled: bool, effective_mode: str,
    auto_bypass_readonly: bool, classified_mode: str, intent: Dict[str, Any],
    files: Optional[List[str]], changed_lines: Optional[int],
) -> Tuple[List[str], Dict[str, bool], bool, str, Optional[str], str, bool, List[str]]:
    from _internal.vibe_sprint_router.prompt_linter import _is_anti_loop_confirmation

    intrinsic_info = self.resolve_intrinsic_vibe_protocols(eval_text, recommended_mode=rec_mode)
    protos, slash_eq = list(intrinsic_info["intrinsic_protocols"]), dict(intrinsic_info["autonomous_slash_equivalence"])
    if not is_active_v2 and _is_anti_loop_confirmation(cleaned_prompt) and "INTRINSIC_PLAN" not in protos:
        protos.append("INTRINSIC_PLAN")
        slash_eq["plan"], slash_eq["implementation"] = True, True
    if is_active_v2:
        return protos, slash_eq, False, "AWAIT_CONFIRM", None, "CONFIRM", False, ["read_file", "ask_question"]
    bypassed, fsm_state, bypass_reason, eff_mode, auto_bp, tools = _resolve_standard_gate_state(
        self, norm_prompt, cleaned_prompt, stt_info, gate_enabled, effective_mode,
        auto_bypass_readonly, classified_mode, rec_mode, intent, eval_text, files, changed_lines,
    )
    return protos, slash_eq, bypassed, fsm_state, bypass_reason, eff_mode, auto_bp, tools


def _build_standard_envelope_state(
    self: Any, norm_prompt: str, cleaned_prompt: str, stt_info: Dict[str, Any],
    active_v2_payload: Optional[Dict[str, Any]], gate_enabled: bool, effective_mode: str,
    explicit_mode: Optional[str], mode: Optional[str], files: Optional[List[str]],
    changed_lines: Optional[int], compact: bool, auto_bypass_readonly: bool,
) -> Tuple[Dict[str, Any], str]:
    from _internal.vibe_sprint_router.prompt_linter import _detect_prompt_role_conflicts

    is_active_v2, requirements_r_ids, eval_text = _prepare_eval_text_and_reqs(active_v2_payload, cleaned_prompt)
    intent = self.classify_prompt_intent(eval_text, mode=mode, files=files, changed_lines=changed_lines)
    role_conflicts = [] if is_active_v2 else _detect_prompt_role_conflicts(norm_prompt)
    classified_mode = str(intent.get("recommended_mode", "mode_c"))
    rec_mode = explicit_mode or classified_mode
    primary_ag, native_sub = str(intent.get("primary_agent", "NK-Python-Async-Builder")), str(intent.get("native_subagent", "NK-Builder-Agent"))
    protos, slash_eq, bypassed, fsm_state, bypass_reason, eff_mode, auto_bp, tools = _resolve_protocols_and_gate_flags(
        self, is_active_v2, cleaned_prompt, eval_text, rec_mode, norm_prompt, stt_info,
        gate_enabled, effective_mode, auto_bypass_readonly, classified_mode, intent, files, changed_lines,
    )
    out_of_scope, conceptual_mirror, optimized_meta_prompt = _render_standard_envelope_texts(
        compact, rec_mode, primary_ag, native_sub, bypassed, bypass_reason, eval_text, requirements_r_ids, ", ".join(protos)
    )
    classified_track = intent.get("classified_track")
    return {
        "fsm_state": fsm_state, "bypassed": bypassed, "bypass_reason": bypass_reason, "standby_mode": False,
        "auto_bypass_eligible": auto_bp, "rec_mode": rec_mode, "primary_ag": primary_ag,
        "matched_skills": _resolve_matched_skills(intent, primary_ag), "native_sub": native_sub,
        "intrinsic_protocols": protos, "slash_equivalence": slash_eq, "requirements_r_ids": requirements_r_ids,
        "role_conflicts": role_conflicts, "tools_allowed": tools, "out_of_scope": out_of_scope,
        "conceptual_mirror": conceptual_mirror, "optimized_meta_prompt": optimized_meta_prompt,
        "classified_track": classified_track, "intent_track": intent.get("intent_track") or classified_track,
        "rsi_profile": intent.get("rsi_profile"), "recommended_regime": intent.get("recommended_regime"),
        "regime_rationale": intent.get("regime_rationale"), "quota_impact": intent.get("quota_impact"),
    }, eff_mode


def _build_contract_payload(
    state: Dict[str, Any], stt_info: Dict[str, Any], gate_enabled: bool, effective_mode: str,
) -> Dict[str, Any]:
    reqs, opt_prompt = state["requirements_r_ids"], state["optimized_meta_prompt"]
    intent_hash = hashlib.sha256(f"{opt_prompt}|{'|'.join(reqs)}".encode("utf-8")).hexdigest()
    brief_id = f"IB-{time.strftime('%Y%m%d')}-{intent_hash[:6].upper()}"
    bypass_scope = state["bypass_reason"] if state["bypass_reason"] == "EXECUTE_HANDOFF_SERIALIZE" else ("STATE_HANDOFF_STANDBY" if state["standby_mode"] else ("L0_GATE_ONLY" if (state["bypassed"] or state["fsm_state"] == "BYPASSED") else "NONE"))
    return {
        "brief_id": brief_id, "fsm_state": state["fsm_state"], "gate_mode": effective_mode,
        "enabled": bool(gate_enabled and effective_mode != "OFF"), "bypassed": state["bypassed"],
        "bypass_reason": state["bypass_reason"], "bypass_scope": bypass_scope,
        "auto_bypass_eligible": state["auto_bypass_eligible"], "standby_mode": state["standby_mode"],
        "conceptual_mirror": state["conceptual_mirror"], "optimized_meta_prompt": opt_prompt,
        "requirements_r_ids": reqs, "voice_corrections_applied": list(stt_info.get("voice_corrections_applied", [])),
        "out_of_scope": state["out_of_scope"], "ambiguities": list(state["role_conflicts"]),
        "recommended_mode": state["rec_mode"], "primary_agent": state["primary_ag"],
        "matched_skills": list(state.get("matched_skills") or [state["primary_ag"]]),
        "native_subagent": state["native_sub"], "tools_allowed": state["tools_allowed"],
        "intrinsic_protocols": state["intrinsic_protocols"], "autonomous_slash_equivalence": state["slash_equivalence"],
        "intent_hash_sha256": intent_hash, "ttl_seconds": 1800, "classified_track": state.get("classified_track"),
        "intent_track": state.get("intent_track"), "rsi_profile": state.get("rsi_profile"),
        "mission_brief_pointer": state.get("mission_brief_pointer"),
        "recommended_regime": state.get("recommended_regime"), "regime_rationale": state.get("regime_rationale"),
        "quota_impact": state.get("quota_impact"),
    }


def _finalize_envelope_result(self: Any, state: Dict[str, Any], stt_info: Dict[str, Any], gate_enabled: bool, effective_mode: str, compact: bool) -> Dict[str, Any]:
    payload = _build_contract_payload(state, stt_info, gate_enabled, effective_mode)
    mp_contract_cls = _get_ipc_contracts()[0] if "pydantic" in sys.modules else _cc.MetaPromptGateContract
    result = mp_contract_cls(**payload).model_dump() if mp_contract_cls is not None else _validate_meta_prompt_gate_payload(payload)
    result.update({"topology_2tier_mandatory": True, "staging_2pc_mandatory": state["rec_mode"] != "mode_d", "max_direct_tools": 12, "compact_profile": bool(compact), "three_pillar_mirror_only": True})
    result["rendered_markdown"] = self.format_meta_prompt_markdown(result)
    return result


def evaluate_meta_prompt_gate_impl(self, raw_prompt: str, **kwargs: Any) -> Dict[str, Any]:
    return self.build_meta_prompt_envelope(prompt=raw_prompt, **kwargs)


def build_meta_prompt_envelope_impl(
    self, prompt: str, gate_enabled: bool = True, gate_mode: str = "CONFIRM",
    files: Optional[List[str]] = None, compact: bool = False, auto_bypass_readonly: bool = True,
    mode: Optional[str] = None, changed_lines: Optional[int] = None, conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    from _internal.vibe_sprint_router.prompt_linter import is_passive_state_handoff

    norm_prompt = _strip_zero_width_chars(_normalize_input_text(prompt))
    explicit_mode = _normalize_explicit_mode(mode)
    raw_gm = (gate_mode or "CONFIRM").strip().upper()
    effective_mode = raw_gm if raw_gm in ("CONFIRM", "ECHO", "OFF", "BYPASS") else "CONFIRM"
    if not gate_enabled:
        effective_mode = "OFF"

    is_handoff_standby = is_passive_state_handoff(norm_prompt)
    active_v2_payload = None if is_handoff_standby else detect_active_continuation_handoff_impl(norm_prompt)
    stt_info, cleaned_prompt, outbound_mode = _resolve_stt_and_outbound(self, prompt, norm_prompt, is_handoff_standby, active_v2_payload)
    if is_handoff_standby:
        state = _build_standby_handoff_state()
    elif outbound_mode is not None:
        state = _build_outbound_handoff_state(outbound_mode, conversation_id)
    else:
        state, effective_mode = _build_standard_envelope_state(
            self, norm_prompt, cleaned_prompt, stt_info, active_v2_payload, gate_enabled,
            effective_mode, explicit_mode, mode, files, changed_lines, compact, auto_bypass_readonly,
        )
    return _finalize_envelope_result(self, state, stt_info, gate_enabled, effective_mode, compact)
