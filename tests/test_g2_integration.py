# -*- coding: utf-8 -*-
"""Grid G2 Integration Tests: Stop Evidence, Integrity Anchor Sync & HookGate CLI (C-024, C-030, C-076, C-082, C-083)."""

from __future__ import annotations

import ast
import hashlib
import hmac
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module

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


def _make_min_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in ("scripts/pkg", "tests", ".staging"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    return repo


def _resolve_hook_gate_script() -> Path:
    here_root = Path(__file__).resolve().parent.parent
    if here_root != WORKSPACE_ROOT.resolve() and (here_root / "scripts" / "nk_hook_gate.py").is_file():
        return here_root / "scripts" / "nk_hook_gate.py"
    stg_s = WORKSPACE_ROOT / ".staging" / "scripts" / "nk_hook_gate.py"
    return stg_s if stg_s.is_file() else (WORKSPACE_ROOT / "scripts" / "nk_hook_gate.py")


def _run_hook_cli(
    args: list[str], stdin_data: str, env: Dict[str, str], cwd: Path
) -> tuple[int, Dict[str, Any]]:
    script = _resolve_hook_gate_script()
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


def test_g2_c024_integrity_anchor_sync_cache_and_chain(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C-024: Verify integrity_anchor_sync SessionStart HMAC cache hit/invalidation and Commit Train chain."""
    from _internal.nk_common.commit_train_store import append_commit_train_entry
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    key_p = tmp_path / "ct_hmac.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))
    repo = _make_integration_repo(tmp_path)

    mtimes = iaf.collect_watched_tree_mtimes(repo)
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

    snap1, hit1 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1000.0)
    snap2, hit2 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1005.0)
    assert (hit1, hit2, snap1["chain_anchor_sha256"] == snap2["chain_anchor_sha256"]) == (False, True, True)

    (repo / ".agents" / "hooks.json").write_text('{"version": 2}\n', encoding="utf-8")
    snap3, hit3 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1010.0)
    assert hit3 is False and snap3["hooks_json_sha256"] != snap1["hooks_json_sha256"]

    (repo / "scripts" / "app.py").write_text("VAL = 2\n", encoding="utf-8")
    cur_snap = iaf.attach_commit_train_anchor_fields(repo, _compute())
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
    ok_adv, status_adv, meta_adv = iaf.verify_valid_advanced_anchor(
        repo, snap1, cur_snap, oracle_lock_violations=[], history_violations=[], key_path=key_p
    )
    assert (ok_adv, status_adv, meta_adv["advanced_to_seq"]) == (True, "VALID_ADVANCED", 1)

    ok_fail, status_fail, _ = iaf.verify_valid_advanced_anchor(
        repo, snap1, cur_snap, oracle_lock_violations=["tampered"], history_violations=[], key_path=key_p
    )
    assert (ok_fail, status_fail) == (False, "VIOLATION")


def _cli_ns(**overrides: Any) -> SimpleNamespace:
    base: Dict[str, Any] = {
        "subcommand": "probe", "event": "PreToolUse", "native_contract": False,
        "conversation_id": "cid_cd", "project_root": None, "target": "", "command": "",
        "content": "", "init": False, "check": False, "shadow": False,
        "strict_external": False, "enforce_stop": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _dispatch_hook_cli_inproc(
    cd: Any, hooks_tmp: Path, env: Dict[str, str], payload: str, **ns_kw: Any
) -> tuple[int, Dict[str, Any]]:
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOOKS_TEMP_DIR", str(hooks_tmp / "nk_hooks"))
        mp.setenv("LOCALAPPDATA", env.get("LOCALAPPDATA", str(hooks_tmp)))
        buf = io.StringIO()
        mp.setattr(sys, "stdout", buf)
        mp.setattr(sys, "stdin", io.StringIO(payload))
        rc = cd.dispatch_hook_cli(_cli_ns(**ns_kw))
    raw = buf.getvalue().strip()
    return rc, json.loads(raw) if raw else {}


def test_g2_c030_nk_hook_gate_cli_dispatch_e2e_and_fast_stat(tmp_path: Path, isolated_nk_ws_factory: Any) -> None:
    """C-030: Verify nk_hook_gate.py CLI dispatch end-to-end stdin JSON, native contract, and fast-stat."""
    from _internal.nk_hook_gate import cli_dispatch as cd

    env, hooks_tmp, _ = isolated_nk_ws_factory("cli_g2")
    env["NK_MODEL_PROFILE"] = "generation"
    repo = _make_integration_repo(tmp_path)

    rc_ss, out_ss = _run_hook_cli(
        ["session-start", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)],
        "{}",
        env,
        repo,
    )
    assert (rc_ss, out_ss) == (0, {})
    assert (hooks_tmp / "nk_hooks" / "cid_30_integrity.json").is_file()

    bad_payload = json.dumps({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo x > "NK Proget/Online/x.py"'}})
    rc_bad, out_bad = _run_hook_cli(
        ["write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)],
        bad_payload,
        env,
        repo,
    )
    assert (rc_bad, out_bad["decision"], "NK Proget/Online/" in out_bad["reason"]) == (0, "deny", True)

    ro_payload = json.dumps({"tool_name": "read_file", "tool_input": {"AbsolutePath": str(repo / "scripts" / "app.py")}})
    rc_ro, out_ro = _dispatch_hook_cli_inproc(cd, hooks_tmp, env, ro_payload, subcommand="write-gate", event="PreToolUse", native_contract=True, conversation_id="cid_30", project_root=str(repo))
    rc_mal, out_mal = _dispatch_hook_cli_inproc(cd, hooks_tmp, env, "{broken", subcommand="write-gate", event="PreToolUse", native_contract=True, conversation_id="cid_30", project_root=str(repo))
    rc_pr, out_pr = _dispatch_hook_cli_inproc(cd, hooks_tmp, env, '{"ok": 1}', subcommand="probe", event="PostToolUse", conversation_id="cid_30", project_root=str(repo))
    assert (rc_ro, out_ro, rc_mal, out_mal["decision"], rc_pr, out_pr) == (0, {"decision": "allow"}, 0, "deny", 0, {})
    assert any(p.name.startswith("cid_30") for p in (hooks_tmp / "nk_hooks").iterdir())


def test_g2_c024_stop_evidence_resumed_offset_and_idle_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026] Copre stop_evidence: resumed offset, tail > 512KB, anchor meta e thresholds."""
    from _internal.nk_hook_gate import json_io as jio, stop_evidence as se

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "se_tmp"))
    hooks_dir = Path(jio._get_hooks_temp_dir_str())
    repo = _make_g2_repo(tmp_path)

    tp = tmp_path / "tp_res.jsonl"
    tp.write_text(json.dumps({"input_tokens": 500}) + "\n", encoding="utf-8")
    jio._write_json_atomic_safe(hooks_dir / "fastguard_cid_se.json", {"byte_offset": tp.stat().st_size, "last_actual_tokens": 500, "steps": 2, "compaction_epoch": 1})
    assert se._stop_read_tokens_and_epoch(tp, "cid_se") == (500, 2, 1)
    with open(tp, "a", encoding="utf-8") as fh:
        fh.write("{corrupt\n[1, 2]\n" + json.dumps({"type": "COMPACTION", "source": "SYSTEM", "compacted": True}) + "\n" + json.dumps({"actual_context_tokens": 900}) + "\n")
    big_tp = tmp_path / "big_se.jsonl"
    big_tp.write_text((json.dumps({"input_tokens": 42, "pad": "a" * 4096}) + "\n") * 140, encoding="utf-8")
    assert (se._stop_read_tokens_and_epoch(tp, "cid_se"), se._stop_read_tokens_and_epoch(big_tp, "cid_big")) == ((900, 1, 2), (42, 126, 0))

    anc = repo / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    empty_f, nondict_f = tmp_path / "empty.jsonl", tmp_path / "nondict.jsonl"
    empty_f.write_text("", encoding="utf-8")
    nondict_f.write_text("[1, 2]\n", encoding="utf-8")
    pad_row = json.dumps({"event": "OTHER", "pad": "z" * 200}) + "\n"
    anc.write_text(pad_row * 8 + "{bad\n" + json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-PROMO", "turn": 3, "timestamp_ns": 2000}) + "\n", encoding="utf-8")
    (repo / "nk_tracking" / "sessions" / "cid_s").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_s" / "session_anchor.jsonl", {"milestone_id": "M-LOC", "timestamp_ns": 1000, "turn": 2})

    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": True, "z2_steps": -1}}), encoding="utf-8")
    stg_cfg = repo / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json"
    stg_cfg.parent.mkdir(parents=True, exist_ok=True)
    stg_cfg.write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": 111000, "z2_steps": 88}}), encoding="utf-8")
    thr_stg = se._stop_load_idle_thresholds(repo)
    stg_cfg.unlink()
    thr_def = se._stop_load_idle_thresholds(repo)

    got = [
        se._stop_read_tail_dicts(tmp_path / "missing.jsonl"), se._stop_read_tail_dicts(empty_f), se._stop_read_tail_dicts(nondict_f),
        len(se._stop_read_tail_dicts(anc, max_bytes=512)) >= 1,
        se._stop_read_anchor_meta([repo], {}, conv_id="auto", default_turn=0),
        se._stop_read_anchor_meta([repo], {}, conv_id="cid_s", default_turn=1),
        se._stop_read_anchor_meta([tmp_path / "no_repo"], {}, conv_id="cid_s"),
        thr_stg, thr_def,
    ]
    assert got == [[], [], [], True, ("M-PROMO", 3), ("M-PROMO", 2), ("NK-ACS-AUTO", 1), (111000, 88), (250_000, 150)]


def test_g2_stop_evidence_deep_tokens_and_idle_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026] Copre stop_evidence: token error fallback, subagent checkpoint, cooldown e WAL guard."""
    from _internal.nk_hook_gate import json_io as jio, stop_evidence as se

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "se_ckpt"))
    hooks_ckpt = Path(jio._get_hooks_temp_dir_str())
    repo = _make_g2_repo(tmp_path, "r3_sub")

    tp0, tp_mixed = tmp_path / "empty_se.jsonl", tmp_path / "mixed_se.jsonl"
    tp0.write_text("", encoding="utf-8")
    tp_mixed.write_text('\n{bad\n[1,2]\n{"type":"COMPACTION","source":"SYSTEM","compacted":true}\n{"input_tokens":42}\n', encoding="utf-8")
    sess_d = repo / "nk_tracking" / "sessions" / "cid_r3"
    sess_d.mkdir(parents=True, exist_ok=True)
    _append_jsonl(sess_d / "session_anchor.jsonl", {"milestone_id": "M-R3", "turn": 2}, {"milestone_id": ""})

    def _raise_io(*_a: Any, **_k: Any) -> Any:
        raise OSError("io")

    def _raise_rt(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("x")

    res0, res_m, res_miss = se._stop_read_tokens_and_epoch(tp0, "cid_r3"), se._stop_read_tokens_and_epoch(tp_mixed, "cid_r3"), se._stop_read_tokens_and_epoch(tmp_path / "missing_se.jsonl", "cid_r3")
    monkeypatch.setattr(se, "open", _raise_io, raising=False)
    res_err = se._stop_read_tokens_and_epoch(tp_mixed, "cid_r3")
    monkeypatch.delattr(se, "open", raising=False)

    fake_tp = tmp_path / "sub_tp.jsonl"
    fake_tp.write_text('{"input_tokens": 200000}\n', encoding="utf-8")
    monkeypatch.setitem(sys.modules, "nk_transcript_tools", SimpleNamespace(locate_transcript=lambda _r, _c: ({"transcript_path": str(fake_tp)}, 0), is_subagent_transcript_file=lambda _p: True))
    se._maybe_spawn_stop_idle_checkpoint("cid_r3", repo, None, {})
    monkeypatch.setitem(sys.modules, "nk_transcript_tools", SimpleNamespace(locate_transcript=_raise_rt))
    se._maybe_spawn_stop_idle_checkpoint("cid_r3", repo, None, {})
    monkeypatch.delitem(sys.modules, "nk_transcript_tools", raising=False)

    tp_c = tmp_path / "tp_ckpt.jsonl"
    tp_c.write_text(json.dumps({"input_tokens": 200_000}) + "\n", encoding="utf-8")
    jio._write_json_atomic_safe(hooks_ckpt / "fastguard_cid_c.json", {"z2_last_spawn_epoch": 0, "z2_last_spawn_ts": time.time()})
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp_c, {})
    (hooks_ckpt / "fastguard_cid_c.json").unlink()
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "busy.wal").write_text("1", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("default_x", repo, None, {})
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp_c, {})

    monkeypatch.setattr(se, "_WORKSPACE_ROOT", tmp_path / "no_cfg")
    idle_fb = se._stop_load_idle_thresholds(tmp_path / "no_cfg")

    got = [res0, res_m, res_miss, res_err, se._stop_parse_iso_ns({"timestamp": "bad-iso"}), idle_fb, se._stop_read_anchor_meta([repo], {}, conv_id="cid_r3")[0], se._stop_is_batch_mutex_or_wal_busy([repo, repo]), not (hooks_ckpt / "stop_ckpt_cid_c.json").exists()]
    assert got == [(0, 0, 0), (42, 1, 1), (0, 0, 0), (0, 0, 0), 0, (250_000, 150), "M-R3", True, True]


def _collect_swd_override_cases(sp: Any, swd: Any, repo: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[list[Any], list[Any]]:
    toks = sp._tokenize_shell_tokens(f'python scripts/win32_2pc_engine.py --repo-root "{repo}" --staging-dir=.staging --lane-id la --override-reason "valid reason"') or []
    monkeypatch.setenv("NK_GOVERNANCE_TOKEN", "tok123")
    (repo / ".staging" / "lanes" / "la").mkdir(parents=True, exist_ok=True)
    got = [
        swd._is_allowed_script_parent("", repo),
        swd._is_allowed_script_parent("scratch/run.py", repo),
        swd._is_allowed_script_parent(".staging/scripts/a.py", repo),
        swd._is_allowed_script_parent("scripts/win32_2pc_engine.py", repo),
        swd._extract_cli_flag_value(toks, "--staging-dir"),
        swd._extract_cli_flag_value(toks, "--lane-id"),
        swd._extract_cli_flag_value(toks, "--missing"),
        swd._has_valid_reason_and_token(None),
        swd._has_valid_reason_and_token(toks),
        len(swd._resolve_override_staging_sha(toks, repo)),
    ]
    exp = [False, False, False, True, ".staging", "la", "", None, ("valid reason", "tok123"), 64]
    return got, exp


def test_g2_swd_sap_governance_override_and_script_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-022][C-029] Copre shell_write_detector e shell_ast_paths (_find_invoked_script_index e temp scripts)."""
    from _internal.nk_common.io import compute_staging_manifest_sha256
    from _internal.nk_hook_gate import shell_parser as sap, shell_parser as sp, shell_write_detector as swd
    from _internal.win32_2pc_engine.governance_auth import ensure_governance_hmac_key, mint_governance_token

    repo = _make_g2_repo(tmp_path)
    got_ov, exp_ov = _collect_swd_override_cases(sp, swd, repo, monkeypatch)
    assert got_ov == exp_ov

    key_p = ensure_governance_hmac_key(tmp_path / "gov.key")
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "1")
    stg_sha = compute_staging_manifest_sha256(repo / ".staging", reject_symlinks=True, exclude_lanes=True)
    tok = mint_governance_token("valid reason 123", key_path=key_p, token_version="v2", staging_manifest_sha256=stg_sha)
    ok_cmd = f'python "{repo / "scripts" / "win32_2pc_engine.py"}" --repo-root "{repo}" --allow-governance-override --override-reason "valid reason 123" --governance-token "{tok}"'
    swd_chk = [
        swd._is_authorized_governance_override_cmd(ok_cmd, repo),
        swd._check_governance_override_denial(ok_cmd, ok_cmd, repo),
        swd._is_authorized_governance_override_cmd("python scripts/other.py --allow-governance-override", repo),
        swd._is_authorized_governance_override_cmd("python .staging/scripts/win32_2pc_engine.py --allow-governance-override", repo),
        swd._check_governance_override_denial("$env:NK_LANE_ID='x'", "$env:NK_LANE_ID='x'", repo)["reason_code"],
        swd._check_governance_override_denial("python scripts/x.py --allow-governance-override", "python scripts/x.py --allow-governance-override", repo)["reason_code"],
        swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --check; echo hi", repo),
        swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --check", repo),
    ]
    assert swd_chk == [True, None, False, False, "UNAUTHORIZED_GOVERNANCE_OVERRIDE", "UNAUTHORIZED_GOVERNANCE_OVERRIDE", False, True]

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    tdir = tmp_path / "sap_t2"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))
    idx_got = [sap._find_invoked_script_index(["python", "-c", "print(1)"], 0, "python"), sap._find_invoked_script_index(["python", "-W", "ignore", "run.py"], 0, "python"), sap._find_invoked_script_index(["pwsh", "-ep", "Bypass", "-File", "a.ps1"], 0, "pwsh"), sap._find_invoked_script_index(["pwsh", "-Command", "dir"], 0, "pwsh"), sap._find_invoked_script_index(["cmd", "/c", "/q", "run.bat"], 0, "cmd"), sap._find_invoked_script_index(["bash", "run.sh"], 0, "bash")]
    tmp_got = (sap._has_unstaged_temp_script_targeting_protected("", repo), sap._has_unstaged_temp_script_targeting_protected('& python "%TEMP%\\win32_2pc_engine.py"', repo), sap._has_unstaged_temp_script_targeting_protected('pwsh -File "%TEMP%\\note.txt"', repo), sap._has_unstaged_temp_script_targeting_protected('cmd /c "%TEMP%\\evil.bat" scripts/a.py', repo))
    assert (idx_got, tmp_got) == ([None, 3, 4, None, 3, None], (False, True, False, True))


