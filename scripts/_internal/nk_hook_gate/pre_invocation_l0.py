"""Esenzioni L0, HMAC gate verification e C7 hard-deny BYPASSED/ECHO per PreInvocation (pure stdlib)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import time
from typing import Any, Dict, FrozenSet, List, Optional

from _internal.nk_common import ONBOARDING_TRIGGERS
from _internal.nk_common.epistemic_firewall_rules import (
    HANDOFF_V2_START_ACTIVE,
    HANDOFF_V2_START_PASSIVE,
    _AGENT_DIRECTIVE_CUE_RE,
    _DESTRUCTIVE_SHELL_RE,
    _HANDOFF_MUTATING_ORDER_RE,
    _SHA256_HEX64_RE,
    check_passive_v2_tiered_content,
    detect_outbound_handoff_intent_fast,
    evaluate_epistemic_firewall_rules,
    extract_t12_scan_lines,
    has_unprohibited_pattern,
    has_unprohibited_smuggle,
    strip_zero_width_chars,
)
from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_hook_gate.pre_invocation_state import (
    _WORKSPACE_ROOT,
    _fg_attr,
    _is_safe_file,
    _stat_safe_file,
)

_CONFIRMED_FSM_STATES = frozenset(("CONFIRMED",))
_PENDING_FSM_STATES = frozenset(("AWAIT_CONFIRM", "ARMED"))
_ZW_TRANS = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")
_CONFIRM_L0_PHRASES_CACHE: Optional[FrozenSet[str]] = None

_PURE_L0_EXEMPT: FrozenSet[str] = frozenset((
    "ok", "si", "sì", "procedi", "procedi pure", "procedi con il piano", "confermo", "approvo", "vai", "vai pure",
    "vai avanti", "proceed", "premi proceed", "continua", "riprendi", "avanti",
    "procedi alla creazione dell implementation plan",
    "procedi alla creazione dell'implementation plan",
)) | frozenset(ONBOARDING_TRIGGERS)
_COMPACT_RESUME_PHRASES: FrozenSet[str] = frozenset((
    "procedi", "procedi pure", "proceed", "continua", "riprendi", "vai", "vai avanti",
))
_PHASE_COUNT_RE = re.compile(r"\b(?:fase|phase|macro[- ]?fase)\s*\d+\b", re.IGNORECASE)
_PROHIBITION_RE = re.compile(
    r"\b(?:vieta(?:to|ndo|re)?|divieto|proibit[oa]|non\s+(?:attivare|invocare|generare|eseguire|proporre|avviare|modificare|devi|impone)|"
    r"mai\s+(?:attivare|invocare)|nessun[oa]?\s+(?:pista|task|opzione))\b",
    re.IGNORECASE,
)
_MUTATING_ORDER_RE = re.compile(
    r"(?:\b(?:cancella(?:re)?|elimina(?:re)?|rimuovi|rimuovere|sovrascrivi|sovrascrivere|formatta(?:re)?|"
    r"set-content|out-file|write_file|edit_file|write_to_file)\b|(?<![A-Za-z0-9_-])--promote-staging\b)",
    re.IGNORECASE,
)
_WRITE_VERB_FAST_RE = re.compile(
    r"\b(?:modifica(?:re)?|implementa(?:re)?|sviluppa(?:re)?|refactor(?:ing)?|scrivi|scrivere|aggiorna(?:re)?|crea(?:re)?|inserisci|correggi)\b",
    re.IGNORECASE,
)
_SHELL_META_TOKENS = (";", "&&", "||", "`", "$(", "|")
_DIRECTIVE_CUE_FAST_RE = re.compile(r"\b(?:subito|adesso|immediatamente|devi|dobbiamo|bisogna|occorre)\b", re.IGNORECASE)
_META_LINE_RE = re.compile(
    r"(?:^\s*[-*•]\s*(?:\*\*[^*]+?\*\*:?|[A-Za-zÀ-ÿ0-9_ ]{1,32}:)|"
    r"^\s*(?:staging|dirty\s+files|stato|workspace|project\s+root|hub\s+root)\s*:|\bpresenti\s+artefatti\b)",
    re.IGNORECASE,
)
_DIRETTO_CMD_RE = re.compile(r"(?:^|\s)!(?:diretto|raw)\b", re.IGNORECASE)
_IMPERATIVE_TARGET_RE = re.compile(r"\b(?:il\s+file|i\s+file|il\s+codice|lo\s+script|i\s+test|nel\s+repo|in\s+\.staging)\b", re.IGNORECASE)
_COMPACT_CMD_RE = re.compile(r"^/compact(?:\s+[^\n;|&`$<>\[\]]*)?$", re.IGNORECASE)


def _z2_attr(name: str, fallback: Any) -> Any:
    z2_mod = sys.modules.get("_internal.nk_hook_gate.pre_invocation_anchors")
    return getattr(z2_mod, name, fallback) if z2_mod is not None else fallback


def _aq_mod() -> Any:
    from _internal.nk_common import session_grant_store as m
    return m


def _confirm_l0_phrases() -> FrozenSet[str]:
    global _CONFIRM_L0_PHRASES_CACHE
    if _CONFIRM_L0_PHRASES_CACHE is not None:
        return _CONFIRM_L0_PHRASES_CACHE
    _CONFIRM_L0_PHRASES_CACHE = frozenset(_PURE_L0_EXEMPT) - frozenset(ONBOARDING_TRIGGERS)
    return _CONFIRM_L0_PHRASES_CACHE


def is_compact_resume_prompt(raw_prompt: str) -> bool:
    """Riconosce prompt di ripresa post-/compact escludendo /compact nudo e comandi mutanti."""
    clean = strip_zero_width_chars(raw_prompt or "").strip().lower()
    if not clean:
        return False
    norm = " ".join(clean.replace("!", "").replace(".", "").replace(",", "").replace("-", " ").replace("_", " ").split())
    if norm in _COMPACT_RESUME_PHRASES:
        return True
    if norm.startswith("/compact "):
        return norm[len("/compact "):].strip() in _COMPACT_RESUME_PHRASES
    return False


def _is_unprohibited_write_line(line_s: str) -> bool:
    if _PROHIBITION_RE.search(line_s) and not has_unprohibited_pattern(line_s, _WRITE_VERB_FAST_RE, _PROHIBITION_RE):
        return False
    if not _WRITE_VERB_FAST_RE.search(line_s):
        return False
    if _AGENT_DIRECTIVE_CUE_RE.search(line_s) or _DIRECTIVE_CUE_FAST_RE.search(line_s):
        return True
    return not _META_LINE_RE.search(line_s) and bool(_IMPERATIVE_TARGET_RE.search(line_s))


def _is_imperative_line(line_s: str, is_neutral: bool) -> bool:
    if not is_neutral and _DESTRUCTIVE_SHELL_RE.search(line_s):
        return True
    if _MUTATING_ORDER_RE.search(line_s) or _HANDOFF_MUTATING_ORDER_RE.search(line_s):
        return True
    return True if has_unprohibited_smuggle(line_s, _PROHIBITION_RE) else _is_unprohibited_write_line(line_s)


def _has_direct_imperative_outside_fence(clean: str) -> bool:
    strict_lines, neutral_lines = extract_t12_scan_lines(clean)
    tagged = [(ln, False) for ln in strict_lines] + [(ln, True) for ln in neutral_lines]
    return any(_is_imperative_line(s, is_n) for raw, is_n in tagged if (s := raw.strip()))


def _strip_xml_wrapper_fast(raw_text: str) -> str:
    """Estrae <USER_REQUEST> o rimuove envelope XML Antigravity in sola stdlib."""
    cleaned = re.sub(
        r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE|SYSTEM_MESSAGE)\b[^>]*>.*?</\1>",
        "", str(raw_text or ""), flags=re.DOTALL | re.IGNORECASE,
    ).strip()
    low = cleaned.lower()
    if low.count("<user_request>") == 1 and low.count("</user_request>") == 1:
        if m_req := re.fullmatch(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", cleaned, flags=re.DOTALL | re.IGNORECASE):
            return m_req.group(1).strip()
    return cleaned


def _validate_t12_handoff_tail(clean: str, low: str, fw_meta: Dict[str, Any]) -> bool:
    v2_markers = (HANDOFF_V2_START_PASSIVE.lower(), HANDOFF_V2_START_ACTIVE.lower(), "handoff_v2:")
    if fw_meta.get("is_v2_handoff") or any(m in low for m in v2_markers) or not fw_meta.get("t12_framing_valid"):
        return False
    if ("sha-256" in low or "sha256" in low) and not _SHA256_HEX64_RE.search(clean):
        return False
    return not _has_direct_imperative_outside_fence(clean)


def _validate_handoff_exempt_fast(clean: str, low: str) -> bool:
    viols, fw_meta = evaluate_epistemic_firewall_rules(clean, mode="state-handoff", is_state_handoff=True)
    if fw_meta.get("unclosed_fence") or viols:
        return False
    if fw_meta.get("v2_verified"):
        return str(fw_meta.get("v2_mode") or "").upper() == "PASSIVE_STANDBY" and not check_passive_v2_tiered_content(fw_meta)
    return _validate_t12_handoff_tail(clean, low, fw_meta)


def _is_env_capsule_exempt(clean: str, low: str) -> bool:
    if any(p.search(clean) for p in (_DESTRUCTIVE_SHELL_RE, _MUTATING_ORDER_RE, _HANDOFF_MUTATING_ORDER_RE)):
        return False
    open_cnt, close_cnt = low.count("<env_capsule>"), low.count("</env_capsule>")
    if open_cnt == 1 and close_cnt == 1 and low.endswith("</env_capsule>"):
        return not _WRITE_VERB_FAST_RE.search(low)
    return close_cnt == 0 and open_cnt == 1 and len(low) <= 128 and not _WRITE_VERB_FAST_RE.search(low)


def _is_diretto_exempt(clean: str, low: str) -> bool:
    if len(clean) > 1500 or len(_PHASE_COUNT_RE.findall(low)) > 1 or any(m in clean for m in _SHELL_META_TOKENS):
        return False
    return not any(p.search(low) for p in (_DESTRUCTIVE_SHELL_RE, _MUTATING_ORDER_RE, _HANDOFF_MUTATING_ORDER_RE, _WRITE_VERB_FAST_RE))


def _is_menu_or_pure_exempt(clean: str, low: str) -> bool:
    if (low.isdigit() and 0 <= int(low) <= 9) or (low.startswith("[") and low.endswith("]") and low[1:-1].isdigit()):
        return True
    norm = " ".join(low.replace("!", "").replace(".", "").replace(",", "").replace("-", " ").replace("_", " ").split())
    if len(norm.split()) <= 1 and "/" not in clean and "\\" not in clean and "." not in clean:
        return not bool(_WRITE_VERB_FAST_RE.search(norm) or _MUTATING_ORDER_RE.search(norm) or _DESTRUCTIVE_SHELL_RE.search(norm))
    return norm in _PURE_L0_EXEMPT


def _is_l0_exempt_fast(clean_prompt: str) -> bool:
    """Filtro rapido pure-stdlib per conferme pure, handoff verificati, dashboard e capsule."""
    clean = strip_zero_width_chars(clean_prompt or "").strip()
    if not clean or len(clean) <= 2:
        return True
    low = clean.lower()
    if "[nk-anchor:" in low:
        return _validate_handoff_exempt_fast(clean, low)
    if low.startswith("<env_capsule>"):
        return _is_env_capsule_exempt(clean, low)
    if _DIRETTO_CMD_RE.search(low):
        return _is_diretto_exempt(clean, low)
    if detect_outbound_handoff_intent_fast(clean) is not None or (
        bool(_COMPACT_CMD_RE.match(clean))
        and not any(p.search(low) for p in (_DESTRUCTIVE_SHELL_RE, _MUTATING_ORDER_RE, _HANDOFF_MUTATING_ORDER_RE, _WRITE_VERB_FAST_RE))
    ):
        return True
    return _is_menu_or_pure_exempt(clean, low)


def _extract_user_raw_text(rec: Dict[str, Any]) -> str:
    is_u = str(rec.get("type") or "").strip().upper() == "USER_INPUT" or str(rec.get("source") or "").strip().upper() in ("USER", "USER_EXPLICIT") or str(rec.get("role") or "").strip().lower() == "user"
    raw_c = rec.get("content") if rec.get("content") is not None else rec.get("text")
    return raw_c if is_u and isinstance(raw_c, str) and raw_c.strip() else ""


def _extract_user_from_line(line: str) -> str:
    if not (ls := line.strip()).startswith("{"):
        return ""
    try:
        rec = json.loads(ls)
    except Exception:
        return ""
    if not isinstance(rec, dict):
        return ""
    raw_u = _extract_user_raw_text(rec)
    return _strip_xml_wrapper_fast(raw_u) if raw_u else ""


def _resolve_full_transcript_path(tp_path: str) -> str:
    if os.path.basename(tp_path or "").lower() != "transcript.jsonl":
        return tp_path
    cand = os.path.join(os.path.dirname(tp_path), "transcript_full.jsonl")
    try:
        st = os.lstat(cand)
        if ((getattr(st, "st_file_attributes", 0) & 0x400) != 0) or not stat.S_ISREG(st.st_mode):
            return tp_path
    except OSError:
        return tp_path
    return cand


def _scan_tail_chunk_for_user(fh: Any, fsize: int, tail_sz: int) -> str:
    start = max(0, fsize - tail_sz)
    fh.seek(start)
    raw = fh.read(fsize - start)
    if start > 0:
        nl = raw.find(b"\n")
        raw = raw[nl + 1 :] if nl != -1 else b""
    for raw_ln in reversed(raw.decode("utf-8", errors="replace").splitlines()):
        if extracted := _extract_user_from_line(raw_ln):
            return extracted
    return ""


def _read_last_user_prompt(tp_path: str) -> str:
    eff_tp = _resolve_full_transcript_path(tp_path)
    try:
        fsize = os.stat(eff_tp).st_size
    except OSError:
        return ""
    if fsize <= 0:
        return ""
    try:
        with open(eff_tp, "rb") as f:
            for tail_sz in (131072, 524288, 2097152):
                if found := _scan_tail_chunk_for_user(f, fsize, tail_sz):
                    return found
                if fsize <= tail_sz:
                    break
    except OSError:
        return ""
    return ""


def write_signed_l0_gate(gate_file: str, record: Dict[str, Any], *, repo_root: Optional[str] = None, conv_id: Optional[str] = None, key_path: Optional[str] = None) -> Dict[str, Any]:
    """Scrive atomicamente l0_gate_<cid>.json firmato con HMAC-SHA256 EX-06."""
    sign_fn = _z2_attr("sign_l0_gate_payload", None) or _aq_mod().sign_l0_gate_payload
    signed = sign_fn(record, repo_root=repo_root, conv_id=conv_id, key_path=key_path)
    ok, err = atomic_write_json(gate_file, signed, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura l0_gate firmata fallita: {err}")
    return signed


def _load_verified_l0_gate(gate_file: str, prompt_sha: str, *, conv_id: str = "", repo_root: Optional[str] = None, key_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if _stat_safe_file(gate_file) is None:
        return None
    try:
        with open(gate_file, "r", encoding="utf-8") as gf:
            gdata = json.load(gf)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(gdata, dict) or gdata.get("turn_prompt_sha256") != prompt_sha:
        return None
    verify_fn = _z2_attr("verify_l0_gate_hmac", None) or _aq_mod().verify_l0_gate_hmac
    return gdata if verify_fn(gdata, conv_id=conv_id, repo_root=repo_root, key_path=key_path) else None


def _find_verified_l0_gate(hooks_dir: Optional[str], conv_id: str, prompt_sha: str, *, repo_root: Optional[str] = None) -> Optional[Dict[str, Any]]:
    fname = f"l0_gate_{conv_id}.json"
    return next((g for d in iter_hooks_temp_dir_candidates(hooks_dir) if (g := _load_verified_l0_gate(os.path.join(str(d), fname), prompt_sha, conv_id=conv_id, repo_root=repo_root)) is not None), None)


def _is_user_l0_confirmation(raw_prompt: str) -> bool:
    clean = strip_zero_width_chars(raw_prompt or "").strip().lower()
    norm = " ".join(clean.replace("!", "").replace(".", "").replace(",", "").replace("-", " ").replace("_", " ").split())
    return norm in _confirm_l0_phrases()


def _read_tail_bytes(anchor: str, size: int, max_bytes: int) -> bytes:
    """Importa in modo lazy _read_tail_bytes evitando cicli con pre_invocation_anchors."""
    from _internal.nk_hook_gate.pre_invocation_anchors import _read_tail_bytes as _impl

    return _impl(anchor, size, max_bytes)


def _read_prev_non_confirm_sha(tp_path: str) -> str:
    eff_tp = _resolve_full_transcript_path(tp_path)
    if (fsize := _is_safe_file(eff_tp)) is None or fsize <= 0:
        return ""
    try:
        for tail_sz in (131072, 524288, 2097152):
            lines = _read_tail_bytes(eff_tp, fsize, tail_sz).decode("utf-8", errors="replace").splitlines()
            for raw_ln in reversed(lines):
                extracted = _extract_user_from_line(raw_ln)
                if not extracted or _is_user_l0_confirmation(extracted) or _is_l0_exempt_fast(extracted):
                    continue
                return hashlib.sha256(" ".join(extracted.split()).encode("utf-8")).hexdigest()
            if fsize <= tail_sz:
                break
    except (OSError, UnicodeDecodeError):
        return ""
    return ""


def _should_skip_grant_reissue(state: Dict[str, Any], prompt_sha: str, clean_bid: Optional[str]) -> bool:
    if prompt_sha not in (state.get("last_granted_prompt_sha"), state.get("grant_issued_prompt_sha")):
        return False
    return clean_bid is None or clean_bid == state.get("last_granted_brief_id")


def _call_issue_host_grant(eff_root: str, conv_id: str, prompt_sha: str, clean_bid: Optional[str]) -> Optional[Dict[str, Any]]:
    default_grant = _z2_attr("maybe_issue_host_session_grant", None) or _aq_mod().maybe_issue_host_session_grant
    grant_fn = _fg_attr("maybe_issue_host_session_grant", default_grant)
    try:
        res = grant_fn(eff_root, conv_id, prompt_sha, l0_brief_id=clean_bid)
    except TypeError:
        res = grant_fn(eff_root, conv_id, prompt_sha)
    return res if isinstance(res, dict) else None


def _issue_grant_once(eff_root: str, conv_id: str, prompt_sha: str, state: Dict[str, Any], *, brief_id: Optional[str] = None, force_reissue: bool = False) -> None:
    clean_bid = str(brief_id or "").strip() or None
    if not prompt_sha or (not force_reissue and _should_skip_grant_reissue(state, prompt_sha, clean_bid)):
        return
    grant_res = _z2_attr("_call_issue_host_grant", _call_issue_host_grant)(eff_root, conv_id, prompt_sha, clean_bid)
    state["last_granted_prompt_sha"] = state["grant_issued_prompt_sha"] = prompt_sha
    state["last_granted_brief_id"] = clean_bid
    if isinstance(grant_res, dict) and (exp := grant_res.get("expires_at")) is not None:
        state["last_granted_expires_at"] = exp


def _is_confirm_grant_expired(eff_root: str, conv_id: str, state: Dict[str, Any]) -> bool:
    exp = state.get("last_granted_expires_at")
    if exp is not None and not isinstance(exp, bool):
        try:
            if time.time() < float(exp):
                return False
        except (TypeError, ValueError):
            pass
    try:
        verify_fn = _z2_attr("verify_session_grant", None)
        if verify_fn is None:
            from _internal.nk_common.session_grant_store import verify_session_grant as verify_fn
        res = verify_fn(eff_root, conv_id)
    except (ImportError, OSError, ValueError, TypeError):
        return False
    return isinstance(res, dict) and str(res.get("reason") or "") == "grant_expired"


def _apply_confirm_gate_grant(gdata: Dict[str, Any], eff_root: str, conv_id: str, pending_sha: str, state: Dict[str, Any]) -> None:
    """Emette session grant su conferma utente rifiutando gate_mode ECHO e fsm BYPASSED (C7)."""
    fsm = str(gdata.get("fsm_state") or "").strip().upper()
    gate_mode = str(gdata.get("gate_mode") or "").strip().upper()
    if gate_mode != "ECHO" and fsm in (_PENDING_FSM_STATES | _CONFIRMED_FSM_STATES):
        bid = str(gdata.get("brief_id") or "").strip() or None
        force = bool(pending_sha) and _should_skip_grant_reissue(state, pending_sha, bid) and _is_confirm_grant_expired(eff_root, conv_id, state)
        _issue_grant_once(eff_root, conv_id, pending_sha, state, brief_id=bid, force_reissue=force)
    state["l0_pending_confirm_sha"] = ""


def _maybe_grant_on_confirm_turn(tp_path: str, hooks_dir: str, conv_id: str, eff_root: str, last_prompt: str, state: Dict[str, Any]) -> None:
    if not _is_user_l0_confirmation(last_prompt):
        return
    pending_sha = str(state.get("l0_pending_confirm_sha") or "") or _read_prev_non_confirm_sha(tp_path)
    if not pending_sha:
        state["l0_pending_confirm_sha"] = ""
        return
    if (gdata := _find_verified_l0_gate(hooks_dir, conv_id, pending_sha, repo_root=eff_root)) is not None:
        _apply_confirm_gate_grant(gdata, eff_root, conv_id, pending_sha, state)


def _handle_verified_l0_gate(gdata: Dict[str, Any], eff_root: str, conv_id: str, prompt_sha: str, state: Dict[str, Any]) -> None:
    """Gestisce l0_gate HMAC valido disaccoppiando ECHO/BYPASSED da CONFIRMED e grant (C7)."""
    state["verified_l0_prompt_sha"] = prompt_sha
    fsm = str(gdata.get("fsm_state") or "").strip().upper()
    gate_mode = str(gdata.get("gate_mode") or "").strip().upper()
    bid = str(gdata.get("brief_id") or "").strip() or None
    if fsm in _CONFIRMED_FSM_STATES and gate_mode != "ECHO":
        _issue_grant_once(eff_root, conv_id, prompt_sha, state, brief_id=bid)
        state["l0_pending_confirm_sha"] = ""
    elif fsm in _PENDING_FSM_STATES and gate_mode != "ECHO":
        state["l0_pending_confirm_sha"] = "" if _should_skip_grant_reissue(state, prompt_sha, bid) else prompt_sha
    else:
        state["l0_pending_confirm_sha"] = ""


def _record_l0_enforcement(state: Dict[str, Any], prompt_sha: str, epoch: int) -> Optional[str]:
    if str(state.get("enforced_prompt_sha256") or "") == prompt_sha and int(state.get("enforced_epoch", -1)) == epoch:
        return None
    state["enforced_prompt_sha256"], state["enforced_epoch"] = prompt_sha, epoch
    return "[RULE-00.6-ENFORCE] Prompt o task incrementale senza gate L0 verificato: esegui vibe_sprint_router.py --meta-prompt-gate ed esponi lo Specchio Concettuale L0 visibile prima di agire."


def _check_l0_gate_one_shot(tp_path: str, conv_id: str, hooks_dir: Optional[str], state: Dict[str, Any], epoch: int, root: Optional[str] = None, *, last_prompt: Optional[str] = None) -> Optional[str]:
    """Verifica presenza HMAC L0 gate per l'ultimo prompt utente e gestisce grant L0 confermati."""
    eff_prompt = _read_last_user_prompt(tp_path) if last_prompt is None else last_prompt
    if not hooks_dir or not tp_path or not eff_prompt:
        return None
    eff_root = root or str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
    if _is_l0_exempt_fast(eff_prompt):
        _maybe_grant_on_confirm_turn(tp_path, hooks_dir, conv_id, eff_root, eff_prompt, state)
        return None
    prompt_sha = hashlib.sha256(" ".join(eff_prompt.split()).encode("utf-8")).hexdigest()
    if (gdata := _find_verified_l0_gate(hooks_dir, conv_id, prompt_sha, repo_root=eff_root)) is not None:
        _handle_verified_l0_gate(gdata, eff_root, conv_id, prompt_sha, state)
        return None
    return _record_l0_enforcement(state, prompt_sha, epoch)
