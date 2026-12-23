# -*- coding: utf-8 -*-
"""Stato lazy capsula Autopilot v2.3 HMAC EX-06 per PreToolUse write-only (pure stdlib -I -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.host_adapter import (
    HOST_COMPACTION_PREFIXES,
    HOST_TRANSCRIPT_FILENAME,
    HOST_TRANSCRIPT_FULL_FILENAME,
    resolve_host_brain_dir,
)
from _internal.nk_common.io import (
    _RETRY_WINERRORS,
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.oracle_lock import resolve_queue_hmac_key_path
from _internal.nk_common.paths import get_hooks_temp_dir_common, iter_hooks_temp_dir_candidates
from _internal.nk_common.transcript_guards import (
    extract_actual_tokens_from_record,
    is_logical_step_record,
    is_verified_compaction,
)
from _internal.nk_hook_gate import _is_safe_conv_id

__all__ = ["is_active_capsule_conv", "mark_capsule_timeout_bound", "sync_capsule_state_from_pretool"]

_AP_WORKFLOW_SUFFIX = "\n\nWhen you are done, call the finish tool with your result."
_AP_CAPSULE_DOMAIN = b"nk-ap-capsule-v1:"
_AP_CAPSULE_MAX_TTL_SEC = 3600.0
_AP_FUTURE_SKEW_SEC = 30.0
_WRAPPER_TAG_RE = re.compile(
    r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE|SYSTEM_MESSAGE)\b[^>]*>(.*?)</\1>",
    flags=re.DOTALL | re.IGNORECASE,
)


def _has_reparse_chain(path: Path) -> bool:
    return is_reparse_entry(path) or any(is_reparse_entry(anc) for anc in path.parents)


def _is_valid_capsule_cid(conv_id: Any) -> bool:
    return isinstance(conv_id, str) and _is_safe_conv_id(conv_id) and not conv_id.lower().startswith("default_")


def _strip_single_ap_workflow_suffix(prompt: str) -> str:
    """Rimuove esattamente una sola occorrenza finale del suffisso run_workflow."""
    return prompt[: -len(_AP_WORKFLOW_SUFFIX)] if prompt.endswith(_AP_WORKFLOW_SUFFIX) else prompt


def _hash_capsule_prompt(prompt: str) -> str:
    """Calcola SHA-256 canonico del prompt capsula dopo strip suffisso e whitespace."""
    return hashlib.sha256(_strip_single_ap_workflow_suffix(prompt).strip().encode("utf-8")).hexdigest()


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


def _is_retryable_winerr(exc: OSError) -> bool:
    winerr = getattr(exc, "winerror", None)
    return winerr in _RETRY_WINERRORS or (winerr is None and isinstance(exc, PermissionError))


def _read_text_with_retry(path: Path, *, encoding: str = "utf-8", errors: str = "replace") -> Tuple[Optional[str], bool]:
    lp = win_long_path(path)
    for attempt in range(4):
        try:
            return lp.read_text(encoding=encoding, errors=errors), False
        except OSError as exc:
            if not _is_retryable_winerr(exc) or attempt >= 3:
                return None, True
            time.sleep(0.01 * (attempt + 1))
    return None, True


@contextmanager
def _capsule_mutex(hooks_dir: Path, scope: str) -> Iterator[bool]:
    key = repo_path_hash12(hooks_dir / scope)
    mtx = FailClosedNamedMutex(f"Local\\NK_APCap_{key}", wait_ms=5000)
    acquired = False
    try:
        mtx.acquire()
        acquired = True
    except (TimeoutError, OSError):
        acquired = False
    try:
        yield acquired
    finally:
        if acquired:
            try:
                mtx.release()
            except OSError:
                pass


def _locate_transcript_path(conv_id: str, brain_dir: Optional[Path] = None) -> Optional[Path]:
    eff_brain = Path(brain_dir) if brain_dir is not None else resolve_host_brain_dir()
    logs_dir = eff_brain / conv_id / ".system_generated" / "logs"
    for fname in (HOST_TRANSCRIPT_FULL_FILENAME, HOST_TRANSCRIPT_FILENAME):
        cand = logs_dir / fname
        if cand.is_file() and not _has_reparse_chain(cand):
            return cand
    return None


def _parse_transcript_lines(raw_text: str) -> Tuple[int, str, str, int, int, int]:
    u_count, last_prompt, last_model = 0, "", ""
    steps, last_tokens, compaction_epoch = 0, 0, 0
    for raw_ln in raw_text.splitlines():
        s = raw_ln.strip()
        if not s.startswith("{"):
            continue
        try:
            rec = json.loads(s)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if is_verified_compaction(rec):
            compaction_epoch += 1
            steps = 0
            last_tokens = 0
            continue
        raw_u = _extract_user_raw_text(rec)
        if raw_u and raw_u.lstrip().startswith(HOST_COMPACTION_PREFIXES):
            continue
        if is_logical_step_record(rec):
            steps += 1
        tok_val = extract_actual_tokens_from_record(rec)
        if tok_val is not None and tok_val > 0:
            last_tokens = tok_val
        if raw_u:
            stripped = _strip_user_xml_wrapper(raw_u)
            if stripped and not stripped.lstrip().startswith(HOST_COMPACTION_PREFIXES):
                u_count += 1
                last_prompt = stripped
        if m_val := _extract_concrete_model(rec):
            last_model = m_val
    return u_count, last_prompt, last_model, steps, last_tokens, compaction_epoch


def _read_transcript_capsule_info(conv_id: str, brain_dir: Optional[Path] = None) -> Tuple[bool, bool, int, str, str, int, int, int]:
    """Legge (exists, read_error, user_count, last_prompt, last_model, steps, last_tokens, compaction_epoch)."""
    tp = _locate_transcript_path(conv_id, brain_dir=brain_dir)
    if tp is None:
        return False, False, 0, "", "", 0, 0, 0
    raw_text, read_err = _read_text_with_retry(tp, encoding="utf-8", errors="replace")
    if read_err or raw_text is None:
        return True, True, 0, "", "", 0, 0, 0
    u_count, last_prompt, last_model, steps, last_tokens, compaction_epoch = _parse_transcript_lines(raw_text)
    return True, False, u_count, last_prompt, last_model, steps, last_tokens, compaction_epoch


def _load_fastguard_dict(fg_path: Path) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Carica fastguard_<cid>.json restituendo (state_or_None, read_error)."""
    if not fg_path.exists():
        return {}, False
    if _has_reparse_chain(fg_path) or not fg_path.is_file():
        return None, True
    raw_text, read_err = _read_text_with_retry(fg_path, encoding="utf-8-sig", errors="strict")
    if read_err or raw_text is None:
        return None, True
    try:
        obj = json.loads(raw_text, object_pairs_hook=no_dup_pairs_hook)
        return (obj, False) if isinstance(obj, dict) else (None, True)
    except (UnicodeDecodeError, ValueError):
        return None, True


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
    raw_text, read_err = _read_text_with_retry(lease_path, encoding="utf-8-sig", errors="strict")
    if read_err or raw_text is None:
        return None
    try:
        doc = json.loads(raw_text, object_pairs_hook=no_dup_pairs_hook)
    except (UnicodeDecodeError, ValueError):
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
    with _capsule_mutex(lease_path.parent, f"bound_{lease_path.name}") as locked:
        if not locked:
            return False
        if bound_path.exists():
            raw_text, read_err = _read_text_with_retry(bound_path, encoding="utf-8-sig", errors="strict")
            if read_err or raw_text is None:
                return False
            try:
                existing = json.loads(raw_text, object_pairs_hook=no_dup_pairs_hook)
                return isinstance(existing, dict) and str(existing.get("conv_id") or "") == conv_id
            except (UnicodeDecodeError, ValueError):
                return False
        ok, _err = atomic_write_json(
            bound_path,
            {"conv_id": conv_id, "bound_at": time.time()},
            sort_keys=True,
            ensure_parent=True,
            fsync_data=True,
            reparse_check=is_reparse_entry,
        )
        return ok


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
    capsule_sha = _hash_capsule_prompt(last_prompt)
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


