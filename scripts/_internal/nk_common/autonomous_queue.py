# -*- coding: utf-8 -*-
"""Coda autonoma HMAC-SHA256, latch Z2 differito e helper grant L0 (pure stdlib -S)."""

from __future__ import annotations

import hashlib, hmac, json, math, os, re, subprocess, sys, time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import atomic_write_json, win_long_path
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.report_signing import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook
from _internal.nk_common.win32_mutex import repo_path_hash12

_QUEUE_DOMAIN, _L0_DOMAIN, _Z2_DOMAIN = b"nk-queue-v1:", b"nk-l0-gate-v1:", b"nk-deferred-z2-v1:"
_KEY_MUTEX, _WAIT_MS, _MAX_PROMO = "Local\\NK_SessionGrantHmacKey", 5000, 100
_DETACHED = 0x00000008 | 0x08000000 | 0x00000200
_STATUSES = frozenset(("IDLE", "RUNNING", "PAUSED_TIER_C", "PAUSED_COMPACT", "COMPLETED", "FAILED", "REVOKED"))
_TERMINAL_STATUSES = frozenset(("COMPLETED", "FAILED", "REVOKED"))
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

def _assert_no_reparse(paths: Sequence[Path]) -> None:
    for cand in paths:
        if is_reparse_entry(cand): raise OSError(f"Reparse point vietato: {cand}")

def _queue_ctx(repo_root: Union[str, Path]) -> Tuple[str, str]:
    h12 = repo_path_hash12(Path(repo_root).resolve())
    return h12, f"Local\\NK_QueueLock_{h12}"

def resolve_queue_path(repo_root: Union[str, Path]) -> Path:
    """Risolve active_queue.json su NVMe con override env e guardia reparse."""
    if env_p := os.environ.get("NK_AUTONOMOUS_QUEUE_PATH", "").strip():
        cand = Path(env_p).expanduser()
        _assert_no_reparse((cand.parent, cand))
        return (res / "active_queue.json") if (res := cand.resolve()).is_dir() else res
    hub = resolve_local_appdata_dir() / "nk_hub"
    r_dir = hub / "queues" / repo_path_hash12(Path(repo_root).resolve())
    qp = r_dir / "active_queue.json"
    _assert_no_reparse((hub, r_dir.parent, r_dir, qp))
    return qp

