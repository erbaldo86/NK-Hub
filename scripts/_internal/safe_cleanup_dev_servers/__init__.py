# -*- coding: utf-8 -*-
"""Scansione porte TCP netstat/CIM, filtro processi workspace, terminazione PID tree, lease e CLI per safe_cleanup_dev_servers."""

from __future__ import annotations

import argparse, contextvars, json, os, pkgutil, re, signal, subprocess, sys, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_common import resolve_facade_attr, resolve_facade_workspace_root
from _internal.nk_common.lane_leases import (
    get_active_leased_pids_and_ports, get_protected_leased_pids, list_active_leases,
    register_runtime_lease, release_runtime_lease,
)
from _internal.nk_common.paths import (
    cmd_mentions_nk_proget_online, is_nk_proget_online_path, reconfigure_streams, resolve_nk_proget_roots,
)

__path__ = pkgutil.extend_path(__path__, __name__)

__all__ = (
    "DEV_PROCESS_KEYWORDS", "TARGET_PORTS", "_CIM_BATCH_CACHE", "_FACADE_MOD_NAMES",
    "_HAS_PSUTIL", "_INTERNAL_PKG_DIR", "_append_valid_port", "_build_cli_parser", "_call_netstat_scan",
    "_call_target_fn", "_cmd_mentions_norm_root", "_collect_psutil_pids", "_execute_cleanup_plan",
    "_facade_attr", "_filter_candidate_pids", "_format_cleanup_json", "_invoke_get_pids", "_is_subpath_str",
    "_iter_external_workspace_norms", "_lease_op_list", "_lease_op_register", "_lease_op_release",
    "_matches_any_norm_root", "_matches_workspace_paths", "_parse_cim_json_rows", "_parse_scan_line_pairs",
    "_pick_cleanup_hook", "_port_in_filter", "_print_cleanup_text", "_process_targets_readonly_online",
    "_query_win32_cim_processes", "_read_linux_proc_info", "_resolve_cleanup_ws", "_resolve_effective_strict",
    "_run_lease_op_cli", "_safe_psutil_proc_exe", "_scan_netstat_listening_pids", "_scan_ports_compat",
    "_scripts_dir", "_should_collect_psutil_conn", "_terminate_target_pids", "_workspace_root",
    "get_pids_listening_on_ports", "is_target_workspace_process", "kill_pid_tree", "main", "os",
    "parse_ports_arg", "psutil", "run_cleanup", "subprocess", "time", "_load_cabina_ports",
)


def _load_cabina_ports(ws_root: Optional[Path] = None) -> Tuple[int, ...]:
    """Legge le porte dev da sibling NK_Cabina/cabina.json con fallback fail-safe (8001, 8002, 8007)."""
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


_INTERNAL_PKG_DIR = Path(__file__).resolve().parent
_scripts_dir = _INTERNAL_PKG_DIR.parent.parent
_workspace_root = Path(resolve_facade_workspace_root(str(_scripts_dir / "__init__.py")))
TARGET_PORTS: List[int] = list(dict.fromkeys([8000, 8080, 5000, 3000, 8018, 8090, *_load_cabina_ports(_workspace_root)]))
DEV_PROCESS_KEYWORDS: Tuple[str, ...] = ("python", "uvicorn", "fastapi", "flask", "node", "vite", "next", "gunicorn")
_FACADE_MOD_NAMES: Tuple[str, ...] = ("safe_cleanup_dev_servers", "scripts.safe_cleanup_dev_servers")

try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    psutil = None
    _HAS_PSUTIL = False

reconfigure_streams()
_CIM_BATCH_CACHE: contextvars.ContextVar[Optional[Dict[int, Tuple[str, str, str]]]] = contextvars.ContextVar("_cim_batch_cache", default=None)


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

def _collect_parsed_ports(ports_arg: Sequence[int] | str, strict: bool) -> List[int]:
    if isinstance(ports_arg, str) and strict and not ports_arg.strip():
        raise ValueError("Parametro --ports vuoto non valido.")
    items: Sequence[Any] = ports_arg.split(",") if isinstance(ports_arg, str) else ports_arg
    parsed: List[int] = []
    for item in items:
        if (val := _coerce_port_item(item, strict)) is not None:
            _append_valid_port(parsed, val)
    if strict and not parsed:
        raise ValueError(f"Nessuna porta valida in --ports: {ports_arg!r}")
    return parsed or list(TARGET_PORTS)

