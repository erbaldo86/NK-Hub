# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for sbfl_pytest_bridge helpers, core, plugin, and matrix."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common.isolated_test_runner import safe_rmtree
from _internal.sbfl_pytest_bridge import (
    CoverageRecord,
    OchiaiBridgeLocation,
    PytestRunSummary,
    SBFLScore,
    SpectrumCounts,
    _pop_farthest_context_line,
    build_hybrid_fl_slices,
    calculate_dstar,
    calculate_tarantula,
    compute_ochiai,
    split_stmt,
    tri_pass_voting_filter,
)
from _internal.sbfl_pytest_bridge.bridge_core import (
    SBFLPytestBridge,
    _lookup_frame_code,
    _lookup_passed_line_count,
    _parse_traceback_diagnostics,
    _read_source_line,
    main as sbfl_main,
)
from _internal.sbfl_pytest_bridge.bridge_helpers import (
    _append_pytest_iso_flags,
    _build_cli_parser,
    _collect_passed_lines_trace_fallback,
    _compute_matrix_payload,
    _count_retained_errors,
    _create_nvme_mirror,
    _emit_bridge_result,
    _emit_hybrid_bridge_result,
    _emit_hybrid_matrix_cli,
    _init_sbfl_scope,
    _instantiate_sbfl_bridge,
    _is_pytest_command,
    _is_sbfl_facade_mod,
    _normalize_mirror_output,
    _replace_path_variants,
    _resolve_bridge_facade_attr,
    _resolve_hybrid_slices_from_bridge,
    _resolve_nvme_staging_arg,
    _rewrite_cmd_for_mirror,
    _run_matrix_cli,
    _split_tokens_keep_quotes,
    _strip_quiet_and_add_verbose,
)
from _internal.sbfl_pytest_bridge.matrix_engine import (
    CoverageMatrix,
    SBFLEngine,
    _classify_pytest_line,
    _extract_error_header,
    _extract_file_def_use_maps,
    _score_stmt_def_use,
    rank_bridge_coverage,
)
from _internal.sbfl_pytest_bridge.pass_cov_plugin import (
    _build_pass_cov_plugin_source,
    _format_hint_filename,
    _limit_selected_tests,
    _parse_coverage_records_json,
    _parse_pass_counts_json,
    _run_plugin_pass_cov,
    _select_pytest_cli_targets,
    collect_coverage_records_batched,
    collect_passed_lines_batched,
)

pytestmark = pytest.mark.fast


def _make_plugin_runner(
    counts_payload: Optional[Dict[str, Any]],
    records_payload: Optional[List[Dict[str, Any]]],
    captured: List[Dict[str, Any]],
):
    """Build a deterministic DI runner writing plugin JSON outputs into the plugin temp dir."""

    def _runner(*, cmd: Any, cwd: str, timeout: float, env: Dict[str, str]) -> Tuple[int, str, str]:
        captured.append({"cmd": cmd, "cwd": cwd, "timeout": timeout, "env": env})
        py_path = env["PYTHONPATH"]
        sep = ";" if ";" in py_path else ":"
        tmp_dir = Path(py_path.split(sep)[0])
        if counts_payload is not None:
            (tmp_dir / "pass_line_counts.json").write_text(
                json.dumps(counts_payload), encoding="utf-8"
            )
        if records_payload is not None:
            (tmp_dir / "coverage_records.json").write_text(
                json.dumps(records_payload), encoding="utf-8"
            )
        return 0, "", ""

    return _runner


