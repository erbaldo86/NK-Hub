# -*- coding: utf-8 -*-
"""Zero-Mock branch tests for GT-14 probes split and Tensor-RSI co-executor split."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any, Dict, List
import uuid

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common.command_ledger import sign_report_payload
from _internal.rsi_convergence_engine import (
    gt14_bundle_builder as gb,
    gt14_probes as gp,
    gt14_pytest_probes as gpp,
)
from _internal.tensor_rsi import (
    TicketAuthError,
    co_executor as ce,
    co_executor_reports as cer,
    co_executor_tickets as cet,
    schemas,
)

pytestmark = [pytest.mark.fast]


def _snap(q_v2: float = 88.0, tests_total: int = 10, sec_v: float = 0.85) -> schemas.MetricSnapshot:
    prim = schemas.PrimaryInvariantVector(p_pass=1.0, k_mut=0.9, c_branch=0.9)
    sec = schemas.SecondaryQualityVector(v_sec_hyg=0.95, v_qual=sec_v, v_eff=sec_v, v_ste100=1.0)
    return schemas.MetricSnapshot(
        intent_track="CODE_TRACK",
        g_hard=1,
        q_v2=q_v2,
        delta_k=0,
        certification_tier="CERTIFIED_PASS",
        state_hash="a" * 64,
        primary=prim,
        secondary=sec,
        tests_total=tests_total,
        assert_count=12,
        doc_link_count=4,
        skill_count=2,
        global_branch_coverage=0.9,
    )


def _diag_inp() -> Dict[str, Any]:
    h1 = dict(hypothesis_id="H1", statement="OK1", target_ref="a.py:1", falsification_test="t1")
    h2 = dict(hypothesis_id="H2", statement="OK2", target_ref="b.py:1", falsification_test="t2")
    return {"hypotheses": [h1, h2], "scope_files": ["scripts/a.py"]}


def _fake_agv(valid: bool = True) -> SimpleNamespace:
    viols = [] if valid else [SimpleNamespace(message="bad_edit")]
    rep = SimpleNamespace(
        is_valid=valid, violations=viols, metrics={"sast_violations_count": 0 if valid else 2}
    )
    return SimpleNamespace(
        ASTGuardValidator=SimpleNamespace(validate_code_edit=lambda *_a, **_k: rep),
        _resolve_production_counterpart=lambda *_a: None,
    )


def _bundle_loaders(agv: Any) -> Dict[str, Any]:
    qb = dict(status="SUCCESS", verdict="PASS", metrics_checked=3, regressions=[], details="ok")
    pf = {"status": "HEALTHY", "issues_detected": []}
    idx = lambda **_k: SimpleNamespace(verify=lambda: {"passed": True, "status": "PASS"})
    pfc = lambda **_k: SimpleNamespace(run_full_check=lambda auto_fix=False: pf)
    return {
        "nk_session_handoff": SimpleNamespace(NKRegistryIndexer=idx),
        "nk_session_bootstrap": SimpleNamespace(PreflightHealthChecker=pfc),
        "ast_guard_validator": agv,
        "quality_baseline_manager": SimpleNamespace(check_baseline_compliance=lambda *_a, **_k: qb),
    }


def _boom(*_a: Any, **_kw: Any) -> Any:
    raise RuntimeError("probe_boom")


def _tspec(cell: schemas.PolicyCell, step: int, phase: Any, **kw: Any) -> cet.TicketTransitionSpec:
    base = dict(session_id="TRSI-DEMO-01", step_seq=step, iteration=0, phase=phase, cell=cell)
    return cet.TicketTransitionSpec(**base, baseline_sha="b" * 64, prev_tkt_sha="e" * 64, **kw)


def _run_step_seq(
    exe: ce.TensorRSICoExecutor, base_s: Any, cand_s: Any, fmap: Dict[str, str]
) -> tuple[Any, ...]:
    in_d = dict(
        classified_track="IMPROVEMENT", mission_id="M1", wave_id="W1", record_reflexion=False
    )
    o_in = exe.execute_step("intake", input_data=in_d, baseline_snapshot=base_s)
    o_d = exe.execute_step("diagnose", ticket=o_in.ticket, input_data=_diag_inp())
    o_p = exe.execute_step("propose", ticket=o_d.ticket)
    o_e = exe.execute_step(
        "evaluate", ticket=o_p.ticket, input_data={"files_map": fmap}, candidate_snapshot=cand_s
    )
    return o_in, o_d, o_p, o_e, exe.execute_step("decide", ticket=o_e.ticket)


def test_gt14_pytest_targets_and_mirror_helpers(tmp_path: Path) -> None:
    """Covers file/missing/subdir/overlay pytest targets, legacy fallback, and mirror mapping."""
    pt, st = tmp_path / "tests", tmp_path / ".staging" / "tests"
    (pt / "__pycache__").mkdir(parents=True)
    (st / "__pycache__").mkdir(parents=True)
    fa, fd, sa, sb = pt / "test_a.py", pt / "test_del.py", st / "test_a.py", st / "test_b.py"
    for fp in (fa, fd, sa, sb):
        fp.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (pt / "__pycache__" / "test_x.py").write_text("x = 1\n", encoding="utf-8")
    (st / "__pycache__" / "test_y.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".staging" / ".deleted_files.json").write_text(
        '["tests/test_del.py"]', encoding="utf-8"
    )
    sub_e, sub_h = tmp_path / "empty_sub", tmp_path / "sub_t"
    sub_e.mkdir()
    sub_h.mkdir()
    (sub_h / "test_s.py").write_text("def test_s():\n    assert 1\n", encoding="utf-8")
    (tmp_path / "backend").mkdir()

    eng, mir = SimpleNamespace(workspace_root=tmp_path), tmp_path / "mir"
    ext, env_p = str(tmp_path.parent / "o.py"), {"PYTHONPATH": "prev"}
    _, _, bt_d, _, _ = gpp._prepare_temp_ws_exec(tmp_path, st.parent, [str(sa)], env_p)
    bt_d.rmdir()
    nm = gpp._normalize_suite_dir_target(tmp_path / "tests", tmp_path / "r2", tmp_path / "s2", "t")
    nl = gpp._normalize_suite_dir_target(
        tmp_path / "r2" / "tests", tmp_path / "r2", st.parent, "tests"
    )

    assert gpp._collect_pytest_targets(fa, tmp_path) == [str(fa.resolve())]
    assert gpp._collect_pytest_targets(tmp_path / "nope", tmp_path) == []
    assert gpp._collect_pytest_targets(pt, tmp_path) == [str(sa), str(sb)]
    t_sub = (
        gpp._collect_pytest_targets(sub_e, tmp_path),
        gpp._collect_pytest_targets(sub_h, tmp_path),
    )
    assert t_sub == ([], [str(sub_h.resolve())])
    r_p = (
        gpp._resolve_benchmark_suite_path(tmp_path, eng, fa),
        gpp._resolve_benchmark_suite_path(tmp_path, eng, "tests"),
        gpp._resolve_benchmark_suite_path(tmp_path, eng, "missing_x"),
    )
    assert r_p == (fa, st.resolve(), (tmp_path / "missing_x").resolve())
    m_p = (
        gpp._map_mirror_target(str(sb), tmp_path, mir),
        gpp._map_mirror_target(str(fa), tmp_path, mir),
        gpp._map_mirror_target(ext, tmp_path, mir),
    )
    assert m_p == (str(mir / "tests" / "test_b.py"), str(mir / "tests" / "test_a.py"), ext)
    kw_s = gpp._build_nvme_mirror_kwargs(st.parent, None, st.parent)["staging_dir"]
    kw_l = gpp._build_nvme_mirror_kwargs(st.parent, "l1", None)["lane_id"]
    rel_1 = gpp._normalize_mirror_rel_targets(mir, [])
    rel_2 = gpp._normalize_mirror_rel_targets(mir, [str(mir / "tests" / "test_a.py"), ext])
    assert (kw_s, kw_l, rel_1, rel_2) == (st.parent, "l1", ["tests"], ["tests/test_a.py", ext])
    assert (nm, nl, "backend" in env_p["PYTHONPATH"], "prev" in env_p["PYTHONPATH"]) == (
        tmp_path / "tests",
        st,
        True,
        True,
    )


def test_gt14_probe_loader_and_cov_outcomes(tmp_path: Path) -> None:
    """Covers trusted probe loading, cache hit, error branches, cov JSON, and outcome formatting."""
    (tmp_path / ".staging" / "scripts").mkdir(parents=True)
    dirs = gpp._collect_trusted_probe_dirs(tmp_path / ".staging")
    assert all(".staging" not in [p.lower() for p in d.parts] for d in dirs)

    sdir = tmp_path / "scripts"
    sdir.mkdir()
    m_ok, m_bad = f"nk_p_{uuid.uuid4().hex[:8]}", f"nk_b_{uuid.uuid4().hex[:8]}"
    (sdir / f"{m_ok}.py").write_text("VALUE = 42\n", encoding="utf-8")
    (sdir / f"{m_bad}.py").write_text("def broken(:\n", encoding="utf-8")
    mod1, mod2 = gpp._load_probe_module(tmp_path, m_ok), gpp._load_probe_module(tmp_path, m_ok)
    with pytest.raises(ModuleNotFoundError):
        gpp._load_probe_module(tmp_path, f"nk_miss_{uuid.uuid4().hex[:8]}")
    with pytest.raises(SyntaxError):
        gpp._load_probe_module(tmp_path, m_bad)

    bad_j, calc_j, pct_j = tmp_path / "bad.json", tmp_path / "c.json", tmp_path / "p.json"
    bad_j.write_text("{bad", encoding="utf-8")
    c_pay = {"totals": {"num_branches": 10, "covered_branches": 9, "num_statements": 0}}
    p_t = dict(percent_branches_covered=85.0, percent_statements_covered=91.0, percent_covered=88.0)
    calc_j.write_text(json.dumps(c_pay), encoding="utf-8")
    pct_j.write_text(json.dumps({"totals": p_t}), encoding="utf-8")
    e_o = gpp._format_parsed_pytest_outcome({}, 0, tmp_path, 0.1)
    r_o = gpp._format_parsed_pytest_outcome({"passed": 1}, 1, tmp_path, 0.2)
    k_o = gpp._format_parsed_pytest_outcome({"passed": 3}, 0, tmp_path, 0.3)
    att = gpp._attach_cov_if_enabled({"passed": True}, pct_j)
    hint = gpp._extract_fail_hint("FAILED tests/test_x.py::test_a\n")
    env = gpp._build_rsi_pytest_env()

    m_chk = (mod1.VALUE, mod1 is mod2, gpp._load_probe_module(tmp_path, "json") is json)
    assert m_chk == (42, True, True)
    assert (gpp._extract_cov_totals_simple(None), gpp._extract_cov_totals_simple(bad_j)) == ({}, {})
    c_chk = (
        gpp._extract_cov_totals_simple(calc_j)["true_branch_coverage_pct"],
        att["statement_coverage_pct"],
    )
    assert c_chk == (90.0, 91.0)
    assert (e_o["passed"], e_o["tests_failed"], r_o["passed"], k_o["pass_rate_pct"]) == (
        False,
        1,
        False,
        100.0,
    )
    assert ("test_x.py::test_a" in hint, gpp._append_fail_hint(0, hint), env["PYTHONUTF8"]) == (
        True,
        "",
        "1",
    )


def test_gt14_benchmark_runner_and_qbm_live_measure(tmp_path: Path) -> None:
    """Covers benchmark runner stub/cov/error branches and QBM live measure helpers."""
    t_dir = tmp_path / "tests"
    t_dir.mkdir()
    tf = t_dir / "test_mini_ok.py"
    tf.write_text("def test_one():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    eng = SimpleNamespace(workspace_root=tmp_path)
    miss = gp.run_benchmark_suite_impl(eng, "tests/missing.py", root_dir=tmp_path)
    cmds: List[List[str]] = []

    def _stub(cmd: List[str], **_k: Any) -> SimpleNamespace:
        cmds.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="2 passed in 0.05s\n", stderr="")

    def _qbm(
        *, workspace_root: Path, with_coverage: bool = False, no_cache: bool = False
    ) -> Dict[str, Any]:
        return dict(
            unit_tests_total=3,
            unit_tests_passed=3,
            no_cache=no_cache,
            c=with_coverage,
            w=str(workspace_root),
        )

    sp_ok, sp_er = SimpleNamespace(run=_stub, DEVNULL=-1), SimpleNamespace(run=_boom, DEVNULL=-1)
    r_cov = gpp.run_benchmark_suite_core(
        gpp.BenchmarkSuiteRequest(eng, tf, tmp_path, with_coverage=True, subprocess_mod=sp_ok)
    )
    r_err = gpp.run_benchmark_suite_core(
        gpp.BenchmarkSuiteRequest(eng, tf, tmp_path, subprocess_mod=sp_er)
    )
    par = gpp._run_rsi_parallel_nvme(
        gpp.BenchmarkExecContext(tmp_path, [], tmp_path, None, SimpleNamespace(), {}, tf)
    )
    q_mod = SimpleNamespace(measure_live_pytest_metrics=_qbm)
    q_ok = gp._invoke_qbm_live_measure(tmp_path, lambda *_a, **_k: q_mod, None, no_cache=True)
    q_no = gp._invoke_qbm_live_measure(tmp_path, lambda *_a, **_k: SimpleNamespace(), None)
    q_er = gp._invoke_qbm_live_measure(
        tmp_path, lambda *_a, **_k: (_ for _ in ()).throw(ImportError("no")), None
    )

    has_br = any("--cov-branch" in p for p in cmds[0])
    assert (miss["executed"], r_cov["passed"], has_br) == (False, True, True)
    assert (r_err["executed"], "probe_boom" in r_err["details"], par) == (False, True, None)
    assert (q_ok["no_cache"], q_no, q_er) == (True, None, None)


def test_gt14_bundle_probes_diff_mut_and_error_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers AST/DAST/QBM/mutation probes, kwargs normalization, diff/mut, and error fallbacks."""
    for env_k in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(env_k, str(tmp_path))
    stg, pm = tmp_path / ".staging", tmp_path / ".staging" / "scripts" / "m.py"
    (stg / "scripts" / "schemas").mkdir(parents=True)
    (tmp_path / "tests").mkdir(parents=True)
    (tmp_path / ".agents" / "skills" / "sk1").mkdir(parents=True)
    (tmp_path / ".agents" / "skills" / "sk1" / "SKILL.md").write_text("# sk\n", encoding="utf-8")
    (tmp_path / "tests" / "test_mod_fast.py").write_text(
        "def test_a():\n    assert True\n", encoding="utf-8"
    )
    ps, po = stg / "scripts" / "schemas" / "s.py", stg / "x.py"
    for fp in (pm, ps, po):
        fp.write_text("X = 1\n", encoding="utf-8")

    a_ok = gb._run_ast_guard_probe(tmp_path, stg, lambda *_a, **_k: _fake_agv(True))
    a_bad = gb._run_ast_guard_probe(tmp_path, stg, lambda *_a, **_k: _fake_agv(False))
    a_err = gb._run_ast_guard_probe(tmp_path, stg, _boom)
    a_emp = gb._run_ast_guard_probe(tmp_path / "no", stg / "no", _boom)

    d_err, d_rep_n = gb._exec_dast_overlay_uncached(tmp_path, stg, _boom, None, True)
    d_run, _ = gb._run_dast_probe(tmp_path, stg, True, _boom, strict_verify=True)
    pt_d = {"executed": True, "tests_passed": 4, "tests_total": 4, "duration_s": 0.2}
    pt_d["true_branch_coverage_pct"] = 91.0
    lf, _ = gb._extract_bench_live_fields(
        {"tests_passed": 4, "tests_total": 4}, gb._build_dast_test_report({"pytest": pt_d})
    )
    qb_m = gb._run_quality_baseline_probe(
        tmp_path, stg, {}, None, lambda *_a, **_k: SimpleNamespace()
    )
    qb_e = gb._run_quality_baseline_probe(tmp_path, stg, {}, None, _boom)

    tgs = SimpleNamespace(
        load_manifest=lambda _r: {},
        map_script_to_grid=lambda r, _m: "mod" if r == "scripts/m.py" else None,
    )
    b_res = {
        "status": "PASS",
        "passed": True,
        "modules": [{"mutants_total": 4, "mutants_killed": 4}],
    }
    b_ok = SimpleNamespace(run_multi_module_audit=lambda *_a, **_k: b_res)
    b_z = SimpleNamespace(
        run_multi_module_audit=lambda *_a, **_k: {"modules": [{"mutants_total": 0}]}
    )
    ld_ok = lambda _r, n, **_k: tgs if n == "platform_runner" else b_ok
    ld_z = lambda _r, n, **_k: tgs if n == "platform_runner" else b_z
    m_ok = gb._run_bundle_mutation_audit(tmp_path, stg, [pm, ps, po], ld_ok, None)
    m_z = gb._run_bundle_mutation_audit(tmp_path, stg, [pm], ld_z, None)
    m_e = gb._run_bundle_mutation_audit(tmp_path, stg, [po], lambda _r, n, **_k: tgs, None)
    m_er = gb._run_bundle_mutation_audit(tmp_path, stg, [pm], _boom, None)

    c_ns = gb.BundleDiffMutContext(tmp_path, stg, True, False, False, None, None, _boom)
    c_em = gb.BundleDiffMutContext(tmp_path, tmp_path / "no", True, True, False, None, None, _boom)
    c_tm = gb.BundleDiffMutContext(tmp_path, stg, True, True, False, None, None, _boom)
    ve = SimpleNamespace(verify_ecosystem=lambda **kw: {"ok": True, "kw": kw})
    vs = gb.BundleVerifyRequest(ve, tmp_path, False)
    vx = gb.BundleVerifyRequest(ve, tmp_path, True, diff_aware=True, profile="code_rsi")
    rp = gb.run_registry_and_preflight_probes(tmp_path, stg, None, _boom)

    r_ast = (
        a_ok["passed"],
        a_bad["passed"],
        a_bad["sast_critical"],
        "error" in a_err,
        a_emp["skipped"],
    )
    r_dast = (
        d_err["status"],
        d_rep_n,
        d_run["status"],
        lf["pytest_duration_s"],
        lf["true_branch_coverage_pct"],
    )
    r_qb = (qb_m["status"], qb_e["status"], gb._pick_effective_dast_report(False, None, "ext.json"))
    r_mut = (m_ok["kill_rate"] if m_ok else 0, m_z, m_e, m_er["status"] if m_er else "")
    r_dm = (
        gb._auto_resolve_bundle_diff_and_mut(c_ns),
        gb._auto_resolve_bundle_diff_and_mut(c_em),
        gb._auto_resolve_bundle_diff_and_mut(c_tm),
    )
    r_v = (
        gb._invoke_rsi_verify_for_bundle(vs)["ok"],
        gb._invoke_rsi_verify_for_bundle(vx)["ok"],
        rp["registry_verify"]["status"],
        rp["preflight_check"]["status"],
    )
    assert r_ast == (True, False, 6, True, True)
    assert r_dast == ("ERROR", None, "ERROR", 0.2, 91.0)
    assert r_qb == ("MISSING", "ERROR", "ext.json")
    assert r_mut == (1.0, None, None, "ERROR")
    assert r_dm == ((False, None), (True, None), (False, None))
    assert r_v == (True, True, "ERROR", "ERROR")


