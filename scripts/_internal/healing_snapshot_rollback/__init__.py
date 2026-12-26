# -*- coding: utf-8 -*-
"""Modelli Pydantic v2 strict, primitive I/O atomiche e HealingSnapshotManager per lane."""

from __future__ import annotations

import base64
import hashlib
import inspect
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field

from _internal.nk_common.io import (
    atomic_write_bytes,  # noqa: F401
    atomic_write_bytes_strict,
    atomic_write_text,  # noqa: F401
    atomic_write_text_strict,  # noqa: F401
    is_reparse_entry,
)
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.paths import reconfigure_streams, validate_lane_id

_MANIFEST_LOCK = threading.Lock()
_SNAPSHOT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")


class FileSnapshot(BaseModel):
    """Contenuto binario e stato SHA-256 di un singolo file tracciato."""

    model_config = ConfigDict(strict=True, extra="forbid")

    relative_path: str
    absolute_path: str
    sha256_hash: str
    content: str = ""
    content_b64: str = ""
    exists_before: bool = True


class SnapshotBundle(BaseModel):
    """Pacchetto contenente gli snapshot di tutti i file target tracciati."""

    model_config = ConfigDict(strict=True, extra="forbid")

    snapshot_id: str
    created_at_epoch: float = Field(default_factory=time.time)
    temp_backup_dir: str
    files: Dict[str, FileSnapshot] = Field(default_factory=dict)


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    """Scrive byte grezzi su disco in modo atomico delegando a nk_common.io."""
    atomic_write_bytes_strict(target_path, payload)


def _atomic_write_text(target_path: Path, payload: str) -> None:
    """Scrive una stringa UTF-8 su disco in modo atomico delegando a nk_common.io."""
    atomic_write_text_strict(target_path, payload)


def _validate_snapshot_id(snapshot_id: str) -> str:
    """Valida snapshot_id contro regex strict [a-zA-Z0-9_-]{1,80}."""
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID_RE.fullmatch(snapshot_id):
        raise ValueError(f"Invalid snapshot ID format: {snapshot_id!r}")
    return snapshot_id


def _verify_restored_file(
    target_path: Path,
    file_snap: FileSnapshot,
    raw_bytes: bytes,
) -> bool:
    """Verifica l'integrita SHA-256 post-scrittura del file ripristinato da snapshot."""
    if not file_snap.exists_before:
        return not target_path.exists()
    if not (target_path.exists() and target_path.is_file()):
        return False
    disk_bytes = target_path.read_bytes()
    if file_snap.sha256_hash:
        return hashlib.sha256(disk_bytes).hexdigest() == file_snap.sha256_hash
    return disk_bytes == raw_bytes


def _resolve_safe_repo_root(repo_root: Optional[Path]) -> Tuple[bool, Optional[Path]]:
    if repo_root is None:
        return True, None
    root_p = Path(repo_root)
    if root_p.is_symlink() or is_reparse_entry(root_p):
        return False, None
    try:
        return True, root_p.resolve()
    except OSError:
        return False, None


def _ancestor_chain_safe(target_path: Path, res_root: Optional[Path]) -> bool:
    cur = target_path
    while True:
        if cur.is_symlink() or is_reparse_entry(cur):
            return False
        if res_root is not None and cur.resolve() == res_root:
            return True
        if cur.parent == cur:
            return True
        cur = cur.parent


def _target_within_root_no_reparse(target_path: Path, res_root: Optional[Path]) -> bool:
    try:
        if not _ancestor_chain_safe(target_path, res_root):
            return False
        if res_root is None:
            return True
        res_target = target_path.resolve()
        return res_target != res_root and res_target.is_relative_to(res_root)
    except OSError:
        return False


def _is_safe_restore_target(target_path: Path, repo_root: Optional[Path]) -> bool:
    """Verifica assenza symlink/reparse su tutta la catena antenati e confinamento entro repo_root
    (EX-11).
    """
    ok_root, res_root = _resolve_safe_repo_root(repo_root)
    return bool(ok_root and _target_within_root_no_reparse(target_path, res_root))


