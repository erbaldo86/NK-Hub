# -*- coding: utf-8 -*-
"""Guardia AST pure-stdlib per inline python -c e script in scratch/Temp (EX-01/EX-03/EX-06/Carbon P0)."""

from __future__ import annotations

import ast
import tokenize
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate import (  # noqa: F401
    _PY_ARG_FLAGS, _PY_C_FLAG_RE, _PY_VERBS, _consume_py_c_flag, _norm_py_verb, expand_temp_env_vars,
    extract_python_inline_c_payloads,
)
from _internal.nk_hook_gate.ast_alias_guard import (
    _PATH_CLS_NAMES, _collect_string_hints, _get_call_name, _is_gov_key_str, _is_readonly_mode_str, _lower_set, build_with_symtab,
    check_csrf_env_read_or_dump, check_dangerous_sink_call, check_dunder_escape_attr, check_inline_env_tamper,  # noqa: F401
    collect_ast_extra_aliases, collect_ast_import_aliases, collect_sink_aliases, collect_sqlite_aliases,
    is_archive_ctor_call, is_benign_str_replace_call, resolve_call_mutation_targets_v4, symtab_binds_open_fn,
)
from _internal.nk_hook_gate.ast_inline_escape import (  # noqa: F401
    _BLOCKED_IMPORT_NAMES, _BLOCKED_REFLECT_ATTRS, _BLOCKED_REFLECT_NAMES, _BLOCKED_SHARED_ATTRS, _CHDIR_FUNCS,
    _OS_MUTATION_FUNCS, _PATH_MUTATION_METHODS, _SAFE_WILDCARD_MODULES, _SENSITIVE_CALLABLE_ATTRS,
    _SHUTIL_MUTATION_FUNCS, _check_indirect_callable_escape, _check_inline_chdir_or_reflect_tree,
    _check_inline_post_ast, _collect_class_scope_assign_vals, _collect_sens_alias_names, _direct_usage_node_ids,
    _is_private_attr_or_import, _iter_class_scope_nodes, _node_is_indirect_callable_escape,
    _node_violates_chdir_or_reflect, _node_violates_inline_escape, _propagate_name_aliases,
)
from _internal.nk_hook_gate.constants import (
    _PROD_DIR_PREFIXES, _PROTECTED_PROJECT_SEGMENTS, _PROTECTED_ROOT_FILENAMES, _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _cmd_mentions_nk_proget_online, _cmd_mentions_protected_local_appdata, _deny_leaf_cabina_write,
    _deny_local_appdata_nk, _deny_online_readonly, _has_ancestor_reparse_escape, _has_ntfs_ads_stream,
    _is_any_cabina_path, _is_cabina_data_subpath, _is_cabina_workspace_root, _is_nk_proget_locale_target,
    _is_nk_proget_online_target, _is_protected_local_appdata_nk_path, _is_safe_temp_marker_path,
    _is_valid_staging_path, _is_whitelisted_outside_staging, _resolve_effective_hub_root, _resolve_target_path,
)
from _internal.nk_hook_gate.shell_redaction import (
    build_ast_symtab, collect_resolved_ast_hints, has_unsafe_dynamic_ast, resolve_ast_literals,  # noqa: F401
)
from _internal.nk_hook_gate.turbo_policy_guard import is_sensitive_read_target

_PATH_TARGET_ARG_METHODS = frozenset(("replace", "rename", "symlink_to", "hardlink_to", "link_to", "copy", "copy_into", "move", "move_into"))
_PROTECTED_HINTS = tuple(_PROTECTED_PROJECT_SEGMENTS) + ("nk_tracking", "oracle_lock", "quality_baseline", "patch_notes", ".wal", "nk_external_projects", "nk proget", "nk_hub", "nk_holdout")
_INLINE_2PC_FUNCS = frozenset((
    "promote_staging_to_production", "win32_atomic_replace", "quarantine_staging", "twophasecommitengine",
    "run_commit_train_promote", "append_commit_train_entry", "consolidate_post_commit",
    "close_active_tensor_session_post_commit", "materialize_changelog_fragments", "release_lane",
    "update_baseline_metrics", "mint_governance_token", "ensure_governance_hmac_key", "sign_report_payload",
    "verify_governance_token", "authorize_governance_override", "issue_session_grant", "sign_l0_gate_record",
    "mint_bound_ephemeral_token", "tokenbroker",
))
_RESTRICTED_INLINE_MODULES = (
    "_internal", "scripts", "win32_2pc_engine", "tensor_rsi", "nk_transcript_tools", "nk_hook_gate",
    "_winapi", "_ctypes", "_posixsubprocess", "_operator", "_inspect", "_signal", "msvcrt", "asyncio", "code", "codeop",
    "timeit", "cprofile", "profile", "_frozen_importlib", "_frozen_importlib_external", "_imp", "pty", "_socket",
    "pdb", "bdb", "trace", "doctest", "multiprocessing", "webbrowser", "pickle", "_pickle", "marshal", "shelve", "pydoc",
    "dill", "cloudpickle", "ensurepip", "pip", "venv", "xmlrpc", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib",
    "importlib", "pkgutil", "zipimport", "modulefinder", "gzip", "bz2", "lzma", "_bz2", "_lzma", "dbm", "_dbm", "_gdbm",
    "_sqlite3", "codecs", "fileinput", "tarfile", "mailbox", "wave", "compileall", "py_compile", "winreg", "_winreg",
    "distutils", "setuptools", "pkg_resources",
)
_ALLOWED_INLINE_MODULES = frozenset((
    "__future__", "abc", "ast", "base64", "binascii", "bisect", "calendar", "cmath", "collections", "collections.abc",
    "csv", "dataclasses", "datetime", "decimal", "difflib", "enum", "fnmatch", "fractions", "hashlib", "hmac", "html",
    "ipaddress", "itertools", "json", "math", "numbers", "pprint", "random", "re", "secrets", "statistics", "string",
    "struct", "textwrap", "time", "tomllib", "typing", "unicodedata", "zlib", "os", "os.path", "ntpath", "posixpath",
    "nt", "posix", "sys", "pathlib", "io", "shutil", "tempfile", "zipfile", "builtins",
))
_BLOCKED_EXEC_INLINE_MODS = frozenset(("sqlite3", "ctypes", "subprocess", "operator", "inspect"))
_RESTRICTED_INLINE_PREFIXES = ("_internal", "scripts", "nk_")
_MAX_SCRIPT_AST_BYTES = 524_288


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


