# [ROLE]: External AppSec scanner command builders, binary resolvers, and JSON result parsers.
"""Risoluzione tool Python/AppSec, costruzione comandi e parsing JSON risultati scanner esterni."""

from __future__ import annotations

import json
import os
import shutil
import sys
import sysconfig
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.ast_guard_validator.npm_audit_runner import _OFFLINE_ERR_TOKENS
from _internal.ast_guard_validator.opengrep_runner import _ORIG_SHUTIL_WHICH, _is_safe_bin_entry
from _internal.nk_common.io import is_reparse_entry

_PYTHON_USER_TOOLS = frozenset(("bandit", "pip-audit", "ruff", "mypy"))
_BANDIT_TARGET_DIRS: Tuple[str, ...] = (
    "scripts",
    "src",
    "src_app",
    "app",
    "backend/src",
    "server",
    "lib",
)
_EXCLUDE_PARTS: Tuple[str, ...] = (
    "tests",
    "backend/tests",
    ".venv",
    "venv",
    "node_modules",
    ".git",
    ".staging",
    ".wal",
    "build",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
)
_BANDIT_EXCLUDES: str = ",".join(_EXCLUDE_PARTS)
_PY_REQ_FILENAMES: Tuple[str, ...] = (
    "requirements.txt",
    "requirements-prod.txt",
    "requirements-dev.txt",
)
_PY_PROJ_FILENAMES: Tuple[str, ...] = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "Pipfile.lock",
    "poetry.lock",
    "uv.lock",
)


def _user_scripts_fallback_dirs() -> Tuple[Path, ...]:
    scheme = "nt_user" if os.name == "nt" else "posix_user"
    dirs: List[Path] = []
    if user_sc := sysconfig.get_path("scripts", scheme):
        dirs.append(Path(user_sc))
    exe_dir = Path(sys.executable).resolve().parent
    dirs.append(exe_dir / "Scripts" if os.name == "nt" else exe_dir)
    return tuple(dict.fromkeys(dirs))


def _resolve_python_tool_bin(
    tool: str,
    *,
    which_fn: Any = None,
    env: Optional[Mapping[str, str]] = None,
    fallback_dirs: Optional[Sequence[Path]] = None,
) -> Optional[str]:
    eff_which = which_fn or shutil.which
    if found := eff_which(tool):
        return found
    if (
        which_fn is None and shutil.which is not _ORIG_SHUTIL_WHICH
    ) or tool not in _PYTHON_USER_TOOLS:
        return None
    eff_env = os.environ if env is None else env
    if not any(Path(p).is_dir() for p in eff_env.get("PATH", "").split(os.pathsep) if p):
        return None
    names = (f"{tool}.exe", tool) if os.name == "nt" else (tool,)
    for base in fallback_dirs if fallback_dirs is not None else _user_scripts_fallback_dirs():
        for nm in names:
            cand = base / nm
            if _is_safe_bin_entry(cand):
                return str(cand)
    return None


def _resolve_bandit_targets(proj: Optional[Path]) -> List[str]:
    if proj is None or not proj.is_dir():
        return ["."]
    found = [
        rel
        for rel in _BANDIT_TARGET_DIRS
        if (cand := proj / rel).is_dir() and not is_reparse_entry(cand)
    ]
    return found or ["."]


def _find_manifest_in_dir(cand_dir: Path) -> Optional[Tuple[str, Path]]:
    for fn in _PY_REQ_FILENAMES:
        fp = cand_dir / fn
        if not is_reparse_entry(fp) and fp.is_file():
            return ("req", fp)
    for fn in _PY_PROJ_FILENAMES:
        fp = cand_dir / fn
        if not is_reparse_entry(fp) and fp.is_file():
            return ("proj", cand_dir)
    return None


