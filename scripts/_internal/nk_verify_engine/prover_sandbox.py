# -*- coding: utf-8 -*-
# [ROLE]: Isolated executable-proof sandbox runner and M5 prover summarizer for NK-Verify v7.
"""Sandbox isolata per la prova eseguibile (M5 executable_proof_rate) di NK-Verify v7.

Modulo: scripts/_internal/nk_verify_engine/prover_sandbox.py
"""

from __future__ import annotations

import ast
import math
import os
import shutil
import site
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import AbstractSet, Any, Dict, Mapping, Optional, Sequence

from _internal.dast_sandbox_runner import _BUILDER_STRIP_PATHS
from _internal.dast_sandbox_runner.sandbox_fs import (
    ShadowSandbox,
    _strip_builder_holdouts_from_sandbox,
)
from _internal.dast_sandbox_runner.win32_job import _run_job_isolated_subprocess
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_verify_engine import build_sanitized_env
from _internal.nk_verify_engine.prover_sandbox_policy import (  # noqa: F401
    _ALLOWED_SAFE_IMPORTS,
    _BLOCKED_SYMBOLS,
    _BLOCKED_WS_NAMES,
    _DEFAULT_TIMEOUT_SEC,
    _HARD_REPRO_ERRS,
    _MAX_OUTPUT_TAIL_CHARS,
    _MAX_TIMEOUT_SEC,
    _MIN_TIMEOUT_SEC,
    _SANDBOX_BOOTSTRAP,
    _SECRET_FILE_EXTS,
    _SECRET_FILE_NAMES,
    _SKIP_COPY_DIRS,
    _SOFT_REPRO_ERRS,
    _STATUS_KEYS,
)


def _is_secret_or_startup_file(fn: str) -> bool:
    fl = fn.lower()
    return (
        fl == ".env"
        or fl.startswith((".env.", "credentials", "secrets.", "terraform.tfstate"))
        or fl in _SECRET_FILE_NAMES
        or Path(fl).suffix in _SECRET_FILE_EXTS
    )


def _ignore_copy_entries(cur_dir: str, names: Sequence[str]) -> set[str]:
    base = Path(cur_dir)
    return {
        n
        for n in names
        if n.lower() in _SKIP_COPY_DIRS
        or _is_secret_or_startup_file(n)
        or is_reparse_entry(base / n)
    }


def _copy_filtered_workspace(root: Path, ws_dir: Path) -> None:
    shutil.copytree(root, ws_dir, symlinks=True, ignore=_ignore_copy_entries, dirs_exist_ok=True)


def _strip_sandbox_secrets(ws_dir: Path) -> bool:
    if not ws_dir.exists():
        return True
    walk_err: list[OSError] = []
    for dp, dns, fns in os.walk(ws_dir, followlinks=False, onerror=walk_err.append):
        for dname in [
            d for d in dns if d.lower() in _SKIP_COPY_DIRS or is_reparse_entry(Path(dp) / d)
        ]:
            dpath = Path(dp) / dname
            try:
                dpath.unlink(missing_ok=True) if (
                    dpath.is_symlink() or is_reparse_entry(dpath)
                ) else shutil.rmtree(dpath)
            except OSError:
                return False
            dns.remove(dname)
        for fp in (
            Path(dp) / fn
            for fn in fns
            if _is_secret_or_startup_file(fn) or is_reparse_entry(Path(dp) / fn)
        ):
            try:
                if not fp.is_symlink() and not is_reparse_entry(fp) and fp.exists():
                    os.chmod(fp, stat.S_IWRITE | stat.S_IREAD)
                fp.unlink(missing_ok=True)
            except OSError:
                return False
            if fp.is_symlink() or is_reparse_entry(fp) or fp.exists():
                return False
    return not walk_err


def _discover_workspace_modules(ws_dir: Path) -> frozenset[str]:
    mods: set[str] = set()
    if not ws_dir.is_dir():
        return frozenset()
    blocked = (
        _BLOCKED_WS_NAMES
        | {s.lower() for s in _BLOCKED_SYMBOLS}
        | getattr(sys, "stdlib_module_names", frozenset())
    )
    for child in ws_dir.iterdir():
        if child.name.lower() in _SKIP_COPY_DIRS:
            continue
        if child.is_file() and child.suffix.lower() == ".py":
            stem = child.stem
            if stem.isidentifier() and stem.lower() not in blocked:
                mods.add(stem)
        elif child.is_dir() and child.name.isidentifier() and child.name.lower() not in blocked:
            if (child / "__init__.py").is_file():
                mods.add(child.name)
    return frozenset(mods)


