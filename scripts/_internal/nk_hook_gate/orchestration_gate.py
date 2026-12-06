# -*- coding: utf-8 -*-
"""Gate pure-stdlib (-S) per strumenti di orchestrazione (define_subagent, invoke_subagent, run_workflow, swarm)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_hook_gate.core_env import is_leaf_subagent_payload
from _internal.nk_hook_gate.orch_tree_state import (
    is_verified_teamwork_parent,  # noqa: F401
    is_z2_or_z3_active,
    load_orch_tree_state,
    release_orch_tree_mode,
    update_orch_tree_state,
)
from _internal.nk_hook_gate.orchestration_helpers import (  # noqa: F401
    _CHILD_CID_KEYS,
    _DYN_NAME_RE,
    _FORBIDDEN_DYN_SUBSTRINGS,
    _FORBIDDEN_DYN_TOKENS,
    _PRIV_FLAG_NORM_KEYS,
    _SWARM_READONLY_ACTIONS,
    _TOOL_LIST_NORM_KEYS,
    _deny,
    _extract_swarm_add_delta,
    _extract_swarm_share_ws,
    _extract_target_type,
    _extract_teamwork_child_cid,
    _extract_tool_tokens,
    _gate_define_subagent,
    _has_forbidden_dyn_priv_flags,
    _has_forbidden_dyn_tools,
    _is_hub_repo,
    _is_mutating_swarm_add,
    _is_truthy_flag,
    _is_valid_teamwork_bind_pair,
    _norm_key,
    _resolve_eff_conv_id,
    _try_bind_teamwork_from_transcript,
    bind_teamwork_child_cid,
    extract_verified_parent_sender_cid,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _resolve_effective_hub_root,
    _resolve_target_path,
)

_WORKFLOW_EXTS = frozenset((".py", ".md"))
_WORKFLOW_PATH_KEYS = ("ScriptPath", "script_path", "scriptPath", "WorkflowPath", "workflow_path", "workflowPath")


def _check_leaf_nesting_gate(
    tool_low: str, args: Dict[str, Any], project_root: Path,
    payload: Optional[Dict[str, Any]], eff_cid: str,
) -> Optional[Dict[str, Any]]:
    if not is_leaf_subagent_payload(payload):
        return None
    if tool_low != "invoke_subagent" or _extract_target_type(args) in ("teamwork", "swarm"):
        return _deny("ORCH_LEAF_NESTING_DENIED", f"Leaf subagent cannot invoke orchestration tool '{tool_low}' ([RULE-01]).")
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") == "R4_TEAMWORK" and eff_cid:
        tw_cid = str(state.get("teamwork_cid") or "").strip()
        if tw_cid == eff_cid:
            return None
        if not tw_cid and _try_bind_teamwork_from_transcript(project_root, eff_cid, payload):
            return None
    return _deny("ORCH_LEAF_NESTING_DENIED", f"Leaf subagent cannot invoke orchestration tool '{tool_low}' ([RULE-01]).")


def _check_z2_z3_freeze(
    tool_low: str, args: Dict[str, Any], project_root: Path, eff_cid: str
) -> Optional[Dict[str, Any]]:
    if not eff_cid or not is_z2_or_z3_active(eff_cid, project_root):
        return None
    if tool_low == "swarm" and not _is_mutating_swarm_add(args):
        return None
    if tool_low in ("swarm", "invoke_subagent", "define_subagent", "run_workflow"):
        return _deny("ORCH_Z2_SPAWN_FREEZE", f"Orchestration spawn '{tool_low}' blocked while Z2/Z3 freeze is active.")
    return None


def _check_hub_share_workspace(
    ws_mode: Optional[str], project_root: Path, prefix: str, suffix: str = ""
) -> Optional[Dict[str, Any]]:
    """Blocca workspace='share'/'branch' sul repository sovrano NK_Hub."""
    if ws_mode in ("share", "branch") and _is_hub_repo(project_root):
        return _deny(
            "ORCH_WORKSPACE_SHARE_DENIED",
            f"{prefix}='{ws_mode}' is forbidden on NK_Hub; use workspace='inherit'{suffix}.",
        )
    return None


def _gate_teamwork_invoke(
    args: Dict[str, Any], project_root: Path, eff_cid: str
) -> Dict[str, Any]:
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") == "R3_SWARM":
        return _deny("ORCH_REGIME_CONFLICT", "Cannot invoke teamwork (R4_TEAMWORK) while R3_SWARM is active.")
    prompt_txt = str(args.get("Prompt") or args.get("prompt") or "")
    if "[skip-interview]" not in prompt_txt.lower():
        return _deny("TEAMWORK_SKIP_INTERVIEW_REQUIRED", "Teamwork invoke_subagent requires '[skip-interview]' in Prompt.")
    tw_cid = _extract_teamwork_child_cid(args, eff_cid=eff_cid)
    update_orch_tree_state(project_root, active_mode="R4_TEAMWORK", owner_cid=eff_cid, teamwork_cid=tw_cid)
    return {}


def _gate_invoke_subagent(
    args: Dict[str, Any], project_root: Path, eff_cid: str = ""
) -> Dict[str, Any]:
    ws_mode = str(args.get("Workspace") or args.get("workspace") or "inherit").strip().lower()
    if share_den := _check_hub_share_workspace(ws_mode, project_root, "Workspace", " with isolated staging lanes"):
        return share_den
    if _extract_target_type(args) != "teamwork":
        return {}
    return _gate_teamwork_invoke(args, project_root, eff_cid)


def _gate_swarm_kill(project_root: Path, args: Dict[str, Any], eff_cid: str = "") -> Dict[str, Any]:
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") != "R3_SWARM":
        return {}
    if _is_truthy_flag(args.get("all")):
        release_orch_tree_mode(project_root, expected_mode="R3_SWARM", owner_cid=eff_cid or None)
    else:
        update_orch_tree_state(project_root, swarm_delta=-1)
    return {}


def _gate_swarm_add(args: Dict[str, Any], project_root: Path, eff_cid: str) -> Dict[str, Any]:
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") == "R4_TEAMWORK":
        return _deny("ORCH_REGIME_CONFLICT", "Cannot start R3_SWARM while R4_TEAMWORK is active.")
    delta, fanout_err = _extract_swarm_add_delta(args)
    if fanout_err is not None:
        return fanout_err
    cur_workers = int(state.get("active_swarm_workers") or 0)
    if cur_workers + delta > 6:
        return _deny("SWARM_ACTIVE_CAP_EXCEEDED", f"Active swarm workers cap exceeded ({cur_workers} + {delta} > 6).")
    update_orch_tree_state(project_root, active_mode="R3_SWARM", owner_cid=eff_cid, swarm_delta=delta)
    return {}


def _gate_swarm_action(args: Dict[str, Any], project_root: Path, eff_cid: str) -> Dict[str, Any]:
    action = str(args.get("action") or args.get("Action") or "").strip().lower()
    if action == "kill":
        return _gate_swarm_kill(project_root, args, eff_cid=eff_cid)
    return _gate_swarm_add(args, project_root, eff_cid) if _is_mutating_swarm_add(args) else {}


def _gate_swarm(args: Dict[str, Any], project_root: Path, eff_cid: str = "") -> Dict[str, Any]:
    if share_den := _check_hub_share_workspace(_extract_swarm_share_ws(args), project_root, "Swarm workspace"):
        return share_den
    return _gate_swarm_action(args, project_root, eff_cid)


def _extract_workflow_script_path(args: Dict[str, Any]) -> str:
    for k in _WORKFLOW_PATH_KEYS:
        if val := args.get(k):
            return str(val).strip()
    return ""


def _gate_run_workflow(args: Dict[str, Any], project_root: Path) -> Dict[str, Any]:
    if str(args.get("Script") or args.get("script") or "").strip():
        return _deny("WORKFLOW_INLINE_SCRIPT_DENIED", "Inline run_workflow Script is forbidden; use ScriptPath inside .agents/workflows/.")
    raw_sp = _extract_workflow_script_path(args)
    norm_sp = raw_sp.replace("\\", "/")
    if not raw_sp or "\x00" in raw_sp or ".." in norm_sp.split("/") or _has_ntfs_ads_stream(raw_sp):
        return _deny("WORKFLOW_PATH_DENIED", "run_workflow ScriptPath is missing or contains forbidden path traversal/ADS.")
    if _has_ancestor_reparse_escape(raw_sp, project_root):
        return _deny("WORKFLOW_PATH_DENIED", "run_workflow ScriptPath resolves through a forbidden reparse point/symlink.")
    cand = _canonical_path(_resolve_target_path(raw_sp, project_root))
    wf_dir = _canonical_path(_resolve_effective_hub_root(project_root) / ".agents" / "workflows")
    if cand.suffix.lower() not in _WORKFLOW_EXTS or wf_dir not in cand.parents:
        return _deny("WORKFLOW_PATH_DENIED", f"run_workflow ScriptPath must be a .py or .md file inside .agents/workflows/: {raw_sp!r}")
    return {}


def extract_manage_task_send_input_cmd(tool_low: str, args: Dict[str, Any], cli_cmd: str) -> str:
    """Estrae Input/input come comando shell per send_command_input e manage_task(send_input)."""
    if cli_cmd:
        return cli_cmd
    if tool_low == "send_command_input":
        return str(args.get("Input") or args.get("input") or "")
    if tool_low == "manage_task" and str(args.get("Action") or args.get("action") or "").strip().lower() == "send_input":
        return str(args.get("Input") or args.get("input") or "")
    return ""


def check_orchestration_tool_gate(
    tool_name: str,
    tool_low: str,
    args: Dict[str, Any],
    project_root: Path,
    payload: Optional[Dict[str, Any]] = None,
    conv_id: str = "",
) -> Dict[str, Any]:
    """Applica il gate PreToolUse su define_subagent, invoke_subagent, run_workflow e swarm."""
    _ = tool_name
    eff_cid = _resolve_eff_conv_id(conv_id, payload)
    if leaf_den := _check_leaf_nesting_gate(tool_low, args, project_root, payload, eff_cid):
        return leaf_den
    if freeze_den := _check_z2_z3_freeze(tool_low, args, project_root, eff_cid):
        return freeze_den
    if tool_low == "define_subagent":
        return _gate_define_subagent(args)
    if tool_low == "invoke_subagent":
        return _gate_invoke_subagent(args, project_root, eff_cid=eff_cid)
    if tool_low == "swarm":
        return _gate_swarm(args, project_root, eff_cid=eff_cid)
    if tool_low == "run_workflow":
        return _gate_run_workflow(args, project_root)
    return {}