def test_sbfl_math_and_split_stmt_edge_cases() -> None:
    assert compute_ochiai(1, 0, 0) == 0.0
    assert compute_ochiai(0, 0, 2) == 0.0
    assert calculate_tarantula(SpectrumCounts(n_ef=0, n_ep=1, n_nf=0, n_np=1)) == 0.0
    assert calculate_tarantula(SpectrumCounts(n_ef=2, n_ep=0, n_nf=0, n_np=0)) == 1.0
    assert calculate_tarantula(SpectrumCounts(n_ef=0, n_ep=0, n_nf=2, n_np=0)) == 0.0
    assert calculate_tarantula(SpectrumCounts(n_ef=0, n_ep=0, n_nf=1, n_np=1)) == 0.0
    assert calculate_dstar(SpectrumCounts(n_ef=0, n_ep=1, n_nf=1, n_np=0)) == 0.0
    assert calculate_dstar(SpectrumCounts(n_ef=2, n_ep=0, n_nf=0, n_np=1)) == 4_000_000.0
    assert split_stmt("plain_file.py") == ("plain_file.py", 1)
    assert split_stmt("bad_line.py:abc") == ("bad_line.py:abc", 1)


def test_sbfl_tri_pass_payload_trim_and_hybrid_slices(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="requires exactly 3"):
        tri_pass_voting_filter([[], []])
    rec_a = CoverageRecord(test_id="t1", passed=True, executed_statements=["a.py:1"])
    rec_b_fail = CoverageRecord(test_id="t2", passed=False, executed_statements=["a.py:2"])
    rec_b_pass = CoverageRecord(test_id="t2", passed=True, executed_statements=["a.py:2"])
    rec_c = CoverageRecord(test_id="t3", passed=True, executed_statements=["a.py:3"])
    tri = tri_pass_voting_filter(
        [[rec_a, rec_b_fail, rec_c], [rec_a, rec_b_pass], [rec_a, rec_b_fail]]
    )
    assert [r.test_id for r in tri.retained_records] == ["t1"]
    assert tri.flaky_test_ids == ["t2", "t3"]

    huge_loc = OchiaiBridgeLocation(
        file_path="very/deep/nested/directory/structure/engine_module_alpha_beta.py",
        line_number=1234,
        suspiciousness=0.9123,
        error_type="VeryLongCustomValidationRuntimeExceptionNameForTestingBudgetTrimming",
        error_message="x" * 120,
        failing_line_content="result = long_fn_call(alpha, beta, gamma, delta, epsilon, zeta)",
        n_ef=3,
        n_ep=1,
        n_nf=0,
        n_np=4,
        tarantula=0.88,
        dstar=9.0,
    )
    rendered = huge_loc.render_payload_json()
    assert json.loads(rendered)["loc"] == "engine_module_alpha_beta.py:1234"
    assert len(rendered) < 320

    kept = ["1: a", "2: b", "3: c"]
    _pop_farthest_context_line(kept, None)
    assert kept == ["1: a", "2: b"]

    bad_src = tmp_path / "broken.py"
    bad_src.write_text("def broken(:\n" + "x = " + ("y" * 200) + "\n", encoding="utf-8")
    slices = build_hybrid_fl_slices(
        [
            ("broken.py", 2, 0.9),
            ("broken.py", 2, 0.9),
            ("missing_module_with_very_long_filename_beyond_thirty_six_chars.py", 5, 0.5),
            ("extra1.py", 1, 0.4),
            ("extra2.py", 1, 0.3),
        ],
        [tmp_path],
        max_blocks=3,
        max_tokens=20,
    )
    assert len(slices) == 3
    assert slices[0]["tokens"] <= 20
    assert slices[1]["loc"].endswith(":5")


