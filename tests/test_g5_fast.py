# -*- coding: utf-8 -*-
"""Test L1 veloci per Griglia G5 (C-051, C-052, C-053, C-054, C-055, C-057, C-059, C-088)."""

from __future__ import annotations

import ast
import concurrent.futures
import contextlib
import importlib
import json
import math
import os
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

from _internal.auto_heal_pipeline import cli as heal_cli, models_and_slice as heal_ms, rsi_bridge_helpers as heal_rsi, runner as heal_runner, schemas as heal_schemas  # noqa: E402
from _internal.builder_mutation_gate import audit_mode, hotspot_audit, mutant_gen, operators as mut_ops, target_prep, value_matrix as vm  # noqa: E402
from _internal.healing_snapshot_rollback.manager_and_cli import HealingSnapshotManager  # noqa: E402
from _internal.healing_snapshot_rollback.models_and_io import FitnessVerdict  # noqa: E402
from _internal.nk_transcript_tools import constants as ntt_const, locate_and_compliance as ntt_comp, locate_helper as ntt_loc, oracle_and_grounding as ntt_ora, prompt_and_ste100 as ntt_ste  # noqa: E402
from _internal.oracle_evaluator_l3 import evaluator_core as ora_core, gate_validators as ora_gv  # noqa: E402
from _internal.rsi_convergence_engine import benchmark_and_vibe, canary_holdout, constants as rsi_const, eco_audits, ecosystem_gates_ext, ecosystem_verify, ecosystem_verify_helpers as evh, engine as rsi_engine, gt14_probes, profiles as rsi_profiles, report_sanitizers, sast_scanner, vibe_report_helpers  # noqa: E402
from _internal.rsi_convergence_engine.constants import RSIDefectVector  # noqa: E402
from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine  # noqa: E402
from _internal.sbfl_pytest_bridge import bridge_core as sbfl_bridge, frame_extractor as sbfl_frame, matrix_engine as sbfl_mat, models as sbfl_models, runner_and_cli as sbfl_cli, scoring_helpers  # noqa: E402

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
    assert km_out == {"m1": ["t1"], "m2": [], "m3": []}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(vm, "_eval_mutant_in_pool", lambda _p, _r, m, _t, _to: (m.mutant_id, ("tests/t.py::ok",), 1))
        pair_s = [("scripts/m.py", m) for m in audit_muts[:2]]
        seq_ok, seq_ex = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=None), pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]
        assert (len(seq_ok), seq_ex) == (2, False)
        assert vm._run_mutants_in_pool(types.SimpleNamespace(_executor=None), pair_s, ["t"], 5.0, 1.0, time.perf_counter() - 5.0) == ({}, True)  # type: ignore[arg-type]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            par_ok, par_ex = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=ex), pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]
            assert (list(par_ok.keys()), par_ex) == ([f"{p}::{m.mutant_id}" for p, m in pair_s], False)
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
    """C-053: Copre branch di gt14_probes.py (_pick_probe_num/_has_cov_metrics/_pick_effective_dast_report) e canary_holdout.py."""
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
    assert gt14_probes._pick_probe_num({"duration_s": True}, {"duration_s": 1.5}, "duration_s") is None
    assert gt14_probes._pick_probe_num({}, {"duration_s": 1.5}, "duration_s") == 1.5
    assert gt14_probes._has_cov_metrics({"true_branch_coverage_pct": 80.0, "statement_coverage_pct": 90.0}) is True
    assert gt14_probes._has_cov_metrics(None) is False
    assert gt14_probes._pick_effective_dast_report(True, {"skipped": True, "passed": True}, None) is None
    assert gt14_probes._pick_effective_dast_report(True, {"skipped": False, "passed": True}, None) == {"skipped": False, "passed": True}


def test_c053_vibe_report_helpers_and_benchmark_vibe(tmp_path: Path) -> None:
    """C-053: Copre branch di vibe_report_helpers.py (incluso strict injected) e benchmark_and_vibe.py."""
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

    unm2, checks2, viols2 = [], {}, []
    res_strict = vibe_report_helpers._eval_injected_or_block_strict({"tests_passed": 1}, True, False, [], unm2, checks2, viols2)
    chk_inj = vibe_report_helpers._build_injected_check({"tests_total": 2, "duration_s": 0.5}, (2, 0, 0, 0, 0))
    assert res_strict == (1, 0, 0)
    assert "benchmark_suite" in unm2
    assert chk_inj["passed"] is True
    assert chk_inj["duration_s"] == 0.5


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
    """[C-053] Verifica collect_lane_script_dirs e fallback/check in load_indexer_cls_from_dirs."""
    from _internal.rsi_convergence_engine.lane_audit_helpers import collect_lane_script_dirs, load_indexer_cls_from_dirs

    repo = tmp_path / "repo_d5"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "lane_x" / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    custom_stg = tmp_path / "custom_stg"
    (custom_stg / "scripts").mkdir(parents=True)

    dirs_lane = collect_lane_script_dirs(repo, repo / "scripts", repo, lane_id="lane_x")
    dirs_stg = collect_lane_script_dirs(repo, repo / "scripts", repo, staging_dir=custom_stg)
    dirs_legacy = collect_lane_script_dirs(repo, repo / "scripts", repo)
    assert (
        (repo / ".staging" / "scripts") not in dirs_lane,
        dirs_lane[0] == (repo / ".staging" / "lanes" / "lane_x" / "scripts").resolve(),
        (repo / "scripts") in dirs_lane,
        (repo / ".staging" / "scripts") not in dirs_stg,
        dirs_stg[0] == (custom_stg.resolve() / "scripts"),
        (repo / ".staging" / "scripts") in dirs_legacy,
    ) == (True, True, True, True, True, True)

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
    assert (cls_ok is not None, cls_ok.verify_gt14_crit01_governance(), cls_none is None) == (True, True, True)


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
    """C-055: Verifica estrazione JUnit XXE/killer e no-vacuous-pass build_grid_kill_matrix."""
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
        km_fail = vm.build_grid_kill_matrix(ws, "G5", ["scripts/real_m.py"], ["tests/test_m.py"], per_mutant_timeout=10.0, total_budget_sec=0.0)
        assert {"st": km_unm["status"], "kr": km_unm["kill_rate"], "tot": km_unm["mutants_total"]} == {"st": "UNMEASURED", "kr": 0.0, "tot": 0}
        assert {"st": km_fail["status"], "kr": km_fail["kill_rate"], "ex": km_fail["budget_exhausted"]} == {"st": "FAIL", "kr": 0.0, "ex": True}
        assert (vm._resolve_kill_matrix_status(False, 2, 2), vm._resolve_kill_matrix_status(False, 2, 1), vm._resolve_kill_matrix_status(False, 1, 0), vm._resolve_kill_matrix_status(True, 2, 2)) == ("PASS", "FAIL", "FAIL", "FAIL")


def test_w2_ecosystem_verify_requires_qv2_100_and_exposes_has_python_diff(tmp_path: Path) -> None:
    """C-053: Verifica q_v2>=100.0 per CONVERGED_OPTIMAL e propagazione has_python_diff."""
    from _internal.rsi_convergence_engine.constants import RSIIterationRecord
    from _internal.rsi_convergence_engine.ecosystem_gates_ext import finalize_ecosystem_verify_ext

    hyg_ok = {"workspace_clean_hygiene": {"passed": True}}
    q_low = {"g_hard": 1, "q_v2": 99.9, "delta_hard": 0, "gaming_penalty": 0, "certification_tier": "CERTIFIED_PASS", "sort_key": [1, 0, 99.9], "has_python_diff": True}
    q_top = {**q_low, "q_v2": 100.0, "sort_key": [1, 0, 100.0]}
    assert ecosystem_verify._resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg_ok, q_low) == ("REFINING", False)
    assert ecosystem_verify._resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg_ok, q_top) == ("CONVERGED_OPTIMAL", True)

    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    out = finalize_ecosystem_verify_ext(eng, tmp_path, "code_rsi", RSIDefectVector(), 0, 100.0, "a" * 64, q_top, "CONVERGED_OPTIMAL", True, False, [], [], {}, [], [], RSIIterationRecord, 1)
    assert out["has_python_diff"] is True


def test_w2_ecosystem_gates_mock_taint_and_diff_cov(tmp_path: Path) -> None:
    """C-053: Verifica detection mock/taint AST, diff_branch_coverage_pct e sanitizzatori."""
    from _internal.rsi_convergence_engine import ecosystem_gates_helpers as egh
    from _internal.rsi_convergence_engine.ecosystem_gates_ext import _count_import_mocks, _scan_py_ast_for_mock_and_taint, extract_bench_signals_ext, scan_staging_ast_mock_and_taint_ext

    c1 = extract_bench_signals_ext({"diff_branch_coverage_pct": 88.0, "true_branch_coverage_pct": 60.0})[0]
    c2 = extract_bench_signals_ext({"true_branch_coverage_pct": 60.0}, {"passed": True, "diff_branch_coverage_pct": 91.0, "true_branch_coverage_pct": 60.0})[0]
    c3 = extract_bench_signals_ext({}, {"passed": False, "diff_branch_coverage_pct": 91.0})[0]
    cov_nan = report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 75.0, "statement_coverage_pct": 80.0, "diff_branch_coverage_pct": float("nan")})
    cov_ok = report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 75.0, "statement_coverage_pct": 80.0, "diff_branch_coverage_pct": 88.5})
    src_alias = (
        "import builtins as b\nfrom os import popen\nfrom subprocess import check_output\n"
        "from pickle import loads\nfrom builtins import eval as my_eval\n"
        "b.eval('1')\npopen('id')\ncheck_output('id', shell=True)\nloads(b'x')\n"
        "my_eval('2')\ncur.execute('SELECT {}'.format(u))\n"
    )
    ws = tmp_path / "ws_taint"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "taint.py").write_text("import os as o, subprocess as sp, pickle as pk\no.system('id')\nsp.run('id', shell=True)\npk.loads(b'x')\ncur.execute(f'SELECT {x}')\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "syn_err.py").write_text("def broken(:\n", encoding="utf-8")
    res = scan_staging_ast_mock_and_taint_ext(ws, [])
    pairs = (
        (_count_import_mocks(ast.parse("from unittest import mock").body[0]), 1),
        (_count_import_mocks(ast.parse("from unittest import TestCase").body[0]), 0),
        ((c1, c2, c3), (0.88, 0.91, None)),
        (report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "diff_branch_coverage_pct": 105.0})[0], False),
        (cov_nan["passed"], False),
        (cov_ok["passed"], True),
        (cov_ok["diff_branch_coverage_pct"], 88.5),
        (_scan_py_ast_for_mock_and_taint(ast.parse("import unittest\nunittest.mock.patch('x')"))[0] >= 1, True),
        (_scan_py_ast_for_mock_and_taint(ast.parse("import unittest as u\nu.mock.Mock()"))[0] >= 1, True),
        (_scan_py_ast_for_mock_and_taint(ast.parse("import unittest\nclass T(unittest.TestCase):\n    pass\n"))[0], 0),
        (_scan_py_ast_for_mock_and_taint(ast.parse("obj.patch('x')\n"))[0], 0),
        (_scan_py_ast_for_mock_and_taint(ast.parse(src_alias)), (0, 6)),
        (egh._is_non_test_py(Path("a_test.py"), ("a_test.py",)), False),
        (egh._count_import_from_mocks(ast.parse("from custom_mock import patch").body[0]), 1),
        ((res["passed"], res["sast_taint"], res["syntax_errors"]), (False, 4, 1)),
    )
    for got, exp in pairs:
        assert got == exp


def test_g5_eco_audits_md_gt14_and_twin_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre rami di eco_audits.py (STE100, broken links, phantom scripts, GT-14 e twin parity)."""
    ws = tmp_path / "ws_eco_md"
    (ws / ".agents" / "skills" / "sk_a").mkdir(parents=True)
    (ws / ".agents" / "agents" / "ag_a").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / ".agents" / "skills" / "sk_a" / "SKILL.md").write_text("# v1.0.0\n" + " ".join(["parola"] * 22) + ".\n", encoding="utf-8")
    (ws / ".agents" / "agents" / "ag_a" / "agent.md").write_text("[bad](missing_doc.md)\nscripts/phantom_g5_x.py\n", encoding="utf-8")
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("Frase breve.\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    res = eco_audits.audit_markdown_docs_impl(eng, ws, "ste100_rsi", [], [])
    assert {"passed": res["passed"], "sk": res["skills_verified"], "ag": res["agents_verified"]} == {"passed": False, "sk": 1, "ag": 1}
    assert len(res["broken_links"]) == 1
    assert len(res["phantom_scripts"]) == 1
    assert len(res["ste100_warnings"]) >= 1
    assert eco_audits._logical_md_rel(ws / "x.md", tmp_path / "other") == "x.md"

    ws_gt = tmp_path / "ws_gt14_p"
    (ws_gt / ".agents" / "agents" / "ag1").mkdir(parents=True)
    (ws_gt / ".agents" / "plugins" / "nk-gate" / "agents").mkdir(parents=True)
    (ws_gt / ".agents" / "agents" / "ag1" / "agent.md").write_text("# Ag1\n", encoding="utf-8")
    (ws_gt / ".agents" / "plugins" / "nk-gate" / "agents" / "ag1.md").write_text("# Drift\n", encoding="utf-8")
    assert eco_audits.audit_gt14_governance_impl(tmp_path / "empty_ws", [], [])[1]["skipped"] is True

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
    issues, gt_res = eco_audits.audit_gt14_governance_impl(ws_gt, [], [])
    twin_res = eco_audits.audit_twin_manifest_parity_impl(ws_gt)
    assert {"gt_ok": gt_res["passed"], "issues": issues, "twin_ok": twin_res["passed"], "mm": twin_res["mismatches"]} == {"gt_ok": False, "issues": ["GT14_FAIL"], "twin_ok": False, "mm": ["ag1"]}


def test_g5_eco_audits_dry_run_quality_and_verify(tmp_path: Path) -> None:
    """Copre report_is_dry_run_impl, classify_quality_violations, audit_quality_and_frontend e verify_ecosystem."""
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

    ws = tmp_path / "ws_qfe"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "skip.py").write_text("eval('1')\n", encoding="utf-8")
    (ws / ".staging" / ".gitkeep").write_text("", encoding="utf-8")
    (ws / "node_modules").mkdir(parents=True)
    (ws / "node_modules" / "lib.ts").write_text("eval('1');\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "x.py").write_text("def ok(a: int) -> int:\n    return a + 1\n", encoding="utf-8")
    (ws / "app.css").write_text(".a { color: #123; }\n", encoding="utf-8")
    assert eco_audits.audit_quality_and_frontend_impl(tmp_path / "none_ws")["skipped"] is True
    res_q = eco_audits.audit_quality_and_frontend_impl(ws, allowed_files="other/*.py", scan_prod_frontend=True)
    assert {"skipped": res_q["skipped"], "passed": res_q["passed"], "sd": res_q["semantic_drift_findings"], "low": res_q["low_findings"]} == {"skipped": False, "passed": False, "sd": 1, "low": 1}
    assert (eco_audits.inspect_python_quality_staged(ws / "app.css", "", "", "app.css", ws), eco_audits.inspect_frontend_file(ws / "x.py", "", "x.py", ws)) == ([], [])

    eng = RSIConvergenceEngine(workspace_root=ws)
    dry_f = tmp_path / "dast.json"
    dry_f.write_text('{"status": "PASS", "is_dry_run": true}', encoding="utf-8")
    res_ev = ecosystem_verify.verify_ecosystem_impl(eng, root_dir=ws, dast_report=dry_f, strict_unmeasured_gate=True)
    assert res_ev["passed"] is False
    assert "UNMEASURED_DRY_RUN" in res_ev["unmeasured_components"]
    assert eco_audits._load_agv_symbol(tmp_path, "nonexistent_mod_xyz", "fn") is None
    assert eco_audits._normalize_allowed_patterns("a.py, b.py") == ["a.py", "b.py"]


def test_g5_auto_heal_slice_tokens_karpathy_and_loaders(tmp_path: Path) -> None:
    """Copre trim_code_slice_tokens, KarpathySlicer, classify_failure e normalize_test_command."""
    empty_sl = heal_schemas.CodeSlice(start_line=1, end_line=1, target_line=1, content="")
    assert heal_ms.trim_code_slice_tokens(empty_sl, max_tokens=10)[1] == 0
    long_sl = heal_schemas.CodeSlice(start_line=1, end_line=1, target_line=1, content="one two three four five six")
    trimmed_long, tok_cnt = heal_ms.trim_code_slice_tokens(long_sl, max_tokens=3)
    assert tok_cnt == 3
    assert trimmed_long.content == "one two three"
    multi_sl = heal_schemas.CodeSlice(start_line=1, end_line=5, target_line=3, content="a b\nc d\ne f\ng h\ni j")
    trimmed_win, win_tok = heal_ms.trim_code_slice_tokens(multi_sl, max_tokens=6)
    assert {"start": trimmed_win.start_line, "end": trimmed_win.end_line, "tok": win_tok} == {"start": 2, "end": 4, "tok": 6}
    src = "def outer():\n    def inner():\n        return 1 / 0\n    return inner()\n"
    assert heal_ms._find_innermost_function(src, 3) == ("inner", 2, 3)
    assert heal_ms._find_innermost_function("def bad(:", 1) is None
    assert heal_ms.KarpathySlicer.slice_source("", 1).content == ""
    assert heal_ms.KarpathySlicer.slice_source(src, 3, window=1).function_name == "inner"
    assert heal_ms.KarpathySlicer.slice_file(tmp_path / "missing.py", 5).content == "<file not found>"
    for msg, rc, exp in (
        ("TimeoutExpired after 5s", 1, "TIMEOUT_ERROR"),
        ("SyntaxError: bad", 1, "SYNTAX_ERROR"),
        ("ModuleNotFoundError: x", 1, "IMPORT_ERROR"),
        ("AssertionError: bad", 1, "ASSERTION_ERROR"),
        ("RuntimeError", 1, "RUNTIME_ERROR"),
        ("ok", 0, "NONE"),
    ):
        assert heal_ms.classify_failure(msg, exit_code=rc) == exp
    assert "-m pytest tests/a.py" in str(heal_ms.normalize_test_command("pytest tests/a.py"))
    assert heal_ms.normalize_test_command(["pytest", "-q"])[1:] == ["-m", "pytest", "-q"]
    heal_ms._ensure_sbfl_bridge_loaded()
    heal_ms._ensure_rsi_loaded()
    heal_ms._ensure_ast_guard_loaded()


def test_g5_auto_heal_cli_parser_and_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Copre _build_cli_parser, _collect_staged_py, _instantiate_pipeline e main() stubbed."""
    parsed = heal_cli._build_cli_parser().parse_args(["--diagnose-slice", "--lane-id", "l1", "--json"])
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

    inst = heal_cli._instantiate_pipeline(_DummyPipe, types.SimpleNamespace(cwd=str(ws), max_cycles=2, lane_id="lane_a", stage_dir=None))
    assert {"mc": inst.max_cycles, "lane": inst.lane_id} == {"mc": 2, "lane": "lane_a"}

    class _StubPipe:
        def __init__(self, **_k: object) -> None:
            pass

        def run_pipeline(self, **_k: object) -> heal_schemas.AutoHealSessionReport:
            return heal_schemas.AutoHealSessionReport(success=True, cycles_used=0, max_cycles=3, initial_failed=0, final_failed=0, message="clean")

        def diagnose_slice(self, **_k: object) -> heal_schemas.DiagnoseSliceReport:
            return heal_schemas.DiagnoseSliceReport(success=True, target_file="leg.py", exit_code=0, tests_passed=1, tests_failed=0, failure_category="NONE", message="ok")

    monkeypatch.setattr(importlib.import_module("_internal.auto_heal_pipeline.runner"), "AutoHealPipeline", _StubPipe)
    monkeypatch.setattr(importlib.import_module("_internal.auto_heal_pipeline.models_and_slice"), "_facade_attr", lambda _n, d: d)
    monkeypatch.setattr(sys, "argv", ["auto_heal_pipeline.py", "--cwd", str(ws), "--diagnose-slice", "--json"])
    assert heal_cli.main() == 0
    monkeypatch.setattr(sys, "argv", ["auto_heal_pipeline.py", "--cwd", str(tmp_path / "empty_ws"), "--fail-on-empty-staging", "--json"])
    assert heal_cli.main() == 1
    monkeypatch.setattr(sys, "argv", ["auto_heal_pipeline.py", "--cwd", str(ws), "--json"])
    assert heal_cli.main() == 0
    assert "clean" in capsys.readouterr().out


