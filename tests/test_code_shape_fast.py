# [ROLE] Fast zero-mock unit and CLI tests for NK-CodeShape-v3.1 AST engine.
"""Zero-mock verification suite for scripts/_internal/nk_common/code_shape.py."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

_LANE_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS_DIR = str(_LANE_ROOT / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _internal.nk_common import code_shape as cs

_POLICY_PATH = _LANE_ROOT / "nk_genome" / "configs" / "code_shape_policy.json"
_CLEAN_HDR = '# [ROLE] Sample clean module.\n"""Docstring."""\n\n__all__ = ["x"]\n\n'


def _parse_fn(src: str, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"Function {name} not found")


@pytest.mark.fast
def test_root_and_lane_and_default_provenance(tmp_path: Path) -> None:
    def_cp = cs.DEFAULT_POLICY["profiles"]["control-plane"]
    assert def_cp["max_cogc"]["provenance"] == "OFFICIAL"
    assert def_cp["max_formatted_lines"]["provenance"] == "LOCAL"
    lane_file = (
        tmp_path
        / ".staging"
        / "lanes"
        / "demo"
        / "scripts"
        / "_internal"
        / "nk_common"
        / "code_shape.py"
    )
    hub_r, ln_r = cs._root_and_lane(lane_file)
    assert hub_r == tmp_path.resolve()
    assert ln_r == (tmp_path / ".staging" / "lanes" / "demo").resolve()
    flat_stg = tmp_path / ".staging" / "scripts" / "code_shape.py"
    assert cs._root_and_lane(flat_stg) == (tmp_path.resolve(), None)


@pytest.mark.fast
def test_policy_loader_defaults_explicit_and_overrides(tmp_path: Path) -> None:
    if _POLICY_PATH.is_file():
        pol = cs.load_code_shape_policy(policy_path=_POLICY_PATH)
        assert pol["schema_version"] == "nk-code-shape-v3.1"
        cp = pol["profiles"]["control-plane"]
        assert cp["max_cogc"]["value"] == 15 and cp["max_cogc"]["provenance"] == "OFFICIAL"
        assert cp["max_formatted_lines"]["value"] == 750
        assert cp["max_formatted_lines"]["provenance"] == "LOCAL"
        assert pol["profiles"]["app-repo"]["roles"]["declarative"]["ast_verified"]["value"] is True

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    assert cs.load_code_shape_policy(policy_path=bad_json)["schema_version"] == "nk-code-shape-v3.1"

    arr_json = tmp_path / "arr.json"
    arr_json.write_text("[1, 2, 3]", encoding="utf-8")
    assert cs.load_code_shape_policy(policy_path=arr_json) == cs.DEFAULT_POLICY

    stg = tmp_path / ".staging" / "nk_genome" / "configs" / "code_shape_policy.json"
    stg.parent.mkdir(parents=True)
    stg.write_text(
        json.dumps(
            {"profiles": {"control-plane": {"max_cogc": {"value": 12, "provenance": "LOCAL"}}}}
        ),
        encoding="utf-8",
    )
    merged = cs.load_code_shape_policy(workspace_root=tmp_path)
    assert merged["profiles"]["control-plane"]["max_cogc"]["value"] == 12
    assert merged["profiles"]["control-plane"]["max_file_bytes"]["value"] == 42000
    assert cs.load_code_shape_policy()["schema_version"] == "nk-code-shape-v3.1"
    assert cs.load_code_shape_policy(workspace_root=tmp_path / "empty") == cs.DEFAULT_POLICY


@pytest.mark.fast
def test_cognitive_and_cyclomatic_complexity_constructs() -> None:
    src = """
class Box:
    def walk(self, items, flag):
        total = 0
        if flag and items and len(items) > 1 or not flag:
            for item in items:
                if item > 0:
                    total += item
            else:
                total += 1
        elif items is None:
            total = -1
        else:
            total = 2
        while total > 50:
            total -= 10
        try:
            with open("x") as fh:
                res = fh.read() if flag else ""
        except ValueError:
            res = self.walk([], False)
        else:
            res = str(total)
        finally:
            total += 0
        match total:
            case n if n > 5:
                fn = lambda v: v + 1
                total = fn(n)
            case _:
                total = 0
        def inner(k):
            return k if k > 0 else -k
        return inner(total)

