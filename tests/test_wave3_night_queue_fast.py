# -*- coding: utf-8 -*-
"""Test L1 Wave 3 (WP-3.1..3.3): Queue V2, Lock Order, Stop-Hook, LS Mock HTTP, Anti-Fork-Bomb e STOP_QUEUE."""

from __future__ import annotations

import http.server
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.fakes.sovereign_fakes import FakeWorkspaceBuilder

pytestmark = [pytest.mark.fast, pytest.mark.grid_g3]


def _start_ls_mock_server(*, status_code: int = 200, poll_idle_after: int = 2) -> tuple[http.server.ThreadingHTTPServer, int, List[Dict[str, Any]]]:
    calls: List[Dict[str, Any]] = []
    get_counts: Dict[str, int] = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            calls.append({"path": self.path, "csrf": self.headers.get("x-antigravity-csrf-token"), "body": body})
            if status_code != 200:
                self.send_response(status_code)
                self.end_headers()
                self.wfile.write(b'{"error":"unauthorized"}')
                return
            if self.path.endswith("/CreateConversation"):
                cid = f"worker_{len(calls)}"
                get_counts[cid] = 0
                out = {"conversation": {"id": cid, "state": {"runState": "RUN_STATE_RUNNING"}}}
            elif self.path.endswith("/GetConversation"):
                cid = str(body.get("conversationId") or "")
                get_counts[cid] = get_counts.get(cid, 0) + 1
                state = "RUN_STATE_IDLE" if get_counts[cid] >= poll_idle_after else "RUN_STATE_RUNNING"
                out = {"conversation": {"id": cid, "state": {"runState": state}}}
            else:
                out = {}
            raw = json.dumps(out).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(raw)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, int(srv.server_address[1]), calls


def test_wp31_env_propagation_and_win32_lock_order(tmp_path: Path) -> None:
    """[WP-3.1] _CLEAN_ENV_KEEP_EXACT propaga ANTIGRAVITY_* (non in git push) e blocca NK_RepoBatchLock -> NK_QueueLock."""
    from _internal.nk_common import nvme_storage_guards as nsg, oracle_lock as ol
    from _internal.nk_sovereign_mcp import git_push_ops as gpo, handlers_exec as he
    from _internal.win32_2pc_engine.constants import get_repo_batch_mutex_name
    from _internal.win32_2pc_engine.mutex import Win32NamedMutex

    for k in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN", "ANTIGRAVITY_PROJECT_ID", "ANTIGRAVITY_CONVERSATION_ID"):
        assert k in he._CLEAN_ENV_KEEP_EXACT
        assert k not in gpo._GIT_ENV_EXACT

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_lock")
    with Win32NamedMutex(get_repo_batch_mutex_name(repo), timeout_ms=2000, is_path=False):
        with pytest.raises(RuntimeError, match="LOCK_ORDER_VIOLATION"):
            ol.save_queue_state(repo, {"queue_id": "q_ord", "conv_id": "cid_ord", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 1.0})
    saved = ol.save_queue_state(repo, {"queue_id": "q_ord", "conv_id": "cid_ord", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 1.0})
    assert saved["status"] == "RUNNING"
    assert not nsg.is_repo_batch_lock_held(repo) and not nsg.is_queue_lock_held(repo)


