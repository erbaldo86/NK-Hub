"""Ancora di sicurezza primaria _handle_write_gate per PreToolUse (EX-06 & %TEMP% git)."""

from __future__ import annotations

from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from _internal.nk_hook_gate.constants import _PROTECTED_PROJECT_SEGMENTS, _UNSTAGE_CODE_DIR_CMD_RE, _WORKSPACE_ROOT, pre_command_gate
from _internal.nk_hook_gate.core_env import _READ_ONLY_TOOLS_SET
from _internal.nk_hook_gate.guard_helpers_v4 import check_cli_conv_id_and_lane_ownership
from _internal.nk_hook_gate.json_io import _extract_args_dict, _extract_tool_identity, _has_unsafe_readonly_args
from _internal.nk_hook_gate.lane_write_guard import (
    check_lane_plan_write_authorization, check_lane_write_authorization, check_shell_lane_write_authorization,
    verify_promote_targets_with_lanes,  # noqa: F401
)
from _internal.nk_hook_gate.orchestration_gate import extract_manage_task_send_input_cmd  # noqa: F401
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _cmd_mentions_external_project, _deny_local_appdata_nk, _deny_online_readonly,
    _is_nk_proget_locale_target, _is_nk_proget_online_target, _is_protected_local_appdata_nk_path,
    _is_valid_staging_path, _is_whitelisted_outside_staging, _resolve_effective_hub_root,
    _resolve_target_path, _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.target_classifier import _classify_protected_target
from _internal.nk_hook_gate.target_classifier_helpers import _is_safe_temp_git_segment, _strip_verified_inline_py_c
from _internal.nk_hook_gate.turbo_policy_guard import _HARD_DENY_CTX, check_readonly_tool_confidentiality, is_nk_hooks_write_target, is_out_of_workspace_write_denied
from _internal.nk_hook_gate.write_gate_helpers import (
    _CHUNK_REP_KEYS,  # noqa: F401
    _CHUNK_TARGET_KEYS,  # noqa: F401
    _CMD_KEYS,  # noqa: F401
    _CONTENT_KEYS,  # noqa: F401
    _PROMOTE_VALUE_FLAGS,  # noqa: F401
    _SINGLE_REP_KEYS,  # noqa: F401
    _TARGET_KEYS,  # noqa: F401
    _check_patch_notes_prepend,  # noqa: F401
    _check_tensor_session_promote_gate,  # noqa: F401
    _extract_promote_root_candidates,  # noqa: F401
    _extract_write_inputs,  # noqa: F401
    _first_nonempty_str,  # noqa: F401
    _first_present_arg,  # noqa: F401
    _has_promote_trigger,  # noqa: F401
    _is_canonical_patch_notes,  # noqa: F401
    _is_mcp_promote_tier_a,  # noqa: F401
    _is_pure_consolidate_merge_only_cmd,  # noqa: F401
    _resolve_write_cmd,  # noqa: F401
    _simulate_patch_notes_chunks,  # noqa: F401
    _simulate_patch_notes_edit,  # noqa: F401
    _suppress_merge_only_cli_trigger,  # noqa: F401
    _verify_direct_promote_cmd,  # noqa: F401
    _verify_mcp_lane_ownership,  # noqa: F401
    _verify_mcp_slot_if_needed,  # noqa: F401
    _verify_mcp_sovereign_promote,  # noqa: F401
)

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

_RESOURCE_MCP_ROUTED_KEYS = ("ServerName", "server_name", "serverName", "Uri", "uri")


def _evaluate_pre_command_gates(cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "") -> Dict[str, Any]:
    """Esegue pre_command_gate, CLI conv_id/ownership e Tensor-RSI promote gate."""
    if hallucinated_res := pre_command_gate(cmd_deobf):
        return hallucinated_res
    if cli_res := check_cli_conv_id_and_lane_ownership(cmd_deobf, project_root, conv_id, _extract_promote_root_candidates):
        return cli_res
    return _check_tensor_session_promote_gate(cmd_deobf, cmd_low, project_root, conv_id=conv_id)


def _is_protected_unstaged_direct_target(cand: Path, cand_parts_low: List[str]) -> bool:
    """Identifica target protetti o percorsi NK Proget/Locale/ scritti fuori da .staging/."""
    return _is_nk_proget_locale_target(cand) or any(p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low)


