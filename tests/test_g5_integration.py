# -*- coding: utf-8 -*-
"""Test L2 di integrazione per Griglia G5 (C-053, C-055, C-056, C-058)."""

from __future__ import annotations

import json
import os
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

from _internal.auto_heal_pipeline import (  # noqa: E402
    models_and_slice as heal_ms,
    rsi_bridge_helpers as heal_rsi,
    runner as heal_runner,
    schemas as heal_schemas,
)
from _internal.builder_mutation_gate.value_matrix import (  # noqa: E402
    build_grid_kill_matrix,
    extract_killing_nodeids_from_junit,
)
from _internal.healing_snapshot_rollback.manager_and_cli import HealingSnapshotManager  # noqa: E402
from _internal.healing_snapshot_rollback.models_and_io import FitnessVerdict  # noqa: E402
from _internal.nk_transcript_tools import (  # noqa: E402
    constants as ntt_const,
    locate_helper as ntt_loc,
)
from _internal.rsi_convergence_engine import (  # noqa: E402
    constants as rsi_const,
    eco_audits,
    ecosystem_gates_ext,
    ecosystem_verify,
    engine as rsi_engine,
    gt14_probes,
    lane_audit_helpers,
    report_sanitizers,
    vibe_report_helpers,
)
from _internal.rsi_convergence_engine.constants import RSIDefectVector  # noqa: E402
from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine  # noqa: E402
from _internal.sbfl_pytest_bridge import (  # noqa: E402
    bridge_core as sbfl_bridge,
    frame_extractor as sbfl_frame,
    matrix_engine as sbfl_mat,
    models as sbfl_models,
    pass_tracer as sbfl_pt,
    scoring_helpers,
)
from _internal.tensor_rsi.cold_warm_bandit import select_test_portfolio_action  # noqa: E402
from schemas.test_grid_contracts import CANONICAL_GRID_IDS  # noqa: E402

_rsi_mod = load_nk_script_module("rsi_convergence_engine")
_gard_mod = load_nk_script_module("test_grid_gardener")
_heal_mod = load_nk_script_module("auto_heal_pipeline")

pytestmark = [pytest.mark.integration, pytest.mark.grid_g5]


def _build_synthetic_grid_ws(base: Path, g5_tests: int = 5) -> Path:
    ws = base / "ws_gard"
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    man_path = ws / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json"
    man_path.parent.mkdir(parents=True, exist_ok=True)
    contracts: List[Dict[str, object]] = []
    grids: Dict[str, Dict[str, object]] = {}
    cid_num = 1
    for gid in CANONICAL_GRID_IDS:
        f_rel = "tests/test_g0_p0_fast.py" if gid == "G0" else f"tests/test_{gid.lower()}_fast.py"
        i_rel = f"tests/test_{gid.lower()}_integration.py"
        n_tests = g5_tests if gid == "G5" else 5
        c_tags = [f"C-{cid_num + k:03d}" for k in range(5)]
        for c_id in c_tags:
            contracts.append({"contract_id": c_id, "grid_id": gid, "title": f"Contract {c_id}", "target_scripts": ["scripts/a.py"], "tier": "L1", "p0_pinned": gid == "G0"})
        cid_num += 5
        grids[gid] = {"grid_id": gid, "name": f"Grid {gid}", "cap_per_grid": 150, "script_globs": ["scripts/**"], "fast_files": [f_rel], "integration_files": [i_rel], "stress_files": [], "fail_closed_full_grid": gid == "G0"}
        t_lines = [f'"""{" ".join(c_tags)}"""'] + [f"def test_{gid.lower()}_{idx}():\n    assert {idx} >= 0\n" for idx in range(n_tests)]
        (ws / f_rel).write_text("\n".join(t_lines), encoding="utf-8")
        (ws / i_rel).write_text("# empty integration placeholder\n", encoding="utf-8")
    manifest = {
        "schema_version": "5.0.0-GRID7",
        "always_on_p0_file": "tests/test_g0_p0_fast.py",
        "canonical_preserve_files": ["a", "b", "c", "d"],
        "fail_closed_triggers": ["t1", "t2", "t3", "t4", "t5"],
        "grids": grids,
        "contracts": contracts,
    }
    import json
    man_path.write_text(json.dumps(manifest), encoding="utf-8")
    return ws


def _all_green_rho1(grids: List[Dict[str, object]]) -> bool:
    return all(g["zone"] == "GREEN" and g["rho_g"] == 1.0 for g in grids)


