"""Helper per estrazione path candidati MCP, controllo escape lessicali, governance e staging."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_hook_gate.constants import _MCP_PATH_KEY_SUBSTRINGS
from _internal.nk_hook_gate.lane_write_guard import check_lane_plan_write_authorization, check_lane_write_authorization
from _internal.nk_hook_gate.path_safety import (
    _cmd_mentions_protected_local_appdata,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_target_path,
)
from _internal.nk_hook_gate.turbo_policy_guard import (
    is_nk_hooks_write_target,
    is_out_of_workspace_write_denied,
    is_sensitive_read_target,
)

_MCP_PROTECTED_SEGS = ("scripts", ".agents", "nk_genome", "schemas", "tests", ".wal", "nk_external_projects")
_MCP_PATH_KEY_TOKENS = frozenset(_MCP_PATH_KEY_SUBSTRINGS) | frozenset(("destination", "filename", "filepath", "workdir", "directory", "basedir", "rootdir"))
_CAMEL_KEY_TOK_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[0-9]+")
_MCP_REL_PATH_PREFIXES = ("nk_hub/", ".staging/", "scripts/", ".agents/", "nk_genome/", "schemas/", "tests/", "nk_tracking/")
_MCP_ABS_PATH_RE = re.compile(r"^(?:[a-z]:/|\\\\|/|(?:\./|\.\./))")
_MCP_SEG_HINTS = ("/scripts/", "/.agents/", "/nk_genome/", "/schemas/", "/tests/", "/nk_hub/", "oracle_lock.json", "quality_baseline.json")
_MCP_LOCK_NAMES_LOW = frozenset(name.lower() for name in NK_LOCK_FILENAMES)


def _is_mcp_path_key(key_hint: str) -> bool:
    """True se key_hint ha token word/camelCase di percorso FS (evita FP su 'profile', 'direction')."""
    return bool(key_hint) and any(tok.lower() in _MCP_PATH_KEY_TOKENS for tok in _CAMEL_KEY_TOK_RE.findall(key_hint))


def _looks_like_mcp_repo_or_fs_path(val_low: str) -> bool:
    """Riconosce stringhe MCP che puntano a path FS assoluti, relativi o del repo NK."""
    norm_low = val_low.replace("\\", "/")
    if _MCP_ABS_PATH_RE.match(norm_low) or norm_low.startswith("nk proget/") or "/nk proget/" in norm_low:
        return True
    return norm_low.startswith(_MCP_REL_PATH_PREFIXES) or any(seg in norm_low for seg in _MCP_SEG_HINTS)


def _extract_mcp_str_candidate(raw_val: str, key_hint: str) -> List[str]:
    val = raw_val.strip()
    if not val:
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


def _extract_mcp_candidate_paths(obj: Any, key_hint: str = "", depth: int = 0) -> List[str]:
    """Estrae ricorsivamente i valori stringa candidati a rappresentare path FS negli argomenti MCP."""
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
        return _extract_mcp_str_candidate(obj, key_hint)
    return []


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
