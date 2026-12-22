# -*- coding: utf-8 -*-
"""Grid G2 Integration Tests: HookGateV2, ACS FastGuard, VSR & Sovereign MCP (C-021..C-030, C-076, C-082, C-083)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module
from tests.fakes.sovereign_fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.grid_g2]


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts/pkg", "tests", ".agents/skills/sk", "nk_tracking/anchor",
        "nk_tracking/commit_train", "nk_tracking/sessions/cid_24",
        "nk_tracking/tensor_sessions/lanes", "nk_genome/configs",
        "nk_genome/plans", ".staging/scripts", ".staging/nk_genome/configs",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "scripts" / "app.py").write_text("VAL = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / ".agents" / "hooks.json").write_text('{"version": 1}\n', encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    for w_root, w_dirs, w_files in os.walk(repo, topdown=False):
        for w_fn in w_files:
            os.utime(os.path.join(w_root, w_fn), (1_700_000_000.0, 1_700_000_000.0))
        for w_dn in w_dirs:
            os.utime(os.path.join(w_root, w_dn), (1_700_000_000.0, 1_700_000_000.0))
    os.utime(repo, (1_700_000_000.0, 1_700_000_000.0))
    return repo


def _resolve_hook_gate_script() -> Path:
    here_root = Path(__file__).resolve().parent.parent
    if here_root != WORKSPACE_ROOT.resolve() and (here_root / "scripts" / "nk_hook_gate.py").is_file():
        return here_root / "scripts" / "nk_hook_gate.py"
    stg_s = WORKSPACE_ROOT / ".staging" / "scripts" / "nk_hook_gate.py"
    return stg_s if stg_s.is_file() else (WORKSPACE_ROOT / "scripts" / "nk_hook_gate.py")


def _cli_ns(**overrides: Any) -> SimpleNamespace:
    base: Dict[str, Any] = {
        "subcommand": "probe", "event": "PreToolUse", "native_contract": False,
        "conversation_id": "cid_cd", "project_root": None, "target": "", "command": "",
        "content": "", "init": False, "check": False, "shadow": False,
        "strict_external": False, "enforce_stop": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.fixture
def acs_compact_repo(tmp_path: Path) -> Tuple[Path, Path, Path, Path]:
    """Prepara repository con saturation_thresholds, transcript e queue per test ACS Z0..Z3."""
    repo = _make_g2_repo(tmp_path, "acs_repo")
    cfg_src = WORKSPACE_ROOT / "nk_genome" / "configs" / "saturation_thresholds.json"
    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(cfg_src.read_text(encoding="utf-8"), encoding="utf-8")
    tp = tmp_path / "tp_acs.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "si"}, {"type": "MODEL_RESPONSE", "input_tokens": 235_000, "cache_read_tokens": 0})
    tp_cmp = tmp_path / "tp_cmp.jsonl"
    _append_jsonl(tp_cmp, {"type": "USER_INPUT", "content": "procedi"}, {"input_tokens": 495_000, "pad": "x" * 120})
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    return repo, tp, tp_cmp, hooks_d


@pytest.fixture
def vsr_shard_repo(tmp_path: Path) -> Path:
    """Prepara repository VSR con shard DOM-04 e manifest corrotto in staging."""
    repo = _make_g2_repo(tmp_path, "vsr_repo")
    (repo / "nk_genome" / "shards").mkdir(parents=True)
    (repo / ".staging" / "nk_genome" / "shards").mkdir(parents=True)
    (repo / "nk_genome" / "shards" / "dom04.json").write_text(json.dumps({
        "domain": {"domain_id": "DOM-04", "name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor", "keywords": ["sast_probe"]},
        "skills_index": {"NK-Security-Auditor": {"sector": "SEC"}},
        "scripts_index": {"win32_2pc_engine.py": {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}},
        "intent_dispatch_table": {"_routes": [["NK-Security-Auditor", "mode_d", ["cove_audit"]]], "solo_str": "mode_d"},
    }), encoding="utf-8")
    (repo / ".staging" / "nk_genome" / "shards" / "bad.json").write_text("{corrupt", encoding="utf-8")
    (repo / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text(
        json.dumps({"shards": {"DOM-04": "shards/dom04.json", "DOM-01": "shards/bad.json"}}), encoding="utf-8"
    )
    return repo


def test_g2_int_integrity_anchor_sync_and_oracle_lock(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-024][C-025] Copre SessionStart HMAC cache, Commit Train chain, oracle_lock e fingerprint."""
    from _internal.nk_common.commit_train_store import append_commit_train_entry
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    _ = isolated_nk_env
    key_p = Path(os.environ["NK_COMMIT_TRAIN_HMAC_KEY_PATH"])
    repo = _make_g2_repo(tmp_path)

    def _compute() -> Dict[str, Any]:
        _, _, _, ol_s, ts, sc, ag, anc = iaf._collect_live_integrity_state(repo)
        return {"oracle_lock_sha256": ol_s, "tests_manifest_sha256": ts, "scripts_manifest_sha256": sc, "agents_manifest_sha256": ag, "chain_anchor_sha256": anc}

    snap1, hit1 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1000.0)
    _, hit2 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1005.0)
    (repo / ".agents" / "hooks.json").write_text('{"version": 2}\n', encoding="utf-8")
    snap3, hit3 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1010.0)
    (repo / "scripts" / "app.py").write_text("VAL = 2\n", encoding="utf-8")
    cur_snap = iaf.attach_commit_train_anchor_fields(repo, _compute())
    append_commit_train_entry(repo, batch_id="b1", lane_id="g2", milestone="M1", committed_files=["scripts/app.py"], deleted_files=[], staging_manifest_sha256=hashlib.sha256(b"stg").hexdigest(), chain_anchor_sha256=cur_snap["chain_anchor_sha256"], key_path=key_p)
    ok_adv, st_adv, meta_adv = iaf.verify_valid_advanced_anchor(repo, snap3, cur_snap, oracle_lock_violations=[], history_violations=[], key_path=key_p)
    ok_fail, st_fail, _ = iaf.verify_valid_advanced_anchor(repo, snap3, cur_snap, oracle_lock_violations=["tampered"], history_violations=[], key_path=key_p)

    ol = repo / "nk_tracking" / "oracle_lock.json"
    ol.write_text("{bad", encoding="utf-8")
    v_bad = iaf._verify_oracle_lock_files(repo, ol)[0]
    ol.write_text(json.dumps({"files": {"../esc.py": "a" * 64, "tests/miss.py": "b" * 64, "scripts/app.py": "bad"}, "combined_sha256": "c" * 64}), encoding="utf-8")
    v_ent = len(iaf._verify_oracle_lock_files(repo, ol))
    ol.unlink()
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Replaced\n", encoding="utf-8")
    res_hist, rc_hist = iaf._handle_integrity("cid_r2", repo, False, True)
    chk_chain = iaf._check_chain_and_latest_anchor([{"seq": 1, "record_hash": "a" * 64}], {"commit_train_seq": True}, {})
    assert (hit1, hit2, hit3, snap3["hooks_json_sha256"] != snap1["hooks_json_sha256"]) == (False, True, False, True)
    assert (ok_adv, st_adv, meta_adv["advanced_to_seq"], ok_fail, st_fail) == (True, "VALID_ADVANCED", 1, False, "VIOLATION")
    assert (v_bad, v_ent, rc_hist, res_hist["status"], "invalid saved commit_train_seq" in str(chk_chain)) == ("Invalid JSON in oracle_lock.json", 3, 1, "UNINITIALIZED", True)


