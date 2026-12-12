"""Parser requisiti, risoluzione CID, rendering L0 e costruttore MetaPromptGateContract."""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.vibe_sprint_router import constants_core as _cc
from _internal.vibe_sprint_router.constants_core import (
    _get_ipc_contracts,
    _has_destructive_shell_command,
    _normalize_explicit_mode,
    _normalize_input_text,
    _strip_zero_width_chars,
)
from _internal.vibe_sprint_router.prompt_linter import (
    _CLAUSE_SPLIT_RE,
    _detect_prompt_role_conflicts,
    _has_imperative_write_keyword,
    _is_anti_loop_confirmation,
    is_passive_state_handoff as _pl_is_passive_state_handoff,
)
from _internal.vibe_sprint_router.stt_normalize import (
    detect_active_continuation_handoff_impl,
    detect_outbound_handoff_intent_impl,
)

_MAX_REQUIREMENT_CLAUSES: int = 64
_REQ_INLINE_SPLIT_RE = re.compile(r"\s+(?=(?:[-*+]\s+)?R\d+\s*:)")
_REQ_INLINE_DETECT_RE = re.compile(r"(?:^|\s)(?:[-*+]\s+)?R\d+\s*:")
_BULLET_NUM_SPLIT_RE = re.compile(r"\s+(?=\d+\)\s+)")
_BULLET_NUM_DETECT_RE = re.compile(r"(?:^|\s)\d+\)\s+")
_BULLET_LIST_SPLIT_RE = re.compile(r"\s+(?=[-*]\s+\S)")
_BULLET_LIST_DETECT_RE = re.compile(r"(?:^|\s)[-*]\s+\S")
_BULLET_PREFIX_RE = re.compile(r"^[-*]\s+")
_REQ_PREFIX_RE = re.compile(r"^R\d+\s*:\s*", re.IGNORECASE)
_VALID_CID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def strip_zero_width_chars(text: str) -> str:
    """Delega pigramente senza importare epistemic_firewall_rules."""
    return _strip_zero_width_chars(text)


def is_passive_state_handoff(raw_prompt: str) -> bool:
    """Delega pigramente a prompt_linter.is_passive_state_handoff."""
    return _pl_is_passive_state_handoff(raw_prompt)


def _safe_truncate_slice(text: str, max_len: int) -> str:
    """Tronca text entro max_len sui confini di parola chiudendo o pulendo quote/backtick aperti."""
    s = str(text or "")
    if len(s) <= max_len:
        return s
    cut = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:") or s[:max_len]
    for delim in ("`", '"'):
        if cut.count(delim) % 2 == 1:
            last_i = cut.rfind(delim)
            cut = cut[:last_i].rstrip(" ,;:") if last_i > max_len // 3 else (cut + delim)
    return cut


def _split_single_clause_segment(seg_clean: str) -> List[str]:
    """Suddivide un segmento singolo su R1..Rn inline, elenchi numerati o puntati."""
    if len(_REQ_INLINE_DETECT_RE.findall(seg_clean)) >= 2:
        return _REQ_INLINE_SPLIT_RE.split(seg_clean)
    if len(_BULLET_NUM_DETECT_RE.findall(seg_clean)) >= 2:
        return _BULLET_NUM_SPLIT_RE.split(seg_clean)
    if len(_BULLET_LIST_DETECT_RE.findall(seg_clean)) >= 2:
        return _BULLET_LIST_SPLIT_RE.split(seg_clean)
    return [seg_clean]


def _split_requirement_clauses(cleaned_prompt: str) -> List[str]:
    """Estrae le clausole requisito sull'intero prompt conservando R7+ e coda >16KB entro 64 clausole."""
    raw_clauses: List[str] = []
    for seg in _CLAUSE_SPLIT_RE.split(cleaned_prompt):
        seg_clean = seg.strip(" .;")
        if len(seg_clean) < 3:
            continue
        for part in _split_single_clause_segment(seg_clean):
            p_clean = _BULLET_PREFIX_RE.sub("", part.strip(" .;")).strip(" .;")
            if len(p_clean) >= 3:
                raw_clauses.append(p_clean)
    if len(raw_clauses) > _MAX_REQUIREMENT_CLAUSES:
        raw_clauses = raw_clauses[:48] + raw_clauses[-16:]
    return raw_clauses or [cleaned_prompt or "Eseguire il task richiesto"]


