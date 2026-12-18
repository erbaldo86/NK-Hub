# -*- coding: utf-8 -*-
"""Test L1 veloci WS-6b: Browser Loopback Sandbox, CLI/DI seams, FrontendShadowSandbox e Oracle Doc Policy."""

from __future__ import annotations

import asyncio  # noqa: F401
import json
import os
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from tests.fakes.sovereign_fakes import FakeWorkspaceBuilder

pytestmark = [pytest.mark.fast, pytest.mark.grid_g4]


def _setup_loopback_env(tmp_path: Path) -> tuple[Path, Path]:
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub")
    hooks_dir = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_dir.mkdir(parents=True, exist_ok=True)
    return repo, hooks_dir


def test_ws6b_hmac_grant_load_tamper_ttl_and_temp_gc(tmp_path: Path) -> None:
    """Verifica ciclo grant/load/tamper/TTL/revoke sessione browser loopback e compatibilita temp_gc."""
    from _internal.nk_hook_gate import browser_loopback_state as bls
    from _internal.nk_session_bootstrap import temp_gc as tg

    repo, hooks_dir = _setup_loopback_env(tmp_path)
    sess = bls.grant_browser_loopback_session(repo, "cid_ws6b_1", [18001, 18000], ttl_sec=999.0, lease_id="l1", now=1000.0)
    assert sess["ttl_sec"] == bls.BROWSER_LOOPBACK_TTL_SEC == 600.0
    assert sess["expires_at"] == 1600.0 and sess["allowed_ports"] == [18000, 18001]
    assert bls.load_browser_loopback_session(repo, "cid_ws6b_1", now=1599.0) is not None
    assert bls.load_browser_loopback_session(repo, "cid_ws6b_1", now=1600.0) is None
    assert bls.load_browser_loopback_session(repo, "cid_ws6b_1", now=900.0) is None

    s_file = next(hooks_dir.glob("browser_loopback_*_cid_ws6b_1.json"))
    raw = json.loads(s_file.read_text(encoding="utf-8"))
    s_file.write_text(json.dumps({**raw, "allowed_ports": [18002]}), encoding="utf-8")
    assert bls.load_browser_loopback_session(repo, "cid_ws6b_1", now=1005.0) is None
    assert bls.revoke_browser_loopback_session(repo, "cid_ws6b_1") is True
    assert bls.revoke_browser_loopback_session(repo, "cid_ws6b_1") is False

    now = time.time()
    valid_p = hooks_dir / "browser_loopback_valid.json"
    exp_p = hooks_dir / "browser_loopback_expired.json"
    valid_p.write_text(json.dumps({"expires_at": now + 300.0}), encoding="utf-8")
    exp_p.write_text(json.dumps({"expires_at": now - 10.0}), encoding="utf-8")
    tg._gc_hooks_dir(hooks_dir, now, now - 3600.0, 24.0, 32)
    assert valid_p.is_file() and not exp_p.exists()


def test_ws6b_loopback_url_redteam_allow_and_deny_matrix(tmp_path: Path) -> None:
    """Verifica matrice red-team URL/porte per validate_loopback_url e reject parametri grant non validi."""
    from _internal.nk_hook_gate import browser_loopback_state as bls

    repo, _ = _setup_loopback_env(tmp_path)
    assert bls.is_allowed_loopback_url("http://127.0.0.1:18000/app", allowed_ports=(18000, 18001)) is True
    assert bls.is_allowed_loopback_url("http://localhost:18001/login?x=1", allowed_ports=(18000, 18001)) is True
    assert bls.validate_loopback_url("http://127.0.0.1:18002/", allowed_ports=(18000,)) == (False, "port_not_allowed")

    for bad_u in ("http://127.0.0.1:5387/", "http://localhost:9222/json", "http://127.0.0.1:9229/", "http://127.0.0.1:5432/"):
        assert bls.is_allowed_loopback_url(bad_u, allowed_ports=(18000,)) is False, bad_u
    for bad_u in (
        "file:///C:/secrets.txt", "chrome://settings", "chrome-extension://abc/x.html",
        "devtools://devtools/", "javascript:alert(1)", "data:text/html,<script>",
    ):
        assert bls.is_allowed_loopback_url(bad_u, allowed_ports=(18000,)) is False, bad_u
    with pytest.raises(ValueError):
        bls.grant_browser_loopback_session(repo, "default_cid", [18000])
    with pytest.raises(ValueError):
        bls.grant_browser_loopback_session(repo, "cid_bad_p", [5387])