def _check_import_from(node: ast.ImportFrom, allowed: AbstractSet[str]) -> Optional[str]:
    if node.level > 0:
        return f"blocked relative import (level={node.level})"
    if not node.module:
        return "blocked empty import-from"
    top = node.module.split(".")[0]
    if top not in allowed:
        return f"blocked import: {node.module}"
    bad = next((a.name for a in node.names if a.name == "*" or a.name in _BLOCKED_SYMBOLS), "")
    return f"blocked import name: {bad}" if bad else None


def _check_ast_node(node: ast.AST, allowed: AbstractSet[str]) -> Optional[str]:
    if isinstance(node, ast.Import):
        bad = next(
            (a.name.split(".")[0] for a in node.names if a.name.split(".")[0] not in allowed), ""
        )
        return f"blocked import: {bad}" if bad else None
    if isinstance(node, ast.ImportFrom):
        return _check_import_from(node, allowed)
    if isinstance(node, ast.Name) and node.id in _BLOCKED_SYMBOLS:
        return f"blocked symbol: {node.id}"
    return (
        f"blocked attribute: {node.attr}"
        if isinstance(node, ast.Attribute) and node.attr in _BLOCKED_SYMBOLS
        else None
    )


def _check_repro_ast_safety(
    tree: ast.AST, allowed_modules: Optional[AbstractSet[str]] = None
) -> Optional[str]:
    allowed = (
        _ALLOWED_SAFE_IMPORTS
        if allowed_modules is None
        else (_ALLOWED_SAFE_IMPORTS | allowed_modules)
    )
    return next(
        (msg for node in ast.walk(tree) if (msg := _check_ast_node(node, allowed)) is not None),
        None,
    )


def _decode_stream(raw: Any) -> str:
    return (
        ""
        if raw is None
        else (raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw))
    )


def _tail_text(raw: Any, max_chars: int = _MAX_OUTPUT_TAIL_CHARS) -> str:
    text = _decode_stream(raw)
    return text[-max_chars:] if len(text) > max_chars else text


def _error_result(
    message: str, *, duration_ms: int = 0, returncode: Optional[int] = None
) -> Dict[str, Any]:
    return {
        "status": "PROVER_ERROR",
        "confirmed": False,
        "returncode": returncode,
        "stdout_tail": "",
        "stderr_tail": _tail_text(message),
        "duration_ms": duration_ms,
    }


def _classify_exit_code(rc: int, out_text: str = "") -> tuple[str, bool]:
    if rc == 0:
        return "NOT_REPRODUCED", False
    if rc == 1:
        if any(err in out_text for err in _HARD_REPRO_ERRS):
            return "PROVER_ERROR", False
        has_assert = "AssertionError" in out_text or "NK_REPRO_ASSERT_FAIL" in out_text
        if not has_assert and any(err in out_text for err in _SOFT_REPRO_ERRS):
            return "PROVER_ERROR", False
        if has_assert:
            return "CONFIRMED_EXEC", True
        return "PROVER_ERROR", False
    return "PROVER_ERROR", False


def _build_prover_env(home_dir: Path) -> Dict[str, str]:
    env = build_sanitized_env(strip_profile_dirs=True)
    for k in ("PYTHONHOME", "VIRTUAL_ENV", "NODE_PATH"):
        env.pop(k, None)
    env.update(
        PYTHONPATH="",
        HOME=str(home_dir),
        USERPROFILE=str(home_dir),
        APPDATA=str(home_dir),
        LOCALAPPDATA=str(home_dir),
        TEMP=str(home_dir),
        TMP=str(home_dir),
        PYTHONDONTWRITEBYTECODE="1",
        NK_SANDBOX_READONLY="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        HTTP_PROXY="http://127.0.0.1:0",
        HTTPS_PROXY="http://127.0.0.1:0",
        http_proxy="http://127.0.0.1:0",
        https_proxy="http://127.0.0.1:0",
        ALL_PROXY="http://127.0.0.1:0",
        all_proxy="http://127.0.0.1:0",
        NO_PROXY="",
        no_proxy="",
    )
    return env


def _normalize_timeout(timeout_sec: float) -> float:
    try:
        fv = float(timeout_sec)
    except (TypeError, ValueError):
        return _DEFAULT_TIMEOUT_SEC
    if not math.isfinite(fv) or fv <= 0.0:
        return _DEFAULT_TIMEOUT_SEC
    return max(_MIN_TIMEOUT_SEC, min(_MAX_TIMEOUT_SEC, fv))


