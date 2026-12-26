# -*- coding: utf-8 -*-
"""Normalizzatore SARIF 2.1.0, deduplica findings e metrica M4 per NK-Verify v7."""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

from _internal.nk_common.io import is_reparse_entry, read_json_safe
from _internal.nk_verify_engine import VERIFY_SCHEMA_VERSION, build_sanitized_env
from _internal.nk_verify_engine.sarif_parsers import (  # noqa: F401
    _CLI_PARSERS,
    _DET_ORIGIN,
    _FP001_LOCK_FILES,
    _FP001_RULE_ALLOW,
    _MYPY_RE,
    _PY_MANIFESTS,
    _REAL_SECRET_RULES,
    _RUFF_HIGH_RULES,
    _TSC_RE,
    _detect_py_manifest,
    _has_py_deps_manifest,
    _is_fp001_gitleaks,
    _is_test_rel,
    _loads_safe,
    _lock_files_has_sha,
    _mk,
    _norm_rel,
    _norm_sev,
    _parse_bandit,
    _parse_eslint,
    _parse_gitleaks,
    _parse_mypy,
    _parse_pip_audit,
    _parse_ruff,
    _parse_tsc,
    _pyproject_has_deps,
    _ruff_severity,
    _strip_dot_slash,
    _to_text,
)
from _internal.nk_verify_engine.sarif_scoping import (
    build_mypy_cmd,
    build_mypy_rel_filter,
    build_pip_audit_cmd,
    filter_node_check_js_files,
    select_tool_rel_filter,
    should_skip_code_shape,
)

_SARIF_SCHEMA_URL = "https://json.schemastore.org/sarif-2.1.0.json"
_SKIP_DIRS = frozenset((".git", ".venv", "venv", "node_modules", "__pycache__", ".staging", ".wal", "dist", "build", ".next"))
_SEV_RANK: Dict[str, int] = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}
_SEV_SARIF: Dict[str, str] = {"CRITICAL": "error", "HIGH": "error", "MEDIUM": "warning", "LOW": "note"}
_NODE_LINE_RE = re.compile(r":(\d+)(?:\b|$)")
_LOCKFILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")
_JS_EXTS = frozenset((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"))
_JS_CHECK_EXTS = frozenset((".js", ".mjs", ".cjs"))
_JS_UNCHECKED_EXTS = _JS_EXTS - _JS_CHECK_EXTS
_RICH_PROPS = ("status", "evidence", "source", "sink", "impact", "confidence", "repro_hint", "origin")
_NOISE_RULE_IDS = frozenset(("B404", "B603", "IMPORT-UNTYPED", "TRY004"))
_WIN32_BATCH_MAX_CHARS = 24000
_FI_H3_ERRORS = (OSError, subprocess.SubprocessError, ValueError, TypeError, RuntimeError)
_CLI_TOOL_OPT_KEYS = frozenset(("batch_targets", "allowed_rel_filter"))


def is_info_noise_finding(finding: Dict[str, Any]) -> bool:
    """Filtro condiviso tra produzione e calibrazione per noise informativo noto."""
    rid = str(finding.get("ruleId") or finding.get("rule_id") or "").upper()
    return rid in _NOISE_RULE_IDS


def _default_run_sub(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_sec, shell=False)  # noqa: S603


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


def _record_tool_diag(diagnostics: Optional[Dict[str, str]], tool: str, message: str) -> None:
    if diagnostics is not None and message:
        diagnostics[tool] = message[:300]


def _run_node_check_fallback(
    root: Path, files: Optional[Sequence[str]], *, run_sub_fn: Any, which_fn: Any, timeout_sec: float, diagnostics: Dict[str, str],
) -> Tuple[str, List[Dict[str, Any]]]:
    js_files = filter_node_check_js_files(root, _collect_js_check_files(root, files), _norm_rel)
    if not js_files:
        return "SKIPPED", []
    env = build_sanitized_env(os.environ)
    try:
        exe = which_fn("node") if which_fn is not None else shutil.which("node", path=env.get("PATH"))
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "node_check", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []
    if not exe:
        _record_tool_diag(diagnostics, "node_check", "TOOL_MISSING")
        return "TOOL_MISSING", []
    runner, findings, sts = run_sub_fn or _default_run_sub, [], []
    for jf in js_files:
        try:
            proc = runner([exe, "--check", str(jf)], cwd=root, env=env, timeout_sec=timeout_sec)
            rc = int(getattr(proc, "returncode", 1))
        except _FI_H3_ERRORS as exc:
            sts.append("UNVERIFIED")
            _record_tool_diag(diagnostics, "node_check", f"{type(exc).__name__}: {exc}")
            continue
        if rc == 0:
            sts.append("PASS")
            continue
        err_txt = (_to_text(getattr(proc, "stderr", "")) or _to_text(getattr(proc, "stdout", ""))).strip()
        m_ln = _NODE_LINE_RE.search(err_txt)
        ln = int(m_ln.group(1)) if m_ln else 1
        findings.append(_mk("node_check", "NODE-SYNTAX", _norm_rel(str(jf), root), ln, "HIGH", err_txt[:240] or "node --check failed", root))
        sts.append("FAIL")
    return _combine_statuses(sts), findings


def _has_node_for_fallback(which_fn: Any, statuses: Dict[str, str], diagnostics: Dict[str, str]) -> bool:
    try:
        return bool(which_fn("node") if which_fn is not None else shutil.which("node"))
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "node_check", f"{type(exc).__name__}: {exc}")
        statuses["node_check"] = "UNVERIFIED"
        return False


def _maybe_run_js_fallback(root: Path, files: Optional[Sequence[str]], statuses: Dict[str, str], policy_pack: Optional[Mapping[str, Any]], *, run_sub_fn: Any, which_fn: Any, timeout_sec: float, diagnostics: Dict[str, str]) -> List[Dict[str, Any]]:
    pref = str((policy_pack or {}).get("js_linter") or "").strip().lower()
    if pref != "node_check":
        if statuses.get("eslint") != "TOOL_MISSING":
            return []
        if not _has_node_for_fallback(which_fn, statuses, diagnostics):
            return []
    nc_st, nc_f = _run_node_check_fallback(root, files, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=timeout_sec, diagnostics=diagnostics)
    statuses["node_check"] = nc_st
    if statuses.get("eslint") in ("TOOL_MISSING", "SKIPPED") and nc_st != "SKIPPED" and not _has_unchecked_js_files(root, files):
        statuses["eslint"] = "SKIPPED"
    return nc_f


def _resolve_cli_exe(tool: str, env: Dict[str, str], which_fn: Any, diagnostics: Optional[Dict[str, str]]) -> Tuple[Optional[str], Optional[str]]:
    try:
        exe = which_fn(tool) if which_fn is not None else shutil.which(tool, path=env.get("PATH"))
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, tool, f"{type(exc).__name__}: {exc}")
        return None, "UNVERIFIED"
    if not exe:
        _record_tool_diag(diagnostics, tool, "TOOL_MISSING")
        return None, "TOOL_MISSING"
    return str(exe), None


