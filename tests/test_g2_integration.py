# -*- coding: utf-8 -*-
"""Grid G2 Integration Tests: Stop Evidence, Integrity Anchor Sync & HookGate CLI (C-024, C-030)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

try:
    from conftest import WORKSPACE_ROOT
except ImportError:
    from tests.conftest import WORKSPACE_ROOT

pytestmark = [pytest.mark.integration, pytest.mark.grid_g2]


def _make_integration_repo(tmp_path: Path, name: str = "repo_g2") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts",
        "tests",
        ".agents/plugins/nk-gate",
        "nk_tracking/anchor",
        "nk_tracking/commit_train",
        "nk_tracking/sessions/cid_24",
        ".staging/nk_genome/configs",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "app.py").write_text("VAL = 1\n", encoding="utf-8")
    (repo / "tests" / "test_one.py").write_text("def test_x():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / ".agents" / "hooks.json").write_text('{"version": 1}\n', encoding="utf-8")
    return repo


def _run_hook_cli(
    args: list[str], stdin_data: str, env: Dict[str, str], cwd: Path
) -> tuple[int, Dict[str, Any]]:
    script = WORKSPACE_ROOT / "scripts" / "nk_hook_gate.py"
    proc = subprocess.run(
        [sys.executable, "-B", "-u", str(script), *args],
        input=stdin_data,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        cwd=str(cwd),
        timeout=30,
    )
    return proc.returncode, json.loads(proc.stdout.strip() or "{}")


def test_g2_c024_stop_evidence_tokens_epoch_and_anchor_meta(tmp_path: Path, isolated_nk_env: Path) -> None:
    """C-024: Verify stop_evidence token extraction, compaction epoch tracking, thresholds, and anchor meta."""
    from _internal.nk_hook_gate import stop_evidence as se

    repo = _make_integration_repo(tmp_path)
    assert se._stop_extract_tokens({"input_tokens": True, "cache_read_tokens": 10}) is None
    assert se._stop_extract_tokens({"usage": {"input_tokens": 1200, "cache_read_tokens": 300}}) == 1500

    tp = tmp_path / "tp_c024.jsonl"
    tp.write_text(
        json.dumps({"type": "MODEL_RESPONSE", "input_tokens": 5000}) + "\n"
        + json.dumps({"type": "COMPACTION", "source": "USER"}) + "\n"
        + json.dumps({"type": "COMPACTION", "source": "SYSTEM", "compacted": True}) + "\n"
        + json.dumps({"type": "MODEL_RESPONSE", "actual_context_tokens": 900}) + "\n",
        encoding="utf-8",
    )
    assert se._stop_read_tokens_and_epoch(tp, "cid_24") == (900, 1, 1)

    (repo / "nk_tracking" / "sessions" / "cid_24" / "session_anchor.jsonl").write_text(
        json.dumps({"milestone_id": "NK-GEN-1.0.0", "turn": 3}) + "\n", encoding="utf-8"
    )
    (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(
        json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-PROMO-9", "conversation_id": "other", "turn": 4, "timestamp_ns": 2000}) + "\n",
        encoding="utf-8",
    )
    assert se._stop_read_anchor_meta([repo], {}, conv_id="cid_24", default_turn=0) == ("NK-PROMO-9", 3)

    (repo / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(
        json.dumps({"autonomous_context_shield": {"z1_tokens": 111000, "z2_steps": 88}}), encoding="utf-8"
    )
    assert se._stop_load_idle_thresholds(repo) == (111000, 88)
    assert se._stop_is_batch_mutex_or_wal_busy([repo]) is False
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "batch.wal").write_text("active", encoding="utf-8")
    assert se._stop_is_batch_mutex_or_wal_busy([repo]) is True


def test_g2_c024_integrity_anchor_sync_cache_and_chain(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C-024: Verify integrity_anchor_sync SessionStart HMAC cache hit/invalidation and Commit Train chain."""
    from _internal.nk_common.commit_train_store import append_commit_train_entry
    from _internal.nk_hook_gate import integrity_anchor_sync as ias
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    key_p = tmp_path / "ct_hmac.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))
    repo = _make_integration_repo(tmp_path)

    mtimes = ias.collect_watched_tree_mtimes(repo)
    assert mtimes["scripts"][0] == 1 and mtimes["tests"][0] == 1

    def _compute() -> Dict[str, Any]:
        _, _, _, ol, ts, sc, ag, anc = iaf._collect_live_integrity_state(repo)
        return {
            "oracle_lock_sha256": ol,
            "tests_manifest_sha256": ts,
            "scripts_manifest_sha256": sc,
            "agents_manifest_sha256": ag,
            "chain_anchor_sha256": anc,
        }

    snap1, hit1 = ias.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1000.0)
    snap2, hit2 = ias.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1005.0)
    assert (hit1, hit2, snap1["chain_anchor_sha256"] == snap2["chain_anchor_sha256"]) == (False, True, True)

    (repo / ".agents" / "hooks.json").write_text('{"version": 2}\n', encoding="utf-8")
    snap3, hit3 = ias.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1010.0)
    assert hit3 is False and snap3["hooks_json_sha256"] != snap1["hooks_json_sha256"]

    (repo / "scripts" / "app.py").write_text("VAL = 2\n", encoding="utf-8")
    cur_snap = ias.attach_commit_train_anchor_fields(repo, _compute())
    append_commit_train_entry(
        repo,
        batch_id="batch_1",
        lane_id="grid_g2",
        milestone="NK-GEN-1.0.0",
        committed_files=["scripts/app.py", ".agents/hooks.json"],
        deleted_files=[],
        staging_manifest_sha256=hashlib.sha256(b"stg").hexdigest(),
        chain_anchor_sha256=cur_snap["chain_anchor_sha256"],
        key_path=key_p,
    )
    ok_adv, status_adv, meta_adv = ias.verify_valid_advanced_anchor(
        repo, snap1, cur_snap, oracle_lock_violations=[], history_violations=[], key_path=key_p
    )
    assert (ok_adv, status_adv, meta_adv["advanced_to_seq"]) == (True, "VALID_ADVANCED", 1)

    ok_fail, status_fail, _ = ias.verify_valid_advanced_anchor(
        repo, snap1, cur_snap, oracle_lock_violations=["tampered"], history_violations=[], key_path=key_p
    )
    assert (ok_fail, status_fail) == (False, "VIOLATION")


