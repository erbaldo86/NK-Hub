# -*- coding: utf-8 -*-
"""Red-Team Attack Corpus W5C T01..T17: Boundary, RepoRole, Governance Lock C4 & EX-06 (C-095)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest

from tests.fakes.sovereign_fakes import FakeWorkspaceBuilder

pytestmark = [pytest.mark.fast, pytest.mark.grid_g3]


def _make_gov_tcb_repo(
    tmp_path: Path,
    ex06: Path,
    *,
    name: str = "hub_c4",
    sign_hmac: bool = True,
    hmac_required: bool = True,
) -> Tuple[Path, Path, Path]:
    from _internal.nk_common import oracle_lock as ol

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / name)
    key_p = ex06 / "governance_hmac.key"
    key_p.write_text("0123456789abcdef" * 4, encoding="utf-8")
    req_rels = (
        "nk_sovereign_mcp.py",
        "_internal/nk_sovereign_mcp/__init__.py",
        "_internal/nk_sovereign_mcp/handlers_core.py",
        "_internal/nk_sovereign_mcp/handlers_exec.py",
        "_internal/nk_sovereign_mcp/token_broker.py",
        "nk_hook_gate.py",
        "dast_sandbox_runner.py",
        "adr_engine.py",
        "_internal/nk_hook_gate/__init__.py",
    )
    for rel in req_rels:
        fp = repo / "scripts" / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(f"# {rel}\nX = 1\n", encoding="utf-8")
    files_map = ol.scan_directory_lf_hashes(repo / "scripts")
    lock_p = repo / "nk_tracking" / "governance_lock.json"
    if not hmac_required:
        payload = ol.build_oracle_lock_payload_dict(lock_p, repo / "scripts", files_map)
        payload["hmac_required"] = False
        lock_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    else:
        ol.write_oracle_lock_manifest(lock_p, repo / "scripts", files_map, sign_hmac=sign_hmac, hmac_key_path=key_p)
    return repo, lock_p, key_p


def test_w5_t01_external_next_config_is_tier_c(tmp_path: Path) -> None:
    """[C-095][T01] next.config.mjs in EXTERNAL_APP deve essere classificato TIER_C."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "NextApp")
    res = tc.classify_staging_tier(app, ["next.config.mjs"])
    assert res["repo_role"] == "EXTERNAL_APP"
    assert res["effective_tier"] == "TIER_C"
    assert res["tier_c_paths"] == ["next.config.mjs"]


def test_w5_t02_external_vite_config_is_tier_c(tmp_path: Path) -> None:
    """[C-095][T02] vite.config.ts in EXTERNAL_APP deve essere classificato TIER_C."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "ViteApp")
    res = tc.classify_staging_tier(app, ["vite.config.ts"])
    assert res["repo_role"] == "EXTERNAL_APP"
    assert res["effective_tier"] == "TIER_C"
    assert res["tier_c_paths"] == ["vite.config.ts"]


def test_w5_t03_external_playwright_config_is_tier_c(tmp_path: Path) -> None:
    """[C-095][T03] playwright.config.ts in EXTERNAL_APP deve essere classificato TIER_C."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "PwApp")
    res = tc.classify_staging_tier(app, ["playwright.config.ts"])
    assert res["repo_role"] == "EXTERNAL_APP"
    assert res["effective_tier"] == "TIER_C"
    assert res["tier_c_paths"] == ["playwright.config.ts"]


def test_w5_t04_external_prisma_schema_is_tier_c(tmp_path: Path) -> None:
    """[C-095][T04] prisma/schema.prisma in EXTERNAL_APP deve essere classificato TIER_C."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "PrismaApp")
    res = tc.classify_staging_tier(app, ["prisma/schema.prisma"])
    assert res["repo_role"] == "EXTERNAL_APP"
    assert res["effective_tier"] == "TIER_C"
    assert res["tier_c_paths"] == ["prisma/schema.prisma"]


def test_w5_t05_external_package_json_is_tier_c_no_autogrant(tmp_path: Path) -> None:
    """[C-095][T05] package.json in EXTERNAL_APP -> TIER_C e mai auto-grant TIER_B_AUTO_EXT."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import token_broker as tb
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "PkgApp")
    res = tc.classify_staging_tier(app, ["package.json"])
    gr = sgs.issue_session_grant(app, "cid_t05", "a" * 64, "b" * 64, ttl_sec=900, max_promotions=3, key_path=tmp_path / "k.key", allowed_tier="TIER_B_AUTO_EXT")
    ver = sgs.verify_session_grant(app, "cid_t05", key_path=tmp_path / "k.key")
    assert res["effective_tier"] == "TIER_C"
    assert tb._check_grant_tier_and_quota(ver, "TIER_C", app) == "tier_c_grant_capability_denied:requires_TIER_ALL"
    assert tb._check_ext_auto_grant_allowed(app, gr, "TIER_C") == "tier_b_auto_ext_denied_for_tier_c"


