# [ROLE]: Protected target classifier facade, CommandContext pipeline, and segment evaluator.
"""Classificazione principale dei target protetti, CommandContext v5, pytest isolato e Online."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate import CommandContext, build_command_context, expand_temp_env_vars
from _internal.nk_hook_gate.constants import (
    _DESTRUCTIVE_GIT_RE,
    _ENCODED_CMD_RE,
    _FS_PATH_PREFIX_RE,
    _PROTECTED_DIR_CMD_RE,
    _PS_COMMAND_WRAPPER_RE,
    _SHELL_CMD_START_RE,
    _WORKSPACE_ROOT,
    _strip_wrapping_quotes,
    has_stdin_shell_exec,
)
from _internal.nk_hook_gate.path_safety import (
    _classify_redirection_target_violation,
    _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_cabina_workspace_root,
    _is_temp_root_path,
    _resolve_target_path,
    _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.shell_tokenize import check_unbalanced_quotes_fail_closed
from _internal.nk_hook_gate.target_protected_rules import (
    _GOV_ENV_VAR_RE,
    _LS_ADDR_VAR_RE,
    _ONLINE_MUTATING_SCRIPT_RE,
    _ONLINE_ORACLE_WRITE_RE,
    _ORACLE_LOCK_FREEZE_RE,
    _ORACLE_LOCK_VERIFY_RE,
    _PLATFORM_CMD_PYTEST_RE,
    _PS_ENV_MUT_SEG_RE,
    _PS_ENV_PROV_RE,
    _PYTEST_DIRECT_CMD_RE,
    _any_unquoted_ps_backtick_obf,
    _cd_enters_online,
    _check_cmd_obf_and_destructive,
    _check_cmd_online_mutation,
    _check_gov_and_env_override_denial,
    _check_inline_python_ast_blocks,
    _check_stripped_gov_override,
    _classify_cmd_lock_and_gov_write,
    _classify_isolated_pytest_violation,
    _classify_oracle_lock_cli_cmd,
    _classify_oracle_lock_seg,
    _classify_shell_gov_artifact_write,
    _has_cross_seg_ps_env_tamper,
    _has_online_mut_trigger,
    _inspect_seg_python_c,
    _is_seg_isolated_pytest_violation,
    _pick_oracle_lock_verdict,
    _pipe_has_env_tamper,
    _seg_cleaned_for_env_scan,
    _seg_mutates_online,
    _segments_cd_into_online,
)
from _internal.nk_hook_gate.target_staging_rules import (
    _CABINA_BLOCKED_ARCHIVE_VERBS,
    _CABINA_BLOCKED_EXT_VERBS,
    _CABINA_GIT_ENV_RE,
    _CABINA_GIT_RO_BRANCH_FLAGS,
    _CABINA_GIT_UNSAFE_RO_LONG_FLAGS,
    _CABINA_GIT_VAR_PAT,
    _CABINA_GIT_VAR_RE,
    _CABINA_PS_ENV_ORDER_LA,
    _CABINA_RO_GIT_SUBS,
    _CABINA_SAFE_NEW_ITEM_TYPES,
    _CD_INLINE_PREFIXES,
    _CD_SKIP_FLAGS,
    _LOCK_NAMES,
    _PY_VERBS_SET,
    _check_ctx_redirection_targets,
    _check_non_staged_file_target,
    _check_online_or_local_appdata_cand,
    _check_single_ctx_redir,
    _classify_gov_target_artifact,
    _classify_nk_tracking_gov_target,
    _classify_resolved_file_target,
    _deny_cabina_unsafe_cmd_seg,
    _find_seg_python_script,
    _has_cabina_ps_wd_flag,
    _has_cabina_unsafe_env_prefix,
    _has_env_split_string,
    _has_short_env_chdir,
    _invoked_safe_runner_basename,
    _is_cabina_dir_change,
    _is_cabina_new_item_link,
    _is_cabina_ro_git_seg,
    _is_ps_itemtype_flag,
    _is_unsafe_cabina_git_flag,
    _is_unsafe_cabina_git_global,
    _itemtype_val_at,
    _matches_cabina_git_env,
)
from _internal.nk_hook_gate.turbo_policy_guard import (
    check_shell_confidentiality_and_turbo,
    is_nk_hooks_write_target,
    is_out_of_workspace_write_denied,
)

_WG_FORWARD_EXPORTS = frozenset(
    (
        "_classify_non_redirection_write_targets",
        "_extract_candidate_write_targets",
        "_looks_like_write_path_candidate",
    )
)


def __getattr__(name: str) -> Any:
    if name in _WG_FORWARD_EXPORTS:
        from _internal.nk_hook_gate import write_gate as _wg

        return getattr(_wg, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _strip_invoked_python_script_path(cmd_text: str) -> str:
    """Esclude il path dello script Python invocato sotto scripts/ prima del controllo dir."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    if not (segs := _split_shell_segments(cmd_text)):
        return cmd_text
    cleaned_segs: List[str] = []
    for seg in segs:
        hit = _find_seg_python_script(seg)
        if hit is not None:
            tokens, s_idx, sc_norm = hit
            is_prod_py = (
                sc_norm.endswith(".py")
                and ".." not in sc_norm
                and "scratch/" not in sc_norm
                and (sc_norm.startswith("scripts/") or "/scripts/" in sc_norm)
            )
            if is_prod_py:
                raw_toks = [raw for raw, _, _ in tokens]
                raw_toks[s_idx] = "__invoked_py_script__"
                cleaned_segs.append(" ".join(raw_toks))
                continue
        cleaned_segs.append(seg)
    return " ; ".join(cleaned_segs)


