# -*- coding: utf-8 -*-
"""Modulo pure-stdlib (-S) per alias AST, symtab, env tamper e sink AST pericolosi."""

from __future__ import annotations

import ast
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate import expand_temp_env_vars  # noqa: F401

_OS_DIRECT_MUT_NAMES = frozenset((
    "replace", "remove", "unlink", "rename", "mkdir", "makedirs", "rmdir", "system", "open", "symlink", "link",
    "chmod", "truncate", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
))
_SHUTIL_COPY_DST_FUNCS = frozenset(("copy", "copy2", "copyfile", "copytree"))
_SHUTIL_DIRECT_MUT_NAMES = _SHUTIL_COPY_DST_FUNCS | frozenset(("move", "rmtree", "copyfileobj", "unpack_archive"))
_PATH_CLS_NAMES = frozenset(("path", "posixpath", "windowspath", "purepath", "pureposixpath", "purewindowspath"))
_PATH_LIKE_CALL_NAMES = _PATH_CLS_NAMES | frozenset(("resolve_target_path", "joinpath"))
_STR_RETURNING_PATH_ATTRS = frozenset(("name", "stem", "suffix", "drive", "root", "anchor"))
_STR_RETURNING_CALLS = frozenset((
    "str", "repr", "as_posix", "as_uri", "read_text", "format",
    "strip", "lstrip", "rstrip", "lower", "upper", "title", "decode", "splitlines", "split",
))
_IO_MOD_NAMES = frozenset(("io", "_io", "codecs", "builtins"))
_OPEN_FN_NAMES = frozenset(("open", "open_code", "fileio"))
_ENV_VAR_NAMES = frozenset(("environ", "environb"))
_CSRF_KEY_LOW = "antigravity_csrf_token"
_LS_ADDR_KEY_LOW = "antigravity_ls_address"
_ENV_DUMP_METHODS = frozenset(("items", "keys", "values", "copy"))
_ENV_DUMP_WRAPPERS = frozenset((
    "dict", "list", "tuple", "set", "frozenset", "print", "repr", "str",
    "sorted", "iter", "reversed", "enumerate", "vars", "zip", "map", "filter",
))
_GOV_ENV_HINT_EXACT = frozenset(("nk_allow_governance_override", "nk_holdout_dir", "proget_root", "nk_proget_root", "nk_hooks_temp_dir", "antigravity_conversation_id", "nk_conversation_id", "antigravity_csrf_token", "antigravity_ls_address", "localappdata", "temp", "tmp", "pythonpath", "pythonstartup", "pythonpycacheprefix", "nk_journal_v3_hmac_key_path", "nk_parallel_dir", "nk_policy_mode"))
_GOV_ENV_HINT_PREFIXES = ("nk_governance_", "nk_tensor_", "nk_lane_", "nk_commit_train_")

_SUBPROCESS_EXEC_FUNCS = frozenset(("run", "popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"))
_DANGEROUS_BUILTINS = frozenset(("eval", "exec", "__import__", "compile"))
_BLOCKED_DUNDER_ATTRS = frozenset(("__subclasses__", "__builtins__", "__globals__", "__mro__", "__bases__"))
_IMPORTLIB_EXEC_FUNCS = frozenset(("import_module", "reload", "spec_from_file_location", "module_from_spec", "sourcefileloader", "sourcelessfileloader", "extensionfileloader", "pathfinder"))
_LOGGING_HANDLER_CLSS = frozenset(("filehandler", "rotatingfilehandler", "timedrotatingfilehandler", "watchedfilehandler"))
_CTYPES_EXEC_FUNCS = frozenset(("cdll", "windll", "oledll", "pydll", "cast", "memmove", "memset", "string_at", "wstring_at", "create_string_buffer", "cfunctype", "winfunctype"))
_RUNPY_EXEC_FUNCS = frozenset(("run_path", "run_module"))
_D11_READER_EXEC_FUNCS = frozenset(("getline", "getlines", "checkcache", "updatecache", "open", "input", "fileinput", "hook_compressed", "get_data", "walk_packages", "iter_modules", "find_loader", "mmap"))
_NET_EXEC_FUNCS = frozenset(("urlopen", "urlretrieve", "request", "build_opener", "install_opener", "httpconnection", "httpsconnection", "httpserver", "threadinghttpserver", "simplehttprequesthandler", "basehttprequesthandler", "socket", "create_connection", "create_server", "getaddrinfo", "gethostbyname"))
_ARCHIVE_READONLY_TAR_PREFIX = "r:"
_MOD_IMPORT_KEYS = {
    "builtins": "builtins", "subprocess": "sub_mods", "zipfile": "zip_mods", "tarfile": "tar_mods",
    "importlib": "implib_mods", "importlib.util": "implib_mods", "importlib.machinery": "implib_mods",
    "logging": "log_mods", "logging.handlers": "log_mods", "ctypes": "ctypes_mods", "ctypes.wintypes": "ctypes_mods",
    "ctypes.util": "ctypes_mods", "runpy": "runpy_mods", "linecache": "d11_mods", "tokenize": "d11_tok_mods",
    "fileinput": "d11_mods", "pkgutil": "d11_mods", "mmap": "d11_mods", "urllib": "net_mods",
    "urllib.request": "net_mods", "urllib.error": "net_mods", "http": "net_mods", "http.client": "net_mods",
    "http.server": "net_mods", "socket": "net_mods",
}
_IMPORT_FROM_SPECIAL_SUBMODS = {
    ("os", "popen"): "os_popen", ("nt", "popen"): "os_popen", ("posix", "popen"): "os_popen",
    ("os", "startfile"): "os_startfile", ("nt", "startfile"): "os_startfile", ("posix", "startfile"): "os_startfile",
    ("importlib", "util"): "implib_mods", ("importlib", "machinery"): "implib_mods", ("logging", "handlers"): "log_mods",
    ("urllib", "request"): "net_mods", ("http", "client"): "net_mods", ("http", "server"): "net_mods",
}
_SINK_IMPORT_FROM_RULES: Tuple[Tuple[str, FrozenSet[str], str], ...] = (
    ("builtins", _DANGEROUS_BUILTINS, "dyn_exec"), ("subprocess", _SUBPROCESS_EXEC_FUNCS, "sub_fns"),
    ("zipfile", frozenset(("zipfile",)), "zip_clss"), ("tarfile", frozenset(("open", "tarfile")), "tar_fns"),
    ("importlib", frozenset(("import_module", "reload")), "implib_fns"),
    ("importlib.util", frozenset(("spec_from_file_location", "module_from_spec")), "implib_fns"),
    ("importlib.machinery", frozenset(("sourcefileloader", "sourcelessfileloader", "extensionfileloader", "pathfinder")), "implib_fns"),
    ("logging", _LOGGING_HANDLER_CLSS, "log_clss"), ("logging.handlers", _LOGGING_HANDLER_CLSS, "log_clss"),
    ("ctypes", _CTYPES_EXEC_FUNCS, "ctypes_fns"), ("runpy", _RUNPY_EXEC_FUNCS, "runpy_fns"),
    ("linecache", frozenset(("getline", "getlines", "checkcache", "updatecache")), "d11_fns"),
    ("tokenize", frozenset(("open",)), "d11_fns"), ("fileinput", frozenset(("input", "fileinput", "hook_compressed")), "d11_fns"),
    ("pkgutil", frozenset(("get_data", "walk_packages", "iter_modules", "find_loader")), "d11_fns"), ("mmap", frozenset(("mmap",)), "d11_fns"),
    ("urllib.request", frozenset(("urlopen", "urlretrieve", "request", "build_opener", "install_opener")), "net_fns"),
    ("http.client", frozenset(("httpconnection", "httpsconnection")), "net_fns"),
    ("http.server", frozenset(("httpserver", "threadinghttpserver", "simplehttprequesthandler", "basehttprequesthandler")), "net_fns"),
    ("socket", frozenset(("socket", "create_connection", "create_server", "getaddrinfo", "gethostbyname")), "net_fns"),
)


