# [ROLE]: HMAC-signed NVMe autonomous night-queue persistence, transitions, and stop sentinel.
"""Pure-stdlib (-I -S) HMAC-SHA256 autonomous queue store and lifecycle transitions."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.governance_seal import resolve_temp_only_env_override
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.night_queue_schema import (
    _KEY_MUTEX,
    _PAUSED_STATUSES,
    _QUEUE_DOMAIN,
    _TERMINAL_STATUSES,
    _WAIT_MS,
    _apply_outcome,
    _next_queue_status,
    _normalize_queue_state,
    _skip_paused_lane,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    is_repo_batch_lock_held,
    repo_path_hash12,
    resolve_local_appdata_dir,
)


class _QueueKeyError(ValueError):
    """Errore infrastrutturale di risoluzione o lettura della chiave HMAC coda."""


def _load_queue_key_bytes(
    kp: Optional[Union[str, Path]],
    repo_root: Optional[Union[str, Path]],
    key_bytes: Optional[bytes],
) -> bytes:
    if key_bytes is not None:
        return key_bytes
    try:
        return _read_report_key_bytes(resolve_queue_hmac_key_path(kp, repo_root=repo_root))
    except (ValueError, OSError) as exc:
        raise _QueueKeyError(str(exc)) from exc


def _assert_no_reparse(paths: Sequence[Path]) -> None:
    for cand in paths:
        if is_reparse_entry(cand):
            raise OSError(f"Reparse point vietato: {cand}")


def _queue_ctx(repo_root: Union[str, Path]) -> Tuple[str, str]:
    h12 = repo_path_hash12(Path(repo_root).resolve())
    return h12, f"Local\\NK_QueueLock_{h12}"


def resolve_queue_path(repo_root: Union[str, Path]) -> Path:
    """Risolve active_queue.json su NVMe con override env e guardia reparse."""
    env_p = resolve_temp_only_env_override("NK_AUTONOMOUS_QUEUE_PATH", repo_root=repo_root)
    if env_p is not None:
        _assert_no_reparse((env_p.parent, env_p))
        res = env_p.resolve()
        return (res / "active_queue.json") if res.is_dir() else res
    hub = resolve_local_appdata_dir() / "nk_hub"
    r_dir = hub / "queues" / repo_path_hash12(Path(repo_root).resolve())
    qp = r_dir / "active_queue.json"
    _assert_no_reparse((hub, r_dir.parent, r_dir, qp))
    return qp


def resolve_queue_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve la chiave HMAC condivisa su NVMe locale (pure stdlib -S)."""
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (
        env_p := (
            resolve_temp_only_env_override("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", repo_root=repo_root)
            or resolve_temp_only_env_override("NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=repo_root)
        )
    ) is not None:
        cand = env_p
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "session_grant_hmac.key"
    _assert_no_reparse((cand.parent, cand))
    return cand.resolve()


def _ensure_hmac_key(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    resolved = resolve_queue_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(_KEY_MUTEX, wait_ms=_WAIT_MS):
        if resolved.exists():
            _read_report_key_bytes(resolved)
        else:
            _create_report_key_exclusive(resolved)
        return resolved


def _queue_hmac(env: Mapping[str, Any], key_bytes: bytes) -> str:
    clean = {k: v for k, v in env.items() if k != "queue_hmac"}
    return hmac.new(
        key_bytes, _QUEUE_DOMAIN + canonical_json_bytes(clean), hashlib.sha256
    ).hexdigest()


def _write_env_unlocked(
    qp: Path,
    h12: str,
    st: Dict[str, Any],
    retries: Dict[str, int],
    reason: str,
    kp: Optional[Union[str, Path]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    kb = _read_report_key_bytes(_ensure_hmac_key(kp, repo_root=repo_root))
    env = {
        **st,
        "repo_hash12": h12,
        "lane_retries": dict(retries),
        "pause_reason": str(reason or ""),
    }
    env["queue_hmac"] = _queue_hmac(env, kb)
    ok, err = atomic_write_json(
        qp, env, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry
    )
    if not ok:
        raise OSError(f"Scrittura active_queue fallita: {err}")
    return dict(st)


def _read_env_unlocked(
    qp: Path,
    h12: str,
    kp: Optional[Union[str, Path]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    key_bytes: Optional[bytes] = None,
) -> Optional[Tuple[Dict[str, Any], Dict[str, int], str]]:
    _assert_no_reparse((qp.parent, qp))
    if not qp.is_file():
        return None
    try:
        raw_text = win_long_path(qp).read_text(encoding="utf-8-sig")
        raw = json.loads(raw_text, object_pairs_hook=no_dup_pairs_hook)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"active_queue.json corrotto: {exc}") from exc
    bad_env = (
        not isinstance(raw, dict)
        or raw.get("repo_hash12") != h12
        or not is_valid_sha256_hex(raw.get("queue_hmac"))
    )
    if bad_env:
        raise ValueError("Envelope active_queue non valido o manomesso")
    kb = _load_queue_key_bytes(kp, repo_root, key_bytes)
    if not hmac.compare_digest(_queue_hmac(raw, kb), str(raw["queue_hmac"]).lower()):
        raise ValueError("Firma HMAC active_queue non valida (fail-closed)")
    raw_ret = raw.get("lane_retries") or {}
    if not isinstance(raw_ret, dict):
        raise ValueError("lane_retries non valido")
    retries = {
        str(k): int(v)
        for k, v in raw_ret.items()
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0
    }
    return _normalize_queue_state(raw), retries, str(raw.get("pause_reason") or "")


@contextmanager
def _acquire_queue_lock(repo_root: Union[str, Path]) -> Iterator[Tuple[str, Path]]:
    h12, m_name = _queue_ctx(repo_root)
    if is_repo_batch_lock_held(repo_root):
        raise RuntimeError(
            "LOCK_ORDER_VIOLATION: NK_RepoBatchLock must be released before acquiring NK_QueueLock"
        )
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        yield h12, resolve_queue_path(repo_root)


def _alloc_quarantine_dst(quarantine_dir: Path, filename_prefix: str) -> Path:
    for _ in range(4):
        tag = f"{filename_prefix}_{time.time_ns()}_{uuid.uuid4().hex[:8]}.json"
        cand = quarantine_dir / tag
        _assert_no_reparse((cand,))
        if not win_long_path(cand).exists():
            return cand
    raise OSError(f"Impossibile allocare file quarantena univoco in {quarantine_dir}")


def _replace_with_retry(src_lp: Path, dst_lp: Path) -> None:
    last_exc: Optional[OSError] = None
    for attempt in range(3):
        try:
            os.replace(str(src_lp), str(dst_lp))
            return
        except (PermissionError, OSError) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(0.01 * (attempt + 1))
    if last_exc is not None:
        raise last_exc


def _move_to_quarantine_atomic(src_path: Path, quarantine_dir: Path, filename_prefix: str) -> Path:
    """Sposta atomicamente un file corrotto in quarantine/ senza toccare altri file."""
    _assert_no_reparse((src_path.parent, src_path, quarantine_dir))
    win_long_path(quarantine_dir).mkdir(parents=True, exist_ok=True)
    dst = _alloc_quarantine_dst(quarantine_dir, filename_prefix)
    _replace_with_retry(win_long_path(src_path), win_long_path(dst))
    return dst


def quarantine_corrupt_queue_file(
    repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Quarantena active_queue.json se corrotto o manomesso, preservando code sane e archivi."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        _assert_no_reparse((qp.parent, qp))
        if not qp.is_file():
            return {"quarantined": False, "status": "ABSENT"}
        try:
            _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)
        except _QueueKeyError:
            raise
        except (ValueError, UnicodeDecodeError, TypeError) as exc:
            q_dir = qp.parent / "quarantine"
            q_path = _move_to_quarantine_atomic(qp, q_dir, "corrupt_active_queue")
            return {"quarantined": True, "quarantine_path": str(q_path), "error": str(exc)}
        return {"quarantined": False, "status": "HEALTHY"}


def _inspect_single_archive_unlocked(
    entry: Path,
    h12: str,
    key_path: Optional[Union[str, Path]],
    repo_root: Union[str, Path],
    quarantine_corrupt: bool,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Valida JSON+HMAC+schema di un archivio isolando gli entry corrotti in quarantine/."""
    _assert_no_reparse((entry.parent, entry))
    try:
        parsed = _read_env_unlocked(entry, h12, key_path, repo_root=repo_root)
        if parsed is None:
            return None, None
        st, _retries, _reason = parsed
        return {
            "path": str(entry),
            "name": entry.name,
            "queue_id": st["queue_id"],
            "status": st["status"],
            "state": st,
        }, None
    except _QueueKeyError:
        raise
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        rec: Dict[str, Any] = {
            "source_path": str(entry),
            "name": entry.name,
            "error": str(exc),
            "quarantined": False,
        }
        if quarantine_corrupt:
            q_path = _move_to_quarantine_atomic(
                entry, entry.parent / "quarantine", f"corrupt_{entry.stem}"
            )
            rec["quarantined"] = True
            rec["quarantine_path"] = str(q_path)
        return None, rec


def list_queue_archives_safe(
    repo_root: Union[str, Path],
    *,
    key_path: Optional[Union[str, Path]] = None,
    quarantine_corrupt: bool = True,
) -> Dict[str, Any]:
    """Ispeziona queue_archives/*.json isolando gli archivi corrotti senza contaminare i sani."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        arch_dir = qp.parent / "queue_archives"
        _assert_no_reparse((qp.parent, arch_dir))
        if not arch_dir.is_dir():
            return {"healthy": [], "quarantined": []}
        entries = [entry for entry in sorted(arch_dir.glob("*.json")) if entry.is_file()]
        if not entries:
            return {"healthy": [], "quarantined": []}
        healthy: List[Dict[str, Any]] = []
        quarantined: List[Dict[str, Any]] = []
        for entry in entries:
            ok_rec, bad_rec = _inspect_single_archive_unlocked(
                entry, h12, key_path, repo_root, quarantine_corrupt
            )
            if ok_rec is not None:
                healthy.append(ok_rec)
            elif bad_rec is not None:
                quarantined.append(bad_rec)
        return {"healthy": healthy, "quarantined": quarantined}


def resolve_stop_queue_sentinel_path(repo_root: Union[str, Path]) -> Path:
    """Restituisce il percorso del file sentinella STOP_QUEUE sotto la directory coda."""
    qp = resolve_queue_path(repo_root)
    _assert_no_reparse((qp.parent, qp.parent / "STOP_QUEUE"))
    return qp.parent / "STOP_QUEUE"


def is_stop_queue_requested(repo_root: Union[str, Path]) -> bool:
    """True se esiste il file sentinella STOP_QUEUE nella directory coda o nella root del repo."""
    try:
        sp = resolve_stop_queue_sentinel_path(repo_root)
        if sp.is_file() and not is_reparse_entry(sp):
            return True
    except OSError:
        return True
    repo_sp = Path(repo_root).resolve() / "STOP_QUEUE"
    return (repo_sp.exists() and not is_reparse_entry(repo_sp)) or is_reparse_entry(repo_sp)


def write_stop_queue_sentinel(repo_root: Union[str, Path], reason: str = "user_stop") -> Path:
    """Scrive atomicamente il file sentinella STOP_QUEUE per arrestare la coda notturna."""
    sp = resolve_stop_queue_sentinel_path(repo_root)
    payload = {
        "stop_queue": True,
        "reason": str(reason or "user_stop"),
        "requested_at": time.time(),
    }
    ok, err = atomic_write_json(
        sp,
        payload,
        sort_keys=True,
        ensure_parent=True,
        fsync_data=True,
        reparse_check=is_reparse_entry,
    )
    if not ok:
        raise OSError(f"Scrittura STOP_QUEUE fallita: {err}")
    return sp


def clear_stop_queue_sentinel(repo_root: Union[str, Path]) -> bool:
    """Rimuove il file sentinella STOP_QUEUE dalla directory coda se presente."""
    removed = False
    cands = (resolve_stop_queue_sentinel_path(repo_root), Path(repo_root).resolve() / "STOP_QUEUE")
    for cand in cands:
        if cand.exists() and not is_reparse_entry(cand):
            cand.unlink(missing_ok=True)
            removed = True
    return removed


def save_queue_state(
    repo_root: Union[str, Path],
    state: Mapping[str, Any],
    *,
    key_path: Optional[Union[str, Path]] = None,
    lane_retries: Optional[Mapping[str, int]] = None,
    pause_reason: str = "",
) -> Dict[str, Any]:
    """Salva e firma HMAC-SHA256 lo stato AutonomousQueueStateV1/V2 sotto Named Mutex."""
    norm = _normalize_queue_state(state)
    retries = {
        str(k): int(v)
        for k, v in (lane_retries or {}).items()
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0
    }
    with _acquire_queue_lock(repo_root) as (h12, qp):
        return _write_env_unlocked(
            qp, h12, norm, retries, pause_reason, key_path, repo_root=repo_root
        )


def load_queue_state(
    repo_root: Union[str, Path],
    conv_id: Optional[str] = None,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Carica e verifica HMAC active_queue.json (None se assente, ValueError se manomesso)."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        parsed = _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)
    if parsed is None or (conv_id is not None and parsed[0]["conv_id"] != str(conv_id).strip()):
        return None
    return parsed[0]


def read_queue_status(repo_root: Union[str, Path], conv_id: Optional[str] = None) -> Dict[str, Any]:
    """Restituisce lo stato coda corrente o IDLE sicuro per nk-sovereign-mcp."""
    st = load_queue_state(repo_root, conv_id)
    return {**st, "available": True} if st is not None else {"available": False, "status": "IDLE"}


def _with_verified_queue(
    repo_root: Union[str, Path],
    key_path: Optional[Union[str, Path]],
    fn: Callable[[Dict[str, Any], Dict[str, int], str], Tuple[Dict[str, Any], Dict[str, int], str]],
) -> Dict[str, Any]:
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            raise ValueError("Coda autonoma assente")
        return _write_env_unlocked(qp, h12, *fn(*parsed), key_path, repo_root=repo_root)


def _archive_unlocked(
    qp: Path,
    h12: str,
    st: Dict[str, Any],
    retries: Dict[str, int],
    reason: str,
    key_path: Optional[Union[str, Path]],
    repo_root: Union[str, Path],
) -> Path:
    arch_dir = qp.parent / "queue_archives"
    _assert_no_reparse((qp.parent, arch_dir))
    arch_dir.mkdir(parents=True, exist_ok=True)
    arch_path = arch_dir / f"{st['queue_id']}_{int(time.time())}.json"
    if arch_path.exists():
        arch_path = arch_dir / f"{st['queue_id']}_{time.time_ns()}.json"
    kb = _read_report_key_bytes(_ensure_hmac_key(key_path, repo_root=repo_root))
    env = {
        **st,
        "repo_hash12": h12,
        "lane_retries": dict(retries),
        "pause_reason": str(reason or ""),
        "archived_at": time.time(),
    }
    env["queue_hmac"] = _queue_hmac(env, kb)
    ok, err = atomic_write_json(
        arch_path,
        env,
        sort_keys=True,
        ensure_parent=True,
        fsync_data=True,
        reparse_check=is_reparse_entry,
    )
    if not ok:
        raise OSError(f"Archiviazione coda fallita: {err}")
    qp.unlink(missing_ok=True)
    return arch_path


def archive_queue_state(
    repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None
) -> Optional[Path]:
    """Archivia in queue_archives/ la coda terminale firmata HMAC e rimuove active_queue.json."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            return None
        st, ret, reason = parsed
        if st["status"] not in _TERMINAL_STATUSES:
            raise ValueError(f"Impossibile archiviare coda non terminale: {st['status']}")
        return _archive_unlocked(qp, h12, st, ret, reason, key_path, repo_root)


def advance_queue_lane(
    repo_root: Union[str, Path],
    lane_id: str,
    outcome: str = "completed",
    *,
    max_retries: int = 2,
    increment_promotion: bool = False,
    auto_archive: bool = False,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Avanza o gestisce retry limitati (<=max_retries) su una lane della coda verificata."""
    if not (clean_lane := str(lane_id or "").strip()):
        raise ValueError("lane_id obbligatorio")

    def _step(
        st: Dict[str, Any], retries: Dict[str, int], reason: str
    ) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "RUNNING":
            raise ValueError(f"Coda non avanzabile in stato {st['status']}")
        _apply_outcome(
            st,
            retries,
            clean_lane,
            str(outcome or "completed").strip().lower(),
            max_retries,
            increment_promotion,
        )
        return st, retries, reason

    res = _with_verified_queue(repo_root, key_path, _step)
    if auto_archive and res.get("status") in _TERMINAL_STATUSES:
        archive_queue_state(repo_root, key_path=key_path)
    return res


def _pause_queue(
    repo_root: Union[str, Path],
    target_status: str,
    reason: str,
    default_reason: str,
    key_path: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    def _step(
        st: Dict[str, Any], ret: Dict[str, int], _old: str
    ) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] in _TERMINAL_STATUSES:
            raise ValueError(f"Stato terminale immutabile: {st['status']}")
        nxt = {**st, "status": target_status, "updated_at": time.time()}
        return nxt, ret, str(reason or default_reason).strip()

    return _with_verified_queue(repo_root, key_path, _step)


def pause_queue_tier_c(
    repo_root: Union[str, Path],
    reason: str = "tier_c_approval_required",
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_TIER_C firmando atomicamente sotto mutex."""
    return _pause_queue(repo_root, "PAUSED_TIER_C", reason, "tier_c_approval_required", key_path)


def pause_queue_compact(
    repo_root: Union[str, Path],
    reason: str = "context_saturation_compact",
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_COMPACT per compattazione contesto firmando atomicamente."""
    return _pause_queue(repo_root, "PAUSED_COMPACT", reason, "context_saturation_compact", key_path)


def pause_queue_ls_unreachable(
    repo_root: Union[str, Path],
    reason: str = "ls_unreachable",
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_LS_UNREACHABLE in attesa di ripresa umana."""
    return _pause_queue(repo_root, "PAUSED_LS_UNREACHABLE", reason, "ls_unreachable", key_path)


def resume_queue_compact(
    repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Riprende la coda solo da PAUSED_COMPACT a RUNNING o COMPLETED azzerando pause_reason."""

    def _resume_step(
        st: Dict[str, Any], ret: Dict[str, int], _old: str
    ) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "PAUSED_COMPACT":
            raise ValueError(
                f"Impossibile riprendere da stato {st['status']} (richiesto PAUSED_COMPACT)"
            )
        nxt_status = "RUNNING" if st.get("pending_lanes") else "COMPLETED"
        return {**st, "status": nxt_status, "updated_at": time.time()}, ret, ""

    return _with_verified_queue(repo_root, key_path, _resume_step)


def resume_queue_tier_c(
    repo_root: Union[str, Path],
    *,
    lane_id: Optional[str] = None,
    skip_lane: bool = False,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Riprende la coda da PAUSED_TIER_C (opzionalmente saltando la lane bloccata)."""

    def _step(
        st: Dict[str, Any], ret: Dict[str, int], _old: str
    ) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "PAUSED_TIER_C":
            raise ValueError(
                f"Impossibile riprendere da stato {st['status']} (richiesto PAUSED_TIER_C)"
            )
        if skip_lane:
            return _skip_paused_lane(st, lane_id), ret, ""
        nxt_st = _next_queue_status(list(st["pending_lanes"]), list(st["failed_lanes"]))
        return {**st, "status": nxt_st, "updated_at": time.time()}, ret, ""

    return _with_verified_queue(repo_root, key_path, _step)


def resume_queue(
    repo_root: Union[str, Path],
    *,
    lane_id: Optional[str] = None,
    skip_lane: bool = False,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Riprende la coda da uno stato PAUSED_* verso RUNNING/COMPLETED azzerando pause_reason."""

    def _step(
        st: Dict[str, Any], ret: Dict[str, int], _old: str
    ) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] not in _PAUSED_STATUSES:
            raise ValueError(
                f"Impossibile riprendere da stato {st['status']} (richiesto stato PAUSED_*)"
            )
        if skip_lane:
            return _skip_paused_lane(st, lane_id), ret, ""
        nxt = _next_queue_status(list(st["pending_lanes"]), list(st["failed_lanes"]))
        return {**st, "status": nxt, "updated_at": time.time()}, ret, ""

    return _with_verified_queue(repo_root, key_path, _step)


def stop_queue(
    repo_root: Union[str, Path],
    reason: str = "stop_queue_sentinel",
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Scrive STOP_QUEUE e marca l'eventuale coda attiva come STOPPED sotto mutex."""
    sp = write_stop_queue_sentinel(repo_root, reason=reason)
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            return {"status": "STOPPED", "stop_queue_path": str(sp), "active_queue": False}
        st, ret, _old = parsed
        if st["status"] in _TERMINAL_STATUSES:
            return {**st, "stop_queue_path": str(sp), "active_queue": True}
        upd = {**st, "status": "STOPPED", "updated_at": time.time()}
        written = _write_env_unlocked(
            qp, h12, upd, ret, str(reason or "stop_queue_sentinel"), key_path, repo_root=repo_root
        )
        return {**written, "stop_queue_path": str(sp)}


def flush_queue_sync(
    repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None
) -> bool:
    """Esegue swap atomico con fsync sincrono sullo stato coda corrente (<400ms)."""
    with _acquire_queue_lock(repo_root) as (h12, qp):
        if (parsed := _read_env_unlocked(qp, h12, key_path, repo_root=repo_root)) is None:
            return False
        _write_env_unlocked(qp, h12, *parsed, key_path, repo_root=repo_root)
        return True


read_queue_state = load_queue_state

__all__ = [
    "advance_queue_lane",
    "archive_queue_state",
    "clear_stop_queue_sentinel",
    "flush_queue_sync",
    "is_stop_queue_requested",
    "list_queue_archives_safe",
    "load_queue_state",
    "pause_queue_compact",
    "pause_queue_ls_unreachable",
    "pause_queue_tier_c",
    "quarantine_corrupt_queue_file",
    "read_queue_state",
    "read_queue_status",
    "resolve_queue_hmac_key_path",
    "resolve_queue_path",
    "resolve_stop_queue_sentinel_path",
    "resume_queue",
    "resume_queue_compact",
    "resume_queue_tier_c",
    "save_queue_state",
    "stop_queue",
    "write_stop_queue_sentinel",
]
