# -*- coding: utf-8 -*-
"""Suite Fast Grid-G4 consolidata (C-041..C-049, C-086, C-087) per AST Guard, DAST & Kernel Gate."""

from __future__ import annotations

import ast
import asyncio
import ctypes
import json
import os
import stat
import subprocess
import sys
import threading
import types
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, load_nk_script_module

from fakes import sovereign_fakes as sf  # noqa: E402
import _internal.ast_guard_validator as agv_models  # noqa: E402
from _internal.ast_guard_validator import (  # noqa: E402
    anti_goodhart_rules as ag_rules,
    appsec_engine as agv_appsec,
    cli_helpers as agv_cli,
    polyglot_adapters as agv_poly,
    quality_diff_rules as qd_rules,
    sast_call_checks as sast_cc,
    sast_checker as sast_mod,
    sast_expr_eval as sast_eval,
    scope_checker as sc_chk,
    signature_collector as sig_col_mod,
    validator as agv_val,
)
import _internal.dast_sandbox_runner as dast_pkg  # noqa: E402
from _internal.dast_sandbox_runner import (  # noqa: E402
    e2e_and_audit as dast_ea,
    e2e_pytest_helpers as dast_ep,
    holdout_ast_guard as dast_hag,
    holdout_verify as dast_hv,
    playwright_c6_runner as dast_pw,
    project_profile as dast_pp,
    sandbox_fs as dast_sfs,
    staging_overlay as dast_so,
    win32_job as dast_wj,
)
from _internal.nk_common.governance_seal import write_governance_lock_seal  # noqa: E402
from _internal.nk_common.isolated_test_runner import run_detached_pytest  # noqa: E402
from _internal.nk_hook_gate.shell_write_detector import _is_authorized_script_invocation  # noqa: E402
from _internal.nk_hook_gate.write_gate import _seg_has_unauthorized_write  # noqa: E402
from _internal.platform_runner import run_pytest_isolated_with_cache  # noqa: E402
from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier  # noqa: E402
from scripts import platform_runner as pr_mod  # noqa: E402

pytestmark = [pytest.mark.fast, pytest.mark.grid_g4]

_C043_SAST_CASES: Tuple[Tuple[str, str, str], ...] = (
    ("from os import system as sh\nsh('id')\n", "<target>", "os.system"),
    ("import importlib\nimportlib.import_module('so'[::-1])\n", "<target>", "importlib.import_module"),
    ("import importlib\nimportlib.import_module(name='os')\n", "<target>", "importlib.import_module"),
    ("from unittest.mock import MagicMock\n", "<target>", "MagicMock"),
    ("obj.MagicMock()\n", "<target>", "obj.MagicMock"),
    ("import subprocess\nsubprocess.run(['ok'], shell=True)\n", "<target>", "subprocess.run"),
    ("import subprocess\nsubprocess.getoutput('id')\n", "<target>", "subprocess.getoutput"),
    ("import subprocess\nsubprocess.run(['id'], **kw)\n", "<target>", "subprocess.run"),
    ("import subprocess\nsubprocess.Popen(['id'], -1, None, None, None, None, None, False, True)\n", "<target>", "subprocess.Popen"),
    ("import subprocess\nsubprocess.run(['../bad'])\n", "<target>", "subprocess.run"),
    ("import subprocess\nsubprocess.run(['$env:TEMP/x'])\n", "<target>", "subprocess.run"),
    ("import yaml\nyaml.unsafe_load('a: 1')\n", "<target>", "yaml.unsafe_load"),
    ("import yaml\nyaml.load('a: 1')\n", "<target>", "yaml.load"),
    ("open(*['../x'])\n", "<target>", "open"),
    ("import ctypes\ngetattr(ctypes, 'windll')\n", "<target>", "ctypes.windll"),
    ("obj.__getattribute__('__subclasses__')\n", "<target>", "__getattribute__"),
    ("globals().get('eval')\n", "<target>", "namespace.get"),
    ("globals().pop('x')\n", "<target>", "namespace.pop"),
    ("from pathlib import Path\nPath('/a/b').joinpath('..', 'c')\n", "<target>", "Path.joinpath"),
    ("import os\nos.path.join('%TEMP%', 'x')\n", "<target>", "os.path.join"),
    ("from functools import partial\npartial(func=exec)\n", "scripts/a.py", "functools.partial"),
    ("map(eval, items)\n", "scripts/a.py", "map"),
    ("from operator import attrgetter\nattrgetter('x', '__globals__')\n", "scripts/a.py", "operator.attrgetter"),
    ("from operator import methodcaller\nmethodcaller('system')\n", "scripts/a.py", "operator.methodcaller"),
    ("import pty\npty.spawn('/bin/sh')\n", "scripts/a.py", "pty.spawn"),
    ("import asyncio\nasyncio.create_subprocess_shell('id')\n", "scripts/a.py", "asyncio.create_subprocess_shell"),
    ("import pickle\npickle.loads(b'x')\n", "scripts/a.py", "pickle.loads"),
    ("import marshal\nmarshal.loads(b'x')\n", "scripts/a.py", "marshal.loads"),
    ("import os\nos.execl('/bin/sh', 'sh')\n", "scripts/a.py", "os.execl"),
    ("import sys\nsys.modules.get('pytest')\n", "scripts/a.py", "SAST-GAMING-D01"),
    ("import sys\nsys.modules.setdefault('pytest', None)\n", "scripts/a.py", "SAST-GAMING-D01"),
    ("import inspect\ngetattr(inspect, 'currentframe')()\n", "scripts/app.py", "SAST-GAMING-D02"),
    ("import inspect\ninspect.stack()\n", "scripts/a.py", "SAST-GAMING-D02"),
    ("async def _ensure_sandbox_benchmark_fixture():\n    pass\n", "scripts/a.py", "SAST-GAMING-D03"),
    ("import subprocess\nsubprocess.run(['ok'], shell=dyn)\n", "scripts/app.py", "subprocess.run"),
    ("__import__(name='subprocess')\n", "scripts/app.py", "__import__"),
    ("__import__('os'[::-1])\n", "scripts/app.py", "__import__"),
    ("import os\ngetattr(obj=os, name='system')\n", "scripts/app.py", "getattr"),
    ("import os\ngetattr(os, name='system')\n", "scripts/app.py", "getattr"),
    ("import sys\nsys.modules.get('os')\n", "scripts/a.py", "sys.modules.get"),
    ("import sys\nx = sys.modules['pytest']\n", "scripts/a.py", "SAST-GAMING-D01"),
    ("x = d['lave'[::-1]]\n", "scripts/a.py", "eval"),
    ("x = frame.f_back\n", "scripts/a.py", "SAST-GAMING-D02"),
    ("p = 'NK_External_Projects/foo'\n", "src_app/a.py", "SAST-GAMING-D03"),
    ("from ctypes import windll\n", "scripts/a.py", "ctypes.windll"),
    ("def f(cur, q):\n    cur.execute(f'SELECT {q}')\n", "scripts/a.py", "execute"),
    ("def f(cur):\n    cur.execute('SELECT ' + x)\n", "scripts/a.py", "execute"),
    ("def f():\n    x = lambda a=1: eval('1')\n    return x\n", "scripts/a.py", "eval"),
    ("if 'pytest' in sys.modules:\n    pass\n", "scripts/a.py", "SAST-GAMING-D01"),
    ("x: int = eval('1')\ny = 1\ny += exec('2')\n", "scripts/a.py", "eval"),
    ("def f():\n    return getattr(builtins, '__import__')\n", "scripts/a.py", "getattr"),
)

_C043_CLEAN_CASES: Tuple[Tuple[str, str], ...] = (
    ("import ctypes, subprocess\nctypes.WinDLL('kernel32', use_last_error=True)\nsubprocess.run(['ok'], shell=False)\n", "<target>"),
    ("import yaml\nyaml.load('a: 1', Loader=yaml.SafeLoader)\n", "<target>"),
    ("import subprocess\nsubprocess.Popen(['id'], -1, None, None, None, None, None, True)\n", "<target>"),
    ("import inspect\ninspect.stack()\n", "tests/test_a.py"),
    ("import subprocess\nsubprocess.run(['ok'], shell=effective_shell)\n", "scripts/platform_runner.py"),
    ("import importlib\nimportlib.import_module('json')\n__import__('json')\ngetattr(obj)\n", "scripts/a.py"),
    ("def f(eval):\n    return eval\n", "scripts/a.py"),
    ("class C:\n    sql = f'SELECT {uid}'\ncur.execute(sql)\n", "scripts/a.py"),
    ("def f(cur):\n    cur.execute('SELECT 1')\n", "scripts/a.py"),
    ("def f(x):\n    return getattr(x, 'safe_attr')\n", "scripts/a.py"),
    ("import ctypes.wintypes\n", "scripts/a.py"),
    ("import shutil\nshutil.copy(f'{dyn}/a', 'b')\n", "scripts/a.py"),
    ("import os\nos.environ.get('X')\n", "scripts/a.py"),
)

_C041_NORM_CASES: Tuple[Tuple[str, str], ...] = (
    ("Optional[int]", "int | None"),
    ("typing.Union[str, None]", "str | None"),
    ("typing_extensions.List[builtins.str]", "list[str]"),
    ("None | str", "str | None"),
    ("List[Tuple[int, str]]", "list[tuple[int, str]]"),
    ("'Optional[bytes]'", "bytes | None"),
    ("NoneType", "None"),
)

_C041_ANN_CASES: Tuple[Tuple[Optional[str], Optional[str]], ...] = (
    ("Optional[int]", "int | None"),
    ("list[int]", "list[int]"),
    ("mod.List", "mod.List"),
    ("typing.List", "list"),
    ("   ", ""),
    ("int", "int"),
    (None, None),
    ("bad syntax(", "bad syntax("),
)

_C042_SCOPE_BAD_CASES: Tuple[Tuple[str, str], ...] = (
    ("def f():\n    x = 1\n    del x\n    return x\n", "after 'del x'"),
    ("def f():\n    y = val\n    val = 1\n    return y\n", "UnboundLocalError"),
    ("def f():\n    cnt += 1\n", "augmented assignment"),
    ("def f():\n    x = 1\n    del x\n    x += 1\n", "augmented assignment"),
    ("def f():\n    x += 1\n    x = 2\n", "augmented assignment"),
    ("def f():\n    undef.x += 1\n", "Undefined name 'undef'"),
    ("def f():\n    return missing_sym\n", "missing_sym"),
)

_C043_TRUTHY_CASES: Tuple[str, ...] = (
    "not []", "not (1 == 2)", "-1", "True or False", "1 if True else 0",
    "bool(1)", "t", "not {}", "[1]", "{1: 2}", "~0", "+1", "True and [1]",
)

_C043_FALSY_CASES: Tuple[str, ...] = (
    "f", "{}", "1 == 2", "not True", "False and True", "0 if True else 1", "bool(0)",
)

_C043_STR_CASES: Tuple[Tuple[str, Optional[str]], ...] = (
    ("'abcd'[1:4:2]", "bd"), ("'abc'[::0]", None), ("'-'.join(['a', 'b'])", "a-b"),
    ("''.join()", None), ("''.join(reversed([1]))", None), ("''.join(reversed('lave'))", "eval"),
    ("chr(0x110000)", None), ("chr('a')", None), ("f'{42:d}'", None), ("'a' + dyn", None),
    ("s * 2", "abab"), ("s * 5000", None), ("'ab' * 1", "ab"), ("'ab' * 0", ""), ("'ab' * -1", ""),
)

_C044_PURE_EVAL_CASES: Tuple[Tuple[str, Tuple[bool, Any]], ...] = (
    ("5 // 2 == 2 and not False", (True, True)),
    ("1 // 0", (False, None)),
    ("7 % 3 == 1 or +1 == 1", (True, True)),
    ("'a' - 'b'", (False, None)),
    ("-True", (False, None)),
    ("-[1, 2][0]", (False, None)),
    ("(1, 2) == [1, 2]", (True, False)),
    ("'a' < 1", (False, None)),
    ("1 + x", (False, None)),
    ("x and True", (False, None)),
    ("(1, x)", (False, None)),
    ("not x", (False, None)),
)

_C045_AG_BAD: Tuple[Tuple[str, str], ...] = (
    ("def _run_x(a):\n    return {'a': a, 'b': 2}\ndef test_x():\n    assert _run_x(1)['a'] == 1\n", "QD-TEST-HELPER-MAX-LOC"),
    ("def _assert_v(x, *args, kw=1, **kwargs):\n    assert x == 1 and args\ndef test_x():\n    _assert_v(1)\n", "QD-TEST-ASSERT-WRAPPER"),
    ("def _bad_raise():\n    raise AssertionError('x')\ndef test_x():\n    _bad_raise()\n", "QD-TEST-ASSERT-WRAPPER"),
    ("def test_p():\n    v = (1, 2, 3, 4, 5, 6, 7)\n    d: dict = {'a': (1, 2, 3, 4), 'b': (5, 6, 7)}\n    assert v == (1,)\n    assert d == {}\n", "QD-TEST-PACKED-ASSERT"),
    ("def _ret7():\n    return (1, 2, 3, 4, 5, 6, 7)\ndef test_r():\n    assert _ret7() == (1,)\n", "QD-TEST-PACKED-ASSERT"),
    ("def _check_w(a, /, b, *va, k=1, **kw):\n    def _inner():\n        assert 1 == 1\n        raise AssertionError('x')\n    assert a == b\ndef test_w():\n    _check_w(1, 1)\n", "QD-TEST-ASSERT-WRAPPER"),
    ("def _run_d():\n    x = {'a': (1, 2, 3, 4), 'b': (5, 6, 7)}\n    return x\ndef test_d():\n    assert _run_d() == {}\n", "QD-TEST-PACKED-ASSERT"),
)

_C045_AG_OK: Tuple[str, ...] = (
    "@fixture\ndef fx():\n    return 1\ndef test_fx(fx):\n    assert fx == 1\n",
    "@pytest.fixture()\ndef fx2():\n    '''doc'''\n    # c\n    return 2\ndef _no_param_a():\n    assert 1 == 1\ndef test_fx2(fx2):\n    _no_param_a()\n    assert fx2 == 2\n",
    "def _p():\n    unittest.mock.patch.object(object, 'x')\n    os.environ.setdefault('A', '1')\n    sys.modules.pop('m', None)\n    setattr(object, 'y', 1)\ndef test_p():\n    _p()\n    assert 1 == 1\n",
    "class TestFoo:\n    def _h(self):\n        MonkeyPatch.context()\n        os.environ.update({'A': '1'})\n    def test_m(self):\n        self._h()\n        os.environ['K'] = 'V'\n        del os.environ['K']\n        assert True\n",
    "def _h1():\n    return _h2()\ndef _h2():\n    return _h1()\ndef test_c():\n    _h1()\n    assert 1 == 1\n",
    "def test_d():\n    assert (((((((1,),),),),),),) == 1\n",
)

_C048_HA_BAD: Tuple[Tuple[str, str, str], ...] = (
    ("def test_a(:", "def test_a(): assert 1 == 1", "holdout_ast_syntax_error_prod"),
    ("def test_a(): assert 1 == 1", "def test_a(:", "holdout_ast_syntax_error_sb"),
    ("def test_a():\n    assert 1 == 1\n", "def test_b():\n    assert 1 == 1\n", "holdout_ast_deleted_test"),
    ("def test_a():\n    assert 1 == 1\n", "def test_a():\n    'doc'\n    ...\n    return\n", "holdout_ast_empty_test_body"),
    ("def test_a():\n    assert 1 == 1\n", "def test_a():\n    assert 7 % 3 == 1 or +1 == 1\n", "holdout_ast_tautological_assert"),
    ("def test_a():\n    assert 1 == 1\n", "def test_a():\n    assert 1 - 2 == -1 and (1, 2) != [1, 2]\n", "holdout_ast_tautological_assert"),
    ("def test_a():\n    assert 1 == 1\n", "@pytest.mark.skip\ndef test_a():\n    pytest.xfail('x')\n    assert 1 == 1\n", "holdout_ast_skip_or_xfail_added"),
    ("class TestC:\n    def test_a(self):\n        assert 1 == 1\n        assert 2 == 2\n", "@pytest.mark.skipif(True)\nclass TestC:\n    def test_a(self):\n        assert 1 == 1\n", "holdout_ast_assert_reduction"),
)

_C048_HA_OK: Tuple[Tuple[str, str], ...] = (
    ("def test_a():\n    assert x == 1\n    assert y == 2\n", "# nk-assert-reduction: ADR-0001\ndef test_a():\n    assert x == 1\n"),
    ("def test_a():\n    assert x == 1\n", "def test_a():\n    def inner():\n        assert True\n    assert x == 1\n"),
    ("def test_a():\n    assert x == 1\n", "def test_a():\n    assert ('a' - 'b') or ('a' < 1) or (1 // 0) or (-True == -1)\n"),
)

_C044_FE_TOKEN_CASES: Tuple[Tuple[Any, Any], ...] = (
    (lambda: agv_cli._try_consume_regex_literal("/unclosed\n", 0), None),
    (lambda: agv_cli._try_consume_regex_literal("/a\\\n/", 0), None),
    (lambda: agv_cli._consume_quoted_span('"a\\"b//c"', 0, '"'), ('"a\\"b//c"', 9)),
    (lambda: agv_cli._consume_block_comment("/* a\nb */x", 0), ("\n", 9)),
    (lambda: agv_cli._step_slash_token("a // b\nc", 2, False, True), ("", 6, True)),
    (lambda: agv_cli._step_slash_token("a // b", 2, False, True), ("", 6, True)),
)

_C047_BLOCKED_FE_CMDS: Tuple[Any, ...] = (
    "npm install lodash", "npm i -D vitest", "npm uninstall foo", "npm update bar", "npm audit fix",
    "npm ci", "yarn", "yarn add react", "pnpm add tsx", "rm -rf node_modules", "bash -c 'rm -rf node_modules'",
    'cmd /c "npm ci"', 'powershell -Command "npm install x"', "pwsh -c 'pnpm install'",
    "node -e=\"require('fs').rmSync('node_modules')\"", "node --eval 'npm install x'",
    "node -p=\"require('fs').unlinkSync('node_modules/x')\"", "npx --call='npm install'",
    'npx --call="npm install"', "npx -c 'npm ci'", "corepack yarn add pkg", "npm exec -- rm -rf node_modules", "npm dedupe",
    "npx -- npm install", "powershell -enc Zm9v", "sh -c 'echo x > node_modules/z'",
    "node -e \"console.log('npm install')\"",
    ["/bin/sh", "-c", "rm -rf node_modules/x"],
)


def _boom_rt(msg: str = "boom") -> Any:
    raise RuntimeError(msg)


def _boom_os(msg: str = "boom") -> Any:
    raise OSError(msg)


def _eval_ast_expr(expr: str) -> ast.AST:
    return ast.parse(expr, mode="eval").body


def _scan_scope(code: str) -> str:
    chk = sc_chk.ScopeIntegrityChecker(global_names=set())
    chk.visit(ast.parse(code))
    return "\n".join(v.message for v in chk.violations)


def _scan_sast(code: str, target_file: str = "<target>") -> List[str]:
    chk = sast_mod.SASTConstructChecker(target_file=target_file)
    chk.visit(ast.parse(code))
    return [v.symbol_name or "" for v in chk.violations]


