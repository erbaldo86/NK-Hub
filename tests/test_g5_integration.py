# -*- coding: utf-8 -*-
"""Test L2 di integrazione per Griglia G5 (C-053, C-055, C-056, C-058)."""

from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

from _internal.auto_heal_pipeline import (  # noqa: E402
    diagnose_helper as heal_diag,
    models_and_slice as heal_ms,
    rsi_bridge_helpers as heal_rsi,
    runner as heal_runner,
    schemas as heal_schemas,
)
from _internal.builder_mutation_gate import (  # noqa: E402
    audit_mode,
    mutant_gen,
    report_builders as mut_rb,
    runner as mut_runner,
    target_prep,
    value_matrix as vm,
)
from _internal.builder_mutation_gate.value_matrix import (  # noqa: E402
    build_grid_kill_matrix,
    extract_killing_nodeids_from_junit,
)
from _internal.healing_snapshot_rollback.manager_and_cli import HealingSnapshotManager  # noqa: E402
from _internal.healing_snapshot_rollback.models_and_io import FitnessVerdict  # noqa: E402
from _internal.rsi_convergence_engine import (  # noqa: E402
    constants as rsi_const,
    eco_audits,
    ecosystem_verify,
    engine as rsi_engine,
    gt14_probes,
    lane_audit_helpers,
    loop_and_cove as rsi_lc,
    sast_scanner,
    vibe_report_helpers,
)
from _internal.rsi_convergence_engine.constants import RSIDefectVector, RSIIterationRecord  # noqa: E402
from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine  # noqa: E402
from _internal.rsi_convergence_engine.loop_and_cove import check_hard_gate_regression_impl  # noqa: E402
from _internal.sbfl_pytest_bridge import (  # noqa: E402
    bridge_core as sbfl_bridge,
    models as sbfl_models,
    pass_tracer as sbfl_pt,
    runner_and_cli as sbfl_cli,
    scoring_helpers as sbfl_sh,
)
from _internal.tensor_rsi.cold_warm_bandit import select_test_portfolio_action  # noqa: E402
from schemas.test_grid_contracts import CANONICAL_GRID_IDS  # noqa: E402

_rsi_mod = load_nk_script_module("rsi_convergence_engine")
_gard_mod = load_nk_script_module("test_grid_gardener")
_heal_mod = load_nk_script_module("auto_heal_pipeline")
_hb_mod = load_nk_script_module("async_heartbeat_signaler")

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
    assert _gard_mod._has_grid_cap_violation(["GRID_TIER_CAP_EXCEEDED:G5:l2:31>30"], ["G5"]) is True
    assert _gard_mod._has_grid_cap_violation(["GRID_TIER_CAP_EXCEEDED:G4:l2:31>30"], ["G5"]) is False
    orig_agc = _gard_mod.audit_grid_caps
    try:
        from types import SimpleNamespace
        fake_cap = SimpleNamespace(per_grid_counts={g: 1 for g in _gard_mod.CANONICAL_GRID_IDS}, total_tests=7, p0_count=0, contracts_covered=7, contracts_total=7, violations=["GRID_TIER_CAP_EXCEEDED:G5:l2:31>30"])
        _gard_mod.audit_grid_caps = lambda *_a, **_kw: fake_cap
        cap_fail = _gard_mod._evaluate_grid_rows(ws_green, None, "G5")
        assert cap_fail["passed"] is False and cap_fail["status"] == "FAIL"
    finally:
        _gard_mod.audit_grid_caps = orig_agc
    with pytest.raises(FileNotFoundError):
        call_script_main_captured(_gard_mod, ["--audit-all-grids", "--workspace-root", str(tmp_path / "missing_grid_ws"), "--json"])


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

    fast_cmd = ["pytest", "-q", "--no-header", "-p", "no:cacheprovider", "tests/test_buggy_c058.py"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
        pipe = _heal_mod.AutoHealPipeline(cwd=ws, max_cycles=3)
        fail_sum = sbfl_models.PytestRunSummary(
            total_tests=1, passed_count=0, failed_count=1, error_count=0,
            exit_code=1, duration_sec=0.01,
            failed_test_names=["tests/test_buggy_c058.py::test_calc_ok"],
        )
        fail_loc = sbfl_models.OchiaiBridgeLocation(
            file_path="scripts/buggy_c058.py", line_number=2, suspiciousness=1.0,
            error_type="AssertionError", error_message="assert 1 == 3",
            failing_line_content="return x - 1",
        )
        with pytest.MonkeyPatch.context() as mp_fail:
            mp_fail.setattr(pipe.bridge, "run_and_diagnose", lambda **_k: (fail_sum, fail_loc))
            rep_fail = pipe.run_pipeline(fast_cmd, "scripts/buggy_c058.py", repair_callback=lambda _loc, _c: True)
        assert {"ok": rep_fail.success, "esc": rep_fail.escalation_required, "cyc": rep_fail.cycles_used, "rb": rep_fail.rolled_back} == {"ok": False, "esc": True, "cyc": 2, "rb": True}
        assert "2-Strike" in rep_fail.message

        def _fix_cb(loc: object, _cycle: int) -> bool:
            if "buggy_c058" in str(getattr(loc, "file_path", "")):
                buggy_f.write_text("def calc(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
                return True
            return False

        rep_ok = pipe.run_pipeline(fast_cmd, "scripts/buggy_c058.py", repair_callback=_fix_cb)
        assert {"ok": rep_ok.success, "cyc": rep_ok.cycles_used, "fail": rep_ok.final_failed, "esc": rep_ok.escalation_required, "dk": rep_ok.rsi_delta} == {"ok": True, "cyc": 1, "fail": 0, "esc": False, "dk": 0}



def test_g5_healing_snapshot_rollback_paths(tmp_path: Path) -> None:
    """Copre rollback_to_snapshot, cleanup e oracle_evaluator_l3 expectations/evaluator_core/models_and_dom."""
    from _internal.oracle_evaluator_l3 import evaluator_core as ora_core, expectations as ora_exp

    mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", lane_id="g5_rb", repo_root=tmp_path)
    f1 = tmp_path / "a.txt"
    f1.write_text("v1", encoding="utf-8")
    sid = mgr.create_snapshot([f1])
    f1.write_text("v2", encoding="utf-8")
    res = mgr.rollback_to_snapshot(sid)
    mgr.cleanup(snapshot_id=sid)

    md_raw = ora_exp._extract_markdown_expectations("<section><div>hi</div></section>")
    md_st = ora_exp._extract_markdown_expectations("# Hero\n```\n# ignore\n```\n- #hero <main> \"ready\"\n")
    ev = ora_core.DOMOracleEvaluator(ignored_attrs=["data-x"])
    dom_ok = ev.parse_html('<main><h1 id="hero">Other</h1>ready</main>')
    deltas_fail: list[Any] = []
    c_fail = ora_exp.validate_structured_expectations_impl(
        {"headings": [("h1", "Hero"), ("h2", "Sub")], "required_tags": ["<section>"], "required_ids": ["#miss"], "required_classes": [".cls"], "required_texts": ["Absent"]},
        dom_ok, "root", deltas_fail,
    )
    deltas_emp: list[Any] = []
    c_emp = ora_exp.validate_structured_expectations_impl({}, dom_ok, "root", deltas_emp)
    r_ign = ev.evaluate_deltas('{"required_ids":["hero"]}', '<h1 id="hero" data-x="1">Other</h1>', expected_kind="json", actual_is_content=True)
    pairs = (
        ((bool(res), f1.read_text(encoding="utf-8"), sid not in mgr.active_snapshots), (True, "v1", True)),
        (mgr.evaluate_fitness(6, 1, 5, 2, 1).verdict, FitnessVerdict.IMPROVED),
        ((md_raw["mode"], md_st["mode"], "ready" in md_st["required_texts"]), ("html", "structured", True)),
        ((c_fail, len(deltas_fail) >= 6, c_emp, deltas_emp[0].actual, r_ign.verdict), (6, True, 0, "empty", "PASS")),
    )
    for got, exp in pairs:
        assert got == exp


def test_g5_rsi_lane_audit_helpers(tmp_path: Path) -> None:
    """[C-053] Copre lane_audit_helpers, rsi/constants, frame_extractor e async_heartbeat_signaler."""
    ws = tmp_path / "ws_lah"
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    p_leg = lane_audit_helpers.resolve_gt14_bundle_path(ws, None)
    p_lane = lane_audit_helpers.resolve_gt14_bundle_path(ws, lane_id="l1")
    probes_ok = {k: {"passed": True} for k in ("registry_verify", "preflight_check", "ast_guard", "rsi_verify", "quality_baseline", "dast_overlay")}
    raw_b = lane_audit_helpers.build_gt14_raw_bundle(ws, "l1", ws / "out.json", 0.1, probes_ok, {"skipped": True}, False, False)
    ws_rc = tmp_path / "ws_rc"
    (ws_rc / ".staging" / "docs").mkdir(parents=True)
    (ws_rc / ".staging" / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["docs/old.md"]}), encoding="utf-8")
    (ws_rc / "docs").mkdir()
    (ws_rc / "docs" / "old.md").write_text("# Old", encoding="utf-8")
    (ws_rc / ".staging" / "docs" / "new.md").write_text("# New", encoding="utf-8")
    deleted = rsi_const.load_staging_deleted_set_impl(ws_rc)
    mds = rsi_const._collect_overlay_md_files(ws_rc, "docs", recursive=True)

    from _internal.sbfl_pytest_bridge import frame_extractor as sbfl_frame

    p_f, f_f = [], []
    sbfl_frame._classify_pytest_line("tests/t.py::ok XPASS", p_f, f_f)
    sbfl_frame._classify_pytest_line("tests/t.py::ok XPASS", p_f, f_f)
    c_lkp = sbfl_frame._lookup_passed_line_count({("pkg/sub/a.py", 7): 3, ("b.py", 9): 2}, "root/pkg/sub/a.py", 7)
    c_base = sbfl_frame._lookup_passed_line_count({("b.py", 9): 2}, "other/b.py", 9)
    sig_hb = _hb_mod.AsyncHeartbeatSignaler(step_name="init", telemetry_file=tmp_path / "hb2.jsonl")
    sig_hb.stop()
    sig_hb._start_unlocked()
    sig_hb._start_unlocked()
    sig_hb.stop()
    pairs = (
        ((p_leg.name.startswith("gt14_audit_bundle_"), p_lane.name.endswith("_l1.json"), raw_b["passed"]), (True, True, True)),
        (("docs/old.md" in deleted, [p.name for p in mds], rsi_const.normalize_rel_for_root(ws_rc, f"{ws_rc.name}/docs/new.md")), (True, ["new.md"], "docs/new.md")),
        ((len(p_f), c_lkp, c_base, sbfl_frame._matches_target_hint("tests/test_a.py", None), sbfl_frame._matches_target_hint("scripts/m.py", None)), (1, 3, 2, False, True)),
        ((sig_hb.running, sig_hb.pulse_count >= 0), (False, True)),
    )
    for got, exp in pairs:
        assert got == exp