def _exec_cli_chunk(
    tool: str, full_cmd: List[str], root: Path, runner: Any,
    env: Dict[str, str], timeout_sec: float, allowed_rel_filter: Optional[set[str]], diagnostics: Optional[Dict[str, str]],
) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        proc = runner(full_cmd, cwd=root, env=env, timeout_sec=timeout_sec)
        rc = int(getattr(proc, "returncode", 1))
        st, items = _CLI_PARSERS[tool](rc, _to_text(getattr(proc, "stdout", "")), root)
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, tool, f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []
    if allowed_rel_filter is not None:
        items = [it for it in items if it["file"].replace("\\", "/").lower() in allowed_rel_filter]
        if st == "FAIL" and not items and rc == 1:
            st = "PASS"
    if st == "UNVERIFIED":
        stderr_txt = _to_text(getattr(proc, "stderr", "")).strip()
        _record_tool_diag(diagnostics, tool, stderr_txt or f"rc={rc}: unverified_or_malformed_output")
    return st, items


def _run_cli_tool(
    tool: str, cmd: List[str], root: Path, *, run_sub_fn: Any = None, which_fn: Any = None,
    timeout_sec: float = 45.0, diagnostics: Optional[Dict[str, str]] = None, **scope_opts: Any,
) -> Tuple[str, List[Dict[str, Any]]]:
    if unknown := set(scope_opts) - _CLI_TOOL_OPT_KEYS:
        raise TypeError(f"_run_cli_tool() got unexpected keyword arguments: {sorted(unknown)}")
    batch_targets: Optional[Sequence[str]] = scope_opts.get("batch_targets")
    allowed_rel_filter: Optional[set[str]] = scope_opts.get("allowed_rel_filter")
    sanitized_env = build_sanitized_env(os.environ)
    if tool == "mypy" and (root / "scripts").is_dir():
        sanitized_env["MYPYPATH"] = str(root / "scripts")
    exe, err_status = _resolve_cli_exe(tool, sanitized_env, which_fn, diagnostics)
    if err_status is not None or exe is None:
        return err_status or "TOOL_MISSING", []
    runner = run_sub_fn or _default_run_sub
    target_batches = _batch_target_args(sum(len(x) + 3 for x in [exe, *cmd[1:]]), batch_targets) if batch_targets is not None else [[]]
    all_items: List[Dict[str, Any]] = []
    batch_statuses: List[str] = []
    for chunk in target_batches:
        st, items = _exec_cli_chunk(tool, [exe, *cmd[1:], *chunk], root, runner, sanitized_env, timeout_sec, allowed_rel_filter, diagnostics)
        batch_statuses.append(st)
        all_items.extend(items)
    return _combine_statuses(batch_statuses), all_items


