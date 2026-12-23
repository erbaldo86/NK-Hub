#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orchestratore Night-Shift Queue Mode A/B Z0, capsula EX-06 e Option A Bridge per NK Hub.
Modulo: scripts/nk_night_queue.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

__nk_domain__ = "DOM-01"

_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = (
    os.path.join(_GD, "scripts")
    if os.path.basename(_PD) == ".staging"
    else (os.path.join(os.path.dirname(_GD), "scripts") if os.path.basename(_GD) == "lanes" else _SD)
)
for _cand in (_PROD_SD, _SD):
    if _cand and _cand not in sys.path and os.path.isdir(_cand):
        sys.path.insert(0, _cand)

from _internal.nk_common.oracle_lock import (  # noqa: E402
    archive_queue_state,
    clear_stop_queue_sentinel,
    is_stop_queue_requested,
    load_queue_state,
    read_queue_status,
    resume_queue,
    save_queue_state,
    stop_queue,
)
from _internal.nk_night_queue import (  # noqa: E402
    DEFAULT_JOB_TIMEOUT_S,
    MAX_SPAWNS_PER_BATCH,
    MODE_A_MAX_JOBS,
    LSUnreachableError,
    NightForkBombError,
    assert_not_night_worker,
    authorize_overnight_grant,
    ensure_night_branch_checkout,
    handle_mode_a_step,
    issue_ap_capsule_lease,
    revoke_ap_capsule_lease,
    rotate_autopilot_window,
    run_mode_b_batch,
    select_queue_mode,
    write_morning_report,
)


def _emit(payload: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=True))
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


def _load_jobs_arg(raw_jobs: str) -> List[Dict[str, Any]]:
    txt = Path(raw_jobs).read_text(encoding="utf-8-sig") if Path(raw_jobs).is_file() else raw_jobs
    parsed = json.loads(txt)
    if not isinstance(parsed, list):
        raise ValueError("--jobs-json deve essere una lista JSON")
    return [dict(item) for item in parsed]


def _read_stdin_json_obj() -> Dict[str, Any]:
    raw = sys.stdin.read().strip()
    if not raw:
        raise ValueError("Payload JSON obbligatorio su stdin")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Il payload su stdin deve essere un oggetto JSON")
    return parsed


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="NK Night-Shift Queue Orchestrator (Mode A/B Z0)", allow_abbrev=False)
    p.add_argument("--root", type=str, default=".", help="Repository root")
    p.add_argument("--status", action="store_true", help="Read queue status")
    p.add_argument("--init", action="store_true", help="Initialize QueuedJobV2 queue")
    p.add_argument("--run", action="store_true", help="Execute Mode A/B queue orchestration")
    p.add_argument("--resume", action="store_true", help="Resume paused queue")
    p.add_argument("--stop", action="store_true", help="Write STOP_QUEUE sentinel and halt queue")
    p.add_argument("--clear-stop", action="store_true", help="Remove STOP_QUEUE sentinel")
    p.add_argument("--authorize-overnight", action="store_true", help="Issue TIER_B_OVERNIGHT grant for session")
    p.add_argument("--checkout-night-branch", action="store_true", help="Checkout night/<queue_id> branch")
    p.add_argument("--archive", action="store_true", help="Archive terminal queue to queue_archives/")
    p.add_argument("--report", action="store_true", help="Write MORNING_REPORT_<YYYYMMDD>_<queue_id>.md")
    p.add_argument("--ap-issue-capsule-lease", action="store_true", help="Issue EX-06 HMAC capsule lease from stdin JSON")
    p.add_argument("--ap-revoke-capsule-lease", action="store_true", help="Revoke EX-06 capsule lease and .bound from stdin JSON")
    p.add_argument("--ap-rotate-window", action="store_true", help="Rotate Autopilot window (Option A Bridge)")
    p.add_argument("--handoff-json", type=str, default="", help="Path to window_handoff or run_summary JSON")
    p.add_argument("--queue-id", type=str, default="")
    p.add_argument("--conv-id", type=str, default="")
    p.add_argument("--project-id", type=str, default="")
    p.add_argument("--environment-id", type=str, default="")
    p.add_argument("--jobs-json", type=str, default="[]")
    p.add_argument("--branch", type=str, default="")
    p.add_argument("--job-timeout-s", type=int, default=DEFAULT_JOB_TIMEOUT_S)
    p.add_argument("--mode", type=str, default="AUTO", choices=("A", "B", "AUTO"))
    p.add_argument("--model", type=str, default="flash")
    p.add_argument("--zone", type=str, default="Z0")
    p.add_argument("--poll-interval-s", type=float, default=5.0)
    p.add_argument("--lane-id", type=str, default="")
    p.add_argument("--skip-lane", action="store_true")
    p.add_argument("--reason", type=str, default="")
    p.add_argument("--report-dir", type=str, default="")
    p.add_argument("--json", action="store_true")
    return p