def test_c053_verify_ecosystem_strict_unmeasured_and_diff_aware(tmp_path: Path) -> None:
    """C-053: Verifica verify_ecosystem con diff_aware, strict_unmeasured_gate e Q_v2."""
    ws = tmp_path / "ws_c053"
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / "nk_tracking").mkdir(parents=True, exist_ok=True)
    eng = _rsi_mod.RSIConvergenceEngine(workspace_root=ws)
    ok_test_rep = {"status": "PASS", "passed": True, "tests_passed": 4, "tests_failed": 0, "tests_total": 4}

    res_doc = eng.verify_ecosystem(root_dir=ws, profile="ste100_rsi", diff_aware=True, allowed_files=["README.md"], test_report=ok_test_rep)
    assert {"passed": res_doc["passed"], "tier": res_doc["certification_tier"]} == {"passed": True, "tier": "STATIC_PASS"}

    stg_py = ws / ".staging" / "scripts" / "demo_c053.py"
    stg_py.parent.mkdir(parents=True, exist_ok=True)
    stg_py.write_text("def add_one(x: int) -> int:\n    return x + 1\n", encoding="utf-8")

    res_unm = eng.verify_ecosystem(root_dir=ws, diff_aware=True, allowed_files=["scripts/demo_c053.py"], strict_unmeasured_gate=True, test_report=ok_test_rep)
    assert {"passed": res_unm["passed"], "g_hard": res_unm["g_hard"]} == {"passed": False, "g_hard": 0}
    assert "UNMEASURED_GATE" in res_unm["failed_hard_gates"]
    assert "MISSING_K_MUT_DIFF" in res_unm["unmeasured_reasons"]

    mut_rep = {"status": "PASS", "passed": True, "kill_rate": 0.90, "mutants_total": 10, "mutants_killed": 9}
    cov_rep = {"status": "PASS", "passed": True, "true_branch_coverage_pct": 85.0, "statement_coverage_pct": 90.0}
    res_ok = eng.verify_ecosystem(root_dir=ws, diff_aware=True, allowed_files=["scripts/demo_c053.py"], strict_unmeasured_gate=True, test_report=ok_test_rep, mutation_report=mut_rep, coverage_report=cov_rep)
    assert {"passed": res_ok["passed"], "g_hard": res_ok["g_hard"], "tier": res_ok["certification_tier"]} == {"passed": True, "g_hard": 1, "tier": "CERTIFIED_PASS"}


def test_c055_build_grid_kill_matrix_no_vacuous_pass_integration(tmp_path: Path) -> None:
    """C-055: Verifica end-to-end che 0 mutanti o budget 0.0 non restituiscano PASS/1.0 in build_grid_kill_matrix."""
    ws = tmp_path / "ws_km_vac"
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "empty_m.py").write_text("# commento senza codice mutabile\n", encoding="utf-8")
    (ws / "scripts" / "real_m.py").write_text(
        "def eval_num(x: int, flag: bool) -> int:\n"
        "    if x > 0 and flag:\n        return x + 1\n"
        "    if x < 0:\n        return x - 1\n    return 0\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_m.py").write_text("def test_ok() -> None:\n    assert True\n", encoding="utf-8")

    km_unm = build_grid_kill_matrix(ws, "G5", ["scripts/empty_m.py"], ["tests/test_m.py"], per_mutant_timeout=10.0, total_budget_sec=10.0)
    assert {"status": km_unm["status"], "kill_rate": km_unm["kill_rate"], "total": km_unm["mutants_total"]} == {"status": "UNMEASURED", "kill_rate": 0.0, "total": 0}

    km_fail = build_grid_kill_matrix(ws, "G5", ["scripts/real_m.py"], ["tests/test_m.py"], per_mutant_timeout=10.0, total_budget_sec=0.0)
    assert {"status": km_fail["status"], "kill_rate": km_fail["kill_rate"], "ex": km_fail["budget_exhausted"]} == {"status": "FAIL", "kill_rate": 0.0, "ex": True}


