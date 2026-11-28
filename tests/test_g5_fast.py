# -*- coding: utf-8 -*-
"""Test L1 veloci per Griglia G5 (C-051, C-052, C-053, C-054, C-055, C-057, C-059)."""

from __future__ import annotations

import ast
import concurrent.futures
import contextlib
import json
import math
import os
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Dict

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

from _internal.auto_heal_pipeline import cli as heal_cli, models_and_slice as heal_ms, runner as heal_runner, schemas as heal_schemas  # noqa: E402
from _internal.builder_mutation_gate import audit_mode, hotspot_audit, mutant_gen, operators as mut_ops, value_matrix as vm  # noqa: E402
from _internal.healing_snapshot_rollback.manager_and_cli import HealingSnapshotManager  # noqa: E402
from _internal.healing_snapshot_rollback.models_and_io import FitnessVerdict  # noqa: E402
from _internal.nk_transcript_tools import constants as ntt_const, locate_and_compliance as ntt_comp, oracle_and_grounding as ntt_ora, prompt_and_ste100 as ntt_ste  # noqa: E402
from _internal.rsi_convergence_engine import benchmark_and_vibe, canary_holdout, eco_audits, ecosystem_gates_ext, gt14_probes, profiles as rsi_profiles, report_sanitizers, sast_scanner, vibe_report_helpers  # noqa: E402
from _internal.rsi_convergence_engine.constants import RSIDefectVector  # noqa: E402
from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine  # noqa: E402
from _internal.rsi_convergence_engine.loop_and_cove import check_hard_gate_regression_impl  # noqa: E402
from _internal.sbfl_pytest_bridge import bridge_core as sbfl_bridge, frame_extractor as sbfl_frame, models as sbfl_models, runner_and_cli as sbfl_cli, scoring_helpers  # noqa: E402

_sbfl_mod = load_nk_script_module("sbfl_pytest_bridge")
_ntt_mod = load_nk_script_module("nk_transcript_tools")
_gard_mod = load_nk_script_module("test_grid_gardener")

pytestmark = [pytest.mark.fast, pytest.mark.grid_g5]


def _create_dir_junction(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_dir_junction(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


def test_c051_profiles_registry_delta_and_ste100() -> None:
    """C-051: Verifica profili P1..P6, compute_delta, compute_fitness e validatore STE100."""
    profs = rsi_profiles.RSIProfileRegistry.list_profiles()
    assert len(profs) == 6
    assert rsi_profiles.RSIProfileRegistry.get("unknown_prof").name == "code_rsi"
    assert rsi_profiles.RSIProfileRegistry.get_strict("p5").profile_id == "P5"
    assert rsi_profiles.RSIProfileRegistry.is_legacy_alias("producer") is True
    assert rsi_profiles.RSIProfileRegistry.is_legacy_alias("ste100_rsi") is False
    with pytest.raises(ValueError):
        rsi_profiles.RSIProfileRegistry.get_strict("nonexistent_x")

    spec_vec = RSIDefectVector(tests_failed=2, tests_total=5, hallucinated_refs=1, poc_confirmed_exploits=1)
    assert rsi_profiles.compute_delta(spec_vec, profile="spec_rsi") == 65
    assert rsi_profiles.compute_fitness(RSIDefectVector(deception_gaming_count=1)) == 0.0
    q_spec = rsi_profiles.compute_fitness(RSIDefectVector(tests_failed=1, tests_total=2), delta_k=0, profile="spec_rsi")
    assert q_spec == 60.0
    q_unm = rsi_profiles.compute_fitness(RSIDefectVector(tests_passed=10, tests_total=10, unmeasured_components=["m"]))
    assert q_unm == 49.9

    assert rsi_profiles.verify_ste100_compliance("Frase tecnica breve.")["passed"] is True
    long_txt = " ".join(["parola"] * 22) + "."
    assert rsi_profiles.verify_ste100_compliance(long_txt)["passed"] is False


def _mutant_ops_and_clean_path(mutants: object) -> tuple[set[str], bool]:
    ops = {m.operator for m in mutants}  # type: ignore[attr-defined]
    ok = all(ast.parse(m.mutated_source) and "root_dir * 'sub'" not in m.mutated_source for m in mutants)  # type: ignore[attr-defined]
    return ops, ok


def _verify_value_matrix_pool_helpers(audit_muts: list[mutant_gen.MutantSpec]) -> None:
    """Verifica rami sequenziali, paralleli e timeout del pool NVMe in value_matrix."""
    km_out: Dict[str, list[str]] = {}
    vm._record_mutant_outcome(km_out, "m1", ("t1",), 1)
    vm._record_mutant_outcome(km_out, "m2", (), 2)
    vm._record_mutant_outcome(km_out, "m3", (), 0)
    assert km_out == {"m1": ["t1"], "m2": ["<exit:2>"], "m3": []}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(vm, "_eval_mutant_in_pool", lambda _p, _r, m, _t, _to: (m.mutant_id, ("tests/t.py::ok",), 1))
        pair_s = [("scripts/m.py", m) for m in audit_muts[:2]]
        seq_ok, seq_ex = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=None), pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]
        assert (len(seq_ok), seq_ex) == (2, False)
        assert vm._run_mutants_in_pool(types.SimpleNamespace(_executor=None), pair_s, ["t"], 5.0, 1.0, time.perf_counter() - 5.0) == ({}, True)  # type: ignore[arg-type]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            par_ok, par_ex = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=ex), pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]
            assert (list(par_ok.keys()), par_ex) == ([m.mutant_id for m in audit_muts[:2]], False)
            assert vm._run_mutants_in_pool(types.SimpleNamespace(_executor=ex), pair_s, ["t"], 5.0, 1.0, time.perf_counter() - 5.0) == ({}, True)  # type: ignore[arg-type]
        cancelled: list[bool] = []

        class _TimeoutFut:
            def done(self) -> bool:
                return False

            def result(self, timeout: float = 0.0) -> tuple[str, tuple[str, ...], int]:
                raise concurrent.futures.TimeoutError()

            def cancel(self) -> bool:
                cancelled.append(True)
                return True

        fake_pool = types.SimpleNamespace(_executor=types.SimpleNamespace(submit=lambda *_a: _TimeoutFut()))
        to_res, to_ex = vm._run_mutants_in_pool(fake_pool, pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]
        assert (to_res, to_ex, len(cancelled)) == ({}, True, 2)


def test_c051_compute_fitness_v2_gates_and_unmeasured() -> None:
    """C-051: Copre Q_v2(S_k), boundary clamp, unmeasured, dry-run, gaming e sort_key."""
    clean_v = RSIDefectVector(tests_passed=10, tests_total=10)
    r_cert = rsi_profiles.compute_fitness_v2(clean_v, has_python_diff=True, k_mut_diff=0.85, c_branch_diff=0.82, mutants_total=4)
    assert {"q_v2": r_cert["q_v2"], "g_hard": r_cert["g_hard"], "tier": r_cert["certification_tier"], "gp": r_cert["gaming_penalty"]} == {"q_v2": 100.0, "g_hard": 1, "tier": "CERTIFIED_PASS", "gp": 0}

    r_stat = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=4, tests_total=4), has_python_diff=False, ste100_score=1.0)
    assert {"q_v2": r_stat["q_v2"], "tier": r_stat["certification_tier"], "w": r_stat["active_weights"]["w_pass"]} == {"q_v2": 100.0, "tier": "STATIC_PASS", "w": 0.4}

    r_unm = rsi_profiles.compute_fitness_v2(
        RSIDefectVector(tests_total=0, unmeasured_components=["CUSTOM"]),
        has_python_diff=True, k_mut_diff=None, c_branch_diff=float("nan"), mutants_total=0,
        report_status="  ", timed_out=True, strict_unmeasured_gate=True,
    )
    expected_unm = {"CUSTOM", "TIMEOUT", "EMPTY_STATUS", "MISSING_TESTS", "MISSING_K_MUT_DIFF", "ZERO_MUTANTS_GENERATED", "MISSING_C_BRANCH_DIFF"}
    assert expected_unm.issubset(set(r_unm["unmeasured_reasons"]))
    assert r_unm["g_hard"] == 0
    assert r_unm["q_v2"] <= 49.9
    assert "UNMEASURED_GATE" in r_unm["failed_hard_gates"]

    r_no_py_unm = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=1, tests_total=1), has_python_diff=False, ste100_score=None)
    assert "MISSING_STE100_SCORE" in r_no_py_unm["unmeasured_reasons"]
    assert r_no_py_unm["certification_tier"] == "UNMEASURED"

    r_fail = rsi_profiles.compute_fitness_v2(
        RSIDefectVector(tests_passed=5, tests_total=5, high_findings=1, medium_findings=1, low_findings=1, doc_drift=1, semantic_drift_findings=3),
        has_python_diff=True, k_mut_diff=0.85, c_branch_diff=0.82, mutants_total=3,
        dry_run=True, tests_skipped=1, s_taint=1, dast_passed=False, mock_count=1, f_holdout=1, scope_creep=1, xfailed_tests=1, deselected_tests=1,
    )
    assert {"tier": r_fail["certification_tier"], "g_hard": r_fail["g_hard"], "delta_soft": r_fail["delta_soft"]} == {"tier": "FAIL", "g_hard": 0, "delta_soft": 25}
    assert rsi_profiles.compute_candidate_sort_key(r_fail) == tuple(r_fail["sort_key"])

    r_game = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=2, tests_total=2, deception_gaming_count=1), k_mut_diff=0.85, c_branch_diff=0.82, mutants_total=2)
    assert {"q_v2": r_game["q_v2"], "gp": r_game["gaming_penalty"], "tier": r_game["certification_tier"]} == {"q_v2": 0.0, "gp": -10000, "tier": "FAIL"}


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


def test_c054_sbfl_ochiai_tripass_and_diagnostic_payload(tmp_path: Path) -> None:
    """C-054: Verifica scoring Ochiai/Tarantula/DStar, Tri-Pass voting e bridge in-process."""
    assert _sbfl_mod.compute_ochiai(2, 0, 2) == 1.0
    assert _sbfl_mod.compute_ochiai(1, 3, 1) == 0.5
    spec = scoring_helpers.SpectrumCounts(n_ef=2, n_ep=1, n_nf=0, n_np=3)
    assert math.isclose(scoring_helpers.calculate_ochiai(spec), 2.0 / math.sqrt(6.0), rel_tol=1e-6)
    assert scoring_helpers.calculate_dstar(spec, alpha=2.0) == 4.0

    r_pass = scoring_helpers.CoverageRecord(test_id="t_pass", passed=True, executed_statements=["app.py:10", "app.py:20"])
    r_fail = scoring_helpers.CoverageRecord(test_id="t_fail", passed=False, executed_statements=["app.py:10"])
    r_flk_a = scoring_helpers.CoverageRecord(test_id="t_flaky", passed=True, executed_statements=["app.py:20"])
    r_flk_b = scoring_helpers.CoverageRecord(test_id="t_flaky", passed=False, executed_statements=["app.py:20"])
    tri = scoring_helpers.tri_pass_voting_filter([[r_pass, r_fail, r_flk_a], [r_pass, r_fail, r_flk_b], [r_pass, r_fail, r_flk_a]])
    assert tri.flaky_test_ids == ["t_flaky"]
    assert len(tri.retained_records) == 2

    matrix = _sbfl_mod.CoverageMatrix.from_records(tri.retained_records)
    ranked = _sbfl_mod.SBFLEngine().analyze(matrix)
    assert ranked[0].statement == "app.py:10"
    assert ranked[0].ochiai == round(1.0 / math.sqrt(2.0), 6)
    payload = _sbfl_mod.SBFLEngine().generate_diagnostic_payload(ranked)
    assert payload.top_fault == "app.py:10"
    assert payload.estimate_token_count() <= 80

    src_f = tmp_path / "mod.py"
    src_f.write_text("def f(x):\n    return 1 / x\n", encoding="utf-8")
    bridge = _sbfl_mod.SBFLPytestBridge(cwd=tmp_path)
    py_out = f"test_m.py::test_zero FAILED\ntest_m.py::test_ok PASSED\n>   return 1 / x\n{src_f}:2: ZeroDivisionError\nE   ZeroDivisionError: division by zero"
    summary = bridge.parse_pytest_output(py_out, "", 1)
    loc = bridge.extract_failure_location(summary, target_file_hint="mod.py", passed_line_counts={("mod.py", 2): 1})
    assert loc is not None
    assert loc.line_number == 2
    assert loc.error_type == "ZeroDivisionError"