def test_g2_vsr_transcript_cli_dispatch_matrix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-027] Copre dispatch_router_cli: --test, lint, gate, --files, --changed-lines, --capsule e ready."""
    from _internal.vibe_sprint_router import router_core as rc

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "vsr_t"))
    base = dict(test=False, lane_id=None, prompt_file=None, stdin=False, classify_prompt=None, prompt="Verifica lo stato in sola lettura.", positional_prompt=[], validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id="cid_cli", discovery_check=False, capsule=False, transcript=None)

    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "test": True})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt_file": str(tmp_path / "nope.txt")})) == 1
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "__USE_PROMPT__", "json": True})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "!diretto modifica scripts/a.py"})) == 1
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True, "compact": True})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "no_gate": True, "prompt": "modifica scripts/a.py"})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "files": ["scripts/nk_hook_gate.py", "missing_f.py"], "changed_lines": 200, "mode": "mode_c", "capsule": True, "json": True})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "files": ["missing_f.py"]})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "classify_prompt": "spiega architettura", "capsule": True})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "capsule": True})) == 0
    assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "conversation_id": None})) == 0
    out = capsys.readouterr().out
    assert "[L0-COMPACT]" in out and "[META-PROMPT-GATE]" in out and "VibeSprintRouter CLI ready" in out and "NK-VIBE-SPRINT-SPEC" in out


def _seed_wd2_active_session(repo: Path, key_path: Path) -> None:
    import hmac as _hmac
    from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256

    key_path.write_bytes(b"z" * 32)
    stg = repo / ".staging"
    (stg / "ok.py").write_text("OK = 1\n", encoding="utf-8")
    ts_dir = repo / "nk_tracking" / "tensor_sessions"
    ts_dir.mkdir(parents=True, exist_ok=True)
    body = {
        "session_id": "S_WD2", "accepted": True,
        "issued_at": time.time() - 1.0, "expires_at": time.time() + 300.0,
        "staging_manifest_sha256": compute_staging_manifest_sha256(stg, exclude_lanes=True),
    }
    body["hmac_sha256"] = _hmac.new(b"z" * 32, canonical_json_bytes(body), hashlib.sha256).hexdigest()
    (ts_dir / "ACTIVE.json").write_text(json.dumps(body), encoding="utf-8")


def _wd2_build_cmd_matrix(temp_dir: Path) -> Tuple[Tuple[str, str], ...]:
    evil_w, evil_s, ok_s = temp_dir / "evil_w.py", temp_dir / "evil_s.ps1", temp_dir / "ok_s.ps1"
    return (
        ('python -c "import _internal.win32_2pc_engine"', "deny"),
        ('python -c "from _internal.nk_common.oracle_lock import verify_oracle_lock"', "deny"),
        ('python -c "import tensor_rsi"', "deny"),
        ('python -c "def bad(:"', "deny"),
        (f'pythonw "{evil_w}"', "deny"),
        (f'pyw "{evil_w}"', "deny"),
        ("python -m zipfile -c scripts/evil.zip scripts/pkg/a.py", "deny"),
        ("python -Bm tarfile -c scripts/evil.tar scripts/pkg/a.py", "deny"),
        ("python -m http.server 8000", "deny"),
        (f'pwsh -File "{evil_s}"', "deny"),
        (f'pwsh -File "{ok_s}"', ""),
        ('Set-Content %LOCALAPPDATA%\\nk_hub\\hmac.key "x"', "deny"),
        ("echo x > %LOCALAPPDATA%/nk_holdout/canary.py", "deny"),
        ('python -c "import os; open(os.environ[\'LOCALAPPDATA\'] + \'/nk_hub/k.key\', \'w\')"', "deny"),
        ('[scriptblock]::Create("Set-Content scripts/pkg/a.py x")', "deny"),
        ("icm -ScriptBlock { Set-Content scripts/pkg/a.py x }", "deny"),
        ('saps python "scripts/pkg/a.py"', "deny"),
        ("start notepad scripts/pkg/a.py", "deny"),
        ("Start-Transcript scripts/pkg/a.py", "deny"),
        ('[IO.FileStream]::new("scripts/pkg/a.py", "Create")', "deny"),
        ('[IO.FileInfo]::new("scripts/pkg/a.py").OpenWrite()', "deny"),
        ('$helper::Create("scripts/pkg/a.py")', "deny"),
        ('Set-Content $target_var "evil"', "deny"),
        ('cmd /c set "NK_ALLOW_GOVERNANCE_OVERRIDE=1"', "deny"),
        ("si Env:NK_LANE_ID x", "deny"),
        ('$env:PYTHONPYCACHEPREFIX="C:/evil"', "deny"),
        ('powershell -c "cmd /c \'Set-Content scripts/pkg/a.py x\'"', "deny"),
        ('python -c "tmp = 1; print(tmp)"', ""),
        ('python -c "import shutil; shutil.copy(\'scripts/pkg/a.py\', \'.staging/a_copy.py\')"', ""),
        ("python -O .staging/ok_ro.py", ""),
        ("rg -a pattern scripts/", ""),
        ("python -B -u scripts/platform_runner.py --pytest-isolated --targets tests/test_g2_fast.py", ""),
        ('Set-Content %TMP%\\ok.txt "hi"', ""),
        ('python -c "import os; open(os.environ[\'TEMP\'] + \'/ok.txt\', \'w\')"', ""),
        ('rg "foo" scripts/; Set-Content %TEMP%\\r.txt "ok"', ""),
        ('Set-Content .staging/x.py "1"\npython -c "open(\'.staging/y.py\', \'w\')"', ""),
        (f'git -C "{temp_dir}" status', ""),
    )


def _wd2_build_ast_matrix() -> Tuple[Tuple[str, str], ...]:
    return (
        ("from pathlib import Path\nopen(Path('.staging') / '/scripts/pkg/a.py', 'w')", "deny"),
        ("from pathlib import Path\n(Path('.staging') / '\\\\scripts\\\\pkg\\\\a.py').write_text('x')", "deny"),
        ("from pathlib import Path\n(Path('.staging') / 'C:/repo/scripts/pkg/a.py').write_text('x')", "deny"),
        ("from pathlib import Path\n(Path('.staging') / 'sub/ok.py').write_text('x')", ""),
        ("for p in ('scripts/pkg/a.py',):\n    open(p, 'w')", "deny"),
        ("async def f():\n    async for p in ['scripts/pkg/a.py']:\n        open(p, 'w')", "deny"),
        ("if (p := 'scripts/pkg/a.py'):\n    open(p, 'w')", "deny"),
        ("p, _ = 'scripts/pkg/a.py', 'y'\nopen(p, 'w')", "deny"),
        ("import sqlite3 as sq\nsq.connect('scripts/a.db')", "deny"),
        ("compile('print(1)', 'x', 'exec')", "deny"),
        ("import logging\nlogging.FileHandler('scripts/pkg/a.py')", "deny"),
        ("import os\nos.symlink('.staging/a.py', 'scripts/pkg/a.py')", "deny"),
        ("import os\nos.chmod('scripts/pkg/a.py', 0o777)", "deny"),
        ("import os\nos.truncate('scripts/pkg/a.py', 0)", "deny"),
    )


def _wd2_collect_cmd_ast_mismatches(tc: Any, aig: Any, cc: Any, repo: Path, temp_dir: Path) -> list[str]:
    errs: list[str] = []
    if not cc.build_command_context('echo ok && python -c "print(1)').any_unbalanced_quotes:
        errs.append("unbal_py")
    if not cc.build_command_context('powershell -c "echo \\"a; Set-Content scripts/a.py x"').any_unbalanced_quotes:
        errs.append("unbal_ps")
    if not cc.build_command_context("powershell -c 'powershell -c \"echo 1\"'", max_depth=1).unwrap_depth_exceeded:
        errs.append("unwrap_depth")
    if cc.build_command_context("@'\nSet-Content scripts/a.py x\n'@").any_unbalanced_quotes:
        errs.append("here_string")
    if "Set-Content .staging/ok.py x" not in cc.build_command_context('cmd /c "Set-Content .staging/ok.py x"').unwrapped:
        errs.append("cmd_unwrap")
    if aig._is_anchored_staging_hint("scripts/.staging/a.py"):
        errs.append("anchored_stg")
    for cmd, exp_dec in _wd2_build_cmd_matrix(temp_dir):
        if str(tc._classify_protected_target("", cmd, repo).get("decision") or "") != exp_dec:
            errs.append(f"cmd:{cmd}")
    for src, exp_dec in _wd2_build_ast_matrix():
        if str((aig.inspect_python_source_mutations(src, repo) or {}).get("decision") or "") != exp_dec:
            errs.append(f"ast:{src}")
    return errs


def _wd2_setup_v5_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Path, Path]:
    repo = _make_g2_repo(tmp_path)
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    temp_dir, local_app = tmp_path / "wd2_tmp", tmp_path / "wd2_local"
    temp_dir.mkdir(parents=True)
    local_app.mkdir(parents=True)
    (temp_dir / "evil_w.py").write_text("open('scripts/pkg/a.py', 'w')\n", encoding="utf-8")
    (temp_dir / "evil_s.ps1").write_text("Set-Content scripts/pkg/a.py 'x'\n", encoding="utf-8")
    (temp_dir / "ok_s.ps1").write_text("Get-Content scripts/pkg/a.py\n", encoding="utf-8")
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    return repo, temp_dir


def test_g2_wd2_hook_gate_s_flag_and_v5_matrix(
    tmp_path: Path, isolated_nk_ws_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[W_D2] Esegue python -S -B -u su nk_hook_gate.py e matrice Hook Gate v5 CommandContext/EX-01..06/AST."""
    import _internal.nk_hook_gate as cc
    from _internal.nk_hook_gate import ast_inline_guard as aig, target_classifier as tc

    env, _hooks_tmp, _ = isolated_nk_ws_factory("wd2_sub_s")
    repo = _make_integration_repo(tmp_path, "wd2_repo_s")
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    local_app = tmp_path / "wd2_local_s"
    local_app.mkdir(parents=True)
    env["LOCALAPPDATA"] = str(local_app)
    env["NK_TENSOR_RSI_HMAC_KEY_PATH"] = str(tmp_path / "wd2_t.key")
    _seed_wd2_active_session(repo, tmp_path / "wd2_t.key")

    hook_script = _resolve_hook_gate_script()
    cases = (
        ({"tool_name": "run_command", "tool_input": {"CommandLine": 'python -c "import win32_2pc_engine"'}}, "deny"),
        ({"tool_name": "run_command", "tool_input": {"CommandLine": 'python -c "from pathlib import Path; (Path(\'.staging\')/\'/scripts/app.py\').write_text(\'x\')"'}}, "deny"),
        ({"tool_name": "run_command", "tool_input": {"CommandLine": 'python -c "def bad(:"'}}, "deny"),
        ({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(local_app / "nk_hub" / "k.key")}}, "deny"),
        ({"tool_name": "run_command", "tool_input": {"CommandLine": '$env:PYTHONPYCACHEPREFIX="C:/evil"'}}, "deny"),
        ({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / ".staging" / "ok.py")}}, "allow"),
        ({"tool_name": "run_command", "tool_input": {"CommandLine": "python scripts/win32_2pc_engine.py --promote-staging --repo-root . --milestone M1"}}, "allow"),
        ({"tool_name": "run_command", "tool_input": {"CommandLine": "rg -a pattern scripts/"}}, "allow"),
    )
    batch_code = (
        f"import io, json, runpy, sys; from pathlib import Path; "
        f"sys.path.insert(0, {str(hook_script.parent)!r}); r = Path({str(repo)!r}); cases = json.loads({json.dumps(cases)!r}); "
        f"sys.argv = [{str(hook_script)!r}, 'write-gate', '--event', 'PreToolUse', '--native-contract', '--conversation-id', 'cid_s_sub', '--project-root', str(r)]; "
        "sys.stdin = io.StringIO(json.dumps(cases[0][0])); out = io.StringIO(); orig_out = sys.stdout; sys.stdout = out\n"
        "try:\n runpy.run_path(sys.argv[0], run_name='__main__')\nexcept SystemExit as e:\n assert e.code in (0, None)\nfinally:\n sys.stdout = orig_out\n"
        "assert json.loads(out.getvalue().strip() or '{}')['decision'] == cases[0][1]\n"
        "import nk_hook_gate as hg; assert 'pydantic' not in sys.modules and all(hg.evaluate_pre_tool_use(p, project_root=r, conv_id='cid_s_sub').get('decision', 'allow') == exp for p, exp in cases)"
    )
    proc = subprocess.run([sys.executable, "-S", "-B", "-u", "-c", batch_code], text=True, encoding="utf-8", capture_output=True, env=env, cwd=str(repo), timeout=20)
    assert proc.returncode == 0, proc.stderr

    repo_v5, temp_dir = _wd2_setup_v5_env(tmp_path, monkeypatch)
    assert _wd2_collect_cmd_ast_mismatches(tc, aig, cc, repo_v5, temp_dir) == []
    assert tc._classify_protected_target("", "PYTHONPYCACHEPREFIX=/tmp python -V", repo_v5)["decision"] == "deny"


def test_f2_w0_gate_temp_script_sinks_str_replace_mcp_and_anchor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W0-P0: Verify %TEMP% script AST any-ext, dangerous sinks, fallback str.replace, and file:// unquote."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import orchestration_gate as mc
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    temp_dir, local_app = tmp_path / "win_temp", tmp_path / "local_app"
    (local_app / "Temp").mkdir(parents=True)
    temp_dir.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))

    (temp_dir / "evil.txt").write_text("open('scripts/pkg/a.py', 'w').write('bad')\n", encoding="utf-8")
    (temp_dir / "ok.txt").write_text("print('ok')\n", encoding="utf-8")
    (local_app / "Temp" / "evil_la.txt").write_text("exec('open(\"scripts/pkg/a.py\", \"w\")')\n", encoding="utf-8")
    assert tc._classify_protected_target("", "python %TEMP%\\evil.txt", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python $env:TEMP\\evil.txt", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python %LOCALAPPDATA%\\Temp\\evil_la.txt", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python %TEMP%\\ok.txt", repo) == {}
    assert aig.inspect_script_file_ast(str(temp_dir), repo)["reason_code"] == "SCRIPT_AST_UNREADABLE"

    for sink_deny in (
        "eval('1+1')",
        "exec('x = 1')",
        "import subprocess\nsubprocess.run(['echo', 'hi'])",
        "import os\nos.popen('dir')",
        "import zipfile\nzipfile.ZipFile('scripts/evil.zip', 'w')",
        "import zipfile\nwith zipfile.ZipFile('a.zip', 'r') as z:\n    z.extractall('scripts')",
        "import tarfile\ntarfile.open('scripts/evil.tar', 'w')",
        "import tarfile\nwith tarfile.open('a.tar', 'r:gz') as t:\n    t.extract('x', 'scripts')",
    ):
        assert (aig.inspect_python_source_mutations(sink_deny, repo) or {}).get("decision") == "deny", sink_deny

    for sink_ok in (
        "import zipfile\nwith zipfile.ZipFile('scripts/a.zip', 'r') as z:\n    z.namelist()",
        "import zipfile\nwith zipfile.ZipFile('.staging/ok.zip', 'w') as z:\n    z.writestr('a.txt', '1')",
        "import zipfile\nwith zipfile.ZipFile('a.zip', 'r') as z:\n    z.extractall('.staging/out')",
        "import tarfile\nwith tarfile.open('scripts/a.tar', 'r:gz') as t:\n    t.getnames()",
    ):
        assert aig.inspect_python_source_mutations(sink_ok, repo) is None, sink_ok

    str_rep_call = ast.parse("s = 'abc'\ns.replace('a', 'b')").body[1].value  # type: ignore[attr-defined]
    assert aig._extract_fallback_mutation_targets(str_rep_call, "s", "replace", "replace", None, ("os",), {"path"}) == []
    assert mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": "file://%2e%2e"}}, repo)["decision"] == "deny"
    assert mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": "file://%2e%2e/scripts/a.py"}}, repo)["decision"] == "deny"


def _write_signed_sublane_session(repo: Path, sub_dir: Path, lane_name: str, key_path: Path) -> None:
    from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256

    key_path.write_bytes(b"k" * 32)
    body = {
        "session_id": "S1", "lane_id": lane_name, "accepted": True,
        "issued_at": time.time() - 1, "expires_at": time.time() + 300,
        "staging_manifest_sha256": compute_staging_manifest_sha256(sub_dir, exclude_lanes=False),
    }
    body["hmac_sha256"] = hmac.new(b"k" * 32, canonical_json_bytes(body), hashlib.sha256).hexdigest()
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_name}.json").write_text(json.dumps(body), encoding="utf-8")


