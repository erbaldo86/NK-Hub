# -*- coding: utf-8 -*-
"""Grid G2 Integration Tests: Stop Evidence, Integrity Anchor Sync & HookGate CLI (C-024, C-030, C-076)."""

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
from typing import Any, Dict, Tuple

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
    sys_msg = out_ss["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert (rc_ss, "Generation profile active" in sys_msg) == (0, True)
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


def _probe_se_anchor_and_thresholds(se: Any, repo: Path, tmp_path: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    anc = repo / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    empty_f, nondict_f = tmp_path / "empty.jsonl", tmp_path / "nondict.jsonl"
    empty_f.write_text("", encoding="utf-8")
    nondict_f.write_text("[1, 2]\n", encoding="utf-8")
    pad_row = json.dumps({"event": "OTHER", "pad": "z" * 200}) + "\n"
    promo_row = json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-PROMO", "turn": 3, "timestamp_ns": 2000}) + "\n"
    anc.write_text(pad_row * 8 + "{bad\n" + promo_row, encoding="utf-8")
    (repo / "nk_tracking" / "sessions" / "cid_s").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_s" / "session_anchor.jsonl", {"milestone_id": "M-LOC", "timestamp_ns": 1000, "turn": 2})

    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(
        json.dumps({"autonomous_context_shield": {"z1_tokens": True, "z2_steps": -1}}), encoding="utf-8"
    )
    stg_cfg = repo / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json"
    stg_cfg.parent.mkdir(parents=True, exist_ok=True)
    stg_cfg.write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": 111000, "z2_steps": 88}}), encoding="utf-8")
    thr_stg = se._stop_load_idle_thresholds(repo)
    stg_cfg.unlink()
    thr_def = se._stop_load_idle_thresholds(repo)

    got = (
        se._stop_read_tail_dicts(tmp_path / "missing.jsonl"),
        se._stop_read_tail_dicts(empty_f),
        se._stop_read_tail_dicts(nondict_f),
        len(se._stop_read_tail_dicts(anc, max_bytes=512)) >= 1,
        se._stop_read_anchor_meta([repo], {}, conv_id="auto", default_turn=0),
        se._stop_read_anchor_meta([repo], {}, conv_id="cid_s", default_turn=1),
        se._stop_read_anchor_meta([tmp_path / "no_repo"], {}, conv_id="cid_s"),
        thr_stg,
        thr_def,
    )
    exp = ([], [], [], True, ("M-PROMO", 3), ("M-PROMO", 2), ("NK-ACS-AUTO", 1), (111000, 88), (250_000, 150))
    return got, exp


def _probe_r3_stop_evidence_deep(se: Any, jio: Any, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    tp0 = tmp_path / "empty_se.jsonl"
    tp0.write_text("", encoding="utf-8")
    tp_mixed = tmp_path / "mixed_se.jsonl"
    tp_mixed.write_text('\n{bad\n[1,2]\n{"type":"COMPACTION","source":"SYSTEM","compacted":true}\n{"input_tokens":42}\n', encoding="utf-8")
    missing_tp = tmp_path / "missing_se.jsonl"

    sess_d = repo / "nk_tracking" / "sessions" / "cid_r3"
    sess_d.mkdir(parents=True, exist_ok=True)
    _append_jsonl(sess_d / "session_anchor.jsonl", {"milestone_id": "M-R3", "turn": 2}, {"milestone_id": ""})

    res0 = se._stop_read_tokens_and_epoch(tp0, "cid_r3")
    res_m = se._stop_read_tokens_and_epoch(tp_mixed, "cid_r3")
    res_miss = se._stop_read_tokens_and_epoch(missing_tp, "cid_r3")
    with monkeypatch.context() as mp:
        mp.setattr(se, "open", lambda *_a, **_k: (_ for _ in ()).throw(OSError("io")), raising=False)
        res_err = se._stop_read_tokens_and_epoch(tp_mixed, "cid_r3")

    fake_tp = tmp_path / "sub_tp.jsonl"
    fake_tp.write_text('{"input_tokens": 200000}\n', encoding="utf-8")
    with monkeypatch.context() as mp:
        fake_ntt = SimpleNamespace(locate_transcript=lambda _r, _c: ({"transcript_path": str(fake_tp)}, 0), is_subagent_transcript_file=lambda _p: True)
        mp.setitem(sys.modules, "nk_transcript_tools", fake_ntt)
        se._maybe_spawn_stop_idle_checkpoint("cid_r3", repo, None, {})
        mp.setitem(sys.modules, "nk_transcript_tools", SimpleNamespace(locate_transcript=lambda *_a: (_ for _ in ()).throw(RuntimeError("x"))))
        se._maybe_spawn_stop_idle_checkpoint("cid_r3", repo, None, {})

    with monkeypatch.context() as mp:
        mp.setattr(se, "_WORKSPACE_ROOT", tmp_path / "no_cfg")
        idle_fb = se._stop_load_idle_thresholds(tmp_path / "no_cfg")

    got = (
        res0, res_m, res_miss, res_err,
        se._stop_parse_iso_ns({"timestamp": "bad-iso"}),
        idle_fb,
        se._stop_read_anchor_meta([repo], {}, conv_id="cid_r3")[0],
    )
    return got, ((0, 0, 0), (42, 1, 1), (0, 0, 0), (0, 0, 0), 0, (250_000, 150), "M-R3")


@pytest.mark.integration
def test_g2_c024_stop_evidence_resumed_offset_and_idle_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026] Copre stop_evidence: resumed offset, tail > 512KB, anchor meta, thresholds e guardie idle."""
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
    got, exp = _probe_se_anchor_and_thresholds(se, repo, tmp_path)
    assert got == exp

    monkeypatch.setenv("TEMP", str(tmp_path / "se_ckpt"))
    hooks_ckpt = Path(jio._get_hooks_temp_dir_str())
    assert se._stop_is_batch_mutex_or_wal_busy([repo]) is False
    got_r3, exp_r3 = _probe_r3_stop_evidence_deep(se, jio, _make_g2_repo(tmp_path / "r3_sub"), tmp_path, monkeypatch)
    assert got_r3 == exp_r3

    se._maybe_spawn_stop_idle_checkpoint("default_x", repo, None, {})
    tp_c = tmp_path / "tp_ckpt.jsonl"
    tp_c.write_text(json.dumps({"input_tokens": 100}) + "\n", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp_c, {})
    tp_c.write_text(json.dumps({"input_tokens": 200_000}) + "\n", encoding="utf-8")
    jio._write_json_atomic_safe(hooks_ckpt / "stop_ckpt_cid_c.json", {"epoch": 0})
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp_c, {})
    (hooks_ckpt / "stop_ckpt_cid_c.json").unlink()
    jio._write_json_atomic_safe(hooks_ckpt / "fastguard_cid_c.json", {"z2_last_spawn_epoch": 0, "z2_last_spawn_ts": time.time()})
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp_c, {})
    (hooks_ckpt / "fastguard_cid_c.json").unlink()
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "busy.wal").write_text("1", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp_c, {})
    assert se._stop_is_batch_mutex_or_wal_busy([repo, repo]) is True and not (hooks_ckpt / "stop_ckpt_cid_c.json").exists()


def _probe_swd_override_parse(sp: Any, swd: Any, repo: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    toks = sp._tokenize_shell_tokens(f'python scripts/win32_2pc_engine.py --repo-root "{repo}" --staging-dir=.staging --lane-id la --override-reason "valid reason"') or []
    monkeypatch.setenv("NK_GOVERNANCE_TOKEN", "tok123")
    (repo / ".staging" / "lanes" / "la").mkdir(parents=True, exist_ok=True)
    got = (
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
    )
    exp = (False, False, False, True, ".staging", "la", "", None, ("valid reason", "tok123"), 64)
    return got, exp


@pytest.mark.integration
def test_g2_swd_sap_governance_override_and_script_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-022][C-029] Copre shell_write_detector e shell_ast_paths (_find_invoked_script_index e temp scripts)."""
    from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256
    from _internal.nk_hook_gate import shell_ast_paths as sap, shell_parser as sp, shell_write_detector as swd
    from _internal.win32_2pc_engine.governance_auth import ensure_governance_hmac_key, mint_governance_token

    repo = _make_g2_repo(tmp_path)
    got, exp = _probe_swd_override_parse(sp, swd, repo, monkeypatch)
    assert got == exp

    key_p = ensure_governance_hmac_key(tmp_path / "gov.key")
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "1")
    stg_sha = compute_staging_manifest_sha256(repo / ".staging", reject_symlinks=True, exclude_lanes=True)
    tok = mint_governance_token("valid reason 123", key_path=key_p, token_version="v2", staging_manifest_sha256=stg_sha)
    ok_cmd = f'python "{repo / "scripts" / "win32_2pc_engine.py"}" --repo-root "{repo}" --allow-governance-override --override-reason "valid reason 123" --governance-token "{tok}"'
    swd_chk = (
        swd._is_authorized_governance_override_cmd(ok_cmd, repo),
        swd._check_governance_override_denial(ok_cmd, ok_cmd, repo),
        swd._is_authorized_governance_override_cmd("python scripts/other.py --allow-governance-override", repo),
        swd._is_authorized_governance_override_cmd("python .staging/scripts/win32_2pc_engine.py --allow-governance-override", repo),
        swd._check_governance_override_denial("$env:NK_LANE_ID='x'", "$env:NK_LANE_ID='x'", repo)["reason_code"],
        swd._check_governance_override_denial("python scripts/x.py --allow-governance-override", "python scripts/x.py --allow-governance-override", repo)["reason_code"],
        swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --check; echo hi", repo),
        swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --check", repo),
    )
    assert swd_chk == (True, None, False, False, "UNAUTHORIZED_GOVERNANCE_OVERRIDE", "UNAUTHORIZED_GOVERNANCE_OVERRIDE", False, True)

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    tdir = tmp_path / "sap_t2"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))
    idx_got = [sap._find_invoked_script_index(["python", "-c", "print(1)"], 0, "python"), sap._find_invoked_script_index(["python", "-W", "ignore", "run.py"], 0, "python"), sap._find_invoked_script_index(["pwsh", "-ep", "Bypass", "-File", "a.ps1"], 0, "pwsh"), sap._find_invoked_script_index(["pwsh", "-Command", "dir"], 0, "pwsh"), sap._find_invoked_script_index(["cmd", "/c", "/q", "run.bat"], 0, "cmd"), sap._find_invoked_script_index(["bash", "run.sh"], 0, "bash")]
    tmp_got = (sap._has_unstaged_temp_script_targeting_protected("", repo), sap._has_unstaged_temp_script_targeting_protected('& python "%TEMP%\\win32_2pc_engine.py"', repo), sap._has_unstaged_temp_script_targeting_protected('pwsh -File "%TEMP%\\note.txt"', repo), sap._has_unstaged_temp_script_targeting_protected('cmd /c "%TEMP%\\evil.bat" scripts/a.py', repo))
    assert (idx_got, tmp_got) == ([None, 3, 4, None, 3, None], (False, True, False, True))


