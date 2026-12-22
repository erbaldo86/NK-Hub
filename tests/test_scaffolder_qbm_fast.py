# -*- coding: utf-8 -*-
"""Domain suite: QBM Schema v5.0 (diff-coverage, no 995 floor), scaffolder, project_layout & mutation gate."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common.project_layout import resolve_project_layout
from quality_baseline_manager import check_baseline_compliance
from _internal.quality_baseline_manager import profile_bounds
from _internal.quality_baseline_manager import cli as qbm_cli


@pytest.mark.fast
def test_qbm_v5_profile_bounds_drop_995_and_monkeypatch() -> None:
    b = profile_bounds.get_profile_bounds("hub_lean", "5.0")
    assert b["tests_floor"] == 1
    assert b["monkeypatch_density_mandatory"] is False
    assert b["diff_line_coverage_floor"] == 80.0
    assert b["diff_branch_coverage_floor"] == 75.0
    assert "monkeypatch_density" not in b["required_keys"]
    assert "total_golden_tests" not in b["required_keys"]


@pytest.mark.fast
def test_qbm_v5_allows_compacted_test_count(tmp_path: Path) -> None:
    bl_p = tmp_path / "quality_baseline.json"
    bl_p.write_text(
        json.dumps({
            "schema_version": "5.0",
            "project_profile": "hub_lean",
            "metrics": {
                "unit_tests_total": {"value": 1225, "threshold_min": 1, "direction": "higher_is_better"},
                "unit_tests_passed": {"value": 1225, "threshold_min": 1, "direction": "higher_is_better"},
                "unit_tests_pass_pct": {"value": 100.0, "threshold_min": 100.0, "direction": "higher_is_better"},
                "pass_rate_pct": {"value": 100.0, "threshold_min": 100.0, "direction": "higher_is_better"},
                "failed_tests": {"value": 0, "threshold_max": 0, "direction": "lower_is_better"},
                "tests_skipped": {"value": 0, "threshold_max": 0, "direction": "lower_is_better"},
                "sast_critical_violations": {"value": 0, "threshold_max": 0, "direction": "lower_is_better"},
            },
        }),
        encoding="utf-8",
    )
    res = check_baseline_compliance(
        str(bl_p),
        {
            "unit_tests_total": 200,
            "unit_tests_passed": 200,
            "unit_tests_pass_pct": 100.0,
            "pass_rate_pct": 100.0,
            "failed_tests": 0,
            "tests_skipped": 0,
            "sast_critical_violations": 0,
        },
    )
    assert res["verdict"] == "PASS", res


@pytest.mark.fast
def test_qbm_cli_skips_duplicate_base_duration() -> None:
    assert qbm_cli._should_measure_base_duration("update") is False
    assert qbm_cli._should_measure_base_duration("recalibrate") is False


@pytest.mark.fast
def test_project_layout_detects_hub_and_external(tmp_path: Path) -> None:
    hub_layout = resolve_project_layout(HUB_ROOT)
    assert isinstance(hub_layout, dict)
    (tmp_path / "src_app").mkdir()
    ext_layout = resolve_project_layout(tmp_path)
    assert ext_layout.get("is_external_app") is True
