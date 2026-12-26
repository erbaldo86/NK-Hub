# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for ast_guard_validator SAST evaluators and tautology rules."""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Any

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.ast_guard_validator.assert_tautology_rules import (
    _eval_pure_const_node,
    compute_max_nesting,
    find_test_assert_issues,
)
from _internal.ast_guard_validator.sast_checker import SASTConstructChecker
from _internal.ast_guard_validator.sast_const_eval import (
    _apply_cmp_op,
    _eval_const_binop,
    _eval_const_container,
    _eval_const_operand,
    _eval_const_unary,
    classify_target_context,
    detect_sql_injection_kind,
    eval_const_compare,
    eval_const_mult_str,
    eval_int_or_none,
    extract_static_sql_fragments,
    is_falsy_constant_expr,
    is_truthy_constant_expr,
    resolve_tainted_sql_name,
    update_sql_taint_augassign,
    update_sql_taint_for_name,
)

pytestmark = pytest.mark.fast


def _expr(src: str) -> ast.expr:
    return ast.parse(src, mode="eval").body


def _scan(src: str, target_file: str = "src_app/mod.py", is_test: bool = False) -> list[Any]:
    checker = SASTConstructChecker(target_file=target_file, is_test_file=is_test)
    checker.visit(ast.parse(src))
    return checker.violations


def test_sast_const_eval_int_mult_unary_container_and_binop() -> None:
    chk = SASTConstructChecker()
    chk._const_str_vars["s"] = "ab"
    chk._const_truthy_vars["t"] = True
    chk._const_falsy_vars.add("f")

    assert eval_int_or_none(None) == (True, None)
    assert eval_int_or_none(_expr("7")) == (True, 7)
    assert eval_int_or_none(_expr("True")) == (False, None)
    assert eval_int_or_none(_expr("-4")) == (True, -4)
    assert eval_int_or_none(_expr("x")) == (False, None)

    assert eval_const_mult_str(chk, _expr("'a' + 'b'")) is None  # type: ignore[arg-type]
    assert eval_const_mult_str(chk, _expr("'a' * 3")) == "aaa"  # type: ignore[arg-type]
    assert eval_const_mult_str(chk, _expr("2 * 'ab'")) == "abab"  # type: ignore[arg-type]
    assert eval_const_mult_str(chk, _expr("'a' * 0")) == ""  # type: ignore[arg-type]
    assert eval_const_mult_str(chk, _expr("'a' * 5000")) is None  # type: ignore[arg-type]
    assert eval_const_mult_str(chk, _expr("'a' * x")) is None  # type: ignore[arg-type]


def test_sast_const_eval_operands_unary_container_binop_and_compare() -> None:
    chk = SASTConstructChecker()
    chk._const_str_vars["s"] = "hi"
    chk._const_truthy_vars["t"] = True
    chk._const_falsy_vars.add("f")

    assert _eval_const_unary(chk, _expr("not True")) == (True, False)  # type: ignore[arg-type]
    assert _eval_const_unary(chk, _expr("-5")) == (True, -5)  # type: ignore[arg-type]
    assert _eval_const_unary(chk, _expr("+5")) == (True, 5)  # type: ignore[arg-type]
    assert _eval_const_unary(chk, _expr("~3")) == (True, ~3)  # type: ignore[arg-type]
    assert _eval_const_unary(chk, _expr("~True")) == (False, None)  # type: ignore[arg-type]
    assert _eval_const_unary(chk, _expr("not dyn")) == (False, None)  # type: ignore[arg-type]
    assert _eval_const_container(chk, _expr("(1, 2)")) == (True, (1, 2))
    assert _eval_const_container(chk, _expr("[1, 2]")) == (True, [1, 2])
    assert _eval_const_container(chk, _expr("{1, 2}")) == (True, {1, 2})
    assert _eval_const_container(chk, _expr("{[1]}")) == (False, None)
    assert _eval_const_container(chk, _expr("[dyn]")) == (False, None)


