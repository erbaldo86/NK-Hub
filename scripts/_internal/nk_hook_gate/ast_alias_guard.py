# [ROLE]: Facade for AST alias resolution, env secret guards, and dangerous Python sink checks.
"""Modulo pure-stdlib (-S) per alias AST, symtab, env tamper e sink AST pericolosi."""

from __future__ import annotations

import ast
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate import expand_temp_env_vars  # noqa: F401
from _internal.nk_hook_gate.ast_env_secret_guard import (  # noqa: F401
    _CSRF_KEY_LOW,
    _ENV_DUMP_METHODS,
    _ENV_DUMP_WRAPPERS,
    _GOV_ENV_HINT_EXACT,
    _GOV_ENV_HINT_PREFIXES,
    _LS_ADDR_KEY_LOW,
    _check_env_call_secret_or_dump,
    _check_env_node_secret_or_dump,
    _collect_env_fn_aliases,
    _is_dynamic_or_csrf_key,
    _is_environ_expr,
    _is_gov_env_call,
    _is_gov_key_str,
    _node_has_gov_env_hint,
    _node_references_env_key,
    check_csrf_env_read_or_dump,
    check_inline_env_tamper,
)
from _internal.nk_hook_gate.ast_mut_call_resolver import (  # noqa: F401
    _ARCHIVE_READONLY_TAR_PREFIX,
    _ENV_VAR_NAMES,
    _IO_MOD_NAMES,
    _MAX_SYMTAB_HOPS,
    _MAX_SYMTAB_NODES,
    _OPEN_FN_NAMES,
    _OS_DIRECT_MUT_NAMES,
    _PATH_CLS_NAMES,
    _PATH_LIKE_CALL_NAMES,
    _SHUTIL_COPY_DST_FUNCS,
    _SHUTIL_DIRECT_MUT_NAMES,
    _STR_RETURNING_CALLS,
    _STR_RETURNING_PATH_ATTRS,
    MutCallResolveContext,
    MutFnBindSpec,
    OpenFnWalkSpec,
    _call_fn_lower,
    _call_literal_str,
    _check_archive_sink_call,
    _collect_string_hints,
    _deny_sink,
    _enqueue_path_bound,
    _expr_binds_fn,
    _expr_references_alias,
    _extract_arg_or_kw,
    _extract_mode_kw_or_pos,
    _get_call_name,
    _is_direct_mut_call,
    _is_known_str_expr,
    _is_mod_receiver,
    _is_path_like_receiver,
    _is_readonly_mode_str,
    _is_tar_readonly_mode,
    _lower_set,
    _resolve_archive_ctor_call,
    _resolve_shutil_copy_dst_targets,
    _step_alias_node,
    _step_mut_fn_bound,
    _step_open_fn_node,
    _step_path_attr_node,
    _step_path_call_node,
    _step_path_like_node,
    _walk_open_fn_stack,
    _walk_path_like_receiver,
    collect_ast_extra_aliases,
    is_archive_ctor_call,
    is_benign_str_replace_call,
    resolve_call_mutation_targets_ctx,
    symtab_binds_mut_fn,
    symtab_binds_open_fn,
)

