# -*- coding: utf-8 -*-
# [ROLE]: Pre-swap oracle lock verification, O(|batch|) atomic refreeze, and NVMe snapshots.
"""Verifica pre-swap, refreeze atomico O(|batch|) dei lock non-holdout e snapshot NVMe."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, get_named_mutex_name
from _internal.nk_common.oracle_lock import (
    build_oracle_lock_payload_dict,
    compute_lf_sha256,
    scan_directory_lf_hashes,
    verify_oracle_lock_manifest,
    write_oracle_lock_manifest,
)

from .constants import (  # noqa: F401
    TwoPhaseCommitError,
    _atomic_write_bytes,
    _win_long_path,
    compute_crc32,
    compute_sha256,
    is_protected_governance_path,
)
from .governance_auth import resolve_governance_hmac_key_path
from .lock_refreeze_index import (  # noqa: F401
    REFREEZABLE_LOCKS,
    _GOV_SEAL_REL_LOW,
    _IGNORED_NAMES_LOW,
    _IGNORED_PARTS_LOW,
    _IGNORED_SUFFIXES,
    _INTERNAL_INDEX_NAME,
    _INTERNAL_INDEX_REL,
    _INTERNAL_INDEX_SCHEMA_VERSION,
    _apply_committed_rel_to_map,
    _apply_single_gov_extra_key,
    _apply_staged_bytes_to_map,
    _assert_no_forbidden_sibling_keys,
    _assert_no_reparse_rel_chain,
    _build_gov_extra_map_nc,
    _build_internal_integrity_index_entry,
    _classify_internal_index_rel,
    _eval_gov_extra_tuple,
    _extract_gov_extra_files_from_source,
    _has_unsafe_rel_parts,
    _is_ignored_rel,
    _is_pinned_subset_lock,
    _lock_target_dir,
    _lookup_gov_extra_key,
    _lr_is_reparse,
    _make_internal_index_item,
    _map_oracle_lock_key,
    _map_rel_to_lock_keys,
    _normalize_rel,
    _pop_index_key,
    _prune_excluded_oracle_keys,
    _read_existing_lock_files_map,
    _resolve_disk_gov_extra,
    _resolve_gov_extra_files,
    _resolve_internal_index_target,
    _resolve_lock_target_for_rel,
    _sync_staged_gov_extra_entries,
)
from .rollback_snapshots import (  # noqa: F401
    _BATCH_ID_RE,
    _MUTEX_WAIT_MS,
    _SNAP_DOMAIN_PREFIX,
    _assert_no_reparse_snap,
    _compute_snapshot_hmac,
    _copy_entry_preimage,
    _load_verified_snapshot_manifest,
    _resolve_repo_snapshot_root,
    _resolve_source_preimage,
    _restore_durable_rollback_snapshot_with_cb,
    _snapshot_sort_key,
    _validate_batch_id,
    _verify_snapshot_preimage_entry,
    list_rollback_snapshots,
    save_durable_rollback_snapshot,
)
from .tier_classifier import classify_staging_tier

_hash_target_files: Any = None


def _get_hash_target_files() -> Any:
    global _hash_target_files
    if _hash_target_files is None:
        from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files as _fn

        _hash_target_files = _fn
    return _hash_target_files


def _eff_gov_extra_map(
    root: Path, gov_extra_map: Optional[Mapping[str, str]]
) -> Optional[Mapping[str, str]]:
    return (
        gov_extra_map
        if gov_extra_map is not None
        else _disk_gov_ctx(Path(root).resolve(), "governance_lock.json")[2]
    )


def _collect_impacted_existing_locks(
    root: Path, rel_paths: Sequence[str], *, gov_extra_map: Optional[Mapping[str, str]] = None
) -> Dict[str, Path]:
    impacted: Dict[str, Path] = {}
    gmap = _eff_gov_extra_map(root, gov_extra_map)
    for rel in rel_paths:
        for lock_name in _map_rel_to_lock_keys(root, rel, gov_extra_map=gmap):
            if lock_name not in impacted and (lf := root / "nk_tracking" / lock_name).is_file():
                impacted[lock_name] = lf
    return impacted


def _collect_filtered_impacted_locks(
    res_root: Path,
    all_rels: Sequence[str],
    skip_locks: Sequence[str],
    *,
    gov_extra_map: Optional[Mapping[str, str]] = None,
) -> Dict[str, Path]:
    skip_set = {str(s) for s in skip_locks if str(s)}
    return {
        k: v
        for k, v in _collect_impacted_existing_locks(
            res_root, all_rels, gov_extra_map=gov_extra_map
        ).items()
        if k not in skip_set
    }


def _lock_entries_match_disk(
    res_root: Path,
    lock_name: str,
    committed_rels: Sequence[str],
    deleted_rels: Sequence[str],
    files_map: Dict[str, str],
    *,
    pinned_subset: bool = False,
    gov_extra_map: Optional[Mapping[str, str]] = None,
) -> bool:
    for rel in committed_rels:
        if (
            resolved := _resolve_lock_target_for_rel(
                res_root, lock_name, rel, gov_extra_map=gov_extra_map
            )
        ) is not None:
            lk, fp = resolved
            if pinned_subset and lk not in files_map:
                continue
            if files_map.get(lk) != (compute_lf_sha256(fp) if fp.is_file() else None):
                return False
    return not any(
        (lk := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gov_extra_map).get(lock_name))
        is not None
        and lk in files_map
        for rel in deleted_rels
    )


def _disk_gov_ctx(
    res_root: Path, lock_name: str
) -> Tuple[Tuple[str, ...], bool, Optional[Dict[str, str]]]:
    if lock_name != "governance_lock.json":
        return (), False, None
    ext, from_disk = _resolve_disk_gov_extra(res_root)
    return ext, from_disk, _build_gov_extra_map_nc(ext)


def _disk_gov_cur_map(
    res_root: Path, tdir: Path, ext: Tuple[str, ...], from_disk: bool
) -> Optional[Dict[str, str]]:
    if not from_disk:
        return None
    try:
        cmap = scan_directory_lf_hashes(tdir)
    except ValueError as exc:
        raise TwoPhaseCommitError(f"PRE_SWAP_ORACLE_LOCK_REPARSE: {exc}") from exc
    _sync_staged_gov_extra_entries(res_root, "governance_lock.json", cmap, (), (), ext, True)
    return cmap


def _pre_swap_cur_map(res_root: Path, lk: str, lfile: Path, tdir: Path) -> Optional[Dict[str, str]]:
    if lk != "governance_lock.json":
        return _get_hash_target_files()(tdir, exclude_paths={lfile.resolve()})
    ext, from_disk, _ = _disk_gov_ctx(res_root, lk)
    return _disk_gov_cur_map(res_root, tdir, ext, from_disk)


def is_explicitly_promoted_lock_coherent(
    root: Path, lock_name: str, committed_rels: Sequence[str], deleted_rels: Sequence[str]
) -> bool:
    """
    True se lock_name e stato promosso esplicitamente in committed_rels ed e gia coerente su disco.
    """
    res_root = Path(root).resolve()
    if f"nk_tracking/{lock_name}".lower() not in {
        _normalize_rel(r).lower() for r in committed_rels
    }:
        return False
    lock_file, target_dir = (
        res_root / "nk_tracking" / lock_name,
        _lock_target_dir(res_root, lock_name),
    )
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir) or not lock_file.is_file():
        return False
    try:
        ext, from_disk, gmap = _disk_gov_ctx(res_root, lock_name)
        if not _lock_entries_match_disk(
            res_root,
            lock_name,
            committed_rels,
            deleted_rels,
            _read_existing_lock_files_map(lock_file),
            pinned_subset=_is_pinned_subset_lock(lock_file),
            gov_extra_map=gmap,
        ):
            return False
        cur_map = _disk_gov_cur_map(res_root, target_dir, ext, from_disk)
        return bool(
            verify_oracle_lock_manifest(
                lock_file,
                target_dir,
                current_map=cur_map,
                require_hmac=(lock_name == "governance_lock.json"),
            ).get("passed")
        )
    except (OSError, ValueError, TwoPhaseCommitError):
        return False


def _build_single_refrozen_lock_entry(
    res_root: Path,
    lk: str,
    lfile: Path,
    stg: Sequence[Tuple[str, bytes]],
    dels: Sequence[str],
    *,
    gmap: Optional[Mapping[str, str]] = None,
    gfiles: Optional[Tuple[str, ...]] = None,
    gfrom: bool = False,
) -> Tuple[str, str, Path, bytes, str]:
    tdir = _lock_target_dir(res_root, lk)
    if _lr_is_reparse(lfile) or _lr_is_reparse(tdir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lk}")
    fmap, pinned = _read_existing_lock_files_map(lfile), _is_pinned_subset_lock(lfile)
    _prune_excluded_oracle_keys(lk, fmap)
    for rel, raw in stg:
        _apply_staged_bytes_to_map(
            res_root, lk, rel, raw, fmap, pinned_subset=pinned, gov_extra_map=gmap
        )
    for rel in dels:
        if (k := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gmap).get(lk)) is not None:
            fmap.pop(k, None)
    _sync_staged_gov_extra_entries(res_root, lk, fmap, stg, dels, gfiles, gfrom)
    _assert_no_forbidden_sibling_keys(res_root, lk, fmap)
    if not fmap:
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lk}: empty_files_map")
    gov_kp = (
        resolve_governance_hmac_key_path(repo_root=res_root)
        if lk == "governance_lock.json"
        else None
    )
    payload = build_oracle_lock_payload_dict(
        lfile, tdir, dict(sorted(fmap.items())), sign_hmac=False, hmac_key_path=gov_kp
    )
    if pinned:
        payload["mode"] = "pinned_subset"
    raw_b = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    return (lk, f"nk_tracking/{lk}", lfile, raw_b, compute_sha256(raw_b))


@contextlib.contextmanager
def acquire_sorted_oracle_mutexes(res_root: Path, lock_names: Sequence[str]) -> Iterator[None]:
    """
    Acquisisce i mutex Local\\NK_OracleLock_* in ordine lessicografico canonico evitando deadlock.
    """
    mutex_names = sorted(
        {
            get_named_mutex_name(
                _lock_target_dir(res_root, name).resolve(), "Local\\NK_OracleLock", chars=12
            )
            for name in lock_names
        }
    )
    with contextlib.ExitStack() as stack:
        for m_name in mutex_names:
            stack.enter_context(FailClosedNamedMutex(m_name, wait_ms=5000))
        yield


@contextlib.contextmanager
def acquire_impacted_oracle_mutexes(root: Path, rel_paths: Sequence[str]) -> Iterator[List[str]]:
    """Acquisisce in modo continuo i mutex ordinati dei lock esistenti impattati da rel_paths."""
    res_root, all_low = Path(root).resolve(), {_normalize_rel(r).lower() for r in rel_paths}
    names = set(_collect_impacted_existing_locks(res_root, rel_paths).keys())
    if _resolve_internal_index_target(res_root, rel_paths, all_low) is not None:
        names.add(_INTERNAL_INDEX_NAME)
    impacted_names = sorted(names)
    if not impacted_names:
        yield []
        return
    with acquire_sorted_oracle_mutexes(res_root, impacted_names):
        yield impacted_names


def _assert_tier_b_refreeze_ok(
    res_root: Path, rel_paths: Sequence[str], staging_dir: Optional[Path] = None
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
    res_root: Path, rel_paths: Sequence[str], staging_dir: Optional[Path] = None
) -> None:
    tier_res = classify_staging_tier(res_root, rel_paths, staging_dir=staging_dir)
    if (
        tier_res.get("effective_tier") == "TIER_REDLINE"
        or tier_res.get("tier_redline_paths")
        or not tier_res.get("broker_eligible")
    ):
        raise TwoPhaseCommitError(
            (
                "TIER_REDLINE_REFREEZE_DENIED: percorsi TIER_REDLINE vietati anche con "
                "attestazione Tier C."
            )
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
            (
                "GOVERNANCE_LOCK_REFREEZE_DENIED: token governance valido richiesto per "
                "refreeze su tests/ o governance."
            )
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
            current_map = _pre_swap_cur_map(res_root, lock_name, lock_file, target_dir)
            if not verify_oracle_lock_manifest(
                lock_file,
                target_dir,
                current_map=current_map,
                require_hmac=(lock_name == "governance_lock.json"),
            ).get("passed"):
                raise TwoPhaseCommitError(
                    f"PRE_SWAP_ORACLE_LOCK_INVALID: {lock_name} non valido prima del commit"
                )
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
            res_root,
            rel_paths,
            has_valid_gov_token=bool(has_valid_gov_token),
            attested_tier_b=attested_tier_b,
            attested_tier_c=attested_tier_c,
            staging_dir=staging_dir,
        )
    return _verify_impacted_map_locked(res_root, impacted)


def _build_all_refrozen_entries(
    res_root: Path,
    impacted: Dict[str, Path],
    idx_file: Optional[Path],
    stg: Sequence[Tuple[str, bytes]],
    dels: Sequence[str],
    gmap: Mapping[str, str],
    gfiles: Tuple[str, ...],
    gfrom: bool,
) -> List[Tuple[str, str, Path, bytes, str]]:
    mlocks = list(impacted.keys()) + ([_INTERNAL_INDEX_NAME] if idx_file is not None else [])
    with acquire_sorted_oracle_mutexes(res_root, mlocks):
        entries = [
            _build_single_refrozen_lock_entry(
                res_root, lk, impacted[lk], stg, dels, gmap=gmap, gfiles=gfiles, gfrom=gfrom
            )
            for lk in sorted(impacted.keys())
        ]
        if idx_file is not None:
            entries.append(_build_internal_integrity_index_entry(res_root, idx_file, stg, dels))
        return entries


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
    """Pre-computa in RAM i manifest aggiornati dei 2 REFREEZABLE_LOCKS e dell'indice interno per
    co-swap atomico.
    """
    res_root = Path(root).resolve()
    all_rels = [rel for rel, _ in staged_entries] + list(deleted_rels)
    all_low = {_normalize_rel(r).lower() for r in all_rels}
    gov_extra_files, gov_from_staged = _resolve_gov_extra_files(staged_entries, res_root=res_root)
    gov_extra_map = _build_gov_extra_map_nc(gov_extra_files)
    skip_explicit = [k for k in REFREEZABLE_LOCKS if f"nk_tracking/{k}".lower() in all_low]
    impacted = _collect_filtered_impacted_locks(
        res_root, all_rels, skip_explicit, gov_extra_map=gov_extra_map
    )
    idx_file = _resolve_internal_index_target(res_root, all_rels, all_low)
    if not impacted and idx_file is None:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError(
            (
                "PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non "
                "valido pre-swap."
            )
        )
    assert_refreeze_authorized(
        res_root,
        all_rels,
        has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b,
        attested_tier_c=attested_tier_c,
        staging_dir=staging_dir,
    )
    return _build_all_refrozen_entries(
        res_root,
        impacted,
        idx_file,
        staged_entries,
        deleted_rels,
        gov_extra_map,
        gov_extra_files,
        gov_from_staged,
    )


def _apply_single_lock_refreeze(
    res_root: Path,
    lock_name: str,
    lock_file: Path,
    committed_rels: Sequence[str],
    deleted_rels: Sequence[str],
) -> None:
    target_dir = _lock_target_dir(res_root, lock_name)
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lock_name}")
    ext, from_disk, gmap = _disk_gov_ctx(res_root, lock_name)
    with acquire_sorted_oracle_mutexes(res_root, [lock_name]):
        files_map, pinned_sub = (
            _read_existing_lock_files_map(lock_file),
            _is_pinned_subset_lock(lock_file),
        )
        _prune_excluded_oracle_keys(lock_name, files_map)
        for rel in committed_rels:
            _apply_committed_rel_to_map(
                res_root, lock_name, rel, files_map, pinned_subset=pinned_sub, gov_extra_map=gmap
            )
        for rel in deleted_rels:
            if (
                lock_key := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gmap).get(lock_name)
            ) is not None:
                files_map.pop(lock_key, None)
        _sync_staged_gov_extra_entries(
            res_root, lock_name, files_map, (), deleted_rels, ext, from_disk
        )
        _assert_no_forbidden_sibling_keys(res_root, lock_name, files_map)
        if pinned_sub:
            res: Dict[str, Any] = {"passed": False, "error": "empty_files_map"}
            if files_map:
                payload = build_oracle_lock_payload_dict(
                    lock_file, target_dir, dict(sorted(files_map.items()))
                )
                payload["mode"] = "pinned_subset"
                ok, err = atomic_write_json(
                    lock_file, payload, indent=2, ensure_ascii=False, reparse_check=is_reparse_entry
                )
                res = {"passed": ok, "error": err}
        else:
            write_kw = (
                {
                    "sign_hmac": True,
                    "hmac_key_path": resolve_governance_hmac_key_path(repo_root=res_root),
                }
                if lock_name == "governance_lock.json"
                else {}
            )
            res = write_oracle_lock_manifest(
                lock_file, target_dir, dict(sorted(files_map.items())), **write_kw
            )
        if not res.get("passed"):
            raise TwoPhaseCommitError(
                f"ORACLE_LOCK_REFREEZE_FAILED: {lock_name}: {res.get('error')}"
            )


def _refreeze_impacted_under_lock(
    res_root: Path,
    impacted: Dict[str, Path],
    committed_rels: Sequence[str],
    deleted_rels: Sequence[str],
) -> List[str]:
    updated: List[str] = []
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        for lock_name in sorted(impacted.keys()):
            _apply_single_lock_refreeze(
                res_root, lock_name, impacted[lock_name], committed_rels, deleted_rels
            )
            updated.append(lock_name)
    return updated


def refreeze_impacted_locks_atomic(
    root: Path,
    committed_rels: Sequence[str],
    deleted_rels: Sequence[str],
    *,
    pre_lock_valid: bool,
    has_valid_gov_token: bool,
    attested_tier_b: bool = False,
    attested_tier_c: bool = False,
    staging_dir: Optional[Path] = None,
    skip_locks: Sequence[str] = (),
) -> List[str]:
    """Aggiorna in O(|batch|) i soli lock esistenti impattati sotto mutex fail-closed."""
    res_root, all_rels = Path(root).resolve(), list(committed_rels) + list(deleted_rels)
    impacted = {
        lk: lf
        for lk, lf in _collect_filtered_impacted_locks(res_root, all_rels, skip_locks).items()
        if not is_explicitly_promoted_lock_coherent(res_root, lk, committed_rels, deleted_rels)
    }
    if not impacted:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError(
            (
                "PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non "
                "valido pre-swap."
            )
        )
    assert_refreeze_authorized(
        res_root,
        all_rels,
        has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b,
        attested_tier_c=attested_tier_c,
        staging_dir=staging_dir,
    )
    return _refreeze_impacted_under_lock(res_root, impacted, committed_rels, deleted_rels)


def restore_durable_rollback_snapshot(
    root: Union[str, Path], batch_id: str, *, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Verifica HMAC, binding, SHA-256 e CRC32 dello snapshot e ripristina via BatchJournalV2."""
    from .journal import BatchJournalV2

    return _restore_durable_rollback_snapshot_with_cb(
        root, batch_id, BatchJournalV2.rollback_from_manifest, key_path=key_path
    )


__all__ = [
    "REFREEZABLE_LOCKS",
    "TwoPhaseCommitError",
    "acquire_impacted_oracle_mutexes",
    "acquire_sorted_oracle_mutexes",
    "assert_refreeze_authorized",
    "compute_crc32",
    "compute_sha256",
    "is_explicitly_promoted_lock_coherent",
    "is_protected_governance_path",
    "list_rollback_snapshots",
    "prepare_refrozen_lock_payloads",
    "refreeze_impacted_locks_atomic",
    "restore_durable_rollback_snapshot",
    "save_durable_rollback_snapshot",
    "verify_impacted_locks_pre_swap",
]
