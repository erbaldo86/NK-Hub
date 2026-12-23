# -*- coding: utf-8 -*-
"""Verifica pre-swap, refreeze atomico O(|batch|) dei 2 lock non-holdout e snapshot durevoli NVMe."""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.governance_seal import resolve_temp_only_env_override, write_governance_lock_seal
from _internal.nk_common.io import atomic_write_json, canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, get_named_mutex_name, repo_path_hash12, resolve_local_appdata_dir
from _internal.nk_common.oracle_lock import (
    GOV_LOCK_EXTRA_REPO_FILES,
    build_oracle_lock_payload_dict,
    compute_lf_sha256,
    compute_lf_sha256_bytes,
    has_oracle_sibling_scope,
    verify_oracle_lock_manifest,
    write_oracle_lock_manifest,
)
from _internal.nk_common.oracle_policy import is_excluded_oracle_genome_key
_hash_target_files: Any = None


def _get_hash_target_files() -> Any:
    global _hash_target_files
    if _hash_target_files is not None:
        return _hash_target_files
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files as _fn

    _hash_target_files = _fn
    return _fn

from .constants import (  # noqa: F401
    TwoPhaseCommitError,
    _atomic_write_bytes,
    _win_long_path,
    compute_crc32,
    compute_sha256,
    is_protected_governance_path,
)
from .governance_auth import _read_hmac_key_bytes, ensure_governance_hmac_key, resolve_governance_hmac_key_path
from .tier_classifier import classify_staging_tier

