# [ROLE]: Pure-stdlib AST guards for CSRF/env secret access, LS_ADDRESS tamper, and env dumps.
"""Guardie AST pure-stdlib (-I -S) per confidenzialita env, anti-tamper e blocco env dump."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate.ast_mut_call_resolver import (
    _ENV_VAR_NAMES,
    _collect_string_hints,
    _expr_references_alias,
    _get_call_name,
    _is_mod_receiver,
    _lower_set,
)

_CSRF_KEY_LOW = "antigravity_csrf_token"
_LS_ADDR_KEY_LOW = "antigravity_ls_address"
_ENV_DUMP_METHODS = frozenset(("items", "keys", "values", "copy"))
_ENV_DUMP_WRAPPERS = frozenset(
    "dict list tuple set frozenset print repr str sorted iter "
    "reversed enumerate vars zip map filter".split()
)
_GOV_ENV_HINT_EXACT = frozenset(
    "nk_allow_governance_override nk_holdout_dir proget_root nk_proget_root "
    "nk_hooks_temp_dir antigravity_conversation_id nk_conversation_id "
    "antigravity_csrf_token antigravity_ls_address localappdata temp tmp "
    "pythonpath pythonstartup pythonpycacheprefix nk_journal_v3_hmac_key_path "
    "nk_parallel_dir nk_policy_mode".split()
)
_GOV_ENV_HINT_PREFIXES = ("nk_governance_", "nk_tensor_", "nk_lane_", "nk_commit_train_")
_ENV_SECRET_REASONS = {
    "CSRF_TOKEN_ACCESS_DENIED": (
        "Python AST guard: explicit/dynamic read or access of ANTIGRAVITY_CSRF_TOKEN is forbidden."
    ),
    "LS_ADDRESS_TAMPER_DENIED": (
        "Python AST guard: tampering with ANTIGRAVITY_LS_ADDRESS is forbidden."
    ),
    "ENV_DUMP_DENIED": "Python AST guard: full os.environ dump/iteration is forbidden.",
}


@dataclass(frozen=True)
class _EnvCallFlags:
    base_low: str
    attr_nm: str
    func_low: str
    is_os_fn: bool
    is_env_recv: bool


def _is_gov_key_str(val: str) -> bool:
    h = val.strip().lower()
    return (
        (h.startswith("nk_") and h != "nk_model_profile")
        or h in _GOV_ENV_HINT_EXACT
        or h.startswith(_GOV_ENV_HINT_PREFIXES)
    )


def _subnode_has_gov_resolved(
    sub: ast.AST, eff_sym: Dict[str, List[ast.AST]], resolve_lits_fn: Any
) -> bool:
    if resolve_lits_fn is None:
        return False
    return any(_is_gov_key_str(lit) for lit in resolve_lits_fn(sub, eff_sym))


def _node_has_gov_env_hint(
    node: ast.AST,
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
    visited: Optional[Set[str]] = None,
) -> bool:
    if any(_is_gov_key_str(s) for s in _collect_string_hints(node)):
        return True
    vis = visited if visited is not None else set()
    eff_sym = symtab if symtab is not None else {}
    for sub in ast.walk(node):
        if _subnode_has_gov_resolved(sub, eff_sym, resolve_lits_fn):
            return True
        if isinstance(sub, ast.Name) and symtab and sub.id not in vis:
            nxt = vis | {sub.id}
            if any(
                _node_has_gov_env_hint(b, symtab, resolve_lits_fn, nxt)
                for b in symtab.get(sub.id, ())[:4]
            ):
                return True
    return False


def _const_matches_env_key(node: ast.AST, target_key_low: str) -> bool:
    if not (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))):
        return False
    txt = (
        node.value.decode("utf-8", errors="ignore") if isinstance(node.value, bytes) else node.value
    )
    return target_key_low in txt.lower()


def _subnode_matches_resolved_key(
    sub: ast.AST,
    target_key_low: str,
    eff_sym: Dict[str, List[ast.AST]],
    resolve_lits_fn: Any,
) -> bool:
    if resolve_lits_fn is None:
        return False
    return any(target_key_low in str(lit).lower() for lit in resolve_lits_fn(sub, eff_sym))


def _symtab_name_references_env_key(
    sub: ast.AST,
    target_key_low: str,
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
    vis: Set[str],
) -> bool:
    if not (isinstance(sub, ast.Name) and symtab and sub.id not in vis):
        return False
    nxt = vis | {sub.id}
    return any(
        _node_references_env_key(b, target_key_low, symtab, resolve_lits_fn, nxt)
        for b in symtab.get(sub.id, ())[:4]
    )


def _node_references_env_key(
    node: ast.AST,
    target_key_low: str,
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
    visited: Optional[Set[str]] = None,
) -> bool:
    if any(_const_matches_env_key(sub, target_key_low) for sub in ast.walk(node)):
        return True
    if any(target_key_low in s.lower() for s in _collect_string_hints(node)):
        return True
    vis = visited if visited is not None else set()
    eff_sym = symtab if symtab is not None else {}
    for sub in ast.walk(node):
        if _subnode_matches_resolved_key(sub, target_key_low, eff_sym, resolve_lits_fn):
            return True
        if _symtab_name_references_env_key(sub, target_key_low, symtab, resolve_lits_fn, vis):
            return True
    return False


def _is_dynamic_or_csrf_key(
    node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]], resolve_lits_fn: Any
) -> bool:
    """True se la chiave env tocca CSRF o e dinamica/non-statica (fail-closed)."""
    if _node_references_env_key(node, _CSRF_KEY_LOW, symtab, resolve_lits_fn):
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return False
    if resolve_lits_fn is not None:
        lits = resolve_lits_fn(node, symtab or {})
        if lits and all(isinstance(x, (str, bytes)) for x in lits):
            return any(
                _CSRF_KEY_LOW
                in (x.decode("utf-8", "ignore") if isinstance(x, bytes) else x).lower()
                for x in lits
            )
    return True


def _is_environ_expr(
    node: ast.AST,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
    visited: Set[str],
) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr.lower() in _ENV_VAR_NAMES and _expr_references_alias(
            node.value, symtab, os_set, visited
        )
    if isinstance(node, ast.Name):
        if node.id.lower() in env_set:
            return True
        if symtab and node.id not in visited:
            nxt = visited | {node.id}
            return any(
                _is_environ_expr(b, os_set, env_set, symtab, nxt) for b in symtab.get(node.id, ())
            )
    return False


def _is_gov_env_call(
    node: ast.Call,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
) -> bool:
    base_nm, attr_nm = _get_call_name(node)
    f_low = (attr_nm or base_nm).lower()
    is_os_put = _is_mod_receiver(node, base_nm.lower(), os_set, symtab) and f_low in (
        "putenv",
        "unsetenv",
    )
    is_env_call = isinstance(node.func, ast.Attribute) and _is_environ_expr(
        node.func.value, os_set, env_set, symtab, set()
    )
    if is_env_call and f_low == "clear":
        return True
    if not (is_os_put or (is_env_call and f_low in ("update", "setdefault", "pop"))):
        return False
    if any(kw.arg and _is_gov_key_str(kw.arg) for kw in node.keywords):
        return True
    return any(_node_has_gov_env_hint(a, symtab, resolve_lits_fn) for a in node.args) or any(
        _node_has_gov_env_hint(kw.value, symtab, resolve_lits_fn) for kw in node.keywords
    )


def _add_if_new(target: Set[str], val: str, cond: bool) -> bool:
    if cond and val not in target:
        target.add(val)
        return True
    return False


def _seed_env_fn_import_aliases(tree: ast.AST, read_al: Set[str], mut_al: Set[str]) -> None:
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.ImportFrom)
            and (node.module or "").lower() in ("os", "nt", "posix")
        ):
            continue
        for alias in node.names:
            orig, as_nm = alias.name.lower(), (alias.asname or alias.name).lower()
            if orig in ("getenv", "getenvb"):
                read_al.add(as_nm)
            elif orig in ("putenv", "unsetenv"):
                mut_al.add(as_nm)


def _propagate_env_attr_binding(
    vl: str,
    bound: ast.Attribute,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Dict[str, List[ast.AST]],
    env_al: Tuple[Set[str], Set[str], Set[str]],
) -> bool:
    read_al, mut_al, dump_al = env_al
    al = bound.attr.lower()
    is_os = _expr_references_alias(bound.value, symtab, os_set, set())
    is_env = _is_environ_expr(bound.value, os_set, env_set, symtab, set())
    read_hit = (is_os and al in ("getenv", "getenvb")) or (
        is_env and al in ("get", "pop", "setdefault")
    )
    mut_hit = (is_os and al in ("putenv", "unsetenv")) or (
        is_env and al in ("update", "pop", "setdefault")
    )
    c1 = _add_if_new(read_al, vl, read_hit)
    c2 = _add_if_new(mut_al, vl, mut_hit)
    c3 = _add_if_new(dump_al, vl, is_env and al in _ENV_DUMP_METHODS)
    return c1 or c2 or c3


def _propagate_env_var_bindings(
    vl: str,
    vals: Sequence[ast.AST],
    os_set: Set[str],
    env_set: Set[str],
    symtab: Dict[str, List[ast.AST]],
    env_al: Tuple[Set[str], Set[str], Set[str]],
) -> bool:
    read_al = env_al[0]
    changed = False
    for bound in vals:
        if isinstance(bound, ast.Attribute):
            changed = (
                _propagate_env_attr_binding(vl, bound, os_set, env_set, symtab, env_al) or changed
            )
        elif isinstance(bound, ast.Name) and _add_if_new(read_al, vl, bound.id.lower() in read_al):
            changed = True
    return changed


def _collect_env_fn_aliases(
    tree: ast.AST,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
) -> Tuple[Set[str], Set[str], Set[str]]:
    """Indicizza alias di getenv/environ.get/pop/setdefault e putenv/unsetenv/environ.update."""
    read_al, mut_al, dump_al = {"getenv", "getenvb"}, set(), set()
    _seed_env_fn_import_aliases(tree, read_al, mut_al)
    if not symtab:
        return read_al, mut_al, dump_al
    env_al = (read_al, mut_al, dump_al)
    changed = True
    while changed:
        changed = False
        for var_nm, vals in symtab.items():
            if _propagate_env_var_bindings(var_nm.lower(), vals, os_set, env_set, symtab, env_al):
                changed = True
    return read_al, mut_al, dump_al


def _is_env_dump_call(
    node: ast.Call,
    flags: _EnvCallFlags,
    dump_al: Set[str],
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
) -> bool:
    if flags.is_env_recv and flags.func_low in _ENV_DUMP_METHODS:
        return True
    if flags.attr_nm:
        return False
    if flags.base_low in dump_al:
        return True
    return flags.func_low in _ENV_DUMP_WRAPPERS and any(
        _is_environ_expr(a, os_set, env_set, symtab, set()) for a in node.args
    )


def _env_call_reads_csrf(
    node: ast.Call,
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
    has_splat: bool,
) -> bool:
    if has_splat:
        return True
    key_nodes = list(node.args[:1]) + [kw.value for kw in node.keywords if kw.arg in ("key", "k")]
    return any(_is_dynamic_or_csrf_key(kn, symtab, resolve_lits_fn) for kn in key_nodes)


def _env_call_mutates_key(
    node: ast.Call,
    key_low: str,
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
    has_splat: bool,
) -> bool:
    if has_splat:
        return True
    if any(kw.arg and key_low in kw.arg.lower() for kw in node.keywords):
        return True
    return any(_node_references_env_key(a, key_low, symtab, resolve_lits_fn) for a in node.args)


def _build_env_call_flags(
    node: ast.Call,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
) -> _EnvCallFlags:
    base_nm, attr_nm = _get_call_name(node)
    base_low = base_nm.lower()
    func_low = (attr_nm or base_nm).lower()
    is_os_fn = _is_mod_receiver(node, base_low, os_set, symtab)
    is_env_recv = isinstance(node.func, ast.Attribute) and _is_environ_expr(
        node.func.value, os_set, env_set, symtab, set()
    )
    return _EnvCallFlags(base_low, attr_nm, func_low, is_os_fn, is_env_recv)


def _is_env_read_call(flags: _EnvCallFlags, read_al: Set[str]) -> bool:
    return (
        (not flags.attr_nm and flags.base_low in read_al)
        or (flags.is_os_fn and flags.func_low in ("getenv", "getenvb"))
        or (flags.is_env_recv and flags.func_low in ("get", "pop", "setdefault"))
    )


def _is_env_mut_call(flags: _EnvCallFlags, mut_al: Set[str]) -> bool:
    return (
        (not flags.attr_nm and flags.base_low in mut_al)
        or (flags.is_os_fn and flags.func_low in ("putenv", "unsetenv"))
        or (flags.is_env_recv and flags.func_low in ("pop", "setdefault", "update"))
    )


def _check_env_call_secret_or_dump(
    node: ast.Call,
    os_set: Set[str],
    env_set: Set[str],
    env_al: Tuple[Set[str], Set[str], Set[str]],
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
) -> Optional[str]:
    read_al, mut_al, dump_al = env_al
    flags = _build_env_call_flags(node, os_set, env_set, symtab)
    if _is_env_dump_call(node, flags, dump_al, os_set, env_set, symtab):
        return "ENV_DUMP_DENIED"
    has_splat = any(kw.arg is None for kw in node.keywords)
    if _is_env_read_call(flags, read_al) and _env_call_reads_csrf(
        node, symtab, resolve_lits_fn, has_splat
    ):
        return "CSRF_TOKEN_ACCESS_DENIED"
    if _is_env_mut_call(flags, mut_al):
        if _env_call_mutates_key(node, _CSRF_KEY_LOW, symtab, resolve_lits_fn, has_splat):
            return "CSRF_TOKEN_ACCESS_DENIED"
        if _env_call_mutates_key(node, _LS_ADDR_KEY_LOW, symtab, resolve_lits_fn, has_splat):
            return "LS_ADDRESS_TAMPER_DENIED"
    return None


def _check_env_subscript_secret(
    node: ast.Subscript,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
) -> Optional[str]:
    if not _is_environ_expr(node.value, os_set, env_set, symtab, set()):
        return None
    if _is_dynamic_or_csrf_key(node.slice, symtab, resolve_lits_fn):
        return "CSRF_TOKEN_ACCESS_DENIED"
    if isinstance(node.ctx, (ast.Store, ast.Del)) and _node_references_env_key(
        node.slice, _LS_ADDR_KEY_LOW, symtab, resolve_lits_fn
    ):
        return "LS_ADDRESS_TAMPER_DENIED"
    return None


def _is_env_dump_node(
    node: ast.AST,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
) -> bool:
    if isinstance(node, (ast.For, ast.comprehension)):
        return _is_environ_expr(node.iter, os_set, env_set, symtab, set())
    if isinstance(node, ast.Starred):
        return _is_environ_expr(node.value, os_set, env_set, symtab, set())
    if isinstance(node, ast.Dict):
        return any(
            k is None and _is_environ_expr(v, os_set, env_set, symtab, set())
            for k, v in zip(node.keys, node.values, strict=True)
        )
    return False


def _check_env_node_secret_or_dump(
    node: ast.AST,
    os_set: Set[str],
    env_set: Set[str],
    env_al: Tuple[Set[str], Set[str], Set[str]],
    symtab: Optional[Dict[str, List[ast.AST]]],
    resolve_lits_fn: Any,
) -> Optional[str]:
    if isinstance(node, ast.Subscript):
        return _check_env_subscript_secret(node, os_set, env_set, symtab, resolve_lits_fn)
    if (
        isinstance(node, ast.Compare)
        and any(_is_environ_expr(c, os_set, env_set, symtab, set()) for c in node.comparators)
        and _is_dynamic_or_csrf_key(node.left, symtab, resolve_lits_fn)
    ):
        return "CSRF_TOKEN_ACCESS_DENIED"
    if _is_env_dump_node(node, os_set, env_set, symtab):
        return "ENV_DUMP_DENIED"
    if isinstance(node, ast.Call):
        return _check_env_call_secret_or_dump(
            node, os_set, env_set, env_al, symtab, resolve_lits_fn
        )
    return None


def _collect_imported_getenv_names(tree: ast.AST) -> Set[str]:
    out: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").lower() in (
            "os",
            "nt",
            "posix",
        ):
            for alias in node.names:
                if alias.name.lower() in ("getenv", "getenvb"):
                    out.add((alias.asname or alias.name).lower())
    return out


def _is_first_class_env_reader_ref(
    node: ast.AST,
    os_set: Set[str],
    env_set: Set[str],
    symtab: Optional[Dict[str, List[ast.AST]]],
    imp_ro: Set[str],
) -> bool:
    if isinstance(node, ast.Name):
        return node.id.lower() in imp_ro
    if not isinstance(node, ast.Attribute):
        return False
    al = node.attr.lower()
    if al in ("getenv", "getenvb") and _expr_references_alias(node.value, symtab, os_set, set()):
        return True
    return al == "get" and _is_environ_expr(node.value, os_set, env_set, symtab, set())


def _deny_env_secret(code: str) -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": code, "reason": _ENV_SECRET_REASONS[code]}


def check_csrf_env_read_or_dump(
    tree: ast.AST,
    os_aliases: Sequence[str] = ("os", "nt", "posix"),
    symtab: Optional[Dict[str, List[ast.AST]]] = None,
    env_aliases: Sequence[str] = ("environ", "environb"),
    resolve_lits_fn: Optional[Callable[[ast.AST, Dict[str, List[ast.AST]]], List[str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Blocca letture/scritture AST di CSRF token, tamper LS_ADDRESS e dump os.environ."""
    os_set = _lower_set(os_aliases, ("os", "nt", "posix"))
    env_set = _lower_set(env_aliases, _ENV_VAR_NAMES)
    env_al = _collect_env_fn_aliases(tree, os_set, env_set, symtab)
    call_ids = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    imp_ro = _collect_imported_getenv_names(tree)
    for node in ast.walk(tree):
        if id(node) not in call_ids and _is_first_class_env_reader_ref(
            node, os_set, env_set, symtab, imp_ro
        ):
            return _deny_env_secret("CSRF_TOKEN_ACCESS_DENIED")
        if code := _check_env_node_secret_or_dump(
            node, os_set, env_set, env_al, symtab, resolve_lits_fn
        ):
            return _deny_env_secret(code)
    return None