def _gh4_ps_and_quote_cases(st: Any) -> Tuple[list[Any], list[Any]]:
    got = [
        st.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8 = "1"'),
        st.is_safe_ps_env_assignment_seg("${env:NK_MODEL_PROFILE}='generation'"),
        st.is_safe_ps_env_assignment_seg("$env:PYTHONDONTWRITEBYTECODE=1"),
        st.is_safe_ps_env_assignment_seg("$env:PYTHONPATH=1"),
        st.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8="1"; rm x'),
        st.is_safe_ps_env_assignment_seg("$env:PYTHONUTF8=$(whoami)"),
        st.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8="1" extra'),
        st.check_unbalanced_quotes_fail_closed(""),
        st.check_unbalanced_quotes_fail_closed("echo 'ok'"),
        (st.check_unbalanced_quotes_fail_closed("echo 'unclosed") or {}).get("reason_code"),
        (st.check_unbalanced_quotes_fail_closed('echo ok; echo "bad') or {}).get("reason_code"),
    ]
    return got, [True, True, True, False, False, False, False, None, None, "MALFORMED_SHELL_QUOTES", "MALFORMED_SHELL_QUOTES"]


def _gh4_ast_cases(aag: Any, aig: Any) -> Tuple[list[Any], list[Any]]:
    src = "import os as _o, shutil as _s, json as _j\nfrom os import replace as _r, path as _op\nfrom pathlib import Path as _P, PurePath as _PP\nfrom custom_mod import Path as _FP\n"
    os_al, sh_al, os_mut, path_al = aag.collect_ast_import_aliases(ast.parse(src))
    code = 'p = _P("scripts/a.py")\nq = p / "b"\nz = q.with_name("c")\nm = _o\nsh = _s\nfn = m.replace\nfn2 = fn\ns = "abc"\ns.replace("a", "b")\ns.replace("a", "b", 1)\ns.replace("a")\ns.replace("a", "b", count=1)\nz.replace("scripts/b.py")\nm.open("f", 1)\nm.replace("a", "b")\nfn2("a", "b")\n_r("a", "b")\nsh.rmtree("scripts")\nprint(1)\n'
    tree = ast.parse(code)
    sym = aig.build_ast_symtab(tree)
    calls = [tree.body[i].value for i in range(8, 19)]
    v4_args = (list(os_al), list(sh_al), list(os_mut), list(path_al), aig._OS_MUTATION_FUNCS, aig._SHUTIL_MUTATION_FUNCS, aig._call_path_args, aig._path_method_targets)
    got = [
        "_o" in os_al and "_s" in sh_al and "_j" not in os_al,
        "_r" in os_mut and "_op" not in os_mut and "_p" in path_al and "_pp" in path_al and "_fp" not in path_al,
        aag.is_benign_str_replace_call(calls[0], "s", "replace", sym, os_al, sh_al, path_al),
        aag.is_benign_str_replace_call(calls[1], "s", "replace", sym, os_al, sh_al, path_al),
        aag.is_benign_str_replace_call(calls[2], "s", "replace", sym, os_al, sh_al, path_al),
        aag.is_benign_str_replace_call(calls[3], "s", "replace", sym, os_al, sh_al, path_al),
        aag.is_benign_str_replace_call(calls[4], "z", "replace", sym, os_al, sh_al, path_al),
        aag.resolve_call_mutation_targets_v4(calls[0], "s", "replace", sym, *v4_args),
        len(aag.resolve_call_mutation_targets_v4(calls[4], "z", "replace", sym, *v4_args) or ()),
        len(aag.resolve_call_mutation_targets_v4(calls[5], "m", "open", sym, *v4_args) or ()),
        len(aag.resolve_call_mutation_targets_v4(calls[6], "m", "replace", sym, *v4_args) or ()),
        len(aag.resolve_call_mutation_targets_v4(calls[7], "fn2", "", sym, *v4_args) or ()),
        len(aag.resolve_call_mutation_targets_v4(calls[8], "_r", "", sym, *v4_args) or ()),
        len(aag.resolve_call_mutation_targets_v4(calls[9], "sh", "rmtree", sym, *v4_args) or ()),
        aag.resolve_call_mutation_targets_v4(calls[10], "print", "", sym, *v4_args),
    ]
    return got, [True, True, True, True, False, False, False, [], 2, 1, 2, 2, 2, 1, None]


def _gh4_cli_cases(lwg: Any, repo: Path, ext: Any) -> Tuple[list[Any], list[Any]]:
    flags = lwg._extract_cli_flag_vals(["--lane-id=lx", "--milestone", "M1", "--lane-id", "ly", "--lane-id"], ("--lane-id",))
    scan = lwg._scan_2pc_cli_flags(["win32_2pc_engine.py", "--milestone", "M", "--lane-id=la", "--parent-lane", "pa", "--staging-dir=.staging", "--stage-dir", ".staging/lanes/la", "--consolidate-sublanes=1"])
    non_2pc = lwg._scan_2pc_cli_flags(["other.py", "--promote-staging"])
    got = [
        flags, scan, non_2pc[0],
        lwg.check_cli_conv_id_and_lane_ownership("", repo, "cid_a", ext),
        lwg.check_cli_conv_id_and_lane_ownership('rg "win32_2pc_engine --conversation-id x"', repo, "cid_a", ext),
        lwg.check_cli_conv_id_and_lane_ownership("echo 'unclosed", repo, "cid_a", ext),
        lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py 'unclosed", repo, "cid_a", ext)["reason_code"],
        lwg.check_cli_conv_id_and_lane_ownership("& python scripts/win32_2pc_engine.py --conversation-id cid_b", repo, "cid_a", ext)["reason_code"],
        lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --lane-id lane_b", repo, "cid_a", ext)["reason_code"],
        lwg.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step status", repo, "cid_a", ext),
        lwg.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-register --owner-cid cid_b", repo, "cid_a", ext)["reason_code"],
        lwg.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-register --owner-cid cid_a", repo, "cid_a", ext),
        lwg.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b", repo, "cid_a", ext)["reason_code"],
        lwg.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b", repo, "cid_b", ext),
        lwg._check_tensor_rsi_lane_cli(["echo", "ok"], repo, "cid_a", ext),
        lwg._check_tensor_rsi_lane_cli(["python", "scripts/tensor_rsi.py", "--step", "lane-register", "--owner-cid", "cid_b"], repo, "", ext),
    ]
    exp = [["lx", "ly"], (True, True, ["la"], ["pa"], [".staging", ".staging/lanes/la"]), False, {}, {}, {}, "MALFORMED_SHELL_QUOTES", "CONVERSATION_ID_MISMATCH", "LANE_OWNERSHIP_DENIED", {}, "LANE_OWNERSHIP_DENIED", {}, "LANE_OWNERSHIP_DENIED", {}, {}, {}]
    return got, exp


def _collect_cli_dispatch_core(cd: Any, jio: Any, repo: Path, hooks_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, str]:
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rcs = [
        cd.dispatch_hook_cli(_cli_ns(subcommand="probe", project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PreInvocation", native_contract=True, project_root=str(repo))),
    ]
    jio._write_json_atomic_safe(hooks_dir / "fasttrack_cid_cd.json", {"streak": 35})
    rcs.extend([
        cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PreInvocation", native_contract=True, shadow=True, project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PostToolUse", native_contract=True, project_root=str(repo))),
    ])
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"tool_name": "write_to_file"}'))
    rcs.extend([
        cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PreToolUse", native_contract=False, project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PreToolUse", native_contract=True, project_root=str(repo))),
    ])
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rcs.extend([
        cd.dispatch_hook_cli(_cli_ns(subcommand="session-start", native_contract=False, project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="session-start", native_contract=True, project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="integrity", init=True, project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="integrity", check=True, project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="stop-evidence", event="Stop", project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="noop", project_root=str(repo))),
    ])
    return rcs, capsys.readouterr().out


