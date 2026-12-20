# -*- coding: utf-8 -*-
"""Classificatore L0 per IntentTrack Tensor-RSI, selettore regime R0..R4 e routing Mode A/B/C/D."""

from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, List, Literal, Optional, Sequence, Tuple

try:
    from _internal.nk_session_handoff.registry_taxonomy import CRIT01_FORBIDDEN_TOOLS, FORBIDDEN_PHANTOM_MCP_TOOLS
except ImportError:  # pragma: no cover
    CRIT01_FORBIDDEN_TOOLS = ("search_web", "generate_image", "invoke_subagent", "schedule", "call_mcp_tool", "list_resources", "read_resource")
    FORBIDDEN_PHANTOM_MCP_TOOLS = ("call_mcp_tool", "list_resources", "read_resource")

from _internal.nk_common.prompt_routing_rules import QA_WRITE_BLOCK_RE, is_pure_qa_readonly_prompt
from _internal.vibe_sprint_router import _has_audit_forensic_intent, _resolve_native_subagent
from _internal.vibe_sprint_router.constants_core import (
    DASHBOARD_NODE_MAP, MODE_D_LABEL, _extract_primary_stt_clause, _has_destructive_shell_command, _normalize_explicit_mode, _parse_dashboard_selector, _sanitize_tetralogia_filenames, has_agent_manifest_cue,
)
from _internal.vibe_sprint_router.prompt_linter import _BRIEF_HEADER_PHASE_RE, _DOM04_TECHNICAL_AUDIT_KEYWORDS, _analyze_write_intent, _detect_prompt_role_conflicts, _matches_kw_boundary, is_passive_state_handoff
from _internal.vibe_sprint_router.stt_normalize import is_pure_onboarding_request
from _internal.vibe_sprint_router.validator_routing import _PROMPT_PATH_CAND_RE, build_validator_cleanroom_intent, classify_non_tier_a_path, has_unsafe_or_cross_scope_tier_paths, is_external_local_app_scope, is_validator_cleanroom_route, normalize_safe_text, resolve_fast_local_limits, strip_locale_app_prefix

IntentTrack = Literal["IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"]
IntentCategory = Literal["CODE_BUILD", "MICRO_VIBE", "SPEC_DOC", "AUDIT_RO"]

_MODE_D_READONLY_TOOLS: Tuple[str, ...] = ("read_file", "send_message")
_GOV_RO_AUDIT_TARGETS: Tuple[str, ...] = ("ste100", "asd-ste100", "skill.md", "agent.md", "plugins/nk-gate/agents/", "skill_golden_eval_set")
_GOV_RO_AUDIT_VERBS: Tuple[str, ...] = ("verifica", "controlla", "valida", "ispeziona", "audit")
_FORBIDDEN_TOOLS_SET: FrozenSet[str] = frozenset((*CRIT01_FORBIDDEN_TOOLS, *FORBIDDEN_PHANTOM_MCP_TOOLS, "read_url_content"))