def _seg_has_unauthorized_write(seg: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta un singolo segmento shell contro scritture non autorizzate fuori da .staging/."""
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator, _has_unstaged_temp_script_targeting_protected, _is_authorized_script_invocation

    if _is_safe_temp_git_segment(seg, project_root):
        return False
    seg_low = seg.replace("\\", "/").lower()
    is_temp_writer = _has_unstaged_temp_script_targeting_protected(seg, project_root, conv_id=conv_id)
    sanitized_seg = _sanitize_staged_tokens_in_cmd(_strip_verified_inline_py_c(seg).replace("\\", "/").lower())
    has_write_ind = is_temp_writer or _has_cmd_write_indicator(seg, project_root, conv_id=conv_id, check_temp_scripts=False)
    is_pure_pytest = ("pytest" in seg_low) and not has_write_ind
    is_auth_script = _is_authorized_script_invocation(seg, project_root)
    ext_cmd_unstage = _cmd_mentions_external_project(sanitized_seg) and not is_auth_script and not is_pure_pytest and (has_write_ind or bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)))
    local_cmd_unstage = not is_auth_script and bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)) and has_write_ind
    return ext_cmd_unstage or local_cmd_unstage or (is_temp_writer and not is_auth_script)


def _has_unauthorized_shell_write(cmd: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta ogni segmento shell isolatamente consentendo cloni git isolati in %TEMP%."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    return any(_seg_has_unauthorized_write(seg, project_root, conv_id=conv_id) for seg in (_split_shell_segments(cmd) or [cmd]))


def _check_shell_write_and_lane_gate(cmd: str, project_root: Path, conv_id: str, cmd_deobf: str = "") -> Dict[str, Any]:
    """Verifica scritture shell non autorizzate e isolamento cross-lane verso .staging/lanes/."""
    if _has_unauthorized_shell_write(cmd, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason": "Direct write to src_app/, app/, or tests/ outside .staging/ is blocked; stage and promote via win32_2pc_engine.py."}
    return check_shell_lane_write_authorization(cmd_deobf or cmd, project_root, conv_id)


def _check_direct_write_preconditions(cand: Path, project_root: Path, conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if is_nk_hooks_write_target(cand):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks/nk_parallel/nk_mission_hub state directory is forbidden."}
    if _is_valid_staging_path(cand, project_root):
        return check_lane_write_authorization(cand, project_root, conv_id)
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_direct_file_write_target(
    target: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool = False,
) -> Dict[str, Any]:
    cand = _resolve_target_path(target, project_root)
    if (pre_den := _check_direct_write_preconditions(cand, project_root, conv_id, strict_external)) is not None:
        return pre_den
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    if cand_name_low == "patch_notes.md" and _is_canonical_patch_notes(cand, base_roots):
        return _check_patch_notes_prepend(cand, args, chunks, new_content)
    if _is_whitelisted_outside_staging(cand, project_root):
        return check_lane_plan_write_authorization(cand, project_root, conv_id)
    if _is_protected_unstaged_direct_target(cand, cand_parts_low):
        return {"decision": "deny", "reason": "Direct write outside .staging/ to protected code or test directories is blocked; stage and promote via win32_2pc_engine.py."}
    if any(cand == base_r or base_r in cand.parents for base_r in base_roots):
        return {"decision": "deny", "reason": "Default-deny: direct write inside project root outside .staging/ is forbidden ([RULE-00])."}
    return {}


def _is_ro_fast_gate_bypassed_args(tool_low: str, args: Dict[str, Any]) -> bool:
    if _has_unsafe_readonly_args(args):
        return True
    return tool_low in ("list_resources", "read_resource") and isinstance(args, dict) and any(k in args for k in _RESOURCE_MCP_ROUTED_KEYS)


def _check_readonly_fast_gate(
    tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path,
    cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    if tool_low not in _READ_ONLY_TOOLS_SET:
        return None
    if conf_den := check_readonly_tool_confidentiality(tool_name, args, project_root, conv_id=conv_id):
        return conf_den
    if not cli_target and not cli_cmd and not cli_content and not _is_ro_fast_gate_bypassed_args(tool_low, args):
        return {}
    return None


def _eval_write_target_and_cmd(target: str, cmd: str, cmd_deobf: str, cmd_low: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool) -> Dict[str, Any]:
    if target.strip():
        if prot_t := _classify_protected_target(target, "", project_root, strict_external=strict_external, conv_id=conv_id):
            return prot_t
        if tgt_res := _classify_direct_file_write_target(target, project_root, args, chunks, new_content, conv_id, strict_external=strict_external):
            return tgt_res
    if cmd_low:
        if prot_c := _classify_protected_target("", cmd, project_root, strict_external=strict_external, conv_id=conv_id):
            return prot_c
        return _check_shell_write_and_lane_gate(cmd, project_root, conv_id, cmd_deobf=cmd_deobf)
    return {}


def _check_crit01_or_readonly(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, cli_content: str, payload: Dict[str, Any], conv_id: str = "") -> Optional[Dict[str, Any]]:
    if tool_low in ("call_mcp_tool", "list_resources", "read_resource") or tool_low.startswith("mcp_"):
        from _internal.nk_hook_gate.mcp_classifier import _check_leaf_subagent_mcp_crit01

        if (crit01_den := _check_leaf_subagent_mcp_crit01(tool_name, payload)) is not None:
            return crit01_den
    return _check_readonly_fast_gate(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, conv_id=conv_id)


def _check_mcp_or_orch_dispatch(
    tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path,
    cli_target: str, cli_cmd: str, payload: Dict[str, Any], conv_id: str, strict_external: bool,
) -> Optional[Dict[str, Any]]:
    has_mcp = (
        tool_low in ("call_mcp_tool", "list_resources", "read_resource")
        or tool_low.startswith("mcp_")
        or (not cli_cmd and not cli_target and any(k in args for k in ("ServerName", "server_name", "serverName", "mcp_tool_name", "mcpToolName")))
    )
    if has_mcp:
        from _internal.nk_hook_gate.mcp_classifier import _classify_mcp_tool_call

        return _classify_mcp_tool_call(args, project_root, fallback_tool_name=tool_name, conv_id=conv_id, strict_external=strict_external, payload=payload)
    if tool_low in ("define_subagent", "invoke_subagent", "run_workflow", "swarm"):
        from _internal.nk_hook_gate.orchestration_gate import check_orchestration_tool_gate

        return check_orchestration_tool_gate(tool_name, tool_low, args, project_root, payload=payload, conv_id=conv_id)
    return None


def _handle_write_gate_inner(
    tool_name: str, tool_low: str, args: Dict[str, Any], payload: Dict[str, Any],
    project_root: Path, strict_external: bool, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str,
) -> Dict[str, Any]:
    if (pre_den := _check_crit01_or_readonly(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, payload, conv_id=conv_id)) is not None:
        return pre_den
    if (disp_res := _check_mcp_or_orch_dispatch(tool_name, tool_low, args, project_root, cli_target, cli_cmd, payload, conv_id, strict_external)) is not None:
        return disp_res
    target, cmd, chunks, new_content = _extract_write_inputs(args, cli_target, cli_cmd, cli_content, tool_low=tool_low)
    cmd_deobf, cmd_low = "", ""
    if cmd.strip():
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks

        cmd_deobf = _deobfuscate_ps_backticks(cmd)
        cmd_low = cmd_deobf.replace("\\", "/").lower()
        if pre_res := _evaluate_pre_command_gates(cmd_deobf, cmd_low, project_root, conv_id=conv_id):
            return pre_res
    return _eval_write_target_and_cmd(target, cmd, cmd_deobf, cmd_low, project_root, args, chunks, new_content, conv_id, strict_external)


def _handle_write_gate(payload: Dict[str, Any], project_root: Path, strict_external: bool, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "") -> Dict[str, Any]:
    """Valuta la sicurezza delle scritture su file, CRIT-01 foglia o dei comandi prima dell'esecuzione."""
    tool_call, tool_name = _extract_tool_identity(payload)
    tool_low, args = tool_name.lower(), _extract_args_dict(payload, tool_call)
    ctx_tok = _HARD_DENY_CTX.set((conv_id, tool_name or "run_command"))
    try:
        return _handle_write_gate_inner(tool_name, tool_low, args, payload, project_root, strict_external, cli_target, cli_cmd, cli_content, conv_id)
    finally:
        _HARD_DENY_CTX.reset(ctx_tok)


def evaluate_pre_tool_use(payload: Dict[str, Any], project_root: Optional[Path] = None, *, strict_external: bool = False, conv_id: str = "") -> Dict[str, Any]:
    """Valuta un payload PreToolUse restituendo un dict normalizzato con chiave decision."""
    if not isinstance(payload, dict):
        return {"decision": "deny", "reason": "Invalid PreToolUse payload."}
    eff_root = _RuntimePath(project_root).resolve() if project_root is not None else _RuntimePath.cwd().resolve()
    res = _handle_write_gate(payload, eff_root, strict_external, "", "", "", conv_id=conv_id)
    return res if "decision" in res else {"decision": "allow"}