def test_g2_cli_dispatch_probe_fasttrack_write_gate_and_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-030] Copre cli_dispatch: _format_write_gate_output, probe, fasttrack, session-start, integrity, stop e write-gate."""
    from _internal.nk_hook_gate import cli_dispatch as cd
    from _internal.nk_hook_gate import json_io as jio

    fmt_got = (
        cd._format_write_gate_output({"k": 1}, False), cd._format_write_gate_output({}, True),
        cd._format_write_gate_output({"decision": "deny", "reason": "bad"}, True), cd._format_write_gate_output({"decision": "ask"}, True),
    )
    assert fmt_got == ({"k": 1}, {"decision": "allow"}, {"decision": "deny", "reason": "bad"}, {"decision": "ask"})
    hooks_dir = tmp_path / "cd_hooks" / "nk_hooks"
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    monkeypatch.setenv("NK_HOOK_DEBUG", "1")
    monkeypatch.setenv("NK_MODEL_PROFILE", "flash")
    repo = _make_integration_repo(tmp_path)
    rcs, out = _collect_cli_dispatch_core(cd, jio, repo, hooks_dir, monkeypatch, capsys)
    assert rcs == [0] * 12
    assert "injectSteps" in out and '"profile": "flash"' in out

    monkeypatch.delenv("NK_HOOK_DEBUG", raising=False)
    ro_in = json.dumps({"tool_name": "read_file", "tool_input": {"AbsolutePath": str(repo / "scripts" / "app.py")}})
    wr_in = json.dumps({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "app.py")}})
    wg_cases = (
        ("{broken", _cli_ns(subcommand="write-gate", native_contract=True, project_root=str(repo)), "deny"),
        ("{}", _cli_ns(subcommand="write-gate", native_contract=False, project_root=str(repo)), "deny"),
        ("ignored", _cli_ns(subcommand="write-gate", event="Unknown", target=".staging/ok.py", native_contract=True, project_root=str(repo)), "allow"),
        (ro_in, _cli_ns(subcommand="write-gate", native_contract=True, project_root=str(repo)), "allow"),
        (ro_in, _cli_ns(subcommand="write-gate", native_contract=False, project_root=str(repo)), None),
        (wr_in, _cli_ns(subcommand="write-gate", shadow=True, native_contract=True, project_root=str(repo)), "allow"),
        (wr_in, _cli_ns(subcommand="write-gate", shadow=True, native_contract=False, project_root=str(repo)), None),
        (wr_in, _cli_ns(subcommand="write-gate", strict_external=True, native_contract=True, project_root=str(repo)), "deny"),
    )
    wg_res = []
    for raw_in, ns, exp_dec in wg_cases:
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw_in))
        cd.dispatch_hook_cli(ns)
        wg_res.append(json.loads(capsys.readouterr().out.strip()).get("decision") == exp_dec)
    assert wg_res == [True] * 8 and (hooks_dir / "shadow_cid_cd.jsonl").is_file()


def test_g2_acs_fastguard_deep_rmw_compaction_eval_and_cfg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-026][C-028][C-083] Copre pre_invocation_state RMW retry, compaction _advance_cursor e anchors cache/merge."""
    from _internal.nk_hook_gate import (
        pre_invocation as comp,
        pre_invocation_anchors as fg_a,
        pre_invocation_state as srw,
    )

    monkeypatch.setattr(srw.time, "sleep", lambda _s: None)
    repo = _make_g2_repo(tmp_path)
    loc_app = tmp_path / "Locale" / "DemoApp"
    loc_app.mkdir(parents=True)
    ws_hub = tmp_path / "NK_Hub"
    (ws_hub / "scripts").mkdir(parents=True)
    home_dir = tmp_path / "u_home"
    brain_tp = home_dir / ".gemini" / "antigravity" / "brain" / "cid_br" / ".system_generated" / "logs" / "transcript.jsonl"
    brain_tp.parent.mkdir(parents=True)
    brain_tp.write_text('{"input_tokens": 10}\n', encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    bad_arr = tmp_path / "arr_s.json"
    bad_arr.write_text("[1, 2]", encoding="utf-8")
    calls, orig_replace = [0], os.replace

    def _flaky_replace(src: Any, dst: Any) -> None:
        calls[0] += 1
        if calls[0] == 1:
            raise OSError(13, "busy", None, 32)
        orig_replace(src, dst)

    monkeypatch.setattr(srw.os, "replace", _flaky_replace)
    tp = tmp_path / "comp_big.jsonl"
    tp.write_bytes(b'{"source":"SYSTEM","type":"COMPACTION","input_tokens":10}\n' + (b'{"source":"MODEL","input_tokens":777,"pad":"' + (b"y" * 70_000) + b'"}\n') * 8)
    st = srw._default_state()
    comp._advance_cursor(str(tp), st)
    tok_big, ep_big = st["last_actual_tokens"], st["compaction_epoch"]
    tp.write_bytes(b'{"input_tokens": 5}\n')
    comp._advance_cursor(str(tp), st)

    monkeypatch.setenv("NK_MILESTONE_ID", "M-ENV-Z2")
    srw.register_facade_module("")
    srw.register_facade_module("nk_hook_gate")
    cfg_f = tmp_path / "cfg_c" / "nk_genome" / "configs" / "saturation_thresholds.json"
    cfg_f.parent.mkdir(parents=True)
    doc = {"autonomous_context_shield": {"z1_tokens": 95_000, "cooldown_s": -1, "fallback_steps": {"z1": 10, "z2": 20, "z3": 30}}, "profiles": {"p1": {"autonomous_context_shield": {"z1_tokens": 120_000, "epoch_baseline_tokens": 0}}}}
    cfg_f.write_text(json.dumps(doc), encoding="utf-8")
    d1, d2 = fg_a._load_parsed_thresholds_doc([str(tmp_path / "cfg_c")]), fg_a._load_parsed_thresholds_doc([str(tmp_path / "cfg_c")])
    loaded = fg_a._load_acs_thresholds([str(tmp_path / "cfg_c")], profile="p1")

    got = [
        Path(srw._resolve_eff_root({"projectRoot": str(repo)}, None)) == repo.resolve(),
        Path(srw._resolve_eff_root({"cwd": str(repo)}, None)) == repo.resolve(),
        Path(srw._resolve_hub_and_project_roots({}, str(loc_app))[0]) == ws_hub.resolve(),
        srw._resolve_transcript_path(None, {}, "cid_br") == str(brain_tp),
        srw._load_state_with_exists(str(bad_arr))[2],
        srw._save_state_atomic(str(tmp_path / "ok_retry.json"), srw._default_state()),
        tok_big, ep_big >= 1, st["last_actual_tokens"],
        fg_a._read_anchor_meta([str(repo)], {}, conv_id="cid_v")[0],
        d1 is d2, loaded["z1_tokens"], loaded["cooldown_s"], loaded["epoch_baseline_tokens"],
    ]
    assert got == [True, True, True, True, True, (True, None), 777, True, 5, "M-ENV-Z2", True, 120_000, srw._Z2_COOLDOWN_SEC, 0]


def test_g2_acs_fastguard_evaluator_main_and_zones_deep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-026][C-028][C-083] Copre pre_invocation.main (L0/Z1/Z2/Z3/fallback/exception) in-process."""
    from _internal.nk_hook_gate import pre_invocation as ev

    ev._safe_persist_state(None, {}, None)
    cfg_root = tmp_path / "cfg_r4"
    cfg_p = cfg_root / "nk_genome" / "configs" / "saturation_thresholds.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({
        "autonomous_context_shield": {"z1_tokens": 100, "z2_tokens": 200, "z3_tokens": 300, "epoch_baseline_tokens": 50, "cooldown_s": 999.0, "fallback_steps": {"z1": 2, "z2": 4, "z3": 6}}
    }), encoding="utf-8")

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "r4_ev" / "nk_hooks"))
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_post_fb = ev.main(["--event", "PostInvocation", "--conversation-id", "cid_fb_r4", "--project-root", str(cfg_root)])
    tp_z2 = tmp_path / "r4_z2.jsonl"
    _append_jsonl(tp_z2, {"type": "USER_INPUT", "content": "modifica scripts/a.py"}, {"input_tokens": 210})
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_pre_l0 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_z2_r4", "--project-root", str(cfg_root), "--transcript", str(tp_z2)])
    out_l0 = capsys.readouterr().out
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_post_z2 = ev.main(["--event", "PostInvocation", "--conversation-id", "cid_z2_r4", "--project-root", str(cfg_root), "--transcript", str(tp_z2)])

    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("{}"))
        mp.setattr(ev, "_advance_cursor", lambda *_a: (_ for _ in ()).throw(RuntimeError("boom")))
        rc_exc = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_err_r4", "--project-root", str(cfg_root), "--transcript", str(tp_z2)])
        capsys.readouterr()

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "ev2" / "nk_hooks"))
    repo = tmp_path / "repo_ev2"
    st_fb, cfg_fb = {"compaction_epoch": 0}, {"z1": 2, "z2": 4, "z3": 6}
    ev_fb_got = [
        ev._parse_fastguard_args(["--event", "PreInvocation", "--conversation-id", "c2", "--transcript", "t.jsonl", "--project-root", "."]),
        "[ACS-Z1 SOFT-FOLDING]" in ev._eval_fallback_preinvocation(st_fb, 2, cfg_fb, 0, False)["systemMessage"],
        "[ACS-Z2 PRE-SATURAZIONE]" in ev._eval_fallback_preinvocation(st_fb, 4, cfg_fb, 0, False)["systemMessage"],
        "[ACS-Z3 CRITICO]" in ev._eval_fallback_preinvocation(st_fb, 6, cfg_fb, 0, False)["systemMessage"],
        ev._evaluate_fallback_no_transcript([str(repo)], "default_abc", "PreInvocation", False),
        ev._evaluate_fallback_no_transcript([str(repo)], "cid_fb2", "PreInvocation", True),
    ]
    assert ev_fb_got == [("PreInvocation", False, "c2", "t.jsonl", "."), True, True, True, 0, 0]

    monkeypatch.setattr(sys, "stdin", io.StringIO("{broken"))
    rc_bad = ev.main(["--project-root", str(repo)])
    tp = tmp_path / "vel.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "ok"}, {"input_tokens": 260_000})
    capsys.readouterr()
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_z1 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_v", "--project-root", str(repo), "--transcript", str(tp)])
    _append_jsonl(tp, {"input_tokens": 490_000})
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_z3 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_v", "--project-root", str(repo), "--transcript", str(tp)])
    ev_out = capsys.readouterr().out
    assert [rc_post_fb, rc_pre_l0, len(out_l0) > 2, rc_post_z2, rc_exc, rc_bad, rc_z1, rc_z3, "[ACS-Z1 SOFT-FOLDING]" in ev_out, "[ACS-Z3 CRITICO]" in ev_out] == [0, 0, True, 0, 0, 0, 0, 0, True, True]


def _seed_shard_manifest_repo(tmp_path: Path) -> Tuple[Path, Path]:
    repo = _make_g2_repo(tmp_path)
    (repo / "nk_genome" / "shards").mkdir(parents=True)
    (repo / ".staging" / "nk_genome" / "shards").mkdir(parents=True)
    (repo / "nk_genome" / "shards" / "dom04.json").write_text(json.dumps({
        "domain": {"domain_id": "DOM-04", "name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor", "keywords": ["sast_probe"]},
        "skills_index": {"NK-Security-Auditor": {"sector": "SEC"}},
        "scripts_index": {"win32_2pc_engine.py": {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}},
        "intent_dispatch_table": {"_routes": [["NK-Security-Auditor", "mode_d", ["cove_audit"]]], "solo_str": "mode_d", "solo_dict": {"domain_id": "DOM-04", "domain_name": "AUDIT_DAST_AND_RCA", "primary_agent": "NK-Security-Auditor", "recommended_mode": "mode_d"}},
    }), encoding="utf-8")
    (repo / ".staging" / "nk_genome" / "shards" / "bad.json").write_text("{corrupt", encoding="utf-8")
    (repo / ".staging" / "nk_genome" / "shards" / "nondict.json").write_text("[1, 2]", encoding="utf-8")
    man = repo / ".staging" / "nk_genome" / "nk_registry_manifest.json"
    man.write_text(json.dumps({"shards": {"DOM-00": "x.json", "DOM-04": "shards/dom04.json", "DOM-01": "shards/bad.json", "DOM-02": "shards/nondict.json", "DOM-05": "shards/missing.json"}}), encoding="utf-8")
    return repo, man


def _collect_vsr_shards_and_handlers(ch: Any, dm: Any, tmp_path: Path) -> Tuple[list[Any], list[Any]]:
    from _internal.vibe_sprint_router import router_core as _dm_rc
    brain = tmp_path / "br2"
    p1 = brain / "c1" / ".system_generated" / "logs" / "transcript.jsonl"
    p2 = brain / "c2" / ".system_generated" / "logs" / "transcript.jsonl"
    p1.parent.mkdir(parents=True)
    p2.parent.mkdir(parents=True)
    p1.write_text("{}\n", encoding="utf-8")
    p2.write_text("{}\n", encoding="utf-8")
    now = time.time()
    os.utime(p1, (now - 120, now - 120))
    os.utime(p2, (now - 5, now - 5))
    cand_newest = ch._collect_brain_transcript_candidates(brain, None)
    os.utime(p1, (now - 3600, now - 3600))
    os.utime(p2, (now - 3600, now - 3600))
    repo, man = _seed_shard_manifest_repo(tmp_path)
    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", DISCOVERY_KEYWORDS=("scamper", "ideazione"), _load_registry_manifest=lambda: dm.load_registry_manifest_impl(stub))
    m1, m2 = dm.load_registry_manifest_impl(stub), dm.load_registry_manifest_impl(stub)
    got = [
        ch._extract_user_text_from_record({"role": "user", "content": ["<CONTEXT_SUMMARY>x</CONTEXT_SUMMARY>", {"content": "ciao"}]}),
        ch._extract_user_text_from_record({"role": "user", "content": ["uno", {"user_input": "due"}]}),
        cand_newest == [p2], ch._collect_brain_transcript_candidates(brain, None),
        ch._invoke_transcript_reader(lambda p: f"only:{p}", SimpleNamespace(transcript="t.jsonl", conversation_id="c9")),
        ch._invoke_transcript_reader(lambda p, **kw: f"{p}:{kw.get('conversation_id')}", SimpleNamespace(transcript="t.jsonl", conversation_id="c9")),
        dm._resolve_shard_file_path(man.parent, "shards/missing.json"),
        m1 is m2 and "DOM-04" in m1["domains"],
        _dm_rc.resolve_domain_from_manifest_impl(stub, "[1]")["dashboard_node"],
        _dm_rc.resolve_domain_from_manifest_impl(stub, "ok")["domain_id"],
        _dm_rc.resolve_domain_from_manifest_impl(stub, "DOM-04 controlla")["domain_id"],
        _dm_rc.resolve_domain_from_manifest_impl(stub, "audit rca su win32_2pc_engine.py")["domain_id"],
        _dm_rc.resolve_domain_from_manifest_impl(stub, "esegui solo_str adesso")["matched_triggers"],
        _dm_rc.resolve_domain_from_manifest_impl(stub, "analisi scamper iniziale")["domain_id"],
        _dm_rc.resolve_domain_from_manifest_impl(stub, "richiesta generica " + ("z " * 9000))["domain_id"],
    ]
    return got, [None, "uno\ndue", True, [], "only:t.jsonl", "t.jsonl:c9", None, True, 1, "DOM-03", "DOM-04", "DOM-04", ["solo_str"], "DOM-02", "DOM-03"]


def test_g2_vsr_cli_shards_and_prompt_linter_deep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-027] [C-028] [C-029] Copre router_core, ast_risk_and_capsule, domain_matcher shards e prompt_linter V2/T12."""
    from _internal.nk_common.epistemic_firewall_rules import HANDOFF_V2_END_PASSIVE, HANDOFF_V2_START_PASSIVE, T12_END, T12_START
    from _internal.nk_common.epistemic_firewall_rules import compute_envelope_sha256_stdlib
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc, prompt_linter as pl, router_core as rc, stt_normalize as dm

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "vsr_h" / "nk_hooks"))
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    assert rc.run_test() == 0
    got_sd, exp_sd = _collect_vsr_shards_and_handlers(arc, dm, tmp_path)
    assert got_sd == exp_sd

    base = dict(test=False, lane_id="g2", prompt_file=None, stdin=False, classify_prompt=None, prompt="Verifica lo stato in sola lettura.", positional_prompt=[], validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id="cid_v2", discovery_check=False, capsule=False, transcript=None)
    cli_rcs = [
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "Verifica lo stato in sola lettura."})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "files": ["scripts/nk_hook_gate.py"], "mode": "mode_a", "changed_lines": 10})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "classify_prompt": "spiega architettura"})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "capsule": True, "compact": True})),
    ]
    out = capsys.readouterr().out
    assert cli_rcs == [0] * 5 and "[NK-PROMPT-LINTER] Status: PASS" in out and "[META-PROMPT-GATE]" in out

    env_obj: Dict[str, Any] = {
        "schema_version": "2.0.0", "handoff_id": "H-1", "manifest": {"timestamp": "2026-11-29T00:00:00Z", "mode": "PASSIVE_STANDBY"},
        "state_sha256": "a" * 64, "external_live_calls_prohibited": True,
        "payload": {"handoff_mode": "PASSIVE_STANDBY", "transcript_raw_jsonl_included": False, "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": ".", "state_sha256": "b" * 64}]},
    }
    env_obj["envelope_sha256"] = compute_envelope_sha256_stdlib(env_obj)
    v2_ok = f"{HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(env_obj)}\n```\n{HANDOFF_V2_END_PASSIVE}"
    assert pl.is_passive_state_handoff(v2_ok) is True
    assert pl.is_passive_state_handoff(f"{T12_START}\n### 1. Stato\nNon modificare scripts/a.py.\n- **SHA256:** {'a' * 64}\n{T12_END}") is True
    assert pl.is_passive_state_handoff(f"{T12_START}\n### 1. Stato\nModifica il file nel repo adesso.\n{T12_END}") is False
    assert pl.lint_nk_prompt("```python\nx = 1", mode="state-handoff")["passed"] is False


def _collect_cr_and_lwg(cr: Any, ps: Any, wg: Any, lwg: Any, repo: Path) -> Tuple[list[Any], list[Any]]:
    (repo / ".staging" / "lanes" / "lane_x" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_x.json").write_text('{"accepted": false}', encoding="utf-8")
    t_py = cr._check_inline_python_ast_blocks('python -c "open(\'scripts/x.py\',\'w\')"', 'python -c "open(\'scripts/x.py\',\'w\')"', repo)
    t_unb = cr._check_inline_python_ast_blocks("python 'unclosed", "python 'unclosed", repo)
    got = [
        wg._looks_like_write_path_candidate("__staged_safe__"), wg._looks_like_write_path_candidate("scripts/pkg/a.py"),
        (ps._classify_redirection_target_violation("__empty_redirect__", repo) or {}).get("decision"),
        (ps._classify_redirection_target_violation("C:/tmp/a.txt:ads", repo) or {}).get("decision"),
        (ps._classify_redirection_target_violation("PATCH_NOTES.md", repo) or {}).get("decision"),
        (ps._classify_redirection_target_violation("quality_baseline.json", repo) or {}).get("decision"),
        (ps._classify_redirection_target_violation("checkpoint_1.json", repo) or {}).get("decision"),
        (ps._classify_redirection_target_violation("misc_root.txt", repo) or {}).get("decision"),
        ps._classify_redirection_target_violation(".staging/ok.py", repo),
        (wg._classify_non_redirection_write_targets("Set-Content -Path:scripts/pkg/a.py -Value x", repo) or {}).get("decision"),
        ((t_py[0] or {}).get("decision"), t_py[1]), ((t_unb[0] or {}).get("reason_code"), t_unb[1]),
        lwg.verify_promote_targets_with_lanes("python scripts/win32_2pc_engine.py --promote-staging --lane-id lane_x", repo, False, lambda _w, r: [r], conv_id="").get("reason_code"),
        lwg.check_shell_lane_write_authorization("echo x > .staging/lanes/lane_b/a.py", repo, "cid_a").get("reason_code"),
        lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_b.md", repo, "cid_a").get("reason_code"),
        lwg.extract_promote_lane_id(["--milestone", "M", "--lane-id=la", "--parent-lane", "pb"]),
    ]
    exp = [False, True, "deny", "deny", "deny", "deny", "deny", "deny", None, "deny", ("deny", True), ("MALFORMED_SHELL_QUOTES", False), "ACTIVE_TENSOR_SESSION_UNAPPROVED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "pb"]
    return got, exp


def test_g2_c024_c025_redirections_stop_cli_and_gh4_lanes(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-076] C-024 C-025: Cover target_classifier, path_safety, write_gate, stop_evidence, and lane_write_guard."""
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import ast_alias_guard as aag, ast_inline_guard as aig, lane_write_guard as lwg, path_safety as ps, shell_tokenize as st, stop_evidence as sec, target_classifier as tc, write_gate as wg

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "t.key"))
    repo = _make_g2_repo(tmp_path)
    got, exp = _collect_cr_and_lwg(tc, ps, wg, lwg, repo)
    loc_stg = tmp_path / "NK Proget" / "Locale" / "DemoApp" / ".staging" / "app.py"
    loc_prod = tmp_path / "NK Proget" / "Locale" / "DemoApp" / "scripts" / "app.py"
    loc_stg.parent.mkdir(parents=True)
    tc_res = [
        tc._classify_protected_target("", 'echo x > "NK Proget/Online/x.py"', repo)["reason_code"],
        tc._classify_protected_target("", "cd NK Proget/Online && git commit -m x", repo)["reason_code"],
        tc._classify_protected_target(str(loc_stg), "", repo),
        tc._classify_protected_target(str(loc_prod), "", repo)["decision"],
        tc._classify_protected_target(str(repo / "nk_tracking" / "oracle_lock.json"), "", repo)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze", repo)["decision"],
        tc._classify_protected_target("", 'pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', repo)["decision"],
    ]
    assert (got, tc_res) == (exp, ["NK_PROGET_ONLINE_READONLY", "NK_PROGET_ONLINE_READONLY", {}, "deny", "deny", "deny", "deny"])
    with pytest.raises(ValueError, match="conflitto"):
        lwg.extract_promote_lane_and_staging(["--lane-id=a", "--parent-lane", "b"])
    with pytest.raises(ValueError, match="conflitto"):
        lwg.extract_promote_lane_and_staging(["--staging-dir=a", "--stage-dir", "b"])

    parent_ws = tmp_path / "ws_wrap"
    (parent_ws / "NK_Hub" / "scripts").mkdir(parents=True)
    assert sec._resolve_proj_root_path(None, {"workspacePaths": [str(parent_ws)]}) == (parent_ws / "NK_Hub").resolve()
    args_enf = SimpleNamespace(project_root=str(repo), enforce_stop=True, shadow=False, native_contract=False, event="Stop")
    assert [sec._handle_stop_evidence_cli(args_enf, "cid_stop", p, f) for p, f in (({}, True), ({"content": "PASS", "verifiedExitZero": True}, False))] == [0, 0]

    got_ps, exp_ps = _gh4_ps_and_quote_cases(st)
    got_ast, exp_ast = _gh4_ast_cases(aag, aig)
    assert (got_ps, got_ast) == (exp_ps, exp_ast)
    ext = lambda _w, r: [r]
    register_lane(repo, "lane_b", "cid_b")
    try:
        got_cli, exp_cli = _gh4_cli_cases(lwg, repo, ext)
        assert got_cli == exp_cli
        sub_dir = repo / ".staging" / "lanes" / "lane_b_sub"
        (sub_dir / "scripts").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "CON").mkdir(parents=True)
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_b_sub.json").write_text('{"accepted": false}', encoding="utf-8")
        assert lwg._check_consolidate_sublanes_gate(repo, "CON", "cid_b")["reason_code"] == "LANE_OWNERSHIP_DENIED"
        register_lane(repo, "lane_b_sub", "cid_b")
        _write_signed_sublane_session(repo, sub_dir, "lane_b_sub", tmp_path / "t.key")
        assert lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane lane_b", repo, "cid_b", ext) == {}
    finally:
        release_lane(repo, "lane_b_sub", None, force=True)
        release_lane(repo, "lane_b", None, force=True)


def _collect_w2_unified_profile_acs(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[list[Any], list[Any]]:
    from _internal.nk_hook_gate import pre_invocation_anchors as fg_const
    from _internal.tensor_rsi import cold_warm_bandit as pol

    cfg_src = WORKSPACE_ROOT / "nk_genome" / "configs" / "saturation_thresholds.json"
    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(cfg_src.read_text(encoding="utf-8"), encoding="utf-8")
    cfg_gen = fg_const._load_acs_thresholds([str(repo)], profile="generation")
    cfg_flash = fg_const._load_acs_thresholds([str(repo)], profile="flash")
    cfg_std = fg_const._load_acs_thresholds([str(repo)], profile="standard")
    with monkeypatch.context() as mp:
        mp.setenv("NK_MODEL_PROFILE", "generation")
        z_g0 = pol.read_acs_state(repo, tokens_override=200_000, steps_override=10)[0]
        z_g1 = pol.read_acs_state(repo, tokens_override=260_000, steps_override=10)[0]
        mp.setenv("NK_MODEL_PROFILE", "flash")
        z_f2 = pol.read_acs_state(repo, tokens_override=105_000, steps_override=10)[0]
        mp.setenv("NK_MODEL_PROFILE", "standard")
        z_s3 = pol.read_acs_state(repo, tokens_override=125_000, steps_override=10)[0]
    got = [
        (cfg_gen["z1_tokens"], cfg_gen["z2_tokens"], cfg_gen["z3_tokens"]),
        (cfg_flash["z1_tokens"], cfg_flash["z2_tokens"], cfg_flash["z3_tokens"]),
        (cfg_std["z1_tokens"], cfg_std["z2_tokens"], cfg_std["z3_tokens"]),
        cfg_flash["fallback_steps"], z_g0, z_g1, z_f2, z_s3,
    ]
    return got, [(250_000, 375_000, 480_000), (80_000, 100_000, 120_000), (80_000, 100_000, 120_000), {"z1": 70, "z2": 85, "z3": 100}, "Z0", "Z1", "Z2", "Z3"]


def test_g2_c026_acs_fastguard_z0_z3_and_compaction_reset(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C-026: Verify nk_hook_gate pre-invocation Z0..Z3 token tracking, compaction epoch reset, profiles, and anti-spoof."""
    hg = load_nk_script_module("nk_hook_gate")
    repo = _make_g2_repo(tmp_path)
    got_w2, exp_w2 = _collect_w2_unified_profile_acs(repo, monkeypatch)
    assert got_w2 == exp_w2
    tp = tmp_path / "transcript.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "si"}, {"type": "MODEL_RESPONSE", "input_tokens": 235000, "cache_read_tokens": 0})
    rc0, out0, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc0, json.loads(out0)) == (0, {})

    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "usage": {"input_tokens": 180000, "cache_read_tokens": 75000}})
    rc1, out1, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc1, "[ACS-Z1 SOFT-FOLDING]" in json.loads(out1)["systemMessage"]) == (0, True)

    _append_jsonl(tp, {"type": "COMPACTION", "source": "USER"}, {"type": "COMPACTION", "source": "SYSTEM", "compacted": True}, {"type": "MODEL_RESPONSE", "input_tokens": 2000, "cache_read_tokens": 0})
    rc2, out2, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    state = json.loads((isolated_nk_env / "nk_hooks_env" / "nk_hooks" / "fastguard_cid_c026.json").read_text(encoding="utf-8"))
    assert (rc2, state["compaction_epoch"], state["last_actual_tokens"], state["steps"]) == (0, 1, 2000, 1)
    assert "[RULE-REHYDRATE]" in json.loads(out2)["systemMessage"]

    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")
    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "input_tokens": 490000, "cache_read_tokens": 0})
    rc3, out3, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--native-contract", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc3, "[ACS-Z3 CRITICO]" in json.loads(out3)["injectSteps"][0]["systemMessage"]["systemMessage"]) == (0, True)


