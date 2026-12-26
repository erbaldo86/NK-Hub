# -*- coding: utf-8 -*-
"""Domain suite: nk_night_queue guards, stale PID lock, Mode A/B and CLI subcommands."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))


def test_w4_night_queue_missing_online_and_midpoll_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Copre rami extra nk_night_queue: coda assente ValueError, job NK Proget/Online fail-closed e
    _jobs_for_state.
    """
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_night_queue import _jobs_for_state, _resolve_eff_job_root, run_mode_b_batch

    repo = tmp_path / "nq_extra"
    for d in ("scripts", "tests", ".staging/lanes", "nk_tracking", "nk_genome"):
        (repo / d).mkdir(parents=True)
    with pytest.raises(ValueError, match="assente"):
        run_mode_b_batch(repo, "cid_missing")

    jobs = _jobs_for_state({"pending_lanes": ["l1", "l2"], "job_timeout_s": 120})
    assert len(jobs) == 2 and jobs[0]["job_timeout_s"] == 120

    ol.save_queue_state(
        repo,
        {
            "schema_version": "v2",
            "queue_id": "nq_onl",
            "conv_id": "cid_onl",
            "status": "RUNNING",
            "branch": "night/nq_onl",
            "jobs": [
                {
                    "job_id": "j1",
                    "lane_id": "l1",
                    "repo_root": "C:/Antigravity/NK Proget/Online/Site",
                }
            ],
            "updated_at": 1.0,
        },
    )
    res_onl = run_mode_b_batch(
        repo, "cid_onl", report_dir=tmp_path / "rep_onl", sleep_fn=lambda _s: None
    )
    assert res_onl["status"] == "FAILED"

    # HUB-R1-14: _resolve_eff_job_root rejects reparse entries and post-resolve Online targets
    import _internal.nk_night_queue as nq_mod

    link_dir = tmp_path / "safe_alias"
    link_dir.mkdir()
    monkeypatch.setattr(nq_mod, "is_reparse_entry", lambda p: Path(p) == link_dir)
    assert _resolve_eff_job_root(repo, {"repo_root": str(link_dir)}) == (repo, "REPARSE_DENIED")
    monkeypatch.undo()
    real_online = tmp_path / "NK Proget" / "Online" / "Site"
    real_online.mkdir(parents=True)
    orig_resolve = Path.resolve
    monkeypatch.setattr(
        Path,
        "resolve",
        lambda self, *a, **kw: real_online if self == link_dir else orig_resolve(self, *a, **kw),
    )
    assert _resolve_eff_job_root(repo, {"repo_root": str(link_dir)}) == (repo, "ONLINE_READONLY")


def test_w4_night_queue_pid_stale_mode_a_and_ls_guards(tmp_path: Path) -> None:
    """
    Copre _is_pid_alive, stale pid lock clear, handle_mode_a_step Z0, _read_ls_credentials e branch
    check.
    """
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_night_queue import (
        LSUnreachableError,
        OrchestratorPidLock,
        _is_pid_alive,
        _read_ls_credentials,
        handle_mode_a_step,
    )

    assert (_is_pid_alive(0), _is_pid_alive(os.getpid()), _is_pid_alive(999_999_999)) == (
        False,
        True,
        False,
    )
    repo = tmp_path / "nq_stale"
    for d in ("scripts", "tests", ".staging/lanes", "nk_tracking", "nk_genome"):
        (repo / d).mkdir(parents=True)
    lk = OrchestratorPidLock(repo)
    lk.lock_path.parent.mkdir(parents=True, exist_ok=True)
    lk.lock_path.write_text("{bad_pid", encoding="utf-8")
    with lk:
        assert lk.lock_path.is_file()

    assert (
        handle_mode_a_step(repo, "cid_b", {"pending_lanes": ["l1"]}, zone="Z0")["status"]
        == "MODE_A_YIELD"
    )
    with pytest.raises(ValueError, match="Branch night"):
        ol.save_queue_state(
            repo,
            {
                "schema_version": "v2",
                "queue_id": "nq_badb",
                "conv_id": "cid_b",
                "status": "RUNNING",
                "branch": "main",
                "jobs": [{"job_id": "j1", "lane_id": "l1"}],
                "updated_at": 1.0,
            },
        )
    with pytest.raises(LSUnreachableError):
        _read_ls_credentials({})
    with pytest.raises(LSUnreachableError):
        _read_ls_credentials(
            {"ANTIGRAVITY_LS_ADDRESS": "evil.example:99", "ANTIGRAVITY_CSRF_TOKEN": "t"}
        )


def test_w4_night_queue_cli_subcommands_inproc(tmp_path: Path) -> None:
    """
    Copre CLI scripts/nk_night_queue.py (--init, --run Z0, --report, --stop, --clear-stop, --resume,
    --archive, --status).
    """
    import scripts.nk_night_queue as nnq_cli

    repo = tmp_path / "nq_cli"
    for d in ("scripts", "tests", ".staging/lanes", "nk_tracking", "nk_genome"):
        (repo / d).mkdir(parents=True)
    rep_d = tmp_path / "cli_reports"
    jobs_arg = json.dumps([{"job_id": "j1", "lane_id": "l1"}])
    base = ["--root", str(repo), "--conv-id", "cid_cli", "--json"]
    rcs = [
        nnq_cli.main([*base, "--run", "--zone", "Z0"]),
        nnq_cli.main([*base, "--init", "--queue-id", "nq_c1", "--jobs-json", jobs_arg]),
        nnq_cli.main([*base, "--status"]),
        nnq_cli.main([*base, "--run", "--zone", "Z0"]),
        nnq_cli.main([*base, "--report", "--report-dir", str(rep_d)]),
        nnq_cli.main([*base, "--stop", "--reason", "cli_test"]),
        nnq_cli.main([*base, "--clear-stop"]),
        nnq_cli.main([*base, "--resume"]),
        nnq_cli.main([*base, "--archive"]),
    ]
    assert rcs == [1, 0, 0, 0, 0, 0, 0, 1, 0] and any(rep_d.glob("MORNING_REPORT_*.md"))


def test_night_queue_ls_delete_and_redirect_forbidden() -> None:
    from _internal.nk_night_queue import LSUnreachableError, _NoRedirectHandler, _ls_post_json

    with pytest.raises(ValueError, match="DELETE_CONVERSATION_FORBIDDEN"):
        _ls_post_json(
            "DeleteConversation",
            {"conversationId": "c1"},
            env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9", "ANTIGRAVITY_CSRF_TOKEN": "tok"},
        )
    with pytest.raises(LSUnreachableError, match="redirect forbidden"):
        _NoRedirectHandler().redirect_request(None, None, 302, "Found", {}, "http://evil.invalid")
