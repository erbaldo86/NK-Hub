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

from _internal.ast_guard_validator import (
    MAX_INTERNAL_SCRIPT_LOC,
    MAX_SCRIPT_LOC,
    WARN_INTERNAL_SCRIPT_LOC,
    check_duplicate_defs,
    check_script_max_loc,
)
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
    assert [v.rule_id for v in viols if v.rule_id in ("QD-TEST-EFF-LOC", "QD-TEST-PARAM-LIMIT", "QD-TEST-ASSERT-BUDGET")] == []
    assert collect_anti_goodhart_violations(tree, rel_path="tests/test_sample_fast.py", source_code=code) == []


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
    ag_viols = collect_anti_goodhart_violations(tree, rel_path="tests/test_bad_fast.py", source_code=code)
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
    (app_dir / "sample.py").write_text("import urllib.request\ndef fetch(url):\n    return urllib.request.urlopen(url)\n", encoding="utf-8")
    scan = appsec_engine.scan_appsec_directory(tmp_path)
    assert any(f.get("rule_id") == "APPSEC-SSRF-UNVALIDATED-URL" for f in scan.get("findings", []))
    assert callable(appsec_engine.run_appsec_scan)
    assert callable(appsec_engine.run_external_appsec_scanners)
    # Behavioral tests for polyglot_adapters (HUB-TST-008-R1)
    assert polyglot_adapters.run_fe_max_loc_check("const a = 1;\n" * 10, "ui/a.ts", max_loc=20) is None
    fe_v = polyglot_adapters.run_fe_max_loc_check("const a = 1;\n" * 25, "ui/a.ts", max_loc=20)
    assert fe_v is not None and fe_v.rule_id == "FE-MAX-LOC"
    assert polyglot_adapters.run_fe_max_loc_check("x\n" * 25, "ui/a.ts", pre_code="x\n" * 30, max_loc=20) is None
    assert polyglot_adapters.run_fe_max_loc_check("x\n" * 31, "ui/a.ts", pre_code="x\n" * 30, max_loc=20) is not None
    with pytest.raises(ValueError):
        polyglot_adapters.resolve_adapter_binary("unknown_tool", tmp_path)
    bin_dir = tmp_path / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    tsc_path = bin_dir / ("tsc.cmd" if sys.platform == "win32" else "tsc")
    tsc_path.write_text("@echo off\n", encoding="utf-8")
    assert polyglot_adapters.resolve_adapter_binary("tsc", tmp_path) == str(tsc_path)


@pytest.mark.fast
def test_check_script_max_loc_policy_provenance_and_scalar(tmp_path: Path) -> None:
    assert (MAX_SCRIPT_LOC, WARN_INTERNAL_SCRIPT_LOC, MAX_INTERNAL_SCRIPT_LOC) == (600, 800, 1200)
    assert check_script_max_loc("x = 1\n" * 900, "tests/test_any.py", repo_root=tmp_path) == []
    pol = tmp_path / "nk_genome" / "configs" / "code_shape_policy.json"
    _write_json(
        pol,
        {
            "schema_version": "nk-code-shape-v3.1",
            "profiles": {
                "control-plane": {"max_formatted_lines": {"value": 750, "provenance": "LOCAL"}}
            },
        },
    )
    root_py = str(tmp_path / "scripts" / "nk_verify_engine.py")
    int_py = str(tmp_path / "scripts" / "_internal" / "pkg" / "mod.py")
    assert check_script_max_loc("x = 1\n" * 750, root_py) == []
    v_root = check_script_max_loc("x = 1\n" * 751, root_py)
    assert len(v_root) == 1 and v_root[0].severity == "HIGH" and v_root[0].line_number == 751
    assert check_script_max_loc("x = 1\n" * 750, int_py) == []
    v_int = check_script_max_loc("x = 1\n" * 751, int_py)
    assert len(v_int) == 1 and v_int[0].severity == "HIGH" and v_int[0].line_number == 751
    # Plain integer schema is also accepted (including explicit repo_root with relative path)
    _write_json(pol, {"profiles": {"control-plane": {"max_formatted_lines": 750}}})
    assert check_script_max_loc("x = 1\n" * 750, "scripts/rel_only.py", repo_root=tmp_path) == []
    assert check_script_max_loc("x = 1\n" * 750, root_py) == []
    assert len(check_script_max_loc("x = 1\n" * 751, root_py)) == 1


@pytest.mark.fast
def test_check_script_max_loc_arch_baseline_ratchet_and_staging_overlay(tmp_path: Path) -> None:
    _write_json(
        tmp_path / "nk_genome" / "configs" / "code_shape_policy.json",
        {
            "profiles": {
                "control-plane": {"max_formatted_lines": {"value": 750, "provenance": "LOCAL"}}
            }
        },
    )
    _write_json(
        tmp_path / "nk_tracking" / "arch_baseline.json",
        {
            "schema_version": "nk-code-shape-v3.1",
            "profile": "control-plane",
            "files": {
                "./scripts\\_internal\\nk_hook_gate\\constants.py": {"lines": 799},
                "scripts/_internal/legacy_loc.py": {"loc": 780},
                "scripts/_internal/bad_entry.py": "not-a-dict",
            },
        },
    )
    stg_target = str(
        tmp_path
        / ".staging"
        / "lanes"
        / "w0_adr_guard"
        / "scripts"
        / "_internal"
        / "nk_hook_gate"
        / "constants.py"
    )
    assert check_script_max_loc("x = 1\n" * 799, stg_target) == []
    v_grow = check_script_max_loc("x = 1\n" * 800, stg_target)
    assert len(v_grow) == 1 and v_grow[0].severity == "HIGH" and v_grow[0].line_number == 800
    loc_key_target = str(tmp_path / "scripts" / "_internal" / "legacy_loc.py")
    assert check_script_max_loc("x = 1\n" * 780, loc_key_target) == []
    assert len(check_script_max_loc("x = 1\n" * 781, loc_key_target)) == 1
    bad_target = str(tmp_path / "scripts" / "_internal" / "bad_entry.py")
    assert len(check_script_max_loc("x = 1\n" * 751, bad_target)) == 1
    new_target = str(tmp_path / "scripts" / "_internal" / "brand_new.py")
    assert len(check_script_max_loc("x = 1\n" * 751, new_target)) == 1


