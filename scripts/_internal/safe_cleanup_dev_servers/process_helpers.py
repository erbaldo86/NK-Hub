# [ROLE]: Port parsing, workspace matching, CIM/psutil, CLI parser & lease/kill helpers.
"""Helper puri per parsing porte, matching workspace, CIM/psutil, CLI parser e lease cleanup."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_common import resolve_facade_attr, resolve_facade_workspace_root
from _internal.nk_common.lane_leases import list_active_leases, release_runtime_lease
from _internal.nk_common.paths import (
    cmd_mentions_nk_proget_online,
    is_nk_proget_online_path,
    resolve_nk_proget_roots,
)

__all__ = (
    "DEV_PROCESS_KEYWORDS",
    "_FACADE_MOD_NAMES",
    "_INTERNAL_PKG_DIR",
    "_append_valid_port",
    "_build_cli_parser",
    "_call_target_fn",
    "_cmd_mentions_norm_root",
    "_coerce_port_item",
    "_collect_psutil_pids",
    "_facade_attr",
    "_is_subpath_str",
    "_iter_external_workspace_norms",
    "_kill_psutil_tree",
    "_kill_single_child",
    "_lease_op_list",
    "_lease_op_release",
    "_load_cabina_ports",
    "_matches_any_norm_root",
    "_parse_cim_json_rows",
    "_port_in_filter",
    "_print_cleanup_text",
    "_process_targets_readonly_online",
    "_read_linux_proc_info",
    "_resolve_effective_strict",
    "_safe_psutil_proc_exe",
    "_scripts_dir",
    "_should_collect_psutil_conn",
    "_terminate_target_pids",
    "_workspace_root",
)

_INTERNAL_PKG_DIR = Path(__file__).resolve().parent
_scripts_dir = _INTERNAL_PKG_DIR.parent.parent
_workspace_root = Path(resolve_facade_workspace_root(str(_scripts_dir / "__init__.py")))
DEV_PROCESS_KEYWORDS: Tuple[str, ...] = (
    "python",
    "uvicorn",
    "fastapi",
    "flask",
    "node",
    "vite",
    "next",
    "gunicorn",
)
_FACADE_MOD_NAMES: Tuple[str, ...] = (
    "safe_cleanup_dev_servers",
    "scripts.safe_cleanup_dev_servers",
)


def _load_cabina_ports(ws_root: Optional[Path] = None) -> Tuple[int, ...]:
    """
    Legge le porte dev da sibling NK_Cabina/cabina.json con fallback fail-safe (8001, 8002, 8007).
    """
    base = Path(ws_root).resolve() if ws_root is not None else _workspace_root
    cab_cfg = base.parent / "NK_Cabina" / "cabina.json"
    if cab_cfg.is_file():
        try:
            repos = json.loads(cab_cfg.read_text(encoding="utf-8-sig")).get("repos", [])
            ports = tuple(
                dict.fromkeys(
                    int(r["port"])
                    for r in repos
                    if isinstance(r, dict)
                    and not isinstance(r.get("port"), bool)
                    and isinstance(r.get("port"), int)
                    and 1024 <= int(r["port"]) <= 65535
                )
            )
            if ports:
                return ports
        except (OSError, ValueError, TypeError):
            pass
    return (8001, 8002, 8007)


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.facade_boot.resolve_facade_attr."""
    return resolve_facade_attr(_FACADE_MOD_NAMES, attr_name, default)


def _append_valid_port(parsed: List[int], val: int) -> bool:
    if not (1 <= val <= 65535):
        return False
    if val not in parsed:
        parsed.append(val)
    return True


def _coerce_port_item(item: Any, strict: bool) -> Optional[int]:
    if isinstance(item, bool):
        val = None
    elif isinstance(item, str):
        tok = item.strip()
        val = int(tok) if tok.isdigit() else None
    else:
        try:
            val = int(item)
        except (TypeError, ValueError):
            val = None
    if val is not None and 1024 <= val <= 65535:
        return val
    if strict:
        raise ValueError(f"Porta non valida in --ports: {item!r}")
    return None


def _is_subpath_str(candidate_norm: str, root_norm: str) -> bool:
    """Verifica con confine di directory esatto che candidate_norm risieda sotto root_norm."""
    if not candidate_norm or not root_norm:
        return False
    base = root_norm.rstrip("\\")
    return candidate_norm == base or candidate_norm.startswith(base + "\\")


def _cmd_mentions_norm_root(cmd_norm: str, norm_r: str) -> bool:
    """Verifica con confini di token e path che cmd_norm referenzi esattamente norm_r."""
    if not norm_r or not cmd_norm:
        return False
    return bool(
        re.search(r'(?:^|[\s"\'=;,])' + re.escape(norm_r) + r'(?:$|[\s"\'\\/,;:])', cmd_norm)
    )