_SUBPROCESS_EXEC_FUNCS = frozenset(
    (
        "run",
        "popen",
        "call",
        "check_call",
        "check_output",
        "getoutput",
        "getstatusoutput",
    )
)
_DANGEROUS_BUILTINS = frozenset(("eval", "exec", "__import__", "compile"))
_BLOCKED_DUNDER_ATTRS = frozenset(
    (
        "__subclasses__",
        "__builtins__",
        "__globals__",
        "__mro__",
        "__bases__",
    )
)
_IMPORTLIB_EXEC_FUNCS = frozenset(
    (
        "import_module",
        "reload",
        "spec_from_file_location",
        "module_from_spec",
        "sourcefileloader",
        "sourcelessfileloader",
        "extensionfileloader",
        "pathfinder",
    )
)
_LOGGING_HANDLER_CLSS = frozenset(
    (
        "filehandler",
        "rotatingfilehandler",
        "timedrotatingfilehandler",
        "watchedfilehandler",
    )
)
_CTYPES_EXEC_FUNCS = frozenset(
    (
        "cdll",
        "windll",
        "oledll",
        "pydll",
        "cast",
        "memmove",
        "memset",
        "string_at",
        "wstring_at",
        "create_string_buffer",
        "cfunctype",
        "winfunctype",
    )
)
_RUNPY_EXEC_FUNCS = frozenset(("run_path", "run_module"))
_D11_READER_EXEC_FUNCS = frozenset(
    (
        "getline",
        "getlines",
        "checkcache",
        "updatecache",
        "open",
        "input",
        "fileinput",
        "hook_compressed",
        "get_data",
        "walk_packages",
        "iter_modules",
        "find_loader",
        "mmap",
    )
)
_NET_EXEC_FUNCS = frozenset(
    (
        "urlopen",
        "urlretrieve",
        "request",
        "build_opener",
        "install_opener",
        "httpconnection",
        "httpsconnection",
        "httpserver",
        "threadinghttpserver",
        "simplehttprequesthandler",
        "basehttprequesthandler",
        "socket",
        "create_connection",
        "create_server",
        "getaddrinfo",
        "gethostbyname",
    )
)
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
    "linecache": "d11_mods",
    "tokenize": "d11_tok_mods",
    "fileinput": "d11_mods",
    "pkgutil": "d11_mods",
    "mmap": "d11_mods",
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
_SINK_IMPORT_FROM_RULES: Tuple[Tuple[str, FrozenSet[str], str], ...] = (
    ("builtins", _DANGEROUS_BUILTINS, "dyn_exec"),
    ("subprocess", _SUBPROCESS_EXEC_FUNCS, "sub_fns"),
    ("zipfile", frozenset(("zipfile",)), "zip_clss"),
    ("tarfile", frozenset(("open", "tarfile")), "tar_fns"),
    ("importlib", frozenset(("import_module", "reload")), "implib_fns"),
    ("importlib.util", frozenset(("spec_from_file_location", "module_from_spec")), "implib_fns"),
    (
        "importlib.machinery",
        frozenset(
            (
                "sourcefileloader",
                "sourcelessfileloader",
                "extensionfileloader",
                "pathfinder",
            )
        ),
        "implib_fns",
    ),
    ("logging", _LOGGING_HANDLER_CLSS, "log_clss"),
    ("logging.handlers", _LOGGING_HANDLER_CLSS, "log_clss"),
    ("ctypes", _CTYPES_EXEC_FUNCS, "ctypes_fns"),
    ("runpy", _RUNPY_EXEC_FUNCS, "runpy_fns"),
    ("linecache", frozenset(("getline", "getlines", "checkcache", "updatecache")), "d11_fns"),
    ("tokenize", frozenset(("open",)), "d11_fns"),
    ("fileinput", frozenset(("input", "fileinput", "hook_compressed")), "d11_fns"),
    (
        "pkgutil",
        frozenset(("get_data", "walk_packages", "iter_modules", "find_loader")),
        "d11_fns",
    ),
    ("mmap", frozenset(("mmap",)), "d11_fns"),
    (
        "urllib.request",
        frozenset(("urlopen", "urlretrieve", "request", "build_opener", "install_opener")),
        "net_fns",
    ),
    ("http.client", frozenset(("httpconnection", "httpsconnection")), "net_fns"),
    (
        "http.server",
        frozenset(
            (
                "httpserver",
                "threadinghttpserver",
                "simplehttprequesthandler",
                "basehttprequesthandler",
            )
        ),
        "net_fns",
    ),
    (
        "socket",
        frozenset(("socket", "create_connection", "create_server", "getaddrinfo", "gethostbyname")),
        "net_fns",
    ),
)


