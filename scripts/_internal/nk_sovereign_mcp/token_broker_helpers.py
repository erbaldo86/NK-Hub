# -*- coding: utf-8 -*-
"""Helper pura stdlib (-S) per env/cmd/payload, CAS/TOCTOU lock, quota e receipt del TokenBroker."""

from __future__ import annotations

import hmac
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import append_ledger_entry
from _internal.nk_common.commit_train_store import has_commit_train_store, read_commit_train_head
from _internal.nk_common.report_signing import sign_report_payload
from _internal.nk_common.session_grant_store import consume_grant_promotion, verify_session_grant
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_sovereign_mcp.broker_proofs import (
    _scope_covers_all_paths,
    _verify_l0_brief_binding,
    _verify_tier_c_grant_capability,
)
from _internal.win32_2pc_engine.governance_auth import mint_bound_ephemeral_token

_CLEAN_ENV_KEEP_EXACT = (
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "APPDATA", "SYSTEMDRIVE", "PROGRAMDATA",
    "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_GOVERNANCE_NONCE_STORE_PATH",
    "NK_TENSOR_RSI_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_COMMAND_LEDGER_PATH", "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_DIR",
    "NK_PARALLEL_DIR", "NK_HOOKS_TEMP_DIR", "NK_HOLDOUT_DIR",
    "NK_ROLLBACK_SNAPSHOTS_DIR", "NK_GIT_PUSH_LEDGER_PATH",
)
_WIN32_NO_WINDOW = 0x08000200


def _should_keep_broker_env(key: str) -> bool:
    return key in _CLEAN_ENV_KEEP_EXACT or key.startswith("NK_AUTONOMOUS_QUEUE_")


def _build_clean_subprocess_env(engine_scripts_dir: Path, root: Path) -> Dict[str, str]:
    _ = root
    env = {k: v for k, v in os.environ.items() if _should_keep_broker_env(k)}
    env["PYTHONPATH"] = str(engine_scripts_dir)
    return env


def _build_broker_engine_cmd(
    local_engine: Path, root: Path, norm_lane: Optional[str], milestone: Optional[str],
    git_sync: bool, verify_baseline: bool, keep_staging: bool,
) -> List[str]:
    cmd = [sys.executable, "-I", "-B", "-u", "-X", "utf8", str(local_engine), "--broker-promote-stdin", "--repo-root", str(root)]
    for flag, val in (("--lane-id", norm_lane), ("--milestone", milestone)):
        if val:
            cmd.extend([flag, val])
    for flag, enabled in (("--git-sync", git_sync), ("--verify-baseline", verify_baseline), ("--keep-staging", keep_staging)):
        if enabled:
            cmd.append(flag)
    return cmd


def _parse_broker_stdout(stdout_txt: str) -> Dict[str, Any]:
    if not stdout_txt.strip().startswith("{"):
        return {}
    try:
        obj = json.loads(stdout_txt)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        return {}


def _signed_receipt(
    root: Path, *, status: str, conv_id: str, lane_id: str, tier: str, exit_code: int, reason: str,
    stg_sha: str, details: Dict[str, Any], ledger_seq: int = 0, ledger_hash: str = "", key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "schema_version": "v1", "tool_name": "nk_promote_and_refreeze", "status": status, "conv_id": conv_id,
        "lane_id": lane_id, "tier": tier, "exit_code": exit_code, "reason": reason,
        "ledger_seq": ledger_seq, "ledger_record_hash": ledger_hash, "staging_manifest_sha256": stg_sha,
        "details": details, "timestamp_utc": time.time(),
    }
    return sign_report_payload("mcp", body, root, stg_sha, key_path=key_path)


def _check_grant_scope_and_brief(
    root: Path, conv_id: str, grant_obj: Mapping[str, Any], rel_paths: Sequence[str], grant_key_path: Any,
) -> Optional[str]:
    return _verify_l0_brief_binding(root, conv_id, grant_obj, grant_key_path) or _scope_covers_all_paths(grant_obj["scope_prefixes"], rel_paths)


def _check_tier_b_grant_and_scope(
    root: Path, conv_id: str, lane_s: str, eff_cid: str, eff_tier: str, stg_sha: str,
    rel_paths: Sequence[str], tier_res: Dict[str, Any], grant_key_path: Any, report_key_path: Any,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Any]:
    grant_res = verify_session_grant(root, conv_id, key_path=grant_key_path)
    if not grant_res.get("valid"):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier=eff_tier, exit_code=1, reason=f"grant_invalid:{grant_res.get('reason')}", stg_sha=stg_sha, details={}, key_path=report_key_path), None, None
    grant_obj = grant_res["grant"]
    cap_err = _verify_tier_c_grant_capability(grant_obj, tier_res) if eff_tier == "TIER_C" else None
    if err := (cap_err or _check_grant_scope_and_brief(root, conv_id, grant_obj, rel_paths, grant_key_path)):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier=eff_tier, exit_code=1, reason=err, stg_sha=stg_sha, details={}, key_path=report_key_path), None, None
    return None, grant_obj, grant_res.get("remaining_promotions")