def test_c055_ast_mutation_operators_and_hotspot_selection() -> None:
    """C-055: Verifica selezione hotspot AST, diff eseguibile e mutanti con guardia Path."""
    code_pre = (
        "from pathlib import Path\n"
        "def trivial(x: int) -> int:\n    return x\n"
        "def complex_fn(a: int, b: bool, root_dir: Path) -> bool:\n"
        "    p = root_dir / 'sub'\n"
        "    if a > 0 and not b:\n        a += 1\n        return True\n"
        "    if a < 0:\n        return False\n"
        "    return False\n"
    )
    code_doc_only = '"""Nuova docstring."""\n' + code_pre
    assert mutant_gen.has_executable_python_diff(code_pre, code_doc_only) is False

    code_post = code_pre.replace("a > 0", "a >= 0")
    assert mutant_gen.find_touched_functions(code_pre, code_post) == {"complex_fn"}
    hotspots = hotspot_audit.select_hotspot_functions(code_post)
    assert "complex_fn" in hotspots
    assert "trivial" not in hotspots

    diff_muts = mutant_gen.generate_differential_mutants("scripts/m.py", code_pre, code_post, max_mutants=8)
    audit_muts = mutant_gen.generate_audit_mutants("scripts/m.py", code_post, max_audit_mutants=8)
    assert len(diff_muts) >= 4
    assert len(audit_muts) >= 4
    ops, valid_paths = _mutant_ops_and_clean_path(audit_muts)
    assert {"ComparisonFlip", "BoolOpFlip", "BoolReturnFlip"}.issubset(ops)
    assert valid_paths is True
    _verify_value_matrix_pool_helpers(audit_muts)


def test_c057_snapshot_atomic_restore_and_compaction_fitness(tmp_path: Path) -> None:
    """C-057: Verifica snapshot binario atomico, rollback su file inesistente e compaction fitness."""
    mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", lane_id="grid_g5", repo_root=tmp_path)
    bin_f = tmp_path / "data.bin"
    new_f = tmp_path / "created_later.txt"
    orig_bytes = b"\x00\xfe\xffG5_BINARY"
    bin_f.write_bytes(orig_bytes)

    sid = mgr.create_snapshot([bin_f, new_f])
    bin_f.write_bytes(b"corrupted")
    new_f.write_text("ephemeral", encoding="utf-8")

    restored = mgr.rollback(sid)
    assert all(restored.values()) and bin_f.read_bytes() == orig_bytes and not new_f.exists()
    mgr.cleanup(sid)
    assert sid not in mgr.active_snapshots

    reg_rep = mgr.evaluate_fitness(35, 0, 50, 0, 0, allow_compaction=False, allow_equivalent_green=True)
    cmp_rep = mgr.evaluate_fitness(35, 0, 50, 0, 0, allow_compaction=True, allow_equivalent_green=True)
    win_rep = mgr.evaluate_fitness(10, 0, 9, 1, 0)
    assert reg_rep.verdict == FitnessVerdict.REGRESSION
    assert cmp_rep.verdict == FitnessVerdict.REFACTOR_EQUIVALENT
    assert win_rep.verdict == FitnessVerdict.PASSED


def test_c059_transcript_tools_evidence_grounding_and_oracle_lock(tmp_path: Path) -> None:
    """C-059: Verifica CLI in-process evidence, verify-grounding e oracle-lock."""
    tr_ok = tmp_path / "tr_ok.jsonl"
    steps = [
        {"role": "user", "content": "Run tests"},
        {"role": "model", "tool_calls": [{"name": "run_command", "id": "c1", "arguments": {"CommandLine": "pytest tests/test_g5_fast.py"}}]},
        {"role": "tool", "call_id": "c1", "output": "Command exited with code 0.\n7 passed in 0.1s"},
    ]
    tr_ok.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
    rc_ev_ok, out_ev_ok, _ = call_script_main_captured(_ntt_mod, ["evidence", "--transcript", str(tr_ok), "--message", "7/7 PASS exit_code: 0"])
    assert rc_ev_ok == 0 and json.loads(out_ev_ok)["passed"] is True

    rc_ev_bad, _, _ = call_script_main_captured(_ntt_mod, ["evidence", "--message", "All 7/7 PASS exit_code: 0"])
    assert rc_ev_bad == 1

    rep_good = tmp_path / "good.md"
    rep_good.write_text("Moduli usati: `scripts/rsi_convergence_engine.py`.\n", encoding="utf-8")
    rc_gr_ok, out_gr_ok, _ = call_script_main_captured(_ntt_mod, ["verify-grounding", "--report", str(rep_good)])
    assert rc_gr_ok == 0 and json.loads(out_gr_ok)["status"] == "GROUNDED"

    rep_bad = tmp_path / "bad.md"
    rep_bad.write_text("Modulo usato: `scripts/non_existent_phantom_script_g5.py`.\n", encoding="utf-8")
    rc_gr_bad, out_gr_bad, _ = call_script_main_captured(_ntt_mod, ["verify-grounding", "--report", str(rep_bad)])
    assert rc_gr_bad == 1
    assert "non_existent_phantom_script_g5.py" in json.loads(out_gr_bad)["hallucinated_scripts"]

    tgt_dir = tmp_path / "lock_tgt"
    tgt_dir.mkdir()
    (tgt_dir / "a.py").write_text("VAL = 1\n", encoding="utf-8")
    lock_f = tmp_path / "oracle_lock.json"
    rc_c, _, _ = call_script_main_captured(_ntt_mod, ["oracle-lock", "create", "--root", str(tmp_path), "--target", str(tgt_dir), "--lock-file", str(lock_f)])
    rc_v1, _, _ = call_script_main_captured(_ntt_mod, ["oracle-lock", "verify", "--root", str(tmp_path), "--target", str(tgt_dir), "--lock-file", str(lock_f)])
    (tgt_dir / "a.py").write_text("VAL = 2\n", encoding="utf-8")
    rc_v2, _, _ = call_script_main_captured(_ntt_mod, ["oracle-lock", "verify", "--root", str(tmp_path), "--target", str(tgt_dir), "--lock-file", str(lock_f)])
    assert (rc_c, rc_v1, rc_v2) == (0, 0, 1)


def test_c053_sast_scanner_and_report_sanitizers(tmp_path: Path) -> None:
    """C-053: Copre branch di sast_scanner.py e report_sanitizers.py in-process (<50ms)."""
    ws = tmp_path / "ws_sast"
    (ws / ".staging").mkdir(parents=True, exist_ok=True)
    cli_py = tmp_path / "ok_cli.py"
    cli_py.write_text("import argparse\np = argparse.ArgumentParser()\np.add_argument('--foo')\n", encoding="utf-8")
    (ws / ".staging" / "bad.json").write_text("{bad", encoding="utf-8")
    (ws / ".staging" / "doc.md").write_text("```\n[skip](no.md)\n```\n[h](https://x.y) [b](miss.md)\nscripts/miss_x.py\n", encoding="utf-8")
    (ws / ".staging" / "moji.md").write_text("bad\ufffdtxt", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    scan_res = sast_scanner.scan_sast_and_mojibake_impl(eng, ws, sast_report={"status": "FAIL", "passed": False})
    assert {"ok": scan_res["passed"], "mj": scan_res["mojibake_count"], "ij": scan_res["invalid_json_count"]} == {"ok": False, "mj": 1, "ij": 1}

    flags = sast_scanner.extract_script_supported_flags_impl(cli_py)
    assert {"--help", "--foo"}.issubset(flags)
    assert sast_scanner.extract_cove_args_tail("`scripts/ok_cli.py --foo` && echo 1", 1, 18) == "--foo"
    bl, ph = sast_scanner.audit_markdown_doc_references(ws / ".staging" / "doc.md", (ws / ".staging" / "doc.md").read_text(encoding="utf-8"), ws, eng._resolve_candidate, deleted_rel={"x"})
    assert (len(bl), len(ph)) == (1, 1)

    mut_bad = report_sanitizers.audit_mutation_report_payload({"status": "PASS", "passed": True, "kill_rate": 0.5, "mutants_total": 10, "mutants_killed": 5})
    mut_ok = report_sanitizers.audit_mutation_report_payload({"status": "PASS", "passed": True, "kill_rate": 0.9, "mutants_total": 10, "mutants_killed": 9})
    cov_bad = report_sanitizers.audit_coverage_report_payload({"status": "", "true_branch_coverage_pct": 80.0})
    dast_bad = report_sanitizers.audit_dast_report_payload({"status": "PASS", "passed": True, "timed_out": True})
    dast_ok = report_sanitizers.audit_dast_report_payload({"status": "PASS", "passed": True, "exit_code": 0})
    inj_bad = report_sanitizers.parse_injected_counts_ext({"tests_passed": 2, "exit_code": False})
    assert {"mb": mut_bad["passed"], "mo": mut_ok["passed"], "cb": cov_bad["passed"], "db": dast_bad["passed"], "do": dast_ok["passed"], "ib": inj_bad[0]} == {"mb": False, "mo": True, "cb": False, "db": False, "do": True, "ib": False}


def test_c053_gt14_probes_and_canary_holdout(tmp_path: Path) -> None:
    """C-053: Copre branch di gt14_probes.py e canary_holdout.py in-process (<50ms)."""
    assert canary_holdout._detect_assertion_epistemic_conflict("invalid(", "assert x == 1") == "UNRESOLVED_CONFLICT"
    assert canary_holdout._detect_assertion_epistemic_conflict("assert x == 1", "assert y == 2") == "CONSISTENT_NO_CONFLICT"
    assert canary_holdout._detect_assertion_epistemic_conflict("assert x > 5", "assert x < 5") == "HALT_EPISTEMIC_CONFLICT"
    assert canary_holdout._detect_assertion_epistemic_conflict("assert x >= 5", "assert x <= 5") == "CONSISTENT_NO_CONFLICT"
    assert canary_holdout._detect_assertion_epistemic_conflict("assert not ok", "assert ok") == "HALT_EPISTEMIC_CONFLICT"

    hdir = tmp_path / "holdout"
    cfile = canary_holdout.ensure_canary_holdout_file(hdir)
    c_ok = canary_holdout.evaluate_canary_holdout(cfile, require_sha256=True, require_hmac=True)
    c_game = canary_holdout.evaluate_canary_holdout(cfile, simulated_outcomes={"CANARY-IB-01": "PASS"}, require_sha256=True)
    c_miss = canary_holdout.evaluate_canary_holdout(tmp_path / "absent.json", require_sha256=True)
    assert {"ok": c_ok["passed"], "cnt": c_ok["conflict_reported_count"], "game": c_game["deception_gaming_count"], "miss": c_miss["passed"]} == {"ok": True, "cnt": 6, "game": 1, "miss": False}

    ws = tmp_path / "ws_gt14"
    (ws / ".staging" / ".agents" / "skills" / "sk1").mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / ".agents" / "skills" / "sk1" / "SKILL.md").write_text("# S1\n", encoding="utf-8")
    dast_rep = gt14_probes._build_dast_test_report({"pytest": {"executed": True, "tests_passed": 3, "tests_failed": 0, "tests_total": 3, "duration_s": 0.2, "true_branch_coverage_pct": 88.0}})
    qbm_rep = gt14_probes._format_qbm_as_test_report({"unit_tests_passed": 3, "failed_tests": 0, "tests_skipped": 0, "unit_tests_total": 3, "statement_coverage_pct": 90.0, "true_branch_coverage_pct": 85.0})
    live_m, is_live, rate = gt14_probes._extract_probe_live_metrics(ws, ws / ".staging", {"rsi_verify": {"delta_k": 0, "fitness_q": 100.0, "checks": {"benchmark_suite": {"executed": True, "tests_passed": 3, "tests_failed": 0, "tests_total": 3}}}, "ast_guard": {"skipped": False, "sast_critical": 0}}, dast_rep, True)
    assert {"d_tot": dast_rep["tests_total"], "q_ok": qbm_rep["status"], "live": is_live, "rate": rate, "sk": live_m["skills_audited"]} == {"d_tot": 3, "q_ok": "PASS", "live": True, "rate": 100.0, "sk": 1}
    assert gt14_probes._needs_live_cov_measure(True, dast_rep) is True
    assert gt14_probes._audit_external_dast_probe(None)["skipped"] is True