def test_c056_lazy_kill_matrix_without_fail_fast(tmp_path: Path) -> None:
    """C-056: Verifica Kill-Matrix lazy senza -x, test dominati, protezione P0 e guardia XXE."""
    xxe_xml = tmp_path / "xxe.xml"
    xxe_xml.write_text('<!DOCTYPE x [<!ENTITY a "1">]><testsuite/>', encoding="utf-8")
    with pytest.raises(ValueError):
        extract_killing_nodeids_from_junit(xxe_xml)

    ws = tmp_path / "ws_km"
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "calc_km.py").write_text(
        "def eval_num(x: int, flag: bool) -> int:\n    if x > 0 and flag:\n        return x + 1\n    if x < 0:\n        return x - 1\n    return 0\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_calc_km.py").write_text(
        "from scripts.calc_km import eval_num\n"
        "def test_full() -> None:\n    assert (eval_num(2, True), eval_num(2, False), eval_num(-2, False), eval_num(0, True)) == (3, 0, -3, 0)\n"
        "def test_pinned_dup() -> None:\n    assert eval_num(2, True) == 3\n"
        "def test_weak_dup() -> None:\n    assert eval_num(2, True) == 3\n",
        encoding="utf-8",
    )
    km = build_grid_kill_matrix(
        ws, "G5", ["scripts/calc_km.py"], ["tests/test_calc_km.py"],
        max_mutants_per_file=2, per_mutant_timeout=10.0, total_budget_sec=30.0,
        p0_pinned=["tests/test_calc_km.py::test_pinned_dup"],
    )
    assert km["status"] == "PASS" and km["baseline_passed"] is True
    assert km["mutants_total"] >= 2 and km["mutants_killed"] >= 2
    assert "tests/test_calc_km.py::test_pinned_dup" in km["protected_nodeids"]
    assert "tests/test_calc_km.py::test_pinned_dup" not in km["dominated_nodeids"]
    assert "tests/test_calc_km.py::test_weak_dup" in km["dominated_nodeids"]


def test_c056_grid_gardener_three_zone_and_rho(tmp_path: Path) -> None:
    """C-056: Verifica Governatore 3-Zone GREEN/AMBER/RED, vincolo rho_g <= 3.0 e proposal_only."""
    import json

    amber = select_test_portfolio_action("G5", 95, 40)
    assert {"zone": amber["zone"], "rho_ex": amber["rho_exceeded"]} == {"zone": "AMBER", "rho_ex": False}

    ws_green = _build_synthetic_grid_ws(tmp_path / "green_case", g5_tests=5)
    rc_ok, out_ok, _ = call_script_main_captured(_gard_mod, ["--audit-all-grids", "--workspace-root", str(ws_green), "--json"])
    rep_ok = json.loads(out_ok)
    assert {"rc": rc_ok, "prop": rep_ok["proposal_only"], "passed": rep_ok["passed"]} == {"rc": 0, "prop": True, "passed": True}
    assert _all_green_rho1(rep_ok["grids"]) is True

    ws_red = _build_synthetic_grid_ws(tmp_path / "red_case", g5_tests=16)
    rc_red, out_red, _ = call_script_main_captured(_gard_mod, ["--grid", "G5", "--analyze", "--workspace-root", str(ws_red), "--json"])
    rep_red = json.loads(out_red)
    g5_row = rep_red["grids"][0]
    assert {"rc": rc_red, "prop": rep_red["proposal_only"]} == {"rc": 1, "prop": True}
    assert {"zone": g5_row["zone"], "rho_ex": g5_row["rho_exceeded"], "blk": g5_row["cap_blocked"]} == {"zone": "RED", "rho_ex": True, "blk": True}


