"""Helper HMAC L0 gate, scan prompt non-confirm e grant per z2_and_l0 (pure stdlib)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from typing import Any, Dict, Optional

from _internal.nk_acs_fastguard.anchor_reader import _read_tail_bytes
from _internal.nk_acs_fastguard.constants import _fg_attr, _is_safe_file, _stat_safe_file
from _internal.nk_common.constants import ONBOARDING_TRIGGERS
from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_common.staging_manifest import is_reparse_entry

_CONFIRMED_FSM_STATES = frozenset(("CONFIRMED", "BYPASSED"))
_PENDING_FSM_STATES = frozenset(("AWAIT_CONFIRM", "ARMED"))
_ZW_TRANS = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")
_CONFIRM_L0_PHRASES_CACHE: Optional[frozenset[str]] = None


def _z2_attr(name: str, fallback: Any) -> Any:
    z2_mod = sys.modules.get("_internal.nk_acs_fastguard.z2_and_l0")
    return getattr(z2_mod, name, fallback) if z2_mod is not None else fallback


def _helper_l0_mod() -> Any:
    fn = _z2_attr("_l0_mod", None)
    if fn is not None:
        return fn()
    from _internal.nk_acs_fastguard import l0_exempt_rules as m
    return m


def _helper_aq_mod() -> Any:
    fn = _z2_attr("_aq_mod", None)
    if fn is not None:
        return fn()
    from _internal.nk_common import autonomous_queue as m
    return m


def strip_zero_width_chars(text: str) -> str:
    return (text or "").translate(_ZW_TRANS)


def _confirm_l0_phrases() -> frozenset[str]:
    global _CONFIRM_L0_PHRASES_CACHE
    if _CONFIRM_L0_PHRASES_CACHE is not None:
        return _CONFIRM_L0_PHRASES_CACHE
    _CONFIRM_L0_PHRASES_CACHE = frozenset(_helper_l0_mod()._PURE_L0_EXEMPT) - frozenset(ONBOARDING_TRIGGERS)
    if (z2_mod := sys.modules.get("_internal.nk_acs_fastguard.z2_and_l0")) is not None:
        setattr(z2_mod, "_CONFIRM_L0_PHRASES_CACHE", _CONFIRM_L0_PHRASES_CACHE)
    return _CONFIRM_L0_PHRASES_CACHE


def write_signed_l0_gate(gate_file: str, record: Dict[str, Any], *, repo_root: Optional[str] = None, conv_id: Optional[str] = None, key_path: Optional[str] = None) -> Dict[str, Any]:
    """Scrive atomicamente l0_gate_<cid>.json firmato con HMAC-SHA256 EX-06."""
    sign_fn = _z2_attr("sign_l0_gate_payload", None) or _helper_aq_mod().sign_l0_gate_payload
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
    verify_fn = _z2_attr("verify_l0_gate_hmac", None) or _helper_aq_mod().verify_l0_gate_hmac
    return gdata if verify_fn(gdata, conv_id=conv_id, repo_root=repo_root, key_path=key_path) else None


def _gate_file_matches(gate_file: str, prompt_sha: str, *, conv_id: str = "", repo_root: Optional[str] = None, key_path: Optional[str] = None) -> bool:
    return _load_verified_l0_gate(gate_file, prompt_sha, conv_id=conv_id, repo_root=repo_root, key_path=key_path) is not None


def _find_verified_l0_gate(hooks_dir: Optional[str], conv_id: str, prompt_sha: str, *, repo_root: Optional[str] = None) -> Optional[Dict[str, Any]]:
    fname = f"l0_gate_{conv_id}.json"
    return next((g for d in iter_hooks_temp_dir_candidates(hooks_dir) if (g := _load_verified_l0_gate(os.path.join(str(d), fname), prompt_sha, conv_id=conv_id, repo_root=repo_root)) is not None), None)


def _is_user_l0_confirmation(raw_prompt: str) -> bool:
    clean = strip_zero_width_chars(raw_prompt or "").strip().lower()
    norm = " ".join(clean.replace("!", "").replace(".", "").replace(",", "").replace("-", " ").replace("_", " ").split())
    return norm in _confirm_l0_phrases()


def _find_prev_non_confirm_sha_in_chunk(eff_tp: str, fsize: int, tail_sz: int, l0m: Any) -> str:
    lines = _read_tail_bytes(eff_tp, fsize, tail_sz).decode("utf-8", errors="replace").splitlines()
    for raw_ln in reversed(lines):
        extracted = l0m._extract_user_from_line(raw_ln)
        if not extracted or _is_user_l0_confirmation(extracted) or l0m._is_l0_exempt_fast(extracted):
            continue
        return hashlib.sha256(" ".join(extracted.split()).encode("utf-8")).hexdigest()
    return ""


def _scan_prev_non_confirm_sha_progressive(eff_tp: str, fsize: int, l0m: Any) -> str:
    for tail_sz in (131072, 524288, 2097152):
        if sha := _find_prev_non_confirm_sha_in_chunk(eff_tp, fsize, tail_sz, l0m):
            return sha
        if fsize <= tail_sz:
            break
    return ""


def _read_prev_non_confirm_sha(tp_path: str) -> str:
    l0m = _helper_l0_mod()
    eff_tp = l0m._resolve_full_transcript_path(tp_path)
    if (fsize := _is_safe_file(eff_tp)) is None or fsize <= 0:
        return ""
    try:
        return _scan_prev_non_confirm_sha_progressive(eff_tp, fsize, l0m)
    except (OSError, UnicodeDecodeError):
        return ""


def _should_skip_grant_reissue(state: Dict[str, Any], prompt_sha: str, clean_bid: Optional[str]) -> bool:
    if prompt_sha not in (state.get("last_granted_prompt_sha"), state.get("grant_issued_prompt_sha")):
        return False
    return clean_bid is None or clean_bid == state.get("last_granted_brief_id")


def _call_issue_host_grant(eff_root: str, conv_id: str, prompt_sha: str, clean_bid: Optional[str]) -> Optional[Dict[str, Any]]:
    fg_fn = _z2_attr("_fg_attr", _fg_attr)
    default_grant = _z2_attr("maybe_issue_host_session_grant", None) or _helper_aq_mod().maybe_issue_host_session_grant
    grant_fn = fg_fn("maybe_issue_host_session_grant", default_grant)
    try:
        res = grant_fn(eff_root, conv_id, prompt_sha, l0_brief_id=clean_bid)
    except TypeError:
        res = grant_fn(eff_root, conv_id, prompt_sha)
    return res if isinstance(res, dict) else None


def _norm_bid(brief_id: Optional[str]) -> Optional[str]:
    return str(brief_id or "").strip() or None


def _record_granted_state(
    state: Dict[str, Any], prompt_sha: str, clean_bid: Optional[str], grant_res: Optional[Dict[str, Any]],
) -> None:
    state["last_granted_prompt_sha"] = state["grant_issued_prompt_sha"] = prompt_sha
    state["last_granted_brief_id"] = clean_bid
    if isinstance(grant_res, dict) and (exp := grant_res.get("expires_at")) is not None:
        state["last_granted_expires_at"] = exp


def _issue_grant_once(
    eff_root: str, conv_id: str, prompt_sha: str, state: Dict[str, Any], *,
    brief_id: Optional[str] = None, force_reissue: bool = False,
) -> None:
    clean_bid = _norm_bid(brief_id)
    if not prompt_sha or (not force_reissue and _should_skip_grant_reissue(state, prompt_sha, clean_bid)):
        return
    grant_res = _z2_attr("_call_issue_host_grant", _call_issue_host_grant)(eff_root, conv_id, prompt_sha, clean_bid)
    _record_granted_state(state, prompt_sha, clean_bid, grant_res)


def _is_ram_grant_fresh(state: Dict[str, Any]) -> bool:
    exp = state.get("last_granted_expires_at")
    if exp is None or isinstance(exp, bool):
        return False
    try:
        return time.time() < float(exp)
    except (TypeError, ValueError):
        return False


def _is_confirm_grant_expired(eff_root: str, conv_id: str, state: Dict[str, Any]) -> bool:
    if _is_ram_grant_fresh(state):
        return False
    try:
        verify_fn = _z2_attr("verify_session_grant", None)
        if verify_fn is None:
            from _internal.nk_common.session_grant_store import verify_session_grant as verify_fn
        res = verify_fn(eff_root, conv_id)
    except (ImportError, OSError, ValueError, TypeError):
        return False
    if not isinstance(res, dict):
        return False
    reason = str(res.get("reason") or "")
    return reason != "grant_revoked" and reason == "grant_expired"


def _apply_confirm_gate_grant(gdata: Dict[str, Any], eff_root: str, conv_id: str, pending_sha: str, state: Dict[str, Any]) -> None:
    if str(gdata.get("fsm_state") or "").strip().upper() in (_PENDING_FSM_STATES | _CONFIRMED_FSM_STATES):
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
    state["verified_l0_prompt_sha"] = prompt_sha
    fsm = str(gdata.get("fsm_state") or "").strip().upper()
    bid = str(gdata.get("brief_id") or "").strip() or None
    if fsm in _CONFIRMED_FSM_STATES:
        _issue_grant_once(eff_root, conv_id, prompt_sha, state, brief_id=bid)
        state["l0_pending_confirm_sha"] = ""
    elif fsm in _PENDING_FSM_STATES:
        state["l0_pending_confirm_sha"] = "" if _should_skip_grant_reissue(state, prompt_sha, bid) else prompt_sha
    else:
        state["l0_pending_confirm_sha"] = ""


def _record_l0_enforcement(state: Dict[str, Any], prompt_sha: str, epoch: int) -> Optional[str]:
    if str(state.get("enforced_prompt_sha256") or "") == prompt_sha and int(state.get("enforced_epoch", -1)) == epoch:
        return None
    state["enforced_prompt_sha256"], state["enforced_epoch"] = prompt_sha, epoch
    return "[RULE-00.6-ENFORCE] Prompt o task incrementale senza gate L0 verificato: esegui vibe_sprint_router.py --meta-prompt-gate ed esponi lo Specchio Concettuale L0 visibile prima di agire."
