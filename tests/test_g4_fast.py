# -*- coding: utf-8 -*-
"""Suite Fast Grid-G4 (C-041..C-045, C-047, C-049) per AST Guard, DAST FS e Oracle L3."""

from __future__ import annotations

import ast
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, List

import pytest

from tests.conftest import (
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

pytestmark = [pytest.mark.fast, pytest.mark.grid_g4]


def _c042_scan(scope_cls: Any, code: str) -> str:
    """Esegue ScopeIntegrityChecker restituendo i messaggi uniti."""
    chk = scope_cls(global_names=set())
    chk.visit(ast.parse(code))
    return "\n".join(v.message for v in chk.violations)


def _c043_scan(sast_cls: Any, code: str, target_file: str = "<target>") -> List[str]:
    """Esegue SASTConstructChecker restituendo i simboli violati."""
    chk = sast_cls(target_file=target_file)
    chk.visit(ast.parse(code))
    return [v.symbol_name or "" for v in chk.violations]


def _c044_complex_body(branches: int, depth: int) -> str:
    """Genera sorgente Python con CC = 1 + branches e nesting = depth."""
    lines = ["def work(x: int) -> int:"]
    for idx in range(branches):
        lines.extend([f"    if x == {idx}:", f"        return {idx}"])
    cur = "    "
    for d in range(depth):
        lines.append(f"{cur}if x > {d}:")
        cur += "    "
    lines.append(f"{cur}return x")
    return "\n".join(lines) + "\n"


def _c045_megatest_sample() -> str:
    """Costruisce sorgente test sintetica che viola tutte le 6 regole Anti-Megatest."""
    ifs = "\n".join(f"    if x == {i}:\n        y += 1" for i in range(6))
    nest = "    if x:\n        if x > 1:\n            if x > 2:\n                y = 1\n"
    locs = "\n".join(f"    v{i} = {i}" for i in range(62))
    asserts_16 = "\n".join("    assert (a, b) == (1, 2)" for _ in range(8))
    helper_big = "def _assert_big(v):\n" + "\n".join(f"    a{i} = {i}" for i in range(82)) + "\n"
    fanout = "\n".join(f"    load_nk_script_module('m{i}')" for i in range(4))
    params = ", ".join(str(i) for i in range(9))
    return (
        f"{helper_big}"
        f"def test_rules(x, a, b):\n    y = 0\n{ifs}\n{nest}\n{locs}\n{asserts_16}\n"
        f"    _assert_big(x)\n{fanout}\n    pytest.skip('no')\n"
        f"@pytest.mark.parametrize('p', [{params}])\ndef test_p(p):\n    assert p >= 0\n"
    )


def _check_c044_quality_ratchet(qd_mod: Any) -> None:
    """Verifica rami e soglie di quality_diff_checker.py per coverage/mutation >= 0.85."""
    pre_ok = "def f(x: int) -> int:\n    return x\n"
    post_ex = "def f(x: int) -> int:\n    if x < 0:\n        return 0\n    return x\n"
    assert qd_mod.check_python_quality_diff(pre_ok, post_ex, "scripts/m.py") == []
    assert qd_mod.check_python_quality_diff(pre_ok, pre_ok, "scripts/m.py") == []
    post_reg = (
        "def f(x: int) -> int:\n    if x == 1:\n        if x > 0:\n            return 1\n"
        "    if x == 2:\n        return 2\n    if x == 3:\n        return 3\n"
        "    try:\n        return x\n    except Exception:\n        pass\n"
    )
    reg_v = qd_mod.check_python_quality_diff(pre_ok, post_reg, "scripts/m.py")
    assert [v.rule_id for v in reg_v] == ["QD-CC-REGRESSION", "QD-NESTING-REGRESSION", "QD-SILENT-EXCEPT"]
    assert qd_mod.compute_file_delta_cc(pre_ok, post_reg) == 5
    assert qd_mod.compute_file_delta_cc("def bad(:", "def ok(): pass") == 0
    assert qd_mod.check_python_quality_diff("", _c044_complex_body(10, 4), "scripts/ok.py") == []
    lim_bad = _c044_complex_body(10, 5) + "    try:\n        pass\n    except BaseException:\n        ...\n"
    bad_v = qd_mod.check_python_quality_diff("", lim_bad, "scripts/bad.py")
    assert [(v.rule_id, v.severity) for v in bad_v] == [
        ("QD-CC-LIMIT", "MEDIUM"), ("QD-NESTING-LIMIT", "MEDIUM"), ("QD-SILENT-EXCEPT", "HIGH"),
    ]
    assert qd_mod.check_python_quality_diff("def a(): pass", "def b(:", "scripts/s.py")[0].rule_id == "QD-SYNTAX-ERROR"
    assert qd_mod.check_python_quality_diff("def a(:", "def b(): pass", "scripts/s.py")[0].rule_id == "QD-SYNTAX-ERROR"


def _check_c044_allowed_and_frontend(qd_mod: Any, fe_mod: Any, tmp_path: Path) -> None:
    """Verifica glob segment-aware, scope-creep staging e lexer frontend JS/CSS."""
    stg = tmp_path / "stg"
    (stg / "scripts" / "__pycache__").mkdir(parents=True)
    ok_py, bad_py, keep_f = stg / "scripts" / "a.py", stg / "rogue.txt", stg / ".gitkeep"
    sub_py = stg / "tests" / "unit" / "test_x.py"
    sub_py.parent.mkdir(parents=True)
    cache_py = stg / "scripts" / "__pycache__" / "c.py"
    for p in (ok_py, sub_py, bad_py, keep_f, cache_py):
        p.write_text("x = 1\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    assert qd_mod.check_allowed_files([ok_py], stg, []) == []
    creep = qd_mod.check_allowed_files(
        [ok_py, sub_py, keep_f, cache_py, bad_py, outside], stg, ["scripts/", "tests/**/test_?.py"]
    )
    assert [(v.rule_id, v.file_path) for v in creep] == [
        ("QD-SCOPE-CREEP", "rogue.txt"), ("QD-SCOPE-CREEP", outside.as_posix()),
    ]
    js_pre = "const legacy = x as any;\n"
    js_post = "const legacy = x as any;\nconst re = /a\\/b/g;\n// @ts-ignore\nconst bad = eval('1');\n"
    assert [v.rule_id for v in fe_mod.scan_frontend_code(js_post, "src/app.tsx", pre_code=js_pre)] == [
        "FE-TS-BYPASS", "FE-DYNAMIC-EXEC",
    ]
    css_code = ":root { --ok: #fff; }\n.bad { background: url('javascript:alert(1)'); color: #abc; }\n"
    assert [v.rule_id for v in fe_mod.scan_frontend_code(css_code, "src/style.css")] == [
        "FE-CSS-UNSAFE-URL", "FE-INLINE-HEX",
    ]


def test_c041_signature_preservation_and_pep695_union_normalization() -> None:
    """C-041: Verifica conservazione firme C1..C6 e normalizzazione Union/PEP695."""
    val_mod = load_script_by_relpath("c041_val", "scripts/_internal/ast_guard_validator/validator.py")
    sig_mod = load_script_by_relpath("c041_sig", "scripts/_internal/ast_guard_validator/signature_collector.py")
    pre_ok = "from typing import List, Optional\ndef api(x: Optional[List[int]], /, y: int = 1) -> str | None:\n    return None\n"
    post_ok = "from typing import Union\ndef api(x: list[int] | None, /, y: int = 1, *, z: bool = False) -> Union[str, None]:\n    return None\n"
    rep_ok = val_mod.ASTGuardValidator.validate_code_edit(pre_ok, post_ok)
    assert rep_ok.is_valid is True
    pre_bad = "class Base:\n    pass\nclass Svc(Base):\n    async def run(self, a: int, *args, **kw) -> int:\n        return a\n"
    post_bad = "class Svc:\n    def run(self, b: str) -> str:\n        return b\n"
    rep_bad = val_mod.ASTGuardValidator.validate_code_edit(pre_bad, post_bad)
    v_types = {v.violation_type.value for v in rep_bad.violations}
    assert rep_bad.is_valid is False
    assert "SIGNATURE_MUTATION" in v_types
    assert "TYPE_MISMATCH" in v_types
    rep_del = val_mod.ASTGuardValidator.validate_code_edit("def gone() -> int:\n    return 1\n", "x = 1\n")
    assert rep_del.violations[0].violation_type.value == "UNAUTHORIZED_DELETION"
    col = sig_mod.SignatureCollector()
    col.visit(ast.parse("type Alias[T] = list[T]\nclass Box:\n    @property\n    def val(self) -> int:\n        return 1\n    @val.setter\n    def val(self, v: int) -> None:\n        pass\n"))
    assert "Alias" in col.defined_globals
    assert "Box.val" in col.signatures
    assert "Box.val[setter]" in col.signatures


def test_c042_legb_scope_walrus_and_post_del_unbound() -> None:
    """C-042: Verifica integrita scope LEGB, walrus comprehension e blocco post-del."""
    sc_mod = load_script_by_relpath("c042_scope", "scripts/_internal/ast_guard_validator/scope_checker.py")
    valid_src = (
        "G = 10\n"
        "def outer(flag: bool) -> int:\n"
        "    items = [last := i for i in range(3)]\n"
        "    acc = last + len(items)\n"
        "    if flag:\n        tmp = 1\n    else:\n        tmp = 2\n"
        "    def inner() -> int:\n        nonlocal acc\n        acc += tmp\n        return acc + G\n"
        "    del tmp\n    tmp = 5\n    return inner() + tmp\n"
    )
    assert _c042_scan(sc_mod.ScopeIntegrityChecker, valid_src) == ""
    assert "after 'del x'" in _c042_scan(sc_mod.ScopeIntegrityChecker, "def f():\n    x = 1\n    del x\n    return x\n")
    assert "UnboundLocalError" in _c042_scan(sc_mod.ScopeIntegrityChecker, "def f():\n    y = val\n    val = 1\n    return y\n")
    assert "augmented assignment" in _c042_scan(sc_mod.ScopeIntegrityChecker, "def f():\n    cnt += 1\n")
    assert "missing_sym" in _c042_scan(sc_mod.ScopeIntegrityChecker, "def f():\n    return missing_sym\n")


def test_c043_sast_evasion_matrix_alias_taint_and_sqli() -> None:
    """C-043: Verifica matrice evasione SAST, alias taint SQL 1-hop e blocchi Zero-Mock."""
    sast_mod = load_script_by_relpath("c043_sast", "scripts/_internal/ast_guard_validator/sast_checker.py")
    assert "os.system" in _c043_scan(sast_mod.SASTConstructChecker, "from os import system as sh\nsh('id')\n")
    assert "importlib.import_module" in _c043_scan(sast_mod.SASTConstructChecker, "import importlib\nimportlib.import_module('so'[::-1])\n")
    assert "execute" in _c043_scan(sast_mod.SASTConstructChecker, "def q(cur, uid):\n    sql = f'SELECT * FROM u WHERE id={uid}'\n    cur.execute(sql)\n")
    assert "MagicMock" in _c043_scan(sast_mod.SASTConstructChecker, "from unittest.mock import MagicMock\n")
    assert "subprocess.run" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['ok'], shell=True)\n")
    clean_hits = _c043_scan(
        sast_mod.SASTConstructChecker,
        "import ctypes, subprocess\nctypes.WinDLL('kernel32', use_last_error=True)\nsubprocess.run(['ok'], shell=False)\n",
    )
    assert clean_hits == []


def test_c044_quality_diff_ratchet_and_frontend_lexer(tmp_path: Path) -> None:
    """C-044: Verifica ratchet CC/nesting/except/allowed-files e lexer frontend."""
    qd_mod = load_script_by_relpath("c044_qd", "scripts/_internal/ast_guard_validator/quality_diff_checker.py")
    fe_mod = load_script_by_relpath("c044_fe", "scripts/_internal/ast_guard_validator/frontend_static_checker.py")
    _check_c044_quality_ratchet(qd_mod)
    _check_c044_allowed_and_frontend(qd_mod, fe_mod, tmp_path)
    taut_v = qd_mod.check_python_quality_diff(
        "def test_x():\n    assert 1 == 2\n",
        "def test_x():\n    assert 1 == 2\n    assert True\n",
        "tests/test_sample.py",
    )
    assert taut_v[0].rule_id == "QD-TAUTOLOGICAL-ASSERT"
    zero_v = qd_mod.check_python_quality_diff("", "def test_empty():\n    x = 1\n", "tests/test_sample.py")
    assert zero_v[0].rule_id == "QD-ZERO-ASSERT-TEST"
    rep = qd_mod.QualityDiffReport(passed=True, files_checked=1)
    assert rep.passed is True


def test_c045_anti_megatest_six_rules_and_exemptions() -> None:
    """C-045: Verifica tutte e 6 le regole AST Anti-Megatest, parametrize/skip e esenzioni."""
    am_mod = load_script_by_relpath("c045_am", "scripts/_internal/ast_guard_validator/test_anti_megatest_rules.py")
    assert am_mod.is_canonical_grid_test_path("tests/test_g4_fast.py") is True
    assert am_mod.is_canonical_grid_test_path("tests/test_misc.py") is False
    bad_src = _c045_megatest_sample()
    viols = am_mod.check_test_file_anti_megatest(ast.parse(bad_src), bad_src, "tests/test_g4_fast.py")
    rule_ids = {v.rule_id for v in viols}
    expected = {
        "QD-TEST-CONTROL-CC", "QD-TEST-NESTING", "QD-TEST-EFF-LOC",
        "QD-TEST-ASSERT-BUDGET", "QD-TEST-HELPER-BUDGET",
        "QD-TEST-FANOUT-L1", "QD-TEST-PARAM-LIMIT", "QD-TEST-FORBIDDEN-CONSTRUCT",
    }
    assert expected.issubset(rule_ids)
    ex_viols = am_mod.check_test_file_anti_megatest(
        ast.parse(bad_src), bad_src, "tests/test_g4_fast.py",
        exemptions=("::test_rules", "::test_p"),
    )
    assert ex_viols == []


def test_c047_sandbox_fs_env_sanitization_and_win32_job(isolated_nk_env: Path) -> None:
    """C-047: Verifica sanitizzazione env, confinamento path e Win32 JobObject DAST."""
    load_nk_script_module("dast_sandbox_runner")
    sb_mod = importlib.import_module("_internal.dast_sandbox_runner.sandbox_fs")
    job_mod = importlib.import_module("_internal.dast_sandbox_runner.win32_job")
    env = sb_mod._build_sanitized_sandbox_env(
        {"API_KEY": "sec", "NK_ALLOW_GOVERNANCE_OVERRIDE": "1", "SAFE_OPT": "ok"}
    )
    assert "API_KEY" not in env
    assert "NK_ALLOW_GOVERNANCE_OVERRIDE" not in env
    assert env["SAFE_OPT"] == "ok"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    with pytest.raises(ValueError):
        sb_mod._validate_sandbox_id("../bad")
    sb = sb_mod.ShadowSandbox("sb_g4_fast_ok")
    sb_dir = sb.create()
    assert sb.write_file("pkg/mod.py", "VAL = 1\n").is_file()
    with pytest.raises(ValueError):
        sb.write_file("../escape.txt", "x")
    with pytest.raises(ValueError):
        sb.write_file("C:\\escape.txt", "x")
    sb.cleanup()
    assert not sb_dir.exists()
    assert job_mod._assign_pid_to_job(0, 0) is False
    assert job_mod._terminate_process_tree_fallback(0) == 0
    if sys.platform == "win32":
        h_job = job_mod._create_kill_on_close_job()
        assert isinstance(h_job, int)
        assert h_job > 0
        job_mod._close_job_handle_safe(h_job)
        assert job_mod._get_process_memory_rss(os.getpid()) > 0


def test_c049_oracle_evaluator_l3_dom_lfi_and_cli(isolated_nk_env: Path, tmp_path: Path) -> None:
    """C-049: Verifica oracle_evaluator_l3 DOM HTML5, expectations JSON/MD e guardia anti-LFI."""
    ora_mod = load_nk_script_module("oracle_evaluator_l3")
    ev = ora_mod.DOMOracleEvaluator()
    rep_ok = ev.evaluate_deltas(
        "<div><p>First</p><p>Second</p><hr></div>",
        "<div><p>First<p>Second<hr/></div>",
    )
    assert rep_ok.verdict == "PASS"
    rep_fail = ev.evaluate_deltas("<div id='a'><span>ok</span></div>", "<div id='b'><p>no</p></div>")
    assert rep_fail.verdict == "FAIL"
    rep_json = ev.evaluate_deltas(
        '{"required_tags":["main"],"required_ids":["app"],"required_texts":["Ready"]}',
        "<main id='app'>Ready</main>",
    )
    assert rep_json.verdict == "PASS"
    with pytest.raises(ValueError):
        ora_mod.resolve_html_source("../secret.html")
    with pytest.raises(ValueError):
        ora_mod.resolve_html_source("\\\\server\\share\\x.html")
    with pytest.raises(ValueError):
        ora_mod.resolve_html_source(str(tmp_path / "secret.env"))
    html_p, exp_p = tmp_path / "actual.html", tmp_path / "expected.html"
    html_p.write_text("<main id='app'>Ready</main>", encoding="utf-8")
    exp_p.write_text("<main id='app'>Ready</main>", encoding="utf-8")
    rc_self, _, _ = call_script_main_captured(ora_mod, ["--html-file", str(html_p), "--json"])
    assert rc_self == 2
    rc_ok, out_ok, _ = call_script_main_captured(
        ora_mod, ["--expected-file", str(exp_p), "--html-file", str(html_p), "--root", str(tmp_path), "--json"]
    )
    assert rc_ok == 0
    assert '"verdict": "PASS"' in out_ok


def _eval_ast_expr(expr: str) -> ast.AST:
    """Parsa una singola espressione AST per i test di sast_expr_eval."""
    return ast.parse(expr, mode="eval").body


def test_g4_sast_expr_eval_and_reexports_branches(tmp_path: Path) -> None:
    """Copre rami di sast_expr_eval.py (folding/truthy/falsy/traversal) e reexports.py."""
    from _internal.ast_guard_validator import models, reexports, sast_checker, sast_expr_eval

    chk = sast_checker.SASTConstructChecker()
    chk._const_str_vars, chk._const_truthy_vars, chk._const_falsy_vars = {"s": "ab"}, {"t": True}, {"f"}
    assert (sast_expr_eval.eval_int_or_none(_eval_ast_expr("-3")), sast_expr_eval.eval_const_mult_str(chk, _eval_ast_expr("s * 2"))) == ((True, -3), "abab")
    assert sast_expr_eval.eval_const_mult_str(chk, _eval_ast_expr("s * 5000")) is None
    for expr in ("not []", "not (1 == 2)", "-1", "True or False", "1 if True else 0", "bool(1)", "t"):
        assert sast_expr_eval.is_truthy_constant_expr(chk, _eval_ast_expr(expr)) is True
    for expr in ("f", "{}", "1 == 2", "not True", "False and True", "0 if True else 1", "bool(0)"):
        assert sast_expr_eval.is_falsy_constant_expr(chk, _eval_ast_expr(expr)) is True
    assert sast_expr_eval.eval_const_compare(chk, _eval_ast_expr("1 < 2 >= 2")) == (True, True)
    assert sast_expr_eval.eval_const_compare(chk, _eval_ast_expr("1 < 'a'")) == (False, False)
    assert sast_expr_eval.has_traversal_in_node(chk, _eval_ast_expr('f"{dyn}/.."')) is True
    assert sast_expr_eval.find_literal_env_token_in_node(chk, _eval_ast_expr('f"{dyn}/$env:TMP"')) == "$env:TMP"
    pkg = tmp_path / "scripts"
    pkg.mkdir()
    (pkg / "a.py").write_text("class Base:\n    pass\nclass Child(Base):\n    def m(self) -> int:\n        return 1\ndef fn(x: int) -> int:\n    return x\n", encoding="utf-8")
    b_py = pkg / "b.py"
    b_src = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from missing import X\nfrom a import Child as AliasC, fn\nfrom a import *\n_LAZY_EXPORT_MAP = {'Lz': ('a', 'Child')}\n"
    b_py.write_text(b_src, encoding="utf-8")
    sig_col = load_script_by_relpath("g4_sig_reexp", "scripts/_internal/ast_guard_validator/signature_collector.py").SignatureCollector()
    roots, cur_dir = reexports._resolve_local_import_roots(str(b_py))
    reexports._resolve_local_import_exports(ast.parse(b_src), sig_col, roots, cur_dir, False, {b_py.resolve()}, {})
    cat_res = reexports.validate_pydantic_catalog_records([{"violation_type": models.ViolationType.SAST_VIOLATION, "message": "ok"}, {"bad": 1}], models.GuardViolation)
    assert "AliasC" in sig_col.classes
    assert "Lz" in sig_col.classes
    assert cat_res["valid_records"] == 1


def test_g4_dast_fuzzer_trace_and_pythonpath_branches(tmp_path: Path) -> None:
    """Copre rami di fuzzer.py (_parse_coverage_traces, _resolve_sandbox_pythonpath, kill_process_tree)."""
    from _internal.dast_sandbox_runner import constants, fuzzer

    assert fuzzer._parse_coverage_traces(tmp_path / "missing.json") == ([], [])
    bad_cov = tmp_path / "bad_cov.json"
    bad_cov.write_text("{broken", encoding="utf-8")
    assert fuzzer._parse_coverage_traces(bad_cov) == ([], [])
    ok_cov = tmp_path / "ok_cov.json"
    ok_cov.write_text(json.dumps([{"file_name": "b.py", "line_number": 3, "execution_count": 2}, {"file_name": "a.py", "line_number": 1, "execution_count": 1}]), encoding="utf-8")
    traces, stmts = fuzzer._parse_coverage_traces(ok_cov)
    assert [t.statement_id for t in traces] == ["a.py:1", "b.py:3"]
    assert stmts == ["a.py:1", "b.py:3"]
    sb_dir, ext_dir = tmp_path / "sb", tmp_path / "ext"
    (sb_dir / "scripts").mkdir(parents=True)
    ext_dir.mkdir()
    raw_pp = f"{sb_dir / 'scripts'}{os.pathsep}{ext_dir}{os.pathsep}"
    assert str(ext_dir) not in fuzzer._resolve_sandbox_pythonpath(sb_dir, raw_pp, True)
    assert str(ext_dir) in fuzzer._resolve_sandbox_pythonpath(sb_dir, raw_pp, False)
    runner = fuzzer.DASTSandboxRunner(constants.SandboxConfig())
    assert runner.kill_process_tree() is True
    rss = constants._RSSMonitorState()
    assert rss.record_sample(256) == 256
    assert rss.get_peak() == 256


def test_g4_dast_fe_shadow_and_cli_branches(isolated_nk_env: Path, tmp_path: Path) -> None:
    """Copre rami in-process di fe_shadow.py e cli.py senza sottoprocessi reali."""
    from _internal.dast_sandbox_runner import cli, fe_shadow

    fe_shadow.assert_no_node_modules_mutation_cmd("npm run test")
    for bad_cmd in ("npm install lodash", "yarn", "cmd /c pnpm add x"):
        with pytest.raises(ValueError):
            fe_shadow.assert_no_node_modules_mutation_cmd(bad_cmd)
    proj = tmp_path / "fe_proj"
    (proj / "e2e").mkdir(parents=True)
    (proj / "package.json").write_text('{"scripts": {"test": "vitest"}}', encoding="utf-8")
    info_empty = fe_shadow.detect_frontend_project(proj)
    assert (info_empty["is_frontend"], info_empty["empty_e2e_dir"]) == (True, True)
    assert fe_shadow.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: None)["exit_code"] == 5
    (proj / "e2e" / "a.spec.ts").write_text("", encoding="utf-8")
    assert fe_shadow.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: None, cmd_override=["npm", "install"])["exit_code"] == 2
    ok_res = fe_shadow.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: subprocess.CompletedProcess(args=[], returncode=0, stdout="ok", stderr=""))
    assert (ok_res["passed"], fe_shadow.remove_junction_safely(tmp_path / "missing_j")) == (True, True)
    assert fe_shadow.run_fe_shadow_cli_command(tmp_path, "npm install", as_json=True) == 2
    assert cli.classify_poc_outcome(0, "", "") == "REFUTED"
    assert cli.classify_poc_outcome(1, "", "ModuleNotFoundError: x") == "HARNESS_ERROR"
    assert cli.main(["--verify-holdout", "--profile", "builder", "--json"]) == 1


