"""Estrazione argomenti MCP (word/camelCase token path matching), EX-06 e pinning server MCP."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_hook_gate.constants import _MCP_CHROME_DEVTOOLS_TOOLS, _MCP_MUTATING_TOOL_RE, _WORKSPACE_ROOT
from _internal.nk_hook_gate.core_env import is_leaf_subagent_payload
from _internal.nk_hook_gate.json_io import _extract_args_dict, _has_unsafe_readonly_args  # noqa: F401
from _internal.nk_hook_gate.lane_write_guard import check_lane_plan_write_authorization, check_lane_write_authorization  # noqa: F401
from _internal.nk_hook_gate.mcp_classifier_helpers import (  # noqa: F401
    _CAMEL_KEY_TOK_RE,
    _MCP_ABS_PATH_RE,
    _MCP_LOCK_NAMES_LOW,
    _MCP_PATH_KEY_TOKENS,
    _MCP_PROTECTED_SEGS,
    _MCP_REL_PATH_PREFIXES,
    _MCP_SEG_HINTS,
    _check_mcp_candidate_path,
    _check_mcp_lex_escapes,
    _check_mcp_post_staging,
    _check_mcp_resolved_target,
    _check_mcp_staging_or_plan,
    _check_sovereign_mcp_path,
    _check_sovereign_staging_subpath,
    _extract_mcp_candidate_paths,
    _is_mcp_gov_or_tensor_target,
    _is_mcp_path_key,
    _is_mcp_protected_gov_file,
    _looks_like_mcp_repo_or_fs_path,
)
from _internal.nk_hook_gate.path_safety import _canonical_path, _resolve_effective_hub_root
from _internal.nk_hook_gate.turbo_policy_guard import (  # noqa: F401
    is_nk_hooks_write_target,
    is_out_of_workspace_write_denied,
    is_sensitive_read_target,
)

_KNOWN_MCP_EAGER_PREFIXES = ("mcp_tavily-mcp_", "mcp_google-docs-mcp_", "mcp_puppeteer_", "mcp_chrome-devtools-mcp_", "mcp_firebase-mcp-server_", "mcp_sentry_sentry_", "mcp_cloudflare_cloudflare_", "mcp_nk-gate_nk-sovereign-mcp_", "mcp_nk-sovereign-mcp_")
_RO_CLOUDFLARE_SENTRY_RE = re.compile(r"^(?:get|list|find|search|read|view|show|describe|inspect|check|analyze|whois|dns)_", re.IGNORECASE)
_MCP_DENIED_CHROME_TOOLS = frozenset(("upload_file", "evaluate_script", "puppeteer_evaluate"))
_MCP_MUTATING_BROWSER_TOOLS = frozenset((
    "puppeteer_click", "puppeteer_fill", "puppeteer_select", "puppeteer_navigate",
    "click", "fill", "fill_form", "drag", "type_text", "press_key", "handle_dialog", "navigate_page",
))
_CRIT01_FORBIDDEN_MCP_TOOLS = frozenset(("call_mcp_tool", "list_resources", "read_resource"))
_RESOURCE_MCP_TOOLS = frozenset(("list_resources", "read_resource"))
_RESOURCE_ALLOWED_SERVER_KEYS = frozenset(("ServerName", "server_name", "serverName"))
_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_TOOLS = frozenset(("nk_preflight_status", "nk_lane_ops", "nk_verify_nvme", "nk_promote_and_refreeze", "nk_tensor_rsi_step", "nk_session_grant_control", "nk_queue_and_handoff", "nk_staging_and_scribe", "nk_git_push"))


def _check_leaf_subagent_mcp_crit01(tool_name: str, payload: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Blocca [CRIT-01] call_mcp_tool, list_resources, read_resource e mcp_* per chiamanti sub-agenti foglia."""
    t_low = str(tool_name or "").strip().lower()
    if (t_low in _CRIT01_FORBIDDEN_MCP_TOOLS or t_low.startswith("mcp_")) and is_leaf_subagent_payload(payload):
        return {"decision": "deny", "reason_code": "CRIT01_LEAF_MCP_FORBIDDEN", "reason": f"Blocked [CRIT-01] MCP tool '{tool_name}' for leaf subagent caller (enable_mcp_tools: false)."}
    return None


def _resolve_eager_mcp_names(mcp_server: str, mcp_tool: str, fallback_tool_name: str) -> tuple[str, str]:
    """Risolve ServerName e ToolName per chiamate MCP dirette mcp_<server>_<tool>."""
    if mcp_tool or not fallback_tool_name.lower().startswith("mcp_"):
        return mcp_server, mcp_tool
    low_fb = fallback_tool_name.lower()
    for pref in _KNOWN_MCP_EAGER_PREFIXES:
        if low_fb.startswith(pref):
            return mcp_server or pref[4:-1], fallback_tool_name[len(pref) :]
    parts = fallback_tool_name.split("_", 2)
    return (mcp_server or parts[1], parts[2]) if len(parts) == 3 else (mcp_server, fallback_tool_name)


