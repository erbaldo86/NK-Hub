# -*- coding: utf-8 -*-
"""Suite Fast Grid-G6: Schema v4 Lean Kernel QBM, duration <= 25s, density <= 0.5 e compat v2/v3."""

from __future__ import annotations

import json
import math
from pathlib import Path
import pytest

import quality_baseline_manager as qbm
import _internal.quality_baseline_manager as qbm_pkg
from _internal.quality_baseline_manager import ratchet_core as rc, ratchet_helpers as rh
from _internal.rsi_convergence_engine import blind_verifier_panel as bvp

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]


def _make_v4_baseline(tmp_path: Path, *, schema_version: int = 4, pytest_tmax: float = 25.0) -> Path:
    b_path = tmp_path / "quality_baseline.json"
    doc = {
        "_version": "1.0.0-Generation",
        "schema_version": schema_version,
        "project": "NK_Hub",
        "baseline_date": "2026-12-11T00:00:00",
        "metrics": {
            "total_golden_tests": {"value": 200, "direction": "higher_is_better", "threshold_min": 80},
            "unit_tests_total": {"value": 200, "direction": "higher_is_better", "threshold_min": 80},
            "unit_tests_passed": {"value": 200, "direction": "higher_is_better", "threshold_min": 80},
            "unit_tests_pass_pct": {"value": 100.0, "direction": "higher_is_better", "threshold_min": 100.0},
            "pass_rate_pct": {"value": 100.0, "direction": "higher_is_better", "threshold_min": 100.0},
            "failed_tests": {"value": 0, "direction": "lower_is_better", "threshold_max": 0},
            "tests_skipped": {"value": 0, "direction": "lower_is_better", "threshold_max": 0},
            "pytest_duration_s": {"value": 18.5, "direction": "lower_is_better", "threshold_max": pytest_tmax},
            "statement_coverage_pct": {"value": 90.0, "direction": "higher_is_better", "threshold_min": 85.0},
            "true_branch_coverage_pct": {"value": 85.0, "direction": "higher_is_better", "threshold_min": 75.0},
            "combined_coverage_pct": {"value": 88.5, "direction": "higher_is_better", "threshold_min": 85.0},
            "sast_critical_violations": {"value": 0, "direction": "lower_is_better", "threshold_max": 0},
            "monkeypatch_density": {"value": 0.25, "direction": "lower_is_better", "threshold_max": 0.5},
        },
        "history": [],
    }
    b_path.write_text(json.dumps(doc), encoding="utf-8")
    return b_path


def _live_density_within_budget(tests_dir: Path) -> bool:
    live_d = bvp.measure_monkeypatch_density(tests_dir)
    ok_count = live_d["total_tests"] >= qbm.LEAN_KERNEL_TESTS_FLOOR
    ok_density = live_d["monkeypatch_density"] <= qbm.MAX_MONKEYPATCH_DENSITY_CEIL
    ok_grep = live_d["source_grep_tests"] <= 1
    return bool(ok_count and ok_density and ok_grep)


def _v4_metrics(**overrides: object) -> dict:
    base: dict = {
        "total_golden_tests": 220, "unit_tests_total": 220, "unit_tests_passed": 220,
        "unit_tests_pass_pct": 100.0, "pass_rate_pct": 100.0, "failed_tests": 0,
        "tests_skipped": 0, "pytest_duration_s": 17.2, "statement_coverage_pct": 90.1,
        "true_branch_coverage_pct": 85.1, "combined_coverage_pct": 88.6,
        "sast_critical_violations": 0, "monkeypatch_density": 0.2,
    }
    base.update(overrides)
    return base


@pytest.mark.fast
def test_qbm_v4_facade_constants_and_bounds() -> None:
    """Esporta le costanti Schema v4 sulla facciata quality_baseline_manager."""
    assert (qbm.SCHEMA_VERSION_V3, qbm.SCHEMA_VERSION_V4) == (3, 4)
    assert (qbm.LEAN_KERNEL_TESTS_FLOOR, qbm.LEAN_KERNEL_TESTS_CEIL) == (80, 350)
    assert (qbm.LEAN_KERNEL_PYTEST_DURATION_CEIL, qbm.MAX_MONKEYPATCH_DENSITY_CEIL) == (25.0, 0.5)
    assert (qbm_pkg._resolve_lean_kernel_duration_ceil(True), qbm_pkg._resolve_lean_kernel_duration_ceil(False)) == (25.0, 28.0)
    assert "monkeypatch_density" in qbm.LOWER_IS_BETTER_KEYS