def parse_ports_arg(ports_arg: Optional[Sequence[int] | str] = None, *, strict: bool = False) -> List[int]:
    """Analizza il parametro --ports restituendo la lista di porte valida (fail-closed se strict=True)."""
    return list(TARGET_PORTS) if ports_arg is None else _collect_parsed_ports(ports_arg, strict)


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
    return bool(re.search(r'(?:^|[\s"\'=;,])' + re.escape(norm_r) + r'(?:$|[\s"\'\\/,;:])', cmd_norm))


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
                str(row.get("Name") or "").lower(), str(row.get("CommandLine") or "").lower(),
                str(row.get("ExecutablePath") or "").lower(),
            )
    return info_map


def _iter_external_workspace_norms(effective_ws: Path, *, include_locale: bool = True) -> List[str]:
    """Normalizza le root esterne (NK_External_Projects e opzionale NK Proget/Locale) escludendo Online."""
    ext_cand = effective_ws / "NK_External_Projects" if (effective_ws / "NK_External_Projects").exists() else effective_ws.parent / "NK_External_Projects"
    raw_roots: List[Path] = [ext_cand]
    if include_locale:
        locale_root, _ = resolve_nk_proget_roots(effective_ws)
        if locale_root is not None:
            raw_roots.append(locale_root)
    return [os.path.realpath(str(c)).lower().replace("/", "\\").rstrip("\\") for c in raw_roots if not is_nk_proget_online_path(c)]


def _process_targets_readonly_online(proc_cwd: str, exe_norm: str, cmd_norm: str) -> bool:
    """Verifica se il processo appartiene al mirror protetto NK Proget/Online."""
    return is_nk_proget_online_path(proc_cwd) or is_nk_proget_online_path(exe_norm) or cmd_mentions_nk_proget_online(cmd_norm)


def _matches_any_norm_root(proc_cwd: str, exe_norm: str, cmd_norm: str, norm_roots: Sequence[str]) -> bool:
    """Verifica la corrispondenza su almeno una root consentita escludendo NK Proget/Online."""
    if _process_targets_readonly_online(proc_cwd, exe_norm, cmd_norm):
        return False
    return any(_is_subpath_str(proc_cwd, r) or _is_subpath_str(exe_norm, r) or _cmd_mentions_norm_root(cmd_norm, r) for r in norm_roots)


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
        cmd_raw = (proc_dir / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace").lower()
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


def _parse_scan_line_pairs(line: str) -> List[Tuple[int, int]]:
    """Estrae coppie (port, pid) da una riga netstat LISTENING o ss LISTEN."""
    pairs: List[Tuple[int, int]] = []
    if "LISTENING" in line:
        parts = line.split()
        if len(parts) >= 5 and ":" in parts[1]:
            try:
                pairs.append((int(parts[1].rsplit(":", 1)[1]), int(parts[-1])))
            except ValueError:
                return []
    elif line.startswith("LISTEN"):
        parts = line.split()
        if len(parts) >= 4 and ":" in parts[3]:
            try:
                port_num = int(parts[3].replace("[", "").replace("]", "").rsplit(":", 1)[1])
            except ValueError:
                return []
            for pid_txt in re.findall(r"pid=(\d+)", line):
                pairs.append((port_num, int(pid_txt)))
    return pairs


def _query_win32_cim_processes(pids: Sequence[int]) -> Dict[int, Tuple[str, str, str]]:
    """Interroga Win32_Process via PowerShell CIM restituendo {pid: (name, cmdline, exe)}."""
    clean_pids = sorted({int(p) for p in pids if isinstance(p, int) and p > 0})
    sys_mod = _facade_attr("sys", sys)
    if sys_mod.platform != "win32" or not clean_pids:
        return {}
    filter_expr = " OR ".join(f"ProcessId={p}" for p in clean_pids)
    ps_cmd = f'Get-CimInstance Win32_Process -Filter "{filter_expr}" | Select-Object ProcessId,Name,CommandLine,ExecutablePath | ConvertTo-Json -Compress'
    try:
        res = _facade_attr("subprocess", subprocess).run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3.0, shell=False)
        return _parse_cim_json_rows(res.stdout) if res.returncode == 0 and res.stdout.strip() else {}
    except Exception:
        return {}