_CONTROL_CUES_RE = re.compile(
    r"\b(?:audit\w*|verifica\w*|controlla\w*|controllo|ispeziona\w*|ispezione|analizza\w*|analisi|"
    r"spiega|descrivi|discovery|benchmark|censimento|mappatura|esplora|status|"
    r"stato\s+dell|read[-_\s]?only|readonly|mode\s*d|gt[-_\s]?14|come\s+funziona|"
    r"cosa\s+fa|perch[eé]|quali|quanti)\b", re.IGNORECASE,
)
_DOC_SPEC_RE = re.compile(
    r"(?:\b(?:skill\.md|agents\.md|patch_notes|concept_map|structural_tree|"
    r"implementation_plan|repo_map|tetralogia|pentad|ste100|asd-ste100|"
    r"documentazione|docstring|markdown|specifica|manuale|readme|changelog|"
    r"playbook|gemelli)\b|\.md\b)", re.IGNORECASE,
)
_OPTIMIZATION_RE = re.compile(
    r"\b(?:ottimizz\w*|optimi[sz]\w*|performance|velocizz\w*|latenza|latency|"
    r"throughput|pareto|refactor\w*|rifattorizz\w*|snell\w*|debloat|"
    r"puliz\w*|bonific\w*|codice\s+(?:inerme|morto)|"
    r"riduc\w*\s+(?:loc|cc|complessit\w*|tempi|costi)|profiling|bottleneck|"
    r"paralleli\w*|token\s+budget|kill\s+rate)\b", re.IGNORECASE,
)
_CODE_IMPL_RE = re.compile(
    r"(?:\b(?:python|fastapi|pydantic|asyncio|sqlite|pytest|endpoint|classe|"
    r"funzione|modulo|script|parser|gate|bandit|ticket|mutex|sast|dast)\b|\.(?:py|ts|tsx|js|jsx|css)\b)", re.IGNORECASE,
)
_IMPROVEMENT_RE = re.compile(
    r"\b(?:implementa\w*|svilupp\w*|crea\w*|aggiung\w*|fix\w*|corregg\w*|"
    r"sistem\w*|miglior\w*|hardening|protegg\w*|integr\w*|forgia\w*|scrivi\w*|aggiorn\w*|allinea\w*)\b", re.IGNORECASE,
)
_DOC_TARGET_ACTION_RE = re.compile(
    r"\b(?:aggiorn\w*|scriv\w*|allinea\w*|documenta\w*|redig\w*|compil\w*|rivedi|corregg\w*|crea\w*|modifica\w*|miglior\w*)\s+"
    r"(?:la\s+|il\s+|lo\s+|i\s+|gli\s+|le\s+|un\w*\s+)?(?:[a-z]+\s+){0,2}"
    r"(?:documentazione|docstring|markdown|specifica|manuale|readme|changelog|playbook|"
    r"skill\.md|agents\.md|repo_map|patch_notes|ste100|asd-ste100|[^\s,;]+\.md)\b", re.IGNORECASE,
)
_CODE_TARGET_ACTION_RE = re.compile(
    r"\b(?:implementa\w*|svilupp\w*|crea\w*|aggiung\w*|fix\w*|corregg\w*|refactor\w*|scriv\w*|aggiorn\w*|modifica\w*)\s+"
    r"(?:la\s+|il\s+|lo\s+|i\s+|un\w*\s+)?(?:[a-z]+\s+){0,2}"
    r"(?:funzione|classe|modulo|script|parser|gate|bandit|endpoint|[^\s,;]+\.(?:py|ts|tsx|js|jsx|css))\b", re.IGNORECASE,
)
_TRACK_TO_PROFILE: Dict[str, str] = {"IMPROVEMENT": "code_rsi", "OPTIMIZATION": "refactor_rsi", "DOC_SPEC": "spec_rsi", "CONTROL": "code_rsi"}
_TRACK_TO_CATEGORY: Dict[str, IntentCategory] = {"IMPROVEMENT": "CODE_BUILD", "OPTIMIZATION": "CODE_BUILD", "DOC_SPEC": "SPEC_DOC", "CONTROL": "AUDIT_RO"}
_R4_CUE_RE = re.compile(r"(?:/teamwork\b|\bteamwork\b)", re.IGNORECASE)
_R3_CUE_RE = re.compile(r"(?:/swarm\b|\b(?:swarm|sciame|multi[- ]agente|parallelo)\b)", re.IGNORECASE)
_DISJOINT_CUE_RE = re.compile(r"\b(?:swarm|sciame|multi[- ]agente|parallelo|multi[- ]dominio|disjoint|disgiunt[iae]?)\b", re.IGNORECASE)
_MODE_A_CUES: Tuple[str, ...] = (
    "allinea 1:1", "turno 4", "auto-brief", "cold review", "6 gate", "oracolo",
    "multi-file", "multifile", "2pc", "hardening", "nk-gate", "crit-01",
    "pareto", "multi-agente", "swarm", "sciame", "tier_c", "broker token",
)
_MODE_B_CUES: Tuple[str, ...] = (
    "sbfl", "ochiai", "causa radice", "rca", "falsi bug", "sprint strutturato",
    "piano di implementazione", "full-stack", "dag di kahn", "openapi",
    "dual-ledger", "blackboard", "6 skill.md", "11 skill.md", "manuale architetturale", "7 wave", "multi-wave",
)
_PHASE_HEADER_TOKENS: Tuple[str, ...] = ("fase", "phase", "livello")
_TIER_C_PATH_PREFIXES: Tuple[str, ...] = (
    "scripts/", ".agents/", "nk_genome/", "nk_tracking/oracle_holdout/", "nk_tracking/anchor/",
    "nk_tracking/commit_train/", "nk_tracking/tensor_sessions/", "nk_tracking/benchmark_suite/",
    "tests/holdout/", "tests/evals/", ".git/", "schemas/", ".github/",
)
_TIER_C_BASENAMES: FrozenSet[str] = frozenset({
    "decisions.md", "quality_baseline.json", "pytest.ini", "hooks.json", "mcp_config.json",
    "conftest.py", "oracle_lock.json", "governance_lock.json", "oracle_lock_holdout.json",
    "tensor_rsi_lock.json", "test_grid_manifest.json", "tests_holdout_lock.json",
    "active.json", "canary_v1.json", "setup.py", ".gitignore",
})


def _sanitize_tools_allowed(tools: Sequence[str]) -> List[str]:
    """Rimuove qualsiasi tool CRIT-01 o MCP fantasma dalle liste tools_allowed."""
    return [t for t in tools if t not in _FORBIDDEN_TOOLS_SET and not str(t).startswith("mcp_")]


def _detect_gov_ro_audit(text_lower: str) -> Tuple[bool, bool]:
    """Rileva target di governance e verbi read-only per audit STE100/SKILL/agenti."""
    is_gov = has_agent_manifest_cue(text_lower) or any(gk in text_lower for gk in _GOV_RO_AUDIT_TARGETS)
    return is_gov, is_gov and any(vk in text_lower for vk in _GOV_RO_AUDIT_VERBS)


def _select_mode_d_keywords(matched: List[str], has_gov_ro_verb: bool) -> List[str]:
    """Restituisce le keyword diagnostiche per l'esito Mode D."""
    return matched if matched else (["gov_ro_audit"] if has_gov_ro_verb else ["negated_write"])


def _normalize_gov_ro_domain(
    is_gov_ro_audit: bool, has_gov_ro_verb: bool, has_write_intent: bool,
    primary_ag: str, matched_sk: List[str], native_sub: str, domain_info: Dict[str, Any],
) -> Tuple[str, List[str], str, str, str]:
    """Allinea DOM-04/Oracle/NK-RSI-Auditor per audit read-only su governance senza scrittura."""
    if not is_gov_ro_audit or has_write_intent:
        return primary_ag, matched_sk, native_sub, domain_info["domain_id"], domain_info["domain_name"]
    is_builder_or_auditor = (
        has_gov_ro_verb or native_sub in ("NK-RSI-Auditor", "NK-Builder-Agent")
        or domain_info["domain_id"] == "DOM-03" or primary_ag == "NK-Python-Async-Builder"
    )
    if is_builder_or_auditor:
        return ("NK-Oracle-Evaluator", ["NK-Oracle-Evaluator", "NK-Python-Async-Builder"], "NK-RSI-Auditor", "DOM-04", "AUDIT_DAST_AND_RCA")
    return primary_ag, matched_sk, native_sub, domain_info["domain_id"], domain_info["domain_name"]


