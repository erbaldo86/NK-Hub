# -*- coding: utf-8 -*-
"""Helper pure-stdlib (-S) per espansione env Temp e sink AST pericolosi (compile/FileHandler)."""

from __future__ import annotations

import ast
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import _expr_references_alias, _lower_set

_TEMP_ENV_RE = re.compile(
    r"%(TEMP|TMP|LOCALAPPDATA)%|\$\{env:(TEMP|TMP|LOCALAPPDATA)\}|\$env:(TEMP|TMP|LOCALAPPDATA)\b",
    re.IGNORECASE,
)
_SUBPROCESS_EXEC_FUNCS = frozenset(
    ("run", "popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput")
)
_DANGEROUS_BUILTINS = frozenset(("eval", "exec", "__import__", "compile"))
_IMPORTLIB_EXEC_FUNCS = frozenset(
    ("import_module", "reload", "spec_from_file_location", "module_from_spec")
)
_LOGGING_HANDLER_CLSS = frozenset(
    ("filehandler", "rotatingfilehandler", "timedrotatingfilehandler", "watchedfilehandler")
)
_ARCHIVE_READONLY_TAR_PREFIX = "r:"
_MOD_IMPORT_KEYS = {
    "builtins": "builtins",
    "subprocess": "sub_mods",
    "zipfile": "zip_mods",
    "tarfile": "tar_mods",
    "importlib": "implib_mods",
    "importlib.util": "implib_mods",
    "logging": "log_mods",
    "logging.handlers": "log_mods",
}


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


def _record_sink_import(node: ast.Import, ctx: Dict[str, Set[str]]) -> None:
    for a in node.names:
        ctx_key = _MOD_IMPORT_KEYS.get(a.name.lower())
        if ctx_key is not None:
            ctx[ctx_key].add((a.asname or a.name.split(".")[0]).lower())


_IMPORT_FROM_SPECIAL_SUBMODS = {
    ("os", "popen"): "os_popen",
    ("nt", "popen"): "os_popen",
    ("posix", "popen"): "os_popen",
    ("importlib", "util"): "implib_mods",
    ("logging", "handlers"): "log_mods",
}


def _record_single_import_from_alias(
    mod: str, orig: str, as_nm: str, ctx: Dict[str, Set[str]], rules: Tuple[Tuple[str, FrozenSet[str], str], ...],
) -> None:
    if (special_key := _IMPORT_FROM_SPECIAL_SUBMODS.get((mod, orig))) is not None:
        ctx[special_key].add(as_nm)
        return
    for r_mod, r_origs, r_key in rules:
        if mod == r_mod and orig in r_origs:
            ctx[r_key].add(as_nm)
            return


def _record_sink_import_from(node: ast.ImportFrom, ctx: Dict[str, Set[str]]) -> None:
    mod = (node.module or "").lower()
    rules = (
        ("builtins", _DANGEROUS_BUILTINS, "dyn_exec"),
        ("subprocess", _SUBPROCESS_EXEC_FUNCS, "sub_fns"),
        ("zipfile", frozenset(("zipfile",)), "zip_clss"),
        ("tarfile", frozenset(("open", "tarfile")), "tar_fns"),
        ("importlib", frozenset(("import_module", "reload")), "implib_fns"),
        ("importlib.util", frozenset(("spec_from_file_location", "module_from_spec")), "implib_fns"),
        ("logging", _LOGGING_HANDLER_CLSS, "log_clss"),
        ("logging.handlers", _LOGGING_HANDLER_CLSS, "log_clss"),
    )
    for a in node.names:
        _record_single_import_from_alias(mod, a.name.lower(), (a.asname or a.name).lower(), ctx, rules)


