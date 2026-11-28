# -*- coding: utf-8 -*-
"""Consolidamento post-commit in L1: frammenti changelog.d, refreeze lock, CAS baseline, store e closure lane."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.commit_train_store import append_commit_train_entry, read_commit_train_head, set_commit_train_seqlock
from _internal.nk_common.lane_registry import release_lane
from _internal.nk_common.staging_manifest import is_reparse_entry

from . import constants as _consts
from . import staging_guards as _guards
from .constants import TwoPhaseCommitError
from .io_and_paths import _atomic_write_bytes, _extract_patch_notes_headers, _is_reparse_point, _unlink_with_retry, _win_long_path
from .lock_refreeze import refreeze_impacted_locks_atomic
from .tensor_session_guard import close_active_tensor_session_post_commit


def _find_patch_notes_target(root: Path) -> Path:
    gen_pn = root / "nk_genome" / "PATCH_NOTES.md"
    return gen_pn if gen_pn.is_file() else (root / "PATCH_NOTES.md")


def _find_patch_notes_insert_index(lines: List[str]) -> int:
    """Trova la prima riga ## dopo eventuale frontmatter YAML --- ... --- e header #."""
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                start_idx = idx + 1
                break
    for idx in range(start_idx, len(lines)):
        if lines[idx].lstrip().startswith("## "):
            return idx
    insert_at = start_idx
    while insert_at < len(lines):
        stripped = lines[insert_at].strip()
        if not stripped or stripped.startswith(("# ", ">", "---")):
            insert_at += 1
            continue
        break
    return insert_at


def _collect_fragment_blocks(fragments: List[Path], existing_headers: set[str]) -> Tuple[List[str], List[str]]:
    new_blocks: List[str] = []
    consumed: List[str] = []
    for frag in fragments:
        consumed.append(frag.name)
        raw_frag = _win_long_path(frag).read_bytes().decode("utf-8-sig", errors="replace").strip()
        if not raw_frag:
            continue
        frag_headers = _extract_patch_notes_headers(raw_frag)
        if frag_headers and all(h in existing_headers for h in frag_headers):
            continue
        new_blocks.append(raw_frag)
        existing_headers.update(frag_headers)
    return new_blocks, consumed


def materialize_changelog_fragments(root: Path, *, milestone: Optional[str] = None) -> List[str]:
    """Unisce atomicamente i frammenti changelog.d/*.md in PATCH_NOTES.md senza perderne lo storico."""
    _ = milestone
    res_root = Path(root).resolve()
    fragments = sorted(
        p for fdir in (res_root / "nk_genome" / "changelog.d", res_root / "changelog.d")
        if fdir.is_dir() for p in fdir.glob("*.md") if p.is_file()
    )
    if not fragments:
        return []
    pn_path = _find_patch_notes_target(res_root)
    existing_txt = _win_long_path(pn_path).read_bytes().decode("utf-8-sig", errors="replace") if pn_path.is_file() else "# Patch Notes\n\n"
    new_blocks, consumed = _collect_fragment_blocks(fragments, set(_extract_patch_notes_headers(existing_txt)))
    if new_blocks:
        lines = existing_txt.splitlines(keepends=True)
        insert_at = _find_patch_notes_insert_index(lines)
        head_part = "".join(lines[:insert_at]).rstrip("\r\n")
        tail_part = "".join(lines[insert_at:]).lstrip("\r\n")
        merged_blocks = "\n\n".join(new_blocks)
        merged = (f"{head_part}\n\n{merged_blocks}\n\n{tail_part}" if head_part else f"{merged_blocks}\n\n{tail_part}").rstrip() + "\n"
        _atomic_write_bytes(pn_path, merged.encode("utf-8"))
    for frag in fragments:
        _unlink_with_retry(frag)
    return consumed


