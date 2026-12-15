#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Motore di routing Mode A/B/C/D e Super Meta-Prompt Gate per NK Hub Generation 1.0.0-Generation.
Modulo: vibe_sprint_router.py (Lazy Facade pure-stdlib per cold-start < 350ms).
@domain_id: DOM-01
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional


def _build_router_cli_parser() -> Any:
    """Costruisce il parser CLI in modo lazy caricando argparse solo su invocazione CLI."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Router Mode A/B/C/D basato sul rischio AST e intento prompt per NK Hub Generation 1.0.0-Generation"
    )
    parser.add_argument("--test", action="store_true", help="Esegue l'autotest rapido del router")
    parser.add_argument("--prompt", "--task", dest="prompt", type=str, default="Vibe Sprint Change", help="Descrizione sintetica dell'intento")
    parser.add_argument("--prompt-file", dest="prompt_file", type=str, default=None, help="Legge il prompt da un file UTF-8")
    parser.add_argument("--stdin", action="store_true", help="Legge il prompt completo da stdin")
    parser.add_argument("--transcript", type=str, default=None, help="Percorso al file transcript.jsonl")
    parser.add_argument("--conversation-id", dest="conversation_id", type=str, default=None, help="ID conversazione per l'envelope L0")
    parser.add_argument("--lane-id", dest="lane_id", type=str, default=None, help="Lane di staging isolata (.staging/lanes/<id>/)")
    parser.add_argument("--classify-prompt", nargs="?", const="__USE_PROMPT__", default=None, help="Classifica l'intento del prompt")
    parser.add_argument("--meta-prompt-gate", action="store_true", help="Costruisce e valida MetaPromptGateContract")
    parser.add_argument("--no-gate", action="store_true", help="Disabilita il Meta-Prompt Gate")
    parser.add_argument("--compact", action="store_true", help="Attiva profilo compatto L0")
    parser.add_argument("--force-gate", action="store_true", help="Forza AWAIT_CONFIRM su Mode D")
    parser.add_argument("--mode", type=str, default=None, help="Modalita operativa opzionale")
    parser.add_argument("--files", nargs="*", default=None, help="Elenco file sorgente per il routing")
    parser.add_argument("--changed-lines", type=int, default=None, help="Righe modificate per escalation Mode C -> B")
    parser.add_argument("--validate-generated-prompt", "--lint-prompt", dest="validate_generated_prompt", nargs="?", const="__USE_PROMPT__", type=str, default=None, help="Valida un prompt contro AP-1..AP-16")
    parser.add_argument("--discovery-check", action="store_true", help="Valuta intento Mode D Read-Only Discovery")
    parser.add_argument("--capsule", action="store_true", help="Include la capsula Tier-1")
    parser.add_argument("--human-status", dest="human_status", action="store_true", help="Mostra stato umano Vibe Coding")
    parser.add_argument("--ux-mode", dest="ux_mode", choices=("vibe", "pro"), default=None, help="Profilo UX Vibe o Pro")
    parser.add_argument("--intake-answers-b64", dest="intake_answers_b64", type=str, default=None, help="Risposte L0-REFINE in Base64 JSON (<=4KB)")
    parser.add_argument("--origin-prompt", dest="origin_prompt", type=str, default=None, help="Prompt originario P1 per Dual-Hash C7 Turno 2")
    parser.add_argument("--workspace-root", "--root", dest="workspace_root", type=str, default=None, help="Root workspace o progetto esterno")
    parser.add_argument("--json", action="store_true", help="Stampa il verdetto in JSON")
    parser.add_argument("positional_prompt", nargs="*", default=[], help="Prompt posizionale opzionale")
    return parser


if __name__ == "__main__" and any(a in ("-h", "--help") for a in sys.argv[1:]):
    _build_router_cli_parser().parse_args()
    raise SystemExit(0)

_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = os.path.join(_GD, "scripts") if os.path.basename(_PD) == ".staging" else (os.path.join(os.path.dirname(os.path.dirname(_GD)), "scripts") if os.path.basename(_GD) == "lanes" and os.path.basename(os.path.dirname(_GD)) == ".staging" else _SD)
if _PROD_SD not in sys.path and os.path.isdir(_PROD_SD):
    sys.path.insert(0, _PROD_SD)

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="vibe_sprint_router")
from _internal.nk_common import make_lazy_getattr  # noqa: E402

_LAZY_EXPORT_MAP: Dict[str, str] = {
    "reconfigure_streams": "_internal.nk_common.paths",
    "_ASTDepthVisitor": "_internal.vibe_sprint_router.ast_risk_and_capsule",
    "_extract_user_text_from_record": "_internal.vibe_sprint_router.ast_risk_and_capsule",
    "_read_latest_user_input_from_transcript": "_internal.vibe_sprint_router.ast_risk_and_capsule",
    "_resolve_effective_cli_prompt": "_internal.vibe_sprint_router.ast_risk_and_capsule",
    "DOMAIN_TO_NATIVE_SUBAGENT": "_internal.vibe_sprint_router.constants_core",
    "MODE_D_KEYWORDS": "_internal.vibe_sprint_router.constants_core",
    "MODE_D_LABEL": "_internal.vibe_sprint_router.constants_core",
    "MetaPromptGateContract": "_internal.vibe_sprint_router.constants_core",
    "RoutingIntentContract": "_internal.vibe_sprint_router.constants_core",
    "_AUDIT_FORENSIC_WORD_RE": "_internal.vibe_sprint_router.constants_core",
    "_DEFAULT_WORKSPACE_ROOT": "_internal.vibe_sprint_router.constants_core",
    "_DOM04_HIGH_PRIORITY_KWS": "_internal.vibe_sprint_router.constants_core",
    "_FORGE_OVERRIDE_KEYWORDS": "_internal.vibe_sprint_router.constants_core",
    "_LARGE_PROMPT_THRESHOLD": "_internal.vibe_sprint_router.constants_core",
    "_LAST_NORM_CACHE": "_internal.vibe_sprint_router.constants_core",
    "_NOMINALIZATION_SUFFIXES": "_internal.vibe_sprint_router.constants_core",
    "_ORCHESTRATOR_ROLES": "_internal.vibe_sprint_router.constants_core",
    "_READ_ONLY_ROLES": "_internal.vibe_sprint_router.constants_core",
    "_RSI_AUDITOR_KEYWORDS": "_internal.vibe_sprint_router.constants_core",
    "_RSI_AUDITOR_SKILLS": "_internal.vibe_sprint_router.constants_core",
    "_USER_TRANSCRIPT_ROLES": "_internal.vibe_sprint_router.constants_core",
    "_ZERO_WIDTH_TRANS": "_internal.vibe_sprint_router.constants_core",
    "_get_ipc_contracts": "_internal.vibe_sprint_router.constants_core",
    "_normalize_explicit_mode": "_internal.vibe_sprint_router.constants_core",
    "_normalize_input_text": "_internal.vibe_sprint_router.constants_core",
    "_sanitize_tetralogia_filenames": "_internal.vibe_sprint_router.constants_core",
    "DASHBOARD_NODE_MAP": "_internal.vibe_sprint_router.constants_core",
    "_ANALYTICAL_INTERROGATIVE_PREFIXES": "_internal.vibe_sprint_router.constants_core",
    "_ANTI_LOOP_EXEMPT_PREFIXES": "_internal.vibe_sprint_router.constants_core",
    "_BP_ANY_RE": "_internal.vibe_sprint_router.constants_core",
    "_BP_DIRETTO_RE": "_internal.vibe_sprint_router.constants_core",
    "_BP_RAW_RE": "_internal.vibe_sprint_router.constants_core",
    "_CAMEL_GLUED_RE": "_internal.vibe_sprint_router.constants_core",
    "_CODE_SPAN_RE": "_internal.vibe_sprint_router.constants_core",
    "_DASHBOARD_SELECTOR_RE": "_internal.vibe_sprint_router.constants_core",
    "_DESTRUCTIVE_OR_WRITE_EXEMPT_BLOCKERS": "_internal.vibe_sprint_router.constants_core",
    "_EXPLICIT_BYPASS_NEG_RES": "_internal.vibe_sprint_router.constants_core",
    "_EXPLICIT_BYPASS_PHRASES": "_internal.vibe_sprint_router.constants_core",
    "_FIRST_WORD_RE": "_internal.vibe_sprint_router.constants_core",
    "_MULTI_SPACE_RE": "_internal.vibe_sprint_router.constants_core",
    "_NODE_SELECTIONS": "_internal.vibe_sprint_router.constants_core",
    "_ONBOARDING_TRIGGERS": "_internal.vibe_sprint_router.constants_core",
    "_PLAN_CONFIRMATION_PREFIXES": "_internal.vibe_sprint_router.constants_core",
    "_PUNCT_NORM_RE": "_internal.vibe_sprint_router.constants_core",
    "_SALTA_GATE_RE": "_internal.vibe_sprint_router.constants_core",
    "_SENT_SPLIT_RE": "_internal.vibe_sprint_router.constants_core",
    "_SHELL_META_EXEMPT_BLOCKERS": "_internal.vibe_sprint_router.constants_core",
    "_SHORT_CONFIRMATIONS": "_internal.vibe_sprint_router.constants_core",
    "_STT_INDEPENDENT_ACTION_START_RE": "_internal.vibe_sprint_router.constants_core",
    "_TECHNICAL_TASK_EXEMPT_BLOCKERS": "_internal.vibe_sprint_router.constants_core",
    "_VOICE_CORRECTION_MARKERS": "_internal.vibe_sprint_router.constants_core",
    "_VOICE_CORRECTION_PATTERNS": "_internal.vibe_sprint_router.constants_core",
    "_VOICE_SELF_CORRECTION_MARKERS": "_internal.vibe_sprint_router.constants_core",
    "_VOICE_SELF_CORRECTION_SPLIT_RE": "_internal.vibe_sprint_router.constants_core",
    "_extract_primary_stt_clause": "_internal.vibe_sprint_router.constants_core",
    "_parse_dashboard_selector": "_internal.vibe_sprint_router.constants_core",
    "_has_audit_forensic_intent": "_internal.vibe_sprint_router",
    "_match_granular_skills": "_internal.vibe_sprint_router",
    "_resolve_native_subagent": "_internal.vibe_sprint_router",
    "_token_matches_keyword": "_internal.vibe_sprint_router",
    "HANDOFF_V2_END_ACTIVE": "_internal.vibe_sprint_router.prompt_linter",
    "HANDOFF_V2_END_PASSIVE": "_internal.vibe_sprint_router.prompt_linter",
    "HANDOFF_V2_START_ACTIVE": "_internal.vibe_sprint_router.prompt_linter",
    "HANDOFF_V2_START_PASSIVE": "_internal.vibe_sprint_router.prompt_linter",
    "T12_END": "_internal.vibe_sprint_router.prompt_linter",
    "T12_START": "_internal.vibe_sprint_router.prompt_linter",
    "_AGENT_DIRECTIVE_CUE_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_AP10_PASSIVE_SLASH_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_AP10_PROHIBITION_CONTEXT_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_AP12_IMPERATIVE_LEAK_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_AP13_COGNITIVE_TUNNELING_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_BRIEF_HEADER_PHASE_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_CLAUSE_SPLIT_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_DOM04_TECHNICAL_AUDIT_KEYWORDS": "_internal.vibe_sprint_router.prompt_linter",
    "_HANDOFF_MUTATING_ORDER_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_HANDOFF_START_PREFIXES": "_internal.vibe_sprint_router.prompt_linter",
    "_INTRINSIC_BOOST_KEYWORDS": "_internal.vibe_sprint_router.prompt_linter",
    "_INTRINSIC_PLAN_KEYWORDS": "_internal.vibe_sprint_router.prompt_linter",
    "_OUTBOUND_CODE_EXCLUSION_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_OUTBOUND_HANDOFF_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_PROHIBITION_LINE_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_ROUTER_MANIFEST_CACHE": "_internal.vibe_sprint_router.prompt_linter",
    "_SHA256_HEX64_RE": "_internal.vibe_sprint_router.prompt_linter",
    "_STATE_HANDOFF_MARKERS": "_internal.vibe_sprint_router.prompt_linter",
    "_TECH_CAMEL_ALLOWLIST": "_internal.vibe_sprint_router.prompt_linter",
    "_detect_prompt_role_conflicts": "_internal.vibe_sprint_router.prompt_linter",
    "_is_anti_loop_confirmation": "_internal.vibe_sprint_router.prompt_linter",
    "_make_lint_violation": "_internal.vibe_sprint_router.prompt_linter",
    "is_passive_state_handoff": "_internal.vibe_sprint_router.prompt_linter",
    "lint_nk_prompt": "_internal.vibe_sprint_router.prompt_linter",
    "VibeSprintRouter": "_internal.vibe_sprint_router.router_core",
    "build_meta_prompt_envelope": "_internal.vibe_sprint_router.router_core",
    "classify_prompt_intent": "_internal.vibe_sprint_router.router_core",
    "dispatch_router_cli": "_internal.vibe_sprint_router.router_core",
    "evaluate_meta_prompt_gate": "_internal.vibe_sprint_router.router_core",
    "format_compact_env_capsule": "_internal.vibe_sprint_router.router_core",
    "format_meta_prompt_markdown": "_internal.vibe_sprint_router.router_core",
    "generate_env_capsule": "_internal.vibe_sprint_router.router_core",
    "is_gate_exempt": "_internal.vibe_sprint_router.router_core",
    "load_prewarmed_capsule": "_internal.vibe_sprint_router.router_core",
    "normalize_voice_stt_input": "_internal.vibe_sprint_router.router_core",
    "resolve_domain_from_manifest": "_internal.vibe_sprint_router.router_core",
    "resolve_intrinsic_vibe_protocols": "_internal.vibe_sprint_router.router_core",
    "run_test": "_internal.vibe_sprint_router.router_core",
    "validate_generated_prompt": "_internal.vibe_sprint_router.router_core",
    "detect_active_continuation_handoff_impl": "_internal.vibe_sprint_router.stt_normalize",
    "detect_outbound_handoff_intent_impl": "_internal.vibe_sprint_router.stt_normalize",
    "_analyze_write_intent": "_internal.vibe_sprint_router.prompt_linter",
    "_clause_bounds_at": "_internal.vibe_sprint_router.prompt_linter",
    "_has_destructive_shell_command": "_internal.vibe_sprint_router.constants_core",
    "_has_imperative_write_keyword": "_internal.vibe_sprint_router.prompt_linter",
    "_is_negated_window_12": "_internal.vibe_sprint_router.prompt_linter",
    "_ADVERSATIVE_TOKENS": "_internal.vibe_sprint_router.constants_core",
    "_ANALYTICAL_AUDIT_HEADS": "_internal.vibe_sprint_router.constants_core",
    "_COORDINATED_IMPERATIVE_PREFIX_TOKENS": "_internal.vibe_sprint_router.constants_core",
    "_DESTRUCTIVE_SHELL_CMD_RE": "_internal.vibe_sprint_router.constants_core",
    "_DOS_DEL_AFTER_SEP_RE": "_internal.vibe_sprint_router.constants_core",
    "_DOS_DEL_ARG_TAIL": "_internal.vibe_sprint_router.constants_core",
    "_DOS_DEL_AT_START_RE": "_internal.vibe_sprint_router.constants_core",
    "_EXPLANATORY_CLAUSE_START_RE": "_internal.vibe_sprint_router.constants_core",
    "_FAST_NOUN_DET_SUFFIXES": "_internal.vibe_sprint_router.constants_core",
    "_ITALIAN_NOUN_DETERMINERS": "_internal.vibe_sprint_router.constants_core",
    "_LIGHT_EXEC_VERBS": "_internal.vibe_sprint_router.constants_core",
    "_NEGATION_TOKENS": "_internal.vibe_sprint_router.constants_core",
    "_READ_ONLY_ROLES_LOWER": "_internal.vibe_sprint_router.constants_core",
    "_ROLE_CONFLICT_WRITE_RE": "_internal.vibe_sprint_router.constants_core",
    "_SINGLE_OPERA_RE": "_internal.vibe_sprint_router.constants_core",
    "_SUBORDINATE_WH_TOKENS": "_internal.vibe_sprint_router.constants_core",
    "_VERB_CONJ_TAIL": "_internal.vibe_sprint_router.constants_core",
    "_WORD_TOKEN_RE": "_internal.vibe_sprint_router.constants_core",
    "_WRITE_ROOT_GROUPS": "_internal.vibe_sprint_router.constants_core",
    "_WRITE_ROOT_PATTERNS": "_internal.vibe_sprint_router.constants_core",
    "SKILL_ROUTING_RULES": "_internal.vibe_sprint_router",
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __dir__() -> List[str]:
    """Espone i simboli pubblici lazy della facciata VibeSprintRouter."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def __getattr__(name: str) -> Any:
    return _lazy_getattr(name)


def detect_outbound_handoff_intent(text: str) -> Optional[str]:
    """Rileva l'intento di serializzazione handoff in uscita (PASSIVE_STANDBY o ACTIVE_CONTINUATION)."""
    return __getattr__("detect_outbound_handoff_intent_impl")(text)


def detect_active_continuation_handoff(text: str) -> Optional[Dict[str, Any]]:
    """Rileva un handoff V2 ACTIVE_CONTINUATION verificato."""
    return __getattr__("detect_active_continuation_handoff_impl")(text)


def main(argv: Optional[List[str]] = None) -> int:
    """Punto di ingresso CLI lazy per il router Mode A/B/C/D di NK Hub Generation."""
    __getattr__("reconfigure_streams")()
    args = _build_router_cli_parser().parse_args(argv)
    return __getattr__("dispatch_router_cli")(args)


if __name__ == "__main__":
    sys.exit(main())
