# -*- coding: utf-8 -*-
"""Sovereign Token Broker a 6/9 prove crittografiche in RAM con token v2-bound (pure stdlib -S)."""

from __future__ import annotations

import hmac, json, os, re, sys, time, uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import append_ledger_entry, sign_report_payload, verify_report_payload  # noqa: F401
from _internal.nk_common.commit_train_store import has_commit_train_store, read_commit_train_head
from _internal.nk_common.io import compute_staging_manifest_sha256, is_lane_container_entry, is_reparse_entry, no_dup_pairs_hook  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, is_temp_workspace, repo_path_hash12
from _internal.nk_common.oracle_lock import is_stop_queue_requested, verify_oracle_lock_manifest
from _internal.nk_common.paths import is_nk_proget_online_path, resolve_staging_dir  # noqa: F401
from _internal.nk_common.session_grant_store import consume_grant_promotion, verify_session_grant
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
from _internal.nk_sovereign_mcp import (  # noqa: F401
    _check_rsi_certification_fields, _check_rsi_conflict_and_penalty, _check_rsi_scores,
    _has_code_files, _verify_baseline_and_gov_lock, _verify_l0_brief_binding,
    _verify_lane_ownership_if_needed, _verify_rsi_proof, _verify_slot_proof,
)
from _internal.nk_sovereign_mcp.handlers_exec import (  # noqa: F401
    _CLEAN_ENV_KEEP_EXACT, _TEST_ONLY_ENV_EXACT, _has_dast_holdout_or_evaluator,
    _is_dast_holdout_bad, _load_report_obj, _should_keep_env_var, _validate_dast_claims,
    _verify_dast_proof, exec_in_win32_job, tcb_no_pyc_prefix,
)
from _internal.win32_2pc_engine.canary_preswap import (
    _assert_hooks_json_preserves_pretooluse,
    run_external_tier_c_preswap_canary,
    run_golden_core_preswap_canary,
)
from _internal.win32_2pc_engine.constants import IGNORED_STAGING_SUFFIXES, TwoPhaseCommitError, compute_sha256
from _internal.win32_2pc_engine.governance_auth import mint_bound_ephemeral_token
from _internal.win32_2pc_engine.guards_ratchet import _verify_quality_baseline_ratchet  # noqa: F401
from _internal.win32_2pc_engine.lock_refreeze import _collect_impacted_existing_locks, _lock_target_dir
from _internal.win32_2pc_engine.mutex import Win32NamedMutex  # noqa: F401
from _internal.win32_2pc_engine.tensor_session_guard import resolve_slot_mutex_for_2pc, resolve_slot_path_for_2pc  # noqa: F401
from _internal.win32_2pc_engine.tier_classifier import _is_hub_repository_root, classify_repo_role, classify_staging_tier

_ORIG_GOLDEN_CANARY = run_golden_core_preswap_canary

_TIER_C_LOCKS = frozenset(("oracle_lock.json", "governance_lock.json"))
_WIN32_NO_WINDOW = 0x08000200
_NIGHT_BRANCH_RE = re.compile(r"^night/[A-Za-z0-9_-]{1,64}$")


def _read_git_head_branch(root: Path) -> Optional[str]:
    git_entry = root / ".git"
    head_p = git_entry / "HEAD" if git_entry.is_dir() else None
    if git_entry.is_file():
        try:
            raw = git_entry.read_text(encoding="utf-8", errors="ignore").strip()
            if raw.lower().startswith("gitdir:"):
                gd = Path(raw.split(":", 1)[1].strip())
                head_p = (gd if gd.is_absolute() else (root / gd)) / "HEAD"
        except OSError:
            return None
    if head_p is None or not head_p.is_file() or is_reparse_entry(head_p):
        return None
    try:
        head_txt = head_p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None
    return head_txt[16:].strip() if head_txt.startswith("ref: refs/heads/") else None


def _is_night_mode_env() -> bool:
    return (
        os.environ.get("NK_NIGHT_MODE", "").strip().lower() in ("1", "true", "yes")
        or os.environ.get("NK_NIGHT_WORKER_ROLE", "").strip().lower() == "night_worker"
    )


def _check_overnight_grant_allowed(root: Path, grant_obj: Optional[Mapping[str, Any]], eff_tier: str) -> Optional[str]:
    tier_s = str((grant_obj or {}).get("allowed_tier") or "")
    if tier_s != "TIER_B_OVERNIGHT" and not _is_night_mode_env():
        return None
    if is_nk_proget_online_path(root) or classify_repo_role(root) == "ONLINE_READONLY":
        return "tier_b_overnight_online_denied"
    if is_stop_queue_requested(root):
        return "tier_b_overnight_stop_queue_active"
    if eff_tier in ("TIER_C", "TIER_REDLINE"):
        return "tier_b_overnight_denied_for_tier_c"
    branch = _read_git_head_branch(root)
    if not branch or not _NIGHT_BRANCH_RE.fullmatch(branch):
        return "tier_b_overnight_requires_night_branch"
    return None


