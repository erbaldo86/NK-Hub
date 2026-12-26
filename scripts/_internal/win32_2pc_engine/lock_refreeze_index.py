# -*- coding: utf-8 -*-
# [ROLE]: Lock path mapping, governance extra-file resolution, and internal index builders.
"""Helper foglia pure-stdlib per mapping lock, file extra governance e internal integrity index."""

from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.oracle_lock import (
    GOV_LOCK_EXTRA_REPO_FILES,
    compute_lf_sha256,
    compute_lf_sha256_bytes,
)
from _internal.nk_common.oracle_policy import is_excluded_oracle_genome_key

from .constants import TwoPhaseCommitError, compute_sha256

REFREEZABLE_LOCKS: Tuple[str, str] = ("oracle_lock.json", "governance_lock.json")
_GOV_SEAL_REL_LOW, _INTERNAL_INDEX_SCHEMA_VERSION = (
    "scripts/_internal/nk_common/governance_seal.py",
    "1.0.0-Generation",
)
_INTERNAL_INDEX_NAME, _INTERNAL_INDEX_REL = (
    "internal_integrity_index.json",
    "nk_tracking/internal_integrity_index.json",
)
_IGNORED_PARTS_LOW = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_IGNORED_NAMES_LOW = frozenset(
    n.lower()
    for n in (
        *NK_LOCK_FILENAMES,
        ".bootstrap_fast_cache.json",
        ".fast_stat_cache.json",
        ".session_state.json",
        "session_anchor.jsonl",
    )
)
_LR_MODS = (
    "_internal.win32_2pc_engine.lock_refreeze",
    "scripts._internal.win32_2pc_engine.lock_refreeze",
)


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
    return (
        p.name.lower() in _IGNORED_NAMES_LOW
        or p.suffix.lower() in _IGNORED_SUFFIXES
        or any(pt.lower() in _IGNORED_PARTS_LOW for pt in p.parts)
    )


def _lr_is_reparse(path: Path) -> bool:
    return bool(is_reparse_entry(path))


def _call_lr_is_reparse(path: Path) -> bool:
    for mod_name in _LR_MODS:
        mod = sys.modules.get(mod_name)
        fn = getattr(mod, "_lr_is_reparse", None) if mod is not None else None
        if callable(fn) and fn is not _lr_is_reparse:
            return bool(fn(path))
    return _lr_is_reparse(path)


def _assert_no_reparse_rel_chain(res_root: Path, clean_rel: str) -> Path:
    curr = res_root
    if _call_lr_is_reparse(curr):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {curr}")
    for part in clean_rel.split("/"):
        curr = curr / part
        if _call_lr_is_reparse(curr):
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
    ok = isinstance(parsed, (tuple, list)) and all(
        isinstance(x, str) and x.startswith("../") for x in parsed
    )
    return tuple(parsed) if ok else None


def _extract_gov_extra_files_from_source(raw_bytes: bytes) -> Optional[Tuple[str, ...]]:
    try:
        tree = ast.parse(raw_bytes.decode("utf-8-sig"))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return None
    for stmt in tree.body:
        val = getattr(stmt, "value", None)
        tgts = (
            [stmt.target]
            if isinstance(stmt, ast.AnnAssign)
            else (stmt.targets if isinstance(stmt, ast.Assign) else ())
        )
        if val is not None and any(
            isinstance(t, ast.Name) and t.id == "GOV_LOCK_EXTRA_REPO_FILES" for t in tgts
        ):
            return _eval_gov_extra_tuple(val)
    return None


def _resolve_disk_gov_extra(res_root: Path) -> Tuple[Tuple[str, ...], bool]:
    fp = _assert_no_reparse_rel_chain(res_root, _GOV_SEAL_REL_LOW).resolve()
    if _call_lr_is_reparse(fp) or not fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {_GOV_SEAL_REL_LOW}")
    if fp.is_file():
        try:
            if (ext := _extract_gov_extra_files_from_source(fp.read_bytes())) is not None:
                return ext, True
        except OSError:
            pass
    return tuple(GOV_LOCK_EXTRA_REPO_FILES), False


def _resolve_gov_extra_files(
    staged_entries: Sequence[Tuple[str, bytes]] = (), res_root: Optional[Path] = None
) -> Tuple[Tuple[str, ...], bool]:
    for rel, stg_bytes in staged_entries:
        if _normalize_rel(rel).lower() == _GOV_SEAL_REL_LOW:
            if (extracted := _extract_gov_extra_files_from_source(stg_bytes)) is not None:
                return extracted, True
            break
    return (
        _resolve_disk_gov_extra(res_root)
        if res_root is not None
        else (tuple(GOV_LOCK_EXTRA_REPO_FILES), False)
    )


