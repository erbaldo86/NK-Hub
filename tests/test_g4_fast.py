# -*- coding: utf-8 -*-
"""Suite Fast Grid-G4 (C-041..C-045, C-047, C-049) per AST Guard, DAST FS e Oracle L3."""

from __future__ import annotations

import ast
import importlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, List

import pytest

from tests.conftest import (
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

from _internal.ast_guard_validator import (  # noqa: E402
    frontend_static_checker as fe_chk,
    overlay_helpers as ov_hlp,
    quality_diff_checker as qd_chk,
    quality_diff_rules as qd_rules,
    sast_call_checks as sast_cc,
    sast_call_helpers as sast_ch,
    sast_checker as sast_mod,
    sast_eval,
    sast_expr_eval,
    sast_taint_helpers as sast_th,
    scope_bindings as sc_bind,
    scope_branch_helpers as sc_br,
    scope_checker as sc_chk,
    signature_collector as sig_col_mod,
    validator as agv_val,
)
from _internal.dast_sandbox_runner import (  # noqa: E402
    cli as dast_cli,
    constants as dast_const,
    e2e_and_audit as dast_ea,
    fuzzer as dast_fuzz,
    holdout_assets_helpers as dast_hah,
    holdout_verify as dast_hv,
    process_runner as dast_pr,
    sandbox_fs as dast_sfs,
    staging_overlay as dast_so,
    win32_job as dast_wj,
)
from _internal.nk_common import isolated_test_runner as iso_tr, nvme_mirror_helpers as nvme_mh, nvme_storage_guards as nvme_sg, tas_ssot_io  # noqa: E402
from _internal.oracle_evaluator_l3 import models_and_dom as ora_dom  # noqa: E402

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


def _fail_sub_runner(*_a: Any, **_k: Any) -> Any:
    raise RuntimeError("boom")


def test_g4_e2e_and_audit_uses_prod_ast_guard_and_aborts_on_holdout_fail(
    isolated_nk_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-048] Verifica che e2e_and_audit usi ast_guard di produzione su sb_dir e blocchi holdout fail."""
    from _internal.dast_sandbox_runner import e2e_and_audit as ea

    repo = tmp_path / "repo_ea"
    (repo / ".staging/scripts/_internal/ast_guard_validator").mkdir(parents=True)
    (repo / ".staging/scripts/ast_guard_validator.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    (repo / ".staging/scripts/_internal/ast_guard_validator/overlay_helpers.py").write_text("", encoding="utf-8")
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "scripts/ok.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests/test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    resolved = ea._resolve_prod_ast_guard_path(staging_dir=repo / ".staging")
    cmd, run_cwd = ea._build_ast_guard_cmd(resolved, tmp_path / "sb_dir", repo, repo / ".staging", sys)
    assert ".staging" not in resolved.parts
    assert (run_cwd, "--overlay-staging" in cmd, "--stage-dir" in cmd) == (tmp_path / "sb_dir", False, False)

    calls: List[Any] = []
    monkeypatch.setattr(ea, "_run_job_isolated_subprocess", lambda *a, **k: calls.append(a))
    res = ea.run_staging_shadow_verification(
        repo, staging_dir=repo / ".staging", profile="evaluator", verify_holdout=True, run_ast_guard=True, run_pytest=True,
    )
    assert (res["passed"], res["holdout_passed"], res["ast_guard"]["executed"], res["pytest"]["executed"], calls) == (False, False, False, False, [])


def test_g4_fe_shadow_blocks_evasion_and_copies_project(
    isolated_nk_env: Path, tmp_path: Path,
) -> None:
    """[C-047] Verifica blocco bypass wrapper/shell/node e copia file progetto in shadow_dir."""
    from _internal.dast_sandbox_runner import fe_shadow

    for bad in (
        "npx -y npm install lodash", "npx --yes --silent -p foo npm i bar",
        'npx --call="npm install"', 'npx -c="npm install"', "npx --package=lodash npm install",
        "npm un lodash", "npm prune", "npm audit fix",
        "cmd /c rmdir /s /q node_modules", 'powershell -Command "Remove-Item node_modules"',
        "node -e \"require('fs').rmSync('node_modules')\"",
        "node -e=\"require('fs').rmSync('node_modules')\"",
        "node -p=\"require('child_process').execSync('npm install')\"",
    ):
        with pytest.raises(ValueError):
            fe_shadow.assert_no_node_modules_mutation_cmd(bad)

    fe_proj = tmp_path / "fe_copy"
    (fe_proj / "src").mkdir(parents=True)
    (fe_proj / ".staging").mkdir(parents=True)
    (fe_proj / "node_modules/pkg").mkdir(parents=True)
    (fe_proj / "package.json").write_text('{"scripts":{"test":"vitest"}}', encoding="utf-8")
    (fe_proj / "src/app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (fe_proj / ".staging/stg.txt").write_text("skip\n", encoding="utf-8")
    (fe_proj / "node_modules/pkg/i.js").write_text("skip\n", encoding="utf-8")

    with fe_shadow.FrontendShadowSandbox(fe_proj, lane_id="g4_fe_cp") as sb:
        assert sb.shadow_dir is not None
        assert ((sb.shadow_dir / "package.json").is_file(), (sb.shadow_dir / "src/app.ts").is_file()) == (True, True)
        assert ((sb.shadow_dir / ".staging").exists(), (sb.shadow_dir / "node_modules").exists()) == (False, False)


def test_g4_fe_shadow_port_28999_and_lease_release(
    isolated_nk_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-047] Verifica rilascio lease in finally e port_min <= port_max quando fe_port == 28999."""
    from _internal.dast_sandbox_runner import fe_shadow
    from _internal.nk_common import lane_leases

    proj = tmp_path / "fe_lease"
    proj.mkdir()
    (proj / "package.json").write_text('{"scripts":{"test":"vitest"}}', encoding="utf-8")
    with pytest.raises(RuntimeError):
        fe_shadow.evaluate_frontend_test_suite(proj, {}, 5.0, _fail_sub_runner, lane_id="g4_lease_err")
    assert not any(str(r.get("lease_id", "")).startswith("fe_eval_") for r in lane_leases.list_active_leases(prune_dead=False))

    recorded: List[tuple[int, int]] = []

    def _stub_alloc(lane: str, *, port_min: int = 18000, port_max: int = 28999, **_k: Any) -> int:
        recorded.append((port_min, port_max))
        return 18001 if lane.endswith("_be2") else 28999

    monkeypatch.setattr(fe_shadow, "allocate_lane_loopback_port", _stub_alloc)
    with fe_shadow.FrontendShadowSandbox(proj, lane_id="g4_pmax") as sb:
        assert (sb.fe_port, sb.be_port, len(recorded)) == (28999, 18001, 3)
        assert recorded[-1][0] <= recorded[-1][1]


def test_g4_sast_expr_eval_const_mult_and_int() -> None:
    """[C-043] Copre eval_int_or_none e eval_const_mult_str su edge case."""
    chk = sast_mod.SASTConstructChecker()
    chk._const_str_vars = {"s": "ab"}
    assert sast_expr_eval.eval_int_or_none(None) == (True, None)
    assert sast_expr_eval.eval_int_or_none(_eval_ast_expr("True")) == (False, None)
    assert sast_expr_eval.eval_int_or_none(_eval_ast_expr("-(-1)")) == (False, None)
    assert sast_expr_eval.eval_const_mult_str(chk, _eval_ast_expr("s + 'c'")) is None  # type: ignore[arg-type]
    assert sast_expr_eval.eval_const_mult_str(chk, _eval_ast_expr("3 * s")) == "ababab"  # type: ignore[arg-type]
    assert sast_expr_eval.eval_const_mult_str(chk, _eval_ast_expr("s * 0")) == ""  # type: ignore[arg-type]
    assert sast_expr_eval.eval_const_mult_str(chk, _eval_ast_expr("s * 3000")) is None  # type: ignore[arg-type]


def test_g4_sast_expr_eval_collapse_chunks() -> None:
    """[C-043] Copre collapse_partial_str_chunks su BinOp Add e JoinedStr."""
    chk = sast_mod.SASTConstructChecker()
    chk._const_str_vars = {"p": "sub"}
    assert sast_expr_eval.collapse_partial_str_chunks(chk, _eval_ast_expr("p + '/x'")) == ["sub/x"]
    assert sast_expr_eval.collapse_partial_str_chunks(chk, _eval_ast_expr("('a' + dyn) + 'b'")) == ["ab"]
    assert sast_expr_eval.collapse_partial_str_chunks(chk, _eval_ast_expr("('a' + 'b') + (dyn + 'c')")) == ["abc"]
    assert sast_expr_eval.collapse_partial_str_chunks(chk, _eval_ast_expr('f"{p}/{dyn}/end"')) == ["sub/", "", "/end"]
    assert sast_expr_eval.collapse_partial_str_chunks(chk, _eval_ast_expr("dyn_call()")) == [""]


def test_g4_sast_expr_eval_unary_container_binop() -> None:
    """[C-043] Copre _eval_const_unary, _eval_const_container e _eval_const_binop."""
    chk = sast_mod.SASTConstructChecker()
    assert sast_expr_eval._eval_const_unary(chk, _eval_ast_expr("not 0")) == (True, True)  # type: ignore[arg-type]
    assert sast_expr_eval._eval_const_unary(chk, _eval_ast_expr("+5")) == (True, 5)  # type: ignore[arg-type]
    assert sast_expr_eval._eval_const_unary(chk, _eval_ast_expr("~2")) == (True, -3)  # type: ignore[arg-type]
    assert sast_expr_eval._eval_const_container(chk, _eval_ast_expr("(1, 2)")) == (True, (1, 2))
    assert sast_expr_eval._eval_const_container(chk, _eval_ast_expr("[1, 2]")) == (True, [1, 2])
    assert sast_expr_eval._eval_const_container(chk, _eval_ast_expr("{[1]}")) == (False, None)
    assert sast_expr_eval._eval_const_binop(chk, _eval_ast_expr("5 - 2")) == (True, 3)  # type: ignore[arg-type]
    assert sast_expr_eval._eval_const_binop(chk, _eval_ast_expr("3 * 4")) == (True, 12)  # type: ignore[arg-type]
    assert sast_expr_eval._eval_const_binop(chk, _eval_ast_expr("4 / 2")) == (False, None)  # type: ignore[arg-type]


def test_g4_sast_expr_eval_compare_all_ops() -> None:
    """[C-043] Copre eval_const_compare per tutti i cmpop e short-circuit."""
    chk = sast_mod.SASTConstructChecker()
    for expr, exp in (
        ("1 == 1", (True, True)), ("1 != 2", (True, True)), ("1 <= 1", (True, True)),
        ("3 > 2", (True, True)), ("None is None", (True, True)), ("1 is not None", (True, True)),
        ("1 in (1, 2)", (True, True)), ("3 not in [1, 2]", (True, True)),
        ("1 < 0 < 2", (True, False)), ("1 in 2", (False, False)),
    ):
        assert sast_expr_eval.eval_const_compare(chk, _eval_ast_expr(expr)) == exp  # type: ignore[arg-type]


def test_g4_sast_expr_eval_truthy_falsy_edges() -> None:
    """[C-043] Copre is_truthy_constant_expr e is_falsy_constant_expr su unary/boolop/ifexp."""
    chk = sast_mod.SASTConstructChecker()
    assert sast_expr_eval.is_truthy_constant_expr(chk, _eval_ast_expr("+1")) is True
    assert sast_expr_eval.is_truthy_constant_expr(chk, _eval_ast_expr("~0")) is True
    assert sast_expr_eval.is_truthy_constant_expr(chk, _eval_ast_expr("True and [1]")) is True
    assert sast_expr_eval.is_truthy_constant_expr(chk, _eval_ast_expr("{1: 2}")) is True
    assert sast_expr_eval.is_falsy_constant_expr(chk, _eval_ast_expr("not 1")) is True
    assert sast_expr_eval.is_falsy_constant_expr(chk, _eval_ast_expr("-0")) is False
    assert sast_expr_eval.is_falsy_constant_expr(chk, _eval_ast_expr("bool(0)")) is True
    assert sast_expr_eval.is_falsy_constant_expr(chk, _eval_ast_expr("1 > 2")) is True
    assert sast_expr_eval.is_falsy_constant_expr(chk, _eval_ast_expr("False or 0")) is True


def test_g4_sast_expr_eval_traversal_and_env() -> None:
    """[C-043] Copre has_traversal_in_node e find_literal_env_token_in_node."""
    chk = sast_mod.SASTConstructChecker()
    assert sast_expr_eval.has_traversal_in_node(chk, _eval_ast_expr("'.' * 2")) is True
    assert sast_expr_eval.has_traversal_in_node(chk, _eval_ast_expr("'/'.join(['..', 'x'])")) is True
    assert sast_expr_eval.has_traversal_in_node(chk, _eval_ast_expr("'safe/path'")) is False
    assert sast_expr_eval.find_literal_env_token_in_node(chk, _eval_ast_expr("'%TEMP%/a'")) == "%TEMP%"
    assert sast_expr_eval.find_literal_env_token_in_node(chk, _eval_ast_expr("'plain'")) is None


def test_g4_sast_eval_aliases_binding_and_clear() -> None:
    """[C-043] Copre resolve_symbol_expr, bind_assignment_target e clear_bound_name_state."""
    chk = sast_mod.SASTConstructChecker()
    chk._imported_aliases = {"sp": "subprocess"}
    assert sast_eval.resolve_symbol_expr(chk, _eval_ast_expr("(x := sp.run)")) == "subprocess.run"
    sast_eval.bind_assignment_target(chk, _eval_ast_expr("(a, b)"), _eval_ast_expr("('ok', True)"))
    assert chk._const_str_vars["a"] == "ok" and chk._const_truthy_vars["b"] is True
    sast_eval.bind_assignment_target(chk, _eval_ast_expr("(a, b)"), _eval_ast_expr("dyn()"))
    assert "a" not in chk._const_str_vars and "b" not in chk._const_truthy_vars


def test_g4_sast_eval_str_folding_join_slice_chr() -> None:
    """[C-043] Copre eval_const_str_expr su slice, join, reversed e chr."""
    chk = sast_mod.SASTConstructChecker()
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("'so'[::-1]")) == "os"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("''.join(['e', 'x', 'e', 'c'])")) == "exec"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("''.join(reversed('lave'))")) == "eval"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("chr(65)")) == "A"
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("chr(-1)")) is None
    assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr("f'{chr(65)}B'")) == "AB"


