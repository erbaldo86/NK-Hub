"""Lettura ancore sessione, soglie ACS, spawn Z2 background e controllo mutex/WAL (pure stdlib)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES
from _internal.nk_common.nvme_storage_guards import has_scoped_active_wal
from _internal.nk_hook_gate.pre_invocation_state import (
    _ACS_PARSED_JSON_CACHE, _DEFAULT_EPOCH_BASELINE_TOKENS, _DEFAULT_FALLBACK_STEPS,
    _ERROR_ACCESS_DENIED, _SCRIPT_DIR, _SUBPROCESS_DETACHED, _SYNCHRONIZE,
    _VEL_CUR, _VEL_DELTA, _VEL_STEPS, _WAL_ACTIVE_AGE_SEC, _WORKSPACE_ROOT,
    _Z1_STEPS, _Z1_TOKENS, _Z2_COOLDOWN_SEC, _Z2_STEPS, _Z2_TOKENS, _Z3_STEPS, _Z3_TOKENS,
    _fg_attr, _get_k32, _is_safe_file, _is_valid_conv_id, _safe_int_val, _stat_safe_file, _warn_stderr,
)

_PLACEHOLDER_MILESTONES = PLACEHOLDER_MILESTONES
_THRESHOLD_PROD_RELS = (("nk_genome", "configs", "saturation_thresholds.json"),)
_THRESHOLD_STG_RELS = (
    (".staging", "nk_genome", "configs", "saturation_thresholds.json"),
    ("nk_genome", "configs", "saturation_thresholds.json"),
)
_THRESHOLD_REL_MAP = {False: _THRESHOLD_PROD_RELS, True: _THRESHOLD_STG_RELS}


def _load_parsed_thresholds_doc(search_roots: List[str], *, allow_staging_overlay: bool = False) -> Optional[Dict[str, Any]]:
    """Carica e memorizza in cache il documento JSON completo di saturation_thresholds.json."""
    rel_candidates = _THRESHOLD_REL_MAP[bool(allow_staging_overlay)]
    for root in search_roots:
        for rel_parts in rel_candidates:
            cand = os.path.join(root, *rel_parts)
            st_meta = _stat_safe_file(cand)
            if st_meta is None:
                continue
            cached_entry = _ACS_PARSED_JSON_CACHE.get(cand)
            if cached_entry is not None and cached_entry[0] == st_meta[0] and cached_entry[1] == st_meta[1]:
                return cached_entry[2]
            try:
                with open(cand, "r", encoding="utf-8") as fh:
                    parsed = json.load(fh)
                if isinstance(parsed, dict) and (
                    isinstance(parsed.get("autonomous_context_shield"), dict)
                    or isinstance(parsed.get("profiles"), dict)
                ):
                    _ACS_PARSED_JSON_CACHE[cand] = (st_meta[0], st_meta[1], parsed)
                    return parsed
            except Exception:
                continue
    return None


def _merge_profile_acs(parsed: Dict[str, Any], active_profile: str) -> Optional[Dict[str, Any]]:
    """Fonde autonomous_context_shield top-level con l'eventuale blocco del profilo attivo (via profile_aliases)."""
    top_acs = parsed.get("autonomous_context_shield")
    profiles = parsed.get("profiles")
    aliases = parsed.get("profile_aliases")
    eff_prof = str(aliases.get(active_profile, active_profile)).strip().lower() if isinstance(aliases, dict) else active_profile
    prof_entry = (profiles.get(active_profile) or profiles.get(eff_prof)) if isinstance(profiles, dict) else None
    prof_acs = prof_entry.get("autonomous_context_shield") if isinstance(prof_entry, dict) else None
    if not isinstance(top_acs, dict) and not isinstance(prof_acs, dict):
        return None
    merged: Dict[str, Any] = dict(top_acs) if isinstance(top_acs, dict) else {}
    if isinstance(prof_acs, dict):
        if "fallback_steps" not in prof_acs:
            merged.pop("fallback_steps", None)
        merged.update(prof_acs)
    return merged