def test_gt14_bundle_emission_pass_and_rsi_error(tmp_path: Path) -> None:
    """Covers emit_gt14_bundle_impl happy path, default rsi_verify hook, and rsi_verify error."""
    (tmp_path / ".staging" / "scripts").mkdir(parents=True)
    (tmp_path / "nk_tracking").mkdir(parents=True)
    (tmp_path / "nk_tracking" / "quality_baseline.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    out_ok, out_er = tmp_path / "b_ok.json", tmp_path / "b_err.json"
    ld = _bundle_loaders(_fake_agv(True))
    bench = {"executed": True, "tests_passed": 5, "tests_failed": 0, "tests_total": 5}
    res_v = {"passed": True, "delta_k": 0, "fitness_q": 100.0, "checks": {"benchmark_suite": bench}}
    eng = SimpleNamespace(workspace_root=tmp_path, verify_ecosystem=lambda **_k: res_v)
    ld_fn = lambda _r, n, **_k: ld[n]
    b_ok = gp.emit_gt14_bundle_impl(
        eng, tmp_path, output_path=out_ok, probe_hooks={"load_probe": ld_fn}
    )
    b_er = gp.emit_gt14_bundle_impl(
        eng, tmp_path, output_path=out_er, probe_hooks={"load_probe": ld_fn, "rsi_verify": _boom}
    )
    q_in = {"unit_tests_passed": 2, "unit_tests_total": 2, "pytest_duration_s": 0.1}
    q_in.update({"true_branch_coverage_pct": 90.0, "statement_coverage_pct": 90.0})
    qr = gp._format_qbm_as_test_report(q_in)
    qb_pass = json.loads(out_ok.read_text(encoding="utf-8"))["probes"]["quality_baseline"]["passed"]
    nc_ok = gp._supports_no_cache_kwarg(lambda *, no_cache=False: no_cache)
    assert (b_ok["passed"], qb_pass, b_er["passed"], b_er["probes"]["rsi_verify"]["status"]) == (
        True,
        True,
        False,
        "ERROR",
    )
    assert (gp._has_cov_metrics(qr), gp._needs_live_cov_measure(True, None), nc_ok) == (
        True,
        True,
        True,
    )


def test_co_executor_strict_reports_and_validation_helpers(tmp_path: Path) -> None:
    """Covers strict external report HMAC verification, confinement, kwargs, and gate helpers."""
    bad_f, list_f = tmp_path / "bad.json", tmp_path / "list.json"
    bad_f.write_text("{bad", encoding="utf-8")
    list_f.write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "ok.py").write_text("x = 1\n", encoding="utf-8")

    for pay, rx in (
        ({"test_report": {"passed": True}}, "TIER_B_STRICT_BLOCKED"),
        ({"sast_report": tmp_path / "missing.json"}, "assente"),
        ({"sast_report": bad_f}, "JSON strict"),
        ({"sast_report": list_f}, "dict JSON"),
        ({"sast_report": {"passed": True}}, "HMAC"),
    ):
        with pytest.raises(TicketAuthError, match=rx):
            cer._verify_strict_external_reports(tmp_path, pay)

    signed = sign_report_payload("sast", {"passed": True, "sast_critical": 0}, repo_root=tmp_path)
    sf = tmp_path / "signed.json"
    sf.write_text(json.dumps(signed), encoding="utf-8")
    cer._verify_strict_external_reports(tmp_path, {"sast_report": signed})
    cer._verify_strict_external_reports(tmp_path, {"sast_report": sf})

    cell = schemas.build_policy_cell(
        tmp_path, "IMPROVEMENT", tokens_override=40_000, steps_override=4
    )
    kw = cer._build_eval_ro_kwargs(
        tmp_path, cell, {"with_coverage": True, "sast_report": signed}, "l_one", None, True
    )
    bp = schemas.ParetoDecisionResult(
        verdict="ACCEPT_PARETO_STRICT",
        accepted=True,
        tier_stopped_at=2,
        directional_projection=0.05,
        min_effect=0.005,
        delta_secondary=(0.0, 0.05, 0.0, 0.0),
        rationale="ok",
    )
    blk = cer._apply_gate2_block(
        bp, {"rsi_gate_2_verdict": {"passed": False, "action": "TARGETED_REPLAN"}}
    )

    for fn, exc_t, rx in (
        (
            lambda: cer._confine_target_files(tmp_path, ["../escape.py"]),
            TicketAuthError,
            "traversal",
        ),
        (
            lambda: cer._resolve_intake_track({"classified_track": "NOPE"}),
            TicketAuthError,
            "valido",
        ),
        (lambda: cer._load_cli_input(str(list_f)), ValueError, "oggetto JSON"),
        (
            lambda: cer._load_cli_input('{"baseline_snapshot": {}}'),
            TicketAuthError,
            "ORACLE_BYPASS",
        ),
        (
            lambda: cer._resolve_eval_tier_b_strict(True, {}, _snap()),
            TicketAuthError,
            "TIER_B_STRICT",
        ),
        (
            lambda: cer._assert_decide_tier_b_strict(True, {}, {"tier_b_strict": False}),
            TicketAuthError,
            "REQUIRED",
        ),
    ):
        with pytest.raises(exc_t, match=rx):
            fn()

    r_l = (
        cer._resolve_lane_id("l_one"),
        cer._normalize_lane_opt("l_one"),
        cer._merge_lane_input({}, "l_one"),
    )
    r_c = (
        cer._confine_target_files(tmp_path, ["ok.py"]),
        cer._resolve_intake_track({"prompt": "fix bug"}),
    )
    r_i = (
        cer._load_cli_input(None),
        cer._load_cli_input('{"a": 1}'),
        kw["with_coverage"],
        kw["allow_injected_test_report"],
    )
    r_g = (
        cer._resolve_intake_baseline(tmp_path, cell, {}, True, None),
        cer._eval_step_status(True),
        cer._eval_step_status(False),
        blk.accepted,
    )
    r_d = (
        cer._decide_output_status("HALT_EPISTEMIC_CONFLICT", False),
        cer._decide_output_status("CONVERGED_OPTIMAL", True),
        cer._decide_output_status("ACCEPT_PARETO_STRICT", True),
        cer._decide_output_status("REJECT_TIER2_NO_GAIN", False),
    )
    assert r_l == ("l_one", "l_one", {"lane_id": "l_one"})
    assert r_c == ([(tmp_path / "ok.py").resolve()], "IMPROVEMENT")
    assert r_i == ({}, {"a": 1}, True, False)
    assert r_g == (None, "OK", "HALT", False)
    assert r_d == ("HALT", "CONVERGED_OPTIMAL", "OK", "REJECT")


