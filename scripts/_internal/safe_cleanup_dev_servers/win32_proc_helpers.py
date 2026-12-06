# -*- coding: utf-8 -*-
"""Costanti e helper pure-stdlib per parsing porte, path workspace e output netstat/CIM."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.paths import (
    cmd_mentions_nk_proget_online,
    is_nk_proget_online_path,
    resolve_nk_proget_roots,
)

TARGET_PORTS: List[int] = [8000, 8080, 5000, 3000, 8018, 8090]
PORT_SCAN_RANGE: Tuple[int, int] = (3000, 9999)
DEV_PROCESS_KEYWORDS: Tuple[str, ...] = (
    "python", "uvicorn", "fastapi", "flask",
    "node", "vite", "next", "gunicorn",
)


def _append_valid_port(parsed: List[int], val: int) -> None:
    if 1 <= val <= 65535 and val not in parsed:
        parsed.append(val)


def parse_ports_arg(ports_arg: Optional[Sequence[int] | str] = None) -> List[int]:
    """Analizza il parametro --ports restituendo la lista di porte valida."""
    if ports_arg is None:
        return list(TARGET_PORTS)
    parsed: List[int] = []
    if isinstance(ports_arg, str):
        for raw in ports_arg.split(","):
            tok = raw.strip()
            if tok.isdigit():
                _append_valid_port(parsed, int(tok))
    else:
        for item in ports_arg:
            _append_valid_port(parsed, int(item))
    return parsed if parsed else list(TARGET_PORTS)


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
                str(row.get("Name") or "").lower(),
                str(row.get("CommandLine") or "").lower(),
                str(row.get("ExecutablePath") or "").lower(),
            )
    return info_map


def _iter_external_workspace_norms(effective_ws: Path) -> List[str]:
    """Normalizza le root esterne (NK_External_Projects e NK Proget/Locale) escludendo Online."""
    ext_cand = (
        effective_ws / "NK_External_Projects"
        if (effective_ws / "NK_External_Projects").exists()
        else effective_ws.parent / "NK_External_Projects"
    )
    raw_roots: List[Path] = [ext_cand]
    locale_root, _ = resolve_nk_proget_roots(effective_ws)
    if locale_root is not None:
        raw_roots.append(locale_root)
    norms: List[str] = []
    for cand in raw_roots:
        if not is_nk_proget_online_path(cand):
            norms.append(os.path.realpath(str(cand)).lower().replace("/", "\\").rstrip("\\"))
    return norms


def _process_targets_readonly_online(proc_cwd: str, exe_norm: str, cmd_norm: str) -> bool:
    """Verifica se il processo appartiene al mirror protetto NK Proget/Online."""
    return (
        is_nk_proget_online_path(proc_cwd)
        or is_nk_proget_online_path(exe_norm)
        or cmd_mentions_nk_proget_online(cmd_norm)
    )


def _matches_any_norm_root(
    proc_cwd: str,
    exe_norm: str,
    cmd_norm: str,
    norm_roots: Sequence[str],
) -> bool:
    """Verifica la corrispondenza su almeno una root consentita escludendo NK Proget/Online."""
    if _process_targets_readonly_online(proc_cwd, exe_norm, cmd_norm):
        return False
    for norm_r in norm_roots:
        if _is_subpath_str(proc_cwd, norm_r) or _is_subpath_str(exe_norm, norm_r) or _cmd_mentions_norm_root(cmd_norm, norm_r):
            return True
    return False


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
        proc_name = os.path.basename(exe_str).lower()
        return proc_name, cmd_raw, cwd_str, exe_str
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
            local_tok = parts[3].replace("[", "").replace("]", "")
            try:
                port_num = int(local_tok.rsplit(":", 1)[1])
            except ValueError:
                return []
            for pid_txt in re.findall(r"pid=(\d+)", line):
                pairs.append((port_num, int(pid_txt)))
    return pairs