def test_g4_sast_eval_reverse_namespace_and_grants() -> None:
    """[C-043] Copre has_reverse_slice_expr, is_namespace_expr e is_grant_or_snapshot_expr."""
    chk = sast_mod.SASTConstructChecker()
    assert sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("reversed('ab')")) is True
    assert sast_eval.is_namespace_expr(chk, _eval_ast_expr("globals()")) is True
    assert sast_eval.is_namespace_expr(chk, _eval_ast_expr("getattr(obj, '__globals__')")) is True
    assert sast_eval.is_namespace_expr(chk, _eval_ast_expr("obj.__dict__")) is True
    assert sast_eval.is_namespace_expr(chk, _eval_ast_expr("d['__builtins__']")) is True
    assert sast_eval.is_grant_or_snapshot_expr(chk, _eval_ast_expr("self.grants")) is True
    assert sast_eval.is_grant_or_snapshot_expr(chk, _eval_ast_expr("items")) is False


def test_g4_scope_bindings_targets_patterns() -> None:
    """[C-042] Copre extract_deleted_names, extract_target_names e extract_pattern_bindings."""
    dels, tgts, pats = set(), set(), set()
    sc_bind.extract_deleted_names(_eval_ast_expr("(x, [y])"), dels)
    sc_bind.extract_target_names(_eval_ast_expr("(a, *rest)"), tgts)
    match_ast = ast.parse("match v:\n    case Point(x=px, y=py) as p:\n        pass\n    case [h, *t]:\n        pass\n    case {'k': kv, **mrest}:\n        pass\n").body[0]
    for c in match_ast.cases:  # type: ignore[attr-defined]
        sc_bind.extract_pattern_bindings(c.pattern, pats)
    assert dels == {"x", "y"} and tgts == {"a", "rest"}
    assert {"px", "py", "p", "h", "t", "kv", "mrest"}.issubset(pats)


