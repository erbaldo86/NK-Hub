# -*- coding: utf-8 -*-
"""Helper di estrazione payload, EX-01/EX-06, anchored .staging e guardie 2PC per ast_inline_guard."""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import _collect_string_hints, _get_call_name, check_inline_env_tamper
from _internal.nk_hook_gate.constants import _PROD_DIR_PREFIXES, _PROTECTED_PROJECT_SEGMENTS, _PROTECTED_ROOT_FILENAMES, _strip_wrapping_quotes
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _cmd_mentions_nk_proget_online, _cmd_mentions_protected_local_appdata, _deny_local_appdata_nk,
    _deny_online_readonly, _has_ancestor_reparse_escape, _has_ntfs_ads_stream, _is_nk_proget_locale_target,
    _is_nk_proget_online_target, _is_protected_local_appdata_nk_path, _is_safe_temp_marker_path, _is_valid_staging_path,
    _is_whitelisted_outside_staging, _resolve_effective_hub_root, _resolve_target_path,
)
from _internal.nk_hook_gate.shell_redaction import collect_resolved_ast_hints, has_unsafe_dynamic_ast, resolve_ast_literals

_PY_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_PY_ARG_FLAGS = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_PY_C_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*c(.*)$", re.IGNORECASE)
_PATH_MUTATION_METHODS = frozenset(("write_text", "write_bytes", "replace", "rename", "unlink", "rmdir", "mkdir", "touch", "chmod", "symlink_to", "hardlink_to", "link_to"))
_PATH_TARGET_ARG_METHODS = frozenset(("replace", "rename", "symlink_to", "hardlink_to", "link_to"))
_PROTECTED_HINTS = tuple(_PROTECTED_PROJECT_SEGMENTS) + ("nk_tracking", "oracle_lock", "quality_baseline", "patch_notes", ".wal", "nk_external_projects", "nk proget", "nk_hub", "nk_holdout")
_INLINE_2PC_FUNCS = frozenset((
    "promote_staging_to_production", "win32_atomic_replace", "quarantine_staging", "twophasecommitengine",
    "run_commit_train_promote", "append_commit_train_entry", "consolidate_post_commit", "close_active_tensor_session_post_commit",
    "materialize_changelog_fragments", "release_lane", "update_baseline_metrics", "mint_governance_token",
    "ensure_governance_hmac_key", "sign_report_payload", "verify_governance_token", "authorize_governance_override",
    "issue_session_grant", "sign_l0_gate_record", "mint_bound_ephemeral_token", "tokenbroker",
))
_RESTRICTED_INLINE_MODULES = (
    "_internal.win32_2pc_engine", "_internal.tensor_rsi", "_internal.nk_hook_gate", "_internal.nk_common.oracle_lock",
    "_internal.nk_common.lane_registry", "_internal.nk_common.commit_train_store", "_internal.nk_common.io",
    "_internal.nk_common.report_signing", "_internal.nk_common.session_grant_store", "_internal.nk_common.autonomous_queue",
    "_internal.nk_common.command_ledger", "_internal.nk_sovereign_mcp", "win32_2pc_engine", "tensor_rsi",
    "nk_transcript_tools", "nk_hook_gate", "nk_sovereign_mcp",
)


def _norm_py_verb(tok: str) -> str:
    """Normalizza il nome dell'eseguibile Python rimuovendo &, parentesi, percorso e .exe."""
    base = os.path.basename(_strip_wrapping_quotes(tok).lstrip("&({").rstrip(")}").strip("\"'").replace("\\", "/")).lower()
    return base[:-4] if base.endswith(".exe") else base


def _consume_py_c_flag(words: List[str], idx: int, payloads: List[str], skip_indices: Set[int]) -> bool:
    """Riconosce flag inline Python -c o combinati (-Bc, -Pc, -Rc, -c'code') estraendo il codice."""
    if not (m := _PY_C_FLAG_RE.match(words[idx])):
        return False
    skip_indices.add(idx)
    if inline_tail := m.group(1):
        payloads.append(inline_tail)
    elif idx + 1 < len(words):
        payloads.append(words[idx + 1])
        skip_indices.add(idx + 1)
    return True


