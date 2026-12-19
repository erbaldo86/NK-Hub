# -*- coding: utf-8 -*-
"""Suite Fast Grid-G6: Schema v4/v4.1 Lean Kernel QBM, profili, --duration-ceiling-s e density."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import pytest

import quality_baseline_manager as qbm
import _internal.quality_baseline_manager as qbm_pkg
from _internal.quality_baseline_manager import cli as qbm_cli, ratchet_core as rc, ratchet_helpers as rh
from _internal.rsi_convergence_engine import blind_verifier_panel as bvp

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]


def _make_v4_baseline(tmp_path: Path, *, schema_version: int | str = 4, pytest_tmax: float = 25.0, profile: str | None = None) -> Path:
    b_path = tmp_path / "quality_baseline.json"
    doc: dict = {
        "_version": "1.0.0-Generation",
        "schema_version": schema_version,
        "project": "NK_Hub" if profile != "external_app" else "DemoExternalApp",
        "baseline_date": "2026-12-11T00:00:00",
        "metrics": {
            "total_golden_tests": {"value": 200, "direction": "higher_is_better", "threshold_min": 120},
            "unit_tests_total": {"value": 200, "direction": "higher_is_better", "threshold_min": 120},
            "unit_tests_passed": {"value": 200, "direction": "higher_is_better", "threshold_min": 120},
            "unit_tests_pass_pct": {"value": 100.0, "direction": "higher_is_better", "threshold_min": 100.0},
            "pass_rate_pct": {"value": 100.0, "direction": "higher_is_better", "threshold_min": 100.0},
            "failed_tests": {"value": 0, "direction": "lower_is_better", "threshold_max": 0},
            "tests_skipped": {"value": 0, "direction": "lower_is_better", "threshold_max": 0},
            "pytest_duration_s": {"value": 18.5, "direction": "lower_is_better", "threshold_max": pytest_tmax},
            "statement_coverage_pct": {"value": 92.5, "direction": "higher_is_better", "threshold_min": 85.0},
            "true_branch_coverage_pct": {"value": 85.5, "direction": "higher_is_better", "threshold_min": 75.0},
            "combined_coverage_pct": {"value": 90.0, "direction": "higher_is_better", "threshold_min": 85.0},
            "sast_critical_violations": {"value": 0, "direction": "lower_is_better", "threshold_max": 0},
            "monkeypatch_density": {"value": 0.25, "direction": "lower_is_better", "threshold_max": 0.5},
        },
        "history": [],
    }
    if profile is not None:
        doc["project_profile"] = profile
    b_path.write_text(json.dumps(doc), encoding="utf-8")
    return b_path


def _live_density_within_budget(tests_dir: Path, *, max_source_grep: int = 1) -> bool:
    live_d = bvp.measure_monkeypatch_density(tests_dir)
    ok_count = live_d["total_tests"] >= qbm.LEAN_KERNEL_TESTS_FLOOR
    ok_density = live_d["monkeypatch_density"] <= qbm.MAX_MONKEYPATCH_DENSITY_CEIL
    ok_grep = live_d["source_grep_tests"] <= max_source_grep
    return bool(ok_count and ok_density and ok_grep)


_V4_BASE_METRICS: dict = {
    "total_golden_tests": 220, "unit_tests_total": 220, "unit_tests_passed": 220,
    "unit_tests_pass_pct": 100.0, "pass_rate_pct": 100.0, "failed_tests": 0,
    "tests_skipped": 0, "pytest_duration_s": 17.2, "statement_coverage_pct": 92.6,
    "true_branch_coverage_pct": 85.6, "combined_coverage_pct": 90.1,
    "sast_critical_violations": 0, "monkeypatch_density": 0.2,
}


def _v4_metrics(**overrides: object) -> dict:
    return {**_V4_BASE_METRICS, **overrides}


@pytest.mark.fast
def test_qbm_v4_facade_constants_and_bounds() -> None:
    """Esporta le costanti Schema v4/v4.1 sulla facciata quality_baseline_manager."""
    assert (qbm.SCHEMA_VERSION_V3, qbm.SCHEMA_VERSION_V4, qbm.SCHEMA_VERSION_V4_1, qbm_pkg.SCHEMA_VERSION_V4_2) == (3, 4, "4.1", "4.2")
    assert (qbm.LEAN_KERNEL_TESTS_FLOOR, qbm.LEAN_KERNEL_TESTS_CEIL, qbm_pkg.V4_2_TESTS_CEIL) == (120, 500, 1050)
    assert (qbm.LEAN_KERNEL_PYTEST_DURATION_CEIL, qbm.MAX_MONKEYPATCH_DENSITY_CEIL) == (25.0, 0.5)
    assert (qbm_pkg._resolve_lean_kernel_duration_ceil(True), qbm_pkg._resolve_lean_kernel_duration_ceil(False)) == (25.0, 25.0)
    assert qbm.parse_schema_version_tuple("4.2") == (4, 2)
    assert "monkeypatch_density" in qbm.REQUIRED_RATCHET_KEYS and len(qbm.REQUIRED_RATCHET_KEYS) == 13
    assert "monkeypatch_density" in qbm.LOWER_IS_BETTER_KEYS


@pytest.mark.fast
def test_qbm_v4_bounded_test_count_window_pass_and_reject(tmp_path: Path) -> None:
    """Schema v4 accetta [120..500] senza allow_ratchet_down e blocca fuori banda."""
    b_path = str(_make_v4_baseline(tmp_path))
    ok = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=120, unit_tests_total=120, unit_tests_passed=120))
    assert ok["verdict"] == "PASS" and ok["regressions"] == []

    ok_hi = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=500, unit_tests_total=500, unit_tests_passed=500))
    assert ok_hi["verdict"] == "PASS"

    low = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=119, unit_tests_total=119, unit_tests_passed=119))
    assert low["verdict"] == "FAIL" and "[120..500]" in low["details"]

    high = rc.check_baseline_compliance(b_path, _v4_metrics(total_golden_tests=501, unit_tests_total=501, unit_tests_passed=501))
    assert high["verdict"] == "FAIL" and "[120..500]" in high["details"]


@pytest.mark.fast
def test_qbm_v4_duration_ceil_25s_vs_coverage_60s(tmp_path: Path) -> None:
    """Schema v4 limita pytest_duration_s <= 25.0s e v4.2 <= 60.0s senza bypass coverage_pass."""
    b_path = str(_make_v4_baseline(tmp_path, pytest_tmax=60.0))
    fail_25 = rc.check_baseline_compliance(b_path, _v4_metrics(pytest_duration_s=25.1))
    assert fail_25["verdict"] == "FAIL" and fail_25["regressions"][0]["metric"] == "pytest_duration_s"

    pass_25 = rc.check_baseline_compliance(b_path, _v4_metrics(pytest_duration_s=25.0))
    assert pass_25["verdict"] == "PASS"

    fail_cov_bypass = rc.check_baseline_compliance(b_path, _v4_metrics(pytest_duration_s=26.5, pytest_coverage_duration_s=26.5, base_duration_source="coverage_pass"))
    assert fail_cov_bypass["verdict"] == "FAIL" and fail_cov_bypass["regressions"][0]["metric"] == "pytest_duration_s"

    b25_dir = tmp_path / "cov25"
    b25_dir.mkdir()
    b25 = str(_make_v4_baseline(b25_dir, schema_version="4.2", pytest_tmax=25.0))
    assert rc.check_baseline_compliance(b25, _v4_metrics(pytest_duration_s=31.5, pytest_coverage_duration_s=42.5, base_duration_source="coverage_pass"))["verdict"] == "PASS"
    assert rc.check_baseline_compliance(b25, _v4_metrics(pytest_duration_s=60.0, pytest_coverage_duration_s=59.5, base_duration_source="non_coverage_pass"))["verdict"] == "PASS"
    assert rc.check_baseline_compliance(b25, _v4_metrics(pytest_duration_s=60.1, pytest_coverage_duration_s=60.1, base_duration_source="coverage_pass"))["verdict"] == "FAIL"
    assert rc.check_baseline_compliance(b25, _v4_metrics(pytest_duration_s=35.0, pytest_coverage_duration_s=60.1, base_duration_source="coverage_pass"))["verdict"] == "FAIL"

    b15_dir = tmp_path / "tight15"
    b15_dir.mkdir()
    b15 = str(_make_v4_baseline(b15_dir, schema_version="4.2", pytest_tmax=15.0))
    assert rc.check_baseline_compliance(b15, _v4_metrics(pytest_duration_s=15.1, pytest_coverage_duration_s=15.1, base_duration_source="coverage_pass"))["verdict"] == "FAIL"


@pytest.mark.fast
def test_qbm_v4_duration_helper_edges() -> None:
    """Verifica helper puri di soglia durata senza mutare stato."""
    assert rh._effective_duration_ceil(True) == 25.0 and rh._effective_duration_ceil(True, "4.2") == 60.0 and rh._effective_duration_ceil(False) == 25.0
    assert rh._duration_ceil_for_pytest(True, {"pytest_coverage_duration_s": 1.0}, schema_v4_lean=True) == 25.0
    assert qbm_pkg._resolve_lean_kernel_duration_ceil(True, "4.2") == 60.0
    assert "base_duration_source" not in qbm.create_default_baseline("p", {"total_golden_tests": 10, "base_duration_source": "coverage_pass"})["metrics"]
    assert rh._is_coverage_duration_pass(30.0, {"pytest_coverage_duration_s": 30.0}) is False
    assert rc._is_default_or_unset_v4_cap(0.0, 25.0) is True
    assert (rc._is_default_or_unset_v4_cap(25.0, 60.0), rc._is_default_or_unset_v4_cap(25.0, 25.0), rc._is_default_or_unset_v4_cap(15.0, 60.0)) == (True, False, False)
    assert rc._read_finite_threshold_max({"threshold_max": True}) == 0.0
    assert rc._read_finite_threshold_max({"threshold_max": math.inf}) == 0.0
    assert rc._read_finite_threshold_max({"threshold_max": "bad"}) == 0.0
    assert rc._read_finite_threshold_max({"threshold_max": 12.5}) == 12.5


@pytest.mark.fast
def test_qbm_v4_monkeypatch_density_bounds_and_synthetic_dirs(tmp_path: Path) -> None:
    """Schema v4 blocca monkeypatch_density > 0.5/negativo/NaN e distingue dir pulite vs Goodhart."""
    b_path = str(_make_v4_baseline(tmp_path))
    assert rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=0.5))["verdict"] == "PASS"
    assert rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=0.51))["verdict"] == "FAIL"
    assert rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=-0.01))["verdict"] == "FAIL"
    assert rc.check_baseline_compliance(b_path, _v4_metrics(monkeypatch_density=math.nan))["verdict"] == "FAIL"

    clean_dir = tmp_path / "clean_tests"
    clean_dir.mkdir()
    (clean_dir / "test_clean_batch.py").write_text("".join(f"def test_c{i}(): assert True\n" for i in range(120)), encoding="utf-8")
    assert _live_density_within_budget(clean_dir) is True

    mixed_dir = tmp_path / "mixed_tests"
    mixed_dir.mkdir()
    mixed_src = (
        "".join(f"def test_mp{i}(monkeypatch):\n    monkeypatch.setenv('K{i}', '1')\n    assert True\n" for i in range(48))
        + "".join(f"def test_pure{i}(): assert True\n" for i in range(72))
    )
    (mixed_dir / "test_mixed_batch.py").write_text(mixed_src, encoding="utf-8")
    assert _live_density_within_budget(mixed_dir) is True
    assert bvp.measure_monkeypatch_density(mixed_dir)["monkeypatch_density"] == 0.4

    bad_dir = tmp_path / "goodhart_tests"
    bad_dir.mkdir()
    (bad_dir / "test_bad_batch.py").write_text(
        "def _attr_ctx(o, k, v): setattr(o, k, v)\n"
        + "".join(f"def test_g{i}(monkeypatch):\n    with _attr_ctx(object, 'x', 1): pass\n    monkeypatch.setattr(object, 'y', 2)\n" for i in range(120)),
        encoding="utf-8",
    )
    assert _live_density_within_budget(bad_dir) is False


@pytest.mark.fast
def test_qbm_v4_update_sync_duration_and_v3_compat(tmp_path: Path) -> None:
    """Update Schema v4 mantiene threshold_max <= 25.0 mentre Schema v3 resta a >= 25.0."""
    (tmp_path / "v4").mkdir(exist_ok=True)
    v4_path = _make_v4_baseline(tmp_path / "v4", schema_version=4, pytest_tmax=28.0)
    res_v4 = rc.update_baseline_metrics(str(v4_path), _v4_metrics(pytest_duration_s=16.0))
    assert res_v4["verdict"] == "PASS" and "Schema v4" in res_v4["message"]
    assert json.loads(v4_path.read_text(encoding="utf-8"))["metrics"]["pytest_duration_s"]["threshold_max"] == 25.0

    (tmp_path / "v3").mkdir(exist_ok=True)
    v3_path = _make_v4_baseline(tmp_path / "v3", schema_version=3, pytest_tmax=20.0)
    res_v3 = rc.update_baseline_metrics(str(v3_path), _v4_metrics(total_golden_tests=400, unit_tests_total=400, unit_tests_passed=400, pytest_duration_s=15.0))
    assert res_v3["verdict"] == "PASS" and "Schema v3" in res_v3["message"]
    assert json.loads(v3_path.read_text(encoding="utf-8"))["metrics"]["pytest_duration_s"]["threshold_max"] == 25.0
    br_res = rh._resolve_reg_direction_and_bound("true_branch_coverage_pct", {"value": 80.0}, 81.0, {}, min_branch_floor=85.0)
    cb_res = rh._resolve_reg_direction_and_bound("combined_coverage_pct", {"value": 80.0}, 81.0, {}, min_branch_floor=95.0, min_comb_floor=85.0)
    assert (
        rh._resolve_cov_duration_bound(40.0, 120.0),
        rh._resolve_cov_duration_bound(40.0, 45.0),
        rh._resolve_cov_duration_bound(40.0, None),
        br_res[1][0],
        br_res[2],
        cb_res[2],
    ) == (120.0, 60.0, 60.0, "threshold_min", 85.0, 85.0)


@pytest.mark.fast
def test_qbm_v42_bounded_1050_and_25s_preserving_v41_500(tmp_path: Path) -> None:
    """Schema v4.2 estende il tetto hub_lean a [120..1050] con <= 60.0s preservando 500 e <= 25.0s su <= 4.1."""
    b41 = qbm.get_profile_bounds("hub_lean", "4.1")
    b42 = qbm.get_profile_bounds("hub_lean", "4.2")
    assert (b41["tests_floor"], b41["tests_ceil"], b41["duration_ceil_s"]) == (120, 500, 25.0)
    assert (b42["tests_floor"], b42["tests_ceil"], b42["duration_ceil_s"]) == (120, 1050, 60.0)

    (tmp_path / "v42").mkdir()
    v42_path = str(_make_v4_baseline(tmp_path / "v42", schema_version="4.2", profile="hub_lean"))
    assert rc.check_baseline_compliance(v42_path, _v4_metrics(total_golden_tests=1050, unit_tests_total=1050, unit_tests_passed=1050, pytest_duration_s=60.0))["verdict"] == "PASS"
    assert rc.check_baseline_compliance(v42_path, _v4_metrics(total_golden_tests=1051, unit_tests_total=1051, unit_tests_passed=1051))["verdict"] == "FAIL"
    assert rc.check_baseline_compliance(v42_path, _v4_metrics(pytest_duration_s=60.1))["verdict"] == "FAIL"

    (tmp_path / "v41").mkdir()
    v41_path = str(_make_v4_baseline(tmp_path / "v41", schema_version="4.1", profile="hub_lean"))
    assert rc.check_baseline_compliance(v41_path, _v4_metrics(total_golden_tests=501, unit_tests_total=501, unit_tests_passed=501))["verdict"] == "FAIL"


@pytest.mark.fast
def test_qbm_v41_hub_lean_and_external_app_profiles(tmp_path: Path) -> None:
    """Schema v4.1 hub_lean impone stmt>=92, branch>=85, monkeypatch_density obbligatoria; external_app 1..100000."""
    (tmp_path / "v41").mkdir()
    v41_path = str(_make_v4_baseline(tmp_path / "v41", schema_version="4.1", profile="hub_lean"))
    assert rc.check_baseline_compliance(v41_path, _v4_metrics(statement_coverage_pct=91.9))["verdict"] == "FAIL"
    assert rc.check_baseline_compliance(v41_path, _v4_metrics(true_branch_coverage_pct=84.9))["verdict"] == "FAIL"
    no_mp = _v4_metrics()
    no_mp.pop("monkeypatch_density")
    assert rc.check_baseline_compliance(v41_path, no_mp)["verdict"] == "FAIL"
    assert rc.check_baseline_compliance(v41_path, _v4_metrics(statement_coverage_pct=92.0, true_branch_coverage_pct=85.0))["verdict"] == "PASS"

    (tmp_path / "ext").mkdir()
    ext_path = _make_v4_baseline(tmp_path / "ext", schema_version="4.1", profile="external_app")
    ext_doc = json.loads(ext_path.read_text(encoding="utf-8"))
    ext_doc["metrics"].pop("monkeypatch_density")
    ext_doc["metrics"]["statement_coverage_pct"]["threshold_min"] = 0.0
    ext_doc["metrics"]["true_branch_coverage_pct"]["threshold_min"] = 0.0
    ext_doc["metrics"]["combined_coverage_pct"]["threshold_min"] = 0.0
    ext_path.write_text(json.dumps(ext_doc), encoding="utf-8")
    ext_m = _v4_metrics(total_golden_tests=5, unit_tests_total=5, unit_tests_passed=5, statement_coverage_pct=10.0, true_branch_coverage_pct=5.0, combined_coverage_pct=8.0)
    ext_m.pop("monkeypatch_density")
    assert rc.check_baseline_compliance(str(ext_path), ext_m)["verdict"] == "PASS"


@pytest.mark.fast
def test_qbm_cli_duration_ceiling_s_readonly_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """--duration-ceiling-s e consentito solo su check/--check-only e rifiutato su update/recalibrate."""
    b_path = _make_v4_baseline(tmp_path, schema_version="4.1")
    before = b_path.read_text(encoding="utf-8")
    payload = json.dumps(_v4_metrics(pytest_duration_s=38.0))

    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "check", "--check-only", "--file", str(b_path), "--duration-ceiling-s", "45.0", "--metrics", payload, "--json"])
    assert qbm_cli.main() == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "PASS"
    assert b_path.read_text(encoding="utf-8") == before
    assert (
        rc.check_baseline_compliance(str(b_path), _v4_metrics(pytest_duration_s=75.0, pytest_coverage_duration_s=75.0), duration_ceiling_s=120.0)["verdict"],
        rc.check_baseline_compliance(str(b_path), _v4_metrics(pytest_duration_s=75.0, pytest_coverage_duration_s=120.1), duration_ceiling_s=120.0)["verdict"],
        rc.check_baseline_compliance(str(b_path), _v4_metrics(pytest_duration_s=24.0, pytest_coverage_duration_s=60.1))["verdict"],
    ) == ("PASS", "FAIL", "FAIL")

    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "update", "--file", str(b_path), "--duration-ceiling-s", "45.0", "--metrics", payload, "--json"])
    assert qbm_cli.main() == 1
    assert json.loads(capsys.readouterr().out)["status"] == "REJECTED"

    monkeypatch.setattr(sys, "argv", ["quality_baseline_manager.py", "check", "--check-only", "--file", str(b_path), "--duration-ceiling-s", "nan", "--metrics", payload, "--json"])
    assert qbm_cli.main() == 1
    assert json.loads(capsys.readouterr().out)["status"] == "REJECTED"


@pytest.mark.fast
def test_qbm_cross_os_jitter_helper_and_floors() -> None:
    """Helper jitter cross-OS 0.50% e floor costituzionali v4.1 (stmt >= 92.0%, branch >= 85.0%)."""
    assert rh._effective_coverage_jitter_pct("nt", current_os="posix") == 0.50
    assert rh._effective_coverage_jitter_pct("posix", current_os="nt") == 0.50
    assert rh._effective_coverage_jitter_pct("nt", current_os="nt") == 0.05
    assert rh._effective_coverage_jitter_pct(None, current_os="posix") == 0.05
    assert rh._effective_coverage_jitter_pct("", current_os="posix") == 0.05
    assert rh._effective_coverage_jitter_pct("nt", current_os="") == 0.05

    spec = rh._DIRECTION_SPECS["higher_is_better"]
    assert rh._is_bound_violation("statement_coverage_pct", 92.09, 92.46, spec, "higher_is_better", 85.0, 85.0, True, min_stmt_floor=92.0, coverage_jitter_pct=0.50) is False
    assert rh._is_bound_violation("statement_coverage_pct", 91.99, 92.46, spec, "higher_is_better", 85.0, 85.0, True, min_stmt_floor=92.0, coverage_jitter_pct=0.50) is True
    assert rh._is_bound_violation("true_branch_coverage_pct", 85.72, 86.22, spec, "higher_is_better", 85.0, 85.0, True, min_stmt_floor=92.0, coverage_jitter_pct=0.50) is False
    assert rh._is_bound_violation("true_branch_coverage_pct", 85.71, 86.22, spec, "higher_is_better", 85.0, 85.0, True, min_stmt_floor=92.0, coverage_jitter_pct=0.50) is True


@pytest.mark.fast
def test_qbm_cross_os_coverage_jitter_preserves_floors(tmp_path: Path) -> None:
    """Tolleranza cross-OS 0.50% solo in read-only check preservando floor v4.1 e update stretto."""
    other_os = "posix" if os.name == "nt" else "nt"
    def _make_cov_bl(subdir: str, b_os: str | None) -> Path:
        d = tmp_path / subdir
        d.mkdir()
        bp = _make_v4_baseline(d, schema_version="4.3", pytest_tmax=60.0, profile="hub_lean")
        doc = json.loads(bp.read_text(encoding="utf-8"))
        if b_os is not None:
            doc["baseline_os"] = b_os
        doc["metrics"]["statement_coverage_pct"].update({"value": 92.46, "threshold_min": 92.46})
        doc["metrics"]["true_branch_coverage_pct"].update({"value": 86.22, "threshold_min": 86.22})
        doc["metrics"]["combined_coverage_pct"].update({"value": 90.64, "threshold_min": 90.64})
        bp.write_text(json.dumps(doc), encoding="utf-8")
        return bp

    bp_cross = str(_make_cov_bl("cross", other_os))
    assert rc.check_baseline_compliance(bp_cross, _v4_metrics(statement_coverage_pct=92.09, true_branch_coverage_pct=85.90, combined_coverage_pct=90.29))["verdict"] == "PASS"
    assert rc.check_baseline_compliance(bp_cross, _v4_metrics(statement_coverage_pct=92.09, true_branch_coverage_pct=85.71, combined_coverage_pct=90.29))["verdict"] == "FAIL"
    assert rc.check_baseline_compliance(bp_cross, _v4_metrics(statement_coverage_pct=91.99, true_branch_coverage_pct=85.90, combined_coverage_pct=90.29))["verdict"] == "FAIL"
    assert rc.update_baseline_metrics(bp_cross, _v4_metrics(statement_coverage_pct=92.09, true_branch_coverage_pct=85.90, combined_coverage_pct=90.29))["status"] == "REJECTED"

    bp_same = str(_make_cov_bl("same", os.name))
    bp_none = str(_make_cov_bl("none", None))
    for bp_strict in (bp_same, bp_none):
        assert rc.check_baseline_compliance(bp_strict, _v4_metrics(statement_coverage_pct=92.41, true_branch_coverage_pct=86.17, combined_coverage_pct=90.59))["verdict"] == "PASS"
        assert rc.check_baseline_compliance(bp_strict, _v4_metrics(statement_coverage_pct=92.40, true_branch_coverage_pct=86.16, combined_coverage_pct=90.58))["verdict"] == "FAIL"
