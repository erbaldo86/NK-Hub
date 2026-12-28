# -*- coding: utf-8 -*-
# [ROLE]: Win32/POSIX mutex/PID locking and JSONL runtime for NK Hub Task and Progress ledgers.
"""
Runtime I/O e locking Win32/POSIX per i Dual Ledgers di NK Hub Generation 1.0.0-Generation.
Ospita PIDFileLock, LedgerMutexLock, TaskLedger e ProgressLedger separati dai DTO L0.
"""

from __future__ import annotations

import collections
import ctypes
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    ensure_nvme_local_dir,
    is_cloud_mount_path,
    repo_path_hash,
)
from schemas import (
    EventType,
    ProgressEvent,
    TaskDAGNode,
)

__all__ = [
    "ERROR_ACCESS_DENIED",
    "INVALID_HANDLE_VALUE",
    "LedgerMutexLock",
    "PIDFileLock",
    "PROCESS_QUERY_LIMITED_INFORMATION",
    "ProgressLedger",
    "STILL_ACTIVE",
    "TaskLedger",
    "_kernel32",
]

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
    _kernel32.OpenProcess.restype = ctypes.c_void_p
    _kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    _kernel32.GetExitCodeProcess.restype = ctypes.c_bool
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_bool
    _kernel32.GetLastError.argtypes = []
    _kernel32.GetLastError.restype = ctypes.c_uint32
else:
    _kernel32 = None


def _active_kernel32() -> Any:
    """Restituisce _kernel32 leggendo eventuali override test su schemas."""
    for mod_name in (
        "schemas",
        "scripts.schemas",
        "schemas.dual_ledgers",
        "scripts.schemas.dual_ledgers",
    ):
        mod = sys.modules.get(mod_name)
        if mod is not None and "_kernel32" in vars(mod):
            return getattr(mod, "_kernel32", None)
    return _kernel32


class LedgerMutexLock:
    """Lock puro in memoria su Win32 Named Mutex per operazioni ledger senza file I/O."""

    def __init__(self, target_path: Path, wait_ms: int = 5000) -> None:
        h16 = repo_path_hash(target_path, chars=16)
        self._mutex = FailClosedNamedMutex(f"Local\\NK_LedgerLock_{h16}", wait_ms=wait_ms)

    def __enter__(self) -> "LedgerMutexLock":
        self._mutex.acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._mutex.release()


def _resolve_physical_lock_path(lock_file: Path) -> Path:
    """Redirige lockfile da cloud-mount verso LOCALAPPDATA/nk_hub/ledger_locks."""
    if is_cloud_mount_path(lock_file):
        lock_dir = ensure_nvme_local_dir(lock_file.parent, "ledger_locks")
        return lock_dir / f"{repo_path_hash(lock_file, chars=16)}.lock"
    return lock_file


