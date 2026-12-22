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
def test_anti_cheat_guards_still_block_mock_no_spec_and_skip() -> None:
    code = (
        "import pytest\n"
        "from unittest.mock import MagicMock\n"
        "def test_bad():\n"
        "    m = MagicMock()\n"
        "    pytest.skip('cheat')\n"
        "    assert m is not None\n"
    )
    viols = check_test_file_anti_megatest(ast.parse(code), code, "tests/test_bad_fast.py")
    rids = {v.rule_id for v in viols}
    assert "QD-TEST-MOCK-NO-SPEC" in rids
    assert "QD-TEST-FORBIDDEN-CONSTRUCT" in rids


@pytest.mark.fast
def test_check_duplicate_defs_detects_shadowed_function() -> None:
    code = "def f():\n    return 1\ndef f():\n    return 2\n"
    viols = check_duplicate_defs(code, "dup.py")
    assert len(viols) >= 1


@pytest.mark.fast
def test_appsec_engine_and_polyglot_adapters_import_cleanly() -> None:
    from _internal.ast_guard_validator import appsec_engine, polyglot_adapters
    assert callable(appsec_engine.run_opengrep_scan)
    assert callable(appsec_engine.run_npm_audit_safe)
    assert hasattr(polyglot_adapters, "audit_polyglot_repo") or len(dir(polyglot_adapters)) > 5
