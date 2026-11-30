# -*- coding: utf-8 -*-
"""Sovereign Token Broker a 6 prove crittografiche in RAM con token v2-bound (pure stdlib -S)."""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import append_ledger_entry
from _internal.nk_common.commit_train_store import has_commit_train_store, read_commit_train_head
from _internal.nk_common.lane_paths import is_lane_container_entry, resolve_staging_dir  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest  # noqa: F401
from _internal.nk_common.report_signing import sign_report_payload, verify_report_payload  # noqa: F401
from _internal.nk_common.session_grant_store import consume_grant_promotion, verify_session_grant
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
    _verify_lane_ownership_if_needed,
    _verify_rsi_proof,
    _verify_slot_proof,
)
from _internal.nk_sovereign_mcp.win32_job import exec_in_win32_job
from _internal.win32_2pc_engine.governance_auth import mint_bound_ephemeral_token
from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

_CLEAN_ENV_KEEP_EXACT = (
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "APPDATA", "SYSTEMDRIVE", "PROGRAMDATA",
    "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_GOVERNANCE_NONCE_STORE_PATH",
    "NK_TENSOR_RSI_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_COMMAND_LEDGER_PATH", "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_DIR",
    "NK_PARALLEL_DIR", "NK_HOOKS_TEMP_DIR", "NK_HOLDOUT_DIR",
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


def _evaluate_tier_b_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, stg_sha: str,
    rel_paths: Sequence[str], tier_res: Dict[str, Any], dast_report: Any, rsi_report: Any,
    grant_key_path: Any, report_key_path: Any,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    lane_s, eff_cid = (norm_lane or ""), (str(conv_id or "").strip() or "mcp_anonymous")
    grant_res = verify_session_grant(root, conv_id, key_path=grant_key_path)
    if not grant_res.get("valid"):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_B", exit_code=1, reason=f"grant_invalid:{grant_res.get('reason')}", stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    grant_obj = grant_res["grant"]
    if scope_err := _scope_covers_all_paths(grant_obj["scope_prefixes"], rel_paths):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_B", exit_code=1, reason=scope_err, stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    dast_d, dast_err = _verify_dast_proof(root, stg_sha, dast_report, report_key_path)
    err = (
        _verify_slot_proof(root, norm_lane, stg_sha, conv_id=conv_id)
        or dast_err
        or _verify_rsi_proof(root, stg_sha, rsi_report, report_key_path, has_code_files=_has_code_files(rel_paths))
        or _verify_baseline_and_gov_lock(root, stg_dir)
    )
    if err or dast_d is None:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_B", exit_code=1, reason=err or "dast_invalid", stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, {"stg_sha": stg_sha, "grant_id": str(grant_obj["grant_id"]), "eff_tier": "TIER_B", "tier_res": tier_res, "dast_d": dast_d, "remaining_promotions": grant_res.get("remaining_promotions")}


def _evaluate_tier_a_proofs(
    root: Path, eff_cid: str, lane_s: str, stg_dir: Path, stg_sha: str, tier_res: Dict[str, Any], report_key_path: Any,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    if bl_err := _verify_baseline_and_gov_lock(root, stg_dir):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason=bl_err, stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, {"stg_sha": stg_sha, "grant_id": "", "eff_tier": "TIER_A", "tier_res": tier_res, "dast_d": None, "remaining_promotions": None}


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


def _evaluate_all_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, excl_lanes: bool,
    dast_report: Any, rsi_report: Any, grant_key_path: Any, report_key_path: Any,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    lane_s, eff_cid = (norm_lane or ""), (str(conv_id or "").strip() or "mcp_anonymous")
    early, rel_paths, stg_sha = _preflight_stg_paths_and_sha(root, eff_cid, norm_lane, stg_dir, excl_lanes, report_key_path)
    if early is not None:
        return early, {}
    tier_res = classify_staging_tier(root, rel_paths, staging_dir=stg_dir)
    if str(tier_res["effective_tier"]) == "TIER_C" or tier_res["tier_c_paths"]:
        tc_det = {"tier_c_files": list(tier_res["tier_c_paths"]), "reverse_closure_hits": list(tier_res["reverse_closure_hits"])}
        return _signed_receipt(root, status="BLOCKED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_C", exit_code=2, reason=str(tier_res.get("reason") or "REQUIRES_HUMAN_TIER_C"), stg_sha=stg_sha, details=tc_det, key_path=report_key_path), {}
    if str(tier_res["effective_tier"]) == "TIER_A":
        return _evaluate_tier_a_proofs(root, eff_cid, lane_s, stg_dir, stg_sha, tier_res, report_key_path)
    return _evaluate_tier_b_proofs(root, conv_id, norm_lane, stg_dir, stg_sha, rel_paths, tier_res, dast_report, rsi_report, grant_key_path, report_key_path)


def _read_head_seq_if_present(root: Path) -> Optional[int]:
    if not has_commit_train_store(root):
        return None
    try:
        return int(read_commit_train_head(root, verify_hmac=False).get("seq", 0))
    except (OSError, ValueError, TypeError):
        return None


def _maybe_consume_tier_b_quota(
    root: Path, conv_id: str, ctx: Dict[str, Any], batch_id: str,
    rc: int, head_before: Optional[int], head_after: Optional[int], grant_key_path: Any,
) -> Tuple[Any, bool]:
    if ctx["eff_tier"] != "TIER_B":
        return None, False
    head_changed = head_before is not None and head_after is not None and head_after != head_before
    if rc != 0 and not head_changed:
        return ctx.get("remaining_promotions"), False
    cons = consume_grant_promotion(root, conv_id, ctx["grant_id"], batch_id=batch_id, key_path=grant_key_path)
    if cons.get("consumed"):
        return cons.get("remaining_promotions"), True
    return ctx.get("remaining_promotions"), False


def _verify_tier_b_pre_promote(
    root: Path, conv_id: str, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str,
    grant_key_path: Any, report_key_path: Any,
) -> Optional[Dict[str, Any]]:
    if eff_tier != "TIER_B":
        return None
    pre_gr = verify_session_grant(root, conv_id, key_path=grant_key_path)
    if pre_gr.get("valid"):
        return None
    return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=str(pre_gr.get("reason") or "grant_invalid"), stg_sha=stg_sha, details={}, key_path=report_key_path)


def _build_stdin_promo_payload(
    reason: str, eff_cid: str, stg_sha: str, ttl_sec: int, dast_d: Any, head_before: Optional[int],
    gov_key_path: Any, *, tier: str = "TIER_B",
) -> Dict[str, Any]:
    eph_tok = mint_bound_ephemeral_token(reason, eff_cid, stg_sha, ttl_sec=min(60, max(1, int(ttl_sec))), key_path=gov_key_path)
    payload: Dict[str, Any] = {"token": eph_tok, "conv_id": eff_cid, "reason": reason, "sandbox_report": dast_d, "tier": tier}
    if head_before is not None:
        payload["expected_head_seq"] = head_before
    return payload


def _run_locked_broker_promo(
    root: Path, conv_id: str, eff_cid: str, norm_lane: Optional[str], milestone: Optional[str], reason: str,
    git_sync: bool, verify_baseline: bool, keep_staging: bool, ttl_sec: int,
    grant_key_path: Any, gov_key_path: Any, report_key_path: Any, ctx: Dict[str, Any], batch_id: str,
) -> Tuple[Optional[Dict[str, Any]], int, Dict[str, Any], str, Any, bool]:
    lane_str, stg_sha, eff_tier = (norm_lane or ""), ctx["stg_sha"], ctx["eff_tier"]
    with FailClosedNamedMutex(f"Local\\NK_BrokerQuota_{repo_path_hash12(root)}_{eff_cid}", wait_ms=15000):
        if pre_den := _verify_tier_b_pre_promote(root, conv_id, eff_cid, lane_str, eff_tier, stg_sha, grant_key_path, report_key_path):
            return pre_den, 1, {}, "", None, False
        head_before = _read_head_seq_if_present(root)
        stdin_payload = _build_stdin_promo_payload(reason, eff_cid, stg_sha, ttl_sec, ctx.get("dast_d"), head_before, gov_key_path, tier=eff_tier)
        rc, promo_out, err_txt = _invoke_2pc_broker_stdin(root, norm_lane, milestone, git_sync, verify_baseline, keep_staging, stdin_payload)
        rem_promo, quota_burned = _maybe_consume_tier_b_quota(root, conv_id, ctx, batch_id, rc, head_before, _read_head_seq_if_present(root), grant_key_path)
    return None, rc, promo_out, err_txt, rem_promo, quota_burned


def _finalize_broker_receipt(
    root: Path, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str,
    rc: int, promo_out: Dict[str, Any], err_txt: str, rem_promo: Any, quota_burned: bool,
    batch_id: str, grant_id: str, report_key_path: Any,
) -> Dict[str, Any]:
    if eff_tier == "TIER_B" and rc == 0 and not quota_burned:
        rc, err_txt = 1, "tier_b_quota_consume_failed"
    status_s = "OK" if rc == 0 else "ERROR"
    led = append_ledger_entry(
        root, conv_id=eff_cid, tool_name="nk_promote_and_refreeze", lane_id=lane_str, exit_code=rc,
        staging_manifest_sha256=stg_sha, status=status_s, meta={"grant_id": grant_id, "tier": eff_tier, "batch_id": batch_id}, key_path=report_key_path,
    )
    return _signed_receipt(
        root, status=status_s, conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=rc,
        reason="ok" if rc == 0 else (err_txt[:240] or "promote_failed"), stg_sha=stg_sha,
        details={"promote_result": promo_out, "remaining_promotions": rem_promo, "batch_id": batch_id, "quota_burned": quota_burned},
        ledger_seq=int(led["seq"]), ledger_hash=str(led["record_hash"]), key_path=report_key_path,
    )


def _execute_broker_promote(
    root: Path, conv_id: str, norm_lane: Optional[str], milestone: Optional[str], reason: str,
    git_sync: bool, verify_baseline: bool, keep_staging: bool, ttl_sec: int,
    grant_key_path: Any, gov_key_path: Any, report_key_path: Any, ctx: Dict[str, Any],
) -> Dict[str, Any]:
    lane_str, eff_cid = (norm_lane or ""), (str(conv_id or "").strip() or "mcp_tier_a")
    batch_id = f"brk_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    pre_den, rc, promo_out, err_txt, rem_promo, quota_burned = _run_locked_broker_promo(
        root, conv_id, eff_cid, norm_lane, milestone, reason, git_sync, verify_baseline, keep_staging,
        ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx, batch_id,
    )
    if pre_den is not None:
        return pre_den
    return _finalize_broker_receipt(
        root, eff_cid, lane_str, ctx["eff_tier"], ctx["stg_sha"], rc, promo_out, err_txt,
        rem_promo, quota_burned, batch_id, ctx["grant_id"], report_key_path,
    )


