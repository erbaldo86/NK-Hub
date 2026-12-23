# -*- coding: utf-8 -*-
"""Consolidated E2E integration smoke tests (@pytest.mark.integration)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))


@pytest.mark.integration
def test_cli_adr_and_hook_write_gate_e2e() -> None:
    p_adr = subprocess.run(
        [sys.executable, "-B", "-u", str(HUB_ROOT / "scripts/adr_engine.py"), "--verify", "--check-invariants", "--root", str(HUB_ROOT), "--json"],
        capture_output=True, text=True, timeout=15,
    )
    assert p_adr.returncode == 0
    assert json.loads(p_adr.stdout)["passed"] is True

    p_hook = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", str(HUB_ROOT / "scripts/nk_hook_gate.py"), "write-gate", "--event", "PreToolUse", "--native-contract", "--strict-external"],
        input=json.dumps({"tool_name": "write_file", "tool_input": {"path": "C:/Antigravity/NK Proget/Online/x.py"}}),
        capture_output=True, text=True, timeout=10,
    )
    assert p_hook.returncode == 0
    assert json.loads(p_hook.stdout)["decision"] == "deny"


def _assert_pre_refreeze_sandbox_rsi_ok(payload: dict) -> None:
    from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest

    assert payload.get("failed_components") == ["oracle_governance_locks"], payload
    o_res = verify_oracle_lock_manifest(HUB_ROOT / "nk_tracking/oracle_lock.json", HUB_ROOT / "tests", require_hmac=False)
    assert o_res.get("passed") is True, o_res
    h_res = verify_oracle_lock_manifest(HUB_ROOT / "nk_tracking/oracle_lock_holdout.json", HUB_ROOT / "nk_tracking/oracle_holdout", require_hmac=False)
    assert h_res.get("passed") is True, h_res
    lock_errs = (payload.get("details") or {}).get("oracle_governance_locks", {}).get("errors") or []
    assert lock_errs, payload
    assert all(isinstance(e, str) and e.startswith(("modified:", "added:", "removed:", "extra:")) for e in lock_errs), lock_errs


@pytest.mark.integration
def test_cli_rsi_gate_and_tensor_rsi_help_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_common.governance_seal import _is_strictly_inside_tempdir, write_governance_lock_seal

    env = dict(os.environ)
    in_temp_hub = _is_strictly_inside_tempdir(HUB_ROOT)
    cmd = [sys.executable, "-B", "-u", str(HUB_ROOT / "scripts/rsi_loop.py"), "--check-gate", "--root", str(HUB_ROOT), "--json"]
    if not (HUB_ROOT / "nk_tracking/oracle_lock.json").is_file():
        cmd.append("--no-strict")
    elif (HUB_ROOT / "nk_tracking/governance_lock.json").is_file() and in_temp_hub:
        ex06_dir = tmp_path / "ex06"
        ex06_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06_dir))
        seal_res = write_governance_lock_seal(HUB_ROOT, ex06_root=ex06_dir)
        assert seal_res.get("passed") is True, seal_res
        env["NK_TEST_EX06_ROOT"] = str(ex06_dir)
    p_rsi = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
    if p_rsi.returncode == 0:
        assert json.loads(p_rsi.stdout)["passed"] is True
    elif in_temp_hub and HUB_ROOT.name.startswith("nk_sandbox_") and bool(os.environ.get("NK_DAST_PORT")):
        _assert_pre_refreeze_sandbox_rsi_ok(json.loads(p_rsi.stdout))
    else:
        raise AssertionError(f"rsi_loop --check-gate failed (rc={p_rsi.returncode}): {p_rsi.stdout}{p_rsi.stderr}")

    p_tr = subprocess.run(
        [sys.executable, "-B", "-u", str(HUB_ROOT / "scripts/tensor_rsi.py"), "--help"],
        capture_output=True, text=True, timeout=10,
    )
    assert p_tr.returncode == 0 and "--step" in p_tr.stdout
