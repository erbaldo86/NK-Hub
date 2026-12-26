# -*- coding: utf-8 -*-
"""Orchestratore Night-Shift Queue Mode A/B Z0, capsula EX-06 e Option A Bridge."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.host_adapter import resolve_host_brain_dir  # noqa: F401
from _internal.nk_common.io import (  # noqa: F401
    atomic_write_json,
    atomic_write_text,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.ls_url import build_loopback_ls_base_url
from _internal.nk_common.nvme_storage_guards import (  # noqa: F401
    FailClosedNamedMutex,
    repo_path_hash12,
)
from _internal.nk_common.oracle_lock import (
    _TERMINAL_STATUSES,
    advance_queue_lane,
    archive_queue_state,
    is_stop_queue_requested,
    load_queue_state,
    pause_queue_compact,  # noqa: F401
    pause_queue_ls_unreachable,
    pause_queue_tier_c,
    resolve_queue_path,  # noqa: F401
    save_queue_state,
    stop_queue,
)
from _internal.nk_common.paths import (  # noqa: F401
    get_hooks_temp_dir_common,
    is_nk_proget_online_path,
    resolve_staging_dir,
)
from _internal.nk_common.transcript_guards import is_subagent_transcript_head  # noqa: F401
from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier  # noqa: F401

from _internal.nk_night_queue.locks_and_reports import (
    DEFAULT_JOB_TIMEOUT_S,
    MAX_SPAWNS_PER_BATCH,
    MODE_A_MAX_JOBS,  # noqa: F401
    WORKER_MAX_CHILD_SPAWNS,
    WORKER_ROLE,
    _ACTIVE_ORCH_LOCK_GUARD,  # noqa: F401
    _ACTIVE_ORCH_LOCK_KEYS,  # noqa: F401
    _NIGHT_BRANCH_RE,
    LSUnreachableError,
    NightForkBombError,
    OrchestratorPidLock,
    _check_lane_staging_tier,
    _default_handoff_runner,  # noqa: F401
    _ensure_night_branch_ready,
    _is_pid_alive,  # noqa: F401
    _jobs_for_state,
    _NoRedirectHandler,
    authorize_overnight_grant,
    build_night_worker_prompt,
    ensure_night_branch_checkout,  # noqa: F401
    handle_mode_a_step,  # noqa: F401
    select_queue_mode,  # noqa: F401
    write_morning_report,
)


def assert_not_night_worker(env: Optional[Mapping[str, str]] = None) -> None:
    """Impedisce ricorsione/fork-bomb se invocato dentro un worker night_worker."""
    eff_env = os.environ if env is None else env
    role = str(eff_env.get("NK_NIGHT_WORKER_ROLE") or "").strip().lower()
    max_sp = str(eff_env.get("NK_NIGHT_MAX_CHILD_SPAWNS") or "").strip()
    if role == WORKER_ROLE or max_sp == "0":
        raise NightForkBombError(
            "FORK_BOMB_PREVENTED: night_worker (max_child_spawns=0) cannot run queue orchestrator"
        )


def _read_ls_credentials(env: Optional[Mapping[str, str]]) -> Tuple[str, str, str]:
    eff_env = os.environ if env is None else env
    addr = str(eff_env.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = str(eff_env.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    proj_id = str(eff_env.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
    if not addr or not csrf:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: missing loopback LS address or auth token")
    try:
        base_url = build_loopback_ls_base_url(addr)
    except ValueError as exc:
        raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: {exc}") from exc
    return base_url, csrf, proj_id


def _ls_post_json(
    method: str,
    body: Mapping[str, Any],
    *,
    env: Optional[Mapping[str, str]] = None,
    timeout_s: float = 15.0,
) -> Dict[str, Any]:
    if str(method or "").strip().lower() == "deleteconversation":
        raise ValueError("DELETE_CONVERSATION_FORBIDDEN")
    base_url, csrf, _ = _read_ls_credentials(env)
    url = f"{base_url}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(dict(body)).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            if int(getattr(resp, "status", 200)) >= 400:
                raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: HTTP {resp.status} on {method}")
            parsed = json.loads(resp.read().decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
    except LSUnreachableError:
        raise
    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        OSError,
        ValueError,
        TimeoutError,
    ) as exc:
        raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: {type(exc).__name__}") from exc


def ls_create_conversation_ex(
    prompt_text: str,
    *,
    title: str,
    model: str = "flash",
    tags: Sequence[str] = ("night_shift",),
    project_id: str = "",
    environment_id: str = "",
    env: Optional[Mapping[str, str]] = None,
    timeout_s: float = 15.0,
) -> Tuple[str, str]:
    """
    Crea una nuova conversazione Z0 via CreateConversation restituendo (conv_id, initial_run_state).
    """
    _, _, env_proj_id = _read_ls_credentials(env)
    eff_proj = str(project_id or env_proj_id or "").strip()
    eff_env_id = str(environment_id or "").strip()
    body: Dict[str, Any] = {
        "title": title,
        "model": model,
        "tags": list(tags),
        "prompt": [{"text": prompt_text}],
    }
    if eff_proj:
        body["projectId"] = eff_proj
    if eff_env_id:
        body["environmentId"] = eff_env_id
    resp = _ls_post_json("CreateConversation", body, env=env, timeout_s=timeout_s)
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    cid = (
        str(conv.get("id") or conv.get("conversationId") or "").strip()
        if isinstance(conv, dict)
        else ""
    )
    if not cid:
        raise LSUnreachableError(
            "PAUSED_LS_UNREACHABLE: empty conversation id from CreateConversation"
        )
    st_blk = (
        conv.get("state") if isinstance(conv, dict) and isinstance(conv.get("state"), dict) else {}
    )
    init_state = (
        str(
            st_blk.get("runState") or (conv.get("runState") if isinstance(conv, dict) else "") or ""
        )
        .strip()
        .upper()
    )
    return cid, init_state


def ls_create_conversation(
    prompt_text: str,
    *,
    title: str,
    model: str = "flash",
    tags: Sequence[str] = ("night_shift",),
    project_id: str = "",
    environment_id: str = "",
    env: Optional[Mapping[str, str]] = None,
    timeout_s: float = 15.0,
) -> str:
    """Crea una nuova conversazione Z0 via ConversationService.CreateConversation."""
    return ls_create_conversation_ex(
        prompt_text,
        title=title,
        model=model,
        tags=tags,
        project_id=project_id,
        environment_id=environment_id,
        env=env,
        timeout_s=timeout_s,
    )[0]


def _ls_cancel_worker(conversation_id: str, *, env: Optional[Mapping[str, str]] = None) -> None:
    """Tenta in best-effort di fermare/archiviare un worker su timeout o STOP_QUEUE."""
    for method, body in (
        ("CancelConversation", {"conversationId": conversation_id}),
        (
            "UpdateConversation",
            {"conversationId": conversation_id, "annotations": {"cancelled": True}},
        ),
    ):
        try:
            _ls_post_json(method, body, env=env, timeout_s=5.0)
            return
        except LSUnreachableError:
            continue


def ls_get_conversation(
    conversation_id: str, *, env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0
) -> Dict[str, Any]:
    """Interroga ConversationService.GetConversation restituendo l'oggetto conversazione."""
    resp = _ls_post_json(
        "GetConversation", {"conversationId": conversation_id}, env=env, timeout_s=timeout_s
    )
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    return conv if isinstance(conv, dict) else {}