def test_ws6b_loopback_url_redteam_host_and_ip_bypasses() -> None:
    """Verifica blocco red-team di host spoofing, IPv6, userinfo, ottali/hex, metadata ed escape URL."""
    from _internal.nk_hook_gate import browser_loopback_state as bls

    for bad_u in (
        "https://127.0.0.1:18000/", "http://[::1]:18000/", "http://user@127.0.0.1:18000/",
        "http://127.0.0.1.evil.com:18000/", "http://localhost.evil.com:18000/", "http://sub.localhost:18000/",
    ):
        assert bls.is_allowed_loopback_url(bad_u, allowed_ports=(18000,)) is False, bad_u
    for bad_u in (
        "http://127.1:18000/", "http://0177.0.0.1:18000/", "http://0x7f000001:18000/",
        "http://169.254.169.254:18000/", "http://example.com:18000/", "http://127.0.0.1/",
    ):
        assert bls.is_allowed_loopback_url(bad_u, allowed_ports=(18000,)) is False, bad_u
    assert bls.is_allowed_loopback_url("http://127.0.0.1:18000\\evil", allowed_ports=(18000,)) is False
    assert bls.is_allowed_loopback_url("http://127.0.0.1:18000/\n", allowed_ports=(18000,)) is False


def test_ws6b_browser_mcp_gate_sessions_ro_and_nav(tmp_path: Path) -> None:
    """Verifica gate MCP browser (RO, nav, interactive, denied) con e senza sessione HMAC attiva."""
    from _internal.nk_hook_gate import browser_loopback_state as bls
    from _internal.nk_hook_gate import orchestration_gate as og

    repo, _ = _setup_loopback_env(tmp_path)
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {}}, repo) == {}
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"url": "http://localhost:5387/"}}, repo)["decision"] == "deny"
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": "file:///C:/secrets.txt"}}, repo)["decision"] == "deny"
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "navigate_page", "Arguments": {"url": "http://127.0.0.1:18000/"}}, repo, conv_id="cid_mcp")["decision"] == "deny"
    assert og._classify_mcp_tool_call({"ServerName": "puppeteer", "ToolName": "puppeteer_click", "Arguments": {}}, repo, conv_id="cid_mcp")["decision"] == "deny"

    bls.grant_browser_loopback_session(repo, "cid_mcp", [18000])
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "navigate_page", "Arguments": {"url": "http://127.0.0.1:18000/ok"}}, repo, conv_id="cid_mcp") == {}
    assert og._classify_mcp_tool_call({"ServerName": "puppeteer", "ToolName": "puppeteer_navigate", "Arguments": {"url": "http://127.0.0.1:18000/p"}}, repo, conv_id="cid_mcp") == {}
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "new_page", "Arguments": {"url": "http://127.0.0.1:19999/"}}, repo, conv_id="cid_mcp")["decision"] == "deny"
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "navigate_page", "Arguments": {}}, repo, conv_id="cid_mcp")["decision"] == "deny"
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "click", "Arguments": {"uid": "btn1"}}, repo, conv_id="cid_mcp") == {}
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "evaluate_script", "Arguments": {}}, repo, conv_id="cid_mcp")["decision"] == "deny"


