# -*- coding: utf-8 -*-
"""Stato lazy capsula Autopilot v2.3 HMAC EX-06 per PreToolUse write-only (pure stdlib -I -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.host_adapter import HOST_TRANSCRIPT_FILENAME, HOST_TRANSCRIPT_FULL_FILENAME, resolve_host_brain_dir
from _internal.nk_common.io import atomic_write_json, canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook, win_long_path
from _internal.nk_common.oracle_lock import resolve_queue_hmac_key_path
from _internal.nk_common.paths import get_hooks_temp_dir_common, iter_hooks_temp_dir_candidates
from _internal.nk_hook_gate import _is_safe_conv_id

__all__ = ["is_active_capsule_conv", "sync_capsule_state_from_pretool"]

_AP_WORKFLOW_SUFFIX = "\n\nWhen you are done, call the finish tool with your result."
_AP_CAPSULE_DOMAIN = b"nk-ap-capsule-v1:"
_AP_CAPSULE_MAX_TTL_SEC = 3600.0
_AP_FUTURE_SKEW_SEC = 30.0
_WRAPPER_TAG_RE = re.compile(
    r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE|SYSTEM_MESSAGE|CONTEXT_SUMMARY)\b[^>]*>(.*?)</\1>",
    flags=re.DOTALL | re.IGNORECASE,
)


def _has_reparse_chain(path: Path) -> bool:
    return is_reparse_entry(path) or any(is_reparse_entry(anc) for anc in path.parents)


def _is_valid_capsule_cid(conv_id: Any) -> bool:
    return isinstance(conv_id, str) and _is_safe_conv_id(conv_id) and not conv_id.lower().startswith("default_")


def _strip_single_ap_workflow_suffix(prompt: str) -> str:
    """Rimuove esattamente una sola occorrenza finale del suffisso run_workflow."""
    return prompt[: -len(_AP_WORKFLOW_SUFFIX)] if prompt.endswith(_AP_WORKFLOW_SUFFIX) else prompt


def _strip_user_xml_wrapper(raw_text: str) -> str:
    cleaned = _WRAPPER_TAG_RE.sub("", str(raw_text or "")).strip()
    low = cleaned.lower()
    if low.count("<user_request>") == 1 and low.count("</user_request>") == 1:
        if m_req := re.fullmatch(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", cleaned, flags=re.DOTALL | re.IGNORECASE):
            return m_req.group(1).strip()
    return cleaned


def _extract_user_raw_text(rec: Dict[str, Any]) -> str:
    is_u = (
        str(rec.get("type") or "").strip().upper() == "USER_INPUT"
        or str(rec.get("source") or "").strip().upper() in ("USER", "USER_EXPLICIT")
        or str(rec.get("role") or "").strip().lower() == "user"
    )
    if not is_u:
        return ""
    raw_c = rec.get("content") if rec.get("content") is not None else rec.get("text")
    if isinstance(raw_c, str):
        return raw_c if raw_c.strip() else ""
    if isinstance(raw_c, list):
        parts = [it if isinstance(it, str) else (it.get("text") or it.get("content") or "" if isinstance(it, dict) else "") for it in raw_c]
        joined = "\n".join(p for p in parts if isinstance(p, str) and p.strip())
        return joined if joined.strip() else ""
    return ""


def _extract_concrete_model(rec: Dict[str, Any]) -> str:
    if str(rec.get("type") or "").strip().upper() != "PLANNER_RESPONSE":
        return ""
    for key in ("model", "modelName"):
        val = str(rec.get(key) or "").strip()
        if val and val.lower() != "auto":
            return val
    return ""


def _locate_transcript_path(conv_id: str, brain_dir: Optional[Path] = None) -> Optional[Path]:
    eff_brain = Path(brain_dir) if brain_dir is not None else resolve_host_brain_dir()
    logs_dir = eff_brain / conv_id / ".system_generated" / "logs"
    for fname in (HOST_TRANSCRIPT_FULL_FILENAME, HOST_TRANSCRIPT_FILENAME):
        cand = logs_dir / fname
        if cand.is_file() and not _has_reparse_chain(cand):
            return cand
    return None


def _read_transcript_capsule_info(conv_id: str, brain_dir: Optional[Path] = None) -> Tuple[bool, int, str, str]:
    """Legge (exists, user_input_count, last_prompt, last_concrete_model) dal transcript."""
    tp = _locate_transcript_path(conv_id, brain_dir=brain_dir)
    if tp is None:
        return False, 0, "", ""
    u_count, last_prompt, last_model = 0, "", ""
    try:
        raw_lines = win_long_path(tp).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return True, 2, "", ""
    for raw_ln in raw_lines:
        s = raw_ln.strip()
        if not s.startswith("{"):
            continue
        try:
            rec = json.loads(s)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if raw_u := _extract_user_raw_text(rec):
            u_count += 1
            last_prompt = _strip_user_xml_wrapper(raw_u)
        if m_val := _extract_concrete_model(rec):
            last_model = m_val
    return True, u_count, last_prompt, last_model


def _load_fastguard_dict(fg_path: Path) -> Dict[str, Any]:
    if not fg_path.exists():
        return {}
    if _has_reparse_chain(fg_path) or not fg_path.is_file():
        return {}
    try:
        obj = json.loads(win_long_path(fg_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        return obj if isinstance(obj, dict) else {}
    except (OSError, UnicodeDecodeError, ValueError):
        return {}


def _persist_fastguard_dict(fg_path: Path, state: Dict[str, Any]) -> bool:
    if _has_reparse_chain(fg_path.parent) or is_reparse_entry(fg_path):
        return False
    ok, _err = atomic_write_json(fg_path, state, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    return ok


def _parse_finite_float(val: Any) -> Optional[float]:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    return fval if math.isfinite(fval) else None


def _validate_lease_timestamps(body: Dict[str, Any], now_ts: float) -> bool:
    iat = _parse_finite_float(body.get("issued_at"))
    exp = _parse_finite_float(body.get("expires_at"))
    ttl = _parse_finite_float(body.get("ttl_sec"))
    if iat is None or exp is None or ttl is None:
        return False
    if ttl <= 0 or ttl > _AP_CAPSULE_MAX_TTL_SEC:
        return False
    if iat > now_ts + _AP_FUTURE_SKEW_SEC or now_ts > exp:
        return False
    return (now_ts - iat) <= ttl


def _verify_capsule_lease_file(
    lease_path: Path, conv_id: str, expected_sha: str, key_bytes: bytes, now_ts: float,
) -> Optional[Dict[str, Any]]:
    if _has_reparse_chain(lease_path) or not lease_path.is_file():
        return None
    try:
        doc = json.loads(win_long_path(lease_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    sig = str(doc.get("hmac_sha256") or "").strip().lower()
    if not is_valid_sha256_hex(sig):
        return None
    body = {k: v for k, v in doc.items() if k != "hmac_sha256"}
    if str(body.get("version") or "") != "v1":
        return None
    parent_cid = str(body.get("parent_cid") or "").strip()
    if not _is_valid_capsule_cid(parent_cid) or parent_cid == conv_id:
        return None
    if not hmac.compare_digest(str(body.get("prompt_sha256") or "").strip().lower(), expected_sha):
        return None
    if not _validate_lease_timestamps(body, now_ts):
        return None
    expected_sig = hmac.new(key_bytes, _AP_CAPSULE_DOMAIN + canonical_json_bytes(body), hashlib.sha256).hexdigest()
    return body if hmac.compare_digest(expected_sig, sig) else None


def _claim_capsule_bound_marker(lease_path: Path, conv_id: str) -> bool:
    bound_path = lease_path.with_suffix(".bound")
    if is_reparse_entry(bound_path):
        return False
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(win_long_path(bound_path)), flags, 0o600)
    except FileExistsError:
        try:
            existing = json.loads(win_long_path(bound_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
            return isinstance(existing, dict) and str(existing.get("conv_id") or "") == conv_id
        except (OSError, UnicodeDecodeError, ValueError):
            return False
    except OSError:
        return False
    payload = json.dumps({"conv_id": conv_id, "bound_at": time.time()}, ensure_ascii=True).encode("utf-8")
    try:
        os.write(fd, payload)
        os.fsync(fd)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def _iter_capsule_lease_candidates(capsule_sha: str, hooks_dir: Path) -> List[Path]:
    prefix = f"ap_capsule_{capsule_sha[:32]}_"
    dirs: List[Path] = [hooks_dir]
    for cand_dir in iter_hooks_temp_dir_candidates(hooks_dir):
        if cand_dir not in dirs:
            dirs.append(cand_dir)
    found: List[Path] = []
    for d in dirs:
        if not d.is_dir() or _has_reparse_chain(d):
            continue
        try:
            for entry in sorted(d.iterdir(), key=lambda p: p.name):
                if entry.name.startswith(prefix) and entry.name.endswith(".json") and not is_reparse_entry(entry):
                    found.append(entry)
        except OSError:
            continue
    return found


def _read_ex06_queue_key_bytes(project_root: Optional[Path], key_path: Optional[Path]) -> Optional[bytes]:
    try:
        resolved = resolve_queue_hmac_key_path(key_path, repo_root=project_root)
        return _read_report_key_bytes(resolved)
    except (OSError, ValueError, RuntimeError):
        return None


def _try_bind_matching_lease(
    conv_id: str,
    last_prompt: str,
    hooks_dir: Path,
    *,
    project_root: Optional[Path] = None,
    key_path: Optional[Path] = None,
) -> Optional[Tuple[str, str]]:
    capsule_sha = hashlib.sha256(_strip_single_ap_workflow_suffix(last_prompt).encode("utf-8")).hexdigest()
    cands = _iter_capsule_lease_candidates(capsule_sha, hooks_dir)
    if not cands:
        return None
    key_bytes = _read_ex06_queue_key_bytes(project_root, key_path)
    if not key_bytes:
        return None
    now_ts = time.time()
    for lease_p in cands:
        verified = _verify_capsule_lease_file(lease_p, conv_id, capsule_sha, key_bytes, now_ts)
        if verified is not None and _claim_capsule_bound_marker(lease_p, conv_id):
            return capsule_sha, str(verified.get("stage") or "builder")
    return None


def _resolve_hooks_dir_safe(hooks_dir: Optional[Path]) -> Optional[Path]:
    try:
        eff = Path(hooks_dir) if hooks_dir is not None else get_hooks_temp_dir_common(create=False)
        return None if _has_reparse_chain(eff) else eff
    except (OSError, ValueError):
        return None


def is_active_capsule_conv(conv_id: str, hooks_dir: Optional[Path] = None) -> bool:
    """True se conv_id ha uno stato fastguard attivo e verificato come capsula Autopilot v2.3."""
    if not _is_valid_capsule_cid(conv_id):
        return False
    eff_hooks = _resolve_hooks_dir_safe(hooks_dir)
    if eff_hooks is None:
        return False
    data = _load_fastguard_dict(eff_hooks / f"fastguard_{conv_id}.json")
    return str(data.get("is_autopilot_capsule") or "") == "1" and is_valid_sha256_hex(str(data.get("verified_capsule_prompt_sha") or ""))


def _apply_active_capsule_check(
    state: Dict[str, Any], tp_exists: bool, u_count: int, last_prompt: str,
) -> Tuple[bool, bool]:
    """Verifica revoca automatica su USER_INPUT > 1 o mismatch prompt; restituisce (is_active, dirty)."""
    if not tp_exists:
        return True, False
    cur_sha = hashlib.sha256(_strip_single_ap_workflow_suffix(last_prompt).encode("utf-8")).hexdigest() if last_prompt else ""
    bound_sha = str(state.get("verified_capsule_prompt_sha") or "").lower()
    if u_count > 1 or (cur_sha and not hmac.compare_digest(cur_sha, bound_sha)):
        state["is_autopilot_capsule"] = ""
        state["verified_capsule_prompt_sha"] = ""
        state["capsule_stage"] = ""
        return False, True
    return True, False


def sync_capsule_state_from_pretool(
    conv_id: str,
    hooks_dir: Optional[Path] = None,
    *,
    project_root: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    key_path: Optional[Path] = None,
) -> bool:
    """Sincronizza lazy lease capsula EX-06 e modelName in fastguard_<cid>.json da PreToolUse write-only."""
    if not _is_valid_capsule_cid(conv_id):
        return False
    eff_hooks = _resolve_hooks_dir_safe(hooks_dir)
    if eff_hooks is None:
        return False
    fg_path = eff_hooks / f"fastguard_{conv_id}.json"
    if is_reparse_entry(fg_path):
        return False
    state = _load_fastguard_dict(fg_path)
    tp_exists, u_count, last_prompt, last_model = _read_transcript_capsule_info(conv_id, brain_dir=brain_dir)
    dirty = False
    if last_model and state.get("modelName") != last_model:
        state["modelName"] = last_model
        dirty = True
    is_marked = str(state.get("is_autopilot_capsule") or "") == "1" and is_valid_sha256_hex(str(state.get("verified_capsule_prompt_sha") or ""))
    if is_marked:
        active, revoked = _apply_active_capsule_check(state, tp_exists, u_count, last_prompt)
        dirty = dirty or revoked
    elif tp_exists and u_count <= 1 and last_prompt:
        bound = _try_bind_matching_lease(conv_id, last_prompt, eff_hooks, project_root=project_root, key_path=key_path)
        active = bound is not None
        if bound is not None:
            state["verified_capsule_prompt_sha"] = bound[0]
            state["is_autopilot_capsule"] = "1"
            state["capsule_stage"] = bound[1]
            dirty = True
    else:
        active = False
    if dirty:
        _persist_fastguard_dict(fg_path, state)
    return active