def _build_onboarding_intent(prompt: str) -> Dict[str, Any]:
    """Costruisce l'intento Mode D Read-Only O(1) per i trigger puri di onboarding."""
    return {
        "recommended_mode": "mode_d", "mode": MODE_D_LABEL, "mode_label": MODE_D_LABEL,
        "is_discovery": True, "read_only": True, "matched_keywords": ["onboarding"],
        "primary_agent": "NK-Orchestrator", "matched_skills": ["NK-Orchestrator"],
        "native_subagent": "Orchestrator-Direct", "fast_bypass_eligible": False,
        "changed_lines": 0, "role_conflicts": [], "domain_id": "DOM-01",
        "domain_name": "GOV_AND_ROUTING", "tools_allowed": _sanitize_tools_allowed(_MODE_D_READONLY_TOOLS),
        "prompt": prompt, "reason": "Pure onboarding trigger detected (ONBOARDING_BYPASS_VERIFIED).",
        "classified_track": "CONTROL", "intent_track": "CONTROL", "rsi_profile": "code_rsi",
        "recommended_regime": "R0", "regime_rationale": "Read-only/Mode D (DOM-01, files=0)",
        "quota_impact": "LOW", "effective_tier": "TIER_A", "execution_lane": "DIRECT_RO", "adr_mode": "ADR_NONE",
    }


def _build_passive_handoff_intent(prompt: str) -> Dict[str, Any]:
    """Costruisce il dizionario intento standby per Passive Session State Handoff."""
    return {
        "recommended_mode": "mode_d", "mode": MODE_D_LABEL, "mode_label": MODE_D_LABEL,
        "is_discovery": True, "read_only": True, "standby_mode": True,
        "bypass_reason": "STATE_HANDOFF_STANDBY", "matched_keywords": ["state_handoff"],
        "primary_agent": "NK-Orchestrator", "matched_skills": ["NK-Orchestrator"],
        "native_subagent": "Orchestrator-Direct", "fast_bypass_eligible": False,
        "changed_lines": 0, "role_conflicts": [], "domain_id": "DOM-01",
        "domain_name": "GOV_AND_ROUTING", "tools_allowed": _sanitize_tools_allowed(["read_file"]),
        "prompt": prompt, "reason": "Passive Session State Handoff detected (STATE_HANDOFF_STANDBY).",
    }


def _build_dashboard_selector_intent(prompt: str, sel_idx: int, explicit_mode: Optional[str]) -> Dict[str, Any]:
    """Costruisce l'intento per la selezione diretta di un nodo dashboard [0]..[4]."""
    sk_name, dom_id, dom_name, subagent, is_ro = DASHBOARD_NODE_MAP[sel_idx]
    sel_mode = explicit_mode or ("mode_d" if is_ro else "mode_c")
    sel_ro = sel_mode == "mode_d"
    mode_txt = MODE_D_LABEL if sel_ro else "Mode A/B/C (Code & Specification Routing)"
    return {
        "recommended_mode": sel_mode, "mode": mode_txt, "mode_label": mode_txt,
        "is_discovery": sel_ro, "read_only": sel_ro, "matched_keywords": [f"[{sel_idx}]"],
        "primary_agent": sk_name, "matched_skills": [sk_name], "native_subagent": subagent,
        "fast_bypass_eligible": False, "changed_lines": 0, "role_conflicts": [],
        "domain_id": dom_id, "domain_name": dom_name, "dashboard_node": sel_idx,
        "tools_allowed": _sanitize_tools_allowed(_MODE_D_READONLY_TOOLS) if sel_ro else [],
        "prompt": prompt, "reason": f"Direct NK-Orchestrator dashboard selector [{sel_idx}] -> {sk_name}.",
    }


def _resolve_mode_d_routing(
    domain_info: Dict[str, Any], is_dom04_tech_audit: bool, is_gov_ro_audit: bool
) -> Tuple[str, str, List[str], str, str]:
    """Risolve skill, sub-agente e dominio per i percorsi analitici Mode D."""
    if is_dom04_tech_audit:
        primary_ag = domain_info.get("primary_skill", "NK-Security-Auditor")
        return (
            primary_ag, domain_info.get("native_subagent", "NK-RSI-Auditor"),
            domain_info.get("matched_skills", [primary_ag]), domain_info["domain_id"], domain_info["domain_name"],
        )
    if is_gov_ro_audit:
        return "NK-Oracle-Evaluator", "NK-RSI-Auditor", ["NK-Oracle-Evaluator", "NK-Python-Async-Builder"], "DOM-04", "AUDIT_DAST_AND_RCA"
    dom_id = "DOM-02" if domain_info["domain_id"] == "DOM-03" else domain_info["domain_id"]
    dom_name = "IDEATION_AND_ARCH" if dom_id == "DOM-02" else domain_info["domain_name"]
    return "NK-System-Architect", "NK-Specifier-Agent", ["NK-System-Architect"], dom_id, dom_name


