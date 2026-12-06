# -*- coding: utf-8 -*-
"""Helper pure-stdlib per normalizzazione comandi, argv no-shell, env, Grid TIA e CLI parser di platform_runner."""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

_UNQUOTED_SHELL_METACHARS = frozenset({"&", "|", ";", ">", "<", "`", "\n", "\r", "\x00"})
_BATCH_ARG_METACHARS = frozenset({"&", "|", ">", "<", "`", "\n", "\r", "\x00"})


def _normalize_python_command(cmd: Union[str, Sequence[str]]) -> Union[str, List[str]]:
    """Aggiunge il flag -u alle invocazioni Python sia in formato lista sia stringa."""
    if isinstance(cmd, (list, tuple)):
        cmd_list = list(cmd)
        if len(cmd_list) > 0 and ("python" in str(cmd_list[0]).lower() or str(cmd_list[0]) == sys.executable):
            if "-u" not in cmd_list[1:3]:
                cmd_list.insert(1, "-u")
        elif len(cmd_list) > 0 and str(cmd_list[0]).lower() == "pytest":
            cmd_list = [sys.executable, "-u", "-m", "pytest"] + cmd_list[1:]
        return cmd_list
    if isinstance(cmd, str):
        clean = cmd.strip()
        if clean == "pytest" or clean.startswith("pytest "):
            return f'"{sys.executable}" -u -m pytest {clean[6:].strip()}'.strip()
        exe_escaped = re.escape(sys.executable)
        pattern = rf'^("{exe_escaped}"|{exe_escaped}|python3(?:\.exe)?|python(?:\.exe)?)\s+(?!-u\b)(.+)$'
        match = re.match(pattern, clean, flags=re.IGNORECASE)
        if match:
            return f"{match.group(1)} -u {match.group(2)}"
    return cmd


def _advance_quoted_char(
    cmd_str: str, i: int, n: int, quote_char: str, buf: List[str]
) -> Tuple[int, Optional[str]]:
    """Consuma un carattere in sezione quotata gestendo escape \" e chiusura quote."""
    ch = cmd_str[i]
    if ch == "\\" and quote_char == '"' and (i + 1) < n and cmd_str[i + 1] == '"':
        buf.append('"')
        return i + 2, quote_char
    if ch == quote_char:
        return i + 1, None
    buf.append(ch)
    return i + 1, quote_char


def _tokenize_command_no_shell(cmd_str: str) -> List[str]:
    """Suddivide una stringa comando senza shell preservando percorsi Windows, parentesi e .exe."""
    if "\x00" in cmd_str:
        raise ValueError("Null byte rilevato nel comando.")
    tokens: List[str] = []
    buf: List[str] = []
    quote_char: Optional[str] = None
    in_token, i, n = False, 0, len(cmd_str)
    while i < n:
        ch = cmd_str[i]
        if quote_char is not None:
            i, quote_char = _advance_quoted_char(cmd_str, i, n, quote_char, buf)
            continue
        if ch in ('"', "'"):
            quote_char, in_token, i = ch, True, i + 1
            continue
        if ch in _UNQUOTED_SHELL_METACHARS:
            raise ValueError(f"Metacarattere shell non quotato vietato ({ch!r}) con use_shell=False.")
        if ch == "$" and (i + 1) < n and cmd_str[i + 1] == "(":
            raise ValueError("Sostituzione comando '$()' vietata con use_shell=False.")
        if ch.isspace():
            if in_token:
                tokens.append("".join(buf))
                buf.clear()
                in_token = False
            i += 1
            continue
        in_token = True
        buf.append(ch)
        i += 1
    if quote_char is not None:
        raise ValueError("Virgolette non bilanciate nella stringa comando.")
    if in_token:
        tokens.append("".join(buf))
    return tokens


def _validate_argv_safety(argv: List[str]) -> None:
    """Valida assenza di null byte e metacaratteri batch negli argomenti."""
    for arg in argv[1:]:
        if "\x00" in arg:
            raise ValueError("Null byte vietato negli argomenti del comando.")
    if argv[0].lower().endswith((".bat", ".cmd")):
        for arg in argv[1:]:
            if any(mc in arg for mc in _BATCH_ARG_METACHARS):
                raise ValueError("Metacaratteri potenzialmente pericolosi rilevati negli argomenti per script .bat/.cmd.")


def _prepare_argv_no_shell(normalized_cmd: Union[str, Sequence[str]], run_env: Dict[str, str]) -> List[str]:
    """Valida e risolve l'eseguibile tramite shutil.which senza forzare shell=True su .bat/.cmd."""
    argv = _tokenize_command_no_shell(normalized_cmd) if isinstance(normalized_cmd, str) else [str(part) for part in normalized_cmd]
    if not argv or not argv[0].strip():
        raise ValueError("Comando vuoto non valido.")
    exe = argv[0]
    if any(c in exe for c in ("\x00", "\n", "\r")):
        raise ValueError("Caratteri di controllo vietati in cmd[0].")
    if not Path(exe).is_file():
        if resolved_exe := shutil.which(exe, path=run_env.get("PATH")):
            argv[0] = resolved_exe
    _validate_argv_safety(argv)
    return argv