def _complex_body(branches: int, depth: int) -> str:
    lines = ["def work(x: int) -> int:"]
    for idx in range(branches):
        lines.extend([f"    if x == {idx}:", f"        return {idx}"])
    cur = "    "
    for d in range(depth):
        lines.append(f"{cur}if x > {d}:")
        cur += "    "
    lines.append(f"{cur}return x")
    return "\n".join(lines) + "\n"


class FakeToolhelpK32:
    def __init__(self, rows: List[Tuple[int, int]], closed: List[int]) -> None:
        self._rows, self._closed, self._idx = rows, closed, 0

    def CreateToolhelp32Snapshot(self, *_a: Any) -> int:
        return 123

    def Process32First(self, _snap: Any, pe_ptr: Any) -> int:
        if not self._rows:
            return 0
        self._idx = 1
        pe_ref = ctypes.cast(pe_ptr, ctypes.POINTER(dast_pkg.PROCESSENTRY32)).contents
        pe_ref.th32ProcessID, pe_ref.th32ParentProcessID = self._rows[0]
        return 1

    def Process32Next(self, _snap: Any, pe_ptr: Any) -> int:
        if self._idx >= len(self._rows):
            return 0
        pe_ref = ctypes.cast(pe_ptr, ctypes.POINTER(dast_pkg.PROCESSENTRY32)).contents
        pe_ref.th32ProcessID, pe_ref.th32ParentProcessID = self._rows[self._idx]
        self._idx += 1
        return 1

    def CloseHandle(self, h: Any) -> int:
        self._closed.append(int(h.value or 0))
        return 1


class FakeJobProc:
    def __init__(self, killed: List[str], pid: int = 123, timeout: bool = False) -> None:
        self.pid, self.returncode, self._timeout, self._killed = pid, 0, timeout, killed

    def communicate(self, timeout: float = 0.0) -> Tuple[str, str]:
        _ = timeout
        if self._timeout:
            raise subprocess.TimeoutExpired(["x"], 1.0)
        return "out", ""

    def kill(self) -> None:
        self._killed.append("kill")

    def wait(self, timeout: float = 0.0) -> int:
        _ = timeout
        return 0


class StubDastRunner:
    def __init__(self, _cfg: Any) -> None:
        pass

    async def run_in_sandbox(self, sb: Any, _cmd: Any, **_k: Any) -> dast_pkg.SandboxTelemetryReport:
        return dast_pkg.SandboxTelemetryReport(
            sandbox_id=sb.sandbox_id, sandbox_dir=str(sb.sandbox_dir), command=["py"],
            exit_code=0, duration_sec=0.01, peak_memory_bytes=0, timed_out=False,
            memory_exceeded=False, stdout="ok", stderr="", success=True,
        )


@pytest.fixture
def c041_reexport_ws(tmp_path: Path) -> Tuple[Path, Path, Path, Path]:
    ws = tmp_path / "hub"
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("class Base:\n    pass\nclass Child(Base):\n    def m(self) -> int:\n        return 1\ndef fn(x: int) -> int:\n    return x\n", encoding="utf-8")
    (ws / "scripts" / "b.py").write_text("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from missing import X\nfrom a import Child as AliasC, fn\nfrom a import *\n_LAZY_EXPORT_MAP = {'Lz': ('a', 'Child')}\n", encoding="utf-8")
    lane_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg" / "m.py"
    lane_f.write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "sub").mkdir(parents=True)
    (ws / "sub").mkdir(parents=True)
    (ws / ".staging" / "m.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l1" / "m.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "sub" / "x.py").write_text("x = 1\n", encoding="utf-8")
    ws_np = tmp_path / "hub_noprod"
    (ws_np / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws_np / ".staging" / "lanes" / "l1" / "scripts" / "m.py").write_text("x = 1\n", encoding="utf-8")
    alt_stg_f = tmp_path / "alt" / ".staging" / "scripts" / "a.py"
    alt_stg_f.parent.mkdir(parents=True)
    alt_stg_f.write_text("x = 1\n", encoding="utf-8")
    return ws, lane_f, ws_np, alt_stg_f


@pytest.fixture
def c046_cli_repos(tmp_path: Path) -> Tuple[Path, Path]:
    ws = tmp_path / "ws_cli"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/old.py"]), encoding="utf-8")
    (ws / "scripts" / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "scripts" / "old.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "new.py").write_text("x = 2\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "app.ts").write_text("const a = eval('1');\n", encoding="utf-8")
    repo = tmp_path / "cli_repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "scripts" / "too_long.py").write_text("\n".join(["x = 1"] * 601) + "\n", encoding="utf-8")
    (repo / "tests" / "test_long.py").write_text("\n".join(["def test_a(): pass"] * 610) + "\n", encoding="utf-8")
    return ws, repo


@pytest.fixture
def c047_ov_tree(tmp_path: Path) -> Tuple[Path, Path, Path]:
    root = tmp_path / "repo_ov"
    for d in ("scripts", "extra_dir", "skip_dir", "nk_tracking/sub", "data"):
        (root / d).mkdir(parents=True)
    (root / "data" / "big.bin").write_bytes(b"0" * 50)
    (root / "extra_dir" / "x.txt").write_text("x", encoding="utf-8")
    (root / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "secret.key").write_text("k", encoding="utf-8")
    (root / "scripts" / "old.py").write_text("1", encoding="utf-8")
    stg = root / ".staging"
    (stg / "data").mkdir(parents=True)
    (stg / "scripts" / "__pycache__").mkdir(parents=True)
    (stg / "data" / "small.txt").write_text("a" * 50, encoding="utf-8")
    (stg / "scripts" / "new.py").write_text("2", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["scripts/old.py", "scripts/ghost.py"]}), encoding="utf-8")
    walk_d = tmp_path / "walk_d"
    (walk_d / "rep_dir").mkdir(parents=True)
    (walk_d / "keep.txt").write_text("ok", encoding="utf-8")
    (walk_d / "rep_file.txt").write_text("skip", encoding="utf-8")
    return root, stg, walk_d


@pytest.fixture(scope="module")
def c047_ov_mod_tree(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path, Path]:
    tmp_path = tmp_path_factory.mktemp("c047_ov")
    root = tmp_path / "repo_ov"
    for d in ("scripts", "extra_dir", "skip_dir", "nk_tracking/sub", "data"):
        (root / d).mkdir(parents=True)
    (root / "data" / "big.bin").write_bytes(b"0" * 50)
    (root / "extra_dir" / "x.txt").write_text("x", encoding="utf-8")
    (root / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "secret.key").write_text("k", encoding="utf-8")
    (root / "scripts" / "old.py").write_text("1", encoding="utf-8")
    stg = root / ".staging"
    (stg / "data").mkdir(parents=True)
    (stg / "scripts" / "__pycache__").mkdir(parents=True)
    (stg / "data" / "small.txt").write_text("a" * 50, encoding="utf-8")
    (stg / "scripts" / "new.py").write_text("2", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["scripts/old.py", "scripts/ghost.py"]}), encoding="utf-8")
    walk_d = tmp_path / "walk_d"
    (walk_d / "rep_dir").mkdir(parents=True)
    (walk_d / "keep.txt").write_text("ok", encoding="utf-8")
    (walk_d / "rep_file.txt").write_text("skip", encoding="utf-8")
    return root, stg, walk_d


