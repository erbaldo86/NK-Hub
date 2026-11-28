# -*- coding: utf-8 -*-
"""Grid G2 Integration Tests: Stop Evidence, Integrity Anchor Sync & HookGate CLI (C-024, C-030)."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest

try:
    from conftest import WORKSPACE_ROOT
except ImportError:
    from tests.conftest import WORKSPACE_ROOT

pytestmark = [pytest.mark.integration, pytest.mark.grid_g2]


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts/pkg",
        "tests",
        ".agents/skills/sk",
        "nk_tracking/anchor",
        "nk_tracking/tensor_sessions/lanes",
        "nk_genome/configs",
        "nk_genome/plans",
        ".staging/scripts",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    return repo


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


@pytest.mark.integration
def test_g2_stop_evidence_resumed_offset_and_large_tail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] Copre stop_evidence: cache byte_offset, resumed scan e tail > 512KB."""
    from _internal.nk_hook_gate import json_io as jio
    from _internal.nk_hook_gate import stop_evidence as se

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "se_tmp"))
    hooks_dir = Path(jio._get_hooks_temp_dir_str())

    tp = tmp_path / "tp_res.jsonl"
    tp.write_text(json.dumps({"input_tokens": 500}) + "\n", encoding="utf-8")
    fg_file = hooks_dir / "fastguard_cid_se.json"
    jio._write_json_atomic_safe(fg_file, {"byte_offset": tp.stat().st_size, "last_actual_tokens": 500, "steps": 2, "compaction_epoch": 1})
    assert se._stop_read_tokens_and_epoch(tp, "cid_se") == (500, 2, 1)

    with open(tp, "a", encoding="utf-8") as fh:
        fh.write("{corrupt\n[1, 2]\n" + json.dumps({"type": "COMPACTION", "source": "SYSTEM"}) + "\n")
        fh.write(json.dumps({"input_tokens": 900, "cache_read_tokens": 100}) + "\n")
    assert se._stop_read_tokens_and_epoch(tp, "cid_se") == (1000, 1, 2)

    big_tp = tmp_path / "big_se.jsonl"
    pad = json.dumps({"input_tokens": 42, "pad": "a" * 4096}) + "\n"
    big_tp.write_text(pad * 140, encoding="utf-8")
    assert se._stop_read_tokens_and_epoch(big_tp, "cid_big") == (42, 126, 0)


@pytest.mark.integration
def test_g2_stop_evidence_anchor_meta_fallbacks_and_tail(tmp_path: Path) -> None:
    """[C-024] Copre _stop_read_tail_dicts >max_bytes, _stop_read_anchor_meta e _stop_load_idle_thresholds."""
    from _internal.nk_hook_gate import stop_evidence as se

    repo = _make_g2_repo(tmp_path)
    anc = repo / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    assert se._stop_read_tail_dicts(tmp_path / "empty.jsonl") == []
    (tmp_path / "empty.jsonl").write_text("", encoding="utf-8")
    assert se._stop_read_tail_dicts(tmp_path / "empty.jsonl") == []
    (tmp_path / "nondict.jsonl").write_text("[1, 2]\n", encoding="utf-8")
    assert se._stop_read_tail_dicts(tmp_path / "nondict.jsonl") == []

    pad_row = json.dumps({"event": "OTHER", "pad": "z" * 200}) + "\n"
    promo_row = json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-PROMO", "turn": 3, "timestamp_ns": 2000}) + "\n"
    anc.write_text(pad_row * 8 + "{bad\n" + promo_row, encoding="utf-8")
    assert len(se._stop_read_tail_dicts(anc, max_bytes=512)) >= 1
    assert se._stop_read_anchor_meta([repo], {}, conv_id="auto", default_turn=0) == ("M-PROMO", 3)

    (repo / "nk_tracking" / "sessions" / "cid_s").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_s" / "session_anchor.jsonl", {"milestone_id": "M-LOC", "timestamp_ns": 1000, "turn": 2})
    assert se._stop_read_anchor_meta([repo], {}, conv_id="cid_s", default_turn=1) == ("M-PROMO", 2)
    assert se._stop_read_anchor_meta([tmp_path / "no_repo"], {}, conv_id="cid_s") == ("NK-ACS-AUTO", 1)
    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": True, "z2_steps": -1}}), encoding="utf-8")
    assert se._stop_load_idle_thresholds(repo) == (160_000, 150)