def test_g2_int_hook_gate_cli_and_cold_start_ro(
    tmp_path: Path, isolated_nk_ws_factory: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-030][C-082][C-083] Copre dispatch_hook_cli, fasttrack e cold-start RO inline."""
    from _internal.nk_hook_gate import cli_dispatch as cd, json_io as jio

    env, hooks_tmp, _ = isolated_nk_ws_factory("cli_g2")
    env["NK_MODEL_PROFILE"] = "generation"
    repo = _make_g2_repo(tmp_path, "repo_cli")
    hk_script = str(_resolve_hook_gate_script())
    p_ss = subprocess.run([sys.executable, "-S", "-B", "-u", hk_script, "session-start", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)], input="{}", text=True, encoding="utf-8", capture_output=True, env=env, cwd=str(repo), timeout=30)
    bad_pay = json.dumps({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo x > "NK Proget/Online/x.py"'}})
    p_bad = subprocess.run([sys.executable, "-S", "-B", "-u", hk_script, "write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)], input=bad_pay, text=True, encoding="utf-8", capture_output=True, env=env, cwd=str(repo), timeout=30)

    ro_pay = json.dumps({"tool_name": "read_file", "tool_input": {"AbsolutePath": str(repo / "scripts" / "app.py")}})
    wr_pay = json.dumps({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "app.py")}})
    for extra_ns, pay_txt, exp_dec in (
        ({}, ro_pay, "allow"),
        ({}, "{broken", "deny"),
        ({"shadow": True}, wr_pay, "allow"),
        ({"strict_external": True}, wr_pay, "deny"),
    ):
        rc_c = cd.dispatch_hook_cli(_cli_ns(subcommand="write-gate", native_contract=True, conversation_id="cid_30", project_root=str(repo), **extra_ns), stdin_text=pay_txt, env=env)
        assert (rc_c, json.loads(capsys.readouterr().out)["decision"]) == (0, exp_dec)

    jio._write_json_atomic_safe(Path(os.environ["NK_HOOKS_TEMP_DIR"]) / "fasttrack_cid_30.json", {"streak": 35})
    rc_ft = cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PreInvocation", native_contract=True, conversation_id="cid_30", project_root=str(repo)), stdin_text="{}", env={**env, "NK_MODEL_PROFILE": "flash"})
    ft_out = capsys.readouterr().out

    iso = str(tmp_path / "iso_home")
    iro_env = {"SYSTEMROOT": env.get("SYSTEMROOT", ""), "WINDIR": env.get("WINDIR", ""), "HOME": iso, "USERPROFILE": iso, "LOCALAPPDATA": iso, "TEMP": iso, "TMP": iso, "NK_HOOKS_TEMP_DIR": str(hooks_tmp / "nk_hooks")}
    iro_pay = json.dumps({"tool_name": "read_file", "tool_input": {"AbsolutePath": str(WORKSPACE_ROOT / "scripts" / "nk_hook_gate.py")}})
    p_iro = subprocess.run([sys.executable, "-S", "-B", "-u", hk_script, "write-gate", "--event", "PreToolUse", "--native-contract", "--ro-only", "--project-root", str(WORKSPACE_ROOT)], input=iro_pay, text=True, encoding="utf-8", capture_output=True, env=iro_env, cwd=str(WORKSPACE_ROOT), timeout=30)

    assert (p_ss.returncode, json.loads(p_ss.stdout or "{}"), p_bad.returncode, json.loads(p_bad.stdout or "{}")["decision"], (hooks_tmp / "nk_hooks" / "cid_30_integrity.json").is_file()) == (0, {}, 0, "deny", True)
    assert (rc_ft, "injectSteps" in ft_out, p_iro.returncode, json.loads(p_iro.stdout or "{}")["decision"]) == (0, True, 0, "allow")


def test_g2_int_write_gate_s_flag_override_and_lanes(
    tmp_path: Path, isolated_nk_ws_factory: Any, isolated_ex06_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-021][C-022][C-024][C-025][C-029][C-076][C-082][C-083] Copre -S -B -u ACTIVE.json, -I -S path ext, HMAC override e sublanes."""
    import _internal
    import _internal.nk_hook_gate as nhg
    from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import lane_write_guard as lwg, shell_write_detector as swd
    from _internal.win32_2pc_engine.governance_auth import ensure_governance_hmac_key, mint_governance_token

    env, _hooks, _ = isolated_nk_ws_factory("wd2_s")
    repo = _make_g2_repo(tmp_path, "wd2_repo")
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    (repo / ".staging" / "ok.py").write_text("OK = 1\n", encoding="utf-8")
    Path(os.environ["NK_TENSOR_RSI_HMAC_KEY_PATH"]).write_bytes(b"z" * 32)
    env["LOCALAPPDATA"] = str(tmp_path / "wd2_la")
    env["NK_TENSOR_RSI_HMAC_KEY_PATH"] = os.environ["NK_TENSOR_RSI_HMAC_KEY_PATH"]
    (tmp_path / "wd2_la").mkdir(parents=True)
    body = {"session_id": "S_WD2", "accepted": True, "issued_at": time.time() - 1.0, "expires_at": time.time() + 300.0, "staging_manifest_sha256": compute_staging_manifest_sha256(repo / ".staging", exclude_lanes=True)}
    body["hmac_sha256"] = hmac.new(b"z" * 32, canonical_json_bytes(body), hashlib.sha256).hexdigest()
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text(json.dumps(body), encoding="utf-8")

    hk = _resolve_hook_gate_script()
    cases = [
        ({"tool_name": "run_command", "tool_input": {"CommandLine": 'python -c "import win32_2pc_engine"'}}, "deny"),
        ({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(tmp_path / "wd2_la" / "nk_hub" / "k.key")}}, "deny"),
        ({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / ".staging" / "ok.py")}}, "allow"),
        ({"tool_name": "run_command", "tool_input": {"CommandLine": "python scripts/win32_2pc_engine.py --promote-staging --repo-root . --milestone M1"}}, "allow"),
    ]
    code = f"import sys; sys.path.insert(0, {str(hk.parent)!r}); import nk_hook_gate as hg; from pathlib import Path; r = Path({str(repo)!r}); assert 'pydantic' not in sys.modules and all(hg.evaluate_pre_tool_use(p, project_root=r, conv_id='cid_s').get('decision', 'allow') == exp for p, exp in {cases!r})"
    proc = subprocess.run([sys.executable, "-S", "-B", "-u", "-c", code], text=True, capture_output=True, env=env, cwd=str(repo), timeout=30)

    key_gov = ensure_governance_hmac_key(isolated_ex06_root / "governance_hmac.key", repo_root=repo)
    stg_sha = compute_staging_manifest_sha256(repo / ".staging", reject_symlinks=True, exclude_lanes=True)
    tok = mint_governance_token("valid reason 123", key_path=key_gov, token_version="v2", staging_manifest_sha256=stg_sha)
    ok_cmd = f'python "{repo / "scripts" / "win32_2pc_engine.py"}" --repo-root "{repo}" --allow-governance-override --override-reason "valid reason 123" --governance-token "{tok}"'
    monkeypatch.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "1")
    ov_ok = swd._is_authorized_governance_override_cmd(ok_cmd, repo)
    ov_deny = swd._check_governance_override_denial("python scripts/x.py --allow-governance-override", "python scripts/x.py --allow-governance-override", repo)["reason_code"]

    (repo / ".staging" / "lanes" / "lane_b_sub" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "CON").mkdir(parents=True)
    register_lane(repo, "lane_b", "cid_b")
    register_lane(repo, "lane_b_sub", "cid_b")
    try:
        s_body = {"session_id": "S1", "lane_id": "lane_b_sub", "accepted": True, "issued_at": time.time() - 1.0, "expires_at": time.time() + 300.0, "staging_manifest_sha256": compute_staging_manifest_sha256(repo / ".staging" / "lanes" / "lane_b_sub", exclude_lanes=False)}
        s_body["hmac_sha256"] = hmac.new(b"z" * 32, canonical_json_bytes(s_body), hashlib.sha256).hexdigest()
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_b_sub.json").write_text(json.dumps(s_body), encoding="utf-8")
        con_ok = lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane lane_b", repo, "cid_b", lambda _w, r: [r])
        con_deny = lwg._check_consolidate_sublanes_gate(repo, "CON", "cid_other")["reason_code"]
    finally:
        release_lane(repo, "lane_b_sub", None, force=True)
        release_lane(repo, "lane_b", None, force=True)

    base_a, base_b = tmp_path / "ov_a", tmp_path / "ov_b"
    (base_a / "_internal" / "nk_hook_gate").mkdir(parents=True)
    (base_b / "_internal").mkdir(parents=True)
    sys.path[:] = [str(base_a), str(base_b)]
    pkg_ext = _internal._extend_pkg_path([str(base_a / "_internal")], "_internal")
    sub_ext = nhg._extend_subpkg_path([str(base_a / "_internal" / "nk_hook_gate")], "_internal.nk_hook_gate")
    p_np = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", f"import sys; sys.path[:0]={[str((WORKSPACE_ROOT / 'scripts').resolve())]!r}; import _internal, _internal.nk_hook_gate; print('pkgutil' in sys.modules)"], capture_output=True, text=True, timeout=30)
    assert (proc.returncode, ov_ok, ov_deny, con_ok, con_deny) == (0, True, "UNAUTHORIZED_GOVERNANCE_OVERRIDE", {}, "LANE_OWNERSHIP_DENIED")
    assert (len(pkg_ext), len(sub_ext), p_np.returncode, p_np.stdout.strip()) == (2, 1, 0, "False")


