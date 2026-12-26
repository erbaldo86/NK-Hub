# [ROLE]: Zero-Mock branch tests for browser loopback, MCP sovereign, and orch_tree state.
"""Zero-Mock unit and branch tests for browser loopback, MCP sovereign, and orch_tree state."""

from __future__ import annotations

import json
import sys
import time
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> None:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_scripts_path()

from _internal.nk_common.lane_registry import register_lane
from _internal.nk_hook_gate import browser_loopback_state as bls
from _internal.nk_hook_gate import browser_loopback_url as blu
from _internal.nk_hook_gate import mcp_sovereign_helpers as msh
from _internal.nk_hook_gate import orch_tree_state as ots


@pytest.mark.parametrize(
    ("raw_url", "allowed_ports", "exp_ok", "exp_code"),
    [
        ("http://127.0.0.1:5173/app", None, True, "ok"),
        ("http://localhost:3000/page?q=1", [3000, 5173], True, "ok"),
        ("http://localhost:3001/", [3000], False, "port_not_allowed"),
        ("https://127.0.0.1:5173/", None, False, "scheme_not_http"),
        ("http://example.com:8080/", None, False, "host_not_loopback"),
        ("http://127.0.0.1/", None, False, "explicit_port_required"),
        ("http://127.0.0.1:08080/", None, False, "explicit_port_required"),
        ("http://127.0.0.1:80/", None, False, "port_out_of_range"),
        ("http://127.0.0.1:9222/", None, False, "port_forbidden"),
        ("http://user:pw@127.0.0.1:5173/", None, False, "userinfo_forbidden"),
        ("http://[::1]:5173/", None, False, "ipv6_forbidden"),
        ("http://127.0.0.1:5173\\a", None, False, "backslash_forbidden"),
        ("http://127.0.0.1:5173/\n", None, False, "control_char_forbidden"),
        ("   ", None, False, "empty_url"),
    ],
)
def test_browser_loopback_validate_url_matrix(
    raw_url: str, allowed_ports: list[int] | None, exp_ok: bool, exp_code: str
) -> None:
    assert blu.validate_loopback_url(raw_url, allowed_ports=allowed_ports) == (exp_ok, exp_code)
    assert blu.is_allowed_loopback_url(raw_url, allowed_ports=allowed_ports) is exp_ok


def test_browser_loopback_ports_and_ttl_validation() -> None:
    assert blu._validate_ports([5173, 3000, 5173]) == [3000, 5173]
    for bad_ports in ("3000", [True], [80], [9222], []):
        with pytest.raises(ValueError):
            blu._validate_ports(bad_ports)  # type: ignore[arg-type]

    assert blu._validate_grant_ttl(120) == 120.0
    assert blu._validate_grant_ttl(9999) == blu.BROWSER_LOOPBACK_TTL_SEC
    for bad_ttl in (True, "bad", -1.0, float("inf")):
        with pytest.raises(ValueError):
            blu._validate_grant_ttl(bad_ttl)

    assert blu._parse_cli_ports("3000, 5173; 8080") == [3000, 5173, 8080]
    for bad_cli in ("", "abc"):
        with pytest.raises(ValueError):
            blu._parse_cli_ports(bad_cli)
    assert blu._parse_cli_ttl("") == blu.BROWSER_LOOPBACK_TTL_SEC
    assert blu._parse_cli_ttl("45") == 45.0


def test_browser_loopback_recursive_url_extract_and_ro_classification() -> None:
    explicit, embedded = blu._extract_all_urls(
        {
            "target_url": "http://127.0.0.1:5173/",
            "task": "Visit https://evil.test/x and localhost:3000/home plus file.py",
            "nested": [{"note": "javascript:alert(1)"}],
        },
        include_task_text=True,
    )
    assert explicit == ["http://127.0.0.1:5173/"]
    assert "https://evil.test/x" in embedded
    assert "localhost:3000" in embedded
    assert any("javascript:" in u for u in embedded)
    assert blu._validate_url_list(["http://127.0.0.1:5173/"], [5173], "nav") is None
    assert blu._validate_url_list(["https://evil.test/x"], [5173], "nav")["reason_code"] == (
        "BROWSER_URL_DENIED"
    )
    assert blu._is_ro_browser_mcp("take_screenshot") is True
    assert blu._is_ro_browser_mcp("performance_start_trace") is True
    assert blu._is_ro_browser_mcp("click") is False


