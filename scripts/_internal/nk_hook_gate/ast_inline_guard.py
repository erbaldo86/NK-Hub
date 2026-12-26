# [ROLE]: Facade for inline Python -c and Temp/scratch script AST mutation and escape guards.
"""
Guardia AST pure-stdlib per inline python -c e script in scratch/Temp (EX-01/EX-03/EX-06/Carbon P0).
"""

from __future__ import annotations

import ast
import tokenize
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate import (  # noqa: F401
    _PY_ARG_FLAGS,
    _PY_C_FLAG_RE,
    _PY_VERBS,
    _consume_py_c_flag,
    _norm_py_verb,
    expand_temp_env_vars,
    extract_python_inline_c_payloads,
)
from _internal.nk_hook_gate.ast_alias_guard import (  # noqa: F401
    _PATH_CLS_NAMES,
    _collect_string_hints,
    _get_call_name,
    _is_gov_key_str,
    _is_readonly_mode_str,
    _lower_set,
    build_with_symtab,
    check_csrf_env_read_or_dump,
    check_dangerous_sink_call,
    check_dunder_escape_attr,
    check_inline_env_tamper,
    collect_ast_extra_aliases,
    collect_ast_import_aliases,
    collect_sink_aliases,
    collect_sqlite_aliases,
    is_archive_ctor_call,
    is_benign_str_replace_call,
    resolve_call_mutation_targets_v4,
    symtab_binds_open_fn,
)
from _internal.nk_hook_gate.ast_inline_call_targets import (  # noqa: F401
    _INLINE_2PC_FUNCS,
    _PROTECTED_HINTS,
    CallAliasBundle,
    CallMutationContext,
    FallbackTargetContext,
    SingleCallInspectContext,
    _bound_path_attr_targets,
    _check_inline_2pc_call,
    _classify_ast_target_node,
    _classify_dynamic_ast_hints,
    _deny_ast_lits_lane_if_needed,
    _deny_disallowed_ast_literal,
    _deny_dynamic_hint_rule,
    _extract_attr_fallback_targets,
    _extract_sqlite_or_shutil_targets,
    _has_protected_non_staged_hint,
    _is_2pc_call_match,
    _is_blocked_appdata_or_locale,
    _is_cabina_or_allowed_write,
    _is_non_staged_target_allowed,
    _is_path_mut_or_arg_copy,
    _is_target_write_allowed,
    _match_bound_path_binding,
    _normalize_sqlite_connect_args,
    _resolve_bound_path_method_targets,
    extract_call_mutation_targets_ctx,
    extract_fallback_mutation_targets_ctx,
    inspect_single_call_node_ctx,
)
from _internal.nk_hook_gate.ast_inline_escape import (  # noqa: F401
    _BLOCKED_IMPORT_NAMES,
    _BLOCKED_REFLECT_ATTRS,
    _BLOCKED_REFLECT_NAMES,
    _BLOCKED_SHARED_ATTRS,
    _CHDIR_FUNCS,
    _OS_MUTATION_FUNCS,
    _PATH_MUTATION_METHODS,
    _SAFE_WILDCARD_MODULES,
    _SENSITIVE_CALLABLE_ATTRS,
    _SHUTIL_MUTATION_FUNCS,
    _check_indirect_callable_escape,
    _check_inline_chdir_or_reflect_tree,
    _check_inline_post_ast,
    _collect_class_scope_assign_vals,
    _collect_sens_alias_names,
    _direct_usage_node_ids,
    _is_private_attr_or_import,
    _iter_class_scope_nodes,
    _node_is_indirect_callable_escape,
    _node_violates_chdir_or_reflect,
    _node_violates_inline_escape,
    _propagate_name_aliases,
)
from _internal.nk_hook_gate.ast_inline_tempfile import (  # noqa: F401
    _PATH_TARGET_ARG_METHODS,
    _call_path_args,
    _check_readonly_ast_target,
    _collect_tempfile_ctx,
    _extract_call_readonly_targets,
    _has_real_staging_or_tempfile_expr,
    _is_allowed_dynamic_ro_expr,
    _is_anchored_staging_hint,
    _is_os_environ_subscript,
    _is_os_environ_temp_expr,
    _is_os_getenv_or_environ_get,
    _is_strict_io_kind,
    _is_unbound_path_call,
    _is_unbound_path_cls,
    _is_unshadowed_temp_call,
    _is_write_only_open_mode,
    _joined_hints_sensitive,
    _literal_str_from_node,
    _open_mode_from_call,
    _path_method_targets,
    _path_open_targets,
    _resolve_ast_base_cand,
    _resolve_open_io_targets,
    _symtab_attr_readonly_targets,
    _unbound_path_method_targets,
    _unbound_path_open_targets,
)
from _internal.nk_hook_gate.constants import (  # noqa: F401
    _PROD_DIR_PREFIXES,
    _PROTECTED_PROJECT_SEGMENTS,
    _PROTECTED_ROOT_FILENAMES,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (  # noqa: F401
    _canonical_path,
    _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata,
    _deny_leaf_cabina_write,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_any_cabina_path,
    _is_cabina_data_subpath,
    _is_cabina_workspace_root,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_safe_temp_marker_path,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.shell_redaction import (  # noqa: F401
    build_ast_symtab,
    collect_resolved_ast_hints,
    has_unsafe_dynamic_ast,
    resolve_ast_literals,
)
from _internal.nk_hook_gate.turbo_policy_guard import is_sensitive_read_target  # noqa: F401

_RESTRICTED_INLINE_MODULES = tuple(
    "_internal scripts win32_2pc_engine tensor_rsi nk_transcript_tools nk_hook_gate "
    "_winapi _ctypes _posixsubprocess _operator _inspect _signal msvcrt asyncio code codeop "
    "timeit cprofile profile _frozen_importlib _frozen_importlib_external _imp pty _socket "
    "pdb bdb trace doctest multiprocessing webbrowser pickle _pickle marshal shelve pydoc "
    "dill cloudpickle ensurepip pip venv xmlrpc ftplib smtplib poplib imaplib telnetlib "
    "importlib pkgutil zipimport modulefinder gzip bz2 lzma _bz2 _lzma dbm _dbm _gdbm "
    "_sqlite3 codecs fileinput tarfile mailbox wave compileall py_compile winreg _winreg "
    "distutils setuptools pkg_resources".split()
)
_ALLOWED_INLINE_MODULES = frozenset(
    "__future__ abc ast base64 binascii bisect calendar cmath collections collections.abc "
    "csv dataclasses datetime decimal difflib enum fnmatch fractions hashlib hmac html "
    "ipaddress itertools json math numbers pprint random re secrets statistics string "
    "struct textwrap time tomllib typing unicodedata zlib os os.path ntpath posixpath "
    "nt posix sys pathlib io shutil tempfile zipfile builtins".split()
)
_BLOCKED_EXEC_INLINE_MODS = frozenset(("sqlite3", "ctypes", "subprocess", "operator", "inspect"))
_RESTRICTED_INLINE_PREFIXES = ("_internal", "scripts", "nk_")
_MAX_SCRIPT_AST_BYTES = 524_288
_ENV_MUT_ATTRS = frozenset(
    (
        "update setdefault pop popitem clear refresh encodekey encodevalue decodekey decodevalue"
    ).split()
)
_ENV_DUMP_ATTRS = frozenset(("items", "keys", "values", "copy", "__iter__", "__repr__", "__str__"))


def _check_inline_env_tamper(
    tree: ast.AST,
    os_aliases: Sequence[str] = ("os", "nt", "posix"),
    symtab: Optional[Dict[str, List[ast.AST]]] = None,
    env_aliases: Sequence[str] = ("environ", "environb"),
) -> Optional[Dict[str, Any]]:
    return check_inline_env_tamper(
        tree,
        os_aliases,
        symtab=symtab,
        env_aliases=env_aliases,
        resolve_lits_fn=resolve_ast_literals,
    )


def _has_restricted_ns_prefix(raw: str) -> bool:
    return raw in ("_internal", "scripts") or raw.startswith(("nk_", "_internal.", "scripts."))


def _is_explicitly_restricted_mod(raw: str) -> bool:
    return _has_restricted_ns_prefix(raw) or any(
        raw == r or raw.startswith(r + ".") for r in _RESTRICTED_INLINE_MODULES
    )


def _is_restricted_module_name(mod_name: str) -> bool:
    raw = (mod_name or "").strip().lower()
    if not raw:
        return False
    return _is_explicitly_restricted_mod(raw) or raw not in _ALLOWED_INLINE_MODULES


def _import_denial(mod_raw: str, is_cabina: bool, detail: str) -> Dict[str, Any]:
    root_m = (mod_raw or "").strip().split(".", 1)[0].lower()
    code = (
        "CABINA_CONTROL_PLANE_RO"
        if (is_cabina and root_m in _BLOCKED_EXEC_INLINE_MODS)
        else "INLINE_2PC_FORBIDDEN"
    )
    return {"decision": "deny", "reason_code": code, "reason": detail}


def _check_import_node_restricted(
    n: ast.Import, *, is_cabina: bool = False
) -> Optional[Dict[str, Any]]:
    for alias in n.names:
        if _is_restricted_module_name(alias.name):
            return _import_denial(
                alias.name,
                is_cabina,
                (
                    f"Python AST guard: restricted module import {alias.name!r} "
                    "is forbidden in python -c/Temp (EX-01/D11)."
                ),
            )
    return None


def _check_import_from_node_restricted(
    n: ast.ImportFrom, *, is_cabina: bool = False
) -> Optional[Dict[str, Any]]:
    mod_nm = n.module or ""
    if n.level > 0 or not mod_nm or _is_restricted_module_name(mod_nm):
        return _import_denial(
            mod_nm,
            is_cabina,
            (
                f"Python AST guard: restricted module import from {mod_nm!r} "
                "is forbidden in python -c/Temp (EX-01/D11)."
            ),
        )
    for alias in n.names:
        full = f"{mod_nm}.{alias.name}".strip(".") if mod_nm else alias.name
        if alias.name.lower() in _INLINE_2PC_FUNCS or _is_explicitly_restricted_mod(full.lower()):
            return {
                "decision": "deny",
                "reason_code": "INLINE_2PC_FORBIDDEN",
                "reason": (
                    f"Python AST guard: inline 2PC/governance import {alias.name} "
                    "is forbidden (EX-01/D11)."
                ),
            }
    return None


def _walk_restricted_inline_imports(
    tree: ast.AST, *, is_cabina: bool = False
) -> Optional[Dict[str, Any]]:
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Import)
            and (den := _check_import_node_restricted(n, is_cabina=is_cabina)) is not None
        ):
            return den
        if (
            isinstance(n, ast.ImportFrom)
            and (den := _check_import_from_node_restricted(n, is_cabina=is_cabina)) is not None
        ):
            return den
    return None


