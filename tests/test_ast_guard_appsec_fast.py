# -*- coding: utf-8 -*-
"""Domain suite: AST Guard, anti-cheat rules, fission-rules disabled, duplicate defs, and AppSec."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.ast_guard_validator import check_duplicate_defs
from _internal.ast_guard_validator.validator import ASTGuardValidator
from _internal.ast_guard_validator.anti_goodhart_rules import collect_anti_goodhart_violations
from _internal.ast_guard_validator.quality_diff_rules import check_test_file_anti_megatest


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.fast
def test_leancore_disables_fission_rules_allows_parametrize_and_subtest() -> None:
    code = (
        "import pytest\n"
        "@pytest.mark.parametrize('x', list(range(12)))\n"
        "def test_table(x):\n"
        "    assert x >= 0\n"
        "def test_long():\n"
        + "".join(f"    v{i} = {i}\n" for i in range(65))
        + "    assert v0 == 0\n"
    )
    tree = ast.parse(code)
    viols = check_test_file_anti_megatest(tree, code, "tests/test_sample_fast.py")
    assert [
        v.rule_id
        for v in viols
        if v.rule_id in ("QD-TEST-EFF-LOC", "QD-TEST-PARAM-LIMIT", "QD-TEST-ASSERT-BUDGET")
    ] == []
    assert (
        collect_anti_goodhart_violations(
            tree, rel_path="tests/test_sample_fast.py", source_code=code
        )
        == []
    )


@pytest.mark.fast
def test_anti_cheat_guards_still_block_mock_no_spec_skip_and_tautology() -> None:
    code = (
        "import pytest\n"
        "from unittest.mock import MagicMock\n"
        "def test_bad():\n"
        "    m = MagicMock()\n"
        "    pytest.skip('cheat')\n"
        "    assert 'AUTH' or m()\n"
        "    assert m() in {'ALLOW', 'DENY'}\n"
        "    assert isinstance(m(), bool)\n"
    )
    tree = ast.parse(code)
    viols = check_test_file_anti_megatest(tree, code, "tests/test_bad_fast.py")
    rids = {v.rule_id for v in viols}
    assert "QD-TEST-MOCK-NO-SPEC" in rids
    assert "QD-TEST-FORBIDDEN-CONSTRUCT" in rids
    taut_lines = {v.line_number for v in viols if v.rule_id == "QD-TAUTOLOGICAL-ASSERT"}
    assert {6, 7, 8}.issubset(taut_lines)
    ag_viols = collect_anti_goodhart_violations(
        tree, rel_path="tests/test_bad_fast.py", source_code=code
    )
    assert any(v.get("rule_id") == "QD-TAUTOLOGICAL-ASSERT" for v in ag_viols)


@pytest.mark.fast
def test_check_duplicate_defs_detects_shadowed_function() -> None:
    code = "def f():\n    return 1\ndef f():\n    return 2\n"
    viols = check_duplicate_defs(code, "dup.py")
    assert len(viols) >= 1


@pytest.mark.fast
def test_appsec_engine_and_polyglot_adapters_behavior(tmp_path: Path) -> None:
    from _internal.ast_guard_validator import appsec_engine, polyglot_adapters

    vuln_py = "def f(x):\n    return eval(x)\n"
    clean_py = "def f(x):\n    return x + 1\n"
    sast_vuln = ASTGuardValidator.check_sast_constructs(vuln_py, target_file="sample.py")
    sast_clean = ASTGuardValidator.check_sast_constructs(clean_py, target_file="clean.py")
    assert any(v.violation_type.value == "SAST_VIOLATION" for v in sast_vuln)
    assert sast_clean == []
    app_dir = tmp_path / "src_app"
    app_dir.mkdir()
    (app_dir / "sample.py").write_text(
        "import urllib.request\ndef fetch(url):\n    return urllib.request.urlopen(url)\n",
        encoding="utf-8",
    )
    scan = appsec_engine.scan_appsec_directory(tmp_path)
    assert any(f.get("rule_id") == "APPSEC-SSRF-UNVALIDATED-URL" for f in scan.get("findings", []))
    assert callable(appsec_engine.run_appsec_scan)
    assert callable(appsec_engine.run_external_appsec_scanners)
    # Behavioral tests for polyglot_adapters (HUB-TST-008-R1)
    assert (
        polyglot_adapters.run_fe_max_loc_check("const a = 1;\n" * 10, "ui/a.ts", max_loc=20) is None
    )
    fe_v = polyglot_adapters.run_fe_max_loc_check("const a = 1;\n" * 25, "ui/a.ts", max_loc=20)
    assert fe_v is not None and fe_v.rule_id == "FE-MAX-LOC"
    assert (
        polyglot_adapters.run_fe_max_loc_check(
            "x\n" * 25, "ui/a.ts", pre_code="x\n" * 30, max_loc=20
        )
        is None
    )
    assert (
        polyglot_adapters.run_fe_max_loc_check(
            "x\n" * 31, "ui/a.ts", pre_code="x\n" * 30, max_loc=20
        )
        is not None
    )
    with pytest.raises(ValueError):
        polyglot_adapters.resolve_adapter_binary("unknown_tool", tmp_path)
    bin_dir = tmp_path / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    tsc_path = bin_dir / ("tsc.cmd" if sys.platform == "win32" else "tsc")
    tsc_path.write_text("@echo off\n", encoding="utf-8")
    assert polyglot_adapters.resolve_adapter_binary("tsc", tmp_path) == str(tsc_path)


@pytest.mark.fast
def test_anti_megatest_exemptions_helper_chain_and_external_app() -> None:
    code = (
        "import pytest\n"
        "from unittest.mock import MagicMock\n"
        "@pytest.fixture\n"
        "def sample_fix():\n"
        "    return 1\n"
        "def _h_leaf(x):\n"
        "    return _h_mid(x)\n"
        "def _h_mid(x):\n"
        "    return _h_leaf(x)\n"
        "def _h_entry(x):\n"
        "    return _h_mid(x) + _h_leaf(x)\n"
        "def test_exempt_one(sample_fix):\n"
        "    _h_entry(sample_fix)\n"
        "    assert True\n"
        "def test_kept_one():\n"
        "    m = MagicMock()\n"
        "    assert m() is not None\n"
        "class TestSuite:\n"
        "    def test_subtest_behavior(self):\n"
        "        self.subTest(i=1)\n"
        "        assert 1 == 1\n"
    )
    tree = ast.parse(code)
    target = "tests/test_exempt_chain_fast.py"
    ex = (f"{target}::test_exempt_one",)
    viols = check_test_file_anti_megatest(tree, code, target, exemptions=ex)
    syms_rules = {(v.symbol_name, v.rule_id) for v in viols}
    assert ("test_exempt_one", "QD-TAUTOLOGICAL-ASSERT") not in syms_rules
    assert ("test_kept_one", "QD-TEST-MOCK-NO-SPEC") in syms_rules
    assert ("TestSuite::test_subtest_behavior", "QD-TAUTOLOGICAL-ASSERT") in syms_rules
    assert ("TestSuite::test_subtest_behavior", "QD-TEST-FORBIDDEN-CONSTRUCT") not in syms_rules

    ext_viols = check_test_file_anti_megatest(tree, code, target, exemptions=ex, external_app=True)
    ext_syms_rules = {(v.symbol_name, v.rule_id) for v in ext_viols}
    assert ("test_exempt_one", "QD-TAUTOLOGICAL-ASSERT") not in ext_syms_rules
    assert ("test_kept_one", "QD-TEST-MOCK-NO-SPEC") in ext_syms_rules
    assert ("TestSuite::test_subtest_behavior", "QD-TEST-FORBIDDEN-CONSTRUCT") in ext_syms_rules
    assert ("TestSuite::test_subtest_behavior", "QD-TAUTOLOGICAL-ASSERT") in ext_syms_rules


_EXEMPT_GRAPH_SAMPLE = (
    "import pytest\n"
    "@pytest.fixture\n"
    "def shared_fix():\n"
    "    return 1\n"
    "def _h_cycle_a():\n"
    "    return _h_cycle_b() + unknown_fn()\n"
    "def _h_cycle_b():\n"
    "    return _h_cycle_a()\n"
    "def _h_leaf():\n"
    "    return 42\n"
    "def _h_shared():\n"
    "    return _h_leaf()\n"
    "def test_ex_only(shared_fix):\n"
    "    assert _h_cycle_a() + _h_shared() + shared_fix > 0\n"
    "def test_non_ex():\n"
    "    assert _h_shared() == 42\n"
)


@pytest.mark.fast
def test_quality_diff_helper_call_graph() -> None:
    from _internal.ast_guard_validator import quality_diff_rules as qdr

    tree = ast.parse(_EXEMPT_GRAPH_SAMPLE)
    by_name = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    helpers = qdr._collect_local_helpers(tree)
    assert set(helpers) == {"_h_cycle_a", "_h_cycle_b", "_h_leaf", "_h_shared"}
    assert helpers["_h_cycle_a"] == {"_h_cycle_b"}
    assert helpers["_h_shared"] == {"_h_leaf"}
    assert qdr._find_called_local_helpers(by_name["_h_cycle_a"], set(helpers)) == {"_h_cycle_b"}
    assert qdr._find_called_local_helpers(by_name["_h_leaf"], set(helpers)) == set()
    assert qdr._collect_transitive_helpers({"_h_cycle_a", "not_a_helper"}, helpers) == {
        "_h_cycle_a",
        "_h_cycle_b",
    }
    assert qdr._collect_transitive_helpers({"_h_shared"}, helpers) == {"_h_shared", "_h_leaf"}
    assert qdr._collect_transitive_helpers(set(), helpers) == set()


@pytest.mark.fast
def test_quality_diff_helper_exemption_predicates() -> None:
    from _internal.ast_guard_validator import quality_diff_rules as qdr

    tree = ast.parse(_EXEMPT_GRAPH_SAMPLE)
    helpers = qdr._collect_local_helpers(tree)
    callers = qdr._build_helper_callers_map(tree, helpers)
    assert callers["_h_cycle_a"] == {"test_ex_only"}
    assert callers["_h_cycle_b"] == {"test_ex_only"}
    assert callers["_h_shared"] == {"test_ex_only", "test_non_ex"}
    assert callers["_h_leaf"] == {"test_ex_only", "test_non_ex"}
    assert callers["shared_fix"] == {"test_ex_only"}

    target = "tests/test_ex_graph_fast.py"
    ex = (f"{target}::test_ex_only",)
    ex_syms = {"test_ex_only"}
    assert qdr._is_ag_viol_exempt("test_ex_only", target, target, ex, ex_syms, callers) is True
    assert qdr._is_ag_viol_exempt("_h_cycle_b", target, target, ex, ex_syms, callers) is True
    assert qdr._is_ag_viol_exempt("shared_fix", target, target, ex, ex_syms, callers) is True
    assert qdr._is_ag_viol_exempt("_h_shared", target, target, ex, ex_syms, callers) is False
    assert qdr._is_ag_viol_exempt("_h_unknown", target, target, ex, ex_syms, callers) is False


@pytest.mark.fast
def test_anti_goodhart_patch_receiver_disambiguation() -> None:
    from _internal.ast_guard_validator import anti_goodhart_rules as agr

    def _expr(src: str) -> ast.AST:
        return ast.parse(src, mode="eval").body

    mock_patches = (
        "patch",
        "mock.patch",
        "unittest.mock.patch",
        "mocker.patch",
        "self.mocker.patch",
    )
    http_patches = (
        "cli.patch",
        "client.patch",
        "httpx.patch",
        "requests.patch",
        "app.patch",
        "session.patch",
        "self.client.patch",
        "get_client().patch",
    )
    assert all(agr._is_mock_patch_expr(_expr(e)) for e in mock_patches)
    assert not any(agr._is_mock_patch_expr(_expr(e)) for e in http_patches)
    assert all(agr.match_spec_mock_name(_expr(e)) == "patch" for e in mock_patches)
    assert all(agr.match_spec_mock_name(_expr(e)) is None for e in http_patches)
    obj_ok = (
        "patch.object",
        "mock.patch.object",
        "unittest.mock.patch.object",
        "mocker.patch.object",
    )
    assert all(agr.match_spec_mock_name(_expr(e)) == "patch.object" for e in obj_ok)
    assert agr.match_spec_mock_name(_expr("cli.patch.object")) is None
    assert agr.match_spec_mock_name(_expr("get_fn()")) is None
    assert agr.match_spec_mock_name(_expr("mock.Mock")) == "Mock"
    assert agr.match_spec_mock_name(_expr("other_fn")) is None


@pytest.mark.fast
def test_anti_goodhart_patch_ops_and_anti_megatest_http_clients() -> None:
    from _internal.ast_guard_validator import anti_goodhart_rules as agr

    http_code = (
        "def test_http_patch_calls(cli, client, httpx, requests, app, session):\n"
        "    r1 = cli.patch('/a', json={})\n"
        "    r2 = client.patch('/b')\n"
        "    r3 = httpx.patch('http://x')\n"
        "    r4 = requests.patch('http://x')\n"
        "    r5 = app.patch('/c')\n"
        "    r6 = session.patch('/d')\n"
        "    r7 = cli.patch.object('/e')\n"
        "    assert (r1, r2, r3, r4, r5, r6, r7) is not None\n"
    )
    http_tree = ast.parse(http_code)
    assert check_test_file_anti_megatest(http_tree, http_code, "tests/test_http_fast.py") == []
    assert agr.count_transitive_patch_ops(http_tree)["total_mock_refs"] == 0

    real_code = (
        "def test_real_patches(mocker):\n"
        "    p1 = patch('a.b')\n"
        "    p2 = mocker.patch('a.c')\n"
        "    p3 = unittest.mock.patch.object(object, 'x')\n"
        "    p4 = mock.patch.dict({}, {'k': 1})\n"
        "    p5 = pytest.MonkeyPatch.context()\n"
        "    p6 = mock.Mock(spec=int)\n"
        "    p7 = get_fn()()\n"
        "    assert (p1, p2, p3, p4, p5, p6, p7) is not None\n"
    )
    real_tree = ast.parse(real_code)
    viols = check_test_file_anti_megatest(real_tree, real_code, "tests/test_real_fast.py")
    assert len([v for v in viols if v.rule_id == "QD-TEST-MOCK-NO-SPEC"]) == 3
    assert agr.count_transitive_patch_ops(real_tree)["total_mock_refs"] == 6


@pytest.mark.fast
def test_cli_helpers_mjs_extension_scan_and_directory(tmp_path: Path) -> None:
    from _internal.ast_guard_validator import cli_helpers

    assert ".mjs" in cli_helpers.FRONTEND_EXTENSIONS
    clean_mjs = "export const add = (a, b) => a + b;\n"
    assert cli_helpers.scan_frontend_code(clean_mjs, "web/helper.mjs") == []
    bad_mjs = "export const run = (src) => eval(src);\n"
    viols = cli_helpers.scan_frontend_code(bad_mjs, "web/helper.mjs")
    assert any(v.rule_id == "FE-DYNAMIC-EXEC" for v in viols)
    mjs_file = tmp_path / "web/entry.mjs"
    mjs_file.parent.mkdir(parents=True)
    mjs_file.write_text(bad_mjs, encoding="utf-8")
    dir_viols = cli_helpers.scan_frontend_directory(tmp_path)
    assert any(
        v.rule_id == "FE-DYNAMIC-EXEC" and v.file_path.endswith("entry.mjs") for v in dir_viols
    )


@pytest.mark.fast
def test_fe_max_loc_nk_project_threshold_and_explicit_override(tmp_path: Path) -> None:
    from _internal.ast_guard_validator import polyglot_adapters

    check_fe = polyglot_adapters.run_fe_max_loc_check
    _write_json(tmp_path / "nk_project.json", {"name": "demo", "fe_max_loc": 25})
    fe_file = tmp_path / "frontend/src/Panel.tsx"
    fe_file.parent.mkdir(parents=True)
    assert check_fe("const a = 1;\n" * 25, str(fe_file)) is None
    v_over = check_fe("const a = 1;\n" * 26, str(fe_file))
    assert v_over is not None and "FE-MAX-LOC=25" in v_over.message
    assert check_fe("x\n" * 28, str(fe_file), pre_code="x\n" * 30) is None
    assert check_fe("x\n" * 35, str(fe_file), max_loc=40) is None
    assert check_fe("x\n" * 26, "frontend/src/Panel.tsx", repo_root=tmp_path) is not None
    _write_json(tmp_path / "nk_project.json", {"name": "demo", "fe_max_loc": True})
    assert check_fe("x\n" * 50, str(fe_file)) is None


@pytest.mark.fast
def test_fe_max_loc_exempt_globs_staging_and_invalid_cfg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.ast_guard_validator import polyglot_adapters

    check_fe = polyglot_adapters.run_fe_max_loc_check
    _write_json(
        tmp_path / "nk_project.json",
        {
            "fe_max_loc": 15,
            "fe_max_loc_exempt": [
                123,
                "   ",
                "./frontend/src/legacy.tsx",
                "frontend/generated/*.mjs",
                "charts/big.ts",
            ],
        },
    )
    big = "const x = 1;\n" * 30
    staged_ex = str(tmp_path / ".staging/lanes/w2/frontend/src/legacy.tsx")
    staged_glob = str(tmp_path / ".staging/lanes/w2/frontend/generated/api.mjs")
    assert check_fe(big, staged_ex) is None
    assert check_fe(big, staged_glob) is None
    assert polyglot_adapters._strip_fe_staging("frontend/App.tsx") == ""
    assert check_fe(big, str(tmp_path / "frontend/generated/api.mjs")) is None
    assert check_fe(big, "web/charts/big.ts", repo_root=tmp_path) is None
    normal = str(tmp_path / "frontend/src/normal.tsx")
    assert check_fe(big, normal) is not None
    monkeypatch.chdir(tmp_path)
    assert check_fe(big, "frontend/src/normal.tsx") is not None
    assert check_fe(big, "frontend/generated/api.mjs") is None

    monkeypatch.setattr(
        polyglot_adapters, "is_reparse_entry", lambda p: p.name == "nk_project.json"
    )
    assert check_fe(big, normal) is None
    assert check_fe(big, "frontend/src/normal.tsx", repo_root=tmp_path) is None
    monkeypatch.undo()

    (tmp_path / "nk_project.json").write_text("{corrupt", encoding="utf-8")
    assert check_fe(big, normal) is None
    _write_json(tmp_path / "nk_project.json", {"fe_max_loc_exempt": "not-a-list", "fe_max_loc": 10})
    assert check_fe(big, normal) is not None


@pytest.mark.fast
@pytest.mark.parametrize(
    ("rel_path", "expect_exempt"),
    [
        ("frontend/App.tsx", True),
        ("frontend/sub/App.tsx", True),
        ("frontend/a/b/App.tsx", True),
        ("App.gen.ts", True),
        ("ui/App.gen.ts", True),
        ("frontend/generated/a.mjs", True),
        ("frontend/generated/deep/a.mjs", False),
        ("charts/big.ts", True),
        ("web/charts/big.ts", True),
        ("mycharts/big.ts", False),
        ("src/file1.ts", True),
        ("src/file/.ts", False),
        ("vendor/a/b.ts", True),
        ("", False),
    ],
)
def test_fe_max_loc_segment_aware_glob_and_root_confinement(
    tmp_path: Path, rel_path: str, expect_exempt: bool
) -> None:
    from _internal.ast_guard_validator import polyglot_adapters

    proj = tmp_path / "charts/proj"
    _write_json(
        proj / "nk_project.json",
        {
            "fe_max_loc": 10,
            "fe_max_loc_exempt": [
                "frontend/**/*.tsx",
                "**/*.gen.ts",
                "frontend/generated/*.mjs",
                "charts/big.ts",
                "charts/*",
                "src/file?.ts",
                "vendor/**",
            ],
        },
    )
    big = "const x = 1;\n" * 20
    res = polyglot_adapters.run_fe_max_loc_check(big, rel_path, repo_root=proj)
    assert (res is None) is expect_exempt


@pytest.mark.fast
def test_fe_max_loc_root_confinement_blocks_external_ancestors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.ast_guard_validator import polyglot_adapters as pa

    proj, proj2, big = tmp_path / "charts/proj", tmp_path / "proj", "const x = 1;\n" * 20
    _write_json(
        proj / "nk_project.json",
        {"fe_max_loc": 10, "fe_max_loc_exempt": ["charts/*", "charts/big.ts", "**/*.ts", "src/**"]},
    )
    trav_abs, trav_src = f"{proj}/../outside/charts/big.ts", f"{proj}/src/../../outside/big.ts"
    r1_paths = (
        str(tmp_path / "outside/charts/big.ts"),
        "../outside/charts/big.ts",
        trav_abs,
        trav_src,
    )
    assert [
        getattr(pa.run_fe_max_loc_check(big, p, repo_root=proj), "rule_id", None) for p in r1_paths
    ] == ["FE-MAX-LOC"] * 4
    cand_cases = (
        ("../x.ts", None),
        ("a/b.ts", None),
        (".", proj),
        ("../outside/charts/big.ts", proj),
        (trav_abs, proj),
    )
    assert [pa._fe_loc_candidates(p, r) for p, r in cand_cases] == [[], ["a/b.ts"], [], [], []]
    _write_json(
        proj / "nk_project.json",
        {
            "fe_max_loc": 10,
            "fe_max_loc_exempt": ["charts/*", "charts/big.ts", "frontend/generated/*.mjs"],
        },
    )
    (proj / "frontend").mkdir()
    monkeypatch.chdir(proj / "frontend")
    assert pa._fe_loc_candidates("generated/api.mjs", proj) == ["frontend/generated/api.mjs"]
    assert (
        pa.run_fe_max_loc_check(big, str(proj / "src/x.ts")) is not None,
        pa.run_fe_max_loc_check(big, "generated/api.mjs", repo_root=proj) is None,
        pa.run_fe_max_loc_check(big, "../../outside/charts/big.ts", repo_root=proj) is not None,
    ) == (True, True, True)
    _write_json(
        proj / "nk_project.json", {"fe_max_loc": 10, "fe_max_loc_exempt": ["backend/*.mjs"]}
    )
    assert pa.run_fe_max_loc_check(big, "generated/api.mjs", repo_root=proj) is not None
    _write_json(proj2 / "nk_project.json", {"fe_max_loc": 2000, "fe_max_loc_exempt": ["**/*.ts"]})
    monkeypatch.chdir(proj2)
    assert [
        getattr(pa.run_fe_max_loc_check(big * 35, p), "rule_id", None)
        for p in ("../outside/big.ts", f"{proj2}/../outside/charts/big.ts")
    ] == ["FE-MAX-LOC"] * 2
    monkeypatch.setattr(Path, "resolve", lambda *_a, **_k: (_ for _ in ()).throw(OSError("os")))
    os_err_res = (
        pa._rel_posix_to_root(str(proj / "a.ts"), proj),
        pa._find_nk_project_cfg(str(proj / "a.ts")),
    )
    monkeypatch.undo()
    assert os_err_res == ("", (None, None))