def test_c054_pass_tracer_parsers_batched_and_fallback(tmp_path: Path) -> None:
    """[C-054] Copre parser JSON, compattazione target, batched e fallback in sbfl_pytest_bridge.pass_tracer."""
    bad_j = tmp_path / "bad.json"
    bad_j.write_text("{bad", encoding="utf-8")
    bad_arr = tmp_path / "bad_arr.json"
    bad_arr.write_text("[]", encoding="utf-8")
    for p_bad in (tmp_path / "missing.json", bad_j, bad_arr):
        assert sbfl_pt._parse_pass_counts_json(p_bad) is None
    cnt_j = tmp_path / "counts.json"
    cnt_j.write_text(json.dumps({"badkey": 1, "a.py::x": 1, "b.py::0": 1, "d/m.py::12": 3}), encoding="utf-8")
    assert sbfl_pt._parse_pass_counts_json(cnt_j) == {("d/m.py", 12): 3, ("m.py", 12): 3}
    rec_j = tmp_path / "recs.json"
    assert sbfl_pt._parse_coverage_records_json(rec_j) is None
    rec_j.write_text(json.dumps([1, {"test_id": "t1", "passed": True, "executed_statements": ["a.py:1"]}]), encoding="utf-8")
    recs_p = sbfl_pt._parse_coverage_records_json(rec_j)
    assert len(recs_p or []) == 1
    big = [f"tests/t{i % 3}.py::test_{i}_long_name_padding_abcdef" for i in range(250)]
    u_files, nodeids = sbfl_pt._select_pytest_cli_targets(big)
    assert (len(u_files), nodeids is not None) == (3, True)
    assert sbfl_pt._format_hint_filename("mod") == "mod.py"
    assert sbfl_pt._limit_selected_tests(["a", "b", "c"], max_tests=2) == ["a", "b"]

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
    assert (batched or {}).get(("x.py", 4)) == 2
    cnts, recs = sbfl_pt.collect_coverage_records_batched(["t.py::ok"], tmp_path, _fake_run, target_file_hint="scripts/x.py")
    assert (cnts is not None, len(recs) == 1) == (True, True)
    fb = sbfl_pt._collect_passed_lines_trace_fallback(["t.py::ok"], tmp_path, tmp_path, _fake_run, "x", 10.0)
    assert fb[("x.py", 4)] == 2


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
    monkeypatch.setattr(sbfl_bridge, "_resolve_safe_subprocess_run", lambda: (lambda **_k: (1, "tests/t.py::ok PASSED\ntests/t.py::bad FAILED\nscripts/m.py:2: AssertionError", "")))
    monkeypatch.setattr(sbfl_bridge, "_collect_passed_lines_trace_fallback", lambda *_a, **_k: {("m.py", 2): 1})
    assert br.collect_passed_line_counts(["tests/t.py::ok"], target_file_hint="scripts/m.py")[("m.py", 2)] == 1
    summ, loc = br.run_and_diagnose(["pytest", "tests/t.py"], target_file_hint="scripts/m.py")
    assert summ.failed_count == 1 and loc is not None and loc.line_number == 2
    assert br.extract_failure_location(br.parse_pytest_output("1 passed", "", 0)) is None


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


