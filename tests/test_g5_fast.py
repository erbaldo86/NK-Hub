# -*- coding: utf-8 -*-
"""Test L1 veloci per Griglia G5 (C-051, C-052, C-053, C-054, C-055, C-057, C-059)."""

from __future__ import annotations

import ast
import concurrent.futures
import json
import math
import os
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

from _internal.builder_mutation_gate import hotspot_audit, mutant_gen, value_matrix as vm  # noqa: E402
from _internal.healing_snapshot_rollback.manager_and_cli import HealingSnapshotManager  # noqa: E402
from _internal.healing_snapshot_rollback.models_and_io import FitnessVerdict  # noqa: E402
from _internal.rsi_convergence_engine import benchmark_and_vibe, canary_holdout, gt14_probes, profiles as rsi_profiles, report_sanitizers, sast_scanner, vibe_report_helpers  # noqa: E402
from _internal.rsi_convergence_engine.constants import RSIDefectVector  # noqa: E402
from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine  # noqa: E402
from _internal.rsi_convergence_engine.loop_and_cove import check_hard_gate_regression_impl  # noqa: E402
from _internal.sbfl_pytest_bridge import scoring_helpers  # noqa: E402

_sbfl_mod = load_nk_script_module("sbfl_pytest_bridge")
_ntt_mod = load_nk_script_module("nk_transcript_tools")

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