def _first_nonempty_str(mapping: Dict[str, Any], keys: Tuple[str, ...], default: str = "") -> str:
    for key in keys:
        if val := mapping.get(key):
            return str(val).strip()
    return default


def _format_active_v2_req_item(idx: int, item: Any) -> Optional[str]:
    if isinstance(item, dict):
        rid = _first_nonempty_str(item, ("req_id", "id"), f"R{idx}")
        rtxt = _first_nonempty_str(item, ("text", "description", "requirement"))
        return None if not rtxt else (f"{rid}: {rtxt}" if not _REQ_PREFIX_RE.match(rtxt) else rtxt)
    txt = str(item or "").strip()
    return None if not txt else (txt if _REQ_PREFIX_RE.match(txt) else f"R{idx}: {txt}")


def _active_v2_fallback_text(envelope_or_payload: Dict[str, Any], inner: Dict[str, Any], default: str) -> str:
    primary = envelope_or_payload.get("last_summary") or inner.get("active_brief_id")
    return str(primary).strip() if primary else _first_nonempty_str(envelope_or_payload, ("summary", "goal"), default)


def _extract_active_v2_requirements(envelope_or_payload: Dict[str, Any]) -> List[str]:
    inner = envelope_or_payload.get("payload") if isinstance(envelope_or_payload.get("payload"), dict) else envelope_or_payload
    raw_reqs = inner.get("requirements") or envelope_or_payload.get("requirements") or []
    out: List[str] = []
    if isinstance(raw_reqs, list):
        for idx, item in enumerate(raw_reqs, start=1):
            if formatted := _format_active_v2_req_item(idx, item):
                out.append(formatted)
    return out or [f"R1: {_active_v2_fallback_text(envelope_or_payload, inner, 'Eseguire la continuazione richiesta')}"]


def _valid_cid_token(raw_val: Optional[str]) -> str:
    raw = str(raw_val or "").strip()
    low = raw.lower()
    if not raw or not _VALID_CID_RE.fullmatch(raw) or low in ("auto", "default") or low.startswith("default_"):
        return ""
    return raw


def _cid_from_hook_filename(fname: str) -> str:
    if fname.startswith("fastguard_") and fname.endswith(".json"):
        return fname[len("fastguard_") : -len(".json")]
    if fname.startswith("probe_") and fname.endswith(".jsonl"):
        return fname[len("probe_") : -len(".jsonl")]
    return fname[: -len("_integrity.json")] if fname.endswith("_integrity.json") else ""


def _entry_cid_if_recent(entry: Any, now: float) -> Tuple[float, str]:
    try:
        if not entry.is_file(follow_symlinks=False):
            return -1.0, ""
        cid_tok = _valid_cid_token(_cid_from_hook_filename(entry.name))
        mt = entry.stat().st_mtime if cid_tok else -1.0
    except OSError:
        return -1.0, ""
    return (mt, cid_tok) if (cid_tok and (now - mt) <= 60.0) else (-1.0, "")


def _scan_hooks_dir_for_cid(hooks_dir: Path) -> str:
    now, best_cid, best_mtime = time.time(), "", -1.0
    try:
        with os.scandir(hooks_dir) as it:
            entries = list(it)
    except OSError:
        return ""
    for entry in entries:
        mt, cid_tok = _entry_cid_if_recent(entry, now)
        if cid_tok and mt > best_mtime:
            best_mtime, best_cid = mt, cid_tok
    return best_cid


def _resolve_cid(conversation_id: Optional[str]) -> str:
    """Risolve un conversation_id esplicito o da env/discovery senza emettere 'auto'."""
    for cand in (conversation_id, os.environ.get("NK_CONVERSATION_ID"), os.environ.get("ANTIGRAVITY_CONVERSATION_ID")):
        if valid := _valid_cid_token(cand):
            return valid
    hooks_env = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    return _scan_hooks_dir_for_cid(Path(hooks_env)) if (hooks_env and Path(hooks_env).is_dir()) else ""


def _prepend_unpaired_tail_delims(tail_part: str) -> str:
    """Bilancia eventuali backtick o virgolette aperte nella coda del sommario."""
    for delim in ("`", '"'):
        if tail_part.count(delim) % 2 == 1:
            tail_part = delim + tail_part
    return tail_part