def _handle_init(args: argparse.Namespace, repo_root: Path, conv_id: str) -> Dict[str, Any]:
    jobs = _load_jobs_arg(args.jobs_json)
    qid = args.queue_id.strip() or f"nq_{int(time.time())}"
    branch = args.branch.strip() or f"night/{qid}"
    state = {
        "schema_version": "v2",
        "queue_id": qid,
        "conv_id": conv_id,
        "active_wave": "NIGHT",
        "status": "RUNNING",
        "mode": args.mode,
        "branch": branch,
        "job_timeout_s": int(args.job_timeout_s),
        "max_spawns_per_batch": MAX_SPAWNS_PER_BATCH,
        "jobs": jobs,
        "updated_at": time.time(),
    }
    saved = save_queue_state(repo_root, state)
    return {"status": "OK", "action": "init", "queue_state": saved}


def _handle_run(args: argparse.Namespace, repo_root: Path, conv_id: str) -> Dict[str, Any]:
    assert_not_night_worker()
    q_st = load_queue_state(repo_root, conv_id or None)
    if q_st is None:
        return {"status": "ERROR", "reason": "queue_missing"}
    zone_u = str(args.zone or "Z0").strip().upper()
    cfg_mode = str(q_st.get("mode") or "AUTO").strip().upper()
    pending = q_st.get("pending_lanes") or ()
    eff_cid = conv_id or q_st["conv_id"]
    if cfg_mode != "B" and len(pending) <= MODE_A_MAX_JOBS:
        return handle_mode_a_step(repo_root, eff_cid, q_st, zone=zone_u)
    eff_mode = select_queue_mode(q_st, zone=zone_u)
    if eff_mode == "A":
        return handle_mode_a_step(repo_root, eff_cid, q_st, zone=zone_u)
    r_dir = Path(args.report_dir) if args.report_dir.strip() else None
    return run_mode_b_batch(
        repo_root, eff_cid, model=args.model, project_id=args.project_id, environment_id=args.environment_id,
        poll_interval_s=args.poll_interval_s, report_dir=r_dir,
    )


def _resolve_env_cid() -> str:
    return os.environ.get("NK_CONVERSATION_ID", "").strip() or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()