def test_ws6b_native_browser_tools_hooks_json_and_leaf_block(tmp_path: Path) -> None:
    """Verifica browser_subagent/open_browser_url su write_gate, leaf block e hooks.json 2-matcher."""
    from _internal.nk_hook_gate import browser_loopback_state as bls
    from _internal.nk_hook_gate import write_gate as wg

    repo, _ = _setup_loopback_env(tmp_path)
    hooks_json = Path(__file__).resolve().parents[1] / ".agents" / "plugins" / "nk-gate" / "hooks.json"
    hooks_cfg = json.loads(hooks_json.read_text(encoding="utf-8"))["nk-gate"]
    ptu = hooks_cfg["PreToolUse"]
    assert len(ptu) == 1
    assert "browser_subagent|open_browser_url" in ptu[0]["matcher"]
    assert any(h.get("matcher") == "invoke_subagent|swarm" for h in hooks_cfg.get("PostToolUse", ()))

    assert wg.evaluate_pre_tool_use({"tool_name": "open_browser_url", "tool_input": {"Url": "http://127.0.0.1:18000/"}}, repo, conv_id="cid_nat")["decision"] == "deny"
    bls.grant_browser_loopback_session(repo, "cid_nat", [18000])
    assert wg.evaluate_pre_tool_use({"tool_name": "open_browser_url", "tool_input": {"Url": "http://127.0.0.1:18000/home"}}, repo, conv_id="cid_nat") == {"decision": "allow"}
    assert wg.evaluate_pre_tool_use({"tool_name": "open_browser_url", "tool_input": {}}, repo, conv_id="cid_nat")["decision"] == "deny"
    assert wg.evaluate_pre_tool_use({"tool_name": "browser_subagent", "tool_input": {"Task": "Check http://127.0.0.1:18000/ui"}}, repo, conv_id="cid_nat") == {"decision": "allow"}
    assert wg.evaluate_pre_tool_use({"tool_name": "browser_subagent", "tool_input": {"Task": "Open https://evil.com/x"}}, repo, conv_id="cid_nat")["decision"] == "deny"
    assert wg.evaluate_pre_tool_use({"tool_name": "browser_subagent", "is_subagent": True, "tool_input": {"Task": "Check http://127.0.0.1:18000/ui"}}, repo, conv_id="cid_nat")["decision"] == "deny"


