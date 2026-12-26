# [ROLE]: Pure-stdlib AST inline call mutation target extraction and single-call inspection.
"""Estrazione target mutanti, classificazione target/lane e ispezione chiamate AST inline."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import (
    _PATH_CLS_NAMES,
    MutCallResolveContext,
    _collect_string_hints,
    _get_call_name,
    _is_readonly_mode_str,
    _lower_set,
    check_dangerous_sink_call,
    is_archive_ctor_call,
    is_benign_str_replace_call,
    resolve_call_mutation_targets_ctx,
    symtab_binds_open_fn,
)
from _internal.nk_hook_gate.ast_mut_call_resolver import resolve_shutil_copy_src_targets
from _internal.nk_hook_gate.ast_inline_escape import (
    _OS_MUTATION_FUNCS,
    _PATH_MUTATION_METHODS,
    _SHUTIL_MUTATION_FUNCS,
)
from _internal.nk_hook_gate.ast_inline_tempfile import (
    _PATH_TARGET_ARG_METHODS,
    OptSymTab,
    SymTab,
    TempCtx,
    _call_path_args,
    _check_readonly_ast_target,
    _extract_call_readonly_targets,
    _has_real_staging_or_tempfile_expr,
    _is_anchored_staging_hint,
    _is_unbound_path_cls,
    _literal_str_from_node,
    _open_mode_from_call,
    _path_method_targets,
    _path_open_targets,
    _resolve_ast_base_cand,
    _resolve_open_io_targets,
)
from _internal.nk_hook_gate.constants import (
    _PROTECTED_PROJECT_SEGMENTS,
    _PROTECTED_ROOT_FILENAMES,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (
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
from _internal.nk_hook_gate.shell_redaction import (
    collect_resolved_ast_hints,
    has_unsafe_dynamic_ast,
)

SqliteAliases = Tuple[FrozenSet[str], FrozenSet[str]]
ClassifyTargetFn = Callable[[ast.AST], Optional[Dict[str, Any]]]

_PROTECTED_HINTS = tuple(_PROTECTED_PROJECT_SEGMENTS) + (
    "nk_tracking",
    "oracle_lock",
    "quality_baseline",
    "patch_notes",
    ".wal",
    "nk_external_projects",
    "nk proget",
    "nk_hub",
    "nk_holdout",
)
_INLINE_2PC_FUNCS = frozenset(
    "promote_staging_to_production win32_atomic_replace quarantine_staging "
    "twophasecommitengine run_commit_train_promote append_commit_train_entry "
    "consolidate_post_commit close_active_tensor_session_post_commit "
    "materialize_changelog_fragments release_lane update_baseline_metrics "
    "mint_governance_token ensure_governance_hmac_key sign_report_payload "
    "verify_governance_token authorize_governance_override issue_session_grant "
    "sign_l0_gate_record mint_bound_ephemeral_token tokenbroker".split()
)


@dataclass(frozen=True)
class CallAliasBundle:
    """Insieme immutabile degli alias AST raccolti per un sorgente Python."""

    os_aliases: Sequence[str] = ("os", "nt", "posix")
    shutil_aliases: Sequence[str] = ("shutil",)
    os_mut_aliases: Sequence[str] = ()
    path_aliases: Sequence[str] = ("path", "posixpath", "windowspath", "purepath")
    io_aliases: Sequence[str] = ("io", "_io", "codecs", "builtins")
    open_aliases: Sequence[str] = ("open", "open_code", "fileio")
    sqlite_aliases: SqliteAliases = (frozenset(("sqlite3",)), frozenset())


@dataclass(frozen=True)
class FallbackTargetContext:
    """Contesto immutabile per l'estrazione fallback di target mutanti AST."""

    node: ast.Call
    base_low: str
    func_low: str
    attr_nm: str
    symtab: OptSymTab
    os_aliases: Sequence[str]
    path_set: Set[str]
    shutil_aliases: Sequence[str] = ("shutil",)
    sqlite_aliases: SqliteAliases = (frozenset(("sqlite3",)), frozenset())