def _check_ext_auto_grant_allowed(root: Path, grant_obj: Mapping[str, Any], eff_tier: str) -> Optional[str]:
    if ov_err := _check_overnight_grant_allowed(root, grant_obj, eff_tier):
        return ov_err
    if str(grant_obj.get("allowed_tier") or "") != "TIER_B_AUTO_EXT":
        return None
    if _is_hub_repository_root(root):
        return "tier_b_auto_ext_denied_on_hub"
    return "tier_b_auto_ext_denied_for_tier_c" if eff_tier == "TIER_C" else None


def _collect_staged_rel_paths(stg_dir: Path, excl_lanes: bool) -> List[str]:
    rels: List[str] = []
    for fp in sorted(stg_dir.rglob("*")):
        if not fp.is_file() or "__pycache__" in fp.parts:
            continue
        rel = fp.relative_to(stg_dir)
        if (excl_lanes and is_lane_container_entry(rel.parts)) or rel.as_posix() in (".gitkeep", ".deleted_files.json") or fp.suffix.lower() in IGNORED_STAGING_SUFFIXES:
            continue
        rels.append(rel.as_posix())
    del_man = stg_dir / ".deleted_files.json"
    if is_reparse_entry(del_man):
        raise ValueError(f"Reparse point vietato su .deleted_files.json: {del_man}")
    if del_man.is_file():
        rels.extend(parse_deleted_files_manifest(del_man))
    return rels


