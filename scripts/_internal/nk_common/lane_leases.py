# -*- coding: utf-8 -*-
"""Registro runtime lease NVMe, sonde lease-aware, isolation conflicts e GC nk_parallel (pure stdlib)."""

from __future__ import annotations

import ctypes
import hashlib
import os
import re
import socket
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.commit_train_store import casefold_win32_rel
from _internal.nk_common.io import atomic_write_json, is_reparse_entry, read_json_safe
from _internal.nk_common.lane_registry import (
    _MAX_CLAIM_TTL_SEC,
    _is_lane_expired,
    authorize_lane_child,
    claim_lane,
    list_active_lanes,
    refresh_lane_claim,
    register_lane,
    release_lane,
)
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    clear_win32_last_error,
    get_win32_last_error,
    repo_path_hash12,
    resolve_local_appdata_dir,
)
from _internal.nk_common.paths import validate_lane_id

_LEASES_MUTEX_NAME = "Local\\NK_RuntimeLeases"
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_WINDOWS_EPOCH_OFFSET = 11644473600.0
_KERNEL32_CACHE: Any = None
_ACTIVE_2PC_DOT_TMP_RE = re.compile(
    r"^(?:\.staging_(?P<stg>.+?)\.tx_[a-zA-Z0-9_]+|\.(?:shadow|old)_(?P<shd>.+?)_[a-fA-F0-9]{6,12})\.tmp$"
)
_casefold_rel = casefold_win32_rel


def _leases_file_path(registry_path: Optional[Union[str, Path]] = None) -> Path:
    cand = Path(registry_path) if registry_path is not None else (resolve_local_appdata_dir() / "nk_hub" / "runtime_leases.json")
    if is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su runtime_leases: {cand}")
    return cand.resolve()


def _leases_mutex_name(reg_p: Path, registry_path: Optional[Union[str, Path]]) -> str:
    return f"Local\\NK_RuntimeLeases_{repo_path_hash12(reg_p)}" if registry_path is not None else _LEASES_MUTEX_NAME


def _canon_root(repo_root: Union[str, Path]) -> str:
    return os.path.realpath(str(repo_root)).lower().replace("/", "\\").rstrip("\\")


