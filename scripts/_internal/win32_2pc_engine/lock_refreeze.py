# -*- coding: utf-8 -*-
"""Verifica pre-swap, refreeze atomico O(|batch|) dei 2 lock non-holdout e snapshot durevoli NVMe."""

from __future__ import annotations

import ast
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
from _internal.nk_common.oracle_lock import GOV_LOCK_EXTRA_REPO_FILES, build_oracle_lock_payload_dict, compute_lf_sha256, compute_lf_sha256_bytes, has_oracle_sibling_scope, scan_directory_lf_hashes, verify_oracle_lock_manifest, write_oracle_lock_manifest
from _internal.nk_common.oracle_policy import is_excluded_oracle_genome_key
from .constants import TwoPhaseCommitError, _atomic_write_bytes, _win_long_path, compute_crc32, compute_sha256, is_protected_governance_path  # noqa: F401
from .governance_auth import _read_hmac_key_bytes, ensure_governance_hmac_key, resolve_governance_hmac_key_path
from .tier_classifier import classify_staging_tier

_hash_target_files: Any = None


def _get_hash_target_files() -> Any:
    global _hash_target_files
    if _hash_target_files is None:
        from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files as _fn

        _hash_target_files = _fn
    return _hash_target_files

REFREEZABLE_LOCKS: Tuple[str, str] = ("oracle_lock.json", "governance_lock.json")
_GOV_SEAL_REL_LOW, _INTERNAL_INDEX_SCHEMA_VERSION = "scripts/_internal/nk_common/governance_seal.py", "1.0.0-Generation"
_INTERNAL_INDEX_NAME, _INTERNAL_INDEX_REL = "internal_integrity_index.json", "nk_tracking/internal_integrity_index.json"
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


def _build_gov_extra_map_nc(extra_files: Sequence[str]) -> Dict[str, str]:
    return {(p.lower() if os.name == "nt" else p): p for p in extra_files}


def _eval_gov_extra_tuple(val_node: ast.AST) -> Optional[Tuple[str, ...]]:
    try:
        parsed = ast.literal_eval(val_node)
    except (SyntaxError, ValueError):
        return None
    ok = isinstance(parsed, (tuple, list)) and all(isinstance(x, str) and x.startswith("../") for x in parsed)
    return tuple(parsed) if ok else None


def _extract_gov_extra_files_from_source(raw_bytes: bytes) -> Optional[Tuple[str, ...]]:
    try:
        tree = ast.parse(raw_bytes.decode("utf-8-sig"))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return None
    for stmt in tree.body:
        val = getattr(stmt, "value", None)
        tgts = [stmt.target] if isinstance(stmt, ast.AnnAssign) else (stmt.targets if isinstance(stmt, ast.Assign) else ())
        if val is not None and any(isinstance(t, ast.Name) and t.id == "GOV_LOCK_EXTRA_REPO_FILES" for t in tgts):
            return _eval_gov_extra_tuple(val)
    return None


def _resolve_gov_extra_files(staged_entries: Sequence[Tuple[str, bytes]] = (), res_root: Optional[Path] = None) -> Tuple[Tuple[str, ...], bool]:
    for rel, stg_bytes in staged_entries:
        if _normalize_rel(rel).lower() == _GOV_SEAL_REL_LOW:
            if (extracted := _extract_gov_extra_files_from_source(stg_bytes)) is not None:
                return extracted, True
            break
    return _resolve_disk_gov_extra(res_root) if res_root is not None else (tuple(GOV_LOCK_EXTRA_REPO_FILES), False)


def _lookup_gov_extra_key(clean: str, gov_extra_map: Optional[Mapping[str, str]]) -> Optional[str]:
    extra_map = gov_extra_map if gov_extra_map is not None else _build_gov_extra_map_nc(GOV_LOCK_EXTRA_REPO_FILES)
    extra_cand = f"../{clean}"
    return extra_map.get(extra_cand.lower() if os.name == "nt" else extra_cand)