def _strip_verified_inline_py_c(seg: str) -> str:
    """Sostituisce i token payload python -c gia verificati via AST prima della scansione dir."""
    from _internal.nk_hook_gate import extract_python_inline_c_payloads
    from _internal.nk_hook_gate.shell_parser import _tokenize_shell_tokens

    tokens = _tokenize_shell_tokens(seg)
    if not tokens:
        return seg
    payloads, skip_c_indices = extract_python_inline_c_payloads(tokens)
    if not payloads or not skip_c_indices:
        return seg
    return " ".join(
        "__verified_py_c__" if idx in skip_c_indices else raw
        for idx, (raw, _, _) in enumerate(tokens)
    )


def _extract_git_c_dir(words: List[str], start_idx: int) -> str:
    """Estrae l'argomento -C <dir> da una lista di token git."""
    i = start_idx + 1
    while i < len(words):
        w = words[i]
        if w == "-C" and i + 1 < len(words):
            return words[i + 1]
        if w.startswith("-C") and len(w) > 2:
            return w[2:]
        i += 1
    return ""


def _is_safe_temp_git_segment(seg: str, project_root: Path) -> bool:
    """True per comandi git isolati su cloni in %TEMP% che non toccano dir protette Hub/Online."""
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens

    if (
        _DESTRUCTIVE_GIT_RE.search(seg)
        or ">" in seg
        or _cmd_mentions_nk_proget_online(seg)
        or _cmd_mentions_protected_local_appdata(seg)
    ):
        return False
    if not (toks := _tokenize_shell_tokens(seg)):
        return False
    words = [u for _, u, _ in toks]
    idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if idx >= len(words) or _norm_cmd_verb(words[idx]) != "git":
        return False
    if not (git_c_dir := _extract_git_c_dir(words, idx)):
        return False
    if not _is_temp_root_path(_resolve_target_path(expand_temp_env_vars(git_c_dir), project_root)):
        return False
    return not _PROTECTED_DIR_CMD_RE.search(
        _sanitize_staged_tokens_in_cmd(seg.replace("\\", "/").lower())
    )


