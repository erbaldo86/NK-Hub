# -*- coding: utf-8 -*-
# [ROLE]: Multi sub-lane consolidator, payload/deletion validators, and staging quarantine.
"""Consolidatore multi sub-lane, quarantena staging e validatori payload/cancellazioni."""

from __future__ import annotations

import importlib
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import (  # noqa: F401
    LANE_CONTAINER_DIRNAME,
    is_lane_container_entry,
    is_reparse_entry,
)
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import assert_safe_staging_ancestors, validate_lane_id
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

from .commit_train_orchestrator import run_commit_train_promote
from .constants import (
    TwoPhaseCommitError,
    _extract_patch_notes_headers,
    _resolve_repo_root,
    _win_long_path,
    compute_sha256,
    is_protected_governance_path,
)
from .governance_auth import authorize_governance_override
from .mutex import Win32NamedMutex
from .sublane_merge_helpers import (  # noqa: F401
    _assert_no_reparse_in_chain,
    _assert_no_reparse_in_rel_chain,
    _assert_not_tier_b_forbidden_mutation,
    _best_effort_release_sid,
    _call_authorize_override,
    _cleanup_after_promote,
    _cleanup_sublanes_entries,
    _collect_sublane_changes,
    _collect_tier_b_deletions,
    _collect_tier_b_payloads,
    _detect_and_collect_disjoint_merge,
    _materialize_parent_verified,
    _materialize_tmp_with_hashes,
    _resolve_confined_repo_target,
    _resolve_explicit_sublanes,
    _resolve_merge_base_seq,
    _resolve_merge_sources_and_parent,
    _restore_parent_staging_snapshot,
    _run_structural_merge_check,
    _snapshot_parent_staging,
    _walk_sublane_writes,
    discover_sublanes,
    is_sublane_of,
)
from .tier_classifier import classify_staging_tier


def _enforce_deletion_governance(
    rel_del: str,
    clean_rel_del: str,
    rel_del_norm: str,
    del_target: Path,
    allow_override: bool,
    reason: Optional[str],
    overridden_out: Optional[List[str]],
    token: Optional[str],
    stg_sha: Optional[str],
    repo_root: Path,
    conv_id: Optional[str],
) -> None:
    del_name_low = Path(rel_del_norm).name.lower()
    is_prot = (
        is_protected_governance_path(rel_del_norm, repo_root=repo_root)
        or rel_del_norm == "nk_tracking/quality_baseline.json"
        or (
            del_name_low.startswith("checkpoint_")
            and del_name_low.endswith(".json")
            and _win_long_path(del_target).exists()
        )
        or (
            rel_del_norm in ("patch_notes.md", "nk_genome/patch_notes.md")
            and _win_long_path(del_target).exists()
        )
    )
    if not is_prot:
        return
    if not allow_override:
        raise TwoPhaseCommitError(
            f"Cancellazione bloccata per file di governance protetto ({rel_del}): "
            "richiesto --allow-governance-override ([RULE-ORACLE-LOCK])."
        )
    _call_authorize_override(reason, token, rel_del, stg_sha, conv_id, repo_root=repo_root)
    if overridden_out is not None:
        overridden_out.append(f"delete:{clean_rel_del}")


def collect_validated_deletions(
    deleted_manifest: Path,
    root: Path,
    real_root: Path,
    allow_governance_override: bool,
    governance_override_reason: Optional[str] = None,
    overridden_out: Optional[List[str]] = None,
    governance_token: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None,
    conv_id: Optional[str] = None,
    precomputed_deleted_rels: Optional[Sequence[str]] = None,
) -> List[Tuple[str, Path]]:
    """Valida .deleted_files.json contro denylist, Online read-only e reparse esterni."""
    if precomputed_deleted_rels is not None:
        deleted_rel_paths = list(precomputed_deleted_rels)
    else:
        try:
            deleted_rel_paths = parse_deleted_files_manifest(deleted_manifest)
        except ValueError as exc:
            raise TwoPhaseCommitError(str(exc)) from exc
    out: List[Tuple[str, Path]] = []
    for rel_del in deleted_rel_paths:
        clean_rel_del, del_target = _resolve_confined_repo_target(
            rel_del, root, real_root, check_rel_chain=True, op_label="Cancellazione"
        )
        _enforce_deletion_governance(
            rel_del,
            clean_rel_del,
            clean_rel_del.lower(),
            del_target,
            allow_governance_override,
            governance_override_reason,
            overridden_out,
            governance_token,
            staging_manifest_sha256,
            root,
            conv_id,
        )
        out.append((clean_rel_del, del_target))
    return out