def _resolve_python_manifest(proj: Path) -> Optional[Tuple[str, Path]]:
    for cand_dir in (proj, proj / "backend"):
        if not cand_dir.is_dir() or is_reparse_entry(cand_dir):
            continue
        if (hit := _find_manifest_in_dir(cand_dir)) is not None:
            return hit
    return None


def _gitleaks_cmd(exe: str, gitleaks_cfg: Optional[Path]) -> List[str]:
    cmd = [
        exe,
        "detect",
        "--no-git",
        "--source",
        ".",
        "--report-format",
        "json",
        "--report-path",
        "-",
    ]
    return [*cmd, "--config", str(gitleaks_cfg)] if gitleaks_cfg is not None else cmd


def _pip_audit_cmd(exe: str, py_manifest: Optional[Tuple[str, Path]]) -> List[str]:
    if py_manifest is None:
        return [exe, "--format", "json"]
    return (
        [exe, "-r", str(py_manifest[1]), "--format", "json"]
        if py_manifest[0] == "req"
        else [exe, "--format", "json", str(py_manifest[1])]
    )


def _scanner_cmd(
    tool: str,
    binary: Optional[str],
    proj: Optional[Path] = None,
    *,
    py_manifest: Optional[Tuple[str, Path]] = None,
    gitleaks_cfg: Optional[Path] = None,
) -> List[str]:
    exe = binary or tool
    if tool == "bandit":
        return [
            exe,
            "-r",
            *_resolve_bandit_targets(proj),
            "-x",
            _BANDIT_EXCLUDES,
            "-ll",
            "-f",
            "json",
            "-q",
            "-s",
            "B101",
        ]
    if tool == "semgrep":
        return [exe, "--config", "auto", "--json", "--quiet", "."]
    return (
        _gitleaks_cmd(exe, gitleaks_cfg) if tool == "gitleaks" else _pip_audit_cmd(exe, py_manifest)
    )


