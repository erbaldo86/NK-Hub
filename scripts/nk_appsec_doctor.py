#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Read-only diagnostics and optional fail-closed installer for AppSec scanner tools.
"""
Diagnostica RO e installazione guidata opzionale (fail-closed) per scanner AppSec NK Hub.
Modulo: scripts/nk_appsec_doctor.py.
@domain_id: DOM-04
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
if _PROD_SCRIPTS_DIR and _PROD_SCRIPTS_DIR not in sys.path and os.path.isdir(_PROD_SCRIPTS_DIR):
    sys.path.insert(0, _PROD_SCRIPTS_DIR)

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg=None)

from _internal.ast_guard_validator.appsec_engine import (  # noqa: E402
    _OPENGREP_INSTALL_HINT,
    _resolve_opengrep_bin,
    has_installed_wsl_distro,
)
from _internal.nk_common.io import is_reparse_entry  # noqa: E402
from _internal.nk_common.paths import reconfigure_streams as _nk_reconfigure_streams  # noqa: E402

__nk_domain__: str = "DOM-04"
__nk_role__: str = "doctor"
__nk_facade__: str = "nk_appsec_doctor"

_CORE_TOOLS: Tuple[str, ...] = ("bandit", "pip-audit", "gitleaks", "semgrep")
_POLYGLOT_TOOLS: Tuple[str, ...] = ("ruff", "mypy", "eslint", "tsc", "npm")
_PYTHON_USER_TOOLS = frozenset(("bandit", "pip-audit", "ruff", "mypy"))
_ORIG_SHUTIL_WHICH = shutil.which
_INSTALL_TIMEOUT_SEC: float = 120.0

reconfigure_streams = _nk_reconfigure_streams


def _default_is_interactive() -> bool:
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _find_valid_tool_in_dir(raw_dir: str, names: Tuple[str, ...]) -> Optional[str]:
    if not raw_dir or is_reparse_entry(base := Path(raw_dir)):
        return None
    for nm in names:
        cand = base / nm
        if cand.is_file() and not is_reparse_entry(cand):
            return str(cand)
    return None


def _find_user_script_bin(tool: str, eff_os: str) -> Optional[str]:
    if tool not in _PYTHON_USER_TOOLS:
        return None
    scheme = "nt_user" if eff_os == "nt" else "posix_user"
    names = (f"{tool}.exe", tool) if eff_os == "nt" else (tool,)
    exe_dir = Path(sys.executable).resolve().parent
    candidates = [
        sysconfig.get_path("scripts", scheme),
        str(exe_dir / "Scripts" if eff_os == "nt" else exe_dir),
    ]
    for raw_dir in candidates:
        if hit := _find_valid_tool_in_dir(raw_dir, names):
            return hit
    return None


def _probe_wsl_semgrep(wsl_bin: str, run_fn: Callable[..., Any]) -> Optional[str]:
    try:
        proc = run_fn(
            [wsl_bin, "-e", "sh", "-c", 'PATH="$HOME/.local/bin:$PATH" command -v semgrep'],
            capture_output=True,
            timeout=3.0,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if int(getattr(proc, "returncode", 1)) != 0:
        return None
    raw = getattr(proc, "stdout", b"")
    text = (
        raw.decode("utf-8", errors="ignore")
        if isinstance(raw, (bytes, bytearray))
        else str(raw or "")
    )
    if "\x00" in text:
        return None
    first = text.strip().splitlines()[0].strip() if text.strip() else ""
    return first or None


def _probe_semgrep_windows(
    wsl_bin: Optional[str], wsl_available: bool, run_fn: Optional[Callable[..., Any]]
) -> Dict[str, Any]:
    wsl_semgrep = (
        _probe_wsl_semgrep(wsl_bin, run_fn)
        if (wsl_available and wsl_bin and run_fn is not None)
        else None
    )
    if wsl_semgrep:
        return {
            "tool": "semgrep",
            "status": "OK",
            "available": True,
            "path": f"wsl:{wsl_semgrep}",
            "reason": "ok_wsl",
            "wsl_available": True,
        }
    hint = (
        'wsl -e sh -c "pipx install semgrep || pip3 install --user semgrep"'
        if (wsl_available and wsl_bin)
        else (
            "WSL non ha distribuzioni installate (opzionale: wsl --install -d Ubuntu, poi "
            "installa semgrep in WSL)"
        )
    )
    return {
        "tool": "semgrep",
        "status": "TOOL_MISSING",
        "available": False,
        "path": None,
        "reason": "UNSUPPORTED_OS_WINDOWS",
        "wsl_available": wsl_available,
        "install_hint": hint,
    }


def _probe_user_scripts_tool(
    tool: str, which_fn: Callable[[str], Optional[str]], eff_os: str
) -> Optional[str]:
    if which_fn is not _ORIG_SHUTIL_WHICH:
        return None
    if not any(Path(p).is_dir() for p in os.environ.get("PATH", "").split(os.pathsep) if p):
        return None
    return _find_user_script_bin(tool, eff_os)


def _probe_single_tool(
    tool: str,
    which_fn: Callable[[str], Optional[str]],
    eff_os: str,
    wsl_bin: Optional[str],
    wsl_available: bool,
    run_fn: Optional[Callable[..., Any]],
) -> Dict[str, Any]:
    if path := which_fn(tool):
        return {"tool": tool, "status": "OK", "available": True, "path": path, "reason": "ok"}
    if user_path := _probe_user_scripts_tool(tool, which_fn, eff_os):
        return {
            "tool": tool,
            "status": "OK",
            "available": True,
            "path": user_path,
            "reason": "ok_user_scripts_not_in_path",
            "path_warning": str(Path(user_path).parent),
        }
    if tool == "semgrep" and eff_os == "nt":
        return _probe_semgrep_windows(wsl_bin, wsl_available, run_fn)
    return {
        "tool": tool,
        "status": "TOOL_MISSING",
        "available": False,
        "path": None,
        "reason": "binary_missing",
    }


def _detect_wsl_distro_availability(
    which_fn: Callable[[str], Optional[str]],
    eff_os: str,
    wsl_bin: Optional[str],
    run_fn: Callable[..., Any],
    wsl_distro_check_fn: Optional[Callable[[str], bool]],
) -> bool:
    if eff_os != "nt" or not wsl_bin:
        return False
    if wsl_distro_check_fn is not None:
        return bool(wsl_distro_check_fn(wsl_bin))
    if which_fn is _ORIG_SHUTIL_WHICH:
        return has_installed_wsl_distro(wsl_bin, run_fn=run_fn)
    return True


def _collect_path_warnings(core: Dict[str, Any], polyglot: Dict[str, Any]) -> List[str]:
    out = set()
    for grp in (core, polyglot):
        for info in grp.values():
            if pw := info.get("path_warning"):
                out.add(str(pw))
    return sorted(out)


def _probe_verify_v7(which_fn: Callable[[str], Optional[str]]) -> Dict[str, Any]:
    if og_path := _resolve_opengrep_bin(which_fn):
        og_info: Dict[str, Any] = {
            "tool": "opengrep",
            "status": "OK",
            "available": True,
            "path": og_path,
            "reason": "ok",
        }
    else:
        og_info = {
            "tool": "opengrep",
            "status": "TOOL_MISSING",
            "available": False,
            "path": None,
            "reason": "binary_missing",
            "install_hint": _OPENGREP_INSTALL_HINT,
        }
    hyp_spec = importlib.util.find_spec("hypothesis")
    if hyp_spec is not None:
        hyp_info: Dict[str, Any] = {
            "tool": "hypothesis",
            "status": "OK",
            "available": True,
            "path": getattr(hyp_spec, "origin", None),
            "reason": "ok",
        }
    else:
        hyp_info = {
            "tool": "hypothesis",
            "status": "TOOL_MISSING",
            "available": False,
            "path": None,
            "reason": "module_missing",
        }
    return {"opengrep": og_info, "hypothesis": hyp_info}


def _build_env_report_payload(
    eff_os: str,
    wsl_available: bool,
    winget_path: Optional[str],
    core: Dict[str, Any],
    polyglot: Dict[str, Any],
    verify_v7: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    missing_core = [t for t in _CORE_TOOLS if not core[t]["available"]]
    path_warnings = _collect_path_warnings(core, polyglot)
    payload: Dict[str, Any] = {
        "status": "PASS" if not missing_core else "UNVERIFIED",
        "passed": True if not missing_core else None,
        "os": eff_os,
        "wsl_available": wsl_available,
        "winget_available": bool(winget_path),
        "core": core,
        "polyglot": polyglot,
        "missing_core": missing_core,
        "summary_it": (
            "Tutti gli scanner AppSec core sono pronti."
            if not missing_core
            else f"Scanner core mancanti ({len(missing_core)}): {', '.join(missing_core)}."
        ),
    }
    if verify_v7 is not None:
        payload["verify_v7"] = verify_v7
    if path_warnings:
        payload["path_warnings"] = path_warnings
    return payload


def _probe_run_fn(
    which_fn: Callable[[str], Optional[str]],
    wsl_distro_check_fn: Optional[Callable[[str], bool]],
    run_fn: Callable[..., Any],
) -> Optional[Callable[..., Any]]:
    return run_fn if (which_fn is _ORIG_SHUTIL_WHICH or wsl_distro_check_fn is not None) else None


def check_appsec_environment(
    *,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    os_name: Optional[str] = None,
    run_fn: Callable[..., Any] = subprocess.run,
    wsl_distro_check_fn: Optional[Callable[[str], bool]] = None,
) -> Dict[str, Any]:
    """Esegue diagnostica 100% RO e offline-safe degli scanner AppSec e linter polyglot."""
    eff_os = str(os_name or os.name)
    wsl_bin = which_fn("wsl") if eff_os == "nt" else None
    wsl_available = _detect_wsl_distro_availability(
        which_fn, eff_os, wsl_bin, run_fn, wsl_distro_check_fn
    )
    winget_path = which_fn("winget") if eff_os == "nt" else None
    probe_run = _probe_run_fn(which_fn, wsl_distro_check_fn, run_fn)
    core = {
        t: _probe_single_tool(t, which_fn, eff_os, wsl_bin, wsl_available, probe_run)
        for t in _CORE_TOOLS
    }
    polyglot = {
        t: _probe_single_tool(t, which_fn, eff_os, wsl_bin, wsl_available, probe_run)
        for t in _POLYGLOT_TOOLS
    }
    verify_v7 = _probe_verify_v7(which_fn)
    return _build_env_report_payload(
        eff_os, wsl_available, winget_path, core, polyglot, verify_v7=verify_v7
    )


def _append_group_table_rows(lines: List[str], grp: str, block: Any) -> None:
    if isinstance(block, dict):
        for tool, info in block.items():
            detail = info.get("path") or info.get("reason", "-")
            lines.append(f"{tool:<15} | {grp:<8} | {info['status']:<12} | {detail}")


def format_doctor_table(report: Dict[str, Any]) -> str:
    """Formatta la tabella leggibile in italiano (compatibile PS 5.1) dallo stato RO."""
    wsl_txt = "si" if report.get("wsl_available") else "no"
    lines = [
        "=== NK AppSec Doctor (Diagnostica Scanner) ===",
        f"Stato: {report['status']} | OS: {report['os']} | WSL: {wsl_txt}",
        f"Riepilogo: {report['summary_it']}",
        "",
        "Tool            | Gruppo   | Stato        | Dettaglio",
        "----------------+----------+--------------+-----------------------------",
    ]
    _append_group_table_rows(lines, "core", report.get("core"))
    _append_group_table_rows(lines, "polyglot", report.get("polyglot"))
    _append_group_table_rows(lines, "v7", report.get("verify_v7"))
    return "\n".join(lines)


def _pip_install_cmd(python_exe: str, pkgs: Sequence[str]) -> List[str]:
    in_venv = sys.prefix != sys.base_prefix
    return [python_exe, "-m", "pip", "install", *([] if in_venv else ["--user"]), *pkgs]


def _plan_install_actions(
    report: Dict[str, Any],
    *,
    which_fn: Callable[[str], Optional[str]],
    python_exe: str,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    actions: List[Dict[str, Any]] = []
    notes: List[str] = []
    missing = set(report.get("missing_core", ()))
    pip_pkgs = [t for t in ("bandit", "pip-audit") if t in missing]
    if pip_pkgs:
        actions.append({"tool": ",".join(pip_pkgs), "cmd": _pip_install_cmd(python_exe, pip_pkgs)})
    if "gitleaks" in missing:
        if report.get("os") == "nt" and (wg := which_fn("winget")):
            actions.append(
                {
                    "tool": "gitleaks",
                    "cmd": [
                        wg,
                        "install",
                        "--id",
                        "Gitleaks.Gitleaks",
                        "-e",
                        "--accept-source-agreements",
                        "--accept-package-agreements",
                    ],
                }
            )
        elif report.get("os") != "nt":
            notes.append("gitleaks mancante: installa via brew/apt o binary ufficiale da release.")
        else:
            notes.append(
                "gitleaks mancante e winget non disponibile: installa gitleaks manualmente."
            )
    if "semgrep" in missing:
        if report.get("os") == "nt":
            hint = report["core"]["semgrep"].get("install_hint") or "pip install semgrep (in WSL)"
            wsl_state = "disponibile" if report.get("wsl_available") else "nessuna distro"
            notes.append(f"semgrep su Windows richiede WSL ({wsl_state}): {hint}")
        else:
            actions.append({"tool": "semgrep", "cmd": _pip_install_cmd(python_exe, ["semgrep"])})
    return actions, notes


def _build_noop_install_result(
    dry_run: bool,
    missing_core: Sequence[str],
    planned: List[List[str]],
    notes: List[str],
) -> Dict[str, Any]:
    if dry_run:
        st, ok, rsn = "DRY_RUN", None if missing_core else True, "dry_run_only"
    elif missing_core:
        st, ok, rsn = "UNVERIFIED", None, "manual_steps_required"
    else:
        st, ok, rsn = "PASS", True, "nothing_to_install"
    return {
        "status": st,
        "passed": ok,
        "exit_code": 0,
        "dry_run": bool(dry_run),
        "executed": [],
        "planned_commands": planned,
        "notes": notes,
        "reason": rsn,
    }


def _run_planned_install_actions(
    actions: List[Dict[str, Any]], run_fn: Callable[..., Any]
) -> Tuple[List[Dict[str, Any]], bool]:
    executed: List[Dict[str, Any]] = []
    any_fail = False
    for act in actions:
        try:
            proc = run_fn(
                act["cmd"],
                capture_output=True,
                text=True,
                timeout=_INSTALL_TIMEOUT_SEC,
                shell=False,
            )
            rc = int(getattr(proc, "returncode", 1))
            executed.append({"tool": act["tool"], "cmd": act["cmd"], "returncode": rc})
        except (OSError, subprocess.TimeoutExpired) as exc:
            rc = 1
            executed.append(
                {
                    "tool": act["tool"],
                    "cmd": act["cmd"],
                    "returncode": 1,
                    "error": type(exc).__name__,
                }
            )
        any_fail = any_fail or (rc != 0)
    return executed, any_fail


def _resolve_install_outcome(
    actions: List[Dict[str, Any]],
    notes: List[str],
    missing_core: Sequence[str],
    any_fail: bool,
    *,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    eff_os: Optional[str] = None,
) -> Tuple[str, Optional[bool], int]:
    if any_fail:
        return "FAIL", False, 1
    installed = {t for a in actions for t in str(a["tool"]).split(",") if t}
    if notes or any(m not in installed for m in missing_core):
        return "UNVERIFIED", None, 0
    if which_fn is _ORIG_SHUTIL_WHICH:
        os_key = str(eff_os or os.name)
        still_missing = [
            t for t in installed if not (which_fn(t) or _find_user_script_bin(t, os_key))
        ]
        if still_missing:
            missing_csv = ", ".join(sorted(still_missing))
            notes.append(f"Installazione completata ma binari non ancora nel PATH: {missing_csv}.")
            return "UNVERIFIED", None, 0
    return "PASS", True, 0


def install_appsec_tools(
    report: Dict[str, Any],
    *,
    confirm_install: bool = False,
    dry_run: bool = False,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
    isatty_fn: Optional[Callable[[], bool]] = None,
    python_exe: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Esegue --install SOLO con TTY interattivo reale e --confirm-install (--dry-run consentito anche
    headless).
    """
    interactive_fn = isatty_fn or _default_is_interactive
    if not dry_run and (not interactive_fn() or not confirm_install):
        return {
            "status": "BLOCKED",
            "passed": False,
            "exit_code": 2,
            "dry_run": False,
            "executed": [],
            "planned_commands": [],
            "notes": [],
            "reason": (
                "Installazione bloccata fail-closed: richiede terminale TTY interattivo e flag "
                "--confirm-install."
            ),
        }
    py_exe = python_exe or sys.executable
    actions, notes = _plan_install_actions(report, which_fn=which_fn, python_exe=py_exe)
    planned = [list(a["cmd"]) for a in actions]
    missing_core = list(report.get("missing_core") or ())
    if dry_run or not actions:
        return _build_noop_install_result(bool(dry_run), missing_core, planned, notes)
    executed, any_fail = _run_planned_install_actions(actions, run_fn)
    st, ok, exit_rc = _resolve_install_outcome(
        actions, notes, missing_core, any_fail, which_fn=which_fn, eff_os=report.get("os")
    )
    return {
        "status": st,
        "passed": ok,
        "exit_code": exit_rc,
        "dry_run": False,
        "executed": executed,
        "planned_commands": planned,
        "notes": notes,
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Diagnostica RO e setup guidato opzionale per scanner AppSec NK Hub"
    )
    p.add_argument("--check", action="store_true", help="Verifica RO scanner disponibili (default)")
    p.add_argument(
        "--strict", action="store_true", help="Esce con codice 1 se manca almeno un tool core"
    )
    p.add_argument(
        "--install",
        action="store_true",
        help="Installa tool mancanti (solo TTY + --confirm-install)",
    )
    p.add_argument(
        "--confirm-install", action="store_true", help="Conferma esplicita richiesta per --install"
    )
    p.add_argument(
        "--dry-run", action="store_true", help="Mostra comandi pianificati senza eseguire"
    )
    p.add_argument("--json", action="store_true", help="Emette JSON deterministico")
    return p


