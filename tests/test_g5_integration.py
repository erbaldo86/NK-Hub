# -*- coding: utf-8 -*-
"""Test L2 di integrazione per Griglia G5 (C-053, C-056, C-058)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

from _internal.builder_mutation_gate.value_matrix import (  # noqa: E402
    build_grid_kill_matrix,
    extract_killing_nodeids_from_junit,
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
