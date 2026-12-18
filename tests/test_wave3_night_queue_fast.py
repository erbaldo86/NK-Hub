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


def test_wp31_env_propagation_keys(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[WP-3.1][CRIT-05] _CLEAN_ENV_KEEP_EXACT isola ANTIGRAVITY_* e propaga NK_NIGHT_* ai worker."""
    from _internal.dast_sandbox_runner import sandbox_fs as sfs
    from _internal.nk_common import isolated_test_runner as itr
    from _internal.nk_sovereign_mcp import git_push_ops as gpo, handlers_exec as he

    ag_set = {"ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN", "ANTIGRAVITY_PROJECT_ID", "ANTIGRAVITY_CONVERSATION_ID"}
    night_set = {"NK_NIGHT_MODE", "NK_NIGHT_WORKER_ROLE", "NK_NIGHT_MAX_CHILD_SPAWNS"}
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "secret_val")
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "secret_val")
    det_env = itr._prepare_detached_env(tmp_path, False)
    sb_env = sfs._build_sanitized_sandbox_env()
    assert ag_set.isdisjoint(he._CLEAN_ENV_KEEP_EXACT) and ag_set.isdisjoint(gpo._GIT_ENV_EXACT)
    assert ag_set.isdisjoint(det_env) and ag_set.isdisjoint(sb_env)
    assert night_set.issubset(he._CLEAN_ENV_KEEP_EXACT)


def test_wp31_win32_lock_order(tmp_path: Path) -> None:
    """[WP-3.1] Ordine lock blocca NK_RepoBatchLock -> NK_QueueLock e rilascia mutex."""
    from _internal.nk_common import nvme_storage_guards as nsg, oracle_lock as ol
    from _internal.win32_2pc_engine.constants import get_repo_batch_mutex_name
    from _internal.win32_2pc_engine.mutex import Win32NamedMutex

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_lock")
    with Win32NamedMutex(get_repo_batch_mutex_name(repo), timeout_ms=2000, is_path=False):
        with pytest.raises(RuntimeError, match="LOCK_ORDER_VIOLATION"):
            ol.save_queue_state(repo, {"queue_id": "q_ord", "conv_id": "cid_ord", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 1.0})
    saved = ol.save_queue_state(repo, {"queue_id": "q_ord", "conv_id": "cid_ord", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 1.0})
    assert saved["status"] == "RUNNING" and not nsg.is_repo_batch_lock_held(repo) and not nsg.is_queue_lock_held(repo)


def test_wp32_queue_v2_schema_pause_resume_and_archive(tmp_path: Path) -> None:
    """[WP-3.2] QueuedJobV2, queue_resume, archive e fix pregate_stop (COMPLETED/FAILED -> False)."""
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_hook_gate import pregate_stop as ps
    from scripts.schemas import AutonomousQueueStateV2, QueuedJobV2

    v2 = AutonomousQueueStateV2(
        queue_id="nq_schema", conv_id="cid_v2", branch="night/nq_schema",
        jobs=(QueuedJobV2(job_id="j1", lane_id="l1", prompt="run test"),), updated_at=10.0,
    )
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_q2")
    sgs.issue_session_grant(repo, "cid_v2", "a" * 64, "b" * 64)
    st = ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_1", "conv_id": "cid_v2", "status": "RUNNING",
        "branch": "night/nq_1", "jobs": [{"job_id": "j1", "lane_id": "l1"}, {"job_id": "j2", "lane_id": "l2"}], "updated_at": 10.0,
    })
    q_env = {"NK_AUTONOMOUS_QUEUE_PATH": str(ol.resolve_queue_path(repo))}
    assert (v2.job_timeout_s, v2.jobs[0].job_timeout_s, st["schema_version"], st["pending_lanes"]) == (900, 900, "v2", ["l1", "l2"])
    assert ps._has_pending_queue_or_deferred("cid_v2", str(tmp_path), q_env, project_root=str(repo)) is True

    ol.pause_queue_tier_c(repo, reason="need_human")
    res_skip = ol.resume_queue(repo, lane_id="l1", skip_lane=True)
    assert (res_skip["status"], res_skip["failed_lanes"], res_skip["pending_lanes"]) == ("RUNNING", ["l1"], ["l2"])
    done = ol.advance_queue_lane(repo, "l2", "completed", auto_archive=True)
    arch_dir = ol.resolve_queue_path(repo).parent / "queue_archives"
    assert (done["status"], ol.resolve_queue_path(repo).exists(), len(list(arch_dir.glob("nq_1_*.json")))) == ("FAILED", False, 1)
    assert ps._has_pending_queue_or_deferred("cid_v2", str(tmp_path), {}, project_root=str(repo)) is False


def test_wp32_queue_completed_and_mcp_init_stop(tmp_path: Path) -> None:
    """[WP-3.2] Clean completion unblocks pregate_stop e MCP dispatch queue_init/queue_stop con 9 tool."""
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_hook_gate import pregate_stop as ps
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_mcp_q")
    sgs.issue_session_grant(repo, "cid_v2", "a" * 64, "b" * 64)
    ol.save_queue_state(repo, {"schema_version": "v2", "queue_id": "nq_clean", "conv_id": "cid_v2", "status": "RUNNING", "branch": "night/nq_clean", "jobs": [{"job_id": "j1", "lane_id": "l1"}], "updated_at": 11.0})
    done_ok = ol.advance_queue_lane(repo, "l1", "completed")
    assert (len(hc.TOOL_DEFINITIONS), done_ok["status"], ps._has_pending_queue_or_deferred("cid_v2", str(tmp_path), {}, project_root=str(repo))) == (9, "COMPLETED", False)
    ol.archive_queue_state(repo)

    mcp_init = hc.dispatch_tool_call("nk_queue_and_handoff", {
        "action": "queue_init", "conv_id": "cid_v2", "queue_id": "nq_mcp", "branch": "night/nq_mcp",
        "jobs": [{"job_id": "j1", "lane_id": "l1"}],
    }, repo)
    mcp_stop = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_stop", "conv_id": "cid_v2", "reason": "halt"}, repo)
    assert (mcp_init["status"], mcp_init["details"]["queue_state"]["schema_version"], mcp_stop["status"], ol.is_stop_queue_requested(repo)) == ("OK", "v2", "OK", True)


def test_wp33_night_queue_mode_ab_success_and_fork_bomb(tmp_path: Path) -> None:
    """[WP-3.3] Mode A->B escalation, LS HTTP 200 Morning Report, anti-fork-bomb e --purge deny."""
    import scripts.nk_night_queue as nnq_cli
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_night_queue import NightForkBombError, assert_not_night_worker, handle_mode_a_step, run_mode_b_batch, select_queue_mode

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_nq")
    (repo / ".git").mkdir(exist_ok=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/night/nq_ok\n", encoding="utf-8")
    assert nnq_cli.main(["--purge", "--root", str(repo)]) == 2

    q_a = ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_ok", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_ok",
        "jobs": [{"job_id": "j1", "lane_id": "l1"}, {"job_id": "j2", "lane_id": "l2"}], "updated_at": 1.0,
    })
    esc = handle_mode_a_step(repo, "cid_nq", q_a, zone="Z2", handoff_fn=lambda _r, _c: {"spawned": True})
    assert (select_queue_mode(q_a, zone="Z0"), select_queue_mode(q_a, zone="Z2"), esc["status"], esc["queue_state"]["mode"]) == ("A", "B", "ESCALATED_A_TO_B", "B")
    ol.resume_queue(repo)
    with pytest.raises(NightForkBombError, match="FORK_BOMB_PREVENTED"):
        assert_not_night_worker({"NK_NIGHT_WORKER_ROLE": "night_worker", "NK_NIGHT_MAX_CHILD_SPAWNS": "0"})

    srv, port, calls = _start_ls_mock_server(status_code=200, poll_idle_after=2)
    res_ok = run_mode_b_batch(
        repo, "cid_nq", poll_interval_s=0.0, report_dir=tmp_path / "reports",
        env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port}", "ANTIGRAVITY_CSRF_TOKEN": "tok_secret_123", "ANTIGRAVITY_PROJECT_ID": "p1"},
        sleep_fn=lambda _s: None,
    )
    srv.shutdown()
    srv.server_close()
    assert (res_ok["status"], res_ok["spawns"], Path(res_ok["report_path"]).is_file(), Path(res_ok["archive_path"]).is_file()) == ("COMPLETED", 2, True, True)
    assert any(c["path"].endswith("/CreateConversation") and c["csrf"] == "tok_secret_123" for c in calls)
    assert "tok_secret_123" not in Path(res_ok["report_path"]).read_text(encoding="utf-8")


def test_wp33_night_queue_http401_stop_pid_lock_tier_c_and_timeout(tmp_path: Path) -> None:
    """[WP-3.3] HTTP 401 -> PAUSED_LS_UNREACHABLE, STOP_QUEUE, OrchestratorPidLock, PAUSED_TIER_C e timeout."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_hook_gate import pregate_fast as pf
    from _internal.nk_night_queue import OrchestratorPidLock, run_mode_b_batch

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_nq_guards")
    ol.save_queue_state(repo, {"schema_version": "v2", "queue_id": "nq_401", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_401", "jobs": [{"job_id": "j1", "lane_id": "l1"}], "updated_at": 2.0})
    srv401, port401, _ = _start_ls_mock_server(status_code=401)
    res_401 = run_mode_b_batch(repo, "cid_nq", report_dir=tmp_path / "reports_401", env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port401}", "ANTIGRAVITY_CSRF_TOKEN": "bad"}, sleep_fn=lambda _s: None)
    srv401.shutdown()
    srv401.server_close()

    ol.write_stop_queue_sentinel(repo, reason="emergency_halt")
    ol.resume_queue(repo)
    assert pf.has_stop_queue_sentinel(str(repo)) is True
    res_stop = run_mode_b_batch(repo, "cid_nq", report_dir=tmp_path / "reports_stop", sleep_fn=lambda _s: None)
    ol.clear_stop_queue_sentinel(repo)

    with OrchestratorPidLock(repo), pytest.raises(RuntimeError, match="ORCHESTRATOR_LOCK_HELD"):
        with OrchestratorPidLock(repo):
            pass

    (repo / ".staging" / "lanes" / "lane_tc" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "lane_tc" / "scripts" / "nk_hook_gate.py").write_text("# tcb\n", encoding="utf-8")
    ol.save_queue_state(repo, {"schema_version": "v2", "queue_id": "nq_tc", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_tc", "jobs": [{"job_id": "j1", "lane_id": "lane_tc"}], "updated_at": 3.0})
    srv_tc, port_tc, _ = _start_ls_mock_server(status_code=200, poll_idle_after=1)
    res_tc = run_mode_b_batch(repo, "cid_nq", report_dir=tmp_path / "reports_tc", env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port_tc}", "ANTIGRAVITY_CSRF_TOKEN": "tok"}, sleep_fn=lambda _s: None)
    srv_tc.shutdown()
    srv_tc.server_close()

    ol.save_queue_state(repo, {"schema_version": "v2", "queue_id": "nq_to", "conv_id": "cid_nq", "status": "RUNNING", "branch": "night/nq_to", "jobs": [{"job_id": "j1", "lane_id": "l_to", "job_timeout_s": 30}], "updated_at": 4.0})
    ticks = iter([0.0, 10.0, 35.0])
    srv_to, port_to, _ = _start_ls_mock_server(status_code=200, poll_idle_after=99)
    res_to = run_mode_b_batch(repo, "cid_nq", report_dir=tmp_path / "reports_to", env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port_to}", "ANTIGRAVITY_CSRF_TOKEN": "tok"}, sleep_fn=lambda _s: None, clock_fn=lambda: next(ticks, 40.0))
    srv_to.shutdown()
    srv_to.server_close()
    assert (res_401["status"], res_stop["status"], res_tc["status"], res_to["status"]) == ("PAUSED_LS_UNREACHABLE", "STOPPED", "PAUSED_TIER_C", "FAILED")


def test_wp31_best_effort_flush_raises_lock_order_violation(tmp_path: Path) -> None:
    """[HIGH-06] _best_effort_flush_deferred_z2 non inghiotte LOCK_ORDER_VIOLATION sotto NK_RepoBatchLock."""
    from _internal.win32_2pc_engine import commit_train_orchestrator as cto
    from _internal.win32_2pc_engine.constants import get_repo_batch_mutex_name
    from _internal.win32_2pc_engine.mutex import Win32NamedMutex

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_h06")
    with Win32NamedMutex(get_repo_batch_mutex_name(repo), timeout_ms=2000, is_path=False):
        with pytest.raises(RuntimeError, match="LOCK_ORDER_VIOLATION"):
            cto._best_effort_flush_deferred_z2(repo)
    assert cto._best_effort_flush_deferred_z2(repo) is False


def test_wr2_crit06_ssrf_loopback_parser_matrix() -> None:
    """[CRIT-06] Parser loopback strict su nk_night_queue e nk_janitor blocca userinfo/SSRF e supporta [::1]/https."""
    from _internal.nk_common.ls_url import build_loopback_ls_base_url, parse_loopback_ls_url
    from _internal.nk_janitor import _validate_loopback_ls as jan_val
    from _internal.nk_night_queue import LSUnreachableError, _read_ls_credentials

    assert parse_loopback_ls_url("127.0.0.1:54321") == ("http", "127.0.0.1", 54321)
    assert parse_loopback_ls_url("https://localhost:54321/") == ("https", "localhost", 54321)
    assert parse_loopback_ls_url("http://[::1]:54321") == ("http", "[::1]", 54321)
    assert jan_val("http://[::1]:54321") == "http://[::1]:54321"
    for bad in (
        "127.0.0.1:x@attacker.example",
        "localhost:53604@evil.com",
        "http://127.0.0.1:54321/steal",
        "http://127.0.0.1:54321?x=1",
        "ftp://127.0.0.1:21",
        "127.0.0.1:0",
        "127.0.0.1:70000",
        "evil.example:8080",
    ):
        with pytest.raises(ValueError):
            build_loopback_ls_base_url(bad)
        with pytest.raises(ValueError):
            jan_val(bad)
        with pytest.raises(LSUnreachableError):
            _read_ls_credentials({"ANTIGRAVITY_LS_ADDRESS": bad, "ANTIGRAVITY_CSRF_TOKEN": "tok"})


def test_wr2_crit07_mode_b_worker_registry_and_z2(
    tmp_path: Path, isolated_ex06_root: Path,
) -> None:
    """[CRIT-07][HIGH-11] Mode A->B Z2 CLI escalation e worker_cids HMAC senza env worker."""
    import scripts.nk_night_queue as nnq_cli
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_night_queue import authorize_overnight_grant, run_mode_b_batch

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_wr2")
    (repo / ".git").mkdir(exist_ok=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/night/nq_wr2\n", encoding="utf-8")

    gr_ov = authorize_overnight_grant(repo, "cid_host_wr2")
    assert (gr_ov["allowed_tier"], gr_ov["ttl_sec"]) == ("TIER_B_OVERNIGHT", 50400)

    assert nnq_cli.main([
        "--init", "--root", str(repo), "--queue-id", "nq_esc", "--conv-id", "cid_host_wr2",
        "--jobs-json", json.dumps([{"job_id": "j1", "lane_id": "l1"}]),
    ]) == 0
    assert nnq_cli.main(["--run", "--root", str(repo), "--conv-id", "cid_host_wr2", "--zone", "Z2", "--json"]) == 0
    esc_st = ol.load_queue_state(repo, "cid_host_wr2")
    assert esc_st is not None and (esc_st["mode"], esc_st["status"]) == ("B", "PAUSED_COMPACT")
    ol.resume_queue(repo)

    srv, port, _calls = _start_ls_mock_server(status_code=200, poll_idle_after=2)
    try:
        res_ok = run_mode_b_batch(
            repo, "cid_host_wr2", poll_interval_s=0.0, report_dir=tmp_path / "rpts",
            env={"ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port}", "ANTIGRAVITY_CSRF_TOKEN": "tok_w2", "ANTIGRAVITY_PROJECT_ID": "p2"},
            sleep_fn=lambda _s: None,
        )
    finally:
        srv.shutdown()
        srv.server_close()

    q_after = res_ok["queue_state"]
    assert (res_ok["status"], res_ok["spawns"], q_after["night_mode_active"]) == ("COMPLETED", 1, True)
    assert "_nq_esc.md" in Path(res_ok["report_path"]).name and len(q_after["worker_cids"]) == 1


def test_wr2_crit07_worker_resolve_and_queue_clear_stop(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[CRIT-07][HIGH-13] Schema SessionAuthGrantV1, resolve_night_context HMAC e queue_clear_stop."""
    from schemas.nk_ipc_contracts import SessionAuthGrantV1
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_hook_gate import night_policy as np

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_clr")
    raw_gr = sgs.issue_session_grant(repo, "cid_host_c", "a" * 64, "b" * 64, allowed_tier="TIER_B_OVERNIGHT", ttl_sec=50400, max_promotions=50)
    gr_v1 = SessionAuthGrantV1.model_validate(raw_gr)
    assert (gr_v1.allowed_tier, gr_v1.ttl_sec) == ("TIER_B_OVERNIGHT", 50400)

    ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_w", "conv_id": "cid_host_c", "status": "RUNNING",
        "mode": "B", "night_mode_active": True, "worker_cids": {"cid_w1": {"job_id": "j1"}},
        "pending_lanes": ["l1"], "updated_at": 1.0,
    })
    assert np.resolve_night_context(repo, "cid_w1", env={})[:2] == (True, True)
    ol.write_stop_queue_sentinel(repo, reason="test_halt")
    assert (ol.is_stop_queue_requested(repo), sgs.verify_session_grant(repo, "cid_host_c")["valid"]) == (True, True)


def test_wr2_high13_mcp_queue_clear_stop(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[HIGH-13] MCP dispatch queue_clear_stop rimuove STOP_QUEUE in sicurezza."""
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_mcp_clr")
    sgs.issue_session_grant(repo, "cid_host_c", "a" * 64, "b" * 64)
    ol.write_stop_queue_sentinel(repo, reason="test_halt")
    clr = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_clear_stop", "conv_id": "cid_host_c"}, repo)
    assert (clr["status"], clr["details"]["queue_state"]["cleared"], ol.is_stop_queue_requested(repo)) == ("OK", True, False)


def test_wr2_high03_night_bypasses(
    tmp_path: Path, isolated_ex06_root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[HIGH-03] Chiude bypass hard-deny notturni su write_gate e cli_dispatch --shadow."""
    from argparse import Namespace
    from _internal.nk_hook_gate import cli_dispatch as cd, write_gate as wg

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_h03")
    monkeypatch.setenv("NK_NIGHT_MODE", "1")
    monkeypatch.setenv("NK_NIGHT_WORKER_ROLE", "night_worker")

    for bad_cmd in ("git -C . checkout main", "git.exe reset --hard", 'python scripts/nk_janitor.py "--purge"', 'powershell -c "python scripts/nk_janitor.py --purge"', "git checkout m`ain"):
        d_wg = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": bad_cmd}}, project_root=repo, conv_id="cid_h03")
        assert (d_wg["decision"], d_wg.get("hard_deny")) == ("deny", True)

    ns_sh = Namespace(shadow=True, target="", command="", content="", project_root=str(repo), native_contract=True, event="PreToolUse")
    sh_mcp = cd._check_shadow_hard_deny_override(ns_sh, {"tool_name": "mcp_nk-sovereign-mcp_nk_git_push", "tool_input": {}}, "cid_h03")
    sh_onl = cd._check_shadow_hard_deny_override(ns_sh, {"tool_name": "write_file", "tool_input": {"Path": r"C:\Antigravity\NK Proget\Online\App\a.py"}}, "cid_h03")
    assert (sh_mcp["decision"], sh_onl["decision"]) == ("deny", "deny")


def test_wr2_high03_git_push_night_worker_denial(
    tmp_path: Path, isolated_ex06_root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[HIGH-03] git_push_ops onora env kwarg e NK_NIGHT_WORKER_ROLE senza NK_NIGHT_MODE."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp.git_push_ops import execute_nk_git_push

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_gpo")
    sgs.issue_session_grant(repo, "cid_gpo_w", "a" * 64, "b" * 64, allowed_tier="TIER_ALL")
    monkeypatch.delenv("NK_NIGHT_MODE", raising=False)
    monkeypatch.delenv("NK_NIGHT_WORKER_ROLE", raising=False)
    gpo_den = execute_nk_git_push({"remote": "origin", "branch": "night/q1", "dry_run": True}, repo, "cid_gpo_w", env={"NK_NIGHT_WORKER_ROLE": "night_worker"})
    assert gpo_den["reason"] == "GIT_PUSH_TIER_B_OVERNIGHT_DENIED"


def test_wr2_high12_stop_hook_and_janitor_night_purge(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[HIGH-03][HIGH-12] Stop state machine Mode B/STOPPED/workspacePaths e purge_quarantine notturno."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_hook_gate import json_io as jio, pregate_stop as ps
    import nk_hook_gate as hg
    import _internal.nk_janitor as jan

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_h12")
    jan_den, jan_rc = jan.purge_quarantine(tmp_path / "q_none", confirm=True, env={"NK_NIGHT_WORKER_ROLE": "night_worker"})
    assert (jan_rc, jan_den["reason_code"]) == (2, "NIGHT_PURGE_DENIED")

    qd = tmp_path / "qd_test"
    qd.mkdir()
    (qd / "MORNING_REPORT_20261218_q1.md").write_text("# ok", encoding="utf-8")
    (qd / "active_queue.json").write_text(json.dumps({"status": "STOPPED"}), encoding="utf-8")
    assert (hg._inline_qdir_busy(str(qd), "cid_h03"), ps._dir_has_any_entry(str(qd), "cid_h03")) == (False, False)
    assert ps._eff_stop_proj_root({"workspacePaths": [str(repo)]}, None) == str(repo)

    ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_cap", "conv_id": "cid_gpo_w", "status": "RUNNING",
        "mode": "B", "branch": "night/nq_cap", "spawn_count": 10, "max_spawns_per_batch": 10,
        "jobs": [{"job_id": "j1", "lane_id": "l1"}], "updated_at": 1.0,
    })
    assert jio._eval_autonomous_queue_continuation(repo, "cid_gpo_w", tmp_path, lambda _p: {}) is None


def test_w55_night_branch_auto_checkout_and_rsi_circuit_open(tmp_path: Path) -> None:
    """[Wave-R5.5] Mode B verifica/checkout branch night/* e audit stato worker registration."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_night_queue import _ensure_night_branch_ready, run_mode_b_batch

    repo_syn = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_syn")
    (repo_syn / ".git").mkdir(exist_ok=True)
    (repo_syn / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    ol.save_queue_state(repo_syn, {"schema_version": "v2", "queue_id": "nq_syn", "conv_id": "cid_syn", "status": "RUNNING", "branch": "night/nq_syn", "jobs": [], "updated_at": 1.0})
    with pytest.raises(RuntimeError, match="night/"):
        run_mode_b_batch(repo_syn, "cid_syn", report_dir=tmp_path / "r_syn")

    repo_git = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_git")
    (repo_git / ".git" / "objects").mkdir(parents=True, exist_ok=True)
    (repo_git / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    checked: List[str] = []
    _ensure_night_branch_ready(repo_git, "night/nq_real", checkout_fn=lambda _r, br: checked.append(br) or br)
    assert checked == ["night/nq_real"]
