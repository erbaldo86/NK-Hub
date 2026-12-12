# -*- coding: utf-8 -*-
"""Test L2 di integrazione consolidati per Griglia G5 (C-052..C-058, C-088, C-089)."""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

import _internal.builder_mutation_gate as hotspot_audit  # noqa: E402
from _internal.builder_mutation_gate import (  # noqa: E402
    audit_mode,
    audit_mode as mutant_gen,
    value_matrix as mut_runner,
    value_matrix as vm,
)
from _internal.builder_mutation_gate.value_matrix import (  # noqa: E402
    build_grid_kill_matrix,
    extract_killing_nodeids_from_junit,
)
from _internal.healing_snapshot_rollback import FitnessVerdict, HealingSnapshotManager  # noqa: E402
from _internal.nk_common import grid_tia as _gard_gt  # noqa: E402
import _internal.rsi_convergence_engine as rsi_const  # noqa: E402
from _internal.rsi_convergence_engine import (  # noqa: E402
    RSIDefectVector,
    eco_audits,
    ecosystem_verify,
    engine as rsi_engine,
    gt14_probes,
    gt14_probes as vibe_report_helpers,
    loop_and_cove as rsi_lc,
    sast_scanner,
)
from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine  # noqa: E402
from _internal.rsi_convergence_engine.loop_and_cove import check_hard_gate_regression_impl  # noqa: E402
import _internal.sbfl_pytest_bridge as sbfl_models  # noqa: E402
from _internal.sbfl_pytest_bridge import (  # noqa: E402
    bridge_core as sbfl_bridge,
    bridge_core as sbfl_cli,
    matrix_engine as sbfl_pt,
)
from schemas.test_grid_contracts import CANONICAL_GRID_IDS  # noqa: E402

mut_rb = hotspot_audit
sbfl_sh = sbfl_models

_rsi_mod = load_nk_script_module("rsi_convergence_engine")
_gard_mod = load_nk_script_module("builder_mutation_gate")
from _internal.tensor_rsi.cold_warm_bandit import select_test_portfolio_action  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.grid_g5]
_MISSING = object()


@contextlib.contextmanager
def _attr_ctx(obj: Any, attr: str, val: Any) -> Iterator[None]:
    had = hasattr(obj, attr)
    prev = getattr(obj, attr, _MISSING)
    setattr(obj, attr, val)
    try:
        yield
    finally:
        if had and prev is not _MISSING:
            setattr(obj, attr, prev)
        elif hasattr(obj, attr):
            delattr(obj, attr)


def _call_exc_name(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
    except BaseException as exc:
        return type(exc).__name__
    return ""


@pytest.fixture(scope="module")
def _g5_real_pool(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Tuple[Path, Any]]:
    ws = tmp_path_factory.mktemp("g5_pool_ws")
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "calc.py").write_text("def calc(x: int, flag: bool = True) -> int:\n    if x > 0 and flag:\n        return x + 1\n    if x < 0:\n        return x - 1\n    return 0\n", encoding="utf-8")
    (ws / "scripts" / "calc_km.py").write_text("def eval_num(x: int, flag: bool) -> int:\n    if x > 0 and flag:\n        return x + 1\n    if x < 0:\n        return x - 1\n    return 0\n", encoding="utf-8")
    (ws / "scripts" / "empty_m.py").write_text("# commento senza codice mutabile\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "m.py").write_text("def add(x: int) -> int:\n    if x > 0:\n        return x + 2\n    return x\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "doc_only.py").write_text('"""doc"""\n', encoding="utf-8")
    (ws / "tests" / "test_c.py").write_text("def test_c():\n    assert 1 == 1\n", encoding="utf-8")
    (ws / "tests" / "test_calc_km.py").write_text(
        "from scripts.calc_km import eval_num\n"
        "def test_full() -> None:\n    assert (eval_num(2, True), eval_num(2, False), eval_num(-2, False), eval_num(0, True)) == (3, 0, -3, 0)\n"
        "def test_pinned_dup() -> None:\n    assert eval_num(2, True) == 3\n"
        "def test_weak_dup() -> None:\n    assert eval_num(2, True) == 3\n",
        encoding="utf-8",
    )
    with audit_mode.SharedBaseNVMeWorkerPool(ws, workers=1) as pool:
        yield ws, pool