def _map_rel_to_lock_keys(root: Path, rel_posix: str, *, gov_extra_map: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    clean = _normalize_rel(rel_posix)
    if not clean or _has_unsafe_rel_parts(clean) or _is_ignored_rel(clean):
        return {}
    mapped: Dict[str, str] = {}
    if (o_key := _map_oracle_lock_key(root, clean)) is not None:
        mapped["oracle_lock.json"] = o_key
    if canonical_extra := _lookup_gov_extra_key(clean, gov_extra_map):
        mapped["governance_lock.json"] = canonical_extra
    elif clean.lower().startswith("scripts/") and len(clean) > 8:
        mapped["governance_lock.json"] = clean[8:]
    return mapped


def _lock_target_dir(root: Path, lock_name: str) -> Path:
    targets = {"oracle_lock.json": root / "tests", "governance_lock.json": root / "scripts", _INTERNAL_INDEX_NAME: root / "scripts" / "_internal"}
    if lock_name not in targets:
        raise TwoPhaseCommitError(f"Lock non supportato per refreeze: {lock_name}")
    return targets[lock_name]


def _eff_gov_extra_map(root: Path, gov_extra_map: Optional[Mapping[str, str]]) -> Optional[Mapping[str, str]]:
    return gov_extra_map if gov_extra_map is not None else _disk_gov_ctx(Path(root).resolve(), "governance_lock.json")[2]


def _collect_impacted_existing_locks(root: Path, rel_paths: Sequence[str], *, gov_extra_map: Optional[Mapping[str, str]] = None) -> Dict[str, Path]:
    impacted: Dict[str, Path] = {}
    gmap = _eff_gov_extra_map(root, gov_extra_map)
    for rel in rel_paths:
        for lock_name in _map_rel_to_lock_keys(root, rel, gov_extra_map=gmap):
            if lock_name not in impacted and (lf := root / "nk_tracking" / lock_name).is_file():
                impacted[lock_name] = lf
    return impacted


def _collect_filtered_impacted_locks(res_root: Path, all_rels: Sequence[str], skip_locks: Sequence[str], *, gov_extra_map: Optional[Mapping[str, str]] = None) -> Dict[str, Path]:
    skip_set = {str(s) for s in skip_locks if str(s)}
    return {k: v for k, v in _collect_impacted_existing_locks(res_root, all_rels, gov_extra_map=gov_extra_map).items() if k not in skip_set}


def _resolve_lock_target_for_rel(res_root: Path, lock_name: str, rel: str, *, gov_extra_map: Optional[Mapping[str, str]] = None) -> Optional[Tuple[str, Path]]:
    if (lock_key := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gov_extra_map).get(lock_name)) is None:
        return None
    prod_fp = _assert_no_reparse_rel_chain(res_root, _normalize_rel(rel)).resolve()
    if _lr_is_reparse(prod_fp):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {rel}")
    if not prod_fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {rel}")
    return lock_key, prod_fp


def _resolve_disk_gov_extra(res_root: Path) -> Tuple[Tuple[str, ...], bool]:
    fp = _assert_no_reparse_rel_chain(res_root, _GOV_SEAL_REL_LOW).resolve()
    if _lr_is_reparse(fp) or not fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {_GOV_SEAL_REL_LOW}")
    if fp.is_file():
        try:
            if (ext := _extract_gov_extra_files_from_source(fp.read_bytes())) is not None:
                return ext, True
        except OSError:
            pass
    return tuple(GOV_LOCK_EXTRA_REPO_FILES), False


def _apply_committed_rel_to_map(res_root: Path, lk: str, rel: str, fmap: Dict[str, str], *, pinned_subset: bool = False, gov_extra_map: Optional[Mapping[str, str]] = None) -> None:
    if (res := _resolve_lock_target_for_rel(res_root, lk, rel, gov_extra_map=gov_extra_map)) is None:
        return
    if pinned_subset and res[0] not in fmap:
        return
    if res[1].is_file():
        fmap[res[0]] = compute_lf_sha256(res[1])
    else:
        fmap.pop(res[0], None)


def _apply_staged_bytes_to_map(res_root: Path, lk: str, rel: str, stg_bytes: bytes, fmap: Dict[str, str], *, pinned_subset: bool = False, gov_extra_map: Optional[Mapping[str, str]] = None) -> None:
    if (res := _resolve_lock_target_for_rel(res_root, lk, rel, gov_extra_map=gov_extra_map)) is not None:
        if pinned_subset and res[0] not in fmap:
            return
        fmap[res[0]] = compute_lf_sha256_bytes(stg_bytes)


def _apply_single_gov_extra_key(res_root: Path, fmap: Dict[str, str], key: str, stg_map: Mapping[str, bytes], del_low: set[str]) -> None:
    clean = _normalize_rel(key[3:])
    if not clean or _has_unsafe_rel_parts(clean):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {key}")
    rl = clean.lower()
    if rl in del_low:
        fmap.pop(key, None)
        return
    if rl in stg_map:
        fmap[key] = compute_lf_sha256_bytes(stg_map[rl])
        return
    fp = _assert_no_reparse_rel_chain(res_root, clean).resolve()
    if not fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {key}")
    if fp.is_file():
        fmap[key] = compute_lf_sha256(fp)