def _blocked_tier_receipt(
    root: Path, eff_cid: str, lane_s: str, stg_sha: str, tier_res: Dict[str, Any], report_key_path: Any,
) -> Dict[str, Any]:
    is_redline = str(tier_res["effective_tier"]) == "TIER_REDLINE" or bool(tier_res.get("tier_redline_paths"))
    res_tier = "TIER_REDLINE" if is_redline else "TIER_C"
    tc_det = {
        "tier_redline_paths": list(tier_res.get("tier_redline_paths") or ()),
        "tier_c_files": list(tier_res.get("tier_c_paths") or ()),
        "reverse_closure_hits": list(tier_res.get("reverse_closure_hits") or ()),
    }
    return _signed_receipt(
        root, status="BLOCKED", conv_id=eff_cid, lane_id=lane_s, tier=res_tier, exit_code=2,
        reason=str(tier_res.get("reason") or "TIER_REDLINE_BLOCKED"), stg_sha=stg_sha, details=tc_det, key_path=report_key_path,
    )


def _capture_t0_head_seq(root: Path) -> int:
    """Legge head.seq a T0 verificando HMAC in modalita fail-closed (0 se genesis)."""
    head = read_commit_train_head(root, verify_hmac=True)
    raw_seq = head.get("seq", 0)
    if isinstance(raw_seq, bool) or not isinstance(raw_seq, int) or raw_seq < 0:
        raise ValueError(f"commit_train head.seq non valido: {raw_seq!r}")
    return int(raw_seq)


def _read_head_seq_if_present(root: Path) -> Optional[int]:
    if not has_commit_train_store(root):
        return None
    try:
        return int(read_commit_train_head(root, verify_hmac=True).get("seq", 0))
    except (OSError, ValueError, TypeError):
        return None


def _maybe_consume_tier_b_quota(
    root: Path, conv_id: str, ctx: Dict[str, Any], batch_id: str,
    rc: int, head_before: Optional[int], head_after: Optional[int], grant_key_path: Any,
) -> Tuple[Any, bool, bool]:
    if ctx["eff_tier"] not in ("TIER_B", "TIER_C"):
        return None, False, False
    head_changed = head_before is not None and head_after is not None and head_after != head_before
    if rc != 0 and not head_changed:
        return ctx.get("remaining_promotions"), False, False
    cons = consume_grant_promotion(root, conv_id, ctx["grant_id"], batch_id=batch_id, key_path=grant_key_path)
    if cons.get("consumed"):
        return cons.get("remaining_promotions"), True, head_changed
    return ctx.get("remaining_promotions"), False, head_changed


def _check_grant_tier_and_quota(pre_gr: Mapping[str, Any], eff_tier: str) -> Optional[str]:
    if eff_tier == "TIER_C" and str(pre_gr["grant"].get("allowed_tier") or "") != "TIER_ALL":
        return "tier_c_grant_capability_denied:requires_TIER_ALL"
    rem_p = pre_gr.get("remaining_promotions")
    return "promotions_exhausted" if (isinstance(rem_p, int) and rem_p <= 0) else None


def _validate_grant_and_l0_reason(root: Path, conv_id: str, eff_tier: str, grant_key_path: Any) -> Optional[str]:
    pre_gr = verify_session_grant(root, conv_id, key_path=grant_key_path)
    if not pre_gr.get("valid"):
        return str(pre_gr.get("reason") or "grant_invalid")
    return _check_grant_tier_and_quota(pre_gr, eff_tier) or _verify_l0_brief_binding(root, conv_id, pre_gr["grant"], grant_key_path)


def _verify_tier_b_pre_promote(
    root: Path, conv_id: str, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str,
    grant_key_path: Any, report_key_path: Any,
) -> Optional[Dict[str, Any]]:
    if eff_tier not in ("TIER_B", "TIER_C"):
        return None
    if (deny_err := _validate_grant_and_l0_reason(root, conv_id, eff_tier, grant_key_path)) is None:
        return None
    return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=deny_err, stg_sha=stg_sha, details={}, key_path=report_key_path)


def _verify_staging_toctou_locked(
    root: Path, eff_cid: str, lane_str: str, eff_tier: str, ctx: Dict[str, Any], report_key_path: Any,
) -> Optional[Dict[str, Any]]:
    stg_sha = ctx["stg_sha"]
    stg_dir = ctx["stg_dir"]
    if is_reparse_entry(stg_dir) or not stg_dir.is_dir():
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason="staging_manifest_error:staging_dir_missing_or_reparse", stg_sha=stg_sha, details={}, key_path=report_key_path)
    try:
        cur_sha = compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=ctx["excl_lanes"])
    except (OSError, ValueError) as exc:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=f"staging_manifest_error:{exc}", stg_sha=stg_sha, details={}, key_path=report_key_path)
    if not hmac.compare_digest(cur_sha.lower(), stg_sha.lower()):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason="staging_toctou_mismatch", stg_sha=cur_sha, details={"expected_sha256": stg_sha, "actual_sha256": cur_sha}, key_path=report_key_path)
    return None