@dataclass(frozen=True)
class CallMutationContext:
    """Contesto immutabile per l'estrazione di target mutanti di una chiamata AST."""

    node: ast.Call
    base_nm: str
    attr_nm: str
    symtab: OptSymTab = None
    aliases: CallAliasBundle = CallAliasBundle()


@dataclass(frozen=True)
class SingleCallInspectContext:
    """Contesto immutabile per l'ispezione completa di un singolo nodo ast.Call."""

    project_root: Path
    conv_id: str
    symtab: SymTab
    with_sym: SymTab
    aliases: CallAliasBundle
    temp_ctx: TempCtx
    sink_ctx: Dict[str, Set[str]]
    classify_fn: ClassifyTargetFn
    is_leaf: bool = False


def _is_blocked_appdata_or_locale(cand: Path, cleaned: str) -> bool:
    if _is_protected_local_appdata_nk_path(cand) or _cmd_mentions_protected_local_appdata(cleaned):
        return True
    return (
        _is_nk_proget_locale_target(cand)
        or cand.name.lower().split(":", 1)[0].rstrip(". ") in _PROTECTED_ROOT_FILENAMES
    )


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


def _is_cabina_or_allowed_write(
    cand: Path, cleaned: str, project_root: Path, *, is_leaf: bool = False
) -> bool:
    if is_leaf and _is_any_cabina_path(cand, project_root):
        return False
    if _is_cabina_workspace_root(project_root):
        return _is_cabina_data_subpath(cand, project_root, raw_target=cleaned)
    if _is_valid_staging_path(cand, project_root) or _is_whitelisted_outside_staging(
        cand, project_root, raw_target=cleaned
    ):
        return True
    return _is_non_staged_target_allowed(cand, cleaned, project_root)


def _is_target_write_allowed(target_str: str, project_root: Path, *, is_leaf: bool = False) -> bool:
    """Verifica se il target ricade in .staging/, scratch/, tempdir sicuri o dati Cabina."""
    if not (cleaned := _strip_wrapping_quotes(target_str).strip()):
        return True
    if (
        _has_ntfs_ads_stream(cleaned)
        or _has_ancestor_reparse_escape(cleaned, project_root)
        or _cmd_mentions_nk_proget_online(cleaned)
        or _cmd_mentions_protected_local_appdata(cleaned)
    ):
        return False
    cand = _resolve_target_path(cleaned, project_root)
    if _is_nk_proget_online_target(cand) or _is_protected_local_appdata_nk_path(cand):
        return False
    return _is_cabina_or_allowed_write(cand, cleaned, project_root, is_leaf=is_leaf)


def _has_protected_non_staged_hint(raw_hints: Sequence[str], *, is_leaf: bool = False) -> bool:
    for raw_h in raw_hints:
        hn = raw_h.replace("\\", "/").lower()
        if ".." in hn or _cmd_mentions_protected_local_appdata(hn):
            return True
        if is_leaf and "nk_cabina" in hn:
            return True
        if not _is_anchored_staging_hint(hn) and (
            any(ph in hn for ph in _PROTECTED_HINTS)
            or any(fn in hn for fn in _PROTECTED_ROOT_FILENAMES)
        ):
            return True
    return False


def _deny_dynamic_hint_rule(
    raw_hints: Sequence[str], joined_hints: str, *, is_leaf: bool = False
) -> Optional[Dict[str, Any]]:
    if _cmd_mentions_nk_proget_online(joined_hints) or (
        "nk proget" in joined_hints and "online" in joined_hints
    ):
        return _deny_online_readonly()
    if _cmd_mentions_protected_local_appdata(joined_hints):
        return _deny_local_appdata_nk()
    if is_leaf and "nk_cabina" in joined_hints:
        return {
            "decision": "deny",
            "reason_code": "LEAF_CABINA_WRITE_DENIED",
            "reason": (
                "Python AST guard: leaf subagent/capsule dynamic write "
                "targeting NK_Cabina is forbidden."
            ),
        }
    if _has_protected_non_staged_hint(raw_hints, is_leaf=is_leaf):
        return {
            "decision": "deny",
            "reason": (
                "Python AST guard: dynamic mutation targeting protected NK paths is forbidden."
            ),
        }
    if ".staging/" in joined_hints and "lanes" in joined_hints:
        return {
            "decision": "deny",
            "reason_code": "LANE_OWNERSHIP_DENIED",
            "reason": (
                "Python AST guard: unresolved dynamic write under .staging/lanes/ is forbidden."
            ),
        }
    return None


