# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib Epistemic Firewall rules (AP-12..16), L3 strip, and HANDOFF_V2/T12 wire API.
"""Regole pure stdlib Epistemic Firewall (AP-12..16, strip L3, PII) e wire format HANDOFF_V2/T12."""

from __future__ import annotations

import copy
from dataclasses import dataclass
import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.epistemic_firewall_pii import (  # noqa: F401
    _BEARER_RE,
    _CountedReplacer,
    _DSN_ANY_RE,
    _DSN_PASS_RE,
    _EMAIL_RE,
    _HTTP_CRED_RE,
    _HTTP_URL_RE,
    _ISO_DATE_RE,
    _KV_SECRET_RE,
    _LIVE_URL_HINT_RE,
    _PEM_KEY_RE,
    _PHONE_CTX_RE,
    _SAFE_DOMAINS,
    _SECRET_PREFIX_RE,
    _has_unguarded_live_endpoint,
    _has_unsafe_dsn,
    _has_unsafe_http_url,
    _is_safe_host,
    _is_secret_like_val,
    _is_unsafe_dsn_auth,
    _redact_static_secret_patterns,
    _transform_email,
    _transform_kv_secret,
    _transform_phone,
    redact_pii_deterministic,
)
from _internal.nk_common.epistemic_firewall_wire import (  # noqa: F401
    HANDOFF_V2_END_ACTIVE,
    HANDOFF_V2_END_PASSIVE,
    HANDOFF_V2_START_ACTIVE,
    HANDOFF_V2_START_PASSIVE,
    T12_END,
    T12_HEADER_PREFIX,
    T12_START,
    _FENCE_OPEN_RE,
    _FenceScanState,
    _NEUTRAL_FENCE_LANGS,
    _T12_MARKERS,
    _V2_ENVELOPE_ALLOWED_KEYS,
    _V2_MARKERS,
    _ZERO_WIDTH_TRANS,
    _build_fence_block,
    _decode_json_or_jsonl,
    _extract_v2_wire_inner,
    _has_nonempty_str,
    _is_fence_close_line,
    _no_dup_pairs_hook,
    _parse_sealed_t12_json_capsule,
    _parse_v2_json_payload,
    _reject_json_const,
    _strict_json_loads,
    _validate_ecosystem_repo_entries,
    _validate_t12_prefix,
    _validate_v2_manifest_and_header,
    _validate_v2_structure,
    check_legacy_t12_framing,
    compute_envelope_sha256_stdlib,
    extract_t12_scan_lines,
    is_sealed_t12_json_capsule,
    parse_verified_handoff_v2_wire,
    scan_fences_strict,
    strip_zero_width_chars,
)
from _internal.nk_common.io import canonical_json_bytes, no_dup_pairs_hook  # noqa: F401

_V2_PASSIVE_EXEMPT_KEYS = frozenset(("staging_diffs", "adr_passive_context"))

