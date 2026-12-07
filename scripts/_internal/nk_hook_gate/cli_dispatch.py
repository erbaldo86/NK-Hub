"""Dispatcher CLI lazy fast-path per HookGateV2 invocato da scripts/nk_hook_gate.py."""

from __future__ import annotations

import importlib
import json
import os
from typing import TYPE_CHECKING, Any, Dict, Optional

from _internal.nk_hook_gate.cli_dispatch_helpers import (  # noqa: F401
    _STAGING_CMD_KEYS,
    _STAGING_FAST_TOOLS,
    _STAGING_SENSITIVE_TOKENS,
    _STAGING_TARGET_KEYS,
    _chain_has_reparse,
    _check_shadow_hard_deny_override,
    _collect_proj_root_candidates,
    _emit_json,
    _emit_shadow_write_gate_resp,
    _ensure_hmac_key_if_missing,
    _extract_shadow_cmd_str,
    _extract_single_staging_target,
    _fast_staging_write_gate_resp,
    _format_write_gate_output,
    _init_session_hmac_keys_safe,
    _is_unsafe_staging_raw_path,
    _is_valid_hmac_key_file,
    _match_candidate_hub_root,
    _resolve_proj_root_path,
    _resolve_verified_staging_lane,
)
from _internal.nk_hook_gate.core_env import _READ_ONLY_TOOLS_SET
from _internal.nk_hook_gate.json_io import (
    _extract_args_dict,
    _extract_tool_identity,
    _has_unsafe_readonly_args,
    _log_shadow_decision,
    _read_fasttrack_streak,
    _read_stdin_payload_ex,
    _resolve_conv_id,
    _update_fasttrack_streak,
    _write_probe_record,
)

if TYPE_CHECKING:
    import argparse
else:
    from types import SimpleNamespace

    argparse = SimpleNamespace(Namespace=Any)

_RO_FAST_PATH_KEYS = (
    "TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path",
    "file_path", "filePath", "SearchPath", "search_path", "searchPath",
    "SearchDirectory", "search_directory", "searchDirectory",
    "DirectoryPath", "directory_path", "directoryPath", "file", "target",
    "Includes", "includes", "Pattern", "pattern", "Glob", "glob",
)
_RO_SENSITIVE_MARKERS = ("gemini", "holdout", "appdata", "nk_holdout", "nk_tracking", "~", "%", "$", "..", "oracle_lock")
_RO_QUERY_HINTS = ("/", "\\", "~", "%", "$", "gemini", "holdout")
_EX06_ENV_KEYS = (
    "NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_GOVERNANCE_HMAC_KEY_PATH",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH",
    "NK_COMMAND_LEDGER_PATH",
)


def __getattr__(name: str) -> Any:
    if name == "_handle_stop_evidence_cli":
        val = getattr(importlib.import_module("_internal.nk_hook_gate.stop_evidence_cli"), name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _ro_exact_dirs() -> tuple[str, ...]:
    out: list[str] = []
    for k in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        if val := os.environ.get(k, "").strip():
            for p in (val, os.path.realpath(val)):
                if (norm := p.replace("\\", "/").lower().rstrip("/")) and norm not in out:
                    out.append(norm)
    return tuple(out)


def _low_path_hits_sensitive(low_s: str, env_prefixes: tuple[str, ...], exact_dirs: tuple[str, ...] = ()) -> bool:
    if any(mk in low_s for mk in _RO_SENSITIVE_MARKERS) or (bool(exact_dirs) and low_s.rstrip("/") in exact_dirs):
        return True
    return bool(env_prefixes) and any(low_s == p or low_s.startswith(p + "/") for p in env_prefixes)


def _ro_str_needs_deep_check(
    raw_val: str, env_prefixes: tuple[str, ...], exact_dirs: tuple[str, ...] = (), raw_root: Optional[str] = None,
) -> bool:
    norm = raw_val.strip().strip("\"'").replace("\\", "/").lower()
    if not norm:
        return False
    if _low_path_hits_sensitive(norm, env_prefixes, exact_dirs):
        return True
    cand = raw_val if os.path.isabs(raw_val) else (os.path.join(raw_root, raw_val) if raw_root else raw_val)
    if os.path.exists(cand) or os.path.islink(cand):
        return _low_path_hits_sensitive(os.path.realpath(cand).replace("\\", "/").lower(), env_prefixes, exact_dirs)
    return False


def _ro_env_prefixes() -> tuple[str, ...]:
    if not (la := os.environ.get("LOCALAPPDATA", "").strip()):
        return ()
    la_low = os.path.realpath(la).replace("\\", "/").lower().rstrip("/")
    return (la_low, f"{la_low}/nk_hub", f"{la_low}/nk_holdout")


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
    if isinstance(raw_root, str) and _ro_str_needs_deep_check(raw_root, ep_tuple, ex_dirs):
        return True
    return any(_ro_val_needs_deep(ro_args.get(k), ep_tuple, ex_dirs, raw_root) for k in _RO_FAST_PATH_KEYS) or _ro_query_needs_deep(ro_args, ep_tuple, ex_dirs, raw_root)


def _eval_ro_deep_resp(tool_name: str, ro_args: Dict[str, Any], args: argparse.Namespace, payload: Dict[str, Any], conv_id: str) -> str:
    if _ro_needs_deep_confidentiality_check(ro_args, args.project_root):
        from _internal.nk_hook_gate.turbo_policy_guard import check_readonly_tool_confidentiality

        if conf_den := check_readonly_tool_confidentiality(tool_name, ro_args, _resolve_proj_root_path(args.project_root, payload), conv_id=conv_id):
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


def _handle_session_start(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any]) -> int:
    """Inizializza integrity anchor, chiavi HMAC S-OMEGA ed emette riepilogo session-start."""
    from _internal.nk_hook_gate.integrity_and_fasttrack import _handle_integrity

    _init_session_hmac_keys_safe()
    fast_res, _fast_code = _handle_integrity(
        conv_id, _resolve_proj_root_path(args.project_root, payload),
        init_mode=True, check_mode=False, use_start_cache=True,
    )
    raw_profile = os.environ.get("NK_MODEL_PROFILE", "generation").strip() or "generation"
    profile_low = raw_profile.lower()
    profile_label = profile_low.capitalize()
    int_status = str(fast_res.get("status", "UNKNOWN"))
    cache_hit = bool(fast_res.get("cache_hit", False))
    if args.native_contract:
        msg_txt = (
            f"[NK-HUB] {profile_label} profile active "
            f"(Fast-Stat: status={int_status}, cache_hit={cache_hit}, profile={profile_low}). "
            "[RULE-00.6] Emit visible L0 Conceptual Mirror in content before ask_question (content_len > 0 mandatory)."
        )
        _emit_json({"injectSteps": [{"systemMessage": {"systemMessage": msg_txt}}]})
    else:
        _emit_json({
            "status": "OK", "profile": profile_low, "pythonutf8": "1",
            "cache_hit": cache_hit, "integrity_status": int_status,
            "fast_stat": {"status": int_status, "cache_hit": cache_hit, "profile": profile_low},
        })
    return 0