def _classify_dynamic_ast_hints(
    tgt: ast.AST,
    symtab: OptSymTab = None,
    conv_id: str = "",
    temp_ctx: Optional[TempCtx] = None,
    *,
    project_root: Optional[Path] = None,
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    _ = conv_id
    raw_hints = (
        collect_resolved_ast_hints(tgt, symtab)
        if symtab is not None
        else _collect_string_hints(tgt)
    )
    joined = " ".join(h.replace("\\", "/").lower() for h in raw_hints)
    if (rule_denial := _deny_dynamic_hint_rule(raw_hints, joined, is_leaf=is_leaf)) is not None:
        return rule_denial
    if project_root is not None and _is_cabina_workspace_root(project_root):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Python AST guard: dynamic write target is forbidden in "
                "Cabina Control Plane workspace."
            ),
        }
    if not has_unsafe_dynamic_ast(tgt, symtab) and _has_real_staging_or_tempfile_expr(
        tgt, symtab, temp_ctx, set()
    ):
        return None
    return {
        "decision": "deny",
        "reason": (
            "Python AST guard: unresolved dynamic write target is forbidden outside .staging/."
        ),
    }


def _deny_disallowed_ast_literal(
    lit: str, project_root: Path, *, is_leaf: bool = False
) -> Dict[str, Any]:
    cand = _resolve_target_path(lit, project_root)
    if _cmd_mentions_nk_proget_online(lit) or _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _cmd_mentions_protected_local_appdata(lit) or _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if (
        is_leaf
        and (leaf_den := _deny_leaf_cabina_write(cand, project_root, is_leaf=True)) is not None
    ):
        return leaf_den
    if _is_cabina_workspace_root(project_root):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Python AST guard: direct write outside Cabina state/lab/triage "
                f"data is forbidden ({lit})."
            ),
        }
    return {
        "decision": "deny",
        "reason": (
            f"Python AST guard: direct write/mutation outside .staging/ is forbidden ({lit})."
        ),
    }


def _deny_ast_lits_lane_if_needed(
    lits: Sequence[str], project_root: Path, conv_id: str
) -> Optional[Dict[str, Any]]:
    from _internal.nk_common.lane_registry import verify_lane_access
    from _internal.nk_common.paths import extract_lane_id_from_path, strip_staging_rel_parts

    for lit_val in lits:
        cand = _resolve_target_path(_strip_wrapping_quotes(lit_val).strip(), project_root)
        lane_id = (
            extract_lane_id_from_path(cand) if _is_valid_staging_path(cand, project_root) else None
        )
        if lane_id is None:
            continue
        idx, _rel, _raw = strip_staging_rel_parts(cand.parts)
        repo_root = (
            Path(*cand.parts[:idx])
            if idx > 0
            else _resolve_effective_hub_root(_canonical_path(project_root))
        )
        try:
            ok, code = verify_lane_access(repo_root, lane_id, conv_id)
        except (OSError, ValueError, TimeoutError) as exc:
            ok, code = False, str(exc)
        if not ok:
            return {
                "decision": "deny",
                "reason_code": "LANE_OWNERSHIP_DENIED",
                "reason": (
                    f"Accesso negato alla lane '.staging/lanes/{lane_id}/' "
                    f"per conversation_id={conv_id!r} ({code})."
                ),
            }
    return None


