# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib SARIF tool output parsers, FP-001 lock checks, and manifest detectors.
"""Parser deterministici pure-stdlib per output CLI scanner e manifest Python (NK-Verify v7)."""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry

_SN_MODS = (
    "_internal.nk_verify_engine.sarif_normalizer",
    "scripts._internal.nk_verify_engine.sarif_normalizer",
)


_ORIG_SN_ATTRS: Dict[str, Any] = {"is_reparse_entry": is_reparse_entry}


def _sn_attr(name: str, default: Any) -> Any:
    orig = _ORIG_SN_ATTRS.get(name)
    if orig is not None and default is not orig:
        return default
    for mod_name in _SN_MODS:
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            val = getattr(mod, name)
            if val is not orig and val is not default:
                return val
    return default


_DET_ORIGIN = "deterministic_sarif"
_MYPY_RE = re.compile(
    r"^(.+?):(\d+)(?::\d+)?:\s*(error|warning|note):\s*(.+?)(?:\s+\[([^\]]+)\])?\s*$"
)
_TSC_RE = re.compile(r"^(.+?)\((\d+),\d+\):\s*(error|warning)\s+(TS\d+):\s*(.+?)\s*$")
_PY_MANIFESTS = (
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "Pipfile.lock",
    "poetry.lock",
    "uv.lock",
)
_RUFF_HIGH_RULES = frozenset(
    ("E999", "S102", "S105", "S106", "S107", "S301", "S307", "S501", "S602", "S608")
)
_FP001_LOCK_FILES = frozenset(
    (
        "nk_tracking/oracle_lock.json",
        "nk_tracking/governance_lock.json",
        "nk_tracking/internal_integrity_index.json",
    )
)
_REAL_SECRET_RULES = (
    "private-key",
    "private_key",
    "github-pat",
    "aws-access",
    "slack-",
    "stripe-",
    "secret-key",
)
_FP001_RULE_ALLOW = frozenset(
    ("generic-api-key", "generic-secret", "high-entropy-string", "secret")
)


def _strip_dot_slash(text: str) -> str:
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/")


def _norm_rel(raw: str, root: Path) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    path_obj = Path(text)
    if path_obj.is_absolute():
        try:
            return path_obj.resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            return path_obj.as_posix()
    return _strip_dot_slash(text)


def _norm_sev(raw: str) -> str:
    up = str(raw or "MEDIUM").strip().upper()
    if up in ("CRITICAL", "CRIT", "FATAL", "P0"):
        return "CRITICAL"
    if up in ("HIGH", "ERROR", "ERR", "SEVERE", "P1"):
        return "HIGH"
    return "LOW" if up in ("LOW", "NOTE", "INFO", "INFORMATION", "STYLE", "P3") else "MEDIUM"


def _safe_int(raw: Any, default: int = 0) -> int:
    if isinstance(raw, bool):
        return default
    try:
        return int(raw) if raw is not None else default
    except (TypeError, ValueError):
        return default


def _mk(
    tool: str,
    rule_id: str,
    fp: str,
    line: Any,
    sev: str,
    msg: str,
    root: Path,
) -> Dict[str, Any]:
    return {
        "tool": tool,
        "rule_id": str(rule_id or f"{tool.upper()}-ISSUE").strip(),
        "file": _norm_rel(fp, root),
        "line": max(0, _safe_int(line, 0)),
        "severity": _norm_sev(sev),
        "message": str(msg or "").strip(),
        "origin": _DET_ORIGIN,
    }


def _to_text(raw: Any) -> str:
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw).decode("utf-8", errors="replace")
    return str(raw or "")


def _loads_safe(text: str) -> Any:
    stripped = text.strip()
    try:
        return json.loads(stripped) if stripped and stripped[0] in ("{", "[") else None
    except ValueError:
        return None


def _ruff_severity(code: str) -> str:
    up = str(code or "").upper()
    if up.startswith("TRY"):
        return "LOW"
    if up in _RUFF_HIGH_RULES or up.startswith("E9"):
        return "HIGH"
    return "MEDIUM"


def _is_test_rel(rel: str) -> bool:
    norm = str(rel or "").replace("\\", "/")
    if not norm or norm.startswith("/") or Path(norm).is_absolute():
        return False
    parts = [part for part in norm.lower().split("/") if part]
    if not parts:
        return False
    name = parts[-1]
    if "tests" in parts[:-1] or name == "conftest.py":
        return True
    return len(parts) == 1 and (name.startswith("test_") or name.endswith("_test.py"))


