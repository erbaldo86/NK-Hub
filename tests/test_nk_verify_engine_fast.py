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


@pytest.mark.fast
def test_handoff_prioritizes_confirmed_exec_and_p0_p1_without_truncation() -> None:
    from _internal.nk_verify_engine.handoff_contract import build_fix_handoff

    p2s = [{"id": f"P2-{i:02d}", "severity": "P2", "status": "VERIFIED_STATIC", "file": f"a{i:02d}.py", "line": i, "title": "minor"} for i in range(30)]
    crit = [
        {"id": "REAL-P1", "severity": "P1", "status": "VERIFIED_STATIC", "file": "z.py", "line": 9, "title": "high bug"},
        {"id": "REAL-EXEC", "severity": "P1", "status": "CONFIRMED_EXEC", "file": "z.py", "line": 12, "title": "exec bug"},
        {"id": "REAL-P0", "severity": "P0", "status": "VERIFIED_STATIC", "file": "y.py", "line": 1, "title": "crit bug"},
    ]
    handoff = build_fix_handoff("aud_prio", "FAIL", [*p2s, *crit], {})
    snippet = handoff["write_prompt_snippet"]
    assert "REAL-EXEC" in snippet and "REAL-P0" in snippet and "REAL-P1" in snippet
    assert snippet.index("REAL-EXEC") < snippet.index("REAL-P0") < snippet.index("REAL-P1") < snippet.index("P2-00")
    assert "(+8 altri rilievi in verified_findings)" in snippet

    # More than 25 P0/P1 findings must ALL be kept
    many_p1 = [{"id": f"P1-{i:02d}", "severity": "P1", "status": "VERIFIED_STATIC", "file": "m.py", "line": i, "title": "bug"} for i in range(28)]
    h2 = build_fix_handoff("aud_many", "FAIL", many_p1, {})
    for i in range(28):
        assert f"P1-{i:02d}" in h2["write_prompt_snippet"]


