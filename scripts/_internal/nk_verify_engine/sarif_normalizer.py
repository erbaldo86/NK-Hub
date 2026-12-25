# -*- coding: utf-8 -*-
"""Normalizzatore SARIF 2.1.0, deduplica findings e metrica M4 per NK-Verify v7."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

from _internal.nk_common.io import is_reparse_entry, read_json_safe
from _internal.nk_verify_engine import VERIFY_SCHEMA_VERSION, build_sanitized_env
from _internal.nk_verify_engine.sarif_scoping import build_mypy_cmd, build_mypy_rel_filter, build_pip_audit_cmd, filter_node_check_js_files, select_tool_rel_filter, should_skip_code_shape

_SARIF_SCHEMA_URL = "https://json.schemastore.org/sarif-2.1.0.json"
_SKIP_DIRS = frozenset((".git", ".venv", "venv", "node_modules", "__pycache__", ".staging", ".wal", "dist", "build", ".next"))
_SEV_RANK: Dict[str, int] = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}
_SEV_SARIF: Dict[str, str] = {"CRITICAL": "error", "HIGH": "error", "MEDIUM": "warning", "LOW": "note"}
_MYPY_RE = re.compile(r"^(.+?):(\d+)(?::\d+)?:\s*(error|warning|note):\s*(.+?)(?:\s+\[([^\]]+)\])?\s*$")
_TSC_RE = re.compile(r"^(.+?)\((\d+),\d+\):\s*(error|warning)\s+(TS\d+):\s*(.+?)\s*$")
_NODE_LINE_RE = re.compile(r":(\d+)(?:\b|$)")
_PY_MANIFESTS = ("requirements.txt", "pyproject.toml", "setup.py", "Pipfile.lock", "poetry.lock", "uv.lock")
_LOCKFILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")
_JS_EXTS = frozenset((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"))
_JS_CHECK_EXTS = frozenset((".js", ".mjs", ".cjs"))
_JS_UNCHECKED_EXTS = _JS_EXTS - _JS_CHECK_EXTS
_DET_ORIGIN = "deterministic_sarif"
_RICH_PROPS = ("status", "evidence", "source", "sink", "impact", "confidence", "repro_hint", "origin")
_NOISE_RULE_IDS = frozenset(("B404", "B603", "IMPORT-UNTYPED", "TRY004"))
_RUFF_HIGH_RULES = frozenset(("E999", "S102", "S105", "S106", "S107", "S301", "S307", "S501", "S602", "S608"))
_FP001_LOCK_FILES = frozenset(("nk_tracking/oracle_lock.json", "nk_tracking/governance_lock.json", "nk_tracking/internal_integrity_index.json"))
_REAL_SECRET_RULES = ("private-key", "private_key", "github-pat", "aws-access", "slack-", "stripe-", "secret-key")
_FP001_RULE_ALLOW = frozenset(("generic-api-key", "generic-secret", "high-entropy-string", "secret"))
_WIN32_BATCH_MAX_CHARS = 24000


def is_info_noise_finding(finding: Dict[str, Any]) -> bool:
    """Filtro condiviso tra produzione e calibrazione per noise informativo noto."""
    rid = str(finding.get("ruleId") or finding.get("rule_id") or "").upper()
    return rid in _NOISE_RULE_IDS


def _default_run_sub(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_sec, shell=False)  # noqa: S603


def _strip_dot_slash(text: str) -> str:
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/")


def _norm_rel(raw: str, root: Path) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    p = Path(text)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            return p.as_posix()
    return _strip_dot_slash(text)


def _norm_sev(raw: str) -> str:
    up = str(raw or "MEDIUM").strip().upper()
    if up in ("CRITICAL", "CRIT", "FATAL", "P0"):
        return "CRITICAL"
    if up in ("HIGH", "ERROR", "ERR", "SEVERE", "P1"):
        return "HIGH"
    return "LOW" if up in ("LOW", "NOTE", "INFO", "INFORMATION", "STYLE", "P3") else "MEDIUM"


def _mk(tool: str, rule_id: str, fp: str, line: int, sev: str, msg: str, root: Path) -> Dict[str, Any]:
    return {"tool": tool, "rule_id": str(rule_id or f"{tool.upper()}-ISSUE").strip(), "file": _norm_rel(fp, root), "line": max(0, int(line or 0)), "severity": _norm_sev(sev), "message": str(msg or "").strip(), "origin": _DET_ORIGIN}


def _safe_line(raw: Dict[str, Any]) -> int:
    try:
        return max(0, int(raw.get("line") or raw.get("line_number") or 0))
    except (TypeError, ValueError):
        return 0


def _first_str(raw: Dict[str, Any], *keys: str, default: str = "") -> str:
    for k in keys:
        if (val := raw.get(k)) is not None and str(val).strip():
            return str(val).strip()
    return default


def _norm_dedup_entry(raw: Dict[str, Any]) -> Tuple[Tuple[str, int, str], Dict[str, Any]]:
    raw_fp = _first_str(raw, "file", "file_path").replace("\\", "/")
    fp = raw_fp if Path(raw_fp).is_absolute() else _strip_dot_slash(raw_fp)
    ln = _safe_line(raw)
    rid, msg = _first_str(raw, "rule_id", "id"), _first_str(raw, "message", "title")
    entry: Dict[str, Any] = {"tool": _first_str(raw, "tool", "lens", default="unknown"), "rule_id": rid, "file": fp, "line": ln, "severity": _norm_sev(_first_str(raw, "severity", default="MEDIUM")), "message": msg}
    for k in _RICH_PROPS:
        val = (raw.get("evidence") or raw.get("prover_evidence")) if k == "evidence" else raw.get(k)
        if val not in (None, ""):
            entry[k] = val
    return (fp.lower(), ln, rid if rid else msg[:80]), entry


def _prefer_entry(cand: Dict[str, Any], existing: Dict[str, Any]) -> bool:
    cr, er = _SEV_RANK[cand["severity"]], _SEV_RANK[existing["severity"]]
    if cr != er:
        return cr > er
    ce, ee = cand.get("status") == "CONFIRMED_EXEC", existing.get("status") == "CONFIRMED_EXEC"
    return ce if ce != ee else (bool(cand.get("evidence")) and not bool(existing.get("evidence")))


def _merge_rich_fields(winner: Dict[str, Any], loser: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(winner)
    for k in _RICH_PROPS:
        if out.get(k) in (None, "") and loser.get(k) not in (None, ""):
            out[k] = loser[k]
    if winner.get("origin") == _DET_ORIGIN or loser.get("origin") == _DET_ORIGIN:
        out["origin"] = _DET_ORIGIN
    if not out.get("message") and loser.get("message"):
        out["message"] = loser["message"]
    return out


def deduplicate_findings(findings: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplica findings per (norm_file.lower(), line, rule_id|msg) unendo metadati ricchi."""
    merged: Dict[Tuple[str, int, str], Dict[str, Any]] = {}
    for raw in findings:
        if not isinstance(raw, dict):
            continue
        key, entry = _norm_dedup_entry(raw)
        if key not in merged:
            merged[key] = entry
        elif _prefer_entry(entry, merged[key]):
            merged[key] = _merge_rich_fields(entry, merged[key])
        else:
            merged[key] = _merge_rich_fields(merged[key], entry)
    return list(merged.values())