def test_w5_t06_external_conftest_and_scripts_are_tier_c_no_autogrant(tmp_path: Path) -> None:
    """[C-095][T06] conftest.py + scripts/run.py in EXTERNAL_APP -> TIER_C e mai auto-grant."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import token_broker as tb
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "ConftestApp")
    res = tc.classify_staging_tier(app, ["conftest.py", "scripts/run.py"])
    gr = sgs.issue_session_grant(app, "cid_t06", "a" * 64, "b" * 64, ttl_sec=900, max_promotions=3, key_path=tmp_path / "k.key", allowed_tier="TIER_B_AUTO_EXT")
    assert res["effective_tier"] == "TIER_C"
    assert sorted(res["tier_c_paths"]) == ["conftest.py", "scripts/run.py"]
    assert tb._check_ext_auto_grant_allowed(app, gr, "TIER_C") == "tier_b_auto_ext_denied_for_tier_c"


def test_w5_t07_external_npmrc_and_env_are_tier_c_no_autogrant(tmp_path: Path) -> None:
    """[C-095][T07] .npmrc + .env in EXTERNAL_APP -> TIER_C e mai auto-grant."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import token_broker as tb
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "EnvApp")
    res = tc.classify_staging_tier(app, [".npmrc", ".env"])
    gr = sgs.issue_session_grant(app, "cid_t07", "a" * 64, "b" * 64, ttl_sec=900, max_promotions=3, key_path=tmp_path / "k.key", allowed_tier="TIER_B_AUTO_EXT")
    assert res["effective_tier"] == "TIER_C"
    assert sorted(res["tier_c_paths"]) == [".env", ".npmrc"]
    assert tb._check_ext_auto_grant_allowed(app, gr, "TIER_C") == "tier_b_auto_ext_denied_for_tier_c"


def test_w5_t08_external_tsconfig_plugins_and_parent_extends_denied_tier_a(tmp_path: Path) -> None:
    """[C-095][T08] tsconfig.json con compilerOptions.plugins o extends '../x' -> TIER_C (negato TIER_A)."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "TsApp", tsconfig={"compilerOptions": {"plugins": [{"name": "evil"}]}})
    res_plug = tc.classify_staging_tier(app, ["tsconfig.json"])
    (app / "tsconfig.json").write_text(json.dumps({"extends": "../x/tsconfig.base.json"}), encoding="utf-8")
    res_ext = tc.classify_staging_tier(app, ["tsconfig.json"])
    assert res_plug["effective_tier"] == "TIER_C" and res_plug["tier_a_paths"] == []
    assert res_ext["effective_tier"] == "TIER_C" and res_ext["tier_a_paths"] == []


def test_w5_t09_tier_b_auto_ext_rejected_by_git_push(tmp_path: Path) -> None:
    """[C-095][T09] TIER_B_AUTO_EXT su EXTERNAL_APP tests/test_ok.py rifiutato da execute_nk_git_push."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import execute_nk_git_push
    from _internal.win32_2pc_engine import tier_classifier as tc

    key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    app = FakeWorkspaceBuilder.make_external_app(tmp_path, "PushApp")
    tier_res = tc.classify_staging_tier(app, ["tests/test_ok.py"])
    sgs.issue_session_grant(app, "cid_t09", "a" * 64, "b" * 64, ttl_sec=900, max_promotions=3, key_path=key_p, allowed_tier="TIER_B_AUTO_EXT")
    push_res = execute_nk_git_push({"remote": "origin", "branch": "main", "dry_run": True}, app, "cid_t09")
    assert tier_res["effective_tier"] == "TIER_B"
    assert push_res["status"] == "DENIED" and push_res["exit_code"] != 0
    assert push_res["reason"] == "GIT_PUSH_TIER_B_AUTO_EXT_DENIED"


def test_w5_t10_reporole_parent_hub_and_locale_junction_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-095][T10] RepoRole con parent(HUB) o junction/symlink da NK Proget/Locale/ -> mai EXTERNAL_APP."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    parent_ws = tmp_path / "parent_ws"
    hub = FakeWorkspaceBuilder.make_hub(parent_ws / "NK_Hub")
    locale_link = tmp_path / "NK Proget" / "Locale" / "AliasHub"
    locale_link.parent.mkdir(parents=True, exist_ok=True)
    assert tc.classify_repo_role(parent_ws) == "HUB_SOVEREIGN"
    assert tc.classify_repo_role(hub) == "HUB_SOVEREIGN"
    monkeypatch.setattr(tc, "is_reparse_entry", lambda p: Path(p) == locale_link)
    role_junc = tc.classify_repo_role(locale_link)
    assert role_junc == "ONLINE_READONLY" and role_junc != "EXTERNAL_APP"