def _has_class_scope_import(tree: ast.AST) -> bool:
    return any(
        isinstance(cur, (ast.Import, ast.ImportFrom)) for cur in _iter_class_scope_nodes(tree)
    )


def _check_inline_2pc_import(tree: ast.AST, *, is_cabina: bool = False) -> Optional[Dict[str, Any]]:
    """Blocca importazioni inline verso moduli _internal*, scripts*, nk_*, 2PC/governance e
    class-scope.
    """
    if _has_class_scope_import(tree):
        code = "CABINA_CONTROL_PLANE_RO" if is_cabina else "INLINE_2PC_FORBIDDEN"
        return {
            "decision": "deny",
            "reason_code": code,
            "reason": (
                "Python AST guard: class-scoped import is forbidden in inline/Temp Python "
                "(EX-01/D11)."
            ),
        }
    return _walk_restricted_inline_imports(tree, is_cabina=is_cabina)


def _is_blocked_env_key(val: str, is_cabina: bool) -> bool:
    return _is_gov_key_str(val) or (is_cabina and val.strip().lower().startswith("git_"))


def _is_env_target_expr(expr: ast.AST, os_set: Set[str], env_names: Set[str]) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id.lower() in env_names
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr.lower() in ("environ", "environb")
        and isinstance(expr.value, ast.Name)
        and expr.value.id.lower() in os_set
    )