def test_c058_auto_heal_schemas_escalation_and_rsi_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-058] Copre schemas Pydantic, escalation 2-strike stubbed e rsi_bridge_helpers in auto_heal_pipeline."""
    rep_s = heal_schemas.DiagnoseSliceReport(success=False, target_file="a.py", exit_code=1, tests_passed=0, tests_failed=1, failure_category="ASSERTION_ERROR", message="fail")
    assert (rep_s.failure_category, rep_s.exit_code) == ("ASSERTION_ERROR", 1)
    with pytest.raises(Exception):
        heal_schemas.CodeSlice(start_line=1, end_line=1, target_line=1, content="x", extra_field=1)  # type: ignore[call-arg]

    ws = tmp_path / "ws_heal"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    prod_f = ws / "scripts" / "m.py"
    stg_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "m.py"
    prod_f.write_text("X = 1\n", encoding="utf-8")
    stg_f.write_text("X = 2\n", encoding="utf-8")
    pipe = heal_runner.AutoHealPipeline(cwd=ws, max_cycles=3)
    fail_sum = sbfl_models.PytestRunSummary(total_tests=1, passed_count=0, failed_count=1, error_count=0, exit_code=1, duration_sec=0.01)
    loc = heal_ms.OchiaiBridgeLocation(file_path="scripts/m.py", line_number=2, suspiciousness=1.0, error_type="AssertionError", error_message="bad")
    monkeypatch.setattr(pipe.bridge, "run_and_diagnose", lambda **_k: (fail_sum, loc))
    rep_esc = pipe.run_pipeline(["pytest", "tests/t.py"], "scripts/m.py", repair_callback=lambda _l, _c: True)
    assert {"ok": rep_esc.success, "esc": rep_esc.escalation_required, "cyc": rep_esc.cycles_used} == {"ok": False, "esc": True, "cyc": 2}

    assert "X = 1" in heal_rsi._resolve_prod_baseline_code(stg_f)
    assert "lanes" not in str(heal_rsi._resolve_telemetry_target(ws))
    assert "nk_auto_heal_telemetry" in str(heal_rsi._resolve_telemetry_target(ws, lane_id="l1"))
    viols = [
        types.SimpleNamespace(rule_id="QD-CC-REGRESSION", symbol_name="ok_fn", severity="MEDIUM"),
        types.SimpleNamespace(rule_id="QD-SCOPE-CREEP", symbol_name="s", severity="HIGH"),
        types.SimpleNamespace(rule_id="OTHER-HI", symbol_name="s", severity="HIGH"),
        types.SimpleNamespace(rule_id="OTHER-LO", symbol_name="s", severity="LOW"),
    ]
    assert heal_rsi._classify_qd_violations(viols, post_metrics={"ok_fn": {"cc": 5, "nesting": 1}}) == (1, 0, 1, 1)
    assert heal_rsi._collect_quality_findings(ws / "a.txt", "a", "b") == (0, 0, 0, 0)
    assert "AUTO-HEALED" in heal_rsi._format_patch_note(loc, 1)
    assert "2-Strike" in heal_rsi._build_exhausted_message(True, True, heal_rsi._hypothesis_key(loc, prod_f))
    heal_rsi._invoke_repair_cb(lambda _l, _c: (_ for _ in ()).throw(RuntimeError("boom")), loc, 1)


class _PendingResultFut:
    """Future pendente che restituisce un esito valido se atteso oltre il budget."""

    def done(self) -> bool:
        return False

    def result(self, timeout: float = 0.0) -> tuple[str, tuple[str, ...], int]:
        _ = timeout
        return ("MUT-01", ("tests/t.py::ok",), 1)

    def cancel(self) -> bool:
        return True


class _SleepSubmitExecutor:
    """Executor minimale in-process che consuma il budget prima di restituire il Future."""

    def __init__(self, future_obj: object, delay_sec: float) -> None:
        self._future_obj = future_obj
        self._delay_sec = delay_sec

    def submit(self, *_args: object) -> object:
        time.sleep(self._delay_sec)
        return self._future_obj


class _StubAuditPool:
    """Pool leggero in-process per verificare il timer post-baseline di _execute_pool_audit."""

    def __init__(self, executor: concurrent.futures.ThreadPoolExecutor) -> None:
        self._executor = executor
        self._closed = False
        self._pending_futures: list[concurrent.futures.Future[object]] = []

    def run_baseline(self, test_targets: object, run_pytest_fn: object, timeout_sec: float) -> tuple[int, float]:
        return run_pytest_fn(Path("."), test_targets, Path("."), timeout_sec)  # type: ignore[operator]

    def run_mutant(
        self, _rel_target: str, mut: mutant_gen.MutantSpec, test_targets: object, run_pytest_fn: object, timeout_sec: float
    ) -> audit_mode.MutantOutcome:
        rc, dur = run_pytest_fn(Path("."), test_targets, Path("."), timeout_sec)  # type: ignore[operator]
        return audit_mode.MutantOutcome(
            mutant_id=mut.mutant_id, operator=mut.operator, function_name=mut.function_name,
            line_number=mut.line_number, killed=(rc == 1), exit_code=rc, timed_out=False, crashed=False, duration_sec=dur,
        )

    def evaluate_mutants(
        self, rel_target: str, mutants: list[mutant_gen.MutantSpec], test_targets: object,
        run_pytest_fn: object, per_mutant_timeout: float, total_budget_sec: float, t0: float,
    ) -> tuple[list[audit_mode.MutantOutcome], bool, str | None]:
        return audit_mode.SharedBaseNVMeWorkerPool.evaluate_mutants(  # type: ignore[arg-type,return-value]
            self, rel_target, mutants, test_targets, run_pytest_fn, per_mutant_timeout, total_budget_sec, t0,
        )


def test_c055_value_matrix_pool_budget_done_and_pending(tmp_path: Path) -> None:
    """C-055: Verifica raccolta Future done/pending in _run_mutants_in_pool e timer post-baseline _execute_pool_audit."""
    mut = mutant_gen.MutantSpec(
        mutant_id="MUT-01", operator="BinOpFlip", rel_path="scripts/m.py",
        function_name="f", line_number=1, original_snippet="a-b", mutated_snippet="a+b", mutated_source="x = 1\n",
    )
    done_fut: concurrent.futures.Future[tuple[str, tuple[str, ...], int]] = concurrent.futures.Future()
    done_fut.set_result(("scripts/m.py::MUT-01", ("tests/t.py::ok",), 1))
    pool_done = types.SimpleNamespace(_executor=_SleepSubmitExecutor(done_fut, 0.04))
    km_done, ex_done = vm._run_mutants_in_pool(pool_done, [("scripts/m.py", mut)], ["t"], 5.0, 0.01, time.perf_counter())  # type: ignore[arg-type]
    pool_pend = types.SimpleNamespace(_executor=_SleepSubmitExecutor(_PendingResultFut(), 0.04))
    km_pend, ex_pend = vm._run_mutants_in_pool(pool_pend, [("scripts/m.py", mut)], ["t"], 5.0, 0.01, time.perf_counter())  # type: ignore[arg-type]
    calls = [0]

    def _stub_pytest(_ws: Path, _tgts: object, _bt: Path, _to: float) -> tuple[int, float]:
        calls[0] += 1
        return (0, 0.01) if calls[0] == 1 else (1, 0.01)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        rep = audit_mode._execute_pool_audit(  # type: ignore[arg-type]
            _StubAuditPool(ex), tmp_path, "scripts/m.py", ["f"], [mut], ["tests/t.py"],
            _stub_pytest, 0.80, 5.0, 5.0, time.perf_counter() - 999.0,
        )
    assert ((km_done, ex_done), (km_pend, ex_pend), rep.passed, rep.budget_exhausted, rep.mutants_total > 0, rep.elapsed_sec >= 999.0) == (({"scripts/m.py::MUT-01": ["tests/t.py::ok"]}, False), ({}, True), True, False, True, True)


def test_c052_telemetry_chain_hard_gate_and_cycle_rollback(tmp_path: Path) -> None:
    """C-052: Verifica catena SHA-256 telemetrica, guardia G2 e rollback su ciclo."""
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n", encoding="utf-8")
    tel_path = tmp_path / "nk_tracking" / "rsi_telemetry.jsonl"
    eng = RSIConvergenceEngine(workspace_root=tmp_path, telemetry_path=tel_path)
    eng.snapshot_mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", repo_root=tmp_path)

    prev_v = RSIDefectVector(tests_passed=40, tests_failed=0, tests_total=40, high_findings=1)
    assert check_hard_gate_regression_impl(prev_v, RSIDefectVector(tests_passed=38, tests_failed=0, tests_total=38))[0] is True
    assert check_hard_gate_regression_impl(prev_v, RSIDefectVector(tests_passed=38, tests_failed=0, tests_total=38), allow_compaction=True)[0] is False
    assert check_hard_gate_regression_impl(prev_v, prev_v, strict_monotonic=True)[0] is True

    evals = [
        RSIDefectVector(tests_passed=2, tests_total=2, high_findings=1),
        RSIDefectVector(tests_passed=1, tests_failed=1, tests_total=2, high_findings=1),
        RSIDefectVector(tests_passed=2, tests_total=2, high_findings=0),
    ]

    def _refine(k: int, _d: RSIDefectVector) -> bool:
        target.write_text(f"x = {k + 1}\n", encoding="utf-8")
        return True

    rep = eng.run_convergence_loop(lambda k: evals[k], refine_fn=_refine, target_files=[target], mode="mode_a", session_id="G5-S1")
    assert (rep.converged, rep.rollbacks_count, rep.final_status) == (True, 1, "CONVERGED_OPTIMAL")

    rep_cyc = eng.run_convergence_loop(lambda _k: evals[0], refine_fn=lambda _k, _d: False, target_files=[target], mode="mode_c", session_id="G5-CYC")
    assert (rep_cyc.cycle_detected, rep_cyc.final_status) == (True, "HALTED_CYCLE_DETECTED")

    ok, cnt, _msg = eng.verify_telemetry_chain()
    assert ok is True and cnt == len(rep.history) + len(rep_cyc.history)
    lines = tel_path.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace('"G5-S1"', '"TAMPERED"')
    tel_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert eng.verify_telemetry_chain()[0] is False


def test_g5_heartbeat_signaler_lifecycle_and_dump(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-051] Copre AsyncHeartbeatSignaler (start/stop, watchdog dump, reset_step) e CLI main()."""
    tel_f = tmp_path / "hb.jsonl"
    orig_hb = _hb_mod.AsyncHeartbeatSignaler
    sig = orig_hb(step_name="init", cadence_sec=0.01, watchdog_sec=0.5, telemetry_file=tel_f)
    sig.diag_dir = tmp_path / "diag"
    sig.diag_dir.mkdir(parents=True)
    sig._tick_heartbeat()
    sig.last_beat_time = time.time() - 5.0
    sig._tick_heartbeat()
    sig.reset_step("phase2")
    sig.start()
    sig.start()
    sig.stop()
    raw_txt = tel_f.read_text(encoding="utf-8")
    assert (len(raw_txt.splitlines()) >= 3, "WATCHDOG_ALERT_DUMP" in raw_txt) == (True, True)
    assert any(p.name.startswith("diag_dump_") for p in sig.diag_dir.iterdir())

    monkeypatch.setattr(_hb_mod.time, "sleep", lambda _s: None)
    rc_once, out_once, _ = call_script_main_captured(_hb_mod, ["--once", "--task-id", "g5_t", "--json"])
    rc_max, out_max, _ = call_script_main_captured(_hb_mod, ["--max-beats", "2", "--interval", "0.01", "--json"])
    assert (rc_once, rc_max, json.loads(out_once)["step"], out_max.count('"ALIVE"')) == (0, 0, "g5_t", 2)
    monkeypatch.setattr(_hb_mod, "AsyncHeartbeatSignaler", lambda **_k: orig_hb(step_name="t", cadence_sec=0.01, watchdog_sec=1.0, telemetry_file=tel_f))
    rc_txt, out_txt, _ = call_script_main_captured(_hb_mod, ["--once", "--task-id", "plain"])
    assert (rc_txt, "Pulse #" in out_txt) == (0, True)


