# -*- coding: utf-8 -*-
"""Adapter polyglot non-mutanti (ruff, mypy, tsc, eslint) e guardia FE-MAX-LOC."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation
from _internal.nk_common.io import is_reparse_entry

_ADAPTER_SPECS: Dict[str, Tuple[str, ...]] = {
    "ruff": ("check", "--output-format=json"),
    "mypy": ("--no-error-summary", "."),
    "tsc": ("--noEmit",),
    "eslint": ("--format=json", "."),
}
_JS_TOOLS = frozenset(("tsc", "eslint"))


def resolve_adapter_binary(tool_name: str, project_dir: Path) -> Optional[str]:
    """Risolve il binario locale non-reparse o di sistema per tool_name."""
    if tool_name not in _ADAPTER_SPECS:
        raise ValueError(f"Adapter polyglot non supportato: {tool_name!r}")
    if tool_name in _JS_TOOLS:
        bin_dir = Path(project_dir) / "node_modules" / ".bin"
        names = (f"{tool_name}.cmd", tool_name) if os.name == "nt" else (tool_name,)
        for nm in names:
            cand = bin_dir / nm
            if cand.is_file() and not is_reparse_entry(cand):
                return str(cand)
    return shutil.which(tool_name)


def _default_run_adapter(cmd: List[str], *, cwd: Path, timeout_sec: float) -> Any:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_sec, shell=False)


def run_polyglot_adapter(
    tool_name: str, project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 30.0,
) -> Dict[str, Any]:
    """Esegue un adapter statico con SKIPPED_TOOL_MISSING fail-safe se il binario manca."""
    binary = resolve_adapter_binary(tool_name, Path(project_dir))
    if not binary and run_sub_fn is None:
        return {"tool": tool_name, "executed": False, "status": "SKIPPED_TOOL_MISSING", "passed": True, "exit_code": 0}
    cmd = [binary or tool_name, *_ADAPTER_SPECS[tool_name]]
    proc = (run_sub_fn or _default_run_adapter)(cmd, cwd=Path(project_dir), timeout_sec=max(1.0, float(timeout_sec)))
    rc = int(getattr(proc, "returncode", 1))
    return {
        "tool": tool_name,
        "executed": True,
        "status": "PASS" if rc == 0 else "FAIL",
        "passed": rc == 0,
        "exit_code": rc,
        "stdout": str(getattr(proc, "stdout", "") or "")[:1024],
    }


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