def test_c058_auto_heal_2strike_and_sbfl_repair(tmp_path: Path) -> None:
    """C-058: Verifica circuit breaker 2-Strike con rollback e convergenza SBFL."""
    ws = tmp_path / "ws_heal"
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "tests" / "__init__.py").write_text("", encoding="utf-8")
    buggy_f = ws / "scripts" / "buggy_c058.py"
    buggy_f.write_text("def calc(x: int) -> int:\n    return x - 1\n", encoding="utf-8")
    (ws / "tests" / "test_buggy_c058.py").write_text("from scripts.buggy_c058 import calc\ndef test_calc_ok() -> None:\n    assert calc(2) == 3\n", encoding="utf-8")

    pipe = _heal_mod.AutoHealPipeline(cwd=ws, max_cycles=3)
    rep_fail = pipe.run_pipeline(["pytest", "tests/test_buggy_c058.py"], "scripts/buggy_c058.py", repair_callback=lambda _loc, _c: True)
    assert {"ok": rep_fail.success, "esc": rep_fail.escalation_required, "cyc": rep_fail.cycles_used, "rb": rep_fail.rolled_back} == {"ok": False, "esc": True, "cyc": 2, "rb": True}
    assert "2-Strike" in rep_fail.message

    def _fix_cb(loc: object, _cycle: int) -> bool:
        if "buggy_c058" in str(getattr(loc, "file_path", "")):
            buggy_f.write_text("def calc(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
            return True
        return False

    rep_ok = pipe.run_pipeline(["pytest", "tests/test_buggy_c058.py"], "scripts/buggy_c058.py", repair_callback=_fix_cb)
    assert {"ok": rep_ok.success, "cyc": rep_ok.cycles_used, "fail": rep_ok.final_failed, "esc": rep_ok.escalation_required, "dk": rep_ok.rsi_delta} == {"ok": True, "cyc": 1, "fail": 0, "esc": False, "dk": 0}



def test_g5_healing_snapshot_rollback_paths(tmp_path: Path) -> None:
    """Copre rami rollback_to_snapshot, cleanup e path escape in healing_snapshot_rollback."""
    mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", lane_id="g5_rb", repo_root=tmp_path)
    f1 = tmp_path / "a.txt"
    f1.write_text("v1", encoding="utf-8")
    sid = mgr.create_snapshot([f1])
    f1.write_text("v2", encoding="utf-8")
    res = mgr.rollback_to_snapshot(sid)
    assert res and f1.read_text(encoding="utf-8") == "v1"
    mgr.cleanup(snapshot_id=sid)
    assert sid not in mgr.active_snapshots
    assert mgr.evaluate_fitness(6, 1, 5, 2, 1).verdict == FitnessVerdict.IMPROVED


def test_g5_rsi_lane_audit_helpers(tmp_path: Path) -> None:
    """Copre lane_audit_helpers.py (build_gt14_raw_bundle, resolve_gt14_bundle_path, is_active_staged_py)."""
    ws = tmp_path / "ws_lah"
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    p_leg = lane_audit_helpers.resolve_gt14_bundle_path(ws, None)
    p_lane = lane_audit_helpers.resolve_gt14_bundle_path(ws, lane_id="l1")
    probes_ok = {k: {"passed": True} for k in ("registry_verify", "preflight_check", "ast_guard", "rsi_verify", "quality_baseline", "dast_overlay")}
    raw_b = lane_audit_helpers.build_gt14_raw_bundle(ws, "l1", ws / "out.json", 0.1, probes_ok, {"skipped": True}, False, False)
    assert {"leg": p_leg.name.startswith("gt14_audit_bundle_"), "lane": p_lane.name.endswith("_l1.json"), "ok": raw_b["passed"]} == {"leg": True, "lane": True, "ok": True}


def test_g5_rsi_constants_and_cache(tmp_path: Path) -> None:
    """Copre rsi_convergence_engine/constants.py (_collect_overlay_md_files, load_staging_deleted_set_impl)."""
    ws = tmp_path / "ws_rc"
    (ws / ".staging" / "docs").mkdir(parents=True)
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["docs/old.md"]}), encoding="utf-8")
    (ws / "docs").mkdir()
    (ws / "docs" / "old.md").write_text("# Old", encoding="utf-8")
    (ws / ".staging" / "docs" / "new.md").write_text("# New", encoding="utf-8")
    deleted = rsi_const.load_staging_deleted_set_impl(ws)
    mds = rsi_const._collect_overlay_md_files(ws, "docs", recursive=True)
    assert "docs/old.md" in deleted and [p.name for p in mds] == ["new.md"]
    assert rsi_const.normalize_rel_for_root(ws, f"{ws.name}/docs/new.md") == "docs/new.md"


def test_g5_auto_heal_schemas_and_dspy() -> None:
    """Copre validazione strict Pydantic in auto_heal_pipeline/schemas.py."""
    rep = heal_schemas.DiagnoseSliceReport(success=False, target_file="a.py", exit_code=1, tests_passed=0, tests_failed=1, failure_category="ASSERTION_ERROR", message="fail")
    assert rep.failure_category == "ASSERTION_ERROR" and rep.exit_code == 1
    with pytest.raises(Exception):
        heal_schemas.CodeSlice(start_line=1, end_line=1, target_line=1, content="x", extra_field=1)  # type: ignore[call-arg]