def _sarif_uri(fp: str) -> str:
    return quote(str(fp or ".").replace("\\", "/"), safe="/-_.~:")


def build_sarif_document(findings: Sequence[Dict[str, Any]], *, tool_name: str = "nk-verify-v7") -> Dict[str, Any]:
    """Costruisce un documento conforme a SARIF 2.1.0."""
    rules: Dict[str, Dict[str, Any]] = {}
    rule_rank: Dict[str, int] = {}
    results: List[Dict[str, Any]] = []
    for it in deduplicate_findings(findings):
        rid, lvl = it["rule_id"] or "NK-FINDING", _SEV_SARIF.get(it["severity"], "warning")
        srank = _SEV_RANK.get(it["severity"], 2)
        if rid not in rules:
            rules[rid] = {"id": rid, "name": rid, "shortDescription": {"text": it["message"] or rid}, "defaultConfiguration": {"level": lvl}}
            rule_rank[rid] = srank
        elif srank > rule_rank[rid]:
            rules[rid]["defaultConfiguration"]["level"] = lvl
            rule_rank[rid] = srank
        props = {"sourceTool": it["tool"], "nkSeverity": it["severity"], **{k: it[k] for k in _RICH_PROPS if k in it}}
        phys: Dict[str, Any] = {"artifactLocation": {"uri": _sarif_uri(it["file"] or ".")}}
        if int(it.get("line") or 0) > 0:
            phys["region"] = {"startLine": int(it["line"])}
        results.append({"ruleId": rid, "level": lvl, "message": {"text": it["message"] or rid}, "locations": [{"physicalLocation": phys}], "properties": props})
    return {"$schema": _SARIF_SCHEMA_URL, "version": "2.1.0", "runs": [{"tool": {"driver": {"name": tool_name, "version": VERIFY_SCHEMA_VERSION, "rules": list(rules.values())}}, "results": results}]}


def _to_text(raw: Any) -> str:
    return bytes(raw).decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")


def _loads_safe(text: str) -> Any:
    s = text.strip()
    try:
        return json.loads(s) if s and s[0] in ("{", "[") else None
    except ValueError:
        return None


def _ruff_severity(code: str) -> str:
    up = str(code or "").upper()
    return "LOW" if up.startswith("TRY") else ("HIGH" if (up in _RUFF_HIGH_RULES or up.startswith("E9")) else "MEDIUM")


def _is_test_rel(rel: str) -> bool:
    s = str(rel or "").replace("\\", "/")
    if not s or s.startswith("/") or Path(s).is_absolute():
        return False
    parts = [p for p in s.lower().split("/") if p]
    if not parts:
        return False
    name = parts[-1]
    if "tests" in parts[:-1] or name == "conftest.py":
        return True
    return len(parts) == 1 and (name.startswith("test_") or name.endswith("_test.py"))