def test_g4_quality_diff_non_grid_vs_canonical_grid() -> None:
    """Uccide mutante is_canon_grid su path tests/ non canonici vs Grid-7 canonici."""
    qd_mod = load_script_by_relpath("g4_qd_mut", "scripts/_internal/ast_guard_validator/quality_diff_checker.py")
    pre_code = "def test_keep(x: int) -> None:\n    assert x == 1\n"
    post_code = pre_code + "def test_extra(x: int) -> None:\n" + ("    assert (x, x) == (1, 1)\n" * 8)
    non_grid_v = qd_mod.check_python_quality_diff(pre_code, post_code, target_file="tests/test_custom_non_grid.py")
    assert non_grid_v == []
    canon_v = qd_mod.check_python_quality_diff(pre_code, post_code, target_file="tests/test_g4_fast.py")
    assert [v.rule_id for v in canon_v] == ["QD-TEST-ASSERT-BUDGET"]
    nest_post = "def test_deep(x: int) -> None:\n    if x:\n        if x > 1:\n            if x > 2:\n                assert x > 0\n"
    assert [v.rule_id for v in qd_mod.check_python_quality_diff("", nest_post, target_file="tests/test_g4_fast.py")] == ["QD-TEST-NESTING"]
    assert qd_mod.check_python_quality_diff("", nest_post, target_file="tests/test_custom_non_grid.py") == []