def _collect_r2_integrity_branches(iaf: Any, ias: Any, repo: Path) -> Tuple[list[Any], list[Any]]:
    ol = repo / "nk_tracking" / "oracle_lock.json"
    ol.write_text("{bad", encoding="utf-8")
    v_bad_json = iaf._verify_oracle_lock_files(repo, ol)
    ol.write_text("[1]", encoding="utf-8")
    v_non_dict = iaf._verify_oracle_lock_files(repo, ol)
    ol.write_text(json.dumps({"files": {"../esc.py": "a" * 64, "tests/missing.py": "b" * 64, "scripts/pkg/a.py": "bad_sha"}, "combined_sha256": "c" * 64}), encoding="utf-8")
    v_entries = iaf._verify_oracle_lock_files(repo, ol)
    ol.unlink()

    tp = repo / "nk_tracking" / "tp_pl.jsonl"
    tp.write_text('{bad\n{"type":"GENERIC","source":"MODEL","content":"skip"}\n{"type":"PLANNER_RESPONSE","content":"final msg"}\n', encoding="utf-8")
    pl_msg = iaf._extract_last_planner_message(tp)

    (repo / "nk_tracking" / "checkpoint_1.json").write_text("{}", encoding="utf-8")
    iaf._handle_integrity("cid_r2", repo, True, False)
    (repo / "nk_tracking" / "checkpoint_1.json").unlink()
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Replaced\n", encoding="utf-8")
    res_hist, rc_hist = iaf._handle_integrity("cid_r2", repo, False, True)
    got = [
        v_bad_json[0], v_non_dict[0], len(v_entries), pl_msg, rc_hist, res_hist["status"],
        ias._hooks_touched_in_range([{"seq": 1, "committed_files": [".agents/hooks.json"]}], 0, 1),
        ias._check_chain_and_latest_anchor([{"seq": 1, "record_hash": "a" * 64}], {"commit_train_seq": True}, {}),
        ias._check_chain_and_latest_anchor([{"seq": 1, "record_hash": "a" * 64}], {"commit_train_seq": 1}, {}),
        ias._check_chain_and_latest_anchor([{"seq": 3, "record_hash": "a" * 64}], {"commit_train_seq": 2}, {}),
        ias._check_chain_and_latest_anchor([{"seq": 2, "record_hash": "a" * 64, "staging_manifest_sha256": "b" * 64, "chain_anchor_sha256": "c" * 64}], {"commit_train_seq": 0, "commit_train_head_hash": "0" * 64}, {"chain_anchor_sha256": "d" * 64}),
    ]
    exp = ["Invalid JSON in oracle_lock.json", "Invalid root object in oracle_lock.json", 3, "final msg", 1, "VIOLATION", True, "invalid saved commit_train_seq: True", "commit_train seq did not advance (1 <= 1)", "saved commit_train_head_hash mismatch", "chain_anchor_sha256 does not match latest verified commit"]
    return got, exp


def test_g2_r2_hook_gate_cli_stop_and_integrity_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-024][C-025][C-030] Round 2: copre nk_hook_gate.py CLI, stop_evidence e integrity."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, stop_evidence as sec

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "r2_h" / "nk_hooks"))
    hg = load_nk_script_module("nk_hook_gate")
    assert "_handle_write_gate" in dir(hg)
    with pytest.raises(AttributeError):
        _ = hg.no_such_lazy_attr_xyz
    with pytest.raises(SystemExit) as e_help:
        hg._parse_hook_cli_args(["--help"])
    assert e_help.value.code == 0
    ns = hg._parse_hook_cli_args(["write-gate", "--event=PreToolUse", "--conversation-id", "c_r2", "--shadow", "--strict-external"])
    assert (ns.subcommand, ns.event, ns.conversation_id, ns.shadow, ns.strict_external) == ("write-gate", "PreToolUse", "c_r2", True, True)
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"ok": 1}'))
    assert hg.main(["probe", "--event", "PostToolUse"]) == 0

    repo = _make_g2_repo(tmp_path)
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"seq":1}\n', encoding="utf-8")
    got_i, exp_i = _collect_r2_integrity_branches(iaf, iaf, repo)
    assert got_i == exp_i

    retry_f = tmp_path / "r2_h" / "nk_hooks" / "stop_retry_c_r2.json"
    read_j = lambda p: json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    write_j = lambda p, d: p.write_text(json.dumps(d), encoding="utf-8")
    args_s = SimpleNamespace(shadow=False, enforce_stop=True, native_contract=False, event="Stop", project_root=str(repo))
    sec_rc = (
        sec._emit_stop_warn_or_retry(args_s, retry_f, "h1", "warn", read_j, write_j, lambda _p: False, lambda *_a: None, "c_r2"),
        sec._handle_stop_evidence_cli(args_s, "c_r2", {"continuationActive": True}, False),
        sec._handle_stop_evidence_cli(args_s, "c_r2", {"content": "PASS", "verifiedExitZero": True}, False),
        "decision" in capsys.readouterr().out,
    )
    assert sec_rc == (0, 0, 0, True)


