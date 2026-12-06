# -*- coding: utf-8 -*-
"""Verifica pre-swap e refreeze atomico O(|batch|) dei 3 lock non-holdout in L1."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.oracle_lock import (
    build_oracle_lock_payload_dict,  # noqa: F401
    compute_lf_sha256,  # noqa: F401
    compute_lf_sha256_bytes,  # noqa: F401
    has_oracle_sibling_scope,  # noqa: F401
    verify_oracle_lock_manifest,
    write_oracle_lock_manifest,
)
from _internal.nk_common.staging_manifest import is_reparse_entry, no_dup_pairs_hook  # noqa: F401
from _internal.nk_common.win32_mutex import get_named_mutex_name
from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

from .constants import TwoPhaseCommitError, compute_sha256, is_protected_governance_path  # noqa: F401
from .governance_auth import resolve_governance_hmac_key_path
from .lock_refreeze_helpers import (  # noqa: F401
    _GENOME_EXCLUDED_LOW,
    _IGNORED_NAMES_LOW,
    _IGNORED_PARTS_LOW,
    _IGNORED_SUFFIXES,
    _apply_committed_rel_to_map,
    _apply_staged_bytes_to_map,
    _assert_no_forbidden_sibling_keys,
    _assert_no_reparse_rel_chain,
    _build_single_refrozen_lock_entry,
    _collect_filtered_impacted_locks,
    _collect_impacted_existing_locks,
    _has_unsafe_rel_parts,
    _is_ignored_rel,
    _lock_target_dir,
    _map_genome_oracle_key,
    _map_oracle_lock_key,
    _map_rel_to_lock_keys,
    _map_sibling_oracle_key,
    _normalize_rel,
    _read_existing_lock_files_map,
)
from .tier_classifier import classify_staging_tier

REFREEZABLE_LOCKS: Tuple[str, str, str] = ("oracle_lock.json", "governance_lock.json", "tensor_rsi_lock.json")


@contextlib.contextmanager
def acquire_sorted_oracle_mutexes(res_root: Path, lock_names: Sequence[str]) -> Iterator[None]:
    """Acquisisce i mutex Local\\NK_OracleLock_* in ordine lessicografico canonico evitando deadlock."""
    mutex_names = sorted({
        get_named_mutex_name(_lock_target_dir(res_root, name).resolve(), "Local\\NK_OracleLock", chars=12)
        for name in lock_names
    })
    with contextlib.ExitStack() as stack:
        for m_name in mutex_names:
            stack.enter_context(FailClosedNamedMutex(m_name, wait_ms=5000))
        yield


@contextlib.contextmanager
def acquire_impacted_oracle_mutexes(root: Path, rel_paths: Sequence[str]) -> Iterator[List[str]]:
    """Acquisisce in modo continuo i mutex ordinati dei lock esistenti impattati da rel_paths."""
    res_root = Path(root).resolve()
    impacted_names = sorted(_collect_impacted_existing_locks(res_root, rel_paths).keys())
    if not impacted_names:
        yield []
        return
    with acquire_sorted_oracle_mutexes(res_root, impacted_names):
        yield impacted_names


def _assert_tier_b_refreeze_ok(
    res_root: Path, rel_paths: Sequence[str], staging_dir: Optional[Path] = None,
) -> None:
    tier_res = classify_staging_tier(res_root, rel_paths, staging_dir=staging_dir)
    if tier_res.get("effective_tier") == "TIER_REDLINE" or tier_res.get("tier_redline_paths"):
        raise TwoPhaseCommitError(
            "TIER_REDLINE_REFREEZE_DENIED: percorsi TIER_REDLINE vietati con attestazione Tier B."
        )
    if tier_res.get("effective_tier") == "TIER_C" or tier_res.get("tier_c_paths"):
        raise TwoPhaseCommitError(
            "GOVERNANCE_LOCK_REFREEZE_DENIED: percorsi TIER_C vietati con sola attestazione Tier B."
        )


def _assert_tier_c_refreeze_ok(
    res_root: Path, rel_paths: Sequence[str], staging_dir: Optional[Path] = None,
) -> None:
    tier_res = classify_staging_tier(res_root, rel_paths, staging_dir=staging_dir)
    if (
        tier_res.get("effective_tier") == "TIER_REDLINE"
        or tier_res.get("tier_redline_paths")
        or not tier_res.get("broker_eligible")
    ):
        raise TwoPhaseCommitError(
            "TIER_REDLINE_REFREEZE_DENIED: percorsi TIER_REDLINE vietati anche con attestazione Tier C."
        )


def assert_refreeze_authorized(
    res_root: Path,
    rel_paths: Sequence[str],
    *,
    has_valid_gov_token: bool,
    attested_tier_b: bool = False,
    attested_tier_c: bool = False,
    staging_dir: Optional[Path] = None,
) -> None:
    """Verifica autorizzazione refreeze (token governance, Tier C o Tier B senza TIER_C)."""
    if has_valid_gov_token:
        return
    if attested_tier_c:
        _assert_tier_c_refreeze_ok(res_root, rel_paths, staging_dir=staging_dir)
        return
    if attested_tier_b:
        _assert_tier_b_refreeze_ok(res_root, rel_paths, staging_dir=staging_dir)
        return
    if any(is_protected_governance_path(r, repo_root=res_root) for r in rel_paths):
        raise TwoPhaseCommitError(
            "GOVERNANCE_LOCK_REFREEZE_DENIED: token governance valido richiesto per refreeze su tests/ o governance."
        )


def _verify_impacted_map_locked(res_root: Path, impacted: Dict[str, Path]) -> Dict[str, bool]:
    verified: Dict[str, bool] = {}
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        for lock_name in REFREEZABLE_LOCKS:
            if lock_name not in impacted:
                continue
            lock_file, target_dir = impacted[lock_name], _lock_target_dir(res_root, lock_name)
            if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
                raise TwoPhaseCommitError(f"PRE_SWAP_ORACLE_LOCK_REPARSE: {lock_name}")
            current_map = _hash_target_files(target_dir, exclude_paths={lock_file.resolve()})
            res = verify_oracle_lock_manifest(lock_file, target_dir, current_map=current_map)
            if not res.get("passed"):
                raise TwoPhaseCommitError(f"PRE_SWAP_ORACLE_LOCK_INVALID: {lock_name} non valido prima del commit")
            verified[lock_name] = True
    return verified


def verify_impacted_locks_pre_swap(
    root: Path,
    rel_paths: Sequence[str],
    *,
    has_valid_gov_token: Optional[bool] = None,
    attested_tier_b: bool = False,
    attested_tier_c: bool = False,
    staging_dir: Optional[Path] = None,
) -> Dict[str, bool]:
    """Verifica i lock esistenti impattati e l'autorizzazione al refreeze prima dello swap."""
    res_root = Path(root).resolve()
    impacted = _collect_impacted_existing_locks(res_root, rel_paths)
    if not impacted:
        return {}
    if has_valid_gov_token is not None or attested_tier_b or attested_tier_c:
        assert_refreeze_authorized(
            res_root, rel_paths, has_valid_gov_token=bool(has_valid_gov_token),
            attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir,
        )
    return _verify_impacted_map_locked(res_root, impacted)