def test_bridge_helpers_cmd_detection_and_tokenizing() -> None:
    assert _is_pytest_command("pytest tests/test_a.py")
    assert _is_pytest_command("python -m pytest -q")
    assert _is_pytest_command("C:/venv/Scripts/pytest.exe -k foo")
    assert not _is_pytest_command("python scripts/run_task.py")
    assert not _is_pytest_command("")

    toks = _split_tokens_keep_quotes("pytest -k \"alpha beta\" 'tests/t 1.py' -q")
    assert toks == ["pytest", "-k", '"alpha beta"', "'tests/t 1.py'", "-q"]
    assert _split_tokens_keep_quotes("   ") == []

    assert _strip_quiet_and_add_verbose("pytest -qq tests/t.py") == "pytest tests/t.py -v"
    assert _strip_quiet_and_add_verbose("pytest --quiet -vv tests/t.py") == "pytest -vv tests/t.py"
    assert _strip_quiet_and_add_verbose(["pytest", "-q", "tests/t.py"]) == [
        "pytest",
        "tests/t.py",
        "-v",
    ]
    assert _strip_quiet_and_add_verbose(["pytest", "--verbose", "tests/t.py"]) == [
        "pytest",
        "--verbose",
        "tests/t.py",
    ]


def test_bridge_helpers_iso_flags_and_mirror_rewrite(tmp_path: Path) -> None:
    bt = tmp_path / "bt"
    cmd_s = _append_pytest_iso_flags("pytest tests/t.py", bt)
    assert isinstance(cmd_s, str)
    assert "-p no:cacheprovider" in cmd_s
    assert "--basetemp=" in cmd_s
    assert _append_pytest_iso_flags(cmd_s, bt) == cmd_s

    cmd_l = _append_pytest_iso_flags(["pytest", "tests/t.py"], bt)
    assert isinstance(cmd_l, list)
    assert "no:cacheprovider" in cmd_l
    assert _append_pytest_iso_flags(cmd_l, bt) == cmd_l

    assert _replace_path_variants("", ["a"], "b") == ""
    replaced = _replace_path_variants("hello C:\\Repo\\a.py", ["", "C:\\Repo"], "D:/Mir")
    assert replaced == "hello D:/Mir\\a.py"
    src_root, mir = tmp_path / "src_ws", tmp_path / "mir_ws"
    rewritten_str = _rewrite_cmd_for_mirror(f"pytest {src_root}/t.py", src_root, mir)
    assert mir.as_posix() in str(rewritten_str)
    rewritten_lst = _rewrite_cmd_for_mirror(["pytest", str(src_root / "t.py")], src_root, mir)
    assert mir.as_posix() in rewritten_lst[1]
    assert _normalize_mirror_output("", mir) == ""
    assert _normalize_mirror_output(f"{mir.as_posix()}/mod.py:12", mir) == "mod.py:12"


def test_bridge_helpers_scope_mirror_facade_and_retained_errors(tmp_path: Path) -> None:
    fake_mod = SimpleNamespace(__file__="scripts/rsi_convergence_engine.py")
    other_mod = SimpleNamespace(__file__="scripts/other.py")
    assert _is_sbfl_facade_mod(fake_mod, set())
    assert _is_sbfl_facade_mod(other_mod, {id(other_mod)})
    assert not _is_sbfl_facade_mod(other_mod, set())
    sentinel = object()
    assert _resolve_bridge_facade_attr("_nonexistent_sbfl_attr_xyz", sentinel) is sentinel

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "root_mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    (ws / "notes.txt").write_text("ignore\n", encoding="utf-8")
    (ws / "sub").mkdir()
    assert _resolve_nvme_staging_arg(ws, None, None) == (None, False)
    stg = ws / ".staging"
    stg.mkdir()
    assert _resolve_nvme_staging_arg(ws, stg, None) == (stg, True)
    assert _init_sbfl_scope(stg, "lane_alpha") == ("lane_alpha", stg.resolve())
    assert _init_sbfl_scope(None, "   ") == (None, None)

    mirror_dir, basetemp = _create_nvme_mirror(ws)
    try:
        assert (mirror_dir / "root_mod.py").is_file()
        assert basetemp.is_dir()
    finally:
        safe_rmtree(mirror_dir.parent)


