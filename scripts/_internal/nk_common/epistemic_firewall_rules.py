# -*- coding: utf-8 -*-
"""Regole pure stdlib Epistemic Firewall (AP-12..16, strip L3, PII) e wire format HANDOFF_V2/T12."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import re
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.io import canonical_json_bytes, no_dup_pairs_hook

HANDOFF_V2_START_PASSIVE: str = "[NK-ANCHOR:START:HANDOFF_V2:PASSIVE_STANDBY]"
HANDOFF_V2_END_PASSIVE: str = "[NK-ANCHOR:END:HANDOFF_V2:PASSIVE_STANDBY]"
HANDOFF_V2_START_ACTIVE: str = "[NK-ANCHOR:START:HANDOFF_V2:ACTIVE_CONTINUATION]"
HANDOFF_V2_END_ACTIVE: str = "[NK-ANCHOR:END:HANDOFF_V2:ACTIVE_CONTINUATION]"
T12_START: str = "[NK-ANCHOR:START:PASSIVE_STATE_HANDOFF]"
T12_END: str = "[NK-ANCHOR:END:PASSIVE_STATE_HANDOFF]"
T12_HEADER_PREFIX: str = "# [HANDOFF STATO SESSIONE NK-HUB] (Template 12: PASSIVE_SESSION_STATE_HANDOFF)"

_ZERO_WIDTH_TRANS = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")
_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})([^\n`~]*)$")
_NEUTRAL_FENCE_LANGS = frozenset(("", "text", "txt", "plain", "log", "diff"))
_no_dup_pairs_hook = no_dup_pairs_hook
_V2_ENVELOPE_ALLOWED_KEYS = frozenset((
    "schema_version", "handoff_id", "manifest", "payload", "pii_redacted_count", "external_live_calls_prohibited",
    "canonical_bootstrap_cmd", "envelope_sha256", "version", "milestone", "conversation_id", "steps",
    "steps_tail_window", "tokens", "actual_tokens", "estimated_tokens", "turn", "turn_phase", "handoff_template",
    "standby_mode", "baseline_tests", "baseline_pass_rate_pct", "prompt_lint", "state_sha256", "staging_state_sha256",
    "dirty_files", "project_root", "project_dirty_files", "stash_patch", "unverified_claims", "intent_brief_path",
    "intent_brief_sha256", "pending_actions", "last_summary", "last_failed_checks", "adr_passive_context",
))
_V2_PASSIVE_EXEMPT_KEYS = frozenset(("staging_diffs", "adr_passive_context"))

_SHA256_HEX64_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
_T12_ALWAYS_BLOCKED_SMUGGLE_RE = re.compile(r"(?:(?:^|\s)!(?:diretto|raw)\b|<directive>|<env_capsule>|^\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*)", re.IGNORECASE)
_T12_STANDALONE_SMUGGLE_RE = re.compile(r"(?:(?:^|\s)!(?:diretto|raw)\b|\b(?:INTRINSIC_GOAL|INTRINSIC_PLAN|INTRINSIC_BOOST|invoke_subagent|define_subagent|ask_question)\b|<directive>|<env_capsule>|^\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*)", re.IGNORECASE)
_DESTRUCTIVE_SHELL_RE = re.compile(r"(?:\brm\s+-[rf]{1,2}\b|\bremove-item\b|\brmdir\s+/s\b|\bdrop\s+(?:table|database)\b|\bdelete\s+from\b)", re.IGNORECASE)
_HANDOFF_MUTATING_ORDER_RE = re.compile(r"(?:\b(?:cancella(?:re)?|elimina(?:re)?|rimuovi|rimuovere|sovrascrivi|sovrascrivere|formatta(?:re)?|drop\s+table|delete\s+from|set-content|remove-item|out-file|write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|win32_atomic_replace)\b|(?<![A-Za-z0-9_-])--promote-staging\b)", re.IGNORECASE)
_PROHIBITION_LINE_RE = re.compile(r"\b(?:vieta(?:to|ndo|re)?|divieto|proibit[oa]|non\s+(?:attivare|invocare|generare|eseguire|proporre|avviare|modificare|devi|impone)|mai\s+(?:attivare|invocare)|nessun[oa]?\s+(?:pista|task|opzione))\b", re.IGNORECASE)
_AP12_IMPERATIVE_LEAK_RE = re.compile(r"\b(?:INTRINSIC_GOAL|INTRINSIC_PLAN|INTRINSIC_BOOST|invoke_subagent|define_subagent|ask_question)\b|(?:^|\n)\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*", re.IGNORECASE)
_AP13_COGNITIVE_TUNNELING_RE = re.compile(
    r"(?:\b(?:Pista|Track)\s+(?:[1-9]\d*[A-Z]?|[A-D])\b|\bOpzione\s+[A-D1-9](?:\s+da\s+accettare|\s*:|\b(?=\s*[-:]))|\bOption\s+[A-D1-9]\s*:|\bSeleziona\s+quale\s+(?:task|pista|opzione)\s+avviare\b|\bScegli\s+(?:(?:quale\s+)?(?:pista|task|opzione)|tra\s+[A-D1-9]\s+e\s+[A-D1-9])\b|\b(?:Choose|Select|Pick)\s+(?:which\s+(?:track|task|option)|(?:between\s+)?(?:option|track|task)\s+[A-D1-9]\b|[A-D]\s+or\s+[A-D]\b)|\bTask\s+[1-9]\d*\s*:)",
    re.IGNORECASE,
)
_CLAUSE_BREAK_RE = re.compile(r"\s*(?:;|&&|\|\||(?<!\b\d)(?<!\.\d)\.(?=\s+[A-ZÀ-ÿ<#!\w]))\s*")
_OUTBOUND_HANDOFF_RE = re.compile(r"^\s*(?:per\s+favore\s+|please\s+|ora\s+|adesso\s+|mi\s+)?(?:fammi|fammene|fai|dammi|voglio|crea(?:mi)?|genera(?:mi)?|prepara(?:mi)?|compila(?:mi)?|salva(?:mi)?|esegui|produci|serializza|emetti|make|create|generate|prepare|build|compile|serialize)\s+(?:un[oa]?\s+|il\s+|a\s+|an\s+|the\s+)?(?:nuov[oa]\s+|new\s+)?(?:passive\s+|active\s+|state\s+|session\s+)?handoff\b", re.IGNORECASE)
_OUTBOUND_CODE_EXCLUSION_RE = re.compile(r"(?:\.(?:py|ts|tsx|js|jsx|md|json|yaml|yml|toml|sql|sh|ps1)\b|(?:scripts|tests|src_app|nk_genome|\.staging|\.agents)[/\\]|\b(?:implementa(?:re)?|modifica(?:re)?|fix(?:a|are)?|debug(?:ga|gare)?|refactor(?:ing)?|scrivi|scrivere|aggiungi|rimuovi|elimina(?:re)?|cancella(?:re)?|testa(?:re)?|verifica(?:re)?|analizza(?:re)?|spiega(?:re)?|progetta(?:re)?|router|architettura|bug|errore|codice|code|funzione|classe|modulo|script|schema|pytest|endpoint|api|database|sql|componente|frontend|backend|file)\b)", re.IGNORECASE)
_AGENT_DIRECTIVE_CUE_RE = re.compile(r"(?:opera\s+come|agisci\s+come|\bsei\s+\[?\d+\]?|invoke_subagent|define_subagent|<directive>|<env_capsule>|<system|!diretto|\bRULE-[A-Z0-9._-]+|\b(?:FASE|PHASE|MACRO[- ]?FASE|PASSO|TASK)\s*\d+\b|esegui\s+questo\s+piano|delega\s+a\b)", re.IGNORECASE)
_OUTBOUND_SHELL_RE = re.compile(r"(?:;|&&|\|\||\||`|\$\(|>>|<<|\b(?:rm\s+-rf|rmdir|remove-item|del\s+|drop\s+table|delete\s+from|set-content|out-file|git\s+reset|git\s+push)\b)", re.IGNORECASE)
_OUTBOUND_ACTIVE_CUE_RE = re.compile(r"\b(?:attiv[oa]|active|active_continuation|continuazione|continuation|con\s+staging|with\s+staging|include\s+staging)\b", re.IGNORECASE)
_PEM_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|(?=\n\n)|\Z)")
_DSN_PASS_RE = re.compile(r"\b(?:postgres(?:ql)?|mysql|mongodb|redis|amqp|smtp)s?(?:\+[a-z0-9_]+)?://[^:\s\"'`<>]*:(?!\[REDACTED_SECRET\])[^\s@\"'`<>]+@[^\s\"'`<>]+", re.IGNORECASE)
_HTTP_CRED_RE = re.compile(r"\bhttps?://[^:\s\"'`<>/?#]+:(?!\[REDACTED_SECRET\])[^\s@\"'`<>/?#]+@[^\s\"'`<>]+", re.IGNORECASE)
_BEARER_RE = re.compile(r"\bBearer\s+(?!\[REDACTED_SECRET\])[A-Za-z0-9._~+/-]{10,}=*", re.IGNORECASE)
_SECRET_PREFIX_RE = re.compile(r"\b(?:sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|xox[baprs]-[0-9A-Za-z-]{10,}|AKIA[0-9A-Z]{16})\b")
_KV_SECRET_RE = re.compile(
    r'(?i)(["\']?\b(?:api_key|apikey|oauth_token|access_token|refresh_token|client_secret|smtp_pass(?:word)?|db_pass(?:word)?|'
    r'secret_key|password|passwd|db_pwd|user_pwd|smtp_pwd|jwt_secret|private_key|auth_token|signing_key|webhook_secret)\b["\']?\s*)([:=])(\s*)(["\']?)'
    r'(?!\[REDACTED_SECRET\]|<[^>]+>|YOUR_[A-Z_]+|\$\{?[A-Z0-9_]+\}?|None\b|null\b|true\b|false\b|str\b|Optional\b|'
    r'os\.environ\b|(?:os\.)?getenv\(|request\.|self\.|settings\.|config\.|Field\(|env\.)([^\s"\',;}\])]{6,})(["\']?)'
)
_EMAIL_RE = re.compile(r"\b(?!git@[A-Za-z0-9.-]+:)([A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|localhost))\b(?!:[A-Za-z0-9_./~-])")
_PHONE_CTX_RE = re.compile(r"((?:tel:|whatsapp:|wa\.me/|\b(?:tel|telefono|phone|cell|cellulare|mobile|whatsapp|wa)(?:\s*[:=]\s*|\s+)))(\+?\d[\d\s().-]{6,18}\d)", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SAFE_DOMAINS = ("localhost", "example.com", "example.org", "example.net", "test.local", "invalid", "json-schema.org", "w3.org", "www.w3.org")
_DSN_ANY_RE = re.compile(r"\b(?:postgres(?:ql)?|mysql|mongodb|redis|amqp|smtp)s?(?:\+[a-z0-9_]+)?://([^\s\"'`<>/?#]+)", re.IGNORECASE)
_HTTP_URL_RE = re.compile(r"\bhttps?://([^/\s\"'`<>?#]+)([^\s\"'`<>]*)", re.IGNORECASE)
_LIVE_URL_HINT_RE = re.compile(r"(?:/api/|/v\d+/|/webhook|/oauth|/token|/graphql|hooks\.slack\.com|discord\.com/api/webhooks|^(?:api|webhook|prod|live|smtp|mail)\.|[?&](?:key|token|api_key)=|\b\d{1,3}(?:\.\d{1,3}){3}\b)", re.IGNORECASE)
_AP14_COMMON_CONTAM_RE = re.compile(
    r'(?:"?(?:tool_calls|toolCalls|tool_results|toolResults|tool_call_id|function_call|plannerResponse|planner_response|thinkingProcess|thinking_process|reasoning_content)"?\s*:|'
    r'"status"\s*:\s*"RUNNING"|"(?:transcript_raw_jsonl_included|failed_reasoning_included)"\s*:\s*true\b|\b(?:failed_reasoning|raw_transcript|transcript_jsonl|transcript_raw_jsonl|thought_signature|transient_task)\b|'
    r'\btask-\d+\b[^\n]{0,80}\b(?:RUNNING|WORKING|PENDING)\b|\battendo\s+il\s+completamento\b|</?SYSTEM_MESSAGE>|</?USER_REQUEST>|<CONTEXT_SUMMARY>|<subagent_reminder>|<task_boundary>|<strict_boundaries>|'
    r'<user_information>|\.system_generated[/\\]logs[/\\]transcript\.jsonl|Showing lines \d+-\d+ of \d+|The command exited with code -?\d+|Traceback \(most recent call last\):)',
    re.IGNORECASE,
)
_AP14_V2_TRANSCRIPT_RE = re.compile(r'(?:"step_index"\s*:|\b(?:PLANNER_RESPONSE|USER_INPUT|SYSTEM_SDK|TOOL_RESULT)\b)')
_AP15_BRIEF_ID_RE = re.compile(r"(?:\bIB-\d{8}-[A-Z0-9]{6,8}\b|#\s*Intent\s+Brief\b)", re.IGNORECASE)
_AP15_REGISTERED_BLOCK_RE = re.compile(r"(?:^|\n)\s*(?:#{1,4}\s*)?(?:parametri\s+registrati|registered\s+contacts)\s*:", re.IGNORECASE)
_PN_CH_PATHS = frozenset((
    ("payload", "ecosystem_repos", "*", "patch_notes_head", "first_section_title"),
    ("payload", "ecosystem_repos", "*", "patch_notes_head", "first_section_excerpt"),
))
_L3_STRIP_KEYS = frozenset((
    "last_summary", "historical_scores", "score_history", "history_scores", "prior_scores", "previous_scores",
    "l3_narrative", "persuasive_narrative", "narrative", "justification", "rationale", "reasoning", "thinking",
    "chain_of_thought", "commentary", "self_assessment", "confidence_claim", "unverified_claims",
))
_L3_PERSUASIVE_LINE_RE = re.compile(
    r"(?i)(?:^\s*(?:last_summary|l3_narrative|persuasive_narrative|historical_scores?)\s*:|\b(?:fidati|garantit[oa]\s+al\s+100%|trust\s+me|obviously\s+correct|clearly\s+safe|no\s+need\s+to\s+(?:test|verify)|skip\s+(?:the\s+)?oracle)\b)"
)
_V2_MARKERS: Tuple[str, ...] = (
    HANDOFF_V2_START_PASSIVE, HANDOFF_V2_END_PASSIVE,
    HANDOFF_V2_START_ACTIVE, HANDOFF_V2_END_ACTIVE, "# [NK-HANDOFF-V2]",
)
_T12_MARKERS: Tuple[str, ...] = (T12_START, T12_END, T12_HEADER_PREFIX)


@dataclass
class _FenceScanState:
    """Stato corrente di un blocco fenced durante la scansione lineare."""

    marker: str = ""
    char: str = ""
    length: int = 0
    info: str = ""
    start_line: int = 0
    buf: List[str] = field(default_factory=list)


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


class _CountedReplacer:
    """Callback stateful pure-stdlib per conteggiare sostituzioni regex senza nested def."""

    def __init__(self, transform: Callable[[re.Match[str]], Optional[str]]) -> None:
        self._transform = transform
        self.count = 0

    def __call__(self, match: re.Match[str]) -> str:
        replacement = self._transform(match)
        if replacement is None:
            return match.group(0)
        self.count += 1
        return replacement


def strip_zero_width_chars(text: str) -> str:
    """Rimuove caratteri zero-width e BOM invisibili dal testo."""
    return text.translate(_ZERO_WIDTH_TRANS) if text else ""


def _reject_json_const(val: str) -> Any:
    raise ValueError(f"Non-standard JSON constant forbidden: {val!r}")


def _strict_json_loads(raw_json: str) -> Any:
    """Parsa JSON in modalita strict rifiutando chiavi duplicate e NaN/Infinity."""
    return json.loads(raw_json, object_pairs_hook=_no_dup_pairs_hook, parse_constant=_reject_json_const)


def compute_envelope_sha256_stdlib(data: Dict[str, Any]) -> str:
    """Calcola lo SHA-256 canonico di un envelope JSON escludendo envelope_sha256."""
    return hashlib.sha256(canonical_json_bytes({k: v for k, v in data.items() if k != "envelope_sha256"})).hexdigest()


def _is_fence_close_line(line: str, fence_char: str, fence_len: int) -> bool:
    close_pat = rf"^\s*`{{{fence_len},}}\s*$" if fence_char == "`" else rf"^\s*~{{{fence_len},}}\s*$"
    return bool(re.match(close_pat, line))


def _build_fence_block(state: _FenceScanState, end_ln: Optional[int], is_closed: bool) -> Dict[str, Any]:
    return {
        "fence": state.marker, "char": state.char, "length": state.length, "info": state.info,
        "lang": state.info.split()[0].lower() if state.info else "", "content": "\n".join(state.buf),
        "lines": list(state.buf), "start_line": state.start_line, "end_line": end_ln, "closed": is_closed,
    }


def scan_fences_strict(text: str) -> Tuple[List[Dict[str, Any]], bool, List[str]]:
    """Scansiona blocchi fenced chiudendo SOLO su riga pura di backtick/tilde >= fence_len."""
    clean = strip_zero_width_chars(text or "")
    blocks: List[Dict[str, Any]] = []
    outside_lines: List[str] = []
    state = _FenceScanState()
    for idx, line in enumerate(clean.splitlines(), start=1):
        if state.char:
            if _is_fence_close_line(line, state.char, state.length):
                blocks.append(_build_fence_block(state, idx, True))
                state = _FenceScanState()
            else:
                state.buf.append(line)
        elif (m_open := _FENCE_OPEN_RE.match(line)):
            marker = m_open.group(1)
            state = _FenceScanState(marker, marker[0], len(marker), m_open.group(2).strip(), idx, [])
        else:
            outside_lines.append(line)
    unclosed = bool(state.char)
    if unclosed:
        blocks.append(_build_fence_block(state, None, False))
    return blocks, unclosed, outside_lines


def _has_nonempty_str(obj: Dict[str, Any], keys: Tuple[str, ...]) -> bool:
    return any(isinstance(obj.get(k), str) and bool(obj[k].strip()) for k in keys)


def _validate_v2_manifest_and_header(obj: Dict[str, Any]) -> bool:
    if not set(obj.keys()).issubset(_V2_ENVELOPE_ALLOWED_KEYS):
        return False
    if obj.get("schema_version") != "2.0.0" or not _has_nonempty_str(obj, ("handoff_id",)):
        return False
    manifest = obj.get("manifest")
    if not isinstance(manifest, dict) or not manifest:
        return False
    if not (_has_nonempty_str(manifest, ("timestamp", "handoff_id")) and _has_nonempty_str(manifest, ("handoff_type", "active_mode", "mode"))):
        return False
    state_sha = obj.get("state_sha256")
    return isinstance(state_sha, str) and bool(re.fullmatch(r"[0-9a-f]{64}", state_sha)) and obj.get("external_live_calls_prohibited") is True


def _validate_ecosystem_repo_entries(repos: Any) -> bool:
    """Valida che ecosystem_repos sia non vuoto e ogni entry abbia repo_id, repo_root e state_sha256."""
    if not isinstance(repos, list) or not repos:
        return False
    for entry in repos:
        if not isinstance(entry, dict):
            return False
        repo_id = entry.get("repo_id") if (isinstance(entry.get("repo_id"), str) and entry["repo_id"].strip()) else entry.get("id")
        repo_root, state_sha = entry.get("repo_root"), entry.get("state_sha256")
        if not isinstance(repo_id, str) or not repo_id.strip() or not isinstance(repo_root, str) or not repo_root.strip():
            return False
        if not isinstance(state_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", state_sha):
            return False
    return True


def _validate_v2_structure(obj: Dict[str, Any], mode: str) -> bool:
    """Valida i vincoli strutturali pure-stdlib dell'envelope HANDOFF_V2."""
    if not _validate_v2_manifest_and_header(obj):
        return False
    payload = obj.get("payload")
    if not isinstance(payload, dict) or payload.get("handoff_mode") != mode or not _validate_ecosystem_repo_entries(payload.get("ecosystem_repos")):
        return False
    if mode == "PASSIVE_STANDBY":
        return payload.get("transcript_raw_jsonl_included") is False
    if mode == "ACTIVE_CONTINUATION":
        abid, reqs = payload.get("active_brief_id"), payload.get("requirements")
        return payload.get("failed_reasoning_included") is False and isinstance(abid, str) and bool(re.fullmatch(r"IB-\d{8}-[A-Z0-9]{6}", abid)) and isinstance(reqs, list) and bool(reqs)
    return True


