# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for dast_sandbox_runner CLI, metrics, probes, and cache."""

from __future__ import annotations

import ast
import io
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.dast_sandbox_runner.cli_dispatch import (
    _build_cli_parser,
    _build_overlay_call_kwargs,
    _compose_sandbox_pythonpath,
    _is_reusable_sast_payload,
    _mount_script_into_overlay,
    _prepare_verify_holdout_args,
    _resolve_hub_repo_root,
    _resolve_script_staging_dir,
    _run_overlay_cli,
    _save_compact_poc_report,
    classify_poc_outcome,
)
from _internal.dast_sandbox_runner.e2e_probe_runners import (
    _build_ast_guard_cmd,
    _build_pytest_dispatch_kw,
    _build_shadow_probe_env,
    _maybe_run_dual_fe,
    _parse_ast_guard_output,
    _resolve_browser_target_url,
    _resolve_prod_ast_guard_path,
    _run_ast_guard_on_sandbox,
    _run_browser_e2e_probe_if_needed,
    _run_fe_suite_recorded,
    _should_run_appsec_probe,
    _single_proc_cov_args,
    _try_reuse_signed_sast_report,
)
from _internal.dast_sandbox_runner.e2e_pytest_metrics import (
    _build_parallel_pytest_metrics,
    _build_pytest_metrics,
    _build_sandbox_pytest_args,
    _count_dot_progress,
    _cov_pct_from_totals,
    _extract_non_pass_counts,
    _extract_re_int,
    _extract_traced_entry_and_args,
    _generate_trace_harness_script,
    _parse_coverage_traces,
    _read_dast_cov_totals,
    _resolve_sandbox_pythonpath,
    _run_probes_concurrent_bridge,
)
from _internal.dast_sandbox_runner.e2e_report_cache import (
    _apply_tri_state_verdict,
    _attach_extra_and_compute_overall,
    _attach_failure_tails,
    _attach_holdout_verdict,
    _compute_dast_staging_sha,
    _persist_cached_dast_report,
    _persist_diagnostic_report,
    _prepare_diagnostic_report_paths,
    _read_dast_cache,
    _reject_invalid_holdout_profile,
    _resolve_cov_run_flags,
    _sync_report_file_and_resign,
    _write_dast_cache,
)
from _internal.dast_sandbox_runner.sandbox_fs import (
    ShadowSandbox,
    _resolve_confined_sandbox_path,
)

pytestmark = pytest.mark.fast


def test_cli_dispatch_parser_poc_outcome_and_sast_reuse() -> None:
    ns = _build_cli_parser().parse_args(
        [
            "--overlay-staging",
            "repo",
            "--profile",
            "evaluator",
            "--verify-holdout",
            "--allow-governance-overlay",
            "--with-coverage",
            "--cov-json",
            "cov.json",
            "--browser-e2e",
            "--strict-ci",
            "--no-external-cache",
            "--lane-id",
            "lane_a",
            "--sast-report",
            "sast.json",
            "--json",
        ]
    )
    assert ns.use_external_cache is False
    assert ns.verify_holdout is True
    assert _resolve_hub_repo_root().is_dir()

    assert classify_poc_outcome(0, "", "") == "REFUTED"
    assert (
        classify_poc_outcome(1, "", "ModuleNotFoundError: No module named 'x'") == "HARNESS_ERROR"
    )
    assert classify_poc_outcome(1, "", "AssertionError: boom") == "EXPLOIT_CONFIRMED"
    assert classify_poc_outcome(1, "", "SyntaxError", timed_out=True) == "EXPLOIT_CONFIRMED"

    assert _is_reusable_sast_payload("bad") is False
    assert _is_reusable_sast_payload({"total_violations": 1, "passed": True}) is False
    assert _is_reusable_sast_payload({"total_violations": 0, "passed": True}) is True
    assert _is_reusable_sast_payload(
        {"total_violations": 0, "passed": None, "status": "UNVERIFIED", "polyglot_lint": None}
    )
    assert not _is_reusable_sast_payload({"total_violations": 0, "passed": None, "status": "FAIL"})


