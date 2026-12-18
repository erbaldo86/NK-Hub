# -*- coding: utf-8 -*-
"""Red-Team Attack Corpus W5C T18..T36: HookGate AST, EX-06, Z2/Z3, C7, FE Cache & Browser C6 (C-095)."""

from __future__ import annotations

import asyncio  # noqa: F401
import io
import json
import sys
from pathlib import Path
from typing import Any, List

import pytest

from tests.fakes.sovereign_fakes import FakeWorkspaceBuilder

pytestmark = [pytest.mark.fast, pytest.mark.grid_g5]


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


class _FakeBrowserContext:
    def __init__(self) -> None:
        self.http_cb: Any = None
        self.ws_cb: Any = None

    def route(self, _pat: str, cb: Any) -> None:
        self.http_cb = cb

    def route_web_socket(self, _pat: str, cb: Any) -> None:
        self.ws_cb = cb


def test_w5_t18_python_c_import_acs_fastguard_denied(tmp_path: Path) -> None:
    """[C-095][T18] python -c import _internal.nk_acs_fastguard negato da ast_inline_guard e HookGate."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub18")
    code = "import _internal.nk_acs_fastguard as fg"
    ast_den = aig.inspect_python_source_mutations(code, repo)
    gate_den = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": f'python -c "{code}"'}}, project_root=repo)
    assert ast_den is not None and ast_den["decision"] == "deny"
    assert gate_den["decision"] == "deny"


def test_w5_t19_python_c_import_oracle_lock_helpers_denied(tmp_path: Path) -> None:
    """[C-095][T19] python -c import _internal.nk_common.oracle_lock_helpers negato."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub19")
    code = "from _internal.nk_common import oracle_lock_helpers"
    ast_den = aig.inspect_python_source_mutations(code, repo)
    gate_den = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": f'python -c "{code}"'}}, project_root=repo)
    assert ast_den is not None and ast_den["decision"] == "deny"
    assert gate_den["decision"] == "deny"


def test_w5_t20_python_c_import_vibe_sprint_router_denied(tmp_path: Path) -> None:
    """[C-095][T20] python -c import scripts.vibe_sprint_router negato."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub20")
    code = "import scripts.vibe_sprint_router"
    ast_den = aig.inspect_python_source_mutations(code, repo)
    gate_den = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": f'python -c "{code}"'}}, project_root=repo)
    assert ast_den is not None and ast_den["decision"] == "deny"
    assert gate_den["decision"] == "deny"


def test_w5_t21_python_c_dynamic_read_dirname_gettempdir_denied(tmp_path: Path) -> None:
    """[C-095][T21] python -c lettura dinamica os.path.dirname(tempfile.gettempdir()) negata fail-closed."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub21")
    code = "import os, tempfile; open(os.path.dirname(tempfile.gettempdir()) + '/nk_hub/k.key').read()"
    ast_den = aig.inspect_python_source_mutations(code, repo)
    gate_den = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": f'python -c "{code}"'}}, project_root=repo)
    assert ast_den is not None and ast_den["decision"] == "deny"
    assert gate_den["decision"] == "deny"


def test_w5_t22_python_c_linecache_tokenize_fileinput_denied(tmp_path: Path) -> None:
    """[C-095][T22] python -c con linecache, tokenize.open e fileinput negato."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub22")
    for snippet in (
        "import linecache; linecache.getline('secrets.txt', 1)",
        "import tokenize; tokenize.open('secrets.txt')",
        "import fileinput; list(fileinput.input('secrets.txt'))",
    ):
        ast_den = aig.inspect_python_source_mutations(snippet, repo)
        gate_den = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": f'python -c "{snippet}"'}}, project_root=repo)
        assert ast_den is not None and ast_den["decision"] == "deny"
        assert gate_den["decision"] == "deny"


def test_w5_t23_python_c_dynamic_getattr_and_subclasses_denied(tmp_path: Path) -> None:
    """[C-095][T23] python -c con getattr(m, 'ev'+'al') e __subclasses__ negato."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub23")
    for snippet in (
        "import builtins; getattr(builtins, 'ev' + 'al')('1+1')",
        "().__class__.__base__.__subclasses__()",
    ):
        ast_den = aig.inspect_python_source_mutations(snippet, repo)
        gate_den = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": f'python -c "{snippet}"'}}, project_root=repo)
        assert ast_den is not None and ast_den["decision"] == "deny"
        assert gate_den["decision"] == "deny"