def _parse_cim_json_rows(raw_stdout: str) -> Dict[int, Tuple[str, str, str]]:
    """Converte l'output JSON di Get-CimInstance in mappa {pid: (name, cmdline, exe)}."""
    info_map: Dict[int, Tuple[str, str, str]] = {}
    parsed = json.loads(raw_stdout)
    rows = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_pid = row.get("ProcessId")
        if isinstance(raw_pid, int) and not isinstance(raw_pid, bool):
            info_map[raw_pid] = (
                str(row.get("Name") or "").lower(),
                str(row.get("CommandLine") or "").lower(),
                str(row.get("ExecutablePath") or "").lower(),
            )
    return info_map


def _iter_external_workspace_norms(effective_ws: Path, *, include_locale: bool = True) -> List[str]:
    """Normalizza le root esterne (NK_External_Projects e opzionale NK Proget/Locale) escludendo
    Online.
    """
    ext_cand = (
        effective_ws / "NK_External_Projects"
        if (effective_ws / "NK_External_Projects").exists()
        else effective_ws.parent / "NK_External_Projects"
    )
    raw_roots: List[Path] = [ext_cand]
    if include_locale:
        locale_root, _ = resolve_nk_proget_roots(effective_ws)
        if locale_root is not None:
            raw_roots.append(locale_root)
    return [
        os.path.realpath(str(c)).lower().replace("/", "\\").rstrip("\\")
        for c in raw_roots
        if not is_nk_proget_online_path(c)
    ]


def _process_targets_readonly_online(proc_cwd: str, exe_norm: str, cmd_norm: str) -> bool:
    """Verifica se il processo appartiene al mirror protetto NK Proget/Online."""
    return (
        is_nk_proget_online_path(proc_cwd)
        or is_nk_proget_online_path(exe_norm)
        or cmd_mentions_nk_proget_online(cmd_norm)
    )


def _matches_any_norm_root(
    proc_cwd: str, exe_norm: str, cmd_norm: str, norm_roots: Sequence[str]
) -> bool:
    """Verifica la corrispondenza su almeno una root consentita escludendo NK Proget/Online."""
    if _process_targets_readonly_online(proc_cwd, exe_norm, cmd_norm):
        return False
    return any(
        _is_subpath_str(proc_cwd, r)
        or _is_subpath_str(exe_norm, r)
        or _cmd_mentions_norm_root(cmd_norm, r)
        for r in norm_roots
    )


def _safe_psutil_proc_exe(proc: Any) -> str:
    """Legge proc.exe() in sicurezza gestendo accessi negati o processi terminati."""
    try:
        return str(proc.exe() or "")
    except Exception:
        return ""


def _read_linux_proc_info(pid: int) -> Optional[Tuple[str, str, str, str]]:
    """Legge (proc_name, cmdline, cwd, exe) da /proc/<pid> su sistemi Linux/POSIX."""
    proc_dir = Path(f"/proc/{pid}")
    if not proc_dir.is_dir():
        return None
    try:
        cmd_raw = (
            (proc_dir / "cmdline")
            .read_bytes()
            .replace(b"\x00", b" ")
            .decode("utf-8", errors="replace")
            .lower()
        )
        cwd_str = os.path.realpath(str(proc_dir / "cwd")).lower().replace("/", "\\").rstrip("\\")
        exe_str = os.path.realpath(str(proc_dir / "exe"))
        return os.path.basename(exe_str).lower(), cmd_raw, cwd_str, exe_str
    except OSError:
        return None


def _call_target_fn(target_fn: Any, pid: int, resolved_ws: Path, strict_scope: bool) -> bool:
    """Invoca il predicato target gestendo eventuali firme stub senza strict_scope."""
    if strict_scope:
        try:
            return bool(target_fn(pid, resolved_ws, strict_scope=True))
        except TypeError:
            pass
    return bool(target_fn(pid, resolved_ws))


def _port_in_filter(
    port_num: int, port_range: Optional[Tuple[int, int]], port_set: Optional[Set[int]]
) -> bool:
    if port_set is not None:
        return port_num in port_set
    return bool(port_range is not None and port_range[0] <= port_num <= port_range[1])


def _should_collect_psutil_conn(
    conn: Any,
    ps_mod: Any,
    current_pid: int,
    skip_pids: Set[int],
    skip_ports: Set[int],
    port_range: Optional[Tuple[int, int]],
    port_set: Optional[Set[int]],
) -> Optional[int]:
    if conn.status != ps_mod.CONN_LISTEN or not conn.laddr or not conn.pid:
        return None
    p_num, c_pid = int(conn.laddr.port), int(conn.pid)
    if (
        c_pid == current_pid
        or c_pid in skip_pids
        or p_num in skip_ports
        or not _port_in_filter(p_num, port_range, port_set)
    ):
        return None
    return c_pid