def _norm_rel_scope_str(raw: Any) -> Tuple[str, bool]:
    s = str(raw or "").replace("\\", "/").strip()
    while "//" in s:
        s = s.replace("//", "/")
    while s.startswith("./"):
        s = s[2:]
    if not s or s.startswith("/") or s == ".":
        return "", False
    parts = [p for p in s.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return "", False
    norm = "/".join(parts).lower()
    return (norm + "/" if s.endswith("/") else norm), True


def _scope_covers_all_paths(scope_prefixes: Sequence[str], rel_paths: Sequence[str]) -> Optional[str]:
    norm_scopes = [sp for raw_sp in scope_prefixes for sp, ok in (_norm_rel_scope_str(raw_sp),) if ok]
    if not norm_scopes:
        return "scope_prefixes vuoto o non valido"
    for rp in rel_paths:
        rp_low, rp_ok = _norm_rel_scope_str(rp)
        if not rp_ok:
            return f"percorso staging non valido per scope_prefixes: {rp}"
        rp_clean = rp_low.rstrip("/")
        if not any(rp_clean == sp.rstrip("/") or rp_clean.startswith(sp if sp.endswith("/") else f"{sp}/") for sp in norm_scopes):
            return f"percorso staging fuori scope_prefixes grant: {rp}"
    return None


def _verify_tier_c_grant_capability(grant_obj: Mapping[str, Any], tier_res: Mapping[str, Any]) -> Optional[str]:
    """Prova 7: verifica grant TIER_ALL, broker_eligible=True e assenza percorsi TIER_REDLINE."""
    if str(grant_obj.get("allowed_tier") or "") != "TIER_ALL":
        return "tier_c_grant_capability_denied:requires_TIER_ALL"
    if tier_res.get("broker_eligible") is not True:
        return str(tier_res.get("reason") or "tier_c_not_broker_eligible")
    return "tier_redline_paths_present" if tier_res.get("tier_redline_paths") else None


def _build_staging_entries_and_deletions(root: Path, stg_dir: Path, rel_paths: Sequence[str]) -> Tuple[List[Tuple[Path, str, Path, bytes, str]], List[Tuple[str, Path]]]:
    del_man = stg_dir / ".deleted_files.json"
    deleted_rels = list(parse_deleted_files_manifest(del_man)) if del_man.is_file() else []
    deleted_set, entries = set(deleted_rels), []
    for rel in rel_paths:
        if rel in deleted_set or is_reparse_entry(src := stg_dir / rel) or not src.is_file():
            continue
        raw = src.read_bytes()
        entries.append((src, rel, root / rel, raw, compute_sha256(raw)))
    return entries, [(d, root / d) for d in deleted_rels]


def _verify_tier_c_pre_locks_and_hooks(root: Path, stg_dir: Path, rel_paths: Sequence[str], *, skip_gov_lock: bool = False) -> Optional[str]:
    """Prova 8: verifica pre-lock sui 2 lock refreezabili impattati e integrita PreToolUse in hooks.json."""
    try:
        for lk_name, lk_path in _collect_impacted_existing_locks(root, rel_paths).items():
            if lk_name not in _TIER_C_LOCKS or (skip_gov_lock and lk_name == "governance_lock.json"):
                continue
            target_dir = _lock_target_dir(root, lk_name)
            if is_reparse_entry(lk_path) or is_reparse_entry(target_dir):
                return f"reparse point vietato su {lk_name}"
            if not (res := verify_oracle_lock_manifest(lk_path, target_dir, require_hmac=(lk_name == "governance_lock.json"))).get("passed"):
                return f"{lk_name} pre-lock mismatch: {res.get('mismatches', ())[:3]}"
        entries, deletions = _build_staging_entries_and_deletions(root, stg_dir, rel_paths)
        _assert_hooks_json_preserves_pretooluse(entries, deletions)
    except (TwoPhaseCommitError, OSError, ValueError) as exc:
        return str(exc)
    return None


def _verify_unoverlaid_verifier_integrity(root: Path, stg_dir: Path, rel_paths: Sequence[str]) -> Optional[str]:
    """Prova 9: materializza mirror NVMe un-overlaid ed esegue canary Tier-C (Hub -I -S o External nativo)."""
    try:
        entries, deletions = _build_staging_entries_and_deletions(root, stg_dir, rel_paths)
        if classify_repo_role(root) == "EXTERNAL_APP" and run_golden_core_preswap_canary is _ORIG_GOLDEN_CANARY:
            run_external_tier_c_preswap_canary(root, entries, deletions)
        else:
            run_golden_core_preswap_canary(root, entries, deletions, is_tier_c=True)
    except (TwoPhaseCommitError, OSError, ValueError) as exc:
        return str(exc)
    return None


def _should_keep_broker_env(key: str, *, allow_test_overrides: bool = True) -> bool:
    return _should_keep_env_var(key, allow_test_overrides=allow_test_overrides)


def _build_clean_subprocess_env(engine_scripts_dir: Path, root: Path) -> Dict[str, str]:
    allow_test = is_temp_workspace(root)
    env = {k: v for k, v in os.environ.items() if _should_keep_broker_env(k, allow_test_overrides=allow_test)}
    env["PYTHONPATH"] = str(engine_scripts_dir)
    return env


def _build_broker_engine_cmd(local_engine: Path, root: Path, norm_lane: Optional[str], milestone: Optional[str], git_sync: bool, verify_baseline: bool, keep_staging: bool) -> List[str]:
    cmd = [sys.executable, "-I", "-S", "-B", "-u", "-X", "utf8", "-X", f"pycache_prefix={tcb_no_pyc_prefix()}", str(local_engine), "--broker-promote-stdin", "--repo-root", str(root)]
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


def _check_ext_auto_grant_allowed(root: Path, grant_obj: Mapping[str, Any], eff_tier: str) -> Optional[str]:
    if str(grant_obj.get("allowed_tier") or "") != "TIER_B_AUTO_EXT":
        return None
    if _is_hub_repository_root(root):
        return "tier_b_auto_ext_denied_on_hub"
    return "tier_b_auto_ext_denied_for_tier_c" if eff_tier == "TIER_C" else None


def _check_grant_scope_and_brief(root: Path, conv_id: str, grant_obj: Mapping[str, Any], rel_paths: Sequence[str], grant_key_path: Any, eff_tier: str = "") -> Optional[str]:
    return _check_ext_auto_grant_allowed(root, grant_obj, eff_tier) or _verify_l0_brief_binding(root, conv_id, grant_obj, grant_key_path) or _scope_covers_all_paths(grant_obj["scope_prefixes"], rel_paths)


def _check_tier_b_grant_and_scope(
    root: Path, conv_id: str, lane_s: str, eff_cid: str, eff_tier: str, stg_sha: str,
    rel_paths: Sequence[str], tier_res: Dict[str, Any], grant_key_path: Any, report_key_path: Any,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Any]:
    grant_res = verify_session_grant(root, conv_id, key_path=grant_key_path)
    if not grant_res.get("valid"):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier=eff_tier, exit_code=1, reason=f"grant_invalid:{grant_res.get('reason')}", stg_sha=stg_sha, details={}, key_path=report_key_path), None, None
    grant_obj = grant_res["grant"]
    cap_err = _verify_tier_c_grant_capability(grant_obj, tier_res) if eff_tier == "TIER_C" else None
    if g_err := (cap_err or _check_grant_scope_and_brief(root, conv_id, grant_obj, rel_paths, grant_key_path, eff_tier)):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier=eff_tier, exit_code=1, reason=g_err, stg_sha=stg_sha, details={"scope_prefixes": grant_obj.get("scope_prefixes", [])}, key_path=report_key_path), None, None
    return None, grant_obj, grant_res.get("remaining_promotions")