def _verify_head_cas_locked(
    root: Path, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str,
    expected_head_seq: int, report_key_path: Any,
) -> Optional[Dict[str, Any]]:
    try:
        cur_seq = _capture_t0_head_seq(root)
    except (OSError, ValueError, TypeError) as exc:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=f"commit_train_head_invalid:{exc}", stg_sha=stg_sha, details={}, key_path=report_key_path)
    if cur_seq != expected_head_seq:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=f"commit_train_cas_conflict:{cur_seq}!={expected_head_seq}", stg_sha=stg_sha, details={"expected_head_seq": expected_head_seq, "actual_head_seq": cur_seq}, key_path=report_key_path)
    return None


def _is_valid_nonneg_int_seq(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, int) and val >= 0


def _build_stdin_promo_payload(
    reason: str, eff_cid: str, stg_sha: str, ttl_sec: int, dast_d: Any, head_before: Optional[int],
    gov_key_path: Any, *, tier: str = "TIER_B",
) -> Dict[str, Any]:
    if not _is_valid_nonneg_int_seq(head_before):
        raise ValueError(f"expected_head_seq non valido per payload broker: {head_before!r}")
    eff_tok_tier = "TIER_C" if tier == "TIER_C" else "TIER_B"
    eph_tok = mint_bound_ephemeral_token(reason, eff_cid, stg_sha, ttl_sec=min(60, max(1, int(ttl_sec))), key_path=gov_key_path, tier=eff_tok_tier)
    return {
        "token": eph_tok, "conv_id": eff_cid, "reason": reason,
        "sandbox_report": dast_d, "tier": tier, "expected_head_seq": int(head_before),  # type: ignore[arg-type]
    }


def _run_locked_promo_checks(
    root: Path, conv_id: str, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str,
    ctx: Dict[str, Any], eff_seq: int, grant_key_path: Any, report_key_path: Any,
) -> Optional[Dict[str, Any]]:
    return (
        _verify_staging_toctou_locked(root, eff_cid, lane_str, eff_tier, ctx, report_key_path)
        or _verify_tier_b_pre_promote(root, conv_id, eff_cid, lane_str, eff_tier, stg_sha, grant_key_path, report_key_path)
        or _verify_head_cas_locked(root, eff_cid, lane_str, eff_tier, stg_sha, eff_seq, report_key_path)
    )


def _resolve_finalize_outcome(
    eff_tier: str, rc: int, err_txt: str, quota_burned: bool, head_changed: bool,
) -> Tuple[bool, int, str, str]:
    quota_fail = eff_tier in ("TIER_B", "TIER_C") and (rc == 0 or head_changed) and not quota_burned
    if quota_fail:
        return True, 1, "ERROR", "tier_quota_consume_failed"
    if rc == 0:
        return False, 0, "OK", "ok"
    return False, rc, "ERROR", (err_txt[:240] or "promote_failed")


def _finalize_broker_receipt(
    root: Path, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str,
    rc: int, promo_out: Dict[str, Any], err_txt: str, rem_promo: Any, quota_burned: bool,
    head_changed: bool, batch_id: str, grant_id: str, report_key_path: Any,
) -> Dict[str, Any]:
    quota_fail, eff_rc, status_s, eff_reason = _resolve_finalize_outcome(eff_tier, rc, err_txt, quota_burned, head_changed)
    meta_map = {"grant_id": grant_id, "tier": eff_tier, "batch_id": batch_id, **({"quota_error": "tier_quota_consume_failed"} if quota_fail else {})}
    led = append_ledger_entry(
        root, conv_id=eff_cid, tool_name="nk_promote_and_refreeze", lane_id=lane_str, exit_code=eff_rc,
        staging_manifest_sha256=stg_sha, status=status_s, meta=meta_map, key_path=report_key_path,
    )
    details_map: Dict[str, Any] = {"promote_result": promo_out, "remaining_promotions": rem_promo, "batch_id": batch_id, "quota_burned": quota_burned}
    return _signed_receipt(
        root, status=status_s, conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=eff_rc,
        reason=eff_reason, stg_sha=stg_sha, details=details_map, ledger_seq=int(led["seq"]),
        ledger_hash=str(led["record_hash"]), key_path=report_key_path,
    )


def _resolve_exec_head_seq(
    root: Path, eff_cid: str, lane_str: str, ctx: Dict[str, Any],
    expected_head_seq: Optional[int], report_key_path: Any,
) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    eff_seq = expected_head_seq if expected_head_seq is not None else ctx.get("expected_head_seq")
    if eff_seq is not None:
        return int(eff_seq), None
    try:
        return _capture_t0_head_seq(root), None
    except (OSError, ValueError, TypeError) as exc:
        den = _signed_receipt(
            root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=ctx["eff_tier"], exit_code=1,
            reason=f"commit_train_head_invalid:{exc}", stg_sha=ctx["stg_sha"], details={}, key_path=report_key_path,
        )
        return None, den