@pytest.mark.integration
def test_g2_stop_evidence_idle_checkpoint_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024] Copre _maybe_spawn_stop_idle_checkpoint guardie soglia, latch, cooldown e WAL busy."""
    from _internal.nk_hook_gate import json_io as jio
    from _internal.nk_hook_gate import stop_evidence as se

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "se_ckpt"))
    repo = _make_g2_repo(tmp_path)
    hooks_dir = Path(jio._get_hooks_temp_dir_str())

    se._maybe_spawn_stop_idle_checkpoint("default_x", repo, None, {})
    tp = tmp_path / "tp_ckpt.jsonl"
    tp.write_text(json.dumps({"input_tokens": 100}) + "\n", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp, {})

    tp.write_text(json.dumps({"input_tokens": 200_000}) + "\n", encoding="utf-8")
    jio._write_json_atomic_safe(hooks_dir / "stop_ckpt_cid_c.json", {"epoch": 0})
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp, {})

    (hooks_dir / "stop_ckpt_cid_c.json").unlink()
    jio._write_json_atomic_safe(hooks_dir / "fastguard_cid_c.json", {"z2_last_spawn_epoch": 0, "z2_last_spawn_ts": time.time()})
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp, {})

    (hooks_dir / "fastguard_cid_c.json").unlink()
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "busy.wal").write_text("1", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp, {})
    assert se._stop_is_batch_mutex_or_wal_busy([repo, repo]) is True
    assert not (hooks_dir / "stop_ckpt_cid_c.json").exists()


@pytest.mark.integration
def test_g2_swd_segment_indicators_and_cmd_write(tmp_path: Path) -> None:
    """[C-022] Copre shell_write_detector: segment indicators, subcommands e output flag writes."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    repo = _make_g2_repo(tmp_path)
    assert swd._segment_has_write_indicator("x", "$env:PYTHONUTF8=1") is False
    assert swd._segment_has_write_indicator("x", "importlib.import_module('os')") is True
    assert swd._segment_has_write_indicator("x", "Expand-Archive a.zip b") is True
    assert swd._segment_has_write_indicator("x", "Remove-Item a.py") is True
    assert swd._segment_has_write_indicator("x", "[IO.File]::WriteAllText('a','b')") is True
    assert swd._segment_has_write_indicator("x", "open('a.py', 'w')") is True
    assert swd._segment_has_write_indicator("x", "Path('a.py').write_text('x')") is True
    assert swd._has_non_redirection_write_indicator("") is False
    assert swd._has_non_redirection_write_indicator('powershell -c "Set-Content scripts/a.py x"') is True
    assert swd._has_cmd_write_indicator("", repo) is False
    assert swd._has_cmd_write_indicator("python run.py --output scripts/a.py", repo) is True


@pytest.mark.integration
def test_g2_swd_allowed_script_parent_and_override_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-022] Copre _is_allowed_script_parent, _extract_cli_flag_value, _has_valid_reason_and_token e sha."""
    from _internal.nk_hook_gate import shell_parser as sp
    from _internal.nk_hook_gate import shell_write_detector as swd

    repo = _make_g2_repo(tmp_path)
    assert swd._is_allowed_script_parent("", repo) is False
    assert swd._is_allowed_script_parent("scratch/run.py", repo) is False
    assert swd._is_allowed_script_parent(".staging/scripts/a.py", repo) is False
    assert swd._is_allowed_script_parent("scripts/win32_2pc_engine.py", repo) is True

    toks = sp._tokenize_shell_tokens(f'python scripts/win32_2pc_engine.py --repo-root "{repo}" --staging-dir=.staging --lane-id la --override-reason "valid reason"') or []
    assert swd._extract_cli_flag_value(toks, "--staging-dir") == ".staging"
    assert swd._extract_cli_flag_value(toks, "--lane-id") == "la"
    assert swd._extract_cli_flag_value(toks, "--missing") == ""

    assert swd._has_valid_reason_and_token(None) is None
    monkeypatch.setenv("NK_GOVERNANCE_TOKEN", "tok123")
    assert swd._has_valid_reason_and_token(toks) == ("valid reason", "tok123")
    (repo / ".staging" / "lanes" / "la").mkdir(parents=True, exist_ok=True)
    assert len(swd._resolve_override_staging_sha(toks, repo)) == 64


@pytest.mark.integration
def test_g2_swd_governance_override_and_authorized_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-022] Copre _is_authorized_governance_override_cmd, _check_governance_override_denial e _is_authorized_script_invocation."""
    from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256
    from _internal.nk_hook_gate import shell_write_detector as swd
    from _internal.win32_2pc_engine.governance_auth import ensure_governance_hmac_key, mint_governance_token

    repo = _make_g2_repo(tmp_path)
    key_p = ensure_governance_hmac_key(tmp_path / "gov.key")
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "1")

    stg_sha = compute_staging_manifest_sha256(repo / ".staging", reject_symlinks=True, exclude_lanes=True)
    tok = mint_governance_token("valid reason 123", key_path=key_p, token_version="v2", staging_manifest_sha256=stg_sha)
    ok_cmd = f'python "{repo / "scripts" / "win32_2pc_engine.py"}" --repo-root "{repo}" --allow-governance-override --override-reason "valid reason 123" --governance-token "{tok}"'
    assert swd._is_authorized_governance_override_cmd(ok_cmd, repo) is True
    assert swd._check_governance_override_denial(ok_cmd, ok_cmd, repo) is None

    assert swd._is_authorized_governance_override_cmd("python scripts/other.py --allow-governance-override", repo) is False
    assert swd._is_authorized_governance_override_cmd("python .staging/scripts/win32_2pc_engine.py --allow-governance-override", repo) is False
    assert swd._check_governance_override_denial("$env:NK_LANE_ID='x'", "$env:NK_LANE_ID='x'", repo)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert swd._check_governance_override_denial("python scripts/x.py --allow-governance-override", "python scripts/x.py --allow-governance-override", repo)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --check; echo hi", repo) is False
    assert swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --check", repo) is True