def _load_acs_thresholds(roots: List[str], profile: Optional[str] = None, *, allow_staging_overlay: bool = False) -> Dict[str, Any]:
    """Carica le soglie ACS per profilo da saturation_thresholds.json via stdlib json (-S safe)."""
    cfg: Dict[str, Any] = {
        "z1_tokens": _Z1_TOKENS, "z1_steps": _Z1_STEPS,
        "z2_tokens": _Z2_TOKENS, "z2_steps": _Z2_STEPS,
        "z3_tokens": _Z3_TOKENS, "z3_steps": _Z3_STEPS,
        "vel_delta": _VEL_DELTA, "vel_cur": _VEL_CUR, "vel_steps": _VEL_STEPS,
        "cooldown_s": _Z2_COOLDOWN_SEC,
        "epoch_baseline_tokens": _DEFAULT_EPOCH_BASELINE_TOKENS,
        "fallback_steps": dict(_DEFAULT_FALLBACK_STEPS),
    }
    ws_root = str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
    search_roots = list(dict.fromkeys(r for r in (*roots, ws_root) if r))
    active_profile = (profile or os.environ.get("NK_MODEL_PROFILE", "generation")).strip().lower() or "generation"
    parsed_doc = _load_parsed_thresholds_doc(search_roots, allow_staging_overlay=allow_staging_overlay)
    acs_raw = _merge_profile_acs(parsed_doc, active_profile) if parsed_doc is not None else None
    if acs_raw is None:
        return cfg

    cfg["z1_tokens"] = _safe_int_val(acs_raw.get("z1_tokens"), _Z1_TOKENS)
    cfg["z1_steps"] = _safe_int_val(acs_raw.get("z1_steps"), _Z1_STEPS)
    cfg["z2_tokens"] = _safe_int_val(acs_raw.get("z2_tokens"), _Z2_TOKENS)
    cfg["z2_steps"] = _safe_int_val(acs_raw.get("z2_steps"), _Z2_STEPS)
    cfg["z3_tokens"] = _safe_int_val(acs_raw.get("z3_tokens"), _Z3_TOKENS)
    cfg["z3_steps"] = _safe_int_val(acs_raw.get("z3_steps"), _Z3_STEPS)
    cfg["vel_delta"] = _safe_int_val(acs_raw.get("velocity_jump"), _VEL_DELTA)
    cfg["vel_cur"] = _safe_int_val(acs_raw.get("velocity_floor"), _VEL_CUR)
    cfg["vel_steps"] = _safe_int_val(acs_raw.get("velocity_step_floor"), _VEL_STEPS)
    cfg["epoch_baseline_tokens"] = _safe_int_val(acs_raw.get("epoch_baseline_tokens"), _DEFAULT_EPOCH_BASELINE_TOKENS, min_val=0)
    raw_cd = acs_raw.get("cooldown_s")
    if isinstance(raw_cd, (int, float)) and not isinstance(raw_cd, bool) and math.isfinite(raw_cd) and raw_cd >= 0:
        cfg["cooldown_s"] = float(raw_cd)
    raw_fb = acs_raw.get("fallback_steps")
    if isinstance(raw_fb, dict):
        cfg["fallback_steps"] = {
            "z1": _safe_int_val(raw_fb.get("z1"), cfg["z1_steps"]),
            "z2": _safe_int_val(raw_fb.get("z2"), cfg["z2_steps"]),
            "z3": _safe_int_val(raw_fb.get("z3"), cfg["z3_steps"]),
        }
    else:
        cfg["fallback_steps"] = {"z1": cfg["z1_steps"], "z2": cfg["z2_steps"], "z3": cfg["z3_steps"]}
    return cfg