def test_g5_ntt_locate_helper_edges(tmp_path: Path) -> None:
    """Copre locate_helper.py e nk_transcript_tools/constants.py."""
    sub_tr = tmp_path / "sub.jsonl"
    sub_tr.write_text(json.dumps({"content": "<SYSTEM_MESSAGE> sender=parent <env_capsule>"}) + "\n", encoding="utf-8")
    main_tr = tmp_path / "main.jsonl"
    main_tr.write_text(json.dumps({"source": "USER", "content": "hi"}) + "\n" + json.dumps({"source": "MODEL", "content": "ok"}) + "\n", encoding="utf-8")
    assert ntt_loc.is_subagent_transcript_file(sub_tr) is True
    assert ntt_loc.is_subagent_transcript_file(main_tr) is False
    assert ntt_loc.count_transcript_steps(main_tr)[0] == 2
    assert len(ntt_loc.load_transcript_records(main_tr)) == 2
    assert ntt_const.is_read_file_output("Showing lines 1-10 of 20") is True
    assert ntt_const._has_missing_path_error("ERROR", "FileNotFoundError: x") is True


def test_g5_sbfl_matrix_engine_edges() -> None:
    """Copre CoverageMatrix.from_records, SBFLEngine e frame_extractor."""
    empty_m = sbfl_mat.CoverageMatrix.from_records([])
    assert sbfl_mat.SBFLEngine().analyze(empty_m) == []
    recs = [
        scoring_helpers.CoverageRecord(test_id="t1", passed=False, executed_statements=["a.py:1", "a.py:2"]),
        scoring_helpers.CoverageRecord(test_id="t2", passed=True, executed_statements=["a.py:2"]),
    ]
    ranked = sbfl_mat.SBFLEngine().analyze(sbfl_mat.CoverageMatrix.from_records(recs))
    assert ranked[0].statement == "a.py:1" and ranked[1].rank == 2
    assert sbfl_frame._find_enclosing_ast_span("def broken(:", 5, 10) == (3, 7)
    item = sbfl_frame._fit_slice_to_token_budget("a.py:1", 0.5, ["x = 1", "y = " + ("z" * 400)], max_tokens=20)
    assert item["tokens"] <= 20


def test_g5_rsi_ecosystem_verify_gates(tmp_path: Path) -> None:
    """Copre ecosystem_verify_impl e eco_audits._load_agv_symbol."""
    ws = tmp_path / "ws_ev"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    dry_f = tmp_path / "dast.json"
    dry_f.write_text('{"status": "PASS", "is_dry_run": true}', encoding="utf-8")
    res = ecosystem_verify.verify_ecosystem_impl(eng, root_dir=ws, dast_report=dry_f, strict_unmeasured_gate=True)
    assert res["passed"] is False and "UNMEASURED_DRY_RUN" in res["unmeasured_components"]
    assert eco_audits._load_agv_symbol(tmp_path, "nonexistent_mod_xyz", "fn") is None
    assert eco_audits._normalize_allowed_patterns("a.py, b.py") == ["a.py", "b.py"]


def test_g5_report_sanitizers_dast_flags_and_counts() -> None:
    """Copre _DAST_FAIL_FLAG_REASONS e parse_injected_counts_ext con metriche NaN/Inf."""
    assert report_sanitizers.audit_dast_report_payload({"status": "PASS", "memory_exceeded": True})["passed"] is False
    assert report_sanitizers.audit_dast_report_payload({"status": "PASS", "is_dry_run": True})["passed"] is False
    assert report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "duration_s": -1.0})[0] is False
    assert report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "tests_failed": 0})[0] is True


def test_g5_vibe_report_helpers_strict_injected_block(tmp_path: Path) -> None:
    """Copre _eval_injected_or_block_strict e _build_injected_check in vibe_report_helpers.py."""
    unm, checks, viols = [], {}, []
    res = vibe_report_helpers._eval_injected_or_block_strict({"tests_passed": 1}, True, False, [], unm, checks, viols)
    assert res == (1, 0, 0) and "benchmark_suite" in unm
    chk = vibe_report_helpers._build_injected_check({"tests_total": 2, "duration_s": 0.5}, (2, 0, 0, 0, 0))
    assert chk["passed"] is True and chk["duration_s"] == 0.5
    _ = tmp_path


def test_g5_gt14_probes_extract_and_dast_cov() -> None:
    """Copre _pick_probe_num, _has_cov_metrics e _pick_effective_dast_report in gt14_probes.py."""
    assert gt14_probes._pick_probe_num({"duration_s": True}, {"duration_s": 1.5}, "duration_s") is None
    assert gt14_probes._pick_probe_num({}, {"duration_s": 1.5}, "duration_s") == 1.5
    assert gt14_probes._has_cov_metrics({"true_branch_coverage_pct": 80.0, "statement_coverage_pct": 90.0}) is True
    assert gt14_probes._has_cov_metrics(None) is False
    assert gt14_probes._pick_effective_dast_report(True, {"skipped": True, "passed": True}, None) is None
    assert gt14_probes._pick_effective_dast_report(True, {"skipped": False, "passed": True}, None) == {"skipped": False, "passed": True}