def _run_sandbox_cmd(
    sb: Any, cmd: list[str], env: Dict[str, str], eff_timeout: float, run_fn: Any
) -> Any:
    return (
        _run_job_isolated_subprocess(cmd, sb.sandbox_dir, env, eff_timeout)
        if run_fn is None
        else run_fn(
            cmd,
            cwd=str(sb.sandbox_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=eff_timeout,
            check=False,
        )
    )


def _build_boot_cmd(
    boot_file: Path, repro_file: Path, home_dir: Path, ws_dir: Path, usp: Any
) -> list[str]:
    return [
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-u",
        "-X",
        "utf8",
        str(boot_file),
        str(repro_file),
        str(home_dir / "bt"),
        str(ws_dir),
        usp if isinstance(usp, str) and os.path.isdir(usp) else "",
    ]


def execute_repro_test_in_sandbox(
    project_root: Path, test_code: str, *, timeout_sec: float = 15.0, run_fn: Any = None
) -> Dict[str, Any]:
    """
    Runner defense-in-depth in ShadowSandbox (Job Object Win32, -I -S, AST allowlist, hook PEP 578
    pre-import).
    """
    t0 = time.monotonic()
    if not isinstance(test_code, str) or not test_code.strip():
        return _error_result("empty test_code")
    root = Path(project_root).resolve()
    if not root.is_dir():
        return _error_result(f"project_root does not exist: {root}")
    try:
        tree = ast.parse(test_code, filename="repro_test.py")
    except SyntaxError as exc:
        return _error_result(f"SyntaxError: {exc}", duration_ms=int((time.monotonic() - t0) * 1000))
    ws_mods = _discover_workspace_modules(root)
    if (blocked := _check_repro_ast_safety(tree, ws_mods)) is not None:
        return _error_result(
            f"SafetyError: {blocked}", duration_ms=int((time.monotonic() - t0) * 1000)
        )
    eff_timeout = _normalize_timeout(timeout_sec)
    with ShadowSandbox() as sb:
        ws_dir, home_dir = sb.sandbox_dir / "workspace", sb.sandbox_dir / "home"
        try:
            _copy_filtered_workspace(root, ws_dir)
        except (OSError, shutil.Error) as exc:
            return _error_result(
                f"copy failed: {exc}", duration_ms=int((time.monotonic() - t0) * 1000)
            )
        try:
            _strip_builder_holdouts_from_sandbox(ws_dir)
        except OSError as exc:
            return _error_result(
                f"holdout strip failed: {exc}", duration_ms=int((time.monotonic() - t0) * 1000)
            )
        if any(
            (ws_dir / rel).exists() for rel in _BUILDER_STRIP_PATHS
        ) or not _strip_sandbox_secrets(ws_dir):
            return _error_result(
                "holdout/secret strip incomplete", duration_ms=int((time.monotonic() - t0) * 1000)
            )
        home_dir.mkdir(parents=True, exist_ok=True)
        env, usp = _build_prover_env(home_dir), site.getusersitepackages()
        sb.write_file("pytest.ini", "[pytest]\n")
        boot_file = sb.write_file("_nk_prover_boot.py", _SANDBOX_BOOTSTRAP)
        repro_file = sb.write_file("repro_test.py", test_code)
        cmd = _build_boot_cmd(boot_file, repro_file, home_dir, ws_dir, usp)
        try:
            proc = _run_sandbox_cmd(sb, cmd, env, eff_timeout, run_fn)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return _error_result(
                f"{type(exc).__name__}: {exc}", duration_ms=int((time.monotonic() - t0) * 1000)
            )
    raw_rc = getattr(proc, "returncode", None)
    if raw_rc is None:
        return _error_result(
            "subprocess terminated without returncode",
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
    raw_out, raw_err = (
        _decode_stream(getattr(proc, "stdout", "")),
        _decode_stream(getattr(proc, "stderr", "")),
    )
    rc, stdout_tail, stderr_tail = int(raw_rc), _tail_text(raw_out), _tail_text(raw_err)
    status, confirmed = _classify_exit_code(rc, f"{raw_out}\n{raw_err}")
    ev_src = stdout_tail or stderr_tail
    return {
        "status": status,
        "confirmed": confirmed,
        "returncode": rc,
        "stdout_tail": stdout_tail,
        "stderr_tail": stderr_tail,
        "evidence": ev_src[-400:] if confirmed else "",
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def summarize_prover_results(results: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Calcola M5 (`executable_proof_rate`) e il conteggio per stato sui risultati del prover."""
    counts, confirmed = {key: 0 for key in _STATUS_KEYS}, 0
    for item in results:
        status = str(item.get("status", ""))
        if not status and bool(item.get("confirmed")):
            status = "CONFIRMED_EXEC"
        if status in counts:
            counts[status] += 1
        else:
            counts["OTHER"] = counts.get("OTHER", 0) + 1
        if status == "CONFIRMED_EXEC":
            confirmed += 1
    total = len(results)
    return {
        "executable_proof_rate": round(confirmed / total, 4) if total > 0 else None,
        "confirmed": confirmed,
        "total_attempted": total,
        "counts": counts,
    }


__all__ = [
    "execute_repro_test_in_sandbox",
    "summarize_prover_results",
]
