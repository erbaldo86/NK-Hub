# -*- coding: utf-8 -*-
"""Guardia AST pure-stdlib per inline python -c e script in scratch/Temp (EX-01/EX-03/Carbon P0)."""

from __future__ import annotations

import ast
import tokenize
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import (
    _PATH_CLS_NAMES,
    _get_call_name,
    _is_readonly_mode_str,
    _lower_set,
    check_inline_env_tamper,  # noqa: F401
    collect_ast_extra_aliases,
    collect_ast_import_aliases,
    collect_sqlite_aliases,
    is_benign_str_replace_call,
    resolve_call_mutation_targets_v4,
    symtab_binds_open_fn,
)
from _internal.nk_hook_gate.ast_inline_helpers import (  # noqa: F401
    _INLINE_2PC_FUNCS,
    _PATH_MUTATION_METHODS,
    _PATH_TARGET_ARG_METHODS,
    _PROTECTED_HINTS,
    _PY_ARG_FLAGS,
    _PY_C_FLAG_RE,
    _PY_VERBS,
    _call_path_args,
    _check_inline_2pc_call,
    _check_inline_2pc_import,
    _check_inline_env_tamper,
    _check_inline_pre_ast,
    _classify_ast_target_node,
    _classify_dynamic_ast_hints,
    _collect_tempfile_ctx,
    _consume_py_c_flag,
    _deny_ast_lits_lane_if_needed,
    _deny_disallowed_ast_literal,
    _deny_dynamic_hint_rule,
    _has_protected_non_staged_hint,
    _has_real_staging_or_tempfile_expr,
    _is_anchored_staging_hint,
    _is_2pc_call_match,
    _is_non_staged_target_allowed,
    _is_target_write_allowed,
    _is_unshadowed_temp_call,
    _literal_str_from_node,
    _norm_py_verb,
    _open_mode_from_call,
    _resolve_ast_base_cand,
    extract_python_inline_c_payloads,
)
from _internal.nk_hook_gate.ast_sink_guard import (
    build_with_symtab,
    check_dangerous_sink_call,
    collect_sink_aliases,
    expand_temp_env_vars,
    is_archive_ctor_call,
)
from _internal.nk_hook_gate.constants import _strip_wrapping_quotes
from _internal.nk_hook_gate.path_safety import _cmd_mentions_protected_local_appdata, _is_valid_staging_path, _resolve_target_path
from _internal.nk_hook_gate.shell_redaction import (
    build_ast_symtab,
    collect_resolved_ast_hints,  # noqa: F401
    has_unsafe_dynamic_ast,  # noqa: F401
    resolve_ast_literals,  # noqa: F401
)
from _internal.nk_hook_gate.turbo_policy_guard import is_sensitive_read_target

_OS_MUTATION_FUNCS = frozenset((
    "remove", "unlink", "rmdir", "mkdir", "makedirs", "rename", "replace", "system", "popen",
    "symlink", "link", "chmod", "truncate", "spawnl", "spawnle", "spawnlp", "spawnlpe",
    "spawnv", "spawnve", "spawnvp", "spawnvpe",
))
_SHUTIL_MUTATION_FUNCS = frozenset(("copy", "copy2", "copyfile", "copyfileobj", "copytree", "move", "rmtree", "unpack_archive"))
_MAX_SCRIPT_AST_BYTES = 524_288


def _is_unbound_path_cls(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Set[str]) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id.lower() in path_set or (bool(symtab) and expr.id not in visited and any(_is_unbound_path_cls(b, symtab, path_set, visited | {expr.id}) for b in symtab.get(expr.id, ())))
    return isinstance(expr, ast.Attribute) and not isinstance(expr.value, ast.Call) and expr.attr.lower() in path_set


def _is_unbound_path_call(node: ast.Call, path_set: Optional[Set[str]], symtab: Optional[Dict[str, List[ast.AST]]]) -> bool:
    eff_paths = path_set if path_set is not None else set(_PATH_CLS_NAMES)
    return isinstance(node.func, ast.Attribute) and _is_unbound_path_cls(node.func.value, symtab, eff_paths, set())


def _unbound_path_open_targets(node: ast.Call, include_readonly: bool = False) -> List[ast.AST]:
    attr_owner = [node.func.value] if isinstance(node.func, ast.Attribute) else []
    if not include_readonly and _is_readonly_mode_str(_open_mode_from_call(node, 1)):
        return []
    return _call_path_args(node, 1, ("file", "self")) or attr_owner


def _path_open_targets(node: ast.Call, path_set: Optional[Set[str]] = None, symtab: Optional[Dict[str, List[ast.AST]]] = None, include_readonly: bool = False) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_open_targets(node, include_readonly=include_readonly)
    if not include_readonly and _is_readonly_mode_str(_open_mode_from_call(node, 0)):
        return []
    return [node.func.value] if isinstance(node.func, ast.Attribute) else []