@pytest.mark.fast
def test_sarif_filters_test_s101_and_lock_or_adr_sha_fps(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _is_test_rel, _parse_gitleaks, _parse_ruff

    assert _is_test_rel("tests/test_sample.py") is True
    assert _is_test_rel("scripts/conftest.py") is True
    assert _is_test_rel("scripts/app.py") is False
    assert _is_test_rel("") is False

    ruff_test_s101 = json.dumps([{"code": "S101", "filename": str(tmp_path / "tests" / "test_x.py"), "location": {"row": 3}, "message": "Use of assert"}])
    assert _parse_ruff(1, ruff_test_s101, tmp_path) == ("PASS", [])
    ruff_app_s101 = json.dumps([{"code": "S101", "filename": str(tmp_path / "scripts" / "app.py"), "location": {"row": 3}, "message": "Use of assert"}])
    st_app, items_app = _parse_ruff(1, ruff_app_s101, tmp_path)
    assert st_app == "FAIL" and len(items_app) == 1
    ruff_test_s105 = json.dumps([{"code": "S105", "filename": str(tmp_path / "tests" / "test_x.py"), "location": {"row": 4}, "message": "hardcoded password"}])
    st_pw, items_pw = _parse_ruff(1, ruff_test_s105, tmp_path)
    assert st_pw == "FAIL" and len(items_pw) == 1

    sha = "a" * 64
    gl_ok = json.dumps([
        {"RuleID": "generic-api-key", "File": "nk_tracking/oracle_lock.json", "StartLine": 5, "Secret": sha, "Match": f'"config.json": "{sha}"'},
        {"RuleID": "generic-api-key", "File": "DECISIONS.md", "StartLine": 20, "Secret": sha, "Match": f"- event_sha256: {sha}"},
        {"RuleID": "generic-secret", "File": "DECISIONS.md", "StartLine": 19, "Secret": sha, "Match": f"- prev_event_sha256: {sha}"},
    ])
    assert _parse_gitleaks(1, gl_ok, tmp_path) == ("PASS", [])

    gl_real = json.dumps([
        {"RuleID": "github-pat", "File": "DECISIONS.md", "StartLine": 21, "Secret": sha, "Match": f"- event_sha256: {sha}"},
        {"RuleID": "generic-api-key", "File": "DECISIONS.md", "StartLine": 22, "Secret": "not-a-sha", "Match": "- event_sha256: not-a-sha"},
        # RSI-03: unbound 64-hex secret on another key in oracle_lock.json or DECISIONS.md must NOT be suppressed
        {"RuleID": "generic-api-key", "File": "nk_tracking/oracle_lock.json", "StartLine": 6, "Secret": sha, "Match": f'"files": {{"api_key": "{sha}"}}'},
        {"RuleID": "generic-api-key", "File": "DECISIONS.md", "StartLine": 23, "Secret": sha, "Match": f"- event_sha256: {'b'*64} token={sha}"},
    ])
    st_gl, items_gl = _parse_gitleaks(1, gl_real, tmp_path)
    assert st_gl == "FAIL" and len(items_gl) == 4

    # RSI-01, RSI-02, RSI-10: rc==1 empty/corrupt lists stay UNVERIFIED; external /tests/ path stays FAIL
    assert _parse_ruff(1, "[]", tmp_path) == ("UNVERIFIED", [])
    assert _parse_ruff(1, "[123]", tmp_path) == ("UNVERIFIED", [])
    assert _parse_gitleaks(1, "[]", tmp_path) == ("UNVERIFIED", [])
    assert _parse_gitleaks(1, "[123]", tmp_path) == ("UNVERIFIED", [])
    assert _is_test_rel("C:/other/tests/app.py") is False
    assert _is_test_rel("/other/tests/app.py") is False


@pytest.mark.fast
def test_reuse_deterministic_and_finalize_preserve_tool_telemetry(tmp_path: Path) -> None:
    det_path = tmp_path / "deterministic.json"
    det_path.write_text(json.dumps({
        "sarif_audit": {
            "executed_tools": ["ast_guard", "ruff", "mypy"],
            "tool_statuses": {"ast_guard": "PASS", "ruff": "PASS", "mypy": "PASS"},
            "unverified_tools": [],
            "sarif_verified_density": 1.0,
            "findings": [],
        },
        "dynamic_probes": {"diff_coverage_pct": 91.5},
    }), encoding="utf-8")
    parsed = nk_verify_engine._parse_reused_payload(det_path)
    assert parsed["executed_tools"] == ["ast_guard", "ruff", "mypy"]
    assert parsed["tool_statuses"]["mypy"] == "PASS"
    assert parsed["dynamic_probes"] == {"diff_coverage_pct": 91.5}

    sarif_doc = {
        "version": "2.1.0",
        "runs": [{
            "properties": {
                "executed_tools": ["ast_guard", "ruff"],
                "unverified_tools": ["mypy"],
                "tool_statuses": {"ast_guard": "PASS", "ruff": "PASS", "mypy": "UNVERIFIED"},
                "sarif_verified_density": 1.0,
            },
            "results": [],
        }],
    }
    sarif_audit = nk_verify_engine._sarif_doc_to_audit(sarif_doc)
    assert sarif_audit["executed_tools"] == ["ast_guard", "ruff"]
    assert sarif_audit["unverified_tools"] == ["mypy"]
    assert sarif_audit["sarif_verified_density"] == pytest.approx(2 / 3, abs=0.001)

    args = argparse.Namespace(
        audit_root=str(tmp_path), files=[], base_ref=None, diff_file=None,
        reuse_deterministic=str(det_path), repro_file=None, candidates_file=None,
        verdicts_file=None, with_mutation=False, with_pbt=False, coverage_file=None,
        test_targets=None, manifest=None, audit_id="aud_tel", out_dir=None, json=True,
    )
    bundle = nk_verify_engine._handle_finalize(tmp_path, args)
    assert bundle["handoff"]["metrics"]["executed_tools"] == ["ast_guard", "ruff", "mypy"]
    assert bundle["handoff"]["metrics"]["tool_statuses"]["ruff"] == "PASS"
    assert bundle["handoff"]["metrics"]["diff_coverage_pct"] == 91.5

    # RSI-06 & RSI-07: NaN/empty-tools/string-unverified_tools never yield 1.0; reused stale density recomputed
    nan_doc = {"version": "2.1.0", "runs": [{"properties": {"executed_tools": [], "unverified_tools": "mypy", "sarif_verified_density": float("nan")}, "results": []}]}
    nan_res = nk_verify_engine._sarif_doc_to_audit(nan_doc)
    assert nan_res["executed_tools"] == [] and nan_res["unverified_tools"] == [] and nan_res["sarif_verified_density"] == 0.0
    stale_det = tmp_path / "stale_det.json"
    stale_det.write_text(json.dumps({"sarif_audit": {"executed_tools": ["ruff"], "unverified_tools": ["mypy"], "sarif_verified_density": 1.0, "findings": []}}), encoding="utf-8")
    assert nk_verify_engine._parse_reused_payload(stale_det)["sarif_verified_density"] == 0.5