def test_g2_c030_nk_hook_gate_cli_dispatch_e2e_and_fast_stat(tmp_path: Path, isolated_nk_ws_factory: Any) -> None:
    """C-030: Verify nk_hook_gate.py CLI dispatch end-to-end stdin JSON, native contract, and fast-stat."""
    env, hooks_tmp, _ = isolated_nk_ws_factory("cli_g2")
    env["NK_MODEL_PROFILE"] = "generation"
    repo = _make_integration_repo(tmp_path)

    rc_ss, out_ss = _run_hook_cli(
        ["session-start", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)],
        "{}",
        env,
        repo,
    )
    sys_msg = out_ss["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert (rc_ss, "Generation profile active" in sys_msg) == (0, True)
    assert (hooks_tmp / "nk_hooks" / "cid_30_integrity.json").is_file()

    ro_payload = json.dumps({"tool_name": "read_file", "tool_input": {"AbsolutePath": str(repo / "scripts" / "app.py")}})
    rc_ro, out_ro = _run_hook_cli(
        ["write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)],
        ro_payload,
        env,
        repo,
    )
    assert (rc_ro, out_ro) == (0, {"decision": "allow"})

    bad_payload = json.dumps({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo x > "NK Proget/Online/x.py"'}})
    rc_bad, out_bad = _run_hook_cli(
        ["write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)],
        bad_payload,
        env,
        repo,
    )
    assert (rc_bad, out_bad["decision"], "NK Proget/Online/" in out_bad["reason"]) == (0, "deny", True)

    rc_mal, out_mal = _run_hook_cli(
        ["write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)],
        "{broken",
        env,
        repo,
    )
    assert (rc_mal, out_mal["decision"]) == (0, "deny")

    rc_pr, out_pr = _run_hook_cli(["probe", "--event", "PostToolUse", "--conversation-id", "cid_30"], '{"ok": 1}', env, repo)
    assert (rc_pr, out_pr) == (0, {})
    assert any(p.name.startswith("cid_30") for p in (hooks_tmp / "nk_hooks").iterdir())
