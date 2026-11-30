"""Estrazione argomenti MCP (word/camelCase token path matching), EX-06 e pinning server MCP."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_hook_gate.constants import _MCP_CHROME_DEVTOOLS_TOOLS, _MCP_MUTATING_TOOL_RE, _MCP_PATH_KEY_SUBSTRINGS, _WORKSPACE_ROOT
from _internal.nk_hook_gate.core_env import is_leaf_subagent_payload
from _internal.nk_hook_gate.json_io import _extract_args_dict  # noqa: F401
from _internal.nk_hook_gate.lane_write_guard import check_lane_plan_write_authorization, check_lane_write_authorization
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _cmd_mentions_protected_local_appdata, _deny_local_appdata_nk, _deny_online_readonly,
    _has_ancestor_reparse_escape, _has_ntfs_ads_stream, _is_nk_proget_locale_target, _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path, _is_valid_staging_path, _is_whitelisted_outside_staging,
    _resolve_effective_hub_root, _resolve_target_path,
)
from _internal.nk_hook_gate.turbo_policy_guard import is_nk_hooks_write_target, is_out_of_workspace_write_denied, is_sensitive_read_target

_KNOWN_MCP_EAGER_PREFIXES = ("mcp_tavily-mcp_", "mcp_google-docs-mcp_", "mcp_puppeteer_", "mcp_chrome-devtools-mcp_", "mcp_firebase-mcp-server_", "mcp_sentry_sentry_", "mcp_cloudflare_cloudflare_", "mcp_nk-gate_nk-sovereign-mcp_", "mcp_nk-sovereign-mcp_")
_MCP_PROTECTED_SEGS = ("scripts", ".agents", "nk_genome", "schemas", "tests", ".wal", "nk_external_projects")
_MCP_PATH_KEY_TOKENS = frozenset(_MCP_PATH_KEY_SUBSTRINGS) | frozenset(("destination", "filename", "filepath", "workdir", "directory", "basedir", "rootdir"))
_CAMEL_KEY_TOK_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[0-9]+")
_RO_CLOUDFLARE_SENTRY_RE = re.compile(r"^(?:get|list|find|search|read|view|show|describe|inspect|check|analyze|whois|dns)_", re.IGNORECASE)
_MCP_DENIED_CHROME_TOOLS = frozenset(("upload_file", "evaluate_script", "puppeteer_evaluate"))
_CRIT01_FORBIDDEN_MCP_TOOLS = frozenset(("call_mcp_tool", "list_resources", "read_resource"))
_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_TOOLS = frozenset(("nk_preflight_status", "nk_lane_ops", "nk_verify_nvme", "nk_promote_and_refreeze", "nk_tensor_rsi_step", "nk_session_grant_control", "nk_queue_and_handoff", "nk_staging_and_scribe"))


def _check_leaf_subagent_mcp_crit01(tool_name: str, payload: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Blocca [CRIT-01] call_mcp_tool, list_resources, read_resource e mcp_* per chiamanti sub-agenti foglia."""
    t_low = str(tool_name or "").strip().lower()
    if (t_low in _CRIT01_FORBIDDEN_MCP_TOOLS or t_low.startswith("mcp_")) and is_leaf_subagent_payload(payload):
        return {"decision": "deny", "reason_code": "CRIT01_LEAF_MCP_FORBIDDEN", "reason": f"Blocked [CRIT-01] MCP tool '{tool_name}' for leaf subagent caller (enable_mcp_tools: false)."}
    return None


def _is_mcp_path_key(key_hint: str) -> bool:
    """True se key_hint ha token word/camelCase di percorso FS (evita FP su 'profile', 'direction')."""
    return bool(key_hint) and any(tok.lower() in _MCP_PATH_KEY_TOKENS for tok in _CAMEL_KEY_TOK_RE.findall(key_hint))


_MCP_REL_PATH_PREFIXES = ("nk_hub/", ".staging/", "scripts/", ".agents/", "nk_genome/", "schemas/", "tests/", "nk_tracking/")
_MCP_ABS_PATH_RE = re.compile(r"^(?:[a-z]:/|\\\\|/|(?:\./|\.\./))")
_MCP_SEG_HINTS = ("/scripts/", "/.agents/", "/nk_genome/", "/schemas/", "/tests/", "/nk_hub/", "oracle_lock.json", "quality_baseline.json")


def _looks_like_mcp_repo_or_fs_path(val_low: str) -> bool:
    """Riconosce stringhe MCP che puntano a path FS assoluti, relativi o del repo NK."""
    norm_low = val_low.replace("\\", "/")
    if _MCP_ABS_PATH_RE.match(norm_low) or norm_low.startswith("nk proget/") or "/nk proget/" in norm_low:
        return True
    return norm_low.startswith(_MCP_REL_PATH_PREFIXES) or any(seg in norm_low for seg in _MCP_SEG_HINTS)