def _matches_workspace_paths(
    proc_name: str, cmdline_str: str, proc_cwd: str, proc_exe: str, workspace_root: Optional[Path | str],
    *, strict_scope: bool = False, include_external_locale: bool = False,
) -> bool:
    """Applica il filtro fail-closed su binario dev e percorso workspace target (Locale esclusa di default)."""
    if not any(kw in proc_name or kw in cmdline_str for kw in DEV_PROCESS_KEYWORDS):
        return False
    default_ws = Path(_facade_attr("_workspace_root", _workspace_root))
    effective_ws = Path(workspace_root).resolve() if workspace_root is not None else default_ws.resolve()
    ws_norm = os.path.realpath(str(effective_ws)).lower().replace("/", "\\").rstrip("\\")
    exe_norm = os.path.realpath(proc_exe).lower().replace("/", "\\").rstrip("\\") if proc_exe else ""
    if _matches_any_norm_root(proc_cwd, exe_norm, cmdline_str.replace("/", "\\"), (ws_norm,)):
        return True
    if not strict_scope and (workspace_root is None or effective_ws == default_ws.resolve()):
        ext_norms = _iter_external_workspace_norms(effective_ws, include_locale=include_external_locale)
        return _matches_any_norm_root(proc_cwd, exe_norm, cmdline_str.replace("/", "\\"), ext_norms)
    return False


def is_target_workspace_process(pid: int, workspace_root: Optional[Path | str] = None, *, strict_scope: bool = False) -> bool:
    """Verifica fail-closed se il processo appartiene al workspace target o a progetti esterni."""
    if pid <= 0 or pid in (os.getpid(), os.getppid()):
        return False
    has_ps, ps_mod, sys_mod = bool(_facade_attr("_HAS_PSUTIL", _HAS_PSUTIL)), _facade_attr("psutil", psutil), _facade_attr("sys", sys)
    if not has_ps or ps_mod is None:
        if sys_mod.platform != "win32":
            if (proc_info := _read_linux_proc_info(pid)) is None:
                return False
            return _matches_workspace_paths(*proc_info, workspace_root, strict_scope=strict_scope)
        batch_cache = _CIM_BATCH_CACHE.get()
        entry = batch_cache.get(pid) if batch_cache is not None else _facade_attr("_query_win32_cim_processes", _query_win32_cim_processes)([pid]).get(pid)
        if entry is None:
            return False
        return _matches_workspace_paths(entry[0], entry[1], "", entry[2], workspace_root, strict_scope=strict_scope)
    try:
        proc = ps_mod.Process(pid)
        proc_name, cmdline_str = (proc.name() or "").lower(), " ".join(proc.cmdline() or []).lower()
        try:
            proc_cwd = os.path.realpath(str(proc.cwd())).lower().replace("/", "\\").rstrip("\\")
        except Exception:
            proc_cwd = ""
        return _matches_workspace_paths(proc_name, cmdline_str, proc_cwd, _safe_psutil_proc_exe(proc), workspace_root, strict_scope=strict_scope)
    except Exception:
        return False


def _filter_candidate_pids(candidate_pids: Set[int], resolved_ws: Path, strict_scope: bool, sys_mod: Any) -> Set[int]:
    pids: Set[int] = set()
    if not candidate_pids:
        return pids
    has_ps, ps_mod = bool(_facade_attr("_HAS_PSUTIL", _HAS_PSUTIL)), _facade_attr("psutil", psutil)
    target_fn = _facade_attr("is_target_workspace_process", is_target_workspace_process)
    if (not has_ps or ps_mod is None) and sys_mod.platform == "win32":
        token = _CIM_BATCH_CACHE.set(_facade_attr("_query_win32_cim_processes", _query_win32_cim_processes)(sorted(candidate_pids)))
        try:
            return {pid for pid in candidate_pids if _call_target_fn(target_fn, pid, resolved_ws, strict_scope)}
        finally:
            _CIM_BATCH_CACHE.reset(token)
    return {pid for pid in candidate_pids if _call_target_fn(target_fn, pid, resolved_ws, strict_scope)}