def _collect_os_and_env_aliases(
    tree: ast.AST, os_al: Sequence[str], env_al: Sequence[str], cls_vals: Set[int]
) -> Tuple[Set[str], Set[str]]:
    name_edges: Dict[str, List[str]] = {}
    env_attr_assigns: List[Tuple[str, str]] = []
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and id(n.value) not in cls_vals
        ):
            tgt = n.targets[0].id.lower()
            if isinstance(n.value, ast.Name):
                name_edges.setdefault(n.value.id.lower(), []).append(tgt)
            elif (
                isinstance(n.value, ast.Attribute)
                and n.value.attr.lower() in ("environ", "environb")
                and isinstance(n.value.value, ast.Name)
            ):
                env_attr_assigns.append((n.value.value.id.lower(), tgt))
    os_set = _propagate_name_aliases(name_edges, _lower_set(os_al, ("os", "nt", "posix")))
    env_seeds = _lower_set(env_al, ("environ", "environb")) | {
        tgt for owner, tgt in env_attr_assigns if owner in os_set
    }
    return os_set, _propagate_name_aliases(name_edges, env_seeds)


def _is_env_write_stmt_violation(
    n: ast.AST, os_set: Set[str], env_names: Set[str], *, is_cabina: bool = False
) -> bool:
    if isinstance(n, ast.AugAssign):
        return _is_env_target_expr(n.target, os_set, env_names) or (
            isinstance(n.target, ast.Subscript)
            and _is_env_target_expr(n.target.value, os_set, env_names)
        )
    if isinstance(n, ast.AnnAssign):
        return isinstance(n.target, ast.Subscript) and _is_env_target_expr(
            n.target.value, os_set, env_names
        )
    if (
        isinstance(n, ast.Subscript)
        and isinstance(n.ctx, (ast.Store, ast.Del))
        and _is_env_target_expr(n.value, os_set, env_names)
    ):
        return not (isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str)) or (
            _is_blocked_env_key(n.slice.value, is_cabina)
        )
    return False