def _extract_mcp_candidate_paths(obj: Any, key_hint: str = "", depth: int = 0) -> List[str]:
    """Estrae ricorsivamente i valori stringa candidati a rappresentare path FS negli argomenti MCP."""
    if depth > 10 or obj is None:
        return []
    if isinstance(obj, dict):
        return [p for k, v in obj.items() for p in _extract_mcp_candidate_paths(v, str(k or ""), depth + 1)]
    if isinstance(obj, (list, tuple)):
        return [p for item in obj for p in _extract_mcp_candidate_paths(item, key_hint, depth + 1)]
    if not isinstance(obj, str) or not (val := obj.strip()):
        return []
    val_low = val.lower()
    if val_low.startswith(("http://", "https://", "ws://", "wss://", "about:", "data:", "blob:", "chrome://", "devtools://")):
        return []
    if val_low.startswith("file://"):
        decoded = unquote(val[8:] if val_low.startswith("file:///") else val[7:]).strip()
        return [decoded] if decoded else []
    if _is_mcp_path_key(key_hint) or _cmd_mentions_protected_local_appdata(val) or _looks_like_mcp_repo_or_fs_path(val_low):
        return [val]
    return []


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


_MCP_LOCK_NAMES_LOW = frozenset(name.lower() for name in NK_LOCK_FILENAMES)


def _is_mcp_protected_gov_file(cand_name_low: str) -> bool:
    """Riconosce i file di governance protetti in chiamate MCP."""
    return cand_name_low in _MCP_LOCK_NAMES_LOW or cand_name_low in ("quality_baseline.json", "patch_notes.md", "active.json") or (cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"))


def _is_mcp_gov_or_tensor_target(cand_name_low: str, cand_parts_low: List[str]) -> bool:
    """Verifica file di governance protetti, tensor_sessions o commit_train in MCP."""
    return _is_mcp_protected_gov_file(cand_name_low) or ("nk_tracking" in cand_parts_low and ("tensor_sessions" in cand_parts_low or "commit_train" in cand_parts_low))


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


def _check_mcp_post_staging(
    cand_path: Path, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool,
) -> Optional[Dict[str, Any]]:
    if ext_den := is_out_of_workspace_write_denied(cand_path, project_root, conv_id, strict_external):
        return ext_den
    cand_parts_low = [p.lower().rstrip(". ") for p in cand_path.parts]
    if _is_nk_proget_locale_target(cand_path) or any(p in _MCP_PROTECTED_SEGS for p in cand_parts_low):
        return {"decision": "deny", "reason": "Blocked call_mcp_tool targeting protected code/governance/tests directory outside .staging/."}
    if any(cand_path == br or br in cand_path.parents for br in (eff_root, proj_canon, ws_hub)):
        return {"decision": "deny", "reason": "Blocked call_mcp_tool targeting NK_Hub path outside .staging/."}
    return None


def _check_mcp_resolved_target(cand_path: Path, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool = False) -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand_path):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand_path):
        return _deny_local_appdata_nk()
    if is_nk_hooks_write_target(cand_path):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Blocked call_mcp_tool targeting nk_hooks state directory."}
    handled, lane_res = _check_mcp_staging_or_plan(cand_path, project_root, conv_id)
    return lane_res if handled else _check_mcp_post_staging(cand_path, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external)


