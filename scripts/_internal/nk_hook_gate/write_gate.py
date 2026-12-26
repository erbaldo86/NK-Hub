# [ROLE]: Primary PreToolUse security anchor (_handle_write_gate) for EX-06 and write guards.
"""Ancora di sicurezza primaria _handle_write_gate per PreToolUse (EX-06, %TEMP% git, target
non-redirezione).
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from _internal.nk_hook_gate import _READ_ONLY_TOOLS_SET, is_leaf_subagent_payload
from _internal.nk_hook_gate.constants import (
    _PROTECTED_PROJECT_SEGMENTS,
    _UNSTAGE_CODE_DIR_CMD_RE,
    _WORKSPACE_ROOT,
    pre_command_gate,
)
from _internal.nk_hook_gate.json_io import (
    _extract_args_dict,
    _extract_first_section,  # noqa: F401
    _extract_historical_headers,  # noqa: F401
    _extract_tool_identity,
    _has_unsafe_readonly_args,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_external_project,
    _deny_leaf_cabina_write,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _is_cabina_data_subpath,
    _is_cabina_workspace_root,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_nt_device_namespace,
    _is_protected_local_appdata_nk_path,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_effective_hub_root,
    _resolve_target_path,
    _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.target_classifier import (
    _classify_protected_target,
    _is_safe_temp_git_segment,
    _strip_verified_inline_py_c,
)
from _internal.nk_hook_gate.write_gate_inputs import (  # noqa: F401
    _CHUNK_REP_KEYS,
    _CHUNK_TARGET_KEYS,
    _CMD_KEYS,
    _CONTENT_KEYS,
    _D4_SAFE_ENV_NAMES,
    _D4_SECRET_DIR_PARTS,
    _D4_SECRET_NAMES,
    _SENSITIVE_CWD_PARTS,
    _SHELL_CWD_KEY_NORMS,
    _SINGLE_REP_KEYS,
    _TARGET_KEY_NORMS,
    _TARGET_KEYS,
    _check_direct_lane_write_access,
    _check_patch_notes_prepend,
    _check_protected_cwd_shell_gate,
    _check_single_protected_cwd,
    _check_tensor_session_promote_gate,
    _collect_dict_write_targets,
    _collect_top_write_targets,
    _extract_all_write_targets,
    _extract_write_inputs,
    _first_nonempty_str,
    _first_present_arg,
    _has_promote_trigger,
    _is_canonical_patch_notes,
    _is_d4_secret_write_target,
    _is_pure_consolidate_merge_only_cmd,
    _is_sensitive_cwd_dir,
    _is_top_target_key,
    _iter_nested_write_targets,
    _iter_shell_cwd_paths,
    _iter_shell_cwd_raw,
    _resolve_write_cmd,
    _simulate_patch_notes_chunks,
    _simulate_patch_notes_edit,
    _suppress_merge_only_cli_trigger,
    _verify_direct_promote_cmd,
    _walk_nested_dict,
    _walk_nested_write_value,
)
from _internal.nk_hook_gate.write_gate_shell_guards import (  # noqa: F401
    _LEAF_ALT_CD_RE,
    _LEAF_CABINA_DENY_RES,
    _PY_EXEC_VERBS,
    _WF_BAD_GIT_FLAGS,
    _WF_BAD_PY_FLAGS,
    _WF_RO_GIT_SUBS,
    _WORKER_FENCE_CLI_RE,
    _WORKER_FENCE_DENY_RES,
    _WORKER_FENCE_JOINED_RE,
    _WORKER_FENCE_RO_VERBS,
    _check_leaf_shell_cabina_write,
    _check_worker_fence_cli_deny,
    _is_ro_worker_fence_seg,
    _is_wf_canonical_script,
    _is_wf_ro_git,
    _is_wf_ro_linter,
    _seg_executes_cabina_script,
)
from _internal.nk_hook_gate.write_gate_targets import (  # noqa: F401
    _ASSIGNED_LITERAL_RE,
    _BARE_PROTECTED_NAMES,
    _CABINA_SAFE_KV_SKIP_FLAGS,
    _CABINA_SAFE_SWITCH_FLAGS,
    _CALL_PATH_TOKEN_RE,
    _DOTNET_IO_TYPE_NAMES,
    _DOTNET_SHORT_MEMBERS,
    _DOTNET_SHORT_TYPES,
    _NESTED_WRITE_LIST_KEYS,
    _PATH_FLAG_MIN_PREFIXES,
    _PATH_PREFIX_FLAG_NAMES,
    _PS_COPY_LIKE_SHUTIL,
    _PS_FLAG_KV_RE,
    _QUOTED_NOSPACE_LITERAL_RE,
    _REDIR_OP_TOKENS,
    _SC_AC_VERBS,
    _VALUE_NEXT_FLAGS,
    _allowed_py_script_idx,
    _classify_non_redirection_write_targets,
    _collect_call_expr_targets,
    _collect_seg_write_targets,
    _extract_candidate_write_targets,
    _extract_effective_kv_target,
    _extract_path_prefix_arg,
    _handle_non_inline_flag,
    _is_bare_cmd_verb_tok,
    _is_bare_path_flag,
    _is_bare_write_target,
    _is_non_path_write_tok,
    _is_path_flag_name,
    _iter_safe_non_inline_tokens,
    _looks_like_write_path_candidate,
    _seg_has_non_ro_write_activity,
    _seg_strict_cabina,
    _should_skip_sc_ac_val,
    _step_non_inline_tok,
)

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

if False:  # pragma: no cover: specchio statico export lazy per ast_guard_validator
    from _internal.nk_hook_gate.turbo_policy_guard import (  # noqa: F401
        _HARD_DENY_CTX,
        _is_safe_ro_external_cmd,
        check_readonly_tool_confidentiality,
        is_nk_hooks_write_target,
        is_out_of_workspace_write_denied,
    )

_LAZY_WG_EXPORTS: Dict[str, str] = {
    "_HARD_DENY_CTX": "_internal.nk_hook_gate.turbo_policy_guard",
    "_is_safe_ro_external_cmd": "_internal.nk_hook_gate.turbo_policy_guard",
    "check_readonly_tool_confidentiality": "_internal.nk_hook_gate.turbo_policy_guard",
    "is_nk_hooks_write_target": "_internal.nk_hook_gate.turbo_policy_guard",
    "is_out_of_workspace_write_denied": "_internal.nk_hook_gate.turbo_policy_guard",
}


def __getattr__(name: str) -> Any:
    if mod_path := _LAZY_WG_EXPORTS.get(name):
        val = getattr(importlib.import_module(mod_path), name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_RESOURCE_MCP_ROUTED_KEYS = ("ServerName", "server_name", "serverName", "Uri", "uri")


@dataclass(frozen=True, slots=True)
class _WriteGateCtx:
    """Contesto immutabile interno per la valutazione del write-gate PreToolUse."""

    tool_name: str
    tool_low: str
    args: Dict[str, Any]
    payload: Dict[str, Any]
    project_root: Path
    strict_external: bool
    cli_target: str
    cli_cmd: str
    cli_content: str
    conv_id: str


@dataclass(frozen=True, slots=True)
class _WriteTargetInputs:
    """Input normalizzati (target, comando, chunk e flag foglia) per la valutazione write-gate."""

    target: str
    cmd: str
    cmd_deobf: str
    cmd_low: str
    chunks: List[Any]
    new_content: str
    is_leaf: bool = False


def _evaluate_pre_command_gates(
    cmd_deobf: str,
    cmd_low: str,
    project_root: Path,
    conv_id: str = "",
    *,
    is_leaf: bool = False,
    cwd_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue pre_command_gate, blocco nk_worker_fence CLI e Tensor-RSI promote gate."""
    _ = is_leaf
    if hallucinated_res := pre_command_gate(cmd_deobf):
        return hallucinated_res
    if wf_res := _check_worker_fence_cli_deny(
        cmd_deobf, project_root=project_root, cwd_path=cwd_path
    ):
        return wf_res
    return _check_tensor_session_promote_gate(cmd_deobf, cmd_low, project_root, conv_id=conv_id)