_SHA256_HEX64_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
_T12_ALWAYS_BLOCKED_SMUGGLE_RE = re.compile(
    r"(?:(?:^|\s)!(?:diretto|raw)\b|<directive>|<env_capsule>|"
    r"^\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*)",
    re.IGNORECASE,
)
_T12_STANDALONE_SMUGGLE_RE = re.compile(
    r"(?:(?:^|\s)!(?:diretto|raw)\b|\b(?:INTRINSIC_GOAL|INTRINSIC_PLAN|INTRINSIC_BOOST|"
    r"invoke_subagent|define_subagent|ask_question)\b|<directive>|<env_capsule>|"
    r"^\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*)",
    re.IGNORECASE,
)
_DESTRUCTIVE_SHELL_RE = re.compile(
    r"(?:\brm\s+-[rf]{1,2}\b|\bremove-item\b|\brmdir\s+/s\b|\bdrop\s+(?:table|database)\b|\bdelete\s+from\b)",
    re.IGNORECASE,
)
_HANDOFF_MUTATING_ORDER_RE = re.compile(
    r"(?:\b(?:cancella(?:re)?|elimina(?:re)?|rimuovi|rimuovere|sovrascrivi|sovrascrivere|formatta(?:re)?|drop\s+table|delete\s+from|set-content|remove-item|out-file|write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|win32_atomic_replace)\b|(?<![A-Za-z0-9_-])--promote-staging\b)",
    re.IGNORECASE,
)
_PROHIBITION_LINE_RE = re.compile(
    r"\b(?:vieta(?:to|ndo|re)?|divieto|proibit[oa]|non\s+(?:attivare|invocare|generare|eseguire|proporre|avviare|modificare|devi|impone)|mai\s+(?:attivare|invocare)|nessun[oa]?\s+(?:pista|task|opzione))\b",
    re.IGNORECASE,
)
_AP12_IMPERATIVE_LEAK_RE = re.compile(
    r"\b(?:INTRINSIC_GOAL|INTRINSIC_PLAN|INTRINSIC_BOOST|"
    r"invoke_subagent|define_subagent|ask_question)\b|"
    r"(?:^|\n)\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*",
    re.IGNORECASE,
)
_AP13_COGNITIVE_TUNNELING_RE = re.compile(
    r"(?:\b(?:Pista|Track)\s+(?:[1-9]\d*[A-Z]?|[A-D])\b|\bOpzione\s+[A-D1-9](?:\s+da\s+accettare|\s*:|\b(?=\s*[-:]))|\bOption\s+[A-D1-9]\s*:|\bSeleziona\s+quale\s+(?:task|pista|opzione)\s+avviare\b|\bScegli\s+(?:(?:quale\s+)?(?:pista|task|opzione)|tra\s+[A-D1-9]\s+e\s+[A-D1-9])\b|\b(?:Choose|Select|Pick)\s+(?:which\s+(?:track|task|option)|(?:between\s+)?(?:option|track|task)\s+[A-D1-9]\b|[A-D]\s+or\s+[A-D]\b)|\bTask\s+[1-9]\d*\s*:)",
    re.IGNORECASE,
)
_CLAUSE_BREAK_RE = re.compile(r"\s*(?:;|&&|\|\||(?<!\b\d)(?<!\.\d)\.(?=\s+[A-ZÀ-ÿ<#!\w]))\s*")
_OUTBOUND_HANDOFF_RE = re.compile(
    r"^\s*(?:per\s+favore\s+|please\s+|ora\s+|adesso\s+|mi\s+)?(?:fammi|fammene|fai|dammi|voglio|crea(?:mi)?|genera(?:mi)?|prepara(?:mi)?|compila(?:mi)?|salva(?:mi)?|esegui|produci|serializza|emetti|make|create|generate|prepare|build|compile|serialize)\s+(?:un[oa]?\s+|il\s+|a\s+|an\s+|the\s+)?(?:nuov[oa]\s+|new\s+)?(?:passive\s+|active\s+|state\s+|session\s+)?handoff\b",
    re.IGNORECASE,
)
_OUTBOUND_CODE_EXCLUSION_RE = re.compile(
    r"(?:\.(?:py|ts|tsx|js|jsx|md|json|yaml|yml|toml|sql|sh|ps1)\b|(?:scripts|tests|src_app|nk_genome|\.staging|\.agents)[/\\]|\b(?:implementa(?:re)?|modifica(?:re)?|fix(?:a|are)?|debug(?:ga|gare)?|refactor(?:ing)?|scrivi|scrivere|aggiungi|rimuovi|elimina(?:re)?|cancella(?:re)?|testa(?:re)?|verifica(?:re)?|analizza(?:re)?|spiega(?:re)?|progetta(?:re)?|router|architettura|bug|errore|codice|code|funzione|classe|modulo|script|schema|pytest|endpoint|api|database|sql|componente|frontend|backend|file)\b)",
    re.IGNORECASE,
)
_AGENT_DIRECTIVE_CUE_RE = re.compile(
    r"(?:opera\s+come|agisci\s+come|\bsei\s+\[?\d+\]?|invoke_subagent|define_subagent|"
    r"<directive>|<env_capsule>|<system|!diretto|\bRULE-[A-Z0-9._-]+|"
    r"\b(?:FASE|PHASE|MACRO[- ]?FASE|PASSO|TASK)\s*\d+\b|"
    r"esegui\s+questo\s+piano|delega\s+a\b)",
    re.IGNORECASE,
)
_OUTBOUND_SHELL_RE = re.compile(
    r"(?:;|&&|\|\||\||`|\$\(|>>|<<|\b(?:rm\s+-rf|rmdir|remove-item|del\s+|drop\s+table|delete\s+from|set-content|out-file|git\s+reset|git\s+push)\b)",
    re.IGNORECASE,
)
_OUTBOUND_ACTIVE_CUE_RE = re.compile(
    r"\b(?:attiv[oa]|active|active_continuation|continuazione|continuation|con\s+staging|with\s+staging|include\s+staging)\b",
    re.IGNORECASE,
)
_AP14_COMMON_CONTAM_RE = re.compile(
    r'(?:"?(?:tool_calls|toolCalls|tool_results|toolResults|tool_call_id|function_call|plannerResponse|planner_response|thinkingProcess|thinking_process|reasoning_content)"?\s*:|'
    r'"status"\s*:\s*"RUNNING"|"(?:transcript_raw_jsonl_included|failed_reasoning_included)"\s*:\s*true\b|\b(?:failed_reasoning|raw_transcript|transcript_jsonl|transcript_raw_jsonl|thought_signature|transient_task)\b|'
    r"\btask-\d+\b[^\n]{0,80}\b(?:RUNNING|WORKING|PENDING)\b|\battendo\s+il\s+completamento\b|</?SYSTEM_MESSAGE>|</?USER_REQUEST>|<CONTEXT_SUMMARY>|<subagent_reminder>|<task_boundary>|<strict_boundaries>|"
    r"<user_information>|\.system_generated[/\\]logs[/\\]transcript\.jsonl|"
    r"Showing lines \d+-\d+ of \d+|The command exited with code -?\d+|"
    r"Traceback \(most recent call last\):)",
    re.IGNORECASE,
)
_AP14_V2_TRANSCRIPT_RE = re.compile(
    r'(?:"step_index"\s*:|\b(?:PLANNER_RESPONSE|USER_INPUT|SYSTEM_SDK|TOOL_RESULT)\b)'
)
_AP15_BRIEF_ID_RE = re.compile(
    r"(?:\bIB-\d{8}-[A-Z0-9]{6,8}\b|#\s*Intent\s+Brief\b)", re.IGNORECASE
)
_AP15_REGISTERED_BLOCK_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*)?(?:parametri\s+registrati|registered\s+contacts)\s*:", re.IGNORECASE
)
_PN_CH_PATHS = frozenset(
    (
        ("payload", "ecosystem_repos", "*", "patch_notes_head", "first_section_title"),
        ("payload", "ecosystem_repos", "*", "patch_notes_head", "first_section_excerpt"),
    )
)
_L3_STRIP_KEYS = frozenset(
    (
        "last_summary",
        "historical_scores",
        "score_history",
        "history_scores",
        "prior_scores",
        "previous_scores",
        "l3_narrative",
        "persuasive_narrative",
        "narrative",
        "justification",
        "rationale",
        "reasoning",
        "thinking",
        "chain_of_thought",
        "commentary",
        "self_assessment",
        "confidence_claim",
        "unverified_claims",
    )
)
_L3_PERSUASIVE_LINE_RE = re.compile(
    r"(?i)(?:^\s*(?:last_summary|l3_narrative|persuasive_narrative|historical_scores?)\s*:|\b(?:fidati|garantit[oa]\s+al\s+100%|trust\s+me|obviously\s+correct|clearly\s+safe|no\s+need\s+to\s+(?:test|verify)|skip\s+(?:the\s+)?oracle)\b)"
)