def _dispatch_ap_cli(args: argparse.Namespace, repo_root: Path, env_cid: str) -> Optional[Dict[str, Any]]:
    cli_cid = args.conv_id.strip()
    if args.ap_issue_capsule_lease:
        pay = _read_stdin_json_obj()
        p_cid = str(pay.get("parent_cid") or "").strip()
        if env_cid and p_cid and p_cid != env_cid:
            return {"status": "DENIED", "passed": False, "reason_code": "CAPSULE_LEASE_CID_MISMATCH", "reason": "parent_cid mismatch with environment conversation id"}
        return issue_ap_capsule_lease(repo_root, pay)
    if args.ap_revoke_capsule_lease:
        pay = _read_stdin_json_obj()
        p_cid = str(pay.get("parent_cid") or "").strip()
        if env_cid and p_cid and p_cid != env_cid:
            return {"status": "DENIED", "passed": False, "reason_code": "CAPSULE_LEASE_CID_MISMATCH", "reason": "parent_cid mismatch with environment conversation id"}
        if env_cid and not p_cid:
            pay["parent_cid"] = env_cid
        return revoke_ap_capsule_lease(pay)
    if args.ap_rotate_window:
        if env_cid and cli_cid and cli_cid != env_cid:
            return {"status": "DENIED", "passed": False, "reason_code": "ROTATE_WINDOW_CID_MISMATCH", "reason": "--conv-id mismatch with environment conversation id"}
        if not args.handoff_json.strip():
            raise ValueError("--handoff-json obbligatorio per --ap-rotate-window")
        return rotate_autopilot_window(
            repo_root, env_cid or cli_cid, Path(args.handoff_json.strip()),
            project_id=args.project_id, environment_id=args.environment_id,
        )
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point CLI fail-closed per Night-Shift Queue."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if any(tok == "--purge" or tok.startswith("--purge=") for tok in raw_argv):
        _emit({"status": "DENIED", "reason_code": "NIGHT_PURGE_FORBIDDEN", "reason": "--purge is forbidden in night orchestrator"}, True)
        return 2
    args = _build_parser().parse_args(raw_argv)
    repo_root = Path(args.root).resolve()
    env_cid = _resolve_env_cid()
    conv_id = env_cid or args.conv_id.strip()
    try:
        if (ap_res := _dispatch_ap_cli(args, repo_root, env_cid)) is not None:
            res = ap_res
        elif args.stop:
            res = {"status": "STOPPED", "queue_state": stop_queue(repo_root, reason=args.reason or "cli_stop")}
        elif args.clear_stop:
            res = {"status": "OK", "cleared": clear_stop_queue_sentinel(repo_root)}
        elif args.authorize_overnight:
            if not conv_id:
                raise ValueError("--conv-id obbligatorio per --authorize-overnight")
            res = {"status": "OK", "grant": authorize_overnight_grant(repo_root, conv_id)}
        elif args.checkout_night_branch:
            q_st = load_queue_state(repo_root, conv_id or None)
            target_br = args.branch.strip() or (q_st.get("branch") if q_st else "") or (f"night/{args.queue_id.strip()}" if args.queue_id.strip() else "")
            res = {"status": "OK", "branch": ensure_night_branch_checkout(repo_root, target_br)}
        elif args.init:
            res = _handle_init(args, repo_root, conv_id)
        elif args.resume:
            res = {"status": "OK", "queue_state": resume_queue(repo_root, lane_id=args.lane_id or None, skip_lane=args.skip_lane)}
        elif args.archive:
            ap = archive_queue_state(repo_root)
            res = {"status": "OK", "archived": ap is not None, "archive_path": str(ap) if ap else ""}
        elif args.report:
            st = load_queue_state(repo_root, conv_id or None) or {"queue_id": args.queue_id or "none", "status": "IDLE"}
            r_dir = Path(args.report_dir) if args.report_dir.strip() else None
            res = {"status": "OK", "report_path": str(write_morning_report(repo_root, st, report_dir=r_dir))}
        elif args.run:
            res = _handle_run(args, repo_root, conv_id)
        else:
            st = read_queue_status(repo_root, conv_id or None)
            st["stop_queue_requested"] = is_stop_queue_requested(repo_root)
            res = {"status": "OK", "queue_status": st}
        _emit(res, args.json)
        return 0 if res.get("status") not in ("ERROR", "DENIED") else 1
    except (NightForkBombError, LSUnreachableError, PermissionError, ValueError, OSError, RuntimeError) as exc:
        _emit({"status": "ERROR", "error": str(exc)}, True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
