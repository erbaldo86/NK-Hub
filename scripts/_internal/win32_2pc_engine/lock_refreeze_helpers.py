# -*- coding: utf-8 -*-
"""Helper puri per mapping chiavi, guardie reparse e costruzione payload refreeze lock."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_common.oracle_lock import (
    build_oracle_lock_payload_dict,
    compute_lf_sha256,
    compute_lf_sha256_bytes,
    has_oracle_sibling_scope,
)
from _internal.nk_common.staging_manifest import is_reparse_entry, no_dup_pairs_hook

from .constants import TwoPhaseCommitError, compute_sha256
from .governance_auth import resolve_governance_hmac_key_path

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


def _lr_is_reparse(path: Path) -> bool:
    mod = sys.modules.get(f"{__package__}.lock_refreeze") if __package__ else None
    fn = getattr(mod, "is_reparse_entry", is_reparse_entry) if mod is not None else is_reparse_entry
    return bool(fn(path))


def _assert_no_reparse_rel_chain(res_root: Path, clean_rel: str) -> Path:
    curr = res_root
    if _lr_is_reparse(curr):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {curr}")
    for part in clean_rel.split("/"):
        curr = curr / part
        if _lr_is_reparse(curr):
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


def _collect_filtered_impacted_locks(
    res_root: Path, all_rels: Sequence[str], skip_locks: Sequence[str],
) -> Dict[str, Path]:
    skip_set = {str(s) for s in skip_locks if str(s)}
    return {k: v for k, v in _collect_impacted_existing_locks(res_root, all_rels).items() if k not in skip_set}


def _apply_committed_rel_to_map(res_root: Path, lock_name: str, rel: str, files_map: Dict[str, str]) -> None:
    if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is None:
        return
    prod_fp = _assert_no_reparse_rel_chain(res_root, _normalize_rel(rel)).resolve()
    if _lr_is_reparse(prod_fp):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {rel}")
    if not prod_fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {rel}")
    if prod_fp.is_file():
        files_map[lock_key] = compute_lf_sha256(prod_fp)
    else:
        files_map.pop(lock_key, None)


def _apply_staged_bytes_to_map(
    res_root: Path, lock_name: str, rel: str, stg_bytes: bytes, files_map: Dict[str, str],
) -> None:
    if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is None:
        return
    prod_fp = _assert_no_reparse_rel_chain(res_root, _normalize_rel(rel)).resolve()
    if _lr_is_reparse(prod_fp):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {rel}")
    if not prod_fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {rel}")
    files_map[lock_key] = compute_lf_sha256_bytes(stg_bytes)


def _assert_no_forbidden_sibling_keys(res_root: Path, lock_name: str, files_map: Dict[str, str]) -> None:
    if lock_name == "oracle_lock.json" and not has_oracle_sibling_scope(res_root):
        if any(str(k).replace("\\", "/").startswith("../") for k in files_map):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY: {lock_name}")


def _read_existing_lock_files_map(lock_file: Path) -> Dict[str, str]:
    saved = json.loads(
        lock_file.read_text(encoding="utf-8-sig"),
        object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=TwoPhaseCommitError),
    )
    return dict(saved.get("files") or {})


def _build_single_refrozen_lock_entry(
    res_root: Path, lock_name: str, lock_file: Path,
    staged_entries: Sequence[Tuple[str, bytes]], deleted_rels: Sequence[str],
) -> Tuple[str, str, Path, bytes, str]:
    target_dir = _lock_target_dir(res_root, lock_name)
    if _lr_is_reparse(lock_file) or _lr_is_reparse(target_dir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lock_name}")
    files_map = _read_existing_lock_files_map(lock_file)
    for rel, stg_bytes in staged_entries:
        _apply_staged_bytes_to_map(res_root, lock_name, rel, stg_bytes, files_map)
    for rel in deleted_rels:
        if (lock_key := _map_rel_to_lock_keys(res_root, rel).get(lock_name)) is not None:
            files_map.pop(lock_key, None)
    _assert_no_forbidden_sibling_keys(res_root, lock_name, files_map)
    if not files_map:
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lock_name}: empty_files_map")
    is_gov = lock_name == "governance_lock.json"
    gov_kp = resolve_governance_hmac_key_path() if is_gov else None
    payload = build_oracle_lock_payload_dict(
        lock_file, target_dir, dict(sorted(files_map.items())), sign_hmac=is_gov, hmac_key_path=gov_kp,
    )
    raw_bytes = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    return (lock_name, f"nk_tracking/{lock_name}", lock_file, raw_bytes, compute_sha256(raw_bytes))