def _blocked_tier_receipt(root: Path, eff_cid: str, lane_s: str, stg_sha: str, tier_res: Dict[str, Any], report_key_path: Any) -> Dict[str, Any]:
    is_redline = str(tier_res["effective_tier"]) == "TIER_REDLINE" or bool(tier_res.get("tier_redline_paths"))
    tc_det = {"tier_redline_paths": list(tier_res.get("tier_redline_paths") or ()), "tier_c_files": list(tier_res.get("tier_c_paths") or ()), "reverse_closure_hits": list(tier_res.get("reverse_closure_hits") or ())}
    return _signed_receipt(root, status="BLOCKED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_REDLINE" if is_redline else "TIER_C", exit_code=2, reason=str(tier_res.get("reason") or "TIER_REDLINE_BLOCKED"), stg_sha=stg_sha, details=tc_det, key_path=report_key_path)


def _capture_t0_head_seq(root: Path) -> int:
    raw_seq = read_commit_train_head(root, verify_hmac=True).get("seq", 0)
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


def _maybe_consume_tier_b_quota(root: Path, conv_id: str, ctx: Dict[str, Any], batch_id: str, rc: int, head_before: Optional[int], head_after: Optional[int], grant_key_path: Any) -> Tuple[Any, bool, bool]:
    if ctx["eff_tier"] not in ("TIER_B", "TIER_C"):
        return None, False, False
    head_changed = head_before is not None and head_after is not None and head_after != head_before
    if rc != 0 and not head_changed:
        return ctx.get("remaining_promotions"), False, False
    cons = consume_grant_promotion(root, conv_id, ctx["grant_id"], batch_id=batch_id, key_path=grant_key_path)
    return (cons.get("remaining_promotions"), True, head_changed) if cons.get("consumed") else (ctx.get("remaining_promotions"), False, head_changed)


def _check_grant_tier_and_quota(pre_gr: Mapping[str, Any], eff_tier: str, root: Optional[Path] = None) -> Optional[str]:
    if eff_tier == "TIER_C" and str(pre_gr["grant"].get("allowed_tier") or "") != "TIER_ALL":
        return "tier_c_grant_capability_denied:requires_TIER_ALL"
    if root is not None and (ext_err := _check_ext_auto_grant_allowed(root, pre_gr["grant"], eff_tier)) is not None:
        return ext_err
    rem_p = pre_gr.get("remaining_promotions")
    return "promotions_exhausted" if (isinstance(rem_p, int) and rem_p <= 0) else None


def _validate_grant_and_l0_reason(root: Path, conv_id: str, eff_tier: str, grant_key_path: Any) -> Optional[str]:
    if not (pre_gr := verify_session_grant(root, conv_id, key_path=grant_key_path)).get("valid"):
        return str(pre_gr.get("reason") or "grant_invalid")
    return _check_grant_tier_and_quota(pre_gr, eff_tier, root) or _verify_l0_brief_binding(root, conv_id, pre_gr["grant"], grant_key_path)


def _verify_tier_b_pre_promote(root: Path, conv_id: str, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str, grant_key_path: Any, report_key_path: Any) -> Optional[Dict[str, Any]]:
    if eff_tier not in ("TIER_B", "TIER_C") or (deny_err := _validate_grant_and_l0_reason(root, conv_id, eff_tier, grant_key_path)) is None:
        return None
    return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=deny_err, stg_sha=stg_sha, details={}, key_path=report_key_path)


def _verify_staging_toctou_locked(root: Path, eff_cid: str, lane_str: str, eff_tier: str, ctx: Dict[str, Any], report_key_path: Any) -> Optional[Dict[str, Any]]:
    stg_sha, stg_dir = ctx["stg_sha"], ctx["stg_dir"]
    if is_reparse_entry(stg_dir) or not stg_dir.is_dir():
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason="staging_manifest_error:staging_dir_missing_or_reparse", stg_sha=stg_sha, details={}, key_path=report_key_path)
    try:
        cur_sha = compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=ctx["excl_lanes"])
    except (OSError, ValueError) as exc:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=f"staging_manifest_error:{exc}", stg_sha=stg_sha, details={}, key_path=report_key_path)
    if not hmac.compare_digest(cur_sha.lower(), stg_sha.lower()):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason="staging_toctou_mismatch", stg_sha=cur_sha, details={"expected_sha256": stg_sha, "actual_sha256": cur_sha}, key_path=report_key_path)
    return None


def _verify_head_cas_locked(root: Path, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str, expected_head_seq: int, report_key_path: Any) -> Optional[Dict[str, Any]]:
    try:
        cur_seq = _capture_t0_head_seq(root)
    except (OSError, ValueError, TypeError) as exc:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=f"commit_train_head_invalid:{exc}", stg_sha=stg_sha, details={}, key_path=report_key_path)
    if cur_seq != expected_head_seq:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason=f"commit_train_cas_conflict:{cur_seq}!={expected_head_seq}", stg_sha=stg_sha, details={"expected_head_seq": expected_head_seq, "actual_head_seq": cur_seq}, key_path=report_key_path)
    return None


def _is_valid_nonneg_int_seq(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, int) and val >= 0


