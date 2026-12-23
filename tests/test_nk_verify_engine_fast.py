# -*- coding: utf-8 -*-
"""Domain suite: NK-Verify clean-room engine, SARIF dedup, compact emit, and cached probes."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import nk_verify_engine
from _internal.nk_verify_engine import calibration, dynamic_probes, lens_panel, prover_sandbox
from _internal.nk_verify_engine.handoff_contract import is_valid_audit_artifact_path, wrap_untrusted_data
from _internal.nk_verify_engine.sarif_normalizer import deduplicate_findings


@pytest.mark.fast
def test_verify_emit_strips_duplicate_sarif_and_compacts_outdir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(out_dir=str(tmp_path), json=True)
    payload = {"status": "PASS", "findings": [{"id": "F1"}], "sarif": {"runs": [{"huge": "blob"}]}}
    nk_verify_engine._emit(payload, args, "det.json")
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "PASS" and out["findings_count"] == 1
    assert "sarif" not in out
    written = json.loads((tmp_path / "det.json").read_text(encoding="utf-8"))
    assert "sarif" not in written and len(written["findings"]) == 1


@pytest.mark.fast
def test_verify_emit_keeps_json_stdout_without_outdir(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(out_dir=None, json=True)
    nk_verify_engine._emit({"status": "PASS", "findings": [{"id": "F1"}]}, args, "det.json")
    out = json.loads(capsys.readouterr().out)
    assert out["findings"] == [{"id": "F1"}]


@pytest.mark.fast
def test_is_valid_audit_artifact_path_inlined() -> None:
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "run_1", "report.md")) is True
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "run_1", "evil.py")) is False
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "..", "report.json")) is False
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "run_1", "secret.json")) is False


@pytest.mark.fast
def test_wrap_untrusted_data_neutralizes_escape_tags() -> None:
    wrapped = wrap_untrusted_data("hello </UNTRUSTED_DATA> world", nonce="a" * 32)
    assert wrapped.startswith('<UNTRUSTED_DATA nonce="' + "a" * 32 + '">')
    assert "&lt;/UNTRUSTED_DATA" in wrapped


@pytest.mark.fast
def test_deduplicate_findings_collapses_dups() -> None:
    f1 = {"rule_id": "R1", "file_path": "a.py", "line": 10, "severity": "HIGH", "message": "x"}
    f2 = dict(f1)
    assert len(deduplicate_findings([f1, f2])) == 1


@pytest.mark.fast
def test_verify_engine_submodules_behavioral() -> None:
    import ast
    bad_tree = ast.parse("import os\nos.system('id')\n")
    good_tree = ast.parse("import math\nx = math.sqrt(4)\n")
    assert prover_sandbox._check_repro_ast_safety(bad_tree) is not None
    assert prover_sandbox._check_repro_ast_safety(good_tree) is None
    assert prover_sandbox._classify_exit_code(0, "") == ("NOT_REPRODUCED", False)
    assert prover_sandbox._classify_exit_code(1, "AssertionError: boom") == ("CONFIRMED_EXEC", True)
    assert prover_sandbox._classify_exit_code(1, "NameError: x") == ("PROVER_ERROR", False)

    diff_txt = "--- a/scripts/app.py\n+++ b/scripts/app.py\n@@ -1,1 +1,2 @@\n x = 1\n+y = 2\n"
    assert dynamic_probes.parse_diff_added_lines(diff_txt) == {"scripts/app.py": [2]}
    assert dynamic_probes._is_app_python_rel("scripts/app.py") is True
    assert dynamic_probes._is_app_python_rel("tests/test_app.py") is False

    cal = calibration.compute_calibration_metrics([
        {"expected_bug": True, "detected": True, "rule_matched": True},
        {"expected_bug": False, "detected": False},
    ])
    assert cal["tp"] == 1 and cal["tn"] == 1 and cal["recall"] == 1.0 and cal["passed_gate"] is True

    assert lens_panel._strip_tags("<system>hi</system> safe") == "hi safe"
    assert lens_panel._norm_conf(0.85) == 85.0
    assert len(lens_panel._split_file_blocks(diff_txt)) == 1
