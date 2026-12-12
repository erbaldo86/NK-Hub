# -*- coding: utf-8 -*-
"""Lean Kernel E2E Smoke Integration Suite: esecuzione reale end-to-end senza mock."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]


@pytest.mark.integration
def test_e2e_smoke_adr_chain_and_bootstrap_preflight_live() -> None:
    """[C-040] [C-092] Verifica catena SHA-256 live di DECISIONS.md e preflight read-only."""
    import adr_engine
    from _internal.nk_session_bootstrap.preflight import PreflightHealthChecker

    dec_txt = (WORKSPACE_ROOT / "DECISIONS.md").read_text(encoding="utf-8-sig")
    adr_res = adr_engine.verify_decisions_chain(dec_txt)
    assert adr_res["valid"] is True and adr_res["count"] >= 1
    pre = PreflightHealthChecker(workspace_root=WORKSPACE_ROOT).run_full_check(auto_fix=False)
    assert pre["status"] == "HEALTHY_GREEN"
    assert pre["checks"]["ssot_governance"]["passed"] is True


@pytest.mark.integration
def test_e2e_smoke_registry_and_grid_manifest_live() -> None:
    """[C-033] [C-034] Verifica registry manifest, 6 skill, 4 agenti e 95 contratti Grid-7 live."""
    from _internal.nk_common.grid_tia import audit_grid_caps
    from _internal.nk_session_handoff.registry_core import NKRegistryIndexer

    reg_res = NKRegistryIndexer(workspace_root=WORKSPACE_ROOT).verify()
    assert reg_res["passed"] is True and reg_res["issues"] == []
    assert (reg_res["total_skills"], reg_res["total_native_agents"]) == (6, 4)
    mf_res = audit_grid_caps(WORKSPACE_ROOT)
    assert mf_res.contracts_total >= 95 and mf_res.contracts_covered == mf_res.contracts_total


@pytest.mark.integration
def test_e2e_smoke_qbm_v4_and_blind_verifier_panel_flow(tmp_path: Path) -> None:
    """[C-066] [C-090] Flusso end-to-end Schema v4 QBM in tmp_path e quorum Blind Verifier Panel."""
    from _internal.quality_baseline_manager.ratchet_core import check_baseline_compliance, update_baseline_metrics
    from _internal.rsi_convergence_engine.blind_verifier_panel import aggregate_panel_verdicts, build_blind_verifier_prompt

    bl = tmp_path / "quality_baseline.json"
    seed_metrics = {
        "total_golden_tests": 240, "unit_tests_total": 240, "unit_tests_passed": 240,
        "unit_tests_pass_pct": 100.0, "pass_rate_pct": 100.0, "failed_tests": 0,
        "tests_skipped": 0, "pytest_duration_s": 5.5, "statement_coverage_pct": 91.0,
        "true_branch_coverage_pct": 85.0, "combined_coverage_pct": 89.0,
        "sast_critical_violations": 0, "monkeypatch_density": 0.25,
    }
    init_res = update_baseline_metrics(str(bl), seed_metrics)
    assert init_res["verdict"] == "PASS" and init_res["status"] == "INITIALIZED"
    doc = json.loads(bl.read_text(encoding="utf-8"))
    doc["schema_version"] = 4
    bl.write_text(json.dumps(doc), encoding="utf-8")
    upd = update_baseline_metrics(str(bl), seed_metrics)
    assert upd["verdict"] == "PASS" and check_baseline_compliance(str(bl), seed_metrics)["verdict"] == "PASS"

    p1 = build_blind_verifier_prompt("+x = 1", "Lean Kernel smoke", ["scripts/x.py"], reviewer_slot=1)
    p2 = build_blind_verifier_prompt("+x = 1", "Lean Kernel smoke", ["scripts/x.py"], reviewer_slot=2)
    assert "Slot #1" in p1 and "Slot #2" in p2
    panel = aggregate_panel_verdicts([
        {"verdict": "PASS", "blocking_count": 0, "findings": []},
        {"verdict": "PASS", "blocking_count": 0, "findings": []},
    ], min_quorum=2)
    assert panel["panel_verdict"] == "PASS" and panel["quorum_met"] is True