def _build_mode_d_discovery_intent(
    prompt: str, domain_info: Dict[str, Any], is_dom04_tech_audit: bool, is_gov_ro_audit: bool,
    matched: List[str], has_gov_ro_verb: bool, total_loc: int, role_conflicts: List[str],
) -> Dict[str, Any]:
    """Costruisce il risultato Mode D Read-Only Discovery."""
    primary_ag, native_sub, matched_sk, dom_id, dom_name = _resolve_mode_d_routing(domain_info, is_dom04_tech_audit, is_gov_ro_audit)
    matched_out = _select_mode_d_keywords(matched, has_gov_ro_verb)
    return {
        "recommended_mode": "mode_d", "mode": MODE_D_LABEL, "mode_label": MODE_D_LABEL,
        "is_discovery": True, "read_only": True, "matched_keywords": matched_out,
        "primary_agent": primary_ag, "matched_skills": matched_sk, "native_subagent": native_sub,
        "fast_bypass_eligible": False, "changed_lines": total_loc, "role_conflicts": role_conflicts,
        "domain_id": dom_id, "domain_name": dom_name,
        "tools_allowed": _sanitize_tools_allowed(_MODE_D_READONLY_TOOLS),
        "prompt": prompt, "reason": f"Analytical discovery intent detected via keywords: {matched_out}",
    }


def _build_standard_intent(
    prompt: str, rec_mode: str, explicit_mode: Optional[str], is_ro_mode: bool,
    fast_bypass_eligible: bool, matched: List[str], primary_ag: str, matched_sk: List[str],
    native_sub: str, total_loc: int, phase_count: int, role_conflicts: List[str],
    dom_id_out: str, dom_name_out: str,
) -> Dict[str, Any]:
    """Costruisce il risultato finale per il routing Mode A/B/C o Mode D esplicito."""
    mode_txt = MODE_D_LABEL if is_ro_mode else "Mode A/B/C (Code & Specification Routing)"
    if explicit_mode is not None:
        reason = f"Explicit mode override: {rec_mode}."
    elif rec_mode != "mode_c":
        reason = f"Escalated to {rec_mode} (changed_lines={total_loc}, phases={phase_count})."
    else:
        reason = "Standard implementation or file modification routing."
    return {
        "recommended_mode": rec_mode, "mode": mode_txt, "mode_label": mode_txt,
        "is_discovery": is_ro_mode, "read_only": is_ro_mode, "matched_keywords": matched,
        "primary_agent": primary_ag, "matched_skills": matched_sk, "native_subagent": native_sub,
        "fast_bypass_eligible": fast_bypass_eligible, "changed_lines": total_loc,
        "role_conflicts": role_conflicts, "domain_id": dom_id_out, "domain_name": dom_name_out,
        "tools_allowed": _sanitize_tools_allowed(_MODE_D_READONLY_TOOLS) if is_ro_mode else [],
        "prompt": prompt, "reason": reason,
    }


def _classify_write_track(low: str, has_write: bool) -> IntentTrack:
    has_doc, doc_target_hit, code_target_hit = bool(_DOC_SPEC_RE.search(low)), bool(_DOC_TARGET_ACTION_RE.search(low)), bool(_CODE_TARGET_ACTION_RE.search(low))
    if (has_doc and not _CODE_IMPL_RE.search(low)) or (doc_target_hit and not code_target_hit):
        return "DOC_SPEC"
    if _OPTIMIZATION_RE.search(low):
        return "OPTIMIZATION"
    if has_doc and not code_target_hit and not _IMPROVEMENT_RE.search(low):
        return "DOC_SPEC"
    if not has_write and "?" in low and not _IMPROVEMENT_RE.search(low):
        return "CONTROL"
    return "IMPROVEMENT"


_ANALYTICAL_LIGHT_EXEC_RE = re.compile(
    r"^\s*(?:esegu(?:i|ire)|run)\s+(?:un['’]?\s*|il\s+|la\s+|l['’]?\s*)?(?:audit|benchmark|controll[oi]|verific[ah]\w*|analisi|analizz\w*|discovery|review|censimento|mappatura)\b",
    re.IGNORECASE,
)


def _has_ssot_write_verb(low: str, has_negated_write: bool) -> bool:
    if has_negated_write or not QA_WRITE_BLOCK_RE.search(low):
        return False
    if "?" in low or "status" in low:
        return True
    stripped = _ANALYTICAL_LIGHT_EXEC_RE.sub("", low, count=1)
    return bool(QA_WRITE_BLOCK_RE.search(stripped))


def classify_intent_track(prompt: str) -> IntentTrack:
    """Classifica ortogonalmente il prompt in IMPROVEMENT, OPTIMIZATION, CONTROL o DOC_SPEC."""
    raw = normalize_safe_text(prompt).strip()
    if not raw or is_pure_onboarding_request(raw):
        return "CONTROL"
    low = raw.lower()
    has_write, has_negated_write = _analyze_write_intent(_sanitize_tetralogia_filenames(low))
    has_write = has_write or _has_destructive_shell_command(raw) or _has_ssot_write_verb(low, has_negated_write)
    if not has_write and (has_negated_write or is_pure_qa_readonly_prompt(raw) or _CONTROL_CUES_RE.search(low)):
        return "CONTROL"
    return _classify_write_track(low, has_write)


def resolve_intent_track_profile(track: IntentTrack) -> str:
    """Mappa l'IntentTrack classificato sul profilo RSI canonico corrispondente."""
    return _TRACK_TO_PROFILE.get(track, "code_rsi")


def resolve_intent_category(track: IntentTrack, *, is_micro: bool = False) -> IntentCategory:
    """Risolve la categoria operativa del tensore di politica."""
    if track == "CONTROL":
        return "AUDIT_RO"
    if track == "DOC_SPEC":
        return "SPEC_DOC"
    return "MICRO_VIBE" if is_micro else _TRACK_TO_CATEGORY.get(track, "CODE_BUILD")


def _regime_result(regime: str, rationale: str, quota_impact: str) -> Dict[str, str]:
    return {"recommended_regime": regime, "regime_rationale": rationale, "quota_impact": quota_impact}


def _is_r0_regime(rec_mode: str, read_only: bool, file_count: int, phase_count: int) -> bool:
    return (read_only or rec_mode == "mode_d") and file_count <= 3 and phase_count < 2