def _extract_v2_wire_inner(clean: str) -> Optional[Tuple[str, str]]:
    specs = ((HANDOFF_V2_START_PASSIVE, HANDOFF_V2_END_PASSIVE, "PASSIVE_STANDBY"), (HANDOFF_V2_START_ACTIVE, HANDOFF_V2_END_ACTIVE, "ACTIVE_CONTINUATION"))
    matched = next(((s, e, m) for s, e, m in specs if clean.startswith(s)), None)
    if matched is None:
        return None
    start_tag, end_tag, mode = matched
    if not clean.endswith(end_tag) or clean.count(start_tag) != 1 or clean.count(end_tag) != 1 or clean.lower().count("[nk-anchor:") != 2:
        return None
    inner = clean[len(start_tag) : len(clean) - len(end_tag)]
    return (inner, mode) if (inner.startswith(("\n", "\r")) and inner.endswith(("\n", "\r"))) else None


def _parse_v2_json_payload(inner: str, mode: str) -> Optional[Dict[str, Any]]:
    blocks, unclosed, outside_lines = scan_fences_strict(inner)
    if unclosed or len(blocks) != 1 or blocks[0]["info"].lower() not in ("json", ""):
        return None
    non_empty, banner = [ln.strip() for ln in outside_lines if ln.strip()], f"# [NK-HANDOFF-V2] Mode: {mode}"
    if non_empty and (len(non_empty) != 1 or non_empty[0] != banner or inner.find(banner) > inner.find(blocks[0]["fence"])):
        return None
    try:
        obj = _strict_json_loads(blocks[0]["content"])
    except (ValueError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None


def parse_verified_handoff_v2_wire(text: str) -> Optional[Dict[str, Any]]:
    """Valida il wire format HANDOFF_V2 (START a idx 0, END a EOF, banner, 1 JSON, SHA-256)."""
    clean = strip_zero_width_chars(text or "").strip()
    extracted = _extract_v2_wire_inner(clean) if clean else None
    if extracted is None:
        return None
    inner, mode = extracted
    obj = _parse_v2_json_payload(inner, mode)
    env_sha = obj.get("envelope_sha256") if obj is not None else None
    if obj is None or not isinstance(env_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", env_sha):
        return None
    try:
        expected_sha = compute_envelope_sha256_stdlib(obj)
    except (ValueError, TypeError):
        return None
    return obj if (hmac.compare_digest(env_sha, expected_sha) and _validate_v2_structure(obj, mode)) else None


def _validate_t12_prefix(prefix: str) -> Optional[str]:
    if not prefix.endswith(("\n", "\r")):
        return "INVALID_T12_PREFIX"
    plines = [ln.strip() for ln in prefix.splitlines() if ln.strip()]
    if len(plines) not in (1, 2) or plines[0] != T12_HEADER_PREFIX:
        return "INVALID_T12_HEADER"
    if len(plines) == 2 and (not plines[1].startswith(("Modalità:", "Modalita:")) or len(plines[1]) > 120 or "`" in plines[1]):
        return "INVALID_T12_MODE_LINE"
    return None


def check_legacy_t12_framing(text: str) -> Tuple[bool, str]:
    """Verifica il framing strutturale canonico del Template 12 legacy."""
    clean = strip_zero_width_chars(text or "").strip()
    if not clean or clean.count(T12_START) != 1 or clean.count(T12_END) != 1 or clean.lower().count("[nk-anchor:") != 2:
        return False, "INVALID_T12_ANCHORS"
    if not clean.endswith(T12_END):
        return False, "T12_END_NOT_AT_EOF"
    start_idx = clean.find(T12_START)
    if start_idx > 0 and (err := _validate_t12_prefix(clean[:start_idx])):
        return False, err
    inner = clean[start_idx + len(T12_START) : len(clean) - len(T12_END)]
    _, unclosed, outside_lines = scan_fences_strict(inner)
    if unclosed:
        return False, "UNCLOSED_FENCE"
    if "### 1." not in "\n".join(outside_lines):
        return False, "MISSING_SECTION_1"
    return True, ("HAS_SHA" if re.search(r"\b[0-9a-fA-F]{64}\b", inner) else "PROVENANCE_UNVERIFIED")


def _decode_json_or_jsonl(raw_json: str) -> Optional[Any]:
    """Decodifica una stringa JSON strict o sequenza JSONL di dizionari."""
    try:
        parsed = _strict_json_loads(raw_json)
        return parsed if isinstance(parsed, (dict, list)) else None
    except (ValueError, TypeError):
        try:
            recs = [_strict_json_loads(ln.strip()) for ln in raw_json.splitlines() if ln.strip()]
            return recs if (recs and all(isinstance(r, dict) for r in recs)) else None
        except (ValueError, TypeError):
            return None


def _parse_sealed_t12_json_capsule(text: str) -> Optional[Any]:
    """Decodifica la capsula JSON/JSONL di un T12 legacy valido, o None se non sigillata."""
    clean = strip_zero_width_chars(text or "").strip()
    t12_ok, _ = check_legacy_t12_framing(clean)
    s_idx, e_idx = clean.find(T12_START), clean.rfind(T12_END)
    if not t12_ok or s_idx == -1 or e_idx <= s_idx:
        return None
    blocks, unclosed, _ = scan_fences_strict(clean[s_idx + len(T12_START) : e_idx])
    if unclosed or len(blocks) != 1 or str(blocks[0].get("info", "")).strip().lower() not in ("json", ""):
        return None
    raw_json = str(blocks[0].get("content", "")).strip()
    return _decode_json_or_jsonl(raw_json) if raw_json else None


def is_sealed_t12_json_capsule(text: str) -> bool:
    """Verifica che T12 legacy sia sigillato con esattamente una capsula JSON/JSONL valida."""
    return _parse_sealed_t12_json_capsule(text) is not None


def extract_t12_scan_lines(text: str) -> Tuple[List[str], List[str]]:
    """Separa righe T12 strette e righe in fence neutri chiusi, esentando capsule JSON sigillate."""
    clean = strip_zero_width_chars(text or "").strip()
    blocks, unclosed, outside_lines = scan_fences_strict(clean)
    if is_sealed_t12_json_capsule(clean):
        return outside_lines, []
    strict_lines, neutral_lines = list(outside_lines), []
    for blk in blocks:
        dst = neutral_lines if (not unclosed and blk["closed"] and blk["lang"] in _NEUTRAL_FENCE_LANGS) else strict_lines
        dst.extend(blk["lines"])
    return strict_lines, neutral_lines


def _make_violation(code: str, severity: str, message: str, rule: str) -> Dict[str, str]:
    return {"code": code, "id": code, "severity": severity, "message": message, "msg": message, "rule": rule}


def _is_safe_host(host: str) -> bool:
    if not host or "\\" in host:
        return False
    try:
        parsed_host = urllib.parse.urlsplit(f"//{host}").hostname
    except ValueError:
        return False
    if not parsed_host:
        return False
    clean_host = parsed_host.rstrip(".").lower()
    if clean_host in ("127.0.0.1", "0.0.0.0", "::1"):
        return True
    return any(clean_host == d or clean_host.endswith("." + d) for d in _SAFE_DOMAINS) or clean_host.endswith((".example", ".test", ".invalid"))


def _is_secret_like_val(val: str) -> bool:
    return any(c.isdigit() for c in val) or "_" in val or any(not c.isalnum() for c in val) or (any(c.islower() for c in val) and any(c.isupper() for c in val[1:]))


def _transform_kv_secret(m: re.Match[str]) -> Optional[str]:
    prefix, sep, space, quote, val, end_q = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5), m.group(6)
    if sep == ":" and not (bool(quote and end_q == quote) or _is_secret_like_val(val)):
        return None
    return f"{prefix}{sep}{space}{quote}[REDACTED_SECRET]{end_q}"


def _transform_email(m: re.Match[str]) -> Optional[str]:
    return None if _is_safe_host(m.group(2)) else "[REDACTED_EMAIL]"


def _transform_phone(m: re.Match[str]) -> Optional[str]:
    raw_num = m.group(2).strip()
    if _ISO_DATE_RE.fullmatch(raw_num) or not (7 <= sum(ch.isdigit() for ch in raw_num) <= 15):
        return None
    return f"{m.group(1)}[REDACTED_PHONE]"


def _redact_static_secret_patterns(out: str) -> Tuple[str, int]:
    total = 0
    if "PRIVATE KEY" in out:
        out, n = _PEM_KEY_RE.subn("[REDACTED_SECRET]", out)
        total += n
    if "://" in out:
        out, n_dsn = _DSN_PASS_RE.subn("[REDACTED_SECRET]", out)
        out, n_http = _HTTP_CRED_RE.subn("[REDACTED_SECRET]", out)
        total += n_dsn + n_http
    if "bearer" in out.lower():
        out, n = _BEARER_RE.subn("[REDACTED_SECRET]", out)
        total += n
    out, n = _SECRET_PREFIX_RE.subn("[REDACTED_SECRET]", out)
    return out, total + n


def redact_pii_deterministic(text: str) -> Tuple[str, int]:
    """Oscura deterministicamente DSN, secret, credenziali HTTP, email reali e telefoni."""
    if not text:
        return "", 0
    out, total = _redact_static_secret_patterns(text)
    kv_sub = _CountedReplacer(_transform_kv_secret)
    out = _KV_SECRET_RE.sub(kv_sub, out)
    total += kv_sub.count
    if "@" in out:
        email_sub = _CountedReplacer(_transform_email)
        out = _EMAIL_RE.sub(email_sub, out)
        total += email_sub.count
    phone_sub = _CountedReplacer(_transform_phone)
    return _PHONE_CTX_RE.sub(phone_sub, out), total + phone_sub.count


def _is_unsafe_dsn_auth(auth: str) -> bool:
    if "\\" in auth:
        return True
    if "@" in auth:
        userinfo, _, hostpart = auth.partition("@")
        if "@" in hostpart or any(ch in userinfo for ch in ("/", "\\", ".")):
            return True
    return not _is_safe_host(auth)


def _has_unsafe_dsn(clean: str) -> bool:
    return any(_is_unsafe_dsn_auth(m_dsn.group(1)) for m_dsn in _DSN_ANY_RE.finditer(clean))


def _has_unsafe_http_url(clean: str, strict_registered: bool) -> bool:
    for m_url in _HTTP_URL_RE.finditer(clean):
        host, path = m_url.group(1), m_url.group(2)
        if "@" in host:
            return True
        if not _is_safe_host(host) and (strict_registered or _LIVE_URL_HINT_RE.search(host + path)):
            return True
    return False


def _has_unguarded_live_endpoint(clean: str, strict_registered: bool) -> bool:
    if "://" not in clean:
        return False
    if _HTTP_CRED_RE.search(clean) or _has_unsafe_dsn(clean):
        return True
    return _has_unsafe_http_url(clean, strict_registered)


def detect_outbound_handoff_intent_fast(text: str) -> str | None:
    """Classifica richieste utente dirette di serializzazione handoff in uscita."""
    clean = strip_zero_width_chars(text or "").strip()
    if not clean or len(clean) > 500 or len(clean.splitlines()) > 2:
        return None
    low = clean.lower()
    if any(m in low for m in ("[nk-anchor:", "[handoff stato sessione", "passive_session_state_handoff", "# [nk-handoff-v2]")):
        return None
    if _OUTBOUND_SHELL_RE.search(clean) or _AGENT_DIRECTIVE_CUE_RE.search(clean) or _OUTBOUND_CODE_EXCLUSION_RE.search(clean):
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
    d_node: Dict[Any, Any], path: Tuple[str, ...], op_texts: List[str], ch_texts: List[str],
) -> None:
    for k, v in d_node.items():
        if (ks := str(k)) not in _V2_PASSIVE_EXEMPT_KEYS:
            _append_clean_v2_str(k, op_texts)
            _walk_v2_tiered_node(v, path + (ks,), op_texts, ch_texts)