class _NonClosingPool:
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __enter__(self) -> Any:
        return self._inner

    def __exit__(self, *_a: Any) -> None:
        return None


class _PendingResultFut:
    """Future pendente per verifica budget residuo."""

    def done(self) -> bool:
        return False

    def result(self, timeout: float = 0.0) -> tuple[str, tuple[str, ...], int]:
        _ = timeout
        return ("MUT-01", ("tests/t.py::ok",), 1)

    def cancel(self) -> bool:
        return True


class _SleepSubmitExecutor:
    """Executor in-process minimale che consuma il budget prima di restituire il Future."""

    def __init__(self, future_obj: object, delay_sec: float) -> None:
        self._future_obj = future_obj
        self._delay_sec = delay_sec

    def submit(self, *_args: object) -> object:
        time.sleep(self._delay_sec)
        return self._future_obj


class _StubAuditPool:
    """Pool in-process per verifica timer post-baseline _execute_pool_audit."""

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
    man_path.write_text(json.dumps(manifest), encoding="utf-8")
    return ws


def _all_green_rho1(grids: List[Dict[str, object]]) -> bool:
    return all(g["zone"] == "GREEN" and g["rho_g"] == 1.0 for g in grids)


def _run_ecosystem_and_gt14_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "ws_c053"
    (ws / "scripts").mkdir(parents=True)
    (ws / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (ws / ".agents" / "rules").mkdir(parents=True)
    (ws / ".agents" / "skills" / "sk1").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)

    eng = _rsi_mod.RSIConvergenceEngine(workspace_root=ws)
    ok_rep = {"status": "PASS", "passed": True, "tests_passed": 4, "tests_failed": 0, "tests_total": 4}
    res_doc = eng.verify_ecosystem(root_dir=ws, profile="ste100_rsi", diff_aware=True, allowed_files=["README.md"], test_report=ok_rep)

    (ws / ".staging" / "scripts" / "demo_c053.py").write_text("def add_one(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    res_unm = eng.verify_ecosystem(root_dir=ws, diff_aware=True, allowed_files=["scripts/demo_c053.py"], strict_unmeasured_gate=True, test_report=ok_rep)
    mut_rep = {"status": "PASS", "passed": True, "kill_rate": 0.90, "mutants_total": 10, "mutants_killed": 9}
    cov_rep = {"status": "PASS", "passed": True, "true_branch_coverage_pct": 85.0, "statement_coverage_pct": 90.0}
    res_ok = eng.verify_ecosystem(root_dir=ws, diff_aware=True, allowed_files=["scripts/demo_c053.py"], strict_unmeasured_gate=True, test_report=ok_rep, mutation_report=mut_rep, coverage_report=cov_rep)

    (ws / ".agents" / "AGENTS.md").write_text("[RULE-STE100]\n" + ("x" * 24500), encoding="utf-8")
    (ws / ".agents" / "rules" / "anti_crash.md").write_text("# Anti crash\n", encoding="utf-8")
    (ws / "scripts" / "orphan.tmp").write_text("tmp", encoding="utf-8")
    (ws / "scripts" / "my_cli.py").write_text("import argparse\np = argparse.ArgumentParser()\np.add_argument('--ok')\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "sk1" / "SKILL.md").write_text("`scripts/my_cli.py --ok`\n`scripts/my_cli.py --bad-flag`\n", encoding="utf-8")
    (ws / "nk_tracking" / "reports_and_briefs" / "tas_old.md").write_text("`scripts/non_existent_tas_x.py`", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["nk_tracking/reports_and_briefs/tas_old.md"]), encoding="utf-8")
    (ws / ".staging" / "nk_tracking" / "reports_and_briefs" / "TAS_Report_1.md").write_text("# TAS\nOk.\n", encoding="utf-8")
    chks, viols, unm, sast_m = {}, [], [], {"sast_critical": 0}
    ecosystem_verify._audit_agents_md_budget(eng, ws, [], [], chks, viols)
    ecosystem_verify._apply_external_sast_report({"status": "PASS", "sast_critical": 2}, chks, unm, viols, sast_m)
    cove_res = sast_scanner.verify_cli_flags_cove_impl(eng, ws)
    tas_cnt, tas_res = sast_scanner.audit_tas_reports_impl(eng, ws, [], [])
    ev_lane = ecosystem_verify.verify_ecosystem_impl(eng, root_dir=False, profile="ste100_rsi", strict_verify=True, lane_id="l_g5")

    (tmp_path / "doc.md").write_text("# Titolo\n\nFrase breve.\n", encoding="utf-8")
    rc_vibe = rsi_engine.run_rsi_cli(["--vibe-check", str(tmp_path / "doc.md"), "--root", str(tmp_path)])
    rc_prof = rsi_engine.run_rsi_cli(["--verify", "--root", str(tmp_path), "--strict-profile", "--profile", "no_such_p", "--json"])
    capsys.readouterr()

    ws_gp = tmp_path / "ws_gp_int"
    (ws_gp / ".staging" / "scripts").mkdir(parents=True)
    (ws_gp / "nk_tracking").mkdir(parents=True)
    (ws_gp / ".staging" / "scripts" / "bad.py").write_text("eval('1')\n", encoding="utf-8")
    ast_r = gt14_probes._run_ast_guard_probe(ws_gp, ws_gp / ".staging", gt14_probes._load_probe_module)
    dast_ok, dast_pt = gt14_probes._run_dast_probe(ws_gp, ws_gp / ".staging", True, lambda *_a, **_k: types.SimpleNamespace(run_staging_shadow_verification=lambda **_kw: {"passed": True, "pytest": {"executed": True, "tests_passed": 2, "tests_failed": 0, "tests_total": 2}}))
    eng_gp = RSIConvergenceEngine(workspace_root=ws_gp)
    with (
        _attr_ctx(gt14_probes, "_run_ast_guard_probe", lambda *_a, **_k: {"passed": True, "skipped": True}),
        _attr_ctx(gt14_probes, "_run_dast_probe", lambda *_a, **_k: ({"passed": True, "skipped": True}, None)),
        _attr_ctx(gt14_probes, "_invoke_rsi_verify_for_bundle", lambda *_a, **_k: {"passed": True, "delta_k": 0, "fitness_q": 100.0, "checks": {}}),
        _attr_ctx(gt14_probes, "_run_quality_baseline_probe", lambda *_a, **_k: {"passed": True}),
    ):
        b_res = gt14_probes.emit_gt14_bundle_impl(eng_gp, workspace_root=ws_gp, output_path=tmp_path / "gt14_int.json")
    return {
        "doc": (res_doc["passed"], res_doc["certification_tier"]),
        "unm": (res_unm["passed"], res_unm["g_hard"], "UNMEASURED_GATE" in res_unm["failed_hard_gates"], "MISSING_K_MUT_DIFF" in res_unm["unmeasured_reasons"]),
        "ok": (res_ok["passed"], res_ok["g_hard"], res_ok["certification_tier"]),
        "eco": ("scripts/orphan.tmp" in ecosystem_verify._scan_dirty_orphans(ws), chks["agents_md"]["passed"], sast_m["sast_critical"], "sast_report" in unm),
        "cove_tas": (cove_res["passed"], len(cove_res["invalid_flags"]), tas_cnt, tas_res["reports_checked"]),
        "lane_cli": (ev_lane["lane_id"], ev_lane["passed"], rc_vibe, rc_prof),
        "gt14": (ast_r["passed"], ast_r["sast_critical"] >= 1, dast_ok["passed"], dast_pt["tests_passed"] if dast_pt else 0, "probes" in b_res),
    }


def _run_loop_telemetry_and_snapshot_setup(tmp_path: Path) -> Dict[str, Any]:
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n", encoding="utf-8")
    tel_path = tmp_path / "nk_tracking" / "rsi_telemetry.jsonl"
    eng = RSIConvergenceEngine(workspace_root=tmp_path, telemetry_path=tel_path)
    mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", lane_id="g5_rb", repo_root=tmp_path)
    eng.snapshot_mgr = mgr

    f1 = tmp_path / "a.txt"
    f1.write_text("v1", encoding="utf-8")
    sid = mgr.create_snapshot([f1])
    f1.write_text("v2", encoding="utf-8")
    rb_res = mgr.rollback_to_snapshot(sid)
    mgr.cleanup(snapshot_id=sid)
    f1_rest = f1.read_text(encoding="utf-8")

    prev_v = RSIDefectVector(tests_passed=40, tests_failed=0, tests_total=40, high_findings=1)
    hg_cmp = (
        check_hard_gate_regression_impl(prev_v, RSIDefectVector(tests_passed=38, tests_failed=0, tests_total=38))[0],
        check_hard_gate_regression_impl(prev_v, RSIDefectVector(tests_passed=38, tests_failed=0, tests_total=38), allow_compaction=True)[0],
        check_hard_gate_regression_impl(prev_v, prev_v, strict_monotonic=True)[0],
    )
    evals = [
        RSIDefectVector(tests_passed=2, tests_total=2, high_findings=1),
        RSIDefectVector(tests_passed=1, tests_failed=1, tests_total=2, high_findings=1),
        RSIDefectVector(tests_passed=2, tests_total=2, high_findings=0),
    ]
    rep = eng.run_convergence_loop(lambda k: evals[k], refine_fn=lambda k, _d: bool(target.write_text(f"x = {k + 1}\n", encoding="utf-8")) or True, target_files=[target], mode="mode_a", session_id="G5-S1")
    rep_cyc = eng.run_convergence_loop(lambda _k: evals[0], refine_fn=lambda _k, _d: False, target_files=[target], mode="mode_c", session_id="G5-CYC")
    ok_ch, cnt_ch, _ = eng.verify_telemetry_chain()
    lines = tel_path.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace('"G5-S1"', '"TAMPERED"')
    tel_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tamper_ch = eng.verify_telemetry_chain()[0]

    ws_v = tmp_path / "ws_vrh_m"
    (ws_v / "tests").mkdir(parents=True)
    (ws_v / "tests" / "test_p.py").write_text("def test_p(): assert 1 == 1\n", encoding="utf-8")
    eng_v = RSIConvergenceEngine(workspace_root=ws_v)
    with _attr_ctx(vibe_report_helpers, "_pick_subprocess_mod", lambda: types.SimpleNamespace(run=lambda *_a, **_k: subprocess.CompletedProcess([], 0, "2 passed in 0.1s", ""), DEVNULL=-3)):
        ok_bench = vibe_report_helpers.run_benchmark_suite_impl(eng_v, "tests", root_dir=ws_v)
    with (
        _attr_ctx(vibe_report_helpers, "should_use_parallel_shards", lambda *_a: ["tests/test_p.py"]),
        _attr_ctx(vibe_report_helpers, "run_parallel_pytest_shards", lambda **_k: {"rc": 0, "log_text": "1 passed in 0.1s", "duration_s": 0.1}),
    ):
        par_res = vibe_report_helpers._run_rsi_parallel_nvme(ws_v, [str(ws_v / "tests" / "test_p.py")], {}, ws_v / "tests")
    stub_eng = types.SimpleNamespace(run_benchmark_suite=lambda target_s, **_k: {"executed_pytest": False, "passed": False, "details": f"miss {target_s}"})
    v_fb: List[str] = []
    fb_res = rsi_const._run_suite_with_strict_fallback(stub_eng, ws_v, "missing_suite", True, True, v_fb)
    return {
        "snap": (bool(rb_res), f1_rest, sid not in mgr.active_snapshots, mgr.evaluate_fitness(6, 1, 5, 2, 1).verdict == FitnessVerdict.IMPROVED),
        "hg": hg_cmp,
        "loop": (rep.converged, rep.rollbacks_count, rep.final_status, rep_cyc.cycle_detected, rep_cyc.final_status),
        "chain": (ok_ch, cnt_ch == len(rep.history) + len(rep_cyc.history), tamper_ch),
        "bench": (ok_bench["executed"], ok_bench["passed"], par_res is not None and par_res["passed"], fb_res["strict_fallback_pytest"], len(v_fb)),
    }


def _run_sbfl_integration_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "ws_sbfl"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (ws / "root_helper.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts" / "m.py").write_text("def f(x):\n    return 1 / x\n", encoding="utf-8")
    mir, bt = sbfl_bridge._create_nvme_mirror(ws)
    mir_ok = ((mir / "root_helper.py").is_file(), bt.is_dir())
    sbfl_bridge.safe_rmtree(mir.parent)

    br = sbfl_bridge.SBFLPytestBridge(cwd=ws)
    sum_only = br.parse_pytest_output("2 passed, 1 failed, 1 skipped, 1 xfailed, 1 error in 0.2s", "", 1)
    recs = [sbfl_sh.CoverageRecord(test_id="t::bad", passed=False, executed_statements=["scripts/m.py:2"])]
    loc = br.extract_failure_location(sum_only, target_file_hint="scripts/m.py", coverage_records=recs)
    br._capture_hybrid_slices_if_needed(loc, None)
    with (
        _attr_ctx(sbfl_bridge, "_resolve_safe_subprocess_run", lambda: (lambda **_k: (1, "tests/t.py::ok PASSED\ntests/t.py::bad FAILED\nscripts/m.py:2: AssertionError", ""))),
        _attr_ctx(sbfl_bridge, "_collect_passed_lines_trace_fallback", lambda *_a, **_k: {("m.py", 2): 1}),
    ):
        plc = br.collect_passed_line_counts(["tests/t.py::ok"], target_file_hint="scripts/m.py")
        d_sum, d_loc = br.run_and_diagnose(["pytest", "tests/t.py"], target_file_hint="scripts/m.py")

    def _fake_run(**kw: Any) -> Tuple[int, str, str]:
        p_dir = Path(kw["env"]["PYTHONPATH"].split(os.pathsep)[0])
        (p_dir / "pass_line_counts.json").write_text('{"scripts/x.py::4": 2}', encoding="utf-8")
        (p_dir / "coverage_records.json").write_text(json.dumps([{"test_id": "t::ok", "passed": True, "executed_statements": ["scripts/x.py:4"]}]), encoding="utf-8")
        return 0, "", ""

    bat_plc = sbfl_pt.collect_passed_lines_batched(["t.py::ok"], tmp_path, _fake_run, target_file_hint="scripts/x.py")
    bat_cnt, bat_rec = sbfl_pt.collect_coverage_records_batched(["t.py::ok"], tmp_path, _fake_run, target_file_hint="scripts/x.py")
    fb_plc = sbfl_bridge._collect_passed_lines_trace_fallback(["t.py::ok"], tmp_path, tmp_path, _fake_run, "x", 10.0)

    rec_f = tmp_path / "recs.json"
    rec_f.write_text(json.dumps([{"test_id": "t1", "passed": False, "executed_statements": ["scripts/m.py:2"]}, {"test_id": "t2", "passed": True, "executed_statements": ["scripts/m.py:1"]}]), encoding="utf-8")
    rc_m = sbfl_cli.main(["--records-file", str(rec_f), "--hybrid-fl", "--cwd", str(tmp_path)])
    out_m = capsys.readouterr().out
    return {
        "mir": mir_ok,
        "sum": (sum_only.passed_count, sum_only.failed_count, sum_only.skipped_count, sum_only.xfailed_count, sum_only.error_count),
        "loc": (loc is not None and loc.line_number == 2, len(br.last_hybrid_slices) >= 1),
        "diag": (plc.get(("m.py", 2)), d_sum.failed_count, d_loc.line_number if d_loc else 0),
        "batch": ((bat_plc or {}).get(("x.py", 4)), bat_cnt is not None and len(bat_rec or []) == 1, fb_plc.get(("x.py", 4))),
        "cli": (rc_m, "hybrid_slices" in out_m, sbfl_cli._init_sbfl_scope(ws / ".staging", "l1")[0]),
    }


def _run_bmg_pool_and_runner_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str], ws: Path, pool: Any) -> Dict[str, Any]:
    tgt = ws / "scripts" / "calc.py"
    orig_b = tgt.read_bytes()
    orig_sha = hashlib.sha256(orig_b).hexdigest()
    audit_mode._restore_slot_target(tgt, orig_b, orig_sha, "scripts/calc.py")
    restore_err = _call_exc_name(audit_mode._restore_slot_target, tgt, orig_b, "0" * 64, "scripts/calc.py")

    n_slots = len(pool.slots)
    slot0 = pool._slot_queue.get(timeout=1.0)
    pool._discard_and_replace_dirty_slot(slot0)
    q_sz = pool._slot_queue.qsize()
    fut_err: concurrent.futures.Future[audit_mode.MutantOutcome] = concurrent.futures.Future()
    fut_err.set_exception(ValueError("slot crash"))
    outs, exh, err_m = audit_mode._collect_audit_futures([fut_err], 5.0, time.perf_counter())

    calls = [0]

    def _stub_pytest(_sb: Path, _tgts: Any, _bt: Path, _to: float) -> Tuple[int, float]:
        calls[0] += 1
        return (0, 0.01) if calls[0] == 1 else (1, 0.01)

    mut = mutant_gen.MutantSpec(mutant_id="M1", operator="BinOpFlip", rel_path="scripts/m.py", function_name="add", line_number=2, original_snippet="x + 2", mutated_snippet="x - 2", mutated_source="def add(x: int) -> int:\n    return x\n")
    with _attr_ctx(mut_runner, "_run_pytest_fail_fast", _stub_pytest):
        rep_miss = mut_runner.run_mutation_gate(ws, "scripts/absent.py", ["tests/test_c.py"])
        rep_doc = mut_runner.run_mutation_gate(ws, "scripts/doc_only.py", ["tests/test_c.py"])
        rep_req = mut_runner.run_mutation_gate(ws, "scripts/calc.py", ["tests/test_c.py"], require_staged=True)
        calls[0] = 0
        rep_ok = mut_runner.run_mutation_gate(ws, ".staging/scripts/m.py", ["tests/test_c.py"], max_mutants=1, shared_pool=pool)
    with _attr_ctx(mut_runner, "_run_pytest_fail_fast", lambda *_a, **_k: (1, 0.01)):
        rep_bf = mut_runner.run_mutation_gate(ws, ".staging/scripts/m.py", ["tests/test_c.py"], max_mutants=1, shared_pool=pool)

    bud_abort = mut_runner._evaluate_mutants_in_sandbox(None, "scripts/m.py", "", [mut], ["t"], tmp_path, time.perf_counter() - 5.0, 1.0, 1.0)  # type: ignore[arg-type]
    with _attr_ctx(audit_mode, "run_full_module_audit", lambda w, rel, *_a, **_k: rep_ok.model_copy(update={"target_file": rel})):
        multi = audit_mode.run_multi_module_audit(ws, [("scripts/calc.py", ["tests/test_c.py"])])

    out_map = tmp_path / "map.json"
    _gard_mod._write_out_map(str(out_map), rep_ok)
    with _attr_ctx(mut_runner, "run_mutation_gate", lambda **_k: rep_ok):
        rc_cli = _gard_mod.main(["--target-file", "scripts/m.py", "--test-targets", "t1.py,t2.py", "--json", "--out-map", str(out_map)])
    out_txt = capsys.readouterr().out

    km_pend, ex_pend = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=_SleepSubmitExecutor(_PendingResultFut(), 0.03)), [("scripts/m.py", mut)], ["t"], 5.0, 0.01, time.perf_counter())  # type: ignore[arg-type]
    p_calls = [0]

    def _stub_pool_pt(_ws: Path, _tgts: Any, _bt: Path, _to: float) -> Tuple[int, float]:
        p_calls[0] += 1
        return (0, 0.01) if p_calls[0] == 1 else (1, 0.01)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        rep_stub = audit_mode._execute_pool_audit(_StubAuditPool(ex), tmp_path, "scripts/m.py", ["add"], [mut], ["tests/t.py"], _stub_pool_pt, 0.8, 5.0, 5.0, time.perf_counter() - 999.0)  # type: ignore[arg-type]
    return {
        "slot": (tgt.read_bytes() == orig_b, restore_err, n_slots, q_sz, outs, exh, err_m),
        "gate": (rep_miss.passed, rep_doc.status, rep_doc.mutants_total, rep_req.status, rep_ok.passed, rep_ok.mutants_killed >= 1, bool(rep_ok.report_signature), rep_bf.baseline_passed, rep_bf.passed),
        "extra": (bud_abort, multi["passed"], len(multi["modules"]), rc_cli, '"PASS"' in out_txt, _gard_mod._expand_test_targets(["a.py, b.py", "c.py"]), km_pend, ex_pend, rep_stub.elapsed_sec >= 999.0),
    }