def test_g4_scope_bindings_collect_func_locals() -> None:
    """[C-042] Copre collect_func_local_bindings su With, Match, Global, Nonlocal, Import e walrus."""
    src = (
        "global g1\nnonlocal n1\nimport pkg.sub as ps\nfrom mod import item\n"
        "with ctx() as w:\n    pass\n"
        "vals = [wal := i for i in range(2)]\n"
        "try:\n    pass\nexcept Exception as err:\n    pass\n"
        "def nested():\n    hide = 1\n"
    )
    loc, shared, globs, nonlocs = set(), set(), set(), set()
    sc_bind.collect_func_local_bindings(ast.parse(src).body, loc, shared, globs, nonlocs)
    assert {"g1", "n1", "ps", "item", "w", "wal", "err", "nested"}.issubset(loc)
    assert "hide" not in loc and globs == {"g1"} and nonlocs == {"n1"}


def test_g4_scope_branch_helpers_global_nonlocal() -> None:
    """[C-042] Copre collect_module_global_bindings e bind_name_with_shared_decls."""
    tree = ast.parse("def f():\n    global gx\n    gx = 1\ndef h():\n    global miss\n")
    assert sc_br.collect_module_global_bindings(tree) == {"gx"}
    chk = sc_chk.ScopeIntegrityChecker(set())
    sc_br.push_scope_frames(chk, set())
    sc_br.push_scope_frames(chk, {"acc"}, is_class=False)
    sc_br.push_scope_frames(chk, set(), is_class=True)
    sc_br.push_scope_frames(chk, set(), nonlocal_decls={"acc"})
    sc_br.bind_name_with_shared_decls(chk, "acc")
    assert "acc" in chk.scope_stack[-1] and "acc" in chk.scope_stack[2]


def test_g4_scope_branch_helpers_terminates_and_if() -> None:
    """[C-042] Copre stmts_terminate e visit_if_with_branch_merge su rami terminanti e merge."""
    t_if = ast.parse("if c:\n    return 1\nelse:\n    raise ValueError()\n").body
    t_try = ast.parse("try:\n    return 1\nexcept Exception:\n    return 2\n").body
    t_fin = ast.parse("try:\n    x = 1\nfinally:\n    return 3\n").body
    assert sc_br.stmts_terminate(t_if) is True
    assert sc_br.stmts_terminate(t_try) is True
    assert sc_br.stmts_terminate(t_fin) is True
    res = _c042_scan(sc_chk.ScopeIntegrityChecker, "def f(flag):\n    if flag:\n        return 1\n    else:\n        x = 2\n    return x\n")
    assert res == ""


def test_g4_scope_branch_helpers_match_comp_walrus() -> None:
    """[C-042] Copre visit_match_impl, visit_type_alias_impl e walrus in comprehension con global."""
    src = (
        "def f(v):\n"
        "    global out_w\n"
        "    match v:\n"
        "        case [a, b] if a > 0:\n"
        "            c = a + b\n"
        "        case _:\n"
        "            c = 0\n"
        "    _ = [out_w := i for i in range(2)]\n"
        "    return c + out_w\n"
    )
    assert _c042_scan(sc_chk.ScopeIntegrityChecker, src) == ""
    assert _c042_scan(sc_chk.ScopeIntegrityChecker, "type MyList[T] = list[T]\n") == ""


def test_g4_scope_checker_classes_lambdas_try() -> None:
    """[C-042] Copre ClassDef, Lambda, Try e future annotations in ScopeIntegrityChecker."""
    src = (
        "from __future__ import annotations\n"
        "class Box[T]:\n"
        "    val: UndefinedFwd\n"
        "    def fn(self, x: int = 1) -> int:\n"
        "        cb = lambda y, z=x: y + z\n"
        "        try:\n            return cb(1)\n"
        "        except Exception as exc:\n            return len(str(exc))\n"
    )
    assert _c042_scan(sc_chk.ScopeIntegrityChecker, src) == ""


def test_g4_quality_diff_rules_cc_nesting() -> None:
    """[C-044] Copre compute_cyclomatic_complexity e compute_max_nesting (match/elif/try/for-else)."""
    src = (
        "def f(x, items):\n"
        "    if x == 1:\n        pass\n"
        "    elif x == 2:\n        for it in items:\n            pass\n        else:\n            pass\n"
        "    with ctx():\n        try:\n            pass\n        except Exception:\n            pass\n        finally:\n            pass\n"
        "    match x:\n        case 1:\n            return 1\n        case _:\n            return 0\n"
    )
    fn = ast.parse(src).body[0]
    assert qd_rules.compute_cyclomatic_complexity(fn) >= 7
    assert qd_rules.compute_max_nesting(fn) == 2


def test_g4_quality_diff_rules_silent_and_const() -> None:
    """[C-044] Copre find_silent_except_handlers e _eval_pure_const_node in quality_diff_rules."""
    fn = ast.parse("def f():\n    try:\n        x = 1\n    except (ValueError, Exception):\n        ...\n").body[0]
    assert len(qd_rules.find_silent_except_handlers(fn)) == 1
    assert qd_rules._eval_pure_const_node(_eval_ast_expr("5 // 2 == 2 and not False")) == (True, True)
    assert qd_rules._eval_pure_const_node(_eval_ast_expr("1 // 0")) == (False, None)
    assert qd_rules._eval_pure_const_node(_eval_ast_expr("-[1, 2][0]")) == (False, None)
    assert qd_rules._eval_pure_const_node(_eval_ast_expr("(1, 2) == [1, 2]")) == (True, False)