def test_cli_dispatch_holdout_args_overlay_cli_and_mount(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_sys = SimpleNamespace(stderr=io.StringIO())
    args_bad = SimpleNamespace(
        verify_holdout=True, overlay_staging=None, profile="builder", json=False, no_cache=False
    )
    assert _prepare_verify_holdout_args(args_bad, fake_sys) == 1
    assert "evaluator" in fake_sys.stderr.getvalue()

    args_ok = SimpleNamespace(
        verify_holdout=True, overlay_staging=None, profile="evaluator", json=True, no_cache=False
    )
    assert _prepare_verify_holdout_args(args_ok, fake_sys) is None
    assert args_ok.overlay_staging is not None

    args_ov = SimpleNamespace(
        overlay_staging=str(tmp_path),
        staging_dir=str(tmp_path / ".staging"),
        timeout=30.0,
        profile="evaluator",
        verify_holdout=True,
        no_cache=False,
        lane_id="lane_1",
        sast_report="sast.json",
        cov_json="cov.json",
        with_coverage=True,
        browser_e2e=True,
        allow_governance_overlay=True,
        strict_ci=True,
        output=str(tmp_path / "out.json"),
        report_to_tracking=True,
        json=True,
    )
    kw = _build_overlay_call_kwargs(args_ov, tmp_path, 120.0)
    assert kw["verify_holdout"] is True
    assert kw["strict_ci"] is True
    rc = _run_overlay_cli(
        args_ov,
        lambda **_: {"status": "PASS", "passed": True, "overlay_files_count": 1},
        lambda payload, _d, explicit_output=None: Path(explicit_output or tmp_path / "r.json"),
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["tracking_report_file"].endswith("out.json")


def test_cli_dispatch_mount_pythonpath_and_poc_report(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stg = repo / ".staging"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests" / "evals").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    staged_s = stg / "scripts" / "ok.py"
    staged_s.write_text("print(1)\n", encoding="utf-8")
    ho_s = repo / "tests" / "evals" / "secret.py"
    ho_s.write_text("print(2)\n", encoding="utf-8")
    ext_s = tmp_path / "poc.py"
    ext_s.write_text("print(3)\n", encoding="utf-8")

    with ShadowSandbox() as sb:
        rel1, _ = _mount_script_into_overlay(
            sb, staged_s, repo, stg, "builder", None, ("tests/evals",)
        )
        assert rel1 == "scripts/ok.py"
        with pytest.raises(ValueError, match="holdout vietato"):
            _mount_script_into_overlay(sb, ho_s, repo, stg, "builder", None, ("tests/evals",))
        sb.write_file("poc.py", "x=1")
        rel_ext, roots = _mount_script_into_overlay(
            sb, ext_s, repo, stg, "builder", None, ("tests/evals",)
        )
        assert rel_ext.startswith("_nk_poc_")
        pp = _compose_sandbox_pythonpath(sb.sandbox_dir, roots, ext_s, "evaluator", False)
        assert str(ext_s.parent) in pp

    assert _resolve_script_staging_dir(repo, SimpleNamespace(lane_id=None, staging_dir=None))
    assert _resolve_script_staging_dir(None, SimpleNamespace(staging_dir=str(stg))) == stg.resolve()
    rep = SimpleNamespace(
        sandbox_id="sb1",
        exit_code=0,
        success=True,
        timed_out=False,
        memory_exceeded=False,
        duration_sec=0.1,
        peak_memory_bytes=10,
        stdout="",
        stderr="",
    )
    saved = _save_compact_poc_report(
        rep,
        "REFUTED",
        ext_s,
        "poc.py",
        repo,
        1,
        "builder",
        lambda _p, _d, explicit_output: explicit_output,
    )
    assert saved.name.startswith("dast_poc_")


def test_e2e_pytest_metrics_harness_entry_and_cov_totals(tmp_path: Path) -> None:
    harness_src = _generate_trace_harness_script()
    assert isinstance(ast.parse(harness_src), ast.Module)

    with ShadowSandbox() as sb:
        default_e = sb.write_file("main.py", "x = 1\n")
        other_e = sb.write_file("alt.py", "y = 2\n")
        assert _extract_traced_entry_and_args(
            sb.sandbox_dir, ["-v"], default_e, "main.py", True, _resolve_confined_sandbox_path
        ) == (default_e, ["-v"])
        assert _extract_traced_entry_and_args(
            sb.sandbox_dir,
            ["main.py", "arg"],
            default_e,
            "main.py",
            True,
            _resolve_confined_sandbox_path,
        ) == (default_e, ["arg"])
        assert _extract_traced_entry_and_args(
            sb.sandbox_dir,
            [str(other_e), "a"],
            default_e,
            "main.py",
            True,
            _resolve_confined_sandbox_path,
        ) == (other_e.resolve(), ["a"])
        assert (
            _extract_traced_entry_and_args(
                sb.sandbox_dir,
                ["alt.py"],
                default_e,
                "main.py",
                True,
                _resolve_confined_sandbox_path,
            )[0]
            == other_e.resolve()
        )

    assert _extract_re_int(r"(\d+) passed", "3 passed") == 3
    assert _count_dot_progress("...s [100%]\n") == 3
    assert _extract_non_pass_counts("2 passed, 1 skipped", 1) == (1, 0, 1)
    assert (
        _cov_pct_from_totals(
            {"covered_lines": 5, "num_statements": 10}, "pct", "covered_lines", "num_statements"
        )
        == 50.0
    )

    cov_f = tmp_path / "cov.json"
    cov_f.write_text(
        json.dumps(
            {"totals": {"percent_statements_covered": 91.5, "percent_branches_covered": 82.0}}
        ),
        encoding="utf-8",
    )
    assert _read_dast_cov_totals(cov_f)["statement_coverage_pct"] == 91.5
    assert _read_dast_cov_totals(tmp_path / "missing.json") == {}


def test_e2e_pytest_metrics_builders_traces_and_concurrent(tmp_path: Path) -> None:
    m_fail = _build_pytest_metrics(5, "no tests ran", "", 0.2)
    assert m_fail["no_tests_collected"] is True
    assert "error" in m_fail
    m_ok = _build_pytest_metrics(0, "4 passed in 0.1s", "", 0.1)
    assert m_ok["passed"] is True

    junit = tmp_path / "j.xml"
    junit.write_text("<bad xml", encoding="utf-8")
    p_to = _build_parallel_pytest_metrics(
        {"rc": 1, "log_text": "1 failed", "timed_out": True, "duration_s": 5.0}, junit
    )
    assert p_to["passed"] is False
    assert "timeout" in p_to["error"]
    p_no = _build_parallel_pytest_metrics({"rc": 5, "log_text": ""}, junit)
    assert p_no["no_tests_collected"] is True

    assert _build_sandbox_pytest_args("builder", ["tests/evals"])[3:] == (
        "-k",
        "not test_skill_evals_golden_set",
    )
    assert "-k" not in _build_sandbox_pytest_args("evaluator", ["tests/evals"])


def test_e2e_pytest_metrics_traces_pythonpath_and_concurrent(tmp_path: Path) -> None:
    import os

    tr_f = tmp_path / "trace.json"
    tr_f.write_text(
        json.dumps([{"file_name": "a.py", "line_number": 2, "execution_count": 1}]),
        encoding="utf-8",
    )
    items, stmts = _parse_coverage_traces(tr_f)
    assert stmts == ["a.py:2"]
    assert len(items) == 1
    assert _parse_coverage_traces(tmp_path / "no.json") == ([], [])

    pp = _resolve_sandbox_pythonpath(
        tmp_path, f"{tmp_path / 'sub'}{os.pathsep}{tmp_path.parent}", True
    )
    assert str(tmp_path.parent) not in pp.split(os.pathsep)
    extra: Dict[str, Any] = {}
    ast_r, pt_r = _run_probes_concurrent_bridge(
        lambda: {"passed": True},
        lambda: {"passed": True},
        lambda: {"status": "PASS"},
        extra,
    )
    assert ast_r["passed"] is True
    assert pt_r["passed"] is True
    assert extra["appsec"]["status"] == "PASS"


def test_e2e_probe_runners_ast_guard_and_sast_reuse(tmp_path: Path) -> None:
    cov_args, cov_env = _single_proc_cov_args(
        tmp_path,
        tmp_path / "bt",
        {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        True,
        tmp_path / "c.json",
    )
    assert "--cov-branch" in cov_args
    assert "COVERAGE_FILE" in cov_env
    assert _single_proc_cov_args(tmp_path, tmp_path, {}, False, None)[0] == ()

    guard_p = _resolve_prod_ast_guard_path()
    assert guard_p.name == "ast_guard_validator.py"
    cmd, cwd = _build_ast_guard_cmd(guard_p, tmp_path, tmp_path, None, sys)
    assert cwd == tmp_path
    assert "--json" in cmd

    p_json = _parse_ast_guard_output(
        0, '{"passed": true, "files_scanned": 3, "total_violations": 0}', ""
    )
    assert p_json["passed"] is True
    p_txt = _parse_ast_guard_output(1, "- [HIGH] bad\n", "err")
    assert p_txt["passed"] is False
    assert p_txt["violations"] == 1

    assert (
        _try_reuse_signed_sast_report(tmp_path / "no.json", tmp_path, None, None)["passed"] is False
    )
    bad_f = tmp_path / "bad_sast.json"
    bad_f.write_text("{bad", encoding="utf-8")
    assert _try_reuse_signed_sast_report(bad_f, tmp_path, None, None)["passed"] is False
    ok_f = tmp_path / "ok_sast.json"
    ok_f.write_text(
        json.dumps({"passed": True, "files_scanned": 4, "total_violations": 0}), encoding="utf-8"
    )
    reused = _try_reuse_signed_sast_report(
        ok_f, tmp_path, tmp_path, None, verify_report_fn=lambda *a: (True, "ok")
    )
    assert reused["reused_sast_report"] is True
    bad_sig = _try_reuse_signed_sast_report(
        ok_f, tmp_path, tmp_path, None, verify_report_fn=lambda *a: (False, "bad_sig")
    )
    assert bad_sig["passed"] is False


def test_e2e_probe_runners_env_fe_appsec_and_browser(tmp_path: Path) -> None:
    res_ok = _run_ast_guard_on_sandbox(
        tmp_path,
        {},
        5.0,
        lambda *a, **k: SimpleNamespace(returncode=0, stdout='{"passed":true}', stderr=""),
        sys,
    )
    assert res_ok["passed"] is True
    res_err = _run_ast_guard_on_sandbox(
        tmp_path, {}, 5.0, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")), sys
    )
    assert res_err["exit_code"] == -1

    (tmp_path / "backend").mkdir()
    env = _build_shadow_probe_env(
        lambda: {"NK_DAST_BROWSER_URL": "http://127.0.0.1:{port}/health"},
        str(tmp_path / "hooks"),
        tmp_path,
        lane_id="lane_e",
        repo_root=tmp_path,
    )
    assert env["NK_DAST_PORT"].isdigit()
    assert "{port}" not in env["NK_DAST_BROWSER_URL"]
    assert _resolve_browser_target_url(
        {"NK_DAST_BROWSER_URL": "http://127.0.0.1:{NK_DAST_PORT}"}, "9000"
    ) == ("http://127.0.0.1:9000")

    pt_kw = _build_pytest_dispatch_kw(tmp_path, "builder", None, True, tmp_path / "cov.json")
    assert pt_kw["with_coverage"] is True
    extra: Dict[str, Any] = {}
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8"
    )
    fe_r = _run_fe_suite_recorded(
        tmp_path,
        {},
        5.0,
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="ok", stderr=""),
        "lane_e",
        extra,
    )
    assert fe_r["passed"] is True
    _maybe_run_dual_fe(
        tmp_path,
        {},
        5.0,
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""),
        None,
        {"has_frontend": True},
        extra,
    )
    assert _should_run_appsec_probe(tmp_path, True, {"has_frontend": True}) is True
    _run_browser_e2e_probe_if_needed(False, env, tmp_path, extra)
    assert "browser_e2e" not in extra


def test_e2e_report_cache_persistence_verdict_and_tails(tmp_path: Path) -> None:
    rej = _reject_invalid_holdout_profile(tmp_path, "builder", time.perf_counter(), time)
    assert rej["passed"] is False

    payload: Dict[str, Any] = {"status": "PASS", "passed": True}
    diag_dir, prim, lane_p = _prepare_diagnostic_report_paths(payload, "lane_c", tmp_path)
    assert payload["report_file"] == str(prim)
    called: List[str] = []
    assert _sync_report_file_and_resign(payload, prim, lambda: called.append("no")) is False
    assert _sync_report_file_and_resign(payload, lane_p, lambda: called.append("yes")) is True
    assert called == ["yes"]

    assert (
        _persist_diagnostic_report(
            payload,
            lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")),
            diag_dir=diag_dir,
            primary_out=prim,
            lane_out=lane_p,
        )
        is True
    )
    assert "disk full" in payload["diagnostic_warning"]

    assert len(_compute_dast_staging_sha(tmp_path / "no_stg", None)) == 64
    _attach_failure_tails(
        payload,
        {"stderr": "ast_err"},
        {"error": "pt_err"},
        {"errors": ["ho1", "ho2"]},
        extra_results={"appsec": {"passed": False, "status": "FAIL"}},
    )
    assert "ast_err" in payload["stderr_tail"]
    assert "ho1" in payload["stderr_tail"]

    _attach_holdout_verdict(payload, {"passed": False}, True)
    assert payload["f_holdout"] == 1
    assert _resolve_cov_run_flags(False, tmp_path / "c.json") == (tmp_path / "c.json", True)


def test_e2e_report_cache_tri_state_and_cache_roundtrip(tmp_path: Path) -> None:
    rep: Dict[str, Any] = {}
    ok = _attach_extra_and_compute_overall(
        rep,
        {"frontend": {"status": "UNVERIFIED", "passed": None}, "appsec": {"passed": True}},
        {"passed": True, "executed": True},
        {"passed": True, "executed": True},
        {"passed": True},
        True,
        run_ast_guard=True,
        run_pytest=True,
    )
    assert ok is True
    assert "frontend" in rep["unverified_probes"]

    _apply_tri_state_verdict(rep, ok, strict_ci=False)
    assert rep["status"] == "PASS_WITH_UNVERIFIED"
    _apply_tri_state_verdict(rep, ok, strict_ci=True)
    assert rep["status"] == "FAIL"
    assert rep["strict_ci"] is True

    assert _read_dast_cache(tmp_path, "k", "sha", True, False) is None
    _write_dast_cache(tmp_path, "k", "sha", None, True, False, True, rep)

    stg = tmp_path / ".staging"
    stg.mkdir()
    cached_rep: Dict[str, Any] = {"status": "PASS", "passed": True}
    written: List[Path] = []
    out_c = _persist_cached_dast_report(
        cached_rep,
        lambda _p, _d, explicit_output=None: (
            written.append(Path(explicit_output)),
            explicit_output,
        )[1],
        tmp_path,
        stg,
        None,
    )
    assert "report_signature" in out_c
    assert len(written) == 2