@pytest.mark.integration
def test_g2_sap_temp_scratch_and_online_locale_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-029] Copre shell_ast_paths: _is_abs_temp_dir_path, _is_temp_or_scratch_script_token e args protetti."""
    from _internal.nk_hook_gate import shell_ast_paths as sap

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    tdir = tmp_path / "sap_tmp"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))
    repo = _make_g2_repo(tmp_path)

    assert sap._is_abs_temp_dir_path("relative/path.py") is False
    assert sap._is_abs_temp_dir_path(str(tdir / "run.py")) is True
    assert sap._is_temp_or_scratch_script_token(".staging/run.py") is False
    assert sap._is_temp_or_scratch_script_token("scratch/run.py") is True
    assert sap._is_temp_or_scratch_script_token("scripts/scratch/run.py") is False
    assert sap._is_temp_or_scratch_script_token(str(tdir / "run.py")) is True

    assert sap._arg_targets_protected_outside_staging("", repo) is False
    assert sap._arg_targets_protected_outside_staging("--out=scripts/a.py", repo) is True
    assert sap._arg_targets_protected_outside_staging("NK Proget/Online/a.py", repo) is True
    assert sap._arg_targets_protected_outside_staging("NK Proget/Locale/App/.staging/a.py", repo) is False
    assert sap._arg_targets_protected_outside_staging("NK Proget/Locale/App/a.py", repo) is True


@pytest.mark.integration
def test_g2_sap_interpreter_indices_and_temp_script_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-029] Copre _find_invoked_script_index per python/pwsh/cmd e _has_unstaged_temp_script_targeting_protected."""
    from _internal.nk_hook_gate import shell_ast_paths as sap

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    tdir = tmp_path / "sap_t2"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))
    repo = _make_g2_repo(tmp_path)

    assert sap._find_invoked_script_index(["python", "-c", "print(1)"], 0, "python") is None
    assert sap._find_invoked_script_index(["python", "-W", "ignore", "run.py"], 0, "python") == 3
    assert sap._find_invoked_script_index(["pwsh", "-ep", "Bypass", "-File", "a.ps1"], 0, "pwsh") == 4
    assert sap._find_invoked_script_index(["pwsh", "-Command", "dir"], 0, "pwsh") is None
    assert sap._find_invoked_script_index(["cmd", "/c", "/q", "run.bat"], 0, "cmd") == 3
    assert sap._find_invoked_script_index(["bash", "run.sh"], 0, "bash") is None

    assert sap._has_unstaged_temp_script_targeting_protected("", repo) is False
    assert sap._has_unstaged_temp_script_targeting_protected('& python "%TEMP%\\win32_2pc_engine.py"', repo) is True
    assert sap._has_unstaged_temp_script_targeting_protected('pwsh -File "%TEMP%\\note.txt"', repo) is False
    assert sap._has_unstaged_temp_script_targeting_protected('cmd /c "%TEMP%\\evil.bat" scripts/a.py', repo) is True


