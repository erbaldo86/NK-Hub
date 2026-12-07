# -*- coding: utf-8 -*-
"""Dispatcher tipizzato dei 9 tool nk-sovereign-mcp (pure stdlib -S)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.oracle_lock import _is_commit_train_seqlock_writing, verify_governance_lock_hmac  # noqa: F401
from _internal.nk_common.paths import (  # noqa: F401
    is_nk_proget_locale_path, is_nk_proget_online_path, resolve_external_project_root,
)
from _internal.nk_common.session_grant_store import revoke_session_grant, verify_session_grant
from _internal.nk_common.staging_manifest import is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook  # noqa: F401
from _internal.nk_sovereign_mcp.batch_verify_helper import run_batch_verify
from _internal.nk_sovereign_mcp.handlers_core_helpers import (
    _build_queue_init_state,  # noqa: F401
    _check_lane_ops_policy,  # noqa: F401
    _check_single_gov_lock_header,  # noqa: F401
    _collect_lane_input,  # noqa: F401
    _conv_id,
    _dispatch_queue_mutation_step,  # noqa: F401
    _exec_existing_queue_step,  # noqa: F401
    _exec_queue_mutation,
    _is_valid_conv_id,  # noqa: F401
    _lane_id,
    _read_queue_status_safe,
    _require_valid_conv_id,
    _resolve_clamped_max_promotions,  # noqa: F401
    _validate_lane_ops_request,
    _verify_gov_lock_header_if_present,
)
from _internal.nk_sovereign_mcp.handlers_exec import (
    adapt_broker_receipt, build_signed_mcp_receipt, read_ledger_tail, run_sandboxed_cmd, run_token_broker_worker,
)
from _internal.nk_sovereign_mcp.handlers_schema import (
    TOOL_DEFINITIONS,  # noqa: F401
    _HUB_SCRIPTS_DIR,
    _TENSOR_FSM_STEPS,
    _append_opt_flags,
    _cmd_ast_guard,
    _cmd_dast_sandbox,
    _cmd_pytest_isolated,
    _cmd_rsi_convergence,
    _has_raw_reparse,  # noqa: F401
    _py_cmd,
    _resolve_confined_repo_root,
    _validate_verify_args,
)
from _internal.nk_sovereign_mcp.token_broker import TokenBroker

_ORIG_TOKEN_BROKER_EVAL = TokenBroker.evaluate_and_promote


def _cmd_receipt(
    repo_root: Path, tool_name: str, cmd: List[str], conv_id: str, lane_id: str = "", *,
    tier: str = "TIER_A", stdin_text: Optional[str] = None, timeout_sec: float = 120.0, action: str = "",
    cwd: Optional[Path] = None,
) -> Dict[str, Any]:
    res = run_sandboxed_cmd(cmd, repo_root, cwd=cwd, timeout_sec=timeout_sec, stdin_text=stdin_text)
    rc = int(res["exit_code"])
    status = "OK" if rc == 0 else "ERROR"
    reason = "ok" if rc == 0 else (res["stderr"][:200] or f"exit_code_{rc}")
    details: Dict[str, Any] = {"stdout": res["stdout"], "stderr": res["stderr"], "timed_out": res["timed_out"]}
    if action:
        details["action"] = action
    if res["parsed_json"] is not None:
        details["result"] = res["parsed_json"]
    return build_signed_mcp_receipt(repo_root, tool_name=tool_name, status=status, conv_id=conv_id, lane_id=lane_id, tier=tier, exit_code=rc, reason=reason, details=details)


def _handle_preflight_status(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action, lane = str(args.get("action") or "status").strip().lower(), _lane_id(args)
    if action == "grant_status":
        grant_info = verify_session_grant(repo_root, cid) if cid else {"valid": False, "reason": "missing_conv_id"}
        tail_info = read_ledger_tail(repo_root, int(args.get("tail_limit") or 10))
        return build_signed_mcp_receipt(repo_root, tool_name="nk_preflight_status", status="OK", conv_id=cid, lane_id=lane, details={"action": "grant_status", "grant_status": grant_info, "ledger_tail": tail_info})
    if action in ("conflicts", "waves"):
        cmd = _py_cmd(repo_root, "preflight_health_check.py", action, "--root", str(repo_root), "--json")
        if pj := args.get("plans_json"):
            cmd.extend(["--plans-json", pj if isinstance(pj, str) else json.dumps(pj, ensure_ascii=False)])
        return _cmd_receipt(repo_root, "nk_preflight_status", cmd, cid, lane, action=action)
    if action == "status":
        cmd = _py_cmd(repo_root, "preflight_health_check.py", "check", "--check-only", "--root", str(repo_root), "--json")
        return _cmd_receipt(repo_root, "nk_preflight_status", cmd, cid, lane, action="status")
    return build_signed_mcp_receipt(repo_root, tool_name="nk_preflight_status", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_action:{action}")


def _handle_lane_ops(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    step, den, inp_obj, lane = _validate_lane_ops_request(args, repo_root, cid)
    if den is not None:
        return den
    cmd = _py_cmd(repo_root, "tensor_rsi.py", "--step", step, "--root", str(repo_root), "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    raw_sec = args.get("claim_secret") if args.get("claim_secret") is not None else inp_obj.pop("claim_secret", "")
    stdin_sec = str(raw_sec) if (step == "lane-claim" and raw_sec) else ""
    if inp_obj:
        cmd.extend(["--input", json.dumps(inp_obj, ensure_ascii=False)])
    return _cmd_receipt(repo_root, "nk_lane_ops", cmd, cid, lane, stdin_text=stdin_sec or None, action=step)


_VERIFY_CMD_BUILDERS = {"ast_guard": _cmd_ast_guard, "pytest_isolated": _cmd_pytest_isolated, "dast_sandbox": _cmd_dast_sandbox, "rsi_convergence": _cmd_rsi_convergence}


def _dispatch_batch_verify(args: Mapping[str, Any], repo_root: Path, lane: str, cid: str) -> Dict[str, Any]:
    try:
        return run_batch_verify(args, repo_root, lane, cid)
    except (OSError, ValueError) as exc:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_verify_nvme", status="ERROR", conv_id=cid, lane_id=lane, exit_code=1, reason=f"batch_verify_error:{exc}")


def _parse_positive_timeout(args: Mapping[str, Any]) -> Optional[float]:
    raw_to = args.get("timeout_sec") if args.get("timeout_sec") is not None else args.get("timeout")
    if raw_to is None:
        return 240.0
    if isinstance(raw_to, bool):
        return None
    try:
        val = float(raw_to)
    except (TypeError, ValueError):
        return None
    return val if (math.isfinite(val) and val > 0.0) else None


def _handle_verify_nvme(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action, lane = str(args.get("action") or "").strip().lower(), _lane_id(args)
    if (v_err := _validate_verify_args(action, args)) is not None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_verify_nvme", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=v_err)
    if action != "batch_verify" and action not in _VERIFY_CMD_BUILDERS:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_verify_nvme", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_verify_action:{action}")
    eff_to = _parse_positive_timeout(args)
    if eff_to is None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_verify_nvme", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason="invalid_timeout")
    if action == "batch_verify":
        return _dispatch_batch_verify(args, repo_root, lane, cid)
    fn = _VERIFY_CMD_BUILDERS[action]
    eff_cwd = repo_root if action == "ast_guard" else None
    return _cmd_receipt(repo_root, "nk_verify_nvme", fn(args, repo_root, lane), cid, lane, timeout_sec=eff_to, action=action, cwd=eff_cwd)


def _check_promote_gov_locks(repo_root: Path) -> Optional[str]:
    hub_root = _HUB_SCRIPTS_DIR.parent
    gov_err = _verify_gov_lock_header_if_present(repo_root)
    if gov_err is None and hub_root.resolve() != repo_root.resolve() and is_nk_proget_locale_path(repo_root):
        gov_err = _verify_gov_lock_header_if_present(hub_root)
    return gov_err


def _dispatch_token_broker(args: Mapping[str, Any], repo_root: Path, cid: str, lane: str) -> Dict[str, Any]:
    broker_kw = {
        "lane_id": lane or None,
        "milestone": args.get("milestone"),
        "dast_report": args.get("dast_report"),
        "rsi_report": args.get("rsi_report"),
        "dry_run": bool(args.get("dry_run", False)),
        "reason": str(args.get("reason") or "Sovereign Broker Tier B attested promotion"),
        "git_sync": bool(args.get("git_sync", False)),
        "verify_baseline": bool(args.get("verify_baseline", False)),
        "keep_staging": bool(args.get("keep_staging", False)),
    }
    if TokenBroker.evaluate_and_promote is not _ORIG_TOKEN_BROKER_EVAL:
        return TokenBroker.evaluate_and_promote(repo_root, cid, **broker_kw)
    return run_token_broker_worker(repo_root, conv_id=cid, **broker_kw)


def _handle_promote_and_refreeze(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    lane = _lane_id(args)
    if (cid_den := _require_valid_conv_id(cid, "nk_promote_and_refreeze", repo_root, lane, tier="TIER_B")) is not None:
        return cid_den
    if (gov_err := _check_promote_gov_locks(repo_root)) is not None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_promote_and_refreeze", status="DENIED", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=gov_err)
    res = _dispatch_token_broker(args, repo_root, cid, lane)
    return adapt_broker_receipt(repo_root, res, conv_id=cid, lane_id=lane)


def _sanitize_tensor_step_input(raw_inp: Any) -> Optional[str]:
    if raw_inp is None:
        return None
    if isinstance(raw_inp, Mapping):
        cleaned = {k: v for k, v in raw_inp.items() if k != "approved_reduction"}
        return json.dumps(cleaned, ensure_ascii=False)
    raw_str = str(raw_inp)
    try:
        parsed = json.loads(raw_str)
    except ValueError:
        return raw_str
    if isinstance(parsed, dict) and "approved_reduction" in parsed:
        parsed.pop("approved_reduction", None)
        return json.dumps(parsed, ensure_ascii=False)
    return raw_str


def _handle_tensor_rsi_step(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    step, lane = str(args.get("step") or "").strip().lower(), _lane_id(args)
    if step not in _TENSOR_FSM_STEPS:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_tensor_rsi_step", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_tensor_step:{step}")
    if (cid_den := _require_valid_conv_id(cid, "nk_tensor_rsi_step", repo_root, lane, allow_empty=(step == "status"))) is not None:
        return cid_den
    cmd = _py_cmd(repo_root, "tensor_rsi.py", "--step", step, "--root", str(repo_root), "--json")
    _append_opt_flags(cmd, args, (("--ticket", "ticket"),))
    if lane:
        cmd.extend(["--lane-id", lane])
    if (sanitized_inp := _sanitize_tensor_step_input(args.get("input"))) is not None:
        cmd.extend(["--input", sanitized_inp])
    return _cmd_receipt(repo_root, "nk_tensor_rsi_step", cmd, cid, lane, action=step)


def _exec_revoke_grant(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    if (gov_err := _verify_gov_lock_header_if_present(repo_root)) is not None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_session_grant_control", status="DENIED", conv_id=cid, tier="TIER_B", exit_code=1, reason=gov_err)
    res = revoke_session_grant(repo_root, cid, reason=str(args.get("reason") or "mcp_revoked"))
    st = "OK" if res.get("revoked") else "ERROR"
    return build_signed_mcp_receipt(repo_root, tool_name="nk_session_grant_control", status=st, conv_id=cid, tier="TIER_B", exit_code=0 if st == "OK" else 1, reason=str(res.get("reason") or "ok"), details={**res, "action": "revoke"})


def _deny_receipt(
    repo_root: Path, tool_name: str, cid: str, reason: str, lane: str = "", tier: str = "TIER_A",
) -> Dict[str, Any]:
    return build_signed_mcp_receipt(
        repo_root, tool_name=tool_name, status="DENIED", conv_id=cid, lane_id=lane, tier=tier, exit_code=1, reason=reason,
    )


def _handle_session_grant_control(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action = str(args.get("action") or "").strip().lower()
    if action == "issue":
        return _deny_receipt(repo_root, "nk_session_grant_control", cid, "grant_issue_forbidden_in_mcp", tier="TIER_B")
    if action not in ("status", "revoke"):
        return _deny_receipt(repo_root, "nk_session_grant_control", cid, f"unsupported_grant_action:{action}", tier="TIER_B")
    if (cid_den := _require_valid_conv_id(cid, "nk_session_grant_control", repo_root, tier="TIER_B")) is not None:
        return cid_den
    if action == "status":
        res = verify_session_grant(repo_root, cid)
        return build_signed_mcp_receipt(repo_root, tool_name="nk_session_grant_control", status="OK", conv_id=cid, tier="TIER_B", details={"action": "status", "grant_status": res})
    return _exec_revoke_grant(args, repo_root, cid)


def _handle_queue_and_handoff(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action, lane = str(args.get("action") or "").strip().lower(), _lane_id(args)
    if action == "queue_status":
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="OK", conv_id=cid, lane_id=lane, details={**_read_queue_status_safe(repo_root, cid), "action": "queue_status"})
    if action == "handoff_checkpoint":
        cmd = _py_cmd(repo_root, "nk_session_handoff.py", "--auto-checkpoint", "--project-root", str(repo_root), "--json")
        if cid:
            cmd.extend(["--conversation-id", cid])
        if lane:
            cmd.extend(["--lane-id", lane])
        _append_opt_flags(cmd, args, (("--milestone-id", "milestone"), ("--turn", "turn"), ("--gate-status", "gate_status")))
        return _cmd_receipt(repo_root, "nk_queue_and_handoff", cmd, cid, lane, action="handoff_checkpoint")
    if action in ("queue_init", "queue_advance", "queue_pause", "queue_pause_compact", "queue_resume_compact"):
        return _exec_queue_mutation(action, args, repo_root, cid, lane)
    return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_queue_action:{action}")


def _exec_quarantine_or_dryrun(action: str, args: Mapping[str, Any], repo_root: Path, cid: str, lane: str) -> Dict[str, Any]:
    if action == "quarantine" and (cid_den := _require_valid_conv_id(cid, "nk_staging_and_scribe", repo_root, lane, tier="TIER_B")) is not None:
        return cid_den
    flags = ["--quarantine-staging"] if action == "quarantine" else ["--promote-staging", "--dry-run"]
    cmd = _py_cmd(repo_root, "win32_2pc_engine.py", *flags, "--repo-root", str(repo_root))
    if lane:
        cmd.extend(["--lane-id", lane])
    if action == "dry_run_promote":
        _append_opt_flags(cmd, args, (("--milestone", "milestone"),))
    return _cmd_receipt(repo_root, "nk_staging_and_scribe", cmd, cid, lane, tier="TIER_B", action=action)


def _handle_staging_and_scribe(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action, lane = str(args.get("action") or "").strip().lower(), _lane_id(args)
    if action in ("quarantine", "dry_run_promote"):
        return _exec_quarantine_or_dryrun(action, args, repo_root, cid, lane)
    if action == "registry_sync":
        if (cid_den := _require_valid_conv_id(cid, "nk_staging_and_scribe", repo_root, lane)) is not None:
            return cid_den
        try:
            norm_lane = validate_lane_id(lane)
        except ValueError:
            return build_signed_mcp_receipt(repo_root, tool_name="nk_staging_and_scribe", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason="missing_or_invalid_lane_id")
        cmd = _py_cmd(repo_root, "nk_registry_indexer.py", "--sync", "--sync-staging", "--root", str(repo_root), "--lane-id", norm_lane, "--json")
        return _cmd_receipt(repo_root, "nk_staging_and_scribe", cmd, cid, norm_lane, action="registry_sync")
    return build_signed_mcp_receipt(repo_root, tool_name="nk_staging_and_scribe", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_staging_action:{action}")


def _handle_git_push(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    lane = _lane_id(args)
    if (cid_den := _require_valid_conv_id(cid, "nk_git_push", repo_root, lane, tier="TIER_B")) is not None:
        return cid_den
    if (gov_err := _check_promote_gov_locks(repo_root)) is not None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_git_push", status="DENIED", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=gov_err)
    from _internal.nk_sovereign_mcp.git_push_ops import execute_nk_git_push

    return execute_nk_git_push(args, repo_root, cid)


_HANDLERS = {
    "nk_preflight_status": _handle_preflight_status, "nk_lane_ops": _handle_lane_ops,
    "nk_verify_nvme": _handle_verify_nvme, "nk_promote_and_refreeze": _handle_promote_and_refreeze,
    "nk_tensor_rsi_step": _handle_tensor_rsi_step, "nk_session_grant_control": _handle_session_grant_control,
    "nk_queue_and_handoff": _handle_queue_and_handoff, "nk_staging_and_scribe": _handle_staging_and_scribe,
    "nk_git_push": _handle_git_push,
}


def dispatch_tool_call(tool_name: str, arguments: Any, repo_root: Path) -> Dict[str, Any]:
    """Valida e instrada una chiamata MCP ai soli 9 tool sovrani registrati."""
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    cid = _conv_id(args)
    clean_tool = str(tool_name or "").strip()
    handler = _HANDLERS.get(clean_tool)
    if handler is None:
        return _deny_receipt(repo_root, clean_tool or "unknown", cid, f"unknown_tool:{tool_name}")
    eff_root, root_err = _resolve_confined_repo_root(args, repo_root)
    if eff_root is None:
        return _deny_receipt(repo_root, clean_tool, cid, root_err or "unconfined_repo_root")
    return handler(args, eff_root, cid)