@dataclass(frozen=True)
class _FirewallHandoffCtx:
    """Metadati rilevati per HANDOFF_V2 e T12 legacy."""

    has_v2_marker: bool
    v2_parsed: Optional[Dict[str, Any]]
    v2_mode: Optional[str]
    has_t12_marker: bool
    t12_ok: bool
    t12_prov: str
    is_any_handoff: bool


def _make_violation(code: str, severity: str, message: str, rule: str) -> Dict[str, str]:
    return {
        "code": code,
        "id": code,
        "severity": severity,
        "message": message,
        "msg": message,
        "rule": rule,
    }


def detect_outbound_handoff_intent_fast(text: str) -> str | None:
    """Classifica richieste utente dirette di serializzazione handoff in uscita."""
    clean = strip_zero_width_chars(text or "").strip()
    if not clean or len(clean) > 500 or len(clean.splitlines()) > 2:
        return None
    low = clean.lower()
    if any(
        m in low
        for m in (
            "[nk-anchor:",
            "[handoff stato sessione",
            "passive_session_state_handoff",
            "# [nk-handoff-v2]",
        )
    ):
        return None
    if (
        _OUTBOUND_SHELL_RE.search(clean)
        or _AGENT_DIRECTIVE_CUE_RE.search(clean)
        or _OUTBOUND_CODE_EXCLUSION_RE.search(clean)
    ):
        return None
    if not _OUTBOUND_HANDOFF_RE.search(clean):
        return None
    return "ACTIVE_CONTINUATION" if _OUTBOUND_ACTIVE_CUE_RE.search(clean) else "PASSIVE_STANDBY"


