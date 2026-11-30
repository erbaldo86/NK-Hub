# -*- coding: utf-8 -*-
"""Dispatcher tipizzato degli 8 tool nk-sovereign-mcp (pure stdlib -S)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.paths import (  # noqa: F401
    is_nk_proget_locale_path, is_nk_proget_online_path, resolve_external_project_root,
)
from _internal.nk_common.session_grant_store import revoke_session_grant, verify_session_grant
from _internal.nk_common.staging_manifest import is_reparse_entry  # noqa: F401
from _internal.nk_sovereign_mcp.handlers_exec import (
    adapt_broker_receipt, build_signed_mcp_receipt, read_ledger_tail, run_sandboxed_cmd,
)
from _internal.nk_sovereign_mcp.handlers_schema import (
    TOOL_DEFINITIONS,  # noqa: F401
    _CONV_ID_RE,
    _HUB_SCRIPTS_DIR,  # noqa: F401
    _LANE_OPS_MAP,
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


def _conv_id(args: Mapping[str, Any]) -> str:
    return str(args.get("conv_id") or args.get("conversation_id") or "").strip()


def _lane_id(args: Mapping[str, Any]) -> str:
    return str(args.get("lane_id") or args.get("parent_lane") or "").strip()


def _is_valid_conv_id(cid: str) -> bool:
    return bool(cid and _CONV_ID_RE.fullmatch(cid) and not cid.lower().startswith("default_"))


def _require_valid_conv_id(
    cid: str, tool_name: str, repo_root: Path, lane: str = "", tier: str = "TIER_A", *, allow_empty: bool = False,
) -> Optional[Dict[str, Any]]:
    if (allow_empty and not cid) or _is_valid_conv_id(cid):
        return None
    return build_signed_mcp_receipt(repo_root, tool_name=tool_name, status="DENIED", conv_id="mcp_anonymous", lane_id=lane, tier=tier, exit_code=1, reason="missing_or_invalid_conv_id")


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
    if action == "conflicts":
        cmd = _py_cmd(repo_root, "preflight_health_check.py", "conflicts", "--root", str(repo_root), "--json")
        if pj := args.get("plans_json"):
            cmd.extend(["--plans-json", pj if isinstance(pj, str) else json.dumps(pj, ensure_ascii=False)])
        return _cmd_receipt(repo_root, "nk_preflight_status", cmd, cid, lane, action="conflicts")
    if action == "status":
        cmd = _py_cmd(repo_root, "preflight_health_check.py", "check", "--check-only", "--root", str(repo_root), "--json")
        return _cmd_receipt(repo_root, "nk_preflight_status", cmd, cid, lane, action="status")
    return build_signed_mcp_receipt(repo_root, tool_name="nk_preflight_status", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_action:{action}")


def _collect_lane_input(args: Mapping[str, Any], cid: str) -> Dict[str, Any]:
    raw_inp = args.get("input")
    inp_obj = dict(raw_inp) if isinstance(raw_inp, Mapping) else {}
    inp_obj.pop("force", None)
    for k in ("owner_cid", "parent_cid", "child_cid", "authorized_cid", "authorized_cids", "declared_write_set", "claim_ttl_sec", "base_repo_seq", "refresh"):
        if k in args and k not in inp_obj:
            inp_obj[k] = args[k]
    if cid and "conversation_id" not in inp_obj and "conv_id" not in inp_obj:
        inp_obj["conversation_id"] = cid
    return inp_obj


def _check_lane_ops_policy(
    args: Mapping[str, Any], repo_root: Path, cid: str, lane: str,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any], str]:
    raw_inp = args.get("input")
    if bool(args.get("force")) or (isinstance(raw_inp, Mapping) and bool(raw_inp.get("force"))):
        return build_signed_mcp_receipt(repo_root, tool_name="nk_lane_ops", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason="force_forbidden_in_mcp"), {}, lane
    inp_obj = _collect_lane_input(args, cid)
    inp_lane = str(inp_obj.get("lane_id") or "").strip()
    if inp_lane and lane and inp_lane != lane:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_lane_ops", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"lane_id_mismatch:{lane}!={inp_lane}"), {}, lane
    return None, inp_obj, (lane or inp_lane)


def _handle_lane_ops(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    raw_op = str(args.get("action") if args.get("action") is not None else args.get("op", "")).strip().lower()
    step, lane = _LANE_OPS_MAP.get(raw_op), _lane_id(args)
    if not step:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_lane_ops", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_lane_op:{raw_op}")
    den, inp_obj, lane = _check_lane_ops_policy(args, repo_root, cid, lane)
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


def _handle_verify_nvme(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action, lane = str(args.get("action") or "").strip().lower(), _lane_id(args)
    fn = _VERIFY_CMD_BUILDERS.get(action)
    if fn is None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_verify_nvme", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_verify_action:{action}")
    if (v_err := _validate_verify_args(action, args)) is not None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_verify_nvme", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=v_err)
    eff_to = float(args.get("timeout_sec") or args.get("timeout") or 240.0)
    eff_cwd = repo_root if action == "ast_guard" else None
    return _cmd_receipt(repo_root, "nk_verify_nvme", fn(args, repo_root, lane), cid, lane, timeout_sec=eff_to, action=action, cwd=eff_cwd)


def _handle_promote_and_refreeze(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    lane = _lane_id(args)
    if (cid_den := _require_valid_conv_id(cid, "nk_promote_and_refreeze", repo_root, lane, tier="TIER_B")) is not None:
        return cid_den
    res = TokenBroker.evaluate_and_promote(
        repo_root, cid, lane_id=lane or None, milestone=args.get("milestone"),
        dast_report=args.get("dast_report"), rsi_report=args.get("rsi_report"), dry_run=bool(args.get("dry_run", False)),
        reason=str(args.get("reason") or "Sovereign Broker Tier B attested promotion"),
        git_sync=bool(args.get("git_sync", False)), verify_baseline=bool(args.get("verify_baseline", False)),
        keep_staging=bool(args.get("keep_staging", False)),
    )
    return adapt_broker_receipt(repo_root, res, conv_id=cid, lane_id=lane)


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
    if (inp := args.get("input")) is not None:
        cmd.extend(["--input", inp if isinstance(inp, str) else json.dumps(inp, ensure_ascii=False)])
    return _cmd_receipt(repo_root, "nk_tensor_rsi_step", cmd, cid, lane, action=step)


def _handle_session_grant_control(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action = str(args.get("action") or "").strip().lower()
    if action == "issue":
        return build_signed_mcp_receipt(repo_root, tool_name="nk_session_grant_control", status="DENIED", conv_id=cid, tier="TIER_B", exit_code=1, reason="grant_issue_forbidden_in_mcp")
    if action not in ("status", "revoke"):
        return build_signed_mcp_receipt(repo_root, tool_name="nk_session_grant_control", status="DENIED", conv_id=cid, tier="TIER_B", exit_code=1, reason=f"unsupported_grant_action:{action}")
    if (cid_den := _require_valid_conv_id(cid, "nk_session_grant_control", repo_root, tier="TIER_B")) is not None:
        return cid_den
    if action == "status":
        res = verify_session_grant(repo_root, cid)
        return build_signed_mcp_receipt(repo_root, tool_name="nk_session_grant_control", status="OK", conv_id=cid, tier="TIER_B", details={"action": "status", "grant_status": res})
    res = revoke_session_grant(repo_root, cid, reason=str(args.get("reason") or "mcp_revoked"))
    st = "OK" if res.get("revoked") else "ERROR"
    return build_signed_mcp_receipt(repo_root, tool_name="nk_session_grant_control", status=st, conv_id=cid, tier="TIER_B", exit_code=0 if st == "OK" else 1, reason=str(res.get("reason") or "ok"), details={**res, "action": "revoke"})


def _read_queue_status_safe(repo_root: Path, cid: str) -> Dict[str, Any]:
    from _internal.nk_common.autonomous_queue import read_queue_status
    try:
        return dict(read_queue_status(repo_root, cid or None))
    except (OSError, ValueError) as exc:
        return {"available": False, "status": "ERROR", "error": str(exc)}


def _resolve_clamped_max_promotions(args: Mapping[str, Any], gr: Mapping[str, Any]) -> int:
    granted_cap = max(1, int(gr.get("max_promotions") or 20))
    req_max = args.get("max_promotions")
    if req_max is None:
        return granted_cap
    if isinstance(req_max, bool) or not isinstance(req_max, int) or req_max < 1:
        raise ValueError(f"max_promotions non valido: {req_max!r}")
    return min(int(req_max), granted_cap)


def _build_queue_init_state(args: Mapping[str, Any], cid: str, lane: str, gr: Mapping[str, Any]) -> Dict[str, Any]:
    raw_p = args.get("pending_lanes")
    pend = [str(x).strip() for x in raw_p if str(x).strip()] if isinstance(raw_p, list) else ([lane] if lane else [])
    return {
        "schema_version": "v1", "queue_id": str(args.get("queue_id") or f"q_{cid}_{int(time.time())}").strip(),
        "conv_id": cid, "active_wave": str(args.get("active_wave") or "W1").strip(), "status": "RUNNING",
        "pending_lanes": pend, "max_promotions": _resolve_clamped_max_promotions(args, gr), "updated_at": time.time(),
    }


def _dispatch_queue_mutation_step(action: str, args: Mapping[str, Any], repo_root: Path, cid: str, lane: str, gr: Mapping[str, Any]) -> Dict[str, Any]:
    from _internal.nk_common.autonomous_queue import advance_queue_lane, load_queue_state, pause_queue_tier_c, save_queue_state

    if action == "queue_init":
        q_out = save_queue_state(repo_root, _build_queue_init_state(args, cid, lane, gr))
    elif load_queue_state(repo_root, cid) is None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="ERROR", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason="queue_missing_or_conv_mismatch")
    elif action == "queue_advance":
        q_out = advance_queue_lane(repo_root, lane, str(args.get("outcome") or "completed"), max_retries=int(args.get("max_retries", 2)), increment_promotion=bool(args.get("increment_promotion", False)))
    else:
        q_out = pause_queue_tier_c(repo_root, reason=str(args.get("reason") or "tier_c_approval_required"))
    return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="OK", conv_id=cid, lane_id=lane, tier="TIER_B", details={"action": action, "queue_state": q_out})


def _exec_queue_mutation(action: str, args: Mapping[str, Any], repo_root: Path, cid: str, lane: str) -> Dict[str, Any]:
    if (cid_den := _require_valid_conv_id(cid, "nk_queue_and_handoff", repo_root, lane, tier="TIER_B")) is not None:
        return cid_den
    gr = verify_session_grant(repo_root, cid)
    if not gr.get("valid"):
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="DENIED", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=f"grant_invalid:{gr.get('reason')}")
    try:
        return _dispatch_queue_mutation_step(action, args, repo_root, cid, lane, gr)
    except (OSError, ValueError, TypeError, TimeoutError) as exc:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="ERROR", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=f"queue_error:{exc}")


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
    if action in ("queue_init", "queue_advance", "queue_pause"):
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


_HANDLERS = {
    "nk_preflight_status": _handle_preflight_status, "nk_lane_ops": _handle_lane_ops,
    "nk_verify_nvme": _handle_verify_nvme, "nk_promote_and_refreeze": _handle_promote_and_refreeze,
    "nk_tensor_rsi_step": _handle_tensor_rsi_step, "nk_session_grant_control": _handle_session_grant_control,
    "nk_queue_and_handoff": _handle_queue_and_handoff, "nk_staging_and_scribe": _handle_staging_and_scribe,
}


def dispatch_tool_call(tool_name: str, arguments: Any, repo_root: Path) -> Dict[str, Any]:
    """Valida e instrada una chiamata MCP ai soli 8 tool sovrani registrati."""
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    cid = _conv_id(args)
    clean_tool = str(tool_name or "").strip()
    handler = _HANDLERS.get(clean_tool)
    if handler is None:
        return build_signed_mcp_receipt(repo_root, tool_name=clean_tool or "unknown", status="DENIED", conv_id=cid, exit_code=1, reason=f"unknown_tool:{tool_name}")
    eff_root, root_err = _resolve_confined_repo_root(args, repo_root)
    if eff_root is None:
        return build_signed_mcp_receipt(repo_root, tool_name=clean_tool, status="DENIED", conv_id=cid, exit_code=1, reason=root_err or "unconfined_repo_root")
    return handler(args, eff_root, cid)
