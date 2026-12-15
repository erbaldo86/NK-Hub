# -*- coding: utf-8 -*-
"""WS-7a L1 Fast Suite: Anti-Goodhart AST, Blind Verifier Panel, QBM v4.1 e 3 Facciate _boot."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

import ast_guard_validator as agv
import quality_baseline_manager as qbm
import rsi_convergence_engine as rsi
from tests.conftest import call_script_main_captured
from tests.fakes.sovereign_fakes import FakeSubprocessResult

pytestmark = [pytest.mark.fast, pytest.mark.grid_g5]

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.fast
def test_ws7a_qd_test_helper_max_loc_and_mega_runner() -> None:
    """QD-TEST-HELPER-MAX-LOC blocca helper > 50 LOC e _run_*/_ext_* mega-runner."""
    big_helper = "def _big_setup():\n" + "".join(f"    v{i} = {i}\n" for i in range(52)) + "    return 1\n"
    mega_run = "def _run_case():\n" + "".join(f"    a{i} = {i}\n" for i in range(26)) + "    return {'ok': True}\n"
    mega_ext = "def _ext_pack():\n    return (1, 2)\n"
    src = f"{big_helper}{mega_run}{mega_ext}def test_ok():\n    assert 1 == 1\n"
    viols = agv.collect_anti_goodhart_violations(ast.parse(src), filename="tests/test_x.py", rel_path="tests/test_x.py", source_code=src)
    syms = {(v["rule_id"], v["symbol_name"]) for v in viols}
    assert ("QD-TEST-HELPER-MAX-LOC", "_big_setup") in syms
    assert ("QD-TEST-HELPER-MAX-LOC", "_run_case") in syms
    assert ("QD-TEST-HELPER-MAX-LOC", "_ext_pack") in syms


@pytest.mark.fast
def test_ws7a_qd_test_assert_wrapper_and_packed_assert() -> None:
    """QD-TEST-ASSERT-WRAPPER e QD-TEST-PACKED-ASSERT rilevano _must, _assert_eq e tuple > 6."""
    src = (
        "def _must(cond):\n    if not cond:\n        raise AssertionError('bad')\n"
        "def _assert_eq(a, b):\n    assert a == b\n"
        "def _pack7():\n    return {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7}\n"
        "def test_bad():\n"
        "    assert (1, 2, 3, 4, 5, 6, 7) == (1, 2, 3, 4, 5, 6, 7)\n"
        "    got = _pack7()\n"
        "    assert got == {}\n"
    )
    viols = agv.collect_anti_goodhart_violations(ast.parse(src), filename="tests/test_y.py", rel_path="tests/test_y.py", source_code=src)
    by_rule = {v["rule_id"] for v in viols}
    assert "QD-TEST-ASSERT-WRAPPER" in by_rule
    assert "QD-TEST-PACKED-ASSERT" in by_rule
    wrap_syms = {v["symbol_name"] for v in viols if v["rule_id"] == "QD-TEST-ASSERT-WRAPPER"}
    assert wrap_syms == {"_must", "_assert_eq"}
    dict_src = "def test_dict_pack():\n    assert {'a': (1, 2, 3, 4), 'b': (5, 6, 7, 8)} == {'a': (1, 2, 3, 4), 'b': (5, 6, 7, 8)}\n"
    dict_viols = agv.collect_anti_goodhart_violations(ast.parse(dict_src), filename="tests/test_dp.py", rel_path="tests/test_dp.py", source_code=dict_src)
    assert any(v["rule_id"] == "QD-TEST-PACKED-ASSERT" for v in dict_viols)


@pytest.mark.fast
def test_ws7a_transitive_patch_ops_and_monkeypatch_cap() -> None:
    """count_transitive_patch_ops rileva CM, MonkeyPatch.context, setattr, os.environ e sys.modules."""
    src = (
        "def _attr_ctx(obj, k, v):\n    setattr(obj, k, v)\n    delattr(obj, k)\n"
        "def _env_ctx():\n    os.environ['A'] = '1'\n    os.environ.pop('A', None)\n"
        "def _sys_mod_ctx():\n    sys.modules['m'] = None\n"
        "def test_clean_mp(monkeypatch):\n    monkeypatch.setattr(object, 'x', 1)\n    assert True\n"
        "def test_over_cap(monkeypatch):\n"
        "    with _attr_ctx(object, 'a', 1):\n        with _env_ctx():\n            with _sys_mod_ctx():\n                pass\n"
        "    with MonkeyPatch.context() as mp:\n        mp.setattr(object, 'b', 2)\n        mp.setenv('B', '2')\n"
        "    monkeypatch.setattr(object, 'c', 3)\n    monkeypatch.delenv('C', raising=False)\n    setattr(object, 'd', 4)\n"
        "    assert True\n"
    )
    counts = agv.count_transitive_patch_ops(ast.parse(src))
    assert counts["per_test"]["test_clean_mp"] == 1
    assert counts["per_test"]["test_over_cap"] == 11
    assert counts["total_mock_refs"] == 12
    viols = agv.collect_anti_goodhart_violations(ast.parse(src), filename="tests/test_mp.py", rel_path="tests/test_mp.py", source_code=src)
    assert [v["symbol_name"] for v in viols if v["rule_id"] == "QD-TEST-MONKEYPATCH-CAP"] == ["test_over_cap"]


@pytest.mark.fast
def test_ws7a_quality_diff_broad_and_host_coupling_unexempted() -> None:
    """Broadening anti-megatest su tutti i tests/**/test_*.py e rimozione esenzioni host_coupling."""
    from _internal.ast_guard_validator import quality_diff_rules as qdr

    pre_t = "def test_a():\n    assert 1 == 1\n"
    post_t = "def _must(c):\n    if not c:\n        raise AssertionError('x')\ndef test_a():\n    _must(True)\n"
    viols = agv.check_python_quality_diff(pre_t, post_t, "tests/unit/test_custom_any.py")
    assert any(v.rule_id == "QD-TEST-ASSERT-WRAPPER" for v in viols)

    hc_handoff = qdr.find_host_coupling_violations("x = 1", "p = 'antigravity/brain/log'", "scripts/nk_session_handoff/x.py")
    hc_tools = qdr.find_host_coupling_violations("x = 1", "p = '.gemini/antigravity/cfg'", "scripts/nk_transcript_tools/x.py")
    assert len(hc_handoff) == 1 and hc_handoff[0].rule_id == "QD-HOST-COUPLING"
    assert len(hc_tools) == 1 and hc_tools[0].rule_id == "QD-HOST-COUPLING"


@pytest.mark.fast
def test_ws7a_audit_tests_cli_flag_catches_backlog_and_passes_clean(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--audit-tests rileva debito Goodhart su pre==post e ritorna 0 su file puliti."""
    t_dir = tmp_path / "tests"
    t_dir.mkdir()
    bad_f = t_dir / "test_debt.py"
    bad_f.write_text("def _must(x):\n    raise AssertionError(x)\ndef test_x():\n    assert (1, 2, 3, 4, 5, 6, 7) == (1, 2, 3, 4, 5, 6, 7)\n", encoding="utf-8")
    rc_bad = agv.main(["--target", str(bad_f), "--audit-tests", "--json"])
    out_bad = json.loads(capsys.readouterr().out)
    assert rc_bad == 1 and out_bad["quality_diff_violations"] >= 2

    clean_f = t_dir / "test_clean.py"
    clean_f.write_text("def test_ok():\n    val = 2 + 3\n    assert val == 5\n", encoding="utf-8")
    rc_ok = agv.main(["--target", str(clean_f), "--audit-tests", "--json"])
    out_ok = json.loads(capsys.readouterr().out)
    assert rc_ok == 0 and out_ok["quality_diff_violations"] == 0