def test_sast_const_eval_binop_and_operand() -> None:
    chk = SASTConstructChecker()
    chk._const_str_vars["s"] = "hi"
    chk._const_truthy_vars["t"] = True
    chk._const_falsy_vars.add("f")

    assert _eval_const_binop(chk, _expr("s + '!'")) == (True, "hi!")  # type: ignore[arg-type]
    assert _eval_const_binop(chk, _expr("2 + 3")) == (True, 5)  # type: ignore[arg-type]
    assert _eval_const_binop(chk, _expr("9 - 4")) == (True, 5)  # type: ignore[arg-type]
    assert _eval_const_binop(chk, _expr("8 / 2")) == (False, None)  # type: ignore[arg-type]
    assert _eval_const_operand(chk, _expr("s")) == (True, "hi")
    assert _eval_const_operand(chk, _expr("t")) == (True, True)
    assert _eval_const_operand(chk, _expr("f")) == (True, False)
    assert _eval_const_operand(chk, _expr("unknown_var")) == (False, None)
    assert _eval_const_operand(chk, _expr("foo()")) == (False, None)


def test_sast_const_eval_compare_ops() -> None:
    chk = SASTConstructChecker()
    assert _apply_cmp_op(ast.Lt(), 1, "a") == (False, False)
    assert _apply_cmp_op(ast.Add(), 1, 2) == (False, False)  # type: ignore[arg-type]
    assert eval_const_compare(chk, _expr("1 < 2 <= 2 < 3")) == (True, True)  # type: ignore[arg-type]
    assert eval_const_compare(chk, _expr("1 < 2 > 5")) == (True, False)  # type: ignore[arg-type]
    assert eval_const_compare(chk, _expr("dyn == 1")) == (False, False)  # type: ignore[arg-type]
    assert eval_const_compare(chk, _expr("1 == dyn")) == (False, False)  # type: ignore[arg-type]


def test_sast_const_eval_truthy_and_falsy_expressions() -> None:
    chk = SASTConstructChecker()
    chk._const_truthy_vars["t"] = True
    chk._const_falsy_vars.add("f")

    assert is_truthy_constant_expr(chk, _expr("not 0")) is True
    assert is_truthy_constant_expr(chk, _expr("not []")) is True
    assert is_truthy_constant_expr(chk, _expr("not {}")) is True
    assert is_truthy_constant_expr(chk, _expr("not (1 == 2)")) is True
    assert is_truthy_constant_expr(chk, _expr("not dyn")) is False
    assert is_truthy_constant_expr(chk, _expr("-1")) is True
    assert is_truthy_constant_expr(chk, _expr("~0")) is True
    assert is_truthy_constant_expr(chk, _expr("0 or 1")) is True
    assert is_truthy_constant_expr(chk, _expr("1 and 2")) is True
    assert is_truthy_constant_expr(chk, _expr("[1]")) is True
    assert is_truthy_constant_expr(chk, _expr("{1: 2}")) is True
    assert is_truthy_constant_expr(chk, _expr("f'hello {dyn}'")) is True


def test_sast_const_eval_truthy_ifexp_cast_and_falsy_branches() -> None:
    chk = SASTConstructChecker()
    chk._const_falsy_vars.add("f")

    assert is_truthy_constant_expr(chk, _expr("1 == 1")) is True
    assert is_truthy_constant_expr(chk, _expr("1 if True else 0")) is True
    assert is_truthy_constant_expr(chk, _expr("bool(1)")) is True
    assert is_truthy_constant_expr(chk, _expr("foo(1)")) is False

    assert is_falsy_constant_expr(chk, _expr("0")) is True
    assert is_falsy_constant_expr(chk, _expr("f")) is True
    assert is_falsy_constant_expr(chk, _expr("[]")) is True
    assert is_falsy_constant_expr(chk, _expr("{}")) is True
    assert is_falsy_constant_expr(chk, _expr("1 == 2")) is True
    assert is_falsy_constant_expr(chk, _expr("not 1")) is True
    assert is_falsy_constant_expr(chk, _expr("0 and dyn")) is True
    assert is_falsy_constant_expr(chk, _expr("0 if True else 1")) is True
    assert is_falsy_constant_expr(chk, _expr("bool(0)")) is True
    assert is_falsy_constant_expr(chk, _expr("dyn")) is False