def _enforce_staged_payload_governance(
    rel_path: Path,
    clean_rel: str,
    rel_norm: str,
    prod_file: Path,
    stg_bytes: bytes,
    allow_governance_override: bool,
    governance_override_reason: Optional[str],
    overridden_out: Optional[List[str]],
    governance_token: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None,
    repo_root: Optional[Path] = None,
    conv_id: Optional[str] = None,
) -> None:
    rel_name_low = Path(rel_norm).name.lower()
    if is_protected_governance_path(rel_norm, repo_root=repo_root) or (
        rel_name_low.startswith("checkpoint_")
        and rel_name_low.endswith(".json")
        and _win_long_path(prod_file).exists()
    ):
        if not allow_governance_override:
            raise TwoPhaseCommitError(
                f"Promozione bloccata per file di governance protetto ({rel_path.as_posix()}): "
                "richiesto --allow-governance-override ([RULE-ORACLE-LOCK])."
            )
        _call_authorize_override(
            governance_override_reason,
            governance_token,
            clean_rel,
            staging_manifest_sha256,
            conv_id,
            repo_root=repo_root,
        )
        if overridden_out is not None:
            overridden_out.append(f"promote:{clean_rel}")
    if (
        rel_norm in ("patch_notes.md", "nk_genome/patch_notes.md")
        and _win_long_path(prod_file).exists()
        and _win_long_path(prod_file).is_file()
    ):
        prod_headers = _extract_patch_notes_headers(
            _win_long_path(prod_file).read_bytes().decode("utf-8-sig", errors="replace")
        )
        stg_headers = set(
            _extract_patch_notes_headers(stg_bytes.decode("utf-8-sig", errors="replace"))
        )
        if missing := [h for h in prod_headers if h not in stg_headers]:
            if not allow_governance_override:
                raise TwoPhaseCommitError(
                    f"Promozione bloccata per {rel_path.as_posix()}: header storici ## [...] "
                    f"rimossi ({missing[0]}); richiesto --allow-governance-override."
                )
            _call_authorize_override(
                governance_override_reason,
                governance_token,
                clean_rel,
                staging_manifest_sha256,
                conv_id,
                repo_root=repo_root,
            )
            if overridden_out is not None:
                overridden_out.append(f"patch_notes_rewrite:{clean_rel}")


def collect_staged_payloads(
    staging_files: List[Path],
    staging_dir: Path,
    root: Path,
    real_root: Path,
    allow_governance_override: bool,
    governance_override_reason: Optional[str] = None,
    overridden_out: Optional[List[str]] = None,
    governance_token: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None,
    conv_id: Optional[str] = None,
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None,
) -> List[Tuple[Path, Path, Path, bytes, str]]:
    """Valida e carica in memoria i payload di staging verificando governance lock, Online e
    PATCH_NOTES.
    """
    out: List[Tuple[Path, Path, Path, bytes, str]] = []
    for stg_file in staging_files:
        rel_path = stg_file.relative_to(staging_dir)
        rel_posix = rel_path.as_posix()
        clean_rel, prod_file = _resolve_confined_repo_target(
            rel_path, root, real_root, check_rel_chain=True, op_label="Promozione"
        )
        if precomputed_digests is not None and rel_posix in precomputed_digests:
            stg_bytes, stg_sha = precomputed_digests[rel_posix]
        else:
            stg_bytes = _win_long_path(stg_file).read_bytes()
            stg_sha = compute_sha256(stg_bytes)
        _enforce_staged_payload_governance(
            rel_path,
            clean_rel,
            clean_rel.lower(),
            prod_file,
            stg_bytes,
            allow_governance_override,
            governance_override_reason,
            overridden_out,
            governance_token=governance_token,
            staging_manifest_sha256=staging_manifest_sha256,
            repo_root=root,
            conv_id=conv_id,
        )
        out.append((stg_file, rel_path, prod_file, stg_bytes, stg_sha))
    return out