def test_co_executor_toctou_ticket_carry_and_proposals(tmp_path: Path) -> None:
    """Covers TOCTOU staging checks, fail-closed commit, ticket carry/reset, and proposals."""
    ws = tmp_path / "repo_t"
    (ws / ".staging").mkdir(parents=True)
    kp = tmp_path / "k_prop.key"
    cell = schemas.build_policy_cell(ws, "IMPROVEMENT", tokens_override=40_000, steps_override=4)

    t1 = cet._next_ticket(
        None,
        _tspec(
            cell,
            1,
            "PROPOSE",
            hyp_sha="c" * 64,
            op="SURGICAL_LOCAL_PATCH",
            pred_p=0.75,
            seed_dig="s1",
            stg_sha="d" * 64,
        ),
    )
    t2 = cet._next_ticket(t1, _tspec(cell, 2, "EVALUATE"))
    t3 = cet._next_ticket(t2, _tspec(cell, 3, "DIAGNOSE", hyp_sha="1" * 64, reset_iter=True))

    sha = cer.compute_staging_manifest_sha256(ws)
    ok_sha = cer._verify_decide_staging_toctou(
        ws, t1, {"candidate_id": "c1", "materializer_info": {"pre_staging_sha256": sha}}
    )
    bad_mat = {"candidate_id": "c1", "materializer_info": {"pre_staging_sha256": "0" * 64}}
    for fn in (
        lambda: cer._verify_decide_staging_toctou(ws, t1, bad_mat),
        lambda: cer._verify_decide_staging_toctou(ws, t1, {}),
        lambda: cer._commit_candidate_fail_closed(ws, t1, {"candidate_id": "../bad"}, sha),
    ):
        with pytest.raises(TicketAuthError, match="TOCTOU_STAGING_MISMATCH"):
            fn()

    p_in = {"grid_id": "G5", "tests_count": 10}
    pc = cet.ProposeProposalContext(
        ws, kp, t1, {"clade_id": "default"}, cell, p_in, ["scripts/a.py"], _snap(), [], "0" * 64
    )
    cw, ex = cet._propose_prior_and_cold_warm(pc)
    meta = cet._merge_v4_meta({}, {"mission_id": "M9", "wave_id": "W2", "record_reflexion": True})
    cd = cell.model_dump()
    s_cv = cet._status_from_state_dict(
        "TRSI-X",
        {
            "policy_cell": cd,
            "phase": "RECORDED",
            "pareto_decision": {"verdict": "CONVERGED_OPTIMAL"},
        },
    )
    s_ab = cet._status_from_state_dict("TRSI-Y", {"policy_cell": cd, "phase": "ABORTED"})

    assert (t2.selected_operator, t2.hypothesis_hash_sha256) == ("SURGICAL_LOCAL_PATCH", "c" * 64)
    assert (t3.selected_operator, t3.hypothesis_hash_sha256) == (None, "1" * 64)
    assert (
        ok_sha == sha,
        bool(cw.selected_operator),
        bool(ex and "test_portfolio_action" in ex),
    ) == (True, True, True)
    assert (meta["record_reflexion"], s_cv.status, s_ab.status) == (
        True,
        "CONVERGED_OPTIMAL",
        "HALT",
    )