@pytest.mark.integration
def test_g2_shell_tokenize_escapes_parens_and_unwrap() -> None:
    """[C-029] Copre shell_tokenize: escape, segmenti ||/&, scriptblock unwrap, parentesi e virgole."""
    from _internal.nk_hook_gate import shell_tokenize as st

    assert st._norm_cmd_verb("&('C:\\tools\\pwsh.exe')") == "pwsh"
    toks = st._tokenize_shell_tokens('echo "a\\"b`"c" \'it\'\'s\'') or []
    assert [u for _, u, _ in toks] == ["echo", 'a"b"c', "it's"]
    assert st._has_unquoted_ps_backtick_obfuscation('echo "a\\"b`c"') is False
    assert st._split_shell_segments("") == []
    segs = st._split_shell_segments('echo "a\\"b`"c" || dir & whoami')
    assert len(segs) == 3 and segs[2].startswith("&")

    unwrapped = st._unwrap_shell_subcommands('powershell -c \\"echo hi\\" && & { Set-Content a.py x }')
    assert any("Set-Content a.py x" in u for u in unwrapped)
    assert st._extract_balanced_parens("abc", 0) is None
    assert st._extract_balanced_parens("f('a\\')', \"b\\\"\")", 1)[0] == "'a\\')', \"b\\\"\""  # type: ignore[index]
    assert st._split_top_level_args("'a,b', [1, 2], {k: 1}, (3, 4)") == ["'a,b'", "[1, 2]", "{k: 1}", "(3, 4)"]


@pytest.mark.integration
def test_g2_shell_redaction_open_mask_and_ast_resolve() -> None:
    """[C-029] Copre shell_redaction: open/Path, redact/mask guardie e limiti profondita AST."""
    from _internal.nk_hook_gate import shell_redaction as sr

    assert sr._has_non_readonly_open("open('f'") is True
    assert sr._has_non_readonly_open("io.open('f', 'r')") is False
    assert sr._has_non_readonly_open("open(mode='w')") is True
    assert sr._has_non_readonly_open("os.open('f', 0)") is False
    assert sr._has_non_readonly_open("os.open('f', 1)") is True
    assert sr._has_balanced_path_mutation("Path('a'") is True

    assert ".." in sr._redact_safe_si_literals('python scripts/../a.py --prompt "si"', 'python scripts/../a.py --prompt "si"')
    assert "__SAFE_PROMPT__" not in sr._mask_balanced_prompt_payloads('python scripts/v.py --prompt="a\\";rm"', 'python scripts/v.py --prompt="a\\";rm"')
    assert "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads("python scripts/v.py --prompt='it''s ok'", "python scripts/v.py --prompt='it''s ok'")

    tree = ast.parse("p = 'scripts'\nx = p + '/a.py'\nos.system(x)")
    sym = sr.build_ast_symtab(tree)
    assert "scripts" in sr.collect_resolved_ast_hints(tree.body[2].value, sym)
    assert sr.resolve_ast_literals(tree.body[1].value, sym, depth=6) == []
    assert sr.has_unsafe_dynamic_ast(tree.body[2].value, sym, depth=0) is True


@pytest.mark.integration
def test_g2_acs_constants_win32_reparse_and_profile_merge(tmp_path: Path) -> None:
    """[C-026] Copre nk_acs_fastguard.constants: k32, reparse, cache doc e merge profili."""
    from _internal.nk_acs_fastguard import constants as fg_c

    fg_c.register_facade_module("nk_acs_fastguard")
    fg_c._reconfigure_streams()
    assert fg_c._is_reparse_or_symlink(tmp_path / "missing.json") is False
    assert fg_c._merge_profile_acs({}, "generation") is None

    merged = fg_c._merge_profile_acs(
        {"autonomous_context_shield": {"z1_tokens": 100, "fallback_steps": {"z1": 5}}, "profiles": {"custom": {"autonomous_context_shield": {"z1_tokens": 200}}}},
        "custom",
    )
    assert merged == {"z1_tokens": 200}

    cfg_dir = tmp_path / "r1" / "nk_genome" / "configs"
    cfg_dir.mkdir(parents=True)
    cfg_f = cfg_dir / "saturation_thresholds.json"
    cfg_f.write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": 90_000, "cooldown_s": 12.5}}), encoding="utf-8")
    res = fg_c._load_acs_thresholds([str(tmp_path / "r1")], profile="unknown")
    assert (res["z1_tokens"], res["cooldown_s"], res["fallback_steps"]["z1"]) == (90_000, 12.5, 150)

    if sys.platform == "win32":
        import _winapi

        assert fg_c._get_k32()[1] is not None
        tgt, junc = tmp_path / "c_tgt", tmp_path / "c_junc"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            assert fg_c._is_reparse_or_symlink(junc) is True
            assert fg_c._is_safe_dir(str(junc)) is False
            assert fg_c._stat_safe_file(str(junc)) is None
        finally:
            os.rmdir(str(junc))