def test_bridge_helpers_retained_errors_and_cli_matrix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sum_err = PytestRunSummary(
        total_tests=2,
        passed_count=0,
        failed_count=1,
        error_count=2,
        exit_code=1,
        duration_sec=0.1,
        raw_stdout="t.py::test_flaky ERROR\nt.py::test_real ERROR\n",
    )
    assert _count_retained_errors(sum_err, {"t.py::test_flaky"}, ["t.py::test_real"]) == 1
    sum_no_err = PytestRunSummary(
        total_tests=1,
        passed_count=0,
        failed_count=0,
        error_count=1,
        exit_code=1,
        duration_sec=0.1,
        raw_stdout="summary only",
    )
    assert _count_retained_errors(sum_no_err, {"t.py::test_flaky"}, []) == 0
    assert _count_retained_errors(sum_no_err, set(), ["t.py::test_a"]) == 1

    parsed = _build_cli_parser().parse_args(
        ["--test-cmd", "pytest t.py", "--no-collect-pass-coverage", "--hybrid-fl", "--tri-pass"]
    )
    assert parsed.test_cmd == "pytest t.py"
    assert parsed.collect_pass_coverage is False
    assert parsed.hybrid_fl is True

    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    rec_file = tmp_path / "recs.json"
    rec_file.write_text(
        json.dumps([{"test_id": "t1", "passed": False, "executed_statements": ["calc.py:2"]}]),
        encoding="utf-8",
    )
    payload_def, ranked_def = _compute_matrix_payload(None)
    assert payload_def.top_fault == "module.py:10"
    assert len(ranked_def) == 2
    assert _run_matrix_cli(str(rec_file)) == 0
    assert json.loads(capsys.readouterr().out.strip())["flt"] == "calc.py:2"
    assert _emit_hybrid_matrix_cli(str(rec_file), str(tmp_path)) == 0
    assert len(json.loads(capsys.readouterr().out.strip())["hybrid_slices"]) == 1


def test_bridge_helpers_emitters_and_instantiate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    ok_sum = PytestRunSummary(
        total_tests=2, passed_count=2, failed_count=0, error_count=0, exit_code=0, duration_sec=0.1
    )
    fail_sum = PytestRunSummary(
        total_tests=2, passed_count=1, failed_count=1, error_count=0, exit_code=1, duration_sec=0.1
    )
    loc = OchiaiBridgeLocation(
        file_path="calc.py",
        line_number=2,
        suspiciousness=0.95,
        error_type="AssertionError",
        error_message="wrong diff",
        failing_line_content="return a - b",
    )
    assert _emit_bridge_result(ok_sum, None, True) == 0
    assert '"status":"PASSED"' in capsys.readouterr().out
    assert _emit_bridge_result(ok_sum, None, False) == 0
    assert "All 2 tests PASSED" in capsys.readouterr().out
    assert _emit_bridge_result(fail_sum, loc, True) == 1
    assert '"loc":"calc.py:2"' in capsys.readouterr().out
    assert _emit_bridge_result(fail_sum, loc, False) == 1
    assert "Code:  return a - b" in capsys.readouterr().out
    assert _emit_bridge_result(fail_sum, loc.model_copy(update={"failing_line_content": ""}), False)
    assert "Code:" not in capsys.readouterr().out