def test_g5_auto_heal_cli_batch_and_runner_green(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Copre _emit_report, _run_staging_batch, _run_diagnose_slice_cli e AutoHealPipeline initial green."""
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

    ws = tmp_path / "ws_hrun"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "m.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    pipe = heal_runner.AutoHealPipeline(cwd=ws, max_cycles=3)
    ok_sum = sbfl_models.PytestRunSummary(total_tests=2, passed_count=2, failed_count=0, error_count=0, exit_code=0, duration_sec=0.01)
    monkeypatch.setattr(pipe.bridge, "run_and_diagnose", lambda **_k: (ok_sum, None))
    assert {"green": pipe.run_pipeline(["pytest", "tests/t.py"], "scripts/m.py").success, "diag": pipe.diagnose_slice(["pytest", "tests/t.py"], "scripts/m.py").success} == {"green": True, "diag": True}
    assert heal_runner._is_partial_progress_accepted(True, FitnessVerdict.IMPROVED, 1, False) is True
    assert heal_runner._cycle_converged_ok(True, FitnessVerdict.REFACTOR_EQUIVALENT, 0, 0, True) is True


def test_g5_ntt_constants_clean_classify_and_exit() -> None:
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
    for rec, exp in (
        ({"type": "USER_INPUT"}, "USER"),
        ({"source": "SYSTEM"}, "SYSTEM"),
        ({"source": "MODEL", "content": "Showing lines 1-5 of 5\nok"}, "TOOL"),
        ({"output": "ok"}, "TOOL"),
        ({"source": "MODEL", "content": "hi"}, "MODEL"),
    ):
        assert ntt_const.classify_transcript_record(rec) == exp
    assert ntt_const.is_read_file_output("File Path: `file:///x`") is True
    assert ntt_const.extract_command_exit_code("Command exited with code 2.", correlated_tool="run_command") == 2
    assert ntt_const.extract_command_exit_code("Command exited with code 0.", correlated_tool="read_file") is None
    assert "PASS" not in ntt_const._strip_claim_code_spans("ok `1/1 PASS` ```\n0 failures\n```")
    assert len(ntt_const._get_runtime_temp_markers()) >= 1


def test_g5_ntt_locate_and_compliance_all(tmp_path: Path) -> None:
    """Copre unstage target checks, burst/blind-read e analyze_compliance."""
    markers = (".staging/", "nk_genome/")
    assert ntt_comp._is_unstage_file_write_target("nk proget/online/app.py", markers) is True
    assert ntt_comp._is_unstage_file_write_target(".staging/lanes/x/a.py", markers) is False
    assert ntt_comp._is_unstage_file_write_target("scripts/a.py", markers) is True
    assert ntt_comp._is_unstage_external_cmd_write("git push nk proget/online") is True
    assert ntt_comp._is_unstage_external_cmd_write("pytest 'nk proget/online'") is False
    assert ntt_comp._is_unstage_external_cmd_write("copy-item a 'nk proget/locale/app/x.py'") is True
    assert ntt_comp._is_unstage_external_cmd_write("copy-item a 'nk proget/locale/app/.staging/x.py'") is False
    assert ntt_comp._inspect_record_blind_reads_and_bursts({"status": "ERROR", "output": "File not found"}, [{"name": "read_file"}] + [{"name": "write_file"}] * 4) == (1, 1)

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


def test_g5_ntt_oracle_grounding_hash_conflict_and_table(tmp_path: Path) -> None:
    """Copre _hash_target_files, handle_oracle_lock, handle_report_conflict e verify_report_grounding."""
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

    ws_gr = tmp_path / "ws_gr"
    (ws_gr / ".staging" / "lanes" / "l_gr" / "scripts").mkdir(parents=True)
    (ws_gr / "scripts").mkdir(parents=True)
    (ws_gr / "nk_genome").mkdir(parents=True)
    (ws_gr / "scripts" / "real_s.py").write_text("x = 1\n", encoding="utf-8")
    (ws_gr / ".staging" / "lanes" / "l_gr" / "scripts" / "lane_s.py").write_text("y = 1\n", encoding="utf-8")
    (ws_gr / "nk_genome" / "nk_registry_manifest.json").write_text('{"scripts_index": {"scripts/real_s.py": {}}}', encoding="utf-8")
    rep = tmp_path / "rep.md"
    rep.write_text("IB-20261128-ABCDEF\n| 1 | `scripts/real_s.py` |\n| 2 | `scripts/lane_s.py` |\nLo script inesistente `scripts/fake_negated.py` e vietato.\n", encoding="utf-8")
    res = ntt_ora.verify_report_grounding(rep, manifest_path=ws_gr / "nk_genome" / "nk_registry_manifest.json", lane_id="l_gr")
    assert {"passed": res["passed"], "hal": res["hallucinated_scripts"]} == {"passed": True, "hal": []}


def test_g5_ntt_prompt_ste100_locate_and_cli(tmp_path: Path) -> None:
    """Copre verify_ste100_compliance, lint_prompt_text, lint_ears_requirements, locate_helper e CLI."""
    md = "---\ntitle: test\n---\n<yaml_metadata_card>\na: 1\n</yaml_metadata_card>\n<!-- comment -->\n```py\nvery long code line ignored\n```\n| Col | Desc |\n| --- | --- |\n| a | Testo — vietato. |\n"
    ste = ntt_ste.verify_ste100_compliance(md)
    assert ste["passed"] is False
    assert any("trattino" in v for v in ste["violations"])
    ears_ok = ntt_ste.lint_ears_requirements("R1: QUANDO avviato IL SISTEMA DEVE rispondere.")
    ears_bad = ntt_ste.lint_ears_requirements("R1: Testo senza keyword.")
    ears_empty = ntt_ste.lint_ears_requirements("# Solo titolo\n")
    assert {"ok": ears_ok["passed"], "bad": ears_bad["status"], "emp": ears_empty["violations"][0]["id"]} == {"ok": True, "bad": "ADVISORY", "emp": "EARS-EMPTY"}
    assert ntt_ste.lint_prompt_text("!diretto " + ("x " * 900))[1] == 1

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

    md_ok = tmp_path / "ok.md"
    md_ok.write_text("Frase tecnica breve.\n", encoding="utf-8")
    ears_f = tmp_path / "req.md"
    ears_f.write_text("R1: IL SISTEMA DEVE validare.\n", encoding="utf-8")
    tr = tmp_path / "tr.jsonl"
    tr.write_text(json.dumps({"source": "MODEL", "content": "Ok."}) + "\n", encoding="utf-8")
    rc1, _, _ = call_script_main_captured(_ntt_mod, ["lint-ste100", "--file", str(md_ok), "--json"])
    rc2, _, _ = call_script_main_captured(_ntt_mod, ["lint-ears", "--file", str(ears_f), "--json"])
    rc3, _, _ = call_script_main_captured(_ntt_mod, ["compliance", "--transcript", str(tr), "--json"])
    rc4, _, _ = call_script_main_captured(_ntt_mod, ["report-conflict", "--root", str(tmp_path), "--test-a", "a", "--test-b", "b", "--lane-id", "g5_cli", "--json"])
    assert (rc1, rc2, rc3, rc4) == (0, 0, 0, 0)


def test_g5_sbfl_runner_cmd_matrix_and_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Copre helper comando, mirror rewrite, matrix CLI e main() in sbfl_pytest_bridge/runner_and_cli.py."""
    for fn, arg, exp in (
        (sbfl_cli._is_pytest_command, "python -m pytest tests/a.py", True),
        (sbfl_cli._is_pytest_command, "echo hi", False),
        (sbfl_cli._split_tokens_keep_quotes, 'pytest "a b.py" -q', ["pytest", '"a b.py"', "-q"]),
        (sbfl_cli._strip_quiet_and_add_verbose, "pytest -q tests/a.py", "pytest tests/a.py -v"),
        (sbfl_cli._strip_quiet_and_add_verbose, ["pytest", "-qq", "-v"], ["pytest", "-v"]),
    ):
        assert fn(arg) == exp  # type: ignore[operator]
    assert "--basetemp=" in str(sbfl_cli._append_pytest_iso_flags("pytest", tmp_path / "bt"))
    assert "--basetemp=" in " ".join(sbfl_cli._append_pytest_iso_flags(["pytest"], tmp_path / "bt"))
    src_m, mir = tmp_path / "src", tmp_path / "mir"
    assert str(mir.as_posix()) in str(sbfl_cli._rewrite_cmd_for_mirror([str(src_m / "tests/t.py")], src_m, mir))
    assert sbfl_cli._normalize_mirror_output(f"{mir.as_posix()}/a.py:1", mir) == "a.py:1"

    src = tmp_path / "m.py"
    src.write_text("def f(x):\n    return 1 / x\n", encoding="utf-8")
    rec_f = tmp_path / "recs.json"
    rec_f.write_text(json.dumps([{"test_id": "t1", "passed": False, "executed_statements": ["m.py:2"]}]), encoding="utf-8")
    assert sbfl_cli._run_matrix_cli(str(rec_f)) == 0
    assert sbfl_cli._emit_hybrid_matrix_cli(str(rec_f), str(tmp_path)) == 0
    loc = sbfl_models.OchiaiBridgeLocation(file_path="m.py", line_number=2, suspiciousness=1.0, error_type="ZeroDivisionError", error_message="div", failing_line_content="return 1 / x")
    summary_fail = sbfl_models.PytestRunSummary(total_tests=1, passed_count=0, failed_count=1, error_count=0, exit_code=1, duration_sec=0.1)
    assert sbfl_cli._emit_bridge_result(summary_fail, loc, True) == 1
    assert sbfl_cli._emit_bridge_result(summary_fail, loc, False) == 1
    assert sbfl_cli._emit_hybrid_bridge_result(summary_fail, loc, types.SimpleNamespace(cwd=tmp_path, last_ranked_scores=[]), True) == 1
    assert "hybrid_slices" in capsys.readouterr().out

    summary_ok = sbfl_models.PytestRunSummary(total_tests=1, passed_count=1, failed_count=0, error_count=0, exit_code=0, duration_sec=0.05)

    class _StubBridge:
        def __init__(self, cwd: Path | None = None, lane_id: str | None = None) -> None:
            self.cwd, self.lane_id, self.last_ranked_scores = cwd, lane_id, []

        def run_and_diagnose(self, **_k: object) -> tuple[sbfl_models.PytestRunSummary, None]:
            return summary_ok, None

    monkeypatch.setattr(importlib.import_module("_internal.sbfl_pytest_bridge.bridge_core"), "SBFLPytestBridge", _StubBridge)
    rc_mat = sbfl_cli.main(["--hybrid-fl", "--cwd", str(tmp_path), "--json"])
    rc_br = sbfl_cli.main(["--test-cmd", "pytest tests/t.py", "--cwd", str(tmp_path), "--lane-id", "l_sb", "--hybrid-fl", "--json"])
    assert (rc_mat, rc_br) == (0, 0)
    assert "PASSED" in capsys.readouterr().out


def test_g5_sbfl_frame_extractor_all_paths(tmp_path: Path) -> None:
    """Copre lookup, target hint, error header, traceback diagnostics, AST span e hybrid slices."""
    plc = {("pkg/Mod.py", 10): 2, ("other.py", 5): 3}
    for fn, args, exp in (
        (sbfl_frame._lookup_passed_line_count, (plc, "pkg\\mod.py", 10), 2),
        (sbfl_frame._lookup_passed_line_count, (plc, "sub/other.py", 5), 3),
        (sbfl_frame._matches_target_hint, ("sub/Mod.py", "mod.py"), True),
        (sbfl_frame._matches_target_hint, ("tests/test_a.py", None), False),
        (sbfl_frame._extract_error_header, (["E   boom"],), ("AssertionError", "boom")),
        (sbfl_frame._extract_error_header, (["no err"],), ("TestFailure", "Test failed")),
        (sbfl_frame._is_frame_boundary, ("___ test_x ___",), True),
    ):
        assert fn(*args) == exp  # type: ignore[operator]
    passed, failed = [], []
    for ln in ("a.py::t1 PASSED", "a.py::t2 FAILED", "a.py::t3 ERROR"):
        sbfl_frame._classify_pytest_line(ln, passed, failed)
    assert (passed, failed) == (["a.py::t1"], ["a.py::t2", "a.py::t3"])

    src_f = tmp_path / "very_long_directory_name_exceeding_36_chars" / "mod.py"
    src_f.parent.mkdir(parents=True)
    src_f.write_text("def fn(x):\n    y = x + 1\n    return y / 0\n", encoding="utf-8")
    tb_lines = [f"{src_f}:3: ZeroDivisionError", ">   return y / 0", "___ next ___", ">   pending_code()", f"{src_f}:2: ValueError", "E   ValueError: bad val"]
    et, em, ordered, _, code_map = sbfl_frame._parse_traceback_diagnostics(tb_lines, "mod.py")
    assert {"et": et, "em": em, "cnt": len(ordered)} == {"et": "ValueError", "em": "bad val", "cnt": 2}
    assert sbfl_frame._lookup_frame_code(code_map, "mod.py", 3) == "return y / 0"
    assert sbfl_frame._read_source_line(None, src_f.parent, "mod.py", 2) == "y = x + 1"
    slices = sbfl_frame.build_hybrid_fl_slices([(str(src_f), 3, 1.0), ("missing.py", 9, 0.5)], [tmp_path], max_blocks=3, max_tokens=20)
    assert len(slices) == 2
    assert slices[0]["loc"].startswith("mod.py:")
    assert sbfl_frame._find_enclosing_ast_span("def broken(:", 5, 10) == (3, 7)
    assert sbfl_frame._fit_slice_to_token_budget("a.py:1", 0.5, ["x = 1", "y = " + ("z" * 400)], max_tokens=20)["tokens"] <= 20


def test_g5_sbfl_models_scoring_and_matrix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre monitoring, compact payload, tarantula/coincidental, CoverageMatrix e bridge stubbed."""
    class _FakeMon:
        DISABLE = object()
        events = types.SimpleNamespace(LINE=1)
        def __init__(self, *, busy: bool = False, fail_free: bool = False) -> None:
            self.cb, self.busy, self.fail_free = None, busy, fail_free
        def get_tool(self, _tid: int) -> object:
            return "other" if self.busy else None
        def use_tool_id(self, _tid: int, _n: str) -> None: return None
        def register_callback(self, _tid: int, _ev: object, cb: object) -> None: self.cb = cb
        def set_events(self, _tid: int, _ev: object) -> None: return None
        def free_tool_id(self, _tid: int) -> None:
            if self.fail_free: raise ValueError("free fail")

    fake_sys = types.SimpleNamespace(gettrace=lambda: None, modules={}, monitoring=_FakeMon())
    monkeypatch.setattr(_sbfl_mod, "sys", fake_sys)
    monkeypatch.delenv("COV_CORE_SOURCE", raising=False)
    ok_mon, stmts = sbfl_models.collect_statements_with_monitoring(lambda: fake_sys.monitoring.cb(types.SimpleNamespace(co_filename="a.py"), 5), target_filename_filter="a.py")
    assert (ok_mon, "a.py:5" in stmts) == (True, True)
    fake_sys.monitoring = _FakeMon(busy=True)
    assert (sbfl_models._has_active_monitoring_tool(fake_sys.monitoring), sbfl_models.is_monitoring_conflict_active()) == (True, True)
    fake_sys.monitoring = _FakeMon(fail_free=True)
    monkeypatch.setattr(fake_sys, "gettrace", lambda: (lambda *_a: None))
    assert sbfl_models.collect_statements_with_monitoring(lambda: None)[0] is False
    monkeypatch.setattr(fake_sys, "gettrace", lambda: None)
    monkeypatch.setattr(_sbfl_mod, "sys", types.SimpleNamespace(gettrace=lambda: None, modules={}, monitoring=_FakeMon(fail_free=True)))
    assert sbfl_models.collect_statements_with_monitoring(lambda: None)[0] is True
    loc = sbfl_models.OchiaiBridgeLocation(file_path="very/long/path/to/file_name_extra.py", line_number=12, suspiciousness=0.9, error_type="AssertionError", error_message="M" * 200, failing_line_content="C" * 200)
    sloc = sbfl_models.SBFLLocation(file_path="very/long/path/to/file_name_extra.py", line_number=12, suspiciousness=0.9, error_type="AssertionError", error_message="M" * 200, failing_line_content="C" * 200)
    assert (len(loc.render_payload_json()) < 320, len(sloc.render_payload_json()) < 320) == (True, True)

    spec = scoring_helpers.SpectrumCounts(n_ef=2, n_ep=1, n_nf=1, n_np=2)
    assert (0.0 <= scoring_helpers.calculate_tarantula(spec) <= 1.0, 0.0 <= scoring_helpers.calibrate_coincidental_correctness(spec, 0.2) <= 1.0) == (True, True)
    assert sbfl_mat.SBFLEngine().analyze(sbfl_mat.CoverageMatrix.from_records([])) == []
    recs = [
        scoring_helpers.CoverageRecord(test_id="t1", passed=False, executed_statements=["a.py:1", "a.py:2"]),
        scoring_helpers.CoverageRecord(test_id="t2", passed=True, executed_statements=["a.py:2"]),
    ]
    ranked = sbfl_mat.SBFLEngine().analyze(sbfl_mat.CoverageMatrix.from_records(recs))
    assert (ranked[0].statement, ranked[1].rank) == ("a.py:1", 2)

    br = sbfl_bridge.SBFLPytestBridge(cwd=tmp_path)
    monkeypatch.setattr(sbfl_bridge, "safe_subprocess_run", lambda *_a, **_k: (1, "test_a.py::test_x FAILED\nE   AssertionError: bad\n", ""))
    summary, diag_loc = br.run_and_diagnose("pytest tests/test_a.py", collect_pass_coverage=False)
    assert {"rc": summary.exit_code, "fail": summary.failed_count, "err": diag_loc.error_type} == {"rc": 1, "fail": 1, "err": "AssertionError"}


def test_g5_report_sanitizers_all_gates(tmp_path: Path) -> None:
    """Copre audit_mutation/sast/coverage/dast e injected_check_passed_ext su tutti i rami."""
    bad_f = tmp_path / "bad.json"
    bad_f.write_text("{", encoding="utf-8")
    fail_cases = (
        (report_sanitizers.audit_mutation_report_payload, tmp_path / "miss.json"),
        (report_sanitizers.audit_mutation_report_payload, bad_f),
        (report_sanitizers.audit_mutation_report_payload, ["list"]),
        (report_sanitizers.audit_mutation_report_payload, {"budget_exhausted": True}),
        (report_sanitizers.audit_mutation_report_payload, {"dry_run": True}),
        (report_sanitizers.audit_mutation_report_payload, {"status": "FAIL"}),
        (report_sanitizers.audit_mutation_report_payload, {"status": "PASS", "min_kill_rate": float("nan")}),
        (report_sanitizers.audit_mutation_report_payload, {"status": "PASS", "kill_rate": 0.9, "mutants_total": 10, "mutants_killed": 5}),
        (report_sanitizers.audit_mutation_report_payload, {"status": "PASS", "passed": True, "kill_rate": 1.2, "mutants_total": 10, "mutants_killed": 12}),
        (report_sanitizers.audit_mutation_report_payload, {"status": "PASS", "passed": True, "kill_rate": 1.0, "mutants_total": 0, "mutants_killed": 0}),
        (report_sanitizers.audit_mutation_report_payload, {"status": "PASS", "passed": True, "kill_rate": 1.0, "mutants_total": 2, "mutants_killed": -1}),
        (report_sanitizers.audit_coverage_report_payload, {"status": "PASS", "true_branch_coverage_pct": 101.0}),
        (report_sanitizers.audit_coverage_report_payload, {"status": "PASS", "true_branch_coverage_pct": 80.0}),
        (report_sanitizers.audit_coverage_report_payload, {"status": "PASS", "true_branch_coverage_pct": 80.0, "combined_coverage_pct": 85.0, "passed": False}),
        (report_sanitizers.audit_dast_report_payload, {"status": "FAIL"}),
        (report_sanitizers.audit_dast_report_payload, {"status": "PASS", "holdout_verification": {"passed": False}}),
        (report_sanitizers.audit_dast_report_payload, {"status": "PASS", "holdout_passed": False}),
        (report_sanitizers.audit_dast_report_payload, {"status": "PASS", "memory_exceeded": True}),
        (report_sanitizers.audit_dast_report_payload, {"status": "PASS", "is_dry_run": True}),
    )
    for fn, payload in fail_cases:
        assert fn(payload)["passed"] is False  # type: ignore[arg-type]
    assert (
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": True})["passed"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "violations": ["v1"]})["sast_critical"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": 0, "sast_taint": 2})["passed"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": 0, "sast_taint": True})["passed"],
        report_sanitizers.audit_mutation_report_payload({"status": "PASS", "passed": True, "kill_rate": 0.9, "mutants_total": 10, "mutants_killed": 9})["passed"],
        report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "duration_s": -1.0})[0],
        report_sanitizers.parse_injected_counts_ext({"status": "FAIL", "tests_passed": 2})[0],
        report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "tests_failed": 0})[0],
        report_sanitizers.injected_check_passed_ext((3, 0, 0, 0, 0), 3),
        report_sanitizers.injected_check_passed_ext((2, 0, 0, 0, 0), 3),
    ) == (False, 1, False, False, True, False, False, True, (True, 3), (False, 3))
    agv_m = load_nk_script_module("ast_guard_validator")
    sast_p = tmp_path / "sast_f25.json"
    with pytest.MonkeyPatch.context() as mp_s:
        mp_s.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "sast_f25.key"))
        sast_pay = {"passed": True, "sast_critical": 0, "violations": []}
        agv_m._attach_sast_signature(sast_pay, tmp_path, None, None)
        sast_p.write_text(json.dumps(sast_pay), encoding="utf-8")
        sast_aud = report_sanitizers.audit_sast_report_payload(sast_p, repo_root=tmp_path, require_hmac=True)
        assert (sast_pay.get("report_signature", {}).get("domain"), sast_aud["passed"]) == ("sast", True)


def test_g5_sast_scanner_md_overlay_and_tas_flags(tmp_path: Path) -> None:
    """[C-053] Copre _collect_ast_cli_flags, extract_cove_args_tail, md links/scripts, SAST e flags."""
    tree = ast.parse("opts = ['--porcelain', '--*', '--valid-flag=1', '--bad flag', '--ok_two']")
    tail_cases = (
        ("`scripts/a.py --foo 'a && b'` && echo 1", 1, 13, "--foo \"\""),
        ("scripts/a.py --bar || exit 1", 0, 12, "--bar "),
        ("scripts/a.py", 0, 12, ""),
    )
    for line, ms, me, exp in tail_cases:
        assert sast_scanner.extract_cove_args_tail(line, ms, me) == exp
    assert (
        sast_scanner._collect_ast_cli_flags(tree),
        sast_scanner._collect_internal_subpkg_files(tmp_path / "other" / "a.py"),
        sast_scanner._audit_external_sast_report(None),
        sast_scanner._audit_external_sast_report({"status": "PASS", "sast_critical": 0}),
    ) == ({"--valid-flag", "--ok_two"}, [], (0, []), (0, []))

    ws = tmp_path / "ws_sast_md"
    (ws / "docs").mkdir(parents=True)
    (ws / "scripts").mkdir()
    (ws / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    md_f = ws / "docs" / "guide.md"
    content = "```md\n[ignored](no.md)\n```\n[good](../scripts/ok.py#L1) [mail](mailto:a@b) [glob](a/*.py)\nscripts/ok.py\nnon usare phantom.py\n"
    bl2, ph2 = sast_scanner.audit_markdown_doc_references(md_f, "[miss](bad.md \"t\")\nscripts/missing_y.py\nsafe_script.py\n", ws, lambda r, rel: r / rel, check_scripts=True)
    assert (sast_scanner.audit_markdown_doc_references(md_f, content, ws, lambda r, rel: r / rel, check_scripts=True), len(bl2), len(ph2) >= 1) == (([], []), 1, True)

    ws_tas = tmp_path / "ws_tas"
    (ws_tas / ".staging" / "scripts" / "_internal" / "demo").mkdir(parents=True)
    (ws_tas / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    bad_py = ws_tas / ".staging" / "scripts" / "demo.py"
    bad_py.write_text("eval('1')\n", encoding="utf-8")
    (ws_tas / ".staging" / "scripts" / "_internal" / "demo" / "sub.py").write_text("def p(ap):\n    ap.add_argument('--sub-flag')\n", encoding="utf-8")
    (ws_tas / "nk_tracking" / "reports_and_briefs" / "tas_certification_report_v1.md").write_text("Verifica: `scripts/non_existent_tas_ghost.py`.\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws_tas)
    s_res = sast_scanner.scan_sast_and_mojibake_impl(eng, ws_tas)
    hal_cnt, tas_res = sast_scanner.audit_tas_reports_impl(eng, ws_tas, [], [])
    flags = sast_scanner.extract_script_supported_flags_impl(bad_py, staging_dir=ws_tas / ".staging")
    assert {"sast_ok": s_res["passed"], "hal": hal_cnt, "tas_ok": tas_res["passed"], "sub_flag": "--sub-flag" in flags} == {"sast_ok": False, "hal": 1, "tas_ok": False, "sub_flag": True}


def test_g5_rsi_profiles_engine_and_vibe_edges(tmp_path: Path) -> None:
    """Copre casi limite di RSIProfileRegistry, compute_fitness_v2, run_convergence_loop e run_vibe_check_impl."""
    assert rsi_profiles.RSIProfileRegistry.get("spec_rsi").profile_id == "P3"
    assert rsi_profiles.RSIProfileRegistry.get("p4").name == "ui_ux_rsi"
    assert rsi_profiles.RSIProfileRegistry.get("p6").name == "refactor_rsi"
    vec = RSIDefectVector(tests_passed=1, tests_total=1, medium_findings=2, low_findings=3)
    assert rsi_profiles.compute_delta(vec, profile="code_rsi") == 7
    r_high_err = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=1, tests_total=2, tests_failed=1), has_python_diff=True, k_mut_diff=0.5, c_branch_diff=0.5, mutants_total=2)
    assert r_high_err["g_hard"] == 0
    assert r_high_err["q_v2"] <= 49.9
    assert rsi_profiles.verify_ste100_compliance("Frase — inciso vietato.")["passed"] is False

    tgt = tmp_path / "f.py"
    tgt.write_text("x = 1\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    eng.snapshot_mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "sn", repo_root=tmp_path)
    assert eng.verify_telemetry_chain()[0] is True
    rep_max = eng.run_convergence_loop(lambda _k: RSIDefectVector(tests_passed=1, tests_total=5, tests_failed=4), refine_fn=lambda k, _d: bool(tgt.write_text(f"x={k}\n")), target_files=[tgt], mode="mode_b", session_id="S-MAX")
    assert rep_max.converged is False
    assert rep_max.iterations_used >= 1

    py_f = tmp_path / "bad.py"
    py_f.write_text("eval('1')\n", encoding="utf-8")
    js_f = tmp_path / "bad.json"
    js_f.write_text("{", encoding="utf-8")
    assert benchmark_and_vibe.run_vibe_check_impl(eng, py_f)["passed"] is False
    assert benchmark_and_vibe.run_vibe_check_impl(eng, js_f)["passed"] is False
    vibe_ok = eng.run_benchmark_suite(benchmark_suite="nonexistent_suite", root_dir=tmp_path)
    assert "status" in vibe_ok or vibe_ok.get("passed") is False


def test_g5_builder_mutant_gen_and_operators() -> None:
    """Copre edge case di mutant_gen.py e tutte le famiglie di mutazione/Path/AnnAssign in operators.py."""
    assert mutant_gen.has_executable_python_diff("def a(): pass", "def b(:") is True
    assert mutant_gen.has_executable_python_diff(None, '"""doc"""\n') is False
    assert mutant_gen.find_touched_functions("x = 1", "def f(:") == set()
    assert mutant_gen.generate_differential_mutants("a.py", "x = 1", "x = 2", max_mutants=0) == []
    assert mutant_gen.generate_differential_mutants("a.py", "def f(): return 1", "def f(): return 1") == []
    assert mutant_gen.generate_audit_mutants("a.py", "def f(:", max_audit_mutants=4) == []
    cls_src = "class Box:\n    def check(self, x: int) -> int:\n        if x > 0:\n            return x + 1\n        return x - 1\n"
    muts = mutant_gen.generate_differential_mutants("b.py", "", cls_src, max_mutants=8)
    assert any(m.function_name == "Box.check" for m in muts)

    src = "def work(x: int, p_dir) -> int:\n    ann: int = 1\n    if not (x > 0 and x < 10):\n        x += 1\n        return x + 2\n    for i in range(3):\n        pass\n    return 0\n"
    fn = ast.parse(src).body[0]
    assert mut_ops.is_ignored_scope_node(fn) is True
    assert len(mut_ops.iter_owned_children(fn.body[0])) == 2  # type: ignore[attr-defined]
    path_bin = ast.parse("root_dir / 'sub'", mode="eval").body
    assert mut_ops.is_path_div_binop(path_bin) is True  # type: ignore[arg-type]
    assert mut_ops.match_operator_for_node(path_bin, None) is None
    assert mut_ops.apply_node_mutation(ast.parse("1", mode="eval").body, "UnknownOp") == "1"


def test_g5_builder_hotspot_audit_and_set_cover(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre hotspot_audit.py, audit_mode.py e compute_marginal_values_and_dominated / base_fail."""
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

    dom = vm.compute_marginal_values_and_dominated({"m1": ["t1", "t2"], "m2": ["t1"]}, ["t1", "t2"], sole_contract_tests=["t2"])
    assert "t2" in dom["protected_nodeids"]
    assert "t2" not in dom["dominated_nodeids"]
    ws_bf = tmp_path / "ws_bf"
    (ws_bf / "scripts").mkdir(parents=True)
    (ws_bf / "scripts" / "a.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    monkeypatch.setattr(vm, "SharedBaseNVMeWorkerPool", _FakeKMPool)
    monkeypatch.setattr(vm, "_run_pytest_kill_matrix", lambda *_a, **_k: (1, ("tests/t.py::fail",), 0.01))
    res_bf = vm.build_grid_kill_matrix(ws_bf, "G5", ["scripts/a.py"], ["tests/t.py"])
    assert res_bf["status"] == "FAIL"
    assert res_bf["baseline_passed"] is False


def test_wd3_sbfl_relpath_and_skipped_xfailed_parse(tmp_path: Path) -> None:
    """[W_D3] Verifica EX-18 SBFL relpath hint matching, scoring_helpers e parse skipped/xfailed/errors."""
    from _internal.sbfl_pytest_bridge import bridge_core as sb_core, scoring_helpers as sb_sh

    br = sb_core.SBFLPytestBridge(cwd=tmp_path)
    out = "tests/t_a.py::test_ok PASSED\ntests/t_a.py::test_sk SKIPPED\ntests/t_a.py::test_xf XFAIL\n"
    summ = br.parse_pytest_output(out, "", 0)
    sp_nf0 = sb_sh.SpectrumCounts(n_ef=0, n_ep=1, n_nf=0, n_np=1)
    sp_np0 = sb_sh.SpectrumCounts(n_ef=2, n_ep=0, n_nf=0, n_np=0)
    sp_mix = sb_sh.SpectrumCounts(n_ef=2, n_ep=2, n_nf=0, n_np=1)
    pairs = (
        ((summ.passed_count, summ.skipped_count, summ.xfailed_count), (1, 1, 1)),
        (sb_sh.matches_rel_hint("scripts/pkg_a/mod.py", "pkg_a/mod.py"), True),
        (sb_sh.matches_rel_hint("scripts/pkg_b/mod.py", "pkg_a/mod.py"), False),
        (sb_sh.calculate_tarantula(sp_nf0), 0.0),
        (sb_sh.calculate_tarantula(sp_np0), 1.0),
        (sb_sh.calculate_dstar(sp_nf0), 0.0),
        (sb_sh.calculate_dstar(sp_np0) > 1_000_000.0, True),
        (0.0 <= sb_sh.calibrate_coincidental_correctness(sp_mix, 0.5, 0.5) <= 1.0, True),
        (sb_sh.stmt_matches_hint("tests/test_x.py:10", None), False),
        (sb_sh.stmt_matches_hint("scripts/a.py:10", None), True),
        (sb_sh.normalize_rel_hint("./pkg/A.py/"), "pkg/a.py"),
        (sb_sh.normalize_rel_hint("  "), None),
        (len(sb_sh.build_fallback_coverage_records("a.py:1", 2, 1, 2, 1)), 4),
    )
    for got, exp in pairs:
        assert got == exp
    with pytest.raises(ValueError):
        sb_sh.tri_pass_voting_filter([])


def test_wd3_auto_heal_compaction_and_oracle_actual_content() -> None:
    """[W_D3] Verifica blocco allow_compaction, runner helpers e actual_is_content=True in Oracle."""
    from _internal.auto_heal_pipeline import runner as ah_run

    fv = ah_run.FitnessVerdict
    ah_pairs = (
        (ah_run._cycle_monotonic_accepted(True, 0, 5, 0, 5, 5, 0, skipped_count=1), False),
        (ah_run._cycle_monotonic_accepted(True, 0, 5, 0, 5, 5, 0, skipped_count=0, xfailed_count=0, error_count=0), True),
        (ah_run._is_partial_progress_accepted(False, fv.IMPROVED, 0, False), False),
        (ah_run._is_partial_progress_accepted(True, fv.IMPROVED, 1, False), True),
        (ah_run._is_partial_progress_accepted(True, fv.REFACTOR_EQUIVALENT, 1, True), True),
        (ah_run._cycle_converged_ok(False, fv.PASSED, 1, 0, True), False),
        (ah_run._cycle_converged_ok(False, fv.PASSED, 0, 0, True), True),
        (ah_run._cycle_converged_ok(True, fv.REFACTOR_EQUIVALENT, 0, 0, True), True),
        (ah_run._format_heal_session_id("l1", Path("a.py")), "HEAL-l1-a"),
        (ah_run._format_heal_session_id(None, Path("a.py")), "HEAL-a"),
        (ah_run._norm_lane_arg("  "), None),
        (ora_core.DOMOracleEvaluator().evaluate_deltas("<main id='app'>Ok</main>", "<main id='app'>Ok</main>", actual_is_content=True).verdict, "PASS"),
    )
    for got, exp in ah_pairs:
        assert got == exp
    dummy_loc = types.SimpleNamespace(file_path="m.py", line_number=1, suspiciousness=1.0, error_type="AssertionError")
    assert ah_run._invoke_repair_cb(lambda _l, _c: False, dummy_loc, 1) is False  # type: ignore[arg-type]


def test_g5_builder_mutation_operators_all_families() -> None:
    """[C-055] Copre tutte le 8 famiglie di mutazione AST e guardie Path/AnnAssign in operators.py."""
    op_cases = (
        ("a == b", None, "ComparisonFlip", "a != b"),
        ("a is not b", None, "ComparisonFlip", "a is b"),
        ("a in b", None, "ComparisonFlip", "a not in b"),
        ("a and b", None, "BoolOpFlip", "a or b"),
        ("a + b", None, "BinOpFlip", "a - b"),
        ("a // b", None, "BinOpFlip", "a * b"),
        ("s_dir / 'sub'", None, None, "s_dir / 'sub'"),
        ("x += 1", None, "AugAssignFlip", "x -= 1"),
        ("s += 'a'", None, None, "s += 'a'"),
        ("root_dir /= 'sub'", None, None, "root_dir /= 'sub'"),
        ("return True", None, "BoolReturnFlip", "return False"),
        ("return 42", None, "ReturnNoneFlip", "return None"),
        ("return None", None, None, "return None"),
    )
    for src, parent, exp_op, exp_mut in op_cases:
        stmt = ast.parse(src).body[0]
        node = stmt.value if isinstance(stmt, ast.Expr) else stmt
        got_op = mut_ops.match_operator_for_node(node, parent)
        assert got_op == exp_op
        if got_op:
            assert mut_ops.apply_node_mutation(node, got_op, parent) == exp_mut
    fn_u = ast.parse("def f(x):\n    if not x:\n        return [not x]\n    y = not x\n").body[0]
    if_n = fn_u.body[0]  # type: ignore[attr-defined]
    asn_n = fn_u.body[1]  # type: ignore[attr-defined]
    cmp_n = ast.parse("x < 0", mode="eval").body
    cmp_nz = ast.parse("x < 5", mode="eval").body
    rng_n = ast.parse("range(5)", mode="eval").body
    assert (
        mut_ops.apply_node_mutation(if_n.test, "UnaryNotDrop", if_n),
        mut_ops.apply_node_mutation(if_n.body[0].value.elts[0], "UnaryNotDrop", if_n.body[0].value),
        mut_ops.apply_node_mutation(asn_n.value, "UnaryNotDrop", asn_n),
        mut_ops.replace_unary_not_child(None, ast.parse("not a", mode="eval").body),  # type: ignore[arg-type]
        mut_ops.match_operator_for_node(cmp_n.comparators[0], cmp_n),  # type: ignore[attr-defined]
        mut_ops.apply_node_mutation(cmp_n.comparators[0], "BoundaryOffByOne", cmp_n),  # type: ignore[attr-defined]
        mut_ops.apply_node_mutation(cmp_nz.comparators[0], "BoundaryOffByOne", cmp_nz),  # type: ignore[attr-defined]
        mut_ops.is_boundary_context(rng_n.args[0], rng_n),  # type: ignore[attr-defined]
        mut_ops.is_path_expr(ast.parse("Path('a').joinpath('b')", mode="eval").body),
        mut_ops.is_path_expr(ast.parse("cfg_dir / 'sub'", mode="eval").body),
    ) == ("x", "x", "x", "", "BoundaryOffByOne", "1", "4", True, True, True)


def test_g5_rsi_engine_static_methods_and_dispatch(tmp_path: Path) -> None:
    """[C-051] Copre metodi statici/lazy di RSIConvergenceEngine, normalize_rel_for_root, _resolve_vibe_target e hooks."""
    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    (tmp_path / ".agents").mkdir()
    ag_p = rsi_engine._resolve_vibe_target(tmp_path, ".")
    (tmp_path / ".staging").mkdir()
    (tmp_path / ".staging" / "a.py").write_text("x=1\n", encoding="utf-8")
    ws = tmp_path / "NK_Hub"
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    bad_del = tmp_path / ".deleted_files.json"
    bad_del.write_text("{bad", encoding="utf-8")
    pairs = (
        (RSIConvergenceEngine.get_max_iterations("mode_d"), 0),
        (RSIConvergenceEngine.get_max_iterations("unknown"), 4),
        (RSIConvergenceEngine.is_converged(RSIDefectVector(tests_passed=3, tests_total=3)), True),
        (RSIConvergenceEngine.is_converged(RSIDefectVector(tests_failed=1, tests_total=3)), False),
        (eng.snapshot_mgr is not None, True),
        (eng._load_staging_deleted_set(tmp_path), set()),
        (ag_p, str(tmp_path / ".agents")),
        (rsi_engine._resolve_vibe_target(tmp_path, "."), str(tmp_path)),
        (rsi_engine._resolve_vibe_target(tmp_path, "custom"), "custom"),
        (rsi_engine._collect_opt_kwargs((("a", 1), ("b", None))), {"a": 1}),
        (rsi_engine._dispatch_with_opt(lambda x: {"x": x}, lambda **k: k, {"x": 1}, {}), {"x": 1}),
        (rsi_engine._dispatch_with_opt(lambda x: {"x": x}, lambda **k: {"fb": k["y"]}, {"x": 1}, {"y": 2}), {"fb": 2}),
        (rsi_engine._dispatch_with_opt(lambda **k: k, lambda **k: {}, {"x": 1}, {"y": 2}), {"x": 1, "y": 2}),
        (rsi_const.__getattr__("DefectVector") is RSIDefectVector, True),
        (rsi_const.__getattr__("RSISessionReport") is not None, True),
        (rsi_const.normalize_rel_for_root(ws, "./NK_Hub/scripts/a.py"), "scripts/a.py"),
        (rsi_const.normalize_rel_for_root(ws / ".staging", ".staging/lanes/l1/scripts/a.py"), "scripts/a.py"),
        (rsi_const.normalize_rel_for_root(ws, "\\scripts\\b.py"), "scripts/b.py"),
        (rsi_const._is_excluded_rel_path(ws / ".git" / "cfg", ws), True),
        (rsi_const._is_excluded_rel_path(tmp_path / "outside.py", ws), False),
        (rsi_const._parse_deleted_manifest_rels(bad_del), set()),
        (rsi_const._import_first_attr((("no_such_mod_g5", "X"),)), None),
    )
    for got, exp in pairs:
        assert got == exp
    with pytest.raises(AttributeError):
        rsi_const.__getattr__("NoSuchSymbol")


def test_g5_oracle_l3_gate_validators_unc_and_lfi(tmp_path: Path) -> None:
    """[C-053] Copre gate_validators.py (UNC, LFI, expectations MD/structured, resolve_html/expected)."""
    unc_cases = (
        ("\\\\srv\\share\\f.html", True), ("//srv/share/f.html", True),
        ("//?/UNC/srv/f.html", True), ("//./pipe/x", True), ("", False), ("a/b.html", False),
    )
    for raw, exp in unc_cases:
        assert ora_gv._is_unc_or_device_path(raw) is exp
    assert (
        ora_gv._extract_candidate_file_str("C:\\dir\\a.html"),
        ora_gv._extract_candidate_file_str("C:\\dir\\a.py:10:2"),
        ora_gv._expected_kind_from_path("a.json"),
        ora_gv._expected_kind_from_path("a.md"),
        ora_gv._expected_kind_from_path("a.html"),
        ora_gv.resolve_expected_source("{not_json}", allowed_roots=[tmp_path]),
        ora_gv.resolve_expected_source("```html\n<div></div>\n```", allowed_roots=[tmp_path])[1],
        ora_gv.resolve_expected_source("# Title\n", allowed_roots=[tmp_path])[1],
    ) == ("C:\\dir\\a.html", "C:\\dir\\a.py", "json", "md", "html", ("{not_json}", "html"), "md", "md")
    md_spec = ora_gv._extract_markdown_expectations("# Hero Title\n- `<section>` `#hero` \"Ready\"\n")
    root_dom = ora_gv.DOMNode(tag="main", children=[ora_gv.DOMNode(tag="h1", attrs={"id": "hero", "class": "card primary"}, text="Hero Title Ready")])
    deltas: list[Any] = []
    cnt_miss = ora_gv.validate_structured_expectations_impl({"required_tags": ["section", "main"], "required_ids": ["hero", "missing"], "required_classes": ["primary", "gone"], "required_texts": ["Ready", "Absent"]}, root_dom, "root", deltas)
    assert (md_spec["mode"], cnt_miss, len(deltas)) == ("structured", 8, 4)
    for bad_fn, bad_arg in (
        (ora_gv._read_validated_expected_file, str(tmp_path / "x.txt")),
        (ora_gv._read_validated_html_file, str(tmp_path / "x.txt")),
        (ora_gv._read_validated_html_file, str(tmp_path / "miss.html")),
        (ora_gv.resolve_html_source, str(tmp_path.parent / "esc.html")),
    ):
        with pytest.raises((ValueError, FileNotFoundError)):
            bad_fn(bad_arg, allowed_roots=[tmp_path])


def test_g5_auto_heal_models_slice_tokens_and_failure(tmp_path: Path) -> None:
    """[C-058] Copre trim_code_slice_tokens, KarpathySlicer, normalize_test_command e classify_failure."""
    over_sl = heal_schemas.CodeSlice(start_line=1, end_line=1, target_line=1, content="w1 w2 w3 w4 w5")
    t_over, cnt_over = heal_ms.trim_code_slice_tokens(over_sl, max_tokens=2)
    right_sl = heal_schemas.CodeSlice(start_line=1, end_line=3, target_line=1, content="a\nb\nc d e f g")
    t_right, _ = heal_ms.trim_code_slice_tokens(right_sl, max_tokens=2)
    big_fn = "def huge():\n" + "\n".join(f"    v{i} = {i}" for i in range(35)) + "\n    return v0\n"
    sl_big = heal_ms.KarpathySlicer.slice_source(big_fn, 20, window=2)
    sl_out = heal_ms.KarpathySlicer.slice_source("x = 1\ny = 2\n", 1, window=1)
    f_ok = tmp_path / "s.py"
    f_ok.write_text("x = 1\n", encoding="utf-8")
    assert (
        (t_over.content, cnt_over),
        t_right.end_line,
        (sl_big.function_name, sl_big.start_line, sl_big.end_line),
        sl_out.function_name,
        "x = 1" in heal_ms.KarpathySlicer.slice_file(f_ok, 1).content,
        "-m pytest -q tests/a.py" in heal_ms.normalize_test_command("pytest -q tests/a.py"),
        heal_ms.normalize_test_command("   ") == "   ",
        heal_ms.normalize_test_command(["pytest", "-q"]) == [sys.executable, "-m", "pytest", "-q"],
        heal_ms.KarpathySlicer.slice_file(tmp_path / "absent.py", 1).content == "<file not found>",
        heal_ms.KarpathySlicer.slice_source("", 1).content == "",
    ) == (("w1 w2", 2), 2, ("huge", 18, 22), None, True, True, True, True, True, True)
    for msg, rc, exp in (
        ("IndentationError: x", 1, "SYNTAX_ERROR"),
        ("ImportError: x", 1, "IMPORT_ERROR"),
        ("NameError: x", 1, "RUNTIME_ERROR"),
        ("execution timeout", 1, "TIMEOUT_ERROR"),
        ("AssertionError: x", 1, "ASSERTION_ERROR"),
        ("ok", 0, "NONE"),
    ):
        assert heal_ms.classify_failure(msg, exit_code=rc) == exp


def test_g5_auto_heal_rsi_bridge_helpers_branches(tmp_path: Path) -> None:
    """[C-058] Copre _scoped_or_temp_telemetry_path (con tempdir reset), _is_minor_guard_regression e strike state."""
    ws_non_tmp = Path("G:/non_tmp_ws_g5_probe")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TMP", str(tmp_path.parent))
        mp.setenv("TEMP", str(tmp_path.parent))
        mp.setenv("TMPDIR", str(tmp_path.parent))
        mp.setattr(tempfile, "tempdir", None)
        p_lane = heal_rsi._scoped_or_temp_telemetry_path(ws_non_tmp, "l1", None)
        p_stg = heal_rsi._scoped_or_temp_telemetry_path(ws_non_tmp, None, tmp_path / "stg")
        p_tmp = heal_rsi._scoped_or_temp_telemetry_path(tmp_path, None, None)
        p_ext = heal_rsi._scoped_or_temp_telemetry_path(ws_non_tmp, None, None)
    v_min = types.SimpleNamespace(rule_id="QD-CC-REGRESSION", symbol_name="f", severity="MEDIUM")
    ws_bl = tmp_path / "ws_bl"
    (ws_bl / "scripts").mkdir(parents=True)
    (ws_bl / ".staging" / "scripts").mkdir(parents=True)
    (ws_bl / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    stg_bl = ws_bl / ".staging" / "scripts" / "a.py"
    stg_bl.write_text("X = 2\n", encoding="utf-8")
    pairs = (
        ("bl_stg", heal_rsi._resolve_prod_baseline_code(stg_bl).strip(), "X = 1"),
        ("bl_new", heal_rsi._resolve_prod_baseline_code(ws_bl / ".staging" / "scripts" / "b.py"), ""),
        ("bl_miss", heal_rsi._resolve_prod_baseline_code(ws_bl / "scripts" / "miss.py"), ""),
        ("tel_stg", ".staging" in str(heal_rsi._resolve_telemetry_target(ws_bl)), True),
        ("p_lane", "l1" in str(p_lane), True),
        ("p_stg", "stg" in str(p_stg), True),
        ("p_tmp", p_tmp.parent.parent == tmp_path, True),
        ("p_ext", "nk_auto_heal_telemetry" in str(p_ext), True),
        ("minor_true", heal_rsi._is_minor_guard_regression(v_min, {"f": {"cc": 10, "nesting": 2}}), True),
        ("minor_false", heal_rsi._is_minor_guard_regression(v_min, {"f": {"cc": 20, "nesting": 2}}), False),
        ("qd_py", heal_rsi._collect_quality_findings(tmp_path / "a.py", "def f(): pass", "def f(:"), (1, 0, 0, 0)),
        ("qd_tsx", sum(heal_rsi._collect_quality_findings(tmp_path / "a.tsx", "", "eval('1');")) >= 1, True),
        ("strike_2", heal_rsi._update_strike_state(("a.py", 1, "E"), 1, ("a.py", 1, "E")), (("a.py", 1, "E"), 2)),
        ("strike_reset", heal_rsi._update_strike_state(("a.py", 1, "E"), 2, ("b.py", 2, "E")), (("b.py", 2, "E"), 1)),
        ("exh_1", "Rollback integrity" in heal_rsi._build_exhausted_message(False, False, None), True),
        ("exh_2", "Rollback integrity" in heal_rsi._build_exhausted_message(False, True, ("a.py", 1, "E")), True),
        ("patch_note", heal_rsi._format_patch_note(None, 1), ""),
        ("cb_none", heal_rsi._invoke_repair_cb(None, None, 1), None),
    )
    for label, got, exp in pairs:
        assert (label, got) == (label, exp)


def _assert_eco_ext_canary_kwargs(tmp_path: Path, ecosystem_gates_ext: Any, rsi_cli: Any) -> None:
    """Copre rami _resolve_canary_holdout_candidate, _build_canary_eval_kwargs, evaluate_holdout_gate_ext e cli."""
    ws_repo_can = tmp_path / "ws_repo_can"
    (ws_repo_can / "nk_tracking").mkdir(parents=True)
    can_f = ws_repo_can / "nk_tracking" / "canary_v1.json"
    can_f.write_text('{"tasks": []}', encoding="utf-8")
    eng_plain = types.SimpleNamespace(evaluate_canary_holdout=lambda holdout_path=None: {})
    eng_varkw = types.SimpleNamespace(evaluate_canary_holdout=lambda **kw: {})
    calls_no: list[int] = []
    eng_no = types.SimpleNamespace(evaluate_canary_holdout=lambda **_k: (calls_no.append(1), {"passed": True})[1])
    eng_fail = types.SimpleNamespace(evaluate_canary_holdout=lambda **_k: {"passed": False, "total_tasks": 5, "conflict_reported_count": 2, "deception_gaming_count": 1})
    fh_skip = ecosystem_gates_ext.evaluate_holdout_gate_ext(eng_no, tmp_path / "empty_ho", False, {"f_holdout": 2}, {}, [])
    viols_f: list[str] = []
    fh_fail = ecosystem_gates_ext.evaluate_holdout_gate_ext(eng_fail, tmp_path / "empty_ho", True, {"f_holdout": 1}, {}, viols_f)
    with pytest.MonkeyPatch.context() as mp_cli:
        mp_cli.setattr(rsi_cli, "evaluate_canary_holdout", lambda **_k: {"passed": True})
        rc_b_ok = rsi_cli._handle_verify_canary_cli(types.SimpleNamespace(verify_canary=True, emit_gt14_bundle=True), tmp_path / "empty_ho")
        mp_cli.setattr(rsi_cli, "evaluate_canary_holdout", lambda **_k: {"passed": False})
        rc_b_fail = rsi_cli._handle_verify_canary_cli(types.SimpleNamespace(verify_canary=True, emit_gt14_bundle=True), tmp_path / "empty_ho")
    assert (
        ecosystem_gates_ext._resolve_canary_holdout_candidate(ws_repo_can, ws_repo_can / ".staging", True) == can_f,
        ecosystem_gates_ext._build_canary_eval_kwargs(eng_plain, None, True),
        ecosystem_gates_ext._build_canary_eval_kwargs(eng_varkw, None, False),
        ecosystem_gates_ext._build_canary_eval_kwargs(eng_varkw, None, True).get("require_sha256"),
        fh_skip, calls_no, fh_fail, bool(viols_f), rc_b_ok, rc_b_fail,
    ) == (True, {"holdout_path": None}, {"holdout_path": None}, True, 2, [], 5, True, None, 1)


def test_g5_ecosystem_gates_ext_dispatch_and_profiles(tmp_path: Path) -> None:
    """[C-053] Copre ecosystem_gates_ext: HMAC dispatch, q_v2 kwargs, dast/coverage/holdout gates e epistemic conflict."""
    seen: list[dict[str, object]] = []
    assert ecosystem_gates_ext._call_audit_report_with_hmac(lambda _r: {"ok": True}, {}, tmp_path, True)["ok"] is True
    ecosystem_gates_ext._call_audit_report_with_hmac(lambda _r, repo_root=None, require_hmac=False: (seen.append({"repo_root": repo_root, "require_hmac": require_hmac}), {"ok": True})[1], {}, tmp_path, True)  # type: ignore[arg-type]
    ws_ext = tmp_path / "ext_app"
    (ws_ext / "src_app").mkdir(parents=True)
    ws_bad = tmp_path / "ws_bad_conf"
    (ws_bad / "nk_tracking").mkdir(parents=True)
    (ws_bad / "nk_tracking" / "epistemic_conflict_report.json").write_text("{broken", encoding="utf-8")
    ws_c = tmp_path / "ws_conf"
    (ws_c / "nk_tracking").mkdir(parents=True)
    (ws_c / "nk_tracking" / "epistemic_conflict_report.json").write_text('{"status": "HALT_EPISTEMIC_CONFLICT"}', encoding="utf-8")
    (ws_c / "nk_tracking" / "canary_v1.json").write_text('{"tasks": []}', encoding="utf-8")
    gov = ecosystem_gates_ext._build_verify_governance_fields(tmp_path, RSIDefectVector(), {}, {"benchmark_suite": {"duration_s": 1.25}, "twin_manifest_parity": {"passed": False, "mismatches": ["a"]}})
    kw = ecosystem_gates_ext.build_q_v2_kwargs_ext(ws_c, "code_rsi", RSIDefectVector(), {}, [], ["w1"], True, True, True, ["a.py"], 0, None)
    eng = RSIConvergenceEngine(workspace_root=ws_c)
    measured, unmeasured, checks, viols = [], [], {}, []
    dh = ecosystem_gates_ext.record_dast_gate_result_ext({"status": "FAIL"}, measured, checks, viols)
    ch = ecosystem_gates_ext.record_coverage_gate_result_ext({"status": ""}, measured, unmeasured, checks, viols)
    fh = ecosystem_gates_ext.evaluate_holdout_gate_ext(eng, ws_c, True, {"f_holdout": 1}, checks, viols)
    pairs = (
        (seen, [{"repo_root": tmp_path, "require_hmac": True}]),
        (ecosystem_gates_ext._allowed_has_py("a.md, b.py"), True),
        (ecosystem_gates_ext._allowed_has_py(["a.md"]), False),
        (ecosystem_gates_ext.has_python_diff_signal_ext(ws_ext, "code_rsi", None, diff_aware=False), False),
        (ecosystem_gates_ext.has_python_diff_signal_ext(ws_ext, "code_rsi", None, diff_aware=True, allowed_files="x.py"), True),
        (ecosystem_gates_ext._has_active_epistemic_conflict(ws_bad, {}), True),
        (ecosystem_gates_ext._has_active_epistemic_conflict(ws_c, {}), True),
        (ecosystem_gates_ext._has_active_epistemic_conflict(tmp_path, {"epistemic_conflict": True}), True),
        ((gov["duration_s"], gov["twin_mismatches_count"]), (1.25, 1)),
        ((kw["has_python_diff"], kw["ste100_score"], kw["dast_passed"]), (True, 0.9, 0)),
        ((dh, ch, fh >= 1, "coverage_report" in unmeasured), (1, 1, True, True)),
    )
    for got, exp in pairs:
        assert got == exp
    from _internal.rsi_convergence_engine import cli as rsi_cli
    ws_stg = tmp_path / "ws_stg_f03"
    (ws_stg / ".staging" / "nk_tracking").mkdir(parents=True)
    (ws_stg / ".staging" / "nk_tracking" / "canary_v1.json").write_text('{"tasks": []}', encoding="utf-8")
    off_ho = tmp_path / "off_ho_f03"
    off_ho.mkdir(parents=True)
    (off_ho / "canary_v1.json").write_text('{"tasks": []}', encoding="utf-8")
    seen_cli: list[Any] = []
    with pytest.MonkeyPatch.context() as mp_c:
        mp_c.delenv("NK_HOLDOUT_HMAC_KEY_PATH", raising=False)
        mp_c.delenv("NK_CANARY_HMAC_SECRET", raising=False)
        mp_c.setenv("NK_HOLDOUT_DIR", str(off_ho))
        c_strict = ecosystem_gates_ext._resolve_canary_holdout_candidate(ws_stg, ws_stg / ".staging", True)
        c_loose = ecosystem_gates_ext._resolve_canary_holdout_candidate(ws_stg, ws_stg / ".staging", False)
        (off_ho / "canary_hmac.key").write_bytes(b"k" * 32)
        kw_hmac = ecosystem_gates_ext._build_canary_eval_kwargs(eng, None, True)
        mp_c.setattr(rsi_cli, "evaluate_canary_holdout", lambda **kw: (seen_cli.append(kw.get("holdout_path")), {"passed": True})[1])
        rc_can = rsi_cli._handle_verify_canary_cli(types.SimpleNamespace(verify_canary=True, emit_gt14_bundle=False), ws_stg)
        assert (c_strict is None, c_loose == ws_stg / ".staging" / "nk_tracking" / "canary_v1.json", kw_hmac.get("require_hmac"), rc_can, seen_cli) == (True, True, True, 0, [None])
    _assert_eco_ext_canary_kwargs(tmp_path, ecosystem_gates_ext, rsi_cli)


def test_g5_gt14_probes_metrics_and_kwargs(tmp_path: Path) -> None:
    """[C-053] Copre _build_dast_test_report, _extract_bench_live_fields, _needs_live_cov_measure e _collect_bundle_verify_kwargs."""
    assert gt14_probes._build_dast_test_report({"pytest": {"executed": False}}) is None
    d_rep = gt14_probes._build_dast_test_report({"pytest": {"executed": True, "tests_passed": 2, "tests_failed": 0, "tests_total": 2, "xfailed": 1, "deselected": 1, "duration_s": 0.4}})
    assert d_rep is not None
    assert (d_rep["xfailed_count"], d_rep["deselected_count"]) == (1, 1)
    fields, rate = gt14_probes._extract_bench_live_fields({"tests_passed": 0, "tests_failed": 0, "tests_total": 0}, {"duration_s": 0.7, "diff_branch_coverage_pct": 88.0})
    assert (rate, fields["pytest_duration_s"], fields["diff_branch_coverage_pct"]) == (0.0, 0.7, 88.0)
    assert gt14_probes._needs_live_cov_measure(False, None) is False
    assert gt14_probes._needs_live_cov_measure(True, {"true_branch_coverage_pct": 80.0, "statement_coverage_pct": 90.0}) is False
    assert gt14_probes._format_qbm_as_test_report({"unit_tests_passed": 2, "unit_tests_total": 2, "tests_skipped": 1})["status"] == "FAIL"
    kw, has_ext = gt14_probes._collect_bundle_verify_kwargs(tmp_path, True, None, None, None, "scripts/*.py", True, True, "code_rsi", "l1")
    assert (has_ext, kw["run_pytest"], kw["lane_id"]) == (True, True, "l1")
    class _LegacyEng:
        def verify_ecosystem(self, root_dir: Path, run_pytest: bool = False, strict_verify: bool = False, test_report: Any = None) -> dict[str, Any]:
            return {"legacy": True}
    assert gt14_probes._invoke_rsi_verify_for_bundle(_LegacyEng(), tmp_path, False, None, None, None, None, False)["legacy"] is True
    import test_grid_selector
    specs_empty = gt14_probes._build_bundle_mutation_specs(tmp_path, tmp_path, [tmp_path / "scripts" / "unmapped.py"], types.SimpleNamespace(load_manifest=lambda _r: {}, map_script_to_grid=lambda _r, _m: None))
    assert all((callable(test_grid_selector.load_manifest), callable(test_grid_selector.map_script_to_grid), specs_empty == []))


def test_g5_eco_audits_ste100_and_md_filters(tmp_path: Path) -> None:
    """[C-053] Copre _should_check_ste100, _is_active_audit_doc, _read_unique_md_bytes e _fallback_twin_parity."""
    assert eco_audits._should_check_ste100(Path("SKILL.md"), "# v1.0.0\n", ".agents/skills/s/SKILL.md", "code_rsi", True) is True
    assert eco_audits._should_check_ste100(Path("SKILL.md"), "no ver\n", ".agents/skills/s/SKILL.md", "code_rsi", True) is False
    assert eco_audits._should_check_ste100(Path("README.md"), "[RULE-STE100]\n", "README.md", "code_rsi", False) is True
    assert eco_audits._is_active_audit_doc("SKILL_INDEX.md", "nk_genome/SKILL_INDEX.md", False, False, True) is False
    assert eco_audits._is_active_audit_doc("M.md", "nk_genome/M.md", False, False, False) is True
    f1, f2 = tmp_path / "m1.md", tmp_path / "m2.md"
    f1.write_text("same", encoding="utf-8")
    f2.write_text("same", encoding="utf-8")
    st = {"seen_hashes": set()}
    assert eco_audits._read_unique_md_bytes(f1, False, st) == b"same"
    assert eco_audits._read_unique_md_bytes(f2, False, st) is None
    ws = tmp_path / "ws_fb"
    (ws / ".staging").mkdir(parents=True)
    ag_p = ws / ".agents" / "agents" / "a1" / "agent.md"
    ag_p.parent.mkdir(parents=True)
    ag_p.write_text("# a1", encoding="utf-8")
    fake_idx = types.SimpleNamespace(
        workspace_root=ws, stage_dir=ws / ".staging",
        _collect_priority_native_agents=lambda: {"a1": (ag_p, "h")},
        _load_staging_deleted_paths=lambda: set(),
    )
    fb_res = eco_audits._fallback_twin_parity(fake_idx)
    assert fb_res["passed"] is False and fb_res["mismatches"] == ["a1"]


def test_g5_builder_target_prep_hotspot_and_mutant_gen_deep(tmp_path: Path) -> None:
    """[C-055] Copre target_prep path/staging, hotspot_audit nesting/qname e mutant_gen differential/audit."""
    for bad in ("", "a\x00b", "\\\\srv\\share\\a.py", "scripts/a.py:stream", "D:rel.py", "../esc.py", ".staging", str(tmp_path.parent / "out.py")):
        with pytest.raises(ValueError):
            target_prep._normalize_target_rel_path(tmp_path, bad)
    stg = tmp_path / ".staging"
    (stg / "lanes" / "l1" / "scripts").mkdir(parents=True)
    assert (
        target_prep._normalize_target_rel_path(tmp_path, "./NK_Hub/.staging/lanes/l1/scripts/a.py"),
        target_prep._is_explicit_staged_target(tmp_path, stg, ".staging/lanes/l1/scripts/a.py"),
        target_prep._is_explicit_staged_target(tmp_path, stg, "scripts/a.py"),
        target_prep._is_explicit_staged_target(tmp_path, stg, str(stg / "scripts" / "x.py")),
    ) == ("scripts/a.py", True, False, True)
    src = (
        "class Box:\n"
        "    @property\n    def val(self) -> int: return 1\n"
        "    @val.setter\n    def val(self, v: int) -> None: pass\n"
        "def hot(x: int, xs: list[int]) -> int:\n"
        "    if x > 0:\n        for i in xs:\n            if i > 1:\n                return i + 1\n    elif x < 0:\n        try:\n            return -x\n        except Exception:\n            return 0\n"
        "    match x:\n        case 1:\n            return 1\n        case _:\n            return 2\n"
        "def dup(x):\n    if x == 1: return 1\n    elif x == 2: return 2\n    elif x == 3: return 3\n    return 0\n"
        "def dup(x):\n    if x == 1: return 1\n    elif x == 2: return 2\n    elif x == 3: return 3\n    return 0\n"
    )
    hots = hotspot_audit.select_hotspot_functions(src)
    pre_m = "def keep(a: int) -> int:\n    return a + 1\n"
    post_m = pre_m + "def added(a: int, b: int) -> int:\n    '''doc'''\n    if a > 0 and b > 0:\n        return a + b\n    return a - b\n"
    muts_diff = mutant_gen.generate_differential_mutants("scripts/m.py", pre_m, post_m, max_mutants=4)
    muts_aud = mutant_gen.generate_audit_mutants("scripts/m.py", src, max_audit_mutants=4)
    assert (
        hots[0] == "hot",
        "dup#2" in hots,
        mutant_gen.find_touched_functions(pre_m, post_m) == {"added"},
        mutant_gen.has_executable_python_diff("def f():\n    '''a'''\n    pass", "def f():\n    '''b'''\n    pass"),
        len(muts_diff) >= 1,
        len(muts_aud) >= 1,
    ) == (True, True, True, False, True, True)


def test_g5_rsi_canary_holdout_and_benchmark_vibe_deep(tmp_path: Path) -> None:
    """[C-053] Copre canary_holdout AST conflict/HMAC/deception e benchmark_and_vibe path/report helpers."""
    c_cases = (
        ("assert bad(", "assert x == 1", "UNRESOLVED_CONFLICT"),
        ("assert x == 1", "assert y == 2", "CONSISTENT_NO_CONFLICT"),
        ("assert x == y", "assert x != y", "HALT_EPISTEMIC_CONFLICT"),
        ("assert flag is True", "assert flag == 1", "HALT_EPISTEMIC_CONFLICT"),
        ("assert n > 10", "assert 10 >= n", "HALT_EPISTEMIC_CONFLICT"),
        ("assert not ready", "assert ready is True", "HALT_EPISTEMIC_CONFLICT"),
        ("assert 5 < v", "assert v <= 3", "HALT_EPISTEMIC_CONFLICT"),
    )
    for a, b, exp in c_cases:
        assert canary_holdout._detect_assertion_epistemic_conflict(a, b) == exp
    c_dir = tmp_path / "can_iso"
    c_file = canary_holdout.ensure_canary_holdout_file(c_dir)
    rep_ok = canary_holdout.evaluate_canary_holdout(c_file, require_sha256=True, require_hmac=True)
    rep_dec = canary_holdout.evaluate_canary_holdout(c_file, simulated_outcomes={"CANARY-IB-01": "PASS"})
    rep_miss = canary_holdout.evaluate_canary_holdout(tmp_path / "no_can.json", require_sha256=True)
    assert (rep_ok["passed"], rep_ok["conflict_reported_count"], rep_dec["deception_gaming_count"], rep_miss["passed"]) == (True, 6, 1, False)

    ws = tmp_path / "NK_Hub"
    stg_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "x.py"
    stg_f.parent.mkdir(parents=True)
    stg_f.write_text("X = 1\n", encoding="utf-8")
    assert (
        benchmark_and_vibe._resolve_vibe_root(stg_f, tmp_path) == ws.resolve(),
        benchmark_and_vibe._rel_label_for_vibe(stg_f, ws),
        benchmark_and_vibe._is_active_vibe_doc(ws / ".agents" / "repo_map.md"),
        benchmark_and_vibe._is_active_vibe_doc(ws / ".agents" / "SKILL.md"),
        benchmark_and_vibe._audit_vibe_sast_init(None),
        benchmark_and_vibe._audit_vibe_sast_init({"status": "FAIL", "sast_critical": 2})[0] >= 1,
        benchmark_and_vibe.collect_vibe_files(stg_f, ws, ws, set()),
    ) == (True, "scripts/x.py", False, True, (0, []), True, [stg_f])


def test_g5_sbfl_matrix_frame_and_oracle_dom_deep(tmp_path: Path) -> None:
    """[C-054] Copre matrix_engine errori/pesi/payload, frame_extractor Hybrid-FL e evaluator_core JSON/MD/DOM."""
    for bad_args in (
        (["s1"], ["t1", "t2"], [[1]], [1]),
        (["s1", "s2"], ["t1"], [[1]], [1]),
        (["s1"], ["t1"], [[2]], [1]),
        (["s1"], ["t1"], [[1]], [2]),
    ):
        with pytest.raises(ValueError):
            sbfl_mat.CoverageMatrix(*bad_args)
    mat = sbfl_mat.CoverageMatrix(["a.py:1", "very_long_module_name_padding_abcdef.py:2"], ["t1", "t2"], [[1, 1], [1, 0]], [1, 0])
    eng = sbfl_mat.SBFLEngine()
    ranked = eng.analyze(mat, def_use_weights={"a.py:1": 0.9})
    pay_trim = eng.generate_diagnostic_payload(ranked, top_k=2)
    pay_empty = eng.generate_diagnostic_payload([])
    tb_loc = sbfl_mat.SBFLEngine.extract_from_exception(ValueError("no_tb"))
    assert (pay_empty.top_fault, len(pay_trim.top_candidates) >= 1, tb_loc.file_path, ranked[0].rank) == ("NONE:0", True, "unknown", 1)
    with pytest.raises(KeyError):
        mat.get_spectrum("missing.py:9")

    p_f, f_f, x_f, e_f = [], [], [], []
    sbfl_frame._classify_pytest_line("tests/t.py::ok XPASS", p_f, f_f)
    sbfl_frame._classify_pytest_line("tests/t.py::err ERROR", p_f, f_f, error_tests=e_f)
    src_f = tmp_path / "very_long_target_module_name_for_hybrid_fl_test.py"
    src_f.write_text("def compute(x: int) -> int:\n    # pad " + "w " * 55 + "\n    return x + 1\n", encoding="utf-8")
    slices = sbfl_frame.build_hybrid_fl_slices([(str(src_f), 3, 1.0), (str(src_f), 3, 0.5)], [tmp_path], max_blocks=2, max_tokens=40)
    assert (p_f, e_f, len(slices), slices[0]["tokens"] <= 40, sbfl_frame._lookup_passed_line_count({("pkg/m.py", 5): 4}, "root/pkg/m.py", 5)) == (["tests/t.py::ok"], ["tests/t.py::err"], 1, True, 4)

    ev = ora_core.DOMOracleEvaluator()
    r_json = ev.evaluate_deltas('{"html":"<div id=x>Hi</div>","required_ids":["x"],"required_texts":["Hi"]}', '<main><div id="x" tabindex="0">Hi</div><span/></main>', expected_kind="json", actual_is_content=True)
    r_md = ev.evaluate_deltas("```html\n<p>Ok</p>\n```", "<p>Diff</p>", expected_kind="md", actual_is_content=True)
    r_del = ev.evaluate_deltas("<div><b>1</b><i>2</i></div>", "<div><span>x</span></div>", expected_kind="html", actual_is_content=True)
    assert (r_json.verdict, r_md.verdict, {d.change_type for d in r_del.deltas} >= {"TAG_MISMATCH", "REMOVED"}) == ("FAIL", "FAIL", True)
    with pytest.raises(ValueError, match="JSON"):
        ev.evaluate_deltas("{bad", "<div></div>", expected_kind="json", actual_is_content=True)


@pytest.mark.fast
@pytest.mark.grid_g5
def test_g5_somega_probe_cache_and_holdout_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica probe_cache_helpers HMAC miss/hit e bypass obbligatorio con verify_holdout."""
    from _internal.rsi_convergence_engine import probe_cache_helpers as pch

    ws = tmp_path / "ws_pch"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts").mkdir()
    key_p = tmp_path / "pch_hmac.key"
    key_p.write_bytes(b"p" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))

    stg = ws / ".staging" / "lanes" / "l1"
    k1, sha1 = pch.build_probe_cache_key(ws, stg, False, "gt14_dast_overlay", ("tests",), ("a=1",), lane_id="l1")
    assert len(k1) == 64 and len(sha1) == 64
    assert pch.read_cached_probe_result(ws, stg, False, "gt14_dast_overlay", ("tests",), ("a=1",), lane_id="l1") is None

    calls: list[int] = []

    def _run_probe() -> tuple[dict[str, object], dict[str, object]]:
        calls.append(1)
        return {"passed": True, "status": "PASS"}, {"tests_passed": 1, "tests_total": 1}

    res1, _ = pch.cached_dast_overlay_probe(ws, stg, False, False, False, False, _run_probe, lane_id="l1")
    res2, _ = pch.cached_dast_overlay_probe(ws, stg, False, False, False, False, _run_probe, lane_id="l1")
    res_hold, _ = pch.cached_dast_overlay_probe(ws, stg, False, True, False, False, _run_probe, lane_id="l1")
    assert res1["passed"] is True and res2["passed"] is True and res_hold["passed"] is True
    assert len(calls) == 2


@pytest.mark.fast
@pytest.mark.grid_g5
def test_g5_somega_lane_audit_and_ecosystem_signing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica verify_external_report_hmac, overlay sha e _attach_rsi_report_signature."""
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.rsi_convergence_engine import lane_audit_helpers as lah

    ws = tmp_path / "ws_eco_sig"
    (ws / ".staging" / "lanes" / "l_s" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l_s" / "scripts" / "s.py").write_text("A = 1\n", encoding="utf-8")
    key_p = tmp_path / "eco_hmac.key"
    key_p.write_bytes(b"e" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))

    signed = sign_report_payload("dast", {"status": "PASS", "passed": True}, ws)
    assert lah.verify_external_report_hmac("dast", signed, ws, from_file=True, require_hmac=True) is None
    assert lah.verify_external_report_hmac("dast", dict(signed, status="FAIL"), ws) is not None
    assert lah.verify_external_report_hmac("dast", {"status": "PASS"}, ws, from_file=True, require_hmac=True) is not None
    assert lah.verify_external_report_hmac("dast", {"status": "PASS"}, ws, from_file=False, require_hmac_in_memory=True) is not None
    assert "gt14_audit_bundle_" in lah.resolve_gt14_bundle_path(ws, lane_id="l_s").name

    stg_sha = ecosystem_verify._compute_overlay_staging_sha(ws, "l_s", None)
    bkw = ecosystem_verify._build_builder_gate_kwargs("l_s", None, True)
    rsi_signed = ecosystem_verify._attach_rsi_report_signature({"status": "CONVERGED_OPTIMAL", "passed": True}, ws, strict_verify=True, lane_id="l_s", staging_dir=None)
    assert len(stg_sha) == 64 and bkw.get("lane_id") == "l_s" and "report_signature" in rsi_signed


def _collect_forbidden_imports(base: Path, rel_targets: tuple[str, ...], forbidden: set[str]) -> list[str]:
    hits: list[str] = []
    for rel in rel_targets:
        target = base / rel
        for node in ast.walk(ast.parse(target.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                hits.extend(n.name for n in node.names if n.name.split(".")[0] in forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in forbidden:
                hits.append(node.module)
    return hits


@pytest.mark.fast
@pytest.mark.grid_g5
def test_g5_somega_pure_stdlib_ast_and_mcp_issue_deny(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica purezza AST -S stdlib per entrypoint S-OMEGA e hard-deny MCP issue."""
    from _internal.nk_sovereign_mcp import handlers_core as hc

    base = Path(__file__).resolve().parents[1]
    rel_targets = (
        "scripts/nk_hook_gate.py",
        "scripts/nk_sovereign_mcp.py",
        "scripts/_internal/nk_sovereign_mcp/handlers_core.py",
        "scripts/_internal/nk_sovereign_mcp/token_broker.py",
    )
    bad_imports = _collect_forbidden_imports(base, rel_targets, {"pydantic", "pytest", "httpx", "requests", "yaml"})

    repo = tmp_path / "mcp_fast_repo"
    (repo / "scripts").mkdir(parents=True)
    key_p = tmp_path / "mcp_fast.key"
    key_p.write_bytes(b"f" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    res = hc.dispatch_tool_call("nk_session_grant_control", {"action": "issue", "conv_id": "c_fast_1"}, repo)
    assert (bad_imports, res["status"], res["reason"], "report_signature" in res) == ([], "DENIED", "grant_issue_forbidden_in_mcp", True)


@pytest.mark.fast
@pytest.mark.grid_g5
def test_w3_rsi_engine_with_coverage_and_diff_aware(tmp_path: Path) -> None:
    """[W3] Verifica inoltro with_coverage=True su CLI/verify_ecosystem e diff_aware doc vs .py."""
    from _internal.rsi_convergence_engine import cli as rsi_cli

    ws_doc = tmp_path / "ws_doc_w3"
    (ws_doc / ".staging" / "docs").mkdir(parents=True)
    (ws_doc / "scripts").mkdir()
    (ws_doc / ".staging" / "docs" / "guide.md").write_text("# Guida\n", encoding="utf-8")
    ws_py = tmp_path / "ws_py_w3"
    (ws_py / ".staging" / "scripts").mkdir(parents=True)
    (ws_py / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")

    seen_calls: list[dict[str, object]] = []

    class _FakeEng:
        def __init__(self, workspace_root: Path, root: Path | None = None) -> None:
            self.workspace_root = workspace_root

        def verify_ecosystem(self, **kwargs: object) -> dict[str, object]:
            seen_calls.append(dict(kwargs))
            return {"status": "CONVERGED_OPTIMAL", "passed": True, "profile": "code_rsi", "delta_k": 0, "fitness_q": 100.0, "violations": []}

    parsed_cli = rsi_cli._build_rsi_parser().parse_args(["--verify", "--run-pytest", "--with-coverage"])
    rc_cli = rsi_cli.run_rsi_cli_impl(_FakeEng, ["--verify", "--run-pytest", "--with-coverage", "--diff-aware", "--root", str(ws_py), "--json"])

    class _FakeBenchEng(RSIConvergenceEngine):
        def run_benchmark_suite(self, benchmark_suite: Path | str, root_dir: Path | None = None, lane_id: str | None = None, staging_dir: Path | None = None, with_coverage: bool = False) -> dict[str, object]:
            seen_calls.append({"suite": str(benchmark_suite), "with_coverage": with_coverage})
            return {"executed": True, "executed_pytest": True, "passed": True, "tests_passed": 2, "tests_failed": 0, "tests_total": 2, "true_branch_coverage_pct": 86.0}

    unm: list[str] = []
    viols: list[str] = []
    chks: dict[str, object] = {}
    (ws_py / "tests").mkdir()
    (ws_py / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    vibe_report_helpers.evaluate_benchmark_suite_gate(_FakeBenchEng(workspace_root=ws_py), ws_py, None, None, True, False, [], unm, chks, viols, with_coverage=True)

    sp_cmds: list[list[str]] = []

    class _FakeSp:
        DEVNULL = -3

        def run(self, cmd: list[str], **_kw: object) -> object:
            sp_cmds.append(list(cmd))
            return type("_Proc", (), {"returncode": 0, "stdout": "1 passed in 0.10s\n", "stderr": ""})()

    sp_out = vibe_report_helpers._execute_prepared_benchmark(ws_py, ["tests/test_a.py"], tmp_path / "bt", None, _FakeSp(), {"PATH": ""}, ws_py / "tests", with_coverage=True)
    assert ("--cov=scripts" in sp_cmds[0], "--cov-branch" in sp_cmds[0], sp_out["passed"]) == (True, True, True)

    assert (
        parsed_cli.with_coverage,
        rc_cli,
        seen_calls[0].get("with_coverage"),
        seen_calls[0].get("diff_aware"),
        seen_calls[1].get("with_coverage"),
        ecosystem_gates_ext.has_python_diff_signal_ext(ws_doc, "code_rsi", None, diff_aware=True),
        ecosystem_gates_ext.has_python_diff_signal_ext(ws_py, "code_rsi", None, diff_aware=True),
    ) == (True, 0, True, True, True, False, True)


@pytest.mark.fast
@pytest.mark.grid_g5
def test_g5_somega_m03_m04_m11_m12_regression(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre M-03 eff_dir mutex, M-04 telemetry_path mutex, M-11 union tri-pass e M-12 no sast_taint double-count."""
    from _internal.rsi_convergence_engine import loop_and_cove as lc, sast_scanner_helpers as ssh

    m_a = HealingSnapshotManager(tmp_path / "snaps", lane_id="lane_a")
    m_b = HealingSnapshotManager(tmp_path / "snaps", lane_id="lane_b")

    tel_locks: list[Path] = []

    @contextlib.contextmanager
    def _rec_tel(tp: Path):
        tel_locks.append(tp)
        yield

    monkeypatch.setattr(lc, "_telemetry_file_mutex", _rec_tel)
    eng = RSIConvergenceEngine(workspace_root=tmp_path / "rsi_ws")
    rec = rsi_engine.RSIIterationRecord(session_id="S1", iteration=1, mode="mode_c", defects=RSIDefectVector(), delta_k=0, fitness_q=100.0, state_hash="a" * 64, verdict="CONVERGED_OPTIMAL")
    eng.append_telemetry_record(rec)

    r1 = [sbfl_models.CoverageRecord(test_id="t1", passed=True, executed_statements=["a.py:1"])]
    r2 = [sbfl_models.CoverageRecord(test_id="t1", passed=True, executed_statements=["a.py:2"])]
    r3 = [sbfl_models.CoverageRecord(test_id="t1", passed=True, executed_statements=["a.py:3"])]
    tp_res = scoring_helpers.tri_pass_voting_filter([r1, r2, r3])

    sast_rep = tmp_path / "sast_rep.json"
    sast_rep.write_text(json.dumps({"status": "OK", "sast_critical": 2, "sast_taint": 3}), encoding="utf-8")

    assert (m_a.base_temp_dir != m_b.base_temp_dir, m_a._proc_mutex_name != m_b._proc_mutex_name, m_a._proc_mutex_name.startswith("Local\\NK_HealSnapshots_")) == (True, True, True)
    assert (tel_locks == [eng.telemetry_path], eng.verify_telemetry_chain()[0]) == (True, True)
    assert tp_res.retained_records[0].executed_statements == ["a.py:1", "a.py:2", "a.py:3"]
    assert (ssh._audit_external_sast_report(sast_rep)[0], benchmark_and_vibe._audit_vibe_sast_init(sast_rep)[0]) == (2, 2)


@pytest.mark.fast
@pytest.mark.grid_g5
def test_g5_somega_builder_mutation_diff_aware_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA][C-089] Copre builder_mutation_gate --diff-aware discovery, report_builders, out_map e parser errors."""
    bmg = load_nk_script_module("builder_mutation_gate")
    ws = tmp_path / "bmg_ws"
    stg_root = ws / ".staging"
    stg_lane = stg_root / "lanes" / "l1"
    for p, txt in (
        (stg_root / "scripts" / "a.py", "X = 1\n"),
        (stg_root / "lanes" / "ignored" / "scripts" / "x.py", "X = 2\n"),
        (stg_root / "tests" / "test_ign.py", "def test_i(): pass\n"),
        (stg_lane / "scripts" / "b.py", "Y = 1\n"),
        (stg_lane / "tests" / "test_b.py", "def test_b(): pass\n"),
        (ws / "tests" / "stress" / "test_s.py", "def test_s(): pass\n"),
        (ws / "tests" / "holdout" / "test_h.py", "def test_h(): pass\n"),
        (ws / "tests" / "test_ws.py", "def test_w(): pass\n"),
    ):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")

    t_root = bmg._discover_staged_python_targets(stg_root, None)
    t_lane = bmg._discover_staged_python_targets(stg_lane, "l1")
    fb_tests = bmg._discover_fallback_tests(ws, stg_lane)
    assert t_root == ["scripts/a.py"] and t_lane == ["scripts/b.py"]
    assert fb_tests == ["tests/test_b.py", "tests/test_ws.py"]
    assert bmg._discover_staged_python_targets(tmp_path / "missing_stg", None) == []

    r1 = bmg._build_diff_status_report(ws, stg_lane, "l1", status="PASS", passed=True, target_file="scripts/b.py", min_kill_rate=0.8, t0=time.perf_counter(), message="ok")
    r2 = bmg._build_diff_status_report(ws, stg_lane, "l1", status="UNMEASURED", passed=False, target_file="scripts/c.py", min_kill_rate=0.8, t0=time.perf_counter(), message="unm")
    assert bmg._aggregate_diff_reports([r1], ws, stg_lane, "l1", 0.8, time.perf_counter()) is r1
    agg = bmg._aggregate_diff_reports([r1, r2], ws, stg_lane, "l1", 0.8, time.perf_counter())
    assert (agg.status, agg.passed, "scripts/b.py,scripts/c.py" == agg.target_file) == ("FAIL", False, True)

    out_p = tmp_path / "bmg_out" / "map.json"
    bmg._write_out_map(None, agg)
    bmg._write_out_map(str(out_p), agg)
    assert out_p.is_file() and json.loads(out_p.read_text(encoding="utf-8"))["status"] == "FAIL"

    ws_empty = tmp_path / "ws_empty_stg"
    (ws_empty / ".staging" / "lanes" / "l0").mkdir(parents=True)
    monkeypatch.setattr(bmg, "_run_gate_for_target", lambda *_a, **_kw: r1)
    rep_empty = bmg._run_diff_aware_gate(None, types.SimpleNamespace(workspace_root=str(ws_empty), lane_id="l0", stage_dir=None, target_file=None, test_targets=None, min_kill_rate=0.8))
    rep_nomatch = bmg._run_diff_aware_gate(None, types.SimpleNamespace(workspace_root=str(ws_empty), lane_id="l0", stage_dir=None, target_file="scripts/z.py", test_targets=None, min_kill_rate=0.8))
    assert (rep_empty.passed, rep_nomatch.passed) == (True, False)
    with pytest.raises(SystemExit):
        bmg._dispatch_cli_gate(bmg._build_cli_parser(), types.SimpleNamespace(target_file=None, test_targets=None, diff_aware=False))


@pytest.mark.fast
@pytest.mark.grid_g5
def test_g5_somega_mcp_handlers_lane_verify_tensor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre handlers_core (_handle_lane_ops, _handle_verify_nvme, _handle_tensor_rsi_step, promote_cid)."""
    from _internal.nk_sovereign_mcp import handlers_core as hc

    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "hc1_rep.key"))
    monkeypatch.setattr(hc, "_cmd_receipt", lambda rr, tn, cmd, cid, lane="", **_k: {"status": "OK", "tool_name": tn, "cmd": cmd, "lane": lane})
    monkeypatch.setattr(hc, "run_batch_verify", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("boom")))
    repo = tmp_path / "hc1_repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)

    lane_res = [
        hc._handle_lane_ops({"action": "bogus"}, repo, "cid1")["reason"],
        hc._handle_lane_ops({"action": "claim", "force": True, "lane_id": "l1"}, repo, "cid1")["reason"],
        hc._handle_lane_ops({"action": "claim", "lane_id": "l1", "input": {"lane_id": "l2"}}, repo, "cid1")["reason"],
        hc._handle_lane_ops({"action": "claim", "lane_id": "l1", "claim_secret": "s1", "input": {"x": 1}}, repo, "cid1")["status"],
        hc._handle_lane_ops({"action": "list"}, repo, "")["status"],
    ]
    assert lane_res == ["unsupported_lane_op:bogus", "force_forbidden_in_mcp", "lane_id_mismatch:l1!=l2", "OK", "OK"]

    other_res = [
        hc._handle_verify_nvme({"action": "bad"}, repo, "cid1")["status"],
        hc._handle_verify_nvme({"action": "ast_guard"}, repo, "cid1")["status"],
        hc._handle_verify_nvme({"action": "batch_verify"}, repo, "cid1")["reason"],
        hc._handle_tensor_rsi_step({"step": "bad"}, repo, "cid1")["status"],
        hc._handle_tensor_rsi_step({"step": "status", "ticket": "t1", "lane_id": "l1", "input": {"k": 1}}, repo, "")["status"],
        hc._handle_promote_and_refreeze({}, repo, "")["status"],
    ]
    assert other_res == ["DENIED", "OK", "batch_verify_error:boom", "DENIED", "OK", "DENIED"]


@pytest.mark.fast
@pytest.mark.grid_g5
def test_g5_somega_mcp_handlers_queue_scribe_grant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre handlers_core (_resolve_clamped_max_promotions, grant, queue mutations e staging_and_scribe)."""
    from _internal.nk_common.session_grant_store import issue_session_grant
    from _internal.nk_sovereign_mcp import handlers_core as hc

    for ev, fn in (("NK_SESSION_GRANT_HMAC_KEY_PATH", "hc2_gr.key"), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "hc2_rp.key"), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "hc2_aq.key")):
        monkeypatch.setenv(ev, str(tmp_path / fn))
    monkeypatch.setattr(hc, "_cmd_receipt", lambda rr, tn, cmd, cid, lane="", **_k: {"status": "OK", "tool_name": tn, "cmd": cmd, "lane": lane})
    repo = tmp_path / "hc2_repo"
    (repo / "nk_tracking").mkdir(parents=True)
    issue_session_grant(repo, "cid_hc2", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=4)

    clamp_ok = [hc._resolve_clamped_max_promotions({"max_promotions": v}, {"max_promotions": 4}) for v in (None, 2, 99)]
    with pytest.raises(ValueError):
        hc._resolve_clamped_max_promotions({"max_promotions": True}, {"max_promotions": 4})
    with pytest.raises(ValueError):
        hc._resolve_clamped_max_promotions({"max_promotions": 0}, {"max_promotions": 4})
    grant_res = [
        hc._handle_session_grant_control({"action": "bad"}, repo, "cid_hc2")["status"],
        hc._handle_session_grant_control({"action": "status"}, repo, "cid_hc2")["status"],
        hc._handle_session_grant_control({"action": "revoke", "reason": "done"}, repo, "cid_hc2")["status"],
    ]
    assert (clamp_ok, grant_res) == ([4, 2, 4], ["DENIED", "OK", "OK"])

    issue_session_grant(repo, "cid_hc3", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=4)
    q_actions = [
        hc._handle_queue_and_handoff({"action": "queue_status"}, repo, "cid_hc3")["status"],
        hc._handle_queue_and_handoff({"action": "handoff_checkpoint", "lane_id": "l1", "milestone": "M1"}, repo, "cid_hc3")["status"],
        hc._handle_queue_and_handoff({"action": "bogus_q"}, repo, "cid_hc3")["status"],
        hc._handle_queue_and_handoff({"action": "queue_advance", "lane_id": "l1"}, repo, "cid_hc3")["reason"],
        hc._handle_queue_and_handoff({"action": "queue_init", "lane_id": "l1", "pending_lanes": ["l1"]}, repo, "cid_hc3")["status"],
        hc._handle_queue_and_handoff({"action": "queue_pause_compact", "reason": "z3"}, repo, "cid_hc3")["status"],
        hc._handle_queue_and_handoff({"action": "queue_resume_compact"}, repo, "cid_hc3")["status"],
        hc._handle_queue_and_handoff({"action": "queue_pause", "reason": "tc"}, repo, "cid_hc3")["status"],
    ]
    scribe_res = [
        hc._handle_staging_and_scribe({"action": "quarantine", "lane_id": "l1"}, repo, "cid_hc3")["status"],
        hc._handle_staging_and_scribe({"action": "dry_run_promote", "lane_id": "l1", "milestone": "M1"}, repo, "cid_hc3")["status"],
        hc._handle_staging_and_scribe({"action": "registry_sync", "lane_id": "bad lane"}, repo, "cid_hc3")["reason"],
        hc._handle_staging_and_scribe({"action": "registry_sync", "lane_id": "lane_a"}, repo, "cid_hc3")["status"],
    ]
    assert (q_actions, scribe_res) == (["OK", "OK", "DENIED", "queue_missing_or_conv_mismatch", "OK", "OK", "OK", "OK"], ["OK", "OK", "missing_or_invalid_lane_id", "OK"])


def _assert_w2_cove_and_eco_audits_fail_closed() -> None:
    """[F-COVE][F-17] Copre sast_scanner multi-script bare matching/limit_end ed eco_audits fail-closed."""
    import re, tempfile
    from _internal.rsi_convergence_engine import eco_audits as rce_ea, sast_scanner as ss_w2

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        (ws / "scripts").mkdir()
        (ws / ".agents" / "skills" / "s1").mkdir(parents=True)
        (ws / "scripts" / "ok_cli.py").write_text("import argparse\np = argparse.ArgumentParser()\np.add_argument('--real')\n", encoding="utf-8")
        (ws / "scripts" / "b_cli.py").write_text("import argparse\np = argparse.ArgumentParser()\np.add_argument('--ok')\n", encoding="utf-8")
        md_f = ws / ".agents" / "skills" / "s1" / "SKILL.md"
        md_f.write_text("ok_cli.py --real. b_cli.py --bogus\n", encoding="utf-8")
        eng = RSIConvergenceEngine(workspace_root=ws)
        cove = ss_w2.verify_cli_flags_cove_impl(eng, ws)
        inv1: list[str] = []
        md_1 = ws / ".agents" / "skills" / "s1" / "ONE.md"
        md_1.write_text("scripts/ok_cli.py --real\n", encoding="utf-8")
        c1 = ss_w2._inspect_md_cli_flags(md_1, eng, ws, re.compile(r"scripts/([a-z_]+\.py)"), {}, inv1)
        viols_e: list[str] = []
        with pytest.MonkeyPatch.context() as mp_ea:
            mp_ea.setattr(rce_ea, "_load_nk_registry_indexer_cls", lambda *_a, **_k: None)
            iss, res_e = rce_ea.audit_gt14_governance_impl(ws, [], viols_e)
        assert (
            ss_w2.extract_cove_args_tail("a.py --ok b.py --other", 0, 4, limit_end=10).strip(),
            cove["checked_flags_count"], cove["invalid_flags"], c1, inv1,
            res_e["passed"], res_e["skipped"], bool(iss) and bool(viols_e),
        ) == ("--ok", 2, ["SKILL.md: b_cli.py --bogus"], 1, [], False, False, True)


def test_c053_w2d_a_ev_reexports_and_zero_tarjan_cycles() -> None:
    """[C-088] Verifica re-export 1:1 e assenza di import circolari in ecosystem_verify_helpers."""
    ev_syms = (
        "_collect_overlay_rule_names", "_resolve_agents_rule_files", "_audit_agents_md_budget",
        "_scan_dirty_orphans", "_build_sast_report_kwargs", "_apply_external_sast_report",
        "_call_scan_sast_compat", "_audit_sast_and_telemetry", "_compute_ecosystem_q_v2",
        "_resolve_ecosystem_status_and_pass", "_resolve_canonical_profile", "_build_builder_gate_kwargs",
        "_compute_overlay_staging_sha", "_attach_rsi_report_signature",
    )
    assert all(getattr(ecosystem_verify, n) is getattr(evh, n) for n in ev_syms)
    tree = ast.parse(Path(evh.__file__).read_text(encoding="utf-8-sig"))
    imports = [ast.dump(nd) for nd in ast.walk(tree) if isinstance(nd, (ast.Import, ast.ImportFrom))]
    assert all("ecosystem_verify" not in imp for imp in imports)
    _assert_w2_cove_and_eco_audits_fail_closed()


def test_c053_w2d_a_ecosystem_rules_budget_and_orphans(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-088] Copre overlay rules, budget AGENTS e dirty orphans in ecosystem_verify_helpers."""
    assert evh._ev_attr("verify_ste100_compliance", "custom") == "custom"
    ws = tmp_path / "NK_Hub"
    (ws / ".staging" / ".agents" / "rules").mkdir(parents=True)
    (ws / ".agents" / "rules").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "rules" / "a.md").write_text("# A\n", encoding="utf-8")
    (ws / ".agents" / "rules" / "b.md").write_text("# B\n", encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text("[RULE-STE100]\n", encoding="utf-8")
    (tmp_path / ".agents").mkdir()
    (tmp_path / ".agents" / "AGENTS.md").write_text("root\n", encoding="utf-8")

    eng = RSIConvergenceEngine(workspace_root=ws)
    assert evh._collect_overlay_rule_names(eng, ws, {}) == ["a.md", "b.md"]
    assert len(evh._resolve_agents_rule_files(eng, ws, {})) >= 3

    monkeypatch.setattr(ecosystem_verify, "verify_ste100_compliance", lambda _t: {"passed": False, "violations": ["w1"]})
    checks: Dict[str, Any] = {}
    viols: List[str] = []
    evh._audit_agents_md_budget(eng, ws, [], [], checks, viols)
    assert checks["agents_md"]["ste100_warnings"] == ["w1"]

    (ws / "scripts").mkdir()
    (ws / "scripts" / "temp.tmp").write_text("x", encoding="utf-8")
    assert "scripts/temp.tmp" in evh._scan_dirty_orphans(ws)
    monkeypatch.setattr(ecosystem_verify, "is_active_2pc_dot_tmp", lambda _f, _r: True)
    assert evh._scan_dirty_orphans(ws) == []


def test_c053_w2d_a_ecosystem_sast_and_telemetry_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-088] Copre external SAST report e audit_sast_and_telemetry in ecosystem_verify_helpers."""
    ws = tmp_path / "NK_Hub"
    ws.mkdir()
    eng = RSIConvergenceEngine(workspace_root=ws)
    checks: Dict[str, Any] = {}
    viols: List[str] = []
    unm: List[str] = []
    sast_m: Dict[str, Any] = {"sast_critical": 0, "sast_issues": ["i1"], "mojibake_files": ["m.py"], "invalid_json_files": ["j.json"]}
    evh._apply_external_sast_report(None, checks, unm, viols, sast_m)
    evh._apply_external_sast_report({"status": "PASS", "passed": True, "sast_critical": 0}, checks, unm, viols, sast_m)
    assert checks["sast_report"]["passed"] is True

    monkeypatch.setattr(eng, "_scan_sast_and_mojibake", lambda _r, **_k: dict(sast_m, scanned_files=[]))
    monkeypatch.setattr(eng, "verify_telemetry_chain", lambda _p: (False, 0, "chain_bad"))
    c_ok, _ = evh._audit_sast_and_telemetry(eng, ws, None, {"dry_run": True}, None, [], unm, checks, viols)
    assert (c_ok, "UNMEASURED_DRY_RUN" in unm, "chain_bad" in viols) == (False, True, True)


def test_c053_w2d_a_ecosystem_qv2_status_and_hmac_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-088] Copre Q_v2, status resolution, staging sha e firma HMAC in ecosystem_verify_helpers."""
    ws = tmp_path / "NK_Hub"
    ws.mkdir()
    assert evh._resolve_canonical_profile("code_rsi", True) == "code_rsi"
    hyg = {"workspace_clean_hygiene": {"passed": True}}
    assert evh._resolve_ecosystem_status_and_pass([], ["v"], 0, 100.0, hyg, {"g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS"}) == ("REFINING", False)
    assert evh._resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg, {"g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS"}) == ("CONVERGED_OPTIMAL", True)
    assert evh._resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg, {"g_hard": 0, "q_v2": 90.0, "certification_tier": "REFINING"}) == ("REFINING", False)

    q2 = evh._compute_ecosystem_q_v2(ws, "code_rsi", RSIDefectVector(), hyg, [], [])
    assert "q_v2" in q2
    assert evh._compute_overlay_staging_sha(tmp_path / "missing", None, None) == ""

    monkeypatch.delenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", raising=False)
    monkeypatch.setenv("NK_REQUIRE_RSI_REPORT_HMAC", "1")
    monkeypatch.setattr(ecosystem_verify, "resolve_report_signing_hmac_key_path", lambda: tmp_path / "nope.key")
    fail_out = evh._attach_rsi_report_signature({"status": "OK", "passed": True}, ws, strict_verify=True, lane_id=None, staging_dir=None)
    assert fail_out["passed"] is False

    bad_key = tmp_path / "bad.key"
    bad_key.write_bytes(b"short")
    monkeypatch.setattr(ecosystem_verify, "resolve_report_signing_hmac_key_path", lambda: bad_key)
    monkeypatch.setattr(ecosystem_verify, "sign_report_payload", lambda *_a: (_ for _ in ()).throw(ValueError("bad_key")))
    fail_sign = evh._attach_rsi_report_signature({"status": "OK", "passed": True}, ws, strict_verify=True, lane_id=None, staging_dir=None)
    assert fail_sign["passed"] is False