def resolve_queue_hmac_key_path(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Risolve la chiave HMAC condivisa su NVMe locale (pure stdlib -S)."""
    raw = str(key_path).strip() if key_path is not None and str(key_path).strip() else (os.environ.get("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "").strip() or os.environ.get("NK_SESSION_GRANT_HMAC_KEY_PATH", "").strip())
    cand = Path(raw).expanduser() if raw else (resolve_local_appdata_dir() / "nk_hub" / "session_grant_hmac.key")
    _assert_no_reparse((cand.parent, cand))
    return cand.resolve()

def _ensure_hmac_key(key_path: Optional[Union[str, Path]] = None) -> Path:
    resolved = resolve_queue_hmac_key_path(key_path)
    with FailClosedNamedMutex(_KEY_MUTEX, wait_ms=_WAIT_MS):
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(resolved)
        return resolved

def _check_int(val: Any, lo: int, hi: int, label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi: raise ValueError(f"{label} fuori range [{lo}, {hi}]: {val!r}")
    return int(val)

def _check_ts(rts: Any) -> float:
    if rts is None: return time.time()
    if isinstance(rts, bool) or not isinstance(rts, (int, float)) or not math.isfinite(float(rts)) or float(rts) <= 0.0: raise ValueError(f"updated_at non valido: {rts!r}")
    return float(rts)

def _norm_lanes(raw: Any, label: str) -> List[str]:
    if raw is None: return []
    if not isinstance(raw, (list, tuple)): raise ValueError(f"{label} deve essere list/tuple")
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not (clean := item.strip()): raise ValueError(f"Lane non valida in {label}: {item!r}")
        if clean not in out: out.append(clean)
    return out

def _validate_queue_promo_bounds(raw: Mapping[str, Any]) -> Tuple[int, int]:
    used_p = _check_int(raw.get("used_promotions", 0), 0, _MAX_PROMO, "used_promotions")
    max_p = _check_int(raw.get("max_promotions", _MAX_PROMO), 1, _MAX_PROMO, "max_promotions")
    if used_p > max_p: raise ValueError(f"used_promotions ({used_p}) > max_promotions ({max_p})")
    return used_p, max_p

def _normalize_queue_state(raw: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, Mapping) or str(raw.get("schema_version") or "v1") != "v1": raise ValueError("schema_version coda deve essere 'v1'")
    qid, cid = str(raw.get("queue_id") or "").strip(), str(raw.get("conv_id") or "").strip()
    wave, status = str(raw.get("active_wave") or "W1").strip() or "W1", str(raw.get("status") or "IDLE").strip().upper()
    if not (1 <= len(qid) <= 64) or not _ID_RE.fullmatch(cid) or len(wave) > 32 or status not in _STATUSES:
        raise ValueError(f"Metadati coda non validi: qid={qid!r}, cid={cid!r}, status={status!r}")
    used_p, max_p = _validate_queue_promo_bounds(raw)
    return {
        "schema_version": "v1", "queue_id": qid, "conv_id": cid, "active_wave": wave, "status": status,
        "pending_lanes": _norm_lanes(raw.get("pending_lanes"), "pending_lanes"), "completed_lanes": _norm_lanes(raw.get("completed_lanes"), "completed_lanes"),
        "failed_lanes": _norm_lanes(raw.get("failed_lanes"), "failed_lanes"), "used_promotions": used_p,
        "max_promotions": max_p, "updated_at": _check_ts(raw.get("updated_at")),
    }

def _queue_hmac(env: Mapping[str, Any], key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _QUEUE_DOMAIN + canonical_json_bytes({k: v for k, v in env.items() if k != "queue_hmac"}), hashlib.sha256).hexdigest()

def _write_env_unlocked(qp: Path, h12: str, st: Dict[str, Any], retries: Dict[str, int], reason: str, kp: Optional[Union[str, Path]]) -> Dict[str, Any]:
    kb = _read_report_key_bytes(_ensure_hmac_key(kp))
    env = {**st, "repo_hash12": h12, "lane_retries": dict(retries), "pause_reason": str(reason or "")}
    env["queue_hmac"] = _queue_hmac(env, kb)
    ok, err = atomic_write_json(qp, env, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok: raise OSError(f"Scrittura active_queue fallita: {err}")
    return dict(st)

def _read_env_unlocked(qp: Path, h12: str, kp: Optional[Union[str, Path]]) -> Optional[Tuple[Dict[str, Any], Dict[str, int], str]]:
    _assert_no_reparse((qp.parent, qp))
    if not qp.is_file(): return None
    try: raw = json.loads(win_long_path(qp).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc: raise ValueError(f"active_queue.json corrotto: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("repo_hash12") != h12 or not is_valid_sha256_hex(raw.get("queue_hmac")):
        raise ValueError("Envelope active_queue non valido o manomesso")
    kb = _read_report_key_bytes(resolve_queue_hmac_key_path(kp))
    if not hmac.compare_digest(_queue_hmac(raw, kb), str(raw["queue_hmac"]).lower()):
        raise ValueError("Firma HMAC active_queue non valida (fail-closed)")
    raw_ret = raw.get("lane_retries") or {}
    if not isinstance(raw_ret, dict): raise ValueError("lane_retries non valido")
    retries = {str(k): int(v) for k, v in raw_ret.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    return _normalize_queue_state(raw), retries, str(raw.get("pause_reason") or "")

def save_queue_state(repo_root: Union[str, Path], state: Mapping[str, Any], *, key_path: Optional[Union[str, Path]] = None, lane_retries: Optional[Mapping[str, int]] = None, pause_reason: str = "") -> Dict[str, Any]:
    """Salva e firma HMAC-SHA256 lo stato AutonomousQueueStateV1 sotto Named Mutex."""
    norm = _normalize_queue_state(state)
    retries = {str(k): int(v) for k, v in (lane_retries or {}).items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    h12, m_name = _queue_ctx(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS): return _write_env_unlocked(resolve_queue_path(repo_root), h12, norm, retries, pause_reason, key_path)

def load_queue_state(repo_root: Union[str, Path], conv_id: Optional[str] = None, *, key_path: Optional[Union[str, Path]] = None) -> Optional[Dict[str, Any]]:
    """Carica e verifica HMAC active_queue.json (None se assente, ValueError se manomesso)."""
    h12, m_name = _queue_ctx(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS): parsed = _read_env_unlocked(resolve_queue_path(repo_root), h12, key_path)
    if parsed is None or (conv_id is not None and parsed[0]["conv_id"] != str(conv_id).strip()): return None
    return parsed[0]

def read_queue_status(repo_root: Union[str, Path], conv_id: Optional[str] = None) -> Dict[str, Any]:
    """Restituisce lo stato coda corrente o IDLE sicuro per nk-sovereign-mcp."""
    return {**st, "available": True} if (st := load_queue_state(repo_root, conv_id)) is not None else {"available": False, "status": "IDLE"}

def _next_queue_status(pend: List[str], fail: List[str]) -> str:
    if pend: return "RUNNING"
    return "FAILED" if fail else "COMPLETED"

def _apply_outcome(st: Dict[str, Any], retries: Dict[str, int], lane: str, out_s: str, max_ret: int, inc_p: bool) -> None:
    pend, comp, fail = list(st["pending_lanes"]), list(st["completed_lanes"]), list(st["failed_lanes"])
    if lane not in pend: raise ValueError(f"Lane non in pending_lanes: {lane!r}")
    if out_s in ("completed", "ok", "success"):
        pend.remove(lane)
        if lane not in comp: comp.append(lane)
        retries.pop(lane, None)
        if inc_p:
            if int(st["used_promotions"]) >= int(st["max_promotions"]): raise ValueError("Quota max_promotions esaurita")
            st["used_promotions"] = int(st["used_promotions"]) + 1
        st["status"] = _next_queue_status(pend, fail)
    elif out_s in ("failed", "retry", "error"):
        retries[lane] = retries.get(lane, 0) + 1
        if retries[lane] > max(0, int(max_ret)):
            pend.remove(lane)
            if lane not in fail: fail.append(lane)
        st["status"] = _next_queue_status(pend, fail)
    else: raise ValueError(f"Outcome non valido: {out_s!r}")
    st["pending_lanes"], st["completed_lanes"], st["failed_lanes"], st["updated_at"] = pend, comp, fail, time.time()

def _with_verified_queue(repo_root: Union[str, Path], key_path: Optional[Union[str, Path]], fn: Callable[[Dict[str, Any], Dict[str, int], str], Tuple[Dict[str, Any], Dict[str, int], str]]) -> Dict[str, Any]:
    h12, m_name, qp = *_queue_ctx(repo_root), resolve_queue_path(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        if (parsed := _read_env_unlocked(qp, h12, key_path)) is None: raise ValueError("Coda autonoma assente")
        return _write_env_unlocked(qp, h12, *fn(*parsed), key_path)

def advance_queue_lane(repo_root: Union[str, Path], lane_id: str, outcome: str = "completed", *, max_retries: int = 2, increment_promotion: bool = False, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Avanza o gestisce retry limitati (<=max_retries) su una lane della coda verificata."""
    if not (clean_lane := str(lane_id or "").strip()): raise ValueError("lane_id obbligatorio")
    def _step(st: Dict[str, Any], retries: Dict[str, int], reason: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "RUNNING": raise ValueError(f"Coda non avanzabile in stato {st['status']}")
        _apply_outcome(st, retries, clean_lane, str(outcome or "completed").strip().lower(), max_retries, increment_promotion)
        return st, retries, reason
    return _with_verified_queue(repo_root, key_path, _step)

def pause_queue_tier_c(repo_root: Union[str, Path], reason: str = "tier_c_approval_required", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_TIER_C firmando atomicamente sotto mutex."""
    def _pause_step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] in _TERMINAL_STATUSES: raise ValueError(f"Stato terminale immutabile: {st['status']}")
        return {**st, "status": "PAUSED_TIER_C", "updated_at": time.time()}, ret, str(reason or "tier_c_approval_required").strip()
    return _with_verified_queue(repo_root, key_path, _pause_step)

def pause_queue_compact(repo_root: Union[str, Path], reason: str = "context_saturation_compact", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_COMPACT per compattazione contesto firmando atomicamente."""
    def _compact_step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] in _TERMINAL_STATUSES: raise ValueError(f"Stato terminale immutabile: {st['status']}")
        return {**st, "status": "PAUSED_COMPACT", "updated_at": time.time()}, ret, str(reason or "context_saturation_compact").strip()
    return _with_verified_queue(repo_root, key_path, _compact_step)

def resume_queue_compact(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Riprende la coda solo da PAUSED_COMPACT a RUNNING o COMPLETED azzerando pause_reason."""
    def _resume_step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "PAUSED_COMPACT": raise ValueError(f"Impossibile riprendere da stato {st['status']} (richiesto PAUSED_COMPACT)")
        next_status = "RUNNING" if st.get("pending_lanes") else "COMPLETED"
        return {**st, "status": next_status, "updated_at": time.time()}, ret, ""
    return _with_verified_queue(repo_root, key_path, _resume_step)

def flush_queue_sync(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Esegue swap atomico con fsync sincrono sullo stato coda corrente (<400ms)."""
    h12, m_name, qp = *_queue_ctx(repo_root), resolve_queue_path(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        if (parsed := _read_env_unlocked(qp, h12, key_path)) is None: return False
        _write_env_unlocked(qp, h12, *parsed, key_path)
        return True

def sign_l0_gate_payload(record: Mapping[str, Any], *, repo_root: Optional[Union[str, Path]] = None, conv_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Restituisce copia di l0_gate_<cid>.json firmata HMAC-SHA256 EX-06."""
    clean = {k: v for k, v in record.items() if k not in ("hmac_sha256", "l0_signature")}
    if conv_id and "conv_id" not in clean: clean["conv_id"] = str(conv_id).strip()
    if repo_root is not None and "repo_hash12" not in clean: clean["repo_hash12"] = repo_path_hash12(Path(repo_root).resolve())
    clean["hmac_sha256"] = hmac.new(_read_report_key_bytes(_ensure_hmac_key(key_path)), _L0_DOMAIN + canonical_json_bytes(clean), hashlib.sha256).hexdigest()
    return clean

def _verify_l0_sig_obj(gdata: Mapping[str, Any], kb: bytes, conv_id: str, exp_h12: str) -> bool:
    sig = gdata.get("l0_signature")
    if not isinstance(sig, Mapping) or sig.get("version") != "v1" or not is_valid_sha256_hex(sig.get("hmac_sha256")): return False
    if (conv_id and sig.get("conv_id") != conv_id) or (exp_h12 and sig.get("repo_hash12") != exp_h12): return False
    msg = _L0_DOMAIN + canonical_json_bytes({"conv_id": sig.get("conv_id"), "repo_hash12": sig.get("repo_hash12"), "record": {k: v for k, v in gdata.items() if k != "l0_signature"}})
    return hmac.compare_digest(hmac.new(kb, msg, hashlib.sha256).hexdigest(), str(sig["hmac_sha256"]).lower())

def _verify_l0_flat_hmac(gdata: Mapping[str, Any], kb: bytes, conv_id: str, exp_h12: str) -> bool:
    sig_hex = gdata.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex) or (conv_id and str(gdata.get("conv_id") or "") != conv_id) or (exp_h12 and str(gdata.get("repo_hash12") or "") != exp_h12): return False
    msg = _L0_DOMAIN + canonical_json_bytes({k: v for k, v in gdata.items() if k != "hmac_sha256"})
    return hmac.compare_digest(hmac.new(kb, msg, hashlib.sha256).hexdigest(), str(sig_hex).lower())

def verify_l0_gate_hmac(gdata: Mapping[str, Any], conv_id: str = "", repo_root: Optional[Union[str, Path]] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Verifica EX-06 HMAC fail-closed in l0_gate_<cid>.json con binding conv_id/repo_hash12."""
    if not isinstance(gdata, Mapping): return False
    if "l0_signature" not in gdata and "hmac_sha256" not in gdata: return False
    try: kb = _read_report_key_bytes(resolve_queue_hmac_key_path(key_path))
    except (OSError, ValueError): return False
    exp_h12 = repo_path_hash12(Path(repo_root).resolve()) if repo_root is not None else ""
    return _verify_l0_sig_obj(gdata, kb, conv_id, exp_h12) if "l0_signature" in gdata else _verify_l0_flat_hmac(gdata, kb, conv_id, exp_h12)

def _deferred_z2_path(repo_root: Union[str, Path], conv_id: str) -> Path:
    cid = str(conv_id or "").strip()
    if not _ID_RE.fullmatch(cid): raise ValueError(f"conv_id non valido per deferred_z2: {conv_id!r}")
    return resolve_queue_path(repo_root).parent / f"deferred_z2_{cid}.json"

def _pinned_handoff_script(repo_root: Union[str, Path]) -> str:
    return str(Path(repo_root).resolve() / "scripts" / "nk_session_handoff.py")

def record_deferred_z2_latch(repo_root: Union[str, Path], tp_path: str, conv_id: str, milestone_id: str, turn_val: int, script_path: str, *, key_path: Optional[Union[str, Path]] = None) -> Path:
    """Registra e firma HMAC-SHA256 un latch Z2 per-conversazione su NVMe."""
    _ = script_path
    h12, m_name = _queue_ctx(repo_root)
    lp, pinned_scr = _deferred_z2_path(repo_root, conv_id), _pinned_handoff_script(repo_root)
    _assert_no_reparse((lp.parent, lp))
    payload = {"repo_root": str(Path(repo_root).resolve()), "repo_hash12": h12, "tp_path": str(tp_path), "conv_id": str(conv_id).strip(), "milestone_id": str(milestone_id), "turn_val": int(turn_val), "script_path": pinned_scr, "recorded_at": time.time()}
    kb = _read_report_key_bytes(_ensure_hmac_key(key_path))
    payload["z2_hmac"] = hmac.new(kb, _Z2_DOMAIN + canonical_json_bytes(payload), hashlib.sha256).hexdigest()
    with FailClosedNamedMutex(m_name, wait_ms=2000):
        ok, err = atomic_write_json(lp, payload, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
        if not ok: raise OSError(f"Scrittura deferred_z2 latch fallita: {err}")
    return lp

def _load_verified_deferred_z2(lp: Path, repo_root: Union[str, Path], h12: str, key_path: Optional[Union[str, Path]]) -> Optional[Tuple[str, str, str, str, int, str]]:
    try:
        rec = json.loads(win_long_path(lp).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        kb = _read_report_key_bytes(resolve_queue_hmac_key_path(key_path))
        z2_hmac = rec.get("z2_hmac") if isinstance(rec, dict) else None
        if not isinstance(rec, dict) or rec.get("repo_hash12") != h12 or not is_valid_sha256_hex(z2_hmac):
            return None
        expected = hmac.new(kb, _Z2_DOMAIN + canonical_json_bytes({k: v for k, v in rec.items() if k != "z2_hmac"}), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(z2_hmac).lower()):
            return None
        tp, cid, scr = str(rec["tp_path"]), str(rec["conv_id"]), _pinned_handoff_script(repo_root)
        ms, tv, rr = str(rec.get("milestone_id") or "NK-ACS-AUTO"), int(rec.get("turn_val", 0)), str(Path(repo_root).resolve())
        return (tp, cid, scr, ms, tv, rr) if (_ID_RE.fullmatch(cid) and str(rec.get("script_path") or "") == scr) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None

def _spawn_deferred_z2_proc(cmd: List[str], rr: str) -> None:
    if sys.platform == "win32": subprocess.Popen(cmd, cwd=rr, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=_DETACHED)
    else: subprocess.Popen(cmd, cwd=rr, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)

def _flush_single_deferred_z2(lp: Path, repo_root: Union[str, Path], h12: str, key_path: Optional[Union[str, Path]]) -> bool:
    _assert_no_reparse((lp.parent, lp))
    if not lp.is_file(): return False
    parsed = _load_verified_deferred_z2(lp, repo_root, h12, key_path)
    if parsed is None: lp.unlink(missing_ok=True); return False
    tp, cid, scr, ms, tv, rr = parsed
    if not Path(scr).is_file() or is_reparse_entry(Path(scr)) or not Path(tp).is_file() or is_reparse_entry(Path(tp)):
        lp.unlink(missing_ok=True); return False
    base_args = ["--project-root", rr, "--transcript", tp, "--conversation-id", cid, "--milestone-id", ms]
    mode_args = ["--compact-checkpoint", *base_args] if tv <= 0 else ["--auto-checkpoint", *base_args, "--turn", str(tv)]
    cmd = [sys.executable, "-B", "-u", scr, *mode_args]
    _spawn_deferred_z2_proc(cmd, rr)
    lp.unlink(missing_ok=True)
    return True

def _flush_candidates(cands: Sequence[Path], repo_root: Union[str, Path], h12: str, key_path: Optional[Union[str, Path]]) -> bool:
    return any([_flush_single_deferred_z2(cand, repo_root, h12, key_path) for cand in cands])

def flush_deferred_z2(repo_root: Union[str, Path], conv_id: Optional[str] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Avvia in background eventuali checkpoint Z2 differiti firmati HMAC e rimuove il latch."""
    h12, m_name = _queue_ctx(repo_root)
    q_dir = resolve_queue_path(repo_root).parent
    _assert_no_reparse((q_dir,))
    with FailClosedNamedMutex(m_name, wait_ms=2000):
        cands = [_deferred_z2_path(repo_root, conv_id)] if conv_id else sorted(q_dir.glob("deferred_z2_*.json"))
        return _flush_candidates(cands, repo_root, h12, key_path)

read_queue_state = load_queue_state

def _clean_opt_brief_id(l0_brief_id: Optional[str]) -> Optional[str]:
    return l0_brief_id.strip() if isinstance(l0_brief_id, str) and l0_brief_id.strip() else None

def _resolve_valid_grant_or_reissue(
    repo_root: Union[str, Path], conv_id: str, prompt_sha: str, res: Dict[str, Any],
    clean_bid: Optional[str], key_path: Optional[Union[str, Path]], issue_fn: Any,
) -> Dict[str, Any]:
    cur_bid = str((res.get("grant") or {}).get("l0_brief_id") or "").strip() or None
    if clean_bid is None or cur_bid == clean_bid:
        return res
    rem_cap = res.get("remaining_promotions")
    eff_max = max(1, int(rem_cap)) if isinstance(rem_cap, int) and rem_cap >= 1 else _MAX_PROMO
    return issue_fn(repo_root, conv_id, prompt_sha, prompt_sha, max_promotions=eff_max, key_path=key_path, l0_brief_id=clean_bid)

def maybe_issue_host_session_grant(repo_root: Optional[Union[str, Path]], conv_id: str, prompt_sha: str, *, key_path: Optional[Union[str, Path]] = None, l0_brief_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Emette o aggiorna SessionAuthGrantV1 preservando il quota residuo su nuovo brief_id L0."""
    if not repo_root or not conv_id or conv_id.lower().startswith("default_") or not _ID_RE.fullmatch(conv_id) or not is_valid_sha256_hex(prompt_sha): return None
    try:
        from _internal.nk_common.session_grant_store import ensure_session_grant_hmac_key, issue_session_grant, verify_session_grant
        ensure_session_grant_hmac_key(key_path)
    except (ImportError, OSError, ValueError): return None
    res, clean_bid = verify_session_grant(repo_root, conv_id, key_path=key_path), _clean_opt_brief_id(l0_brief_id)
    if res.get("valid"):
        return _resolve_valid_grant_or_reissue(repo_root, conv_id, prompt_sha, res, clean_bid, key_path, issue_session_grant)
    return None if res.get("reason") == "grant_revoked" else issue_session_grant(repo_root, conv_id, prompt_sha, prompt_sha, key_path=key_path, l0_brief_id=clean_bid)
