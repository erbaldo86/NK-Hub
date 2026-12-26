# -*- coding: utf-8 -*-
# [ROLE]: Lazy fast-path CLI dispatcher, staging root resolution, and HMAC audit for HookGate.
"""
Dispatcher CLI lazy fast-path, staging fast-path, root resolution, HMAC e shadow per HookGateV2.
"""

from __future__ import annotations

import importlib
import json
import os
from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional, Tuple

from _internal.nk_hook_gate import _READ_ONLY_TOOLS_SET, _WORKSPACE_ROOT, _is_safe_conv_id
from _internal.nk_hook_gate.cli_fastpath_helpers import (  # noqa: F401
    _EX06_ENV_KEYS,
    _RO_FAST_PATH_KEYS,
    _RO_QUERY_HINTS,
    _RO_SENSITIVE_MARKERS,
    _STAGING_CMD_KEYS,
    _STAGING_FAST_TOOLS,
    _STAGING_NESTED_WRITE_KEYS,
    _STAGING_SENSITIVE_TOKENS,
    _STAGING_TARGET_KEY_NORMS,
    _STAGING_TARGET_KEYS,
    _chain_has_reparse,
    _clean_raw_root,
    _collect_proj_root_candidates,
    _collect_staging_targets,
    _env_vault_prefixes,
    _extract_raw_payload_root,
    _extract_single_staging_target,
    _find_payload_cabina_root,
    _first_nonempty_list_str,
    _format_write_gate_output,
    _has_active_worker_fence,
    _has_nested_write_key,
    _has_unsafe_stg_seg,
    _is_staging_target_key,
    _is_unsafe_staging_raw_path,
    _low_path_hits_sensitive,
    _match_candidate_hub_root,
    _resolve_cabina_cand_dir,
    _resolve_cli_or_cabina_root,
    _resolve_existing_dir,
    _resolve_payload_root,
    _resolve_verified_staging_lane,
    _ro_env_prefixes,
    _ro_exact_dirs,
    _ro_needs_deep_confidentiality_check,
    _ro_outside_root,
    _ro_path_has_reparse,
    _ro_query_needs_deep,
    _ro_str_needs_deep_check,
    _ro_subpath_hits_nk_hub,
    _ro_val_needs_deep,
    _should_bail_fast_staging,
    _strip_verified_hub_repo_rel,
)
from _internal.nk_hook_gate.json_io import (
    _extract_args_dict,
    _extract_tool_identity,
    _has_unsafe_readonly_args,
    _is_path_reparse_point,  # noqa: F401
    _loads_strict_hook_json,
    _log_shadow_decision,
    _read_fasttrack_streak,
    _read_stdin_payload_ex,
    _resolve_conv_id,
    _update_fasttrack_streak,
    _write_probe_record,
)

if TYPE_CHECKING:
    import argparse
    from pathlib import Path
else:
    from types import SimpleNamespace

    argparse = SimpleNamespace(Namespace=Any)
    Path = Any


def __getattr__(name: str) -> Any:
    if name == "_handle_stop_evidence_cli":
        val = getattr(importlib.import_module("_internal.nk_hook_gate.stop_evidence"), name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _emit_json(payload_obj: Any) -> None:
    """Serializza su stdout un payload JSON ASCII in singola riga."""
    print(json.dumps(payload_obj, ensure_ascii=True))


def _resolve_proj_root_path(
    raw_root: Optional[str], payload: Optional[Dict[str, Any]] = None
) -> Path:
    """Risolve la root effettiva da CLI o da payload JSON preservando path lessicale Cabina."""
    from pathlib import Path

    if (cleaned_raw := _clean_raw_root(raw_root)) is not None:
        return _resolve_cli_or_cabina_root(cleaned_raw, payload)
    if isinstance(payload, dict) and (pay_root := _resolve_payload_root(payload)) is not None:
        return pay_root
    return _find_payload_cabina_root(None) or Path(_WORKSPACE_ROOT)


def _fast_staging_write_gate_resp(
    args: argparse.Namespace, payload: Dict[str, Any], conv_id: str = ""
) -> Optional[str]:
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
    res: Dict[str, Any] = (
        {}
        if ok
        else {
            "decision": "deny",
            "reason_code": "LANE_OWNERSHIP_DENIED",
            "reason": (
                f"Accesso negato alla lane '.staging/lanes/{lane_id}/' "
                f"per conversation_id={conv_id!r} ({code})."
            ),
        }
    )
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


def _check_shadow_hard_deny_override(
    args: argparse.Namespace, payload: Dict[str, Any], conv_id: str
) -> Optional[Dict[str, Any]]:
    """Valuta gli hard-deny irreversibili (anche su wrapper o path critici) prima di applicare
    --shadow.
    """
    cmd_str = _extract_shadow_cmd_str(args, payload)
    proj_root = _resolve_proj_root_path(getattr(args, "project_root", None), payload)
    _ = conv_id
    if not cmd_str.strip():
        return None
    from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

    den = check_shell_confidentiality_and_turbo(
        _deobfuscate_ps_backticks(cmd_str), proj_root, conv_id=conv_id
    )
    return den if (den is not None and den.get("hard_deny")) else None


def _emit_shadow_write_gate_resp(
    args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], res: Dict[str, Any]
) -> int:
    if (hard_override := _check_shadow_hard_deny_override(args, payload, conv_id)) is not None:
        _emit_json(_format_write_gate_output(hard_override, args.native_contract))
        return 0
    if res.get("decision") in ("deny", "ask"):
        _log_shadow_decision(conv_id, "write-gate", args.event, res)
    _emit_json({"decision": "allow"} if args.native_contract else {})
    return 0