async def async_flow(seq):
    async for x in seq:
        assert x > 0
    return [i for i in range(5) if i % 2 == 0]
"""
    walk_fn = _parse_fn(src, "walk")
    assert cs.compute_cognitive_complexity(walk_fn) >= 15
    assert cs.compute_cyclomatic_complexity(walk_fn) >= 12
    async_fn = _parse_fn(src, "async_flow")
    assert cs.compute_cognitive_complexity(async_fn) == 1
    assert cs.compute_cyclomatic_complexity(async_fn) == 5

    rec_src = "def fact(n):\n    return 1 if n <= 1 else n * fact(n - 1)\n"
    assert cs.compute_cognitive_complexity(_parse_fn(rec_src, "fact")) == 2


@pytest.mark.fast
def test_max_nesting_and_param_counts() -> None:
    chain = (
        "def flat(x):\n"
        "    if x == 1:\n        return 1\n"
        "    elif x == 2:\n        return 2\n"
        "    else:\n        return 3\n"
    )
    assert cs.compute_max_nesting(_parse_fn(chain, "flat")) == 1

    deep = (
        "def deep(xs, ok):\n"
        "    if ok:\n"
        "        for x in xs:\n"
        "            with open('a'):\n"
        "                try:\n"
        "                    match x:\n"
        "                        case 1:\n"
        "                            pass\n"
        "                except Exception:\n"
        "                    pass\n"
        "                else:\n"
        "                    pass\n"
        "                finally:\n"
        "                    pass\n"
        "        else:\n"
        "            pass\n"
        "    def nested():\n"
        "        if ok:\n            pass\n"
    )
    assert cs.compute_max_nesting(_parse_fn(deep, "deep")) == 5

    sig_src = (
        "class C:\n"
        "    def m(self, a, /, b, *args, c=1, **kw):\n        pass\n"
        "    @classmethod\n"
        "    def k(cls, x):\n        pass\n"
        "def f(a, b, c):\n    pass\n"
    )
    assert cs.count_function_params(_parse_fn(sig_src, "m")) == 5
    assert cs.count_function_params(_parse_fn(sig_src, "k")) == 1
    assert cs.count_function_params(_parse_fn(sig_src, "f")) == 3


@pytest.mark.fast
def test_sloc_fmt_and_bytes_per_loc_rules() -> None:
    assert cs.compute_sloc_fmt("   \n# comment\n") == 0
    assert cs.compute_bytes_per_loc("   \n") == (0.0, 0)
    src = (
        "# [ROLE] Demo header with lots of descriptive words for telemetry exclusion.\n"
        '"""Module docstring.\nLine 2.\n"""\n'
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    import os\n"
        "if False:\n    from foo import bar\n"
        'TEXT = """\n' + ("x" * 120 + "\n") * 3 + '"""\n'
        "def f():\n    '''fn doc'''\n    return 1\n"
    )
    assert cs.compute_sloc_fmt(src, allow_if_false_mirrors=True) == 8
    assert cs.compute_sloc_fmt(src, allow_if_false_mirrors=False) == 10
    bpl_excl, sloc = cs.compute_bytes_per_loc(src)
    bpl_incl, _ = cs.compute_bytes_per_loc(
        src, exclude_role_header=False, exclude_multiline_strings=False
    )
    assert sloc == 8
    assert bpl_excl < bpl_incl
    assert cs.compute_sloc_fmt("def broken(:\n    x = 1\n") == 2

    dense_short = _CLEAN_HDR + "\n".join(f"var_{i} = '{'a' * 95}'" for i in range(10)) + "\n"
    rep_short = cs.evaluate_file_shape("scripts/short.py", dense_short)
    assert not any(w["rule_id"] == "CS-BYTES-PER-LOC" for w in rep_short["warnings"])

    dense_long = _CLEAN_HDR + "\n".join(f"var_{i} = '{'a' * 95}'" for i in range(55)) + "\n"
    rep_long = cs.evaluate_file_shape("scripts/long.py", dense_long)
    assert any(w["rule_id"] == "CS-BYTES-PER-LOC" for w in rep_long["warnings"])


@pytest.mark.fast
def test_declarative_ast_verified_vs_suffix_gaming() -> None:
    pure = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    import subprocess\n"
        "ITEMS = {'a': 1, 'b': 2}\n"
        "def get_item(k):\n    return ITEMS.get(k) if k else None\n"
    )
    assert cs.is_ast_declarative(ast.parse(pure)) is True

    io_cases = [
        "import subprocess\nX = 1\n",
        "from urllib import request\nX = 1\n",
        "from os import system\nsystem('id')\n",
        "import os as o\ndef f():\n    return o.remove('x')\n",
        "import importlib\nM = importlib.import_module('json')\n",
        "def f():\n    return open('a.txt')\n",
        "from pathlib import Path\ndef f():\n    return Path('a').read_text()\n",
        "from pathlib import Path\ndef f():\n    return Path('a').rename('b')\n",
        "from pathlib import Path\ndef f():\n    return list(Path('a').iterdir())\n",
        "import os\ndef f():\n    return os.remove('a')\n",
        "for i in range(3):\n    pass\n",
        "if True:\n    for i in range(3):\n        X = i\n",
        "def hi(a, b, c, d):\n    if a and b and c and d:\n        return 1\n    return 0\n",
    ]
    for bad in io_cases:
        assert cs.is_ast_declarative(ast.parse(bad)) is False
    assert cs.is_ast_declarative(ast.parse("import subprocess\nX = 1\n"), zero_io=False) is True

    decl_760 = _CLEAN_HDR + "\n".join(f"C_{i} = {i}" for i in range(756)) + "\n"
    rep_decl = cs.evaluate_file_shape("scripts/tables.py", decl_760)
    assert rep_decl["is_declarative"] is True
    assert rep_decl["role"] == "declarative"
    assert rep_decl["ok"] is True

    gamed_760 = (
        _CLEAN_HDR + "import subprocess\n" + "\n".join(f"C_{i} = {i}" for i in range(755)) + "\n"
    )
    rep_gamed = cs.evaluate_file_shape("scripts/constants_schema.py", gamed_760)
    assert rep_gamed["is_declarative"] is False
    assert any(v["rule_id"] == "CS-MAX-LINES" for v in rep_gamed["violations"])

    app_gamed = cs.evaluate_file_shape(
        "src/schemas.py", "def f():\n    return open('x')\n", profile="app-repo", role="declarative"
    )
    assert app_gamed["role"] == "service"


@pytest.mark.fast
def test_indent_golfing_and_module_hygiene() -> None:
    assert cs.check_indent_golfing_shape("   \n") == []
    assert cs.check_indent_golfing_shape("def ok():\n    return 1\n") == []
    bad = (
        "def a(): return 1\n"
        "class B: pass\n"
        "if True: x = 1\n"
        "else: x = 2\n"
        "try:\n    x = 1\n"
        "finally: x = 3\n"
        "a = 1; b = 2\n"
        "def ind_s():\n  y = 1\n"
        "def ind_t():\n\tz = 2\n"
    )
    viols = cs.check_indent_golfing_shape(bad, "bad.py")
    assert all(v["rule_id"] == "QD-INDENT-GOLFING" for v in viols)
    assert len(viols) >= 7
    assert cs.check_indent_golfing_shape("x = 'unterminated\n", "tok.py")
    assert cs.check_indent_golfing_shape("a = 1; b = 2\ndef (\n", "syn.py")
    mc_viols = cs.check_indent_golfing_shape("match x:\n    case 1: y = 2\n", "mc.py")
    assert len(mc_viols) == 1 and mc_viols[0]["rule_id"] == "QD-INDENT-GOLFING"

    good_hyg = cs.inspect_module_hygiene(_CLEAN_HDR + "x = 1\n", ast.parse(_CLEAN_HDR + "x = 1\n"))
    assert good_hyg == {"has_role_header": True, "has_docstring": True, "has_dunder_all": True}
    ann_src = '__all__: list[str] = ["x"]\n'
    assert cs.inspect_module_hygiene(ann_src, ast.parse(ann_src))["has_dunder_all"] is True
    bare_rep = cs.evaluate_file_shape("scripts/bare.py", "x = 1\n")
    warn_ids = {w["rule_id"] for w in bare_rep["warnings"]}
    assert {"CS-MISSING-ROLE-HEADER", "CS-MISSING-DOCSTRING", "CS-MISSING-DUNDER-ALL"} <= warn_ids


@pytest.mark.fast
def test_role_header_colon_and_space_variants() -> None:
    valid_headers = (
        "# [ROLE]: foo | [EXPORTS]: a",
        "# [ROLE] foo",
    )
    for header in valid_headers:
        src = f"{header}\nx = 1\n"
        hyg = cs.inspect_module_hygiene(src, ast.parse(src))
        assert hyg["has_role_header"] is True
        bpl, sloc = cs.compute_bytes_per_loc(src, exclude_role_header=True)
        assert sloc == 1 and bpl == 5.0
        full = f'{header}\n"""Doc."""\n\n__all__ = ["x"]\n\nx = 1\n'
        rep = cs.evaluate_file_shape("scripts/role_ok.py", full)
        assert not any(w["rule_id"] == "CS-MISSING-ROLE-HEADER" for w in rep["warnings"])

    invalid_headers = ("# [ROLE]", "# [ROLE]:", "# [ROLE]:   ")
    for header in invalid_headers:
        src = f"{header}\nx = 1\n"
        hyg = cs.inspect_module_hygiene(src, ast.parse(src))
        assert hyg["has_role_header"] is False
        bpl, sloc = cs.compute_bytes_per_loc(src, exclude_role_header=True)
        assert sloc == 1 and bpl == 5.0
        full = f'{header}\n"""Doc."""\n\n__all__ = ["x"]\n\nx = 1\n'
        rep = cs.evaluate_file_shape("scripts/role_bad.py", full)
        assert any(w["rule_id"] == "CS-MISSING-ROLE-HEADER" for w in rep["warnings"])


@pytest.mark.fast
def test_cross_package_private_and_test_name_regex() -> None:
    cross_src = (
        "from _internal.pkg_b import _secret, __version__\n"
        "import _internal.pkg_c as pc\n"
        "X = pc._hidden\n"
        "if False:\n    from _internal.pkg_d import _mirror_ok\n"
    )
    v_cross = cs.find_cross_package_private_access(
        ast.parse(cross_src), "scripts/_internal/pkg_a/mod.py", allow_if_false_mirrors=True
    )
    assert len(v_cross) == 2
    assert {v["symbol_name"] for v in v_cross} == {"_secret", "_hidden"}

    v_no_mirror = cs.find_cross_package_private_access(
        ast.parse(cross_src), "scripts/_internal/pkg_a/mod.py", allow_if_false_mirrors=False
    )
    assert len(v_no_mirror) == 3

    intra = "from _internal.pkg_a.helpers import _ok\n"
    assert (
        cs.find_cross_package_private_access(ast.parse(intra), "scripts/_internal/pkg_a/m.py") == []
    )
    assert cs.find_cross_package_private_access(ast.parse(intra), "scripts/pkg_a.py") == []
    assert cs.find_cross_package_private_access(ast.parse(cross_src), "tests/test_ok.py") == []
    src_cross = cs.find_cross_package_private_access(
        ast.parse("from pkg_b import _priv\n"), "src/pkg_a/mod.py"
    )
    assert len(src_cross) == 1

    bad_test = cs.evaluate_file_shape(
        "tests/test_w3_append.py", "def test_round2_x():\n    assert 1\n"
    )
    forbid = [v for v in bad_test["violations"] if v["rule_id"] == "CS-FORBID-TEST-NAME"]
    assert len(forbid) == 2


@pytest.mark.fast
def test_evaluate_thresholds_and_disk_read(tmp_path: Path) -> None:
    syn = cs.evaluate_file_shape("scripts/bad.py", "def broken(:\n")
    assert not syn["ok"] and syn["violations"][0]["rule_id"] == "CS-SYNTAX-ERROR"

    p_rep = cs.evaluate_file_shape(
        "scripts/p.py", _CLEAN_HDR + "def f(a, b, c, d, e, f1, g, h, i):\n    return a\n"
    )
    assert any(v["rule_id"] == "CS-MAX-PARAMS" for v in p_rep["violations"])

    wp = cs.evaluate_file_shape(
        "scripts/wp.py", _CLEAN_HDR + "def f(a, b, c, d, e, f1, g):\n    return a\n"
    )
    assert any(w["rule_id"] == "CS-PARAMS-WARN" for w in wp["warnings"])

    big_b = _CLEAN_HDR + "import os\n" + "\n".join(f"X_{i} = '{'a' * 90}'" for i in range(460))
    b_rep = cs.evaluate_file_shape("scripts/big.py", big_b + "\n")
    assert any(v["rule_id"] == "CS-MAX-BYTES" for v in b_rep["violations"])
    assert any(w["rule_id"] == "CS-SLOC-SOFT" for w in b_rep["warnings"])

    disk_file = tmp_path / "disk_mod.py"
    disk_file.write_bytes((_CLEAN_HDR + "x = 1\n").encode("utf-8-sig"))
    d_rep = cs.evaluate_file_shape(disk_file)
    assert d_rep["ok"] is True and d_rep["bytes"] > 0


@pytest.mark.fast
def test_evaluate_app_repo_roles() -> None:
    router_src = "import os\n" + "\n".join(f"x_{i} = os.listdir('.')" for i in range(460)) + "\n"
    r_rep = cs.evaluate_file_shape("src/api/routes.py", router_src, profile="app-repo")
    assert r_rep["role"] == "router"
    assert any(v["rule_id"] == "CS-MAX-LINES" for v in r_rep["violations"])

    dom_rep = cs.evaluate_file_shape(
        "src/domain/repo.py", "import os\nX = os.listdir('.')\n", profile="app-repo"
    )
    assert dom_rep["role"] == "repo_domain" and dom_rep["ok"] is True

    test_420 = "\n".join(f"x_{i} = {i}" for i in range(420)) + "\n"
    t_rep = cs.evaluate_file_shape("tests/test_sample.py", test_420, profile="app-repo")
    assert t_rep["role"] == "test"
    assert any(w["rule_id"] == "CS-LINES-WARN" for w in t_rep["warnings"])


@pytest.mark.fast
def test_baseline_ratchet_and_cli_modes(tmp_path: Path, capsys: object) -> None:
    (tmp_path / "scripts" / ".venv").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts" / ".venv" / "skip.py").write_text("a=1;b=2\n", encoding="utf-8")
    clean_py = tmp_path / "scripts" / "clean.py"
    clean_py.write_text(_CLEAN_HDR + "x = 1\n", encoding="utf-8")
    bad_py = tmp_path / "scripts" / "legacy.py"
    bad_py.write_text(_CLEAN_HDR + "a = 1; b = 2\n", encoding="utf-8")
    (tmp_path / "tests" / "test_good.py").write_text("def test_ok():\n    assert 1\n", "utf-8")

    base = cs.generate_baseline(tmp_path)
    assert list(base["files"]) == ["scripts/legacy.py"]
    assert len(cs.generate_baseline(tmp_path, include_all=True)["files"]) == 3

    bp = tmp_path / "nk_tracking" / "arch_baseline.json"
    assert cs.main(["--generate-baseline", "--root", str(tmp_path), "--output", str(bp)]) == 0
    assert bp.is_file()
    assert cs.main(["--check", "--root", str(tmp_path), "--baseline", str(bp), "--json"]) == 0
    assert cs.main(["--single-file", str(clean_py), "--root", str(tmp_path)]) == 0
    assert (
        cs.main(["--single-file", str(bad_py), "--root", str(tmp_path), "--baseline", str(bp)]) == 0
    )
    assert cs.main(["--single-file", str(tmp_path / "missing.py"), "--root", str(tmp_path)]) == 1
    assert cs.main([]) == 2

    outside = tmp_path.parent / "outside_cs_test.py"
    outside.write_text(_CLEAN_HDR + "x = 1\n", encoding="utf-8")
    try:
        assert cs.main(["--single-file", str(outside), "--root", str(tmp_path)]) == 0
    finally:
        outside.unlink(missing_ok=True)

    new_bad = cs.evaluate_file_shape("scripts/new_bad.py", _CLEAN_HDR + "a = 1; b = 2\n")
    rat_new = cs.evaluate_baseline_ratchet(new_bad, base)
    assert not rat_new["ok"] and rat_new["regressions"][0]["reason"] == "new_file_violation"

    bad_py.write_text(_CLEAN_HDR + "a = 1; b = 2\nc = 3; d = 4\n", encoding="utf-8")
    assert cs.main(["--check", "--root", str(tmp_path), "--baseline", str(bp)]) == 1
    _ = capsys


@pytest.mark.fast
def test_ratchet_staging_prefix_and_per_symbol_anti_trading() -> None:
    base = {
        "schema_version": "nk-code-shape-v3.1",
        "profile": "control-plane",
        "files": {
            "scripts/mod.py": {
                "lines": 100,
                "bytes": 2000,
                "max_cogc": 30,
                "max_cc": 10,
                "max_nesting": 3,
                "max_params": 4,
                "golfing_count": 0,
                "violations": [
                    {
                        "rule_id": "CS-MAX-COGC",
                        "symbol_name": "f1",
                        "line_number": 10,
                        "message": "'f1' cogc 30 > 15.",
                    },
                    {
                        "rule_id": "CS-MAX-COGC",
                        "symbol_name": "f2",
                        "line_number": 40,
                        "message": "'f2' cogc 16 > 15.",
                    },
                ],
            }
        },
    }
    # Staging prefix lookup hits baseline entry cleanly (R1-P2-02)
    stg_rep = {
        "file_path": ".staging/lanes/w0/scripts/mod.py",
        "lines": 100,
        "bytes": 2000,
        "max_cogc": 30,
        "max_cc": 10,
        "max_nesting": 3,
        "max_params": 4,
        "golfing_count": 0,
        "violations": list(base["files"]["scripts/mod.py"]["violations"]),
    }
    assert cs.evaluate_baseline_ratchet(stg_rep, base)["ok"] is True
    # Secondary function regression up to file max is caught (R1-P2-03)
    sec_reg = {
        **stg_rep,
        "violations": [
            {
                "rule_id": "CS-MAX-COGC",
                "symbol_name": "f1",
                "line_number": 10,
                "message": "'f1' cogc 30 > 15.",
            },
            {
                "rule_id": "CS-MAX-COGC",
                "symbol_name": "f2",
                "line_number": 40,
                "message": "'f2' cogc 25 > 15.",
            },
        ],
    }
    r_sec = cs.evaluate_baseline_ratchet(sec_reg, base)
    assert not r_sec["ok"] and any(
        x["reason"] == "symbol_metric_regression" for x in r_sec["regressions"]
    )
    # Violation trading (cleaning f1 while introducing new violating f_new) is caught (R1-P2-03)
    trade = {
        **stg_rep,
        "violations": [
            {
                "rule_id": "CS-MAX-COGC",
                "symbol_name": "f2",
                "line_number": 40,
                "message": "'f2' cogc 16 > 15.",
            },
            {
                "rule_id": "CS-MAX-COGC",
                "symbol_name": "f_new",
                "line_number": 70,
                "message": "'f_new' cogc 20 > 15.",
            },
        ],
    }
    r_trade = cs.evaluate_baseline_ratchet(trade, base)
    assert not r_trade["ok"] and any(
        x["reason"] == "new_symbol_violation" for x in r_trade["regressions"]
    )


@pytest.mark.fast
def test_ratchet_malformed_baseline_fail_closed() -> None:
    rep = {
        "file_path": "scripts/mod.py",
        "lines": 100,
        "bytes": 2000,
        "max_cogc": 20,
        "max_cc": 10,
        "max_nesting": 3,
        "max_params": 4,
        "golfing_count": 0,
        "violations": [
            {
                "rule_id": "CS-MAX-COGC",
                "symbol_name": "f1",
                "line_number": 10,
                "message": "'f1' cogc 20 > 15.",
            }
        ],
    }
    for bad_base in (
        {"files": None},
        {"files": ["not-a-dict"]},
        {"files": {"scripts/mod.py": "not-a-dict"}},
        {"files": {"scripts/mod.py": {"violations": None, "max_cogc": "bad"}}},
        {"files": {"scripts/mod.py": {"violations": ["not-a-dict"], "max_cogc": True}}},
    ):
        res = cs.evaluate_baseline_ratchet(rep, bad_base)
        assert res["ok"] is False and len(res["regressions"]) >= 1


@pytest.mark.integration
def test_isolated_stdlib_import_smoke() -> None:
    scripts_dir = str(_LANE_ROOT / "scripts")
    code = (
        f"import sys; sys.path.insert(0, {scripts_dir!r}); "
        "import _internal.nk_common.code_shape as m; "
        "req = {'evaluate_file_shape','load_code_shape_policy','compute_cognitive_complexity',"
        "'compute_cyclomatic_complexity','compute_sloc_fmt','is_ast_declarative',"
        "'check_indent_golfing_shape','evaluate_baseline_ratchet','generate_baseline','main'}; "
        "assert req <= set(m.__all__); print('STDLIB_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", code],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert "STDLIB_OK" in proc.stdout