def _is_protected_unstaged_direct_target(cand: Path, cand_parts_low: List[str]) -> bool:
    """Identifica target protetti o percorsi NK Proget/Locale/ scritti fuori da .staging/."""
    return _is_nk_proget_locale_target(cand) or any(
        p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low
    )


def _seg_has_unauthorized_write(seg: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta un singolo segmento shell isolatamente consentendo cloni git isolati in %TEMP%."""
    from _internal.nk_hook_gate.shell_write_detector import (
        _has_cmd_write_indicator,
        _has_unstaged_temp_script_targeting_protected,
        _is_authorized_script_invocation,
    )

    if _is_safe_temp_git_segment(seg, project_root):
        return False
    seg_low = seg.replace("\\", "/").lower()
    is_temp_writer = _has_unstaged_temp_script_targeting_protected(
        seg, project_root, conv_id=conv_id
    )
    sanitized_seg = _sanitize_staged_tokens_in_cmd(
        _strip_verified_inline_py_c(seg).replace("\\", "/").lower()
    )
    has_write_ind = is_temp_writer or _has_cmd_write_indicator(
        seg, project_root, conv_id=conv_id, check_temp_scripts=False
    )
    is_pure_pytest = ("pytest" in seg_low) and not has_write_ind
    is_auth_script = _is_authorized_script_invocation(seg, project_root)
    ext_cmd_unstage = (
        _cmd_mentions_external_project(sanitized_seg)
        and not is_auth_script
        and not is_pure_pytest
        and (has_write_ind or bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)))
    )
    local_cmd_unstage = (
        not is_auth_script
        and bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg))
        and has_write_ind
    )
    return ext_cmd_unstage or local_cmd_unstage or (is_temp_writer and not is_auth_script)


def _has_unauthorized_shell_write(cmd: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta ogni segmento shell isolatamente consentendo cloni git isolati in %TEMP% e comandi RO
    esterni.
    """
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

    if _is_safe_ro_external_cmd(cmd):
        return False
    return any(
        _seg_has_unauthorized_write(seg, project_root, conv_id=conv_id)
        for seg in (_split_shell_segments(cmd) or [cmd])
    )


def _check_shell_write_and_lane_gate(
    cmd: str, project_root: Path, conv_id: str, cmd_deobf: str = "", *, is_leaf: bool = False
) -> Dict[str, Any]:
    """Verifica scritture shell non autorizzate e isolamento cross-lane verso .staging/lanes/."""
    if leaf_sh := _check_leaf_shell_cabina_write(
        cmd_deobf or cmd, project_root, conv_id, is_leaf=is_leaf
    ):
        return leaf_sh
    if _has_unauthorized_shell_write(cmd, project_root, conv_id=conv_id):
        return {
            "decision": "deny",
            "reason": (
                "Direct write to src_app/, app/, or tests/ outside .staging/ is blocked; stage "
                "and promote via win32_2pc_engine.py."
            ),
        }
    return {}


def _check_direct_write_preconditions(
    cand: Path,
    project_root: Path,
    conv_id: str,
    strict_external: bool,
    *,
    raw_target: str = "",
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    if raw_target and _is_nt_device_namespace(raw_target):
        return {"decision": "deny", "reason": "NT device namespace path is forbidden."}
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if leaf_cab_den := _deny_leaf_cabina_write(cand, project_root, is_leaf=is_leaf):
        return leaf_cab_den
    from _internal.nk_hook_gate.turbo_policy_guard import (
        is_nk_hooks_write_target,
        is_out_of_workspace_write_denied,
    )

    if is_nk_hooks_write_target(cand):
        return {
            "decision": "deny",
            "reason_code": "NK_HOOKS_WRITE_DENIED",
            "reason": (
                "Direct write to nk_hooks/nk_parallel/nk_mission_hub state directory is forbidden."
            ),
        }
    if _is_cabina_workspace_root(project_root) and not _is_cabina_data_subpath(
        cand, project_root, raw_target=raw_target
    ):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Cabina Control Plane workspace allows writes only to state/, lab/, triage/ "
                "data files; delegate code edits to NK Hub."
            ),
        }
    if _is_d4_secret_write_target(cand):
        return {
            "decision": "deny",
            "reason_code": "D4_SECRET_WRITE_DENIED",
            "reason": "Direct write to secret/key/env artifact is forbidden (D-04).",
        }
    if _is_valid_staging_path(cand, project_root):
        if lane_den := _check_direct_lane_write_access(cand, conv_id):
            return lane_den
        return {}
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_direct_file_write_target(
    target: str,
    project_root: Path,
    args: Dict[str, Any],
    chunks: List[Any],
    new_content: str,
    conv_id: str,
    strict_external: bool = False,
    *,
    is_leaf: bool = False,
) -> Dict[str, Any]:
    cand = _resolve_target_path(target, project_root)
    if (
        pre_den := _check_direct_write_preconditions(
            cand, project_root, conv_id, strict_external, raw_target=target, is_leaf=is_leaf
        )
    ) is not None:
        return pre_den
    cand_parts_low, cand_name_low = (
        [p.lower().rstrip(". ") for p in cand.parts],
        cand.name.lower().split(":", 1)[0].rstrip(". "),
    )
    base_roots = (
        _resolve_effective_hub_root(project_root),
        _canonical_path(project_root),
        _canonical_path(_WORKSPACE_ROOT),
    )
    if cand_name_low == "patch_notes.md" and _is_canonical_patch_notes(cand, base_roots):
        return _check_patch_notes_prepend(cand, args, chunks, new_content)
    if _is_whitelisted_outside_staging(cand, project_root):
        return {}
    if _is_protected_unstaged_direct_target(cand, cand_parts_low):
        return {
            "decision": "deny",
            "reason": (
                "Direct write outside .staging/ to protected code or test directories is "
                "blocked; stage and promote via win32_2pc_engine.py."
            ),
        }
    if any(cand == base_r or base_r in cand.parents for base_r in base_roots):
        return {
            "decision": "deny",
            "reason": (
                "Default-deny: direct write inside project root outside .staging/ is forbidden "
                "([RULE-00])."
            ),
        }
    return {}