def _lookup_gov_extra_key(clean: str, gov_extra_map: Optional[Mapping[str, str]]) -> Optional[str]:
    extra_map = (
        gov_extra_map
        if gov_extra_map is not None
        else _build_gov_extra_map_nc(GOV_LOCK_EXTRA_REPO_FILES)
    )
    extra_cand = f"../{clean}"
    return extra_map.get(extra_cand.lower() if os.name == "nt" else extra_cand)


def _map_rel_to_lock_keys(
    root: Path, rel_posix: str, *, gov_extra_map: Optional[Mapping[str, str]] = None
) -> Dict[str, str]:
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
    targets = {
        "oracle_lock.json": root / "tests",
        "governance_lock.json": root / "scripts",
        _INTERNAL_INDEX_NAME: root / "scripts" / "_internal",
    }
    if lock_name not in targets:
        raise TwoPhaseCommitError(f"Lock non supportato per refreeze: {lock_name}")
    return targets[lock_name]


def _resolve_lock_target_for_rel(
    res_root: Path, lock_name: str, rel: str, *, gov_extra_map: Optional[Mapping[str, str]] = None
) -> Optional[Tuple[str, Path]]:
    if (
        lock_key := _map_rel_to_lock_keys(res_root, rel, gov_extra_map=gov_extra_map).get(lock_name)
    ) is None:
        return None
    prod_fp = _assert_no_reparse_rel_chain(res_root, _normalize_rel(rel)).resolve()
    if _call_lr_is_reparse(prod_fp):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {rel}")
    if not prod_fp.is_relative_to(res_root):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_PATH_ESCAPE: {rel}")
    return lock_key, prod_fp


def _apply_committed_rel_to_map(
    res_root: Path,
    lk: str,
    rel: str,
    fmap: Dict[str, str],
    *,
    pinned_subset: bool = False,
    gov_extra_map: Optional[Mapping[str, str]] = None,
) -> None:
    if (
        res := _resolve_lock_target_for_rel(res_root, lk, rel, gov_extra_map=gov_extra_map)
    ) is None:
        return
    if pinned_subset and res[0] not in fmap:
        return
    if res[1].is_file():
        fmap[res[0]] = compute_lf_sha256(res[1])
    else:
        fmap.pop(res[0], None)


def _apply_staged_bytes_to_map(
    res_root: Path,
    lk: str,
    rel: str,
    stg_bytes: bytes,
    fmap: Dict[str, str],
    *,
    pinned_subset: bool = False,
    gov_extra_map: Optional[Mapping[str, str]] = None,
) -> None:
    if (
        res := _resolve_lock_target_for_rel(res_root, lk, rel, gov_extra_map=gov_extra_map)
    ) is not None:
        if pinned_subset and res[0] not in fmap:
            return
        fmap[res[0]] = compute_lf_sha256_bytes(stg_bytes)


def _apply_single_gov_extra_key(
    res_root: Path, fmap: Dict[str, str], key: str, stg_map: Mapping[str, bytes], del_low: set[str]
) -> None:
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


def _sync_staged_gov_extra_entries(
    res_root: Path,
    lk: str,
    fmap: Dict[str, str],
    stg: Sequence[Tuple[str, bytes]],
    dels: Sequence[str],
    extra: Optional[Tuple[str, ...]],
    active: bool,
) -> None:
    if lk != "governance_lock.json" or not active or extra is None:
        return
    stg_map, del_low, allowed = (
        {_normalize_rel(r).lower(): b for r, b in stg},
        {_normalize_rel(r).lower() for r in dels},
        set(extra),
    )
    for k in [k for k in fmap if str(k).replace("\\", "/").startswith("../") and k not in allowed]:
        fmap.pop(k, None)
    for key in extra:
        _apply_single_gov_extra_key(res_root, fmap, key, stg_map, del_low)


def _classify_internal_index_rel(rel_posix: str) -> Optional[Tuple[str, str]]:
    clean = _normalize_rel(rel_posix)
    low = clean.lower()
    if (
        not clean
        or _has_unsafe_rel_parts(clean)
        or _is_ignored_rel(clean)
        or not low.endswith(".py")
    ):
        return None
    return (
        (clean, "internal")
        if low.startswith("scripts/_internal/")
        else ((clean, "schema") if low.startswith("scripts/schemas/") else None)
    )


def _resolve_internal_index_target(
    res_root: Path, all_rels: Sequence[str], all_low: set[str]
) -> Optional[Path]:
    if _INTERNAL_INDEX_REL.lower() in all_low or not any(
        _classify_internal_index_rel(r) is not None for r in all_rels
    ):
        return None
    idx_file = res_root / "nk_tracking" / _INTERNAL_INDEX_NAME
    if _call_lr_is_reparse(idx_file.parent) or _call_lr_is_reparse(idx_file):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {_INTERNAL_INDEX_NAME}")
    return idx_file if idx_file.is_file() else None


