# -*- coding: utf-8 -*-
"""Consolidatore multi sub-lane, quarantena staging e validatori payload/cancellazioni Tier A/B/C."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_lane_container_entry, is_reparse_entry  # noqa: F401
from _internal.nk_common.lane_registry import list_active_lanes, release_lane
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import assert_safe_staging_ancestors, is_nk_proget_online_path, resolve_staging_dir, strip_rel_dot_prefix, validate_lane_id
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

from .canary_preswap import validate_staging_json_files
from .commit_train_orchestrator import run_commit_train_promote
from .constants import (
    TwoPhaseCommitError, _assert_no_external_reparse, _atomic_write_bytes, _extract_patch_notes_headers,
    _is_reparse_point, _resolve_repo_root, _validate_win32_canonical_rel_path, _win_long_path,
    compute_sha256, get_repo_batch_mutex_name, is_protected_governance_path,
)
from .governance_auth import authorize_governance_override
from .mutex import Win32NamedMutex
from .tensor_session_guard import close_active_tensor_session_post_commit
from .tier_classifier import classify_staging_tier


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
    """Verifica assenza symlink/junction su root e ogni segmento di clean_rel PRIMA di .resolve()."""
    curr = Path(root)
    if _is_reparse_point(curr):
        raise TwoPhaseCommitError(f"Reparse point o junction rilevata sulla root ({curr})")
    for part in clean_rel.split("/"):
        curr = curr / part
        if _is_reparse_point(curr):
            raise TwoPhaseCommitError(f"Reparse point o junction rilevata nel percorso ({curr})")
    return curr


def _resolve_confined_repo_target(
    raw_rel: Union[str, Path], root: Path, real_root: Path, *, check_rel_chain: bool, op_label: str,
) -> Tuple[str, Path]:
    clean_rel = _validate_win32_canonical_rel_path(raw_rel)
    raw_target = _assert_no_reparse_in_rel_chain(root, clean_rel) if check_rel_chain else (root / clean_rel)
    target = raw_target.resolve()
    _assert_no_external_reparse(target, real_root, stop_at=root)
    real_target = Path(os.path.realpath(str(target)))
    if is_nk_proget_online_path(target) or is_nk_proget_online_path(real_target):
        raise TwoPhaseCommitError(f"[NK_PROGET_ONLINE_READONLY] {op_label} 2PC vietata sul mirror read-only: {raw_rel}")
    if real_target == real_root or real_root not in real_target.parents:
        raise TwoPhaseCommitError(f"Percorso di {op_label.lower()} fuori dalla root del repository: {raw_rel}")
    return clean_rel, target


def _call_authorize_override(
    reason: Optional[str], token: Optional[str], rel_ctx: str, stg_sha: Optional[str], conv_id: Optional[str],
    *, repo_root: Optional[Path] = None,
) -> None:
    kw: Dict[str, Any] = {"staging_manifest_sha256": stg_sha, **({"conv_id": conv_id} if conv_id is not None else {}), **({"repo_root": repo_root} if repo_root is not None else {})}
    authorize_governance_override(reason, token, rel_ctx, **kw)


def _enforce_deletion_governance(
    rel_del: str, clean_rel_del: str, rel_del_norm: str, del_target: Path, allow_override: bool, reason: Optional[str],
    overridden_out: Optional[List[str]], token: Optional[str], stg_sha: Optional[str], repo_root: Path, conv_id: Optional[str],
) -> None:
    del_name_low = Path(rel_del_norm).name.lower()
    is_prot = (
        is_protected_governance_path(rel_del_norm, repo_root=repo_root)
        or rel_del_norm == "nk_tracking/quality_baseline.json"
        or (del_name_low.startswith("checkpoint_") and del_name_low.endswith(".json") and _win_long_path(del_target).exists())
        or (rel_del_norm in ("patch_notes.md", "nk_genome/patch_notes.md") and _win_long_path(del_target).exists())
    )
    if not is_prot:
        return
    if not allow_override:
        raise TwoPhaseCommitError(f"Cancellazione bloccata per file di governance protetto ({rel_del}): richiesto --allow-governance-override ([RULE-ORACLE-LOCK]).")
    _call_authorize_override(reason, token, rel_del, stg_sha, conv_id, repo_root=repo_root)
    if overridden_out is not None:
        overridden_out.append(f"delete:{clean_rel_del}")


def collect_validated_deletions(
    deleted_manifest: Path, root: Path, real_root: Path, allow_governance_override: bool,
    governance_override_reason: Optional[str] = None, overridden_out: Optional[List[str]] = None,
    governance_token: Optional[str] = None, staging_manifest_sha256: Optional[str] = None, conv_id: Optional[str] = None,
    precomputed_deleted_rels: Optional[Sequence[str]] = None,
) -> List[Tuple[str, Path]]:
    """Valida il manifest .deleted_files.json contro denylist, Online read-only e reparse esterni."""
    if precomputed_deleted_rels is not None:
        deleted_rel_paths = list(precomputed_deleted_rels)
    else:
        try:
            deleted_rel_paths = parse_deleted_files_manifest(deleted_manifest)
        except ValueError as exc:
            raise TwoPhaseCommitError(str(exc)) from exc
    out: List[Tuple[str, Path]] = []
    for rel_del in deleted_rel_paths:
        clean_rel_del, del_target = _resolve_confined_repo_target(rel_del, root, real_root, check_rel_chain=True, op_label="Cancellazione")
        _enforce_deletion_governance(rel_del, clean_rel_del, clean_rel_del.lower(), del_target, allow_governance_override, governance_override_reason, overridden_out, governance_token, staging_manifest_sha256, root, conv_id)
        out.append((clean_rel_del, del_target))
    return out


def _enforce_staged_payload_governance(
    rel_path: Path, clean_rel: str, rel_norm: str, prod_file: Path, stg_bytes: bytes, allow_governance_override: bool,
    governance_override_reason: Optional[str], overridden_out: Optional[List[str]], governance_token: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None, repo_root: Optional[Path] = None, conv_id: Optional[str] = None,
) -> None:
    rel_name_low = Path(rel_norm).name.lower()
    if is_protected_governance_path(rel_norm, repo_root=repo_root) or (rel_name_low.startswith("checkpoint_") and rel_name_low.endswith(".json") and _win_long_path(prod_file).exists()):
        if not allow_governance_override:
            raise TwoPhaseCommitError(f"Promozione bloccata per file di governance protetto ({rel_path.as_posix()}): richiesto --allow-governance-override ([RULE-ORACLE-LOCK]).")
        _call_authorize_override(governance_override_reason, governance_token, clean_rel, staging_manifest_sha256, conv_id, repo_root=repo_root)
        if overridden_out is not None:
            overridden_out.append(f"promote:{clean_rel}")
    if rel_norm in ("patch_notes.md", "nk_genome/patch_notes.md") and _win_long_path(prod_file).exists() and _win_long_path(prod_file).is_file():
        prod_headers = _extract_patch_notes_headers(_win_long_path(prod_file).read_bytes().decode("utf-8-sig", errors="replace"))
        stg_headers = set(_extract_patch_notes_headers(stg_bytes.decode("utf-8-sig", errors="replace")))
        if (missing := [h for h in prod_headers if h not in stg_headers]):
            if not allow_governance_override:
                raise TwoPhaseCommitError(f"Promozione bloccata per {rel_path.as_posix()}: header storici ## [...] rimossi ({missing[0]}); richiesto --allow-governance-override.")
            _call_authorize_override(governance_override_reason, governance_token, clean_rel, staging_manifest_sha256, conv_id, repo_root=repo_root)
            if overridden_out is not None:
                overridden_out.append(f"patch_notes_rewrite:{clean_rel}")


def collect_staged_payloads(
    staging_files: List[Path], staging_dir: Path, root: Path, real_root: Path, allow_governance_override: bool,
    governance_override_reason: Optional[str] = None, overridden_out: Optional[List[str]] = None,
    governance_token: Optional[str] = None, staging_manifest_sha256: Optional[str] = None, conv_id: Optional[str] = None,
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None,
) -> List[Tuple[Path, Path, Path, bytes, str]]:
    """Valida e carica in memoria i payload di staging verificando governance lock, Online e PATCH_NOTES."""
    out: List[Tuple[Path, Path, Path, bytes, str]] = []
    for stg_file in staging_files:
        rel_path = stg_file.relative_to(staging_dir)
        rel_posix = rel_path.as_posix()
        clean_rel, prod_file = _resolve_confined_repo_target(rel_path, root, real_root, check_rel_chain=True, op_label="Promozione")
        if precomputed_digests is not None and rel_posix in precomputed_digests:
            stg_bytes, stg_sha = precomputed_digests[rel_posix]
        else:
            stg_bytes = _win_long_path(stg_file).read_bytes()
            stg_sha = compute_sha256(stg_bytes)
        _enforce_staged_payload_governance(rel_path, clean_rel, clean_rel.lower(), prod_file, stg_bytes, allow_governance_override, governance_override_reason, overridden_out, governance_token=governance_token, staging_manifest_sha256=staging_manifest_sha256, repo_root=root, conv_id=conv_id)
        out.append((stg_file, rel_path, prod_file, stg_bytes, stg_sha))
    return out


def _assert_not_tier_b_forbidden_mutation(rel_norm: str, target_path: Path, *, is_delete: bool, stg_bytes: bytes = b"") -> None:
    name_low = Path(rel_norm).name.lower()
    if is_delete and rel_norm == "nk_tracking/quality_baseline.json":
        raise TwoPhaseCommitError("Promozione Broker Tier B vieta cancellazione di quality_baseline.json.")
    if name_low.startswith("checkpoint_") and name_low.endswith(".json") and _win_long_path(target_path).exists():
        raise TwoPhaseCommitError(f"Promozione Broker Tier B vieta sovrascrittura/cancellazione checkpoint ({rel_norm}).")
    if rel_norm in ("patch_notes.md", "nk_genome/patch_notes.md") and _win_long_path(target_path).exists():
        if is_delete:
            raise TwoPhaseCommitError(f"Promozione Broker Tier B vieta cancellazione storico ({rel_norm}).")
        if _win_long_path(target_path).is_file():
            prod_headers = _extract_patch_notes_headers(_win_long_path(target_path).read_bytes().decode("utf-8-sig", errors="replace"))
            stg_headers = set(_extract_patch_notes_headers(stg_bytes.decode("utf-8-sig", errors="replace")))
            if any(h not in stg_headers for h in prod_headers):
                raise TwoPhaseCommitError(f"Promozione Broker Tier B vieta rimozione header storici ## [...] in {rel_norm}.")


def _collect_tier_b_deletions(deleted_rel_paths: Sequence[str], root: Path, real_root: Path) -> List[Tuple[str, Path]]:
    out: List[Tuple[str, Path]] = []
    for rel_del in deleted_rel_paths:
        clean_rel_del, del_target = _resolve_confined_repo_target(rel_del, root, real_root, check_rel_chain=True, op_label="Cancellazione")
        _assert_not_tier_b_forbidden_mutation(clean_rel_del.lower(), del_target, is_delete=True)
        out.append((clean_rel_del, del_target))
    return out


def _collect_tier_b_payloads(
    staging_files: Sequence[Path], staging_dir: Path, root: Path, real_root: Path,
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None,
) -> List[Tuple[Path, Path, Path, bytes, str]]:
    out: List[Tuple[Path, Path, Path, bytes, str]] = []
    for stg_file in staging_files:
        rel_path = stg_file.relative_to(staging_dir)
        rel_posix = rel_path.as_posix()
        clean_rel, prod_file = _resolve_confined_repo_target(rel_path, root, real_root, check_rel_chain=True, op_label="Promozione")
        if precomputed_digests is not None and rel_posix in precomputed_digests:
            stg_bytes, stg_sha = precomputed_digests[rel_posix]
        else:
            stg_bytes = _win_long_path(stg_file).read_bytes()
            stg_sha = compute_sha256(stg_bytes)
        _assert_not_tier_b_forbidden_mutation(clean_rel.lower(), prod_file, is_delete=False, stg_bytes=stg_bytes)
        out.append((stg_file, rel_path, prod_file, stg_bytes, stg_sha))
    return out


def _verify_broker_tier_b_attestation_strict(
    root: Path, staging_dir: Path, staging_files: Sequence[Path], deleted_rel_paths: Sequence[str],
    reason: Optional[str], governance_token: Optional[str], stg_manifest_sha: str, broker_conv_id: Optional[str], *,
    attested_tier_c: bool = False, precomputed_tier_result: Optional[Dict[str, Any]] = None,
) -> None:
    tok_s = str(governance_token or "").strip()
    if not tok_s.lower().startswith("v2-bound:"):
        raise TwoPhaseCommitError("Promozione Broker Tier B richiede token effimero v2-bound: valido.")
    tr = precomputed_tier_result if precomputed_tier_result is not None else classify_staging_tier(root, [p.relative_to(staging_dir).as_posix() for p in staging_files] + list(deleted_rel_paths), staging_dir=staging_dir)
    if tr.get("effective_tier") == "TIER_REDLINE" or tr.get("tier_redline_paths"):
        raise TwoPhaseCommitError(f"TIER_REDLINE_PROMOTION_BLOCKED: percorsi TIER_REDLINE non consentiti: {tr.get('tier_redline_paths')}")
    if (tr.get("effective_tier") == "TIER_C" or tr.get("tier_c_paths")) and not attested_tier_c:
        raise TwoPhaseCommitError(f"TIER_C_PROMOTION_BLOCKED: percorsi TIER_C non consentiti con attestazione Broker: {tr.get('tier_c_paths')}")
    if not tr.get("broker_eligible"):
        raise TwoPhaseCommitError(f"TIER_REDLINE_PROMOTION_BLOCKED: batch non idoneo al Broker (effective_tier={tr.get('effective_tier')}).")
    authorize_governance_override(reason, tok_s, "broker:tier_b", staging_manifest_sha256=stg_manifest_sha, conv_id=broker_conv_id, allow_bound_ephemeral=True, expected_tier=("TIER_C" if attested_tier_c else "TIER_B"), repo_root=root)


def _prepare_batch_payloads_and_deletions(
    root: Path, real_root: Path, staging_dir: Path, staging_files: List[Path], deleted_manifest: Path, *,
    attested_tier_b: bool, attested_tier_c: bool = False, allow_governance_override: bool,
    governance_override_reason: Optional[str], overridden_paths: List[str], governance_token: Optional[str],
    stg_manifest_sha: str, broker_conv_id: Optional[str],
    precomputed_digests: Optional[Dict[str, Tuple[bytes, str]]] = None,
    precomputed_tier_result: Optional[Dict[str, Any]] = None,
    precomputed_deleted_rels: Optional[Sequence[str]] = None,
) -> Tuple[List[Tuple[str, Path]], List[Tuple[Path, Path, Path, bytes, str]]]:
    if attested_tier_b or attested_tier_c:
        if precomputed_deleted_rels is not None:
            raw_del = list(precomputed_deleted_rels)
        else:
            try:
                raw_del = parse_deleted_files_manifest(deleted_manifest)
            except ValueError as exc:
                raise TwoPhaseCommitError(str(exc)) from exc
        _verify_broker_tier_b_attestation_strict(root, staging_dir, staging_files, raw_del, governance_override_reason, governance_token, stg_manifest_sha, broker_conv_id, attested_tier_c=attested_tier_c, precomputed_tier_result=precomputed_tier_result)
        return _collect_tier_b_deletions(raw_del, root, real_root), _collect_tier_b_payloads(staging_files, staging_dir, root, real_root, precomputed_digests=precomputed_digests)
    return (
        collect_validated_deletions(deleted_manifest, root, real_root, bool(allow_governance_override), governance_override_reason=governance_override_reason, overridden_out=overridden_paths, governance_token=governance_token, staging_manifest_sha256=stg_manifest_sha, conv_id=broker_conv_id, precomputed_deleted_rels=precomputed_deleted_rels),
        collect_staged_payloads(staging_files, staging_dir, root, real_root, bool(allow_governance_override), governance_override_reason=governance_override_reason, overridden_out=overridden_paths, governance_token=governance_token, staging_manifest_sha256=stg_manifest_sha, conv_id=broker_conv_id, precomputed_digests=precomputed_digests),
    )


def is_sublane_of(lane_id: str, parent_lane: str) -> bool:
    """True se lane_id appartiene gerarchicamente a parent_lane (prefisso _ o -)."""
    norm_sub, norm_parent = validate_lane_id(lane_id), validate_lane_id(parent_lane)
    return norm_sub != norm_parent and (norm_sub.startswith(f"{norm_parent}_") or norm_sub.startswith(f"{norm_parent}-"))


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


def _resolve_explicit_sublanes(root: Path, norm_parent: str, sublane_ids: Sequence[str]) -> List[Tuple[str, Path]]:
    resolved: List[Tuple[str, Path]] = []
    for raw_sub in sorted(set(sublane_ids)):
        norm_sub = validate_lane_id(raw_sub)
        if not is_sublane_of(norm_sub, norm_parent):
            raise ValueError(f"La lane {norm_sub!r} non e sub-lane di {norm_parent!r}.")
        _assert_no_reparse_in_chain(root, root / ".staging" / LANE_CONTAINER_DIRNAME / norm_sub, f"sub-lane {norm_sub}")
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


def _collect_sublane_changes(root: Path, sub_id: str, sub_dir: Path) -> Tuple[Dict[str, Path], List[str]]:
    _assert_no_reparse_in_chain(root, sub_dir, f"sub-lane {sub_id}")
    writes = _walk_sublane_writes(sub_id, sub_dir)
    del_manifest = sub_dir / ".deleted_files.json"
    deletes: List[str] = []
    if del_manifest.is_file():
        if is_reparse_entry(del_manifest):
            raise OSError(f"Reparse point vietato su .deleted_files.json di {sub_id}")
        deletes = [norm for p in parse_deleted_files_manifest(del_manifest) if (norm := strip_rel_dot_prefix(str(p)))]
    return writes, deletes


def _detect_and_collect_disjoint_merge(root: Path, sources: List[Tuple[str, Path]]) -> Tuple[Dict[str, Tuple[str, Path]], List[str], List[Dict[str, Any]]]:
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
                owner_map[key], merged_files[rel_p] = (src_id, "write"), (src_id, fp)
        for del_p in deletes:
            key = del_p.casefold()
            if key in owner_map:
                conflicts.append({"path": del_p, "lanes": [owner_map[key][0], src_id], "kind": "delete"})
            else:
                owner_map[key], merged_deletes[key] = (src_id, "delete"), del_p
    return merged_files, sorted(merged_deletes.values()), conflicts


def _materialize_tmp_with_hashes(root: Path, dst_dir: Path, merged_files: Dict[str, Tuple[str, Path]], merged_deletes: List[str]) -> Dict[str, str]:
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


def _materialize_parent_verified(
    root: Path, parent_stg: Path, norm_parent: str, tmp_merge: Path, merged_files: Dict[str, Tuple[str, Path]], merged_deletes: List[str], src_hashes: Dict[str, str],
) -> None:
    _assert_no_reparse_in_chain(root, parent_stg, "parent staging")
    parent_stg.mkdir(parents=True, exist_ok=True)
    for rel_p, (owner_id, src_fp) in merged_files.items():
        expected_sha, dst_fp = src_hashes[rel_p], parent_stg / rel_p
        _assert_no_reparse_in_chain(parent_stg, dst_fp, f"destinazione parent staging {rel_p}")
        if owner_id == norm_parent and dst_fp.is_file():
            if hashlib.sha256(dst_fp.read_bytes()).hexdigest() != expected_sha:
                raise TwoPhaseCommitError(f"TOCTOU_SHA256_MISMATCH su file parent preservato: {rel_p}")
            continue
        tmp_fp = tmp_merge / rel_p
        if not tmp_fp.is_file() or hashlib.sha256((tmp_bytes := tmp_fp.read_bytes())).hexdigest() != expected_sha:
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
        _atomic_write_bytes(del_dst, json.dumps(merged_deletes, indent=2, ensure_ascii=False).encode("utf-8"))


def _resolve_merge_base_seq(root: Path, norm_parent: str, sub_names: List[str], base_seq: int) -> int:
    if isinstance(base_seq, bool):
        raise ValueError(f"base_seq non valido: {base_seq!r}")
    if base_seq is not None and int(base_seq) >= 0:
        return int(base_seq)
    try:
        active = list_active_lanes(root, redact_owner=True)
    except (OSError, ValueError):
        return -1
    seqs = [int(rec["base_repo_seq"]) for lid in [norm_parent, *sub_names] if isinstance((rec := active.get(lid)), dict) and isinstance(rec.get("base_repo_seq"), int) and not isinstance(rec.get("base_repo_seq"), bool) and int(rec["base_repo_seq"]) >= 0]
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


def _cleanup_sublanes_entries(root: Path, sublanes: List[Tuple[str, Path]], cleanup_sublanes: bool, release_sublanes: bool) -> None:
    for _sub_id, sub_dir in sublanes:
        if cleanup_sublanes and sub_dir.exists():
            safe_rmtree(sub_dir)
    if release_sublanes:
        for sid, _ in sublanes:
            _best_effort_release_sid(root, sid)


def _promote_parent_tree(
    root: Path, norm_parent: str, *, base_seq: int, milestone: Optional[str], use_commit_train: bool,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]], cached_gate_res: Optional[Dict[str, Any]],
    allow_governance_override: bool, governance_override_reason: Optional[str], governance_token: Optional[str],
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]], git_sync: bool, verify_baseline: bool,
    key_path: Optional[Union[str, Path]], queue_path: Optional[Union[str, Path]],
) -> Tuple[Dict[str, Any], bool]:
    if use_commit_train:
        used_cache = False

        def _adapted_gate(m_dir: Path, v_seq: int) -> Dict[str, Any]:
            nonlocal used_cache
            if not used_cache and cached_gate_res is not None and base_seq >= 0 and int(v_seq) == int(base_seq):
                used_cache = True
                return {**cached_gate_res, "validated_seq": v_seq}
            assert run_combined_gate_fn is not None
            return {**run_combined_gate_fn(m_dir, norm_parent), "validated_seq": v_seq}

        ct_res = run_commit_train_promote(repo_root=root, lane_id=norm_parent, base_seq=base_seq, milestone=milestone, git_sync=git_sync, verify_baseline=verify_baseline, cleanup_staging=True, run_gates_fn=(_adapted_gate if run_combined_gate_fn is not None else None), allow_governance_override=allow_governance_override, governance_override_reason=governance_override_reason, governance_token=governance_token, sandbox_report=sandbox_report, key_path=key_path, queue_path=queue_path)
        return ct_res.model_dump(), bool(ct_res.passed)
    from .promoter import promote_staging_to_production
    promo_res = promote_staging_to_production(repo_root=root, lane_id=norm_parent, milestone=milestone, git_sync=git_sync, verify_baseline=verify_baseline, cleanup_staging=True, allow_governance_override=allow_governance_override, governance_override_reason=governance_override_reason, governance_token=governance_token, sandbox_report=sandbox_report, enforce_nonce_replay=True)
    return promo_res, bool(promo_res.get("passed", True))


def _run_structural_merge_check(tmp_merge: Path, norm_parent: str) -> Dict[str, Any]:
    json_files = [p for p in sorted(tmp_merge.rglob("*.json")) if "__pycache__" not in p.parts]
    ok_j, errs = validate_staging_json_files(tmp_merge, json_files)
    return {"passed": bool(ok_j), "status": "STRUCTURAL_OK_REGATE_DELEGATED" if ok_j else "STRUCTURAL_JSON_FAILED", "parent_lane": norm_parent, "errors": errs}


def _evaluate_pre_promote_gate(root: Path, tmp_merge: Path, norm_parent: str, use_commit_train: bool, run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]], merge_only: bool = False) -> Dict[str, Any]:
    if run_combined_gate_fn is not None:
        return run_combined_gate_fn(tmp_merge, norm_parent)
    if merge_only or use_commit_train:
        return _run_structural_merge_check(tmp_merge, norm_parent)
    from _internal.dast_sandbox_runner.e2e_and_audit import run_staging_shadow_verification
    return run_staging_shadow_verification(root, staging_dir=tmp_merge)


def _cleanup_after_promote(
    root: Path, norm_parent: str, sublanes: List[Tuple[str, Path]], cleanup_sublanes: bool, release_sublanes: bool,
) -> None:
    _cleanup_sublanes_entries(root, sublanes, cleanup_sublanes, release_sublanes)
    _best_effort_release_sid(root, norm_parent)


def _swap_and_promote_parent(
    root: Path, parent_stg: Path, norm_parent: str, tmp_merge: Path, merged_files: Dict[str, Tuple[str, Path]],
    merged_deletes: List[str], src_hashes: Dict[str, str], sublanes: List[Tuple[str, Path]], eff_base_seq: int,
    gate_res: Dict[str, Any], *, merge_only: bool, cleanup_sublanes: bool, release_sublanes: bool,
    milestone: Optional[str], use_commit_train: bool, run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    allow_governance_override: bool, governance_override_reason: Optional[str], governance_token: Optional[str],
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]], git_sync: bool, verify_baseline: bool,
    key_path: Optional[Union[str, Path]], queue_path: Optional[Union[str, Path]],
) -> Tuple[Optional[Dict[str, Any]], bool, Dict[str, Any]]:
    snap_dir = Path(tempfile.mkdtemp(prefix=f"nk_parent_snap_{norm_parent}_")).resolve()
    try:
        parent_existed = _snapshot_parent_staging(parent_stg, snap_dir)
        try:
            _materialize_parent_verified(root, parent_stg, norm_parent, tmp_merge, merged_files, merged_deletes, src_hashes)
            if merge_only:
                _cleanup_sublanes_entries(root, sublanes, cleanup_sublanes, release_sublanes)
                return None, True, {"passed": True, "status": "MERGED_TO_PARENT_STAGING", "parent_lane": norm_parent, "sublanes": [s[0] for s in sublanes], "merged_files": sorted(merged_files.keys()), "merged_deletes": sorted(merged_deletes), "gate_result": gate_res, "promote_result": None}
            promo_res, promo_ok = _promote_parent_tree(root, norm_parent, base_seq=eff_base_seq, milestone=milestone, use_commit_train=use_commit_train, run_combined_gate_fn=run_combined_gate_fn, cached_gate_res=gate_res, allow_governance_override=allow_governance_override, governance_override_reason=governance_override_reason, governance_token=governance_token, sandbox_report=sandbox_report, git_sync=git_sync, verify_baseline=verify_baseline, key_path=key_path, queue_path=queue_path)
        except Exception:
            _restore_parent_staging_snapshot(parent_stg, snap_dir, parent_existed)
            raise
        if not promo_ok:
            _restore_parent_staging_snapshot(parent_stg, snap_dir, parent_existed)
        else:
            _cleanup_after_promote(root, norm_parent, sublanes, cleanup_sublanes, release_sublanes)
        return promo_res, promo_ok, {}
    finally:
        safe_rmtree(snap_dir)


def _resolve_merge_sources_and_parent(root: Path, norm_parent: str, sublanes: List[Tuple[str, Path]]) -> Tuple[Path, List[Tuple[str, Path]]]:
    _assert_no_reparse_in_chain(root, root / ".staging" / LANE_CONTAINER_DIRNAME / norm_parent, "parent staging")
    parent_stg, _ = resolve_staging_dir(root, lane_id=norm_parent)
    has_parent_changes = parent_stg.is_dir() and any(_collect_sublane_changes(root, norm_parent, parent_stg))
    merge_sources = ([(norm_parent, parent_stg)] + list(sublanes)) if has_parent_changes else list(sublanes)
    return parent_stg, merge_sources


def _consolidate_sublanes_unlocked(
    root: Path, norm_parent: str, *, sublane_ids: Optional[Sequence[str]], base_seq: int, milestone: Optional[str],
    use_commit_train: bool, run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]],
    cleanup_sublanes: bool, release_sublanes: bool, allow_governance_override: bool, governance_override_reason: Optional[str],
    governance_token: Optional[str], sandbox_report: Optional[Union[str, Path, Dict[str, Any]]], git_sync: bool,
    verify_baseline: bool, key_path: Optional[Union[str, Path]], queue_path: Optional[Union[str, Path]], merge_only: bool,
) -> Dict[str, Any]:
    sublanes = _resolve_explicit_sublanes(root, norm_parent, sublane_ids) if sublane_ids is not None else discover_sublanes(root, norm_parent)
    if not sublanes:
        return {"passed": False, "status": "NO_SUBLANES_FOUND", "parent_lane": norm_parent, "sublanes": []}
    sub_names = [sid for sid, _ in sublanes]
    parent_stg, merge_sources = _resolve_merge_sources_and_parent(root, norm_parent, sublanes)
    merged_files, merged_deletes, conflicts = _detect_and_collect_disjoint_merge(root, merge_sources)
    if conflicts:
        return {"passed": False, "status": "SUBLANE_WRITE_CONFLICT", "parent_lane": norm_parent, "sublanes": sub_names, "conflicts": conflicts}
    eff_base_seq, tmp_merge = _resolve_merge_base_seq(root, norm_parent, sub_names, base_seq), Path(tempfile.mkdtemp(prefix=f"nk_sublane_merge_{norm_parent}_")).resolve()
    try:
        src_hashes = _materialize_tmp_with_hashes(root, tmp_merge, merged_files, merged_deletes)
        gate_res = _evaluate_pre_promote_gate(root, tmp_merge, norm_parent, use_commit_train, run_combined_gate_fn, merge_only=merge_only)
        if not bool(gate_res.get("passed")):
            return {"passed": False, "status": "COMBINED_GATE_FAILED", "parent_lane": norm_parent, "sublanes": sub_names, "gate_result": gate_res}
        assert_safe_staging_ancestors(root / ".staging", parent_stg, uses_lane=True)
        _assert_no_reparse_in_chain(root, parent_stg, "parent staging")
        promo_res, promo_ok, merge_only_res = _swap_and_promote_parent(
            root, parent_stg, norm_parent, tmp_merge, merged_files, merged_deletes, src_hashes, sublanes, eff_base_seq, gate_res,
            merge_only=merge_only, cleanup_sublanes=cleanup_sublanes, release_sublanes=release_sublanes, milestone=milestone,
            use_commit_train=use_commit_train, run_combined_gate_fn=run_combined_gate_fn, allow_governance_override=allow_governance_override,
            governance_override_reason=governance_override_reason, governance_token=governance_token, sandbox_report=sandbox_report,
            git_sync=git_sync, verify_baseline=verify_baseline, key_path=key_path, queue_path=queue_path,
        )
        if merge_only_res:
            return merge_only_res
    finally:
        safe_rmtree(tmp_merge)
    return {"passed": promo_ok, "status": "CONSOLIDATED_PROMOTED" if promo_ok else str((promo_res or {}).get("status") or "PROMOTE_FAILED"), "parent_lane": norm_parent, "sublanes": sub_names, "merged_files": sorted(merged_files.keys()), "gate_result": gate_res, "promote_result": promo_res}


def consolidate_sublanes_and_promote(
    repo_root: Optional[Union[str, Path]], parent_lane: str, *, sublane_ids: Optional[Sequence[str]] = None,
    base_seq: int = -1, milestone: Optional[str] = None, use_commit_train: bool = True,
    run_combined_gate_fn: Optional[Callable[[Path, str], Dict[str, Any]]] = None,
    cleanup_sublanes: bool = True, release_sublanes: bool = True, allow_governance_override: bool = False,
    governance_override_reason: Optional[str] = None, governance_token: Optional[str] = None,
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]] = None, git_sync: bool = False, verify_baseline: bool = False,
    key_path: Optional[Union[str, Path]] = None, queue_path: Optional[Union[str, Path]] = None, merge_only: bool = False,
) -> Dict[str, Any]:
    """Fonde le sub-lane disgiunte su NVMe sotto mutex atomico preservando parent_stg e verifica SHA-256."""
    root, norm_parent = _resolve_repo_root(repo_root), validate_lane_id(parent_lane)
    with Win32NamedMutex(f"Local\\NK_SublaneMerge_{repo_path_hash12(root)}_{norm_parent}", timeout_ms=15000, is_path=False):
        return _consolidate_sublanes_unlocked(
            root, norm_parent, sublane_ids=sublane_ids, base_seq=base_seq, milestone=milestone, use_commit_train=use_commit_train,
            run_combined_gate_fn=run_combined_gate_fn, cleanup_sublanes=cleanup_sublanes, release_sublanes=release_sublanes,
            allow_governance_override=allow_governance_override, governance_override_reason=governance_override_reason,
            governance_token=governance_token, sandbox_report=sandbox_report, git_sync=git_sync, verify_baseline=verify_baseline,
            key_path=key_path, queue_path=queue_path, merge_only=merge_only,
        )


_LAZY_EXPORT_MAP = {"promote_staging_to_production": ("_internal.win32_2pc_engine.promoter", "promote_staging_to_production")}


def __getattr__(name: str) -> Any:
    if (target := _LAZY_EXPORT_MAP.get(name)) is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(target[0]), target[1])