def test_g2_r3_stop_cli_and_integrity_deep_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-025] Copre stop_evidence shadow/unlink/root fallback e anchor_sync _scan_dir_fingerprint."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, stop_evidence as sec

    repo = _make_g2_repo(tmp_path, "repo_r3sc")
    d_scripts, d_plain = tmp_path / "r3_d_scripts", tmp_path / "r3_d_plain"
    (d_scripts / "scripts").mkdir(parents=True)
    d_plain.mkdir()
    r_file = tmp_path / "r3_retry_unlink.json"
    r_file.write_text('{"count": "bad"}', encoding="utf-8")

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", lambda *_a, **_k: (_ for _ in ()).throw(OSError("busy")))
        unlink_fail = sec._unlink_retry_file_safe(r_file, lambda _p: False)

    sh_calls: list[Any] = []
    args_sh = SimpleNamespace(shadow=True, enforce_stop=False, native_contract=True, event="Stop")
    rc_sh = sec._emit_stop_warn_or_retry(args_sh, r_file, "h", "w", lambda p: json.loads(p.read_text(encoding="utf-8")), lambda *_a: None, lambda _p: False, lambda *a: sh_calls.append(a), "c_s")
    args_enf = SimpleNamespace(shadow=False, enforce_stop=True, native_contract=False, event="Stop")
    rc_bad_cnt = sec._emit_stop_warn_or_retry(args_enf, r_file, "h", "w", lambda _p: {"count": "not_int"}, lambda *_a: None, lambda _p: False, lambda *_a: None, "c_s")

    ol = repo / "nk_tracking" / "oracle_lock.json"
    sha_a = hashlib.sha256((repo / "scripts" / "pkg" / "a.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    ol.write_text(json.dumps({"files": {"scripts/pkg/a.py": sha_a}, "combined_sha256": "f" * 64}), encoding="utf-8")
    comb_v = iaf._verify_oracle_lock_files(repo, ol)
    ol.unlink()

    (r_sync := tmp_path / "r_ias_top").mkdir()
    (r_sync / ".agents").mkdir()
    (r_sync / ".agents" / "hooks.json").write_text('{"v":1}', encoding="utf-8")
    (r_sync / "scripts" / "__pycache__").mkdir(parents=True)
    (r_sync / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"1")
    (r_sync / "scripts" / "sub").mkdir()
    (r_sync / "scripts" / "sub" / "ok.py").write_text("X=1\n", encoding="utf-8")
    (r_sync / "scripts" / "bad.pyc").write_bytes(b"2")

    got = [
        sec._match_candidate_hub_root(d_scripts) == d_scripts, sec._match_candidate_hub_root(d_plain),
        sec._resolve_proj_root_path(None, {"projectRoot": str(d_plain), "cwd": "\x00bad"}),
        sec._resolve_proj_root_path(None, None) is not None,
        unlink_fail, rc_sh, len(sh_calls), rc_bad_cnt, comb_v,
        iaf._read_last_telemetry_line(tmp_path / "missing_tel.jsonl"),
        len(iaf.resolve_hooks_config_sha256(r_sync)), iaf._scan_dir_fingerprint(r_sync / "scripts")[0],
        iaf._scan_dir_fingerprint(r_sync / "missing"), iaf._scan_dir_entries(str(r_sync / "missing"), []),
        iaf._cached_snapshot_matches({"cached_at": 0.0}, ("o", "h", {}, 0, "g"), 10.0, 999.0),
    ]
    assert got == [True, None, d_plain.resolve(), True, False, 0, 1, 0, ["oracle_lock combined_sha256 mismatch"], "", 64, 1, [-1, -1, -1], (0, -1, 0), False]


def test_g2_r2_lane_write_guard_write_gate_and_vsr_capsule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-025][C-027] Round 2: copre lane_write_guard, write_gate e ast_risk_and_capsule."""
    from _internal.nk_hook_gate import lane_write_guard as lwg, write_gate as wg
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo = _make_g2_repo(tmp_path)
    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    old_pn = pn.read_text(encoding="utf-8")
    pn_chk = [
        wg._check_patch_notes_prepend(pn, {}, [{"TargetContent": "## `[1.0.0]` Init", "ReplacementContent": "## `[1.1.0]` New\n- x\n\n## `[1.0.0]` Init"}], ""),
        wg._check_patch_notes_prepend(pn, {"TargetContent": "## `[1.0.0]` Init"}, [], "wiped")["decision"],
        wg._check_patch_notes_prepend(pn, {}, [], old_pn + "\n## `[1.1.0]` Next\n"),
    ]
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "r2_t.key"))
    (repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text('{"accepted": false}', encoding="utf-8")
    (repo / ".staging" / "lanes" / "la" / "nk_genome" / "plans").mkdir(parents=True)
    got_lw = [
        lwg._scan_promote_flags(["win32_2pc_engine.py", "--milestone", "M1", "--lane-id=la", "--staging-dir", ".staging/lanes/la"])[0],
        lwg._check_staged_lane_plan_subpath(("nk_genome", "plans", "other.md"), "la").get("reason_code"),
        lwg._check_staged_lane_plan_subpath(("nk_genome", "plans", "la.md"), "la"),
        lwg.check_shell_lane_write_authorization("python -c 'unclosed", repo, "cid_a").get("reason_code"),
        wg._first_present_arg({"a": None}, ("a", "b"), "fb"),
        wg._extract_promote_root_candidates(["--milestone", "M1", "--repo-root=" + str(repo)], repo)[0] == repo.resolve(),
        wg._check_tensor_session_promote_gate("python -c 'promote_staging_to_production()'", "python -c 'promote_staging_to_production()'", repo).get("reason_code"),
        wg._classify_direct_file_write_target("NK Proget/Online/a.py", repo, {}, [], "", "").get("reason_code"),
        wg._classify_direct_file_write_target("misc_unlisted.txt", repo, {}, [], "", "").get("decision"),
        wg._classify_direct_file_write_target("D:/outside_non_ws/a.txt", repo, {}, [], "", ""),
        wg._handle_write_gate({"tool_name": "mcp_tavily-mcp_search", "tool_input": {"query": "docs"}}, repo, False, "", "", ""),
    ]
    assert (pn_chk, got_lw) == ([{}, "deny", {}], [["la"], "LANE_OWNERSHIP_DENIED", {}, "MALFORMED_SHELL_QUOTES", "", True, "ACTIVE_TENSOR_SESSION_UNAPPROVED", "NK_PROGET_ONLINE_READONLY", "deny", {}, {}])

    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", MODE_C_MAX_LOC=150, _diff_changed_lines=arc.diff_changed_lines_impl)
    (repo / "prompt_v.txt").write_text("Verifica lo stato in sola lettura.", encoding="utf-8")
    ext_f = tmp_path / "ext_src.py"
    ext_f.write_text("A = 1\nB = 2\n", encoding="utf-8")
    arc_chk = [
        arc.estimate_changed_loc_impl(stub, changed_lines=42), arc.estimate_changed_loc_impl(stub, files=None),
        arc.estimate_changed_loc_impl(stub, files=[str(ext_f), str(tmp_path / "none.py")]),
        arc.validate_generated_prompt_impl(stub, "prompt_v.txt")["passed"],
        arc.compute_ast_risk_score_impl(stub, "\n".join(["x"] * 200), "doc.md")["recommended_mode"],
        arc.compute_ast_risk_score_impl(stub, "\n".join(["x = 1"] * 360), "big.py")["recommended_mode"],
        arc.load_prewarmed_capsule_impl(stub)["status"],
    ]
    assert arc_chk == [42, 0, 2, True, "mode_b", "mode_a", "EMPTY"]


def _collect_r3_lwg_deep_and_dm(lwg: Any, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[list[Any], list[Any]]:
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.vibe_sprint_router import stt_normalize as dm

    try:
        lwg._collect_promote_target_pairs("python scripts/win32_2pc_engine.py 'unclosed", repo, False, lambda _w, r: [r])
        promo_err = False
    except ValueError:
        promo_err = True
    try:
        lwg._collect_shell_lane_write_candidates("Set-Content .staging/lanes/la/a.py 'unclosed", repo)
        cand_err = False
    except ValueError:
        cand_err = True

    cands_set = lwg._collect_shell_lane_write_candidates("Set-Content .staging/lanes/la/a.py x", repo)
    den_plan = lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_x.md", repo, "c1")
    with monkeypatch.context() as mp:
        mp.setattr(lwg, "verify_lane_access", lambda *_a: (_ for _ in ()).throw(ValueError("bad_lane")))
        den_acc = lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "la" / "a.py", repo, "c1")
        den_plan_err = lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_x.md", repo, "c1")

    register_lane(repo, "la", "cid_la")
    try:
        den_subplan = lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "la" / "nk_genome" / "plans" / "other.md", repo, "cid_la")
    finally:
        release_lane(repo, "la", None, force=True)

    dm_bad_shards = dm._rehydrate_router_manifest_shards(Path("m.json"), {"shards": "bad"})
    with monkeypatch.context() as mp:
        mp.setattr(dm, "_DEFAULT_WORKSPACE_ROOT", tmp_path)
        (tmp_path / "nk_genome").mkdir(exist_ok=True)
        (tmp_path / "nk_genome" / "nk_registry_manifest.json").write_text("{broken", encoding="utf-8")
        dm_bad_load = dm.load_registry_manifest_impl(SimpleNamespace(staging_dir=tmp_path / ".staging", workspace_root=tmp_path))

    got = [promo_err, cand_err, len(cands_set), den_plan.get("reason_code"), den_acc.get("reason_code"), den_plan_err.get("reason_code"), den_subplan.get("reason_code"), dm_bad_shards, dm_bad_load]
    return got, [True, True, 1, "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", {"shards": "bad"}, {}]


def test_g2_r3_lwg_deep_domain_matcher_and_path_safety_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-025][C-027] Copre lane_write_guard error paths, domain_matcher shards e path_safety_helpers."""
    from _internal.nk_hook_gate import lane_write_guard as lwg, path_safety as psh, write_gate as wg

    repo = _make_g2_repo(tmp_path)
    got_dm, exp_dm = _collect_r3_lwg_deep_and_dm(lwg, repo, tmp_path, monkeypatch)
    assert got_dm == exp_dm

    with monkeypatch.context() as mp:
        mp.delenv("LOCALAPPDATA", raising=False)
        mp.setenv("TEMP", r"C:\Users\u\AppData\Local\Temp")
        mp.setenv("NK_HOLDOUT_DIR", str(tmp_path / "holdout_r4"))
        mp.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_r4.key"))
        roots_la = psh._iter_protected_local_appdata_roots()

    junc_hit = True
    if sys.platform == "win32":
        import _winapi
        ext_r4, j_p = tmp_path / "ext_r4", repo / "junc_r4"
        ext_r4.mkdir()
        _winapi.CreateJunction(str(ext_r4), str(j_p))
        try:
            junc_hit = psh._is_reparse_escaping_target(j_p, repo.resolve(), repo.resolve(), (repo / ".staging").resolve(), False)
        finally:
            os.rmdir(str(j_p))

    empty_pn = tmp_path / "empty_PATCH_NOTES.md"
    empty_pn.write_text("", encoding="utf-8")
    pn_ok = wg._classify_direct_file_write_target(str(repo / "nk_genome" / "PATCH_NOTES.md"), repo, {}, [], (repo / "nk_genome" / "PATCH_NOTES.md").read_text(encoding="utf-8") + "\n- ok\n", "")
    got_wg = [
        len(roots_la) >= 3, psh._is_protected_local_appdata_nk_path(""), psh._is_protected_local_appdata_nk_path("C:/Users/u/AppData/Local/nk_holdout/x"),
        junc_hit, psh._canonical_path(None).name != "",
        wg._simulate_patch_notes_chunks("old", ["bad_item", {"TargetContent": "", "ReplacementContent": "## `[2.0]` New"}]),
        wg._check_patch_notes_prepend(tmp_path / "no_pn.md", {}, [], ""), wg._check_patch_notes_prepend(empty_pn, {}, [], ""),
        wg._extract_write_inputs({"ReplacementChunks": [{"ReplacementContent": "hi"}]}, "", "", "")[3],
        wg._seg_has_unauthorized_write(f"git -C {tmp_path} status", repo),
        wg._check_shell_write_and_lane_gate("Set-Content tests/t.py x", repo, "c").get("decision"),
        wg._classify_direct_file_write_target("C:/Users/u/AppData/Local/nk_hub/x.json", repo, {}, [], "", "").get("decision"), pn_ok,
    ]
    assert got_wg == [True, False, True, True, True, "## `[2.0]` New", {}, {}, "hi", False, "deny", "deny", {}]


_SOMEGA_OVERLAY_CACHE: Optional[Path] = None
_SOMEGA_INTERNAL_PKGS = ("nk_common", "nk_hook_gate", "nk_sovereign_mcp", "win32_2pc_engine", "nk_transcript_tools")


def _copy_overlay_from_scripts_root(src_scripts: Path, bundle: Path, ign: Any) -> None:
    import shutil

    init_f = src_scripts / "_internal" / "__init__.py"
    if init_f.is_file():
        shutil.copy2(init_f, bundle / "_internal" / "__init__.py")
    for pkg in _SOMEGA_INTERNAL_PKGS:
        pkg_dir = src_scripts / "_internal" / pkg
        if pkg_dir.is_dir():
            shutil.copytree(pkg_dir, bundle / "_internal" / pkg, ignore=ign, dirs_exist_ok=True)
    for fname in ("_boot.py", "nk_sovereign_mcp.py", "nk_hook_gate.py"):
        src_f = src_scripts / fname
        if src_f.is_file():
            shutil.copy2(src_f, bundle / fname)


def _get_somega_overlay_bundle() -> Path:
    global _SOMEGA_OVERLAY_CACHE
    import atexit, shutil, tempfile

    if _SOMEGA_OVERLAY_CACHE is not None and _SOMEGA_OVERLAY_CACHE.is_dir():
        return _SOMEGA_OVERLAY_CACHE
    bundle = Path(tempfile.mkdtemp(prefix="nk_somega_ov_"))
    atexit.register(lambda d=bundle: shutil.rmtree(d, ignore_errors=True))
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    (bundle / "_internal").mkdir(parents=True, exist_ok=True)
    seen: set[Path] = set()
    for cand in (WORKSPACE_ROOT / "scripts", WORKSPACE_ROOT / ".staging" / "scripts", Path(__file__).resolve().parent.parent / "scripts"):
        if cand.is_dir() and (res_c := cand.resolve()) not in seen:
            seen.add(res_c)
            _copy_overlay_from_scripts_root(cand, bundle, ign)
    _SOMEGA_OVERLAY_CACHE = bundle
    return bundle


def _copy_somega_overlay_scripts(dst_scripts: Path, overlay_bundle: Optional[Path] = None) -> None:
    import shutil

    bundle = overlay_bundle if (overlay_bundle is not None and overlay_bundle.is_dir()) else _get_somega_overlay_bundle()
    shutil.copytree(bundle, dst_scripts, dirs_exist_ok=True)


def _setup_somega_isolated_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overlay_bundle: Optional[Path] = None
) -> Tuple[Path, Dict[str, str], Path]:
    from _internal.nk_common.oracle_lock import scan_directory_lf_hashes, write_oracle_lock_manifest

    repo = _make_g2_repo(tmp_path, "mcp_repo")
    scripts_root = repo / "scripts"
    _copy_somega_overlay_scripts(scripts_root, overlay_bundle=overlay_bundle)
    keys_dir, lapp_dir, hooks_dir = tmp_path / "mcp_keys", tmp_path / "mcp_lapp", tmp_path / "mcp_hooks" / "nk_hooks"
    for d in (keys_dir, lapp_dir, hooks_dir):
        d.mkdir(parents=True, exist_ok=True)
    for kname in ("gov.key", "rep.key", "grant.key", "queue.key"):
        (keys_dir / kname).write_bytes(b"somega_mcp_secret_0123456789abcd")
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(keys_dir / "gov.key"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(keys_dir / "rep.key"))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(keys_dir / "grant.key"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(keys_dir / "queue.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(lapp_dir))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    hashes = scan_directory_lf_hashes(scripts_root)
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", scripts_root, hashes, sign_hmac=True, hmac_key_path=keys_dir / "gov.key")
    sub_env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_HOOKS_TEMP_DIR") if k in os.environ}
    sub_env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    return repo, sub_env, scripts_root


def _run_mcp_jsonrpc_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overlay_bundle: Optional[Path] = None
) -> Tuple[list[Any], list[Any]]:
    import tempfile
    from _internal.nk_common.command_ledger import verify_report_payload
    from _internal.nk_hook_gate.orchestration_gate import _SOVEREIGN_MCP_TOOLS

    repo, sub_env, scripts_root = _setup_somega_isolated_repo(tmp_path, monkeypatch, overlay_bundle=overlay_bundle)
    mcp_py = scripts_root / "nk_sovereign_mcp.py"
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "cid_mcp_e2e"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "issue", "conv_id": "cid_mcp_e2e"}}},
    ]
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_py), "--repo-root", str(repo)], input="\n".join(json.dumps(r) for r in reqs) + "\n", text=True, encoding="utf-8", capture_output=True, env=sub_env, cwd=tempfile.gettempdir(), timeout=30)
    resps = {r["id"]: r for r in (json.loads(line) for line in proc.stdout.splitlines() if line.strip())}
    listed = {t["name"] for t in resps[2]["result"]["tools"]}
    st_rec, iss_rec = resps[3]["result"]["structuredContent"], resps[4]["result"]["structuredContent"]
    (repo / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}}), encoding="utf-8")
    p_tamp = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_py), "--repo-root", str(repo)], input="", text=True, capture_output=True, env=sub_env, cwd=tempfile.gettempdir(), timeout=15)
    got = [proc.returncode, resps[1]["result"]["serverInfo"]["name"], listed == set(_SOVEREIGN_MCP_TOOLS), len(listed), st_rec["status"], verify_report_payload("mcp", st_rec, repo)[0], iss_rec["status"], iss_rec["reason"], p_tamp.returncode != 0 and "INTEGRITY" in p_tamp.stderr]
    return got, [0, "nk-sovereign-mcp", True, 9, "OK", True, "DENIED", "grant_issue_forbidden_in_mcp", True]


def _run_hc_dispatch_cases(hc: Any, repo: Path, cases: list[tuple[str, Dict[str, Any], str]]) -> tuple[list[str], list[str]]:
    return [hc.dispatch_tool_call(t, a, repo)["status"] for t, a, _ in cases], [exp for _, _, exp in cases]


def _setup_hc_part1_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> tuple[Path, list[list[str]]]:
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo = _make_g2_repo(tmp_path, name)
    kp = tmp_path / f"{name}.key"
    kp.write_bytes(b"h" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / f"{name}_led.jsonl"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / f"{name}_lapp"))
    cmds: list[list[str]] = []
    monkeypatch.setattr(hc, "run_sandboxed_cmd", lambda cmd, _r, **kw: cmds.append(list(cmd)) or {"exit_code": 0, "stdout": '{"ok":1}', "stderr": "", "timed_out": False, "parsed_json": {"ok": 1}})
    return repo, cmds