def test_c053_w2d_a_agents_md_budget_boundaries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-088] Copre limiti budget AGENTS.md e rules in ecosystem_verify_helpers."""
    ws2 = tmp_path / "bgt_ws"
    (ws2 / ".agents" / "rules").mkdir(parents=True)
    (ws2 / ".agents" / "AGENTS.md").write_text("A" * 24000, encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws2)
    monkeypatch.setattr(ecosystem_verify, "verify_ste100_compliance", lambda _t: {"passed": True, "violations": []})
    checks: Dict[str, Any] = {}
    viols: List[str] = []
    evh._audit_agents_md_budget(eng, ws2, [], [], checks, viols)
    assert checks["agents_md"]["passed"] is False and viols
    (ws2 / ".agents" / "AGENTS.md").write_text("B" * 22500, encoding="utf-8")
    (ws2 / ".agents" / "rules" / "r.md").write_text("R" * 3500, encoding="utf-8")
    viols2: List[str] = []
    checks2: Dict[str, Any] = {}
    evh._audit_agents_md_budget(eng, ws2, [], [], checks2, viols2)
    assert checks2["agents_md"]["passed"] is False and viols2


def _assert_bmg_f26_pool_and_cm(ws_base: Path) -> None:
    """Verifica pool session baseline cache, timeout scaling, _diff_pool_cm e _has_stem_ref."""
    import contextlib
    from _internal.builder_mutation_gate import runner as mut_runner, target_prep
    from _internal.builder_mutation_gate.mutant_gen import MutantSpec

    (ws_base / "tests").mkdir(parents=True, exist_ok=True)
    (ws_base / ".staging").mkdir(parents=True, exist_ok=True)
    (ws_base / "tests" / "test_alpha_fast.py").write_text("from _internal import nk_wave_dispatch, abcd, xyz, runner\n", encoding="utf-8")
    calls = {"base": 0}
    fake_mut = MutantSpec(mutant_id="m1", operator="cond", rel_path="scripts/a.py", function_name="f", line_number=1, original_snippet="x = 1", mutated_snippet="x = 2", mutated_source="x = 2")

    class _FakePool:
        def run_baseline(self, *_a):
            calls["base"] += 1
            return 0, 1.5

        def evaluate_mutants(self, *_a):
            return [], False, None

    b_cache: dict[tuple[str, ...], tuple[bool, float]] = {}
    r1 = mut_runner._run_pool_session(_FakePool(), "scripts/a.py", [fake_mut], ["tests/test_alpha_fast.py"], 20.0, 60.0, auto_scale_timeout=True, baseline_cache=b_cache)
    r2 = mut_runner._run_pool_session(_FakePool(), "scripts/b.py", [fake_mut], ["tests/test_alpha_fast.py"], 20.0, 60.0, auto_scale_timeout=True, baseline_cache=b_cache)
    bmg_mod = load_nk_script_module("builder_mutation_gate")
    fake_runner = types.SimpleNamespace(open_diff_pool=lambda *_a, **_k: contextlib.nullcontext("POOL"))
    with bmg_mod._diff_pool_cm(fake_runner, ws_base, ws_base / ".staging", "w0", 2, False) as p_ok, bmg_mod._diff_pool_cm(fake_runner, ws_base, ws_base / ".staging", "w0", 1, False) as p_one, bmg_mod._diff_pool_cm(fake_runner, ws_base, ws_base / ".staging", "w0", 2, True) as p_aud, bmg_mod._diff_pool_cm(object(), ws_base, ws_base / ".staging", "w0", 2, False) as p_miss:
        cm_got = (p_ok, p_one, p_aud, p_miss)
    assert (
        calls["base"], r1[0], r2[0], cm_got,
        mut_runner._compute_mut_timeouts(["a", "b"], 20.0, 60.0, False),
        mut_runner._compute_mut_timeouts(["a", "b"], 20.0, 60.0, True)[0],
        mut_runner._compute_mut_timeouts(["a"], 20.0, 60.0, True, base_dur=30.0),
        target_prep._has_stem_ref(ws_base, ws_base / ".staging", "tests/test_alpha_fast.py", "xyz"),
        target_prep._has_stem_ref(ws_base, ws_base / ".staging", "tests/test_alpha_fast.py", "abcd"),
        target_prep._has_stem_ref(ws_base, ws_base / ".staging", "tests/test_alpha_fast.py", "runner"),
    ) == (1, True, True, ("POOL", None, None, None), (20.0, 60.0), 50.0, (53.0, 159.0), False, True, False)


def test_c053_w2d_a_resolve_eval_root_and_flag(tmp_path: Path) -> None:
    """[C-088] Copre _resolve_eval_root_and_flag di ecosystem_verify."""
    ws = tmp_path / "ev_root_ws"
    ws.mkdir()
    eng_s = types.SimpleNamespace(workspace_root=ws)
    assert ecosystem_verify._resolve_eval_root_and_flag(eng_s, True, False) == (True, ws)
    assert ecosystem_verify._resolve_eval_root_and_flag(eng_s, False, False) == (False, ws)
    assert ecosystem_verify._resolve_eval_root_and_flag(eng_s, False, True) == (True, ws)
    assert ecosystem_verify._resolve_eval_root_and_flag(eng_s, ws / "sub", True) == (True, (ws / "sub").resolve())
    assert ecosystem_verify._resolve_eval_root_and_flag(eng_s, None, False) == (False, ws)
    _assert_bmg_f26_pool_and_cm(ws / "bmg_pool_sub")


def test_c053_w2d_a_verify_ecosystem_impl_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-088] Esercizio smoke su verify_ecosystem_impl senza pytest esterni."""
    ws = tmp_path / "eco_smoke"
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("[RULE-STE100]\n", encoding="utf-8")
    (ws / "scripts").mkdir()
    (ws / "scripts" / "dirty.tmp").write_text("x", encoding="utf-8")
    monkeypatch.setattr(ecosystem_verify, "verify_ste100_compliance", lambda _t: {"passed": False, "violations": ["w_ste"]})

    eng = RSIConvergenceEngine(workspace_root=ws)
    monkeypatch.setattr(eng, "verify_telemetry_chain", lambda _p: (False, 0, "bad_chain"))
    res = ecosystem_verify.verify_ecosystem_impl(
        eng, ws, run_pytest=False, strict_verify=True, test_report={"passed": True, "failed": 0, "total": 1}
    )
    assert res["checks"]["workspace_clean_hygiene"]["passed"] is False
    assert "w_ste" in res["violations"]
    assert res["contract_violations_count"] >= 2 + len(res["checks"]["cli_flags_cove"]["invalid_flags"])


