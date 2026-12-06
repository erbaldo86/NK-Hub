# -*- coding: utf-8 -*-
"""Scansione porte TCP netstat/CIM e filtro processi workspace Win32."""

from __future__ import annotations

import contextvars
import json  # noqa: F401
import os
import re  # noqa: F401
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Set, Tuple

from _internal.nk_common.facade_boot import resolve_facade_attr
from _internal.nk_common.lane_leases import get_active_leased_pids_and_ports
from _internal.nk_common.paths import (  # noqa: F401
    cmd_mentions_nk_proget_online,
    is_nk_proget_online_path,
    reconfigure_streams,
    resolve_nk_proget_roots,
)
from _internal.safe_cleanup_dev_servers.win32_proc_helpers import (  # noqa: F401
    DEV_PROCESS_KEYWORDS,
    PORT_SCAN_RANGE,
    TARGET_PORTS,
    _call_target_fn,
    _cmd_mentions_norm_root,
    _is_subpath_str,
    _iter_external_workspace_norms,
    _matches_any_norm_root,
    _parse_cim_json_rows,
    _parse_scan_line_pairs,
    _process_targets_readonly_online,
    _read_linux_proc_info,
    _safe_psutil_proc_exe,
    parse_ports_arg,
)

_INTERNAL_PKG_DIR = Path(__file__).resolve().parent
_scripts_dir = _INTERNAL_PKG_DIR.parent.parent
_workspace_root = (
    _scripts_dir.parent.parent
    if _scripts_dir.parent.name == ".staging"
    else _scripts_dir.parent
)
_FACADE_MOD_NAMES: Tuple[str, ...] = (
    "safe_cleanup_dev_servers",
    "scripts.safe_cleanup_dev_servers",
)

try:
    import psutil

    _HAS_PSUTIL = True
except ImportError:
    psutil = None
    _HAS_PSUTIL = False

reconfigure_streams()