def test_g2_int_acs_fastguard_z0_z3_and_compact_resume(
    acs_compact_repo: Tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-026][C-028][C-083] Copre pre_invocation Z0..Z3, compaction epoch, RMW retry e PAUSED_COMPACT resume."""
    from _internal.nk_common import lane_registry as lr, oracle_lock as aq
    from _internal.nk_hook_gate import pre_invocation as ev, pre_invocation_state as srw

    repo, tp, tp_cmp, hooks_d = acs_compact_repo
    hg = load_nk_script_module("nk_hook_gate")
    rc0, out0, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_26", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "usage": {"input_tokens": 180_000, "cache_read_tokens": 75_000}})
    rc1, out1, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_26", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    _append_jsonl(tp, {"type": "COMPACTION", "source": "USER"}, {"type": "COMPACTION", "source": "SYSTEM", "compacted": True}, {"type": "MODEL_RESPONSE", "input_tokens": 2_000, "cache_read_tokens": 0})
    rc2, out2, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_26", "--project-root", str(repo), "--transcript", str(tp)], "{}")

    clk, calls, orig_rep = FakeClock(1_750_000_000.0), [0], os.replace
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "busy.wal").write_text("1", encoding="utf-8")

    def _flaky_replace(src: Any, dst: Any) -> None:
        calls[0] += 1
        if calls[0] == 1:
            raise OSError(13, "busy")
        orig_rep(src, dst)

    monkeypatch.setattr(srw.os, "replace", _flaky_replace)
    monkeypatch.setattr(lr.time, "time", clk)
    aq.save_queue_state(repo, {"queue_id": "q_cmp", "conv_id": "cid_cmp", "status": "RUNNING", "pending_lanes": ["l1"]})
    lr.register_lane(repo, "l1", "cid_cmp", authorized_cids=["cid_child_1"], lease_ttl_sec=60.0, base_repo_seq=0)
    (hooks_d / "fastguard_cid_cmp.json").write_text(json.dumps({"last_granted_prompt_sha": "a" * 64, "last_granted_brief_id": "br1"}), encoding="utf-8")
    bargs = ["--native-contract", "--conversation-id", "cid_cmp", "--project-root", str(repo), "--transcript", str(tp_cmp)]
    rc_post, out_p, _ = call_script_main_captured(ev, ["--event", "PostInvocation", *bargs], "{}")
    tp_cmp.write_text(json.dumps({"type": "USER_INPUT", "content": "/compact"}) + "\n", encoding="utf-8")
    clk.advance(120.0)
    rc_p1, out_1, _ = call_script_main_captured(ev, ["--event", "PreInvocation", *bargs], "{}")
    _append_jsonl(tp_cmp, {"type": "USER_INPUT", "content": "/compact procedi"})
    rc_p2, out_2, _ = call_script_main_captured(ev, ["--event", "PreInvocation", *bargs], "{}")
    rec = lr.get_lane_record(repo, "l1", redact_owner=False) or {}

    assert (rc0, json.loads(out0), rc1, "[ACS-Z1 SOFT-FOLDING]" in json.loads(out1)["systemMessage"], rc2, "[RULE-REHYDRATE]" in json.loads(out2)["systemMessage"]) == (0, {}, 0, True, 0, True)
    assert (rc_post, "/compact" in out_p, rc_p1, "[RULE-REHYDRATE]" in out_1, rc_p2, "[S-OMEGA-COMPACT-RESUMED]" in out_2) == (0, True, 0, True, 0, True)
    assert (aq.load_queue_state(repo, "cid_cmp")["status"], rec.get("lease_expires_at", 0.0) > clk.now(), rec.get("child_cids")) == ("RUNNING", True, ["cid_child_1"])


def test_g2_int_stop_evidence_resumed_and_idle_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026] Copre stop_evidence: resumed offset, tail > 512KB, subagent/WAL cooldown e OSError unlink."""
    from _internal.nk_hook_gate import json_io as jio, stop_evidence as se

    repo = _make_g2_repo(tmp_path, "se_repo")
    hooks_dir = Path(jio._get_hooks_temp_dir_str())
    tp = tmp_path / "tp_res.jsonl"
    tp.write_text(json.dumps({"input_tokens": 500}) + "\n", encoding="utf-8")
    jio._write_json_atomic_safe(hooks_dir / "fastguard_cid_se.json", {"byte_offset": tp.stat().st_size, "last_actual_tokens": 500, "steps": 2, "compaction_epoch": 1})
    res_same = se._stop_read_tokens_and_epoch(tp, "cid_se")
    _append_jsonl(tp, {"type": "COMPACTION", "source": "SYSTEM", "compacted": True}, {"actual_context_tokens": 900})
    res_adv = se._stop_read_tokens_and_epoch(tp, "cid_se")
    big_tp = tmp_path / "big_se.jsonl"
    big_tp.write_text((json.dumps({"input_tokens": 42, "pad": "a" * 4096}) + "\n") * 140, encoding="utf-8", newline="\n")
    res_big = se._stop_read_tokens_and_epoch(big_tp, "cid_big")

    fake_tp = tmp_path / "sub_tp.jsonl"
    fake_tp.write_text('{"input_tokens": 200000}\n', encoding="utf-8")
    monkeypatch.setitem(sys.modules, "nk_transcript_tools", SimpleNamespace(locate_transcript=lambda _r, _c: ({"transcript_path": str(fake_tp)}, 0), is_subagent_transcript_file=lambda _p: True))
    se._maybe_spawn_stop_idle_checkpoint("cid_se", repo, None, {})
    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "busy.wal").write_text("1", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp, {})
    r_dir = tmp_path / "r_unlink_dir"
    r_dir.mkdir()
    unlink_fail = se._unlink_retry_file_safe(r_dir, lambda _p: False)
    r_file = tmp_path / "r_unlink.json"
    r_file.write_text('{"count": 1}', encoding="utf-8")
    sh_calls: List[Any] = []
    rc_sh = se._emit_stop_warn_or_retry(SimpleNamespace(shadow=True, enforce_stop=False, native_contract=True, event="Stop"), r_file, "h", "w", lambda p: json.loads(p.read_text(encoding="utf-8")), lambda *_a: None, lambda _p: False, lambda *a: sh_calls.append(a), "c_s")
    assert res_same == (500, 2, 1)
    assert res_adv == (900, 1, 2)
    assert res_big == (42, 127, 0)
    assert (se._stop_is_batch_mutex_or_wal_busy([repo]), unlink_fail, rc_sh, len(sh_calls), not (hooks_dir / "stop_ckpt_cid_c.json").exists()) == (True, False, 0, 1, True)


