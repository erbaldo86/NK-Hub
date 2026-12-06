# -*- coding: utf-8 -*-
"""Helper pure-stdlib (-S) di alias AST e risoluzione chiamate archivio per ast_sink_guard."""

from __future__ import annotations

import ast
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import _expr_references_alias

_SUBPROCESS_EXEC_FUNCS = frozenset(
    ("run", "popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput")
)
_DANGEROUS_BUILTINS = frozenset(("eval", "exec", "__import__", "compile"))
_IMPORTLIB_EXEC_FUNCS = frozenset(
    (
        "import_module", "reload", "spec_from_file_location", "module_from_spec",
        "sourcefileloader", "sourcelessfileloader", "extensionfileloader", "pathfinder",
    )
)
_LOGGING_HANDLER_CLSS = frozenset(
    ("filehandler", "rotatingfilehandler", "timedrotatingfilehandler", "watchedfilehandler")
)
_CTYPES_EXEC_FUNCS = frozenset((
    "cdll", "windll", "oledll", "pydll", "cast", "memmove", "memset",
    "string_at", "wstring_at", "create_string_buffer", "cfunctype", "winfunctype",
))
_RUNPY_EXEC_FUNCS = frozenset(("run_path", "run_module"))
_NET_EXEC_FUNCS = frozenset((
    "urlopen", "urlretrieve", "request", "build_opener", "install_opener",
    "httpconnection", "httpsconnection", "httpserver", "threadinghttpserver",
    "simplehttprequesthandler", "basehttprequesthandler",
    "socket", "create_connection", "create_server", "getaddrinfo", "gethostbyname",
))
_ARCHIVE_READONLY_TAR_PREFIX = "r:"
_MOD_IMPORT_KEYS = {
    "builtins": "builtins",
    "subprocess": "sub_mods",
    "zipfile": "zip_mods",
    "tarfile": "tar_mods",
    "importlib": "implib_mods",
    "importlib.util": "implib_mods",
    "importlib.machinery": "implib_mods",
    "logging": "log_mods",
    "logging.handlers": "log_mods",
    "ctypes": "ctypes_mods",
    "ctypes.wintypes": "ctypes_mods",
    "ctypes.util": "ctypes_mods",
    "runpy": "runpy_mods",
    "urllib": "net_mods",
    "urllib.request": "net_mods",
    "urllib.error": "net_mods",
    "http": "net_mods",
    "http.client": "net_mods",
    "http.server": "net_mods",
    "socket": "net_mods",
}
_IMPORT_FROM_SPECIAL_SUBMODS = {
    ("os", "popen"): "os_popen",
    ("nt", "popen"): "os_popen",
    ("posix", "popen"): "os_popen",
    ("os", "startfile"): "os_startfile",
    ("nt", "startfile"): "os_startfile",
    ("posix", "startfile"): "os_startfile",
    ("importlib", "util"): "implib_mods",
    ("importlib", "machinery"): "implib_mods",
    ("logging", "handlers"): "log_mods",
    ("urllib", "request"): "net_mods",
    ("http", "client"): "net_mods",
    ("http", "server"): "net_mods",
}


def _record_sink_import(node: ast.Import, ctx: Dict[str, Set[str]]) -> None:
    for a in node.names:
        ctx_key = _MOD_IMPORT_KEYS.get(a.name.lower())
        if ctx_key is not None:
            ctx[ctx_key].add((a.asname or a.name.split(".")[0]).lower())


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
        ("importlib.machinery", frozenset(("sourcefileloader", "sourcelessfileloader", "extensionfileloader", "pathfinder")), "implib_fns"),
        ("logging", _LOGGING_HANDLER_CLSS, "log_clss"),
        ("logging.handlers", _LOGGING_HANDLER_CLSS, "log_clss"),
        ("ctypes", _CTYPES_EXEC_FUNCS, "ctypes_fns"),
        ("runpy", _RUNPY_EXEC_FUNCS, "runpy_fns"),
        ("urllib.request", frozenset(("urlopen", "urlretrieve", "request", "build_opener", "install_opener")), "net_fns"),
        ("http.client", frozenset(("httpconnection", "httpsconnection")), "net_fns"),
        ("http.server", frozenset(("httpserver", "threadinghttpserver", "simplehttprequesthandler", "basehttprequesthandler")), "net_fns"),
        ("socket", frozenset(("socket", "create_connection", "create_server", "getaddrinfo", "gethostbyname")), "net_fns"),
    )
    for a in node.names:
        _record_single_import_from_alias(mod, a.name.lower(), (a.asname or a.name).lower(), ctx, rules)


def collect_sink_aliases(tree: ast.AST) -> Dict[str, Set[str]]:
    """Indicizza alias AST di builtins, subprocess, os.popen/startfile, importlib, ctypes, runpy, net, FileHandler e archivi."""
    ctx: Dict[str, Set[str]] = {
        "builtins": {"builtins"},
        "dyn_exec": {"eval", "exec", "__import__", "compile"},
        "os_popen": set(),
        "os_startfile": set(),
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
        "ctypes_mods": {"ctypes"},
        "ctypes_fns": set(),
        "runpy_mods": {"runpy"},
        "runpy_fns": set(),
        "net_mods": {"urllib", "http", "socket"},
        "net_fns": set(),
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