class PIDFileLock:
    """Gestisce un file di lock cooperativo con nonce atomico e verifica di vitalita del PID."""

    def __init__(
        self,
        lock_file: Path,
        stale_timeout_sec: float = 30.0,
        acquire_timeout_sec: float = -1.0,
    ) -> None:
        self.lock_file = _resolve_physical_lock_path(Path(lock_file))
        self.stale_timeout_sec = stale_timeout_sec
        self.acquire_timeout_sec = acquire_timeout_sec
        self.acquired = False
        self._nonce: str = ""

    @staticmethod
    def _is_pid_alive(pid: int) -> bool:
        """Verifica se il processo associato al PID esiste ed e attivo."""
        if pid <= 0:
            return False
        k32 = _active_kernel32()
        if os.name == "nt" and k32 is not None:
            handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle or handle == INVALID_HANDLE_VALUE:
                err = (
                    ctypes.get_last_error() if hasattr(ctypes, "get_last_error") else 0
                ) or k32.GetLastError()
                return err == ERROR_ACCESS_DENIED
            try:
                exit_code = ctypes.c_ulong()
                if not k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return exit_code.value == STILL_ACTIVE
            finally:
                k32.CloseHandle(handle)
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False

    def _should_keep_live_lock(self, raw_cur: str, obs_key: Tuple[Any, ...]) -> bool:
        """True se nel lock corrente è subentrato un proprietario vivo entro stale_timeout_sec."""
        try:
            c_data = json.loads(raw_cur)
        except (ValueError, json.JSONDecodeError, TypeError):
            return False
        if not isinstance(c_data, dict):
            return False
        c_pid = int(c_data.get("pid", 0))
        c_time = float(c_data.get("timestamp", 0.0))
        c_key: Tuple[Any, ...] = (c_pid, str(c_data.get("nonce", "")), c_time)
        return (
            c_key != obs_key
            and self._is_pid_alive(c_pid)
            and (time.time() - c_time) <= self.stale_timeout_sec
        )

    def _claim_stale_lock(self, current_pid: int, obs_key: Tuple[Any, ...]) -> None:
        """Serializza il recupero di un lock stantio o corrotto tramite sidecar reap atomico."""
        del current_pid
        reap_path = self.lock_file.with_name(f".{self.lock_file.name}.reap")
        open_flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        try:
            reap_fd = os.open(str(reap_path), open_flags, 0o600)
        except FileExistsError:
            try:
                grace = max(2.0, min(float(self.stale_timeout_sec), 5.0))
                if (time.time() - reap_path.stat().st_mtime) > grace:
                    reap_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        except OSError:
            return

        os.close(reap_fd)
        try:
            try:
                raw_cur = self.lock_file.read_text(encoding="utf-8")
            except OSError:
                return
            if not raw_cur.strip() and obs_key[0] != "__corrupt__":
                return
            if raw_cur.strip() and self._should_keep_live_lock(raw_cur, obs_key):
                return
            try:
                self.lock_file.unlink(missing_ok=True)
            except OSError:
                pass
        finally:
            try:
                reap_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _probe_existing_lock_stale_key(self) -> Tuple[Optional[Tuple[Any, ...]], bool]:
        """Ispeziona un file di lock esistente; ritorna (obs_key_se_stantio, retry_immediato)."""
        try:
            content = self.lock_file.read_text(encoding="utf-8")
            if not content.strip():
                raise ValueError("Empty PID lock file")
            lock_data = json.loads(content)
            if not isinstance(lock_data, dict):
                raise ValueError("PID lock payload is not a dict")
            lock_pid = int(lock_data.get("pid", 0))
            lock_nonce = str(lock_data.get("nonce", ""))
            lock_time = float(lock_data.get("timestamp", 0.0))
            if (time.time() - lock_time) > self.stale_timeout_sec or not self._is_pid_alive(
                lock_pid
            ):
                return (lock_pid, lock_nonce, lock_time), False
            return None, False
        except FileNotFoundError:
            return None, True
        except PermissionError:
            return None, False
        except (ValueError, json.JSONDecodeError, TypeError, OSError):
            try:
                st = self.lock_file.stat()
                grace_sec = max(2.0, min(float(self.stale_timeout_sec), 5.0))
                if (time.time() - st.st_mtime) > grace_sec:
                    return ("__corrupt__", st.st_mtime_ns), False
            except OSError:
                pass
            return None, False

    def _write_lock_payload_fd(self, fd: int, payload: bytes) -> None:
        wrote_ok = False
        try:
            view = memoryview(payload)
            written = 0
            while written < len(view):
                n_written = os.write(fd, view[written:])
                if n_written <= 0:
                    raise OSError("Short write creating PID lock file")
                written += n_written
            wrote_ok = True
        finally:
            os.close(fd)
            if not wrote_ok:
                try:
                    self.lock_file.unlink(missing_ok=True)
                except OSError:
                    pass

    def acquire(self, timeout_sec: float = -1.0) -> bool:
        """Acquisisce atomicamente il file di lock e recupera lock stantii o orfani."""
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        eff_timeout = (
            (5.0 if self.stale_timeout_sec < 20.0 else 12.0)
            if timeout_sec < 0
            else float(timeout_sec)
        )
        deadline = time.time() + max(0.0, eff_timeout)
        current_pid = os.getpid()
        first_attempt = True
        open_flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)

        while first_attempt or time.time() < deadline:
            first_attempt = False
            nonce = uuid.uuid4().hex
            payload = json.dumps(
                {"pid": current_pid, "nonce": nonce, "timestamp": time.time()}
            ).encode("utf-8")
            try:
                fd = os.open(str(self.lock_file), open_flags, 0o600)
            except PermissionError as exc:
                if time.time() < deadline and getattr(exc, "winerror", None) in (None, 5, 32, 33):
                    time.sleep(0.01)
                    continue
                raise
            except FileExistsError:
                obs_key, gone = self._probe_existing_lock_stale_key()
                if gone:
                    continue
                if obs_key is not None:
                    self._claim_stale_lock(current_pid, obs_key)
                    continue
                if time.time() < deadline:
                    time.sleep(0.01)
                continue
            self._write_lock_payload_fd(fd, payload)
            self._nonce = nonce
            self.acquired = True
            return True

        return False

    def _try_unlink_if_owned(self) -> bool:
        """Tenta una lettura+unlink atomica del lock; True se completato
        (anche se non più nostro).
        """
        if not self.lock_file.exists():
            return True
        data = json.loads(self.lock_file.read_text(encoding="utf-8"))
        if (
            isinstance(data, dict)
            and int(data.get("pid", -1)) == os.getpid()
            and str(data.get("nonce", "")) == self._nonce
        ):
            self.lock_file.unlink(missing_ok=True)
        return True

    def release(self) -> None:
        """Rilascia ed elimina il file di lock solo se ancora posseduto da (pid, nonce)."""
        if not self.acquired:
            return
        try:
            for attempt in range(8):
                try:
                    if self._try_unlink_if_owned():
                        break
                except PermissionError:
                    time.sleep(0.01 * (attempt + 1))
                except (ValueError, json.JSONDecodeError, TypeError, OSError):
                    break
        finally:
            self._nonce = ""
            self.acquired = False

    def __enter__(self) -> PIDFileLock:
        if not self.acquire(timeout_sec=self.acquire_timeout_sec):
            raise TimeoutError(f"Impossibile acquisire il lock: {self.lock_file}")
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()