REFREEZABLE_LOCKS: Tuple[str, str] = ("oracle_lock.json", "governance_lock.json")
_IGNORED_PARTS_LOW = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_IGNORED_NAMES_LOW = frozenset(n.lower() for n in (*NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl"))
_BATCH_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_SNAP_DOMAIN_PREFIX = b"nk-rollback-snapshot-v1:"
_MUTEX_WAIT_MS = 5000


def _normalize_rel(rel_posix: str) -> str:
    clean = str(rel_posix or "").replace("\\", "/").strip()
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


def _has_unsafe_rel_parts(clean_rel: str) -> bool:
    p = Path(clean_rel)
    return p.is_absolute() or ":" in clean_rel or any(pt in ("..", ".") for pt in p.parts)


def _is_ignored_rel(clean_rel: str) -> bool:
    p = Path(clean_rel)
    return p.name.lower() in _IGNORED_NAMES_LOW or p.suffix.lower() in _IGNORED_SUFFIXES or any(pt.lower() in _IGNORED_PARTS_LOW for pt in p.parts)


def _lr_is_reparse(path: Path) -> bool:
    return bool(is_reparse_entry(path))


def _assert_no_reparse_rel_chain(res_root: Path, clean_rel: str) -> Path:
    curr = res_root
    if _lr_is_reparse(curr):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {curr}")
    for part in clean_rel.split("/"):
        curr = curr / part
        if _lr_is_reparse(curr):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {clean_rel}")
    return curr


def _map_oracle_lock_key(root: Path, clean_rel: str) -> Optional[str]:
    _ = root
    low = clean_rel.lower()
    if low.startswith("tests/") and len(clean_rel) > 6:
        return clean_rel[6:]
    return None


_GOV_EXTRA_MAP_NC: Dict[str, str] = {
    (p.lower() if os.name == "nt" else p): p for p in GOV_LOCK_EXTRA_REPO_FILES
}


def _map_rel_to_lock_keys(root: Path, rel_posix: str) -> Dict[str, str]:
    clean = _normalize_rel(rel_posix)
    if not clean or _has_unsafe_rel_parts(clean) or _is_ignored_rel(clean):
        return {}
    mapped: Dict[str, str] = {}
    if (o_key := _map_oracle_lock_key(root, clean)) is not None:
        mapped["oracle_lock.json"] = o_key
    extra_cand = f"../{clean}"
    extra_lookup = extra_cand.lower() if os.name == "nt" else extra_cand
    if canonical_extra := _GOV_EXTRA_MAP_NC.get(extra_lookup):
        mapped["governance_lock.json"] = canonical_extra
    elif clean.lower().startswith("scripts/") and len(clean) > 8:
        mapped["governance_lock.json"] = clean[8:]
    return mapped


def _lock_target_dir(root: Path, lock_name: str) -> Path:
    targets = {"oracle_lock.json": root / "tests", "governance_lock.json": root / "scripts"}
    if lock_name not in targets:
        raise TwoPhaseCommitError(f"Lock non supportato per refreeze: {lock_name}")
    return targets[lock_name]


def _collect_impacted_existing_locks(root: Path, rel_paths: Sequence[str]) -> Dict[str, Path]:
    impacted: Dict[str, Path] = {}
    for rel in rel_paths:
        for lock_name in _map_rel_to_lock_keys(root, rel):
            if lock_name not in impacted and (lf := root / "nk_tracking" / lock_name).is_file():
                impacted[lock_name] = lf
    return impacted


def _collect_filtered_impacted_locks(res_root: Path, all_rels: Sequence[str], skip_locks: Sequence[str]) -> Dict[str, Path]:
    skip_set = {str(s) for s in skip_locks if str(s)}
    return {k: v for k, v in _collect_impacted_existing_locks(res_root, all_rels).items() if k not in skip_set}


def _resolve_lock_target_for_rel(res_root: Path, lock_name: str, rel: str) -> Optional[Tuple[str, Path]]:
    if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is None:
        return None
    prod_fp = _assert_no_reparse_rel_chain(res_root, _normalize_rel(rel)).resolve()
    if _lr_is_reparse(prod_fp):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {rel}")
    if not prod_fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {rel}")
    return lock_key, prod_fp


def _apply_committed_rel_to_map(res_root: Path, lock_name: str, rel: str, files_map: Dict[str, str], *, pinned_subset: bool = False) -> None:
    if (resolved := _resolve_lock_target_for_rel(res_root, lock_name, rel)) is None:
        return
    lock_key, prod_fp = resolved
    if pinned_subset and lock_key not in files_map:
        return
    if prod_fp.is_file():
        files_map[lock_key] = compute_lf_sha256(prod_fp)
    else:
        files_map.pop(lock_key, None)


def _apply_staged_bytes_to_map(res_root: Path, lock_name: str, rel: str, stg_bytes: bytes, files_map: Dict[str, str], *, pinned_subset: bool = False) -> None:
    if (resolved := _resolve_lock_target_for_rel(res_root, lock_name, rel)) is not None:
        if pinned_subset and resolved[0] not in files_map:
            return
        files_map[resolved[0]] = compute_lf_sha256_bytes(stg_bytes)


def _assert_no_forbidden_sibling_keys(res_root: Path, lock_name: str, files_map: Dict[str, str]) -> None:
    _ = res_root
    if lock_name == "oracle_lock.json" and any(str(k).replace("\\", "/").startswith("../") for k in files_map):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY: {lock_name}")


def _read_existing_lock_files_map(lock_file: Path) -> Dict[str, str]:
    saved = json.loads(lock_file.read_text(encoding="utf-8-sig"), object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=TwoPhaseCommitError))
    return dict(saved.get("files") or {})


def _is_pinned_subset_lock(lock_file: Path) -> bool:
    if lock_file.name.lower() != "oracle_lock.json":
        return False
    try:
        saved = json.loads(lock_file.read_text(encoding="utf-8-sig"))
        return str(saved.get("mode") or "").strip().lower() == "pinned_subset"
    except (OSError, ValueError, TypeError):
        return False


def _prune_excluded_oracle_keys(lock_name: str, files_map: Dict[str, str]) -> None:
    if lock_name != "oracle_lock.json":
        return
    for stale_k in [k for k in files_map if str(k).replace("\\", "/").startswith("../") or is_excluded_oracle_genome_key(k)]:
        files_map.pop(stale_k, None)


def _lock_entries_match_disk(
    res_root: Path, lock_name: str, committed_rels: Sequence[str], deleted_rels: Sequence[str], files_map: Dict[str, str], *, pinned_subset: bool = False,
) -> bool:
    for rel in committed_rels:
        if (resolved := _resolve_lock_target_for_rel(res_root, lock_name, rel)) is not None:
            lk, fp = resolved
            if pinned_subset and lk not in files_map:
                continue
            exp_val = compute_lf_sha256(fp) if fp.is_file() else None
            if files_map.get(lk) != exp_val:
                return False
    return not any((lk := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is not None and lk in files_map for rel in deleted_rels)


def is_explicitly_promoted_lock_coherent(
    root: Path, lock_name: str, committed_rels: Sequence[str], deleted_rels: Sequence[str],
) -> bool:
    """True se lock_name e stato promosso esplicitamente in committed_rels ed e gia coerente su disco."""
    res_root = Path(root).resolve()
    if f"nk_tracking/{lock_name}".lower() not in {_normalize_rel(r).lower() for r in committed_rels}:
        return False
    lock_file, target_dir = res_root / "nk_tracking" / lock_name, _lock_target_dir(res_root, lock_name)
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir) or not lock_file.is_file():
        return False
    try:
        files_map = _read_existing_lock_files_map(lock_file)
        if not _lock_entries_match_disk(res_root, lock_name, committed_rels, deleted_rels, files_map, pinned_subset=_is_pinned_subset_lock(lock_file)):
            return False
        return bool(verify_oracle_lock_manifest(lock_file, target_dir, current_map=None, require_hmac=(lock_name == "governance_lock.json")).get("passed"))
    except (OSError, ValueError, TwoPhaseCommitError):
        return False


def _build_single_refrozen_lock_entry(
    res_root: Path, lock_name: str, lock_file: Path, staged_entries: Sequence[Tuple[str, bytes]], deleted_rels: Sequence[str],
) -> Tuple[str, str, Path, bytes, str]:
    target_dir = _lock_target_dir(res_root, lock_name)
    if _lr_is_reparse(lock_file) or _lr_is_reparse(target_dir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lock_name}")
    files_map = _read_existing_lock_files_map(lock_file)
    pinned_sub = _is_pinned_subset_lock(lock_file)
    _prune_excluded_oracle_keys(lock_name, files_map)
    for rel, stg_bytes in staged_entries:
        _apply_staged_bytes_to_map(res_root, lock_name, rel, stg_bytes, files_map, pinned_subset=pinned_sub)
    for rel in deleted_rels:
        if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is not None:
            files_map.pop(lock_key, None)
    _assert_no_forbidden_sibling_keys(res_root, lock_name, files_map)
    if not files_map:
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lock_name}: empty_files_map")
    is_gov = lock_name == "governance_lock.json"
    gov_kp = resolve_governance_hmac_key_path(repo_root=res_root) if is_gov else None
    payload = build_oracle_lock_payload_dict(lock_file, target_dir, dict(sorted(files_map.items())), sign_hmac=False, hmac_key_path=gov_kp)
    if pinned_sub:
        payload["mode"] = "pinned_subset"
    raw_bytes = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    return (lock_name, f"nk_tracking/{lock_name}", lock_file, raw_bytes, compute_sha256(raw_bytes))


