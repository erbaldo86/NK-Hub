"""Parser requisiti, risoluzione CID, rendering L0 e costruttore MetaPromptGateContract."""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry
from _internal.vibe_sprint_router import constants_core as _cc
from _internal.vibe_sprint_router.constants_core import (
    _get_ipc_contracts, _has_destructive_shell_command, _normalize_explicit_mode,
    _strip_zero_width_chars,
)
from _internal.vibe_sprint_router.prompt_linter import (
    _CLAUSE_SPLIT_RE, _detect_prompt_role_conflicts, _has_imperative_write_keyword,
    _is_anti_loop_confirmation, is_passive_state_handoff as _pl_is_passive_state_handoff,
)
from _internal.vibe_sprint_router.stt_normalize import (
    _try_onboarding_state, build_onboarding_state, detect_active_continuation_handoff_impl,  # noqa: F401
    detect_outbound_handoff_intent_impl, is_pure_onboarding_request,  # noqa: F401
)
from _internal.vibe_sprint_router.validator_routing import normalize_safe_text
from _internal.vibe_sprint_router.vibe_presenter import (  # noqa: F401
    _render_standard_envelope_texts, _safe_truncate_slice, _summarize_eval_text, load_vibe_intake_catalog, resolve_ux_mode,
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
    raw_p = envelope_or_payload.get("payload")
    inner: Dict[str, Any] = raw_p if isinstance(raw_p, dict) else envelope_or_payload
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
        if not entry.is_file(follow_symlinks=False) or is_reparse_entry(Path(entry.path)):
            return -1.0, ""
        cid_tok = _valid_cid_token(_cid_from_hook_filename(entry.name))
        mt = entry.stat().st_mtime if cid_tok else -1.0
    except OSError:
        return -1.0, ""
    return (mt, cid_tok) if (cid_tok and (now - mt) <= 60.0) else (-1.0, "")


def _scan_hooks_dir_for_cid(hooks_dir: Path) -> str:
    if is_reparse_entry(hooks_dir):
        return ""
    now = time.time()
    by_cid: Dict[str, float] = {}
    try:
        with os.scandir(hooks_dir) as it:
            entries = list(it)
    except OSError:
        return ""
    for entry in entries:
        mt, cid_tok = _entry_cid_if_recent(entry, now)
        if cid_tok and mt > by_cid.get(cid_tok, -1.0):
            by_cid[cid_tok] = mt
    if not by_cid:
        return ""
    ranked = sorted(by_cid.items(), key=lambda kv: kv[1], reverse=True)
    if len(ranked) >= 2 and (ranked[0][1] - ranked[1][1]) < 15.0:
        return ""
    return ranked[0][0]


def _resolve_cid(conversation_id: Optional[str]) -> str:
    """Risolve un conversation_id esplicito o da env/discovery senza emettere 'auto'."""
    for cand in (conversation_id, os.environ.get("NK_CONVERSATION_ID"), os.environ.get("ANTIGRAVITY_CONVERSATION_ID")):
        if valid := _valid_cid_token(cand):
            return valid
    hooks_env = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    return _scan_hooks_dir_for_cid(Path(hooks_env)) if (hooks_env and Path(hooks_env).is_dir()) else ""


_SLASH_NONE: Dict[str, bool] = {"goal": False, "boost": False, "plan": False, "implementation": False}
_VALID_FSM, _VALID_GATE_MODES = frozenset(("IDLE", "REFINE", "AWAIT_CONFIRM", "CONFIRMED", "BYPASSED")), frozenset(("CONFIRM", "ECHO", "OFF", "BYPASS", "SINGLE_GATE_MODE_D"))
_VALID_SCOPES, _VALID_EXEC_MODES = frozenset(("NONE", "L0_GATE_ONLY", "STATE_HANDOFF_STANDBY", "EXECUTE_HANDOFF_SERIALIZE")), frozenset(("mode_a", "mode_b", "mode_c", "mode_d", "verify"))
_VALID_TRACKS = frozenset(("IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"))
_VALID_REGIMES = frozenset(("R0", "R1", "R2", "R3", "R4"))
_VALID_QUOTA_IMPACTS = frozenset(("LOW", "MEDIUM", "HIGH"))
_VALID_EXEC_LANES, _VALID_ADR_MODES, _VALID_TIERS = frozenset(("DIRECT_RO", "FAST_LOCAL", "ORCHESTRATED")), frozenset(("ADR_NONE", "ADR_LITE", "ADR_COUNCIL")), frozenset(("TIER_A", "TIER_B", "TIER_C", "TIER_REDLINE"))
_VALID_UX_MODES, _VALID_MISSION_KINDS = frozenset(("vibe", "pro")), frozenset(("M1_NEW_APP", "M2_ADD_FEATURE", "M3_FIX_BUG", "M4_AUDIT_PRE_GO_LIVE", "M5_RESUME", "M6_EXPLAIN_RO", "UNKNOWN"))
_INTAKE_ALLOWED_KEYS = frozenset(("schema_version", "mission_kind", "status", "data_isolation", "questions", "answers", "missing_slots", "derived_invariants", "extra_scopes"))
_CONTRACT_ALLOWED_KEYS = frozenset((
    "brief_id", "fsm_state", "gate_mode", "enabled", "bypassed", "bypass_reason", "bypass_scope",
    "auto_bypass_eligible", "standby_mode", "conceptual_mirror", "optimized_meta_prompt",
    "requirements_r_ids", "voice_corrections_applied", "out_of_scope", "ambiguities",
    "recommended_mode", "primary_agent", "matched_skills", "native_subagent", "tools_allowed",
    "intrinsic_protocols", "autonomous_slash_equivalence", "intent_hash_sha256", "ttl_seconds",
    "classified_track", "intent_track", "rsi_profile", "mission_brief_pointer",
    "recommended_regime", "regime_rationale", "quota_impact",
    "execution_lane", "adr_mode", "effective_tier", "adr_context_passive",
    "ux_mode", "mission_kind", "intake",
))

_CONTRACT_BOOL_FIELDS, _CONTRACT_STR_FIELDS = ("enabled", "bypassed", "auto_bypass_eligible", "standby_mode"), ("brief_id", "conceptual_mirror", "optimized_meta_prompt", "primary_agent", "native_subagent", "intent_hash_sha256")
_CONTRACT_LIST_STR_FIELDS = ("requirements_r_ids", "voice_corrections_applied", "out_of_scope", "ambiguities", "tools_allowed", "intrinsic_protocols")
_CONTRACT_ENUM_RULES = (("fsm_state", _VALID_FSM), ("gate_mode", _VALID_GATE_MODES), ("bypass_scope", _VALID_SCOPES), ("recommended_mode", _VALID_EXEC_MODES))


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


def _validate_vibe_intake_fields(payload: Dict[str, Any]) -> None:
    _check_opt_enum(payload, "ux_mode", _VALID_UX_MODES)
    _check_opt_enum(payload, "mission_kind", _VALID_MISSION_KINDS)
    intake_v = payload.get("intake")
    if intake_v is not None and (not isinstance(intake_v, dict) or bool(set(intake_v) - _INTAKE_ALLOWED_KEYS)):
        raise ValueError("MetaPromptGateContract field 'intake' invalid schema")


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
    if "adr_context_passive" in payload and not isinstance(payload.get("adr_context_passive"), str):
        raise ValueError("MetaPromptGateContract field 'adr_context_passive' must be str")
    _validate_vibe_intake_fields(payload)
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
    raw_p = active_v2_payload.get("payload")
    inner_v2: Dict[str, Any] = raw_p if isinstance(raw_p, dict) else active_v2_payload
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

def _fast_local_limits(ws: Any, files: Optional[List[str]], eval_text: str, norm_prompt: str = "") -> Tuple[int, int]:
    from _internal.vibe_sprint_router.validator_routing import _PROMPT_PATH_CAND_RE, resolve_fast_local_limits
    return resolve_fast_local_limits(ws, [*(files or ()), *_PROMPT_PATH_CAND_RE.findall(normalize_safe_text(f"{eval_text or ''} {norm_prompt or ''}"))])
def _has_unsafe_bypass_prompt(eval_text: str, norm_prompt: str) -> bool:
    from _internal.vibe_sprint_router.validator_routing import is_unsafe_fast_local_prompt
    return _has_destructive_shell_command(eval_text) or _has_destructive_shell_command(norm_prompt) or is_unsafe_fast_local_prompt(norm_prompt) or is_unsafe_fast_local_prompt(eval_text) or bool(_detect_prompt_role_conflicts(norm_prompt))
def _is_fast_local_tier_a_bypass_eligible(
    rec_mode: str, intent: Dict[str, Any], files: Optional[List[str]], changed_lines: Optional[int], eval_text: str, workspace_root: Any = None, norm_prompt: str = "",
) -> bool:
    if rec_mode != "mode_c" or intent.get("execution_lane") != "FAST_LOCAL" or intent.get("effective_tier") != "TIER_A":
        return False
    from _internal.vibe_sprint_router.validator_routing import _inspect_ws_root
    ws_ok, _ws_app, _ws_hub, ws_res = _inspect_ws_root(workspace_root)
    if not ws_ok or (workspace_root is not None and str(workspace_root).strip() and ws_res is None):
        return False
    max_f, max_l = _fast_local_limits(workspace_root, files, eval_text, norm_prompt)
    if ws_res is None and (max_f > 3 or max_l > 250):
        return False
    explicit = [str(f).strip() for f in (files or ()) if str(f or "").strip()]
    if not (1 <= len(explicit) <= max_f):
        return False
    eff_loc = changed_lines if changed_lines is not None else intent.get("changed_lines", 0)
    if isinstance(eff_loc, bool) or not isinstance(eff_loc, int) or not (0 <= eff_loc <= max_l):
        return False
    if intent.get("role_conflicts") or _has_unsafe_bypass_prompt(eval_text, norm_prompt):
        return False
    from _internal.vibe_sprint_router.intent_track_classifier import _estimate_effective_tier
    return all(_estimate_effective_tier([fp], rec_mode="mode_c", read_only=False, phase_count=0, prompt_text=f"{eval_text} {norm_prompt}", workspace_root=workspace_root) == "TIER_A" for fp in explicit)

def _build_adr_context_passive(self: Any, adr_mode: Optional[str]) -> str:
    """Legge DECISIONS.md senza troncamento e lo sanitizza tramite adr_engine (caller #1)."""
    if adr_mode not in ("ADR_LITE", "ADR_COUNCIL"):
        return ""
    ws_root = getattr(self, "workspace_root", None)
    if not ws_root:
        return ""
    dec_file = Path(ws_root) / "DECISIONS.md"
    if not dec_file.is_file() or dec_file.is_symlink() or is_reparse_entry(dec_file):
        return ""
    try:
        raw_dec = dec_file.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    if not raw_dec.strip():
        return ""
    _adr_eng: Any
    try:
        import adr_engine as _adr_eng
    except ImportError:
        from scripts import adr_engine as _adr_eng  # type: ignore[no-redef]
    return _adr_eng.sanitize_adr_for_prompt(_adr_eng.build_adr_passive_summary(raw_dec))
def _resolve_confirm_auto_bypass(auto_bp: bool, eff_mode: str, rec_mode: str, intent: Dict[str, Any], files: Optional[List[str]], changed_lines: Optional[int], eval_text: str, norm_prompt: str, ws_root: Any) -> Optional[Tuple[str, bool, str, str]]:
    if auto_bp:
        return ("BYPASSED", True, "READONLY_MODE_D_BYPASS", "SINGLE_GATE_MODE_D")
    if eff_mode != "CONFIRM":
        return None
    if "fix_handoff.json" not in normalize_safe_text(norm_prompt).lower() and _is_fast_local_tier_a_bypass_eligible(rec_mode, intent, files, changed_lines, eval_text, workspace_root=ws_root, norm_prompt=norm_prompt):
        return ("BYPASSED", True, "FAST_LOCAL_TIER_A_BYPASS", "BYPASS")
    if intent.get("recommended_regime", "R1") != "R1":
        return None
    from _internal.vibe_sprint_router.validator_routing import is_unsafe_fast_local_prompt, is_verified_fix_handoff_fast_track_eligible
    eff_loc = changed_lines if changed_lines is not None else intent.get("changed_lines")
    conflicts = list(intent.get("role_conflicts") or ()) + _detect_prompt_role_conflicts(norm_prompt)
    ok, _ = is_verified_fix_handoff_fast_track_eligible(norm_prompt, workspace_root=ws_root, files=files, changed_lines=eff_loc, rec_mode=rec_mode, role_conflicts=conflicts, has_destructive=(_has_destructive_shell_command(norm_prompt) or _has_destructive_shell_command(eval_text) or is_unsafe_fast_local_prompt(eval_text)))
    return ("BYPASSED", True, "VERIFIED_FIX_HANDOFF_FAST_TRACK", "BYPASS") if ok else None

def _resolve_standard_gate_state(
    self: Any, norm_prompt: str, cleaned_prompt: str, stt_info: Dict[str, Any], gate_enabled: bool,
    effective_mode: str, auto_bypass_readonly: bool, classified_mode: str, rec_mode: str,
    intent: Dict[str, Any], eval_text: str, files: Optional[List[str]], changed_lines: Optional[int],
) -> Tuple[bool, str, Optional[str], str, bool, List[str]]:
    bypassed = bool(_is_prompt_gate_exempt_for_envelope(self, norm_prompt, cleaned_prompt, stt_info) or (not gate_enabled) or effective_mode in ("OFF", "BYPASS"))
    fsm_state, bypass_reason, auto_bp = ("BYPASSED" if bypassed else "AWAIT_CONFIRM"), None, _is_auto_bypass_eligible(classified_mode, rec_mode, intent, files, changed_lines, eval_text)
    hit = _resolve_confirm_auto_bypass(auto_bp, effective_mode, rec_mode, intent, files, changed_lines, eval_text, norm_prompt, getattr(self, "workspace_root", None)) if (auto_bypass_readonly and fsm_state == "AWAIT_CONFIRM") else None
    if hit is not None:
        fsm_state, bypassed, bypass_reason, effective_mode = hit
    return bypassed, fsm_state, bypass_reason, effective_mode, auto_bp, list(map(str, intent.get("tools_allowed") or ()))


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


def _apply_mission_intake_to_state(
    self: Any, state: Dict[str, Any], eval_text: str, intent: Dict[str, Any],
    explicit_mode: Optional[str], eff_mode: str,
    *, ux_mode: Optional[str] = None, norm_prompt: str = "",
    intake_answers: Optional[Dict[str, Any]] = None, refine_round: int = 0,
) -> str:
    """Risolve ux_mode e L0-REFINE su stato envelope preservando compatibilita contrattuale."""
    from _internal.vibe_sprint_router.mission_intake import sync_mission_intake_to_state

    ws_root = getattr(self, "workspace_root", None)
    ws_path = Path(ws_root) if ws_root else None
    catalog = load_vibe_intake_catalog(ws_path)
    res_ux = resolve_ux_mode(norm_prompt or eval_text, cli_ux_mode=ux_mode, workspace_root=ws_root, catalog=catalog)
    return sync_mission_intake_to_state(
        state, eval_text, intent, explicit_mode, eff_mode, res_ux=res_ux, ws_path=ws_path,
        catalog=catalog, intake_answers=intake_answers, refine_round=refine_round,
    )


def _assemble_standard_state(
    self: Any, intent: Dict[str, Any], rec_mode: str, primary_ag: str, native_sub: str,
    protos: List[str], slash_eq: Dict[str, bool], requirements_r_ids: List[str],
    is_active_v2: bool, norm_prompt: str, tools: List[str], out_of_scope: List[str],
    conceptual_mirror: str, optimized_meta_prompt: str,
    bypassed: bool, fsm_state: str, bypass_reason: Optional[str], auto_bp: bool, gate_enabled: bool,
) -> Dict[str, Any]:
    classified_track = intent.get("classified_track")
    role_conflicts = [] if is_active_v2 else _detect_prompt_role_conflicts(norm_prompt)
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
        "adr_context_passive": _build_adr_context_passive(self, intent.get("adr_mode")) if gate_enabled else "",
    }


