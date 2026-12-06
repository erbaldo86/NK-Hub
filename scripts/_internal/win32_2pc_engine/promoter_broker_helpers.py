# -*- coding: utf-8 -*-
"""Helper Broker Tier A/B, guardie reparse pre-resolve e gate sandbox per promoter."""

from __future__ import annotations

import inspect
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import set_commit_train_seqlock
from _internal.nk_common.paths import is_nk_proget_online_path
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

from . import staging_guards as _guards
from .constants import TwoPhaseCommitError, compute_sha256
from .governance_auth import authorize_governance_override
from .io_and_paths import (
    _assert_no_external_reparse, _extract_patch_notes_headers, _is_reparse_point,
    _validate_win32_canonical_rel_path, _win_long_path,
)
from .post_commit_consolidator import consolidate_post_commit
from .promoter_helpers import collect_staged_payloads, collect_validated_deletions
from .promoter_journal_helpers import _clear_orphaned_seqlock
from .tensor_session_guard import close_active_tensor_session_post_commit
from .tier_classifier import classify_staging_tier


def _safe_reset_seqlock(
    root: Path, key_path: Optional[Union[str, Path]], *, use_clear: bool = False,
) -> None:
    try:
        if use_clear:
            _clear_orphaned_seqlock(root, key_path)
        else:
            set_commit_train_seqlock(root, writing=False, key_path=key_path)
    except (OSError, ValueError, TimeoutError, TwoPhaseCommitError) as exc:
        sys.stderr.write(f"[2PC] Seqlock cleanup non critico fallito: {exc}\n")


def _run_post_commit_consolidation(
    root: Path, *, bid: str, post_consolidate: bool, norm_lane: Optional[str], milestone: Optional[str],
    committed: List[Dict[str, Any]], deleted: List[str], stg_sha: str,
    bl_upd: Optional[Dict[str, Any]], exp_bl_sha: Optional[str], ct_key: Optional[Union[str, Path]],
    pre_lock_valid: bool = True, has_valid_gov_token: bool = False, attested_tier_b: bool = False,
    attested_tier_c: bool = False, pre_refrozen_locks: Sequence[str] = (),
) -> Dict[str, Any]:
    if post_consolidate:
        return consolidate_post_commit(
            root, batch_id=bid or f"batch_{uuid.uuid4().hex[:8]}", lane_id=norm_lane, milestone=milestone,
            committed_files=[c["relative_path"] for c in committed], deleted_files=deleted,
            staging_manifest_sha256=stg_sha, baseline_metrics_update=bl_upd, expected_baseline_sha256=exp_bl_sha,
            key_path=ct_key, pre_lock_valid=pre_lock_valid,
            has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c, pre_refrozen_locks=pre_refrozen_locks,
        )
    close_active_tensor_session_post_commit(root, lane_id=norm_lane)
    return {}


def _best_effort_flush_deferred_z2(root: Path) -> bool:
    """Esegue il flush fail-safe del latch Z2 differito dopo il commit 2PC."""
    try:
        from _internal.nk_common.autonomous_queue import flush_deferred_z2

        return bool(flush_deferred_z2(root))
    except (ImportError, OSError, ValueError, RuntimeError):
        return False


def _attach_sandbox_sig_kw(kw: Dict[str, Any], params: Any, attested_tier_b: bool, sandbox_report: Any) -> None:
    if attested_tier_b and sandbox_report is not None and "require_signature" in params:
        kw["require_signature"] = True


def _invoke_sandbox_evidence_gate(
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]],
    staging_files: List[Path],
    staging_dir: Path,
    root: Path,
    stg_manifest_sha: str,
    *,
    attested_tier_b: bool = False,
) -> None:
    if attested_tier_b and sandbox_report is None:
        raise TwoPhaseCommitError("Promozione Broker Tier B richiede sandbox_report firmato obbligatorio.")
    fn = _guards._validate_sandbox_evidence_in_batch
    params = inspect.signature(fn).parameters
    kw: Dict[str, Any] = {}
    if "repo_root" in params:
        kw["repo_root"] = root
    if "staging_manifest_sha256" in params:
        kw["staging_manifest_sha256"] = stg_manifest_sha
    _attach_sandbox_sig_kw(kw, params, attested_tier_b, sandbox_report)
    fn(sandbox_report, staging_files, staging_dir, **kw)


def _is_broker_tier_a_only_batch(
    root: Path, staging_dir: Path, staging_files: Sequence[Path], deleted_manifest: Path,
) -> bool:
    """True solo se il batch non e vuoto e tutti i file staged/eliminati appartengono a TIER_A."""
    deleted_rels: List[str] = []
    if _is_reparse_point(deleted_manifest):
        return False
    if deleted_manifest.exists():
        try:
            deleted_rels = list(parse_deleted_files_manifest(deleted_manifest))
        except ValueError:
            return False
    rel_paths = [p.relative_to(staging_dir).as_posix() for p in staging_files] + deleted_rels
    if not rel_paths:
        return False
    tier_res = classify_staging_tier(root, rel_paths, staging_dir=staging_dir)
    return (
        tier_res.get("effective_tier") == "TIER_A"
        and not tier_res.get("tier_b_paths")
        and not tier_res.get("tier_c_paths")
        and not tier_res.get("tier_redline_paths")
    )