@contextlib.contextmanager
def acquire_sorted_oracle_mutexes(res_root: Path, lock_names: Sequence[str]) -> Iterator[None]:
    """Acquisisce i mutex Local\\NK_OracleLock_* in ordine lessicografico canonico evitando deadlock."""
    mutex_names = sorted({get_named_mutex_name(_lock_target_dir(res_root, name).resolve(), "Local\\NK_OracleLock", chars=12) for name in lock_names})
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


def _assert_tier_b_refreeze_ok(res_root: Path, rel_paths: Sequence[str], staging_dir: Optional[Path] = None) -> None:
    tier_res = classify_staging_tier(res_root, rel_paths, staging_dir=staging_dir)
    if tier_res.get("effective_tier") == "TIER_REDLINE" or tier_res.get("tier_redline_paths"):
        raise TwoPhaseCommitError("TIER_REDLINE_REFREEZE_DENIED: percorsi TIER_REDLINE vietati con attestazione Tier B.")
    if tier_res.get("effective_tier") == "TIER_C" or tier_res.get("tier_c_paths"):
        raise TwoPhaseCommitError("GOVERNANCE_LOCK_REFREEZE_DENIED: percorsi TIER_C vietati con sola attestazione Tier B.")


def _assert_tier_c_refreeze_ok(res_root: Path, rel_paths: Sequence[str], staging_dir: Optional[Path] = None) -> None:
    tier_res = classify_staging_tier(res_root, rel_paths, staging_dir=staging_dir)
    if tier_res.get("effective_tier") == "TIER_REDLINE" or tier_res.get("tier_redline_paths") or not tier_res.get("broker_eligible"):
        raise TwoPhaseCommitError("TIER_REDLINE_REFREEZE_DENIED: percorsi TIER_REDLINE vietati anche con attestazione Tier C.")


