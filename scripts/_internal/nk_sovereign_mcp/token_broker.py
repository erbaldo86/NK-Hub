# -*- coding: utf-8 -*-
"""Sovereign Token Broker a 6/9 prove crittografiche in RAM con token v2-bound (pure stdlib -S)."""

from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import append_ledger_entry  # noqa: F401
from _internal.nk_common.commit_train_store import has_commit_train_store, read_commit_train_head  # noqa: F401
from _internal.nk_common.lane_paths import is_lane_container_entry, resolve_staging_dir  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest  # noqa: F401
from _internal.nk_common.report_signing import sign_report_payload, verify_report_payload  # noqa: F401
from _internal.nk_common.session_grant_store import consume_grant_promotion, verify_session_grant  # noqa: F401
from _internal.nk_common.staging_manifest import (  # noqa: F401
    compute_staging_manifest_sha256, is_reparse_entry, no_dup_pairs_hook,
)
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401
from _internal.nk_common.win32_mutex import repo_path_hash12
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError  # noqa: F401
from _internal.win32_2pc_engine.guards_ratchet import _verify_quality_baseline_ratchet  # noqa: F401
from _internal.win32_2pc_engine.mutex import Win32NamedMutex  # noqa: F401
from _internal.win32_2pc_engine.tensor_session_guard import (  # noqa: F401
    resolve_slot_mutex_for_2pc, resolve_slot_path_for_2pc,
)
from _internal.nk_sovereign_mcp.broker_proofs import (  # noqa: F401
    _check_rsi_certification_fields,
    _check_rsi_conflict_and_penalty,
    _check_rsi_scores,
    _collect_staged_rel_paths,
    _has_code_files,
    _has_dast_holdout_or_evaluator,
    _is_dast_holdout_bad,
    _load_report_obj,
    _norm_rel_scope_str,
    _scope_covers_all_paths,
    _validate_dast_claims,
    _verify_baseline_and_gov_lock,
    _verify_dast_proof,
    _verify_l0_brief_binding,
    _verify_lane_ownership_if_needed,
    _verify_rsi_proof,
    _verify_slot_proof,
    _verify_tier_c_grant_capability,
    _verify_tier_c_pre_locks_and_hooks,
    _verify_unoverlaid_verifier_integrity,
)
from _internal.nk_sovereign_mcp.token_broker_helpers import (  # noqa: F401
    _CLEAN_ENV_KEEP_EXACT,
    _WIN32_NO_WINDOW,
    _blocked_tier_receipt,
    _build_broker_engine_cmd,
    _build_clean_subprocess_env,
    _build_stdin_promo_payload,
    _capture_t0_head_seq,
    _check_grant_scope_and_brief,
    _check_grant_tier_and_quota,
    _check_tier_b_grant_and_scope,
    _finalize_broker_receipt,
    _is_valid_nonneg_int_seq,
    _maybe_consume_tier_b_quota,
    _parse_broker_stdout,
    _read_head_seq_if_present,
    _resolve_exec_head_seq,
    _resolve_finalize_outcome,
    _run_locked_promo_checks,
    _should_keep_broker_env,
    _signed_receipt,
    _validate_grant_and_l0_reason,
    _verify_head_cas_locked,
    _verify_staging_toctou_locked,
    _verify_tier_b_pre_promote,
)
from _internal.nk_sovereign_mcp.win32_job import exec_in_win32_job
from _internal.win32_2pc_engine.governance_auth import mint_bound_ephemeral_token  # noqa: F401
from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier


def _norm_conv_id(conv_id: str, default: str = "mcp_anonymous") -> str:
    return str(conv_id or "").strip() or default


def _invoke_2pc_broker_stdin(
    root: Path, norm_lane: Optional[str], milestone: Optional[str],
    git_sync: bool, verify_baseline: bool, keep_staging: bool, stdin_payload: Dict[str, Any],
) -> Tuple[int, Dict[str, Any], str]:
    local_engine = Path(__file__).resolve().parents[2] / "win32_2pc_engine.py"
    if is_reparse_entry(local_engine.parent) or is_reparse_entry(local_engine) or not local_engine.is_file():
        return 127, {}, f"win32_2pc_engine assente o reparse: {local_engine}"
    if any(p.lower() == ".staging" for p in local_engine.parts):
        return 127, {}, f"win32_2pc_engine non puo risiedere in .staging: {local_engine}"
    cmd = _build_broker_engine_cmd(local_engine, root, norm_lane, milestone, git_sync, verify_baseline, keep_staging)
    cflags = _WIN32_NO_WINDOW if sys.platform == "win32" else 0
    rc, timed_out, out_txt, err_txt = exec_in_win32_job(
        cmd, str(root), _build_clean_subprocess_env(local_engine.parent, root),
        cflags, 120.0, stdin_text=json.dumps(stdin_payload, ensure_ascii=False),
    )
    if timed_out:
        return 124, {}, f"2pc_broker_timeout:{err_txt}"
    return rc, _parse_broker_stdout(out_txt), (err_txt or out_txt).strip()


