# -*- coding: utf-8 -*-
"""Helper di staging fast-path, root resolution, HMAC session-start e shadow per cli_dispatch."""

from __future__ import annotations

import json
import os
import sys
from typing import TYPE_CHECKING, Any, Dict, Optional

from _internal.nk_hook_gate.core_env import _WORKSPACE_ROOT
from _internal.nk_hook_gate.json_io import (
    _extract_args_dict,
    _extract_tool_identity,
    _is_path_reparse_point,
    _log_shadow_decision,
)

if TYPE_CHECKING:
    import argparse
    from pathlib import Path
else:
    from types import SimpleNamespace

    argparse = SimpleNamespace(Namespace=Any)
    Path = Any

_STAGING_FAST_TOOLS = frozenset((
    "write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content",
))
_STAGING_TARGET_KEYS = (
    "TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath",
    "NotebookPath", "notebook_path", "file", "target",
)
_STAGING_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_STAGING_SENSITIVE_TOKENS = (
    "nk_genome/plans", "patch_notes.md", "lock.json", "active.json",
    "oracle_holdout", "holdout", "nk proget/online", ".deleted_files.json",
    "nk_hooks", "nk_parallel", "nk_mission_hub",
)


def _emit_json(payload_obj: Any) -> None:
    """Serializza su stdout un payload JSON ASCII in singola riga."""
    print(json.dumps(payload_obj, ensure_ascii=True))


def _match_candidate_hub_root(cand_p: Path) -> Optional[Path]:
    """Seleziona cand_p o cand_p/NK_Hub privilegiando scripts/ prima di .staging/."""
    nk_sub = cand_p / "NK_Hub"
    for marker in ("scripts", ".staging"):
        if (cand_p / marker).is_dir():
            return cand_p
        if (nk_sub / marker).is_dir():
            return nk_sub.resolve()
    return None


def _collect_proj_root_candidates(payload: Dict[str, Any]) -> list[str]:
    candidates: list[str] = []
    ws_paths = payload.get("workspacePaths") or payload.get("workspace_paths")
    if isinstance(ws_paths, (list, tuple)):
        candidates.extend(item.strip() for item in ws_paths if isinstance(item, str) and item.strip())
    for key in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd"):
        if isinstance(val := payload.get(key), str) and val.strip():
            candidates.append(val.strip())
    return candidates


def _resolve_proj_root_path(raw_root: Optional[str], payload: Optional[Dict[str, Any]] = None) -> Path:
    """Risolve la root effettiva da CLI o da payload JSON (workspacePaths, projectRoot, cwd)."""
    from pathlib import Path

    if isinstance(raw_root, str) and raw_root.strip():
        return Path(raw_root.strip()).resolve()
    if isinstance(payload, dict):
        existing_dirs: list[Path] = []
        for raw_c in _collect_proj_root_candidates(payload):
            try:
                cand_p = Path(raw_c).resolve()
            except OSError:
                continue
            if cand_p.is_dir():
                existing_dirs.append(cand_p)
                if (matched := _match_candidate_hub_root(cand_p)) is not None:
                    return matched
        if existing_dirs:
            return existing_dirs[0]
    return Path(_WORKSPACE_ROOT)


def _format_write_gate_output(res: Dict[str, Any], native_contract: bool) -> Dict[str, Any]:
    """Normalizza la risposta write-gate secondo il contratto nativo ProtoJSON."""
    if not native_contract:
        return res
    if "decision" not in res:
        return {"decision": "allow"}
    if res.get("reason"):
        return {"decision": str(res["decision"]), "reason": str(res["reason"])}
    return {"decision": str(res["decision"])}


def _extract_single_staging_target(tool_args: Dict[str, Any]) -> Optional[str]:
    if not isinstance(tool_args, dict) or any(
        isinstance(tool_args.get(k), str) and tool_args.get(k, "").strip() for k in _STAGING_CMD_KEYS
    ):
        return None
    found: list[str] = []
    for key in _STAGING_TARGET_KEYS:
        if (val := tool_args.get(key)) is None:
            continue
        if not isinstance(val, str) or (val and val != val.strip()):
            return None
        if val:
            found.append(val)
    if len(set(found)) != 1:
        return None
    raw_path = found[0]
    raw_low = raw_path.lower()
    return raw_path if ("/.staging/lanes/" in raw_low or "\\.staging\\lanes\\" in raw_low) else None


def _is_unsafe_staging_raw_path(raw_path: str) -> bool:
    if not raw_path or "\x00" in raw_path or raw_path[0] in ("'", '"') or raw_path[-1] in ("'", '"'):
        return True
    if raw_path.startswith(("~", "%", "$")):
        return True
    has_drive = len(raw_path) >= 2 and raw_path[0].isalpha() and raw_path[1] == ":"
    if ":" in (raw_path[2:] if has_drive else raw_path):
        return True
    norm_low = raw_path.replace("\\", "/").lower()
    parts = [p for p in norm_low.split("/") if p]
    if ".." in parts or ".wal" in parts:
        return True
    return any(tok in norm_low for tok in _STAGING_SENSITIVE_TOKENS)


def _chain_has_reparse(path_str: str) -> bool:
    cur = os.path.normpath(path_str)
    for _ in range(len(cur) + 1):
        if not cur:
            break
        if (os.path.exists(cur) or os.path.islink(cur)) and _is_path_reparse_point(cur):
            return True
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            break
        cur = parent
    return False


