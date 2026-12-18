# -*- coding: utf-8 -*-
"""Test unitari L1 per esclusioni DECISIONS.md in eco_audits.py (W3a / G5)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast, pytest.mark.grid_g5]


def _check_r2b_intake_trace_ok(tmp_path: Path) -> bool:
    from _internal.rsi_convergence_engine import intake_trace as it

    ws = tmp_path / "r2b_it"
    (ws / "api" / "src").mkdir(parents=True)
    (ws / "api" / "tests").mkdir(parents=True)
    (ws / "nk_project.json").write_text("[]", encoding="utf-8")
    miss = it._parse_project_intake_spec(ws / "miss.json")
    arr_spec = it._parse_project_intake_spec(ws / "nk_project.json")
    (ws / "empty_spec.json").write_text(json.dumps({"intake_spec": {"other": 1}}), encoding="utf-8")
    (ws / "req_spec.json").write_text(json.dumps({"intake_spec": {"requirements": [{"id": "R-Q"}]}}), encoding="utf-8")
    empty_spec = it._parse_project_intake_spec(ws / "empty_spec.json")
    req_spec = it._parse_project_intake_spec(ws / "req_spec.json")
    (ws / "nk_project.json").write_text(json.dumps({"backend_dir": "api/src", "intake_spec": {"mandatory_ids": ["R-UT", "R-WARN"]}}), encoding="utf-8")
    spec, src, err = it.load_intake_spec_for_workspace(ws)
    (ws / "api" / "tests" / "test_ut.py").write_text(
        'import pytest, unittest\nclass T(unittest.TestCase):\n'
        '    @pytest.mark.nk_trace("R-UT")\n    def test_u(self): self.assertEqual(1, 1)\n'
        '@pytest.mark.nk_trace("R-WARN")\ndef test_w():\n    with pytest.warns(UserWarning): pass\n'
        '@pytest.mark.nk_trace("R-SK")\ndef test_s(): pytest.skip("x")\n',
        encoding="utf-8",
    )
    res = it.audit_intake_traceability(ws)
    return (
        miss is None and arr_spec is None and empty_spec is None and req_spec is not None and err is None
        and src is not None and spec is not None and res["covered_ids"] == ["R-UT", "R-WARN"]
        and res["trivial_tests"] == ["test_ut.py::test_s"]
    )


def test_w3a_g5_eco_audits_ste100_and_decisions_exclusion(tmp_path: Path) -> None:
    """Verifica rami _should_check_ste100, _is_active_audit_doc e intake_trace R2-B (C-092)."""
    ea = importlib.import_module("_internal.rsi_convergence_engine.eco_audits")
    assert ea._should_check_ste100(tmp_path / "DECISIONS.md", "[RULE-STE100]", "DECISIONS.md", "ste100_rsi", True) is False
    assert ea._should_check_ste100(tmp_path / "note.md", "plain", "note.md", "other", True) is False
    assert ea._should_check_ste100(tmp_path / "PATCH_NOTES.md", "plain", "PATCH_NOTES.md", "other", True) is False
    assert ea._should_check_ste100(tmp_path / "note.md", "plain", "note.md", "other", False) is False
    assert ea._should_check_ste100(tmp_path / "SKILL.md", "plain", "SKILL.md", "other", False) is True
    assert ea._should_check_ste100(tmp_path / ".agents/skills/x/README.md", "plain", ".agents/skills/x/README.md", "other", True) is False
    assert ea._should_check_ste100(tmp_path / ".agents/skills/x/SKILL.md", "1.0.0-Generation", ".agents/skills/x/SKILL.md", "other", True) is True
    assert ea._is_active_audit_doc("DECISIONS.md", "DECISIONS.md", False, False, True) is False
    assert _check_r2b_intake_trace_ok(tmp_path) is True


def test_wv0_report_sanitizers_dast_unverified_and_strict_ci() -> None:
    """[W-V0][R3] Verifica audit_dast_report_payload con PASS_WITH_UNVERIFIED e strict_ci."""
    from _internal.rsi_convergence_engine import report_sanitizers as rs

    dast_unv = {
        "status": "PASS_WITH_UNVERIFIED", "passed": True, "exit_code": 0,
        "timed_out": False, "memory_exceeded": False,
        "holdout_verification": {"executed": True, "passed": True, "f_holdout": 0},
        "ast_guard": {"executed": True, "passed": True},
        "pytest": {"executed": True, "passed": True},
        "appsec": {"executed": True, "passed": None, "status": "UNVERIFIED", "reason": "TOOL_MISSING"},
    }
    assert rs.audit_dast_report_payload(dast_unv, strict_ci=False)["passed"] is True
    assert rs.audit_dast_report_payload(dast_unv, strict_ci=True)["passed"] is False
    assert rs.audit_dast_report_payload({**dast_unv, "pytest": {"executed": True, "passed": None, "status": "UNVERIFIED"}}, strict_ci=False)["passed"] is False


def test_wv0_report_sanitizers_sast_unverified_and_strict_ci() -> None:
    """[W-V0][R3] Verifica audit_sast_report_payload con UNVERIFIED/TOOL_MISSING e strict_ci."""
    from _internal.rsi_convergence_engine import report_sanitizers as rs

    sast_unv = {"status": "UNVERIFIED", "passed": None, "total_violations": 0, "files_scanned": 3}
    sast_miss = {"status": "TOOL_MISSING", "passed": None, "sast_critical": 0}
    res_unv = rs.audit_sast_report_payload(sast_unv, strict_ci=False)
    res_miss = rs.audit_sast_report_payload(sast_miss, strict_ci=False)
    assert res_unv["passed"] is None and res_unv["status"] == "UNVERIFIED"
    assert rs.audit_sast_report_payload(sast_unv, strict_ci=True)["passed"] is False
    assert res_miss["passed"] is None and res_miss["status"] == "TOOL_MISSING"
    assert rs.audit_sast_report_payload(sast_miss, strict_ci=True)["passed"] is False
    assert rs.audit_sast_report_payload({**sast_unv, "total_violations": 2}, strict_ci=False)["passed"] is False


def test_wave2_ecosystem_verify_hard_fails_empty_measured_components(tmp_path: Path) -> None:
    """Verifica hard-fail in ecosystem_verify quando measured_components == []."""
    from _internal.rsi_convergence_engine import RSIDefectVector, RSIIterationRecord, ecosystem_verify as ev

    assert ev._resolve_ecosystem_status_and_pass([], [], 0, 100.0, {"workspace_clean_hygiene": {"passed": True}}, {"g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS"}, measured_components=[]) == ("FAIL", False)
    viols: list[str] = []
    out = ev.finalize_ecosystem_verify_ext(
        type("_E", (), {"append_telemetry_record": lambda *_a: None})(),
        tmp_path, "code_rsi", RSIDefectVector(), 0, 100.0, "a" * 64,
        {"q_v2": 100.0, "g_hard": 1, "delta_hard": 0, "gaming_penalty": 0.0, "certification_tier": "CERTIFIED_PASS", "sort_key": [1], "has_python_diff": False},
        "CONVERGED_OPTIMAL", True, False, [], [], {}, viols, [], RSIIterationRecord, 1,
    )
    assert out["passed"] is False and out["status"] == "FAIL" and "empty_measured_components" in out["violations"]