def assert_refreeze_authorized(
    res_root: Path, rel_paths: Sequence[str], *, has_valid_gov_token: bool,
    attested_tier_b: bool = False, attested_tier_c: bool = False, staging_dir: Optional[Path] = None,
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
        raise TwoPhaseCommitError("GOVERNANCE_LOCK_REFREEZE_DENIED: token governance valido richiesto per refreeze su tests/ o governance.")


def _verify_impacted_map_locked(res_root: Path, impacted: Dict[str, Path]) -> Dict[str, bool]:
    verified: Dict[str, bool] = {}
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        for lock_name in REFREEZABLE_LOCKS:
            if lock_name not in impacted:
                continue
            lock_file, target_dir = impacted[lock_name], _lock_target_dir(res_root, lock_name)
            if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
                raise TwoPhaseCommitError(f"PRE_SWAP_ORACLE_LOCK_REPARSE: {lock_name}")
            current_map = None if lock_name == "governance_lock.json" else _get_hash_target_files()(target_dir, exclude_paths={lock_file.resolve()})
            if not verify_oracle_lock_manifest(lock_file, target_dir, current_map=current_map, require_hmac=(lock_name == "governance_lock.json")).get("passed"):
                raise TwoPhaseCommitError(f"PRE_SWAP_ORACLE_LOCK_INVALID: {lock_name} non valido prima del commit")
            verified[lock_name] = True
    return verified


def verify_impacted_locks_pre_swap(
    root: Path, rel_paths: Sequence[str], *, has_valid_gov_token: Optional[bool] = None,
    attested_tier_b: bool = False, attested_tier_c: bool = False, staging_dir: Optional[Path] = None,
) -> Dict[str, bool]:
    """Verifica i lock esistenti impattati e l'autorizzazione al refreeze prima dello swap."""
    res_root = Path(root).resolve()
    impacted = _collect_impacted_existing_locks(res_root, rel_paths)
    if not impacted:
        return {}
    if has_valid_gov_token is not None or attested_tier_b or attested_tier_c:
        assert_refreeze_authorized(res_root, rel_paths, has_valid_gov_token=bool(has_valid_gov_token), attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir)
    return _verify_impacted_map_locked(res_root, impacted)


def prepare_refrozen_lock_payloads(
    root: Path, staged_entries: Sequence[Tuple[str, bytes]], deleted_rels: Sequence[str], *,
    pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool = False,
    attested_tier_c: bool = False, staging_dir: Optional[Path] = None,
) -> List[Tuple[str, str, Path, bytes, str]]:
    """Pre-computa in RAM i manifest aggiornati dei 2 REFREEZABLE_LOCKS per co-swap atomico nel journal."""
    res_root = Path(root).resolve()
    all_rels = [rel for rel, _ in staged_entries] + list(deleted_rels)
    all_low = {Path(str(r)).as_posix().lower() for r in all_rels}
    skip_explicit = [k for k in REFREEZABLE_LOCKS if f"nk_tracking/{k}".lower() in all_low]
    impacted = _collect_filtered_impacted_locks(res_root, all_rels, skip_explicit)
    if not impacted:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError("PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non valido pre-swap.")
    assert_refreeze_authorized(res_root, all_rels, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir)
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        return [_build_single_refrozen_lock_entry(res_root, lock_name, impacted[lock_name], staged_entries, deleted_rels) for lock_name in sorted(impacted.keys())]


def _apply_single_lock_refreeze(res_root: Path, lock_name: str, lock_file: Path, committed_rels: Sequence[str], deleted_rels: Sequence[str]) -> None:
    target_dir = _lock_target_dir(res_root, lock_name)
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lock_name}")
    with acquire_sorted_oracle_mutexes(res_root, [lock_name]):
        files_map = _read_existing_lock_files_map(lock_file)
        pinned_sub = _is_pinned_subset_lock(lock_file)
        _prune_excluded_oracle_keys(lock_name, files_map)
        for rel in committed_rels:
            _apply_committed_rel_to_map(res_root, lock_name, rel, files_map, pinned_subset=pinned_sub)
        for rel in deleted_rels:
            if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is not None:
                files_map.pop(lock_key, None)
        _assert_no_forbidden_sibling_keys(res_root, lock_name, files_map)
        if pinned_sub:
            if not files_map:
                res: Dict[str, Any] = {"passed": False, "error": "empty_files_map"}
            else:
                payload = build_oracle_lock_payload_dict(lock_file, target_dir, dict(sorted(files_map.items())))
                payload["mode"] = "pinned_subset"
                ok, err = atomic_write_json(lock_file, payload, indent=2, ensure_ascii=False, reparse_check=is_reparse_entry)
                res = {"passed": ok, "error": err}
        else:
            write_kw = {"sign_hmac": True, "hmac_key_path": resolve_governance_hmac_key_path(repo_root=res_root)} if lock_name == "governance_lock.json" else {}
            res = write_oracle_lock_manifest(lock_file, target_dir, dict(sorted(files_map.items())), **write_kw)
        if not res.get("passed"):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lock_name}: {res.get('error')}")


