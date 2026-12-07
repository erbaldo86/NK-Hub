# -*- coding: utf-8 -*-
"""Suite Fast Grid-G4 (C-041..C-045, C-047, C-049, C-086) per AST Guard, DAST FS e Oracle L3."""

from __future__ import annotations

import ast
import asyncio
import gc
import importlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tests.conftest import (
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

from _internal.ast_guard_validator import (  # noqa: E402
    cli_helpers as agv_cli,
    frontend_static_checker as fe_chk,
    models as agv_models,
    overlay_helpers as ov_hlp,
    quality_diff_checker as qd_chk,
    quality_diff_rules as qd_rules,
    reexports as agv_reexp,
    sast_call_checks as sast_cc,
    sast_call_helpers as sast_ch,
    sast_checker as sast_mod,
    sast_eval,
    sast_expr_eval,
    sast_node_checks as sast_nc,
    sast_taint_helpers as sast_th,
    scope_bindings as sc_bind,
    scope_branch_helpers as sc_br,
    scope_checker as sc_chk,
    signature_collector as sig_col_mod,
    structural_loc_rules as loc_rules,
    test_anti_megatest_rules as am_rules,
    validator as agv_val,
    validator_helpers as agv_vh,
)
from _internal.dast_sandbox_runner import (  # noqa: E402
    cli as dast_cli,
    constants as dast_const,
    e2e_and_audit as dast_ea,
    e2e_pytest_helpers as dast_ep,
    fe_cmd_guard as dast_feg,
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
        exemptions=("tests/test_g4_fast.py::test_rules", "tests/test_g4_fast.py::test_p"),
    )
    assert ex_viols == []
    bare_viols = am_mod.check_test_file_anti_megatest(
        ast.parse(bad_src), bad_src, "tests/test_g4_fast.py",
        exemptions=("::test_rules", "::test_p"),
    )
    assert len(bare_viols) > 0
    cls_src = "class TestSample:\n    def test_big(self):\n" + ("        x = 1\n" * 62) + "        assert x == 1\n"
    cls_viols = am_mod.check_test_file_anti_megatest(ast.parse(cls_src), cls_src, "tests/test_g4_fast.py")
    assert any(v.rule_id == "QD-TEST-EFF-LOC" and "TestSample::test_big" in v.symbol_name for v in cls_viols)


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


def test_g4_sast_expr_eval_const_collapse_and_traversal() -> None:
    """[C-043] Copre eval_int_or_none, eval_const_mult_str, collapse_partial_str_chunks, edge operands e traversal/env."""
    chk = sast_mod.SASTConstructChecker()
    chk._const_str_vars = {"s": "ab", "p": "sub", "d": "sub"}
    chk._const_truthy_vars = {"tv": True}
    chk._const_falsy_vars = {"fv"}
    assert sast_expr_eval.eval_int_or_none(None) == (True, None)
    assert [sast_expr_eval.eval_int_or_none(_eval_ast_expr(e)) for e in ("True", "-(-1)")] == [(False, None), (False, None)]
    cases = (
        (sast_expr_eval.eval_const_mult_str, "s + 'c'", None),
        (sast_expr_eval.eval_const_mult_str, "3 * s", "ababab"),
        (sast_expr_eval.eval_const_mult_str, "s * 0", ""),
        (sast_expr_eval.eval_const_mult_str, "s * 3000", None),
        (sast_expr_eval.eval_const_mult_str, "'a' * -1", ""),
        (sast_expr_eval.eval_const_mult_str, "'a' * dyn", None),
        (sast_expr_eval.collapse_partial_str_chunks, "p + '/x'", ["sub/x"]),
        (sast_expr_eval.collapse_partial_str_chunks, "('a' + dyn) + 'b'", ["ab"]),
        (sast_expr_eval.collapse_partial_str_chunks, "('a' + 'b') + (dyn + 'c')", ["abc"]),
        (sast_expr_eval.collapse_partial_str_chunks, 'f"{p}/{dyn}/end"', ["sub/", "", "/end"]),
        (sast_expr_eval.collapse_partial_str_chunks, "dyn_call()", [""]),
        (sast_expr_eval._eval_const_container, "{1, 2}", (True, {1, 2})),
        (sast_expr_eval._eval_const_container, "(1, dyn)", (False, None)),
        (sast_expr_eval._eval_const_unary, "-True", (True, -1)),
        (sast_expr_eval._eval_const_unary, "-dyn", (False, None)),
        (sast_expr_eval._eval_const_unary, "~True", (False, None)),
        (sast_expr_eval._eval_const_binop, "1 << 2", (False, None)),
        (sast_expr_eval._eval_const_binop, "'a' + 'b'", (True, "ab")),
        (sast_expr_eval._eval_const_binop, "2 + 3", (True, 5)),
        (sast_expr_eval._eval_const_binop, "1 + dyn", (False, None)),
        (sast_expr_eval._eval_const_operand, "tv", (True, True)),
        (sast_expr_eval._eval_const_operand, "fv", (True, False)),
        (sast_expr_eval._eval_const_operand, "unknown_v", (False, None)),
        (sast_expr_eval.is_truthy_constant_expr, "not {}", True),
        (sast_expr_eval.is_truthy_constant_expr, "not ()", True),
        (sast_expr_eval.is_truthy_constant_expr, "f'hello'", True),
        (sast_expr_eval.is_truthy_constant_expr, "1 if False else 0", False),
        (sast_expr_eval.is_truthy_constant_expr, "int(1)", True),
        (sast_expr_eval.is_falsy_constant_expr, "None", True),
        (sast_expr_eval.is_falsy_constant_expr, "1 if False else 0", True),
        (sast_expr_eval.is_falsy_constant_expr, "False or 1", False),
        (sast_expr_eval.has_traversal_in_node, "'.' * 2", True),
        (sast_expr_eval.has_traversal_in_node, "'/'.join(['..', 'x'])", True),
        (sast_expr_eval.has_traversal_in_node, "'safe/path'", False),
        (sast_expr_eval.has_traversal_in_node, "f'{dyn}\\\\..'", True),
        (sast_expr_eval.has_traversal_in_node, "d + '/..'", True),
        (sast_expr_eval.find_literal_env_token_in_node, "'%TEMP%/a'", "%TEMP%"),
        (sast_expr_eval.find_literal_env_token_in_node, "f'{dyn}/%APPDATA%/x'", "%APPDATA%"),
        (sast_expr_eval.find_literal_env_token_in_node, "'plain'", None),
    )
    for fn, expr, exp in cases:
        assert fn(chk, _eval_ast_expr(expr)) == exp  # type: ignore[arg-type]


def test_g4_sast_expr_eval_ops_compare_and_truthiness() -> None:
    """[C-043] Copre unary/container/binop, compare ops e truthy/falsy edge."""
    chk = sast_mod.SASTConstructChecker()
    op_cases = (
        (sast_expr_eval._eval_const_unary, "not 0", (True, True)),
        (sast_expr_eval._eval_const_unary, "+5", (True, 5)),
        (sast_expr_eval._eval_const_unary, "~2", (True, -3)),
        (sast_expr_eval._eval_const_container, "(1, 2)", (True, (1, 2))),
        (sast_expr_eval._eval_const_container, "[1, 2]", (True, [1, 2])),
        (sast_expr_eval._eval_const_container, "{[1]}", (False, None)),
        (sast_expr_eval._eval_const_binop, "5 - 2", (True, 3)),
        (sast_expr_eval._eval_const_binop, "3 * 4", (True, 12)),
        (sast_expr_eval._eval_const_binop, "4 / 2", (False, None)),
        (sast_expr_eval.eval_const_compare, "1 == 1", (True, True)),
        (sast_expr_eval.eval_const_compare, "1 != 2", (True, True)),
        (sast_expr_eval.eval_const_compare, "1 <= 1", (True, True)),
        (sast_expr_eval.eval_const_compare, "3 > 2", (True, True)),
        (sast_expr_eval.eval_const_compare, "None is None", (True, True)),
        (sast_expr_eval.eval_const_compare, "1 is not None", (True, True)),
        (sast_expr_eval.eval_const_compare, "1 in (1, 2)", (True, True)),
        (sast_expr_eval.eval_const_compare, "3 not in [1, 2]", (True, True)),
        (sast_expr_eval.eval_const_compare, "1 < 0 < 2", (True, False)),
        (sast_expr_eval.eval_const_compare, "1 in 2", (False, False)),
    )
    for fn, expr, exp in op_cases:
        assert fn(chk, _eval_ast_expr(expr)) == exp  # type: ignore[arg-type]
    bool_cases = (
        (sast_expr_eval.is_truthy_constant_expr, "+1", True),
        (sast_expr_eval.is_truthy_constant_expr, "~0", True),
        (sast_expr_eval.is_truthy_constant_expr, "True and [1]", True),
        (sast_expr_eval.is_truthy_constant_expr, "{1: 2}", True),
        (sast_expr_eval.is_falsy_constant_expr, "not 1", True),
        (sast_expr_eval.is_falsy_constant_expr, "-0", False),
        (sast_expr_eval.is_falsy_constant_expr, "bool(0)", True),
        (sast_expr_eval.is_falsy_constant_expr, "1 > 2", True),
        (sast_expr_eval.is_falsy_constant_expr, "False or 0", True),
    )
    for fn, expr, exp in bool_cases:
        assert fn(chk, _eval_ast_expr(expr)) is exp


def test_g4_sast_eval_aliases_folding_and_namespace() -> None:
    """[C-043] Copre resolve_symbol_expr, bind_assignment_target, str folding e namespace/grants."""
    chk = sast_mod.SASTConstructChecker()
    chk._imported_aliases = {"sp": "subprocess"}
    assert sast_eval.resolve_symbol_expr(chk, _eval_ast_expr("(x := sp.run)")) == "subprocess.run"
    sast_eval.bind_assignment_target(chk, _eval_ast_expr("(a, b)"), _eval_ast_expr("('ok', True)"))
    assert chk._const_str_vars["a"] == "ok"
    assert chk._const_truthy_vars["b"] is True
    sast_eval.bind_assignment_target(chk, _eval_ast_expr("(a, b)"), _eval_ast_expr("dyn()"))
    assert "a" not in chk._const_str_vars
    assert "b" not in chk._const_truthy_vars
    for expr, exp in (
        ("'so'[::-1]", "os"), ("''.join(['e', 'x', 'e', 'c'])", "exec"),
        ("''.join(reversed('lave'))", "eval"), ("chr(65)", "A"),
        ("chr(-1)", None), ("f'{chr(65)}B'", "AB"),
    ):
        assert sast_eval.eval_const_str_expr(chk, _eval_ast_expr(expr)) == exp
    assert sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("reversed('ab')")) is True
    for ns_expr in ("globals()", "getattr(obj, '__globals__')", "obj.__dict__", "d['__builtins__']"):
        assert sast_eval.is_namespace_expr(chk, _eval_ast_expr(ns_expr)) is True
    assert sast_eval.is_grant_or_snapshot_expr(chk, _eval_ast_expr("self.grants")) is True
    assert sast_eval.is_grant_or_snapshot_expr(chk, _eval_ast_expr("items")) is False


def test_g4_scope_bindings_targets_patterns_and_locals() -> None:
    """[C-042] Copre extract_deleted_names, extract_target_names, pattern bindings e collect_func_local_bindings."""
    dels, tgts, pats = set(), set(), set()
    sc_bind.extract_deleted_names(_eval_ast_expr("(x, [y])"), dels)
    sc_bind.extract_target_names(_eval_ast_expr("(a, *rest)"), tgts)
    match_ast = ast.parse("match v:\n    case Point(x=px, y=py) as p:\n        pass\n    case [h, *t]:\n        pass\n    case {'k': kv, **mrest}:\n        pass\n").body[0]
    for c in match_ast.cases:  # type: ignore[attr-defined]
        sc_bind.extract_pattern_bindings(c.pattern, pats)
    assert dels == {"x", "y"}
    assert tgts == {"a", "rest"}
    assert {"px", "py", "p", "h", "t", "kv", "mrest"}.issubset(pats)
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
    assert "hide" not in loc
    assert globs == {"g1"}
    assert nonlocs == {"n1"}


def test_g4_scope_branch_helpers_and_terminates() -> None:
    """[C-042] Copre collect_module_global_bindings, bind_name_with_shared_decls, stmts_terminate, if_merge e type_alias."""
    tree = ast.parse("def f():\n    global gx\n    gx = 1\ndef h():\n    global miss\n")
    chk = sc_chk.ScopeIntegrityChecker(set())
    sc_br.push_scope_frames(chk, set())
    sc_br.push_scope_frames(chk, {"acc"}, is_class=False)
    sc_br.push_scope_frames(chk, set(), is_class=True)
    sc_br.push_scope_frames(chk, set(), nonlocal_decls={"acc"})
    sc_br.bind_name_with_shared_decls(chk, "acc")
    assert (sc_br.collect_module_global_bindings(tree), "acc" in chk.scope_stack[-1], "acc" in chk.scope_stack[2]) == ({"gx"}, True, True)
    term_cases = (
        ("if c:\n    return 1\nelse:\n    raise ValueError()\n", True),
        ("try:\n    return 1\nexcept Exception:\n    return 2\n", True),
        ("try:\n    x = 1\nfinally:\n    return 3\n", True),
        ("if c:\n    break\nelse:\n    continue\n", True),
        ("while True:\n    break\n", False),
        ("if c:\n    return 1\n", False),
        ("try:\n    a = 1\nexcept E:\n    return 1\n", False),
        ("try:\n    return 1\nexcept E:\n    a = 1\n", False),
        ("try:\n    a = 1\nexcept E:\n    return 2\nelse:\n    return 3\n", True),
    )
    for src, exp in term_cases:
        assert sc_br.stmts_terminate(ast.parse(src).body) is exp
    chk_e = sc_chk.ScopeIntegrityChecker(set())
    chk_e.scope_stack.clear()
    sc_br.visit_if_with_branch_merge(chk_e, ast.parse("if True:\n    pass\nelse:\n    1 + 2\n").body[0])  # type: ignore[arg-type]
    chk_ta = sc_chk.ScopeIntegrityChecker(set())
    sc_br.visit_type_alias_impl(chk_ta, types.SimpleNamespace(name="StrAlias", type_params=[types.SimpleNamespace(name="TP")], value=ast.parse("int", mode="eval").body))
    assert (
        _c042_scan(sc_chk.ScopeIntegrityChecker, "def f(flag):\n    if flag:\n        return 1\n    else:\n        x = 2\n    return x\n"),
        _c042_scan(sc_chk.ScopeIntegrityChecker, "def f(c):\n    if c:\n        x = 1\n    else:\n        raise ValueError()\n    return x\n"),
        {"StrAlias", "TP"}.issubset(chk_ta.scope_stack[0]),
        _c042_scan(sc_chk.ScopeIntegrityChecker, "def f():\n    global gw\n    _ = [gw := i for i in range(2)]\n    return gw\n"),
    ) == ("", "", True, "")