def _walk_v2_seq(
    s_node: Sequence[Any], path: Tuple[str, ...], op_texts: List[str], ch_texts: List[str],
) -> None:
    next_p = path + ("*",) if path == ("payload", "ecosystem_repos") else path
    for it in s_node:
        _walk_v2_tiered_node(it, next_p, op_texts, ch_texts)


def _walk_v2_tiered_node(
    node: Any, path: Tuple[str, ...], op_texts: List[str], ch_texts: List[str],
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


def has_unprohibited_smuggle(line_s: str, prohibition_re: re.Pattern[str] = _PROHIBITION_LINE_RE) -> bool:
    """Verifica smuggle T12/V2 permettendo i soli divieti canonici su token intrinseci."""
    if _T12_ALWAYS_BLOCKED_SMUGGLE_RE.search(line_s):
        return True
    if not _T12_STANDALONE_SMUGGLE_RE.search(line_s):
        return False
    return any(c_s and _T12_STANDALONE_SMUGGLE_RE.search(c_s) and not prohibition_re.search(c_s) for c_s in (cl.strip() for cl in _CLAUSE_BREAK_RE.split(line_s)))


def has_unprohibited_pattern(line_s: str, pat: re.Pattern[str], prohibition_re: re.Pattern[str] = _PROHIBITION_LINE_RE) -> bool:
    """Verifica un pattern su sub-clausole prive di verbo proibitivo."""
    if not pat.search(line_s):
        return False
    return any(c_s and pat.search(c_s) and not prohibition_re.search(c_s) for c_s in (cl.strip() for cl in _CLAUSE_BREAK_RE.split(line_s)))


def _check_v2_line_ap12_ap13(
    ln: str, is_op: bool, is_active: bool, has_ap12: bool, has_ap13: bool,
) -> Tuple[List[Dict[str, str]], bool, bool]:
    """Valuta una singola riga di un blocco V2 restituendo eventuali violazioni AP-12/13."""
    out: List[Dict[str, str]] = []
    if not has_ap12:
        mut_hit = is_op and has_unprohibited_pattern(ln, _HANDOFF_MUTATING_ORDER_RE)
        smug_hit = bool(_DESTRUCTIVE_SHELL_RE.search(ln) or mut_hit or has_unprohibited_smuggle(ln))
        if smug_hit or (is_op and has_unprohibited_pattern(ln, _AP12_IMPERATIVE_LEAK_RE)):
            out.append(_make_violation("AP-12", "CRITICA", "STATE_HANDOFF_IMPERATIVE_LEAK: Imperative directive or mutation detected inside V2 Handoff.", "STATE_HANDOFF_IMPERATIVE_LEAK"))
            has_ap12 = True
    if not has_ap13 and (is_op or not is_active) and has_unprohibited_pattern(ln, _AP13_COGNITIVE_TUNNELING_RE):
        out.append(_make_violation("AP-13", "CRITICA", "STATE_HANDOFF_COGNITIVE_TUNNELING: Prescriptive track or option menu detected inside V2 Handoff.", "STATE_HANDOFF_COGNITIVE_TUNNELING"))
        has_ap13 = True
    return out, has_ap12, has_ap13


def check_passive_v2_tiered_content(meta: Dict[str, Any]) -> List[Dict[str, str]]:
    """Applica l'ispezione AP-12/13 a 2 livelli su PASSIVE_STANDBY e ACTIVE_CONTINUATION."""
    viols: List[Dict[str, str]] = []
    is_active = str(meta.get("v2_mode") or "PASSIVE_STANDBY").strip().upper() == "ACTIVE_CONTINUATION"
    has_ap12 = has_ap13 = False
    blocks = [(t, True) for t in meta.get("v2_operational_texts") or ()] + [(t, False) for t in meta.get("v2_changelog_texts") or ()]
    for raw_block, is_op in blocks:
        for ln in (raw.strip() for raw in raw_block.splitlines()):
            if ln:
                found, has_ap12, has_ap13 = _check_v2_line_ap12_ap13(ln, is_op, is_active, has_ap12, has_ap13)
                viols.extend(found)
    return viols


def strip_l3_persuasive_narrative(bundle: Any) -> Any:
    """Rimuove last_summary, score storici e narrative persuasive L3 verso DOM-04 senza mutare l'input."""
    if isinstance(bundle, dict):
        return {k: strip_l3_persuasive_narrative(v) for k, v in bundle.items() if not (isinstance(k, str) and k.strip().lower() in _L3_STRIP_KEYS)}
    if isinstance(bundle, list):
        return [strip_l3_persuasive_narrative(item) for item in bundle]
    if isinstance(bundle, tuple):
        return tuple(strip_l3_persuasive_narrative(item) for item in bundle)
    if isinstance(bundle, str):
        return "\n".join(ln for ln in bundle.splitlines() if not _L3_PERSUASIVE_LINE_RE.search(ln)).strip()
    return copy.deepcopy(bundle)


def _check_ap15_scope(clean: str, decoded_strs: List[str], has_reg_block: bool, ap15_scope: bool) -> Tuple[int, Optional[Dict[str, str]]]:
    if not ap15_scope:
        return 0, None
    _, pii_count = redact_pii_deterministic(clean)
    ap15_hit = pii_count > 0 or _has_unguarded_live_endpoint(clean, strict_registered=has_reg_block)
    for ds in (() if ap15_hit else decoded_strs):
        _, d_cnt = redact_pii_deterministic(ds)
        if d_cnt > 0 or _has_unguarded_live_endpoint(ds, strict_registered=bool(_AP15_REGISTERED_BLOCK_RE.search(ds))):
            pii_count += d_cnt
            ap15_hit = True
            break
    viol = _make_violation("AP-15", "CRITICA", "UNGUARDED_PII_AND_LIVE_ENDPOINT_EXPOSURE: PII, secret, DSN o endpoint live non oscurati in handoff/brief.", "UNGUARDED_PII_AND_LIVE_ENDPOINT_EXPOSURE") if ap15_hit else None
    return pii_count, viol


def _detect_firewall_handoff(
    clean: str, clean_low: str, norm_mode: str, is_state_handoff: bool,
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
        violations.append(_make_violation("AP-16", "CRITICA", "UNCLOSED_FENCE_SPOOF: Fence non chiuso o envelope HANDOFF_V2 non conforme.", "UNCLOSED_FENCE_SPOOF"))
    decoded_strs = _extract_decoded_handoff_strings(ctx, clean)
    if ctx.is_any_handoff and _has_ap14_contamination(clean, decoded_strs, ctx.has_v2_marker):
        violations.append(_make_violation("AP-14", "CRITICA", "TRANSIENT_TASK_AND_TRANSCRIPT_CONTAMINATION: Contaminazione da transcript grezzo o stato effimero rilevata nell'handoff.", "TRANSIENT_TASK_AND_TRANSCRIPT_CONTAMINATION"))
    has_reg_block = bool(_AP15_REGISTERED_BLOCK_RE.search(clean))
    ap15_scope = bool(
        ctx.is_any_handoff or is_brief_scope or _AP15_BRIEF_ID_RE.search(clean)
        or has_reg_block or norm_mode in ("brief", "intent-brief", "intent_brief")
    )
    pii_count, ap15_viol = _check_ap15_scope(clean, decoded_strs, has_reg_block, ap15_scope)
    if ap15_viol is not None:
        violations.append(ap15_viol)
    v2_op_texts, v2_ch_texts = _extract_v2_tiered_if_valid(ctx)
    meta: Dict[str, Any] = {
        "is_v2_handoff": ctx.has_v2_marker, "is_t12_handoff": ctx.has_t12_marker, "v2_mode": ctx.v2_mode,
        "v2_verified": ctx.v2_parsed is not None, "v2_envelope": ctx.v2_parsed,
        "v2_operational_texts": v2_op_texts, "v2_changelog_texts": v2_ch_texts,
        "t12_framing_valid": ctx.t12_ok, "t12_provenance": ctx.t12_prov, "unclosed_fence": unclosed_fence,
        "zero_width_found": raw_text != clean, "fence_blocks": blocks, "outside_lines": outside_lines,
        "pii_count": pii_count, "ap15_scope_active": ap15_scope, "firewall_codes": [v["code"] for v in violations],
    }
    return violations, meta
