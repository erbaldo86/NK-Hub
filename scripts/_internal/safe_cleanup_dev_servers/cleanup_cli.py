# -*- coding: utf-8 -*-
"""Scansione porte attive, terminazione PID tree e CLI per safe_cleanup_dev_servers."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

from _internal.nk_common.lane_leases import (
    get_active_leased_pids_and_ports,
    get_protected_leased_pids,
    list_active_leases,
    register_runtime_lease,
    release_runtime_lease,
)
from _internal.safe_cleanup_dev_servers.cleanup_reporting import (  # noqa: F401
    _build_cli_parser,
    _collect_psutil_pids,
    _format_cleanup_json,
    _port_in_filter,
    _print_cleanup_text,
    _resolve_effective_strict,
    _should_collect_psutil_conn,
    _terminate_target_pids,
)
from _internal.safe_cleanup_dev_servers.win32_proc import (  # noqa: F401
    TARGET_PORTS,
    _HAS_PSUTIL,
    _call_target_fn,
    _facade_attr,
    _scan_netstat_listening_pids,
    _workspace_root,
    is_target_workspace_process,
    parse_ports_arg,
    psutil,
)


def _call_netstat_scan(
    *,
    resolved_ws: Path,
    strict_scope: bool,
    port_range: Optional[tuple[int, int]] = None,
    port_set: Optional[Set[int]] = None,
    lane_id: Optional[str] = None,
) -> Set[int]:
    scan_fn = _facade_attr("_scan_netstat_listening_pids", _scan_netstat_listening_pids)
    kwargs: Dict[str, Any] = {"workspace_root": resolved_ws}
    if port_range is not None:
        kwargs["port_range"] = port_range
    if port_set is not None:
        kwargs["port_set"] = port_set
    if strict_scope:
        kwargs["strict_scope"] = True
    if lane_id is not None:
        kwargs["exclude_lane_id"] = lane_id
    return scan_fn(**kwargs)


def _scan_ports_compat(
    *,
    workspace_root: Optional[Path | str],
    strict_scope: bool,
    port_range: Optional[tuple[int, int]] = None,
    port_set: Optional[Set[int]] = None,
    lane_id: Optional[str] = None,
) -> Set[int]:
    default_ws = Path(_facade_attr("_workspace_root", _workspace_root))
    resolved_ws = Path(workspace_root).resolve() if workspace_root is not None else default_ws
    has_ps = bool(_facade_attr("_HAS_PSUTIL", _HAS_PSUTIL))
    ps_mod = _facade_attr("psutil", psutil)
    target_fn = _facade_attr("is_target_workspace_process", is_target_workspace_process)

    if has_ps and ps_mod is not None:
        leased_pids, leased_ports = get_active_leased_pids_and_ports(resolved_ws, exclude_lane_id=lane_id)
        try:
            return _collect_psutil_pids(
                ps_mod, target_fn, resolved_ws, strict_scope, port_range, port_set,
                leased_pids=leased_pids, leased_ports=leased_ports,
            )
        except (OSError, RuntimeError, AttributeError):
            pass

    return _call_netstat_scan(
        resolved_ws=resolved_ws, strict_scope=strict_scope,
        port_range=port_range, port_set=port_set, lane_id=lane_id,
    )


def scan_listening_port_range(
    port_min: int = 3000,
    port_max: int = 9999,
    workspace_root: Optional[Path | str] = None,
    *,
    strict_scope: bool = False,
    lane_id: Optional[str] = None,
) -> Set[int]:
    """Scansiona in modo fail-closed le porte TCP LISTENING appartenenti al workspace."""
    return _scan_ports_compat(
        workspace_root=workspace_root, strict_scope=strict_scope,
        port_range=(port_min, port_max), lane_id=lane_id,
    )


def get_pids_listening_on_ports(
    ports: Sequence[int] = TARGET_PORTS,
    workspace_root: Optional[Path | str] = None,
    *,
    strict_scope: bool = False,
    lane_id: Optional[str] = None,
) -> Set[int]:
    """Individua i PID in ascolto sulle porte target filtrati fail-closed per il workspace."""
    return _scan_ports_compat(
        workspace_root=workspace_root, strict_scope=strict_scope,
        port_set={int(p) for p in ports}, lane_id=lane_id,
    )


def kill_pid_tree(pid: int) -> bool:
    """Termina forzatamente un processo e tutti i suoi figli tramite taskkill o POSIX."""
    if pid <= 0 or pid == os.getpid():
        return False
    sys_mod = _facade_attr("sys", sys)
    sub_mod = _facade_attr("subprocess", subprocess)
    try:
        if sys_mod.platform == "win32":
            res = sub_mod.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5.0,
            )
            return res.returncode == 0
        ps_mod = _facade_attr("psutil", psutil)
        if ps_mod is not None:
            try:
                parent = ps_mod.Process(pid)
                children_fn = getattr(parent, "children", None)
                kill_fn = getattr(parent, "kill", None)
                if callable(children_fn) and callable(kill_fn):
                    for child in children_fn(recursive=True):
                        child_kill = getattr(child, "kill", None)
                        if callable(child_kill):
                            try:
                                child_kill()
                            except Exception:
                                pass
                    kill_fn()
                    return True
            except Exception:
                pass
        sig = getattr(signal, "SIGKILL", signal.SIGTERM)
        os.kill(pid, sig)
        return True
    except Exception as exc:
        print(f"Errore durante la terminazione del PID {pid}: {exc}", file=sys.stderr)
        return False


def _invoke_get_pids(
    get_pids_fn: Any, ports: Sequence[int], resolved_ws: Path, strict_scope: bool, lane_id: Optional[str] = None
) -> Set[int]:
    kw: Dict[str, Any] = {"workspace_root": resolved_ws}
    if strict_scope:
        kw["strict_scope"] = True
    if lane_id is not None and get_pids_fn is _ORIG_GET_PIDS:
        kw["lane_id"] = lane_id
    try:
        return set(get_pids_fn(ports, **kw))
    except TypeError:
        return set(get_pids_fn(ports, workspace_root=resolved_ws))


def _pick_cleanup_hook(name: str, current: Any, orig: Any) -> Any:
    """Privilegia monkeypatch locali del sottomodulo rispetto alla facciata cacheata."""
    return current if current is not orig else _facade_attr(name, current)


def _resolve_cleanup_ws(workspace_root: Optional[Path | str]) -> Path:
    default_ws = Path(_facade_attr("_workspace_root", _workspace_root))
    return Path(workspace_root).resolve() if workspace_root is not None else default_ws


def _execute_cleanup_plan(
    resolved_ws: Path,
    ports: Optional[Sequence[int] | str],
    lane_id: Optional[str],
    eff_strict: bool,
    dry_run: bool,
) -> tuple[List[int], Set[int], List[int], List[int], List[int]]:
    parse_fn = _pick_cleanup_hook("parse_ports_arg", parse_ports_arg, _ORIG_PARSE_PORTS)
    get_pids_fn = _pick_cleanup_hook("get_pids_listening_on_ports", get_pids_listening_on_ports, _ORIG_GET_PIDS)
    kill_fn = _pick_cleanup_hook("kill_pid_tree", kill_pid_tree, _ORIG_KILL_PID)
    time_mod = _pick_cleanup_hook("time", time, _ORIG_TIME)

    effective_ports = parse_fn(ports)
    leased_pids, leased_ports = get_active_leased_pids_and_ports(resolved_ws, exclude_lane_id=lane_id)
    if get_protected_leased_pids is not _ORIG_GET_PROTECTED:
        leased_pids = leased_pids | set(get_protected_leased_pids(exclude_lane_id=lane_id, exclude_repo_root=resolved_ws))

    scan_ports = [p for p in effective_ports if p not in leased_ports]
    skipped_ports = sorted(set(effective_ports) & leased_ports)
    detected_pids = (
        _invoke_get_pids(get_pids_fn, scan_ports, resolved_ws, eff_strict, lane_id=lane_id)
        if (scan_ports or get_pids_fn is not _ORIG_GET_PIDS)
        else set()
    )
    skipped_leased = sorted(detected_pids & leased_pids)
    pids_to_kill = detected_pids - leased_pids
    terminated = _terminate_target_pids(pids_to_kill, dry_run, kill_fn, time_mod)
    return effective_ports, pids_to_kill, skipped_leased, skipped_ports, terminated


def run_cleanup(
    workspace_root: Optional[Path | str] = None,
    dry_run: bool = False,
    as_json: bool = False,
    ports: Optional[Sequence[int] | str] = None,
    *,
    lane_id: Optional[str] = None,
    strict_scope: bool = None,  # type: ignore[assignment]
) -> int:
    """Esegue la bonifica fail-closed dei server workspace rispettando i lease di altre lane."""
    eff_strict = _resolve_effective_strict(workspace_root, lane_id, strict_scope)
    resolved_ws = _resolve_cleanup_ws(workspace_root)
    effective_ports, pids_to_kill, skipped_leased, skipped_ports, terminated = _execute_cleanup_plan(
        resolved_ws, ports, lane_id, eff_strict, dry_run
    )
    if as_json:
        print(_format_cleanup_json(resolved_ws, lane_id, eff_strict, dry_run, effective_ports, pids_to_kill, skipped_leased, skipped_ports, terminated))
        return 0
    _print_cleanup_text(effective_ports, pids_to_kill, terminated, dry_run)
    return 0


def _lease_op_register(args: argparse.Namespace, resolved_ws: Path) -> Dict[str, Any]:
    lane = getattr(args, "lane_id", None) or "default"
    reg_ports = parse_ports_arg(args.ports) if args.ports else []
    target_pid = int(args.pid) if getattr(args, "pid", None) is not None else None
    rec = register_runtime_lease(resolved_ws, lane_id=lane, pid=target_pid, ports=reg_ports)
    return {"status": "OK", "lease_op": "register", "lease": rec}


def _lease_op_release(args: argparse.Namespace, resolved_ws: Path) -> Dict[str, Any]:
    lane = getattr(args, "lane_id", None) or "default"
    target_lane = str(lane).strip().lower()
    released = [
        str(r["lease_id"]) for r in list_active_leases(resolved_ws, prune_dead=True)
        if str(r.get("lane_id") or "").strip().lower() == target_lane and release_runtime_lease(str(r["lease_id"]))
    ]
    return {"status": "OK", "lease_op": "release", "workspace_root": str(resolved_ws), "lane_id": lane, "released_count": len(released), "released_lease_ids": released}


def _lease_op_list(args: argparse.Namespace, resolved_ws: Path) -> Dict[str, Any]:
    items = list_active_leases(resolved_ws if args.workspace_root else None, prune_dead=True)
    if lane := getattr(args, "lane_id", None):
        lane_low = str(lane).strip().lower()
        items = [r for r in items if str(r.get("lane_id") or "").strip().lower() == lane_low]
    return {"status": "OK", "lease_op": "list", "count": len(items), "leases": items}


_LEASE_OP_HANDLERS = {"register": _lease_op_register, "release": _lease_op_release, "list": _lease_op_list}


def _run_lease_op_cli(args: argparse.Namespace, resolved_ws: Path) -> int:
    """Esegue --lease-op register|release|list su runtime_leases."""
    op = str(args.lease_op)
    payload = _LEASE_OP_HANDLERS[op](args, resolved_ws)
    print(json.dumps(payload, indent=2) if args.json else f"[LEASE-{op.upper()}] OK")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per la bonifica sicura dei server di sviluppo."""
    args = _build_cli_parser().parse_args(argv)
    if getattr(args, "lease_op", None):
        return _run_lease_op_cli(args, _resolve_cleanup_ws(args.workspace_root))
    run_fn = _facade_attr("run_cleanup", run_cleanup)
    extra_kw: Dict[str, Any] = {}
    if getattr(args, "lane_id", None) is not None:
        extra_kw["lane_id"] = args.lane_id
    if getattr(args, "strict_scope", False):
        extra_kw["strict_scope"] = True
    return run_fn(workspace_root=args.workspace_root, dry_run=args.dry_run, as_json=args.json, ports=args.ports, **extra_kw)


_ORIG_PARSE_PORTS = parse_ports_arg
_ORIG_GET_PIDS = get_pids_listening_on_ports
_ORIG_KILL_PID = kill_pid_tree
_ORIG_TIME = time
_ORIG_GET_PROTECTED = get_protected_leased_pids
