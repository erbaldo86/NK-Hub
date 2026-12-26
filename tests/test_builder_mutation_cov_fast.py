# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for builder_mutation_gate math, AST, helpers, and gate."""

from __future__ import annotations

import ast
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.builder_mutation_gate.ast_contracts import (
    MutantOutcome,
    _build_baseline_abort_report,
    _build_final_gate_report,
    _build_missing_target_report,
    _build_syntax_error_report,
    _build_vacuous_pass_report,
    apply_node_mutation,
    is_boundary_context,
    is_path_div_binop,
    iter_owned_children,
    match_operator_for_node,
    replace_unary_not_child,
)
from _internal.builder_mutation_gate.kill_matrix_math import (
    _collect_mutants_for_targets,
    _evaluate_grid_rows,
    _has_grid_cap_violation,
    _record_mutant_outcome,
    _resolve_kill_matrix_status,
    _scope_mutant_id,
    _sign_kill_matrix_payload,
    compute_marginal_values_and_dominated,
    extract_all_nodeids_from_junit,
    extract_killing_nodeids_from_junit,
    select_test_portfolio_action,
)
from _internal.builder_mutation_gate.mutant_ast_gen import (
    MutantSpec,
    _materialize_mutant,
    find_touched_functions,
    generate_audit_mutants,
    has_executable_python_diff,
)
from _internal.builder_mutation_gate.sandbox_mut_helpers import (
    _collect_parallel_futures,
    _compute_mut_timeouts,
    _has_pkg_submod_ref,
    _has_stem_ref,
    _owning_grid_test_set,
    _resolve_pool_baseline,
    _run_cloned_mutant_nvme,
    _run_cloned_mutant_with_cancel,
    _split_own_by_stem,
    _to_mutant_outcome,
    open_diff_pool,
)
from _internal.builder_mutation_gate.value_matrix import (
    merge_diff_aware_candidates,
    order_diff_aware_tests,
    run_grid_gardener_cli,
    run_mutation_gate,
    select_diff_aware_tests,
)

pytestmark = pytest.mark.fast


def test_kill_matrix_junit_parsing_and_xxe_guard(tmp_path: Path) -> None:
    assert extract_killing_nodeids_from_junit(tmp_path / "missing.xml") == ()
    assert extract_all_nodeids_from_junit(tmp_path / "missing.xml") == ()

    bad_xml = tmp_path / "corrupt.xml"
    bad_xml.write_text("<testsuite><unclosed>", encoding="utf-8")
    assert extract_killing_nodeids_from_junit(bad_xml) == ()

    xxe_xml = tmp_path / "xxe.xml"
    xxe_xml.write_text("<!DOCTYPE x [<!ENTITY e 'v'>]><testsuite/>", encoding="utf-8")
    with pytest.raises(ValueError, match="ENTITY"):
        extract_killing_nodeids_from_junit(xxe_xml)

    xml_p = tmp_path / "junit.xml"
    xml_p.write_text(
        "<testsuite>"
        '<testcase classname="tests.test_a.TestSuite" file="tests/test_a.py" name="test_fail">'
        "<failure>boom</failure></testcase>"
        '<testcase classname="tests.test_b" name="test_err"><error>err</error></testcase>'
        '<testcase classname="tests.test_c.TestC" name="test_cls_ok"/>'
        '<testcase classname="" name="test_bare"/>'
        "</testsuite>",
        encoding="utf-8",
    )
    assert extract_killing_nodeids_from_junit(xml_p) == (
        "tests/test_a.py::TestSuite::test_fail",
        "tests/test_b.py::test_err",
    )
    assert len(extract_all_nodeids_from_junit(xml_p)) == 4