def test_browser_loopback_state_grant_load_revoke_and_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks"))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "sg.key"))
    repo = tmp_path / "repo"
    repo.mkdir()
    now = time.time()

    sess = bls.grant_browser_loopback_session(repo, "cid_ok", [5173], ttl_sec=120.0, now=now)
    assert sess["allowed_ports"] == [5173]
    loaded = bls.load_browser_loopback_session(repo, "cid_ok", now=now + 5.0)
    assert loaded is not None and loaded["allowed_ports"] == [5173]
    assert bls.load_browser_loopback_session(repo, "cid_ok", now=now + 200.0) is None
    assert bls.load_browser_loopback_session(repo, "default_bad", now=now) is None

    # Gate checks: MCP & native tools
    assert bls.check_browser_mcp_gate("other", "click", {}, repo, "cid_ok") is None
    assert (
        bls.check_browser_mcp_gate("puppeteer", "evaluate_script", {}, repo, "cid_ok")[
            "reason_code"
        ]
        == "BROWSER_MCP_TOOL_DENIED"
    )
    assert bls.check_browser_mcp_gate("puppeteer", "take_screenshot", {}, repo, "cid_ok") == {}
    assert (
        bls.check_browser_mcp_gate(
            "puppeteer", "navigate_page", {"url": "http://127.0.0.1:5173/"}, repo, "cid_ok"
        )
        == {}
    )
    assert (
        bls.check_browser_mcp_gate("puppeteer", "navigate_page", {}, repo, "cid_ok")["reason_code"]
        == "BROWSER_URL_MISSING"
    )
    assert (
        bls.check_browser_tool_gate(
            "open_browser_url", {"url": "http://127.0.0.1:5173/"}, repo, "cid_ok"
        )
        == {}
    )
    assert (
        bls.check_browser_tool_gate("open_browser_url", {}, repo, "cid_ok")["reason_code"]
        == "BROWSER_URL_MISSING"
    )
    assert bls.revoke_browser_loopback_session(repo, "cid_ok") is True
    assert bls.revoke_browser_loopback_session(repo, "cid_ok") is False


def test_browser_loopback_cli_status_revoke_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks"))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "sg.key"))
    repo = tmp_path / "repo"
    repo.mkdir()

    bad_cid = types.SimpleNamespace(conversation_id="default_x", action="status")
    assert bls.handle_browser_loopback_cli(bad_cid, repo) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "INVALID_CONV_ID"

    st_args = types.SimpleNamespace(conversation_id="cid_cli", action="status")
    assert bls.handle_browser_loopback_cli(st_args, repo) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "INACTIVE"

    rev_args = types.SimpleNamespace(conversation_id="cid_cli", action="revoke")
    assert bls.handle_browser_loopback_cli(rev_args, repo) == 0
    assert json.loads(capsys.readouterr().out)["revoked"] is False

    grant_bad = types.SimpleNamespace(
        conversation_id="cid_cli", action="grant", ports="bad", ttl_sec=""
    )
    assert bls.handle_browser_loopback_cli(grant_bad, repo) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "INVALID_ARGUMENTS"

    grant_no_sg = types.SimpleNamespace(
        conversation_id="cid_cli", action="grant", ports="5173", ttl_sec="60"
    )
    assert bls.handle_browser_loopback_cli(grant_no_sg, repo) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "HUMAN_SESSION_GRANT_REQUIRED"

    unknown_act = types.SimpleNamespace(conversation_id="cid_cli", action="nope")
    assert bls.handle_browser_loopback_cli(unknown_act, repo) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "INVALID_ACTION"