def _restore_single_entry(
    target_path: Path,
    file_snap: FileSnapshot,
    temp_backup_dir: str,
    write_bin: Any,
    *,
    repo_root: Optional[Path] = None,
) -> bool:
    """Ripristina e verifica un singolo file di snapshot controllando reparse e confinamento."""
    try:
        if not _is_safe_restore_target(target_path, repo_root):
            return False
        if file_snap.exists_before:
            prefix = hashlib.sha256(str(target_path).encode("utf-8")).hexdigest()[:8]
            backup_src = Path(temp_backup_dir) / f"{prefix}_{file_snap.relative_path}"
            if file_snap.content_b64:
                raw_bytes = base64.b64decode(file_snap.content_b64.encode("ascii"))
            elif backup_src.exists() and backup_src.is_file() and not is_reparse_entry(backup_src):
                raw_bytes = backup_src.read_bytes()
            else:
                raw_bytes = file_snap.content.encode("utf-8")
            write_bin(target_path, raw_bytes)
            return _verify_restored_file(target_path, file_snap, raw_bytes)
        if target_path.exists():
            target_path.unlink(missing_ok=True)
        return _verify_restored_file(target_path, file_snap, b"")
    except (OSError, ValueError, RuntimeError):
        return False


def _manifest_file_mutex(lock_name: str) -> FailClosedNamedMutex:
    return FailClosedNamedMutex(lock_name, wait_ms=5000)


def _resolve_snapshot_root_base(base_temp_dir: Optional[Path], repo_root: Optional[Path]) -> Path:
    if base_temp_dir is not None:
        return Path(base_temp_dir)
    base = Path(tempfile.gettempdir()) / "nk_heal_snapshots"
    return (base / repo_path_hash12(Path(repo_root).resolve())) if repo_root is not None else base


def _resolve_lane_dir_and_mutex(
    base_temp_dir: Optional[Path],
    lane_id: Optional[str],
    repo_root: Optional[Path],
) -> tuple[Optional[str], Path, str]:
    clean_lane = (
        validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    )
    root_base = _resolve_snapshot_root_base(base_temp_dir, repo_root)
    eff_dir = (root_base / "lanes" / clean_lane) if clean_lane else root_base
    return clean_lane, eff_dir, f"Local\\NK_HealSnapshots_{repo_path_hash12(eff_dir.resolve())}"


def _resolve_snapshot_candidate(item: Path | str, repo_root: Optional[Path]) -> Path:
    raw_p = Path(item)
    cand_p = (repo_root / raw_p) if (repo_root is not None and not raw_p.is_absolute()) else raw_p
    if not _is_safe_restore_target(cand_p, repo_root):
        raise ValueError(f"Snapshot target non sicuro o fuori repo_root: {item!r}")
    return cand_p.resolve()