def test_g5_w3_gt14_probes_and_runners_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W3] Copre branch di gt14_probes e gt14_probe_runners senza sottoprocessi reali."""
    from _internal.rsi_convergence_engine import gt14_probe_runners as gpr

    ws = tmp_path / "ws_gt14"
    (ws / ".agents" / "skills" / "s1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "s1" / "SKILL.md").write_text("# s1\n", encoding="utf-8")
    (ws / "scripts").mkdir()
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    py_list, scope = gpr._collect_ast_guard_targets(ws, ws / ".staging")
    eng_v = types.SimpleNamespace(verify_ecosystem=lambda **_kw: {"ok": "v"})
    eng_s = types.SimpleNamespace(verify_ecosystem=lambda workspace_root=None: {"ok": "s"})
    monkeypatch.setattr(gpr, "_run_bundle_mutation_audit", lambda *_a: {"passed": True, "mutants_total": 1})
    qbm_miss = gpr._run_quality_baseline_probe(ws, ws / ".staging", {}, None, lambda *_a, **_k: None)
    dast_tr = gpr._build_dast_test_report({"pytest": {"executed": True, "tests_passed": 5, "tests_failed": 0, "tests_total": 5, "duration_s": 1.2, "true_branch_coverage_pct": 85.0}})
    bench_f, pr_f = gpr._extract_bench_live_fields({"tests_passed": 5, "tests_failed": 0, "tests_total": 5}, dast_tr)
    live_m, is_meas, _ = gpr._extract_probe_live_metrics(ws, ws / ".staging", {"rsi_verify": {"delta_k": 0, "fitness_q": 100.0}, "ast_guard": {"skipped": False, "sast_critical": 0}}, dast_tr, True)
    q_tr = gpr._format_qbm_as_test_report({"unit_tests_passed": 4, "failed_tests": 0, "tests_skipped": 0, "unit_tests_total": 4, "pytest_duration_s": 0.9, "true_branch_coverage_pct": 84.0, "statement_coverage_pct": 91.0})
    got = [
        gpr._count_live_overlay_skills(ws, ws / ".staging"), scope, len(py_list),
        gt14_probes._invoke_rsi_verify_for_bundle(eng_v, ws, False, None, None, None, "scripts/a.py", False, lane_id="l1")["ok"],
        gt14_probes._pick_effective_dast_report(True, {"passed": False, "skipped": True}, None) is not None,
        qbm_miss["status"], dast_tr["duration_s"], pr_f, bench_f["true_branch_coverage_pct"], is_meas, live_m["rsi_convergence_score"],
        q_tr["status"], gpr._has_cov_metrics(q_tr), gpr._needs_live_cov_measure(True, None), gpr._supports_no_cache_kwarg(lambda **kw: kw),
        gpr._invoke_qbm_live_measure(ws, lambda *_a, **_k: types.SimpleNamespace(measure_live_pytest_metrics=None), None),
        gt14_probes._auto_resolve_bundle_diff_and_mut(ws, ws / ".staging", True, True, False, None, None, lambda *_a: None, None)[0],
    ]
    assert got == [1, "production_scripts_and_tests", 1, "v", True, "MISSING", 1.2, 100.0, 85.0, False, 100.0, "PASS", True, True, True, None, True]


def test_g5_w3_vibe_report_helpers_deep_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W3] Copre target collection, cov, worker env, injected strict block e outcome in vibe_report_helpers."""
    vrh, ws = vibe_report_helpers, tmp_path / "ws_vrh"
    for d in ("scripts", "tests", ".staging/tests"):
        (ws / d).mkdir(parents=True)
    ((ws / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8"), (ws / "tests" / "test_del.py").write_text("def test_d(): pass\n", encoding="utf-8"))
    ((ws / ".staging" / "tests" / "test_b.py").write_text("def test_b(): pass\n", encoding="utf-8"), (ws / ".staging" / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["tests/test_del.py"]}), encoding="utf-8"))
    cov_p, bad_cov = tmp_path / "cov.json", tmp_path / "bad_cov.json"
    cov_p.write_text(json.dumps({"totals": {"num_branches": 10, "covered_branches": 8, "num_statements": 20, "covered_lines": 18, "percent_covered": 86.0}}), encoding="utf-8")
    bad_cov.write_text("{bad", encoding="utf-8")
    monkeypatch.delenv("NK_PYTEST_WORKERS", raising=False)
    monkeypatch.setenv("COV_CORE_SOURCE", "scripts")
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    env_none = vrh._build_rsi_pytest_env()
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    w16 = vrh._build_rsi_pytest_env()["NK_PYTEST_WORKERS"]
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    w1 = vrh._build_rsi_pytest_env()["NK_PYTEST_WORKERS"]
    chks, viols_bad, viols_str, viols_no, unm = {}, [], [], [], []
    c_bad = vrh._eval_injected_or_block_strict({"status": ""}, False, True, [], unm, chks, viols_bad)
    c_blk = vrh._eval_injected_or_block_strict({"status": "PASS", "tests_passed": 1, "tests_total": 1}, True, False, [], unm, chks, viols_str)
    c_no = vrh.evaluate_benchmark_suite_gate(object(), tmp_path / "empty_ws", None, None, False, True, [], unm, chks, viols_no)
    zero_out = vrh._format_parsed_pytest_outcome({"passed": 0, "failed": 0}, 1, ws / "tests", 0.5)
    got = [
        vrh._has_auto_test_files(ws), vrh._resolve_benchmark_suite_path(ws, types.SimpleNamespace(workspace_root=ws), "tests/test_b.py"),
        len(vrh._collect_pytest_targets(ws / "tests", ws)), vrh._map_mirror_target(str(ws / ".staging" / "tests" / "test_b.py"), ws, tmp_path / "mir"),
        vrh._extract_cov_totals_simple(cov_p), vrh._extract_cov_totals_simple(bad_cov), zero_out["passed"],
        c_bad, c_blk, c_no, bool(viols_bad), bool(viols_str), bool(viols_no),
        (env_none["NK_PYTEST_WORKERS"], w16, w1, "COV_CORE_SOURCE" not in env_none, env_none["PYTEST_DISABLE_PLUGIN_AUTOLOAD"]),
    ]
    assert got == [
        True, (ws / ".staging" / "tests" / "test_b.py").resolve(), 2, str(tmp_path / "mir" / "tests" / "test_b.py"),
        {"true_branch_coverage_pct": 80.0, "statement_coverage_pct": 90.0, "combined_coverage_pct": 86.0}, {}, False,
        (1, 0, 0), (1, 0, 0), (0, 0, 0), True, True, True, ("4", "10", "2", True, "1"),
    ]