@pytest.mark.fast
def test_check_script_max_loc_missing_policy_fallback(tmp_path: Path) -> None:
    root_py = str(tmp_path / "scripts" / "tool.py")
    int_py = str(tmp_path / "scripts" / "_internal" / "pkg" / "mod.py")
    # Missing policy: root=600, internal=800 warn / 1200 block
    assert check_script_max_loc("x = 1\n" * 600, root_py) == []
    v_root = check_script_max_loc("x = 1\n" * 601, root_py)
    assert len(v_root) == 1
    assert v_root[0].severity == "HIGH"
    assert v_root[0].line_number == 601
    assert check_script_max_loc("x = 1\n" * 800, int_py) == []
    v_warn = check_script_max_loc("x = 1\n" * 801, int_py)
    assert len(v_warn) == 1
    assert v_warn[0].severity == "LOW"
    assert v_warn[0].line_number == 801
    v_blk = check_script_max_loc("x = 1\n" * 1201, int_py)
    assert len(v_blk) == 1
    assert v_blk[0].severity == "HIGH"
    assert v_blk[0].line_number == 1201


@pytest.mark.fast
def test_check_script_max_loc_corrupt_policy_and_relative_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root_py = str(tmp_path / "scripts" / "tool.py")
    # Corrupt JSON, non-dict JSON, and bool/non-positive values fall back safely
    pol = tmp_path / "nk_genome" / "configs" / "code_shape_policy.json"
    pol.parent.mkdir(parents=True, exist_ok=True)
    pol.write_text("{corrupt-json", encoding="utf-8")
    assert len(check_script_max_loc("x = 1\n" * 601, root_py)) == 1
    _write_json(pol, ["not", "a", "dict"])
    assert len(check_script_max_loc("x = 1\n" * 601, root_py)) == 1
    _write_json(pol, {"profiles": {"control-plane": {"max_formatted_lines": {"value": True}}}})
    assert len(check_script_max_loc("x = 1\n" * 601, root_py)) == 1
    # Relative path from empty dir without scripts/ falls back to module hub root cleanly
    empty_cwd = tmp_path / "empty_cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)
    assert check_script_max_loc("x = 1\n" * 50, "scripts/virtual_demo.py") == []
    assert check_script_max_loc("x = 1\n" * 50, "scripts/../outside.py") == []


@pytest.mark.fast
def test_check_script_max_loc_explicit_max_loc_override(tmp_path: Path) -> None:
    _write_json(
        tmp_path / "nk_genome" / "configs" / "code_shape_policy.json",
        {
            "profiles": {
                "control-plane": {"max_formatted_lines": {"value": 750, "provenance": "LOCAL"}}
            }
        },
    )
    _write_json(
        tmp_path / "nk_tracking" / "arch_baseline.json",
        {"files": {"scripts/tool.py": {"lines": 900}}},
    )
    root_py = str(tmp_path / "scripts" / "tool.py")
    assert check_script_max_loc("x = 1\n" * 500, root_py, max_loc=500) == []
    v_low = check_script_max_loc("x = 1\n" * 501, root_py, max_loc=500)
    assert len(v_low) == 1 and v_low[0].severity == "HIGH" and v_low[0].line_number == 501
    assert check_script_max_loc("x = 1\n" * 950, root_py, max_loc=950) == []


@pytest.mark.fast
def test_check_script_max_loc_declarative_exemption_and_relative_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_json(
        tmp_path / "nk_genome" / "configs" / "code_shape_policy.json",
        {
            "profiles": {
                "control-plane": {
                    "max_formatted_lines": {"value": 750, "provenance": "LOCAL"},
                    "declarative_exemption": {
                        "max_cc": {"value": 3, "provenance": "LOCAL"},
                        "zero_io": {"value": True, "provenance": "LOCAL"},
                        "max_formatted_lines": {"value": 780, "provenance": "LOCAL"},
                    },
                }
            }
        },
    )
    decl_py = str(tmp_path / "scripts" / "tables.py")
    pure_760 = "\n".join(f"C_{i} = {i}" for i in range(760)) + "\n"
    assert check_script_max_loc(pure_760, decl_py) == []
    io_760 = "import subprocess\n" + "\n".join(f"C_{i} = {i}" for i in range(759)) + "\n"
    assert len(check_script_max_loc(io_760, decl_py)) == 1
    assert len(check_script_max_loc("def broken(:\n" + "x = 1\n" * 759, decl_py)) == 1
    # Zero and negative policy values must be rejected (M2 _pos_int boundary)
    _write_json(
        tmp_path / "nk_genome" / "configs" / "code_shape_policy.json",
        {"profiles": {"control-plane": {"max_formatted_lines": {"value": 0}}}},
    )
    assert len(check_script_max_loc("x = 1\n" * 601, decl_py)) == 1
    # Relative staging path from non-hub CWD resolves policy from module root/lane (R1-P1-02)
    empty_cwd = tmp_path / "other_cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)
    assert check_script_max_loc("x = 1\n" * 650, ".staging/lanes/w0/scripts/tool.py") == []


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


