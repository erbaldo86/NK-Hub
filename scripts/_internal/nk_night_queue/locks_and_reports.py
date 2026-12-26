# [ROLE]: PID lock, Mode A step, night branch checkout, prompt & morning report helpers.
"""Lock PID distribuito, gestione Mode A, branch night/*, prompt worker e morning report."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from _internal.nk_common.io import atomic_write_text, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.oracle_lock import (
    pause_queue_compact,
    resolve_queue_path,
    save_queue_state,
)
from _internal.nk_common.paths import is_nk_proget_online_path, resolve_staging_dir
from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

__all__ = (
    "DEFAULT_JOB_TIMEOUT_S",
    "LSUnreachableError",
    "MAX_SPAWNS_PER_BATCH",
    "MODE_A_MAX_JOBS",
    "NightForkBombError",
    "OrchestratorPidLock",
    "WORKER_MAX_CHILD_SPAWNS",
    "WORKER_ROLE",
    "_ACTIVE_ORCH_LOCK_GUARD",
    "_ACTIVE_ORCH_LOCK_KEYS",
    "_NIGHT_BRANCH_RE",
    "_NoRedirectHandler",
    "_check_lane_staging_tier",
    "_default_handoff_runner",
    "_ensure_night_branch_ready",
    "_is_pid_alive",
    "_jobs_for_state",
    "authorize_overnight_grant",
    "build_night_worker_prompt",
    "ensure_night_branch_checkout",
    "handle_mode_a_step",
    "select_queue_mode",
    "write_morning_report",
)

DEFAULT_JOB_TIMEOUT_S = 900
MAX_SPAWNS_PER_BATCH = 10
MODE_A_MAX_JOBS = 3
WORKER_ROLE = "night_worker"
WORKER_MAX_CHILD_SPAWNS = 0
_NIGHT_BRANCH_RE = re.compile(r"^night/[A-Za-z0-9_-]{1,64}$")
_ACTIVE_ORCH_LOCK_GUARD = threading.Lock()
_ACTIVE_ORCH_LOCK_KEYS: set[str] = set()


class LSUnreachableError(RuntimeError):
    """Language Server ConversationService irraggiungibile o non autenticato (HTTP 401/403/5xx)."""


class NightForkBombError(RuntimeError):
    """Tentativo di spawn da parte di un worker night_worker con max_child_spawns=0."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Blocca ogni redirect HTTP sul client loopback ConversationService."""

    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: HTTP redirect forbidden on loopback LS")


def _is_pid_alive_posix(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform != "win32":
        return _is_pid_alive_posix(pid)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.GetExitCodeProcess.restype = ctypes.c_bool
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5
    try:
        code = ctypes.c_uint32(0)
        return (
            bool(k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)))
            and int(code.value) == 259
        )
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


class OrchestratorPidLock:
    """Lock distribuito FailClosedNamedMutex + metadata PID contro esecuzioni parallele."""

    def __init__(self, repo_root: Path) -> None:
        res_root = Path(repo_root).resolve()
        qp = resolve_queue_path(res_root)
        self.lock_path = qp.parent / "night_orchestrator.pid"
        self._lock_key = repo_path_hash12(res_root)
        self._mutex = FailClosedNamedMutex(f"Local\\NK_NightOrch_{self._lock_key}", wait_ms=0)
        self._mutex_held = False
        self._acquired = False

    def __enter__(self) -> "OrchestratorPidLock":
        parent = self.lock_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        if is_reparse_entry(parent) or is_reparse_entry(self.lock_path):
            raise OSError(f"Reparse point vietato su orchestrator pid lock: {self.lock_path}")
        with _ACTIVE_ORCH_LOCK_GUARD:
            if self._lock_key in _ACTIVE_ORCH_LOCK_KEYS:
                raise RuntimeError("ORCHESTRATOR_LOCK_HELD: night_orchestrator.pid already active")
            _ACTIVE_ORCH_LOCK_KEYS.add(self._lock_key)
        try:
            self._mutex.acquire()
            self._mutex_held = True
        except (TimeoutError, OSError) as exc:
            with _ACTIVE_ORCH_LOCK_GUARD:
                _ACTIVE_ORCH_LOCK_KEYS.discard(self._lock_key)
            raise RuntimeError("ORCHESTRATOR_LOCK_HELD: orchestrator mutex held") from exc
        payload = json.dumps({"pid": os.getpid(), "started_at": time.time()}).encode("utf-8")
        try:
            self._try_clear_stale()
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            self._acquired = True
            return self
        except FileExistsError as exc:
            self._release_resources()
            raise RuntimeError(
                "ORCHESTRATOR_LOCK_HELD: night_orchestrator.pid already active"
            ) from exc
        except Exception:
            self._release_resources()
            raise

    def _try_clear_stale(self) -> bool:
        if not self.lock_path.exists():
            return False
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
            pid = int(data.get("pid") or 0) if isinstance(data, dict) else 0
        except (OSError, ValueError, TypeError):
            pid = 0
        if pid > 0 and _is_pid_alive(pid):
            return False
        self.lock_path.unlink(missing_ok=True)
        return True

    def _release_resources(self) -> None:
        if self._mutex_held:
            try:
                self._mutex.release()
            except OSError:
                pass
            self._mutex_held = False
        with _ACTIVE_ORCH_LOCK_GUARD:
            _ACTIVE_ORCH_LOCK_KEYS.discard(self._lock_key)

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if self._acquired:
                try:
                    data = json.loads(self.lock_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and int(data.get("pid") or 0) == os.getpid():
                        self.lock_path.unlink(missing_ok=True)
                except (OSError, ValueError, TypeError):
                    pass
                self._acquired = False
        finally:
            self._release_resources()


def select_queue_mode(queue_state: Mapping[str, Any], zone: str = "Z0") -> str:
    """Seleziona Mode A (<=3 job, <Z2) oppure Mode B (>3 job, >=Z2 o mode=B)."""
    mode_cfg = str(queue_state.get("mode") or "AUTO").strip().upper()
    if mode_cfg == "B" or str(zone).strip().upper() in ("Z2", "Z3"):
        return "B"
    pending = queue_state.get("pending_lanes") or ()
    return "B" if len(pending) > MODE_A_MAX_JOBS else "A"


def _default_handoff_runner(repo_root: Path, conv_id: str) -> Dict[str, Any]:
    scr = Path(repo_root).resolve() / "scripts" / "nk_session_handoff.py"
    if not scr.is_file():
        return {"spawned": False, "reason": "handoff_script_missing"}
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-u",
            str(scr),
            "--auto-checkpoint",
            "--project-root",
            str(repo_root),
            "--conversation-id",
            conv_id,
        ],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=30.0,
        check=False,
    )
    return {"spawned": True, "exit_code": int(proc.returncode)}