def _is_r4_regime(text: str, file_count: int) -> bool:
    _ = file_count
    return bool(_R4_CUE_RE.search(text))


def _is_r3_regime(text: str, phase_count: int, file_count: int, skill_count: int) -> bool:
    _ = (phase_count, file_count, skill_count)
    return bool(_R3_CUE_RE.search(text))


def _is_r2_regime(regime: str) -> bool:
    return str(regime or "").strip().upper() == "R2"


def _matches_r2_criteria(rec_mode: str, loc: int, max_loc: int = 250) -> bool:
    return rec_mode in ("mode_a", "mode_b") or loc > max_loc


def select_execution_regime(
    prompt_text: str, *, rec_mode: str = "mode_c", read_only: bool = False, domain_id: str = "DOM-03",
    matched_skills: Sequence[str] = (), files: Optional[Sequence[str]] = None,
    changed_lines: Optional[int] = None, phase_count: int = 0, max_fast_loc: int = 250,
) -> Dict[str, str]:
    """Seleziona il regime operativo R0..R4 e l'impatto quota senza dipendenze esterne."""
    text, file_count, skill_count, loc = prompt_text or "", len(files or ()), len(matched_skills or ()), max(0, int(changed_lines or 0))
    if _is_r0_regime(rec_mode, read_only, file_count, phase_count):
        return _regime_result("R0", f"Read-only/Mode D ({domain_id}, files={file_count})", "LOW")
    if _is_r4_regime(text, file_count):
        return _regime_result("R4", f"Vertical/Teamwork pod ({domain_id}, files={file_count})", "HIGH")
    if _is_r3_regime(text, phase_count, file_count, skill_count):
        return _regime_result("R3", f"Multi-wave/Swarm ({domain_id}, phases={phase_count}, files={file_count})", "HIGH")
    if _matches_r2_criteria(rec_mode, loc, max_fast_loc):
        return _regime_result("R2", f"Structured sprint ({domain_id}, mode={rec_mode}, files={file_count}, loc={loc})", "MEDIUM")
    return _regime_result("R1", f"Single-leaf Mode C ({domain_id}, loc={loc})", "LOW")


def _collapse_posix_dot_segments(path_str: str) -> str:
    """Normalizza segmenti '.' e '..' (inclusi dot/space finali Win32) su un path POSIX relativo."""
    segs: List[str] = []
    for raw_seg in path_str.replace("\\", "/").split("/"):
        s = raw_seg.strip()
        if s == "..":
            segs = segs[:-1]
        elif s not in ("", ".") and (seg := s.rstrip(". ")):
            segs.append(seg)
    return "/".join(segs)

def _strip_hub_and_staging_prefix(p: str) -> str:
    """Rimuove prefissi locale app, nk_hub/ e .staging/lanes/<id>/ da un path normalizzato."""
    p = strip_locale_app_prefix(p)
    if p.startswith("nk_hub/"):
        p = p[7:]
    if p.startswith(".staging/lanes/"):
        parts = p.split("/", 3)
        return parts[3] if len(parts) == 4 else p
    return p

def _normalize_tier_path(raw: Any) -> str:
    p = normalize_safe_text(raw).strip().strip("\"'`()[]{}").replace("\\", "/").lower()
    if len(p) >= 2 and p[1] == ":" and p[0].isalpha():
        p = p[2:]
    return _strip_hub_and_staging_prefix(_collapse_posix_dot_segments(p))

def _is_tier_c_path(p: str, *, is_hub: bool = False) -> bool:
    return p.startswith(_TIER_C_PATH_PREFIXES) or p.rsplit("/", 1)[-1] in _TIER_C_BASENAMES or classify_non_tier_a_path(p, is_hub=is_hub) == "TIER_C"
def _is_tier_b_path(p: str, *, is_hub: bool = False) -> bool:
    return p.startswith("tests/") or classify_non_tier_a_path(p, is_hub=is_hub) == "TIER_B"
def _has_unsafe_tier_path(raw_paths: Sequence[str], workspace_root: Any = None) -> bool:
    return has_unsafe_or_cross_scope_tier_paths(raw_paths, workspace_root) or any(not _normalize_tier_path(r) for r in raw_paths)
def _collect_raw_tier_paths(files: Optional[Sequence[str]], prompt_text: str) -> Tuple[List[str], List[str]]:
    raw_exp = [str(f).strip() for f in (files or ()) if f is not None and str(f).strip()]
    return raw_exp, raw_exp + [m for m in _PROMPT_PATH_CAND_RE.findall(normalize_safe_text(prompt_text)) if str(m).strip()]
def _is_hub_ws_scope(workspace_root: Any) -> bool:
    if workspace_root is None or not str(workspace_root).strip():
        return True
    import os as _os
    low = _os.path.abspath(str(workspace_root)).replace("\\", "/").lower()
    return "/nk_hub" in low or low.endswith("nk_hub") or ("nk proget" in low and "online" in low)
def _estimate_effective_tier(
    files: Optional[Sequence[str]], *, rec_mode: str, read_only: bool, phase_count: int, prompt_text: str = "", workspace_root: Any = None,
) -> str:
    """Stima in pure stdlib il Tier L0 (TIER_A/TIER_B/TIER_C) normalizzando path espliciti e candidati dal prompt."""
    raw_exp, raw_all = _collect_raw_tier_paths(files, prompt_text)
    if read_only and not raw_all:
        return "TIER_A"
    if _has_unsafe_tier_path(raw_all, workspace_root=workspace_root):
        return "TIER_C"
    is_hub = _is_hub_ws_scope(workspace_root)
    all_paths = [_normalize_tier_path(r) for r in raw_all]
    if any(_is_tier_c_path(p, is_hub=is_hub) for p in all_paths):
        return "TIER_C"
    if any(_is_tier_b_path(p, is_hub=is_hub) for p in all_paths):
        return "TIER_B"
    if raw_exp or read_only:
        return "TIER_A"
    return "TIER_B" if (rec_mode == "mode_a" or phase_count >= 2) else "TIER_A"