def _summarize_eval_text(eval_text: str) -> str:
    """Genera il sommario mirror testuale troncato sui confini di parola senza spezzare quote/backtick."""
    if len(eval_text) <= 240:
        return eval_text
    head_part = _safe_truncate_slice(eval_text, 140)
    tail_slice = eval_text[-90:]
    tail_part = (tail_slice.split(" ", 1)[1] if " " in tail_slice and not tail_slice.startswith(" ") else tail_slice).lstrip(" ,;:") or tail_slice
    return f"{head_part} ... {_prepend_unpaired_tail_delims(tail_part)}"


def _render_full_meta_prompt(
    rec_mode: str, primary_ag: str, native_sub: str, bypassed: bool, bypass_reason: Optional[str],
    eval_text: str, requirements_r_ids: List[str], protocols_str: str,
) -> Tuple[List[str], str, str]:
    """Compone out_of_scope, conceptual_mirror e optimized_meta_prompt in profilo esteso."""
    if rec_mode == "mode_d":
        out_of_scope = ["Qualsiasi modifica ai file del repository (esecuzione 100% Read-Only)", "Esecuzione di commit transazionali 2PC"]
        nk_guidance = "Regolamento NK: opera in sola lettura (Mode D) e verifica le fonti."
    else:
        out_of_scope = ["Modifica diretta dei file di produzione fuori da .staging/", "Uso di MagicMock o stub sintetici vietati da RULE-01.2"]
        nk_guidance = "Regolamento NK: dopo la conferma L0, prepara Brief in nk_genome/ e implementation_plan.md confermato dall'utente (RequestFeedback: true) prima di delegare la scrittura codice ai Builder in .staging/, applica commit 2PC e convergenza RSI."
    if bypassed:
        out_of_scope.append("Bypass L0_GATE_ONLY: topologia 2-Tier (max 12 tool diretti) e .staging/ + 2PC restano obbligatori")
    scope_tag = " | Single-Gate: READONLY_MODE_D_BYPASS" if bypass_reason == "READONLY_MODE_D_BYPASS" else (" | BypassScope: L0_GATE_ONLY" if bypassed else "")
    header_line = f"[META-PROMPT L0 | Mode: {rec_mode}{scope_tag} | Skill: {primary_ag}]" if bypass_reason == "READONLY_MODE_D_BYPASS" else f"[META-PROMPT L0 | Mode: {rec_mode} | Skill: {primary_ag}{scope_tag}]"
    opt = f"{header_line}\nObiettivo ad alto livello: {eval_text}\nRequisiti: {'; '.join(requirements_r_ids)}\nProtocolli Intrinseci Auto-Attivati: {protocols_str}\n{nk_guidance}"
    mirror = f"Obiettivo: {_summarize_eval_text(eval_text)} (Modalita: {rec_mode}, Skill: {primary_ag}, Sub-Agente: {native_sub}, Protocolli: {protocols_str}). {nk_guidance}"
    return out_of_scope, mirror, opt


def _render_standard_envelope_texts(
    compact: bool, rec_mode: str, primary_ag: str, native_sub: str, bypassed: bool,
    bypass_reason: Optional[str], eval_text: str, requirements_r_ids: List[str], protocols_str: str,
) -> Tuple[List[str], str, str]:
    """Seleziona il rendering compatto o esteso per i testi L0 dell'envelope."""
    if compact:
        return (["Read-Only"] if rec_mode == "mode_d" else ["Solo .staging/"]), f"{_safe_truncate_slice(eval_text, 48)} ({rec_mode}/{primary_ag}).", f"[L0:{rec_mode}:{primary_ag}] {_safe_truncate_slice(eval_text, 64)} | {'; '.join(requirements_r_ids)}"
    return _render_full_meta_prompt(rec_mode, primary_ag, native_sub, bypassed, bypass_reason, eval_text, requirements_r_ids, protocols_str)