@pytest.mark.integration
def test_g2_acs_constants_stdin_ready_and_read_stdin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] Copre nk_acs_fastguard.constants._read_stdin_safe e _win32_stdin_ready."""
    from _internal.nk_acs_fastguard import constants as fg_c

    monkeypatch.setattr(sys, "stdin", None)
    assert fg_c._read_stdin_safe() == ""

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    assert fg_c._read_stdin_safe() == ""
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"k": 1}'))
    assert fg_c._read_stdin_safe() == '{"k": 1}'
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False, read=lambda: (_ for _ in ()).throw(OSError("eof"))))
    assert fg_c._read_stdin_safe() == ""

    if sys.platform == "win32":
        f = tmp_path / "reg.txt"
        f.write_text("hi", encoding="utf-8")
        with open(f, "r", encoding="utf-8") as fh:
            assert fg_c._win32_stdin_ready(fh.fileno()) is True
        r_fd, w_fd = os.pipe()
        try:
            os.write(w_fd, b"x")
            assert fg_c._win32_stdin_ready(r_fd) is True
        finally:
            os.close(r_fd)
            os.close(w_fd)


@pytest.mark.integration
def test_g2_acs_state_rmw_roots_and_transcript_resolve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] Copre state_rmw: _resolve_eff_root, _resolve_hub_and_project_roots, _candidate_roots e transcript."""
    from _internal.nk_acs_fastguard import state_rmw as srw

    ws = tmp_path / "ws_srw"
    hub = ws / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    assert Path(srw._resolve_eff_root({"workspacePaths": [str(ws)]}, None)) == hub.resolve()
    assert Path(srw._resolve_hub_and_project_roots({}, str(hub))[0]) == hub.resolve()

    ext = tmp_path / "NK Proget" / "Locale" / "App"
    ext.mkdir(parents=True)
    assert srw._resolve_hub_and_project_roots({}, str(ext))[1] == str(ext.resolve())

    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    assert srw._resolve_explicit_conv_id(None, {}) is None
    assert srw._resolve_conv_id(None, {}, str(hub)).startswith("default_")
    stg = hub / ".staging"
    stg.mkdir()
    assert len(srw._candidate_roots(str(stg))) == 2

    tp = tmp_path / "tp_srw.jsonl"
    tp.write_text("{}\n", encoding="utf-8")
    assert srw._resolve_transcript_path(str(tp), {}, None) == str(tp)
    assert srw._resolve_transcript_path(str(tmp_path / "nope.jsonl"), {}, None) is None
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home_u"))
    assert srw._resolve_transcript_path(None, {}, "cid_missing") is None


@pytest.mark.integration
def test_g2_acs_state_rmw_load_save_and_mutex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] Copre state_rmw: _get_hooks_temp_dir, _reset_state_on_compaction, _load_state_with_exists, _save_state_atomic e mutex."""
    from _internal.nk_acs_fastguard import state_rmw as srw

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "rmw_tmp"))
    hdir = srw._get_hooks_temp_dir()
    assert hdir is not None and hdir.lower().endswith("nk_hooks")

    st = srw._default_state()
    st["steps"] = 10
    srw._reset_state_on_compaction(st, 512, new_epoch=2)
    assert (st["compaction_epoch"], st["checkpoint_byte_offset"], st["steps"]) == (2, 512, 0)

    sp_bad = Path(hdir) / "bad_state.json"
    sp_bad.write_text("{corrupt", encoding="utf-8")
    loaded, ex, rec = srw._load_state_with_exists(str(sp_bad))
    assert (ex, rec, loaded["version"]) == (True, True, 1)

    assert srw._save_state_atomic(None, st) == (False, "missing_state_path")
    srw._persist_state_or_warn(None, st)
    sp_ok = Path(hdir) / "ok_state.json"
    assert srw._save_state_atomic(str(sp_ok), st) == (True, None)
    assert srw._load_state_with_exists(str(sp_ok))[1:] == (True, False)

    h_mtx = srw._acquire_fastguard_mutex("cid_rmw_test")
    assert srw.is_fastguard_mutex_acquired() is True
    srw._release_fastguard_mutex(h_mtx)


@pytest.mark.integration
def test_g2_acs_evaluator_args_output_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-028] Copre evaluator: _parse_fastguard_args, _format_hook_output e fallback no-transcript z1/z2/z3."""
    from _internal.nk_acs_fastguard import evaluator as ev

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "ev_tmp"))
    with pytest.raises(SystemExit) as e_help:
        ev._parse_fastguard_args(["--help"])
    assert e_help.value.code == 0
    with pytest.raises(SystemExit) as e_bad:
        ev._parse_fastguard_args(["--event=Invalid"])
    assert e_bad.value.code == 2

    parsed = ev._parse_fastguard_args(["--event=PostInvocation", "--native-contract", "--conversation-id=c1", "--transcript=t.jsonl", "--project-root=."])
    assert parsed == ("PostInvocation", True, "c1", "t.jsonl", ".")
    assert "metadata" in ev._format_hook_output("m", "md", True)["injectSteps"][0]["systemMessage"]

    st = {"compaction_epoch": 0}
    assert "[ACS-Z1 SOFT-FOLDING]" in ev._eval_fallback_preinvocation(st, 150, {"z1": 150, "z2": 200, "z3": 250}, 0, False)["systemMessage"]
    assert "[ACS-Z2 PRE-SATURAZIONE]" in ev._eval_fallback_preinvocation(st, 200, {"z1": 150, "z2": 200, "z3": 250}, 0, False)["systemMessage"]
    assert "[ACS-Z3 CRITICO]" in ev._eval_fallback_preinvocation(st, 250, {"z1": 150, "z2": 200, "z3": 250}, 0, False)["systemMessage"]
    assert ev._eval_fallback_preinvocation(st, 250, {"z1": 150, "z2": 200, "z3": 250}, 0, False) == {}

    repo = _make_g2_repo(tmp_path)
    assert ev._evaluate_fallback_no_transcript([str(repo)], None, "PreInvocation", False) == 0
    assert ev._evaluate_fallback_no_transcript([str(repo)], "cid_fb", "PostInvocation", False) == 0
    assert "{}" in capsys.readouterr().out