def test_g5_builder_mutation_runner_sequential_parallel_and_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-055] Copre builder_mutation_gate/runner.py (sequential, parallel, timeout, abort, vacuous, full)."""
    mut = mutant_gen.MutantSpec(mutant_id="M1", operator="BinOpFlip", rel_path="scripts/m.py", function_name="f", line_number=1, original_snippet="a+b", mutated_snippet="a-b", mutated_source="def f(a,b):\n    return a-b\n")
    assert mut_runner._to_mutant_outcome(mut, -1, 0.1).timed_out is True
    assert mut_runner._to_mutant_outcome(mut, 2, 0.1).crashed is True

    ws = tmp_path / "ws_mut_run"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "scripts" / "m.py").write_text("def f(a, b):\n    return a + b\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "m.py").write_text("def f(a, b):\n    return a - b\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_m.py").write_text("def test_m():\n    assert 1 == 1\n", encoding="utf-8")

    monkeypatch.setattr(mut_runner, "_run_pytest_fail_fast", lambda *_a, **_k: (1, 0.01))
    rep_abort = mut_runner.run_mutation_gate(ws, "scripts/m.py", ["tests/test_m.py"])
    assert rep_abort.passed is False and rep_abort.status == "FAIL"

    calls = [0]
    def _ok_then_kill(*_a: object, **_k: object) -> tuple[int, float]:
        calls[0] += 1
        return (0, 0.01) if calls[0] == 1 else (1, 0.01)

    monkeypatch.setattr(mut_runner, "_run_pytest_fail_fast", _ok_then_kill)
    monkeypatch.setattr(mut_runner, "_run_cloned_mutant_nvme", lambda *_a, **_k: mut_runner._to_mutant_outcome(mut, 1, 0.01))
    rep_ok = mut_runner.run_mutation_gate(ws, "scripts/m.py", ["tests/test_m.py"], max_mutants=2)
    assert rep_ok.passed is True and rep_ok.mutants_killed >= 1
    assert mut_runner._evaluate_mutants_in_sandbox(None, "scripts/m.py", "", [mut], ["t"], tmp_path, time.perf_counter() - 5.0, 1.0, 1.0) == ([], True)  # type: ignore[arg-type]
    rep_aud = mut_runner.run_mutation_gate(ws, "scripts/missing_aud.py", ["tests/test_m.py"], audit_full_module=True)
    assert rep_aud.passed is False


def test_g5_sbfl_pass_tracer_plugin_invocation_and_limits(tmp_path: Path) -> None:
    """[C-054] Copre pass_tracer (_parse_pass_counts_json, _parse_coverage_records_json, _run_plugin_pass_fail_cov)."""
    cnt_j = tmp_path / "cnt.json"
    cnt_j.write_text(json.dumps({"bad": 1, "a.py::bad": 1, "a.py::0": 1, "a.py::2": 0, "pkg\\mod.py::5": 2, "mod.py::5": 4}), encoding="utf-8")
    parsed_c = sbfl_pt._parse_pass_counts_json(cnt_j)
    assert parsed_c == {("pkg/mod.py", 5): 2, ("mod.py", 5): 4}
    rec_j = tmp_path / "rec.json"
    rec_j.write_text(json.dumps([{"test_id": 123, "passed": True, "executed_statements": []}, {"test_id": "t::1", "passed": True, "executed_statements": ["mod.py:5", 99]}]), encoding="utf-8")
    parsed_r = sbfl_pt._parse_coverage_records_json(rec_j)
    assert parsed_r is not None and len(parsed_r) == 1 and parsed_r[0].executed_statements == ["mod.py:5"]
    assert sbfl_pt._format_hint_filename(None) is None
    assert sbfl_pt._limit_selected_tests(["a", "b"], max_tests=0) == ["a", "b"]

    seen_cmd: list[list[str]] = []
    def _fake_run(**kw: Any) -> tuple[int, str, str]:
        seen_cmd.append(list(kw["cmd"]))
        p_dir = Path(kw["env"]["PYTHONPATH"].split(os.pathsep)[0])
        (p_dir / "pass_line_counts.json").write_text('{"pkg/m.py::3": 1}', encoding="utf-8")
        return 0, "", ""

    res_cov = sbfl_pt._run_plugin_pass_cov(["tests/t.py::test_a"], tmp_path, _fake_run, "m.py", 1.0, prefer_settrace=True)
    assert res_cov == {("pkg/m.py", 3): 1, ("m.py", 3): 1} and "nk_pass_cov_plugin" in seen_cmd[0]


def test_g5_sbfl_bridge_core_run_mirror_and_coverage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-054] Copre SBFLPytestBridge (summary-only parse, _collect_run_coverage, extract_failure_location con records)."""
    ws = tmp_path / "ws_br"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "m.py").write_text("def f(x):\n    return 1 / x\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    stg_p, apply_ov = sbfl_bridge._resolve_nvme_staging_arg(ws, None, "l1")
    stg_d, ov_d = sbfl_bridge._resolve_nvme_staging_arg(ws, ws / ".staging", None)
    br = sbfl_bridge.SBFLPytestBridge(cwd=ws)
    sum_only = br.parse_pytest_output("2 passed, 1 failed, 1 skipped, 1 xfailed, 1 error in 0.2s", "", 1)
    recs = [sbfl_sh.CoverageRecord(test_id="t::bad", passed=False, executed_statements=["scripts/m.py:2"])]
    loc = br.extract_failure_location(sum_only, target_file_hint="scripts/m.py", coverage_records=recs)
    br._capture_hybrid_slices_if_needed(loc, None)
    monkeypatch.setattr(sbfl_bridge, "safe_subprocess_run", lambda **_k: (0, "1 passed", ""))
    sum_names = br.parse_pytest_output("tests/t.py::ok PASSED\ntests/t.py::bad FAILED", "", 1)
    pairs = (
        ((stg_p is not None, apply_ov), (True, True)),
        ((stg_d is not None, ov_d), (True, True)),
        (sbfl_bridge._init_sbfl_scope(ws / ".staging", "l1")[0], "l1"),
        ((sum_only.passed_count, sum_only.failed_count, sum_only.skipped_count, sum_only.xfailed_count, sum_only.error_count), (2, 1, 1, 1, 1)),
        ((br.parse_pytest_output("boom", "", 2).error_count, br.parse_pytest_output("ok", "", 0).error_count), (1, 0)),
        (br.extract_failure_location(br.parse_pytest_output("", "", 0)), None),
        (br.collect_passed_line_counts([]), {}),
        ((loc is not None, getattr(loc, "line_number", 0), getattr(loc, "n_ef", 0)), (True, 2, 1)),
        (len(br.last_hybrid_slices) >= 1, True),
        (isinstance(br._collect_run_coverage(ws, sbfl_bridge.safe_subprocess_run, sum_names, "m.py", 5.0), tuple), True),
        (isinstance(br._collect_run_coverage(ws, lambda **_k: (0, "", ""), sum_names, "m.py", 5.0), tuple), True),
    )
    for got, exp in pairs:
        assert got == exp


def test_g5_rsi_engine_cli_all_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-053] Copre run_rsi_cli (--vibe-check txt, --emit-gt14-bundle txt, --test-report err/valid, --strict-profile)."""
    (tmp_path / "doc.md").write_text("# Titolo\n\nFrase breve.\n", encoding="utf-8")
    assert rsi_engine.run_rsi_cli(["--vibe-check", str(tmp_path / "doc.md"), "--root", str(tmp_path)]) == 0
    assert "[RSI-VIBE-CHECK]" in capsys.readouterr().out
    monkeypatch.setattr(rsi_engine.RSIConvergenceEngine, "emit_gt14_bundle", lambda self, **_k: {"passed": False, "status": "FAIL", "probes_executed": 1, "bundle_path": "b.json", "elapsed_ms": 1.0})
    assert rsi_engine.run_rsi_cli(["--emit-gt14-bundle", "--root", str(tmp_path)]) == 1
    assert "[GT14-BUNDLE]" in capsys.readouterr().out

    bad_j = tmp_path / "bad.json"
    bad_j.write_text("{", encoding="utf-8")
    assert rsi_engine.run_rsi_cli(["--verify", "--root", str(tmp_path), "--test-report", str(bad_j)]) == 1
    assert "[RSI-CLI]" in capsys.readouterr().out
    arr_j = tmp_path / "arr.json"
    arr_j.write_text("[]", encoding="utf-8")
    assert rsi_engine.run_rsi_cli(["--verify", "--root", str(tmp_path), "--test-report", str(arr_j), "--json"]) == 1
    assert rsi_engine.run_rsi_cli(["--verify", "--root", str(tmp_path), "--strict-profile", "--profile", "no_such_p", "--json"]) == 1
    assert rsi_engine.run_rsi_cli(["--verify", "--root", str(tmp_path)]) == 2
    assert "[RSI-VERIFY]" in capsys.readouterr().out


def test_g5_rsi_ecosystem_verify_branches_and_orphans(tmp_path: Path) -> None:
    """[C-053] Copre _audit_agents_md_budget, _scan_dirty_orphans, _apply_external_sast_report e verify_ecosystem_impl."""
    ws = tmp_path / "ws_eco_b"
    (ws / ".agents").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / ".agents" / "rules").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("[RULE-STE100]\n" + ("x" * 24500), encoding="utf-8")
    (ws / ".agents" / "rules" / "anti_crash_rules.md").write_text("# Anti crash\n", encoding="utf-8")
    (ws / "scripts" / "orphan.tmp").write_text("tmp", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    assert "scripts/orphan.tmp" in ecosystem_verify._scan_dirty_orphans(ws)
    viols: list[str] = []
    checks: dict[str, Any] = {}
    ecosystem_verify._audit_agents_md_budget(eng, ws, [], [], checks, viols)
    assert checks["agents_md"]["passed"] is False and len(viols) == 1
    sast_m = {"sast_critical": 0}
    unm: list[str] = []
    ecosystem_verify._apply_external_sast_report({"status": "PASS", "sast_critical": 2}, checks, unm, viols, sast_m)
    st_unm = ecosystem_verify._resolve_ecosystem_status_and_pass([], [], 0, 100.0, {"workspace_clean_hygiene": {"passed": True}}, {"g_hard": 1, "q_v2": 100.0, "certification_tier": "UNMEASURED"})
    st_opt = ecosystem_verify._resolve_ecosystem_status_and_pass([], [], 0, 100.0, {"workspace_clean_hygiene": {"passed": True}}, {"g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS"})
    assert (sast_m["sast_critical"], "sast_report" in unm, st_unm, st_opt, ecosystem_verify._build_sast_report_kwargs(ws, True).get("require_hmac")) == (2, True, ("UNMEASURED", False), ("CONVERGED_OPTIMAL", True), True)
    res = ecosystem_verify.verify_ecosystem_impl(eng, root_dir=False, profile="ste100_rsi", strict_verify=True, lane_id="l_g5")
    assert res["lane_id"] == "l_g5" and res["passed"] is False


def test_g5_rsi_vibe_report_helpers_parallel_and_strict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-053] Copre _build_nvme_mirror_kwargs, _run_rsi_parallel_nvme, strict fallback e eccezioni benchmark."""
    ws = tmp_path / "ws_vrh_2"
    (ws / "tests").mkdir(parents=True)
    t_f = ws / "tests" / "test_a.py"
    t_f.write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    assert vibe_report_helpers._collect_pytest_targets(t_f, ws) == [str(t_f.resolve())]
    assert vibe_report_helpers._build_nvme_mirror_kwargs(ws / ".staging", "l1", ws / ".staging")["staging_dir"] == ws / ".staging"
    assert vibe_report_helpers._build_nvme_mirror_kwargs(ws / ".staging", "l1", None)["lane_id"] == "l1"

    monkeypatch.setattr(vibe_report_helpers, "should_use_parallel_shards", lambda *_a: ["tests/test_a.py"])
    monkeypatch.setattr(vibe_report_helpers, "run_parallel_pytest_shards", lambda **_k: {"rc": 0, "log_text": "1 passed in 0.1s", "duration_s": 0.1})
    par_res = vibe_report_helpers._run_rsi_parallel_nvme(ws, [str(t_f)], {}, ws / "tests")
    assert par_res is not None and par_res["passed"] is True

    eng = RSIConvergenceEngine(workspace_root=ws)
    monkeypatch.setattr(vibe_report_helpers, "_pick_subprocess_mod", lambda: types.SimpleNamespace(run=lambda *_a, **_k: (_ for _ in ()).throw(OSError("no sp")), DEVNULL=-3))
    err_res = vibe_report_helpers.run_benchmark_suite_impl(eng, "tests", root_dir=ws)
    assert err_res["executed"] is False and err_res["tests_failed"] == 1
    stub_eng = types.SimpleNamespace(run_benchmark_suite=lambda target, **_k: {"executed_pytest": False, "passed": False, "details": f"miss {target}"})
    v_fb: list[str] = []
    fb_res = vibe_report_helpers._run_suite_with_strict_fallback(stub_eng, ws, "missing_suite", True, True, v_fb)
    assert fb_res["strict_fallback_pytest"] is True and len(v_fb) == 1


