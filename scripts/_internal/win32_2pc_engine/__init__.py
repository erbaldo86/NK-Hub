# -*- coding: utf-8 -*-
"""Pacchetto win32_2pc_engine: WriteAheadLogManager, TwoPhaseCommitEngine e retrocompatibilita import."""

from __future__ import annotations

import importlib
import json
import os
import pkgutil
import random
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Union

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common.io import is_reparse_entry, win32_atomic_replace_file
from _internal.nk_common.nvme_storage_guards import repo_wal_bucket_hash

if TYPE_CHECKING:
    from .constants import IPCPointerReturn, TwoPhaseCommitPrepare, TwoPhaseCommitVerdict
else:
    IPCPointerReturn: Any = Any
    TwoPhaseCommitPrepare: Any = Any
    TwoPhaseCommitVerdict: Any = Any

from . import constants as _consts
from .constants import (
    TwoPhaseCommitError,
    _atomic_write_bytes,
    _replace_with_retry,
    _unlink_with_retry,
    _win_long_path,
    compute_crc32,
    compute_sha256,
    get_repo_batch_mutex_name,
)
from .mutex import Win32NamedMutex

_WAL_VALID_STATES = frozenset(("COMMITTED", "COMMITTED_FS", "PREPARED", "ABORTED"))
_WAL_SCAN_SKIP_DIRS = frozenset({".git", ".staging", "__pycache__", ".pytest_cache"})


def wal_bucket_hash(workspace_root: Union[str, Path]) -> str:
    """Alias retrocompatibile delegato a repo_wal_bucket_hash in wal_scope."""
    return repo_wal_bucket_hash(workspace_root)


def _unlink_temp_best_effort(path_obj: Path) -> None:
    try:
        if _win_long_path(path_obj).exists():
            _unlink_with_retry(path_obj)
    except OSError:
        pass


def _prune_empty_temp_wal_bucket(w_dir: Path, temp_wal_root: Path) -> bool:
    """Rimuove un bucket WAL vuoto dentro nk_2pc_wal/ evitando di lasciare cartelle orfane."""
    if w_dir == temp_wal_root or temp_wal_root not in w_dir.parents:
        return False
    try:
        if w_dir.is_dir() and not any(w_dir.iterdir()):
            w_dir.rmdir()
            return True
    except OSError:
        return False
    return False


def _scan_dir_wal_buckets(cur_dir: Path, temp_wal_root: Path, wal_dirs: List[Path], stack: List[Path], seen_dirs: Set[str]) -> None:
    try:
        with os.scandir(cur_dir) as it:
            for entry in it:
                if entry.name in _WAL_SCAN_SKIP_DIRS or not entry.is_dir(follow_symlinks=False):
                    continue
                sub_p = Path(entry.path)
                if is_reparse_entry(sub_p):
                    continue
                sub_key = os.path.realpath(str(sub_p)).lower()
                if sub_key in seen_dirs:
                    continue
                seen_dirs.add(sub_key)
                b_dir = temp_wal_root / repo_wal_bucket_hash(sub_p)
                if b_dir.is_dir() and b_dir not in wal_dirs:
                    wal_dirs.append(b_dir)
                stack.append(sub_p)
    except OSError:
        return