def test_bridge_helpers_hybrid_emit_and_instantiate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    ok_sum = PytestRunSummary(
        total_tests=1, passed_count=1, failed_count=0, error_count=0, exit_code=0, duration_sec=0.1
    )
    fail_sum = PytestRunSummary(
        total_tests=1, passed_count=0, failed_count=1, error_count=0, exit_code=1, duration_sec=0.1
    )
    loc = OchiaiBridgeLocation(
        file_path="calc.py",
        line_number=2,
        suspiciousness=0.9,
        error_type="AssertionError",
        error_message="bad",
    )
    cached_ns = SimpleNamespace(
        last_hybrid_slices=[{"loc": "calc.py:2", "tokens": 5, "slice": "x"}]
    )
    assert _resolve_hybrid_slices_from_bridge(cached_ns, loc)[0]["loc"] == "calc.py:2"
    fb_ns = SimpleNamespace(last_hybrid_slices=[], last_ranked_scores=[], cwd=tmp_path)
    assert _emit_hybrid_bridge_result(fail_sum, loc, fb_ns, True) == 1
    assert json.loads(capsys.readouterr().out.strip())["hybrid_slices"][0]["loc"] == "calc.py:2"
    assert _emit_hybrid_bridge_result(ok_sum, None, fb_ns, True) == 0
    assert json.loads(capsys.readouterr().out.strip())["status"] == "PASSED"
    assert _emit_hybrid_bridge_result(fail_sum, loc, fb_ns, False) == 1
    assert "[HYBRID-FL #1" in capsys.readouterr().out

    class _OnlyCwd:
        def __init__(self, cwd: Optional[Path] = None) -> None:
            self.cwd = cwd

    class _VarKw:
        def __init__(self, **kw: Any) -> None:
            self.kw = kw

    args_ns = SimpleNamespace(cwd=str(tmp_path), lane_id="lane_1", stage_dir=str(tmp_path))
    assert _instantiate_sbfl_bridge(_OnlyCwd, args_ns).cwd == tmp_path
    inst_kw = _instantiate_sbfl_bridge(_VarKw, args_ns)
    assert inst_kw.kw["lane_id"] == "lane_1"
    no_sig = SimpleNamespace(cwd=None, lane_id=None, stage_dir=None)
    assert _instantiate_sbfl_bridge(dict, no_sig) == {"cwd": None}


def test_pass_cov_plugin_json_parsers_and_targets(tmp_path: Path) -> None:
    src = _build_pass_cov_plugin_source(
        tmp_path.as_posix(),
        "pkg/mod.py",
        (tmp_path / "out.json").as_posix(),
        prefer_settrace=True,
        records_json_posix=(tmp_path / "rec.json").as_posix(),
        selected_nodeids=["tests/t.py::test_a"],
    )
    assert isinstance(ast.parse(src), ast.Module)
    assert "_PREFER_SETTRACE = set(('tests/t.py::test_a',)), True" in src

    missing = tmp_path / "absent.json"
    assert _parse_pass_counts_json(missing) is None
    assert _parse_coverage_records_json(missing) is None

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert _parse_pass_counts_json(bad) is None
    assert _parse_coverage_records_json(bad) is None

    wrong = tmp_path / "wrong.json"
    wrong.write_text("[1, 2]", encoding="utf-8")
    assert _parse_pass_counts_json(wrong) is None
    wrong.write_text('{"not": "list"}', encoding="utf-8")
    assert _parse_coverage_records_json(wrong) is None


def test_pass_cov_plugin_valid_records_and_batched_di(tmp_path: Path) -> None:
    counts_file = tmp_path / "counts.json"
    counts_file.write_text(
        json.dumps(
            {
                "no_sep": 2,
                "pkg/a.py::badint": 1,
                "pkg/a.py::0": 3,
                "pkg/a.py::5": 0,
                "pkg/a.py::10": 2,
                "other/a.py::10": 4,
            }
        ),
        encoding="utf-8",
    )
    parsed_counts = _parse_pass_counts_json(counts_file)
    assert parsed_counts is not None
    assert parsed_counts[("pkg/a.py", 10)] == 2
    assert parsed_counts[("a.py", 10)] == 4

    recs_file = tmp_path / "recs.json"
    recs_file.write_text(
        json.dumps(
            [
                "not_a_dict",
                {"test_id": 123, "passed": True, "executed_statements": []},
                {"test_id": "t_ok", "passed": True, "executed_statements": ["pkg/a.py:10", 99]},
            ]
        ),
        encoding="utf-8",
    )
    parsed_recs = _parse_coverage_records_json(recs_file)
    assert parsed_recs is not None
    assert [r.executed_statements for r in parsed_recs] == [["pkg/a.py:10"]]

    assert _select_pytest_cli_targets(["t.py::test_1"]) == (["t.py::test_1"], None)
    huge = [f"tests/test_mod_{i % 3}.py::test_case_{'x' * 90}_{i}" for i in range(100)]
    big_t, big_f = _select_pytest_cli_targets(huge)
    assert len(big_t) == 3
    assert big_f == huge