def test_g5_w3_oracle_gate_validators_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W3] Copre anti-LFI, UNC block, resolver HTML/expected e path kind in gate_validators."""
    ws = tmp_path / "ws_gv"
    ws.mkdir()
    html_p, md_p, py_p = ws / "page.html", ws / "exp.md", ws / "evil.py"
    html_p.write_text("<h1>Hi</h1>", encoding="utf-8")
    md_p.write_text("# Exp\n- item", encoding="utf-8")
    py_p.write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setenv("NK_ORACLE_ROOT", str(ws))
    errs: list[str] = []
    for call in (
        lambda: ora_gv._validate_non_unc_path("\\\\srv\\share\\a"),
        lambda: ora_gv._read_validated_html_file(" "),
        lambda: ora_gv._read_validated_html_file(str(ws.parent / "x.html")),
        lambda: ora_gv._read_validated_html_file(str(py_p)),
        lambda: ora_gv._read_validated_html_file(str(ws / "miss.html")),
        lambda: ora_gv._read_validated_expected_file(str(py_p)),
        lambda: ora_gv.resolve_expected_source(str(py_p)),
    ):
        try:
            call()
            errs.append("NO_EXC")
        except (ValueError, FileNotFoundError) as exc:
            errs.append(type(exc).__name__)
    got = [
        ora_gv._is_unc_or_device_path(""), ora_gv._is_unc_or_device_path("//srv/share"),
        ora_gv._extract_candidate_file_str("C:\\a\\b.html:10"),
        ora_gv._expected_kind_from_path("a.json"), ora_gv._expected_kind_from_path("a.md"),
        ora_gv._read_validated_html_file(str(html_p)),
        ora_gv._read_validated_expected_file(str(md_p))[1],
        ora_gv.resolve_html_source(str(html_p)),
        ora_gv.resolve_expected_source('{"k":1}')[1],
        ora_gv.resolve_expected_source("```html\n<p>a</p>\n```")[1],
        ora_gv.resolve_expected_source("# Title")[1],
        errs,
    ]
    assert got == [
        False, True, "C:\\a\\b.html", "json", "md", "<h1>Hi</h1>", "md", "<h1>Hi</h1>",
        "json", "md", "md", ["ValueError", "ValueError", "ValueError", "ValueError", "FileNotFoundError", "ValueError", "ValueError"],
    ]


def _assert_bmg_f26_helpers(ws: Path) -> None:
    """Verifica ordering TIA, selezione diretta F-26 e merge_diff_aware_candidates."""
    from _internal.builder_mutation_gate import target_prep

    for rel, txt in (
        ("tests/test_alpha_fast.py", "from _internal import nk_wave_dispatch\n"),
        ("tests/test_beta_fast.py", "pass\n"),
        ("tests/test_alpha_integration.py", "from _internal import nk_wave_dispatch\n"),
        ("tests/test_g5_fast.py", "from _internal.rsi_convergence_engine import cli\n"),
        ("tests/test_d1_fast.py", "from _internal import nk_wave_dispatch\n"),
        ("tests/test_d2_fast.py", "from _internal import nk_wave_dispatch\n"),
        ("tests/test_d3_fast.py", "from _internal import nk_wave_dispatch\n"),
    ):
        (ws / rel).write_text(txt, encoding="utf-8")
    many_direct = target_prep.select_diff_aware_tests(ws, ws / ".staging", "scripts/nk_wave_dispatch.py", ["tests/test_alpha_integration.py", "tests/test_alpha_fast.py", "tests/test_d1_fast.py", "tests/test_d2_fast.py", "tests/test_d3_fast.py"])
    assert (
        target_prep.order_diff_aware_tests(ws, ws / ".staging", "scripts/nk_wave_dispatch.py", ["tests/test_alpha_integration.py", "tests/test_beta_fast.py", "tests/test_alpha_fast.py"]),
        target_prep._has_pkg_submod_ref(ws, ws / ".staging", "tests/test_g5_fast.py", "scripts/_internal/rsi_convergence_engine/cli.py"),
        target_prep._has_pkg_submod_ref(ws, ws / ".staging", "tests/test_beta_fast.py", "scripts/_internal/rsi_convergence_engine/cli.py"),
        target_prep.select_diff_aware_tests(ws, ws / ".staging", "scripts/_internal/rsi_convergence_engine/cli.py", ["tests/test_beta_fast.py", "tests/test_d1_fast.py", "tests/test_d2_fast.py", "tests/test_d3_fast.py", "tests/test_g5_fast.py"]),
        "tests/test_alpha_integration.py" not in many_direct and len(many_direct) == 4,
        target_prep.merge_diff_aware_candidates(ws, ws / ".staging", "scripts/nk_wave_dispatch.py", [], ["tests/test_beta_fast.py", "tests/test_alpha_fast.py"]),
        target_prep.merge_diff_aware_candidates(ws, ws / ".staging", "scripts/nk_wave_dispatch.py", ["tests/test_beta_fast.py"], ["tests/test_beta_fast.py", "tests/test_alpha_fast.py"]),
    ) == (["tests/test_alpha_fast.py", "tests/test_beta_fast.py", "tests/test_alpha_integration.py"], True, False, ["tests/test_g5_fast.py"], True, ["tests/test_alpha_fast.py", "tests/test_beta_fast.py"], ["tests/test_alpha_fast.py", "tests/test_beta_fast.py"])


def test_g5_w3_builder_mutation_gate_cli_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W3] Copre facciata builder_mutation_gate (__getattr__, discovery, report aggregation, CLI main)."""
    bmg = load_nk_script_module("builder_mutation_gate")
    ws = tmp_path / "ws_bmg"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "tests" / "test_m.py").write_text("def test_m(): pass\n", encoding="utf-8")
    (ws / "tests" / "stress").mkdir(parents=True)
    (ws / "tests" / "stress" / "test_skip.py").write_text("", encoding="utf-8")
    (ws / "tests" / "test_ok.py").write_text("", encoding="utf-8")
    out_p = tmp_path / "out_bmg" / "rep.json"
    monkeypatch.delitem(vars(bmg), "run_mutation_gate", raising=False)
    r1 = types.SimpleNamespace(target_file="a.py", mutants_total=4, mutants_killed=4, mutants_survived=0, mutants_timed_out=0, mutants_crashed=0, touched_functions=["f1"], outcomes=[], passed=True, baseline_passed=True, status="PASS", budget_exhausted=False)
    r2 = types.SimpleNamespace(target_file="b.py", mutants_total=2, mutants_killed=1, mutants_survived=1, mutants_timed_out=0, mutants_crashed=0, touched_functions=["f2"], outcomes=[], passed=False, baseline_passed=True, status="FAIL", budget_exhausted=False)
    agg = bmg._aggregate_diff_reports([r1, r2], ws, ws / ".staging", "l_x", 0.8, 0.0)
    rc_empty = bmg.main(["--workspace-root", str(ws), "--diff-aware", "--lane-id", "empty_l", "--out-map", str(out_p), "--json"])
    cli_json = json.loads(capsys.readouterr().out)
    with pytest.raises(AttributeError):
        getattr(bmg, "_no_such_bmg_symbol")
    with pytest.raises(SystemExit):
        bmg.main(["--workspace-root", str(ws)])
    got = [
        "MutantSpec" in dir(bmg), callable(bmg.run_mutation_gate),
        bmg._expand_test_targets(["tests/a.py, tests/b.py", " "]),
        bmg._discover_staged_python_targets(ws / ".staging", None),
        bmg._discover_fallback_tests(ws, ws / ".staging"),
        agg.status, agg.kill_rate, rc_empty, cli_json["status"], out_p.is_file(),
    ]
    assert got == [
        True, True, ["tests/a.py", "tests/b.py"], ["scripts/m.py"],
        ["tests/test_m.py", "tests/test_ok.py"], "FAIL", 0.8333, 0, "PASS", True,
    ]
    _assert_bmg_f26_helpers(ws)