def _apply_refreeze_batch(
    res_root: Path, impacted: Dict[str, Path], committed_rels: Sequence[str], deleted_rels: Sequence[str],
) -> List[str]:
    updated: List[str] = []
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        for lock_name in sorted(impacted.keys()):
            _apply_single_lock_refreeze(res_root, lock_name, impacted[lock_name], committed_rels, deleted_rels)
            updated.append(lock_name)
    return updated


def prepare_refrozen_lock_payloads(
    root: Path,
    staged_entries: Sequence[Tuple[str, bytes]],
    deleted_rels: Sequence[str],
    *,
    pre_lock_valid: bool,
    has_valid_gov_token: bool,
    attested_tier_b: bool = False,
    attested_tier_c: bool = False,
    staging_dir: Optional[Path] = None,
) -> List[Tuple[str, str, Path, bytes, str]]:
    """Pre-computa in RAM i manifest aggiornati dei 3 REFREEZABLE_LOCKS per co-swap atomico nel journal."""
    res_root = Path(root).resolve()
    all_rels = [rel for rel, _ in staged_entries] + list(deleted_rels)
    skip_explicit = [f"nk_tracking/{k}".split("/", 1)[1] for k in REFREEZABLE_LOCKS if f"nk_tracking/{k}".lower() in {Path(str(r)).as_posix().lower() for r in all_rels}]
    impacted = _collect_filtered_impacted_locks(res_root, all_rels, skip_explicit)
    if not impacted:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError("PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non valido pre-swap.")
    assert_refreeze_authorized(
        res_root, all_rels, has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir,
    )
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        return [
            _build_single_refrozen_lock_entry(res_root, lock_name, impacted[lock_name], staged_entries, deleted_rels)
            for lock_name in sorted(impacted.keys())
        ]


def _apply_single_lock_refreeze(
    res_root: Path, lock_name: str, lock_file: Path,
    committed_rels: Sequence[str], deleted_rels: Sequence[str],
) -> None:
    target_dir = _lock_target_dir(res_root, lock_name)
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lock_name}")
    with acquire_sorted_oracle_mutexes(res_root, [lock_name]):
        files_map = _read_existing_lock_files_map(lock_file)
        for rel in committed_rels:
            _apply_committed_rel_to_map(res_root, lock_name, rel, files_map)
        for rel in deleted_rels:
            if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is not None:
                files_map.pop(lock_key, None)
        _assert_no_forbidden_sibling_keys(res_root, lock_name, files_map)
        write_kw = (
            {"sign_hmac": True, "hmac_key_path": resolve_governance_hmac_key_path()}
            if lock_name == "governance_lock.json"
            else {}
        )
        res = write_oracle_lock_manifest(lock_file, target_dir, dict(sorted(files_map.items())), **write_kw)
        if not res.get("passed"):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lock_name}: {res.get('error')}")


def refreeze_impacted_locks_atomic(
    root: Path, committed_rels: Sequence[str], deleted_rels: Sequence[str],
    *, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool = False,
    attested_tier_c: bool = False, staging_dir: Optional[Path] = None, skip_locks: Sequence[str] = (),
) -> List[str]:
    """Aggiorna in O(|batch|) i soli lock esistenti impattati sotto mutex fail-closed."""
    res_root = Path(root).resolve()
    all_rels = list(committed_rels) + list(deleted_rels)
    impacted = _collect_filtered_impacted_locks(res_root, all_rels, skip_locks)
    if not impacted:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError("PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non valido pre-swap.")
    assert_refreeze_authorized(
        res_root, all_rels, has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir,
    )
    return _apply_refreeze_batch(res_root, impacted, committed_rels, deleted_rels)