def _check_mcp_candidate_path(
    cand_str: str, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str = "", strict_external: bool = False,
) -> Optional[Dict[str, Any]]:
    """Valida un singolo percorso estratto da argomenti MCP contro ADS, EX-06, Online, nk_hooks e .staging/."""
    if (esc_denial := _check_mcp_lex_escapes(cand_str, project_root)) is not None:
        return esc_denial
    if is_sensitive_read_target(cand_str, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Blocked call_mcp_tool sensitive EX-06/holdout/.gemini path target."}
    return _check_mcp_resolved_target(_resolve_target_path(cand_str, project_root), project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external=strict_external)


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


def _check_sovereign_mcp_path(
    cand_str: str, tool_low: str, project_root: Path, eff_root: Path, proj_canon: Path, ws_hub: Path, conv_id: str, strict_external: bool = False,
) -> Optional[Dict[str, Any]]:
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


def _is_readonly_fb_or_browser_mcp(srv_low: str, tool_low: str) -> bool:
    if tool_low in _MCP_DENIED_CHROME_TOOLS:
        return False
    if tool_low.startswith(("firebase_get_", "firebase_list_")) or tool_low in ("firebase_read_resources", "firebase_deploy_status"):
        return True
    if tool_low.startswith("puppeteer_") or (srv_low == "puppeteer" and not _MCP_MUTATING_TOOL_RE.search(tool_low)):
        return True
    return tool_low in _MCP_CHROME_DEVTOOLS_TOOLS or (srv_low == "chrome-devtools-mcp" and not _MCP_MUTATING_TOOL_RE.search(tool_low))


def _is_readonly_mcp_allowed(srv_low: str, tool_low: str) -> bool:
    """True per strumenti MCP esplicitamente read-only con pinning esatto server sentry/cloudflare."""
    if tool_low in _MCP_DENIED_CHROME_TOOLS:
        return False
    if tool_low.startswith(("tavily_", "developerknowledge_")) or srv_low == "tavily-mcp" or tool_low == "read_google_doc" or _is_readonly_fb_or_browser_mcp(srv_low, tool_low):
        return True
    if srv_low in ("sentry_sentry", "sentry") and _RO_CLOUDFLARE_SENTRY_RE.search(tool_low):
        return True
    return srv_low in ("cloudflare_cloudflare", "cloudflare") and bool(_RO_CLOUDFLARE_SENTRY_RE.search(tool_low))


def _extract_raw_mcp_args(args: Dict[str, Any], fallback_tool_name: str) -> Any:
    raw_mcp_args: Any = next((args[k] for k in ("Arguments", "arguments", "input", "params") if k in args and args[k] is not None), None)
    if isinstance(raw_mcp_args, str):
        stripped_args = raw_mcp_args.strip()
        if stripped_args.startswith(("{", "[")):
            try:
                return json.loads(stripped_args)
            except Exception:
                return {"_raw": stripped_args}
        return {"_raw": stripped_args} if stripped_args else {}
    return raw_mcp_args if isinstance(raw_mcp_args, (dict, list)) else (args if fallback_tool_name.lower().startswith("mcp_") else {})


def _extract_mcp_server_and_tool(args: Dict[str, Any], fallback_tool_name: str) -> Tuple[str, str]:
    mcp_server = next((str(args[k]).strip() for k in ("ServerName", "server_name", "serverName", "server") if args.get(k)), "")
    mcp_tool = next((str(args[k]).strip() for k in ("ToolName", "tool_name", "mcp_tool_name", "mcpToolName") if args.get(k)), "")
    return _resolve_eager_mcp_names(mcp_server, mcp_tool, fallback_tool_name)


def _classify_mcp_tool_call(args: Dict[str, Any], project_root: Path, fallback_tool_name: str = "", conv_id: str = "", strict_external: bool = False, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Applica il gate di sicurezza ai tool MCP bloccando CRIT-01 foglia, mutazioni, EX-06, shell e path protetti."""
    if (crit01_den := _check_leaf_subagent_mcp_crit01(fallback_tool_name or "call_mcp_tool", payload)) is not None:
        return crit01_den
    mcp_server, mcp_tool = _extract_mcp_server_and_tool(args, fallback_tool_name)
    if not mcp_tool:
        return {"decision": "deny", "reason": "Blocked call_mcp_tool without explicit ToolName (fail-closed)."}
    raw_mcp_args = _extract_raw_mcp_args(args, fallback_tool_name)
    eff_root, proj_canon, ws_hub = _resolve_effective_hub_root(project_root), _canonical_path(project_root), _resolve_effective_hub_root(_WORKSPACE_ROOT)
    srv_low, tool_low = mcp_server.lower(), mcp_tool.lower()
    if srv_low in _SOVEREIGN_MCP_SERVERS:
        return _classify_sovereign_mcp_call(mcp_tool, raw_mcp_args, project_root, eff_root, proj_canon, ws_hub, conv_id, strict_external=strict_external)
    for cand_str in _extract_mcp_candidate_paths(raw_mcp_args):
        if (path_denial := _check_mcp_candidate_path(cand_str, project_root, eff_root, proj_canon, ws_hub, conv_id=conv_id, strict_external=strict_external)) is not None:
            return path_denial
    if _MCP_MUTATING_TOOL_RE.search(tool_low):
        return {"decision": "deny", "reason": f"Blocked mutating/shell MCP tool: {mcp_tool}"}
    if _is_readonly_mcp_allowed(srv_low, tool_low):
        return {}
    return {"decision": "deny", "reason": f"Blocked unrecognized or non-readonly MCP tool: {mcp_server or 'unknown'}:{mcp_tool}"}
