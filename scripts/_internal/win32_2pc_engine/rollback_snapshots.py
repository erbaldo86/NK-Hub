# -*- coding: utf-8 -*-
# [ROLE]: Durable NVMe rollback snapshots with HMAC signing and verification.
"""Snapshot durevoli su NVMe firmati HMAC-SHA256 con verifica pre-immagine e retention."""

from __future__ import annotations

import hmac
import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.governance_seal import (
    resolve_temp_only_env_override,
    write_governance_lock_seal,
)
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
)
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)

from .constants import (
    TwoPhaseCommitError,
    _atomic_write_bytes,
    _win_long_path,
    compute_crc32,
    compute_sha256,
)
from .governance_auth import (
    _read_hmac_key_bytes,
    ensure_governance_hmac_key,
    resolve_governance_hmac_key_path,
)

_BATCH_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_SNAP_DOMAIN_PREFIX = b"nk-rollback-snapshot-v1:"
_MUTEX_WAIT_MS = 5000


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
    base = (
        env_p
        if env_p is not None
        else (resolve_local_appdata_dir() / "nk_hub" / "rollback_snapshots")
    )
    _assert_no_reparse_snap((base.parent, base))
    h12 = repo_path_hash12(res_root)
    snap_root = base.resolve() / h12
    _assert_no_reparse_snap((snap_root.parent, snap_root))
    return snap_root, h12


def _compute_snapshot_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    clean = {k: v for k, v in body.items() if k not in ("snapshot_hmac", "hmac_sha256")}
    return hmac.new(
        key_bytes,
        _SNAP_DOMAIN_PREFIX + canonical_json_bytes(clean, exc_cls=TwoPhaseCommitError),
        "sha256",
    ).hexdigest()


def _resolve_source_preimage(entry: Mapping[str, Any], pre_dir: Path) -> Path:
    cands: List[Path] = [Path(str(entry["preimage_file"]))] if entry.get("preimage_file") else []
    if entry.get("preimage_rel"):
        cands.extend(
            (
                pre_dir / Path(str(entry["preimage_rel"])).name,
                pre_dir.parent / str(entry["preimage_rel"]),
            )
        )
    for cand in cands:
        _assert_no_reparse_snap((cand,))
        if _win_long_path(cand).is_file():
            return cand
    rel_label = entry.get("relative_path") or entry.get("target_path")
    raise TwoPhaseCommitError(f"Pre-immagine sorgente mancante per snapshot: {rel_label}")


def _copy_entry_preimage(entry: Mapping[str, Any], pre_dir: Path, snap_pre: Path) -> Dict[str, Any]:
    copied = dict(entry)
    if not copied.get("existed_before"):
        return copied
    src_pre = _resolve_source_preimage(copied, pre_dir)
    raw = _win_long_path(src_pre).read_bytes()
    if (exp_sha := copied.get("preimage_sha256")) and compute_sha256(raw) != str(exp_sha).lower():
        raise TwoPhaseCommitError(
            f"Corruzione SHA-256 pre-immagine durante snapshot: {src_pre.name}"
        )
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
    root: Union[str, Path],
    batch_id: str,
    manifest: Mapping[str, Any],
    preimages_dir: Union[str, Path],
    *,
    retention: int = 10,
    key_path: Optional[Union[str, Path]] = None,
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
        entries = [
            _copy_entry_preimage(e, pre_dir, snap_pre)
            for e in manifest.get("entries", ())
            if isinstance(e, Mapping)
        ]
        body = {k: v for k, v in manifest.items() if k not in ("snapshot_hmac", "hmac_sha256")}
        if "hmac_sha256" in manifest:
            body["journal_manifest"] = dict(manifest)
        body.update(
            {
                "batch_id": clean_bid,
                "repo_hash12": h12,
                "batch_dir": str(snap_dir),
                "entries": entries,
                "saved_at": time.time(),
            }
        )
        signed = {**body, "snapshot_hmac": _compute_snapshot_hmac(body, key_bytes)}
        ok, err = atomic_write_json(
            snap_dir / "manifest.json",
            signed,
            sort_keys=True,
            ensure_parent=True,
            fsync_data=True,
            reparse_check=is_reparse_entry,
        )
        if not ok:
            raise TwoPhaseCommitError(f"Scrittura manifest snapshot fallita: {err}")
        keep = max(1, int(retention))
        dirs = sorted(
            (d for d in snap_root.iterdir() if d.is_dir() and not is_reparse_entry(d)),
            key=_snapshot_sort_key,
        )
        for victim in dirs[: max(0, len(dirs) - keep)]:
            if victim.name != clean_bid:
                safe_rmtree(_win_long_path(victim))
        return snap_dir