def _lower_set(seq: Sequence[str] | Set[str] | FrozenSet[str], extra: Sequence[str] = ()) -> Set[str]:
    return {x.lower() for x in extra} | {x.lower() for x in seq}


def _get_call_name(node: ast.Call) -> Tuple[str, str]:
    """Estrae (oggetto_base, funzione_o_metodo) con attr_nm vuoto su chiamate dirette Name()."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id, ""
    if isinstance(func, ast.Attribute):
        attr, val = func.attr, func.value
        return (val.id, attr) if isinstance(val, ast.Name) else ((val.attr, attr) if isinstance(val, ast.Attribute) else ("__expr__", attr))
    return "", ""


def _is_readonly_mode_str(mode: str) -> bool:
    """True solo per modalita di apertura esclusivamente read-only (r/b/t/u)."""
    m = mode.strip().lower()
    return bool(m) and ("r" in m) and set(m).issubset({"r", "b", "t", "u"})


def _collect_string_hints(node: ast.AST) -> List[str]:
    """Raccoglie stringhe e identificatori contenuti in un sottoalbero AST."""
    return [sub.value if isinstance(sub, ast.Constant) else (sub.id if isinstance(sub, ast.Name) else sub.attr) for sub in ast.walk(node) if (isinstance(sub, ast.Constant) and isinstance(sub.value, str)) or isinstance(sub, (ast.Name, ast.Attribute))]


def _scan_import_stmt(node: ast.Import, os_al: Set[str], sh_al: Set[str]) -> None:
    for a in node.names:
        mod, as_nm = a.name.lower(), (a.asname or a.name.split(".")[0]).lower()
        if mod in ("os", "nt", "posix"):
            os_al.add(as_nm)
        elif mod == "shutil":
            sh_al.add(as_nm)


def _scan_import_from_stmt(node: ast.ImportFrom, os_mut_al: Set[str], path_al: Set[str]) -> None:
    mod = (node.module or "").lower()
    for a in node.names:
        orig, as_nm = a.name.lower(), (a.asname or a.name).lower()
        if (mod in ("os", "nt", "posix") and orig in _OS_DIRECT_MUT_NAMES) or (mod == "shutil" and orig in _SHUTIL_DIRECT_MUT_NAMES):
            os_mut_al.add(as_nm)
        elif mod == "pathlib" and orig in _PATH_CLS_NAMES:
            path_al.add(as_nm)


def collect_ast_import_aliases(tree: ast.AST) -> Tuple[Set[str], Set[str], Set[str], Set[str]]:
    """Raccoglie alias AST di os/nt/posix, shutil, mutazioni dirette os/shutil e classi pathlib."""
    os_al, sh_al, os_mut_al, path_al = {"os", "nt", "posix"}, {"shutil"}, set(), set(_PATH_CLS_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _scan_import_stmt(node, os_al, sh_al)
        elif isinstance(node, ast.ImportFrom):
            _scan_import_from_stmt(node, os_mut_al, path_al)
    return os_al, sh_al, os_mut_al, path_al


def collect_ast_extra_aliases(tree: ast.AST) -> Tuple[FrozenSet[str], FrozenSet[str], FrozenSet[str]]:
    """Raccoglie (io_al, open_al, env_al) per io/_io/codecs/builtins, open/FileIO ed environ."""
    io_al, open_al, env_al = set(_IO_MOD_NAMES), set(_OPEN_FN_NAMES), set(_ENV_VAR_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            io_al.update((a.asname or a.name.split(".")[0]).lower() for a in node.names if a.name.lower() in _IO_MOD_NAMES)
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").lower()
            for a in node.names:
                orig, as_nm = a.name.lower(), (a.asname or a.name).lower()
                if mod in _IO_MOD_NAMES and orig in _OPEN_FN_NAMES:
                    open_al.add(as_nm)
                elif mod in ("os", "nt", "posix") and orig in _ENV_VAR_NAMES:
                    env_al.add(as_nm)
    return frozenset(io_al), frozenset(open_al), frozenset(env_al)


def collect_sqlite_aliases(tree: ast.AST) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """Raccoglie alias AST di sqlite3 e delle funzioni sqlite3.connect."""
    sq_mods, sq_conns = {"sqlite3"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sq_mods.update((a.asname or a.name.split(".")[0]).lower() for a in node.names if a.name.lower() == "sqlite3")
        elif isinstance(node, ast.ImportFrom) and (node.module or "").lower() == "sqlite3":
            for a in node.names:
                if a.name.lower() == "connect":
                    sq_conns.add((a.asname or a.name).lower())
    return frozenset(sq_mods), frozenset(sq_conns)


def _call_fn_lower(call_node: ast.Call) -> str:
    fn = call_node.func
    return (fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")).lower()


def _is_known_str_expr(expr: ast.AST) -> bool:
    if isinstance(expr, ast.Attribute) and expr.attr.lower() in _STR_RETURNING_PATH_ATTRS:
        return True
    if isinstance(expr, ast.Call) and _call_fn_lower(expr) in _STR_RETURNING_CALLS:
        return True
    return isinstance(expr, ast.JoinedStr)


def _bound_expr_has_path_like(bound: ast.AST, var_id: str, symtab: Dict[str, List[ast.AST]], path_set: Set[str], nxt_vis: Set[str]) -> bool:
    if _is_known_str_expr(bound):
        return False
    for sub in ast.walk(bound):
        if (isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.Div)) or (isinstance(sub, ast.Call) and _call_fn_lower(sub) in path_set):
            return True
        if isinstance(sub, ast.Name) and sub.id != var_id and _is_path_like_receiver(sub, symtab, path_set, nxt_vis):
            return True
    return False


def _symtab_has_path_like(var_id: str, symtab: Dict[str, List[ast.AST]], path_set: Set[str], visited: Set[str]) -> bool:
    return any(_bound_expr_has_path_like(b, var_id, symtab, path_set, visited | {var_id}) for b in symtab.get(var_id, []))


_MAX_SYMTAB_HOPS = 128
_MAX_SYMTAB_NODES = 256


def _is_path_like_call(expr: ast.Call, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Set[str]) -> bool:
    fn_low = _call_fn_lower(expr)
    if fn_low in _STR_RETURNING_CALLS:
        return False
    if fn_low in path_set or fn_low in ("with_name", "with_suffix", "expanduser"):
        return True
    return isinstance(expr.func, ast.Attribute) and _is_path_like_receiver(expr.func.value, symtab, path_set, visited)


def _enqueue_path_bound(bound: ast.AST, cur_id: str, depth: int, path_set: Set[str], stack: List[Tuple[ast.AST, int]]) -> bool:
    if _is_known_str_expr(bound):
        return False
    for sub in ast.walk(bound):
        if (isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.Div)) or (isinstance(sub, ast.Call) and _call_fn_lower(sub) in path_set):
            return True
        if isinstance(sub, ast.Name) and sub.id != cur_id:
            stack.append((sub, depth + 1))
    return False


def _step_path_attr_node(cur: ast.Attribute, depth: int, path_set: Set[str], stack: List[Tuple[ast.AST, int]]) -> bool:
    if cur.attr.lower() in _STR_RETURNING_PATH_ATTRS:
        return False
    if cur.attr.lower() in path_set:
        return True
    stack.append((cur.value, depth + 1))
    return False


def _step_path_call_node(cur: ast.Call, depth: int, path_set: Set[str], stack: List[Tuple[ast.AST, int]]) -> bool:
    fn_low = _call_fn_lower(cur)
    if fn_low in _STR_RETURNING_CALLS:
        return False
    if fn_low in path_set or fn_low in ("with_name", "with_suffix", "expanduser"):
        return True
    if isinstance(cur.func, ast.Attribute):
        stack.append((cur.func.value, depth + 1))
    return False


def _step_path_like_node(cur: ast.AST, depth: int, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], seen: Set[str], stack: List[Tuple[ast.AST, int]]) -> bool:
    if isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
        return True
    if isinstance(cur, ast.Attribute):
        return _step_path_attr_node(cur, depth, path_set, stack)
    if isinstance(cur, ast.Call):
        return _step_path_call_node(cur, depth, path_set, stack)
    if isinstance(cur, ast.Name):
        if cur.id.lower() in path_set:
            return True
        if symtab and cur.id not in seen:
            seen.add(cur.id)
            return any(_enqueue_path_bound(b, cur.id, depth, path_set, stack) for b in symtab.get(cur.id, ()))
    return False


def _walk_path_like_receiver(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], seen: Set[str]) -> bool:
    stack: List[Tuple[ast.AST, int]] = [(expr, 0)]
    steps = 0
    while stack:
        cur, depth = stack.pop()
        steps += 1
        if steps > _MAX_SYMTAB_NODES or depth > _MAX_SYMTAB_HOPS or _step_path_like_node(cur, depth, symtab, path_set, seen, stack):
            return True
    return False


def _is_path_like_receiver(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Set[str]) -> bool:
    """True se expr o una sua definizione in symtab coinvolge classe/istanza Path o Div (iterativo)."""
    return _walk_path_like_receiver(expr, symtab, path_set, set(visited))


def _step_alias_node(cur: ast.AST, depth: int, symtab: Optional[Dict[str, List[ast.AST]]], alias_set: Set[str], seen: Set[str], stack: List[Tuple[ast.AST, int]]) -> bool:
    if isinstance(cur, ast.Name):
        if cur.id.lower() in alias_set:
            return True
        if symtab and cur.id not in seen:
            seen.add(cur.id)
            stack.extend((b, depth + 1) for b in symtab.get(cur.id, ()))
    elif isinstance(cur, ast.Attribute):
        if cur.attr.lower() in alias_set:
            return True
        stack.append((cur.value, depth + 1))
    return False


def _expr_references_alias(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], alias_set: Set[str], visited: Set[str]) -> bool:
    """True se expr risolve (anche transitivamente in symtab) a un nome in alias_set (iterativo)."""
    seen, stack, steps = set(visited), [(expr, 0)], 0
    while stack:
        cur, depth = stack.pop()
        steps += 1
        if steps > _MAX_SYMTAB_NODES or depth > _MAX_SYMTAB_HOPS:
            return True
        if _step_alias_node(cur, depth, symtab, alias_set, seen, stack):
            return True
    return False


def _step_mut_fn_bound(b: ast.AST, depth: int, symtab: Dict[str, List[ast.AST]], os_set: Set[str], sh_set: Set[str], os_mut_funcs: Sequence[str], shutil_mut_funcs: Sequence[str], seen: Set[str], stack: List[Tuple[str, int]]) -> bool:
    if isinstance(b, ast.Attribute):
        al = b.attr.lower()
        return ((al in os_mut_funcs or al == "open") and _expr_references_alias(b.value, symtab, os_set, seen)) or (al in shutil_mut_funcs and _expr_references_alias(b.value, symtab, sh_set, seen))
    if isinstance(b, ast.Name):
        stack.append((b.id, depth + 1))
    return False


def symtab_binds_mut_fn(
    var_nm: str, symtab: Optional[Dict[str, List[ast.AST]]], os_set: Set[str], sh_set: Set[str],
    os_mut_funcs: Sequence[str], shutil_mut_funcs: Sequence[str], visited: Set[str], os_mut_set: Optional[Set[str]] = None,
) -> bool:
    """True se var_nm punta a metodo/alias mutante di os/shutil (iterativo, fail-closed oltre cap)."""
    if (os_mut_set and var_nm.lower() in os_mut_set) or not symtab:
        return bool(os_mut_set and var_nm.lower() in os_mut_set)
    seen, stack, steps = set(visited), [(var_nm, 0)], 0
    while stack:
        cur_nm, depth = stack.pop()
        steps += 1
        if steps > _MAX_SYMTAB_NODES or depth > _MAX_SYMTAB_HOPS or (os_mut_set and cur_nm.lower() in os_mut_set):
            return True
        if cur_nm in seen:
            continue
        seen.add(cur_nm)
        if any(_step_mut_fn_bound(b, depth, symtab, os_set, sh_set, os_mut_funcs, shutil_mut_funcs, seen, stack) for b in symtab.get(cur_nm, ())):
            return True
    return False


def _step_open_fn_node(expr: ast.AST, depth: int, symtab: Optional[Dict[str, List[ast.AST]]], io_set: Set[str], open_set: Set[str], seen: Set[str], stack: List[Tuple[ast.AST, int]]) -> bool:
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in _OPEN_FN_NAMES and _expr_references_alias(expr.value, symtab, io_set, seen)
    if isinstance(expr, ast.Name):
        if expr.id.lower() in open_set:
            return True
        if symtab and expr.id not in seen:
            seen.add(expr.id)
            stack.extend((b, depth + 1) for b in symtab.get(expr.id, ()))
    return False


def _walk_open_fn_stack(start: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], io_set: Set[str], open_set: Set[str]) -> bool:
    seen: Set[str] = set()
    stack: List[Tuple[ast.AST, int]] = [(start, 0)]
    steps = 0
    while stack:
        expr, depth = stack.pop()
        steps += 1
        if steps > _MAX_SYMTAB_NODES or depth > _MAX_SYMTAB_HOPS or _step_open_fn_node(expr, depth, symtab, io_set, open_set, seen, stack):
            return True
    return False


def symtab_binds_open_fn(node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], io_al: Sequence[str] | FrozenSet[str], open_al: Sequence[str] | FrozenSet[str]) -> bool:
    """True se node risolve a open/open_code/FileIO di builtins/io/_io/codecs via alias o symtab (iterativo)."""
    return _walk_open_fn_stack(node.func if isinstance(node, ast.Call) else node, symtab, _lower_set(io_al, _IO_MOD_NAMES), _lower_set(open_al, _OPEN_FN_NAMES))


def is_benign_str_replace_call(
    node: ast.Call, base_nm: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Set[str], shutil_aliases: Set[str], path_aliases: Set[str],
) -> bool:
    """True solo per chiamate benigne str.replace(old, new[, count]) su oggetti non-Path/os/shutil."""
    if attr_nm.lower() != "replace" or not isinstance(node.func, ast.Attribute):
        return False
    mod_set = _lower_set(os_aliases, ("os", "nt", "posix", "shutil", "pathlib")) | _lower_set(shutil_aliases)
    recv = node.func.value
    recv_nm = recv.id.lower() if isinstance(recv, ast.Name) else (recv.attr.lower() if isinstance(recv, ast.Attribute) else "")
    if base_nm.lower() in mod_set or recv_nm in mod_set or _expr_references_alias(recv, symtab, mod_set, set()):
        return False
    if node.keywords or any(isinstance(a, ast.Starred) for a in node.args) or not (2 <= len(node.args) <= 3):
        return False
    return not _is_path_like_receiver(recv, symtab, _lower_set(list(path_aliases), list(_PATH_LIKE_CALL_NAMES)), set())


def _is_mod_receiver(node: ast.Call, base_low: str, mod_set: Set[str], symtab: Optional[Dict[str, List[ast.AST]]]) -> bool:
    return base_low in mod_set or (isinstance(node.func, ast.Attribute) and _expr_references_alias(node.func.value, symtab, mod_set, set()))


def _is_direct_mut_call(
    base_nm: str, attr_nm: str, func_low: str, symtab: Optional[Dict[str, List[ast.AST]]], os_set: Set[str], sh_set: Set[str],
    os_mut_aliases: Sequence[str], os_mut_funcs: Sequence[str], shutil_mut_funcs: Sequence[str], node: ast.Call,
) -> bool:
    base_low, os_mut_set = base_nm.lower(), _lower_set(os_mut_aliases)
    if (_is_mod_receiver(node, base_low, os_set, symtab) and func_low in os_mut_funcs) or (_is_mod_receiver(node, base_low, sh_set, symtab) and func_low in shutil_mut_funcs):
        return True
    return (not attr_nm) and (base_low in os_mut_set or symtab_binds_mut_fn(base_nm, symtab, os_set, sh_set, os_mut_funcs, shutil_mut_funcs, set(), os_mut_set=os_mut_set))


def _resolve_shutil_copy_dst_targets(node: ast.Call, func_low: str, os_set: Set[str], sh_set: Set[str], symtab: Optional[Dict[str, List[ast.AST]]]) -> Optional[List[ast.AST]]:
    """Per shutil.copy/copy2/copyfile/copytree (anche alias bound) valida solo dst, mai src read-only."""
    if func_low not in _SHUTIL_COPY_DST_FUNCS:
        if isinstance(node.func, ast.Name) and symtab:
            bound = next((b for b in symtab.get(node.func.id, ()) if isinstance(b, ast.Attribute) and b.attr.lower() in _SHUTIL_COPY_DST_FUNCS and _expr_references_alias(b.value, symtab, sh_set, set())), None)
            if bound is None:
                return None
        else:
            return None
    if isinstance(node.func, ast.Attribute) and not _expr_references_alias(node.func.value, symtab, sh_set | os_set, set()):
        return None
    dst_args: List[ast.AST] = [node.args[1]] if len(node.args) >= 2 else []
    dst_args.extend(kw.value for kw in node.keywords if kw.arg is None or kw.arg in ("dst", "target", "extract_dir"))
    return dst_args


def resolve_call_mutation_targets_v4(
    node: ast.Call, base_nm: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Sequence[str], shutil_aliases: Sequence[str], os_mut_aliases: Sequence[str], path_aliases: Sequence[str],
    os_mut_funcs: Sequence[str], shutil_mut_funcs: Sequence[str], call_path_args_fn: Any, path_method_targets_fn: Any,
) -> Optional[List[ast.AST]]:
    """Risolve alias os/shutil/mutazioni dirette, copy* dst-only e .replace prima dei target Path/IO standard."""
    func_low, base_low = (attr_nm or base_nm).lower(), base_nm.lower()
    os_set, sh_set = _lower_set(os_aliases, ("os", "nt", "posix")), _lower_set(shutil_aliases, ("shutil",))
    if func_low == "open" and _is_mod_receiver(node, base_low, os_set, symtab):
        return call_path_args_fn(node, 1, ("path",))
    if (copy_dst := _resolve_shutil_copy_dst_targets(node, func_low, os_set, sh_set, symtab)) is not None:
        return copy_dst
    if _is_direct_mut_call(base_nm, attr_nm, func_low, symtab, os_set, sh_set, os_mut_aliases, os_mut_funcs, shutil_mut_funcs, node):
        return call_path_args_fn(node, 2, ("path", "src", "dst", "filename", "extract_dir", "command"))
    if attr_nm and func_low == "replace":
        path_set = _lower_set(path_aliases, tuple(_PATH_CLS_NAMES))
        return [] if is_benign_str_replace_call(node, base_nm, attr_nm, symtab, os_set, sh_set, path_set) else path_method_targets_fn(node, "replace")
    return None


def _is_gov_key_str(val: str) -> bool:
    h = val.strip().lower()
    return (h.startswith("nk_") and h != "nk_model_profile") or h in _GOV_ENV_HINT_EXACT or h.startswith(_GOV_ENV_HINT_PREFIXES)


def _node_has_gov_env_hint(node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], resolve_lits_fn: Any, visited: Optional[Set[str]] = None) -> bool:
    if any(_is_gov_key_str(s) for s in _collect_string_hints(node)):
        return True
    vis, eff_sym = (visited if visited is not None else set()), (symtab if symtab is not None else {})
    for sub in ast.walk(node):
        if resolve_lits_fn is not None and any(_is_gov_key_str(lit) for lit in resolve_lits_fn(sub, eff_sym)):
            return True
        if isinstance(sub, ast.Name) and symtab and sub.id not in vis:
            if any(_node_has_gov_env_hint(b, symtab, resolve_lits_fn, vis | {sub.id}) for b in symtab.get(sub.id, ())[:4]):
                return True
    return False


def _node_references_env_key(
    node: ast.AST, target_key_low: str, symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any, visited: Optional[Set[str]] = None,
) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, (str, bytes)):
            txt = sub.value.decode("utf-8", errors="ignore") if isinstance(sub.value, bytes) else sub.value
            if target_key_low in txt.lower():
                return True
    if any(target_key_low in s.lower() for s in _collect_string_hints(node)):
        return True
    vis, eff_sym = (visited if visited is not None else set()), (symtab if symtab is not None else {})
    for sub in ast.walk(node):
        if resolve_lits_fn is not None and any(target_key_low in str(lit).lower() for lit in resolve_lits_fn(sub, eff_sym)):
            return True
        if isinstance(sub, ast.Name) and symtab and sub.id not in vis:
            if any(_node_references_env_key(b, target_key_low, symtab, resolve_lits_fn, vis | {sub.id}) for b in symtab.get(sub.id, ())[:4]):
                return True
    return False


def _is_dynamic_or_csrf_key(node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], resolve_lits_fn: Any) -> bool:
    """True se la chiave env tocca CSRF o e dinamica/non-statica (fail-closed)."""
    if _node_references_env_key(node, _CSRF_KEY_LOW, symtab, resolve_lits_fn):
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return False
    if resolve_lits_fn is not None:
        lits = resolve_lits_fn(node, symtab or {})
        if lits and all(isinstance(x, (str, bytes)) for x in lits):
            return any(_CSRF_KEY_LOW in (x.decode("utf-8", "ignore") if isinstance(x, bytes) else x).lower() for x in lits)
    return True


def _is_environ_expr(node: ast.AST, os_set: Set[str], env_set: Set[str], symtab: Optional[Dict[str, List[ast.AST]]], visited: Set[str]) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr.lower() in _ENV_VAR_NAMES and _expr_references_alias(node.value, symtab, os_set, visited)
    if isinstance(node, ast.Name):
        return node.id.lower() in env_set or (bool(symtab) and node.id not in visited and any(_is_environ_expr(b, os_set, env_set, symtab, visited | {node.id}) for b in symtab.get(node.id, ())))
    return False


def _is_gov_env_call(node: ast.Call, os_set: Set[str], env_set: Set[str], symtab: Optional[Dict[str, List[ast.AST]]], resolve_lits_fn: Any) -> bool:
    base_nm, attr_nm = _get_call_name(node)
    f_low = (attr_nm or base_nm).lower()
    is_os_put = _is_mod_receiver(node, base_nm.lower(), os_set, symtab) and f_low in ("putenv", "unsetenv")
    is_env_call = isinstance(node.func, ast.Attribute) and _is_environ_expr(node.func.value, os_set, env_set, symtab, set())
    if is_env_call and f_low == "clear":
        return True
    if not (is_os_put or (is_env_call and f_low in ("update", "setdefault", "pop"))):
        return False
    if any(kw.arg and _is_gov_key_str(kw.arg) for kw in node.keywords):
        return True
    return any(_node_has_gov_env_hint(a, symtab, resolve_lits_fn) for a in node.args) or any(_node_has_gov_env_hint(kw.value, symtab, resolve_lits_fn) for kw in node.keywords)
def _collect_env_fn_aliases(tree: ast.AST, os_set: Set[str], env_set: Set[str], symtab: Optional[Dict[str, List[ast.AST]]]) -> Tuple[Set[str], Set[str], Set[str]]:
    """Indicizza alias di getenv/environ.get/pop/setdefault e putenv/unsetenv/environ.update."""
    read_al, mut_al, dump_al = {"getenv", "getenvb"}, set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and (n.module or "").lower() in ("os", "nt", "posix"):
            for a in n.names:
                orig, as_nm = a.name.lower(), (a.asname or a.name).lower()
                if orig in ("getenv", "getenvb"):
                    read_al.add(as_nm)
                elif orig in ("putenv", "unsetenv"):
                    mut_al.add(as_nm)
    changed = True
    while changed:
        changed = False
        for var_nm, vals in (symtab or {}).items():
            vl = var_nm.lower()
            for b in vals:
                if isinstance(b, ast.Attribute):
                    al, is_os, is_env = b.attr.lower(), _expr_references_alias(b.value, symtab, os_set, set()), _is_environ_expr(b.value, os_set, env_set, symtab, set())
                    if ((is_os and al in ("getenv", "getenvb")) or (is_env and al in ("get", "pop", "setdefault"))) and vl not in read_al:
                        read_al.add(vl)
                        changed = True
                    if ((is_os and al in ("putenv", "unsetenv")) or (is_env and al in ("update", "pop", "setdefault"))) and vl not in mut_al:
                        mut_al.add(vl)
                        changed = True
                    if is_env and al in _ENV_DUMP_METHODS and vl not in dump_al:
                        dump_al.add(vl)
                        changed = True
                elif isinstance(b, ast.Name) and b.id.lower() in read_al and vl not in read_al:
                    read_al.add(vl)
                    changed = True
    return read_al, mut_al, dump_al
def _check_env_node_secret_or_dump(
    node: ast.AST, os_set: Set[str], env_set: Set[str], env_al: Tuple[Set[str], Set[str], Set[str]],
    symtab: Optional[Dict[str, List[ast.AST]]], resolve_lits_fn: Any,
) -> Optional[str]:
    if isinstance(node, ast.Subscript) and _is_environ_expr(node.value, os_set, env_set, symtab, set()):
        if _is_dynamic_or_csrf_key(node.slice, symtab, resolve_lits_fn):
            return "CSRF_TOKEN_ACCESS_DENIED"
        if isinstance(node.ctx, (ast.Store, ast.Del)) and _node_references_env_key(node.slice, _LS_ADDR_KEY_LOW, symtab, resolve_lits_fn):
            return "LS_ADDRESS_TAMPER_DENIED"
    if isinstance(node, ast.Compare) and any(_is_environ_expr(c, os_set, env_set, symtab, set()) for c in node.comparators) and _is_dynamic_or_csrf_key(node.left, symtab, resolve_lits_fn):
        return "CSRF_TOKEN_ACCESS_DENIED"
    if (isinstance(node, (ast.For, ast.comprehension)) and _is_environ_expr(node.iter, os_set, env_set, symtab, set())) or (isinstance(node, ast.Starred) and _is_environ_expr(node.value, os_set, env_set, symtab, set())):
        return "ENV_DUMP_DENIED"
    if isinstance(node, ast.Dict) and any(k is None and _is_environ_expr(v, os_set, env_set, symtab, set()) for k, v in zip(node.keys, node.values, strict=True)):
        return "ENV_DUMP_DENIED"
    return _check_env_call_secret_or_dump(node, os_set, env_set, env_al, symtab, resolve_lits_fn) if isinstance(node, ast.Call) else None
def _check_env_call_secret_or_dump(
    node: ast.Call, os_set: Set[str], env_set: Set[str], env_al: Tuple[Set[str], Set[str], Set[str]],
    symtab: Optional[Dict[str, List[ast.AST]]], resolve_lits_fn: Any,
) -> Optional[str]:
    read_al, mut_al, dump_al = env_al
    base_nm, attr_nm = _get_call_name(node)
    f_low, b_low = (attr_nm or base_nm).lower(), base_nm.lower()
    is_os_fn, is_env_recv = _is_mod_receiver(node, b_low, os_set, symtab), (isinstance(node.func, ast.Attribute) and _is_environ_expr(node.func.value, os_set, env_set, symtab, set()))
    if (is_env_recv and f_low in _ENV_DUMP_METHODS) or (not attr_nm and b_low in dump_al) or ((not attr_nm) and f_low in _ENV_DUMP_WRAPPERS and any(_is_environ_expr(a, os_set, env_set, symtab, set()) for a in node.args)):
        return "ENV_DUMP_DENIED"
    is_read = (not attr_nm and b_low in read_al) or (is_os_fn and f_low in ("getenv", "getenvb")) or (is_env_recv and f_low in ("get", "pop", "setdefault"))
    is_mut = (not attr_nm and b_low in mut_al) or (is_os_fn and f_low in ("putenv", "unsetenv")) or (is_env_recv and f_low in ("pop", "setdefault", "update"))
    has_kwargs_splat = any(kw.arg is None for kw in node.keywords)
    if is_read and (has_kwargs_splat or any(_is_dynamic_or_csrf_key(kn, symtab, resolve_lits_fn) for kn in list(node.args[:1]) + [kw.value for kw in node.keywords if kw.arg in ("key", "k")])):
        return "CSRF_TOKEN_ACCESS_DENIED"
    if is_mut and (has_kwargs_splat or any(kw.arg and _CSRF_KEY_LOW in kw.arg.lower() for kw in node.keywords) or any(_node_references_env_key(a, _CSRF_KEY_LOW, symtab, resolve_lits_fn) for a in node.args)):
        return "CSRF_TOKEN_ACCESS_DENIED"
    if is_mut and (has_kwargs_splat or any(kw.arg and _LS_ADDR_KEY_LOW in kw.arg.lower() for kw in node.keywords) or any(_node_references_env_key(a, _LS_ADDR_KEY_LOW, symtab, resolve_lits_fn) for a in node.args)):
        return "LS_ADDRESS_TAMPER_DENIED"
    return None
def check_csrf_env_read_or_dump(
    tree: ast.AST, os_aliases: Sequence[str] = ("os", "nt", "posix"), symtab: Optional[Dict[str, List[ast.AST]]] = None,
    env_aliases: Sequence[str] = ("environ", "environb"), resolve_lits_fn: Optional[Callable[[ast.AST, Dict[str, List[ast.AST]]], List[str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Blocca letture/scritture AST di ANTIGRAVITY_CSRF_TOKEN, tamper LS_ADDRESS e dump completi os.environ."""
    reasons = {
        "CSRF_TOKEN_ACCESS_DENIED": "Python AST guard: explicit/dynamic read or access of ANTIGRAVITY_CSRF_TOKEN is forbidden.",
        "LS_ADDRESS_TAMPER_DENIED": "Python AST guard: tampering with ANTIGRAVITY_LS_ADDRESS is forbidden.",
        "ENV_DUMP_DENIED": "Python AST guard: full os.environ dump/iteration is forbidden.",
    }
    os_set, env_set = _lower_set(os_aliases, ("os", "nt", "posix")), _lower_set(env_aliases, _ENV_VAR_NAMES)
    env_al = _collect_env_fn_aliases(tree, os_set, env_set, symtab)
    call_ids = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    imp_ro = {(a.asname or a.name).lower() for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or "").lower() in ("os", "nt", "posix") for a in n.names if a.name.lower() in ("getenv", "getenvb")}
    for node in ast.walk(tree):
        if id(node) not in call_ids and ((isinstance(node, ast.Attribute) and ((node.attr.lower() in ("getenv", "getenvb") and _expr_references_alias(node.value, symtab, os_set, set())) or (node.attr.lower() == "get" and _is_environ_expr(node.value, os_set, env_set, symtab, set())))) or (isinstance(node, ast.Name) and node.id.lower() in imp_ro)):
            return {"decision": "deny", "reason_code": "CSRF_TOKEN_ACCESS_DENIED", "reason": reasons["CSRF_TOKEN_ACCESS_DENIED"]}
        if code := _check_env_node_secret_or_dump(node, os_set, env_set, env_al, symtab, resolve_lits_fn):
            return {"decision": "deny", "reason_code": code, "reason": reasons[code]}
    return None