def test_co_executor_full_fsm_lifecycle_and_reject_cli(tmp_path: Path) -> None:
    """Covers real T0..T5 lifecycle, conservation reject loop, novelty duplicate, abort, Z3, CLI."""
    ws = tmp_path / "repo_fsm"
    (ws / ".staging").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    kp = tmp_path / "tensor_fsm.key"
    exe = ce.TensorRSICoExecutor(workspace_root=ws, key_path=kp)
    lane_exe = ce.TensorRSICoExecutor(workspace_root=ws, key_path=kp, lane_id="l_demo")

    st0 = exe.execute_step("status")
    base_s, cand_s, drop_s = _snap(86.0, 10, 0.80), _snap(96.0, 10, 0.95), _snap(95.0, 5, 0.95)
    o_in, _, o_p, o_e, o_dec = _run_step_seq(exe, base_s, cand_s, {"scripts/a.py": "x = 2\n"})
    st_a = exe.execute_step("status")
    o_rec = exe.execute_step("record", ticket=o_dec.ticket)
    st_t = exe.execute_step("status", ticket=o_rec.ticket)

    with pytest.raises(TicketAuthError, match="LANE_TICKET_MISMATCH"):
        lane_exe._assert_ticket_lane({"lane_id": "other"})

    _, _, _, _, r_dec = _run_step_seq(exe, base_s, drop_s, {"scripts/a.py": "v = 1\n"})
    r_d1 = exe.execute_step("diagnose", ticket=r_dec.ticket, input_data=_diag_inp())
    r_p1 = exe.execute_step("propose", ticket=r_d1.ticket)
    with pytest.raises(TicketAuthError, match="Transizione FSM vietata"):
        exe.execute_step("decide", ticket=r_p1.ticket)
    with pytest.raises(TicketAuthError, match="NoveltyGate"):
        exe.execute_step(
            "evaluate",
            ticket=r_p1.ticket,
            input_data={"files_map": {"scripts/a.py": "v = 1\n"}},
            candidate_snapshot=drop_s,
        )
    r_ab = exe.execute_step("abort", ticket=r_p1.ticket)
    o_z3 = exe.execute_step(
        "intake",
        input_data={"classified_track": "IMPROVEMENT", "acs_zone": "Z3", "record_reflexion": False},
        baseline_snapshot=base_s,
    )

    c_ro = schemas.build_policy_cell(ws, "CONTROL", tokens_override=40_000, steps_override=4)
    t_ro = cet._next_ticket(
        None, cet.TicketTransitionSpec("TRSI-RO-01", 1, 0, "DIAGNOSE", c_ro, "a" * 64, "0" * 64)
    )
    with pytest.raises(TicketAuthError, match="MISSING_BASELINE_SNAPSHOT"):
        ce.handle_decide(ws, kp, t_ro, {}, c_ro, {}, lambda *_a: "a" * 64, lambda *_a: "a" * 64)
    with pytest.raises(TicketAuthError, match="MISSING_BASELINE_SNAPSHOT"):
        ce.handle_record(ws, kp, t_ro, {}, c_ro)

    rc_ok = ce.run_tensor_cli(["--step", "status", "--root", str(ws), "--json"])
    rc_ln = ce.run_tensor_cli(["--step", "lane-list", "--root", str(ws), "--json"])
    rc_er = ce.run_tensor_cli(
        ["--step", "intake", "--root", str(ws), "--input", '{"baseline_snapshot": {}}', "--json"]
    )
    assert (st0.status, st0.phase, st_a.phase, st_t.phase) == ("HALT", "NONE", "DECIDE", "RECORDED")
    assert (
        o_p.cold_warm is not None,
        o_e.status,
        o_dec.status,
        o_rec.phase,
        (ws / "nk_tracking" / "tensor_rsi_ledger.jsonl").is_file(),
    ) == (True, "OK", "OK", "RECORDED", True)
    assert (
        r_dec.status,
        r_d1.iteration,
        r_ab.status,
        r_ab.phase,
        o_z3.status,
        rc_ok,
        rc_ln,
        rc_er,
    ) == ("REJECT", 1, "HALT", "ABORTED", "HALT", 0, 0, 2)


