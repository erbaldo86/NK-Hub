# -*- coding: utf-8 -*-
"""Motore AppSec deterministico per app/deploy e npm audit offline-safe (A5)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.io import is_reparse_entry

_ORIG_SHUTIL_WHICH = shutil.which
_ORIG_SUBPROCESS_RUN = subprocess.run
_PYTHON_USER_TOOLS = frozenset(("bandit", "pip-audit", "ruff", "mypy"))
_BANDIT_TARGET_DIRS: Tuple[str, ...] = ("scripts", "src", "src_app", "app", "backend/src", "server", "lib")
_EXCLUDE_PARTS: Tuple[str, ...] = ("tests", "backend/tests", ".venv", "venv", "node_modules", ".git", ".staging", ".wal", "build", "dist", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache")
_BANDIT_EXCLUDES: str = ",".join(_EXCLUDE_PARTS)
_PY_REQ_FILENAMES: Tuple[str, ...] = ("requirements.txt", "requirements-prod.txt", "requirements-dev.txt")
_PY_PROJ_FILENAMES: Tuple[str, ...] = ("pyproject.toml", "setup.py", "setup.cfg", "Pipfile.lock", "poetry.lock", "uv.lock")

_APP_ROOT_DIRS: Tuple[str, ...] = ("src", "src_app", "app", "components", "lib", "pages", "frontend", "backend", "packages", "apps", "server", "scripts")
_JS_TS_EXTENSIONS = frozenset((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"))
_APP_EXTENSIONS = _JS_TS_EXTENSIONS | frozenset((".py", ".env", ".yml", ".yaml", ".json"))
_SKIP_VENDOR_DIRS = frozenset(("node_modules", ".next", "dist", "build", "__pycache__", ".git", ".staging", ".wal"))
_SECRET_RE = re.compile(
    r"(?:AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|gh[opusr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|sk-(?:proj|ant)-[A-Za-z0-9_-]{20,}"
    r"|sk-[A-Za-z0-9]{32,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)"
)
_JWT_NONE_RE = re.compile(r"algorithms\s*=\s*\[[^\]]*[\"']none[\"'][^\]]*\]|verify_signature[\"']?\s*:\s*False|jwt\.decode\([^)]*verify\s*=\s*False", re.IGNORECASE)
_CORS_ORIG_RE = re.compile(r"(?:allow_origins\s*=\s*\[\s*[\"']\*[\"']\s*\]|Access-Control-Allow-Origin[\"':\s]+\*)")
_CORS_CRED_RE = re.compile(r"(?:allow_credentials\s*=\s*True|Access-Control-Allow-Credentials[\"':\s]+true)", re.IGNORECASE)
_DOCKER_CHMOD777_RE = re.compile(r"\bchmod\s+(?:-[A-Za-z]+\s+)*0?777\b", re.IGNORECASE)
_DOCKER_PIPE_RE = re.compile(r"(?:(?:curl|wget)\b[^\n|]*\|\s*(?:sh|bash)\b)", re.IGNORECASE)
_XSS_SINK_RE = re.compile(
    r"(?:dangerouslySetInnerHTML\b|\.(?:innerHTML|outerHTML)\s*(?:\+=(?!=)|=(?!=))|\binsertAdjacentHTML\s*\(|\bdocument\.write(?:ln)?\s*\()",
)
_SQL_KW_RE = re.compile(r"\b(?:SELECT\b.*\bFROM|INSERT\s+INTO|UPDATE\b.*\bSET|DELETE\s+FROM)\b", re.IGNORECASE)
_SQL_FSTR_START_RE = re.compile(r"""(?:[fF]["']|`)""")
_SQL_CONCAT_RE = re.compile(
    r"""["'][^"']*\b(?:SELECT\b.*\bFROM|INSERT\s+INTO|UPDATE\b.*\bSET|DELETE\s+FROM)\b[^"']*["']\s*(?:%|\.format\s*\(|\+\s*(?!["']))""",
    re.IGNORECASE,
)
_SSRF_CALL_RE = re.compile(
    r"""((?:requests\.(?:get|post|put|delete|patch|request)|httpx\.(?:get|post|put|delete|patch|request)|urllib\.request\.urlopen|(?<!\.)\bfetch))\s*\(([^)\n]+)"""
)
_SSRF_PURE_LIT_RE = re.compile(r"""^(?:["'][^"']*["']|`[^`$]*`)$""")
_SSRF_HINT_RE = re.compile(r"""\b(?:allowlist|whitelist|safe_url|is_safe_url|allowed_hosts?|validate_url)\b""", re.IGNORECASE)
_ROUTE_DEF_RE = re.compile(r"""(?:@|\b)(?:app|router)\.(?:post|put|patch|delete)\s*\(\s*["']([^"']+)["']""", re.IGNORECASE)
_ROUTE_BOUNDARY_RE = re.compile(r"""^\s*(?:@(?:app|router)\.|(?:app|router)\.(?:get|post|put|patch|delete)\s*\()""", re.IGNORECASE)
_ROUTE_EXEMPT_RE = re.compile(r"""^/(?:api/)?(?:health|healthz|ready|readyz|live|login|signin|ping)(?:/|$)""", re.IGNORECASE)
_ROUTE_AUTH_RE = re.compile(
    r"""\b(?:Depends|Security|current_user|get_current_user|require_auth|verify_signature|api_key|login_required|authenticated|require_permission|check_auth)\b""",
    re.IGNORECASE,
)
_OFFLINE_ERR_TOKENS: Tuple[str, ...] = (
    "ENOTFOUND", "EAI_AGAIN", "ETIMEDOUT", "ENETUNREACH", "ECONNRESET", "audit endpoint returned an error", "ConnectionError",
    "ConnectTimeout", "MaxRetryError", "NameResolutionError", "NewConnectionError", "SSLError", "ProxyError", "Failed to establish a new connection",
)
_MAX_NPM_AUDIT_TIMEOUT = 15.0
_EXTERNAL_SCANNERS: Tuple[str, ...] = ("bandit", "semgrep", "gitleaks", "pip-audit")
_LOCK_PM_SPECS: Tuple[Tuple[str, str], ...] = (("package-lock.json", "npm"), ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"))
_WSL_NO_DISTRO_TOKENS: Tuple[str, ...] = ("no installed distributions", "non ha distribuzioni")
_WSL_DISTRO_CACHE: Dict[str, bool] = {}
_WSL_SAFE_BIN_RE = re.compile(r"^/[A-Za-z0-9_./+-]+$")
_NK_GITLEAKS_CONFIG_TOML = (
    "[extend]\nuseDefault = true\n\n[[allowlists]]\n"
    'description = "NK Hub public SHA-256 lock manifest entries (match-scoped, no file skip)"\n'
    'regexTarget = "match"\nregexes = [\n  \'\'\'^[a-zA-Z0-9_./-]+\\.py":\\s*"[0-9a-f]{64}"$\'\'\',\n]\n\n[[allowlists]]\n'
    'description = "NK Hub episodic capsule ID keys (match-scoped, no file skip)"\n'
    'regexTarget = "match"\nregexes = [\n  \'\'\'^key":\\s*"ep_[0-9]{10}_[0-9a-f]{6}"$\'\'\',\n]\n'
)


def _is_dockerfile_name(name: str) -> bool:
    low = name.lower()
    return low.startswith(("dockerfile", "docker-compose")) or low.endswith("dockerfile")


def _walk_app_subdir(sub: Path, targets: List[Path], max_files: int) -> None:
    if is_reparse_entry(sub):
        return
    for walk_root, dirs, files in os.walk(sub, followlinks=False):
        wp = Path(walk_root)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_VENDOR_DIRS and not is_reparse_entry(wp / d))
        for fn in sorted(files):
            fp = wp / fn
            if not is_reparse_entry(fp) and fp.is_file() and (fp.suffix.lower() in _APP_EXTENSIONS or _is_dockerfile_name(fp.name)):
                targets.append(fp)
                if len(targets) >= max_files:
                    return


def _collect_root_docker_files(root_dir: Path, targets: List[Path], max_files: int) -> None:
    if not root_dir.is_dir() or len(targets) >= max_files:
        return
    cands = [item for item in sorted(root_dir.iterdir())] + ([p for d in ("app",) if (root_dir / d).is_dir() for p in sorted((root_dir / d).iterdir())])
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
    ln: str, idx: int, rel: str, lines: List[str], findings: List[Dict[str, Any]], is_js_ts: bool = False,
) -> None:
    if _SECRET_RE.search(ln):
        findings.append({"rule_id": "APPSEC-HARDCODED-SECRET", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Potential hardcoded secret or private key detected."})
    if _JWT_NONE_RE.search(ln):
        findings.append({"rule_id": "APPSEC-INSECURE-JWT", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Insecure JWT signature bypass or 'none' algorithm detected."})
    code_ln = _strip_inline_comment(ln, is_js_ts)
    if _is_sql_interpolation(code_ln):
        findings.append({"rule_id": "APPSEC-SQL-INTERPOLATION", "severity": "HIGH", "file_path": rel, "line": idx, "message": "SQL interpolation or string concatenation detected."})
    if is_js_ts and _XSS_SINK_RE.search(code_ln):
        findings.append({"rule_id": "APPSEC-XSS-INNERHTML", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Unsafe HTML injection sink (innerHTML/dangerouslySetInnerHTML) detected."})
    if (sm := _SSRF_CALL_RE.search(code_ln)) is not None:
        callee, args_str = sm.group(1), sm.group(2)
        parts = [p.strip() for p in args_str.split(",", 2)]
        url_arg = parts[1] if (callee.endswith(".request") and len(parts) >= 2) else parts[0]
        if not _SSRF_PURE_LIT_RE.match(url_arg) and not _SSRF_HINT_RE.search(code_ln):
            findings.append({"rule_id": "APPSEC-SSRF-UNVALIDATED-URL", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Outbound HTTP request with non-literal URL without validation/allowlist."})
    if (rm := _ROUTE_DEF_RE.search(code_ln)) is not None and not _ROUTE_EXEMPT_RE.search(rm.group(1)):
        if not _ROUTE_AUTH_RE.search(_extract_route_window(lines, idx, is_js_ts=is_js_ts)):
            findings.append({"rule_id": "APPSEC-UNPROTECTED-ROUTE", "severity": "MEDIUM", "file_path": rel, "line": idx, "message": "Mutating route handler lacks visible auth/Depends/middleware guard."})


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
                findings.append({"rule_id": "APPSEC-DOCKERFILE-CHMOD-777", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Unsafe chmod 777 permission in Dockerfile."})
            if _DOCKER_PIPE_RE.search(ln):
                findings.append({"rule_id": "APPSEC-DOCKER-ROOT", "severity": "MEDIUM", "file_path": rel, "line": idx, "message": "Unsafe remote pipe to shell in Dockerfile."})
            if _SECRET_RE.search(ln):
                findings.append({"rule_id": "APPSEC-HARDCODED-SECRET", "severity": "HIGH", "file_path": rel, "line": idx, "message": "Potential hardcoded secret or private key in Dockerfile."})
        return findings
    if _CORS_ORIG_RE.search(text) and _CORS_CRED_RE.search(text):
        findings.append({"rule_id": "APPSEC-WILDCARD-CORS", "severity": "MEDIUM", "file_path": rel, "line": 1, "message": "Wildcard CORS origin combined with allow_credentials."})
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
        if resolved in seen or not resolved.is_relative_to(root_res) or not resolved.is_file() or is_reparse_entry(resolved):
            continue
        if resolved.suffix.lower() in _APP_EXTENSIONS or _is_dockerfile_name(resolved.name):
            seen.add(resolved)
            targets.append(resolved)
            if len(targets) >= max_files:
                break
    return targets


def scan_appsec_directory(root_dir: Path, *, max_files: int = 500, files: Optional[Sequence[Path]] = None) -> Dict[str, Any]:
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
        return {"executed": False, "status": "UNVERIFIED", "reason": "0_TARGETS", "passed": None, "files_scanned": 0, "findings": [], "high_or_critical_count": 0}
    findings: List[Dict[str, Any]] = []
    for fp in targets:
        findings.extend(_scan_single_app_file(fp, root))
    hc = sum(1 for f in findings if f["severity"] in ("HIGH", "CRITICAL"))
    status = "PASS" if len(findings) == 0 else "FAIL"
    return {"executed": True, "status": status, "passed": len(findings) == 0, "files_scanned": len(targets), "findings": findings, "high_or_critical_count": hc}


def _default_audit_run(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout_sec, shell=False)


def _resolve_fe_dir_safe(project_dir: Path) -> Path:
    try:
        from _internal.dast_sandbox_runner import project_profile as _pp
        if callable(fn := getattr(_pp, "resolve_frontend_dir", None)) and (fe := fn(project_dir)) is not None:
            return Path(fe)
    except ImportError:
        pass
    return Path(project_dir)


def _unverified_audit(reason: str, *, status: str = "UNVERIFIED", executed: bool = False) -> Dict[str, Any]:
    return {"executed": executed, "status": status, "passed": None, "high_or_critical": 0, "reason": reason}


def _extract_audit_vulns(stdout: str, pm: str) -> Optional[Dict[str, Any]]:
    text = stdout.strip()
    if pm == "yarn" and "\n" in text:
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
    if isinstance(payload.get("error"), dict) and any(tok in str(payload["error"]) for tok in _OFFLINE_ERR_TOKENS):
        return {"__offline__": True}
    vulns = (payload.get("metadata") or {}).get("vulnerabilities") if isinstance(payload, dict) else None
    return vulns if isinstance(vulns, dict) else None


def _parse_npm_audit_output(stdout: str, stderr: str, pm: str = "npm") -> Dict[str, Any]:
    vulns = _extract_audit_vulns(stdout, pm)
    if vulns is not None:
        if vulns.get("__offline__"):
            return _unverified_audit(f"{pm}_audit_endpoint_offline")
        hc = int(vulns.get("high", 0) or 0) + int(vulns.get("critical", 0) or 0)
        return {"executed": True, "status": "PASS" if hc == 0 else "FAIL", "passed": hc == 0, "high_or_critical": hc}
    if any(tok in stderr for tok in _OFFLINE_ERR_TOKENS) or any(tok in stdout for tok in _OFFLINE_ERR_TOKENS):
        return _unverified_audit(f"{pm}_audit_offline")
    return _unverified_audit(f"{pm}_audit_missing_metadata")


def run_npm_audit_safe(project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 15.0) -> Dict[str, Any]:
    """Esegue npm/pnpm/yarn audit --json isolato con fail-honest 3-stati (PASS/UNVERIFIED/FAIL)."""
    fe_dir = _resolve_fe_dir_safe(Path(project_dir))
    lock_pm = next((pm for lf, pm in _LOCK_PM_SPECS if (fe_dir / lf).is_file()), "")
    if not ((fe_dir / "package.json").is_file() and lock_pm):
        return _unverified_audit("no_lockfile")
    pm_bin = shutil.which(lock_pm)
    if run_sub_fn is None and pm_bin is None:
        return _unverified_audit(f"{lock_pm}_missing", status="TOOL_MISSING")
    eff_timeout = min(max(1.0, float(timeout_sec)), _MAX_NPM_AUDIT_TIMEOUT)
    run_fn = run_sub_fn or _default_audit_run
    exe = (pm_bin or lock_pm) if run_sub_fn is None else lock_pm
    with tempfile.TemporaryDirectory(prefix="nk_npm_audit_") as tmpd:
        empty_rc = Path(tmpd) / ".empty_npmrc"
        empty_rc.write_text("", encoding="ascii")
        cmd = [exe, "audit", "--json", "--omit=dev", f"--userconfig={empty_rc}"] if lock_pm == "npm" else [exe, "audit", "--json"]
        env = _sanitized_scanner_env({"NPM_CONFIG_IGNORE_SCRIPTS": "true", "NPM_CONFIG_AUDIT_LEVEL": "high"})
        try:
            proc = run_fn(cmd, cwd=fe_dir, env=env, timeout_sec=eff_timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return _unverified_audit(type(exc).__name__)
    return _parse_npm_audit_output(str(getattr(proc, "stdout", "") or ""), str(getattr(proc, "stderr", "") or ""), pm=lock_pm)


def _user_scripts_fallback_dirs() -> Tuple[Path, ...]:
    scheme = "nt_user" if os.name == "nt" else "posix_user"
    dirs: List[Path] = []
    if user_sc := sysconfig.get_path("scripts", scheme):
        dirs.append(Path(user_sc))
    dirs.append(Path(sys.executable).resolve().parent / ("Scripts" if os.name == "nt" else "bin"))
    return tuple(dict.fromkeys(dirs))


def _is_safe_bin_entry(cand: Path) -> bool:
    if not cand.is_file() or is_reparse_entry(cand):
        return False
    par = cand.parent
    return not is_reparse_entry(par) and not is_reparse_entry(par.parent)


def _resolve_python_tool_bin(
    tool: str, *, which_fn: Any = None, env: Optional[Mapping[str, str]] = None, fallback_dirs: Optional[Sequence[Path]] = None,
) -> Optional[str]:
    eff_which = which_fn or shutil.which
    if found := eff_which(tool):
        return found
    if (which_fn is None and shutil.which is not _ORIG_SHUTIL_WHICH) or tool not in _PYTHON_USER_TOOLS:
        return None
    eff_env = os.environ if env is None else env
    if not any(Path(p).is_dir() for p in eff_env.get("PATH", "").split(os.pathsep) if p):
        return None
    names = (f"{tool}.exe", tool) if os.name == "nt" else (tool,)
    for base in (fallback_dirs if fallback_dirs is not None else _user_scripts_fallback_dirs()):
        for nm in names:
            cand = base / nm
            if _is_safe_bin_entry(cand):
                return str(cand)
    return None


def _resolve_bandit_targets(proj: Optional[Path]) -> List[str]:
    if proj is None or not proj.is_dir():
        return ["."]
    found = [rel for rel in _BANDIT_TARGET_DIRS if (cand := proj / rel).is_dir() and not is_reparse_entry(cand)]
    return found or ["."]


def _resolve_python_manifest(proj: Path) -> Optional[Tuple[str, Path]]:
    for cand_dir in (proj, proj / "backend"):
        if not cand_dir.is_dir() or is_reparse_entry(cand_dir):
            continue
        for fn in _PY_REQ_FILENAMES:
            fp = cand_dir / fn
            if not is_reparse_entry(fp) and fp.is_file():
                return ("req", fp)
        for fn in _PY_PROJ_FILENAMES:
            fp = cand_dir / fn
            if not is_reparse_entry(fp) and fp.is_file():
                return ("proj", cand_dir)
    return None


def _gitleaks_cmd(exe: str, gitleaks_cfg: Optional[Path]) -> List[str]:
    cmd = [exe, "detect", "--no-git", "--source", ".", "--report-format", "json", "--report-path", "-"]
    return [*cmd, "--config", str(gitleaks_cfg)] if gitleaks_cfg is not None else cmd


def _pip_audit_cmd(exe: str, py_manifest: Optional[Tuple[str, Path]]) -> List[str]:
    if py_manifest is None:
        return [exe, "--format", "json"]
    return [exe, "-r", str(py_manifest[1]), "--format", "json"] if py_manifest[0] == "req" else [exe, "--format", "json", str(py_manifest[1])]


def _scanner_cmd(
    tool: str, binary: Optional[str], proj: Optional[Path] = None,
    *, py_manifest: Optional[Tuple[str, Path]] = None, gitleaks_cfg: Optional[Path] = None,
) -> List[str]:
    exe = binary or tool
    if tool == "bandit":
        return [exe, "-r", *_resolve_bandit_targets(proj), "-x", _BANDIT_EXCLUDES, "-ll", "-f", "json", "-q", "-s", "B101"]
    if tool == "semgrep":
        return [exe, "--config", "auto", "--json", "--quiet", "."]
    return _gitleaks_cmd(exe, gitleaks_cfg) if tool == "gitleaks" else _pip_audit_cmd(exe, py_manifest)


def _extract_bandit_findings(parsed: Any) -> List[Dict[str, Any]]:
    rows = parsed.get("results") if isinstance(parsed, dict) else None
    if not isinstance(rows, list):
        return []
    return [
        {"tool": "bandit", "rule_id": str(r.get("test_id") or ""), "severity": str(r.get("issue_severity") or "MEDIUM").upper(), "file_path": str(r.get("filename") or ""), "line": int(r.get("line_number") or 0), "message": str(r.get("issue_text") or "")}
        for r in rows if isinstance(r, dict)
    ]


def _extract_semgrep_findings(parsed: Any) -> List[Dict[str, Any]]:
    rows = parsed.get("results") if isinstance(parsed, dict) else None
    if not isinstance(rows, list):
        return []
    out: List[Dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        st = r["start"] if isinstance(r.get("start"), dict) else {}
        ex = r["extra"] if isinstance(r.get("extra"), dict) else {}
        out.append({"tool": "semgrep", "rule_id": str(r.get("check_id") or ""), "severity": str(ex.get("severity") or "MEDIUM").upper(), "file_path": str(r.get("path") or ""), "line": int(st.get("line") or 0), "message": str(ex.get("message") or "")})
    return out


def _extract_gitleaks_findings(parsed: Any) -> List[Dict[str, Any]]:
    raw_items = parsed if isinstance(parsed, list) else (parsed.get("results") if isinstance(parsed, dict) else None)
    if not isinstance(raw_items, list):
        return []
    return [
        {"tool": "gitleaks", "rule_id": str(r.get("RuleID") or r.get("rule_id") or "secret"), "severity": "HIGH", "file_path": str(r.get("File") or r.get("file") or ""), "line": int(r.get("StartLine") or r.get("line") or 0), "message": str(r.get("Description") or r.get("message") or "Secret detected")}
        for r in raw_items if isinstance(r, dict)
    ]


def _extract_pip_audit_findings(parsed: Any) -> List[Dict[str, Any]]:
    deps = parsed.get("dependencies") if isinstance(parsed, dict) else None
    if not isinstance(deps, list):
        return []
    out: List[Dict[str, Any]] = []
    for d in deps:
        vulns = d.get("vulns") if isinstance(d, dict) else None
        if isinstance(vulns, list):
            pkg = str(d.get("name") or "")
            out.extend({"tool": "pip-audit", "rule_id": str(v.get("id") or "vuln"), "severity": "HIGH", "file_path": pkg, "line": 0, "message": str(v.get("description") or "")[:200]} for v in vulns if isinstance(v, dict))
    return out


_SCANNER_FINDING_EXTRACTORS = {
    "bandit": _extract_bandit_findings,
    "semgrep": _extract_semgrep_findings,
    "gitleaks": _extract_gitleaks_findings,
    "pip-audit": _extract_pip_audit_findings,
}


def _extract_scanner_findings(tool: str, parsed: Any) -> List[Dict[str, Any]]:
    fn = _SCANNER_FINDING_EXTRACTORS.get(tool)
    return fn(parsed) if fn is not None else []


def _score_gitleaks_or_pip(tool: str, rc: int, parsed: Any) -> Optional[Tuple[int, Optional[bool], Optional[str]]]:
    if tool == "gitleaks" and isinstance(parsed, list):
        cnt = len(parsed)
        return (0, None, f"exit_{rc}_empty") if (cnt == 0 and rc != 0) else (cnt, (cnt == 0) and (rc == 0), None)
    if tool == "gitleaks" and isinstance(parsed, dict) and isinstance(parsed.get("results"), list):
        cnt = len(parsed["results"])
        return (0, None, f"exit_{rc}_empty") if (cnt == 0 and rc != 0) else (cnt, (cnt == 0) and (rc == 0), None)
    if tool == "pip-audit" and isinstance(parsed, dict) and isinstance(parsed.get("dependencies"), list):
        cnt = sum(len(d.get("vulns", [])) for d in parsed["dependencies"] if isinstance(d, dict) and isinstance(d.get("vulns"), list))
        return (0, None, f"exit_{rc}_empty") if (cnt == 0 and rc != 0) else (cnt, (cnt == 0) and (rc == 0), None)
    return None


def _score_parsed_scanner_payload(tool: str, rc: int, parsed: Any) -> Tuple[int, Optional[bool], Optional[str]]:
    if tool in ("bandit", "semgrep") and isinstance(parsed, dict) and isinstance(parsed.get("results"), list):
        cnt = len(parsed["results"])
        if cnt == 0 and rc != 0:
            return 0, None, f"exit_{rc}_empty"
        return cnt, (cnt == 0) and (rc == 0), None
    if (res := _score_gitleaks_or_pip(tool, rc, parsed)) is not None:
        return res
    return 0, None, "invalid_or_empty_json"


def _parse_single_scanner_result(tool: str, rc: int, stdout: str, stderr: str) -> Dict[str, Any]:
    text = stdout.strip()
    try:
        parsed = json.loads(text) if text.startswith(("{", "[")) else None
    except ValueError:
        parsed = None
    if parsed is None and (any(tok in stderr for tok in _OFFLINE_ERR_TOKENS) or any(tok in stdout for tok in _OFFLINE_ERR_TOKENS)):
        return {"tool": tool, "executed": False, "status": "UNVERIFIED", "passed": None, "findings_count": 0, "reason": f"{tool}_offline"}
    cnt, ok, reason = _score_parsed_scanner_payload(tool, rc, parsed)
    status = "UNVERIFIED" if ok is None else ("PASS" if ok else "FAIL")
    out: Dict[str, Any] = {"tool": tool, "executed": ok is not None, "status": status, "passed": ok, "findings_count": cnt, "exit_code": rc}
    if det := _extract_scanner_findings(tool, parsed):
        out["findings"] = det
    if reason:
        out["reason"] = reason
    return out


def _collect_appsec_unverified(
    static_res: Dict[str, Any], audit_res: Dict[str, Any], scanners_res: Dict[str, Any],
    run_npm_audit: bool, run_scanners: bool,
) -> List[str]:
    unverified_tools: List[str] = []
    if static_res.get("status") in ("UNVERIFIED", "TOOL_MISSING"):
        unverified_tools.append("static")
    if run_npm_audit and audit_res.get("status") in ("UNVERIFIED", "TOOL_MISSING"):
        unverified_tools.append("npm_audit")
    if run_scanners:
        unverified_tools.extend(scanners_res.get("unverified_tools", []))
    return unverified_tools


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
        return not any(tok in text.lower() for tok in _WSL_NO_DISTRO_TOKENS) and any(ln.strip() for ln in text.splitlines())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False


def has_installed_wsl_distro(wsl_bin: Optional[str] = None, *, run_fn: Any = subprocess.run, timeout_sec: float = 3.0) -> bool:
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
    return {"tool": "semgrep", "executed": False, "status": "TOOL_MISSING", "passed": None, "findings_count": 0, "reason": "UNSUPPORTED_OS_WINDOWS"}


def _exec_wsl_semgrep(wsl_bin: str, proj: Path, eff_timeout: float, *, run_sub_fn: Any = None) -> Dict[str, Any]:
    runner = run_sub_fn or subprocess.run
    safe_env = _sanitized_scanner_env()
    probe = runner([wsl_bin, "-e", "sh", "-c", 'PATH="$HOME/.local/bin:$PATH" command -v semgrep'], cwd=str(proj), env=safe_env, capture_output=True, timeout=min(3.0, eff_timeout), shell=False)
    probe_out = _decode_wsl_bytes(getattr(probe, "stdout", b""))
    if int(getattr(probe, "returncode", 1)) != 0 or not probe_out or not probe_out.strip():
        return _win_semgrep_unsupported()
    cand_bin = probe_out.strip().splitlines()[0].strip()
    semgrep_exe = cand_bin if _WSL_SAFE_BIN_RE.fullmatch(cand_bin) else "semgrep"
    scan = runner([wsl_bin, "-e", semgrep_exe, "--config", "auto", "--json", "--quiet", "."], cwd=str(proj), env=safe_env, capture_output=True, timeout=eff_timeout, shell=False)
    out_s = _decode_wsl_bytes(getattr(scan, "stdout", b""))
    err_s = _decode_wsl_bytes(getattr(scan, "stderr", b"")) or ""
    if out_s is None or not out_s.lstrip().startswith("{"):
        return _win_semgrep_unsupported()
    return _parse_single_scanner_result("semgrep", int(getattr(scan, "returncode", 1)), out_s, err_s)


def _maybe_run_semgrep_wsl(
    proj: Path, eff_timeout: float, *, which_fn: Any = None, has_distro_fn: Any = None, run_sub_fn: Any = None,
) -> Dict[str, Any]:
    wsl_bin = (which_fn or shutil.which)("wsl")
    distro_ok = has_distro_fn(wsl_bin, run_fn=(run_sub_fn or subprocess.run), timeout_sec=min(3.0, eff_timeout)) if has_distro_fn else (
        bool(wsl_bin) and has_installed_wsl_distro(wsl_bin, run_fn=(run_sub_fn or subprocess.run), timeout_sec=min(3.0, eff_timeout))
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
    tool: str, proj: Path, eff_timeout: float, *, os_name: Optional[str] = None, which_fn: Any = None, has_distro_fn: Any = None, run_sub_fn: Any = None,
) -> Dict[str, Any]:
    if tool == "semgrep" and _is_windows_os(os_name):
        return _maybe_run_semgrep_wsl(proj, eff_timeout, which_fn=which_fn, has_distro_fn=has_distro_fn, run_sub_fn=run_sub_fn)
    return {"tool": tool, "executed": False, "status": "TOOL_MISSING", "passed": None, "findings_count": 0, "reason": "binary_missing"}


def _should_use_nk_gitleaks_cfg(tool: str, proj: Path, run_sub_fn: Any) -> bool:
    if tool != "gitleaks" or run_sub_fn is not None:
        return False
    return (proj / "nk_tracking").is_dir() and not (proj / ".gitleaks.toml").is_file()


def _prepare_external_scanner(
    tool: str, proj: Path, run_sub_fn: Any, eff_timeout: float, *, os_name: Optional[str] = None, which_fn: Any = None,
) -> Tuple[Optional[str], Optional[Tuple[str, Path]], bool, Optional[Dict[str, Any]]]:
    binary = _resolve_python_tool_bin(tool) if which_fn is None else _resolve_python_tool_bin(tool, which_fn=which_fn)
    if not binary and (run_sub_fn is None or which_fn is not None):
        return (None, None, False, _missing_scanner_result(tool, proj, eff_timeout, os_name=os_name, which_fn=which_fn, run_sub_fn=run_sub_fn))
    py_manifest = _resolve_python_manifest(proj) if tool == "pip-audit" else None
    if tool == "pip-audit" and run_sub_fn is None and py_manifest is None:
        return (binary, None, False, {"tool": tool, "executed": False, "status": "SKIPPED", "passed": True, "findings_count": 0, "reason": "no_python_manifest"})
    return (binary, py_manifest, _should_use_nk_gitleaks_cfg(tool, proj, run_sub_fn), None)


def _exec_external_scanner_cmd(tool: str, binary: Optional[str], proj: Path, run_fn: Any, eff_timeout: float, py_manifest: Optional[Tuple[str, Path]], use_nk_gitleaks_cfg: bool) -> Any:
    safe_env = _sanitized_scanner_env()
    if use_nk_gitleaks_cfg:
        with tempfile.TemporaryDirectory(prefix="nk_gitleaks_") as tmpd:
            cfg_p = Path(tmpd) / "gitleaks.toml"
            cfg_p.write_text(_NK_GITLEAKS_CONFIG_TOML, encoding="utf-8", newline="\n")
            return run_fn(_scanner_cmd(tool, binary, proj, gitleaks_cfg=cfg_p), cwd=proj, env=safe_env, timeout_sec=eff_timeout)
    return run_fn(_scanner_cmd(tool, binary, proj, py_manifest=py_manifest), cwd=proj, env=safe_env, timeout_sec=eff_timeout)


def _coerce_stream_text(raw: Any) -> str:
    return bytes(raw).decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else (str(raw) if raw is not None else "")


def _run_single_external_scanner(
    tool: str, proj: Path, *, run_sub_fn: Any, run_fn: Any, eff_timeout: float, os_name: Optional[str] = None, which_fn: Any = None,
) -> Dict[str, Any]:
    binary, py_manifest, use_nk_gl, early = _prepare_external_scanner(tool, proj, run_sub_fn, eff_timeout, os_name=os_name, which_fn=which_fn)
    if early is not None:
        return early
    try:
        proc = _exec_external_scanner_cmd(tool, binary, proj, run_fn, eff_timeout, py_manifest, use_nk_gl)
        return _parse_single_scanner_result(tool, int(getattr(proc, "returncode", 1)), _coerce_stream_text(getattr(proc, "stdout", "")), _coerce_stream_text(getattr(proc, "stderr", "")))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"tool": tool, "executed": False, "status": "UNVERIFIED", "passed": None, "findings_count": 0, "reason": type(exc).__name__}


def _resolve_tool_missing_reason(tools_res: Dict[str, Dict[str, Any]], unverified: Sequence[str]) -> Optional[str]:
    missing = [tools_res[t] for t in unverified if tools_res[t].get("status") == "TOOL_MISSING"]
    if not missing:
        return None
    only_win = len(missing) == len(unverified) and all(m.get("reason") == "UNSUPPORTED_OS_WINDOWS" for m in missing)
    return "UNSUPPORTED_OS_WINDOWS" if only_win else "TOOL_MISSING"


def _maybe_set_tool_missing_reason(res: Dict[str, Any], tools_res: Optional[Dict[str, Dict[str, Any]]] = None, unverified: Sequence[str] = ()) -> Dict[str, Any]:
    reason = _resolve_tool_missing_reason(tools_res, unverified) if (tools_res is not None and res.get("status") == "UNVERIFIED") else None
    if reason:
        res["reason"] = reason
    return res


def _exec_scanners_map(
    proj: Path, run_sub_fn: Any, run_fn: Any, eff_timeout: float, *, os_name: Optional[str] = None, which_fn: Any = None,
) -> Dict[str, Dict[str, Any]]:
    if run_sub_fn is None and which_fn is None and subprocess.run is _ORIG_SUBPROCESS_RUN and shutil.which is _ORIG_SHUTIL_WHICH:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=len(_EXTERNAL_SCANNERS)) as pool:
            return dict(zip(_EXTERNAL_SCANNERS, pool.map(lambda t: _run_single_external_scanner(t, proj, run_sub_fn=None, run_fn=run_fn, eff_timeout=eff_timeout, os_name=os_name, which_fn=which_fn), _EXTERNAL_SCANNERS), strict=True))
    return {t: _run_single_external_scanner(t, proj, run_sub_fn=run_sub_fn, run_fn=run_fn, eff_timeout=eff_timeout, os_name=os_name, which_fn=which_fn) for t in _EXTERNAL_SCANNERS}


def run_external_appsec_scanners(
    project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 90.0, os_name: Optional[str] = None, which_fn: Any = None,
) -> Dict[str, Any]:
    """Esegue bandit, semgrep, gitleaks e pip-audit con stato onesto TOOL_MISSING/UNVERIFIED/PASS/FAIL."""
    proj = Path(project_dir)
    if not proj.is_dir():
        return {"executed": False, "status": "UNVERIFIED", "passed": None, "tools": {}, "unverified_tools": list(_EXTERNAL_SCANNERS), "failed_tools": []}
    eff_timeout, run_fn = min(max(1.0, float(timeout_sec)), 90.0), (run_sub_fn or _default_audit_run)
    tools_res = _exec_scanners_map(proj, run_sub_fn, run_fn, eff_timeout, os_name=os_name, which_fn=which_fn)
    unverified = [t for t, r in tools_res.items() if r["status"] in ("TOOL_MISSING", "UNVERIFIED")]
    failed = [t for t, r in tools_res.items() if r["status"] == "FAIL"]
    status, passed = ("FAIL", False) if failed else (("UNVERIFIED", None) if unverified else ("PASS", True))
    res: Dict[str, Any] = {"executed": any(r["executed"] for r in tools_res.values()), "status": status, "passed": passed, "tools": tools_res, "unverified_tools": unverified, "failed_tools": failed}
    return _maybe_set_tool_missing_reason(res, tools_res, unverified)


def _resolve_appsec_unverified_reason(static_res: Dict[str, Any], audit_res: Dict[str, Any], scanners_res: Dict[str, Any], status: str) -> Optional[str]:
    if status != "UNVERIFIED":
        return None
    if audit_res.get("status") == "TOOL_MISSING" or scanners_res.get("reason") == "TOOL_MISSING":
        return "TOOL_MISSING"
    if scanners_res.get("reason") == "UNSUPPORTED_OS_WINDOWS" and static_res.get("passed") is True and audit_res.get("status") not in ("UNVERIFIED", "TOOL_MISSING"):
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
            hc += sum(1 for f in det if isinstance(f, dict) and str(f.get("severity") or "").upper() in ("HIGH", "CRITICAL", "ERROR"))
        else:
            hc += int(item.get("findings_count", 0) or 0)
    return hc, details


def _build_appsec_scan_payload(static_res: Dict[str, Any], audit_res: Dict[str, Any], scanners_res: Dict[str, Any], status: str, passed: Optional[bool], unverified_tools: List[str]) -> Dict[str, Any]:
    ext_hc, ext_findings = _collect_ext_scanner_findings(scanners_res)
    hc = int(static_res["high_or_critical_count"]) + int(audit_res.get("high_or_critical", 0) or 0) + ext_hc
    all_findings = [*static_res["findings"], *ext_findings]
    out: Dict[str, Any] = {"executed": any(bool(r.get("executed")) for r in (static_res, audit_res, scanners_res)), "passed": passed, "status": status, "files_scanned": static_res["files_scanned"], "findings": all_findings, "high_or_critical_count": hc, "npm_audit": audit_res, "external_scanners": scanners_res, "unverified_tools": unverified_tools}
    if reason := _resolve_appsec_unverified_reason(static_res, audit_res, scanners_res, status):
        out["reason"] = reason
    return out


def run_appsec_scan(
    project_dir: Path, *, run_npm_audit: bool = True, run_scanners: bool = True, strict: bool = False,
    run_sub_fn: Any = None, timeout_sec: float = 90.0, os_name: Optional[str] = None, which_fn: Any = None,
) -> Dict[str, Any]:
    """Combina scan statico AppSec, audit dipendenze FE e scanner esterni con modello onesto a 3 stati."""
    static_res = scan_appsec_directory(project_dir)
    audit_res = run_npm_audit_safe(project_dir, run_sub_fn=run_sub_fn, timeout_sec=timeout_sec) if run_npm_audit else {"executed": False, "status": "SKIPPED", "passed": True, "high_or_critical": 0}
    scanners_res = run_external_appsec_scanners(project_dir, run_sub_fn=run_sub_fn, timeout_sec=timeout_sec, os_name=os_name, which_fn=which_fn) if run_scanners else {"executed": False, "status": "SKIPPED", "passed": True, "tools": {}, "unverified_tools": [], "failed_tools": []}
    unverified_tools = _collect_appsec_unverified(static_res, audit_res, scanners_res, run_npm_audit, run_scanners)
    has_fail = (static_res.get("passed") is False) or (audit_res.get("passed") is False) or (scanners_res.get("passed") is False)
    passed: Optional[bool]
    if has_fail:
        status, passed = "FAIL", False
    elif unverified_tools:
        status, passed = ("FAIL", False) if strict else ("UNVERIFIED", None)
    else:
        status, passed = "PASS", True
    return _build_appsec_scan_payload(static_res, audit_res, scanners_res, status, passed, unverified_tools)


_OPENGREP_INSTALL_HINT = r"Installa opengrep.exe v2.2.0 in %LOCALAPPDATA%\Programs\opengrep\opengrep.exe"
_OPENGREP_RULES_REL = Path("nk_genome") / "configs" / "opengrep_rules" / "nk_core_security.yml"
_OG_SECRET_ENV = (
    "KEY", "SECRET", "TOKEN", "PASS", "CREDENTIAL", "AUTH", "DATABASE_URL", "DSN",
    "COOKIE", "SESSION", "PRIVATE", "CERT", "NK_", "WEBHOOK", "REDIS", "JWT", "BEARER",
    "WSLENV", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "SMTP_",
)


def _sanitized_scanner_env(extra: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    safe = {k: v for k, v in os.environ.items() if not (k.upper().startswith("ANTIGRAVITY_") or any(t in k.upper() for t in _OG_SECRET_ENV))}
    if extra:
        safe.update(extra)
    return safe


def _resolve_opengrep_bin(which_fn: Any = None) -> Optional[str]:
    """Risolve opengrep su PATH o nella cartella locale Windows."""
    eff_which = which_fn or shutil.which
    if found := eff_which("opengrep"):
        return str(found)
    if eff_which is not _ORIG_SHUTIL_WHICH:
        return None
    candidates: List[Path] = []
    if local_app := os.environ.get("LOCALAPPDATA", "").strip():
        candidates.append(Path(local_app) / "Programs" / "opengrep" / "opengrep.exe")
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
    status: str, *, executed: bool, passed: Optional[bool], findings: List[Dict[str, Any]],
    reason: Optional[str] = None, exit_code: Optional[int] = None, install_hint: Optional[str] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "tool": "opengrep", "executed": executed, "status": status, "passed": passed,
        "findings_count": len(findings), "findings": findings,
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
        findings.append({
            "rule_id": str(item.get("check_id") or ""),
            "file": str(item.get("path") or ""),
            "line": int(start.get("line", 0) or 0) if isinstance(start, dict) else 0,
            "severity": str(extra.get("severity") or "WARNING") if isinstance(extra, dict) else "WARNING",
            "message": str(extra.get("message") or "") if isinstance(extra, dict) else "",
            "tool": "opengrep",
        })
    return findings


def _parse_opengrep_output(rc: int, stdout: str) -> Dict[str, Any]:
    if rc < 0 or rc >= 2:
        return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=[], reason=f"exit_{rc}", exit_code=rc)
    text = stdout.strip()
    try:
        parsed = json.loads(text) if text.startswith("{") else None
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("results"), list):
        return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=[], reason="parse_error", exit_code=rc)
    findings = _normalize_opengrep_findings(parsed["results"])
    if isinstance(parsed.get("errors"), list) and parsed["errors"] and not findings:
        return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=[], reason="opengrep_errors", exit_code=rc)
    if rc != 0 and not findings:
        return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=[], reason=f"exit_{rc}_empty", exit_code=rc)
    ok = len(findings) == 0
    return _opengrep_base_payload("PASS" if ok else "FAIL", executed=True, passed=ok, findings=findings, exit_code=rc)


def run_opengrep_scan(
    project_dir: Path, *, rules_path: Optional[Path] = None, files: Optional[Sequence[Path]] = None,
    run_sub_fn: Any = None, which_fn: Any = None, timeout_sec: float = 60.0,
) -> Dict[str, Any]:
    """Esegue opengrep offline con regole locali e stato onesto TOOL_MISSING/UNVERIFIED/PASS/FAIL."""
    binary = _resolve_opengrep_bin(which_fn)
    if not binary:
        return _opengrep_base_payload(
            "TOOL_MISSING", executed=False, passed=None, findings=[],
            reason="binary_missing", install_hint=_OPENGREP_INSTALL_HINT,
        )
    proj = Path(project_dir)
    rules_p = _resolve_opengrep_rules(proj, rules_path)
    if rules_p is None:
        return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=[], reason="rules_missing")
    if files is not None and not files:
        return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=[], reason="0_TARGETS")
    targets = [str(f) for f in files] if files is not None else ["."]
    eff_timeout = min(max(1.0, float(timeout_sec)), 90.0)
    run_fn = run_sub_fn or _default_audit_run
    base_cmd = [binary, "scan", "--metrics=off", "--config", str(rules_p), "--json", "--quiet", "--"]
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
    all_findings: List[Dict[str, Any]] = []
    statuses: List[str] = []
    last_rc, last_reason = 0, ""
    for chunk in batches:
        try:
            proc = run_fn([*base_cmd, *chunk], cwd=proj, env=_sanitized_scanner_env(), timeout_sec=eff_timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            if "FAIL" in statuses:
                return _opengrep_base_payload("FAIL", executed=True, passed=False, findings=all_findings, exit_code=last_rc, reason=type(exc).__name__)
            return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=all_findings, reason=type(exc).__name__)
        last_rc = int(getattr(proc, "returncode", 1))
        parsed_res = _parse_opengrep_output(last_rc, _coerce_stream_text(getattr(proc, "stdout", "")))
        statuses.append(str(parsed_res.get("status") or "UNVERIFIED"))
        last_reason = str(parsed_res.get("reason") or last_reason)
        all_findings.extend(parsed_res.get("findings") or [])
    if "FAIL" in statuses:
        return _opengrep_base_payload("FAIL", executed=True, passed=False, findings=all_findings, exit_code=last_rc)
    if "UNVERIFIED" in statuses:
        return _opengrep_base_payload("UNVERIFIED", executed=False, passed=None, findings=all_findings, exit_code=last_rc, reason=last_reason or None)
    return _opengrep_base_payload("PASS", executed=True, passed=True, findings=all_findings, exit_code=last_rc)