_SLASH_NONE: Dict[str, bool] = {"goal": False, "boost": False, "plan": False, "implementation": False}
_VALID_FSM = frozenset(("IDLE", "REFINE", "AWAIT_CONFIRM", "CONFIRMED", "BYPASSED"))
_VALID_GATE_MODES = frozenset(("CONFIRM", "ECHO", "OFF", "BYPASS", "SINGLE_GATE_MODE_D"))
_VALID_SCOPES = frozenset(("NONE", "L0_GATE_ONLY", "STATE_HANDOFF_STANDBY", "EXECUTE_HANDOFF_SERIALIZE"))
_VALID_EXEC_MODES = frozenset(("mode_a", "mode_b", "mode_c", "mode_d", "verify"))
_VALID_TRACKS = frozenset(("IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"))
_VALID_REGIMES = frozenset(("R0", "R1", "R2", "R3", "R4"))
_VALID_QUOTA_IMPACTS = frozenset(("LOW", "MEDIUM", "HIGH"))
_VALID_EXEC_LANES = frozenset(("DIRECT_RO", "FAST_LOCAL", "ORCHESTRATED"))
_VALID_ADR_MODES = frozenset(("ADR_NONE", "ADR_LITE", "ADR_COUNCIL"))
_VALID_TIERS = frozenset(("TIER_A", "TIER_B", "TIER_C", "TIER_REDLINE"))
_CONTRACT_ALLOWED_KEYS = frozenset((
    "brief_id", "fsm_state", "gate_mode", "enabled", "bypassed", "bypass_reason", "bypass_scope",
    "auto_bypass_eligible", "standby_mode", "conceptual_mirror", "optimized_meta_prompt",
    "requirements_r_ids", "voice_corrections_applied", "out_of_scope", "ambiguities",
    "recommended_mode", "primary_agent", "matched_skills", "native_subagent", "tools_allowed",
    "intrinsic_protocols", "autonomous_slash_equivalence", "intent_hash_sha256", "ttl_seconds",
    "classified_track", "intent_track", "rsi_profile", "mission_brief_pointer",
    "recommended_regime", "regime_rationale", "quota_impact",
    "execution_lane", "adr_mode", "effective_tier",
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


def _check_opt_enum(payload: Dict[str, Any], key: str, allowed: Any) -> None:
    val = payload.get(key)
    if val is not None and val not in allowed:
        raise ValueError(f"MetaPromptGateContract field {key!r} invalid value")


def _validate_regime_and_quota(payload: Dict[str, Any]) -> None:
    opt_checks = (
        ("recommended_regime", _VALID_REGIMES), ("quota_impact", _VALID_QUOTA_IMPACTS),
        ("execution_lane", _VALID_EXEC_LANES), ("adr_mode", _VALID_ADR_MODES), ("effective_tier", _VALID_TIERS),
    )
    for opt_k, allowed in opt_checks:
        _check_opt_enum(payload, opt_k, allowed)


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
        "execution_lane": "DIRECT_RO", "adr_mode": "ADR_NONE", "effective_tier": "TIER_A",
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
        "execution_lane": "DIRECT_RO", "adr_mode": "ADR_NONE", "effective_tier": "TIER_A",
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
    fsm_state = "BYPASSED" if bypassed else "AWAIT_CONFIRM"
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
        "execution_lane": intent.get("execution_lane"), "adr_mode": intent.get("adr_mode"),
        "effective_tier": intent.get("effective_tier"),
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
        "execution_lane": state.get("execution_lane"), "adr_mode": state.get("adr_mode"),
        "effective_tier": state.get("effective_tier"),
    }


def _finalize_envelope_result(self: Any, state: Dict[str, Any], stt_info: Dict[str, Any], gate_enabled: bool, effective_mode: str, compact: bool) -> Dict[str, Any]:
    payload = _build_contract_payload(state, stt_info, gate_enabled, effective_mode)
    mp_contract_cls = _get_ipc_contracts()[0] if "pydantic" in sys.modules else _cc.MetaPromptGateContract
    result = mp_contract_cls(**payload).model_dump() if mp_contract_cls is not None else _validate_meta_prompt_gate_payload(payload)
    result.update({"topology_2tier_mandatory": True, "staging_2pc_mandatory": state["rec_mode"] != "mode_d", "max_direct_tools": 32, "compact_profile": bool(compact), "three_pillar_mirror_only": True})
    result["rendered_markdown"] = self.format_meta_prompt_markdown(result)
    return result


def evaluate_meta_prompt_gate_impl(self, raw_prompt: str, **kwargs: Any) -> Dict[str, Any]:
    return self.build_meta_prompt_envelope(prompt=raw_prompt, **kwargs)


def build_meta_prompt_envelope_impl(
    self, prompt: str, gate_enabled: bool = True, gate_mode: str = "CONFIRM",
    files: Optional[List[str]] = None, compact: bool = False, auto_bypass_readonly: bool = True,
    mode: Optional[str] = None, changed_lines: Optional[int] = None, conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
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