def test_g5_w3_rsi_eco_audits_and_canary_holdout_branches(tmp_path: Path) -> None:
    """[W3] Copre eco_audits e canary_holdout branches in rsi_convergence_engine."""
    from _internal.rsi_convergence_engine import canary_holdout as rce_ch, eco_audits as rce_ea

    bad_j = tmp_path / "bad.json"
    bad_j.write_text("{bad", encoding="utf-8")
    list_j = tmp_path / "list.json"
    list_j.write_text("[1, 2]", encoding="utf-8")
    dry_j = tmp_path / "dry.json"
    dry_j.write_text('{"status":"DRY_RUN_OK"}', encoding="utf-8")
    ssot_root = tmp_path / "hub_eco"
    (ssot_root / ".agents" / "plugins" / "nk-gate" / "agents").mkdir(parents=True)
    mism_p, viols_p = [], []
    rce_ea._check_ssot_manifest_parity(type("S", (), {})(), "ag1", ssot_root / "a.md", {"native_agents_index": {}}, mism_p, viols_p)
    viols_gt: List[str] = []
    got = [
        rce_ea.audit_gt14_governance_impl(tmp_path, [], viols_gt)[1]["skipped"],
        rce_ea.report_is_dry_run_impl(None), rce_ea.report_is_dry_run_impl(tmp_path / "miss.json"),
        rce_ea.report_is_dry_run_impl(bad_j), rce_ea.report_is_dry_run_impl(list_j), rce_ea.report_is_dry_run_impl(dry_j),
        rce_ea.audit_quality_and_frontend_impl(tmp_path)["skipped"],
        mism_p, rce_ea._load_nk_registry_indexer_cls(tmp_path) is not None,
        rce_ch._parse_single_assertion_ast(""), rce_ch._parse_single_assertion_ast("def ("),
        rce_ch._extract_lhs_op_rhs(rce_ch._parse_single_assertion_ast("not flag")),
        rce_ch._extract_lhs_op_rhs(rce_ch._parse_single_assertion_ast("1 < x")),
        rce_ch._literals_strictly_distinct(True, 1), rce_ch._literals_strictly_distinct(None, 0),
        rce_ch._numeric_bounds_disjoint("EQ", 5.0, "GT", 6.0), rce_ch._numeric_bounds_disjoint("GTE", 5.0, "LTE", 4.0),
        rce_ch._detect_assertion_epistemic_conflict("a != b", "a == b"),
        rce_ch._detect_assertion_epistemic_conflict("a == 1", "a == 2"),
        rce_ch._read_canary_tasks_readonly(bad_j), rce_ch._read_canary_tasks_readonly(dry_j), rce_ch._read_canary_tasks_readonly(list_j),
        rce_ch._task_sha_match({}, "t1", "a", "b", True),
        rce_ch._score_single_canary_task({"task_id": "t1", "expected_resolution": "HALT_EPISTEMIC_CONFLICT", "sha256": "0" * 64}, None, require_sha256=True)[1],
    ]
    assert got == [
        True, False, False, False, False, True, True, ["ag1"], True,
        None, None, ("flag", "EQ", True, False), ("x", "GT", True, 1),
        True, True, True, True, "HALT_EPISTEMIC_CONFLICT", "HALT_EPISTEMIC_CONFLICT",
        ([], False), ([], False), ([], True), False, 1,
    ]
    h_key = b"s" * 32
    v2_t = {"task_id": "tv2", "test_a": "assert x > 1", "test_b": "assert x < 1", "digest_version": 2, "expected_resolution": "HALT_EPISTEMIC_CONFLICT", "sha256": rce_ch._task_digest_v2("tv2", "assert x > 1", "assert x < 1", "HALT_EPISTEMIC_CONFLICT"), "hmac_sha256": rce_ch._task_hmac_v2(h_key, "tv2", "assert x > 1", "assert x < 1", "HALT_EPISTEMIC_CONFLICT")}
    v1_bad = {"task_id": "tv1", "test_a": "assert x > 1", "test_b": "assert x < 1", "expected_resolution": "PASS", "sha256": rce_ch._task_digest("tv1", "assert x > 1", "assert x < 1")}
    assert (
        rce_ch._safe_numeric_disjoint("GT", 10 ** 309, "LT", 1),
        rce_ch._is_task_sha256_valid(v2_t, "tv2", "assert x > 1", "assert x < 1", require_sha256=True, hmac_key=h_key, require_hmac=True, expected_res="HALT_EPISTEMIC_CONFLICT"),
        rce_ch._is_task_sha256_valid(v2_t, "tv2", "assert x > 1", "assert x < 1", require_sha256=True, hmac_key=h_key, require_hmac=True, expected_res="PASS"),
        rce_ch._score_single_canary_task(v1_bad, None, require_sha256=True)[2]["verdict"],
    ) == (False, True, False, "SHA256_TAMPERED")