def _load_kernel32_proc() -> Any:
    global _KERNEL32_CACHE
    if sys.platform != "win32":
        return None
    if _KERNEL32_CACHE is not None:
        return _KERNEL32_CACHE
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if hasattr(getattr(k32, "OpenProcess", None), "restype"):
        k32.OpenProcess.argtypes, k32.OpenProcess.restype = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32], ctypes.c_void_p
        k32.GetProcessTimes.argtypes, k32.GetProcessTimes.restype = [ctypes.c_void_p] * 5, ctypes.c_bool
        k32.GetExitCodeProcess.argtypes, k32.GetExitCodeProcess.restype = [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_bool
        k32.CloseHandle.argtypes, k32.CloseHandle.restype = [ctypes.c_void_p], ctypes.c_bool
    _KERNEL32_CACHE = k32
    return _KERNEL32_CACHE


def get_process_create_time_epoch(pid: int, *, k32: Any = None) -> Optional[float]:
    """Restituisce il timestamp epoch di creazione processo per prevenire PID reuse."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        try:
            k32_mod = k32 if k32 is not None else _load_kernel32_proc()
            h = k32_mod.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return None
            try:
                ct, et, kt, ut = (ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64())
                if not k32_mod.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                    return None
                return round((ct.value / 10_000_000.0) - _WINDOWS_EPOCH_OFFSET, 3)
            finally:
                k32_mod.CloseHandle(h)
        except Exception:
            return None
    try:
        import psutil
        return round(float(psutil.Process(int(pid)).create_time()), 3)
    except Exception:
        return None


def _clear_win32_last_error() -> None:
    """Delega l'azzeramento errore Win32 thread-local a nk_common.nvme_storage_guards."""
    clear_win32_last_error()


def _get_win32_last_error() -> int:
    """Delega la lettura ultimo errore Win32 thread-local a nk_common.nvme_storage_guards."""
    return get_win32_last_error()


def _is_pid_running_os(pid: int, *, k32: Any = None) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        k32_mod = k32 if k32 is not None else _load_kernel32_proc()
        _clear_win32_last_error()
        h = k32_mod.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return _get_win32_last_error() == _ERROR_ACCESS_DENIED
        try:
            code = ctypes.c_ulong()
            return bool(k32_mod.GetExitCodeProcess(h, ctypes.byref(code))) and int(code.value) == _STILL_ACTIVE
        finally:
            k32_mod.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def is_pid_lease_alive(pid: int, create_time_epoch: Optional[float], *, k32: Any = None) -> bool:
    """Verifica che il PID sia attivo e compatibile con il timestamp di creazione atteso."""
    if not _is_pid_running_os(pid, k32=k32):
        return False
    if create_time_epoch is not None:
        live_ct = get_process_create_time_epoch(pid, k32=k32)
        if live_ct is not None and abs(live_ct - float(create_time_epoch)) > 2.0:
            return False
    return True


def _read_store(reg_path: Path) -> Dict[str, Any]:
    data = read_json_safe(reg_path, require_dict=True)
    return data if (isinstance(data, dict) and isinstance(data.get("leases"), dict)) else {"version": 1, "leases": {}}


def _prune_stale_leases(
    leases: Dict[str, Any], now_ts: float, *, pid_alive_fn: Optional[Callable[[int, Optional[float]], bool]] = None,
) -> bool:
    alive_fn = pid_alive_fn or is_pid_lease_alive
    changed = False
    for lid in list(leases.keys()):
        rec = leases.get(lid)
        if not isinstance(rec, dict):
            leases.pop(lid, None)
            changed = True
            continue
        ttl, upd, pid = float(rec.get("ttl_sec", 300.0) or 300.0), float(rec.get("updated_at", 0.0) or 0.0), int(rec.get("pid", 0) or 0)
        if (now_ts - upd) > ttl or not alive_fn(pid, rec.get("process_create_time_epoch")):
            leases.pop(lid, None)
            changed = True
    return changed


def _build_lease_record(
    eff_lid: str, repo_root: Optional[Union[str, Path]], lane_id: str, conversation_id: str,
    eff_pid: int, ctime: Optional[float], ports: Sequence[int], now_ts: float, ttl_sec: float,
) -> Dict[str, Any]:
    """Costruisce il dizionario canonico di un lease runtime."""
    return {
        "lease_id": eff_lid,
        "repo_root": _canon_root(repo_root) if repo_root is not None else "",
        "lane_id": str(lane_id or "default").strip(),
        "conversation_id": str(conversation_id or "").strip(),
        "pid": eff_pid,
        "process_create_time_epoch": ctime,
        "ports": sorted({int(p) for p in ports if 1 <= int(p) <= 65535}),
        "updated_at": now_ts,
        "ttl_sec": max(5.0, float(ttl_sec)),
    }


def _write_store_or_raise(reg_p: Path, store: Dict[str, Any], label: str) -> None:
    ok, err = atomic_write_json(
        reg_p, store, indent=2, ensure_parent=True, fsync_data=False, reparse_check=is_reparse_entry
    )
    if not ok:
        raise OSError(err or f"Impossibile salvare {label} in {reg_p}")


def register_runtime_lease(
    repo_root: Union[str, Path], *, lane_id: str = "default", conversation_id: str = "",
    pid: Optional[int] = None, ports: Sequence[int] = (), ttl_sec: float = 300.0,
    lease_id: Optional[str] = None, registry_path: Optional[Union[str, Path]] = None,
    clock_fn: Optional[Callable[[], float]] = None,
    pid_alive_fn: Optional[Callable[[int, Optional[float]], bool]] = None, k32: Any = None,
) -> Dict[str, Any]:
    """Registra o aggiorna un lease runtime atomico sotto Local\\NK_RuntimeLeases."""
    reg_p = _leases_file_path(registry_path)
    eff_pid = int(pid if pid is not None else os.getpid())
    eff_lid, now_ts = str(lease_id or f"lease_{uuid.uuid4().hex[:12]}"), (clock_fn or time.time)()
    rec = _build_lease_record(
        eff_lid, repo_root, lane_id, conversation_id, eff_pid,
        get_process_create_time_epoch(eff_pid, k32=k32), ports, now_ts, ttl_sec,
    )
    with FailClosedNamedMutex(_leases_mutex_name(reg_p, registry_path), wait_ms=3000):
        store = _read_store(reg_p)
        _prune_stale_leases(store["leases"], now_ts, pid_alive_fn=pid_alive_fn)
        store["leases"][eff_lid] = rec
        _write_store_or_raise(reg_p, store, "runtime lease")
    return rec


def release_runtime_lease(lease_id: str, *, registry_path: Optional[Union[str, Path]] = None) -> bool:
    """Rimuove un lease dal registro runtime restituendo True se era presente."""
    reg_p = _leases_file_path(registry_path)
    with FailClosedNamedMutex(_leases_mutex_name(reg_p, registry_path), wait_ms=3000):
        store = _read_store(reg_p)
        removed = store["leases"].pop(str(lease_id), None) is not None
        if removed:
            _write_store_or_raise(reg_p, store, "release runtime lease")
        return removed


def list_active_leases(
    repo_root: Optional[Union[str, Path]] = None, *, prune_dead: bool = True,
    registry_path: Optional[Union[str, Path]] = None,
    clock_fn: Optional[Callable[[], float]] = None,
    pid_alive_fn: Optional[Callable[[int, Optional[float]], bool]] = None,
) -> List[Dict[str, Any]]:
    """Elenca i lease attivi filtrando opzionalmente per repo_root e bonificando quelli morti."""
    reg_p = _leases_file_path(registry_path)
    if not reg_p.is_file():
        return []
    now_ts, target_canon = (clock_fn or time.time)(), (_canon_root(repo_root) if repo_root is not None else None)
    with FailClosedNamedMutex(_leases_mutex_name(reg_p, registry_path), wait_ms=3000):
        store = _read_store(reg_p)
        if prune_dead and _prune_stale_leases(store["leases"], now_ts, pid_alive_fn=pid_alive_fn):
            _write_store_or_raise(reg_p, store, "prune runtime leases")
        items = list(store["leases"].values())
    if target_canon is None:
        return items
    return [r for r in items if isinstance(r, dict) and r.get("repo_root") == target_canon]


def get_active_leased_conversation_ids(
    repo_root: Union[str, Path], *, registry_path: Optional[Union[str, Path]] = None,
) -> Set[str]:
    """Restituisce i conversation_id con lease vivo sul repository target."""
    return {
        str(rec.get("conversation_id", "")).strip()
        for rec in list_active_leases(repo_root, prune_dead=True, registry_path=registry_path)
        if str(rec.get("conversation_id", "")).strip()
    }


def get_active_leased_pids_and_ports(
    repo_root: Optional[Union[str, Path]] = None, exclude_lane_id: Optional[str] = None,
    *, registry_path: Optional[Union[str, Path]] = None,
) -> Tuple[Set[int], Set[int]]:
    """Restituisce (pids, ports) dei lease attivi vivi escludendo eventuale lane corrente."""
    ex_lane = str(exclude_lane_id).strip().lower() if exclude_lane_id else None
    ex_root = _canon_root(repo_root) if repo_root is not None else None
    pids: Set[int] = set()
    ports: Set[int] = set()
    for rec in list_active_leases(prune_dead=True, registry_path=registry_path):
        pid = int(rec.get("pid", 0) or 0)
        if pid <= 0:
            continue
        same_root = (ex_root is None) or (rec.get("repo_root") == ex_root)
        rec_lane = str(rec.get("lane_id") or "").strip().lower()
        if ex_lane is not None and same_root and rec_lane == ex_lane:
            continue
        pids.add(pid)
        for raw_p in rec.get("ports", ()):
            p_num = int(raw_p)
            if 1 <= p_num <= 65535:
                ports.add(p_num)
    return pids, ports


def get_protected_leased_pids(
    *, exclude_lane_id: Optional[str] = None, exclude_repo_root: Optional[Union[str, Path]] = None,
    registry_path: Optional[Union[str, Path]] = None,
) -> Set[int]:
    """Restituisce i PID appartenenti ad altre lane o progetti attivi da proteggere."""
    return get_active_leased_pids_and_ports(
        exclude_repo_root, exclude_lane_id=exclude_lane_id, registry_path=registry_path
    )[0]


def _find_free_loopback_port(
    port_min: int, port_max: int, start_off: int, span: int, leased_ports: Set[int]
) -> int:
    for idx in range(min(span, 256)):
        cand = int(port_min) + ((start_off + idx) % span)
        if cand in leased_ports:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    raise OSError(f"Nessuna porta loopback libera nell'intervallo {port_min}..{port_max}")


def allocate_lane_loopback_port(
    lane_id: str, *, port_min: int = 18000, port_max: int = 28999,
    repo_root: Optional[Union[str, Path]] = None, conversation_id: str = "",
    pid: Optional[int] = None, ttl_sec: float = 300.0,
    lease_id: Optional[str] = None, registry_path: Optional[Union[str, Path]] = None,
    clock_fn: Optional[Callable[[], float]] = None,
    pid_alive_fn: Optional[Callable[[int, Optional[float]], bool]] = None, k32: Any = None,
) -> int:
    """Alloca atomicamente una porta TCP loopback 127.0.0.1 registrandone il lease sotto mutex."""
    reg_p = _leases_file_path(registry_path)
    span = max(1, int(port_max) - int(port_min) + 1)
    start_off = int(hashlib.sha256(str(lane_id or "default").encode("utf-8")).hexdigest()[:8], 16) % span
    eff_pid = int(pid if pid is not None else os.getpid())
    eff_lid, now_ts = str(lease_id or f"port_{uuid.uuid4().hex[:12]}"), (clock_fn or time.time)()
    ctime = get_process_create_time_epoch(eff_pid, k32=k32)
    with FailClosedNamedMutex(_leases_mutex_name(reg_p, registry_path), wait_ms=3000):
        store = _read_store(reg_p)
        _prune_stale_leases(store["leases"], now_ts, pid_alive_fn=pid_alive_fn)
        leased_ports = {int(p) for rec in store["leases"].values() if isinstance(rec, dict) for p in rec.get("ports", ())}
        chosen = _find_free_loopback_port(port_min, port_max, start_off, span, leased_ports)
        store["leases"][eff_lid] = _build_lease_record(
            eff_lid, repo_root, lane_id, conversation_id, eff_pid, ctime, (chosen,), now_ts, ttl_sec
        )
        _write_store_or_raise(reg_p, store, "port lease")
    return chosen


def _extract_2pc_dot_tmp_target_name(filename: str) -> Optional[str]:
    """Estrae il nome file target solo per pattern dot-tmp 2PC (mai *.bak o foo.tmp)."""
    match = _ACTIVE_2PC_DOT_TMP_RE.fullmatch(str(filename or ""))
    return (match.group("stg") or match.group("shd")) if match else None


def _active_leased_write_sets(root: Path, registry_path: Optional[Path]) -> Set[str]:
    """Raccoglie il write-set normalizzato delle lane che hanno sia lease vivo sia registrazione."""
    leases = list_active_leases(root, prune_dead=True, registry_path=registry_path)
    live_lanes = {
        str(rec.get("lane_id") or "").strip()
        for rec in leases
        if isinstance(rec, dict) and is_pid_lease_alive(int(rec.get("pid", 0) or 0), rec.get("process_create_time_epoch"))
    }
    if not live_lanes:
        return set()
    allowed_paths: Set[str] = set()
    active_lanes = list_active_lanes(root)
    for lid in live_lanes:
        lane_rec = active_lanes.get(lid)
        if not isinstance(lane_rec, dict):
            continue
        for item in lane_rec.get("declared_write_set", ()) or ():
            if cf := casefold_win32_rel(item):
                allowed_paths.add(cf)
    return allowed_paths


def is_active_2pc_dot_tmp(
    fpath: Path, root: Path, *, now_ts: Optional[float] = None,
    max_age_sec: float = 15.0, registry_path: Optional[Path] = None,
) -> bool:
    """Esenta solo dot-tmp 2PC < 15s di una lane con PID vivo e target nel write-set."""
    target_name = _extract_2pc_dot_tmp_target_name(fpath.name)
    if not target_name:
        return False
    try:
        st = os.lstat(str(fpath))
    except OSError:
        return False
    age_s = (time.time() if now_ts is None else float(now_ts)) - float(st.st_mtime)
    if age_s < -1.0 or age_s >= float(max_age_sec):
        return False
    try:
        rel_target = (fpath.parent / target_name).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return False
    target_cf = casefold_win32_rel(rel_target)
    return bool(target_cf and target_cf in _active_leased_write_sets(Path(root).resolve(), registry_path))


def resolve_epistemic_conflict_paths(root: Path, lane_id: Optional[str] = None) -> List[Path]:
    """Restituisce i percorsi di epistemic conflict isolati per lane o legacy."""
    base = Path(root)
    if lane_id is not None and str(lane_id).strip():
        norm = validate_lane_id(lane_id)
        fname = f"lane_{norm}.json"
        return [
            base / ".staging" / "lanes" / norm / "nk_tracking" / "epistemic_conflicts" / fname,
            base / "nk_tracking" / "epistemic_conflicts" / fname,
        ]
    return [base / ".staging" / "nk_tracking" / "epistemic_conflict_report.json", base / "nk_tracking" / "epistemic_conflict_report.json"]


def _require_lane_id(lane_id: Optional[str], inp: Dict[str, Any]) -> str:
    raw = lane_id if lane_id is not None else inp.get("lane_id")
    if not raw or not str(raw).strip():
        raise ValueError("lane_id obbligatorio per questo step.")
    return validate_lane_id(str(raw))


def _first_str(data: Dict[str, Any], *keys: str) -> str:
    return next((str(data[k]).strip() for k in keys if data.get(k)), "")


def _handle_lane_register(root: Path, eff_lane: str, inp: Dict[str, Any]) -> Dict[str, Any]:
    raw_seq = inp.get("base_repo_seq")
    if isinstance(raw_seq, bool):
        raise ValueError("base_repo_seq non puo essere booleano.")
    ttl = float(inp["claim_ttl_sec"]) if inp.get("claim_ttl_sec") is not None else _MAX_CLAIM_TTL_SEC
    reg_kw: Dict[str, Any] = {
        "parent_cid": inp.get("parent_cid"),
        "authorized_cids": inp.get("authorized_cids") or (),
        "claim_ttl_sec": ttl,
        "base_repo_seq": int(raw_seq) if raw_seq is not None else -1,
        "declared_write_set": inp.get("declared_write_set") or (),
        "preserve_children": bool(inp.get("refresh", False)),
    }
    if inp.get("lease_ttl_sec") is not None:
        reg_kw["lease_ttl_sec"] = float(inp["lease_ttl_sec"])
    rec = register_lane(root, eff_lane, _first_str(inp, "owner_cid", "conversation_id", "parent_cid"), **reg_kw)
    secret = rec.pop("claim_secret", None)
    out: Dict[str, Any] = {"status": "OK", "step": "lane-register", "lane_id": rec["lane_id"], "record": rec}
    if secret:
        out["claim_secret"] = secret
    return out


def _build_claim_refresh_kwargs(inp: Dict[str, Any], secret: Any) -> Dict[str, Any]:
    ttl = float(inp["claim_ttl_sec"]) if inp.get("claim_ttl_sec") is not None else _MAX_CLAIM_TTL_SEC
    lease_kw: Dict[str, Any] = {"claim_ttl_sec": ttl, "claim_token": str(secret) if secret else None}
    if inp.get("lease_ttl_sec") is not None:
        lease_kw["lease_ttl_sec"] = float(inp["lease_ttl_sec"])
    return lease_kw


def _handle_lane_claim(root: Path, eff_lane: str, inp: Dict[str, Any], stdin_secret: Optional[str]) -> Dict[str, Any]:
    secret = stdin_secret or inp.get("claim_secret") or inp.get("claim_token")
    if bool(inp.get("refresh", False)) or not secret:
        cid = _first_str(inp, "conv_id", "conversation_id", "owner_cid", "child_cid")
        rec = refresh_lane_claim(root, eff_lane, cid, **_build_claim_refresh_kwargs(inp, secret))
    else:
        cid = _first_str(inp, "child_cid", "conv_id", "conversation_id")
        parent = inp.get("parent_cid")
        rec = claim_lane(root, eff_lane, cid, str(secret), parent_cid=str(parent) if parent else None)
    return {"status": "OK", "step": "lane-claim", "lane_id": rec.get("lane_id", eff_lane), "record": rec}


def run_tensor_lane_step(
    step: str, root: Path, lane_id: Optional[str], input_data: Dict[str, Any], stdin_secret: Optional[str] = None,
) -> Dict[str, Any]:
    """Esegue gli step CLI lane-* senza importare moduli Pydantic."""
    if step == "lane-list":
        lanes = list_active_lanes(root, redact_owner=True)
        return {"status": "OK", "step": step, "lanes": lanes, "count": len(lanes)}
    eff_lane = _require_lane_id(lane_id, input_data)
    if step == "lane-register":
        return _handle_lane_register(root, eff_lane, input_data)
    if step == "lane-claim":
        return _handle_lane_claim(root, eff_lane, input_data, stdin_secret)
    if step == "lane-authorize-child":
        rec = authorize_lane_child(root, eff_lane, _first_str(input_data, "owner_cid", "parent_cid", "conversation_id"), _first_str(input_data, "child_cid", "authorized_cid"))
        return {"status": "OK", "step": step, "lane_id": rec.get("lane_id", eff_lane), "record": rec}
    if step == "lane-release":
        cid = _first_str(input_data, "conv_id", "conversation_id", "owner_cid") or None
        released = release_lane(root, eff_lane, conv_id=cid, force=bool(input_data.get("force", False)))
        return {"status": "OK", "step": step, "lane_id": eff_lane, "released": bool(released)}
    raise ValueError(f"Step lane non supportato: {step!r}")


def _read_json_safe(path: Path) -> Any:
    """Delega la lettura JSON sicura con guardia reparse a nk_common.io.read_json_safe."""
    return read_json_safe(path, reparse_check=is_reparse_entry)


def _has_active_registry_lane(reg_path: Path, now_ts: Optional[float] = None) -> bool:
    reg_data = _read_json_safe(reg_path)
    lanes = reg_data.get("lanes", {}) if isinstance(reg_data, dict) else {}
    eff_now = time.time() if now_ts is None else now_ts
    return isinstance(lanes, dict) and any(
        isinstance(r, dict) and r.get("active") is True and not _is_lane_expired(r, eff_now) for r in lanes.values()
    )


def _is_queue_item_active(it: Any, active_pids: Set[int]) -> bool:
    if not isinstance(it, dict):
        return False
    raw_pid = it.get("pid", 0)
    if raw_pid in (None, 0, ""):
        return False
    if isinstance(raw_pid, bool):
        return True
    try:
        pid = int(raw_pid)
        return pid > 0 and (pid in active_pids or is_pid_lease_alive(pid, it.get("process_create_time_epoch")))
    except (ValueError, TypeError):
        return True


def _has_active_queue_item(q_path: Path, active_pids: Set[int]) -> bool:
    q_data = _read_json_safe(q_path)
    items = q_data.get("items", []) if isinstance(q_data, dict) else []
    return isinstance(items, list) and any(_is_queue_item_active(it, active_pids) for it in items)


def _is_parallel_dir_active(
    sub_p: Path, active_tokens: Set[str], active_pids: Set[int], now_ts: Optional[float] = None
) -> bool:
    return (
        sub_p.name.lower() in active_tokens
        or _has_active_registry_lane(sub_p / "lane_registry.json", now_ts=now_ts)
        or _has_active_queue_item(sub_p / "commit_train_queue.json", active_pids)
    )


def _locked_remove_stale_parallel_dir(
    sub_p: Path, cutoff_ts: float, active_tokens: Set[str], active_pids: Set[int], now_ts: Optional[float] = None
) -> bool:
    reg_mtx = FailClosedNamedMutex(f"Local\\NK_LaneRegistry_{sub_p.name}", wait_ms=500)
    q_mtx = FailClosedNamedMutex(f"Local\\NK_CommitTrainQueue_{sub_p.name}", wait_ms=500)
    with reg_mtx, q_mtx:
        if is_reparse_entry(sub_p) or not sub_p.is_dir():
            return False
        if os.stat(sub_p, follow_symlinks=False).st_mtime > cutoff_ts or _is_parallel_dir_active(sub_p, active_tokens, active_pids, now_ts=now_ts):
            return False
        return bool(safe_rmtree(sub_p))


def _try_remove_stale_parallel_dir(
    entry: os.DirEntry[str], cutoff_ts: float, active_tokens: Set[str], active_pids: Set[int], now_ts: Optional[float] = None
) -> bool:
    sub_p = Path(entry.path)
    try:
        if is_reparse_entry(sub_p) or entry.stat(follow_symlinks=False).st_mtime > cutoff_ts or _is_parallel_dir_active(sub_p, active_tokens, active_pids, now_ts=now_ts):
            return False
        return _locked_remove_stale_parallel_dir(sub_p, cutoff_ts, active_tokens, active_pids, now_ts=now_ts)
    except (OSError, TimeoutError):
        return False


def gc_stale_nk_parallel_dirs(
    max_age_hours: float = 24.0, *, clock_fn: Optional[Callable[[], float]] = None,
    pid_alive_fn: Optional[Callable[[int, Optional[float]], bool]] = None,
) -> Dict[str, Any]:
    """Ripulisce sottocartelle stale di NK_PARALLEL_DIR o %TEMP%/nk_parallel saltando reparse e lane/PID attivi."""
    raw_env = os.environ.get("NK_PARALLEL_DIR", "").strip()
    base_dir = Path(raw_env).expanduser() if raw_env else (Path(tempfile.gettempdir()) / "nk_parallel")
    if not base_dir.is_dir() or is_reparse_entry(base_dir):
        return {"base_dir": str(base_dir), "removed": [], "skipped": [], "removed_count": 0}
    now_ts = (clock_fn or time.time)()
    cutoff_ts = now_ts - max(0.0, float(max_age_hours)) * 3600.0
    leases = list_active_leases(prune_dead=True, clock_fn=clock_fn, pid_alive_fn=pid_alive_fn)
    active_tokens = {str(r.get("lane_id") or "").strip().lower() for r in leases if r.get("lane_id")}
    active_tokens.update(hashlib.sha256(str(r["repo_root"]).encode("utf-8")).hexdigest()[:12] for r in leases if r.get("repo_root"))
    active_pids = {int(r["pid"]) for r in leases if r.get("pid")}
    removed, skipped = [], []
    with os.scandir(base_dir) as it:
        for entry in it:
            if entry.is_dir(follow_symlinks=False):
                (removed if _try_remove_stale_parallel_dir(entry, cutoff_ts, active_tokens, active_pids, now_ts=now_ts) else skipped).append(entry.name)
    return {"base_dir": str(base_dir), "removed": removed, "skipped": skipped, "removed_count": len(removed)}
