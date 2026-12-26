# -*- coding: utf-8 -*-
"""Dispatcher CLI lazy fast-path, staging fast-path, root resolution, HMAC e shadow per HookGateV2."""

from __future__ import annotations

import importlib
import json
import os
from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional, Tuple

from _internal.nk_hook_gate import _READ_ONLY_TOOLS_SET, _WORKSPACE_ROOT, _is_safe_conv_id
from _internal.nk_hook_gate.json_io import (
    _extract_args_dict, _extract_tool_identity, _has_unsafe_readonly_args, _is_path_reparse_point,
    _loads_strict_hook_json, _log_shadow_decision, _read_fasttrack_streak, _read_stdin_payload_ex,
    _resolve_conv_id, _update_fasttrack_streak, _write_probe_record,
)


def _strip_verified_hub_repo_rel(raw_path: str, hub_root: Any) -> str:
    clean = str(raw_path or "").replace("\\", "/")
    base = str(hub_root or "").replace("\\", "/").rstrip("/")
    if base and clean.lower().startswith(base.lower() + "/"):
        return clean[len(base) + 1:].lstrip("/")
    return clean.lstrip("./")


if TYPE_CHECKING:
    import argparse
    from pathlib import Path
else:
    from types import SimpleNamespace

    argparse = SimpleNamespace(Namespace=Any)
    Path = Any

_STAGING_FAST_TOOLS = frozenset(("write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"))
_STAGING_TARGET_KEYS = (
    "TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath",
    "NotebookPath", "notebook_path", "file", "target",
)
_STAGING_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_STAGING_SENSITIVE_TOKENS = (
    "nk_genome/plans", "patch_notes.md", "lock.json", "active.json",
    "oracle_holdout", "holdout", "nk proget/online", ".deleted_files.json",
    "nk_hooks", "nk_parallel", "nk_mission_hub",
    ".env", ".key", ".pem", ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "credentials", "nk_secret",
)
_RO_FAST_PATH_KEYS = (
    "TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath",
    "SearchPath", "search_path", "searchPath", "SearchDirectory", "search_directory", "searchDirectory",
    "DirectoryPath", "directory_path", "directoryPath", "file", "target", "Includes", "includes", "Pattern", "pattern", "Glob", "glob",
)
_RO_SENSITIVE_MARKERS = (
    "gemini", "holdout", "appdata", "nk_holdout", "nk_tracking", "~", "%", "$", "..",
    "oracle_lock", "governance_lock", "tensor_rsi_lock", "commit_train", "tensor_sessions",
    ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "credentials", "nk_secret", ".env", ".key", ".pem",
)
_RO_QUERY_HINTS = (
    "/", "\\", "~", "%", "$", "gemini", "holdout",
    ".ssh", ".aws", "governance_lock", "tensor_rsi_lock", ".env",
)
_EX06_ENV_KEYS = (
    "NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_TEST_EX06_ROOT",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH",
)