def _is_blocked_appdata_or_locale(cand: Path, cleaned: str) -> bool:
    if _is_protected_local_appdata_nk_path(cand) or _cmd_mentions_protected_local_appdata(cleaned):
        return True
    return _is_nk_proget_locale_target(cand) or cand.name.lower().split(":", 1)[0].rstrip(". ") in _PROTECTED_ROOT_FILENAMES


def _is_non_staged_target_allowed(cand: Path, cleaned: str, project_root: Path) -> bool:
    """Verifica tempdir e scratch/ fuori da .staging/ bloccando EX-06, Locale/ e path protetti."""
    if _is_blocked_appdata_or_locale(cand, cleaned):
        return False
    eff_root, proj_canon = _resolve_effective_hub_root(project_root), _canonical_path(project_root)
    if any(cand == br or br in cand.parents for br in (eff_root, proj_canon)):
        return False
    norm = cleaned.replace("\\", "/").lower()
    if _is_safe_temp_marker_path(norm):
        return True
    if norm.startswith(("scratch/", "./scratch/")) or "/scratch/" in norm:
        return not any(seg in norm.split("scratch/", 1)[0] for seg in _PROTECTED_PROJECT_SEGMENTS)
    return False


def _is_cabina_or_allowed_write(cand: Path, cleaned: str, project_root: Path, *, is_leaf: bool = False) -> bool:
    if is_leaf and _is_any_cabina_path(cand, project_root):
        return False
    if _is_cabina_workspace_root(project_root):
        return _is_cabina_data_subpath(cand, project_root, raw_target=cleaned)
    return True if (_is_valid_staging_path(cand, project_root) or _is_whitelisted_outside_staging(cand, project_root, raw_target=cleaned)) else _is_non_staged_target_allowed(cand, cleaned, project_root)


def _is_target_write_allowed(target_str: str, project_root: Path, *, is_leaf: bool = False) -> bool:
    """Verifica se il percorso target ricade in .staging/, scratch/, tempdir sicuri o dati Cabina."""
    if not (cleaned := _strip_wrapping_quotes(target_str).strip()):
        return True
    if _has_ntfs_ads_stream(cleaned) or _has_ancestor_reparse_escape(cleaned, project_root) or _cmd_mentions_nk_proget_online(cleaned) or _cmd_mentions_protected_local_appdata(cleaned):
        return False
    cand = _resolve_target_path(cleaned, project_root)
    if _is_nk_proget_online_target(cand) or _is_protected_local_appdata_nk_path(cand):
        return False
    return _is_cabina_or_allowed_write(cand, cleaned, project_root, is_leaf=is_leaf)


def _is_anchored_staging_hint(hn: str) -> bool:
    if ".." in hn or (not hn.startswith((".staging/", "./.staging/")) and "/.staging/" not in hn):
        return False
    return not any(bad in hn.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES)


def _has_protected_non_staged_hint(raw_hints: Sequence[str], *, is_leaf: bool = False) -> bool:
    for raw_h in raw_hints:
        hn = raw_h.replace("\\", "/").lower()
        if ".." in hn or _cmd_mentions_protected_local_appdata(hn):
            return True
        if is_leaf and "nk_cabina" in hn:
            return True
        if not _is_anchored_staging_hint(hn) and (any(ph in hn for ph in _PROTECTED_HINTS) or any(fn in hn for fn in _PROTECTED_ROOT_FILENAMES)):
            return True
    return False