def _poll_worker_until_done(
    repo_root: Path,
    worker_cid: str,
    job_timeout_s: int,
    poll_interval_s: float,
    *,
    env: Optional[Mapping[str, str]],
    sleep_fn: Callable[[float], None],
    clock_fn: Callable[[], float],
    initial_run_state: str = "",
) -> str:
    start_t = clock_fn()
    seen_running = initial_run_state in ("RUN_STATE_RUNNING", "RUNNING")
    idle_before_run = 0
    while True:
        if is_stop_queue_requested(repo_root):
            _ls_cancel_worker(worker_cid, env=env)
            return "STOP_QUEUE"
        conv = ls_get_conversation(worker_cid, env=env)
        state_blk = conv.get("state") if isinstance(conv.get("state"), dict) else {}
        run_state = str(state_blk.get("runState") or conv.get("runState") or "").strip().upper()
        if run_state == "RUN_STATE_RUNNING":
            seen_running = True
        elif run_state == "RUN_STATE_IDLE":
            has_work = bool(conv.get("messages") or state_blk.get("stepCount"))
            if seen_running or has_work or idle_before_run >= 1:
                return "IDLE"
            idle_before_run += 1
        elif run_state == "RUN_STATE_CANCELLING":
            return "CANCELLING"
        if (clock_fn() - start_t) >= float(job_timeout_s):
            _ls_cancel_worker(worker_cid, env=env)
            return "TIMEOUT"
        sleep_fn(poll_interval_s)