def _sync_staged_gov_extra_entries(res_root: Path, lk: str, fmap: Dict[str, str], stg: Sequence[Tuple[str, bytes]], dels: Sequence[str], extra: Optional[Tuple[str, ...]], active: bool) -> None:
    if lk != "governance_lock.json" or not active or extra is None:
        return
    stg_map, del_low, allowed = {_normalize_rel(r).lower(): b for r, b in stg}, {_normalize_rel(r).lower() for r in dels}, set(extra)
    for k in [k for k in fmap if str(k).replace("\\", "/").startswith("../") and k not in allowed]:
        fmap.pop(k, None)
    for key in extra:
        _apply_single_gov_extra_key(res_root, fmap, key, stg_map, del_low)


def _classify_internal_index_rel(rel_posix: str) -> Optional[Tuple[str, str]]:
    clean = _normalize_rel(rel_posix)
    low = clean.lower()
    if not clean or _has_unsafe_rel_parts(clean) or _is_ignored_rel(clean) or not low.endswith(".py"):
        return None
    return (clean, "internal") if low.startswith("scripts/_internal/") else ((clean, "schema") if low.startswith("scripts/schemas/") else None)


def _resolve_internal_index_target(res_root: Path, all_rels: Sequence[str], all_low: set[str]) -> Optional[Path]:
    if _INTERNAL_INDEX_REL.lower() in all_low or not any(_classify_internal_index_rel(r) is not None for r in all_rels):
        return None
    idx_file = res_root / "nk_tracking" / _INTERNAL_INDEX_NAME
    if _lr_is_reparse(idx_file.parent) or _lr_is_reparse(idx_file):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {_INTERNAL_INDEX_NAME}")
    return idx_file if idx_file.is_file() else None


def _pop_index_key(files_map: Dict[str, Any], clean_rel: str) -> None:
    low = clean_rel.lower()
    for key in [k for k in files_map if k.lower() == low]:
        files_map.pop(key, None)


def _make_internal_index_item(clean_rel: str, kind: str, raw: bytes) -> Dict[str, Any]:
    lf_raw = bytes(raw).replace(b"\r\n", b"\n")
    return {"kind": kind, "package": Path(clean_rel).parent.name, "sha256": compute_lf_sha256_bytes(lf_raw), "loc": len(lf_raw.decode("utf-8", errors="replace").splitlines())}


def _build_internal_integrity_index_entry(res_root: Path, idx_file: Path, stg: Sequence[Tuple[str, bytes]], dels: Sequence[str]) -> Tuple[str, str, Path, bytes, str]:
    tdir = _lock_target_dir(res_root, _INTERNAL_INDEX_NAME)
    if _lr_is_reparse(idx_file) or _lr_is_reparse(tdir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {_INTERNAL_INDEX_NAME}")
    try:
        saved = json.loads(idx_file.read_text(encoding="utf-8-sig"), object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=TwoPhaseCommitError))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {_INTERNAL_INDEX_NAME}: {exc}") from exc
    if not isinstance(saved, dict) or not isinstance(saved.get("files"), dict):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {_INTERNAL_INDEX_NAME}: invalid_schema")
    fmap: Dict[str, Any] = dict(saved["files"])
    for rel, raw in stg:
        if (cls := _classify_internal_index_rel(rel)) is not None:
            _pop_index_key(fmap, cls[0])
            fmap[cls[0]] = _make_internal_index_item(cls[0], cls[1], raw)
    for rel in dels:
        if (cls := _classify_internal_index_rel(rel)) is not None:
            _pop_index_key(fmap, cls[0])
    sfiles = {k: fmap[k] for k in sorted(fmap)}
    raw_b = (json.dumps({"schema_version": _INTERNAL_INDEX_SCHEMA_VERSION, "total_files": len(sfiles), "files": sfiles}, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return (_INTERNAL_INDEX_NAME, _INTERNAL_INDEX_REL, idx_file, raw_b, compute_sha256(raw_b))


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


def _lock_entries_match_disk(res_root: Path, lock_name: str, committed_rels: Sequence[str], deleted_rels: Sequence[str], files_map: Dict[str, str], *, pinned_subset: bool = False, gov_extra_map: Optional[Mapping[str, str]] = None) -> bool:
    for rel in committed_rels:
        if (resolved := _resolve_lock_target_for_rel(res_root, lock_name, rel, gov_extra_map=gov_extra_map)) is not None:
            lk, fp = resolved
            if pinned_subset and lk not in files_map:
                continue
            if files_map.get(lk) != (compute_lf_sha256(fp) if fp.is_file() else None):
                return False
    return not any((lk := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gov_extra_map).get(lock_name)) is not None and lk in files_map for rel in deleted_rels)


def _disk_gov_ctx(res_root: Path, lock_name: str) -> Tuple[Tuple[str, ...], bool, Optional[Dict[str, str]]]:
    if lock_name != "governance_lock.json":
        return (), False, None
    ext, from_disk = _resolve_disk_gov_extra(res_root)
    return ext, from_disk, _build_gov_extra_map_nc(ext)


def _disk_gov_cur_map(res_root: Path, tdir: Path, ext: Tuple[str, ...], from_disk: bool) -> Optional[Dict[str, str]]:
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


def is_explicitly_promoted_lock_coherent(root: Path, lock_name: str, committed_rels: Sequence[str], deleted_rels: Sequence[str]) -> bool:
    """True se lock_name e stato promosso esplicitamente in committed_rels ed e gia coerente su disco."""
    res_root = Path(root).resolve()
    if f"nk_tracking/{lock_name}".lower() not in {_normalize_rel(r).lower() for r in committed_rels}:
        return False
    lock_file, target_dir = res_root / "nk_tracking" / lock_name, _lock_target_dir(res_root, lock_name)
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir) or not lock_file.is_file():
        return False
    try:
        ext, from_disk, gmap = _disk_gov_ctx(res_root, lock_name)
        if not _lock_entries_match_disk(res_root, lock_name, committed_rels, deleted_rels, _read_existing_lock_files_map(lock_file), pinned_subset=_is_pinned_subset_lock(lock_file), gov_extra_map=gmap):
            return False
        cur_map = _disk_gov_cur_map(res_root, target_dir, ext, from_disk)
        return bool(verify_oracle_lock_manifest(lock_file, target_dir, current_map=cur_map, require_hmac=(lock_name == "governance_lock.json")).get("passed"))
    except (OSError, ValueError, TwoPhaseCommitError):
        return False