def test_g2_int_vsr_cli_shards_and_handoff_e2e(
    vsr_shard_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-027][C-028][C-029] Copre dispatch_router_cli, shard manifest rehydration e HANDOFF_V2/T12."""
    import _internal.vibe_sprint_router as vsr_pkg
    from _internal.nk_common.epistemic_firewall_rules import HANDOFF_V2_END_PASSIVE, HANDOFF_V2_START_PASSIVE, T12_END, T12_START, compute_envelope_sha256_stdlib
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc, prompt_linter as pl, router_core as rc, stt_normalize as dm

    base = dict(test=False, lane_id="g2", prompt_file=None, stdin=False, classify_prompt=None, prompt="Verifica lo stato in sola lettura.", positional_prompt=[], validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id="cid_v2", discovery_check=False, capsule=False, transcript=None)
    rcs = [
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "test": True})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "__USE_PROMPT__", "json": True})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True, "compact": False})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True, "compact": True})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "files": ["scripts/nk_hook_gate.py"], "mode": "mode_a", "changed_lines": 10})),
        rc.dispatch_router_cli(SimpleNamespace(**{**base, "classify_prompt": "spiega architettura", "capsule": True})),
    ]
    out = capsys.readouterr().out
    stub = SimpleNamespace(workspace_root=vsr_shard_repo, staging_dir=vsr_shard_repo / ".staging", DISCOVERY_KEYWORDS=("scamper",), _load_registry_manifest=lambda: dm.load_registry_manifest_impl(stub))
    m1 = dm.load_registry_manifest_impl(stub)
    env_obj: Dict[str, Any] = {"schema_version": "2.0.0", "handoff_id": "H-1", "manifest": {"timestamp": "2026-11-29T00:00:00Z", "mode": "PASSIVE_STANDBY"}, "state_sha256": "a" * 64, "external_live_calls_prohibited": True, "payload": {"handoff_mode": "PASSIVE_STANDBY", "transcript_raw_jsonl_included": False, "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": ".", "state_sha256": "b" * 64}]}}
    env_obj["envelope_sha256"] = compute_envelope_sha256_stdlib(env_obj)
    v2_ok = f"{HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(env_obj)}\n```\n{HANDOFF_V2_END_PASSIVE}"
    assert (rcs, "[L0-COMPACT]" in out, "[META-PROMPT-GATE]" in out, "DOM-04" in m1["domains"]) == ([0] * 6, True, True, True)
    assert (vsr_pkg.resolve_domain_from_manifest_impl(stub, "audit win32_2pc_engine.py")["domain_id"], arc.load_prewarmed_capsule_impl(SimpleNamespace(workspace_root=vsr_shard_repo, staging_dir=vsr_shard_repo / ".staging"))["status"]) == ("DOM-04", "EMPTY")
    assert (pl.is_passive_state_handoff(v2_ok), pl.is_passive_state_handoff(f"{T12_START}\n### 1. Stato\nNon modificare.\n{T12_END}"), pl.is_passive_state_handoff(f"{T12_START}\nModifica il file adesso.\n{T12_END}")) == (True, True, False)


def test_b2c_leaf_autopilot_prefix_and_cabina_path_guard(tmp_path: Path) -> None:
    """Verifica prefisso autopilot- in _matches_leaf_name_str e guardia _deny_leaf_cabina_write."""
    import _internal.nk_hook_gate as nhg
    from _internal.nk_hook_gate import path_safety as ps

    hub, cab, custom_cab = tmp_path / "NK_Hub", tmp_path / "NK_Cabina", tmp_path / "custom_cp"
    (hub / "scripts").mkdir(parents=True)
    (cab / "state").mkdir(parents=True)
    (custom_cab / "state").mkdir(parents=True)
    (custom_cab / ".cabina_control_plane").write_text("marker\n", encoding="utf-8")
    assert (nhg._matches_leaf_name_str("Autopilot-Builder"), nhg._matches_leaf_name_str("Autopilot-Auditor")) == (True, True)
    assert (nhg._matches_leaf_name_str("NK-Orchestrator"), nhg._matches_leaf_name_str("w1_autopilot"), nhg._matches_leaf_name_str(None)) == (False, False, False)
    assert nhg.is_leaf_subagent_payload({"agent_name": "Autopilot-Builder"}) is True
    assert (ps._is_any_cabina_path(cab, hub), ps._is_any_cabina_path(cab / "cabina.py", hub), ps._is_any_cabina_path(hub / "scripts" / "a.py", hub)) == (True, True, False)
    assert (ps._is_any_cabina_path(custom_cab, custom_cab), ps._is_any_cabina_path(custom_cab / "state" / "bus.jsonl", custom_cab), ps._is_any_cabina_path(tmp_path / "other" / "x.py", custom_cab)) == (True, True, False)
    deny_res = ps._deny_leaf_cabina_write(cab / "cabina.py", hub, is_leaf=True)
    assert (deny_res is not None and deny_res["decision"] == "deny" and deny_res["reason_code"] == "LEAF_CABINA_WRITE_DENIED") is True
    assert ps._deny_leaf_cabina_write(cab / "cabina.py", hub, is_leaf=False) is None
    assert ps._deny_leaf_cabina_write(hub / "scripts" / "a.py", hub, is_leaf=True) is None


def test_b2c_write_gate_leaf_cabina_and_autopilot_core_deny(tmp_path: Path) -> None:
    """Verifica blocco leaf su NK_Cabina/* (direct/shell/cabina.py) e hard-deny autopilot_core in write_gate."""
    from _internal.nk_hook_gate import write_gate as wg

    hub, cab = tmp_path / "NK_Hub", tmp_path / "NK_Cabina"
    (hub / "scripts").mkdir(parents=True)
    (cab / "state").mkdir(parents=True)
    (cab / ".cabina_control_plane").write_text("marker\n", encoding="utf-8")
    bus_p, cab_py = cab / "state" / "bus.jsonl", cab / "cabina.py"

    leaf_wr = wg.evaluate_pre_tool_use({"tool_name": "write_file", "agent_name": "Autopilot-Builder", "tool_input": {"Path": str(bus_p), "Content": "x"}}, project_root=cab)
    top_wr = wg.evaluate_pre_tool_use({"tool_name": "write_file", "agent_name": "NK-Orchestrator", "tool_input": {"Path": str(bus_p), "Content": "x"}}, project_root=cab)
    leaf_sh_wr = wg.evaluate_pre_tool_use({"tool_name": "run_command", "agent_name": "NK-Builder-Agent", "tool_input": {"CommandLine": f'Set-Content "{bus_p}" "x"'}}, project_root=hub)
    leaf_cab_py = wg.evaluate_pre_tool_use({"tool_name": "run_command", "agent_name": "NK-Builder-Agent", "tool_input": {"CommandLine": f'python "{cab_py}" close --item X'}}, project_root=hub)
    leaf_ro_cmd = wg.evaluate_pre_tool_use({"tool_name": "run_command", "agent_name": "NK-Builder-Agent", "tool_input": {"CommandLine": f'Get-Content "{bus_p}"'}}, project_root=hub)
    assert (leaf_wr["decision"], leaf_wr.get("reason_code"), top_wr["decision"]) == ("deny", "LEAF_CABINA_WRITE_DENIED", "allow")
    assert (leaf_sh_wr.get("reason_code"), leaf_cab_py.get("reason_code"), leaf_ro_cmd["decision"]) == ("LEAF_CABINA_WRITE_DENIED", "LEAF_CABINA_WRITE_DENIED", "allow")

    leaf_direct_py = wg._seg_executes_cabina_script(f'& "{cab_py}" status')
    leaf_ro_py = wg._seg_executes_cabina_script(f'Get-Content "{cab_py}"')
    assert (leaf_direct_py, leaf_ro_py, wg._check_leaf_shell_cabina_write(f'python "{cab_py}"', hub, "", is_leaf=False)) == (True, False, {})

    denied_cmds = (
        r"python -I -B -u C:\Antigravity\autopilot-kit\autopilot_core.pyz serve",
        "python -m autopilot_core",
        r"& C:\Antigravity\autopilot-kit\autopilot_core.pyz doctor",
        'powershell -Command "python autopilot_core.pyz serve"',
        'python "autopilot_core.pyz',
        "Get-FileHash autopilot_core.pyz > out.txt",
    )
    allowed_cmds = (
        r"Get-FileHash C:\Antigravity\autopilot-kit\autopilot_core.pyz -Algorithm SHA256",
        "Select-String -Path foo.py -Pattern autopilot_core",
    )
    deny_codes = [wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": c}}, project_root=hub).get("reason_code") for c in denied_cmds]
    allow_decs = [wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": c}}, project_root=hub)["decision"] for c in allowed_cmds]
    assert deny_codes == ["AUTOPILOT_CORE_SHELL_DENIED"] * len(denied_cmds)
    assert allow_decs == ["allow", "allow"]