def _assert_no_reparse_in_rel_chain(root: Path, clean_rel: str) -> Path:
    """Verifica assenza symlink/junction su root e ogni segmento di clean_rel PRIMA di .resolve()."""
    curr = Path(root)
    if _is_reparse_point(curr):
        raise TwoPhaseCommitError(f"Reparse point o junction rilevata sulla root ({curr})")
    for part in clean_rel.split("/"):
        curr = curr / part
        if _is_reparse_point(curr):
            raise TwoPhaseCommitError(f"Reparse point o junction rilevata nel percorso ({curr})")
    return curr


def _assert_broker_tier_eligible(tier_res: Mapping[str, Any], *, attested_tier_c: bool) -> None:
    if tier_res.get("effective_tier") == "TIER_REDLINE" or tier_res.get("tier_redline_paths"):
        raise TwoPhaseCommitError(
            f"TIER_REDLINE_PROMOTION_BLOCKED: percorsi TIER_REDLINE non consentiti: {tier_res.get('tier_redline_paths')}"
        )
    if (tier_res.get("effective_tier") == "TIER_C" or tier_res.get("tier_c_paths")) and not attested_tier_c:
        raise TwoPhaseCommitError(
            f"TIER_C_PROMOTION_BLOCKED: percorsi TIER_C non consentiti con attestazione Broker: {tier_res.get('tier_c_paths')}"
        )
    if not tier_res.get("broker_eligible"):
        raise TwoPhaseCommitError(
            f"TIER_REDLINE_PROMOTION_BLOCKED: batch non idoneo al Broker (effective_tier={tier_res.get('effective_tier')})."
        )


def _verify_broker_tier_b_attestation_strict(
    root: Path, staging_dir: Path, staging_files: Sequence[Path], deleted_rel_paths: Sequence[str],
    reason: Optional[str], governance_token: Optional[str], stg_manifest_sha: str, broker_conv_id: Optional[str],
    *, attested_tier_c: bool = False,
) -> None:
    tok_s = str(governance_token or "").strip()
    if not tok_s.lower().startswith("v2-bound:"):
        raise TwoPhaseCommitError("Promozione Broker Tier B richiede token effimero v2-bound: valido.")
    rel_paths = [p.relative_to(staging_dir).as_posix() for p in staging_files] + list(deleted_rel_paths)
    tier_res = classify_staging_tier(root, rel_paths, staging_dir=staging_dir)
    _assert_broker_tier_eligible(tier_res, attested_tier_c=attested_tier_c)
    authorize_governance_override(
        reason, tok_s, "broker:tier_b", staging_manifest_sha256=stg_manifest_sha,
        conv_id=broker_conv_id, allow_bound_ephemeral=True,
        expected_tier=("TIER_C" if attested_tier_c else "TIER_B"),
    )


def _assert_not_tier_b_forbidden_mutation(rel_norm: str, target_path: Path, *, is_delete: bool, stg_bytes: bytes = b"") -> None:
    name_low = Path(rel_norm).name.lower()
    if is_delete and rel_norm == "nk_tracking/quality_baseline.json":
        raise TwoPhaseCommitError("Promozione Broker Tier B vieta cancellazione di quality_baseline.json.")
    if name_low.startswith("checkpoint_") and name_low.endswith(".json") and _win_long_path(target_path).exists():
        raise TwoPhaseCommitError(f"Promozione Broker Tier B vieta sovrascrittura/cancellazione checkpoint ({rel_norm}).")
    if rel_norm in ("patch_notes.md", "nk_genome/patch_notes.md") and _win_long_path(target_path).exists():
        if is_delete:
            raise TwoPhaseCommitError(f"Promozione Broker Tier B vieta cancellazione storico ({rel_norm}).")
        if _win_long_path(target_path).is_file():
            prod_headers = _extract_patch_notes_headers(_win_long_path(target_path).read_bytes().decode("utf-8-sig", errors="replace"))
            stg_headers = set(_extract_patch_notes_headers(stg_bytes.decode("utf-8-sig", errors="replace")))
            if any(h not in stg_headers for h in prod_headers):
                raise TwoPhaseCommitError(f"Promozione Broker Tier B vieta rimozione header storici ## [...] in {rel_norm}.")