def _refreeze_impacted_under_lock(
    res_root: Path, impacted: Dict[str, Path], committed_rels: Sequence[str], deleted_rels: Sequence[str],
) -> List[str]:
    updated: List[str] = []
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        for lock_name in sorted(impacted.keys()):
            _apply_single_lock_refreeze(res_root, lock_name, impacted[lock_name], committed_rels, deleted_rels)
            updated.append(lock_name)
    return updated


def refreeze_impacted_locks_atomic(
    root: Path, committed_rels: Sequence[str], deleted_rels: Sequence[str], *, pre_lock_valid: bool,
    has_valid_gov_token: bool, attested_tier_b: bool = False, attested_tier_c: bool = False,
    staging_dir: Optional[Path] = None, skip_locks: Sequence[str] = (),
) -> List[str]:
    """Aggiorna in O(|batch|) i soli lock esistenti impattati sotto mutex fail-closed."""
    res_root, all_rels = Path(root).resolve(), list(committed_rels) + list(deleted_rels)
    impacted = {lk: lf for lk, lf in _collect_filtered_impacted_locks(res_root, all_rels, skip_locks).items() if not is_explicitly_promoted_lock_coherent(res_root, lk, committed_rels, deleted_rels)}
    if not impacted:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError("PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non valido pre-swap.")
    assert_refreeze_authorized(res_root, all_rels, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir)
    return _refreeze_impacted_under_lock(res_root, impacted, committed_rels, deleted_rels)