def test_g4_quality_diff_rules_tautology_and_verify() -> None:
    """[C-044] Copre _is_tautological_assert e _is_test_verification_call."""
    a_self = ast.parse("assert x == x").body[0]
    a_calc = ast.parse("assert 1 + 1 == 2").body[0]
    a_real = ast.parse("assert fn(1) == 2").body[0]
    assert qd_rules._is_tautological_assert(a_self) is True  # type: ignore[arg-type]
    assert qd_rules._is_tautological_assert(a_calc) is True  # type: ignore[arg-type]
    assert qd_rules._is_tautological_assert(a_real) is False  # type: ignore[arg-type]
    assert qd_rules._is_test_verification_call(_eval_ast_expr("pytest.raises(ValueError)")) is True  # type: ignore[arg-type]
    assert qd_rules._is_test_verification_call(_eval_ast_expr("verify_ok()")) is True  # type: ignore[arg-type]


def test_g4_quality_diff_checker_allowed_and_diff(tmp_path: Path) -> None:
    """[C-044] Copre rami aggiunti di quality_diff_checker su funzioni nuove e glob allowed_files."""
    bad_new = "def big(x):\n" + "\n".join(f"    if x == {i}:\n        return {i}" for i in range(16)) + "\n"
    viols = qd_chk.check_python_quality_diff("", bad_new, "scripts/new_mod.py")
    assert any(v.rule_id == "QD-CC-LIMIT" for v in viols)
    stg = tmp_path / "stg"
    (stg / "scripts").mkdir(parents=True)
    f_ok = stg / "scripts" / "ok.py"
    f_ok.write_text("x = 1\n", encoding="utf-8")
    assert qd_chk.check_allowed_files([f_ok], stg, ["scripts/ok.py"]) == []
    assert qd_chk.check_allowed_files([f_ok], stg, ["tests/"])[0].rule_id == "QD-SCOPE-CREEP"


def test_g4_frontend_static_checker_lexer_comments() -> None:
    """[C-044] Copre lexer JS/TS/CSS (_consume_quoted_span, _consume_block_comment, regex literals)."""
    js = "/* multi\nline */\nconst s = \"a\\\"b\";\nconst r = /abc\\/[0-9]+/gi;\nconst d = 10 / 2; // div\n"
    stripped = fe_chk._strip_comments_preserve_lines(js, is_css=False)
    assert len(stripped.splitlines()) == len(js.splitlines())
    assert "multi" not in stripped and "/abc\\/[0-9]+/gi" in stripped and "div" not in stripped
    assert fe_chk._try_consume_regex_literal("/unclosed\n", 0) is None


def test_g4_frontend_static_checker_differential() -> None:
    """[C-044] Copre _scan_frontend_differential su equal/replace/insert e estensioni non supportate."""
    assert fe_chk.scan_frontend_code("x = 1", "README.md") == []
    assert fe_chk.scan_frontend_code("const a = 1;", "a.ts", pre_code="const a = 1;") == []
    pre = "const a = 1;\nconst old = eval('0');\n"
    post = "const a = 2;\nconst old = eval('0');\nconst nw = eval('1');\n"
    viols = fe_chk.scan_frontend_code(post, "src/app.ts", pre_code=pre)
    assert len(viols) == 1 and viols[0].line_number == 3


def test_g4_sast_call_helpers_import_subprocess() -> None:
    """[C-043] Copre check_import_module_call e check_subprocess_call (getoutput/**kwargs/pos shell)."""
    assert "importlib.import_module" in _c043_scan(sast_mod.SASTConstructChecker, "import importlib\nimportlib.import_module(name='os')\n")
    assert "subprocess.getoutput" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.getoutput('id')\n")
    assert "subprocess.run" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['id'], **kw)\n")
    assert "subprocess.Popen" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.Popen(['id'], -1, None, None, None, None, None, False, True)\n")
    assert "subprocess.run" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['../bad'])\n")
    assert "subprocess.run" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['$env:TEMP/x'])\n")


def test_g4_sast_call_helpers_yaml_path_getattr() -> None:
    """[C-043] Copre check_yaml_call, check_path_traversal_args e check_dynamic_attr_access."""
    assert "yaml.unsafe_load" in _c043_scan(sast_mod.SASTConstructChecker, "import yaml\nyaml.unsafe_load('a: 1')\n")
    assert "yaml.load" in _c043_scan(sast_mod.SASTConstructChecker, "import yaml\nyaml.load('a: 1')\n")
    assert _c043_scan(sast_mod.SASTConstructChecker, "import yaml\nyaml.load('a: 1', Loader=yaml.SafeLoader)\n") == []
    assert "open" in _c043_scan(sast_mod.SASTConstructChecker, "open(*['../x'])\n")
    assert "ctypes.windll" in _c043_scan(sast_mod.SASTConstructChecker, "import ctypes\ngetattr(ctypes, 'windll')\n")
    assert "SAST-GAMING-D02" in _c043_scan(sast_mod.SASTConstructChecker, "import inspect\ngetattr(inspect, 'currentframe')()\n", target_file="scripts/app.py")


def test_g4_sast_call_checks_indirect_and_sql() -> None:
    """[C-043] Copre map/partial, operator.attrgetter/methodcaller, pty, pickle e gaming."""
    for code, sym in (
        ("from functools import partial\npartial(eval, '1')\n", "functools.partial"),
        ("from operator import attrgetter\nattrgetter('__globals__')\n", "operator.attrgetter"),
        ("from operator import methodcaller\nmethodcaller('system')\n", "operator.methodcaller"),
        ("import pty\npty.spawn('/bin/sh')\n", "pty.spawn"),
        ("import asyncio\nasyncio.create_subprocess_shell('id')\n", "asyncio.create_subprocess_shell"),
        ("import pickle\npickle.loads(b'x')\n", "pickle.loads"),
    ):
        assert sym in _c043_scan(sast_mod.SASTConstructChecker, code)
    assert "SAST-GAMING-D01" in _c043_scan(sast_mod.SASTConstructChecker, "import sys\nsys.modules.get('pytest')\n", target_file="scripts/a.py")


def test_g4_sast_call_checks_attribute_and_mock() -> None:
    """[C-043] Copre check_call_attribute (__getattribute__, namespace.get, joinpath, mock, D03)."""
    assert "__getattribute__" in _c043_scan(sast_mod.SASTConstructChecker, "obj.__getattribute__('__subclasses__')\n")
    assert "namespace.get" in _c043_scan(sast_mod.SASTConstructChecker, "globals().get('eval')\n")
    assert "Path.joinpath" in _c043_scan(sast_mod.SASTConstructChecker, "p.joinpath('..', 'sec')\n")
    assert "Path.joinpath" in _c043_scan(sast_mod.SASTConstructChecker, "p.joinpath('%TEMP%')\n")
    assert "obj.MagicMock" in _c043_scan(sast_mod.SASTConstructChecker, "obj.MagicMock()\n")
    assert "SAST-GAMING-D02" in _c043_scan(sast_mod.SASTConstructChecker, "import inspect\ninspect.currentframe()\n", target_file="scripts/a.py")