def _build_stdin_promo_payload(reason: str, eff_cid: str, stg_sha: str, ttl_sec: int, dast_d: Any, head_before: Optional[int], gov_key_path: Any, *, tier: str = "TIER_B", repo_root: Optional[Path] = None) -> Dict[str, Any]:
    if not _is_valid_nonneg_int_seq(head_before):
        raise ValueError(f"expected_head_seq non valido per payload broker: {head_before!r}")
    eph_tok = mint_bound_ephemeral_token(reason, eff_cid, stg_sha, ttl_sec=min(60, max(1, int(ttl_sec))), key_path=gov_key_path, tier="TIER_C" if tier == "TIER_C" else "TIER_B", repo_root=repo_root)
    return {"token": eph_tok, "conv_id": eff_cid, "reason": reason, "sandbox_report": dast_d, "tier": tier, "expected_head_seq": int(head_before)}  # type: ignore[arg-type]


def _run_locked_promo_checks(root: Path, conv_id: str, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str, ctx: Dict[str, Any], eff_seq: int, grant_key_path: Any, report_key_path: Any) -> Optional[Dict[str, Any]]:
    return (
        _verify_staging_toctou_locked(root, eff_cid, lane_str, eff_tier, ctx, report_key_path)
        or _verify_tier_b_pre_promote(root, conv_id, eff_cid, lane_str, eff_tier, stg_sha, grant_key_path, report_key_path)
        or _verify_head_cas_locked(root, eff_cid, lane_str, eff_tier, stg_sha, eff_seq, report_key_path)
    )


def _resolve_finalize_outcome(eff_tier: str, rc: int, err_txt: str, quota_burned: bool, head_changed: bool) -> Tuple[bool, int, str, str]:
    if eff_tier in ("TIER_B", "TIER_C") and (rc == 0 or head_changed) and not quota_burned:
        return True, 1, "ERROR", "tier_quota_consume_failed"
    return (False, 0, "OK", "ok") if rc == 0 else (False, rc, "ERROR", (err_txt[:240] or "promote_failed"))


def _finalize_broker_receipt(
    root: Path, eff_cid: str, lane_str: str, eff_tier: str, stg_sha: str, rc: int, promo_out: Dict[str, Any],
    err_txt: str, rem_promo: Any, quota_burned: bool, head_changed: bool, batch_id: str, grant_id: str, report_key_path: Any,
) -> Dict[str, Any]:
    quota_fail, eff_rc, status_s, eff_reason = _resolve_finalize_outcome(eff_tier, rc, err_txt, quota_burned, head_changed)
    led = append_ledger_entry(
        root, conv_id=eff_cid, tool_name="nk_promote_and_refreeze", lane_id=lane_str, exit_code=eff_rc, staging_manifest_sha256=stg_sha,
        status=status_s, meta={"grant_id": grant_id, "tier": eff_tier, "batch_id": batch_id, **({"quota_error": "tier_quota_consume_failed"} if quota_fail else {})}, key_path=report_key_path,
    )
    return _signed_receipt(
        root, status=status_s, conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=eff_rc, reason=eff_reason, stg_sha=stg_sha,
        details={"promote_result": promo_out, "remaining_promotions": rem_promo, "batch_id": batch_id, "quota_burned": quota_burned},
        ledger_seq=int(led["seq"]), ledger_hash=str(led["record_hash"]), key_path=report_key_path,
    )


def _resolve_exec_head_seq(root: Path, eff_cid: str, lane_str: str, ctx: Dict[str, Any], expected_head_seq: Optional[int], report_key_path: Any) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    eff_seq = expected_head_seq if expected_head_seq is not None else ctx.get("expected_head_seq")
    if eff_seq is not None:
        return int(eff_seq), None
    try:
        return _capture_t0_head_seq(root), None
    except (OSError, ValueError, TypeError) as exc:
        return None, _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=ctx["eff_tier"], exit_code=1, reason=f"commit_train_head_invalid:{exc}", stg_sha=ctx["stg_sha"], details={}, key_path=report_key_path)


def _norm_conv_id(conv_id: str, default: str = "mcp_anonymous") -> str:
    return str(conv_id or "").strip() or default


def _invoke_2pc_broker_stdin(root: Path, norm_lane: Optional[str], milestone: Optional[str], git_sync: bool, verify_baseline: bool, keep_staging: bool, stdin_payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any], str]:
    local_engine = Path(__file__).resolve().parents[2] / "win32_2pc_engine.py"
    if is_reparse_entry(local_engine.parent) or is_reparse_entry(local_engine) or not local_engine.is_file():
        return 127, {}, f"win32_2pc_engine assente o reparse: {local_engine}"
    if any(p.lower() == ".staging" for p in local_engine.parts):
        return 127, {}, f"win32_2pc_engine non puo risiedere in .staging: {local_engine}"
    cmd = _build_broker_engine_cmd(local_engine, root, norm_lane, milestone, git_sync, verify_baseline, keep_staging)
    rc, timed_out, out_txt, err_txt = exec_in_win32_job(cmd, str(root), _build_clean_subprocess_env(local_engine.parent, root), _WIN32_NO_WINDOW if sys.platform == "win32" else 0, 120.0, stdin_text=json.dumps(stdin_payload, ensure_ascii=False))
    return (124, {}, f"2pc_broker_timeout:{err_txt}") if timed_out else (rc, _parse_broker_stdout(out_txt), (err_txt or out_txt).strip())


