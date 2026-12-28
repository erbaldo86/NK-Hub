# [ROLE]: NK Janitor localappdata GC, expired grants pruning, and SHA-256 quarantine ops.
"""Quarantine SHA-256 move/restore/purge and %LOCALAPPDATA%\\nk_hub garbage collection."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_common.paths import is_nk_proget_online_path

DEFAULT_QUARANTINE_ROOT = Path(r"C:\Antigravity\.nk_quarantine")
_GC_POLICY_PATH = Path(r"C:\Antigravity\index\gc_policy.json")
_HARD_PINNED_LEDGER_HASHES = frozenset({"f7af67aadef8"})
_PROTECTED_ARCHIVE_MARKERS = ("_archivio_progetti",)
_D4_SAFE_ENV_NAMES = frozenset((".env.example", ".env.template", ".env.sample"))
_FORBIDDEN_RESTORE_MARKERS = (
    "appdata/local/nk_hub",
    "appdata/local/nk_holdout",
    "oracle_holdout",
    "/.agents/",
    "oracle_lock",
    "governance_lock",
    "quality_baseline",
)
_FORBIDDEN_RESTORE_NAMES = frozenset(("decisions.md", "id_rsa", "id_ed25519", "credentials.json"))
_FORBIDDEN_RESTORE_PARTS = frozenset((".ssh", ".aws", ".gnupg", ".agents", "nk_secret"))


def _has_ntfs_ads(path_str: str) -> bool:
    s = str(path_str or "").strip()
    rest = s[2:] if len(s) >= 2 and s[1] == ":" else s
    return ":" in rest


def _is_protected_archive_path(path: Path) -> bool:
    norm = path.as_posix().lower()
    return any(m in norm for m in _PROTECTED_ARCHIVE_MARKERS)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _is_locked_oserror(exc: OSError) -> bool:
    return getattr(exc, "winerror", None) in (32, 33) or isinstance(exc, PermissionError)


def _move_with_retry(src: Path, dst: Path, *, move_fn: Any = shutil.move) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        try:
            move_fn(str(src), str(dst))
            return "OK"
        except OSError as exc:
            if not _is_locked_oserror(exc):
                return f"SKIPPED_OSERROR:{exc.__class__.__name__}"
            if attempt == 2:
                return "SKIPPED_LOCKED"
            time.sleep(0.02)
    return "SKIPPED_LOCKED"


def _has_ancestor_reparse(path: Path) -> bool:
    cur = path
    while True:
        if is_reparse_entry(cur):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def _latest_file_mtime_in_dir(root_d: str, files: Sequence[str], latest: float) -> float:
    for fn in files:
        try:
            mt = float(os.lstat(os.path.join(root_d, fn)).st_mtime)
            if mt > latest:
                latest = mt
        except OSError:
            return float("inf")
    return latest


def _subtree_latest_mtime(dir_path: Path) -> float:
    latest = float(dir_path.stat(follow_symlinks=False).st_mtime)
    for root_d, _dirs, files in os.walk(dir_path, followlinks=False):
        latest = _latest_file_mtime_in_dir(root_d, files, latest)
        if math.isinf(latest):
            return latest
    return latest


def _has_running_queue_file(q_dir: Path) -> bool:
    aq = q_dir / "active_queue.json"
    if not aq.is_file() or is_reparse_entry(aq):
        return False
    try:
        doc = json.loads(aq.read_text(encoding="utf-8-sig"))
        return str((doc or {}).get("status") or "").strip().upper() == "RUNNING"
    except (OSError, ValueError, TypeError):
        return True


def _is_expired_grant_file(jf: Path, exp_cutoff: float) -> bool:
    if is_reparse_entry(jf):
        return False
    doc = json.loads(jf.read_text(encoding="utf-8-sig"))
    exp = doc.get("expires_at") if isinstance(doc, dict) else None
    return (
        isinstance(exp, (int, float))
        and not isinstance(exp, bool)
        and math.isfinite(float(exp))
        and float(exp) < exp_cutoff
    )


def _prune_single_grant_bucket(
    sub: Path,
    prot_hashes: Set[str],
    exp_cutoff: float,
    cutoff_orphan: float,
    dry_run: bool,
    out: Dict[str, Any],
) -> None:
    if sub.name not in prot_hashes and _subtree_latest_mtime(sub) <= cutoff_orphan:
        if not dry_run:
            shutil.rmtree(sub)
        out["orphan_state_dirs_removed"].append(f"grants/{sub.name}")
        return
    for jf in sorted(sub.glob("*.json")):
        if _is_expired_grant_file(jf, exp_cutoff):
            if not dry_run:
                jf.unlink()
            out["expired_grants_removed"].append(f"grants/{sub.name}/{jf.name}")


def _prune_expired_grants(
    grants_dir: Path,
    prot_hashes: Set[str],
    now_ts: float,
    cutoff_orphan: float,
    dry_run: bool,
    out: Dict[str, Any],
) -> None:
    if not grants_dir.is_dir() or is_reparse_entry(grants_dir):
        return
    exp_cutoff = now_ts - 86400.0
    for sub in sorted(grants_dir.iterdir()):
        if not sub.is_dir() or is_reparse_entry(sub) or sub.suffix.lower() == ".key":
            continue
        try:
            _prune_single_grant_bucket(sub, prot_hashes, exp_cutoff, cutoff_orphan, dry_run, out)
        except (OSError, ValueError, TypeError):
            out["skipped_locked"].append(str(sub))


def _load_gc_policy_protected_dirs(policy_path: Optional[Path] = None) -> Set[str]:
    cand = _GC_POLICY_PATH if policy_path is None else policy_path
    if not cand.is_file() or is_reparse_entry(cand):
        return set()
    try:
        data = json.loads(cand.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return set()
    if not isinstance(data, dict):
        return set()
    return {
        str(item).strip()
        for key in ("protected_dirs", "protected_repo_hashes")
        for item in (data.get(key) or ())
        if isinstance(item, str) and item.strip()
    }


def _prune_state_bucket(
    sub_root: Path,
    sub_name: str,
    prot_hashes: Set[str],
    cutoff_orphan: float,
    dry_run: bool,
    out: Dict[str, Any],
) -> None:
    eff_prot = set(prot_hashes) | (_HARD_PINNED_LEDGER_HASHES if sub_name == "ledgers" else set())
    for entry in sorted(sub_root.iterdir()):
        if not entry.is_dir() or is_reparse_entry(entry) or entry.name in eff_prot:
            continue
        try:
            if sub_name == "queues" and _has_running_queue_file(entry):
                continue
            if _subtree_latest_mtime(entry) > cutoff_orphan:
                continue
            if not dry_run:
                shutil.rmtree(entry)
            out["orphan_state_dirs_removed"].append(f"{sub_name}/{entry.name}")
        except OSError:
            out["skipped_locked"].append(str(entry))


def _prune_orphan_state_dirs(
    base: Path,
    prot_hashes: Set[str],
    cutoff_orphan: float,
    dry_run: bool,
    out: Dict[str, Any],
) -> None:
    for sub_name in ("ledgers", "commit_train", "queues"):
        sub_root = base / sub_name
        if not sub_root.is_dir() or is_reparse_entry(sub_root):
            continue
        _prune_state_bucket(sub_root, sub_name, prot_hashes, cutoff_orphan, dry_run, out)


def _prune_stale_m1_test_dirs(
    base: Path,
    cutoff_m1: float,
    dry_run: bool,
    out: Dict[str, Any],
) -> None:
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or is_reparse_entry(entry) or not entry.name.startswith("m1_test_"):
            continue
        try:
            if float(entry.stat(follow_symlinks=False).st_mtime) > cutoff_m1:
                continue
            if not dry_run:
                shutil.rmtree(entry)
            out["m1_test_removed"].append(entry.name)
        except OSError:
            out["skipped_locked"].append(str(entry))


def _is_protected_cache_item(item: Path, prot_names: Set[str]) -> bool:
    if is_reparse_entry(item) or item.suffix.lower() == ".key":
        return True
    if not item.is_dir():
        return False
    low = item.name.lower()
    return low == "_keys" or low.endswith("_keys") or item.name in prot_names


def _prune_single_cache_subdir(
    sub_dir: Path,
    sub_name: str,
    cutoff_cache: float,
    dry_run: bool,
    out: Dict[str, Any],
    *,
    protected_names: Optional[Set[str]] = None,
) -> None:
    prot_names = protected_names or set()
    for item in sorted(sub_dir.iterdir()):
        if _is_protected_cache_item(item, prot_names):
            continue
        try:
            if float(item.stat(follow_symlinks=False).st_mtime) > cutoff_cache:
                continue
            if not dry_run:
                shutil.rmtree(item) if item.is_dir() else item.unlink()
            out["cache_files_removed"].append(f"{sub_name}/{item.name}")
        except OSError:
            out["skipped_locked"].append(str(item))


def _prune_stale_cache_subdirs(
    base: Path,
    cutoff_cache: float,
    dry_run: bool,
    out: Dict[str, Any],
    *,
    protected_names: Optional[Set[str]] = None,
) -> None:
    for sub_name in ("evidence_cache",):
        sub_dir = base / sub_name
        if not sub_dir.is_dir() or is_reparse_entry(sub_dir):
            continue
        _prune_single_cache_subdir(
            sub_dir, sub_name, cutoff_cache, dry_run, out, protected_names=protected_names
        )


def gc_localappdata_nk_hub(
    *,
    local_appdata_root: Optional[Path] = None,
    max_age_hours: float = 24.0,
    dry_run: bool = True,
    protected_repo_hashes: Optional[Set[str]] = None,
    orphan_state_max_age_days: float = 7.0,
) -> Dict[str, Any]:
    """Pulisce m1_test_*, cache, grant scaduti >24h e dir orfane >7g in nk_hub."""
    default_base = resolve_local_appdata_dir() / "nk_hub"
    base = Path(local_appdata_root) if local_appdata_root else default_base
    out: Dict[str, Any] = {
        "root": str(base),
        "dry_run": dry_run,
        "m1_test_removed": [],
        "cache_files_removed": [],
        "expired_grants_removed": [],
        "orphan_state_dirs_removed": [],
        "skipped_locked": [],
    }
    if not base.is_dir() or is_reparse_entry(base):
        return out
    now_ts = time.time()
    age_sec = max(1.0, float(max_age_hours)) * 3600.0
    cutoff_age = now_ts - age_sec
    cutoff_orphan = now_ts - max(1.0, float(orphan_state_max_age_days)) * 86400.0
    policy_prot = _load_gc_policy_protected_dirs()
    prot = set(protected_repo_hashes or ()) | policy_prot
    _prune_stale_m1_test_dirs(base, cutoff_age, dry_run, out)
    _prune_stale_cache_subdirs(base, cutoff_age, dry_run, out, protected_names=policy_prot)
    _prune_expired_grants(base / "grants", prot, now_ts, cutoff_orphan, dry_run, out)
    _prune_orphan_state_dirs(base, prot, cutoff_orphan, dry_run, out)
    return out


def _quarantine_single_candidate(
    idx: int,
    item: Dict[str, Any],
    q_dir: Path,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, str]]]:
    src = Path(item["path"])
    if is_reparse_entry(src) or not src.is_file():
        return None, {"path": str(src), "reason": "SKIPPED_MISSING_OR_REPARSE"}
    try:
        sha = _sha256_file(src)
    except OSError as exc:
        reason = (
            "SKIPPED_LOCKED"
            if _is_locked_oserror(exc)
            else f"SKIPPED_OSERROR:{exc.__class__.__name__}"
        )
        return None, {"path": str(src), "reason": reason}
    dst = q_dir / "payload" / f"{idx:04d}_{src.name}"
    status = _move_with_retry(src, dst)
    if status != "OK":
        return None, {"path": str(src), "reason": status}
    record = {
        "src": str(src.resolve()),
        "dst": str(dst.resolve()),
        "sha256": sha,
        "size_bytes": item["size_bytes"],
        "kind": item["kind"],
    }
    return record, None


def _apply_quarantine(
    candidates: List[Dict[str, Any]],
    q_root: Path,
    *,
    retention_days: float = 14.0,
) -> Tuple[str, Optional[Path], List[Dict[str, Any]], List[Dict[str, str]]]:
    qid = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    q_dir = q_root / qid
    moved: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for idx, item in enumerate(candidates):
        rec, skip_rec = _quarantine_single_candidate(idx, item, q_dir)
        if rec is not None:
            moved.append(rec)
        elif skip_rec is not None:
            skipped.append(skip_rec)
    manifest_p: Optional[Path] = None
    if moved:
        manifest_p = q_dir / "restore_manifest.json"
        payload = {
            "id": qid,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "created_ts": time.time(),
            "retention_days": float(retention_days),
            "items": moved,
        }
        ok_m, err_m = atomic_write_json(manifest_p, payload, ensure_parent=True, fsync_data=False)
        if not ok_m:
            raise OSError(err_m or f"Impossibile scrivere restore_manifest.json su {manifest_p}")
    return qid, manifest_p, moved, skipped


def _is_forbidden_restore_target(src: Path) -> bool:
    norm = src.as_posix().lower()
    name = src.name.lower().split(":", 1)[0].rstrip(". ")
    parts = {p.lower().rstrip(". ") for p in src.parts}
    if is_nk_proget_online_path(src) or _is_protected_archive_path(src):
        return True
    if any(m in norm for m in _FORBIDDEN_RESTORE_MARKERS):
        return True
    if name in _FORBIDDEN_RESTORE_NAMES or name.endswith((".key", ".pem")):
        return True
    is_unsafe_env = name == ".env" or (name.startswith(".env.") and name not in _D4_SAFE_ENV_NAMES)
    return bool(parts & _FORBIDDEN_RESTORE_PARTS) or is_unsafe_env


def _validate_quarantine_dir(quarantine_id: str, quarantine_root: Path) -> Tuple[Path, Path]:
    bad_id = (
        not quarantine_id
        or "/" in quarantine_id
        or "\\" in quarantine_id
        or ".." in quarantine_id
        or _has_ntfs_ads(quarantine_id)
    )
    if bad_id:
        raise ValueError(f"Invalid quarantine_id: {quarantine_id!r}")
    q_root = Path(quarantine_root).resolve()
    q_dir = (q_root / quarantine_id).resolve()
    if q_dir.parent != q_root:
        raise ValueError(f"Quarantine path escape rejected: {quarantine_id!r}")
    return q_root, q_dir


def _verify_single_restore_item(
    it: Dict[str, Any],
    payload_root: Path,
) -> Tuple[Optional[Tuple[Path, Path]], Optional[str]]:
    raw_src, raw_dst = str(it.get("src") or ""), str(it.get("dst") or "")
    if _has_ntfs_ads(raw_src) or _has_ntfs_ads(raw_dst):
        return None, "NTFS ADS path rejected"
    dst, src = Path(raw_dst).resolve(), Path(raw_src).resolve()
    if (
        _is_forbidden_restore_target(src)
        or _has_ancestor_reparse(src)
        or _has_ancestor_reparse(dst)
    ):
        return None, f"Forbidden or reparse restore path: {src}"
    if payload_root not in dst.parents or not dst.is_file():
        return None, f"Invalid quarantine item path: {dst}"
    try:
        if _sha256_file(dst) != str(it.get("sha256", "")).lower():
            return None, f"SHA-256 verification failed: {dst}"
    except OSError as exc:
        return None, f"Read error during restore: {exc}"
    return (src, dst), None


def _verify_restore_items(
    items: Sequence[Dict[str, Any]],
    payload_root: Path,
) -> Tuple[List[Tuple[Path, Path]], Optional[str]]:
    verified: List[Tuple[Path, Path]] = []
    for it in items:
        pair, err = _verify_single_restore_item(it, payload_root)
        if err is not None or pair is None:
            return [], err or "Invalid quarantine item"
        verified.append(pair)
    return verified, None


def _move_verified_restore_pairs(
    verified_pairs: Sequence[Tuple[Path, Path]],
) -> Tuple[List[str], Optional[str]]:
    restored: List[str] = []
    for src, dst in verified_pairs:
        src.parent.mkdir(parents=True, exist_ok=True)
        st_mv = _move_with_retry(dst, src)
        if st_mv != "OK":
            return restored, f"Restore move failed ({st_mv}): {src}"
        restored.append(str(src))
    return restored, None


def restore_quarantine(
    quarantine_id: str,
    quarantine_root: Path = DEFAULT_QUARANTINE_ROOT,
) -> Dict[str, Any]:
    """Ripristina bit-a-bit un batch di quarantena validando confinement, reparse e SHA-256."""
    q_root, q_dir = _validate_quarantine_dir(quarantine_id, quarantine_root)
    man_p = q_dir / "restore_manifest.json"
    invalid_manifest = (
        is_reparse_entry(q_root)
        or is_reparse_entry(q_dir)
        or is_reparse_entry(man_p)
        or not man_p.is_file()
    )
    if invalid_manifest:
        return {"status": "ERROR", "passed": False, "error": f"Manifest missing: {man_p}"}
    data = json.loads(man_p.read_text(encoding="utf-8-sig"))
    verified_pairs, verify_err = _verify_restore_items(
        data.get("items") or [], (q_dir / "payload").resolve()
    )
    if verify_err is not None:
        return {"status": "ERROR", "passed": False, "error": verify_err}
    restored, move_err = _move_verified_restore_pairs(verified_pairs)
    if move_err is not None:
        return {"status": "ERROR", "passed": False, "error": move_err}
    shutil.rmtree(q_dir, ignore_errors=True)
    return {
        "status": "RESTORED",
        "passed": True,
        "quarantine_id": quarantine_id,
        "restored_count": len(restored),
        "restored_files": restored,
    }


def _is_night_mode_env(eff_env: Mapping[str, str]) -> bool:
    return (
        str(eff_env.get("NK_NIGHT_MODE") or "").strip().lower() in ("1", "true", "yes")
        or str(eff_env.get("NK_NIGHT_WORKER_ROLE") or "").strip().lower() == "night_worker"
        or str(eff_env.get("NK_NIGHT_MAX_CHILD_SPAWNS") or "").strip() == "0"
    )


def _read_batch_created_ts(entry: Path) -> float:
    created_ts = float(entry.stat().st_mtime)
    man_p = entry / "restore_manifest.json"
    if not man_p.is_file():
        return created_ts
    try:
        doc = json.loads(man_p.read_text(encoding="utf-8-sig"))
        return float(doc.get("created_ts", created_ts))
    except (OSError, ValueError, TypeError):
        return created_ts


def purge_quarantine(
    quarantine_root: Path = DEFAULT_QUARANTINE_ROOT,
    *,
    confirm: bool = False,
    retention_days: float = 14.0,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, Any], int]:
    """Elimina batch in quarantena > retention_days solo con --confirm e mai in NIGHT_MODE."""
    eff_env = os.environ if env is None else env
    if _is_night_mode_env(eff_env):
        return {"status": "DENIED", "passed": False, "reason_code": "NIGHT_PURGE_DENIED"}, 2
    if not confirm:
        return {"status": "DENIED", "passed": False, "reason_code": "PURGE_CONFIRM_REQUIRED"}, 2
    q_root = Path(quarantine_root).resolve()
    if not q_root.is_dir() or is_reparse_entry(q_root):
        return {"status": "PURGED", "passed": True, "purged_ids": [], "retained_ids": []}, 0
    cutoff = time.time() - max(0.0, float(retention_days)) * 86400.0
    purged: List[str] = []
    retained: List[str] = []
    for entry in sorted(q_root.iterdir()):
        if not entry.is_dir() or is_reparse_entry(entry):
            continue
        if _read_batch_created_ts(entry) <= cutoff:
            shutil.rmtree(entry, ignore_errors=True)
            purged.append(entry.name)
        else:
            retained.append(entry.name)
    return {"status": "PURGED", "passed": True, "purged_ids": purged, "retained_ids": retained}, 0


__all__ = [
    "DEFAULT_QUARANTINE_ROOT",
    "_D4_SAFE_ENV_NAMES",
    "_PROTECTED_ARCHIVE_MARKERS",
    "_apply_quarantine",
    "_has_ancestor_reparse",
    "_has_ntfs_ads",
    "_has_running_queue_file",
    "_is_forbidden_restore_target",
    "_is_locked_oserror",
    "_is_protected_archive_path",
    "_move_with_retry",
    "_prune_expired_grants",
    "_prune_orphan_state_dirs",
    "_sha256_file",
    "_subtree_latest_mtime",
    "gc_localappdata_nk_hub",
    "purge_quarantine",
    "restore_quarantine",
]