def _maybe_release_orch_on_posttooluse(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any]) -> None:
    if args.event != "PostToolUse" or not isinstance(payload, dict) or not payload:
        return
    tool_call, tool_name = _extract_tool_identity(payload)
    if tool_name.strip().lower() != "invoke_subagent":
        return
    tool_args = _extract_args_dict(payload, tool_call)
    t_type = str(tool_args.get("TypeName") or tool_args.get("type_name") or tool_args.get("typename") or "").strip().lower()
    if t_type != "teamwork":
        return
    from _internal.nk_hook_gate.orch_tree_state import release_orch_tree_mode

    try:
        release_orch_tree_mode(_resolve_proj_root_path(args.project_root, payload), expected_mode="R4_TEAMWORK", owner_cid=conv_id or None)
    except (OSError, ValueError):
        return


def _handle_fasttrack_cli(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any]) -> int:
    if args.native_contract and args.event == "PreInvocation":
        streak_val = _read_fasttrack_streak(conv_id)
        if streak_val > 12:
            warn_ft = f"[RULE-01] Fast-Track streak ({streak_val} > 12). Delegate work via invoke_subagent."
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


def _handle_write_gate_cli(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool) -> int:
    malformed_pre = stdin_parse_error or (args.event == "PreToolUse" and not payload and not (args.target or args.command))
    if malformed_pre:
        res: Dict[str, Any] = {"decision": "deny", "reason": "Malformed or empty JSON payload on PreToolUse hook (fail-closed)."}
    else:
        if (fast_ro := _fast_readonly_write_gate_resp(args, payload, conv_id=conv_id)) is not None:
            print(fast_ro)
            return 0
        if (fast_stg := _fast_staging_write_gate_resp(args, payload, conv_id=conv_id)) is not None:
            print(fast_stg)
            return 0
        from _internal.nk_hook_gate.write_gate import _handle_write_gate

        res = _handle_write_gate(payload, _resolve_proj_root_path(args.project_root, payload), args.strict_external, args.target, args.command, args.content, conv_id=conv_id)
    if args.shadow and not res.get("hard_deny"):
        return _emit_shadow_write_gate_resp(args, conv_id, payload, res)
    _emit_json(_format_write_gate_output(res, args.native_contract))
    return 0


def dispatch_hook_cli(args: argparse.Namespace) -> int:
    """Esegue il sottocomando CLI HookGateV2 con caricamento lazy per fast-path < 80ms."""
    skip_stdin = args.subcommand == "integrity" or (
        args.event == "Unknown" and bool(args.target or args.command or args.init or args.check)
    )
    payload, stdin_parse_error = ({}, False) if skip_stdin else _read_stdin_payload_ex()
    conv_id = _resolve_conv_id(args.conversation_id, payload)

    if args.subcommand == "probe" or os.environ.get("NK_HOOK_DEBUG", "0").strip().lower() in ("1", "true", "yes"):
        _write_probe_record(conv_id, args.event, payload)
    if args.subcommand == "probe":
        print("{}")
        return 0
    if args.subcommand == "fasttrack":
        return _handle_fasttrack_cli(args, conv_id, payload)
    if args.subcommand == "write-gate":
        return _handle_write_gate_cli(args, conv_id, payload, stdin_parse_error)
    if args.subcommand == "session-start":
        return _handle_session_start(args, conv_id, payload)
    if args.subcommand == "integrity":
        from _internal.nk_hook_gate.integrity_and_fasttrack import _handle_integrity

        res, code = _handle_integrity(conv_id, _resolve_proj_root_path(args.project_root, payload), args.init, args.check)
        _emit_json(res)
        return code
    if args.subcommand == "stop-evidence":
        from _internal.nk_hook_gate.stop_evidence_cli import _handle_stop_evidence_cli

        return _handle_stop_evidence_cli(args, conv_id, payload, stdin_parse_error)
    print("{}")
    return 0