def test_pass_cov_plugin_hint_and_limit_helpers() -> None:
    assert _format_hint_filename(None) is None
    assert _format_hint_filename("pkg/mod") == "pkg/mod.py"
    assert _format_hint_filename("pkg/mod.py") == "pkg/mod.py"
    assert _limit_selected_tests(["a", "b", "c"], 2) == ["a", "b"]
    assert _limit_selected_tests(["a", "b"], 0) == ["a", "b"]


def test_pass_cov_plugin_di_runners(tmp_path: Path) -> None:
    calls: List[Dict[str, Any]] = []
    runner = _make_plugin_runner(
        {"pkg/mod.py::7": 3},
        [{"test_id": "t.py::test_a", "passed": True, "executed_statements": ["pkg/mod.py:7"]}],
        calls,
    )
    assert collect_passed_lines_batched([], tmp_path, runner) == {}
    assert collect_coverage_records_batched([], tmp_path, runner) == ({}, [])
    batched_c = collect_passed_lines_batched(
        ["t.py::test_a", "t.py::test_b"],
        tmp_path,
        runner,
        target_file_hint="pkg/mod.py",
        max_tests=1,
    )
    assert batched_c is not None
    assert batched_c[("pkg/mod.py", 7)] == 3
    c2, r2 = collect_coverage_records_batched(["t.py::test_a"], tmp_path, runner)
    assert c2 is not None
    assert r2 is not None
    assert len(r2) == 1
    assert _collect_passed_lines_trace_fallback([], tmp_path, tmp_path, runner, None, 5.0) == {}
    fb = _collect_passed_lines_trace_fallback(
        ["t.py::test_a"], tmp_path, tmp_path, runner, "pkg/mod", 5.0
    )
    assert fb[("pkg/mod.py", 7)] == 3
    empty_runner = _make_plugin_runner(None, None, calls)
    assert _run_plugin_pass_cov(["t.py::test_a"], tmp_path, empty_runner, None, 5.0) is None


def test_matrix_engine_validation_and_payload_budget() -> None:
    with pytest.raises(ValueError, match="Row mismatch"):
        CoverageMatrix(["a:1"], ["t1", "t2"], [[1]], [1])
    with pytest.raises(ValueError, match="Column mismatch"):
        CoverageMatrix(["a:1", "a:2"], ["t1"], [[1]], [1])
    with pytest.raises(ValueError, match="binary"):
        CoverageMatrix(["a:1"], ["t1"], [[2]], [1])
    with pytest.raises(ValueError, match="Outcome elements"):
        CoverageMatrix(["a:1"], ["t1"], [[1]], [2])

    cm = CoverageMatrix(["a.py:1", "a.py:2"], ["t1", "t2"], [[1, 0], [0, 1]], [1, 0])
    assert cm.test_ids == ["t1", "t2"]
    assert cm.num_statements == 2
    assert cm.matrix == [[1, 0], [0, 1]]
    assert cm.outcomes == [1, 0]
    with pytest.raises(KeyError):
        cm.get_spectrum("missing.py:9")

    eng = SBFLEngine()
    assert eng.generate_diagnostic_payload([]).top_fault == "NONE:0"
    long_scores = [
        SBFLScore(
            statement=f"very/long/package/module_section_{i}/component_file_name_{i}.py:{100 + i}",
            ochiai=0.9 - i * 0.1,
            tarantula=0.8,
            dstar=4.0,
            calibrated_ochiai=0.9 - i * 0.1,
            spectrum=SpectrumCounts(n_ef=2, n_ep=0, n_nf=0, n_np=1),
            rank=i + 1,
        )
        for i in range(4)
    ]
    assert len(eng.generate_diagnostic_payload(long_scores, top_k=4).top_candidates) == 1