def _deny_dynamic_hint_rule(raw_hints: Sequence[str], joined_hints: str, *, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    if _cmd_mentions_nk_proget_online(joined_hints) or ("nk proget" in joined_hints and "online" in joined_hints):
        return _deny_online_readonly()
    if _cmd_mentions_protected_local_appdata(joined_hints):
        return _deny_local_appdata_nk()
    if is_leaf and "nk_cabina" in joined_hints:
        return {"decision": "deny", "reason_code": "LEAF_CABINA_WRITE_DENIED", "reason": "Python AST guard: leaf subagent/capsule dynamic write targeting NK_Cabina is forbidden."}
    if _has_protected_non_staged_hint(raw_hints, is_leaf=is_leaf):
        return {"decision": "deny", "reason": "Python AST guard: dynamic mutation targeting protected NK paths is forbidden."}
    if ".staging/" in joined_hints and "lanes" in joined_hints:
        return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": "Python AST guard: unresolved dynamic write under .staging/lanes/ is forbidden."}
    return None


def _collect_tempfile_ctx(tree: ast.AST, symtab: Dict[str, List[ast.AST]]) -> Tuple[Set[str], Set[str], Set[str]]:
    t_mods, t_fns, shad = {"tempfile"}, {"gettempdir", "mkdtemp", "gettempdirb"}, {k.lower() for k in symtab}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            shad.add(node.name.lower())
        elif isinstance(node, ast.Import):
            for a in node.names:
                (t_mods if a.name.lower() == "tempfile" else shad).add((a.asname or a.name.split(".")[0]).lower())
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").lower()
            for a in node.names:
                (t_fns if (mod == "tempfile" and a.name.lower() in ("gettempdir", "mkdtemp", "gettempdirb")) else shad).add((a.asname or a.name).lower())
    return t_mods, t_fns, shad


def _is_os_environ_subscript(sub: ast.AST) -> bool:
    if not (isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Constant) and isinstance(sub.slice.value, str) and sub.slice.value.upper() in ("TEMP", "TMP")):
        return False
    val = sub.value
    return isinstance(val, ast.Attribute) and val.attr.lower() == "environ" and isinstance(val.value, ast.Name) and val.value.id.lower() in ("os", "nt", "posix")


def _is_os_getenv_or_environ_get(sub: ast.Call) -> bool:
    fn = sub.func
    if not (isinstance(fn, ast.Attribute) and bool(sub.args) and (_literal_str_from_node(sub.args[0]) or "").upper() in ("TEMP", "TMP")):
        return False
    if isinstance(fn.value, ast.Name) and fn.value.id.lower() in ("os", "nt", "posix") and fn.attr.lower() == "getenv":
        return True
    return fn.attr.lower() == "get" and isinstance(fn.value, ast.Attribute) and fn.value.attr.lower() == "environ"


def _is_os_environ_temp_expr(sub: ast.AST) -> bool:
    return _is_os_environ_subscript(sub) or (isinstance(sub, ast.Call) and _is_os_getenv_or_environ_get(sub))


def _is_unshadowed_temp_call(sub: ast.AST, t_mods: Set[str], t_fns: Set[str], shad: Set[str]) -> bool:
    if _is_os_environ_temp_expr(sub):
        return True
    if not isinstance(sub, ast.Call):
        return False
    fn = sub.func
    if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
        m = fn.value.id.lower()
        return m in t_mods and m not in shad and fn.attr.lower() in ("gettempdir", "mkdtemp", "gettempdirb")
    return isinstance(fn, ast.Name) and (fn_l := fn.id.lower()) in t_fns and fn_l not in shad


def _has_real_staging_or_tempfile_expr(node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], temp_ctx: Optional[Tuple[Set[str], Set[str], Set[str]]], visited: Set[str]) -> bool:
    t_mods, t_fns, shad = temp_ctx if temp_ctx is not None else ({"tempfile"}, {"gettempdir", "mkdtemp", "gettempdirb"}, {k.lower() for k in (symtab or {})})
    for sub in ast.walk(node):
        if (isinstance(sub, ast.Constant) and isinstance(sub.value, str) and _is_anchored_staging_hint(sub.value.replace("\\", "/").lower())) or _is_unshadowed_temp_call(sub, t_mods, t_fns, shad):
            return True
        if isinstance(sub, ast.Name) and symtab and sub.id not in visited:
            if any(_has_real_staging_or_tempfile_expr(b, symtab, temp_ctx, visited | {sub.id}) for b in symtab.get(sub.id, ())[:4]):
                return True
    return False


def _classify_dynamic_ast_hints(tgt: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]] = None, conv_id: str = "", temp_ctx: Optional[Tuple[Set[str], Set[str], Set[str]]] = None, *, project_root: Optional[Path] = None, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    _ = conv_id
    raw_hints = collect_resolved_ast_hints(tgt, symtab) if symtab is not None else _collect_string_hints(tgt)
    if (rule_denial := _deny_dynamic_hint_rule(raw_hints, " ".join(h.replace("\\", "/").lower() for h in raw_hints), is_leaf=is_leaf)) is not None:
        return rule_denial
    if project_root is not None and _is_cabina_workspace_root(project_root):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Python AST guard: dynamic write target is forbidden in Cabina Control Plane workspace."}
    if not has_unsafe_dynamic_ast(tgt, symtab) and _has_real_staging_or_tempfile_expr(tgt, symtab, temp_ctx, set()):
        return None
    return {"decision": "deny", "reason": "Python AST guard: unresolved dynamic write target is forbidden outside .staging/."}


def _deny_disallowed_ast_literal(lit: str, project_root: Path, *, is_leaf: bool = False) -> Dict[str, Any]:
    cand = _resolve_target_path(lit, project_root)
    if _cmd_mentions_nk_proget_online(lit) or _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _cmd_mentions_protected_local_appdata(lit) or _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if is_leaf and (leaf_den := _deny_leaf_cabina_write(cand, project_root, is_leaf=True)) is not None:
        return leaf_den
    if _is_cabina_workspace_root(project_root):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": f"Python AST guard: direct write outside Cabina state/lab/triage data is forbidden ({lit})."}
    return {"decision": "deny", "reason": f"Python AST guard: direct write/mutation outside .staging/ is forbidden ({lit})."}


