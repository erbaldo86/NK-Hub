# -*- coding: utf-8 -*-
# [ROLE]: Sublane discovery, disjoint merge verification, and Tier-B path confinement helpers.
"""Helper foglia per confinamento percorsi, Tier-B collectors e merge disgiunto di sub-lane."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_reparse_entry
from _internal.nk_common.lane_registry import list_active_lanes, release_lane
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.paths import (
    is_nk_proget_online_path,
    resolve_staging_dir,
    strip_rel_dot_prefix,
    validate_lane_id,
)
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

from .canary_preswap import validate_staging_json_files
from .constants import (
    TwoPhaseCommitError,
    _assert_no_external_reparse,
    _atomic_write_bytes,
    _extract_patch_notes_headers,
    _is_reparse_point,
    _resolve_repo_root,
    _validate_win32_canonical_rel_path,
    _win_long_path,
    compute_sha256,
)
from .governance_auth import authorize_governance_override
from .tensor_session_guard import close_active_tensor_session_post_commit


def _assert_no_reparse_in_chain(anchor: Path, target: Path, context: str) -> None:
    if is_reparse_entry(anchor):
        raise OSError(f"Reparse point vietato su {context}: {anchor}")
    cur, anc_norm = Path(os.path.normpath(str(target))), Path(os.path.normpath(str(anchor)))
    while True:
        if is_reparse_entry(cur):
            raise OSError(f"Reparse point vietato su {context}: {cur}")
        if cur == anc_norm or cur.parent == cur:
            break
        cur = cur.parent


def _assert_no_reparse_in_rel_chain(root: Path, clean_rel: str) -> Path:
    """Verifica assenza symlink/junction su root e ogni segmento PRIMA di .resolve()."""
    curr = Path(root)
    if _is_reparse_point(curr):
        raise TwoPhaseCommitError(f"Reparse point o junction rilevata sulla root ({curr})")
    for part in clean_rel.split("/"):
        curr = curr / part
        if _is_reparse_point(curr):
            raise TwoPhaseCommitError(f"Reparse point o junction rilevata nel percorso ({curr})")
    return curr


def _resolve_confined_repo_target(
    raw_rel: Union[str, Path],
    root: Path,
    real_root: Path,
    *,
    check_rel_chain: bool,
    op_label: str,
) -> Tuple[str, Path]:
    clean_rel = _validate_win32_canonical_rel_path(raw_rel)
    raw_target = (
        _assert_no_reparse_in_rel_chain(root, clean_rel) if check_rel_chain else (root / clean_rel)
    )
    target = raw_target.resolve()
    _assert_no_external_reparse(target, real_root, stop_at=root)
    real_target = Path(os.path.realpath(str(target)))
    if is_nk_proget_online_path(target) or is_nk_proget_online_path(real_target):
        raise TwoPhaseCommitError(
            f"[NK_PROGET_ONLINE_READONLY] {op_label} 2PC vietata sul mirror read-only: {raw_rel}"
        )
    if real_target == real_root or real_root not in real_target.parents:
        raise TwoPhaseCommitError(
            f"Percorso di {op_label.lower()} fuori dalla root del repository: {raw_rel}"
        )
    return clean_rel, target


def _call_authorize_override(
    reason: Optional[str],
    token: Optional[str],
    rel_ctx: str,
    stg_sha: Optional[str],
    conv_id: Optional[str],
    *,
    repo_root: Optional[Path] = None,
) -> None:
    kw: Dict[str, Any] = {
        "staging_manifest_sha256": stg_sha,
        **({"conv_id": conv_id} if conv_id is not None else {}),
        **({"repo_root": repo_root} if repo_root is not None else {}),
    }
    authorize_governance_override(reason, token, rel_ctx, **kw)


def _assert_not_tier_b_forbidden_mutation(
    rel_norm: str, target_path: Path, *, is_delete: bool, stg_bytes: bytes = b""
) -> None:
    name_low = Path(rel_norm).name.lower()
    if is_delete and rel_norm == "nk_tracking/quality_baseline.json":
        raise TwoPhaseCommitError(
            "Promozione Broker Tier B vieta cancellazione di quality_baseline.json."
        )
    if (
        name_low.startswith("checkpoint_")
        and name_low.endswith(".json")
        and _win_long_path(target_path).exists()
    ):
        raise TwoPhaseCommitError(
            f"Promozione Broker Tier B vieta sovrascrittura/cancellazione checkpoint ({rel_norm})."
        )
    if (
        rel_norm in ("patch_notes.md", "nk_genome/patch_notes.md")
        and _win_long_path(target_path).exists()
    ):
        if is_delete:
            raise TwoPhaseCommitError(
                f"Promozione Broker Tier B vieta cancellazione storico ({rel_norm})."
            )
        if _win_long_path(target_path).is_file():
            prod_headers = _extract_patch_notes_headers(
                _win_long_path(target_path).read_bytes().decode("utf-8-sig", errors="replace")
            )
            stg_headers = set(
                _extract_patch_notes_headers(stg_bytes.decode("utf-8-sig", errors="replace"))
            )
            if any(h not in stg_headers for h in prod_headers):
                raise TwoPhaseCommitError(
                    "Promozione Broker Tier B vieta rimozione header storici ## [...] "
                    f"in {rel_norm}."
                )


def _collect_tier_b_deletions(
    deleted_rel_paths: Sequence[str], root: Path, real_root: Path
) -> List[Tuple[str, Path]]:
    out: List[Tuple[str, Path]] = []
    for rel_del in deleted_rel_paths:
        clean_rel_del, del_target = _resolve_confined_repo_target(
            rel_del, root, real_root, check_rel_chain=True, op_label="Cancellazione"
        )
        _assert_not_tier_b_forbidden_mutation(clean_rel_del.lower(), del_target, is_delete=True)
        out.append((clean_rel_del, del_target))
    return out


def _collect_tier_b_payloads(
    staging_files: Sequence[Path],
    staging_dir: Path,
    root: Path,
    real_root: Path,
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None,
) -> List[Tuple[Path, Path, Path, bytes, str]]:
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
        _assert_not_tier_b_forbidden_mutation(
            clean_rel.lower(), prod_file, is_delete=False, stg_bytes=stg_bytes
        )
        out.append((stg_file, rel_path, prod_file, stg_bytes, stg_sha))
    return out


def is_sublane_of(lane_id: str, parent_lane: str) -> bool:
    """True se lane_id appartiene gerarchicamente a parent_lane (prefisso _ o -)."""
    norm_sub, norm_parent = validate_lane_id(lane_id), validate_lane_id(parent_lane)
    return norm_sub != norm_parent and (
        norm_sub.startswith(f"{norm_parent}_") or norm_sub.startswith(f"{norm_parent}-")
    )


def discover_sublanes(repo_root: Union[str, Path], parent_lane: str) -> List[Tuple[str, Path]]:
    """Individua in ordine deterministico le sub-lane reali in .staging/lanes/ senza reparse."""
    norm_parent, root = validate_lane_id(parent_lane), _resolve_repo_root(repo_root)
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


def _resolve_explicit_sublanes(
    root: Path, norm_parent: str, sublane_ids: Sequence[str]
) -> List[Tuple[str, Path]]:
    resolved: List[Tuple[str, Path]] = []
    for raw_sub in sorted(set(sublane_ids)):
        norm_sub = validate_lane_id(raw_sub)
        if not is_sublane_of(norm_sub, norm_parent):
            raise ValueError(f"La lane {norm_sub!r} non e sub-lane di {norm_parent!r}.")
        _assert_no_reparse_in_chain(
            root, root / ".staging" / LANE_CONTAINER_DIRNAME / norm_sub, f"sub-lane {norm_sub}"
        )
        resolved.append((norm_sub, resolve_staging_dir(root, lane_id=norm_sub)[0]))
    return resolved


def _walk_sublane_writes(sub_id: str, sub_dir: Path) -> Dict[str, Path]:
    writes: Dict[str, Path] = {}
    if not sub_dir.is_dir():
        return writes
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
    return writes


def _collect_sublane_changes(
    root: Path, sub_id: str, sub_dir: Path
) -> Tuple[Dict[str, Path], List[str]]:
    _assert_no_reparse_in_chain(root, sub_dir, f"sub-lane {sub_id}")
    writes = _walk_sublane_writes(sub_id, sub_dir)
    del_manifest = sub_dir / ".deleted_files.json"
    deletes: List[str] = []
    if del_manifest.is_file():
        if is_reparse_entry(del_manifest):
            raise OSError(f"Reparse point vietato su .deleted_files.json di {sub_id}")
        deletes = [
            norm
            for p in parse_deleted_files_manifest(del_manifest)
            if (norm := strip_rel_dot_prefix(str(p)))
        ]
    return writes, deletes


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
                conflicts.append(
                    {"path": rel_p, "lanes": [owner_map[key][0], src_id], "kind": owner_map[key][1]}
                )
            else:
                owner_map[key], merged_files[rel_p] = (src_id, "write"), (src_id, fp)
        for del_p in deletes:
            key = del_p.casefold()
            if key in owner_map:
                conflicts.append(
                    {"path": del_p, "lanes": [owner_map[key][0], src_id], "kind": "delete"}
                )
            else:
                owner_map[key], merged_deletes[key] = (src_id, "delete"), del_p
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
        (dst_dir / ".deleted_files.json").write_text(
            json.dumps(merged_deletes, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return src_hashes


def _snapshot_parent_staging(parent_stg: Path, snap_dir: Path) -> bool:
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


def _verify_and_write_single_parent_file(
    root: Path,
    tmp_merge: Path,
    dst_fp: Path,
    rel_p: str,
    src_fp: Path,
    expected_sha: str,
) -> None:
    tmp_fp = tmp_merge / rel_p
    if (
        not tmp_fp.is_file()
        or hashlib.sha256((tmp_bytes := tmp_fp.read_bytes())).hexdigest() != expected_sha
    ):
        raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH in tmp_merge per {rel_p}")
    _assert_no_reparse_in_chain(root, src_fp, f"sorgente sub-lane {rel_p}")
    if not src_fp.is_file() or hashlib.sha256(src_fp.read_bytes()).hexdigest() != expected_sha:
        raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH su sorgente sub-lane {rel_p}")
    dst_fp.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(dst_fp, tmp_bytes)
    if hashlib.sha256(dst_fp.read_bytes()).hexdigest() != expected_sha:
        raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH su parent staging {rel_p}")


def _materialize_parent_verified(
    root: Path,
    parent_stg: Path,
    norm_parent: str,
    tmp_merge: Path,
    merged_files: Dict[str, Tuple[str, Path]],
    merged_deletes: List[str],
    src_hashes: Dict[str, str],
) -> None:
    _assert_no_reparse_in_chain(root, parent_stg, "parent staging")
    parent_stg.mkdir(parents=True, exist_ok=True)
    for rel_p, (owner_id, src_fp) in merged_files.items():
        expected_sha, dst_fp = src_hashes[rel_p], parent_stg / rel_p
        _assert_no_reparse_in_chain(parent_stg, dst_fp, f"destinazione parent staging {rel_p}")
        if owner_id == norm_parent and dst_fp.is_file():
            if hashlib.sha256(dst_fp.read_bytes()).hexdigest() != expected_sha:
                raise TwoPhaseCommitError(
                    f"TOCTOU_SHA256_MISMATCH su file parent preservato: {rel_p}"
                )
            continue
        _verify_and_write_single_parent_file(root, tmp_merge, dst_fp, rel_p, src_fp, expected_sha)
    if merged_deletes:
        del_dst = parent_stg / ".deleted_files.json"
        _assert_no_reparse_in_chain(parent_stg, del_dst, "manifest cancellazioni parent staging")
        _atomic_write_bytes(
            del_dst, json.dumps(merged_deletes, indent=2, ensure_ascii=False).encode("utf-8")
        )


def _resolve_merge_base_seq(
    root: Path, norm_parent: str, sub_names: List[str], base_seq: int
) -> int:
    if isinstance(base_seq, bool):
        raise ValueError(f"base_seq non valido: {base_seq!r}")
    if base_seq is not None and int(base_seq) >= 0:
        return int(base_seq)
    try:
        active = list_active_lanes(root, redact_owner=True)
    except (OSError, ValueError):
        return -1
    seqs = [
        int(rec["base_repo_seq"])
        for lid in [norm_parent, *sub_names]
        if isinstance((rec := active.get(lid)), dict)
        and isinstance(rec.get("base_repo_seq"), int)
        and not isinstance(rec.get("base_repo_seq"), bool)
        and int(rec["base_repo_seq"]) >= 0
    ]
    return min(seqs) if seqs else -1


def _best_effort_release_sid(root: Path, sid: str) -> None:
    try:
        close_active_tensor_session_post_commit(root, lane_id=sid)
    except (OSError, ValueError, TwoPhaseCommitError):
        pass
    try:
        release_lane(root, sid, None, force=True)
    except (OSError, ValueError):
        pass


def _cleanup_sublanes_entries(
    root: Path, sublanes: List[Tuple[str, Path]], cleanup_sublanes: bool, release_sublanes: bool
) -> None:
    for _sub_id, sub_dir in sublanes:
        if cleanup_sublanes and sub_dir.exists():
            safe_rmtree(sub_dir)
    if release_sublanes:
        for sid, _ in sublanes:
            _best_effort_release_sid(root, sid)


def _run_structural_merge_check(tmp_merge: Path, norm_parent: str) -> Dict[str, Any]:
    json_files = [p for p in sorted(tmp_merge.rglob("*.json")) if "__pycache__" not in p.parts]
    ok_j, errs = validate_staging_json_files(tmp_merge, json_files)
    return {
        "passed": bool(ok_j),
        "status": "STRUCTURAL_OK_REGATE_DELEGATED" if ok_j else "STRUCTURAL_JSON_FAILED",
        "parent_lane": norm_parent,
        "errors": errs,
    }


def _cleanup_after_promote(
    root: Path,
    norm_parent: str,
    sublanes: List[Tuple[str, Path]],
    cleanup_sublanes: bool,
    release_sublanes: bool,
) -> None:
    _cleanup_sublanes_entries(root, sublanes, cleanup_sublanes, release_sublanes)
    _best_effort_release_sid(root, norm_parent)


def _resolve_merge_sources_and_parent(
    root: Path, norm_parent: str, sublanes: List[Tuple[str, Path]]
) -> Tuple[Path, List[Tuple[str, Path]]]:
    _assert_no_reparse_in_chain(
        root, root / ".staging" / LANE_CONTAINER_DIRNAME / norm_parent, "parent staging"
    )
    parent_stg, _ = resolve_staging_dir(root, lane_id=norm_parent)
    has_parent_changes = parent_stg.is_dir() and any(
        _collect_sublane_changes(root, norm_parent, parent_stg)
    )
    merge_sources = (
        ([(norm_parent, parent_stg)] + list(sublanes)) if has_parent_changes else list(sublanes)
    )
    return parent_stg, merge_sources


__all__ = [
    "_assert_no_reparse_in_chain",
    "_assert_no_reparse_in_rel_chain",
    "_assert_not_tier_b_forbidden_mutation",
    "_best_effort_release_sid",
    "_call_authorize_override",
    "_cleanup_after_promote",
    "_cleanup_sublanes_entries",
    "_collect_sublane_changes",
    "_collect_tier_b_deletions",
    "_collect_tier_b_payloads",
    "_detect_and_collect_disjoint_merge",
    "_materialize_parent_verified",
    "_materialize_tmp_with_hashes",
    "_resolve_confined_repo_target",
    "_resolve_explicit_sublanes",
    "_resolve_merge_base_seq",
    "_resolve_merge_sources_and_parent",
    "_restore_parent_staging_snapshot",
    "_run_structural_merge_check",
    "_snapshot_parent_staging",
    "_verify_and_write_single_parent_file",
    "_walk_sublane_writes",
    "discover_sublanes",
    "is_sublane_of",
]