def _parse_anchor_iso_ts(rec: Dict[str, Any]) -> Optional[datetime]:
    for key in ("timestamp", "ts"):
        if isinstance(raw := rec.get(key), str) and raw.strip():
            try:
                dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    raw_ns = rec.get("timestamp_ns")
    return datetime.fromtimestamp(raw_ns / 1_000_000_000, tz=timezone.utc) if type(raw_ns) is int and raw_ns > 0 else None


def _allow_anchor_turn(rec: Dict[str, Any], conv_id: Optional[str], has_iso: bool, is_conv: bool, def_turn: int) -> bool:
    if def_turn != 0 or is_conv:
        return True
    rec_cid = str(rec.get("conversation_id") or "").strip()
    return (rec_cid == conv_id) if has_iso else (not rec_cid)


def _apply_anchor_rec(rec: Dict[str, Any], meta: Dict[str, Any], is_conv: bool, conv_id: Optional[str], has_iso: bool, def_turn: int, max_turn: int) -> None:
    """Aggiorna milestone_id e turn dall'ultimo record valido dell'ancora."""
    if not meta["milestone_id"] and (ms := str(rec.get("milestone_id") or rec.get("milestone") or "").strip()):
        rec_ts = _parse_anchor_iso_ts(rec)
        meta["milestone_id"], meta["ms_from_conv"] = ms, is_conv
        meta["sess_ms_ts"] = rec_ts if is_conv else None
        meta["ms_ts"] = rec_ts
    if not meta["found_turn"] and type(raw_t := rec.get("turn")) is int and 1 <= raw_t <= max_turn and _allow_anchor_turn(rec, conv_id, has_iso, is_conv, def_turn):
        meta["turn_val"], meta["found_turn"] = raw_t, True


def _parse_promo_rec(line: str) -> Optional[Tuple[str, Optional[datetime]]]:
    if not (s := line.strip()):
        return None
    try:
        rec = json.loads(s)
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(rec, dict) or str(rec.get("event") or rec.get("event_type") or "").strip() != "2PC_ATOMIC_PROMOTION":
        return None
    return str(rec.get("milestone_id") or rec.get("milestone") or "").strip(), _parse_anchor_iso_ts(rec)


def _extract_latest_promo(tail: List[str]) -> Tuple[str, Optional[datetime]]:
    best_ms, best_ts = "", None
    for line in reversed(tail):
        parsed = _parse_promo_rec(line)
        if parsed is None or not parsed[0] or parsed[0] in _PLACEHOLDER_MILESTONES:
            continue
        promo_ms, promo_ts = parsed
        if promo_ts is not None and (best_ts is None or promo_ts > best_ts):
            best_ms, best_ts = promo_ms, promo_ts
        elif promo_ts is None and not best_ms:
            best_ms = promo_ms
    return best_ms, best_ts


def _find_promo_ms_with_ts(tail: List[str], cur_ms: str, sess_ms_ts: Optional[datetime], from_conv: bool = True) -> Tuple[str, Optional[datetime]]:
    best_ms, best_ts = _extract_latest_promo(tail)
    if not best_ms:
        return cur_ms, sess_ms_ts
    if not cur_ms or cur_ms in _PLACEHOLDER_MILESTONES or not from_conv:
        return best_ms, best_ts
    return (best_ms, best_ts) if (best_ts is not None and (sess_ms_ts is None or best_ts > sess_ms_ts)) else (cur_ms, sess_ms_ts)


def _find_promo_ms(tail: List[str], cur_ms: str, sess_ms_ts: Optional[datetime], from_conv: bool = True) -> str:
    return _find_promo_ms_with_ts(tail, cur_ms, sess_ms_ts, from_conv=from_conv)[0]


def _extract_pn_frontmatter_ms(head: str) -> str:
    for line in head.splitlines():
        if line.strip().startswith("milestone_anchor_id:"):
            val = line.split(":", 1)[1].strip().strip("\"'")
            return val if (val and val not in _PLACEHOLDER_MILESTONES) else ""
    return ""