def collect_sink_aliases(tree: ast.AST) -> Dict[str, Set[str]]:
    """Indicizza alias AST di builtins, subprocess, os.popen, importlib, logging FileHandler, zipfile e tarfile."""
    ctx: Dict[str, Set[str]] = {
        "builtins": {"builtins"},
        "dyn_exec": {"eval", "exec", "__import__", "compile"},
        "os_popen": set(),
        "sub_mods": {"subprocess"},
        "sub_fns": set(),
        "implib_mods": {"importlib"},
        "implib_fns": set(),
        "zip_mods": {"zipfile"},
        "zip_clss": set(),
        "tar_mods": {"tarfile"},
        "tar_fns": set(),
        "log_mods": {"logging"},
        "log_clss": set(_LOGGING_HANDLER_CLSS),
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _record_sink_import(node, ctx)
        elif isinstance(node, ast.ImportFrom):
            _record_sink_import_from(node, ctx)
    return ctx


def build_with_symtab(tree: ast.AST, symtab: Dict[str, List[ast.AST]]) -> Dict[str, List[ast.AST]]:
    """Estende symtab includendo i binding `with <expr> as <name>` per tracciare archive handle."""
    merged = {k: list(v) for k, v in symtab.items()}
    for node in ast.walk(tree):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if isinstance(item.optional_vars, ast.Name):
                    merged.setdefault(item.optional_vars.id, []).append(item.context_expr)
    return merged


def _expr_binds_fn(
    expr: ast.AST,
    symtab: Dict[str, List[ast.AST]],
    direct_fns: Set[str],
    mod_aliases: Set[str],
    mod_attrs: Set[str],
    visited: Optional[Set[str]] = None,
) -> bool:
    """Verifica se expr risolve a una funzione diretta o attributo di modulo pericoloso."""
    vis = visited if visited is not None else set()
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in mod_attrs and _expr_references_alias(expr.value, symtab, mod_aliases, vis)
    if isinstance(expr, ast.Name):
        nl = expr.id.lower()
        if nl in direct_fns:
            return True
        if expr.id in vis:
            return False
        nxt = vis | {expr.id}
        return any(_expr_binds_fn(b, symtab, direct_fns, mod_aliases, mod_attrs, nxt) for b in symtab.get(expr.id, ()))
    return False


def _call_literal_str(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _extract_mode_kw_or_pos(node: ast.Call, mode_idx: int, default: str = "r") -> str:
    if any(kw.arg is None for kw in node.keywords):
        return "__dynamic__"
    for kw in node.keywords:
        if kw.arg == "mode":
            lit = _call_literal_str(kw.value)
            return lit if lit is not None else "__dynamic__"
    if len(node.args) > mode_idx:
        lit = _call_literal_str(node.args[mode_idx])
        return lit if lit is not None else "__dynamic__"
    return default


def _extract_arg_or_kw(node: ast.Call, pos_idx: int, kw_names: Tuple[str, ...]) -> Optional[ast.AST]:
    if len(node.args) > pos_idx:
        return node.args[pos_idx]
    for kw in node.keywords:
        if kw.arg in kw_names:
            return kw.value
    return None


def _resolve_archive_ctor_call(
    expr: ast.AST,
    symtab: Dict[str, List[ast.AST]],
    ctx: Dict[str, Set[str]],
    visited: Optional[Set[str]] = None,
) -> Optional[Tuple[str, ast.Call]]:
    """Identifica se expr e o risolve a una chiamata zipfile.ZipFile o tarfile.open/TarFile."""
    vis = visited if visited is not None else set()
    if isinstance(expr, ast.Call):
        if _expr_binds_fn(expr.func, symtab, ctx["zip_clss"], ctx["zip_mods"], {"zipfile"}):
            return "zip", expr
        if _expr_binds_fn(expr.func, symtab, ctx["tar_fns"], ctx["tar_mods"], {"open", "tarfile"}):
            return "tar", expr
        return None
    if isinstance(expr, ast.Name) and expr.id not in vis:
        nxt = vis | {expr.id}
        for b in symtab.get(expr.id, ()):
            hit = _resolve_archive_ctor_call(b, symtab, ctx, nxt)
            if hit is not None:
                return hit
    return None


def is_archive_ctor_call(node: ast.Call, symtab: Dict[str, List[ast.AST]], ctx: Dict[str, Set[str]]) -> bool:
    """True se node chiama zipfile.ZipFile o tarfile.open/TarFile (anche tramite alias)."""
    return _resolve_archive_ctor_call(node, symtab, ctx) is not None


def _is_tar_readonly_mode(mode: str) -> bool:
    m = mode.strip().lower()
    return m == "r" or m.startswith(_ARCHIVE_READONLY_TAR_PREFIX)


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
                return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": f"Python AST guard: {kind} write without resolvable path is forbidden."}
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
        if attr_lit in (_DANGEROUS_BUILTINS | {"popen"} | _SUBPROCESS_EXEC_FUNCS | _IMPORTLIB_EXEC_FUNCS | _LOGGING_HANDLER_CLSS):
            return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": f"Python AST guard: reflective sink getattr(..., {attr_lit!r}) is forbidden."}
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
    """Rileva sink pericolosi (eval/exec/compile, subprocess.*, os.popen, FileHandler, ZipFile/tarfile)."""
    func_low = (attr_nm or base_nm).lower()
    os_set = _lower_set(os_aliases, ("os", "nt", "posix"))
    if _expr_binds_fn(node.func, symtab, ctx["dyn_exec"], ctx["builtins"], _DANGEROUS_BUILTINS):
        return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": f"Python AST guard: dynamic execution sink {attr_nm or base_nm}() is forbidden."}
    if _expr_binds_fn(node.func, symtab, ctx["os_popen"], os_set, {"popen"}):
        return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": "Python AST guard: os.popen() shell execution is forbidden."}
    if _expr_binds_fn(node.func, symtab, ctx["sub_fns"], ctx["sub_mods"], _SUBPROCESS_EXEC_FUNCS):
        return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": f"Python AST guard: subprocess.{attr_nm or base_nm}() execution is forbidden."}
    if _expr_binds_fn(node.func, symtab, ctx["implib_fns"], ctx["implib_mods"], _IMPORTLIB_EXEC_FUNCS):
        return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": f"Python AST guard: importlib.{attr_nm or base_nm}() dynamic import is forbidden."}
    if _expr_binds_fn(node.func, symtab, ctx["log_clss"], ctx["log_mods"], _LOGGING_HANDLER_CLSS):
        tgt = _extract_arg_or_kw(node, 0, ("filename",))
        return classify_target_fn(tgt) if tgt is not None else {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": "Python AST guard: FileHandler without resolvable filename is forbidden."}
    return _check_reflective_getattr_sink(node, func_low) or _check_archive_sink_call(node, func_low, attr_nm, symtab, ctx, classify_target_fn)