@pytest.mark.fast
def test_qbm_v4_bounded_test_count_window_pass_and_reject(tmp_path: Path) -> None:
    """Schema v4 accetta [80..350] senza allow_ratchet_down e blocca fuori banda."""
    b_path = str(_make_v4_baseline(tmp_path))
    ok = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=80, unit_tests_total=80, unit_tests_passed=80))
    assert ok["verdict"] == "PASS" and ok["regressions"] == []

    ok_hi = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=350, unit_tests_total=350, unit_tests_passed=350))
    assert ok_hi["verdict"] == "PASS"

    low = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=79, unit_tests_total=79, unit_tests_passed=79))
    assert low["verdict"] == "FAIL" and any("[80..350]" in r["message"] for r in low["regressions"])

    high = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=351, unit_tests_total=351, unit_tests_passed=351))
    assert high["verdict"] == "FAIL" and any("[80..350]" in r["message"] for r in high["regressions"])


@pytest.mark.fast
def test_qbm_v4_duration_ceil_22s_vs_coverage_60s(tmp_path: Path) -> None:
    """Schema v4 limita pytest_duration_s <= 25.0s e preserva 60.0s solo se coincide con coverage."""
    b_path = str(_make_v4_baseline(tmp_path, pytest_tmax=28.0))
    fail_25 = rc.check_baseline_compliance(b_path, _v4_metrics(pytest_duration_s=25.1))
    assert fail_25["verdict"] == "FAIL" and any(r["metric"] == "pytest_duration_s" for r in fail_25["regressions"])

    pass_25 = rc.check_baseline_compliance(b_path, _v4_metrics(pytest_duration_s=25.0))
    assert pass_25["verdict"] == "PASS"

    pass_cov = rc.check_baseline_compliance(b_path, _v4_metrics(pytest_duration_s=26.5, pytest_coverage_duration_s=26.5))
    assert pass_cov["verdict"] == "PASS"
    assert rh._effective_duration_ceil(True) == 25.0 and rh._effective_duration_ceil(False) == 28.0
    assert rh._duration_ceil_for_pytest(True, {"pytest_coverage_duration_s": 1.0}, schema_v4_lean=True) == 25.0
    assert rc._read_finite_threshold_max({"threshold_max": True}) == 0.0
    assert rc._read_finite_threshold_max({"threshold_max": math.inf}) == 0.0
    assert rc._read_finite_threshold_max({"threshold_max": "bad"}) == 0.0
    assert rc._read_finite_threshold_max({"threshold_max": 12.5}) == 12.5


@pytest.mark.fast
def test_qbm_v4_monkeypatch_density_bounds_and_nan(tmp_path: Path) -> None:
    """Schema v4 blocca monkeypatch_density > 0.5, negativo o NaN."""
    b_path = str(_make_v4_baseline(tmp_path))
    assert rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=0.5))["verdict"] == "PASS"

    over = rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=0.51))
    assert over["verdict"] == "FAIL" and any(r["metric"] == "monkeypatch_density" for r in over["regressions"])

    neg = rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=-0.01))
    assert neg["verdict"] == "FAIL"

    non_fin = rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=math.nan))
    assert non_fin["verdict"] == "FAIL"
    assert _live_density_within_budget(Path(__file__).resolve().parent)


@pytest.mark.fast
def test_qbm_v4_update_sync_duration_and_v3_compat(tmp_path: Path) -> None:
    """Update Schema v4 mantiene threshold_max <= 25.0 mentre Schema v3 resta a >= 28.0."""
    (tmp_path / "v4").mkdir(exist_ok=True)
    v4_path = _make_v4_baseline(tmp_path / "v4", schema_version=4, pytest_tmax=28.0)
    res_v4 = rc.update_baseline_metrics(str(v4_path), _v4_metrics(pytest_duration_s=16.0))
    assert res_v4["verdict"] == "PASS" and "Schema v4" in res_v4["message"]
    assert json.loads(v4_path.read_text(encoding="utf-8"))["metrics"]["pytest_duration_s"]["threshold_max"] == 25.0

    (tmp_path / "v3").mkdir(exist_ok=True)
    v3_path = _make_v4_baseline(tmp_path / "v3", schema_version=3, pytest_tmax=28.0)
    res_v3 = rc.update_baseline_metrics(str(v3_path), _v4_metrics(total_golden_tests=400, unit_tests_total=400, unit_tests_passed=400, pytest_duration_s=15.0))
    assert res_v3["verdict"] == "PASS" and "Schema v3" in res_v3["message"]
    assert json.loads(v3_path.read_text(encoding="utf-8"))["metrics"]["pytest_duration_s"]["threshold_max"] == 28.0
