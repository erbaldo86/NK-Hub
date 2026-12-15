# -*- coding: utf-8 -*-
"""Adapter polyglot non-mutanti (ruff, mypy, tsc, eslint) e guardia FE-MAX-LOC."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.ast_guard_validator.appsec_engine import _resolve_python_tool_bin
from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation
from _internal.nk_common.io import is_reparse_entry

_ADAPTER_SPECS: Dict[str, Tuple[str, ...]] = {
    "ruff": ("check", "--output-format=json"),
    "mypy": ("--no-error-summary", "."),
    "tsc": ("--noEmit",),
    "eslint": ("--format=json", "."),
}
_JS_TOOLS = frozenset(("tsc", "eslint"))
_PY_TOOLS = ("ruff", "mypy")
_SKIP_DIRS = frozenset(("node_modules", ".next", "dist", "build", "__pycache__", ".git", ".venv", ".staging", ".wal"))


def _resolve_fe_dir_opt(project_dir: Path) -> Optional[Path]:
    proj = Path(project_dir)
    try:
        from _internal.dast_sandbox_runner import project_profile as _pp

        fn = getattr(_pp, "resolve_frontend_dir", None)
        if callable(fn):
            fe = fn(proj)
            return Path(fe) if fe is not None else None
    except ImportError:
        pass
    return proj if (proj / "package.json").is_file() else None


def resolve_adapter_binary(tool_name: str, project_dir: Path) -> Optional[str]:
    """Risolve il binario locale non-reparse o di sistema per tool_name."""
    if tool_name not in _ADAPTER_SPECS:
        raise ValueError(f"Adapter polyglot non supportato: {tool_name!r}")
    if tool_name in _JS_TOOLS:
        proj = Path(project_dir)
        fe_dir = _resolve_fe_dir_opt(proj)
        base_dirs = (fe_dir, proj) if (fe_dir is not None and fe_dir != proj) else (proj,)
        names = (f"{tool_name}.cmd", tool_name) if os.name == "nt" else (tool_name,)
        for bdir in base_dirs:
            nm_dir = bdir / "node_modules"
            bin_dir = nm_dir / ".bin"
            if not bin_dir.is_dir() or is_reparse_entry(nm_dir) or is_reparse_entry(bin_dir):
                continue
            nm_res = nm_dir.resolve()
            for nm in names:
                cand = bin_dir / nm
                if not is_reparse_entry(cand):
                    if cand.is_file():
                        return str(cand)
                    continue
                if cand.is_symlink():
                    try:
                        resolved = cand.resolve(strict=True)
                    except (OSError, RuntimeError):
                        continue
                    if resolved.is_file() and resolved.is_relative_to(nm_res):
                        return str(cand)
    return _resolve_python_tool_bin(tool_name)


def _default_run_adapter(cmd: List[str], *, cwd: Path, timeout_sec: float) -> Any:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_sec, shell=False)


def run_polyglot_adapter(
    tool_name: str, project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 30.0,
) -> Dict[str, Any]:
    """Esegue un adapter statico con TOOL_MISSING (passed=None) onesto se il binario manca."""
    proj = Path(project_dir)
    binary = resolve_adapter_binary(tool_name, proj)
    if not binary and run_sub_fn is None:
        return {"status": "TOOL_MISSING", "passed": None, "executed": False, "tool": tool_name, "reason": "binary_missing"}
    cwd = (_resolve_fe_dir_opt(proj) or proj) if tool_name in _JS_TOOLS else proj
    cmd = [binary or tool_name, *_ADAPTER_SPECS[tool_name]]
    try:
        proc = (run_sub_fn or _default_run_adapter)(cmd, cwd=cwd, timeout_sec=max(1.0, float(timeout_sec)))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "UNVERIFIED", "passed": None, "executed": False, "tool": tool_name, "reason": type(exc).__name__}
    rc = int(getattr(proc, "returncode", 1))
    return {
        "tool": tool_name,
        "executed": True,
        "status": "PASS" if rc == 0 else "FAIL",
        "passed": rc == 0,
        "exit_code": rc,
        "stdout": str(getattr(proc, "stdout", "") or "")[:1024],
    }


def _has_python_files(project_dir: Path) -> bool:
    if not project_dir.is_dir() or is_reparse_entry(project_dir):
        return False
    for walk_root, dirs, files in os.walk(project_dir, followlinks=False):
        wp = Path(walk_root)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not is_reparse_entry(wp / d))
        if any(fn.endswith(".py") and not is_reparse_entry(wp / fn) for fn in files):
            return True
    return False


def _has_typescript_project(fe_dir: Path, project_dir: Path) -> bool:
    if (fe_dir / "tsconfig.json").is_file() or (project_dir / "tsconfig.json").is_file():
        return True
    for base in dict.fromkeys((fe_dir, project_dir)):
        if not base.is_dir() or is_reparse_entry(base):
            continue
        for walk_root, dirs, files in os.walk(base, followlinks=False):
            wp = Path(walk_root)
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not is_reparse_entry(wp / d))
            if any(fn.lower().endswith((".ts", ".tsx")) and not is_reparse_entry(wp / fn) for fn in files):
                return True
    return False


def _build_polyglot_suite_result(
    tool_results: Dict[str, Dict[str, Any]], status: str, passed: Optional[bool], unverified: List[str], failed: List[str],
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "executed": any(bool(r.get("executed")) for r in tool_results.values()),
        "status": status,
        "passed": passed,
        "tools": tool_results,
        "unverified_tools": unverified,
        "failed_tools": failed,
    }
    if unverified and any(tool_results[t].get("status") == "TOOL_MISSING" for t in unverified):
        out["reason"] = "TOOL_MISSING"
    return out


def _select_default_polyglot_tools(proj: Path) -> List[str]:
    selected: List[str] = []
    if _has_python_files(proj):
        selected.extend(_PY_TOOLS)
    fe_dir = _resolve_fe_dir_opt(proj)
    if fe_dir is not None and (fe_dir / "package.json").is_file():
        if _has_typescript_project(fe_dir, proj):
            selected.append("tsc")
        selected.append("eslint")
    return selected


def run_polyglot_lint_suite(
    project_dir: Path, *, tools: Optional[Sequence[str]] = None, strict: bool = False,
    run_sub_fn: Any = None, timeout_sec: float = 30.0,
) -> Dict[str, Any]:
    """Esegue ruff/mypy/tsc/eslint sui linguaggi presenti con verdetto onesto a 3 stati."""
    proj = Path(project_dir)
    selected = list(tools) if tools is not None else _select_default_polyglot_tools(proj)
    if not selected:
        return {"executed": False, "status": "UNVERIFIED" if not strict else "FAIL", "passed": None if not strict else False, "reason": "no_applicable_languages", "tools": {}, "unverified_tools": []}
    tool_results = {t: run_polyglot_adapter(t, proj, run_sub_fn=run_sub_fn, timeout_sec=timeout_sec) for t in selected}
    unverified = [t for t, r in tool_results.items() if r.get("passed") is None]
    failed = [t for t, r in tool_results.items() if r.get("passed") is False]
    if failed:
        status, passed = "FAIL", False
    elif unverified:
        status, passed = ("FAIL", False) if strict else ("UNVERIFIED", None)
    else:
        status, passed = "PASS", True
    return _build_polyglot_suite_result(tool_results, status, passed, unverified, failed)


def run_fe_max_loc_check(
    code: str, file_path: str, pre_code: Optional[str] = None, max_loc: int = 600,
) -> Optional[QualityDiffViolation]:
    """Verifica il limite FE-MAX-LOC con ratchet non-crescente rispetto a pre_code."""
    post_loc = len(code.splitlines())
    if post_loc <= max_loc:
        return None
    if pre_code is not None:
        pre_loc = len(pre_code.splitlines())
        if pre_loc > max_loc and post_loc <= pre_loc:
            return None
    return QualityDiffViolation(
        rule_id="FE-MAX-LOC",
        file_path=file_path,
        line_number=1,
        severity="HIGH",
        message=f"Frontend file exceeds FE-MAX-LOC={max_loc} ({post_loc} LOC).",
    )
