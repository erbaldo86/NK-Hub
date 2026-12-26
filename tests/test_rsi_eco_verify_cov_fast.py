# -*- coding: utf-8 -*-
"""Fast branch coverage tests for RSI ecosystem verify, frontend & markdown audits."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.rsi_convergence_engine import RSIDefectVector
from _internal.rsi_convergence_engine import eco_markdown_audits as ema
from _internal.rsi_convergence_engine import eco_quality_frontend as eqf
from _internal.rsi_convergence_engine import ecosystem_verify_helpers as evh
from _internal.rsi_convergence_engine.overlay_and_epistemic import (
    load_staging_deleted_set_impl,
    resolve_candidate_impl,
)

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


@pytest.fixture(autouse=True)
def _isolate_rsi_eco_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(la / "report_signing_hmac.key"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_stub_engine(ws: Path) -> Any:
    return types.SimpleNamespace(
        workspace_root=ws,
        root=ws,
        _resolve_candidate=resolve_candidate_impl,
        _load_staging_deleted_set=load_staging_deleted_set_impl,
        _scan_sast_and_mojibake=lambda root, sast_report=None, **_kw: {
            "sast_critical": 0,
            "sast_report": sast_report,
        },
    )


def test_evh_bench_signals_python_diff_and_epistemic_conflict(tmp_path: Path) -> None:
    assert evh._as_finite_float(float("nan")) is None
    assert evh._as_finite_float(82.5) == 82.5
    c_br, sk, xf, ds = evh.extract_bench_signals_ext(
        {"tests_skipped": 1, "xfailed_count": 2, "deselected_count": 3},
        {"passed": True, "true_branch_coverage_pct": 80.0},
    )
    assert (c_br, sk, xf, ds) == (0.8, 1, 2, 3)

    ws = tmp_path / "diff_ws"
    _write_text(ws / "scripts" / "a.py", "X = 1\n")
    assert (
        evh.has_python_diff_signal_ext(ws, "code_rsi", None, diff_aware=True, allowed_files="a.py")
        is True
    )
    assert (
        evh.has_python_diff_signal_ext(
            ws, "code_rsi", None, diff_aware=True, allowed_files=["a.md"]
        )
        is False
    )
    assert evh.has_python_diff_signal_ext(ws, "code_rsi", None, diff_aware=False) is True

    _write_text(
        ws / "nk_tracking" / "epistemic_conflict_report.json",
        json.dumps({"status": "HALT_EPISTEMIC_CONFLICT"}),
    )
    assert evh._has_active_epistemic_conflict(ws, {}) is True
    assert (
        evh._has_active_epistemic_conflict(tmp_path / "clean", {"epistemic_conflict": True}) is True
    )


def test_evh_governance_fields_rules_orphans_and_status(tmp_path: Path) -> None:
    ws = tmp_path / "NK_Hub"
    _write_text(ws / ".agents" / "rules" / "r1.md", "# Rule\n")
    _write_text(ws / ".staging" / ".agents" / "rules" / "r2.md", "# Staged Rule\n")
    _write_text(tmp_path / ".agents" / "AGENTS.md", "# Root Bridge\n")
    _write_text(ws / "scripts" / "orphan.tmp", "junk\n")
    eng = _make_stub_engine(ws)

    rules = evh._resolve_agents_rule_files(eng, ws, {})
    assert len(rules) == 3
    assert "scripts/orphan.tmp" in evh._scan_dirty_orphans(ws)

    defects = RSIDefectVector(contract_violations=2)
    gov = evh._build_verify_governance_fields(
        ws,
        defects,
        {"failed_hard_gates": ["g1"], "unmeasured_reasons": []},
        {
            "benchmark_suite": {"duration_s": 1.2},
            "dast_report": {"high_findings": 3},
            "twin_manifest_parity": {"passed": False, "mismatches": ["a"]},
            "gt14_crit01_governance": {"passed": True},
            "blind_verifier_panel": {"skipped": False, "passed": True},
        },
    )
    assert (gov["dast_high_findings"], gov["twin_mismatches_count"], gov["blind_panel_passed"]) == (
        3,
        1,
        1,
    )
    assert gov["duration_s"] == 1.2

    assert evh._resolve_ecosystem_status_and_pass(
        [],
        [],
        0,
        100.0,
        {"workspace_clean_hygiene": {"passed": True}},
        {"g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS"},
        measured_components=["x"],
    ) == ("CONVERGED_OPTIMAL", True)
    assert evh._resolve_ecosystem_status_and_pass(
        [], [], 0, 100.0, {"workspace_clean_hygiene": {"passed": True}}, {}, measured_components=[]
    ) == ("FAIL", False)
    assert evh._resolve_ecosystem_status_and_pass(
        ["bench"], [], 0, 100.0, {"workspace_clean_hygiene": {"passed": True}}, {}
    ) == ("UNMEASURED", False)
    assert evh._resolve_ecosystem_status_and_pass(
        [],
        [],
        0,
        100.0,
        {"workspace_clean_hygiene": {"passed": True}},
        {"g_hard": 0, "q_v2": 50.0, "certification_tier": "UNMEASURED"},
    ) == ("UNMEASURED", False)


def test_evh_sast_signing_blind_panel_and_gt14(tmp_path: Path) -> None:
    ws = tmp_path / "sig_ws"
    _write_text(ws / ".staging" / "scripts" / "x.py", "X = 1\n")
    eng = _make_stub_engine(ws)
    checks: Dict[str, Any] = {}
    unmeas: List[str] = []
    viols: List[str] = []
    sm = {"sast_critical": 0}
    evh._apply_external_sast_report(
        {"sast_critical": 2},
        checks,
        unmeas,
        viols,
        sm,
        repo_root=ws,
        strict_verify=False,
    )
    assert (sm["sast_critical"], "sast_report" in unmeas, len(viols) >= 1) == (2, True, True)
    assert evh._call_scan_sast_compat(eng, ws, None, None, None)["sast_critical"] == 0
    assert evh._resolve_canonical_profile("code_rsi", strict_profile=True) == "code_rsi"
    assert evh._resolve_eval_root_and_flag(eng, True, False) == (True, ws)
    assert evh._build_builder_gate_kwargs("l1", None, True)["strict_verify"] is True

    signed = evh._attach_rsi_report_signature(
        {"passed": True, "status": "CONVERGED_OPTIMAL"},
        ws,
        strict_verify=True,
        lane_id=None,
        staging_dir=None,
    )
    assert "report_signature" in signed

    no_key_out = evh._attach_rsi_report_signature(
        {"passed": True, "status": "CONVERGED_OPTIMAL"},
        ws,
        strict_verify=True,
        lane_id=None,
        staging_dir=None,
        hmac_key_path=tmp_path / "missing.key",
        env={"NK_REQUIRE_RSI_REPORT_HMAC": "1"},
    )
    assert no_key_out["passed"] is False

    meas: List[str] = []
    bp_v: List[str] = []
    evh._handle_missing_blind_panel(ws, False, True, checks, bp_v, meas)
    assert ("blind_verifier_panel" in meas, checks["blind_verifier_panel"]["passed"]) == (
        True,
        False,
    )
    evh._record_blind_panel_violations({"passed": False, "violations": ["bp_err"]}, bp_v)
    assert "bp_err" in bp_v


def test_eco_quality_frontend_staged_prod_and_allowed_files(tmp_path: Path) -> None:
    ws = tmp_path / "fe_ws"
    ws.mkdir()
    skip_res = eqf.audit_quality_and_frontend_impl(ws)
    assert (skip_res["passed"], skip_res["skipped"]) == (True, True)

    _write_text(ws / "scripts" / "ok.py", "def add(a: int, b: int) -> int:\n    return a + b\n")
    _write_text(
        ws / ".staging" / "scripts" / "ok.py",
        "def add(a: int, b: int) -> int:\n    return a + b\n",
    )
    _write_text(ws / ".staging" / "web" / "app.ts", "export const v = 1;\n")
    _write_text(ws / "web" / "prod.js", "export const y = 2;\n")
    _write_text(ws / "node_modules" / "skip.js", "eval('x');\n")

    res = eqf.dispatch_quality_frontend_audit_ext(
        ws, allowed_files="scripts/ok.py,web/app.ts", scan_prod_frontend=True, profile="ui_ux_rsi"
    )
    assert res["skipped"] is False
    assert res["files_checked"] >= 2

    classified = eqf.classify_quality_violations(
        [
            types.SimpleNamespace(
                rule_id="QD-SCOPE-CREEP",
                severity="HIGH",
                file_path="a.py",
                line_number=2,
                message="creep",
            ),
            types.SimpleNamespace(
                rule_id="FE-01", severity="HIGH", file_path="a.ts", line_number=0, message="high"
            ),
            types.SimpleNamespace(
                rule_id="FE-02", severity="MEDIUM", file_path="a.ts", line_number=5, message="med"
            ),
            types.SimpleNamespace(
                rule_id="FE-03", severity="LOW", file_path="a.ts", line_number=6, message="low"
            ),
        ]
    )
    assert (
        classified["semantic_drift_findings"],
        classified["high_findings"],
        classified["medium_findings"],
        classified["low_findings"],
    ) == (1, 1, 1, 1)
    assert eqf.inspect_frontend_file(ws / "a.txt", "hi", "a.txt", ws) == []
    assert (
        eqf.inspect_python_quality_staged(ws / "scripts" / "ok.py", "", "", "scripts/ok.py", ws)
        == []
    )


def test_eco_markdown_audits_hub_and_legacy_modes(tmp_path: Path) -> None:
    ws_hub = tmp_path / "md_hub"
    _write_text(
        ws_hub / ".agents" / "skills" / "S1" / "SKILL.md",
        "---\nname: S1\n---\n# v1.0\nBreve frase.\n",
    )
    _write_text(
        ws_hub / ".agents" / "plugins" / "nk-gate" / "agents" / "Ag1.md", "# Agent\nTesto corto.\n"
    )
    _write_text(ws_hub / ".agents" / "agents" / "Ag1" / "agent.md", "# Duplicate legacy\n")
    _write_text(ws_hub / ".agents" / "agents" / "Ag2" / "agent.md", "# Legacy only\n")
    _write_text(ws_hub / ".agents" / "rules" / "rule1.md", "# Rule\nBreve.\n")
    _write_text(ws_hub / "nk_genome" / "PATCH_NOTES.md", "# Patch\n")
    _write_text(ws_hub / "nk_genome" / "DECISIONS.md", "# Decisions\n")
    eng_hub = _make_stub_engine(ws_hub)

    verified: List[Path] = []
    viols: List[str] = []
    res_hub = ema.audit_markdown_docs_impl(eng_hub, ws_hub, "ste100_rsi", verified, viols)
    assert (res_hub["passed"], res_hub["skills_verified"], res_hub["agents_verified"]) == (
        True,
        1,
        2,
    )
    assert (
        ema._should_check_ste100(
            ws_hub / "nk_genome" / "DECISIONS.md", "x", "nk_genome/DECISIONS.md", "ste100_rsi", True
        )
        is False
    )

    ws_leg = tmp_path / "md_leg"
    _write_text(ws_leg / "guide.md", "See [broken](missing_ref.md) and [RULE-STE100].\n")
    _write_text(ws_leg / "dup.md", "See [broken](missing_ref.md) and [RULE-STE100].\n")
    eng_leg = _make_stub_engine(ws_leg)
    leg_viols: List[str] = []
    res_leg = ema.audit_markdown_docs_impl(eng_leg, ws_leg, "spec_rsi", [], leg_viols)
    assert res_leg["passed"] is False
    assert len(res_leg["broken_links"]) == 1