def test_g4_signature_collector_roles_and_unpack() -> None:
    """[C-041] Copre @property/@deleter/@getter, skip_unparse e unpack target in SignatureCollector."""
    src = (
        "type AliasX = int\n"
        "a, (b, *c) = 1, (2, 3)\n"
        "ann: int = 1\n"
        "for k, v in []:\n    pass\n"
        "with ctx() as w:\n    pass\n"
        "try:\n    pass\nexcept Exception as ex:\n    pass\n"
        "class Box:\n    @property\n    def x(self): return 1\n    @x.getter\n    def x(self): return 1\n    @x.deleter\n    def x(self): pass\n"
    )
    col = sig_col_mod.SignatureCollector()
    col.skip_unparse = True  # type: ignore[attr-defined]
    col.visit(ast.parse(src))
    assert {"AliasX", "a", "b", "c", "ann", "k", "v", "w", "ex"}.issubset(col.defined_globals)
    assert {"Box.x", "Box.x[getter]", "Box.x[deleter]"}.issubset(col.signatures.keys())


def test_g4_signature_collector_params_and_defaults() -> None:
    """[C-041] Copre vararg/kwarg annotations, kw_defaults, Import/ImportFrom e nested def."""
    src = (
        "import os, sys as s\nfrom pathlib import Path as P\n"
        "def api(a: int, /, b: str = 'x', *args: float, c: bool = True, **kw: dict) -> list[int]:\n"
        "    def inner():\n        pass\n"
        "    return [a]\n"
    )
    col = sig_col_mod.SignatureCollector()
    col.visit(ast.parse(src))
    sig = col.signatures["api"]
    assert {"pos": sig.posonly_args, "kw_def": sig.kwonly_with_defaults, "var": sig.vararg, "kw": sig.kwarg} == {"pos": ["a"], "kw_def": ["c"], "var": "args", "kw": "kw"}
    assert "inner" not in col.signatures and {"os", "s", "P"}.issubset(col.imported_names)


def test_g4_overlay_helpers_roots_and_deleted(tmp_path: Path) -> None:
    """[C-046] Copre _norm_rel, is_deleted_rel_path, resolve_overlay_roots e load_deleted_manifest_set."""
    ws = tmp_path / "ws_ov"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/old.py"]), encoding="utf-8")
    assert ov_hlp.is_deleted_rel_path("scripts/old/sub.py", {"scripts/old"}) is True
    assert ov_hlp.is_deleted_rel_path("", set()) is False
    pr, sr = ov_hlp.resolve_overlay_roots(types.SimpleNamespace(stage_dir=None, lane_id="l1"), ws, [("all", False)])
    assert pr == ws.resolve() and sr.name == "l1"
    assert "scripts/old.py" in ov_hlp.load_deleted_manifest_set(ws / ".staging")


def test_g4_overlay_helpers_py_and_fe_merge(tmp_path: Path) -> None:
    """[C-046] Copre resolve_overlay_scan_files e collect_overlay_frontend_files."""
    ws = tmp_path / "ws_merge"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "skip_me").mkdir(parents=True)
    (ws / "scripts" / "keep.py").write_text("x=1\n", encoding="utf-8")
    (ws / "scripts" / "del.py").write_text("x=1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "new.py").write_text("x=2\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "app.ts").write_text("const a = 1;\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/del.py"]), encoding="utf-8")
    py_f, tgts, pr, sr, dset, err = ov_hlp.resolve_overlay_scan_files([("all", False)], types.SimpleNamespace(stage_dir=None, lane_id=None), ws)
    fe_f = ov_hlp.collect_overlay_frontend_files(tgts, pr, sr, dset, [".tsx", ".ts"], ["node_modules"])
    assert err is None and {p.name for p in py_f} == {"keep.py", "new.py"} and [p.name for p in fe_f] == ["app.ts"]