def _seed_and_apply_intake(
    self: Any, eval_text: str, intent: Dict[str, Any], explicit_mode: Optional[str], effective_mode: str,
    gate_enabled: bool, norm_prompt: str, cleaned_prompt: str, stt_info: Dict[str, Any],
    *, ux_mode: Optional[str], intake_answers: Optional[Dict[str, Any]], refine_round: int,
) -> Tuple[Dict[str, Any], str, str]:
    classified_mode = str(intent.get("recommended_mode", "mode_c"))
    base_rec_mode = explicit_mode or classified_mode
    pre_bypassed = bool((not gate_enabled) or effective_mode in ("OFF", "BYPASS") or _is_prompt_gate_exempt_for_envelope(self, norm_prompt, cleaned_prompt, stt_info))
    intake_seed: Dict[str, Any] = {"rec_mode": base_rec_mode, "bypassed": pre_bypassed, "effective_tier": intent.get("effective_tier"), "fsm_state": "BYPASSED" if pre_bypassed else "AWAIT_CONFIRM", "tools_allowed": list(map(str, intent.get("tools_allowed") or ()))}
    eff_mode = _apply_mission_intake_to_state(self, intake_seed, eval_text, intent, explicit_mode, effective_mode, ux_mode=ux_mode, norm_prompt=norm_prompt, intake_answers=intake_answers, refine_round=refine_round)
    return intake_seed, eff_mode, classified_mode


