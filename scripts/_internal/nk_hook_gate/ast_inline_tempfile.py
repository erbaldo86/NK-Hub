# [ROLE]: Pure-stdlib AST tempfile context tracking and read-only target extraction helpers.
"""Helper AST pure-stdlib (-I -S) per contesto tempfile, target Path/open e audit EX-06."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import (
    _PATH_CLS_NAMES,
    _get_call_name,
    _is_readonly_mode_str,
    _lower_set,
    symtab_binds_open_fn,
)
from _internal.nk_hook_gate.constants import _PROD_DIR_PREFIXES
from _internal.nk_hook_gate.path_safety import _cmd_mentions_protected_local_appdata
from _internal.nk_hook_gate.shell_redaction import (
    collect_resolved_ast_hints,
    has_unsafe_dynamic_ast,
    resolve_ast_literals,
)
from _internal.nk_hook_gate.turbo_policy_guard import is_sensitive_read_target

SymTab = Dict[str, List[ast.AST]]
OptSymTab = Optional[SymTab]
TempCtx = Tuple[Set[str], Set[str], Set[str]]

_PATH_TARGET_ARG_METHODS = frozenset(
    "replace rename symlink_to hardlink_to link_to copy copy_into move move_into".split()
)
_TEMP_DIR_FNS = frozenset(("gettempdir", "mkdtemp", "gettempdirb"))


def _literal_str_from_node(node: ast.AST) -> Optional[str]:
    """Estrae una stringa letterale costante o un argomento Path('...')."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Call):
        _, attr = _get_call_name(node)
        target_nm = attr or (node.func.id if isinstance(node.func, ast.Name) else "")
        if target_nm.lower() in ("path", "posixpath", "windowspath", "purepath") and node.args:
            return _literal_str_from_node(node.args[0])
    return None


def _call_path_args(node: ast.Call, pos_limit: int, kw_names: Tuple[str, ...]) -> List[ast.AST]:
    return list(node.args[:pos_limit]) + [
        kw.value for kw in node.keywords if kw.arg is None or kw.arg in kw_names
    ]


def _open_mode_from_call(node: ast.Call, mode_idx: int = 1) -> str:
    if any(isinstance(a, ast.Starred) for a in node.args) or any(
        kw.arg is None for kw in node.keywords
    ):
        return "__dynamic__"
    mode_val = _literal_str_from_node(node.args[mode_idx]) if len(node.args) > mode_idx else "r"
    if len(node.args) > mode_idx and mode_val is None:
        return "__dynamic__"
    for kw in node.keywords:
        if kw.arg == "mode":
            return (
                lit_m if (lit_m := _literal_str_from_node(kw.value)) is not None else "__dynamic__"
            )
    return mode_val or "r"


def _is_unbound_path_cls(
    expr: ast.AST, symtab: OptSymTab, path_set: Set[str], visited: Set[str]
) -> bool:
    if isinstance(expr, ast.Name):
        if expr.id.lower() in path_set:
            return True
        if symtab and expr.id not in visited:
            nxt = visited | {expr.id}
            return any(
                _is_unbound_path_cls(b, symtab, path_set, nxt) for b in symtab.get(expr.id, ())
            )
        return False
    return (
        isinstance(expr, ast.Attribute)
        and not isinstance(expr.value, ast.Call)
        and expr.attr.lower() in path_set
    )


def _is_unbound_path_call(node: ast.Call, path_set: Optional[Set[str]], symtab: OptSymTab) -> bool:
    eff_paths = path_set if path_set is not None else set(_PATH_CLS_NAMES)
    return isinstance(node.func, ast.Attribute) and _is_unbound_path_cls(
        node.func.value, symtab, eff_paths, set()
    )


def _unbound_path_open_targets(node: ast.Call, include_readonly: bool = False) -> List[ast.AST]:
    attr_owner = [node.func.value] if isinstance(node.func, ast.Attribute) else []
    if not include_readonly and _is_readonly_mode_str(_open_mode_from_call(node, 1)):
        return []
    return _call_path_args(node, 1, ("file", "self")) or attr_owner