def _run_kill_matrix_streamlined_setup(tmp_path: Path, ws_pool: Path, pool: Any) -> Dict[str, Any]:
    xxe_xml = tmp_path / "xxe.xml"
    xxe_xml.write_text('<!DOCTYPE x [<!ENTITY a "1">]><testsuite/>', encoding="utf-8")
    xxe_err = _call_exc_name(extract_killing_nodeids_from_junit, xxe_xml)

    stg_dir = ws_pool / ".staging"
    muts_empty = vm._collect_mutants_for_targets(ws_pool, stg_dir, ["scripts/empty_m.py"], 1)
    st_unm = vm._resolve_kill_matrix_status(False, len(muts_empty), 0)
    muts_real = vm._collect_mutants_for_targets(ws_pool, stg_dir, ["scripts/calc.py"], 1)
    km_exh, bud_exh = vm._run_mutants_in_pool(pool, muts_real, ["tests/test_c.py"], 5.0, 0.0, time.perf_counter())
    st_fail = vm._resolve_kill_matrix_status(bud_exh, len(muts_real), len(km_exh))

    with _attr_ctx(vm, "SharedBaseNVMeWorkerPool", lambda *_a, **_k: _NonClosingPool(pool)):
        km = build_grid_kill_matrix(
            ws_pool, "G5", ["scripts/calc_km.py"], ["tests/test_calc_km.py"],
            max_mutants_per_file=1, per_mutant_timeout=10.0, total_budget_sec=20.0,
            p0_pinned=["tests/test_calc_km.py::test_pinned_dup"],
        )
    return {
        "xxe": xxe_err,
        "vac_unm": (len(muts_empty), st_unm),
        "vac_fail": (bud_exh, st_fail, len(km_exh)),
        "km": (
            km["status"], km["baseline_passed"], km["mutants_total"], km["mutants_killed"],
            "tests/test_calc_km.py::test_pinned_dup" in km["protected_nodeids"],
            "tests/test_calc_km.py::test_pinned_dup" not in km["dominated_nodeids"],
            "tests/test_calc_km.py::test_weak_dup" in km["dominated_nodeids"],
        ),
    }