def _decode_stream_output(raw: Union[str, bytes, None]) -> str:
    """Decodifica lo stream stdout/stderr in stringa UTF-8."""
    if isinstance(raw, str):
        return raw
    return raw.decode("utf-8", errors="replace") if raw else ""


def _build_subprocess_env(env: Optional[Dict[str, str]], replace_env: bool) -> Dict[str, str]:
    """Costruisce l'ambiente del sottoprocesso preservando o sostituendo os.environ."""
    if replace_env and env is not None:
        run_env = dict(env)
    else:
        run_env = dict(os.environ)
        if env is not None:
            run_env.update(env)
    run_env["PYTHONIOENCODING"] = "utf-8"
    run_env["PYTHONUTF8"] = "1"
    run_env["PYTHONUNBUFFERED"] = "1"
    return run_env


def _build_shell_command_target(normalized_cmd: Union[str, Sequence[str]]) -> str:
    """Costruisce e valida la stringa comando per esecuzioni con use_shell=True."""
    if isinstance(normalized_cmd, str):
        raw_shell_str = normalized_cmd
    elif sys.platform == "win32":
        raw_shell_str = subprocess.list2cmdline([str(x) for x in normalized_cmd])
    else:
        raw_shell_str = shlex.join([str(x) for x in normalized_cmd])
    if any(c in raw_shell_str for c in ("\x00", "\n", "\r")):
        raise ValueError("Caratteri di controllo vietati in modalita shell.")
    return raw_shell_str


def _resolve_grid_isolated_targets(
    args: object, ws_root: Path, extra_args: Tuple[str, ...]
) -> Tuple[Tuple[str, ...], Optional[dict]]:
    """Risolve i target tramite Grid TIA se --grid-tier o --full-grid sono attivi."""
    full_grid = bool(getattr(args, "full_grid", False))
    grid_tier = getattr(args, "grid_tier", None) or ("T3" if full_grid else None)
    if not grid_tier:
        return tuple(getattr(args, "targets", None) or ("tests",)), None
    if any(a == "-k" or a.startswith("-k") or a == "--deselect" or a.startswith("--deselect=") for a in extra_args):
        raise ValueError("Parametri -k/--deselect vietati con --grid-tier / --full-grid (deselection=0 obbligatorio).")
    from _internal.nk_common.grid_tia import select_grid_targets
    plan = select_grid_targets(
        ws_root, list(getattr(args, "changed", None) or ()),
        tier=grid_tier, lane_id=getattr(args, "lane_id", None), include_stress=(grid_tier == "T3" and full_grid),
    )
    return plan.target_test_files, plan.model_dump()


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser argparse per la CLI di platform_runner."""
    parser = argparse.ArgumentParser(description="NK Hub Generation Universal Platform Runner 1.0.0-Generation")
    parser.add_argument("--cmd", type=str, required=False, default=None, help="Comando da eseguire in ambiente UTF-8 unbuffered")
    parser.add_argument("--cwd", type=str, default=None, help="Cartella di lavoro opzionale")
    parser.add_argument("--timeout", type=float, default=None, help="Timeout di esecuzione in secondi")
    parser.add_argument("--no-capture", action="store_true", help="Disabilita la cattura di stdout e stderr")
    parser.add_argument("--pytest-isolated", action="store_true", help="Esegue pytest in mirror NVMe detached su TEMP")
    parser.add_argument("--targets", nargs="+", default=["tests"], help="Percorsi target pytest da eseguire in isolamento")
    parser.add_argument("--grid-tier", choices=("T1", "T2", "T3"), default=None, help="Selezione selettiva Grid TIA T1/T2/T3")
    parser.add_argument("--changed", nargs="*", default=None, help="Percorsi modificati per calcolo Grid TIA")
    parser.add_argument("--full-grid", action="store_true", help="Forza esecuzione di tutte le 7 griglie + stress T3")
    parser.add_argument("--workspace-root", type=str, default=None, help="Radice del workspace da replicare su NVMe")
    parser.add_argument("--coverage", "--with-coverage", dest="coverage", action="store_true", help="Abilita la raccolta coverage con pytest-cov")
    parser.add_argument("--overlay-staging", action="store_true", help="Sovrappone .staging/ su produzione nel mirror")
    parser.add_argument("--lane-id", type=str, default=None, help="Lane di staging isolata in .staging/lanes/<id>/")
    parser.add_argument("--pytest-args", type=str, default=None, help="Argomenti extra passati a pytest")
    parser.add_argument("--use-evidence-cache", action="store_true", help="Abilita evidence cache HMAC per --pytest-isolated")
    parser.add_argument("--no-cache", action="store_true", help="Disabilita lettura e scrittura evidence cache")
    parser.add_argument("--verify-holdout", action="store_true", help="Verifica holdout disabilitando read/write evidence cache")
    parser.add_argument("--json", action="store_true", help="Stampa il risultato isolato in formato JSON")
    return parser