def test_mcp_sovereign_path_extract_and_classification() -> None:
    assert msh._is_mcp_path_key("targetFilePath") is True
    assert msh._is_mcp_path_key("profile") is False
    assert msh._looks_like_mcp_repo_or_fs_path("scripts/a.py") is True
    assert msh._looks_like_mcp_repo_or_fs_path("plain_text") is False

    paths = msh._extract_mcp_candidate_paths(
        {
            "filePath": "C:/repo/scripts/a.py",
            "url": "https://example.com/a",
            "uri": "file:///C:/repo/x.txt",
            "items": ["nk_tracking/oracle_lock.json", "harmless"],
        }
    )
    assert "C:/repo/scripts/a.py" in paths
    assert "C:/repo/x.txt" in paths
    assert "nk_tracking/oracle_lock.json" in paths
    assert "https://example.com/a" not in paths

    assert msh._is_mcp_gov_or_tensor_target("checkpoint_1.json", ["nk_tracking"]) is True
    assert msh._is_mcp_gov_or_tensor_target("x.json", ["nk_tracking", "tensor_sessions"]) is True
    assert msh._is_mcp_gov_or_tensor_target("readme.md", ["docs"]) is False

    assert msh._resolve_eager_mcp_names("", "", "mcp_tavily-mcp_tavily_search") == (
        "tavily-mcp",
        "tavily_search",
    )
    assert msh._resolve_eager_mcp_names("", "", "mcp_custom_do_thing") == ("custom", "do_thing")
    assert msh._extract_mcp_server_and_tool(
        {"ServerName": "srv", "ToolName": "tool"}, "fallback"
    ) == ("srv", "tool")


def test_mcp_sovereign_readonly_and_args_parsing() -> None:
    assert msh._is_readonly_mcp_allowed("tavily-mcp", "tavily_search") is True
    assert msh._is_readonly_mcp_allowed("developer-knowledge", "search_documents") is True
    assert msh._is_readonly_mcp_allowed("sentry", "list_issues") is True
    assert msh._is_readonly_mcp_allowed("puppeteer", "take_screenshot") is True
    assert msh._is_readonly_mcp_allowed("puppeteer", "evaluate_script") is False
    assert msh._is_readonly_mcp_allowed("firebase", "firebase_get_project") is True
    assert msh._is_mutating_mcp_tool("click") is True
    assert msh._is_mutating_mcp_tool("take_screenshot") is False

    assert msh._parse_raw_mcp_str_args('{"a": 1}') == {"a": 1}
    assert msh._parse_raw_mcp_str_args("{broken") == {"_raw": "{broken"}
    assert msh._parse_raw_mcp_str_args("plain") == {"_raw": "plain"}
    assert msh._parse_raw_mcp_str_args("   ") == {}
    assert msh._extract_raw_mcp_args({"arguments": '{"k": 2}'}, "call_mcp_tool") == {"k": 2}
    assert msh._extract_raw_mcp_args({"ServerName": "s"}, "list_resources") == {"ServerName": "s"}


def test_mcp_sovereign_lane_and_conv_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par"))
    repo = tmp_path / "repo"
    repo.mkdir()
    register_lane(repo, "lane_one", owner_cid="cid_owner")

    # Conversation ID conflict
    den_cid = msh._check_sovereign_lane_and_conv(
        {"conversation_id": "c1", "conv_id": "c2"}, "nk_lane_ops", repo, "c1"
    )
    assert den_cid is not None and den_cid["reason_code"] == "CONVERSATION_ID_MISMATCH"

    # Force forbidden and lane_id mismatch
    den_force = msh._check_sovereign_lane_and_conv(
        {"force": True, "lane_id": "lane_one"}, "nk_lane_ops", repo, "cid_owner"
    )
    assert den_force is not None and den_force["reason_code"] == "LANE_FORCE_FORBIDDEN"
    den_lm = msh._check_sovereign_lane_and_conv(
        {"lane_id": "l1", "input": {"lane_id": "l2"}}, "nk_lane_ops", repo, "cid_owner"
    )
    assert den_lm is not None and den_lm["reason_code"] == "LANE_ID_MISMATCH"

    # Preauthorized register / claim
    assert (
        msh._check_sovereign_lane_and_conv(
            {"action": "register", "lane_id": "lane_new", "owner_cid": "cid_owner"},
            "nk_lane_ops",
            repo,
            "cid_owner",
        )
        is None
    )
    den_reg = msh._check_sovereign_lane_and_conv(
        {"action": "register", "lane_id": "lane_new", "owner_cid": "cid_other"},
        "nk_lane_ops",
        repo,
        "cid_owner",
    )
    assert den_reg is not None and den_reg["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert (
        msh._check_sovereign_lane_and_conv(
            {"action": "claim", "lane_id": "lane_one", "child_cid": "cid_child"},
            "nk_lane_ops",
            repo,
            "cid_child",
        )
        is None
    )
    # Verified lane ownership passes for owner, denied for intruder
    assert (
        msh._check_sovereign_lane_and_conv(
            {"lane_id": "lane_one"}, "nk_verify_nvme", repo, "cid_owner"
        )
        is None
    )
    den_own = msh._check_sovereign_lane_and_conv(
        {"lane_id": "lane_one"}, "nk_verify_nvme", repo, "cid_intruder"
    )
    assert den_own is not None and den_own["reason_code"] == "LANE_OWNERSHIP_DENIED"