def test_g4_scope_checker_match_classes_and_try() -> None:
    """[C-042] Copre visit_match_impl, type_alias, walrus global, ClassDef, Lambda, Try, del, augassign e AsyncFor/AsyncWith."""
    src_m = (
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
    src_c = (
        "from __future__ import annotations\n"
        "class Box[T]:\n"
        "    val: UndefinedFwd\n"
        "    def fn(self, x: int = 1) -> int:\n"
        "        cb = lambda y, z=x: y + z\n"
        "        try:\n            return cb(1)\n"
        "        except Exception as exc:\n            return len(str(exc))\n"
    )
    ok_src = (
        "import pkg.mod\nfrom __future__ import annotations\n"
        "async def run(obj, arr, items, cm):\n"
        "    a, *b = items\n    obj.val = a\n    arr[0] = b[0]\n    obj.val += 1\n"
        "    ann_only: UndefFwd\n    del obj.val, arr[0], (a, [b])\n"
        "    async for item in items:\n        pass\n    else:\n        pass\n"
        "    async with cm as handle:\n        return (item, handle)\n"
    )
    assert (_c042_scan(sc_chk.ScopeIntegrityChecker, src_m), _c042_scan(sc_chk.ScopeIntegrityChecker, "type MyList[T] = list[T]\n"), _c042_scan(sc_chk.ScopeIntegrityChecker, src_c), _c042_scan(sc_chk.ScopeIntegrityChecker, ok_src)) == ("", "", "", "")
    assert "augmented assignment" in _c042_scan(sc_chk.ScopeIntegrityChecker, "def f():\n    x = 1\n    del x\n    x += 1\n")
    assert "augmented assignment" in _c042_scan(sc_chk.ScopeIntegrityChecker, "def f():\n    x += 1\n    x = 2\n")
    assert "Undefined name 'undef'" in _c042_scan(sc_chk.ScopeIntegrityChecker, "def f():\n    undef.x += 1\n")


def test_g4_quality_diff_rules_all_checks() -> None:
    """[C-044] Copre CC, nesting, silent except, pure const eval, tautology, @property/@getter/@setter/@deleter e omonimi."""
    src = (
        "def f(x, items):\n"
        "    if x == 1:\n        pass\n"
        "    elif x == 2:\n        for it in items:\n            pass\n        else:\n            pass\n"
        "    with ctx():\n        try:\n            pass\n        except Exception:\n            pass\n        finally:\n            pass\n"
        "    match x:\n        case 1:\n            return 1\n        case _:\n            return 0\n"
    )
    from _internal.ast_guard_validator import quality_diff_rule_helpers as qd_hlp

    fn = ast.parse(src).body[0]
    fn_sil = ast.parse("def f():\n    try:\n        x = 1\n    except:\n        'doc'\n    try:\n        x = 2\n    except ValueError:\n        pass\n    try:\n        x = 3\n    except (ValueError, Exception):\n        ...\n").body[0]
    assert (qd_rules.compute_cyclomatic_complexity(fn) >= 7, qd_rules.compute_max_nesting(fn), len(qd_rules.find_silent_except_handlers(fn_sil))) == (True, 2, 2)
    check_cases = (
        (qd_rules._eval_pure_const_node, _eval_ast_expr("5 // 2 == 2 and not False"), (True, True)),
        (qd_rules._eval_pure_const_node, _eval_ast_expr("1 // 0"), (False, None)),
        (qd_rules._eval_pure_const_node, _eval_ast_expr("7 % 3 == 1 or +1 == 1"), (True, True)),
        (qd_rules._eval_pure_const_node, _eval_ast_expr("'a' - 'b'"), (False, None)),
        (qd_rules._eval_pure_const_node, _eval_ast_expr("-True"), (False, None)),
        (qd_rules._eval_pure_const_node, _eval_ast_expr("-[1, 2][0]"), (False, None)),
        (qd_rules._eval_pure_const_node, _eval_ast_expr("(1, 2) == [1, 2]"), (True, False)),
        (qd_rules._eval_pure_const_node, _eval_ast_expr("'a' < 1"), (False, None)),
        (qd_rules._is_tautological_assert, ast.parse("assert x <= x").body[0], True),
        (qd_rules._is_tautological_assert, ast.parse("assert 1 + 1 == 2").body[0], True),
        (qd_rules._is_tautological_assert, ast.parse("assert fn(1) == 2").body[0], False),
        (qd_rules._is_test_verification_call, _eval_ast_expr("pytest.raises(ValueError)"), True),
        (qd_rules._is_test_verification_call, _eval_ast_expr("verify_ok()"), True),
        (qd_hlp.find_test_assert_issues, (ast.parse("def test_z():\n    def inner(): pass\n    x = 1\n").body[0], True), "QD-ZERO-ASSERT-TEST"),
        (qd_hlp.find_test_assert_issues, (ast.parse("def test_t():\n    assert 1 == 1\n").body[0], True), "QD-TAUTOLOGICAL-ASSERT"),
    )
    for fn_chk, node_arg, exp in check_cases:
        if isinstance(node_arg, tuple):
            assert [r[0] for r in fn_chk(*node_arg)] == [exp]  # type: ignore[arg-type]
        else:
            assert fn_chk(node_arg) == exp  # type: ignore[arg-type]
    src_m = (
        "def fn(x: int, xs: list[int]) -> int:\n"
        "    y = 1 if x > 0 else 0\n    vals = [i for i in xs if i > 0 and i < 10]\n"
        "    while x > 0:\n        if x == 1:\n            pass\n        elif x == 2:\n            pass\n        else:\n            pass\n        x -= 1\n    else:\n        pass\n"
        "    try:\n        pass\n    except ValueError:\n        pass\n    else:\n        pass\n    finally:\n        pass\n"
        "    match y:\n        case _ if y > 0:\n            return 1\n        case z:\n            return z\n        case _:\n            return 0\n"
        "class Box:\n    @property\n    def v(self) -> int: return 1\n    @v.getter\n    def v(self) -> int: return 1\n    @v.setter\n    def v(self, val: int) -> None: pass\n    @v.deleter\n    def v(self) -> None: pass\n"
        "def dup(): return 1\ndef dup(): return 2\n"
    )
    metrics = qd_rules.extract_function_metrics(ast.parse(src_m))
    assert (metrics["fn"]["cc"] >= 11, metrics["fn"]["nesting"], {"Box.v", "Box.v[getter]", "Box.v[setter]", "Box.v[deleter]", "dup"}.issubset(metrics.keys()), "dup@" in ",".join(metrics)) == (True, 2, True, True)


def test_g4_quality_diff_checker_grid_and_allowed(tmp_path: Path) -> None:
    """[C-044] Copre regole canoniche Grid-7 vs non-grid, QD-CC-LIMIT e glob allowed_files."""
    pre_code = "def test_keep(x: int) -> None:\n    assert x == 1\n"
    post_code = pre_code + "def test_extra(x: int) -> None:\n" + ("    assert (x, x) == (1, 1)\n" * 8)
    assert qd_chk.check_python_quality_diff(pre_code, post_code, target_file="tests/test_custom_non_grid.py") == []
    canon_v = qd_chk.check_python_quality_diff(pre_code, post_code, target_file="tests/test_g4_fast.py")
    assert [v.rule_id for v in canon_v] == ["QD-TEST-ASSERT-BUDGET"]
    nest_post = "def test_deep(x: int) -> None:\n    if x:\n        if x > 1:\n            if x > 2:\n                assert x > 0\n"
    assert qd_chk.check_python_quality_diff("", nest_post, target_file="tests/test_g4_fast.py")[0].rule_id == "QD-TEST-NESTING"
    assert qd_chk.check_python_quality_diff("", nest_post, target_file="tests/test_custom_non_grid.py") == []
    bad_new = "def big(x):\n" + "\n".join(f"    if x == {i}:\n        return {i}" for i in range(16)) + "\n"
    assert any(v.rule_id == "QD-CC-LIMIT" for v in qd_chk.check_python_quality_diff("", bad_new, "scripts/new_mod.py"))
    stg = tmp_path / "stg"
    (stg / "scripts").mkdir(parents=True)
    f_ok = stg / "scripts" / "ok.py"
    f_ok.write_text("x = 1\n", encoding="utf-8")
    assert qd_chk.check_allowed_files([f_ok], stg, ["scripts/ok.py"]) == []
    assert qd_chk.check_allowed_files([f_ok], stg, ["tests/"])[0].rule_id == "QD-SCOPE-CREEP"


def test_g4_frontend_static_checker_lexer_and_differential() -> None:
    """[C-044] Copre lexer JS/TS/CSS (regex, template literal, unclosed) e _scan_frontend_differential."""
    js = "/* multi\nline */\nconst s = \"a\\\"b\";\nconst r = /abc\\/[0-9]+/gi;\nconst d = 10 / 2; // div\n"
    stripped = fe_chk._strip_comments_preserve_lines(js, is_css=False)
    js2 = "const s = `a\\`b`;\nconst re = /[/]\\//i;\nconst unclosed = \"abc;\n/* unclosed"
    cleaned2 = fe_chk._strip_comments_preserve_lines(js2, is_css=False)
    css_clean = fe_chk._strip_comments_preserve_lines("// not comment in css\n/* css comment\n*/\n.a { color: red; }", is_css=True)
    assert (len(stripped.splitlines()), "multi" not in stripped, "/abc\\/[0-9]+/gi" in stripped, "div" not in stripped) == (len(js.splitlines()), True, True, True)
    assert ("`a\\`b`" in cleaned2, "/[/]\\//i" in cleaned2, "// not comment in css" in css_clean, "css comment" not in css_clean) == (True, True, True, True)
    assert (fe_chk._try_consume_regex_literal("/unclosed\n", 0), fe_chk._try_consume_regex_literal("/a\\\n/", 0)) == (None, None)
    assert (fe_chk.scan_frontend_code("x = 1", "README.md"), fe_chk.scan_frontend_code("const a = 1;", "a.ts", pre_code="const a = 1;")) == ([], [])
    pre = "const a = 1;\nconst old = eval('0');\n"
    post = "const a = 2;\nconst old = eval('0');\nconst nw = eval('1');\n"
    viols = fe_chk.scan_frontend_code(post, "src/app.ts", pre_code=pre)
    pre2 = "const a = eval('1');\nconst b = 1;\nconst c = eval('2');\n"
    viols_rep = fe_chk.scan_frontend_code("const a = eval('1');\nconst b = eval('3');\n", "src/app.ts", pre_code=pre2)
    viols_eq = fe_chk.scan_frontend_code("const a = eval('1'); eval('x');\nconst b = 1;\nconst c = eval('2');\n", "src/app.ts", pre_code=pre2)
    assert ((len(viols), viols[0].line_number), (len(viols_rep), viols_rep[0].rule_id), len(viols_eq)) == ((1, 3), (1, "FE-DYNAMIC-EXEC"), 1)


def test_g4_sast_call_helpers_all_vectors() -> None:
    """[C-043] Copre import_module, subprocess, yaml, path traversal e dynamic attr access."""
    assert "importlib.import_module" in _c043_scan(sast_mod.SASTConstructChecker, "import importlib\nimportlib.import_module(name='os')\n")
    assert "subprocess.getoutput" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.getoutput('id')\n")
    assert "subprocess.run" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['id'], **kw)\n")
    assert "subprocess.Popen" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.Popen(['id'], -1, None, None, None, None, None, False, True)\n")
    assert "subprocess.run" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['../bad'])\n")
    assert "subprocess.run" in _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['$env:TEMP/x'])\n")
    assert "yaml.unsafe_load" in _c043_scan(sast_mod.SASTConstructChecker, "import yaml\nyaml.unsafe_load('a: 1')\n")
    assert "yaml.load" in _c043_scan(sast_mod.SASTConstructChecker, "import yaml\nyaml.load('a: 1')\n")
    assert _c043_scan(sast_mod.SASTConstructChecker, "import yaml\nyaml.load('a: 1', Loader=yaml.SafeLoader)\n") == []
    assert "open" in _c043_scan(sast_mod.SASTConstructChecker, "open(*['../x'])\n")
    assert "ctypes.windll" in _c043_scan(sast_mod.SASTConstructChecker, "import ctypes\ngetattr(ctypes, 'windll')\n")
    assert "SAST-GAMING-D02" in _c043_scan(sast_mod.SASTConstructChecker, "import inspect\ngetattr(inspect, 'currentframe')()\n", target_file="scripts/app.py")


def test_g4_sast_call_checks_indirect_attribute_and_mock() -> None:
    """[C-043] Copre map/partial, attrgetter/methodcaller, pty, pickle, __getattribute__ e mock."""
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
    assert "__getattribute__" in _c043_scan(sast_mod.SASTConstructChecker, "obj.__getattribute__('__subclasses__')\n")
    assert "namespace.get" in _c043_scan(sast_mod.SASTConstructChecker, "globals().get('eval')\n")
    assert "Path.joinpath" in _c043_scan(sast_mod.SASTConstructChecker, "p.joinpath('..', 'sec')\n")
    assert "Path.joinpath" in _c043_scan(sast_mod.SASTConstructChecker, "p.joinpath('%TEMP%')\n")
    assert "obj.MagicMock" in _c043_scan(sast_mod.SASTConstructChecker, "obj.MagicMock()\n")
    assert "SAST-GAMING-D02" in _c043_scan(sast_mod.SASTConstructChecker, "import inspect\ninspect.currentframe()\n", target_file="scripts/a.py")


def test_g4_signature_collector_roles_params_and_unpack() -> None:
    """[C-041] Copre @property/@deleter/@getter, skip_unparse, unpack target e vararg/kwarg."""
    src_r = (
        "type AliasX = int\n"
        "a, (b, *c) = 1, (2, 3)\n"
        "ann: int = 1\n"
        "for k, [v, z] in []:\n    pass\n"
        "async for ak in []:\n    pass\n"
        "with ctx() as w:\n    pass\n"
        "async with acm() as aw:\n    pass\n"
        "try:\n    pass\nexcept Exception as ex:\n    pass\n"
        "async def af(x: int) -> None:\n    pass\n"
        "class Outer:\n    class Inner:\n        def m(self): pass\n"
        "class Box:\n    @property\n    def x(self): return 1\n    @x.getter\n    def x(self): return 1\n    @x.deleter\n    def x(self): pass\n"
    )
    col_r = sig_col_mod.SignatureCollector()
    col_r.skip_unparse = True  # type: ignore[attr-defined]
    col_r.visit(ast.parse(src_r))
    assert {"AliasX", "a", "b", "c", "ann", "k", "v", "z", "ak", "w", "aw", "ex", "af"}.issubset(col_r.defined_globals)
    assert {"Box.x", "Box.x[getter]", "Box.x[deleter]", "Inner.m", "af"}.issubset(col_r.signatures.keys())
    assert "Outer.Inner" in col_r.class_bases
    src_p = (
        "import os, sys as s\nfrom pathlib import Path as P\n"
        "def api(a: int, /, b: str = 'x', *args: float, c: bool = True, **kw: dict) -> list[int]:\n"
        "    def inner():\n        pass\n"
        "    return [a]\n"
    )
    col_p = sig_col_mod.SignatureCollector()
    col_p.visit(ast.parse(src_p))
    sig = col_p.signatures["api"]
    assert {"pos": sig.posonly_args, "kw_def": sig.kwonly_with_defaults, "var": sig.vararg, "kw": sig.kwarg} == {"pos": ["a"], "kw_def": ["c"], "var": "args", "kw": "kw"}
    assert "inner" not in col_p.signatures
    assert {"os", "s", "P"}.issubset(col_p.imported_names)