def _unbound_path_method_targets(node: ast.Call, func_low: str) -> List[ast.AST]:
    args = _call_path_args(node, 2, ("target", "src", "dst")) if func_low in _PATH_TARGET_ARG_METHODS else _call_path_args(node, 1, ("self", "path"))
    return args or ([node.func.value] if isinstance(node.func, ast.Attribute) else [])


def _path_method_targets(node: ast.Call, func_low: str, path_set: Optional[Set[str]] = None, symtab: Optional[Dict[str, List[ast.AST]]] = None) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_method_targets(node, func_low)
    owner = [node.func.value] if isinstance(node.func, ast.Attribute) else []
    return owner + (_call_path_args(node, 1, ("target",)) if func_low in _PATH_TARGET_ARG_METHODS else [])


def _resolve_bound_path_method_targets(
    node: ast.Call, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Optional[Set[str]] = None
) -> Optional[List[ast.AST]]:
    """Risolve alias di metodo Path del tipo w = p.write_text; w('...')."""
    if not (isinstance(node.func, ast.Name) and symtab):
        return None
    vis = visited if visited is not None else set()
    if node.func.id in vis:
        return None
    for b in symtab.get(node.func.id, ()):
        if isinstance(b, ast.Attribute):
            al = b.attr.lower()
            if al in _PATH_MUTATION_METHODS:
                tgts = [b.value]
                if al in _PATH_TARGET_ARG_METHODS:
                    tgts.extend(_call_path_args(node, 1, ("target",)))
                return tgts
            if al == "open" and not _is_readonly_mode_str(_open_mode_from_call(node, 0)):
                return [b.value]
    return None


def _is_strict_io_kind(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], visited: Set[str]) -> bool:
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in ("open_code", "fileio")
    if isinstance(expr, ast.Name):
        return expr.id.lower() in ("open_code", "fileio") or (bool(symtab) and expr.id not in visited and any(_is_strict_io_kind(b, symtab, visited | {expr.id}) for b in symtab.get(expr.id, ())))
    return False


def _resolve_open_io_targets(node: ast.Call, symtab: Optional[Dict[str, List[ast.AST]]], include_readonly: bool = False) -> List[ast.AST]:
    if not include_readonly and not _is_strict_io_kind(node.func, symtab, set()) and _is_readonly_mode_str(_open_mode_from_call(node, 1)):
        return []
    return _call_path_args(node, 1, ("file", "filename", "path"))


def _extract_attr_fallback_targets(
    node: ast.Call, base_low: str, func_low: str, symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Sequence[str], shutil_aliases: Sequence[str], path_set: Set[str],
) -> Optional[List[ast.AST]]:
    if func_low == "open" and base_low not in _lower_set(os_aliases, ("os", "nt", "posix", "tarfile")):
        return _path_open_targets(node, path_set, symtab)
    if func_low == "replace" and is_benign_str_replace_call(node, base_low, func_low, symtab, _lower_set(os_aliases, ("os", "nt", "posix")), _lower_set(shutil_aliases, ("shutil",)), path_set):
        return []
    if func_low in _PATH_MUTATION_METHODS:
        return _path_method_targets(node, func_low, path_set, symtab)
    return None


def _extract_sqlite_or_shutil_targets(
    node: ast.Call, base_low: str, func_low: str, attr_nm: str, sqlite_aliases: Tuple[FrozenSet[str], FrozenSet[str]],
) -> List[ast.AST]:
    if func_low in ("copyfile", "copytree", "rmtree", "unpack_archive"):
        return _call_path_args(node, 2, ("src", "dst", "path", "filename", "extract_dir"))
    sq_mods, sq_conns = sqlite_aliases
    is_sq = (attr_nm and func_low == "connect" and base_low in sq_mods) or (not attr_nm and base_low in sq_conns)
    return _call_path_args(node, 1, ("database", "file")) if is_sq else []


def _extract_fallback_mutation_targets(
    node: ast.Call, base_low: str, func_low: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Sequence[str], path_set: Set[str], shutil_aliases: Sequence[str] = ("shutil",),
    sqlite_aliases: Tuple[FrozenSet[str], FrozenSet[str]] = (frozenset(("sqlite3",)), frozenset()),
) -> List[ast.AST]:
    if attr_nm and (attr_res := _extract_attr_fallback_targets(node, base_low, func_low, symtab, os_aliases, shutil_aliases, path_set)) is not None:
        return attr_res
    if (bound_pm := _resolve_bound_path_method_targets(node, symtab, path_set)) is not None:
        return bound_pm
    return _extract_sqlite_or_shutil_targets(node, base_low, func_low, attr_nm, sqlite_aliases)