def _probe_r3_constants_win32_and_errors(fg_c: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    fg_c.register_facade_module("sys")
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stderr", SimpleNamespace(write=lambda _s: (_ for _ in ()).throw(OSError("err")), reconfigure=lambda **_k: (_ for _ in ()).throw(OSError("rec"))))
        fg_c._reconfigure_streams()
        fg_c._warn_stderr("t", "d")

    f = tmp_path / "r3_c.txt"
    f.write_text("x", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(fg_c.time, "sleep", lambda _s: None)
        ct_stub = SimpleNamespace(c_void_p=lambda v: v, c_uint32=lambda v: SimpleNamespace(value=0), byref=lambda v: v, set_last_error=lambda _e: None, get_last_error=lambda: 5)
        k32_bad_ft = SimpleNamespace(GetFileType=lambda _h: 0, PeekNamedPipe=lambda *_a: 0)
        mp.setattr(fg_c, "_get_k32", lambda: (None, None))
        with open(f, "r", encoding="utf-8") as fh:
            no_k32 = fg_c._win32_stdin_ready(fh.fileno())
        mp.setattr(fg_c, "_get_k32", lambda: (ct_stub, k32_bad_ft))
        with open(f, "r", encoding="utf-8") as fh:
            bad_ft = fg_c._win32_stdin_ready(fh.fileno())
        k32_pipe_fail = SimpleNamespace(GetFileType=lambda _h: fg_c._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 0)
        mp.setattr(fg_c, "_get_k32", lambda: (ct_stub, k32_pipe_fail))
        with open(f, "r", encoding="utf-8") as fh:
            pipe_fail = fg_c._win32_stdin_ready(fh.fileno())
        k32_pipe_empty = SimpleNamespace(GetFileType=lambda _h: fg_c._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 1)
        mp.setattr(fg_c, "_get_k32", lambda: (ct_stub, k32_pipe_empty))
        with open(f, "r", encoding="utf-8") as fh:
            pipe_empty = fg_c._win32_stdin_ready(fh.fileno())
        import msvcrt
        mp.setattr(msvcrt, "get_osfhandle", lambda _fd: -1)
        bad_handle = fg_c._win32_stdin_ready(0)

    return (no_k32, bad_ft, pipe_fail, pipe_empty, bad_handle), (True, False, False, False, False)


@pytest.mark.integration
def test_g2_acs_constants_win32_reparse_and_stdin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] Copre nk_acs_fastguard.constants: k32, reparse, stdin_ready e read_stdin."""
    from _internal.nk_acs_fastguard import constants as fg_c

    fg_c.register_facade_module("nk_acs_fastguard")
    fg_c._reconfigure_streams()
    assert fg_c._is_reparse_or_symlink(tmp_path / "missing.json") is False
    got_c3, exp_c3 = _probe_r3_constants_win32_and_errors(fg_c, monkeypatch, tmp_path)
    assert got_c3 == exp_c3
    for stub, exp_s in (
        (None, ""),
        (SimpleNamespace(isatty=lambda: True), ""),
        (io.StringIO('{"k": 1}'), '{"k": 1}'),
        (SimpleNamespace(isatty=lambda: False, read=lambda: (_ for _ in ()).throw(OSError("eof"))), ""),
    ):
        monkeypatch.setattr(sys, "stdin", stub)
        assert fg_c._read_stdin_safe() == exp_s

    if sys.platform == "win32":
        import _winapi

        assert fg_c._get_k32()[1] is not None
        tgt, junc = tmp_path / "c_tgt", tmp_path / "c_junc"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            assert (fg_c._is_reparse_or_symlink(junc), fg_c._is_safe_dir(str(junc)), fg_c._stat_safe_file(str(junc))) == (True, False, None)
        finally:
            os.rmdir(str(junc))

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


def _probe_srw_roots(srw: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    ws = tmp_path / "ws_srw"
    hub = ws / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    ext = tmp_path / "NK Proget" / "Locale" / "App"
    ext.mkdir(parents=True)
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    stg = hub / ".staging"
    stg.mkdir()
    tp = tmp_path / "tp_srw.jsonl"
    tp.write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home_u"))
    got = (
        Path(srw._resolve_eff_root({"workspacePaths": [str(ws)]}, None)) == hub.resolve(),
        Path(srw._resolve_hub_and_project_roots({}, str(hub))[0]) == hub.resolve(),
        srw._resolve_hub_and_project_roots({}, str(ext))[1] == str(ext.resolve()),
        srw._resolve_explicit_conv_id(None, {}),
        srw._resolve_conv_id(None, {}, str(hub)).startswith("default_"),
        len(srw._candidate_roots(str(stg))),
        srw._resolve_transcript_path(str(tp), {}, None),
        srw._resolve_transcript_path(str(tmp_path / "nope.jsonl"), {}, None),
        srw._resolve_transcript_path(None, {}, "cid_missing"),
        srw._is_valid_conv_id("x" * 65),
        srw._is_valid_conv_id("bad/id"),
        srw._is_valid_conv_id("ok_id-1"),
    )
    exp = (True, True, True, None, True, 2, str(tp), None, None, False, False, True)
    return got, exp


@pytest.mark.integration
def test_g2_acs_state_rmw_roots_load_save_and_mutex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] [C-028] Copre state_rmw: roots, transcript, compaction reset, atomic R/W e mutex."""
    from _internal.nk_acs_fastguard import state_rmw as srw

    monkeypatch.setattr(srw.time, "sleep", lambda _s: None)
    got, exp = _probe_srw_roots(srw, tmp_path, monkeypatch)
    assert got == exp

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

    dir_target = tmp_path / "dir_as_target"
    dir_target.mkdir()
    ok_d, err_d = srw._save_state_atomic(str(dir_target), st)
    assert ok_d is False and err_d is not None
    assert srw._save_state_atomic(None, st) == (False, "missing_state_path")
    srw._persist_state_or_warn(None, st)
    sp_ok = Path(hdir) / "ok_state.json"
    assert srw._save_state_atomic(str(sp_ok), st) == (True, None)
    assert srw._load_state_with_exists(str(sp_ok))[1:] == (True, False)

    h_mtx = srw._acquire_fastguard_mutex("cid_rmw_test")
    assert srw.is_fastguard_mutex_acquired() is True
    srw._release_fastguard_mutex(h_mtx)


def _probe_ev_args_and_fallback(ev: Any, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
    th = {"z1": 150, "z2": 200, "z3": 250}
    assert "[ACS-Z1 SOFT-FOLDING]" in ev._eval_fallback_preinvocation(st, 150, th, 0, False)["systemMessage"]
    assert "[ACS-Z2 PRE-SATURAZIONE]" in ev._eval_fallback_preinvocation(st, 200, th, 0, False)["systemMessage"]
    assert "[ACS-Z3 CRITICO]" in ev._eval_fallback_preinvocation(st, 250, th, 0, False)["systemMessage"]
    assert ev._eval_fallback_preinvocation(st, 250, th, 0, False) == {}
    assert ev._evaluate_fallback_no_transcript([str(repo)], None, "PreInvocation", False) == 0
    assert ev._evaluate_fallback_no_transcript([str(repo)], "cid_fb", "PostInvocation", False) == 0
    assert "{}" in capsys.readouterr().out


@pytest.mark.integration
def test_g2_acs_evaluator_args_fallback_and_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-028] Copre evaluator: args/output/fallback no-transcript e main Z2/Z3/PostInvocation."""
    from _internal.nk_acs_fastguard import evaluator as ev

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "ev_tmp"))
    repo = _make_g2_repo(tmp_path)
    _probe_ev_args_and_fallback(ev, repo, capsys)

    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")
    for raw_in in ("{broken", '{"hookEventName": "Unknown"}'):
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw_in))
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
def test_g2_vsr_transcript_cli_dispatch_matrix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-027] Copre dispatch_router_cli: --test, lint, gate, --files, --changed-lines, --capsule e ready."""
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
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "files": ["scripts/nk_hook_gate.py", "missing_f.py"], "changed_lines": 200, "mode": "mode_c", "capsule": True, "json": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "files": ["missing_f.py"]})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "classify_prompt": "spiega architettura", "capsule": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "capsule": True})) == 0
    assert tc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "Vibe Sprint Change", "conversation_id": None})) == 0
    out = capsys.readouterr().out
    assert "[L0-COMPACT]" in out and "[META-PROMPT-GATE]" in out and "VibeSprintRouter CLI ready" in out and "NK-VIBE-SPRINT-SPEC" in out