def _node_violates_env_alias(
    n: ast.AST,
    os_set: Set[str],
    env_names: Set[str],
    ok_env_ids: Set[int],
    *,
    is_cabina: bool = False,
) -> bool:
    if _is_env_write_stmt_violation(n, os_set, env_names, is_cabina=is_cabina):
        return True
    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id.lower() in env_names:
        return id(n) not in ok_env_ids
    if not isinstance(n, ast.Attribute):
        return False
    al = n.attr.lower()
    if (
        al in _ENV_MUT_ATTRS or al in _ENV_DUMP_ATTRS or isinstance(n.ctx, (ast.Store, ast.Del))
    ) and _is_env_target_expr(n.value, os_set, env_names):
        return True
    return (
        al in ("environ", "environb")
        and isinstance(n.value, ast.Name)
        and n.value.id.lower() in os_set
        and id(n) not in ok_env_ids
    )


def _check_env_method_alias_or_clear(
    tree: ast.AST, os_al: Sequence[str], env_al: Sequence[str], *, is_cabina: bool = False
) -> Optional[Dict[str, Any]]:
    cls_vals = _collect_class_scope_assign_vals(tree)
    os_set, env_names = _collect_os_and_env_aliases(tree, os_al, env_al, cls_vals)
    _, attr_ids, assign_ids = _direct_usage_node_ids(tree, cls_vals)
    cmp_ids = {
        id(c)
        for cmp_n in ast.walk(tree)
        if isinstance(cmp_n, ast.Compare)
        and len(cmp_n.ops) == 1
        and isinstance(cmp_n.ops[0], (ast.In, ast.NotIn))
        and isinstance(cmp_n.left, ast.Constant)
        and isinstance(cmp_n.left.value, (str, bytes))
        for c in cmp_n.comparators
    }
    ok_env_ids = (
        attr_ids
        | {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Subscript)}
        | assign_ids
        | cmp_ids
    )
    if not any(
        _node_violates_env_alias(n, os_set, env_names, ok_env_ids, is_cabina=is_cabina)
        for n in ast.walk(tree)
    ):
        return None
    return {
        "decision": "deny",
        "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE",
        "reason": (
            "Python AST guard: inline os.environ mutator alias, clear/popitem, "
            "or escape is forbidden ([RULE-00])."
        ),
    }


def _check_inline_pre_ast(
    tree: ast.AST,
    os_al: Sequence[str] = ("os", "nt", "posix"),
    symtab: Optional[Dict[str, List[ast.AST]]] = None,
    env_al: Sequence[str] = ("environ", "environb"),
    *,
    is_cabina: bool = False,
) -> Optional[Dict[str, Any]]:
    return (
        check_csrf_env_read_or_dump(
            tree, os_al, symtab=symtab, env_aliases=env_al, resolve_lits_fn=resolve_ast_literals
        )
        or _check_inline_env_tamper(tree, os_al, symtab=symtab, env_aliases=env_al)
        or _check_env_method_alias_or_clear(tree, os_al, env_al, is_cabina=is_cabina)
        or _check_inline_2pc_import(tree, is_cabina=is_cabina)
    )


