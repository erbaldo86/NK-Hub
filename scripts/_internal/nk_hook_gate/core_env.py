"""Ambiente leggero zero-overhead per i path fast-path di HookGateV2."""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Tuple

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


def _resolve_hub_root_from_scripts(scripts_dir: str) -> str:
    parent = os.path.dirname(scripts_dir)
    if os.path.basename(parent) == ".staging":
        return os.path.dirname(parent)
    grand = os.path.dirname(parent)
    if os.path.basename(grand) == "lanes" and os.path.basename(os.path.dirname(grand)) == ".staging":
        return os.path.dirname(os.path.dirname(grand))
    return parent


_SCRIPT_DIR = _resolve_scripts_dir_str()
_HUB_ROOT = _resolve_hub_root_from_scripts(_SCRIPT_DIR)
_WORKSPACE_ROOT = _HUB_ROOT

_RETRY_WINERRORS = frozenset((5, 32, 33))
_REPARSE_ATTR_MASK = 0x0400

_DELEGATION_TOOLS = (
    "invoke_subagent",
    "define_subagent",
    "send_message",
    "swarm",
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
)
_READ_ONLY_TOOLS_SET = frozenset(_READ_ONLY_TOOLS)

_STREAK_EXEMPT_TOOLS = _READ_ONLY_TOOLS_SET | frozenset(
    ("ask_question", "manage_task")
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
_LEAF_SCOPED_ROLE_KEYS = ("name", "Name", "role", "Role")
_LEAF_ROLE_CONTAINERS = frozenset(("agent", "caller", "subagent"))
_LEAF_NON_BOOL_FALSE = frozenset(("false", "0", "no", "none", "off", ""))

_LEAF_SCOPE_KEYS = ("context", "caller", "agent", "metadata", "toolCall", "tool_call", "subagent")
_LEAF_ID_KEYS = (
    "subagent_id", "subagentId", "parent_agent", "parentAgent",
    "parent_conversation_id", "parentConversationId",
)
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


def _matches_leaf_name_str(n_val: Any) -> bool:
    if not isinstance(n_val, str):
        return False
    n_low = n_val.strip().lower()
    return n_low in _LEAF_CALLER_EXACT_LOW or (n_low.startswith("nk-") and n_low not in _ORCHESTRATOR_CALLER_LOW)


def _dict_indicates_leaf_subagent(d: Dict[str, Any], *, in_role_container: bool = False) -> bool:
    if _has_leaf_marker_in_dict(d):
        return True
    if any(isinstance(v := d.get(k), str) and bool(v.strip()) for k in _LEAF_ID_KEYS):
        return True
    dom_val = d.get("domain_id") or d.get("domainId")
    if isinstance(dom_val, str) and dom_val.strip().upper() in _LEAF_DOMAINS:
        return True
    name_keys = _LEAF_NAME_KEYS + (_LEAF_SCOPED_ROLE_KEYS if in_role_container else ())
    return any(_matches_leaf_name_str(d.get(k)) for k in name_keys)


def _collect_nested_scopes(root_payload: Dict[str, Any], max_depth: int = 3) -> List[Tuple[Dict[str, Any], bool]]:
    queue: List[Tuple[Dict[str, Any], bool, int]] = [(root_payload, False, 0)]
    seen_ids: set[int] = set()
    out: List[Tuple[Dict[str, Any], bool]] = []
    while queue:
        cur, in_role, depth = queue.pop(0)
        if id(cur) in seen_ids:
            continue
        seen_ids.add(id(cur))
        out.append((cur, in_role))
        if depth >= max_depth:
            continue
        for key in _LEAF_SCOPE_KEYS:
            sub = cur.get(key)
            if isinstance(sub, dict):
                queue.append((sub, in_role or key in _LEAF_ROLE_CONTAINERS, depth + 1))
    return out


def is_leaf_subagent_payload(payload: Any) -> bool:
    """True se il payload hook indica un chiamante sub-agente foglia (enforcement [CRIT-01])."""
    if not isinstance(payload, dict):
        return False
    return any(_dict_indicates_leaf_subagent(d, in_role_container=in_role) for d, in_role in _collect_nested_scopes(payload))


def _is_safe_conv_id(cid: object) -> bool:
    """Verifica che l'ID conversazione contenga 1-64 caratteri alfanumerici ASCII, '_' o '-'."""
    if not isinstance(cid, str):
        return False
    n = len(cid)
    if n < 1 or n > 64:
        return False
    for ch in cid:
        if not (("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9") or ch in ("_", "-")):
            return False
    return True


_PHANTOM_REMOVED_TOOLS = frozenset(("post_message", "search_web", "read_board", "swarm_wait", "schedule"))


def is_known_ro_or_delegation_tool(name: str) -> bool:
    """True se il nome tool corrisponde a un tool reale read-only, esente streak o di delegazione."""
    if not isinstance(name, str):
        return False
    norm = name.strip().lower()
    if not norm or norm in _PHANTOM_REMOVED_TOOLS:
        return False
    return norm in _READ_ONLY_TOOLS_SET or norm in _STREAK_EXEMPT_TOOLS or norm in _DELEGATION_TOOLS