def _build_single_refrozen_lock_entry(res_root: Path, lk: str, lfile: Path, stg: Sequence[Tuple[str, bytes]], dels: Sequence[str], *, gmap: Optional[Mapping[str, str]] = None, gfiles: Optional[Tuple[str, ...]] = None, gfrom: bool = False) -> Tuple[str, str, Path, bytes, str]:
    tdir = _lock_target_dir(res_root, lk)
    if _lr_is_reparse(lfile) or _lr_is_reparse(tdir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lk}")
    fmap, pinned = _read_existing_lock_files_map(lfile), _is_pinned_subset_lock(lfile)
    _prune_excluded_oracle_keys(lk, fmap)
    for rel, raw in stg:
        _apply_staged_bytes_to_map(res_root, lk, rel, raw, fmap, pinned_subset=pinned, gov_extra_map=gmap)
    for rel in dels:
        if (k := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gmap).get(lk)) is not None:
            fmap.pop(k, None)
    _sync_staged_gov_extra_entries(res_root, lk, fmap, stg, dels, gfiles, gfrom)
    _assert_no_forbidden_sibling_keys(res_root, lk, fmap)
    if not fmap:
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lk}: empty_files_map")
    gov_kp = resolve_governance_hmac_key_path(repo_root=res_root) if lk == "governance_lock.json" else None
    payload = build_oracle_lock_payload_dict(lfile, tdir, dict(sorted(fmap.items())), sign_hmac=False, hmac_key_path=gov_kp)
    if pinned:
        payload["mode"] = "pinned_subset"
    raw_b = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    return (lk, f"nk_tracking/{lk}", lfile, raw_b, compute_sha256(raw_b))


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
            current_map = _pre_swap_cur_map(res_root, lock_name, lock_file, target_dir)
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


def _build_all_refrozen_entries(res_root: Path, impacted: Dict[str, Path], idx_file: Optional[Path], stg: Sequence[Tuple[str, bytes]], dels: Sequence[str], gmap: Mapping[str, str], gfiles: Tuple[str, ...], gfrom: bool) -> List[Tuple[str, str, Path, bytes, str]]:
    mlocks = list(impacted.keys()) + ([_INTERNAL_INDEX_NAME] if idx_file is not None else [])
    with acquire_sorted_oracle_mutexes(res_root, mlocks):
        entries = [_build_single_refrozen_lock_entry(res_root, lk, impacted[lk], stg, dels, gmap=gmap, gfiles=gfiles, gfrom=gfrom) for lk in sorted(impacted.keys())]
        if idx_file is not None:
            entries.append(_build_internal_integrity_index_entry(res_root, idx_file, stg, dels))
        return entries