def _deny_unstaged_script(project_root: Path) -> Dict[str, Any]:
    if _is_cabina_workspace_root(project_root):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Unsafe interpreter or unstaged script execution is blocked "
                "in Cabina Control Plane workspace."
            ),
        }
    return {
        "decision": "deny",
        "reason": (
            "Execution of unstaged Temp/scratch script targeting protected paths "
            "outside .staging/ is blocked."
        ),
    }


def _check_ctx_structural_denial(ctx: CommandContext) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import (
        _norm_cmd_verb,
        _split_shell_segments,
        _tokenize_shell_tokens,
    )

    if ctx.unwrap_depth_exceeded:
        return {
            "decision": "deny",
            "reason_code": "SHELL_UNWRAP_DEPTH_EXCEEDED",
            "reason": "Nested shell unwrap depth limit (>4) exceeded fail-closed.",
        }
    if ctx.any_unbalanced_quotes:
        return check_unbalanced_quotes_fail_closed(ctx.deobf) or {
            "decision": "deny",
            "reason_code": "MALFORMED_SHELL_QUOTES",
            "reason": "Malformed/unbalanced shell quotes are blocked fail-closed.",
        }
    if any(
        has_stdin_shell_exec(c, _split_shell_segments, _tokenize_shell_tokens, _norm_cmd_verb)
        for c in ctx.all_views
    ):
        return {
            "decision": "deny",
            "reason": (
                "Piped or stdin shell execution (| powershell / | pwsh / | cmd / -Command -) "
                "is forbidden in run_command."
            ),
        }
    return None


def _coerce_cmd_ctx_and_root(
    ctx_or_cmd: Any, arg2: Any, project_root: Optional[Path]
) -> Tuple[CommandContext, Path]:
    if isinstance(ctx_or_cmd, CommandContext):
        return ctx_or_cmd, (project_root if project_root is not None else arg2)
    return build_command_context(str(ctx_or_cmd or "")), (
        project_root if project_root is not None else _WORKSPACE_ROOT
    )


def _check_turbo_all_views(
    ctx: CommandContext, eff_root: Path, conv_id: str
) -> Optional[Dict[str, Any]]:
    soft_denial: Optional[Dict[str, Any]] = None
    for view in ctx.all_views or (ctx.deobf,):
        den = check_shell_confidentiality_and_turbo(view, eff_root, conv_id=conv_id or None)
        if den is None:
            continue
        if den.get("hard_deny"):
            return den
        soft_denial = soft_denial or den
    return soft_denial


def _run_turbo_or_post_pytest(
    ctx: CommandContext, eff_root: Path, conv_id: str, *, is_leaf: bool = False
) -> Tuple[Optional[Dict[str, Any]], bool]:
    turbo_denial = _check_turbo_all_views(ctx, eff_root, conv_id)
    if turbo_denial is not None and turbo_denial.get("hard_deny"):
        return turbo_denial, False
    inline_py_denial, saw_python_c = _check_inline_python_ast_blocks(
        ctx.raw, ctx.deobf, eff_root, conv_id=conv_id, extra_views=ctx.all_views, is_leaf=is_leaf
    )
    if inline_py_denial is not None:
        return inline_py_denial, saw_python_c
    if (
        iso_denial := _classify_isolated_pytest_violation(ctx.raw, ctx.deobf, eff_root)
    ) is not None:
        return iso_denial, saw_python_c
    return turbo_denial, saw_python_c


