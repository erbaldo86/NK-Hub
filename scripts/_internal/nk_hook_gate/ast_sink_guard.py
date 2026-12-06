# -*- coding: utf-8 -*-
"""Helper pure-stdlib (-S) per espansione env Temp e sink AST pericolosi (compile/FileHandler/ctypes/runpy/net)."""

from __future__ import annotations

import ast
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

from _internal.nk_hook_gate.ast_alias_guard import _expr_references_alias, _lower_set
from _internal.nk_hook_gate.ast_sink_helpers import (  # noqa: F401
    _ARCHIVE_READONLY_TAR_PREFIX,
    _CTYPES_EXEC_FUNCS,
    _DANGEROUS_BUILTINS,
    _IMPORTLIB_EXEC_FUNCS,
    _IMPORT_FROM_SPECIAL_SUBMODS,
    _LOGGING_HANDLER_CLSS,
    _MOD_IMPORT_KEYS,
    _NET_EXEC_FUNCS,
    _RUNPY_EXEC_FUNCS,
    _SUBPROCESS_EXEC_FUNCS,
    _call_literal_str,
    _expr_binds_fn,
    _extract_arg_or_kw,
    _extract_mode_kw_or_pos,
    _is_tar_readonly_mode,
    _record_single_import_from_alias,
    _record_sink_import,
    _record_sink_import_from,
    _resolve_archive_ctor_call,
    build_with_symtab,
    collect_sink_aliases,
    is_archive_ctor_call,
)

_TEMP_ENV_RE = re.compile(
    r"%(TEMP|TMP|LOCALAPPDATA)%|\$\{env:(TEMP|TMP|LOCALAPPDATA)\}|\$env:(TEMP|TMP|LOCALAPPDATA)\b",
    re.IGNORECASE,
)


def expand_temp_env_vars(raw_path: str) -> str:
    """Espande %TEMP%, %TMP%, $env:TEMP, $env:TMP e %LOCALAPPDATA% prima di risolvere il path."""
    if not raw_path or ("%" not in raw_path and "$env:" not in raw_path.lower() and "${env:" not in raw_path.lower()):
        return raw_path
    temp_val = os.environ.get("TEMP", "").strip() or tempfile.gettempdir()
    tmp_val = os.environ.get("TMP", "").strip() or temp_val
    local_val = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_val and temp_val.replace("\\", "/").rstrip("/").lower().endswith("/appdata/local/temp"):
        local_val = str(Path(temp_val).parent.parent)
    mapping = {"temp": temp_val, "tmp": tmp_val, "localappdata": local_val}

    def _repl(match: re.Match[str]) -> str:
        key = (match.group(1) or match.group(2) or match.group(3) or "").lower()
        val = mapping.get(key, "")
        return val if val else match.group(0)

    return _TEMP_ENV_RE.sub(_repl, raw_path)


def _deny_sink(reason: str) -> Dict[str, Any]:
    """Costruisce il payload canonico di blocco per sink Python AST pericolosi."""
    return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": reason}