def check_inline_env_tamper(
    tree: ast.AST, os_aliases: Sequence[str] = ("os", "nt", "posix"), symtab: Optional[Dict[str, List[ast.AST]]] = None,
    env_aliases: Sequence[str] = ("environ", "environb"), resolve_lits_fn: Optional[Callable[[ast.AST, Dict[str, List[ast.AST]]], List[str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Blocca manipolazioni os/nt/posix.environ su chiavi NK_* (eccetto NK_MODEL_PROFILE) o governance."""
    denial = {"decision": "deny", "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE", "reason": "Python AST guard: inline governance os.environ tampering is forbidden ([RULE-00])."}
    os_set, env_set = _lower_set(os_aliases, ("os", "nt", "posix")), _lower_set(env_aliases, _ENV_VAR_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.Delete)):
            tgts = [node.target] if isinstance(node, ast.AugAssign) else node.targets
            if any(isinstance(t, ast.Subscript) and _is_environ_expr(t.value, os_set, env_set, symtab, set()) and _node_has_gov_env_hint(t.slice, symtab, resolve_lits_fn) for t in tgts):
                return denial
        elif isinstance(node, ast.Call) and _is_gov_env_call(node, os_set, env_set, symtab, resolve_lits_fn):
            return denial
    return None
def _record_sink_import(node: ast.Import, ctx: Dict[str, Set[str]]) -> None:
    for a in node.names:
        if (ctx_key := _MOD_IMPORT_KEYS.get(a.name.lower())) is not None:
            ctx[ctx_key].add((a.asname or a.name.split(".")[0]).lower())
def _record_single_import_from_alias(mod: str, orig: str, as_nm: str, ctx: Dict[str, Set[str]], rules: Tuple[Tuple[str, FrozenSet[str], str], ...]) -> None:
    if (special_key := _IMPORT_FROM_SPECIAL_SUBMODS.get((mod, orig))) is not None:
        ctx[special_key].add(as_nm)
        return
    for r_mod, r_origs, r_key in rules:
        if mod == r_mod and orig in r_origs:
            ctx[r_key].add(as_nm)
            return


def _record_sink_import_from(node: ast.ImportFrom, ctx: Dict[str, Set[str]]) -> None:
    mod = (node.module or "").lower()
    for a in node.names:
        _record_single_import_from_alias(mod, a.name.lower(), (a.asname or a.name).lower(), ctx, _SINK_IMPORT_FROM_RULES)


def collect_sink_aliases(tree: ast.AST) -> Dict[str, Set[str]]:
    """Indicizza alias AST di builtins, subprocess, os.popen/startfile, importlib, ctypes, runpy, D11 reader, net e archivi."""
    ctx: Dict[str, Set[str]] = {
        "builtins": {"builtins"}, "dyn_exec": {"eval", "exec", "__import__", "compile"}, "os_popen": set(), "os_startfile": set(),
        "sub_mods": {"subprocess"}, "sub_fns": set(), "implib_mods": {"importlib"}, "implib_fns": set(), "zip_mods": {"zipfile"},
        "zip_clss": set(), "tar_mods": {"tarfile"}, "tar_fns": set(), "log_mods": {"logging"}, "log_clss": set(_LOGGING_HANDLER_CLSS),
        "ctypes_mods": {"ctypes"}, "ctypes_fns": set(), "runpy_mods": {"runpy"}, "runpy_fns": set(),
        "d11_mods": {"linecache", "fileinput", "pkgutil", "mmap"}, "d11_tok_mods": {"tokenize"}, "d11_fns": set(),
        "net_mods": {"urllib", "http", "socket"}, "net_fns": set(),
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


def _expr_binds_fn(expr: ast.AST, symtab: Dict[str, List[ast.AST]], direct_fns: Set[str], mod_aliases: Set[str], mod_attrs: Set[str], visited: Optional[Set[str]] = None) -> bool:
    """Verifica se expr risolve a una funzione diretta o attributo di modulo pericoloso."""
    vis = visited if visited is not None else set()
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in mod_attrs and _expr_references_alias(expr.value, symtab, mod_aliases, vis)
    if isinstance(expr, ast.Name):
        if expr.id.lower() in direct_fns:
            return True
        if expr.id in vis:
            return False
        nxt = vis | {expr.id}
        return any(_expr_binds_fn(b, symtab, direct_fns, mod_aliases, mod_attrs, nxt) for b in symtab.get(expr.id, ()))
    return False


def _call_literal_str(node: Optional[ast.AST]) -> Optional[str]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _extract_mode_kw_or_pos(node: ast.Call, mode_idx: int, default: str = "r") -> str:
    if any(kw.arg is None for kw in node.keywords):
        return "__dynamic__"
    mode_nd = next((kw.value for kw in node.keywords if kw.arg == "mode"), node.args[mode_idx] if len(node.args) > mode_idx else None)
    if mode_nd is None:
        return default
    lit = _call_literal_str(mode_nd)
    return lit if lit is not None else "__dynamic__"


def _extract_arg_or_kw(node: ast.Call, pos_idx: int, kw_names: Tuple[str, ...]) -> Optional[ast.AST]:
    return node.args[pos_idx] if len(node.args) > pos_idx else next((kw.value for kw in node.keywords if kw.arg in kw_names), None)


def _resolve_archive_ctor_call(expr: ast.AST, symtab: Dict[str, List[ast.AST]], ctx: Dict[str, Set[str]], visited: Optional[Set[str]] = None) -> Optional[Tuple[str, ast.Call]]:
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
            if (hit := _resolve_archive_ctor_call(b, symtab, ctx, nxt)) is not None:
                return hit
    return None


def is_archive_ctor_call(node: ast.Call, symtab: Dict[str, List[ast.AST]], ctx: Dict[str, Set[str]]) -> bool:
    """True se node chiama zipfile.ZipFile o tarfile.open/TarFile (anche tramite alias)."""
    return _resolve_archive_ctor_call(node, symtab, ctx) is not None


def _is_tar_readonly_mode(mode: str) -> bool:
    m = mode.strip().lower()
    return m == "r" or m.startswith(_ARCHIVE_READONLY_TAR_PREFIX)


def _deny_sink(reason: str) -> Dict[str, Any]:
    """Costruisce il payload canonico di blocco per sink Python AST pericolosi."""
    return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": reason}


def check_dunder_escape_attr(node: ast.AST) -> Optional[Dict[str, Any]]:
    """Blocca accesso AST ad attributi dunder di escape (__subclasses__, __builtins__, __globals__, __mro__, __bases__)."""
    if isinstance(node, ast.Attribute) and node.attr.lower() in _BLOCKED_DUNDER_ATTRS:
        return _deny_sink(f"Python AST guard: reflective dunder attribute {node.attr} is forbidden (D11).")
    return None


def _check_archive_sink_call(node: ast.Call, func_low: str, attr_nm: str, symtab: Dict[str, List[ast.AST]], ctx: Dict[str, Set[str]], classify_target_fn: Callable[[ast.AST], Optional[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """Valida ZipFile/tarfile write/extract contro path protetti e target non-staged."""
    ctor = _resolve_archive_ctor_call(node, symtab, ctx)
    if ctor is not None:
        kind, call_n = ctor
        mode = _extract_mode_kw_or_pos(call_n, 1, "r")
        is_ro = (mode.strip().lower() == "r") if kind == "zip" else _is_tar_readonly_mode(mode)
        if not is_ro:
            tgt = _extract_arg_or_kw(call_n, 0, ("file", "name"))
            return classify_target_fn(tgt) if tgt is not None else _deny_sink(f"Python AST guard: {kind} write without resolvable path is forbidden.")
        return None
    if attr_nm and func_low == "extractall":
        dest = _extract_arg_or_kw(node, 0, ("path",)) or ast.Constant(value=".")
        return classify_target_fn(dest)
    if attr_nm and func_low in ("extract", "write", "writestr", "add") and isinstance(node.func, ast.Attribute):
        recv_ctor = _resolve_archive_ctor_call(node.func.value, symtab, ctx)
        if recv_ctor is not None:
            if func_low == "extract":
                return classify_target_fn(_extract_arg_or_kw(node, 1, ("path",)) or ast.Constant(value="."))
            arch_tgt = _extract_arg_or_kw(recv_ctor[1], 0, ("file", "name"))
            if arch_tgt is not None:
                return classify_target_fn(arch_tgt)
    return None


def _check_reflective_getattr_sink(node: ast.Call, func_low: str) -> Optional[Dict[str, Any]]:
    if func_low == "getattr" and len(node.args) >= 2:
        raw_attr = _call_literal_str(node.args[1])
        if raw_attr is None:
            return _deny_sink("Python AST guard: dynamic getattr(..., expr) is forbidden (D11).")
        attr_lit = raw_attr.lower()
        blocked_attrs = _DANGEROUS_BUILTINS | _BLOCKED_DUNDER_ATTRS | {"popen", "startfile"} | _SUBPROCESS_EXEC_FUNCS | _IMPORTLIB_EXEC_FUNCS | _LOGGING_HANDLER_CLSS | _RUNPY_EXEC_FUNCS | _D11_READER_EXEC_FUNCS | {"urlopen", "urlretrieve", "windll", "cdll"}
        if attr_lit in blocked_attrs:
            return _deny_sink(f"Python AST guard: reflective sink getattr(..., {attr_lit!r}) is forbidden.")
    return None


def _check_d11_and_net_sinks(node: ast.Call, label: str, symtab: Dict[str, List[ast.AST]], ctx: Dict[str, Set[str]]) -> Optional[Dict[str, Any]]:
    if _expr_binds_fn(node.func, symtab, ctx["d11_fns"], ctx["d11_mods"], _D11_READER_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: restricted reader/loader sink {label}() is forbidden (D11).")
    if _expr_binds_fn(node.func, symtab, set(), ctx["d11_tok_mods"], {"open"}):
        return _deny_sink(f"Python AST guard: restricted reader/loader sink {label}() is forbidden (D11).")
    explicit_net = ctx["net_mods"] - {"urllib", "http", "socket"}
    if _expr_binds_fn(node.func, symtab, ctx["net_fns"], ctx["net_mods"], _NET_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: network sink {label}() is forbidden.")
    if explicit_net and _expr_references_alias(node.func, symtab, explicit_net, set()):
        return _deny_sink(f"Python AST guard: network sink {label}() is forbidden.")
    return None


def _check_extended_exec_sinks(node: ast.Call, base_nm: str, attr_nm: str, symtab: Dict[str, List[ast.AST]], os_set: Set[str], ctx: Dict[str, Set[str]]) -> Optional[Dict[str, Any]]:
    label = attr_nm or base_nm
    if _expr_binds_fn(node.func, symtab, ctx["implib_fns"], ctx["implib_mods"], _IMPORTLIB_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: importlib.{label}() dynamic import is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["os_startfile"], os_set, {"startfile"}):
        return _deny_sink("Python AST guard: os.startfile() execution is forbidden.")
    if _expr_references_alias(node.func, symtab, ctx["ctypes_mods"] | ctx["ctypes_fns"], set()):
        return _deny_sink(f"Python AST guard: ctypes FFI sink {label}() is forbidden.")
    if _expr_binds_fn(node.func, symtab, ctx["runpy_fns"], ctx["runpy_mods"], _RUNPY_EXEC_FUNCS):
        return _deny_sink(f"Python AST guard: runpy.{label}() execution is forbidden.")
    return _check_d11_and_net_sinks(node, label, symtab, ctx)


def check_dangerous_sink_call(node: ast.Call, base_nm: str, attr_nm: str, symtab: Dict[str, List[ast.AST]], os_aliases: Sequence[str], ctx: Dict[str, Set[str]], classify_target_fn: Callable[[ast.AST], Optional[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """Rileva sink pericolosi (eval/exec/compile, subprocess.*, os.popen/startfile, importlib, ctypes, runpy, linecache/tokenize.open/fileinput/pkgutil/mmap, net, FileHandler, ZipFile/tarfile)."""
    func_low, os_set = (attr_nm or base_nm).lower(), _lower_set(os_aliases, ("os", "nt", "posix"))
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