def _extract_call_mutation_targets(
    node: ast.Call, base_nm: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]] = None,
    os_aliases: Sequence[str] = ("os", "nt", "posix"), shutil_aliases: Sequence[str] = ("shutil",),
    os_mut_aliases: Sequence[str] = (), path_aliases: Sequence[str] = ("path", "posixpath", "windowspath", "purepath"),
    io_aliases: Sequence[str] = ("io", "_io", "codecs", "builtins"), open_aliases: Sequence[str] = ("open", "open_code", "fileio"),
    sqlite_aliases: Tuple[FrozenSet[str], FrozenSet[str]] = (frozenset(("sqlite3",)), frozenset()),
) -> List[ast.AST]:
    """Estrae i nodi AST target di chiamate mutanti open/Path/Path-alias/os/shutil/sqlite3."""
    path_set = _lower_set(path_aliases, tuple(_PATH_CLS_NAMES))
    v4_hit = resolve_call_mutation_targets_v4(node, base_nm, attr_nm, symtab, os_aliases, shutil_aliases, os_mut_aliases, path_aliases, _OS_MUTATION_FUNCS, _SHUTIL_MUTATION_FUNCS, _call_path_args, lambda n, fn: _path_method_targets(n, fn, path_set, symtab))
    if v4_hit is not None:
        return v4_hit
    if symtab_binds_open_fn(node, symtab, io_aliases, open_aliases):
        return _resolve_open_io_targets(node, symtab)
    return _extract_fallback_mutation_targets(node, base_nm.lower(), (attr_nm or base_nm).lower(), attr_nm, symtab, os_aliases, path_set, shutil_aliases=shutil_aliases, sqlite_aliases=sqlite_aliases)


def _extract_call_readonly_targets(
    node: ast.Call, base_nm: str, attr_nm: str, symtab: Dict[str, List[ast.AST]],
    os_al: Sequence[str], path_al: Sequence[str], io_al: Sequence[str], open_al: Sequence[str],
) -> List[ast.AST]:
    """Estrae i target di chiamate read-only open/Path.open/read_text/read_bytes per audit EX-06."""
    if symtab_binds_open_fn(node, symtab, io_al, open_al):
        return _resolve_open_io_targets(node, symtab, include_readonly=True)
    path_set = _lower_set(path_al, tuple(_PATH_CLS_NAMES))
    func_low, base_low = (attr_nm or base_nm).lower(), base_nm.lower()
    if attr_nm and func_low == "open" and base_low not in _lower_set(os_al, ("os", "nt", "posix", "tarfile")):
        return _path_open_targets(node, path_set, symtab, include_readonly=True)
    if attr_nm and func_low in ("read_text", "read_bytes"):
        return _unbound_path_method_targets(node, func_low) if _is_unbound_path_call(node, path_set, symtab) else ([node.func.value] if isinstance(node.func, ast.Attribute) else [])
    if isinstance(node.func, ast.Name) and symtab:
        for b in symtab.get(node.func.id, ()):
            if isinstance(b, ast.Attribute) and b.attr.lower() in ("open", "read_text", "read_bytes"):
                return [b.value]
    return []


def _joined_hints_sensitive(hints: List[str], project_root: Path) -> bool:
    joined = " ".join(h.replace("\\", "/").lower() for h in hints)
    if any(is_sensitive_read_target(h, project_root) for h in hints) or _cmd_mentions_protected_local_appdata(joined):
        return True
    if "localappdata" in joined and ("nk_hub" in joined or "nk_holdout" in joined):
        return True
    if ".gemini" in joined and ("config" in joined or "settings.json" in joined):
        return True
    return any(tok in joined for tok in ("oracle_holdout", "tests_holdout_lock.json", "oracle_lock_holdout.json"))


def _check_readonly_ast_target(tgt: ast.AST, project_root: Path, symtab: Dict[str, List[ast.AST]]) -> Optional[Dict[str, Any]]:
    lits = _resolve_ast_base_cand(tgt, symtab)
    if lits:
        for lit in lits:
            if is_sensitive_read_target(lit, project_root):
                return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": f"Python AST guard: read access to sensitive target ({lit}) is denied (EX-06)."}
        return None
    if _joined_hints_sensitive(collect_resolved_ast_hints(tgt, symtab), project_root):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Python AST guard: dynamic read access to EX-06, holdout, or ~/.gemini config is denied."}
    return None