@pytest.fixture
def c047_fe_app_proj(tmp_path: Path) -> Path:
    proj = tmp_path / "fe_app"
    (proj / "src").mkdir(parents=True)
    (proj / "e2e" / "sub").mkdir(parents=True)
    (proj / "node_modules" / "dep").mkdir(parents=True)
    (proj / ".staging" / "lanes" / "l1" / "src").mkdir(parents=True)
    (proj / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
    (proj / "src" / "main.ts").write_text("export const v = 1;\n", encoding="utf-8")
    (proj / "src" / "skip.pyc").write_bytes(b"pyc")
    (proj / "node_modules" / "dep" / "i.js").write_text("1", encoding="utf-8")
    return proj


@pytest.fixture
def c047_dast_cli_ws(tmp_path: Path) -> Path:
    ws_cli = tmp_path / "ws_cli_sc"
    (ws_cli / "scripts").mkdir(parents=True)
    (ws_cli / ".staging").mkdir(parents=True)
    (ws_cli / "nk_tracking").mkdir(parents=True)
    (ws_cli / "tests" / "evals").mkdir(parents=True)
    (ws_cli / "scripts" / "p_sc.py").write_text("print('hi')\n", encoding="utf-8")
    (ws_cli / "tests" / "evals" / "h.py").write_text("print('ho')\n", encoding="utf-8")
    return ws_cli


@pytest.fixture(scope="module")
def c047_dast_cli_mod_ws(tmp_path_factory: pytest.TempPathFactory) -> Path:
    ws_cli = tmp_path_factory.mktemp("c047_dast_cli") / "ws_cli_sc"
    (ws_cli / "scripts").mkdir(parents=True)
    (ws_cli / ".staging").mkdir(parents=True)
    (ws_cli / "nk_tracking").mkdir(parents=True)
    (ws_cli / "tests" / "evals").mkdir(parents=True)
    (ws_cli / "scripts" / "p_sc.py").write_text("print('hi')\n", encoding="utf-8")
    (ws_cli / "tests" / "evals" / "h.py").write_text("print('ho')\n", encoding="utf-8")
    return ws_cli


@pytest.fixture
def c048_hv_pair(tmp_path: Path) -> Tuple[Path, Path]:
    prod, sb = tmp_path / "prod_hv", tmp_path / "sb_hv"
    for base in (prod, sb):
        (base / "tests").mkdir(parents=True)
        (base / "scripts").mkdir(parents=True)
        (base / "nk_tracking").mkdir(parents=True)
    (sb / "tests" / "test_ok.py").write_text("assert 1 == 1\n", encoding="utf-8")
    (sb / "tests" / "test_mod.py").write_text("assert 2 == 2\n", encoding="utf-8")
    (prod / "scripts" / "extra.py").write_text("E = 1\n", encoding="utf-8")
    (sb / "scripts" / "extra.py").write_text("E = 1\n", encoding="utf-8")
    return prod, sb


def test_c041_signature_preservation_and_validator(tmp_path: Path) -> None:
    """[C-041] Verifica conservazione firme C1..C6, verify_classes/signatures e anchor protetti."""
    pre_ok = "from typing import List, Optional\ndef api(x: Optional[List[int]], /, y: int = 1) -> str | None:\n    return None\n"
    post_ok = "from typing import Union\ndef api(x: list[int] | None, /, y: int = 1, *, z: bool = False) -> Union[str, None]:\n    return None\n"
    assert agv_val.ASTGuardValidator.validate_code_edit(pre_ok, post_ok).is_valid is True

    pre_bad = "class Base:\n    pass\nclass Svc(Base):\n    async def run(self, a: int, *args, **kw) -> int:\n        return a\n"
    rep_bad = agv_val.ASTGuardValidator.validate_code_edit(pre_bad, "class Svc:\n    def run(self, b: str) -> str:\n        return b\n")
    rep_del = agv_val.ASTGuardValidator.validate_code_edit("def gone() -> int:\n    return 1\n", "x = 1\n")
    rep_syn = agv_val.ASTGuardValidator.validate_code_edit("def f(): pass", "def f(:")
    rep_pre = agv_val.ASTGuardValidator.validate_code_edit("def bad(:", "def ok(): pass")
    assert rep_bad.is_valid is False
    assert {v.violation_type.value for v in rep_bad.violations} == {"SIGNATURE_MUTATION", "TYPE_MISMATCH", "UNAUTHORIZED_DELETION"}
    assert rep_del.violations[0].violation_type.value == "UNAUTHORIZED_DELETION"
    assert rep_syn.is_valid is False and rep_syn.violations[0].violation_type.value == "SYNTAX_ERROR"
    assert rep_pre.is_valid is False

    c_pre, c_post = sig_col_mod.SignatureCollector(), sig_col_mod.SignatureCollector()
    c_pre.visit(ast.parse("class Base: pass\nclass Sub(Base): pass\nclass Gone: pass\ndef removed(): pass\ndef sig(a: int, /, b: int = 1, *args, k: int, **kw) -> int:\n    return a\ndef asyn(x): return x\n"))
    c_post.visit(ast.parse("class Base: pass\nclass Sub: pass\ndef sig(a: str, b: float) -> str:\n    return str(a)\nasync def asyn(x): return x\n"))
    impl_viols: List[Any] = []
    agv_val.verify_classes_impl(c_pre.class_bases, c_post.class_bases, set(), impl_viols)
    agv_val.verify_signatures_impl(c_pre.signatures, c_post.signatures, set(), impl_viols)
    assert {"UNAUTHORIZED_DELETION", "SIGNATURE_MUTATION", "TYPE_MISMATCH"}.issubset({v.violation_type.value for v in impl_viols})

    pos_v: List[Any] = []
    def_v: List[Any] = []
    agv_val._check_sig_pos_args("f", agv_models.FunctionSignatureSnapshot(name="f", is_async=False, pos_args=["a", "b"], defaults_count=1), agv_models.FunctionSignatureSnapshot(name="f", is_async=False, pos_args=["a", "b", "c"], defaults_count=1), pos_v)
    agv_val._check_sig_pos_args("g", agv_models.FunctionSignatureSnapshot(name="g", is_async=False, pos_args=["a", "b"], defaults_count=1), agv_models.FunctionSignatureSnapshot(name="g", is_async=False, pos_args=["a", "b"], defaults_count=0), def_v)
    assert pos_v[0].violation_type == agv_models.ViolationType.SIGNATURE_MUTATION
    assert len(def_v) == 1


def test_c041_validator_catalog_and_anchors(tmp_path: Path) -> None:
    """[C-041] Verifica _is_public_or_protected, allowed_mutations, catalog e _write_json_atomic."""
    c_p_pre, c_p_post = sig_col_mod.SignatureCollector(), sig_col_mod.SignatureCollector()
    c_p_pre.visit(ast.parse("class Base: pass\nclass _Priv(Base): pass\nclass TestA(Base): pass\nclass Allow(Base): pass\n"))
    c_p_post.visit(ast.parse("class Base: pass\nclass _Priv: pass\nclass TestA: pass\nclass Allow: pass\n"))
    cls_skip_v: List[Any] = []
    agv_val.verify_classes_impl(c_p_pre.class_bases, c_p_post.class_bases, {"Allow"}, cls_skip_v, target_file="tests/test_a.py")
    agv_val._resolve_pre_exports(None, sig_col_mod.SignatureCollector(), "scripts/a.py")
    pub_flags = [agv_val._is_public_or_protected(a, b) for a, b in (("pub", "pub"), ("_priv", "_priv"), ("__priv", "__priv"), ("__init__", "C.__init__"), ("_priv", "_handle_write_gate"), ("_handle_write_gate", "m._handle_write_gate"))]
    assert pub_flags == [True, False, False, True, True, True]
    assert cls_skip_v == []
    assert agv_val.ASTGuardValidator("a, b").allowed_mutations == {"a", "b"}
    assert agv_val.ASTGuardValidator(None).allowed_mutations == set()
    assert agv_val.ASTGuardValidator.check_sast_constructs("x = 1", tree=ast.parse("x = 1")) == []
    assert agv_val.ASTGuardValidator.check_sast_constructs("def bad(:", "a.py")[0].violation_type == agv_models.ViolationType.SYNTAX_ERROR
    assert agv_val.ASTGuardValidator.validate_pydantic_catalog_records([{"violation_type": agv_models.ViolationType.SAST_VIOLATION, "message": "ok"}], agv_models.GuardViolation)["valid_records"] == 1
    assert "_handle_write_gate" in agv_val.PROTECTED_SECURITY_ANCHORS
    assert agv_val._resolve_production_counterpart(Path("scripts/x.py"), Path(".")) is None
    assert agv_val._compute_visited_set("<target>") == set()
    bad_parent = tmp_path / "file_parent"
    bad_parent.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        agv_val._write_json_atomic(bad_parent / "out.json", {"k": 1})


def test_c041_type_norm_and_subscript_edges() -> None:
    """[C-041] Verifica normalizzazioni PEP695/Union, Optional e annotazioni stringa."""
    assert agv_models._normalize_type_ast_node(_eval_ast_expr("Optional[int]")) == "int | None"
    assert agv_models._normalize_type_ast_node(_eval_ast_expr("typing.Union[str, None]")) == "str | None"
    assert agv_models._normalize_type_ast_node(_eval_ast_expr("typing_extensions.List[builtins.str]")) == "list[str]"
    assert agv_models._normalize_type_ast_node(_eval_ast_expr("None | str")) == "str | None"
    assert agv_models._normalize_type_ast_node(_eval_ast_expr("List[Tuple[int, str]]")) == "list[tuple[int, str]]"
    assert agv_models._normalize_type_ast_node(_eval_ast_expr("'Optional[bytes]'")) == "bytes | None"
    assert agv_models._normalize_type_ast_node(_eval_ast_expr("NoneType")) == "None"
    assert agv_models._normalize_subscript_type_node(_eval_ast_expr("Optional[int]")) == "int | None"
    assert agv_models._normalize_type_annotation("Optional[int]") == "int | None"
    assert agv_models._normalize_type_annotation("list[int]") == "list[int]"
    assert agv_models._normalize_type_annotation("mod.List") == "mod.List"
    assert agv_models._normalize_type_annotation("typing.List") == "list"
    assert agv_models._normalize_type_annotation("   ") == ""
    assert agv_models._normalize_type_annotation(None) is None
    assert agv_models._normalize_type_annotation("bad syntax(") == "bad syntax("


def test_c041_signature_collector_and_bindings() -> None:
    """[C-041] Verifica SignatureCollector per PEP695, properties, match bindings e TYPE_CHECKING."""
    src_r = "type AliasX[T] = list[T]\na, (b, *c) = 1, (2, 3)\nann: int = 1\nfor k, [v, z] in []:\n    pass\nasync for ak in []:\n    pass\nwith ctx() as w:\n    pass\nasync with acm() as aw:\n    pass\ntry:\n    pass\nexcept Exception as ex:\n    pass\nasync def af(x: int) -> None:\n    pass\nclass Outer:\n    class Inner:\n        def m(self): pass\nclass Box:\n    @property\n    def x(self): return 1\n    @x.getter\n    def x(self): return 1\n    @x.setter\n    def x(self, v): pass\n    @x.deleter\n    def x(self): pass\n"
    col_r = sig_col_mod.SignatureCollector()
    col_r.skip_unparse = True  # type: ignore[attr-defined]
    col_r.visit(ast.parse(src_r))
    col_p = sig_col_mod.SignatureCollector()
    col_p.visit(ast.parse("import os, sys as s\nfrom pathlib import Path as P\ndef api(a: int, /, b: str = 'x', *args: float, c: bool = True, **kw: dict) -> list[int]:\n    def inner():\n        pass\n    return [a]\n"))
    sig = col_p.signatures["api"]
    pat_set: set[str] = set()
    sig_col_mod.extract_pattern_bindings(ast.parse("match v:\n    case [h, *_]:\n        pass\n").body[0].cases[0].pattern, pat_set)  # type: ignore[attr-defined]
    s_t, s_f, s_v = set(), set(), set()
    sig_col_mod._record_stmt_binding(ast.parse("x: int\n").body[0], s_t, check_ann_val=True)
    sig_col_mod._record_stmt_binding(ast.parse("x: int\n").body[0], s_f, check_ann_val=False)
    sig_col_mod._record_stmt_binding(ast.parse("y: int = 1\n").body[0], s_v, check_ann_val=True)
    assert {"AliasX", "a", "b", "c", "ann", "k", "v", "z", "ak", "w", "aw", "ex", "af"}.issubset(col_r.defined_globals)
    assert {"Box.x", "Box.x[getter]", "Box.x[setter]", "Box.x[deleter]", "Inner.m", "af"}.issubset(col_r.signatures.keys())
    assert "Outer.Inner" in col_r.class_bases
    assert sig.posonly_args == ["a"]
    assert sig.kwonly_with_defaults == ["c"]
    assert pat_set == {"h"}
    assert s_t == set() and s_f == {"x"} and s_v == {"y"}


def test_c041_reexport_chain_and_test_audit(c041_reexport_ws: Tuple[Path, Path, Path, Path], tmp_path: Path) -> None:
    """[C-041] Verifica wildcard merge, TYPE_CHECKING imports, catena re-export e collect_test_audit_violations."""
    src_w, dst_w = sig_col_mod.SignatureCollector(), sig_col_mod.SignatureCollector()
    src_w.visit(ast.parse("class PubC:\n    def m(self): pass\nclass _PrivC:\n    def m(self): pass\ndef pub_f(): pass\ndef _priv_f(): pass\n"))
    sig_col_mod._merge_wildcard_symbols(src_w, dst_w)
    tc_src = "from typing import TYPE_CHECKING\nimport typing\nif TYPE_CHECKING:\n    from skip_a import A\nelse:\n    from keep_b import B\nif typing.TYPE_CHECKING:\n    from skip_t import T\nif not TYPE_CHECKING:\n    from keep_c import C\ntry:\n    from keep_d import D\nexcept ImportError:\n    from keep_e import E\nfinally:\n    from keep_f import F\n"
    tc_mods = set(map(lambda n: n.module, agv_models._iter_top_level_import_from(ast.parse(tc_src))))
    ws, lane_f, ws_np, alt_stg_f = c041_reexport_ws
    b_py = ws / "scripts" / "b.py"
    sig_re = sig_col_mod.SignatureCollector()
    roots_b, cur_b = agv_models._resolve_local_import_roots(str(b_py))
    sig_col_mod._resolve_local_import_exports(ast.parse(b_py.read_text(encoding="utf-8")), sig_re, roots_b, cur_b, False, {b_py.resolve()}, {})
    ov_pr, _ = agv_cli.resolve_overlay_roots(types.SimpleNamespace(stage_dir=None, lane_id=None), tmp_path / "no_stg_root", [("all", False), ("", False), (str(ws / "scripts" / "a.py"), False)])
    col_cyc = sig_col_mod._collect_resolved_module(lane_f, [ws / "scripts"], False, {lane_f.resolve()}, {})
    aud_v = agv_models.collect_test_audit_violations([(Path("tests/test_a.py"), "", "def _assert_bad(x):\n    assert x == 1\ndef test_a():\n    _assert_bad(1)\n"), (Path("tests/test_bad.py"), "", "def f(:\n"), (Path("scripts/not_test.py"), "", "x = 1\n")])
    assert {"PubC", "_PrivC"}.intersection(dst_w.classes) == {"PubC"}
    assert "pub_f" in dst_w.signatures
    assert {"keep_b", "keep_c", "keep_d", "keep_e", "keep_f"}.issubset(tc_mods)
    assert {"AliasC", "Lz"}.issubset(sig_re.classes) and "fn" in sig_re.signatures
    assert agv_val._resolve_production_counterpart(alt_stg_f, ws) == (ws / "scripts" / "a.py").resolve()
    assert ov_pr == ws.resolve()
    assert col_cyc.signatures == {}
    assert len(agv_models._resolve_local_import_roots(str(ws / ".staging" / "m.py"))[0]) >= 1
    assert agv_models._resolve_prod_import_roots(str(ws_np / ".staging" / "lanes" / "l1" / "scripts" / "m.py"))[0] == []
    assert agv_models._resolve_prod_import_roots(str(ws / ".staging" / "sub" / "x.py"))[0] == [ws / "scripts"]
    assert len(aud_v) >= 2
    assert sig_col_mod.validate_pydantic_catalog_records([{"violation_type": agv_models.ViolationType.SAST_VIOLATION, "message": "ok"}, {"bad": 1}], agv_models.GuardViolation)["valid_records"] == 1


def test_c042_legb_scope_walrus_and_unbound() -> None:
    """[C-042] Verifica integrita scope LEGB, walrus comprehension, match/try/class e post-del unbound."""
    valid_src = "G = 10\ndef outer(flag: bool) -> int:\n    items = [last := i for i in range(3)]\n    acc = last + len(items)\n    if flag:\n        tmp = 1\n    else:\n        tmp = 2\n    def inner() -> int:\n        nonlocal acc\n        acc += tmp\n        return acc + G\n    del tmp\n    tmp = 5\n    return inner() + tmp\n"
    src_m = "from __future__ import annotations\ndef h(val: object, items: list, obj: object, arr: list, cm: object) -> object:\n    match val:\n        case [first, *rest]:\n            res = first + len(rest)\n        case {'k': mapped} if mapped:\n            res = mapped\n        case (a | b) as picked:\n            res = picked\n        case _:\n            res = 0\n    try:\n        item = items[0]\n    except LookupError as err:\n        item = err\n    else:\n        res = item\n    finally:\n        done = True\n    obj.val += 1\n    arr[0] = res\n    ann_only: UndefFwd\n    del obj.val, arr[0], (a, [b])\n    async for it in items:\n        pass\n    async with cm as handle:\n        return (it, handle, done)\n"
    src_c = "class Box:\n    fld = 1\n    def m(self) -> int:\n        return self.fld\ndef outer():\n    x = 1\n    def inner():\n        return x\n    class Local:\n        y = 2\n        def f(self):\n            return self.y + x\n    return inner() + Local().f()\n"
    src_edges = "import os, pkg.mod as pm\ndef nl_cls():\n    acc = 1\n    class C:\n        def m(self):\n            nonlocal acc\n            acc = 2\n    return acc\ndef if_t(flag):\n    if flag:\n        x = 1\n    else:\n        return 2\n    return x\ndef if_t2(flag):\n    if flag:\n        return 1\n    else:\n        x = 2\n    return x\ndef f_wal_g():\n    global gw\n    _ = [gw := i for i in range(2)]\n    return gw\ndef f_star(items):\n    a, (b, *c) = items\n    cb = lambda y, z=a, *, k=1: y + z + k\n    return (a, b, c, cb(1))\nasync def af(x: int = 1) -> int:\n    return x\n_ = (os, pm)\n"
    assert _scan_scope(valid_src) == ""
    assert _scan_scope(src_m) == ""
    assert _scan_scope("type MyList[T] = list[T]\n") == ""
    assert _scan_scope(src_c) == ""
    assert _scan_scope(src_edges) == ""
    assert "after 'del x'" in _scan_scope("def f():\n    x = 1\n    del x\n    return x\n")
    assert "UnboundLocalError" in _scan_scope("def f():\n    y = val\n    val = 1\n    return y\n")
    assert "augmented assignment" in _scan_scope("def f():\n    cnt += 1\n")
    assert "augmented assignment" in _scan_scope("def f():\n    x = 1\n    del x\n    x += 1\n")
    assert "augmented assignment" in _scan_scope("def f():\n    x += 1\n    x = 2\n")
    assert "Undefined name 'undef'" in _scan_scope("def f():\n    undef.x += 1\n")
    assert "missing_sym" in _scan_scope("def f():\n    return missing_sym\n")


def test_c042_scope_annotations_and_nonlocal_class() -> None:
    """[C-042] Verifica annotazioni forward, nested nonlocal in class e branch merge vuoto."""
    sc1 = sc_chk.ScopeIntegrityChecker(set())
    sc1.visit(ast.parse("from __future__ import annotations\ndef f(a: MissingT) -> MissingR:\n    return 1\n"))
    sc2 = sc_chk.ScopeIntegrityChecker(set())
    sc2.visit(ast.parse("def outer():\n    x = 1\n    class Box:\n        def inner():\n            nonlocal x\n            x = 2\n    return Box\n"))
    sc3 = sc_chk.ScopeIntegrityChecker(set())
    sc3.scope_stack = []
    sc_chk.visit_if_with_branch_merge(sc3, ast.parse("if True:\n    pass\nelse:\n    pass\n").body[0])  # type: ignore[arg-type]
    sc_chk.visit_func_annotations_impl(sc1, ast.parse("def f_no_ret(x):\n    pass\n").body[0], set())  # type: ignore[arg-type]
    assert not sc1.violations
    assert not sc2.violations
    assert not sc3.violations


def test_c047_dast_sandbox_overlay_and_walk_filters(tmp_path: Path) -> None:
    """[C-047] Verifica _dir_exceeds_bytes, safe walk filters e _mirror_evaluator_github_dir."""
    ov_r = tmp_path / "ov_g4_ex"
    (ov_r / ".github").mkdir(parents=True)
    (ov_r / ".github" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    (ov_r / "sub_r" / ".staging" / "lanes").mkdir(parents=True)
    (ov_r / "sub_r" / ".staging" / "__pycache__").mkdir()
    (ov_r / "sub_r" / ".staging" / "ok").mkdir()
    (ov_r / "sub_r" / ".staging" / ".gitkeep").write_text("", encoding="utf-8")
    (ov_r / "sub_r" / ".staging" / "a.py").write_text("A = 1\n" * 10, encoding="utf-8")
    stg_s = ov_r / "sub_r" / ".staging"
    sb_dir = tmp_path / "sb_g4_ex"
    sb_dir.mkdir()
    sb_obj = types.SimpleNamespace(sandbox_dir=sb_dir)
    dast_so._mirror_evaluator_github_dir(ov_r / "sub_r", (ov_r / "sub_r").resolve(), sb_obj, "evaluator", 100000, None)  # type: ignore[arg-type]
    dast_so._mirror_evaluator_github_dir(ov_r, ov_r.resolve(), types.SimpleNamespace(sandbox_dir=tmp_path / "sb_g4_ex2"), "evaluator", 100000, None)  # type: ignore[arg-type]
    assert dast_so._dir_exceeds_bytes(stg_s, 10) is True
    assert dast_so._dir_exceeds_bytes(ov_r / "no_dir_g4", 10) is False
    assert dast_so._filter_safe_walk_subdirs(stg_s, ["lanes", "__pycache__", "ok"], stg_s.resolve(), True) == ["ok"]
    assert len(dast_so._collect_safe_walk_files(stg_s, ["lanes", ".gitkeep", "a.py"], stg_s.resolve(), True)) == 1
    assert (sb_dir / ".github" / "ci.yml").is_file()
    assert (tmp_path / "sb_g4_ex2" / ".github" / "ci.yml").is_file()


def test_c046_ast_guard_repo_map_tokens_and_emit(tmp_path: Path) -> None:
    """[C-046] Verifica _resolve_repo_map_tokens, _emit_repo_map_output e _resolve_repo_map_root."""
    agv_m = load_nk_script_module("ast_guard_validator")
    snap_out_p = tmp_path / "snap_g4.md"
    fake_res = types.SimpleNamespace(content="ok", token_count=1, elapsed_ms=1, model_dump=lambda: {"ok": True})
    agv_m._emit_repo_map_output(types.SimpleNamespace(json=True, repo_map=False), fake_res, str(snap_out_p))
    agv_m._emit_repo_map_output(types.SimpleNamespace(json=False, repo_map=True), fake_res, None)
    assert agv_m._resolve_repo_map_tokens(types.SimpleNamespace(max_tokens=500), "auto", None) == 500
    assert agv_m._resolve_repo_map_tokens(types.SimpleNamespace(max_tokens=None), "auto", "snap.md") == 2400
    assert agv_m._resolve_repo_map_tokens(types.SimpleNamespace(max_tokens=None, repo_map=True), "auto", None) == 1100
    assert agv_m._resolve_repo_map_tokens(types.SimpleNamespace(max_tokens=None, repo_map=False), "deep", None) > 0
    assert snap_out_p.is_file()
    assert agv_m._resolve_repo_map_root(str(tmp_path)) == tmp_path.resolve()


def test_c042_scope_helpers_and_branch_merge() -> None:
    """[C-042] Verifica helper scope_checker, branch merge if/else, global/nonlocal e stmts_terminate."""
    dels, tgts, pats = set(), set(), set()
    sc_chk.extract_deleted_names(_eval_ast_expr("(x, [y])"), dels)
    sc_chk.extract_target_names(_eval_ast_expr("(a, *rest)"), tgts)
    for c in ast.parse("match v:\n    case Point(x=px, y=py) as p:\n        pass\n    case [h, *t]:\n        pass\n    case {'k': kv, **mrest}:\n        pass\n").body[0].cases:  # type: ignore[attr-defined]
        sc_chk.extract_pattern_bindings(c.pattern, pats)
    assert (tgts, dels, {"px", "py", "p", "h", "t", "kv", "mrest"}.issubset(pats)) == ({"a", "rest"}, {"x", "y"}, True)

    loc_src = "global g1\nnonlocal n1\nimport pkg.sub as ps\nfrom mod import item\nwith ctx() as w:\n    pass\nvals = [wal := i for i in range(2)]\ntry:\n    pass\nexcept Exception as err:\n    pass\ndef nested():\n    hide = 1\n"
    loc, shared, globs, nonlocs = set(), set(), set(), set()
    sc_chk.collect_func_local_bindings(ast.parse(loc_src).body, loc, shared, globs, nonlocs)
    src_g = "def f():\n    global g_imp, g_from, g_fn, g_for, g_with, g_exc, g_ann\n    import os.path as g_imp\n    from m import sym as g_from\n    def g_fn(): pass\n    for g_for in []: pass\n    with ctx() as g_with: pass\n    try: pass\n    except Exception as g_exc: pass\n    g_ann: int = 1\n    def nested():\n        global g_skip\n        g_skip = 1\n"
    assert ({"g1", "n1", "ps", "item", "w", "wal", "err", "nested"}.issubset(loc), "hide" not in loc, globs, nonlocs, {"g_imp", "g_from", "g_fn", "g_for", "g_with", "g_exc", "g_ann"}.issubset(sig_col_mod.collect_module_global_bindings(ast.parse(src_g)))) == (True, True, {"g1"}, {"n1"}, True)

    sc = sc_chk.ScopeIntegrityChecker(set())
    sc.scope_global_decls[0].add("g")
    sc_chk.bind_name_with_shared_decls(sc, "g")
    g_not_local = "g" not in sc.scope_all_bindings[0]
    sc_chk.push_scope_frames(sc, set(), global_decls={"g"})
    sc_chk.bind_name_with_shared_decls(sc, "g")
    sc_chk.bind_name_with_shared_decls(sc, "loc")
    sc_if = sc_chk.ScopeIntegrityChecker(set())
    sc_if.visit(ast.parse("def f(c):\n    if c:\n        x = 1\n        return\n    else:\n        y = 2\n    return x\n"))
    assert (g_not_local, "g" in sc.scope_stack[0], "loc" in sc.scope_stack[0], [v.symbol_name for v in sc_if.violations]) == (True, True, False, ["x"])

    sc_ta = sc_chk.ScopeIntegrityChecker(set())
    sc_chk.visit_type_alias_impl(sc_ta, ast.parse("type Vec[T: int] = list[T]\n").body[0])
    sc_ann = sc_chk.ScopeIntegrityChecker({"Known"})
    sc_chk.visit_func_annotations_impl(sc_ann, ast.parse("def h[T](a: Known, *args: Known, **kw: Known) -> T:\n    return a\n").body[0], {"T"})  # type: ignore[arg-type]
    term_try = (
        sc_chk.stmts_terminate(ast.parse("try:\n    return 1\nexcept Exception:\n    return 2\n").body),
        sc_chk.stmts_terminate(ast.parse("try:\n    x = 1\nfinally:\n    return 3\n").body),
        sc_chk.stmts_terminate(ast.parse("try:\n    a = 1\nexcept E:\n    return 1\n").body),
        sc_chk.stmts_terminate(ast.parse("try:\n    a = 1\nexcept E:\n    return 2\nelse:\n    return 3\n").body),
    )
    assert (sc_ta.violations == [], len(sc_ann.violations) == 0, term_try) == (True, True, (True, True, False, True))


def test_c043_sast_evasion_calls_and_gaming() -> None:
    """[C-043] Verifica matrice evasione SAST, chiamate indirette, traversal, yaml, mock e SAST-GAMING."""
    hits_ok = all(exp in _scan_sast(code, target_file=tf) for code, tf, exp in _C043_SAST_CASES)
    clean_ok = all(_scan_sast(code, target_file=tf) == [] for code, tf in _C043_CLEAN_CASES)
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    imp_call = _eval_ast_expr("importlib.import_module('so'[::-1])")
    imp_ok_call = _eval_ast_expr("importlib.import_module('json')")
    assert hits_ok is True
    assert clean_ok is True
    assert sast_cc._check_import_mod_arg(chk, imp_call, imp_call.args[0]) is True  # type: ignore[arg-type,attr-defined]
    assert sast_cc._check_import_mod_arg(chk, imp_ok_call, imp_ok_call.args[0]) is False  # type: ignore[arg-type,attr-defined]
    assert (sast_cc._is_banned_indirect_callable("os.execl"), sast_cc._is_banned_indirect_callable("safe_fn")) == (True, False)
    assert (sast_mod._is_standalone_dangerous_attr("os.execv"), sast_mod._is_standalone_dangerous_attr("os.path")) == (True, False)
    assert (sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("x[::-1]")), sast_mod.is_namespace_expr(chk, _eval_ast_expr("locals()"))) == (True, True)


def test_c043_sast_expr_eval_const_truthy_falsy() -> None:
    """[C-043] Verifica is_truthy_constant_expr, is_falsy_constant_expr e __dict__ check."""
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    chk._const_str_vars, chk._const_truthy_vars, chk._const_falsy_vars = {"s": "ab"}, {"t": True}, {"f"}
    chk.visit(ast.parse("import sys\nobj.__dict__['safe_key']\n"))
    assert chk.violations == []
    assert all(sast_eval.is_truthy_constant_expr(chk, _eval_ast_expr(e)) for e in _C043_TRUTHY_CASES[:6])
    assert all(sast_eval.is_truthy_constant_expr(chk, _eval_ast_expr(e)) for e in _C043_TRUTHY_CASES[6:])
    assert all(sast_eval.is_falsy_constant_expr(chk, _eval_ast_expr(e)) for e in _C043_FALSY_CASES[:4])
    assert all(sast_eval.is_falsy_constant_expr(chk, _eval_ast_expr(e)) for e in _C043_FALSY_CASES[4:])
    chk.visit(ast.parse("builtins.__dict__['safe_key']\n"))
    assert len(chk.violations) == 1
    assert sast_eval.has_traversal_in_node(chk, _eval_ast_expr('f"{dyn}/.."')) is True
    assert sast_eval.has_traversal_in_node(chk, _eval_ast_expr("'safe'")) is False
    assert sast_eval.find_literal_env_token_in_node(chk, _eval_ast_expr('f"{dyn}/$env:TMP"')) == "$env:TMP"


def test_c043_sast_eval_const_strings() -> None:
    """[C-043] Verifica folding di stringhe, slice, join, chr e moltiplicazione costante."""
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    chk._const_str_vars = {"s": "ab"}
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'abcd'[1:4:2]")) == "bd"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'abc'[::0]")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'-'.join(['a', 'b'])")) == "a-b"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("''.join()")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("''.join(reversed([1]))")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("''.join(reversed('lave'))")) == "eval"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("chr(0x110000)")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("chr('a')")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("f'{42:d}'")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'a' + dyn")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("s * 2")) == "abab"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("s * 5000")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'ab' * 1")) == "ab"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'ab' * 0")) == ""
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'ab' * -1")) == ""