@pytest.mark.fast
def test_ws7a_blind_panel_gate6_and_fitness_v2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Gate 6 verifica blind_panel_report HMAC 'blind_panel' e propaga blind_panel_passed in Q_v2."""
    from _internal.nk_common.command_ledger import ensure_report_signing_hmac_key

    key_p = tmp_path / "hmac.key"
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    ensure_report_signing_hmac_key(key_p)

    vec = rsi.RSIDefectVector(tests_passed=10, tests_total=10, tests_failed=0)
    q_fail = rsi.compute_fitness_v2(vec, has_python_diff=False, blind_panel_passed=False)
    assert q_fail["g_hard"] == 0 and "blind_panel_passed==1" in q_fail["failed_hard_gates"]

    rep_p = tmp_path / "panel_fail.json"
    rsi.run_blind_panel_aggregate_cli(
        [{"verdict": "FAIL", "blocking_count": 1, "findings": [{"severity": "BLOCKING", "detail": "bug"}], "confidence": 0.9}],
        min_quorum=2, out_report=rep_p, workspace_root=tmp_path,
    )
    eng = rsi.RSIConvergenceEngine(workspace_root=tmp_path)
    eco = eng.verify_ecosystem(root_dir=tmp_path, blind_panel_report=rep_p)
    assert eco["passed"] is False and eco["checks"]["blind_verifier_panel"]["passed"] is False
    assert "blind_panel_passed==1" in eco["failed_hard_gates"]


@pytest.mark.fast
def test_ws7a_rsi_cli_blind_panel_and_tri_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Verifica RSI CLI --blind-panel-prepare, --blind-panel-aggregate, --tri-pass e --help."""
    from _internal.nk_common.command_ledger import ensure_report_signing_hmac_key

    key_p = tmp_path / "hmac.key"
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    ensure_report_signing_hmac_key(key_p)

    rc_prep = rsi.run_rsi_cli(["--blind-panel-prepare", "--spec-summary", "Clean spec", "--changed-files", "scripts/a.py", "--reviewers", "2"])
    prep_out = json.loads(capsys.readouterr().out)
    assert rc_prep == 0
    assert prep_out["status"] == "PREPARED"
    assert len(prep_out["prompts"]) == 2

    v_file = tmp_path / "verdicts.json"
    v_file.write_text(json.dumps([{"verdict": "PASS", "blocking_count": 0, "findings": []}, {"verdict": "PASS", "blocking_count": 0, "findings": []}]), encoding="utf-8")
    out_rep = tmp_path / "out_panel.json"
    rc_agg = rsi.run_rsi_cli(["--root", str(tmp_path), "--blind-panel-aggregate", str(v_file), "--min-quorum", "2", "--out-panel-report", str(out_rep)])
    agg_out = json.loads(capsys.readouterr().out)
    assert rc_agg == 0
    assert agg_out["panel_verdict"] == "PASS"
    assert agg_out["report_signature"]["domain"] == "blind_panel"

    from _internal.rsi_convergence_engine import engine as rsi_eng

    help_out = rsi_eng._build_rsi_parser().format_help()
    assert "--blind-panel-prepare" in help_out
    assert "--blind-panel-aggregate" in help_out
    assert "--blind-panel-report" in help_out
    assert "--tri-pass" in help_out


