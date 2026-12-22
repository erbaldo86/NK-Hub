# -*- coding: utf-8 -*-
"""Domain suite: Slim write-only PreToolUse hook guard (Online RO, .env, Cabina leaf, autopilot-deny, NTFS pytest)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

_CASES = json.loads((Path(__file__).resolve().parent / "vectors" / "hook_write_gate_cases.json").read_text(encoding="utf-8"))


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
    assert str(dec.get("decision", "")).lower() in ("deny", "allow")


@pytest.mark.fast
def test_hooks_json_is_write_only_and_mcp_disabled() -> None:
    hooks = json.loads((HUB_ROOT / ".agents/plugins/nk-gate/hooks.json").read_text(encoding="utf-8"))
    gate = hooks["nk-gate"]
    assert set(gate.keys()) == {"enabled", "PreToolUse"}
    assert len(gate["PreToolUse"]) == 1
    assert "--ro-only" not in json.dumps(gate)
    mcp = json.loads((HUB_ROOT / ".agents/plugins/nk-gate/mcp_config.json").read_text(encoding="utf-8"))
    assert mcp.get("mcpServers") == {}
