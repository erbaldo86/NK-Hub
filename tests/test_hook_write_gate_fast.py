# -*- coding: utf-8 -*-
"""Domain suite: Slim write-only PreToolUse hook guard (Online RO, .env, Cabina leaf,
worker-fence-deny, NTFS pytest).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

_RAW_CASES = json.loads(
    (Path(__file__).resolve().parent / "vectors" / "hook_write_gate_cases.json").read_text(
        encoding="utf-8"
    )
)


def _interp_case(obj):
    if isinstance(obj, str):
        return obj.replace("{HUB_ROOT}", HUB_ROOT.as_posix())
    if isinstance(obj, dict):
        return {k: _interp_case(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_interp_case(v) for v in obj]
    return obj


_CASES = _interp_case(_RAW_CASES)


@pytest.mark.fast
@pytest.mark.parametrize("case", _CASES)
def test_write_gate_vectors(case: dict) -> None:
    payload = {"tool_name": case["tool_name"], "tool_input": case["tool_input"]}
    dec = evaluate_pre_tool_use(payload, project_root=HUB_ROOT)
    got = str(dec.get("decision", "allow")).lower()
    assert got == case["expect"], f"case={case} got={dec}"


@pytest.mark.fast
def test_write_gate_blocks_leaf_cabina_write() -> None:
    payload = {
        "tool_name": "write_file",
        "tool_input": {"path": "C:/Antigravity/NK_Cabina/state/bus.jsonl"},
        "is_subagent": True,
        "sender_role": "worker",
    }
    dec = evaluate_pre_tool_use(payload, project_root=HUB_ROOT)
    assert str(dec.get("decision", "")).lower() == "deny", dec


@pytest.mark.fast
def test_write_gate_blocks_d4_secret_cd_cabina_rg_pre_and_foreign_lane(tmp_path: Path) -> None:
    # HUB-SEC-001: direct write to .env / .key denied even inside .staging/ or outside workspace
    for bad_path in (
        str(HUB_ROOT / ".staging" / ".env"),
        str(HUB_ROOT / ".staging" / "server.key"),
        str(tmp_path / ".env.production"),
    ):
        dec = evaluate_pre_tool_use(
            {"tool_name": "write_file", "tool_input": {"path": bad_path}}, project_root=HUB_ROOT
        )
        assert dec.get("decision") == "deny", (bad_path, dec)
    # Template .env.example in .staging remains allowed
    dec_tpl = evaluate_pre_tool_use(
        {
            "tool_name": "write_file",
            "tool_input": {"path": str(HUB_ROOT / ".staging" / ".env.example")},
        },
        project_root=HUB_ROOT,
    )
    assert dec_tpl.get("decision") == "allow", dec_tpl
    # HUB-SEC-003: cd NK_Cabina && python cabina.py blocked for leaf subagent
    dec_cd = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "cd C:/Antigravity/NK_Cabina; python cabina.py brief"},
            "is_subagent": True,
        },
        project_root=HUB_ROOT,
    )
    assert dec_cd.get("decision") == "deny", dec_cd
    dec_cd_nonexist = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {
                "CommandLine": f"cd {(tmp_path / 'NK_Cabina').as_posix()}; python cabina.py brief"
            },
            "is_subagent": True,
        },
        project_root=HUB_ROOT,
    )
    assert dec_cd_nonexist.get("decision") == "deny", dec_cd_nonexist
    dec_cd_ok = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": f"cd {tmp_path.as_posix()}; python -V"},
            "is_subagent": True,
        },
        project_root=HUB_ROOT,
    )
    assert dec_cd_ok.get("decision") == "allow", dec_cd_ok
    # HUB-SEC-004: direct LLM invocation of nk_worker_fence fence-issue/revoke or rg --pre denied;
    # status/help allowed
    for cmd in (
        "python scripts/nk_worker_fence.py fence-issue --root .",
        "python scripts/nk_worker_fence.py fence-revoke --root .",
        "rg --pre=python foo scripts/nk_worker_fence.py",
        "rg --hostname-bin evil foo scripts/nk_worker_fence.py",
    ):
        dec_wf = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}}, project_root=HUB_ROOT
        )
        assert (
            dec_wf.get("decision") == "deny"
            and dec_wf.get("reason_code") == "WORKER_FENCE_CLI_DENIED"
        ), (cmd, dec_wf)
    for ok_cmd in (
        "python scripts/nk_worker_fence.py fence-status --root .",
        "python scripts/nk_worker_fence.py --help",
    ):
        dec_ok = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": ok_cmd}},
            project_root=HUB_ROOT,
        )
        assert dec_ok.get("decision") == "allow", (ok_cmd, dec_ok)
    # HUB-SEC-005: unregistered/foreign direct lane write denied via multi_edit
    dec_lane = evaluate_pre_tool_use(
        {
            "tool_name": "multi_edit",
            "tool_input": {
                "path": str(HUB_ROOT / ".staging" / "lanes" / "lane_unreg" / "scripts" / "x.py")
            },
        },
        project_root=HUB_ROOT,
        conv_id="foreign_cid_999",
    )
    assert dec_lane.get("decision") == "deny", dec_lane


@pytest.mark.fast
def test_hooks_json_is_write_only_and_mcp_disabled() -> None:
    hooks = json.loads(
        (HUB_ROOT / ".agents/plugins/nk-gate/hooks.json").read_text(encoding="utf-8")
    )
    gate = hooks["nk-gate"]
    assert set(gate.keys()) == {"enabled", "PreToolUse", "PostToolUse"}
    assert len(gate["PreToolUse"]) == 1
    assert "manage_task" in gate["PreToolUse"][0]["matcher"]
    assert len(gate["PostToolUse"]) == 1
    post_entry = gate["PostToolUse"][0]
    expected_tools = {
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "multi_edit",
    }
    assert set(post_entry["matcher"].split("|")) == expected_tools
    post_hook = post_entry["hooks"][0]
    assert (post_hook["type"], post_hook["timeout"], len(post_entry["hooks"])) == ("command", 5, 1)
    assert "-I -S" in post_hook["command"]
    assert "post-tool-use --event PostToolUse --native-contract" in post_hook["command"]
    assert "--ro-only" not in json.dumps(gate)
    mcp = json.loads(
        (HUB_ROOT / ".agents/plugins/nk-gate/mcp_config.json").read_text(encoding="utf-8")
    )
    assert mcp.get("mcpServers") == {}


@pytest.mark.fast
@pytest.mark.parametrize(
    "cmd",
    [
        "python -B -m pytest -q --tb=short --no-header --maxfail=3",
        "python -B -m pytest tests/test_triad_purity.py",
        (
            "python -B -u -m pytest tests -q --tb=short --no-header "
            "--cov=scripts --cov-branch --cov-report=json:%TEMP%/cov.json "
            "--junitxml=%TEMP%/pytest.xml"
        ),
        "python -m ruff check scripts/",
        "python -m ruff format --check scripts/",
        "python -m ruff format --diff scripts/",
        "python -m mypy scripts/",
        "python -m py_compile scripts/nk_hook_gate.py",
        "python -m json.tool nk_tracking/quality_baseline.json",
        'python -B -m pytest -o addopts="" -q tests/test_triad_purity.py',
    ],
)
def test_fix1_python_m_verify_commands_allowed(cmd: str, tmp_path: Path) -> None:
    dec = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}},
        project_root=HUB_ROOT,
    )
    assert dec.get("decision") == "allow", (cmd, dec)

    locale_app = tmp_path / "NK Proget" / "Locale" / "DemoApp"
    locale_app.mkdir(parents=True, exist_ok=True)
    if "pytest" in cmd and "cov" not in cmd:
        dec_loc = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}},
            project_root=locale_app,
        )
        assert dec_loc.get("decision") == "allow", (cmd, dec_loc)


@pytest.mark.fast
@pytest.mark.parametrize(
    "cmd",
    [
        "python -m ruff check --fix scripts/",
        "python -m ruff format scripts/",
        "python -m pytest --log-file=scripts/nk_hook_gate.py",
        "python -m pytest --log-file scripts/nk_hook_gate.py",
        "python -m pytest -o log_file=scripts/nk_hook_gate.py",
        "python -m pytest --cov-report=json:scripts/cov.json tests/",
        "python -m pytest -p scratch.evil tests/",
        "python -m mypy --html-report scripts/pwn scripts/",
        "python -m mypy --install-types scripts/",
        "python -m json.tool a.json scripts/nk_hook_gate.py",
        "python -m pytest tests/holdout/secret.py",
    ],
)
def test_fix1_python_m_mutating_or_secret_commands_denied(cmd: str) -> None:
    dec = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}},
        project_root=HUB_ROOT,
    )
    assert dec.get("decision") == "deny", (cmd, dec)


@pytest.mark.fast
def test_fix2a_protected_cwd_shell_gate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    online_cwd = "C:/Antigravity/NK Proget/Online/MyApp"
    for bad_cmd in ("npm install", "git commit --allow-empty -m x", "del README.md"):
        dec = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": bad_cmd, "Cwd": online_cwd}},
            project_root=HUB_ROOT,
        )
        assert dec.get("decision") == "deny", (bad_cmd, dec)
        assert dec.get("reason_code") == "NK_PROGET_ONLINE_READONLY", dec

    dec_ro = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "git status", "Cwd": online_cwd},
        },
        project_root=HUB_ROOT,
    )
    assert dec_ro.get("decision") == "allow", dec_ro

    dec_loc = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {
                "CommandLine": "git commit -m ok",
                "Cwd": "C:/Antigravity/NK Proget/Locale/MyApp",
            },
        },
        project_root=HUB_ROOT,
    )
    assert dec_loc.get("decision") == "allow", dec_loc

    dec_nul = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "git status", "Cwd": "C:/a\x00b"},
        },
        project_root=HUB_ROOT,
    )
    assert dec_nul.get("decision") == "deny" and dec_nul.get("reason_code") == "INVALID_CWD"

    local_app = tmp_path / "LocalAppData"
    ex06_dir = local_app / "nk_hub"
    ex06_dir.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    dec_ex06 = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "git status", "Cwd": str(ex06_dir)},
        },
        project_root=HUB_ROOT,
    )
    assert dec_ex06.get("decision") == "deny", dec_ex06
    assert dec_ex06.get("reason_code") == "EX06_CWD_DENIED", dec_ex06