def _evaluate_tier_b_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, stg_sha: str,
    rel_paths: Sequence[str], tier_res: Dict[str, Any], dast_report: Any, rsi_report: Any,
    grant_key_path: Any, report_key_path: Any, *, eff_tier: str = "TIER_B", excl_lanes: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    lane_s, eff_cid = (norm_lane or ""), _norm_conv_id(conv_id)
    early, grant_obj, rem_p = _check_tier_b_grant_and_scope(
        root, conv_id, lane_s, eff_cid, eff_tier, stg_sha, rel_paths, tier_res, grant_key_path, report_key_path,
    )
    if early is not None or grant_obj is None:
        return early, {}
    dast_d, dast_err = _verify_dast_proof(root, stg_sha, dast_report, report_key_path)
    err = _verify_slot_proof(root, norm_lane, stg_sha, conv_id=conv_id) or dast_err or _verify_rsi_proof(root, stg_sha, rsi_report, report_key_path, has_code_files=_has_code_files(rel_paths)) or _verify_baseline_and_gov_lock(root, stg_dir)
    if err or dast_d is None:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier=eff_tier, exit_code=1, reason=err or "dast_invalid", stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, {"stg_sha": stg_sha, "stg_dir": stg_dir, "excl_lanes": excl_lanes, "grant_id": str(grant_obj["grant_id"]), "eff_tier": eff_tier, "tier_res": tier_res, "dast_d": dast_d, "remaining_promotions": rem_p}


def _evaluate_tier_c_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, stg_sha: str,
    rel_paths: Sequence[str], tier_res: Dict[str, Any], dast_report: Any, rsi_report: Any,
    grant_key_path: Any, report_key_path: Any, *, excl_lanes: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    early, ctx = _evaluate_tier_b_proofs(
        root, conv_id, norm_lane, stg_dir, stg_sha, rel_paths, tier_res,
        dast_report, rsi_report, grant_key_path, report_key_path, eff_tier="TIER_C", excl_lanes=excl_lanes,
    )
    if early is not None:
        return early, {}
    lane_s, eff_cid = (norm_lane or ""), _norm_conv_id(conv_id)
    err = _verify_tier_c_pre_locks_and_hooks(root, stg_dir, rel_paths) or _verify_unoverlaid_verifier_integrity(root, stg_dir, rel_paths)
    if err:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_C", exit_code=1, reason=err, stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, ctx


def _evaluate_tier_a_proofs(
    root: Path, eff_cid: str, lane_s: str, stg_dir: Path, stg_sha: str, tier_res: Dict[str, Any],
    report_key_path: Any, *, excl_lanes: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    if bl_err := _verify_baseline_and_gov_lock(root, stg_dir):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason=bl_err, stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, {"stg_sha": stg_sha, "stg_dir": stg_dir, "excl_lanes": excl_lanes, "grant_id": "", "eff_tier": "TIER_A", "tier_res": tier_res, "dast_d": None, "remaining_promotions": None}


def _preflight_stg_paths_and_sha(
    root: Path, eff_cid: str, norm_lane: Optional[str], stg_dir: Path, excl_lanes: bool, report_key_path: Any,
) -> Tuple[Optional[Dict[str, Any]], List[str], str]:
    lane_s = norm_lane or ""
    if is_reparse_entry(stg_dir) or not stg_dir.is_dir():
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason="missing_staging_dir", stg_sha="", details={}, key_path=report_key_path), [], ""
    if lane_err := _verify_lane_ownership_if_needed(root, norm_lane, eff_cid):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_B", exit_code=1, reason=lane_err, stg_sha="", details={}, key_path=report_key_path), [], ""
    try:
        rel_paths = _collect_staged_rel_paths(stg_dir, excl_lanes)
        stg_sha = compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=excl_lanes)
    except (OSError, ValueError) as exc:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_C", exit_code=1, reason=f"staging_manifest_error:{exc}", stg_sha="", details={}, key_path=report_key_path), [], ""
    if not rel_paths:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason="empty_staging", stg_sha=stg_sha, details={}, key_path=report_key_path), [], stg_sha
    return None, rel_paths, stg_sha