def _path_open_targets(
    node: ast.Call,
    path_set: Optional[Set[str]] = None,
    symtab: OptSymTab = None,
    include_readonly: bool = False,
) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_open_targets(node, include_readonly=include_readonly)
    if not include_readonly and _is_readonly_mode_str(_open_mode_from_call(node, 0)):
        return []
    return [node.func.value] if isinstance(node.func, ast.Attribute) else []


def _unbound_path_method_targets(node: ast.Call, func_low: str) -> List[ast.AST]:
    if func_low in _PATH_TARGET_ARG_METHODS:
        args = _call_path_args(node, 2, ("target", "target_dir", "src", "dst"))
    else:
        args = _call_path_args(node, 1, ("self", "path"))
    return args or ([node.func.value] if isinstance(node.func, ast.Attribute) else [])


def _path_method_targets(
    node: ast.Call,
    func_low: str,
    path_set: Optional[Set[str]] = None,
    symtab: OptSymTab = None,
) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_method_targets(node, func_low)
    owner = [node.func.value] if isinstance(node.func, ast.Attribute) else []
    extra = (
        _call_path_args(node, 1, ("target", "target_dir"))
        if func_low in _PATH_TARGET_ARG_METHODS
        else []
    )
    return owner + extra


def _is_strict_io_kind(expr: ast.AST, symtab: OptSymTab, visited: Set[str]) -> bool:
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in ("open_code", "fileio")
    if isinstance(expr, ast.Name):
        if expr.id.lower() in ("open_code", "fileio"):
            return True
        if symtab and expr.id not in visited:
            nxt = visited | {expr.id}
            return any(_is_strict_io_kind(b, symtab, nxt) for b in symtab.get(expr.id, ()))
    return False


def _resolve_open_io_targets(
    node: ast.Call, symtab: OptSymTab, include_readonly: bool = False
) -> List[ast.AST]:
    if (
        not include_readonly
        and not _is_strict_io_kind(node.func, symtab, set())
        and _is_readonly_mode_str(_open_mode_from_call(node, 1))
    ):
        return []
    return _call_path_args(node, 1, ("file", "filename", "path"))


def _is_anchored_staging_hint(hn: str) -> bool:
    if ".." in hn or (not hn.startswith((".staging/", "./.staging/")) and "/.staging/" not in hn):
        return False
    return not any(bad in hn.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES)


def _record_tempfile_import(node: ast.Import, t_mods: Set[str], shad: Set[str]) -> None:
    for alias in node.names:
        bound = (alias.asname or alias.name.split(".")[0]).lower()
        target = t_mods if alias.name.lower() == "tempfile" else shad
        target.add(bound)


def _record_tempfile_import_from(node: ast.ImportFrom, t_fns: Set[str], shad: Set[str]) -> None:
    mod = (node.module or "").lower()
    for alias in node.names:
        bound = (alias.asname or alias.name).lower()
        is_temp_fn = mod == "tempfile" and alias.name.lower() in _TEMP_DIR_FNS
        (t_fns if is_temp_fn else shad).add(bound)


def _collect_tempfile_ctx(tree: ast.AST, symtab: SymTab) -> TempCtx:
    """Raccoglie alias tempfile/gettempdir/mkdtemp e nomi ombreggiati dallo scope."""
    t_mods, t_fns, shad = {"tempfile"}, set(_TEMP_DIR_FNS), {k.lower() for k in symtab}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            shad.add(node.name.lower())
        elif isinstance(node, ast.Import):
            _record_tempfile_import(node, t_mods, shad)
        elif isinstance(node, ast.ImportFrom):
            _record_tempfile_import_from(node, t_fns, shad)
    return t_mods, t_fns, shad


