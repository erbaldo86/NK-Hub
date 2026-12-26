# -*- coding: utf-8 -*-
# [ROLE]: Deterministic AppSec scanner engine for app/deploy checks and offline-safe npm audit.
"""Motore AppSec deterministico per app/deploy e npm audit offline-safe (A5)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.ast_guard_validator.appsec_scanner_parsers import (  # noqa: F401
    _BANDIT_EXCLUDES,
    _BANDIT_TARGET_DIRS,
    _EXCLUDE_PARTS,
    _PY_PROJ_FILENAMES,
    _PY_REQ_FILENAMES,
    _PYTHON_USER_TOOLS,
    _SCANNER_FINDING_EXTRACTORS,
    _extract_bandit_findings,
    _extract_gitleaks_findings,
    _extract_pip_audit_findings,
    _extract_scanner_findings,
    _extract_semgrep_findings,
    _gitleaks_cmd,
    _parse_single_scanner_result,
    _pip_audit_cmd,
    _resolve_bandit_targets,
    _resolve_python_manifest,
    _resolve_python_tool_bin,
    _scanner_cmd,
    _score_gitleaks_or_pip,
    _score_parsed_scanner_payload,
    _user_scripts_fallback_dirs,
)
from _internal.ast_guard_validator.external_appsec_runners import (  # noqa: F401
    _EXTERNAL_SCANNERS,
    _MAX_SCAN_TIMEOUT_SEC,
    _NK_GITLEAKS_CONFIG_TOML,
    _ORIG_SUBPROCESS_RUN,
    _WSL_DISTRO_CACHE,
    _WSL_NO_DISTRO_TOKENS,
    _WSL_SAFE_BIN_RE,
    _decode_wsl_bytes,
    _decode_wsl_list_output,
    _exec_external_scanner_cmd,
    _exec_scanners_map,
    _exec_wsl_semgrep,
    _is_windows_os,
    _maybe_run_semgrep_wsl,
    _maybe_set_tool_missing_reason,
    _missing_scanner_result,
    _prepare_external_scanner,
    _probe_wsl_distro_uncached,
    _resolve_tool_missing_reason,
    _run_single_external_scanner,
    _should_use_nk_gitleaks_cfg,
    _win_semgrep_unsupported,
    has_installed_wsl_distro,
    run_external_appsec_scanners,
)
from _internal.ast_guard_validator.npm_audit_runner import (  # noqa: F401
    _LOCK_PM_SPECS,
    _MAX_NPM_AUDIT_TIMEOUT,
    _OFFLINE_ERR_TOKENS,
    _extract_audit_vulns,
    _parse_npm_audit_output,
    _resolve_fe_dir_safe,
    _unverified_audit,
    run_npm_audit_safe,
)
from _internal.ast_guard_validator.opengrep_runner import (  # noqa: F401
    _OG_SECRET_ENV,
    _OPENGREP_INSTALL_HINT,
    _OPENGREP_RULES_REL,
    _ORIG_SHUTIL_WHICH,
    _coerce_stream_text,
    _default_audit_run,
    _is_safe_bin_entry,
    _normalize_opengrep_findings,
    _opengrep_base_payload,
    _parse_opengrep_output,
    _resolve_opengrep_bin,
    _resolve_opengrep_rules,
    _sanitized_scanner_env,
    run_opengrep_scan,
)
from _internal.nk_common.io import is_reparse_entry

_APP_ROOT_DIRS: Tuple[str, ...] = (
    "src",
    "src_app",
    "app",
    "components",
    "lib",
    "pages",
    "frontend",
    "backend",
    "packages",
    "apps",
    "server",
    "scripts",
)
_JS_TS_EXTENSIONS = frozenset((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"))
_APP_EXTENSIONS = _JS_TS_EXTENSIONS | frozenset((".py", ".env", ".yml", ".yaml", ".json"))
_SKIP_VENDOR_DIRS = frozenset(
    ("node_modules", ".next", "dist", "build", "__pycache__", ".git", ".staging", ".wal")
)
_SECRET_RE = re.compile(
    r"(?:AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|gh[opusr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|sk-(?:proj|ant)-[A-Za-z0-9_-]{20,}"
    r"|sk-[A-Za-z0-9]{32,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)"
)
_JWT_NONE_RE = re.compile(
    r"algorithms\s*=\s*\[[^\]]*[\"']none[\"'][^\]]*\]|verify_signature[\"']?\s*:\s*False|jwt\.decode\([^)]*verify\s*=\s*False",
    re.IGNORECASE,
)
_CORS_ORIG_RE = re.compile(
    r"(?:allow_origins\s*=\s*\[\s*[\"']\*[\"']\s*\]|Access-Control-Allow-Origin[\"':\s]+\*)"
)
_CORS_CRED_RE = re.compile(
    r"(?:allow_credentials\s*=\s*True|Access-Control-Allow-Credentials[\"':\s]+true)", re.IGNORECASE
)
_DOCKER_CHMOD777_RE = re.compile(r"\bchmod\s+(?:-[A-Za-z]+\s+)*0?777\b", re.IGNORECASE)
_DOCKER_PIPE_RE = re.compile(r"(?:(?:curl|wget)\b[^\n|]*\|\s*(?:sh|bash)\b)", re.IGNORECASE)
_XSS_SINK_RE = re.compile(
    r"(?:dangerouslySetInnerHTML\b|\.(?:innerHTML|outerHTML)\s*(?:\+=(?!=)|=(?!=))|\binsertAdjacentHTML\s*\(|\bdocument\.write(?:ln)?\s*\()",
)
_SQL_KW_RE = re.compile(
    r"\b(?:SELECT\b.*\bFROM|INSERT\s+INTO|UPDATE\b.*\bSET|DELETE\s+FROM)\b", re.IGNORECASE
)
_SQL_FSTR_START_RE = re.compile(r"""(?:[fF]["']|`)""")
_SQL_CONCAT_RE = re.compile(
    r"""["'][^"']*\b(?:SELECT\b.*\bFROM|INSERT\s+INTO|UPDATE\b.*\bSET|DELETE\s+FROM)\b[^"']*["']\s*(?:%|\.format\s*\(|\+\s*(?!["']))""",
    re.IGNORECASE,
)
_SSRF_CALL_RE = re.compile(
    r"""((?:requests\.(?:get|post|put|delete|patch|request)|httpx\.(?:get|post|put|delete|patch|request)|urllib\.request\.urlopen|(?<!\.)\bfetch))\s*\(([^)\n]+)"""
)
_SSRF_PURE_LIT_RE = re.compile(r"""^(?:["'][^"']*["']|`[^`$]*`)$""")
_SSRF_HINT_RE = re.compile(
    r"""\b(?:allowlist|whitelist|safe_url|is_safe_url|allowed_hosts?|validate_url)\b""",
    re.IGNORECASE,
)
_ROUTE_DEF_RE = re.compile(
    r"""(?:@|\b)(?:app|router)\.(?:post|put|patch|delete)\s*\(\s*["']([^"']+)["']""", re.IGNORECASE
)
_ROUTE_BOUNDARY_RE = re.compile(
    r"""^\s*(?:@(?:app|router)\.|(?:app|router)\.(?:get|post|put|patch|delete)\s*\()""",
    re.IGNORECASE,
)
_ROUTE_EXEMPT_RE = re.compile(
    r"""^/(?:api/)?(?:health|healthz|ready|readyz|live|login|signin|ping)(?:/|$)""", re.IGNORECASE
)
_ROUTE_AUTH_RE = re.compile(
    r"""\b(?:Depends|Security|current_user|get_current_user|require_auth|verify_signature|api_key|login_required|authenticated|require_permission|check_auth)\b""",
    re.IGNORECASE,
)


def _is_dockerfile_name(name: str) -> bool:
    low = name.lower()
    return low.startswith(("dockerfile", "docker-compose")) or low.endswith("dockerfile")


def _walk_app_subdir(sub: Path, targets: List[Path], max_files: int) -> None:
    if is_reparse_entry(sub):
        return
    for walk_root, dirs, files in os.walk(sub, followlinks=False):
        wp = Path(walk_root)
        dirs[:] = sorted(
            d for d in dirs if d not in _SKIP_VENDOR_DIRS and not is_reparse_entry(wp / d)
        )
        for fn in sorted(files):
            fp = wp / fn
            if (
                not is_reparse_entry(fp)
                and fp.is_file()
                and (fp.suffix.lower() in _APP_EXTENSIONS or _is_dockerfile_name(fp.name))
            ):
                targets.append(fp)
                if len(targets) >= max_files:
                    return


def _collect_root_docker_files(root_dir: Path, targets: List[Path], max_files: int) -> None:
    if not root_dir.is_dir() or len(targets) >= max_files:
        return
    cands = [item for item in sorted(root_dir.iterdir())] + (
        [p for d in ("app",) if (root_dir / d).is_dir() for p in sorted((root_dir / d).iterdir())]
    )
    for item in cands:
        if item.is_file() and not is_reparse_entry(item) and _is_dockerfile_name(item.name):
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


def _is_inline_comment_start(line: str, i: int, n: int, ch: str, is_js_ts: bool) -> bool:
    return (ch == "#" and not is_js_ts) or (ch == "/" and i + 1 < n and line[i + 1] == "/")


def _strip_inline_comment(line: str, is_js_ts: bool = False) -> str:
    """Rimuove commenti inline # / // fuori da stringhe; in JS/TS ignora '#'."""
    q_ch, esc, n = "", False, len(line)
    for i, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if q_ch:
            if ch == "\\" and q_ch != "`":
                esc = True
            elif ch == q_ch:
                q_ch = ""
            continue
        if ch in ('"', "'", "`"):
            q_ch = ch
        elif _is_inline_comment_start(line, i, n, ch, is_js_ts):
            return line[:i]
    return line


def _collect_route_tail(lines: List[str], idx: int, end: int, is_js_ts: bool) -> List[str]:
    out, in_dec_stack = [], (not is_js_ts)
    for j in range(idx, end):
        stripped = lines[j].lstrip()
        if in_dec_stack and stripped.startswith("@"):
            out.append(_strip_inline_comment(lines[j], is_js_ts))
            continue
        if stripped:
            in_dec_stack = False
        if not in_dec_stack and _ROUTE_BOUNDARY_RE.search(lines[j]):
            break
        out.append(_strip_inline_comment(lines[j], is_js_ts))
    return out


def _extract_route_window(lines: List[str], idx: int, is_js_ts: bool = False) -> str:
    start, end = max(0, idx - 3), min(len(lines), idx + 6)
    head = [_strip_inline_comment(ln, is_js_ts) for ln in lines[start:idx]]
    return "\n".join([*head, *_collect_route_tail(lines, idx, end, is_js_ts)])


def _is_sql_interpolation(ln: str) -> bool:
    if not _SQL_KW_RE.search(ln):
        return False
    if _SQL_CONCAT_RE.search(ln):
        return True
    if not _SQL_FSTR_START_RE.search(ln):
        return False
    if "`" in ln and "${" in ln:
        return True
    return ('f"' in ln.lower() or "f'" in ln.lower()) and "{" in ln and "}" in ln


def _scan_line_appsec_rules(
    ln: str,
    idx: int,
    rel: str,
    lines: List[str],
    findings: List[Dict[str, Any]],
    is_js_ts: bool = False,
) -> None:
    if _SECRET_RE.search(ln):
        findings.append(
            {
                "rule_id": "APPSEC-HARDCODED-SECRET",
                "severity": "HIGH",
                "file_path": rel,
                "line": idx,
                "message": "Potential hardcoded secret or private key detected.",
            }
        )
    if _JWT_NONE_RE.search(ln):
        findings.append(
            {
                "rule_id": "APPSEC-INSECURE-JWT",
                "severity": "HIGH",
                "file_path": rel,
                "line": idx,
                "message": "Insecure JWT signature bypass or 'none' algorithm detected.",
            }
        )
    code_ln = _strip_inline_comment(ln, is_js_ts)
    if _is_sql_interpolation(code_ln):
        findings.append(
            {
                "rule_id": "APPSEC-SQL-INTERPOLATION",
                "severity": "HIGH",
                "file_path": rel,
                "line": idx,
                "message": "SQL interpolation or string concatenation detected.",
            }
        )
    if is_js_ts and _XSS_SINK_RE.search(code_ln):
        findings.append(
            {
                "rule_id": "APPSEC-XSS-INNERHTML",
                "severity": "HIGH",
                "file_path": rel,
                "line": idx,
                "message": (
                    "Unsafe HTML injection sink (innerHTML/dangerouslySetInnerHTML) detected."
                ),
            }
        )
    if (sm := _SSRF_CALL_RE.search(code_ln)) is not None:
        callee, args_str = sm.group(1), sm.group(2)
        parts = [p.strip() for p in args_str.split(",", 2)]
        url_arg = parts[1] if (callee.endswith(".request") and len(parts) >= 2) else parts[0]
        if not _SSRF_PURE_LIT_RE.match(url_arg) and not _SSRF_HINT_RE.search(code_ln):
            findings.append(
                {
                    "rule_id": "APPSEC-SSRF-UNVALIDATED-URL",
                    "severity": "HIGH",
                    "file_path": rel,
                    "line": idx,
                    "message": (
                        "Outbound HTTP request with non-literal URL without validation/allowlist."
                    ),
                }
            )
    if (rm := _ROUTE_DEF_RE.search(code_ln)) is not None and not _ROUTE_EXEMPT_RE.search(
        rm.group(1)
    ):
        if not _ROUTE_AUTH_RE.search(_extract_route_window(lines, idx, is_js_ts=is_js_ts)):
            findings.append(
                {
                    "rule_id": "APPSEC-UNPROTECTED-ROUTE",
                    "severity": "MEDIUM",
                    "file_path": rel,
                    "line": idx,
                    "message": (
                        "Mutating route handler lacks visible auth/Depends/middleware guard."
                    ),
                }
            )


def _should_skip_app_line(ln: str, is_js_ts: bool) -> bool:
    stripped = ln.strip()
    return stripped.startswith("//") or (not is_js_ts and stripped.startswith("#"))


def _scan_single_app_file(fp: Path, root_dir: Path) -> List[Dict[str, Any]]:
    try:
        text = fp.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    rel, findings, lines = fp.relative_to(root_dir).as_posix(), [], text.splitlines()
    if fp.name.lower().startswith("dockerfile") or fp.name.lower().endswith("dockerfile"):
        for idx, ln in enumerate(lines, start=1):
            if ln.lstrip().startswith("#"):
                continue
            if _DOCKER_CHMOD777_RE.search(ln):
                findings.append(
                    {
                        "rule_id": "APPSEC-DOCKERFILE-CHMOD-777",
                        "severity": "HIGH",
                        "file_path": rel,
                        "line": idx,
                        "message": "Unsafe chmod 777 permission in Dockerfile.",
                    }
                )
            if _DOCKER_PIPE_RE.search(ln):
                findings.append(
                    {
                        "rule_id": "APPSEC-DOCKER-ROOT",
                        "severity": "MEDIUM",
                        "file_path": rel,
                        "line": idx,
                        "message": "Unsafe remote pipe to shell in Dockerfile.",
                    }
                )
            if _SECRET_RE.search(ln):
                findings.append(
                    {
                        "rule_id": "APPSEC-HARDCODED-SECRET",
                        "severity": "HIGH",
                        "file_path": rel,
                        "line": idx,
                        "message": "Potential hardcoded secret or private key in Dockerfile.",
                    }
                )
        return findings
    if _CORS_ORIG_RE.search(text) and _CORS_CRED_RE.search(text):
        findings.append(
            {
                "rule_id": "APPSEC-WILDCARD-CORS",
                "severity": "MEDIUM",
                "file_path": rel,
                "line": 1,
                "message": "Wildcard CORS origin combined with allow_credentials.",
            }
        )
    is_js_ts = fp.suffix.lower() in _JS_TS_EXTENSIONS
    for idx, ln in enumerate(lines, start=1):
        if not _should_skip_app_line(ln, is_js_ts):
            _scan_line_appsec_rules(ln, idx, rel, lines, findings, is_js_ts=is_js_ts)
    return findings


def _collect_scoped_appsec_targets(root: Path, files: Sequence[Path], max_files: int) -> List[Path]:
    root_res = root.resolve()
    targets: List[Path] = []
    seen: set[Path] = set()
    for raw in files:
        cand = Path(raw) if Path(raw).is_absolute() else (root / raw)
        if is_reparse_entry(cand):
            continue
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if (
            resolved in seen
            or not resolved.is_relative_to(root_res)
            or not resolved.is_file()
            or is_reparse_entry(resolved)
        ):
            continue
        if resolved.suffix.lower() in _APP_EXTENSIONS or _is_dockerfile_name(resolved.name):
            seen.add(resolved)
            targets.append(resolved)
            if len(targets) >= max_files:
                break
    return targets


def scan_appsec_directory(
    root_dir: Path, *, max_files: int = 500, files: Optional[Sequence[Path]] = None
) -> Dict[str, Any]:
    """Scansiona file applicativi/deploy confinando ai root applicativi senza falsi positivi."""
    root = Path(root_dir).resolve()
    cap = max(1, int(max_files))
    if not root.is_dir():
        targets: List[Path] = []
    elif files is not None:
        targets = _collect_scoped_appsec_targets(root, files, cap)
    else:
        targets = _collect_appsec_targets(root, cap)
    if not targets:
        return {
            "executed": False,
            "status": "UNVERIFIED",
            "reason": "0_TARGETS",
            "passed": None,
            "files_scanned": 0,
            "findings": [],
            "high_or_critical_count": 0,
        }
    findings: List[Dict[str, Any]] = []
    for fp in targets:
        findings.extend(_scan_single_app_file(fp, root))
    hc = sum(1 for f in findings if f["severity"] in ("HIGH", "CRITICAL"))
    status = "PASS" if len(findings) == 0 else "FAIL"
    return {
        "executed": True,
        "status": status,
        "passed": len(findings) == 0,
        "files_scanned": len(targets),
        "findings": findings,
        "high_or_critical_count": hc,
    }


def _collect_appsec_unverified(
    static_res: Dict[str, Any],
    audit_res: Dict[str, Any],
    scanners_res: Dict[str, Any],
    run_npm_audit: bool,
    run_scanners: bool,
) -> List[str]:
    unverified_tools: List[str] = []
    if static_res.get("status") in ("UNVERIFIED", "TOOL_MISSING"):
        unverified_tools.append("static")
    if run_npm_audit and audit_res.get("status") in ("UNVERIFIED", "TOOL_MISSING"):
        unverified_tools.append("npm_audit")
    if run_scanners:
        unverified_tools.extend(scanners_res.get("unverified_tools", []))
    return unverified_tools


def _resolve_appsec_unverified_reason(
    static_res: Dict[str, Any], audit_res: Dict[str, Any], scanners_res: Dict[str, Any], status: str
) -> Optional[str]:
    if status != "UNVERIFIED":
        return None
    if audit_res.get("status") == "TOOL_MISSING" or scanners_res.get("reason") == "TOOL_MISSING":
        return "TOOL_MISSING"
    if (
        scanners_res.get("reason") == "UNSUPPORTED_OS_WINDOWS"
        and static_res.get("passed") is True
        and audit_res.get("status") not in ("UNVERIFIED", "TOOL_MISSING")
    ):
        return "UNSUPPORTED_OS_WINDOWS"
    return "0_TARGETS" if static_res.get("reason") == "0_TARGETS" else None


def _collect_ext_scanner_findings(scanners_res: Dict[str, Any]) -> Tuple[int, List[Dict[str, Any]]]:
    hc, details = 0, []
    for item in (scanners_res.get("tools") or {}).values():
        if not isinstance(item, dict) or item.get("status") != "FAIL":
            continue
        det = item.get("findings")
        if isinstance(det, list) and det:
            details.extend(det)
            hc += sum(
                1
                for f in det
                if isinstance(f, dict)
                and str(f.get("severity") or "").upper() in ("HIGH", "CRITICAL", "ERROR")
            )
        else:
            hc += int(item.get("findings_count", 0) or 0)
    return hc, details


def _build_appsec_scan_payload(
    static_res: Dict[str, Any],
    audit_res: Dict[str, Any],
    scanners_res: Dict[str, Any],
    status: str,
    passed: Optional[bool],
    unverified_tools: List[str],
) -> Dict[str, Any]:
    ext_hc, ext_findings = _collect_ext_scanner_findings(scanners_res)
    hc = (
        int(static_res["high_or_critical_count"])
        + int(audit_res.get("high_or_critical", 0) or 0)
        + ext_hc
    )
    all_findings = [*static_res["findings"], *ext_findings]
    out: Dict[str, Any] = {
        "executed": any(bool(r.get("executed")) for r in (static_res, audit_res, scanners_res)),
        "passed": passed,
        "status": status,
        "files_scanned": static_res["files_scanned"],
        "findings": all_findings,
        "high_or_critical_count": hc,
        "npm_audit": audit_res,
        "external_scanners": scanners_res,
        "unverified_tools": unverified_tools,
    }
    if reason := _resolve_appsec_unverified_reason(static_res, audit_res, scanners_res, status):
        out["reason"] = reason
    return out


def run_appsec_scan(
    project_dir: Path,
    *,
    run_npm_audit: bool = True,
    run_scanners: bool = True,
    strict: bool = False,
    run_sub_fn: Any = None,
    timeout_sec: float = 90.0,
    os_name: Optional[str] = None,
    which_fn: Any = None,
) -> Dict[str, Any]:
    """
    Combina scan statico AppSec, audit dipendenze FE e scanner esterni con modello onesto a 3 stati.
    """
    static_res = scan_appsec_directory(project_dir)
    audit_res = (
        run_npm_audit_safe(project_dir, run_sub_fn=run_sub_fn, timeout_sec=timeout_sec)
        if run_npm_audit
        else {"executed": False, "status": "SKIPPED", "passed": True, "high_or_critical": 0}
    )
    scanners_res = (
        run_external_appsec_scanners(
            project_dir,
            run_sub_fn=run_sub_fn,
            timeout_sec=timeout_sec,
            os_name=os_name,
            which_fn=which_fn,
        )
        if run_scanners
        else {
            "executed": False,
            "status": "SKIPPED",
            "passed": True,
            "tools": {},
            "unverified_tools": [],
            "failed_tools": [],
        }
    )
    unverified_tools = _collect_appsec_unverified(
        static_res, audit_res, scanners_res, run_npm_audit, run_scanners
    )
    has_fail = (
        (static_res.get("passed") is False)
        or (audit_res.get("passed") is False)
        or (scanners_res.get("passed") is False)
    )
    passed: Optional[bool]
    if has_fail:
        status, passed = "FAIL", False
    elif unverified_tools:
        status, passed = ("FAIL", False) if strict else ("UNVERIFIED", None)
    else:
        status, passed = "PASS", True
    return _build_appsec_scan_payload(
        static_res, audit_res, scanners_res, status, passed, unverified_tools
    )


__all__ = [
    "has_installed_wsl_distro",
    "run_appsec_scan",
    "run_external_appsec_scanners",
    "run_npm_audit_safe",
    "run_opengrep_scan",
    "scan_appsec_directory",
]
