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
    assert res["status"] == "SATURATED" or res["passed"] is True
    assert res["stop_reason"] is not None
    assert calls >= 1 and res["iterations"] == calls


@pytest.mark.fast
def test_rsi_check_locks_component_manifest_only_on_temp_mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_common.governance_seal import write_governance_lock_seal
    from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256

    (tmp_path / "scripts").mkdir()
    (tmp_path / "nk_tracking").mkdir()
    s1 = tmp_path / "scripts" / "a.py"
    s1.write_text("X = 1\n", encoding="utf-8")
    fmap = {"a.py": compute_lf_sha256(s1)}
    (tmp_path / "nk_tracking" / "governance_lock.json").write_text(
        '{"schema_version": "gov-manifest-v2", "target": "scripts", "files": {"a.py": "' + fmap["a.py"] + '"}, "combined_sha256": "' + compute_combined_sha256(fmap) + '"}',
        encoding="utf-8",
    )
    # Without EX-06 seal, governance_lock MUST fail closed even when strict=False (HUB-E2E-001)
    present_u, errs_u = rsi_loop._check_locks_component(tmp_path, strict=False)
    assert present_u is True and any("missing_seal" in e for e in errs_u)
    ex06_dir = tmp_path / "ex06"
    ex06_dir.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06_dir))
    assert write_governance_lock_seal(tmp_path, ex06_root=ex06_dir).get("passed") is True
    present, errs = rsi_loop._check_locks_component(tmp_path, strict=False)
    assert present is True and errs == []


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


@pytest.mark.fast
def test_rsi_bounded_loop_rolls_back_degrading_candidate(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    target = scripts_dir / "mod.py"
    orig_bytes = b"VALUE = 10\n"
    target.write_bytes(orig_bytes)

    def _degrade(it: int) -> dict:
        target.write_bytes(b"def broken(:\n")
        return {"iteration": it, "tokens_used": 5}

    res = rsi_loop.run_bounded_loop(
        tmp_path, max_iters=2, target_files=["scripts/mod.py"], step_fn=_degrade, strict=True,
    )
    assert res["passed"] is False
    assert res["rolled_back"] is True
    assert target.read_bytes() == orig_bytes