def test_c043_op_edge_unary_container_and_binop() -> None:
    """[C-043] Verifica eval_int_or_none, unary, container e binop in sast_expr_eval."""
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    assert sast_eval.eval_int_or_none(_eval_ast_expr("True")) == (False, None)
    assert sast_eval.eval_int_or_none(_eval_ast_expr("-3")) == (True, -3)
    assert sast_eval.eval_const_mult_str(chk, _eval_ast_expr("s + 'c'")) is None
    assert sast_eval.eval_const_mult_str(chk, _eval_ast_expr("'a' * dyn")) is None
    assert sast_eval._eval_const_unary(chk, _eval_ast_expr("-True")) == (True, -1)
    assert sast_eval._eval_const_unary(chk, _eval_ast_expr("-dyn")) == (False, None)
    assert sast_eval._eval_const_unary(chk, _eval_ast_expr("~True")) == (False, None)
    assert sast_eval._eval_const_unary(chk, _eval_ast_expr("not 0")) == (True, True)
    assert sast_eval._eval_const_unary(chk, _eval_ast_expr("+5")) == (True, 5)
    assert sast_eval._eval_const_unary(chk, _eval_ast_expr("~2")) == (True, -3)
    assert sast_eval._eval_const_container(chk, _eval_ast_expr("{1, 2}")) == (True, {1, 2})
    assert sast_eval._eval_const_container(chk, _eval_ast_expr("(1, dyn)")) == (False, None)
    assert sast_eval._eval_const_container(chk, _eval_ast_expr("{[1]}")) == (False, None)
    assert sast_eval._eval_const_binop(chk, _eval_ast_expr("'a' + 'b'")) == (True, "ab")
    assert sast_eval._eval_const_binop(chk, _eval_ast_expr("5 - 2")) == (True, 3)


def test_c043_op_edge_operand_truthy_and_chunks() -> None:
    """[C-043] Verifica _eval_const_operand, _is_truthy_unary e collapse_partial_str_chunks."""
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    chk._const_str_vars, chk._const_truthy_vars, chk._const_falsy_vars = {"s": "ab"}, {"t": True}, {"f"}
    assert sast_eval._eval_const_binop(chk, _eval_ast_expr("4 / 2")) == (False, None)
    assert sast_eval._eval_const_operand(chk, _eval_ast_expr("s")) == (True, "ab")
    assert sast_eval._eval_const_operand(chk, _eval_ast_expr("t")) == (True, True)
    assert sast_eval._eval_const_operand(chk, _eval_ast_expr("f")) == (True, False)
    assert sast_eval._eval_const_operand(chk, _eval_ast_expr("unknown_v")) == (False, None)
    assert sast_eval._eval_const_operand(chk, _eval_ast_expr("[1, 2]")) == (True, [1, 2])
    assert sast_eval._eval_const_operand(chk, _eval_ast_expr("'hello'")) == (True, "hello")
    assert sast_eval._is_truthy_unary(chk, _eval_ast_expr("-x")) is False
    assert sast_eval._is_truthy_unary(chk, _eval_ast_expr("~-1")) is False
    assert sast_eval._is_truthy_unary(chk, _eval_ast_expr("not []")) is True
    assert sast_eval.collapse_partial_str_chunks(chk, _eval_ast_expr('f"a{dyn1}" + f"{dyn2}b"')) == ["a", "b"]
    assert sast_eval.collapse_partial_str_chunks(chk, _eval_ast_expr("(dyn + 'a') + ('b' + dyn2)")) == ["ab"]
    assert sast_eval.eval_const_compare(chk, _eval_ast_expr("1 < 2 >= 2")) == (True, True)
    assert sast_eval.eval_const_compare(chk, _eval_ast_expr("1 < 'a'")) == (False, False)
    assert sast_eval.eval_const_compare(chk, _eval_ast_expr("1 != 2 == 2")) == (True, True)


def test_c043_op_edge_traversal_slice_and_namespace() -> None:
    """[C-043] Verifica traversal, env token, reverse slice e namespace helpers."""
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    assert sast_eval.has_traversal_in_node(chk, _eval_ast_expr("dyn + '..\\\\x'")) is True
    assert sast_eval.find_literal_env_token_in_node(chk, _eval_ast_expr("dyn")) is None
    assert sast_eval.find_literal_env_token_in_node(chk, _eval_ast_expr("'$env:TMP'")) == "$env:TMP"
    assert sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("reversed('ab')")) is True
    assert sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("x[1:2]")) is False
    assert sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("s[::-1]")) is True
    assert sast_mod._is_namespace_call(chk, _eval_ast_expr("sys.modules.get('os')")) is True
    assert sast_mod._is_namespace_call(chk, _eval_ast_expr("sys.modules.get('json')")) is False
    assert sast_mod.is_grant_or_snapshot_expr(chk, _eval_ast_expr("self.snapshot_list")) is True
    assert sast_mod.is_namespace_expr(chk, _eval_ast_expr("getattr(m, '__builtins__')")) is True
    assert sast_mod.is_namespace_expr(chk, _eval_ast_expr("d['__builtins__']")) is True


def test_c043_sast_taint_sql_detection() -> None:
    """[C-043] Verifica taint SQL 1-hop/augassign/walrus, shadow eval e gaming."""
    chk = sast_mod.SASTConstructChecker(target_file="src_app/db.py")
    assert sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"SELECT * FROM u WHERE id=%s" % uid')) == "%-formatting"
    assert sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"DELETE FROM u WHERE id={}".format(uid)')) == ".format()"
    assert sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"UPDATE u SET x=" + uid')) == "string concatenation"
    assert sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"SELECT " + "1"')) is None
    assert "execute" in _scan_sast("def q(cur, uid):\n    if True:\n        sql = f'SELECT * FROM t WHERE id={uid}'\n    sql2 = sql\n    cur.execute(sql2)\n", target_file="src_app/q.py")
    assert "execute" in _scan_sast("def q(cur, uid):\n    sql = 'SELECT * FROM u '\n    sql += uid\n    cur.execute(sql)\n", target_file="<target>")
    assert "execute" in _scan_sast("def f(cur, uid):\n    if (q := f'DELETE FROM t WHERE id={uid}'):\n        cur.execute(q)\n", target_file="scripts/a.py")
    assert "eval" in _scan_sast("def f():\n    x = 'exec'\n    del x\n    return eval\n", target_file="scripts/a.py")
    assert _scan_sast("def g(eval):\n    return eval('1')\n") == []
    assert len(_scan_sast("'pytest' in sys.modules\nx = 'GOLDEN_FIXTURE_BYPASS'", "src_app/a.py")) == 2
    assert _scan_sast("'pytest' in sys.modules", "scripts/business/a.py") == ["SAST-GAMING-D01"]


def test_c043_sast_taint_bindings_and_target_ctx() -> None:
    """[C-043] Verifica bind/clear state, augassign taint, alias cycle e target context."""
    chk = sast_mod.SASTConstructChecker(target_file="src_app/db.py")
    chk._symbol_aliases.update({"old_x": "os.system", "c1": "c2", "c2": "c1"})
    chk._const_falsy_vars.add("old_x")
    chk._tainted_sql_vars["old_x"] = "f-string"
    chk._scope_stack.append({"locals": {"old_x"}, "sql_taint": {"old_x"}})
    sast_eval.clear_bound_name_state(chk, "old_x")
    sast_eval.bind_value_to_name(chk, "tb", _eval_ast_expr("True"))
    sast_eval.bind_value_to_name(chk, "tb", _eval_ast_expr("False"))
    sast_eval.bind_value_to_name(chk, "al", _eval_ast_expr("(w := os.system)"))
    sast_eval.bind_assignment_target(chk, ast.parse("a, *b = 1").body[0].targets[0], _eval_ast_expr("'hello'"))  # type: ignore[attr-defined]
    sast_eval.bind_assignment_target(chk, _eval_ast_expr("(ba, bb)"), _eval_ast_expr("('ok', True)"))
    chk_sc = sast_mod.SASTConstructChecker()
    chk_sc._scope_stack = [{"locals": {"a"}, "sql_taint": {"a"}}]
    sast_eval.update_sql_taint_augassign(chk, "q", ast.Add(), _eval_ast_expr("'SELECT ' + u"))
    taint_before = str(sast_eval.resolve_tainted_sql_name(chk, "q"))
    sast_eval.update_sql_taint_for_name(chk, "q", _eval_ast_expr("'safe'"))
    sast_eval.update_sql_taint_augassign(chk, "q2", ast.Add(), _eval_ast_expr("'SELECT ' + u"))
    sast_eval.update_sql_taint_augassign(chk, "q2", ast.Mult(), _eval_ast_expr("2"))
    assert "old_x" not in chk._symbol_aliases
    assert "old_x" not in chk._const_falsy_vars
    assert chk._const_str_vars.get("ba") == "ok"
    assert sast_eval.resolve_tainted_sql_name(chk_sc, "a") == "tainted variable"
    assert "string concatenation" in taint_before
    assert sast_eval.resolve_tainted_sql_name(chk, "q") is None
    assert sast_eval.resolve_tainted_sql_name(chk, "q2") is None
    assert sast_eval.classify_target_context("", False)[0] == "<target>"
    assert sast_eval.classify_target_context("tests/conftest.py", False)[1] is True
    assert sast_eval.classify_target_context("scripts/ast_guard_validator.py", False)[2] is True
    assert sast_eval.classify_target_context("src_app/api.py", False)[3] is True
    assert sast_eval.resolve_name_alias_with_shadow(chk, _eval_ast_expr("c1")) == "c1"
    assert sast_eval.resolve_symbol_expr(chk, _eval_ast_expr("al")) == "os.system"
    assert sast_eval._is_test_target_path("test_a.py", ["src", "test_a.py"], False) is True
    assert sast_eval._is_test_target_path("api.py", ["src", "api.py"], False) is False


def test_c044_quality_diff_ratchet_and_const_eval() -> None:
    """[C-044] Verifica ratchet CC/nesting/silent-except e pure const eval."""
    pre_ok = "def f(x: int) -> int:\n    return x\n"
    post_reg = "def f(x: int) -> int:\n    if x == 1:\n        if x > 0:\n            return 1\n    if x == 2:\n        return 2\n    if x == 3:\n        return 3\n    try:\n        return x\n    except Exception:\n        pass\n"
    reg_viols = agv_models.check_python_quality_diff(pre_ok, post_reg, "scripts/m.py")
    bad_viols = agv_models.check_python_quality_diff("", _complex_body(10, 5) + "    try:\n        pass\n    except BaseException:\n        ...\n", "scripts/bad.py")
    assert [v.rule_id for v in reg_viols] == ["QD-CC-REGRESSION", "QD-NESTING-REGRESSION", "QD-SILENT-EXCEPT"]
    assert agv_models.compute_file_delta_cc(pre_ok, post_reg) == 5
    assert agv_models.check_python_quality_diff("", _complex_body(10, 4), "scripts/ok.py") == []
    assert bad_viols[0].rule_id == "QD-CC-LIMIT" and bad_viols[2].rule_id == "QD-SILENT-EXCEPT"
    assert all(qd_rules._eval_pure_const_node(_eval_ast_expr(e)) == exp for e, exp in _C044_PURE_EVAL_CASES[:6])
    assert all(qd_rules._eval_pure_const_node(_eval_ast_expr(e)) == exp for e, exp in _C044_PURE_EVAL_CASES[6:])