def _parse_ruff_row(row: Any, root: Path) -> Tuple[Optional[Dict[str, Any]], bool, bool]:
    if not isinstance(row, dict):
        return None, False, True
    code = str(row.get("code") or "RUFF")
    filepath = str(row.get("filename") or "")
    if code.upper() == "S101" and _is_test_rel(_norm_rel(filepath, root)):
        return None, True, False
    loc = row.get("location") if isinstance(row.get("location"), dict) else {}
    item = _mk(
        "ruff",
        code,
        filepath,
        loc.get("row", 0),
        _ruff_severity(code),
        row.get("message") or "",
        root,
    )
    return item, False, False


def _parse_ruff(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    if rc not in (0, 1):
        return "UNVERIFIED", []
    data = _loads_safe(out)
    if not isinstance(data, list):
        return ("PASS", []) if rc == 0 and not out.strip() else ("UNVERIFIED", [])
    items: List[Dict[str, Any]] = []
    skipped_s101 = False
    bad_elem = False
    for row in data:
        item, was_s101, was_bad = _parse_ruff_row(row, root)
        skipped_s101 = skipped_s101 or was_s101
        bad_elem = bad_elem or was_bad
        if item is not None:
            items.append(item)
    if bad_elem:
        return "UNVERIFIED", []
    if items:
        return "FAIL", items
    return ("PASS", []) if (rc == 0 or skipped_s101) else ("UNVERIFIED", [])


def _parse_mypy(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    items = [
        _mk(
            "mypy",
            match.group(5) or "MYPY",
            match.group(1),
            int(match.group(2)),
            "LOW" if (match.group(5) == "import-untyped" or match.group(3) != "error") else "HIGH",
            match.group(4),
            root,
        )
        for line in out.splitlines()
        if (match := _MYPY_RE.match(line.strip())) and match.group(3) in ("error", "warning")
    ]
    if rc == 0 and not items:
        return "PASS", []
    return ("FAIL", items) if items else ("UNVERIFIED", [])


def _parse_bandit(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = _loads_safe(out)
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return "UNVERIFIED", []
    bad_elem = any(not isinstance(row, dict) for row in rows)
    items = [
        _mk(
            "bandit",
            row.get("test_id") or "BANDIT",
            row.get("filename") or "",
            row.get("line_number", 0),
            row.get("issue_severity") or "MEDIUM",
            row.get("issue_text") or "",
            root,
        )
        for row in rows
        if isinstance(row, dict)
    ]
    if bad_elem:
        return "UNVERIFIED", []
    if items:
        return "FAIL", items
    return ("PASS", []) if rc == 0 else ("UNVERIFIED", [])


def _read_lock_files_map(root: Optional[Path], rel_fp: str) -> Optional[Dict[str, Any]]:
    if root is None:
        return None
    lock_path = root / rel_fp
    reparse_fn = _sn_attr("is_reparse_entry", is_reparse_entry)
    try:
        is_confined = lock_path.resolve(strict=False).is_relative_to(root.resolve(strict=False))
        if not lock_path.is_file() or reparse_fn(lock_path) or not is_confined:
            return None
        doc = json.loads(lock_path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return None
    files_map = doc.get("files") if isinstance(doc, dict) else None
    return files_map if isinstance(files_map, dict) else None


def _lock_entry_matches_sha(file_key: Any, val: Any, s_low: str, matched_key: str) -> bool:
    if isinstance(val, str):
        return val.strip().lower() == s_low and (
            not matched_key or str(file_key).strip().lower() == matched_key
        )
    if isinstance(val, dict):
        return str(val.get("sha256") or "").strip().lower() == s_low and (
            not matched_key or matched_key == "sha256"
        )
    return False


def _lock_files_has_sha(
    root: Optional[Path],
    rel_fp: str,
    s_low: str,
    matched_key: str = "",
) -> bool:
    files_map = _read_lock_files_map(root, rel_fp)
    if files_map is None:
        return False
    norm_key = matched_key.strip().lower()
    return any(
        _lock_entry_matches_sha(file_key, val, s_low, norm_key)
        for file_key, val in files_map.items()
    )


def _is_fp001_gitleaks(
    item: Dict[str, Any],
    secret_text: str,
    match_text: str = "",
    root: Optional[Path] = None,
) -> bool:
    fp_low = item["file"].replace("\\", "/").lower()
    if fp_low not in _FP001_LOCK_FILES:
        return False
    rid_low = item["rule_id"].lower()
    if any(tok in rid_low for tok in _REAL_SECRET_RULES) or rid_low not in _FP001_RULE_ALLOW:
        return False
    s_low = (secret_text or "").strip().lower()
    if len(s_low) != 64 or not all(ch in "0123456789abcdef" for ch in s_low):
        return False
    m_low = (match_text or "").lower()
    if not m_low:
        return False
    escaped = re.escape(s_low)
    if re.search(rf'"(?:combined_sha256|event_sha256)"\s*:\s*"{escaped}"', m_low) is not None:
        return True
    kv_match = re.search(r'"([^"]+)"\s*:\s*"' + escaped + r'"', m_low)
    return bool(
        kv_match and _lock_files_has_sha(root, item["file"], s_low, matched_key=kv_match.group(1))
    )


def _parse_gitleaks_row(row: Any, root: Path) -> Tuple[Optional[Dict[str, Any]], bool, bool]:
    if not isinstance(row, dict):
        return None, False, True
    item = _mk(
        "gitleaks",
        row.get("RuleID") or row.get("rule_id") or "SECRET",
        row.get("File") or row.get("file") or "",
        row.get("StartLine", 0),
        "CRITICAL",
        row.get("Description") or "Secret detected",
        root,
    )
    is_fp = _is_fp001_gitleaks(
        item,
        str(row.get("Secret") or ""),
        str(row.get("Match") or ""),
        root=root,
    )
    return (None, True, False) if is_fp else (item, False, False)


def _extract_gitleaks_rows(data: Any) -> Optional[List[Any]]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        return data["results"]
    return None


def _collect_gitleaks_findings(
    rows: List[Any], root: Path
) -> Tuple[List[Dict[str, Any]], bool, bool]:
    items: List[Dict[str, Any]] = []
    skipped_fp = False
    bad_elem = False
    for row in rows:
        item, was_fp, was_bad = _parse_gitleaks_row(row, root)
        skipped_fp = skipped_fp or was_fp
        bad_elem = bad_elem or was_bad
        if item is not None:
            items.append(item)
    return items, skipped_fp, bad_elem


def _parse_gitleaks(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    rows = _extract_gitleaks_rows(_loads_safe(out))
    if rows is None:
        return ("PASS", []) if rc == 0 and not out.strip() else ("UNVERIFIED", [])
    items, skipped_fp, bad_elem = _collect_gitleaks_findings(rows, root)
    if bad_elem:
        return "UNVERIFIED", []
    if items:
        return "FAIL", items
    return ("PASS", []) if (rc == 0 or skipped_fp) else ("UNVERIFIED", [])


def _detect_py_manifest(root: Path) -> str:
    return next((name for name in _PY_MANIFESTS if (root / name).is_file()), "requirements.txt")


def _mapping_has_nonempty_list(mapping: Any) -> bool:
    return isinstance(mapping, dict) and any(
        isinstance(val, list) and bool(val) for val in mapping.values()
    )


def _poetry_has_deps(doc: Dict[str, Any]) -> bool:
    tool_cfg = doc.get("tool") if isinstance(doc.get("tool"), dict) else {}
    poetry_cfg = tool_cfg.get("poetry") if isinstance(tool_cfg.get("poetry"), dict) else {}
    poetry_deps = poetry_cfg.get("dependencies")
    return isinstance(poetry_deps, dict) and any(
        str(key).lower() != "python" for key in poetry_deps
    )


def _pyproject_has_deps(pyproject_path: Path) -> bool:
    try:
        doc = tomllib.loads(pyproject_path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return True
    proj = doc.get("project") if isinstance(doc.get("project"), dict) else {}
    has_proj_deps = isinstance(proj.get("dependencies"), list) and bool(proj["dependencies"])
    has_opt_deps = _mapping_has_nonempty_list(proj.get("optional-dependencies"))
    has_dep_groups = _mapping_has_nonempty_list(doc.get("dependency-groups"))
    return has_proj_deps or has_opt_deps or has_dep_groups or _poetry_has_deps(doc)


_ORIG_SN_ATTRS["_pyproject_has_deps"] = _pyproject_has_deps


def _has_py_deps_manifest(root: Path) -> bool:
    pp_fn = _sn_attr("_pyproject_has_deps", _pyproject_has_deps)
    for manifest in _PY_MANIFESTS:
        cand = root / manifest
        if not cand.is_file():
            continue
        if manifest == "pyproject.toml":
            if pp_fn(cand):
                return True
            continue
        return True
    return False


def _collect_dep_vulns(
    dep: Any, manifest_name: str, root: Path
) -> Tuple[List[Dict[str, Any]], bool]:
    if not isinstance(dep, dict):
        return [], True
    vulns = dep.get("vulns")
    if vulns is None:
        return [], False
    if not isinstance(vulns, list):
        return [], True
    items: List[Dict[str, Any]] = []
    bad = False
    pkg_name = dep.get("name") or "pkg"
    for vuln in vulns:
        if not isinstance(vuln, dict):
            bad = True
            continue
        vid = vuln.get("id") or "VULN"
        desc = vuln.get("description") or vuln.get("id") or "vuln"
        items.append(_mk("pip-audit", vid, manifest_name, 1, "HIGH", f"{pkg_name}: {desc}", root))
    return items, bad


def _parse_pip_audit(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = _loads_safe(out)
    deps = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(deps, list):
        return "UNVERIFIED", []
    manifest_name = _detect_py_manifest(root)
    items: List[Dict[str, Any]] = []
    bad_elem = False
    for dep in deps:
        dep_items, was_bad = _collect_dep_vulns(dep, manifest_name, root)
        bad_elem = bad_elem or was_bad
        items.extend(dep_items)
    if bad_elem:
        return "UNVERIFIED", []
    if items:
        return "FAIL", items
    return ("PASS", []) if rc == 0 else ("UNVERIFIED", [])


def _collect_eslint_entry(entry: Any, root: Path) -> Tuple[List[Dict[str, Any]], bool]:
    if not isinstance(entry, dict):
        return [], True
    msgs = entry.get("messages")
    if msgs is None:
        return [], False
    if not isinstance(msgs, list):
        return [], True
    items: List[Dict[str, Any]] = []
    bad = False
    fpath = entry.get("filePath") or ""
    for msg in msgs:
        if not isinstance(msg, dict):
            bad = True
            continue
        sev = "HIGH" if _safe_int(msg.get("severity", 1), 1) >= 2 else "LOW"
        items.append(
            _mk(
                "eslint",
                msg.get("ruleId") or "ESLINT",
                fpath,
                msg.get("line", 0),
                sev,
                msg.get("message") or "",
                root,
            )
        )
    return items, bad


def _parse_eslint(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = _loads_safe(out)
    if not isinstance(data, list):
        return "UNVERIFIED", []
    items: List[Dict[str, Any]] = []
    bad_elem = False
    for entry in data:
        entry_items, was_bad = _collect_eslint_entry(entry, root)
        bad_elem = bad_elem or was_bad
        items.extend(entry_items)
    if bad_elem:
        return "UNVERIFIED", []
    if items:
        return "FAIL", items
    return ("PASS", []) if rc == 0 else ("UNVERIFIED", [])


def _parse_tsc(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    items = [
        _mk(
            "tsc",
            match.group(4),
            match.group(1),
            int(match.group(2)),
            "HIGH" if match.group(3) == "error" else "LOW",
            match.group(5),
            root,
        )
        for line in out.splitlines()
        if (match := _TSC_RE.match(line.strip()))
    ]
    if rc == 0 and not items:
        return "PASS", []
    return ("FAIL", items) if items else ("UNVERIFIED", [])


_CLI_PARSERS: Dict[str, Callable[[int, str, Path], Tuple[str, List[Dict[str, Any]]]]] = {
    "ruff": _parse_ruff,
    "mypy": _parse_mypy,
    "bandit": _parse_bandit,
    "gitleaks": _parse_gitleaks,
    "pip-audit": _parse_pip_audit,
    "eslint": _parse_eslint,
    "tsc": _parse_tsc,
}

__all__ = [
    "_CLI_PARSERS",
    "_DET_ORIGIN",
    "_FP001_LOCK_FILES",
    "_FP001_RULE_ALLOW",
    "_MYPY_RE",
    "_PY_MANIFESTS",
    "_REAL_SECRET_RULES",
    "_RUFF_HIGH_RULES",
    "_TSC_RE",
    "_detect_py_manifest",
    "_has_py_deps_manifest",
    "_is_fp001_gitleaks",
    "_is_test_rel",
    "_loads_safe",
    "_lock_files_has_sha",
    "_mk",
    "_norm_rel",
    "_norm_sev",
    "_parse_bandit",
    "_parse_eslint",
    "_parse_gitleaks",
    "_parse_mypy",
    "_parse_pip_audit",
    "_parse_ruff",
    "_parse_tsc",
    "_pyproject_has_deps",
    "_ruff_severity",
    "_safe_int",
    "_strip_dot_slash",
    "_to_text",
]