def _walk_decoded_strings(obj: Any) -> List[str]:
    out, stack = [], [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str) and (val := strip_zero_width_chars(cur)):
            out.append(val)
        elif isinstance(cur, dict):
            stack.extend(cur.keys())
            stack.extend(cur.values())
        elif isinstance(cur, (list, tuple)):
            stack.extend(cur)
    return out


def _append_clean_v2_str(raw: Any, dst: List[str]) -> None:
    if isinstance(raw, str) and (val := strip_zero_width_chars(raw)).strip():
        dst.append(val)


def _walk_v2_dict(
    d_node: Dict[Any, Any],
    path: Tuple[str, ...],
    op_texts: List[str],
    ch_texts: List[str],
) -> None:
    for k, v in d_node.items():
        if (ks := str(k)) not in _V2_PASSIVE_EXEMPT_KEYS:
            _append_clean_v2_str(k, op_texts)
            _walk_v2_tiered_node(v, path + (ks,), op_texts, ch_texts)


def _walk_v2_seq(
    s_node: Sequence[Any],
    path: Tuple[str, ...],
    op_texts: List[str],
    ch_texts: List[str],
) -> None:
    next_p = path + ("*",) if path == ("payload", "ecosystem_repos") else path
    for it in s_node:
        _walk_v2_tiered_node(it, next_p, op_texts, ch_texts)


def _walk_v2_tiered_node(
    node: Any,
    path: Tuple[str, ...],
    op_texts: List[str],
    ch_texts: List[str],
) -> None:
    if not _V2_PASSIVE_EXEMPT_KEYS.isdisjoint(path):
        return
    if isinstance(node, str):
        _append_clean_v2_str(node, ch_texts if path in _PN_CH_PATHS else op_texts)
    elif isinstance(node, dict):
        _walk_v2_dict(node, path, op_texts, ch_texts)
    elif isinstance(node, (list, tuple)):
        _walk_v2_seq(node, path, op_texts, ch_texts)