def _normalize_opengrep_findings(og: Mapping[str, Any], root: Path) -> Tuple[List[Dict[str, Any]], bool]:
    raw_items = og.get("findings")
    if raw_items is None:
        return [], False
    if not isinstance(raw_items, list) or any(not isinstance(it, Mapping) for it in raw_items):
        return [], True
    return [
        _mk("opengrep", it.get("rule_id") or "", it.get("file") or "", it.get("line", 0), it.get("severity") or "MEDIUM", it.get("message") or "", root)
        for it in raw_items
    ], False


def _run_opengrep(
    root: Path, files: Optional[Sequence[str]], run_sub_fn: Any, which_fn: Any,
    timeout_sec: float, diagnostics: Optional[Dict[str, str]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        from _internal.ast_guard_validator.appsec_engine import run_opengrep_scan
    except ImportError as exc:
        _record_tool_diag(diagnostics, "opengrep", f"ImportError: {exc}")
        return "UNVERIFIED", []
    try:
        scoped = _confined_files(root, files) if files is not None else None
        og = run_opengrep_scan(root, files=scoped, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=timeout_sec)
        if not isinstance(og, Mapping):
            _record_tool_diag(diagnostics, "opengrep", "invalid_opengrep_payload")
            return "UNVERIFIED", []
        items, malformed = _normalize_opengrep_findings(og, root)
        if malformed:
            _record_tool_diag(diagnostics, "opengrep", "malformed_opengrep_findings")
            return "UNVERIFIED", []
        st = str(og.get("status") or "UNVERIFIED")
        if st in ("UNVERIFIED", "TOOL_MISSING"):
            _record_tool_diag(diagnostics, "opengrep", str(og.get("reason") or og.get("error") or st))
        return st, items
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "opengrep", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []


def _run_npm_audit_check(
    ae: Any, root: Path, run_sub_fn: Any, which_fn: Any,
    timeout_sec: float, diagnostics: Optional[Dict[str, str]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    if not ((root / "package.json").is_file() and any((root / lf).is_file() for lf in _LOCKFILES)):
        return "SKIPPED", []
    finder = which_fn or shutil.which
    try:
        if not any(finder(pm) for pm in ("npm", "pnpm", "yarn")):
            _record_tool_diag(diagnostics, "npm_audit", "TOOL_MISSING")
            return "TOOL_MISSING", []
        na = ae.run_npm_audit_safe(root, run_sub_fn=run_sub_fn, timeout_sec=min(timeout_sec, 15.0))
        if not isinstance(na, Mapping):
            _record_tool_diag(diagnostics, "npm_audit", "invalid_npm_audit_payload")
            return "UNVERIFIED", []
        hc = int(na.get("high_or_critical", 0) or 0)
        st = str(na.get("status") or "UNVERIFIED")
        if st in ("UNVERIFIED", "TOOL_MISSING"):
            _record_tool_diag(diagnostics, "npm_audit", str(na.get("reason") or na.get("error") or st))
        findings = [_mk("npm_audit", "NPM-AUDIT-VULN", "package.json", 1, "HIGH", f"{hc} high/critical vulnerabilities", root)] if hc > 0 else []
        return st, findings
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "npm_audit", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []


def _is_malformed_appsec_findings(raw_st_f: Any) -> bool:
    return not isinstance(raw_st_f, list) or any(not isinstance(it, Mapping) for it in raw_st_f)


def _normalize_appsec_findings(
    raw_st_f: Any, root: Path, scoped: Optional[List[Path]],
) -> Tuple[List[Dict[str, Any]], bool]:
    if _is_malformed_appsec_findings(raw_st_f):
        return [], True
    st_f = [
        _mk("appsec_static", it.get("rule_id") or "", it.get("file_path") or "", it.get("line", 0), it.get("severity") or "MEDIUM", it.get("message") or "", root)
        for it in raw_st_f
    ]
    if scoped is None:
        return st_f, False
    allowed = {_norm_rel(str(p), root).lower() for p in scoped}
    return [it for it in st_f if it["file"].lower() in allowed], False


def _resolve_appsec_static_status(
    st_res: Mapping[str, Any], st_f: List[Dict[str, Any]], raw_st_f: Any,
    has_files_scope: bool, diagnostics: Optional[Dict[str, str]],
) -> Tuple[str, List[Dict[str, Any]]]:
    if _is_malformed_appsec_findings(raw_st_f):
        _record_tool_diag(diagnostics, "appsec_static", "malformed_appsec_findings")
        return "UNVERIFIED", []
    if st_res.get("reason") == "0_TARGETS":
        return "SKIPPED", []
    if st_f:
        return "FAIL", st_f
    if has_files_scope and raw_st_f and st_res.get("status") == "FAIL":
        return "PASS", []
    final_st = str(st_res.get("status") or "UNVERIFIED")
    if final_st == "UNVERIFIED":
        _record_tool_diag(diagnostics, "appsec_static", str(st_res.get("reason") or "UNVERIFIED"))
    return final_st, []


def _run_appsec_static_check(
    ae: Any, root: Path, files: Optional[Sequence[str]], diagnostics: Optional[Dict[str, str]],
) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        scoped = _confined_files(root, files) if files is not None else None
        st_res = ae.scan_appsec_directory(root, files=scoped)
        if not isinstance(st_res, Mapping):
            _record_tool_diag(diagnostics, "appsec_static", "invalid_appsec_payload")
            return "UNVERIFIED", []
        raw_st_f = [] if st_res.get("findings") is None else st_res.get("findings")
        st_f, malformed = _normalize_appsec_findings(raw_st_f, root, scoped)
        if malformed:
            _record_tool_diag(diagnostics, "appsec_static", "malformed_appsec_findings")
            return "UNVERIFIED", []
        return _resolve_appsec_static_status(st_res, st_f, raw_st_f, files is not None, diagnostics)
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "appsec_static", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []


def _run_opengrep_and_appsec(
    root: Path, files: Optional[Sequence[str]], *, run_sub_fn: Any, which_fn: Any,
    timeout_sec: float, diagnostics: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    try:
        from _internal.ast_guard_validator import appsec_engine as ae
    except ImportError as exc:
        for tool_name in ("opengrep", "appsec_static", "npm_audit"):
            _record_tool_diag(diagnostics, tool_name, f"ImportError: {exc}")
        return {"opengrep": "UNVERIFIED", "appsec_static": "UNVERIFIED", "npm_audit": "UNVERIFIED"}, []
    try:
        og_st, og_f = _run_opengrep(root, files, run_sub_fn, which_fn, timeout_sec, diagnostics=diagnostics)
        appsec_st, st_f = _run_appsec_static_check(ae, root, files, diagnostics)
        na_st, na_f = _run_npm_audit_check(ae, root, run_sub_fn, which_fn, timeout_sec, diagnostics=diagnostics)
        return {"opengrep": og_st, "appsec_static": appsec_st, "npm_audit": na_st}, [*og_f, *st_f, *na_f]
    except _FI_H3_ERRORS as exc:
        for tool_name in ("opengrep", "appsec_static", "npm_audit"):
            _record_tool_diag(diagnostics, tool_name, f"{type(exc).__name__}: {exc}")
        return {"opengrep": "UNVERIFIED", "appsec_static": "UNVERIFIED", "npm_audit": "UNVERIFIED"}, []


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


def _build_py_linter_cmds(
    root: Path, files: Optional[Sequence[str]], py_files: List[Path], confined: Optional[List[Path]],
) -> Dict[str, Optional[List[str]]]:
    has_py = bool(py_files)
    all_targets = (root, *py_files)
    has_stg_tgt = any(".staging" in p.as_posix().lower() for p in all_targets)
    has_tst_tgt = any("tests/" in p.as_posix().lower() or p.name.lower().startswith("test_") for p in all_targets)
    ruff_excl = ".git,.venv,venv,node_modules,__pycache__,dist,build,.next" if has_stg_tgt else ".git,.venv,venv,node_modules,.staging,__pycache__,dist,build,.next"
    bandit_excl = ",".join(p for p in ("tests", ".venv", ".staging", "node_modules", "venv", ".git") if not ((p == ".staging" and has_stg_tgt) or (p == "tests" and has_tst_tgt)))
    return {
        "ruff": _build_ruff_cmd(root, ruff_excl) if has_py else None,
        "mypy": build_mypy_cmd(root, files, has_py),
        "bandit": ["bandit", "-r", "-x", bandit_excl, "-s", "B101", "-f", "json", "-q"] if has_py else None,
        "pip-audit": build_pip_audit_cmd(root, confined, has_root_manifest_fn=_has_py_deps_manifest, pyproject_has_deps_fn=_pyproject_has_deps),
    }


def _build_gitleaks_spec(
    root: Path, confined: Optional[List[Path]],
) -> Tuple[Optional[List[str]], Optional[set[str]]]:
    if confined is None:
        return ["gitleaks", "detect", "--no-git", "--source", ".", "--report-format", "json", "--report-path", "-"], None
    allowed_set = {_norm_rel(str(p), root).lower() for p in confined}
    if not confined:
        return None, allowed_set
    gl_src = str(confined[0]) if len(confined) == 1 else "."
    cmd = ["gitleaks", "detect", "--no-git", "--source", gl_src, "--report-format", "json", "--report-path", "-"]
    return cmd, (None if len(confined) == 1 else allowed_set)


def _build_gl_and_js_cmds(
    root: Path, files: Optional[Sequence[str]], confined: Optional[List[Path]],
) -> Tuple[Dict[str, Optional[List[str]]], List[str], Optional[set[str]]]:
    gl_cmd, gl_filter = _build_gitleaks_spec(root, confined)
    js_tgts = [str(p) for p in confined if p.suffix.lower() in _JS_EXTS] if confined is not None else ["."]
    has_eslint = _has_js_files(root, files) and (confined is None or bool(js_tgts))
    cmds: Dict[str, Optional[List[str]]] = {
        "gitleaks": gl_cmd,
        "eslint": ["eslint", "-f", "json"] if has_eslint else None,
        "tsc": ["tsc", "--noEmit"] if (root / "tsconfig.json").is_file() else None,
    }
    return cmds, js_tgts, gl_filter


def _build_cli_specs(root: Path, files: Optional[Sequence[str]], py_files: List[Path]) -> Tuple[Dict[str, Optional[List[str]]], Dict[str, List[str]], Optional[set[str]]]:
    confined = _confined_files(root, files) if files is not None else None
    py_cmds = _build_py_linter_cmds(root, files, py_files, confined)
    extra_cmds, js_tgts, gl_filter = _build_gl_and_js_cmds(root, files, confined)
    specs: Dict[str, Optional[List[str]]] = {
        "ruff": py_cmds["ruff"], "mypy": py_cmds["mypy"], "bandit": py_cmds["bandit"],
        "gitleaks": extra_cmds["gitleaks"], "pip-audit": py_cmds["pip-audit"],
        "eslint": extra_cmds["eslint"], "tsc": extra_cmds["tsc"],
    }
    py_tgts = [str(f) for f in py_files] if py_files else []
    batches: Dict[str, List[str]] = {t: py_tgts for t in ("ruff", "mypy", "bandit")} if py_files else {}
    if specs["eslint"] is not None:
        batches["eslint"] = js_tgts
    return specs, batches, gl_filter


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


def _run_ast_guard_safe(root: Path, py_files: List[Path], diagnostics: Dict[str, str]) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        return _run_ast_guard(root, py_files)
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "ast_guard", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []


def run_deterministic_sarif_audit(project_root: Path, *, files: Optional[Sequence[str]] = None, run_sub_fn: Any = None, which_fn: Any = None, timeout_sec: float = 45.0, policy_pack: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Esegue scanner deterministici, normalizza in SARIF 2.1.0 e calcola M4."""
    root = Path(project_root)
    if not root.is_dir():
        return _missing_root_result()
    eff_to, py_files = min(max(1.0, float(timeout_sec)), 90.0), _collect_py_files(root, files)
    truncated = len(py_files) > 2000
    py_files = py_files[:2000] if truncated else py_files
    diagnostics: Dict[str, str] = {}
    statuses, raw_findings = _run_opengrep_and_appsec(root, files, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=eff_to, diagnostics=diagnostics)
    statuses["ast_guard"], ag_findings = _run_ast_guard_safe(root, py_files, diagnostics)
    raw_findings.extend(ag_findings)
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