def test_kill_matrix_dominance_portfolio_and_grid_rows(tmp_path: Path) -> None:
    km = {
        "m1": ["t_strong", "t_weak"],
        "m2": ["t_strong", "<exit:1>"],
        "m3": ["t_p0"],
    }
    res = compute_marginal_values_and_dominated(
        km,
        ["t_strong", "t_weak", "t_zero", "t_p0"],
        p0_pinned=["t_p0"],
    )
    assert res["dominated_nodeids"] == ["t_weak", "t_zero"]
    assert res["marginal_values"]["t_strong"] == 2
    assert res["marginal_values"]["t_weak"] == 0
    assert res["protected_nodeids"] == ["t_p0"]

    assert _scope_mutant_id("a\\b.py", "MUT-1") == "a/b.py::MUT-1"
    assert _scope_mutant_id("a.py", "a.py::MUT-1") == "a.py::MUT-1"
    out_km: Dict[str, List[str]] = {}
    _record_mutant_outcome(out_km, "m1", (), 1)
    _record_mutant_outcome(out_km, "m2", (), 0)
    assert out_km == {"m1": ["<exit:1>"], "m2": []}
    assert _resolve_kill_matrix_status(True, 2, 1) == "FAIL"
    assert _resolve_kill_matrix_status(False, 0, 0) == "UNMEASURED"
    assert _resolve_kill_matrix_status(False, 2, 2) == "PASS"


def test_kill_matrix_portfolio_zones_and_cap_violations() -> None:
    assert _has_grid_cap_violation(["GRID_CAP_EXCEEDED:G0:120"], ["G0"]) is True
    assert _has_grid_cap_violation(["OTHER:G1"], ["G0"]) is False
    assert select_test_portfolio_action("G0", 125, 50)["zone"] == "RED"
    assert select_test_portfolio_action("G0", 95, 50)["sub_operator"] == "O3b_REPLACE_DOMINATED"
    assert select_test_portfolio_action("G0", 110, 50)["sub_operator"] == "O3c_SET_COVER_COMPACT"
    assert select_test_portfolio_action("G0", 40, 20)["zone"] == "GREEN"


def test_kill_matrix_collect_sign_and_gardener_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "ws"
    stg = ws / ".staging"
    (ws / "scripts").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "calc.py").write_text(
        "def add(a, b, c):\n"
        "    if a > 0 and b > 0:\n"
        "        return a + b\n"
        "    if c < 0:\n"
        "        return b - c\n"
        "    return b\n",
        encoding="utf-8",
    )
    muts = _collect_mutants_for_targets(ws, stg, ["scripts/calc.py"], 4)
    assert len(muts) >= 2
    signed = _sign_kill_matrix_payload({"status": "PASS"}, stg, ws, None)
    assert "report_signature" in signed

    grid_rep = _evaluate_grid_rows(HUB_ROOT, None, "G0")
    assert grid_rep["grids"][0]["grid_id"] == "G0"
    rc = run_grid_gardener_cli(
        SimpleNamespace(workspace_root=str(HUB_ROOT), lane_id=None, grid="G0", json=False),
        HUB_ROOT,
    )
    assert rc in (0, 1)
    assert "[GRID-GARDENER]" in capsys.readouterr().out