def _has_prompt_write_block(prompt_text: str) -> bool:
    """True se il prompt contiene un verbo di scrittura su artefatti SSOT."""
    low_p = str(prompt_text or "").lower()
    return _has_ssot_write_verb(low_p, _analyze_write_intent(low_p)[1]) if low_p else False


def _infer_prompt_file_count(files: Optional[Sequence[str]], prompt_text: str) -> int:
    """Conta i file target espliciti oppure i path distinti inferiti dal prompt."""
    explicit = [n for f in (files or ()) if (n := _normalize_tier_path(f))]
    if explicit:
        return len(dict.fromkeys(explicit))
    inferred = [n for m in _PROMPT_PATH_CAND_RE.findall(normalize_safe_text(prompt_text)) if (n := _normalize_tier_path(m))]
    return len(dict.fromkeys(inferred))


def _is_fast_local_lane(eff_ro: bool, tier: str, file_count: int, changed_lines: int, reg: str, prompt_text: str = "", *, max_files: int = 3, max_loc: int = 250) -> bool:
    """True se il task soddisfa i limiti della lane FAST_LOCAL."""
    eff_count = int(file_count) if int(file_count) > 0 else _infer_prompt_file_count(None, prompt_text)
    return not eff_ro and tier == "TIER_A" and 0 < eff_count <= max_files and int(changed_lines) <= max_loc and not _is_r2_regime(reg)


def _resolve_limits(ws: Any, files: Optional[Sequence[str]], prompt_text: str) -> Tuple[int, int]:
    return resolve_fast_local_limits(ws, [*list(files or ()), *_PROMPT_PATH_CAND_RE.findall(normalize_safe_text(prompt_text))])
def resolve_lane_and_adr_mode(
    recommended_regime: str, *, read_only: bool = False, file_count: int = 0, changed_lines: int = 0,
    effective_tier: str = "TIER_A", prompt_text: str = "", workspace_root: Any = None, files: Optional[Sequence[str]] = None,
) -> Dict[str, str]:
    """Risolve la lane operativa S-ADR-01 (DIRECT_RO/FAST_LOCAL/ORCHESTRATED) e la modalita ADR."""
    reg, tier = str(recommended_regime or "R1").strip().upper(), str(effective_tier or "TIER_A").strip().upper()
    write_blocked = _has_prompt_write_block(prompt_text)
    eff_ro = bool(read_only and not write_blocked)
    if eff_ro or (reg == "R0" and not write_blocked):
        return {"execution_lane": "DIRECT_RO", "adr_mode": "ADR_NONE"}
    if tier == "TIER_C" or reg in ("R3", "R4"):
        return {"execution_lane": "ORCHESTRATED", "adr_mode": "ADR_COUNCIL"}
    max_f, max_l = _resolve_limits(workspace_root, files, prompt_text)
    if _is_fast_local_lane(eff_ro, tier, file_count, changed_lines, reg, prompt_text=prompt_text, max_files=max_f, max_loc=max_l):
        return {"execution_lane": "FAST_LOCAL", "adr_mode": "ADR_NONE"}
    return {"execution_lane": "ORCHESTRATED", "adr_mode": "ADR_LITE"}


def _count_prompt_phases(effective_raw: str, text_lower: str) -> int:
    """Conta le intestazioni di fase nel prompt solo se presenti cue lessicali."""
    return len(_BRIEF_HEADER_PHASE_RE.findall(effective_raw)) if any(tok in text_lower for tok in _PHASE_HEADER_TOKENS) else 0


def _match_discovery_keywords(keywords: Sequence[str], text_lower: str) -> List[str]:
    """Restituisce le keyword di discovery presenti nel testo normalizzato."""
    return [kw for kw in keywords if _matches_kw_boundary(kw, text_lower)]


def _is_dom04_tech_audit(domain_info: Dict[str, Any], text_lower: str) -> bool:
    """Verifica se il dominio DOM-04 richiede un audit tecnico o forense."""
    if domain_info["domain_id"] != "DOM-04":
        return False
    return any(_matches_kw_boundary(tkw, text_lower) for tkw in _DOM04_TECHNICAL_AUDIT_KEYWORDS) or _has_audit_forensic_intent(text_lower)


def _is_mode_d_discovery_candidate(
    matched: List[str], has_negated_write: bool, has_gov_ro_verb: bool, has_code_files: bool,
    has_write_intent: bool, phase_count: int, changed_lines: Optional[int], explicit_mode: Optional[str],
    is_pure_qa: bool = False,
) -> bool:
    """Valuta l'ammissibilita al percorso analitico Mode D Read-Only."""
    if has_code_files or has_write_intent or phase_count >= 2 or changed_lines not in (None, 0) or explicit_mode in ("mode_a", "mode_b", "mode_c"):
        return False
    return bool(matched or has_negated_write or has_gov_ro_verb or is_pure_qa)


def _is_mode_a_escalation(phase_count: int, prompt_len: int, has_write_intent: bool, matched: List[str], text_lower: str) -> bool:
    """Determina se il prompt richiede l'escalation architetturale Mode A."""
    if phase_count >= 2 or (prompt_len > 1500 and (has_write_intent or not matched)):
        return True
    return any(_matches_kw_boundary(k, text_lower) for k in _MODE_A_CUES)