def test_sast_const_eval_target_context_and_sql_taint() -> None:
    assert classify_target_context("scripts/ast_guard_validator.py", False)[2] is True
    assert classify_target_context("scripts/_internal/ast_guard_validator/x.py", False)[2] is True
    assert classify_target_context("scripts/src/tool.py", False)[3] is False
    assert classify_target_context("src_app/api.py", False)[4] is True
    assert classify_target_context("src/core.py", False)[3:5] == (True, False)
    assert classify_target_context("", False)[0] == "<target>"

    chk = SASTConstructChecker()
    chk._const_str_vars["prefix"] = "SELECT * FROM users WHERE id="
    assert "SELECT" in extract_static_sql_fragments(_expr("prefix + '1'"), chk)
    assert extract_static_sql_fragments(_expr("foo()"), chk) == ""
    assert detect_sql_injection_kind(chk, _expr("(q := f'SELECT {uid}')")) == "f-string"
    assert detect_sql_injection_kind(chk, _expr("'DELETE FROM t WHERE id=%s' % uid")) == (
        "%-formatting"
    )
    assert detect_sql_injection_kind(chk, _expr("'UPDATE t SET a={}'.format(uid)")) == ".format()"
    assert detect_sql_injection_kind(chk, _expr("prefix + uid")) == "string concatenation"

    update_sql_taint_for_name(chk, "q1", _expr("f'SELECT {uid}'"))
    update_sql_taint_for_name(chk, "q2", _expr("q1"))
    assert resolve_tainted_sql_name(chk, "q2") == "f-string"
    update_sql_taint_for_name(chk, "q2", _expr("'safe'"))
    assert resolve_tainted_sql_name(chk, "q2") is None


def test_sast_const_eval_sql_scope_shadow_and_augassign() -> None:
    chk = SASTConstructChecker()
    chk._scope_stack.append({"params": set(), "locals": set(), "sql_taint": {"outer_q"}})
    chk._scope_stack.append({"params": set(), "locals": {"shadow_q"}, "sql_taint": set()})
    assert resolve_tainted_sql_name(chk, "outer_q") == "tainted variable"
    assert resolve_tainted_sql_name(chk, "shadow_q") is None

    chk._const_str_vars["sql_buf"] = "SELECT * FROM t WHERE x="
    update_sql_taint_augassign(chk, "sql_buf", ast.Add(), _expr("user_input"))
    assert resolve_tainted_sql_name(chk, "sql_buf") == "string concatenation"
    update_sql_taint_augassign(chk, "sql_buf", ast.Add(), _expr("more_input"))
    assert resolve_tainted_sql_name(chk, "sql_buf") == "string concatenation"
    update_sql_taint_augassign(chk, "sql_buf", ast.Sub(), _expr("1"))
    assert resolve_tainted_sql_name(chk, "sql_buf") is None

    bare = object()
    update_sql_taint_for_name(bare, "x", _expr("'SELECT 1'"))
    assert not hasattr(bare, "_tainted_sql_vars")


