# [ROLE]: Zero-Mock branch tests for commit_train_orchestrator queue and shell_write_detector.
"""Zero-Mock branch tests for commit_train_orchestrator queue and shell_write_detector."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> Path:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return anc
    raise RuntimeError("NK_Hub root not found")


_HUB_ROOT = _ensure_scripts_path()

from _internal.nk_hook_gate import shell_write_detector as swd
from _internal.win32_2pc_engine import commit_train_orchestrator as cto


def test_commit_train_orchestrator_queue_barrier_and_reaping(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    qp = tmp_path / "queue.json"

    assert cto.list_queue_items(repo, queue_path=qp) == []
    assert cto.is_lane_turn(repo, "lane_a", queue_path=qp) == (True, None)
    assert cto.dequeue_lane(repo, "lane_a", queue_path=qp) is False

    r1 = cto.enqueue_lane(repo, "lane_a", staging_manifest_sha256="a" * 64, queue_path=qp)
    r1_upd = cto.enqueue_lane(repo, "lane_a", staging_manifest_sha256="b" * 64, queue_path=qp)
    assert r1["ticket_id"] == r1_upd["ticket_id"]
    assert r1_upd["staging_manifest_sha256"] == "b" * 64

    cto.enqueue_lane(repo, "lane_b", queue_path=qp)
    rb1 = cto.record_rebase_and_promote_barrier(repo, "lane_a", barrier_threshold=2, queue_path=qp)
    assert rb1["priority_barrier"] is False
    rb2 = cto.record_rebase_and_promote_barrier(repo, "lane_a", barrier_threshold=2, queue_path=qp)
    assert rb2["priority_barrier"] is True

    assert cto.is_lane_turn(repo, "lane_a", queue_path=qp) == (True, None)
    assert cto.is_lane_turn(repo, "lane_b", queue_path=qp) == (False, "lane_a")

    # Inject a dead PID item to exercise reaping
    q_data = json.loads(qp.read_text(encoding="utf-8"))
    q_data["items"].append({"lane_id": "dead_lane", "pid": 99999999})
    q_data["items"].append("corrupt_entry")
    qp.write_text(json.dumps(q_data), encoding="utf-8")
    alive = cto.list_queue_items(repo, queue_path=qp)
    assert {it["lane_id"] for it in alive} == {"lane_a", "lane_b"}

    assert cto.dequeue_lane(repo, "lane_a", queue_path=qp) is True
    assert cto.is_lane_turn(repo, "lane_b", queue_path=qp) == (True, None)


def test_shell_write_detector_indicators_env_tamper_and_qbm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NK_ALLOW_GOVERNANCE_OVERRIDE", raising=False)

    assert swd._ps_mutating_var_target_in_seg("Set-Content $badPath 'hi'") is True
    assert swd._ps_mutating_var_target_in_seg("Set-Content $env:TEMP/ok.txt 'hi'") is False
    assert swd._ps_mutating_var_target_in_seg("Get-Content $p") is False

    assert swd._has_cmd_write_indicator("", _HUB_ROOT) is False
    assert swd._has_cmd_write_indicator("Set-Content out.txt hi", _HUB_ROOT) is True
    assert swd._has_cmd_write_indicator("echo hi > scripts/x.py", _HUB_ROOT) is True
    assert swd._has_cmd_write_indicator("rg pattern scripts/a.py", _HUB_ROOT) is False

    assert swd._has_inline_governance_env_tampering("$env:NK_ALLOW_GOVERNANCE_OVERRIDE='1'") is True
    assert swd._has_inline_governance_env_tampering("echo hello") is False
    den_env = swd._check_governance_override_denial(
        "$env:NK_ALLOW_GOVERNANCE_OVERRIDE='1'", "$env:NK_ALLOW_GOVERNANCE_OVERRIDE='1'", _HUB_ROOT
    )
    assert den_env is not None and den_env["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"

    den_ov = swd._check_governance_override_denial(
        "python scripts/win32_2pc_engine.py --allow-governance-override",
        "python scripts/win32_2pc_engine.py --allow-governance-override",
        _HUB_ROOT,
    )
    assert den_ov is not None and den_ov["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"


def test_shell_write_detector_script_parent_and_qbm_readonly() -> None:
    assert swd._is_allowed_script_parent("scripts/nk_verify_engine.py", _HUB_ROOT) is True
    assert swd._is_allowed_script_parent(".staging/scripts/nk_verify_engine.py", _HUB_ROOT) is False
    assert swd._is_allowed_script_parent("scratch/run.py", _HUB_ROOT) is False

    assert (
        swd._is_readonly_quality_baseline_cmd(
            "python scripts/quality_baseline_manager.py --check-only",
            "scripts/quality_baseline_manager.py",
        )
        is True
    )
    assert (
        swd._is_readonly_quality_baseline_cmd(
            "python scripts/quality_baseline_manager.py update --check-only",
            "scripts/quality_baseline_manager.py",
        )
        is False
    )
    assert (
        swd._is_readonly_quality_baseline_cmd(
            "python scripts/quality_baseline_manager.py --unknown-flag",
            "scripts/quality_baseline_manager.py",
        )
        is False
    )
    assert (
        swd._is_authorized_script_invocation("python scripts/nk_verify_engine.py; rm x", _HUB_ROOT)
        is False
    )
    assert (
        swd._is_authorized_script_invocation(
            "python scripts/quality_baseline_manager.py --check-only", _HUB_ROOT
        )
        is True
    )
    toks = swd._tokenize_shell_tokens("python a.py --flag=val --other val2")
    assert toks is not None
    assert swd._extract_cli_flag_value(toks, "--flag") == "val"
    assert swd._extract_cli_flag_value(toks, "--other") == "val2"