def handle_mode_a_step(
    repo_root: Path,
    conv_id: str,
    queue_state: Mapping[str, Any],
    *,
    zone: str = "Z0",
    handoff_fn: Optional[Callable[[Path, str], Dict[str, Any]]] = None,
    key_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Gestisce Mode A in-sessione con auto-escalation Mode A -> B su raggiungimento Z2."""
    if str(zone).strip().upper() in ("Z2", "Z3"):
        paused = pause_queue_compact(
            repo_root, reason="mode_a_to_b_z2_escalation", key_path=key_path
        )
        h_out = (handoff_fn or _default_handoff_runner)(repo_root, conv_id)
        updated = save_queue_state(
            repo_root,
            {**paused, "mode": "B"},
            key_path=key_path,
            pause_reason="mode_a_to_b_z2_escalation",
        )
        return {
            "status": "ESCALATED_A_TO_B",
            "stop_decision": "allow",
            "next_mode": "B",
            "queue_state": updated,
            "handoff": h_out,
        }
    return {
        "status": "MODE_A_YIELD",
        "stop_decision": "continue",
        "mode": "A",
        "queue_state": dict(queue_state),
    }


def authorize_overnight_grant(
    repo_root: Path,
    conv_id: str,
    *,
    ttl_sec: int = 50400,
    max_promotions: int = 50,
    key_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Emette esplicitamente un grant TIER_B_OVERNIGHT firmato HMAC per host/worker Night-Shift."""
    from _internal.nk_common.session_grant_store import issue_session_grant

    p_sha = hashlib.sha256(
        f"night:{conv_id}:{Path(repo_root).resolve()}".encode("utf-8")
    ).hexdigest()
    return issue_session_grant(
        repo_root,
        conv_id,
        p_sha,
        p_sha,
        ttl_sec=ttl_sec,
        max_promotions=max_promotions,
        allowed_tier="TIER_B_OVERNIGHT",
        key_path=key_path,
    )


def ensure_night_branch_checkout(repo_root: Path, branch: str) -> str:
    """Verifica branch night/<queue_id> e lo attiva in repo_root se esiste un repo git."""
    if not _NIGHT_BRANCH_RE.fullmatch(branch):
        raise ValueError(f"Branch night non valido: {branch!r}")
    if is_nk_proget_online_path(repo_root):
        raise ValueError("Checkout vietato su NK Proget/Online readonly")
    git_bin = shutil.which("git")
    if not git_bin:
        raise RuntimeError("git eseguibile non trovato nel PATH")
    res = subprocess.run(
        [git_bin, "checkout", "-B", branch],
        cwd=str(Path(repo_root).resolve()),
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"git checkout -B {branch} fallito: {(res.stderr or res.stdout).strip()[:200]}"
        )
    return branch


def _ensure_night_branch_ready(
    root: Path,
    branch: str,
    *,
    checkout_fn: Optional[Callable[[Path, str], str]] = None,
) -> None:
    head_p = root / ".git" / "HEAD"
    if not head_p.is_file():
        return
    head_txt = head_p.read_text(encoding="utf-8", errors="replace").strip()
    if head_txt == f"ref: refs/heads/{branch}":
        return
    if (root / ".git" / "objects").is_dir():
        (checkout_fn or ensure_night_branch_checkout)(root, branch)
        return
    if head_txt.startswith("ref: refs/heads/") and not head_txt.startswith(
        "ref: refs/heads/night/"
    ):
        raise RuntimeError(f"Branch corrente non night/*: {head_txt}")


def build_night_worker_prompt(queue_id: str, job: Mapping[str, Any], branch: str) -> str:
    """Costruisce il prompt vincolato per un worker Z0 night_worker con max_child_spawns=0."""
    lane_id = str(job.get("lane_id") or "")
    task_txt = str(job.get("prompt") or f"Execute lane {lane_id} safely on branch {branch}.")
    return (
        f"[NIGHT_SHIFT_WORKER] queue_id={queue_id} job_id={job.get('job_id')} lane_id={lane_id} "
        f"role={WORKER_ROLE} max_child_spawns={WORKER_MAX_CHILD_SPAWNS} branch={branch} "
        f"job_timeout_s={int(job.get('job_timeout_s') or DEFAULT_JOB_TIMEOUT_S)}\n"
        f"Env constraints: NK_NIGHT_MODE=1, NK_NIGHT_WORKER_ROLE={WORKER_ROLE}, "
        "NK_NIGHT_MAX_CHILD_SPAWNS=0.\n"
        "Forbidden: git push, deploy commands, --purge, NK Proget/Online/, "
        "main branch edits, TIER_C promotion.\n"
        f"Task: {task_txt}"
    )


def _check_lane_staging_tier(root: Path, lane_id: str) -> str:
    stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
    if not stg_dir.is_dir():
        return "TIER_A"
    rels = [
        fp.relative_to(stg_dir).as_posix()
        for fp in sorted(stg_dir.rglob("*"))
        if fp.is_file() and "__pycache__" not in fp.parts
    ]
    if not rels:
        return "TIER_A"
    return str(
        classify_staging_tier(root, rels, staging_dir=stg_dir).get("effective_tier") or "TIER_B"
    )


def write_morning_report(
    repo_root: Path,
    queue_state: Mapping[str, Any],
    *,
    report_dir: Optional[Path] = None,
    extra_notes: str = "",
) -> Path:
    """Scrive MORNING_REPORT_<YYYYMMDD>_<queue_id>.md riepilogativo della sessione Night-Shift."""
    day_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    out_dir = (
        Path(report_dir)
        if report_dir is not None
        else (Path(repo_root) / "nk_tracking" / "reports_and_briefs")
    )
    qid = str(queue_state.get("queue_id") or "unknown")
    safe_qid = re.sub(r"[^A-Za-z0-9_-]", "_", qid)[:48] or "unknown"
    out_path = out_dir / f"MORNING_REPORT_{day_tag}_{safe_qid}.md"
    comp = ", ".join(queue_state.get("completed_lanes") or ()) or "none"
    fail = ", ".join(queue_state.get("failed_lanes") or ()) or "none"
    pend = ", ".join(queue_state.get("pending_lanes") or ()) or "none"
    branch_val = str(queue_state.get("branch") or f"night/{qid}")
    spawn_cnt = queue_state.get("spawn_count", 0)
    max_spawns = queue_state.get("max_spawns_per_batch", MAX_SPAWNS_PER_BATCH)
    body = (
        f"# NK Night-Shift Morning Report ({day_tag} / {safe_qid})\n\n"
        f"- **Queue ID:** `{qid}`\n"
        f"- **Final Status:** `{queue_state.get('status', 'UNKNOWN')}`\n"
        f"- **Branch:** `{branch_val}`\n"
        f"- **Spawns Used:** `{spawn_cnt}` / `{max_spawns}`\n"
        f"- **Completed Lanes:** {comp}\n"
        f"- **Failed/Skipped Lanes:** {fail}\n"
        f"- **Remaining Pending Lanes:** {pend}\n"
        + (f"- **Notes:** {extra_notes}\n" if extra_notes else "")
    )
    ok, err = atomic_write_text(
        out_path, body, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry
    )
    if not ok:
        raise OSError(f"Scrittura Morning Report fallita: {err}")
    return out_path


def _jobs_for_state(q_st: Mapping[str, Any]) -> List[Dict[str, Any]]:
    raw_jobs = q_st.get("jobs")
    if isinstance(raw_jobs, list) and raw_jobs:
        return [dict(j) for j in raw_jobs if isinstance(j, dict)]
    to_s = int(q_st.get("job_timeout_s") or DEFAULT_JOB_TIMEOUT_S)
    return [
        {"job_id": ln, "lane_id": ln, "job_timeout_s": to_s, "max_retries": 2, "status": "PENDING"}
        for ln in (q_st.get("pending_lanes") or ())
    ]
