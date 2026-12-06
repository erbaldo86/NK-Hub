# -*- coding: utf-8 -*-
"""Helper di validazione conv_id/gov_lock, policy lane_ops e mutazioni queue per handlers_core (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from _internal.nk_common.oracle_lock import _is_commit_train_seqlock_writing, verify_governance_lock_hmac
from _internal.nk_common.session_grant_store import verify_session_grant
from _internal.nk_common.staging_manifest import is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook
from _internal.nk_sovereign_mcp.handlers_exec import build_signed_mcp_receipt
from _internal.nk_sovereign_mcp.handlers_schema import _CONV_ID_RE, _LANE_OPS_MAP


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


def _check_single_gov_lock_header(lock_p: Path) -> Optional[str]:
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
    hmac_ok, hmac_reason = verify_governance_lock_hmac(data)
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
        err = _check_single_gov_lock_header(lock_p)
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
    from _internal.nk_common.autonomous_queue import read_queue_status
    try:
        return dict(read_queue_status(repo_root, cid or None))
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
    return {
        "schema_version": "v1", "queue_id": str(args.get("queue_id") or f"q_{cid}_{int(time.time())}").strip(),
        "conv_id": cid, "active_wave": str(args.get("active_wave") or "W1").strip(), "status": "RUNNING",
        "pending_lanes": pend, "max_promotions": _resolve_clamped_max_promotions(args, gr), "updated_at": time.time(),
    }


def _exec_existing_queue_step(action: str, args: Mapping[str, Any], repo_root: Path, lane: str) -> Dict[str, Any]:
    from _internal.nk_common.autonomous_queue import (
        advance_queue_lane, pause_queue_compact, pause_queue_tier_c, resume_queue_compact,
    )

    if action == "queue_advance":
        return advance_queue_lane(repo_root, lane, str(args.get("outcome") or "completed"), max_retries=int(args.get("max_retries", 2)), increment_promotion=bool(args.get("increment_promotion", False)))
    if action == "queue_pause_compact":
        return pause_queue_compact(repo_root, reason=str(args.get("reason") or "context_compact_pause"))
    if action == "queue_resume_compact":
        return resume_queue_compact(repo_root)
    return pause_queue_tier_c(repo_root, reason=str(args.get("reason") or "tier_c_approval_required"))


def _dispatch_queue_mutation_step(action: str, args: Mapping[str, Any], repo_root: Path, cid: str, lane: str, gr: Mapping[str, Any]) -> Dict[str, Any]:
    from _internal.nk_common.autonomous_queue import load_queue_state, save_queue_state

    if action == "queue_init":
        q_out = save_queue_state(repo_root, _build_queue_init_state(args, cid, lane, gr))
    elif load_queue_state(repo_root, cid) is None:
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