def test_wp32_queue_v2_resume_archive_mcp_and_stop_hook(tmp_path: Path) -> None:
    """[WP-3.2] QueuedJobV2, queue_resume, STOP_QUEUE, queue_archives/ e fix pregate_stop (COMPLETED/FAILED -> False)."""
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_hook_gate import pregate_stop as ps
    from _internal.nk_sovereign_mcp import handlers_core as hc
    from scripts.schemas import AutonomousQueueStateV2, QueuedJobV2

    assert len(hc.TOOL_DEFINITIONS) == 9
    v2 = AutonomousQueueStateV2(
        queue_id="nq_schema", conv_id="cid_v2", branch="night/nq_schema",
        jobs=(QueuedJobV2(job_id="j1", lane_id="l1", prompt="run test"),), updated_at=10.0,
    )
    assert v2.job_timeout_s == 900 and v2.jobs[0].job_timeout_s == 900

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_q2")
    sgs.issue_session_grant(repo, "cid_v2", "a" * 64, "b" * 64)
    st = ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_1", "conv_id": "cid_v2", "status": "RUNNING",
        "branch": "night/nq_1", "jobs": [{"job_id": "j1", "lane_id": "l1"}, {"job_id": "j2", "lane_id": "l2"}], "updated_at": 10.0,
    })
    assert st["schema_version"] == "v2" and st["pending_lanes"] == ["l1", "l2"]
    assert ps._has_pending_queue_or_deferred("cid_v2", str(tmp_path), {"NK_AUTONOMOUS_QUEUE_PATH": str(ol.resolve_queue_path(repo))}, project_root=str(repo)) is True

    ol.pause_queue_tier_c(repo, reason="need_human")
    assert ps._has_pending_queue_or_deferred("cid_v2", str(tmp_path), {"NK_AUTONOMOUS_QUEUE_PATH": str(ol.resolve_queue_path(repo))}, project_root=str(repo)) is False
    res_skip = ol.resume_queue(repo, lane_id="l1", skip_lane=True)
    assert res_skip["status"] == "RUNNING" and res_skip["failed_lanes"] == ["l1"] and res_skip["pending_lanes"] == ["l2"]

    done = ol.advance_queue_lane(repo, "l2", "completed", auto_archive=True)
    assert done["status"] == "FAILED"
    assert not ol.resolve_queue_path(repo).exists()
    arch_dir = ol.resolve_queue_path(repo).parent / "queue_archives"
    assert len(list(arch_dir.glob("nq_1_*.json"))) == 1
    assert ps._has_pending_queue_or_deferred("cid_v2", str(tmp_path), {}, project_root=str(repo)) is False

    # Clean completion -> COMPLETED and unblocks pregate_stop
    ol.save_queue_state(repo, {"schema_version": "v2", "queue_id": "nq_clean", "conv_id": "cid_v2", "status": "RUNNING", "branch": "night/nq_clean", "jobs": [{"job_id": "j1", "lane_id": "l1"}], "updated_at": 11.0})
    done_ok = ol.advance_queue_lane(repo, "l1", "completed")
    assert done_ok["status"] == "COMPLETED"
    assert ps._has_pending_queue_or_deferred("cid_v2", str(tmp_path), {}, project_root=str(repo)) is False
    ol.archive_queue_state(repo)

    mcp_init = hc.dispatch_tool_call("nk_queue_and_handoff", {
        "action": "queue_init", "conv_id": "cid_v2", "queue_id": "nq_mcp", "branch": "night/nq_mcp",
        "jobs": [{"job_id": "j1", "lane_id": "l1"}],
    }, repo)
    assert mcp_init["status"] == "OK" and mcp_init["details"]["queue_state"]["schema_version"] == "v2"
    mcp_stop = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_stop", "conv_id": "cid_v2", "reason": "halt"}, repo)
    assert mcp_stop["status"] == "OK" and ol.is_stop_queue_requested(repo) is True


