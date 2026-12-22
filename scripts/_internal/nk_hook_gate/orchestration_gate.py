# -*- coding: utf-8 -*-
"""Gate pure-stdlib (-S) per orchestrazione (define_subagent, invoke_subagent, run_workflow, swarm) e MCP."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.transcript_guards import extract_verified_parent_sender_cid
from _internal.nk_hook_gate import _is_safe_conv_id, is_leaf_subagent_payload
from _internal.nk_hook_gate.browser_loopback_state import (  # noqa: F401
    check_browser_mcp_gate,
    check_browser_tool_gate,
)
from _internal.nk_hook_gate.constants import _WORKSPACE_ROOT
from _internal.nk_hook_gate.json_io import _extract_args_dict, _has_unsafe_readonly_args  # noqa: F401
from _internal.nk_hook_gate.lane_write_guard import check_lane_plan_write_authorization, check_lane_write_authorization
from _internal.nk_hook_gate.orch_tree_state import (  # noqa: F401
    _CRIT01_FORBIDDEN_MCP_TOOLS,
    _KNOWN_MCP_EAGER_PREFIXES,
    _MCP_DENIED_CHROME_TOOLS,
    _MCP_MUTATING_BROWSER_TOOLS,
    _MCP_PROTECTED_SEGS,
    _RESOURCE_ALLOWED_SERVER_KEYS,
    _RESOURCE_MCP_TOOLS,
    _SOVEREIGN_MCP_SERVERS,
    _SOVEREIGN_MCP_TOOLS,
    _check_sovereign_lane_and_conv,
    _extract_mcp_candidate_paths,
    _extract_mcp_server_and_tool,
    _extract_raw_mcp_args,
    _is_mcp_gov_or_tensor_target,
    _is_mcp_path_key,
    _is_mutating_mcp_tool,
    _is_readonly_fb_or_browser_mcp,
    _is_readonly_mcp_allowed,
    _looks_like_mcp_repo_or_fs_path,
    _parse_raw_mcp_str_args,
    _resolve_eager_mcp_names,
    decrement_swarm_worker,
    get_active_execution_lane,
    get_fastguard_zone,
    get_hooks_temp_dir_common,
    is_verified_teamwork_parent,
    is_z2_or_z3_active,
    load_orch_tree_state,
    release_orch_tree_mode,
    try_acquire_orch_mode,
    try_bind_teamwork_child,
    update_orch_tree_state,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_protected_local_appdata,
    _deny_cabina_control_plane_ro,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_cabina_workspace_root,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.turbo_policy_guard import (
    is_nk_hooks_write_target,
    is_out_of_workspace_write_denied,
    is_sensitive_read_target,
)

_DYN_NAME_RE = re.compile(r"^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{1,39}$")
_FORBIDDEN_DYN_TOKENS = frozenset((
    "call_mcp_tool", "list_resources", "read_resource",
    "define_subagent", "invoke_subagent", "run_workflow", "swarm",
    "search_web", "generate_image", "image-generator", "schedule",
))
_FORBIDDEN_DYN_SUBSTRINGS = ("mcp", "subagent", "swarm", "workflow")
_PRIV_FLAG_NORM_KEYS = frozenset(("enablemcptools", "enablesubagenttools"))
_TOOL_LIST_NORM_KEYS = frozenset(("tools", "allowedtools"))
_SWARM_READONLY_ACTIONS = frozenset(("status", "kill", "models"))
_CHILD_CID_KEYS = ("teamwork_cid", "teamworkCid", "child_cid", "childCid", "subagent_id", "subagentId")
_WORKFLOW_EXTS = frozenset((".py", ".md"))
_WORKFLOW_PATH_KEYS = ("ScriptPath", "script_path", "scriptPath", "WorkflowPath", "workflow_path", "workflowPath")


def _deny(reason_code: str, reason: str) -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": reason_code, "reason": reason}


def _norm_key(key: Any) -> str:
    return str(key or "").replace("_", "").replace("-", "").strip().lower()


def _is_hub_repo(project_root: Path) -> bool:
    """True per repository sovrano NK_Hub; False per progetti applicativi esterni."""
    parts_low = [p.lower() for p in _canonical_path(project_root).parts]
    if "nk_external_projects" in parts_low:
        return False
    return not ("nk proget" in parts_low and "locale" in parts_low)


def _is_truthy_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return isinstance(val, str) and val.strip().lower() in ("true", "1", "yes", "on")


def _extract_tool_tokens(raw_tools: Any) -> List[str]:
    if isinstance(raw_tools, (list, tuple, set)):
        return [str(t).strip().lower() for t in raw_tools if str(t).strip()]
    if isinstance(raw_tools, str) and raw_tools.strip():
        return [t.strip().lower() for t in re.split(r"[\s,;]+", raw_tools) if t.strip()]
    return []


def _has_forbidden_dyn_tools(args: Dict[str, Any]) -> bool:
    """Rileva tool MCP o di orchestrazione vietati nei campi tools/allowed_tools di define_subagent."""
    for k, raw_val in args.items():
        if _norm_key(k) not in _TOOL_LIST_NORM_KEYS:
            continue
        for tok in _extract_tool_tokens(raw_val):
            if tok in _FORBIDDEN_DYN_TOKENS or any(sub in tok for sub in _FORBIDDEN_DYN_SUBSTRINGS):
                return True
    return False


def _has_forbidden_dyn_priv_flags(args: Dict[str, Any]) -> bool:
    return any(_norm_key(k) in _PRIV_FLAG_NORM_KEYS and _is_truthy_flag(v) for k, v in args.items())


def _gate_define_subagent(args: Dict[str, Any]) -> Dict[str, Any]:
    name = str(args.get("Name") or args.get("name") or "").strip()
    if not _DYN_NAME_RE.fullmatch(name):
        return _deny("DYN_SUBAGENT_NAME_DENIED", f"Dynamic subagent Name {name!r} must match ^NK-Dyn-<Role>$.")
    if _has_forbidden_dyn_priv_flags(args) or _has_forbidden_dyn_tools(args):
        return _deny("DYN_SUBAGENT_PRIVILEGE_DENIED", "Dynamic NK-Dyn-* subagents cannot enable MCP, subagent tools, swarm, schedule, generate_image, or web search.")
    return {}


def _resolve_eff_conv_id(conv_id: str, payload: Optional[Dict[str, Any]]) -> str:
    if conv_id and str(conv_id).strip():
        return str(conv_id).strip()
    if isinstance(payload, dict):
        for k in ("conversationId", "conversation_id", "conv_id"):
            val = payload.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _extract_target_type(args: Dict[str, Any]) -> str:
    return str(args.get("TypeName") or args.get("type_name") or args.get("typename") or "").strip().lower()


def _extract_teamwork_child_cid(args: Dict[str, Any], eff_cid: str = "") -> str:
    for k in _CHILD_CID_KEYS:
        val = args.get(k)
        if isinstance(val, str):
            clean = val.strip()
            if _is_safe_conv_id(clean) and not clean.lower().startswith("default_") and clean != eff_cid:
                return clean
    return ""


def _is_valid_teamwork_bind_pair(clean_child: str, clean_parent: str) -> bool:
    for cid in (clean_child, clean_parent):
        if not _is_safe_conv_id(cid) or cid.lower().startswith("default_"):
            return False
    return clean_child != clean_parent


def bind_teamwork_child_cid(project_root: Path, child_cid: str, parent_sender_cid: str = "") -> bool:
    """Associa atomicamente child_cid al pod R4_TEAMWORK attivo previa verifica owner senza wildcard."""
    clean_child, clean_parent = str(child_cid or "").strip(), str(parent_sender_cid or "").strip()
    return _is_valid_teamwork_bind_pair(clean_child, clean_parent) and try_bind_teamwork_child(project_root, clean_child, clean_parent)


def _try_bind_teamwork_from_transcript(project_root: Path, eff_cid: str, payload: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(payload, dict):
        return False
    raw_tp = payload.get("transcriptPath") or payload.get("transcript_path")
    if not isinstance(raw_tp, str) or not raw_tp.strip():
        return False
    sender_cid = extract_verified_parent_sender_cid(raw_tp.strip())
    return bool(sender_cid) and bind_teamwork_child_cid(project_root, eff_cid, sender_cid or "")


def _is_mutating_swarm_add(args: Dict[str, Any]) -> bool:
    action = str(args.get("action") or args.get("Action") or "").strip().lower()
    if action == "add":
        return True
    if action in _SWARM_READONLY_ACTIONS:
        return False
    return not action and (args.get("tasks") is not None or args.get("Tasks") is not None)


def _extract_swarm_share_ws(args: Dict[str, Any]) -> Optional[str]:
    top_ws = str(args.get("Workspace") or args.get("workspace") or "inherit").strip().lower()
    if top_ws in ("share", "branch"):
        return top_ws
    raw_tasks = args.get("tasks") if args.get("tasks") is not None else args.get("Tasks")
    if isinstance(raw_tasks, list):
        for item in raw_tasks:
            if isinstance(item, dict):
                t_ws = str(item.get("Workspace") or item.get("workspace") or "inherit").strip().lower()
                if t_ws in ("share", "branch"):
                    return t_ws
    return None


def _extract_swarm_add_delta(args: Dict[str, Any]) -> Tuple[int, Optional[Dict[str, Any]]]:
    raw_n = args.get("n") if args.get("n") is not None else args.get("N")
    raw_tasks = args.get("tasks") if args.get("tasks") is not None else args.get("Tasks")
    n_val = 0
    if raw_n is not None:
        if isinstance(raw_n, bool) or not isinstance(raw_n, int):
            return 0, _deny("SWARM_FANOUT_EXCEEDED", f"Swarm fanout n={raw_n!r} must be an integer <= 4.")
        if raw_n > 4:
            return 0, _deny("SWARM_FANOUT_EXCEEDED", f"Swarm fanout n={raw_n} exceeds max 4.")
        n_val = max(0, raw_n)
    tasks_len = len(raw_tasks) if isinstance(raw_tasks, list) else 0
    if tasks_len > 4:
        return 0, _deny("SWARM_FANOUT_EXCEEDED", f"Swarm tasks length={tasks_len} exceeds max 4.")
    return max(n_val, tasks_len, 1), None


def _check_leaf_nesting_gate(tool_low: str, args: Dict[str, Any], project_root: Path, payload: Optional[Dict[str, Any]], eff_cid: str) -> Optional[Dict[str, Any]]:
    if not is_leaf_subagent_payload(payload):
        return None
    if tool_low != "invoke_subagent" or _extract_target_type(args) in ("teamwork", "swarm"):
        return _deny("ORCH_LEAF_NESTING_DENIED", f"Leaf subagent cannot invoke orchestration tool '{tool_low}' ([RULE-01]).")
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") == "R4_TEAMWORK" and eff_cid:
        tw_cid = str(state.get("teamwork_cid") or "").strip()
        if tw_cid == eff_cid or (not tw_cid and _try_bind_teamwork_from_transcript(project_root, eff_cid, payload)):
            return None
    return _deny("ORCH_LEAF_NESTING_DENIED", f"Leaf subagent cannot invoke orchestration tool '{tool_low}' ([RULE-01]).")


def _resolve_active_spawn_zone(tool_low: str, args: Dict[str, Any], project_root: Path, eff_cid: str) -> Optional[str]:
    if not eff_cid or tool_low not in ("swarm", "invoke_subagent", "define_subagent", "run_workflow"):
        return None
    if tool_low == "swarm" and not _is_mutating_swarm_add(args):
        return None
    zone = get_fastguard_zone(eff_cid, project_root)
    return None if zone == "Z0" else zone


def _check_z2_swarm_throttle(args: Dict[str, Any], project_root: Path) -> Optional[Dict[str, Any]]:
    delta, fanout_err = _extract_swarm_add_delta(args)
    if fanout_err is not None:
        return fanout_err
    active = int(load_orch_tree_state(project_root).get("active_swarm_workers") or 0)
    if delta > 1 or active >= 1:
        return _deny("ORCH_Z2_SPAWN_FREEZE", f"Swarm fan-out blocked while Z2 throttle is active (active={active}, delta={delta}, max=1).")
    return None


def _check_z2_z3_freeze(tool_low: str, args: Dict[str, Any], project_root: Path, eff_cid: str) -> Optional[Dict[str, Any]]:
    zone = _resolve_active_spawn_zone(tool_low, args, project_root, eff_cid)
    if zone is None:
        return None
    if zone == "Z3":
        return _deny("ORCH_Z2_SPAWN_FREEZE", f"Orchestration spawn '{tool_low}' blocked while Z3 freeze is active.")
    return _check_z2_swarm_throttle(args, project_root) if tool_low == "swarm" else None


def _check_hub_share_workspace(ws_mode: Optional[str], project_root: Path, prefix: str, suffix: str = "") -> Optional[Dict[str, Any]]:
    """Blocca workspace='share'/'branch' sul repository sovrano NK_Hub."""
    if ws_mode in ("share", "branch") and _is_hub_repo(project_root):
        return _deny("ORCH_WORKSPACE_SHARE_DENIED", f"{prefix}='{ws_mode}' is forbidden on NK_Hub; use workspace='inherit'{suffix}.")
    return None


def _targets_locale_workspace(project_root: Path, prompt_txt: str) -> bool:
    parts_low = [p.lower() for p in project_root.resolve().parts]
    for i in range(len(parts_low) - 1):
        if parts_low[i] == "nk proget" and parts_low[i + 1] == "locale":
            return True
    norm_p = prompt_txt.replace("\\", "/").lower()
    return "nk proget/locale/" in norm_p


def _gate_teamwork_invoke(args: Dict[str, Any], project_root: Path, eff_cid: str) -> Dict[str, Any]:
    prompt_txt = str(args.get("Prompt") or args.get("prompt") or "")
    if _is_hub_repo(project_root) and not _targets_locale_workspace(project_root, prompt_txt):
        return _deny("TEAMWORK_HUB_FORBIDDEN", "Teamwork is restricted to NK Proget/Locale/*; use /swarm on NK_Hub.")
    tw_cid = _extract_teamwork_child_cid(args, eff_cid=eff_cid)
    ok, err_code, _ = try_acquire_orch_mode(project_root, target_mode="R4_TEAMWORK", owner_cid=eff_cid, teamwork_cid=tw_cid)
    return {} if ok else _deny(err_code, "Cannot invoke teamwork (R4_TEAMWORK) while R3_SWARM is active.")


def _gate_invoke_subagent(args: Dict[str, Any], project_root: Path, eff_cid: str = "") -> Dict[str, Any]:
    target_t = _extract_target_type(args)
    ws_mode = str(args.get("Workspace") or args.get("workspace") or "inherit").strip().lower()
    prompt_txt = str(args.get("Prompt") or args.get("prompt") or "")
    if target_t == "teamwork":
        if ws_mode == "branch" and _targets_locale_workspace(project_root, prompt_txt):
            return _gate_teamwork_invoke(args, project_root, eff_cid)
        if share_den := _check_hub_share_workspace(ws_mode, project_root, "Workspace", " with isolated staging lanes"):
            return share_den
        return _gate_teamwork_invoke(args, project_root, eff_cid)
    if share_den := _check_hub_share_workspace(ws_mode, project_root, "Workspace", " with isolated staging lanes"):
        return share_den
    return {}


def _gate_swarm_kill(project_root: Path, args: Dict[str, Any], eff_cid: str = "") -> Dict[str, Any]:
    if _is_truthy_flag(args.get("all")):
        release_orch_tree_mode(project_root, expected_mode="R3_SWARM", owner_cid=eff_cid or None)
    else:
        decrement_swarm_worker(project_root, owner_cid=eff_cid)
    return {}


def _format_swarm_add_deny(err_code: str, cur: Dict[str, Any], delta: int) -> Dict[str, Any]:
    if err_code == "ORCH_REGIME_CONFLICT":
        return _deny(err_code, "Cannot start R3_SWARM while R4_TEAMWORK is active.")
    cur_workers = int(cur.get("active_swarm_workers") or 0)
    return _deny(err_code, f"Active swarm workers cap exceeded ({cur_workers} + {delta} > 6).")


def _gate_swarm_add(args: Dict[str, Any], project_root: Path, eff_cid: str) -> Dict[str, Any]:
    delta, fanout_err = _extract_swarm_add_delta(args)
    if fanout_err is not None:
        return fanout_err
    ok, err_code, cur = try_acquire_orch_mode(project_root, target_mode="R3_SWARM", owner_cid=eff_cid, swarm_delta=delta, max_swarm_workers=6)
    return {} if ok else _format_swarm_add_deny(err_code, cur, delta)


def _gate_swarm_action(args: Dict[str, Any], project_root: Path, eff_cid: str) -> Dict[str, Any]:
    if str(args.get("action") or args.get("Action") or "").strip().lower() == "kill":
        return _gate_swarm_kill(project_root, args, eff_cid=eff_cid)
    return _gate_swarm_add(args, project_root, eff_cid) if _is_mutating_swarm_add(args) else {}


def _gate_swarm(args: Dict[str, Any], project_root: Path, eff_cid: str = "") -> Dict[str, Any]:
    if share_den := _check_hub_share_workspace(_extract_swarm_share_ws(args), project_root, "Swarm workspace"):
        return share_den
    return _gate_swarm_action(args, project_root, eff_cid)


def _posttooluse_is_error(payload: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("is_error") is True or payload.get("isError") is True or payload.get("error"):
        return True
    tr = payload.get("tool_response") or payload.get("toolResponse") or payload.get("tool_result") or payload.get("toolResult")
    return isinstance(tr, dict) and bool(tr.get("is_error") is True or tr.get("isError") is True or tr.get("error"))


def _posttooluse_zero_workers(payload: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(payload, dict):
        return False
    for blk in (payload, payload.get("tool_response"), payload.get("toolResponse"), payload.get("tool_result"), payload.get("toolResult")):
        if isinstance(blk, dict) and "active_workers" in blk and blk.get("active_workers") == 0:
            return True
    return False


def handle_post_tool_use_orchestration(
    tool_low: str, tool_args: Dict[str, Any], project_root: Path, eff_cid: str = "", payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Rilascia R4_TEAMWORK o riconcilia active_swarm_workers immediatamente su PostToolUse."""
    if tool_low == "invoke_subagent" and _extract_target_type(tool_args) == "teamwork":
        release_orch_tree_mode(project_root, expected_mode="R4_TEAMWORK", owner_cid=eff_cid or None)
        return {}
    if tool_low != "swarm":
        return {}
    action = str(tool_args.get("action") or tool_args.get("Action") or "").strip().lower()
    if action == "kill":
        return _gate_swarm_kill(project_root, tool_args, eff_cid=eff_cid)
    if action == "add" and _posttooluse_is_error(payload):
        delta, _err = _extract_swarm_add_delta(tool_args)
        if delta > 0:
            update_orch_tree_state(project_root, swarm_delta=-delta)
    elif action == "status" and _posttooluse_zero_workers(payload):
        release_orch_tree_mode(project_root, expected_mode="R3_SWARM", owner_cid=eff_cid or None)
    return {}