def _is_os_environ_subscript(sub: ast.AST) -> bool:
    if not (
        isinstance(sub, ast.Subscript)
        and isinstance(sub.slice, ast.Constant)
        and isinstance(sub.slice.value, str)
        and sub.slice.value.upper() in ("TEMP", "TMP")
    ):
        return False
    val = sub.value
    return (
        isinstance(val, ast.Attribute)
        and val.attr.lower() == "environ"
        and isinstance(val.value, ast.Name)
        and val.value.id.lower() in ("os", "nt", "posix")
    )


def _is_os_getenv_or_environ_get(sub: ast.Call) -> bool:
    fn = sub.func
    if not (
        isinstance(fn, ast.Attribute)
        and bool(sub.args)
        and (_literal_str_from_node(sub.args[0]) or "").upper() in ("TEMP", "TMP")
    ):
        return False
    if (
        isinstance(fn.value, ast.Name)
        and fn.value.id.lower() in ("os", "nt", "posix")
        and fn.attr.lower() == "getenv"
    ):
        return True
    return (
        fn.attr.lower() == "get"
        and isinstance(fn.value, ast.Attribute)
        and fn.value.attr.lower() == "environ"
    )


def _is_os_environ_temp_expr(sub: ast.AST) -> bool:
    return _is_os_environ_subscript(sub) or (
        isinstance(sub, ast.Call) and _is_os_getenv_or_environ_get(sub)
    )


def _is_unshadowed_temp_call(
    sub: ast.AST, t_mods: Set[str], t_fns: Set[str], shad: Set[str]
) -> bool:
    if _is_os_environ_temp_expr(sub):
        return True
    if not isinstance(sub, ast.Call):
        return False
    fn = sub.func
    if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
        m = fn.value.id.lower()
        return m in t_mods and m not in shad and fn.attr.lower() in _TEMP_DIR_FNS
    return isinstance(fn, ast.Name) and (fn_l := fn.id.lower()) in t_fns and fn_l not in shad


def _is_anchored_staging_const(sub: ast.AST) -> bool:
    return (
        isinstance(sub, ast.Constant)
        and isinstance(sub.value, str)
        and _is_anchored_staging_hint(sub.value.replace("\\", "/").lower())
    )


_PATH_DECOMP_ATTRS = frozenset(
    ("parts", "name", "stem", "suffix", "suffixes", "anchor", "drive", "root")
)


_MOD_ATTR_RECEIVERS = frozenset(("os", "nt", "posix", "pathlib", "tempfile"))
_SAFE_ANCHOR_CALL_NAMES = frozenset(("path", "purepath", "posixpath", "windowspath", "join"))


def _is_allowed_anchor_call(
    node: ast.Call, t_mods: Set[str], t_fns: Set[str], shad: Set[str]
) -> bool:
    if _is_unshadowed_temp_call(node, t_mods, t_fns, shad):
        return True
    base_nm, attr_nm = _get_call_name(node)
    fn_low = (attr_nm or base_nm).lower()
    return fn_low in _SAFE_ANCHOR_CALL_NAMES and not any(
        isinstance(a, ast.Starred) for a in node.args
    )


def _is_safe_rel_lit_str(raw: str, *, allow_leading_slash: bool) -> bool:
    norm = raw.replace("\\", "/")
    if ":" in norm or ".." in norm.split("/"):
        return False
    return allow_leading_slash or not norm.startswith("/")


def _is_safe_rel_rhs(
    rhs: ast.AST, symtab: OptSymTab, t_ctx: TempCtx, *, allow_leading_slash: bool
) -> bool:
    t_mods, t_fns, shad = t_ctx
    if any(
        isinstance(s, (ast.BoolOp, ast.IfExp, ast.Starred))
        or (isinstance(s, ast.Attribute) and s.attr in _PATH_DECOMP_ATTRS)
        or (isinstance(s, ast.Call) and not _is_allowed_anchor_call(s, t_mods, t_fns, shad))
        for s in ast.walk(rhs)
    ):
        return False
    if symtab is not None and _has_partially_unresolved_branch(rhs, symtab):
        return False
    lits = (
        resolve_ast_literals(rhs, symtab)
        if symtab is not None
        else ([lit] if (lit := _literal_str_from_node(rhs)) is not None else [])
    )
    return bool(lits) and all(
        _is_safe_rel_lit_str(s, allow_leading_slash=allow_leading_slash) for s in lits
    )