def test_g4_ast_guard_cli_and_validator(tmp_path: Path) -> None:
    """[C-046] Copre ASTGuardValidator.validate_code_edit (syntax error) e CLI --overlay-staging --quality-diff."""
    syn = agv_val.ASTGuardValidator.validate_code_edit("def f(): pass", "def f(:")
    assert syn.is_valid is False and syn.violations[0].violation_type.value == "SYNTAX_ERROR"
    ws = tmp_path / "ws_agv_cli"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "ok.py").write_text("def add(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    agv_mod = load_nk_script_module("ast_guard_validator")
    rc, out, _ = call_script_main_captured(agv_mod, ["--target", str(ws), "--overlay-staging", "--quality-diff", "--allowed-files", "scripts/*.py", "--json"])
    assert rc == 0 and json.loads(out)["passed"] is True


def test_g4_oracle_models_and_dom_implicit_close() -> None:
    """[C-049] Copre chiusure implicite HTML5 (li, p, dt/dd, option/optgroup, td/th/tr/tbody) e script/style."""
    html = (
        "<ul><li>A<li>B</ul><p>P1<div>D</div><dl><dt>T<dd>D</dl>"
        "<select><optgroup><option>1<option>2<optgroup><option>3</select>"
        "<table><tbody><tr><th>H<td>C<tr><td>D<tfoot><tr><td>F</table>"
        "<script>ignored_js()</script><style>.x{}</style><br/>"
    )
    p = ora_dom._DOMBuilderParser()
    p.feed(html)
    p.close()
    txt = ora_dom._extract_subtree_text(p.root)
    assert "ignored_js" not in txt and "A" in txt and "F" in txt


def test_g4_oracle_models_and_dom_extract_index() -> None:
    """[C-049] Copre _record_indexed_dom_node e validazione strict dei modelli Pydantic DOM."""
    node = ora_dom.DOMNode(tag="h1", attrs={"id": "t1", "class": "hero bold"}, text="Hello")
    tags, ids, classes, texts, headings = set(), set(), set(), [], {}
    ora_dom._record_indexed_dom_node(node, tags, ids, classes, texts, headings)
    assert {"tag": "h1" in tags, "id": "t1" in ids, "cls": {"hero", "bold"}.issubset(classes), "h": headings["h1"]} == {"tag": True, "id": True, "cls": True, "h": ["Hello"]}
    with pytest.raises(Exception):
        ora_dom.DOMDeltaItem(change_type="ADDED", path="/", extra=1)  # type: ignore[call-arg]


def test_g4_oracle_evaluator_l3_resolve_and_tas(tmp_path: Path) -> None:
    """[C-049] Copre resolve_html_source/resolve_expected_source e edge JSON/MD in oracle_evaluator_l3."""
    ora_mod = load_nk_script_module("oracle_evaluator_l3")
    assert ora_mod.resolve_html_source("<div>raw</div>") == "<div>raw</div>"
    md_f = tmp_path / "exp.md"
    md_f.write_text("# Header\n", encoding="utf-8")
    txt, kind = ora_mod.resolve_expected_source(str(md_f), allowed_roots=[tmp_path])
    assert kind == "md" and "# Header" in txt
    with pytest.raises((ValueError, FileNotFoundError)):
        ora_mod.resolve_html_source(str(tmp_path / "missing.html"), allowed_roots=[tmp_path])


def test_g4_dast_sandbox_fs_paths_and_env(tmp_path: Path) -> None:
    """[C-047] Copre _resolve_confined_sandbox_path su empty/null/drive/UNC/traversal e env filter."""
    for bad in ("", "a\x00b", "C:rel", "//server/share/x", "a/../b"):
        with pytest.raises(ValueError):
            dast_sfs._resolve_confined_sandbox_path(tmp_path, bad)
    assert dast_sfs._is_sensitive_or_blocked_env_key("MY_SECRET_VAR") is True
    assert dast_sfs._is_sensitive_or_blocked_env_key("SAFE_PATH") is False
    assert dast_sfs._validate_sandbox_id(None).startswith("nk_sandbox_")


def test_g4_dast_sandbox_fs_copy_and_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre ShadowSandbox.copy_file (FileNotFound/existing dir/overwrite) e _copy_tree_to_sandbox."""
    src_f = tmp_path / "sample.py"
    src_f.write_text("X = 1\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cp_edge") as sb:
        with pytest.raises(FileNotFoundError):
            sb.copy_file(tmp_path / "absent.py")
        (sb.sandbox_dir / "existing_d").mkdir()
        assert sb.copy_file(src_f, "existing_d").parent.name == "existing_d"
        assert dast_sfs._copy_tree_to_sandbox(sb, tmp_path / "nk_sandbox_x", "dst") == 0
        monkeypatch.setattr(dast_sfs.shutil, "rmtree", lambda *_a, **_k: (_ for _ in ()).throw(OSError("busy")))
        monkeypatch.setattr(dast_sfs.time, "sleep", lambda _s: None)
        sb.cleanup()


def test_g4_dast_process_runner_paths_and_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre resolve_dast_report_path (dir/trailing slash/lane_id) e write_atomic_dast_report."""
    p_dir = dast_pr.resolve_dast_report_path(explicit_output=tmp_path)
    p_slash = dast_pr.resolve_dast_report_path(explicit_output=f"{tmp_path}/")
    p_lane = dast_pr.resolve_dast_report_path(tmp_path, lane_id="l_g4", repo_root=tmp_path)
    assert p_dir.name.startswith("dast_report_") and p_slash.name.startswith("dast_report_") and "l_g4" in p_lane.name
    ok_p = dast_pr.write_atomic_dast_report({"ok": True}, tmp_path, explicit_output=tmp_path / "out.json")
    assert ok_p.is_file()
    monkeypatch.setattr(dast_pr, "atomic_write_json", lambda *_a, **_k: (False, "reparse blocked"))
    with pytest.raises(OSError, match="reparse blocked"):
        dast_pr.write_atomic_dast_report({"ok": False}, tmp_path, explicit_output=tmp_path / "fail.json")


class _FakeJobProc:
    def __init__(self, killed: list[str], pid: int = 123, timeout: bool = False) -> None:
        self.pid, self.returncode, self._timeout, self._killed = pid, 0, timeout, killed

    def communicate(self, timeout: float = 0.0) -> tuple[str, str]:
        _ = timeout
        if self._timeout:
            raise subprocess.TimeoutExpired(["x"], 1.0)
        return "out", ""

    def kill(self) -> None:
        self._killed.append("kill")

    def wait(self, timeout: float = 0.0) -> int:
        _ = timeout
        return 0


def _make_fake_job_facade(fake_sub: object, killed: list[str]) -> object:
    def _facade(name: str, default: object) -> object:
        if name == "subprocess":
            return fake_sub
        if name == "_create_kill_on_close_job":
            return lambda *_a, **_k: 11
        if name in ("_assign_pid_to_job", "_resume_process_primary_thread"):
            return lambda *_a, **_k: False
        if name == "_terminate_process_tree_fallback":
            return lambda *_a, **_k: killed.append(name) or 0
        return default

    return _facade


def test_g4_dast_process_runner_job_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre _spawn_job_isolated_proc, _kill_timed_out_job_proc e _run_job_isolated_subprocess in-process."""
    killed: list[str] = []

    def _raise_os(*_a: object, **_k: object) -> None:
        raise OSError("no taskkill")

    fake_sub = types.SimpleNamespace(
        PIPE=-1, DEVNULL=-3, TimeoutExpired=subprocess.TimeoutExpired, CompletedProcess=subprocess.CompletedProcess,
        Popen=lambda *_a, **_k: _FakeJobProc(killed, timeout=True),
        run=_raise_os,
    )
    monkeypatch.setattr(dast_pr, "_facade_attr", _make_fake_job_facade(fake_sub, killed))
    with pytest.raises(subprocess.TimeoutExpired):
        dast_pr._run_job_isolated_subprocess(["py"], tmp_path, {}, 1.0)
    assert "kill" in killed and "_terminate_process_tree_fallback" in killed


def test_g4_dast_process_runner_trace_harness(tmp_path: Path) -> None:
    """[C-047] Copre build_traced_command (trace=False, python flags, -m, abs entry) e trace script."""
    assert dast_pr.build_traced_command(tmp_path, ["echo", "1"], None, False, {}, tmp_path / "c.json") == ["echo", "1"]
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    env: dict[str, str] = {}
    cmd = dast_pr.build_traced_command(tmp_path, [sys.executable, "-B", "-u", str(tmp_path / "app.py"), "--flag"], "app.py", True, env, tmp_path / "cov.json")
    assert "_nk_trace_harness.py" in cmd[2] and "--flag" in cmd and "_NK_TRACE_TARGET_PATH" in env
    cmd_m = dast_pr.build_traced_command(tmp_path, [sys.executable, "-m", "mod"], "app.py", True, env, tmp_path / "cov.json")
    assert "-m" in cmd_m and ast.parse(dast_pr._generate_trace_harness_script()) is not None


def test_g4_dast_staging_overlay_reparse_and_ignore(tmp_path: Path) -> None:
    """[C-047] Copre _is_blocked_reparse, _dir_exceeds_bytes, _build_sandbox_ignore_fn e _should_copy_root_dir."""
    base = tmp_path / "base"
    (base / "data").mkdir(parents=True)
    (base / "data" / "big.bin").write_bytes(b"0" * 50)
    (base / "custom_pkg").mkdir()
    assert dast_so._dir_exceeds_bytes(base / "data", 10) is True
    assert dast_so._should_copy_root_dir(base / "custom_pkg", set()) is True
    assert dast_so._should_copy_root_dir(base / ".hidden", set()) is False
    ign_fn = dast_so._build_sandbox_ignore_fn(base, max_heavy_bytes=10)
    assert "data" in ign_fn(str(base), ["data", "custom_pkg"])


def test_g4_dast_staging_overlay_prepare_and_snapshot(tmp_path: Path) -> None:
    """[C-047] Copre prepare_staging_overlay (lane_id, tombstones, builder strip) e nvme_staging_snapshot_ctx."""
    ws = tmp_path / "ws_ov_prep"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "del_me.py").write_text("x=1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l_ov" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l_ov" / "scripts" / "new.py").write_text("y=2\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l_ov" / ".deleted_files.json").write_text(json.dumps(["scripts/del_me.py"]), encoding="utf-8")
    with dast_so.nvme_staging_snapshot_ctx(ws / ".staging" / "lanes" / "l_ov", "l_ov") as snap_stg:
        with dast_sfs.ShadowSandbox("sb_g4_ov_prep") as sb:
            ov, dels, _ = dast_so.prepare_staging_overlay(ws, snap_stg, sb, "builder", lane_id="l_ov")
            assert "scripts/new.py" in ov and "scripts/del_me.py" in dels
            assert not (sb.sandbox_dir / "scripts" / "del_me.py").exists()


def test_g4_dast_e2e_audit_parsers_and_env(tmp_path: Path) -> None:
    """[C-048] Copre _parse_ast_guard_output, _build_pytest_metrics e _build_shadow_probe_env."""
    p_json = dast_ea._parse_ast_guard_output(1, '{"passed": false, "files_scanned": 2, "total_violations": 0}', "")
    p_txt = dast_ea._parse_ast_guard_output(1, "- [HIGH] bad\n", "err")
    assert (p_json["passed"], p_json["violations"], p_txt["violations"]) == (False, 1, 1)
    pt_dots = dast_ea._build_pytest_metrics(0, "... [100%]\n", "", 0.1)
    pt_skip = dast_ea._build_pytest_metrics(0, "1 passed, 1 skipped\n", "", 0.1)
    pt_empty = dast_ea._build_pytest_metrics(5, "no tests ran\n", "", 0.1)
    assert {"dot": pt_dots["tests_passed"], "sk": pt_skip["passed"], "emp": pt_empty["no_tests_collected"]} == {"dot": 3, "sk": False, "emp": True}
    env = dast_ea._build_shadow_probe_env(lambda: {"NK_CONVERSATION_ID": "x"}, str(tmp_path), tmp_path)
    assert "NK_CONVERSATION_ID" not in env and env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"


def test_g4_dast_e2e_audit_dispatch_and_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-048] Copre run_staging_shadow_verification (missing root, stubbed probes, report persist)."""
    assert dast_ea.run_staging_shadow_verification(tmp_path / "absent")["passed"] is False
    ws = tmp_path / "ws_ea_ok"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    monkeypatch.setattr(dast_ea, "_run_job_isolated_subprocess", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, '{"passed": true, "files_scanned": 1, "total_violations": 0}' if "ast_guard" in " ".join(cmd) else "1 passed in 0.1s", ""))
    res = dast_ea.run_staging_shadow_verification(ws, run_ast_guard=True, run_pytest=True, profile="builder")
    assert res["passed"] is True and res["sandbox_cleaned"] is True