def test_g4_sast_taint_helpers_context_and_sql_vectors() -> None:
    """Copre rami di sast_taint_helpers.py (contesto target, SQL +/%, augassign e shadow)."""
    from _internal.ast_guard_validator import sast_checker, sast_taint_helpers

    assert sast_taint_helpers.classify_target_context("src_app/api.py", False)[3:] == (True, True)
    assert sast_taint_helpers.classify_target_context("scripts/ast_guard_validator.py", False)[2] is True
    assert sast_taint_helpers.classify_target_context("scripts/src_app/x.py", False)[3] is False
    chk = sast_checker.SASTConstructChecker(target_file="src_app/db.py")
    assert sast_taint_helpers.detect_sql_injection_kind(chk, _eval_ast_expr('"SELECT * FROM u WHERE id=%s" % uid')) == "%-formatting"
    assert sast_taint_helpers.detect_sql_injection_kind(chk, _eval_ast_expr('"DELETE FROM u WHERE id={}".format(uid)')) == ".format()"
    assert sast_taint_helpers.detect_sql_injection_kind(chk, _eval_ast_expr('"UPDATE u SET x=" + uid')) == "string concatenation"
    assert sast_taint_helpers.detect_sql_injection_kind(chk, _eval_ast_expr('"SELECT " + "1"')) is None
    assert "execute" in _c043_scan(sast_checker.SASTConstructChecker, 'def q(cur, uid):\n    sql = "SELECT * FROM u "\n    sql += uid\n    cur.execute(sql)\n')
    assert _c043_scan(sast_checker.SASTConstructChecker, 'def g(eval):\n    return eval("1")\n') == []