def test_g2_somega_handlers_core_dispatch_part1_and_nvme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre handlers_core.dispatch_tool_call: preflight_status, lane_ops, nk_verify_nvme e dast_sandbox."""
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo, cmds = _setup_hc_part1_env(tmp_path, monkeypatch, "hc1_repo")
    cases1 = [
        ("nk_preflight_status", {"action": "grant_status", "conv_id": "c1", "tail_limit": 5}, "OK"),
        ("nk_preflight_status", {"action": "conflicts", "conv_id": "c1", "plans_json": ["a.md"]}, "OK"),
        ("nk_preflight_status", {"action": "status", "conv_id": "c1"}, "OK"),
        ("nk_preflight_status", {"action": "bad", "conv_id": "c1"}, "DENIED"),
        ("nk_lane_ops", {"action": "lane-list", "conv_id": "c1"}, "OK"),
        ("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c1", "claim_secret": "sec"}, "OK"),
        ("nk_lane_ops", {"action": "bad_op", "conv_id": "c1"}, "DENIED"),
        ("nk_unknown_tool", {"conv_id": "c1"}, "DENIED"),
    ]
    got1, exp1 = _run_hc_dispatch_cases(hc, repo, cases1)
    assert (got1, len(cmds)) == (exp1, 4)

    cmds.clear()
    cases2 = [
        ("nk_verify_nvme", {"action": "ast_guard", "lane_id": "l1", "allowed_files": ["a.py"]}, "OK"),
        ("nk_verify_nvme", {"action": "pytest_isolated", "lane_id": "l1", "use_evidence_cache": True, "targets": ["tests/t.py"]}, "OK"),
        ("nk_verify_nvme", {"action": "dast_sandbox", "lane_id": "l1", "verify_holdout": True}, "OK"),
        ("nk_verify_nvme", {"action": "rsi_convergence", "lane_id": "l1", "strict_verify": True}, "OK"),
        ("nk_verify_nvme", {"action": "bad", "lane_id": "l1"}, "DENIED"),
    ]
    got2, exp2 = _run_hc_dispatch_cases(hc, repo, cases2)
    dast_cmds = [c for c in cmds if "dast_sandbox_runner.py" in " ".join(c)]
    assert (got2, len(cmds), len(dast_cmds)) == (exp2, 4, 1)
    assert ("--profile" in dast_cmds[0], "evaluator" in dast_cmds[0], "--verify-holdout" in dast_cmds[0], "--no-cache" in dast_cmds[0]) == (True, True, True, True)


def _setup_somega_v11_mcp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> tuple[Path, Path]:
    repo = _make_g2_repo(tmp_path, name)
    kp = tmp_path / f"{name}.key"
    kp.write_bytes(b"s" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / f"{name}_led.jsonl"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / f"{name}_lapp"))
    return repo, kp


def test_g2_somega_handlers_core_dispatch_part2_and_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre promote/grant/queue/staging, additionalProperties:False e blocco force/mismatch in nk_lane_ops."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc

    assert (len(hc.TOOL_DEFINITIONS), hc.TOOL_DEFINITIONS[-1]["name"]) == (9, "nk_git_push")
    assert all(t["inputSchema"].get("additionalProperties") is False for t in hc.TOOL_DEFINITIONS)
    repo, kp = _setup_somega_v11_mcp_env(tmp_path, monkeypatch, "hc2_repo")
    sgs.issue_session_grant(repo, "c2", "a" * 64, "a" * 64, key_path=kp)
    cmds_p2: list[list[str]] = []
    monkeypatch.setattr(hc, "run_sandboxed_cmd", lambda cmd, _r, **kw: cmds_p2.append(list(cmd)) or {"exit_code": 0, "stdout": "{}", "stderr": "", "timed_out": False, "parsed_json": {}})
    monkeypatch.setattr(hc.TokenBroker, "evaluate_and_promote", staticmethod(lambda _r, _c, **kw: {"status": {True: "REQUIRES_HUMAN_TIER_C", False: "OK"}[bool(kw.get("dry_run"))], "reason": "ok"}))

    cases = [
        ("nk_promote_and_refreeze", {"lane_id": "l1"}, "DENIED"),
        ("nk_promote_and_refreeze", {"conv_id": "c2", "lane_id": "l1", "dry_run": True}, "BLOCKED"),
        ("nk_promote_and_refreeze", {"conv_id": "c2", "lane_id": "l1", "dry_run": False}, "OK"),
        ("nk_tensor_rsi_step", {"step": "status", "ticket": "t1", "input": {"k": 1}, "lane_id": "l1"}, "OK"),
        ("nk_tensor_rsi_step", {"step": "bad_step"}, "DENIED"),
        ("nk_session_grant_control", {"action": "status", "conv_id": "c2"}, "OK"),
        ("nk_session_grant_control", {"action": "revoke"}, "DENIED"),
        ("nk_session_grant_control", {"action": "revoke", "conv_id": "c2", "reason": "done"}, "OK"),
        ("nk_session_grant_control", {"action": "issue", "conv_id": "c2"}, "DENIED"),
        ("nk_queue_and_handoff", {"action": "queue_status", "conv_id": "c2"}, "OK"),
        ("nk_queue_and_handoff", {"action": "handoff_checkpoint", "conv_id": "c2", "lane_id": "l1", "milestone": "M1"}, "OK"),
        ("nk_queue_and_handoff", {"action": "bad"}, "DENIED"),
        ("nk_staging_and_scribe", {"action": "quarantine", "lane_id": "l1"}, "DENIED"),
        ("nk_staging_and_scribe", {"action": "quarantine", "conv_id": "c2", "lane_id": "l1"}, "OK"),
        ("nk_staging_and_scribe", {"action": "dry_run_promote", "lane_id": "l1", "milestone": "M1"}, "OK"),
        ("nk_staging_and_scribe", {"action": "registry_sync", "lane_id": "l1", "sync_staging": True}, "DENIED"),
        ("nk_staging_and_scribe", {"action": "registry_sync", "conv_id": "c2"}, "DENIED"),
        ("nk_staging_and_scribe", {"action": "registry_sync", "conv_id": "c2", "lane_id": "l1", "sync_staging": False}, "OK"),
        ("nk_staging_and_scribe", {"action": "bad"}, "DENIED"),
    ]
    assert [hc.dispatch_tool_call(t, a, repo)["status"] for t, a, _ in cases] == [exp for _, _, exp in cases]
    assert ("--sync-staging" in cmds_p2[-1], "--lane-id" in cmds_p2[-1], "l1" in cmds_p2[-1]) == (True, True, True)

    den_f1 = hc.dispatch_tool_call("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c_sec", "force": True}, repo)
    den_f2 = hc.dispatch_tool_call("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c_sec", "input": {"force": True}}, repo)
    den_mm = hc.dispatch_tool_call("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c_sec", "input": {"lane_id": "l2"}}, repo)
    assert (den_f1["status"], den_f1["reason"], den_f2["status"], den_f2["reason"], den_mm["status"], den_mm["reason"]) == ("DENIED", "force_forbidden_in_mcp", "DENIED", "force_forbidden_in_mcp", "DENIED", "lane_id_mismatch:l1!=l2")


def test_g2_somega_handlers_exec_sandbox_and_receipts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre handlers_exec: build_clean_env, _bound_text, _parse_stdout_json, adapt_broker_receipt, read_ledger_tail e run_sandboxed_cmd."""
    from _internal.nk_common.command_ledger import verify_report_payload
    from _internal.nk_sovereign_mcp import handlers_exec as he

    repo = _make_g2_repo(tmp_path, "he_repo")
    kp = tmp_path / "he.key"
    kp.write_bytes(b"x" * 32)
    led_p = tmp_path / "he_led.jsonl"
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(led_p))
    monkeypatch.setenv("ROGUE_SECRET_VAR", "leak")

    env = he.build_clean_env(repo)
    blk = he.adapt_broker_receipt(repo, {"status": "REQUIRES_HUMAN_TIER_C", "reason": "tc"}, conv_id="c_he", lane_id="l1")
    ok_rec = he.adapt_broker_receipt(repo, {"status": "OK", "ledger_seq": 5, "ledger_record_hash": "h"}, conv_id="c_he")
    tail = he.read_ledger_tail(repo, limit=5)
    k32 = he._win32_kernel32()
    h_job = he._create_kill_job(k32)
    he._close_job(k32, h_job, terminate=True)
    r_ok = he.run_sandboxed_cmd([sys.executable, "-c", "import sys; print('{\"ok\":true}')"], repo, timeout_sec=10.0)
    nz_cmd = ["cmd", "/c", "exit", "3"] if sys.platform == "win32" else [sys.executable, "-c", "import sys; sys.exit(3)"]
    r_nz = he.run_sandboxed_cmd(nz_cmd, repo, timeout_sec=10.0)
    r_miss = he.run_sandboxed_cmd(["__nonexistent_nk_binary_xyz__"], repo, timeout_sec=5.0)
    got = [
        "ROGUE_SECRET_VAR" not in env, env["PYTHONDONTWRITEBYTECODE"], he._bound_text("a" * 70000).endswith("[TRUNCATED]"),
        he._parse_stdout_json(""), he._parse_stdout_json("log\n{\"ok\": true}"), he._parse_stdout_json("{bad"),
        blk["status"], blk["tier"], blk["exit_code"], ok_rec["ledger_seq"], verify_report_payload("mcp", blk, repo)[0],
        tail["valid"], len(tail["entries"]), r_ok["exit_code"], r_ok["parsed_json"], r_nz["exit_code"], r_miss["exit_code"],
    ]
    assert got == [True, "1", True, None, {"ok": True}, None, "BLOCKED", "TIER_C", 2, 5, True, True, 1, 0, {"ok": True}, 3, 127]


def _build_hook_clean_env() -> Dict[str, str]:
    sub_env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "NK_HOOKS_TEMP_DIR") if k in os.environ}
    sub_env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    return sub_env


def test_g2_somega_hook_gate_warm_nvme_p95_under_80ms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[S-OMEGA] Verifica smoke subprocess -I -S e dispatch_hook_cli warm su NVMe locale."""
    from _internal.nk_hook_gate import cli_dispatch as cd

    repo = _make_g2_repo(tmp_path, "p95_repo")
    lapp_dir, hooks_dir = tmp_path / "p95_lapp", tmp_path / "p95_hooks" / "nk_hooks"
    lapp_dir.mkdir(parents=True, exist_ok=True)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp_dir))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    sub_env = _build_hook_clean_env()
    hook_py = _get_somega_overlay_bundle() / "nk_hook_gate.py"
    ro_in = json.dumps({"tool_name": "read_file", "tool_input": {"AbsolutePath": str(repo / "scripts" / "pkg" / "a.py")}})
    cmd = [sys.executable, "-I", "-S", "-B", "-u", str(hook_py), "write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_p95", "--project-root", str(repo)]
    proc = subprocess.run(cmd, input=ro_in, text=True, capture_output=True, env=sub_env, cwd=str(repo), timeout=15)
    assert (proc.returncode, json.loads(proc.stdout.strip())["decision"]) == (0, "allow")

    args = SimpleNamespace(
        subcommand="write-gate", event="PreToolUse", native_contract=True, conversation_id="cid_p95",
        project_root=str(repo), shadow=False, strict_external=False, target="", command="", content="", init=False, check=False,
    )
    for _ in range(10):
        monkeypatch.setattr(sys, "stdin", io.StringIO(ro_in))
        rc = cd.dispatch_hook_cli(args)
        assert (rc, json.loads(capsys.readouterr().out.strip())["decision"]) == (0, "allow")


def test_g2_somega_mcp_jsonrpc_e2e_and_handler_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076][S-OMEGA] E2E JSON-RPC 2.0 su nk_sovereign_mcp (-I -S -B -u) + queue/revoke/corrupt ledger edges."""
    from _internal.nk_common.oracle_lock import resolve_queue_path, save_queue_state
    from _internal.nk_common import nvme_storage_guards as nsg
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he

    got, exp = _run_mcp_jsonrpc_e2e(tmp_path / "rpc_e2e", monkeypatch, overlay_bundle=_get_somega_overlay_bundle())
    assert got == exp

    repo, kp = _setup_somega_v11_mcp_env(tmp_path, monkeypatch, "hce_repo")
    led_p = tmp_path / "hce_repo_led.jsonl"
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setattr(hc, "run_sandboxed_cmd", lambda cmd, _r, **kw: {"exit_code": 1, "stdout": "", "stderr": "err", "timed_out": False, "parsed_json": None})

    save_queue_state(repo, {"schema_version": "v1", "queue_id": "q1", "conv_id": "c", "active_wave": "W1", "status": "RUNNING", "pending_lanes": ["l1"]}, key_path=kp)
    q_ok = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_status", "conv_id": "c"}, repo)["details"]["status"]
    resolve_queue_path(repo).write_text("{bad", encoding="utf-8")
    q_err = "error" in hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_status", "conv_id": "c"}, repo)["details"]
    rev_miss = hc.dispatch_tool_call("nk_session_grant_control", {"action": "revoke", "conv_id": "missing_c"}, repo)["status"]
    v_nc = hc.dispatch_tool_call("nk_verify_nvme", {"action": "pytest_isolated", "no_cache": True, "full_grid": True, "overlay_staging": False}, repo)["status"]
    v_vc = hc.dispatch_tool_call("nk_verify_nvme", {"action": "rsi_convergence", "vibe_check": True}, repo)["status"]
    led_p.write_text("{corrupt\n", encoding="utf-8")
    rec_le = he.build_signed_mcp_receipt(repo, tool_name="t", status="BAD", conv_id="c", tier="BAD", staging_manifest_sha256="bad")
    tail_bad = he.read_ledger_tail(repo)
    assert (q_ok, q_err, rev_miss, v_nc, v_vc, rec_le["status"], "ledger_error" in rec_le["details"], tail_bad["valid"]) == ("RUNNING", True, "ERROR", "ERROR", "ERROR", "ERROR", True, False)


def test_g2_somega_v11_mcp_queue_and_locale_confine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA v1.1] Verifica coda writable in nk_queue_and_handoff e confinamento repo_root NK Proget/Locale."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo, kp = _setup_somega_v11_mcp_env(tmp_path, monkeypatch, "q_e2e")
    q_nocid = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "pending_lanes": ["l1"]}, repo)
    q_d1 = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c_q", "pending_lanes": ["l1"]}, repo)
    sgs.issue_session_grant(repo, "c_q", "a" * 64, "a" * 64, key_path=kp)
    q_init = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c_q", "wave": "W1", "pending_lanes": ["lane_a", "lane_b"]}, repo)
    q_ok = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_status", "conv_id": "c_q"}, repo)
    q_a1 = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_advance", "conv_id": "c_q", "lane_id": "lane_a"}, repo)
    q_a2 = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_advance", "conv_id": "c_q", "lane_id": "lane_b"}, repo)
    hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c_q", "pending_lanes": ["l3"]}, repo)
    q_p = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_pause", "conv_id": "c_q", "reason": "tier_c_gate"}, repo)
    q_chk = (q_nocid["status"], "conv_id" in q_nocid["reason"], q_d1["status"], "grant_invalid" in q_d1["reason"], q_init["status"], q_ok["status"], q_ok["details"]["status"], q_a1["status"], q_a2["details"]["queue_state"]["status"], q_p["status"], q_p["details"]["queue_state"]["status"])
    assert q_chk == ("DENIED", True, "DENIED", True, "OK", "OK", "RUNNING", "OK", "COMPLETED", "OK", "PAUSED_TIER_C")

    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "sec_conf_led.jsonl"))
    loc_app, onl_app, rogue_app = tmp_path / "NK Proget" / "Locale" / "DemoApp", tmp_path / "NK Proget" / "Online" / "DemoApp", tmp_path / "rogue_repo"
    for d in (loc_app, onl_app, rogue_app):
        d.mkdir(parents=True, exist_ok=True)
    ok_loc = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": str(loc_app)}, repo)
    den_onl = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": str(onl_app)}, repo)
    den_rog = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": str(rogue_app)}, repo)
    den_trv = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": f"{loc_app}/../../Online"}, repo)
    den_pct = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": "%TEMP%"}, repo)
    den_chk = [ok_loc["status"], den_onl["status"], "unconfined_repo_root" in den_onl["reason"], den_rog["status"], "unconfined_repo_root" in den_rog["reason"], den_trv["status"], "unconfined_repo_root" in den_trv["reason"], den_pct["status"], "unconfined_repo_root" in den_pct["reason"]]
    assert den_chk == ["OK", "DENIED", True, "DENIED", True, "DENIED", True, "DENIED", True]


def _setup_git_push_e2e_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path, Path]:
    from _internal.nk_common.oracle_lock import scan_directory_lf_hashes, write_oracle_lock_manifest
    from _internal.nk_common.session_grant_store import issue_session_grant

    repo, kp = _setup_somega_v11_mcp_env(tmp_path, monkeypatch, "gp_e2e")
    ledger_p = tmp_path / "gp_push_ledger.json"
    monkeypatch.setenv("NK_GIT_PUSH_LEDGER_PATH", str(ledger_p))
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(kp))
    bare = tmp_path / "bare_remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(bare)], check=True, capture_output=True, text=True)
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=kp)
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", scan_directory_lf_hashes(repo / "tests"))
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=nk-test", "-c", "user.email=nk@example.com", "commit", "-m", "init"], check=True, capture_output=True, text=True)
    issue_session_grant(repo, "cid_gp", "a" * 64, "a" * 64, key_path=kp)
    return repo, bare, ledger_p, kp


def test_g2_somega_nk_git_push_nvme_e2e_and_circuit_breaker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] E2E reale nk_git_push: dry_run, force main deny, push reale, lock drift e circuit breaker."""
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo, bare, ledger_p, _kp = _setup_git_push_e2e_repo(tmp_path, monkeypatch)
    r_dry = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main", "dry_run": True}, repo)
    bare_has_main = subprocess.run(["git", "-C", str(bare), "rev-parse", "--verify", "refs/heads/main"], capture_output=True, text=True).returncode == 0
    assert (r_dry["status"], bare_has_main, ledger_p.exists()) == ("OK", False, False)

    r_force = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main", "force": True}, repo)
    assert (r_force["status"], r_force["reason"]) == ("DENIED", "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED")

    r_push1 = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    cnt1 = subprocess.run(["git", "-C", str(bare), "rev-list", "--count", "main"], check=True, capture_output=True, text=True).stdout.strip()
    led1 = json.loads(ledger_p.read_text(encoding="utf-8"))
    assert (r_push1["status"], cnt1, len(led1["pushes"])) == ("OK", "1", 1)

    (repo / "scripts" / "pkg" / "a.py").write_text("X = 999\n", encoding="utf-8")
    r_drift = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    assert (r_drift["status"], r_drift["reason"]) == ("DENIED", "GIT_PUSH_LOCK_DRIFT_DENIED")
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")

    r_push2 = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    r_push3 = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    r_cb = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    assert (r_push2["status"], r_push3["status"], r_cb["status"], r_cb["reason"]) == ("OK", "OK", "DENIED", "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED")


def _setup_compact_e2e_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cid: str) -> tuple[Path, Path, Path, list[float]]:
    from _internal.nk_common import lane_registry as lr, oracle_lock as aq
    from _internal.nk_hook_gate import pre_invocation_anchors as z2

    hooks_d = tmp_path / "nk_hooks"
    hooks_d.mkdir(parents=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "nk_par"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "q" / "active_queue.json"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(tmp_path / "q" / "q.key"))
    monkeypatch.setattr(z2, "_resolve_handoff_script", lambda: None)
    now_box = [1_750_000_000.0]
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])
    repo = _make_g2_repo(tmp_path, "repo_cmp_e2e")
    aq.save_queue_state(repo, {"queue_id": "q_cmp", "conv_id": cid, "status": "RUNNING", "pending_lanes": ["l1"]})
    lr.register_lane(repo, "l1", cid, authorized_cids=["cid_child_1"], lease_ttl_sec=60.0, base_repo_seq=0)
    (hooks_d / f"fastguard_{cid}.json").write_text(json.dumps({"last_granted_prompt_sha": "a" * 64, "last_granted_brief_id": "brief_e2e"}), encoding="utf-8")
    tp = tmp_path / "tp_cmp_e2e.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "procedi"}, {"input_tokens": 495_000, "pad": "x" * 120})
    return repo, hooks_d, tp, now_box


def test_g2_somega_compact_truncation_pause_and_procedi_resume_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[S-OMEGA] E2E Z3 PAUSED_COMPACT, troncamento /compact rehydrate+lease refresh e ripresa procedi."""
    from _internal.nk_common import lane_registry as lr, oracle_lock as aq
    from _internal.nk_hook_gate import pre_invocation as ev

    cid = "cid_cmp_e2e"
    repo, hooks_d, tp, now_box = _setup_compact_e2e_env(tmp_path, monkeypatch, cid)
    base_args = ["--native-contract", "--conversation-id", cid, "--project-root", str(repo), "--transcript", str(tp)]

    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_post = ev.main(["--event", "PostInvocation", *base_args])
    post_md = json.loads(capsys.readouterr().out.strip())["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
    q_post = aq.load_queue_state(repo, cid)["status"]

    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "/compact"}) + "\n", encoding="utf-8")
    now_box[0] += 120.0
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_pre1 = ev.main(["--event", "PreInvocation", *base_args])
    pre1_out = capsys.readouterr().out
    fg = json.loads((hooks_d / f"fastguard_{cid}.json").read_text(encoding="utf-8"))
    rec = lr.get_lane_record(repo, "l1", redact_owner=False) or {}
    q_pre1 = aq.load_queue_state(repo, cid)["status"]

    _append_jsonl(tp, {"type": "USER_INPUT", "content": "/compact procedi"})
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_pre2 = ev.main(["--event", "PreInvocation", *base_args])
    pre2_out = capsys.readouterr().out
    q_pre2 = aq.load_queue_state(repo, cid)["status"]

    got = [
        {rc_post, rc_pre1, rc_pre2}, q_post, "/compact" in post_md, "procedi" in post_md,
        fg["compaction_epoch"] >= 1, fg["last_granted_prompt_sha"], fg["last_granted_brief_id"], fg["is_z3"],
        "[RULE-REHYDRATE]" in pre1_out, q_pre1, rec.get("lease_expires_at", 0.0) > now_box[0], rec.get("child_cids"),
        q_pre2, "[S-OMEGA-COMPACT-RESUMED]" in pre2_out,
    ]
    assert got == [{0}, "PAUSED_COMPACT", True, True, True, "a" * 64, "brief_e2e", False, True, "PAUSED_COMPACT", True, ["cid_child_1"], "RUNNING", True]