def _verify_broker_tier_b_attestation_strict(
    root: Path,
    staging_dir: Path,
    staging_files: Sequence[Path],
    deleted_rel_paths: Sequence[str],
    reason: Optional[str],
    governance_token: Optional[str],
    stg_manifest_sha: str,
    broker_conv_id: Optional[str],
    *,
    attested_tier_c: bool = False,
    precomputed_tier_result: Optional[Dict[str, Any]] = None,
) -> None:
    tok_s = str(governance_token or "").strip()
    if not tok_s.lower().startswith("v2-bound:"):
        raise TwoPhaseCommitError(
            "Promozione Broker Tier B richiede token effimero v2-bound: valido."
        )
    tr = (
        precomputed_tier_result
        if precomputed_tier_result is not None
        else classify_staging_tier(
            root,
            [p.relative_to(staging_dir).as_posix() for p in staging_files]
            + list(deleted_rel_paths),
            staging_dir=staging_dir,
        )
    )
    if tr.get("effective_tier") == "TIER_REDLINE" or tr.get("tier_redline_paths"):
        raise TwoPhaseCommitError(
            "TIER_REDLINE_PROMOTION_BLOCKED: percorsi TIER_REDLINE non consentiti: "
            f"{tr.get('tier_redline_paths')}"
        )
    if (tr.get("effective_tier") == "TIER_C" or tr.get("tier_c_paths")) and not attested_tier_c:
        raise TwoPhaseCommitError(
            "TIER_C_PROMOTION_BLOCKED: percorsi TIER_C non consentiti con attestazione Broker: "
            f"{tr.get('tier_c_paths')}"
        )
    if not tr.get("broker_eligible"):
        raise TwoPhaseCommitError(
            "TIER_REDLINE_PROMOTION_BLOCKED: batch non idoneo al Broker "
            f"(effective_tier={tr.get('effective_tier')})."
        )
    authorize_governance_override(
        reason,
        tok_s,
        "broker:tier_b",
        staging_manifest_sha256=stg_manifest_sha,
        conv_id=broker_conv_id,
        allow_bound_ephemeral=True,
        expected_tier=("TIER_C" if attested_tier_c else "TIER_B"),
        repo_root=root,
    )


def _prepare_batch_payloads_and_deletions(
    root: Path,
    real_root: Path,
    staging_dir: Path,
    staging_files: List[Path],
    deleted_manifest: Path,
    *,
    attested_tier_b: bool,
    attested_tier_c: bool = False,
    allow_governance_override: bool,
    governance_override_reason: Optional[str],
    overridden_paths: List[str],
    governance_token: Optional[str],
    stg_manifest_sha: str,
    broker_conv_id: Optional[str],
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None,
    precomputed_tier_result: Optional[Dict[str, Any]] = None,
    precomputed_deleted_rels: Optional[Sequence[str]] = None,
) -> Tuple[List[Tuple[str, Path]], List[Tuple[Path, Path, Path, bytes, str]]]:
    if attested_tier_b or attested_tier_c:
        if precomputed_deleted_rels is not None:
            raw_del = list(precomputed_deleted_rels)
        else:
            try:
                raw_del = parse_deleted_files_manifest(deleted_manifest)
            except ValueError as exc:
                raise TwoPhaseCommitError(str(exc)) from exc
        _verify_broker_tier_b_attestation_strict(
            root,
            staging_dir,
            staging_files,
            raw_del,
            governance_override_reason,
            governance_token,
            stg_manifest_sha,
            broker_conv_id,
            attested_tier_c=attested_tier_c,
            precomputed_tier_result=precomputed_tier_result,
        )
        return _collect_tier_b_deletions(raw_del, root, real_root), _collect_tier_b_payloads(
            staging_files, staging_dir, root, real_root, precomputed_digests=precomputed_digests
        )
    return (
        collect_validated_deletions(
            deleted_manifest,
            root,
            real_root,
            bool(allow_governance_override),
            governance_override_reason=governance_override_reason,
            overridden_out=overridden_paths,
            governance_token=governance_token,
            staging_manifest_sha256=stg_manifest_sha,
            conv_id=broker_conv_id,
            precomputed_deleted_rels=precomputed_deleted_rels,
        ),
        collect_staged_payloads(
            staging_files,
            staging_dir,
            root,
            real_root,
            bool(allow_governance_override),
            governance_override_reason=governance_override_reason,
            overridden_out=overridden_paths,
            governance_token=governance_token,
            staging_manifest_sha256=stg_manifest_sha,
            conv_id=broker_conv_id,
            precomputed_digests=precomputed_digests,
        ),
    )


