# -*- coding: utf-8 -*-
"""Fast branch coverage tests for QBM benchmark collectors and runner."""

from __future__ import annotations

import json
import os
import time
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.nk_common.command_ledger import sign_report_payload
from _internal.nk_common.io import compute_staging_manifest_sha256
from _internal.quality_baseline_manager import benchmark_collectors as bc
from _internal.quality_baseline_manager import benchmark_runner as br

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


@pytest.fixture(autouse=True)
def _isolate_qbm_env_stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(la / "evidence_cache"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(la / "report_signing_hmac.key"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _make_fake_submod(
    stdout: str,
    stderr: str = "",
    returncode: int = 0,
    cov_payload: Dict[str, Any] | None = None,
) -> Any:
    recorded: List[List[str]] = []

    def _run(cmd: List[str], **_kwargs: Any) -> Any:
        recorded.append(list(cmd))
        if cov_payload is not None:
            for tok in cmd:
                if tok.startswith("--cov-report=json:"):
                    _write_json(Path(tok.removeprefix("--cov-report=json:")), cov_payload)
        return types.SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)

    return types.SimpleNamespace(run=_run, DEVNULL=-3, recorded=recorded)


def test_count_live_skills_overlay_and_invoke_counter(tmp_path: Path) -> None:
    for rel in (
        ".agents/skills/alpha/SKILL.md",
        ".agents/skills/beta/SKILL.md",
        ".staging/.agents/skills/gamma/SKILL.md",
    ):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# skill\n", encoding="utf-8")

    deleted = {".agents/skills/beta/SKILL.md"}
    assert bc._count_live_skills_overlay(tmp_path, deleted, include_staging=True) == 2
    assert bc._count_live_skills_overlay(tmp_path, deleted, include_staging=False) == 1
    assert bc._invoke_skills_counter(tmp_path, deleted, tmp_path / ".staging", True) == 2
    assert bc._invoke_skills_counter(tmp_path, deleted, tmp_path / ".staging", False) == 1

    empty_ws = tmp_path / "empty"
    empty_ws.mkdir()
    assert bc._count_live_skills_overlay(empty_ws, set(), include_staging=True) == 0


def test_compute_branch_pct_and_extract_coverage_totals(tmp_path: Path) -> None:
    assert bc._compute_branch_pct({"percent_branches_covered": 81.25}, 10) == 81.25
    assert bc._compute_branch_pct({"num_branches": 4, "covered_branches": 3}, 10) == 75.0
    assert bc._compute_branch_pct({"num_branches": 0}, 5) == 100.0
    assert bc._compute_branch_pct({"num_branches": 0}, 0) == 0.0
    assert bc._extract_coverage_totals(tmp_path / "missing.json") == {}

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{bad", encoding="utf-8")
    assert bc._extract_coverage_totals(corrupt) == {}

    empty_totals = _write_json(tmp_path / "empty_totals.json", {"totals": {}})
    assert bc._extract_coverage_totals(empty_totals) == {}


def test_extract_coverage_totals_derived_and_explicit(tmp_path: Path) -> None:
    derived_cov = _write_json(
        tmp_path / "derived.json",
        {
            "totals": {
                "num_statements": 20,
                "covered_lines": 18,
                "num_branches": 8,
                "covered_branches": 6,
            }
        },
    )
    assert bc._extract_coverage_totals(derived_cov) == {
        "statement_coverage_pct": 90.0,
        "true_branch_coverage_pct": 75.0,
        "combined_coverage_pct": 75.0,
    }

    explicit_cov = _write_json(
        tmp_path / "explicit.json",
        {
            "totals": {
                "num_statements": 0,
                "percent_statements_covered": 95.556,
                "percent_branches_covered": 88.888,
                "percent_covered": 92.123,
            }
        },
    )
    assert bc._extract_coverage_totals(explicit_cov) == {
        "statement_coverage_pct": 95.56,
        "true_branch_coverage_pct": 88.89,
        "combined_coverage_pct": 92.12,
    }


def test_deleted_rel_scan_and_overlay_collectors(tmp_path: Path) -> None:
    del_mf = _write_json(tmp_path / ".deleted_files.json", ["\\tests\\test_old.py", "  "])
    del_set = bc._load_deleted_rel(del_mf)
    assert del_set == {"tests/test_old.py"}

    bad_mf = tmp_path / "bad_del.json"
    bad_mf.write_text("{invalid", encoding="utf-8")
    assert bc._load_deleted_rel(bad_mf) == set()
    assert bc._scan_dir_files(tmp_path / "no_dir", "*.py", tmp_path) == {}

    tests_dir = tmp_path / "tests"
    (tests_dir / "__pycache__").mkdir(parents=True)
    (tests_dir / "__pycache__" / "test_cached.py").write_text("x=1\n", encoding="utf-8")
    (tests_dir / "test_old.py").write_text("def test_a(): assert 1 == 1\n", encoding="utf-8")
    (tests_dir / "test_keep.py").write_text("def test_b(): assert 2 == 2\n", encoding="utf-8")
    stg_tests = tmp_path / ".staging" / "tests"
    stg_tests.mkdir(parents=True)
    (stg_tests / "test_keep.py").write_text("def test_b(): assert 3 == 3\n", encoding="utf-8")
    (stg_tests / "test_new.py").write_text("def test_c(): assert 4 == 4\n", encoding="utf-8")

    ov = bc._collect_overlay_tests(tmp_path, del_set, include_staging=True)
    assert sorted(ov.keys()) == ["test_keep.py", "test_new.py"]
    assert ov["test_keep.py"] == stg_tests / "test_keep.py"

    ov_prod = bc._collect_overlay_tests(tmp_path, del_set, include_staging=False)
    assert sorted(ov_prod.keys()) == ["test_keep.py"]

    fe_only = tmp_path / "fe_only"
    _write_json(fe_only / "package.json", {"name": "demo"})
    assert bc._collect_overlay_tests(fe_only, set(), include_staging=False) == {}


def test_sast_py_source_and_live_sast_and_monkeypatch_density(tmp_path: Path) -> None:
    empty = tmp_path / "empty_sast"
    empty.mkdir()
    assert bc._measure_live_sast_violations(empty, set(), include_staging=False) is None

    ws = tmp_path / "hub_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "clean.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    assert bc._resolve_sast_py_source(ws, None) == "scripts"
    assert bc._measure_live_sast_violations(ws, set(), include_staging=False) == 0

    stg = ws / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "vuln.py").write_text(
        "def bad(x: str) -> None:\n    eval(x)\n", encoding="utf-8"
    )
    assert bc._measure_live_sast_violations(ws, set(), stg_dir=stg, include_staging=True) >= 1

    ext_empty = tmp_path / "ext_app"
    (ext_empty / "src").mkdir(parents=True)
    assert bc._measure_live_sast_violations(ext_empty, set(), include_staging=False) is None
    assert bc._measure_live_monkeypatch_density({}) is None

    tf = ws / "tests" / "test_sample.py"
    tf.parent.mkdir(parents=True)
    tf.write_text("def test_one():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    assert bc._measure_live_monkeypatch_density({"test_sample.py": tf}) == 0.0


def test_read_verified_signed_report_and_resolve_sast_cnt(tmp_path: Path) -> None:
    ws = tmp_path / "signed_ws"
    stg = ws / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "mod.py").write_text("VAL = 1\n", encoding="utf-8")

    assert bc._read_verified_signed_report(None, "sast", ws, stg, True, None) is None
    assert bc._read_verified_signed_report(ws / "nope.json", "sast", ws, stg, True, None) is None

    bad_json = ws / "bad.json"
    bad_json.write_text("{bad", encoding="utf-8")
    assert bc._read_verified_signed_report(bad_json, "sast", ws, stg, True, None) is None

    stg_sha = compute_staging_manifest_sha256(stg, exclude_lanes=True)
    signed_doc = sign_report_payload("sast", {"passed": True, "sast_critical": 0}, ws, stg_sha)
    rep_p = _write_json(ws / "sast_rep.json", signed_doc)
    verified = bc._read_verified_signed_report(rep_p, "sast", ws, stg, True, None)
    assert verified is not None
    assert verified["passed"] is True

    tamp_p = _write_json(ws / "sast_tampered.json", {**signed_doc, "sast_critical": 99})
    assert bc._read_verified_signed_report(tamp_p, "sast", ws, stg, True, None) is None

    assert (
        bc._resolve_live_sast_cnt(
            ws,
            set(),
            stg,
            True,
            None,
            rep_p,
            read_report_fn=lambda *_a: {"passed": True, "sast_critical": 2},
        )
        == 2
    )
    assert (
        bc._resolve_live_sast_cnt(
            ws, set(), stg, True, None, rep_p, read_report_fn=lambda *_a: {"passed": False}
        )
        == 0
    )


def test_env_junit_and_pythonpath_helpers(tmp_path: Path) -> None:
    env = bc._build_qbm_env({"COV_CORE_SOURCE": "x", "COVERAGE_PROCESS_START": "y", "CUSTOM": "ok"})
    assert "COV_CORE_SOURCE" not in env
    assert env["CUSTOM"] == "ok"
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"

    xml_ok = tmp_path / "junit_ok.xml"
    xml_ok.write_text('<testsuites name="pytest" time="3.456"></testsuites>', encoding="utf-8")
    assert bc._extract_junit_wall_s(xml_ok, 9.99) == 3.46

    xml_zero = tmp_path / "junit_zero.xml"
    xml_zero.write_text('<testsuites time="0.0"></testsuites>', encoding="utf-8")
    assert bc._extract_junit_wall_s(xml_zero, 4.567) == 4.57
    assert bc._extract_junit_wall_s(tmp_path / "missing.xml", 2.1) == 2.1

    env_pp: Dict[str, str] = {"PYTHONPATH": "prev_dir"}
    bc._assign_qbm_pythonpath(["first_dir"], env_pp)
    assert env_pp["PYTHONPATH"].startswith("first_dir")
    assert env_pp["PYTHONPATH"].endswith("prev_dir")


def test_prepare_qbm_targets_and_compute_counts(tmp_path: Path) -> None:
    ws = tmp_path / "ws_tgt"
    (ws / "backend").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    stg = ws / ".staging"
    (stg / "backend").mkdir(parents=True)
    (stg / "tests").mkdir(parents=True)
    ov_file = stg / "tests" / "test_a.py"
    ov_file.write_text("def test_x(): assert 1 == 1\n", encoding="utf-8")

    mir = tmp_path / "mirror"
    (mir / "backend").mkdir(parents=True)
    env_m: Dict[str, str] = {}
    cwd_m, tgts_m = bc._prepare_qbm_targets(ws, mir, {"test_a.py": ov_file}, env_m)
    assert cwd_m == mir
    assert tgts_m == [str(mir / "tests")]

    env_p: Dict[str, str] = {}
    cwd_p, tgts_p = bc._prepare_qbm_targets(ws, None, {}, env_p, include_staging=False)
    assert (cwd_p, tgts_p) == (ws, [str(ws / "tests")])

    env_s: Dict[str, str] = {}
    _, tgts_s = bc._prepare_qbm_targets(
        ws, None, {"test_a.py": ov_file}, env_s, stg_dir=stg, include_staging=True
    )
    assert tgts_s == [str(ov_file)]
    assert str(stg / "backend") in env_s["PYTHONPATH"]

    counts = bc._compute_qbm_counts(
        {"passed": 8, "skipped": 1, "xfailed": 2, "tests_skipped": 1, "deselected": 1, "failed": 0},
        rc=1,
    )
    assert counts == (8, 1, 3, 2, 1, 13, 61.54)
    assert bc._compute_qbm_counts({}, rc=0) == (0, 0, 0, 0, 0, 0, 0.0)


def test_strip_mirror_and_resolve_ws_and_stg(tmp_path: Path) -> None:
    bc._strip_mirror_staging_for_prod(None)
    mir = tmp_path / "mir_strip"
    (mir / ".staging" / "nested").mkdir(parents=True)
    (mir / ".staging" / "nested" / "x.py").write_text("a=1\n", encoding="utf-8")
    bc._strip_mirror_staging_for_prod(mir)
    assert (mir / ".staging" / ".gitkeep").is_file()
    assert not (mir / ".staging" / "nested").exists()

    ws = tmp_path / "ws_res"
    lane_dir = ws / ".staging" / "lanes" / "l1"
    _write_json(lane_dir / ".deleted_files.json", ["scripts/old.py"])
    r_ws, r_stg, r_lane, r_del = bc._resolve_qbm_ws_and_stg(ws, "l1", None, True)
    assert (r_ws, r_stg, r_lane, r_del) == (
        ws.resolve(),
        lane_dir.resolve(),
        "l1",
        {"scripts/old.py"},
    )

    r_ws2, r_stg2, r_lane2, r_del2 = bc._resolve_qbm_ws_and_stg(ws, None, None, False)
    assert (r_ws2, r_stg2, r_lane2, r_del2) == (ws.resolve(), None, None, set())


def test_qbm_cache_and_dast_extractors(tmp_path: Path) -> None:
    ws = tmp_path / "ws_cache"
    ws.mkdir()
    k_fail = "1" * 64
    k_ok = "2" * 64
    assert bc._read_qbm_cached_metrics(ws, "", "", None, False, False) is None
    assert bc._read_qbm_cached_metrics(ws, k_fail, "", None, False, True) is None
    bc._write_qbm_cached_metrics(ws, k_fail, "", None, 1, {"unit_tests_passed": 5}, False)
    assert bc._read_qbm_cached_metrics(ws, k_fail, "", None, False, False) is None

    bc._write_qbm_cached_metrics(ws, k_ok, "", None, 0, {"unit_tests_passed": 5}, False)
    assert bc._read_qbm_cached_metrics(ws, k_ok, "", None, False, False) == {"unit_tests_passed": 5}
    assert bc._read_qbm_cached_metrics(ws, k_ok, "", None, True, False) is None

    assert bc._extract_dast_cov_metrics({}, None, False) == {}
    assert bc._extract_dast_cov_metrics({"true_branch_coverage_pct": True}, None, True) is None
    assert bc._extract_dast_cov_metrics(
        {"statement_coverage_pct": 91.2, "true_branch_coverage_pct": 82.4}, None, True
    ) == {"statement_coverage_pct": 91.2, "true_branch_coverage_pct": 82.4}


def test_extract_valid_reusable_pt_branches() -> None:
    assert bc._extract_valid_reusable_pt(None) is None
    assert bc._extract_valid_reusable_pt({"passed": True, "dry_run": True}) is None
    assert bc._extract_valid_reusable_pt({"passed": True, "pytest": {"executed": False}}) is None
    assert (
        bc._extract_valid_reusable_pt(
            {
                "passed": True,
                "pytest": {"executed": True, "passed": True, "tests_failed": 0, "tests_skipped": 1},
            }
        )
        is None
    )
    valid = bc._extract_valid_reusable_pt(
        {
            "passed": True,
            "pytest": {
                "executed": True,
                "passed": True,
                "tests_failed": 0,
                "tests_skipped": 0,
                "tests_deselected": 0,
                "tests_passed": 12,
            },
        }
    )
    assert valid is not None
    assert valid["tests_passed"] == 12


def test_format_qbm_live_result_and_single_nvme_runner(tmp_path: Path) -> None:
    res_fmt = br._format_qbm_live_result(
        {"passed": 10, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 1, "deselected": 2},
        {"true_branch_coverage_pct": 84.5},
        1.25,
        0,
        skills_cnt=3,
        sast_cnt=0,
        cov_duration_s=2.5,
        monkeypatch_density=0.1,
    )
    assert res_fmt["unit_tests_passed"] == 10
    assert res_fmt["tests_xfailed"] == 1
    assert res_fmt["tests_deselected"] == 2
    assert res_fmt["skills_audited"] == 3
    assert res_fmt["pytest_coverage_duration_s"] == 2.5

    fake_sub = _make_fake_submod(
        "4 passed in 0.12s\n",
        cov_payload={
            "totals": {
                "num_statements": 10,
                "covered_lines": 9,
                "num_branches": 4,
                "covered_branches": 3,
            }
        },
    )
    assert br._can_use_qbm_parallel(True, 10, fake_sub) is False
    parsed, cov_m, dur_s, rc = br._run_qbm_single_nvme(
        tmp_path, ["tests"], bc._build_qbm_env({}), True, fake_sub
    )
    assert (rc, parsed["passed"], cov_m["true_branch_coverage_pct"]) == (0, 4, 75.0)
    assert dur_s >= 0.0

    parsed_nc, cov_nc, _, rc_nc = br._run_qbm_single_nvme(
        tmp_path, ["tests"], bc._build_qbm_env({}), False, fake_sub
    )
    assert (rc_nc, parsed_nc["passed"], cov_nc) == (0, 4, {})


def test_measure_live_pytest_dast_reuse_cache_and_fe_only(tmp_path: Path) -> None:
    ws = tmp_path / "dast_ws"
    (ws / "scripts").mkdir(parents=True)
    ok_py = ws / "scripts" / "ok.py"
    ok_py.write_text("VAL = 1\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True)
    test_u = ws / "tests" / "test_u.py"
    test_u.write_text("def test_ok():\n    assert 3 == 3\n", encoding="utf-8")
    old_ts = time.time() - 60.0
    os.utime(ok_py, (old_ts, old_ts))
    os.utime(test_u, (old_ts, old_ts))
    cov_j = _write_json(
        ws / "cov.json",
        {
            "totals": {
                "num_statements": 10,
                "covered_lines": 10,
                "num_branches": 2,
                "covered_branches": 2,
            }
        },
    )
    dast_rep = _write_json(ws / "dast.json", {})
    dast_doc = {
        "passed": True,
        "pytest": {
            "executed": True,
            "passed": True,
            "tests_passed": 7,
            "tests_failed": 0,
            "tests_skipped": 0,
            "tests_deselected": 0,
            "duration_s": 1.8,
        },
    }
    reused = br.measure_live_pytest_metrics(
        ws,
        with_coverage=True,
        include_staging=False,
        no_cache=True,
        from_dast_report=dast_rep,
        cov_json=cov_j,
        read_report_fn=lambda *_a: dast_doc,
    )
    assert reused["unit_tests_passed"] == 7
    assert reused["true_branch_coverage_pct"] == 100.0
    assert reused["base_duration_source"] == "coverage_pass"

    fe_ws = tmp_path / "fe_ext"
    (fe_ws / "src").mkdir(parents=True)
    _write_json(fe_ws / "package.json", {"name": "fe-app", "scripts": {"build": "vite build"}})
    (fe_ws / "src" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    fe_res = br.measure_live_pytest_metrics(fe_ws, include_staging=False, no_cache=True)
    assert (fe_res["unit_tests_total"], fe_res["sast_critical_violations"]) == (0, 0)

    empty_ws = tmp_path / "plain_empty"
    empty_ws.mkdir()
    assert (
        br.measure_live_pytest_metrics(empty_ws, include_staging=False, no_cache=True)[
            "unit_tests_total"
        ]
        == 0
    )

    assert br._build_qbm_cache_ctx(ws, None, None, False, False, {}, 0, 0, no_cache=True) == (
        "",
        "",
    )
    k_real, sha_real = br._build_qbm_cache_ctx(
        ws, None, None, False, True, {"test_u.py": ws / "tests" / "test_u.py"}, 0, 0, no_cache=False
    )
    bc._write_qbm_cached_metrics(
        ws,
        k_real,
        sha_real,
        None,
        0,
        {"unit_tests_passed": 9, "true_branch_coverage_pct": 90.0},
        False,
    )
    cached_hit = br.measure_live_pytest_metrics(
        ws, with_coverage=True, include_staging=False, no_cache=False
    )
    assert (cached_hit["unit_tests_passed"], cached_hit["true_branch_coverage_pct"]) == (9, 90.0)