def test_g4_dast_holdout_verify_locks_and_paths(tmp_path: Path) -> None:
    """[C-048] Copre _resolve_lock_rel_target, _overlaid_lock_result e _check_single_locked_entry."""
    assert dast_hv._resolve_lock_rel_target("oracle_lock.json", str(tmp_path / "tests"), tmp_path, tmp_path) == Path("tests")
    assert dast_hv._resolve_lock_rel_target("governance_lock.json", "/x/scripts", tmp_path, tmp_path) == Path("scripts")
    assert dast_hv._overlaid_lock_result("tests/test_a.py")[2] == ["overlaid_locked_holdout:tests/test_a.py"]
    sb = tmp_path / "sb"
    (sb / "tests").mkdir(parents=True)
    (sb / "tests" / "t.py").write_text("ok\n", encoding="utf-8")
    assert "escaped_lock_path" in dast_hv._check_single_locked_entry(sb, sb.resolve(), "../../x.py", "a" * 64, set(), set())[2][0]
    assert "deleted_locked" in dast_hv._check_single_locked_entry(sb, sb.resolve(), "t.py", "a" * 64, set(), {"tests/t.py"})[2][0]
    assert "modified_locked" in dast_hv._check_single_locked_entry(sb, sb.resolve(), "t.py", "a" * 64, set(), set())[2][0]


def test_g4_dast_holdout_verify_manifest_and_extra(tmp_path: Path) -> None:
    """[C-048] Copre _verify_prod_extra_lock, _load_and_compare_lock_pair e _missing_both_locks_result."""
    p_lk, s_lk = tmp_path / "p.json", tmp_path / "s.json"
    p_lk.write_text("{", encoding="utf-8")
    assert dast_hv._load_and_compare_lock_pair("x.json", p_lk, s_lk)[0] is None
    p_lk.write_text('{"files": {"a.py": "bad"}, "combined_sha256": "0"}', encoding="utf-8")
    s_lk.write_text('{"files": {"b.py": "bad"}, "combined_sha256": "0"}', encoding="utf-8")
    _, errs = dast_hv._load_and_compare_lock_pair("x.json", p_lk, s_lk)
    assert len(errs) == 1
    assert "Digest non valido" in str(dast_hv._verify_prod_extra_lock("x.json", p_lk, tmp_path, {"files": {"a.py": "bad"}, "combined_sha256": "a" * 64}, Path(".")))
    assert dast_hv._missing_both_locks_result("oracle_lock.json", True)[4] is False


def test_g4_dast_holdout_verify_sandbox_and_full(tmp_path: Path) -> None:
    """[C-048] Copre _verify_sandbox_lock_entries, _is_full_hub_repo e verify_sandbox_holdouts."""
    assert dast_hv.verify_sandbox_holdouts(tmp_path, tmp_path, "builder", [], [])["passed"] is False
    ws, sb = tmp_path / "ws_hv", tmp_path / "sb_hv"
    (ws / ".agents" / "skills").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "tensor_rsi.py").write_text("", encoding="utf-8")
    assert dast_hv._is_full_hub_repo(ws) is True
    (sb / "nk_tracking").mkdir(parents=True)
    (sb / "nk_tracking" / "oracle_lock.json").write_text("{", encoding="utf-8")
    assert len(dast_hv._verify_sandbox_lock_entries(sb, set(), set())[3]) == 1
    res = dast_hv.verify_sandbox_holdouts(ws, sb, "evaluator", [], [])
    assert res["passed"] is False and len(res["errors"]) >= 1


def test_g4_dast_holdout_assets_helpers(tmp_path: Path) -> None:
    """[C-048] Copre _is_protected_holdout_path, _validate_suite_dir e _collect_holdout_pair_errors."""
    assert dast_hah._is_protected_holdout_path("tests/evals/x.json", False) is True
    assert dast_hah._is_protected_holdout_path("tests/test_a.py", False) is False
    assert dast_hah._is_protected_holdout_path("tests/test_a.py", True) is True
    suite_d = tmp_path / "suite"
    suite_d.mkdir()
    assert len(dast_hah._validate_suite_dir(suite_d, False)) == 1
    (suite_d / "bad.json").write_text("{", encoding="utf-8")
    assert len(dast_hah._validate_suite_dir(suite_d, False)) == 1
    p_oh, s_oh = tmp_path / "p_oh", tmp_path / "s_oh"
    p_oh.mkdir()
    s_oh.mkdir()
    (p_oh / "h.json").write_text('{"a": 1}', encoding="utf-8")
    (s_oh / "extra.json").write_text("{", encoding="utf-8")
    errs = dast_hah._collect_holdout_pair_errors(p_oh, s_oh, True)
    assert len(errs) >= 2


def test_g4_dast_cli_script_mount_and_pythonpath(tmp_path: Path) -> None:
    """[C-047] Copre _resolve_hub_repo_root, _mount_script_into_overlay e _compose_sandbox_pythonpath."""
    assert dast_cli._resolve_hub_repo_root().is_dir()
    ov_root, stg_dir = tmp_path / "ov", tmp_path / "ov" / ".staging"
    (stg_dir / "scripts").mkdir(parents=True)
    (ov_root / "tests" / "evals").mkdir(parents=True)
    s1 = stg_dir / "scripts" / "p.py"
    s2 = ov_root / "tests" / "evals" / "h.py"
    s1.write_text("x=1\n", encoding="utf-8")
    s2.write_text("x=1\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_mount") as sb:
        rel1, roots1 = dast_cli._mount_script_into_overlay(sb, s1, ov_root, stg_dir, "builder", dast_sfs.copy_script_package_context, dast_const._BUILDER_STRIP_PATHS)
        assert rel1 == "scripts/p.py" and len(roots1) == 2
        with pytest.raises(ValueError, match="holdout"):
            dast_cli._mount_script_into_overlay(sb, s2, ov_root, stg_dir, "builder", dast_sfs.copy_script_package_context, dast_const._BUILDER_STRIP_PATHS)
        pp = dast_cli._compose_sandbox_pythonpath(sb.sandbox_dir, roots1, s1, "evaluator", False)
        assert str(sb.sandbox_dir) in pp


