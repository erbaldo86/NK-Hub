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
        "</testsuite>",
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
def test_rsi_check_locks_component_manifest_only_on_temp_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_common.governance_seal import write_governance_lock_seal
    from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256

    (tmp_path / "scripts").mkdir()
    (tmp_path / "nk_tracking").mkdir()
    s1 = tmp_path / "scripts" / "a.py"
    s1.write_text("X = 1\n", encoding="utf-8")
    fmap = {"a.py": compute_lf_sha256(s1)}
    (tmp_path / "nk_tracking" / "governance_lock.json").write_text(
        '{"schema_version": "gov-manifest-v2", "target": "scripts", "files": {"a.py": "'
        + fmap["a.py"]
        + '"}, "combined_sha256": "'
        + compute_combined_sha256(fmap)
        + '"}',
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
        tmp_path,
        max_iters=2,
        target_files=["scripts/mod.py"],
        step_fn=_degrade,
        strict=True,
    )
    assert res["passed"] is False
    assert res["rolled_back"] is True
    assert target.read_bytes() == orig_bytes


@pytest.mark.integration
def test_rsi_collect_sbfl_coverage_records_runs_real_pytest(tmp_path: Path) -> None:
    from _internal.sbfl_pytest_bridge import CoverageRecord

    assert rsi_loop._collect_sbfl_coverage_records(tmp_path, [], None, [], 10.0) == []
    (tmp_path / "calc_mod.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "test_calc_mod.py").write_text(
        "from calc_mod import add\n\n"
        "def test_ok():\n    assert add(1, 2) == 3\n\n"
        "def test_fail():\n    assert add(1, 2) == 9\n",
        encoding="utf-8",
    )
    recs_pass = rsi_loop._collect_sbfl_coverage_records(
        tmp_path,
        ["test_calc_mod.py"],
        None,
        ["test_calc_mod::test_ok"],
        20.0,
        failed_names=["test_calc_mod::test_fail"],
    )
    assert len(recs_pass) >= 2
    assert all(isinstance(r, CoverageRecord) for r in recs_pass)
    assert any(r.test_id.endswith("test_ok") and r.passed is True for r in recs_pass)
    assert any(r.test_id.endswith("test_fail") and r.passed is False for r in recs_pass)


@pytest.mark.integration
def test_rsi_sbfl_mixed_pass_fail_and_nodeid_norm(tmp_path: Path) -> None:
    (tmp_path / "calc_mod.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "test_calc_mod.py").write_text(
        "from calc_mod import add\n\n"
        "def test_ok():\n    assert add(1, 2) == 3\n\n"
        "def test_fail():\n    assert add(1, 2) == 9\n",
        encoding="utf-8",
    )
    recs_mixed = rsi_loop._collect_sbfl_coverage_records(
        tmp_path,
        ["test_calc_mod.py"],
        None,
        ["test_calc_mod.py::test_ok"],
        20.0,
    )
    assert any(r.test_id.endswith("test_ok") and r.passed is True for r in recs_mixed)
    assert any(r.test_id.endswith("test_fail") and r.passed is False for r in recs_mixed)
    recs_fail = rsi_loop._collect_sbfl_coverage_records(
        tmp_path, ["test_calc_mod.py"], None, [], 20.0
    )
    assert any(r.test_id.endswith("test_fail") and r.passed is False for r in recs_fail)
    assert rsi_loop._normalize_sbfl_nodeid(tmp_path, "test_calc_mod.py") == "test_calc_mod.py"
    assert rsi_loop._normalize_sbfl_nodeid(tmp_path, "missing_mod::test_x") == "missing_mod::test_x"


@pytest.mark.integration
def test_rsi_sbfl_class_based_junit_nodeids(tmp_path: Path) -> None:
    (tmp_path / "calc_cls.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")
    (tmp_path / "test_calc_cls.py").write_text(
        "from calc_cls import sub\n\n"
        "class TestCalc:\n"
        "    def test_ok(self):\n        assert sub(5, 2) == 3\n"
        "    def test_fail(self):\n        assert sub(5, 2) == 9\n",
        encoding="utf-8",
    )
    ok, _sig, fails, passed = rsi_loop._run_pytest_step(tmp_path, ["test_calc_cls.py"], 20.0)
    assert ok is False
    assert passed == ["test_calc_cls/TestCalc::test_ok"]
    assert fails == ["test_calc_cls/TestCalc::test_fail"]
    assert (
        rsi_loop._normalize_sbfl_nodeid(tmp_path, fails[0])
        == "test_calc_cls.py::TestCalc::test_fail"
    )
    recs = rsi_loop._collect_sbfl_coverage_records(
        tmp_path,
        ["test_calc_cls.py"],
        None,
        passed,
        20.0,
        failed_names=fails,
    )
    assert any(r.test_id.endswith("test_ok") and r.passed is True for r in recs)
    assert any(r.test_id.endswith("test_fail") and r.passed is False for r in recs)


@pytest.mark.fast
def test_rsi_collect_sbfl_propagates_import_error_and_handles_runtime_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _internal.sbfl_pytest_bridge.bridge_core import SBFLPytestBridge

    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "_internal.sbfl_pytest_bridge", None)
        with pytest.raises(ImportError):
            rsi_loop._collect_sbfl_coverage_records(tmp_path, ["test_x.py"], None, [], 5.0)

    with monkeypatch.context() as mp:
        mp.syspath_prepend(str(HUB_ROOT))
        mp.setitem(sys.modules, "platform_runner", None)
        run_fn, bridge_cls, sum_cls = rsi_loop._import_sbfl_runtime()
        assert (
            callable(run_fn)
            and bridge_cls is SBFLPytestBridge
            and sum_cls.__name__ == "PytestRunSummary"
        )

    def _boom(*_args: object, **_kwargs: object) -> tuple[None, None]:
        raise RuntimeError("transient_sbfl_io")

    monkeypatch.setattr(SBFLPytestBridge, "_collect_run_coverage", _boom)
    assert rsi_loop._collect_sbfl_coverage_records(tmp_path, ["test_x.py"], None, [], 5.0) == []