def _extract_fallback_mutation_targets(
    node: ast.Call,
    base_low: str,
    func_low: str,
    attr_nm: str,
    symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Sequence[str],
    path_set: Set[str],
    shutil_aliases: Sequence[str] = ("shutil",),
    sqlite_aliases: Tuple[FrozenSet[str], FrozenSet[str]] = (frozenset(("sqlite3",)), frozenset()),
) -> List[ast.AST]:
    return extract_fallback_mutation_targets_ctx(
        FallbackTargetContext(
            node,
            base_low,
            func_low,
            attr_nm,
            symtab,
            os_aliases,
            path_set,
            shutil_aliases,
            sqlite_aliases,
        )
    )


def _extract_call_mutation_targets(
    node: ast.Call,
    base_nm: str,
    attr_nm: str,
    symtab: Optional[Dict[str, List[ast.AST]]] = None,
    os_aliases: Sequence[str] = ("os", "nt", "posix"),
    shutil_aliases: Sequence[str] = ("shutil",),
    os_mut_aliases: Sequence[str] = (),
    path_aliases: Sequence[str] = ("path", "posixpath", "windowspath", "purepath"),
    io_aliases: Sequence[str] = ("io", "_io", "codecs", "builtins"),
    open_aliases: Sequence[str] = ("open", "open_code", "fileio"),
    sqlite_aliases: Tuple[FrozenSet[str], FrozenSet[str]] = (frozenset(("sqlite3",)), frozenset()),
) -> List[ast.AST]:
    """Estrae i nodi AST target di chiamate mutanti open/Path/Path-alias/os/shutil/sqlite3."""
    bundle = CallAliasBundle(
        os_aliases,
        shutil_aliases,
        os_mut_aliases,
        path_aliases,
        io_aliases,
        open_aliases,
        sqlite_aliases,
    )
    return extract_call_mutation_targets_ctx(
        CallMutationContext(node, base_nm, attr_nm, symtab, bundle)
    )


