# -*- coding: utf-8 -*-
"""Verifica pre-swap e refreeze atomico O(|batch|) dei 3 lock non-holdout in L1."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.oracle_lock import (
    compute_lf_sha256,
    has_oracle_sibling_scope,
    verify_oracle_lock_manifest,
    write_oracle_lock_manifest,
)
from _internal.nk_common.staging_manifest import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.win32_mutex import get_named_mutex_name
from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

from .constants import TwoPhaseCommitError, is_protected_governance_path
from .tier_classifier import classify_staging_tier

REFREEZABLE_LOCKS: Tuple[str, str, str] = ("oracle_lock.json", "governance_lock.json", "tensor_rsi_lock.json")
_IGNORED_PARTS_LOW = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_IGNORED_NAMES_LOW = frozenset(
    n.lower() for n in (*NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl")
)
_GENOME_EXCLUDED_LOW = frozenset({"patch_notes.md", "repo_map.md", "skill_index.md", "nk_registry_manifest.json"})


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


def _assert_no_reparse_rel_chain(res_root: Path, clean_rel: str) -> Path:
    curr = res_root
    if is_reparse_entry(curr):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {curr}")
    for part in clean_rel.split("/"):
        curr = curr / part
        if is_reparse_entry(curr):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {clean_rel}")
    return curr


def _map_genome_oracle_key(clean_rel: str) -> Optional[str]:
    low = clean_rel.lower()
    if low == "nk_genome/configs/saturation_thresholds.json":
        return f"../{clean_rel}"
    if not (low.startswith("nk_genome/") and low.endswith(".md")):
        return None
    rel_n_low = low[10:]
    if rel_n_low == "shards" or rel_n_low.startswith("shards/") or rel_n_low in _GENOME_EXCLUDED_LOW:
        return None
    if "/" in rel_n_low and not rel_n_low.startswith("modules/"):
        return None
    return f"../{clean_rel}"


def _map_sibling_oracle_key(root: Path, clean_rel: str) -> Optional[str]:
    low = clean_rel.lower()
    if (low.startswith("scripts/") and low.endswith(".py")) or low == "pytest.ini":
        return f"../{clean_rel}"
    if low.startswith("nk_tracking/benchmark_suite/") and low.endswith(".json"):
        return f"../{clean_rel}"
    if (low.startswith(".agents/") and not (root / "NK_Hub").is_dir()) or (low.startswith(".github/") and len(clean_rel) > 8):
        return f"../{clean_rel}"
    return _map_genome_oracle_key(clean_rel)


def _map_oracle_lock_key(root: Path, clean_rel: str) -> Optional[str]:
    low = clean_rel.lower()
    if low.startswith("tests/") and len(clean_rel) > 6:
        return clean_rel[6:]
    return _map_sibling_oracle_key(root, clean_rel) if has_oracle_sibling_scope(root) else None


def _map_rel_to_lock_keys(root: Path, rel_posix: str) -> Dict[str, str]:
    """Mappa un percorso relativo alle chiavi dei soli 3 lock refreezabili."""
    clean = _normalize_rel(rel_posix)
    if not clean or _has_unsafe_rel_parts(clean) or _is_ignored_rel(clean):
        return {}
    low = clean.lower()
    mapped: Dict[str, str] = {}
    if (o_key := _map_oracle_lock_key(root, clean)) is not None:
        mapped["oracle_lock.json"] = o_key
    if low.startswith("scripts/") and len(clean) > 8:
        mapped["governance_lock.json"] = clean[8:]
    if low.startswith("nk_genome/configs/tensor_rsi/") and len(clean) > 29:
        mapped["tensor_rsi_lock.json"] = clean[29:]
    return mapped


def _lock_target_dir(root: Path, lock_name: str) -> Path:
    targets = {"oracle_lock.json": root / "tests", "governance_lock.json": root / "scripts", "tensor_rsi_lock.json": root / "nk_genome" / "configs" / "tensor_rsi"}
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


def _assert_tier_b_refreeze_ok(
    res_root: Path, rel_paths: Sequence[str], staging_dir: Optional[Path] = None,
) -> None:
    tier_res = classify_staging_tier(res_root, rel_paths, staging_dir=staging_dir)
    if tier_res.get("effective_tier") == "TIER_C" or tier_res.get("tier_c_paths"):
        raise TwoPhaseCommitError(
            "GOVERNANCE_LOCK_REFREEZE_DENIED: percorsi TIER_C vietati con sola attestazione Tier B."
        )


def assert_refreeze_authorized(
    res_root: Path,
    rel_paths: Sequence[str],
    *,
    has_valid_gov_token: bool,
    attested_tier_b: bool = False,
    staging_dir: Optional[Path] = None,
) -> None:
    """Verifica autorizzazione refreeze (token governance oppure Tier B attestato senza TIER_C)."""
    if has_valid_gov_token:
        return
    if attested_tier_b:
        _assert_tier_b_refreeze_ok(res_root, rel_paths, staging_dir=staging_dir)
        return
    if any(is_protected_governance_path(r, repo_root=res_root) for r in rel_paths):
        raise TwoPhaseCommitError(
            "GOVERNANCE_LOCK_REFREEZE_DENIED: token governance valido richiesto per refreeze su tests/ o governance."
        )


def verify_impacted_locks_pre_swap(
    root: Path,
    rel_paths: Sequence[str],
    *,
    has_valid_gov_token: Optional[bool] = None,
    attested_tier_b: bool = False,
    staging_dir: Optional[Path] = None,
) -> Dict[str, bool]:
    """Verifica i lock esistenti impattati e l'autorizzazione al refreeze prima dello swap."""
    res_root = Path(root).resolve()
    impacted = _collect_impacted_existing_locks(res_root, rel_paths)
    if impacted and (has_valid_gov_token is not None or attested_tier_b):
        assert_refreeze_authorized(
            res_root, rel_paths, has_valid_gov_token=bool(has_valid_gov_token),
            attested_tier_b=attested_tier_b, staging_dir=staging_dir,
        )
    verified: Dict[str, bool] = {}
    for lock_name in REFREEZABLE_LOCKS:
        if lock_name not in impacted:
            continue
        lock_file, target_dir = impacted[lock_name], _lock_target_dir(res_root, lock_name)
        if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
            raise TwoPhaseCommitError(f"PRE_SWAP_ORACLE_LOCK_REPARSE: {lock_name}")
        mutex_name = get_named_mutex_name(target_dir.resolve(), "Local\\NK_OracleLock", chars=12)
        with FailClosedNamedMutex(mutex_name, wait_ms=5000):
            current_map = _hash_target_files(target_dir, exclude_paths={lock_file.resolve()})
            res = verify_oracle_lock_manifest(lock_file, target_dir, current_map=current_map)
        if not res.get("passed"):
            raise TwoPhaseCommitError(f"PRE_SWAP_ORACLE_LOCK_INVALID: {lock_name} non valido prima del commit")
        verified[lock_name] = True
    return verified