def _resolve_escalation_mode(
    explicit_mode: Optional[str], phase_count: int, prompt_len: int, has_write_intent: bool,
    matched: List[str], text_lower: str, total_loc: int, max_loc: int, max_chars: int,
) -> str:
    """Risolve la modalita operativa tra override esplicito, Mode A, B e C."""
    if explicit_mode in ("mode_a", "mode_b", "mode_c", "mode_d"):
        return explicit_mode
    if _is_mode_a_escalation(phase_count, prompt_len, has_write_intent, matched, text_lower):
        return "mode_a"
    if total_loc > max_loc or prompt_len > max_chars or any(_matches_kw_boundary(k, text_lower) for k in _MODE_B_CUES):
        return "mode_b"
    return "mode_c"


def _compute_intent_eligibility(
    rec_mode: str, has_write_intent: bool, has_code_files: bool, changed_lines: Optional[int],
    total_loc: int, max_loc: int, prompt_len: int, max_chars: int, phase_count: int, role_conflicts: List[str],
) -> Tuple[bool, bool]:
    """Calcola read-only finale ed eleggibilita al fast-bypass Mode C."""
    is_ro_mode = bool(rec_mode == "mode_d" and not has_write_intent and not has_code_files and changed_lines in (None, 0))
    fast_bypass_eligible = bool(
        rec_mode == "mode_c" and total_loc <= max_loc and prompt_len <= max_chars and phase_count < 2 and not role_conflicts
    )
    return is_ro_mode, fast_bypass_eligible


def _attach_regime_fields(
    intent: Dict[str, Any], prompt_text: str, *, files: Optional[List[str]] = None,
    changed_lines: Optional[int] = None, phase_count: int = 0, workspace_root: Any = None,
) -> Dict[str, Any]:
    """Calcola e allega recommended_regime, regime_rationale, quota_impact, effective_tier, execution_lane e adr_mode."""
    eff_loc = changed_lines if changed_lines is not None else intent.get("changed_lines")
    rec_mode = str(intent.get("recommended_mode") or "mode_c")
    is_ro = bool(intent.get("read_only", False))
    _, max_l = _resolve_limits(workspace_root, files, prompt_text)
    regime_info = select_execution_regime(
        prompt_text, rec_mode=rec_mode, read_only=is_ro, domain_id=str(intent.get("domain_id") or "DOM-03"),
        matched_skills=tuple(intent.get("matched_skills") or ()), files=files,
        changed_lines=eff_loc, phase_count=phase_count, max_fast_loc=max_l,
    )
    eff_tier = _estimate_effective_tier(files, rec_mode=rec_mode, read_only=is_ro, phase_count=phase_count, prompt_text=prompt_text, workspace_root=workspace_root)
    intent.update(regime_info)
    intent["effective_tier"] = eff_tier
    intent.update(resolve_lane_and_adr_mode(
        regime_info["recommended_regime"], read_only=is_ro,
        file_count=_infer_prompt_file_count(files, prompt_text), changed_lines=max(0, int(eff_loc or 0)),
        effective_tier=eff_tier, prompt_text=prompt_text, workspace_root=workspace_root, files=files,
    ))
    return intent


def _attach_track_fields(
    intent: Dict[str, Any], prompt_text: str, *, files: Optional[List[str]] = None,
    changed_lines: Optional[int] = None, phase_count: int = 0, workspace_root: Any = None,
) -> Dict[str, Any]:
    track = "CONTROL" if intent.get("read_only") else classify_intent_track(prompt_text)
    intent["classified_track"] = track
    intent["intent_track"] = track
    intent["rsi_profile"] = resolve_intent_track_profile(track)
    return _attach_regime_fields(intent, prompt_text, files=files, changed_lines=changed_lines, phase_count=phase_count, workspace_root=workspace_root)


def _append_readonly_cue_if_safe(matched: List[str], text_lower: str, has_code_files: bool, has_write_intent: bool) -> None:
    """Registra 'sola lettura' come cue Mode D se assenti scritture o file target."""
    if not has_code_files and not has_write_intent and _matches_kw_boundary("sola lettura", text_lower) and "sola lettura" not in matched:
        matched.append("sola lettura")


def _resolve_eff_max_loc(ws_r: Any, files: Optional[List[str]], eff_files: List[str], effective_raw: str, default_loc: int) -> int:
    ok_ext = is_external_local_app_scope(ws_r, eff_files) and _estimate_effective_tier(files, rec_mode="mode_c", read_only=False, phase_count=0, prompt_text=effective_raw, workspace_root=ws_r) == "TIER_A"
    return resolve_fast_local_limits(ws_r, eff_files)[1] if ok_ext else default_loc