def _check_cmd_early_blocks(
    ctx_or_cmd: Any,
    arg2: Any,
    project_root: Optional[Path] = None,
    conv_id: str = "",
    *,
    is_leaf: bool = False,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """
    Esegue Online lock, unwrap depth, quote multi-view, stdin shell, Turbo, AST inline e pytest.
    """
    ctx, eff_root = _coerce_cmd_ctx_and_root(ctx_or_cmd, arg2, project_root)
    if (online_denial := _check_cmd_online_mutation(ctx.raw, ctx.deobf, eff_root)) is not None:
        return online_denial, False
    if (struct_denial := _check_ctx_structural_denial(ctx)) is not None:
        return struct_denial, False
    return _run_turbo_or_post_pytest(ctx, eff_root, conv_id, is_leaf=is_leaf)


def _eval_single_cmd_seg(
    seg: str,
    project_root: Path,
    saw_python_c: bool,
    *,
    strict_external: bool = False,
    conv_id: str = "",
    temp_scripts_checked: bool = False,
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    """Valuta un singolo segmento shell escludendo cmdlet di ricerca RO puri privi di sink reali."""
    from _internal.nk_hook_gate.shell_write_detector import (
        _has_cmd_write_indicator,
        _is_authorized_script_invocation,
        _is_pure_ro_search_segment,
    )
    from _internal.nk_hook_gate.write_gate import _classify_non_redirection_write_targets

    _ = is_leaf
    if (cab_cmd_den := _deny_cabina_unsafe_cmd_seg(seg, project_root)) is not None:
        return cab_cmd_den
    if _is_pure_ro_search_segment(seg) or _is_safe_temp_git_segment(seg, project_root):
        return None
    seg_low = seg.replace("\\", "/").lower()
    seg_has_write = _has_cmd_write_indicator(
        seg, project_root, conv_id=conv_id, check_temp_scripts=not temp_scripts_checked
    )
    cmd_gov_res = _classify_cmd_lock_and_gov_write(
        seg_low, _sanitize_staged_tokens_in_cmd(seg_low), seg_has_write, saw_python_c
    )
    if cmd_gov_res is not None:
        return None if cmd_gov_res == {} else cmd_gov_res
    if seg_has_write and not _is_authorized_script_invocation(seg, project_root):
        no_c_san = _sanitize_staged_tokens_in_cmd(
            _strip_verified_inline_py_c(seg).replace("\\", "/").lower()
        )
        if _PROTECTED_DIR_CMD_RE.search(_strip_invoked_python_script_path(no_c_san)):
            return {
                "decision": "deny",
                "reason": (
                    "Direct shell write to scripts/, .agents/, or nk_genome/ outside .staging/ "
                    "is blocked; stage in .staging/ and promote via win32_2pc_engine.py."
                ),
            }
        b1_viol = _classify_non_redirection_write_targets(
            seg, project_root, strict_external=strict_external, conv_id=conv_id
        )
        if b1_viol is not None:
            return b1_viol
    return None


def _classify_cmd_segments(
    ctx: CommandContext,
    project_root: Path,
    saw_python_c: bool,
    *,
    strict_external: bool = False,
    conv_id: str = "",
    temp_scripts_checked: bool = False,
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Valuta indicatori di scrittura, governance e directory protette per singolo segmento shell.
    """
    pending_ask: Optional[Dict[str, Any]] = None
    for seg in ctx.all_segments or (ctx.deobf,):
        res = _eval_single_cmd_seg(
            seg,
            project_root,
            saw_python_c,
            strict_external=strict_external,
            conv_id=conv_id,
            temp_scripts_checked=temp_scripts_checked,
            is_leaf=is_leaf,
        )
        if res is None:
            continue
        if res.get("decision") == "ask":
            pending_ask = pending_ask or res
            continue
        return res
    return pending_ask


def _maybe_promote_target_to_cmd(target: str, cmd: str) -> Tuple[str, str]:
    target_str = str(target or "").strip()
    if not cmd and target_str:
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks

        target_deobf = _deobfuscate_ps_backticks(target_str)
        is_shell_target = (
            "-encodedcommand" in target_deobf.lower()
            or _ENCODED_CMD_RE.search(target_deobf)
            or _PS_COMMAND_WRAPPER_RE.search(target_deobf)
            or (
                not _FS_PATH_PREFIX_RE.match(_strip_wrapping_quotes(target_str))
                and _SHELL_CMD_START_RE.match(target_deobf)
            )
        )
        if is_shell_target:
            return "", target
    return target, cmd


def _check_cmd_early_phase(
    ctx: CommandContext, project_root: Path, *, conv_id: str = "", is_leaf: bool = False
) -> Tuple[Optional[Dict[str, Any]], bool]:
    if (gov_denial := _check_gov_and_env_override_denial(ctx, project_root)) is not None:
        return gov_denial, False
    if (obf_denial := _check_cmd_obf_and_destructive(ctx)) is not None:
        return obf_denial, False
    return _check_cmd_early_blocks(ctx, project_root, conv_id=conv_id, is_leaf=is_leaf)


def _check_target_file_guards(
    target: str,
    project_root: Path,
    *,
    strict_external: bool = False,
    conv_id: str = "",
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    if _has_ntfs_ads_stream(target):
        return {
            "decision": "deny",
            "reason": "NTFS Alternate Data Streams (:) are forbidden in file targets.",
        }
    if _has_ancestor_reparse_escape(target, project_root):
        return {
            "decision": "deny",
            "reason": (
                "Symlink or reparse point escape on target or ancestor path "
                "is forbidden (anti-TOCTOU)."
            ),
        }
    return _classify_resolved_file_target(
        _resolve_target_path(target, project_root),
        project_root,
        strict_external=strict_external,
        conv_id=conv_id,
        raw_target=target,
        is_leaf=is_leaf,
    )


def _check_ctx_post_target_guards(
    ctx: CommandContext,
    project_root: Path,
    saw_python_c: bool,
    *,
    strict_external: bool = False,
    conv_id: str = "",
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_write_detector import (
        _has_unstaged_temp_script_targeting_protected,
    )

    redir_viol = _check_ctx_redirection_targets(
        ctx, project_root, strict_external=strict_external, conv_id=conv_id, is_leaf=is_leaf
    )
    if redir_viol is not None:
        return redir_viol
    if _has_unstaged_temp_script_targeting_protected(
        ctx.raw, project_root, conv_id=conv_id, is_leaf=is_leaf
    ):
        return _deny_unstaged_script(project_root)
    return _classify_cmd_segments(
        ctx,
        project_root,
        saw_python_c,
        strict_external=strict_external,
        conv_id=conv_id,
        temp_scripts_checked=True,
        is_leaf=is_leaf,
    )


def _classify_protected_target(
    target: str,
    cmd: str = "",
    project_root: Path = _WORKSPACE_ROOT,
    strict_external: bool = False,
    conv_id: str = "",
    *,
    is_leaf: bool = False,
) -> Dict[str, Any]:
    """
    Classifica i target protetti, CommandContext multi-view, flag override, leaf e comandi shell.
    """
    target, cmd = _maybe_promote_target_to_cmd(target, cmd)
    cmd_str, ctx, saw_python_c = str(cmd or ""), None, False
    if cmd_str:
        ctx = build_command_context(cmd_str)
        early_denial, saw_python_c = _check_cmd_early_phase(
            ctx, project_root, conv_id=conv_id, is_leaf=is_leaf
        )
        if early_denial is not None:
            return early_denial
    if target and target.strip():
        target_res = _check_target_file_guards(
            target,
            project_root,
            strict_external=strict_external,
            conv_id=conv_id,
            is_leaf=is_leaf,
        )
        if target_res is not None:
            return target_res
    if ctx is not None:
        post_res = _check_ctx_post_target_guards(
            ctx,
            project_root,
            saw_python_c,
            strict_external=strict_external,
            conv_id=conv_id,
            is_leaf=is_leaf,
        )
        if post_res is not None:
            return post_res
    return {}


__all__ = [
    "_CABINA_BLOCKED_ARCHIVE_VERBS",
    "_CABINA_BLOCKED_EXT_VERBS",
    "_CABINA_GIT_ENV_RE",
    "_CABINA_GIT_RO_BRANCH_FLAGS",
    "_CABINA_GIT_UNSAFE_RO_LONG_FLAGS",
    "_CABINA_GIT_VAR_PAT",
    "_CABINA_GIT_VAR_RE",
    "_CABINA_PS_ENV_ORDER_LA",
    "_CABINA_RO_GIT_SUBS",
    "_CABINA_SAFE_NEW_ITEM_TYPES",
    "_CD_INLINE_PREFIXES",
    "_CD_SKIP_FLAGS",
    "_GOV_ENV_VAR_RE",
    "_LOCK_NAMES",
    "_LS_ADDR_VAR_RE",
    "_ONLINE_MUTATING_SCRIPT_RE",
    "_ONLINE_ORACLE_WRITE_RE",
    "_ORACLE_LOCK_FREEZE_RE",
    "_ORACLE_LOCK_VERIFY_RE",
    "_PLATFORM_CMD_PYTEST_RE",
    "_PS_ENV_MUT_SEG_RE",
    "_PS_ENV_PROV_RE",
    "_PYTEST_DIRECT_CMD_RE",
    "_PY_VERBS_SET",
    "_WG_FORWARD_EXPORTS",
    "_any_unquoted_ps_backtick_obf",
    "_cd_enters_online",
    "_check_cmd_early_blocks",
    "_check_cmd_obf_and_destructive",
    "_check_cmd_online_mutation",
    "_check_ctx_redirection_targets",
    "_check_ctx_structural_denial",
    "_check_gov_and_env_override_denial",
    "_check_inline_python_ast_blocks",
    "_check_non_staged_file_target",
    "_check_online_or_local_appdata_cand",
    "_check_single_ctx_redir",
    "_check_stripped_gov_override",
    "_check_turbo_all_views",
    "_classify_cmd_lock_and_gov_write",
    "_classify_cmd_segments",
    "_classify_gov_target_artifact",
    "_classify_isolated_pytest_violation",
    "_classify_nk_tracking_gov_target",
    "_classify_oracle_lock_cli_cmd",
    "_classify_oracle_lock_seg",
    "_classify_protected_target",
    "_classify_redirection_target_violation",
    "_classify_resolved_file_target",
    "_classify_shell_gov_artifact_write",
    "_coerce_cmd_ctx_and_root",
    "_deny_cabina_unsafe_cmd_seg",
    "_deny_unstaged_script",
    "_eval_single_cmd_seg",
    "_extract_git_c_dir",
    "_find_seg_python_script",
    "_has_ancestor_reparse_escape",
    "_has_cabina_ps_wd_flag",
    "_has_cabina_unsafe_env_prefix",
    "_has_cross_seg_ps_env_tamper",
    "_has_env_split_string",
    "_has_online_mut_trigger",
    "_has_short_env_chdir",
    "_inspect_seg_python_c",
    "_invoked_safe_runner_basename",
    "_is_cabina_dir_change",
    "_is_cabina_new_item_link",
    "_is_cabina_ro_git_seg",
    "_is_ps_itemtype_flag",
    "_is_safe_temp_git_segment",
    "_is_seg_isolated_pytest_violation",
    "_is_unsafe_cabina_git_flag",
    "_is_unsafe_cabina_git_global",
    "_itemtype_val_at",
    "_matches_cabina_git_env",
    "_maybe_promote_target_to_cmd",
    "_pick_oracle_lock_verdict",
    "_pipe_has_env_tamper",
    "_run_turbo_or_post_pytest",
    "_seg_cleaned_for_env_scan",
    "_seg_mutates_online",
    "_segments_cd_into_online",
    "_strip_invoked_python_script_path",
    "_strip_verified_inline_py_c",
    "check_shell_confidentiality_and_turbo",
    "is_nk_hooks_write_target",
    "is_out_of_workspace_write_denied",
]