def _deny_ast_lits_lane_if_needed(lits: Sequence[str], project_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    from _internal.nk_common.lane_registry import verify_lane_access
    from _internal.nk_common.paths import extract_lane_id_from_path, strip_staging_rel_parts

    for lit_val in lits:
        cand = _resolve_target_path(_strip_wrapping_quotes(lit_val).strip(), project_root)
        lane_id = extract_lane_id_from_path(cand) if _is_valid_staging_path(cand, project_root) else None
        if lane_id is None:
            continue
        idx, _rel, _raw = strip_staging_rel_parts(cand.parts)
        repo_root = Path(*cand.parts[:idx]) if idx > 0 else _resolve_effective_hub_root(_canonical_path(project_root))
        try:
            ok, code = verify_lane_access(repo_root, lane_id, conv_id)
        except (OSError, ValueError, TimeoutError) as exc:
            ok, code = False, str(exc)
        if not ok:
            return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '.staging/lanes/{lane_id}/' per conversation_id={conv_id!r} ({code})."}
    return None


def _resolve_ast_base_cand(tgt: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]]) -> List[str]:
    if symtab is not None:
        return resolve_ast_literals(tgt, symtab)
    lit = _literal_str_from_node(tgt)
    return [lit] if lit is not None else []


def _classify_ast_target_node(tgt: ast.AST, project_root: Path, symtab: Optional[Dict[str, List[ast.AST]]] = None, conv_id: str = "", temp_ctx: Optional[Tuple[Set[str], Set[str], Set[str]]] = None, *, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    """Valuta un nodo AST target letterale, risolto o dinamico contro Online lock, EX-06, Cabina RO, leaf, staging e lane."""
    lits = _resolve_ast_base_cand(tgt, symtab)
    if not lits:
        return _classify_dynamic_ast_hints(tgt, symtab=symtab, conv_id=conv_id, temp_ctx=temp_ctx, project_root=project_root, is_leaf=is_leaf)
    bad_lit = next((x for x in lits if not _is_target_write_allowed(x, project_root, is_leaf=is_leaf)), None)
    return _deny_disallowed_ast_literal(bad_lit, project_root, is_leaf=is_leaf) if bad_lit is not None else _deny_ast_lits_lane_if_needed(lits, project_root, conv_id)


def _check_inline_env_tamper(tree: ast.AST, os_aliases: Sequence[str] = ("os", "nt", "posix"), symtab: Optional[Dict[str, List[ast.AST]]] = None, env_aliases: Sequence[str] = ("environ", "environb")) -> Optional[Dict[str, Any]]:
    return check_inline_env_tamper(tree, os_aliases, symtab=symtab, env_aliases=env_aliases, resolve_lits_fn=resolve_ast_literals)


def _is_2pc_call_match(node: ast.Call, base_nm: str, attr_nm: str) -> bool:
    f_low, b_low = (attr_nm or base_nm).lower(), base_nm.lower()
    if _INLINE_2PC_FUNCS.intersection((f_low, b_low)) or (attr_nm and f_low == "atomic_write"):
        return True
    if attr_nm and f_low in ("commit", "prepare") and ("twophasecommitengine" in b_low or "engine" in b_low or "2pc" in b_low):
        return True
    return f_low == "getattr" and len(node.args) >= 2 and (_literal_str_from_node(node.args[1]) or "").lower() in _INLINE_2PC_FUNCS


def _check_inline_2pc_call(node: ast.Call, base_nm: str, attr_nm: str) -> Optional[Dict[str, Any]]:
    if not _is_2pc_call_match(node, base_nm, attr_nm):
        return None
    return {"decision": "deny", "reason_code": "INLINE_2PC_FORBIDDEN", "reason": f"Python AST guard: inline 2PC call {attr_nm or base_nm}() is forbidden; use CLI win32_2pc_engine.py."}


def _has_restricted_ns_prefix(raw: str) -> bool:
    return raw in ("_internal", "scripts") or raw.startswith(("nk_", "_internal.", "scripts."))


def _is_explicitly_restricted_mod(raw: str) -> bool:
    return _has_restricted_ns_prefix(raw) or any(raw == r or raw.startswith(r + ".") for r in _RESTRICTED_INLINE_MODULES)


def _is_restricted_module_name(mod_name: str) -> bool:
    raw = (mod_name or "").strip().lower()
    if not raw:
        return False
    return _is_explicitly_restricted_mod(raw) or raw not in _ALLOWED_INLINE_MODULES


def _import_denial(mod_raw: str, is_cabina: bool, detail: str) -> Dict[str, Any]:
    root_m = (mod_raw or "").strip().split(".", 1)[0].lower()
    code = "CABINA_CONTROL_PLANE_RO" if (is_cabina and root_m in _BLOCKED_EXEC_INLINE_MODS) else "INLINE_2PC_FORBIDDEN"
    return {"decision": "deny", "reason_code": code, "reason": detail}


def _check_import_node_restricted(n: ast.Import, *, is_cabina: bool = False) -> Optional[Dict[str, Any]]:
    for a in n.names:
        if _is_restricted_module_name(a.name):
            return _import_denial(a.name, is_cabina, f"Python AST guard: restricted module import {a.name!r} is forbidden in python -c/Temp (EX-01/D11).")
    return None


def _check_import_from_node_restricted(n: ast.ImportFrom, *, is_cabina: bool = False) -> Optional[Dict[str, Any]]:
    mod_nm = n.module or ""
    if n.level > 0 or not mod_nm or _is_restricted_module_name(mod_nm):
        return _import_denial(mod_nm, is_cabina, f"Python AST guard: restricted module import from {mod_nm!r} is forbidden in python -c/Temp (EX-01/D11).")
    for a in n.names:
        full = f"{mod_nm}.{a.name}".strip(".") if mod_nm else a.name
        if a.name.lower() in _INLINE_2PC_FUNCS or _is_explicitly_restricted_mod(full.lower()):
            return {"decision": "deny", "reason_code": "INLINE_2PC_FORBIDDEN", "reason": f"Python AST guard: inline 2PC/governance import {a.name} is forbidden (EX-01/D11)."}
    return None


def _walk_restricted_inline_imports(tree: ast.AST, *, is_cabina: bool = False) -> Optional[Dict[str, Any]]:
    for n in ast.walk(tree):
        if isinstance(n, ast.Import) and (den := _check_import_node_restricted(n, is_cabina=is_cabina)) is not None:
            return den
        if isinstance(n, ast.ImportFrom) and (den := _check_import_from_node_restricted(n, is_cabina=is_cabina)) is not None:
            return den
    return None


def _check_inline_2pc_import(tree: ast.AST, *, is_cabina: bool = False) -> Optional[Dict[str, Any]]:
    """Blocca importazioni inline verso moduli _internal*, scripts*, nk_*, 2PC/governance e class-scope (EX-01/D11)."""
    if _has_class_scope_import(tree):
        code = "CABINA_CONTROL_PLANE_RO" if is_cabina else "INLINE_2PC_FORBIDDEN"
        return {"decision": "deny", "reason_code": code, "reason": "Python AST guard: class-scoped import is forbidden in inline/Temp Python (EX-01/D11)."}
    return _walk_restricted_inline_imports(tree, is_cabina=is_cabina)


_ENV_MUT_ATTRS = frozenset(("update", "setdefault", "pop", "popitem", "clear", "refresh", "encodekey", "encodevalue", "decodekey", "decodevalue"))
_ENV_DUMP_ATTRS = frozenset(("items", "keys", "values", "copy", "__iter__", "__repr__", "__str__"))


def _is_blocked_env_key(val: str, is_cabina: bool) -> bool:
    return _is_gov_key_str(val) or (is_cabina and val.strip().lower().startswith("git_"))


def _has_class_scope_import(tree: ast.AST) -> bool:
    return any(isinstance(cur, (ast.Import, ast.ImportFrom)) for cur in _iter_class_scope_nodes(tree))


def _is_env_target_expr(expr: ast.AST, os_set: Set[str], env_names: Set[str]) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id.lower() in env_names
    return isinstance(expr, ast.Attribute) and expr.attr.lower() in ("environ", "environb") and isinstance(expr.value, ast.Name) and expr.value.id.lower() in os_set


def _collect_os_and_env_aliases(tree: ast.AST, os_al: Sequence[str], env_al: Sequence[str], cls_vals: Set[int]) -> Tuple[Set[str], Set[str]]:
    name_edges: Dict[str, List[str]] = {}
    env_attr_assigns: List[Tuple[str, str]] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and id(n.value) not in cls_vals:
            tgt = n.targets[0].id.lower()
            if isinstance(n.value, ast.Name):
                name_edges.setdefault(n.value.id.lower(), []).append(tgt)
            elif isinstance(n.value, ast.Attribute) and n.value.attr.lower() in ("environ", "environb") and isinstance(n.value.value, ast.Name):
                env_attr_assigns.append((n.value.value.id.lower(), tgt))
    os_set = _propagate_name_aliases(name_edges, _lower_set(os_al, ("os", "nt", "posix")))
    env_seeds = _lower_set(env_al, ("environ", "environb")) | {tgt for owner, tgt in env_attr_assigns if owner in os_set}
    return os_set, _propagate_name_aliases(name_edges, env_seeds)


def _is_env_write_stmt_violation(n: ast.AST, os_set: Set[str], env_names: Set[str], *, is_cabina: bool = False) -> bool:
    if isinstance(n, ast.AugAssign):
        return _is_env_target_expr(n.target, os_set, env_names) or (isinstance(n.target, ast.Subscript) and _is_env_target_expr(n.target.value, os_set, env_names))
    if isinstance(n, ast.AnnAssign):
        return isinstance(n.target, ast.Subscript) and _is_env_target_expr(n.target.value, os_set, env_names)
    if isinstance(n, ast.Subscript) and isinstance(n.ctx, (ast.Store, ast.Del)) and _is_env_target_expr(n.value, os_set, env_names):
        return not (isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str)) or _is_blocked_env_key(n.slice.value, is_cabina)
    return False