def extract_python_inline_c_payloads(tokens: Sequence[Tuple[str, str, bool]]) -> Tuple[List[str], Set[int]]:
    """Isola gli argomenti inline di python/py/pythonw/pyw -c/-Bc/-Pc ignorando powershell -Command."""
    if not tokens:
        return [], set()
    words, first_idx = [u for _, u, _ in tokens], 0
    while first_idx < len(words) and words[first_idx] in ("&", "(", "{", "$(", "@("):
        first_idx += 1
    if first_idx >= len(words) or _norm_py_verb(words[first_idx]) not in _PY_VERBS:
        return [], set()
    payloads, skip_indices, i, n = [], set(), first_idx + 1, len(words)
    while i < n:
        wl = words[i].lower()
        if _consume_py_c_flag(words, i, payloads, skip_indices):
            break
        if wl in _PY_ARG_FLAGS:
            i += 2
            continue
        if not wl.startswith("-"):
            break
        i += 1
    return payloads, skip_indices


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


def _is_target_write_allowed(target_str: str, project_root: Path) -> bool:
    """Verifica se il percorso target ricade in .staging/, scratch/ o tempdir sicuri."""
    if not (cleaned := _strip_wrapping_quotes(target_str).strip()):
        return True
    if _has_ntfs_ads_stream(cleaned) or _has_ancestor_reparse_escape(cleaned, project_root) or _cmd_mentions_nk_proget_online(cleaned) or _cmd_mentions_protected_local_appdata(cleaned):
        return False
    cand = _resolve_target_path(cleaned, project_root)
    if _is_nk_proget_online_target(cand) or _is_protected_local_appdata_nk_path(cand):
        return False
    return True if (_is_valid_staging_path(cand, project_root) or _is_whitelisted_outside_staging(cand, project_root)) else _is_non_staged_target_allowed(cand, cleaned, project_root)


def _is_anchored_staging_hint(hn: str) -> bool:
    if ".." in hn or (not hn.startswith((".staging/", "./.staging/")) and "/.staging/" not in hn):
        return False
    return not any(bad in hn.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES)


def _has_protected_non_staged_hint(raw_hints: Sequence[str]) -> bool:
    for raw_h in raw_hints:
        hn = raw_h.replace("\\", "/").lower()
        if ".." in hn or _cmd_mentions_protected_local_appdata(hn):
            return True
        if not _is_anchored_staging_hint(hn) and (any(ph in hn for ph in _PROTECTED_HINTS) or any(fn in hn for fn in _PROTECTED_ROOT_FILENAMES)):
            return True
    return False


def _deny_dynamic_hint_rule(raw_hints: Sequence[str], joined_hints: str) -> Optional[Dict[str, Any]]:
    if _cmd_mentions_nk_proget_online(joined_hints) or ("nk proget" in joined_hints and "online" in joined_hints):
        return _deny_online_readonly()
    if _cmd_mentions_protected_local_appdata(joined_hints):
        return _deny_local_appdata_nk()
    if _has_protected_non_staged_hint(raw_hints):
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


def _classify_dynamic_ast_hints(tgt: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]] = None, conv_id: str = "", temp_ctx: Optional[Tuple[Set[str], Set[str], Set[str]]] = None) -> Optional[Dict[str, Any]]:
    _ = conv_id
    raw_hints = collect_resolved_ast_hints(tgt, symtab) if symtab is not None else _collect_string_hints(tgt)
    if (rule_denial := _deny_dynamic_hint_rule(raw_hints, " ".join(h.replace("\\", "/").lower() for h in raw_hints))) is not None:
        return rule_denial
    if not has_unsafe_dynamic_ast(tgt, symtab) and _has_real_staging_or_tempfile_expr(tgt, symtab, temp_ctx, set()):
        return None
    return {"decision": "deny", "reason": "Python AST guard: unresolved dynamic write target is forbidden outside .staging/."}