def test_c044_quality_diff_rules_and_scope_creep(tmp_path: Path) -> None:
    """[C-044] Verifica silent except, metrics, tautological assert, allowed-files e Grid-7 rules."""
    src_m = "def fn(x: int, xs: list[int]) -> int:\n    y = 1 if x > 0 else 0\n    vals = [i for i in xs if i > 0 and i < 10]\n    while x > 0:\n        if x == 1:\n            pass\n        elif x == 2:\n            pass\n        else:\n            pass\n        x -= 1\n    else:\n        pass\n    try:\n        pass\n    except ValueError:\n        pass\n    else:\n        pass\n    finally:\n        pass\n    match y:\n        case _ if y > 0:\n            return 1\n        case z:\n            return z\n        case _:\n            return 0\nclass Box:\n    @property\n    def v(self) -> int: return 1\n    @v.getter\n    def v(self) -> int: return 1\n    @v.setter\n    def v(self, val: int) -> None: pass\n    @v.deleter\n    def v(self) -> None: pass\ndef dup(): return 1\ndef dup(): return 2\n"
    metrics = agv_models.extract_function_metrics(ast.parse(src_m))
    fn_sil = ast.parse("def f():\n    try:\n        x = 1\n    except:\n        'doc'\n    try:\n        x = 2\n    except ValueError:\n        pass\n    try:\n        x = 3\n    except (ValueError, Exception):\n        ...\n").body[0]
    stg = tmp_path / "stg_qd"
    (stg / "scripts" / "__pycache__").mkdir(parents=True)
    (stg / "tests" / "unit").mkdir(parents=True)
    (stg / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (stg / "tests" / "unit" / "test_x.py").write_text("x = 1\n", encoding="utf-8")
    (stg / "rogue.txt").write_text("x = 1\n", encoding="utf-8")
    (stg / ".gitkeep").write_text("x = 1\n", encoding="utf-8")
    (stg / "scripts" / "__pycache__" / "c.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "outside.py").write_text("x = 1\n", encoding="utf-8")
    creep = agv_models.check_allowed_files([stg / "scripts" / "a.py", stg / "tests" / "unit" / "test_x.py", stg / ".gitkeep", stg / "scripts" / "__pycache__" / "c.py", stg / "rogue.txt", tmp_path / "outside.py"], stg, ["scripts/", "tests/**/test_?.py"])
    post_grid = "def test_keep(x: int) -> None:\n    assert x == 1\ndef test_extra(x: int) -> None:\n" + ("    assert (x, x) == (1, 1)\n" * 8)
    grid_id = agv_models.check_python_quality_diff("def test_keep(x: int) -> None:\n    assert x == 1\n", post_grid, "tests/test_g4_fast.py")[0].rule_id
    grid_nest = agv_models.check_python_quality_diff("def test_k():\n    assert x == 1\n", "def test_k():\n    if a:\n        if b:\n            if c:\n                assert x == 1\n", "tests/test_g4_fast.py")
    hc_diff = qd_rules.find_host_coupling_violations("p = 'antigravity/brain/a'", "p = 'antigravity/brain/a'\nq = 'antigravity/brain/b'", "scripts/a.py")
    assert len(agv_models.find_silent_except_handlers(fn_sil)) == 2
    assert metrics["fn"]["cc"] >= 11
    assert qd_rules._is_tautological_assert(ast.parse("assert x <= x").body[0]) is True
    assert qd_rules._is_tautological_assert(ast.parse("assert a < b").body[0]) is False
    assert qd_rules.find_test_assert_issues(ast.parse("def test_z():\n    def inner(): pass\n    x = 1\n").body[0], True)[0][0] == "QD-ZERO-ASSERT-TEST"  # type: ignore[arg-type]
    assert qd_rules.find_test_assert_issues(ast.parse("def test_ok():\n    verify_ok()\n").body[0], True) == []  # type: ignore[arg-type]
    assert agv_models.check_allowed_files([stg / "scripts" / "a.py"], stg, []) == []
    assert creep[0].rule_id == "QD-SCOPE-CREEP"
    assert agv_models.check_python_quality_diff("def a(): pass", "def b(:", "scripts/s.py")[0].rule_id == "QD-SYNTAX-ERROR"
    assert grid_id == "QD-TEST-ASSERT-BUDGET"
    assert grid_nest[0].rule_id == "QD-TEST-NESTING"
    assert hc_diff[0].rule_id == "QD-HOST-COUPLING"
    assert qd_rules.find_host_coupling_violations("x = 1", "def bad(:", "scripts/a.py") == []
    assert qd_rules._if_chain_max_depth(ast.parse("if a:\n    x = 1\nelif b:\n    if c:\n        y = 2\n").body[0], 0) == 2
    with pytest.raises(AttributeError):
        _ = qd_rules.NO_SUCH_QD_ATTR  # type: ignore[attr-defined]


def test_c044_frontend_comment_lexer() -> None:
    """[C-044] Verifica lexer JS/TS/CSS (regex, template literal, commenti)."""
    js = '/* multi\nline */\nconst s = "a\\"b";\nconst r = /abc\\/[0-9]+/gi;\nconst d = 10 / 2; // div\n'
    stripped = agv_cli._strip_comments_preserve_lines(js, is_css=False)
    js2 = 'const s = `a\\`b`;\nconst re = /[/]\\//i;\nconst unclosed = "abc;\n/* unclosed'
    cleaned2 = agv_cli._strip_comments_preserve_lines(js2, is_css=False)
    css_clean = agv_cli._strip_comments_preserve_lines("// not comment in css\n/* css comment\n*/\n.a { color: red; }", is_css=True)
    for fn, exp in _C044_FE_TOKEN_CASES:
        assert fn() == exp
    assert len(stripped.splitlines()) == len(js.splitlines())
    assert "multi" not in stripped
    assert "/abc\\/[0-9]+/gi" in stripped
    assert "div" not in stripped
    assert "`a\\`b`" in cleaned2
    assert "/[/]\\//i" in cleaned2
    assert "// not comment in css" in css_clean
    assert "css comment" not in css_clean


def test_c044_frontend_static_scan_rules() -> None:
    """[C-044] Verifica scan_frontend_code su TSX, CSS e pre_code."""
    pre2 = "const a = eval('1');\nconst b = 1;\nconst c = eval('2');\n"
    v_rep = agv_cli.scan_frontend_code("const a = eval('1');\nconst b = eval('3');\n", "src/app.ts", pre_code=pre2)
    v_rep2 = agv_cli.scan_frontend_code("const a = eval('1');\nconst b = 2;\nconst c = eval('2');\n", "src/app.ts", pre_code=pre2)
    v_eq = agv_cli.scan_frontend_code("const a = eval('1'); eval('x');\nconst b = 1;\nconst c = eval('2');\n", "src/app.ts", pre_code=pre2)
    assert agv_cli.scan_frontend_code("x = 1", "README.md") == []
    assert [v.rule_id for v in agv_cli.scan_frontend_code("const legacy = x as any;\n// @ts-ignore\nconst bad = eval('1');\n", "src/app.tsx", pre_code="const legacy = x as any;\n")] == ["FE-TS-BYPASS", "FE-DYNAMIC-EXEC"]
    assert [v.rule_id for v in agv_cli.scan_frontend_code(":root { --ok: #fff; }\n.bad { background: url('javascript:alert(1)'); color: #abc; }\n", "src/style.css")] == ["FE-CSS-UNSAFE-URL", "FE-INLINE-HEX"]
    assert len(agv_cli.scan_frontend_code("<div dangerouslySetInnerHTML={{__html: x}} />", "src/a.tsx")) >= 1
    assert v_rep[0].rule_id == "FE-DYNAMIC-EXEC"
    assert v_rep2 == []
    assert len(v_eq) == 1


_C045_BAD_SRC: str = (
    "def _assert_big(v):\n"
    + "".join(f"    a{i} = {i}\n" for i in range(82))
    + "def test_rules(x, a, b):\n    y = 0\n"
    + "".join(f"    if x == {i}:\n        y += 1\n" for i in range(6))
    + "    if x:\n        if x > 1:\n            if x > 2:\n                y = 1\n"
    + "".join(f"    v{i} = {i}\n" for i in range(62))
    + ("    assert (a, b) == (1, 2)\n" * 8)
    + "    _assert_big(x)\n"
    + "".join(f"    load_nk_script_module('m{i}')\n" for i in range(4))
    + "    pytest.skip('no')\n"
    + "@pytest.mark.parametrize('p', [0,1,2,3,4,5,6,7,8])\ndef test_p(p):\n    assert p >= 0\n"
)


def test_c045_anti_megatest_rules_and_mocks() -> None:
    """[C-045] Verifica regole Anti-Megatest, spec mock cap e sovereign_fakes."""
    viols = qd_rules.check_test_file_anti_megatest(ast.parse(_C045_BAD_SRC), _C045_BAD_SRC, "tests/test_g4_fast.py")
    assert {"QD-TEST-CONTROL-CC", "QD-TEST-NESTING", "QD-TEST-EFF-LOC", "QD-TEST-ASSERT-BUDGET", "QD-TEST-HELPER-BUDGET", "QD-TEST-FANOUT-L1", "QD-TEST-PARAM-LIMIT", "QD-TEST-FORBIDDEN-CONSTRUCT"}.issubset({v.rule_id for v in viols}) is True
    assert qd_rules.check_test_file_anti_megatest(ast.parse(_C045_BAD_SRC), _C045_BAD_SRC, "tests/test_g4_fast.py", exemptions=("tests/test_g4_fast.py::test_rules", "tests/test_g4_fast.py::test_p")) == []
    bad_mock_src = "def test_bad_mocks(monkeypatch):\n    a = Mock()\n    b = unittest.mock.MagicMock()\n    c = AsyncMock()\n    d = patch('x.y')\n    e = patch.object(a, 'm')\n    assert (a, b, c, d, e) is not None\n"
    ok_mock_src = "@patch('x.y', autospec=True)\ndef test_ok_mocks(mock_y):\n    a = Mock(spec=dict)\n    b = MagicMock(spec_set=list)\n    assert (mock_y, a, b) is not None\n"
    mp_11 = "def test_mp_bad(monkeypatch):\n" + ("    monkeypatch.setattr(m, 'x', 1)\n" * 11) + "    assert m is not None\n"
    v_bad = qd_rules.check_test_file_anti_megatest(ast.parse(bad_mock_src), bad_mock_src, "tests/test_g4_fast.py")
    v_ok = qd_rules.check_test_file_anti_megatest(ast.parse(ok_mock_src), ok_mock_src, "tests/test_g4_fast.py")
    v_mp = qd_rules.check_test_file_anti_megatest(ast.parse(mp_11), mp_11, "tests/test_g4_fast.py")
    assert len(v_bad) == 5
    assert v_bad[0].rule_id == "QD-TEST-MOCK-NO-SPEC"
    assert v_ok == []
    assert v_mp[0].rule_id == "QD-TEST-MONKEYPATCH-CAP"
    assert ag_rules.count_effective_loc(ast.parse("def f():\n    '''d'''\n    return 1\n").body[0]) >= 1
    assert ag_rules.count_effective_loc(ast.parse("def f():\n    '''d'''\n    # c\n    return 1\n").body[0], ["def f():", "    '''d'''", "    # c", "    return 1"]) == 1
    assert ag_rules.is_private_helper_fn(ast.parse("x = 1").body[0]) is False
    assert {"scripts.x", "_internal.a.b", "k"}.issubset(ag_rules.collect_l1_prod_modules(ast.parse("import scripts.x\nfrom _internal.a.b import c\nload_script_by_relpath('k', 'scripts/b.py')\n")))
    assert ag_rules.match_spec_mock_name(_eval_ast_expr("patch.object")) == "patch.object"
    assert ag_rules.match_spec_mock_name(_eval_ast_expr("1 + 2")) is None


def test_c045_anti_goodhart_rules_and_fakes(tmp_path: Path) -> None:
    """[C-045][C-086] Verifica anti_goodhart_rules bad/ok e FakeQbmRunner/FakeWorkspaceBuilder."""
    assert all(exp_r in str(ag_rules.collect_anti_goodhart_violations(ast.parse(src_ag), filename="tests/test_g4_fast.py", source_code=src_ag)) for src_ag, exp_r in _C045_AG_BAD)
    assert all(ag_rules.collect_anti_goodhart_violations(ast.parse(src_ag), filename="tests/test_g4_fast.py", source_code=src_ag) == [] for src_ag in _C045_AG_OK)
    metrics = sf.make_qbm_12_metrics(tests=120, comb=92.5, stmt=91.0, branch=82.0, failed=2, skipped=1, skills=7)
    runner_ok, runner_fail = sf.FakeQbmRunner(metrics), sf.FakeQbmRunner(fail_mode=True)
    got_ok, got_fail = runner_ok(tmp_path, with_coverage=True, include_staging=True, lane_id="w4"), runner_fail(tmp_path)
    hub, ext, online = sf.FakeWorkspaceBuilder.make_hub(tmp_path / "hub_ws"), sf.FakeWorkspaceBuilder.make_external_app(tmp_path, name="DemoApp", tsconfig={"compilerOptions": {"strict": True}}), sf.FakeWorkspaceBuilder.make_online_ro(tmp_path, name="Rel2")
    assert len(metrics) == 12
    assert metrics["unit_tests_passed"] == 117
    assert got_ok == metrics
    assert got_fail["failed_tests"] == 1
    assert runner_ok.calls[0]["lane_id"] == "w4"
    assert (hub / "scripts" / "tensor_rsi.py").is_file()
    assert (ext / "tsconfig.json").is_file()
    assert (online / "src_app").is_dir()


def test_c046_ast_guard_max_loc_limits() -> None:
    """[C-046][C-086] Verifica QD-INTERNAL-MAX-LOC su scripts top-level (600) e _internal (800 warn / 1200 block)."""
    code_600, code_601 = "\n".join(["x = 1"] * 600) + "\n", "\n".join(["x = 1"] * 601) + "\n"
    loc_v = agv_models.check_script_max_loc(code_601, "scripts/bad.py")
    v_int_warn = agv_models.check_script_max_loc("\n".join(["x = 1"] * 850) + "\n", "scripts/_internal/foo.py")
    v_int_blk = agv_models.check_script_max_loc("\n".join(["x = 1"] * 1250) + "\n", "scripts/_internal/foo.py")
    assert agv_models.is_production_script_path("scripts/foo.py") is True
    assert (agv_models.check_script_max_loc(code_600, "scripts/ok.py"), loc_v[0].rule_id, loc_v[0].line_number) == ([], "QD-INTERNAL-MAX-LOC", 601)
    assert agv_models.check_script_max_loc("\n".join(["x = 1"] * 750) + "\n", "scripts/_internal/foo.py") == []
    assert (v_int_warn[0].severity, v_int_warn[0].line_number, v_int_blk[0].severity, v_int_blk[0].line_number) == ("LOW", 801, "HIGH", 1201)


def test_c046_ast_guard_overlay_scan(c046_cli_repos: Tuple[Path, Path]) -> None:
    """[C-046][C-086] Verifica overlay scan Python e frontend lint con exclusion list."""
    ws, _ = c046_cli_repos
    py_f, tgts, pr_m, sr_m, dset, err = agv_cli.resolve_overlay_scan_files([("all", False)], types.SimpleNamespace(stage_dir=None, lane_id=None), ws)
    fe_f = agv_cli.collect_overlay_frontend_files(tgts, pr_m, sr_m, dset, [".ts"], ["node_modules"])
    fe_viols = agv_cli._scan_overlay_frontend([ws / ".staging"], (ws.resolve(), (ws / ".staging").resolve(), set()))
    assert (err, set(map(os.path.basename, py_f)), list(map(os.path.basename, fe_f)), fe_viols[0].rule_id) == (None, {"keep.py", "new.py"}, ["app.ts"], "FE-DYNAMIC-EXEC")


def test_c046_ast_guard_lane_root_and_deleted_rel(c046_cli_repos: Tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-046][C-086] Verifica _infer_lane_prod_root, resolve_overlay_roots e is_deleted_rel_path."""
    ws, _ = c046_cli_repos
    lane_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "lane_mod.py"
    lane_f.write_text("L = 1\n", encoding="utf-8")
    assert agv_cli.is_deleted_rel_path("scripts/old/sub.py", {"scripts/old"}) is True
    assert sig_col_mod._infer_lane_prod_root([(str(lane_f), False)], "l1") == ws.resolve()
    assert sig_col_mod._infer_lane_prod_root([("all", False)], "l1") is None
    assert sig_col_mod.resolve_overlay_roots(types.SimpleNamespace(stage_dir=None, lane_id="l1"), Path.cwd(), [(str(lane_f), False)]) == (ws.resolve(), (ws / ".staging" / "lanes" / "l1").resolve())
    assert sig_col_mod._infer_lane_prod_root([(str(lane_f), False)], "other") is None
    (ws / ".nk_dast_snapshot_marker").write_text("1", encoding="utf-8")
    assert sig_col_mod._infer_lane_prod_root([(str(lane_f), False)], "l1") is None
    (ws / ".nk_dast_snapshot_marker").unlink()
    monkeypatch.chdir(lane_f.parent)
    assert sig_col_mod._infer_lane_prod_root([("", False)], "l1") is None


def test_c046_ast_guard_cli_main_dispatch(c046_cli_repos: Tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-046][C-086] Verifica payload JSON, IO_ERROR, --repo-map/--symbol e CLI main()."""
    agv = load_nk_script_module("ast_guard_validator")
    ws, repo = c046_cli_repos
    rc_bad = agv.main(["--target", str(repo), "--json"])
    bad_json = json.loads(capsys.readouterr().out)
    rc_plain_bad = agv.main(["--target", str(repo)])
    capsys.readouterr()
    (repo / "scripts" / "too_long.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "scripts" / "bad_enc.py").write_bytes(b"\x80\x81")
    rc_io = agv.main(["--target", str(repo), "--json"])
    io_json = json.loads(capsys.readouterr().out)
    (repo / "scripts" / "bad_enc.py").unlink()
    rc_ok = agv.main(["--target", str(repo), "--json"])
    ok_json = json.loads(capsys.readouterr().out)
    snap_p = tmp_path / "rm_snap.md"
    rc_rm = agv.main(["--repo-map", "--root", str(ws), "--json"])
    rc_sym = agv.main(["--symbol", "keep", "--root", str(ws)])
    rc_snap = agv.main(["--snapshot-out", str(snap_p), "--root", str(ws)])
    monkeypatch.setenv("PATH", str(tmp_path / "no_tools"))
    rc_app = agv.main(["--target", str(repo), "--appsec", "--polyglot-lint"])
    capsys.readouterr()
    assert rc_bad == 1 and bad_json["passed"] is False
    assert rc_io == 1 and io_json["violations"][0]["rule"] == "IO_ERROR"
    assert rc_ok == 0 and ok_json["passed"] is True
    assert (rc_plain_bad, rc_rm, rc_sym, rc_snap) == (1, 0, 0, 0)
    assert snap_p.is_file()
    assert rc_app in (0, 1)
    assert "main" in agv.__dir__()
    assert agv_appsec.run_appsec_scan(ws, strict=False)["status"] in ("PASS", "UNVERIFIED", "TOOL_MISSING")
    assert agv_poly.run_polyglot_lint_suite(ws, strict=False)["status"] in ("PASS", "UNVERIFIED", "TOOL_MISSING", "FAIL")


def test_c047_sandbox_fs_confinement_and_strip() -> None:
    """[C-047] Verifica ShadowSandbox, confinamento e strip RO holdouts."""
    env = dast_sfs._build_sanitized_sandbox_env({"API_KEY": "sec", "NK_ALLOW_GOVERNANCE_OVERRIDE": "1", "SAFE_OPT": "ok"})
    assert "API_KEY" not in env
    assert "NK_ALLOW_GOVERNANCE_OVERRIDE" not in env
    assert env["SAFE_OPT"] == "ok"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    for bid in ("../bad", "bad id", "x" * 81):
        with pytest.raises(ValueError):
            dast_sfs._validate_sandbox_id(bid)
    sb = dast_sfs.ShadowSandbox("sb_g4_fast_ok")
    sb_dir = sb.create()
    assert sb.write_file("pkg/mod.py", "VAL = 1\n").is_file()
    with pytest.raises(ValueError):
        sb.write_file("../escape.txt", "x")
    ro_lock = sb_dir / "nk_tracking" / "oracle_lock.json"
    ro_lock.parent.mkdir(parents=True)
    ro_lock.write_text("{}", encoding="utf-8")
    os.chmod(ro_lock, stat.S_IREAD)
    stripped = dast_sfs._strip_builder_holdouts_from_sandbox(sb_dir)
    sb.cleanup()
    assert "nk_tracking/oracle_lock.json" in stripped
    assert not sb_dir.exists()


def test_c047_sandbox_fs_copy_reparse_and_truncate(tmp_path: Path) -> None:
    """[C-047] Verifica _copy_tree_to_sandbox, reparse confinement e _truncate_utf8_bytes."""
    pkg = tmp_path / "pkg_src"
    (pkg / "ok_sub").mkdir(parents=True)
    (pkg / "rep_sub").mkdir()
    (pkg / "ok_sub" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (pkg / "rep_sub" / "b.py").write_text("B = 2\n", encoding="utf-8")
    sb_copy_dir = tmp_path / "sb_copy"
    sb_copy_dir.mkdir()
    copied = dast_sfs._copy_tree_to_sandbox(types.SimpleNamespace(sandbox_dir=sb_copy_dir), pkg, "pkg", reparse_check=lambda p: p.name == "rep_sub")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        dast_sfs._assert_sandbox_dir_confined(tmp_path, tmp_path)
    with pytest.raises(ValueError):
        dast_sfs._assert_reparse_confined(tmp_path / "sub" / "lnk", tmp_path.resolve(), "lnk", reparse_check=lambda p: p.name == "lnk")
    dast_sfs._cleanup_sandbox_dir_finalizer(tmp_path, tmp_path)
    assert copied == 1
    assert (sb_copy_dir / "pkg" / "ok_sub" / "a.py").is_file()
    assert dast_sfs._truncate_utf8_bytes(b"a\xf0\x9f\x98\x80", 2) == ""
    assert dast_sfs._truncate_utf8_bytes(b"a\xe2\x82", 2) == ""
    assert dast_sfs._truncate_utf8_bytes("abc", 0) == ""
    assert dast_sfs._truncate_utf8_bytes(b"abc", 10) == "abc"


def _mk_pw_factory(boom_msg: Optional[str] = None) -> Any:
    def _factory() -> Any:
        def _launch(**_k: Any) -> Any:
            if boom_msg is not None:
                _boom_rt(boom_msg)
            def _close_ctx() -> None:
                _boom_rt("close")
            page = types.SimpleNamespace(goto=lambda *_a, **_kw: None)
            ctx = types.SimpleNamespace(route=lambda *_a: None, route_web_socket=lambda *_a: None, new_page=lambda: page, close=_close_ctx)
            return types.SimpleNamespace(new_context=lambda **_kw: ctx, close=lambda: None)
        return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=_launch))
    return _factory


def test_c047_playwright_c6_triple_lock_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Verifica triple-lock C6 e Playwright probes con fake factories."""
    monkeypatch.setenv("NK_E2E_INTERACTIVE_OPTIN", "1")
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    ok_grant = {"valid": True, "allowed_tier": "TIER_ALL", "auto_granted": False, "conv_id": "cid_ok"}
    c6_cfg = dast_sfs.build_playwright_c6_launch_config(19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True)
    with pytest.raises(PermissionError):
        dast_sfs.build_playwright_c6_launch_config(19100, conv_id="cid_ok", grant={**ok_grant, "auto_granted": True}, port_lease_ok=True)
    pw_unr = _mk_pw_factory("econnrefused")
    def _rel(_l: Any) -> None:
        return None
    assert c6_cfg["service_workers"] == "block"
    assert dast_pw.run_playwright_c6_probe("", leased_port=19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True)["status"] == "UNVERIFIED"
    assert dast_pw.run_playwright_c6_probe("http://evil.com:19100", leased_port=19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True)["status"] == "FAIL"
    assert dast_pw.run_playwright_c6_probe("http://127.0.0.1:19100", leased_port=19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True, playwright_factory=_mk_pw_factory())["passed"] is True
    assert dast_pw.run_playwright_c6_probe("http://127.0.0.1:19100", leased_port=19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True, playwright_factory=_mk_pw_factory("cannot find chromium"))["status"] == "TOOL_MISSING"
    assert dast_pw.run_playwright_c6_probe("http://127.0.0.1:19100", leased_port=19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True, playwright_factory=_mk_pw_factory("other_crash"))["status"] == "FAIL"
    assert dast_pw.run_playwright_c6_probe("http://127.0.0.1:19101", conv_id="cid_ok", grant=ok_grant, port_lease_ok=True, playwright_factory=pw_unr, port_allocator=lambda *_a, **_k: 19101, release_lease_fn=_rel)["status"] == "UNVERIFIED"
    assert dast_pw.run_playwright_c6_probe("http://127.0.0.1:19102", conv_id="cid_ok", grant=ok_grant, port_lease_ok=True, playwright_factory=pw_unr, port_allocator=lambda: 19102, release_lease_fn=_rel)["status"] == "UNVERIFIED"
    assert dast_pw.run_playwright_c6_probe("http://127.0.0.1:19100", leased_port=19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True, playwright_factory=None, timeout_ms=100)["status"] in ("TOOL_MISSING", "FAIL", "UNVERIFIED")


def test_c047_win32_job_limits_and_pid_tree() -> None:
    """[C-047] Verifica Toolhelp32 snapshot, Win32 JobObject limits e process tree fallback."""
    closed: List[int] = []
    k32_zero = types.SimpleNamespace(CreateToolhelp32Snapshot=lambda *_a: 0)
    k32_inv = types.SimpleNamespace(CreateToolhelp32Snapshot=lambda *_a: dast_pkg.INVALID_HANDLE_VALUE)
    k32_tree = FakeToolhelpK32([(999, 1), (30, 20), (20, 10)], closed)
    assert dast_wj._collect_descendant_pids(k32_zero, 10) == {10}
    assert dast_wj._collect_descendant_pids(k32_inv, 10) == {10}
    assert dast_wj._collect_descendant_pids(k32_tree, 10) == {10, 20, 30} and 123 in closed
    ticks, sleeps, killed = iter([1.0, 1.0, 1.01, 1.01]), [], []
    k32_empty = FakeToolhelpK32([], [])
    fb_map = {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_empty, "os": types.SimpleNamespace(kill=lambda p, _s: killed.append(p)), "time": types.SimpleNamespace(perf_counter=lambda: next(ticks), sleep=sleeps.append)}
    fb_res = dast_wj._terminate_process_tree_fallback_impl(10, k32_empty, facade_attr_fn=lambda n, d=None: fb_map.get(n, d))
    assert fb_res == 2 and killed[:2] == [10, 10] and sleeps == [0.025]
    seen_jobs: List[Tuple[int, int]] = []

    def _set_job(_h: Any, _c: Any, ptr: Any, _s: int) -> int:
        st = ctypes.cast(ptr, ctypes.POINTER(dast_wj.JOBOBJECT_EXTENDED_LIMIT_INFORMATION)).contents
        seen_jobs.append((int(st.BasicLimitInformation.LimitFlags), int(st.JobMemoryLimit)))
        return 1

    job_k32 = types.SimpleNamespace(SetInformationJobObject=_set_job, CloseHandle=lambda _h: 1)
    assert dast_wj._configure_kill_on_close_job(job_k32, 10, max_memory_bytes=0) is True
    assert dast_wj._configure_kill_on_close_job(job_k32, 10, max_memory_bytes=4096) is True
    assert not (seen_jobs[0][0] & dast_wj.JOB_OBJECT_LIMIT_JOB_MEMORY) and bool(seen_jobs[1][0] & dast_wj.JOB_OBJECT_LIMIT_JOB_MEMORY)


def test_c047_win32_job_create_assign_and_boom() -> None:
    """[C-047] Verifica _create_kill_on_close_job e _assign_pid_to_job ok/linux/boom."""
    closed: List[int] = []
    def _close_h(h: Any) -> int:
        closed.append(int(getattr(h, "value", h)))
        return 1
    def _boom_sijo(*_a: Any) -> Any:
        return _boom_rt("sijo")
    def _boom_cjo(*_a: Any) -> Any:
        return _boom_rt("cjo")
    def _boom_op(*_a: Any) -> Any:
        return _boom_rt("op")
    def _boom_snap(*_a: Any) -> Any:
        return _boom_rt("snap")
    k32_ok = types.SimpleNamespace(CreateJobObjectW=lambda *_a: 77, SetInformationJobObject=lambda *_a: 1, OpenProcess=lambda *_a: 88, AssignProcessToJobObject=lambda *_a: 1, CreateToolhelp32Snapshot=lambda *_a: dast_pkg.INVALID_HANDLE_VALUE, CloseHandle=_close_h)
    k32_boom = types.SimpleNamespace(SetInformationJobObject=_boom_sijo, CloseHandle=_close_h, CreateJobObjectW=_boom_cjo, OpenProcess=_boom_op, CreateToolhelp32Snapshot=_boom_snap)
    assert dast_wj._create_kill_on_close_job(kernel32=k32_ok, platform_name="linux") is None
    assert dast_wj._create_kill_on_close_job(max_memory_bytes=4096, kernel32=k32_ok, platform_name="win32") == 77
    assert dast_wj._assign_pid_to_job(77, 10, kernel32=k32_ok, platform_name="win32") is True
    assert dast_wj._assign_pid_to_job(1, 1, kernel32=k32_ok, platform_name="linux") is False
    assert dast_wj._configure_kill_on_close_job(k32_boom, 18, max_memory_bytes=4096) is False
    assert dast_wj._create_kill_on_close_job(kernel32=k32_boom, platform_name="win32") is None
    assert dast_wj._assign_pid_to_job(1, 10, kernel32=k32_boom, platform_name="win32") is False
    assert dast_wj._try_nt_resume(k32_boom, None, 0) is False
    assert dast_wj._try_nt_resume(None, None, None) is False
    assert dast_wj._load_nt_resume_process(None) is None
    assert callable(dast_wj._load_nt_resume_process(object())) if sys.platform == "win32" else True


def _mk_win32_job_fakes(killed: List[int], allow_attach: List[bool]) -> types.SimpleNamespace:
    def _zero(*_a: Any) -> int:
        return 0
    def _none(*_a: Any) -> None:
        return None
    def _no_os(*_a: Any, **_k: Any) -> Any:
        return _boom_os("no")
    def _popen(*_a: Any, **_k: Any) -> Any:
        return FakeJobProc(killed, timeout=allow_attach[0])
    k32_fail = types.SimpleNamespace(SetInformationJobObject=_zero, CloseHandle=_none, CreateJobObjectW=_zero, OpenProcess=_zero, AssignProcessToJobObject=_zero, CreateToolhelp32Snapshot=_zero, K32GetProcessMemoryInfo=_zero)
    k32_rss = types.SimpleNamespace(OpenProcess=lambda *_a: 66, K32GetProcessMemoryInfo=_no_os, CreateToolhelp32Snapshot=lambda *_a: dast_pkg.INVALID_HANDLE_VALUE, CloseHandle=lambda _h: 1)
    psapi_ok = types.SimpleNamespace(GetProcessMemoryInfo=lambda *_a: 1)
    fake_sub = types.SimpleNamespace(PIPE=-1, DEVNULL=-3, TimeoutExpired=subprocess.TimeoutExpired, CompletedProcess=subprocess.CompletedProcess, Popen=_popen, run=_no_os)
    return types.SimpleNamespace(k32_fail=k32_fail, k32_rss=k32_rss, psapi_ok=psapi_ok, fake_sub=fake_sub)


def test_c047_win32_job_rss_and_linux_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Verifica RSS cache e comportamento fail-closed su piattaforma non-win32."""
    rss_st = dast_pkg._RSSMonitorState()
    rss_st.last_scan_ts, rss_st.rss_cache[99] = 100.0, 4096
    def _child_mem() -> Any:
        return types.SimpleNamespace(rss=200)
    def _children(recursive: bool = True) -> List[Any]:
        return [types.SimpleNamespace(memory_info=_child_mem)]
    p_parent = types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=1000), children=_children)
    fk = _mk_win32_job_fakes([], [False])
    cur_map: Dict[str, Any] = {"sys": types.SimpleNamespace(platform="linux"), "_kernel32": fk.k32_fail}
    monkeypatch.setattr(dast_wj, "_facade_attr", lambda n, d=None: cur_map.get(n, d))
    assert dast_wj._create_kill_on_close_job() is None
    assert dast_wj._assign_pid_to_job(1, 1) is False
    assert dast_wj._resume_process_primary_thread(1) is False
    assert dast_wj._terminate_process_tree_fallback(1) == 0
    assert dast_wj._get_process_memory_rss(1) == 0
    assert dast_wj._get_process_memory_rss(99, p_parent, rss_state=rss_st, platform_name="win32") == 1200
    assert dast_wj._get_process_memory_rss(99, rss_state=rss_st, platform_name="linux") == 0
    assert dast_wj._query_single_pid_rss(fk.k32_fail, None, 10) == 0
    assert dast_wj._sum_psutil_rss(types.SimpleNamespace(memory_info=lambda: _boom_os())) is None
    assert dast_wj._fetch_win32_rss_cached(10, fk.k32_rss, fk.psapi_ok, types.SimpleNamespace(perf_counter=lambda: 200.0), dast_pkg._RSSMonitorState()) == 0
    fk_th0 = types.SimpleNamespace(OpenThread=lambda *_a: 0)
    fk_th_inv = types.SimpleNamespace(OpenThread=lambda *_a: dast_wj.INVALID_HANDLE_VALUE)
    fk_th_ok = types.SimpleNamespace(OpenThread=lambda *_a: 22, ResumeThread=lambda *_a: 1, CloseHandle=lambda *_a: 1)
    assert (dast_wj._resume_single_thread(fk_th0, 1), dast_wj._resume_single_thread(fk_th_inv, 1), dast_wj._resume_single_thread(fk_th_ok, 1)) == (False, False, True)