def _inspect_single_call_node(
    node: ast.Call,
    project_root: Path,
    conv_id: str,
    symtab: Dict[str, List[ast.AST]],
    with_sym: Dict[str, List[ast.AST]],
    aliases: Tuple[Set[str], Set[str], Set[str], Set[str], Any, Any, Any],
    temp_ctx: Tuple[Set[str], Set[str], Set[str]],
    sink_ctx: Dict[str, Set[str]],
    classify_fn: Any,
    *,
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    bundle = CallAliasBundle(*aliases)
    ctx = SingleCallInspectContext(
        project_root, conv_id, symtab, with_sym, bundle, temp_ctx, sink_ctx, classify_fn, is_leaf
    )
    return inspect_single_call_node_ctx(node, ctx)


def inspect_python_source_mutations(
    source_code: str, project_root: Path, conv_id: str = "", *, is_leaf: bool = False
) -> Optional[Dict[str, Any]]:
    """Ispeziona il sorgente Python con ast.parse fail-closed su SyntaxError (EX-03)."""
    if not source_code or not source_code.strip():
        return None
    try:
        tree = ast.parse(source_code)
    except (SyntaxError, ValueError, RecursionError) as exc:
        return {
            "decision": "deny",
            "reason_code": "PYTHON_AST_SYNTAX_ERROR",
            "reason": (
                "Python AST guard: unparseable inline/Temp Python source is blocked "
                f"fail-closed ({exc})."
            ),
        }
    os_al, sh_al, os_mut_al, path_al = collect_ast_import_aliases(tree)
    io_al, open_al, env_al = collect_ast_extra_aliases(tree)
    sq_al = collect_sqlite_aliases(tree)
    symtab = build_ast_symtab(tree)
    is_cab = _is_cabina_workspace_root(project_root)
    if (
        env_denial := _check_inline_pre_ast(
            tree, os_al, symtab=symtab, env_al=env_al, is_cabina=is_cab
        )
    ) is not None:
        return env_denial
    temp_ctx = _collect_tempfile_ctx(tree, symtab)
    sink_ctx, with_sym = collect_sink_aliases(tree), build_with_symtab(tree, symtab)

    def _classify_fn(tgt: ast.AST) -> Optional[Dict[str, Any]]:
        return _classify_ast_target_node(
            tgt, project_root, symtab=with_sym, conv_id=conv_id, temp_ctx=temp_ctx, is_leaf=is_leaf
        )

    aliases = (os_al, sh_al, os_mut_al, path_al, io_al, open_al, sq_al)
    call_ctx = SingleCallInspectContext(
        project_root,
        conv_id,
        symtab,
        with_sym,
        CallAliasBundle(*aliases),
        temp_ctx,
        sink_ctx,
        _classify_fn,
        is_leaf,
    )
    for node in ast.walk(tree):
        if (dunder_den := check_dunder_escape_attr(node)) is not None:
            return dunder_den
        if (
            isinstance(node, ast.Call)
            and (den := inspect_single_call_node_ctx(node, call_ctx)) is not None
        ):
            return den
    return _check_inline_post_ast(tree, aliases, project_root)


def _read_script_source_guarded(
    cand: Path, is_staged: bool
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    try:
        if not cand.exists() and not cand.is_symlink():
            return None, None
        if not cand.is_file():
            return None, (
                None
                if is_staged
                else {
                    "decision": "deny",
                    "reason_code": "SCRIPT_AST_UNREADABLE",
                    "reason": (
                        f"Python AST guard: unstaged script is not a readable file ({cand.name})."
                    ),
                }
            )
        if cand.stat().st_size > _MAX_SCRIPT_AST_BYTES:
            return None, (
                None
                if is_staged
                else {
                    "decision": "deny",
                    "reason_code": "SCRIPT_AST_SIZE_LIMIT_EXCEEDED",
                    "reason": (
                        f"Python AST guard: unstaged script exceeds {_MAX_SCRIPT_AST_BYTES} bytes "
                        f"({cand.name})."
                    ),
                }
            )
        with tokenize.open(str(cand)) as fh:
            return fh.read(), None
    except (OSError, SyntaxError, ValueError, LookupError, UnicodeDecodeError):
        return None, (
            None
            if is_staged
            else {
                "decision": "deny",
                "reason_code": "SCRIPT_AST_UNREADABLE",
                "reason": f"Python AST guard: unable to decode/read unstaged script ({cand.name}).",
            }
        )


def inspect_script_file_ast(
    script_token: str, project_root: Path, conv_id: str = "", *, is_leaf: bool = False
) -> Optional[Dict[str, Any]]:
    """
    Verifica via AST qualsiasi file invocato da Python in scratch/Temp (tokenize.open fail-closed).
    """
    if not (cleaned := _strip_wrapping_quotes(script_token).strip()):
        return None
    cand = _resolve_target_path(expand_temp_env_vars(cleaned), project_root)
    source, denial = _read_script_source_guarded(cand, _is_valid_staging_path(cand, project_root))
    return (
        inspect_python_source_mutations(source, project_root, conv_id=conv_id, is_leaf=is_leaf)
        if source is not None
        else denial
    )


inspect_python_script_file = inspect_script_file_ast

__all__ = [
    "CallAliasBundle",
    "CallMutationContext",
    "FallbackTargetContext",
    "SingleCallInspectContext",
    "build_ast_symtab",
    "build_with_symtab",
    "check_csrf_env_read_or_dump",
    "check_dangerous_sink_call",
    "check_dunder_escape_attr",
    "check_inline_env_tamper",
    "collect_ast_extra_aliases",
    "collect_ast_import_aliases",
    "collect_resolved_ast_hints",
    "collect_sink_aliases",
    "collect_sqlite_aliases",
    "expand_temp_env_vars",
    "extract_call_mutation_targets_ctx",
    "extract_fallback_mutation_targets_ctx",
    "extract_python_inline_c_payloads",
    "has_unsafe_dynamic_ast",
    "inspect_python_script_file",
    "inspect_python_source_mutations",
    "inspect_script_file_ast",
    "inspect_single_call_node_ctx",
    "is_archive_ctor_call",
    "is_benign_str_replace_call",
    "is_sensitive_read_target",
    "resolve_ast_literals",
    "resolve_call_mutation_targets_v4",
    "symtab_binds_open_fn",
]