def _scan_netstat_listening_pids(
    *, port_set: Optional[Set[int]] = None, port_range: Optional[Tuple[int, int]] = None,
    workspace_root: Optional[Path | str] = None, strict_scope: bool = False, exclude_lane_id: Optional[str] = None,
    platform_name: Optional[str] = None, run_sub_fn: Any = None,
) -> Set[int]:
    """Scansiona le porte LISTENING tramite netstat o ss con filtro fail-closed e skip lease."""
    current_pid, default_ws = os.getpid(), Path(_facade_attr("_workspace_root", _workspace_root))
    resolved_ws = Path(workspace_root).resolve() if workspace_root is not None else default_ws
    leased_pids, leased_ports = get_active_leased_pids_and_ports(resolved_ws, exclude_lane_id=exclude_lane_id)
    sub_mod, sys_mod = _facade_attr("subprocess", subprocess), _facade_attr("sys", sys)
    eff_plat = platform_name if platform_name is not None else sys_mod.platform
    candidate_pids: Set[int] = set()
    scan_cmd = ["netstat", "-ano"] if eff_plat == "win32" else ["ss", "-ltnp"]
    try:
        if run_sub_fn is not None:
            output = str(run_sub_fn(scan_cmd, timeout=5.0))
        else:
            output = sub_mod.check_output(scan_cmd, shell=False, text=True, encoding="utf-8", errors="replace", stderr=sub_mod.DEVNULL, timeout=5.0)
        for line in output.splitlines():
            for port_num, pid in _parse_scan_line_pairs(line.strip()):
                if pid <= 0 or pid == current_pid or pid in leased_pids or port_num in leased_ports:
                    continue
                if (port_set is not None and port_num not in port_set) or (port_range is not None and not (port_range[0] <= port_num <= port_range[1])):
                    continue
                candidate_pids.add(pid)
    except Exception as exc:
        print(f"Avviso durante la scansione porte: {exc}", file=sys.stderr)
        return set()
    return _filter_candidate_pids(candidate_pids, resolved_ws, strict_scope, sys_mod)


def _port_in_filter(port_num: int, port_range: Optional[Tuple[int, int]], port_set: Optional[Set[int]]) -> bool:
    if port_set is not None:
        return port_num in port_set
    return bool(port_range is not None and port_range[0] <= port_num <= port_range[1])


def _should_collect_psutil_conn(
    conn: Any, ps_mod: Any, current_pid: int, skip_pids: Set[int], skip_ports: Set[int],
    port_range: Optional[Tuple[int, int]], port_set: Optional[Set[int]],
) -> Optional[int]:
    if conn.status != ps_mod.CONN_LISTEN or not conn.laddr or not conn.pid:
        return None
    p_num, c_pid = int(conn.laddr.port), int(conn.pid)
    if c_pid == current_pid or c_pid in skip_pids or p_num in skip_ports or not _port_in_filter(p_num, port_range, port_set):
        return None
    return c_pid


def _collect_psutil_pids(
    ps_mod: Any, target_fn: Any, resolved_ws: Path, strict_scope: bool,
    port_range: Optional[Tuple[int, int]], port_set: Optional[Set[int]],
    leased_pids: Optional[Set[int]] = None, leased_ports: Optional[Set[int]] = None,
) -> Set[int]:
    pids: Set[int] = set()
    current_pid, skip_pids, skip_ports = os.getpid(), leased_pids or set(), leased_ports or set()
    for conn in ps_mod.net_connections(kind="inet"):
        c_pid = _should_collect_psutil_conn(conn, ps_mod, current_pid, skip_pids, skip_ports, port_range, port_set)
        if c_pid is not None and _call_target_fn(target_fn, c_pid, resolved_ws, strict_scope):
            pids.add(c_pid)
    return pids