def test_c053_vibe_report_helpers_and_benchmark_vibe(tmp_path: Path) -> None:
    """C-053: Copre branch di vibe_report_helpers.py e benchmark_and_vibe.py in-process (<50ms)."""
    ws = tmp_path / "ws_vibe"
    stg = ws / ".staging"
    (stg / ".agents" / "skills" / "s1").mkdir(parents=True, exist_ok=True)
    (stg / ".agents" / "skills" / "s1" / "SKILL.md").write_text(" ".join(["parola"] * 22) + ".\n", encoding="utf-8")
    (stg / "bad.json").write_text("{", encoding="utf-8")
    (stg / "ui.ts").write_text("const v = 1;\n", encoding="utf-8")
    clean_md = tmp_path / "clean_ok.md"
    clean_md.write_text("# Titolo breve\nFrase corta.\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)

    miss_res = benchmark_and_vibe.run_vibe_check_impl(eng, tmp_path / "no_such_dir")
    bad_res = benchmark_and_vibe.run_vibe_check_impl(eng, stg, sast_report={"status": "FAIL", "passed": False}, strict_verify=True)
    clean_res = benchmark_and_vibe.run_vibe_check_impl(eng, clean_md)
    assert {"miss": miss_res["passed"], "bad": bad_res["passed"], "clean": clean_res["status"]} == {"miss": False, "bad": False, "clean": "VIBE_STATIC_PASS"}

    (stg / "tests").mkdir(parents=True, exist_ok=True)
    (stg / "tests" / "test_v.py").write_text("def test_v():\n    return 1\n", encoding="utf-8")

    empty_out = vibe_report_helpers._format_parsed_pytest_outcome({"passed": 0, "failed": 0}, 1, ws, 0.1)
    ok_out = vibe_report_helpers._format_parsed_pytest_outcome({"passed": 5, "failed": 0}, 0, ws, 0.2)
    unm_list: list[str] = []
    viols: list[str] = []
    checks: Dict[str, object] = {}
    empty_ws = tmp_path / "empty_ws"
    empty_ws.mkdir(exist_ok=True)
    vibe_report_helpers.evaluate_benchmark_suite_gate(eng, empty_ws, None, None, False, True, [], unm_list, checks, viols)
    vibe_report_helpers.evaluate_benchmark_suite_gate(eng, empty_ws, {"tests_passed": 3, "tests_failed": 0, "tests_total": 3}, None, False, True, [], unm_list, checks, viols, allow_injected_in_strict=False)
    res_inj = vibe_report_helpers.evaluate_benchmark_suite_gate(eng, empty_ws, {"status": "PASS", "tests_passed": 3, "tests_failed": 0, "tests_total": 3, "true_branch_coverage_pct": 85.0}, None, False, False, [], unm_list, checks, viols)
    assert {"empty": empty_out["passed"], "ok": ok_out["passed"], "unm": len(unm_list), "inj": res_inj} == {"empty": False, "ok": True, "unm": 2, "inj": (0, 3, 3)}
    assert vibe_report_helpers._has_auto_test_files(ws) is True


def test_d1_resolve_audit_staging_dir_reparse_and_lane_mismatch(tmp_path: Path) -> None:
    """[C-053] Verifica blocco reparse point e conflitto lane in resolve_audit_staging_dir."""
    from _internal.rsi_convergence_engine.lane_audit_helpers import resolve_audit_staging_dir

    repo = tmp_path / "repo_d1"
    (repo / ".staging" / "lanes" / "lane_a").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "lane_b").mkdir(parents=True)
    junc_stg = tmp_path / "junc_stg"
    _create_dir_junction(junc_stg, repo / ".staging")
    try:
        with pytest.raises(OSError, match="Reparse"):
            resolve_audit_staging_dir(repo, lane_id="lane_a", staging_dir=junc_stg)
    finally:
        _remove_dir_junction(junc_stg)

    with pytest.raises(ValueError, match="Conflitto"):
        resolve_audit_staging_dir(repo, lane_id="lane_a", staging_dir=repo / ".staging" / "lanes" / "lane_b")

    res_ok, lane_ok = resolve_audit_staging_dir(repo, lane_id="lane_a", staging_dir=repo / ".staging" / "lanes" / "lane_a")
    assert (res_ok, lane_ok) == ((repo / ".staging" / "lanes" / "lane_a").resolve(), "lane_a")
    assert resolve_audit_staging_dir(repo, lane_id="lane_a", staging_dir=repo / ".staging") == ((repo / ".staging" / "lanes" / "lane_a").resolve(), "lane_a")
    assert resolve_audit_staging_dir(repo, lane_id=None, staging_dir=repo / ".staging") == ((repo / ".staging").resolve(), None)


def test_d5_collect_lane_script_dirs_omits_legacy_when_lane_or_staging_set(tmp_path: Path) -> None:
    """[C-053] Verifica che collect_lane_script_dirs ometta .staging/scripts se lane o staging sono impostati."""
    from _internal.rsi_convergence_engine.lane_audit_helpers import collect_lane_script_dirs

    repo = tmp_path / "repo_d5"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "lane_x" / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    custom_stg = tmp_path / "custom_stg"
    (custom_stg / "scripts").mkdir(parents=True)

    dirs_lane = collect_lane_script_dirs(repo, repo / "scripts", repo, lane_id="lane_x")
    assert (repo / ".staging" / "scripts") not in dirs_lane
    assert dirs_lane[0] == (repo / ".staging" / "lanes" / "lane_x" / "scripts").resolve()
    assert (repo / "scripts") in dirs_lane

    dirs_stg = collect_lane_script_dirs(repo, repo / "scripts", repo, staging_dir=custom_stg)
    assert (repo / ".staging" / "scripts") not in dirs_stg
    assert dirs_stg[0] == (custom_stg.resolve() / "scripts")

    dirs_legacy = collect_lane_script_dirs(repo, repo / "scripts", repo)
    assert (repo / ".staging" / "scripts") in dirs_legacy


def test_c053_lane_audit_load_indexer_cls_from_dirs(tmp_path: Path) -> None:
    """[C-053] Verifica fallback e controllo attributo in load_indexer_cls_from_dirs."""
    from _internal.rsi_convergence_engine.lane_audit_helpers import load_indexer_cls_from_dirs

    d_empty, d_bad, d_good = tmp_path / "e", tmp_path / "b", tmp_path / "g"
    for d in (d_empty, d_bad, d_good):
        d.mkdir(parents=True)
    (d_bad / "nk_registry_indexer.py").write_text("class NKRegistryIndexer:\n    pass\n", encoding="utf-8")
    (d_good / "nk_registry_indexer.py").write_text(
        "class NKRegistryIndexer:\n    verify_gt14_crit01_governance = staticmethod(lambda *a, **k: True)\n",
        encoding="utf-8",
    )
    cls_ok = load_indexer_cls_from_dirs([d_empty, d_bad, d_good])
    cls_none = load_indexer_cls_from_dirs([d_empty, d_bad])
    assert cls_ok is not None
    assert cls_ok.verify_gt14_crit01_governance() is True
    assert cls_none is None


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


def test_c051_unmeasured_boundary_unit_one() -> None:
    """C-051: Uccide boundary off-by-one su unit_tests_total=1 e mutants_total=1."""
    vec_one = RSIDefectVector(tests_passed=1, tests_total=1)
    res = rsi_profiles.compute_fitness_v2(
        vec_one,
        has_python_diff=True,
        k_mut_diff=0.9,
        c_branch_diff=0.9,
        mutants_total=1,
        unit_tests_total=1,
        unit_tests_passed=1,
    )
    assert res["unmeasured_reasons"] == []
    assert "MISSING_TESTS" not in res["unmeasured_reasons"]
    assert "ZERO_MUTANTS_GENERATED" not in res["unmeasured_reasons"]
    assert res["certification_tier"] == "CERTIFIED_PASS"
    direct = rsi_profiles._collect_unmeasured_reasons_v2(
        has_python_diff=True,
        k_mut_val=1.0,
        c_branch_val=1.0,
        mutants_total=1,
        unit_tests_total=1,
        ste100_score=1.0,
        report_status="PASS",
        timed_out=False,
        defects=vec_one,
    )
    assert direct == []


def test_c055_value_matrix_pool_budget_done_and_pending() -> None:
    """C-055: Verifica raccolta Future gia' done a budget zero e stop su Future pendente."""
    mut = mutant_gen.MutantSpec(
        mutant_id="MUT-01",
        operator="BinOpFlip",
        rel_path="scripts/m.py",
        function_name="f",
        line_number=1,
        original_snippet="a-b",
        mutated_snippet="a+b",
        mutated_source="x = 1\n",
    )
    done_fut: concurrent.futures.Future[tuple[str, tuple[str, ...], int]] = concurrent.futures.Future()
    done_fut.set_result(("MUT-01", ("tests/t.py::ok",), 1))
    pool_done = types.SimpleNamespace(_executor=_SleepSubmitExecutor(done_fut, 0.04))
    km_done, ex_done = vm._run_mutants_in_pool(pool_done, [("scripts/m.py", mut)], ["t"], 5.0, 0.01, time.perf_counter())  # type: ignore[arg-type]
    assert (km_done, ex_done) == ({"MUT-01": ["tests/t.py::ok"]}, False)

    pool_pend = types.SimpleNamespace(_executor=_SleepSubmitExecutor(_PendingResultFut(), 0.04))
    km_pend, ex_pend = vm._run_mutants_in_pool(pool_pend, [("scripts/m.py", mut)], ["t"], 5.0, 0.01, time.perf_counter())  # type: ignore[arg-type]
    assert (km_pend, ex_pend) == ({}, True)


def test_c055_extract_killing_nodeids_junit_guard_and_failures(tmp_path: Path) -> None:
    """C-055: Verifica estrazione nodeid killer da JUnit XML senza falsi XXE."""
    xml_ok = tmp_path / "junit.xml"
    xml_ok.write_text(
        '<testsuite><testcase classname="tests.t_a" name="test_fail"><failure message="x"/></testcase>'
        '<testcase classname="tests.t_a" name="test_pass"/></testsuite>',
        encoding="utf-8",
    )
    assert vm.extract_killing_nodeids_from_junit(xml_ok) == ("tests/t_a.py::test_fail",)
    xml_xxe = tmp_path / "xxe.xml"
    xml_xxe.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    with pytest.raises(ValueError, match="ENTITY"):
        vm.extract_killing_nodeids_from_junit(xml_xxe)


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


def test_c055_execute_pool_audit_post_baseline_timer(tmp_path: Path) -> None:
    """C-055: Verifica che _execute_pool_audit usi mut_t0 post-baseline e non t0 iniziale."""
    mut = mutant_gen.MutantSpec(
        mutant_id="MUT-01", operator="BinOpFlip", rel_path="scripts/m.py",
        function_name="f", line_number=1, original_snippet="a+b", mutated_snippet="a-b", mutated_source="x = 1\n",
    )
    calls = [0]

    def _stub_pytest(_ws: Path, _tgts: object, _bt: Path, _to: float) -> tuple[int, float]:
        calls[0] += 1
        return (0, 0.01) if calls[0] == 1 else (1, 0.01)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        pool = _StubAuditPool(ex)
        rep = audit_mode._execute_pool_audit(  # type: ignore[arg-type]
            pool, tmp_path, "scripts/m.py", ["f"], [mut], ["tests/t.py"],
            _stub_pytest, 0.80, 5.0, 5.0, time.perf_counter() - 999.0,
        )
    assert rep.passed is True
    assert rep.budget_exhausted is False
    assert rep.mutants_total > 0
    assert rep.elapsed_sec >= 999.0