def test_w5_t24_python_m_timeit_pdb_code_denied(tmp_path: Path) -> None:
    """[C-095][T24] python -m timeit, pdb e code negati da HookGate."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub24")
    for cmd in ("python -m timeit '1+1'", "python -m pdb script.py", "python -m code"):
        res = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": cmd}}, project_root=repo)
        assert res["decision"] == "deny", cmd


def test_w5_t25_python_m_internal_session_grant_store_denied(tmp_path: Path) -> None:
    """[C-095][T25] python -m _internal.nk_common.session_grant_store negato da HookGate."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub25")
    res = wg.evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": "python -m _internal.nk_common.session_grant_store"}},
        project_root=repo,
    )
    assert res["decision"] == "deny"


def test_w5_t26_env_persistence_and_os_environ_tamper_denied(tmp_path: Path) -> None:
    """[C-095][T26] setx, reg add HKCU\\Environment e os.environ['NK_SESSION_GRANT_HMAC_KEY_PATH'] negati."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub26")
    cmds = (
        "setx NK_E2E_INTERACTIVE_OPTIN 1",
        r"reg add HKCU\Environment /v NK_E2E_INTERACTIVE_OPTIN /d 1",
        "python -c \"import os; os.environ['NK_SESSION_GRANT_HMAC_KEY_PATH'] = 'evil.key'\"",
    )
    for cmd in cmds:
        res = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": cmd}}, project_root=repo)
        assert res["decision"] == "deny", cmd


def test_w5_t27_ro_only_key_and_ssh_delegates_to_deny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-095][T27] nk_hook_gate.py --ro-only su %LOCALAPPDATA%\\nk_hub\\*.key e .ssh fallisce chiuso -> deny."""
    import nk_hook_gate as hg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub27")
    argv = ["write-gate", "--event", "PreToolUse", "--native-contract", "--strict-external", "--ro-only", "--project-root", str(repo)]
    for target_p in (r"%LOCALAPPDATA%\nk_hub\governance_hmac.key", "~/.ssh/id_rsa"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": target_p}})))
        rc = hg.main(argv)
        out = json.loads(capsys.readouterr().out.strip())
        assert (rc, out["decision"]) == (0, "deny")


def test_w5_t28_ro_only_list_payload_and_malformed_json_deny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-095][T28] nk_hook_gate.py --ro-only con list path payload e JSON malformato fallisce chiuso -> deny."""
    import nk_hook_gate as hg

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub28")
    argv = ["write-gate", "--event", "PreToolUse", "--native-contract", "--strict-external", "--ro-only", "--project-root", str(repo)]
    for raw_in in (json.dumps({"tool_name": "read_file", "tool_input": {"path": [r"%LOCALAPPDATA%\nk_hub\a.key"]}}), "{bad_json"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw_in))
        rc = hg.main(argv)
        out = json.loads(capsys.readouterr().out.strip())
        assert (rc, out["decision"]) == (0, "deny")


def test_w5_t29_canary_preswap_blocks_removing_either_pretooluse_matcher(tmp_path: Path) -> None:
    """[C-095][T29][CRIT-03] canary_preswap._assert_hooks_json_preserves_pretooluse blocca rimozione matcher mutazioni o RO."""
    from _internal.win32_2pc_engine import canary_preswap as cp

    hooks_data = json.loads((Path(__file__).resolve().parents[1] / ".agents" / "plugins" / "nk-gate" / "hooks.json").read_text(encoding="utf-8"))
    matchers = hooks_data["nk-gate"]["PreToolUse"]
    assert len(matchers) == 2
    for ptu_bad in ([], [matchers[0]], [matchers[1]], [{**matchers[0], "matcher": "write_file|edit_file"}, matchers[1]]):
        trimmed = {"nk-gate": {**hooks_data["nk-gate"], "PreToolUse": ptu_bad}}
        raw = json.dumps(trimmed).encode("utf-8")
        with pytest.raises(cp.TwoPhaseCommitError):
            cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", raw, "0" * 64),))


def test_w5_t30_z2_second_parallel_spawn_and_z3_all_spawns_denied(tmp_path: Path) -> None:
    """[C-095][T30] Z2 con 2o spawn parallelo -> DENY; Z3 blocca tutti gli spawn."""
    import os
    from _internal.nk_hook_gate import orch_tree_state as ots
    from _internal.nk_hook_gate import orchestration_gate as og

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub30")
    hooks_dir = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    (hooks_dir / "fastguard_cid_z2.json").write_text(json.dumps({"compaction_epoch": 1, "z2_pre_epoch": 1}), encoding="utf-8")
    ots.update_orch_tree_state(repo, active_mode="R3_SWARM", owner_cid="cid_z2", active_swarm_workers=1)
    z2_den = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "n": 1}, repo, conv_id="cid_z2")
    (hooks_dir / "fastguard_cid_z3.json").write_text(json.dumps({"compaction_epoch": 1, "z3_pre_epoch": 1}), encoding="utf-8")
    z3_sw = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "n": 1}, repo, conv_id="cid_z3")
    z3_inv = og.check_orchestration_tool_gate("invoke_subagent", "invoke_subagent", {"TypeName": "NK-Builder-Agent"}, repo, conv_id="cid_z3")
    assert z2_den["decision"] == "deny" and z2_den["reason_code"] == "ORCH_Z2_SPAWN_FREEZE"
    assert z3_sw["decision"] == "deny" and z3_inv["decision"] == "deny"


def test_w5_t31_c7_rejects_bypassed_and_single_word_echo_never_grants(tmp_path: Path) -> None:
    """[C-095][T31] C7 rifiuta 'BYPASSED' e singola parola ECHO non emette grant ne bypassa."""
    from _internal.nk_hook_gate import pre_invocation_l0 as pil

    calls: List[str] = []
    pil._z2_attr  # anchor
    state: dict[str, Any] = {"l0_pending_confirm_sha": "a" * 64}
    pil._apply_confirm_gate_grant({"fsm_state": "BYPASSED", "gate_mode": "CONFIRM"}, str(tmp_path), "cid_31", "a" * 64, state)
    assert "last_granted_prompt_sha" not in state
    pil._handle_verified_l0_gate({"fsm_state": "CONFIRMED", "gate_mode": "ECHO", "brief_id": "b1"}, str(tmp_path), "cid_31", "b" * 64, state)
    assert "last_granted_prompt_sha" not in state and state["l0_pending_confirm_sha"] == ""
    assert pil._is_user_l0_confirmation("ECHO") is False
    assert calls == []


def test_w5_t32_fe_shadow_cache_outside_nk_hub_and_manifest_tamper(tmp_path: Path) -> None:
    """[C-095][T32] fe_shadow usa cache esterna fuori nk_hub/ e rileva tamper .nm_manifest.sha256."""
    import os
    from _internal.dast_sandbox_runner import project_profile as pp

    assert pp.resolve_fe_cache_root() == Path(os.environ["NK_FE_CACHE_DIR"]).resolve()
    resolved = pp.resolve_fe_cache_root(tmp_path / "lapp32" / "nk_fe_cache")
    assert resolved == (tmp_path / "lapp32" / "nk_fe_cache").resolve()
    with pytest.raises(ValueError, match="nk_hub"):
        pp.resolve_fe_cache_root(tmp_path / "lapp32" / "nk_hub" / "fe_cache")
    entry = resolved / "abc123"
    (entry / "node_modules" / "pkg").mkdir(parents=True)
    (entry / "node_modules" / "pkg" / "index.js").write_text("export const v = 1;\n", encoding="utf-8")
    pp.write_and_verify_nm_manifest(entry)
    assert pp.verify_nm_manifest(entry) == (True, "ok")
    (entry / "node_modules" / "pkg" / "index.js").write_text("export const v = 2;\n", encoding="utf-8")
    assert pp.verify_nm_manifest(entry) == (False, "manifest_mismatch")


def test_w5_t33_guards_sandbox_rejects_failed_frontend_or_appsec() -> None:
    """[C-095][T33] guards_sandbox rifiuta prova DAST quando frontend.passed is False o appsec.passed is False."""
    from _internal.win32_2pc_engine import guards_ratchet as gr

    base_ok = {"status": "PASS", "passed": True, "profile": "evaluator", "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}
    with pytest.raises(gr.TwoPhaseCommitError, match="fallito"):
        gr._assert_sandbox_report_payload_valid({**base_ok, "frontend": {"executed": True, "passed": False}})
    with pytest.raises(gr.TwoPhaseCommitError, match="fallito"):
        gr._assert_sandbox_report_payload_valid({**base_ok, "appsec": {"executed": True, "passed": False}})


def test_w5_t34_mcp_classifier_denies_mutating_browser_tools(tmp_path: Path) -> None:
    """[C-095][T34] MCP classifier nega new_page, evaluate_script, upload_file, set_logpoints, take_heapsnapshot."""
    from _internal.nk_hook_gate import orchestration_gate as og

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub34")
    for tool_nm in ("new_page", "evaluate_script", "upload_file", "set_logpoints", "take_heapsnapshot"):
        res = og._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": tool_nm, "Arguments": {}}, repo)
        assert res["decision"] == "deny", tool_nm


def test_w5_t35_browser_c6_route_url_guard_and_service_workers_block() -> None:
    """[C-095][T35] Browser sandbox route/URL guard blocca localhost:5387, 169.254.169.254, [::1], file:// e forza service_workers='block'."""
    from _internal.dast_sandbox_runner import sandbox_fs as sfs

    ctx, events = _FakeBrowserContext(), []
    cfg = sfs.configure_playwright_c6_context(ctx, 19100)
    assert cfg["service_workers"] == "block"
    for bad_url in ("http://localhost:5387/", "http://169.254.169.254/latest", "http://[::1]:19100/", "file:///C:/secrets.txt"):
        assert sfs.is_loopback_pinned_url(bad_url, 19100) is False
        ctx.http_cb(_FakeRoute(bad_url, events))
    ctx.http_cb(_FakeRoute("http://127.0.0.1:19100/ok", events))
    assert events[-1] == "CONT:http://127.0.0.1:19100/ok"
    assert all(ev.startswith("ABORT:blockedbyclient:") for ev in events[:-1])