def test_wp33_night_queue_mode_ab_ls_http_stop_and_fork_bomb(tmp_path: Path) -> None:
    """[WP-3.3] Mode A->B escalation, LS HTTP 200/401/timeout, anti-fork-bomb, STOP_QUEUE, Morning Report e --purge deny."""
    import scripts.nk_night_queue as nnq_cli
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_hook_gate import pregate_fast as pf
    from _internal.nk_night_queue import (
        NightForkBombError,
        assert_not_night_worker,
        handle_mode_a_step,
        run_mode_b_batch,
        select_queue_mode,
    )

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_nq")
    (repo / ".git").mkdir(exist_ok=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/night/nq_ok\n", encoding="utf-8")
    assert nnq_cli.main(["--purge", "--root", str(repo)]) == 2

    q_a = ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_ok", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_ok",
        "jobs": [{"job_id": "j1", "lane_id": "l1"}, {"job_id": "j2", "lane_id": "l2"}], "updated_at": 1.0,
    })
    assert select_queue_mode(q_a, zone="Z0") == "A"
    assert select_queue_mode(q_a, zone="Z2") == "B"
    esc = handle_mode_a_step(repo, "cid_nq", q_a, zone="Z2", handoff_fn=lambda _r, _c: {"spawned": True})
    assert esc["status"] == "ESCALATED_A_TO_B" and esc["stop_decision"] == "allow" and esc["queue_state"]["mode"] == "B"
    ol.resume_queue(repo)

    with pytest.raises(NightForkBombError, match="FORK_BOMB_PREVENTED"):
        assert_not_night_worker({"NK_NIGHT_WORKER_ROLE": "night_worker", "NK_NIGHT_MAX_CHILD_SPAWNS": "0"})

    srv, port, calls = _start_ls_mock_server(status_code=200, poll_idle_after=2)
    try:
        res_ok = run_mode_b_batch(
            repo, "cid_nq", poll_interval_s=0.0, report_dir=tmp_path / "reports",
            env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port}", "ANTIGRAVITY_CSRF_TOKEN": "tok_secret_123", "ANTIGRAVITY_PROJECT_ID": "p1"},
            sleep_fn=lambda _s: None,
        )
    finally:
        srv.shutdown()
        srv.server_close()

    assert res_ok["status"] == "COMPLETED" and res_ok["spawns"] == 2
    assert Path(res_ok["report_path"]).is_file() and Path(res_ok["archive_path"]).is_file()
    assert any(c["path"].endswith("/CreateConversation") and c["csrf"] == "tok_secret_123" for c in calls)
    assert "tok_secret_123" not in Path(res_ok["report_path"]).read_text(encoding="utf-8")

    # Test HTTP 401 -> PAUSED_LS_UNREACHABLE
    ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_401", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_401",
        "jobs": [{"job_id": "j1", "lane_id": "l1"}], "updated_at": 2.0,
    })
    srv401, port401, _ = _start_ls_mock_server(status_code=401)
    try:
        res_401 = run_mode_b_batch(
            repo, "cid_nq", report_dir=tmp_path / "reports_401",
            env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port401}", "ANTIGRAVITY_CSRF_TOKEN": "bad"},
            sleep_fn=lambda _s: None,
        )
    finally:
        srv401.shutdown()
        srv401.server_close()
    assert res_401["status"] == "PAUSED_LS_UNREACHABLE"

    # Test STOP_QUEUE inside pregate_fast and Mode B halt
    ol.write_stop_queue_sentinel(repo, reason="emergency_halt")
    assert pf.has_stop_queue_sentinel(str(repo)) is True
    ol.resume_queue(repo)
    res_stop = run_mode_b_batch(repo, "cid_nq", report_dir=tmp_path / "reports_stop", sleep_fn=lambda _s: None)
    assert res_stop["status"] == "STOPPED"
    ol.clear_stop_queue_sentinel(repo)

    # Test OrchestratorPidLock duplicate guard + TIER_C park in staging + job timeout
    from _internal.nk_night_queue import OrchestratorPidLock

    with OrchestratorPidLock(repo):
        with pytest.raises(RuntimeError, match="ORCHESTRATOR_LOCK_HELD"):
            with OrchestratorPidLock(repo):
                pass

    (repo / ".staging" / "lanes" / "lane_tc" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "lane_tc" / "scripts" / "nk_hook_gate.py").write_text("# tcb\n", encoding="utf-8")
    ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_tc", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_tc",
        "jobs": [{"job_id": "j1", "lane_id": "lane_tc"}], "updated_at": 3.0,
    })
    srv_tc, port_tc, _ = _start_ls_mock_server(status_code=200, poll_idle_after=1)
    try:
        res_tc = run_mode_b_batch(
            repo, "cid_nq", report_dir=tmp_path / "reports_tc",
            env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port_tc}", "ANTIGRAVITY_CSRF_TOKEN": "tok"},
            sleep_fn=lambda _s: None,
        )
    finally:
        srv_tc.shutdown()
        srv_tc.server_close()
    assert res_tc["status"] == "PAUSED_TIER_C"

    # Test job timeout -> FAILED
    ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_to", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_to",
        "jobs": [{"job_id": "j1", "lane_id": "l_to", "job_timeout_s": 30}], "updated_at": 4.0,
    })
    ticks = iter([0.0, 10.0, 35.0])
    srv_to, port_to, _ = _start_ls_mock_server(status_code=200, poll_idle_after=99)
    try:
        res_to = run_mode_b_batch(
            repo, "cid_nq", report_dir=tmp_path / "reports_to",
            env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port_to}", "ANTIGRAVITY_CSRF_TOKEN": "tok"},
            sleep_fn=lambda _s: None, clock_fn=lambda: next(ticks, 40.0),
        )
    finally:
        srv_to.shutdown()
        srv_to.server_close()
    assert res_to["status"] == "FAILED"