def _check_archive_sink_call(
    node: ast.Call,
    func_low: str,
    attr_nm: str,
    symtab: Dict[str, List[ast.AST]],
    ctx: Dict[str, Set[str]],
    classify_target_fn: Callable[[ast.AST], Optional[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Valida ZipFile/tarfile write/extract contro path protetti e target non-staged."""
    ctor = _resolve_archive_ctor_call(node, symtab, ctx)
    if ctor is not None:
        kind, call_n = ctor
        mode = _extract_mode_kw_or_pos(call_n, 1, "r")
        is_ro = (mode.strip().lower() == "r") if kind == "zip" else _is_tar_readonly_mode(mode)
        if not is_ro:
            tgt = _extract_arg_or_kw(call_n, 0, ("file", "name"))
            if tgt is None:
                return _deny_sink(f"Python AST guard: {kind} write without resolvable path is forbidden.")
            return classify_target_fn(tgt)
        return None

    if attr_nm and func_low == "extractall":
        dest = _extract_arg_or_kw(node, 0, ("path",)) or ast.Constant(value=".")
        return classify_target_fn(dest)

    if attr_nm and func_low in ("extract", "write", "writestr", "add") and isinstance(node.func, ast.Attribute):
        recv_ctor = _resolve_archive_ctor_call(node.func.value, symtab, ctx)
        if recv_ctor is not None:
            if func_low == "extract":
                dest = _extract_arg_or_kw(node, 1, ("path",)) or ast.Constant(value=".")
                return classify_target_fn(dest)
            arch_tgt = _extract_arg_or_kw(recv_ctor[1], 0, ("file", "name"))
            if arch_tgt is not None:
                return classify_target_fn(arch_tgt)
    return None


def _check_reflective_getattr_sink(node: ast.Call, func_low: str) -> Optional[Dict[str, Any]]:
    if func_low == "getattr" and len(node.args) >= 2:
        attr_lit = (_call_literal_str(node.args[1]) or "").lower()
        blocked_attrs = (
            _DANGEROUS_BUILTINS | {"popen", "startfile"} | _SUBPROCESS_EXEC_FUNCS
            | _IMPORTLIB_EXEC_FUNCS | _LOGGING_HANDLER_CLSS | _RUNPY_EXEC_FUNCS
            | {"urlopen", "urlretrieve", "windll", "cdll"}
        )
        if attr_lit in blocked_attrs:
            return _deny_sink(f"Python AST guard: reflective sink getattr(..., {attr_lit!r}) is forbidden.")
    return None


def _check_extended_exec_sinks(
    node: ast.Call, base_nm: str, attr_nm: str, symtab: Dict[str, List[ast.AST]], os_set: Set[str], ctx: Dict[str, Set[str]],
) -> Optional[Dict[str, Any]]:
    label = attr_nm or base_nm
    if _expr_binds_fn(node.func, symtab, ctx["implib_fns"], ctx["implib_mods"], _IMPORTLIB_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: importlib.{label}() dynamic import is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["os_startfile"], os_set, {"startfile"}):
        return _deny_sink("Python AST guard: os.startfile() execution is forbidden.")
    if _expr_references_alias(node.func, symtab, ctx["ctypes_mods"] | ctx["ctypes_fns"], set()):
        return _deny_sink(f"Python AST guard: ctypes FFI sink {label}() is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["runpy_fns"], ctx["runpy_mods"], _RUNPY_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: runpy.{label}() execution is forbidden.")
    explicit_net = ctx["net_mods"] - {"urllib", "http", "socket"}
    if _expr_binds_fn(node.func, symtab, ctx["net_fns"], ctx["net_mods"], _NET_EXEC_FUNCS) or (
        explicit_net and _expr_references_alias(node.func, symtab, explicit_net, set())
    ):
        return _deny_sink(f"Python AST guard: network sink {label}() is forbidden.")
    return None


def check_dangerous_sink_call(
    node: ast.Call,
    base_nm: str,
    attr_nm: str,
    symtab: Dict[str, List[ast.AST]],
    os_aliases: Sequence[str],
    ctx: Dict[str, Set[str]],
    classify_target_fn: Callable[[ast.AST], Optional[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Rileva sink pericolosi (eval/exec/compile, subprocess.*, os.popen/startfile, importlib, ctypes, runpy, net, FileHandler, ZipFile/tarfile)."""
    func_low = (attr_nm or base_nm).lower()
    os_set = _lower_set(os_aliases, ("os", "nt", "posix"))
    if _expr_binds_fn(node.func, symtab, ctx["dyn_exec"], ctx["builtins"], _DANGEROUS_BUILTINS):
        return _deny_sink(f"Python AST guard: dynamic execution sink {attr_nm or base_nm}() is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["os_popen"], os_set, {"popen"}):
        return _deny_sink("Python AST guard: os.popen() shell execution is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["sub_fns"], ctx["sub_mods"], _SUBPROCESS_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: subprocess.{attr_nm or base_nm}() execution is forbidden.")
    if ext_den := _check_extended_exec_sinks(node, base_nm, attr_nm, symtab, os_set, ctx):
        return ext_den
    if _expr_binds_fn(node.func, symtab, ctx["log_clss"], ctx["log_mods"], _LOGGING_HANDLER_CLSS):
        tgt = _extract_arg_or_kw(node, 0, ("filename",))
        return classify_target_fn(tgt) if tgt is not None else _deny_sink("Python AST guard: FileHandler without resolvable filename is forbidden.")
    return _check_reflective_getattr_sink(node, func_low) or _check_archive_sink_call(node, func_low, attr_nm, symtab, ctx, classify_target_fn)
