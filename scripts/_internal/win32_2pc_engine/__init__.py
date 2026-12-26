# -*- coding: utf-8 -*-
"""
Pacchetto win32_2pc_engine: WriteAheadLogManager, TwoPhaseCommitEngine e retrocompatibilita import.
"""

from __future__ import annotations

import importlib
import os
import pkgutil
import random
import sys
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional, Union

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common.io import is_reparse_entry, win32_atomic_replace_file  # noqa: F401
from _internal.nk_common.nvme_storage_guards import repo_wal_bucket_hash  # noqa: F401

if TYPE_CHECKING:
    from .constants import IPCPointerReturn, TwoPhaseCommitPrepare, TwoPhaseCommitVerdict
else:
    IPCPointerReturn: Any = Any
    TwoPhaseCommitPrepare: Any = Any
    TwoPhaseCommitVerdict: Any = Any

from . import constants as _consts
from .constants import (  # noqa: F401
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
from .wal_manager import (  # noqa: F401
    _WAL_SCAN_SKIP_DIRS,
    _WAL_VALID_STATES,
    WriteAheadLogManager,
    _prune_empty_temp_wal_bucket,
    _scan_dir_wal_buckets,
    _unlink_temp_best_effort,
    wal_bucket_hash,
)


class TwoPhaseCommitEngine:
    """Motore di commit atomico a due fasi per Windows e Google Drive FS."""

    MAX_RETRIES = 8
    BASE_DELAY_MS = 25.0
    MAX_DELAY_MS = 1500.0

    def __init__(self, wal_manager: Optional[WriteAheadLogManager] = None) -> None:
        self.wal = wal_manager or WriteAheadLogManager()

    @staticmethod
    def _backoff_sleep(attempt: int) -> None:
        cap_ms = min(
            TwoPhaseCommitEngine.MAX_DELAY_MS, TwoPhaseCommitEngine.BASE_DELAY_MS * (2**attempt)
        )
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

    def prepare(
        self, target_path: Union[str, Path], content: Union[bytes, str], timeout_ms: int = 5000
    ) -> TwoPhaseCommitPrepare:
        """Fase 1 (Prepare): scrive il file temporaneo di staging e registra il WAL con cleanup su
        errore.
        """
        _consts._ensure_ipc_contracts_loaded()
        target = Path(target_path).resolve()
        _win_long_path(target.parent).mkdir(parents=True, exist_ok=True)
        raw_bytes = content.encode("utf-8") if isinstance(content, str) else content
        sha256_hash, crc32_hash = compute_sha256(raw_bytes), compute_crc32(raw_bytes)
        tx_id = f"tx_{uuid.uuid4().hex[:12]}_{int(time.time() * 1000)}"
        staging_file = target.parent / f".staging_{target.name}.{tx_id}.tmp"
        try:
            with open(_win_long_path(staging_file), "wb") as f:
                f.write(raw_bytes)
                f.flush()
                os.fsync(f.fileno())
            self.wal.write_wal(
                tx_id=tx_id,
                target_path=target,
                staging_path=staging_file,
                payload_sha256=sha256_hash,
                payload_crc32=crc32_hash,
                state="PREPARED",
            )
        except Exception:
            _unlink_temp_best_effort(staging_file)
            raise
        return _consts.TwoPhaseCommitPrepare(
            transaction_id=tx_id,
            target_path=str(target),
            staging_path=str(staging_file),
            expected_sha256=sha256_hash,
            crc32=crc32_hash,
            timeout_ms=timeout_ms,
            timestamp_utc=time.time(),
        )

    def _maybe_cleanup_abandoned(self, mtx: Win32NamedMutex, target: Path) -> None:
        if mtx.abandoned:
            self._cleanup_abandoned_temp_files(target)

    def _verify_staging_for_commit(
        self, prepare_req: TwoPhaseCommitPrepare, staging: Path
    ) -> Optional[str]:
        if not _win_long_path(staging).exists():
            return f"Staging file {staging} does not exist"
        staging_data = _win_long_path(staging).read_bytes()
        if compute_sha256(staging_data) != prepare_req.expected_sha256:
            return "Staging file SHA-256 mismatch during commit phase"
        if compute_crc32(staging_data) != prepare_req.crc32:
            return "Staging file CRC32 mismatch during commit phase"
        return None

    @staticmethod
    def _restore_preimage_on_commit_error(
        target: Path,
        had_previous: bool,
        previous_bytes: Optional[bytes],
        *,
        overwrite_existing: bool,
    ) -> None:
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
        target, staging = (
            Path(prepare_req.target_path).resolve(),
            Path(prepare_req.staging_path).resolve(),
        )
        with Win32NamedMutex(target, timeout_ms=prepare_req.timeout_ms) as mtx:
            self._maybe_cleanup_abandoned(mtx, target)
            if (err_msg := self._verify_staging_for_commit(prepare_req, staging)) is not None:
                return self.abort(prepare_req, reason=err_msg)
            target_lp = _win_long_path(target)
            had_previous = target_lp.exists() and target_lp.is_file()
            previous_bytes: Optional[bytes] = target_lp.read_bytes() if had_previous else None
            self.wal.update_wal_state(target, prepare_req.transaction_id, state="COMMITTED")
            if not self._execute_atomic_commit(staging, target):
                self._restore_preimage_on_commit_error(
                    target, had_previous, previous_bytes, overwrite_existing=False
                )
                return self.abort(
                    prepare_req, reason="Atomic move and Shadow Swap fallback exhausted all retries"
                )
            if compute_sha256(target_lp.read_bytes()) != prepare_req.expected_sha256:
                self._restore_preimage_on_commit_error(
                    target, had_previous, previous_bytes, overwrite_existing=True
                )
                return self.abort(
                    prepare_req, reason="Committed file SHA-256 verification failed on disk"
                )
            self.wal.purge_wal(target, prepare_req.transaction_id)
            if _win_long_path(staging).exists():
                try:
                    _win_long_path(staging).unlink()
                except OSError:
                    pass
            return _consts.TwoPhaseCommitVerdict(
                transaction_id=prepare_req.transaction_id,
                verdict="COMMIT",
                reason=None,
                committed_path=str(target),
                execution_time_ms=(time.perf_counter() - start_time) * 1000.0,
            )

    def abort(
        self, prepare_req: TwoPhaseCommitPrepare, reason: Optional[str] = None
    ) -> TwoPhaseCommitVerdict:
        """Fase 2 (Abort): elimina il file di staging e pulisce il record WAL."""
        _consts._ensure_ipc_contracts_loaded()
        staging = Path(prepare_req.staging_path)
        if _win_long_path(staging).exists():
            try:
                _win_long_path(staging).unlink()
            except OSError:
                pass
        self.wal.update_wal_state(
            prepare_req.target_path, prepare_req.transaction_id, state="ABORTED"
        )
        self.wal.purge_wal(prepare_req.target_path, prepare_req.transaction_id)
        return _consts.TwoPhaseCommitVerdict(
            transaction_id=prepare_req.transaction_id,
            verdict="ABORT",
            reason=reason or "Transaction explicitly aborted",
            committed_path=None,
            execution_time_ms=0.0,
        )

    def _execute_atomic_commit(self, src: Path, dst: Path) -> bool:
        try:
            win32_atomic_replace_file(
                src,
                dst,
                max_retries=self.MAX_RETRIES,
                os_mod=os,
                kernel32=_consts._get_active_kernel32(),
                get_last_error_fn=_consts._get_win32_last_error,
            )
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
    def _attempt_shadow_swap_once(
        src_lp: Path, dst_lp: Path, shadow_lp: Path, old_lp: Path
    ) -> bool:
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
            for p_lp, cond in (
                (shadow_lp, shadow_lp.exists()),
                (old_lp, old_lp.exists() and dst_lp.exists()),
            ):
                if cond:
                    try:
                        p_lp.unlink(missing_ok=True)
                    except OSError:
                        pass

    def atomic_write(
        self, target_path: Union[str, Path], content: Union[bytes, str], timeout_ms: int = 5000
    ) -> TwoPhaseCommitVerdict:
        """Esegue prepare e commit sotto un unico Win32NamedMutex rientrante sul file target."""
        target = Path(target_path).resolve()
        with Win32NamedMutex(target, timeout_ms=timeout_ms) as mtx:
            self._maybe_cleanup_abandoned(mtx, target)
            return self.commit(self.prepare(target, content, timeout_ms=timeout_ms))

    def create_ipc_pointer(
        self,
        target_path: Union[str, Path],
        content: Union[bytes, str],
        mime_type: str = "application/octet-stream",
    ) -> IPCPointerReturn:
        """Scrive il payload con 2PC e restituisce un contratto IPCPointerReturn."""
        _consts._ensure_ipc_contracts_loaded()
        verdict = self.atomic_write(target_path, content)
        if verdict.verdict != "COMMIT" or not verdict.committed_path:
            raise TwoPhaseCommitError(f"Failed to commit IPC pointer payload: {verdict.reason}")
        raw = content.encode("utf-8") if isinstance(content, str) else content
        return _consts.IPCPointerReturn(
            status="OK",
            pointer_uri=Path(verdict.committed_path).as_uri(),
            sha256=compute_sha256(raw),
            crc32=compute_crc32(raw),
            byte_size=len(raw),
            mime_type=mime_type,
        )


def win32_atomic_replace(
    src_path: Union[str, Path], dst_path: Union[str, Path], max_retries: int = 8
) -> None:
    """Sostituisce un file in modo atomico delegando a TwoPhaseCommitEngine /
    nk_common.win32_atomic_replace.
    """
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