_CIM_BATCH_CACHE: contextvars.ContextVar[Optional[Dict[int, Tuple[str, str, str]]]] = (
    contextvars.ContextVar("_cim_batch_cache", default=None)
)


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.facade_boot.resolve_facade_attr."""
    return resolve_facade_attr(_FACADE_MOD_NAMES, attr_name, default)


def _query_win32_cim_processes(pids: Sequence[int]) -> Dict[int, Tuple[str, str, str]]:
    """Interroga Win32_Process via PowerShell CIM restituendo {pid: (name, cmdline, exe)}."""
    clean_pids = sorted({int(p) for p in pids if isinstance(p, int) and p > 0})
    sys_mod = _facade_attr("sys", sys)
    if sys_mod.platform != "win32" or not clean_pids:
        return {}
    filter_expr = " OR ".join(f"ProcessId={p}" for p in clean_pids)
    ps_cmd = (
        f'Get-CimInstance Win32_Process -Filter "{filter_expr}" '
        "| Select-Object ProcessId,Name,CommandLine,ExecutablePath | ConvertTo-Json -Compress"
    )
    sub_mod = _facade_attr("subprocess", subprocess)
    try:
        res = sub_mod.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=3.0, shell=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        return _parse_cim_json_rows(res.stdout)
    except Exception:
        return {}


def _matches_workspace_paths(
    proc_name: str,
    cmdline_str: str,
    proc_cwd: str,
    proc_exe: str,
    workspace_root: Optional[Path | str],
    *,
    strict_scope: bool = False,
) -> bool:
    """Applica il filtro fail-closed su binario dev e percorso workspace target."""
    if not any(kw in proc_name or kw in cmdline_str for kw in DEV_PROCESS_KEYWORDS):
        return False

    default_ws = Path(_facade_attr("_workspace_root", _workspace_root))
    effective_ws = Path(workspace_root).resolve() if workspace_root is not None else default_ws.resolve()
    ws_norm = os.path.realpath(str(effective_ws)).lower().replace("/", "\\").rstrip("\\")
    cmd_norm = cmdline_str.replace("/", "\\")
    exe_norm = os.path.realpath(proc_exe).lower().replace("/", "\\").rstrip("\\") if proc_exe else ""

    if _matches_any_norm_root(proc_cwd, exe_norm, cmd_norm, (ws_norm,)):
        return True
    if not strict_scope and (workspace_root is None or effective_ws == default_ws.resolve()):
        return _matches_any_norm_root(proc_cwd, exe_norm, cmd_norm, _iter_external_workspace_norms(effective_ws))
    return False


def is_target_workspace_process(
    pid: int,
    workspace_root: Optional[Path | str] = None,
    *,
    strict_scope: bool = False,
) -> bool:
    """Verifica fail-closed se il processo appartiene al workspace target o a progetti esterni."""
    if pid <= 0 or pid in (os.getpid(), os.getppid()):
        return False

    has_ps = bool(_facade_attr("_HAS_PSUTIL", _HAS_PSUTIL))
    ps_mod = _facade_attr("psutil", psutil)
    sys_mod = _facade_attr("sys", sys)

    if not has_ps or ps_mod is None:
        if sys_mod.platform != "win32":
            proc_info = _read_linux_proc_info(pid)
            if proc_info is None:
                return False
            proc_name, cmd_raw, cwd_str, exe_str = proc_info
            return _matches_workspace_paths(proc_name, cmd_raw, cwd_str, exe_str, workspace_root, strict_scope=strict_scope)
        batch_cache = _CIM_BATCH_CACHE.get()
        if batch_cache is not None:
            entry = batch_cache.get(pid)
        else:
            query_fn = _facade_attr("_query_win32_cim_processes", _query_win32_cim_processes)
            entry = query_fn([pid]).get(pid)
        if entry is None:
            return False
        proc_name, cmdline_str, proc_exe = entry
        return _matches_workspace_paths(proc_name, cmdline_str, "", proc_exe, workspace_root, strict_scope=strict_scope)

    try:
        proc = ps_mod.Process(pid)
        proc_name = (proc.name() or "").lower()
        cmdline_str = " ".join(proc.cmdline() or []).lower()
        try:
            proc_cwd = os.path.realpath(str(proc.cwd())).lower().replace("/", "\\").rstrip("\\")
        except Exception:
            proc_cwd = ""
        proc_exe = _safe_psutil_proc_exe(proc)
        return _matches_workspace_paths(proc_name, cmdline_str, proc_cwd, proc_exe, workspace_root, strict_scope=strict_scope)
    except Exception:
        return False


def _filter_candidate_pids(
    candidate_pids: Set[int], resolved_ws: Path, strict_scope: bool, sys_mod: Any
) -> Set[int]:
    pids: Set[int] = set()
    if not candidate_pids:
        return pids
    has_ps = bool(_facade_attr("_HAS_PSUTIL", _HAS_PSUTIL))
    ps_mod = _facade_attr("psutil", psutil)
    target_fn = _facade_attr("is_target_workspace_process", is_target_workspace_process)

    if (not has_ps or ps_mod is None) and sys_mod.platform == "win32":
        query_fn = _facade_attr("_query_win32_cim_processes", _query_win32_cim_processes)
        token = _CIM_BATCH_CACHE.set(query_fn(sorted(candidate_pids)))
        try:
            for pid in candidate_pids:
                if _call_target_fn(target_fn, pid, resolved_ws, strict_scope):
                    pids.add(pid)
        finally:
            _CIM_BATCH_CACHE.reset(token)
        return pids

    for pid in candidate_pids:
        if _call_target_fn(target_fn, pid, resolved_ws, strict_scope):
            pids.add(pid)
    return pids


def _scan_netstat_listening_pids(
    *,
    port_set: Optional[Set[int]] = None,
    port_range: Optional[Tuple[int, int]] = None,
    workspace_root: Optional[Path | str] = None,
    strict_scope: bool = False,
    exclude_lane_id: Optional[str] = None,
) -> Set[int]:
    """Scansiona le porte LISTENING tramite netstat o ss con filtro fail-closed e skip lease."""
    current_pid = os.getpid()
    default_ws = Path(_facade_attr("_workspace_root", _workspace_root))
    resolved_ws = Path(workspace_root).resolve() if workspace_root is not None else default_ws
    leased_pids, leased_ports = get_active_leased_pids_and_ports(resolved_ws, exclude_lane_id=exclude_lane_id)
    sub_mod = _facade_attr("subprocess", subprocess)
    sys_mod = _facade_attr("sys", sys)

    candidate_pids: Set[int] = set()
    scan_cmd = ["netstat", "-ano"] if sys_mod.platform == "win32" else ["ss", "-ltnp"]
    try:
        output = sub_mod.check_output(
            scan_cmd, shell=False, text=True, encoding="utf-8", errors="replace", stderr=sub_mod.DEVNULL, timeout=5.0,
        )
        for line in output.splitlines():
            for port_num, pid in _parse_scan_line_pairs(line.strip()):
                if pid <= 0 or pid == current_pid or pid in leased_pids or port_num in leased_ports:
                    continue
                if port_set is not None and port_num not in port_set:
                    continue
                if port_range is not None and not (port_range[0] <= port_num <= port_range[1]):
                    continue
                candidate_pids.add(pid)
    except Exception as exc:
        print(f"Avviso durante la scansione porte: {exc}", file=sys.stderr)
        return set()

    return _filter_candidate_pids(candidate_pids, resolved_ws, strict_scope, sys_mod)
