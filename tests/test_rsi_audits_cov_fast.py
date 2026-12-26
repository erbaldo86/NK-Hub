# -*- coding: utf-8 -*-
"""Fast branch coverage tests for RSI report payload audits, vibe check & SAST AST scanner."""

from __future__ import annotations

import math
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.rsi_convergence_engine import report_payload_audits as rpa
from _internal.rsi_convergence_engine import sast_ast_scanner as sas
from _internal.rsi_convergence_engine import vibe_check_runner as vcr
from _internal.rsi_convergence_engine.overlay_and_epistemic import (
    load_staging_deleted_set_impl,
    resolve_candidate_impl,
)

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_rpa_numeric_helpers_and_json_report_loader(tmp_path: Path) -> None:
    assert rpa._is_valid_num_dast(True) is False
    assert rpa._is_valid_num_dast(5) is True
    assert rpa._is_valid_num_dast(math.nan) is False
    assert rpa._as_nonneg_int_dast(-1) is None
    assert rpa._as_nonneg_int_dast(3.0) == 3
    assert rpa._exit_code_ok_dast({}, allow_none=True) is True
    assert rpa._exit_code_ok_dast({"exit_code": 0}) is True
    assert rpa._exit_code_ok_dast({"exit_code": True}) is False

    pl_none, early_none = rpa._load_json_report_dict(None, "TEST")
    assert (pl_none, early_none["skipped"]) == (None, True)
    assert rpa._load_json_report_dict(tmp_path / "missing.json", "TEST")[1]["passed"] is False

    bad_j = _write_text(tmp_path / "bad.json", "{corrupt")
    assert rpa._load_json_report_dict(bad_j, "TEST")[1]["passed"] is False
    list_j = _write_text(tmp_path / "list.json", "[1, 2]")
    assert rpa._load_json_report_dict(list_j, "TEST")[1]["passed"] is False


def test_rpa_mutation_and_sast_report_audits() -> None:
    assert rpa.audit_mutation_report_payload({"budget_exhausted": True})["passed"] is False
    assert rpa.audit_mutation_report_payload({"dry_run": True})["passed"] is False
    assert rpa.audit_mutation_report_payload({"status": "FAIL"})["passed"] is False
    assert rpa.audit_mutation_report_payload({"min_kill_rate": math.nan})["passed"] is False
    assert (
        rpa.audit_mutation_report_payload(
            {"kill_rate": 0.9, "mutants_total": 10, "mutants_killed": 5, "passed": True}
        )["passed"]
        is False
    )
    assert (
        rpa.audit_mutation_report_payload(
            {"kill_rate": 0.5, "mutants_total": 10, "mutants_killed": 5, "passed": True}
        )["passed"]
        is False
    )
    ok_mut = rpa.audit_mutation_report_payload(
        {
            "status": "PASS",
            "passed": True,
            "kill_rate": 0.9,
            "mutants_total": 10,
            "mutants_killed": 9,
        }
    )
    assert (ok_mut["passed"], ok_mut["high_findings"]) == (True, 0)

    assert rpa.audit_sast_report_payload({"dry_run": True})["passed"] is False
    assert rpa.audit_sast_report_payload({"sast_critical": -1})["passed"] is False
    assert (
        rpa.audit_sast_report_payload({"sast_critical": 0, "sast_taint": "bad"})["passed"] is False
    )
    unv_sast = rpa.audit_sast_report_payload({"status": "UNVERIFIED", "violations": []})
    assert (unv_sast["passed"], unv_sast["status"]) == (None, "UNVERIFIED")
    assert (
        rpa.audit_sast_report_payload({"status": "UNVERIFIED", "violations": []}, strict_ci=True)[
            "passed"
        ]
        is False
    )
    clean_sast = rpa.audit_sast_report_payload(
        {"status": "CLEAN", "sast_critical": 0, "sast_taint": 0}
    )
    assert (clean_sast["passed"], clean_sast["high_findings"]) == (True, 0)


def test_rpa_injected_counts_coverage_and_dast_audits() -> None:
    assert rpa.parse_injected_counts_ext({"timed_out": True})[0] is False
    assert rpa.parse_injected_counts_ext({"status": "FAIL"})[0] is False
    assert rpa.parse_injected_counts_ext({"duration_s": -1})[0] is False
    ok_inj, _, cnts = rpa.parse_injected_counts_ext(
        {
            "status": "PASS",
            "tests_passed": 5,
            "tests_failed": 0,
            "duration_s": 0.5,
            "true_branch_coverage_pct": 85.0,
        }
    )
    assert (ok_inj, cnts) == (True, (5, 0, 0, 0, 0))
    assert rpa.injected_check_passed_ext((5, 0, 0, 0, 0), 5) == (True, 5)
    assert rpa.injected_check_passed_ext((4, 1, 0, 0, 0), 5) == (False, 5)

    assert rpa.audit_coverage_report_payload({"status": "BAD"})["passed"] is False
    assert (
        rpa.audit_coverage_report_payload(
            {"true_branch_coverage_pct": 120.0, "statement_coverage_pct": 90.0}
        )["passed"]
        is False
    )
    assert (
        rpa.audit_coverage_report_payload(
            {
                "true_branch_coverage_pct": 80.0,
                "statement_coverage_pct": 90.0,
                "diff_branch_coverage_pct": -5.0,
            }
        )["passed"]
        is False
    )
    ok_cov = rpa.audit_coverage_report_payload(
        {
            "status": "PASS",
            "passed": True,
            "true_branch_coverage_pct": 82.0,
            "statement_coverage_pct": 91.0,
            "diff_branch_coverage_pct": 84.0,
        }
    )
    assert (ok_cov["passed"], ok_cov["diff_branch_coverage_pct"]) == (True, 84.0)

    dast_fail = rpa.audit_dast_report_payload({"passed": False})
    assert dast_fail["passed"] is False
    assert rpa.audit_dast_report_payload(None)["skipped"] is True