def _is_anchored_call_expr(
    node: ast.Call, symtab: OptSymTab, t_ctx: TempCtx, visited: Set[str]
) -> bool:
    t_mods, t_fns, shad = t_ctx
    if _is_unshadowed_temp_call(node, t_mods, t_fns, shad):
        return True
    if not _is_allowed_anchor_call(node, t_mods, t_fns, shad) or not node.args:
        return False
    return _has_real_staging_or_tempfile_expr(node.args[0], symtab, t_ctx, visited) and all(
        _is_safe_rel_rhs(arg, symtab, t_ctx, allow_leading_slash=False) for arg in node.args[1:]
    )


def _is_anchored_joined_str(
    node: ast.JoinedStr, symtab: OptSymTab, t_ctx: TempCtx, visited: Set[str]
) -> bool:
    if not node.values or any(
        isinstance(v, ast.FormattedValue) and v.format_spec is not None for v in node.values
    ):
        return False
    first = (
        node.values[0].value if isinstance(node.values[0], ast.FormattedValue) else node.values[0]
    )
    if not _has_real_staging_or_tempfile_expr(first, symtab, t_ctx, visited):
        return False
    return all(
        _is_safe_rel_rhs(
            v.value if isinstance(v, ast.FormattedValue) else v,
            symtab,
            t_ctx,
            allow_leading_slash=True,
        )
        for v in node.values[1:]
    )


def _all_symtab_binds_anchored(
    name: str, symtab: OptSymTab, t_ctx: TempCtx, visited: Set[str]
) -> bool:
    if not symtab or name in visited:
        return False
    binds = symtab.get(name, ())
    if not binds or len(binds) > 4:
        return False
    nxt = visited | {name}
    return all(_has_real_staging_or_tempfile_expr(b, symtab, t_ctx, nxt) for b in binds)


def _has_real_staging_or_tempfile_expr(
    node: ast.AST, symtab: OptSymTab, temp_ctx: Optional[TempCtx], visited: Set[str]
) -> bool:
    t_ctx: TempCtx = (
        temp_ctx
        if temp_ctx is not None
        else ({"tempfile"}, set(_TEMP_DIR_FNS), {k.lower() for k in (symtab or {})})
    )
    if _is_anchored_staging_const(node) or _is_unshadowed_temp_call(node, *t_ctx):
        return True
    if isinstance(node, ast.Call):
        return _is_anchored_call_expr(node, symtab, t_ctx, visited)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        allow_sl = isinstance(node.op, ast.Add)
        return _has_real_staging_or_tempfile_expr(
            node.left, symtab, t_ctx, visited
        ) and _is_safe_rel_rhs(node.right, symtab, t_ctx, allow_leading_slash=allow_sl)
    if isinstance(node, ast.JoinedStr):
        return _is_anchored_joined_str(node, symtab, t_ctx, visited)
    if isinstance(node, ast.Name):
        return _all_symtab_binds_anchored(node.id, symtab, t_ctx, visited)
    return False


def _is_write_only_open_mode(mode_str: Optional[str]) -> bool:
    if not mode_str or mode_str == "__dynamic__":
        return False
    low = mode_str.lower()
    return set(low).issubset({"w", "a", "x", "b", "t"}) and any(ch in low for ch in ("w", "a", "x"))