def _eval_ro_deep_resp(
    tool_name: str,
    ro_args: Dict[str, Any],
    args: argparse.Namespace,
    payload: Dict[str, Any],
    conv_id: str,
) -> str:
    proj_path = _resolve_proj_root_path(getattr(args, "project_root", None), payload)
    raw_root = (
        getattr(args, "project_root", None) or _extract_raw_payload_root(payload) or str(proj_path)
    )
    if _ro_needs_deep_confidentiality_check(ro_args, raw_root):
        from _internal.nk_hook_gate.turbo_policy_guard import check_readonly_tool_confidentiality

        if conf_den := check_readonly_tool_confidentiality(
            tool_name, ro_args, proj_path, conv_id=conv_id
        ):
            return json.dumps(
                _format_write_gate_output(conf_den, args.native_contract), ensure_ascii=True
            )
    return json.dumps({"decision": "allow"} if args.native_contract else {}, ensure_ascii=True)


def _fast_readonly_write_gate_resp(
    args: argparse.Namespace, payload: Dict[str, Any], conv_id: str = ""
) -> Optional[str]:
    if args.shadow or args.target or args.command or args.content:
        return None
    tool_call, tool_name = _extract_tool_identity(payload)
    tool_low = tool_name.lower()
    ro_args = _extract_args_dict(payload, tool_call)
    if (
        tool_low in ("list_resources", "read_resource")
        or tool_low not in _READ_ONLY_TOOLS_SET
        or _has_unsafe_readonly_args(ro_args)
    ):
        return None
    return _eval_ro_deep_resp(tool_name, ro_args, args, payload, conv_id)


def _handle_session_start(
    args: argparse.Namespace,
    conv_id: str,
    payload: Dict[str, Any],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    """LeanCore v5.1: session-start no-op compatibile."""
    _ = args, conv_id, payload, env
    print("{}")
    return 0


def _maybe_release_orch_on_posttooluse(
    args: argparse.Namespace, conv_id: str, payload: Dict[str, Any]
) -> None:
    _ = args, conv_id, payload
    return


def _handle_fasttrack_cli(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any]) -> int:
    if args.native_contract and args.event == "PreInvocation":
        streak_val = _read_fasttrack_streak(conv_id)
        if streak_val > 32:
            warn_ft = (
                f"[RULE-01] Fast-Track streak ({streak_val} > 32). "
                "Delegate work via invoke_subagent."
            )
            if args.shadow:
                _log_shadow_decision(
                    conv_id, "fasttrack", args.event, {"ephemeralMessage": warn_ft}
                )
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
    args: argparse.Namespace,
    conv_id: str,
    payload: Dict[str, Any],
    stdin_parse_error: bool,
) -> Tuple[Optional[str], Dict[str, Any]]:
    is_bad_pay = not isinstance(payload, dict)
    if (
        stdin_parse_error
        or is_bad_pay
        or (args.event == "PreToolUse" and not payload and not (args.target or args.command))
    ):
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
    res = _handle_write_gate(
        payload,
        proj_root,
        args.strict_external,
        args.target,
        args.command,
        args.content,
        conv_id=conv_id,
    )
    return None, res


def _handle_write_gate_cli(
    args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool
) -> int:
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
    args: argparse.Namespace,
    conv_id: str,
    payload: Dict[str, Any],
    stdin_parse_error: bool,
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
    args: argparse.Namespace,
    conv_id: str,
    payload: Dict[str, Any],
    stdin_parse_error: bool,
    *,
    env: Optional[Mapping[str, str]] = None,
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

        return handle_browser_loopback_cli(
            args, _resolve_proj_root_path(args.project_root, payload), env=env
        )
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


def _resolve_cli_conv_id(
    cli_id: Optional[str], payload: Dict[str, Any], env: Optional[Mapping[str, str]]
) -> str:
    if env is None:
        return _resolve_conv_id(cli_id, payload)
    for raw in (
        cli_id,
        payload.get("conversationId"),
        payload.get("conversation_id"),
        env.get("NK_CONVERSATION_ID"),
        env.get("ANTIGRAVITY_CONVERSATION_ID"),
    ):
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
        _emit_json(
            _format_write_gate_output(err_res, bool(getattr(args, "native_contract", False)))
        )
        return 0
    print("{}")
    return 0


def _dispatch_hook_cli_inner(
    args: argparse.Namespace,
    *,
    stdin_text: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    if args.subcommand == "pre-invocation":
        return _handle_pre_invocation_cli(args)
    skip_stdin = args.subcommand in ("integrity", "browser-loopback") or (
        args.event == "Unknown" and bool(args.target or args.command or args.init or args.check)
    )
    if skip_stdin:
        payload, stdin_parse_error = {}, False
    elif stdin_text is not None:
        payload, stdin_parse_error = _parse_stdin_text_payload(stdin_text)
    else:
        payload, stdin_parse_error = _read_stdin_payload_ex()
    conv_id = _resolve_cli_conv_id(args.conversation_id, payload, env)
    eff_env = os.environ if env is None else env
    if args.subcommand == "probe" or eff_env.get("NK_HOOK_DEBUG", "0").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        _write_probe_record(conv_id, args.event, payload)
    return _dispatch_payload_subcmd(args, conv_id, payload, stdin_parse_error, env=env)


def dispatch_hook_cli(
    args: argparse.Namespace,
    *,
    stdin_text: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    """Esegue il sottocomando CLI HookGateV2 con caricamento lazy per fast-path < 80ms."""
    try:
        return _dispatch_hook_cli_inner(args, stdin_text=stdin_text, env=env)
    except Exception as exc:
        if str(getattr(args, "subcommand", "") or "") == "browser-loopback":
            raise
        return _emit_dispatch_fallback(args, exc)


__all__ = [
    "dispatch_hook_cli",
]