@pytest.mark.integration
def test_g2_acs_evaluator_main_z2_z3_and_post_invocation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-028] Copre evaluator.main: stdin invalido, evento ignoto, subagent, Pre Z2 e Post Z3."""
    from _internal.nk_acs_fastguard import evaluator as ev

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "ev_m"))
    repo = _make_g2_repo(tmp_path)
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")

    monkeypatch.setattr(sys, "stdin", io.StringIO("{broken"))
    assert ev.main(["--project-root", str(repo)]) == 0
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"hookEventName": "Unknown"}'))
    assert ev.main(["--project-root", str(repo)]) == 0

    sub_tp = tmp_path / "sub_ev.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert ev.main(["--event", "PreInvocation", "--conversation-id", "cid_sub", "--project-root", str(repo), "--transcript", str(sub_tp)]) == 0

    tp = tmp_path / "main_ev.jsonl"
    _append_jsonl(tp, {"input_tokens": 380_000})
    capsys.readouterr()
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert ev.main(["--event", "PreInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo), "--transcript", str(tp)]) == 0
    _append_jsonl(tp, {"input_tokens": 495_000})
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert ev.main(["--event", "PostInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo), "--transcript", str(tp)]) == 0
    assert "Saturazione Critica Contesto" in capsys.readouterr().out


@pytest.mark.integration
def test_g2_vsr_cli_handlers_extract_user_and_brain_candidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-029] Copre cli_handlers: _extract_user_text_from_record, _collect_env e _collect_brain_transcript_candidates."""
    from _internal.vibe_sprint_router import cli_handlers as ch

    assert ch._extract_user_text_from_record({"type": "MODEL_RESPONSE", "content": "x"}) is None
    assert ch._extract_user_text_from_record({"user_input": ["uno", {"text": "due"}]}) == "uno\ndue"
    assert ch._extract_user_text_from_record({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>s</CONTEXT_SUMMARY>"}) is None

    monkeypatch.setenv("NK_TRANSCRIPT_PATH", str(tmp_path / "t1.jsonl"))
    monkeypatch.delenv("ANTIGRAVITY_TRANSCRIPT_PATH", raising=False)
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    assert ch._collect_env_transcript_candidates() == [tmp_path / "t1.jsonl"]

    brain = tmp_path / "brain"
    assert ch._collect_brain_transcript_candidates(brain, None) == []
    tp1 = brain / "cid_1" / ".system_generated" / "logs" / "transcript.jsonl"
    tp2 = brain / "cid_2" / ".system_generated" / "logs" / "transcript.jsonl"
    tp1.parent.mkdir(parents=True)
    tp2.parent.mkdir(parents=True)
    tp1.write_text("{}\n", encoding="utf-8")
    assert ch._collect_brain_transcript_candidates(brain, "cid_1") == [tp1]
    assert ch._collect_brain_transcript_candidates(brain, None) == [tp1]
    tp2.write_text("{}\n", encoding="utf-8")
    assert ch._collect_brain_transcript_candidates(brain, None) == []


@pytest.mark.integration
def test_g2_vsr_cli_handlers_tail_and_prompt_resolution(tmp_path: Path) -> None:
    """[C-029] Copre cli_handlers: _read_tail_user_input, _invoke_transcript_reader e _resolve_effective_cli_prompt."""
    from _internal.vibe_sprint_router import cli_handlers as ch

    assert ch._read_tail_user_input(tmp_path / "missing.jsonl") is None
    tp = tmp_path / "big_tp.jsonl"
    pad = json.dumps({"type": "MODEL_RESPONSE", "pad": "a" * 2048}) + "\n"
    tp.write_text(pad * 70 + "{bad\n" + json.dumps({"type": "USER_INPUT", "content": "ultimo"}) + "\n", encoding="utf-8")
    assert ch._read_tail_user_input(tp) == "ultimo"
    assert ch._read_latest_user_input_from_transcript(transcript_arg=str(tp)) == "ultimo"

    args = SimpleNamespace(prompt_file="missing.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], transcript=str(tp), conversation_id="c1")
    assert ch._invoke_transcript_reader(lambda p: f"1:{p}", args) == f"1:{tp}"
    assert ch._invoke_transcript_reader(lambda p, conversation_id=None: f"2:{conversation_id}", args) == "2:c1"
    with pytest.raises(FileNotFoundError):
        ch._resolve_effective_cli_prompt(args, workspace_root=tmp_path)

    args_cls = SimpleNamespace(prompt_file=None, stdin=False, classify_prompt="spiega il codice", prompt="Vibe Sprint Change", positional_prompt=[])
    assert ch._resolve_effective_cli_prompt(args_cls) == "spiega il codice"
    args_pos = SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=["analizza", "file"])
    assert ch._resolve_effective_cli_prompt(args_pos) == "analizza file"


@pytest.mark.integration
def test_g2_vsr_transcript_cli_dispatch_lint_and_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-027] Copre dispatch_router_cli: --test, missing file, --validate-generated-prompt, --meta-prompt-gate e --no-gate."""
    from _internal.vibe_sprint_router import transcript_and_cli as tc

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "vsr_t"))
    base = dict(test=False, lane_id=None, prompt_file=None, stdin=False, classify_prompt=None, prompt="Verifica lo stato in sola lettura.", positional_prompt=[], validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id="cid_cli", discovery_check=False, capsule=False, transcript=None)

    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "test": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt_file": str(tmp_path / "nope.txt")})) == 1
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "__USE_PROMPT__", "json": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "!diretto modifica scripts/a.py"})) == 1
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True, "compact": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "no_gate": True, "prompt": "modifica scripts/a.py"})) == 0
    out = capsys.readouterr().out
    assert "[L0-COMPACT]" in out and "[META-PROMPT-GATE]" in out


@pytest.mark.integration
def test_g2_vsr_transcript_cli_dispatch_files_intent_and_capsule(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-027] Copre dispatch_router_cli: --files, --changed-lines, --mode, --classify-prompt, --capsule e ready."""
    from _internal.vibe_sprint_router import transcript_and_cli as tc

    base = dict(test=False, lane_id=None, prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id=None, discovery_check=False, capsule=False, transcript=None)

    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "files": ["scripts/nk_hook_gate.py", "missing_f.py"], "changed_lines": 200, "mode": "mode_c", "capsule": True, "json": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "files": ["missing_f.py"]})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "classify_prompt": "spiega architettura", "capsule": True, "json": False})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "capsule": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**base)) == 0
    out = capsys.readouterr().out
    assert "VibeSprintRouter CLI ready" in out and "NK-VIBE-SPRINT-SPEC" in out


