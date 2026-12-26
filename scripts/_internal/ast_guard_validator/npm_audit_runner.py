# [ROLE]: Isolated offline-safe frontend dependency audit runner (npm/pnpm/yarn).
"""Audit dipendenze frontend (npm/pnpm/yarn) isolato e offline-safe."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from _internal.ast_guard_validator.opengrep_runner import (
    _default_audit_run,
    _sanitized_scanner_env,
)
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.project_layout import resolve_frontend_dir

_OFFLINE_ERR_TOKENS: Tuple[str, ...] = (
    "ENOTFOUND",
    "EAI_AGAIN",
    "ETIMEDOUT",
    "ENETUNREACH",
    "ECONNRESET",
    "audit endpoint returned an error",
    "ConnectionError",
    "ConnectTimeout",
    "MaxRetryError",
    "NameResolutionError",
    "NewConnectionError",
    "SSLError",
    "ProxyError",
    "Failed to establish a new connection",
)
_MAX_NPM_AUDIT_TIMEOUT = 15.0
_LOCK_PM_SPECS: Tuple[Tuple[str, str], ...] = (
    ("package-lock.json", "npm"),
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
)


def _resolve_fe_dir_safe(project_dir: Path) -> Optional[Path]:
    proj = Path(project_dir)
    if is_reparse_entry(proj) or is_reparse_entry(proj / "package.json"):
        return None
    fe = resolve_frontend_dir(proj)
    return Path(fe) if fe is not None else proj


def _detect_fe_lock_pm(
    project_dir: Path,
) -> Tuple[Optional[Path], str, Optional[Dict[str, Any]]]:
    fe_dir = _resolve_fe_dir_safe(project_dir)
    if fe_dir is None:
        return None, "", _unverified_audit("frontend_dir_reparse_rejected")
    lock_pm = next((pm for lf, pm in _LOCK_PM_SPECS if (fe_dir / lf).is_file()), "")
    if not ((fe_dir / "package.json").is_file() and lock_pm):
        return None, "", _unverified_audit("no_lockfile")
    return fe_dir, lock_pm, None


def _unverified_audit(
    reason: str, *, status: str = "UNVERIFIED", executed: bool = False
) -> Dict[str, Any]:
    return {
        "executed": executed,
        "status": status,
        "passed": None,
        "high_or_critical": 0,
        "reason": reason,
    }


def _extract_audit_vulns(stdout: str, pm: str) -> Optional[Dict[str, Any]]:
    text = stdout.strip()
    if pm == "yarn":
        for ln in reversed(text.splitlines()):
            try:
                item = json.loads(ln)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("type") == "auditSummary":
                if isinstance(vulns := (item.get("data") or {}).get("vulnerabilities"), dict):
                    return vulns
    try:
        payload = json.loads(text) if text.startswith("{") else {}
    except ValueError:
        return None
    if isinstance(payload.get("error"), dict) and any(
        tok in str(payload["error"]) for tok in _OFFLINE_ERR_TOKENS
    ):
        return {"__offline__": True}
    vulns = (
        (payload.get("metadata") or {}).get("vulnerabilities")
        if isinstance(payload, dict)
        else None
    )
    return vulns if isinstance(vulns, dict) else None


def _parse_npm_audit_output(stdout: str, stderr: str, pm: str = "npm") -> Dict[str, Any]:
    vulns = _extract_audit_vulns(stdout, pm)
    if vulns is not None:
        if vulns.get("__offline__"):
            return _unverified_audit(f"{pm}_audit_endpoint_offline")
        hc = int(vulns.get("high", 0) or 0) + int(vulns.get("critical", 0) or 0)
        return {
            "executed": True,
            "status": "PASS" if hc == 0 else "FAIL",
            "passed": hc == 0,
            "high_or_critical": hc,
        }
    if any(tok in stderr for tok in _OFFLINE_ERR_TOKENS) or any(
        tok in stdout for tok in _OFFLINE_ERR_TOKENS
    ):
        return _unverified_audit(f"{pm}_audit_offline")
    return _unverified_audit(f"{pm}_audit_missing_metadata")


def run_npm_audit_safe(
    project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 15.0
) -> Dict[str, Any]:
    """Esegue npm/pnpm/yarn audit --json isolato con fail-honest 3-stati (PASS/UNVERIFIED/FAIL)."""
    fe_dir, lock_pm, err_res = _detect_fe_lock_pm(Path(project_dir))
    if err_res is not None or fe_dir is None:
        return err_res or _unverified_audit("no_lockfile")
    pm_bin = shutil.which(lock_pm)
    if run_sub_fn is None and pm_bin is None:
        return _unverified_audit(f"{lock_pm}_missing", status="TOOL_MISSING")
    eff_timeout = min(max(1.0, float(timeout_sec)), _MAX_NPM_AUDIT_TIMEOUT)
    run_fn = run_sub_fn or _default_audit_run
    exe = (pm_bin or lock_pm) if run_sub_fn is None else lock_pm
    with tempfile.TemporaryDirectory(prefix="nk_npm_audit_") as tmpd:
        empty_rc = Path(tmpd) / ".empty_npmrc"
        empty_rc.write_text("", encoding="ascii")
        cmd = (
            [exe, "audit", "--json", "--omit=dev", f"--userconfig={empty_rc}"]
            if lock_pm == "npm"
            else [exe, "audit", "--json"]
        )
        env = _sanitized_scanner_env(
            {"NPM_CONFIG_IGNORE_SCRIPTS": "true", "NPM_CONFIG_AUDIT_LEVEL": "high"}
        )
        try:
            proc = run_fn(cmd, cwd=fe_dir, env=env, timeout_sec=eff_timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return _unverified_audit(type(exc).__name__)
    return _parse_npm_audit_output(
        str(getattr(proc, "stdout", "") or ""), str(getattr(proc, "stderr", "") or ""), pm=lock_pm
    )


__all__ = [
    "run_npm_audit_safe",
]