def _collect_tier_b_deletions(deleted_rel_paths: Sequence[str], root: Path, real_root: Path) -> List[Tuple[str, Path]]:
    out: List[Tuple[str, Path]] = []
    for rel_del in deleted_rel_paths:
        clean_rel_del = _validate_win32_canonical_rel_path(rel_del)
        raw_del = _assert_no_reparse_in_rel_chain(root, clean_rel_del)
        del_target = raw_del.resolve()
        _assert_no_external_reparse(del_target, real_root, stop_at=root)
        real_del = Path(os.path.realpath(str(del_target)))
        if is_nk_proget_online_path(del_target) or is_nk_proget_online_path(real_del):
            raise TwoPhaseCommitError(f"[NK_PROGET_ONLINE_READONLY] Cancellazione 2PC vietata sul mirror read-only: {rel_del}")
        if real_del == real_root or real_root not in real_del.parents:
            raise TwoPhaseCommitError(f"Percorso di cancellazione fuori dalla root del repository: {rel_del}")
        _assert_not_tier_b_forbidden_mutation(clean_rel_del.lower(), del_target, is_delete=True)
        out.append((clean_rel_del, del_target))
    return out


def _collect_tier_b_payloads(
    staging_files: Sequence[Path], staging_dir: Path, root: Path, real_root: Path,
) -> List[Tuple[Path, Path, Path, bytes, str]]:
    out: List[Tuple[Path, Path, Path, bytes, str]] = []
    for stg_file in staging_files:
        rel_path = stg_file.relative_to(staging_dir)
        clean_rel = _validate_win32_canonical_rel_path(rel_path)
        raw_prod = _assert_no_reparse_in_rel_chain(root, clean_rel)
        prod_file = raw_prod.resolve()
        _assert_no_external_reparse(prod_file, real_root, stop_at=root)
        real_prod = Path(os.path.realpath(str(prod_file)))
        if is_nk_proget_online_path(prod_file) or is_nk_proget_online_path(real_prod):
            raise TwoPhaseCommitError(f"[NK_PROGET_ONLINE_READONLY] Promozione 2PC vietata sul mirror read-only: {rel_path}")
        if real_prod == real_root or real_root not in real_prod.parents:
            raise TwoPhaseCommitError(f"Percorso di promozione fuori dalla root del repository: {rel_path}")
        stg_bytes = _win_long_path(stg_file).read_bytes()
        _assert_not_tier_b_forbidden_mutation(clean_rel.lower(), prod_file, is_delete=False, stg_bytes=stg_bytes)
        out.append((stg_file, rel_path, prod_file, stg_bytes, compute_sha256(stg_bytes)))
    return out


def _prepare_batch_payloads_and_deletions(
    root: Path, real_root: Path, staging_dir: Path, staging_files: List[Path], deleted_manifest: Path,
    *, attested_tier_b: bool, attested_tier_c: bool = False, allow_governance_override: bool,
    governance_override_reason: Optional[str], overridden_paths: List[str], governance_token: Optional[str],
    stg_manifest_sha: str, broker_conv_id: Optional[str],
) -> Tuple[List[Tuple[str, Path]], List[Tuple[Path, Path, Path, bytes, str]]]:
    if attested_tier_b or attested_tier_c:
        try:
            raw_del = parse_deleted_files_manifest(deleted_manifest)
        except ValueError as exc:
            raise TwoPhaseCommitError(str(exc)) from exc
        _verify_broker_tier_b_attestation_strict(
            root, staging_dir, staging_files, raw_del, governance_override_reason,
            governance_token, stg_manifest_sha, broker_conv_id, attested_tier_c=attested_tier_c,
        )
        return _collect_tier_b_deletions(raw_del, root, real_root), _collect_tier_b_payloads(staging_files, staging_dir, root, real_root)
    validated_deletions = collect_validated_deletions(
        deleted_manifest, root, real_root, bool(allow_governance_override),
        governance_override_reason=governance_override_reason, overridden_out=overridden_paths,
        governance_token=governance_token, staging_manifest_sha256=stg_manifest_sha, conv_id=broker_conv_id,
    )
    staged_payloads = collect_staged_payloads(
        staging_files, staging_dir, root, real_root, bool(allow_governance_override),
        governance_override_reason=governance_override_reason, overridden_out=overridden_paths,
        governance_token=governance_token, staging_manifest_sha256=stg_manifest_sha, conv_id=broker_conv_id,
    )
    return validated_deletions, staged_payloads


def _build_dry_run_result(
    milestone: Optional[str], to_promote: List[Any], unchanged: List[str],
    validated_deletions: List[Tuple[str, Path]], overridden_paths: List[str], stg_manifest_sha: str,
) -> Dict[str, Any]:
    return {
        "status": "DRY_RUN_OK", "passed": True, "dry_run": True, "milestone": milestone,
        "to_promote": [str(rp) for _, rp, _, _, _ in to_promote], "unchanged_files": unchanged,
        "deleted_files": [str(rp) for rp, _ in validated_deletions], "overridden_paths": overridden_paths,
        "staging_manifest_sha256": stg_manifest_sha,
    }