@pytest.mark.integration
def test_g2_vsr_prompt_linter_passive_handoff_t12_valid_and_invalid() -> None:
    """[C-028] Copre prompt_linter.is_passive_state_handoff su T12 valido, fence aperto, sha mancante e mutazioni."""
    from _internal.nk_common.epistemic_firewall_patterns import T12_END, T12_START
    from _internal.vibe_sprint_router import prompt_linter as pl

    assert pl.is_passive_state_handoff("") is False
    valid_t12 = f"{T12_START}\n### 1. Stato\n- **Staging:** .staging/ok.py\n{T12_END}"
    assert pl.is_passive_state_handoff(valid_t12) is True

    bad_fence = f"{T12_START}\n### 1. Stato\n```python\nx = 1\n{T12_END}"
    bad_sha = f"{T12_START}\n### 1. Stato\n- **SHA256:** missing\n{T12_END}"
    bad_mut = f"{T12_START}\n### 1. Stato\nDevi modificare il file scripts/a.py\n{T12_END}"
    bad_v2 = "handoff_v2: fake\n<!-- [NK-ANCHOR:HANDOFF_V2_PASSIVE_START] -->\n{}"
    assert pl.is_passive_state_handoff(bad_fence) is False
    assert pl.is_passive_state_handoff(bad_sha) is False
    assert pl.is_passive_state_handoff(bad_mut) is False
    assert pl.is_passive_state_handoff(bad_v2) is False