def _read_patch_notes_frontmatter_meta(root: str) -> Tuple[str, Optional[datetime]]:
    pn_path = os.path.join(root, "nk_genome", "PATCH_NOTES.md")
    if (sz := _is_safe_file(pn_path)) is None or sz <= 0:
        return "", None
    try:
        mtime = datetime.fromtimestamp(os.stat(pn_path).st_mtime, tz=timezone.utc)
        with open(pn_path, "r", encoding="utf-8", errors="replace") as fh:
            ms = _extract_pn_frontmatter_ms(fh.read(2048))
        return (ms, mtime) if ms else ("", None)
    except OSError:
        return "", None


def _prefer_patch_notes_ms(root: str, explicit_ms: str, meta: Dict[str, Any]) -> None:
    if explicit_ms:
        return
    pn_ms, pn_mtime = _read_patch_notes_frontmatter_meta(root)
    if not pn_ms:
        return
    cur_ms = meta["milestone_id"]
    if not cur_ms or cur_ms in _PLACEHOLDER_MILESTONES:
        meta["milestone_id"], meta["ms_ts"] = pn_ms, pn_mtime
        return
    if not meta.get("ms_from_conv", False) and (meta.get("ms_ts") is None or (pn_mtime is not None and pn_mtime > meta["ms_ts"])):
        meta["milestone_id"], meta["ms_ts"] = pn_ms, pn_mtime


def _read_tail_bytes(anchor: str, size: int, max_bytes: int) -> bytes:
    """Legge gli ultimi max_bytes di anchor scartando l'eventuale prima riga tronca."""
    with open(anchor, "rb") as f:
        if size <= max_bytes:
            return f.read()
        f.seek(size - max_bytes)
        raw = f.read(max_bytes)
    nl = raw.find(b"\n")
    return raw[nl + 1 :] if nl != -1 else b""


def _read_tail_8k(anchor: str, max_bytes: int = 8192) -> Optional[List[str]]:
    if (size := _is_safe_file(anchor)) is None:
        return None
    try:
        return _read_tail_bytes(anchor, size, max_bytes).decode("utf-8", errors="replace").splitlines()
    except (OSError, UnicodeDecodeError):
        return None


def _scan_anchor_candidate(anchor: str, is_conv: bool, meta: Dict[str, Any], conv_id: Optional[str], has_iso: bool, explicit_ms: str, def_turn: int, max_turn: int) -> None:
    if (tail := _read_tail_8k(anchor, 8192 if is_conv else 65536)) is None:
        return
    try:
        if (first_s := next((ln.strip() for ln in reversed(tail) if ln.strip()), "")) and isinstance(rec := json.loads(first_s), dict):
            _apply_anchor_rec(rec, meta, is_conv, conv_id, has_iso, def_turn, max_turn)
    except (json.JSONDecodeError, ValueError, TypeError):
        return
    if not (is_conv or explicit_ms):
        meta["milestone_id"], meta["ms_ts"] = _find_promo_ms_with_ts(tail, meta["milestone_id"], meta.get("ms_ts"), bool(meta.get("ms_from_conv", False)))


def _anchor_done(meta: Dict[str, Any], turn_ok: bool) -> bool:
    return bool(meta["milestone_id"]) and meta["milestone_id"] not in _PLACEHOLDER_MILESTONES and (meta["found_turn"] or turn_ok)


def _scan_root_anchors(root: str, meta: Dict[str, Any], conv_id: Optional[str], has_iso: bool, explicit_ms: str, def_turn: int, max_turn: int) -> None:
    cands = ([(os.path.join(root, "nk_tracking", "sessions", conv_id, "session_anchor.jsonl"), True)] if has_iso and conv_id is not None else []) + [(os.path.join(root, "nk_tracking", "anchor", "session_anchor.jsonl"), False)]
    for anchor, is_conv in cands:
        _scan_anchor_candidate(anchor, is_conv, meta, conv_id, has_iso, explicit_ms, def_turn, max_turn)
        if is_conv and explicit_ms and meta["found_turn"]:
            break
    _prefer_patch_notes_ms(root, explicit_ms, meta)


