# -*- coding: utf-8 -*-
"""Helper pure-stdlib (-S) di validazione subagent, teamwork binding ed estrazione swarm per orchestration_gate."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.transcript_guards import extract_verified_parent_sender_cid
from _internal.nk_hook_gate.core_env import _is_safe_conv_id
from _internal.nk_hook_gate.orch_tree_state import load_orch_tree_state, update_orch_tree_state
from _internal.nk_hook_gate.path_safety import _canonical_path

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
_CHILD_CID_KEYS = (
    "teamwork_cid", "teamworkCid", "child_cid", "childCid", "subagent_id", "subagentId",
)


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


def bind_teamwork_child_cid(
    project_root: Path, child_cid: str, parent_sender_cid: str = ""
) -> bool:
    """Associa in modo esplicito child_cid al pod R4_TEAMWORK attivo previa verifica owner senza wildcard."""
    clean_child = str(child_cid or "").strip()
    clean_parent = str(parent_sender_cid or "").strip()
    if not _is_valid_teamwork_bind_pair(clean_child, clean_parent):
        return False
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") != "R4_TEAMWORK":
        return False
    if str(state.get("owner_cid") or "").strip() != clean_parent:
        return False
    existing_tw = str(state.get("teamwork_cid") or "").strip()
    if existing_tw:
        return existing_tw == clean_child
    update_orch_tree_state(project_root, teamwork_cid=clean_child)
    return True


def _try_bind_teamwork_from_transcript(
    project_root: Path, eff_cid: str, payload: Optional[Dict[str, Any]]
) -> bool:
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
