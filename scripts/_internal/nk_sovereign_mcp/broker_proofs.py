# -*- coding: utf-8 -*-
"""Verificatori crittografici delle prove in RAM per TokenBroker (pure stdlib -S)."""

from __future__ import annotations

import hmac
import json
import tempfile  # noqa: F401
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.autonomous_queue import verify_l0_gate_hmac
from _internal.nk_common.lane_paths import is_lane_container_entry  # noqa: F401
from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.report_signing import verify_report_payload
from _internal.nk_common.staging_manifest import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
from _internal.nk_sovereign_mcp.broker_proofs_helpers import (  # noqa: F401
    _CODE_FILE_SUFFIXES,
    _check_cert_tier_value,
    _check_dast_runtime_flags,
    _check_rsi_certification_fields,
    _check_rsi_conflict_and_penalty,
    _check_rsi_scores,
    _collect_staged_rel_paths,
    _has_ancestor_reparse,
    _has_bad_holdout_extra_counts,
    _has_code_files,
    _has_dast_holdout_or_evaluator,
    _has_nested_dry_run_flag,
    _is_confined_report_path,
    _is_dast_holdout_bad,
    _is_zero_finite_number,
    _load_report_obj,
    _mapping_has_dry_run,
    _norm_rel_scope_str,
    _scope_covers_all_paths,
    _validate_dast_claims,
    _validate_dast_subreport_block,
    _validate_dast_subreports,
)
from _internal.win32_2pc_engine.canary_preswap import (
    _assert_hooks_json_preserves_pretooluse,
    run_golden_core_preswap_canary,
)
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, compute_sha256
from _internal.win32_2pc_engine.guards_ratchet import _verify_quality_baseline_ratchet
from _internal.win32_2pc_engine.lock_refreeze import _collect_impacted_existing_locks, _lock_target_dir
from _internal.win32_2pc_engine.mutex import Win32NamedMutex
from _internal.win32_2pc_engine.tensor_session_guard import (
    _assert_slot_lane_match, _assert_slot_repo_hash_match, _read_active_regular_text,
    _strict_loads_active_json, _verify_active_hmac_and_ttl, resolve_slot_mutex_for_2pc, resolve_slot_path_for_2pc,
)

_TIER_C_LOCKS = frozenset(("oracle_lock.json", "governance_lock.json", "tensor_rsi_lock.json"))