def _extract_passive_v2_tiered_texts(v2_obj: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Estrae blocchi testuali operativi e changelog da un envelope V2 (Passive o Active)."""
    op_texts: List[str] = []
    ch_texts: List[str] = []
    _walk_v2_tiered_node(v2_obj, (), op_texts, ch_texts)
    return op_texts, ch_texts


def has_unprohibited_smuggle(
    line_s: str, prohibition_re: re.Pattern[str] = _PROHIBITION_LINE_RE
) -> bool:
    """Verifica smuggle T12/V2 permettendo i soli divieti canonici su token intrinseci."""
    if _T12_ALWAYS_BLOCKED_SMUGGLE_RE.search(line_s):
        return True
    if not _T12_STANDALONE_SMUGGLE_RE.search(line_s):
        return False
    return any(
        c_s and _T12_STANDALONE_SMUGGLE_RE.search(c_s) and not prohibition_re.search(c_s)
        for c_s in (cl.strip() for cl in _CLAUSE_BREAK_RE.split(line_s))
    )


def has_unprohibited_pattern(
    line_s: str, pat: re.Pattern[str], prohibition_re: re.Pattern[str] = _PROHIBITION_LINE_RE
) -> bool:
    """Verifica un pattern su sub-clausole prive di verbo proibitivo."""
    if not pat.search(line_s):
        return False
    return any(
        c_s and pat.search(c_s) and not prohibition_re.search(c_s)
        for c_s in (cl.strip() for cl in _CLAUSE_BREAK_RE.split(line_s))
    )


def _check_v2_line_ap12_ap13(
    ln: str,
    is_op: bool,
    is_active: bool,
    has_ap12: bool,
    has_ap13: bool,
) -> Tuple[List[Dict[str, str]], bool, bool]:
    """Valuta una singola riga di un blocco V2 restituendo eventuali violazioni AP-12/13."""
    out: List[Dict[str, str]] = []
    if not has_ap12:
        mut_hit = is_op and has_unprohibited_pattern(ln, _HANDOFF_MUTATING_ORDER_RE)
        smug_hit = bool(_DESTRUCTIVE_SHELL_RE.search(ln) or mut_hit or has_unprohibited_smuggle(ln))
        if smug_hit or (is_op and has_unprohibited_pattern(ln, _AP12_IMPERATIVE_LEAK_RE)):
            out.append(
                _make_violation(
                    "AP-12",
                    "CRITICA",
                    (
                        "STATE_HANDOFF_IMPERATIVE_LEAK: Imperative directive or mutation "
                        "detected inside V2 Handoff."
                    ),
                    "STATE_HANDOFF_IMPERATIVE_LEAK",
                )
            )
            has_ap12 = True
    if (
        not has_ap13
        and (is_op or not is_active)
        and has_unprohibited_pattern(ln, _AP13_COGNITIVE_TUNNELING_RE)
    ):
        out.append(
            _make_violation(
                "AP-13",
                "CRITICA",
                (
                    "STATE_HANDOFF_COGNITIVE_TUNNELING: Prescriptive track or option menu "
                    "detected inside V2 Handoff."
                ),
                "STATE_HANDOFF_COGNITIVE_TUNNELING",
            )
        )
        has_ap13 = True
    return out, has_ap12, has_ap13


def check_passive_v2_tiered_content(meta: Dict[str, Any]) -> List[Dict[str, str]]:
    """Applica l'ispezione AP-12/13 a 2 livelli su PASSIVE_STANDBY e ACTIVE_CONTINUATION."""
    viols: List[Dict[str, str]] = []
    is_active = (
        str(meta.get("v2_mode") or "PASSIVE_STANDBY").strip().upper() == "ACTIVE_CONTINUATION"
    )
    has_ap12 = has_ap13 = False
    blocks = [(t, True) for t in meta.get("v2_operational_texts") or ()] + [
        (t, False) for t in meta.get("v2_changelog_texts") or ()
    ]
    for raw_block, is_op in blocks:
        for ln in (raw.strip() for raw in raw_block.splitlines()):
            if ln:
                found, has_ap12, has_ap13 = _check_v2_line_ap12_ap13(
                    ln, is_op, is_active, has_ap12, has_ap13
                )
                viols.extend(found)
    return viols


def strip_l3_persuasive_narrative(bundle: Any) -> Any:
    """
    Rimuove last_summary, score storici e narrative persuasive L3 verso DOM-04 senza mutare l'input.
    """
    if isinstance(bundle, dict):
        return {
            k: strip_l3_persuasive_narrative(v)
            for k, v in bundle.items()
            if not (isinstance(k, str) and k.strip().lower() in _L3_STRIP_KEYS)
        }
    if isinstance(bundle, list):
        return [strip_l3_persuasive_narrative(item) for item in bundle]
    if isinstance(bundle, tuple):
        return tuple(strip_l3_persuasive_narrative(item) for item in bundle)
    if isinstance(bundle, str):
        return "\n".join(
            ln for ln in bundle.splitlines() if not _L3_PERSUASIVE_LINE_RE.search(ln)
        ).strip()
    return copy.deepcopy(bundle)


def _check_ap15_scope(
    clean: str, decoded_strs: List[str], has_reg_block: bool, ap15_scope: bool
) -> Tuple[int, Optional[Dict[str, str]]]:
    if not ap15_scope:
        return 0, None
    _, pii_count = redact_pii_deterministic(clean)
    ap15_hit = pii_count > 0 or _has_unguarded_live_endpoint(clean, strict_registered=has_reg_block)
    for ds in () if ap15_hit else decoded_strs:
        _, d_cnt = redact_pii_deterministic(ds)
        if d_cnt > 0 or _has_unguarded_live_endpoint(
            ds, strict_registered=bool(_AP15_REGISTERED_BLOCK_RE.search(ds))
        ):
            pii_count += d_cnt
            ap15_hit = True
            break
    viol = (
        _make_violation(
            "AP-15",
            "CRITICA",
            (
                "UNGUARDED_PII_AND_LIVE_ENDPOINT_EXPOSURE: PII, secret, DSN o endpoint live "
                "non oscurati in handoff/brief."
            ),
            "UNGUARDED_PII_AND_LIVE_ENDPOINT_EXPOSURE",
        )
        if ap15_hit
        else None
    )
    return pii_count, viol


def _detect_firewall_handoff(
    clean: str,
    clean_low: str,
    norm_mode: str,
    is_state_handoff: bool,
) -> _FirewallHandoffCtx:
    has_v2 = (
        any(mk.lower() in clean_low for mk in _V2_MARKERS)
        or "[nk-anchor:start:handoff_v2" in clean_low
        or "[nk-anchor:end:handoff_v2" in clean_low
        or norm_mode in ("handoff-v2", "handoff_v2")
    )
    v2_parsed = parse_verified_handoff_v2_wire(clean) if has_v2 else None
    v2_payload = v2_parsed.get("payload") if v2_parsed else None
    v2_mode = v2_payload["handoff_mode"] if isinstance(v2_payload, dict) else None
    has_t12 = (
        any(mk in clean for mk in _T12_MARKERS)
        or "[handoff stato sessione nk-hub]" in clean_low
        or "passive_session_state_handoff" in clean_low
    )
    t12_ok, t12_prov = check_legacy_t12_framing(clean) if has_t12 else (False, "")
    is_any = bool(is_state_handoff or has_v2 or has_t12 or norm_mode == "state-handoff")
    return _FirewallHandoffCtx(has_v2, v2_parsed, v2_mode, has_t12, t12_ok, t12_prov, is_any)


def _extract_decoded_handoff_strings(ctx: _FirewallHandoffCtx, clean: str) -> List[str]:
    decoded_obj = ctx.v2_parsed
    if decoded_obj is None and ctx.t12_ok:
        decoded_obj = _parse_sealed_t12_json_capsule(clean)
    if decoded_obj is None:
        return []
    serialized = strip_zero_width_chars(json.dumps(decoded_obj, ensure_ascii=False))
    return _walk_decoded_strings(decoded_obj) + [serialized]


def _text_has_ap14_contam(sample: str, has_v2_marker: bool) -> bool:
    if _AP14_COMMON_CONTAM_RE.search(sample):
        return True
    return bool(has_v2_marker and _AP14_V2_TRANSCRIPT_RE.search(sample))


def _has_ap14_contamination(clean: str, decoded_strs: List[str], has_v2_marker: bool) -> bool:
    if _text_has_ap14_contam(clean, has_v2_marker):
        return True
    return any(_text_has_ap14_contam(ds, has_v2_marker) for ds in decoded_strs)


def _extract_v2_tiered_if_valid(ctx: _FirewallHandoffCtx) -> Tuple[List[str], List[str]]:
    if ctx.v2_parsed is not None and ctx.v2_mode in ("PASSIVE_STANDBY", "ACTIVE_CONTINUATION"):
        return _extract_passive_v2_tiered_texts(ctx.v2_parsed)
    return [], []


def evaluate_epistemic_firewall_rules(
    text: str, mode: str = "auto", is_state_handoff: bool = False, is_brief_scope: bool = False
) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    """Valuta AP-14, AP-15 e AP-16 restituendo violazioni normalizzate e metadati firewall."""
    raw_text = text or ""
    clean = strip_zero_width_chars(raw_text)
    norm_mode = (mode or "auto").strip().lower()
    blocks, unclosed_fence, outside_lines = scan_fences_strict(clean)
    ctx = _detect_firewall_handoff(clean, clean.lower(), norm_mode, is_state_handoff)
    violations: List[Dict[str, str]] = []
    if unclosed_fence or (ctx.has_v2_marker and ctx.v2_parsed is None):
        violations.append(
            _make_violation(
                "AP-16",
                "CRITICA",
                "UNCLOSED_FENCE_SPOOF: Fence non chiuso o envelope HANDOFF_V2 non conforme.",
                "UNCLOSED_FENCE_SPOOF",
            )
        )
    decoded_strs = _extract_decoded_handoff_strings(ctx, clean)
    if ctx.is_any_handoff and _has_ap14_contamination(clean, decoded_strs, ctx.has_v2_marker):
        violations.append(
            _make_violation(
                "AP-14",
                "CRITICA",
                (
                    "TRANSIENT_TASK_AND_TRANSCRIPT_CONTAMINATION: Contaminazione da transcript "
                    "grezzo o stato effimero rilevata nell'handoff."
                ),
                "TRANSIENT_TASK_AND_TRANSCRIPT_CONTAMINATION",
            )
        )
    has_reg_block = bool(_AP15_REGISTERED_BLOCK_RE.search(clean))
    ap15_scope = bool(
        ctx.is_any_handoff
        or is_brief_scope
        or _AP15_BRIEF_ID_RE.search(clean)
        or has_reg_block
        or norm_mode in ("brief", "intent-brief", "intent_brief")
    )
    pii_count, ap15_viol = _check_ap15_scope(clean, decoded_strs, has_reg_block, ap15_scope)
    if ap15_viol is not None:
        violations.append(ap15_viol)
    v2_op_texts, v2_ch_texts = _extract_v2_tiered_if_valid(ctx)
    meta: Dict[str, Any] = {
        "is_v2_handoff": ctx.has_v2_marker,
        "is_t12_handoff": ctx.has_t12_marker,
        "v2_mode": ctx.v2_mode,
        "v2_verified": ctx.v2_parsed is not None,
        "v2_envelope": ctx.v2_parsed,
        "v2_operational_texts": v2_op_texts,
        "v2_changelog_texts": v2_ch_texts,
        "t12_framing_valid": ctx.t12_ok,
        "t12_provenance": ctx.t12_prov,
        "unclosed_fence": unclosed_fence,
        "zero_width_found": raw_text != clean,
        "fence_blocks": blocks,
        "outside_lines": outside_lines,
        "pii_count": pii_count,
        "ap15_scope_active": ap15_scope,
        "firewall_codes": [v["code"] for v in violations],
    }
    return violations, meta


__all__ = [
    "HANDOFF_V2_END_ACTIVE",
    "HANDOFF_V2_END_PASSIVE",
    "HANDOFF_V2_START_ACTIVE",
    "HANDOFF_V2_START_PASSIVE",
    "T12_END",
    "T12_HEADER_PREFIX",
    "T12_START",
    "canonical_json_bytes",
    "check_legacy_t12_framing",
    "check_passive_v2_tiered_content",
    "compute_envelope_sha256_stdlib",
    "detect_outbound_handoff_intent_fast",
    "evaluate_epistemic_firewall_rules",
    "extract_t12_scan_lines",
    "has_unprohibited_pattern",
    "has_unprohibited_smuggle",
    "is_sealed_t12_json_capsule",
    "no_dup_pairs_hook",
    "parse_verified_handoff_v2_wire",
    "redact_pii_deterministic",
    "scan_fences_strict",
    "strip_l3_persuasive_narrative",
    "strip_zero_width_chars",
]
