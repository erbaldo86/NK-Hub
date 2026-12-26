# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib lock co-swap and pre-swap digest helpers for win32_2pc_engine promoter.
"""Helper coesi pure-stdlib per co-swap lock, digest manifest e pre-validazione staging 2PC."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.governance_seal import backup_governance_seal, write_governance_lock_seal
from _internal.nk_common.io import canonical_json_bytes
from _internal.nk_common.tas_ssot_io import (
    parse_deleted_files_manifest,
    parse_deleted_files_manifest_bytes,
)

from _internal.win32_2pc_engine import TwoPhaseCommitEngine
from . import constants as _consts
from .constants import (
    TwoPhaseCommitError,
    _assert_no_external_reparse,
    _is_reparse_point,
    _win_long_path,
    compute_sha256,
)
from .lock_refreeze import acquire_sorted_oracle_mutexes
from .tensor_session_guard import compute_staging_manifest_sha256

_PROMOTER_MODS = (
    "_internal.win32_2pc_engine.promoter",
    "scripts._internal.win32_2pc_engine.promoter",
)


def _canon_mod_name(obj: Any) -> str:
    mod_name = str(getattr(obj, "__module__", "") or "")
    return mod_name[8:] if mod_name.startswith("scripts.") else mod_name


def _is_unpatched_binding(val: Any, default: Any) -> bool:
    if val is default:
        return True
    if not (callable(val) and callable(default)):
        return False
    q_val = getattr(val, "__qualname__", None)
    q_def = getattr(default, "__qualname__", None)
    return bool(q_val) and q_val == q_def and _canon_mod_name(val) == _canon_mod_name(default)


def _prom_attr(name: str, default: Any) -> Any:
    """Risolve attributi monkeypatchati su _internal o scripts._internal promoter senza shadow."""
    for mod_name in _PROMOTER_MODS:
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            val = getattr(mod, name)
            if not _is_unpatched_binding(val, default):
                return val
    return default


def _collect_staged_json_to_validate(
    staging_files: List[Path], deleted_manifest: Path, real_root: Path, staging_dir: Path
) -> List[Path]:
    all_stg_json = [p for p in staging_files if p.suffix.lower() == ".json"]
    if deleted_manifest.exists() and deleted_manifest.is_file():
        _assert_no_external_reparse(deleted_manifest, real_root, stop_at=staging_dir)
        all_stg_json.append(deleted_manifest)
    return all_stg_json


def _build_dry_run_result(
    milestone: Optional[str],
    to_promote: List[Any],
    unchanged: List[str],
    validated_deletions: List[Tuple[str, Path]],
    overridden_paths: List[str],
    stg_manifest_sha: str,
) -> Dict[str, Any]:
    return {
        "status": "DRY_RUN_OK",
        "passed": True,
        "dry_run": True,
        "milestone": milestone,
        "to_promote": [str(rp) for _, rp, _, _, _ in to_promote],
        "unchanged_files": unchanged,
        "deleted_files": [str(rp) for rp, _ in validated_deletions],
        "overridden_paths": overridden_paths,
        "staging_manifest_sha256": stg_manifest_sha,
    }


def _write_single_lock_co_swap(
    engine: TwoPhaseCommitEngine, root: Path, entry: Tuple[str, str, Path, bytes, str]
) -> None:
    lk_name, lk_rel, lk_file, lk_bytes, _lk_sha = entry
    verdict = engine.atomic_write(lk_file, lk_bytes)
    if verdict.verdict != "COMMIT":
        raise TwoPhaseCommitError(f"Co-swap lock fallito su {lk_rel}: {verdict.reason}")
    if lk_name == "governance_lock.json":
        seal_fn = _prom_attr("write_governance_lock_seal", write_governance_lock_seal)
        seal_res = seal_fn(root, lk_file)
        if not seal_res.get("passed"):
            raise TwoPhaseCommitError(f"Co-swap sigillo EX-06 fallito: {seal_res.get('error')}")


def _apply_lock_co_swaps(
    engine: TwoPhaseCommitEngine,
    root: Path,
    lock_writes: Sequence[Tuple[str, str, Path, bytes, str]],
    rollback_cb: Any,
    seal_backup: Optional[List[Optional[Dict[str, Any]]]] = None,
) -> None:
    if not lock_writes:
        return
    lock_names = [lk_name for lk_name, _, _, _, _ in lock_writes]
    acq_fn = _prom_attr("acquire_sorted_oracle_mutexes", acquire_sorted_oracle_mutexes)
    backup_fn = _prom_attr("backup_governance_seal", backup_governance_seal)
    write_single_fn = _prom_attr("_write_single_lock_co_swap", _write_single_lock_co_swap)
    try:
        with acq_fn(root, lock_names):
            if seal_backup is not None and "governance_lock.json" in lock_names:
                seal_backup[0] = backup_fn(root)
            for entry in lock_writes:
                write_single_fn(engine, root, entry)
    except Exception as exc:
        rollback_cb()
        if isinstance(exc, TwoPhaseCommitError):
            raise
        raise TwoPhaseCommitError(f"2PC Lock co-swap aborted and rolled back: {exc}") from exc


def _read_deleted_manifest_once(
    deleted_manifest: Path,
) -> Tuple[Optional[bytes], List[str], Optional[str]]:
    """Legge .deleted_files.json una sola volta in RAM evitando TOCTOU pre-swap."""
    if (
        not deleted_manifest.exists()
        or _is_reparse_point(deleted_manifest)
        or not deleted_manifest.is_file()
    ):
        return None, [], None
    raw_bytes = _win_long_path(deleted_manifest).read_bytes()
    try:
        parsed_rels = parse_deleted_files_manifest_bytes(raw_bytes, manifest_label=deleted_manifest)
        return raw_bytes, parsed_rels, None
    except ValueError as exc:
        return raw_bytes, [], str(exc)


def _compute_batch_digests_and_manifest_sha(
    staging_dir: Path,
    staging_files: Sequence[Path],
    deleted_manifest: Path,
    subdirs: Optional[List[str]],
    excl_lanes: bool,
    *,
    deleted_raw_bytes: Optional[bytes] = None,
) -> Tuple[Dict[str, Tuple[bytes, str]], str]:
    """Calcola SHA-256 una sola volta per ogni file in staging per manifest e 2PC."""
    precomputed: Dict[str, Tuple[bytes, str]] = {}
    for stg_file in staging_files:
        raw_b = _win_long_path(stg_file).read_bytes()
        precomputed[stg_file.relative_to(staging_dir).as_posix()] = (raw_b, compute_sha256(raw_b))
    facade_sha_fn = _consts._get_facade_attr(
        "compute_staging_manifest_sha256", compute_staging_manifest_sha256
    )
    prom_sha_fn = _prom_attr("compute_staging_manifest_sha256", compute_staging_manifest_sha256)
    facade_patched = not _is_unpatched_binding(facade_sha_fn, compute_staging_manifest_sha256)
    prom_patched = not _is_unpatched_binding(prom_sha_fn, compute_staging_manifest_sha256)
    if subdirs or facade_patched or prom_patched:
        sha_fn = prom_sha_fn if prom_patched else facade_sha_fn
        return precomputed, sha_fn(staging_dir, exclude_lanes=excl_lanes)
    manifest: Dict[str, str] = {rel_k: pair[1] for rel_k, pair in precomputed.items()}
    if deleted_raw_bytes is not None:
        manifest[".deleted_files.json"] = compute_sha256(deleted_raw_bytes)
    elif (
        deleted_manifest.exists()
        and not _is_reparse_point(deleted_manifest)
        and deleted_manifest.is_file()
    ):
        manifest[".deleted_files.json"] = compute_sha256(
            _win_long_path(deleted_manifest).read_bytes()
        )
    ordered_manifest = {k: manifest[k] for k in sorted(manifest)}
    return precomputed, compute_sha256(canonical_json_bytes(ordered_manifest))


def _collect_pre_lock_rels(
    staging_files: Sequence[Path],
    staging_dir: Path,
    deleted_manifest: Path,
    precomputed_deleted_rels: Optional[Sequence[str]] = None,
) -> List[str]:
    rels = [p.relative_to(staging_dir).as_posix() for p in staging_files]
    if precomputed_deleted_rels is not None:
        rels.extend(precomputed_deleted_rels)
    elif deleted_manifest.is_file():
        try:
            rels.extend(parse_deleted_files_manifest(deleted_manifest))
        except ValueError:
            return rels
    return rels


__all__ = [
    "_apply_lock_co_swaps",
    "_build_dry_run_result",
    "_collect_pre_lock_rels",
    "_collect_staged_json_to_validate",
    "_compute_batch_digests_and_manifest_sha",
    "_prom_attr",
    "_read_deleted_manifest_once",
    "_write_single_lock_co_swap",
]