def _build_routed_standard_intent(
    self: Any, prompt: str, effective_raw: str, text_lower: str, raw_text: str,
    domain_info: Dict[str, Any], matched: List[str], has_write_intent: bool,
    has_code_files: bool, changed_lines: Optional[int], phase_count: int,
    role_conflicts: List[str], total_loc: int, explicit_mode: Optional[str],
    is_gov_ro_audit: bool, has_gov_ro_verb: bool, files: Optional[List[str]] = None,
) -> Dict[str, Any]:
    primary_ag = domain_info.get("primary_skill", "NK-Python-Async-Builder")
    matched_sk = domain_info.get("matched_skills", [primary_ag])
    native_sub = domain_info.get("native_subagent", _resolve_native_subagent(domain_info["domain_id"], matched_skill=primary_ag, text=text_lower))
    primary_ag, matched_sk, native_sub, dom_id_out, dom_name_out = _normalize_gov_ro_domain(
        is_gov_ro_audit, has_gov_ro_verb, has_write_intent, primary_ag, matched_sk, native_sub, domain_info
    )
    eff_files = [*list(files or ()), *_PROMPT_PATH_CAND_RE.findall(normalize_safe_text(effective_raw))]
    eff_max_loc = _resolve_eff_max_loc(getattr(self, "workspace_root", None), files, eff_files, effective_raw, self.MODE_C_MAX_LOC)
    rec_mode = _resolve_escalation_mode(
        explicit_mode, phase_count, len(raw_text), has_write_intent, matched, text_lower,
        total_loc, eff_max_loc, self.MODE_C_MAX_PROMPT_CHARS,
    )
    is_ro_mode, fast_bypass_eligible = _compute_intent_eligibility(
        rec_mode, has_write_intent, has_code_files, changed_lines, total_loc,
        eff_max_loc, len(raw_text), self.MODE_C_MAX_PROMPT_CHARS, phase_count, role_conflicts,
    )
    return _build_standard_intent(
        prompt, rec_mode, explicit_mode, is_ro_mode, fast_bypass_eligible, matched,
        primary_ag, matched_sk, native_sub, total_loc, phase_count, role_conflicts, dom_id_out, dom_name_out,
    )

def _try_cleanroom_or_mode_d_intent(
    prompt: str, text_lower: str, domain_info: Dict[str, Any], matched: List[str], has_write_intent: bool, has_negated_write: bool,
    has_code_files: bool, phase_count: int, changed_lines: Optional[int], explicit_mode: Optional[str], total_loc: int, role_conflicts: List[str], is_pure_qa: bool, is_gov_ro_audit: bool, has_gov_ro_verb: bool,
    *, raw_text: str = "",
) -> Optional[Dict[str, Any]]:
    clean_full = (raw_text or prompt).lower()
    if (
        explicit_mode in (None, "mode_d") and not role_conflicts
        and not has_code_files and changed_lines in (None, 0) and phase_count < 2
        and is_validator_cleanroom_route(clean_full, has_write_intent, has_negated_write)
    ):
        return build_validator_cleanroom_intent(prompt, total_loc)
    if _is_mode_d_discovery_candidate(matched, has_negated_write, has_gov_ro_verb, has_code_files, has_write_intent, phase_count, changed_lines, explicit_mode, is_pure_qa=is_pure_qa):
        return _build_mode_d_discovery_intent(prompt, domain_info, _is_dom04_tech_audit(domain_info, text_lower), is_gov_ro_audit, matched, has_gov_ro_verb, total_loc, role_conflicts)
    return None

def classify_prompt_intent_impl(
    self: Any, prompt: str, files: Optional[List[str]] = None, changed_lines: Optional[int] = None, mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Classifica il prompt, attiva Mode D su discovery pura e risolve skill e sub-agente."""
    raw_text = normalize_safe_text(prompt).strip()
    explicit_mode = _normalize_explicit_mode(mode)
    if is_passive_state_handoff(raw_text):
        return _attach_track_fields(_build_passive_handoff_intent(prompt), raw_text)
    if is_pure_onboarding_request(raw_text, files=files, changed_lines=changed_lines, explicit_mode=explicit_mode):
        return _build_onboarding_intent(prompt)
    has_code_files = bool(files)
    sel_idx = _parse_dashboard_selector(raw_text)
    if sel_idx is not None and not has_code_files and changed_lines in (None, 0):
        return _attach_track_fields(_build_dashboard_selector_intent(prompt, sel_idx, explicit_mode), raw_text)
    effective_raw = _extract_primary_stt_clause(raw_text)
    text_lower = effective_raw.lower()
    matched = _match_discovery_keywords(self.DISCOVERY_KEYWORDS, text_lower)
    domain_info = self.resolve_domain_from_manifest(effective_raw)
    has_write_intent, has_negated_write = _analyze_write_intent(_sanitize_tetralogia_filenames(text_lower))
    has_write_intent = has_write_intent or _has_destructive_shell_command(raw_text) or _has_ssot_write_verb(text_lower, has_negated_write)
    is_pure_qa = (not has_write_intent) and is_pure_qa_readonly_prompt(effective_raw)
    _append_readonly_cue_if_safe(matched, text_lower, has_code_files, has_write_intent)
    phase_count = _count_prompt_phases(effective_raw, text_lower)
    role_conflicts = _detect_prompt_role_conflicts(effective_raw, text_lower=text_lower, has_write_override=has_write_intent)
    total_loc = self._estimate_changed_loc(files=files, changed_lines=changed_lines)
    is_gov_ro_audit, has_gov_ro_verb = _detect_gov_ro_audit(text_lower)
    intent = _try_cleanroom_or_mode_d_intent(prompt, text_lower, domain_info, matched, has_write_intent, has_negated_write, has_code_files, phase_count, changed_lines, explicit_mode, total_loc, role_conflicts, is_pure_qa, is_gov_ro_audit, has_gov_ro_verb, raw_text=raw_text)
    if intent is None:
        intent = _build_routed_standard_intent(self, prompt, effective_raw, text_lower, raw_text, domain_info, matched, has_write_intent, has_code_files, changed_lines, phase_count, role_conflicts, total_loc, explicit_mode, is_gov_ro_audit, has_gov_ro_verb, files=files)
    return _attach_track_fields(intent, raw_text, files=files, changed_lines=changed_lines, phase_count=phase_count, workspace_root=getattr(self, "workspace_root", None))

__all__ = ["IntentCategory", "IntentTrack", "classify_intent_track", "classify_prompt_intent_impl", "resolve_intent_category", "resolve_intent_track_profile", "resolve_lane_and_adr_mode", "select_execution_regime"]