def _extract_bandit_findings(parsed: Any) -> List[Dict[str, Any]]:
    rows = parsed.get("results") if isinstance(parsed, dict) else None
    if not isinstance(rows, list):
        return []
    return [
        {
            "tool": "bandit",
            "rule_id": str(r.get("test_id") or ""),
            "severity": str(r.get("issue_severity") or "MEDIUM").upper(),
            "file_path": str(r.get("filename") or ""),
            "line": int(r.get("line_number") or 0),
            "message": str(r.get("issue_text") or ""),
        }
        for r in rows
        if isinstance(r, dict)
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
        out.append(
            {
                "tool": "semgrep",
                "rule_id": str(r.get("check_id") or ""),
                "severity": str(ex.get("severity") or "MEDIUM").upper(),
                "file_path": str(r.get("path") or ""),
                "line": int(st.get("line") or 0),
                "message": str(ex.get("message") or ""),
            }
        )
    return out


def _extract_gitleaks_findings(parsed: Any) -> List[Dict[str, Any]]:
    raw_items = (
        parsed
        if isinstance(parsed, list)
        else (parsed.get("results") if isinstance(parsed, dict) else None)
    )
    if not isinstance(raw_items, list):
        return []
    return [
        {
            "tool": "gitleaks",
            "rule_id": str(r.get("RuleID") or r.get("rule_id") or "secret"),
            "severity": "HIGH",
            "file_path": str(r.get("File") or r.get("file") or ""),
            "line": int(r.get("StartLine") or r.get("line") or 0),
            "message": str(r.get("Description") or r.get("message") or "Secret detected"),
        }
        for r in raw_items
        if isinstance(r, dict)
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
            out.extend(
                {
                    "tool": "pip-audit",
                    "rule_id": str(v.get("id") or "vuln"),
                    "severity": "HIGH",
                    "file_path": pkg,
                    "line": 0,
                    "message": str(v.get("description") or "")[:200],
                }
                for v in vulns
                if isinstance(v, dict)
            )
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


def _score_count_and_rc(cnt: int, rc: int) -> Tuple[int, Optional[bool], Optional[str]]:
    if cnt == 0 and rc != 0:
        return 0, None, f"exit_{rc}_empty"
    return cnt, (cnt == 0 and rc == 0), None


def _count_gitleaks_items(parsed: Any) -> Optional[int]:
    if isinstance(parsed, list):
        return len(parsed)
    if isinstance(parsed, dict) and isinstance(parsed.get("results"), list):
        return len(parsed["results"])
    return None


def _count_pip_audit_vulns(parsed: Any) -> Optional[int]:
    if not (isinstance(parsed, dict) and isinstance(parsed.get("dependencies"), list)):
        return None
    return sum(
        len(d.get("vulns", []))
        for d in parsed["dependencies"]
        if isinstance(d, dict) and isinstance(d.get("vulns"), list)
    )


def _score_gitleaks_or_pip(
    tool: str, rc: int, parsed: Any
) -> Optional[Tuple[int, Optional[bool], Optional[str]]]:
    cnt: Optional[int] = None
    if tool == "gitleaks":
        cnt = _count_gitleaks_items(parsed)
    elif tool == "pip-audit":
        cnt = _count_pip_audit_vulns(parsed)
    return _score_count_and_rc(cnt, rc) if cnt is not None else None


def _score_parsed_scanner_payload(
    tool: str, rc: int, parsed: Any
) -> Tuple[int, Optional[bool], Optional[str]]:
    if (
        tool in ("bandit", "semgrep")
        and isinstance(parsed, dict)
        and isinstance(parsed.get("results"), list)
    ):
        return _score_count_and_rc(len(parsed["results"]), rc)
    if (res := _score_gitleaks_or_pip(tool, rc, parsed)) is not None:
        return res
    return 0, None, "invalid_or_empty_json"


def _parse_single_scanner_result(tool: str, rc: int, stdout: str, stderr: str) -> Dict[str, Any]:
    text = stdout.strip()
    try:
        parsed = json.loads(text) if text.startswith(("{", "[")) else None
    except ValueError:
        parsed = None
    if parsed is None and (
        any(tok in stderr for tok in _OFFLINE_ERR_TOKENS)
        or any(tok in stdout for tok in _OFFLINE_ERR_TOKENS)
    ):
        return {
            "tool": tool,
            "executed": False,
            "status": "UNVERIFIED",
            "passed": None,
            "findings_count": 0,
            "reason": f"{tool}_offline",
        }
    cnt, ok, reason = _score_parsed_scanner_payload(tool, rc, parsed)
    status = "UNVERIFIED" if ok is None else ("PASS" if ok else "FAIL")
    out: Dict[str, Any] = {
        "tool": tool,
        "executed": ok is not None,
        "status": status,
        "passed": ok,
        "findings_count": cnt,
        "exit_code": rc,
    }
    if det := _extract_scanner_findings(tool, parsed):
        out["findings"] = det
    if reason:
        out["reason"] = reason
    return out


__all__ = [
    "_BANDIT_EXCLUDES",
    "_BANDIT_TARGET_DIRS",
    "_EXCLUDE_PARTS",
    "_PY_PROJ_FILENAMES",
    "_PY_REQ_FILENAMES",
    "_PYTHON_USER_TOOLS",
    "_SCANNER_FINDING_EXTRACTORS",
    "_extract_bandit_findings",
    "_extract_gitleaks_findings",
    "_extract_pip_audit_findings",
    "_extract_scanner_findings",
    "_extract_semgrep_findings",
    "_gitleaks_cmd",
    "_parse_single_scanner_result",
    "_pip_audit_cmd",
    "_resolve_bandit_targets",
    "_resolve_python_manifest",
    "_resolve_python_tool_bin",
    "_scanner_cmd",
    "_score_gitleaks_or_pip",
    "_score_parsed_scanner_payload",
    "_user_scripts_fallback_dirs",
]