class TokenBroker:
    """Broker crittografico stateless a 6 prove in RAM per promozioni Tier A/B autonome."""

    @classmethod
    def evaluate_and_promote(
        cls, repo_root: Union[str, Path], conv_id: str, *, lane_id: Optional[str] = None,
        milestone: Optional[str] = None, dast_report: Optional[Union[str, Path, Mapping[str, Any]]] = None,
        rsi_report: Optional[Union[str, Path, Mapping[str, Any]]] = None, dry_run: bool = False,
        reason: str = "Sovereign Broker Tier B attested promotion", git_sync: bool = False,
        verify_baseline: bool = False, keep_staging: bool = False, ttl_sec: int = 60,
        grant_key_path: Optional[Union[str, Path]] = None, gov_key_path: Optional[Union[str, Path]] = None,
        report_key_path: Optional[Union[str, Path]] = None,
    ) -> Dict[str, Any]:
        """Verifica le 6 prove in RAM e promuove via win32_2pc_engine --broker-promote-stdin."""
        root = Path(repo_root).resolve()
        stg_dir, norm_lane = resolve_staging_dir(root, lane_id=lane_id)
        excl_lanes = norm_lane is None and stg_dir.name == ".staging"
        early, ctx = _evaluate_all_proofs(root, conv_id, norm_lane, stg_dir, excl_lanes, dast_report, rsi_report, grant_key_path, report_key_path)
        if early is not None:
            return early
        if dry_run:
            return _signed_receipt(root, status="OK", conv_id=str(conv_id or "").strip() or "mcp_anonymous", lane_id=norm_lane or "", tier=ctx["eff_tier"], exit_code=0, reason="dry_run_6_proofs_passed", stg_sha=ctx["stg_sha"], details={"dry_run": True, "tier_classification": ctx["tier_res"]}, key_path=report_key_path)
        return _execute_broker_promote(root, conv_id, norm_lane, milestone, reason, git_sync, verify_baseline, keep_staging, ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx)