def _pick_lane_field(inp: Dict[str, Any], args_dict: Dict[str, Any], keys: Tuple[str, ...], fallback: str = "") -> str:
    for d in (inp, args_dict):
        for k in keys:
            if val := str(d.get(k) or "").strip():
                return val
    return fallback


def _preauth_sovereign_claim(inp: Dict[str, Any], args_dict: Dict[str, Any], arg_cid: str, conv_id: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    is_ref = bool(inp.get("refresh") or args_dict.get("refresh"))
    return (True, None) if (conv_id and not is_ref and _pick_lane_field(inp, args_dict, ("child_cid",), arg_cid) == conv_id) else (False, None)


def _is_sovereign_lane_op_preauthorized(args_dict: Dict[str, Any], tool_low: str, lane_id: str, arg_cid: str, conv_id: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if tool_low != "nk_lane_ops":
        return False, None
    op = str(args_dict["action"] if args_dict.get("action") is not None else args_dict.get("op", "")).strip().lower()
    inp = args_dict["input"] if isinstance(args_dict.get("input"), dict) else {}
    if op in ("register", "lane-register"):
        owner_cid = _pick_lane_field(inp, args_dict, ("owner_cid", "parent_cid"))
        if conv_id and owner_cid and owner_cid != conv_id:
            return True, {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"MCP register owner_cid {owner_cid!r} != {conv_id!r}."}
        return True, None
    return _preauth_sovereign_claim(inp, args_dict, arg_cid, conv_id) if op in ("claim", "lane-claim") else (False, None)


def _resolve_sovereign_arg_cid(args_dict: Dict[str, Any], conv_id: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    c1, c2 = str(args_dict.get("conversation_id") or "").strip(), str(args_dict.get("conv_id") or "").strip()
    if c1 and c2 and c1 != c2:
        return "", {"decision": "deny", "reason_code": "CONVERSATION_ID_MISMATCH", "reason": f"MCP dual conversation_id/conv_id conflict: {c1!r} != {c2!r}."}
    arg_cid = c1 or c2
    if conv_id and arg_cid and arg_cid != conv_id:
        return "", {"decision": "deny", "reason_code": "CONVERSATION_ID_MISMATCH", "reason": f"MCP conversation_id {arg_cid!r} != {conv_id!r}."}
    return arg_cid, None


def _resolve_sovereign_lane_id(args_dict: Dict[str, Any], tool_low: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    inp = args_dict["input"] if isinstance(args_dict.get("input"), dict) else {}
    if tool_low == "nk_lane_ops" and (bool(args_dict.get("force")) or bool(inp.get("force"))):
        return "", {"decision": "deny", "reason_code": "LANE_FORCE_FORBIDDEN", "reason": "MCP nk_lane_ops force=True is forbidden."}
    top_lane = str(args_dict.get("lane_id") or args_dict.get("parent_lane") or "").strip()
    inp_lane = str(inp.get("lane_id") or inp.get("parent_lane") or "").strip()
    if top_lane and inp_lane and top_lane != inp_lane:
        return "", {"decision": "deny", "reason_code": "LANE_ID_MISMATCH", "reason": f"MCP lane_id conflict: {top_lane!r} != {inp_lane!r}."}
    return top_lane or inp_lane, None


def _check_sovereign_lane_and_conv(args_dict: Dict[str, Any], tool_low: str, eff_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    arg_cid, cid_den = _resolve_sovereign_arg_cid(args_dict, conv_id)
    if cid_den is not None:
        return cid_den
    lane_id, lane_meta_den = _resolve_sovereign_lane_id(args_dict, tool_low)
    if lane_meta_den is not None:
        return lane_meta_den
    if not lane_id:
        return None
    handled, pre_den = _is_sovereign_lane_op_preauthorized(args_dict, tool_low, lane_id, arg_cid, conv_id)
    if handled:
        return pre_den
    try:
        ok, code = verify_lane_access(eff_root, lane_id, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        ok, code = False, str(exc)
    if not ok:
        return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{lane_id}' per conversation_id={conv_id!r} ({code})."}
    return None


def _classify_sovereign_mcp_call(
    mcp_tool: str, raw_mcp_args: Any, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool = False,
) -> Dict[str, Any]:
    tool_low = mcp_tool.lower()
    if tool_low not in _SOVEREIGN_MCP_TOOLS:
        return {"decision": "deny", "reason_code": "MCP_SOVEREIGN_UNKNOWN_TOOL", "reason": f"Blocked unrecognized nk-sovereign-mcp tool: {mcp_tool}"}
    for cand_str in _extract_mcp_candidate_paths(raw_mcp_args):
        if (den := _check_sovereign_mcp_path(cand_str, tool_low, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external=strict_external)) is not None:
            return den
    args_dict = raw_mcp_args if isinstance(raw_mcp_args, dict) else {}
    if (lane_den := _check_sovereign_lane_and_conv(args_dict, tool_low, eff_root, conv_id)) is not None:
        return lane_den
    if tool_low == "nk_promote_and_refreeze":
        from _internal.nk_hook_gate.write_gate import _check_tensor_session_promote_gate
        return _check_tensor_session_promote_gate("", "", project_root, conv_id=conv_id, mcp_tool=tool_low, mcp_args=args_dict)
    return {}


def _is_denied_browser_mcp(tool_low: str) -> bool:
    return tool_low in _MCP_DENIED_CHROME_TOOLS or tool_low in _MCP_MUTATING_BROWSER_TOOLS


def _is_readonly_fb_or_browser_mcp(srv_low: str, tool_low: str) -> bool:
    if _is_denied_browser_mcp(tool_low):
        return False
    if tool_low.startswith(("firebase_get_", "firebase_list_")) or tool_low in ("firebase_read_resources", "firebase_deploy_status"):
        return True
    if srv_low == "puppeteer" and not _MCP_MUTATING_TOOL_RE.search(tool_low):
        return True
    return srv_low == "chrome-devtools-mcp" and (tool_low in _MCP_CHROME_DEVTOOLS_TOOLS or not _MCP_MUTATING_TOOL_RE.search(tool_low))


def _is_readonly_mcp_allowed(srv_low: str, tool_low: str) -> bool:
    """True per strumenti MCP esplicitamente read-only con pinning esatto server sentry/cloudflare/browser."""
    if _is_denied_browser_mcp(tool_low):
        return False
    if tool_low.startswith(("tavily_", "developerknowledge_")) or srv_low == "tavily-mcp" or tool_low == "read_google_doc" or _is_readonly_fb_or_browser_mcp(srv_low, tool_low):
        return True
    if srv_low in ("sentry_sentry", "sentry") and _RO_CLOUDFLARE_SENTRY_RE.search(tool_low):
        return True
    return srv_low in ("cloudflare_cloudflare", "cloudflare") and bool(_RO_CLOUDFLARE_SENTRY_RE.search(tool_low))


def _parse_raw_mcp_str_args(raw_str: str) -> Any:
    stripped_args = raw_str.strip()
    if stripped_args.startswith(("{", "[")):
        try:
            return json.loads(stripped_args)
        except Exception:
            return {"_raw": stripped_args}
    return {"_raw": stripped_args} if stripped_args else {}


def _extract_raw_mcp_args(args: Dict[str, Any], fallback_tool_name: str) -> Any:
    raw_mcp_args: Any = next((args[k] for k in ("Arguments", "arguments", "input", "params") if k in args and args[k] is not None), None)
    if isinstance(raw_mcp_args, str):
        return _parse_raw_mcp_str_args(raw_mcp_args)
    if isinstance(raw_mcp_args, (dict, list)):
        return raw_mcp_args
    fb_low = fallback_tool_name.lower()
    return args if (fb_low.startswith("mcp_") or fb_low in _RESOURCE_MCP_TOOLS) else {}


def _extract_mcp_server_and_tool(args: Dict[str, Any], fallback_tool_name: str) -> Tuple[str, str]:
    mcp_server = next((str(args[k]).strip() for k in ("ServerName", "server_name", "serverName", "server") if args.get(k)), "")
    mcp_tool = next((str(args[k]).strip() for k in ("ToolName", "tool_name", "mcp_tool_name", "mcpToolName") if args.get(k)), "")
    return _resolve_eager_mcp_names(mcp_server, mcp_tool, fallback_tool_name)


def _classify_resource_mcp_call(
    fallback_tool_name: str, args: Dict[str, Any], project_root: Path,
    eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool,
) -> Dict[str, Any]:
    filtered_args = {k: v for k, v in args.items() if k not in _RESOURCE_ALLOWED_SERVER_KEYS} if isinstance(args, dict) else {}
    if _has_unsafe_readonly_args(filtered_args):
        return {"decision": "deny", "reason": f"Blocked unsafe arguments on MCP resource tool: {fallback_tool_name}"}
    raw_mcp_args = _extract_raw_mcp_args(args, fallback_tool_name)
    for cand_str in _extract_mcp_candidate_paths(raw_mcp_args):
        if (path_denial := _check_mcp_candidate_path(cand_str, project_root, eff_root, proj_canon, ws_hub, conv_id=conv_id, strict_external=strict_external)) is not None:
            return path_denial
    return {}


def _is_mutating_mcp_tool(tool_low: str) -> bool:
    return bool(_MCP_MUTATING_TOOL_RE.search(tool_low) or tool_low in _MCP_MUTATING_BROWSER_TOOLS)


def _classify_no_toolname_mcp_call(
    fallback_tool_name: str, args: Dict[str, Any], project_root: Path,
    eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool,
) -> Dict[str, Any]:
    if fallback_tool_name.strip().lower() in _RESOURCE_MCP_TOOLS:
        return _classify_resource_mcp_call(fallback_tool_name, args, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external)
    return {"decision": "deny", "reason": "Blocked call_mcp_tool without explicit ToolName (fail-closed)."}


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
    if _is_mutating_mcp_tool(tool_low):
        return {"decision": "deny", "reason": f"Blocked mutating/shell MCP tool: {mcp_tool}"}
    if _is_readonly_mcp_allowed(srv_low, tool_low):
        return {}
    return {"decision": "deny", "reason": f"Blocked unrecognized or non-readonly MCP tool: {mcp_server or 'unknown'}:{mcp_tool}"}
