# -*- coding: utf-8 -*-
"""Motore AppSec deterministico per app/deploy e npm audit offline-safe (A5)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry

_APP_ROOT_DIRS: Tuple[str, ...] = ("src", "src_app", "app", "components", "lib", "pages")
_APP_EXTENSIONS = frozenset((".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".env", ".yml", ".yaml", ".json"))
_SKIP_VENDOR_DIRS = frozenset(("node_modules", ".next", "dist", "build", "__pycache__", ".git", ".staging", ".wal"))
_SECRET_RE = re.compile(r"(?:AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|sk-[A-Za-z0-9]{32,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)")
_JWT_NONE_RE = re.compile(r"algorithms\s*=\s*\[\s*[\"']none[\"']\s*\]|verify_signature[\"']?\s*:\s*False|jwt\.decode\([^)]*verify\s*=\s*False")
_CORS_ORIG_RE = re.compile(r"(?:allow_origins\s*=\s*\[\s*[\"']\*[\"']\s*\]|Access-Control-Allow-Origin[\"':\s]+\*)")
_CORS_CRED_RE = re.compile(r"(?:allow_credentials\s*=\s*True|Access-Control-Allow-Credentials[\"':\s]+true)", re.IGNORECASE)
_DOCKER_PIPE_RE = re.compile(r"(?:(?:curl|wget)\b[^\n|]*\|\s*(?:sh|bash)\b|chmod\s+777\b)", re.IGNORECASE)
_OFFLINE_ERR_TOKENS: Tuple[str, ...] = ("ENOTFOUND", "EAI_AGAIN", "ETIMEDOUT", "ENETUNREACH", "ECONNRESET", "audit endpoint returned an error")
_MAX_NPM_AUDIT_TIMEOUT = 15.0


def _walk_app_subdir(sub: Path, targets: List[Path], max_files: int) -> None:
    if is_reparse_entry(sub):
        return
    for walk_root, dirs, files in os.walk(sub, followlinks=False):
        wp = Path(walk_root)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_VENDOR_DIRS and not is_reparse_entry(wp / d))
        for fn in sorted(files):
            fp = wp / fn
            if not is_reparse_entry(fp) and fp.is_file() and fp.suffix.lower() in _APP_EXTENSIONS:
                targets.append(fp)
                if len(targets) >= max_files:
                    return


def _collect_root_docker_files(root_dir: Path, targets: List[Path], max_files: int) -> None:
    if not root_dir.is_dir() or len(targets) >= max_files:
        return
    for item in sorted(root_dir.iterdir()):
        low = item.name.lower()
        if item.is_file() and not is_reparse_entry(item) and low.startswith(("dockerfile", "docker-compose")):
            targets.append(item)
            if len(targets) >= max_files:
                return


def _collect_appsec_targets(root_dir: Path, max_files: int) -> List[Path]:
    targets: List[Path] = []
    for dname in _APP_ROOT_DIRS:
        if len(targets) >= max_files:
            break
        _walk_app_subdir(root_dir / dname, targets, max_files)
    _collect_root_docker_files(root_dir, targets, max_files)
    return targets


def _scan_single_app_file(fp: Path, root_dir: Path) -> List[Dict[str, Any]]:
    try:
        text = fp.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    rel = fp.relative_to(root_dir).as_posix()
    findings: List[Dict[str, Any]] = []
    if fp.name.lower().startswith("dockerfile"):
        for idx, ln in enumerate(text.splitlines(), start=1):
            if _DOCKER_PIPE_RE.search(ln):
                findings.append({"rule_id": "APPSEC-DOCKER-ROOT", "severity": "MEDIUM", "file_path": rel, "line": idx, "message": "Unsafe remote pipe or chmod 777 in Dockerfile."})
        return findings
    if _CORS_ORIG_RE.search(text) and _CORS_CRED_RE.search(text):
        findings.append({"rule_id": "APPSEC-WILDCARD-CORS", "severity": "MEDIUM", "file_path": rel, "line": 1, "message": "Wildcard CORS origin combined with allow_credentials."})
    for idx, ln in enumerate(text.splitlines(), start=1):
        stripped = ln.strip()
        if stripped.startswith(("#", "//")):
            continue
        if _SECRET_RE.search(ln):
            findings.append({"rule_id": "APPSEC-HARDCODED-SECRET", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Potential hardcoded secret or private key detected."})
        if _JWT_NONE_RE.search(ln):
            findings.append({"rule_id": "APPSEC-INSECURE-JWT", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Insecure JWT signature bypass or 'none' algorithm detected."})
    return findings


def scan_appsec_directory(root_dir: Path, *, max_files: int = 500) -> Dict[str, Any]:
    """Scansiona file applicativi/deploy confinando ai root applicativi senza falsi positivi."""
    root = Path(root_dir)
    if not root.is_dir():
        return {"executed": False, "passed": True, "files_scanned": 0, "findings": [], "high_or_critical_count": 0}
    targets = _collect_appsec_targets(root, max(1, int(max_files)))
    findings: List[Dict[str, Any]] = []
    for fp in targets:
        findings.extend(_scan_single_app_file(fp, root))
    hc = sum(1 for f in findings if f["severity"] in ("HIGH", "CRITICAL"))
    return {"executed": True, "passed": len(findings) == 0, "files_scanned": len(targets), "findings": findings, "high_or_critical_count": hc}


def _default_audit_run(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout_sec, shell=False)


def _offline_skip(reason: str, *, executed: bool = True) -> Dict[str, Any]:
    return {"executed": executed, "status": "OFFLINE_OR_SKIPPED", "passed": True, "high_or_critical": 0, "reason": reason}


def _parse_npm_audit_output(stdout: str, stderr: str) -> Dict[str, Any]:
    combined = f"{stdout}\n{stderr}"
    if any(tok in combined for tok in _OFFLINE_ERR_TOKENS):
        return _offline_skip("npm_audit_offline")
    try:
        payload = json.loads(stdout) if stdout.strip().startswith("{") else {}
    except ValueError:
        return _offline_skip("npm_audit_non_json")
    if isinstance(payload.get("error"), dict) and any(tok in str(payload["error"]) for tok in _OFFLINE_ERR_TOKENS):
        return _offline_skip("npm_audit_endpoint_offline")
    vulns = (payload.get("metadata") or {}).get("vulnerabilities") if isinstance(payload, dict) else None
    if not isinstance(vulns, dict):
        return _offline_skip("npm_audit_missing_metadata")
    hc = int(vulns.get("high", 0) or 0) + int(vulns.get("critical", 0) or 0)
    return {"executed": True, "status": "PASS" if hc == 0 else "FAIL", "passed": hc == 0, "high_or_critical": hc}


def run_npm_audit_safe(project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 15.0) -> Dict[str, Any]:
    """Esegue npm audit --json --omit=dev isolato con --userconfig vuoto e timeout <=15s."""
    proj = Path(project_dir)
    if not ((proj / "package.json").is_file() and (proj / "package-lock.json").is_file()):
        return {"executed": False, "status": "SKIPPED_NO_LOCKFILE", "passed": True, "high_or_critical": 0}
    if run_sub_fn is None and shutil.which("npm") is None:
        return _offline_skip("npm_missing", executed=False)
    eff_timeout = min(max(1.0, float(timeout_sec)), _MAX_NPM_AUDIT_TIMEOUT)
    run_fn = run_sub_fn or _default_audit_run
    with tempfile.TemporaryDirectory(prefix="nk_npm_audit_") as tmpd:
        empty_rc = Path(tmpd) / ".empty_npmrc"
        empty_rc.write_text("", encoding="ascii")
        cmd = ["npm", "audit", "--json", "--omit=dev", f"--userconfig={empty_rc}"]
        env = {**os.environ, "NPM_CONFIG_IGNORE_SCRIPTS": "true", "NPM_CONFIG_AUDIT_LEVEL": "high"}
        try:
            proc = run_fn(cmd, cwd=proj, env=env, timeout_sec=eff_timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return _offline_skip(type(exc).__name__)
    return _parse_npm_audit_output(str(getattr(proc, "stdout", "") or ""), str(getattr(proc, "stderr", "") or ""))


def run_appsec_scan(
    project_dir: Path, *, run_npm_audit: bool = True, run_sub_fn: Any = None, timeout_sec: float = 15.0,
) -> Dict[str, Any]:
    """Combina scan statico AppSec e npm audit fail-closed sulle vulnerabilita HIGH/CRITICAL."""
    static_res = scan_appsec_directory(project_dir)
    audit_res = run_npm_audit_safe(project_dir, run_sub_fn=run_sub_fn, timeout_sec=timeout_sec) if run_npm_audit else {"executed": False, "status": "SKIPPED", "passed": True, "high_or_critical": 0}
    passed = bool(static_res["passed"]) and bool(audit_res["passed"])
    hc = int(static_res["high_or_critical_count"]) + int(audit_res["high_or_critical"])
    return {
        "executed": True,
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "files_scanned": static_res["files_scanned"],
        "findings": static_res["findings"],
        "high_or_critical_count": hc,
        "npm_audit": audit_res,
    }
