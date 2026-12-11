# -*- coding: utf-8 -*-
"""Test L1 veloci per Wave 3 Track C (C-094): Boundary Security (S-ADR-04), Browser C6 (S-ADR-05) e Host Adapter (S-ADR-08)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Tuple

import pytest


@pytest.mark.fast
def test_w3c_repo_role_and_external_boundary_tiers(tmp_path: Path) -> None:
    """[C-094] Verifica RepoRole (ONLINE > HUB > EXT), external TIER_A/B/C e guard tsconfig.json."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    online_r = tmp_path / "NK Proget" / "Online" / "Rel1"
    hub_r = tmp_path / "hub_ws"
    ext_r = tmp_path / "NK Proget" / "Locale" / "MySaas"
    (online_r / "src_app").mkdir(parents=True)
    (hub_r / ".agents" / "skills").mkdir(parents=True)
    (hub_r / "scripts").mkdir(parents=True)
    (hub_r / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
    (ext_r / "src" / "auth").mkdir(parents=True)
    (ext_r / "tsconfig.json").write_text('{"compilerOptions":{"strict":true},"extends":"./base.json"}', encoding="utf-8")
    assert (tc.classify_repo_role(online_r), tc.classify_repo_role(hub_r), tc.classify_repo_role(ext_r)) == ("ONLINE_READONLY", "HUB_SOVEREIGN", "EXTERNAL_APP")
    assert tc.classify_staging_tier(online_r, ["src_app/a.py"])["effective_tier"] == "TIER_REDLINE"
    ta = tc.classify_staging_tier(ext_r, ["src/app.tsx", "components/Btn.tsx", "active.json", "tsconfig.json"])
    tb = tc.classify_staging_tier(ext_r, ["tests/test_app.py", "src/Btn.test.tsx"])
    tc_bad = tc.classify_staging_tier(ext_r, ["package.json", "next.config.mjs", "tests/conftest.py", "src/auth/login.ts", "src/middleware.ts", "Dockerfile", ".env.local"])
    (ext_r / "tsconfig.json").write_text('{"compilerOptions":{"plugins":[{"name":"evil"}]}}', encoding="utf-8")
    ts_plug = tc.classify_staging_tier(ext_r, ["tsconfig.json"])
    (ext_r / "tsconfig.json").write_text('{"extends":"../outside.json"}', encoding="utf-8")
    ts_ext = tc.classify_staging_tier(ext_r, ["tsconfig.json"])
    assert (ta["effective_tier"], tb["effective_tier"], tc_bad["effective_tier"], len(tc_bad["tier_c_paths"])) == ("TIER_A", "TIER_B", "TIER_C", 7)
    assert (ts_plug["effective_tier"], ts_ext["effective_tier"]) == ("TIER_C", "TIER_C")


@pytest.mark.fast
def test_w3c_tier_b_auto_ext_grant_broker_and_git_push(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-094] Verifica limiti TIER_B_AUTO_EXT (<=900s, <=3 promo), blocco Hub/TIER_C e D8/D9 git_push."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import execute_nk_git_push, token_broker as tb

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    key_p = tmp_path / "sgs.key"
    hub_r, ext_r = tmp_path / "hub_b", tmp_path / "NK Proget" / "Locale" / "ExtApp"
    (hub_r / ".agents" / "skills").mkdir(parents=True)
    (hub_r / "scripts").mkdir(parents=True)
    (hub_r / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
    (ext_r / "src").mkdir(parents=True)
    gr = sgs.issue_session_grant(ext_r, "cid_ext_1", "a" * 64, "b" * 64, ttl_sec=900, max_promotions=3, key_path=key_p, allowed_tier="TIER_B_AUTO_EXT")
    ver = sgs.verify_session_grant(ext_r, "cid_ext_1", key_path=key_p)
    assert (gr["allowed_tier"], gr["ttl_sec"], gr["max_promotions"], ver["valid"]) == ("TIER_B_AUTO_EXT", 900, 3, True)
    with pytest.raises(ValueError, match="ttl_sec"):
        sgs.issue_session_grant(ext_r, "cid_ext_2", "a" * 64, "b" * 64, ttl_sec=901, max_promotions=3, key_path=key_p, allowed_tier="TIER_B_AUTO_EXT")
    with pytest.raises(ValueError, match="max_promotions"):
        sgs.issue_session_grant(ext_r, "cid_ext_3", "a" * 64, "b" * 64, ttl_sec=900, max_promotions=4, key_path=key_p, allowed_tier="TIER_B_AUTO_EXT")
    assert tb._check_grant_tier_and_quota(ver, "TIER_B", ext_r) is None
    assert tb._check_grant_tier_and_quota(ver, "TIER_C", ext_r) == "tier_c_grant_capability_denied:requires_TIER_ALL"
    assert tb._check_ext_auto_grant_allowed(ext_r, ver["grant"], "TIER_C") == "tier_b_auto_ext_denied_for_tier_c"
    assert tb._check_grant_tier_and_quota(ver, "TIER_A", hub_r) == "tier_b_auto_ext_denied_on_hub"
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(key_p))
    assert execute_nk_git_push({"remote": "origin", "branch": "main", "dry_run": True}, ext_r, "cid_ext_1")["reason"] == "GIT_PUSH_TIER_B_AUTO_EXT_DENIED"
    sgs.issue_session_grant(hub_r, "cid_hub_1", "a" * 64, "b" * 64, key_path=key_p, allowed_tier="TIER_ALL")
    assert execute_nk_git_push({"remote": "https://evil.test/repo.git", "branch": "feat"}, hub_r, "cid_hub_1")["reason"] == "GIT_PUSH_INVALID_REMOTE"
    for bad_br in (":main", "+main", "HEAD:refs/heads/main", "main@{u}"):
        assert execute_nk_git_push({"remote": "origin", "branch": bad_br}, hub_r, "cid_hub_1")["reason"] == "GIT_PUSH_INVALID_OR_DETACHED_BRANCH"


class _FakeReq:
    def __init__(self, url: str) -> None:
        self.url = url


class _FakeRoute:
    def __init__(self, url: str, events: List[str]) -> None:
        self.request = _FakeReq(url)
        self._events = events

    def continue_(self) -> None:
        self._events.append(f"CONT:{self.request.url}")

    def abort(self, code: str = "") -> None:
        self._events.append(f"ABORT:{code}:{self.request.url}")


class _FakeWs:
    def __init__(self, url: str, events: List[str]) -> None:
        self.url = url
        self._events = events

    def connect_to_server(self) -> None:
        self._events.append(f"WS_OK:{self.url}")

    def close(self) -> None:
        self._events.append(f"WS_CLOSE:{self.url}")


class _FakeContext:
    def __init__(self) -> None:
        self.http_cb: Any = None
        self.ws_cb: Any = None

    def route(self, _pat: str, cb: Any) -> None:
        self.http_cb = cb

    def route_web_socket(self, _pat: str, cb: Any) -> None:
        self.ws_cb = cb


@pytest.mark.fast
def test_w3c_browser_c6_and_mutating_tools() -> None:
    """[C-094] Verifica _MCP_MUTATING_BROWSER_TOOLS (A5) e loopback pinning Browser C6."""
    from _internal.dast_sandbox_runner import sandbox_fs as sfs
    from _internal.nk_hook_gate import orch_tree_state as ots

    assert {"new_page", "set_logpoints", "take_heapsnapshot"}.issubset(ots._MCP_MUTATING_BROWSER_TOOLS)
    cfg = sfs.build_playwright_c6_launch_config(19100)
    assert cfg["service_workers"] == "block"
    assert "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1" in cfg["chromium_args"]
    with pytest.raises(ValueError, match="leased_port"):
        sfs.build_playwright_c6_launch_config(0)
    assert (sfs.is_loopback_pinned_url("http://127.0.0.1:19100/api", 19100), sfs.is_loopback_pinned_url("ws://127.0.0.1:19100/ws", 19100)) == (True, True)
    assert (sfs.is_loopback_pinned_url("https://127.0.0.1:19100/", 19100), sfs.is_loopback_pinned_url("http://example.com:19100/", 19100), sfs.is_loopback_pinned_url("http://user@127.0.0.1:19100/", 19100)) == (False, False, False)
    ctx, events = _FakeContext(), []
    sfs.configure_playwright_c6_context(ctx, 19100)
    ctx.http_cb(_FakeRoute("http://127.0.0.1:19100/ok", events))
    ctx.http_cb(_FakeRoute("http://169.254.169.254/latest", events))
    ctx.ws_cb(_FakeWs("ws://127.0.0.1:19100/live", events))
    ctx.ws_cb(_FakeWs("wss://evil.test/ws", events))
    assert events == [
        "CONT:http://127.0.0.1:19100/ok",
        "ABORT:blockedbyclient:http://169.254.169.254/latest",
        "WS_OK:ws://127.0.0.1:19100/live",
        "WS_CLOSE:wss://evil.test/ws",
    ]


@pytest.mark.fast
def test_w3c_host_adapter_and_qd_host_coupling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-094] Verifica host_adapter.py (S-ADR-08) e regola AST QD-HOST-COUPLING."""
    from _internal.ast_guard_validator import QualityDiffViolation, check_python_quality_diff
    from _internal.nk_common import host_adapter as ha

    home = tmp_path / "u_home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("NK_HOST_CONFIG_DIR", raising=False)
    monkeypatch.delenv("NK_HOST_APP_DIR", raising=False)
    assert ha.resolve_host_config_root() == (home / ".gemini").resolve()
    assert ha.resolve_host_brain_dir("cid_1") == (home / ".gemini" / "antigravity" / "brain" / "cid_1").resolve()
    assert ha.resolve_host_mcp_dir() == (home / ".gemini" / "antigravity" / "mcp").resolve()
    assert ha.is_host_brain_path(str(home / ".gemini" / "antigravity" / "brain" / "c1")) is True
    with pytest.raises(ValueError, match="conv_id"):
        ha.resolve_host_brain_dir("../escape")
    bad_viols: List[QualityDiffViolation] = check_python_quality_diff("", 'P = "~/.gemini/antigravity/brain"\n', "scripts/new_mod.py")
    assert any(v.rule_id == "QD-HOST-COUPLING" for v in bad_viols)
    ok_adapter = check_python_quality_diff("", 'P = "~/.gemini/antigravity/brain"\n', "scripts/_internal/nk_common/host_adapter.py")
    ok_test = check_python_quality_diff("", 'P = "~/.gemini/antigravity/brain"\n', "tests/test_sample.py")
    assert (ok_adapter, ok_test) == ([], [])


@pytest.mark.fast
def test_w3c_boundary_mutation_hardening_roles_and_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-094] Verifica rami residui di host coupling, loopback pinning e classify_repo_role."""
    from _internal.ast_guard_validator import check_python_quality_diff
    from _internal.ast_guard_validator.quality_diff_rules import _is_host_coupling_exempt
    from _internal.dast_sandbox_runner import sandbox_fs as sfs
    from _internal.nk_common import host_adapter as ha
    from _internal.win32_2pc_engine import tier_classifier as tc

    assert check_python_quality_diff("", 'P = "~/.gemini/antigravity/brain"\n', "pkg/test_prefix_only.py") == []
    assert check_python_quality_diff("", 'P = "~/.gemini/antigravity/brain"\n', "pkg/mod_test.py") == []
    assert _is_host_coupling_exempt("scripts/_internal/nk_common/host_adapter.py") is True
    assert _is_host_coupling_exempt("scripts/regular_mod.py") is False
    assert sfs.is_loopback_pinned_url("http://127.0.0.1:80/", 0) is False
    assert sfs.is_loopback_pinned_url("http://127.0.0.1:1/", True) is False
    assert ha.is_host_brain_path("antigravity/brain") is True
    assert ha.is_host_brain_path("C:/work/other") is False
    ext_r = tmp_path / "NK Proget" / "Locale" / "RepApp"
    (ext_r / "child").mkdir(parents=True)
    monkeypatch.setattr(tc, "is_reparse_entry", lambda p: p == ext_r)
    assert tc._has_reparse_in_root(ext_r / "child") is True
    assert tc.classify_repo_role(ext_r) == "ONLINE_READONLY"
    monkeypatch.setattr(tc, "is_nk_proget_online_path", lambda _p: True)
    assert tc.classify_repo_role(None) == "ONLINE_READONLY"