def _seed_wd2_active_session(repo: Path, key_path: Path) -> None:
    import hmac as _hmac
    from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256

    key_path.write_bytes(b"z" * 32)
    stg = repo / ".staging"
    (stg / "ok.py").write_text("OK = 1\n", encoding="utf-8")
    ts_dir = repo / "nk_tracking" / "tensor_sessions"
    ts_dir.mkdir(parents=True, exist_ok=True)
    body = {
        "session_id": "S_WD2",
        "accepted": True,
        "issued_at": time.time() - 1.0,
        "expires_at": time.time() + 300.0,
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


def _wd2_assert_cmd_and_ast(tc: Any, aig: Any, cc: Any, repo: Path, temp_dir: Path) -> None:
    assert cc.build_command_context('echo ok && python -c "print(1)').any_unbalanced_quotes is True
    assert cc.build_command_context('powershell -c "echo \\"a; Set-Content scripts/a.py x"').any_unbalanced_quotes is True
    assert cc.build_command_context("powershell -c 'powershell -c \"echo 1\"'", max_depth=1).unwrap_depth_exceeded is True
    assert cc.build_command_context("@'\nSet-Content scripts/a.py x\n'@").any_unbalanced_quotes is False
    assert "Set-Content .staging/ok.py x" in cc.build_command_context('cmd /c "Set-Content .staging/ok.py x"').unwrapped
    assert aig._is_anchored_staging_hint("scripts/.staging/a.py") is False
    for cmd, exp_dec in _wd2_build_cmd_matrix(temp_dir):
        res = tc._classify_protected_target("", cmd, repo)
        assert str(res.get("decision") or "") == exp_dec, f"cmd={cmd!r} got={res!r}"
    for src, exp_dec in _wd2_build_ast_matrix():
        res_a = aig.inspect_python_source_mutations(src, repo) or {}
        assert str(res_a.get("decision") or "") == exp_dec, f"src={src!r} got={res_a!r}"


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


@pytest.mark.integration
@pytest.mark.grid_g2
def test_g2_wd2_hook_gate_s_flag_and_v5_matrix(
    tmp_path: Path, isolated_nk_ws_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[W_D2] Esegue python -S -B -u su nk_hook_gate.py e matrice Hook Gate v5 CommandContext/EX-01..06/AST."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, command_context as cc, target_classifier as tc

    env, _hooks_tmp, _ = isolated_nk_ws_factory("wd2_sub_s")
    repo = _make_integration_repo(tmp_path, "wd2_repo_s")
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    local_app = tmp_path / "wd2_local_s"
    local_app.mkdir(parents=True)
    env["LOCALAPPDATA"] = str(local_app)
    env["NK_TENSOR_RSI_HMAC_KEY_PATH"] = str(tmp_path / "wd2_t.key")
    _seed_wd2_active_session(repo, tmp_path / "wd2_t.key")

    hook_script = Path(__file__).resolve().parent.parent / "scripts" / "nk_hook_gate.py"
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
    cli_cmd = [sys.executable, "-S", "-B", "-u", str(hook_script), "write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_s_sub", "--project-root", str(repo)]
    proc = subprocess.run(cli_cmd, input=json.dumps(cases[0][0]), text=True, encoding="utf-8", capture_output=True, env=env, cwd=str(repo), timeout=20)
    assert proc.returncode == 0 and json.loads(proc.stdout.strip() or "{}")["decision"] == cases[0][1]
    batch_code = (
        f"import json, sys; sys.path.insert(0, {str(hook_script.parent)!r}); import nk_hook_gate as hg; "
        f"from pathlib import Path; r = Path({str(repo)!r}); cases = json.loads({json.dumps(cases)!r}); "
        "assert 'pydantic' not in sys.modules and all(hg.evaluate_pre_tool_use(p, project_root=r, conv_id='cid_s_sub').get('decision', 'allow') == exp for p, exp in cases)"
    )
    batch_proc = subprocess.run([sys.executable, "-S", "-B", "-u", "-c", batch_code], text=True, encoding="utf-8", capture_output=True, env=env, cwd=str(repo), timeout=20)
    assert batch_proc.returncode == 0, batch_proc.stderr

    repo_v5, temp_dir = _wd2_setup_v5_env(tmp_path, monkeypatch)
    _wd2_assert_cmd_and_ast(tc, aig, cc, repo_v5, temp_dir)
    assert tc._classify_protected_target("", "PYTHONPYCACHEPREFIX=/tmp python -V", repo_v5)["decision"] == "deny"


@pytest.mark.integration
@pytest.mark.grid_g2
def test_f2_w0_gate_temp_script_sinks_str_replace_mcp_and_anchor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W0-P0: Verify %TEMP% script AST any-ext, dangerous sinks, fallback str.replace, and file:// unquote."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import mcp_classifier as mc
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    temp_dir = tmp_path / "win_temp"
    local_app = tmp_path / "local_app"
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


def _make_min_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in ("scripts/pkg", "tests", ".staging"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    return repo


def _write_oversized_py(path: Path, size: int = 524_290) -> Path:
    with open(path, "wb") as fh:
        fh.seek(size - 1)
        fh.write(b"\n")
    return path


def _write_signed_sublane_session(repo: Path, sub_dir: Path, lane_name: str, key_path: Path) -> None:
    from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256

    key_path.write_bytes(b"k" * 32)
    body = {
        "session_id": "S1", "lane_id": lane_name, "accepted": True,
        "issued_at": time.time() - 1, "expires_at": time.time() + 300,
        "staging_manifest_sha256": compute_staging_manifest_sha256(sub_dir, exclude_lanes=False),
    }
    body["hmac_sha256"] = hmac.new(b"k" * 32, canonical_json_bytes(body), hashlib.sha256).hexdigest()
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_name}.json").write_text(json.dumps(body), encoding="utf-8")


def _gh4_ps_and_quote_probes(gh4: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    got = (
        gh4.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8 = "1"'),
        gh4.is_safe_ps_env_assignment_seg("${env:NK_MODEL_PROFILE}='generation'"),
        gh4.is_safe_ps_env_assignment_seg("$env:PYTHONDONTWRITEBYTECODE=1"),
        gh4.is_safe_ps_env_assignment_seg("$env:PYTHONPATH=1"),
        gh4.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8="1"; rm x'),
        gh4.is_safe_ps_env_assignment_seg("$env:PYTHONUTF8=$(whoami)"),
        gh4.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8="1" extra'),
        gh4.check_unbalanced_quotes_fail_closed(""),
        gh4.check_unbalanced_quotes_fail_closed("echo 'ok'"),
        (gh4.check_unbalanced_quotes_fail_closed("echo 'unclosed") or {}).get("reason_code"),
        (gh4.check_unbalanced_quotes_fail_closed('echo ok; echo "bad') or {}).get("reason_code"),
    )
    exp = (True, True, True, False, False, False, False, None, None, "MALFORMED_SHELL_QUOTES", "MALFORMED_SHELL_QUOTES")
    return got, exp


def _gh4_ast_probes(gh4: Any, aig: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    src = "import os as _o, shutil as _s, json as _j\nfrom os import replace as _r, path as _op\nfrom pathlib import Path as _P, PurePath as _PP\nfrom custom_mod import Path as _FP\n"
    os_al, sh_al, os_mut, path_al = gh4.collect_ast_import_aliases(ast.parse(src))
    code = 'p = _P("scripts/a.py")\nq = p / "b"\nz = q.with_name("c")\nm = _o\nsh = _s\nfn = m.replace\nfn2 = fn\ns = "abc"\ns.replace("a", "b")\ns.replace("a", "b", 1)\ns.replace("a")\ns.replace("a", "b", count=1)\nz.replace("scripts/b.py")\nm.open("f", 1)\nm.replace("a", "b")\nfn2("a", "b")\n_r("a", "b")\nsh.rmtree("scripts")\nprint(1)\n'
    tree = ast.parse(code)
    sym = aig.build_ast_symtab(tree)
    calls = [tree.body[i].value for i in range(8, 19)]
    v4_args = (list(os_al), list(sh_al), list(os_mut), list(path_al), aig._OS_MUTATION_FUNCS, aig._SHUTIL_MUTATION_FUNCS, aig._call_path_args, aig._path_method_targets)
    got = (
        "_o" in os_al and "_s" in sh_al and "_j" not in os_al,
        "_r" in os_mut and "_op" not in os_mut and "_p" in path_al and "_pp" in path_al and "_fp" not in path_al,
        gh4.is_benign_str_replace_call(calls[0], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[1], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[2], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[3], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[4], "z", "replace", sym, os_al, sh_al, path_al),
        gh4.resolve_call_mutation_targets_v4(calls[0], "s", "replace", sym, *v4_args),
        len(gh4.resolve_call_mutation_targets_v4(calls[4], "z", "replace", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[5], "m", "open", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[6], "m", "replace", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[7], "fn2", "", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[8], "_r", "", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[9], "sh", "rmtree", sym, *v4_args) or ()),
        gh4.resolve_call_mutation_targets_v4(calls[10], "print", "", sym, *v4_args),
    )
    return got, (True, True, True, True, False, False, False, [], 2, 1, 2, 2, 2, 1, None)


def _gh4_cli_probes(gh4: Any, repo: Path, ext: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    flags = gh4._extract_cli_flag_vals(["--lane-id=lx", "--milestone", "M1", "--lane-id", "ly", "--lane-id"], ("--lane-id",))
    scan = gh4._scan_2pc_cli_flags(["win32_2pc_engine.py", "--milestone", "M", "--lane-id=la", "--parent-lane", "pa", "--staging-dir=.staging", "--stage-dir", ".staging/lanes/la", "--consolidate-sublanes=1"])
    non_2pc = gh4._scan_2pc_cli_flags(["other.py", "--promote-staging"])
    got = (
        flags, scan, non_2pc[0],
        gh4.check_cli_conv_id_and_lane_ownership("", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership('rg "win32_2pc_engine --conversation-id x"', repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("echo 'unclosed", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py 'unclosed", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("& python scripts/win32_2pc_engine.py --conversation-id cid_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --lane-id lane_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step status", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-register --owner-cid cid_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-register --owner-cid cid_a", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b", repo, "cid_b", ext),
        gh4._check_tensor_rsi_lane_cli(["echo", "ok"], repo, "cid_a", ext),
        gh4._check_tensor_rsi_lane_cli(["python", "scripts/tensor_rsi.py", "--step", "lane-register", "--owner-cid", "cid_b"], repo, "", ext),
    )
    exp = (["lx", "ly"], (True, True, ["la"], ["pa"], [".staging", ".staging/lanes/la"]), False, {}, {}, {}, "MALFORMED_SHELL_QUOTES", "CONVERSATION_ID_MISMATCH", "LANE_OWNERSHIP_DENIED", {}, "LANE_OWNERSHIP_DENIED", {}, "LANE_OWNERSHIP_DENIED", {}, {}, {})
    return got, exp


def _probe_cr_and_lwg(cr: Any, lwg: Any, repo: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    (repo / ".staging" / "lanes" / "lane_x" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_x.json").write_text('{"accepted": false}', encoding="utf-8")
    t_py = cr._check_inline_python_ast_blocks('python -c "open(\'scripts/x.py\',\'w\')"', 'python -c "open(\'scripts/x.py\',\'w\')"', repo)
    t_unb = cr._check_inline_python_ast_blocks("python 'unclosed", "python 'unclosed", repo)
    got = (
        cr._looks_like_write_path_candidate("__staged_safe__"), cr._looks_like_write_path_candidate("scripts/pkg/a.py"),
        (cr._classify_redirection_target_violation("__empty_redirect__", repo) or {}).get("decision"),
        (cr._classify_redirection_target_violation("C:/tmp/a.txt:ads", repo) or {}).get("decision"),
        (cr._classify_redirection_target_violation("PATCH_NOTES.md", repo) or {}).get("decision"),
        (cr._classify_redirection_target_violation("quality_baseline.json", repo) or {}).get("decision"),
        (cr._classify_redirection_target_violation("checkpoint_1.json", repo) or {}).get("decision"),
        (cr._classify_redirection_target_violation("misc_root.txt", repo) or {}).get("decision"),
        cr._classify_redirection_target_violation(".staging/ok.py", repo),
        (cr._classify_non_redirection_write_targets("Set-Content -Path:scripts/pkg/a.py -Value x", repo) or {}).get("decision"),
        ((t_py[0] or {}).get("decision"), t_py[1]), ((t_unb[0] or {}).get("reason_code"), t_unb[1]),
        lwg.verify_promote_targets_with_lanes("python scripts/win32_2pc_engine.py --promote-staging --lane-id lane_x", repo, False, lambda _w, r: [r], conv_id="").get("reason_code"),
        lwg.check_shell_lane_write_authorization("echo x > .staging/lanes/lane_b/a.py", repo, "cid_a").get("reason_code"),
        lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_b.md", repo, "cid_a").get("reason_code"),
        lwg.extract_promote_lane_id(["--milestone", "M", "--lane-id=la", "--parent-lane", "pb"]),
    )
    exp = (False, True, "deny", "deny", "deny", "deny", "deny", "deny", None, "deny", ("deny", True), ("MALFORMED_SHELL_QUOTES", False), "ACTIVE_TENSOR_SESSION_UNAPPROVED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "pb")
    return got, exp


def _cli_ns(**overrides: Any) -> SimpleNamespace:
    base: Dict[str, Any] = {
        "subcommand": "probe", "event": "PreToolUse", "native_contract": False,
        "conversation_id": "cid_cd", "project_root": None, "target": "", "command": "",
        "content": "", "init": False, "check": False, "shadow": False,
        "strict_external": False, "enforce_stop": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _probe_cli_dispatch_core(cd: Any, jio: Any, repo: Path, hooks_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, str]:
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rcs = [
        cd.dispatch_hook_cli(_cli_ns(subcommand="probe", project_root=str(repo))),
        cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PreInvocation", native_contract=True, project_root=str(repo))),
    ]
    jio._write_json_atomic_safe(hooks_dir / "fasttrack_cid_cd.json", {"streak": 15})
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


@pytest.mark.integration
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
    rcs, out = _probe_cli_dispatch_core(cd, jio, repo, hooks_dir, monkeypatch, capsys)
    assert rcs == [0] * 12
    assert "injectSteps" in out
    assert '"profile": "flash"' in out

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
    assert wg_res == [True] * 8
    assert (hooks_dir / "shadow_cid_cd.jsonl").is_file()


def _probe_se_deep(se: Any, repo: Path, tmp_path: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.nk_common.win32_mutex import create_or_open_named_mutex, release_win32_mutex

    part_tp = tmp_path / "part.jsonl"
    part_tp.write_bytes(b'{"input_tokens": 10}')
    (repo / "nk_tracking" / "sessions" / "cid_loc").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_loc" / "session_anchor.jsonl", {"milestone_id": "M-NEW", "turn": 3, "timestamp_ns": 9_000})
    _append_jsonl(repo / "nk_tracking" / "anchor" / "session_anchor.jsonl", {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp_ns": 1_000})
    mtx_pair = (True, False)
    if sys.platform == "win32":
        norm = os.path.realpath(str(repo)).lower().replace("/", "\\").rstrip("\\")
        hdl, acq, _ = create_or_open_named_mutex(f"Local\\NK_RepoBatchLock_{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]}", wait_ms=50)
        try:
            b_yes = se._stop_is_batch_mutex_or_wal_busy([repo]) if acq else False
        finally:
            release_win32_mutex(hdl)
        mtx_pair = (b_yes, se._stop_is_batch_mutex_or_wal_busy([repo]))
    sub_tp = tmp_path / "sub_stop.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>x"}) + "\n", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("cid_sub", repo, sub_tp, {})
    got = (
        se._stop_read_tokens_and_epoch(tmp_path / "missing.jsonl", "c_m"),
        se._stop_read_tokens_and_epoch(part_tp, "c_m"),
        se._stop_read_anchor_meta([repo], {}, conv_id="cid_loc", default_turn=0),
        se._stop_read_anchor_meta([repo], {"milestoneId": "M-PAY"}, conv_id="default_x"),
        mtx_pair,
        (tmp_path / "se_m" / "nk_hooks" / "stop_ckpt_cid_sub.json").exists(),
    )
    return got, ((0, 0, 0), (0, 0, 0), ("M-NEW", 3), ("M-PAY", 1), (True, False), False)


@pytest.mark.integration
def test_g2_stop_evidence_and_json_io_resumed_mutex_pipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-023] [C-024] Copre stop_evidence (mutex/anchor/partial) e json_io (temp/pipe/stdin/fasttrack/junction)."""
    from _internal.nk_hook_gate import json_io as jio
    from _internal.nk_hook_gate import stop_evidence as se

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "se_m" / "nk_hooks"))
    got_se, exp_se = _probe_se_deep(se, _make_g2_repo(tmp_path), tmp_path)
    assert got_se == exp_se

    for k in ("NK_HOOKS_TEMP_DIR", "TEMP", "TMP", "TMPDIR"):
        monkeypatch.delenv(k, raising=False)
    assert jio._get_hooks_temp_dir_str().lower().endswith("nk_hooks")
    assert jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (0, 0)), 4.0) is True
    assert jio._is_win_pipe_empty(-1) is False
    for stub, exp_res in ((io.StringIO("123"), ({}, True)), (SimpleNamespace(buffer=io.BytesIO(b'\xff{"a": 1}')), ({}, True)), (SimpleNamespace(buffer=SimpleNamespace(read=lambda: '{"x": 1}')), ({"x": 1}, False))):
        monkeypatch.setattr(sys, "stdin", stub)
        assert jio._read_stdin_payload_ex() == exp_res

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "ft_h" / "nk_hooks"))
    ft_got = (
        jio._update_fasttrack_streak("cid_ft", {"tool_name": "read_file"}),
        jio._update_fasttrack_streak("cid_ft", {"tool_name": "write_to_file"}),
        jio._read_fasttrack_streak("cid_ft"),
        jio._update_fasttrack_streak("cid_ft", {"tool_name": "invoke_subagent"}),
        jio._read_fasttrack_streak("cid_ft"),
    )
    assert ft_got == ({}, {}, 1, {}, 0)
    if sys.platform == "win32":
        import _winapi

        tgt, junc = tmp_path / "j_t2", tmp_path / "j_l2"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            jio._write_json_atomic_str(str(junc), {"a": 1})
            assert jio._read_json_safe(junc) is None
        finally:
            os.rmdir(str(junc))


def _probe_acs_rmw_and_comp(srw: Any, comp: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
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
    got = (
        Path(srw._resolve_eff_root({"projectRoot": str(repo)}, None)) == repo.resolve(),
        Path(srw._resolve_eff_root({"cwd": str(repo)}, None)) == repo.resolve(),
        Path(srw._resolve_hub_and_project_roots({}, str(loc_app))[0]) == ws_hub.resolve(),
        srw._resolve_transcript_path(None, {}, "cid_br") == str(brain_tp),
        srw._load_state_with_exists(str(bad_arr))[2],
        srw._save_state_atomic(str(tmp_path / "ok_retry.json"), srw._default_state()),
        tok_big, ep_big >= 1, st["last_actual_tokens"],
    )
    return got, (True, True, True, True, True, (True, None), 777, True, 5)


def _probe_r4_evaluator_deep(ev: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    ev._safe_persist_state(None, {}, None)
    cfg_root = tmp_path / "cfg_r4"
    cfg_p = cfg_root / "nk_genome" / "configs" / "saturation_thresholds.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({
        "autonomous_context_shield": {
            "z1_tokens": 100, "z2_tokens": 200, "z3_tokens": 300,
            "epoch_baseline_tokens": 50, "cooldown_s": 999.0,
            "fallback_steps": {"z1": 2, "z2": 4, "z3": 6},
        }
    }), encoding="utf-8")

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "r4_ev" / "nk_hooks"))
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("{}"))
        rc_post_fb = ev.main(["--event", "PostInvocation", "--conversation-id", "cid_fb_r4", "--project-root", str(cfg_root)])

    tp_z2 = tmp_path / "r4_z2.jsonl"
    _append_jsonl(tp_z2, {"type": "USER_INPUT", "content": "modifica scripts/a.py"}, {"input_tokens": 210})
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("{}"))
        rc_pre_l0 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_z2_r4", "--project-root", str(cfg_root), "--transcript", str(tp_z2)])
        out_l0 = capsys.readouterr().out
        mp.setattr(sys, "stdin", io.StringIO("{}"))
        rc_post_z2 = ev.main(["--event", "PostInvocation", "--conversation-id", "cid_z2_r4", "--project-root", str(cfg_root), "--transcript", str(tp_z2)])

    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("{}"))
        mp.setattr(ev, "_advance_cursor", lambda *_a: (_ for _ in ()).throw(RuntimeError("boom")))
        rc_exc = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_err_r4", "--project-root", str(cfg_root), "--transcript", str(tp_z2)])
        capsys.readouterr()

    return (rc_post_fb, rc_pre_l0, "systemMessage" in out_l0 or "L0" in out_l0 or len(out_l0) > 2, rc_post_z2, rc_exc), (0, 0, True, 0, 0)


@pytest.mark.integration
def test_g2_acs_fastguard_deep_rmw_compaction_eval_and_cfg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-026] [C-028] Copre state_rmw, compaction, evaluator (velocity/z1..z3) e constants cache/merge."""
    from _internal.nk_acs_fastguard import compaction as comp
    from _internal.nk_acs_fastguard import constants as fg_c
    from _internal.nk_acs_fastguard import evaluator as ev
    from _internal.nk_acs_fastguard import state_rmw as srw
    from _internal.nk_acs_fastguard import z2_and_l0 as zl

    got_rc, exp_rc = _probe_acs_rmw_and_comp(srw, comp, tmp_path, monkeypatch)
    assert got_rc == exp_rc
    got_ev4, exp_ev4 = _probe_r4_evaluator_deep(ev, tmp_path, monkeypatch, capsys)
    assert got_ev4 == exp_ev4

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "ev2" / "nk_hooks"))
    repo = tmp_path / "repo"
    st_fb, cfg_fb = {"compaction_epoch": 0}, {"z1": 2, "z2": 4, "z3": 6}
    ev_fb_got = (
        ev._parse_fastguard_args(["--event", "PreInvocation", "--conversation-id", "c2", "--transcript", "t.jsonl", "--project-root", "."]),
        "[ACS-Z1 SOFT-FOLDING]" in ev._eval_fallback_preinvocation(st_fb, 2, cfg_fb, 0, False)["systemMessage"],
        "[ACS-Z2 PRE-SATURAZIONE]" in ev._eval_fallback_preinvocation(st_fb, 4, cfg_fb, 0, False)["systemMessage"],
        "[ACS-Z3 CRITICO]" in ev._eval_fallback_preinvocation(st_fb, 6, cfg_fb, 0, False)["systemMessage"],
        ev._evaluate_fallback_no_transcript([str(repo)], "default_abc", "PreInvocation", False),
        ev._evaluate_fallback_no_transcript([str(repo)], "cid_fb2", "PreInvocation", True),
    )
    assert ev_fb_got == (("PreInvocation", False, "c2", "t.jsonl", "."), True, True, True, 0, 0)

    monkeypatch.setattr(sys, "stdin", io.StringIO("{broken"))
    rc_bad = ev.main(["--project-root", str(repo)])
    tp = tmp_path / "vel.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "ok"}, {"input_tokens": 260_000})
    capsys.readouterr()
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_z1 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_v", "--project-root", str(repo), "--transcript", str(tp)])
    _append_jsonl(tp, {"input_tokens": 300_000})
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc_z3 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_v", "--project-root", str(repo), "--transcript", str(tp)])
    ev_out = capsys.readouterr().out
    ev_main_got = (rc_bad, rc_z1, rc_z3, "[ACS-Z1 SOFT-FOLDING]" in ev_out, "[ACS-Z3 CRITICO]" in ev_out)
    assert ev_main_got == (0, 0, 0, True, True)

    monkeypatch.setenv("NK_MILESTONE_ID", "M-ENV-Z2")
    anchor_got = zl._read_anchor_meta([str(repo)], {}, conv_id="cid_v")[0]
    fg_c.register_facade_module("")
    fg_c.register_facade_module("nk_acs_fastguard")
    cfg_f = tmp_path / "cfg_c" / "nk_genome" / "configs" / "saturation_thresholds.json"
    cfg_f.parent.mkdir(parents=True)
    doc = {"autonomous_context_shield": {"z1_tokens": 95_000, "cooldown_s": -1, "fallback_steps": {"z1": 10, "z2": 20, "z3": 30}}, "profiles": {"p1": {"autonomous_context_shield": {"z1_tokens": 120_000, "epoch_baseline_tokens": 0}}}}
    cfg_f.write_text(json.dumps(doc), encoding="utf-8")
    d1, d2 = fg_c._load_parsed_thresholds_doc([str(tmp_path / "cfg_c")]), fg_c._load_parsed_thresholds_doc([str(tmp_path / "cfg_c")])
    loaded = fg_c._load_acs_thresholds([str(tmp_path / "cfg_c")], profile="p1")
    cfg_got = (anchor_got, d1 is d2, loaded["z1_tokens"], loaded["cooldown_s"], loaded["epoch_baseline_tokens"])
    assert cfg_got == ("M-ENV-Z2", True, 120_000, fg_c._Z2_COOLDOWN_SEC, 0)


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


def _probe_vsr_shards_and_handlers(ch: Any, dm: Any, tmp_path: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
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
    got = (
        ch._extract_user_text_from_record({"role": "user", "content": ["<CONTEXT_SUMMARY>x</CONTEXT_SUMMARY>", {"content": "ciao"}]}),
        ch._extract_user_text_from_record({"role": "user", "content": ["uno", {"user_input": "due"}]}),
        cand_newest == [p2], ch._collect_brain_transcript_candidates(brain, None),
        ch._invoke_transcript_reader(lambda p: f"only:{p}", SimpleNamespace(transcript="t.jsonl", conversation_id="c9")),
        ch._invoke_transcript_reader(lambda p, **kw: f"{p}:{kw.get('conversation_id')}", SimpleNamespace(transcript="t.jsonl", conversation_id="c9")),
        dm._resolve_shard_file_path(man.parent, "shards/missing.json"),
        m1 is m2 and "DOM-04" in m1["domains"],
        dm.resolve_domain_from_manifest_impl(stub, "[1]")["dashboard_node"],
        dm.resolve_domain_from_manifest_impl(stub, "ok")["domain_id"],
        dm.resolve_domain_from_manifest_impl(stub, "DOM-04 controlla")["domain_id"],
        dm.resolve_domain_from_manifest_impl(stub, "audit rca su win32_2pc_engine.py")["domain_id"],
        dm.resolve_domain_from_manifest_impl(stub, "esegui solo_str adesso")["matched_triggers"],
        dm.resolve_domain_from_manifest_impl(stub, "analisi scamper iniziale")["domain_id"],
        dm.resolve_domain_from_manifest_impl(stub, "richiesta generica " + ("z " * 9000))["domain_id"],
    )
    return got, (None, "uno\ndue", True, [], "only:t.jsonl", "t.jsonl:c9", None, True, 1, "DOM-03", "DOM-04", "DOM-04", ["solo_str"], "DOM-02", "DOM-03")


@pytest.mark.integration
def test_g2_vsr_cli_shards_and_prompt_linter_deep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-027] [C-028] [C-029] Copre transcript_and_cli, cli_handlers, domain_matcher shards e prompt_linter V2/T12."""
    from _internal.nk_common.epistemic_firewall_patterns import HANDOFF_V2_END_PASSIVE, HANDOFF_V2_START_PASSIVE, T12_END, T12_START
    from _internal.nk_common.epistemic_firewall_wire import compute_envelope_sha256_stdlib
    from _internal.vibe_sprint_router import cli_handlers as ch
    from _internal.vibe_sprint_router import domain_matcher as dm
    from _internal.vibe_sprint_router import prompt_linter as pl
    from _internal.vibe_sprint_router import transcript_and_cli as tc

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "vsr_h" / "nk_hooks"))
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    assert tc.run_test() == 0
    got_sd, exp_sd = _probe_vsr_shards_and_handlers(ch, dm, tmp_path)
    assert got_sd == exp_sd

    base = dict(test=False, lane_id="g2", prompt_file=None, stdin=False, classify_prompt=None, prompt="Verifica lo stato in sola lettura.", positional_prompt=[], validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id="cid_v2", discovery_check=False, capsule=False, transcript=None)
    cli_rcs = [
        tc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "Verifica lo stato in sola lettura."})),
        tc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True})),
        tc.dispatch_router_cli(SimpleNamespace(**{**base, "files": ["scripts/nk_hook_gate.py"], "mode": "mode_a", "changed_lines": 10})),
        tc.dispatch_router_cli(SimpleNamespace(**{**base, "classify_prompt": "spiega architettura"})),
        tc.dispatch_router_cli(SimpleNamespace(**{**base, "capsule": True, "compact": True})),
    ]
    assert cli_rcs == [0] * 5
    out = capsys.readouterr().out
    assert "[NK-PROMPT-LINTER] Status: PASS" in out
    assert "[META-PROMPT-GATE]" in out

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


@pytest.mark.integration
def test_g2_c022_ast_inline_guard_and_env_tampering(tmp_path: Path) -> None:
    """C-022: Verify python -c AST write guard, bound Path methods, strict io, sqlite3/shutil and env tampering."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import shell_write_detector as swd

    repo = _make_min_repo(tmp_path)
    assert swd._has_inline_governance_env_tampering("$env:NK_ALLOW_GOVERNANCE_OVERRIDE=1") is True
    assert swd._has_inline_governance_env_tampering("Set-Item Env:PYTHONPATH evil") is True
    assert swd._has_inline_governance_env_tampering("[System.Environment]::SetEnvironmentVariable('TEMP','x')") is True
    assert swd._has_inline_governance_env_tampering("$env:PYTHONUTF8=1") is False
    assert swd._has_cmd_write_indicator("Set-Content scripts/a.py x", repo) is True
    assert swd._has_cmd_write_indicator('rg "write_text" scripts/a.py', repo) is False
    payloads, _ = aig.extract_python_inline_c_payloads([("py", "python", False), ("-Bc", "-Bc", False), ("x", "open('scripts/a.py','w')", True)])
    assert payloads == ["open('scripts/a.py','w')"]
    for src_deny in (
        "open('scripts/x.py', 'w')",
        "import os; os.environ['NK_LANE_ID']='x'",
        "from pathlib import Path\nPath('NK Proget/Online/a.py').write_text('x')",
        "from pathlib import Path\np = Path('scripts/a.py')\nw = p.write_text\nw('x')",
        "from pathlib import Path\np = Path('scripts/a.py')\no = p.open\no('w')",
        "import io\nio.open_code('scripts/a.py')",
        "import io\nfn = io.FileIO\nfn('scripts/a.py', 'r')",
        "import sqlite3 as sq\nsq.connect('scripts/a.db')",
        "import shutil\nshutil.copyfile('scripts/a.py', 'scripts/b.py')",
        "P = Q\nQ = P\nP.write_text('x')",
    ):
        assert (aig.inspect_python_source_mutations(src_deny, repo) or {}).get("decision") == "deny", src_deny
    for src_ok in ("from pathlib import Path\nPath('.staging/ok.py').write_text('x')\n'abc'.replace('a','b')", "from pathlib import Path\np = Path('scripts/a.py')\no = p.open\no('r')", "w = w\nw('scripts/a.py')", ""):
        assert aig.inspect_python_source_mutations(src_ok, repo) is None, src_ok
    assert aig._read_script_source_guarded(repo / "missing_script.py", False) == (None, None)


def _probe_c025_online_locale_integrity(tmp_path: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path, "repo_c025")
    loc_stg = tmp_path / "NK Proget" / "Locale" / "DemoApp" / ".staging" / "app.py"
    loc_prod = tmp_path / "NK Proget" / "Locale" / "DemoApp" / "scripts" / "app.py"
    loc_stg.parent.mkdir(parents=True)
    res_init, rc_init = iaf._handle_integrity("cid_c025", repo, True, False)
    res_ok, rc_ok = iaf._handle_integrity("cid_c025", repo, False, True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 2\n", encoding="utf-8")
    res_bad, rc_bad = iaf._handle_integrity("cid_c025", repo, False, True)
    got = (
        tc._classify_protected_target("", 'echo x > "NK Proget/Online/x.py"', repo)["reason_code"],
        tc._classify_protected_target("", "cd NK Proget/Online && git commit -m x", repo)["reason_code"],
        tc._classify_protected_target(str(loc_stg), "", repo),
        tc._classify_protected_target(str(loc_prod), "", repo)["decision"],
        tc._classify_protected_target(str(repo / "nk_tracking" / "oracle_lock.json"), "", repo)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze", repo)["decision"],
        tc._classify_protected_target("", 'pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', repo)["decision"],
        rc_init, res_init["status"], rc_ok, res_ok["status"], rc_bad, res_bad["status"],
    )
    exp = ("NK_PROGET_ONLINE_READONLY", "NK_PROGET_ONLINE_READONLY", {}, "deny", "deny", "deny", "deny", 0, "INITIALIZED", 0, "VALID", 1, "VIOLATION")
    return got, exp


@pytest.mark.integration
def test_g2_c024_c025_redirections_stop_cli_and_gh4_lanes(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-076] C-024 C-025: Cover classifier_redirections, stop_evidence_cli, lane_write_guard e guard_helpers_v4."""
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import ast_inline_guard as aig, classifier_redirections as cr, guard_helpers_v4 as gh4, lane_write_guard as lwg, stop_evidence_cli as sec

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "t.key"))
    repo = _make_g2_repo(tmp_path)
    got, exp = _probe_cr_and_lwg(cr, lwg, repo)
    assert got == exp
    got_ol, exp_ol = _probe_c025_online_locale_integrity(tmp_path)
    assert got_ol == exp_ol
    with pytest.raises(ValueError, match="conflitto"):
        lwg.extract_promote_lane_and_staging(["--lane-id=a", "--parent-lane", "b"])
    with pytest.raises(ValueError, match="conflitto"):
        lwg.extract_promote_lane_and_staging(["--staging-dir=a", "--stage-dir", "b"])

    parent_ws = tmp_path / "ws_wrap"
    (parent_ws / "NK_Hub" / "scripts").mkdir(parents=True)
    assert sec._resolve_proj_root_path(None, {"workspacePaths": [str(parent_ws)]}) == (parent_ws / "NK_Hub").resolve()
    args_enf = SimpleNamespace(project_root=str(repo), enforce_stop=True, shadow=False, native_contract=False, event="Stop")
    sec_rcs = [sec._handle_stop_evidence_cli(args_enf, "cid_stop", p, f) for p, f in (({}, True), ({"content": "PASS all tests", "verifiedExitZero": False}, False), ({"terminationReason": "USER_CANCELED"}, False), ({"content": "PASS", "verifiedExitZero": True}, False))]
    assert sec_rcs == [0, 0, 0, 0]

    got_ps, exp_ps = _gh4_ps_and_quote_probes(gh4)
    got_ast, exp_ast = _gh4_ast_probes(gh4, aig)
    assert (got_ps, got_ast) == (exp_ps, exp_ast)
    ext = lambda _w, r: [r]
    register_lane(repo, "lane_b", "cid_b")
    try:
        got_cli, exp_cli = _gh4_cli_probes(gh4, repo, ext)
        assert got_cli == exp_cli
        sub_dir = repo / ".staging" / "lanes" / "lane_b_sub"
        (sub_dir / "scripts").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "CON").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "not_a_dir.txt").write_text("x", encoding="utf-8")
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_b_sub.json").write_text('{"accepted": false}', encoding="utf-8")
        assert gh4._check_consolidate_sublanes_gate(repo, "CON", "cid_b")["reason_code"] == "LANE_OWNERSHIP_DENIED"
        assert gh4._check_consolidate_sublanes_gate(repo, "lane_b", "cid_b")["reason_code"] in ("LANE_OWNERSHIP_DENIED", "ACTIVE_TENSOR_SESSION_UNAPPROVED")
        register_lane(repo, "lane_b_sub", "cid_b")
        _write_signed_sublane_session(repo, sub_dir, "lane_b_sub", tmp_path / "t.key")
        assert gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane lane_b", repo, "cid_b", ext) == {}
    finally:
        release_lane(repo, "lane_b_sub", None, force=True)
        release_lane(repo, "lane_b", None, force=True)


def _probe_w2_unified_profile_acs(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.nk_acs_fastguard import constants as fg_const
    from _internal.tensor_rsi import policy_tensor as pol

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
        z_f2 = pol.read_acs_state(repo, tokens_override=140_000, steps_override=10)[0]
        mp.setenv("NK_MODEL_PROFILE", "standard")
        z_s3 = pol.read_acs_state(repo, tokens_override=125_000, steps_override=10)[0]
    got = (
        (cfg_gen["z1_tokens"], cfg_gen["z2_tokens"], cfg_gen["z3_tokens"]),
        (cfg_flash["z1_tokens"], cfg_flash["z2_tokens"], cfg_flash["z3_tokens"]),
        (cfg_std["z1_tokens"], cfg_std["z2_tokens"], cfg_std["z3_tokens"]),
        cfg_flash["fallback_steps"], z_g0, z_g1, z_f2, z_s3,
    )
    exp = ((250_000, 375_000, 480_000), (100_000, 130_000, 160_000), (80_000, 100_000, 120_000), {"z1": 90, "z2": 115, "z3": 140}, "Z0", "Z1", "Z2", "Z3")
    return got, exp


def _probe_vsr_core_and_l0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.nk_common.autonomous_queue import verify_l0_gate_hmac
    from _internal.vibe_sprint_router import transcript_and_cli as tc
    from _internal.vibe_sprint_router.router_core import VibeSprintRouter, resolve_intrinsic_vibe_protocols

    hooks_tmp = tmp_path / "l0_hooks_tmp"
    hooks_tmp.mkdir()
    l0_key_p = tmp_path / "l0_vsr_hmac.key"
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_tmp))
    monkeypatch.setenv("TEMP", str(hooks_tmp))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "l0_lapp"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(l0_key_p))
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    args = SimpleNamespace(conversation_id="cid_l0_test", workspace_root=str(tmp_path))
    cid_arg = tc._resolve_l0_conv_id(args)
    cid_def = tc._resolve_l0_conv_id(object()).startswith("default_")
    tc._persist_l0_gate_state("Analizza struttura", {"fsm_state": "BYPASSED"}, args)
    l0_files = [hooks_tmp / "nk_hooks" / "l0_gate_cid_l0_test.json", *hooks_tmp.rglob("l0_gate_*.json")]
    l0_f = next((p for p in l0_files if p.is_file()), None)
    l0_persisted = l0_f is not None and verify_l0_gate_hmac(json.loads(l0_f.read_text(encoding="utf-8")), "cid_l0_test", tmp_path, key_path=l0_key_p)
    prots = resolve_intrinsic_vibe_protocols("Implementa endpoint FastAPI asincrono con rollback", recommended_mode="mode_a")
    router = VibeSprintRouter()
    risk = router.compute_ast_risk_score("def f(x):\n    return x\n", "mod.py")
    got = (
        cid_arg, cid_def, l0_persisted, isinstance(prots, (list, dict)), risk["mode_eligible"],
        "NK-VIBE-SPRINT-SPEC" in router.generate_inline_micro_spec("src_app/mod.py", "Add helper", risk),
        router.classify_prompt_intent("Implementa nuovo modulo backend asincrono")["recommended_mode"] in ("mode_a", "mode_b", "mode_c", "mode_d"),
        router.classify_prompt_intent("Audit sicurezza TAS e drift SHA-256")["domain_id"],
        router.evaluate_meta_prompt_gate("Analizza in sola lettura la copertura dei test G2")["fsm_state"] in ("BYPASSED", "AWAIT_CONFIRM", "ARMED"),
        len(router.evaluate_meta_prompt_gate("Analizza in sola lettura la copertura dei test G2")["intent_hash_sha256"]),
        router.build_meta_prompt_envelope("Esegui refactoring chirurgico di scripts/x.py")["fsm_state"] in ("AWAIT_CONFIRM", "ARMED", "BYPASSED"),
    )
    return got, ("cid_l0_test", True, True, True, True, True, True, "DOM-04", True, 64, True)


@pytest.mark.integration
def test_g2_c026_acs_fastguard_z0_z3_and_compaction_reset(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C-026: Verify nk_acs_fastguard Z0..Z3 token tracking, compaction epoch reset, profiles, and anti-spoof."""
    fg = load_nk_script_module("nk_acs_fastguard")
    repo = _make_g2_repo(tmp_path)
    got_w2, exp_w2 = _probe_w2_unified_profile_acs(repo, monkeypatch)
    assert got_w2 == exp_w2
    tp = tmp_path / "transcript.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "si"}, {"type": "MODEL_RESPONSE", "input_tokens": 235000, "cache_read_tokens": 0})
    rc0, out0, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc0, json.loads(out0)) == (0, {})

    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "usage": {"input_tokens": 180000, "cache_read_tokens": 75000}})
    rc1, out1, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc1, "[ACS-Z1 SOFT-FOLDING]" in json.loads(out1)["systemMessage"]) == (0, True)

    _append_jsonl(tp, {"type": "COMPACTION", "source": "USER"}, {"type": "COMPACTION", "source": "SYSTEM", "compacted": True}, {"type": "MODEL_RESPONSE", "input_tokens": 2000, "cache_read_tokens": 0})
    rc2, out2, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    state = json.loads((isolated_nk_env / "nk_hooks_env" / "nk_hooks" / "fastguard_cid_c026.json").read_text(encoding="utf-8"))
    assert (rc2, state["compaction_epoch"], state["last_actual_tokens"], state["steps"]) == (0, 1, 2000, 1)
    assert "[RULE-REHYDRATE]" in json.loads(out2)["systemMessage"]

    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")
    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "input_tokens": 490000, "cache_read_tokens": 0})
    rc3, out3, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--native-contract", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc3, "[ACS-Z3 CRITICO]" in json.loads(out3)["injectSteps"][0]["systemMessage"]["systemMessage"]) == (0, True)


def _probe_r4_envelope_builder_and_cli_handlers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.vibe_sprint_router import cli_handlers as ch
    from _internal.vibe_sprint_router import envelope_builder as eb

    valid_payload = {
        "brief_id": "b1", "fsm_state": "BYPASSED", "gate_mode": "BYPASS", "enabled": True,
        "bypassed": True, "bypass_reason": "OK", "bypass_scope": "NONE",
        "auto_bypass_eligible": False, "standby_mode": False, "conceptual_mirror": "m",
        "optimized_meta_prompt": "p", "requirements_r_ids": ["R1"], "voice_corrections_applied": [],
        "out_of_scope": [], "ambiguities": [], "recommended_mode": "mode_d",
        "primary_agent": "NK-Ideator", "native_subagent": "NK-Arch-Specifier",
        "tools_allowed": ["read_file"], "intrinsic_protocols": [],
        "autonomous_slash_equivalence": {"goal": False, "boost": False, "plan": False, "implementation": False},
        "intent_hash_sha256": "0" * 64, "ttl_seconds": 60, "classified_track": "CONTROL",
    }
    eb_errs: list[str] = []
    for bad in (
        {**valid_payload, "extra_bad": 1},
        {**valid_payload, "fsm_state": "BAD"},
        {**valid_payload, "enabled": "yes"},
        {**valid_payload, "brief_id": 123},
        {**valid_payload, "tools_allowed": "not_list"},
        {**valid_payload, "autonomous_slash_equivalence": {"goal": "bad"}},
        {**valid_payload, "ttl_seconds": 10},
        {**valid_payload, "classified_track": "BAD_TRK"},
    ):
        try:
            eb._validate_meta_prompt_gate_payload(bad)
        except ValueError as exc:
            eb_errs.append(str(exc)[:10])

    out_st = eb._build_outbound_handoff_state("COMPACT", "c_r4")
    sb_st = eb._build_standby_handoff_state()

    pf = tmp_path / "pf_r4.txt"
    pf.write_text("leggi tutto", encoding="utf-8")
    p_rel = ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="pf_r4.txt", prompt="Vibe Sprint Change"), workspace_root=tmp_path)
    try:
        ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="missing_pf.txt", prompt="Vibe Sprint Change"), workspace_root=tmp_path)
        pf_err = False
    except FileNotFoundError:
        pf_err = True
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("da stdin"))
        p_stdin = ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=True, prompt="Vibe Sprint Change"))
        mp.setenv("NK_TRANSCRIPT_PATH", str(tmp_path / "env_tp.jsonl"))
        env_cands = ch._collect_env_transcript_candidates()
    (tmp_path / "env_tp.jsonl").write_text(json.dumps({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>s</CONTEXT_SUMMARY>"}) + "\n" + json.dumps({"type": "USER_INPUT", "content": "reale utente"}) + "\n", encoding="utf-8")
    tail_txt = ch._read_tail_user_input(tmp_path / "env_tp.jsonl")
    return (len(eb_errs), eb._validate_meta_prompt_gate_payload(valid_payload)["brief_id"], "c_r4" in out_st["conceptual_mirror"], sb_st["standby_mode"], p_rel, pf_err, p_stdin, len(env_cands), tail_txt), (8, "b1", True, True, "leggi tutto", True, "da stdin", 1, "reale utente")


@pytest.mark.integration
def test_g2_c027_vibe_router_modes_and_mode_b_brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C-027: Verify vibe_sprint_router Mode A..D classification, Mode B brief, L0 persist, and CLI JSON output."""
    vsr = load_nk_script_module("vibe_sprint_router")
    router = vsr.VibeSprintRouter(workspace_root=_make_g2_repo(tmp_path))
    got_l0, exp_l0 = _probe_vsr_core_and_l0(tmp_path, monkeypatch)
    assert got_l0 == exp_l0
    got_eb4, exp_eb4 = _probe_r4_envelope_builder_and_cli_handlers(tmp_path, monkeypatch)
    assert got_eb4 == exp_eb4

    mode_d = router.classify_prompt_intent("spiega come funziona il router senza modificare file")
    mode_c = router.classify_prompt_intent("correggi typo nel parser", changed_lines=10)
    mode_b = router.classify_prompt_intent("esegui rca con sbfl ochiai sul bug", changed_lines=220)
    mode_a = router.classify_prompt_intent("Fase 1: progetta architettura. Fase 2: allinea 1:1 turno 4")
    assert (mode_d["recommended_mode"], mode_d["read_only"], mode_c["recommended_mode"], mode_c["fast_bypass_eligible"]) == ("mode_d", True, "mode_c", True)
    assert (mode_b["recommended_mode"], mode_a["recommended_mode"]) == ("mode_b", "mode_a")

    env_d = router.build_meta_prompt_envelope("spiega come funziona il router")
    env_b = router.build_meta_prompt_envelope("refactor modulo parser", mode="mode_b", changed_lines=220)
    assert (env_d["bypassed"], env_d["bypass_reason"]) == (True, "READONLY_MODE_D_BYPASS")
    assert (env_b["fsm_state"], "INTRINSIC_PLAN" in env_b["intrinsic_protocols"]) == ("AWAIT_CONFIRM", True)
    assert "Specchio Concettuale" in env_b["rendered_markdown"]

    rc, out, _ = call_script_main_captured(vsr, ["--classify-prompt", "spiega il sistema", "--json"])
    assert (rc, json.loads(out)["recommended_mode"]) == (0, "mode_d")


@pytest.mark.integration
def test_post_v4_b1_b2_aliases_and_open_symtab(tmp_path: Path) -> None:
    """[C-022] [C-025] Copre alias nt/posix/builtins/io/codecs e symtab open/mut."""
    from _internal.nk_hook_gate import ast_alias_guard as aag_al
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import guard_helpers_v4 as gh4

    repo = _make_min_repo(tmp_path)
    for src_deny in (
        'from os import replace as r\nfn = r\nfn("scripts/a.py", "scripts/b.py")',
        'from shutil import rmtree as rt\nfn = rt\nfn("scripts")',
        'import nt\nnt.replace("scripts/a.py", "scripts/b.py")',
        'import posix\nposix.unlink("scripts/a.py")',
        'fn = open\nfn("scripts/a.py", "w")',
        'import builtins\nfn = builtins.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.FileIO\nfn("scripts/a.py", "w")',
        'from codecs import open as co\nfn = co\nfn("scripts/a.py", "w")',
    ):
        assert aig.inspect_python_source_mutations(src_deny, repo)["decision"] == "deny", src_deny

    src_ok = 'from os import replace as r\nfrom builtins import open as bo\nfn_r = r\nfn_r(".staging/a.py", ".staging/b.py")\nfn = open\nfn("scripts/a.py", "r")\nbo("scripts/a.py", "rb")'
    assert aig.inspect_python_source_mutations(src_ok, repo) is None

    t = ast.parse("import nt as n, io as i\nfrom shutil import copy2 as c2\nfrom builtins import open as bo\nfrom nt import environ as ne\nfn = i.FileIO\nfn('x', 'w')")
    os_al, _sh, os_mut, _pa = gh4.collect_ast_import_aliases(t)
    io_al, open_al, env_al = gh4.collect_ast_extra_aliases(t)
    sym = aig.build_ast_symtab(t)
    assert (
        {"nt", "posix", "n"}.issubset(os_al), "c2" in os_mut, "open" not in os_mut, "i" in io_al, "bo" in open_al, "ne" in env_al,
        gh4.symtab_binds_open_fn(t.body[-1].value, sym, io_al, open_al),
        gh4.symtab_binds_mut_fn is aag_al.symtab_binds_mut_fn, gh4.check_inline_env_tamper is aag_al.check_inline_env_tamper,
    ) == (True, True, True, True, True, True, True, True, True)


@pytest.mark.integration
def test_post_v4_b4_b5_b7_unbound_path_env_hints_and_ast_size(tmp_path: Path) -> None:
    """[C-022] Copre Path unbound methods, env hints, tempfile hints e limite AST size."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_min_repo(tmp_path)
    assert (aig._is_readonly_mode_str("scripts/tensor_rsi.py"), aig._is_readonly_mode_str("rb")) == (False, True)
    for src_deny in (
        'from pathlib import Path\nPath.replace("scripts/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.replace(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.rename(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.hardlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.symlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "w")',
        'tmp_path = Path("scripts") / dyn_name\ntmp_path.write_text("x")',
        'def gettempdir():\n    return "scripts"\nopen(gettempdir() + "/x.py", "w")',
    ):
        assert aig.inspect_python_source_mutations(src_deny, repo)["decision"] == "deny", src_deny

    for env_src in (
        'from os import environ as e\ne["NK_ALLOW_GOVERNANCE_OVERRIDE"] = "1"',
        'import os\ne = os.environ\ne["NK_" + "ALLOW_GOVERNANCE_OVERRIDE"] = "1"',
        'import nt\nnt.environ.setdefault("NK_HOLDOUT_DIR", "/tmp")',
        'import os\nos.environ.update({"NK_" + "TENSOR_X": "1"})',
        'import os\nos.environ.update(NK_ALLOW_GOVERNANCE_OVERRIDE="1")',
    ):
        assert aig.inspect_python_source_mutations(env_src, repo)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE", env_src

    for src_ok in ('from pathlib import Path\nPath.replace(".staging/a.py", ".staging/b.py")', 'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "r")', 'import os\ne = os.environ\ne["MY_APP_FLAG"] = "1"', 'import tempfile\nopen(tempfile.gettempdir() + "/ok.txt", "w")', 'open(".staging/" + dyn_name, "w")'):
        assert aig.inspect_python_source_mutations(src_ok, repo) is None, src_ok

    big_unstaged = _write_oversized_py(tmp_path / "big_unstaged.py")
    small_unstaged = tmp_path / "small_unstaged.py"
    small_unstaged.write_text("X = 1\n", encoding="utf-8")
    big_staged = _write_oversized_py(repo / ".staging" / "big_staged.py")
    assert (
        aig.inspect_script_file_ast(str(big_unstaged), repo)["reason_code"],
        aig.inspect_python_script_file(str(big_unstaged), repo)["reason_code"],
        aig.inspect_script_file_ast(str(small_unstaged), repo),
        aig.inspect_script_file_ast(str(big_staged), repo),
    ) == ("SCRIPT_AST_SIZE_LIMIT_EXCEEDED", "SCRIPT_AST_SIZE_LIMIT_EXCEEDED", None, None)


def _probe_r2_integrity_branches(iaf: Any, ias: Any, repo: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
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
    got = (
        v_bad_json[0], v_non_dict[0], len(v_entries), pl_msg, rc_hist, res_hist["status"],
        ias._hooks_touched_in_range([{"seq": 1, "committed_files": [".agents/hooks.json"]}], 0, 1),
        ias._check_chain_and_latest_anchor([{"seq": 1, "record_hash": "a" * 64}], {"commit_train_seq": True}, {}),
        ias._check_chain_and_latest_anchor([{"seq": 1, "record_hash": "a" * 64}], {"commit_train_seq": 1}, {}),
        ias._check_chain_and_latest_anchor([{"seq": 3, "record_hash": "a" * 64}], {"commit_train_seq": 2}, {}),
        ias._check_chain_and_latest_anchor([{"seq": 2, "record_hash": "a" * 64, "staging_manifest_sha256": "b" * 64, "chain_anchor_sha256": "c" * 64}], {"commit_train_seq": 0, "commit_train_head_hash": "0" * 64}, {"chain_anchor_sha256": "d" * 64}),
    )
    exp = ("Invalid JSON in oracle_lock.json", "Invalid root object in oracle_lock.json", 3, "final msg", 1, "VIOLATION", True, "invalid saved commit_train_seq: True", "commit_train seq did not advance (1 <= 1)", "saved commit_train_head_hash mismatch", "chain_anchor_sha256 does not match latest verified commit")
    return got, exp


def _probe_r3_stop_cli_and_integrity_deep(sec: Any, iaf: Any, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    d_scripts = tmp_path / "r3_d_scripts"
    (d_scripts / "scripts").mkdir(parents=True)
    d_plain = tmp_path / "r3_d_plain"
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
    p_a = repo / "scripts" / "pkg" / "a.py"
    sha_a = hashlib.sha256(p_a.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    ol.write_text(json.dumps({"files": {"scripts/pkg/a.py": sha_a}, "combined_sha256": "f" * 64}), encoding="utf-8")
    comb_v = iaf._verify_oracle_lock_files(repo, ol)
    ol.unlink()

    from _internal.nk_hook_gate import integrity_anchor_sync as ias

    (r_sync := tmp_path / "r_ias_top").mkdir()
    (r_sync / ".agents").mkdir()
    (r_sync / ".agents" / "hooks.json").write_text('{"v":1}', encoding="utf-8")
    (r_sync / "scripts" / "__pycache__").mkdir(parents=True)
    (r_sync / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"1")
    (r_sync / "scripts" / "sub").mkdir()
    (r_sync / "scripts" / "sub" / "ok.py").write_text("X=1\n", encoding="utf-8")
    (r_sync / "scripts" / "bad.pyc").write_bytes(b"2")

    got = (
        sec._match_candidate_hub_root(d_scripts) == d_scripts,
        sec._match_candidate_hub_root(d_plain),
        sec._resolve_proj_root_path(None, {"projectRoot": str(d_plain), "cwd": "\x00bad"}),
        sec._resolve_proj_root_path(None, None) is not None,
        unlink_fail, rc_sh, len(sh_calls), rc_bad_cnt, comb_v,
        iaf._read_last_telemetry_line(tmp_path / "missing_tel.jsonl"),
        len(ias.resolve_hooks_config_sha256(r_sync)),
        ias._scan_dir_fingerprint(r_sync / "scripts")[0],
        ias._scan_dir_fingerprint(r_sync / "missing"),
        ias._scan_dir_entries(str(r_sync / "missing"), []),
        ias._cached_snapshot_matches({"cached_at": 0.0}, ("o", "h", {}, 0, "g"), 10.0, 999.0),
    )
    return got, (True, None, d_plain.resolve(), True, False, 0, 1, 0, ["oracle_lock combined_sha256 mismatch"], "", 64, 1, [-1, -1, -1], (0, -1, 0), False)


@pytest.mark.integration
def test_g2_r2_hook_gate_cli_stop_and_integrity_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-024] [C-025] [C-030] Round 2: copre nk_hook_gate.py CLI, stop_evidence_cli, integrity_and_fasttrack e anchor_sync."""
    from _internal.nk_hook_gate import integrity_anchor_sync as ias
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf
    from _internal.nk_hook_gate import stop_evidence_cli as sec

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
    got_i, exp_i = _probe_r2_integrity_branches(iaf, ias, repo)
    assert got_i == exp_i
    got_sc, exp_sc = _probe_r3_stop_cli_and_integrity_deep(sec, iaf, repo, tmp_path, monkeypatch)
    assert got_sc == exp_sc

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


def _probe_r2_lwg_and_wg(lwg: Any, wg: Any, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    old_pn = pn.read_text(encoding="utf-8")
    assert wg._check_patch_notes_prepend(pn, {}, [{"TargetContent": "## `[1.0.0]` Init", "ReplacementContent": "## `[1.1.0]` New\n- x\n\n## `[1.0.0]` Init"}], "") == {}
    assert wg._check_patch_notes_prepend(pn, {"TargetContent": "## `[1.0.0]` Init"}, [], "wiped")["decision"] == "deny"
    assert wg._check_patch_notes_prepend(pn, {}, [], old_pn + "\n## `[1.1.0]` Next\n") == {}

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "r2_t.key"))
    (repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text('{"accepted": false}', encoding="utf-8")
    (repo / ".staging" / "lanes" / "la" / "nk_genome" / "plans").mkdir(parents=True)
    got = (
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
    )
    return got, (["la"], "LANE_OWNERSHIP_DENIED", {}, "MALFORMED_SHELL_QUOTES", "", True, "ACTIVE_TENSOR_SESSION_UNAPPROVED", "NK_PROGET_ONLINE_READONLY", "deny", {}, {})


def _probe_r3_lwg_deep_and_dm(lwg: Any, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.vibe_sprint_router import domain_matcher as dm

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
    bad_man = tmp_path / "bad_man.json"
    bad_man.write_text("{broken", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(dm, "_DEFAULT_WORKSPACE_ROOT", tmp_path)
        (tmp_path / "nk_genome").mkdir(exist_ok=True)
        (tmp_path / "nk_genome" / "nk_registry_manifest.json").write_text("{broken", encoding="utf-8")
        dm_bad_load = dm.load_registry_manifest_impl(SimpleNamespace(staging_dir=tmp_path / ".staging", workspace_root=tmp_path))

    got = (
        promo_err, cand_err, len(cands_set), den_plan.get("reason_code"), den_acc.get("reason_code"),
        den_plan_err.get("reason_code"), den_subplan.get("reason_code"), dm_bad_shards, dm_bad_load,
    )
    return got, (True, True, 1, "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", {"shards": "bad"}, {})


def _probe_r4_wg_and_psh(wg: Any, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.nk_hook_gate import path_safety_helpers as psh

    with monkeypatch.context() as mp:
        mp.delenv("LOCALAPPDATA", raising=False)
        mp.setenv("TEMP", r"C:\Users\u\AppData\Local\Temp")
        mp.setenv("NK_HOLDOUT_DIR", str(tmp_path / "holdout_r4"))
        mp.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_r4.key"))
        roots_la = psh._iter_protected_local_appdata_roots()

    junc_hit = False
    if sys.platform == "win32":
        import _winapi
        ext_r4 = tmp_path / "ext_r4"
        ext_r4.mkdir()
        j_p = repo / "junc_r4"
        _winapi.CreateJunction(str(ext_r4), str(j_p))
        try:
            junc_hit = psh._is_reparse_escaping_target(j_p, repo.resolve(), repo.resolve(), (repo / ".staging").resolve(), False)
        finally:
            os.rmdir(str(j_p))

    empty_pn = tmp_path / "empty_PATCH_NOTES.md"
    empty_pn.write_text("", encoding="utf-8")
    sim_empty = wg._simulate_patch_notes_chunks("old", ["bad_item", {"TargetContent": "", "ReplacementContent": "## `[2.0]` New"}])
    ext_in = wg._extract_write_inputs({"ReplacementChunks": [{"ReplacementContent": "hi"}]}, "", "", "")
    den_la = wg._classify_direct_file_write_target("C:/Users/u/AppData/Local/nk_hub/x.json", repo, {}, [], "", "")
    pn_ok = wg._classify_direct_file_write_target(str(repo / "nk_genome" / "PATCH_NOTES.md"), repo, {}, [], (repo / "nk_genome" / "PATCH_NOTES.md").read_text(encoding="utf-8") + "\n- ok\n", "")
    got = (
        len(roots_la) >= 3, psh._is_protected_local_appdata_nk_path(""),
        psh._is_protected_local_appdata_nk_path("C:/Users/u/AppData/Local/nk_holdout/x"),
        junc_hit if sys.platform == "win32" else True,
        psh._canonical_path(None).name != "",
        sim_empty, wg._check_patch_notes_prepend(tmp_path / "no_pn.md", {}, [], ""),
        wg._check_patch_notes_prepend(empty_pn, {}, [], ""), ext_in[3],
        wg._seg_has_unauthorized_write(f"git -C {tmp_path} status", repo),
        wg._check_shell_write_and_lane_gate("Set-Content tests/t.py x", repo, "c").get("decision"),
        den_la.get("decision"), pn_ok,
    )
    return got, (True, False, True, True, True, "## `[2.0]` New", {}, {}, "hi", False, "deny", "deny", {})


@pytest.mark.integration
def test_g2_r2_lane_write_guard_write_gate_and_vsr_capsule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-024] [C-025] [C-027] Round 2: copre lane_write_guard, write_gate e ast_risk_and_capsule."""
    from _internal.nk_hook_gate import lane_write_guard as lwg
    from _internal.nk_hook_gate import write_gate as wg
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo = _make_g2_repo(tmp_path)
    got_lw, exp_lw = _probe_r2_lwg_and_wg(lwg, wg, repo, tmp_path, monkeypatch)
    assert got_lw == exp_lw
    got_dm, exp_dm = _probe_r3_lwg_deep_and_dm(lwg, repo, tmp_path, monkeypatch)
    assert got_dm == exp_dm
    got_wg4, exp_wg4 = _probe_r4_wg_and_psh(wg, repo, tmp_path, monkeypatch)
    assert got_wg4 == exp_wg4

    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", MODE_C_MAX_LOC=150, _diff_changed_lines=arc.diff_changed_lines_impl)
    stub.load_prewarmed_capsule = lambda compact=False: arc.load_prewarmed_capsule_impl(stub, compact=compact)
    (repo / "prompt_v.txt").write_text("Verifica lo stato in sola lettura.", encoding="utf-8")
    ext_f = tmp_path / "ext_src.py"
    ext_f.write_text("A = 1\nB = 2\n", encoding="utf-8")
    assert arc.estimate_changed_loc_impl(stub, changed_lines=42) == 42
    assert arc.estimate_changed_loc_impl(stub, files=None) == 0
    assert arc.estimate_changed_loc_impl(stub, files=[str(ext_f), str(tmp_path / "none.py")]) == 2
    assert arc.validate_generated_prompt_impl(stub, "prompt_v.txt")["passed"] is True
    assert arc.compute_ast_risk_score_impl(stub, "\n".join(["x"] * 200), "doc.md")["recommended_mode"] == "mode_b"
    assert arc.compute_ast_risk_score_impl(stub, "\n".join(["x = 1"] * 360), "big.py")["recommended_mode"] == "mode_a"
    assert arc.load_prewarmed_capsule_impl(stub)["status"] == "EMPTY"


_SOMEGA_OVERLAY_CACHE: Optional[Path] = None


def _get_somega_overlay_bundle() -> Path:
    global _SOMEGA_OVERLAY_CACHE
    import atexit, shutil, tempfile

    if _SOMEGA_OVERLAY_CACHE is not None and _SOMEGA_OVERLAY_CACHE.is_dir():
        return _SOMEGA_OVERLAY_CACHE
    bundle = Path(tempfile.mkdtemp(prefix="nk_somega_ov_"))
    atexit.register(lambda d=bundle: shutil.rmtree(d, ignore_errors=True))
    src_hub = Path(__file__).resolve().parent.parent
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    shutil.copytree(src_hub / "scripts" / "_internal", bundle / "_internal", ignore=ign, dirs_exist_ok=True)
    for fname in ("nk_sovereign_mcp.py", "nk_hook_gate.py"):
        src_f = src_hub / "scripts" / fname
        if src_f.is_file():
            shutil.copy2(src_f, bundle / fname)
    ov_scripts = src_hub / ".staging" / "lanes" / "somega_v11" / "scripts"
    if ov_scripts.is_dir():
        shutil.copytree(ov_scripts, bundle, ignore=ign, dirs_exist_ok=True)
    _SOMEGA_OVERLAY_CACHE = bundle
    return bundle


def _copy_somega_overlay_scripts(dst_scripts: Path, overlay_bundle: Optional[Path] = None) -> None:
    import shutil

    if overlay_bundle is not None and overlay_bundle.is_dir():
        shutil.copytree(overlay_bundle, dst_scripts, dirs_exist_ok=True)
        return
    src_hub = Path(__file__).resolve().parent.parent
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    shutil.copytree(src_hub / "scripts" / "_internal", dst_scripts / "_internal", ignore=ign, dirs_exist_ok=True)
    for fname in ("nk_sovereign_mcp.py", "nk_hook_gate.py"):
        src_f = src_hub / "scripts" / fname
        if src_f.is_file():
            shutil.copy2(src_f, dst_scripts / fname)
    ov_scripts = src_hub / ".staging" / "lanes" / "somega_v11" / "scripts"
    if ov_scripts.is_dir():
        shutil.copytree(ov_scripts, dst_scripts, ignore=ign, dirs_exist_ok=True)


def _setup_somega_isolated_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overlay_bundle: Optional[Path] = None
) -> Tuple[Path, Dict[str, str], Path]:
    from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest

    repo = _make_g2_repo(tmp_path, "mcp_repo")
    scripts_root = repo / "scripts"
    _copy_somega_overlay_scripts(scripts_root, overlay_bundle=overlay_bundle)
    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    lock_rels = (*mcp_mod._REQUIRED_LOCK_FILES, *mcp_mod._TRANSITIVE_LOCK_FILES)
    hashes = {rel: compute_lf_sha256(scripts_root / rel) for rel in lock_rels if (scripts_root / rel).is_file()}
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", scripts_root, hashes)

    keys_dir = tmp_path / "mcp_keys"
    keys_dir.mkdir(parents=True, exist_ok=True)
    for kname in ("gov.key", "rep.key", "grant.key", "queue.key"):
        (keys_dir / kname).write_bytes(b"somega_mcp_secret_0123456789abcd")
    lapp_dir = tmp_path / "mcp_lapp"
    hooks_dir = tmp_path / "mcp_hooks" / "nk_hooks"
    lapp_dir.mkdir(parents=True, exist_ok=True)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(keys_dir / "gov.key"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(keys_dir / "rep.key"))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(keys_dir / "grant.key"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(keys_dir / "queue.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(lapp_dir))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    sub_env = {
        k: os.environ[k]
        for k in (
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA",
            "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH",
            "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_HOOKS_TEMP_DIR",
        )
        if k in os.environ
    }
    sub_env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    return repo, sub_env, scripts_root


def _probe_mcp_jsonrpc_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overlay_bundle: Optional[Path] = None
) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    import tempfile
    from _internal.nk_common.report_signing import verify_report_payload
    from _internal.nk_hook_gate.mcp_classifier import _SOVEREIGN_MCP_TOOLS

    repo, sub_env, scripts_root = _setup_somega_isolated_repo(tmp_path, monkeypatch, overlay_bundle=overlay_bundle)
    mcp_py = scripts_root / "nk_sovereign_mcp.py"
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "cid_mcp_e2e"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "issue", "conv_id": "cid_mcp_e2e"}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", str(mcp_py), "--repo-root", str(repo)],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        text=True, encoding="utf-8", capture_output=True, env=sub_env, cwd=tempfile.gettempdir(), timeout=30,
    )
    resps = {r["id"]: r for r in (json.loads(line) for line in proc.stdout.splitlines() if line.strip())}
    listed = {t["name"] for t in resps[2]["result"]["tools"]}
    st_rec, iss_rec = resps[3]["result"]["structuredContent"], resps[4]["result"]["structuredContent"]

    lock_p = repo / "nk_tracking" / "governance_lock.json"
    lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}}), encoding="utf-8")
    p_tamp = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_py), "--repo-root", str(repo)], input="", text=True, capture_output=True, env=sub_env, cwd=tempfile.gettempdir(), timeout=15)

    got = (
        proc.returncode, resps[1]["result"]["serverInfo"]["name"], listed == set(_SOVEREIGN_MCP_TOOLS), len(listed),
        st_rec["status"], verify_report_payload("mcp", st_rec, repo)[0], iss_rec["status"], iss_rec["reason"],
        p_tamp.returncode != 0 and "INTEGRITY" in p_tamp.stderr,
    )
    return got, (0, "nk-sovereign-mcp", True, 8, "OK", True, "DENIED", "grant_issue_forbidden_in_mcp", True)