def _inspect_single_call_node(
    node: ast.Call, project_root: Path, conv_id: str, symtab: Dict[str, List[ast.AST]], with_sym: Dict[str, List[ast.AST]],
    aliases: Tuple[Set[str], Set[str], Set[str], Set[str], Any, Any, Any], temp_ctx: Tuple[Set[str], Set[str], Set[str]],
    sink_ctx: Dict[str, Set[str]], classify_fn: Any,
) -> Optional[Dict[str, Any]]:
    os_al, sh_al, os_mut_al, path_al, io_al, open_al, sq_al = aliases
    base_nm, attr_nm = _get_call_name(node)
    if (tpc_denial := _check_inline_2pc_call(node, base_nm, attr_nm)) is not None:
        return tpc_denial
    if (sink_denial := check_dangerous_sink_call(node, base_nm, attr_nm, with_sym, os_al, sink_ctx, classify_fn)) is not None:
        return sink_denial
    for ro_tgt in _extract_call_readonly_targets(node, base_nm, attr_nm, symtab, os_al, path_al, io_al, open_al):
        if (ro_den := _check_readonly_ast_target(ro_tgt, project_root, symtab)) is not None:
            return ro_den
    if is_archive_ctor_call(node, with_sym, sink_ctx):
        return None
    for tgt in _extract_call_mutation_targets(node, base_nm, attr_nm, symtab, os_al, sh_al, os_mut_al, path_al, io_al, open_al, sqlite_aliases=sq_al):
        if (denial := _classify_ast_target_node(tgt, project_root, symtab=symtab, conv_id=conv_id, temp_ctx=temp_ctx)) is not None:
            return denial
    return None


def inspect_python_source_mutations(source_code: str, project_root: Path, conv_id: str = "") -> Optional[Dict[str, Any]]:
    """Ispeziona il sorgente Python con ast.parse fail-closed su SyntaxError (EX-03)."""
    if not source_code or not source_code.strip():
        return None
    try:
        tree = ast.parse(source_code)
    except (SyntaxError, ValueError) as exc:
        return {"decision": "deny", "reason_code": "PYTHON_AST_SYNTAX_ERROR", "reason": f"Python AST guard: unparseable inline/Temp Python source is blocked fail-closed ({exc})."}
    os_al, sh_al, os_mut_al, path_al = collect_ast_import_aliases(tree)
    io_al, open_al, env_al = collect_ast_extra_aliases(tree)
    sq_al = collect_sqlite_aliases(tree)
    symtab = build_ast_symtab(tree)
    if (env_denial := _check_inline_pre_ast(tree, os_al, symtab=symtab, env_al=env_al)) is not None:
        return env_denial
    temp_ctx, sink_ctx, with_sym = _collect_tempfile_ctx(tree, symtab), collect_sink_aliases(tree), build_with_symtab(tree, symtab)
    classify_fn = lambda tgt: _classify_ast_target_node(tgt, project_root, symtab=with_sym, conv_id=conv_id, temp_ctx=temp_ctx)
    aliases = (os_al, sh_al, os_mut_al, path_al, io_al, open_al, sq_al)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (den := _inspect_single_call_node(node, project_root, conv_id, symtab, with_sym, aliases, temp_ctx, sink_ctx, classify_fn)) is not None:
            return den
    return None


def _read_script_source_guarded(cand: Path, is_staged: bool) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    try:
        if not cand.exists() and not cand.is_symlink():
            return None, None
        if not cand.is_file():
            return None, (None if is_staged else {"decision": "deny", "reason_code": "SCRIPT_AST_UNREADABLE", "reason": f"Python AST guard: unstaged script is not a readable file ({cand.name})."})
        if cand.stat().st_size > _MAX_SCRIPT_AST_BYTES:
            return None, (None if is_staged else {"decision": "deny", "reason_code": "SCRIPT_AST_SIZE_LIMIT_EXCEEDED", "reason": f"Python AST guard: unstaged script exceeds {_MAX_SCRIPT_AST_BYTES} bytes ({cand.name})."})
        with tokenize.open(str(cand)) as fh:
            return fh.read(), None
    except (OSError, SyntaxError, ValueError, LookupError, UnicodeDecodeError):
        return None, (None if is_staged else {"decision": "deny", "reason_code": "SCRIPT_AST_UNREADABLE", "reason": f"Python AST guard: unable to decode/read unstaged script ({cand.name})."})


def inspect_script_file_ast(script_token: str, project_root: Path, conv_id: str = "") -> Optional[Dict[str, Any]]:
    """Verifica via AST qualsiasi file invocato da Python in scratch/Temp (tokenize.open fail-closed)."""
    if not (cleaned := _strip_wrapping_quotes(script_token).strip()):
        return None
    cand = _resolve_target_path(expand_temp_env_vars(cleaned), project_root)
    source, denial = _read_script_source_guarded(cand, _is_valid_staging_path(cand, project_root))
    return inspect_python_source_mutations(source, project_root, conv_id=conv_id) if source is not None else denial


inspect_python_script_file = inspect_script_file_ast
