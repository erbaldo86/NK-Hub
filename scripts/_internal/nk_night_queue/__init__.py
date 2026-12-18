# -*- coding: utf-8 -*-
"""Orchestratore Night-Shift Queue Mode A/B, Z0 ConversationService, anti-fork-bomb e Morning Report."""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.io import atomic_write_text, is_reparse_entry
from _internal.nk_common.oracle_lock import (
    _TERMINAL_STATUSES,
    advance_queue_lane,
    archive_queue_state,
    is_stop_queue_requested,
    load_queue_state,
    pause_queue_compact,
    pause_queue_ls_unreachable,
    pause_queue_tier_c,
    resolve_queue_path,
    save_queue_state,
    stop_queue,
)
from _internal.nk_common.paths import is_nk_proget_online_path, resolve_staging_dir
from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

DEFAULT_JOB_TIMEOUT_S = 900
MAX_SPAWNS_PER_BATCH = 10
MODE_A_MAX_JOBS = 3
WORKER_ROLE = "night_worker"
WORKER_MAX_CHILD_SPAWNS = 0
_NIGHT_BRANCH_RE = re.compile(r"^night/[A-Za-z0-9_-]{1,64}$")
_LOOPBACK_HOSTS = frozenset(("127.0.0.1", "localhost", "::1", "[::1]"))


class LSUnreachableError(RuntimeError):
    """Language Server ConversationService non raggiungibile o non autenticato (HTTP 401/403/5xx)."""


class NightForkBombError(RuntimeError):
    """Tentativo di spawn da parte di un worker night_worker con max_child_spawns=0."""