def _terminate_target_pids(pids_to_kill: Set[int], dry_run: bool, kill_fn: Any, time_mod: Any) -> List[int]:
    if not pids_to_kill or dry_run:
        return []
    terminated = [pid for pid in pids_to_kill if kill_fn(pid)]
    time_mod.sleep(0.3)
    return terminated


def _print_cleanup_text(effective_ports: Sequence[int], pids_to_kill: Set[int], terminated: Sequence[int], dry_run: bool) -> None:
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


def _format_cleanup_json(
    resolved_ws: Path, lane_id: Optional[str], eff_strict: bool, dry_run: bool, effective_ports: Sequence[int],
    pids_to_kill: Set[int], skipped_leased: Sequence[int], skipped_ports: Sequence[int], terminated: Sequence[int],
) -> str:
    """Serializza il report JSON di run_cleanup."""
    return json.dumps({
        "status": "OK", "workspace_root": str(resolved_ws), "lane_id": lane_id, "strict_scope": eff_strict,
        "dry_run": dry_run, "target_ports": list(effective_ports), "detected_pids": sorted(list(pids_to_kill)),
        "skipped_leased_pids": list(skipped_leased), "skipped_leased_ports": list(skipped_ports),
        "terminated_pids": sorted(terminated),
    }, indent=2)

def _resolve_effective_strict(workspace_root: Optional[Path | str], lane_id: Optional[str], strict_scope: Optional[bool]) -> bool:
    return bool(strict_scope) if strict_scope is not None else (workspace_root is not None or lane_id is not None)