def test_ws6b_cli_browser_loopback_grant_status_revoke(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verifica CLI browser-loopback (grant richiede human grant + lease porta, status, revoke) con env DI."""
    from _internal.nk_common import lane_leases as ll
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_hook_gate import cli_dispatch as cd, pregate_fast as pf

    repo, _ = _setup_loopback_env(tmp_path)
    cid = "cid_cli_bl"
    lid = f"l_cli_{os.getpid()}"
    grant_args = pf._parse_hook_cli_args(["browser-loopback", "--project-root", str(repo), "--action", "grant", "--ports", "18500", "--ttl-sec", "120", "--lease-id", lid])
    assert cd.dispatch_hook_cli(grant_args, env={"NK_CONVERSATION_ID": cid}) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "HUMAN_SESSION_GRANT_REQUIRED"

    sgs.issue_session_grant(repo, cid, "a" * 64, "b" * 64)
    assert cd.dispatch_hook_cli(grant_args, env={"NK_CONVERSATION_ID": cid}) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "PORT_LEASE_OWNERSHIP_DENIED"

    ll.register_runtime_lease(repo, lane_id="fe_cli", conversation_id=cid, ports=(18500,), lease_id=lid)
    try:
        assert cd.dispatch_hook_cli(grant_args, env={"NK_CONVERSATION_ID": cid}) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "GRANTED"
    finally:
        ll.release_runtime_lease(lid)

    st_args = pf._parse_hook_cli_args(["browser-loopback", "--project-root", str(repo), "--action", "status"])
    assert cd.dispatch_hook_cli(st_args, env={"NK_CONVERSATION_ID": cid}) == 0
    assert json.loads(capsys.readouterr().out)["active"] is True
    rv_args = pf._parse_hook_cli_args(["browser-loopback", "--project-root", str(repo), "--action", "revoke"])
    assert cd.dispatch_hook_cli(rv_args, env={"NK_CONVERSATION_ID": cid}) == 0
    assert json.loads(capsys.readouterr().out)["revoked"] is True


def test_ws6b_pregate_di_seams_and_constants_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verifica stdin_text=/env= DI seams su pregate_fast/cli_dispatch e flag --duration-ceiling-s."""
    from _internal.nk_hook_gate import cli_dispatch as cd, constants as hc, pregate_fast as pf

    hub_real = Path(__file__).resolve().parents[1]
    ro_args = pf._parse_hook_cli_args(["write-gate", "--event", "PreToolUse", "--native-contract", "--ro-only", "--project-root", str(hub_real)])
    stdin_hub = json.dumps({"tool_name": "read_file", "tool_input": {"path": str(hub_real / "README.md")}})
    assert pf._pregate_cli_eligible(ro_args, env={}) is True
    assert pf._pregate_cli_eligible(ro_args, env={"NK_HOOK_DEBUG": "1"}) is False
    assert pf._try_pregate_ro_allow(ro_args, stdin_text=stdin_hub, env={"NK_HOOK_DEBUG": "1"}) is None
    if not pf._pregate_has_sensitive_text(str(hub_real), env={}):
        assert pf._try_pregate_ro_allow(ro_args, stdin_text=stdin_hub, env={}) == 0
        assert json.loads(capsys.readouterr().out) == {"decision": "allow"}

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_di")
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    stdin_ok = json.dumps({"tool_name": "read_file", "tool_input": {"path": str(repo / "README.md")}})
    wg_args = pf._parse_hook_cli_args(["write-gate", "--event", "PreToolUse", "--native-contract", "--project-root", str(repo)])
    assert cd.dispatch_hook_cli(wg_args, stdin_text=stdin_ok, env={"NK_CONVERSATION_ID": "cid_di"}) == 0
    assert json.loads(capsys.readouterr().out) == {"decision": "allow"}
    assert "--duration-ceiling-s" in hc._QBM_READONLY_FLAGS
    assert "--duration-ceiling-s" in hc._QBM_VALUE_FLAGS


def test_ws6b_frontend_shadow_sandbox_loopback_lifecycle(tmp_path: Path) -> None:
    """Verifica grant/revoke automatico sessione browser loopback e DI reparse_check in FrontendShadowSandbox."""
    from _internal.dast_sandbox_runner import staging_overlay as so
    from _internal.nk_hook_gate import browser_loopback_state as bls

    repo, _ = _setup_loopback_env(tmp_path)
    (repo / "package.json").write_text('{"name":"demo","scripts":{"test":"echo ok"}}', encoding="utf-8")
    reg_p = tmp_path / "fe_leases.json"
    with so.FrontendShadowSandbox(repo, lane_id="fe_ws6b", conversation_id="cid_fe_ws6b", lease_registry_path=reg_p, reparse_check=lambda _p: False) as sb:
        sess = bls.load_browser_loopback_session(repo, "cid_fe_ws6b")
        assert sess is not None
        assert sess["allowed_ports"] == sorted([sb.fe_port, sb.be_port])
        assert sess["lease_id"] == sb.lease_id
    assert bls.load_browser_loopback_session(repo, "cid_fe_ws6b") is None

    stg = repo / ".staging"
    stg.mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="junction"):
        so._assert_staging_not_reparse(stg, reparse_check=lambda _p: True)