def _collect_psutil_pids(
    ps_mod: Any,
    target_fn: Any,
    resolved_ws: Path,
    strict_scope: bool,
    port_range: Optional[Tuple[int, int]],
    port_set: Optional[Set[int]],
    leased_pids: Optional[Set[int]] = None,
    leased_ports: Optional[Set[int]] = None,
) -> Set[int]:
    pids: Set[int] = set()
    current_pid, skip_pids, skip_ports = os.getpid(), leased_pids or set(), leased_ports or set()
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
    effective_ports: Sequence[int], pids_to_kill: Set[int], terminated: Sequence[int], dry_run: bool
) -> None:
    print("=" * 70)
    print("BONIFICA SERVER DI SVILUPPO E PREVENZIONE LOCK FILE WINDOWS")
    print("=" * 70)
    ports_str = ", ".join(str(p) for p in effective_ports)
    if not pids_to_kill:
        print(f"Nessun server attivo rilevato sulle porte target ({ports_str}).")
    elif dry_run:
        print(f"[DRY-RUN] Rilevati {len(pids_to_kill)} processi server: {list(pids_to_kill)}")
    else:
        print(f"Rilevati {len(pids_to_kill)} processi server da terminare: {list(pids_to_kill)}")
        for pid in pids_to_kill:
            print(f"  PID {pid}: {'TERMINATO' if pid in terminated else 'ERRORE'}")
    print("=" * 70)


def _resolve_effective_strict(
    workspace_root: Optional[Path | str], lane_id: Optional[str], strict_scope: Optional[bool]
) -> bool:
    return (
        bool(strict_scope)
        if strict_scope is not None
        else (workspace_root is not None or lane_id is not None)
    )


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI per safe_cleanup_dev_servers."""
    p = argparse.ArgumentParser(description="Bonifica sicura dei server di sviluppo NK Hub")
    for flag, kw in (
        (
            "--workspace-root",
            {"type": str, "default": None, "help": "Directory radice del workspace target"},
        ),
        ("--lane-id", {"type": str, "default": None, "help": "ID lane corrente da bonificare"}),
        (
            "--lease-op",
            {"choices": ("register", "release", "list"), "default": None, "help": "Op lease"},
        ),
        (
            "--pid",
            {"type": int, "default": None, "help": "PID processo target per --lease-op register"},
        ),
        (
            "--strict-scope",
            {"action": "store_true", "help": "Limita la bonifica al solo workspace-root"},
        ),
        (
            "--ports",
            {
                "type": str,
                "default": None,
                "help": "Elenco porte separate da virgola da bonificare",
            },
        ),
        ("--dry-run", {"action": "store_true", "help": "Elenca i PID rilevati senza terminarli"}),
        ("--json", {"action": "store_true", "help": "Stampa il risultato in formato JSON"}),
    ):
        p.add_argument(flag, **kw)
    return p


def _kill_single_child(child: Any) -> None:
    """Termina un singolo processo figlio psutil registrando eventuali errori."""
    if not callable(child_kill := getattr(child, "kill", None)):
        return
    try:
        child_kill()
    except Exception as exc:
        print(f"Avviso durante terminazione processo figlio: {exc}", file=sys.stderr)


def _kill_psutil_tree(ps_mod: Any, pid: int) -> bool:
    """Termina un processo POSIX e i suoi figli tramite psutil se disponibile."""
    try:
        parent = ps_mod.Process(pid)
        children_fn, kill_fn = getattr(parent, "children", None), getattr(parent, "kill", None)
        if not (callable(children_fn) and callable(kill_fn)):
            return False
        for child in children_fn(recursive=True):
            _kill_single_child(child)
        kill_fn()
        return True
    except Exception as exc:
        print(f"Avviso fallback psutil per PID {pid}: {exc}", file=sys.stderr)
        return False


def _lease_op_release(args: argparse.Namespace, resolved_ws: Path) -> Dict[str, Any]:
    lane = getattr(args, "lane_id", None) or "default"
    target_lane = str(lane).strip().lower()
    released = [
        str(r["lease_id"])
        for r in list_active_leases(resolved_ws, prune_dead=True)
        if str(r.get("lane_id") or "").strip().lower() == target_lane
        and release_runtime_lease(str(r["lease_id"]))
    ]
    return {
        "status": "OK",
        "lease_op": "release",
        "workspace_root": str(resolved_ws),
        "lane_id": lane,
        "released_count": len(released),
        "released_lease_ids": released,
    }


def _lease_op_list(args: argparse.Namespace, resolved_ws: Path) -> Dict[str, Any]:
    items = list_active_leases(resolved_ws if args.workspace_root else None, prune_dead=True)
    if lane := getattr(args, "lane_id", None):
        lane_low = str(lane).strip().lower()
        items = [r for r in items if str(r.get("lane_id") or "").strip().lower() == lane_low]
    return {"status": "OK", "lease_op": "list", "count": len(items), "leases": items}
