# -*- coding: utf-8 -*-
# [ROLE]: Offline Opengrep scanner runner and shared AppSec environment sanitization helpers.
"""Runner offline opengrep e helper di sanitizzazione env condivisi per AppSec."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

_ORIG_SHUTIL_WHICH = shutil.which
_OPENGREP_INSTALL_HINT = (
    r"Installa opengrep.exe v2.2.0 in %LOCALAPPDATA%\Programs\opengrep\opengrep.exe"
)
_OPENGREP_RULES_REL = Path("nk_genome") / "configs" / "opengrep_rules" / "nk_core_security.yml"
_OG_SECRET_ENV = (
    "KEY",
    "SECRET",
    "TOKEN",
    "PASS",
    "CREDENTIAL",
    "AUTH",
    "DATABASE_URL",
    "DSN",
    "COOKIE",
    "SESSION",
    "PRIVATE",
    "CERT",
    "NK_",
    "WEBHOOK",
    "REDIS",
    "JWT",
    "BEARER",
    "WSLENV",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "PIP_INDEX_URL",
    "PIP_EXTRA_INDEX_URL",
    "SMTP_",
)


def _is_safe_bin_entry(cand: Path) -> bool:
    if not cand.is_file() or is_reparse_entry(cand):
        return False
    par = cand.parent
    return not is_reparse_entry(par) and not is_reparse_entry(par.parent)


def _sanitized_scanner_env(extra: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    safe = {
        k: v
        for k, v in os.environ.items()
        if not (k.upper().startswith("ANTIGRAVITY_") or any(t in k.upper() for t in _OG_SECRET_ENV))
    }
    if extra:
        safe.update(extra)
    return safe


def _coerce_stream_text(raw: Any) -> str:
    return (
        bytes(raw).decode("utf-8", errors="replace")
        if isinstance(raw, (bytes, bytearray))
        else (str(raw) if raw is not None else "")
    )


def _default_audit_run(
    cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float
) -> Any:
    return subprocess.run(
        cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout_sec, shell=False
    )


def _resolve_opengrep_bin(which_fn: Any = None) -> Optional[str]:
    """Risolve opengrep su PATH o nella cartella locale Windows."""
    eff_which = which_fn or shutil.which
    if found := eff_which("opengrep"):
        return str(found)
    if eff_which is not _ORIG_SHUTIL_WHICH:
        return None
    candidates: List[Path] = []
    try:
        candidates.append(resolve_local_appdata_dir() / "Programs" / "opengrep" / "opengrep.exe")
    except OSError:
        pass
    candidates.append(Path.home() / "AppData" / "Local" / "Programs" / "opengrep" / "opengrep.exe")
    for cand in candidates:
        if _is_safe_bin_entry(cand):
            return str(cand)
    return None


def _resolve_opengrep_rules(_proj: Path, rules_path: Optional[Path]) -> Optional[Path]:
    if rules_path is not None:
        cand = Path(rules_path)
        return cand if (not is_reparse_entry(cand) and cand.is_file()) else None
    hub_rules = Path(__file__).resolve().parents[3] / _OPENGREP_RULES_REL
    return hub_rules if (not is_reparse_entry(hub_rules) and hub_rules.is_file()) else None


def _opengrep_base_payload(
    status: str,
    *,
    executed: bool,
    passed: Optional[bool],
    findings: List[Dict[str, Any]],
    reason: Optional[str] = None,
    exit_code: Optional[int] = None,
    install_hint: Optional[str] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "tool": "opengrep",
        "executed": executed,
        "status": status,
        "passed": passed,
        "findings_count": len(findings),
        "findings": findings,
    }
    if reason is not None:
        out["reason"] = reason
    if exit_code is not None:
        out["exit_code"] = exit_code
    if install_hint is not None:
        out["install_hint"] = install_hint
    return out


def _normalize_opengrep_findings(raw_results: List[Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        start = item.get("start")
        extra = item.get("extra")
        findings.append(
            {
                "rule_id": str(item.get("check_id") or ""),
                "file": str(item.get("path") or ""),
                "line": int(start.get("line", 0) or 0) if isinstance(start, dict) else 0,
                "severity": str(extra.get("severity") or "WARNING")
                if isinstance(extra, dict)
                else "WARNING",
                "message": str(extra.get("message") or "") if isinstance(extra, dict) else "",
                "tool": "opengrep",
            }
        )
    return findings


def _parse_opengrep_output(rc: int, stdout: str) -> Dict[str, Any]:
    if rc < 0 or rc >= 2:
        return _opengrep_base_payload(
            "UNVERIFIED",
            executed=False,
            passed=None,
            findings=[],
            reason=f"exit_{rc}",
            exit_code=rc,
        )
    text = stdout.strip()
    try:
        parsed = json.loads(text) if text.startswith("{") else None
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("results"), list):
        return _opengrep_base_payload(
            "UNVERIFIED",
            executed=False,
            passed=None,
            findings=[],
            reason="parse_error",
            exit_code=rc,
        )
    findings = _normalize_opengrep_findings(parsed["results"])
    if isinstance(parsed.get("errors"), list) and parsed["errors"] and not findings:
        return _opengrep_base_payload(
            "UNVERIFIED",
            executed=False,
            passed=None,
            findings=[],
            reason="opengrep_errors",
            exit_code=rc,
        )
    if rc != 0 and not findings:
        return _opengrep_base_payload(
            "UNVERIFIED",
            executed=False,
            passed=None,
            findings=[],
            reason=f"exit_{rc}_empty",
            exit_code=rc,
        )
    ok = len(findings) == 0
    return _opengrep_base_payload(
        "PASS" if ok else "FAIL", executed=True, passed=ok, findings=findings, exit_code=rc
    )


def _batch_opengrep_targets(base_cmd: List[str], targets: List[str]) -> List[List[str]]:
    batches: List[List[str]] = []
    cur: List[str] = []
    cur_len = sum(len(x) + 3 for x in base_cmd)
    for tgt in targets:
        if cur and cur_len + len(tgt) + 3 > 24000:
            batches.append(cur)
            cur, cur_len = [], sum(len(x) + 3 for x in base_cmd)
        cur.append(tgt)
        cur_len += len(tgt) + 3
    if cur:
        batches.append(cur)
    return batches


def run_opengrep_scan(
    project_dir: Path,
    *,
    rules_path: Optional[Path] = None,
    files: Optional[Sequence[Path]] = None,
    run_sub_fn: Any = None,
    which_fn: Any = None,
    timeout_sec: float = 60.0,
) -> Dict[str, Any]:
    """Esegue opengrep offline con regole locali e stato TOOL_MISSING/UNVERIFIED/PASS/FAIL."""
    binary = _resolve_opengrep_bin(which_fn)
    if not binary:
        return _opengrep_base_payload(
            "TOOL_MISSING",
            executed=False,
            passed=None,
            findings=[],
            reason="binary_missing",
            install_hint=_OPENGREP_INSTALL_HINT,
        )
    proj = Path(project_dir)
    rules_p = _resolve_opengrep_rules(proj, rules_path)
    if rules_p is None:
        return _opengrep_base_payload(
            "UNVERIFIED", executed=False, passed=None, findings=[], reason="rules_missing"
        )
    if files is not None and not files:
        return _opengrep_base_payload(
            "UNVERIFIED", executed=False, passed=None, findings=[], reason="0_TARGETS"
        )
    targets = [str(f) for f in files] if files is not None else ["."]
    eff_timeout = min(max(1.0, float(timeout_sec)), 90.0)
    run_fn = run_sub_fn or _default_audit_run
    base_cmd = [binary, "scan", "--config", str(rules_p), "--json", "--quiet", "--"]
    all_findings: List[Dict[str, Any]] = []
    statuses: List[str] = []
    last_rc, last_reason = 0, ""
    first_bad_rc: Optional[int] = None
    for chunk in _batch_opengrep_targets(base_cmd, targets):
        try:
            proc = run_fn(
                [*base_cmd, *chunk],
                cwd=proj,
                env=_sanitized_scanner_env({"SEMGREP_SEND_METRICS": "off"}),
                timeout_sec=eff_timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            if "FAIL" in statuses:
                return _opengrep_base_payload(
                    "FAIL",
                    executed=True,
                    passed=False,
                    findings=all_findings,
                    exit_code=first_bad_rc if first_bad_rc is not None else last_rc,
                    reason=type(exc).__name__,
                )
            return _opengrep_base_payload(
                "UNVERIFIED",
                executed=False,
                passed=None,
                findings=all_findings,
                exit_code=first_bad_rc,
                reason=type(exc).__name__,
            )
        last_rc = int(getattr(proc, "returncode", 1))
        parsed_res = _parse_opengrep_output(
            last_rc, _coerce_stream_text(getattr(proc, "stdout", ""))
        )
        st = str(parsed_res.get("status") or "UNVERIFIED")
        statuses.append(st)
        if st in ("FAIL", "UNVERIFIED") and first_bad_rc is None:
            first_bad_rc = last_rc
        last_reason = str(parsed_res.get("reason") or last_reason)
        all_findings.extend(parsed_res.get("findings") or [])
    if "FAIL" in statuses:
        return _opengrep_base_payload(
            "FAIL",
            executed=True,
            passed=False,
            findings=all_findings,
            exit_code=first_bad_rc if first_bad_rc is not None else last_rc,
        )
    if "UNVERIFIED" in statuses:
        return _opengrep_base_payload(
            "UNVERIFIED",
            executed=False,
            passed=None,
            findings=all_findings,
            exit_code=first_bad_rc if first_bad_rc is not None else last_rc,
            reason=last_reason or None,
        )
    return _opengrep_base_payload(
        "PASS", executed=True, passed=True, findings=all_findings, exit_code=last_rc
    )


__all__ = [
    "run_opengrep_scan",
]