def _validate_batch_id(batch_id: Any) -> str:
    clean = str(batch_id or "").strip()
    if not clean or clean in (".", "..") or not _BATCH_ID_RE.fullmatch(clean):
        raise TwoPhaseCommitError(f"batch_id snapshot non valido: {batch_id!r}")
    return clean


def _assert_no_reparse_snap(paths: Sequence[Path]) -> None:
    for cand in paths:
        if cand.is_symlink() or is_reparse_entry(cand):
            raise TwoPhaseCommitError(f"Reparse point vietato su rollback snapshot: {cand}")


def _resolve_repo_snapshot_root(root: Union[str, Path]) -> Tuple[Path, str]:
    res_root = Path(root).resolve()
    env_p = resolve_temp_only_env_override("NK_ROLLBACK_SNAPSHOTS_DIR", repo_root=res_root)
    base = env_p if env_p is not None else (resolve_local_appdata_dir() / "nk_hub" / "rollback_snapshots")
    _assert_no_reparse_snap((base.parent, base))
    h12 = repo_path_hash12(res_root)
    snap_root = base.resolve() / h12
    _assert_no_reparse_snap((snap_root.parent, snap_root))
    return snap_root, h12


def _compute_snapshot_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    clean = {k: v for k, v in body.items() if k != "snapshot_hmac"}
    return hmac.new(key_bytes, _SNAP_DOMAIN_PREFIX + canonical_json_bytes(clean, exc_cls=TwoPhaseCommitError), "sha256").hexdigest()


def _resolve_source_preimage(entry: Mapping[str, Any], pre_dir: Path) -> Path:
    cands: List[Path] = [Path(str(entry["preimage_file"]))] if entry.get("preimage_file") else []
    if entry.get("preimage_rel"):
        cands.extend((pre_dir / Path(str(entry["preimage_rel"])).name, pre_dir.parent / str(entry["preimage_rel"])))
    for cand in cands:
        _assert_no_reparse_snap((cand,))
        if _win_long_path(cand).is_file():
            return cand
    raise TwoPhaseCommitError(f"Pre-immagine sorgente mancante per snapshot: {entry.get('relative_path') or entry.get('target_path')}")


def _copy_entry_preimage(entry: Mapping[str, Any], pre_dir: Path, snap_pre: Path) -> Dict[str, Any]:
    copied = dict(entry)
    if not copied.get("existed_before"):
        return copied
    src_pre = _resolve_source_preimage(copied, pre_dir)
    raw = _win_long_path(src_pre).read_bytes()
    if (exp_sha := copied.get("preimage_sha256")) and compute_sha256(raw) != str(exp_sha).lower():
        raise TwoPhaseCommitError(f"Corruzione SHA-256 pre-immagine durante snapshot: {src_pre.name}")
    dst_pre = snap_pre / src_pre.name
    _assert_no_reparse_snap((dst_pre,))
    _atomic_write_bytes(dst_pre, raw)
    copied["preimage_file"], copied["preimage_rel"] = str(dst_pre), f"preimages/{src_pre.name}"
    return copied