def test_vibe_check_runner_python_md_json_frontend_and_errors(tmp_path: Path) -> None:
    ws = tmp_path / "vibe_ws"
    eng = types.SimpleNamespace(
        workspace_root=ws,
        root=ws,
        _resolve_candidate=resolve_candidate_impl,
        _load_staging_deleted_set=load_staging_deleted_set_impl,
    )
    miss = vcr.run_vibe_check_impl(eng, ws / "nonexistent")
    assert (miss["passed"], miss["certification_tier"]) == (False, "FAIL")

    _write_text(ws / "scripts" / "base.py", "def ok(x: int) -> int:\n    return x + 1\n")
    _write_text(
        ws / ".staging" / "scripts" / "base.py", "def ok(x: int) -> int:\n    return x + 2\n"
    )
    _write_text(ws / ".staging" / "web" / "app.ts", "export const a = 1;\n")
    _write_text(ws / ".staging" / "cfg.json", '{"ok": true}\n')
    _write_text(ws / ".agents" / "skills" / "Demo" / "SKILL.md", "# Demo\nTesto chiaro.\n")

    res_ok = vcr.run_vibe_check_impl(eng, ws, strict_verify=True, strict_profile=True)
    assert res_ok["vibe_role"] == "C0_PRECHECK"
    assert "quality_diff_ast" in res_ok["measured_components"]
    assert "frontend_static_gate" in res_ok["measured_components"]

    bad_dir = tmp_path / "vibe_bad"
    _write_text(bad_dir / "bad.json", "{broken")
    _write_text(bad_dir / "bad_utf.md", "bad char \ufffd here\n")
    _write_text(bad_dir / "syntax.py", "def broken(:\n")
    res_bad = vcr.run_vibe_check_impl(
        eng, bad_dir, sast_report={"passed": False, "sast_critical": 1, "violations": ["sast_fail"]}
    )
    assert res_bad["passed"] is False
    assert len(res_bad["violations"]) >= 3

    st_no_agv: Dict[str, Any] = {
        "sast": 0,
        "contract": 0,
        "semantic": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
        "violations": [],
        "qd_ran": False,
    }
    vcr._inspect_py_vibe_file(bad_dir / "syntax.py", "def bad(:\n", bad_dir, None, st_no_agv)
    assert st_no_agv["contract"] == 1


def test_sast_ast_scanner_mocks_taint_sinks_and_syntax_errors(tmp_path: Path) -> None:
    empty_ws = tmp_path / "no_stg"
    empty_ws.mkdir()
    viols_e: List[str] = []
    assert sas.scan_staging_ast_mock_and_taint_ext(empty_ws, viols_e)["skipped"] is True

    ws = tmp_path / "sast_ws"
    stg = ws / ".staging"
    _write_text(stg / "tests" / "test_ok.py", "from unittest.mock import MagicMock\n")
    _write_text(
        stg / "scripts" / "mock_bad.py",
        "import unittest\nimport unittest.mock\nfrom mock import patch\n"
        "x = MagicMock()\ny = unittest.mock\n",
    )
    _write_text(
        stg / "scripts" / "taint_bad.py",
        "import os as myos\nimport subprocess as sp\nimport pickle as pk\n"
        "from os import system\nfrom subprocess import run as sp_run\n"
        "from builtins import eval as my_eval\n"
        "myos.system('ls')\nsp.Popen('ls', shell=True)\npk.loads(b'x')\n"
        "system('id')\nsp_run('id', shell=True)\nmy_eval('1')\n"
        "cur.execute(f'SELECT {x}')\ncur.executemany('SELECT ' + x)\n"
        "cur.execute('SELECT {}'.format(x))\n",
    )
    _write_text(stg / "scripts" / "syntax_bad.py", "def broken(:\n")

    viols: List[str] = []
    res = sas.scan_staging_ast_mock_and_taint_ext(ws, viols)
    assert res["passed"] is False
    assert res["mock_count"] >= 4
    assert res["sast_taint"] >= 8
    assert res["syntax_errors"] == 1
    assert len(viols) == 3