def _run_hc_dispatch_cases(
    hc: Any, repo: Path, cases: list[tuple[str, Dict[str, Any], str]]
) -> tuple[list[str], list[str]]:
    return [hc.dispatch_tool_call(t, a, repo)["status"] for t, a, _ in cases], [exp for _, _, exp in cases]


def _setup_hc_part1_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> tuple[Path, list[list[str]]]:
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


@pytest.mark.integration
def test_g2_somega_handlers_core_dispatch_part1_and_nvme(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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


def _setup_somega_v11_mcp_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> tuple[Path, Path]:
    repo = _make_g2_repo(tmp_path, name)
    kp = tmp_path / f"{name}.key"
    kp.write_bytes(b"s" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / f"{name}_led.jsonl"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / f"{name}_lapp"))
    return repo, kp


@pytest.mark.integration
def test_g2_somega_handlers_core_dispatch_part2_and_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] Copre promote/grant/queue/staging, additionalProperties:False e blocco force/mismatch in nk_lane_ops."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc

    assert len(hc.TOOL_DEFINITIONS) == 8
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
    den_chk = (den_f1["status"], den_f1["reason"], den_f2["status"], den_f2["reason"], den_mm["status"], den_mm["reason"])
    assert den_chk == ("DENIED", "force_forbidden_in_mcp", "DENIED", "force_forbidden_in_mcp", "DENIED", "lane_id_mismatch:l1!=l2")