def _snapshot_sort_key(snap_dir: Path) -> Tuple[float, str]:
    man = snap_dir / "manifest.json"
    try:
        if not is_reparse_entry(man) and man.is_file():
            data = json.loads(_win_long_path(man).read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and isinstance(data.get("saved_at"), (int, float)):
                return float(data["saved_at"]), snap_dir.name
    except (OSError, ValueError):
        pass
    try:
        return float(snap_dir.stat().st_mtime), snap_dir.name
    except OSError:
        return 0.0, snap_dir.name


def save_durable_rollback_snapshot(
    root: Union[str, Path], batch_id: str, manifest: Mapping[str, Any], preimages_dir: Union[str, Path], *,
    retention: int = 10, key_path: Optional[Union[str, Path]] = None,
) -> Path:
    """Salva su NVMe uno snapshot di rollback firmato HMAC-SHA256 con retention limitata."""
    clean_bid = _validate_batch_id(batch_id)
    snap_root, h12 = _resolve_repo_snapshot_root(root)
    pre_dir = Path(preimages_dir)
    _assert_no_reparse_snap((pre_dir,))
    key_bytes = _read_hmac_key_bytes(ensure_governance_hmac_key(key_path, repo_root=root))
    with FailClosedNamedMutex(f"Local\\NK_RollbackSnap_{h12}", wait_ms=_MUTEX_WAIT_MS):
        snap_dir = snap_root / clean_bid
        snap_pre = snap_dir / "preimages"
        _assert_no_reparse_snap((snap_dir, snap_pre))
        _win_long_path(snap_pre).mkdir(parents=True, exist_ok=True)
        _assert_no_reparse_snap((snap_dir, snap_pre))
        entries = [_copy_entry_preimage(e, pre_dir, snap_pre) for e in manifest.get("entries", ()) if isinstance(e, Mapping)]
        body = {k: v for k, v in manifest.items() if k != "snapshot_hmac"}
        body.update({"batch_id": clean_bid, "repo_hash12": h12, "batch_dir": str(snap_dir), "entries": entries, "saved_at": time.time()})
        signed = {**body, "snapshot_hmac": _compute_snapshot_hmac(body, key_bytes)}
        ok, err = atomic_write_json(snap_dir / "manifest.json", signed, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
        if not ok:
            raise TwoPhaseCommitError(f"Scrittura manifest snapshot fallita: {err}")
        keep = max(1, int(retention))
        dirs = sorted((d for d in snap_root.iterdir() if d.is_dir() and not is_reparse_entry(d)), key=_snapshot_sort_key)
        for victim in dirs[: max(0, len(dirs) - keep)]:
            if victim.name != clean_bid:
                shutil.rmtree(_win_long_path(victim), ignore_errors=True)
        return snap_dir


def _load_verified_snapshot_manifest(
    snap_dir: Path, clean_bid: str, h12: str, key_path: Optional[Union[str, Path]], *, repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    man_path = snap_dir / "manifest.json"
    _assert_no_reparse_snap((snap_dir, snap_dir / "preimages", man_path))
    if not _win_long_path(man_path).is_file():
        raise TwoPhaseCommitError(f"Manifest snapshot assente per batch_id={clean_bid}")
    try:
        manifest = json.loads(_win_long_path(man_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise TwoPhaseCommitError(f"Manifest snapshot corrotto ({clean_bid}): {exc}") from exc
    if not isinstance(manifest, dict):
        raise TwoPhaseCommitError(f"Manifest snapshot non e un oggetto JSON: {clean_bid}")
    sig_hex = manifest.get("snapshot_hmac")
    if not is_valid_sha256_hex(sig_hex):
        raise TwoPhaseCommitError(f"Firma snapshot_hmac assente o non valida: {clean_bid}")
    key_bytes = _read_hmac_key_bytes(resolve_governance_hmac_key_path(key_path, repo_root=repo_root))
    if not hmac.compare_digest(_compute_snapshot_hmac(manifest, key_bytes), str(sig_hex).lower()):
        raise TwoPhaseCommitError(f"Firma HMAC snapshot non valida (fail-closed): {clean_bid}")
    if manifest.get("repo_hash12") != h12 or manifest.get("batch_id") != clean_bid:
        raise TwoPhaseCommitError(f"Binding repo/batch snapshot mismatch: {clean_bid}")
    return manifest


def _verify_snapshot_preimage_entry(entry: Mapping[str, Any], snap_dir: Path) -> None:
    if not entry.get("existed_before"):
        return
    pre_rel = entry.get("preimage_rel")
    cand = (snap_dir / str(pre_rel)) if pre_rel else Path(str(entry.get("preimage_file") or ""))
    _assert_no_reparse_snap((cand,))
    if not _win_long_path(cand).is_file():
        raise TwoPhaseCommitError(f"File pre-immagine snapshot mancante: {cand}")
    raw = _win_long_path(cand).read_bytes()
    exp_sha, exp_crc = entry.get("preimage_sha256"), entry.get("preimage_crc32")
    if not is_valid_sha256_hex(exp_sha) or compute_sha256(raw) != str(exp_sha).lower():
        raise TwoPhaseCommitError(f"SHA-256 pre-immagine snapshot corrotto: {cand.name}")
    if isinstance(exp_crc, bool) or not isinstance(exp_crc, int) or compute_crc32(raw) != exp_crc:
        raise TwoPhaseCommitError(f"CRC32 pre-immagine snapshot corrotto: {cand.name}")


def restore_durable_rollback_snapshot(root: Union[str, Path], batch_id: str, *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Verifica HMAC, binding, SHA-256 e CRC32 dello snapshot e ripristina via BatchJournalV2."""
    from .journal import BatchJournalV2

    clean_bid = _validate_batch_id(batch_id)
    snap_root, h12 = _resolve_repo_snapshot_root(root)
    with FailClosedNamedMutex(f"Local\\NK_RollbackSnap_{h12}", wait_ms=_MUTEX_WAIT_MS):
        snap_dir = snap_root / clean_bid
        manifest = _load_verified_snapshot_manifest(snap_dir, clean_bid, h12, key_path, repo_root=root)
        entries = manifest.get("entries", ())
        if not isinstance(entries, list):
            raise TwoPhaseCommitError(f"Campo entries snapshot non valido: {clean_bid}")
        for entry in entries:
            if isinstance(entry, Mapping):
                _verify_snapshot_preimage_entry(entry, snap_dir)
        BatchJournalV2.rollback_from_manifest(manifest, snap_dir)
        res_root = Path(root).resolve()
        if any(Path(str(e.get("target_path") or "")).name.lower() == "governance_lock.json" for e in entries if isinstance(e, Mapping)):
            if (gov_lp := res_root / "nk_tracking" / "governance_lock.json").is_file():
                seal_res = write_governance_lock_seal(res_root, gov_lp, key_path=key_path)
                if not seal_res.get("passed"):
                    raise TwoPhaseCommitError(f"Ripristino sigillo EX-06 fallito durante rollback snapshot: {seal_res.get('error')}")
        return {"restored": True, "batch_id": clean_bid, "restored_count": len(entries)}


def list_rollback_snapshots(root: Union[str, Path]) -> List[Dict[str, Any]]:
    """Elenca gli snapshot di rollback disponibili per il repository ordinati dal piu recente."""
    snap_root, _ = _resolve_repo_snapshot_root(root)
    if not snap_root.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for cand in snap_root.iterdir():
        man_path = cand / "manifest.json"
        if not cand.is_dir() or is_reparse_entry(cand) or is_reparse_entry(man_path) or not _win_long_path(man_path).is_file():
            continue
        try:
            data = json.loads(_win_long_path(man_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            entries = data.get("entries")
            out.append({"batch_id": str(data.get("batch_id") or cand.name), "repo_hash12": str(data.get("repo_hash12") or ""), "entries_count": len(entries) if isinstance(entries, list) else 0, "timestamp_utc": data.get("timestamp_utc"), "saved_at": data.get("saved_at"), "has_hmac": is_valid_sha256_hex(data.get("snapshot_hmac")), "path": str(cand)})
    out.sort(key=lambda item: float(item.get("saved_at") or item.get("timestamp_utc") or 0.0), reverse=True)
    return out