@pytest.mark.fast
def test_ws7a_gt14_live_density_and_profile_bounds(tmp_path: Path) -> None:
    """Verifica monkeypatch_density in GT-14 e profile_bounds v4.1."""
    from _internal.rsi_convergence_engine import gt14_probes

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_one.py").write_text("def test_one(monkeypatch):\n    monkeypatch.setenv('X', '1')\n    assert True\n", encoding="utf-8")
    probes = {"rsi_verify": {"checks": {"benchmark_suite": {"executed": True, "tests_passed": 1, "tests_failed": 0, "tests_total": 1}}}}
    cur_m, live_ok, _ = gt14_probes._extract_probe_live_metrics(tmp_path, tmp_path / ".staging", probes, None, False)
    assert live_ok is True
    assert cur_m["monkeypatch_density"] == 1.0

    hub_b = qbm.get_profile_bounds("hub_lean", "4.1")
    ext_b = qbm.get_profile_bounds("external_app", "4.1")
    assert hub_b["tests_floor"] == 120
    assert hub_b["statement_coverage_floor"] == 92.0
    assert hub_b["branch_coverage_floor"] == 85.0
    assert ext_b["tests_floor"] == 1
    assert ext_b["tests_ceil"] == 100000
    assert ext_b["monkeypatch_density_mandatory"] is False