def _extract_workflow_script_path(args: Dict[str, Any]) -> str:
    for k in _WORKFLOW_PATH_KEYS:
        if val := args.get(k):
            return str(val).strip()
    return ""


def _workflow_precheck_deny(args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if str(args.get("Script") or args.get("script") or "").strip():
        return _deny("WORKFLOW_INLINE_SCRIPT_DENIED", "Inline run_workflow Script is forbidden; use ScriptPath inside .agents/workflows/.")
    wf_args = args.get("Args") or args.get("args")
    if isinstance(wf_args, dict) and any(k in wf_args for k in ("zipapp_path", "expected_sha256")):
        return _deny("WORKFLOW_TCB_OVERRIDE_DENIED", "Runtime override of zipapp_path/expected_sha256 in run_workflow Args is forbidden.")
    return None


def _gate_run_workflow(args: Dict[str, Any], project_root: Path) -> Dict[str, Any]:
    if pre_den := _workflow_precheck_deny(args):
        return pre_den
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
    if tool_low == "send_command_input" or (tool_low == "manage_task" and str(args.get("Action") or args.get("action") or "").strip().lower() == "send_input"):
        return str(args.get("Input") or args.get("input") or "")
    return ""


def _classify_lane_gated_orch_tool(tool_low: str, args: Dict[str, Any]) -> Tuple[bool, bool]:
    if tool_low == "swarm" and _is_mutating_swarm_add(args):
        return True, True
    if tool_low == "invoke_subagent" and _extract_target_type(args) == "teamwork":
        return True, False
    return (tool_low == "run_workflow"), False


def _check_execution_lane_gate(tool_low: str, args: Dict[str, Any], project_root: Path, eff_cid: str) -> Optional[Dict[str, Any]]:
    if not eff_cid:
        return None
    should_gate, is_mut_swarm = _classify_lane_gated_orch_tool(tool_low, args)
    if not should_gate:
        return None
    try:
        hooks_dir = get_hooks_temp_dir_common(create=False)
    except (OSError, ValueError):
        return None
    lane = get_active_execution_lane(hooks_dir, eff_cid, repo_root=project_root)
    if lane == "DIRECT_RO":
        return _deny("ORCH_DIRECT_RO_MUTATION_DENIED", f"Mutating orchestration '{tool_low}' denied while execution_lane is DIRECT_RO.")
    if lane == "FAST_LOCAL" and is_mut_swarm:
        delta, fanout_err = _extract_swarm_add_delta(args)
        if fanout_err is not None:
            return fanout_err
        active = int(load_orch_tree_state(project_root).get("active_swarm_workers") or 0)
        if delta > 1 or active + delta > 1:
            return _deny("ORCH_FAST_LOCAL_FANOUT_DENIED", f"Swarm fan-out > 1 denied while execution_lane is FAST_LOCAL (active={active}, delta={delta}).")
    return None


def check_orchestration_tool_gate(
    tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, payload: Optional[Dict[str, Any]] = None, conv_id: str = "",
) -> Dict[str, Any]:
    """Applica il gate PreToolUse su define_subagent, invoke_subagent, run_workflow e swarm."""
    _ = tool_name
    eff_cid = _resolve_eff_conv_id(conv_id, payload)
    from _internal.nk_hook_gate.night_policy import check_night_pretooluse_hard_deny

    if night_den := check_night_pretooluse_hard_deny(tool_low, "", project_root, eff_cid):
        return night_den
    if leaf_den := _check_leaf_nesting_gate(tool_low, args, project_root, payload, eff_cid):
        return leaf_den
    if freeze_den := _check_z2_z3_freeze(tool_low, args, project_root, eff_cid):
        return freeze_den
    if lane_den := _check_execution_lane_gate(tool_low, args, project_root, eff_cid):
        return lane_den
    if tool_low == "define_subagent":
        return _gate_define_subagent(args)
    if tool_low == "invoke_subagent":
        return _gate_invoke_subagent(args, project_root, eff_cid=eff_cid)
    if tool_low == "swarm":
        return _gate_swarm(args, project_root, eff_cid=eff_cid)
    return _gate_run_workflow(args, project_root) if tool_low == "run_workflow" else {}


def _check_mcp_staging_or_plan(cand_path: Path, project_root: Path, conv_id: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Gestisce valid staging e whitelist outside staging verificando l'ownership lane."""
    if _is_valid_staging_path(cand_path, project_root):
        return True, check_lane_write_authorization(cand_path, project_root, conv_id) or None
    cand_parts_low = [p.lower().rstrip(". ") for p in cand_path.parts]
    cand_name_low = cand_path.name.lower().split(":", 1)[0].rstrip(". ")
    if _is_mcp_gov_or_tensor_target(cand_name_low, cand_parts_low):
        return True, {"decision": "deny", "reason": f"Blocked call_mcp_tool targeting protected governance artifact outside .staging/: {cand_path.name}"}
    if _is_whitelisted_outside_staging(cand_path, project_root):
        return True, check_lane_plan_write_authorization(cand_path, project_root, conv_id) or None
    return False, None


def _check_mcp_lex_escapes(cand_str: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Verifica ADS, path traversal '..', EX-06 ed escape symlink/reparse prima di risolvere il path MCP."""
    if _has_ntfs_ads_stream(cand_str):
        return {"decision": "deny", "reason": "Blocked call_mcp_tool with NTFS Alternate Data Stream path target."}
    if ".." in cand_str.replace("\\", "/").split("/"):
        return {"decision": "deny", "reason": "Blocked call_mcp_tool with parent directory traversal ('..') path target."}
    if _cmd_mentions_protected_local_appdata(cand_str):
        return _deny_local_appdata_nk()
    if _has_ancestor_reparse_escape(cand_str, project_root):
        return {"decision": "deny", "reason": "Blocked call_mcp_tool with symlink/reparse point escape path target."}
    return None


def _check_mcp_post_staging(cand_path: Path, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    if ext_den := is_out_of_workspace_write_denied(cand_path, project_root, conv_id, strict_external):
        return ext_den
    cand_parts_low = [p.lower().rstrip(". ") for p in cand_path.parts]
    if _is_nk_proget_locale_target(cand_path) or any(p in _MCP_PROTECTED_SEGS for p in cand_parts_low):
        return {"decision": "deny", "reason": "Blocked call_mcp_tool targeting protected code/governance/tests directory outside .staging/."}
    if any(cand_path == br or br in cand_path.parents for br in (eff_root, proj_canon, ws_hub)):
        return {"decision": "deny", "reason": "Blocked call_mcp_tool targeting NK_Hub path outside .staging/."}
    return None


def _check_mcp_resolved_target(cand_path: Path, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool = False, *, raw_target: str = "") -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand_path):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand_path):
        return _deny_local_appdata_nk()
    if is_nk_hooks_write_target(cand_path):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Blocked call_mcp_tool targeting nk_hooks state directory."}
    if (cab_den := _deny_cabina_control_plane_ro(cand_path, project_root, raw_target=raw_target)) is not None:
        return cab_den
    handled, lane_res = _check_mcp_staging_or_plan(cand_path, project_root, conv_id)
    return lane_res if handled else _check_mcp_post_staging(cand_path, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external)


def _check_mcp_candidate_path(cand_str: str, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str = "", strict_external: bool = False) -> Optional[Dict[str, Any]]:
    """Valida un singolo percorso estratto da argomenti MCP contro ADS, EX-06, Online, nk_hooks, Cabina RO e .staging/."""
    if (esc_denial := _check_mcp_lex_escapes(cand_str, project_root)) is not None:
        return esc_denial
    if is_sensitive_read_target(cand_str, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Blocked call_mcp_tool sensitive EX-06/holdout/.gemini path target."}
    return _check_mcp_resolved_target(_resolve_target_path(cand_str, project_root), project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external=strict_external, raw_target=cand_str)


def _check_sovereign_staging_subpath(cand_path: Path, tool_low: str, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    if _is_valid_staging_path(cand_path, project_root):
        return check_lane_write_authorization(cand_path, project_root, conv_id) or None
    if tool_low != "nk_staging_and_scribe" or cand_path in (eff_root, proj_canon, ws_hub):
        return None
    handled, lane_res = _check_mcp_staging_or_plan(cand_path, project_root, conv_id)
    if handled:
        return lane_res
    cand_parts_low = [p.lower().rstrip(". ") for p in cand_path.parts]
    if _is_nk_proget_locale_target(cand_path) or any(p in _MCP_PROTECTED_SEGS for p in cand_parts_low) or any(br in cand_path.parents for br in (eff_root, proj_canon, ws_hub)):
        return {"decision": "deny", "reason": "Blocked nk_staging_and_scribe target outside .staging/."}
    return None


def _check_sovereign_mcp_path(cand_str: str, tool_low: str, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool = False) -> Optional[Dict[str, Any]]:
    """Valida i path passati a nk-sovereign-mcp contro EX-06, Online, holdout, .gemini e staging/lane."""
    if (esc_denial := _check_mcp_lex_escapes(cand_str, project_root)) is not None:
        return esc_denial
    if is_sensitive_read_target(cand_str, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Blocked nk-sovereign-mcp sensitive EX-06/holdout/.gemini path argument."}
    cand_path = _resolve_target_path(cand_str, project_root)
    if _is_nk_proget_online_target(cand_path):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand_path):
        return _deny_local_appdata_nk()
    if ext_den := is_out_of_workspace_write_denied(cand_path, project_root, conv_id, strict_external):
        return ext_den
    return _check_sovereign_staging_subpath(cand_path, tool_low, project_root, eff_root, proj_canon, ws_hub, conv_id)


def _check_leaf_subagent_mcp_crit01(tool_name: str, payload: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Blocca [CRIT-01] call_mcp_tool, list_resources, read_resource e mcp_* per chiamanti sub-agenti foglia."""
    t_low = str(tool_name or "").strip().lower()
    if (t_low in _CRIT01_FORBIDDEN_MCP_TOOLS or t_low.startswith("mcp_")) and is_leaf_subagent_payload(payload):
        return {"decision": "deny", "reason_code": "CRIT01_LEAF_MCP_FORBIDDEN", "reason": f"Blocked [CRIT-01] MCP tool '{tool_name}' for leaf subagent caller (enable_mcp_tools: false)."}
    return None


def _classify_sovereign_mcp_call(mcp_tool: str, raw_mcp_args: Any, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool = False) -> Dict[str, Any]:
    tool_low = mcp_tool.lower()
    if tool_low not in _SOVEREIGN_MCP_TOOLS:
        return {"decision": "deny", "reason_code": "MCP_SOVEREIGN_UNKNOWN_TOOL", "reason": f"Blocked unrecognized nk-sovereign-mcp tool: {mcp_tool}"}
    if _is_cabina_workspace_root(project_root) and tool_low != "nk_preflight_status":
        return _deny("CABINA_CONTROL_PLANE_RO", f"Blocked sovereign MCP tool '{mcp_tool}' from Cabina Control Plane workspace.")
    for cand_str in _extract_mcp_candidate_paths(raw_mcp_args):
        if (den := _check_sovereign_mcp_path(cand_str, tool_low, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external=strict_external)) is not None:
            return den
    args_dict = raw_mcp_args if isinstance(raw_mcp_args, dict) else {}
    from _internal.nk_hook_gate.night_policy import check_night_pretooluse_hard_deny

    if night_den := check_night_pretooluse_hard_deny(tool_low, "", project_root, conv_id, mcp_tool=tool_low, mcp_args=args_dict):
        return night_den
    if (lane_den := _check_sovereign_lane_and_conv(args_dict, tool_low, eff_root, conv_id)) is not None:
        return lane_den
    if tool_low == "nk_promote_and_refreeze":
        from _internal.nk_hook_gate.write_gate import _check_tensor_session_promote_gate
        return _check_tensor_session_promote_gate("", "", project_root, conv_id=conv_id, mcp_tool=tool_low, mcp_args=args_dict)
    return {}


def _classify_resource_mcp_call(fallback_tool_name: str, args: Dict[str, Any], project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool) -> Dict[str, Any]:
    filtered_args = {k: v for k, v in args.items() if k not in _RESOURCE_ALLOWED_SERVER_KEYS} if isinstance(args, dict) else {}
    if _has_unsafe_readonly_args(filtered_args):
        return {"decision": "deny", "reason": f"Blocked unsafe arguments on MCP resource tool: {fallback_tool_name}"}
    for cand_str in _extract_mcp_candidate_paths(_extract_raw_mcp_args(args, fallback_tool_name)):
        if (path_denial := _check_mcp_candidate_path(cand_str, project_root, eff_root, proj_canon, ws_hub, conv_id=conv_id, strict_external=strict_external)) is not None:
            return path_denial
    return {}


def _classify_no_toolname_mcp_call(fallback_tool_name: str, args: Dict[str, Any], project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool) -> Dict[str, Any]:
    if fallback_tool_name.strip().lower() in _RESOURCE_MCP_TOOLS:
        return _classify_resource_mcp_call(fallback_tool_name, args, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external)
    return {"decision": "deny", "reason": "Blocked call_mcp_tool without explicit ToolName (fail-closed)."}


def _check_browser_fallback_or_mutating(srv_low: str, tool_low: str, mcp_tool: str) -> Dict[str, Any]:
    if srv_low in ("chrome-devtools-mcp", "puppeteer"):
        return _deny("BROWSER_LOOPBACK_SESSION_REQUIRED", f"Blocked unrecognized browser MCP tool '{mcp_tool}' (fail-closed).")
    if _is_mutating_mcp_tool(tool_low):
        return {"decision": "deny", "reason": f"Blocked mutating/shell MCP tool: {mcp_tool}"}
    return {}


def _classify_mcp_tool_call(args: Dict[str, Any], project_root: Path, fallback_tool_name: str = "", conv_id: str = "", strict_external: bool = False, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Applica il gate di sicurezza ai tool MCP bloccando CRIT-01 foglia, mutazioni, EX-06, shell e path protetti."""
    if (crit01_den := _check_leaf_subagent_mcp_crit01(fallback_tool_name or "call_mcp_tool", payload)) is not None:
        return crit01_den
    mcp_server, mcp_tool = _extract_mcp_server_and_tool(args, fallback_tool_name)
    eff_root, proj_canon, ws_hub = _resolve_effective_hub_root(project_root), _canonical_path(project_root), _resolve_effective_hub_root(_WORKSPACE_ROOT)
    if not mcp_tool:
        return _classify_no_toolname_mcp_call(fallback_tool_name, args, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external)
    raw_mcp_args = _extract_raw_mcp_args(args, fallback_tool_name)
    srv_low, tool_low = mcp_server.lower(), mcp_tool.lower()
    if srv_low in _SOVEREIGN_MCP_SERVERS:
        return _classify_sovereign_mcp_call(mcp_tool, raw_mcp_args, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external=strict_external)
    for cand_str in _extract_mcp_candidate_paths(raw_mcp_args):
        if (path_denial := _check_mcp_candidate_path(cand_str, project_root, eff_root, proj_canon, ws_hub, conv_id=conv_id, strict_external=strict_external)) is not None:
            return path_denial
    if (browser_res := check_browser_mcp_gate(srv_low, tool_low, raw_mcp_args, project_root, _resolve_eff_conv_id(conv_id, payload), payload=payload)) is not None:
        return browser_res
    if (fb_den := _check_browser_fallback_or_mutating(srv_low, tool_low, mcp_tool)):
        return fb_den
    return {} if _is_readonly_mcp_allowed(srv_low, tool_low) else {"decision": "deny", "reason": f"Blocked unrecognized or non-readonly MCP tool: {mcp_server or 'unknown'}:{mcp_tool}"}