def _classify_ast_target_node(
    tgt: ast.AST,
    project_root: Path,
    symtab: OptSymTab = None,
    conv_id: str = "",
    temp_ctx: Optional[TempCtx] = None,
    *,
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    """Valuta un nodo AST target contro Online lock, EX-06, Cabina RO, leaf, staging e lane."""
    lits = _resolve_ast_base_cand(tgt, symtab)
    if not lits:
        return _classify_dynamic_ast_hints(
            tgt,
            symtab=symtab,
            conv_id=conv_id,
            temp_ctx=temp_ctx,
            project_root=project_root,
            is_leaf=is_leaf,
        )
    bad_lit = next(
        (x for x in lits if not _is_target_write_allowed(x, project_root, is_leaf=is_leaf)),
        None,
    )
    if bad_lit is not None:
        return _deny_disallowed_ast_literal(bad_lit, project_root, is_leaf=is_leaf)
    return _deny_ast_lits_lane_if_needed(lits, project_root, conv_id)


def _is_2pc_call_match(node: ast.Call, base_nm: str, attr_nm: str) -> bool:
    f_low, b_low = (attr_nm or base_nm).lower(), base_nm.lower()
    if _INLINE_2PC_FUNCS.intersection((f_low, b_low)) or (attr_nm and f_low == "atomic_write"):
        return True
    if (
        attr_nm
        and f_low in ("commit", "prepare")
        and ("twophasecommitengine" in b_low or "engine" in b_low or "2pc" in b_low)
    ):
        return True
    return (
        f_low == "getattr"
        and len(node.args) >= 2
        and (_literal_str_from_node(node.args[1]) or "").lower() in _INLINE_2PC_FUNCS
    )


def _check_inline_2pc_call(node: ast.Call, base_nm: str, attr_nm: str) -> Optional[Dict[str, Any]]:
    if not _is_2pc_call_match(node, base_nm, attr_nm):
        return None
    return {
        "decision": "deny",
        "reason_code": "INLINE_2PC_FORBIDDEN",
        "reason": (
            f"Python AST guard: inline 2PC call {attr_nm or base_nm}() is forbidden; "
            "use CLI win32_2pc_engine.py."
        ),
    }


def _is_path_mut_or_arg_copy(node: ast.Call, func_low: str) -> bool:
    return func_low in _PATH_MUTATION_METHODS or (
        func_low == "copy" and bool(node.args or node.keywords)
    )


def _bound_path_attr_targets(
    b: ast.Attribute, node: ast.Call, symtab: SymTab, path_set: Set[str]
) -> Optional[List[ast.AST]]:
    al = b.attr.lower()
    is_unb = _is_unbound_path_cls(b.value, symtab, path_set, set())
    if _is_path_mut_or_arg_copy(node, al):
        if is_unb:
            return (
                _call_path_args(node, 2, ("target", "target_dir", "src", "dst"))
                if al in _PATH_TARGET_ARG_METHODS
                else _call_path_args(node, 1, ("self", "path"))
            )
        extra = (
            _call_path_args(node, 1, ("target", "target_dir"))
            if al in _PATH_TARGET_ARG_METHODS
            else []
        )
        return [b.value] + extra
    if al == "open" and not _is_readonly_mode_str(_open_mode_from_call(node, 1 if is_unb else 0)):
        return _call_path_args(node, 1, ("file", "self")) if is_unb else [b.value]
    return None


def _match_bound_path_binding(
    b: ast.AST, node: ast.Call, symtab: SymTab, path_set: Set[str], nxt_vis: Set[str]
) -> Optional[List[ast.AST]]:
    if isinstance(b, ast.Attribute):
        return _bound_path_attr_targets(b, node, symtab, path_set)
    if isinstance(b, ast.Name):
        synthetic = ast.Call(func=b, args=node.args, keywords=node.keywords)
        return _resolve_bound_path_method_targets(synthetic, symtab, path_set, nxt_vis)
    return None


def _resolve_bound_path_method_targets(
    node: ast.Call,
    symtab: OptSymTab,
    path_set: Set[str],
    visited: Optional[Set[str]] = None,
) -> Optional[List[ast.AST]]:
    """Risolve alias di metodo Path (copy, unbound e transitivi) come w = p.write_text; w('...')."""
    if not (isinstance(node.func, ast.Name) and symtab):
        return None
    vis = visited if visited is not None else set()
    if node.func.id in vis:
        return None
    nxt_vis = vis | {node.func.id}
    all_hits: List[ast.AST] = []
    for b in symtab.get(node.func.id, ()):
        if (hit := _match_bound_path_binding(b, node, symtab, path_set, nxt_vis)) is not None:
            all_hits.extend(hit)
    return all_hits or None


def _normalize_sqlite_connect_args(node: ast.Call) -> List[ast.AST]:
    sq_args = _call_path_args(node, 1, ("database", "file"))
    if not sq_args:
        return [ast.Constant(value="__sqlite_empty__")]
    return [
        ast.Constant(value="__sqlite_empty__")
        if ((lit := _literal_str_from_node(a)) is not None and not lit.strip())
        else a
        for a in sq_args
    ]


def _extract_attr_fallback_targets(ctx: FallbackTargetContext) -> Optional[List[ast.AST]]:
    if ctx.func_low == "open" and ctx.base_low not in _lower_set(
        ctx.os_aliases, ("os", "nt", "posix", "tarfile")
    ):
        return _path_open_targets(ctx.node, ctx.path_set, ctx.symtab)
    if ctx.func_low == "replace" and is_benign_str_replace_call(
        ctx.node,
        ctx.base_low,
        ctx.func_low,
        ctx.symtab,
        _lower_set(ctx.os_aliases, ("os", "nt", "posix")),
        _lower_set(ctx.shutil_aliases, ("shutil",)),
        ctx.path_set,
    ):
        return []
    if _is_path_mut_or_arg_copy(ctx.node, ctx.func_low):
        return _path_method_targets(ctx.node, ctx.func_low, ctx.path_set, ctx.symtab)
    return None


def _extract_sqlite_or_shutil_targets(ctx: FallbackTargetContext) -> List[ast.AST]:
    if ctx.func_low in ("copyfile", "copytree", "rmtree", "unpack_archive"):
        return _call_path_args(ctx.node, 2, ("src", "dst", "path", "filename", "extract_dir"))
    sq_mods, sq_conns = ctx.sqlite_aliases
    is_sq = (ctx.attr_nm and ctx.func_low == "connect" and ctx.base_low in sq_mods) or (
        not ctx.attr_nm and ctx.base_low in sq_conns
    )
    return _normalize_sqlite_connect_args(ctx.node) if is_sq else []


def extract_fallback_mutation_targets_ctx(ctx: FallbackTargetContext) -> List[ast.AST]:
    """Estrae i target mutanti fallback (attributi Path, bound method alias, sqlite3/shutil)."""
    if ctx.attr_nm and (attr_res := _extract_attr_fallback_targets(ctx)) is not None:
        return attr_res
    if (
        bound_pm := _resolve_bound_path_method_targets(ctx.node, ctx.symtab, ctx.path_set)
    ) is not None:
        return bound_pm
    return _extract_sqlite_or_shutil_targets(ctx)


def extract_call_mutation_targets_ctx(ctx: CallMutationContext) -> List[ast.AST]:
    """Estrae i nodi AST target di chiamate mutanti open/Path/Path-alias/os/shutil/sqlite3."""
    al = ctx.aliases
    path_set = _lower_set(al.path_aliases, tuple(_PATH_CLS_NAMES))
    v4_ctx = MutCallResolveContext(
        node=ctx.node,
        base_nm=ctx.base_nm,
        attr_nm=ctx.attr_nm,
        symtab=ctx.symtab,
        os_aliases=al.os_aliases,
        shutil_aliases=al.shutil_aliases,
        os_mut_aliases=al.os_mut_aliases,
        path_aliases=al.path_aliases,
        os_mut_funcs=_OS_MUTATION_FUNCS,
        shutil_mut_funcs=_SHUTIL_MUTATION_FUNCS,
        call_path_args_fn=_call_path_args,
        path_method_targets_fn=lambda n, fn: _path_method_targets(n, fn, path_set, ctx.symtab),
    )
    if (v4_hit := resolve_call_mutation_targets_ctx(v4_ctx)) is not None:
        return v4_hit
    if symtab_binds_open_fn(ctx.node, ctx.symtab, al.io_aliases, al.open_aliases):
        return _resolve_open_io_targets(ctx.node, ctx.symtab)
    fb_ctx = FallbackTargetContext(
        node=ctx.node,
        base_low=ctx.base_nm.lower(),
        func_low=(ctx.attr_nm or ctx.base_nm).lower(),
        attr_nm=ctx.attr_nm,
        symtab=ctx.symtab,
        os_aliases=al.os_aliases,
        path_set=path_set,
        shutil_aliases=al.shutil_aliases,
        sqlite_aliases=al.sqlite_aliases,
    )
    return extract_fallback_mutation_targets_ctx(fb_ctx)


def inspect_single_call_node_ctx(
    node: ast.Call, ctx: SingleCallInspectContext
) -> Optional[Dict[str, Any]]:
    """Ispeziona un nodo ast.Call contro 2PC inline, sink pericolosi, EX-06 RO e mutazioni."""
    al = ctx.aliases
    base_nm, attr_nm = _get_call_name(node)
    if (tpc_denial := _check_inline_2pc_call(node, base_nm, attr_nm)) is not None:
        return tpc_denial
    if (
        sink_denial := check_dangerous_sink_call(
            node, base_nm, attr_nm, ctx.with_sym, al.os_aliases, ctx.sink_ctx, ctx.classify_fn
        )
    ) is not None:
        return sink_denial
    ro_tgts = _extract_call_readonly_targets(
        node,
        base_nm,
        attr_nm,
        ctx.symtab,
        al.os_aliases,
        al.path_aliases,
        al.io_aliases,
        al.open_aliases,
    )
    ro_tgts.extend(
        resolve_shutil_copy_src_targets(
            node, (attr_nm or base_nm).lower(), al.os_aliases, al.shutil_aliases, ctx.symtab
        )
    )
    for ro_tgt in ro_tgts:
        if (
            ro_den := _check_readonly_ast_target(
                ro_tgt, ctx.project_root, ctx.symtab, temp_ctx=ctx.temp_ctx
            )
        ) is not None:
            return ro_den
    if is_archive_ctor_call(node, ctx.with_sym, ctx.sink_ctx):
        return None
    mut_ctx = CallMutationContext(node, base_nm, attr_nm, ctx.symtab, al)
    for tgt in extract_call_mutation_targets_ctx(mut_ctx):
        if (
            denial := _classify_ast_target_node(
                tgt,
                ctx.project_root,
                symtab=ctx.symtab,
                conv_id=ctx.conv_id,
                temp_ctx=ctx.temp_ctx,
                is_leaf=ctx.is_leaf,
            )
        ) is not None:
            return denial
    return None


__all__ = [
    "CallAliasBundle",
    "CallMutationContext",
    "ClassifyTargetFn",
    "FallbackTargetContext",
    "SingleCallInspectContext",
    "SqliteAliases",
    "_INLINE_2PC_FUNCS",
    "_PROTECTED_HINTS",
    "_bound_path_attr_targets",
    "_check_inline_2pc_call",
    "_classify_ast_target_node",
    "_classify_dynamic_ast_hints",
    "_deny_ast_lits_lane_if_needed",
    "_deny_disallowed_ast_literal",
    "_deny_dynamic_hint_rule",
    "_extract_attr_fallback_targets",
    "_extract_sqlite_or_shutil_targets",
    "_has_protected_non_staged_hint",
    "_is_2pc_call_match",
    "_is_blocked_appdata_or_locale",
    "_is_cabina_or_allowed_write",
    "_is_non_staged_target_allowed",
    "_is_path_mut_or_arg_copy",
    "_is_target_write_allowed",
    "_match_bound_path_binding",
    "_normalize_sqlite_connect_args",
    "_resolve_bound_path_method_targets",
    "extract_call_mutation_targets_ctx",
    "extract_fallback_mutation_targets_ctx",
    "inspect_single_call_node_ctx",
]