class HealingSnapshotManager:
    """Gestisce snapshot binari puri, mutex cross-processo, scoping per lane e rollback."""

    _MANIFEST_LOCK = _MANIFEST_LOCK

    def __init__(
        self,
        base_temp_dir: Optional[Path] = None,
        *,
        lane_id: Optional[str] = None,
        repo_root: Optional[Path] = None,
    ):
        reconfigure_streams()
        self.repo_root = Path(repo_root).resolve() if repo_root else None
        self.lane_id, self.base_temp_dir, self._proc_mutex_name = _resolve_lane_dir_and_mutex(
            base_temp_dir,
            lane_id,
            repo_root,
        )
        self.base_temp_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.base_temp_dir / "snapshot_manifest.json"
        self.active_snapshots: Dict[str, SnapshotBundle] = {}
        self._load_manifest()

    def _resolve_confined_snapshot_dir(self, snapshot_id: str) -> Path:
        clean_id = _validate_snapshot_id(snapshot_id)
        base_resolved = self.base_temp_dir.resolve()
        cand = (base_resolved / clean_id).resolve()
        if (
            cand == base_resolved
            or cand.parent != base_resolved
            or not cand.is_relative_to(base_resolved)
        ):
            raise ValueError(f"Snapshot path escapes base_temp_dir: {cand}")
        return cand

    def _assert_dir_confined(self, target_dir: Path) -> Optional[Path]:
        if is_reparse_entry(target_dir):
            return None
        try:
            base_resolved = self.base_temp_dir.resolve()
            resolved = target_dir.resolve()
        except OSError:
            return None
        if resolved == base_resolved or not resolved.is_relative_to(base_resolved):
            return None
        return resolved

    def _read_disk_manifest_unlocked(self) -> Dict[str, Dict[str, Any]]:
        if not self.manifest_path.exists():
            return {}
        try:
            raw = json.loads(self.manifest_path.read_bytes().decode("utf-8", errors="replace"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError, ValueError):
            return {}

    def _load_manifest(self) -> None:
        with _MANIFEST_LOCK, _manifest_file_mutex(self._proc_mutex_name):
            if not self.manifest_path.exists():
                return
            raw_bytes = self.manifest_path.read_bytes()
            try:
                raw = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                if not isinstance(raw, dict):
                    raise ValueError("Snapshot manifest root must be a JSON object.")
                for sid, b_data in raw.items():
                    self.active_snapshots[sid] = SnapshotBundle.model_validate(b_data)
            except (json.JSONDecodeError, ValueError, TypeError) as exc:
                corrupt_name = (
                    f"{self.manifest_path.stem}.corrupt."
                    f"{int(time.time() * 1000)}{self.manifest_path.suffix}"
                )
                corrupt_path = self.manifest_path.with_name(corrupt_name)
                try:
                    os.replace(str(self.manifest_path), str(corrupt_path))
                except OSError:
                    pass
                raise ValueError(
                    f"Corrupt snapshot manifest quarantined to {corrupt_path}: {exc}"
                ) from exc

    def _persist_single_snapshot_entry(
        self, snapshot_id: str, bundle: Optional[SnapshotBundle]
    ) -> None:
        with _MANIFEST_LOCK, _manifest_file_mutex(self._proc_mutex_name):
            self.base_temp_dir.mkdir(parents=True, exist_ok=True)
            disk_map = self._read_disk_manifest_unlocked()
            if bundle is not None:
                disk_map[snapshot_id] = bundle.model_dump()
            else:
                disk_map.pop(snapshot_id, None)
            _atomic_write_text(self.manifest_path, json.dumps(disk_map, indent=2))

    def create_snapshot(self, target_files: Sequence[Path | str]) -> str:
        snapshot_id = f"snap_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        snap_temp_dir = self._resolve_confined_snapshot_dir(snapshot_id)
        snap_temp_dir.mkdir(parents=True, exist_ok=True)
        bundle = SnapshotBundle(
            snapshot_id=snapshot_id, temp_backup_dir=str(snap_temp_dir), files={}
        )

        for item in target_files:
            p = _resolve_snapshot_candidate(item, self.repo_root)
            if p.exists() and p.is_file():
                raw_bytes = p.read_bytes()
                file_snap = FileSnapshot(
                    relative_path=p.name,
                    absolute_path=str(p),
                    sha256_hash=hashlib.sha256(raw_bytes).hexdigest(),
                    content=raw_bytes.decode("utf-8", errors="replace"),
                    content_b64=base64.b64encode(raw_bytes).decode("ascii"),
                    exists_before=True,
                )
                prefix = hashlib.sha256(str(p).encode("utf-8")).hexdigest()[:8]
                _atomic_write_bytes(snap_temp_dir / f"{prefix}_{p.name}", raw_bytes)
            else:
                file_snap = FileSnapshot(
                    relative_path=p.name,
                    absolute_path=str(p),
                    sha256_hash="",
                    content="",
                    content_b64="",
                    exists_before=False,
                )
            bundle.files[str(p)] = file_snap

        _atomic_write_text(
            snap_temp_dir / "snapshot_manifest.json", bundle.model_dump_json(indent=2)
        )
        with _MANIFEST_LOCK:
            self.active_snapshots[snapshot_id] = bundle
        self._persist_single_snapshot_entry(snapshot_id, bundle)
        return snapshot_id

    def _resolve_snapshot_bundle(self, snapshot_id: str, snap_dir: Path) -> SnapshotBundle:
        with _MANIFEST_LOCK:
            if snapshot_id in self.active_snapshots:
                return self.active_snapshots[snapshot_id]
        self._load_manifest()
        with _MANIFEST_LOCK:
            if snapshot_id in self.active_snapshots:
                return self.active_snapshots[snapshot_id]
            local_manifest = snap_dir / "snapshot_manifest.json"
            if not local_manifest.exists():
                raise KeyError(f"Unknown snapshot ID: {snapshot_id}")
            bundle = SnapshotBundle.model_validate_json(
                local_manifest.read_bytes().decode("utf-8", errors="replace")
            )
            self.active_snapshots[snapshot_id] = bundle
            return bundle

    def rollback(self, snapshot_id: str) -> Dict[str, bool]:
        snap_dir = self._resolve_confined_snapshot_dir(snapshot_id)
        bundle = self._resolve_snapshot_bundle(snapshot_id, snap_dir)
        confined_backup = self._assert_dir_confined(Path(bundle.temp_backup_dir))
        backup_dir_str = str(confined_backup if confined_backup is not None else snap_dir)
        return {
            fps: _restore_single_entry(
                Path(fps), fs, backup_dir_str, _atomic_write_bytes, repo_root=self.repo_root
            )
            for fps, fs in bundle.files.items()
        }

    def _cleanup_single_snapshot(self, snapshot_id: str) -> None:
        snap_dir = self._resolve_confined_snapshot_dir(snapshot_id)
        with _MANIFEST_LOCK:
            bundle = self.active_snapshots.pop(snapshot_id, None)
        self._persist_single_snapshot_entry(snapshot_id, None)
        if bundle is not None:
            confined = self._assert_dir_confined(Path(bundle.temp_backup_dir))
            if confined is not None and confined.exists():
                shutil.rmtree(confined, ignore_errors=True)
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)

    def _cleanup_orphan_snap_dirs(self) -> None:
        if not self.base_temp_dir.is_dir():
            return
        for entry in list(self.base_temp_dir.iterdir()):
            if entry.is_dir() and entry.name.startswith("snap_") and not is_reparse_entry(entry):
                confined = self._assert_dir_confined(entry)
                if confined is not None and confined.exists():
                    shutil.rmtree(confined, ignore_errors=True)

    def _cleanup_all_snapshots(self) -> None:
        with _MANIFEST_LOCK, _manifest_file_mutex(self._proc_mutex_name):
            bundles = list(self.active_snapshots.values())
            self.active_snapshots.clear()
            if self.manifest_path.exists():
                try:
                    self.manifest_path.unlink()
                except OSError as exc:
                    _ = str(exc)
        for bundle in bundles:
            confined = self._assert_dir_confined(Path(bundle.temp_backup_dir))
            if confined is not None and confined.exists():
                shutil.rmtree(confined, ignore_errors=True)
        self._cleanup_orphan_snap_dirs()

    def cleanup(self, snapshot_id: Optional[str] = None) -> None:
        if snapshot_id is not None:
            self._cleanup_single_snapshot(snapshot_id)
            return
        self._cleanup_all_snapshots()

    def cleanup_snapshot(self, snapshot_id: str) -> None:
        self.cleanup(snapshot_id=snapshot_id)

    rollback_to_snapshot = rollback