def test_ast_contracts_matchers_and_mutators() -> None:
    src = (
        "def sample(a, b, base_dir):\n"
        "    x: int = 1\n"
        "    p = base_dir / 'sub'\n"
        "    s = 'hi' + 'there'\n"
        "    t = 'a'\n"
        "    t += 'b'\n"
        "    k = a + b\n"
        "    k += 2\n"
        "    ok = (not a) and (b > 0)\n"
        "    for i in range(5):\n"
        "        pass\n"
        "    if a:\n"
        "        return True\n"
        "    if b:\n"
        "        return None\n"
        "    return k\n"
    )
    mod = ast.parse(src)
    fn = mod.body[0]
    assert len(iter_owned_children(fn.body[0])) == 2  # type: ignore[attr-defined]
    path_div = fn.body[1].value  # type: ignore[attr-defined]
    assert is_path_div_binop(path_div) is True
    assert match_operator_for_node(path_div, fn.body[1]) is None  # type: ignore[attr-defined]
    assert match_operator_for_node(fn.body[2].value, fn.body[2]) is None  # type: ignore[attr-defined]
    assert match_operator_for_node(fn.body[4], fn) is None  # type: ignore[attr-defined]
    assert match_operator_for_node(fn.body[5].value, fn.body[5]) == "BinOpFlip"  # type: ignore[attr-defined]
    assert match_operator_for_node(fn.body[6], fn) == "AugAssignFlip"  # type: ignore[attr-defined]
    assert match_operator_for_node(fn.body[9].body[0], fn.body[9]) == "BoolReturnFlip"  # type: ignore[attr-defined]
    assert match_operator_for_node(fn.body[10].body[0], fn.body[10]) is None  # type: ignore[attr-defined]
    assert match_operator_for_node(fn.body[11], fn) == "ReturnNoneFlip"  # type: ignore[attr-defined]
    cmp_node = ast.Compare(left=ast.Constant(1), ops=[ast.Eq()], comparators=[ast.Constant(1)])
    assert is_boundary_context(ast.Constant(True), cmp_node) is False


def test_ast_contracts_apply_and_reports(tmp_path: Path) -> None:
    un_parent = ast.parse("not flag", mode="eval")
    assert replace_unary_not_child(None, un_parent.body) == ""  # type: ignore[arg-type]
    assert apply_node_mutation(un_parent.body, "UnaryNotDrop", un_parent) == "flag"

    list_parent = ast.parse("f(not x)", mode="eval").body
    assert apply_node_mutation(list_parent.args[0], "UnaryNotDrop", list_parent) == "x"  # type: ignore[attr-defined]

    b_zero = ast.Constant(value=0)
    assert apply_node_mutation(b_zero, "BoundaryOffByOne") == "1"
    b_five = ast.Constant(value=5)
    assert apply_node_mutation(b_five, "BoundaryOffByOne") == "4"
    assert apply_node_mutation(ast.Constant(value=1), "UnknownOp") == "1"

    t0 = time.perf_counter()
    assert not _build_missing_target_report(tmp_path, "a.py", True, 0.8, t0).passed
    assert "SyntaxError" in _build_syntax_error_report("a.py", SyntaxError("bad"), 0.8, t0).message
    assert not _build_baseline_abort_report("a.py", ["f"], 2, 0.8, 0.1).baseline_passed
    assert _build_vacuous_pass_report(
        tmp_path, "a.py", [], 0.8, 0.1, executable_diff=True
    ).status == ("UNMEASURED")
    assert _build_vacuous_pass_report(tmp_path, "a.py", ["f"], 0.8, 0.1).passed is True

    out_k = MutantOutcome(
        mutant_id="m1",
        operator="BinOpFlip",
        function_name="f",
        line_number=2,
        killed=True,
        exit_code=1,
        timed_out=False,
        duration_sec=0.1,
    )
    out_s = out_k.model_copy(update={"mutant_id": "m2", "killed": False, "exit_code": 0})
    assert _build_final_gate_report("a.py", ["f"], [1], [out_k], False, 0.8, 0.1).passed is True
    assert (
        "budget" in _build_final_gate_report("a.py", ["f"], [1, 2], [out_k], True, 0.8, 0.1).message
    )
    assert not _build_final_gate_report(
        "a.py", ["f"], [1, 2], [out_k, out_s], False, 0.8, 0.1
    ).passed