def test_r1_m2_eval_ro_from_input_all_gate_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M2 mutation killers for co_executor_reports._eval_ro_from_input."""
    ws = tmp_path / "ro_eval_ws"
    (ws / ".staging").mkdir(parents=True)
    cell = schemas.build_policy_cell(ws, "IMPROVEMENT", tokens_override=40_000, steps_override=4)

    cases = [
        (_snap(), {"checks": {"quality_diff_and_frontend": {"passed": True}}}, True),
        (_snap().model_copy(update={"sast_critical": 1}), {"checks": {}}, False),
        (_snap().model_copy(update={"contract_violations": 1}), {"checks": {}}, False),
        (_snap().model_copy(update={"invalid_json": 1}), {"checks": {}}, False),
        (_snap().model_copy(update={"mojibake": 1}), {"checks": {}}, False),
        (_snap(), {"checks": {"quality_diff_and_frontend": {"passed": False}}}, False),
    ]
    idx = {"i": 0}

    def _fake_eval(_root: Path, **_kw: Any) -> tuple[Any, dict[str, Any]]:
        s_obj, raw_d, _ = cases[idx["i"]]
        idx["i"] += 1
        return s_obj, raw_d

    monkeypatch.setattr(cer, "evaluate_ecosystem_ro", _fake_eval)
    for _s, _r, exp_ok in cases:
        got_snap, got_ok = cer._eval_ro_from_input(ws, cell, {})
        assert got_snap is not None and got_ok is exp_ok