def _handle_rollback_cli(mgr: Any, snap_id: str) -> int:
    try:
        status = mgr.rollback(snap_id)
    except (KeyError, ValueError) as exc:
        print(f"🔴 [SNAPSHOT-ROLLBACK-FAILED] {exc}")
        return 1
    if not status or not all(status.values()):
        print(f"🔴 [SNAPSHOT-ROLLBACK-FAILED] ID: {snap_id} Status: {status}")
        return 1
    print(f"🔄 [SNAPSHOT-ROLLED-BACK] ID: {snap_id} Status: {status}")
    return 0


def _build_mgr_cli_kwargs(params: Any, args: Any) -> Dict[str, Any]:
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    return {
        k: v
        for k in ("lane_id", "repo_root")
        if (v := getattr(args, k, None)) is not None and (has_kw or k in params)
    }


def _instantiate_snapshot_mgr_from_args(mgr_cls: Any, args: Any) -> Any:
    try:
        if kwargs := _build_mgr_cli_kwargs(inspect.signature(mgr_cls).parameters, args):
            return mgr_cls(**kwargs)
    except (TypeError, ValueError):
        pass
    return mgr_cls()


def _cleanup_from_args(mgr: Any, args: Any) -> int:
    mgr.cleanup(snapshot_id=getattr(args, "snapshot_id", None))
    print("🧹 [SNAPSHOT-CLEANUP] Completed.")
    return 0