def _parse_ruff(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    if rc not in (0, 1):
        return "UNVERIFIED", []
    data = _loads_safe(out)
    if not isinstance(data, list):
        return ("PASS", []) if rc == 0 and not out.strip() else ("UNVERIFIED", [])
    items: List[Dict[str, Any]] = []
    skipped_s101, bad_elem = False, False
    for r in data:
        if not isinstance(r, dict):
            bad_elem = True
            continue
        code = str(r.get("code") or "RUFF")
        fp = str(r.get("filename") or "")
        if code.upper() == "S101" and _is_test_rel(_norm_rel(fp, root)):
            skipped_s101 = True
            continue
        items.append(_mk("ruff", code, fp, (r.get("location") or {}).get("row", 0), _ruff_severity(code), r.get("message") or "", root))
    if items:
        return "FAIL", items
    return ("PASS", []) if (not bad_elem and (rc == 0 or skipped_s101)) else ("UNVERIFIED", [])


def _parse_mypy(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    items = [_mk("mypy", m.group(5) or "MYPY", m.group(1), int(m.group(2)), "LOW" if (m.group(5) == "import-untyped" or m.group(3) != "error") else "HIGH", m.group(4), root) for ln in out.splitlines() if (m := _MYPY_RE.match(ln.strip())) and m.group(3) in ("error", "warning")]
    return ("PASS", []) if rc == 0 and not items else (("FAIL", items) if items else ("UNVERIFIED", []))


def _parse_bandit(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = _loads_safe(out)
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return "UNVERIFIED", []
    items = [_mk("bandit", r.get("test_id") or "BANDIT", r.get("filename") or "", r.get("line_number", 0), r.get("issue_severity") or "MEDIUM", r.get("issue_text") or "", root) for r in rows if isinstance(r, dict)]
    if items:
        return "FAIL", items
    return ("PASS", []) if rc == 0 else ("UNVERIFIED", [])


def _lock_files_has_sha(root: Optional[Path], rel_fp: str, s_low: str, matched_key: str = "") -> bool:
    if root is None:
        return False
    p = root / rel_fp
    try:
        if not p.is_file() or is_reparse_entry(p) or not p.resolve(strict=False).is_relative_to(root.resolve(strict=False)):
            return False
        doc = json.loads(p.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return False
    if not isinstance(doc, dict) or not isinstance(files_map := doc.get("files"), dict):
        return False
    mk = matched_key.strip().lower()
    for fk, v in files_map.items():
        if isinstance(v, str) and v.strip().lower() == s_low and (not mk or str(fk).strip().lower() == mk):
            return True
        if isinstance(v, dict) and str(v.get("sha256") or "").strip().lower() == s_low and (not mk or mk == "sha256"):
            return True
    return False


def _is_fp001_gitleaks(item: Dict[str, Any], secret_text: str, match_text: str = "", root: Optional[Path] = None) -> bool:
    fp = item["file"].replace("\\", "/").lower()
    if fp not in _FP001_LOCK_FILES:
        return False
    rid = item["rule_id"].lower()
    if any(tok in rid for tok in _REAL_SECRET_RULES) or rid not in _FP001_RULE_ALLOW:
        return False
    s_low = (secret_text or "").strip().lower()
    if len(s_low) != 64 or not all(c in "0123456789abcdef" for c in s_low):
        return False
    m_low = (match_text or "").lower()
    if not m_low:
        return False
    esc = re.escape(s_low)
    if re.search(rf'"(?:combined_sha256|event_sha256)"\s*:\s*"{esc}"', m_low) is not None:
        return True
    m_kv = re.search(r'"([^"]+)"\s*:\s*"' + esc + r'"', m_low)
    if m_kv and _lock_files_has_sha(root, item["file"], s_low, matched_key=m_kv.group(1)):
        return True
    return False


def _parse_gitleaks(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = _loads_safe(out)
    rows = data if isinstance(data, list) else (data.get("results") if isinstance(data, dict) else None)
    if not isinstance(rows, list):
        return ("PASS", []) if rc == 0 and not out.strip() else ("UNVERIFIED", [])
    items: List[Dict[str, Any]] = []
    skipped_fp, bad_elem = False, False
    for r in rows:
        if not isinstance(r, dict):
            bad_elem = True
            continue
        it = _mk("gitleaks", r.get("RuleID") or r.get("rule_id") or "SECRET", r.get("File") or r.get("file") or "", r.get("StartLine", 0), "CRITICAL", r.get("Description") or "Secret detected", root)
        if _is_fp001_gitleaks(it, str(r.get("Secret") or ""), str(r.get("Match") or ""), root=root):
            skipped_fp = True
        else:
            items.append(it)
    if items:
        return "FAIL", items
    return ("PASS", []) if (not bad_elem and (rc == 0 or skipped_fp)) else ("UNVERIFIED", [])


def _detect_py_manifest(root: Path) -> str:
    return next((m for m in _PY_MANIFESTS if (root / m).is_file()), "requirements.txt")


def _pyproject_has_deps(pyproject_path: Path) -> bool:
    try:
        doc = tomllib.loads(pyproject_path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return True
    proj = doc.get("project") if isinstance(doc.get("project"), dict) else {}
    if isinstance(proj.get("dependencies"), list) and proj["dependencies"]:
        return True
    opt = proj.get("optional-dependencies")
    if isinstance(opt, dict) and any(isinstance(v, list) and v for v in opt.values()):
        return True
    dg = doc.get("dependency-groups")
    if isinstance(dg, dict) and any(isinstance(v, list) and v for v in dg.values()):
        return True
    poetry_deps = ((doc.get("tool") or {}).get("poetry") or {}).get("dependencies") if isinstance(doc.get("tool"), dict) else None
    if isinstance(poetry_deps, dict) and any(k.lower() != "python" for k in poetry_deps):
        return True
    return False


def _has_py_deps_manifest(root: Path) -> bool:
    for m in _PY_MANIFESTS:
        p = root / m
        if not p.is_file():
            continue
        if m == "pyproject.toml":
            if _pyproject_has_deps(p):
                return True
            continue
        return True
    return False


def _parse_pip_audit(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = _loads_safe(out)
    deps = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(deps, list):
        return "UNVERIFIED", []
    manifest_name = _detect_py_manifest(root)
    items = [_mk("pip-audit", v.get("id") or "VULN", manifest_name, 1, "HIGH", f"{d.get('name') or 'pkg'}: {v.get('description') or v.get('id') or 'vuln'}", root) for d in deps if isinstance(d, dict) for v in (d.get("vulns") or []) if isinstance(v, dict)]
    if items:
        return "FAIL", items
    return ("PASS", []) if rc == 0 else ("UNVERIFIED", [])


def _parse_eslint(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = _loads_safe(out)
    if not isinstance(data, list):
        return "UNVERIFIED", []
    items = [_mk("eslint", m.get("ruleId") or "ESLINT", e.get("filePath") or "", m.get("line", 0), "HIGH" if int(m.get("severity", 1) or 1) >= 2 else "LOW", m.get("message") or "", root) for e in data if isinstance(e, dict) for m in (e.get("messages") or []) if isinstance(m, dict)]
    if items:
        return "FAIL", items
    return ("PASS", []) if rc == 0 else ("UNVERIFIED", [])


def _parse_tsc(rc: int, out: str, root: Path) -> Tuple[str, List[Dict[str, Any]]]:
    items = [_mk("tsc", m.group(4), m.group(1), int(m.group(2)), "HIGH" if m.group(3) == "error" else "LOW", m.group(5), root) for ln in out.splitlines() if (m := _TSC_RE.match(ln.strip()))]
    return ("PASS", []) if rc == 0 and not items else (("FAIL", items) if items else ("UNVERIFIED", []))


_CLI_PARSERS: Dict[str, Callable[[int, str, Path], Tuple[str, List[Dict[str, Any]]]]] = {
    "ruff": _parse_ruff, "mypy": _parse_mypy, "bandit": _parse_bandit,
    "gitleaks": _parse_gitleaks, "pip-audit": _parse_pip_audit, "eslint": _parse_eslint, "tsc": _parse_tsc,
}


def _confined_files(root: Path, files: Sequence[str]) -> List[Path]:
    root_res = root.resolve()
    out: List[Path] = []
    for raw in files:
        cand = Path(raw) if Path(raw).is_absolute() else root / raw
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved.is_relative_to(root_res) and resolved.is_file():
            out.append(resolved)
    return out


def _collect_py_files(root: Path, files: Optional[Sequence[str]]) -> List[Path]:
    if files is not None:
        return [p for p in _confined_files(root, files) if p.suffix.lower() == ".py"]
    collected: List[Path] = []
    for dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in sorted(dns) if d not in _SKIP_DIRS]
        for fn in sorted(fns):
            if fn.lower().endswith(".py"):
                collected.append(Path(dp) / fn)
                if len(collected) >= 2001:
                    return collected
    return collected


def _collect_js_check_files(root: Path, files: Optional[Sequence[str]]) -> List[Path]:
    if files is not None:
        return [p for p in _confined_files(root, files) if p.suffix.lower() in _JS_CHECK_EXTS]
    collected: List[Path] = []
    for dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in sorted(dns) if d not in _SKIP_DIRS]
        collected.extend(Path(dp) / fn for fn in sorted(fns) if Path(fn).suffix.lower() in _JS_CHECK_EXTS)
        if len(collected) >= 200:
            break
    return collected[:200]


def _has_unchecked_js_files(root: Path, files: Optional[Sequence[str]]) -> bool:
    if files is not None:
        return any(Path(f).suffix.lower() in _JS_UNCHECKED_EXTS for f in files)
    for _dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in sorted(dns) if d not in _SKIP_DIRS]
        if any(Path(fn).suffix.lower() in _JS_UNCHECKED_EXTS for fn in fns):
            return True
    return False


def _has_js_files(root: Path, files: Optional[Sequence[str]]) -> bool:
    if files is not None:
        return any(Path(f).suffix.lower() in _JS_EXTS for f in files)
    if (root / "package.json").is_file():
        return True
    for _dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in sorted(dns) if d not in _SKIP_DIRS]
        if any(Path(fn).suffix.lower() in _JS_EXTS for fn in fns):
            return True
    return False


def _batch_target_args(base_len: int, targets: Sequence[str], max_chars: int = _WIN32_BATCH_MAX_CHARS) -> List[List[str]]:
    if not targets:
        return [[]]
    batches: List[List[str]] = []
    cur: List[str] = []
    cur_len = base_len
    for tgt in targets:
        add_len = len(tgt) + 3
        if cur and cur_len + add_len > max_chars:
            batches.append(cur)
            cur, cur_len = [], base_len
        cur.append(tgt)
        cur_len += add_len
    if cur:
        batches.append(cur)
    return batches


def _combine_statuses(statuses: Sequence[str]) -> str:
    return "FAIL" if "FAIL" in statuses else ("UNVERIFIED" if (not statuses or "UNVERIFIED" in statuses or "TOOL_MISSING" in statuses) else "PASS")


def _run_node_check_fallback(
    root: Path, files: Optional[Sequence[str]], *, run_sub_fn: Any, which_fn: Any, timeout_sec: float, diagnostics: Dict[str, str],
) -> Tuple[str, List[Dict[str, Any]]]:
    js_files = filter_node_check_js_files(root, _collect_js_check_files(root, files), _norm_rel)
    if not js_files:
        return "SKIPPED", []
    env = build_sanitized_env(os.environ)
    exe = which_fn("node") if which_fn is not None else shutil.which("node", path=env.get("PATH"))
    if not exe:
        return "TOOL_MISSING", []
    runner, findings, sts = run_sub_fn or _default_run_sub, [], []
    for jf in js_files:
        try:
            proc = runner([exe, "--check", str(jf)], cwd=root, env=env, timeout_sec=timeout_sec)
        except (OSError, subprocess.TimeoutExpired) as exc:
            sts.append("UNVERIFIED")
            diagnostics["node_check"] = f"{type(exc).__name__}: {exc}"[:300]
            continue
        if int(getattr(proc, "returncode", 1)) == 0:
            sts.append("PASS")
            continue
        err_txt = (_to_text(getattr(proc, "stderr", "")) or _to_text(getattr(proc, "stdout", ""))).strip()
        m_ln = _NODE_LINE_RE.search(err_txt)
        ln = int(m_ln.group(1)) if m_ln else 1
        findings.append(_mk("node_check", "NODE-SYNTAX", _norm_rel(str(jf), root), ln, "HIGH", err_txt[:240] or "node --check failed", root))
        sts.append("FAIL")
    return _combine_statuses(sts), findings


def _maybe_run_js_fallback(root: Path, files: Optional[Sequence[str]], statuses: Dict[str, str], policy_pack: Optional[Mapping[str, Any]], *, run_sub_fn: Any, which_fn: Any, timeout_sec: float, diagnostics: Dict[str, str]) -> List[Dict[str, Any]]:
    pref = str((policy_pack or {}).get("js_linter") or "").strip().lower()
    if pref != "node_check":
        if statuses.get("eslint") != "TOOL_MISSING":
            return []
        node_hit = which_fn("node") if which_fn is not None else shutil.which("node")
        if not node_hit:
            return []
    nc_st, nc_f = _run_node_check_fallback(root, files, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=timeout_sec, diagnostics=diagnostics)
    statuses["node_check"] = nc_st
    if statuses.get("eslint") in ("TOOL_MISSING", "SKIPPED") and nc_st != "SKIPPED" and not _has_unchecked_js_files(root, files):
        statuses["eslint"] = "SKIPPED"
    return nc_f


def _run_cli_tool(tool: str, cmd: List[str], root: Path, *, run_sub_fn: Any, which_fn: Any, timeout_sec: float, diagnostics: Optional[Dict[str, str]] = None, batch_targets: Optional[Sequence[str]] = None, allowed_rel_filter: Optional[set[str]] = None) -> Tuple[str, List[Dict[str, Any]]]:
    sanitized_env = build_sanitized_env(os.environ)
    if tool == "mypy" and (root / "scripts").is_dir():
        sanitized_env["MYPYPATH"] = str(root / "scripts")
    exe = which_fn(tool) if which_fn is not None else shutil.which(tool, path=sanitized_env.get("PATH"))
    if not exe:
        return "TOOL_MISSING", []
    runner = run_sub_fn or _default_run_sub
    target_batches = _batch_target_args(sum(len(x) + 3 for x in [exe, *cmd[1:]]), batch_targets) if batch_targets is not None else [[]]
    all_items: List[Dict[str, Any]] = []
    batch_statuses: List[str] = []
    for chunk in target_batches:
        full_cmd = [exe, *cmd[1:], *chunk]
        try:
            proc = runner(full_cmd, cwd=root, env=sanitized_env, timeout_sec=timeout_sec)
        except (OSError, subprocess.TimeoutExpired) as exc:
            batch_statuses.append("UNVERIFIED")
            if diagnostics is not None:
                diagnostics[tool] = f"{type(exc).__name__}: {exc}"[:300]
            continue
        rc = int(getattr(proc, "returncode", 1))
        st, items = _CLI_PARSERS[tool](rc, _to_text(getattr(proc, "stdout", "")), root)
        if allowed_rel_filter is not None:
            items = [it for it in items if it["file"].replace("\\", "/").lower() in allowed_rel_filter]
            if st == "FAIL" and not items and rc == 1:
                st = "PASS"
        stderr_txt = _to_text(getattr(proc, "stderr", "")).strip()
        if st == "UNVERIFIED" and stderr_txt and diagnostics is not None:
            diagnostics[tool] = stderr_txt[:300]
        batch_statuses.append(st)
        all_items.extend(items)
    return _combine_statuses(batch_statuses), all_items


def _run_opengrep(root: Path, files: Optional[Sequence[str]], run_sub_fn: Any, which_fn: Any, timeout_sec: float) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        from _internal.ast_guard_validator.appsec_engine import run_opengrep_scan
    except ImportError:
        return "UNVERIFIED", []
    og = run_opengrep_scan(root, files=_confined_files(root, files) if files is not None else None, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=timeout_sec)
    items = [_mk("opengrep", it.get("rule_id") or "", it.get("file") or "", it.get("line", 0), it.get("severity") or "MEDIUM", it.get("message") or "", root) for it in og.get("findings") or []]
    return str(og.get("status") or "UNVERIFIED"), items


def _run_npm_audit_check(ae: Any, root: Path, run_sub_fn: Any, which_fn: Any, timeout_sec: float) -> Tuple[str, List[Dict[str, Any]]]:
    if not ((root / "package.json").is_file() and any((root / lf).is_file() for lf in _LOCKFILES)):
        return "SKIPPED", []
    finder = which_fn or shutil.which
    if not any(finder(pm) for pm in ("npm", "pnpm", "yarn")):
        return "TOOL_MISSING", []
    na = ae.run_npm_audit_safe(root, run_sub_fn=run_sub_fn, timeout_sec=min(timeout_sec, 15.0))
    hc = int(na.get("high_or_critical", 0) or 0)
    return str(na.get("status") or "UNVERIFIED"), ([_mk("npm_audit", "NPM-AUDIT-VULN", "package.json", 1, "HIGH", f"{hc} high/critical vulnerabilities", root)] if hc > 0 else [])


def _run_opengrep_and_appsec(root: Path, files: Optional[Sequence[str]], *, run_sub_fn: Any, which_fn: Any, timeout_sec: float) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    try:
        from _internal.ast_guard_validator import appsec_engine as ae
    except ImportError:
        return {"opengrep": "UNVERIFIED", "appsec_static": "UNVERIFIED", "npm_audit": "UNVERIFIED"}, []
    og_st, og_f = _run_opengrep(root, files, run_sub_fn, which_fn, timeout_sec)
    st = ae.scan_appsec_directory(root, files=_confined_files(root, files) if files is not None else None)
    raw_st_f = st.get("findings") or []
    st_f = [_mk("appsec_static", it.get("rule_id") or "", it.get("file_path") or "", it.get("line", 0), it.get("severity") or "MEDIUM", it.get("message") or "", root) for it in raw_st_f]
    if files is not None:
        allowed = {_norm_rel(str(p), root).lower() for p in _confined_files(root, files)}
        st_f = [it for it in st_f if it["file"].lower() in allowed]
    appsec_st = "SKIPPED" if st.get("reason") == "0_TARGETS" else ("FAIL" if st_f else ("PASS" if (files is not None and raw_st_f and st.get("status") == "FAIL") else str(st.get("status") or "UNVERIFIED")))
    na_st, na_f = _run_npm_audit_check(ae, root, run_sub_fn, which_fn, timeout_sec)
    return {"opengrep": og_st, "appsec_static": appsec_st, "npm_audit": na_st}, [*og_f, *st_f, *na_f]


def _scan_py_ast_guard(rel: str, code: str, root: Path, validator_cls: Any, goodhart_fn: Any) -> List[Dict[str, Any]]:
    items = [_mk("ast_guard", v.violation_type.value, rel, int(v.line_number or 0), v.severity, v.message, root) for v in validator_cls.check_sast_constructs(code, target_file=rel)]
    if not (rel.lower().startswith("tests/") or Path(rel).name.lower().startswith("test_")):
        return items
    try:
        tree = ast.parse(code, filename=rel)
    except SyntaxError:
        return items
    items.extend(_mk("ast_guard", a.get("rule_id") or "GOODHART", rel, int(a.get("line_number") or 0), a.get("severity") or "MEDIUM", a.get("message") or "", root) for a in goodhart_fn(tree, filename=rel, rel_path=rel, source_code=code))
    return items


def _resolve_ruff_config_path(root: Path) -> Optional[Path]:
    rel = Path("nk_genome/configs/presets/ruff_nk_v3.toml")
    cands = [root / "ruff.toml", *(b / rel for b in Path(__file__).resolve().parents[3:])]
    return next((p for p in cands if not is_reparse_entry(p) and p.is_file()), None)


def _build_ruff_cmd(root: Path, ruff_excl: str) -> List[str]:
    cfg = _resolve_ruff_config_path(root)
    cfg_args = ["--config", str(cfg)] if cfg else []
    return ["ruff", "check", "--output-format", "json", *cfg_args, "--extend-select", "F821,S102,S301,S307,S501,S602,S608", "--exclude", ruff_excl]


def _resolve_code_shape_profile(root: Path) -> str:
    proj = root / "nk_project.json"
    has_app = not is_reparse_entry(proj) and proj.is_file()
    is_hub = (root / ".agents" / "skills").is_dir()
    is_cp = (not has_app or is_hub) and ((root / ".cabina_control_plane").is_file() or ((root / "scripts").is_dir() and (root / "nk_genome").is_dir()))
    return "control-plane" if is_cp else "app-repo"


def _run_code_shape_guard(root: Path, py_items: Sequence[Tuple[Path, str, str]]) -> List[Dict[str, Any]]:
    bp = root / "nk_tracking" / "arch_baseline.json"
    base = read_json_safe(bp, require_dict=True, reparse_check=is_reparse_entry) or {}
    prof = _resolve_code_shape_profile(root)
    if should_skip_code_shape(root, prof, base):
        return []
    from _internal.nk_common import code_shape as cs
    pol, reports, lmap, out = cs.load_code_shape_policy(workspace_root=root), [], {}, []
    for fp, _, code in py_items:
        rel = _norm_rel(str(fp), root)
        try:
            raw_b = fp.read_bytes()
            raw_sz, raw_src = len(raw_b), raw_b.decode("utf-8-sig", errors="replace")
        except OSError:
            raw_sz, raw_src = len(code.encode("utf-8")), code
        rep = cs.evaluate_file_shape(rel, raw_src, policy=pol, profile=prof)
        reports.append({**rep, "bytes": raw_sz})
        kfp = cs.STAGING_PREFIX_RE.sub("", rel)
        for v in rep["violations"]:
            rid, ln = v["rule_id"], int(v.get("line_number") or 1)
            lmap.setdefault((kfp, rid, str(v.get("symbol_name") or "")), ln)
            lmap.setdefault((kfp, rid, ""), ln)
    for r in cs.evaluate_baseline_ratchet(reports, base, policy=pol)["regressions"]:
        fp, rid, sym = r["file_path"], r["rule_id"], str(r.get("symbol_name") or "")
        ln = int(r.get("line_number") or 0) or lmap.get((fp, rid, sym), lmap.get((fp, rid, ""), 1))
        out.append(_mk("ast_guard", rid, fp, ln, "HIGH", r["message"], root))
    return out


def _run_ast_guard(root: Path, py_files: List[Path]) -> Tuple[str, List[Dict[str, Any]]]:
    if not py_files:
        return "SKIPPED", []
    try:
        from _internal.ast_guard_validator.anti_goodhart_rules import collect_anti_goodhart_violations
        from _internal.ast_guard_validator.dead_code_guard import find_silent_fail_open_violations
        from _internal.ast_guard_validator.validator import ASTGuardValidator
    except ImportError:
        return "UNVERIFIED", []
    findings: List[Dict[str, Any]] = []
    py_items: List[Tuple[Path, str, str]] = []
    for fp in py_files:
        try:
            code = fp.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        rel = _norm_rel(str(fp), root)
        py_items.append((fp, "", code))
        findings.extend(_scan_py_ast_guard(rel, code, root, ASTGuardValidator, collect_anti_goodhart_violations))
    findings.extend(_mk("ast_guard", s.rule_id, s.file_path, int(s.line_number or 0), s.severity, s.message, root) for s in find_silent_fail_open_violations(py_items))
    findings.extend(_run_code_shape_guard(root, py_items))
    return ("PASS" if not findings else "FAIL"), findings


def _build_cli_specs(root: Path, files: Optional[Sequence[str]], py_files: List[Path]) -> Tuple[Dict[str, Optional[List[str]]], Dict[str, List[str]], Optional[set[str]]]:
    has_py = bool(py_files)
    py_tgts = [str(f) for f in py_files] if py_files else []
    mypy_cmd = build_mypy_cmd(root, files, has_py)
    confined = _confined_files(root, files) if files is not None else None
    pip_cmd = build_pip_audit_cmd(root, confined, has_root_manifest_fn=_has_py_deps_manifest, pyproject_has_deps_fn=_pyproject_has_deps)
    has_stg_tgt = any(".staging" in p.as_posix().lower() for p in (root, *py_files))
    has_tst_tgt = any("tests/" in p.as_posix().lower() or p.name.lower().startswith("test_") for p in (root, *py_files))
    ruff_excl = ".git,.venv,venv,node_modules,__pycache__,dist,build,.next" if has_stg_tgt else ".git,.venv,venv,node_modules,.staging,__pycache__,dist,build,.next"
    bandit_excl = ",".join(p for p in ("tests", ".venv", ".staging", "node_modules", "venv", ".git") if not ((p == ".staging" and has_stg_tgt) or (p == "tests" and has_tst_tgt)))
    ruff_cmd = _build_ruff_cmd(root, ruff_excl) if has_py else None
    bandit_cmd = ["bandit", "-r", "-x", bandit_excl, "-s", "B101", "-f", "json", "-q"] if has_py else None
    allowed_set = {_norm_rel(str(p), root).lower() for p in confined} if confined is not None else None
    js_tgts = [str(p) for p in confined if p.suffix.lower() in _JS_EXTS] if confined is not None else ["."]
    has_in_scope = confined is None or bool(confined)
    gl_src = str(confined[0]) if (confined is not None and len(confined) == 1) else "."
    specs: Dict[str, Optional[List[str]]] = {
        "ruff": ruff_cmd, "mypy": mypy_cmd, "bandit": bandit_cmd,
        "gitleaks": ["gitleaks", "detect", "--no-git", "--source", gl_src, "--report-format", "json", "--report-path", "-"] if has_in_scope else None,
        "pip-audit": pip_cmd,
        "eslint": ["eslint", "-f", "json"] if (_has_js_files(root, files) and (confined is None or bool(js_tgts))) else None,
        "tsc": ["tsc", "--noEmit"] if (root / "tsconfig.json").is_file() else None,
    }
    batches: Dict[str, List[str]] = {t: py_tgts for t in ("ruff", "mypy", "bandit")} if has_py else {}
    if specs["eslint"] is not None:
        batches["eslint"] = js_tgts
    return specs, batches, (allowed_set if (confined is not None and len(confined) != 1) else None)


def _compute_score(deduped: Sequence[Dict[str, Any]]) -> Tuple[float, Dict[str, int]]:
    counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for f in deduped:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    pen = counts["CRITICAL"] * 2.5 + counts["HIGH"] * 1.5 + counts["MEDIUM"] * 0.5 + counts["LOW"] * 0.1
    return round(max(0.0, min(10.0, 10.0 - pen)), 2), counts


def _missing_root_result() -> Dict[str, Any]:
    return {
        "tool_statuses": {}, "tool_diagnostics": {}, "executed_tools": [], "unverified_tools": ["root_missing"],
        "failed_tools": [], "skipped_tools": [], "sarif_verified_density": 0.0, "critical_count": 0, "high_count": 0,
        "medium_count": 0, "low_count": 0, "findings": [], "sarif": build_sarif_document([]),
        "deterministic_score_10": 0.0, "truncated": False, "scope_coverage": "UNVERIFIED",
    }


def run_deterministic_sarif_audit(project_root: Path, *, files: Optional[Sequence[str]] = None, run_sub_fn: Any = None, which_fn: Any = None, timeout_sec: float = 45.0, policy_pack: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Esegue scanner deterministici, normalizza in SARIF 2.1.0 e calcola M4."""
    root = Path(project_root)
    if not root.is_dir():
        return _missing_root_result()
    eff_to, py_files = min(max(1.0, float(timeout_sec)), 90.0), _collect_py_files(root, files)
    truncated = len(py_files) > 2000
    py_files = py_files[:2000] if truncated else py_files
    statuses, raw_findings = _run_opengrep_and_appsec(root, files, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=eff_to)
    statuses["ast_guard"], ag_findings = _run_ast_guard(root, py_files)
    raw_findings.extend(ag_findings)
    diagnostics: Dict[str, str] = {}
    specs, batches, gl_filter = _build_cli_specs(root, files, py_files)
    mypy_filter = build_mypy_rel_filter(root, files, _confined_files, _norm_rel)
    for tool, cmd in specs.items():
        if cmd is None:
            statuses[tool] = "SKIPPED"
            continue
        rel_flt = select_tool_rel_filter(tool, gl_filter, mypy_filter)
        statuses[tool], tf = _run_cli_tool(tool, cmd, root, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=eff_to, diagnostics=diagnostics, batch_targets=batches.get(tool), allowed_rel_filter=rel_flt)
        raw_findings.extend(tf)
    raw_findings.extend(_maybe_run_js_fallback(root, files, statuses, policy_pack, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=eff_to, diagnostics=diagnostics))
    deduped = deduplicate_findings(raw_findings)
    score, counts = _compute_score(deduped)
    executed = sorted(t for t, s in statuses.items() if s in ("PASS", "FAIL"))
    unverified = sorted(t for t, s in statuses.items() if s in ("UNVERIFIED", "TOOL_MISSING"))
    denom = len(executed) + len(unverified)
    return {
        "tool_statuses": statuses, "tool_diagnostics": diagnostics, "executed_tools": executed, "unverified_tools": unverified,
        "failed_tools": sorted(t for t, s in statuses.items() if s == "FAIL"),
        "skipped_tools": sorted(t for t, s in statuses.items() if s == "SKIPPED"),
        "sarif_verified_density": round(len(executed) / denom, 4) if denom > 0 else 0.0,
        "critical_count": counts["CRITICAL"], "high_count": counts["HIGH"], "medium_count": counts["MEDIUM"], "low_count": counts["LOW"],
        "findings": deduped, "sarif": build_sarif_document(deduped), "deterministic_score_10": score,
        "truncated": truncated, "scope_coverage": "UNVERIFIED" if truncated else "COMPLETE",
    }
