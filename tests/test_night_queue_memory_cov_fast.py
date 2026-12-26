# -*- coding: utf-8 -*-
"""Fast branch coverage tests for nk_night_queue and memory_3tier_engine."""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.conftest import call_script_main_captured
import _internal.memory_3tier_engine as mem_pkg
import _internal.nk_night_queue as nnq
from _internal.memory_3tier_engine import engine_core as ec
from _internal.memory_3tier_engine import storage_and_capsule as sc
from _internal.nk_common.night_queue_store import write_stop_queue_sentinel
from _internal.nk_common.oracle_lock import save_queue_state
from _internal.nk_night_queue import locks_and_reports as lr

pytestmark = pytest.mark.fast


@pytest.fixture(autouse=True)
def _isolate_nq_and_mem_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(la / "active_queue.json"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(la / "autonomous_queue.key"))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(la / "session_grant_hmac.key"))
    monkeypatch.setenv("NK_MEMORY_BACKUP_DIR", str(la / "memory_backup"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _seed_queue(ws: Path, lanes: List[str], *, branch: str = "night/q1") -> Dict[str, Any]:
    return save_queue_state(
        ws,
        {
            "queue_id": "q1",
            "conv_id": "conv_main",
            "status": "RUNNING",
            "mode": "B",
            "branch": branch,
            "pending_lanes": list(lanes),
            "completed_lanes": [],
            "failed_lanes": [],
            "spawn_count": 0,
            "max_spawns_per_batch": 3,
        },
    )


def test_pid_alive_redirect_and_orchestrator_pid_lock(tmp_path: Path) -> None:
    assert lr._is_pid_alive(0) is False
    assert lr._is_pid_alive(os.getpid()) is True
    assert lr._is_pid_alive(99999999) is False

    with pytest.raises(lr.LSUnreachableError):
        lr._NoRedirectHandler().redirect_request(None, None, 302, "Found", {}, "http://x")

    ws = tmp_path / "lock_ws"
    ws.mkdir()
    lock = lr.OrchestratorPidLock(ws)
    lock.lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock.lock_path.write_text(json.dumps({"pid": 99999999}), encoding="utf-8")

    with lock:
        assert lock.lock_path.is_file()
        with pytest.raises(RuntimeError, match="ORCHESTRATOR_LOCK_HELD"):
            with lr.OrchestratorPidLock(ws):
                pass
    assert not lock.lock_path.exists()


def test_queue_mode_mode_a_escalation_and_branch_guards(tmp_path: Path) -> None:
    assert lr.select_queue_mode({"mode": "B", "pending_lanes": ["a"]}, "Z0") == "B"
    assert lr.select_queue_mode({"mode": "AUTO", "pending_lanes": ["a"]}, "Z2") == "B"
    assert (
        lr.select_queue_mode({"mode": "AUTO", "pending_lanes": ["a", "b", "c", "d"]}, "Z0") == "B"
    )
    assert lr.select_queue_mode({"mode": "AUTO", "pending_lanes": ["a", "b"]}, "Z0") == "A"

    ws = tmp_path / "mode_a_ws"
    ws.mkdir()
    q = _seed_queue(ws, ["lane_a"])
    assert lr._default_handoff_runner(ws, "c1")["spawned"] is False

    res_z0 = lr.handle_mode_a_step(ws, "c1", q, zone="Z0")
    assert res_z0["status"] == "MODE_A_YIELD"

    res_z2 = lr.handle_mode_a_step(
        ws, "c1", q, zone="Z2", handoff_fn=lambda _r, _c: {"spawned": True}
    )
    assert (res_z2["status"], res_z2["next_mode"]) == ("ESCALATED_A_TO_B", "B")

    with pytest.raises(ValueError):
        lr.ensure_night_branch_checkout(ws, "main")
    with pytest.raises(ValueError):
        lr.ensure_night_branch_checkout(Path("C:/NK Proget/Online/app"), "night/q1")

    lr._ensure_night_branch_ready(ws, "night/q1")
    (ws / ".git").mkdir()
    (ws / ".git" / "HEAD").write_text("ref: refs/heads/night/q1\n", encoding="utf-8")
    lr._ensure_night_branch_ready(ws, "night/q1")

    (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        lr._ensure_night_branch_ready(ws, "night/q1")

    (ws / ".git" / "objects").mkdir()
    checked: List[str] = []
    lr._ensure_night_branch_ready(ws, "night/q1", checkout_fn=lambda _r, b: checked.append(b) or b)
    assert checked == ["night/q1"]


def test_prompt_staging_tier_morning_report_and_jobs_helper(tmp_path: Path) -> None:
    ws = tmp_path / "rpt_ws"
    ws.mkdir()
    prompt = lr.build_night_worker_prompt("q1", {"job_id": "j1", "lane_id": "l1"}, "night/q1")
    assert "NK_NIGHT_MAX_CHILD_SPAWNS=0" in prompt
    assert "lane_id=l1" in prompt

    assert lr._check_lane_staging_tier(ws, "l_none") == "TIER_A"
    lane_stg = ws / ".staging" / "lanes" / "l1"
    lane_stg.mkdir(parents=True)
    assert lr._check_lane_staging_tier(ws, "l1") == "TIER_A"
    (lane_stg / "README.md").write_text("# doc\n", encoding="utf-8")
    assert lr._check_lane_staging_tier(ws, "l1") in ("TIER_A", "TIER_B", "TIER_C")

    rpt = lr.write_morning_report(
        ws,
        {
            "queue_id": "q1",
            "status": "COMPLETED",
            "completed_lanes": ["l1"],
            "failed_lanes": [],
            "pending_lanes": [],
        },
        extra_notes="All clear",
    )
    assert rpt.is_file()
    assert "All clear" in rpt.read_text(encoding="utf-8")

    jobs_syn = lr._jobs_for_state({"pending_lanes": ["a", "b"], "job_timeout_s": 120})
    assert len(jobs_syn) == 2
    assert lr._jobs_for_state({"jobs": [{"job_id": "x", "lane_id": "x"}]})[0]["job_id"] == "x"


def test_night_queue_credentials_workers_and_outcomes(tmp_path: Path) -> None:
    nnq.assert_not_night_worker({"NK_NIGHT_WORKER_ROLE": "coordinator"})
    with pytest.raises(nnq.NightForkBombError):
        nnq.assert_not_night_worker({"NK_NIGHT_WORKER_ROLE": "night_worker"})
    with pytest.raises(nnq.NightForkBombError):
        nnq.assert_not_night_worker({"NK_NIGHT_MAX_CHILD_SPAWNS": "0"})

    with pytest.raises(nnq.LSUnreachableError):
        nnq._read_ls_credentials({})
    with pytest.raises(nnq.LSUnreachableError):
        nnq._read_ls_credentials(
            {"ANTIGRAVITY_LS_ADDRESS": "https://evil.example:443", "ANTIGRAVITY_CSRF_TOKEN": "tok"}
        )
    with pytest.raises(ValueError, match="DELETE_CONVERSATION_FORBIDDEN"):
        nnq._ls_post_json("DeleteConversation", {}, env={})

    ws = tmp_path / "nq_ws"
    ws.mkdir()
    assert nnq._resolve_eff_job_root(ws, {}) == (ws, None)
    assert (
        nnq._resolve_eff_job_root(ws, {"repo_root": "C:/NK Proget/Online/app"})[1]
        == "ONLINE_READONLY"
    )
    assert nnq._job_max_retries({"max_retries": True}) == 2
    assert nnq._job_max_retries({"max_retries": 4}) == 4

    q_st = _seed_queue(ws, ["l1", "l2"])
    reg = nnq._register_spawned_worker_state(ws, q_st, "worker_1", "l1", "night/q1", 1, "conv_main")
    assert reg["worker_cids"]["worker_1"]["grant_status"] == "OK"
    reg2 = nnq._register_spawned_worker_state(ws, reg, "bad cid!", "l2", "night/q1", 2, "conv_main")
    assert reg2["spawn_count"] == 2
    assert "worker_1" in reg2["worker_cids"]


def test_night_queue_outcomes_unreachable_and_stop_sentinel(tmp_path: Path) -> None:
    ws = tmp_path / "nq_out_ws"
    ws.mkdir()
    q_st = _seed_queue(ws, ["l1", "l2"])
    with pytest.raises(ValueError):
        nnq._register_spawned_worker_state(
            ws,
            q_st,
            "w2",
            "l1",
            "night/q1",
            1,
            "conv_main",
            eff_job_root=Path("C:/NK Proget/Online/x"),
        )

    paused_ls = nnq._handle_ls_unreachable(
        ws, q_st, 1, nnq.LSUnreachableError("down"), report_dir=ws / "rpts", key_path=None
    )
    assert paused_ls["status"] == "PAUSED_LS_UNREACHABLE"

    _seed_queue(ws, ["l1", "l2"])
    _, act_to, _ = nnq._apply_worker_outcome(ws, "l1", "TIMEOUT", 2, ws, key_path=None)
    assert act_to == "continue"
    _, act_ok, _ = nnq._apply_worker_outcome(ws, "l2", "IDLE", 2, ws, key_path=None)
    assert act_ok == "ok"
    _, act_stop, _ = nnq._apply_worker_outcome(ws, "l2", "STOP_QUEUE", 2, ws, key_path=None)
    assert act_stop == "break"

    _seed_queue(ws, ["l_stop"])
    write_stop_queue_sentinel(ws, reason="halt test")
    _, _, _, early = nnq._prepare_mode_b_state(
        ws, "conv_main", report_dir=ws / "rpts", key_path=None, checkout_branch_fn=None
    )
    assert early is not None
    assert early["status"] == "STOPPED"


def test_memory_3tier_engine_tier3_consolidation_and_recovery(tmp_path: Path) -> None:
    mem_dir = tmp_path / "nk_tracking" / "memory_3tier"
    with ec.ThreeTierMemoryEngine(base_dir=mem_dir, sliding_window_max=2, profile="carbon") as eng:
        for i in range(3):
            eng.append_episode(
                mem_pkg.MemoryEpisode(
                    episode_id=f"ep_{i}",
                    domain="ARCH",
                    title=f"Win32 lock pattern {i}",
                    content=f"Always flush atomic replace on Windows mutex {i}",
                    tags=["win32", "mutex"],
                )
            )
        t3 = eng.get_tier3_episodes("ARCH")
        assert len(t3) == 1
        hits = eng.recall_hybrid(
            "ARCH", "Windows mutex replace raretokenxyz", top_k=3, adaptive=True
        )
        assert len(hits) >= 1
        cap = eng.sync_tier1_capsule(profile="flash")
        assert cap["profile"] == "standard"
        assert (tmp_path / "nk_tracking" / "handoff" / "handoff_capsule.json").is_file()

        eng.append_episode(
            mem_pkg.MemoryEpisode(
                episode_id="ep_dup",
                domain="ARCH",
                title="Win32 lock pattern 2",
                content="Always flush atomic replace on Windows mutex 2",
                tags=["extra_tag"],
            )
        )
        cons = eng.consolidate_similar_episodes(domain="ARCH", threshold=0.85)
        assert cons["merged_count"] >= 1

    cold_gz = mem_dir / "02_Development_Patterns" / "archive.cold.jsonl.gz"
    raw_ok = cold_gz.read_bytes()
    corrupt_gz = tmp_path / "corrupt.jsonl.gz"
    corrupt_gz.write_bytes(raw_ok + gzip.compress(b'{"bad": 1}\n')[:-4])
    recovered = sc.read_cold_archive_impl(corrupt_gz)
    assert len(recovered) == 2

    with pytest.raises(ValueError):
        ec.consolidate_similar_episodes(threshold=True)
    with pytest.raises(ValueError):
        ec.consolidate_similar_episodes(threshold=1.5)


def test_memory_3tier_cli_main_actions(tmp_path: Path) -> None:
    mem_dir = tmp_path / "cli_mem"
    rc_app, out_app, _ = call_script_main_captured(
        ec,
        [
            "--base-dir",
            str(mem_dir),
            "--append",
            "--domain",
            "OPS",
            "--title",
            "Fix WAL",
            "--content",
            "Truncate WAL on close",
            "--tags",
            "sqlite,wal",
            "--json",
        ],
    )
    assert (rc_app, json.loads(out_app)["status"]) == (0, "APPENDED")

    rc_rec, out_rec, _ = call_script_main_captured(
        ec,
        [
            "--base-dir",
            str(mem_dir),
            "--recall",
            "--domain",
            "OPS",
            "--query",
            "Truncate WAL",
            "--json",
        ],
    )
    assert (rc_rec, len(json.loads(out_rec)["results"])) == (0, 1)

    rc_syn, out_syn, _ = call_script_main_captured(
        ec, ["--base-dir", str(mem_dir), "--tier1-sync", "--json"]
    )
    assert (rc_syn, json.loads(out_syn)["token_cap"] > 0) == (0, True)

    rc_con, out_con, _ = call_script_main_captured(
        ec, ["--base-dir", str(mem_dir), "--consolidate", "--domain", "OPS", "--json"]
    )
    assert (rc_con, json.loads(out_con)["status"]) == (0, "CONSOLIDATED")

    rc_def, out_def, _ = call_script_main_captured(ec, ["--base-dir", str(mem_dir)])
    assert (rc_def, "Ready" in out_def) == (0, True)