def _evaluate_tier_b_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, stg_sha: str, rel_paths: Sequence[str],
    tier_res: Dict[str, Any], dast_report: Any, rsi_report: Any, grant_key_path: Any, report_key_path: Any, *, eff_tier: str = "TIER_B", excl_lanes: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    lane_s, eff_cid = (norm_lane or ""), _norm_conv_id(conv_id)
    early, grant_obj, rem_p = _check_tier_b_grant_and_scope(root, conv_id, lane_s, eff_cid, eff_tier, stg_sha, rel_paths, tier_res, grant_key_path, report_key_path)
    if early is not None or grant_obj is None:
        return early, {}
    dast_d, dast_err = _verify_dast_proof(root, stg_sha, dast_report, report_key_path, strict_ci=(eff_tier == "TIER_C"))
    err = _verify_slot_proof(root, norm_lane, stg_sha, conv_id=conv_id) or dast_err or _verify_rsi_proof(root, stg_sha, rsi_report, report_key_path, has_code_files=_has_code_files(rel_paths)) or _verify_baseline_and_gov_lock(root, stg_dir)
    if err or dast_d is None:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier=eff_tier, exit_code=1, reason=err or "dast_invalid", stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, {"stg_sha": stg_sha, "stg_dir": stg_dir, "excl_lanes": excl_lanes, "grant_id": str(grant_obj["grant_id"]), "eff_tier": eff_tier, "tier_res": tier_res, "dast_d": dast_d, "remaining_promotions": rem_p}


def _evaluate_tier_c_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, stg_sha: str, rel_paths: Sequence[str],
    tier_res: Dict[str, Any], dast_report: Any, rsi_report: Any, grant_key_path: Any, report_key_path: Any, *, excl_lanes: bool = False, dry_run: bool = True,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    early, ctx = _evaluate_tier_b_proofs(root, conv_id, norm_lane, stg_dir, stg_sha, rel_paths, tier_res, dast_report, rsi_report, grant_key_path, report_key_path, eff_tier="TIER_C", excl_lanes=excl_lanes)
    if early is not None:
        return early, {}
    lane_s, eff_cid = (norm_lane or ""), _norm_conv_id(conv_id)
    err = _verify_tier_c_pre_locks_and_hooks(root, stg_dir, rel_paths, skip_gov_lock=True)
    if err is None and dry_run:
        err = _verify_unoverlaid_verifier_integrity(root, stg_dir, rel_paths)
    if err:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_C", exit_code=1, reason=err, stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, ctx


def _evaluate_tier_a_proofs(root: Path, eff_cid: str, lane_s: str, stg_dir: Path, stg_sha: str, tier_res: Dict[str, Any], report_key_path: Any, *, excl_lanes: bool = False, grant_key_path: Any = None) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    gr = verify_session_grant(root, eff_cid, key_path=grant_key_path) if eff_cid and eff_cid != "mcp_anonymous" else {}
    grant_obj = gr.get("grant") if isinstance(gr, Mapping) and gr.get("valid") else None
    if ov_err := _check_overnight_grant_allowed(root, grant_obj, "TIER_A"):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason=ov_err, stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    if bl_err := _verify_baseline_and_gov_lock(root, stg_dir):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason=bl_err, stg_sha=stg_sha, details={}, key_path=report_key_path), {}
    return None, {"stg_sha": stg_sha, "stg_dir": stg_dir, "excl_lanes": excl_lanes, "grant_id": "", "eff_tier": "TIER_A", "tier_res": tier_res, "dast_d": None, "remaining_promotions": None}


def _preflight_stg_paths_and_sha(root: Path, eff_cid: str, norm_lane: Optional[str], stg_dir: Path, excl_lanes: bool, report_key_path: Any) -> Tuple[Optional[Dict[str, Any]], List[str], str]:
    lane_s = norm_lane or ""
    if is_reparse_entry(stg_dir) or not stg_dir.is_dir():
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason="missing_staging_dir", stg_sha="", details={}, key_path=report_key_path), [], ""
    if lane_err := _verify_lane_ownership_if_needed(root, norm_lane, eff_cid):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_B", exit_code=1, reason=lane_err, stg_sha="", details={}, key_path=report_key_path), [], ""
    try:
        rel_paths, stg_sha = _collect_staged_rel_paths(stg_dir, excl_lanes), compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=excl_lanes)
    except (OSError, ValueError) as exc:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_C", exit_code=1, reason=f"staging_manifest_error:{exc}", stg_sha="", details={}, key_path=report_key_path), [], ""
    if not rel_paths:
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_s, tier="TIER_A", exit_code=1, reason="empty_staging", stg_sha=stg_sha, details={}, key_path=report_key_path), [], stg_sha
    return None, rel_paths, stg_sha