def test_ws6b_oracle_policy_and_lock_refreeze_pruning(tmp_path: Path) -> None:
    """Verifica oracle_policy (esclusione 4 Pentad, lock indice/moduli/configs) e pruning stale al refreeze."""
    from _internal.nk_common import oracle_policy as op
    from _internal.nk_transcript_tools import oracle_and_grounding as og
    from _internal.win32_2pc_engine import lock_refreeze as lr

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_op")
    for p in ("nk_genome/modules/DOM-01.md", "nk_genome/configs/saturation_thresholds.json", "nk_genome/configs/tensor_rsi/p.json"):
        (repo / p).parent.mkdir(parents=True, exist_ok=True)
        (repo / p).write_text("x\n", encoding="utf-8")
    (repo / "nk_genome" / "00_GENOME_INDEX.md").write_text("# Index\n", encoding="utf-8")
    for doc in ("concept_map.md", "idea_canvas.md", "implementation_plan.md", "structural_tree.md", "PATCH_NOTES.md"):
        (repo / "nk_genome" / doc).write_text("# Excluded\n", encoding="utf-8")
        assert op.is_genome_oracle_locked_rel(f"nk_genome/{doc}") is False
        assert op.is_excluded_oracle_genome_key(f"../nk_genome/{doc}") is True
    assert op.is_genome_oracle_locked_rel("nk_genome/00_GENOME_INDEX.md") is True
    assert op.is_genome_oracle_locked_rel("nk_genome/modules/DOM-01.md") is True
    assert op.is_excluded_oracle_genome_key("../nk_genome/modules/DOM-01.md") is False

    (repo / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    fmap = og._hash_target_files(repo / "tests")
    assert "../nk_genome/00_GENOME_INDEX.md" in fmap and "../nk_genome/modules/DOM-01.md" in fmap
    assert "../nk_genome/configs/saturation_thresholds.json" in fmap
    assert not any(k.endswith(("concept_map.md", "idea_canvas.md", "implementation_plan.md", "structural_tree.md")) for k in fmap)

    lock_p = repo / "nk_tracking" / "oracle_lock.json"
    stale_map: Dict[str, Any] = {**fmap, "../nk_genome/concept_map.md": "0" * 64, "../nk_genome/structural_tree.md": "1" * 64}
    lock_p.write_text(json.dumps({"version": 1, "target_dir": "tests", "files": stale_map}), encoding="utf-8")
    lr._apply_single_lock_refreeze(repo, "oracle_lock.json", lock_p, ["tests/test_a.py"], [])
    refrozen_files = json.loads(lock_p.read_text(encoding="utf-8"))["files"]
    assert "../nk_genome/concept_map.md" not in refrozen_files
    assert "../nk_genome/structural_tree.md" not in refrozen_files
    assert "../nk_genome/00_GENOME_INDEX.md" in refrozen_files


def test_ws6b_bare_host_exclusions_and_ro_mcp_session_req(tmp_path: Path) -> None:
    """Verifica _EMBEDDED_BARE_HOST_RE (evil.com/10.0.0.1 bloccati vs .py/.ts/.json/.md) e RO MCP URL richiede sessione."""
    from _internal.nk_hook_gate import browser_loopback_state as bls, orchestration_gate as og

    repo, _ = _setup_loopback_env(tmp_path)
    for host in ("evil.com", "10.0.0.1", "api.evil.com:8080"):
        assert bls._EMBEDDED_BARE_HOST_RE.search(f"visit {host}/p") is not None
    for ext in ("app.py", "ui.ts", "pkg.json", "README.md"):
        assert bls._EMBEDDED_BARE_HOST_RE.search(f"read {ext}") is None

    ro_url_call = {"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"url": "http://127.0.0.1:18000/"}}
    den = og._classify_mcp_tool_call(ro_url_call, repo, conv_id="cid_ro_req")
    assert den["decision"] == "deny" and den["reason_code"] == "BROWSER_LOOPBACK_SESSION_REQUIRED"
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"note": "evil.com"}}, repo, conv_id="cid_ro_req")["decision"] == "deny"
    assert og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"note": "main.py pkg.json"}}, repo, conv_id="cid_ro_req") == {}

    bls.grant_browser_loopback_session(repo, "cid_ro_req", [18000])
    assert og._classify_mcp_tool_call(ro_url_call, repo, conv_id="cid_ro_req") == {}


def test_ws6b_sandbox_fs_port_range_forbidden_and_userinfo() -> None:
    """Verifica sandbox_fs porte >=1024, blocco FORBIDDEN_LOOPBACK_PORTS e blocco @127.0.0.1."""
    from _internal.dast_sandbox_runner import sandbox_fs as sf

    for bad_port in (80, 1023, 5387, 9222, 5432, True):
        assert sf.is_loopback_pinned_url("http://127.0.0.1:18000/", bad_port) is False  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            sf.build_playwright_c6_launch_config(bad_port, conv_id="cid_sf", grant={"valid": True}, port_lease_ok=True)  # type: ignore[arg-type]

    assert sf.is_loopback_pinned_url("http://127.0.0.1:18000/app", 18000) is True
    assert sf.is_loopback_pinned_url("http://user@127.0.0.1:18000/app", 18000) is False
    cfg = sf.build_playwright_c6_launch_config(18000, conv_id="cid_sf", grant={"valid": True}, port_lease_ok=True)
    assert cfg["allowed_origin"] == "http://127.0.0.1:18000"