def test_g5_ecosystem_gates_ext_conflict_files(tmp_path: Path) -> None:
    """Copre _has_active_epistemic_conflict e build_q_v2_kwargs_ext in ecosystem_gates_ext.py."""
    ws = tmp_path / "ws_conf"
    conf_f = ws / "nk_tracking" / "epistemic_conflict_report.json"
    conf_f.parent.mkdir(parents=True)
    conf_f.write_text('{"status": "HALT_EPISTEMIC_CONFLICT"}', encoding="utf-8")
    assert ecosystem_gates_ext._has_active_epistemic_conflict(ws, {}) is True
    kw = ecosystem_gates_ext.build_q_v2_kwargs_ext(ws, "code_rsi", RSIDefectVector(), {}, [], ["w1"], True, True, True, ["a.py"], 0, None)
    assert {"py": kw["has_python_diff"], "ste": kw["ste100_score"], "dast": kw["dast_passed"]} == {"py": True, "ste": 0.9, "dast": 0}


def test_g5_auto_heal_runner_escalation_on_2strike(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre escalation 2-strike in AutoHealPipeline.run_pipeline in-process (zero subprocess)."""
    ws = tmp_path / "ws_2s"
    (ws / "scripts").mkdir(parents=True)
    tgt = ws / "scripts" / "b.py"
    tgt.write_text("def f(x: int) -> int:\n    return x - 1\n", encoding="utf-8")
    pipe = heal_runner.AutoHealPipeline(cwd=ws, max_cycles=3)
    fail_sum = sbfl_models.PytestRunSummary(total_tests=1, passed_count=0, failed_count=1, error_count=0, exit_code=1, duration_sec=0.01)
    loc = heal_ms.OchiaiBridgeLocation(file_path="scripts/b.py", line_number=2, suspiciousness=1.0, error_type="AssertionError", error_message="bad")
    monkeypatch.setattr(pipe.bridge, "run_and_diagnose", lambda **_k: (fail_sum, loc))
    rep = pipe.run_pipeline(["pytest", "tests/t.py"], "scripts/b.py", repair_callback=lambda _l, _c: True)
    assert {"ok": rep.success, "esc": rep.escalation_required, "cyc": rep.cycles_used} == {"ok": False, "esc": True, "cyc": 2}


@pytest.mark.integration
def test_c054_pass_tracer_parsers_and_target_compaction(tmp_path: Path) -> None:
    """[C-054] Copre parser JSON e compattazione target in sbfl_pytest_bridge.pass_tracer."""
    assert sbfl_pt._parse_pass_counts_json(tmp_path / "missing.json") is None
    bad_j = tmp_path / "bad.json"
    bad_j.write_text("{bad", encoding="utf-8")
    assert sbfl_pt._parse_pass_counts_json(bad_j) is None
    bad_j.write_text("[]", encoding="utf-8")
    assert sbfl_pt._parse_pass_counts_json(bad_j) is None
    cnt_j = tmp_path / "counts.json"
    cnt_j.write_text(json.dumps({"badkey": 1, "a.py::x": 1, "b.py::0": 1, "d/m.py::12": 3}), encoding="utf-8")
    parsed_c = sbfl_pt._parse_pass_counts_json(cnt_j)
    assert parsed_c == {("d/m.py", 12): 3, ("m.py", 12): 3}
    rec_j = tmp_path / "recs.json"
    assert sbfl_pt._parse_coverage_records_json(rec_j) is None
    rec_j.write_text(json.dumps([1, {"test_id": "t1", "passed": True, "executed_statements": ["a.py:1"]}]), encoding="utf-8")
    recs = sbfl_pt._parse_coverage_records_json(rec_j)
    assert recs is not None and len(recs) == 1
    big = [f"tests/t{i % 3}.py::test_{i}_long_name_padding_abcdef" for i in range(250)]
    u_files, nodeids = sbfl_pt._select_pytest_cli_targets(big)
    assert len(u_files) == 3 and nodeids is not None
    assert sbfl_pt._format_hint_filename("mod") == "mod.py"
    assert sbfl_pt._limit_selected_tests(["a", "b", "c"], max_tests=2) == ["a", "b"]


@pytest.mark.integration
def test_c054_pass_tracer_batched_and_fallback_inprocess(tmp_path: Path) -> None:
    """[C-054] Copre collect_passed_lines_batched, collect_coverage_records_batched e fallback in-process."""
    def _fake_run(**kw: Any) -> tuple[int, str, str]:
        plugin_dir = Path(kw["env"]["PYTHONPATH"].split(os.pathsep)[0])
        (plugin_dir / "pass_line_counts.json").write_text('{"scripts/x.py::4": 2}', encoding="utf-8")
        (plugin_dir / "coverage_records.json").write_text(
            json.dumps([{"test_id": "t::ok", "passed": True, "executed_statements": ["scripts/x.py:4"]}]),
            encoding="utf-8",
        )
        return 0, "", ""

    assert sbfl_pt.collect_passed_lines_batched(["  "], tmp_path, _fake_run) == {}
    assert sbfl_pt.collect_coverage_records_batched(["  "], tmp_path, _fake_run) == ({}, [])
    batched = sbfl_pt.collect_passed_lines_batched(["t.py::ok"], tmp_path, _fake_run, target_file_hint="scripts/x.py")
    assert batched is not None and batched[("x.py", 4)] == 2
    cnts, recs = sbfl_pt.collect_coverage_records_batched(["t.py::ok"], tmp_path, _fake_run, target_file_hint="scripts/x.py")
    assert cnts is not None and recs is not None and len(recs) == 1
    fb = sbfl_pt._collect_passed_lines_trace_fallback(["t.py::ok"], tmp_path, tmp_path, _fake_run, "x", 10.0)
    assert fb[("x.py", 4)] == 2


@pytest.mark.integration
def test_c054_sbfl_bridge_core_mirror_and_run_diagnose(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-054] Copre _create_nvme_mirror, collect_passed_line_counts e run_and_diagnose in bridge_core."""
    ws = tmp_path / "ws_sbfl"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "root_helper.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts" / "m.py").write_text("def f():\n    assert False\n", encoding="utf-8")
    mir, bt = sbfl_bridge._create_nvme_mirror(ws)
    assert (mir / "root_helper.py").is_file() and bt.is_dir()
    sbfl_bridge.safe_rmtree(mir.parent)

    br = sbfl_bridge.SBFLPytestBridge(cwd=ws)
    monkeypatch.setattr(sbfl_bridge, "_resolve_monitoring_conflict", lambda: False)
    monkeypatch.setattr(sbfl_bridge, "_resolve_safe_subprocess_run", lambda: (lambda **_k: (1, "tests/t.py::ok PASSED\ntests/t.py::bad FAILED\nscripts/m.py:2: AssertionError", "")))
    monkeypatch.setattr(sbfl_bridge, "_collect_passed_lines_trace_fallback", lambda *_a, **_k: {("m.py", 2): 1})
    assert br.collect_passed_line_counts(["tests/t.py::ok"], target_file_hint="scripts/m.py")[("m.py", 2)] == 1
    summ, loc = br.run_and_diagnose(["pytest", "tests/t.py"], target_file_hint="scripts/m.py")
    assert summ.failed_count == 1 and loc is not None and loc.line_number == 2
    assert br.extract_failure_location(br.parse_pytest_output("1 passed", "", 0)) is None