def _symtab_attr_readonly_targets(node: ast.Call, symtab: SymTab) -> List[ast.AST]:
    if not (isinstance(node.func, ast.Name) and symtab):
        return []
    targets: List[ast.AST] = []
    vis: Set[str] = set()
    stack: List[str] = [node.func.id]
    steps = 0
    while stack and steps < 256:
        steps += 1
        cur = stack.pop()
        if cur in vis:
            continue
        vis.add(cur)
        for b in symtab.get(cur, ()):
            if isinstance(b, ast.Attribute) and b.attr.lower() in (
                "open",
                "read_text",
                "read_bytes",
            ):
                targets.append(b.value)
            elif isinstance(b, ast.Name) and b.id not in vis:
                stack.append(b.id)
    return targets


def _extract_open_readonly_targets(node: ast.Call, symtab: SymTab) -> List[ast.AST]:
    if _is_write_only_open_mode(_open_mode_from_call(node, 1)):
        return []
    return _resolve_open_io_targets(node, symtab, include_readonly=True)


def _extract_path_open_readonly_targets(
    node: ast.Call, path_set: Set[str], symtab: SymTab
) -> List[ast.AST]:
    m_idx = 1 if _is_unbound_path_call(node, path_set, symtab) else 0
    if _is_write_only_open_mode(_open_mode_from_call(node, m_idx)):
        return []
    return _path_open_targets(node, path_set, symtab, include_readonly=True)


def _extract_path_read_method_targets(
    node: ast.Call, func_low: str, path_set: Set[str], symtab: SymTab
) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_method_targets(node, func_low)
    return [node.func.value] if isinstance(node.func, ast.Attribute) else []


def _extract_call_readonly_targets(
    node: ast.Call,
    base_nm: str,
    attr_nm: str,
    symtab: SymTab,
    os_al: Sequence[str],
    path_al: Sequence[str],
    io_al: Sequence[str],
    open_al: Sequence[str],
) -> List[ast.AST]:
    """Estrae i target di chiamate read-only open/Path.open/read_text/read_bytes per EX-06."""
    if symtab_binds_open_fn(node, symtab, io_al, open_al):
        return _extract_open_readonly_targets(node, symtab)
    if not attr_nm:
        return _symtab_attr_readonly_targets(node, symtab)
    path_set = _lower_set(path_al, tuple(_PATH_CLS_NAMES))
    func_low = attr_nm.lower()
    if func_low == "open" and base_nm.lower() not in _lower_set(
        os_al, ("os", "nt", "posix", "tarfile")
    ):
        return _extract_path_open_readonly_targets(node, path_set, symtab)
    if func_low in ("read_text", "read_bytes"):
        return _extract_path_read_method_targets(node, func_low, path_set, symtab)
    return _symtab_attr_readonly_targets(node, symtab)


def _joined_hints_sensitive(hints: List[str], project_root: Path) -> bool:
    joined = " ".join(h.replace("\\", "/").lower() for h in hints)
    if any(is_sensitive_read_target(h, project_root) for h in hints) or (
        _cmd_mentions_protected_local_appdata(joined)
    ):
        return True
    if "localappdata" in joined and ("nk_hub" in joined or "nk_holdout" in joined):
        return True
    if ".gemini" in joined and ("config" in joined or "settings.json" in joined):
        return True
    return any(
        tok in joined
        for tok in ("oracle_holdout", "tests_holdout_lock.json", "oracle_lock_holdout.json")
    )


def _is_allowed_dynamic_ro_expr(
    tgt: ast.AST, project_root: Path, symtab: SymTab, temp_ctx: Optional[TempCtx]
) -> bool:
    if has_unsafe_dynamic_ast(tgt, symtab) or not _has_real_staging_or_tempfile_expr(
        tgt, symtab, temp_ctx, set()
    ):
        return False
    return not _joined_hints_sensitive(collect_resolved_ast_hints(tgt, symtab), project_root)


def _is_name_partially_unresolved(name: str, symtab: SymTab, visited: Set[str], depth: int) -> bool:
    if name not in symtab or name in visited:
        return False
    binds = symtab[name]
    if depth >= 4 or len(binds) > 4:
        return True
    nxt = visited | {name}
    return any(
        not resolve_ast_literals(b, symtab)
        or _has_partially_unresolved_branch(b, symtab, nxt, depth + 1)
        for b in binds
    )