def _node_violates_env_alias(n: ast.AST, os_set: Set[str], env_names: Set[str], ok_env_ids: Set[int], *, is_cabina: bool = False) -> bool:
    if _is_env_write_stmt_violation(n, os_set, env_names, is_cabina=is_cabina):
        return True
    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id.lower() in env_names:
        return id(n) not in ok_env_ids
    if not isinstance(n, ast.Attribute):
        return False
    al = n.attr.lower()
    if (al in _ENV_MUT_ATTRS or al in _ENV_DUMP_ATTRS or isinstance(n.ctx, (ast.Store, ast.Del))) and _is_env_target_expr(n.value, os_set, env_names):
        return True
    return al in ("environ", "environb") and isinstance(n.value, ast.Name) and n.value.id.lower() in os_set and id(n) not in ok_env_ids


def _check_env_method_alias_or_clear(tree: ast.AST, os_al: Sequence[str], env_al: Sequence[str], *, is_cabina: bool = False) -> Optional[Dict[str, Any]]:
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
    ok_env_ids = attr_ids | {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Subscript)} | assign_ids | cmp_ids
    if not any(_node_violates_env_alias(n, os_set, env_names, ok_env_ids, is_cabina=is_cabina) for n in ast.walk(tree)):
        return None
    return {"decision": "deny", "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE", "reason": "Python AST guard: inline os.environ mutator alias, clear/popitem, or escape is forbidden ([RULE-00])."}


