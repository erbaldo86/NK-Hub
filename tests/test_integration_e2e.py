# -*- coding: utf-8 -*-
"""Consolidated E2E integration smoke tests (@pytest.mark.integration)."""

from __future__ import annotations

import asyncio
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
        [
            sys.executable,
            "-B",
            "-u",
            str(HUB_ROOT / "scripts/adr_engine.py"),
            "--verify",
            "--check-invariants",
            "--root",
            str(HUB_ROOT),
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_adr.returncode == 0
    assert json.loads(p_adr.stdout)["passed"] is True

    p_hook = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-u",
            str(HUB_ROOT / "scripts/nk_hook_gate.py"),
            "write-gate",
            "--event",
            "PreToolUse",
            "--native-contract",
            "--strict-external",
        ],
        input=json.dumps(
            {
                "tool_name": "write_file",
                "tool_input": {"path": "C:/Antigravity/NK Proget/Online/x.py"},
            }
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert p_hook.returncode == 0
    assert json.loads(p_hook.stdout)["decision"] == "deny"


def _verify_untruncated_governance_manifest(hub_root: Path, ex06_dir: Path | None) -> list[str]:
    from _internal.nk_common.governance_seal import load_verified_governance_lock_files
    from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest

    ok_seal, seal_reason, _files_map = load_verified_governance_lock_files(
        hub_root,
        require_seal=True,
        ex06_root=ex06_dir,
    )
    assert ok_seal is True, f"governance_lock seal invalid: {seal_reason}"
    g_res = verify_oracle_lock_manifest(
        hub_root / "nk_tracking/governance_lock.json",
        hub_root / "scripts",
        require_hmac=True,
    )
    assert g_res.get("hmac_status") == "VERIFIED", g_res
    mismatches = list(g_res.get("mismatches") or [])
    return mismatches


def _assert_pre_refreeze_sandbox_rsi_ok(payload: dict, ex06_dir: Path | None = None) -> None:
    from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest

    assert payload.get("failed_components") == ["oracle_governance_locks"], payload
    o_res = verify_oracle_lock_manifest(
        HUB_ROOT / "nk_tracking/oracle_lock.json", HUB_ROOT / "tests", require_hmac=False
    )
    assert o_res.get("passed") is True, o_res
    h_res = verify_oracle_lock_manifest(
        HUB_ROOT / "nk_tracking/oracle_lock_holdout.json",
        HUB_ROOT / "nk_tracking/oracle_holdout",
        require_hmac=False,
    )
    assert h_res.get("passed") is True, h_res
    lock_errs = (payload.get("details") or {}).get("oracle_governance_locks", {}).get(
        "errors"
    ) or []
    assert lock_errs, payload
    assert all(
        isinstance(e, str) and e.startswith(("modified:", "added:", "deleted:")) for e in lock_errs
    ), lock_errs
    full_mismatches = _verify_untruncated_governance_manifest(HUB_ROOT, ex06_dir)
    assert full_mismatches, "Expected pre-refreeze governance manifest mismatches in sandbox"
    assert all(e.startswith(("modified:", "added:", "deleted:")) for e in full_mismatches), (
        full_mismatches
    )


@pytest.mark.integration
def test_cli_rsi_gate_and_tensor_rsi_help_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_common.governance_seal import (
        _is_strictly_inside_tempdir,
        write_governance_lock_seal,
    )

    env = dict(os.environ)
    in_temp_hub = _is_strictly_inside_tempdir(HUB_ROOT)
    ex06_dir: Path | None = None
    cmd = [
        sys.executable,
        "-B",
        "-u",
        str(HUB_ROOT / "scripts/rsi_loop.py"),
        "--check-gate",
        "--root",
        str(HUB_ROOT),
        "--json",
    ]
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
    elif (
        in_temp_hub
        and HUB_ROOT.name.startswith("nk_sandbox_")
        and bool(os.environ.get("NK_DAST_PORT"))
    ):
        _assert_pre_refreeze_sandbox_rsi_ok(json.loads(p_rsi.stdout), ex06_dir=ex06_dir)
    else:
        raise AssertionError(
            f"rsi_loop --check-gate failed (rc={p_rsi.returncode}): {p_rsi.stdout}{p_rsi.stderr}"
        )

    p_tr = subprocess.run(
        [sys.executable, "-B", "-u", str(HUB_ROOT / "scripts/tensor_rsi.py"), "--help"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert p_tr.returncode == 0 and "--step" in p_tr.stdout and "--mission" not in p_tr.stdout


@pytest.mark.integration
def test_detached_pytest_and_dast_sandbox_smoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.dast_sandbox_runner.e2e_pytest_helpers import DASTSandboxRunner
    from _internal.dast_sandbox_runner.sandbox_fs import ShadowSandbox
    from _internal.nk_common.isolated_test_runner import run_detached_pytest

    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    mini_ws = tmp_path / "mini_ws"
    (mini_ws / "tests").mkdir(parents=True)
    (mini_ws / "tests" / "test_smoke_ok.py").write_text(
        "def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )
    det_res = run_detached_pytest(
        mini_ws,
        targets=("tests/test_smoke_ok.py",),
        extra_args=("-q", "--no-header"),
        timeout_sec=30.0,
        skip_mirror=True,
        log_dir=tmp_path / "diag",
    )
    assert det_res["passed"] == 1 and det_res["exit_code"] == 0

    sb = ShadowSandbox()
    try:
        sb.create()
        rep = asyncio.run(
            DASTSandboxRunner().run_in_sandbox(
                sb, [sys.executable, "-B", "-c", "print('sandbox_ok')"]
            )
        )
        assert rep.success is True and "sandbox_ok" in rep.stdout
    finally:
        sb.cleanup()