def _route_tier_proofs(
    root: Path, conv_id: str, eff_cid: str, norm_lane: Optional[str], stg_dir: Path, stg_sha: str, rel_paths: Sequence[str],
    tier_res: Dict[str, Any], dast_report: Any, rsi_report: Any, grant_key_path: Any, report_key_path: Any, excl_lanes: bool, *, dry_run: bool = True,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    eff_tier = str(tier_res["effective_tier"])
    if eff_tier == "TIER_A":
        return _evaluate_tier_a_proofs(root, eff_cid, norm_lane or "", stg_dir, stg_sha, tier_res, report_key_path, excl_lanes=excl_lanes, grant_key_path=grant_key_path)
    if eff_tier == "TIER_C":
        return _evaluate_tier_c_proofs(root, conv_id, norm_lane, stg_dir, stg_sha, rel_paths, tier_res, dast_report, rsi_report, grant_key_path, report_key_path, excl_lanes=excl_lanes, dry_run=dry_run)
    return _evaluate_tier_b_proofs(root, conv_id, norm_lane, stg_dir, stg_sha, rel_paths, tier_res, dast_report, rsi_report, grant_key_path, report_key_path, excl_lanes=excl_lanes)


def _evaluate_all_proofs(
    root: Path, conv_id: str, norm_lane: Optional[str], stg_dir: Path, excl_lanes: bool,
    dast_report: Any, rsi_report: Any, grant_key_path: Any, report_key_path: Any, *, dry_run: bool = True,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    lane_s, eff_cid = (norm_lane or ""), _norm_conv_id(conv_id)
    early, rel_paths, stg_sha = _preflight_stg_paths_and_sha(root, eff_cid, norm_lane, stg_dir, excl_lanes, report_key_path)
    if early is not None:
        return early, {}
    tier_res = classify_staging_tier(root, rel_paths, staging_dir=stg_dir)
    if str(tier_res["effective_tier"]) == "TIER_REDLINE" or tier_res.get("tier_redline_paths") or not tier_res.get("broker_eligible"):
        return _blocked_tier_receipt(root, eff_cid, lane_s, stg_sha, tier_res, report_key_path), {}
    return _route_tier_proofs(root, conv_id, eff_cid, norm_lane, stg_dir, stg_sha, rel_paths, tier_res, dast_report, rsi_report, grant_key_path, report_key_path, excl_lanes, dry_run=dry_run)


def _run_locked_broker_promo(
    root: Path, conv_id: str, eff_cid: str, norm_lane: Optional[str], milestone: Optional[str], reason: str,
    git_sync: bool, verify_baseline: bool, keep_staging: bool, ttl_sec: int, grant_key_path: Any, gov_key_path: Any,
    report_key_path: Any, ctx: Dict[str, Any], batch_id: str, *, expected_head_seq: Optional[int] = None,
) -> Tuple[Optional[Dict[str, Any]], int, Dict[str, Any], str, Any, bool, bool]:
    lane_str, stg_sha, eff_tier = (norm_lane or ""), ctx["stg_sha"], ctx["eff_tier"]
    eff_seq = expected_head_seq if expected_head_seq is not None else ctx.get("expected_head_seq")
    if not _is_valid_nonneg_int_seq(eff_seq):
        return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=lane_str, tier=eff_tier, exit_code=1, reason="missing_expected_head_seq", stg_sha=stg_sha, details={}, key_path=report_key_path), 1, {}, "", None, False, False
    with FailClosedNamedMutex(f"Local\\NK_BrokerCommit_{repo_path_hash12(root)}", wait_ms=30000):
        if den := _run_locked_promo_checks(root, conv_id, eff_cid, lane_str, eff_tier, stg_sha, ctx, int(eff_seq), grant_key_path, report_key_path):
            return den, 1, {}, "", None, False, False
        stdin_payload = _build_stdin_promo_payload(reason, eff_cid, stg_sha, ttl_sec, ctx.get("dast_d"), int(eff_seq), gov_key_path, tier=eff_tier, repo_root=root)
        rc, promo_out, err_txt = _invoke_2pc_broker_stdin(root, norm_lane, milestone, git_sync, verify_baseline, keep_staging, stdin_payload)
        rem_promo, quota_burned, head_changed = _maybe_consume_tier_b_quota(root, conv_id, ctx, batch_id, rc, int(eff_seq), _read_head_seq_if_present(root), grant_key_path)
    return None, rc, promo_out, err_txt, rem_promo, quota_burned, head_changed


def _resolve_and_run_locked_promo(
    root: Path, conv_id: str, eff_cid: str, norm_lane: Optional[str], lane_str: str, milestone: Optional[str],
    reason: str, git_sync: bool, verify_baseline: bool, keep_staging: bool, ttl_sec: int,
    grant_key_path: Any, gov_key_path: Any, report_key_path: Any, ctx: Dict[str, Any], batch_id: str, expected_head_seq: Optional[int],
) -> Tuple[Optional[Dict[str, Any]], int, Dict[str, Any], str, Optional[int], bool, bool]:
    eff_seq, seq_den = _resolve_exec_head_seq(root, eff_cid, lane_str, ctx, expected_head_seq, report_key_path)
    if seq_den is not None or eff_seq is None:
        return seq_den, 1, {}, "", None, False, False
    return _run_locked_broker_promo(root, conv_id, eff_cid, norm_lane, milestone, reason, git_sync, verify_baseline, keep_staging, ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx, batch_id, expected_head_seq=eff_seq)


def _execute_broker_promote(
    root: Path, conv_id: str, norm_lane: Optional[str], milestone: Optional[str], reason: str, git_sync: bool, verify_baseline: bool,
    keep_staging: bool, ttl_sec: int, grant_key_path: Any, gov_key_path: Any, report_key_path: Any, ctx: Dict[str, Any], *, expected_head_seq: Optional[int] = None,
) -> Dict[str, Any]:
    lane_str, eff_cid, batch_id = (norm_lane or ""), _norm_conv_id(conv_id, default="mcp_tier_a"), f"brk_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    pre_den, rc, promo_out, err_txt, rem_promo, quota_burned, head_changed = _resolve_and_run_locked_promo(
        root, conv_id, eff_cid, norm_lane, lane_str, milestone, reason, git_sync, verify_baseline, keep_staging, ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx, batch_id, expected_head_seq,
    )
    if pre_den is not None:
        return pre_den
    return _finalize_broker_receipt(root, eff_cid, lane_str, ctx["eff_tier"], ctx["stg_sha"], rc, promo_out, err_txt, rem_promo, quota_burned, head_changed, batch_id, ctx["grant_id"], report_key_path)