def test_mutant_ast_gen_diff_and_audit_mutants() -> None:
    pre = '"""doc."""\ndef f(x):\n    """old."""\n    return x + 1\n'
    post_doc = '"""new doc."""\ndef f(x):\n    """new."""\n    return x + 1\n'
    post_chg = (
        "class C:\n"
        "    def f(self, x, y):\n"
        "        if x > 0 and x < 10:\n"
        "            return x + 1\n"
        "        if y != 0 or not x:\n"
        "            return y - 1\n"
        "        return False\n"
    )
    assert has_executable_python_diff(pre, post_doc) is False
    assert has_executable_python_diff(pre, "def bad(:") is True
    assert has_executable_python_diff("def bad(:", post_doc) is True
    assert has_executable_python_diff(None, post_chg) is True

    assert find_touched_functions(pre, "def bad(:") == set()
    assert find_touched_functions(None, post_chg) == {"C.f"}
    assert find_touched_functions("def bad(:", post_chg) == {"C.f"}

    assert generate_audit_mutants("m.py", post_chg, max_audit_mutants=0) == []
    muts = generate_audit_mutants("m.py", post_chg, max_audit_mutants=5)
    assert len(muts) == 5
    tree = ast.parse(post_chg)
    assert (
        _materialize_mutant(tree, "m.py", post_chg, 1, "BinOpFlip", "missing_fn", 0, tree) is None
    )
    assert _materialize_mutant(tree, "m.py", post_chg, 1, "BinOpFlip", "C.f", 999, tree) is None