@pytest.mark.fast
def test_ws7a_qbm_benchmark_density_and_guards_ratchet_v41(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """measure_live_pytest_metrics calcola monkeypatch_density e guards_ratchet accetta '4.1' + browser_e2e."""
    from _internal.win32_2pc_engine import guards_ratchet as gr

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_s.py").write_text("def test_s():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    monkeypatch.setattr(qbm, "subprocess", SimpleNamespace(DEVNULL=-1, run=lambda *_a, **_k: FakeSubprocessResult(returncode=0, stdout="1 passed in 0.05s")))
    live = qbm.measure_live_pytest_metrics(tmp_path, include_staging=False, no_cache=True)
    assert live["total_golden_tests"] == 1 and live["monkeypatch_density"] == 0.0

    pre = gr._prepare_preloaded_for_stg_v3({"schema_version": 4}, {"schema_version": "4.1"}, 100.0)
    assert pre["schema_version"] == "4.1"
    assert gr._has_sub_report_failure({"profile": "evaluator", "browser_e2e": {"executed": True, "passed": False}}) is True
    assert gr._has_sub_report_failure({"profile": "evaluator", "browser_e2e": {"executed": True, "passed": True}}) is False


@pytest.mark.fast
def test_ws7a_owned_facades_boot_isolation() -> None:
    """Le 4 facciate migrate a _boot.py espongono i simboli chiave ed eseguono --help senza errori."""
    facades = ("scripts/ast_guard_validator.py", "scripts/rsi_convergence_engine.py", "scripts/quality_baseline_manager.py", "scripts/platform_runner.py")
    for rel in facades:
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        has_boot = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "boot_facade" for n in ast.walk(tree))
        assert has_boot is True
    rc_a, out_a, _ = call_script_main_captured(agv, ["--help"])
    rc_r, out_r, _ = call_script_main_captured(rsi, ["--help"])
    rc_q, out_q, _ = call_script_main_captured(qbm, ["--help"])
    assert (rc_a, rc_r, rc_q) == (0, 0, 0)
    assert "usage:" in out_a.lower()
    assert "usage:" in out_r.lower()
    assert "usage:" in out_q.lower()
    assert "audit_blind_panel_report_payload" in rsi._LAZY_EXPORT_MAP
    assert "SCHEMA_VERSION_V4_1" in qbm._LAZY_EXPORT_MAP
    assert "collect_test_audit_violations" in agv._LAZY_EXPORT_MAP


@pytest.mark.fast
def test_ws7a_fixture_closure_direct_mut_lambda_and_for_pack() -> None:
    """Verifica chiusura @pytest.fixture LOC/patch, mutazioni sys.platform, lambda table >8 e for-assert >6."""
    big_fix = "import pytest\nimport sys\n@pytest.fixture\ndef _big_fx():\n" + "".join(f"    v{i} = {i}\n" for i in range(52)) + "    return 1\n"
    src_fx = f"{big_fix}@pytest.fixture\ndef mut_fx():\n" + ("    sys.platform = 'linux'\n" * 11) + "    return 1\ndef test_fx(mut_fx):\n    assert mut_fx == 1\n"
    v_fx = agv.collect_anti_goodhart_violations(ast.parse(src_fx), filename="tests/test_fx.py", rel_path="tests/test_fx.py", source_code=src_fx)
    r_fx = {(v["rule_id"], v["symbol_name"]) for v in v_fx}
    assert ("QD-TEST-HELPER-MAX-LOC", "_big_fx") in r_fx
    assert ("QD-TEST-MONKEYPATCH-CAP", "test_fx") in r_fx

    lam_tbl = "_TBL = (" + ", ".join(["lambda x: x"] * 9) + ")\n"
    for_src = f"{lam_tbl}def test_loop():\n    for i in (1, 2, 3, 4, 5, 6, 7):\n        assert i > 0\n"
    v_tbl = agv.collect_anti_goodhart_violations(ast.parse(for_src), filename="tests/test_lt.py", rel_path="tests/test_lt.py", source_code=for_src)
    r_tbl = {v["rule_id"] for v in v_tbl}
    assert "QD-TEST-LAMBDA-TABLE" in r_tbl
    assert "QD-TEST-FOR-ASSERT-PACK" in r_tbl