def _route_tier_proofs(
    root: Path, conv_id: str, eff_cid: str, norm_lane: Optional[str], stg_dir: Path, stg_sha: str,
    rel_paths: Sequence[str], tier_res: Dict[str, Any], dast_report: Any, rsi_report: Any,
    grant_key_path: Any, report_key_path: Any, excl_lanes: bool,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    eff_tier = str(tier_res["effective_tier"])
    if eff_tier == "TIER_A":
        return _evaluate_tier_a_proofs(root, eff_cid, norm_lane or "", stg_dir, stg_sha, tier_res, report_key_path, excl_lanes=excl_lanes)
    if eff_tier == "TIER_C":
        return _evaluate_tier_c_proofs(root, conv_id, norm_lane, stg_dir, stg_sha, rel_paths, tier_res, dast_report, rsi_report, grant_key_path, report_key_path, excl_lanes=excl_lanes)
    return _evaluate_tier_b_proofs(root, conv_id, norm_lane, stg_dir, stg_sha, rel_paths, tier_res, dast_report, rsi_report, grant_key_path, report_key_path, excl_lanes=excl_lanes)


def _evaluate_all_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, excl_lanes: bool,
    dast_report: Any, rsi_report: Any, grant_key_path: Any, report_key_path: Any,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    lane_s, eff_cid = (norm_lane or ""), _norm_conv_id(conv_id)
    early, rel_paths, stg_sha = _preflight_stg_paths_and_sha(root, eff_cid, norm_lane, stg_dir, excl_lanes, report_key_path)
    if early is not None:
        return early, {}
    tier_res = classify_staging_tier(root, rel_paths, staging_dir=stg_dir)
    if str(tier_res["effective_tier"]) == "TIER_REDLINE" or tier_res.get("tier_redline_paths") or not tier_res.get("broker_eligible"):
        return _blocked_tier_receipt(root, eff_cid, lane_s, stg_sha, tier_res, report_key_path), {}
    return _route_tier_proofs(
        root, conv_id, eff_cid, norm_lane, stg_dir, stg_sha, rel_paths, tier_res,
        dast_report, rsi_report, grant_key_path, report_key_path, excl_lanes,
    )


def _run_locked_broker_promo(
    root: Path, conv_id: str, eff_cid: str, norm_lane: Optional[str], milestone: Optional[str], reason: str,
    git_sync: bool, verify_baseline: bool, keep_staging: bool, ttl_sec: int,
    grant_key_path: Any, gov_key_path: Any, report_key_path: Any, ctx: Dict[str, Any], batch_id: str,
    *, expected_head_seq: Optional[int] = None,
) -> Tuple[Optional[Dict[str, Any]], int, Dict[str, Any], str, Any, bool, bool]:
    lane_str, stg_sha, eff_tier = (norm_lane or ""), ctx["stg_sha"], ctx["eff_tier"]
    eff_seq = expected_head_seq if expected_head_seq is not None else ctx.get("expected_head_seq")
    if not _is_valid_nonneg_int_seq(eff_seq):
        den = _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason="missing_expected_head_seq", stg_sha=stg_sha, details={}, key_path=report_key_path)
        return den, 1, {}, "", None, False, False
    with FailClosedNamedMutex(f"Local\\NK_BrokerCommit_{repo_path_hash12(root)}", wait_ms=30000):
        if den := _run_locked_promo_checks(root, conv_id, eff_cid, lane_str, eff_tier, stg_sha, ctx, int(eff_seq), grant_key_path, report_key_path):
            return den, 1, {}, "", None, False, False
        stdin_payload = _build_stdin_promo_payload(reason, eff_cid, stg_sha, ttl_sec, ctx.get("dast_d"), int(eff_seq), gov_key_path, tier=eff_tier)
        rc, promo_out, err_txt = _invoke_2pc_broker_stdin(root, norm_lane, milestone, git_sync, verify_baseline, keep_staging, stdin_payload)
        rem_promo, quota_burned, head_changed = _maybe_consume_tier_b_quota(root, conv_id, ctx, batch_id, rc, int(eff_seq), _read_head_seq_if_present(root), grant_key_path)
    return None, rc, promo_out, err_txt, rem_promo, quota_burned, head_changed