def test_orch_tree_state_lifecycle_and_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks"))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "sg.key"))
    monkeypatch.setenv("NK_ORCH_TREE_TTL_SEC", "600")
    repo = tmp_path / "repo"
    repo.mkdir()

    assert ots._resolve_orch_ttl_sec() == 600.0
    assert ots.load_orch_tree_state(repo)["active_mode"] == "NONE"

    ok, code, st = ots.try_acquire_orch_mode(
        repo, target_mode="R3_SWARM", owner_cid="cid_coord", swarm_delta=2, max_swarm_workers=3
    )
    assert (ok, code, st["active_mode"], st["active_swarm_workers"]) == (True, "", "R3_SWARM", 2)

    ok_cap, code_cap, _ = ots.try_acquire_orch_mode(
        repo, target_mode="R3_SWARM", owner_cid="cid_coord", swarm_delta=2, max_swarm_workers=3
    )
    assert (ok_cap, code_cap) == (False, "SWARM_ACTIVE_CAP_EXCEEDED")

    ok_conf, code_conf, _ = ots.try_acquire_orch_mode(
        repo, target_mode="R4_TEAMWORK", owner_cid="cid_coord"
    )
    assert (ok_conf, code_conf) == (False, "ORCH_REGIME_CONFLICT")

    dec1 = ots.decrement_swarm_worker(repo, owner_cid="cid_coord")
    assert dec1["active_swarm_workers"] == 1
    dec2 = ots.decrement_swarm_worker(repo, owner_cid="cid_coord")
    assert dec2["active_mode"] == "NONE"


def test_orch_tree_teamwork_binding_fastguard_and_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    hooks_dir = tmp_path / "hooks"
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "sg.key"))
    repo = tmp_path / "repo"
    repo.mkdir()

    ok, _, _ = ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="parent_1")
    assert ok is True
    assert ots.try_bind_teamwork_child(repo, "child_1", "wrong_parent") is False
    assert ots.try_bind_teamwork_child(repo, "child_1", "parent_1") is True
    assert ots.try_bind_teamwork_child(repo, "child_2", "parent_1") is False
    assert ots.is_verified_teamwork_parent(repo, "child_1", "parent_1") is True
    assert ots.is_verified_teamwork_parent(repo, "child_1", "child_1") is False

    rel = ots.release_orch_tree_mode(repo, expected_mode="R4_TEAMWORK", owner_cid="parent_1")
    assert rel["active_mode"] == "NONE"

    # Fastguard zones and execution lanes
    (hooks_dir / "fastguard_cid_z3.json").write_text(
        json.dumps({"is_z3": True, "active_execution_lane": "FAST_LOCAL"}), encoding="utf-8"
    )
    (hooks_dir / "fastguard_cid_z2.json").write_text(
        json.dumps({"compaction_epoch": 2, "z2_pre_epoch": 2}), encoding="utf-8"
    )
    assert ots.is_z3_active("cid_z3") is True
    assert ots.is_z2_or_z3_active("cid_z2") is True
    assert ots.get_fastguard_zone("cid_missing") == "Z0"
    assert ots.get_active_execution_lane(hooks_dir, "cid_z3", repo) == "FAST_LOCAL"
    assert ots.get_active_execution_lane(hooks_dir, "cid_missing", repo) == "ORCHESTRATED"