def test_g5_rsi_gt14_probes_mutation_and_qbm_live(tmp_path: Path) -> None:
    """[C-053] Copre _build_bundle_mutation_specs, _run_bundle_mutation_audit e _run_quality_baseline_probe."""
    ws = tmp_path / "ws_gt_m"
    stg = ws / ".staging"
    (stg / "scripts" / "schemas").mkdir(parents=True)
    (stg / "tests").mkdir(parents=True)
    p_sc = stg / "scripts" / "rsi_convergence_engine.py"
    p_sc.write_text("X = 1\n", encoding="utf-8")
    (stg / "scripts" / "schemas" / "s.py").write_text("Y = 1\n", encoding="utf-8")
    (stg / "tests" / "test_g5_fast.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    fake_tgs = types.SimpleNamespace(load_manifest=lambda _r: {}, map_script_to_grid=lambda _r, _m: "G5")
    specs = gt14_probes._build_bundle_mutation_specs(ws, stg, [p_sc, stg / "scripts" / "schemas" / "s.py"], fake_tgs)
    assert specs == [("scripts/rsi_convergence_engine.py", ["tests/test_g5_fast.py"])]
    fake_bmg = types.SimpleNamespace(run_multi_module_audit=lambda *_a, **_k: {"status": "PASS", "passed": True, "modules": [{"mutants_total": 4, "mutants_killed": 4}]})
    mut_res = gt14_probes._run_bundle_mutation_audit(ws, stg, [p_sc], lambda _r, m, **_k: fake_tgs if m == "test_grid_selector" else fake_bmg, None)
    assert mut_res is not None and mut_res["kill_rate"] == 1.0

    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text("{}", encoding="utf-8")
    fake_qbm = types.SimpleNamespace(check_baseline_compliance=lambda *_a, **_k: {"verdict": "PASS", "status": "SUCCESS", "metrics_checked": 1})
    qb_unm = gt14_probes._run_quality_baseline_probe(ws, stg, {}, None, lambda *_a, **_k: fake_qbm)
    qb_pass = gt14_probes._run_quality_baseline_probe(ws, stg, {"rsi_verify": {"checks": {"benchmark_suite": {"executed": True, "tests_passed": 2, "tests_failed": 0, "tests_total": 2}}}}, None, lambda *_a, **_k: fake_qbm)
    assert (qb_unm["passed"], qb_unm["status"], qb_pass["passed"]) == (False, "UNMEASURED", True)


def test_g5_sast_scanner_tas_and_cove_invalid_flags(tmp_path: Path) -> None:
    """[C-053] Copre verify_cli_flags_cove_impl su flag invalidi/mancanti e audit_tas_reports_impl con deleted."""
    ws = tmp_path / "ws_cove"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".agents" / "skills" / "sk1").mkdir(parents=True)
    (ws / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (ws / ".staging" / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (ws / "scripts" / "my_cli.py").write_text("import argparse\np = argparse.ArgumentParser()\np.add_argument('--ok')\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "sk1" / "SKILL.md").write_text(
        "`scripts/my_cli.py --ok`\n`scripts/my_cli.py --bad-flag`\n`scripts/my_cli.py --*`\n`scripts/missing_cli.py --help`\n",
        encoding="utf-8",
    )
    (ws / "nk_tracking" / "reports_and_briefs" / "tas_certification_report_old.md").write_text("`scripts/non_existent_tas_x.py`", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["nk_tracking/reports_and_briefs/tas_certification_report_old.md"]), encoding="utf-8")
    (ws / ".staging" / "nk_tracking" / "reports_and_briefs" / "TAS_Report_1.md").write_text("# TAS Report\nTutti i controlli superati.\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    cove_res = sast_scanner.verify_cli_flags_cove_impl(eng, ws)
    assert cove_res["passed"] is False and len(cove_res["invalid_flags"]) == 3
    tas_cnt, tas_res = sast_scanner.audit_tas_reports_impl(eng, ws, [], [])
    assert tas_cnt == 0 and tas_res["reports_checked"] == 1


def test_g5_builder_mutation_gate_facade_and_cli_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-055] Copre scripts/builder_mutation_gate.py: __getattr__, __dir__, _expand_test_targets, _write_out_map e main()."""
    bmg = load_nk_script_module("builder_mutation_gate")
    assert ("run_mutation_gate" in dir(bmg), callable(bmg.MutantSpec), callable(bmg.run_mutation_gate)) == (True, True, True)
    with pytest.raises(AttributeError):
        getattr(bmg, "NoSuchAttr_G5")
    assert bmg._expand_test_targets(["a.py, b.py", "c.py"]) == ["a.py", "b.py", "c.py"]
    rep_ok = mut_rb.MutationGateReport(
        status="PASS", passed=True, target_file="scripts/m.py", touched_functions=["f"],
        mutants_total=1, mutants_killed=1, mutants_survived=0, mutants_timed_out=0,
        kill_rate=1.0, min_kill_rate=0.8, baseline_passed=True, budget_exhausted=False,
        elapsed_sec=0.1, outcomes=[], message="ok",
    )
    rep_fail = rep_ok.model_copy(update={"status": "FAIL", "passed": False, "kill_rate": 0.0, "message": "low kill"})
    out_map = tmp_path / "map.json"
    bmg._write_out_map("", rep_ok)
    bmg._write_out_map(str(out_map), rep_ok)
    assert (out_map.is_file(), json.loads(out_map.read_text(encoding="utf-8"))["status"]) == (True, "PASS")
    monkeypatch.setattr(mut_runner, "run_mutation_gate", lambda **_k: rep_fail if _k.get("audit_full_module") else rep_ok)
    rc_j = bmg.main(["--target-file", "scripts/m.py", "--test-targets", "t1.py,t2.py", "--json", "--out-map", str(out_map)])
    rc_t = bmg.main(["--target-file", "scripts/m.py", "--test-targets", "t1.py", "--audit-full-module", "--stage-dir", str(tmp_path)])
    out_txt = capsys.readouterr().out
    assert (rc_j, rc_t, '"PASS"' in out_txt, "[FAIL] low kill" in out_txt) == (0, 1, True, True)
    monkeypatch.setattr(bmg, "atomic_write_json", lambda *_a, **_k: (False, "disk err"))
    with pytest.raises(OSError, match="disk err"):
        bmg._write_out_map(str(out_map), rep_ok)


def test_g5_builder_audit_mode_pool_and_multi_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-055] Copre SharedBaseNVMeWorkerPool, _restore_slot_target, _discard_and_replace_dirty_slot, _collect_audit_futures e multi_module."""
    ws = tmp_path / "ws_aud_pool"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    tgt = ws / "scripts" / "calc.py"
    src = "def calc(x: int) -> int:\n    return x + 1\n"
    tgt.write_text(src, encoding="utf-8")
    (ws / "tests" / "test_c.py").write_text("def test_c():\n    assert 1 == 1\n", encoding="utf-8")
    orig_b = src.encode("utf-8")
    orig_sha = __import__("hashlib").sha256(orig_b).hexdigest()
    audit_mode._restore_slot_target(tgt, orig_b, orig_sha, "scripts/calc.py")
    with pytest.raises(RuntimeError, match="Slot restore failed"):
        audit_mode._restore_slot_target(tgt, orig_b, "0" * 64, "scripts/calc.py")
    with audit_mode.SharedBaseNVMeWorkerPool(ws, workers=1) as pool:
        n_slots = len(pool.slots)
        slot0 = pool._slot_queue.get(timeout=1.0)
        pool._discard_and_replace_dirty_slot(slot0)
        q_sz = pool._slot_queue.qsize()
        fut_err: concurrent.futures.Future[audit_mode.MutantOutcome] = concurrent.futures.Future()
        fut_err.set_exception(ValueError("slot crash"))
        outs, exh, err_m = audit_mode._collect_audit_futures([fut_err], 5.0, time.perf_counter())
    monkeypatch.setattr(audit_mode, "run_full_module_audit", lambda w, rel, *_a, **_k: mut_rb.MutationGateReport(
        status="PASS", passed=True, target_file=rel, touched_functions=["calc"], mutants_total=2, mutants_killed=2,
        mutants_survived=0, mutants_timed_out=0, kill_rate=1.0, min_kill_rate=0.8, baseline_passed=True,
        budget_exhausted=False, elapsed_sec=0.05, outcomes=[], message="ok",
    ))
    multi = audit_mode.run_multi_module_audit(ws, [("scripts/calc.py", ["tests/test_c.py"])])
    import xml.etree.ElementTree as _ET
    from _internal.builder_mutation_gate import mutant_gen as bmg_mg, value_matrix as bmg_vm

    doc_diff = bmg_mg.has_executable_python_diff("def f():\n    '''a'''\n    return 1\n", "def f():\n    '''b'''\n    return 1\n")
    only_doc = bmg_mg.has_executable_python_diff(None, "'''doc only'''\n")
    touched = bmg_mg.find_touched_functions("def f():\n    return 1\n", "def f():\n    return 2\ndef g():\n    return 3\n")
    nid_f = bmg_vm._format_nodeid_from_tc(_ET.Element("testcase", {"file": "tests/t.py", "classname": "tests.t.TestA", "name": "test_x"}))
    nid_e = bmg_vm._format_nodeid_from_tc(_ET.Element("testcase", {"classname": "", "name": "t1"}))
    nid_c = bmg_vm._format_nodeid_from_tc(_ET.Element("testcase", {"classname": "tests.t.TestA", "name": "test_x"}))
    bad_x = tmp_path / "bad.xml"
    bad_x.write_text("<bad", encoding="utf-8")
    pairs = (
        ((tgt.read_bytes(), n_slots, q_sz, outs, exh, err_m), (orig_b, 1, 1, [], False, "slot crash")),
        ((multi["passed"], multi["modules"][0]["kill_rate"], len(multi["modules"])), (True, 1.0, 1)),
        ((doc_diff, only_doc, touched, bmg_mg.generate_audit_mutants("m.py", "def bad(:\n"), bmg_mg.generate_differential_mutants("m.py", src, src, max_mutants=0)), (False, False, {"f", "g"}, [], [])),
        ((nid_f, nid_e, nid_c, bmg_vm._parse_junit_root(bad_x)), ("tests/t.py::TestA::test_x", "t1", "tests/t.py::TestA::test_x", None)),
    )
    for got, exp in pairs:
        assert got == exp


def test_g5_builder_mutation_runner_and_target_prep_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-055] Copre runner.py (_to_mutant_outcome, _evaluate_mutants_sequential/parallel, run_mutation_gate) e target_prep."""
    ws = tmp_path / "ws_mrun"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "m.py").write_text("def add(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "m.py").write_text("def add(x: int) -> int:\n    if x > 0:\n        return x + 2\n    return x\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "doc_only.py").write_text('"""doc"""\n', encoding="utf-8")
    (ws / "tests" / "test_m.py").write_text("def test_m():\n    assert 1 == 1\n", encoding="utf-8")
    calls = [0]

    def _stub_pytest(_sb: Path, _tgts: Any, _bt: Path, _to: float) -> tuple[int, float]:
        calls[0] += 1
        return (0, 0.01) if calls[0] == 1 else (1, 0.01)

    monkeypatch.setattr(mut_runner, "_run_pytest_fail_fast", _stub_pytest)
    rep_miss = mut_runner.run_mutation_gate(ws, "scripts/absent.py", ["tests/test_m.py"])
    rep_doc = mut_runner.run_mutation_gate(ws, "scripts/doc_only.py", ["tests/test_m.py"])
    rep_req = mut_runner.run_mutation_gate(ws, "scripts/m.py", ["tests/test_m.py"], require_staged=True)
    assert (rep_miss.passed, rep_miss.status, rep_doc.status, rep_doc.passed, rep_doc.mutants_total, rep_req.status) == (False, "FAIL", "PASS", True, 0, "FAIL")
    calls[0] = 0
    rep_ok = mut_runner.run_mutation_gate(ws, ".staging/scripts/m.py", ["tests/test_m.py"], max_mutants=1)
    assert (rep_ok.passed, rep_ok.mutants_killed >= 1, bool(rep_ok.report_signature)) == (True, True, True)
    calls[0] = 0
    monkeypatch.setattr(mut_runner, "_run_pytest_fail_fast", lambda *_a: (1, 0.01))
    rep_bf = mut_runner.run_mutation_gate(ws, ".staging/scripts/m.py", ["tests/test_m.py"], max_mutants=1)
    assert (rep_bf.baseline_passed, rep_bf.passed) == (False, False)
    assert mut_runner._to_mutant_outcome(mutant_gen.MutantSpec(mutant_id="M1", operator="BinOpFlip", rel_path="a.py", function_name="f", line_number=1, original_snippet="a", mutated_snippet="b", mutated_source="c"), 124, 1.0).timed_out is True


def test_g5_auto_heal_diagnose_and_runner_deep(tmp_path: Path) -> None:
    """[C-058] Copre diagnose_helper (run_diagnose_slice, _resolve_target_path, _build_trimmed_slice) e runner edge branches."""
    ws = tmp_path / "ws_diag"
    (ws / "scripts").mkdir(parents=True)
    f_py = ws / "scripts" / "calc.py"
    f_py.write_text("def calc(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    assert (heal_diag._resolve_target_path(ws, f_py), heal_diag._resolve_target_path(ws, "scripts/calc.py")) == (f_py, f_py)
    loc = heal_ms.OchiaiBridgeLocation(file_path="scripts/calc.py", line_number=2, suspiciousness=1.0, error_type="AssertionError", error_message="bad")
    stub_pass = types.SimpleNamespace(run_and_diagnose=lambda **_k: (types.SimpleNamespace(passed_count=2, failed_count=0, exit_code=0, raw_stdout="2 passed", raw_stderr=""), None))
    stub_fail = types.SimpleNamespace(run_and_diagnose=lambda test_cmd=None, target_file_hint="": (types.SimpleNamespace(passed_count=0, failed_count=1, exit_code=1, raw_stdout="AssertionError", raw_stderr=""), loc))
    r_ok = heal_diag.run_diagnose_slice(ws, stub_pass, ["pytest"], "scripts/calc.py", lambda _p: "", lambda *_a: (0, 100.0))
    r_fail = heal_diag.run_diagnose_slice(ws, stub_fail, "pytest", "scripts/calc.py", lambda _p: "", lambda *_a: (10, 50.0))
    assert (r_ok.success, r_fail.success, r_fail.failure_category, r_fail.code_slice is not None) == (True, False, "ASSERTION_ERROR", True)

    pipe = heal_runner.AutoHealPipeline(cwd=ws, max_cycles=1)
    pipe.bridge = types.SimpleNamespace(run_and_diagnose=lambda **_k: (types.SimpleNamespace(passed_count=2, failed_count=0, exit_code=0), None))
    green_ok = pipe.run_pipeline("pytest", "scripts/calc.py")
    f_py.write_text("eval('1')\n", encoding="utf-8")
    green_bad = pipe.run_pipeline("pytest", "scripts/calc.py")
    assert (green_ok.success, green_bad.success, green_bad.rsi_delta > 0, heal_runner._is_partial_progress_accepted(True, FitnessVerdict.IMPROVED, 1, False), heal_runner._cycle_converged_ok(True, FitnessVerdict.REFACTOR_EQUIVALENT, 0, 0, True)) == (True, False, True, True, True)


def test_g5_sbfl_runner_cli_and_pass_tracer_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-054] Copre sbfl_pytest_bridge/runner_and_cli.py (matrix, hybrid-fl, bridge dispatch) e pass_tracer.py."""
    rec_f = tmp_path / "recs.json"
    rec_f.write_text(json.dumps([{"test_id": "t1", "passed": False, "executed_statements": ["scripts/a.py:3"]}, {"test_id": "t2", "passed": True, "executed_statements": ["scripts/a.py:1"]}]), encoding="utf-8")
    rc_m = sbfl_cli.main(["--records-file", str(rec_f), "--hybrid-fl", "--cwd", str(tmp_path)])
    rc_d = sbfl_cli.main([])
    out_m = capsys.readouterr().out
    assert (rc_m, rc_d, "hybrid_slices" in out_m, sbfl_cli._is_pytest_command("python -m pytest -q"), sbfl_cli._strip_quiet_and_add_verbose("pytest -q tests/")) == (0, 0, True, True, "pytest tests/ -v")
    loc = sbfl_models.OchiaiBridgeLocation(file_path="scripts/a.py", line_number=2, suspiciousness=1.0, error_type="AssertionError", error_message="oops")
    fake_br = types.SimpleNamespace(cwd=tmp_path, _active_mirror_dir=None, last_hybrid_slices=None, last_ranked_scores=[], run_and_diagnose=lambda **_k: (types.SimpleNamespace(exit_code=1, total_tests=1), loc))
    monkeypatch.setattr(sbfl_bridge, "SBFLPytestBridge", lambda **_k: fake_br)
    assert sbfl_cli.main(["--test-cmd", "pytest", "--target-file", "scripts/a.py", "--hybrid-fl", "--json"]) == 1
    assert sbfl_cli.main(["--test-cmd", "pytest", "--target-file", "scripts/a.py"]) == 1
    _ = capsys.readouterr()

    ws_pt = tmp_path / "ws_pt"
    (ws_pt / "tests").mkdir(parents=True)
    sub_mod = types.SimpleNamespace(DEVNULL=-3, run=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "", ""))
    assert (
        sbfl_pt.collect_passed_lines_batched([], ws_pt, sub_mod.run),
        sbfl_pt.collect_passed_lines_batched(["tests/t.py::ok"], ws_pt, sub_mod.run, target_file_hint="scripts/a.py"),
        sbfl_pt.collect_coverage_records_batched([], ws_pt, sub_mod.run),
        sbfl_pt.collect_coverage_records_batched(["tests/t.py::ok"], ws_pt, sub_mod.run, target_file_hint="scripts/a.py"),
    ) == ({}, None, ({}, []), (None, None))