def _check_inline_pre_ast(tree: ast.AST, os_al: Sequence[str] = ("os", "nt", "posix"), symtab: Optional[Dict[str, List[ast.AST]]] = None, env_al: Sequence[str] = ("environ", "environb"), *, is_cabina: bool = False) -> Optional[Dict[str, Any]]:
    return (
        check_csrf_env_read_or_dump(tree, os_al, symtab=symtab, env_aliases=env_al, resolve_lits_fn=resolve_ast_literals)
        or _check_inline_env_tamper(tree, os_al, symtab=symtab, env_aliases=env_al)
        or _check_env_method_alias_or_clear(tree, os_al, env_al, is_cabina=is_cabina)
        or _check_inline_2pc_import(tree, is_cabina=is_cabina)
    )


def _call_path_args(node: ast.Call, pos_limit: int, kw_names: Tuple[str, ...]) -> List[ast.AST]:
    return list(node.args[:pos_limit]) + [kw.value for kw in node.keywords if kw.arg is None or kw.arg in kw_names]


def _open_mode_from_call(node: ast.Call, mode_idx: int = 1) -> str:
    if any(kw.arg is None for kw in node.keywords):
        return "__dynamic__"
    mode_val = _literal_str_from_node(node.args[mode_idx]) if len(node.args) > mode_idx else "r"
    if len(node.args) > mode_idx and mode_val is None:
        return "__dynamic__"
    for kw in node.keywords:
        if kw.arg == "mode":
            return lit_m if (lit_m := _literal_str_from_node(kw.value)) is not None else "__dynamic__"
    return mode_val or "r"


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
    args = _call_path_args(node, 2, ("target", "target_dir", "src", "dst")) if func_low in _PATH_TARGET_ARG_METHODS else _call_path_args(node, 1, ("self", "path"))
    return args or ([node.func.value] if isinstance(node.func, ast.Attribute) else [])


def _path_method_targets(node: ast.Call, func_low: str, path_set: Optional[Set[str]] = None, symtab: Optional[Dict[str, List[ast.AST]]] = None) -> List[ast.AST]:
    if _is_unbound_path_call(node, path_set, symtab):
        return _unbound_path_method_targets(node, func_low)
    owner = [node.func.value] if isinstance(node.func, ast.Attribute) else []
    return owner + (_call_path_args(node, 1, ("target", "target_dir")) if func_low in _PATH_TARGET_ARG_METHODS else [])


def _bound_path_attr_targets(b: ast.Attribute, node: ast.Call, symtab: Dict[str, List[ast.AST]], path_set: Set[str]) -> Optional[List[ast.AST]]:
    al = b.attr.lower()
    is_unb = _is_unbound_path_cls(b.value, symtab, path_set, set())
    if _is_path_mut_or_arg_copy(node, al):
        if is_unb:
            return _call_path_args(node, 2, ("target", "target_dir", "src", "dst")) if al in _PATH_TARGET_ARG_METHODS else _call_path_args(node, 1, ("self", "path"))
        return [b.value] + (_call_path_args(node, 1, ("target", "target_dir")) if al in _PATH_TARGET_ARG_METHODS else [])
    if al == "open" and not _is_readonly_mode_str(_open_mode_from_call(node, 1 if is_unb else 0)):
        return _call_path_args(node, 1, ("file", "self")) if is_unb else [b.value]
    return None


def _match_bound_path_binding(b: ast.AST, node: ast.Call, symtab: Dict[str, List[ast.AST]], path_set: Set[str], nxt_vis: Set[str]) -> Optional[List[ast.AST]]:
    if isinstance(b, ast.Attribute):
        return _bound_path_attr_targets(b, node, symtab, path_set)
    if isinstance(b, ast.Name):
        return _resolve_bound_path_method_targets(ast.Call(func=b, args=node.args, keywords=node.keywords), symtab, path_set, nxt_vis)
    return None


def _resolve_bound_path_method_targets(node: ast.Call, symtab: Optional[Dict[str, List[ast.AST]]], path_set: Set[str], visited: Optional[Set[str]] = None) -> Optional[List[ast.AST]]:
    """Risolve alias di metodo Path (inclusi copy, unbound e transitivi) del tipo w = p.write_text; w('...')."""
    if not (isinstance(node.func, ast.Name) and symtab):
        return None
    vis = visited if visited is not None else set()
    if node.func.id in vis:
        return None
    nxt_vis = vis | {node.func.id}
    for b in symtab.get(node.func.id, ()):
        if (hit := _match_bound_path_binding(b, node, symtab, path_set, nxt_vis)) is not None:
            return hit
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