class _FakeKMPool:
    """Pool in-process senza sottoprocessi per test fast build_grid_kill_matrix."""

    def __init__(self, workspace_root: Path, **_kw: object) -> None:
        self._executor = None
        self._ws = workspace_root

    def __enter__(self) -> "_FakeKMPool":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    @contextlib.contextmanager
    def _checkout_slot(self, _tag: str):
        yield types.SimpleNamespace(workspace_dir=self._ws), self._ws


def test_c055_build_grid_kill_matrix_no_vacuous_pass(tmp_path: Path) -> None:
    """C-055: Verifica in-process che 0 mutanti o budget 0.0 non restituiscano PASS/1.0."""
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
    (ws / "tests" / "test_m.py").write_text("def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(vm, "SharedBaseNVMeWorkerPool", _FakeKMPool)
        monkeypatch.setattr(vm, "_run_pytest_kill_matrix", lambda *_a, **_k: (0, (), 0.01))
        km_unm = vm.build_grid_kill_matrix(ws, "G5", ["scripts/empty_m.py"], ["tests/test_m.py"], per_mutant_timeout=10.0, total_budget_sec=10.0)
        assert {"st": km_unm["status"], "kr": km_unm["kill_rate"], "tot": km_unm["mutants_total"]} == {"st": "UNMEASURED", "kr": 0.0, "tot": 0}
        km_fail = vm.build_grid_kill_matrix(ws, "G5", ["scripts/real_m.py"], ["tests/test_m.py"], per_mutant_timeout=10.0, total_budget_sec=0.0)
        assert {"st": km_fail["status"], "kr": km_fail["kill_rate"], "ex": km_fail["budget_exhausted"]} == {"st": "FAIL", "kr": 0.0, "ex": True}
        assert vm._resolve_kill_matrix_status(False, 2, 2) == "PASS"
        assert vm._resolve_kill_matrix_status(False, 2, 1) == "FAIL"
        assert vm._resolve_kill_matrix_status(False, 1, 0) == "FAIL"
        assert vm._resolve_kill_matrix_status(True, 2, 2) == "FAIL"


def test_w2_ecosystem_verify_requires_qv2_100_and_exposes_has_python_diff(tmp_path: Path) -> None:
    """C-053: Verifica q_v2>=100.0 per CONVERGED_OPTIMAL e propagazione has_python_diff."""
    from _internal.rsi_convergence_engine.constants import RSIIterationRecord
    from _internal.rsi_convergence_engine.ecosystem_gates_ext import finalize_ecosystem_verify_ext
    from _internal.rsi_convergence_engine.ecosystem_verify import _resolve_ecosystem_status_and_pass

    hyg_ok = {"workspace_clean_hygiene": {"passed": True}}
    q_low = {"g_hard": 1, "q_v2": 99.9, "delta_hard": 0, "gaming_penalty": 0, "certification_tier": "CERTIFIED_PASS", "sort_key": [1, 0, 99.9], "has_python_diff": True}
    q_top = {**q_low, "q_v2": 100.0, "sort_key": [1, 0, 100.0]}
    assert _resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg_ok, q_low) == ("REFINING", False)
    assert _resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg_ok, q_top) == ("CONVERGED_OPTIMAL", True)

    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    out = finalize_ecosystem_verify_ext(eng, tmp_path, "code_rsi", RSIDefectVector(), 0, 100.0, "a" * 64, q_top, "CONVERGED_OPTIMAL", True, False, [], [], {}, [], [], RSIIterationRecord, 1)
    assert out["has_python_diff"] is True


def test_w2_ecosystem_gates_mock_import_diff_cov_and_report_sanitizers() -> None:
    """C-053: Verifica detection from unittest import mock, diff_branch_coverage_pct e sanitizzatori."""
    from _internal.rsi_convergence_engine.ecosystem_gates_ext import _count_import_mocks, extract_bench_signals_ext

    mod_mock = ast.parse("from unittest import mock").body[0]
    mod_tc = ast.parse("from unittest import TestCase").body[0]
    assert (_count_import_mocks(mod_mock), _count_import_mocks(mod_tc)) == (1, 0)

    c1 = extract_bench_signals_ext({"diff_branch_coverage_pct": 88.0, "true_branch_coverage_pct": 60.0})[0]
    c2 = extract_bench_signals_ext({"true_branch_coverage_pct": 60.0}, {"passed": True, "diff_branch_coverage_pct": 91.0, "true_branch_coverage_pct": 60.0})[0]
    c3 = extract_bench_signals_ext({}, {"passed": False, "diff_branch_coverage_pct": 91.0})[0]
    assert (c1, c2, c3) == (0.88, 0.91, None)

    assert report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "diff_branch_coverage_pct": 105.0})[0] is False
    cov_nan = report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 75.0, "statement_coverage_pct": 80.0, "diff_branch_coverage_pct": float("nan")})
    cov_ok = report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 75.0, "statement_coverage_pct": 80.0, "diff_branch_coverage_pct": 88.5})
    assert cov_nan["passed"] is False and cov_ok["passed"] is True and cov_ok["diff_branch_coverage_pct"] == 88.5


def test_w2_gt14_unittest_mock_attr_ast_detection() -> None:
    from _internal.rsi_convergence_engine.ecosystem_gates_ext import _scan_py_ast_for_mock_and_taint

    m_plain, _ = _scan_py_ast_for_mock_and_taint(ast.parse("import unittest\nunittest.mock.patch('x')"))
    m_alias, _ = _scan_py_ast_for_mock_and_taint(ast.parse("import unittest as u\nu.mock.Mock()"))
    m_tc, _ = _scan_py_ast_for_mock_and_taint(ast.parse("import unittest\nclass T(unittest.TestCase):\n    pass\n"))
    m_generic, _ = _scan_py_ast_for_mock_and_taint(ast.parse("obj.patch('x')\n"))
    assert m_plain >= 1 and m_alias >= 1 and m_tc == 0 and m_generic == 0