def test_g4_dast_cli_dispatch_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Copre _run_overlay_cli, _run_script_cli error paths e main() stubbed."""
    ws = tmp_path / "ws_dcli"
    (ws / "nk_tracking").mkdir(parents=True)
    args_ov = dast_cli._build_cli_parser().parse_args(["--overlay-staging", str(ws), "--lane-id", "l1", "--report-to-tracking", "--json"])
    rc_ov = dast_cli._run_overlay_cli(args_ov, lambda **_k: {"status": "PASS", "passed": True, "overlay_files_count": 1}, dast_pr.write_atomic_dast_report)
    assert rc_ov == 0 and "tracking_report_file" in capsys.readouterr().out
    assert dast_cli.main(["--script", str(tmp_path / "missing.py")]) == 1
    sc_f = tmp_path / "ok.py"
    sc_f.write_text("x = 1\n", encoding="utf-8")
    assert dast_cli.main(["--script", str(sc_f), "--overlay-staging", str(tmp_path / "no_ov"), "--json"]) == 1
    monkeypatch.setattr(dast_cli, "_run_overlay_cli", lambda *_a: 0)
    assert dast_cli.main(["--verify-holdout", "--profile", "evaluator"]) == 0


def test_g4_dast_cli_fe_cmd_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre main() --fe-cmd e fallback usage exit 1 in dast_sandbox_runner/cli.py."""
    from _internal.dast_sandbox_runner import fe_shadow

    monkeypatch.setattr(fe_shadow, "run_fe_shadow_cli_command", lambda *_a, **_k: 0)
    assert dast_cli.main(["--fe-cmd", "npm test", "--overlay-staging", str(tmp_path), "--json"]) == 0
    assert dast_cli.main([]) == 0
    assert dast_cli.main(["--profile", "builder", "--verify-holdout"]) == 1


def test_g4_w3_nk_common_temp_ws_and_pytest_summary(tmp_path: Path) -> None:
    """[W3] Verifica is_temp_workspace, _mirror_project_base e parse_pytest_summary."""
    assert nvme_sg.is_temp_workspace(tmp_path) is True
    assert nvme_sg.is_temp_workspace(Path("G:/Il mio Drive/Antigravity/NK_Hub")) is False
    src_ws, dst_ws = tmp_path / "src_m", tmp_path / "dst_m"
    (src_ws / "scripts").mkdir(parents=True)
    (src_ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    nvme_mh._mirror_project_base(src_ws, dst_ws)
    assert (dst_ws / "scripts" / "a.py").is_file()
    junit_p = tmp_path / "j.xml"
    junit_p.write_text('<testsuite tests="4" failures="1" errors="0" skipped="1"/>', encoding="utf-8")
    parsed = tas_ssot_io.parse_pytest_summary("2 passed, 1 failed, 1 skipped, 1 xfailed, 1 deselected in 0.2s", "", junit_xml_path=junit_p)
    assert {"p": parsed["passed"], "f": parsed["failed"], "s": parsed["skipped"], "x": parsed["xfailed"], "d": parsed["deselected"]} == {"p": 2, "f": 1, "s": 1, "x": 1, "d": 1}


class _FakeAsyncFuzzProc:
    pid = 999
    returncode = 0

    async def communicate(self) -> tuple[bytes, bytes]:
        return b"ok_out", b""

    def kill(self) -> None:
        return None

    async def wait(self) -> int:
        return 0


def _make_fake_aio_facade(fake_aio: object) -> object:
    def _facade(name: str, default: object) -> object:
        if name == "asyncio":
            return fake_aio
        if name == "_create_kill_on_close_job":
            return lambda *_a, **_k: None
        return default

    return _facade


def test_g4_dast_fuzzer_run_in_sandbox_stubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre DASTSandboxRunner.run_in_sandbox in-process tramite stub asyncio."""
    import asyncio

    async def _fake_exec(*_a: object, **_k: object) -> _FakeAsyncFuzzProc:
        return _FakeAsyncFuzzProc()

    fake_aio = types.SimpleNamespace(
        subprocess=types.SimpleNamespace(PIPE=-1, DEVNULL=-3),
        CancelledError=asyncio.CancelledError,
        sleep=asyncio.sleep,
        create_task=asyncio.create_task,
        create_subprocess_exec=_fake_exec,
    )
    monkeypatch.setattr(dast_fuzz, "_facade_attr", _make_fake_aio_facade(fake_aio))
    runner = dast_fuzz.DASTSandboxRunner(dast_const.SandboxConfig(timeout_sec=2.0, poll_interval_sec=0.01))
    with dast_sfs.ShadowSandbox("sb_g4_fuzz_stub") as sb:
        rep = asyncio.run(runner.run_in_sandbox(sb, [sys.executable, "-c", "pass"]))
    assert rep.success is True and rep.exit_code == 0 and "ok_out" in rep.stdout
    _ = tmp_path


def test_g4_dast_win32_job_and_constants() -> None:
    """[C-047] Copre SandboxConfig/SandboxTelemetryReport e rami win32_job."""
    cfg = dast_const.SandboxConfig(timeout_sec=3.0, max_memory_mb=128, trace_coverage=True)
    rep = dast_const.SandboxTelemetryReport(
        sandbox_id="sb1", sandbox_dir=".", command=["py"], exit_code=0,
        duration_sec=0.1, peak_memory_bytes=0, timed_out=False, memory_exceeded=False,
        stdout="", stderr="", success=True,
    )
    assert cfg.trace_coverage is True and rep.sandbox_id == "sb1"
    assert dast_wj._resume_process_primary_thread(0) is False
    assert isinstance(dast_const.win32_detached_flags(), int)


def test_g4_ast_guard_sast_constants_and_taint() -> None:
    """[C-043] Copre resolve_name_alias_with_shadow, update_sql_taint_for_name e scope SASTConstructChecker."""
    src = (
        "def q(cur, uid):\n"
        "    if True:\n"
        "        sql = f'SELECT * FROM t WHERE id={uid}'\n"
        "    sql2 = sql\n"
        "    cur.execute(sql2)\n"
        "class C:\n    x = 1\n"
    )
    assert "execute" in _c043_scan(sast_mod.SASTConstructChecker, src, target_file="src_app/q.py")
    chk = sast_mod.SASTConstructChecker()
    chk._scope_stack = [{"locals": {"a"}, "sql_taint": {"a"}}]
    assert sast_th.resolve_tainted_sql_name(chk, "a") == "tainted variable"
    sast_th.update_sql_taint_for_name(chk, "a", _eval_ast_expr("'safe'"))
    assert sast_th.resolve_tainted_sql_name(chk, "a") is None
