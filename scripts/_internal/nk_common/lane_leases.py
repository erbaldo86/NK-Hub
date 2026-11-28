# -*- coding: utf-8 -*-
"""Registro runtime lease NVMe con controllo creation-time PID e porte loopback dedicate."""

from __future__ import annotations

import ctypes, hashlib, os, socket, sys, time, uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import atomic_write_json, read_json_safe
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import (
    clear_win32_last_error,
    get_win32_last_error,
    repo_path_hash12,
)

_LEASES_MUTEX_NAME = "Local\\NK_RuntimeLeases"
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_WINDOWS_EPOCH_OFFSET = 11644473600.0
_KERNEL32_CACHE: Any = None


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
    if _KERNEL32_CACHE is not None:
        return _KERNEL32_CACHE
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if hasattr(getattr(k32, "OpenProcess", None), "restype"):
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetProcessTimes.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        k32.GetProcessTimes.restype = ctypes.c_bool
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.GetExitCodeProcess.restype = ctypes.c_bool
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_bool
    _KERNEL32_CACHE = k32
    return _KERNEL32_CACHE


def get_process_create_time_epoch(pid: int) -> Optional[float]:
    """Restituisce il timestamp epoch di creazione processo per prevenire PID reuse."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        try:
            k32 = _load_kernel32_proc()
            h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return None
            try:
                ct, et, kt, ut = (ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64())
                if not k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                    return None
                return round((ct.value / 10_000_000.0) - _WINDOWS_EPOCH_OFFSET, 3)
            finally:
                k32.CloseHandle(h)
        except Exception:
            return None
    try:
        import psutil
        return round(float(psutil.Process(int(pid)).create_time()), 3)
    except Exception:
        return None


def _clear_win32_last_error() -> None:
    """Delega l'azzeramento errore Win32 thread-local a nk_common.win32_mutex."""
    clear_win32_last_error()


def _get_win32_last_error() -> int:
    """Delega la lettura ultimo errore Win32 thread-local a nk_common.win32_mutex."""
    return get_win32_last_error()


def _is_pid_running_os(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        k32 = _load_kernel32_proc()
        _clear_win32_last_error()
        h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return _get_win32_last_error() == _ERROR_ACCESS_DENIED
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and int(code.value) == _STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def is_pid_lease_alive(pid: int, create_time_epoch: Optional[float]) -> bool:
    """Verifica che il PID sia attivo e compatibile con il timestamp di creazione atteso."""
    if not _is_pid_running_os(pid):
        return False
    if create_time_epoch is not None:
        live_ct = get_process_create_time_epoch(pid)
        if live_ct is not None and abs(live_ct - float(create_time_epoch)) > 2.0:
            return False
    return True


def _read_store(reg_path: Path) -> Dict[str, Any]:
    data = read_json_safe(reg_path, require_dict=True)
    if isinstance(data, dict) and isinstance(data.get("leases"), dict):
        return data
    return {"version": 1, "leases": {}}


def _prune_stale_leases(leases: Dict[str, Any], now_ts: float) -> bool:
    changed = False
    for lid in list(leases.keys()):
        rec = leases.get(lid)
        if not isinstance(rec, dict):
            leases.pop(lid, None)
            changed = True
            continue
        ttl = float(rec.get("ttl_sec", 300.0) or 300.0)
        upd = float(rec.get("updated_at", 0.0) or 0.0)
        pid = int(rec.get("pid", 0) or 0)
        if (now_ts - upd) > ttl or not is_pid_lease_alive(pid, rec.get("process_create_time_epoch")):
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
) -> Dict[str, Any]:
    """Registra o aggiorna un lease runtime atomico sotto Local\\NK_RuntimeLeases."""
    reg_p = _leases_file_path(registry_path)
    eff_pid = int(pid if pid is not None else os.getpid())
    eff_lid = str(lease_id or f"lease_{uuid.uuid4().hex[:12]}")
    now_ts = time.time()
    rec = _build_lease_record(
        eff_lid, repo_root, lane_id, conversation_id, eff_pid,
        get_process_create_time_epoch(eff_pid), ports, now_ts, ttl_sec,
    )
    with FailClosedNamedMutex(_leases_mutex_name(reg_p, registry_path), wait_ms=3000):
        store = _read_store(reg_p)
        _prune_stale_leases(store["leases"], now_ts)
        store["leases"][eff_lid] = rec
        _write_store_or_raise(reg_p, store, "runtime lease")
    return rec


def release_runtime_lease(
    lease_id: str, *, registry_path: Optional[Union[str, Path]] = None,
) -> bool:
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
) -> List[Dict[str, Any]]:
    """Elenca i lease attivi filtrando opzionalmente per repo_root e bonificando quelli morti."""
    reg_p = _leases_file_path(registry_path)
    if not reg_p.is_file():
        return []
    now_ts = time.time()
    target_canon = _canon_root(repo_root) if repo_root is not None else None
    with FailClosedNamedMutex(_leases_mutex_name(reg_p, registry_path), wait_ms=3000):
        store = _read_store(reg_p)
        if prune_dead and _prune_stale_leases(store["leases"], now_ts):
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
) -> int:
    """Alloca atomicamente una porta TCP loopback 127.0.0.1 registrandone il lease sotto mutex."""
    reg_p = _leases_file_path(registry_path)
    span = max(1, int(port_max) - int(port_min) + 1)
    start_off = int(hashlib.sha256(str(lane_id or "default").encode("utf-8")).hexdigest()[:8], 16) % span
    eff_pid = int(pid if pid is not None else os.getpid())
    eff_lid = str(lease_id or f"port_{uuid.uuid4().hex[:12]}")
    now_ts = time.time()
    ctime = get_process_create_time_epoch(eff_pid)
    with FailClosedNamedMutex(_leases_mutex_name(reg_p, registry_path), wait_ms=3000):
        store = _read_store(reg_p)
        _prune_stale_leases(store["leases"], now_ts)
        leased_ports = {
            int(p)
            for rec in store["leases"].values()
            if isinstance(rec, dict)
            for p in rec.get("ports", ())
        }
        chosen = _find_free_loopback_port(port_min, port_max, start_off, span, leased_ports)
        store["leases"][eff_lid] = _build_lease_record(
            eff_lid, repo_root, lane_id, conversation_id, eff_pid, ctime, (chosen,), now_ts, ttl_sec
        )
        _write_store_or_raise(reg_p, store, "port lease")
    return chosen
