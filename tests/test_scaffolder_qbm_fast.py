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
from _internal.quality_baseline_manager import cli as qbm_cli
from _internal.quality_baseline_manager import profile_bounds, ratchet_core
from quality_baseline_manager import check_baseline_compliance


@pytest.mark.fast
def test_qbm_v5_profile_bounds_drop_995_and_monkeypatch() -> None:
    b = profile_bounds.get_profile_bounds("hub_lean", "5.0")
    assert b["tests_floor"] == 1
    assert b["monkeypatch_density_mandatory"] is False
    assert b["diff_line_coverage_floor"] == 80.0
    assert b["diff_branch_coverage_floor"] == 75.0
    assert "monkeypatch_density" not in b["required_keys"]
    assert "total_golden_tests" not in b["required_keys"]
    assert ratchet_core._resolve_write_schema_version((5, 0)) == "5.0"


@pytest.mark.fast
def test_qbm_v5_allows_compacted_test_count_and_enforces_diff_cov(tmp_path: Path) -> None:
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
    base_m = {
        "unit_tests_total": 200,
        "unit_tests_passed": 200,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "sast_critical_violations": 0,
    }
    assert check_baseline_compliance(str(bl_p), base_m)["verdict"] == "PASS"
    res_ok = check_baseline_compliance(str(bl_p), {**base_m, "diff_line_coverage_pct": 85.0, "diff_branch_coverage_pct": 78.0})
    assert res_ok["verdict"] == "PASS", res_ok
    res_bad = check_baseline_compliance(str(bl_p), {**base_m, "diff_line_coverage_pct": 60.0, "diff_branch_coverage_pct": 50.0})
    assert res_bad["verdict"] == "FAIL"
    bad_metrics = {r["metric"] for r in res_bad["regressions"]}
    assert "diff_line_coverage_pct" in bad_metrics and "diff_branch_coverage_pct" in bad_metrics


@pytest.mark.fast
def test_qbm_cli_skips_duplicate_base_duration() -> None:
    assert qbm_cli._should_measure_base_duration("update") is False
    assert qbm_cli._should_measure_base_duration("recalibrate") is False


@pytest.mark.fast
def test_project_layout_detects_hub_and_external(tmp_path: Path) -> None:
    hub_layout = resolve_project_layout(HUB_ROOT)
    assert hub_layout["is_external_app"] is False
    (tmp_path / "src_app").mkdir()
    ext_layout = resolve_project_layout(tmp_path)
    assert ext_layout["is_external_app"] is True


@pytest.mark.fast
def test_external_project_scaffolder_and_mutation_gate_behavioral(tmp_path: Path) -> None:
    import ast
    from _internal import builder_mutation_gate as bmg
    from _internal import external_project_scaffolder as eps

    dirs, files_map, init_targets = eps.build_template_spec("DemoApp", tmp_path / "demo", template="python")
    assert "src" in dirs and "tests" in dirs
    assert "nk_project.json" in files_map and "nk_tracking/quality_baseline.json" in files_map
    assert "src/__init__.py" in init_targets
    pentad = eps.build_pentad_genome_templates("DemoApp")
    assert set(pentad) == {"concept_map.md", "structural_tree.md", "implementation_plan.md", "repo_map.md", "PATCH_NOTES.md"}
    with pytest.raises(ValueError):
        eps.build_template_spec("Bad", tmp_path / "bad", template="cobol")

    cmp_node = ast.parse("x == 1", mode="eval").body
    assert bmg.match_operator_for_node(cmp_node, None) == "ComparisonFlip"
    mutated = bmg.apply_node_mutation(cmp_node, "ComparisonFlip")
    assert mutated == "x != 1"
    path_div = ast.parse("root / 'file.py'", mode="eval").body
    assert isinstance(path_div, ast.BinOp) and bmg.is_path_div_binop(path_div) is True
    assert bmg.match_operator_for_node(path_div, None) is None