def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI per safe_cleanup_dev_servers."""
    p = argparse.ArgumentParser(description="Bonifica sicura dei server di sviluppo NK Hub")
    for flag, kw in (
        ("--workspace-root", {"type": str, "default": None, "help": "Directory radice del workspace target"}),
        ("--lane-id", {"type": str, "default": None, "help": "ID lane corrente da bonificare"}),
        ("--lease-op", {"choices": ("register", "release", "list"), "default": None, "help": "Op lease"}),
        ("--pid", {"type": int, "default": None, "help": "PID processo target per --lease-op register"}),
        ("--strict-scope", {"action": "store_true", "help": "Limita la bonifica al solo workspace-root"}),
        ("--ports", {"type": str, "default": None, "help": "Elenco porte separate da virgola da bonificare"}),
        ("--dry-run", {"action": "store_true", "help": "Elenca i PID rilevati senza terminarli"}),
        ("--json", {"action": "store_true", "help": "Stampa il risultato in formato JSON"}),
    ):
        p.add_argument(flag, **kw)
    return p

def _call_netstat_scan(*, resolved_ws: Path, strict_scope: bool, port_range: Optional[Tuple[int, int]] = None, port_set: Optional[Set[int]] = None, lane_id: Optional[str] = None, platform_name: Optional[str] = None, run_sub_fn: Any = None, netstat_fn: Any = None) -> Set[int]:
    scan_fn = netstat_fn or _facade_attr("_scan_netstat_listening_pids", _scan_netstat_listening_pids)
    kwargs: Dict[str, Any] = {"workspace_root": resolved_ws}
    if port_range is not None:
        kwargs["port_range"] = port_range
    if port_set is not None:
        kwargs["port_set"] = port_set
    if strict_scope:
        kwargs["strict_scope"] = True
    if lane_id is not None:
        kwargs["exclude_lane_id"] = lane_id
    if platform_name is not None:
        kwargs["platform_name"] = platform_name
    if run_sub_fn is not None:
        kwargs["run_sub_fn"] = run_sub_fn
    return scan_fn(**kwargs)

def _scan_ports_compat(*, workspace_root: Optional[Path | str], strict_scope: bool, port_range: Optional[Tuple[int, int]] = None, port_set: Optional[Set[int]] = None, lane_id: Optional[str] = None, psutil_mod: Any = None, platform_name: Optional[str] = None, run_sub_fn: Any = None, netstat_fn: Any = None) -> Set[int]:
    resolved_ws = _resolve_cleanup_ws(workspace_root)
    ps_mod = psutil_mod if psutil_mod is not None else _facade_attr("psutil", psutil)
    has_ps = True if psutil_mod is not None else bool(_facade_attr("_HAS_PSUTIL", _HAS_PSUTIL))
    target_fn = _facade_attr("is_target_workspace_process", is_target_workspace_process)
    if has_ps and ps_mod is not None and netstat_fn is None:
        leased_pids, leased_ports = get_active_leased_pids_and_ports(resolved_ws, exclude_lane_id=lane_id)
        ps_err, ps_acc = getattr(ps_mod, "Error", OSError), getattr(ps_mod, "AccessDenied", OSError)
        try:
            return _collect_psutil_pids(ps_mod, target_fn, resolved_ws, strict_scope, port_range, port_set, leased_pids=leased_pids, leased_ports=leased_ports)
        except (OSError, RuntimeError, AttributeError, KeyError, ps_acc, ps_err):
            pass
    return _call_netstat_scan(resolved_ws=resolved_ws, strict_scope=strict_scope, port_range=port_range, port_set=port_set, lane_id=lane_id, platform_name=platform_name, run_sub_fn=run_sub_fn, netstat_fn=netstat_fn)

def get_pids_listening_on_ports(ports: Sequence[int] = TARGET_PORTS, workspace_root: Optional[Path | str] = None, *, strict_scope: bool = False, lane_id: Optional[str] = None, psutil_mod: Any = None, platform_name: Optional[str] = None, run_sub_fn: Any = None, netstat_fn: Any = None) -> Set[int]:
    """Individua i PID in ascolto sulle porte target filtrati fail-closed per il workspace."""
    return _scan_ports_compat(workspace_root=workspace_root, strict_scope=strict_scope, port_set={int(p) for p in ports}, lane_id=lane_id, psutil_mod=psutil_mod, platform_name=platform_name, run_sub_fn=run_sub_fn, netstat_fn=netstat_fn)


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


def kill_pid_tree(
    pid: int, *, psutil_mod: Any = None, platform_name: Optional[str] = None, run_sub_fn: Any = None,
) -> bool:
    """Termina forzatamente un processo e tutti i suoi figli tramite taskkill o POSIX."""
    if pid <= 0 or pid == os.getpid():
        return False
    sys_mod, sub_mod = _facade_attr("sys", sys), _facade_attr("subprocess", subprocess)
    eff_plat = platform_name if platform_name is not None else sys_mod.platform
    try:
        if eff_plat == "win32":
            cmd = ["taskkill", "/F", "/T", "/PID", str(pid)]
            res = run_sub_fn(cmd, timeout=5.0) if run_sub_fn is not None else sub_mod.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5.0)
            return int(getattr(res, "returncode", res)) == 0
        ps_mod = psutil_mod if psutil_mod is not None else _facade_attr("psutil", psutil)
        if ps_mod is not None and _kill_psutil_tree(ps_mod, pid):
            return True
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        return True
    except Exception as exc:
        print(f"Errore durante la terminazione del PID {pid}: {exc}", file=sys.stderr)
        return False


def _invoke_get_pids(get_pids_fn: Any, ports: Sequence[int], resolved_ws: Path, strict_scope: bool, lane_id: Optional[str] = None) -> Set[int]:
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
    resolved_ws: Path, ports: Optional[Sequence[int] | str], lane_id: Optional[str], eff_strict: bool, dry_run: bool,
) -> Tuple[List[int], Set[int], List[int], List[int], List[int]]:
    parse_fn = _pick_cleanup_hook("parse_ports_arg", parse_ports_arg, _ORIG_PARSE_PORTS)
    get_pids_fn = _pick_cleanup_hook("get_pids_listening_on_ports", get_pids_listening_on_ports, _ORIG_GET_PIDS)
    kill_fn = _pick_cleanup_hook("kill_pid_tree", kill_pid_tree, _ORIG_KILL_PID)
    time_mod = _pick_cleanup_hook("time", time, _ORIG_TIME)
    effective_ports = parse_fn(ports)
    leased_pids, leased_ports = get_active_leased_pids_and_ports(resolved_ws, exclude_lane_id=lane_id)
    if get_protected_leased_pids is not _ORIG_GET_PROTECTED:
        leased_pids = leased_pids | set(get_protected_leased_pids(exclude_lane_id=lane_id, exclude_repo_root=resolved_ws))
    scan_ports, skipped_ports = [p for p in effective_ports if p not in leased_ports], sorted(set(effective_ports) & leased_ports)
    detected_pids = _invoke_get_pids(get_pids_fn, scan_ports, resolved_ws, eff_strict, lane_id=lane_id) if (scan_ports or get_pids_fn is not _ORIG_GET_PIDS) else set()
    skipped_leased, pids_to_kill = sorted(detected_pids & leased_pids), detected_pids - leased_pids
    terminated = _terminate_target_pids(pids_to_kill, dry_run, kill_fn, time_mod)
    return effective_ports, pids_to_kill, skipped_leased, skipped_ports, terminated


def run_cleanup(
    workspace_root: Optional[Path | str] = None, dry_run: bool = False, as_json: bool = False,
    ports: Optional[Sequence[int] | str] = None, *, lane_id: Optional[str] = None, strict_scope: bool = None,  # type: ignore[assignment]
) -> int:
    """Esegue la bonifica fail-closed dei server workspace rispettando i lease di altre lane."""
    eff_strict, resolved_ws = _resolve_effective_strict(workspace_root, lane_id, strict_scope), _resolve_cleanup_ws(workspace_root)
    effective_ports, pids_to_kill, skipped_leased, skipped_ports, terminated = _execute_cleanup_plan(resolved_ws, ports, lane_id, eff_strict, dry_run)
    if as_json:
        print(_format_cleanup_json(resolved_ws, lane_id, eff_strict, dry_run, effective_ports, pids_to_kill, skipped_leased, skipped_ports, terminated))
        return 0
    _print_cleanup_text(effective_ports, pids_to_kill, terminated, dry_run)
    return 0


def _lease_op_register(args: argparse.Namespace, resolved_ws: Path) -> Dict[str, Any]:
    lane = getattr(args, "lane_id", None) or "default"
    reg_ports = parse_ports_arg(args.ports, strict=True) if args.ports is not None else []
    target_pid = int(args.pid) if getattr(args, "pid", None) is not None else None
    return {"status": "OK", "lease_op": "register", "lease": register_runtime_lease(resolved_ws, lane_id=lane, pid=target_pid, ports=reg_ports)}


def _lease_op_release(args: argparse.Namespace, resolved_ws: Path) -> Dict[str, Any]:
    lane = getattr(args, "lane_id", None) or "default"
    target_lane = str(lane).strip().lower()
    released = [str(r["lease_id"]) for r in list_active_leases(resolved_ws, prune_dead=True) if str(r.get("lane_id") or "").strip().lower() == target_lane and release_runtime_lease(str(r["lease_id"]))]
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
    print(json.dumps(_LEASE_OP_HANDLERS[op](args, resolved_ws), indent=2) if args.json else f"[LEASE-{op.upper()}] OK")
    return 0


def _validate_cli_ports(ports_arg: Any, as_json: bool) -> bool:
    if ports_arg is None:
        return True
    try:
        parse_ports_arg(ports_arg, strict=True)
        return True
    except ValueError as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)}, indent=2) if as_json else f"[ERROR] {exc}", file=sys.stdout if as_json else sys.stderr)
        return False


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per la bonifica sicura dei server di sviluppo."""
    args = _build_cli_parser().parse_args(argv)
    if not _validate_cli_ports(args.ports, bool(args.json)):
        return 2
    if getattr(args, "lease_op", None):
        return _run_lease_op_cli(args, _resolve_cleanup_ws(args.workspace_root))
    run_fn = _facade_attr("run_cleanup", run_cleanup)
    extra_kw: Dict[str, Any] = {k: v for k, v in (("lane_id", getattr(args, "lane_id", None)), ("strict_scope", True if getattr(args, "strict_scope", False) else None)) if v is not None}
    return run_fn(workspace_root=args.workspace_root, dry_run=args.dry_run, as_json=args.json, ports=args.ports, **extra_kw)


_ORIG_PARSE_PORTS = parse_ports_arg
_ORIG_GET_PIDS = get_pids_listening_on_ports
_ORIG_KILL_PID = kill_pid_tree
_ORIG_TIME = time
_ORIG_GET_PROTECTED = get_protected_leased_pids