def _is_subnode_partially_unresolved(
    sub: ast.AST, symtab: SymTab, visited: Set[str], depth: int
) -> bool:
    if isinstance(sub, ast.IfExp):
        branches = (sub.body, sub.orelse)
        return depth >= 4 or any(
            not resolve_ast_literals(br, symtab)
            or _has_partially_unresolved_branch(br, symtab, visited, depth + 1)
            for br in branches
        )
    if isinstance(sub, ast.BoolOp):
        return depth >= 4 or any(not resolve_ast_literals(v, symtab) for v in sub.values)
    if isinstance(sub, ast.Subscript) and isinstance(sub.value, (ast.Tuple, ast.List)):
        return len(sub.value.elts) > 4 or any(
            not resolve_ast_literals(e, symtab) for e in sub.value.elts
        )
    return isinstance(sub, ast.Name) and _is_name_partially_unresolved(
        sub.id, symtab, visited, depth
    )


def _has_partially_unresolved_branch(
    tgt: ast.AST, symtab: SymTab, visited: Optional[Set[str]] = None, depth: int = 0
) -> bool:
    if depth >= 4:
        return True
    vis = visited if visited is not None else set()
    return any(_is_subnode_partially_unresolved(sub, symtab, vis, depth) for sub in ast.walk(tgt))


def _resolve_ast_base_cand(tgt: ast.AST, symtab: OptSymTab) -> List[str]:
    if symtab is not None:
        if _has_partially_unresolved_branch(tgt, symtab):
            return []
        return resolve_ast_literals(tgt, symtab)
    lit = _literal_str_from_node(tgt)
    return [lit] if lit is not None else []


def _check_readonly_ast_target(
    tgt: ast.AST, project_root: Path, symtab: SymTab, temp_ctx: Optional[TempCtx] = None
) -> Optional[Dict[str, Any]]:
    lits = _resolve_ast_base_cand(tgt, symtab)
    if not lits:
        if _is_allowed_dynamic_ro_expr(tgt, project_root, symtab, temp_ctx):
            return None
        return {
            "decision": "deny",
            "reason_code": "EX06_READ_DENIED",
            "reason": (
                "Python AST guard: unresolved dynamic read target in "
                "open/read_text/read_bytes is denied fail-closed (D11)."
            ),
        }
    for lit in lits:
        if is_sensitive_read_target(lit, project_root):
            return {
                "decision": "deny",
                "reason_code": "EX06_READ_DENIED",
                "reason": (
                    f"Python AST guard: read access to sensitive target ({lit}) is denied (EX-06)."
                ),
            }
    return None


__all__ = [
    "OptSymTab",
    "SymTab",
    "TempCtx",
    "_PATH_TARGET_ARG_METHODS",
    "_TEMP_DIR_FNS",
    "_call_path_args",
    "_check_readonly_ast_target",
    "_collect_tempfile_ctx",
    "_extract_call_readonly_targets",
    "_has_real_staging_or_tempfile_expr",
    "_is_allowed_dynamic_ro_expr",
    "_is_anchored_staging_hint",
    "_is_os_environ_subscript",
    "_is_os_environ_temp_expr",
    "_is_os_getenv_or_environ_get",
    "_is_strict_io_kind",
    "_is_unbound_path_call",
    "_is_unbound_path_cls",
    "_is_unshadowed_temp_call",
    "_is_write_only_open_mode",
    "_joined_hints_sensitive",
    "_literal_str_from_node",
    "_open_mode_from_call",
    "_path_method_targets",
    "_path_open_targets",
    "_resolve_ast_base_cand",
    "_resolve_open_io_targets",
    "_symtab_attr_readonly_targets",
    "_unbound_path_method_targets",
    "_unbound_path_open_targets",
]