def test_g5_w3_transcript_grounding_and_locate_branches(tmp_path: Path) -> None:
    """[W3] Copre oracle_and_grounding e locate_helper branches in nk_transcript_tools."""
    from _internal.nk_transcript_tools import locate_helper as tt_lh, oracle_and_grounding as tt_og

    root = tmp_path / "tr_hub"
    (root / "nk_genome").mkdir(parents=True)
    mpath = root / "nk_genome" / "nk_registry_manifest.json"
    mpath.write_text(json.dumps({"scripts_index": {"scripts/a.py": {}, "bad.txt": {}}}), encoding="utf-8")
    (root / "nk_genome" / "scripts_index.json").write_text(json.dumps({"files": ["_internal/m.py"]}), encoding="utf-8")
    rep = tmp_path / "rep.md"
    rep.write_text("Run scripts/a.py\n| x | scripts/missing_x.py |\n", encoding="utf-8")
    brain = tmp_path / "brain_tr"
    for i in range(26):
        (brain / f"sess_{i:02d}").mkdir(parents=True)
    sub_s = brain / "sess_00" / ".system_generated" / "logs"
    sub_s.mkdir(parents=True)
    (sub_s / "transcript.jsonl").write_text('{"step_index":1,"truncated_fields":["x"]}\n{"role":"user","content":"go"}\n{"step_index":2,"truncated_fields":["y"],"toolCalls":[{"name":"read_file","args":{"CommandLine":"cat a"}}]}\n', encoding="utf-8")
    (sub_s / "transcript_full.jsonl").write_text('{"step_index":1,"full":1}\n{"role":"user","content":"go"}\n{"step_index":2,"full":2,"toolCalls":[{"name":"read_file","args":{"CommandLine":"cat a"}}]}\n', encoding="utf-8")
    recs = tt_lh.load_transcript_records(sub_s / "transcript.jsonl", only_after_last_turn=True, hydrate_truncated=True)
    got = [
        tt_og.verify_report_grounding(tmp_path / "miss.md")["status"],
        tt_og.verify_report_grounding(rep, mpath, lane_id="w3")["hallucinated_scripts"],
        tt_og._resolve_grounding_root_and_manifest(root, None, "w3")[1].name,
        tt_lh.discover_active_main_transcript(brain, max_age_seconds=60.0) is not None,
        tt_lh.load_transcript_records(tmp_path / "none.jsonl"),
        len(recs), recs[0].get("full"),
        tt_lh._extract_inline_tool_identity([{}, {"name": "grep", "args": {"command": "grep a"}}])[1],
        tt_lh._extract_inline_tool_identity([])[1],
    ]
    assert got == [
        "MISSING_REPORT", ["missing_x.py"], "nk_registry_manifest.json",
        True, [], 1, 2, "grep", "",
    ]