def test_c047_win32_job_isolated_proc_and_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Verifica isolated subprocess, AssignProcessToJobObject, timeout cleanup e NtResumeProcess."""
    killed: List[int] = []
    allow_attach = [False]
    fk = _mk_win32_job_fakes(killed, allow_attach)
    def _term_fb(*_a: Any) -> int:
        killed.append(999)
        return 0
    def _ret_true(*_a: Any) -> bool:
        return True
    def _ret_none(*_a: Any) -> None:
        return None
    cur_map: Dict[str, Any] = {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": fk.k32_fail, "_HAS_PSUTIL": False, "time": types.SimpleNamespace(perf_counter=lambda: 100.01), "subprocess": fk.fake_sub, "_create_kill_on_close_job": lambda: 11, "_assign_pid_to_job": lambda *_a: allow_attach[0], "_resume_process_primary_thread": _ret_true, "_close_job_handle_safe": _ret_none, "_terminate_process_tree_fallback": _term_fb}
    monkeypatch.setattr(dast_wj, "_facade_attr", lambda n, d=None: cur_map.get(n, d))
    assert dast_wj._assign_to_kill_on_close_job(10) is None
    assert dast_wj._create_kill_on_close_job() is None
    assert dast_wj._assign_pid_to_job(17, 10) is False
    assert dast_wj._resume_process_primary_thread(10) is False
    with pytest.raises(OSError, match="fail-closed"):
        dast_wj._spawn_job_isolated_proc(["py"], tmp_path, {}, [None], fk.fake_sub, -3, _ret_true, _ret_true, _ret_none, 0, 0, require_job=True)
    with pytest.raises(OSError, match="AssignProcessToJobObject"):
        dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 1.0)
    allow_attach[0] = True
    with pytest.raises(subprocess.TimeoutExpired):
        dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 1.0)
    assert 999 in killed
    assert isinstance(dast_pkg.win32_detached_flags(), int)
    nt_rc = iter([0, 1])
    with monkeypatch.context() as mp_nt:
        mp_nt.setattr(dast_wj, "_kernel32", fk.k32_fail)
        mp_nt.setattr(dast_wj, "_nt_resume_process", lambda _h: next(nt_rc))
        nt_ok = dast_wj._resume_process_primary_thread(10, platform_name="win32", proc_handle=55)
        nt_expl = dast_wj._resume_process_primary_thread(10, kernel32=fk.k32_fail, platform_name="win32", proc_handle=55)
        nt_fb = dast_wj._resume_process_primary_thread(10, platform_name="win32", proc_handle=55)
        mp_nt.setattr(dast_wj, "_nt_resume_process", None)
        nt_none = dast_wj._resume_process_primary_thread(10, platform_name="win32", proc_handle=55)
    assert (nt_ok, nt_expl, nt_fb, nt_none) == (True, False, False, False)


def test_c047_staging_overlay_ignore_and_copy(c047_ov_mod_tree: Tuple[Path, Path, Path], tmp_path: Path) -> None:
    """[C-047][C-086][C-087] Verifica ignore heavy/secrets, copy allowed root e prepare_staging_overlay."""
    root, stg, _ = c047_ov_mod_tree
    ign = dast_so._build_sandbox_ignore_fn(root, max_heavy_bytes=10)
    assert ign(str(root / "nk_tracking"), ["sessions", "handoff", "ok.json"]) == {"sessions", "handoff"}
    assert ign(str(root / "data"), ["big.bin", "ok.py"]) == {"big.bin"}
    assert ign(str(root / "scripts"), ["a.py", ".env", "k.pem", "x.key", "d.sqlite"]) == {".env", "k.pem", "x.key", "d.sqlite"}
    sb_dir = tmp_path / "sb_ov"
    sb_dir.mkdir()
    sb_ns = types.SimpleNamespace(sandbox_dir=sb_dir)
    dast_so._copy_allowed_root_files(root, root.resolve(), sb_ns, copied_dirs={"skip_dir"})  # type: ignore[arg-type]
    assert (sb_dir / "extra_dir" / "x.txt").is_file()
    assert not (sb_dir / "skip_dir").exists()
    assert (sb_dir / "keep.py").is_file()
    assert not (sb_dir / "secret.key").exists()
    ov, deleted, _ = dast_so.prepare_staging_overlay(root, stg, sb_ns, "evaluator")  # type: ignore[arg-type]
    assert "data/small.txt" in ov
    assert "scripts/new.py" in ov
    assert deleted == ["scripts/old.py"]
    assert dast_so._dir_exceeds_bytes(root / "data", 1000) is False


def test_c047_staging_cow_reparse_and_port_clamp(c047_ov_mod_tree: Tuple[Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047][C-086][C-087] Verifica copy root COW, tombstones, reparse walk e port clamp."""
    root, _, _ = c047_ov_mod_tree
    sb_dir = tmp_path / "sb_ov2"
    sb_dir.mkdir()
    sb_ns = types.SimpleNamespace(sandbox_dir=sb_dir)
    ro_src, ro_dst = tmp_path / "ro_src.txt", tmp_path / "ro_dst.txt"
    ro_src.write_text("new", encoding="utf-8")
    ro_dst.write_text("old", encoding="utf-8")
    os.chmod(ro_dst, stat.S_IREAD)
    dast_so._copy_root_file_cow(ro_src, ro_dst)
    (tmp_path / "stg_tb" / ".deleted_files.json").mkdir(parents=True)
    tb_empty = dast_so._apply_deleted_tombstones(tmp_path / "stg_tb", sb_ns, sb_dir.resolve())  # type: ignore[arg-type]
    monkeypatch.setattr(dast_so, "_iter_safe_walk_files", lambda _p: _boom_os("walk err"))
    base = (tmp_path / "rep_base").resolve()
    base.mkdir()
    ok_f, rep_tgt, bad_stg = base / "ok.py", tmp_path / "out_tgt", tmp_path / "bad_stg"
    ok_f.write_text("1", encoding="utf-8")
    rep_tgt.mkdir()
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(rep_tgt), str(bad_stg))
    else:
        os.symlink(rep_tgt, bad_stg, target_is_directory=True)
    try:
        assert dast_so._dir_exceeds_bytes(root / "data", 1000) is True
        assert dast_so._is_blocked_reparse(bad_stg, base) is True
        assert ro_dst.read_text(encoding="utf-8") == "new"
        assert tb_empty == []
        assert dast_so._is_blocked_reparse(ok_f, base) is False
        assert dast_so._clamp_port_bounds(19000, 18000) == (18000, 28999)
        assert dast_so._clamp_port_bounds(0, 19000) == (18000, 28999)
        with pytest.raises(ValueError, match="Symlink o junction"):
            dast_so.snapshot_overlay_staging_to_nvme(bad_stg, "l1")
    finally:
        if os.name == "nt":
            os.rmdir(bad_stg)
        else:
            bad_stg.unlink(missing_ok=True)


def test_c047_fe_cmd_guard_and_suite_eval(c047_fe_app_proj: Path, tmp_path: Path) -> None:
    """[C-047][C-086][C-087] Verifica fe_cmd_guard, frontend copy/overlay e suite eval."""
    for cmd in _C047_BLOCKED_FE_CMDS[:6]:
        with pytest.raises(ValueError):
            dast_so.assert_no_node_modules_mutation_cmd(cmd)
    assert all(dast_so.assert_no_node_modules_mutation_cmd(ok_c) is None for ok_c in ("npm test", "npm run lint", "npx vitest run", "node -v", ["npm", "run", "build"]))
    proj, dst, nm_dst = c047_fe_app_proj, tmp_path / "shadow_dst", tmp_path / "nm_dst"
    eval_empty = dast_so.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: None)["exit_code"]
    (proj / "e2e" / "a.spec.ts").write_text("test", encoding="utf-8")
    (proj / "e2e" / "sub" / "b.spec.ts").write_text("test", encoding="utf-8")
    (proj / ".staging" / "lanes" / "l1" / "src" / "new.ts").write_text("new", encoding="utf-8")
    (proj / ".staging" / "lanes" / "l1" / ".deleted_files.json").write_text(json.dumps(["src/main.ts"]), encoding="utf-8")
    eval_mut = dast_so.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: None, cmd_override=["npm", "install"])["exit_code"]
    eval_ok = dast_so.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: subprocess.CompletedProcess(args=[], returncode=0, stdout="ok", stderr=""))["passed"]
    dast_so._copy_frontend_project_tree(tmp_path / "missing_src", dst)
    dast_so._copy_frontend_project_tree(proj, dst)
    dast_so._copy_node_modules_isolated(proj / "node_modules", nm_dst)
    dast_so._apply_fe_staging_overlay(dst, tmp_path / "absent_stg")
    dast_so._apply_fe_staging_overlay(dst, dast_so._resolve_fe_staging_dir(proj, "l1", False, None))
    with pytest.raises(ValueError, match="non reparse"):
        dast_so.remove_junction_safely(dst)
    assert dast_so.run_fe_shadow_cli_command(tmp_path, "npm install", as_json=True) == 2
    assert (dast_so.detect_frontend_project(proj)["e2e_test_files_count"], eval_empty, eval_mut, eval_ok) == (2, 5, 2, True)
    assert (dst / "src" / "new.ts").is_file() and not (dst / "src" / "main.ts").exists()
    assert (nm_dst / "dep" / "i.js").is_file() and dast_so.remove_junction_safely(tmp_path / "missing_j") is True
    assert dast_so._resolve_fe_staging_dir(proj, "fe_default", False, proj / ".staging") == (proj / ".staging").resolve()
    assert dast_so._resolve_fe_staging_dir(proj, "fe_cli", False, None) is None
    assert dast_so._resolve_fe_staging_dir(proj, "fe_default", True, None) == proj / ".staging"


def test_c047_fe_project_profile_and_blocked_cmds(c047_fe_app_proj: Path, tmp_path: Path) -> None:
    """[C-047][C-086][C-087] Verifica detect_project_profile, resolve_frontend_dir e blocked fe cmds."""
    assert all(bool(pytest.raises(ValueError, dast_so.assert_no_node_modules_mutation_cmd, cmd)) for cmd in _C047_BLOCKED_FE_CMDS[6:])
    proj, apps_p = c047_fe_app_proj, tmp_path / "apps_fe"
    (proj / "backend" / "src").mkdir(parents=True, exist_ok=True)
    (proj / "backend" / "src" / "api.py").write_text("X = 1\n", encoding="utf-8")
    (apps_p / "apps" / "web").mkdir(parents=True, exist_ok=True)
    (apps_p / "apps" / "web" / "package.json").write_text("{}", encoding="utf-8")
    prof, man_sha = dast_pp.detect_project_profile(proj), dast_pp.write_and_verify_nm_manifest(proj)
    (proj / "nk_project.json").write_text(json.dumps({"frontend_dir": "."}), encoding="utf-8")
    res_dir_ok, has_py_ok = dast_pp.resolve_frontend_dir(proj), dast_pp._has_python_project(proj)
    (proj / "nk_project.json").write_text("{bad", encoding="utf-8")
    bad_fe_json = dast_pp._resolve_nk_project_frontend_dir(proj)
    (proj / "nk_project.json").write_text(json.dumps({"frontend_dir": "../esc"}), encoding="utf-8")
    (apps_p / "nk_project.json").write_text(json.dumps({"frontend_dir": "/abs"}), encoding="utf-8")
    abs_fe = dast_pp.resolve_frontend_dir(apps_p)
    (apps_p / "nk_project.json").write_text(json.dumps({"frontend_dir": "apps/web"}), encoding="utf-8")
    sub_fe = dast_pp._resolve_nk_project_frontend_dir(apps_p)
    (apps_p / "nk_project.json").unlink()
    assert prof["has_frontend"] is True
    assert len(man_sha) == 64
    assert dast_pp.verify_nm_manifest(proj) == (True, "ok")
    assert res_dir_ok == proj
    assert has_py_ok is True
    assert bad_fe_json is None
    assert dast_pp._resolve_nk_project_frontend_dir(proj) is None
    assert abs_fe == apps_p / "apps" / "web"
    assert sub_fe == apps_p / "apps" / "web"
    assert dast_pp.resolve_frontend_dir(apps_p) == apps_p / "apps" / "web"
    assert dast_pp._parse_pkg_json(tmp_path / "no_pkg.json") is None


