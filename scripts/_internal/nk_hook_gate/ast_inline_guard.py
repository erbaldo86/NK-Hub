# -*- coding: utf-8 -*-
"""Guardia AST pure-stdlib per inline python -c e script in scratch/Temp (P0-BUG-06 / P1-BUG-08)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import (
    _PATH_CLS_NAMES,
    _get_call_name,
    _is_readonly_mode_str,
    _lower_set,
    check_inline_env_tamper,  # noqa: F401
    collect_ast_extra_aliases,
    collect_ast_import_aliases,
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
from _internal.nk_hook_gate.path_safety import _is_valid_staging_path, _resolve_target_path
from _internal.nk_hook_gate.shell_redaction import (
    build_ast_symtab,
    collect_resolved_ast_hints,  # noqa: F401
    has_unsafe_dynamic_ast,  # noqa: F401
    resolve_ast_literals,  # noqa: F401
)

_OS_MUTATION_FUNCS = frozenset(("remove", "unlink", "rmdir", "mkdir", "makedirs", "rename", "replace", "system", "popen"))
_SHUTIL_MUTATION_FUNCS = frozenset(("copy", "copy2", "copyfile", "copyfileobj", "copytree", "move", "rmtree", "unpack_archive"))
_MAX_SCRIPT_AST_BYTES = 524_288


def _is_unbound_path_cls(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Set[str]) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id.lower() in path_set or (bool(symtab) and expr.id not in visited and any(_is_unbound_path_cls(b, symtab, path_set, visited | {expr.id}) for b in symtab.get(expr.id, ())))
    return isinstance(expr, ast.Attribute) and not isinstance(expr.value, ast.Call) and expr.attr.lower() in path_set


def _is_unbound_path_call(node: ast.Call, path_set: Optional[Set[str]], symtab: Optional[Dict[str, List[ast.AST]]]) -> bool:
    eff_paths = path_set if path_set is not None else set(_PATH_CLS_NAMES)
    return isinstance(node.func, ast.Attribute) and _is_unbound_path_cls(node.func.value, symtab, eff_paths, set())


def _attr_owner_list(node: ast.Call) -> List[ast.AST]:
    return [node.func.value] if isinstance(node.func, ast.Attribute) else []


def _unbound_path_open_targets(node: ast.Call) -> List[ast.AST]:
    return [] if _is_readonly_mode_str(_open_mode_from_call(node, 1)) else (_call_path_args(node, 1, ("file", "self")) or _attr_owner_list(node))


def _path_open_targets(node: ast.Call, path_set: Optional[Set[str]] = None, symtab: Optional[Dict[str, List[ast.AST]]] = None) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_open_targets(node)
    return [] if _is_readonly_mode_str(_open_mode_from_call(node, 0)) else _attr_owner_list(node)


def _unbound_path_method_targets(node: ast.Call, func_low: str) -> List[ast.AST]:
    args = _call_path_args(node, 2, ("target", "src", "dst")) if func_low in _PATH_TARGET_ARG_METHODS else _call_path_args(node, 1, ("self", "path"))
    return args or _attr_owner_list(node)


def _path_method_targets(node: ast.Call, func_low: str, path_set: Optional[Set[str]] = None, symtab: Optional[Dict[str, List[ast.AST]]] = None) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_method_targets(node, func_low)
    return _attr_owner_list(node) + (_call_path_args(node, 1, ("target",)) if func_low in _PATH_TARGET_ARG_METHODS else [])


def _is_strict_io_kind(expr: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], visited: Set[str]) -> bool:
    if isinstance(expr, ast.Attribute):
        return expr.attr.lower() in ("open_code", "fileio")
    if isinstance(expr, ast.Name):
        return expr.id.lower() in ("open_code", "fileio") or (bool(symtab) and expr.id not in visited and any(_is_strict_io_kind(b, symtab, visited | {expr.id}) for b in symtab.get(expr.id, ())))
    return False


def _resolve_open_io_targets(node: ast.Call, symtab: Optional[Dict[str, List[ast.AST]]]) -> List[ast.AST]:
    if not _is_strict_io_kind(node.func, symtab, set()) and _is_readonly_mode_str(_open_mode_from_call(node, 1)):
        return []
    return _call_path_args(node, 1, ("file", "filename", "path"))


def _fallback_attr_mutation_targets(
    node: ast.Call, base_low: str, func_low: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Sequence[str], path_set: Set[str], shutil_aliases: Sequence[str],
) -> Optional[List[ast.AST]]:
    if not attr_nm:
        return None
    if func_low == "open" and base_low not in _lower_set(os_aliases, ("os", "nt", "posix", "tarfile")):
        return _path_open_targets(node, path_set, symtab)
    if func_low == "replace" and is_benign_str_replace_call(node, base_low, attr_nm, symtab, _lower_set(os_aliases, ("os", "nt", "posix")), _lower_set(shutil_aliases, ("shutil",)), path_set):
        return []
    if func_low in _PATH_MUTATION_METHODS:
        return _path_method_targets(node, func_low, path_set, symtab)
    return None


def _extract_fallback_mutation_targets(
    node: ast.Call, base_low: str, func_low: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]],
    os_aliases: Sequence[str], path_set: Set[str], shutil_aliases: Sequence[str] = ("shutil",),
) -> List[ast.AST]:
    if (attr_tgts := _fallback_attr_mutation_targets(node, base_low, func_low, attr_nm, symtab, os_aliases, path_set, shutil_aliases)) is not None:
        return attr_tgts
    if func_low in ("copyfile", "copytree", "rmtree", "unpack_archive"):
        return _call_path_args(node, 2, ("src", "dst", "path", "filename", "extract_dir"))
    return _call_path_args(node, 1, ("database", "file")) if (func_low == "connect" and base_low in ("sqlite3", "")) else []


def _extract_call_mutation_targets(
    node: ast.Call, base_nm: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]] = None,
    os_aliases: Sequence[str] = ("os", "nt", "posix"), shutil_aliases: Sequence[str] = ("shutil",),
    os_mut_aliases: Sequence[str] = (), path_aliases: Sequence[str] = ("path", "posixpath", "windowspath", "purepath"),
    io_aliases: Sequence[str] = ("io", "_io", "codecs", "builtins"), open_aliases: Sequence[str] = ("open", "open_code", "fileio"),
) -> List[ast.AST]:
    """Estrae i nodi AST target di chiamate mutanti open/Path/os/shutil/sqlite3."""
    path_set = _lower_set(path_aliases, tuple(_PATH_CLS_NAMES))
    v4_hit = resolve_call_mutation_targets_v4(node, base_nm, attr_nm, symtab, os_aliases, shutil_aliases, os_mut_aliases, path_aliases, _OS_MUTATION_FUNCS, _SHUTIL_MUTATION_FUNCS, _call_path_args, lambda n, fn: _path_method_targets(n, fn, path_set, symtab))
    if v4_hit is not None:
        return v4_hit
    if symtab_binds_open_fn(node, symtab, io_aliases, open_aliases):
        return _resolve_open_io_targets(node, symtab)
    return _extract_fallback_mutation_targets(node, base_nm.lower(), (attr_nm or base_nm).lower(), attr_nm, symtab, os_aliases, path_set, shutil_aliases=shutil_aliases)


def _inspect_single_call_node(
    node: ast.Call, project_root: Path, conv_id: str, symtab: Dict[str, List[ast.AST]], with_sym: Dict[str, List[ast.AST]],
    aliases: Tuple[Set[str], Set[str], Set[str], Set[str], Any, Any], temp_ctx: Tuple[Set[str], Set[str], Set[str]],
    sink_ctx: Dict[str, Set[str]], classify_fn: Any,
) -> Optional[Dict[str, Any]]:
    os_al, sh_al, os_mut_al, path_al, io_al, open_al = aliases
    base_nm, attr_nm = _get_call_name(node)
    if (tpc_denial := _check_inline_2pc_call(node, base_nm, attr_nm)) is not None:
        return tpc_denial
    if (sink_denial := check_dangerous_sink_call(node, base_nm, attr_nm, with_sym, os_al, sink_ctx, classify_fn)) is not None:
        return sink_denial
    if is_archive_ctor_call(node, with_sym, sink_ctx):
        return None
    for tgt in _extract_call_mutation_targets(node, base_nm, attr_nm, symtab, os_al, sh_al, os_mut_al, path_al, io_al, open_al):
        if (denial := _classify_ast_target_node(tgt, project_root, symtab=symtab, conv_id=conv_id, temp_ctx=temp_ctx)) is not None:
            return denial
    return None


def inspect_python_source_mutations(source_code: str, project_root: Path, conv_id: str = "") -> Optional[Dict[str, Any]]:
    """Ispeziona il sorgente Python con ast.parse bloccando scritture e sink pericolosi fuori .staging/."""
    if not source_code or not source_code.strip():
        return None
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return None
    os_al, sh_al, os_mut_al, path_al = collect_ast_import_aliases(tree)
    io_al, open_al, env_al = collect_ast_extra_aliases(tree)
    symtab = build_ast_symtab(tree)
    if (env_denial := _check_inline_pre_ast(tree, os_al, symtab=symtab, env_al=env_al)) is not None:
        return env_denial
    temp_ctx, sink_ctx, with_sym = _collect_tempfile_ctx(tree, symtab), collect_sink_aliases(tree), build_with_symtab(tree, symtab)
    classify_fn = lambda tgt: _classify_ast_target_node(tgt, project_root, symtab=with_sym, conv_id=conv_id, temp_ctx=temp_ctx)
    aliases = (os_al, sh_al, os_mut_al, path_al, io_al, open_al)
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
        return cand.read_text(encoding="utf-8", errors="replace"), None
    except OSError:
        return None, (None if is_staged else {"decision": "deny", "reason_code": "SCRIPT_AST_UNREADABLE", "reason": f"Python AST guard: unable to read unstaged script ({cand.name})."})


def inspect_script_file_ast(script_token: str, project_root: Path, conv_id: str = "") -> Optional[Dict[str, Any]]:
    """Verifica via AST qualsiasi file invocato da Python in scratch/Temp (fail-closed se illeggibile o > 524_288 B)."""
    if not (cleaned := _strip_wrapping_quotes(script_token).strip()):
        return None
    cand = _resolve_target_path(expand_temp_env_vars(cleaned), project_root)
    source, denial = _read_script_source_guarded(cand, _is_valid_staging_path(cand, project_root))
    return inspect_python_source_mutations(source, project_root, conv_id=conv_id) if source is not None else denial


inspect_python_script_file = inspect_script_file_ast