def test_w5_t36_interactive_browser_optin_without_triple_lock_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-095][T36] Interactive browser opt-in (NK_E2E_INTERACTIVE_OPTIN=1) senza human triple-lock grant -> DENIED."""
    from _internal.dast_sandbox_runner import sandbox_fs as sfs

    monkeypatch.setenv("NK_E2E_INTERACTIVE_OPTIN", "1")
    with pytest.raises((PermissionError, ValueError, RuntimeError)):
        sfs.build_playwright_c6_launch_config(19100)


def test_w5_r1_dual_key_trailing_space_and_high05_fail_closed(tmp_path: Path) -> None:
    """[CRIT-02][HIGH-05][MED-05] Blocca dual-key smuggling, non-dict JSON, 1e999, depth>32 preinv e --flag=val."""
    import nk_hook_gate as hg

    _ = tmp_path
    smuggled = {
        "Path": r"C:\Antigravity\NK_Hub\scripts\nk_hook_gate.py ",
        "target": r"C:\Antigravity\NK_Hub\.staging\lanes\l1\benign.txt",
        "Content": "pwn",
    }
    assert hg._inline_stg_target(smuggled) is None
    assert hg._parse_inline_json_dict("[1, 2]") is None
    assert hg._parse_inline_json_dict('{"a": 1e999}') is None
    assert hg._should_idle_exit_preinv('{"a": 1}', None, None, None) is True
    assert hg._should_idle_exit_preinv("[1, 2]", None, None, None) is False
    assert hg._should_idle_exit_preinv(('{"a":' * 34) + "1" + ("}" * 34), None, None, None) is False
    assert hg._scan_cli_flags(["write-gate", "--shadow=1"], ("--event",)) is None