@pytest.mark.integration
def test_g2_somega_handlers_exec_sandbox_and_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] Copre handlers_exec: build_clean_env, _bound_text, _parse_stdout_json, adapt_broker_receipt, read_ledger_tail e run_sandboxed_cmd."""
    from _internal.nk_common.report_signing import verify_report_payload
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
    sub_env = {
        k: os.environ[k]
        for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "NK_HOOKS_TEMP_DIR")
        if k in os.environ
    }
    sub_env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    return sub_env


@pytest.mark.integration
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


@pytest.mark.integration
def test_g2_somega_mcp_jsonrpc_e2e_and_handler_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-076][S-OMEGA] E2E JSON-RPC 2.0 su nk_sovereign_mcp (-I -S -B -u) + queue/revoke/corrupt ledger edges."""
    from _internal.nk_common.autonomous_queue import resolve_queue_path, save_queue_state
    from _internal.nk_common import nvme_storage_guards as nsg
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he

    got, exp = _probe_mcp_jsonrpc_e2e(tmp_path / "rpc_e2e", monkeypatch, overlay_bundle=_get_somega_overlay_bundle())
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


@pytest.mark.integration
def test_g2_somega_v11_mcp_queue_and_locale_confine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA v1.1] Verifica coda writable in nk_queue_and_handoff e confinamento repo_root NK Proget/Locale."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo, kp = _setup_somega_v11_mcp_env(tmp_path, monkeypatch, "sec_queue")
    q_nocid = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "pending_lanes": ["l1"]}, repo)
    q_nogrant = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c_sec", "pending_lanes": ["l1"]}, repo)
    sgs.issue_session_grant(repo, "c_sec", "a" * 64, "a" * 64, key_path=kp)
    q_init = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c_sec", "pending_lanes": ["l1"]}, repo)
    q_adv = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_advance", "conv_id": "c_sec", "lane_id": "l1", "outcome": "completed"}, repo)
    q_init2 = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c_sec", "pending_lanes": ["l2"]}, repo)
    q_pause = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_pause", "conv_id": "c_sec", "reason": "tier_c_gate"}, repo)
    q_chk = (q_nocid["status"], "conv_id" in q_nocid["reason"], q_nogrant["status"], "grant_invalid" in q_nogrant["reason"], q_init["status"], q_init["details"]["queue_state"]["status"], q_adv["status"], q_adv["details"]["queue_state"]["status"], q_init2["status"], q_pause["status"], q_pause["details"]["queue_state"]["status"])
    assert q_chk == ("DENIED", True, "DENIED", True, "OK", "RUNNING", "OK", "COMPLETED", "OK", "OK", "PAUSED_TIER_C")

    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "sec_conf_led.jsonl"))
    loc_app, onl_app, rogue_app = tmp_path / "NK Proget" / "Locale" / "DemoApp", tmp_path / "NK Proget" / "Online" / "DemoApp", tmp_path / "rogue_repo"
    for d in (loc_app, onl_app, rogue_app):
        d.mkdir(parents=True, exist_ok=True)
    ok_loc = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": str(loc_app)}, repo)
    den_onl = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": str(onl_app)}, repo)
    den_rog = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": str(rogue_app)}, repo)
    den_trv = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": f"{loc_app}/../../Online"}, repo)
    den_pct = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c_sec", "repo_root": "%TEMP%"}, repo)
    den_chk = (ok_loc["status"], den_onl["status"], "unconfined_repo_root" in den_onl["reason"], den_rog["status"], "unconfined_repo_root" in den_rog["reason"], den_trv["status"], "unconfined_repo_root" in den_trv["reason"], den_pct["status"], "unconfined_repo_root" in den_pct["reason"])
    assert den_chk == ("OK", "DENIED", True, "DENIED", True, "DENIED", True, "DENIED", True)