def _load_verified_snapshot_manifest(
    snap_dir: Path,
    clean_bid: str,
    h12: str,
    key_path: Optional[Union[str, Path]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    man_path = snap_dir / "manifest.json"
    _assert_no_reparse_snap((snap_dir, snap_dir / "preimages", man_path))
    if not _win_long_path(man_path).is_file():
        raise TwoPhaseCommitError(f"Manifest snapshot assente per batch_id={clean_bid}")
    try:
        manifest = json.loads(
            _win_long_path(man_path).read_text(encoding="utf-8-sig"),
            object_pairs_hook=no_dup_pairs_hook,
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise TwoPhaseCommitError(f"Manifest snapshot corrotto ({clean_bid}): {exc}") from exc
    if not isinstance(manifest, dict):
        raise TwoPhaseCommitError(f"Manifest snapshot non e un oggetto JSON: {clean_bid}")
    sig_hex = manifest.get("snapshot_hmac")
    if not is_valid_sha256_hex(sig_hex):
        raise TwoPhaseCommitError(f"Firma snapshot_hmac assente o non valida: {clean_bid}")
    key_bytes = _read_hmac_key_bytes(
        resolve_governance_hmac_key_path(key_path, repo_root=repo_root)
    )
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


def _restore_durable_rollback_snapshot_with_cb(
    root: Union[str, Path],
    batch_id: str,
    rollback_from_manifest_fn: Callable[[Dict[str, Any], Path], Any],
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    clean_bid = _validate_batch_id(batch_id)
    snap_root, h12 = _resolve_repo_snapshot_root(root)
    with FailClosedNamedMutex(f"Local\\NK_RollbackSnap_{h12}", wait_ms=_MUTEX_WAIT_MS):
        snap_dir = snap_root / clean_bid
        manifest = _load_verified_snapshot_manifest(
            snap_dir, clean_bid, h12, key_path, repo_root=root
        )
        entries = manifest.get("entries", ())
        if not isinstance(entries, list):
            raise TwoPhaseCommitError(f"Campo entries snapshot non valido: {clean_bid}")
        for entry in entries:
            if isinstance(entry, Mapping):
                _verify_snapshot_preimage_entry(entry, snap_dir)
        rollback_from_manifest_fn(manifest, snap_dir)
        res_root = Path(root).resolve()
        if any(
            Path(str(e.get("target_path") or "")).name.lower() == "governance_lock.json"
            for e in entries
            if isinstance(e, Mapping)
        ):
            if (gov_lp := res_root / "nk_tracking" / "governance_lock.json").is_file():
                seal_res = write_governance_lock_seal(res_root, gov_lp, key_path=key_path)
                if not seal_res.get("passed"):
                    err = seal_res.get("error")
                    raise TwoPhaseCommitError(
                        f"Ripristino sigillo EX-06 fallito durante rollback snapshot: {err}"
                    )
        return {"restored": True, "batch_id": clean_bid, "restored_count": len(entries)}


def list_rollback_snapshots(root: Union[str, Path]) -> List[Dict[str, Any]]:
    """Elenca gli snapshot di rollback disponibili per il repository ordinati dal piu recente."""
    snap_root, _ = _resolve_repo_snapshot_root(root)
    if not snap_root.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for cand in snap_root.iterdir():
        man_path = cand / "manifest.json"
        if (
            not cand.is_dir()
            or is_reparse_entry(cand)
            or is_reparse_entry(man_path)
            or not _win_long_path(man_path).is_file()
        ):
            continue
        try:
            data = json.loads(
                _win_long_path(man_path).read_text(encoding="utf-8-sig"),
                object_pairs_hook=no_dup_pairs_hook,
            )
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            entries = data.get("entries")
            out.append(
                {
                    "batch_id": str(data.get("batch_id") or cand.name),
                    "repo_hash12": str(data.get("repo_hash12") or ""),
                    "entries_count": len(entries) if isinstance(entries, list) else 0,
                    "timestamp_utc": data.get("timestamp_utc"),
                    "saved_at": data.get("saved_at"),
                    "has_hmac": is_valid_sha256_hex(data.get("snapshot_hmac")),
                    "path": str(cand),
                }
            )
    out.sort(
        key=lambda item: float(item.get("saved_at") or item.get("timestamp_utc") or 0.0),
        reverse=True,
    )
    return out


__all__ = [
    "_BATCH_ID_RE",
    "_MUTEX_WAIT_MS",
    "_SNAP_DOMAIN_PREFIX",
    "_assert_no_reparse_snap",
    "_compute_snapshot_hmac",
    "_copy_entry_preimage",
    "_load_verified_snapshot_manifest",
    "_resolve_repo_snapshot_root",
    "_resolve_source_preimage",
    "_restore_durable_rollback_snapshot_with_cb",
    "_snapshot_sort_key",
    "_validate_batch_id",
    "_verify_snapshot_preimage_entry",
    "list_rollback_snapshots",
    "save_durable_rollback_snapshot",
]