def _is_path_mut_or_arg_copy(node: ast.Call, func_low: str) -> bool:
    return func_low in _PATH_MUTATION_METHODS or (func_low == "copy" and bool(node.args or node.keywords))


def _normalize_sqlite_connect_args(node: ast.Call) -> List[ast.AST]:
    sq_args = _call_path_args(node, 1, ("database", "file"))
    if not sq_args:
        return [ast.Constant(value="__sqlite_empty__")]
    return [ast.Constant(value="__sqlite_empty__") if ((lit := _literal_str_from_node(a)) is not None and not lit.strip()) else a for a in sq_args]


def _extract_attr_fallback_targets(node: ast.Call, base_low: str, func_low: str, symtab: Optional[Dict[str, List[ast.AST]]], os_aliases: Sequence[str], shutil_aliases: Sequence[str], path_set: Set[str]) -> Optional[List[ast.AST]]:
    if func_low == "open" and base_low not in _lower_set(os_aliases, ("os", "nt", "posix", "tarfile")):
        return _path_open_targets(node, path_set, symtab)
    if func_low == "replace" and is_benign_str_replace_call(node, base_low, func_low, symtab, _lower_set(os_aliases, ("os", "nt", "posix")), _lower_set(shutil_aliases, ("shutil",)), path_set):
        return []
    return _path_method_targets(node, func_low, path_set, symtab) if _is_path_mut_or_arg_copy(node, func_low) else None


def _extract_sqlite_or_shutil_targets(node: ast.Call, base_low: str, func_low: str, attr_nm: str, sqlite_aliases: Tuple[FrozenSet[str], FrozenSet[str]]) -> List[ast.AST]:
    if func_low in ("copyfile", "copytree", "rmtree", "unpack_archive"):
        return _call_path_args(node, 2, ("src", "dst", "path", "filename", "extract_dir"))
    sq_mods, sq_conns = sqlite_aliases
    is_sq = (attr_nm and func_low == "connect" and base_low in sq_mods) or (not attr_nm and base_low in sq_conns)
    return _normalize_sqlite_connect_args(node) if is_sq else []


def _extract_fallback_mutation_targets(node: ast.Call, base_low: str, func_low: str, attr_nm: str, symtab: Optional[Dict[str, List[ast.AST]]], os_aliases: Sequence[str], path_set: Set[str], shutil_aliases: Sequence[str] = ("shutil",), sqlite_aliases: Tuple[FrozenSet[str], FrozenSet[str]] = (frozenset(("sqlite3",)), frozenset())) -> List[ast.AST]:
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


def _is_write_only_open_mode(mode_str: Optional[str]) -> bool:
    return bool(mode_str) and any(ch in (low := mode_str.lower()) for ch in ("w", "a", "x")) and "r" not in low and "+" not in low


def _symtab_attr_readonly_targets(node: ast.Call, symtab: Dict[str, List[ast.AST]]) -> List[ast.AST]:
    if not (isinstance(node.func, ast.Name) and symtab):
        return []
    for b in symtab.get(node.func.id, ()):
        if isinstance(b, ast.Attribute) and b.attr.lower() in ("open", "read_text", "read_bytes"):
            return [b.value]
    return []


def _extract_call_readonly_targets(node: ast.Call, base_nm: str, attr_nm: str, symtab: Dict[str, List[ast.AST]], os_al: Sequence[str], path_al: Sequence[str], io_al: Sequence[str], open_al: Sequence[str]) -> List[ast.AST]:
    """Estrae i target di chiamate read-only open/Path.open/read_text/read_bytes per audit EX-06."""
    if symtab_binds_open_fn(node, symtab, io_al, open_al):
        return [] if _is_write_only_open_mode(_open_mode_from_call(node, 1)) else _resolve_open_io_targets(node, symtab, include_readonly=True)
    path_set, func_low, base_low = _lower_set(path_al, tuple(_PATH_CLS_NAMES)), (attr_nm or base_nm).lower(), base_nm.lower()
    if attr_nm and func_low == "open" and base_low not in _lower_set(os_al, ("os", "nt", "posix", "tarfile")):
        m_idx = 1 if _is_unbound_path_call(node, path_set, symtab) else 0
        return [] if _is_write_only_open_mode(_open_mode_from_call(node, m_idx)) else _path_open_targets(node, path_set, symtab, include_readonly=True)
    if attr_nm and func_low in ("read_text", "read_bytes"):
        if _is_unbound_path_call(node, path_set, symtab):
            return _unbound_path_method_targets(node, func_low)
        return [node.func.value] if isinstance(node.func, ast.Attribute) else []
    return _symtab_attr_readonly_targets(node, symtab)


def _joined_hints_sensitive(hints: List[str], project_root: Path) -> bool:
    joined = " ".join(h.replace("\\", "/").lower() for h in hints)
    if any(is_sensitive_read_target(h, project_root) for h in hints) or _cmd_mentions_protected_local_appdata(joined):
        return True
    if "localappdata" in joined and ("nk_hub" in joined or "nk_holdout" in joined):
        return True
    if ".gemini" in joined and ("config" in joined or "settings.json" in joined):
        return True
    return any(tok in joined for tok in ("oracle_holdout", "tests_holdout_lock.json", "oracle_lock_holdout.json"))


