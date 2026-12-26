# [ROLE]: Scoped file collectors, CLI batch runner, JS fallback, and AppSec/OpenGrep runners.
"""Runner deterministici di file collection, CLI tool, fallback JS e AppSec/OpenGrep."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_verify_engine import build_sanitized_env
from _internal.nk_verify_engine.sarif_parsers import _CLI_PARSERS, _mk, _norm_rel, _to_text
from _internal.nk_verify_engine.sarif_scoping import filter_node_check_js_files

_SKIP_DIRS = frozenset(
    (
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".staging",
        ".wal",
        "dist",
        "build",
        ".next",
    )
)
_NODE_LINE_RE = re.compile(r":(\d+)(?:\b|$)")
_LOCKFILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")
_JS_EXTS = frozenset((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"))
_JS_CHECK_EXTS = frozenset((".js", ".mjs", ".cjs"))
_JS_UNCHECKED_EXTS = _JS_EXTS - _JS_CHECK_EXTS
_WIN32_BATCH_MAX_CHARS = 24000
_FI_H3_ERRORS = (OSError, subprocess.SubprocessError, ValueError, TypeError, RuntimeError)
_CLI_TOOL_OPT_KEYS = frozenset(("batch_targets", "allowed_rel_filter"))


def _default_run_sub(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        shell=False,
    )  # noqa: S603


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
        collected.extend(
            Path(dp) / fn for fn in sorted(fns) if Path(fn).suffix.lower() in _JS_CHECK_EXTS
        )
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


def _batch_target_args(
    base_len: int, targets: Sequence[str], max_chars: int = _WIN32_BATCH_MAX_CHARS
) -> List[List[str]]:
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
    return (
        "FAIL"
        if "FAIL" in statuses
        else (
            "UNVERIFIED"
            if (not statuses or "UNVERIFIED" in statuses or "TOOL_MISSING" in statuses)
            else "PASS"
        )
    )


def _record_tool_diag(diagnostics: Optional[Dict[str, str]], tool: str, message: str) -> None:
    if diagnostics is not None and message:
        diagnostics[tool] = message[:300]


def _run_node_check_fallback(
    root: Path,
    files: Optional[Sequence[str]],
    *,
    run_sub_fn: Any,
    which_fn: Any,
    timeout_sec: float,
    diagnostics: Dict[str, str],
) -> Tuple[str, List[Dict[str, Any]]]:
    js_files = filter_node_check_js_files(root, _collect_js_check_files(root, files), _norm_rel)
    if not js_files:
        return "SKIPPED", []
    env = build_sanitized_env(os.environ)
    try:
        exe = (
            which_fn("node") if which_fn is not None else shutil.which("node", path=env.get("PATH"))
        )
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
        err_txt = (
            _to_text(getattr(proc, "stderr", "")) or _to_text(getattr(proc, "stdout", ""))
        ).strip()
        m_ln = _NODE_LINE_RE.search(err_txt)
        ln = int(m_ln.group(1)) if m_ln else 1
        findings.append(
            _mk(
                "node_check",
                "NODE-SYNTAX",
                _norm_rel(str(jf), root),
                ln,
                "HIGH",
                err_txt[:240] or "node --check failed",
                root,
            )
        )
        sts.append("FAIL")
    return _combine_statuses(sts), findings


def _has_node_for_fallback(
    which_fn: Any, statuses: Dict[str, str], diagnostics: Dict[str, str]
) -> bool:
    try:
        return bool(which_fn("node") if which_fn is not None else shutil.which("node"))
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "node_check", f"{type(exc).__name__}: {exc}")
        statuses["node_check"] = "UNVERIFIED"
        return False


def _maybe_run_js_fallback(
    root: Path,
    files: Optional[Sequence[str]],
    statuses: Dict[str, str],
    policy_pack: Optional[Mapping[str, Any]],
    *,
    run_sub_fn: Any,
    which_fn: Any,
    timeout_sec: float,
    diagnostics: Dict[str, str],
) -> List[Dict[str, Any]]:
    pref = str((policy_pack or {}).get("js_linter") or "").strip().lower()
    if pref != "node_check":
        if statuses.get("eslint") != "TOOL_MISSING":
            return []
        if not _has_node_for_fallback(which_fn, statuses, diagnostics):
            return []
    nc_st, nc_f = _run_node_check_fallback(
        root,
        files,
        run_sub_fn=run_sub_fn,
        which_fn=which_fn,
        timeout_sec=timeout_sec,
        diagnostics=diagnostics,
    )
    statuses["node_check"] = nc_st
    if (
        statuses.get("eslint") in ("TOOL_MISSING", "SKIPPED")
        and nc_st != "SKIPPED"
        and not _has_unchecked_js_files(root, files)
    ):
        statuses["eslint"] = "SKIPPED"
    return nc_f


def _resolve_cli_exe(
    tool: str, env: Dict[str, str], which_fn: Any, diagnostics: Optional[Dict[str, str]]
) -> Tuple[Optional[str], Optional[str]]:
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
    tool: str,
    full_cmd: List[str],
    root: Path,
    runner: Any,
    env: Dict[str, str],
    timeout_sec: float,
    allowed_rel_filter: Optional[set[str]],
    diagnostics: Optional[Dict[str, str]],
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
        _record_tool_diag(
            diagnostics, tool, stderr_txt or f"rc={rc}: unverified_or_malformed_output"
        )
    return st, items


def _run_cli_tool(
    tool: str,
    cmd: List[str],
    root: Path,
    *,
    run_sub_fn: Any = None,
    which_fn: Any = None,
    timeout_sec: float = 45.0,
    diagnostics: Optional[Dict[str, str]] = None,
    **scope_opts: Any,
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
    target_batches = (
        _batch_target_args(sum(len(x) + 3 for x in [exe, *cmd[1:]]), batch_targets)
        if batch_targets is not None
        else [[]]
    )
    all_items: List[Dict[str, Any]] = []
    batch_statuses: List[str] = []
    for chunk in target_batches:
        st, items = _exec_cli_chunk(
            tool,
            [exe, *cmd[1:], *chunk],
            root,
            runner,
            sanitized_env,
            timeout_sec,
            allowed_rel_filter,
            diagnostics,
        )
        batch_statuses.append(st)
        all_items.extend(items)
    return _combine_statuses(batch_statuses), all_items


def _normalize_opengrep_findings(
    og: Mapping[str, Any], root: Path
) -> Tuple[List[Dict[str, Any]], bool]:
    raw_items = og.get("findings")
    if raw_items is None:
        return [], False
    if not isinstance(raw_items, list) or any(not isinstance(it, Mapping) for it in raw_items):
        return [], True
    return [
        _mk(
            "opengrep",
            it.get("rule_id") or "",
            it.get("file") or "",
            it.get("line", 0),
            it.get("severity") or "MEDIUM",
            it.get("message") or "",
            root,
        )
        for it in raw_items
    ], False


def _run_opengrep(
    root: Path,
    files: Optional[Sequence[str]],
    run_sub_fn: Any,
    which_fn: Any,
    timeout_sec: float,
    diagnostics: Optional[Dict[str, str]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        from _internal.ast_guard_validator.appsec_engine import run_opengrep_scan
    except ImportError as exc:
        _record_tool_diag(diagnostics, "opengrep", f"ImportError: {exc}")
        return "UNVERIFIED", []
    try:
        scoped = _confined_files(root, files) if files is not None else None
        og = run_opengrep_scan(
            root, files=scoped, run_sub_fn=run_sub_fn, which_fn=which_fn, timeout_sec=timeout_sec
        )
        if not isinstance(og, Mapping):
            _record_tool_diag(diagnostics, "opengrep", "invalid_opengrep_payload")
            return "UNVERIFIED", []
        items, malformed = _normalize_opengrep_findings(og, root)
        if malformed:
            _record_tool_diag(diagnostics, "opengrep", "malformed_opengrep_findings")
            return "UNVERIFIED", []
        st = str(og.get("status") or "UNVERIFIED")
        if st in ("UNVERIFIED", "TOOL_MISSING"):
            _record_tool_diag(
                diagnostics, "opengrep", str(og.get("reason") or og.get("error") or st)
            )
        return st, items
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "opengrep", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []


def _run_npm_audit_check(
    ae: Any,
    root: Path,
    run_sub_fn: Any,
    which_fn: Any,
    timeout_sec: float,
    diagnostics: Optional[Dict[str, str]] = None,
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
            _record_tool_diag(
                diagnostics, "npm_audit", str(na.get("reason") or na.get("error") or st)
            )
        findings = (
            [
                _mk(
                    "npm_audit",
                    "NPM-AUDIT-VULN",
                    "package.json",
                    1,
                    "HIGH",
                    f"{hc} high/critical vulnerabilities",
                    root,
                )
            ]
            if hc > 0
            else []
        )
        return st, findings
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "npm_audit", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []


def _is_malformed_appsec_findings(raw_st_f: Any) -> bool:
    return not isinstance(raw_st_f, list) or any(not isinstance(it, Mapping) for it in raw_st_f)


def _normalize_appsec_findings(
    raw_st_f: Any,
    root: Path,
    scoped: Optional[List[Path]],
) -> Tuple[List[Dict[str, Any]], bool]:
    if _is_malformed_appsec_findings(raw_st_f):
        return [], True
    st_f = [
        _mk(
            "appsec_static",
            it.get("rule_id") or "",
            it.get("file_path") or "",
            it.get("line", 0),
            it.get("severity") or "MEDIUM",
            it.get("message") or "",
            root,
        )
        for it in raw_st_f
    ]
    if scoped is None:
        return st_f, False
    allowed = {_norm_rel(str(p), root).lower() for p in scoped}
    return [it for it in st_f if it["file"].lower() in allowed], False


def _resolve_appsec_static_status(
    st_res: Mapping[str, Any],
    st_f: List[Dict[str, Any]],
    raw_st_f: Any,
    has_files_scope: bool,
    diagnostics: Optional[Dict[str, str]],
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
    ae: Any,
    root: Path,
    files: Optional[Sequence[str]],
    diagnostics: Optional[Dict[str, str]],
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
    root: Path,
    files: Optional[Sequence[str]],
    *,
    run_sub_fn: Any,
    which_fn: Any,
    timeout_sec: float,
    diagnostics: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    try:
        from _internal.ast_guard_validator import appsec_engine as ae
    except ImportError as exc:
        for tool_name in ("opengrep", "appsec_static", "npm_audit"):
            _record_tool_diag(diagnostics, tool_name, f"ImportError: {exc}")
        return {
            "opengrep": "UNVERIFIED",
            "appsec_static": "UNVERIFIED",
            "npm_audit": "UNVERIFIED",
        }, []
    try:
        og_st, og_f = _run_opengrep(
            root, files, run_sub_fn, which_fn, timeout_sec, diagnostics=diagnostics
        )
        appsec_st, st_f = _run_appsec_static_check(ae, root, files, diagnostics)
        na_st, na_f = _run_npm_audit_check(
            ae, root, run_sub_fn, which_fn, timeout_sec, diagnostics=diagnostics
        )
        return {"opengrep": og_st, "appsec_static": appsec_st, "npm_audit": na_st}, [
            *og_f,
            *st_f,
            *na_f,
        ]
    except _FI_H3_ERRORS as exc:
        for tool_name in ("opengrep", "appsec_static", "npm_audit"):
            _record_tool_diag(diagnostics, tool_name, f"{type(exc).__name__}: {exc}")
        return {
            "opengrep": "UNVERIFIED",
            "appsec_static": "UNVERIFIED",
            "npm_audit": "UNVERIFIED",
        }, []


__all__ = (
    "_CLI_TOOL_OPT_KEYS",
    "_FI_H3_ERRORS",
    "_JS_CHECK_EXTS",
    "_JS_EXTS",
    "_JS_UNCHECKED_EXTS",
    "_LOCKFILES",
    "_NODE_LINE_RE",
    "_SKIP_DIRS",
    "_WIN32_BATCH_MAX_CHARS",
    "_batch_target_args",
    "_collect_js_check_files",
    "_collect_py_files",
    "_combine_statuses",
    "_confined_files",
    "_default_run_sub",
    "_exec_cli_chunk",
    "_has_js_files",
    "_has_node_for_fallback",
    "_has_unchecked_js_files",
    "_is_malformed_appsec_findings",
    "_maybe_run_js_fallback",
    "_normalize_appsec_findings",
    "_normalize_opengrep_findings",
    "_record_tool_diag",
    "_resolve_appsec_static_status",
    "_resolve_cli_exe",
    "_run_appsec_static_check",
    "_run_cli_tool",
    "_run_node_check_fallback",
    "_run_npm_audit_check",
    "_run_opengrep",
    "_run_opengrep_and_appsec",
)