class WriteAheadLogManager:
    """Gestisce i file Write-Ahead Log per l'isolamento e il ripristino 2PC."""

    def __init__(self, wal_dir: Optional[Union[str, Path]] = None, repo_root: Optional[Union[str, Path]] = None) -> None:
        self.custom_wal_dir = Path(wal_dir) if wal_dir else None
        self.repo_root = Path(repo_root).resolve() if repo_root else None

    def _get_wal_dir(self, target_file: Path, *, create: bool = True) -> Path:
        if self.custom_wal_dir is not None:
            wal_dir = self.custom_wal_dir
        elif os.environ.get("NK_WAL_IN_TEMP", "1") != "0":
            wal_dir = Path(tempfile.gettempdir()) / "nk_2pc_wal" / repo_wal_bucket_hash(self.repo_root if self.repo_root is not None else target_file.parent)
        else:
            wal_dir = target_file.parent / ".wal"
        if create or self.custom_wal_dir is not None:
            wal_dir.mkdir(parents=True, exist_ok=True)
        return wal_dir

    def get_wal_path(self, target_path: Union[str, Path], tx_id: str = "default", *, create: bool = True) -> Path:
        target = Path(target_path).resolve()
        return self._get_wal_dir(target, create=create) / f"{target.name}.{tx_id}.wal"

    _get_wal_path = get_wal_path

    @staticmethod
    def _atomic_dump_wal_record(wal_path: Path, record: Dict[str, Any]) -> None:
        temp_wal = wal_path.with_suffix(".tmp")
        try:
            with open(_win_long_path(temp_wal), "w", encoding="utf-8") as f:
                json.dump(record, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            _replace_with_retry(temp_wal, wal_path)
        except Exception:
            _unlink_temp_best_effort(temp_wal)
            raise

    def write_wal(self, tx_id: str, target_path: Union[str, Path], staging_path: Union[str, Path], payload_sha256: str, payload_crc32: int, state: str = "PREPARED") -> Path:
        """Scrive su disco un record WAL atomico con fsync e cleanup temp su errore."""
        wal_path = self.get_wal_path(target_path, tx_id)
        record = {"tx_id": tx_id, "target_path": str(Path(target_path).resolve()), "staging_path": str(Path(staging_path).resolve()), "payload_sha256": payload_sha256, "payload_crc32": payload_crc32, "state": state, "timestamp_utc": time.time()}
        self._atomic_dump_wal_record(wal_path, record)
        return wal_path

    def update_wal_state(self, target_path: Union[str, Path], tx_id: str, state: str) -> None:
        """Aggiorna lo stato di un record WAL esistente."""
        wal_path = self.get_wal_path(target_path, tx_id, create=False)
        if not _win_long_path(wal_path).exists():
            return
        with open(_win_long_path(wal_path), "r", encoding="utf-8-sig") as f:
            record = json.load(f)
        record["state"], record["updated_at"] = state, time.time()
        self._atomic_dump_wal_record(wal_path, record)

    def purge_wal(self, target_path: Union[str, Path], tx_id: str) -> None:
        """Elimina il file WAL completato e pulisce la cartella se vuota."""
        wal_path = self.get_wal_path(target_path, tx_id, create=False)
        try:
            _unlink_with_retry(wal_path)
            if wal_path.parent.exists() and not any(wal_path.parent.iterdir()):
                wal_path.parent.rmdir()
        except OSError:
            pass

    @staticmethod
    def _quarantine_corrupt_wal(wal_file: Path, wal_dir: Path) -> Path:
        quarantine_dir = wal_dir / "quarantine"
        _win_long_path(quarantine_dir).mkdir(parents=True, exist_ok=True)
        q_dest = quarantine_dir / wal_file.name
        if _win_long_path(q_dest).exists():
            q_dest = quarantine_dir / f"{wal_file.stem}_{int(time.time() * 1000)}.wal"
        _replace_with_retry(wal_file, q_dest)
        return q_dest

    def _collect_repo_wal_dirs(self, root: Path, real_root: Path, temp_wal_root: Path) -> List[Path]:
        wal_dirs: List[Path] = [c for c in (root / ".wal", self.custom_wal_dir) if c is not None and c.is_dir()]
        wal_dirs = list(dict.fromkeys(wal_dirs))
        if not temp_wal_root.is_dir():
            return wal_dirs
        root_bucket = temp_wal_root / repo_wal_bucket_hash(real_root)
        if root_bucket.is_dir() and root_bucket not in wal_dirs:
            wal_dirs.append(root_bucket)
        seen_dirs, stack = {os.path.realpath(str(real_root)).lower()}, [real_root]
        while stack:
            _scan_dir_wal_buckets(stack.pop(), temp_wal_root, wal_dirs, stack, seen_dirs)
        return wal_dirs

    @staticmethod
    def _recover_batch_journals(root: Path, pre_rolled_back_norms: Optional[Set[str]], recovered: List[Dict[str, Any]]) -> Set[str]:
        from .journal import BatchJournalV2, MultiBatchJournalV3

        v3_norms: Set[str] = set(pre_rolled_back_norms or ())
        recovered.extend(MultiBatchJournalV3.recover_all_batches(root, prepared_only=True, rolled_back_norms_out=v3_norms))
        journal_rec, rolled_back_norms = BatchJournalV2.recover_crashed_batches(root)
        rolled_back_norms.update(v3_norms)
        recovered.extend(journal_rec)
        return rolled_back_norms

    @staticmethod
    def _unlink_staging_if_present(staging_raw: str, staging: Path, target: Path) -> None:
        if staging_raw and staging != target and _win_long_path(staging).exists():
            _unlink_with_retry(staging)

    @classmethod
    def _apply_wal_state_action(
        cls, wal_file: Path, target: Path, target_norm: str, staging_raw: str, staging: Path,
        state: str, expected_sha: str, age: float, stale_age_sec: float, rolled_back_norms: Set[str],
    ) -> str:
        if target_norm in rolled_back_norms:
            cls._unlink_staging_if_present(staging_raw, staging, target)
            _unlink_with_retry(wal_file)
            return "PURGED_AFTER_BATCH_ROLLBACK"
        if state in ("COMMITTED", "COMMITTED_FS"):
            action_taken = "NONE"
            if staging_raw and staging != target and _win_long_path(staging).exists():
                stg_bytes = _win_long_path(staging).read_bytes()
                if compute_sha256(stg_bytes) == expected_sha:
                    _atomic_write_bytes(target, stg_bytes)
                    action_taken = "REPLAYED_COMMIT"
                _unlink_with_retry(staging)
            _unlink_with_retry(wal_file)
            return action_taken
        if state == "PREPARED":
            if age < stale_age_sec:
                return "SKIPPED_ACTIVE"
            cls._unlink_staging_if_present(staging_raw, staging, target)
            _unlink_with_retry(wal_file)
            return "ABORTED_STALE"
        if state == "ABORTED":
            cls._unlink_staging_if_present(staging_raw, staging, target)
            _unlink_with_retry(wal_file)
            return "PURGED_ABORTED"
        return "NONE"

    def _replay_or_purge_wal_entry(
        self, wal_file: Path, data: Dict[str, Any], real_root: Path, is_temp_scan: bool,
        rolled_back_norms: Set[str], now: float, stale_age_sec: float,
    ) -> Optional[Dict[str, Any]]:
        tx_id, target = str(data.get("tx_id", "")), Path(str(data["target_path"]).strip())
        target_real = Path(os.path.realpath(str(target)))
        if is_temp_scan and target_real != real_root and real_root not in target_real.parents:
            return None
        staging_raw, expected_sha = str(data.get("staging_path", "")).strip(), str(data.get("payload_sha256", ""))
        staging = Path(staging_raw) if staging_raw else Path()
        state, ts_utc = str(data["state"]), float(data.get("timestamp_utc", 0.0))
        age = (now - ts_utc) if ts_utc > 0.0 else (stale_age_sec + 1.0)
        target_norm = str(target_real).lower().replace("/", "\\")
        with Win32NamedMutex(target, timeout_ms=2000):
            action_taken = self._apply_wal_state_action(wal_file, target, target_norm, staging_raw, staging, state, expected_sha, age, stale_age_sec, rolled_back_norms)
        return {"wal_file": str(wal_file), "tx_id": tx_id, "state": state, "action": action_taken}

    def _parse_wal_or_quarantine(
        self, wal_file: Path, w_dir: Path, temp_wal_root: Path, recovered: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        try:
            with open(_win_long_path(wal_file), "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if not isinstance(data, dict) or not str(data.get("target_path", "")).strip() or str(data.get("state", "")).strip() not in _WAL_VALID_STATES:
                raise ValueError("Record WAL non valido o campi obbligatori mancanti.")
            return data
        except Exception as parse_exc:
            if w_dir == temp_wal_root:
                return None
            try:
                recovered.append({"wal_file": str(wal_file), "quarantined_to": str(self._quarantine_corrupt_wal(wal_file, w_dir)), "error": str(parse_exc), "action": "QUARANTINED_CORRUPT"})
            except Exception as q_exc:
                recovered.append({"wal_file": str(wal_file), "error": f"{parse_exc}; quarantine failed: {q_exc}", "action": "ERROR"})
            return None

    def _recover_wal_directory(
        self, w_dir: Path, real_root: Path, temp_wal_root: Path, seen_wals: Set[Path],
        rolled_back_norms: Set[str], now: float, stale_age_sec: float, recovered: List[Dict[str, Any]],
    ) -> None:
        if not w_dir.is_dir() or w_dir.name.lower() == "quarantine" or w_dir == temp_wal_root:
            return
        is_temp_scan = (w_dir == temp_wal_root or temp_wal_root in w_dir.parents) and self.custom_wal_dir != w_dir
        for wal_file in list(w_dir.glob("*.wal")):
            if wal_file in seen_wals:
                continue
            seen_wals.add(wal_file)
            if (data := self._parse_wal_or_quarantine(wal_file, w_dir, temp_wal_root, recovered)) is None:
                continue
            try:
                if (entry_res := self._replay_or_purge_wal_entry(wal_file, data, real_root, is_temp_scan, rolled_back_norms, now, stale_age_sec)) is not None:
                    recovered.append(entry_res)
            except Exception as exc:
                recovered.append({"wal_file": str(wal_file), "error": str(exc), "action": "ERROR"})

    def _recover_and_prune_dir(
        self, w_dir: Path, real_root: Path, temp_wal_root: Path, seen_wals: Set[Path],
        rolled_back_norms: Set[str], now: float, stale_age_sec: float, recovered: List[Dict[str, Any]],
    ) -> None:
        self._recover_wal_directory(w_dir, real_root, temp_wal_root, seen_wals, rolled_back_norms, now, stale_age_sec, recovered)
        if self.custom_wal_dir != w_dir:
            _prune_empty_temp_wal_bucket(w_dir, temp_wal_root)

    def recover(self, root_dir: Union[str, Path], stale_age_sec: float = 10.0, *, pre_rolled_back_norms: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
        """Ripristina BatchJournalV3 PREPARED, BatchJournalV2 e file WAL scoped al repository."""
        root = Path(root_dir).resolve()
        real_root, recovered = Path(os.path.realpath(str(root))), []
        with Win32NamedMutex(get_repo_batch_mutex_name(root), timeout_ms=10000, is_path=False):
            now, rolled_back_norms = time.time(), self._recover_batch_journals(root, pre_rolled_back_norms, recovered)
            temp_wal_root, seen_wals = Path(tempfile.gettempdir()) / "nk_2pc_wal", set()
            for w_dir in self._collect_repo_wal_dirs(root, real_root, temp_wal_root):
                self._recover_and_prune_dir(w_dir, real_root, temp_wal_root, seen_wals, rolled_back_norms, now, stale_age_sec, recovered)
        return recovered


class TwoPhaseCommitEngine:
    """Motore di commit atomico a due fasi per Windows e Google Drive FS."""

    MAX_RETRIES = 8
    BASE_DELAY_MS = 25.0
    MAX_DELAY_MS = 1500.0

    def __init__(self, wal_manager: Optional[WriteAheadLogManager] = None) -> None:
        self.wal = wal_manager or WriteAheadLogManager()

    @staticmethod
    def _backoff_sleep(attempt: int) -> None:
        cap_ms = min(TwoPhaseCommitEngine.MAX_DELAY_MS, TwoPhaseCommitEngine.BASE_DELAY_MS * (2**attempt))
        time.sleep(random.uniform(0.0, cap_ms) / 1000.0)

    @staticmethod
    def _cleanup_abandoned_temp_files(target: Path) -> None:
        parent_lp = _win_long_path(target.parent)
        if not parent_lp.is_dir():
            return
        for pat in (f".shadow_{target.name}_*.tmp", f".old_{target.name}_*.tmp"):
            for leftover in list(parent_lp.glob(pat)):
                try:
                    _unlink_with_retry(leftover)
                except OSError:
                    pass

    def prepare(self, target_path: Union[str, Path], content: Union[bytes, str], timeout_ms: int = 5000) -> TwoPhaseCommitPrepare:
        """Fase 1 (Prepare): scrive il file temporaneo di staging e registra il WAL con cleanup su errore."""
        _consts._ensure_ipc_contracts_loaded()
        target = Path(target_path).resolve()
        _win_long_path(target.parent).mkdir(parents=True, exist_ok=True)
        raw_bytes = content.encode("utf-8") if isinstance(content, str) else content
        sha256_hash, crc32_hash = compute_sha256(raw_bytes), compute_crc32(raw_bytes)
        tx_id = f"tx_{uuid.uuid4().hex[:12]}_{int(time.time()*1000)}"
        staging_file = target.parent / f".staging_{target.name}.{tx_id}.tmp"
        try:
            with open(_win_long_path(staging_file), "wb") as f:
                f.write(raw_bytes)
                f.flush()
                os.fsync(f.fileno())
            self.wal.write_wal(tx_id=tx_id, target_path=target, staging_path=staging_file, payload_sha256=sha256_hash, payload_crc32=crc32_hash, state="PREPARED")
        except Exception:
            _unlink_temp_best_effort(staging_file)
            raise
        return _consts.TwoPhaseCommitPrepare(transaction_id=tx_id, target_path=str(target), staging_path=str(staging_file), expected_sha256=sha256_hash, crc32=crc32_hash, timeout_ms=timeout_ms, timestamp_utc=time.time())

    def _maybe_cleanup_abandoned(self, mtx: Win32NamedMutex, target: Path) -> None:
        if mtx.abandoned:
            self._cleanup_abandoned_temp_files(target)

    def _verify_staging_for_commit(self, prepare_req: TwoPhaseCommitPrepare, staging: Path) -> Optional[str]:
        if not _win_long_path(staging).exists():
            return f"Staging file {staging} does not exist"
        staging_data = _win_long_path(staging).read_bytes()
        if compute_sha256(staging_data) != prepare_req.expected_sha256:
            return "Staging file SHA-256 mismatch during commit phase"
        if compute_crc32(staging_data) != prepare_req.crc32:
            return "Staging file CRC32 mismatch during commit phase"
        return None

    @staticmethod
    def _restore_preimage_on_commit_error(target: Path, had_previous: bool, previous_bytes: Optional[bytes], *, overwrite_existing: bool) -> None:
        if had_previous and previous_bytes is not None:
            if overwrite_existing or not _win_long_path(target).exists():
                try:
                    _atomic_write_bytes(target, previous_bytes)
                except OSError:
                    pass
            return
        if overwrite_existing:
            try:
                _unlink_with_retry(target)
            except OSError:
                pass

    def commit(self, prepare_req: TwoPhaseCommitPrepare) -> TwoPhaseCommitVerdict:
        """Fase 2 (Commit): acquisisce il mutex, salva la pre-immagine e promuove il file."""
        _consts._ensure_ipc_contracts_loaded()
        start_time = time.perf_counter()
        target, staging = Path(prepare_req.target_path).resolve(), Path(prepare_req.staging_path).resolve()
        with Win32NamedMutex(target, timeout_ms=prepare_req.timeout_ms) as mtx:
            self._maybe_cleanup_abandoned(mtx, target)
            if (err_msg := self._verify_staging_for_commit(prepare_req, staging)) is not None:
                return self.abort(prepare_req, reason=err_msg)
            target_lp = _win_long_path(target)
            had_previous = target_lp.exists() and target_lp.is_file()
            previous_bytes: Optional[bytes] = target_lp.read_bytes() if had_previous else None
            self.wal.update_wal_state(target, prepare_req.transaction_id, state="COMMITTED")
            if not self._execute_atomic_commit(staging, target):
                self._restore_preimage_on_commit_error(target, had_previous, previous_bytes, overwrite_existing=False)
                return self.abort(prepare_req, reason="Atomic move and Shadow Swap fallback exhausted all retries")
            if compute_sha256(target_lp.read_bytes()) != prepare_req.expected_sha256:
                self._restore_preimage_on_commit_error(target, had_previous, previous_bytes, overwrite_existing=True)
                return self.abort(prepare_req, reason="Committed file SHA-256 verification failed on disk")
            self.wal.purge_wal(target, prepare_req.transaction_id)
            if _win_long_path(staging).exists():
                try:
                    _win_long_path(staging).unlink()
                except OSError:
                    pass
            return _consts.TwoPhaseCommitVerdict(transaction_id=prepare_req.transaction_id, verdict="COMMIT", reason=None, committed_path=str(target), execution_time_ms=(time.perf_counter() - start_time) * 1000.0)

    def abort(self, prepare_req: TwoPhaseCommitPrepare, reason: Optional[str] = None) -> TwoPhaseCommitVerdict:
        """Fase 2 (Abort): elimina il file di staging e pulisce il record WAL."""
        _consts._ensure_ipc_contracts_loaded()
        staging = Path(prepare_req.staging_path)
        if _win_long_path(staging).exists():
            try:
                _win_long_path(staging).unlink()
            except OSError:
                pass
        self.wal.update_wal_state(prepare_req.target_path, prepare_req.transaction_id, state="ABORTED")
        self.wal.purge_wal(prepare_req.target_path, prepare_req.transaction_id)
        return _consts.TwoPhaseCommitVerdict(transaction_id=prepare_req.transaction_id, verdict="ABORT", reason=reason or "Transaction explicitly aborted", committed_path=None, execution_time_ms=0.0)

    def _execute_atomic_commit(self, src: Path, dst: Path) -> bool:
        try:
            win32_atomic_replace_file(src, dst, max_retries=self.MAX_RETRIES, os_mod=os, kernel32=_consts._get_active_kernel32(), get_last_error_fn=_consts._get_win32_last_error)
            return True
        except OSError:
            return self._shadow_swap_fallback(src, dst)

    @staticmethod
    def _unlink_shadow_backup_best_effort(old_lp: Path) -> None:
        if not old_lp.exists():
            return
        try:
            old_lp.unlink()
        except OSError:
            return

    @staticmethod
    def _attempt_shadow_swap_once(src_lp: Path, dst_lp: Path, shadow_lp: Path, old_lp: Path) -> bool:
        moved_to_old = False
        try:
            raw = src_lp.read_bytes()
            if dst_lp.is_dir():
                raise IsADirectoryError(f"Shadow swap destination is a directory: {dst_lp}")
            with open(shadow_lp, "wb") as sf:
                sf.write(raw)
                sf.flush()
                os.fsync(sf.fileno())
            if dst_lp.exists():
                os.replace(dst_lp, old_lp)
                moved_to_old = True
            os.replace(shadow_lp, dst_lp)
            TwoPhaseCommitEngine._unlink_shadow_backup_best_effort(old_lp)
            return True
        except Exception:
            if moved_to_old and old_lp.exists() and not dst_lp.exists():
                try:
                    os.replace(old_lp, dst_lp)
                except OSError:
                    pass
            return False

    def _shadow_swap_fallback(self, src: Path, dst: Path) -> bool:
        shadow_lp = _win_long_path(dst.parent / f".shadow_{dst.name}_{uuid.uuid4().hex[:8]}.tmp")
        old_lp = _win_long_path(dst.parent / f".old_{dst.name}_{uuid.uuid4().hex[:8]}.tmp")
        src_lp, dst_lp = _win_long_path(src), _win_long_path(dst)
        try:
            for attempt in range(self.MAX_RETRIES):
                if self._attempt_shadow_swap_once(src_lp, dst_lp, shadow_lp, old_lp):
                    return True
                self._backoff_sleep(attempt)
            return False
        finally:
            for p_lp, cond in ((shadow_lp, shadow_lp.exists()), (old_lp, old_lp.exists() and dst_lp.exists())):
                if cond:
                    try:
                        p_lp.unlink(missing_ok=True)
                    except OSError:
                        pass

    def atomic_write(self, target_path: Union[str, Path], content: Union[bytes, str], timeout_ms: int = 5000) -> TwoPhaseCommitVerdict:
        """Esegue prepare e commit sotto un unico Win32NamedMutex rientrante sul file target."""
        target = Path(target_path).resolve()
        with Win32NamedMutex(target, timeout_ms=timeout_ms) as mtx:
            self._maybe_cleanup_abandoned(mtx, target)
            return self.commit(self.prepare(target, content, timeout_ms=timeout_ms))

    def create_ipc_pointer(self, target_path: Union[str, Path], content: Union[bytes, str], mime_type: str = "application/octet-stream") -> IPCPointerReturn:
        """Scrive il payload con 2PC e restituisce un contratto IPCPointerReturn."""
        _consts._ensure_ipc_contracts_loaded()
        verdict = self.atomic_write(target_path, content)
        if verdict.verdict != "COMMIT" or not verdict.committed_path:
            raise TwoPhaseCommitError(f"Failed to commit IPC pointer payload: {verdict.reason}")
        raw = content.encode("utf-8") if isinstance(content, str) else content
        return _consts.IPCPointerReturn(status="OK", pointer_uri=Path(verdict.committed_path).as_uri(), sha256=compute_sha256(raw), crc32=compute_crc32(raw), byte_size=len(raw), mime_type=mime_type)


def win32_atomic_replace(src_path: Union[str, Path], dst_path: Union[str, Path], max_retries: int = 8) -> None:
    """Sostituisce un file in modo atomico delegando a TwoPhaseCommitEngine / nk_common.win32_atomic_replace."""
    src, dst = Path(src_path).resolve(), Path(dst_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    engine = TwoPhaseCommitEngine()
    engine.MAX_RETRIES = max(1, int(max_retries))
    with Win32NamedMutex(dst, timeout_ms=5000):
        ok = engine._execute_atomic_commit(src, dst)
    if not ok:
        raise TwoPhaseCommitError(f"Impossibile sostituire atomicamente {src} verso {dst}")


engine = sys.modules[__name__]
wal = sys.modules[__name__]
sys.modules.setdefault(f"{__name__}.engine", sys.modules[__name__])
sys.modules.setdefault(f"{__name__}.wal", sys.modules[__name__])

_COMPAT_SUBMOD_ALIASES: Dict[str, str] = {
    "io_and_paths": "_internal.win32_2pc_engine.constants",
    "guards_sandbox": "_internal.win32_2pc_engine.guards_ratchet",
}


def __getattr__(name: str) -> Any:
    if (target := _COMPAT_SUBMOD_ALIASES.get(name)) is not None:
        mod = importlib.import_module(target)
        globals()[name] = mod
        sys.modules.setdefault(f"{__name__}.{name}", mod)
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