def _load_and_verify_signed_report(
    root: Path, stg_sha: str, report: Optional[Union[str, Path, Mapping[str, Any]]],
    label: str, report_key_path: Optional[Union[str, Path]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    rep_d, load_err = _load_report_obj(report, label, root=root)
    if load_err or rep_d is None:
        return None, load_err or f"{label} report mancante"
    ok, reason = verify_report_payload(label, rep_d, root, stg_sha, key_path=report_key_path)
    if not ok:
        return None, f"{label} hmac non valido: {reason}"
    return rep_d, None


def _verify_dast_proof(
    root: Path, stg_sha: str, dast_report: Optional[Union[str, Path, Mapping[str, Any]]],
    report_key_path: Optional[Union[str, Path]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    dast_d, err = _load_and_verify_signed_report(root, stg_sha, dast_report, "dast", report_key_path)
    if err or dast_d is None:
        return None, err or "dast report mancante"
    if claim_err := _validate_dast_claims(dast_d):
        return None, claim_err
    return dast_d, None


def _verify_rsi_proof(
    root: Path, stg_sha: str, rsi_report: Optional[Union[str, Path, Mapping[str, Any]]],
    report_key_path: Optional[Union[str, Path]], *, has_code_files: bool = True,
) -> Optional[str]:
    rsi_d, err = _load_and_verify_signed_report(root, stg_sha, rsi_report, "rsi", report_key_path)
    if err or rsi_d is None:
        return err or "rsi report mancante"
    if rsi_d.get("dry_run") or rsi_d.get("passed") is not True:
        return "rsi report dry-run o non passed"
    unm = rsi_d.get("unmeasured_reasons")
    if unm is not None and (not isinstance(unm, (list, tuple)) or len(unm) > 0):
        return f"rsi unmeasured_reasons non vuoto: {unm!r}"
    return _check_rsi_certification_fields(rsi_d, has_code_files) or _check_rsi_scores(rsi_d)


def _verify_slot_cid_binding(payload: Mapping[str, Any], norm_lane: Optional[str], conv_id: Optional[str]) -> Optional[str]:
    _ = norm_lane
    slot_cid = str(payload.get("conv_id") or payload.get("conversation_id") or payload.get("owner_cid") or "").strip()
    if slot_cid and conv_id and not hmac.compare_digest(slot_cid, str(conv_id).strip()):
        return f"slot Tensor-RSI conv_id mismatch: {slot_cid!r}"
    if not slot_cid:
        return "slot Tensor-RSI conv_id mancante"
    return None


def _verify_slot_proof(root: Path, norm_lane: Optional[str], stg_sha: str, conv_id: Optional[str] = None) -> Optional[str]:
    slot_p = resolve_slot_path_for_2pc(root, lane_id=norm_lane)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=norm_lane), timeout_ms=5000, is_path=False):
        try:
            raw_txt = _read_active_regular_text(slot_p)
            if raw_txt is None:
                return f"slot Tensor-RSI assente: {slot_p.name}"
            payload = _strict_loads_active_json(raw_txt, slot_p)
            _verify_active_hmac_and_ttl(payload)
            _assert_slot_lane_match(payload, norm_lane)
            _assert_slot_repo_hash_match(payload, root)
        except TwoPhaseCommitError as exc:
            return str(exc)
        if (cid_err := _verify_slot_cid_binding(payload, norm_lane, conv_id)) is not None:
            return cid_err
        if payload.get("accepted") is not True or payload.get("strict_verified") is not True:
            return "slot Tensor-RSI non approvato o privo di strict_verified=True"
        if not hmac.compare_digest(str(payload.get("staging_manifest_sha256") or "").strip().lower(), stg_sha.lower()):
            return "slot Tensor-RSI staging_manifest_sha256 mismatch"
    return None


def _verify_lane_ownership_if_needed(root: Path, norm_lane: Optional[str], conv_id: str) -> Optional[str]:
    if norm_lane is None:
        return None
    try:
        ok, code = verify_lane_access(root, norm_lane, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        return f"lane_access_denied:{exc}"
    return None if ok else f"lane_access_denied:{code}"


def _verify_l0_brief_binding(
    root: Path, conv_id: str, grant_obj: Mapping[str, Any], grant_key_path: Any,
) -> Optional[str]:
    exp_bid = str(grant_obj.get("l0_brief_id") or "").strip()
    if not exp_bid:
        return "l0_brief_id_missing_in_grant"
    gate_p = get_hooks_temp_dir_common(create=False) / f"l0_gate_{conv_id}.json"
    if is_reparse_entry(gate_p.parent) or is_reparse_entry(gate_p) or not gate_p.is_file():
        return f"l0_gate_missing_for_brief:{exp_bid}"
    try:
        gdata = json.loads(gate_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return f"l0_gate_invalid:{exc}"
    if not isinstance(gdata, dict) or not verify_l0_gate_hmac(gdata, conv_id=conv_id, repo_root=root, key_path=grant_key_path):
        return "l0_gate_hmac_invalid"
    got_bid = str(gdata.get("brief_id") or "").strip()
    if not got_bid or not hmac.compare_digest(got_bid, exp_bid):
        return f"l0_brief_id_mismatch:{got_bid or 'MISSING'}!={exp_bid}"
    return None


def _verify_baseline_and_gov_lock(root: Path, stg_dir: Path) -> Optional[str]:
    gov_lock = root / "nk_tracking" / "governance_lock.json"
    if is_reparse_entry(gov_lock.parent) or is_reparse_entry(gov_lock) or is_reparse_entry(root / "scripts"):
        return "reparse point vietato su governance_lock.json"
    if gov_lock.is_file():
        res = verify_oracle_lock_manifest(gov_lock, root / "scripts")
        if not res.get("passed"):
            return f"governance_lock.json corrotto o non allineato: {res.get('mismatches', ())[:3]}"
    dst_bl, stg_bl = root / "nk_tracking" / "quality_baseline.json", stg_dir / "nk_tracking" / "quality_baseline.json"
    if is_reparse_entry(dst_bl) or is_reparse_entry(stg_bl):
        return "reparse point vietato su quality_baseline.json"
    if dst_bl.exists() or stg_bl.exists():
        try:
            _verify_quality_baseline_ratchet(dst_bl, stg_bl, allow_ratchet_down=False)
        except TwoPhaseCommitError as exc:
            return f"baseline ratchet fallito: {exc}"
    return None


def _verify_tier_c_grant_capability(grant_obj: Mapping[str, Any], tier_res: Mapping[str, Any]) -> Optional[str]:
    """Prova 7: verifica grant TIER_ALL, broker_eligible=True e assenza percorsi TIER_REDLINE."""
    if str(grant_obj.get("allowed_tier") or "") != "TIER_ALL":
        return "tier_c_grant_capability_denied:requires_TIER_ALL"
    if tier_res.get("broker_eligible") is not True:
        return str(tier_res.get("reason") or "tier_c_not_broker_eligible")
    if tier_res.get("tier_redline_paths"):
        return "tier_redline_paths_present"
    return None


def _build_staging_entries_and_deletions(
    root: Path, stg_dir: Path, rel_paths: Sequence[str],
) -> Tuple[List[Tuple[Path, str, Path, bytes, str]], List[Tuple[str, Path]]]:
    del_man = stg_dir / ".deleted_files.json"
    deleted_rels = list(parse_deleted_files_manifest(del_man)) if del_man.is_file() else []
    deleted_set = set(deleted_rels)
    entries: List[Tuple[Path, str, Path, bytes, str]] = []
    for rel in rel_paths:
        if rel in deleted_set:
            continue
        src = stg_dir / rel
        if is_reparse_entry(src) or not src.is_file():
            continue
        raw = src.read_bytes()
        entries.append((src, rel, root / rel, raw, compute_sha256(raw)))
    return entries, [(d, root / d) for d in deleted_rels]


def _verify_tier_c_pre_locks_and_hooks(root: Path, stg_dir: Path, rel_paths: Sequence[str]) -> Optional[str]:
    """Prova 8: verifica pre-lock sui 3 lock impattati e integrita PreToolUse in hooks.json."""
    try:
        impacted = _collect_impacted_existing_locks(root, rel_paths)
        for lk_name, lk_path in impacted.items():
            if lk_name not in _TIER_C_LOCKS:
                continue
            target_dir = _lock_target_dir(root, lk_name)
            if is_reparse_entry(lk_path) or is_reparse_entry(target_dir):
                return f"reparse point vietato su {lk_name}"
            res = verify_oracle_lock_manifest(lk_path, target_dir)
            if not res.get("passed"):
                return f"{lk_name} pre-lock mismatch: {res.get('mismatches', ())[:3]}"
        entries, deletions = _build_staging_entries_and_deletions(root, stg_dir, rel_paths)
        _assert_hooks_json_preserves_pretooluse(entries, deletions)
    except (TwoPhaseCommitError, OSError, ValueError) as exc:
        return str(exc)
    return None


def _verify_unoverlaid_verifier_integrity(root: Path, stg_dir: Path, rel_paths: Sequence[str]) -> Optional[str]:
    """Prova 9: materializza mirror NVMe un-overlaid ed esegue Golden Core canary -I -S."""
    try:
        entries, deletions = _build_staging_entries_and_deletions(root, stg_dir, rel_paths)
        run_golden_core_preswap_canary(root, entries, deletions, is_tier_c=True)
    except (TwoPhaseCommitError, OSError, ValueError) as exc:
        return str(exc)
    return None