def _scan_import_stmt(node: ast.Import, os_al: Set[str], sh_al: Set[str]) -> None:
    for alias in node.names:
        mod = alias.name.lower()
        as_nm = (alias.asname or alias.name.split(".")[0]).lower()
        if mod in ("os", "nt", "posix"):
            os_al.add(as_nm)
        elif mod == "shutil":
            sh_al.add(as_nm)


def _scan_import_from_stmt(node: ast.ImportFrom, os_mut_al: Set[str], path_al: Set[str]) -> None:
    mod = (node.module or "").lower()
    for alias in node.names:
        orig, as_nm = alias.name.lower(), (alias.asname or alias.name).lower()
        is_os_mut = mod in ("os", "nt", "posix") and orig in _OS_DIRECT_MUT_NAMES
        is_sh_mut = mod == "shutil" and orig in _SHUTIL_DIRECT_MUT_NAMES
        if is_os_mut or is_sh_mut:
            os_mut_al.add(as_nm)
        elif mod == "pathlib" and orig in _PATH_CLS_NAMES:
            path_al.add(as_nm)


def collect_ast_import_aliases(tree: ast.AST) -> Tuple[Set[str], Set[str], Set[str], Set[str]]:
    """Raccoglie alias AST di os/nt/posix, shutil, mutazioni dirette os/shutil e classi pathlib."""
    os_al, sh_al, os_mut_al, path_al = (
        {"os", "nt", "posix"},
        {"shutil"},
        set(),
        set(_PATH_CLS_NAMES),
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _scan_import_stmt(node, os_al, sh_al)
        elif isinstance(node, ast.ImportFrom):
            _scan_import_from_stmt(node, os_mut_al, path_al)
    return os_al, sh_al, os_mut_al, path_al


def _scan_sqlite_import_from(node: ast.ImportFrom, sq_conns: Set[str]) -> None:
    if (node.module or "").lower() != "sqlite3":
        return
    for alias in node.names:
        if alias.name.lower() == "connect":
            sq_conns.add((alias.asname or alias.name).lower())


def collect_sqlite_aliases(tree: ast.AST) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """Raccoglie alias AST di sqlite3 e delle funzioni sqlite3.connect."""
    sq_mods, sq_conns = {"sqlite3"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sq_mods.update(
                (a.asname or a.name.split(".")[0]).lower()
                for a in node.names
                if a.name.lower() == "sqlite3"
            )
        elif isinstance(node, ast.ImportFrom):
            _scan_sqlite_import_from(node, sq_conns)
    return frozenset(sq_mods), frozenset(sq_conns)


def resolve_call_mutation_targets_v4(
    node: ast.Call,
    base_nm: str,
    attr_nm: str,
    symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Sequence[str],
    shutil_aliases: Sequence[str],
    os_mut_aliases: Sequence[str],
    path_aliases: Sequence[str],
    os_mut_funcs: Sequence[str],
    shutil_mut_funcs: Sequence[str],
    call_path_args_fn: Any,
    path_method_targets_fn: Any,
) -> Optional[List[ast.AST]]:
    """Risolve alias os/shutil/mutazioni dirette, copy* dst-only e .replace prima dei target Path/IO
    standard.
    """
    ctx = MutCallResolveContext(
        node=node,
        base_nm=base_nm,
        attr_nm=attr_nm,
        symtab=symtab,
        os_aliases=os_aliases,
        shutil_aliases=shutil_aliases,
        os_mut_aliases=os_mut_aliases,
        path_aliases=path_aliases,
        os_mut_funcs=os_mut_funcs,
        shutil_mut_funcs=shutil_mut_funcs,
        call_path_args_fn=call_path_args_fn,
        path_method_targets_fn=path_method_targets_fn,
    )
    return resolve_call_mutation_targets_ctx(ctx)


def _record_sink_import(node: ast.Import, ctx: Dict[str, Set[str]]) -> None:
    for alias in node.names:
        if (ctx_key := _MOD_IMPORT_KEYS.get(alias.name.lower())) is not None:
            ctx[ctx_key].add((alias.asname or alias.name.split(".")[0]).lower())


def _record_single_import_from_alias(
    mod: str,
    orig: str,
    as_nm: str,
    ctx: Dict[str, Set[str]],
    rules: Tuple[Tuple[str, FrozenSet[str], str], ...],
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
    for alias in node.names:
        _record_single_import_from_alias(
            mod,
            alias.name.lower(),
            (alias.asname or alias.name).lower(),
            ctx,
            _SINK_IMPORT_FROM_RULES,
        )


def collect_sink_aliases(tree: ast.AST) -> Dict[str, Set[str]]:
    """
    Indicizza alias AST di builtins, subprocess, os.popen/startfile, importlib, ctypes, runpy, D11
    reader, net e archivi.
    """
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
        "d11_mods": {"linecache", "fileinput", "pkgutil", "mmap"},
        "d11_tok_mods": {"tokenize"},
        "d11_fns": set(),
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


def check_dunder_escape_attr(node: ast.AST) -> Optional[Dict[str, Any]]:
    """Blocca accesso AST ad attributi dunder di escape (__subclasses__, __builtins__, __globals__,
    __mro__, __bases__).
    """
    if isinstance(node, ast.Attribute) and node.attr.lower() in _BLOCKED_DUNDER_ATTRS:
        return _deny_sink(
            f"Python AST guard: reflective dunder attribute {node.attr} is forbidden (D11)."
        )
    return None


def _check_reflective_getattr_sink(node: ast.Call, func_low: str) -> Optional[Dict[str, Any]]:
    if func_low == "getattr" and len(node.args) >= 2:
        raw_attr = _call_literal_str(node.args[1])
        if raw_attr is None:
            return _deny_sink("Python AST guard: dynamic getattr(..., expr) is forbidden (D11).")
        attr_lit = raw_attr.lower()
        blocked_attrs = (
            _DANGEROUS_BUILTINS
            | _BLOCKED_DUNDER_ATTRS
            | {"popen", "startfile"}
            | _SUBPROCESS_EXEC_FUNCS
            | _IMPORTLIB_EXEC_FUNCS
            | _LOGGING_HANDLER_CLSS
            | _RUNPY_EXEC_FUNCS
            | _D11_READER_EXEC_FUNCS
            | {"urlopen", "urlretrieve", "windll", "cdll"}
        )
        if attr_lit in blocked_attrs:
            return _deny_sink(
                f"Python AST guard: reflective sink getattr(..., {attr_lit!r}) is forbidden."
            )
    return None


def _check_d11_and_net_sinks(
    node: ast.Call, label: str, symtab: Dict[str, List[ast.AST]], ctx: Dict[str, Set[str]]
) -> Optional[Dict[str, Any]]:
    if _expr_binds_fn(node.func, symtab, ctx["d11_fns"], ctx["d11_mods"], _D11_READER_EXEC_FUNCS):
        return _deny_sink(
            f"Python AST guard: restricted reader/loader sink {label}() is forbidden (D11)."
        )
    if _expr_binds_fn(node.func, symtab, set(), ctx["d11_tok_mods"], {"open"}):
        return _deny_sink(
            f"Python AST guard: restricted reader/loader sink {label}() is forbidden (D11)."
        )
    explicit_net = ctx["net_mods"] - {"urllib", "http", "socket"}
    if _expr_binds_fn(node.func, symtab, ctx["net_fns"], ctx["net_mods"], _NET_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: network sink {label}() is forbidden.")
    if explicit_net and _expr_references_alias(node.func, symtab, explicit_net, set()):
        return _deny_sink(f"Python AST guard: network sink {label}() is forbidden.")
    return None


def _check_extended_exec_sinks(
    node: ast.Call,
    base_nm: str,
    attr_nm: str,
    symtab: Dict[str, List[ast.AST]],
    os_set: Set[str],
    ctx: Dict[str, Set[str]],
) -> Optional[Dict[str, Any]]:
    label = attr_nm or base_nm
    if _expr_binds_fn(
        node.func, symtab, ctx["implib_fns"], ctx["implib_mods"], _IMPORTLIB_EXEC_FUNCS
    ):
        return _deny_sink(f"Python AST guard: importlib.{label}() dynamic import is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["os_startfile"], os_set, {"startfile"}):
        return _deny_sink("Python AST guard: os.startfile() execution is forbidden.")
    if _expr_references_alias(node.func, symtab, ctx["ctypes_mods"] | ctx["ctypes_fns"], set()):
        return _deny_sink(f"Python AST guard: ctypes FFI sink {label}() is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["runpy_fns"], ctx["runpy_mods"], _RUNPY_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: runpy.{label}() execution is forbidden.")
    return _check_d11_and_net_sinks(node, label, symtab, ctx)


def check_dangerous_sink_call(
    node: ast.Call,
    base_nm: str,
    attr_nm: str,
    symtab: Dict[str, List[ast.AST]],
    os_aliases: Sequence[str],
    ctx: Dict[str, Set[str]],
    classify_target_fn: Callable[[ast.AST], Optional[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """
    Rileva sink pericolosi (eval/exec/compile, subprocess.*, os.popen/startfile, importlib, ctypes,
    runpy, D11 reader, net, FileHandler, ZipFile/tarfile).
    """
    func_low = (attr_nm or base_nm).lower()
    os_set = _lower_set(os_aliases, ("os", "nt", "posix"))
    if _expr_binds_fn(node.func, symtab, ctx["dyn_exec"], ctx["builtins"], _DANGEROUS_BUILTINS):
        return _deny_sink(
            f"Python AST guard: dynamic execution sink {attr_nm or base_nm}() is forbidden."
        )
    if _expr_binds_fn(node.func, symtab, ctx["os_popen"], os_set, {"popen"}):
        return _deny_sink("Python AST guard: os.popen() shell execution is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["sub_fns"], ctx["sub_mods"], _SUBPROCESS_EXEC_FUNCS):
        return _deny_sink(
            f"Python AST guard: subprocess.{attr_nm or base_nm}() execution is forbidden."
        )
    if ext_den := _check_extended_exec_sinks(node, base_nm, attr_nm, symtab, os_set, ctx):
        return ext_den
    if _expr_binds_fn(node.func, symtab, ctx["log_clss"], ctx["log_mods"], _LOGGING_HANDLER_CLSS):
        tgt = _extract_arg_or_kw(node, 0, ("filename",))
        return (
            classify_target_fn(tgt)
            if tgt is not None
            else _deny_sink(
                "Python AST guard: FileHandler without resolvable filename is forbidden."
            )
        )
    return _check_reflective_getattr_sink(node, func_low) or _check_archive_sink_call(
        node, func_low, attr_nm, symtab, ctx, classify_target_fn
    )


__all__ = [
    "MutCallResolveContext",
    "MutFnBindSpec",
    "OpenFnWalkSpec",
    "_MAX_SYMTAB_HOPS",
    "_MAX_SYMTAB_NODES",
    "build_with_symtab",
    "check_csrf_env_read_or_dump",
    "check_dangerous_sink_call",
    "check_dunder_escape_attr",
    "check_inline_env_tamper",
    "collect_ast_extra_aliases",
    "collect_ast_import_aliases",
    "collect_sink_aliases",
    "collect_sqlite_aliases",
    "expand_temp_env_vars",
    "is_archive_ctor_call",
    "is_benign_str_replace_call",
    "resolve_call_mutation_targets_ctx",
    "resolve_call_mutation_targets_v4",
    "symtab_binds_mut_fn",
    "symtab_binds_open_fn",
]