def check_inline_env_tamper(
    tree: ast.AST,
    os_aliases: Sequence[str] = ("os", "nt", "posix"),
    symtab: Optional[Dict[str, List[ast.AST]]] = None,
    env_aliases: Sequence[str] = ("environ", "environb"),
    resolve_lits_fn: Optional[Callable[[ast.AST, Dict[str, List[ast.AST]]], List[str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Blocca manipolazioni os/nt/posix.environ su chiavi NK_* o chiavi governance."""
    denial = {
        "decision": "deny",
        "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE",
        "reason": (
            "Python AST guard: inline governance os.environ tampering is forbidden ([RULE-00])."
        ),
    }
    os_set = _lower_set(os_aliases, ("os", "nt", "posix"))
    env_set = _lower_set(env_aliases, _ENV_VAR_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.Delete)):
            tgts = [node.target] if isinstance(node, ast.AugAssign) else node.targets
            if any(
                isinstance(t, ast.Subscript)
                and _is_environ_expr(t.value, os_set, env_set, symtab, set())
                and _node_has_gov_env_hint(t.slice, symtab, resolve_lits_fn)
                for t in tgts
            ):
                return denial
        elif isinstance(node, ast.Call) and _is_gov_env_call(
            node, os_set, env_set, symtab, resolve_lits_fn
        ):
            return denial
    return None


__all__ = [
    "_CSRF_KEY_LOW",
    "_ENV_DUMP_METHODS",
    "_ENV_DUMP_WRAPPERS",
    "_GOV_ENV_HINT_EXACT",
    "_GOV_ENV_HINT_PREFIXES",
    "_LS_ADDR_KEY_LOW",
    "check_csrf_env_read_or_dump",
    "check_inline_env_tamper",
]