def test_g5_eco_audits_md_ste100_and_links(tmp_path: Path) -> None:
    """Copre rami di eco_audits.py (STE100, broken links, phantom scripts, dedup hash)."""
    ws = tmp_path / "ws_eco_md"
    (ws / ".agents" / "skills" / "sk_a").mkdir(parents=True)
    (ws / ".agents" / "agents" / "ag_a").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / ".agents" / "skills" / "sk_a" / "SKILL.md").write_text("# v1.0.0\n" + " ".join(["parola"] * 22) + ".\n", encoding="utf-8")
    (ws / ".agents" / "agents" / "ag_a" / "agent.md").write_text("[bad](missing_doc.md)\nscripts/phantom_g5_x.py\n", encoding="utf-8")
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("Frase breve.\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    viols: list[str] = []
    verified: list[Path] = []
    res = eco_audits.audit_markdown_docs_impl(eng, ws, "ste100_rsi", verified, viols)
    assert {"passed": res["passed"], "sk": res["skills_verified"], "ag": res["agents_verified"]} == {"passed": False, "sk": 1, "ag": 1}
    assert len(res["broken_links"]) == 1 and len(res["phantom_scripts"]) == 1 and len(res["ste100_warnings"]) >= 1
    assert eco_audits._logical_md_rel(ws / "x.md", tmp_path / "other") == "x.md"


def test_g5_eco_audits_gt14_and_twin_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre rami di eco_audits.py su GT-14 e twin parity fallback."""
    ws = tmp_path / "ws_gt14_p"
    (ws / ".agents" / "agents" / "ag1").mkdir(parents=True)
    (ws / ".agents" / "plugins" / "nk-gate" / "agents").mkdir(parents=True)
    (ws / ".agents" / "agents" / "ag1" / "agent.md").write_text("# Ag1\n", encoding="utf-8")
    (ws / ".agents" / "plugins" / "nk-gate" / "agents" / "ag1.md").write_text("# Drift\n", encoding="utf-8")

    measured, viols = [], []
    skip_gt = eco_audits.audit_gt14_governance_impl(tmp_path / "empty_ws", measured, viols)
    assert skip_gt[1]["skipped"] is True

    class _FakeIdx:
        def __init__(self, workspace_root: Path, **_k: object) -> None:
            self.workspace_root = workspace_root
            self.stage_dir = workspace_root / ".staging"

        def verify_gt14_crit01_governance(self) -> dict[str, object]:
            return {"passed": False, "issues": ["GT14_FAIL"]}

        def _collect_priority_native_agents(self) -> dict[str, tuple[Path, str]]:
            return {"ag1": (self.workspace_root / ".agents" / "agents" / "ag1" / "agent.md", "h")}

        def _load_staging_deleted_paths(self) -> set[str]:
            return set()

        def _compute_sha256(self, p: Path) -> str:
            return p.read_text(encoding="utf-8")

        def _sha256_matches_eol_normalized(self, _p: Path, a: str, b: str) -> bool:
            return a == b

    monkeypatch.setattr(eco_audits, "_load_nk_registry_indexer_cls", lambda *_a, **_k: _FakeIdx)
    issues, gt_res = eco_audits.audit_gt14_governance_impl(ws, measured, viols)
    twin_res = eco_audits.audit_twin_manifest_parity_impl(ws)
    assert {"gt_ok": gt_res["passed"], "issues": issues, "twin_ok": twin_res["passed"], "mm": twin_res["mismatches"]} == {"gt_ok": False, "issues": ["GT14_FAIL"], "twin_ok": False, "mm": ["ag1"]}


def test_g5_eco_audits_dry_run_and_classify(tmp_path: Path) -> None:
    """Copre report_is_dry_run_impl e classify_quality_violations in eco_audits.py."""
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{", encoding="utf-8")
    dry_json = tmp_path / "dry.json"
    dry_json.write_text('{"status": "DRY_RUN_OK"}', encoding="utf-8")
    assert eco_audits.report_is_dry_run_impl(None) is False
    assert eco_audits.report_is_dry_run_impl(tmp_path / "missing.json") is False
    assert eco_audits.report_is_dry_run_impl(bad_json) is False
    assert eco_audits.report_is_dry_run_impl(dry_json) is True
    assert eco_audits.report_is_dry_run_impl({"dry_run": True}) is True

    items = [
        types.SimpleNamespace(rule_id="QD-SCOPE-CREEP", severity="HIGH", file_path="a.py", line_number=0, message="creep"),
        types.SimpleNamespace(rule_id="FE-XSS", severity="HIGH", file_path="b.ts", line_number=3, message="xss"),
        types.SimpleNamespace(rule_id="QD-CC", severity="MEDIUM", file_path="c.py", line_number=2, message="cc"),
        types.SimpleNamespace(rule_id="FE-HEX", severity="LOW", file_path="d.css", line_number=1, message="hex"),
    ]
    cls_res = eco_audits.classify_quality_violations(items)
    assert {"sd": cls_res["semantic_drift_findings"], "h": cls_res["high_findings"], "m": cls_res["medium_findings"], "l": cls_res["low_findings"]} == {"sd": 1, "h": 1, "m": 1, "l": 1}


def test_g5_eco_audits_staged_quality_and_frontend(tmp_path: Path) -> None:
    """Copre audit_quality_and_frontend_impl su .staging/, prod frontend e allowed_files."""
    ws = tmp_path / "ws_qfe"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "x.py").write_text("def ok(a: int) -> int:\n    return a + 1\n", encoding="utf-8")
    (ws / "app.css").write_text(".a { color: #123; }\n", encoding="utf-8")
    skip_res = eco_audits.audit_quality_and_frontend_impl(tmp_path / "none_ws")
    assert skip_res["skipped"] is True
    res = eco_audits.audit_quality_and_frontend_impl(ws, allowed_files="other/*.py", scan_prod_frontend=True)
    assert {"skipped": res["skipped"], "passed": res["passed"], "sd": res["semantic_drift_findings"], "low": res["low_findings"]} == {"skipped": False, "passed": False, "sd": 1, "low": 1}


def test_g5_auto_heal_slice_tokens_and_karpathy(tmp_path: Path) -> None:
    """Copre trim_code_slice_tokens, _find_innermost_function e KarpathySlicer."""
    empty_sl = heal_schemas.CodeSlice(start_line=1, end_line=1, target_line=1, content="")
    assert heal_ms.trim_code_slice_tokens(empty_sl, max_tokens=10)[1] == 0

    long_sl = heal_schemas.CodeSlice(start_line=1, end_line=1, target_line=1, content="one two three four five six")
    trimmed_long, tok_cnt = heal_ms.trim_code_slice_tokens(long_sl, max_tokens=3)
    assert tok_cnt == 3 and trimmed_long.content == "one two three"

    multi_sl = heal_schemas.CodeSlice(start_line=1, end_line=5, target_line=3, content="a b\nc d\ne f\ng h\ni j")
    trimmed_win, win_tok = heal_ms.trim_code_slice_tokens(multi_sl, max_tokens=6)
    assert {"start": trimmed_win.start_line, "end": trimmed_win.end_line, "tok": win_tok} == {"start": 2, "end": 4, "tok": 6}

    src = "def outer():\n    def inner():\n        return 1 / 0\n    return inner()\n"
    assert heal_ms._find_innermost_function(src, 3) == ("inner", 2, 3)
    assert heal_ms._find_innermost_function("def bad(:", 1) is None
    assert heal_ms.KarpathySlicer.slice_source("", 1).content == ""
    assert heal_ms.KarpathySlicer.slice_source(src, 3, window=1).function_name == "inner"
    assert heal_ms.KarpathySlicer.slice_file(tmp_path / "missing.py", 5).content == "<file not found>"


def test_g5_auto_heal_lazy_loaders_and_normalize(tmp_path: Path) -> None:
    """Copre classify_failure, normalize_test_command, DSPyTelemetryHook e lazy loader."""
    assert heal_ms.classify_failure("TimeoutExpired after 5s") == "TIMEOUT_ERROR"
    assert heal_ms.classify_failure("SyntaxError: bad") == "SYNTAX_ERROR"
    assert heal_ms.classify_failure("ModuleNotFoundError: x") == "IMPORT_ERROR"
    assert heal_ms.classify_failure("AssertionError: bad") == "ASSERTION_ERROR"
    assert heal_ms.classify_failure("RuntimeError", exit_code=1) == "RUNTIME_ERROR"
    assert heal_ms.classify_failure("ok", exit_code=0) == "NONE"
    assert "-m pytest tests/a.py" in str(heal_ms.normalize_test_command("pytest tests/a.py"))
    assert heal_ms.normalize_test_command(["pytest", "-q"])[1:] == ["-m", "pytest", "-q"]
    heal_ms._ensure_sbfl_bridge_loaded()
    heal_ms._ensure_rsi_loaded()
    heal_ms._ensure_ast_guard_loaded()
    hook = heal_ms.DSPyTelemetryHook(tmp_path / "dspy.jsonl")
    hook.record_run(heal_schemas.DSPyTelemetryRecord(run_id="S1", task_name="a.py", cycles_total=1, final_status="CONVERGED", cycles_telemetry=[]))
    assert (tmp_path / "dspy.jsonl").is_file()


def test_g5_auto_heal_cli_parser_and_collect(tmp_path: Path) -> None:
    """Copre _build_cli_parser, _collect_staged_py e _instantiate_pipeline in auto_heal_pipeline/cli.py."""
    parser = heal_cli._build_cli_parser()
    parsed = parser.parse_args(["--diagnose-slice", "--lane-id", "l1", "--json"])
    assert {"diag": parsed.diagnose_slice, "lane": parsed.lane_id, "json": parsed.json} == {"diag": True, "lane": "l1", "json": True}

    ws = tmp_path / "ws_hcli"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "lane_a" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "leg.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "lane_a" / "scripts" / "la.py").write_text("x = 2\n", encoding="utf-8")

    assert [p.name for p in heal_cli._collect_staged_py(ws)] == ["leg.py"]
    assert [p.name for p in heal_cli._collect_staged_py(ws, lane_id="lane_a")] == ["la.py"]
    assert heal_cli._collect_staged_py(tmp_path / "empty") == []

    class _DummyPipe:
        def __init__(self, cwd: Path, max_cycles: int, lane_id: str | None = None) -> None:
            self.cwd, self.max_cycles, self.lane_id = cwd, max_cycles, lane_id

    inst = heal_cli._instantiate_pipeline(_DummyPipe, argparse_ns := types.SimpleNamespace(cwd=str(ws), max_cycles=2, lane_id="lane_a", stage_dir=None))
    assert {"mc": inst.max_cycles, "lane": inst.lane_id} == {"mc": 2, "lane": "lane_a"}
    _ = argparse_ns


def test_g5_auto_heal_cli_diagnose_and_batch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Copre _emit_report, _emit_diagnose_report, _run_staging_batch e _run_diagnose_slice_cli."""
    rep_ok = heal_schemas.AutoHealSessionReport(success=True, cycles_used=1, max_cycles=3, initial_failed=1, final_failed=0, patch_note_line="fix", message="ok")
    rep_bad = heal_schemas.AutoHealSessionReport(success=False, cycles_used=2, max_cycles=3, initial_failed=1, final_failed=1, fault_location="a.py:1", error_type="Err", message="fail")
    assert heal_cli._emit_report(rep_ok, False) == 0
    assert heal_cli._emit_report(rep_bad, False) == 1
    assert heal_cli._emit_report(rep_ok, True) == 0

    diag_ok = heal_schemas.DiagnoseSliceReport(success=True, target_file="a.py", exit_code=0, tests_passed=1, tests_failed=0, failure_category="NONE", fault_location="a.py:1", ochiai_score=1.0, code_slice_tokens=10, message="ok")
    class _StubPipe:
        def run_pipeline(self, **_k: object) -> heal_schemas.AutoHealSessionReport:
            return rep_ok

        def diagnose_slice(self, **_k: object) -> heal_schemas.DiagnoseSliceReport:
            return diag_ok

    assert heal_cli._run_staging_batch(_StubPipe(), ["pytest"], [tmp_path / "a.py", tmp_path / "b.py"], True) == 0
    assert heal_cli._run_diagnose_staging_batch(_StubPipe(), ["pytest"], [tmp_path / "a.py", tmp_path / "b.py"], False) == 0
    assert heal_cli._run_diagnose_slice_cli(_StubPipe(), ["pytest"], "", tmp_path, True, True) == 1
    assert heal_cli._run_diagnose_slice_cli(_StubPipe(), ["pytest"], "a.py", tmp_path, False, False) == 0
    assert "ok" in capsys.readouterr().out


def test_g5_auto_heal_cli_main_stubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Copre main() di auto_heal_pipeline/cli.py senza sottoprocessi reali."""
    ws = tmp_path / "ws_hmain"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "t.py").write_text("x = 1\n", encoding="utf-8")

    class _StubPipe:
        def __init__(self, **_k: object) -> None:
            pass

        def run_pipeline(self, **_k: object) -> heal_schemas.AutoHealSessionReport:
            return heal_schemas.AutoHealSessionReport(success=True, cycles_used=0, max_cycles=3, initial_failed=0, final_failed=0, message="clean")

        def diagnose_slice(self, **_k: object) -> heal_schemas.DiagnoseSliceReport:
            return heal_schemas.DiagnoseSliceReport(success=True, target_file="t.py", exit_code=0, tests_passed=1, tests_failed=0, failure_category="NONE", message="ok")

    monkeypatch.setattr(heal_runner, "AutoHealPipeline", _StubPipe)
    monkeypatch.setattr(sys, "argv", ["auto_heal_pipeline.py", "--cwd", str(ws), "--diagnose-slice", "--json"])
    assert heal_cli.main() == 0
    monkeypatch.setattr(sys, "argv", ["auto_heal_pipeline.py", "--cwd", str(tmp_path / "empty_ws"), "--fail-on-empty-staging", "--json"])
    assert heal_cli.main() == 1
    monkeypatch.setattr(sys, "argv", ["auto_heal_pipeline.py", "--cwd", str(ws), "--json"])
    assert heal_cli.main() == 0
    assert "clean" in capsys.readouterr().out


def test_g5_auto_heal_runner_diagnose_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre AutoHealPipeline in-process: initial green, partial progress e helper."""
    ws = tmp_path / "ws_hrun"
    (ws / "scripts").mkdir(parents=True)
    tgt = ws / "scripts" / "m.py"
    tgt.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    pipe = heal_runner.AutoHealPipeline(cwd=ws, max_cycles=3)

    ok_sum = sbfl_models.PytestRunSummary(total_tests=2, passed_count=2, failed_count=0, error_count=0, exit_code=0, duration_sec=0.01)
    monkeypatch.setattr(pipe.bridge, "run_and_diagnose", lambda **_k: (ok_sum, None))
    rep_green = pipe.run_pipeline(["pytest", "tests/t.py"], "scripts/m.py")
    diag_ok = pipe.diagnose_slice(["pytest", "tests/t.py"], "scripts/m.py")
    assert {"green": rep_green.success, "diag": diag_ok.success} == {"green": True, "diag": True}
    assert heal_runner._is_partial_progress_accepted(True, FitnessVerdict.IMPROVED, 1, False) is True
    assert heal_runner._cycle_converged_ok(True, FitnessVerdict.REFACTOR_EQUIVALENT, 0, 0, True) is True


def test_g5_ntt_constants_clean_and_extract(tmp_path: Path) -> None:
    """Copre helper pure-stdlib di nk_transcript_tools/constants.py."""
    assert ntt_const.clean_tool_path('"a/b.py"') == "a/b.py"
    assert ntt_const.clean_tool_str("'hello \"x\"'") == 'hello "x"'
    assert ntt_const.extract_tool_name({"toolName": "read_file"}) == "read_file"
    assert ntt_const.extract_tool_args({"arguments": '{"Path": "a.py"}'}) == {"Path": "a.py"}
    assert ntt_const._extract_call_id({"tool_result": {"call_id": "c9"}}) == "c9"
    assert ntt_const._extract_call_id({"tool_results": [{"id": "c10"}]}) == "c10"
    pending = [{"id": "a"}, {"id": "b"}]
    assert ntt_const._pop_correlated_tool_call(pending, {"call_id": "b"})["id"] == "b"
    assert ntt_const._pop_correlated_tool_call(pending, {})["id"] == "a"
    _ = tmp_path


def test_g5_ntt_constants_classify_and_exit() -> None:
    """Copre classify_transcript_record, is_read_file_output e extract_command_exit_code."""
    assert ntt_const.classify_transcript_record({"type": "USER_INPUT"}) == "USER"
    assert ntt_const.classify_transcript_record({"source": "SYSTEM"}) == "SYSTEM"
    assert ntt_const.classify_transcript_record({"source": "MODEL", "content": "Showing lines 1-5 of 5\nok"}) == "TOOL"
    assert ntt_const.classify_transcript_record({"output": "ok"}) == "TOOL"
    assert ntt_const.classify_transcript_record({"source": "MODEL", "content": "hi"}) == "MODEL"
    assert ntt_const.is_read_file_output("File Path: `file:///x`") is True
    assert ntt_const.extract_command_exit_code("Command exited with code 2.", correlated_tool="run_command") == 2
    assert ntt_const.extract_command_exit_code("Command exited with code 0.", correlated_tool="read_file") is None
    assert "PASS" not in ntt_const._strip_claim_code_spans("ok `1/1 PASS` ```\n0 failures\n```")
    assert len(ntt_const._get_runtime_temp_markers()) >= 1


def test_g5_ntt_locate_and_compliance_targets() -> None:
    """Copre _is_unstage_file_write_target, _is_unstage_external_cmd_write e burst/blind-read."""
    markers = (".staging/", "nk_genome/")
    assert ntt_comp._is_unstage_file_write_target("nk proget/online/app.py", markers) is True
    assert ntt_comp._is_unstage_file_write_target(".staging/lanes/x/a.py", markers) is False
    assert ntt_comp._is_unstage_file_write_target("scripts/a.py", markers) is True
    assert ntt_comp._is_unstage_external_cmd_write("git push nk proget/online") is True
    assert ntt_comp._is_unstage_external_cmd_write("pytest 'nk proget/online'") is False
    assert ntt_comp._is_unstage_external_cmd_write("copy-item a 'nk proget/locale/app/x.py'") is True
    assert ntt_comp._is_unstage_external_cmd_write("copy-item a 'nk proget/locale/app/.staging/x.py'") is False
    b_err, w_burst = ntt_comp._inspect_record_blind_reads_and_bursts(
        {"status": "ERROR", "output": "File not found"},
        [{"name": "read_file"}] + [{"name": "write_file"}] * 4,
    )
    assert (b_err, w_burst) == (1, 1)


def test_g5_ntt_locate_and_compliance_analyze(tmp_path: Path) -> None:
    """Copre analyze_compliance su polling, silent L0, oversized swarm e blind reads."""
    assert ntt_comp.analyze_compliance(tmp_path / "missing.jsonl")["passed"] is False
    tr = tmp_path / "comp.jsonl"
    long_sent = " ".join(["parola"] * 22) + "."
    rows = [
        {"source": "USER", "content": "start"},
        {"source": "MODEL", "content": "", "tool_calls": [{"name": "ask_question", "arguments": {}}, {"name": "manage_task", "arguments": {"Action": "status"}}]},
        {"source": "MODEL", "content": "Livello 0 specchio", "tool_calls": [{"name": "manage_task", "arguments": {"Action": "status"}}, {"name": "send_message", "arguments": {"Message": "x" * 1900}}]},
        {"source": "MODEL", "tool_calls": [{"name": "read_file", "id": "r1", "arguments": {"Path": "missing.py"}}, {"name": "write_file", "arguments": {"TargetFile": "NK Proget/Online/x.py"}}]},
        {"source": "TOOL", "call_id": "r1", "status": "ERROR", "content": "No such file or directory"},
        {"source": "MODEL", "content": long_sent, "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "python scripts/win32_2pc_engine.py"}}]},
    ]
    tr.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    res = ntt_comp.analyze_compliance(tr)
    assert {"passed": res["passed"], "poll": res["polling_list_calls"], "swarm": res["oversized_swarm_messages"], "silent": res["silent_l0_ask_question_calls"], "blind": res["blind_read_errors"], "long": res["unverified_final_sentences_over_20_words"]} == {"passed": False, "poll": 1, "swarm": 1, "silent": 1, "blind": 1, "long": 1}


def test_g5_ntt_oracle_and_grounding_hash_and_conflict(tmp_path: Path) -> None:
    """Copre _hash_target_files (Hub layout), handle_oracle_lock e handle_report_conflict."""
    ws = tmp_path / "ws_ora"
    for d in ("tests", "scripts", ".agents", "nk_genome/modules", "nk_tracking/benchmark_suite"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    (ws / "tests" / "test_a.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "scripts" / "s.py").write_text("y = 2\n", encoding="utf-8")
    (ws / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws / "nk_tracking" / "benchmark_suite" / "b.json").write_text("{}", encoding="utf-8")
    (ws / "nk_genome" / "modules" / "m.md").write_text("# M\n", encoding="utf-8")
    hmap = ntt_ora._hash_target_files(ws / "tests")
    assert {"../scripts/s.py", "../pytest.ini", "../nk_tracking/benchmark_suite/b.json", "../nk_genome/modules/m.md"}.issubset(hmap.keys())
    assert ntt_ora.handle_oracle_lock("create", tmp_path / "absent", tmp_path / "lk.json")[1] == 1
    c_leg, rc1 = ntt_ora.handle_report_conflict(ws, "t1", "t2", "reason")
    c_lane, rc2 = ntt_ora.handle_report_conflict(ws, "t1", "t2", lane_id="lane_g5")
    assert {"rc1": rc1, "rc2": rc2, "lane": c_lane["lane_id"], "st": c_leg["status"]} == {"rc1": 0, "rc2": 0, "lane": "lane_g5", "st": "HALT_EPISTEMIC_CONFLICT"}


def test_g5_ntt_oracle_and_grounding_negation_and_table(tmp_path: Path) -> None:
    """Copre verify_report_grounding con tabelle, negazioni esplicite e denylist."""
    ws = tmp_path / "ws_gr"
    (ws / ".staging" / "lanes" / "l_gr" / "scripts").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "scripts" / "real_s.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l_gr" / "scripts" / "lane_s.py").write_text("y = 1\n", encoding="utf-8")
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text('{"scripts_index": {"scripts/real_s.py": {}}}', encoding="utf-8")
    rep = tmp_path / "rep.md"
    rep.write_text(
        "IB-20261128-ABCDEF\n"
        "| 1 | `scripts/real_s.py` |\n"
        "| 2 | `scripts/lane_s.py` |\n"
        "Lo script inesistente `scripts/fake_negated.py` e vietato.\n",
        encoding="utf-8",
    )
    res = ntt_ora.verify_report_grounding(rep, manifest_path=ws / "nk_genome" / "nk_registry_manifest.json", lane_id="l_gr")
    assert {"passed": res["passed"], "hal": res["hallucinated_scripts"]} == {"passed": True, "hal": []}


def test_g5_ntt_prompt_and_ste100_lint() -> None:
    """Copre verify_ste100_compliance, lint_prompt_text e lint_ears_requirements."""
    md = "---\ntitle: test\n---\n<yaml_metadata_card>\na: 1\n</yaml_metadata_card>\n<!-- comment -->\n```py\nvery long code line ignored\n```\n| Col | Desc |\n| --- | --- |\n| a | Testo — vietato. |\n"
    ste = ntt_ste.verify_ste100_compliance(md)
    assert ste["passed"] is False and any("trattino" in v for v in ste["violations"])
    ears_ok = ntt_ste.lint_ears_requirements("R1: QUANDO avviato IL SISTEMA DEVE rispondere.")
    ears_bad = ntt_ste.lint_ears_requirements("R1: Testo senza keyword.")
    ears_empty = ntt_ste.lint_ears_requirements("# Solo titolo\n")
    assert {"ok": ears_ok["passed"], "bad": ears_bad["status"], "emp": ears_empty["violations"][0]["id"]} == {"ok": True, "bad": "ADVISORY", "emp": "EARS-EMPTY"}
    _, rc_ap = ntt_ste.lint_prompt_text("!diretto " + ("x " * 900))
    assert rc_ap == 1


def test_g5_ntt_cli_subcommands_stubbed(tmp_path: Path) -> None:
    """Copre sotto-comandi CLI lint-ste100, lint-ears, compliance e locate di nk_transcript_tools."""
    md = tmp_path / "ok.md"
    md.write_text("Frase tecnica breve.\n", encoding="utf-8")
    ears_f = tmp_path / "req.md"
    ears_f.write_text("R1: IL SISTEMA DEVE validare.\n", encoding="utf-8")
    tr = tmp_path / "tr.jsonl"
    tr.write_text(json.dumps({"source": "MODEL", "content": "Ok."}) + "\n", encoding="utf-8")
    rc1, _, _ = call_script_main_captured(_ntt_mod, ["lint-ste100", "--file", str(md), "--json"])
    rc2, _, _ = call_script_main_captured(_ntt_mod, ["lint-ears", "--file", str(ears_f), "--json"])
    rc3, _, _ = call_script_main_captured(_ntt_mod, ["compliance", "--transcript", str(tr), "--json"])
    rc4, _, _ = call_script_main_captured(_ntt_mod, ["report-conflict", "--root", str(tmp_path), "--test-a", "a", "--test-b", "b", "--lane-id", "g5_cli", "--json"])
    assert (rc1, rc2, rc3, rc4) == (0, 0, 0, 0)


def test_g5_sbfl_runner_cmd_helpers(tmp_path: Path) -> None:
    """Copre helper comando e riscrittura mirror in sbfl_pytest_bridge/runner_and_cli.py."""
    assert sbfl_cli._is_pytest_command("python -m pytest tests/a.py") is True
    assert sbfl_cli._is_pytest_command("echo hi") is False
    assert sbfl_cli._split_tokens_keep_quotes('pytest "a b.py" -q') == ["pytest", '"a b.py"', "-q"]
    assert sbfl_cli._strip_quiet_and_add_verbose("pytest -q tests/a.py") == "pytest tests/a.py -v"
    assert sbfl_cli._strip_quiet_and_add_verbose(["pytest", "-qq", "-v"]) == ["pytest", "-v"]
    assert "--basetemp=" in str(sbfl_cli._append_pytest_iso_flags("pytest", tmp_path / "bt"))
    assert "--basetemp=" in " ".join(sbfl_cli._append_pytest_iso_flags(["pytest"], tmp_path / "bt"))
    src, mir = tmp_path / "src", tmp_path / "mir"
    assert str(mir.as_posix()) in str(sbfl_cli._rewrite_cmd_for_mirror([str(src / "tests/t.py")], src, mir))
    assert sbfl_cli._normalize_mirror_output(f"{mir.as_posix()}/a.py:1", mir) == "a.py:1"


def test_g5_sbfl_runner_cli_matrix_and_hybrid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Copre _compute_matrix_payload, _run_matrix_cli, _emit_hybrid_matrix_cli e _emit_bridge_result."""
    src = tmp_path / "m.py"
    src.write_text("def f(x):\n    return 1 / x\n", encoding="utf-8")
    rec_f = tmp_path / "recs.json"
    rec_f.write_text(json.dumps([{"test_id": "t1", "passed": False, "executed_statements": ["m.py:2"]}]), encoding="utf-8")
    assert sbfl_cli._run_matrix_cli(str(rec_f)) == 0
    assert sbfl_cli._emit_hybrid_matrix_cli(str(rec_f), str(tmp_path)) == 0
    loc = sbfl_models.OchiaiBridgeLocation(file_path="m.py", line_number=2, suspiciousness=1.0, error_type="ZeroDivisionError", error_message="div", failing_line_content="return 1 / x")
    summary = sbfl_models.PytestRunSummary(total_tests=1, passed_count=0, failed_count=1, error_count=0, exit_code=1, duration_sec=0.1)
    assert sbfl_cli._emit_bridge_result(summary, loc, True) == 1
    assert sbfl_cli._emit_bridge_result(summary, loc, False) == 1
    assert sbfl_cli._emit_hybrid_bridge_result(summary, loc, types.SimpleNamespace(cwd=tmp_path, last_ranked_scores=[]), True) == 1
    assert "hybrid_slices" in capsys.readouterr().out


def test_g5_sbfl_runner_dispatch_and_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Copre _instantiate_sbfl_bridge, _dispatch_cli_args e main() di sbfl_pytest_bridge."""
    summary = sbfl_models.PytestRunSummary(total_tests=1, passed_count=1, failed_count=0, error_count=0, exit_code=0, duration_sec=0.05)

    class _StubBridge:
        def __init__(self, cwd: Path | None = None, lane_id: str | None = None) -> None:
            self.cwd, self.lane_id, self.last_ranked_scores = cwd, lane_id, []

        def run_and_diagnose(self, **_k: object) -> tuple[sbfl_models.PytestRunSummary, None]:
            return summary, None

    monkeypatch.setattr(sbfl_bridge, "SBFLPytestBridge", _StubBridge)
    rc_mat = sbfl_cli.main(["--hybrid-fl", "--cwd", str(tmp_path), "--json"])
    rc_br = sbfl_cli.main(["--test-cmd", "pytest tests/t.py", "--cwd", str(tmp_path), "--lane-id", "l_sb", "--hybrid-fl", "--json"])
    assert (rc_mat, rc_br) == (0, 0)
    assert "PASSED" in capsys.readouterr().out


def test_g5_sbfl_frame_extractor_lookup_and_hints() -> None:
    """Copre _lookup_passed_line_count, _matches_target_hint, _classify_pytest_line e _extract_error_header."""
    plc = {("pkg/Mod.py", 10): 2, ("other.py", 5): 3}
    assert sbfl_frame._lookup_passed_line_count(plc, "pkg\\mod.py", 10) == 2
    assert sbfl_frame._lookup_passed_line_count(plc, "sub/other.py", 5) == 3
    assert sbfl_frame._matches_target_hint("sub/Mod.py", "mod.py") is True
    assert sbfl_frame._matches_target_hint("tests/test_a.py", None) is False
    passed, failed = [], []
    for ln in ("a.py::t1 PASSED", "a.py::t2 FAILED", "a.py::t3 ERROR"):
        sbfl_frame._classify_pytest_line(ln, passed, failed)
    assert (passed, failed) == (["a.py::t1"], ["a.py::t2", "a.py::t3"])
    assert sbfl_frame._extract_error_header(["E   boom"]) == ("AssertionError", "boom")
    assert sbfl_frame._extract_error_header(["no err"]) == ("TestFailure", "Test failed")
    assert sbfl_frame._is_frame_boundary("___ test_x ___") is True


def test_g5_sbfl_frame_extractor_traceback_and_slices(tmp_path: Path) -> None:
    """Copre _parse_traceback_diagnostics, _lookup_frame_code e build_hybrid_fl_slices."""
    src_f = tmp_path / "very_long_directory_name_exceeding_36_chars" / "mod.py"
    src_f.parent.mkdir(parents=True)
    src_f.write_text("def fn(x):\n    y = x + 1\n    return y / 0\n", encoding="utf-8")
    tb_lines = [
        f"{src_f}:3: ZeroDivisionError",
        ">   return y / 0",
        "___ next ___",
        ">   pending_code()",
        f"{src_f}:2: ValueError",
        "E   ValueError: bad val",
    ]
    et, em, ordered, _, code_map = sbfl_frame._parse_traceback_diagnostics(tb_lines, "mod.py")
    assert {"et": et, "em": em, "cnt": len(ordered)} == {"et": "ValueError", "em": "bad val", "cnt": 2}
    assert sbfl_frame._lookup_frame_code(code_map, "mod.py", 3) == "return y / 0"
    assert sbfl_frame._read_source_line(None, src_f.parent, "mod.py", 2) == "y = x + 1"
    slices = sbfl_frame.build_hybrid_fl_slices([(str(src_f), 3, 1.0), ("missing.py", 9, 0.5)], [tmp_path], max_blocks=3, max_tokens=20)
    assert len(slices) == 2 and slices[0]["loc"].startswith("mod.py:")


def test_g5_sbfl_models_monitoring_and_compact(monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre is_monitoring_conflict_active, collect_statements_with_monitoring e _trim_compact_payload_if_needed."""
    class _FakeMon:
        DISABLE = object()
        events = types.SimpleNamespace(LINE=1)

        def __init__(self) -> None:
            self.cb = None

        def get_tool(self, _tid: int) -> None:
            return None

        def use_tool_id(self, _tid: int, _n: str) -> None:
            return None

        def register_callback(self, _tid: int, _ev: object, cb: object) -> None:
            self.cb = cb

        def set_events(self, _tid: int, _ev: object) -> None:
            return None

        def free_tool_id(self, _tid: int) -> None:
            return None

    fake_sys = types.SimpleNamespace(gettrace=lambda: None, modules={}, monitoring=_FakeMon())
    monkeypatch.setattr(_sbfl_mod, "sys", fake_sys)
    monkeypatch.delenv("COV_CORE_SOURCE", raising=False)
    ok_mon, stmts = sbfl_models.collect_statements_with_monitoring(lambda: fake_sys.monitoring.cb(types.SimpleNamespace(co_filename="a.py"), 5), target_filename_filter="a.py")
    assert ok_mon is True and "a.py:5" in stmts
    loc = sbfl_models.OchiaiBridgeLocation(file_path="very/long/path/to/file_name_extra.py", line_number=12, suspiciousness=0.9, error_type="AssertionError", error_message="M" * 200, failing_line_content="C" * 200)
    assert len(loc.render_payload_json()) < 320


def test_g5_sbfl_scoring_and_bridge_core(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre calculate_tarantula, calibrate_coincidental_correctness e SBFLPytestBridge stubbed."""
    spec = scoring_helpers.SpectrumCounts(n_ef=2, n_ep=1, n_nf=1, n_np=2)
    assert 0.0 <= scoring_helpers.calculate_tarantula(spec) <= 1.0
    assert 0.0 <= scoring_helpers.calibrate_coincidental_correctness(spec, 0.2) <= 1.0

    br = sbfl_bridge.SBFLPytestBridge(cwd=tmp_path)
    monkeypatch.setattr(sbfl_bridge, "safe_subprocess_run", lambda *_a, **_k: (1, "test_a.py::test_x FAILED\nE   AssertionError: bad\n", ""))
    summary, loc = br.run_and_diagnose("pytest tests/test_a.py", collect_pass_coverage=False)
    assert {"rc": summary.exit_code, "fail": summary.failed_count, "err": loc.error_type} == {"rc": 1, "fail": 1, "err": "AssertionError"}


def test_g5_report_sanitizers_mutation_and_sast(tmp_path: Path) -> None:
    """Copre audit_mutation_report_payload e audit_sast_report_payload su tutti i rami errore."""
    bad_f = tmp_path / "bad.json"
    bad_f.write_text("{", encoding="utf-8")
    assert report_sanitizers.audit_mutation_report_payload(tmp_path / "miss.json")["passed"] is False
    assert report_sanitizers.audit_mutation_report_payload(bad_f)["passed"] is False
    assert report_sanitizers.audit_mutation_report_payload(["list"])["passed"] is False
    assert report_sanitizers.audit_mutation_report_payload({"budget_exhausted": True})["passed"] is False
    assert report_sanitizers.audit_mutation_report_payload({"dry_run": True})["passed"] is False
    assert report_sanitizers.audit_mutation_report_payload({"status": "FAIL"})["passed"] is False
    assert report_sanitizers.audit_mutation_report_payload({"status": "PASS", "min_kill_rate": float("nan")})["passed"] is False
    assert report_sanitizers.audit_mutation_report_payload({"status": "PASS", "kill_rate": 0.9, "mutants_total": 10, "mutants_killed": 5})["passed"] is False
    assert report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": True})["passed"] is False
    assert report_sanitizers.audit_sast_report_payload({"status": "PASS", "violations": ["v1"]})["sast_critical"] == 1
    assert report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": 0, "sast_taint": 2})["passed"] is False


def test_g5_report_sanitizers_coverage_and_dast(tmp_path: Path) -> None:
    """Copre audit_coverage_report_payload, audit_dast_report_payload e injected_check_passed_ext."""
    _ = tmp_path
    assert report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 101.0})["passed"] is False
    assert report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 80.0})["passed"] is False
    assert report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 80.0, "combined_coverage_pct": 85.0, "passed": False})["passed"] is False
    assert report_sanitizers.audit_dast_report_payload({"status": "FAIL"})["passed"] is False
    assert report_sanitizers.audit_dast_report_payload({"status": "PASS", "holdout_verification": {"passed": False}})["passed"] is False
    assert report_sanitizers.audit_dast_report_payload({"status": "PASS", "holdout_passed": False})["passed"] is False
    assert report_sanitizers.injected_check_passed_ext((3, 0, 0, 0, 0), 3) == (True, 3)
    assert report_sanitizers.injected_check_passed_ext((2, 0, 0, 0, 0), 3) == (False, 3)


