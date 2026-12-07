"""Classificazione principale dei target protetti, CommandContext v5, Online/EX-06 e shell."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from _internal.nk_hook_gate.ast_sink_guard import expand_temp_env_vars
from _internal.nk_hook_gate.classifier_redirections import (
    _check_inline_python_ast_blocks,
    _classify_non_redirection_write_targets,
    _classify_redirection_target_violation,
    _extract_candidate_write_targets,  # noqa: F401
    _looks_like_write_path_candidate,  # noqa: F401
)
from _internal.nk_hook_gate.command_context import CommandContext, build_command_context
from _internal.nk_hook_gate.constants import (
    _DESTRUCTIVE_GIT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _ENCODED_CMD_RE,
    _FS_PATH_PREFIX_RE,
    _PROTECTED_DIR_CMD_RE,
    _PS_COMMAND_WRAPPER_RE,
    _SHELL_CMD_START_RE,
    _WORKSPACE_ROOT,
    _strip_wrapping_quotes,
    extract_cd_target,  # noqa: F401
)
from _internal.nk_hook_gate.constants_patterns import has_stdin_shell_exec
from _internal.nk_hook_gate.guard_helpers_v4 import check_unbalanced_quotes_fail_closed
from _internal.nk_hook_gate.path_safety import (
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_safe_redirection_target,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_target_path,
    _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.target_classifier_helpers import (  # noqa: F401
    _CD_INLINE_PREFIXES,
    _CD_SKIP_FLAGS,
    _LOCK_NAMES,
    _ONLINE_GIT_WRITE_RE,
    _ONLINE_MUTATING_SCRIPT_RE,
    _ONLINE_ORACLE_WRITE_RE,
    _ORACLE_LOCK_FREEZE_RE,
    _ORACLE_LOCK_VERIFY_RE,
    _PLATFORM_CMD_PYTEST_RE,
    _PYTEST_DIRECT_CMD_RE,
    _check_cmd_online_mutation,
    _classify_gov_target_artifact,
    _classify_isolated_pytest_violation,
    _classify_oracle_lock_cli_cmd,
    _classify_oracle_lock_seg,
    _classify_shell_gov_artifact_write,
    _find_seg_python_script,
    _has_online_mut_trigger,
    _invoked_safe_runner_basename,
    _is_safe_temp_git_segment,
    _is_temp_root_path,
    _pick_oracle_lock_verdict,
    _segment_targets_temp_isolated,
    _segments_cd_into_online,
    _strip_invoked_python_script_path,
    _strip_verified_inline_py_c,
)
from _internal.nk_hook_gate.turbo_policy_guard import (
    check_shell_confidentiality_and_turbo,
    is_nk_hooks_write_target,
    is_out_of_workspace_write_denied,
)


def _check_ctx_structural_denial(ctx: CommandContext) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens
    if ctx.unwrap_depth_exceeded:
        return {"decision": "deny", "reason_code": "SHELL_UNWRAP_DEPTH_EXCEEDED", "reason": "Nested shell unwrap depth limit (>4) exceeded fail-closed."}
    if ctx.any_unbalanced_quotes:
        return check_unbalanced_quotes_fail_closed(ctx.deobf) or {"decision": "deny", "reason_code": "MALFORMED_SHELL_QUOTES", "reason": "Malformed/unbalanced shell quotes are blocked fail-closed."}
    if any(has_stdin_shell_exec(c, _split_shell_segments, _tokenize_shell_tokens, _norm_cmd_verb) for c in ctx.all_views):
        return {"decision": "deny", "reason": "Piped or stdin shell execution (| powershell / | pwsh / | cmd / -Command -) is forbidden in run_command."}
    return None


def _coerce_cmd_ctx_and_root(ctx_or_cmd: Any, arg2: Any, project_root: Optional[Path]) -> Tuple[CommandContext, Path]:
    if isinstance(ctx_or_cmd, CommandContext):
        return ctx_or_cmd, (project_root if project_root is not None else arg2)
    return build_command_context(str(ctx_or_cmd or "")), (project_root if project_root is not None else _WORKSPACE_ROOT)


def _run_turbo_or_post_pytest(
    ctx: CommandContext, eff_root: Path, conv_id: str,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    turbo_denial = check_shell_confidentiality_and_turbo(ctx.deobf, eff_root, conv_id=conv_id or None)
    if turbo_denial is not None and turbo_denial.get("hard_deny"):
        return turbo_denial, False
    inline_py_denial, saw_python_c = _check_inline_python_ast_blocks(ctx.raw, ctx.deobf, eff_root, conv_id=conv_id)
    if inline_py_denial is not None:
        return inline_py_denial, saw_python_c
    if (iso_denial := _classify_isolated_pytest_violation(ctx.raw, ctx.deobf, eff_root)) is not None:
        return iso_denial, saw_python_c
    return turbo_denial, saw_python_c


def _check_cmd_early_blocks(ctx_or_cmd: Any, arg2: Any, project_root: Optional[Path] = None, conv_id: str = "") -> Tuple[Optional[Dict[str, Any]], bool]:
    """Esegue Online lock, unwrap depth, quote multi-view fail-closed, stdin shell, Turbo/hard-deny, AST inline e pytest isolato."""
    ctx, eff_root = _coerce_cmd_ctx_and_root(ctx_or_cmd, arg2, project_root)
    if (online_denial := _check_cmd_online_mutation(ctx.raw, ctx.deobf, eff_root)) is not None:
        return online_denial, False
    if (struct_denial := _check_ctx_structural_denial(ctx)) is not None:
        return struct_denial, False
    return _run_turbo_or_post_pytest(ctx, eff_root, conv_id)


def _check_online_or_local_appdata_cand(cand: Path) -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if is_nk_hooks_write_target(cand):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks state directory is forbidden."}
    return None


def _check_non_staged_file_target(
    cand: Path, cand_parts_low: list[str], cand_name_low: str,
    project_root: Path, strict_external: bool, conv_id: str,
) -> Optional[Dict[str, Any]]:
    if gov_res := _classify_gov_target_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if ext_den := is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external):
        return ext_den
    if cand_name_low == "patch_notes.md" or _is_whitelisted_outside_staging(cand, project_root):
        return {}
    if any(p in ("scripts", ".agents", "nk_genome", "schemas", "tests", "oracle_holdout", "benchmark_suite") for p in cand_parts_low):
        return {"decision": "deny", "reason": "Direct write to protected governance/code directories outside .staging/ is blocked; stage in .staging/ and promote via win32_2pc_engine.py."}
    return None


def _classify_resolved_file_target(
    cand: Path, project_root: Path, *, strict_external: bool = False, conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    """Classifica un percorso risolto rispetto a Online lock, EX-06, nk_hooks, .wal, staging, lock e dir protette."""
    if (early := _check_online_or_local_appdata_cand(cand)) is not None:
        return early
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")

    if ".wal" in cand_parts_low:
        return {"decision": "deny", "reason": "Direct write to .wal/ transaction logs is forbidden."}
    if _is_valid_staging_path(cand, project_root):
        return {}
    return _check_non_staged_file_target(cand, cand_parts_low, cand_name_low, project_root, strict_external, conv_id)


def _classify_cmd_lock_and_gov_write(cmd_low: str, sanitized_cmd: str, has_write_ind: bool, saw_python_c: bool = False) -> Optional[Dict[str, Any]]:
    """Valuta comandi shell relativi a oracle-lock CLI e scritture su artifact di governance."""
    _ = saw_python_c
    if (cli_res := _classify_oracle_lock_cli_cmd(cmd_low, has_write_ind)) is not None:
        return cli_res
    return _classify_shell_gov_artifact_write(sanitized_cmd) if has_write_ind else None


def _eval_single_cmd_seg(
    seg: str, project_root: Path, saw_python_c: bool, *, strict_external: bool = False, conv_id: str = "", temp_scripts_checked: bool = False,
) -> Optional[Dict[str, Any]]:
    """Valuta un singolo segmento shell escludendo cmdlet di ricerca RO puri privi di sink reali."""
    from _internal.nk_hook_gate.shell_search_mask import _is_pure_ro_search_segment
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator, _is_authorized_script_invocation

    if _is_pure_ro_search_segment(seg) or _is_safe_temp_git_segment(seg, project_root):
        return None
    seg_low = seg.replace("\\", "/").lower()
    seg_has_write = _has_cmd_write_indicator(seg, project_root, conv_id=conv_id, check_temp_scripts=not temp_scripts_checked)
    sanitized_seg = _sanitize_staged_tokens_in_cmd(seg_low)
    if (cmd_gov_res := _classify_cmd_lock_and_gov_write(seg_low, sanitized_seg, seg_has_write, saw_python_c)) is not None:
        if cmd_gov_res == {}:
            return None
        return cmd_gov_res
    if seg_has_write and not _is_authorized_script_invocation(seg, project_root):
        no_c_san = _sanitize_staged_tokens_in_cmd(_strip_verified_inline_py_c(seg).replace("\\", "/").lower())
        protected_scan_seg = _strip_invoked_python_script_path(no_c_san)
        if _PROTECTED_DIR_CMD_RE.search(protected_scan_seg):
            return {"decision": "deny", "reason": "Direct shell write to scripts/, .agents/, or nk_genome/ outside .staging/ is blocked; stage in .staging/ and promote via win32_2pc_engine.py."}
        if (b1_viol := _classify_non_redirection_write_targets(seg, project_root, strict_external=strict_external, conv_id=conv_id)) is not None:
            return b1_viol
    return None


def _classify_cmd_segments(
    ctx: CommandContext, project_root: Path, saw_python_c: bool, *, strict_external: bool = False, conv_id: str = "", temp_scripts_checked: bool = False,
) -> Optional[Dict[str, Any]]:
    """Valuta indicatori di scrittura, governance e directory protette per singolo segmento shell."""
    pending_ask: Optional[Dict[str, Any]] = None
    for seg in ctx.top_segments or (ctx.deobf,):
        res = _eval_single_cmd_seg(seg, project_root, saw_python_c, strict_external=strict_external, conv_id=conv_id, temp_scripts_checked=temp_scripts_checked)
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
        target_low = target_deobf.lower()
        if "-encodedcommand" in target_low or _ENCODED_CMD_RE.search(target_deobf) or _PS_COMMAND_WRAPPER_RE.search(target_deobf) or (not _FS_PATH_PREFIX_RE.match(_strip_wrapping_quotes(target_str)) and _SHELL_CMD_START_RE.match(target_deobf)):
            return "", target
    return target, cmd


def _check_single_ctx_redir(rt: str, project_root: Path, strict_external: bool, conv_id: str) -> Optional[Dict[str, Any]]:
    if rt != "__empty_redirect__" and rt.strip().lower() not in ("nul", "/dev/null"):
        cand_rt = _resolve_target_path(expand_temp_env_vars(rt), project_root)
        if is_nk_hooks_write_target(cand_rt):
            return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Shell redirection to nk_hooks state directory is forbidden."}
        if strict_external and (ext_den := is_out_of_workspace_write_denied(cand_rt, project_root, conv_id, strict_external)):
            return ext_den
    if not _is_safe_redirection_target(rt, project_root):
        return _classify_redirection_target_violation(rt, project_root, strict_external=strict_external, conv_id=conv_id)
    return None


def _check_ctx_redirection_targets(
    ctx: CommandContext, project_root: Path, *, strict_external: bool = False, conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import _extract_archive_targets, _extract_output_flag_targets, _extract_redirection_targets

    for rt in _extract_redirection_targets(ctx.raw) + _extract_output_flag_targets(ctx.raw) + _extract_archive_targets(ctx.raw):
        if (viol := _check_single_ctx_redir(rt, project_root, strict_external, conv_id)) is not None:
            return viol
    return None


def _classify_protected_target(target: str, cmd: str = "", project_root: Path = _WORKSPACE_ROOT, strict_external: bool = False, conv_id: str = "") -> Dict[str, Any]:
    """Classifica i target protetti, CommandContext multi-view, flag override e comandi shell."""
    target, cmd = _maybe_promote_target_to_cmd(target, cmd)
    cmd_str = str(cmd or "")
    ctx: Optional[CommandContext] = None
    saw_python_c = False
    if cmd_str:
        from _internal.nk_hook_gate.shell_parser import _has_unquoted_ps_backtick_obfuscation
        from _internal.nk_hook_gate.shell_write_detector import _check_governance_override_denial, _has_unstaged_temp_script_targeting_protected

        ctx = build_command_context(cmd_str)
        if (gov_denial := _check_governance_override_denial(ctx.raw, ctx.deobf, project_root)) is not None:
            return gov_denial
        if _has_unquoted_ps_backtick_obfuscation(ctx.raw):
            return {"decision": "deny", "reason": "Obfuscated PowerShell backtick command execution is forbidden in run_command.", "hard_deny": True}
        for candidate_cmd in ctx.all_views:
            if _ENCODED_CMD_RE.search(candidate_cmd) or _DYNAMIC_PS_EXEC_RE.search(candidate_cmd):
                return {"decision": "deny", "reason": "Obfuscated PowerShell -EncodedCommand / Invoke-Expression (iex/icm) / dynamic & call is forbidden in run_command.", "hard_deny": True}
            if _DESTRUCTIVE_GIT_RE.search(candidate_cmd):
                return {"decision": "deny", "reason": "Destructive git command (checkout/restore/reset --hard/clean -f) is forbidden.", "hard_deny": True}
        early_denial, saw_python_c = _check_cmd_early_blocks(ctx, project_root, conv_id=conv_id)
        if early_denial is not None:
            return early_denial
    if target and target.strip():
        if _has_ntfs_ads_stream(target):
            return {"decision": "deny", "reason": "NTFS Alternate Data Streams (:) are forbidden in file targets."}
        if _has_ancestor_reparse_escape(target, project_root):
            return {"decision": "deny", "reason": "Symlink or reparse point escape on target or ancestor path is forbidden (anti-TOCTOU)."}
        if (target_res := _classify_resolved_file_target(_resolve_target_path(target, project_root), project_root, strict_external=strict_external, conv_id=conv_id)) is not None:
            return target_res
    if ctx is not None:
        if (redir_viol := _check_ctx_redirection_targets(ctx, project_root, strict_external=strict_external, conv_id=conv_id)) is not None:
            return redir_viol
        if _has_unstaged_temp_script_targeting_protected(ctx.raw, project_root, conv_id=conv_id):
            return {"decision": "deny", "reason": "Execution of unstaged Temp/scratch script targeting protected paths outside .staging/ is blocked."}
        if (seg_res := _classify_cmd_segments(ctx, project_root, saw_python_c, strict_external=strict_external, conv_id=conv_id, temp_scripts_checked=True)) is not None:
            return seg_res
    return {}


__all__ = [
    "CommandContext", "_check_inline_python_ast_blocks", "_classify_isolated_pytest_violation",
    "_classify_non_redirection_write_targets", "_classify_protected_target", "_classify_redirection_target_violation",
    "_extract_candidate_write_targets", "_looks_like_write_path_candidate", "build_command_context",
]