def _resolve_verified_staging_lane(cand: str, hub_root: Path) -> Optional[str]:
    from _internal.nk_common.lane_paths import extract_lane_id_from_path, validate_lane_id

    if (raw_lane := extract_lane_id_from_path(cand)) is None:
        return None
    try:
        lane_id = validate_lane_id(raw_lane)
    except ValueError:
        return None
    lane_real = os.path.realpath(os.path.join(str(hub_root), ".staging", "lanes", lane_id))
    cand_real = os.path.realpath(cand)
    if _chain_has_reparse(cand) or (os.path.normcase(cand_real) != os.path.normcase(os.path.normpath(cand)) and _chain_has_reparse(cand_real)):
        return None
    if os.path.normcase(cand_real) == os.path.normcase(lane_real):
        return None
    try:
        common = os.path.commonpath([lane_real, cand_real])
    except ValueError:
        return None
    return lane_id if os.path.normcase(common) == os.path.normcase(lane_real) else None


def _fast_staging_write_gate_resp(args: argparse.Namespace, payload: Dict[str, Any], conv_id: str = "") -> Optional[str]:
    if args.shadow or args.target or args.command or args.content:
        return None
    tool_call, tool_name = _extract_tool_identity(payload)
    if tool_name.lower() not in _STAGING_FAST_TOOLS:
        return None
    raw_path = _extract_single_staging_target(_extract_args_dict(payload, tool_call))
    if raw_path is None or _is_unsafe_staging_raw_path(raw_path):
        return None
    hub_root = _resolve_proj_root_path(args.project_root, payload)
    cand = raw_path if os.path.isabs(raw_path) else os.path.join(str(hub_root), raw_path)
    if (lane_id := _resolve_verified_staging_lane(cand, hub_root)) is None:
        return None
    from _internal.nk_common.lane_registry import verify_lane_access

    try:
        ok, code = verify_lane_access(hub_root, lane_id, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        ok, code = False, str(exc)
    res: Dict[str, Any] = {} if ok else {
        "decision": "deny",
        "reason_code": "LANE_OWNERSHIP_DENIED",
        "reason": f"Accesso negato alla lane '.staging/lanes/{lane_id}/' per conversation_id={conv_id!r} ({code}).",
    }
    return json.dumps(_format_write_gate_output(res, args.native_contract), ensure_ascii=True)


def _is_valid_hmac_key_file(key_path: Path, is_reparse_fn: Any) -> bool:
    try:
        return not is_reparse_fn(key_path) and key_path.is_file() and key_path.stat().st_size > 0
    except FileNotFoundError:
        return False


def _ensure_hmac_key_if_missing(resolve_fn: Any, ensure_fn: Any, is_reparse_fn: Any) -> None:
    if not _is_valid_hmac_key_file(resolve_fn(), is_reparse_fn):
        ensure_fn()


def _init_session_hmac_keys_safe() -> None:
    try:
        from _internal.nk_common.report_signing import ensure_report_signing_hmac_key, resolve_report_signing_hmac_key_path
        from _internal.nk_common.session_grant_store import ensure_session_grant_hmac_key, resolve_session_grant_hmac_key_path
        from _internal.nk_common.staging_manifest import is_reparse_entry

        _ensure_hmac_key_if_missing(resolve_session_grant_hmac_key_path, ensure_session_grant_hmac_key, is_reparse_entry)
        _ensure_hmac_key_if_missing(resolve_report_signing_hmac_key_path, ensure_report_signing_hmac_key, is_reparse_entry)
    except (ImportError, OSError, ValueError) as exc:
        sys.stderr.write(f"[SESSION-START-KEY-WARN] {exc}\n")


def _extract_shadow_cmd_str(args: argparse.Namespace, payload: Dict[str, Any]) -> str:
    if args.command:
        return str(args.command)
    tool_call, tool_name = _extract_tool_identity(payload)
    tool_args = _extract_args_dict(payload, tool_call)
    for k in _STAGING_CMD_KEYS:
        if isinstance(v := tool_args.get(k), str) and v.strip():
            return v
    if tool_name.lower() in ("send_command_input", "manage_task"):
        if isinstance(v := tool_args.get("Input") or tool_args.get("input"), str) and v.strip():
            return v
    return ""


def _check_shadow_hard_deny_override(args: argparse.Namespace, payload: Dict[str, Any], conv_id: str) -> Optional[Dict[str, Any]]:
    """Valuta gli hard-deny irreversibili (anche su wrapper o path critici) prima di applicare --shadow."""
    if not (cmd_str := _extract_shadow_cmd_str(args, payload)).strip():
        return None
    from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

    proj_root = _resolve_proj_root_path(args.project_root, payload)
    den = check_shell_confidentiality_and_turbo(_deobfuscate_ps_backticks(cmd_str), proj_root, conv_id=conv_id)
    return den if (den is not None and den.get("hard_deny")) else None


def _emit_shadow_write_gate_resp(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], res: Dict[str, Any]) -> int:
    if (hard_override := _check_shadow_hard_deny_override(args, payload, conv_id)) is not None:
        _emit_json(_format_write_gate_output(hard_override, args.native_contract))
        return 0
    if res.get("decision") in ("deny", "ask"):
        _log_shadow_decision(conv_id, "write-gate", args.event, res)
    _emit_json({"decision": "allow"} if args.native_contract else {})
    return 0