def _has_reparse_ancestor(path: Path) -> bool:
    for p in (path, *path.parents):
        if is_reparse_entry(p):
            return True
    return False


def _register_spawned_worker_state(
    root: Path,
    q_st: Dict[str, Any],
    w_cid: str,
    lane: str,
    branch: str,
    spawns: int,
    parent_cid: str,
    *,
    key_path: Optional[Path] = None,
    eff_job_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Registra w_cid su queue HMAC, grant TIER_B_OVERNIGHT scoped e lane_registry."""
    workers = dict(q_st.get("worker_cids") or {})
    w_entry: Dict[str, Any] = {
        "lane_id": lane,
        "branch": branch,
        "queue_id": q_st["queue_id"],
        "role": WORKER_ROLE,
        "max_child_spawns": WORKER_MAX_CHILD_SPAWNS,
        "spawned_at": time.time(),
    }
    target_root = eff_job_root if eff_job_root is not None else root
    if is_nk_proget_online_path(target_root) or _has_reparse_ancestor(target_root):
        raise ValueError(f"ONLINE_OR_REPARSE_JOB_ROOT_FORBIDDEN: {target_root}")
    try:
        authorize_overnight_grant(target_root, w_cid)
        w_entry["grant_status"] = "OK"
    except (OSError, ValueError) as exc:
        w_entry["grant_status"] = f"ERROR:{exc.__class__.__name__}"
        sys.stderr.write(f"[NIGHT-QUEUE-GRANT-WARN] worker={w_cid} err={exc}\n")
    try:
        from _internal.nk_common.lane_registry import register_lane

        if re.fullmatch(r"^[A-Za-z0-9_-]{1,64}$", w_cid):
            register_lane(
                target_root, lane, w_cid, parent_cid=parent_cid or w_cid, authorized_cids=(w_cid,)
            )
            w_entry["lane_status"] = "OK"
        else:
            w_entry["lane_status"] = "SKIPPED_INVALID_CID"
    except (ImportError, OSError, ValueError, TimeoutError) as exc:
        w_entry["lane_status"] = f"ERROR:{exc.__class__.__name__}"
        sys.stderr.write(f"[NIGHT-QUEUE-LANE-WARN] worker={w_cid} err={exc}\n")
    workers[w_cid] = w_entry
    return save_queue_state(
        root,
        {
            **q_st,
            "spawn_count": spawns,
            "night_mode_active": True,
            "worker_cids": workers,
            "updated_at": time.time(),
        },
        key_path=key_path,
    )


def _resolve_eff_job_root(root: Path, job: Mapping[str, Any]) -> Tuple[Path, Optional[str]]:
    j_root = str(job.get("repo_root") or "").strip()
    if not j_root:
        return root, None
    if is_nk_proget_online_path(j_root):
        return root, "ONLINE_READONLY"
    raw_p = Path(j_root)
    if _has_reparse_ancestor(raw_p):
        return root, "REPARSE_DENIED"
    cand = raw_p.resolve()
    if _has_reparse_ancestor(cand):
        return root, "REPARSE_DENIED"
    if is_nk_proget_online_path(cand):
        return root, "ONLINE_READONLY"
    return (cand if cand.is_dir() else root), None


def _prepare_mode_b_state(
    root: Path,
    conv_id: str,
    *,
    report_dir: Optional[Path],
    key_path: Optional[Path],
    checkout_branch_fn: Optional[Callable[[Path, str], str]],
) -> Tuple[Dict[str, Any], str, int, Optional[Dict[str, Any]]]:
    q_st = load_queue_state(root, conv_id, key_path=key_path)
    if q_st is None:
        raise ValueError("Coda autonoma assente per Mode B")
    if is_stop_queue_requested(root):
        stopped = stop_queue(root, reason="stop_queue_before_batch", key_path=key_path)
        rpt = write_morning_report(
            root,
            stopped,
            report_dir=report_dir,
            extra_notes="Halted by STOP_QUEUE before batch",
        )
        archive_queue_state(root, key_path=key_path)
        return (
            stopped,
            "",
            0,
            {"status": "STOPPED", "queue_state": stopped, "report_path": str(rpt)},
        )
    branch = str(q_st.get("branch") or f"night/{q_st['queue_id']}").strip()
    if not _NIGHT_BRANCH_RE.fullmatch(branch):
        raise ValueError(f"Branch night non valido: {branch!r}")
    _ensure_night_branch_ready(root, branch, checkout_fn=checkout_branch_fn)
    q_st = save_queue_state(
        root, {**q_st, "night_mode_active": True, "updated_at": time.time()}, key_path=key_path
    )
    max_sp = min(
        int(q_st.get("max_spawns_per_batch") or MAX_SPAWNS_PER_BATCH), MAX_SPAWNS_PER_BATCH
    )
    return q_st, branch, max_sp, None


def _handle_ls_unreachable(
    root: Path,
    q_st: Dict[str, Any],
    spawns: int,
    exc: LSUnreachableError,
    *,
    report_dir: Optional[Path],
    key_path: Optional[Path],
) -> Dict[str, Any]:
    q_st = save_queue_state(
        root,
        {**q_st, "spawn_count": spawns, "updated_at": time.time()},
        key_path=key_path,
    )
    q_st = pause_queue_ls_unreachable(root, reason=str(exc), key_path=key_path)
    rpt = write_morning_report(root, q_st, report_dir=report_dir, extra_notes=str(exc))
    return {
        "status": "PAUSED_LS_UNREACHABLE",
        "queue_state": q_st,
        "report_path": str(rpt),
        "spawns": spawns,
    }


def _apply_worker_outcome(
    root: Path,
    lane: str,
    outcome: str,
    job_retries: int,
    eff_job_root: Path,
    *,
    key_path: Optional[Path],
) -> Tuple[Dict[str, Any], str, str]:
    if outcome == "STOP_QUEUE":
        return stop_queue(root, reason="stop_queue_during_poll", key_path=key_path), "break", ""
    if outcome != "IDLE":
        eff_ret = 0 if outcome == "TIMEOUT" else job_retries
        nxt = advance_queue_lane(root, lane, "failed", max_retries=eff_ret, key_path=key_path)
        return nxt, "continue", ""
    eff_tier = _check_lane_staging_tier(eff_job_root, lane)
    if eff_tier in ("TIER_C", "TIER_REDLINE"):
        paused = pause_queue_tier_c(
            root, reason=f"tier_c_parked:{lane}:{eff_tier}", key_path=key_path
        )
        return paused, "pause_tier_c", eff_tier
    nxt = advance_queue_lane(root, lane, "completed", increment_promotion=True, key_path=key_path)
    return nxt, "ok", ""


def _finalize_mode_b_result(
    root: Path,
    q_st: Dict[str, Any],
    spawns: int,
    *,
    report_dir: Optional[Path],
    key_path: Optional[Path],
) -> Dict[str, Any]:
    rpt = write_morning_report(root, q_st, report_dir=report_dir)
    archived_to: Optional[Path] = None
    if q_st.get("status") in _TERMINAL_STATUSES:
        archived_to = archive_queue_state(root, key_path=key_path)
    return {
        "status": str(q_st.get("status") or "RUNNING"),
        "queue_state": q_st,
        "report_path": str(rpt),
        "archive_path": str(archived_to) if archived_to else "",
        "spawns": spawns,
    }


def _job_max_retries(job: Mapping[str, Any]) -> int:
    raw = job.get("max_retries", 2)
    return 2 if isinstance(raw, bool) else max(0, int(raw))


def run_mode_b_batch(
    repo_root: Path,
    conv_id: str,
    *,
    model: str = "flash",
    project_id: str = "",
    environment_id: str = "",
    poll_interval_s: float = 5.0,
    report_dir: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    key_path: Optional[Path] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
    checkout_branch_fn: Optional[Callable[[Path, str], str]] = None,
) -> Dict[str, Any]:
    """
    Esegue il batch Mode B tramite ConversationService Z0 con guardia anti-fork-bomb e STOP_QUEUE.
    """
    assert_not_night_worker(env)
    root = Path(repo_root).resolve()
    with OrchestratorPidLock(root):
        q_st, branch, max_sp, early = _prepare_mode_b_state(
            root,
            conv_id,
            report_dir=report_dir,
            key_path=key_path,
            checkout_branch_fn=checkout_branch_fn,
        )
        if early is not None:
            return early
        spawns = int(q_st.get("spawn_count") or 0)
        for job in _jobs_for_state(q_st):
            lane = str(job["lane_id"])
            if lane not in (q_st.get("pending_lanes") or ()):
                continue
            if is_stop_queue_requested(root):
                q_st = stop_queue(root, reason="stop_queue_before_spawn", key_path=key_path)
                break
            if spawns >= max_sp:
                break
            eff_job_root, root_err = _resolve_eff_job_root(root, job)
            if root_err is not None:
                q_st = advance_queue_lane(root, lane, "failed", max_retries=0, key_path=key_path)
                continue
            spawns += 1
            try:
                w_cid, init_st = ls_create_conversation_ex(
                    build_night_worker_prompt(q_st["queue_id"], job, branch),
                    title=f"NK Night {q_st['queue_id']}:{lane}",
                    model=model,
                    project_id=project_id,
                    environment_id=environment_id,
                    env=env,
                )
                q_st = _register_spawned_worker_state(
                    root,
                    q_st,
                    w_cid,
                    lane,
                    branch,
                    spawns,
                    conv_id,
                    key_path=key_path,
                    eff_job_root=eff_job_root,
                )
                job_to = int(
                    job.get("job_timeout_s") or q_st.get("job_timeout_s") or DEFAULT_JOB_TIMEOUT_S
                )
                outcome = _poll_worker_until_done(
                    root,
                    w_cid,
                    job_to,
                    poll_interval_s,
                    env=env,
                    sleep_fn=sleep_fn,
                    clock_fn=clock_fn,
                    initial_run_state=init_st,
                )
            except LSUnreachableError as exc:
                return _handle_ls_unreachable(
                    root, q_st, spawns, exc, report_dir=report_dir, key_path=key_path
                )
            q_st, action, tier_lbl = _apply_worker_outcome(
                root, lane, outcome, _job_max_retries(job), eff_job_root, key_path=key_path
            )
            if action == "break":
                break
            if action == "pause_tier_c":
                rpt = write_morning_report(
                    root,
                    q_st,
                    report_dir=report_dir,
                    extra_notes=f"Lane {lane} parked as {tier_lbl}",
                )
                return {
                    "status": "PAUSED_TIER_C",
                    "queue_state": q_st,
                    "report_path": str(rpt),
                    "spawns": spawns,
                }
        return _finalize_mode_b_result(root, q_st, spawns, report_dir=report_dir, key_path=key_path)
