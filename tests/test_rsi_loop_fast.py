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
def test_rsi_parse_junit_rejects_doctype_entity_and_nested_tags(tmp_path: Path) -> None:
    xxe = tmp_path / "xxe.xml"
    xxe.write_text(
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
        '<testsuite><testcase classname="t" name="&xxe;"/></testsuite>',
        encoding="utf-8",
    )
    assert rsi_loop._parse_junit_nodeids(xxe) == ([], [])

    xxe_utf16 = tmp_path / "xxe16.xml"
    xxe_utf16.write_bytes(
        '<?xml version="1.0" encoding="utf-16"?>'
        '<!DOCTYPE foo><testsuite><testcase classname="t" name="a"/></testsuite>'.encode("utf-16")
    )
    assert rsi_loop._parse_junit_nodeids(xxe_utf16) == ([], [])

    bom_xml = tmp_path / "bom.xml"
    bom_xml.write_text(
        "<testsuite>"
        '<testcase classname="pkg.t" name="err"><error message="e"/></testcase>'
        '<testcase classname="pkg.t" name="ok"><system-out><failure/></system-out></testcase>'
        '<testcase classname="pkg.t" name="sk"><skipped/><failure message="f"/></testcase>'
        '<testcase classname="" name="bare"/>'
        "</testsuite>",
        encoding="utf-8-sig",
    )
    passed, failed = rsi_loop._parse_junit_nodeids(bom_xml)
    assert passed == ["pkg/t::ok", "bare"]
    assert failed == ["pkg/t::err", "pkg/t::sk"]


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


@pytest.mark.fast
def test_rsi_collect_static_ast_issues_enforces_code_shape_ratchet(tmp_path: Path) -> None:
    import json

    from _internal.nk_common.code_shape import generate_baseline

    (tmp_path / "scripts").mkdir()
    (tmp_path / "tests").mkdir()
    clean_mod = tmp_path / "scripts" / "clean_mod.py"
    clean_mod.write_text(
        '# [ROLE]: Clean sample.\n"""Clean sample."""\n\n__all__ = ["ok"]\n\n\n'
        "def ok(x: int) -> int:\n    return x + 1\n",
        encoding="utf-8",
    )
    clean_test = tmp_path / "tests" / "test_sample_fast.py"
    clean_test.write_text(
        "def test_uses_eval_fixture():\n    _ = eval('1 + 1')\n", encoding="utf-8"
    )

    cnt_ok, issues_ok = rsi_loop._collect_static_ast_issues(tmp_path, None)
    assert cnt_ok == 2 and issues_ok == []

    heavy_mod = tmp_path / "scripts" / "heavy_mod.py"
    heavy_mod.write_text(
        "def heavy(a: int, b: int, c: int, d: int, e: int) -> int:\n"
        "    total = 0\n"
        "    for i in range(a):\n"
        "        if i > b:\n"
        "            for j in range(c):\n"
        "                if j > d:\n"
        "                    if (i + j) > e and i > 0 or j < 0:\n"
        "                        total += 1\n"
        "                    else:\n"
        "                        total -= 1\n"
        "    return total\n",
        encoding="utf-8",
    )
    bad_test = tmp_path / "tests" / "test_bad_name_fast.py"
    bad_test.write_text("def test_w1_forbidden() -> None:\n    assert True\n", encoding="utf-8")

    cnt_bad, issues_bad = rsi_loop._collect_static_ast_issues(tmp_path, None)
    assert cnt_bad == 4
    by_rule = {item["rule_id"]: item for item in issues_bad}
    assert {"CS-MAX-COGC", "CS-FORBID-TEST-NAME"} <= set(by_rule)
    assert by_rule["CS-MAX-COGC"]["severity"] == "HIGH"
    assert by_rule["CS-FORBID-TEST-NAME"]["severity"] == "HIGH"

    bl_path = tmp_path / "nk_tracking" / "arch_baseline.json"
    bl_path.parent.mkdir(parents=True, exist_ok=True)
    bl_doc = generate_baseline(tmp_path, profile="control-plane", scan_dirs=("scripts", "tests"))
    bl_path.write_text(json.dumps(bl_doc), encoding="utf-8")
    cnt_gf, issues_gf = rsi_loop._collect_static_ast_issues(tmp_path, None)
    assert cnt_gf == 4 and issues_gf == []

    # Lane mode scans staged scripts/ and tests/ without running legacy SAST on tests/.
    lane_tests = tmp_path / ".staging" / "lanes" / "lane_demo" / "tests"
    lane_tests.mkdir(parents=True)
    (lane_tests / "test_lane_bad_fast.py").write_text(
        "def test_w2_lane() -> None:\n    _ = eval('2')\n", encoding="utf-8"
    )
    cnt_ln, issues_ln = rsi_loop._collect_static_ast_issues(tmp_path, "lane_demo")
    assert cnt_ln == 1
    assert [it["rule_id"] for it in issues_ln] == ["CS-FORBID-TEST-NAME"]