def test_g4_overlay_helpers_roots_deleted_and_merge(tmp_path: Path) -> None:
    """[C-046] Copre is_deleted_rel_path, resolve_overlay_roots, deleted manifest e merge py/fe."""
    ws = tmp_path / "ws_ov"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/old.py"]), encoding="utf-8")
    assert ov_hlp.is_deleted_rel_path("scripts/old/sub.py", {"scripts/old"}) is True
    assert ov_hlp.is_deleted_rel_path("", set()) is False
    pr, sr = ov_hlp.resolve_overlay_roots(types.SimpleNamespace(stage_dir=None, lane_id="l1"), ws, [("all", False)])
    assert pr == ws.resolve()
    assert sr.name == "l1"
    assert "scripts/old.py" in ov_hlp.load_deleted_manifest_set(ws / ".staging")
    ws_m = tmp_path / "ws_merge"
    (ws_m / "scripts").mkdir(parents=True)
    (ws_m / ".staging" / "scripts").mkdir(parents=True)
    (ws_m / ".staging" / "lanes" / "skip_me").mkdir(parents=True)
    (ws_m / "scripts" / "keep.py").write_text("x=1\n", encoding="utf-8")
    (ws_m / "scripts" / "del.py").write_text("x=1\n", encoding="utf-8")
    (ws_m / ".staging" / "scripts" / "new.py").write_text("x=2\n", encoding="utf-8")
    (ws_m / ".staging" / "scripts" / "app.ts").write_text("const a = 1;\n", encoding="utf-8")
    (ws_m / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/del.py"]), encoding="utf-8")
    py_f, tgts, pr_m, sr_m, dset, err = ov_hlp.resolve_overlay_scan_files([("all", False)], types.SimpleNamespace(stage_dir=None, lane_id=None), ws_m)
    fe_f = ov_hlp.collect_overlay_frontend_files(tgts, pr_m, sr_m, dset, [".tsx", ".ts"], ["node_modules"])
    sub_f = ws_m / "scripts" / "keep.py"
    pr_f, _sr_f = ov_hlp.resolve_overlay_roots(types.SimpleNamespace(stage_dir=None, lane_id=None), tmp_path / "no_stg_root", [(str(sub_f), False)])
    assert (err is None, {p.name for p in py_f} == {"keep.py", "new.py"}, [p.name for p in fe_f] == ["app.ts"]) == (True, True, True)
    assert (pr_f == ws_m.resolve(), ov_hlp._iter_py_entries(None), ov_hlp._iter_py_entries(sub_f), ov_hlp._iter_py_entries(ws_m / ".staging" / "scripts" / "app.ts")) == (True, [], [sub_f], [])


def test_g4_oracle_dom_models_and_resolve(tmp_path: Path) -> None:
    """[C-049] Copre chiusure implicite HTML5, _record_indexed_dom_node, Pydantic strict e resolve_expected_source."""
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
    assert "ignored_js" not in txt
    assert "A" in txt
    assert "F" in txt
    node = ora_dom.DOMNode(tag="h1", attrs={"id": "t1", "class": "hero bold"}, text="Hello")
    tags, ids, classes, texts, headings = set(), set(), set(), [], {}
    ora_dom._record_indexed_dom_node(node, tags, ids, classes, texts, headings)
    assert {"tag": "h1" in tags, "id": "t1" in ids, "cls": {"hero", "bold"}.issubset(classes), "h": headings["h1"]} == {"tag": True, "id": True, "cls": True, "h": ["Hello"]}
    with pytest.raises(Exception):
        ora_dom.DOMDeltaItem(change_type="ADDED", path="/", extra=1)  # type: ignore[call-arg]
    ora_mod = load_nk_script_module("oracle_evaluator_l3")
    assert ora_mod.resolve_html_source("<div>raw</div>") == "<div>raw</div>"
    md_f = tmp_path / "exp.md"
    md_f.write_text("# Header\n", encoding="utf-8")
    txt_exp, kind = ora_mod.resolve_expected_source(str(md_f), allowed_roots=[tmp_path])
    assert kind == "md"
    assert "# Header" in txt_exp
    with pytest.raises((ValueError, FileNotFoundError)):
        ora_mod.resolve_html_source(str(tmp_path / "missing.html"), allowed_roots=[tmp_path])


def test_g4_dast_sandbox_fs_paths_and_env(tmp_path: Path) -> None:
    """[C-047] Copre _resolve_confined_sandbox_path, env filter, SandboxConfig/TelemetryReport e win32_job."""
    for bad in ("", "a\x00b", "C:rel", "//server/share/x", "a/../b"):
        with pytest.raises(ValueError):
            dast_sfs._resolve_confined_sandbox_path(tmp_path, bad)
    cfg = dast_const.SandboxConfig(timeout_sec=3.0, max_memory_mb=128, trace_coverage=True)
    rep = dast_const.SandboxTelemetryReport(
        sandbox_id="sb1", sandbox_dir=".", command=["py"], exit_code=0,
        duration_sec=0.1, peak_memory_bytes=0, timed_out=False, memory_exceeded=False,
        stdout="", stderr="", success=True,
    )
    assert (
        dast_sfs._is_sensitive_or_blocked_env_key("MY_SECRET_VAR"),
        dast_sfs._is_sensitive_or_blocked_env_key("SAFE_PATH"),
        dast_sfs._validate_sandbox_id(None).startswith("nk_sandbox_"),
        cfg.trace_coverage,
        rep.sandbox_id,
        dast_wj._resume_process_primary_thread(0),
        isinstance(dast_const.win32_detached_flags(), int),
    ) == (True, False, True, True, "sb1", False, True)


def test_g4_dast_process_runner_paths_and_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre resolve_dast_report_path, write_atomic_dast_report, _dir_exceeds_bytes e ignore."""
    p_dir = dast_pr.resolve_dast_report_path(explicit_output=tmp_path)
    p_slash = dast_pr.resolve_dast_report_path(explicit_output=f"{tmp_path}/")
    p_lane = dast_pr.resolve_dast_report_path(tmp_path, lane_id="l_g4", repo_root=tmp_path)
    ok_p = dast_pr.write_atomic_dast_report({"ok": True}, tmp_path, explicit_output=tmp_path / "out.json")
    assert (p_dir.name.startswith("dast_report_"), p_slash.name.startswith("dast_report_"), "l_g4" in p_lane.name, ok_p.is_file()) == (True, True, True, True)
    monkeypatch.setattr(dast_pr, "atomic_write_json", lambda *_a, **_k: (False, "reparse blocked"))
    with pytest.raises(OSError, match="reparse blocked"):
        dast_pr.write_atomic_dast_report({"ok": False}, tmp_path, explicit_output=tmp_path / "fail.json")
    base = tmp_path / "base"
    (base / "data").mkdir(parents=True)
    (base / "data" / "big.bin").write_bytes(b"0" * 50)
    (base / "custom_pkg").mkdir()
    ign_fn = dast_so._build_sandbox_ignore_fn(base, max_heavy_bytes=10)
    assert (dast_so._dir_exceeds_bytes(base / "data", 10), dast_so._should_copy_root_dir(base / "custom_pkg", set()), dast_so._should_copy_root_dir(base / ".hidden", set()), "data" in ign_fn(str(base), ["data", "custom_pkg"])) == (True, True, False, True)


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


def _make_fake_job_facade(fake_sub: object, killed: list[str], *, allow_attach: bool = True) -> object:
    def _facade(name: str, default: object) -> object:
        if name == "subprocess":
            return fake_sub
        if name == "sys":
            return types.SimpleNamespace(platform="win32")
        if name == "_create_kill_on_close_job":
            return lambda *_a, **_k: 11
        if name in ("_assign_pid_to_job", "_resume_process_primary_thread"):
            return lambda *_a, **_k: allow_attach
        if name == "_close_job_handle_safe":
            return lambda *_a, **_k: None
        if name == "_terminate_process_tree_fallback":
            return lambda *_a, **_k: killed.append(name) or 0
        return default

    return _facade


def test_g4_dast_process_runner_job_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre _spawn_job_isolated_proc fail-closed, _kill_timed_out_job_proc, _run_job_isolated_subprocess e build_traced_command."""
    killed: list[str] = []

    def _raise_os(*_a: object, **_k: object) -> None:
        raise OSError("no taskkill")

    fake_sub = types.SimpleNamespace(
        PIPE=-1, DEVNULL=-3, TimeoutExpired=subprocess.TimeoutExpired, CompletedProcess=subprocess.CompletedProcess,
        Popen=lambda *_a, **_k: _FakeJobProc(killed, timeout=True),
        run=_raise_os,
    )
    monkeypatch.setattr(dast_pr, "_facade_attr", _make_fake_job_facade(fake_sub, killed, allow_attach=False))
    with pytest.raises(OSError, match="AssignProcessToJobObject"):
        dast_pr._run_job_isolated_subprocess(["py"], tmp_path, {}, 1.0)
    assert "kill" in killed
    killed.clear()
    monkeypatch.setattr(dast_pr, "_facade_attr", _make_fake_job_facade(fake_sub, killed, allow_attach=True))
    with pytest.raises(subprocess.TimeoutExpired):
        dast_pr._run_job_isolated_subprocess(["py"], tmp_path, {}, 1.0)
    assert "kill" in killed and "_terminate_process_tree_fallback" in killed

    assert dast_pr.build_traced_command(tmp_path, ["echo", "1"], None, False, {}, tmp_path / "c.json") == ["echo", "1"]
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "helper_entry").write_text("x = 2\n", encoding="utf-8")
    env: dict[str, str] = {}
    cov_f = tmp_path / "cov.json"
    cmd_abs = dast_pr.build_traced_command(tmp_path, [sys.executable, "-B", "-u", str(tmp_path / "app.py"), "--flag"], "app.py", True, env, cov_f)
    cmd_empty = dast_pr.build_traced_command(tmp_path, [sys.executable], "app.py", True, env, cov_f)
    cmd_match = dast_pr.build_traced_command(tmp_path, [sys.executable, "app.py", "--x"], "app.py", True, env, cov_f)
    cmd_exist = dast_pr.build_traced_command(tmp_path, [sys.executable, "helper_entry", "--y"], "app.py", True, env, cov_f)
    cmd_esc = dast_pr.build_traced_command(tmp_path, [sys.executable, "../escape", "--y"], "app.py", True, env, cov_f)
    cmd_miss = dast_pr.build_traced_command(tmp_path, [sys.executable, "missing_entry", "--y"], "app.py", True, env, cov_f)
    cmd_nonpy = dast_pr.build_traced_command(tmp_path, ["sub.py", "--z"], "app.py", True, env, cov_f)
    cmd_m = dast_pr.build_traced_command(tmp_path, [sys.executable, "-m", "mod"], "app.py", True, env, cov_f)
    pairs = (
        ("_nk_trace_harness.py" in cmd_abs[2], True),
        ("--flag" in cmd_abs, True),
        ("_NK_TRACE_TARGET_PATH" in env, True),
        (Path(cmd_empty[4]).name, "app.py"),
        ((Path(cmd_match[4]).name, "--x" in cmd_match), ("app.py", True)),
        ((Path(cmd_exist[4]).name, "--y" in cmd_exist), ("helper_entry", True)),
        ((Path(cmd_esc[4]).name, "../escape" in cmd_esc), ("app.py", True)),
        ((Path(cmd_miss[4]).name, "missing_entry" in cmd_miss), ("app.py", True)),
        ((Path(cmd_nonpy[4]).name, "--z" in cmd_nonpy), ("sub.py", True)),
        (("-m" in cmd_m, ast.parse(dast_pr._generate_trace_harness_script()) is not None), (True, True)),
    )
    for got, exp in pairs:
        assert got == exp


def test_g4_dast_holdout_verify_locks_and_manifest(tmp_path: Path) -> None:
    """[C-048] Copre _resolve_lock_rel_target, _overlaid_lock_result, _check_single_locked_entry e lock pair."""
    assert dast_hv._resolve_lock_rel_target("oracle_lock.json", str(tmp_path / "tests"), tmp_path, tmp_path) == Path("tests")
    assert dast_hv._resolve_lock_rel_target("governance_lock.json", "/x/scripts", tmp_path, tmp_path) == Path("scripts")
    assert dast_hv._resolve_lock_rel_target("g.json", "/z/nk_tracking/oracle_holdout", tmp_path, tmp_path) == Path("nk_tracking/oracle_holdout")
    assert dast_hv._resolve_lock_rel_target("g.json", f"/z/{tmp_path.name}", tmp_path, tmp_path) == Path(".")
    assert dast_hv._overlaid_lock_result("tests/test_a.py")[2] == ["overlaid_locked_holdout:tests/test_a.py"]
    assert dast_hv._overlaid_lock_result("scripts/ok.py") == (0, ["scripts/ok.py"], [])
    sb = tmp_path / "sb"
    (sb / "tests").mkdir(parents=True)
    t_f = sb / "tests" / "t.py"
    t_f.write_text("ok\n", encoding="utf-8")
    t_sha = dast_hah.compute_lf_sha256(t_f)
    assert dast_hv._check_single_locked_entry(sb, sb.resolve(), "t.py", t_sha, set(), set()) == (1, [], [])
    assert "missing_locked" in dast_hv._check_single_locked_entry(sb, sb.resolve(), "abs.py", t_sha, set(), set())[2][0]
    assert "escaped_lock_path" in dast_hv._check_single_locked_entry(sb, sb.resolve(), "../../x.py", "a" * 64, set(), set())[2][0]
    assert "deleted_locked" in dast_hv._check_single_locked_entry(sb, sb.resolve(), "t.py", "a" * 64, set(), {"tests/t.py"})[2][0]
    assert "modified_locked" in dast_hv._check_single_locked_entry(sb, sb.resolve(), "t.py", "a" * 64, set(), set())[2][0]
    p_lk, s_lk = tmp_path / "p.json", tmp_path / "s.json"
    p_lk.write_text("{", encoding="utf-8")
    assert dast_hv._load_and_compare_lock_pair("x.json", p_lk, s_lk)[0] is None
    p_lk.write_text('{"files": {"a.py": "bad"}, "combined_sha256": "0"}', encoding="utf-8")
    s_lk.write_text('{"files": {"b.py": "bad"}, "combined_sha256": "0"}', encoding="utf-8")
    _, errs = dast_hv._load_and_compare_lock_pair("x.json", p_lk, s_lk)
    assert len(errs) == 1
    assert "Digest non valido" in str(dast_hv._verify_prod_extra_lock("x.json", p_lk, tmp_path, {"files": {"a.py": "bad"}, "combined_sha256": "a" * 64}, Path(".")))
    assert dast_hv._missing_both_locks_result("oracle_lock.json", True)[4] is False


def test_g4_dast_holdout_verify_sandbox_and_assets(tmp_path: Path) -> None:
    """[C-048] Copre _verify_sandbox_lock_entries, verify_sandbox_holdouts e holdout_assets_helpers."""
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
    assert res["passed"] is False
    assert len(res["errors"]) >= 1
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
    assert len(dast_hah._collect_holdout_pair_errors(p_oh, s_oh, True)) >= 2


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


def test_g4_ast_guard_sast_constants_and_taint() -> None:
    """[C-043] Copre validate_code_edit, resolve_name_alias_with_shadow, update_sql_taint_for_name e scope SASTConstructChecker."""
    syn = agv_val.ASTGuardValidator.validate_code_edit("def f(): pass", "def f(:")
    src = (
        "def q(cur, uid):\n"
        "    if True:\n"
        "        sql = f'SELECT * FROM t WHERE id={uid}'\n"
        "    sql2 = sql\n"
        "    cur.execute(sql2)\n"
        "class C:\n    x = 1\n"
    )
    chk = sast_mod.SASTConstructChecker()
    chk._scope_stack = [{"locals": {"a"}, "sql_taint": {"a"}}]
    before_taint = sast_th.resolve_tainted_sql_name(chk, "a")
    sast_th.update_sql_taint_for_name(chk, "a", _eval_ast_expr("'safe'"))
    assert (
        syn.is_valid,
        syn.violations[0].violation_type.value,
        "execute" in _c043_scan(sast_mod.SASTConstructChecker, src, target_file="src_app/q.py"),
        before_taint,
        sast_th.resolve_tainted_sql_name(chk, "a"),
    ) == (False, "SYNTAX_ERROR", True, "tainted variable", None)