def _run_grid_gardener_setup(tmp_path: Path) -> Dict[str, Any]:
    amber = select_test_portfolio_action("G5", 95, 40)
    ws_green = _build_synthetic_grid_ws(tmp_path / "green_case", g5_tests=5)
    rc_ok, out_ok, _ = call_script_main_captured(_gard_mod, ["--grid-gardener", "--audit-all-grids", "--workspace-root", str(ws_green), "--json"])
    rep_ok = json.loads(out_ok)

    ws_red = _build_synthetic_grid_ws(tmp_path / "red_case", g5_tests=16)
    rc_red, out_red, _ = call_script_main_captured(_gard_mod, ["--grid-gardener", "--grid", "G5", "--analyze", "--workspace-root", str(ws_red), "--json"])
    rep_red = json.loads(out_red)
    g5_row = rep_red["grids"][0]

    fake_cap = types.SimpleNamespace(per_grid_counts={g: 1 for g in CANONICAL_GRID_IDS}, total_tests=7, p0_count=0, contracts_covered=7, contracts_total=7, violations=["GRID_TIER_CAP_EXCEEDED:G5:l2:31>30"])
    with _attr_ctx(_gard_gt, "audit_grid_caps", lambda *_a, **_kw: fake_cap):
        cap_fail = vm._evaluate_grid_rows(ws_green, None, "G5")
    miss_err = _call_exc_name(call_script_main_captured, _gard_mod, ["--grid-gardener", "--audit-all-grids", "--workspace-root", str(tmp_path / "missing_grid_ws"), "--json"])
    return {
        "amber": (amber["zone"], amber["rho_exceeded"]),
        "green": (rc_ok, rep_ok["proposal_only"], rep_ok["passed"], _all_green_rho1(rep_ok["grids"])),
        "red": (rc_red, rep_red["proposal_only"], g5_row["zone"], g5_row["rho_exceeded"], g5_row["cap_blocked"]),
        "cap_viol": (vm._has_grid_cap_violation(["GRID_TIER_CAP_EXCEEDED:G5:l2:31>30"], ["G5"]), vm._has_grid_cap_violation(["GRID_TIER_CAP_EXCEEDED:G4:l2:31>30"], ["G5"])),
        "cap_fail": (cap_fail["passed"], cap_fail["status"], miss_err),
    }