def _read_anchor_meta(roots: List[str], payload: Dict[str, Any], conv_id: Optional[str] = None, default_turn: int = 1) -> Tuple[str, int]:
    """Legge milestone_id e turn dall'ancora isolata di sessione con fallback configurabile."""
    explicit_ms = str(payload.get("milestoneId") or payload.get("milestone_id") or os.environ.get("NK_MILESTONE_ID") or "").strip()
    meta: Dict[str, Any] = {"milestone_id": explicit_ms, "sess_ms_ts": None, "ms_ts": None, "ms_from_conv": False, "turn_val": int(default_turn), "found_turn": False}
    max_turn = 4 if default_turn == 0 else 5
    has_iso = bool(isinstance(conv_id, str) and not conv_id.startswith("default_") and _is_valid_conv_id(conv_id))
    for root in roots:
        _scan_root_anchors(root, meta, conv_id, has_iso, explicit_ms, default_turn, max_turn)
        if _anchor_done(meta, not has_iso):
            break
    return meta["milestone_id"] or DEFAULT_MILESTONE_ID, meta["turn_val"]


def _aq_mod() -> Any:
    from _internal.nk_common import session_grant_store as m
    return m


def _q_mod() -> Any:
    from _internal.nk_common import oracle_lock as m
    return m


def _lr_mod() -> Any:
    from _internal.nk_common import lane_registry as m
    return m