def _pop_index_key(files_map: Dict[str, Any], clean_rel: str) -> None:
    low = clean_rel.lower()
    for key in [k for k in files_map if k.lower() == low]:
        files_map.pop(key, None)


def _make_internal_index_item(clean_rel: str, kind: str, raw: bytes) -> Dict[str, Any]:
    lf_raw = bytes(raw).replace(b"\r\n", b"\n")
    return {
        "kind": kind,
        "package": Path(clean_rel).parent.name,
        "sha256": compute_lf_sha256_bytes(lf_raw),
        "loc": len(lf_raw.decode("utf-8", errors="replace").splitlines()),
    }


def _build_internal_integrity_index_entry(
    res_root: Path, idx_file: Path, stg: Sequence[Tuple[str, bytes]], dels: Sequence[str]
) -> Tuple[str, str, Path, bytes, str]:
    tdir = _lock_target_dir(res_root, _INTERNAL_INDEX_NAME)
    if _call_lr_is_reparse(idx_file) or _call_lr_is_reparse(tdir):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED: {_INTERNAL_INDEX_NAME}")
    try:
        saved = json.loads(
            idx_file.read_text(encoding="utf-8-sig"),
            object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=TwoPhaseCommitError),
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise TwoPhaseCommitError(
            f"ORACLE_LOCK_REFREEZE_FAILED: {_INTERNAL_INDEX_NAME}: {exc}"
        ) from exc
    if not isinstance(saved, dict) or not isinstance(saved.get("files"), dict):
        raise TwoPhaseCommitError(
            f"ORACLE_LOCK_REFREEZE_FAILED: {_INTERNAL_INDEX_NAME}: invalid_schema"
        )
    fmap: Dict[str, Any] = dict(saved["files"])
    for rel, raw in stg:
        if (cls := _classify_internal_index_rel(rel)) is not None:
            _pop_index_key(fmap, cls[0])
            fmap[cls[0]] = _make_internal_index_item(cls[0], cls[1], raw)
    for rel in dels:
        if (cls := _classify_internal_index_rel(rel)) is not None:
            _pop_index_key(fmap, cls[0])
    sfiles = {k: fmap[k] for k in sorted(fmap)}
    raw_b = (
        json.dumps(
            {
                "schema_version": _INTERNAL_INDEX_SCHEMA_VERSION,
                "total_files": len(sfiles),
                "files": sfiles,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    ).encode("utf-8")
    return (_INTERNAL_INDEX_NAME, _INTERNAL_INDEX_REL, idx_file, raw_b, compute_sha256(raw_b))


def _assert_no_forbidden_sibling_keys(
    res_root: Path, lock_name: str, files_map: Dict[str, str]
) -> None:
    _ = res_root
    if lock_name == "oracle_lock.json" and any(
        str(k).replace("\\", "/").startswith("../") for k in files_map
    ):
        raise TwoPhaseCommitError(f"ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY: {lock_name}")


def _read_existing_lock_files_map(lock_file: Path) -> Dict[str, str]:
    saved = json.loads(
        lock_file.read_text(encoding="utf-8-sig"),
        object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=TwoPhaseCommitError),
    )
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
    for stale_k in [
        k
        for k in files_map
        if str(k).replace("\\", "/").startswith("../") or is_excluded_oracle_genome_key(k)
    ]:
        files_map.pop(stale_k, None)


__all__ = [
    "REFREEZABLE_LOCKS",
    "_GOV_SEAL_REL_LOW",
    "_IGNORED_NAMES_LOW",
    "_IGNORED_PARTS_LOW",
    "_IGNORED_SUFFIXES",
    "_INTERNAL_INDEX_NAME",
    "_INTERNAL_INDEX_REL",
    "_INTERNAL_INDEX_SCHEMA_VERSION",
    "_apply_committed_rel_to_map",
    "_apply_single_gov_extra_key",
    "_apply_staged_bytes_to_map",
    "_assert_no_forbidden_sibling_keys",
    "_assert_no_reparse_rel_chain",
    "_build_gov_extra_map_nc",
    "_build_internal_integrity_index_entry",
    "_call_lr_is_reparse",
    "_classify_internal_index_rel",
    "_eval_gov_extra_tuple",
    "_extract_gov_extra_files_from_source",
    "_has_unsafe_rel_parts",
    "_is_ignored_rel",
    "_is_pinned_subset_lock",
    "_lock_target_dir",
    "_lookup_gov_extra_key",
    "_lr_is_reparse",
    "_make_internal_index_item",
    "_map_oracle_lock_key",
    "_map_rel_to_lock_keys",
    "_normalize_rel",
    "_pop_index_key",
    "_prune_excluded_oracle_keys",
    "_read_existing_lock_files_map",
    "_resolve_disk_gov_extra",
    "_resolve_gov_extra_files",
    "_resolve_internal_index_target",
    "_resolve_lock_target_for_rel",
    "_sync_staged_gov_extra_entries",
]