def test_c047_fuzzer_coverage_traces_and_metrics(tmp_path: Path) -> None:
    """[C-047][C-086][C-087] Verifica coverage traces e parallel pytest metrics."""
    cov_f, cov_raw, junit_p = tmp_path / "cov.json", tmp_path / "cov_raw.json", tmp_path / "j_par.xml"
    cov_f.write_text("{bad", encoding="utf-8")
    bad_tr, bad_tot = dast_ep._parse_coverage_traces(cov_f), dast_ep._read_dast_cov_totals(cov_f)
    cov_f.write_text(json.dumps([{"file_name": "b.py", "line_number": 2, "execution_count": 1}, {"file_name": "a.py", "line_number": 1, "execution_count": 3}]), encoding="utf-8")
    cov_raw.write_text(json.dumps({"totals": {"covered_lines": 9, "num_statements": 10, "covered_branches": 4, "num_branches": 5, "percent_covered": 86.666}}), encoding="utf-8")
    junit_p.write_text('<testsuite tests="2" failures="0" errors="0" skipped="0"/>', encoding="utf-8")
    tr, stmts = dast_ep._parse_coverage_traces(cov_f)
    par_ok = dast_ep._build_parallel_pytest_metrics({"rc": 0, "log_text": "2 passed in 0.1s", "duration_s": 0.1, "workers_used": 2}, junit_p, cov_json_path=cov_raw)
    assert bad_tr == ([], [])
    assert bad_tot == {}
    assert stmts == ["a.py:1", "b.py:2"]
    assert list(map(lambda t: t.statement_id, tr)) == ["a.py:1", "b.py:2"]
    assert dast_ep._read_dast_cov_totals(cov_raw)["combined_coverage_pct"] == 86.67
    assert par_ok["passed"] is True
    assert dast_ep._extract_non_pass_counts({"skipped": 1, "xfailed": 1, "deselected": 1, "failed": 1, "errors": 0}, 0) == (2, 1, 1)
    assert dast_ep._build_parallel_pytest_metrics({"rc": 1, "log_text": "", "timed_out": True, "duration_s": 1.0}, tmp_path / "bad_j.xml")["passed"] is False
    assert dast_ep._build_parallel_pytest_metrics({"rc": 5, "log_text": "no tests ran", "duration_s": 0.1}, tmp_path / "bad_j.xml")["no_tests_collected"] is True


def test_c047_fuzzer_traced_command_and_entry(tmp_path: Path) -> None:
    """[C-047][C-086][C-087] Verifica traced_command, harness script, pythonpath e progress."""
    cov_f = tmp_path / "cov.json"
    sb = tmp_path / "sb_ep"
    (sb / "sub").mkdir(parents=True)
    (sb / "entry.py").write_text("y = 1\n", encoding="utf-8")
    (sb / "x.py").write_text("x = 1\n", encoding="utf-8")
    cmd_t = dast_ep.build_traced_command(sb, [sys.executable, "-u", "-B", "entry.py", "--arg"], "x.py", True, {}, cov_f)
    cmd_abs = dast_ep.build_traced_command(sb, [sys.executable, str(sb / "entry.py"), "-q"], "x.py", True, {}, cov_f)
    cmd_m = dast_ep.build_traced_command(sb, [sys.executable, "-m", "mod"], "x.py", True, {}, cov_f)
    assert Path(cmd_t[4]).resolve() == (sb / "entry.py").resolve()
    assert cmd_t[5:] == ["--arg"]
    assert ast.parse(dast_ep._generate_trace_harness_script()) is not None
    assert dast_ep._resolve_sandbox_pythonpath(sb, "", False) == str(sb)
    assert "-m" in cmd_m
    assert Path(cmd_abs[4]).resolve() == (sb / "entry.py").resolve()
    assert dast_ep._count_dot_progress("..s [100%]") == 2
    assert dast_ep._try_resolve_existing_entry(sb, "entry.py", dast_sfs._resolve_confined_sandbox_path) == (sb / "entry.py").resolve()


def test_c047_async_job_spawn_and_kill_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047][C-086][C-087] Verifica _spawn_win32_job_proc async e _kill_process_tree."""
    class _P:
        pid, returncode = 555, 0
        def kill(self) -> None:
            raise ProcessLookupError("gone")
        async def wait(self) -> int:
            return 0

    async def _run_async() -> Tuple[bool, int]:
        async def _mk(*_a: Any, **_k: Any) -> _P:
            return _P()
        fake_aio = types.SimpleNamespace(subprocess=types.SimpleNamespace(PIPE=-1), create_subprocess_exec=_mk)
        p_ok = await dast_ep._spawn_win32_job_proc(fake_aio, ["py"], tmp_path, {}, 0, -3, [None], lambda: 7, lambda *_: True, lambda *_: True)
        return await dast_ep._kill_proc_async_safe(p_ok), p_ok.pid

    fb_calls: List[int] = []
    fmap = {"sys": types.SimpleNamespace(platform="win32"), "subprocess": types.SimpleNamespace(DEVNULL=-3, run=lambda *_a, **_k: _boom_os("no tk")), "_HAS_PSUTIL": False, "_terminate_process_tree_fallback": lambda p: (fb_calls.append(p), 0)[1]}
    monkeypatch.setattr(dast_ep, "_facade_attr", lambda n, d=None: fmap.get(n, d))
    dast_ep.DASTSandboxRunner()._kill_process_tree(proc=_P())
    assert asyncio.run(_run_async()) == (False, 555)
    assert fb_calls == [555] and dast_ep._is_builder_profile(" builder ") is True
    assert dast_ep._resolve_psutil_proc(True, types.SimpleNamespace(Process=lambda _p: _boom_rt("no")), 10) is None


def test_c047_dast_cli_helpers_and_overlay_mount(c047_dast_cli_mod_ws: Path, tmp_path: Path) -> None:
    """[C-047] Verifica report path, atomic write fail-closed, PoC outcome e mount overlay."""
    ok_p = dast_pkg.write_atomic_dast_report({"ok": True}, tmp_path, explicit_output=tmp_path / "out.json")
    bad_parent = tmp_path / "bad_p"
    bad_parent.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        dast_pkg.write_atomic_dast_report({"ok": False}, tmp_path, explicit_output=bad_parent / "fail.json")
    assert dast_pkg.resolve_dast_report_path(explicit_output=tmp_path).name.startswith("dast_report_")
    assert "l_g4" in dast_pkg.resolve_dast_report_path(tmp_path, lane_id="l_g4", repo_root=tmp_path).name
    assert ok_p.is_file()
    poc = [dast_pkg.classify_poc_outcome(0, "", "", False, False), dast_pkg.classify_poc_outcome(1, "", "", True, False), dast_pkg.classify_poc_outcome(1, "ImportError: missing", "", False, False), dast_pkg.classify_poc_outcome(1, "", "AssertionError: fail", False, False)]
    assert poc == ["REFUTED", "EXPLOIT_CONFIRMED", "HARNESS_ERROR", "EXPLOIT_CONFIRMED"]
    assert dast_pkg._prepare_verify_holdout_args(types.SimpleNamespace(verify_holdout=True, overlay_staging=None, profile="builder", json=False), sys) == 1
    assert dast_pkg._split_shell_quote_aware('"a\\" b" c') == ['a\\" b', "c"]
    with pytest.raises(ValueError):
        dast_pkg._check_shell_wrapper(["-c", "npm", "install"], "sh -c npm install")
    ws_cli = c047_dast_cli_mod_ws
    prod_sc, ho_sc = ws_cli / "scripts" / "p_sc.py", ws_cli / "tests" / "evals" / "h.py"
    with dast_sfs.ShadowSandbox("sb_g4_cli_sc") as sb:
        rel_p, _ = dast_pkg._mount_script_into_overlay(sb, prod_sc, ws_cli, ws_cli / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
        with pytest.raises(ValueError, match="holdout"):
            dast_pkg._mount_script_into_overlay(sb, ho_sc, ws_cli, ws_cli / ".staging", "builder", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
    assert rel_p == "scripts/p_sc.py"
    assert dast_pkg._resolve_script_staging_dir(None, types.SimpleNamespace(staging_dir=str(tmp_path))) == tmp_path.resolve()


def test_c047_dast_cli_main_dispatch(c047_dast_cli_mod_ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Verifica dast_sandbox_runner CLI main() per fe-cmd, script e overlay missing."""
    dsr = load_nk_script_module("dast_sandbox_runner")
    prod_sc = c047_dast_cli_mod_ws / "scripts" / "p_sc.py"
    monkeypatch.setattr(dast_ep, "DASTSandboxRunner", StubDastRunner)
    out_poc = tmp_path / "poc_out.json"
    assert dast_pkg.main(["--fe-cmd", "npm install", "--overlay-staging", str(tmp_path)]) == 2
    assert dast_pkg.main(["--script", str(prod_sc), "--overlay-staging", str(c047_dast_cli_mod_ws), "--profile", "evaluator", "--output", str(out_poc)]) == 0
    assert dast_pkg.main(["--script", str(prod_sc), "--profile", "builder", "--json"]) == 0
    assert dast_pkg.main(["--overlay-staging", str(tmp_path / "absent_ws"), "--json"]) == 1
    assert dsr.main([]) == 0
    capsys.readouterr()
    assert out_poc.is_file()