def _promote_parent_tree(
    root: Path,
    norm_parent: str,
    *,
    base_seq: int,
    milestone: Optional[str],
    use_commit_train: bool,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    cached_gate_res: Optional[Dict[str, Any]],
    allow_governance_override: bool,
    governance_override_reason: Optional[str],
    governance_token: Optional[str],
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]],
    git_sync: bool,
    verify_baseline: bool,
    key_path: Optional[Union[str, Path]],
    queue_path: Optional[Union[str, Path]],
) -> Tuple[Dict[str, Any], bool]:
    if use_commit_train:
        used_cache = False

        def _adapted_gate(m_dir: Path, v_seq: int) -> Dict[str, Any]:
            nonlocal used_cache
            if (
                not used_cache
                and cached_gate_res is not None
                and base_seq >= 0
                and int(v_seq) == int(base_seq)
            ):
                used_cache = True
                return {**cached_gate_res, "validated_seq": v_seq}
            assert run_combined_gate_fn is not None
            return {**run_combined_gate_fn(m_dir, norm_parent), "validated_seq": v_seq}

        ct_res = run_commit_train_promote(
            repo_root=root,
            lane_id=norm_parent,
            base_seq=base_seq,
            milestone=milestone,
            git_sync=git_sync,
            verify_baseline=verify_baseline,
            cleanup_staging=True,
            run_gates_fn=(_adapted_gate if run_combined_gate_fn is not None else None),
            allow_governance_override=allow_governance_override,
            governance_override_reason=governance_override_reason,
            governance_token=governance_token,
            sandbox_report=sandbox_report,
            key_path=key_path,
            queue_path=queue_path,
        )
        return ct_res.model_dump(), bool(ct_res.passed)
    from .promoter import promote_staging_to_production

    promo_res = promote_staging_to_production(
        repo_root=root,
        lane_id=norm_parent,
        milestone=milestone,
        git_sync=git_sync,
        verify_baseline=verify_baseline,
        cleanup_staging=True,
        allow_governance_override=allow_governance_override,
        governance_override_reason=governance_override_reason,
        governance_token=governance_token,
        sandbox_report=sandbox_report,
        enforce_nonce_replay=True,
    )
    return promo_res, bool(promo_res.get("passed", True))


def _evaluate_pre_promote_gate(
    root: Path,
    tmp_merge: Path,
    norm_parent: str,
    use_commit_train: bool,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    merge_only: bool = False,
) -> Dict[str, Any]:
    if run_combined_gate_fn is not None:
        return run_combined_gate_fn(tmp_merge, norm_parent)
    if merge_only or use_commit_train:
        return _run_structural_merge_check(tmp_merge, norm_parent)
    from _internal.dast_sandbox_runner.e2e_and_audit import run_staging_shadow_verification

    return run_staging_shadow_verification(root, staging_dir=tmp_merge)