def test_wd1_dast_g45_dyn03_signing_and_job_limits(
    isolated_nk_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W_D1] Verifica G45-08 reparse/ignore, DYN-03 args, npm dedupe, job limits e firma HMAC report DAST."""
    from _internal.dast_sandbox_runner import fe_cmd_guard
    from _internal.nk_common.report_signing import verify_report_payload

    _ = isolated_nk_env
    assert dast_ep._build_sandbox_pytest_args("builder", ["tests/evals"]) == ("-q", "--tb=short", "--import-mode=importlib", "-k", "not test_skill_evals_golden_set")
    with pytest.raises(ValueError):
        fe_cmd_guard.assert_no_node_modules_mutation_cmd("npm dedupe")
    assert fe_cmd_guard.assert_no_node_modules_mutation_cmd("npm test") is None

    ign = dast_so._build_sandbox_ignore_fn(tmp_path, max_heavy_bytes=1024)(str(tmp_path / "sub"), ["a.py", ".env", "k.pem", "x.key", "d.sqlite"])
    assert {".env", "k.pem", "x.key", "d.sqlite"}.issubset(ign)

    monkeypatch.setattr(dast_so, "_is_reparse_entry", lambda p: Path(p).name == "bad_stg")
    with pytest.raises(ValueError, match="Symlink o junction"):
        dast_so.snapshot_overlay_staging_to_nvme(tmp_path / "bad_stg", "l1")
    monkeypatch.undo()

    captured: list[tuple[int, int]] = []
    fake_k32 = types.SimpleNamespace(SetInformationJobObject=lambda _h, _c, _p, _s: captured.append((_c, _s)) or True, CloseHandle=lambda _h: True)
    assert dast_wj._configure_kill_on_close_job(fake_k32, 11, max_memory_bytes=4096, max_active_processes=8) is True
    assert captured and captured[0][0] == dast_const.JobObjectExtendedLimitInformation

    ws = tmp_path / "ws_sig"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts/a.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "tests/test_a.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    monkeypatch.setattr(dast_ea, "_run_job_isolated_subprocess", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, '{"passed": true, "files_scanned": 1, "total_violations": 0}' if "ast_guard" in " ".join(cmd) else "1 passed in 0.1s", ""))
    rep = dast_ea.run_staging_shadow_verification(ws, run_ast_guard=True, run_pytest=True, profile="builder")
    assert verify_report_payload("dast", rep, ws) == (True, "ok")


def test_wd1_heal_cache_and_memory_hardening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W_D1] Verifica EX-11 Healing confinamento/orphan cleanup, hit_count/finalizer API Cache e Unicode/WAL Memory."""
    from _internal.healing_snapshot_rollback.manager_and_cli import HealingSnapshotManager
    from _internal.healing_snapshot_rollback.models_and_io import FileSnapshot, _restore_single_entry
    from _internal.memory_3tier_engine import engine_core as mem_ec, search_bm25_dense as mem_bm
    from deterministic_api_cache import DeterministicApiCache

    repo = tmp_path / "heal_repo"
    repo.mkdir()
    outside_f = tmp_path / "outside.txt"
    fs_out = FileSnapshot(relative_path="outside.txt", absolute_path=str(outside_f), sha256_hash="", content="x", content_b64="", exists_before=True)
    assert _restore_single_entry(outside_f, fs_out, str(tmp_path), lambda *_a: None, repo_root=repo) is False
    mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", repo_root=repo)
    orphan_d = tmp_path / "snaps" / "snap_orphan_1"
    orphan_d.mkdir()
    mgr.cleanup()
    assert not orphan_d.exists()

    monkeypatch.delenv("NK_FORCE_NETWORK_REFRESH", raising=False)
    cache = DeterministicApiCache(db_path=tmp_path / "api_wd1.db", ttl_seconds=60.0)
    cache.set("https://api.test/v1", 200, "ok", headers={"X-Test": "1"})
    hits_before = cache.get_stats()["total_hits"]
    assert cache.get("https://api.test/v1") == (200, "ok", {"X-Test": "1"})
    assert cache.get_stats()["total_hits"] == hits_before + 1
    with cache._connection() as conn:
        conn.execute("UPDATE api_cache SET response_headers = '{bad' WHERE endpoint = 'https://api.test/v1'")
    assert cache.get("https://api.test/v1")[2] == {}  # type: ignore[index]
    del cache
    gc.collect()

    assert "perché" in mem_bm.PureBM25(["perché test"])._tokenize("perché perché")
    assert mem_bm._has_significant_overlap("perché", "perché si") is True
    eng = mem_ec.ThreeTierMemoryEngine(tmp_path / "mem_wd1", cache_dir=tmp_path / "mem_cache")
    eng.close()
    assert eng._cold_conn_ref[0] is None


def test_g4_scope_branch_helpers_global_nonlocal_and_ann() -> None:
    """[C-042] Copre collect_module_global_bindings (import/for/with/except/def skip) e annotazioni."""
    src_g = (
        "def f():\n"
        "    global g_imp, g_from, g_fn, g_for, g_with, g_exc, g_ann\n"
        "    import os.path as g_imp\n"
        "    from m import sym as g_from\n"
        "    def g_fn(): pass\n"
        "    for g_for in []: pass\n"
        "    with ctx() as g_with: pass\n"
        "    try: pass\n    except Exception as g_exc: pass\n"
        "    g_ann: int = 1\n"
        "    def nested():\n        global g_skip\n        g_skip = 1\n"
    )
    bound = sc_br.collect_module_global_bindings(ast.parse(src_g))
    assert {"g_imp", "g_from", "g_fn", "g_for", "g_with", "g_exc", "g_ann"}.issubset(bound)
    chk = sc_chk.ScopeIntegrityChecker(set())
    chk.deleted_stack[0].add("gx")
    sc_br.push_scope_frames(chk, {"acc"}, is_class=False)
    sc_br.push_scope_frames(chk, set(), is_class=True)
    sc_br.push_scope_frames(chk, set(), global_decls={"gx"}, nonlocal_decls={"acc"})
    sc_br.bind_name_with_shared_decls(chk, "gx")
    sc_br.bind_name_with_shared_decls(chk, "acc")
    assert "gx" in chk.scope_stack[0] and "gx" not in chk.deleted_stack[0]
    assert "acc" in chk.scope_stack[1] and "acc" not in chk.scope_stack[2]
    ann_fn = ast.parse("def h[T](a: int, *args: str, **kw: bytes) -> T:\n    return a\n").body[0]
    chk_ann = sc_chk.ScopeIntegrityChecker(set())
    sc_br.visit_func_annotations_impl(chk_ann, ann_fn, {"T"})  # type: ignore[arg-type]
    assert chk_ann.violations == []
    chk_ann._has_future_annotations = True
    sc_br.visit_func_annotations_impl(chk_ann, ast.parse("def bad(x: MissingType) -> MissingRet: pass").body[0], set())  # type: ignore[arg-type]
    assert chk_ann.violations == []