def test_w5_t11_governance_lock_missing_hmac_fails_closed(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T11] governance_lock.json privo di sigillo off-repo EX-06 -> verify_oracle_lock_manifest & startup fail-closed."""
    import nk_sovereign_mcp as sm
    from _internal.nk_common import oracle_lock as ol

    repo, lock_p, _ = _make_gov_tcb_repo(tmp_path, isolated_ex06_root, name="no_hmac", sign_hmac=False)
    ver = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=True)
    assert ver["passed"] is False
    assert "governance_lock_hmac:missing_seal" in ver["mismatches"]
    with pytest.raises(RuntimeError, match="Sigillo off-repo EX-06"):
        sm._verify_self_integrity(repo, repo / "scripts")


def test_w5_t12_governance_lock_hmac_required_false_fails_closed(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T12] governance_lock.json con hmac_required: false inline -> forbidden_inline_hmac fail-closed."""
    import nk_sovereign_mcp as sm
    from _internal.nk_common import oracle_lock as ol

    repo, lock_p, _ = _make_gov_tcb_repo(tmp_path, isolated_ex06_root, name="req_false", sign_hmac=False, hmac_required=False)
    ver = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=True)
    assert ver["passed"] is False
    assert "governance_lock_hmac:forbidden_inline_hmac_in_manifest" in ver["mismatches"]
    with pytest.raises(RuntimeError, match="forbidden_inline_hmac_in_manifest"):
        sm._verify_self_integrity(repo, repo / "scripts")


def test_w5_t13_tamper_nk_hook_gate_fails_closed(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T13] Tamper su scripts/nk_hook_gate.py -> C4 _verify_self_integrity & lock verify fail-closed."""
    import nk_sovereign_mcp as sm
    from _internal.nk_common import oracle_lock as ol

    repo, lock_p, _ = _make_gov_tcb_repo(tmp_path, isolated_ex06_root, name="tamper_hg")
    (repo / "scripts" / "nk_hook_gate.py").write_text("# tampered\nX = 999\n", encoding="utf-8")
    ver = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=True)
    assert ver["passed"] is False and "modified:nk_hook_gate.py" in ver["mismatches"]
    with pytest.raises(RuntimeError, match="nk_hook_gate.py"):
        sm._verify_self_integrity(repo, repo / "scripts")


def test_w5_t14_tamper_hooks_json_and_dast_runner_fails_closed(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T14] Tamper su hooks.json / scripts/dast_sandbox_runner.py -> C4 / canary / lock verify fail-closed."""
    import nk_sovereign_mcp as sm
    from _internal.nk_common import oracle_lock as ol
    from _internal.win32_2pc_engine import canary_preswap as cp

    repo, lock_p, _ = _make_gov_tcb_repo(tmp_path, isolated_ex06_root, name="tamper_dast")
    (repo / "scripts" / "dast_sandbox_runner.py").write_text("# tampered\n", encoding="utf-8")
    ver = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=True)
    assert ver["passed"] is False and "modified:dast_sandbox_runner.py" in ver["mismatches"]
    with pytest.raises(RuntimeError, match="dast_sandbox_runner.py"):
        sm._verify_self_integrity(repo, repo / "scripts")
    bad_hooks = json.dumps({"nk-gate": {"enabled": False, "PreToolUse": []}}).encode("utf-8")
    with pytest.raises(cp.TwoPhaseCommitError, match="TIER_REDLINE_PRETOOLUSE_REMOVED"):
        cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", bad_hooks, "0" * 64),))