def _resolve_and_run_locked_promo(
    root: Path, conv_id: str, eff_cid: str, norm_lane: Optional[str], lane_str: str,
    milestone: Optional[str], reason: str, git_sync: bool, verify_baseline: bool,
    keep_staging: bool, ttl_sec: int, grant_key_path: Any, gov_key_path: Any,
    report_key_path: Any, ctx: Dict[str, Any], batch_id: str, expected_head_seq: Optional[int],
) -> Tuple[Optional[Dict[str, Any]], int, Dict[str, Any], str, Optional[int], bool, bool]:
    eff_seq, seq_den = _resolve_exec_head_seq(root, eff_cid, lane_str, ctx, expected_head_seq, report_key_path)
    if seq_den is not None or eff_seq is None:
        return seq_den, 1, {}, "", None, False, False
    return _run_locked_broker_promo(
        root, conv_id, eff_cid, norm_lane, milestone, reason, git_sync, verify_baseline, keep_staging,
        ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx, batch_id, expected_head_seq=eff_seq,
    )


def _execute_broker_promote(
    root: Path, conv_id: str, norm_lane: Optional[str], milestone: Optional[str], reason: str,
    git_sync: bool, verify_baseline: bool, keep_staging: bool, ttl_sec: int,
    grant_key_path: Any, gov_key_path: Any, report_key_path: Any, ctx: Dict[str, Any],
    *, expected_head_seq: Optional[int] = None,
) -> Dict[str, Any]:
    lane_str, eff_cid = (norm_lane or ""), _norm_conv_id(conv_id, default="mcp_tier_a")
    batch_id = f"brk_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    pre_den, rc, promo_out, err_txt, rem_promo, quota_burned, head_changed = _resolve_and_run_locked_promo(
        root, conv_id, eff_cid, norm_lane, lane_str, milestone, reason, git_sync, verify_baseline, keep_staging,
        ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx, batch_id, expected_head_seq,
    )
    if pre_den is not None:
        return pre_den
    return _finalize_broker_receipt(
        root, eff_cid, lane_str, ctx["eff_tier"], ctx["stg_sha"], rc, promo_out, err_txt,
        rem_promo, quota_burned, head_changed, batch_id, ctx["grant_id"], report_key_path,
    )


class TokenBroker:
    """Broker crittografico stateless a 6/9 prove in RAM per promozioni Tier A/B/C autonome."""

    @classmethod
    def evaluate_and_promote(
        cls, repo_root: Union[str, Path], conv_id: str, *, lane_id: Optional[str] = None,
        milestone: Optional[str] = None, dast_report: Optional[Union[str, Path, Mapping[str, Any]]] = None,
        rsi_report: Optional[Union[str, Path, Mapping[str, Any]]] = None, dry_run: bool = False,
        reason: str = "Sovereign Broker Tier B/C attested promotion", git_sync: bool = False,
        verify_baseline: bool = False, keep_staging: bool = False, ttl_sec: int = 60,
        grant_key_path: Optional[Union[str, Path]] = None, gov_key_path: Optional[Union[str, Path]] = None,
        report_key_path: Optional[Union[str, Path]] = None,
    ) -> Dict[str, Any]:
        """Verifica le prove in RAM e promuove via win32_2pc_engine --broker-promote-stdin."""
        root = Path(repo_root).resolve()
        stg_dir, norm_lane = resolve_staging_dir(root, lane_id=lane_id)
        excl_lanes = norm_lane is None and stg_dir.name == ".staging"
        eff_cid = _norm_conv_id(conv_id)
        try:
            t0_head_seq = _capture_t0_head_seq(root)
        except (OSError, ValueError, TypeError) as exc:
            return _signed_receipt(
                root, status="DENIED", conv_id=eff_cid, lane_id=norm_lane or "", tier="TIER_B",
                exit_code=1, reason=f"commit_train_head_invalid:{exc}", stg_sha="", details={}, key_path=report_key_path,
            )
        early, ctx = _evaluate_all_proofs(root, conv_id, norm_lane, stg_dir, excl_lanes, dast_report, rsi_report, grant_key_path, report_key_path)
        if early is not None:
            return early
        ctx["expected_head_seq"] = t0_head_seq
        if dry_run:
            dry_reason = "dry_run_9_proofs_passed" if ctx["eff_tier"] == "TIER_C" else "dry_run_6_proofs_passed"
            return _signed_receipt(root, status="OK", conv_id=eff_cid, lane_id=norm_lane or "", tier=ctx["eff_tier"], exit_code=0, reason=dry_reason, stg_sha=ctx["stg_sha"], details={"dry_run": True, "tier_classification": ctx["tier_res"], "expected_head_seq": t0_head_seq}, key_path=report_key_path)
        return _execute_broker_promote(root, conv_id, norm_lane, milestone, reason, git_sync, verify_baseline, keep_staging, ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx, expected_head_seq=t0_head_seq)
