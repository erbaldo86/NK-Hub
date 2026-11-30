"""Ambiente leggero zero-overhead per i path fast-path di HookGateV2."""

from __future__ import annotations

import os
import sys
from typing import Any

_IS_WIN = (os.name == "nt") or (sys.platform == "win32")


def _resolve_scripts_dir_str(anchor: str = "") -> str:
    """Risolve la directory scripts risalendo dal file corrente con solo os.path."""
    cur = os.path.realpath(anchor or __file__)
    while True:
        parent = os.path.dirname(cur)
        if os.path.basename(cur) == "scripts":
            return cur
        if parent == cur:
            break
        cur = parent
    return os.path.dirname(os.path.realpath(anchor or __file__))


_SCRIPT_DIR = _resolve_scripts_dir_str()
_SCRIPT_PARENT = os.path.dirname(_SCRIPT_DIR)
_HUB_ROOT = (
    os.path.dirname(_SCRIPT_PARENT)
    if os.path.basename(_SCRIPT_PARENT) == ".staging"
    else _SCRIPT_PARENT
)
_WORKSPACE_ROOT = _HUB_ROOT

_RETRY_WINERRORS = frozenset((5, 32, 33))
_REPARSE_ATTR_MASK = 0x0400

_DELEGATION_TOOLS = (
    "invoke_subagent",
    "define_subagent",
    "send_message",
    "swarm",
    "post_message",
)

_READ_ONLY_TOOLS = (
    "read_file",
    "view_file",
    "view_file_outline",
    "view_code_item",
    "list_dir",
    "find_by_name",
    "grep_search",
    "list_resources",
    "read_resource",
    "search_web",
)
_READ_ONLY_TOOLS_SET = frozenset(_READ_ONLY_TOOLS)

_STREAK_EXEMPT_TOOLS = _READ_ONLY_TOOLS_SET | frozenset(
    ("read_board", "swarm_wait", "ask_question", "manage_task", "schedule")
)

_SAFE_READONLY_UNSAFE_ARG_KEYS = frozenset(
    (
        "CommandLine", "command_line", "command", "cmd",
        "Content", "content", "CodeContent", "code_content",
        "Replacement", "replacement", "ReplacementContent", "replacement_content",
        "ReplacementChunks", "replacement_chunks", "new_string", "new_str",
        "ServerName", "server_name", "serverName",
        "ToolName", "mcp_tool_name", "mcpToolName",
    )
)

_LEAF_CALLER_EXACT_LOW = frozenset((
    "nk-arch-specifier", "nk-specifier-agent", "nk-builder-agent",
    "nk-security-dast-auditor", "nk-rsi-auditor", "nk-scribe-agent",
    "leaf", "subagent", "leaf_subagent",
))
_ORCHESTRATOR_CALLER_LOW = frozenset((
    "nk-orchestrator", "orchestrator-direct", "orchestrator", "main", "main_agent", "dom-01",
))
_LEAF_BOOL_KEYS = ("is_subagent", "isSubagent", "leaf_subagent", "leafSubagent")
_LEAF_NAME_KEYS = (
    "agent_name", "agentName", "subagent_name", "subagentName",
    "caller_agent", "callerAgent", "agent_role", "agentRole",
    "agent_type", "agentType", "caller_name", "callerName",
    "source_agent", "sourceAgent", "caller", "agent", "sender",
)
_LEAF_NON_BOOL_FALSE = frozenset(("false", "0", "no", "none", "off", ""))


_LEAF_SCOPE_KEYS = ("context", "caller", "agent", "metadata", "toolCall", "tool_call")
_LEAF_ID_KEYS = ("subagent_id", "subagentId", "parent_agent", "parentAgent")
_LEAF_DOMAINS = frozenset(("DOM-02", "DOM-03", "DOM-04", "DOM-05"))


def _has_leaf_marker_in_dict(d: Dict[str, Any]) -> bool:
    for b_key in _LEAF_BOOL_KEYS:
        b_val = d.get(b_key)
        if b_val is True or (isinstance(b_val, str) and b_val.strip().lower() == "true"):
            return True
    sub_val = d.get("subagent")
    if sub_val is True:
        return True
    if isinstance(sub_val, str):
        s_low = sub_val.strip().lower()
        return s_low not in _LEAF_NON_BOOL_FALSE and s_low not in _ORCHESTRATOR_CALLER_LOW
    return False


def _dict_indicates_leaf_subagent(d: Dict[str, Any]) -> bool:
    if _has_leaf_marker_in_dict(d):
        return True
    if any(isinstance(v := d.get(k), str) and bool(v.strip()) for k in _LEAF_ID_KEYS):
        return True
    dom_val = d.get("domain_id") or d.get("domainId")
    if isinstance(dom_val, str) and dom_val.strip().upper() in _LEAF_DOMAINS:
        return True
    for n_key in _LEAF_NAME_KEYS:
        if isinstance(n_val := d.get(n_key), str):
            n_low = n_val.strip().lower()
            if n_low in _LEAF_CALLER_EXACT_LOW or (n_low.startswith("nk-") and n_low not in _ORCHESTRATOR_CALLER_LOW):
                return True
    return False


def is_leaf_subagent_payload(payload: Any) -> bool:
    """True se il payload hook indica un chiamante sub-agente foglia (enforcement [CRIT-01])."""
    if not isinstance(payload, dict):
        return False
    scopes = [payload, *(v for k in _LEAF_SCOPE_KEYS if isinstance(v := payload.get(k), dict))]
    return any(_dict_indicates_leaf_subagent(d) for d in scopes)


def _is_safe_conv_id(cid: object) -> bool:
    """Verifica che l'ID conversazione contenga 1-64 caratteri alfanumerici ASCII, '_' o '-'."""
    if not isinstance(cid, str):
        return False
    n = len(cid)
    if n < 1 or n > 64:
        return False
    for ch in cid:
        if not (
            ("a" <= ch <= "z")
            or ("A" <= ch <= "Z")
            or ("0" <= ch <= "9")
            or ch in ("_", "-")
        ):
            return False
    return True