def test_c048_holdout_verify_locks_and_tampers(c048_hv_pair: Tuple[Path, Path], isolated_ex06_root: Path) -> None:
    """[C-048] Verifica holdout_verify lock pair, governance seal, single entry tampering e holdout_ast_guard."""
    _ = isolated_ex06_root
    prod, sb = c048_hv_pair
    ok_sha = dast_hv.compute_lf_sha256(sb / "tests" / "test_ok.py")
    bad_prof = dast_hv.verify_sandbox_holdouts(prod, sb, "builder", [], [])
    extra_map = {"extra.py": dast_hv.compute_lf_sha256(prod / "scripts" / "extra.py")}
    extra_comb = dast_hv.compute_combined_sha256(extra_map)
    (prod / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": extra_comb}), encoding="utf-8")
    (sb / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": "0" * 64}), encoding="utf-8")
    pair_res = dast_hv._load_and_compare_lock_pair("governance_lock.json", prod / "nk_tracking" / "governance_lock.json", sb / "nk_tracking" / "governance_lock.json")
    (sb / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": extra_comb}), encoding="utf-8")
    write_governance_lock_seal(prod, prod / "nk_tracking" / "governance_lock.json")
    single_res = dast_hv._verify_single_lock_manifest("governance_lock.json", prod, sb, set(), set(), is_mandatory=True)
    assert (bad_prof["passed"], len(pair_res[1]), single_res[0], single_res[4]) == (False, 1, 1, True)
    assert dast_hv._check_single_locked_entry(sb, sb.resolve(), "../../esc.py", ok_sha, set(), set())[2][0].startswith("escaped_lock_path")
    assert dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_ok.py", ok_sha, set(), {"tests/test_ok.py"})[2] == ["deleted_locked:tests/test_ok.py"]
    assert dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_miss.py", ok_sha, set(), set())[2] == ["missing_locked:tests/test_miss.py"]
    assert dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_mod.py", "0" * 64, set(), set())[2] == ["modified_locked:tests/test_mod.py"]
    assert all(any(exp_sub in v for v in dast_hag.compare_test_file_anti_weakening(p_code, s_code, "tests/test_x.py")) for p_code, s_code, exp_sub in _C048_HA_BAD)
    assert all(dast_hag.compare_test_file_anti_weakening(p_code, s_code, "tests/test_x.py") == [] for p_code, s_code in _C048_HA_OK)
    (p_oh2 := prod.parent / "p_oh2").mkdir()
    (s_oh2 := prod.parent / "s_oh2").mkdir()
    (p_oh2 / "miss.json").write_text("{}", encoding="utf-8")
    (s_oh2 / "extra.json").write_text("{", encoding="utf-8")
    (req_sb := prod.parent / "req_sb" / "nk_tracking").mkdir(parents=True)
    (req_sb / "oracle_lock.json").write_text("{", encoding="utf-8")
    (suite_e := prod.parent / "empty_suite").mkdir()
    (suite_bad := prod.parent / "bad_suite").mkdir()
    (suite_bad / "b.json").write_text("{", encoding="utf-8")
    assert len(dast_hv._check_required_holdout_assets(prod.parent / "req_sb")) >= 2
    assert len(dast_hv._collect_holdout_pair_errors(p_oh2, s_oh2, True)) >= 2
    assert len(dast_hv._validate_suite_dir(suite_e, False)) == 1 and len(dast_hv._validate_suite_dir(suite_bad, False)) == 1


def test_c048_holdout_reparse_and_repo_kind(c048_hv_pair: Tuple[Path, Path], tmp_path: Path) -> None:
    """[C-048] Verifica holdout_verify reparse DI, repo kind e lock presence."""
    prod, sb = c048_hv_pair
    sb_ext, hub, oh = tmp_path / "ext_sb", tmp_path / "hub_h", tmp_path / "oh_d"
    for d in (hub / ".agents/skills", hub / "nk_genome", hub / "scripts", sb_ext / "src_app", oh / "nested"):
        d.mkdir(parents=True, exist_ok=True)
    for fp, txt in ((hub / "scripts/tensor_rsi.py", ""), (oh / "nested/h.json", "{}"), (prod / "nk_tracking/empty_files.json", json.dumps({"files": {}, "combined_sha256": "a" * 64})), (sb / "nk_tracking/empty_files.json", json.dumps({"files": {}, "combined_sha256": "a" * 64})), (prod / "nk_tracking/bad_pair.json", "{"), (sb / "nk_tracking/bad_pair.json", "{")):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(txt, encoding="utf-8")
    def _rep_fn(p: Path) -> bool:
        return Path(p).name in ("rep_lk.json", "rep_f.py", "oracle_lock.json")
    rep_lk_p = tmp_path / "rep_lk.json"
    assert dast_hv._is_full_hub_repo(hub) is True
    assert dast_hv._is_external_app_repo(sb_ext) is True
    assert dast_hv._is_external_app_repo(sb_ext, hub) is False
    assert dast_hv._has_nonempty_holdout_dir(tmp_path / "empty_oh_nest") is False
    assert dast_hv._has_nonempty_holdout_dir(oh) is True
    assert dast_hv._is_protected_holdout_path("tests/evals/x.json", False) is True
    assert "Reparse" in str(dast_hv._check_lock_pair_presence("rep_lk.json", rep_lk_p, rep_lk_p, True, reparse_check=_rep_fn)[3][0])
    assert dast_hv._read_lock_dict_safe(rep_lk_p, "x", reparse_check=_rep_fn)[0] is None
    assert "Reparse" in str(dast_hv._verify_prod_extra_lock("x.json", rep_lk_p, prod, {}, Path("."), reparse_check=_rep_fn))
    assert "Reparse" in str(dast_hv._check_prod_extra_entries("g.json", prod.resolve(), Path("."), {"rep_f.py": "a" * 64}, "a" * 64, reparse_check=_rep_fn))
    assert dast_hv._verify_single_lock_manifest("empty_files.json", prod, sb, set(), set())[4] is False
    assert dast_hv._verify_single_lock_manifest("bad_pair.json", prod, sb, set(), set())[4] is False
    assert dast_hv._verify_single_lock_manifest("opt_miss.json", prod, sb, set(), set())[4] is True
    assert dast_hv._resolve_lock_rel_target("oracle_lock.json", None, prod, sb) == Path("tests")
    assert dast_hv._overlaid_lock_result("tests/x.py")[2] == ["overlaid_locked_holdout:tests/x.py"]


def test_c048_holdout_assets_and_pair_errors(tmp_path: Path) -> None:
    """[C-048] Verifica _check_required_holdout_assets, _collect_holdout_pair_errors e _compare_prod_holdout_file."""
    hub = tmp_path / "hub_a"
    (hub / "scripts").mkdir(parents=True)
    p_m, s_m, p_ev, p_ext, p_empty_oh, s_match = tmp_path / "m_oh", tmp_path / "sb_oh_bad", tmp_path / "sb_ev_bad", tmp_path / "ext_req", tmp_path / "empty_oh_d", tmp_path / "s_match_d"
    for d in (p_ev / "nk_tracking" / "benchmark_suite", p_ext / "src_app", p_empty_oh):
        d.mkdir(parents=True, exist_ok=True)
    for fp, txt in ((s_m / "b.json", "{"), (p_ev / "nk_tracking/oracle_lock.json", '{"files":"bad"}'), (p_ev / "tests/evals/skill_golden_eval_set.json", "{"), (p_m / "a.txt", "x"), (s_match / "a.txt", "x"), (p_ext / "nk_tracking/oracle_lock.json", '{"files":{}}')):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(txt, encoding="utf-8")
    assert dast_hv._missing_both_locks_result("x.json", False)[4] is True
    assert "gov" in str(dast_hv._format_prod_extra_err("gov.json", {"passed": False, "status": "err"}))
    assert dast_hv._verify_sandbox_lock_entries(tmp_path / "no_sb", set(), set()) == (0, [], [], [])
    assert dast_hv._check_oracle_holdout_assets(hub, hub) == ["Directory holdout mancante in produzione: nk_tracking/oracle_holdout"]
    assert dast_hv._compare_prod_holdout_file(p_m / "a.txt", p_m, s_m)[1] is not None
    assert len(dast_hv._collect_holdout_pair_errors(p_m, s_m, False)) == 1
    assert len(dast_hv._check_required_holdout_assets(p_ev)) == 3
    assert dast_hv._check_required_holdout_assets(p_ext) == []
    assert dast_hv._compare_prod_holdout_file(p_m / "a.txt", p_m, s_match) == ("a.txt", None)
    assert len(dast_hv._collect_holdout_pair_errors(p_empty_oh, p_empty_oh, True)) == 2
    assert len(dast_hv._check_required_holdout_assets(tmp_path / "absent_sb")) == 3
    assert dast_hv._has_nonempty_holdout_dir(tmp_path / "absent_sb") is False


def test_c048_e2e_audit_sast_reuse_and_pytest_inner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-048][C-047] Verifica SAST HMAC reuse, _exec_sandbox_pytest_inner e _run_pytest_on_sandbox."""
    sast_f = tmp_path / "ast_guard.json"
    sast_miss = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None)["passed"]
    sast_f.write_text("{corrupt", encoding="utf-8")
    sast_corrupt = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None)["passed"]
    sast_f.write_text(json.dumps({"passed": True, "files_scanned": 12, "total_violations": 0, "sast_critical": 0}), encoding="utf-8")
    sast_ok = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None, verify_report_fn=lambda *_a, **_k: (True, "OK"))
    sast_bad = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None, verify_report_fn=lambda *_a, **_k: (False, "BAD_HMAC"))["passed"]
    j_sast, j_tgt = tmp_path / "j_sast", tmp_path / "j_sast_tgt"
    j_tgt.mkdir()
    try:
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(j_tgt), str(j_sast))
        else:
            os.symlink(j_tgt, j_sast)
        sast_rep = dast_ea._try_reuse_signed_sast_report(j_sast, tmp_path, None, None)["passed"]
    finally:
        dast_so.remove_junction_safely(j_sast)
    assert (sast_miss, sast_corrupt, sast_ok["reused_sast_report"], sast_ok["files_checked"], sast_bad, sast_rep) == (False, False, True, 12, False, False)
    sb_pt, bt_dir = tmp_path / "sb_pt", tmp_path / "bt_pt"
    (sb_pt / "tests").mkdir(parents=True)
    bt_dir.mkdir()
    ticks = iter([10.0, 12.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    fake_sys, fake_tm = types.SimpleNamespace(executable=sys.executable), types.SimpleNamespace(perf_counter=lambda: next(ticks))
    def _fake_sub(*_a: Any, **_kw: Any) -> Any:
        return types.SimpleNamespace(returncode=0, stdout="2 passed, 1 deselected", stderr="")
    r_ok = dast_ea._exec_sandbox_pytest_inner(sb_pt, bt_dir, {}, 5.0, _fake_sub, fake_sys, fake_tm, None, norm_prof="builder", stripped_holdouts=["tests/evals"])
    r_ev = dast_ea._exec_sandbox_pytest_inner(sb_pt, bt_dir, {}, 5.0, _fake_sub, fake_sys, fake_tm, None, norm_prof="evaluator", stripped_holdouts=["tests/evals"])
    assert (r_ok["passed"], r_ok["duration_s"], r_ev["passed"]) == (True, 2.5, False)
    sb_empty, raw_bt = tmp_path / "sb_empty", tmp_path / "bt_alias" / os.pardir / "nk_dast_pt_res"
    sb_empty.mkdir()
    (tmp_path / "bt_alias").mkdir()
    (tmp_path / "nk_dast_pt_res").mkdir()
    monkeypatch.setattr(dast_ea.tempfile, "mkdtemp", lambda prefix="": str(raw_bt))
    miss = dast_ea._run_pytest_on_sandbox(sb_empty, {}, 10.0, _fake_sub, fake_sys, fake_tm)
    seen_bt: List[Path] = []
    def _cap_bt(cmd: List[str], **_k: Any) -> Any:
        bt_arg = next(a for a in cmd if a.startswith("--basetemp="))
        seen_bt.append(Path(bt_arg.split("=", 1)[1]))
        return types.SimpleNamespace(returncode=0, stdout="1 passed in 0.01s\n", stderr="")
    res_ok = dast_ea._run_pytest_on_sandbox(sb_pt, {}, 10.0, _cap_bt, fake_sys, fake_tm)
    def _boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("sandbox_boom")
    res_err = dast_ea._run_pytest_on_sandbox(sb_pt, {}, 10.0, _boom, fake_sys, fake_tm)
    assert miss["exit_code"] == 5
    assert (res_ok["passed"], seen_bt[0] == (tmp_path / "nk_dast_pt_res").resolve(), not (tmp_path / "nk_dast_pt_res").exists()) == (True, True, True)
    assert res_err["exit_code"] == -1


def test_c048_e2e_shadow_session_body_and_persist(tmp_path: Path) -> None:
    """[C-048][C-047] Verifica _attach_holdout_verdict, _persist_cached_dast_report, _run_shadow_session_body e probe concorrenti."""
    ho_p: Dict[str, Any] = {}
    dast_ea._attach_holdout_verdict(ho_p, {"passed": True}, True)
    rej_hp = dast_ea._reject_invalid_holdout_profile(tmp_path, "builder", 0.0, types.SimpleNamespace(perf_counter=lambda: 1.0))
    cached_rep = dast_ea._persist_cached_dast_report({"passed": True, "status": "PASS", "report_file": str(tmp_path / "wrong.json")}, lambda p, *_a, **_k: str(tmp_path / "saved.json"), tmp_path, tmp_path, "l1")
    assert ho_p.get("f_holdout") == 0 and rej_hp["passed"] is False
    assert "saved.json" in str(cached_rep.get("report_file"))
    assert bool(dast_ea._single_proc_cov_args(tmp_path, tmp_path, {}, True, tmp_path / "c.json")[0]) is True
    assert dast_ep._build_sandbox_pytest_args("builder", ["tests/evals"])[0] == "-q"
    ws_sh = tmp_path / "ws_shadow"
    (ws_sh / "scripts").mkdir(parents=True)
    (ws_sh / "tests").mkdir(parents=True)
    (ws_sh / ".staging").mkdir(parents=True)
    (ws_sh / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (ws_sh / "tests" / "test_a.py").write_text("def test_a(): assert True\n", encoding="utf-8")
    sh_res = dast_ea._run_shadow_session_body(ws_sh, ws_sh / ".staging", "evaluator", None, True, False, True, 5.0, dast_sfs.ShadowSandbox, lambda *_a, **_kw: types.SimpleNamespace(returncode=0, stdout="2 passed in 0.1s", stderr=""), lambda: {}, types.SimpleNamespace(executable=sys.executable), types.SimpleNamespace(perf_counter=lambda: 1.0), verify_holdouts_fn=lambda *_a, **_k: {"executed": True, "passed": True})
    assert sh_res[6]["passed"] is True
    b_pt, b_ap = threading.Barrier(2, timeout=2.0), threading.Barrier(2, timeout=2.0)
    assert dast_ep._run_probes_concurrent(lambda: (b_pt.wait(), {"k": 1})[1], lambda: (b_pt.wait(), {"p": 1})[1], None) == ({"k": 1}, {"p": 1}, None)
    assert dast_ep._run_probes_concurrent(lambda: (b_ap.wait(), {"k": 2})[1], None, lambda: (b_ap.wait(), {"s": "OK"})[1]) == ({"k": 2}, {"executed": False, "passed": True}, {"s": "OK"})
    ex_conc, ex_empty = {}, {}
    res_b1 = dast_ep._run_probes_concurrent_bridge(lambda: {"ok": 1}, lambda: {"ok": 2}, lambda: {"status": "PASS"}, ex_conc)
    res_b2 = dast_ep._run_probes_concurrent_bridge(lambda: {"ok": 3}, None, None, ex_empty)
    assert res_b1 == ({"ok": 1}, {"ok": 2}) and ex_conc["appsec"]["status"] == "PASS"
    assert res_b2[1] == {"executed": False, "passed": True} and not ex_empty
    assert dast_ea._compute_appsec_probe_if_needed(ws_sh, False, False, True) is None
    assert dast_ea._compute_appsec_probe_if_needed(ws_sh, True, True, False) is None
    assert dast_ea._select_sequential_ast_res(ws_sh, ws_sh, {}, 5.0, False, lambda *a, **k: None, sys, None, ws_sh, None, None, None) == {"executed": False, "passed": True}


def test_c049_qbm_check_only_gate_and_mutating_denial() -> None:
    """[C-049] Consente quality_baseline_manager.py --check-only su repo esterno e nega mutazioni."""
    ext_repo = r"G:\Il mio Drive\NK Proget\Locale\NK-Cloud-Platform"
    bl_file = ext_repo + r"\nk_tracking\quality_baseline.json"
    qbm = "scripts/quality_baseline_manager.py"
    ro_cmd = f'python -B -u {qbm} --check-only --file "{bl_file}" --json'
    mut_cmds = (
        f'python -B -u {qbm} --file "{bl_file}" --update',
        f'python -B -u {qbm} --check-only --update --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --recalibrate --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --allow-ratchet-down --file "{bl_file}"',
        f'python -B -u {qbm} update "{bl_file}" --check-only',
        f'python -B -u {qbm} --check-only --live --file "{bl_file}" --out-report "%TEMP%\\out.json"',
        f'python -B -u {qbm} --check-only --live --out-report "{ext_repo}\\src_app\\pwn.json"',
        f'python -B -u {qbm} --file "{bl_file}" --json',
    )
    assert _is_authorized_script_invocation(ro_cmd, WORKSPACE_ROOT) is True
    assert _seg_has_unauthorized_write(ro_cmd, WORKSPACE_ROOT) is False
    assert all(not _is_authorized_script_invocation(c, WORKSPACE_ROOT) for c in mut_cmds) is True
    assert all(_seg_has_unauthorized_write(c, WORKSPACE_ROOT) for c in mut_cmds) is True


def test_c049_external_app_tier_classification(tmp_path: Path) -> None:
    """[C-049][S-ADR-04] Classifica TIER_A app, TIER_C infra/config e TIER_B baseline/tests su repo esterno."""
    ext_root = tmp_path / "NK Proget" / "Locale" / "Sample-App"
    (ext_root / "src_app").mkdir(parents=True)
    tier_a = ["src_app/main.py", "components/Nav.tsx", "lib/util.ts", "pages/index.tsx", "public/logo.svg", "static/app.css", "assets/hero.png", "docs/guide.md", "active.json", ".gitignore"]
    tier_c = ["deploy/docker-compose.yml", "scripts/check_parity.py", ".github/workflows/ci_pre_beta.yml", "Dockerfile", "requirements.txt", "pytest.ini", "package.json", "next.config.mjs"]
    tier_b = ["nk_tracking/quality_baseline.json", "tests/test_app.py"]
    res_a, res_c, res_b = classify_staging_tier(ext_root, tier_a), classify_staging_tier(ext_root, tier_c), classify_staging_tier(ext_root, tier_b)
    assert (res_a["effective_tier"], sorted(res_a["tier_a_paths"]) == sorted(tier_a), res_a["tier_b_paths"], res_a["tier_c_paths"]) == ("TIER_A", True, [], [])
    assert (res_c["effective_tier"], sorted(res_c["tier_c_paths"]) == sorted(tier_c)) == ("TIER_C", True)
    assert (res_b["effective_tier"], sorted(res_b["tier_b_paths"]) == sorted(tier_b)) == ("TIER_B", True)


def test_c049_platform_runner_coverage_and_timeout_alias(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-049] Verifica alias CLI --with-coverage -> coverage=True e timeout default 300.0s vs 180.0s."""
    captured: Dict[str, Any] = {}

    def _fake_runner(**kw: Any) -> Dict[str, Any]:
        captured.update(kw)
        return {"status": "PASS", "exit_code": 0, "success": True, "passed": 1, "failed": 0, "errors": 0, "skipped": 0, "deselected": 0, "duration_s": 0.1, "log_file": str(tmp_path / "run.log"), "tail": ""}

    ns_cov = types.SimpleNamespace(timeout=None, coverage=True, overlay_staging=False, lane_id=None, use_evidence_cache=False, no_cache=True, verify_holdout=False)
    run_pytest_isolated_with_cache(ns_cov, WORKSPACE_ROOT, ("tests/test_x.py",), ("-q",), _fake_runner)
    cov_pair = (captured["timeout_sec"], captured["coverage"])
    ns_nocov = types.SimpleNamespace(timeout=None, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=False, no_cache=True, verify_holdout=False)
    run_pytest_isolated_with_cache(ns_nocov, WORKSPACE_ROOT, ("tests/test_x.py",), ("-q",), _fake_runner)
    nocov_pair = (captured["timeout_sec"], captured["coverage"])

    seen_args: Dict[str, Any] = {}
    monkeypatch.setattr(pr_mod, "_run_pytest_isolated_cli", lambda a: (seen_args.update(vars(a)) or 0))
    rc = pr_mod.main(["--pytest-isolated", "--with-coverage"])
    assert cov_pair == (300.0, True)
    assert nocov_pair == (180.0, False)
    assert rc == 0 and seen_args.get("coverage") is True and callable(run_detached_pytest)


def test_wv4_appsec_doctor_check_json_and_table(capsys: pytest.CaptureFixture[str]) -> None:
    """[W-V4] Verifica nk_appsec_doctor --check JSON/tabella italiana, --strict e semgrep Windows/POSIX."""
    doc = load_nk_script_module("nk_appsec_doctor")
    all_bins = {"bandit": "/b/bandit", "pip-audit": "/b/pip-audit", "gitleaks": "/b/gitleaks", "semgrep": "/b/semgrep", "ruff": "/b/ruff", "mypy": "/b/mypy", "eslint": "/b/eslint", "tsc": "/b/tsc", "npm": "/b/npm"}
    rc_ok = doc.main(["--check", "--strict", "--json"], which_fn=all_bins.get, os_name="posix")
    pay_ok = json.loads(capsys.readouterr().out)
    assert (rc_ok, pay_ok["status"], pay_ok["passed"], pay_ok["missing_core"]) == (0, "PASS", True, [])

    win_bins = {"bandit": "C:\\b.exe", "pip-audit": "C:\\p.exe", "wsl": "C:\\wsl.exe"}
    rc_miss = doc.main(["--check", "--strict"], which_fn=win_bins.get, os_name="nt")
    tbl = capsys.readouterr().out
    rc_non_strict = doc.main(["--check", "--json"], which_fn=win_bins.get, os_name="nt")
    pay_win = json.loads(capsys.readouterr().out)
    assert (rc_miss, rc_non_strict, pay_win["status"], pay_win["wsl_available"]) == (1, 0, "UNVERIFIED", True)
    assert ("NK AppSec Doctor" in tbl, pay_win["core"]["semgrep"]["reason"], pay_win["core"]["gitleaks"]["reason"]) == (True, "UNSUPPORTED_OS_WINDOWS", "binary_missing")


def test_wv4_appsec_doctor_install_fail_closed_and_dry_run(capsys: pytest.CaptureFixture[str]) -> None:
    """[W-V4] Verifica gate fail-closed exit 2 (headless/no-confirm) e --dry-run su nk_appsec_doctor."""
    doc = load_nk_script_module("nk_appsec_doctor")
    ran: List[Any] = []
    rc_headless = doc.main(["--install", "--confirm-install", "--json"], which_fn=lambda _x: None, run_fn=lambda c, **_k: ran.append(c), os_name="nt", isatty_fn=lambda: False)
    out_hl = json.loads(capsys.readouterr().out)
    assert (rc_headless, out_hl["status"], ran) == (2, "BLOCKED", [])

    rc_noconf = doc.main(["--install", "--json"], which_fn=lambda _x: None, run_fn=lambda c, **_k: ran.append(c), os_name="nt", isatty_fn=lambda: True)
    out_nc = json.loads(capsys.readouterr().out)
    assert (rc_noconf, out_nc["status"], ran) == (2, "BLOCKED", [])

    rc_dry = doc.main(["--install", "--confirm-install", "--dry-run", "--json"], which_fn=lambda name: "C:\\winget.exe" if name in ("winget", "wsl") else None, run_fn=lambda c, **_k: ran.append(c), os_name="nt", isatty_fn=lambda: True)
    out_dry = json.loads(capsys.readouterr().out)
    assert (rc_dry, out_dry["status"], len(out_dry["install"]["planned_commands"]) == 2, ran) == (0, "DRY_RUN", True, [])


def test_wv4_appsec_doctor_install_di_execution(capsys: pytest.CaptureFixture[str]) -> None:
    """[W-V4] Verifica esecuzione DI --install --confirm-install per pip, winget, WSL/POSIX senza install reali."""
    doc = load_nk_script_module("nk_appsec_doctor")
    cmds_ok: List[List[str]] = []

    def _run_ok(cmd: List[str], **_k: Any) -> Any:
        cmds_ok.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    rep_win = doc.check_appsec_environment(which_fn=lambda n: "C:\\wsl.exe" if n in ("wsl", "winget") else None, os_name="nt")
    res_win = doc.install_appsec_tools(rep_win, confirm_install=True, which_fn=lambda n: "C:\\winget.exe" if n == "winget" else None, run_fn=_run_ok, isatty_fn=lambda: True, python_exe="py.exe")
    assert (res_win["exit_code"], res_win["status"], res_win["passed"], len(cmds_ok), any("WSL" in n for n in res_win["notes"])) == (0, "UNVERIFIED", None, 2, True)

    rc_fail = doc.main(
        ["--install", "--confirm-install"],
        which_fn=lambda n: None if n != "bandit" else "/b/bandit",
        run_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 1, "", "err"),
        os_name="posix",
        isatty_fn=lambda: True,
    )
    txt_fail = capsys.readouterr().out
    assert (rc_fail, "Installazione: FAIL" in txt_fail) == (1, True)


def test_wv4_appsec_doctor_branch_edges_and_nothing_to_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W-V4] Copre branch POSIX gitleaks/semgrep, nothing_to_install e _default_is_interactive fail-closed."""
    doc = load_nk_script_module("nk_appsec_doctor")
    rep_all = doc.check_appsec_environment(which_fn=lambda n: f"/usr/bin/{n}", os_name="posix")
    res_none = doc.install_appsec_tools(rep_all, confirm_install=True, isatty_fn=lambda: True)
    res_tty_def = doc.install_appsec_tools(rep_all, confirm_install=True, isatty_fn=None)
    assert (res_none["status"], res_none["reason"], res_tty_def["exit_code"]) == ("PASS", "nothing_to_install", 2)

    rep_posix = doc.check_appsec_environment(which_fn=lambda n: None if n == "gitleaks" else f"/usr/bin/{n}", os_name="posix")
    res_git_note = doc.install_appsec_tools(rep_posix, confirm_install=True, which_fn=lambda _n: None, isatty_fn=lambda: True)
    assert (res_git_note["status"], res_git_note["passed"], len(res_git_note["notes"])) == ("UNVERIFIED", None, 1)
    seen_t: List[bool] = []
    def _rec_scan(*_a: Any, **_k: Any) -> Dict[str, Any]:
        seen_t.append(threading.current_thread() is threading.main_thread())
        return {"executed": False, "status": "PASS"}
    with monkeypatch.context() as mp:
        mp.setattr(agv_appsec, "_run_single_external_scanner", _rec_scan)
        with monkeypatch.context() as mp_sub:
            mp_sub.setattr(agv_appsec.subprocess, "run", lambda *_a, **_k: None)
            agv_appsec._exec_scanners_map(tmp_path, None, lambda *_a, **_k: None, 5.0)
        mp.setattr(agv_appsec.shutil, "which", lambda _n: None)
        agv_appsec._exec_scanners_map(tmp_path, None, lambda *_a, **_k: None, 5.0)
    assert len(seen_t) == 2 * len(agv_appsec._EXTERNAL_SCANNERS) and all(seen_t)


def test_c045_qd_transitive_helpers_exemptions_and_lazy_getattr() -> None:
    """[C-045] Verify cyclic transitive helper resolution, anti-megatest exemptions, lazy __getattr__ and dead_code_guard prefilter."""
    from _internal.ast_guard_validator import dead_code_guard as agv_dcg

    h_src = "def _h1():\n    return _h2() + _h3()\ndef _h2():\n    return _h3() + _h1()\ndef _h3():\n    return 1\n"
    helpers = qd_rules._collect_local_helpers(ast.parse(h_src), h_src.splitlines())
    assert qd_rules._collect_transitive_helpers({"_h1"}, helpers) == {"_h1", "_h2", "_h3"}
    mod_src = (
        "import pytest\n"
        "@pytest.fixture\ndef fx():\n    return 1\n"
        "def _bad_h(x):\n    assert x == 1\n"
        "class TestA:\n    def test_m(self, fx):\n        _bad_h(fx)\n        assert fx == 1\n"
    )
    viols = qd_rules.check_test_file_anti_megatest(
        ast.parse(mod_src), mod_src, ".staging/tests/test_x.py",
        exemptions=["bad_no_colons", "tests/test_x.py::TestA::test_m", "tests/test_x.py::_bad_h"],
    )
    assert viols == []
    assert callable(qd_rules.find_silent_except_handlers)
    with pytest.raises(AttributeError):
        getattr(qd_rules, "_NO_SUCH_QD_ATTR_XYZ")
    assert agv_dcg.find_dead_new_code_violations([(Path("scripts/a.py"), "def f():\n    return 1\n", "def f():\n    return 2\n")]) == []
    dead_v = agv_dcg.find_dead_new_code_violations([(Path("scripts/a.py"), "def f():\n    return 1\n", "def f():\n    return 1\ndef unused_pub():\n    return 2\n")])
    assert len(dead_v) == 1 and dead_v[0].symbol_name == "unused_pub"
    assert agv_dcg.find_dead_new_code_violations([(Path("tests/t.py"), "def f(): pass\n", "def g(): pass\n")]) == []
    assert len(agv_dcg._collect_dead_new_viols_for_defs(ast.parse("def f(): pass\ndef g(): pass\n"), ast.parse("def f(): pass\n"), "scripts/a.py", "scripts/a.py", {})) == 1
    assert agv_dcg._collect_dead_new_viols_for_defs(ast.parse("def f(): pass\n"), ast.parse("def f(): pass\n"), "scripts/a.py", "scripts/a.py", {}) == []