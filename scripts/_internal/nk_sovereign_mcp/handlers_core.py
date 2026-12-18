# -*- coding: utf-8 -*-
"""Dispatcher tipizzato dei 9 tool nk-sovereign-mcp, validazione conv_id/gov_lock, lane_ops e queue (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook
from _internal.nk_common.oracle_lock import _is_commit_train_seqlock_writing, verify_governance_lock_seal
from _internal.nk_common.paths import (  # noqa: F401
    is_nk_proget_locale_path, is_nk_proget_online_path, resolve_external_project_root, validate_lane_id,
)
from _internal.nk_common.session_grant_store import revoke_session_grant, verify_session_grant
from _internal.nk_sovereign_mcp import run_batch_verify
from _internal.nk_sovereign_mcp.handlers_exec import (
    adapt_broker_receipt, build_signed_mcp_receipt, read_ledger_tail, run_sandboxed_cmd, run_token_broker_worker,
)
from _internal.nk_sovereign_mcp.rpc_transport import (
    TOOL_DEFINITIONS,  # noqa: F401
    _CONV_ID_RE,
    _HUB_SCRIPTS_DIR,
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

_ORIG_TOKEN_BROKER_EVAL = TokenBroker.evaluate_and_promote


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
    return build_signed_mcp_receipt(
        repo_root, tool_name=tool_name, status="DENIED", conv_id="mcp_anonymous",
        lane_id=lane, tier=tier, exit_code=1, reason="missing_or_invalid_conv_id",
    )


def _check_single_gov_lock_header(lock_p: Path, root: Optional[Path] = None) -> Optional[str]:
    try:
        data = json.loads(lock_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return f"governance_lock_corrupt:{exc}"
    files_map = data.get("files") if isinstance(data, dict) else None
    comb = data.get("combined_sha256") if isinstance(data, dict) else None
    if not isinstance(files_map, dict) or not files_map or not is_valid_sha256_hex(comb):
        return "governance_lock_invalid_schema"
    exp_comb = hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(str(comb).lower(), exp_comb):
        return "governance_lock_combined_sha256_mismatch"
    eff_root = root if root is not None else lock_p.parent.parent
    hmac_ok, hmac_reason = verify_governance_lock_seal(eff_root, data, lock_p, require_seal=True)
    return None if hmac_ok else f"governance_lock_hmac_invalid:{hmac_reason}"


def _verify_gov_lock_header_if_present(root: Path) -> Optional[str]:
    lock_p = root / "nk_tracking" / "governance_lock.json"
    if is_reparse_entry(lock_p.parent) or is_reparse_entry(lock_p):
        return "governance_lock_reparse"
    if not lock_p.is_file():
        return None
    err: Optional[str] = None
    for attempt in range(4):
        if attempt < 3 and _is_commit_train_seqlock_writing(root):
            time.sleep(0.05)
            continue
        err = _check_single_gov_lock_header(lock_p, root)
        if err is None or attempt >= 3 or not _is_commit_train_seqlock_writing(root):
            return err
        time.sleep(0.05)
    return err


def _collect_lane_input(args: Mapping[str, Any], cid: str) -> Dict[str, Any]:
    raw_inp = args.get("input")
    inp_obj = dict(raw_inp) if isinstance(raw_inp, Mapping) else {}
    inp_obj.pop("force", None)
    for k in ("owner_cid", "parent_cid", "child_cid", "authorized_cid", "authorized_cids", "declared_write_set", "claim_ttl_sec", "lease_ttl_sec", "base_repo_seq", "refresh"):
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


def _validate_lane_ops_request(
    args: Mapping[str, Any], repo_root: Path, cid: str,
) -> Tuple[str, Optional[Dict[str, Any]], Dict[str, Any], str]:
    raw_op = str(args.get("action") if args.get("action") is not None else args.get("op", "")).strip().lower()
    step, lane = _LANE_OPS_MAP.get(raw_op), _lane_id(args)
    if not step:
        return "", build_signed_mcp_receipt(repo_root, tool_name="nk_lane_ops", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_lane_op:{raw_op}"), {}, lane
    if step != "lane-list" and (cid_den := _require_valid_conv_id(cid, "nk_lane_ops", repo_root, lane)) is not None:
        return "", cid_den, {}, lane
    den, inp_obj, lane = _check_lane_ops_policy(args, repo_root, cid, lane)
    return step, den, inp_obj, lane


def _read_queue_status_safe(repo_root: Path, cid: str) -> Dict[str, Any]:
    from _internal.nk_common.oracle_lock import is_stop_queue_requested, read_queue_status
    try:
        st = dict(read_queue_status(repo_root, cid or None))
        st["stop_queue_requested"] = is_stop_queue_requested(repo_root)
        return st
    except (OSError, ValueError) as exc:
        return {"available": False, "status": "ERROR", "error": str(exc)}


def _resolve_clamped_max_promotions(args: Mapping[str, Any], gr: Mapping[str, Any]) -> int:
    granted_cap = max(1, int(gr.get("max_promotions") or 100))
    req_max = args.get("max_promotions")
    if req_max is None:
        return granted_cap
    if isinstance(req_max, bool) or not isinstance(req_max, int) or req_max < 1:
        raise ValueError(f"max_promotions non valido: {req_max!r}")
    return min(int(req_max), granted_cap)


def _build_queue_init_state(args: Mapping[str, Any], cid: str, lane: str, gr: Mapping[str, Any]) -> Dict[str, Any]:
    raw_p = args.get("pending_lanes")
    pend = [str(x).strip() for x in raw_p if str(x).strip()] if isinstance(raw_p, list) else ([lane] if lane else [])
    raw_jobs = args.get("jobs")
    sv = str(args.get("schema_version") or ("v2" if raw_jobs else "v1")).strip().lower()
    st: Dict[str, Any] = {
        "schema_version": sv, "queue_id": str(args.get("queue_id") or f"q_{cid}_{int(time.time())}").strip(),
        "conv_id": cid, "active_wave": str(args.get("active_wave") or "W1").strip(), "status": "RUNNING",
        "pending_lanes": pend, "max_promotions": _resolve_clamped_max_promotions(args, gr), "updated_at": time.time(),
    }
    if sv == "v2" or isinstance(raw_jobs, list):
        st["mode"] = str(args.get("mode") or "AUTO").strip().upper()
        st["job_timeout_s"] = int(args.get("job_timeout_s") or 900)
        if args.get("branch"):
            st["branch"] = str(args["branch"]).strip()
        if isinstance(raw_jobs, list):
            st["jobs"] = list(raw_jobs)
            if not pend and "pending_lanes" not in args:
                del st["pending_lanes"]
    return st


def _exec_existing_queue_step(action: str, args: Mapping[str, Any], repo_root: Path, lane: str) -> Dict[str, Any]:
    from _internal.nk_common.oracle_lock import (
        advance_queue_lane, archive_queue_state, clear_stop_queue_sentinel, pause_queue_compact,
        pause_queue_tier_c, resume_queue, resume_queue_compact, stop_queue,
    )

    if action == "queue_advance":
        return advance_queue_lane(
            repo_root, lane, str(args.get("outcome") or "completed"),
            max_retries=int(args.get("max_retries", 2)),
            increment_promotion=bool(args.get("increment_promotion", False)),
            auto_archive=bool(args.get("auto_archive", False)),
        )
    if action == "queue_pause_compact":
        return pause_queue_compact(repo_root, reason=str(args.get("reason") or "context_compact_pause"))
    if action == "queue_resume_compact":
        return resume_queue_compact(repo_root)
    if action == "queue_resume":
        return resume_queue(repo_root, lane_id=lane or None, skip_lane=bool(args.get("skip_lane", False)))
    if action == "queue_stop":
        return stop_queue(repo_root, reason=str(args.get("reason") or "stop_queue_mcp"))
    if action == "queue_clear_stop":
        return {"cleared": clear_stop_queue_sentinel(repo_root)}
    if action == "queue_archive":
        arch_p = archive_queue_state(repo_root)
        return {"archived": arch_p is not None, "archive_path": str(arch_p) if arch_p else ""}
    return pause_queue_tier_c(repo_root, reason=str(args.get("reason") or "tier_c_approval_required"))


def _dispatch_queue_mutation_step(action: str, args: Mapping[str, Any], repo_root: Path, cid: str, lane: str, gr: Mapping[str, Any]) -> Dict[str, Any]:
    from _internal.nk_common.oracle_lock import load_queue_state, save_queue_state

    if action == "queue_init":
        q_out = save_queue_state(repo_root, _build_queue_init_state(args, cid, lane, gr))
    elif action not in ("queue_stop", "queue_clear_stop") and load_queue_state(repo_root, cid) is None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="ERROR", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason="queue_missing_or_conv_mismatch")
    else:
        q_out = _exec_existing_queue_step(action, args, repo_root, lane)
    return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="OK", conv_id=cid, lane_id=lane, tier="TIER_B", details={"action": action, "queue_state": q_out})


def _exec_queue_mutation(action: str, args: Mapping[str, Any], repo_root: Path, cid: str, lane: str) -> Dict[str, Any]:
    if (cid_den := _require_valid_conv_id(cid, "nk_queue_and_handoff", repo_root, lane, tier="TIER_B")) is not None:
        return cid_den
    if (gov_err := _verify_gov_lock_header_if_present(repo_root)) is not None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="DENIED", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=gov_err)
    gr = verify_session_grant(repo_root, cid)
    if not gr.get("valid"):
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="DENIED", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=f"grant_invalid:{gr.get('reason')}")
    try:
        return _dispatch_queue_mutation_step(action, args, repo_root, cid, lane, gr)
    except (OSError, ValueError, TypeError, TimeoutError) as exc:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_queue_and_handoff", status="ERROR", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=f"queue_error:{exc}")


_UNVERIFIED_RECEIPT_STATUSES = frozenset(("PASS_WITH_UNVERIFIED", "UNVERIFIED", "TOOL_MISSING"))
_UNVERIFIED_SUBREPORT_KEYS = ("appsec", "frontend", "browser_e2e", "polyglot_lint")


def _extract_direct_unverified_labels(node: Mapping[str, Any], default_label: str) -> List[str]:
    raw_unv = node.get("unverified_probes")
    if isinstance(raw_unv, (list, tuple)):
        explicit = [str(item).strip() for item in raw_unv if str(item or "").strip()]
        if explicit:
            return explicit
    st = str(node.get("verdict") or node.get("status") or "").strip().upper()
    null_pass = "passed" in node and node.get("passed") is None and st not in ("FAIL", "FAILED", "ERROR", "DENIED")
    return [default_label] if (node.get("has_unverified_evidence") is True or st in _UNVERIFIED_RECEIPT_STATUSES or null_pass) else []


def _collect_unverified_node(node: Any, probes_out: List[str], default_label: str) -> None:
    if not isinstance(node, Mapping):
        return
    probes_out.extend(_extract_direct_unverified_labels(node, default_label))
    for sk in _UNVERIFIED_SUBREPORT_KEYS:
        if isinstance(node.get(sk), Mapping):
            _collect_unverified_node(node[sk], probes_out, sk)
    if isinstance(sub_rep := node.get("sub_reports"), Mapping):
        for sk, sv in sub_rep.items():
            _collect_unverified_node(sv, probes_out, str(sk))


def _extract_unverified_info(parsed: Any) -> Tuple[bool, List[str]]:
    probes_raw: List[str] = []
    _collect_unverified_node(parsed, probes_raw, "result")
    dedup = list(dict.fromkeys(found := probes_raw))
    return bool(dedup), dedup


def _attach_unverified_receipt_details(details: Dict[str, Any], parsed: Any) -> None:
    if parsed is None:
        return
    details["result"] = parsed
    has_unv, unv_probes = _extract_unverified_info(parsed)
    if has_unv:
        details["has_unverified_evidence"], details["unverified_probes"] = True, unv_probes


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
    _attach_unverified_receipt_details(details, res["parsed_json"])
    return build_signed_mcp_receipt(repo_root, tool_name=tool_name, status=status, conv_id=conv_id, lane_id=lane_id, tier=tier, exit_code=rc, reason=reason, details=details)


def _parse_tail_limit(raw_val: Any) -> Optional[int]:
    if raw_val is None:
        return 10
    if isinstance(raw_val, bool):
        return None
    try:
        val = int(raw_val)
    except (ValueError, TypeError):
        return None
    return val if 1 <= val <= 1000 else None


def _handle_preflight_status(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action, lane = str(args.get("action") or "status").strip().lower(), _lane_id(args)
    if action == "grant_status":
        tail_limit = _parse_tail_limit(args.get("tail_limit"))
        if tail_limit is None:
            return build_signed_mcp_receipt(repo_root, tool_name="nk_preflight_status", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason="invalid_tail_limit")
        grant_info = verify_session_grant(repo_root, cid) if cid else {"valid": False, "reason": "missing_conv_id"}
        tail_info = read_ledger_tail(repo_root, tail_limit)
        return build_signed_mcp_receipt(repo_root, tool_name="nk_preflight_status", status="OK", conv_id=cid, lane_id=lane, details={"action": "grant_status", "grant_status": grant_info, "ledger_tail": tail_info})
    if action in ("conflicts", "waves"):
        cmd = _py_cmd(repo_root, "nk_session_bootstrap.py", "--preflight", action, "--root", str(repo_root), "--json")
        if pj := args.get("plans_json"):
            cmd.extend(["--plans-json", pj if isinstance(pj, str) else json.dumps(pj, ensure_ascii=False)])
        return _cmd_receipt(repo_root, "nk_preflight_status", cmd, cid, lane, action=action)
    if action == "status":
        cmd = _py_cmd(repo_root, "nk_session_bootstrap.py", "--preflight", "check", "--check-only", "--root", str(repo_root), "--json")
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


def _inject_conv_id_if_missing(payload: Dict[str, Any], conv_id: str) -> Dict[str, Any]:
    if conv_id and not (str(payload.get("conv_id") or "").strip() or str(payload.get("conversation_id") or "").strip()):
        payload["conv_id"] = conv_id
    return payload


def _sanitize_tensor_step_input(raw_inp: Any, *, conv_id: str = "", step: str = "") -> Optional[str]:
    eff_cid = conv_id if step == "intake" else ""
    if raw_inp is None:
        return json.dumps({"conv_id": eff_cid}, ensure_ascii=False) if eff_cid else None
    if isinstance(raw_inp, Mapping):
        cleaned = _inject_conv_id_if_missing({k: v for k, v in raw_inp.items() if k != "approved_reduction"}, eff_cid)
        return json.dumps(cleaned, ensure_ascii=False)
    raw_str = str(raw_inp)
    try:
        parsed = json.loads(raw_str)
    except ValueError:
        return raw_str
    if isinstance(parsed, dict):
        parsed.pop("approved_reduction", None)
        _inject_conv_id_if_missing(parsed, eff_cid)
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
    if (sanitized_inp := _sanitize_tensor_step_input(args.get("input"), conv_id=cid, step=step)) is not None:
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
    if action in (
        "queue_init", "queue_advance", "queue_pause", "queue_pause_compact",
        "queue_resume_compact", "queue_resume", "queue_stop", "queue_clear_stop", "queue_archive",
    ):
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


def _parse_registry_sync_flag(args: Mapping[str, Any]) -> Tuple[Optional[bool], Optional[str]]:
    raw = args.get("sync_staging")
    if raw is None:
        return True, None
    return (raw, None) if isinstance(raw, bool) else (None, "invalid_sync_staging")


def _handle_staging_and_scribe(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    action, lane = str(args.get("action") or "").strip().lower(), _lane_id(args)
    if action in ("quarantine", "dry_run_promote"):
        return _exec_quarantine_or_dryrun(action, args, repo_root, cid, lane)
    if action == "registry_sync":
        if (cid_den := _require_valid_conv_id(cid, "nk_staging_and_scribe", repo_root, lane)) is not None:
            return cid_den
        use_sync, sync_err = _parse_registry_sync_flag(args)
        if sync_err is not None:
            return build_signed_mcp_receipt(repo_root, tool_name="nk_staging_and_scribe", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=sync_err)
        try:
            norm_lane = validate_lane_id(lane)
        except ValueError:
            return build_signed_mcp_receipt(repo_root, tool_name="nk_staging_and_scribe", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason="missing_or_invalid_lane_id")
        sync_flag = ("--sync-staging",) if use_sync else ()
        cmd = _py_cmd(repo_root, "nk_session_handoff.py", "--sync-registry", *sync_flag, "--root", str(repo_root), "--lane-id", norm_lane, "--json")
        return _cmd_receipt(repo_root, "nk_staging_and_scribe", cmd, cid, norm_lane, action="registry_sync")
    return build_signed_mcp_receipt(repo_root, tool_name="nk_staging_and_scribe", status="DENIED", conv_id=cid, lane_id=lane, exit_code=1, reason=f"unsupported_staging_action:{action}")


def _handle_git_push(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    lane = _lane_id(args)
    if (cid_den := _require_valid_conv_id(cid, "nk_git_push", repo_root, lane, tier="TIER_B")) is not None:
        return cid_den
    if (gov_err := _check_promote_gov_locks(repo_root)) is not None:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_git_push", status="DENIED", conv_id=cid, lane_id=lane, tier="TIER_B", exit_code=1, reason=gov_err)
    from _internal.nk_sovereign_mcp import execute_nk_git_push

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
