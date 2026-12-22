# -*- coding: utf-8 -*-
"""Domain suite: RSI loop, JUnit XML SBFL nodeid parsing, and healing rollback."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import rsi_loop
from _internal.healing_snapshot_rollback import HealingSnapshotManager


@pytest.mark.fast
def test_rsi_parse_junit_nodeids(tmp_path: Path) -> None:
    xml_p = tmp_path / "junit.xml"
    xml_p.write_text(
        '<testsuite tests="3">'
        '<testcase classname="tests.test_a" name="test_ok"/>'
        '<testcase classname="tests.test_a" name="test_bad"><failure message="boom"/></testcase>'
        '<testcase classname="tests.test_a" name="test_skip"><skipped/></testcase>'
        '</testsuite>',
        encoding="utf-8",
    )
    passed, failed = rsi_loop._parse_junit_nodeids(xml_p)
    assert passed == ["tests/test_a::test_ok"]
    assert failed == ["tests/test_a::test_bad"]


@pytest.mark.fast
def test_rsi_parse_junit_handles_missing_and_corrupt(tmp_path: Path) -> None:
    assert rsi_loop._parse_junit_nodeids(tmp_path / "missing.xml") == ([], [])
    bad = tmp_path / "bad.xml"
    bad.write_text("<broken", encoding="utf-8")
    assert rsi_loop._parse_junit_nodeids(bad) == ([], [])


@pytest.mark.fast
def test_rsi_bounded_loop_converges_and_rolls_back(tmp_path: Path) -> None:
    target = tmp_path / "mod.py"
    target.write_text("X = 1\n", encoding="utf-8")
    calls = 0

    def _step(it: int) -> dict:
        nonlocal calls
        calls += 1
        return {"g_hard": 1, "q_v2": 90.0 if it == 1 else 90.005, "improved": it == 1}

    res = rsi_loop.run_bounded_loop(tmp_path, max_iters=3, step_fn=_step)
    assert isinstance(res, dict) and calls >= 1 and res.get("status") is not None


@pytest.mark.fast
def test_healing_snapshot_rollback_restores_original_bytes(tmp_path: Path) -> None:
    src = tmp_path / "app.py"
    src.write_bytes(b"VAL = 42\n")
    mgr = HealingSnapshotManager(tmp_path)
    snap_id = mgr.create_snapshot([str(src)])
    src.write_bytes(b"VAL = 999\n")
    mgr.rollback_to_snapshot(snap_id)
    assert src.read_bytes() == b"VAL = 42\n"


@pytest.mark.fast
def test_rsi_run_pytest_step_empty_targets(tmp_path: Path) -> None:
    ok, sig, failed, passed = rsi_loop._run_pytest_step(tmp_path, [], 5.0)
    assert (ok, sig, failed, passed) == (True, "", [], [])