@pytest.mark.integration
def test_c053_rsi_engine_cli_dispatch_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-053] Copre run_rsi_cli (--ab-benchmark, --verify-canary, --emit-gt14-bundle, --vibe-check, --test-report err)."""
    assert rsi_engine.run_ab_benchmark(tmp_path)["status"] == "RETIRED"
    assert rsi_engine.run_rsi_cli(["--ab-benchmark", "--root", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "RETIRED"
    assert rsi_engine.run_rsi_cli(["--verify-canary", "--root", str(tmp_path)]) in (0, 1)
    capsys.readouterr()

    monkeypatch.setattr(rsi_engine.RSIConvergenceEngine, "emit_gt14_bundle", lambda self, **_k: {"passed": True, "status": "PASS", "probes_executed": 6, "bundle_path": "b.json", "elapsed_ms": 1.0})
    assert rsi_engine.run_rsi_cli(["--emit-gt14-bundle", "--root", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "PASS"

    (tmp_path / "doc.md").write_text("# Titolo\n\nFrase breve.\n", encoding="utf-8")
    assert rsi_engine.run_rsi_cli(["--vibe-check", str(tmp_path), "--root", str(tmp_path), "--json"]) in (0, 1)
    capsys.readouterr()
    assert rsi_engine.run_rsi_cli(["--verify", "--root", str(tmp_path), "--test-report", str(tmp_path / "no.json"), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "FAIL"


@pytest.mark.integration
def test_c053_gt14_probes_targets_metrics_and_baseline(tmp_path: Path) -> None:
    """[C-053] Copre _collect_ast_guard_targets, _run_ast_guard_probe, _extract_probe_live_metrics e _run_quality_baseline_probe."""
    ws = tmp_path / "ws_gt14"
    (ws / ".agents" / "skills" / "s1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "s1" / "SKILL.md").write_text("# s1\n", encoding="utf-8")
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    stg = ws / ".staging"
    tgts, scope = gt14_probes._collect_ast_guard_targets(ws, stg)
    assert scope == "production_scripts_and_tests" and len(tgts) == 1
    assert gt14_probes._count_live_overlay_skills(ws, stg) == 1
    empty_ast = gt14_probes._run_ast_guard_probe(tmp_path / "empty_ws", tmp_path / "empty_stg", lambda *_a, **_k: None)
    assert empty_ast["skipped"] is True

    dast_rep = gt14_probes._build_dast_test_report({"pytest": {"executed": True, "tests_passed": 3, "tests_total": 3, "duration_s": 0.4, "true_branch_coverage_pct": 85.0}})
    assert dast_rep is not None and dast_rep["tests_passed"] == 3
    probes = {"ast_guard": {"skipped": False, "sast_critical": 0}, "rsi_verify": {"delta_k": 0, "fitness_q": 95.0, "checks": {"benchmark_suite": {"executed": True, "tests_passed": 3, "tests_total": 3}}}}
    live_m, measured, rate = gt14_probes._extract_probe_live_metrics(ws, stg, probes, dast_rep, True)
    assert measured is True and rate == 100.0 and live_m["skills_audited"] == 1
    qb_miss = gt14_probes._run_quality_baseline_probe(ws, stg, probes, dast_rep, lambda *_a, **_k: types.SimpleNamespace())
    assert qb_miss["status"] == "MISSING"


@pytest.mark.integration
def test_c058_auto_heal_rsi_bridge_helpers_paths(tmp_path: Path) -> None:
    """[C-058] Copre _resolve_prod_baseline_code, _resolve_telemetry_target, _classify_qd_violations e helper diagnostic."""
    ws = tmp_path / "ws_heal"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    prod_f = ws / "scripts" / "m.py"
    stg_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "m.py"
    prod_f.write_text("X = 1\n", encoding="utf-8")
    stg_f.write_text("X = 2\n", encoding="utf-8")
    assert "X = 1" in heal_rsi._resolve_prod_baseline_code(stg_f)
    assert "lanes" not in str(heal_rsi._resolve_telemetry_target(ws))
    assert "nk_auto_heal_telemetry" in str(heal_rsi._resolve_telemetry_target(ws, lane_id="l1"))

    viols = [
        types.SimpleNamespace(rule_id="QD-CC-REGRESSION", symbol_name="ok_fn", severity="MEDIUM"),
        types.SimpleNamespace(rule_id="QD-SCOPE-CREEP", symbol_name="s", severity="HIGH"),
        types.SimpleNamespace(rule_id="OTHER-HI", symbol_name="s", severity="HIGH"),
        types.SimpleNamespace(rule_id="OTHER-LO", symbol_name="s", severity="LOW"),
    ]
    counts = heal_rsi._classify_qd_violations(viols, post_metrics={"ok_fn": {"cc": 5, "nesting": 1}})
    assert counts == (1, 0, 1, 1)
    assert heal_rsi._collect_quality_findings(ws / "a.txt", "a", "b") == (0, 0, 0, 0)
    loc = heal_ms.OchiaiBridgeLocation(file_path="scripts/m.py", line_number=1, suspiciousness=0.9, error_type="ValueError", error_message="bad")
    assert "AUTO-HEALED" in heal_rsi._format_patch_note(loc, 1)
    assert "2-Strike" in heal_rsi._build_exhausted_message(True, True, heal_rsi._hypothesis_key(loc, prod_f))
    heal_rsi._invoke_repair_cb(lambda _l, _c: (_ for _ in ()).throw(RuntimeError("boom")), loc, 1)
