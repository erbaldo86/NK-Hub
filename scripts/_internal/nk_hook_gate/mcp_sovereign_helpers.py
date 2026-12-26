# [ROLE]: Pure-stdlib MCP tool classification, path extraction, and sovereign lane guards.
"""Helper pure-stdlib per classificazione tool MCP, estrazione path e verifica lane sovereign."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_hook_gate.constants import _MCP_MUTATING_TOOL_RE, _MCP_PATH_KEY_SUBSTRINGS

_MCP_PROTECTED_SEGS = (
    "scripts",
    ".agents",
    "nk_genome",
    "schemas",
    "tests",
    ".wal",
    "nk_external_projects",
)
_MCP_PATH_KEY_TOKENS = frozenset(_MCP_PATH_KEY_SUBSTRINGS) | frozenset(
    ("destination", "filename", "filepath", "workdir", "directory", "basedir", "rootdir")
)
_CAMEL_KEY_TOK_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[0-9]+")
_MCP_REL_PATH_PREFIXES = (
    "nk_hub/",
    ".staging/",
    "scripts/",
    ".agents/",
    "nk_genome/",
    "schemas/",
    "tests/",
    "nk_tracking/",
)
_MCP_ABS_PATH_RE = re.compile(r"^(?:[a-z]:/|\\\\|/|(?:\./|\.\./))")
_MCP_SEG_HINTS = (
    "/scripts/",
    "/.agents/",
    "/nk_genome/",
    "/schemas/",
    "/tests/",
    "/nk_hub/",
    "oracle_lock.json",
    "quality_baseline.json",
)
_MCP_LOCK_NAMES_LOW = frozenset(name.lower() for name in NK_LOCK_FILENAMES)
_KNOWN_MCP_EAGER_PREFIXES = (
    "mcp_tavily-mcp_",
    "mcp_google-docs-mcp_",
    "mcp_puppeteer_",
    "mcp_chrome-devtools-mcp_",
    "mcp_firebase-mcp-server_",
    "mcp_sentry_sentry_",
    "mcp_cloudflare_cloudflare_",
    "mcp_nk-gate_nk-sovereign-mcp_",
    "mcp_nk-sovereign-mcp_",
    "mcp_google-cloud-developer_developer-knowledge_",
    "mcp_google-developer-knowledge_developer-knowledge_",
    "mcp_developer-knowledge_",
)
_DEV_KNOWLEDGE_SERVERS, _DEV_KNOWLEDGE_RO_TOOLS = (
    frozenset(
        (
            "google-cloud-developer_developer-knowledge",
            "google-developer-knowledge_developer-knowledge",
            "developer-knowledge",
        )
    ),
    frozenset(("search_documents", "get_documents", "answer_query")),
)
_RO_CLOUDFLARE_SENTRY_RE = re.compile(
    r"^(?:get|list|find|search|read|view|show|describe|inspect|check|analyze|whois|dns)_",
    re.IGNORECASE,
)
_MCP_DENIED_CHROME_TOOLS = frozenset(("upload_file", "evaluate_script", "puppeteer_evaluate"))
_MCP_MUTATING_BROWSER_TOOLS = frozenset(
    (
        "puppeteer_click",
        "puppeteer_fill",
        "puppeteer_select",
        "puppeteer_navigate",
        "click",
        "fill",
        "fill_form",
        "drag",
        "type_text",
        "press_key",
        "handle_dialog",
        "navigate_page",
        "new_page",
        "set_logpoints",
        "take_heapsnapshot",
    )
)
_RO_BROWSER_MCP_TOOLS = frozenset(
    (
        "take_snapshot",
        "take_screenshot",
        "puppeteer_screenshot",
        "screenshot",
        "list_console_messages",
        "get_console_message",
        "list_network_requests",
        "get_network_request",
        "list_pages",
        "hover",
        "wait_for",
        "resize_page",
        "emulate",
        "select_page",
        "close_page",
        "get_css_styles",
        "lighthouse_audit",
    )
)
_RO_BROWSER_MCP_PREFIXES = ("performance_", "screencast_")
_CRIT01_FORBIDDEN_MCP_TOOLS = frozenset(("call_mcp_tool", "list_resources", "read_resource"))
_RESOURCE_MCP_TOOLS = frozenset(("list_resources", "read_resource"))
_RESOURCE_ALLOWED_SERVER_KEYS = frozenset(("ServerName", "server_name", "serverName"))
_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_TOOLS = frozenset(
    (
        "nk_preflight_status",
        "nk_lane_ops",
        "nk_verify_nvme",
        "nk_promote_and_refreeze",
        "nk_tensor_rsi_step",
        "nk_session_grant_control",
        "nk_queue_and_handoff",
        "nk_staging_and_scribe",
        "nk_git_push",
    )
)


def _is_mcp_path_key(key_hint: str) -> bool:
    """
    True se key_hint ha token word/camelCase di percorso FS (evita FP su 'profile', 'direction').
    """
    return bool(key_hint) and any(
        tok.lower() in _MCP_PATH_KEY_TOKENS for tok in _CAMEL_KEY_TOK_RE.findall(key_hint)
    )


def _looks_like_mcp_repo_or_fs_path(val_low: str) -> bool:
    """Riconosce stringhe MCP che puntano a path FS assoluti, relativi o del repo NK."""
    norm_low = val_low.replace("\\", "/")
    if (
        _MCP_ABS_PATH_RE.match(norm_low)
        or norm_low.startswith("nk proget/")
        or "/nk proget/" in norm_low
    ):
        return True
    return norm_low.startswith(_MCP_REL_PATH_PREFIXES) or any(
        seg in norm_low for seg in _MCP_SEG_HINTS
    )


def _extract_mcp_str_candidate(raw_val: str, key_hint: str, mention_fn: Any) -> List[str]:
    val = raw_val.strip()
    if not val:
        return []
    val_low = val.lower()
    if val_low.startswith(
        (
            "http://",
            "https://",
            "ws://",
            "wss://",
            "about:",
            "data:",
            "blob:",
            "chrome://",
            "devtools://",
        )
    ):
        return []
    if val_low.startswith("file://"):
        decoded = unquote(val[8:] if val_low.startswith("file:///") else val[7:]).strip()
        return [decoded] if decoded else []
    return (
        [val]
        if (
            _is_mcp_path_key(key_hint)
            or mention_fn(val)
            or _looks_like_mcp_repo_or_fs_path(val_low)
        )
        else []
    )


def _extract_mcp_candidate_paths(obj: Any, key_hint: str = "", depth: int = 0) -> List[str]:
    """
    Estrae ricorsivamente i valori stringa candidati a rappresentare path FS negli argomenti MCP.
    """
    if depth > 10 or obj is None:
        return []
    if isinstance(obj, dict):
        out: List[str] = []
        for k, v in obj.items():
            out.extend(_extract_mcp_candidate_paths(v, str(k or ""), depth + 1))
        return out
    if isinstance(obj, (list, tuple)):
        out_list: List[str] = []
        for item in obj:
            out_list.extend(_extract_mcp_candidate_paths(item, key_hint, depth + 1))
        return out_list
    if isinstance(obj, str):
        from _internal.nk_hook_gate.path_safety import _cmd_mentions_protected_local_appdata

        return _extract_mcp_str_candidate(obj, key_hint, _cmd_mentions_protected_local_appdata)
    return []


def _is_mcp_protected_gov_file(cand_name_low: str) -> bool:
    """Riconosce i file di governance protetti in chiamate MCP."""
    return (
        cand_name_low in _MCP_LOCK_NAMES_LOW
        or cand_name_low in ("quality_baseline.json", "patch_notes.md", "active.json")
        or (cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"))
    )


def _is_mcp_gov_or_tensor_target(cand_name_low: str, cand_parts_low: List[str]) -> bool:
    """Verifica file di governance protetti, tensor_sessions o commit_train in MCP."""
    return _is_mcp_protected_gov_file(cand_name_low) or (
        "nk_tracking" in cand_parts_low
        and ("tensor_sessions" in cand_parts_low or "commit_train" in cand_parts_low)
    )


def _resolve_eager_mcp_names(
    mcp_server: str, mcp_tool: str, fallback_tool_name: str
) -> tuple[str, str]:
    """Risolve ServerName e ToolName per chiamate MCP dirette mcp_<server>_<tool>."""
    if mcp_tool or not fallback_tool_name.lower().startswith("mcp_"):
        return mcp_server, mcp_tool
    low_fb = fallback_tool_name.lower()
    for pref in _KNOWN_MCP_EAGER_PREFIXES:
        if low_fb.startswith(pref):
            return mcp_server or pref[4:-1], fallback_tool_name[len(pref) :]
    parts = fallback_tool_name.split("_", 2)
    return (
        (mcp_server or parts[1], parts[2]) if len(parts) == 3 else (mcp_server, fallback_tool_name)
    )


def _pick_lane_field(
    inp: Dict[str, Any], args_dict: Dict[str, Any], keys: Tuple[str, ...], fallback: str = ""
) -> str:
    for d in (inp, args_dict):
        for k in keys:
            if val := str(d.get(k) or "").strip():
                return val
    return fallback


def _preauth_sovereign_claim(
    inp: Dict[str, Any], args_dict: Dict[str, Any], arg_cid: str, conv_id: str
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    is_ref = bool(inp.get("refresh") or args_dict.get("refresh"))
    return (
        (True, None)
        if (
            conv_id
            and not is_ref
            and _pick_lane_field(inp, args_dict, ("child_cid",), arg_cid) == conv_id
        )
        else (False, None)
    )


def _is_sovereign_lane_op_preauthorized(
    args_dict: Dict[str, Any], tool_low: str, lane_id: str, arg_cid: str, conv_id: str
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if tool_low != "nk_lane_ops":
        return False, None
    op = (
        str(args_dict["action"] if args_dict.get("action") is not None else args_dict.get("op", ""))
        .strip()
        .lower()
    )
    inp = args_dict["input"] if isinstance(args_dict.get("input"), dict) else {}
    if op in ("register", "lane-register"):
        owner_cid = _pick_lane_field(inp, args_dict, ("owner_cid", "parent_cid"))
        if conv_id and owner_cid and owner_cid != conv_id:
            return True, {
                "decision": "deny",
                "reason_code": "LANE_OWNERSHIP_DENIED",
                "reason": f"MCP register owner_cid {owner_cid!r} != {conv_id!r}.",
            }
        return True, None
    return (
        _preauth_sovereign_claim(inp, args_dict, arg_cid, conv_id)
        if op in ("claim", "lane-claim")
        else (False, None)
    )


def _resolve_sovereign_arg_cid(
    args_dict: Dict[str, Any], conv_id: str
) -> Tuple[str, Optional[Dict[str, Any]]]:
    c1, c2 = (
        str(args_dict.get("conversation_id") or "").strip(),
        str(args_dict.get("conv_id") or "").strip(),
    )
    if c1 and c2 and c1 != c2:
        return "", {
            "decision": "deny",
            "reason_code": "CONVERSATION_ID_MISMATCH",
            "reason": f"MCP dual conversation_id/conv_id conflict: {c1!r} != {c2!r}.",
        }
    arg_cid = c1 or c2
    if conv_id and arg_cid and arg_cid != conv_id:
        return "", {
            "decision": "deny",
            "reason_code": "CONVERSATION_ID_MISMATCH",
            "reason": f"MCP conversation_id {arg_cid!r} != {conv_id!r}.",
        }
    return arg_cid, None


def _resolve_sovereign_lane_id(
    args_dict: Dict[str, Any], tool_low: str
) -> Tuple[str, Optional[Dict[str, Any]]]:
    inp = args_dict["input"] if isinstance(args_dict.get("input"), dict) else {}
    if tool_low == "nk_lane_ops" and (bool(args_dict.get("force")) or bool(inp.get("force"))):
        return "", {
            "decision": "deny",
            "reason_code": "LANE_FORCE_FORBIDDEN",
            "reason": "MCP nk_lane_ops force=True is forbidden.",
        }
    top_lane = str(args_dict.get("lane_id") or args_dict.get("parent_lane") or "").strip()
    inp_lane = str(inp.get("lane_id") or inp.get("parent_lane") or "").strip()
    if top_lane and inp_lane and top_lane != inp_lane:
        return "", {
            "decision": "deny",
            "reason_code": "LANE_ID_MISMATCH",
            "reason": f"MCP lane_id conflict: {top_lane!r} != {inp_lane!r}.",
        }
    return top_lane or inp_lane, None


def _check_sovereign_lane_and_conv(
    args_dict: Dict[str, Any], tool_low: str, eff_root: Path, conv_id: str
) -> Optional[Dict[str, Any]]:
    arg_cid, cid_den = _resolve_sovereign_arg_cid(args_dict, conv_id)
    if cid_den is not None:
        return cid_den
    lane_id, lane_meta_den = _resolve_sovereign_lane_id(args_dict, tool_low)
    if lane_meta_den is not None:
        return lane_meta_den
    if not lane_id:
        return None
    handled, pre_den = _is_sovereign_lane_op_preauthorized(
        args_dict, tool_low, lane_id, arg_cid, conv_id
    )
    if handled:
        return pre_den
    try:
        ok, code = verify_lane_access(eff_root, lane_id, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        ok, code = False, str(exc)
    return (
        None
        if ok
        else {
            "decision": "deny",
            "reason_code": "LANE_OWNERSHIP_DENIED",
            "reason": (
                f"Accesso negato alla lane '{lane_id}' per conversation_id={conv_id!r} ({code})."
            ),
        }
    )


def _is_denied_browser_mcp(tool_low: str) -> bool:
    return tool_low in _MCP_DENIED_CHROME_TOOLS or tool_low in _MCP_MUTATING_BROWSER_TOOLS


def _is_readonly_fb_or_browser_mcp(srv_low: str, tool_low: str) -> bool:
    if _is_denied_browser_mcp(tool_low):
        return False
    if tool_low.startswith(("firebase_get_", "firebase_list_")) or tool_low in (
        "firebase_read_resources",
        "firebase_deploy_status",
    ):
        return True
    if srv_low in ("puppeteer", "chrome-devtools-mcp"):
        return tool_low in _RO_BROWSER_MCP_TOOLS or tool_low.startswith(_RO_BROWSER_MCP_PREFIXES)
    return False


def _is_readonly_mcp_allowed(srv_low: str, tool_low: str) -> bool:
    """True per strumenti MCP esplicitamente read-only con pinning esatto server
    dev-knowledge/sentry/cloudflare/browser.
    """
    if _is_denied_browser_mcp(tool_low):
        return False
    if (
        tool_low.startswith(("tavily_", "developerknowledge_"))
        or srv_low == "tavily-mcp"
        or tool_low == "read_google_doc"
        or _is_readonly_fb_or_browser_mcp(srv_low, tool_low)
    ):
        return True
    if srv_low in _DEV_KNOWLEDGE_SERVERS and tool_low in _DEV_KNOWLEDGE_RO_TOOLS:
        return True
    return srv_low in ("sentry_sentry", "sentry", "cloudflare_cloudflare", "cloudflare") and bool(
        _RO_CLOUDFLARE_SENTRY_RE.search(tool_low)
    )


def _parse_raw_mcp_str_args(raw_str: str) -> Any:
    stripped_args = raw_str.strip()
    if stripped_args.startswith(("{", "[")):
        try:
            return json.loads(stripped_args)
        except Exception:
            return {"_raw": stripped_args}
    return {"_raw": stripped_args} if stripped_args else {}


def _extract_raw_mcp_args(args: Dict[str, Any], fallback_tool_name: str) -> Any:
    raw_mcp_args: Any = next(
        (
            args[k]
            for k in ("Arguments", "arguments", "input", "params")
            if k in args and args[k] is not None
        ),
        None,
    )
    if isinstance(raw_mcp_args, str):
        return _parse_raw_mcp_str_args(raw_mcp_args)
    if isinstance(raw_mcp_args, (dict, list)):
        return raw_mcp_args
    fb_low = fallback_tool_name.lower()
    return args if (fb_low.startswith("mcp_") or fb_low in _RESOURCE_MCP_TOOLS) else {}


def _extract_mcp_server_and_tool(args: Dict[str, Any], fallback_tool_name: str) -> Tuple[str, str]:
    mcp_server = next(
        (
            str(args[k]).strip()
            for k in ("ServerName", "server_name", "serverName", "server")
            if args.get(k)
        ),
        "",
    )
    mcp_tool = next(
        (
            str(args[k]).strip()
            for k in ("ToolName", "tool_name", "mcp_tool_name", "mcpToolName")
            if args.get(k)
        ),
        "",
    )
    return _resolve_eager_mcp_names(mcp_server, mcp_tool, fallback_tool_name)


def _is_mutating_mcp_tool(tool_low: str) -> bool:
    return bool(_MCP_MUTATING_TOOL_RE.search(tool_low) or tool_low in _MCP_MUTATING_BROWSER_TOOLS)


__all__ = [
    "_CAMEL_KEY_TOK_RE",
    "_CRIT01_FORBIDDEN_MCP_TOOLS",
    "_DEV_KNOWLEDGE_RO_TOOLS",
    "_DEV_KNOWLEDGE_SERVERS",
    "_KNOWN_MCP_EAGER_PREFIXES",
    "_MCP_ABS_PATH_RE",
    "_MCP_DENIED_CHROME_TOOLS",
    "_MCP_LOCK_NAMES_LOW",
    "_MCP_MUTATING_BROWSER_TOOLS",
    "_MCP_PATH_KEY_TOKENS",
    "_MCP_PROTECTED_SEGS",
    "_MCP_REL_PATH_PREFIXES",
    "_MCP_SEG_HINTS",
    "_RESOURCE_ALLOWED_SERVER_KEYS",
    "_RESOURCE_MCP_TOOLS",
    "_RO_BROWSER_MCP_PREFIXES",
    "_RO_BROWSER_MCP_TOOLS",
    "_RO_CLOUDFLARE_SENTRY_RE",
    "_SOVEREIGN_MCP_SERVERS",
    "_SOVEREIGN_MCP_TOOLS",
    "_check_sovereign_lane_and_conv",
    "_extract_mcp_candidate_paths",
    "_extract_mcp_server_and_tool",
    "_extract_mcp_str_candidate",
    "_extract_raw_mcp_args",
    "_is_denied_browser_mcp",
    "_is_mcp_gov_or_tensor_target",
    "_is_mcp_path_key",
    "_is_mcp_protected_gov_file",
    "_is_mutating_mcp_tool",
    "_is_readonly_fb_or_browser_mcp",
    "_is_readonly_mcp_allowed",
    "_is_sovereign_lane_op_preauthorized",
    "_looks_like_mcp_repo_or_fs_path",
    "_parse_raw_mcp_str_args",
    "_pick_lane_field",
    "_preauth_sovereign_claim",
    "_resolve_eager_mcp_names",
    "_resolve_sovereign_arg_cid",
    "_resolve_sovereign_lane_id",
]
