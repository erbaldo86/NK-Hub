# -*- coding: utf-8 -*-
"""Primitive I/O, discovery sub-lane, rilevazione conflitti e materializzazione verificata su NVMe."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple, Union

from _internal.nk_common.lane_paths import resolve_staging_dir, validate_lane_id
from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.paths import strip_rel_dot_prefix
from _internal.nk_common.staging_manifest import LANE_CONTAINER_DIRNAME, is_reparse_entry
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

from .constants import TwoPhaseCommitError
from .io_and_paths import _atomic_write_bytes, _resolve_repo_root


def _assert_no_reparse_in_chain(anchor: Path, target: Path, context: str) -> None:
    """Rifiuta symlink, junction o reparse point su target e su ogni antenato fino ad anchor."""
    if is_reparse_entry(anchor):
        raise OSError(f"Reparse point vietato su {context}: {anchor}")
    cur = Path(os.path.normpath(str(target)))
    anc_norm = Path(os.path.normpath(str(anchor)))
    while True:
        if is_reparse_entry(cur):
            raise OSError(f"Reparse point vietato su {context}: {cur}")
        if cur == anc_norm or cur.parent == cur:
            break
        cur = cur.parent


def is_sublane_of(lane_id: str, parent_lane: str) -> bool:
    """True se lane_id appartiene gerarchicamente a parent_lane (prefisso _ o -)."""
    norm_sub, norm_parent = validate_lane_id(lane_id), validate_lane_id(parent_lane)
    return norm_sub != norm_parent and (norm_sub.startswith(f"{norm_parent}_") or norm_sub.startswith(f"{norm_parent}-"))


def discover_sublanes(repo_root: Union[str, Path], parent_lane: str) -> List[Tuple[str, Path]]:
    """Individua in ordine deterministico le sub-lane reali in .staging/lanes/ senza reparse."""
    norm_parent = validate_lane_id(parent_lane)
    root = _resolve_repo_root(repo_root)
    lanes_dir = root / ".staging" / LANE_CONTAINER_DIRNAME
    _assert_no_reparse_in_chain(root, lanes_dir, "gerarchia lanes")
    if not lanes_dir.is_dir():
        return []
    found: List[Tuple[str, Path]] = []
    for entry in sorted(lanes_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        if is_reparse_entry(entry):
            raise OSError(f"Reparse point vietato su directory sub-lane: {entry}")
        try:
            norm_sub = validate_lane_id(entry.name)
        except ValueError:
            continue
        if is_sublane_of(norm_sub, norm_parent):
            found.append((norm_sub, entry.resolve()))
    return found


def _resolve_explicit_sublanes(root: Path, norm_parent: str, sublane_ids: Sequence[str]) -> List[Tuple[str, Path]]:
    resolved: List[Tuple[str, Path]] = []
    for raw_sub in sorted(set(sublane_ids)):
        norm_sub = validate_lane_id(raw_sub)
        if not is_sublane_of(norm_sub, norm_parent):
            raise ValueError(f"La lane {norm_sub!r} non e sub-lane di {norm_parent!r}.")
        _assert_no_reparse_in_chain(root, root / ".staging" / LANE_CONTAINER_DIRNAME / norm_sub, f"sub-lane {norm_sub}")
        sub_dir, _ = resolve_staging_dir(root, lane_id=norm_sub)
        resolved.append((norm_sub, sub_dir))
    return resolved


def _parse_sublane_deletes(sub_id: str, sub_dir: Path) -> List[str]:
    del_manifest = sub_dir / ".deleted_files.json"
    if not del_manifest.is_file():
        return []
    if is_reparse_entry(del_manifest):
        raise OSError(f"Reparse point vietato su .deleted_files.json di {sub_id}")
    return [norm for p in parse_deleted_files_manifest(del_manifest) if (norm := strip_rel_dot_prefix(str(p)))]


def _collect_sublane_changes(root: Path, sub_id: str, sub_dir: Path) -> Tuple[Dict[str, Path], List[str]]:
    _assert_no_reparse_in_chain(root, sub_dir, f"sub-lane {sub_id}")
    writes: Dict[str, Path] = {}
    if sub_dir.is_dir():
        for w_root, dirs, files in os.walk(sub_dir, followlinks=False):
            w_p = Path(w_root)
            for d in dirs:
                if is_reparse_entry(w_p / d):
                    raise OSError(f"Reparse point vietato in sub-lane {sub_id}: {w_p / d}")
            for fn in files:
                if fn in (".gitkeep", ".deleted_files.json"):
                    continue
                fp = w_p / fn
                if is_reparse_entry(fp):
                    raise OSError(f"Reparse point vietato su file sub-lane {sub_id}: {fp}")
                writes[fp.relative_to(sub_dir).as_posix()] = fp
    return writes, _parse_sublane_deletes(sub_id, sub_dir)


def _detect_and_collect_disjoint_merge(
    root: Path, sources: List[Tuple[str, Path]]
) -> Tuple[Dict[str, Tuple[str, Path]], List[str], List[Dict[str, Any]]]:
    owner_map: Dict[str, Tuple[str, str]] = {}
    merged_files: Dict[str, Tuple[str, Path]] = {}
    merged_deletes: Dict[str, str] = {}
    conflicts: List[Dict[str, Any]] = []

    for src_id, src_dir in sources:
        writes, deletes = _collect_sublane_changes(root, src_id, src_dir)
        for rel_p, fp in writes.items():
            key = rel_p.casefold()
            if key in owner_map:
                conflicts.append({"path": rel_p, "lanes": [owner_map[key][0], src_id], "kind": owner_map[key][1]})
            else:
                owner_map[key] = (src_id, "write")
                merged_files[rel_p] = (src_id, fp)
        for del_p in deletes:
            key = del_p.casefold()
            if key in owner_map:
                conflicts.append({"path": del_p, "lanes": [owner_map[key][0], src_id], "kind": "delete"})
            else:
                owner_map[key] = (src_id, "delete")
                merged_deletes[key] = del_p

    return merged_files, sorted(merged_deletes.values()), conflicts


def _materialize_tmp_with_hashes(
    root: Path, dst_dir: Path, merged_files: Dict[str, Tuple[str, Path]], merged_deletes: List[str]
) -> Dict[str, str]:
    dst_dir.mkdir(parents=True, exist_ok=True)
    src_hashes: Dict[str, str] = {}
    for rel_p, (_src_id, src_fp) in merged_files.items():
        _assert_no_reparse_in_chain(root, src_fp, f"sorgente sub-lane {rel_p}")
        if not src_fp.is_file():
            raise TwoPhaseCommitError(f"Sorgente sub-lane non valido durante merge: {src_fp}")
        data = src_fp.read_bytes()
        src_hashes[rel_p] = hashlib.sha256(data).hexdigest()
        dst_fp = dst_dir / rel_p
        dst_fp.parent.mkdir(parents=True, exist_ok=True)
        dst_fp.write_bytes(data)
    if merged_deletes:
        (dst_dir / ".deleted_files.json").write_text(json.dumps(merged_deletes, indent=2, ensure_ascii=False), encoding="utf-8")
    return src_hashes


def _snapshot_parent_staging(parent_stg: Path, snap_dir: Path) -> bool:
    """Salva uno snapshot completo di parent_stg su NVMe prima della materializzazione."""
    if not parent_stg.exists():
        return False
    for w_root, dirs, files in os.walk(parent_stg, followlinks=False):
        w_p = Path(w_root)
        for d in dirs:
            if is_reparse_entry(w_p / d):
                raise OSError(f"Reparse point vietato nello snapshot parent staging: {w_p / d}")
        rel_dir = w_p.relative_to(parent_stg)
        for fn in files:
            src_f = w_p / fn
            if is_reparse_entry(src_f):
                raise OSError(f"Reparse point vietato nello snapshot parent staging: {src_f}")
            dst_f = snap_dir / rel_dir / fn
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            dst_f.write_bytes(src_f.read_bytes())
    return True


def _restore_parent_staging_snapshot(parent_stg: Path, snap_dir: Path, existed: bool) -> None:
    """Ripristina parent_stg allo stato pre-merge in caso di fallimento di _promote_parent_tree."""
    safe_rmtree(parent_stg)
    if not existed:
        return
    parent_stg.mkdir(parents=True, exist_ok=True)
    for w_root, _dirs, files in os.walk(snap_dir, followlinks=False):
        w_p = Path(w_root)
        rel_dir = w_p.relative_to(snap_dir)
        for fn in files:
            dst_f = parent_stg / rel_dir / fn
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_bytes(dst_f, (w_p / fn).read_bytes())


def _materialize_parent_verified(
    root: Path, parent_stg: Path, norm_parent: str, tmp_merge: Path,
    merged_files: Dict[str, Tuple[str, Path]], merged_deletes: List[str], src_hashes: Dict[str, str],
) -> None:
    _assert_no_reparse_in_chain(root, parent_stg, "parent staging")
    parent_stg.mkdir(parents=True, exist_ok=True)
    for rel_p, (owner_id, src_fp) in merged_files.items():
        expected_sha = src_hashes[rel_p]
        dst_fp = parent_stg / rel_p
        _assert_no_reparse_in_chain(parent_stg, dst_fp, f"destinazione parent staging {rel_p}")
        if owner_id == norm_parent and dst_fp.is_file():
            if hashlib.sha256(dst_fp.read_bytes()).hexdigest() != expected_sha:
                raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH su file parent preservato: {rel_p}")
            continue
        tmp_fp = tmp_merge / rel_p
        if not tmp_fp.is_file():
            raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH: file tmp_merge mancante per {rel_p}")
        tmp_bytes = tmp_fp.read_bytes()
        if hashlib.sha256(tmp_bytes).hexdigest() != expected_sha:
            raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH in tmp_merge per {rel_p}")
        _assert_no_reparse_in_chain(root, src_fp, f"sorgente sub-lane {rel_p}")
        if not src_fp.is_file() or hashlib.sha256(src_fp.read_bytes()).hexdigest() != expected_sha:
            raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH su sorgente sub-lane {rel_p}")
        dst_fp.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_bytes(dst_fp, tmp_bytes)
        if hashlib.sha256(dst_fp.read_bytes()).hexdigest() != expected_sha:
            raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH su parent staging {rel_p}")
    if merged_deletes:
        del_dst = parent_stg / ".deleted_files.json"
        _assert_no_reparse_in_chain(parent_stg, del_dst, "manifest cancellazioni parent staging")
        del_bytes = json.dumps(merged_deletes, indent=2, ensure_ascii=False).encode("utf-8")
        _atomic_write_bytes(del_dst, del_bytes)