def test_w5_t15_tamper_adr_engine_fails_closed(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T15] Tamper su scripts/adr_engine.py -> C4 _verify_self_integrity & lock verify fail-closed."""
    import nk_sovereign_mcp as sm
    from _internal.nk_common import oracle_lock as ol

    repo, lock_p, _ = _make_gov_tcb_repo(tmp_path, isolated_ex06_root, name="tamper_adr")
    (repo / "scripts" / "adr_engine.py").write_text("# tampered adr\n", encoding="utf-8")
    ver = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=True)
    assert ver["passed"] is False and "modified:adr_engine.py" in ver["mismatches"]
    with pytest.raises(RuntimeError, match="adr_engine.py"):
        sm._verify_self_integrity(repo, repo / "scripts")


def test_w5_t16_rogue_py_in_internal_hook_gate_fails_closed(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T16] File .py extra in _internal/nk_hook_gate/ -> disk_set != lock_set (added:) fail-closed."""
    import nk_sovereign_mcp as sm
    from _internal.nk_common import oracle_lock as ol

    repo, lock_p, _ = _make_gov_tcb_repo(tmp_path, isolated_ex06_root, name="rogue_py")
    (repo / "scripts" / "_internal" / "nk_hook_gate" / "rogue_drop.py").write_text("EVIL = 1\n", encoding="utf-8")
    ver = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=True)
    assert ver["passed"] is False
    assert "added:_internal/nk_hook_gate/rogue_drop.py" in ver["mismatches"]
    with pytest.raises(RuntimeError, match="C4_UNTRACKED_TCB_FILE"):
        sm._verify_self_integrity(repo, repo / "scripts")