def test_c053_c088_verify_ecosystem_and_cli_integration(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-053][C-088] Integrazione verify_ecosystem, strict_unmeasured, CoVe/TAS, CLI e GT-14 bundle."""
    got = _run_ecosystem_and_gt14_setup(tmp_path, capsys)
    assert got["doc"] == (True, "STATIC_PASS")
    assert got["unm"] == (False, 0, True, True)
    assert got["ok"] == (True, 1, "CERTIFIED_PASS")
    assert got["eco"] == (True, False, 2, True)
    assert got["cove_tas"] == (False, 1, 0, 1)
    assert got["lane_cli"] == ("l_g5", False, 0, 1)
    assert got["gt14"] == (False, True, True, 2, True)


def test_c052_c057_c058_rsi_loop_telemetry_and_snapshot_rollback(tmp_path: Path) -> None:
    """[C-052][C-057][C-058] Integrazione loop RSI, catena SHA-256, snapshot rollback e benchmark suite."""
    got = _run_loop_telemetry_and_snapshot_setup(tmp_path)
    assert got["snap"] == (True, "v1", True, True)
    assert got["hg"] == (True, False, True)
    assert got["loop"] == (True, 1, "CONVERGED_OPTIMAL", True, "HALTED_CYCLE_DETECTED")
    assert got["chain"] == (True, True, False)
    assert got["bench"] == (True, True, True, True, 1)


def test_c054_sbfl_bridge_pass_tracer_and_cli_integration(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-054] Integrazione SBFLPytestBridge, NVMe mirror, pass_tracer batched e CLI hybrid-fl."""
    got = _run_sbfl_integration_setup(tmp_path, capsys)
    assert got["mir"] == (True, True)
    assert got["sum"] == (2, 1, 1, 1, 1)
    assert got["loc"] == (True, True)
    assert got["diag"] == (1, 1, 2)
    assert got["batch"] == (2, True, 2)
    assert got["cli"] == (0, True, "l1")