def __getattr__(name: str) -> Any:
    if name == "_handle_stop_evidence_cli":
        val = getattr(importlib.import_module("_internal.nk_hook_gate.stop_evidence"), name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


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


_STAGING_NESTED_WRITE_KEYS = frozenset(("edits", "files", "targets", "changes", "operations", "patches", "replacementchunks"))


def _collect_proj_root_candidates(payload: Dict[str, Any]) -> list[str]:
    candidates: list[str] = []
    for ws_key in ("workspacePaths", "workspace_paths"):
        ws_paths = payload.get(ws_key)
        if isinstance(ws_paths, (list, tuple)):
            candidates.extend(item.strip() for item in ws_paths if isinstance(item, str) and item.strip())
    for key in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd"):
        if isinstance(val := payload.get(key), str) and val.strip():
            candidates.append(val.strip())
    return candidates


def _clean_raw_root(raw_root: Optional[str]) -> Optional[str]:
    cleaned = raw_root.strip() if isinstance(raw_root, str) else ""
    return cleaned if (cleaned and "\x00" not in cleaned) else None


def _resolve_existing_dir(raw_c: str) -> Optional[Path]:
    from pathlib import Path

    if "\x00" in raw_c:
        return None
    try:
        cand_p = Path(raw_c).resolve()
        return cand_p if cand_p.is_dir() else None
    except (OSError, ValueError):
        return None


def _resolve_cabina_cand_dir(raw_c: str) -> Optional[Path]:
    from pathlib import Path

    real_p = _resolve_existing_dir(raw_c)
    if real_p is None:
        return None
    marker = real_p / ".cabina_control_plane"
    if marker.is_file() and not _is_path_reparse_point(marker):
        return Path(os.path.abspath(raw_c))
    return None


def _find_payload_cabina_root(payload: Optional[Dict[str, Any]]) -> Optional[Path]:
    env_root = os.environ.get("NK_PROJECT_ROOT", "").strip()
    if env_root and (cab_env := _resolve_cabina_cand_dir(env_root)) is not None:
        return cab_env
    if not isinstance(payload, dict):
        return None
    for raw_c in _collect_proj_root_candidates(payload):
        if (cab_p := _resolve_cabina_cand_dir(raw_c)) is not None:
            return cab_p
    return None


def _resolve_cli_or_cabina_root(cleaned_raw: str, payload: Optional[Dict[str, Any]] = None) -> Path:
    from pathlib import Path

    return _resolve_cabina_cand_dir(cleaned_raw) or _find_payload_cabina_root(payload) or Path(cleaned_raw).resolve()


def _resolve_payload_root(payload: Dict[str, Any]) -> Optional[Path]:
    if (cab_p := _find_payload_cabina_root(payload)) is not None:
        return cab_p
    cands = _collect_proj_root_candidates(payload)
    existing_dirs: list[Path] = []
    for raw_c in cands:
        if (cand_p := _resolve_existing_dir(raw_c)) is None:
            continue
        existing_dirs.append(cand_p)
        if (matched := _match_candidate_hub_root(cand_p)) is not None:
            return matched
    return existing_dirs[0] if existing_dirs else None


def _resolve_proj_root_path(raw_root: Optional[str], payload: Optional[Dict[str, Any]] = None) -> Path:
    """Risolve la root effettiva da CLI o da payload JSON preservando path lessicale Cabina."""
    from pathlib import Path

    if (cleaned_raw := _clean_raw_root(raw_root)) is not None:
        return _resolve_cli_or_cabina_root(cleaned_raw, payload)
    if isinstance(payload, dict) and (pay_root := _resolve_payload_root(payload)) is not None:
        return pay_root
    return _find_payload_cabina_root(None) or Path(_WORKSPACE_ROOT)


def _format_write_gate_output(res: Dict[str, Any], native_contract: bool) -> Dict[str, Any]:
    """Normalizza la risposta write-gate secondo il contratto nativo ProtoJSON."""
    if not native_contract:
        return res
    if "decision" not in res:
        return {"decision": "allow"}
    return {"decision": str(res["decision"]), "reason": str(res["reason"])} if res.get("reason") else {"decision": str(res["decision"])}


_STAGING_TARGET_KEY_NORMS = frozenset(("targetfile", "path", "filepath", "absolutepath", "notebookpath", "file"))


def _is_staging_target_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    s = key.strip()
    return s == "target" or s.lower().replace("_", "").replace("-", "") in _STAGING_TARGET_KEY_NORMS


def _has_nested_write_key(tool_args: Dict[str, Any]) -> bool:
    return any(isinstance(k, str) and k.strip().lower().replace("_", "").replace("-", "") in _STAGING_NESTED_WRITE_KEYS for k in tool_args)


def _collect_staging_targets(tool_args: Dict[str, Any]) -> Optional[list[str]]:
    found: list[str] = []
    for key, val in tool_args.items():
        if not _is_staging_target_key(key) or val is None:
            continue
        if not isinstance(val, str) or (val and val != val.strip()):
            return None
        if val:
            found.append(val)
    return found


def _extract_single_staging_target(tool_args: Dict[str, Any]) -> Optional[str]:
    if not isinstance(tool_args, dict) or _has_nested_write_key(tool_args):
        return None
    if any(isinstance(tool_args.get(k), str) and tool_args.get(k, "").strip() for k in _STAGING_CMD_KEYS):
        return None
    found = _collect_staging_targets(tool_args)
    if found is None or len(set(found)) != 1:
        return None
    raw_path = found[0]
    raw_low = raw_path.lower()
    return raw_path if ("/.staging/lanes/" in raw_low or "\\.staging\\lanes\\" in raw_low) else None


def _has_unsafe_stg_seg(norm_low: str) -> bool:
    for raw_p in norm_low.split("/"):
        if not raw_p or raw_p == ".":
            continue
        stripped = raw_p.rstrip(". ")
        if not stripped or stripped in ("..", ".wal"):
            return True
    return False


def _is_unsafe_staging_raw_path(raw_path: str) -> bool:
    if not raw_path or "\x00" in raw_path or raw_path[0] in ("'", '"') or raw_path[-1] in ("'", '"') or raw_path.startswith(("~", "%", "$")):
        return True
    has_drive = len(raw_path) >= 2 and raw_path[0].isalpha() and raw_path[1] == ":"
    if ":" in (raw_path[2:] if has_drive else raw_path):
        return True
    norm_low = raw_path.replace("\\", "/").lower()
    return _has_unsafe_stg_seg(norm_low) or any(tok in norm_low for tok in _STAGING_SENSITIVE_TOKENS)


def _chain_has_reparse(path_str: str) -> bool:
    cur = os.path.normpath(path_str)
    for _ in range(len(cur) + 1):
        if not cur:
            break
        if os.path.lexists(cur) and _is_path_reparse_point(cur):
            return True
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            break
        cur = parent
    return False


def _resolve_verified_staging_lane(cand: str, hub_root: Path) -> Optional[str]:
    from _internal.nk_common.paths import extract_lane_id_from_path, validate_lane_id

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


def _has_active_worker_fence() -> bool:
    """Bail out of staging fast-path when any wf_*.json marker exists."""
    from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
    for hdir in iter_hooks_temp_dir_candidates():
        if _is_path_reparse_point(str(hdir)):
            return True
        if not hdir.is_dir():
            continue
        try:
            if any(e.name.lower().startswith("wf_") and e.name.lower().endswith(".json") for e in os.scandir(hdir)):
                return True
        except OSError:
            return True
    return False


def _should_bail_fast_staging(hub_root: Path, conv_id: str, payload: Optional[Dict[str, Any]] = None) -> bool:
    from _internal.nk_hook_gate.path_safety import _is_cabina_workspace_root
    _ = conv_id
    return _is_cabina_workspace_root(hub_root) or _find_payload_cabina_root(payload) is not None or _has_active_worker_fence()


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
    if _should_bail_fast_staging(hub_root, conv_id, payload):
        return None
    cand = raw_path if os.path.isabs(raw_path) else os.path.join(str(hub_root), raw_path)
    if (lane_id := _resolve_verified_staging_lane(cand, hub_root)) is None:
        return None
    from _internal.nk_common.lane_registry import verify_lane_access

    try:
        ok, code = verify_lane_access(hub_root, lane_id, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        ok, code = False, str(exc)
    res: Dict[str, Any] = {} if ok else {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '.staging/lanes/{lane_id}/' per conversation_id={conv_id!r} ({code})."}
    return json.dumps(_format_write_gate_output(res, args.native_contract), ensure_ascii=True)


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
    cmd_str = _extract_shadow_cmd_str(args, payload)
    proj_root = _resolve_proj_root_path(getattr(args, "project_root", None), payload)
    _ = conv_id
    if not cmd_str.strip():
        return None
    from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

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


def _ro_exact_dirs(*, env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    out: list[str] = []
    eff_env = os.environ if env is None else env
    for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME"):
        if val := (eff_env.get(k) or "").strip():
            for p in (val, os.path.realpath(val)):
                if (norm := p.replace("\\", "/").lower().rstrip("/")) and norm not in out:
                    out.append(norm)
    return tuple(out)


def _low_path_hits_sensitive(low_s: str, env_prefixes: tuple[str, ...], exact_dirs: tuple[str, ...] = ()) -> bool:
    if any(mk in low_s for mk in _RO_SENSITIVE_MARKERS) or (bool(exact_dirs) and low_s.rstrip("/") in exact_dirs) or low_s.rstrip("/").endswith(("/appdata/local", "/.local/share")) or "local/nk_hub" in low_s:
        return True
    return bool(env_prefixes) and any(low_s == p or low_s.startswith(p + "/") for p in env_prefixes)


def _ro_subpath_hits_nk_hub(norm: str, raw_root: Optional[str]) -> bool:
    if not raw_root:
        return False
    root_norm = raw_root.replace("\\", "/").lower().rstrip("/")
    if not norm.startswith(root_norm + "/"):
        return False
    stripped = _strip_verified_hub_repo_rel(norm[len(root_norm) + 1 :], raw_root)
    return "nk_hub" in stripped


def _ro_outside_root(norm: str, raw_root: Optional[str]) -> bool:
    if not raw_root or not os.path.isabs(norm):
        return False
    norm_abs, root_abs = os.path.normpath(norm), os.path.normpath(raw_root.replace("\\", "/").lower())
    return norm_abs != root_abs and not norm_abs.startswith(root_abs.rstrip("/\\") + os.sep)


def _ro_path_has_reparse(raw_val: str, raw_root: Optional[str]) -> bool:
    cleaned = raw_val.strip().strip("\"'")
    if not cleaned:
        return False
    if "\x00" in cleaned:
        return True
    if os.path.isabs(cleaned):
        return _chain_has_reparse(cleaned)
    if not raw_root:
        return True
    return _chain_has_reparse(os.path.join(raw_root, cleaned))


def _ro_str_needs_deep_check(raw_val: str, env_prefixes: tuple[str, ...], exact_dirs: tuple[str, ...] = (), raw_root: Optional[str] = None) -> bool:
    norm = raw_val.strip().strip("\"'").replace("\\", "/").lower()
    if not norm:
        return False
    if _low_path_hits_sensitive(norm, env_prefixes, exact_dirs) or _ro_subpath_hits_nk_hub(norm, raw_root):
        return True
    drive_tail = norm[2:] if (len(norm) >= 2 and norm[0].isalpha() and norm[1] == ":") else norm
    return (":" in drive_tail) or _ro_outside_root(norm, raw_root) or _ro_path_has_reparse(raw_val, raw_root)


def _env_vault_prefixes(key: str, suffix: str = "", *, env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    eff_env = os.environ if env is None else env
    if not (raw := (eff_env.get(key) or "").strip()):
        return ()
    base = os.path.realpath(os.path.join(raw, suffix) if suffix else raw).replace("\\", "/").lower().rstrip("/")
    return (base, f"{base}/nk_hub", f"{base}/nk_holdout")


def _ro_env_prefixes() -> tuple[str, ...]:
    return _env_vault_prefixes("LOCALAPPDATA") + _env_vault_prefixes("XDG_DATA_HOME") + _env_vault_prefixes("HOME", ".local/share")


def _ro_val_needs_deep(val: Any, ep_tuple: tuple[str, ...], exact_dirs: tuple[str, ...] = (), raw_root: Optional[str] = None) -> bool:
    if isinstance(val, str):
        return _ro_str_needs_deep_check(val, ep_tuple, exact_dirs, raw_root)
    return isinstance(val, list) and any(isinstance(x, str) and _ro_str_needs_deep_check(x, ep_tuple, exact_dirs, raw_root) for x in val)


def _ro_query_needs_deep(ro_args: Dict[str, Any], ep_tuple: tuple[str, ...], exact_dirs: tuple[str, ...] = (), raw_root: Optional[str] = None) -> bool:
    for qk in ("Query", "query"):
        qval = ro_args.get(qk)
        if isinstance(qval, str) and any(h in qval.replace("\\", "/").lower() for h in _RO_QUERY_HINTS) and _ro_str_needs_deep_check(qval, ep_tuple, exact_dirs, raw_root):
            return True
    return False


def _ro_needs_deep_confidentiality_check(ro_args: Dict[str, Any], raw_root: Optional[str]) -> bool:
    if any(os.environ.get(k, "").strip() for k in _EX06_ENV_KEYS):
        return True
    ep_tuple, ex_dirs = _ro_env_prefixes(), _ro_exact_dirs()
    if isinstance(raw_root, str):
        root_base = raw_root if os.path.isabs(raw_root) else os.getcwd()
        if _ro_str_needs_deep_check(raw_root, ep_tuple, ex_dirs, root_base):
            return True
    return any(_ro_val_needs_deep(ro_args.get(k), ep_tuple, ex_dirs, raw_root) for k in _RO_FAST_PATH_KEYS) or _ro_query_needs_deep(ro_args, ep_tuple, ex_dirs, raw_root)


def _first_nonempty_list_str(raw: Any) -> Optional[str]:
    if not isinstance(raw, (list, tuple)):
        return None
    return next((item.strip() for item in raw if isinstance(item, str) and item.strip()), None)


def _extract_raw_payload_root(payload: Any) -> Optional[str]:
    if not isinstance(payload, dict):
        return None
    for key in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd"):
        if isinstance(val := payload.get(key), str) and val.strip():
            return val.strip()
    for list_key in ("workspacePaths", "workspace_paths"):
        if item := _first_nonempty_list_str(payload.get(list_key)):
            return item
    return None


def _eval_ro_deep_resp(tool_name: str, ro_args: Dict[str, Any], args: argparse.Namespace, payload: Dict[str, Any], conv_id: str) -> str:
    proj_path = _resolve_proj_root_path(getattr(args, "project_root", None), payload)
    raw_root = getattr(args, "project_root", None) or _extract_raw_payload_root(payload) or str(proj_path)
    if _ro_needs_deep_confidentiality_check(ro_args, raw_root):
        from _internal.nk_hook_gate.turbo_policy_guard import check_readonly_tool_confidentiality

        if conf_den := check_readonly_tool_confidentiality(tool_name, ro_args, proj_path, conv_id=conv_id):
            return json.dumps(_format_write_gate_output(conf_den, args.native_contract), ensure_ascii=True)
    return json.dumps({"decision": "allow"} if args.native_contract else {}, ensure_ascii=True)


def _fast_readonly_write_gate_resp(args: argparse.Namespace, payload: Dict[str, Any], conv_id: str = "") -> Optional[str]:
    if args.shadow or args.target or args.command or args.content:
        return None
    tool_call, tool_name = _extract_tool_identity(payload)
    tool_low = tool_name.lower()
    ro_args = _extract_args_dict(payload, tool_call)
    if tool_low in ("list_resources", "read_resource") or tool_low not in _READ_ONLY_TOOLS_SET or _has_unsafe_readonly_args(ro_args):
        return None
    return _eval_ro_deep_resp(tool_name, ro_args, args, payload, conv_id)


def _handle_session_start(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], *, env: Optional[Mapping[str, str]] = None) -> int:
    """LeanCore v5.1: session-start no-op compatibile."""
    _ = args, conv_id, payload, env
    print("{}")
    return 0


def _maybe_release_orch_on_posttooluse(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any]) -> None:
    _ = args, conv_id, payload
    return


def _handle_fasttrack_cli(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any]) -> int:
    if args.native_contract and args.event == "PreInvocation":
        streak_val = _read_fasttrack_streak(conv_id)
        if streak_val > 32:
            warn_ft = f"[RULE-01] Fast-Track streak ({streak_val} > 32). Delegate work via invoke_subagent."
            if args.shadow:
                _log_shadow_decision(conv_id, "fasttrack", args.event, {"ephemeralMessage": warn_ft})
            _emit_json({"injectSteps": [{"ephemeralMessage": warn_ft}]})
        else:
            print("{}")
        return 0
    _maybe_release_orch_on_posttooluse(args, conv_id, payload)
    res = _update_fasttrack_streak(conv_id, payload)
    if args.native_contract and args.event == "PostToolUse":
        print("{}")
        return 0
    if args.native_contract and res.get("ephemeralMessage"):
        _emit_json({"injectSteps": [{"ephemeralMessage": res["ephemeralMessage"]}]})
        return 0
    _emit_json(res)
    return 0


def _eval_write_gate_cli_res(
    args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool,
) -> Tuple[Optional[str], Dict[str, Any]]:
    is_bad_pay = not isinstance(payload, dict)
    if stdin_parse_error or is_bad_pay or (args.event == "PreToolUse" and not payload and not (args.target or args.command)):
        return None, {
            "decision": "deny",
            "hard_deny": True,
            "reason": "Malformed or empty JSON payload on PreToolUse hook (fail-closed).",
        }
    if (fast_ro := _fast_readonly_write_gate_resp(args, payload, conv_id=conv_id)) is not None:
        return fast_ro, {}
    if (fast_stg := _fast_staging_write_gate_resp(args, payload, conv_id=conv_id)) is not None:
        return fast_stg, {}
    from _internal.nk_hook_gate.write_gate import _handle_write_gate

    proj_root = _resolve_proj_root_path(args.project_root, payload)
    res = _handle_write_gate(payload, proj_root, args.strict_external, args.target, args.command, args.content, conv_id=conv_id)
    return None, res


def _handle_write_gate_cli(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool) -> int:
    native_contract = bool(getattr(args, "native_contract", False))
    try:
        fast_resp, res = _eval_write_gate_cli_res(args, conv_id, payload, stdin_parse_error)
        if fast_resp is not None:
            print(fast_resp)
            return 0
        if args.shadow and not res.get("hard_deny"):
            return _emit_shadow_write_gate_resp(args, conv_id, payload, res)
        _emit_json(_format_write_gate_output(res, native_contract))
        return 0
    except Exception as exc:
        err_res = {
            "decision": "deny",
            "reason": f"Hook internal error (fail-closed): {type(exc).__name__}",
        }
        _emit_json(_format_write_gate_output(err_res, native_contract))
        return 0


def _handle_post_tool_use_dispatch(
    args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool,
) -> int:
    """Gestisce post-tool-use con isolamento rigoroso FI-H1: sempre RC=0 e {} su eccezione."""
    try:
        _maybe_release_orch_on_posttooluse(args, conv_id, payload)
        from _internal.nk_hook_gate.post_tool_advisory import handle_post_tool_use_cli

        proj_root = _resolve_proj_root_path(args.project_root, payload)
        return handle_post_tool_use_cli(payload, stdin_parse_error, proj_root)
    except Exception:
        print("{}")
        return 0


def _handle_pre_invocation_cli(args: argparse.Namespace) -> int:
    _ = args
    print("{}")
    return 0


def _dispatch_payload_subcmd(
    args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool, *, env: Optional[Mapping[str, str]] = None,
) -> int:
    if args.subcommand == "probe":
        print("{}")
        return 0
    if args.subcommand == "post-tool-use":
        return _handle_post_tool_use_dispatch(args, conv_id, payload, stdin_parse_error)
    if args.subcommand == "fasttrack":
        return _handle_fasttrack_cli(args, conv_id, payload)
    if args.subcommand == "write-gate":
        return _handle_write_gate_cli(args, conv_id, payload, stdin_parse_error)
    if args.subcommand == "session-start":
        return _handle_session_start(args, conv_id, payload, env=env)
    if args.subcommand == "browser-loopback":
        from _internal.nk_hook_gate.browser_loopback_state import handle_browser_loopback_cli

        return handle_browser_loopback_cli(args, _resolve_proj_root_path(args.project_root, payload), env=env)
    if args.subcommand in ("integrity", "stop-evidence"):
        print("{}")
        return 0
    print("{}")
    return 0


def _parse_stdin_text_payload(stdin_text: str) -> Tuple[Dict[str, Any], bool]:
    cleaned = stdin_text.lstrip("\ufeff").strip() if stdin_text else ""
    if not cleaned:
        return {}, False
    try:
        parsed = _loads_strict_hook_json(cleaned)
    except (ValueError, TypeError):
        return {}, True
    return (parsed, False) if isinstance(parsed, dict) else ({}, True)


def _resolve_cli_conv_id(cli_id: Optional[str], payload: Dict[str, Any], env: Optional[Mapping[str, str]]) -> str:
    if env is None:
        return _resolve_conv_id(cli_id, payload)
    for raw in (cli_id, payload.get("conversationId"), payload.get("conversation_id"), env.get("NK_CONVERSATION_ID"), env.get("ANTIGRAVITY_CONVERSATION_ID")):
        if _is_safe_conv_id(raw):
            return str(raw)
    return _resolve_conv_id(None, {})


def _emit_dispatch_fallback(args: argparse.Namespace, exc: Exception) -> int:
    """Fallback FI-H1 per eccezioni impreviste nel dispatcher CLI (RC=0)."""
    subcmd = str(getattr(args, "subcommand", "") or "")
    event = str(getattr(args, "event", "") or "")
    if subcmd == "browser-loopback":
        raise exc
    if subcmd == "post-tool-use" or event.lower() == "posttooluse":
        print("{}")
        return 0
    if subcmd == "write-gate" or event.lower() == "pretooluse":
        err_res = {
            "decision": "deny",
            "reason": f"Hook internal error (fail-closed): {type(exc).__name__}",
        }
        _emit_json(_format_write_gate_output(err_res, bool(getattr(args, "native_contract", False))))
        return 0
    print("{}")
    return 0


def _dispatch_hook_cli_inner(
    args: argparse.Namespace, *, stdin_text: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
) -> int:
    if args.subcommand == "pre-invocation":
        return _handle_pre_invocation_cli(args)
    skip_stdin = args.subcommand in ("integrity", "browser-loopback") or (args.event == "Unknown" and bool(args.target or args.command or args.init or args.check))
    if skip_stdin:
        payload, stdin_parse_error = {}, False
    elif stdin_text is not None:
        payload, stdin_parse_error = _parse_stdin_text_payload(stdin_text)
    else:
        payload, stdin_parse_error = _read_stdin_payload_ex()
    conv_id = _resolve_cli_conv_id(args.conversation_id, payload, env)
    eff_env = os.environ if env is None else env
    if args.subcommand == "probe" or eff_env.get("NK_HOOK_DEBUG", "0").strip().lower() in ("1", "true", "yes"):
        _write_probe_record(conv_id, args.event, payload)
    return _dispatch_payload_subcmd(args, conv_id, payload, stdin_parse_error, env=env)


def dispatch_hook_cli(
    args: argparse.Namespace, *, stdin_text: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
) -> int:
    """Esegue il sottocomando CLI HookGateV2 con caricamento lazy per fast-path < 80ms."""
    try:
        return _dispatch_hook_cli_inner(args, stdin_text=stdin_text, env=env)
    except Exception as exc:
        if str(getattr(args, "subcommand", "") or "") == "browser-loopback":
            raise
        return _emit_dispatch_fallback(args, exc)