def assert_not_night_worker(env: Optional[Mapping[str, str]] = None) -> None:
    """Impedisce ricorsione/fork-bomb se invocato dentro un worker night_worker."""
    eff_env = os.environ if env is None else env
    role = str(eff_env.get("NK_NIGHT_WORKER_ROLE") or "").strip().lower()
    max_sp = str(eff_env.get("NK_NIGHT_MAX_CHILD_SPAWNS") or "").strip()
    if role == WORKER_ROLE or max_sp == "0":
        raise NightForkBombError("FORK_BOMB_PREVENTED: night_worker (max_child_spawns=0) cannot run queue orchestrator")


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k32.GetExitCodeProcess.restype = ctypes.c_bool
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_uint32(0)
            return bool(k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))) and int(code.value) == 259
        finally:
            k32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class OrchestratorPidLock:
    """Lockfile esclusivo night_orchestrator.pid contro esecuzioni parallele dell'orchestratore."""

    def __init__(self, repo_root: Path) -> None:
        qp = resolve_queue_path(repo_root)
        self.lock_path = qp.parent / "night_orchestrator.pid"
        self._acquired = False

    def __enter__(self) -> "OrchestratorPidLock":
        parent = self.lock_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        if is_reparse_entry(parent) or is_reparse_entry(self.lock_path):
            raise OSError(f"Reparse point vietato su orchestrator pid lock: {self.lock_path}")
        payload = json.dumps({"pid": os.getpid(), "started_at": time.time()}).encode("utf-8")
        for attempt in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                try:
                    os.write(fd, payload)
                finally:
                    os.close(fd)
                self._acquired = True
                return self
            except FileExistsError:
                if attempt == 0 and self._try_clear_stale():
                    continue
                raise RuntimeError("ORCHESTRATOR_LOCK_HELD: night_orchestrator.pid already active")
        raise RuntimeError("ORCHESTRATOR_LOCK_HELD: could not acquire pid lock")

    def _try_clear_stale(self) -> bool:
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
            pid = int(data.get("pid") or 0) if isinstance(data, dict) else 0
        except (OSError, ValueError, TypeError):
            pid = 0
        if pid > 0 and _is_pid_alive(pid):
            return False
        self.lock_path.unlink(missing_ok=True)
        return True

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._acquired:
            try:
                data = json.loads(self.lock_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and int(data.get("pid") or 0) == os.getpid():
                    self.lock_path.unlink(missing_ok=True)
            except (OSError, ValueError, TypeError):
                pass
            self._acquired = False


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
        [sys.executable, "-B", "-u", str(scr), "--auto-checkpoint", "--project-root", str(repo_root), "--conversation-id", conv_id],
        cwd=str(repo_root), capture_output=True, text=True, timeout=30.0, check=False,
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
        paused = pause_queue_compact(repo_root, reason="mode_a_to_b_z2_escalation", key_path=key_path)
        h_out = (handoff_fn or _default_handoff_runner)(repo_root, conv_id)
        updated = save_queue_state(repo_root, {**paused, "mode": "B"}, key_path=key_path, pause_reason="mode_a_to_b_z2_escalation")
        return {"status": "ESCALATED_A_TO_B", "stop_decision": "allow", "next_mode": "B", "queue_state": updated, "handoff": h_out}
    return {"status": "MODE_A_YIELD", "stop_decision": "continue", "mode": "A", "queue_state": dict(queue_state)}


def _read_ls_credentials(env: Optional[Mapping[str, str]]) -> Tuple[str, str, str]:
    eff_env = os.environ if env is None else env
    addr = str(eff_env.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = str(eff_env.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    proj_id = str(eff_env.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
    if not addr or not csrf:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: missing ANTIGRAVITY_LS_ADDRESS or ANTIGRAVITY_CSRF_TOKEN")
    host = addr.rsplit(":", 1)[0].strip().lower() if ":" in addr else addr.lower()
    if host not in _LOOPBACK_HOSTS:
        raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: non-loopback LS address rejected ({host!r})")
    return addr, csrf, proj_id


def _ls_post_json(method: str, body: Mapping[str, Any], *, env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0) -> Dict[str, Any]:
    addr, csrf, _ = _read_ls_credentials(env)
    url = f"http://{addr}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url, data=json.dumps(dict(body)).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1", "x-antigravity-csrf-token": csrf},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if int(getattr(resp, "status", 200)) >= 400:
                raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: HTTP {resp.status} on {method}")
            parsed = json.loads(resp.read().decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
    except LSUnreachableError:
        raise
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: {type(exc).__name__}") from exc


def ls_create_conversation(
    prompt_text: str, *, title: str, model: str = "flash", tags: Sequence[str] = ("night_shift",),
    env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0,
) -> str:
    """Crea una nuova conversazione Z0 via ConversationService.CreateConversation."""
    _, _, proj_id = _read_ls_credentials(env)
    body: Dict[str, Any] = {"title": title, "model": model, "tags": list(tags), "prompt": [{"text": prompt_text}]}
    if proj_id:
        body["projectId"] = proj_id
    resp = _ls_post_json("CreateConversation", body, env=env, timeout_s=timeout_s)
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    cid = str(conv.get("id") or conv.get("conversationId") or "").strip() if isinstance(conv, dict) else ""
    if not cid:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: empty conversation id from CreateConversation")
    return cid


def ls_get_conversation(conversation_id: str, *, env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0) -> Dict[str, Any]:
    """Interroga ConversationService.GetConversation restituendo l'oggetto conversazione."""
    resp = _ls_post_json("GetConversation", {"conversationId": conversation_id}, env=env, timeout_s=timeout_s)
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    return conv if isinstance(conv, dict) else {}


def build_night_worker_prompt(queue_id: str, job: Mapping[str, Any], branch: str) -> str:
    """Costruisce il prompt vincolato per un worker Z0 night_worker con max_child_spawns=0."""
    lane_id = str(job.get("lane_id") or "")
    task_txt = str(job.get("prompt") or f"Execute lane {lane_id} safely on branch {branch}.")
    return (
        f"[NIGHT_SHIFT_WORKER] queue_id={queue_id} job_id={job.get('job_id')} lane_id={lane_id} "
        f"role={WORKER_ROLE} max_child_spawns={WORKER_MAX_CHILD_SPAWNS} branch={branch} "
        f"job_timeout_s={int(job.get('job_timeout_s') or DEFAULT_JOB_TIMEOUT_S)}\n"
        f"Env constraints: NK_NIGHT_MODE=1, NK_NIGHT_WORKER_ROLE={WORKER_ROLE}, NK_NIGHT_MAX_CHILD_SPAWNS=0.\n"
        "Forbidden: git push, deploy commands, --purge, NK Proget/Online/, main branch edits, TIER_C promotion.\n"
        f"Task: {task_txt}"
    )


def _check_lane_staging_tier(root: Path, lane_id: str) -> str:
    stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
    if not stg_dir.is_dir():
        return "TIER_A"
    rels = [fp.relative_to(stg_dir).as_posix() for fp in sorted(stg_dir.rglob("*")) if fp.is_file() and "__pycache__" not in fp.parts]
    if not rels:
        return "TIER_A"
    return str(classify_staging_tier(root, rels, staging_dir=stg_dir).get("effective_tier") or "TIER_B")


def write_morning_report(
    repo_root: Path, queue_state: Mapping[str, Any], *, report_dir: Optional[Path] = None, extra_notes: str = "",
) -> Path:
    """Scrive MORNING_REPORT_<YYYYMMDD>.md riepilogativo della sessione Night-Shift."""
    day_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    out_dir = Path(report_dir) if report_dir is not None else (Path(repo_root) / "nk_tracking" / "reports_and_briefs")
    out_path = out_dir / f"MORNING_REPORT_{day_tag}.md"
    comp = ", ".join(queue_state.get("completed_lanes") or ()) or "none"
    fail = ", ".join(queue_state.get("failed_lanes") or ()) or "none"
    pend = ", ".join(queue_state.get("pending_lanes") or ()) or "none"
    qid = str(queue_state.get("queue_id") or "unknown")
    branch_val = str(queue_state.get("branch") or f"night/{qid}")
    body = (
        f"# NK Night-Shift Morning Report ({day_tag})\n\n"
        f"- **Queue ID:** `{qid}`\n"
        f"- **Final Status:** `{queue_state.get('status', 'UNKNOWN')}`\n"
        f"- **Branch:** `{branch_val}`\n"
        f"- **Spawns Used:** `{queue_state.get('spawn_count', 0)}` / `{queue_state.get('max_spawns_per_batch', MAX_SPAWNS_PER_BATCH)}`\n"
        f"- **Completed Lanes:** {comp}\n"
        f"- **Failed/Skipped Lanes:** {fail}\n"
        f"- **Remaining Pending Lanes:** {pend}\n"
        + (f"- **Notes:** {extra_notes}\n" if extra_notes else "")
    )
    ok, err = atomic_write_text(out_path, body, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura Morning Report fallita: {err}")
    return out_path


def _poll_worker_until_done(
    repo_root: Path, worker_cid: str, job_timeout_s: int, poll_interval_s: float,
    *, env: Optional[Mapping[str, str]], sleep_fn: Callable[[float], None], clock_fn: Callable[[], float],
) -> str:
    start_t = clock_fn()
    while True:
        if is_stop_queue_requested(repo_root):
            return "STOP_QUEUE"
        conv = ls_get_conversation(worker_cid, env=env)
        state_blk = conv.get("state") if isinstance(conv.get("state"), dict) else {}
        run_state = str(state_blk.get("runState") or conv.get("runState") or "").strip().upper()
        if run_state == "RUN_STATE_IDLE":
            return "IDLE"
        if run_state == "RUN_STATE_CANCELLING":
            return "CANCELLING"
        if (clock_fn() - start_t) >= float(job_timeout_s):
            return "TIMEOUT"
        sleep_fn(poll_interval_s)


def _jobs_for_state(q_st: Mapping[str, Any]) -> List[Dict[str, Any]]:
    raw_jobs = q_st.get("jobs")
    if isinstance(raw_jobs, list) and raw_jobs:
        return [dict(j) for j in raw_jobs if isinstance(j, dict)]
    to_s = int(q_st.get("job_timeout_s") or DEFAULT_JOB_TIMEOUT_S)
    return [{"job_id": ln, "lane_id": ln, "job_timeout_s": to_s, "max_retries": 2, "status": "PENDING"} for ln in (q_st.get("pending_lanes") or ())]


def run_mode_b_batch(
    repo_root: Path,
    conv_id: str,
    *,
    model: str = "flash",
    poll_interval_s: float = 5.0,
    report_dir: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    key_path: Optional[Path] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Esegue il batch Mode B tramite ConversationService Z0 con guardia anti-fork-bomb e STOP_QUEUE."""
    assert_not_night_worker(env)
    root = Path(repo_root).resolve()
    with OrchestratorPidLock(root):
        q_st = load_queue_state(root, conv_id, key_path=key_path)
        if q_st is None:
            raise ValueError("Coda autonoma assente per Mode B")
        if is_stop_queue_requested(root):
            stopped = stop_queue(root, reason="stop_queue_before_batch", key_path=key_path)
            rpt = write_morning_report(root, stopped, report_dir=report_dir, extra_notes="Halted by STOP_QUEUE before batch")
            archive_queue_state(root, key_path=key_path)
            return {"status": "STOPPED", "queue_state": stopped, "report_path": str(rpt)}
        branch = str(q_st.get("branch") or f"night/{q_st['queue_id']}").strip()
        if not _NIGHT_BRANCH_RE.fullmatch(branch):
            raise ValueError(f"Branch night non valido: {branch!r}")
        spawns = int(q_st.get("spawn_count") or 0)
        max_sp = min(int(q_st.get("max_spawns_per_batch") or MAX_SPAWNS_PER_BATCH), MAX_SPAWNS_PER_BATCH)
        for job in _jobs_for_state(q_st):
            lane = str(job["lane_id"])
            if lane not in (q_st.get("pending_lanes") or ()):
                continue
            if is_stop_queue_requested(root):
                q_st = stop_queue(root, reason="stop_queue_before_spawn", key_path=key_path)
                break
            if spawns >= max_sp:
                break
            if (j_root := str(job.get("repo_root") or "")).strip() and is_nk_proget_online_path(j_root):
                q_st = advance_queue_lane(root, lane, "failed", max_retries=0, key_path=key_path)
                continue
            spawns += 1
            try:
                w_cid = ls_create_conversation(
                    build_night_worker_prompt(q_st["queue_id"], job, branch),
                    title=f"NK Night {q_st['queue_id']}:{lane}", model=model, env=env,
                )
                outcome = _poll_worker_until_done(
                    root, w_cid, int(job.get("job_timeout_s") or q_st.get("job_timeout_s") or DEFAULT_JOB_TIMEOUT_S),
                    poll_interval_s, env=env, sleep_fn=sleep_fn, clock_fn=clock_fn,
                )
            except LSUnreachableError as exc:
                q_st = pause_queue_ls_unreachable(root, reason=str(exc), key_path=key_path)
                rpt = write_morning_report(root, q_st, report_dir=report_dir, extra_notes=str(exc))
                return {"status": "PAUSED_LS_UNREACHABLE", "queue_state": q_st, "report_path": str(rpt), "spawns": spawns}
            if outcome == "STOP_QUEUE":
                q_st = stop_queue(root, reason="stop_queue_during_poll", key_path=key_path)
                break
            if outcome != "IDLE":
                q_st = advance_queue_lane(root, lane, "failed", max_retries=0, key_path=key_path)
                continue
            eff_tier = _check_lane_staging_tier(root, lane)
            if eff_tier in ("TIER_C", "TIER_REDLINE"):
                q_st = pause_queue_tier_c(root, reason=f"tier_c_parked:{lane}:{eff_tier}", key_path=key_path)
                rpt = write_morning_report(root, q_st, report_dir=report_dir, extra_notes=f"Lane {lane} parked as {eff_tier}")
                return {"status": "PAUSED_TIER_C", "queue_state": q_st, "report_path": str(rpt), "spawns": spawns}
            q_st = advance_queue_lane(root, lane, "completed", increment_promotion=True, key_path=key_path)
        rpt = write_morning_report(root, q_st, report_dir=report_dir)
        archived_to: Optional[Path] = None
        if q_st.get("status") in _TERMINAL_STATUSES:
            archived_to = archive_queue_state(root, key_path=key_path)
        return {
            "status": str(q_st.get("status") or "RUNNING"), "queue_state": q_st,
            "report_path": str(rpt), "archive_path": str(archived_to) if archived_to else "", "spawns": spawns,
        }