def _build_standard_envelope_state(
    self: Any, norm_prompt: str, cleaned_prompt: str, stt_info: Dict[str, Any],
    active_v2_payload: Optional[Dict[str, Any]], gate_enabled: bool, effective_mode: str,
    explicit_mode: Optional[str], mode: Optional[str], files: Optional[List[str]],
    changed_lines: Optional[int], compact: bool, auto_bypass_readonly: bool,
    *, ux_mode: Optional[str] = None, intake_answers: Optional[Dict[str, Any]] = None, refine_round: int = 0,
) -> Tuple[Dict[str, Any], str]:
    if ob_state := _try_onboarding_state(active_v2_payload, norm_prompt, cleaned_prompt, files, changed_lines, explicit_mode, compact=compact, ux_mode=ux_mode):
        return ob_state, effective_mode
    is_active_v2, requirements_r_ids, eval_text = _prepare_eval_text_and_reqs(active_v2_payload, cleaned_prompt)
    intent = self.classify_prompt_intent(eval_text, mode=mode, files=files, changed_lines=changed_lines)
    intake_seed, eff_mode, classified_mode = _seed_and_apply_intake(
        self, eval_text, intent, explicit_mode, effective_mode, gate_enabled, norm_prompt, cleaned_prompt, stt_info,
        ux_mode=ux_mode, intake_answers=intake_answers, refine_round=refine_round,
    )
    rec_mode = str(intake_seed["rec_mode"])
    primary_ag, native_sub = str(intent.get("primary_agent", "NK-Python-Async-Builder")), str(intent.get("native_subagent", "NK-Builder-Agent"))
    protos, slash_eq, bypassed, fsm_state, bypass_reason, eff_mode, auto_bp, tools = _resolve_protocols_and_gate_flags(
        self, is_active_v2, cleaned_prompt, eval_text, rec_mode, norm_prompt, stt_info,
        gate_enabled, eff_mode, auto_bypass_readonly, classified_mode, intent, files, changed_lines,
    )
    if intake_seed.get("fsm_state") == "REFINE":
        fsm_state, bypassed, bypass_reason, eff_mode, tools = "REFINE", False, None, "CONFIRM", list(intake_seed["tools_allowed"])
    out_of_scope, conceptual_mirror, optimized_meta_prompt = _render_standard_envelope_texts(
        compact, rec_mode, primary_ag, native_sub, bypassed, bypass_reason, eval_text, requirements_r_ids, ", ".join(protos)
    )
    state = _assemble_standard_state(
        self, intent, rec_mode, primary_ag, native_sub, protos, slash_eq, requirements_r_ids,
        is_active_v2, norm_prompt, tools, out_of_scope, conceptual_mirror, optimized_meta_prompt,
        bypassed, fsm_state, bypass_reason, auto_bp, gate_enabled,
    )
    for k in ("effective_tier", "ux_mode", "mission_kind", "intake"):
        state[k] = intake_seed.get(k)
    state["_intent_files"] = list(files or ())
    state["_intent_changed_lines"] = changed_lines if changed_lines is not None else intent.get("changed_lines")
    return state, eff_mode


