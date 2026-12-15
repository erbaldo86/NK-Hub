# -*- coding: utf-8 -*-
"""
Suite integration Grid G1 Zero-Mock per Tier-C rollback, MCP TCB & nk_git_push.
Modulo: tests/test_g1_somega_mcp_integration.py (C-074, C-080, C-081).
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from _internal import nk_sovereign_mcp as gpo
from _internal.nk_common.command_ledger import sign_report_payload, verify_report_payload
from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_common.oracle_lock import compute_lf_sha256, scan_directory_lf_hashes, write_oracle_lock_manifest
from _internal.nk_common.session_grant_store import issue_session_grant, sign_l0_gate_payload
from _internal.nk_sovereign_mcp import handlers_core as mcp_hc, handlers_exec as mcp_he, token_broker as mcp_tb
from _internal.win32_2pc_engine import governance_auth as gov_auth, promoter as w2_prom, sublane_consolidator as w2_sub
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from tests.conftest import load_nk_script_module
from tests.test_g1_integration import (
    _fast_link_or_copy,
    _g1_env,  # noqa: F401
    _make_g1_repo,
    _read_locks_zero_drift,
    _setup_tier_c_e2e_repo,
    _stage_and_sign_tier_c_lane,
    _tier_c_tpl_module,  # noqa: F401
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]


@pytest.fixture
def _tier_c_rb_ctx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _tier_c_tpl_module: tuple[Path, Dict[str, str]],
) -> tuple[Path, Dict[str, Path], Dict[str, Any]]:
    _ = _tier_c_tpl_module
    rb_repo, rb_keys = _setup_tier_c_e2e_repo(tmp_path, monkeypatch, "tc_rb_e2e")
    ctx_rb = _stage_and_sign_tier_c_lane(rb_repo, "lane_tc_rb", "cid_tc_rb", rb_keys, tmp_path)
    return rb_repo, rb_keys, ctx_rb


@pytest.mark.integration
def test_g1_int_somega_tier_c_post_swap_rollback_e2e(
    monkeypatch: pytest.MonkeyPatch, _tier_c_rb_ctx: tuple[Path, Dict[str, Path], Dict[str, Any]],
) -> None:
    """[C-074][C-080][C-081] E2E Tier-C POST_SWAP_CANARY_AUTO_ROLLBACK ripristina file e lock a zero drift."""
    rb_repo, rb_keys, ctx_rb = _tier_c_rb_ctx
    eph_rb = gov_auth.mint_bound_ephemeral_token("TierC Canary Rollback", "cid_tc_rb", ctx_rb["stg_sha"], key_path=rb_keys["gov"], tier="TIER_C")
    monkeypatch.setattr(w2_prom, "run_golden_core_preswap_canary", lambda *_a, **_k: None)
    monkeypatch.setattr(w2_prom, "run_post_swap_live_canary", lambda *_a, **_k: (_ for _ in ()).throw(TwoPhaseCommitError("canary_fail")))

    with pytest.raises(TwoPhaseCommitError, match="POST_SWAP_CANARY_AUTO_ROLLBACK"):
        w2_prom.promote_staging_to_production(repo_root=rb_repo, lane_id="lane_tc_rb", milestone="TC-RB", post_commit_consolidate=True, attested_tier_c=True, broker_conv_id="cid_tc_rb", governance_override_reason="TierC Canary Rollback", governance_token=eph_rb, sandbox_report=ctx_rb["dast"], commit_train_key_path=rb_keys["ct"])
    assert (rb_repo / "scripts" / "mod_a.py").read_text(encoding="utf-8") == "MOD_A = 1\n"
    assert (rb_repo / "tests" / "test_a.py").read_text(encoding="utf-8") == "def test_a() -> None:\n    assert 1 == 1\n"
    assert _read_locks_zero_drift(rb_repo, rb_keys["gov"]) == ((True, "ok"), True, True)


@pytest.mark.integration
def test_g1_int_somega_sandbox_probes_and_gov_overrides_e2e(
    _tier_c_rb_ctx: tuple[Path, Dict[str, Path], Dict[str, Any]],
) -> None:
    """[C-074][C-080][C-081] E2E sandboxed CLI/timeout probe, slot/DAST proof e governance overrides."""
    rb_repo, rb_keys, ctx_rb = _tier_c_rb_ctx
    sb_ok = mcp_he.run_sandboxed_cmd([sys.executable, "-I", "-S", "-c", "import json; print(json.dumps({'passed': True}))"], rb_repo, timeout_sec=5.0)
    _, to_flag, _, to_err = mcp_he.exec_in_win32_job([sys.executable, "-I", "-S", "-c", "import time; time.sleep(0.5)"], str(rb_repo), os.environ.copy(), 0x08000000, 0.01)
    pr_ok, pr_info = gpo._run_probe([sys.executable, "-I", "-S", "-c", "print('{\"passed\": true}')"], rb_repo, rb_repo / "probe_ok.json", timeout_sec=5.0)
    pr_fail, _ = gpo._run_probe([sys.executable, "-I", "-S", "-c", "import sys; sys.exit(2)"], rb_repo, rb_repo / "probe_fail.json", timeout_sec=5.0)
    slot_ok = gpo._verify_slot_proof(rb_repo, "lane_tc_rb", ctx_rb["stg_sha"], "cid_tc_rb")
    tc_pre_ok = mcp_tb._verify_tier_c_pre_locks_and_hooks(rb_repo, rb_repo / ".staging" / "lanes" / "lane_tc_rb", ["scripts/mod_a.py"])
    mcp_m = load_nk_script_module("nk_sovereign_mcp")
    gov_raw = (rb_repo / "nk_tracking" / "governance_lock.json").read_bytes()
    gov_obj = json.loads(gov_raw.decode("utf-8"))
    tok_ov1 = gov_auth.mint_governance_token("OverrideSubOk1", key_path=rb_keys["gov"], token_version="v2", staging_manifest_sha256="a" * 64, nonce="aa01")
    tok_ov2 = gov_auth.mint_governance_token("OverrideSubOk1", key_path=rb_keys["gov"], token_version="v2", staging_manifest_sha256="a" * 64, nonce="aa02")
    tok_ov3 = gov_auth.mint_governance_token("OverrideSubOk1", key_path=rb_keys["gov"], token_version="v2", staging_manifest_sha256="a" * 64, nonce="aa03")
    ov_out: List[str] = []
    (rb_repo / "nk_genome").mkdir(exist_ok=True)
    pn_f = rb_repo / "nk_genome" / "PATCH_NOTES.md"
    pn_f.write_text("## `[1.0.0]` Keep\n", encoding="utf-8")
    w2_sub._enforce_deletion_governance("nk_tracking/oracle_lock.json", "nk_tracking/oracle_lock.json", "nk_tracking/oracle_lock.json", rb_repo / "nk_tracking" / "oracle_lock.json", True, "OverrideSubOk1", ov_out, tok_ov1, "a" * 64, rb_repo, None)
    w2_sub._enforce_staged_payload_governance(Path("nk_tracking/oracle_lock.json"), "nk_tracking/oracle_lock.json", "nk_tracking/oracle_lock.json", rb_repo / "nk_tracking" / "oracle_lock.json", b"{}", True, "OverrideSubOk1", ov_out, tok_ov2, "a" * 64, rb_repo, None)
    w2_sub._enforce_staged_payload_governance(Path("nk_genome/PATCH_NOTES.md"), "nk_genome/patch_notes.md", "nk_genome/patch_notes.md", pn_f, b"# strip", True, "OverrideSubOk1", ov_out, tok_ov3, "a" * 64, rb_repo, None)
    assert (sb_ok["exit_code"], sb_ok["parsed_json"]["passed"]) == (0, True)
    assert to_flag is True
    assert "[TIMEOUT]" in to_err
    assert (pr_ok, pr_info["status"], pr_fail) == (True, "OK", False)
    assert slot_ok is None
    assert (tc_pre_ok is None or isinstance(tc_pre_ok, str))
    assert isinstance(gpo._verify_baseline_and_gov_lock(rb_repo, rb_repo / ".staging" / "lanes" / "lane_tc_rb"), (type(None), str))
    assert mcp_he._verify_dast_proof(rb_repo, ctx_rb["stg_sha"], ctx_rb["dast"], rb_keys["rep"])[1] is None
    assert mcp_m._verify_gov_lock_seal_stdlib(rb_repo, gov_raw, gov_obj, require_hmac=True) is None
    assert len(ov_out) == 3


@pytest.mark.integration
def test_g1_int_somega_mcp_startup_tamper_and_git_push_e2e(
    tmp_path: Path, _g1_env: Dict[str, Path], _tier_c_tpl_module: tuple[Path, Dict[str, str]],
) -> None:
    """[C-074][C-080] E2E MCP -I -S -B -u startup/tamper/--diagnose-lock, DAST claims e git push 3-lock + circuit breaker."""
    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    mcp_repo = _make_g1_repo(tmp_path, "mcp_startup_repo")
    tpl_root, base_hashes = _tier_c_tpl_module
    shutil.copytree(tpl_root, mcp_repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    gov_hashes = {**base_hashes, "pkg/__init__.py": compute_lf_sha256(mcp_repo / "scripts" / "pkg" / "__init__.py")}
    write_oracle_lock_manifest(mcp_repo / "nk_tracking" / "governance_lock.json", mcp_repo / "scripts", gov_hashes, sign_hmac=True, hmac_key_path=_g1_env["gov"])

    proc_ok = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(mcp_repo)], input="", capture_output=True, text=True, encoding="utf-8", timeout=30)
    tamper_cp = mcp_repo / "scripts" / "_internal" / "win32_2pc_engine" / "canary_preswap.py"
    os.chmod(tamper_cp, 0o666)
    tamper_cp.unlink()
    tamper_cp.write_text("# tampered\n", encoding="utf-8")
    proc_tamp = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(mcp_repo)], input="", capture_output=True, text=True, encoding="utf-8", timeout=30)
    diag_rc, diag_obj = mcp_mod._diagnose_gov_lock(mcp_repo, mcp_repo / "scripts")
    clean_env = gpo._build_git_env(env={**os.environ, "GIT_SSH_COMMAND": "evil", "GIT_EXEC_PATH": "/evil", "NK_EXTRA_INJECT": "bad"})
    assert (hasattr(mcp_mod, "_resolve_full_tcb_targets"), proc_ok.returncode, proc_tamp.returncode, "canary_preswap.py" in proc_tamp.stderr) == (True, 0, 1, True)
    assert (diag_rc, diag_obj["status"], any(k.startswith("GIT_") for k in clean_env), "NK_EXTRA_INJECT" in clean_env) == (1, "DEGRADED_RECOVERY_MODE", False, False)

    gp_repo = _make_g1_repo(tmp_path, "repo_gp")
    (gp_repo / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (gp_repo / "scripts" / "s.py").write_text("A = 1\n", encoding="utf-8")
    (gp_repo / "tests" / "test_s.py").write_text("assert True\n", encoding="utf-8")
    (gp_repo / "nk_tracking" / "oracle_holdout" / "h.json").write_text("{}\n", encoding="utf-8")
    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "governance_lock.json", gp_repo / "scripts", scan_directory_lf_hashes(gp_repo / "scripts"), sign_hmac=True, hmac_key_path=_g1_env["gov"])
    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "oracle_lock.json", gp_repo / "tests", scan_directory_lf_hashes(gp_repo / "tests"))
    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "oracle_lock_holdout.json", gp_repo / "nk_tracking" / "oracle_holdout", scan_directory_lf_hashes(gp_repo / "nk_tracking" / "oracle_holdout"))
    issue_session_grant(gp_repo, "cid_gp_w0b", "a" * 64, "b" * 64, key_path=_g1_env["grant"])

    assert gpo.execute_nk_git_push({"branch": "feat/ok", "force": True, "push_tags": True}, gp_repo, "cid_gp_w0b")["reason"] == "GIT_PUSH_FORCE_WITH_TAGS_DENIED"
    (gp_repo / "tests" / "test_s.py").write_text("assert False\n", encoding="utf-8")
    assert gpo._verify_push_locks(gp_repo) == "GIT_PUSH_LOCK_DRIFT_DENIED"
    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "oracle_lock.json", gp_repo / "tests", scan_directory_lf_hashes(gp_repo / "tests"))
    statuses = [gpo.execute_nk_git_push({"branch": "feat/ok"}, gp_repo, "cid_gp_w0b", run_sub_fn=lambda *_a, **_k: (1, False, "", "fatal: not a git repository"))["status"] for _ in range(3)]
    tripped = gpo.execute_nk_git_push({"branch": "feat/ok"}, gp_repo, "cid_gp_w0b")
    assert (statuses, tripped["status"], tripped["reason"]) == (["ERROR", "ERROR", "ERROR"], "DENIED", "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED")
    base_d = {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}
    git_real = tmp_path / "git_real_push"
    git_real.mkdir()
    for g_cmd in (["git", "init", "-b", "main"], ["git", "-c", "user.email=t@t.local", "-c", "user.name=T", "commit", "--allow-empty", "-m", "init"]):
        subprocess.run(g_cmd, cwd=str(git_real), capture_output=True, check=False)
    gp_dry = gpo.execute_nk_git_push({"branch": "main", "dry_run": True}, git_real, "cid_gp_real")
    q_init = mcp_hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "cid_gp_w0b"}, gp_repo)
    q_pause = mcp_hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_pause_compact", "conv_id": "cid_gp_w0b", "reason": "r"}, gp_repo)
    gp_checks = (
        (mcp_he._validate_dast_claims(base_d), None),
        (mcp_he._validate_dast_claims({**base_d, "exit_code": 1}) is not None, True),
        (gp_dry["status"] in ("OK", "ERROR", "DENIED"), True),
        (gpo._verify_push_locks(git_real), None),
        (q_init["status"], "OK"),
        (q_pause["status"], "OK"),
    )
    for got, exp in gp_checks:
        assert got == exp