def _emit_output(payload: Dict[str, Any], as_json: bool, table_text: str) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(table_text)


def _format_install_summary(res: Dict[str, Any]) -> str:
    parts = [f"Installazione: {res['status']}"]
    if rsn := res.get("reason"):
        parts.append(f"Motivo: {rsn}")
    if cmds := res.get("planned_commands"):
        parts.append("Comandi: " + "; ".join(" ".join(c) for c in cmds))
    if notes := res.get("notes"):
        parts.append("Note: " + " | ".join(notes))
    return "\n".join(parts)


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
    os_name: Optional[str] = None,
    isatty_fn: Optional[Callable[[], bool]] = None,
) -> int:
    """Entry point CLI pure-DI per diagnostica RO e installazione opzionale AppSec."""
    reconfigure_streams()
    args = _build_parser().parse_args(argv)
    report = check_appsec_environment(which_fn=which_fn, os_name=os_name, run_fn=run_fn)
    if args.install:
        res = install_appsec_tools(
            report,
            confirm_install=bool(args.confirm_install),
            dry_run=bool(args.dry_run),
            which_fn=which_fn,
            run_fn=run_fn,
            isatty_fn=isatty_fn,
        )
        payload = {
            "check": report,
            "install": res,
            "status": res["status"],
            "passed": res["passed"],
        }
        _emit_output(
            payload,
            bool(args.json),
            f"{format_doctor_table(report)}\n\n{_format_install_summary(res)}",
        )
        return int(res["exit_code"])
    _emit_output(report, bool(args.json), format_doctor_table(report))
    if args.strict and not report["passed"]:
        return 1
    return 0


__all__ = [
    "check_appsec_environment",
    "format_doctor_table",
    "install_appsec_tools",
    "main",
    "reconfigure_streams",
]


if __name__ == "__main__":
    sys.exit(main())