def _swap_and_promote_parent(
    root: Path,
    parent_stg: Path,
    norm_parent: str,
    tmp_merge: Path,
    merged_files: Dict[str, Tuple[str, Path]],
    merged_deletes: List[str],
    src_hashes: Dict[str, str],
    sublanes: List[Tuple[str, Path]],
    eff_base_seq: int,
    gate_res: Dict[str, Any],
    *,
    merge_only: bool,
    cleanup_sublanes: bool,
    release_sublanes: bool,
    milestone: Optional[str],
    use_commit_train: bool,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    allow_governance_override: bool,
    governance_override_reason: Optional[str],
    governance_token: Optional[str],
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]],
    git_sync: bool,
    verify_baseline: bool,
    key_path: Optional[Union[str, Path]],
    queue_path: Optional[Union[str, Path]],
) -> Tuple[Optional[Dict[str, Any]], bool, Dict[str, Any]]:
    snap_dir = Path(tempfile.mkdtemp(prefix=f"nk_parent_snap_{norm_parent}_")).resolve()
    try:
        parent_existed = _snapshot_parent_staging(parent_stg, snap_dir)
        try:
            _materialize_parent_verified(
                root, parent_stg, norm_parent, tmp_merge, merged_files, merged_deletes, src_hashes
            )
            if merge_only:
                _cleanup_sublanes_entries(root, sublanes, cleanup_sublanes, release_sublanes)
                return (
                    None,
                    True,
                    {
                        "passed": True,
                        "status": "MERGED_TO_PARENT_STAGING",
                        "parent_lane": norm_parent,
                        "sublanes": [s[0] for s in sublanes],
                        "merged_files": sorted(merged_files.keys()),
                        "merged_deletes": sorted(merged_deletes),
                        "gate_result": gate_res,
                        "promote_result": None,
                    },
                )
            promo_res, promo_ok = _promote_parent_tree(
                root,
                norm_parent,
                base_seq=eff_base_seq,
                milestone=milestone,
                use_commit_train=use_commit_train,
                run_combined_gate_fn=run_combined_gate_fn,
                cached_gate_res=gate_res,
                allow_governance_override=allow_governance_override,
                governance_override_reason=governance_override_reason,
                governance_token=governance_token,
                sandbox_report=sandbox_report,
                git_sync=git_sync,
                verify_baseline=verify_baseline,
                key_path=key_path,
                queue_path=queue_path,
            )
        except Exception:
            _restore_parent_staging_snapshot(parent_stg, snap_dir, parent_existed)
            raise
        if not promo_ok:
            _restore_parent_staging_snapshot(parent_stg, snap_dir, parent_existed)
        else:
            _cleanup_after_promote(root, norm_parent, sublanes, cleanup_sublanes, release_sublanes)
        return promo_res, promo_ok, {}
    finally:
        safe_rmtree(snap_dir)


def _consolidate_sublanes_unlocked(
    root: Path,
    norm_parent: str,
    *,
    sublane_ids: Optional[Sequence[str]],
    base_seq: int,
    milestone: Optional[str],
    use_commit_train: bool,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    cleanup_sublanes: bool,
    release_sublanes: bool,
    allow_governance_override: bool,
    governance_override_reason: Optional[str],
    governance_token: Optional[str],
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]],
    git_sync: bool,
    verify_baseline: bool,
    key_path: Optional[Union[str, Path]],
    queue_path: Optional[Union[str, Path]],
    merge_only: bool,
) -> Dict[str, Any]:
    sublanes = (
        _resolve_explicit_sublanes(root, norm_parent, sublane_ids)
        if sublane_ids is not None
        else discover_sublanes(root, norm_parent)
    )
    if not sublanes:
        return {
            "passed": False,
            "status": "NO_SUBLANES_FOUND",
            "parent_lane": norm_parent,
            "sublanes": [],
        }
    sub_names = [sid for sid, _ in sublanes]
    parent_stg, merge_sources = _resolve_merge_sources_and_parent(root, norm_parent, sublanes)
    merged_files, merged_deletes, conflicts = _detect_and_collect_disjoint_merge(
        root, merge_sources
    )
    if conflicts:
        return {
            "passed": False,
            "status": "SUBLANE_WRITE_CONFLICT",
            "parent_lane": norm_parent,
            "sublanes": sub_names,
            "conflicts": conflicts,
        }
    eff_base_seq, tmp_merge = (
        _resolve_merge_base_seq(root, norm_parent, sub_names, base_seq),
        Path(tempfile.mkdtemp(prefix=f"nk_sublane_merge_{norm_parent}_")).resolve(),
    )
    try:
        src_hashes = _materialize_tmp_with_hashes(root, tmp_merge, merged_files, merged_deletes)
        gate_res = _evaluate_pre_promote_gate(
            root,
            tmp_merge,
            norm_parent,
            use_commit_train,
            run_combined_gate_fn,
            merge_only=merge_only,
        )
        if not bool(gate_res.get("passed")):
            return {
                "passed": False,
                "status": "COMBINED_GATE_FAILED",
                "parent_lane": norm_parent,
                "sublanes": sub_names,
                "gate_result": gate_res,
            }
        assert_safe_staging_ancestors(root / ".staging", parent_stg, uses_lane=True)
        _assert_no_reparse_in_chain(root, parent_stg, "parent staging")
        promo_res, promo_ok, merge_only_res = _swap_and_promote_parent(
            root,
            parent_stg,
            norm_parent,
            tmp_merge,
            merged_files,
            merged_deletes,
            src_hashes,
            sublanes,
            eff_base_seq,
            gate_res,
            merge_only=merge_only,
            cleanup_sublanes=cleanup_sublanes,
            release_sublanes=release_sublanes,
            milestone=milestone,
            use_commit_train=use_commit_train,
            run_combined_gate_fn=run_combined_gate_fn,
            allow_governance_override=allow_governance_override,
            governance_override_reason=governance_override_reason,
            governance_token=governance_token,
            sandbox_report=sandbox_report,
            git_sync=git_sync,
            verify_baseline=verify_baseline,
            key_path=key_path,
            queue_path=queue_path,
        )
        if merge_only_res:
            return merge_only_res
    finally:
        safe_rmtree(tmp_merge)
    return {
        "passed": promo_ok,
        "status": "CONSOLIDATED_PROMOTED"
        if promo_ok
        else str((promo_res or {}).get("status") or "PROMOTE_FAILED"),
        "parent_lane": norm_parent,
        "sublanes": sub_names,
        "merged_files": sorted(merged_files.keys()),
        "gate_result": gate_res,
        "promote_result": promo_res,
    }