def test_matrix_engine_def_use_ranking_and_line_classification(tmp_path: Path) -> None:
    assert _extract_file_def_use_maps("def broken(:") == ({}, {})
    src_file = tmp_path / "logic.py"
    src_file.write_text(
        "def run(x):\n    unused_v = 1\n    val = x + 1\n    probe = val + 2\n    return val\n",
        encoding="utf-8",
    )
    defs_m, uses_m = _extract_file_def_use_maps(src_file.read_text(encoding="utf-8"))
    assert "x" in defs_m[1]
    assert _score_stmt_def_use(5, {5}, {"val"}, defs_m, uses_m) == 1.0
    assert _score_stmt_def_use(3, {5}, {"val"}, defs_m, uses_m) > 0.6
    assert _score_stmt_def_use(4, {5}, {"val"}, defs_m, uses_m) > 0.3
    assert _score_stmt_def_use(2, {5}, {"val"}, defs_m, uses_m) == 0.1
    assert _score_stmt_def_use(99, {5}, {"val"}, defs_m, uses_m) == 0.0

    recs = [
        CoverageRecord(
            test_id="f1", passed=False, executed_statements=["logic.py:2", "logic.py:5"]
        ),
        CoverageRecord(test_id="p1", passed=True, executed_statements=["logic.py:1"]),
    ]
    best, ranked, _ = rank_bridge_coverage(
        recs, norm_hint="logic.py", preferred_locations=[("logic.py", 5)], search_roots=[tmp_path]
    )
    assert best is not None
    assert best.statement == "logic.py:5"
    assert ranked[0].rank == 1
    assert rank_bridge_coverage(recs, norm_hint="other.py")[0] is None


def test_matrix_engine_classify_and_error_headers() -> None:
    p_l, f_l, s_l, x_l, e_l = [], [], [], [], []
    _classify_pytest_line("tests/t.py::test_ok PASSED", p_l, f_l)
    _classify_pytest_line("tests/t.py::test_err ERROR", p_l, f_l, error_tests=e_l)
    _classify_pytest_line("tests/t.py::test_sk SKIPPED", p_l, f_l, skipped_tests=s_l)
    _classify_pytest_line("tests/t.py::test_xf XFAIL", p_l, f_l, xfailed_tests=x_l)
    _classify_pytest_line("plain output line", p_l, f_l)
    assert p_l == ["tests/t.py::test_ok"]
    assert e_l == ["tests/t.py::test_err"]
    assert s_l == ["tests/t.py::test_sk"]
    assert x_l == ["tests/t.py::test_xf"]
    assert _extract_error_header(["E   AssertionError: boom"]) == ("AssertionError", "boom")
    assert _extract_error_header(["E   assert 1 == 2"]) == ("AssertionError", "assert 1 == 2")
    assert _extract_error_header(["no error"]) == ("TestFailure", "Test failed")