def test_g4_sandbox_fs_copy_tree_and_cycle_guards(tmp_path: Path) -> None:
    """Copre rami di sandbox_fs.py (_truncate_utf8_bytes, cycle guard, copy_tree, holdout strip)."""
    load_nk_script_module("dast_sandbox_runner")
    sb_fs = importlib.import_module("_internal.dast_sandbox_runner.sandbox_fs")

    assert sb_fs._truncate_utf8_bytes(b"abc", 0) == ""
    trunc = sb_fs._truncate_utf8_bytes("ciao €uro".encode("utf-8"), 6)
    assert len(trunc.encode("utf-8")) <= 6
    assert sb_fs._is_sandbox_cycle_dir(tmp_path / "nk_sandbox_cycle") is True
    pkg = tmp_path / "pkg_root"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__pycache__").mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "app.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "sub" / "mod.py").write_text("Y = 2\n", encoding="utf-8")
    (pkg / "__pycache__" / "app.pyc").write_bytes(b"00")
    with sb_fs.ShadowSandbox("sb_g4_tree_fast") as sb:
        rel_entry, py_roots = sb_fs.copy_script_package_context(sb, pkg / "app.py")
        assert rel_entry == "pkg_root/app.py"
        assert (sb.sandbox_dir / "pkg_root" / "sub" / "mod.py").is_file()
        assert not (sb.sandbox_dir / "pkg_root" / "__pycache__").exists()
        assert sb.copy_file(pkg / "app.py", "extra_dir/").name == "app.py"
        sb.write_file("tests/evals/e.json", "{}")
        sb.write_file("nk_tracking/tensor_sessions/a.json", "{}")
        stripped = sb_fs._strip_builder_holdouts_from_sandbox(sb.sandbox_dir)
        assert ("tests/evals" in stripped and "nk_tracking/tensor_sessions" in stripped)
        assert py_roots[0] == str(sb.sandbox_dir)


