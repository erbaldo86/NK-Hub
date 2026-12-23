# -*- coding: utf-8 -*-
"""Domain suite: AST Guard, anti-cheat rules, fission-rules disabled, duplicate defs, and AppSec."""
from __future__ import annotations

import ast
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