def test_sandbox_mut_helpers_and_value_matrix_diff_selection(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    stg = ws / ".staging"
    (ws / "tests").mkdir(parents=True)
    (stg / "tests").mkdir(parents=True)
    (ws / "tests" / "test_alpha_fast.py").write_text("import alpha_mod\n", encoding="utf-8")
    (ws / "tests" / "test_pkg_fast.py").write_text("import my_pkg\n", encoding="utf-8")
    (ws / "tests" / "test_other.py").write_text("x = 1\n", encoding="utf-8")

    assert _has_stem_ref(ws, stg, "tests/test_alpha_fast.py", "alpha_mod") is True
    assert _has_stem_ref(ws, stg, "tests/test_alpha_fast.py", "utils") is False
    assert _has_pkg_submod_ref(ws, stg, "tests/test_pkg_fast.py", "scripts/_internal/my_pkg/cli.py")
    assert _owning_grid_test_set(ws, stg, "scripts/foo.py") == set()
    assert _split_own_by_stem(
        ws, stg, ["tests/test_alpha_fast.py", "tests/test_other.py"], "alpha_mod"
    ) == (
        ["tests/test_alpha_fast.py"],
        ["tests/test_other.py"],
    )

    ordered = order_diff_aware_tests(
        ws, stg, "scripts/alpha_mod.py", ["tests/test_other.py", "tests/test_alpha_fast.py"]
    )
    assert ordered[0] == "tests/test_alpha_fast.py"
    merged = merge_diff_aware_candidates(
        ws,
        stg,
        "scripts/alpha_mod.py",
        ["tests/test_other.py"],
        ["tests/test_alpha_fast.py", "tests/test_pkg_fast.py"],
    )
    assert "tests/test_alpha_fast.py" in merged
    assert select_diff_aware_tests(ws, stg, "scripts/alpha_mod.py", ["tests/test_other.py"]) == [
        "tests/test_other.py"
    ]


def test_sandbox_mut_helpers_timeouts_cancel_futures_and_gate_di(tmp_path: Path) -> None:
    assert _compute_mut_timeouts(["t.py"], 10.0, 60.0, False) == (10.0, 60.0)
    assert _compute_mut_timeouts(["t1.py", "t2.py"], 10.0, 60.0, True)[0] == 50.0
    assert _compute_mut_timeouts(["t1.py"], 10.0, 60.0, True, base_dur=10.0)[0] == 21.0

    mut = MutantSpec(
        mutant_id="m1",
        operator="BinOpFlip",
        rel_path="a.py",
        function_name="f",
        line_number=2,
        original_snippet="a + b",
        mutated_snippet="a - b",
        mutated_source="def f(a, b):\n    return a - b\n",
    )
    assert _to_mutant_outcome(mut, 124, 1.0).timed_out is True
    assert _to_mutant_outcome(mut, 2, 0.2).crashed is True
    ev = threading.Event()
    ev.set()
    assert _run_cloned_mutant_nvme(tmp_path, "a.py", mut, ["t.py"], 5.0, ev).timed_out is True
    assert (
        _run_cloned_mutant_with_cancel(tmp_path, "a.py", mut, ["t.py"], 5.0, ev).timed_out is True
    )

    f_done: Future[MutantOutcome] = Future()
    f_done.set_result(_to_mutant_outcome(mut, 1, 0.1))
    outs, exh = _collect_parallel_futures([f_done], 10.0, time.perf_counter())
    assert len(outs) == 1
    assert exh is False


def test_sandbox_mut_helpers_pool_baseline_and_gate_di(tmp_path: Path) -> None:
    class _FakePool:
        def __init__(self, *a: Any, **k: Any) -> None:
            self.calls = 0

        def __enter__(self) -> _FakePool:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

        def run_baseline(self, *_a: Any) -> Tuple[int, float]:
            self.calls += 1
            return 0, 0.2

        def evaluate_mutants(
            self, _rel: str, muts: List[MutantSpec], *_a: Any
        ) -> Tuple[List[MutantOutcome], bool, Any]:
            return [_to_mutant_outcome(m, 1, 0.1) for m in muts], False, None

    ws = tmp_path / "gate_ws"
    stg = ws / ".staging"
    (ws / "scripts").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    (ws / "scripts" / "calc.py").write_text("def f(a, b):\n    return a + b\n", encoding="utf-8")
    (stg / "scripts" / "calc.py").write_text("def f(a, b):\n    return a * b\n", encoding="utf-8")

    cache: Dict[Tuple[str, ...], Tuple[bool, float]] = {}
    with open_diff_pool(ws, stg, worker_pool_cls=_FakePool) as pool:
        assert _resolve_pool_baseline(pool, ["t.py"], 5.0, cache) == (True, 0.2)
        assert _resolve_pool_baseline(pool, ["t.py"], 5.0, cache) == (True, 0.2)
        assert pool.calls == 1
        rep = run_mutation_gate(
            ws,
            "scripts/calc.py",
            ["tests/t.py"],
            shared_pool=pool,
            baseline_cache=cache,
            run_fn=lambda *a: (0, 0.1),
        )
        assert rep.passed is True
        assert rep.report_signature is not None


def test_ast_contracts_all_appliers_and_owning_grid_set() -> None:
    cmp_n = ast.parse("a == b", mode="eval").body
    assert apply_node_mutation(cmp_n, "ComparisonFlip") == "a != b"
    bool_n = ast.parse("a and b", mode="eval").body
    assert apply_node_mutation(bool_n, "BoolOpFlip") == "a or b"
    bin_n = ast.parse("a + b", mode="eval").body
    assert apply_node_mutation(bin_n, "BinOpFlip") == "a - b"
    aug_n = ast.parse("x += 1").body[0]
    assert apply_node_mutation(aug_n, "AugAssignFlip") == "x -= 1"
    bret_n = ast.parse("def f():\n    return True\n").body[0].body[0]  # type: ignore[attr-defined]
    assert apply_node_mutation(bret_n, "BoolReturnFlip") == "return False"
    rnone_n = ast.parse("def f():\n    return 42\n").body[0].body[0]  # type: ignore[attr-defined]
    assert apply_node_mutation(rnone_n, "ReturnNoneFlip") == "return None"

    call_path = ast.parse("Path('a') / 'b'", mode="eval").body
    assert is_path_div_binop(call_path) is True  # type: ignore[arg-type]
    assert (
        len(
            _owning_grid_test_set(HUB_ROOT, HUB_ROOT / ".staging", "scripts/ast_guard_validator.py")
        )
        >= 1
    )

    f_pending: Future[MutantOutcome] = Future()
    outs_p, exh_p = _collect_parallel_futures([f_pending], 0.0, time.perf_counter() - 1.0)
    assert outs_p == []
    assert exh_p is True