def _is_allowed_dynamic_ro_expr(tgt: ast.AST, project_root: Path, symtab: Dict[str, List[ast.AST]], temp_ctx: Optional[Tuple[Set[str], Set[str], Set[str]]]) -> bool:
    if has_unsafe_dynamic_ast(tgt, symtab) or not _has_real_staging_or_tempfile_expr(tgt, symtab, temp_ctx, set()):
        return False
    return not _joined_hints_sensitive(collect_resolved_ast_hints(tgt, symtab), project_root)


def _check_readonly_ast_target(tgt: ast.AST, project_root: Path, symtab: Dict[str, List[ast.AST]], temp_ctx: Optional[Tuple[Set[str], Set[str], Set[str]]] = None) -> Optional[Dict[str, Any]]:
    lits = _resolve_ast_base_cand(tgt, symtab)
    if not lits:
        if _is_allowed_dynamic_ro_expr(tgt, project_root, symtab, temp_ctx):
            return None
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Python AST guard: unresolved dynamic read target in open/read_text/read_bytes is denied fail-closed (D11)."}
    for lit in lits:
        if is_sensitive_read_target(lit, project_root):
            return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": f"Python AST guard: read access to sensitive target ({lit}) is denied (EX-06)."}
    return None


def _inspect_single_call_node(node: ast.Call, project_root: Path, conv_id: str, symtab: Dict[str, List[ast.AST]], with_sym: Dict[str, List[ast.AST]], aliases: Tuple[Set[str], Set[str], Set[str], Set[str], Any, Any, Any], temp_ctx: Tuple[Set[str], Set[str], Set[str]], sink_ctx: Dict[str, Set[str]], classify_fn: Any, *, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    os_al, sh_al, os_mut_al, path_al, io_al, open_al, sq_al = aliases
    base_nm, attr_nm = _get_call_name(node)
    if (tpc_denial := _check_inline_2pc_call(node, base_nm, attr_nm)) is not None:
        return tpc_denial
    if (sink_denial := check_dangerous_sink_call(node, base_nm, attr_nm, with_sym, os_al, sink_ctx, classify_fn)) is not None:
        return sink_denial
    for ro_tgt in _extract_call_readonly_targets(node, base_nm, attr_nm, symtab, os_al, path_al, io_al, open_al):
        if (ro_den := _check_readonly_ast_target(ro_tgt, project_root, symtab, temp_ctx=temp_ctx)) is not None:
            return ro_den
    if is_archive_ctor_call(node, with_sym, sink_ctx):
        return None
    for tgt in _extract_call_mutation_targets(node, base_nm, attr_nm, symtab, os_al, sh_al, os_mut_al, path_al, io_al, open_al, sqlite_aliases=sq_al):
        if (denial := _classify_ast_target_node(tgt, project_root, symtab=symtab, conv_id=conv_id, temp_ctx=temp_ctx, is_leaf=is_leaf)) is not None:
            return denial
    return None


def inspect_python_source_mutations(source_code: str, project_root: Path, conv_id: str = "", *, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    """Ispeziona il sorgente Python con ast.parse fail-closed su SyntaxError (EX-03)."""
    if not source_code or not source_code.strip():
        return None
    try:
        tree = ast.parse(source_code)
    except (SyntaxError, ValueError, RecursionError) as exc:
        return {"decision": "deny", "reason_code": "PYTHON_AST_SYNTAX_ERROR", "reason": f"Python AST guard: unparseable inline/Temp Python source is blocked fail-closed ({exc})."}
    os_al, sh_al, os_mut_al, path_al = collect_ast_import_aliases(tree)
    io_al, open_al, env_al = collect_ast_extra_aliases(tree)
    sq_al = collect_sqlite_aliases(tree)
    symtab = build_ast_symtab(tree)
    if (env_denial := _check_inline_pre_ast(tree, os_al, symtab=symtab, env_al=env_al, is_cabina=_is_cabina_workspace_root(project_root))) is not None:
        return env_denial
    temp_ctx, sink_ctx, with_sym = _collect_tempfile_ctx(tree, symtab), collect_sink_aliases(tree), build_with_symtab(tree, symtab)

    def _classify_fn(tgt: ast.AST) -> Optional[Dict[str, Any]]:
        return _classify_ast_target_node(tgt, project_root, symtab=with_sym, conv_id=conv_id, temp_ctx=temp_ctx, is_leaf=is_leaf)

    aliases = (os_al, sh_al, os_mut_al, path_al, io_al, open_al, sq_al)
    for node in ast.walk(tree):
        if (dunder_den := check_dunder_escape_attr(node)) is not None:
            return dunder_den
        if isinstance(node, ast.Call) and (den := _inspect_single_call_node(node, project_root, conv_id, symtab, with_sym, aliases, temp_ctx, sink_ctx, _classify_fn, is_leaf=is_leaf)) is not None:
            return den
    return _check_inline_post_ast(tree, aliases, project_root)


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


def inspect_script_file_ast(script_token: str, project_root: Path, conv_id: str = "", *, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    """Verifica via AST qualsiasi file invocato da Python in scratch/Temp (tokenize.open fail-closed)."""
    if not (cleaned := _strip_wrapping_quotes(script_token).strip()):
        return None
    cand = _resolve_target_path(expand_temp_env_vars(cleaned), project_root)
    source, denial = _read_script_source_guarded(cand, _is_valid_staging_path(cand, project_root))
    return inspect_python_source_mutations(source, project_root, conv_id=conv_id, is_leaf=is_leaf) if source is not None else denial


inspect_python_script_file = inspect_script_file_ast