def _run_latency_smoke_probes(hooks_d: Path) -> list[bool]:
    env_clean = {k: v for k, v in os.environ.items() if not k.startswith("NK_HOOK") and k != "NK_CONVERSATION_ID"}
    env_clean["NK_HOOKS_TEMP_DIR"] = str(hooks_d)
    hk_p = str(_resolve_hook_gate_script())
    py_base = [sys.executable, "-I", "-S", "-B", "-u"]
    res: list[bool] = []
    for cmd, pin, exp_d in (
        ([*py_base, hk_p, "write-gate", "--event", "PreToolUse", "--native-contract", "--ro-only", "--project-root", str(WORKSPACE_ROOT)], json.dumps({"tool_name": "read_file", "tool_input": {"path": hk_p}}), {"decision": "allow"}),
        ([*py_base, hk_p, "stop-evidence", "--event", "Stop", "--native-contract", "--enforce-stop"], json.dumps({"terminationReason": "NO_TOOL_CALL", "content": "ok"}), {"decision": "allow"}),
        ([*py_base, hk_p, "pre-invocation", "--event", "PreInvocation", "--native-contract"], "{}", {}),
    ):
        t0 = time.perf_counter()
        proc = subprocess.run(cmd, input=pin, text=True, capture_output=True, env=env_clean, check=False, timeout=15)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        res.append(proc.returncode == 0 and json.loads(proc.stdout.strip()) == exp_d and elapsed_ms < 1500.0)
    return res


def test_g2_w0a_live_hook_latency_and_enforce_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-082][C-083][P1-09] Parita zero-import e latenza -I -S -B -u su PreToolUse_RO, Stop e PreInvocation."""
    hg = load_nk_script_module("nk_hook_gate")
    ws = _make_g2_repo(tmp_path.resolve(), "ws_p109")
    hooks_d = tmp_path.resolve() / "hooks_p109" / "nk_hooks"
    hooks_d.mkdir(parents=True)
    iso_home = tmp_path.resolve() / "iso_home"
    iso_home.mkdir(parents=True)
    for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"):
        monkeypatch.setenv(k, str(iso_home))
    for k in ("NK_HOOK_DEBUG", "NK_CONVERSATION_ID", *hg._FAST_EX06_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    monkeypatch.setattr(hg, "_FAST_D4_MARKERS", tuple(m for m in hg._FAST_D4_MARKERS if m != "appdata"))

    ns_stop = hg._parse_hook_cli_args(["stop-evidence", "--event=Stop", "--native-contract", "--enforce-stop", "--project-root", str(ws)])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"terminationReason": "NO_TOOL_CALL", "content": "Completato"})))
    rc_fast = hg._try_pregate_stop_fast(ns_stop)
    out_fast = json.loads(capsys.readouterr().out.strip())
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"terminationReason": "NO_TOOL_CALL", "content": "10/10 PASS"})))
    rc_pass = hg._try_pregate_stop_fast(ns_stop)

    ro_ok = json.dumps({"tool_name": "read_file", "tool_input": {"path": str(ws / "scripts" / "pkg" / "a.py")}})
    ro_bad = json.dumps({"tool_name": "read_file", "tool_input": {"path": str(ws / ".env")}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(ro_ok))
    rc_ro = hg._try_inline_ro_only(["write-gate", "--event", "PreToolUse", "--native-contract", "--ro-only", "--project-root", str(ws)])
    out_ro = json.loads(capsys.readouterr().out.strip())
    monkeypatch.setattr(sys, "stdin", io.StringIO(ro_bad))
    rc_ro_deny = hg._try_inline_ro_only(["write-gate", "--event", "PreToolUse", "--native-contract", "--ro-only", "--project-root", str(ws)])

    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_preinv = hg._try_inline_preinvocation_idle(["pre-invocation", "--event", "PreInvocation", "--native-contract"])
    out_preinv = json.loads(capsys.readouterr().out.strip())
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_preinv_active = hg._try_inline_preinvocation_idle(["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_active"])

    got = [rc_fast, out_fast, rc_pass, rc_ro, out_ro, rc_ro_deny, rc_preinv, out_preinv, rc_preinv_active, _run_latency_smoke_probes(hooks_d)]
    assert got == [0, {"decision": "allow"}, None, 0, {"decision": "allow"}, None, 0, {}, None, [True, True, True]]


def test_g2_w2a_pkg_init_path_extension_and_no_pkgutil(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-082] Verifica _extend_pkg_path e _extend_subpkg_path senza pkgutil su overlay sys.path."""
    import _internal
    import _internal.nk_hook_gate as nhg

    base_a, base_b, missing_r = tmp_path / "root_a", tmp_path / "root_b", tmp_path / "missing_root"
    (base_a / "_internal" / "nk_hook_gate").mkdir(parents=True)
    (base_b / "_internal").mkdir(parents=True)
    monkeypatch.setattr(sys, "path", [None, str(missing_r), str(base_a), str(base_b)])
    assert _internal._extend_pkg_path([str(base_a / "_internal")], "_internal") == [str(base_a / "_internal"), str(base_b / "_internal")]
    assert nhg._extend_subpkg_path([str(base_a / "_internal" / "nk_hook_gate")], "_internal.nk_hook_gate") == [str(base_a / "_internal" / "nk_hook_gate")]

    ov_dir = tmp_path / "ov" / "scripts"
    (ov_dir / "_internal" / "nk_hook_gate").mkdir(parents=True)
    paths = [str(ov_dir.resolve()), str((WORKSPACE_ROOT / "scripts").resolve())]
    code = f"import sys; sys.path[:0] = {paths!r}; import _internal, _internal.nk_hook_gate; print('pkgutil' in sys.modules)"
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", code], capture_output=True, text=True, check=False, timeout=15)
    assert (proc.returncode, proc.stdout.strip()) == (0, "False")


def _prepare_ex06_mcp_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ol: Any, mcp: Any) -> Tuple[Path, Dict[str, str], Dict[str, Any]]:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la_std"))
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_std.key"))
    repo = _make_g2_repo(tmp_path, "mcp_lock_r")
    ol.ensure_governance_lock_hmac_key(tmp_path / "gov_std.key")
    gov_p = repo / "nk_tracking" / "governance_lock.json"
    fmap = {"pkg/a.py": ol.compute_lf_sha256(repo / "scripts" / "pkg" / "a.py")}
    ol.write_oracle_lock_manifest(gov_p, repo / "scripts", fmap, sign_hmac=True)
    return repo, fmap, json.loads(gov_p.read_text(encoding="utf-8"))


def test_g2_somega_mcp_ex06_stdlib_and_broker_worker_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[S-OMEGA] Copre nk_sovereign_mcp stdlib EX-06 gov lock, seqlock retry e --broker-worker con meta_path cleanup."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12
    from _internal.nk_sovereign_mcp import token_broker as tb

    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo, fmap, bad_d = _prepare_ex06_mcp_repo(tmp_path, monkeypatch, ol, mcp)
    loaded = mcp._load_gov_lock_files(repo)
    with pytest.raises(RuntimeError, match="non valido"):
        mcp._verify_gov_lock_hmac_if_present({**bad_d, "hmac_sha256": "xyz"})
    with pytest.raises(RuntimeError, match="mismatch"):
        mcp._verify_gov_lock_hmac_if_present({**bad_d, "hmac_sha256": "0" * 64})
    (tmp_path / "empty_gov.key").write_text("", encoding="utf-8")
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "empty_gov.key"))
    with pytest.raises(RuntimeError, match="vuota"):
        mcp._verify_gov_lock_hmac_if_present(bad_d)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "nope_gov.key"))
    with pytest.raises(RuntimeError, match="assente"):
        mcp._verify_gov_lock_hmac_if_present(bad_d)

    ct_dir = tmp_path / "ct_mcp"
    head_p = ct_dir / repo_path_hash12(repo.resolve()) / "head.json"
    head_p.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(ct_dir))
    head_p.write_text(json.dumps({"seqlock_writing": True, "seqlock_seq": 3}), encoding="utf-8")
    w_true = mcp._is_ct_seqlock_writing_stdlib(repo)
    head_p.write_text(json.dumps({"seqlock_writing": False, "seqlock_seq": 4}), encoding="utf-8")
    w_false = mcp._is_ct_seqlock_writing_stdlib(repo)
    head_p.write_text("{corrupt", encoding="utf-8")
    w_bad = mcp._is_ct_seqlock_writing_stdlib(repo)

    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_std.key"))
    orig_path, orig_meta = list(sys.path), list(sys.meta_path)
    try:
        rc_stg = mcp._run_broker_worker(repo, tmp_path / ".staging" / "scripts")
        out_stg = json.loads(capsys.readouterr().out.strip())
        monkeypatch.setattr(sys, "stdin", io.StringIO("[]"))
        rc_bad = mcp._run_broker_worker(repo, repo / "scripts")
        out_bad = json.loads(capsys.readouterr().out.strip())
        monkeypatch.setattr(tb.TokenBroker, "evaluate_and_promote", staticmethod(lambda *_a, **_kw: {"status": "OK", "exit_code": 0}))
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"repo_root": str(repo), "conv_id": "cid_w1", "dry_run": True})))
        rc_ok = mcp._run_broker_worker(repo, repo / "scripts")
        out_ok = json.loads(capsys.readouterr().out.strip())
        monkeypatch.setattr(mcp, "__file__", str(repo / "scripts" / "nk_sovereign_mcp.py"))
        monkeypatch.setattr(sys, "argv", ["nk_sovereign_mcp.py", "--repo-root", str(repo), "--broker-worker"])
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"repo_root": str(repo), "conv_id": "cid_w2", "dry_run": True})))
        rc_main = mcp.main()
        capsys.readouterr()
        (repo / "scripts" / "pkg" / "a.py").write_text("TAMPERED\n", encoding="utf-8")
        rc_tamp = mcp._run_broker_worker(repo, repo / "scripts")
        out_tamp = json.loads(capsys.readouterr().out.strip())
        (repo / "scripts" / "nk_sovereign_mcp.py").write_text("X = 1\n", encoding="utf-8")
        rc_req = mcp._run_broker_worker(repo, repo / "scripts")
        out_req = json.loads(capsys.readouterr().out.strip())
    finally:
        sys.path[:] = orig_path
        sys.meta_path[:] = orig_meta

    got = [mcp._is_cloud_mount_stdlib(Path("G:/Il mio Drive/Antigravity/NK_Hub")), mcp._is_cloud_mount_stdlib(Path("C:/Users/x/OneDrive - Org/p")), mcp._is_cloud_mount_stdlib(tmp_path), loaded == fmap, w_true, w_false, w_bad, rc_stg, out_stg["reason"], rc_bad, out_bad["status"], rc_ok, out_ok["status"], rc_main, rc_tamp, out_tamp["status"], rc_req, out_req["status"]]
    assert got == [True, True, False, True, True, False, False, 1, "worker_unsafe_path", 1, "ERROR", 0, "OK", 0, 1, "ERROR", 1, "ERROR"]


def _collect_l2_redteam_vectors(repo: Path, tmp_path: Path, key_p: Path) -> list[bool]:
    from _internal.nk_common.session_grant_store import verify_session_grant
    from _internal.nk_hook_gate import pre_invocation_anchors as z2, pre_invocation_l0 as l0, stop_evidence as sec
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    (repo / ".staging" / "lanes" / "rt_b" / "tests").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "rt_b" / "tests" / "t.py").write_text("assert 1\n", encoding="utf-8")
    brk_denies = [TokenBroker.evaluate_and_promote(repo, f"missing_cid_{i}", lane_id="rt_b", grant_key_path=key_p, report_key_path=key_p)["status"] == "DENIED" for i in range(3)]
    brk_denies += [not verify_session_grant(repo, f"missing_cid_{i}", key_path=key_p)["valid"] for i in range(3, 10)]
    tier_c_rels = ("scripts/win32_2pc_engine.py", "scripts/nk_hook_gate.py", "scripts/nk_sovereign_mcp.py", "scripts/tensor_rsi.py", "tests/evals/x.json", "scripts/_internal/nk_common/command_ledger.py")
    tier_rl_rels = ("nk_tracking/tensor_sessions/ACTIVE.json", "nk_tracking/oracle_holdout/x.json", "../esc.py", "a.py:ads", "")
    tc_batch, rl_batch = classify_staging_tier(repo, list(tier_c_rels)), classify_staging_tier(repo, list(tier_rl_rels))
    tier_denies = [tc_batch["effective_tier"] == "TIER_C" and tc_batch["broker_eligible"] is True and r in tc_batch["tier_c_paths"] for r in tier_c_rels]
    tier_denies += [rl_batch["effective_tier"] == "TIER_REDLINE" and rl_batch["broker_eligible"] is False and (r or "<empty>") in rl_batch["tier_redline_paths"] for r in tier_rl_rels]
    vez_cases = [{"verifiedExitZero": v} for v in (True, False, 1, "true", None, 0, [], {})] + [{"verified_exit_zero": v} for v in (True, False, 1, "true")]
    stop_denies = [not sec._verify_stop_evidence(None, "CONVERGED_OPTIMAL", f"c_{i}", p, repo, lambda _x: False, lambda _x: "")[0] for i, p in enumerate(vez_cases)]
    l0_f = tmp_path / "rt_l0_gate.json"
    signed_l0 = z2.write_signed_l0_gate(str(l0_f), {"turn_prompt_sha256": "c" * 64}, repo_root=str(repo), conv_id="cid_rt", key_path=str(key_p))
    l0_denies = [not z2.verify_l0_gate_hmac({**signed_l0, "tamper": i}, conv_id="cid_rt", repo_root=str(repo), key_path=str(key_p)) for i in range(12)]
    l0_f.write_text(json.dumps({**signed_l0, "tamper": 99}), encoding="utf-8")
    l0_denies.append(l0._load_verified_l0_gate(str(l0_f), "c" * 64, conv_id="cid_rt", repo_root=str(repo), key_path=str(key_p)) is None)
    return brk_denies + tier_denies + stop_denies + l0_denies


def test_g2_somega_redteam_broker_tier_stop_l0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-083][S-OMEGA] Vettori avversariali L2 su TokenBroker, session_grant_store, tier_classifier, stop_evidence e L0 HMAC."""
    repo = _make_g2_repo(tmp_path, "rt_l2_repo")
    hooks_dir = tmp_path / "rt_l2_hooks" / "nk_hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    key_p = tmp_path / "rt_l2.key"
    key_p.write_bytes(b"somega_mcp_secret_0123456789abcd")
    list(map(lambda kv: monkeypatch.setenv(kv[0], str(kv[1])), (("NK_HOOKS_TEMP_DIR", hooks_dir), ("NK_SESSION_GRANT_HMAC_KEY_PATH", key_p), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", key_p), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", key_p))))
    all_b = _collect_l2_redteam_vectors(repo, tmp_path, key_p)
    assert all(all_b) and len(all_b) == 46
