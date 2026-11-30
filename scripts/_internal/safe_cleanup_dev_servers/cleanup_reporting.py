# -*- coding: utf-8 -*-
"""Helper di filtraggio porte, raccolta psutil, output CLI e parser per cleanup_cli."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, List, Optional, Sequence, Set

from _internal.safe_cleanup_dev_servers.win32_proc import _call_target_fn


def _port_in_filter(
    port_num: int,
    port_range: Optional[tuple[int, int]],
    port_set: Optional[Set[int]],
) -> bool:
    if port_set is not None:
        return port_num in port_set
    if port_range is not None:
        return port_range[0] <= port_num <= port_range[1]
    return False


def _should_collect_psutil_conn(
    conn: Any,
    ps_mod: Any,
    current_pid: int,
    skip_pids: Set[int],
    skip_ports: Set[int],
    port_range: Optional[tuple[int, int]],
    port_set: Optional[Set[int]],
) -> Optional[int]:
    if conn.status != ps_mod.CONN_LISTEN or not conn.laddr or not conn.pid:
        return None
    p_num, c_pid = int(conn.laddr.port), int(conn.pid)
    if c_pid == current_pid or c_pid in skip_pids or p_num in skip_ports:
        return None
    if not _port_in_filter(p_num, port_range, port_set):
        return None
    return c_pid


def _collect_psutil_pids(
    ps_mod: Any,
    target_fn: Any,
    resolved_ws: Path,
    strict_scope: bool,
    port_range: Optional[tuple[int, int]],
    port_set: Optional[Set[int]],
    leased_pids: Optional[Set[int]] = None,
    leased_ports: Optional[Set[int]] = None,
) -> Set[int]:
    pids: Set[int] = set()
    current_pid = os.getpid()
    skip_pids, skip_ports = leased_pids or set(), leased_ports or set()
    for conn in ps_mod.net_connections(kind="inet"):
        c_pid = _should_collect_psutil_conn(
            conn, ps_mod, current_pid, skip_pids, skip_ports, port_range, port_set
        )
        if c_pid is not None and _call_target_fn(target_fn, c_pid, resolved_ws, strict_scope):
            pids.add(c_pid)
    return pids


def _terminate_target_pids(
    pids_to_kill: Set[int], dry_run: bool, kill_fn: Any, time_mod: Any
) -> List[int]:
    if not pids_to_kill or dry_run:
        return []
    terminated = [pid for pid in pids_to_kill if kill_fn(pid)]
    time_mod.sleep(0.3)
    return terminated


def _print_cleanup_text(
    effective_ports: Sequence[int],
    pids_to_kill: Set[int],
    terminated: Sequence[int],
    dry_run: bool,
) -> None:
    print("======================================================================")
    print("BONIFICA SERVER DI SVILUPPO E PREVENZIONE LOCK FILE WINDOWS")
    print("======================================================================")
    ports_str = ", ".join(str(p) for p in effective_ports)
    if not pids_to_kill:
        print(f"Nessun server attivo rilevato sulle porte target ({ports_str}).")
    elif dry_run:
        print(f"[DRY-RUN] Rilevati {len(pids_to_kill)} processi server: {list(pids_to_kill)}")
    else:
        print(f"Rilevati {len(pids_to_kill)} processi server da terminare: {list(pids_to_kill)}")
        for pid in pids_to_kill:
            status_tag = "TERMINATO" if pid in terminated else "ERRORE"
            print(f"  PID {pid}: {status_tag}")
    print("======================================================================")


def _format_cleanup_json(
    resolved_ws: Path,
    lane_id: Optional[str],
    eff_strict: bool,
    dry_run: bool,
    effective_ports: Sequence[int],
    pids_to_kill: Set[int],
    skipped_leased: Sequence[int],
    skipped_ports: Sequence[int],
    terminated: Sequence[int],
) -> str:
    """Serializza il report JSON di run_cleanup."""
    return json.dumps(
        {
            "status": "OK",
            "workspace_root": str(resolved_ws),
            "lane_id": lane_id,
            "strict_scope": eff_strict,
            "dry_run": dry_run,
            "target_ports": list(effective_ports),
            "detected_pids": sorted(list(pids_to_kill)),
            "skipped_leased_pids": list(skipped_leased),
            "skipped_leased_ports": list(skipped_ports),
            "terminated_pids": sorted(terminated),
        },
        indent=2,
    )


def _resolve_effective_strict(
    workspace_root: Optional[Path | str], lane_id: Optional[str], strict_scope: Optional[bool]
) -> bool:
    if strict_scope is not None:
        return bool(strict_scope)
    return workspace_root is not None or lane_id is not None


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI per safe_cleanup_dev_servers."""
    parser = argparse.ArgumentParser(description="Bonifica sicura dei server di sviluppo NK Hub")
    parser.add_argument("--workspace-root", type=str, default=None, help="Directory radice del workspace target")
    parser.add_argument("--lane-id", type=str, default=None, help="ID lane corrente da bonificare")
    parser.add_argument("--lease-op", choices=("register", "release", "list"), default=None, help="Op lease")
    parser.add_argument("--pid", type=int, default=None, help="PID processo target per --lease-op register")
    parser.add_argument("--strict-scope", action="store_true", help="Limita la bonifica al solo workspace-root")
    parser.add_argument("--ports", type=str, default=None, help="Elenco porte separate da virgola da bonificare")
    parser.add_argument("--dry-run", action="store_true", help="Elenca i PID rilevati senza terminarli")
    parser.add_argument("--json", action="store_true", help="Stampa il risultato in formato JSON")
    return parser