def _deny_disallowed_ast_literal(lit: str, project_root: Path) -> Dict[str, Any]:
    cand = _resolve_target_path(lit, project_root)
    if _cmd_mentions_nk_proget_online(lit) or _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _cmd_mentions_protected_local_appdata(lit) or _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    return {"decision": "deny", "reason": f"Python AST guard: direct write/mutation outside .staging/ is forbidden ({lit})."}


def _deny_ast_lits_lane_if_needed(lits: Sequence[str], project_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    from _internal.nk_common.lane_paths import extract_lane_id_from_path, strip_staging_rel_parts
    from _internal.nk_common.lane_registry import verify_lane_access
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


def _classify_ast_target_node(tgt: ast.AST, project_root: Path, symtab: Optional[Dict[str, List[ast.AST]]] = None, conv_id: str = "", temp_ctx: Optional[Tuple[Set[str], Set[str], Set[str]]] = None) -> Optional[Dict[str, Any]]:
    """Valuta un nodo AST target letterale, risolto o dinamico contro Online lock, EX-06, staging e lane."""
    lits = _resolve_ast_base_cand(tgt, symtab)
    if not lits:
        return _classify_dynamic_ast_hints(tgt, symtab=symtab, conv_id=conv_id, temp_ctx=temp_ctx)
    bad_lit = next((x for x in lits if not _is_target_write_allowed(x, project_root)), None)
    return _deny_disallowed_ast_literal(bad_lit, project_root) if bad_lit is not None else _deny_ast_lits_lane_if_needed(lits, project_root, conv_id)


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


def _is_restricted_module_name(mod_name: str) -> bool:
    ml = (mod_name or "").strip().lower()
    if ml.startswith("scripts."):
        ml = ml[len("scripts.") :]
    return any(ml == r or ml.startswith(r + ".") for r in _RESTRICTED_INLINE_MODULES)


def _check_import_node_restricted(n: ast.Import) -> Optional[Dict[str, Any]]:
    for a in n.names:
        if _is_restricted_module_name(a.name):
            return {"decision": "deny", "reason_code": "INLINE_2PC_FORBIDDEN", "reason": f"Python AST guard: restricted module import {a.name!r} is forbidden in python -c/Temp (EX-01)."}
    return None


def _check_import_from_node_restricted(n: ast.ImportFrom) -> Optional[Dict[str, Any]]:
    mod_nm = n.module or ""
    if _is_restricted_module_name(mod_nm):
        return {"decision": "deny", "reason_code": "INLINE_2PC_FORBIDDEN", "reason": f"Python AST guard: restricted module import from {mod_nm!r} is forbidden in python -c/Temp (EX-01)."}
    for a in n.names:
        full = f"{mod_nm}.{a.name}".strip(".") if mod_nm else a.name
        if a.name.lower() in _INLINE_2PC_FUNCS or _is_restricted_module_name(full):
            return {"decision": "deny", "reason_code": "INLINE_2PC_FORBIDDEN", "reason": f"Python AST guard: inline 2PC/governance import {a.name} is forbidden (EX-01)."}
    return None


def _walk_restricted_inline_imports(tree: ast.AST) -> Optional[Dict[str, Any]]:
    for n in ast.walk(tree):
        if isinstance(n, ast.Import) and (den := _check_import_node_restricted(n)) is not None:
            return den
        if isinstance(n, ast.ImportFrom) and (den := _check_import_from_node_restricted(n)) is not None:
            return den
    return None


def _check_inline_2pc_import(tree: ast.AST) -> Optional[Dict[str, Any]]:
    """Blocca importazioni inline verso moduli 2PC, governance, lock, hook_gate e report_signing (EX-01)."""
    return _walk_restricted_inline_imports(tree)


def _check_inline_pre_ast(tree: ast.AST, os_al: Sequence[str] = ("os", "nt", "posix"), symtab: Optional[Dict[str, List[ast.AST]]] = None, env_al: Sequence[str] = ("environ", "environb")) -> Optional[Dict[str, Any]]:
    return _check_inline_env_tamper(tree, os_al, symtab=symtab, env_aliases=env_al) or _check_inline_2pc_import(tree)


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