def _has_any_capsule_lease_file(hooks_dir: Path) -> bool:
    dirs: List[Path] = [hooks_dir]
    for cand_dir in iter_hooks_temp_dir_candidates(hooks_dir):
        if cand_dir not in dirs:
            dirs.append(cand_dir)
    for d in dirs:
        if not d.is_dir():
            continue
        if _has_reparse_chain(d):
            return True
        try:
            if any(e.name.startswith("ap_capsule_") and e.name.endswith(".json") for e in d.iterdir()):
                return True
        except OSError:
            return True
    return False


def _safe_nonneg_int(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    if isinstance(val, int):
        return val if val >= 0 else 0
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return 0


def is_active_capsule_conv(conv_id: str, hooks_dir: Optional[Path] = None) -> bool:
    """True se conv_id ha uno stato fastguard attivo e verificato come capsula Autopilot v2.3 (fail-closed su reparse/corrotto)."""
    if not _is_valid_capsule_cid(conv_id):
        return False
    eff_hooks = _resolve_hooks_dir_safe(hooks_dir)
    if eff_hooks is None:
        return False
    fg_path = eff_hooks / f"fastguard_{conv_id}.json"
    if is_reparse_entry(fg_path):
        return True
    data, read_err = _load_fastguard_dict(fg_path)
    if read_err or data is None:
        return _has_any_capsule_lease_file(eff_hooks) or fg_path.exists()
    return str(data.get("is_autopilot_capsule") or "") == "1" and is_valid_sha256_hex(str(data.get("verified_capsule_prompt_sha") or ""))


def mark_capsule_timeout_bound(
    conv_id: str,
    prompt_sha: str,
    stage: str = "builder",
    hooks_dir: Optional[Path] = None,
) -> bool:
    """Mantiene bloccata come capsula leaf una conversazione figlia andata in timeout."""
    if not _is_valid_capsule_cid(conv_id) or not is_valid_sha256_hex(prompt_sha.strip().lower()):
        return False
    eff_hooks = _resolve_hooks_dir_safe(hooks_dir)
    if eff_hooks is None:
        return False
    fg_path = eff_hooks / f"fastguard_{conv_id}.json"
    if is_reparse_entry(fg_path):
        return False
    with _capsule_mutex(eff_hooks, f"fg_{conv_id}") as locked:
        if not locked:
            return False
        state, read_err = _load_fastguard_dict(fg_path)
        if read_err or state is None:
            return False
        state["is_autopilot_capsule"] = "1"
        state["verified_capsule_prompt_sha"] = prompt_sha.strip().lower()
        state["capsule_stage"] = str(stage or "builder").strip().lower()
        state["capsule_timeout_locked"] = True
        return _persist_fastguard_dict(fg_path, state)


def _apply_active_capsule_check(
    state: Dict[str, Any], tp_exists: bool, read_error: bool, u_count: int, last_prompt: str,
) -> Tuple[bool, bool]:
    """Verifica revoca automatica su USER_INPUT > 1 o mismatch prompt preservando stato su errori I/O."""
    if read_error or not tp_exists:
        return True, False
    if state.get("capsule_timeout_locked"):
        return True, False
    cur_sha = _hash_capsule_prompt(last_prompt) if last_prompt else ""
    bound_sha = str(state.get("verified_capsule_prompt_sha") or "").lower()
    if u_count > 1 or (cur_sha and not hmac.compare_digest(cur_sha, bound_sha)):
        state["is_autopilot_capsule"] = ""
        state["verified_capsule_prompt_sha"] = ""
        state["capsule_stage"] = ""
        return False, True
    return True, False


def _sync_telemetry_fields(
    state: Dict[str, Any], last_model: str, steps: int, last_tokens: int, compaction_epoch: int,
) -> bool:
    dirty = False
    if last_model and state.get("modelName") != last_model:
        state["modelName"] = last_model
        dirty = True
    raw_ep = state.get("compaction_epoch")
    stored_ep_valid = isinstance(raw_ep, int) and not isinstance(raw_ep, bool) and raw_ep >= 0
    stored_ep = raw_ep if stored_ep_valid else _safe_nonneg_int(raw_ep)
    ep_advanced = compaction_epoch > stored_ep
    if ep_advanced:
        state["compaction_epoch"] = compaction_epoch
        state["steps"] = steps
        state["last_actual_tokens"] = last_tokens
        return True
    if steps > 0 and state.get("steps") != steps:
        state["steps"] = steps
        dirty = True
    if last_tokens > 0 and state.get("last_actual_tokens") != last_tokens:
        state["last_actual_tokens"] = last_tokens
        dirty = True
    if (steps > 0 or last_tokens > 0) and not stored_ep_valid:
        state["compaction_epoch"] = max(stored_ep, compaction_epoch)
        dirty = True
    return dirty


def sync_capsule_state_from_pretool(
    conv_id: str,
    hooks_dir: Optional[Path] = None,
    *,
    project_root: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    key_path: Optional[Path] = None,
) -> bool:
    """Sincronizza lazy lease capsula EX-06, modelName e telemetria Z1/Z2/Z3 in fastguard_<cid>.json."""
    if not _is_valid_capsule_cid(conv_id):
        return False
    eff_hooks = _resolve_hooks_dir_safe(hooks_dir)
    if eff_hooks is None:
        return False
    fg_path = eff_hooks / f"fastguard_{conv_id}.json"
    if is_reparse_entry(fg_path):
        return True
    with _capsule_mutex(eff_hooks, f"fg_{conv_id}") as locked:
        if not locked:
            return is_active_capsule_conv(conv_id, eff_hooks) or _has_any_capsule_lease_file(eff_hooks)
        state, fg_err = _load_fastguard_dict(fg_path)
        if fg_err or state is None:
            return True
        tp_exists, tp_err, u_count, last_prompt, last_model, steps, last_tokens, compaction_epoch = _read_transcript_capsule_info(conv_id, brain_dir=brain_dir)
        dirty = _sync_telemetry_fields(state, last_model, steps, last_tokens, compaction_epoch) if not tp_err else False
        is_marked = str(state.get("is_autopilot_capsule") or "") == "1" and is_valid_sha256_hex(str(state.get("verified_capsule_prompt_sha") or ""))
        if is_marked:
            active, revoked = _apply_active_capsule_check(state, tp_exists, tp_err, u_count, last_prompt)
            dirty = dirty or revoked
        elif tp_exists and not tp_err and u_count <= 1 and last_prompt:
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