@pytest.mark.fast
def test_rsi_code_shape_target_guards_and_hub_scripts_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.rsi_convergence_engine import rsi_loop_cli_helpers as hlp
    from _internal.rsi_convergence_engine import rsi_profile_policy as rpp

    # Ancestor dir named '.staging' must not hide scripts/ or tests/ targets (DEEP-08).
    nested_root = tmp_path / ".staging" / "mirror_hub"
    (nested_root / "scripts").mkdir(parents=True)
    (nested_root / "tests").mkdir(parents=True)
    (nested_root / "scripts" / "m.py").write_text("VALUE = 1\n", encoding="utf-8")
    (nested_root / "tests" / "test_m_fast.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    cs_found, _ = hlp._discover_code_shape_targets(nested_root, None)
    assert len(cs_found) == 2

    # Reparse target is skipped safely (DEEP-11), and worker path uses Hub scripts/ (DEEP-04).
    assert (
        hlp._is_safe_cs_target(
            nested_root / "scripts" / "m.py", nested_root, lambda p: p.name == "m.py"
        )
        is False
    )
    seen_dirs: list[str] = []
    fake_root = tmp_path / "untrusted_root"
    (fake_root / "scripts").mkdir(parents=True)
    monkeypatch.setattr(rpp, "_eval_code_shape_chunk", lambda pay: seen_dirs.append(pay[0]) or [])
    hlp._run_code_shape_reports(fake_root, [("scripts/m.py", b"X = 1\n")], {})
    assert seen_dirs == [str((HUB_ROOT / "scripts").resolve())]
    import pickle

    assert issubclass(pickle.UnpicklingError, hlp._POOL_FALLBACK_ERRORS)
    assert issubclass(pickle.PicklingError, hlp._POOL_FALLBACK_ERRORS)


@pytest.mark.fast
def test_rsi_parse_junit_allows_cdata_doctype_and_blocks_real_decl(tmp_path: Path) -> None:
    cdata_xml = tmp_path / "cdata_html.xml"
    cdata_xml.write_text(
        "<testsuite>"
        '<testcase classname="pkg.t" name="test_ok"/>'
        '<testcase classname="pkg.t" name="test_html">'
        '<failure><![CDATA[<!DOCTYPE html><!ENTITY x "1"><html>err</html>]]></failure>'
        "</testcase>"
        "</testsuite>",
        encoding="utf-8",
    )
    assert rsi_loop._parse_junit_nodeids(cdata_xml) == (
        ["pkg/t::test_ok"],
        ["pkg/t::test_html"],
    )

    real_doctype = tmp_path / "real_doctype.xml"
    real_doctype.write_text(
        '<!DOCTYPE suite><testsuite><testcase classname="pkg.t" name="test_a">'
        "<failure><![CDATA[<!DOCTYPE html>]]></failure></testcase></testsuite>",
        encoding="utf-8",
    )
    assert rsi_loop._parse_junit_nodeids(real_doctype) == ([], [])

    real_entity = tmp_path / "real_entity.xml"
    real_entity.write_text(
        '<!ENTITY x "1"><testsuite><testcase classname="pkg.t" name="test_b">'
        "<failure><![CDATA[safe]]></failure></testcase></testsuite>",
        encoding="utf-8",
    )
    assert rsi_loop._parse_junit_nodeids(real_entity) == ([], [])


@pytest.mark.fast
def test_rsi_parse_junit_enforces_size_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.rsi_convergence_engine import rsi_loop_cli_helpers as hlp

    assert hlp._MAX_JUNIT_XML_BYTES == 10 * 1024 * 1024
    monkeypatch.setattr(hlp, "_MAX_JUNIT_XML_BYTES", 128)
    big_xml = tmp_path / "big.xml"
    big_xml.write_text(
        '<testsuite><testcase classname="pkg.t" name="' + ("a" * 200) + '"/></testsuite>',
        encoding="utf-8",
    )
    assert rsi_loop._parse_junit_nodeids(big_xml) == ([], [])
    small_xml = tmp_path / "small.xml"
    small_xml.write_text(
        '<testsuite><testcase classname="t" name="ok"/></testsuite>',
        encoding="utf-8",
    )
    assert rsi_loop._parse_junit_nodeids(small_xml) == (["t::ok"], [])


@pytest.mark.fast
def test_rsi_parse_junit_cdata_edge_cases_and_no_redos(tmp_path: Path) -> None:
    import time

    from _internal.rsi_convergence_engine import rsi_loop_cli_helpers as hlp

    bomb = b"<![CDATA[" * 4000
    t0 = time.perf_counter()
    assert hlp._has_unsafe_xml_decl(bomb) is False
    assert (time.perf_counter() - t0) < 0.5
    bomb_xml = tmp_path / "bomb.xml"
    bomb_xml.write_bytes(bomb)
    assert rsi_loop._parse_junit_nodeids(bomb_xml) == ([], [])

    unclosed_dt = b"<![CDATA[unclosed <!DOCTYPE foo><testsuite/>"
    assert hlp._has_unsafe_xml_decl(unclosed_dt) is True
    unclosed_xml = tmp_path / "unclosed_dt.xml"
    unclosed_xml.write_bytes(unclosed_dt)
    assert rsi_loop._parse_junit_nodeids(unclosed_xml) == ([], [])

    split_xml = tmp_path / "split_cdata.xml"
    split_xml.write_bytes(
        b'<testsuite><testcase classname="pkg.t" name="test_split">'
        b"<failure><![CDATA[a]]]]><![CDATA[>b]]></failure>"
        b"</testcase></testsuite>"
    )
    assert rsi_loop._parse_junit_nodeids(split_xml) == ([], ["pkg/t::test_split"])

    comment_dt = (
        b"<!-- <![CDATA[ --><!DOCTYPE foo><!-- ]]> -->"
        b'<testsuite><testcase classname="pkg.t" name="ok"/></testsuite>'
    )
    assert hlp._has_unsafe_xml_decl(comment_dt) is False
    comment_xml = tmp_path / "comment_dt.xml"
    comment_xml.write_bytes(comment_dt)
    assert rsi_loop._parse_junit_nodeids(comment_xml) == ([], [])


@pytest.mark.fast
def test_rsi_parse_junit_exact_size_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.rsi_convergence_engine import rsi_loop_cli_helpers as hlp

    base = b'<testsuite><testcase classname="t" name="ok"/></testsuite>'
    limit = len(base)
    monkeypatch.setattr(hlp, "_MAX_JUNIT_XML_BYTES", limit)
    exact_xml = tmp_path / "exact.xml"
    exact_xml.write_bytes(base)
    assert rsi_loop._parse_junit_nodeids(exact_xml) == (["t::ok"], [])
    over_xml = tmp_path / "over.xml"
    over_xml.write_bytes(base + b" ")
    assert rsi_loop._parse_junit_nodeids(over_xml) == ([], [])