def prepare_refrozen_lock_payloads(root: Path, staged_entries: Sequence[Tuple[str, bytes]], deleted_rels: Sequence[str], *, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool = False, attested_tier_c: bool = False, staging_dir: Optional[Path] = None) -> List[Tuple[str, str, Path, bytes, str]]:
    """Pre-computa in RAM i manifest aggiornati dei 2 REFREEZABLE_LOCKS e dell'indice interno per co-swap atomico."""
    res_root = Path(root).resolve()
    all_rels = [rel for rel, _ in staged_entries] + list(deleted_rels)
    all_low = {_normalize_rel(r).lower() for r in all_rels}
    gov_extra_files, gov_from_staged = _resolve_gov_extra_files(staged_entries, res_root=res_root)
    gov_extra_map = _build_gov_extra_map_nc(gov_extra_files)
    skip_explicit = [k for k in REFREEZABLE_LOCKS if f"nk_tracking/{k}".lower() in all_low]
    impacted = _collect_filtered_impacted_locks(res_root, all_rels, skip_explicit, gov_extra_map=gov_extra_map)
    idx_file = _resolve_internal_index_target(res_root, all_rels, all_low)
    if not impacted and idx_file is None:
        return []
    if not pre_lock_valid:
        raise TwoPhaseCommitError("PRE_SWAP_ORACLE_LOCK_INVALID: impossibile eseguire refreeze su lock non valido pre-swap.")
    assert_refreeze_authorized(res_root, all_rels, has_valid_gov_token=has_valid_gov_token, attested_tier_b=attested_tier_b, attested_tier_c=attested_tier_c, staging_dir=staging_dir)
    return _build_all_refrozen_entries(res_root, impacted, idx_file, staged_entries, deleted_rels, gov_extra_map, gov_extra_files, gov_from_staged)


def _apply_single_lock_refreeze(res_root: Path, lock_name: str, lock_file: Path, committed_rels: Sequence[str], deleted_rels: Sequence[str]) -> None:
    target_dir = _lock_target_dir(res_root, lock_name)
    if is_reparse_entry(lock_file) or is_reparse_entry(target_dir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {lock_name}")
    ext, from_disk, gmap = _disk_gov_ctx(res_root, lock_name)
    with acquire_sorted_oracle_mutexes(res_root, [lock_name]):
        files_map, pinned_sub = _read_existing_lock_files_map(lock_file), _is_pinned_subset_lock(lock_file)
        _prune_excluded_oracle_keys(lock_name, files_map)
        for rel in committed_rels:
            _apply_committed_rel_to_map(res_root, lock_name, rel, files_map, pinned_subset=pinned_sub, gov_extra_map=gmap)
        for rel in deleted_rels:
            if (lock_key := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gmap).get(lock_name)) is not None:
                files_map.pop(lock_key, None)
        _sync_staged_gov_extra_entries(res_root, lock_name, files_map, (), deleted_rels, ext, from_disk)
        _assert_no_forbidden_sibling_keys(res_root, lock_name, files_map)
        if pinned_sub:
            res: Dict[str, Any] = {"passed": False, "error": "empty_files_map"}
            if files_map:
                payload = build_oracle_lock_payload_dict(lock_file, target_dir, dict(sorted(files_map.items())))
                payload["mode"] = "pinned_subset"
                ok, err = atomic_write_json(lock_file, payload, indent=2, ensure_ascii=False, reparse_check=is_reparse_entry)
                res = {"passed": ok, "error": err}
        else:
            write_kw = {"sign_hmac": True, "hmac_key_path": resolve_governance_hmac_key_path(repo_root=res_root)} if lock_name == "governance_lock.json" else {}
            res = write_oracle_lock_manifest(lock_file, target_dir, dict(sorted(files_map.items())), **write_kw)
        if not res.get("passed"):
            raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FAILED: {lock_name}: {res.get('error')}")


def _refreeze_impacted_under_lock(res_root: Path, impacted: Dict[str, Path], committed_rels: Sequence[str], deleted_rels: Sequence[str]) -> List[str]:
    updated: List[str] = []
    with acquire_sorted_oracle_mutexes(res_root, list(impacted.keys())):
        for lock_name in sorted(impacted.keys()):
            _apply_single_lock_refreeze(res_root, lock_name, impacted[lock_name], committed_rels, deleted_rels)
            updated.append(lock_name)
    return updated


def refreeze_impacted_locks_atomic(root: Path, committed_rels: Sequence[str], deleted_rels: Sequence[str], *, pre_lock_valid: bool, has_valid_gov_token: bool, attested_tier_b: bool = False, attested_tier_c: bool = False, staging_dir: Optional[Path] = None, skip_locks: Sequence[str] = ()) -> List[str]:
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
