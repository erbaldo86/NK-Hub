# -*- coding: utf-8 -*-
"""Bridge Autopilot v2.3: lease capsula EX-06 HMAC e Option A Window Rotation."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.host_adapter import (
    HOST_TRANSCRIPT_FILENAME,
    HOST_TRANSCRIPT_FULL_FILENAME,
    resolve_host_brain_dir,
)
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    unlink_with_retry,
    win_long_path,
)
from _internal.nk_common.oracle_lock import _ensure_hmac_key
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.transcript_guards import is_subagent_transcript_head

_AP_CAPSULE_DOMAIN = b"nk-ap-capsule-v1:"
_AP_CAPSULE_MAX_TTL_SEC = 3600
_AP_CAPSULE_DEFAULT_TTL_SEC = 600
_AP_BRIDGE_ALLOWED_METHODS = frozenset(("CreateConversation", "GetConversation"))
_AP_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_AP_STAGE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_AP_LEASE_NAME_RE = re.compile(r"^ap_capsule_[0-9a-f]{32}_[0-9a-f]{8,64}\.json$")
_AP_LEAF_AGENT_NAMES = frozenset((
    "nk-arch-specifier", "nk-specifier-agent", "nk-builder-agent",
    "nk-security-dast-auditor", "nk-rsi-auditor", "nk-scribe-agent", "leaf", "subagent", "leaf_subagent",
))


def _has_reparse_chain(path: Path) -> bool:
    return is_reparse_entry(path) or any(is_reparse_entry(anc) for anc in path.parents)


def _check_existing_ancestors_no_reparse(path: Path) -> None:
    if _has_reparse_chain(path):
        raise OSError(f"Reparse point vietato su percorso: {path}")


def _resolve_safe_hooks_dir(hooks_dir: Optional[Path] = None, *, create: bool = True) -> Path:
    eff = Path(hooks_dir) if hooks_dir is not None else get_hooks_temp_dir_common(create=False)
    _check_existing_ancestors_no_reparse(eff)
    if create:
        eff.mkdir(parents=True, exist_ok=True)
        _check_existing_ancestors_no_reparse(eff)
    return eff


def _validate_capsule_lease_inputs(payload: Mapping[str, Any]) -> Tuple[str, str, str, int]:
    parent_cid = str(payload.get("parent_cid") or "").strip()
    if not _AP_CID_RE.fullmatch(parent_cid) or parent_cid.lower().startswith("default_"):
        raise ValueError("parent_cid non valido per lease capsula")
    p_sha = str(payload.get("prompt_sha256") or "").strip().lower()
    if not is_valid_sha256_hex(p_sha):
        raise ValueError("prompt_sha256 non valido (richiesti 64 hex)")
    stage = str(payload.get("stage") or "builder").strip().lower()
    if not _AP_STAGE_RE.fullmatch(stage):
        raise ValueError(f"stage non valido: {stage!r}")
    raw_ttl = payload.get("ttl_sec", _AP_CAPSULE_DEFAULT_TTL_SEC)
    if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, (int, float)) or not math.isfinite(float(raw_ttl)):
        raise ValueError("ttl_sec non valido")
    return parent_cid, p_sha, stage, int(max(1, min(_AP_CAPSULE_MAX_TTL_SEC, int(raw_ttl))))


def _is_leaf_caller_env(env: Optional[Mapping[str, str]], conv_id: str, brain_dir: Optional[Path] = None) -> bool:
    eff_env = os.environ if env is None else env
    if any(str(eff_env.get(k) or "").strip().lower() in ("1", "true", "yes") for k in ("NK_IS_SUBAGENT", "ANTIGRAVITY_IS_SUBAGENT", "NK_SUBAGENT_LEAF")):
        return True
    if any(str(eff_env.get(k) or "").strip() for k in ("ANTIGRAVITY_PARENT_CONVERSATION_ID", "NK_SUBAGENT_ID")):
        return True
    caller = str(eff_env.get("NK_CALLER_AGENT") or "").strip().lower()
    if caller and (caller in _AP_LEAF_AGENT_NAMES or caller.startswith("autopilot-")):
        return True
    if not conv_id or not _AP_CID_RE.fullmatch(conv_id):
        return False
    eff_brain = Path(brain_dir) if brain_dir is not None else resolve_host_brain_dir()
    logs_dir = eff_brain / conv_id / ".system_generated" / "logs"
    for fname in (HOST_TRANSCRIPT_FULL_FILENAME, HOST_TRANSCRIPT_FILENAME):
        tp = logs_dir / fname
        if tp.is_file() and not _has_reparse_chain(tp) and is_subagent_transcript_head(str(tp), max_non_empty=40):
            return True
    return False


def _assert_not_leaf_or_night(
    assert_not_night_fn: Callable[[Optional[Mapping[str, str]]], None],
    env: Optional[Mapping[str, str]],
    conv_id: str,
    brain_dir: Optional[Path],
    action: str,
    *,
    repo_root: Optional[Path] = None,
    hooks_dir: Optional[Path] = None,
) -> str:
    assert_not_night_fn(env)
    eff_env = os.environ if env is None else env
    env_cid = str(eff_env.get("NK_CONVERSATION_ID") or eff_env.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    clean_cid = str(conv_id or "").strip()
    if env_cid and clean_cid and env_cid != clean_cid:
        raise PermissionError(f"CID_MISMATCH:{action}")
    cids = tuple(dict.fromkeys(c for c in (env_cid, clean_cid) if c))
    if not cids and _is_leaf_caller_env(env, "", brain_dir=brain_dir):
        raise PermissionError(f"LEAF_CALLER_DENIED:{action}")
    for c in cids:
        if _is_leaf_caller_env(env, c, brain_dir=brain_dir):
            raise PermissionError(f"LEAF_CALLER_DENIED:{action}")
        if _AP_CID_RE.fullmatch(c) and not c.lower().startswith("default_"):
            try:
                eff_h = _resolve_safe_hooks_dir(hooks_dir, create=False)
            except (OSError, ValueError):
                eff_h = None
            from _internal.nk_hook_gate.ap_capsule_state import is_active_capsule_conv, sync_capsule_state_from_pretool
            if sync_capsule_state_from_pretool(c, hooks_dir=eff_h, project_root=repo_root, brain_dir=brain_dir) or is_active_capsule_conv(c, eff_h):
                raise PermissionError(f"CAPSULE_CALLER_DENIED:{action}")
    return env_cid or clean_cid


def issue_ap_capsule_lease_impl(
    repo_root: Path,
    payload: Mapping[str, Any],
    *,
    assert_not_night_fn: Callable[[Optional[Mapping[str, str]]], None],
    hooks_dir: Optional[Path] = None,
    key_path: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    brain_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Emette un lease capsula Autopilot v2.3 firmato HMAC-SHA256 EX-06 (domain=b'nk-ap-capsule-v1:')."""
    parent_cid, p_sha, stage, ttl_sec = _validate_capsule_lease_inputs(payload)
    _assert_not_leaf_or_night(assert_not_night_fn, env, parent_cid, brain_dir, "ap_issue_capsule_lease", repo_root=repo_root, hooks_dir=hooks_dir)
    eff_hooks = _resolve_safe_hooks_dir(hooks_dir, create=True)
    nonce = secrets.token_hex(12)
    lease_path = eff_hooks / f"ap_capsule_{p_sha[:32]}_{nonce}.json"
    if is_reparse_entry(lease_path):
        raise OSError(f"Reparse point vietato su lease capsula: {lease_path}")
    now_ts = time.time()
    exp_ts = now_ts + float(ttl_sec)
    body: Dict[str, Any] = {
        "version": "v1", "parent_cid": parent_cid, "prompt_sha256": p_sha, "stage": stage,
        "lane_id": str(payload.get("lane_id") or "").strip()[:64],
        "run_id": str(payload.get("run_id") or "").strip()[:64],
        "nonce": nonce, "issued_at": now_ts, "expires_at": exp_ts, "ttl_sec": ttl_sec,
    }
    kb = _read_report_key_bytes(_ensure_hmac_key(key_path, repo_root=repo_root))
    body["hmac_sha256"] = hmac.new(kb, _AP_CAPSULE_DOMAIN + canonical_json_bytes(body), hashlib.sha256).hexdigest()
    ok, err = atomic_write_json(lease_path, body, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura lease capsula fallita: {err}")
    return {
        "status": "OK", "action": "ap_issue_capsule_lease", "lease_path": str(lease_path),
        "nonce": nonce, "prompt_sha256": p_sha, "expires_at": exp_ts,
    }


def _resolve_lease_filename(payload: Mapping[str, Any]) -> str:
    raw_lp = str(payload.get("lease_path") or "").strip()
    if raw_lp:
        fname = Path(raw_lp).name
    else:
        p_sha = str(payload.get("prompt_sha256") or "").strip().lower()
        nonce = str(payload.get("nonce") or "").strip().lower()
        if not is_valid_sha256_hex(p_sha) or not re.fullmatch(r"^[0-9a-f]{8,64}$", nonce):
            raise ValueError("lease_path o coppia (prompt_sha256, nonce) obbligatori")
        fname = f"ap_capsule_{p_sha[:32]}_{nonce}.json"
    if not _AP_LEASE_NAME_RE.fullmatch(fname):
        raise ValueError(f"Nome file lease non valido: {fname!r}")
    return fname


def revoke_ap_capsule_lease_impl(
    payload: Mapping[str, Any],
    *,
    assert_not_night_fn: Callable[[Optional[Mapping[str, str]]], None],
    hooks_dir: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    brain_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Rimuove il lease capsula e il marker .bound con retry Win32, preservando il lock timeout se timed_out=True."""
    parent_cid = str(payload.get("parent_cid") or "").strip()
    eff_parent = _assert_not_leaf_or_night(assert_not_night_fn, env, parent_cid, brain_dir, "ap_revoke_capsule_lease", hooks_dir=hooks_dir)
    eff_hooks = _resolve_safe_hooks_dir(hooks_dir, create=False)
    fname = _resolve_lease_filename(payload)
    lease_path, bound_path = eff_hooks / fname, (eff_hooks / fname).with_suffix(".bound")
    if is_reparse_entry(lease_path) or is_reparse_entry(bound_path):
        raise OSError("Reparse point vietato durante revoca lease capsula")
    timed_out = bool(payload.get("timed_out"))
    child_cid = str(payload.get("child_cid") or "").strip()
    is_distinct_child = bool(child_cid and _AP_CID_RE.fullmatch(child_cid) and child_cid != eff_parent and child_cid != parent_cid)
    locked_ok = False
    if timed_out and is_distinct_child:
        from _internal.nk_hook_gate.ap_capsule_state import mark_capsule_timeout_bound

        locked_ok = bool(mark_capsule_timeout_bound(
            child_cid,
            str(payload.get("prompt_sha256") or ""),
            str(payload.get("stage") or "builder"),
            hooks_dir=eff_hooks,
        ))
    if timed_out and (not is_distinct_child or not locked_ok):
        return {
            "status": "OK",
            "action": "ap_revoke_capsule_lease",
            "removed_lease": False,
            "removed_bound": False,
            "timeout_locked": bool(locked_ok),
        }
    rem_lease = win_long_path(lease_path).exists()
    rem_bound = win_long_path(bound_path).exists()
    if rem_lease:
        unlink_with_retry(lease_path, raise_on_error=True)
    if rem_bound:
        unlink_with_retry(bound_path, raise_on_error=True)
    return {
        "status": "OK",
        "action": "ap_revoke_capsule_lease",
        "removed_lease": rem_lease,
        "removed_bound": rem_bound,
        "timeout_locked": timed_out,
    }


def _extract_concrete_model_from_record(rec: Any) -> Optional[str]:
    if not isinstance(rec, dict) or str(rec.get("type") or "").strip().upper() != "PLANNER_RESPONSE":
        return None
    for key in ("model", "modelName"):
        val = str(rec.get(key) or "").strip()
        if val and val.lower() != "auto":
            return val
    return None


def _read_last_concrete_model_from_jsonl(tp_path: Path) -> Optional[str]:
    if not tp_path.is_file() or _has_reparse_chain(tp_path):
        return None
    try:
        lines = win_long_path(tp_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for raw_ln in reversed(lines):
        s = raw_ln.strip()
        if not s.startswith("{"):
            continue
        try:
            rec = json.loads(s)
        except ValueError:
            continue
        if (model := _extract_concrete_model_from_record(rec)) is not None:
            return model
    return None


def _resolve_parent_concrete_model(conv_id: str, hooks_dir: Path, *, brain_dir: Optional[Path] = None) -> Optional[str]:
    """Risolve modello concreto non-'auto': transcript_full parent -> fastguard modelName -> None (mai 'flash')."""
    eff_brain = Path(brain_dir) if brain_dir is not None else resolve_host_brain_dir()
    logs_dir = eff_brain / conv_id / ".system_generated" / "logs"
    for fname in (HOST_TRANSCRIPT_FULL_FILENAME, HOST_TRANSCRIPT_FILENAME):
        if (m := _read_last_concrete_model_from_jsonl(logs_dir / fname)) is not None:
            return m
    fg_path = hooks_dir / f"fastguard_{conv_id}.json"
    if fg_path.is_file() and not _has_reparse_chain(fg_path):
        try:
            fg = json.loads(win_long_path(fg_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
            if isinstance(fg, dict):
                return next((v for k in ("modelName", "model_name") if (v := str(fg.get(k) or "").strip()) and v.lower() != "auto"), None)
        except (OSError, UnicodeDecodeError, ValueError):
            return None
    return None


def _deny_rotate(code: str, reason: str) -> Dict[str, Any]:
    return {"status": "DENIED", "passed": False, "reason_code": code, "reason": reason}


def _load_rotate_window_handoff(handoff_json_path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    hp = Path(handoff_json_path)
    if _has_reparse_chain(hp) or not hp.is_file():
        return None, _deny_rotate("HANDOFF_JSON_INVALID", "Handoff JSON missing or reparse point")
    try:
        doc = json.loads(win_long_path(hp).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return None, _deny_rotate("HANDOFF_JSON_INVALID", str(exc)[:160])
    if not isinstance(doc, dict):
        return None, _deny_rotate("HANDOFF_JSON_INVALID", "Handoff JSON must be an object")
    wh = doc.get("window_handoff") if isinstance(doc.get("window_handoff"), dict) else doc
    if str(wh.get("recommended_action") or "").strip().upper() != "ROTATE_WINDOW":
        return None, _deny_rotate("HANDOFF_NOT_ROTATE_WINDOW", "recommended_action must be ROTATE_WINDOW")
    rem = wh.get("remaining_plan_ids")
    if not isinstance(rem, list) or not rem or not all(isinstance(x, str) and x.strip() for x in rem):
        return None, _deny_rotate("HANDOFF_EMPTY_REMAINING", "remaining_plan_ids must be a non-empty list")
    return wh, None


def _build_rotate_conv_body(
    wh: Mapping[str, Any],
    model: str,
    project_id: str,
    environment_id: str,
    env: Optional[Mapping[str, str]],
    read_creds_fn: Callable[[Optional[Mapping[str, str]]], Tuple[str, str, str]],
) -> Tuple[Dict[str, Any], List[str]]:
    rem_plans = [str(x).strip() for x in wh["remaining_plan_ids"]]
    nxt_args = wh.get("next_window_args") if isinstance(wh.get("next_window_args"), dict) else {}
    prompt_txt = str(wh.get("next_window_prompt") or "").strip()
    if not prompt_txt:
        prompt_txt = f"Continua Autopilot v2.3 da finestra pulita per plan_ids={rem_plans} args={json.dumps(nxt_args, ensure_ascii=True)}."
    _, _, env_proj_id = read_creds_fn(env)
    eff_proj, eff_env_id = str(project_id or env_proj_id or "").strip(), str(environment_id or "").strip()
    body: Dict[str, Any] = {
        "title": f"Autopilot v2.3 {rem_plans[0]}",
        "model": model,
        "tags": ["autopilot_v23", "window_rotation"],
        "prompt": [{"text": prompt_txt}],
    }
    if eff_proj:
        body["projectId"] = eff_proj
    if eff_env_id:
        body["environmentId"] = eff_env_id
    return body, rem_plans


def _extract_created_conv_info(resp: Mapping[str, Any], ls_err_cls: type[Exception]) -> Tuple[str, str]:
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    new_cid = str(conv.get("id") or conv.get("conversationId") or "").strip() if isinstance(conv, dict) else ""
    if not new_cid:
        raise ls_err_cls("PAUSED_LS_UNREACHABLE: empty conversation id from CreateConversation")
    st_blk = conv.get("state") if isinstance(conv, dict) and isinstance(conv.get("state"), dict) else {}
    init_state = str(st_blk.get("runState") or (conv.get("runState") if isinstance(conv, dict) else "") or "").strip().upper()
    return new_cid, init_state


def rotate_autopilot_window_impl(
    repo_root: Path,
    conv_id: str,
    handoff_json_path: Path,
    *,
    assert_not_night_fn: Callable[[Optional[Mapping[str, str]]], None],
    read_creds_fn: Callable[[Optional[Mapping[str, str]]], Tuple[str, str, str]],
    ls_post_fn: Callable[..., Dict[str, Any]],
    ls_err_cls: type[Exception],
    env: Optional[Mapping[str, str]] = None,
    hooks_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    project_id: str = "",
    environment_id: str = "",
) -> Dict[str, Any]:
    """Option A Bridge TCB (ADR-0007.4): ruota la finestra solo da orchestratore top-level con modello concreto."""
    assert_not_night_fn(env)
    eff_env = os.environ if env is None else env
    env_cid = str(eff_env.get("NK_CONVERSATION_ID") or eff_env.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    clean_cid = str(conv_id or "").strip()
    if env_cid and clean_cid and env_cid != clean_cid:
        return _deny_rotate("ROTATE_WINDOW_CID_MISMATCH", "Conversation id mismatch with environment")
    if not _AP_CID_RE.fullmatch(clean_cid) or clean_cid.lower().startswith("default_"):
        return _deny_rotate("ROTATE_WINDOW_INVALID_CID", "Valid top-level conversation id required")
    if _is_leaf_caller_env(env, clean_cid, brain_dir=brain_dir):
        return _deny_rotate("ROTATE_WINDOW_LEAF_DENIED", "Leaf subagents cannot rotate Autopilot windows")
    eff_hooks = _resolve_safe_hooks_dir(hooks_dir, create=False)
    from _internal.nk_hook_gate.ap_capsule_state import is_active_capsule_conv, sync_capsule_state_from_pretool

    sync_active = sync_capsule_state_from_pretool(clean_cid, hooks_dir=eff_hooks, project_root=repo_root, brain_dir=brain_dir)
    if sync_active or is_active_capsule_conv(clean_cid, eff_hooks):
        return _deny_rotate("ROTATE_WINDOW_CAPSULE_DENIED", "Active Autopilot capsule cannot rotate windows")
    wh, h_err = _load_rotate_window_handoff(handoff_json_path)
    if h_err is not None or wh is None:
        return h_err or _deny_rotate("HANDOFF_JSON_INVALID", "Invalid handoff payload")
    model = _resolve_parent_concrete_model(clean_cid, eff_hooks, brain_dir=brain_dir)
    if not model:
        return _deny_rotate("MODEL_INHERIT_UNRESOLVED", "Concrete non-auto parent model unresolved; refusing fallback to flash.")
    body, rem_plans = _build_rotate_conv_body(wh, model, project_id, environment_id, env, read_creds_fn)
    new_cid, init_state = _extract_created_conv_info(ls_post_fn("CreateConversation", body, env=env), ls_err_cls)
    return {
        "status": "OK", "passed": True, "action": "ap_rotate_window", "parent_cid": clean_cid,
        "new_conv_id": new_cid, "model": model, "remaining_plan_ids": rem_plans, "initial_run_state": init_state,
    }