class TaskLedger:
    """Gestisce il registro immutabile dei task con catena crittografica SHA-256."""

    def __init__(self, ledger_path: Path | str) -> None:
        self.ledger_path = Path(ledger_path)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self._nodes: Dict[str, TaskDAGNode] = {}
        self._last_hash = "0" * 64
        self._load_and_verify()

    def _load_and_verify(self) -> None:
        """Carica i nodi dal disco e verifica la catena di integrita."""
        self._nodes.clear()
        self._last_hash = "0" * 64
        if not self.ledger_path.exists():
            return
        with open(self.ledger_path, "r", encoding="utf-8") as f:
            for line_idx, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                data = json.loads(line)
                node = TaskDAGNode.model_validate(data)
                if not node.verify_integrity(self._last_hash):
                    raise ValueError(
                        f"TaskLedger integrity violation at line {line_idx}: node_id={node.task_id}"
                    )
                self._nodes[node.task_id] = node
                self._last_hash = node.node_hash

    def add_task(
        self,
        task_id: str,
        action: str,
        target_agent: str,
        parent_ids: Sequence[str] = (),
        payload: Optional[Dict[str, Any]] = None,
        lane_id: Optional[str] = None,
        declared_write_set: Sequence[str] = (),
        target_repo_root: Optional[str] = None,
    ) -> TaskDAGNode:
        """Aggiunge un nuovo task al DAG con reload atomico, verifica e fsync sotto PID lock."""
        lock = PIDFileLock(self.ledger_path.with_suffix(".lock"))
        with lock:
            # Ricarica lo stato da disco dentro il lock per evitare fork prev_hash tra processi.
            self._load_and_verify()
            if task_id in self._nodes:
                raise ValueError(f"Duplicate task_id: {task_id}")
            for pid in parent_ids:
                if pid not in self._nodes:
                    raise ValueError(f"Parent task {pid} does not exist in DAG")
            node = TaskDAGNode.create(
                task_id=task_id,
                action=action,
                target_agent=target_agent,
                parent_ids=parent_ids,
                payload=payload,
                prev_hash=self._last_hash,
                status="PENDING",
                lane_id=lane_id,
                declared_write_set=declared_write_set,
                target_repo_root=target_repo_root,
            )
            with open(self.ledger_path, "a", encoding="utf-8", newline="\n") as f:
                f.write(node.model_dump_json() + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._nodes[node.task_id] = node
            self._last_hash = node.node_hash
            return node

    def list_tasks(self) -> List[TaskDAGNode]:
        """Restituisce la lista completa dei nodi nel DAG."""
        return list(self._nodes.values())

    def verify_dag(self) -> Tuple[bool, str]:
        """Esegue l'ordinamento topologico di Kahn e rileva eventuali cicli."""
        in_degree: Dict[str, int] = {k: 0 for k in self._nodes}
        adj: Dict[str, List[str]] = collections.defaultdict(list)
        for tid, node in self._nodes.items():
            for pid in node.parent_ids:
                adj[pid].append(tid)
                in_degree[tid] += 1
        queue = collections.deque([tid for tid, deg in in_degree.items() if deg == 0])
        visited_count = 0
        while queue:
            curr = queue.popleft()
            visited_count += 1
            for child in adj[curr]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    queue.append(child)
        if visited_count != len(self._nodes):
            return False, "Cycle detected in Task DAG"
        return True, "DAG is valid and acyclic"

    def get_roots(self) -> List[TaskDAGNode]:
        """Restituisce i nodi radice privi di dipendenze in ingresso."""
        return [n for n in self._nodes.values() if not n.parent_ids]

    def get_leaves(self) -> List[TaskDAGNode]:
        """Restituisce i nodi foglia privi di nodi dipendenti."""
        all_parents: Set[str] = set()
        for n in self._nodes.values():
            all_parents.update(n.parent_ids)
        return [n for n in self._nodes.values() if n.task_id not in all_parents]


class ProgressLedger:
    """Gestisce il flusso append-only degli eventi di avanzamento."""

    def __init__(self, ledger_path: Path | str) -> None:
        self.ledger_path = Path(ledger_path)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_file = self.ledger_path.with_suffix(".lock")

    def append_event(
        self,
        event_id: str,
        task_id: str,
        step_index: int,
        event_type: EventType,
        details: Optional[Dict[str, Any]] = None,
    ) -> ProgressEvent:
        """Registra un nuovo evento in coda al file protetto da lock e fsync."""
        event = ProgressEvent(
            event_id=event_id,
            task_id=task_id,
            step_index=step_index,
            event_type=event_type,
            details=details or {},
        )
        lock = PIDFileLock(self.lock_file)
        with lock:
            with open(self.ledger_path, "a", encoding="utf-8", newline="\n") as f:
                f.write(event.model_dump_json() + "\n")
                f.flush()
                os.fsync(f.fileno())
        return event

    def read_events(self, task_id: Optional[str] = None) -> List[ProgressEvent]:
        """Legge gli eventi registrati e filtra opzionalmente per task."""
        if not self.ledger_path.exists():
            return []
        events: List[ProgressEvent] = []
        with open(self.ledger_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                ev = ProgressEvent.model_validate_json(line)
                if task_id is None or ev.task_id == task_id:
                    events.append(ev)
        return events
