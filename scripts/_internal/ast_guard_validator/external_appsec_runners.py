# [ROLE]: External AppSec scanner execution engine (bandit/semgrep/gitleaks/pip-audit) and WSL.
"""Orchestratore scanner esterni AppSec (bandit, semgrep, gitleaks, pip-audit) e ponte WSL."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from _internal.ast_guard_validator.appsec_scanner_parsers import (
    _parse_single_scanner_result,
    _resolve_python_manifest,
    _resolve_python_tool_bin,
    _scanner_cmd,
)
from _internal.ast_guard_validator.opengrep_runner import (
    _ORIG_SHUTIL_WHICH,
    _coerce_stream_text,
    _default_audit_run,
    _sanitized_scanner_env,
)

_ORIG_SUBPROCESS_RUN = subprocess.run
_MAX_SCAN_TIMEOUT_SEC = 90.0
_EXTERNAL_SCANNERS: Tuple[str, ...] = ("bandit", "semgrep", "gitleaks", "pip-audit")
_WSL_NO_DISTRO_TOKENS: Tuple[str, ...] = ("no installed distributions", "non ha distribuzioni")
_WSL_DISTRO_CACHE: Dict[str, bool] = {}
_WSL_SAFE_BIN_RE = re.compile(r"^/[A-Za-z0-9_./+-]+$")
_NK_GITLEAKS_CONFIG_TOML = (
    "[extend]\nuseDefault = true\n\n[[allowlists]]\n"
    'description = "NK Hub public SHA-256 lock manifest entries (match-scoped, no file skip)"\n'
    'regexTarget = "match"\nregexes = [\n'
    "  '''^[a-zA-Z0-9_./-]+\\.py\":\\s*\"[0-9a-f]{64}\"$''',\n"
    "]\n\n[[allowlists]]\n"
    'description = "NK Hub episodic capsule ID keys (match-scoped, no file skip)"\n'
    'regexTarget = "match"\nregexes = [\n'
    "  '''^key\":\\s*\"ep_[0-9]{10}_[0-9a-f]{6}\"$''',\n"
    "]\n"
)


def _decode_wsl_bytes(raw: Any) -> Optional[str]:
    if isinstance(raw, str):
        return None if "\x00" in raw else raw
    if not isinstance(raw, (bytes, bytearray)) or b"\x00" in raw:
        return None
    return bytes(raw).decode("utf-8")


def _decode_wsl_list_output(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.replace("\x00", "").lstrip("\ufeff")
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    data = bytes(raw)
    enc = "utf-16-le" if b"\x00" in data else "utf-8"
    return data.decode(enc, errors="ignore").replace("\x00", "").lstrip("\ufeff")


def _probe_wsl_distro_uncached(exe: str, run_fn: Any, timeout_sec: float) -> bool:
    try:
        proc = run_fn([exe, "-l", "-q"], capture_output=True, timeout=timeout_sec, shell=False)
        if int(getattr(proc, "returncode", 1)) != 0:
            return False
        text = _decode_wsl_list_output(getattr(proc, "stdout", b""))
        return not any(tok in text.lower() for tok in _WSL_NO_DISTRO_TOKENS) and any(
            ln.strip() for ln in text.splitlines()
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False


def has_installed_wsl_distro(
    wsl_bin: Optional[str] = None, *, run_fn: Any = subprocess.run, timeout_sec: float = 3.0
) -> bool:
    """True solo se wsl.exe rileva almeno una distribuzione Linux installata."""
    if not (exe := wsl_bin or shutil.which("wsl")):
        return False
    if run_fn is subprocess.run and exe in _WSL_DISTRO_CACHE:
        return _WSL_DISTRO_CACHE[exe]
    res = _probe_wsl_distro_uncached(exe, run_fn, timeout_sec)
    if run_fn is subprocess.run:
        _WSL_DISTRO_CACHE[exe] = res
    return res


def _win_semgrep_unsupported() -> Dict[str, Any]:
    return {
        "tool": "semgrep",
        "executed": False,
        "status": "TOOL_MISSING",
        "passed": None,
        "findings_count": 0,
        "reason": "UNSUPPORTED_OS_WINDOWS",
    }


def _exec_wsl_semgrep(
    wsl_bin: str, proj: Path, eff_timeout: float, *, run_sub_fn: Any = None
) -> Dict[str, Any]:
    runner = run_sub_fn or subprocess.run
    safe_env = _sanitized_scanner_env()
    probe = runner(
        [wsl_bin, "-e", "sh", "-c", 'PATH="$HOME/.local/bin:$PATH" command -v semgrep'],
        cwd=str(proj),
        env=safe_env,
        capture_output=True,
        timeout=min(3.0, eff_timeout),
        shell=False,
    )
    probe_out = _decode_wsl_bytes(getattr(probe, "stdout", b""))
    if int(getattr(probe, "returncode", 1)) != 0 or not probe_out or not probe_out.strip():
        return _win_semgrep_unsupported()
    cand_bin = probe_out.strip().splitlines()[0].strip()
    semgrep_exe = cand_bin if _WSL_SAFE_BIN_RE.fullmatch(cand_bin) else "semgrep"
    scan = runner(
        [wsl_bin, "-e", semgrep_exe, "--config", "auto", "--json", "--quiet", "."],
        cwd=str(proj),
        env=safe_env,
        capture_output=True,
        timeout=eff_timeout,
        shell=False,
    )
    out_s = _decode_wsl_bytes(getattr(scan, "stdout", b""))
    err_s = _decode_wsl_bytes(getattr(scan, "stderr", b"")) or ""
    if out_s is None or not out_s.lstrip().startswith("{"):
        return _win_semgrep_unsupported()
    return _parse_single_scanner_result(
        "semgrep", int(getattr(scan, "returncode", 1)), out_s, err_s
    )


def _maybe_run_semgrep_wsl(
    proj: Path,
    eff_timeout: float,
    *,
    which_fn: Any = None,
    has_distro_fn: Any = None,
    run_sub_fn: Any = None,
) -> Dict[str, Any]:
    wsl_bin = (which_fn or shutil.which)("wsl")
    distro_ok = (
        has_distro_fn(
            wsl_bin, run_fn=(run_sub_fn or subprocess.run), timeout_sec=min(3.0, eff_timeout)
        )
        if has_distro_fn
        else (
            bool(wsl_bin)
            and has_installed_wsl_distro(
                wsl_bin, run_fn=(run_sub_fn or subprocess.run), timeout_sec=min(3.0, eff_timeout)
            )
        )
    )
    if not wsl_bin or not distro_ok:
        return _win_semgrep_unsupported()
    try:
        return _exec_wsl_semgrep(wsl_bin, proj, eff_timeout, run_sub_fn=run_sub_fn)
    except (OSError, subprocess.TimeoutExpired, ValueError, UnicodeDecodeError):
        return _win_semgrep_unsupported()


def _is_windows_os(os_name: Optional[str] = None) -> bool:
    return (os.name if os_name is None else os_name) == "nt"


def _missing_scanner_result(
    tool: str,
    proj: Path,
    eff_timeout: float,
    *,
    os_name: Optional[str] = None,
    which_fn: Any = None,
    has_distro_fn: Any = None,
    run_sub_fn: Any = None,
) -> Dict[str, Any]:
    if tool == "semgrep" and _is_windows_os(os_name):
        return _maybe_run_semgrep_wsl(
            proj, eff_timeout, which_fn=which_fn, has_distro_fn=has_distro_fn, run_sub_fn=run_sub_fn
        )
    return {
        "tool": tool,
        "executed": False,
        "status": "TOOL_MISSING",
        "passed": None,
        "findings_count": 0,
        "reason": "binary_missing",
    }


def _should_use_nk_gitleaks_cfg(tool: str, proj: Path, run_sub_fn: Any) -> bool:
    if tool != "gitleaks" or run_sub_fn is not None:
        return False
    return (proj / "nk_tracking").is_dir() and not (proj / ".gitleaks.toml").is_file()


def _prepare_external_scanner(
    tool: str,
    proj: Path,
    run_sub_fn: Any,
    eff_timeout: float,
    *,
    os_name: Optional[str] = None,
    which_fn: Any = None,
) -> Tuple[Optional[str], Optional[Tuple[str, Path]], bool, Optional[Dict[str, Any]]]:
    binary = (
        _resolve_python_tool_bin(tool)
        if which_fn is None
        else _resolve_python_tool_bin(tool, which_fn=which_fn)
    )
    if not binary and (run_sub_fn is None or which_fn is not None):
        return (
            None,
            None,
            False,
            _missing_scanner_result(
                tool, proj, eff_timeout, os_name=os_name, which_fn=which_fn, run_sub_fn=run_sub_fn
            ),
        )
    py_manifest = _resolve_python_manifest(proj) if tool == "pip-audit" else None
    if tool == "pip-audit" and run_sub_fn is None and py_manifest is None:
        return (
            binary,
            None,
            False,
            {
                "tool": tool,
                "executed": False,
                "status": "SKIPPED",
                "passed": True,
                "findings_count": 0,
                "reason": "no_python_manifest",
            },
        )
    return (binary, py_manifest, _should_use_nk_gitleaks_cfg(tool, proj, run_sub_fn), None)


def _exec_external_scanner_cmd(
    tool: str,
    binary: Optional[str],
    proj: Path,
    run_fn: Any,
    eff_timeout: float,
    py_manifest: Optional[Tuple[str, Path]],
    use_nk_gitleaks_cfg: bool,
) -> Any:
    safe_env = _sanitized_scanner_env()
    if use_nk_gitleaks_cfg:
        with tempfile.TemporaryDirectory(prefix="nk_gitleaks_") as tmpd:
            cfg_p = Path(tmpd) / "gitleaks.toml"
            cfg_p.write_text(_NK_GITLEAKS_CONFIG_TOML, encoding="utf-8", newline="\n")
            return run_fn(
                _scanner_cmd(tool, binary, proj, gitleaks_cfg=cfg_p),
                cwd=proj,
                env=safe_env,
                timeout_sec=eff_timeout,
            )
    return run_fn(
        _scanner_cmd(tool, binary, proj, py_manifest=py_manifest),
        cwd=proj,
        env=safe_env,
        timeout_sec=eff_timeout,
    )


def _run_single_external_scanner(
    tool: str,
    proj: Path,
    *,
    run_sub_fn: Any,
    run_fn: Any,
    eff_timeout: float,
    os_name: Optional[str] = None,
    which_fn: Any = None,
) -> Dict[str, Any]:
    binary, py_manifest, use_nk_gl, early = _prepare_external_scanner(
        tool, proj, run_sub_fn, eff_timeout, os_name=os_name, which_fn=which_fn
    )
    if early is not None:
        return early
    try:
        proc = _exec_external_scanner_cmd(
            tool, binary, proj, run_fn, eff_timeout, py_manifest, use_nk_gl
        )
        return _parse_single_scanner_result(
            tool,
            int(getattr(proc, "returncode", 1)),
            _coerce_stream_text(getattr(proc, "stdout", "")),
            _coerce_stream_text(getattr(proc, "stderr", "")),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "tool": tool,
            "executed": False,
            "status": "UNVERIFIED",
            "passed": None,
            "findings_count": 0,
            "reason": type(exc).__name__,
        }


def _resolve_tool_missing_reason(
    tools_res: Dict[str, Dict[str, Any]], unverified: Sequence[str]
) -> Optional[str]:
    missing = [tools_res[t] for t in unverified if tools_res[t].get("status") == "TOOL_MISSING"]
    if not missing:
        return None
    only_win = len(missing) == len(unverified) and all(
        m.get("reason") == "UNSUPPORTED_OS_WINDOWS" for m in missing
    )
    return "UNSUPPORTED_OS_WINDOWS" if only_win else "TOOL_MISSING"


def _maybe_set_tool_missing_reason(
    res: Dict[str, Any],
    tools_res: Optional[Dict[str, Dict[str, Any]]] = None,
    unverified: Sequence[str] = (),
) -> Dict[str, Any]:
    reason = (
        _resolve_tool_missing_reason(tools_res, unverified)
        if (tools_res is not None and res.get("status") == "UNVERIFIED")
        else None
    )
    if reason:
        res["reason"] = reason
    return res


def _exec_scanners_map(
    proj: Path,
    run_sub_fn: Any,
    run_fn: Any,
    eff_timeout: float,
    *,
    os_name: Optional[str] = None,
    which_fn: Any = None,
) -> Dict[str, Dict[str, Any]]:
    if (
        run_sub_fn is None
        and which_fn is None
        and subprocess.run is _ORIG_SUBPROCESS_RUN
        and shutil.which is _ORIG_SHUTIL_WHICH
    ):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=len(_EXTERNAL_SCANNERS)) as pool:
            return dict(
                zip(
                    _EXTERNAL_SCANNERS,
                    pool.map(
                        lambda t: _run_single_external_scanner(
                            t,
                            proj,
                            run_sub_fn=None,
                            run_fn=run_fn,
                            eff_timeout=eff_timeout,
                            os_name=os_name,
                            which_fn=which_fn,
                        ),
                        _EXTERNAL_SCANNERS,
                    ),
                    strict=True,
                )
            )
    return {
        t: _run_single_external_scanner(
            t,
            proj,
            run_sub_fn=run_sub_fn,
            run_fn=run_fn,
            eff_timeout=eff_timeout,
            os_name=os_name,
            which_fn=which_fn,
        )
        for t in _EXTERNAL_SCANNERS
    }


def run_external_appsec_scanners(
    project_dir: Path,
    *,
    run_sub_fn: Any = None,
    timeout_sec: float = 90.0,
    os_name: Optional[str] = None,
    which_fn: Any = None,
) -> Dict[str, Any]:
    """
    Esegue bandit, semgrep, gitleaks e pip-audit con stato onesto TOOL_MISSING/UNVERIFIED/PASS/FAIL.
    """
    proj = Path(project_dir)
    if not proj.is_dir():
        return {
            "executed": False,
            "status": "UNVERIFIED",
            "passed": None,
            "tools": {},
            "unverified_tools": list(_EXTERNAL_SCANNERS),
            "failed_tools": [],
        }
    eff_timeout, run_fn = (
        min(max(1.0, float(timeout_sec)), _MAX_SCAN_TIMEOUT_SEC),
        (run_sub_fn or _default_audit_run),
    )
    tools_res = _exec_scanners_map(
        proj, run_sub_fn, run_fn, eff_timeout, os_name=os_name, which_fn=which_fn
    )
    unverified = [t for t, r in tools_res.items() if r["status"] in ("TOOL_MISSING", "UNVERIFIED")]
    failed = [t for t, r in tools_res.items() if r["status"] == "FAIL"]
    status, passed = (
        ("FAIL", False) if failed else (("UNVERIFIED", None) if unverified else ("PASS", True))
    )
    res: Dict[str, Any] = {
        "executed": any(r["executed"] for r in tools_res.values()),
        "status": status,
        "passed": passed,
        "tools": tools_res,
        "unverified_tools": unverified,
        "failed_tools": failed,
    }
    return _maybe_set_tool_missing_reason(res, tools_res, unverified)


__all__ = [
    "has_installed_wsl_distro",
    "run_external_appsec_scanners",
]