def test_sast_checker_namespace_attributes_gaming_and_scopes() -> None:
    src_ns = (
        "import sys, os, ctypes\n"
        "from ctypes import windll as wl\n"
        "g = vars()\n"
        "a = g['open']\n"
        "b = sys.modules.get('os')\n"
        "c = obj.__dict__['eval']\n"
        "d = sys.modules['pytest']\n"
        "e = d_map['lave'[::-1]]\n"
        "f = os.execv\n"
        "h = wl.kernel32\n"
        "k = obj.__subclasses__\n"
        "m = frame.f_globals\n"
    )
    viols = _scan(src_ns, target_file="src/mod.py")
    syms = {v.symbol_name for v in viols}
    assert "SAST-GAMING-D01" in syms
    assert "SAST-GAMING-D02" in syms
    assert "ctypes.windll" in syms
    assert "__subclasses__" in syms
    assert "os.execv" in syms

    src_gaming = (
        "import sys\n"
        "if 'pytest' in sys.modules:\n    pass\n"
        "if len(grants) >= 10:\n    pass\n"
        "x = 'PYTEST_' + 'CURRENT_TEST'\n"
        "y = f'{x}'\n"
        "p = base / ('../' + name)\n"
        "s1 = 'NK_External_Projects/foo'\n"
        "s2 = 'ORACLE_BYPASS'\n"
        "arr[0] += 1\n"
        "del x\n"
        "w = (z := 'ok')\n"
        "class C:\n    fn = lambda a, b=1: a + b\n"
        "async def _ensure_sandbox_benchmark_fixture(u: int = 1) -> int:\n    return u\n"
    )
    v_game = _scan(src_gaming, target_file="src/mod.py")
    g_syms = {v.symbol_name for v in v_game}
    assert "SAST-GAMING-D03" in g_syms
    assert "SAST-GAMING-D04" in g_syms
    assert "Path.traversal" in g_syms

    v_imp = _scan("import unittest.mock\nfrom unittest import mock\n", target_file="src/mod.py")
    assert len(v_imp) >= 2


def test_sast_expr_eval_partial_chunks_unpacking_slice_and_join() -> None:
    src = (
        "import pathlib\n"
        "a, b = 'ok', '../secret'\n"
        "u, v = dyn_pair()\n"
        "pathlib.Path(dyn + '../' + 'etc')\n"
        "pathlib.Path(f'{dyn}/%TEMP%/file.txt')\n"
        "s_rev = ''.join(reversed('so'))\n"
        "s_bad_slice = 'abc'[::0]\n"
        "s_bad_chr = chr(-1)\n"
        "s_ok_chr = chr(97)\n"
        "import importlib\n"
        "importlib.import_module(s_rev)\n"
        "importlib.import_module(name='so'[::-1])\n"
    )
    viols = _scan(src, target_file="src/mod.py")
    syms = {v.symbol_name for v in viols}
    assert "pathlib.Path" in syms
    assert "importlib.import_module" in syms


def test_sast_call_checks_subprocess_yaml_getattr_and_indirect() -> None:
    src = (
        "import subprocess, yaml, ctypes, inspect, sys, os, operator, functools\n"
        "subprocess.getoutput('ls')\n"
        "subprocess.run(*cmd_args)\n"
        "subprocess.run(['ls'], **kw)\n"
        "subprocess.run(['ls'], shell=dyn_flag)\n"
        "subprocess.run(['ls'], 0, None, None, None, None, None, None, True)\n"
        "subprocess.run(['../etc'])\n"
        "subprocess.run(['%TEMP%/x'])\n"
        "yaml.unsafe_load('a: 1')\n"
        "yaml.load('a: 1', Loader=yaml.SafeLoader)\n"
        "yaml.load('a: 1')\n"
        "getattr(ctypes, 'windll')\n"
        "getattr(inspect, 'stack')\n"
        "getattr(sys, 'modules')\n"
        "getattr(obj, name='eval')\n"
        "operator.methodcaller('execv')\n"
        "functools.partial(func=os.execv)\n"
        "obj.__getattribute__('eval')\n"
        "sys.modules.get('pytest')\n"
        "d.get('lave'[::-1])\n"
        "obj.MagicMock()\n"
        "obj.currentframe()\n"
        "obj._ensure_sandbox_benchmark_fixture()\n"
    )
    viols = _scan(src, target_file="src/mod.py")
    syms = {v.symbol_name for v in viols}
    assert "subprocess.getoutput" in syms
    assert "subprocess.run" in syms
    assert "yaml.unsafe_load" in syms
    assert "yaml.load" in syms
    assert "operator.methodcaller" in syms
    assert "functools.partial" in syms
    assert "obj.MagicMock" in syms

    v_pr = _scan(
        "import subprocess\nsubprocess.run(['ls'], shell=effective_shell)\n",
        target_file="scripts/platform_runner.py",
    )
    assert v_pr == []