def _sha256_lf_file(fp: Path) -> str:
    return hashlib.sha256(fp.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _hash_tree(base_dir: Path, root: Path, suffixes: Tuple[str, ...]) -> str:
    entries: Dict[str, str] = {}
    if base_dir.is_dir():
        for fp in sorted(base_dir.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in suffixes and "__pycache__" not in fp.parts and ".pytest_cache" not in fp.parts:
                entries[fp.relative_to(root).as_posix()] = _sha256_lf_file(fp)
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()


def _read_last_nonempty_line(fp: Path, chunk_size: int = 4096) -> str:
    """Legge da EOF l'ultima riga non vuota anche se supera 4096 byte."""
    if not fp.is_file():
        return ""
    with open(_win_long_path(fp), "rb") as tf:
        tf.seek(0, os.SEEK_END)
        pos = tf.tell()
        if pos <= 0:
            return ""
        tail = b""
        while pos > 0:
            read_sz = min(chunk_size, pos)
            pos -= read_sz
            tf.seek(pos, os.SEEK_SET)
            tail = tf.read(read_sz) + tail
            stripped = tail.rstrip(b"\r\n \t")
            if not stripped:
                tail = b""
                continue
            nl_idx = stripped.rfind(b"\n")
            if nl_idx >= 0:
                return stripped[nl_idx + 1 :].decode("utf-8", errors="replace").strip()
        stripped = tail.rstrip(b"\r\n \t")
        return stripped.decode("utf-8", errors="replace").strip() if stripped else ""


def compute_live_chain_anchor_sha256(root: Path) -> str:
    """Calcola chain_anchor_sha256 identico a nk_hook_gate per sincronizzazione multi-lane."""
    res_root = Path(root).resolve()
    oracle_p = res_root / "nk_tracking" / "oracle_lock.json"
    if not oracle_p.is_file():
        oracle_p = res_root / "oracle_lock.json"
    oracle_sha = _sha256_lf_file(oracle_p) if oracle_p.is_file() else hashlib.sha256(b"").hexdigest()
    tests_sha = _hash_tree(res_root / "tests", res_root, (".py", ".json"))
    scripts_sha = _hash_tree(res_root / "scripts", res_root, (".py",))
    agents_sha = _hash_tree(res_root / ".agents", res_root, (".py", ".md", ".json"))
    last_tel = _read_last_nonempty_line(res_root / "nk_tracking" / "rsi_telemetry.jsonl")
    return hashlib.sha256(f"{oracle_sha}|{tests_sha}|{scripts_sha}|{agents_sha}|{last_tel}".encode("utf-8")).hexdigest()


def _is_idempotent_baseline_replay(bl_path: Path, batch_id: str) -> bool:
    if not batch_id or is_reparse_entry(bl_path) or not bl_path.is_file():
        return False
    try:
        data = json.loads(_win_long_path(bl_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    history = data.get("history") if isinstance(data, dict) else None
    if not isinstance(history, list) or not history:
        return False
    last = history[-1]
    return isinstance(last, dict) and f"[batch:{batch_id}]" in str(last.get("reason") or "")


def _apply_baseline_update_idempotent(
    res_root: Path, batch_id: str, milestone: Optional[str],
    baseline_metrics_update: Dict[str, Any], expected_baseline_sha256: Optional[str],
) -> None:
    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics

    bl_path = res_root / "nk_tracking" / "quality_baseline.json"
    base_reason = str(milestone or "2PC_PROMOTE").strip() or "2PC_PROMOTE"
    tag_reason = f"{base_reason} [batch:{batch_id}]" if batch_id else base_reason
    upd = update_baseline_metrics(str(bl_path), baseline_metrics_update, reason=tag_reason, expected_baseline_sha256=expected_baseline_sha256)
    if upd.get("verdict") == "PASS":
        return
    is_cas = upd.get("error_code") == "BASELINE_CAS_CONFLICT" or "BASELINE_CAS_CONFLICT" in str(upd.get("message") or "")
    if not (is_cas and _is_idempotent_baseline_replay(bl_path, batch_id)):
        raise TwoPhaseCommitError(f"Aggiornamento CAS quality_baseline fallito: {upd.get('message') or upd}")


def _clear_pending_seqlock_if_needed(
    res_root: Path, head: Dict[str, Any], key_path: Optional[Union[str, Path]]
) -> None:
    sl_seq = head.get("seqlock_seq")
    if bool(head.get("seqlock_writing")) or (isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1):
        set_commit_train_seqlock(res_root, writing=False, key_path=key_path)


def _record_baseline_and_train(
    res_root: Path, *, batch_id: str, lane_id: Optional[str], milestone: Optional[str],
    committed_files: Sequence[str], deleted_files: Sequence[str], staging_manifest_sha256: str,
    baseline_metrics_update: Optional[Dict[str, Any]], expected_baseline_sha256: Optional[str],
    key_path: Optional[Union[str, Path]],
) -> Tuple[int, str, str]:
    head = read_commit_train_head(res_root, key_path=key_path)
    head_bid = str(head.get("last_batch_id") or head.get("batch_id") or "")
    already_committed = bool(batch_id) and head_bid == str(batch_id)
    if baseline_metrics_update is not None and not already_committed:
        _apply_baseline_update_idempotent(res_root, batch_id, milestone, baseline_metrics_update, expected_baseline_sha256)
    anchor_sha = compute_live_chain_anchor_sha256(res_root)
    if already_committed:
        _clear_pending_seqlock_if_needed(res_root, head, key_path)
        return int(head.get("seq", 0)), str(head.get("last_record_hash") or head.get("record_hash") or ""), anchor_sha
    entry, _head = append_commit_train_entry(
        res_root, batch_id=batch_id, lane_id=lane_id or "legacy", milestone=milestone or "2PC_PROMOTE",
        committed_files=list(committed_files), deleted_files=list(deleted_files),
        staging_manifest_sha256=staging_manifest_sha256, chain_anchor_sha256=anchor_sha, key_path=key_path,
    )
    return int(entry["seq"]), str(entry["record_hash"]), anchor_sha


def consolidate_post_commit(
    root: Path, *, batch_id: str, lane_id: Optional[str], milestone: Optional[str],
    committed_files: Sequence[str], deleted_files: Sequence[str], staging_manifest_sha256: str,
    baseline_metrics_update: Optional[Dict[str, Any]] = None, expected_baseline_sha256: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    pre_lock_valid: bool = True, has_valid_gov_token: bool = False, refreeze_locks: bool = True,
) -> Dict[str, Any]:
    """Esegue refreeze lock, CAS baseline e Commit Train PRIMA di changelog, poi chiude la lane."""
    res_root = Path(root).resolve()
    refrozen = refreeze_impacted_locks_atomic(res_root, committed_files, deleted_files, pre_lock_valid=pre_lock_valid, has_valid_gov_token=has_valid_gov_token) if refreeze_locks else []
    committed_seq, record_hash, anchor_sha = _record_baseline_and_train(
        res_root, batch_id=batch_id, lane_id=lane_id, milestone=milestone,
        committed_files=committed_files, deleted_files=deleted_files, staging_manifest_sha256=staging_manifest_sha256,
        baseline_metrics_update=baseline_metrics_update, expected_baseline_sha256=expected_baseline_sha256, key_path=key_path,
    )
    frags = materialize_changelog_fragments(res_root, milestone=milestone)
    close_active_tensor_session_post_commit(res_root, lane_id=lane_id)
    if lane_id is not None:
        release_lane(res_root, lane_id, conv_id=None, force=True)
    return {"committed_seq": committed_seq, "record_hash": record_hash, "materialized_fragments": frags, "chain_anchor_sha256": anchor_sha, "refrozen_locks": refrozen}


def _safe_staged_rel_path(stg_dir: Path, raw_rel: str) -> Optional[Path]:
    rel_p = Path(str(raw_rel))
    if rel_p.is_absolute() or ".." in rel_p.parts:
        return None
    cur = stg_dir
    for part in rel_p.parts:
        cur = cur / part
        if _is_reparse_point(cur):
            return None
    return cur


def _resolve_confined_staging_dir(meta: Dict[str, Any], root: Path) -> Optional[Tuple[Path, Path]]:
    if not meta.get("cleanup_staging") or not meta.get("staging_dir"):
        return None
    stg_dir = Path(str(meta["staging_dir"]))
    if _is_reparse_point(stg_dir) or _is_reparse_point(stg_dir.parent):
        return None
    real_root, real_stg = Path(os.path.realpath(str(root))), Path(os.path.realpath(str(stg_dir)))
    if real_stg == real_root or real_root not in real_stg.parents or not stg_dir.is_dir():
        return None
    rel_parts = real_stg.relative_to(real_root).parts
    return (stg_dir, real_stg) if (rel_parts and rel_parts[0].lower() == ".staging") else None


def _collect_safe_promoted_files(stg_dir: Path, real_stg: Path, raw_rels: Any) -> List[Path]:
    promoted: List[Path] = []
    for raw_rel in raw_rels:
        if (raw_cand := _safe_staged_rel_path(stg_dir, str(raw_rel))) is None:
            continue
        cand = raw_cand.resolve()
        if not _is_reparse_point(cand) and real_stg in Path(os.path.realpath(str(cand))).parents:
            promoted.append(cand)
    return promoted


def _cleanup_roll_forward_staging(meta: Dict[str, Any], root: Path) -> None:
    """Rimuove in sicurezza i file gia promossi da staging_dir solo se confinato sotto root/.staging."""
    resolved = _resolve_confined_staging_dir(meta, root)
    if resolved is None:
        return
    stg_dir, real_stg = resolved
    promoted = _collect_safe_promoted_files(stg_dir, real_stg, meta.get("staging_files_rel", ()))
    del_man = stg_dir / ".deleted_files.json"
    del_arg = del_man if (not _is_reparse_point(del_man) and del_man.exists()) else None
    _consts._get_facade_attr("_cleanup_promoted_staging", _guards._cleanup_promoted_staging)(
        staging_dir=stg_dir, promoted_files=promoted, deleted_manifest=del_arg,
    )


def _roll_forward_committed_batch(manifest: Dict[str, Any], root: Path, ct_key: Optional[Union[str, Path]]) -> None:
    """Completa in modo idempotente il roll-forward di un batch COMMITTED_FS."""
    raw_meta = manifest.get("metadata")
    meta: Dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    raw_lane = manifest.get("lane_id")
    norm_lane = None if raw_lane in (None, "", "legacy") else str(raw_lane)
    if meta.get("post_consolidate") is True:
        consolidate_post_commit(
            root, batch_id=str(manifest.get("batch_id") or ""), lane_id=norm_lane, milestone=manifest.get("milestone"),
            committed_files=list(meta.get("committed_files", ())), deleted_files=list(meta.get("deleted_files", ())),
            staging_manifest_sha256=str(meta.get("staging_manifest_sha256") or ("0" * 64)),
            baseline_metrics_update=meta.get("baseline_metrics_update"), expected_baseline_sha256=meta.get("expected_baseline_sha256"),
            key_path=ct_key, pre_lock_valid=bool(meta.get("pre_lock_valid", True)), has_valid_gov_token=bool(meta.get("has_valid_gov_token", False)),
        )
    else:
        close_active_tensor_session_post_commit(Path(root).resolve(), lane_id=norm_lane)
    _cleanup_roll_forward_staging(meta, root)