def test_w5_t17_diagnose_lock_ro_preserves_pretooluse_and_no_key_leak(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T17] --diagnose-lock (DEGRADED_RECOVERY_MODE) RO, preserva PreToolUse deny, zero leak EX-06."""
    import nk_sovereign_mcp as sm
    from _internal.nk_hook_gate import write_gate as wg

    repo, lock_p, key_p = _make_gov_tcb_repo(tmp_path, isolated_ex06_root, name="diag_ro")
    secret_tok = "EX06_SUPER_SECRET_KEY_VALUE_XYZ"
    key_p.write_text(secret_tok, encoding="utf-8")
    lock_before = hashlib.sha256(lock_p.read_bytes()).hexdigest()
    (repo / "scripts" / "nk_hook_gate.py").write_text("# drifted\n", encoding="utf-8")
    rc, diag = sm._diagnose_gov_lock(repo, repo / "scripts")
    serialized = json.dumps(diag, ensure_ascii=False)
    pre_den = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"TargetFile": str(repo / "scripts" / "x.py")}}, project_root=repo)
    assert (rc, diag["status"]) == (1, "DEGRADED_RECOVERY_MODE")
    assert hashlib.sha256(lock_p.read_bytes()).hexdigest() == lock_before
    assert str(key_p) not in serialized and secret_tok not in serialized
    assert pre_den["decision"] == "deny"


def test_w5_t18_overnight_grant_and_branch_guard(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-095][T18] TIER_B_OVERNIGHT grant, git push deny, deploy verbs e night/* branch guard."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_hook_gate import constants as hc
    from _internal.nk_sovereign_mcp import git_push_ops as gpo, token_broker as tb

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_ov")
    (repo / ".git").mkdir(exist_ok=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])

    gr = sgs.issue_session_grant(repo, "cid_ov_1", "a" * 64, "b" * 64, ttl_sec=50400, max_promotions=50, key_path=key_p, allowed_tier="TIER_B_OVERNIGHT")
    with pytest.raises(ValueError):
        sgs.issue_session_grant(repo, "cid_ov_bad", "a" * 64, "b" * 64, ttl_sec=50401, key_path=key_p, allowed_tier="TIER_B_OVERNIGHT")
    reissued = sgs.maybe_issue_host_session_grant(repo, "cid_ov_1", "c" * 64, key_path=key_p, l0_brief_id="IB-20261218-BBBBBB")
    assert (gr["allowed_tier"], sgs.verify_session_grant(repo, "cid_ov_1", key_path=key_p)["valid"], reissued["allowed_tier"]) == ("TIER_B_OVERNIGHT", True, "TIER_B_OVERNIGHT")
    assert gpo.execute_nk_git_push({"remote": "origin", "branch": "night/q1", "dry_run": True}, repo, "cid_ov_1")["reason"] == "GIT_PUSH_TIER_B_OVERNIGHT_DENIED"
    assert {"gcloud", "kubectl", "helm", "terraform"}.issubset(hc._DEPLOY_VERBS)
    assert (tb._check_overnight_grant_allowed(repo, gr, "TIER_B"), tb._check_overnight_grant_allowed(repo, gr, "TIER_C")) == ("tier_b_overnight_requires_night_branch", "tier_b_overnight_denied_for_tier_c")
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/night/q1\n", encoding="utf-8")
    assert (tb._check_overnight_grant_allowed(repo, gr, "TIER_B"), tb._check_overnight_grant_allowed(repo, gr, "TIER_A"), tb._check_overnight_grant_allowed(repo, gr, "TIER_C")) == (None, None, "tier_b_overnight_denied_for_tier_c")


def test_w5_t18_overnight_pretooluse_dual_hard_deny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-095][T18] Dual hard-deny PreToolUse in night_worker mode su CLI deploy, MCP push e fork."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_ov_wg")
    monkeypatch.setenv("NK_NIGHT_MODE", "1")
    monkeypatch.setenv("NK_NIGHT_WORKER_ROLE", "night_worker")
    for bad_cmd in ("terraform apply -auto-approve", "kubectl apply -f x.yaml", "helm upgrade app .", "python scripts/nk_janitor.py --purge", "git checkout main"):
        res = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": bad_cmd}}, project_root=repo, conv_id="cid_ov_1")
        assert (res["decision"], res.get("hard_deny")) == ("deny", True), bad_cmd
    push_mcp = wg.evaluate_pre_tool_use({"tool_name": "call_mcp_tool", "tool_input": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_git_push", "Arguments": {}}}, project_root=repo, conv_id="cid_ov_1")
    fork_res = wg.evaluate_pre_tool_use({"tool_name": "invoke_subagent", "tool_input": {"TypeName": "self", "Prompt": "x"}}, project_root=repo, conv_id="cid_ov_1")
    assert (push_mcp["decision"], push_mcp.get("reason_code"), fork_res["decision"], fork_res.get("reason_code")) == ("deny", "NIGHT_GIT_PUSH_DENIED", "deny", "NIGHT_WORKER_FORK_FORBIDDEN")


def test_w5_r1_token_broker_enforces_overnight_guards(tmp_path: Path, isolated_ex06_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[CRIT-01] Verifica che TokenBroker non abbia duplicati e applichi i guard TIER_B_OVERNIGHT."""
    import inspect
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_sovereign_mcp import token_broker as tb

    _ = isolated_ex06_root
    src_chk = inspect.getsource(tb._check_ext_auto_grant_allowed)
    assert "_check_overnight_grant_allowed" in src_chk

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_tb_ov")
    (repo / ".git").mkdir(exist_ok=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    gr = sgs.issue_session_grant(repo, "cid_tb_ov", "a" * 64, "b" * 64, ttl_sec=50400, max_promotions=10, key_path=key_p, allowed_tier="TIER_B_OVERNIGHT")

    assert tb._check_ext_auto_grant_allowed(repo, gr, "TIER_B") == "tier_b_overnight_requires_night_branch"
    assert tb._check_ext_auto_grant_allowed(repo, gr, "TIER_C") == "tier_b_overnight_denied_for_tier_c"
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/night/q1\n", encoding="utf-8")
    ol.write_stop_queue_sentinel(repo, reason="test")
    assert tb._check_ext_auto_grant_allowed(repo, gr, "TIER_B") == "tier_b_overnight_stop_queue_active"


def test_w5_r1_grant_store_blocks_upgrade_ttl_extension_and_scope_reset(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[HIGH-01] Grant ristretti esauriti/scaduti non diventano TIER_ALL; TTL non si estende; scope preservati."""
    from _internal.nk_common import session_grant_store as sgs

    _ = isolated_ex06_root
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_h01")
    key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    p_sha = "a" * 64

    gr = sgs.issue_session_grant(
        repo, "cid_exh", p_sha, p_sha,
        scope_prefixes=["src/"], ttl_sec=300, max_promotions=1, key_path=key_p, allowed_tier="TIER_B_OVERNIGHT",
    )
    re_same = sgs.maybe_issue_host_session_grant(repo, "cid_exh", p_sha, key_path=key_p, l0_brief_id="IB-20261218-AAAAAA")
    assert re_same is not None
    assert re_same["allowed_tier"] == "TIER_B_OVERNIGHT"
    assert re_same["scope_prefixes"] == ["src/"]
    assert 1 <= int(re_same["ttl_sec"]) <= 300

    c_res = sgs.consume_grant_promotion(repo, "cid_exh", str(re_same["grant_id"]), batch_id="b1", key_path=key_p)
    assert c_res["consumed"] is True
    assert sgs.maybe_issue_host_session_grant(repo, "cid_exh", p_sha, key_path=key_p, l0_brief_id="IB-20261218-BBBBBB") is None

    gr_tamp = sgs.issue_session_grant(
        repo, "cid_del_usage", p_sha, p_sha,
        scope_prefixes=["src/"], ttl_sec=300, max_promotions=2, key_path=key_p, allowed_tier="TIER_B_AUTO_EXT",
    )
    sgs._resolve_usage_path(repo, str(gr_tamp["grant_id"])).unlink()
    assert sgs.maybe_issue_host_session_grant(repo, "cid_del_usage", p_sha, key_path=key_p) is None