def _build_contract_payload(
    state: Dict[str, Any], stt_info: Dict[str, Any], gate_enabled: bool, effective_mode: str,
) -> Dict[str, Any]:
    reqs, opt_prompt = state["requirements_r_ids"], state["optimized_meta_prompt"]
    hash_parts = (
        opt_prompt,
        "|".join(reqs),
        str(state.get("effective_tier") or ""),
        str(state.get("execution_lane") or ""),
        str(state.get("adr_mode") or ""),
        ",".join(str(f) for f in (state.get("_intent_files") or ())),
        str(state.get("_intent_changed_lines") if state.get("_intent_changed_lines") is not None else ""),
    )
    intent_hash = hashlib.sha256("|".join(hash_parts).encode("utf-8")).hexdigest()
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
        "adr_context_passive": str(state.get("adr_context_passive") or ""),
        "ux_mode": state.get("ux_mode") or "pro",
        "mission_kind": state.get("mission_kind"),
        "intake": state.get("intake"),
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
    ux_mode: Optional[str] = None, intake_answers: Optional[Dict[str, Any]] = None, refine_round: int = 0,
) -> Dict[str, Any]:
    norm_prompt = normalize_safe_text(prompt)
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
            ux_mode=ux_mode, intake_answers=intake_answers, refine_round=refine_round,
        )
    return _finalize_envelope_result(self, state, stt_info, gate_enabled, effective_mode, compact)