def _apply_committed_rel_to_map(res_root: Path, lock_name: str, rel: str, files_map: Dict[str, str]) -> None:
    if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is None:
        return
    prod_fp = _assert_no_reparse_rel_chain(res_root, _normalize_rel(rel)).resolve()
    if is_reparse_entry(prod_fp):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {rel}")
    if not prod_fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {rel}")
    if prod_fp.is_file():
        files_map[lock_key] = compute_lf_sha256(prod_fp)
    else:
        files_map.pop(lock_key, None)


def _assert_no_forbidden_sibling_keys(res_root: Path, lock_name: str, files_map: Dict[str, str]) -> None:
    if lock_name == "oracle_lock.json" and not has_oracle_sibling_scope(res_root):
        if any(str(k).replace("\\", "/").startswith("../") for k in files_map):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY: {lock_name}")


def _apply_single_lock_refreeze(
    res_root: Path, lock_name: str, lock_file: Path,
    committed_rels: Sequence[str], deleted_rels: Sequence[str],
) -> None:
    target_dir = _lock_target_dir(res_root, lock_name)
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lock_name}")
    mutex_name = get_named_mutex_name(target_dir.resolve(), "Local\\NK_OracleLock", chars=12)
    with FailClosedNamedMutex(mutex_name, wait_ms=5000):
        saved = json.loads(
            lock_file.read_text(encoding="utf-8-sig"),
            object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=TwoPhaseCommitError),
        )
        files_map: Dict[str, str] = dict(saved.get("files") or {})
        for rel in committed_rels:
            _apply_committed_rel_to_map(res_root, lock_name, rel, files_map)
        for rel in deleted_rels:
            if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is not None:
                files_map.pop(lock_key, None)
        _assert_no_forbidden_sibling_keys(res_root, lock_name, files_map)
        res = write_oracle_lock_manifest(lock_file, target_dir, dict(sorted(files_map.items())))
        if not res.get("passed"):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lock_name}: {res.get('error')}")


def refreeze_impacted_locks_atomic(
    root: Path, committed_rels: Sequence[str], deleted_rels: Sequence[str],
    *, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool = False,
    staging_dir: Optional[Path] = None,
) -> List[str]:
    """Aggiorna in O(|batch|) i soli lock esistenti impattati sotto mutex fail-closed."""
    res_root = Path(root).resolve()
    all_rels = list(committed_rels) + list(deleted_rels)
    impacted = _collect_impacted_existing_locks(res_root, all_rels)
    if not impacted:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError("PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non valido pre-swap.")
    assert_refreeze_authorized(
        res_root, all_rels, has_valid_gov_token=has_valid_gov_token,
        attested_tier_b=attested_tier_b, staging_dir=staging_dir,
    )
    updated: List[str] = []
    for lock_name in sorted(impacted.keys()):
        _apply_single_lock_refreeze(res_root, lock_name, impacted[lock_name], committed_rels, deleted_rels)
        updated.append(lock_name)
    return updated