@pytest.mark.fast
def test_w3c_boundary_mutation_hardening_grants_and_push(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-094] Verifica controlli di bordo su grant fields, quota, push auth e caratteri ref."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import _has_forbidden_ref_chars, execute_nk_git_push, token_broker as tb

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp2"))
    key_p = tmp_path / "sgs2.key"
    ext_r = tmp_path / "NK Proget" / "Locale" / "ExtMut"
    (ext_r / "src").mkdir(parents=True)
    gr = sgs.issue_session_grant(ext_r, "cid_mut_1", "a" * 64, "b" * 64, ttl_sec=900, max_promotions=3, key_path=key_p, allowed_tier="TIER_B_AUTO_EXT")
    assert sgs._check_grant_fields({**gr, "ttl_sec": 901}, "cid_mut_1", gr["repo_hash12"], None, None) == "invalid_grant_bounds"
    assert sgs._check_grant_fields({**gr, "scope_prefixes": ["./scripts/"]}, "cid_mut_1", gr["repo_hash12"], None, None) == "invalid_scope_prefixes"
    assert sgs._check_grant_fields(gr, "cid_mut_1", gr["repo_hash12"], "b" * 64, None) is None
    assert sgs._check_grant_fields(gr, "cid_mut_1", gr["repo_hash12"], "not_hex", None) == "plan_sha256_mismatch"
    assert sgs._check_grant_fields(gr, "cid_mut_1", gr["repo_hash12"], "c" * 64, None) == "plan_sha256_mismatch"
    assert tb._check_grant_tier_and_quota({"grant": gr, "remaining_promotions": 0}, "TIER_B", ext_r) == "promotions_exhausted"
    assert tb._check_grant_tier_and_quota({"grant": gr, "remaining_promotions": 1}, "TIER_B", ext_r) is None
    assert execute_nk_git_push({"remote": "origin", "branch": "main"}, ext_r, "")["reason"] == "missing_or_invalid_conv_id"
    assert execute_nk_git_push({"remote": "origin", "branch": "main"}, ext_r, "default_agent")["reason"] == "missing_or_invalid_conv_id"
    assert execute_nk_git_push({"remote": "origin", "branch": "main"}, ext_r, "bad cid!")["reason"] == "missing_or_invalid_conv_id"
    assert _has_forbidden_ref_chars("a\x1fb", ()) is True
    assert _has_forbidden_ref_chars("a!b", ()) is False