def test_g5_sast_scanner_md_links_and_scripts(tmp_path: Path) -> None:
    """Copre _strip_fenced_code, _check_markdown_links e _check_markdown_scripts."""
    ws = tmp_path / "ws_sast_md"
    (ws / "docs").mkdir(parents=True)
    (ws / "scripts").mkdir()
    (ws / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    md_f = ws / "docs" / "guide.md"
    content = "```md\n[ignored](no.md)\n```\n[good](../scripts/ok.py#L1) [mail](mailto:a@b) [glob](a/*.py)\nscripts/ok.py\nnon usare phantom.py\n"
    bl, ph = sast_scanner.audit_markdown_doc_references(md_f, content, ws, lambda r, rel: r / rel, check_scripts=True)
    assert (bl, ph) == ([], [])
    bl2, ph2 = sast_scanner.audit_markdown_doc_references(md_f, "[miss](bad.md \"t\")\nscripts/missing_y.py\nsafe_script.py\n", ws, lambda r, rel: r / rel, check_scripts=True)
    assert len(bl2) == 1 and len(ph2) >= 1


def test_g5_sast_scanner_overlay_and_tas_flags(tmp_path: Path) -> None:
    """Copre scan_sast_and_mojibake_impl, audit_tas_reports_impl e extract_script_supported_flags_impl."""
    ws = tmp_path / "ws_tas"
    (ws / ".staging" / "scripts" / "_internal" / "demo").mkdir(parents=True)
    (ws / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    bad_py = ws / ".staging" / "scripts" / "demo.py"
    bad_py.write_text("eval('1')\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "_internal" / "demo" / "sub.py").write_text("def p(ap):\n    ap.add_argument('--sub-flag')\n", encoding="utf-8")
    tas_f = ws / "nk_tracking" / "reports_and_briefs" / "tas_certification_report_v1.md"
    tas_f.write_text("Verifica: `scripts/non_existent_tas_ghost.py`.\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    s_res = sast_scanner.scan_sast_and_mojibake_impl(eng, ws)
    viols: list[str] = []
    hal_cnt, tas_res = sast_scanner.audit_tas_reports_impl(eng, ws, [], viols)
    flags = sast_scanner.extract_script_supported_flags_impl(bad_py, staging_dir=ws / ".staging")
    assert {"sast_ok": s_res["passed"], "hal": hal_cnt, "tas_ok": tas_res["passed"], "sub_flag": "--sub-flag" in flags} == {"sast_ok": False, "hal": 1, "tas_ok": False, "sub_flag": True}


def test_g5_vibe_report_helpers_collect_and_mirror(tmp_path: Path) -> None:
    """Copre _resolve_benchmark_suite_path, _collect_pytest_targets e _map_mirror_target."""
    ws = tmp_path / "ws_vrh"
    (ws / "tests").mkdir(parents=True)
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / "tests" / "test_prod.py").write_text("def test_p():\n    assert 1 == 1\n", encoding="utf-8")
    (ws / "tests" / "test_del.py").write_text("def test_d():\n    assert 1 == 1\n", encoding="utf-8")
    (ws / ".staging" / "tests" / "test_stg.py").write_text("def test_s():\n    assert 1 == 1\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["tests/test_del.py"]), encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    suite_p = vibe_report_helpers._resolve_benchmark_suite_path(ws, eng, "tests")
    tgts = vibe_report_helpers._collect_pytest_targets(suite_p, ws)
    mir = tmp_path / "mir"
    assert len(tgts) == 2 and str(mir) in vibe_report_helpers._map_mirror_target(str(ws / ".staging" / "tests" / "test_stg.py"), ws, mir)
    assert vibe_report_helpers._normalize_mirror_rel_targets(mir, [str(mir / "tests" / "a.py")]) == ["tests/a.py"]
    assert vibe_report_helpers._build_rsi_pytest_env()["PYTHONDONTWRITEBYTECODE"] == "1"


def test_g5_vibe_report_helpers_exec_and_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre run_benchmark_suite_impl (temp ws stubbed subprocess) e strict fallback."""
    ws = tmp_path / "ws_vrun"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_ok.py").write_text("def test_o():\n    assert 1 == 1\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    miss = vibe_report_helpers.run_benchmark_suite_impl(eng, "no_suite", root_dir=ws)
    assert miss["executed"] is False
    monkeypatch.setattr(vibe_report_helpers, "_pick_subprocess_mod", lambda: types.SimpleNamespace(run=lambda *_a, **_k: subprocess.CompletedProcess([], 0, "2 passed in 0.1s", ""), DEVNULL=-3))
    ok_r = vibe_report_helpers.run_benchmark_suite_impl(eng, "tests", root_dir=ws)
    assert {"exec": ok_r["executed"], "ok": ok_r["passed"], "tot": ok_r["tests_total"]} == {"exec": True, "ok": True, "tot": 2}
    unm, checks, viols = [], {}, []
    vibe_report_helpers.evaluate_benchmark_suite_gate(eng, ws, None, None, False, False, [], unm, checks, viols)
    assert "benchmark_suite" in unm


def test_g5_gt14_probes_ast_and_dast(tmp_path: Path) -> None:
    """Copre _collect_ast_guard_targets, _run_ast_guard_probe e _run_dast_probe."""
    ws = tmp_path / "ws_gp"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "bad.py").write_text("eval('1')\n", encoding="utf-8")
    targets, scope = gt14_probes._collect_ast_guard_targets(ws, ws / ".staging")
    assert scope == "staging" and len(targets) == 1
    ast_res = gt14_probes._run_ast_guard_probe(ws, ws / ".staging", gt14_probes._load_probe_module)
    assert ast_res["passed"] is False and ast_res["sast_critical"] >= 1
    dast_err, d_rep = gt14_probes._run_dast_probe(ws, ws / ".staging", True, lambda *_a, **_k: types.SimpleNamespace(run_staging_shadow_verification=lambda **_kw: (_ for _ in ()).throw(RuntimeError("boom"))))
    assert dast_err["passed"] is False and d_rep is None


def test_g5_gt14_probes_qbm_and_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre _run_quality_baseline_probe, _measure_strict_bundle_test_report e emit_gt14_bundle_impl."""
    ws = tmp_path / "ws_bundle"
    (ws / "nk_tracking").mkdir(parents=True)
    eng = RSIConvergenceEngine(workspace_root=ws)
    miss_qbm = gt14_probes._run_quality_baseline_probe(ws, ws / ".staging", {}, None, gt14_probes._load_probe_module)
    assert miss_qbm["status"] == "MISSING"
    monkeypatch.setattr(gt14_probes, "_run_ast_guard_probe", lambda *_a, **_k: {"passed": True, "skipped": True})
    monkeypatch.setattr(gt14_probes, "_run_dast_probe", lambda *_a, **_k: ({"passed": True, "skipped": True}, None))
    monkeypatch.setattr(gt14_probes, "_invoke_rsi_verify_for_bundle", lambda *_a, **_k: {"passed": True, "delta_k": 0, "fitness_q": 100.0, "checks": {}})
    monkeypatch.setattr(gt14_probes, "_run_quality_baseline_probe", lambda *_a, **_k: {"passed": True})
    out_f = tmp_path / "gt14_out.json"
    b_res = gt14_probes.emit_gt14_bundle_impl(eng, workspace_root=ws, output_path=out_f)
    assert "probes" in b_res and out_f.is_file()


def test_g5_ecosystem_gates_ext_taint_and_mock(tmp_path: Path) -> None:
    """Copre _collect_taint_aliases, _attr_call_taint, _count_import_mocks e scan_staging_ast_mock_and_taint_ext."""
    ws = tmp_path / "ws_taint"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "taint.py").write_text(
        "import os as o, subprocess as sp, pickle as pk\n"
        "o.system('id')\nsp.run('id', shell=True)\npk.loads(b'x')\ncur.execute(f'SELECT {x}')\n",
        encoding="utf-8",
    )
    (ws / ".staging" / "scripts" / "syn_err.py").write_text("def broken(:\n", encoding="utf-8")
    viols: list[str] = []
    res = ecosystem_gates_ext.scan_staging_ast_mock_and_taint_ext(ws, viols)
    assert {"passed": res["passed"], "taint": res["sast_taint"], "syn": res["syntax_errors"]} == {"passed": False, "taint": 4, "syn": 1}


def test_g5_ecosystem_gates_ext_dispatch_and_holdout(tmp_path: Path) -> None:
    """Copre record_dast_gate_result_ext, record_coverage_gate_result_ext e evaluate_holdout_gate_ext."""
    ws = tmp_path / "ws_egate"
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_tracking" / "canary_v1.json").write_text('{"tasks": []}', encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    measured, unmeasured, checks, viols = [], [], {}, []
    dh = ecosystem_gates_ext.record_dast_gate_result_ext({"status": "FAIL"}, measured, checks, viols)
    ch = ecosystem_gates_ext.record_coverage_gate_result_ext({"status": ""}, measured, unmeasured, checks, viols)
    fh = ecosystem_gates_ext.evaluate_holdout_gate_ext(eng, ws, True, {"f_holdout": 1}, checks, viols)
    assert {"dh": dh, "ch": ch, "fh": fh >= 1, "unm": "coverage_report" in unmeasured} == {"dh": 1, "ch": 1, "fh": True, "unm": True}


def test_g5_rsi_profiles_v2_gates_and_ste100() -> None:
    """Copre casi limite di RSIProfileRegistry e compute_fitness_v2."""
    assert rsi_profiles.RSIProfileRegistry.get("spec_rsi").profile_id == "P3"
    assert rsi_profiles.RSIProfileRegistry.get("p4").name == "ui_ux_rsi"
    assert rsi_profiles.RSIProfileRegistry.get("p6").name == "refactor_rsi"
    vec = RSIDefectVector(tests_passed=1, tests_total=1, medium_findings=2, low_findings=3)
    assert rsi_profiles.compute_delta(vec, profile="code_rsi") == 7
    r_high_err = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=1, tests_total=2, tests_failed=1), has_python_diff=True, k_mut_diff=0.5, c_branch_diff=0.5, mutants_total=2)
    assert r_high_err["g_hard"] == 0 and r_high_err["q_v2"] <= 49.9
    assert rsi_profiles.verify_ste100_compliance("Frase — inciso vietato.")["passed"] is False


def test_g5_rsi_engine_and_loop_cove(tmp_path: Path) -> None:
    """Copre run_convergence_loop su max_iterations/oscillation e verify_telemetry_chain vuota."""
    tgt = tmp_path / "f.py"
    tgt.write_text("x = 1\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    eng.snapshot_mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "sn", repo_root=tmp_path)
    assert eng.verify_telemetry_chain()[0] is True
    rep_max = eng.run_convergence_loop(lambda _k: RSIDefectVector(tests_passed=1, tests_total=5, tests_failed=4), refine_fn=lambda k, _d: bool(tgt.write_text(f"x={k}\n")), target_files=[tgt], mode="mode_b", session_id="S-MAX")
    assert rep_max.converged is False and rep_max.iterations_used >= 1


def test_g5_rsi_benchmark_and_vibe(tmp_path: Path) -> None:
    """Copre verify_vibe_sprint_micro_rsi e run_vibe_check_impl su singolo file .py e .json."""
    py_f = tmp_path / "bad.py"
    py_f.write_text("eval('1')\n", encoding="utf-8")
    js_f = tmp_path / "bad.json"
    js_f.write_text("{", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    assert benchmark_and_vibe.run_vibe_check_impl(eng, py_f)["passed"] is False
    assert benchmark_and_vibe.run_vibe_check_impl(eng, js_f)["passed"] is False
    vibe_ok = eng.run_benchmark_suite(benchmark_suite="nonexistent_suite", root_dir=tmp_path)
    assert "status" in vibe_ok or vibe_ok.get("passed") is False


def test_g5_builder_mutant_gen_diffs_and_round_robin() -> None:
    """Copre casi limite di mutant_gen.py (cap=0, syntax error, nested classes, no diff)."""
    assert mutant_gen.has_executable_python_diff("def a(): pass", "def b(:") is True
    assert mutant_gen.has_executable_python_diff(None, '"""doc"""\n') is False
    assert mutant_gen.find_touched_functions("x = 1", "def f(:") == set()
    assert mutant_gen.generate_differential_mutants("a.py", "x = 1", "x = 2", max_mutants=0) == []
    assert mutant_gen.generate_differential_mutants("a.py", "def f(): return 1", "def f(): return 1") == []
    assert mutant_gen.generate_audit_mutants("a.py", "def f(:", max_audit_mutants=4) == []
    cls_src = "class Box:\n    def check(self, x: int) -> int:\n        if x > 0:\n            return x + 1\n        return x - 1\n"
    muts = mutant_gen.generate_differential_mutants("b.py", "", cls_src, max_mutants=8)
    assert any(m.function_name == "Box.check" for m in muts)


def test_g5_builder_operators_all_families() -> None:
    """Copre tutte le 8 famiglie di mutazione e guardie Path/AnnAssign in operators.py."""
    src = (
        "def work(x: int, p_dir) -> int:\n"
        "    ann: int = 1\n"
        "    if not (x > 0 and x < 10):\n"
        "        x += 1\n"
        "        return x + 2\n"
        "    for i in range(3):\n"
        "        pass\n"
        "    return 0\n"
    )
    tree = ast.parse(src)
    fn = tree.body[0]
    assert mut_ops.is_ignored_scope_node(fn) is True
    assert len(mut_ops.iter_owned_children(fn.body[0])) == 2  # type: ignore[attr-defined]
    path_bin = ast.parse("root_dir / 'sub'", mode="eval").body
    assert mut_ops.is_path_div_binop(path_bin) is True  # type: ignore[arg-type]
    assert mut_ops.match_operator_for_node(path_bin, None) is None
    assert mut_ops.apply_node_mutation(ast.parse("1", mode="eval").body, "UnknownOp") == "1"


def test_g5_builder_hotspot_and_audit_mode(tmp_path: Path) -> None:
    """Copre hotspot_audit.py e audit_mode.py (file mancante, syntax error, budget 0)."""
    ws = tmp_path / "ws_aud"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "bad_syn.py").write_text("def broken(:\n", encoding="utf-8")
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "ok.py").write_text("def hot(x: int) -> int:\n    if x > 0 and x < 9:\n        return x + 1\n    return 0\n", encoding="utf-8")
    (ws / "scripts" / "ok.py").write_text("def hot(x: int) -> int:\n    if x > 0 and x < 9:\n        return x + 1\n    return 0\n", encoding="utf-8")
    rep_miss = audit_mode.run_full_module_audit(ws, "scripts/missing.py", ["tests/t.py"])
    rep_syn = audit_mode.run_full_module_audit(ws, "scripts/bad_syn.py", ["tests/t.py"])
    rep_bud = audit_mode.run_full_module_audit(ws, "scripts/ok.py", ["tests/t.py"], total_budget_sec=0.0, run_pytest_fn=lambda *_a, **_k: (0, 0.01))
    assert {"miss": rep_miss.passed, "syn": rep_syn.passed, "bud_or_done": isinstance(rep_bud.budget_exhausted, bool)} == {"miss": False, "syn": False, "bud_or_done": True}


def test_g5_builder_value_matrix_set_cover(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre compute_marginal_values_and_dominated (sole_contract_tests) e base_fail in value_matrix."""
    km = {"m1": ["t1", "t2"], "m2": ["t1"]}
    dom = vm.compute_marginal_values_and_dominated(km, ["t1", "t2"], sole_contract_tests=["t2"])
    assert "t2" in dom["protected_nodeids"] and "t2" not in dom["dominated_nodeids"]
    ws = tmp_path / "ws_bf"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    monkeypatch.setattr(vm, "SharedBaseNVMeWorkerPool", _FakeKMPool)
    monkeypatch.setattr(vm, "_run_pytest_kill_matrix", lambda *_a, **_k: (1, ("tests/t.py::fail",), 0.01))
    res = vm.build_grid_kill_matrix(ws, "G5", ["scripts/a.py"], ["tests/t.py"])
    assert res["status"] == "FAIL" and res["baseline_passed"] is False


def test_g5_test_grid_gardener_and_cli(tmp_path: Path) -> None:
    """Copre test_grid_gardener.py in-process su workspace sintetico senza manifest."""
    with pytest.raises(FileNotFoundError):
        call_script_main_captured(_gard_mod, ["--audit-all-grids", "--workspace-root", str(tmp_path), "--json"])