@pytest.mark.integration
def test_g2_vsr_prompt_linter_anti_loop_and_role_conflicts() -> None:
    """[C-028] Copre _is_anti_loop_confirmation, _detect_prompt_role_conflicts, _make_lint_violation e firewall merge."""
    from _internal.vibe_sprint_router import prompt_linter as pl

    assert pl._is_anti_loop_confirmation("x " * 140) is False
    assert pl._is_anti_loop_confirmation("ok. passa al prossimo") is False
    assert pl._is_anti_loop_confirmation("ok") is True
    assert pl._is_anti_loop_confirmation("procedi con tutto quello che serve per finire sempre ogni cosa adesso grazie") is False
    assert pl._is_anti_loop_confirmation("esegui il refactor") is False

    assert pl._detect_prompt_role_conflicts("") == []
    assert len(pl._detect_prompt_role_conflicts("Opera come NK-Ideator e NK-Orchestrator")) == 1
    assert pl._detect_prompt_role_conflicts("NK-Oracle-Evaluator usa invoke_subagent per modifica scripts/a.py") == []
    assert len(pl._detect_prompt_role_conflicts("NK-Ideator", has_write_override=True)) == 1

    rec = pl._make_lint_violation("AP-99", "ALTA", "msg", rule="RULE-X")
    assert rec["rule"] == "RULE-X"
    lint_fw = pl.lint_nk_prompt("```python\nx = 1", mode="auto")
    assert lint_fw["passed"] is False and lint_fw["violations_count"] >= 1


@pytest.mark.integration
def test_g2_vsr_stt_normalize_splits_and_corrections() -> None:
    """[C-029] Copre stt_normalize: backtick CamelCase, autocorrezioni multiple, bypass e input vuoto."""
    from _internal.vibe_sprint_router import stt_normalize as sn

    empty = sn.normalize_voice_stt_input_impl(None, "   ")
    assert (empty["cleaned_prompt"], empty["bypass_requested"]) == ("", False)

    res = sn.normalize_voice_stt_input_impl(None, "eseguiTest anzi no leggiConfig su `MyClassName`")
    assert "`MyClassName`" in res["cleaned_prompt"]
    assert "leggi Config" in res["cleaned_prompt"]
    assert len(res["voice_corrections_applied"]) >= 1

    bypass = sn.normalize_voice_stt_input_impl(None, "!diretto verificaStato")
    assert bypass["bypass_requested"] is True and "verifica Stato" in bypass["cleaned_prompt"]


@pytest.mark.integration
def test_g2_vsr_intent_track_and_write_intent_edge_cases() -> None:
    """[C-029] Copre intent_track_classifier e write_intent su negazioni e comandi esplicativi."""
    from _internal.vibe_sprint_router import intent_track_classifier as itc
    from _internal.vibe_sprint_router import write_intent as wi

    assert itc.classify_intent_track("verifica audit read-only senza modificare") == "CONTROL"
    assert itc.classify_intent_track("aggiorna documentazione SKILL.md STE100") == "DOC_SPEC"
    assert itc.classify_intent_track("refactoring e ottimizzazione performance") == "OPTIMIZATION"
    assert itc.classify_intent_track("implementa nuova feature backend") == "IMPROVEMENT"
    assert itc.resolve_intent_track_profile("CONTROL") == "code_rsi"
    assert itc.resolve_intent_category("DOC_SPEC") == "SPEC_DOC"

    assert wi._analyze_write_intent("non modificare alcun file") == (False, True)
    assert wi._analyze_write_intent("crea nuovo test unitario in .staging") == (True, False)
    assert wi._has_destructive_shell_command("cosa fa il comando del?") is False
    assert wi._has_destructive_shell_command("Remove-Item -Recurse -Force scripts/") is True


@pytest.mark.integration
def test_g2_acs_state_rmw_and_constants_extra_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-028] Copre rami residui di nk_acs_fastguard.constants e state_rmw."""
    from _internal.nk_acs_fastguard import constants as fg_c
    from _internal.nk_acs_fastguard import state_rmw as srw

    monkeypatch.setattr(srw.time, "sleep", lambda _s: None)

    bad_dir = tmp_path / "bad_cfg" / "nk_genome" / "configs"
    bad_dir.mkdir(parents=True)
    (bad_dir / "saturation_thresholds.json").write_text("{bad_json", encoding="utf-8")
    assert fg_c._load_parsed_thresholds_doc([str(tmp_path / "bad_cfg")]) is None

    assert srw._is_valid_conv_id("x" * 65) is False
    assert srw._is_valid_conv_id("bad/id") is False
    assert srw._is_valid_conv_id("ok_id-1") is True

    dir_target = tmp_path / "dir_as_target"
    dir_target.mkdir()
    ok_s, err_s = srw._save_state_atomic(str(dir_target), srw._default_state())
    assert ok_s is False and err_s is not None