def _is_ro_fast_gate_bypassed_args(tool_low: str, args: Dict[str, Any]) -> bool:
    if _has_unsafe_readonly_args(args):
        return True
    return (
        tool_low in ("list_resources", "read_resource")
        and isinstance(args, dict)
        and any(k in args for k in _RESOURCE_MCP_ROUTED_KEYS)
    )


def _check_readonly_fast_gate(
    tool_name: str,
    tool_low: str,
    args: Dict[str, Any],
    project_root: Path,
    cli_target: str,
    cli_cmd: str,
    cli_content: str,
    conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    if tool_low not in _READ_ONLY_TOOLS_SET:
        return None
    from _internal.nk_hook_gate.turbo_policy_guard import check_readonly_tool_confidentiality

    if conf_den := check_readonly_tool_confidentiality(
        tool_name, args, project_root, conv_id=conv_id
    ):
        return conf_den
    return (
        {}
        if (
            not cli_target
            and not cli_cmd
            and not cli_content
            and not _is_ro_fast_gate_bypassed_args(tool_low, args)
        )
        else None
    )


def _eval_write_targets(ctx: _WriteGateCtx, inputs: _WriteTargetInputs) -> Dict[str, Any]:
    all_targets, has_conflict = _extract_all_write_targets(ctx.args, inputs.target)
    if has_conflict:
        return {
            "decision": "deny",
            "reason_code": "DUAL_KEY_TARGET_SMUGGLING",
            "reason": "Conflicting target keys detected in tool payload (fail-closed).",
        }
    for t_item in all_targets:
        if prot_t := _classify_protected_target(
            t_item,
            "",
            ctx.project_root,
            strict_external=ctx.strict_external,
            conv_id=ctx.conv_id,
            is_leaf=inputs.is_leaf,
        ):
            return prot_t
        if tgt_res := _classify_direct_file_write_target(
            t_item,
            ctx.project_root,
            ctx.args,
            inputs.chunks,
            inputs.new_content,
            ctx.conv_id,
            strict_external=ctx.strict_external,
            is_leaf=inputs.is_leaf,
        ):
            return tgt_res
    return {}


def _eval_write_cmd(ctx: _WriteGateCtx, inputs: _WriteTargetInputs) -> Dict[str, Any]:
    if not inputs.cmd_low:
        return {}
    cmd_eff = inputs.cmd_deobf or inputs.cmd
    if cwd_res := _check_protected_cwd_shell_gate(ctx.args, cmd_eff, ctx.project_root):
        return cwd_res
    extra_dirs = tuple(
        p for p in _iter_shell_cwd_paths(ctx.args, ctx.project_root) if p != ctx.project_root
    )
    if leaf_sh := _check_leaf_shell_cabina_write(
        cmd_eff, ctx.project_root, ctx.conv_id, is_leaf=inputs.is_leaf, extra_base_dirs=extra_dirs
    ):
        return leaf_sh
    if prot_c := _classify_protected_target(
        "",
        inputs.cmd,
        ctx.project_root,
        strict_external=ctx.strict_external,
        conv_id=ctx.conv_id,
        is_leaf=inputs.is_leaf,
    ):
        return prot_c
    return _check_shell_write_and_lane_gate(
        inputs.cmd,
        ctx.project_root,
        ctx.conv_id,
        cmd_deobf=inputs.cmd_deobf,
        is_leaf=inputs.is_leaf,
    )


def _eval_write_target_and_cmd(ctx: _WriteGateCtx, inputs: _WriteTargetInputs) -> Dict[str, Any]:
    if tgt_den := _eval_write_targets(ctx, inputs):
        return tgt_den
    return _eval_write_cmd(ctx, inputs)


def _check_crit01_or_readonly(ctx: _WriteGateCtx) -> Optional[Dict[str, Any]]:
    return _check_readonly_fast_gate(
        ctx.tool_name,
        ctx.tool_low,
        ctx.args,
        ctx.project_root,
        ctx.cli_target,
        ctx.cli_cmd,
        ctx.cli_content,
        conv_id=ctx.conv_id,
    )


def _check_mcp_or_orch_dispatch(ctx: _WriteGateCtx) -> Optional[Dict[str, Any]]:
    _ = ctx
    return None


def _eval_worker_fence_gate(
    ctx: _WriteGateCtx, target: str, cmd_deobf: str
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.worker_fence_state import (
        evaluate_worker_fence_pretool,
        has_active_worker_fence,
    )

    if not has_active_worker_fence():
        return None
    wf_targets, wf_conflict = _extract_all_write_targets(ctx.args, target)
    if wf_conflict:
        return {
            "decision": "deny",
            "reason_code": "DUAL_KEY_TARGET_SMUGGLING",
            "reason": "Conflicting target keys detected in tool payload (fail-closed).",
        }
    return evaluate_worker_fence_pretool(ctx.conv_id, wf_targets, cmd_deobf, ctx.project_root)


def _handle_write_gate_inner(ctx: _WriteGateCtx) -> Dict[str, Any]:
    if (pre_den := _check_crit01_or_readonly(ctx)) is not None:
        return pre_den
    target, cmd, chunks, new_content = _extract_write_inputs(
        ctx.args, ctx.cli_target, ctx.cli_cmd, ctx.cli_content, tool_low=ctx.tool_low
    )
    if (disp_res := _check_mcp_or_orch_dispatch(ctx)) is not None:
        return disp_res
    is_leaf = bool(is_leaf_subagent_payload(ctx.payload))
    cmd_deobf, cmd_low = "", ""
    if cmd.strip():
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks

        cmd_deobf = _deobfuscate_ps_backticks(cmd)
        cmd_low = cmd_deobf.replace("\\", "/").lower()
        cwd_paths = list(dict.fromkeys(_iter_shell_cwd_paths(ctx.args, ctx.project_root)))
        for cwd_p in cwd_paths or [None]:
            if pre_res := _evaluate_pre_command_gates(
                cmd_deobf,
                cmd_low,
                ctx.project_root,
                conv_id=ctx.conv_id,
                is_leaf=is_leaf,
                cwd_path=cwd_p,
            ):
                return pre_res
    if wf_den := _eval_worker_fence_gate(ctx, target, cmd_deobf):
        return wf_den
    inputs = _WriteTargetInputs(
        target=target,
        cmd=cmd,
        cmd_deobf=cmd_deobf,
        cmd_low=cmd_low,
        chunks=chunks,
        new_content=new_content,
        is_leaf=is_leaf,
    )
    return _eval_write_target_and_cmd(ctx, inputs)


def _handle_write_gate(
    payload: Dict[str, Any],
    project_root: Path,
    strict_external: bool,
    cli_target: str,
    cli_cmd: str,
    cli_content: str,
    conv_id: str = "",
) -> Dict[str, Any]:
    """
    Valuta la sicurezza delle scritture su file, CRIT-01 foglia o dei comandi prima dell'esecuzione.
    """
    from _internal.nk_hook_gate.turbo_policy_guard import _HARD_DENY_CTX

    tool_call, tool_name = _extract_tool_identity(payload)
    tool_low, args = tool_name.lower(), _extract_args_dict(payload, tool_call)
    ctx = _WriteGateCtx(
        tool_name=tool_name,
        tool_low=tool_low,
        args=args,
        payload=payload,
        project_root=project_root,
        strict_external=strict_external,
        cli_target=cli_target,
        cli_cmd=cli_cmd,
        cli_content=cli_content,
        conv_id=conv_id,
    )
    ctx_tok = _HARD_DENY_CTX.set((conv_id, tool_name or "run_command"))
    try:
        return _handle_write_gate_inner(ctx)
    finally:
        _HARD_DENY_CTX.reset(ctx_tok)


def evaluate_pre_tool_use(
    payload: Dict[str, Any],
    project_root: Optional[Path] = None,
    *,
    strict_external: bool = False,
    conv_id: str = "",
) -> Dict[str, Any]:
    """Valuta un payload PreToolUse restituendo un dict normalizzato con chiave decision."""
    if not isinstance(payload, dict):
        return {"decision": "deny", "reason": "Invalid PreToolUse payload."}
    eff_root = _RuntimePath(project_root) if project_root is not None else _RuntimePath.cwd()
    res = _handle_write_gate(payload, eff_root, strict_external, "", "", "", conv_id=conv_id)
    return res if "decision" in res else {"decision": "allow"}


__all__ = [
    "check_readonly_tool_confidentiality",
    "evaluate_pre_tool_use",
    "is_nk_hooks_write_target",
    "is_out_of_workspace_write_denied",
]