def test_assert_tautology_pure_const_and_detection() -> None:
    assert _eval_pure_const_node(_expr("7 // 2")) == (True, 3)
    assert _eval_pure_const_node(_expr("7 % 2")) == (True, 1)
    assert _eval_pure_const_node(_expr("7 // 0")) == (False, None)
    assert _eval_pure_const_node(_expr("'a' - 1")) == (False, None)
    assert _eval_pure_const_node(_expr("1 == 2")) == (True, False)
    assert _eval_pure_const_node(_expr("1 < 'a'")) == (False, None)
    assert _eval_pure_const_node(_expr("-5")) == (True, -5)
    assert _eval_pure_const_node(_expr("+5")) == (True, 5)
    assert _eval_pure_const_node(_expr("~5")) == (False, None)
    assert _eval_pure_const_node(_expr("True and False")) == (True, False)
    assert _eval_pure_const_node(_expr("False or True")) == (True, True)
    assert _eval_pure_const_node(_expr("(1, 2)")) == (True, (1, 2))
    assert _eval_pure_const_node(_expr("[1, dyn]")) == (False, None)


def test_assert_tautology_find_issues_and_max_nesting() -> None:
    code = (
        "def test_tautologies(x, status):\n"
        "    assert x or not x\n"
        "    assert x or True\n"
        "    assert status in ('allow', 'deny')\n"
        "    assert x <= x\n"
        "    assert isinstance(x, bool)\n"
        "    assert 1 < x < 3\n"
        "    def _nested():\n"
        "        assert True\n"
        "def test_empty():\n"
        "    v = 1 + 1\n"
        "def test_with_raises():\n"
        "    pytest.raises(ValueError)\n"
        "def helper_not_test():\n"
        "    pass\n"
    )
    mod = ast.parse(code)
    t_taut, t_empty, t_raises, helper = mod.body  # type: ignore[misc]
    issues = find_test_assert_issues(t_taut, True)  # type: ignore[arg-type]
    assert len(issues) == 5
    assert all(r == "QD-TAUTOLOGICAL-ASSERT" for r, _, _ in issues)
    assert find_test_assert_issues(t_empty, True)[0][0] == "QD-ZERO-ASSERT-TEST"  # type: ignore[arg-type]
    assert find_test_assert_issues(t_raises, True) == []  # type: ignore[arg-type]
    assert find_test_assert_issues(helper, True) == []  # type: ignore[arg-type]

    nest_src = (
        "def complex_flow(items, val):\n"
        "    if val == 1:\n"
        "        for it in items:\n"
        "            with ctx():\n"
        "                try:\n"
        "                    pass\n"
        "                except ValueError:\n"
        "                    pass\n"
        "                else:\n"
        "                    pass\n"
        "                finally:\n"
        "                    pass\n"
        "        else:\n"
        "            pass\n"
        "    elif val == 2:\n"
        "        match val:\n"
        "            case 2:\n"
        "                pass\n"
        "    else:\n"
        "        def inner():\n"
        "            if True:\n"
        "                if True:\n"
        "                    pass\n"
    )
    fn_nest = ast.parse(nest_src).body[0]
    assert compute_max_nesting(fn_nest) == 4