def test_g5_rsi_loop_telemetry_chain_and_vibe_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-051] Copre loop_and_cove.py (append/verify chain, cycle/rollback, hard gate) e vibe_report_helpers."""
    ws = tmp_path / "ws_loop"
    ws.mkdir()
    eng = RSIConvergenceEngine(workspace_root=ws)
    eng.snapshot_mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "sn", repo_root=ws)
    assert eng.verify_telemetry_chain()[0] is True
    f_t = ws / "mod.py"
    f_t.write_text("x = 1\n", encoding="utf-8")
    r_init = eng.run_convergence_loop(lambda _k: RSIDefectVector(tests_passed=1, tests_total=1), target_files=[f_t], mode="mode_b", session_id="S-0")
    r_cyc = eng.run_convergence_loop(lambda _k: RSIDefectVector(tests_failed=1, tests_total=1), refine_fn=lambda _k, _d: True, target_files=[f_t], mode="mode_b", session_id="S-C")
    assert (r_init.final_status, r_cyc.final_status, eng.verify_telemetry_chain()[0]) == ("CONVERGED_OPTIMAL", "HALTED_CYCLE_DETECTED", True)
    eng.telemetry_path.write_text("{corrupt\n", encoding="utf-8")
    assert eng.verify_telemetry_chain()[0] is False
    prev_v, curr_v = RSIDefectVector(tests_passed=40, tests_total=40), RSIDefectVector(tests_passed=36, tests_total=36)
    assert (
        rsi_lc.check_hard_gate_regression_impl(prev_v, curr_v, allow_compaction=True)[0],
        rsi_lc.check_hard_gate_regression_impl(prev_v, curr_v, allow_compaction=False)[0],
        rsi_lc.check_hard_gate_regression_impl(RSIDefectVector(tests_failed=1, tests_total=2), RSIDefectVector(tests_failed=1, tests_total=2), strict_monotonic=True)[0],
    ) == (False, True, True)

    ws_v = tmp_path / "ws_vrh_m"
    (ws_v / "tests").mkdir(parents=True)
    (ws_v / ".staging" / "tests").mkdir(parents=True)
    (ws_v / "tests" / "test_p.py").write_text("def test_p(): assert 1 == 1\n", encoding="utf-8")
    (ws_v / ".staging" / "tests" / "test_s.py").write_text("def test_s(): assert 1 == 1\n", encoding="utf-8")
    (ws_v / ".staging" / ".deleted_files.json").write_text("[]", encoding="utf-8")
    eng_v = RSIConvergenceEngine(workspace_root=ws_v)
    monkeypatch.setattr(vibe_report_helpers, "_pick_subprocess_mod", lambda: types.SimpleNamespace(run=lambda *_a, **_k: subprocess.CompletedProcess([], 0, "2 passed in 0.1s", ""), DEVNULL=-3))
    ok_r = vibe_report_helpers.run_benchmark_suite_impl(eng_v, "tests", root_dir=ws_v)
    assert (ok_r["executed"], ok_r["passed"], vibe_report_helpers.run_benchmark_suite_impl(eng_v, "no_suite", root_dir=ws_v)["executed"]) == (True, True, False)


def test_g5_async_heartbeat_and_gt14_bundle_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-053] Copre async_heartbeat_signaler.py (emit, reset, dump_diagnostics, CLI) e gt14_probes bundle."""
    hb = load_nk_script_module("async_heartbeat_signaler")
    t_f = tmp_path / "hb.jsonl"
    sig = hb.AsyncHeartbeatSignaler(step_name="s1", cadence_sec=0.05, watchdog_sec=0.01, telemetry_file=t_f)
    sig.diag_dir = tmp_path / "diag"
    sig.diag_dir.mkdir()
    sig.reset_step("s2")
    sig.last_beat_time = time.time() - 5.0
    sig._tick_heartbeat()
    sig.last_beat_time = time.time()
    sig._tick_heartbeat()
    assert (sig.pulse_count, t_f.is_file(), len(list(sig.diag_dir.glob("diag_dump_*.json")))) == (3, True, 1)
    monkeypatch.setattr(sys, "argv", ["hb.py", "--once", "--task-id", "t_g5", "--json"])
    assert (hb.main(), '"ALIVE"' in capsys.readouterr().out) == (0, True)

    ws_gp = tmp_path / "ws_gp_int"
    (ws_gp / ".staging" / "scripts").mkdir(parents=True)
    (ws_gp / "nk_tracking").mkdir(parents=True)
    (ws_gp / ".staging" / "scripts" / "bad.py").write_text("eval('1')\n", encoding="utf-8")
    ws_empty = tmp_path / "ws_gp_emp"
    (ws_empty / "scripts").mkdir(parents=True)
    (ws_empty / "tests").mkdir(parents=True)
    (ws_empty / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws_empty / "tests" / "test_ok.py").write_text("def test_o(): assert 1 == 1\n", encoding="utf-8")
    prod_tgts, prod_scope = gt14_probes._collect_ast_guard_targets(ws_empty, ws_empty / ".staging")
    skip_ast = gt14_probes._run_ast_guard_probe(tmp_path / "none_ws", tmp_path / "none_stg", gt14_probes._load_probe_module)
    err_ast = gt14_probes._run_ast_guard_probe(ws_gp, ws_gp / ".staging", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("load fail")))
    ext_dast_ok, ext_pt = gt14_probes._run_dast_probe(ws_gp, ws_gp / ".staging", False, gt14_probes._load_probe_module, dast_report={"status": "FAIL"})
    ast_r = gt14_probes._run_ast_guard_probe(ws_gp, ws_gp / ".staging", gt14_probes._load_probe_module)
    dast_r, _ = gt14_probes._run_dast_probe(ws_gp, ws_gp / ".staging", True, lambda *_a, **_k: types.SimpleNamespace(run_staging_shadow_verification=lambda **_kw: (_ for _ in ()).throw(RuntimeError("boom"))))
    dast_ok, dast_pt = gt14_probes._run_dast_probe(ws_gp, ws_gp / ".staging", True, lambda *_a, **_k: types.SimpleNamespace(run_staging_shadow_verification=lambda **_kw: {"passed": True, "pytest": {"executed": True, "tests_passed": 2, "tests_failed": 0, "tests_total": 2}}))
    eng_gp = RSIConvergenceEngine(workspace_root=ws_gp)
    monkeypatch.setattr(gt14_probes, "_run_ast_guard_probe", lambda *_a, **_k: {"passed": True, "skipped": True})
    monkeypatch.setattr(gt14_probes, "_run_dast_probe", lambda *_a, **_k: ({"passed": True, "skipped": True}, None))
    monkeypatch.setattr(gt14_probes, "_invoke_rsi_verify_for_bundle", lambda *_a, **_k: {"passed": True, "delta_k": 0, "fitness_q": 100.0, "checks": {}})
    monkeypatch.setattr(gt14_probes, "_run_quality_baseline_probe", lambda *_a, **_k: {"passed": True})
    b_res = gt14_probes.emit_gt14_bundle_impl(eng_gp, workspace_root=ws_gp, output_path=tmp_path / "gt14_int.json")
    gp_pairs = (
        ((prod_scope, len(prod_tgts)), ("production_scripts_and_tests", 2)),
        ((skip_ast["skipped"], err_ast["passed"], ext_dast_ok["passed"], ext_pt), (True, False, False, None)),
        ((ast_r["passed"], ast_r["sast_critical"] >= 1, dast_r["passed"], dast_ok["passed"]), (False, True, False, True)),
        ((dast_pt["tests_passed"], "probes" in b_res), (2, True)),
    )
    for got, exp in gp_pairs:
        assert got == exp
