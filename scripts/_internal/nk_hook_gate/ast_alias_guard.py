# -*- coding: utf-8 -*-
"""Modulo foglia pure-stdlib (-S, zero _internal) per alias AST, symtab e env tamper."""

from __future__ import annotations

import ast
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

_OS_DIRECT_MUT_NAMES = frozenset((
    "replace", "remove", "unlink", "rename", "mkdir", "makedirs", "rmdir", "system", "open",
    "symlink", "link", "chmod", "truncate", "spawnl", "spawnle", "spawnlp", "spawnlpe",
    "spawnv", "spawnve", "spawnvp", "spawnvpe",
))
_SHUTIL_COPY_DST_FUNCS = frozenset(("copy", "copy2", "copyfile", "copytree"))
_SHUTIL_DIRECT_MUT_NAMES = _SHUTIL_COPY_DST_FUNCS | frozenset(("move", "rmtree", "copyfileobj", "unpack_archive"))
_PATH_CLS_NAMES = frozenset(("path", "posixpath", "windowspath", "purepath", "pureposixpath", "purewindowspath"))
_PATH_LIKE_CALL_NAMES = _PATH_CLS_NAMES | frozenset(("resolve_target_path", "joinpath"))
_STR_RETURNING_PATH_ATTRS = frozenset(("name", "stem", "suffix", "drive", "root", "anchor"))
_STR_RETURNING_CALLS = frozenset((
    "str", "repr", "as_posix", "as_uri", "read_text", "format",
    "strip", "lstrip", "rstrip", "lower", "upper", "title", "decode",
))
_IO_MOD_NAMES = frozenset(("io", "_io", "codecs", "builtins"))
_OPEN_FN_NAMES = frozenset(("open", "open_code", "fileio"))
_ENV_VAR_NAMES = frozenset(("environ", "environb"))
_GOV_ENV_HINT_EXACT = frozenset((
    "nk_allow_governance_override", "nk_holdout_dir", "proget_root", "nk_proget_root",
    "nk_hooks_temp_dir", "antigravity_conversation_id", "nk_conversation_id",
    "localappdata", "temp", "tmp", "pythonpath", "pythonstartup", "pythonpycacheprefix",
    "nk_journal_v3_hmac_key_path", "nk_parallel_dir",
))
_GOV_ENV_HINT_PREFIXES = ("nk_governance_", "nk_tensor_", "nk_lane_", "nk_commit_train_")


def _lower_set(seq: Sequence[str] | Set[str] | FrozenSet[str], extra: Sequence[str] = ()) -> Set[str]:
    return {x.lower() for x in extra} | {x.lower() for x in seq}


def _get_call_name(node: ast.Call) -> Tuple[str, str]:
    """Estrae (oggetto_base, funzione_o_metodo) con attr_nm vuoto su chiamate dirette Name()."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id, ""
    if isinstance(func, ast.Attribute):
        attr, val = func.attr, func.value
        if isinstance(val, ast.Name):
            return val.id, attr
        return (val.attr, attr) if isinstance(val, ast.Attribute) else ("__expr__", attr)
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


def _is_path_like_call(expr: ast.Call, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Set[str]) -> bool:
    fn_low = _call_fn_lower(expr)
    if fn_low in _STR_RETURNING_CALLS:
        return False
    if fn_low in path_set or fn_low in ("with_name", "with_suffix", "expanduser"):
        return True
    return isinstance(expr.func, ast.Attribute) and _is_path_like_receiver(expr.func.value, symtab, path_set, visited)


def _is_path_like_receiver(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Set[str]) -> bool:
    """True se expr o una sua definizione in symtab coinvolge classe/istanza Path o Div."""
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
        return True
    if isinstance(expr, ast.Attribute):
        return False if expr.attr.lower() in _STR_RETURNING_PATH_ATTRS else (expr.attr.lower() in path_set or _is_path_like_receiver(expr.value, symtab, path_set, visited))
    if isinstance(expr, ast.Call):
        return _is_path_like_call(expr, symtab, path_set, visited)
    if isinstance(expr, ast.Name):
        return expr.id.lower() in path_set or (bool(symtab) and expr.id not in visited and _symtab_has_path_like(expr.id, symtab, path_set, visited))
    return False


def _expr_references_alias(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], alias_set: Set[str], visited: Set[str]) -> bool:
    """True se expr risolve (anche transitivamente in symtab) a un nome in alias_set."""
    if isinstance(expr, ast.Name):
        if expr.id.lower() in alias_set:
            return True
        return bool(symtab) and expr.id not in visited and any(_expr_references_alias(b, symtab, alias_set, visited | {expr.id}) for b in symtab.get(expr.id, ()))
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in alias_set or _expr_references_alias(expr.value, symtab, alias_set, visited)
    return False


def symtab_binds_mut_fn(
    var_nm: str, symtab: Optional[Dict[str, List[ast.AST]]], os_set: Set[str], sh_set: Set[str],
    os_mut_funcs: Sequence[str], shutil_mut_funcs: Sequence[str], visited: Set[str], os_mut_set: Optional[Set[str]] = None,
) -> bool:
    """True se var_nm punta a metodo/alias mutante di os/shutil (inclusi from-import alias)."""
    if os_mut_set and var_nm.lower() in os_mut_set:
        return True
    if not symtab or var_nm in visited:
        return False
    nxt = visited | {var_nm}
    for b in symtab.get(var_nm, ()):
        if isinstance(b, ast.Attribute):
            al = b.attr.lower()
            if ((al in os_mut_funcs or al == "open") and _expr_references_alias(b.value, symtab, os_set, nxt)) or (al in shutil_mut_funcs and _expr_references_alias(b.value, symtab, sh_set, nxt)):
                return True
        elif isinstance(b, ast.Name) and symtab_binds_mut_fn(b.id, symtab, os_set, sh_set, os_mut_funcs, shutil_mut_funcs, nxt, os_mut_set=os_mut_set):
            return True
    return False


_symtab_binds_mut_fn = symtab_binds_mut_fn


def symtab_binds_open_fn(node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], io_al: Sequence[str] | FrozenSet[str], open_al: Sequence[str] | FrozenSet[str]) -> bool:
    """True se node risolve a open/open_code/FileIO di builtins/io/_io/codecs via alias o symtab."""
    io_set, open_set = _lower_set(io_al, _IO_MOD_NAMES), _lower_set(open_al, _OPEN_FN_NAMES)

    def _walk_open(expr: ast.AST, visited: Set[str]) -> bool:
        if isinstance(expr, ast.Attribute):
            return expr.attr.lower() in _OPEN_FN_NAMES and _expr_references_alias(expr.value, symtab, io_set, visited)
        if isinstance(expr, ast.Name):
            return expr.id.lower() in open_set or (bool(symtab) and expr.id not in visited and any(_walk_open(b, visited | {expr.id}) for b in symtab.get(expr.id, ())))
        return False

    return _walk_open(node.func if isinstance(node, ast.Call) else node, set())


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
    return h in _GOV_ENV_HINT_EXACT or h.startswith(_GOV_ENV_HINT_PREFIXES)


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


def check_inline_env_tamper(
    tree: ast.AST, os_aliases: Sequence[str] = ("os", "nt", "posix"),
    symtab: Optional[Dict[str, List[ast.AST]]] = None, env_aliases: Sequence[str] = ("environ", "environb"),
    resolve_lits_fn: Optional[Callable[[ast.AST, Dict[str, List[ast.AST]]], List[str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Blocca manipolazioni os/nt/posix.environ su chiavi di governance tramite alias o concatenazioni."""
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