@pytest.mark.fast
def test_ws7a_blind_panel_staging_sha_and_non_fake_bp_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica binding staging_manifest_sha256 e stato non-fake UNVERIFIED in blind_verifier_panel/ecosystem_verify."""
    from _internal.nk_common.command_ledger import ensure_report_signing_hmac_key
    from _internal.rsi_convergence_engine import blind_verifier_panel as bvp, ecosystem_verify as evh

    key_p = tmp_path / "hmac.key"
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    ensure_report_signing_hmac_key(key_p)
    (tmp_path / ".staging" / "lanes" / "l_bp" / "scripts").mkdir(parents=True)
    (tmp_path / ".staging" / "lanes" / "l_bp" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")

    rep_p = tmp_path / "bp.json"
    rep = rsi.run_blind_panel_aggregate_cli(
        [{"verdict": "PASS", "blocking_count": 0, "findings": []}, {"verdict": "PASS", "blocking_count": 0, "findings": []}],
        min_quorum=2, out_report=rep_p, workspace_root=tmp_path, lane_id="l_bp",
    )
    assert len(rep["staging_manifest_sha256"]) == 64
    bad_chk = bvp.audit_blind_panel_report_payload(rep_p, repo_root=tmp_path, require_hmac=True, expected_staging_manifest_sha256="0" * 64)
    assert (bad_chk["passed"], bad_chk["blind_panel_status"], bad_chk["blind_panel_verified"]) == (False, "FAIL", False)

    eng = rsi.RSIConvergenceEngine(workspace_root=tmp_path)
    eco_unv = eng.verify_ecosystem(root_dir=tmp_path)
    assert eco_unv["blind_panel_status"] == "UNVERIFIED" and eco_unv["blind_panel_verified"] is False
    assert "blind_panel_passed" not in eco_unv
    eco_req = evh.verify_ecosystem_impl(eng, root_dir=tmp_path, require_blind_panel=True)
    assert eco_req["passed"] is False and eco_req["blind_panel_status"] == "MISSING_REQUIRED"


@pytest.mark.fast
def test_ws7a_dead_new_code_silent_fail_open_host_and_sbfl(tmp_path: Path) -> None:
    """Verifica DEAD_NEW_CODE, QD-SILENT-FAIL-OPEN, host_adapter :/\x00 e sbfl_pytest_bridge lane overlay."""
    from _internal.ast_guard_validator import find_dead_new_code_violations, find_silent_fail_open_violations
    from _internal.nk_common import host_adapter as ha
    from _internal import sbfl_pytest_bridge as sbfl

    dead_v = find_dead_new_code_violations([("scripts/mod_a.py", "def old():\n    return 1\n", "def old():\n    return 1\ndef orphan_fn():\n    return 2\n")])
    assert [v.rule_id for v in dead_v] == ["DEAD_NEW_CODE"]
    all_v = find_dead_new_code_violations([("scripts/mod_a.py", "", '__all__ = ["pub_fn"]\ndef pub_fn():\n    return 1\n')])
    called_v = find_dead_new_code_violations([("scripts/mod_a.py", "", "def used_fn():\n    return 1\n"), ("scripts/mod_b.py", "", "from mod_a import used_fn\nx = used_fn()\n")])
    assert all_v == [] and called_v == []

    fo_v = find_silent_fail_open_violations([
        ("scripts/_internal/ast_guard_validator/g.py", "", "def chk():\n    try:\n        return False\n    except Exception:\n        return True\n"),
        ("scripts/_internal/ast_guard_validator/g2.py", "", "def unv():\n    try:\n        return False\n    except Exception:\n        return {'passed': True, 'status': 'UNVERIFIED'}\n"),
    ])
    assert len(fo_v) == 1 and fo_v[0].rule_id == "QD-SILENT-FAIL-OPEN"

    with pytest.raises(ValueError):
        ha.resolve_host_brain_dir("cid:bad")
    with pytest.raises(ValueError):
        ha.resolve_host_brain_dir("cid\x00bad")

    stg_sbfl = tmp_path / ".staging" / "lanes" / "l_sb" / "scripts" / "_internal" / "sbfl_pytest_bridge"
    stg_sbfl.mkdir(parents=True)
    sbfl._ensure_staging_pkg(stg_sbfl)
    assert str(stg_sbfl) in list(sbfl.__path__)

    from _internal.ast_guard_validator import dead_code_guard as dcg

    prod_c_root = tmp_path / "dcg_prod"
    (prod_c_root / "scripts").mkdir(parents=True)
    (prod_c_root / "scripts" / "LegacyMod.py").write_text("from target_m import evict_fn\nx = evict_fn()\n", encoding="utf-8")
    evicted_v = dcg.find_dead_new_code_violations(
        [(prod_c_root / "scripts" / "target_m.py", "", "def evict_fn():\n    return 1\n")],
        workspace_root=prod_c_root,
        overlay_ctx=(prod_c_root, tmp_path / "dcg_stg", {"scripts/legacymod.py"}),
    )
    assert [v.rule_id for v in evicted_v] == ["DEAD_NEW_CODE"]