def test_bridge_core_lookups_traceback_and_parse(tmp_path: Path) -> None:
    app_file = tmp_path / "pkg" / "engine.py"
    app_file.parent.mkdir(parents=True)
    app_file.write_text("def calc(x):\n    return x / 0\n", encoding="utf-8")

    assert _lookup_passed_line_count({("pkg/engine.py", 2): 3}, "other/pkg/engine.py", 2) == 3
    assert _lookup_passed_line_count({("engine.py", 2): 5}, "engine.py", 2) == 5
    assert _lookup_passed_line_count({("engine.py", 2): 4}, "pkg/engine.py", 2) == 4
    assert _lookup_frame_code({("pkg/engine.py", 2): "return x / 0"}, "x/pkg/engine.py", 2) == (
        "return x / 0"
    )
    assert _lookup_frame_code({("engine.py", 2): "return x / 0"}, "engine.py", 2) == "return x / 0"
    assert _read_source_line(None, tmp_path, "pkg/engine.py", 2) == "return x / 0"
    assert _read_source_line(None, tmp_path, "pkg/missing.py", 2) == ""

    tb_lines = [
        "___ test_fail ___",
        "pkg/engine.py:2: in calc",
        ">   return x / 0",
        "E   ZeroDivisionError: division by zero",
    ]
    err_t, err_m, locs, _cnts, fmap = _parse_traceback_diagnostics(tb_lines, "pkg/engine.py")
    assert err_t == "ZeroDivisionError"
    assert "division" in err_m
    assert locs == [("pkg/engine.py", 2)]
    assert fmap[("pkg/engine.py", 2)] == "return x / 0"

    bridge = SBFLPytestBridge(cwd=tmp_path)
    sum_only = bridge.parse_pytest_output("1 failed, 2 passed, 1 skipped in 0.1s", "", 1)
    assert (sum_only.passed_count, sum_only.failed_count, sum_only.skipped_count) == (2, 1, 1)
    assert bridge.parse_pytest_output("internal crash", "", 2).error_count == 1


def test_bridge_core_diagnose_tri_pass_and_main(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    app_file = tmp_path / "pkg" / "engine.py"
    app_file.parent.mkdir(parents=True)
    app_file.write_text("def calc(x):\n    return x / 0\n", encoding="utf-8")
    bridge = SBFLPytestBridge(cwd=tmp_path)

    fail_out = (
        "tests/t.py::test_pass PASSED\n"
        "tests/t.py::test_fail FAILED\n"
        "___ test_fail ___\n"
        "pkg/engine.py:2: in calc\n"
        ">   return x / 0\n"
        "E   ZeroDivisionError: division by zero\n"
    )
    pass_out = "tests/t.py::test_pass PASSED\ntests/t.py::test_flaky PASSED\n"
    flaky_out = (
        "tests/t.py::test_pass PASSED\n"
        "tests/t.py::test_flaky FAILED\n"
        "pkg/engine.py:2: in calc\n"
        "E   RuntimeError: transient\n"
    )

    summary, loc = bridge.run_and_diagnose(
        ["pytest", "tests/t.py"],
        target_file_hint="pkg/engine.py",
        collect_pass_coverage=False,
        run_sub_fn=lambda **kw: (1, fail_out, ""),
    )
    assert summary.failed_count == 1
    assert loc is not None
    assert (loc.file_path, loc.line_number) == ("pkg/engine.py", 2)
    assert len(bridge.last_hybrid_slices) == 1

    seq = iter([(1, flaky_out, ""), (0, pass_out, ""), (1, flaky_out, "")])
    tri_sum, tri_loc = bridge.run_and_diagnose(
        "pytest tests/t.py",
        target_file_hint="pkg/engine.py",
        collect_pass_coverage=False,
        tri_pass=True,
        run_sub_fn=lambda **kw: next(seq),
    )
    assert tri_sum.exit_code == 0
    assert tri_loc is None
    assert bridge.last_flaky_test_ids == ["tests/t.py::test_flaky"]

    cov_recs = [
        CoverageRecord(test_id="f1", passed=False, executed_statements=["pkg/engine.py:2"]),
        CoverageRecord(test_id="p1", passed=True, executed_statements=["pkg/engine.py:1"]),
    ]
    loc_cov = bridge.extract_failure_location(
        summary, target_file_hint="pkg/engine.py", coverage_records=cov_recs, flaky_filtered_count=1
    )
    assert loc_cov is not None
    assert bridge.last_diagnostic_payload.flaky_filtered_count == 1
    assert sbfl_main([]) == 0
    assert '"flt":"module.py:10"' in capsys.readouterr().out
    assert sbfl_main(["--hybrid-fl", "--cwd", str(tmp_path)]) == 0
    assert '"hybrid_slices"' in capsys.readouterr().out
