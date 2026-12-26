# [ROLE]: Pure-stdlib AST bounded symtab, mutation call target, and archive sink resolver.
"""Resolver pure-stdlib (-I -S) per alias extra, symtab limitata, target mutanti e sink archivio."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

SymTab = Dict[str, List[ast.AST]]
OptSymTab = Optional[SymTab]
ClassifyFn = Callable[[ast.AST], Optional[Dict[str, Any]]]

_OS_DIRECT_MUT_NAMES = frozenset(
    "replace remove unlink rename mkdir makedirs rmdir system open symlink link "
    "chmod truncate spawnl spawnle spawnlp spawnlpe spawnv spawnve spawnvp spawnvpe".split()
)
_SHUTIL_COPY_DST_FUNCS = frozenset(("copy", "copy2", "copyfile", "copytree"))
_SHUTIL_DIRECT_MUT_NAMES = _SHUTIL_COPY_DST_FUNCS | frozenset(
    ("move", "rmtree", "copyfileobj", "unpack_archive")
)
_PATH_CLS_NAMES = frozenset(
    "path posixpath windowspath purepath pureposixpath purewindowspath".split()
)
_PATH_LIKE_CALL_NAMES = _PATH_CLS_NAMES | frozenset(("resolve_target_path", "joinpath"))
_STR_RETURNING_PATH_ATTRS = frozenset(("name", "stem", "suffix", "drive", "root", "anchor"))
_STR_RETURNING_CALLS = frozenset(
    "str repr as_posix as_uri read_text format strip lstrip rstrip "
    "lower upper title decode splitlines split".split()
)
_IO_MOD_NAMES = frozenset(("io", "_io", "codecs", "builtins"))
_OPEN_FN_NAMES = frozenset(("open", "open_code", "fileio"))
_ENV_VAR_NAMES = frozenset(("environ", "environb"))
_ARCHIVE_READONLY_TAR_PREFIX = "r:"
_MAX_SYMTAB_HOPS = 128
_MAX_SYMTAB_NODES = 256


@dataclass(frozen=True)
class MutFnBindSpec:
    """Contesto immutabile per la risoluzione symtab di funzioni mutanti os/shutil."""

    symtab: SymTab
    os_set: Set[str]
    sh_set: Set[str]
    os_mut_funcs: Sequence[str]
    shutil_mut_funcs: Sequence[str]


@dataclass(frozen=True)
class OpenFnWalkSpec:
    """Contesto immutabile per il walk symtab di funzioni open/FileIO."""

    symtab: OptSymTab
    io_set: Set[str]
    open_set: Set[str]


@dataclass(frozen=True)
class MutCallResolveContext:
    """Contesto immutabile per la risoluzione di target di chiamata mutante."""

    node: ast.Call
    base_nm: str
    attr_nm: str
    symtab: OptSymTab
    os_aliases: Sequence[str]
    shutil_aliases: Sequence[str]
    os_mut_aliases: Sequence[str]
    path_aliases: Sequence[str]
    os_mut_funcs: Sequence[str]
    shutil_mut_funcs: Sequence[str]
    call_path_args_fn: Any
    path_method_targets_fn: Any


def _lower_set(
    seq: Sequence[str] | Set[str] | FrozenSet[str], extra: Sequence[str] = ()
) -> Set[str]:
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
        if isinstance(val, ast.Attribute):
            return val.attr, attr
        return "__expr__", attr
    return "", ""


def _is_readonly_mode_str(mode: str) -> bool:
    """True solo per modalita di apertura esclusivamente read-only (r/b/t/u)."""
    m = mode.strip().lower()
    return bool(m) and ("r" in m) and set(m).issubset({"r", "b", "t", "u"})


def _collect_string_hints(node: ast.AST) -> List[str]:
    """Raccoglie stringhe e identificatori contenuti in un sottoalbero AST."""
    hints: List[str] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            hints.append(sub.value)
        elif isinstance(sub, ast.Name):
            hints.append(sub.id)
        elif isinstance(sub, ast.Attribute):
            hints.append(sub.attr)
    return hints


def _scan_extra_import_stmt(node: ast.Import, io_al: Set[str]) -> None:
    for alias in node.names:
        if alias.name.lower() in _IO_MOD_NAMES:
            io_al.add((alias.asname or alias.name.split(".")[0]).lower())


def _scan_extra_import_from_stmt(node: ast.ImportFrom, open_al: Set[str], env_al: Set[str]) -> None:
    mod = (node.module or "").lower()
    for alias in node.names:
        orig = alias.name.lower()
        as_nm = (alias.asname or alias.name).lower()
        if mod in _IO_MOD_NAMES and orig in _OPEN_FN_NAMES:
            open_al.add(as_nm)
        elif mod in ("os", "nt", "posix") and orig in _ENV_VAR_NAMES:
            env_al.add(as_nm)


def collect_ast_extra_aliases(
    tree: ast.AST,
) -> Tuple[FrozenSet[str], FrozenSet[str], FrozenSet[str]]:
    """Raccoglie (io_al, open_al, env_al) per io/_io/codecs/builtins, open/FileIO ed environ."""
    io_al, open_al, env_al = set(_IO_MOD_NAMES), set(_OPEN_FN_NAMES), set(_ENV_VAR_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _scan_extra_import_stmt(node, io_al)
        elif isinstance(node, ast.ImportFrom):
            _scan_extra_import_from_stmt(node, open_al, env_al)
    return frozenset(io_al), frozenset(open_al), frozenset(env_al)


def _call_fn_lower(call_node: ast.Call) -> str:
    fn = call_node.func
    if isinstance(fn, ast.Attribute):
        return fn.attr.lower()
    if isinstance(fn, ast.Name):
        return fn.id.lower()
    return ""


def _is_known_str_expr(expr: ast.AST) -> bool:
    if isinstance(expr, ast.Attribute) and expr.attr.lower() in _STR_RETURNING_PATH_ATTRS:
        return True
    if isinstance(expr, ast.Call) and _call_fn_lower(expr) in _STR_RETURNING_CALLS:
        return True
    return isinstance(expr, ast.JoinedStr)


def _enqueue_path_bound(
    bound: ast.AST,
    cur_id: str,
    depth: int,
    path_set: Set[str],
    stack: List[Tuple[ast.AST, int]],
) -> bool:
    if _is_known_str_expr(bound):
        return False
    for sub in ast.walk(bound):
        is_div = isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.Div)
        is_path_call = isinstance(sub, ast.Call) and _call_fn_lower(sub) in path_set
        if is_div or is_path_call:
            return True
        if isinstance(sub, ast.Name) and sub.id != cur_id:
            stack.append((sub, depth + 1))
    return False


def _step_path_attr_node(
    cur: ast.Attribute, depth: int, path_set: Set[str], stack: List[Tuple[ast.AST, int]]
) -> bool:
    if cur.attr.lower() in _STR_RETURNING_PATH_ATTRS:
        return False
    if cur.attr.lower() in path_set:
        return True
    stack.append((cur.value, depth + 1))
    return False


def _step_path_call_node(
    cur: ast.Call, depth: int, path_set: Set[str], stack: List[Tuple[ast.AST, int]]
) -> bool:
    fn_low = _call_fn_lower(cur)
    if fn_low in _STR_RETURNING_CALLS:
        return False
    if fn_low in path_set or fn_low in ("with_name", "with_suffix", "expanduser"):
        return True
    if isinstance(cur.func, ast.Attribute):
        stack.append((cur.func.value, depth + 1))
    return False


def _step_path_name_node(
    cur: ast.Name,
    depth: int,
    symtab: OptSymTab,
    path_set: Set[str],
    seen: Set[str],
    stack: List[Tuple[ast.AST, int]],
) -> bool:
    if cur.id.lower() in path_set:
        return True
    if symtab and cur.id not in seen:
        seen.add(cur.id)
        return any(
            _enqueue_path_bound(b, cur.id, depth, path_set, stack) for b in symtab.get(cur.id, ())
        )
    return False


def _step_path_like_node(
    cur: ast.AST,
    depth: int,
    symtab: OptSymTab,
    path_set: Set[str],
    seen: Set[str],
    stack: List[Tuple[ast.AST, int]],
) -> bool:
    if isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
        return True
    if isinstance(cur, ast.Attribute):
        return _step_path_attr_node(cur, depth, path_set, stack)
    if isinstance(cur, ast.Call):
        return _step_path_call_node(cur, depth, path_set, stack)
    if isinstance(cur, ast.Name):
        return _step_path_name_node(cur, depth, symtab, path_set, seen, stack)
    return False


def _walk_path_like_receiver(
    expr: ast.AST, symtab: OptSymTab, path_set: Set[str], seen: Set[str]
) -> bool:
    stack: List[Tuple[ast.AST, int]] = [(expr, 0)]
    steps = 0
    while stack:
        cur, depth = stack.pop()
        steps += 1
        if (
            steps > _MAX_SYMTAB_NODES
            or depth > _MAX_SYMTAB_HOPS
            or _step_path_like_node(cur, depth, symtab, path_set, seen, stack)
        ):
            return True
    return False


def _is_path_like_receiver(
    expr: ast.AST, symtab: OptSymTab, path_set: Set[str], visited: Set[str]
) -> bool:
    """True se expr o una sua def in symtab coinvolge Path o Div (iterativo)."""
    return _walk_path_like_receiver(expr, symtab, path_set, set(visited))


def _step_alias_node(
    cur: ast.AST,
    depth: int,
    symtab: OptSymTab,
    alias_set: Set[str],
    seen: Set[str],
    stack: List[Tuple[ast.AST, int]],
) -> bool:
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


def _expr_references_alias(
    expr: ast.AST, symtab: OptSymTab, alias_set: Set[str], visited: Set[str]
) -> bool:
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


def _step_mut_fn_bound(
    bound: ast.AST, depth: int, spec: MutFnBindSpec, seen: Set[str], stack: List[Tuple[str, int]]
) -> bool:
    if isinstance(bound, ast.Attribute):
        al = bound.attr.lower()
        is_os_mut = (al in spec.os_mut_funcs or al == "open") and _expr_references_alias(
            bound.value, spec.symtab, spec.os_set, seen
        )
        is_sh_mut = al in spec.shutil_mut_funcs and _expr_references_alias(
            bound.value, spec.symtab, spec.sh_set, seen
        )
        return is_os_mut or is_sh_mut
    if isinstance(bound, ast.Name):
        stack.append((bound.id, depth + 1))
    return False


def symtab_binds_mut_fn(
    var_nm: str,
    symtab: OptSymTab,
    os_set: Set[str],
    sh_set: Set[str],
    os_mut_funcs: Sequence[str],
    shutil_mut_funcs: Sequence[str],
    visited: Set[str],
    os_mut_set: Optional[Set[str]] = None,
) -> bool:
    """True se var_nm punta a metodo/alias mutante di os/shutil (iterativo, fail-closed)."""
    if (os_mut_set and var_nm.lower() in os_mut_set) or not symtab:
        return bool(os_mut_set and var_nm.lower() in os_mut_set)
    spec = MutFnBindSpec(symtab, os_set, sh_set, os_mut_funcs, shutil_mut_funcs)
    seen, stack, steps = set(visited), [(var_nm, 0)], 0
    while stack:
        cur_nm, depth = stack.pop()
        steps += 1
        if (
            steps > _MAX_SYMTAB_NODES
            or depth > _MAX_SYMTAB_HOPS
            or (os_mut_set and cur_nm.lower() in os_mut_set)
        ):
            return True
        if cur_nm in seen:
            continue
        seen.add(cur_nm)
        if any(
            _step_mut_fn_bound(bound, depth, spec, seen, stack) for bound in symtab.get(cur_nm, ())
        ):
            return True
    return False


def _step_open_fn_node(
    expr: ast.AST,
    depth: int,
    spec: OpenFnWalkSpec,
    seen: Set[str],
    stack: List[Tuple[ast.AST, int]],
) -> bool:
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in _OPEN_FN_NAMES and _expr_references_alias(
            expr.value, spec.symtab, spec.io_set, seen
        )
    if isinstance(expr, ast.Name):
        if expr.id.lower() in spec.open_set:
            return True
        if spec.symtab and expr.id not in seen:
            seen.add(expr.id)
            stack.extend((b, depth + 1) for b in spec.symtab.get(expr.id, ()))
    return False


def _walk_open_fn_stack(
    start: ast.AST, symtab: OptSymTab, io_set: Set[str], open_set: Set[str]
) -> bool:
    spec = OpenFnWalkSpec(symtab, io_set, open_set)
    seen: Set[str] = set()
    stack: List[Tuple[ast.AST, int]] = [(start, 0)]
    steps = 0
    while stack:
        expr, depth = stack.pop()
        steps += 1
        if (
            steps > _MAX_SYMTAB_NODES
            or depth > _MAX_SYMTAB_HOPS
            or _step_open_fn_node(expr, depth, spec, seen, stack)
        ):
            return True
    return False


def symtab_binds_open_fn(
    node: ast.AST,
    symtab: OptSymTab,
    io_al: Sequence[str] | FrozenSet[str],
    open_al: Sequence[str] | FrozenSet[str],
) -> bool:
    """True se node risolve a open/open_code/FileIO di builtins/io/_io/codecs via alias o symtab."""
    start = node.func if isinstance(node, ast.Call) else node
    return _walk_open_fn_stack(
        start, symtab, _lower_set(io_al, _IO_MOD_NAMES), _lower_set(open_al, _OPEN_FN_NAMES)
    )


def is_benign_str_replace_call(
    node: ast.Call,
    base_nm: str,
    attr_nm: str,
    symtab: OptSymTab,
    os_aliases: Set[str],
    shutil_aliases: Set[str],
    path_aliases: Set[str],
) -> bool:
    """True solo per chiamate benigne str.replace(old, new[, count]) su oggetti non-Path/os."""
    if attr_nm.lower() != "replace" or not isinstance(node.func, ast.Attribute):
        return False
    mod_set = _lower_set(os_aliases, ("os", "nt", "posix", "shutil", "pathlib")) | _lower_set(
        shutil_aliases
    )
    recv = node.func.value
    recv_nm = (
        recv.id.lower()
        if isinstance(recv, ast.Name)
        else (recv.attr.lower() if isinstance(recv, ast.Attribute) else "")
    )
    if (
        base_nm.lower() in mod_set
        or recv_nm in mod_set
        or _expr_references_alias(recv, symtab, mod_set, set())
    ):
        return False
    if (
        node.keywords
        or any(isinstance(a, ast.Starred) for a in node.args)
        or not (2 <= len(node.args) <= 3)
    ):
        return False
    path_set = _lower_set(list(path_aliases), list(_PATH_LIKE_CALL_NAMES))
    return not _is_path_like_receiver(recv, symtab, path_set, set())


def _is_mod_receiver(node: ast.Call, base_low: str, mod_set: Set[str], symtab: OptSymTab) -> bool:
    return base_low in mod_set or (
        isinstance(node.func, ast.Attribute)
        and _expr_references_alias(node.func.value, symtab, mod_set, set())
    )


def _is_direct_mut_call(
    ctx: MutCallResolveContext, func_low: str, os_set: Set[str], sh_set: Set[str]
) -> bool:
    base_low = ctx.base_nm.lower()
    os_mut_set = _lower_set(ctx.os_mut_aliases)
    is_os = _is_mod_receiver(ctx.node, base_low, os_set, ctx.symtab) and (
        func_low in ctx.os_mut_funcs
    )
    is_sh = _is_mod_receiver(ctx.node, base_low, sh_set, ctx.symtab) and (
        func_low in ctx.shutil_mut_funcs
    )
    if is_os or is_sh:
        return True
    if ctx.attr_nm:
        return False
    return base_low in os_mut_set or symtab_binds_mut_fn(
        ctx.base_nm,
        ctx.symtab,
        os_set,
        sh_set,
        ctx.os_mut_funcs,
        ctx.shutil_mut_funcs,
        set(),
        os_mut_set=os_mut_set,
    )


def _has_shutil_copy_symtab_binding(node: ast.Call, sh_set: Set[str], symtab: OptSymTab) -> bool:
    if not (isinstance(node.func, ast.Name) and symtab):
        return False
    return any(
        isinstance(b, ast.Attribute)
        and b.attr.lower() in _SHUTIL_COPY_DST_FUNCS
        and _expr_references_alias(b.value, symtab, sh_set, set())
        for b in symtab.get(node.func.id, ())
    )


def _is_shutil_copy_callee(
    node: ast.Call, func_low: str, os_set: Set[str], sh_set: Set[str], symtab: OptSymTab
) -> bool:
    has_sh_bind = _has_shutil_copy_symtab_binding(node, sh_set, symtab)
    if func_low not in _SHUTIL_COPY_DST_FUNCS and not has_sh_bind:
        return False
    if isinstance(node.func, ast.Name) and symtab and node.func.id in symtab:
        return has_sh_bind
    if isinstance(node.func, ast.Attribute):
        return _expr_references_alias(node.func.value, symtab, sh_set | os_set, set())
    return True


def _resolve_shutil_copy_dst_targets(
    node: ast.Call, func_low: str, os_set: Set[str], sh_set: Set[str], symtab: OptSymTab
) -> Optional[List[ast.AST]]:
    """Per shutil.copy/copy2/copyfile/copytree valida solo dst, mai src read-only."""
    if not _is_shutil_copy_callee(node, func_low, os_set, sh_set, symtab):
        return None
    dst_args: List[ast.AST] = [node.args[1]] if len(node.args) >= 2 else []
    dst_args.extend(a for a in node.args if isinstance(a, ast.Starred))
    dst_args.extend(
        kw.value
        for kw in node.keywords
        if kw.arg is None or kw.arg in ("dst", "target", "extract_dir")
    )
    return dst_args or None


def resolve_shutil_copy_src_targets(
    node: ast.Call,
    func_low: str,
    os_aliases: Sequence[str],
    shutil_aliases: Sequence[str],
    symtab: OptSymTab,
) -> List[ast.AST]:
    """Estrae i target src di shutil.copy* per il controllo EX-06 read-only."""
    os_set = _lower_set(os_aliases, ("os", "nt", "posix"))
    sh_set = _lower_set(shutil_aliases, ("shutil",))
    if func_low not in _SHUTIL_COPY_DST_FUNCS and not _has_shutil_copy_symtab_binding(
        node, sh_set, symtab
    ):
        return []
    if isinstance(node.func, ast.Attribute) and not _expr_references_alias(
        node.func.value, symtab, sh_set | os_set, set()
    ):
        return []
    src_args: List[ast.AST] = [node.args[0]] if node.args else []
    src_args.extend(a for a in node.args[1:] if isinstance(a, ast.Starred))
    src_args.extend(
        kw.value for kw in node.keywords if kw.arg is None or kw.arg in ("src", "srcfile")
    )
    return src_args


def resolve_call_mutation_targets_ctx(ctx: MutCallResolveContext) -> Optional[List[ast.AST]]:
    """Risolve alias os/shutil/mutazioni dirette, copy* dst-only e .replace prima di Path/IO."""
    func_low, base_low = (ctx.attr_nm or ctx.base_nm).lower(), ctx.base_nm.lower()
    os_set = _lower_set(ctx.os_aliases, ("os", "nt", "posix"))
    sh_set = _lower_set(ctx.shutil_aliases, ("shutil",))
    if func_low == "open" and _is_mod_receiver(ctx.node, base_low, os_set, ctx.symtab):
        return ctx.call_path_args_fn(ctx.node, 1, ("path",))
    if (
        copy_dst := _resolve_shutil_copy_dst_targets(ctx.node, func_low, os_set, sh_set, ctx.symtab)
    ) is not None:
        return copy_dst
    if _is_direct_mut_call(ctx, func_low, os_set, sh_set):
        return ctx.call_path_args_fn(
            ctx.node, 2, ("path", "src", "dst", "filename", "extract_dir", "command")
        )
    if ctx.attr_nm and func_low == "replace":
        path_set = _lower_set(ctx.path_aliases, tuple(_PATH_CLS_NAMES))
        return (
            []
            if is_benign_str_replace_call(
                ctx.node, ctx.base_nm, ctx.attr_nm, ctx.symtab, os_set, sh_set, path_set
            )
            else ctx.path_method_targets_fn(ctx.node, "replace")
        )
    return None


def _expr_binds_fn(
    expr: ast.AST,
    symtab: SymTab,
    direct_fns: Set[str],
    mod_aliases: Set[str],
    mod_attrs: Set[str],
    visited: Optional[Set[str]] = None,
) -> bool:
    """Verifica se expr risolve a una funzione diretta o attributo di modulo pericoloso."""
    vis: Set[str] = set(visited) if visited is not None else set()
    stack: List[ast.AST] = [expr]
    steps = 0
    while stack:
        steps += 1
        if steps > _MAX_SYMTAB_NODES:
            return True
        cur = stack.pop()
        if (
            isinstance(cur, ast.Attribute)
            and cur.attr.lower() in mod_attrs
            and _expr_references_alias(cur.value, symtab, mod_aliases, set())
        ):
            return True
        if isinstance(cur, ast.Name) and cur.id.lower() in direct_fns:
            return True
        if isinstance(cur, ast.Name) and cur.id not in vis:
            vis.add(cur.id)
            stack.extend(symtab.get(cur.id, ()))
    return False


def _call_literal_str(node: Optional[ast.AST]) -> Optional[str]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _extract_mode_kw_or_pos(node: ast.Call, mode_idx: int, default: str = "r") -> str:
    if any(isinstance(a, ast.Starred) for a in node.args) or any(
        kw.arg is None for kw in node.keywords
    ):
        return "__dynamic__"
    fallback = node.args[mode_idx] if len(node.args) > mode_idx else None
    mode_nd = next((kw.value for kw in node.keywords if kw.arg == "mode"), fallback)
    if mode_nd is None:
        return default
    lit = _call_literal_str(mode_nd)
    return lit if lit is not None else "__dynamic__"


def _extract_arg_or_kw(
    node: ast.Call, pos_idx: int, kw_names: Tuple[str, ...]
) -> Optional[ast.AST]:
    if len(node.args) > pos_idx:
        return node.args[pos_idx]
    return next((kw.value for kw in node.keywords if kw.arg in kw_names), None)


def _resolve_archive_ctor_call(
    expr: ast.AST, symtab: SymTab, ctx: Dict[str, Set[str]], visited: Optional[Set[str]] = None
) -> Optional[Tuple[str, ast.Call]]:
    """Identifica se expr e o risolve a una chiamata zipfile.ZipFile o tarfile.open/TarFile."""
    vis: Set[str] = set(visited) if visited is not None else set()
    stack: List[ast.AST] = [expr]
    steps = 0
    while stack and steps < _MAX_SYMTAB_NODES:
        steps += 1
        cur = stack.pop()
        if isinstance(cur, ast.Call):
            if _expr_binds_fn(cur.func, symtab, ctx["zip_clss"], ctx["zip_mods"], {"zipfile"}):
                return "zip", cur
            if _expr_binds_fn(
                cur.func, symtab, ctx["tar_fns"], ctx["tar_mods"], {"open", "tarfile"}
            ):
                return "tar", cur
        elif isinstance(cur, ast.Name) and cur.id not in vis:
            vis.add(cur.id)
            stack.extend(symtab.get(cur.id, ()))
    return None


def is_archive_ctor_call(node: ast.Call, symtab: SymTab, ctx: Dict[str, Set[str]]) -> bool:
    """True se node chiama zipfile.ZipFile o tarfile.open/TarFile (anche tramite alias)."""
    return _resolve_archive_ctor_call(node, symtab, ctx) is not None


def _is_tar_readonly_mode(mode: str) -> bool:
    m = mode.strip().lower()
    return m == "r" or m.startswith(_ARCHIVE_READONLY_TAR_PREFIX)


def _deny_sink(reason: str) -> Dict[str, Any]:
    """Costruisce il payload canonico di blocco per sink Python AST pericolosi."""
    return {"decision": "deny", "reason_code": "DANGEROUS_PYTHON_SINK", "reason": reason}


def _check_archive_ctor_write(
    kind: str, call_n: ast.Call, classify_target_fn: ClassifyFn
) -> Optional[Dict[str, Any]]:
    mode = _extract_mode_kw_or_pos(call_n, 1, "r")
    is_ro = (mode.strip().lower() == "r") if kind == "zip" else _is_tar_readonly_mode(mode)
    if is_ro:
        return None
    tgt = _extract_arg_or_kw(call_n, 0, ("file", "name"))
    if tgt is not None:
        return classify_target_fn(tgt)
    return _deny_sink(f"Python AST guard: {kind} write without resolvable path is forbidden.")


def _check_archive_method_call(
    node: ast.Call,
    func_low: str,
    symtab: SymTab,
    ctx: Dict[str, Set[str]],
    classify_target_fn: ClassifyFn,
) -> Optional[Dict[str, Any]]:
    if not isinstance(node.func, ast.Attribute):
        return None
    recv_ctor = _resolve_archive_ctor_call(node.func.value, symtab, ctx)
    if recv_ctor is None:
        return None
    if func_low == "extract":
        dest = _extract_arg_or_kw(node, 1, ("path",)) or ast.Constant(value=".")
        return classify_target_fn(dest)
    arch_tgt = _extract_arg_or_kw(recv_ctor[1], 0, ("file", "name"))
    return classify_target_fn(arch_tgt) if arch_tgt is not None else None


def _check_archive_sink_call(
    node: ast.Call,
    func_low: str,
    attr_nm: str,
    symtab: SymTab,
    ctx: Dict[str, Set[str]],
    classify_target_fn: ClassifyFn,
) -> Optional[Dict[str, Any]]:
    """Valida ZipFile/tarfile write/extract contro path protetti e target non-staged."""
    if (ctor := _resolve_archive_ctor_call(node, symtab, ctx)) is not None:
        return _check_archive_ctor_write(ctor[0], ctor[1], classify_target_fn)
    if not attr_nm:
        return None
    if func_low == "extractall":
        dest = _extract_arg_or_kw(node, 0, ("path",)) or ast.Constant(value=".")
        return classify_target_fn(dest)
    if func_low in ("extract", "write", "writestr", "add"):
        return _check_archive_method_call(node, func_low, symtab, ctx, classify_target_fn)
    return None


__all__ = [
    "MutCallResolveContext",
    "MutFnBindSpec",
    "OpenFnWalkSpec",
    "_ARCHIVE_READONLY_TAR_PREFIX",
    "_ENV_VAR_NAMES",
    "_IO_MOD_NAMES",
    "_MAX_SYMTAB_HOPS",
    "_MAX_SYMTAB_NODES",
    "_OPEN_FN_NAMES",
    "_OS_DIRECT_MUT_NAMES",
    "_PATH_CLS_NAMES",
    "_PATH_LIKE_CALL_NAMES",
    "_SHUTIL_COPY_DST_FUNCS",
    "_SHUTIL_DIRECT_MUT_NAMES",
    "_STR_RETURNING_CALLS",
    "_STR_RETURNING_PATH_ATTRS",
    "collect_ast_extra_aliases",
    "is_archive_ctor_call",
    "is_benign_str_replace_call",
    "resolve_call_mutation_targets_ctx",
    "resolve_shutil_copy_src_targets",
    "symtab_binds_mut_fn",
    "symtab_binds_open_fn",
]