def flush_deferred_z2(repo_root: Union[str, Path], conv_id: Optional[str] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    return _aq_mod().flush_deferred_z2(repo_root, conv_id, key_path=key_path)


def maybe_issue_host_session_grant(
    repo_root: Optional[Union[str, Path]], conv_id: str, prompt_sha: str, *,
    key_path: Optional[Union[str, Path]] = None, l0_brief_id: Optional[str] = None,
    extra_scopes: Optional[Sequence[str]] = None, allow_expired_reissue: bool = False,
) -> Optional[Dict[str, Any]]:
    if allow_expired_reissue:
        try:
            return _aq_mod().maybe_issue_host_session_grant(repo_root, conv_id, prompt_sha, key_path=key_path, l0_brief_id=l0_brief_id, extra_scopes=extra_scopes, allow_expired_reissue=True)
        except TypeError:
            pass
    return _aq_mod().maybe_issue_host_session_grant(repo_root, conv_id, prompt_sha, key_path=key_path, l0_brief_id=l0_brief_id, extra_scopes=extra_scopes)


def record_deferred_z2_latch(repo_root: Union[str, Path], tp_path: str, conv_id: str, milestone_id: str, turn_val: int, script_path: str, *, key_path: Optional[Union[str, Path]] = None) -> Path:
    return _aq_mod().record_deferred_z2_latch(repo_root, tp_path, conv_id, milestone_id, turn_val, script_path, key_path=key_path)


def sign_l0_gate_payload(record: Mapping[str, Any], *, repo_root: Optional[Union[str, Path]] = None, conv_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    return _aq_mod().sign_l0_gate_payload(record, repo_root=repo_root, conv_id=conv_id, key_path=key_path)


def verify_l0_gate_hmac(gdata: Mapping[str, Any], conv_id: str = "", repo_root: Optional[Union[str, Path]] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    return _aq_mod().verify_l0_gate_hmac(gdata, conv_id=conv_id, repo_root=repo_root, key_path=key_path)


def _has_valid_conv_roots(roots: Sequence[str], conv_id: str) -> bool:
    return bool(roots and conv_id and not conv_id.startswith("default_"))


def maybe_pause_queue_for_compact(roots: Sequence[str], conv_id: str, reason: str = "z3_context_saturation") -> bool:
    """Sospende la coda autonoma in PAUSED_COMPACT se attualmente RUNNING (fail-safe)."""
    if not _has_valid_conv_roots(roots, conv_id):
        return False
    try:
        aq = _q_mod()
        st = aq.load_queue_state(roots[0], conv_id)
        if isinstance(st, dict) and st.get("status") == "RUNNING":
            aq.pause_queue_compact(roots[0], reason=reason)
            return True
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return False
    return False


def _refresh_lanes_for_roots(roots: Sequence[str], conv_id: str) -> None:
    """Rinnova il lease delle lane owner/parent iterando su tutte le root distinte."""
    for r in dict.fromkeys(roots):
        if not r:
            continue
        try:
            _lr_mod().refresh_owner_lanes_lease(r, conv_id)
        except (AttributeError, ImportError, OSError, ValueError, TypeError, PermissionError, TimeoutError):
            _warn_stderr("lane_lease_refresh_failed", f"conv_id={conv_id} root={r}")


def maybe_resume_queue_and_lanes_on_compact(
    roots: Sequence[str], conv_id: str, last_prompt: str, *, epoch_advanced: bool, is_z3_active: bool = False,
) -> bool:
    """Rinnova i lease lane su compaction/ripresa e riprende la coda da PAUSED_COMPACT."""
    from _internal.nk_hook_gate.pre_invocation_l0 import is_compact_resume_prompt

    if not _has_valid_conv_roots(roots, conv_id) or (is_z3_active and not epoch_advanced):
        return False
    wants_resume = bool(is_compact_resume_prompt(last_prompt))
    if epoch_advanced or wants_resume:
        _refresh_lanes_for_roots(roots, conv_id)
    if not wants_resume:
        return False
    try:
        aq = _q_mod()
        st = aq.load_queue_state(roots[0], conv_id)
        if isinstance(st, dict) and st.get("status") == "PAUSED_COMPACT":
            aq.resume_queue_compact(roots[0])
            return True
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return False
    return False


def _is_posix_flock_held(lp: str, fcntl_mod: Any) -> bool:
    if fcntl_mod is None or not os.path.exists(lp) or os.path.islink(lp):
        return False
    fd = -1
    try:
        fd = os.open(lp, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        fcntl_mod.flock(fd, fcntl_mod.LOCK_EX | fcntl_mod.LOCK_NB)
        fcntl_mod.flock(fd, fcntl_mod.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        if fd >= 0:
            os.close(fd)


def is_posix_batch_mutex_busy(roots: Sequence[Union[str, Path]]) -> bool:
    """Verifica lock POSIX FailClosedNamedMutex (in-process o flock) per NK_RepoBatchLock_<hash16>."""
    if sys.platform == "win32":
        return False
    from _internal.nk_common import nvme_storage_guards as nsg

    fcntl_mod = getattr(nsg, "_fcntl", None)
    seen: set[str] = set()
    for root in roots:
        h16 = hashlib.sha256(os.path.realpath(str(root)).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:16]
        if h16 in seen:
            continue
        seen.add(h16)
        for prefix in ("Global", "Local"):
            lp = nsg.prepare_posix_lock_path(f"{prefix}\\NK_RepoBatchLock_{h16}")
            if lp in nsg._POSIX_LOCKS or _is_posix_flock_held(lp, fcntl_mod):
                return True
    return False


def _is_batch_mutex_busy(roots: List[str]) -> bool:
    """Controlla OpenMutexW su Global\\ e Local\\ NK_RepoBatchLock_<hash16>."""
    if sys.platform != "win32":
        return is_posix_batch_mutex_busy(roots)
    ctypes_mod, k32 = _fg_attr("_get_k32", _get_k32)()
    if k32 is None or ctypes_mod is None:
        return False
    seen = set()
    for root in roots:
        h16 = hashlib.sha256(os.path.realpath(root).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:16]
        if h16 in seen:
            continue
        seen.add(h16)
        for prefix in ("Global", "Local"):
            ctypes_mod.set_last_error(0)
            if handle := k32.OpenMutexW(_SYNCHRONIZE, False, f"{prefix}\\NK_RepoBatchLock_{h16}"):
                k32.CloseHandle(handle)
                return True
            if ctypes_mod.get_last_error() == _ERROR_ACCESS_DENIED:
                return True
    return False


def _has_active_wal(roots: List[str]) -> bool:
    """Verifica i soli file .wal 2PC attivi appartenenti alle root indicate (scoped)."""
    return has_scoped_active_wal(roots, max_age_sec=_WAL_ACTIVE_AGE_SEC)


def _resolve_handoff_script() -> Optional[str]:
    scr_dir, ws_root = str(_fg_attr("_SCRIPT_DIR", _SCRIPT_DIR)), str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
    handoff_script = os.path.join(scr_dir, "nk_session_handoff.py")
    if not os.path.isfile(handoff_script):
        handoff_script = os.path.join(ws_root, "scripts", "nk_session_handoff.py")
    return handoff_script if _is_safe_file(handoff_script) is not None else None


def _defer_z2_on_busy(roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], handoff_script: str) -> None:
    if not roots or not tp_path:
        return
    milestone_id, turn_val = _read_anchor_meta(roots, payload, conv_id=conv_id, default_turn=0)
    try:
        record_deferred_z2_latch(roots[0], tp_path, conv_id, milestone_id, turn_val, handoff_script)
    except (OSError, ValueError) as exc:
        _warn_stderr("z2_defer_failed", f"conv_id={conv_id} reason={exc}")


def _maybe_spawn_z2(roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], state: Dict[str, Any], cooldown_s: float = _Z2_COOLDOWN_SEC) -> None:
    """Avvia nk_session_handoff.py detached live o registra latch differito su contesa mutex/WAL."""
    now, epoch = time.time(), int(state.get("compaction_epoch", 0))
    if int(state.get("z2_last_spawn_epoch", -1)) == epoch and (now - float(state.get("z2_last_spawn_ts", 0.0))) < cooldown_s:
        return
    if (handoff_script := _resolve_handoff_script()) is None:
        return
    if _fg_attr("_is_batch_mutex_busy", _is_batch_mutex_busy)(roots) or _fg_attr("_has_active_wal", _has_active_wal)(roots):
        _defer_z2_on_busy(roots, tp_path, conv_id, payload, handoff_script)
        return
    milestone_id, turn_val = _read_anchor_meta(roots, payload, conv_id=conv_id, default_turn=0)
    _opt, spawn_cwd = "-" * 2, tempfile.gettempdir()
    base_args = ["--project-root", roots[0], "--transcript", tp_path, "--conversation-id", conv_id, f"{_opt}milestone-id", milestone_id]
    mode_args = [f"{_opt}compact-checkpoint", *base_args] if turn_val == 0 else [f"{_opt}auto-checkpoint", *base_args, f"{_opt}turn", str(turn_val)]
    cmd = [sys.executable, "-I", "-B", "-u", handoff_script, *mode_args]
    try:
        if sys.platform == "win32":
            subprocess.Popen(cmd, cwd=spawn_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=_SUBPROCESS_DETACHED)
        else:
            subprocess.Popen(cmd, cwd=spawn_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        state["z2_last_spawn_ts"], state["z2_last_spawn_epoch"] = now, epoch
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        _warn_stderr("z2_spawn_failed", f"conv_id={conv_id} reason={exc}")


from _internal.nk_hook_gate.pre_invocation_l0 import (  # noqa: E402, F401
    _check_l0_gate_one_shot, _is_l0_exempt_fast, _read_last_user_prompt,
    _strip_xml_wrapper_fast, is_compact_resume_prompt, write_signed_l0_gate,
)