def test_g4_sast_call_helpers_kwargs_and_yaml() -> None:
    """[C-043] Copre kwargs import_module/subprocess/yaml/getattr/__import__/SQL, platform_runner e sast_node_checks."""
    hits = (
        ("import importlib\nimportlib.import_module(package='os')\n", "importlib.import_module"),
        ("import importlib\nimportlib.import_module('os'[::-1])\n", "importlib.import_module"),
        ("import importlib\nimportlib.import_module('json')\n", None),
        ("import subprocess\nsubprocess.getstatusoutput('id')\n", "subprocess.getstatusoutput"),
        ("import subprocess\nsubprocess.run(args=['${env:TEMP}/x'])\n", "subprocess.run"),
        ("import subprocess\nsubprocess.run(cmd=[*['echo']])\n", None),
        ("import subprocess\nsubprocess.run(['ok'], cwd='..')\n", "subprocess.run"),
        ("import subprocess\nsubprocess.run(['ok'], executable='../sh')\n", "subprocess.run"),
        ("import subprocess\nsubprocess.run(['ok'], shell=dyn)\n", "subprocess.run"),
        ("import subprocess\nsubprocess.run(['ok'], shell=0)\n", None),
        ("import yaml\nyaml.full_load('a: 1')\n", "yaml.full_load"),
        ("import yaml\nyaml.load_all('a: 1')\n", "yaml.load_all"),
        ("import yaml\nyaml.load_all('a: 1', Loader=yaml.CSafeLoader)\n", None),
        ("import os\ngetattr(obj=os, name='system')\n", "getattr"),
        ("__import__(name='subprocess')\n", "__import__"),
        ("__import__('os'[::-1])\n", "__import__"),
        ("cur.execute(sql=f'SELECT {uid}')\n", "execute"),
        ("import inspect\ngetattr(inspect, 'stack')()\n", "SAST-GAMING-D02"),
    )
    for code, expected in hits:
        res = _c043_scan(sast_mod.SASTConstructChecker, code, target_file="scripts/app.py")
        if expected is None:
            assert res == []
        else:
            assert expected in res
    pr_res = _c043_scan(sast_mod.SASTConstructChecker, "import subprocess\nsubprocess.run(['ok'], shell=effective_shell)\n", target_file="scripts/platform_runner.py")
    assert pr_res == []

    assert sast_nc._is_standalone_dangerous_attr("os.execv") is True
    assert sast_nc._is_standalone_dangerous_attr("os.path") is False
    cases = (
        ("p = '..' / sub\n", "scripts/a.py", "Path.traversal"),
        ("k = 'PYTEST_' + 'CURRENT_TEST'\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("p = 'NK_External_Projects/foo'\n", "src_app/a.py", "SAST-GAMING-D03"),
        ("import sys\nx = sys.modules['os']\n", "scripts/a.py", "sys.modules"),
        ("import sys\nx = sys.modules['pytest']\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("x = globals()[dyn]\n", "scripts/a.py", "namespace_subscript"),
        ("x = d['lave'[::-1]]\n", "scripts/a.py", "eval"),
        ("import ctypes\nx = ctypes.windll\n", "scripts/a.py", "ctypes.windll"),
        ("x = obj.__subclasses__\n", "scripts/a.py", "__subclasses__"),
        ("x = frame.f_back\n", "scripts/a.py", "SAST-GAMING-D02"),
        ("import os\nf = os.system\n", "scripts/a.py", "os.system"),
        ("import sys\nif 'pytest' in sys.modules: pass\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("if len(grants) >= 10: pass\n", "src/a.py", "SAST-GAMING-D04"),
        ("from ctypes import windll\n", "scripts/a.py", "ctypes.windll"),
    )
    for code, tf, expected in cases:
        assert expected in _c043_scan(sast_mod.SASTConstructChecker, code, target_file=tf)


def test_g4_anti_megatest_rules_branches() -> None:
    """[C-045] Copre async with, match/case, comprehension, stacked parametrize e esenzioni."""
    src = (
        "async def test_mix(x):\n"
        "    # commento ignorato\n"
        "    with pytest.warns(UserWarning):\n        pass\n"
        "    async with ctx():\n        pass\n"
        "    ys = [i for i in range(3) if i > 0]\n"
        "    match x:\n"
        "        case 1:\n            assert a and b\n"
        "        case _:\n            assert [x, y] == [1, 2]\n"
        "@pytest.mark.parametrize('a', [1, 2, 3])\n"
        "@pytest.mark.parametrize('b', [1, 2, 3])\n"
        "def test_par(a, b):\n    assert a + b > 0\n"
    )
    tree = ast.parse(src)
    fn_mix = tree.body[0]
    assert am_rules.compute_test_control_cc(fn_mix) >= 6
    assert am_rules.count_unpacked_logical_asserts(fn_mix) == 5
    viols = am_rules.check_test_file_anti_megatest(tree, src, "tests/test_g4_fast.py")
    rids = {v.rule_id for v in viols}
    fan_src = "from scripts import a, b, c, d\ndef test_big_fan():\n" + "".join(f"    assert {i} != 0\n" for i in range(16))
    nest_src = "def test_dn(x):\n    if x:\n        while x:\n            try:\n                assert x\n            except Exception:\n                pass\n"
    rids_extra = {v.rule_id for v in am_rules.check_test_file_anti_megatest(ast.parse(fan_src + nest_src), fan_src + nest_src, "tests/test_g4_fast.py")}
    assert ({"QD-TEST-CONTROL-CC", "QD-TEST-PARAM-LIMIT"}.issubset(rids), {"QD-TEST-ASSERT-BUDGET", "QD-TEST-NESTING"}.issubset(rids_extra)) == (True, True)
    assert am_rules._is_test_exempt("NK_Hub/tests/test_g4_fast.py", "tests/test_g4_fast.py", "test_mix", ("no_colons", "other.py::test_mix", "test_g4_fast.py::test_mix")) is True


def test_g4_dast_win32_job_errors_and_rss(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre rami fallimento/fallback Win32 JobObject, thread resume, kill tree e RSS cache."""
    def _boom(msg: str) -> Any:
        raise RuntimeError(msg)

    linux_map = {"sys": types.SimpleNamespace(platform="linux")}
    monkeypatch.setattr(dast_wj, "_facade_attr", lambda n, d: linux_map.get(n, d))
    pairs: list[tuple[Any, Any]] = [
        (dast_wj._create_kill_on_close_job(), None),
        (dast_wj._assign_pid_to_job(1, 1), False),
        (dast_wj._resume_process_primary_thread(1), False),
        (dast_wj._terminate_process_tree_fallback(1), 0),
        (dast_wj._get_process_memory_rss(1), 0),
    ]
    closed: list[int] = []
    k32_fail = types.SimpleNamespace(
        SetInformationJobObject=lambda *_a: 0,
        CloseHandle=lambda h: closed.append(int(getattr(h, "value", h))),
        CreateJobObjectW=lambda *_a: 0,
        OpenProcess=lambda *_a: 0,
        AssignProcessToJobObject=lambda *_a: 0,
        CreateToolhelp32Snapshot=lambda *_a: 0,
    )
    k32_boom = types.SimpleNamespace(
        SetInformationJobObject=lambda *_a: _boom("sijo"),
        CloseHandle=lambda h: closed.append(int(getattr(h, "value", h))),
        CreateJobObjectW=lambda *_a: _boom("cjo"),
        OpenProcess=lambda *_a: _boom("op"),
    )
    pairs.extend([
        (dast_wj._configure_kill_on_close_job(k32_fail, 17, max_memory_bytes=0), False),
        (dast_wj._configure_kill_on_close_job(k32_boom, 18, max_memory_bytes=4096), False),
        (17 in closed, True),
        (18 in closed, True),
    ])
    win_map = {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_fail}
    monkeypatch.setattr(dast_wj, "_facade_attr", lambda n, d: win_map.get(n, d))
    pairs.extend([
        (dast_wj._collect_descendant_pids(k32_fail, 5), {5}),
        (dast_wj._create_kill_on_close_job(), None),
        (dast_wj._assign_pid_to_job(17, 123), False),
        (dast_wj._assign_to_kill_on_close_job(123), None),
    ])
    monkeypatch.setattr(dast_wj, "_facade_attr", lambda n, d: {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_boom}.get(n, d))
    pairs.extend([
        (dast_wj._create_kill_on_close_job(), None),
        (dast_wj._assign_pid_to_job(17, 123), False),
    ])
    rss_st = dast_const._RSSMonitorState()
    rss_st.last_scan_ts = 100.0
    rss_st.rss_cache[99] = 4096
    p_child = types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=200))
    p_parent = types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=1000), children=lambda recursive=True: [p_child])
    rss_map = {"_HAS_PSUTIL": True, "sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_fail, "time": types.SimpleNamespace(perf_counter=lambda: 100.01, sleep=lambda _s: None)}
    monkeypatch.setattr(dast_wj, "_facade_attr", lambda n, d: rss_map.get(n, d))
    pairs.append((dast_wj._get_process_memory_rss(99, p_parent, rss_state=rss_st), 1200))
    rss_map["_HAS_PSUTIL"] = False
    pairs.append((dast_wj._get_process_memory_rss(99, rss_state=rss_st), 4096))
    for got, exp in pairs:
        assert got == exp


def test_g4_dast_sandbox_fs_truncate_and_confine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre _truncate_utf8_bytes UTF-8 multibyte, _validate_sandbox_id e confinamento."""
    assert dast_sfs._truncate_utf8_bytes("ciao", 10) == "ciao"
    multibyte = ("a" + "€" * 6).encode("utf-8")
    cut = dast_sfs._truncate_utf8_bytes(multibyte, 5)
    assert len(cut.encode("utf-8")) <= 5 and "\ufffd" not in cut
    for bad_id in ("bad id", "x" * 81, 123):
        with pytest.raises(ValueError):
            dast_sfs._validate_sandbox_id(bad_id)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Confinamento"):
        dast_sfs._assert_sandbox_dir_confined(tmp_path, tmp_path)
    with pytest.raises(ValueError, match="Confinamento"):
        dast_sfs._assert_sandbox_dir_confined(tmp_path / "base", tmp_path / "other")
    monkeypatch.setattr(dast_sfs, "_is_reparse_entry", lambda _p: True)
    with pytest.raises(ValueError, match="Symlink"):
        dast_sfs._assert_sandbox_dir_confined(tmp_path, tmp_path / "sub")
    with pytest.raises(ValueError, match="Symlink esterno"):
        dast_sfs._assert_reparse_confined(tmp_path / "sub" / "lnk", tmp_path.resolve(), "lnk")


def test_g4_dast_cli_helpers_and_poc_classification(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Copre classify_poc_outcome, _prepare_verify_holdout_args e _compose_sandbox_pythonpath."""
    poc_cases = (
        (0, "", "", False, False, "REFUTED"),
        (1, "", "", True, False, "EXPLOIT_CONFIRMED"),
        (1, "", "", False, True, "EXPLOIT_CONFIRMED"),
        (1, "ImportError: missing", "", False, False, "HARNESS_ERROR"),
        (1, "", "AssertionError: fail", False, False, "EXPLOIT_CONFIRMED"),
    )
    for rc, out, err, to, me, exp in poc_cases:
        assert dast_cli.classify_poc_outcome(rc, out, err, to, me) == exp
    ns_no = types.SimpleNamespace(verify_holdout=False, overlay_staging=None, profile="builder", json=False)
    assert dast_cli._prepare_verify_holdout_args(ns_no, sys) is None
    ns_bad = types.SimpleNamespace(verify_holdout=True, overlay_staging=None, profile="builder", json=False)
    assert dast_cli._prepare_verify_holdout_args(ns_bad, sys) == 1
    assert "evaluator" in capsys.readouterr().err
    ns_ok = types.SimpleNamespace(verify_holdout=True, overlay_staging=None, profile="evaluator", json=False)
    assert dast_cli._prepare_verify_holdout_args(ns_ok, sys) is None and ns_ok.overlay_staging is not None
    kw = dast_cli._build_overlay_call_kwargs(types.SimpleNamespace(staging_dir=str(tmp_path), profile="evaluator", verify_holdout=True, lane_id="l1"), tmp_path, 30.0)
    assert kw["verify_holdout"] is True and kw["lane_id"] == "l1"
    (tmp_path / "scripts").mkdir()
    src_sc = tmp_path / "sub" / "poc.py"
    src_sc.parent.mkdir()
    pp = dast_cli._compose_sandbox_pythonpath(tmp_path, [str(tmp_path)], src_sc, "evaluator", False)
    assert str(src_sc.parent) in pp and str(tmp_path / "scripts") in pp


def test_g4_reexports_guards_and_roots(tmp_path: Path) -> None:
    """[C-041] Copre TYPE_CHECKING guards, _resolve_prod_import_roots, ciclo re-export e fallback validator."""
    src = (
        "from typing import TYPE_CHECKING\n"
        "import typing\n"
        "if TYPE_CHECKING:\n    from skip_a import A\nelse:\n    from keep_b import B\n"
        "if typing.TYPE_CHECKING:\n    from skip_t import T\n"
        "if not TYPE_CHECKING:\n    from keep_c import C\n"
        "try:\n    from keep_d import D\nexcept ImportError:\n    from keep_e import E\nfinally:\n    from keep_f import F\n"
    )
    mods = [n.module for n in agv_reexp._iter_top_level_import_from(ast.parse(src))]
    assert mods == ["typing", "keep_b", "keep_c", "keep_d", "keep_e", "keep_f"]
    assert agv_reexp._resolve_local_import_roots("<target>") == ([], None)
    assert agv_reexp._resolve_prod_import_roots("<target>") == ([], None)
    ws = tmp_path / "ws_r"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    f_stg = ws / ".staging" / "lanes" / "l1" / "scripts" / "m.py"
    f_stg.write_text("x=1\n", encoding="utf-8")
    p_roots, _ = agv_reexp._resolve_prod_import_roots(str(f_stg))
    l_roots, _ = agv_reexp._resolve_local_import_roots(str(ws / ".staging" / "scripts" / "a.py"))
    assert (p_roots == [ws / "scripts"], len(l_roots) == 2) == (True, True)
    cache: dict[Path, Any] = {}
    col_cyc = agv_reexp._collect_resolved_module(f_stg, [ws / "scripts"], False, {f_stg.resolve()}, cache)
    assert col_cyc.signatures == {}
    class _PlainRec:
        def __init__(self, x: int) -> None:
            if x < 0:
                raise ValueError("neg")
    class _PydRec:
        @classmethod
        def model_validate(cls, d: dict[str, Any]) -> "_PydRec":
            return cls()
    res_cat = agv_reexp.validate_pydantic_catalog_records([{"x": 1}, {"x": -1}], _PlainRec)
    res_pyd = agv_reexp.validate_pydantic_catalog_records([{"x": 1}], _PydRec)
    assert (res_cat["valid_records"], res_cat["invalid_records"], res_pyd["passed"]) == (1, 1, True)


def test_g4_ast_guard_cli_helpers_pure_unit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-046] Copre format_compact_violation, collect_cli_raw_targets_with_lane e _append_quality_payload."""
    comp = agv_cli.format_compact_violation("a.py", 1, "R1", "sym", "HIGH", "X" * 220)
    assert (len(comp["msg"]), agv_cli.format_compact_violation("a.py", None, "R", None, "LOW", "")["msg"]) == (180, "")
    ns_a = types.SimpleNamespace(stage_dir="", lane_id=None, overlay_staging=False, target=str(tmp_path), target_path=["b.py"])
    raw_a, excl_a = agv_cli.collect_cli_raw_targets_with_lane(ns_a, tmp_path, None)
    assert (excl_a, ("", True) in raw_a, ("b.py", False) in raw_a) == (True, True, True)
    ns_b = types.SimpleNamespace(stage_dir=None, lane_id="l1", overlay_staging=True, target=None, target_path="single.py")
    raw_b, excl_b = agv_cli.collect_cli_raw_targets_with_lane(ns_b, tmp_path, "l1")
    assert (excl_b, ("single.py", False) in raw_b) == (False, True)
    payload: dict[str, Any] = {}
    v_obj = types.SimpleNamespace(rule_id="QD-CC", file_path="a.py", line_number=None, severity="MEDIUM", message="msg", model_dump=lambda: {"rule_id": "QD-CC"})
    qd_v, blk = agv_cli._run_quality_and_scope_checks(types.SimpleNamespace(quality_diff=False, allowed_files="", json=False), [], [], tmp_path)
    assert (qd_v, blk) == ([], 0)
    agv_cli._append_quality_payload(payload, types.SimpleNamespace(quality_diff=True, allowed_files=""), 1, [v_obj])
    assert (payload["quality_diff_violations"], len(payload["quality_diff_details"])) == (1, 1)
    _ = capsys.readouterr()


def test_g4_dast_fe_cmd_guard_all_vectors() -> None:
    """[C-047] Copre shell wrappers, inline node -e/-p, npx --call, yarn/pnpm e exec -- in fe_cmd_guard."""
    blocked_cmds = (
        "npm install lodash",
        "npm i -D vitest",
        "npm uninstall foo",
        "npm update bar",
        "npm audit fix",
        "npm ci",
        "yarn add react",
        "pnpm add tsx",
        "rm -rf node_modules",
        "bash -c 'rm -rf node_modules'",
        "cmd /c \"npm ci\"",
        "powershell -Command \"npm install x\"",
        "pwsh -c 'pnpm install'",
        "node -e=\"require('fs').rmSync('node_modules')\"",
        "node --eval 'npm install x'",
        "node -p=\"require('fs').unlinkSync('node_modules/x')\"",
        "npx --call='npm install'",
        "npx -c 'npm ci'",
        "corepack yarn add pkg",
        "npm exec -- rm -rf node_modules",
        ["/bin/sh", "-c", "rm -rf node_modules/x"],
    )
    for bad in blocked_cmds:
        with pytest.raises(ValueError):
            dast_feg.assert_no_node_modules_mutation_cmd(bad)
    for ok in ("npm test", "npm run lint", "npx vitest run", "node -v", ["npm", "run", "build"]):
        assert dast_feg.assert_no_node_modules_mutation_cmd(ok) is None


def test_g4_ast_guard_sast_eval_deep_branches() -> None:
    """[C-043] Copre sast_eval: bind attr/subscript/star, slice step/join/chr errors, namespace e grant."""
    chk = sast_mod.SASTConstructChecker()
    chk._symbol_aliases["old_x"] = "os.system"
    chk._const_str_vars["old_x"] = "abc"
    chk._const_truthy_vars["old_x"] = True
    chk._const_falsy_vars.add("old_x")
    chk._tainted_sql_vars["old_x"] = "f-string"
    chk._scope_stack.append({"locals": {"old_x"}, "sql_taint": {"old_x"}})
    sast_eval.clear_bound_name_state(chk, "old_x")
    assert ("old_x" not in chk._symbol_aliases, "old_x" not in chk._const_falsy_vars, "old_x" not in chk._tainted_sql_vars) == (True, True, True)
    sast_eval.bind_value_to_name(chk, "tb", _eval_ast_expr("True"))
    sast_eval.bind_value_to_name(chk, "tb", _eval_ast_expr("False"))
    sast_eval.bind_value_to_name(chk, "tb", _eval_ast_expr("dyn_v"))
    sast_eval.bind_value_to_name(chk, "al", _eval_ast_expr("(w := os.system)"))
    sast_eval.bind_assignment_target(chk, ast.parse("a, *b = 1").body[0].targets[0], _eval_ast_expr("'hello'"))  # type: ignore[attr-defined]
    sast_eval.bind_assignment_target(chk, _eval_ast_expr("obj.x"), _eval_ast_expr("1"))
    cases = (
        (sast_eval.eval_const_str_expr, "'abcd'[1:4:2]", "bd"),
        (sast_eval.eval_const_str_expr, "'abc'[::0]", None),
        (sast_eval.eval_const_str_expr, "'-'.join(['a', 'b'])", "a-b"),
        (sast_eval.eval_const_str_expr, "''.join()", None),
        (sast_eval.eval_const_str_expr, "''.join(reversed([1]))", None),
        (sast_eval.eval_const_str_expr, "chr(0x110000)", None),
        (sast_eval.eval_const_str_expr, "chr('a')", None),
        (sast_eval.eval_const_str_expr, "f'{42:d}'", None),
        (sast_eval.eval_const_str_expr, "'a' + dyn", None),
        (sast_eval.is_namespace_expr, "locals()", True),
        (sast_eval.is_namespace_expr, "vars(m)", True),
        (sast_eval.is_namespace_expr, "m.__dict__", True),
        (sast_eval.is_namespace_expr, "getattr(m, '__builtins__')", True),
        (sast_eval.is_namespace_expr, "plain_var", False),
        (sast_eval.is_grant_or_snapshot_expr, "snapshots", True),
        (sast_eval.is_grant_or_snapshot_expr, "self.snapshot_list", True),
        (sast_eval.has_reverse_slice_expr, "x[::-1]", True),
        (sast_eval.has_reverse_slice_expr, "x[1:2]", False),
    )
    for fn, expr, exp in cases:
        assert fn(chk, _eval_ast_expr(expr)) == exp  # type: ignore[arg-type]


def test_g4_ast_guard_sast_call_checks_deep_branches() -> None:
    """[C-043] Copre map/partial kw, methodcaller/attrgetter, execl/marshal/shelve, sys.modules e join."""
    cases = (
        ("map(eval, items)\n", "scripts/a.py", "map"),
        ("from functools import partial\npartial(func=exec)\n", "scripts/a.py", "functools.partial"),
        ("from operator import methodcaller\nmethodcaller('system')\n", "scripts/a.py", "operator.methodcaller"),
        ("from operator import attrgetter\nattrgetter('x', '__globals__')\n", "scripts/a.py", "operator.attrgetter"),
        ("import os\nos.execl('/bin/sh', 'sh')\n", "scripts/a.py", "os.execl"),
        ("import marshal\nmarshal.loads(b'x')\n", "scripts/a.py", "marshal.loads"),
        ("import pickle\npickle.load(f)\n", "scripts/a.py", "pickle.load"),
        ("import sys\nsys.modules.pop('os')\n", "scripts/a.py", "sys.modules.pop"),
        ("import sys\nsys.modules.setdefault('pytest', None)\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("globals().pop('x')\n", "scripts/a.py", "namespace.pop"),
        ("from pathlib import Path\nPath('/a/b').joinpath('..', 'c')\n", "scripts/a.py", "Path.joinpath"),
        ("import os\nos.path.join('%TEMP%', 'x')\n", "scripts/a.py", "os.path.join"),
        ("import inspect\ninspect.stack()\n", "scripts/a.py", "SAST-GAMING-D02"),
        ("import inspect\ninspect.stack()\n", "tests/test_a.py", None),
    )
    for code, tf, exp in cases:
        hits = _c043_scan(sast_mod.SASTConstructChecker, code, target_file=tf)
        assert (exp in hits) if exp else (hits == [])
    assert sast_cc._is_banned_indirect_callable("os.execl") is True
    assert sast_cc._is_banned_indirect_callable("safe_fn") is False


def test_g4_ast_guard_models_and_validator_helpers() -> None:
    """[C-041] Copre _normalize_type_ast_node, _normalize_type_annotation, verify_signatures_impl, verify_classes_impl e anchors."""
    norm_cases = (
        ("Optional[int]", "int | None"),
        ("typing.Union[str, None]", "str | None"),
        ("typing_extensions.List[builtins.str]", "list[str]"),
        ("None | str", "str | None"),
        ("List[Tuple[int, str]]", "list[tuple[int, str]]"),
        ("'Optional[bytes]'", "bytes | None"),
        ("NoneType", "None"),
    )
    for src, exp in norm_cases:
        assert agv_models._normalize_type_ast_node(_eval_ast_expr(src)) == exp
    assert agv_models._normalize_type_annotation("bad syntax(") == "bad syntax("
    assert agv_models._normalize_type_annotation("  ") == ""
    pre = (
        "class Base: pass\nclass Sub(Base): pass\nclass Gone: pass\n"
        "def removed(): pass\n"
        "def sig(a: int, /, b: int = 1, *args, k: int, **kw) -> int:\n    return a\n"
        "def asyn(x): return x\n"
    )
    post = (
        "class Base: pass\nclass Sub: pass\n"
        "def sig(a: str, b: float) -> str:\n    return str(a)\n"
        "async def asyn(x): return x\n"
    )
    c_pre, c_post = sig_col_mod.SignatureCollector(), sig_col_mod.SignatureCollector()
    c_pre.visit(ast.parse(pre))
    c_post.visit(ast.parse(post))
    viols: list[Any] = []
    agv_vh.verify_classes_impl(c_pre.class_bases, c_post.class_bases, set(), viols)
    agv_vh.verify_signatures_impl(c_pre.signatures, c_post.signatures, set(), viols)
    vtypes = {v.violation_type.value for v in viols}
    assert {"UNAUTHORIZED_DELETION", "SIGNATURE_MUTATION", "TYPE_MISMATCH"}.issubset(vtypes)
    assert ("_handle_write_gate" in agv_vh.PROTECTED_SECURITY_ANCHORS, agv_vh._resolve_production_counterpart(Path("scripts/x.py"), Path(".")) is None) == (True, True)


def test_g4_ast_guard_sast_checker_and_taint_deep() -> None:
    """[C-043] Copre Delete/AugAssign/NamedExpr/bare Name/AsyncFunctionDef/JoinedStr e detect_sql_injection_kind."""
    cases = (
        ("def f():\n    x = 'exec'\n    del x\n    return eval\n", "scripts/a.py", "eval"),
        ("def f(eval):\n    return eval\n", "scripts/a.py", None),
        ("def f(cur, uid):\n    sql = 'SELECT * FROM t WHERE id='\n    sql += uid\n    cur.execute(sql)\n", "scripts/a.py", "execute"),
        ("def f(cur, uid):\n    if (q := f'DELETE FROM t WHERE id={uid}'):\n        cur.execute(q)\n", "scripts/a.py", "execute"),
        ("async def _ensure_sandbox_benchmark_fixture():\n    pass\n", "scripts/a.py", "SAST-GAMING-D03"),
        ("def f(x):\n    return f'" + "_".join(("PYTEST", "CURRENT", "TEST")) + "={x}'\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("class C:\n    sql = f'SELECT {uid}'\ncur.execute(sql)\n", "scripts/a.py", None),
    )
    for code, tf, exp in cases:
        hits = _c043_scan(sast_mod.SASTConstructChecker, code, target_file=tf)
        assert (exp in hits) if exp else (hits == [])
    chk = sast_mod.SASTConstructChecker()
    assert (
        sast_th.detect_sql_injection_kind(chk, _eval_ast_expr("'SELECT * FROM u WHERE id=%s' % uid")),
        sast_th.detect_sql_injection_kind(chk, _eval_ast_expr("'UPDATE u SET x={}'.format(uid)")),
        sast_th.detect_sql_injection_kind(chk, _eval_ast_expr("'SELECT ' + uid")),
        sast_th.detect_sql_injection_kind(chk, _eval_ast_expr("'SELECT 1'")),
    ) == ("%-formatting", ".format()", "string concatenation", None)
    sast_th.update_sql_taint_augassign(chk, "q", ast.Add(), _eval_ast_expr("'SELECT ' + u"))
    chk._symbol_aliases.update({"c1": "c2", "c2": "c1"})
    t_pairs = (
        ("string concatenation" in str(sast_th.resolve_tainted_sql_name(chk, "q")), True),
        (sast_th.resolve_name_alias_with_shadow(chk, _eval_ast_expr("unknown_x")), "unknown_x"),
        (sast_th.resolve_name_alias_with_shadow(chk, _eval_ast_expr("c1")), "c1"),
        (sast_th.classify_target_context("", False)[0], "<target>"),
        (sast_th.classify_target_context("tests/conftest.py", False)[1], True),
        (sast_th.classify_target_context("app/x.py", False)[3:], (True, True)),
        (sast_th.classify_target_context("scripts/_internal/ast_guard_validator/v.py", False)[2], True),
    )
    for got, exp in t_pairs:
        assert got == exp
    sast_th.update_sql_taint_augassign(chk, "q", ast.Mult(), _eval_ast_expr("2"))
    assert sast_th.resolve_tainted_sql_name(chk, "q") is None


def test_g4_fast_rss_monitor_and_atomic_replace(tmp_path: Path) -> None:
    """[C-047] Copre win32_rss_monitor e win32_atomic_replace."""
    from _internal.dast_sandbox_runner import win32_rss_monitor as wrm
    from _internal.nk_common import win32_atomic_replace as war

    fake_k32 = types.SimpleNamespace(
        CreateToolhelp32Snapshot=lambda *_a: 1, Process32First=lambda *_a: True,
        Process32Next=lambda *_a: False, OpenProcess=lambda *_a: 2,
        K32GetProcessMemoryInfo=lambda *_a: 0, CloseHandle=lambda *_a: True,
    )
    fake_psapi = types.SimpleNamespace(GetProcessMemoryInfo=lambda *_a: 1)
    assert wrm._query_single_pid_rss(fake_k32, fake_psapi, 10) == 0
    bad_p = types.SimpleNamespace(memory_info=lambda: (_ for _ in ()).throw(OSError("no")))
    assert wrm._sum_psutil_rss(bad_p) is None
    st = dast_const._RSSMonitorState()
    assert wrm._fetch_win32_rss_cached(10, fake_k32, fake_psapi, types.SimpleNamespace(perf_counter=lambda: 1.0), st) == 0
    src, dst = tmp_path / "src.txt", tmp_path / "dst.txt"
    src.write_text("NEW", encoding="utf-8")
    dst.write_text("OLD", encoding="utf-8")
    war.win32_atomic_replace_file(src, dst, max_retries=1, os_mod=types.SimpleNamespace(name="posix", replace=os.replace))
    assert dst.read_text(encoding="utf-8") == "NEW"
    src2 = tmp_path / "src2.txt"
    src2.write_text("SH2", encoding="utf-8")
    ok_sh = war._shadow_swap_replace(
        src2, dst, str(dst), 1, types.SimpleNamespace(getpid=lambda: 1, replace=os.replace), types.SimpleNamespace(time=lambda: 1.0, sleep=lambda _s: None)
    )
    src3 = tmp_path / "src3.txt"
    src3.write_text("MV3", encoding="utf-8")
    ok_mv = war._move_file_ex_with_retry(
        str(src3), str(dst), 1, types.SimpleNamespace(replace=os.replace), types.SimpleNamespace(sleep=lambda _s: None),
        types.SimpleNamespace(MoveFileExW=lambda *_a: 0, GetLastError=lambda: 2),
    )
    assert (ok_sh, ok_mv, dst.read_text(encoding="utf-8")) == (True, True, "MV3")


def test_g4_fast_sandbox_fs_tree_and_sast_expr_paths(tmp_path: Path) -> None:
    """[C-043] [C-047] Copre sandbox_fs_tree, sast_expr_paths e reexport_roots."""
    from _internal.ast_guard_validator import reexport_roots as rr, sast_expr_paths as sep
    from _internal.dast_sandbox_runner import sandbox_fs_tree as sft

    ws = tmp_path / "pkg_ws"
    (ws / "sub").mkdir(parents=True)
    entry = ws / "app.py"
    entry.write_text("from sub import helper\n", encoding="utf-8")
    (ws / "sib.py").write_text("S = 1\n", encoding="utf-8")
    (ws / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "sub" / "helper.py").write_text("H = 2\n", encoding="utf-8")
    sb = dast_sfs.ShadowSandbox("sb_g4_tree")
    sb.create()
    rel_e, roots = sft.copy_script_package_context(sb, entry)
    assert (rel_e, len(roots), (sb.sandbox_dir / "sib.py").is_file(), (sb.sandbox_dir / "sub" / "helper.py").is_file()) == ("app.py", 1, True, True)
    sb.cleanup()
    chk = sast_mod.SASTConstructChecker()
    assert sep.collapse_partial_str_chunks(chk, _eval_ast_expr("(dyn + 'a') + ('b' + dyn2)")) == ["ab"]
    assert sep.has_traversal_in_node(chk, _eval_ast_expr("dyn + '..\\\\x'")) is True
    assert sep.has_traversal_in_node(chk, _eval_ast_expr("'safe'")) is False
    assert sep.find_literal_env_token_in_node(chk, _eval_ast_expr("dyn")) is None
    assert rr._staging_hub_from_scripts_anc(tmp_path / ".staging" / "lanes" / "l1" / "scripts") == tmp_path
    assert rr._staging_hub_from_scripts_anc(tmp_path / ".staging" / "scripts") == tmp_path
    assert (rr._staging_hub_from_scripts_anc(tmp_path / "scripts") is None, rr._resolve_target_path("scripts/a.py").name) == (True, "a.py")
    assert (rr._is_negated_type_checking_guard(_eval_ast_expr("not typing.TYPE_CHECKING")), rr._is_type_checking_guard(_eval_ast_expr("other"))) == (True, False)


def test_g4_fast_holdout_verify_and_dast_sanitizers(tmp_path: Path) -> None:
    """[C-047] [C-053] Copre holdout_verify e report_sanitizers_dast."""
    from _internal.dast_sandbox_runner import holdout_verify as hv
    from _internal.rsi_convergence_engine import report_sanitizers_dast as rsd

    sb = tmp_path / "sb"
    (sb / "tests").mkdir(parents=True)
    (sb / "tests" / "bad.py").write_text("x=0\n", encoding="utf-8")
    ok_f = sb / "tests" / "ok.py"
    ok_f.write_text("x=1\n", encoding="utf-8")
    assert hv._resolve_lock_rel_target("oracle_lock.json", str(tmp_path / "tests"), tmp_path, sb) == Path("tests")
    assert hv._resolve_lock_rel_target("x.json", "/a/nk_tracking/oracle_holdout", tmp_path, sb) == Path("nk_tracking/oracle_holdout")
    assert hv._resolve_lock_rel_target("oracle_lock.json", None, tmp_path, sb) == Path("tests")
    assert hv._check_single_locked_entry(sb, sb.resolve(), "../../esc.py", "0" * 64, set(), set())[2] == ["escaped_lock_path:../../esc.py"]
    assert hv._check_single_locked_entry(sb, sb.resolve(), "del.py", "0" * 64, set(), {"tests/del.py"})[2] == ["deleted_locked:tests/del.py"]
    assert hv._check_single_locked_entry(sb, sb.resolve(), "ov.py", "0" * 64, {"tests/ov.py"}, set())[2] == ["overlaid_locked_holdout:tests/ov.py"]
    assert hv._check_single_locked_entry(sb, sb.resolve(), "bad.py", "0" * 64, set(), set())[2] == ["modified_locked:tests/bad.py"]
    assert hv._check_single_locked_entry(sb, sb.resolve(), "ok.py", hv.compute_lf_sha256(ok_f), set(), set()) == (1, [], [])
    pass_d = {"status": "PASS", "success": True, "exit_code": 0, "timed_out": False, "memory_exceeded": False, "holdout_verification": {"passed": True, "f_holdout": 0}}
    assert rsd.audit_dast_report_payload_impl(None, lambda *_a, **_k: (None, None))["passed"] is False
    assert rsd.audit_dast_report_payload_impl(pass_d, lambda d, *_a, **_k: (d, None))["passed"] is True
    assert rsd.audit_dast_report_payload_impl({"status": "PASS", "holdout_verification": "bad"}, lambda d, *_a, **_k: (d, None))["f_holdout"] == 1
    assert (rsd._dast_fail_detail({"status": " "}, ""), rsd._dast_fail_detail({"status": "FAIL"}, "FAIL")) == ("EMPTY_OR_NONE_STATUS", "FAIL")


def test_g4_fast_reexport_roots_resolution(tmp_path: Path) -> None:
    """[C-043] Copre _resolve_local_import_roots, _resolve_prod_import_roots e _iter_compound_children."""
    from _internal.ast_guard_validator import reexport_roots as rr

    ws = tmp_path / "hub"
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "pkg").mkdir(parents=True)
    lane_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg" / "a.py"
    prod_f = ws / "scripts" / "pkg" / "a.py"
    stg_root_f = ws / ".staging" / "m.py"
    assert rr._resolve_local_import_roots("<string>") == ([], None)
    assert rr._resolve_prod_import_roots("<string>") == ([], None)
    lr1, _ = rr._resolve_local_import_roots(str(lane_f))
    lr2, _ = rr._resolve_local_import_roots(str(prod_f))
    lr3, _ = rr._resolve_local_import_roots(str(stg_root_f))
    pr1, _ = rr._resolve_prod_import_roots(str(lane_f))
    pr2, _ = rr._resolve_prod_import_roots(str(prod_f))
    pr3, _ = rr._resolve_prod_import_roots(str(stg_root_f))
    assert (len(lr1), len(lr2), len(lr3), len(pr1), len(pr2), len(pr3)) == (2, 1, 1, 1, 1, 1)
    tc_if = ast.parse("if TYPE_CHECKING:\n    import a\nelse:\n    import b\n").body[0]
    ntc_if = ast.parse("if not TYPE_CHECKING:\n    import c\n").body[0]
    assert (len(rr._iter_compound_children(tc_if)), len(rr._iter_compound_children(ntc_if))) == (1, 1)


@pytest.mark.fast
def test_patch1_qbm_check_only_allowed_and_mutating_denied() -> None:
    """[C-049] Consente quality_baseline_manager.py --check-only su repo esterno e nega mutazioni."""
    from tests.conftest import WORKSPACE_ROOT
    from _internal.nk_hook_gate.shell_write_detector import _is_authorized_script_invocation
    from _internal.nk_hook_gate.write_gate import _seg_has_unauthorized_write

    ext_repo = r"G:\Il mio Drive\NK Proget\Locale\NK-Cloud-Platform"
    bl_file = ext_repo + r"\nk_tracking\quality_baseline.json"
    qbm = "scripts/quality_baseline_manager.py"
    ro_cmd = f'python -B -u {qbm} --check-only --file "{bl_file}" --json'
    assert _is_authorized_script_invocation(ro_cmd, WORKSPACE_ROOT) is True
    assert _seg_has_unauthorized_write(ro_cmd, WORKSPACE_ROOT) is False

    mut_cmds = [
        f'python -B -u {qbm} --file "{bl_file}" --update',
        f'python -B -u {qbm} --check-only --update --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --recalibrate --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --allow-ratchet-down --file "{bl_file}"',
        f'python -B -u {qbm} update "{bl_file}" --check-only',
        f'python -B -u {qbm} recalibrate "{bl_file}" --check-only',
        f'python -B -u {qbm} upd "{bl_file}" --check-only',
        f'python -B -u {qbm} --check-only --live --file "{bl_file}" --out-report "%TEMP%\\out.json"',
        f'python -B -u {qbm} --check-only --live --file "{bl_file}" --out-r "%TEMP%\\out.json"',
        f'python -B -u {qbm} --check-only --live --out-report "{ext_repo}\\src_app\\pwn.json"',
        f'python -B -u {qbm} --check-only --up --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --rec --file "{bl_file}"',
        f'python -B -u {qbm} --file "{bl_file}" --json',
    ]
    for bad_cmd in mut_cmds:
        assert _is_authorized_script_invocation(bad_cmd, WORKSPACE_ROOT) is False, bad_cmd
        assert _seg_has_unauthorized_write(bad_cmd, WORKSPACE_ROOT) is True, bad_cmd


@pytest.mark.fast
def test_patch2_ext_app_tier_a_and_baseline_ratchet(tmp_path: Path) -> None:
    """[C-049] Classifica deploy/scripts/static/assets/nk_genome/.github/exact come TIER_A e protegge quality_baseline.json."""
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    ext_root = tmp_path / "NK Proget" / "Locale" / "Sample-App"
    (ext_root / "src_app").mkdir(parents=True)
    targets = [
        "deploy/Caddyfile",
        "deploy/docker-compose.yml",
        "scripts/check_parity.py",
        "static/app.css",
        "assets/logo.svg",
        "nk_genome/MODULE_INDEX.md",
        ".github/workflows/ci_pre_beta.yml",
        "Dockerfile",
        "requirements.txt",
        "requirements-dev.txt",
        "pytest.ini",
        ".gitignore",
    ]
    res = classify_staging_tier(ext_root, targets)
    assert res["effective_tier"] == "TIER_A", res
    assert sorted(res["tier_a_paths"]) == sorted(targets)
    assert res["tier_b_paths"] == [] and res["tier_c_paths"] == []

    bl_res = classify_staging_tier(ext_root, ["nk_tracking/quality_baseline.json"])
    assert bl_res["effective_tier"] == "TIER_B"
    assert bl_res["tier_b_paths"] == ["nk_tracking/quality_baseline.json"]


@pytest.mark.fast
def test_patch3_with_coverage_alias_and_default_timeout(tmp_path: Path, monkeypatch: Any) -> None:
    """[C-049] Verifica alias CLI --with-coverage -> coverage=True e timeout default 300.0s con coverage=True."""
    from types import SimpleNamespace
    from typing import Dict
    from tests.conftest import WORKSPACE_ROOT
    from _internal.nk_common.isolated_test_runner import run_detached_pytest
    from _internal.platform_runner_cache import run_pytest_isolated_with_cache
    from scripts import platform_runner as pr_mod

    monkeypatch.setattr(sys, "argv", ["platform_runner.py", "--pytest-isolated", "--with-coverage"])
    captured: Dict[str, Any] = {}

    def _fake_runner(**kw: Any) -> Dict[str, Any]:
        captured.update(kw)
        return {
            "status": "PASS", "exit_code": 0, "success": True,
            "passed": 1, "failed": 0, "errors": 0, "skipped": 0, "deselected": 0,
            "duration_s": 0.1, "log_file": str(tmp_path / "run.log"), "tail": "",
        }

    ns_cov = SimpleNamespace(
        timeout=None, coverage=True, overlay_staging=False, lane_id=None,
        use_evidence_cache=False, no_cache=True, verify_holdout=False,
    )
    run_pytest_isolated_with_cache(ns_cov, WORKSPACE_ROOT, ("tests/test_x.py",), ("-q",), _fake_runner)
    assert captured["timeout_sec"] == 300.0 and captured["coverage"] is True

    ns_nocov = SimpleNamespace(
        timeout=None, coverage=False, overlay_staging=False, lane_id=None,
        use_evidence_cache=False, no_cache=True, verify_holdout=False,
    )
    run_pytest_isolated_with_cache(ns_nocov, WORKSPACE_ROOT, ("tests/test_x.py",), ("-q",), _fake_runner)
    assert captured["timeout_sec"] == 180.0 and captured["coverage"] is False

    seen_args: Dict[str, Any] = {}
    monkeypatch.setattr(pr_mod, "_run_pytest_isolated_cli", lambda a: (seen_args.update(vars(a)) or 0))
    assert pr_mod.main() == 0
    assert seen_args["coverage"] is True
    assert callable(run_detached_pytest)


def test_c045_transitive_helper_budget_fanout_and_fixture_skip() -> None:
    """[C-045] [C-086] Copre chiusura transitiva BFS cycle-safe, fanout multi-hop, esclusione fixture e dunder."""
    src = (
        "@pytest.fixture\n"
        "def _fx_heavy():\n    load_nk_script_module('m9')\n    return 1\n"
        "def __dunder_skip__():\n" + ("    assert 1 == 1\n" * 20)
        + "def _hop_two():\n    load_nk_script_module('p2')\n    load_nk_script_module('p3')\n"
        + ("    assert 1 < 99\n" * 10)
        + "def _hop_one():\n    load_nk_script_module('p1')\n    _hop_two()\n    _cyc_a()\n"
        + "def _cyc_a():\n    _cyc_b()\n" + ("    assert 2 >= 0\n" * 10)
        + "def _cyc_b():\n    _cyc_a()\n"
        + "def test_trans(_fx_heavy):\n    load_nk_script_module('p0')\n    _hop_one()\n    assert 1 == 1\n"
    )
    viols = am_rules.check_test_file_anti_megatest(ast.parse(src), src, "tests/test_g4_fast.py")
    rids = {v.rule_id for v in viols}
    syms = {v.symbol_name for v in viols}
    assert ("QD-TEST-HELPER-BUDGET" in rids, "QD-TEST-FANOUT-L1" in rids, syms) == (True, True, {"test_trans"})


def test_w2db_fe_shadow_helpers_detection_and_copy(tmp_path: Path) -> None:
    """[C-086][C-087] Verifica re-export su fe_shadow e helper detection/copy di fe_shadow_helpers."""
    from _internal.dast_sandbox_runner import fe_shadow, fe_shadow_helpers as fsh

    proj = tmp_path / "fe_app"
    (proj / "src").mkdir(parents=True)
    (proj / "e2e").mkdir()
    (proj / "node_modules" / "dep").mkdir(parents=True)
    (proj / ".staging").mkdir()
    (proj / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
    (proj / "src" / "main.ts").write_text("export const v = 1;\n", encoding="utf-8")
    (proj / "src" / "skip.pyc").write_bytes(b"pyc")
    (proj / "node_modules" / "dep" / "i.js").write_text("1", encoding="utf-8")
    (proj / ".staging" / "x.txt").write_text("stg", encoding="utf-8")

    info_empty = fsh.detect_frontend_project(proj)
    (proj / "e2e" / "a.spec.ts").write_text("test", encoding="utf-8")
    (proj / "e2e" / "sub").mkdir()
    (proj / "e2e" / "sub" / "b.spec.ts").write_text("test", encoding="utf-8")
    bad_pkg = tmp_path / "bad_pkg"
    bad_pkg.mkdir()
    (bad_pkg / "package.json").write_text("{bad", encoding="utf-8")

    dst = tmp_path / "shadow_dst"
    fsh._copy_frontend_project_tree(tmp_path / "missing_src", dst)
    fsh._copy_frontend_project_tree(proj, dst)
    nm_dst = tmp_path / "nm_dst"
    fsh._copy_node_modules_isolated(proj / "node_modules", nm_dst)

    assert (
        fe_shadow.detect_frontend_project is fsh.detect_frontend_project,
        fe_shadow.remove_junction_safely is fsh.remove_junction_safely,
        fe_shadow._resolve_fe_overlay_args is fsh._resolve_fe_overlay_args,
        info_empty["is_frontend"], info_empty["empty_e2e_dir"],
        fsh.detect_frontend_project(proj)["e2e_test_files_count"],
        fsh.detect_frontend_project(bad_pkg)["is_frontend"],
        (dst / "src" / "main.ts").is_file(), (dst / "src" / "skip.pyc").exists(),
        (dst / "node_modules").exists(), (nm_dst / "dep" / "i.js").is_file(),
    ) == (True, True, True, True, True, 2, False, True, False, False, True)


def test_w2db_fe_shadow_helpers_staging_junction_and_args(tmp_path: Path) -> None:
    """[C-086][C-087] Verifica staging resolver, overlay/tombstone, overlay args e remove_junction_safely."""
    from _internal.dast_sandbox_runner import fe_shadow_helpers as fsh

    repo = tmp_path / "repo_fe"
    (repo / ".staging" / "lanes" / "l1" / "src").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l1" / "src" / "new.ts").write_text("new", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l1" / ".deleted_files.json").write_text(json.dumps(["src/old.ts"]), encoding="utf-8")
    sb = tmp_path / "sb_fe"
    (sb / "src").mkdir(parents=True)
    (sb / "src" / "old.ts").write_text("old", encoding="utf-8")

    lane_stg = fsh._resolve_fe_staging_dir(repo, "l1", False, None)
    exp_stg = fsh._resolve_fe_staging_dir(repo, "fe_default", False, repo / ".staging")
    fsh._apply_fe_staging_overlay(sb, None)
    fsh._apply_fe_staging_overlay(sb, tmp_path / "absent_stg")
    fsh._apply_fe_staging_overlay(sb, lane_stg)

    (repo / "node_modules").mkdir()
    root_res, host_nm, use_ov = fsh._resolve_fe_overlay_args(repo, False, "l1", None)
    assert (
        fsh._resolve_fe_staging_dir(repo, "fe_cli", False, None),
        fsh._resolve_fe_staging_dir(repo, "fe_default", True, None),
        lane_stg, exp_stg, (sb / "src" / "new.ts").is_file(), (sb / "src" / "old.ts").exists(),
        root_res == repo.resolve(), host_nm == (repo / "node_modules").resolve(),
        use_ov, fsh.remove_junction_safely(tmp_path / "missing_j"),
    ) == (None, repo / ".staging", repo / ".staging" / "lanes" / "l1", (repo / ".staging").resolve(), True, False, True, True, True, True)
    with pytest.raises(ValueError, match="non reparse"):
        fsh.remove_junction_safely(sb)


def test_w2db_fuzzer_helpers_traces_pythonpath_and_job(tmp_path: Path) -> None:
    """[C-086][C-087] Verifica re-export su fuzzer e helper sincroni di fuzzer_helpers."""
    from _internal.dast_sandbox_runner import fuzzer_helpers as fh

    cov_f = tmp_path / "cov.json"
    cov_f.write_text("{bad", encoding="utf-8")
    bad_cov = fh._parse_coverage_traces(cov_f)
    cov_f.write_text(json.dumps([{"file_name": "b.py", "line_number": 2, "execution_count": 1}, {"file_name": "a.py", "line_number": 1, "execution_count": 3}]), encoding="utf-8")
    tr, stmts = fh._parse_coverage_traces(cov_f)

    sb_dir, ext_dir = tmp_path / "sb", tmp_path / "ext"
    (sb_dir / "sub").mkdir(parents=True)
    ext_dir.mkdir()
    pp = f"{sb_dir / 'sub'}{os.pathsep}{sb_dir / 'sub'}{os.pathsep}{sb_dir}{os.pathsep}{ext_dir}{os.pathsep} "
    res_dedup = fh._resolve_sandbox_pythonpath(sb_dir, pp, True)
    exp_pp = [str(sb_dir), str((sb_dir / "sub").resolve()), str(sb_dir.resolve())] if str(sb_dir) != str(sb_dir.resolve()) else [str(sb_dir), str((sb_dir / "sub").resolve())]
    assert res_dedup.split(os.pathsep) == exp_pp

    ps_ok = types.SimpleNamespace(Process=lambda pid: f"proc_{pid}")
    ps_bad = types.SimpleNamespace(Process=lambda _pid: (_ for _ in ()).throw(RuntimeError("nope")))
    closed: List[int] = []
    job_ref: List[Optional[int]] = [None]
    fh._close_job_ref_safe(job_ref, lambda j: closed.append(j))
    job_ref[0] = 42
    fh._close_job_ref_safe(job_ref, lambda j: closed.append(j))

    assert (
        dast_fuzz._parse_coverage_traces is fh._parse_coverage_traces,
        dast_fuzz._resolve_sandbox_pythonpath is fh._resolve_sandbox_pythonpath,
        dast_fuzz._spawn_win32_job_proc is fh._spawn_win32_job_proc,
        fh._parse_coverage_traces(tmp_path / "none.json"), bad_cov,
        ([t.statement_id for t in tr], stmts),
        str(ext_dir) not in fh._resolve_sandbox_pythonpath(sb_dir, pp, True),
        str(ext_dir) in fh._resolve_sandbox_pythonpath(sb_dir, pp, False),
        fh._resolve_sandbox_pythonpath(sb_dir, "", False),
        fh._resolve_psutil_proc(False, ps_ok, 10),
        fh._resolve_psutil_proc(True, ps_bad, 10),
        fh._resolve_psutil_proc(True, ps_ok, 10),
        closed, job_ref[0],
    ) == (
        True, True, True, ([], []), ([], []),
        (["a.py:1", "b.py:2"], ["a.py:1", "b.py:2"]),
        True, True, str(sb_dir), None, None, "proc_10", [42], None,
    )


def test_w2db_fuzzer_helpers_async_spawn_and_kill(tmp_path: Path) -> None:
    """[C-086] Verifica _kill_proc_async_safe e _spawn_win32_job_proc in asyncio."""
    from _internal.dast_sandbox_runner import fuzzer_helpers as fh

    class _Proc:
        def __init__(self, pid: int = 123, fail_kill: bool = False) -> None:
            self.pid, self.fail_kill, self.killed = pid, fail_kill, False

        def kill(self) -> None:
            if self.fail_kill:
                raise ProcessLookupError("gone")
            self.killed = True

        async def wait(self) -> int:
            return 0

    async def _run_checks() -> tuple[bool, bool, bool, bool, int]:
        k_none = await fh._kill_proc_async_safe(None)
        p_ok = _Proc()
        k_ok = await fh._kill_proc_async_safe(p_ok)
        k_err = await fh._kill_proc_async_safe(_Proc(fail_kill=True))

        async def _mk_exec(*_a: Any, **_k: Any) -> _Proc:
            return _Proc(pid=555)

        fake_aio = types.SimpleNamespace(subprocess=types.SimpleNamespace(PIPE=-1), create_subprocess_exec=_mk_exec)
        jref: List[Optional[int]] = [None]
        with pytest.raises(RuntimeError, match="Creazione Win32 Job"):
            await fh._spawn_win32_job_proc(fake_aio, ["py"], tmp_path, {}, 0, -3, jref, lambda: None, lambda *_: True, lambda *_: True)
        with pytest.raises(RuntimeError, match="AssignProcessToJobObject"):
            await fh._spawn_win32_job_proc(fake_aio, ["py"], tmp_path, {}, 0, -3, jref, lambda: 7, lambda *_: False, lambda *_: True)
        with pytest.raises(RuntimeError, match="ResumeThread"):
            await fh._spawn_win32_job_proc(fake_aio, ["py"], tmp_path, {}, 0, -3, jref, lambda: 7, lambda *_: True, lambda *_: False)
        proc_ok = await fh._spawn_win32_job_proc(fake_aio, ["py"], tmp_path, {}, 0, -3, jref, lambda: 7, lambda *_: True, lambda *_: True)
        return k_none, k_ok, p_ok.killed, k_err, proc_ok.pid

    assert asyncio.run(_run_checks()) == (False, True, True, False, 555)


def test_w2db_fe_clamp_and_fuzzer_profile() -> None:
    """[C-086] Verifica _clamp_port_bounds e _is_builder_profile."""
    from _internal.dast_sandbox_runner import fe_shadow as fes_top

    assert fes_top._clamp_port_bounds(19000, 18000) == (18000, 28999)
    assert fes_top._clamp_port_bounds(0, 19000) == (18000, 28999)
    assert fes_top._clamp_port_bounds(1, 18000) == (1, 18000)
    assert fes_top._clamp_port_bounds(18000, 18000) == (18000, 18000)
    assert dast_fuzz._is_builder_profile(" builder ") is True
    assert dast_fuzz._is_builder_profile("evaluator") is False
    assert dast_fuzz._is_builder_profile("") is False
    runner = dast_fuzz.DASTSandboxRunner()
    env_d, cmd_l, cov_p = runner._prepare_env_and_cmd(
        types.SimpleNamespace(sandbox_dir=Path.cwd()), [sys.executable, "-c", "pass"], None, lambda _d: None, lambda _e: {}
    )
    assert isinstance(env_d, dict) and isinstance(cmd_l, list) and str(cov_p).endswith("_nk_coverage_out.json")


def test_w2d_c_structural_loc_path_matching() -> None:
    """[C-086] Verifica is_production_script_path su path relativi, assoluti, .staging/lanes e test."""
    allowed = (
        "scripts/foo.py", "./scripts/sub/bar.py",
        r"G:\Il mio Drive\Antigravity\NK_Hub\scripts\a.py",
        ".staging/scripts/a.py", ".staging/lanes/w2d_c/scripts/a.py",
        "G:/NK_Hub/.staging/lanes/w2d_c/scripts/_internal/mod.py",
    )
    rejected = (
        "", "<target>", "<pre>", "tests/test_x.py", "scripts/tests/test_x.py",
        "G:/NK_Hub/scripts/sub/tests/test_x.py", ".staging/lanes/w2d_c/tests/test_x.py",
        "src_app/main.py", "scripts/readme.md", "scripts/",
    )
    assert all(loc_rules.is_production_script_path(p) for p in allowed)
    assert not any(loc_rules.is_production_script_path(p) for p in rejected)


def test_w2d_c_check_script_max_loc_and_quality_diff(tmp_path: Path) -> None:
    """[C-086] Verifica QD-INTERNAL-MAX-LOC (>350 vs <=350), check_python_quality_diff e deduplica."""
    code_350 = "\n".join(["x = 1"] * 350) + "\n"
    code_351 = "\n".join(["x = 1"] * 351) + "\n"
    assert loc_rules.check_script_max_loc(code_350, "scripts/ok.py") == []
    viols = loc_rules.check_script_max_loc(code_351, "scripts/bad.py")
    assert len(viols) == 1
    assert (viols[0].rule_id, viols[0].line_number, viols[0].severity) == ("QD-INTERNAL-MAX-LOC", 351, "HIGH")
    assert loc_rules.check_script_max_loc(code_351, "tests/test_big.py") == []
    assert loc_rules.check_script_max_loc(code_351, "scripts/tests/test_big.py") == []
    assert loc_rules.check_script_max_loc(code_351, "src_app/big.py") == []

    qd_hit = qd_chk.check_python_quality_diff("", code_351, "scripts/new_big.py")
    assert [v.rule_id for v in qd_hit] == ["QD-INTERNAL-MAX-LOC"]
    assert qd_chk.check_python_quality_diff("", code_350, "scripts/new_ok.py") == []

    ns = type("Args", (), {"quality_diff": True, "allowed_files": "", "json": True})()
    ded_v, ded_blk = agv_cli._run_quality_and_scope_checks(
        ns, [(Path("scripts/new_big.py"), "", code_351)], [tmp_path], tmp_path
    )
    loc_hits = [v for v in ded_v if v.rule_id == "QD-INTERNAL-MAX-LOC"]
    assert (len(loc_hits), ded_blk) == (1, 1)


def test_w2d_c_no_false_positives_on_lane_scripts_le_350() -> None:
    """[C-086] Nessun falso positivo QD-INTERNAL-MAX-LOC sui file reali <= 350 LOC."""
    ws_root = Path(__file__).resolve().parent.parent
    rel_scripts = (
        "scripts/ast_guard_validator.py",
        "scripts/nk_sovereign_mcp.py",
        "scripts/_internal/ast_guard_validator/structural_loc_rules.py",
        "scripts/_internal/ast_guard_validator/cli_helpers.py",
        "scripts/_internal/ast_guard_validator/quality_diff_checker.py",
        "scripts/_internal/nk_acs_fastguard/z2_and_l0_helpers.py",
    )
    for rel in rel_scripts:
        fpath = ws_root / rel
        if fpath.is_file():
            txt = fpath.read_text(encoding="utf-8")
            assert len(txt.splitlines()) <= 350
            assert loc_rules.check_script_max_loc(txt, fpath.as_posix()) == []


def test_w2d_c_cli_blocks_max_loc_without_quality_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-086] La CLI ast_guard_validator blocca >350 LOC in scripts/ anche SENZA --quality-diff."""
    agv = load_nk_script_module("ast_guard_validator")
    repo = tmp_path / "cli_repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "scripts" / "ok.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
    (repo / "scripts" / "too_long.py").write_text("\n".join(["x = 1"] * 351) + "\n", encoding="utf-8")
    (repo / "tests" / "test_long.py").write_text("\n".join(["def test_a(): pass"] * 360) + "\n", encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["ast_guard_validator.py", "--target", str(repo), "--json"])
    rc_json = agv.main()
    payload = json.loads(capsys.readouterr().out)
    assert (rc_json, payload["passed"], payload["total_violations"] >= 1) == (1, False, True)
    loc_viols = [v for v in payload["violations"] if v["rule"] == "QD-INTERNAL-MAX-LOC"]
    assert (len(loc_viols), loc_viols[0]["file"].endswith("scripts/too_long.py"), loc_viols[0]["line"]) == (1, True, 351)

    monkeypatch.setattr(sys, "argv", ["ast_guard_validator.py", "--target", str(repo)])
    rc_txt = agv.main()
    assert (rc_txt, "QD-INTERNAL-MAX-LOC" in capsys.readouterr().out) == (1, True)

    (repo / "scripts" / "too_long.py").write_text("\n".join(["x = 1"] * 350) + "\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["ast_guard_validator.py", "--target", str(repo), "--json"])
    rc_ok = agv.main()
    ok_payload = json.loads(capsys.readouterr().out)
    assert (rc_ok, ok_payload["passed"], ok_payload["total_violations"]) == (0, True, 0)


def test_w2d_c_quality_diff_and_payload_branches(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-086] Copre rami check_python_quality_diff e _strip_staging_prefix_parts."""
    assert qd_chk.check_python_quality_diff("x = 1\n", "x = 1\n", "scripts/a.py") == []
    syn_v = qd_chk.check_python_quality_diff("x = 1\n", "def bad(:\n", "scripts/a.py")
    assert len(syn_v) == 1 and syn_v[0].rule_id == "QD-SYNTAX-ERROR"

    pre = "def fn(x):\n    return x\n"
    branches = "\n".join(f"    if x == {i}: return {i}" for i in range(12))
    post = f"def fn(x):\n{branches}\n    return 0\n"
    mod_v = qd_chk.check_python_quality_diff(pre, post, "scripts/mod.py")
    assert any(v.severity in ("HIGH", "MEDIUM") for v in mod_v)
    grid_v = qd_chk.check_python_quality_diff(pre, post, "tests/test_g0_fast.py")
    assert all(v.rule_id != "QD-INTERNAL-MAX-LOC" for v in grid_v)
    assert loc_rules._strip_staging_prefix_parts([".staging"]) == []
    assert loc_rules._strip_staging_prefix_parts([".staging", "lanes"]) == ["lanes"]
    assert loc_rules._strip_staging_prefix_parts(["a", ".staging", "lanes", "l1", "scripts", "x.py"]) == ["scripts", "x.py"]


def test_w2d_c_payload_and_console_branches(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-086] Copre _append_quality_payload e stampa testuale _run_quality_and_scope_checks."""
    syn_v = qd_chk.check_python_quality_diff("x = 1\n", "def bad(:\n", "scripts/a.py")
    p_no: Dict[str, Any] = {}
    agv_cli._append_quality_payload(p_no, type("A", (), {"quality_diff": False, "allowed_files": ""})(), 0, [])
    assert "quality_diff_violations" not in p_no
    p_yes: Dict[str, Any] = {}
    agv_cli._append_quality_payload(p_yes, type("A", (), {"quality_diff": False, "allowed_files": "*.py"})(), 1, syn_v)
    assert (p_yes["quality_diff_violations"], len(p_yes["quality_diff_details"])) == (1, 1)

    ns_txt = type("A", (), {"quality_diff": True, "allowed_files": "", "json": False})()
    agv_cli._run_quality_and_scope_checks(ns_txt, [(Path("tests/t.py"), "x=1\n", "def bad(:\n")], [tmp_path], tmp_path)
    assert "[QUALITY-DIFF:HIGH]" in capsys.readouterr().out
    assert qd_chk.check_python_quality_diff("", "def ok_fn() -> int:\n    return 1\n", "scripts/clean.py") == []


def test_w3_anti_megatest_transitive_bfs_and_canonical_audit() -> None:
    """[C-045][C-086] Copre chiusura BFS transitiva helper, fixture/dunder skip e 0 violazioni su tutti i 18 file Grid-7."""
    cycle_src = (
        "@pytest.fixture\ndef _fx():\n    from _internal.a.b import x\n    assert 1 == 1\n"
        "def __dunder__():\n    assert 1 == 1\n"
        "def _h1():\n    from _internal.p1 import x\n    from _internal.p2 import y\n    return _h2()\n"
        "def _h2():\n    from _internal.p3 import z\n    from _internal.p4 import w\n    return _h1()\n"
        "def _check_big():\n    assert (1, 2, 3, 4, 5, 6, 7, 8, 9, 10) == (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)\n"
        + "def _loc_h():\n" + "    x = 1\n" * 44 + "    assert x == 1\n"
        + "def _noas_h():\n" + "    x = 1\n" * 45
        + "def test_t(_fx):\n    assert (1, 2, 3, 4, 5, 6, 7, 8, 9) == (1, 2, 3, 4, 5, 6, 7, 8, 9)\n    _h1()\n    _check_big()\n"
        + "def test_loc_b():\n" + "    y = 1\n" * 44 + "    _loc_h()\n"
        + "def test_noas_b():\n" + "    z = 1\n" * 44 + "    _noas_h()\n"
    )
    tree = ast.parse(cycle_src)
    helpers = am_rules._collect_local_helpers(tree, cycle_src.splitlines())
    viols = am_rules.check_test_file_anti_megatest(tree, cycle_src, "tests/test_x_fast.py")
    rids = {v.rule_id for v in viols}
    v_pairs = set(map(lambda v: (v.symbol_name, v.rule_id), viols))
    loc_b_budget = (v_pairs & {("test_loc_b", "QD-TEST-HELPER-BUDGET"), ("test_noas_b", "QD-TEST-HELPER-BUDGET")}) == {("test_loc_b", "QD-TEST-HELPER-BUDGET")}
    ws_root = Path(__file__).resolve().parent.parent
    grid_rels = ("tests/test_g0_p0_fast.py", "tests/test_g4_fast.py", "tests/stress/test_g1_stress.py")
    ex_list = ("tests/test_g6_integration.py::test_skill_evals_golden_set_and_contracts",)
    grid_viols = [f"{r}:{v.symbol_name}:{v.rule_id}" for r in grid_rels for src_txt in [(ws_root / r).read_text(encoding="utf-8-sig")] for v in am_rules.check_test_file_anti_megatest(ast.parse(src_txt), src_txt, r, exemptions=ex_list)]
    assert ("_fx" not in helpers, "__dunder__" not in helpers, {"_h1", "_h2", "_check_big"}.issubset(helpers), {"QD-TEST-FANOUT-L1", "QD-TEST-HELPER-BUDGET"}.issubset(rids), loc_b_budget, grid_viols) == (True, True, True, True, True, [])


def test_g4_w3_holdout_verify_edge_branches(tmp_path: Path) -> None:
    """[W3] Copre lock resolution, single entry checks, load/compare pair e prod extra in holdout_verify."""
    prod, sb = tmp_path / "prod_hv", tmp_path / "sb_hv"
    for base in (prod, sb):
        (base / "tests").mkdir(parents=True)
        (base / "scripts").mkdir(parents=True)
        (base / "nk_tracking").mkdir(parents=True)
    (sb / "tests" / "test_ok.py").write_text("assert 1 == 1\n", encoding="utf-8")
    (sb / "tests" / "test_mod.py").write_text("assert 2 == 2\n", encoding="utf-8")
    (prod / "scripts" / "extra.py").write_text("E = 1\n", encoding="utf-8")
    (sb / "scripts" / "extra.py").write_text("E = 1\n", encoding="utf-8")
    ok_sha = dast_hv.compute_lf_sha256(sb / "tests" / "test_ok.py")
    bad_prof = dast_hv.verify_sandbox_holdouts(prod, sb, "builder", [], [])
    extra_map = {"extra.py": dast_hv.compute_lf_sha256(prod / "scripts" / "extra.py")}
    extra_comb = dast_hv.compute_combined_sha256(extra_map)
    (prod / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": extra_comb}), encoding="utf-8")
    (sb / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": "0" * 64}), encoding="utf-8")
    pair_res = dast_hv._load_and_compare_lock_pair("governance_lock.json", prod / "nk_tracking" / "governance_lock.json", sb / "nk_tracking" / "governance_lock.json")
    (sb / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": extra_comb}), encoding="utf-8")
    single_res = dast_hv._verify_single_lock_manifest("governance_lock.json", prod, sb, set(), set(), is_mandatory=True)
    got = [
        bad_prof["passed"], "--verify-holdout" in bad_prof["error"],
        dast_hv._resolve_lock_rel_target("governance_lock.json", "C:/x/scripts", prod, sb).as_posix(),
        dast_hv._resolve_lock_rel_target("oracle_lock.json", None, prod, sb).as_posix(),
        dast_hv._overlaid_lock_result("tests/test_x.py")[2],
        dast_hv._overlaid_lock_result("scripts/x.py")[2],
        dast_hv._check_single_locked_entry(sb, sb.resolve(), "../../escape.py", ok_sha, set(), set())[2][0].startswith("escaped_lock_path"),
        dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_ok.py", ok_sha, set(), {"tests/test_ok.py"})[2],
        dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_miss.py", ok_sha, set(), set())[2],
        dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_mod.py", "0" * 64, set(), set())[2],
        dast_hv._missing_both_locks_result("x.json", True)[3][0].startswith("Manifest lock obbligatorio"),
        len(pair_res[1]), single_res[0], single_res[3], single_res[4],
    ]
    assert got == [
        False, True, "scripts", "tests", ["overlaid_locked_holdout:tests/test_x.py"], [],
        True, ["deleted_locked:tests/test_ok.py"], ["missing_locked:tests/test_miss.py"],
        ["modified_locked:tests/test_mod.py"], True, 1, 1, [], True,
    ]


def test_g4_w3_dast_win32_job_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W3] Copre fallback non-win32, fail/success job object e RSS psutil/fallback in win32_job."""
    from _internal.dast_sandbox_runner import win32_job as dwj

    closed: list[int] = []
    fake_k32 = types.SimpleNamespace(
        CreateJobObjectW=lambda *_a: 77,
        SetInformationJobObject=lambda *_a: 1,
        OpenProcess=lambda *_a: 88,
        AssignProcessToJobObject=lambda *_a: 1,
        CreateToolhelp32Snapshot=lambda *_a: dast_const.INVALID_HANDLE_VALUE,
        CloseHandle=lambda h: closed.append(int(h.value or 0)) or 1,
    )
    win_sys = types.SimpleNamespace(platform="win32")
    lin_sys = types.SimpleNamespace(platform="linux")
    monkeypatch.setattr(dwj, "_facade_attr", lambda k, d=None: {"sys": lin_sys, "_kernel32": fake_k32}.get(k, d))
    non_w = (dwj._create_kill_on_close_job(), dwj._assign_pid_to_job(77, 10), dwj._resume_process_primary_thread(10), dwj._terminate_process_tree_fallback(10))
    monkeypatch.setattr(dwj, "_facade_attr", lambda k, d=None: {"sys": win_sys, "_kernel32": fake_k32, "_HAS_PSUTIL": True}.get(k, d))
    ok_job = dwj._create_kill_on_close_job(max_memory_bytes=4096)
    ok_asg = dwj._assign_pid_to_job(77, 10)
    ok_res = dwj._resume_process_primary_thread(10)
    fake_ps = types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=2048), children=lambda recursive=True: [])
    rss_ps = dwj._get_process_memory_rss(10, p_process=fake_ps)
    dwj._close_job_handle_safe(77)
    bad_k32 = types.SimpleNamespace(CreateJobObjectW=lambda *_a: 0, SetInformationJobObject=lambda *_a: 0, OpenProcess=lambda *_a: 0, CloseHandle=lambda *_a: (_ for _ in ()).throw(OSError("c")))
    monkeypatch.setattr(dwj, "_facade_attr", lambda k, d=None: {"sys": win_sys, "_kernel32": bad_k32, "_HAS_PSUTIL": False, "_create_kill_on_close_job": lambda: 55, "_assign_pid_to_job": lambda *_a: False}.get(k, d))
    fail_assign = dwj._assign_to_kill_on_close_job(10)
    pt_m = (
        dast_ep._build_pytest_metrics(0, "2 passed in 0.10s", "", 0.1)["passed"],
        dast_ep._build_pytest_metrics(0, "... [100%]\n", "", 0.1)["tests_passed"],
        dast_ep._build_pytest_metrics(0, "", "", 0.1)["no_tests_collected"],
        dast_ep._build_pytest_metrics(0, "2 passed, 1 deselected in 0.10s", "", 0.1, max_allowed_deselected=1)["passed"],
    )
    assert [non_w, ok_job, ok_asg, ok_res, rss_ps, 77 in closed, 88 in closed, fail_assign, pt_m] == [
        (None, False, False, 0), 77, True, False, 2048, True, True, None, (True, 3, True, True),
    ]