class TokenBroker:
    """Broker crittografico stateless a 6/9 prove in RAM per promozioni Tier A/B/C autonome."""

    @classmethod
    def evaluate_and_promote(
        cls, repo_root: Union[str, Path], conv_id: str, *, lane_id: Optional[str] = None, milestone: Optional[str] = None,
        dast_report: Optional[Union[str, Path, Mapping[str, Any]]] = None, rsi_report: Optional[Union[str, Path, Mapping[str, Any]]] = None,
        dry_run: bool = False, reason: str = "Sovereign Broker Tier B/C attested promotion", git_sync: bool = False,
        verify_baseline: bool = False, keep_staging: bool = False, ttl_sec: int = 60,
        grant_key_path: Optional[Union[str, Path]] = None, gov_key_path: Optional[Union[str, Path]] = None, report_key_path: Optional[Union[str, Path]] = None,
    ) -> Dict[str, Any]:
        """Verifica le prove in RAM e promuove via win32_2pc_engine --broker-promote-stdin."""
        root = Path(repo_root).resolve()
        stg_dir, norm_lane = resolve_staging_dir(root, lane_id=lane_id)
        excl_lanes, eff_cid = (norm_lane is None and stg_dir.name == ".staging"), _norm_conv_id(conv_id)
        try:
            t0_head_seq = _capture_t0_head_seq(root)
        except (OSError, ValueError, TypeError) as exc:
            return _signed_receipt(root, status="DENIED", conv_id=eff_cid, lane_id=norm_lane or "", tier="TIER_B", exit_code=1, reason=f"commit_train_head_invalid:{exc}", stg_sha="", details={}, key_path=report_key_path)
        early, ctx = _evaluate_all_proofs(root, conv_id, norm_lane, stg_dir, excl_lanes, dast_report, rsi_report, grant_key_path, report_key_path, dry_run=dry_run)
        if early is not None:
            return early
        ctx["expected_head_seq"] = t0_head_seq
        if dry_run:
            dry_reason = "dry_run_9_proofs_passed" if ctx["eff_tier"] == "TIER_C" else "dry_run_6_proofs_passed"
            return _signed_receipt(root, status="OK", conv_id=eff_cid, lane_id=norm_lane or "", tier=ctx["eff_tier"], exit_code=0, reason=dry_reason, stg_sha=ctx["stg_sha"], details={"dry_run": True, "tier_classification": ctx["tier_res"], "expected_head_seq": t0_head_seq}, key_path=report_key_path)
        return _execute_broker_promote(root, conv_id, norm_lane, milestone, reason, git_sync, verify_baseline, keep_staging, ttl_sec, grant_key_path, gov_key_path, report_key_path, ctx, expected_head_seq=t0_head_seq)


sys.modules.setdefault("_internal.nk_sovereign_mcp.broker_proofs", sys.modules[__name__])
