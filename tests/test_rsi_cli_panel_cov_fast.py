# -*- coding: utf-8 -*-
"""Fast branch coverage tests for RSI CLI, CoVe flag scanner, rsi_loop helpers & blind panel."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any, Dict

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.nk_common.command_ledger import sign_report_payload
from _internal.rsi_convergence_engine import blind_panel_diff as bpd
from _internal.rsi_convergence_engine import blind_verifier_panel as bvp
from _internal.rsi_convergence_engine import cli_cove_scanner as ccs
from _internal.rsi_convergence_engine import intake_trace as itrace
from _internal.rsi_convergence_engine import rsi_cli as rcli
from _internal.rsi_convergence_engine import rsi_loop_cli_helpers as rlch
from _internal.rsi_convergence_engine.overlay_and_epistemic import resolve_candidate_impl

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


@pytest.fixture(autouse=True)
def _isolate_rsi_cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(la / "report_signing_hmac.key"))
    monkeypatch.setenv("NK_HOLDOUT_DIR", str(la / "holdout"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_cli_cove_scanner_flag_extraction_and_md_audit(tmp_path: Path) -> None:
    ws = tmp_path / "cove_ws"
    scr = _write_text(
        ws / "scripts" / "demo_tool.py",
        'import argparse\nFLAG = "--extra-opt=1"\n'
        'p = argparse.ArgumentParser()\np.add_argument("--verify")\n',
    )
    _write_text(
        ws / "scripts" / "_internal" / "demo_tool" / "sub.py",
        'SUB_FLAG = "--sub-check"\n',
    )
    flags = ccs.extract_script_supported_flags_impl(scr)
    assert {"--help", "--verify", "--extra-opt", "--sub-check"}.issubset(flags)
    assert ccs.extract_script_supported_flags_impl(ws / "scripts" / "missing.py") == set()

    tail = ccs.extract_cove_args_tail('run `demo_tool.py --verify "a && b" --ok` next', 5, 17)
    assert "--verify" in tail and "--ok" in tail

    _write_text(
        ws / ".agents" / "skills" / "Demo" / "SKILL.md",
        "Run `scripts/demo_tool.py --verify --sub-check`.\n"
        "Bad `scripts/demo_tool.py --bogus-flag --*`.\n"
        "Missing `scripts/no_such_tool.py --flag`.\n",
    )
    eng = types.SimpleNamespace(
        workspace_root=ws,
        _resolve_candidate=resolve_candidate_impl,
        _extract_script_supported_flags=ccs.extract_script_supported_flags_impl,
    )
    res = ccs.verify_cli_flags_cove_impl(eng, root_dir=ws)
    assert res["passed"] is False
    assert res["checked_flags_count"] == 5
    assert len(res["invalid_flags"]) == 3


def test_rsi_cli_helpers_parser_dispatch_and_vibe_print(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "cli_ws"
    (ws / ".agents").mkdir(parents=True)
    assert rcli._resolve_vibe_target(ws, "custom.py") == "custom.py"
    assert rcli._resolve_vibe_target(ws, ".") == str(ws / ".agents")
    _write_text(ws / ".staging" / "x.py", "X = 1\n")
    assert rcli._resolve_vibe_target(ws, ".") == str(ws)

    assert rcli._load_cli_test_report(None) is None
    with pytest.raises(ValueError):
        rcli._load_cli_test_report(str(ws / "missing.json"))
    with pytest.raises(ValueError):
        rcli._load_cli_test_report(str(_write_text(ws / "bad.json", "{bad")))
    with pytest.raises(ValueError):
        rcli._load_cli_test_report(str(_write_text(ws / "list.json", "[1]")))
    assert rcli._load_cli_test_report(str(_write_text(ws / "ok.json", '{"passed": true}'))) == {
        "passed": True
    }

    rc_v = rcli._print_vibe_result(
        {
            "passed": False,
            "status": "REFINING",
            "delta_k": 2,
            "fitness_q": 50.0,
            "elapsed_ms": 1.0,
            "violations": ["v1"],
        },
        as_json=False,
    )
    rc_e = rcli._print_verify_result(
        {
            "passed": False,
            "status": "UNMEASURED",
            "profile": "code_rsi",
            "delta_k": 0,
            "fitness_q": 0.0,
            "violations": ["u1"],
        },
        ws,
        as_json=False,
    )
    out = capsys.readouterr().out
    assert (rc_v, rc_e) == (1, 2)
    assert "RSI-VIBE-CHECK" in out and "RSI-VERIFY" in out


def test_rsi_cli_end_to_end_dispatch_modes(tmp_path: Path) -> None:
    ws = tmp_path / "e2e_cli"
    _write_text(ws / "scripts" / "ok.py", "X = 1\n")

    class _FakeEngine:
        def __init__(self, workspace_root: Path, root: Path) -> None:
            self.workspace_root = workspace_root
            self.root = root

        def run_vibe_check(self, **kw: Any) -> Dict[str, Any]:
            return {
                "passed": True,
                "status": "VIBE_STATIC_PASS",
                "delta_k": 0,
                "fitness_q": 100.0,
                "elapsed_ms": 1.0,
                "violations": [],
                "target": kw.get("target_path"),
            }

        def emit_gt14_bundle(self, **kw: Any) -> Dict[str, Any]:
            return {
                "passed": True,
                "status": "PASS",
                "probes_executed": 5,
                "bundle_path": str(kw.get("output_path") or "b.json"),
                "elapsed_ms": 2.0,
            }

        def verify_ecosystem(self, **kw: Any) -> Dict[str, Any]:
            return {
                "passed": True,
                "status": "CONVERGED_OPTIMAL",
                "profile": kw.get("profile", "code_rsi"),
                "delta_k": 0,
                "fitness_q": 100.0,
                "violations": [],
            }

    assert rcli.run_rsi_cli_impl(_FakeEngine, ["--root", str(ws), "--vibe-check", "--json"]) == 0
    assert (
        rcli.run_rsi_cli_impl(_FakeEngine, ["--root", str(ws), "--emit-gt14-bundle", "--json"]) == 0
    )
    assert rcli.run_rsi_cli_impl(_FakeEngine, ["--root", str(ws), "--verify", "--json"]) == 0
    assert rcli.run_rsi_cli_impl(_FakeEngine, ["--root", str(ws), "--verify-canary"]) == 1
    assert (
        rcli.run_rsi_cli_impl(
            _FakeEngine,
            ["--root", str(ws), "--verify", "--test-report", str(ws / "no.json"), "--json"],
        )
        == 1
    )


def test_rsi_loop_cli_helpers_ast_locks_junit_and_sbfl(tmp_path: Path) -> None:
    ws = tmp_path / "loop_ws"
    _write_text(ws / "scripts" / "bad.py", "def f(x):\n    eval(x)\n")
    _write_text(ws / ".staging" / "lanes" / "l1" / "scripts" / "lane_ok.py", "A = 1\n")

    cnt, issues = rlch.collect_static_ast_issues(ws, lane_id=None)
    assert cnt == 1 and len(issues) >= 1
    cnt_l, issues_l = rlch.collect_static_ast_issues(ws, lane_id="l1")
    assert (cnt_l, issues_l) == (1, [])

    assert rlch.check_locks_component(ws, strict=False) == (False, [])
    _write_text(ws / "nk_tracking" / "oracle_lock.json", "{corrupt")
    present, l_errs = rlch.check_locks_component(ws, strict=True)
    assert present is True and len(l_errs) >= 2
    assert rlch.check_ecosystem_registry(ws)[0] is False

    xml_p = _write_text(
        ws / "junit.xml",
        "<testsuite>"
        '<testcase classname="tests.test_a" name="test_ok"/>'
        '<testcase classname="tests.test_a" name="test_fail"><failure/></testcase>'
        '<testcase classname="tests.test_a" name="test_sk"><skipped/></testcase>'
        "</testsuite>",
    )
    assert rlch.parse_junit_nodeids(xml_p) == (
        ["tests/test_a::test_ok"],
        ["tests/test_a::test_fail"],
    )
    assert rlch.parse_junit_nodeids(ws / "missing.xml") == ([], [])

    _write_text(ws / "tests" / "test_a.py", "def test_ok():\n    assert 1 == 1\n")
    assert (
        rlch.normalize_sbfl_nodeid(ws, "tests/test_a/Cls::test_ok")
        == "tests/test_a.py::Cls::test_ok"
    )
    _, _, summary_cls = rlch.import_sbfl_runtime()
    summ = rlch.build_sbfl_run_summary(
        ["tests/test_a.py::test_fail"], ["tests/test_a.py::test_ok"], summary_cls, root=ws
    )
    assert (summ.passed_count, summ.failed_count) == (1, 1)


def test_rsi_loop_default_gates_and_panel_receipt_validation(tmp_path: Path) -> None:
    ws = tmp_path / "gate_ws"
    ws.mkdir()
    meas, unmeas, failed, _ = rlch.evaluate_default_gate_components(
        ws,
        lane_id=None,
        strict=True,
        with_ecosystem=True,
        ast_collector=lambda _r, _l: (0, []),
        locks_checker=lambda _r, strict=False: (False, []),
        eco_checker=lambda _r: (False, {"error": "drift"}),
    )
    assert "workspace_root" in failed
    assert "ecosystem_registry" in failed
    assert {"ast_guard", "oracle_governance_locks"}.issubset(set(unmeas))
    assert "adr_invariants" in meas

    r1_doc = sign_report_payload(
        "blind_panel",
        {
            "reviewer_slot": 1,
            "reviewer_id": "rev1",
            "verdict": "PASS",
            "staging_manifest_sha256": "a" * 64,
        },
        ws,
        "",
    )
    r2_doc = sign_report_payload(
        "blind_panel",
        {
            "reviewer_slot": 1,
            "reviewer_id": "rev1",
            "verdict": "PASS",
            "staging_manifest_sha256": "b" * 64,
        },
        ws,
        "",
    )
    p1 = _write_text(ws / "r1.json", json.dumps(r1_doc))
    p2 = _write_text(ws / "r2.json", json.dumps(r2_doc))
    p_bad = _write_text(ws / "bad.json", "[1, 2]")
    verdicts, errs = rlch.validate_panel_receipts(
        ws,
        [str(p1), str(p1), str(p2), str(p_bad)],
        require_hmac=True,
        expected_staging_manifest_sha256="a" * 64,
    )
    assert len(verdicts) == 2
    assert len(errs) >= 4


def test_blind_panel_diff_and_intake_trace_helpers(tmp_path: Path) -> None:
    ws = tmp_path / "bp_ws"
    _write_text(ws / "tests" / "test_clean.py", "def test_a():\n    assert 2 == 2\n")
    _write_text(
        ws / "nk_tracking" / "intake_spec.json",
        json.dumps({"requirements": [{"id": "REQ-01", "text": "System validates input"}]}),
    )
    _write_text(
        ws / "tests" / "test_req.py", "def test_req01():\n    # REQ-01\n    assert 3 == 3\n"
    )
    tr_res = itrace.audit_intake_traceability(ws, require_spec=True)
    assert "passed" in tr_res
    dn_res = itrace.audit_overlay_monkeypatch_density(ws)
    assert dn_res["passed"] is True

    agg = bvp.run_blind_panel_aggregate_cli(
        json.dumps(
            [
                {
                    "reviewer_id": "r1",
                    "verdict": "PASS",
                    "blocking_count": 0,
                    "confidence": 0.9,
                    "findings": [],
                },
                {
                    "reviewer_id": "r2",
                    "verdict": "PASS",
                    "blocking_count": 0,
                    "confidence": 0.95,
                    "findings": [],
                },
            ]
        ),
        min_quorum=2,
        out_report=str(ws / "panel_out.json"),
        workspace_root=ws,
    )
    assert (agg["passed"], (ws / "panel_out.json").is_file()) == (True, True)
    assert "<passive_diff_data>" in bpd.sanitize_passive_diff_data("+x = 1\n")