def test_c055_c089_bmg_mutation_runner_pool_and_cli_integration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], _g5_real_pool: Tuple[Path, Any],
) -> None:
    """[C-055][C-089] Integrazione SharedBaseNVMeWorkerPool, run_mutation_gate, multi_module e CLI BMG."""
    ws, pool = _g5_real_pool
    got = _run_bmg_pool_and_runner_setup(tmp_path, capsys, ws, pool)
    assert got["slot"] == (True, "RuntimeError", 1, 1, [], False, "slot crash")
    assert got["gate"] == (False, "PASS", 0, "FAIL", True, True, True, False, False)
    assert got["extra"] == (([], True), True, 1, 0, True, ["a.py", "b.py", "c.py"], {}, True, True)


def test_c055_c056_lazy_kill_matrix_and_no_vacuous_pass_integration(
    tmp_path: Path, _g5_real_pool: Tuple[Path, Any],
) -> None:
    """[C-055][C-056] Integrazione Kill-Matrix lazy senza -x, XXE guard, P0 protection e no-vacuous-pass."""
    ws_pool, pool = _g5_real_pool
    got = _run_kill_matrix_streamlined_setup(tmp_path, ws_pool, pool)
    assert got["xxe"] == "ValueError"
    assert got["vac_unm"] == (0, "UNMEASURED")
    assert got["vac_fail"] == (True, "FAIL", 0)
    assert got["km"] == ("PASS", True, 1, 1, True, True, True)


def test_c056_grid_gardener_three_zone_and_rho_integration(tmp_path: Path) -> None:
    """[C-056] Integrazione Governatore 3-Zone GREEN/AMBER/RED, vincolo rho_g <= 3.0 e cap violation."""
    got = _run_grid_gardener_setup(tmp_path)
    assert got["amber"] == ("AMBER", False)
    assert got["green"] == (0, True, True, True)
    assert got["red"] == (1, True, "RED", True, True)
    assert got["cap_viol"] == (True, False)
    assert got["cap_fail"] == (False, "FAIL", "FileNotFoundError")