def _run_cli_args(args: Any) -> int:
    reconfigure_streams()
    mgr = _instantiate_snapshot_mgr_from_args(HealingSnapshotManager, args)
    if args.create:
        sid = mgr.create_snapshot([Path(f) for f in args.create])
        print(f"🟢 [SNAPSHOT-CREATED] ID: {sid} (Tracked files: {len(args.create)})")
        return 0
    if args.rollback:
        return _handle_rollback_cli(mgr, args.rollback)
    if args.cleanup:
        return _cleanup_from_args(mgr, args)
    return 0


def _norm_cov_rec(rec: Any) -> Tuple[bool, Sequence[str]]:
    if isinstance(rec, dict):
        return bool(rec.get("passed", False)), list(rec.get("executed_statements") or ())
    return bool(getattr(rec, "passed", False)), list(getattr(rec, "executed_statements", ()) or ())


def run_ochiai_heal_step(
    repo_root: Path,
    failing_tests: Sequence[str],
    coverage_records: Sequence[Any],
    *,
    error_signature: str,
    attempt_counts: Optional[Dict[str, int]] = None,
    max_retries: int = 3,
    snapshot_mgr: Optional[HealingSnapshotManager] = None,
    snapshot_id: Optional[str] = None,
) -> Dict[str, Any]:
    """AR-Heal deterministico: top-3 sospetti Ochiai SBFL, circuit breaker <= 3 retry e rollback
    SHA-256.
    """
    from _internal.sbfl_pytest_bridge import compute_ochiai

    _ = Path(repo_root)
    err_sig = hashlib.sha256((error_signature or "unknown").encode("utf-8")).hexdigest()[:16]
    counts = attempt_counts if attempt_counts is not None else {}
    attempt = int(counts.get(err_sig, 0)) + 1
    counts[err_sig] = attempt

    norm_recs = [_norm_cov_rec(r) for r in coverage_records]
    total_failed = sum(1 for ok, _ in norm_recs if not ok) or len(failing_tests)
    total_passed = sum(1 for ok, _ in norm_recs if ok)
    stats: Dict[str, List[int]] = {}
    for ok, stmts in norm_recs:
        for stmt in set(stmts):
            pair = stats.setdefault(str(stmt), [0, 0])
            pair[1 if ok else 0] += 1
    ranked = sorted(
        (
            {
                "location": loc,
                "ochiai": compute_ochiai(ef, ep, total_failed, total_passed),
                "n_ef": ef,
                "n_ep": ep,
            }
            for loc, (ef, ep) in stats.items()
        ),
        key=lambda x: (-float(x["ochiai"]), str(x["location"])),
    )
    top3 = ranked[:3]

    halted = attempt > max(1, int(max_retries))
    rolled_back = False
    if halted and snapshot_mgr is not None and snapshot_id:
        rb = snapshot_mgr.rollback(snapshot_id)
        rolled_back = bool(rb) and all(rb.values())

    susp_lines = [f"{s['location']} ({s['ochiai']:.3f})" for s in top3] or ["(none)"]
    status_lbl = "CIRCUIT_OPEN" if halted else "DIAGNOSED"
    capsule_raw = (
        f"[AR-HEAL sig={err_sig} attempt={attempt}/{max_retries} status={status_lbl}]\n"
        f"fail={', '.join(list(failing_tests)[:5]) or 'none'}\n"
        f"ochiai_top3={'; '.join(susp_lines)}\n"
        f"err={str(error_signature)[:400]}"
    )
    capsule = capsule_raw[:1790]
    return {
        "status": status_lbl,
        "halted": halted,
        "rolled_back": rolled_back,
        "attempt": attempt,
        "max_retries": int(max_retries),
        "error_sig": err_sig,
        "top3_suspects": top3,
        "failing_tests": list(failing_tests),
        "capsule": capsule,
    }
