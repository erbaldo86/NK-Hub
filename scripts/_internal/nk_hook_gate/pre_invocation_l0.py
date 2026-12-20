"""Esenzioni L0, HMAC gate verification e C7 hard-deny BYPASSED/ECHO per PreInvocation (pure stdlib)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import sys
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, Mapping, Optional, Tuple

from _internal.nk_common import ONBOARDING_TRIGGERS
try:
    from _internal.nk_common import ALL_ONBOARDING_TRIGGERS, ONBOARDING_ALIASES
except ImportError:
    ONBOARDING_ALIASES = ("nk hub", "nk_hub", "nkab")
    ALL_ONBOARDING_TRIGGERS = ONBOARDING_TRIGGERS + ONBOARDING_ALIASES
from _internal.nk_common.host_adapter import HOST_TRANSCRIPT_FILENAME, HOST_TRANSCRIPT_FULL_FILENAME
from _internal.nk_common.epistemic_firewall_rules import (
    HANDOFF_V2_START_ACTIVE, HANDOFF_V2_START_PASSIVE, _AGENT_DIRECTIVE_CUE_RE, _DESTRUCTIVE_SHELL_RE,
    _HANDOFF_MUTATING_ORDER_RE, _SHA256_HEX64_RE, check_passive_v2_tiered_content, detect_outbound_handoff_intent_fast,
    evaluate_epistemic_firewall_rules, extract_t12_scan_lines, has_unprohibited_pattern, has_unprohibited_smuggle, strip_zero_width_chars,
)
from _internal.nk_common.io import atomic_write_json, is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_common.prompt_routing_rules import is_pure_qa_readonly_prompt
from _internal.nk_hook_gate.cabina_l0_nudge import build_cabina_l0_nudge, is_cabina_root
from _internal.nk_hook_gate.validator_cleanroom_guard import build_validator_cleanroom_nudge, is_validator_cleanroom_prompt
from _internal.nk_hook_gate.pre_invocation_state import _WORKSPACE_ROOT, _fg_attr, _is_safe_file, _stat_safe_file

_CONFIRMED_FSM_STATES = frozenset(("CONFIRMED",))
_PENDING_FSM_STATES = frozenset(("AWAIT_CONFIRM", "ARMED"))
_EXTERNAL_APP_EXTRA_SCOPES_ALLOWLIST: Tuple[str, ...] = (
    "nk_project.json", "DECISIONS.md", "package.json", "pyproject.toml", "tsconfig.json",
    "alembic.ini", "docker-compose.yml", "Dockerfile", "prisma/", "app/", "components/",
    "lib/", "pages/", "nk_tracking/reports_and_briefs/",
)
_EXTERNAL_APP_BUGFIX_EXTRA_SCOPES: Tuple[str, ...] = (
    "app/", "components/", "lib/", "pages/", "nk_tracking/reports_and_briefs/",
)
_DEFAULT_L0_GATE_TTL_SEC = 1800.0
_DEFAULT_SIGNED_GATE_TTL_SEC = 43200.0
_MAX_L0_GATE_TTL_SEC = 86400.0
_CONFIRM_L0_PHRASES_CACHE: Optional[FrozenSet[str]] = None

_EXTRA_CONFIRM_L0_PHRASES: FrozenSet[str] = frozenset(("procedi con tutti i punti", "procedi pure con tutti i punti", "ok procedi", "si procedi", "sì procedi", "approvo e procedi", "approvo procedi", "confermo procedi"))
_PURE_L0_EXEMPT: FrozenSet[str] = frozenset((
    "ok", "si", "sì", "procedi", "procedi pure", "procedi con il piano", "confermo", "approvo", "vai", "vai pure",
    "vai avanti", "proceed", "premi proceed", "continua", "riprendi", "avanti",
    "procedi alla creazione dell implementation plan",
    "procedi alla creazione dell'implementation plan",
)) | frozenset(ONBOARDING_TRIGGERS) | frozenset(ONBOARDING_ALIASES) | _EXTRA_CONFIRM_L0_PHRASES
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
    r"\b(?:modifica(?:re)?|implementa(?:re)?|sviluppa(?:re)?|refactor(?:ing)?|scrivi|scrivere|aggiorna(?:re)?|crea(?:re)?|inserisci|correggi|"
    r"edit|write|delete|fix|patch|update|create|run|exec|execute|install|deploy|commit|push|remove|rename|replace|overwrite|apply|modify|rewrite|append|insert|add)\b",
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
    _CONFIRM_L0_PHRASES_CACHE = (frozenset(_PURE_L0_EXEMPT) | _EXTRA_CONFIRM_L0_PHRASES) - frozenset(ALL_ONBOARDING_TRIGGERS)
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


_WRAPPER_TAG_RE = re.compile(
    r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE|SYSTEM_MESSAGE|CONTEXT_SUMMARY)\b[^>]*>(.*?)</\1>",
    flags=re.DOTALL | re.IGNORECASE,
)


def _has_unsafe_wrapper_tag_content(raw_text: str) -> bool:
    for _tag, body in _WRAPPER_TAG_RE.findall(str(raw_text or "")):
        if any(p.search(body) for p in (_DESTRUCTIVE_SHELL_RE, _MUTATING_ORDER_RE, _HANDOFF_MUTATING_ORDER_RE)):
            return True
    return False


def _strip_xml_wrapper_fast(raw_text: str) -> str:
    """Estrae <USER_REQUEST> o rimuove envelope XML Antigravity in sola stdlib."""
    cleaned = _WRAPPER_TAG_RE.sub("", str(raw_text or "")).strip()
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


def _is_menu_selector(low: str) -> bool:
    inner = low[1:-1] if (low.startswith("[") and low.endswith("]")) else low
    return inner in ("0", "1", "2", "3", "4")


def _is_menu_or_pure_exempt(clean: str, low: str) -> bool:
    if any(tok in clean for tok in _SHELL_META_TOKENS):
        return False
    if _is_menu_selector(low):
        return True
    norm = " ".join(low.replace("!", "").replace(".", "").replace(",", "").replace("-", " ").replace("_", " ").split())
    if len(norm.split()) <= 1 and "/" not in clean and "\\" not in clean and "." not in clean:
        return not bool(_WRITE_VERB_FAST_RE.search(norm) or _MUTATING_ORDER_RE.search(norm) or _DESTRUCTIVE_SHELL_RE.search(norm))
    return norm in _PURE_L0_EXEMPT


def _is_qa_readonly_exempt_fast(clean_prompt: str) -> bool:
    """Esenta query Q&A concettuali/informative solo se prive di verbi mutanti e meta-token shell."""
    clean = strip_zero_width_chars(clean_prompt or "").strip()
    if not is_pure_qa_readonly_prompt(clean):
        return False
    low = clean.lower()
    if _WRITE_VERB_FAST_RE.search(low):
        return False
    return not any(p.search(clean) for p in (_DESTRUCTIVE_SHELL_RE, _MUTATING_ORDER_RE, _HANDOFF_MUTATING_ORDER_RE))


def _is_janitor_sidecar_exempt(clean: str, low: str) -> bool:
    """Esenta il prompt schedulato reversibile nk-janitor-weekly senza shell chaining ne --purge."""
    if len(clean) > 900 or any(tok in clean for tok in (";", "&&", "||", "|", "`", "$(", "\n", "\r")):
        return False
    req = (
        "esegui la manutenzione settimanale reversibile di nk janitor su",
        "scripts/nk_janitor.py --root",
        "--quarantine --json",
        "non eseguire mai --purge, deleteconversation o git push",
    )
    if not all(k in low for k in req):
        return False
    stripped = low.replace("non eseguire mai --purge, deleteconversation o git push", "")
    if "--purge" in stripped or "deleteconversation" in stripped or "git push" in stripped:
        return False
    return not any(p.search(stripped) for p in (_DESTRUCTIVE_SHELL_RE, _MUTATING_ORDER_RE, _HANDOFF_MUTATING_ORDER_RE, _WRITE_VERB_FAST_RE))


def _is_l0_exempt_fast(clean_prompt: str) -> bool:
    """Filtro rapido pure-stdlib per conferme pure, handoff verificati, Q&A read-only e capsule."""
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
    if _is_janitor_sidecar_exempt(clean, low):
        return True
    if detect_outbound_handoff_intent_fast(clean) is not None or (
        bool(_COMPACT_CMD_RE.match(clean))
        and not any(p.search(low) for p in (_DESTRUCTIVE_SHELL_RE, _MUTATING_ORDER_RE, _HANDOFF_MUTATING_ORDER_RE, _WRITE_VERB_FAST_RE))
    ):
        return True
    if _is_menu_or_pure_exempt(clean, low):
        return True
    return _is_qa_readonly_exempt_fast(clean)


def _extract_raw_content_str(raw_c: Any) -> str:
    if isinstance(raw_c, str):
        return raw_c if raw_c.strip() else ""
    if isinstance(raw_c, list):
        parts = [it if isinstance(it, str) else (it.get("text") or it.get("content") or "" if isinstance(it, dict) else "") for it in raw_c]
        joined = "\n".join(p for p in parts if isinstance(p, str) and p.strip())
        return joined if joined.strip() else ""
    return ""


def _extract_user_raw_text(rec: Dict[str, Any]) -> str:
    is_u = str(rec.get("type") or "").strip().upper() == "USER_INPUT" or str(rec.get("source") or "").strip().upper() in ("USER", "USER_EXPLICIT") or str(rec.get("role") or "").strip().lower() == "user"
    if not is_u:
        return ""
    raw_c = rec.get("content") if rec.get("content") is not None else rec.get("text")
    return _extract_raw_content_str(raw_c)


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
    if not raw_u:
        return ""
    if _has_unsafe_wrapper_tag_content(raw_u):
        return raw_u.strip()
    return _strip_xml_wrapper_fast(raw_u)


def _resolve_full_transcript_path(tp_path: str) -> str:
    if os.path.basename(tp_path or "").lower() != HOST_TRANSCRIPT_FILENAME:
        return tp_path
    cand = os.path.join(os.path.dirname(tp_path), HOST_TRANSCRIPT_FULL_FILENAME)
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
    rec = dict(record)
    rec.setdefault("ts", time.time())
    rec.setdefault("ttl_seconds", _DEFAULT_SIGNED_GATE_TTL_SEC)
    signed = sign_fn(rec, repo_root=repo_root, conv_id=conv_id, key_path=key_path)
    ok, err = atomic_write_json(gate_file, signed, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura l0_gate firmata fallita: {err}")
    return signed


def _l0_gate_matches_prompt_sha(gdata: Any, prompt_sha: str) -> bool:
    if not isinstance(gdata, dict):
        return False
    if gdata.get("turn_prompt_sha256") == prompt_sha:
        return True
    orig = gdata.get("origin_prompt_sha256")
    return isinstance(orig, str) and bool(_SHA256_HEX64_RE.fullmatch(orig)) and orig.lower() == prompt_sha.lower()


def _l0_gate_ttl_valid(gdata: Mapping[str, Any]) -> bool:
    if "ts" not in gdata or "ttl_seconds" not in gdata:
        return False
    raw_ts = gdata.get("ts")
    if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)) or not math.isfinite(float(raw_ts)) or float(raw_ts) <= 0.0:
        return False
    raw_ttl = gdata.get("ttl_seconds")
    if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, (int, float)) or not math.isfinite(float(raw_ttl)) or float(raw_ttl) <= 0.0:
        return False
    eff_ttl, age = min(float(raw_ttl), _MAX_L0_GATE_TTL_SEC), time.time() - float(raw_ts)
    return (-300.0 <= age <= eff_ttl)


def _load_verified_l0_gate(gate_file: str, prompt_sha: Optional[str], *, conv_id: str = "", repo_root: Optional[str] = None, key_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if _stat_safe_file(gate_file) is None:
        return None
    try:
        with open(gate_file, "r", encoding="utf-8") as gf:
            gdata = json.load(gf, object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(gdata, dict) or not _l0_gate_ttl_valid(gdata):
        return None
    if prompt_sha is not None and not _l0_gate_matches_prompt_sha(gdata, prompt_sha):
        return None
    verify_fn = _z2_attr("verify_l0_gate_hmac", None) or _aq_mod().verify_l0_gate_hmac
    return gdata if verify_fn(gdata, conv_id=conv_id, repo_root=repo_root, key_path=key_path) else None


def _find_verified_l0_gate(hooks_dir: Optional[str], conv_id: str, prompt_sha: Optional[str], *, repo_root: Optional[str] = None) -> Optional[Dict[str, Any]]:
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


def _derive_server_extra_scopes(eff_root: Optional[str], mission_kind: Optional[str]) -> Tuple[str, ...]:
    """Deriva extra_scopes solo lato server: () fisso su HUB_SOVEREIGN, allowlist chiusa su EXTERNAL_APP."""
    from _internal.win32_2pc_engine.tier_classifier import classify_repo_role
    role = classify_repo_role(Path(eff_root)) if eff_root else "HUB_SOVEREIGN"
    if role != "EXTERNAL_APP":
        return ()
    mk = str(mission_kind or "").strip().upper()
    if mk in ("M1_NEW_APP", "M2_ADD_FEATURE"):
        return _EXTERNAL_APP_EXTRA_SCOPES_ALLOWLIST
    if mk == "M3_FIX_BUG":
        return _EXTERNAL_APP_BUGFIX_EXTRA_SCOPES
    return ("nk_tracking/reports_and_briefs/",) if mk == "M4_AUDIT_PRE_GO_LIVE" else ()


def _should_skip_grant_reissue(
    state: Dict[str, Any], prompt_sha: str, clean_bid: Optional[str], extra_scopes: Tuple[str, ...] = (),
) -> bool:
    if prompt_sha not in (state.get("last_granted_prompt_sha"), state.get("grant_issued_prompt_sha")):
        return False
    if clean_bid is not None and clean_bid != state.get("last_granted_brief_id"):
        return False
    cur_extra = set(state.get("last_granted_extra_scopes") or ())
    return set(extra_scopes).issubset(cur_extra)


def _invoke_grant_fn_compat(
    grant_fn: Any, eff_root: str, conv_id: str, prompt_sha: str, clean_bid: Optional[str], eff_extra: Optional[Tuple[str, ...]],
    *, allow_expired_reissue: bool = False,
) -> Any:
    if allow_expired_reissue:
        try:
            return grant_fn(eff_root, conv_id, prompt_sha, l0_brief_id=clean_bid, extra_scopes=eff_extra, allow_expired_reissue=True)
        except TypeError:
            pass
    if eff_extra:
        try:
            return grant_fn(eff_root, conv_id, prompt_sha, l0_brief_id=clean_bid, extra_scopes=eff_extra)
        except TypeError:
            pass
    try:
        return grant_fn(eff_root, conv_id, prompt_sha, l0_brief_id=clean_bid)
    except TypeError:
        return grant_fn(eff_root, conv_id, prompt_sha)


def _call_issue_host_grant(
    eff_root: str, conv_id: str, prompt_sha: str, clean_bid: Optional[str], extra_scopes: Tuple[str, ...] = (),
    *, allow_expired_reissue: bool = False,
) -> Optional[Dict[str, Any]]:
    default_grant = _z2_attr("maybe_issue_host_session_grant", None) or _aq_mod().maybe_issue_host_session_grant
    grant_fn = _fg_attr("maybe_issue_host_session_grant", default_grant)
    eff_extra = tuple(extra_scopes) if extra_scopes else None
    res = _invoke_grant_fn_compat(grant_fn, eff_root, conv_id, prompt_sha, clean_bid, eff_extra, allow_expired_reissue=allow_expired_reissue)
    return res if isinstance(res, dict) else None


def _record_issued_grant_state(
    state: Dict[str, Any], prompt_sha: str, clean_bid: Optional[str], extra_scopes: Tuple[str, ...], grant_res: Optional[Dict[str, Any]],
) -> None:
    state["last_granted_prompt_sha"] = state["grant_issued_prompt_sha"] = prompt_sha
    state["last_granted_brief_id"] = clean_bid
    if extra_scopes:
        state["last_granted_extra_scopes"] = list(dict.fromkeys((*tuple(state.get("last_granted_extra_scopes") or ()), *extra_scopes)))
    if isinstance(grant_res, dict) and (exp := grant_res.get("expires_at")) is not None:
        state["last_granted_expires_at"] = exp


def _issue_grant_once(
    eff_root: str, conv_id: str, prompt_sha: str, state: Dict[str, Any],
    *, brief_id: Optional[str] = None, force_reissue: bool = False, extra_scopes: Tuple[str, ...] = (),
) -> None:
    clean_bid = str(brief_id or "").strip() or None
    if not prompt_sha or (not force_reissue and _should_skip_grant_reissue(state, prompt_sha, clean_bid, extra_scopes)):
        return
    call_fn = _z2_attr("_call_issue_host_grant", _call_issue_host_grant)
    if force_reissue:
        try:
            grant_res = call_fn(eff_root, conv_id, prompt_sha, clean_bid, extra_scopes, allow_expired_reissue=True)
        except TypeError:
            grant_res = call_fn(eff_root, conv_id, prompt_sha, clean_bid, extra_scopes)
    else:
        try:
            grant_res = call_fn(eff_root, conv_id, prompt_sha, clean_bid, extra_scopes)
        except TypeError:
            grant_res = call_fn(eff_root, conv_id, prompt_sha, clean_bid)
    _record_issued_grant_state(state, prompt_sha, clean_bid, extra_scopes, grant_res)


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


def _sync_lane_fields_to_state(gdata: Dict[str, Any], state: Dict[str, Any]) -> None:
    pairs = (("execution_lane", "active_execution_lane"), ("effective_tier", "active_effective_tier"), ("mission_kind", "active_mission_kind"), ("ux_mode", "active_ux_mode"))
    for src_k, dst_k in pairs:
        if isinstance(val := gdata.get(src_k), str) and val.strip():
            state[dst_k] = val.strip()


def _verify_sealed_intake_if_required(gdata: Dict[str, Any], eff_root: str, conv_id: str, state: Dict[str, Any], hooks_dir: Optional[str] = None) -> bool:
    if gdata.get("intake_sealed") is not True:
        return True
    bid = str(gdata.get("brief_id") or "").strip()
    if not bid or not conv_id:
        return False
    from _internal.vibe_sprint_router.intake_compiler import verify_intake_seal
    for d in iter_hooks_temp_dir_candidates(hooks_dir):
        seal_p = Path(str(d)) / f"intake_seal_{conv_id}_{bid}.json"
        if seal_p.is_file() and (v := verify_intake_seal(seal_p, Path(eff_root), conv_id, expected_brief_id=bid)):
            state["active_intake_spec_sha256"] = str(v.get("spec_sha256") or "")
            return True
    return False


def _apply_confirm_gate_grant(
    gdata: Dict[str, Any], eff_root: str, conv_id: str, pending_sha: str, state: Dict[str, Any], *, hooks_dir: Optional[str] = None,
) -> None:
    """Emette session grant su conferma utente rifiutando gate_mode ECHO, fsm BYPASSED o intake_seal mancante."""
    _sync_lane_fields_to_state(gdata, state)
    fsm, gate_mode = str(gdata.get("fsm_state") or "").strip().upper(), str(gdata.get("gate_mode") or "").strip().upper()
    if gate_mode != "ECHO" and fsm in (_PENDING_FSM_STATES | _CONFIRMED_FSM_STATES) and _verify_sealed_intake_if_required(gdata, eff_root, conv_id, state, hooks_dir=hooks_dir):
        bid = str(gdata.get("brief_id") or "").strip() or None
        extra_scopes = _derive_server_extra_scopes(eff_root, gdata.get("mission_kind"))
        force = bool(pending_sha) and _should_skip_grant_reissue(state, pending_sha, bid, extra_scopes) and _is_confirm_grant_expired(eff_root, conv_id, state)
        _issue_grant_once(eff_root, conv_id, pending_sha, state, brief_id=bid, force_reissue=force, extra_scopes=extra_scopes)
    state["l0_pending_confirm_sha"] = ""


def _load_confirm_fallback_gate(hooks_dir: str, conv_id: str, eff_root: str) -> Tuple[Optional[Dict[str, Any]], str]:
    fb = _find_verified_l0_gate(hooks_dir, conv_id, None, repo_root=eff_root)
    if fb is None:
        return None, ""
    if not _l0_gate_ttl_valid(fb) or fb.get("intake_sealed") is True:
        return None, ""
    fb_cid = str(fb.get("conv_id") or "").strip()
    if fb_cid and fb_cid != conv_id:
        return None, ""
    gm = str(fb.get("gate_mode") or "").strip().upper()
    fsm = str(fb.get("fsm_state") or "").strip().upper()
    tp_sha = fb.get("turn_prompt_sha256")
    valid = gm not in ("ECHO", "OFF", "BYPASS", "SINGLE_GATE_MODE_D") and fsm in (_PENDING_FSM_STATES | _CONFIRMED_FSM_STATES) and isinstance(tp_sha, str) and bool(_SHA256_HEX64_RE.fullmatch(tp_sha))
    return (fb, str(tp_sha)) if valid else (None, "")

def _maybe_grant_on_confirm_turn(tp_path: str, hooks_dir: str, conv_id: str, eff_root: str, last_prompt: str, state: Dict[str, Any]) -> None:
    if not _is_user_l0_confirmation(last_prompt):
        return
    pending_sha = str(state.get("l0_pending_confirm_sha") or "") or _read_prev_non_confirm_sha(tp_path)
    gdata = _find_verified_l0_gate(hooks_dir, conv_id, pending_sha, repo_root=eff_root) if pending_sha else None
    if gdata is None:
        gdata, pending_sha = _load_confirm_fallback_gate(hooks_dir, conv_id, eff_root)
    if gdata is not None and pending_sha:
        _apply_confirm_gate_grant(gdata, eff_root, conv_id, pending_sha, state, hooks_dir=hooks_dir)
    else:
        state["l0_pending_confirm_sha"] = ""


def _handle_verified_l0_gate(
    gdata: Dict[str, Any], eff_root: str, conv_id: str, prompt_sha: str, state: Dict[str, Any], *, hooks_dir: Optional[str] = None,
) -> None:
    """Gestisce l0_gate HMAC valido disaccoppiando ECHO/BYPASSED/seal fallito da CONFIRMED e grant."""
    state["verified_l0_prompt_sha"] = prompt_sha
    _sync_lane_fields_to_state(gdata, state)
    fsm = str(gdata.get("fsm_state") or "").strip().upper()
    if str(gdata.get("gate_mode") or "").strip().upper() == "ECHO" or not _verify_sealed_intake_if_required(gdata, eff_root, conv_id, state, hooks_dir=hooks_dir):
        state["l0_pending_confirm_sha"] = ""
        return
    bid = str(gdata.get("brief_id") or "").strip() or None
    extra_scopes = _derive_server_extra_scopes(eff_root, gdata.get("mission_kind"))
    if fsm in _CONFIRMED_FSM_STATES:
        _issue_grant_once(eff_root, conv_id, prompt_sha, state, brief_id=bid, extra_scopes=extra_scopes)
        state["l0_pending_confirm_sha"] = ""
    elif fsm in _PENDING_FSM_STATES:
        state["l0_pending_confirm_sha"] = "" if _should_skip_grant_reissue(state, prompt_sha, bid, extra_scopes) else prompt_sha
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
    if is_cabina_root(eff_root):
        return build_cabina_l0_nudge(eff_root, eff_prompt, state, epoch)
    if is_validator_cleanroom_prompt(eff_prompt):
        return build_validator_cleanroom_nudge(eff_root, eff_prompt, state, epoch)
    if _is_l0_exempt_fast(eff_prompt):
        _maybe_grant_on_confirm_turn(tp_path, hooks_dir, conv_id, eff_root, eff_prompt, state)
        return None
    prompt_sha = hashlib.sha256(" ".join(eff_prompt.split()).encode("utf-8")).hexdigest()
    if (gdata := _find_verified_l0_gate(hooks_dir, conv_id, prompt_sha, repo_root=eff_root)) is not None:
        _handle_verified_l0_gate(gdata, eff_root, conv_id, prompt_sha, state, hooks_dir=hooks_dir)
        return None
    return _record_l0_enforcement(state, prompt_sha, epoch)