def test_g4_oracle_l3_markdown_expectations_and_dom_diff(isolated_nk_env: Path) -> None:
    """Copre rami di oracle_evaluator_l3 (Markdown fenced/structured, classi CSS e DOM diff)."""
    ora_mod = load_nk_script_module("oracle_evaluator_l3")
    ev = ora_mod.DOMOracleEvaluator()
    md_pass = ev.evaluate_deltas('# Title\n- <main> #app "Ready"\n', '<main id="app"><h1>Title</h1>Ready</main>', expected_kind="md")
    assert md_pass.verdict == "PASS"
    md_fenced = ev.evaluate_deltas("```html\n<div><p>A</p></div>\n```\n", "<div><span>B</span></div>", expected_kind="md")
    assert md_fenced.verdict == "FAIL"
    json_fail = ev.evaluate_deltas('{"required_classes":[".btn"],"required_ids":["#miss"]}', '<div class="card">x</div>')
    assert {d.change_type for d in json_fail.deltas} == {"ATTRIBUTE_MISMATCH"}
    md_miss = ev.evaluate_deltas('# MissingH\n- <section> "Absent"\n', "<div>other</div>", expected_kind="md")
    assert {d.change_type for d in md_miss.deltas} == {"TAG_MISMATCH", "REMOVED", "TEXT_MISMATCH"}
    dom_diff = ev.evaluate_deltas(
        "<div><p id='1'>a</p><span id='2'>b</span></div>",
        "<div><p id='1'>x</p><b id='3'>c</b><em id='4'>d</em></div>",
    )
    assert {"TEXT_MISMATCH", "ADDED"}.issubset({d.change_type for d in dom_diff.deltas})
    empty_json = ev.evaluate_deltas('{"note": "empty"}', "<div>ok</div>")
    assert empty_json.verdict == "FAIL"