def consolidate_sublanes_and_promote(
    repo_root: Optional[Union[str, Path]],
    parent_lane: str,
    *,
    sublane_ids: Optional[Sequence[str]] = None,
    base_seq: int = -1,
    milestone: Optional[str] = None,
    use_commit_train: bool = True,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]] = None,
    cleanup_sublanes: bool = True,
    release_sublanes: bool = True,
    allow_governance_override: bool = False,
    governance_override_reason: Optional[str] = None,
    governance_token: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None,
    git_sync: bool = False,
    verify_baseline: bool = False,
    key_path: Optional[Union[str, Path]] = None,
    queue_path: Optional[Union[str, Path]] = None,
    merge_only: bool = False,
) -> Dict[str, Any]:
    """Fonde le sub-lane disgiunte su NVMe sotto mutex atomico preservando parent_stg e verifica
    SHA-256.
    """
    root, norm_parent = _resolve_repo_root(repo_root), validate_lane_id(parent_lane)
    with Win32NamedMutex(
        f"Local\\NK_SublaneMerge_{repo_path_hash12(root)}_{norm_parent}",
        timeout_ms=15000,
        is_path=False,
    ):
        return _consolidate_sublanes_unlocked(
            root,
            norm_parent,
            sublane_ids=sublane_ids,
            base_seq=base_seq,
            milestone=milestone,
            use_commit_train=use_commit_train,
            run_combined_gate_fn=run_combined_gate_fn,
            cleanup_sublanes=cleanup_sublanes,
            release_sublanes=release_sublanes,
            allow_governance_override=allow_governance_override,
            governance_override_reason=governance_override_reason,
            governance_token=governance_token,
            sandbox_report=sandbox_report,
            git_sync=git_sync,
            verify_baseline=verify_baseline,
            key_path=key_path,
            queue_path=queue_path,
            merge_only=merge_only,
        )


_LAZY_EXPORT_MAP = {
    "promote_staging_to_production": (
        "_internal.win32_2pc_engine.promoter",
        "promote_staging_to_production",
    )
}


def __getattr__(name: str) -> Any:
    if (target := _LAZY_EXPORT_MAP.get(name)) is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(target[0]), target[1])


__all__ = [
    "LANE_CONTAINER_DIRNAME",
    "collect_staged_payloads",
    "collect_validated_deletions",
    "consolidate_sublanes_and_promote",
    "discover_sublanes",
    "is_lane_container_entry",
    "is_reparse_entry",
    "is_sublane_of",
    "promote_staging_to_production",
]
