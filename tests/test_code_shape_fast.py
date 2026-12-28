# [ROLE] Fast zero-mock unit and CLI tests for NK-CodeShape-v3.1 AST engine.
"""Zero-mock verification suite for scripts/_internal/nk_common/code_shape.py."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_LANE_ROOT = Path(__file__).resolve().parent.parent
_PARTS_LOW = [part.lower() for part in _LANE_ROOT.parts]
_HUB_ROOT = (
    Path(*_LANE_ROOT.parts[: _PARTS_LOW.index(".staging")])
    if ".staging" in _PARTS_LOW
    else _LANE_ROOT
)
if str(_HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_HUB_ROOT / "scripts"))
if _LANE_ROOT != _HUB_ROOT:
    from _internal.nk_common import init_nk_facade

    init_nk_facade(str(_LANE_ROOT / "scripts" / "code_shape_overlay.py"))

from _internal.nk_common import code_shape as cs
from _internal.nk_common import code_shape_metrics as csm

_POLICY_PATH = _HUB_ROOT / "nk_genome" / "configs" / "code_shape_policy.json"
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
    lane_file = tmp_path / ".staging/lanes/demo/scripts/_internal/nk_common/code_shape.py"
    hub_r, ln_r = cs._root_and_lane(lane_file)
    assert hub_r == tmp_path.resolve()
    assert ln_r == (tmp_path / ".staging" / "lanes" / "demo").resolve()
    flat_stg = tmp_path / ".staging" / "scripts" / "code_shape.py"
    assert cs._root_and_lane(flat_stg) == (tmp_path.resolve(), None)
    tools_file = tmp_path / "tools" / "nk_code_shape.py"
    assert cs._root_and_lane(tools_file) == (tmp_path.resolve(), None)
    misc_file = tmp_path / "custom" / "checker.py"
    assert cs._root_and_lane(misc_file) == ((tmp_path / "custom").resolve(), None)


@pytest.mark.fast
def test_policy_loader_defaults_explicit_and_overrides(tmp_path: Path) -> None:
    if _POLICY_PATH.is_file():
        pol = cs.load_code_shape_policy(policy_path=_POLICY_PATH)
        cp = pol["profiles"]["control-plane"]
        assert pol["schema_version"] == "nk-code-shape-v4.0" and pol["policy_fallback"] is False
        assert cp["max_cogc"]["value"] == 15 and cp["max_cogc"]["provenance"] == "OFFICIAL"
        assert cp["max_formatted_lines"]["value"] == 750
        decl = pol["profiles"]["app-repo-fullstack"]["roles"]["declarative"]
        assert decl["ast_verified"]["value"] is True

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    bad_pol = cs.load_code_shape_policy(policy_path=bad_json)
    assert bad_pol["schema_version"] == "nk-code-shape-v4.0" and bad_pol["policy_fallback"] is True

    arr_json = tmp_path / "arr.json"
    arr_json.write_text("[1, 2, 3]", encoding="utf-8")
    assert cs.load_code_shape_policy(policy_path=arr_json) == cs.DEFAULT_POLICY

    stg = tmp_path / ".staging/nk_genome/configs/code_shape_policy.json"
    stg.parent.mkdir(parents=True)
    ovr = {"profiles": {"control-plane": {"max_cogc": {"value": 12, "provenance": "LOCAL"}}}}
    stg.write_text(json.dumps(ovr), encoding="utf-8")
    merged = cs.load_code_shape_policy(workspace_root=tmp_path)
    assert merged["profiles"]["control-plane"]["max_cogc"]["value"] == 12
    assert merged["profiles"]["control-plane"]["max_file_bytes"]["value"] == 42000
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
    router_src = "import os\n" + "\n".join(f"x_{i} = os.listdir('.')" for i in range(820)) + "\n"
    r_rep = cs.evaluate_file_shape("src/api/routes.py", router_src, profile="app-repo")
    assert r_rep["role"] == "router" and r_rep["profile"] == "app-repo-fullstack" and r_rep["ok"]
    assert any(w["rule_id"] == "CS-SLOC-SOFT" for w in r_rep["warnings"])
    r = {"router": {"max_formatted_lines": {"value": 450}}}
    hp = {
        "profiles": {"app-repo-fullstack": {"hard_file_cap_enforced": {"value": True}, "roles": r}}
    }
    hr = cs.evaluate_file_shape("src/api/routes.py", router_src, policy=hp, profile="app-repo")
    assert any(v["rule_id"] == "CS-MAX-LINES" for v in hr["violations"])
    dr = cs.evaluate_file_shape(
        "src/domain/repo.py", "import os\nX = os.listdir('.')\n", profile="app-repo"
    )
    assert dr["role"] == "repo_domain" and dr["ok"] is True
    t420 = "\n".join(f"x_{i} = {i}" for i in range(420)) + "\n"
    tr = cs.evaluate_file_shape("tests/test_sample.py", t420, profile="app-repo")
    assert tr["role"] == "test" and any(w["rule_id"] == "CS-LINES-WARN" for w in tr["warnings"])


@pytest.mark.fast
def test_baseline_ratchet_and_cli_modes(tmp_path: Path) -> None:
    for sub in ("scripts/.venv", "nk_genome", "tests"):
        (tmp_path / sub).mkdir(parents=True)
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


def _cogc_viol(sym: str, ln: int, val: int) -> dict[str, object]:
    return {
        "rule_id": "CS-MAX-COGC",
        "symbol_name": sym,
        "line_number": ln,
        "message": f"'{sym}' cogc {val} > 15.",
    }


def _base_metrics(max_cogc: int) -> dict[str, object]:
    return {
        "lines": 100,
        "bytes": 2000,
        "max_cogc": max_cogc,
        "max_cc": 10,
        "max_nesting": 3,
        "max_params": 4,
        "golfing_count": 0,
    }


@pytest.mark.fast
def test_ratchet_staging_prefix_and_per_symbol_anti_trading() -> None:
    m0 = _base_metrics(30)
    v1, v2 = _cogc_viol("f1", 10, 30), _cogc_viol("f2", 40, 16)
    base = {
        "schema_version": "nk-code-shape-v3.1",
        "profile": "control-plane",
        "files": {"scripts/mod.py": {**m0, "violations": [v1, v2]}},
    }
    stg_rep = {"file_path": ".staging/lanes/w0/scripts/mod.py", **m0, "violations": [v1, v2]}
    assert cs.evaluate_baseline_ratchet(stg_rep, base)["ok"] is True
    r_sec = cs.evaluate_baseline_ratchet(
        {**stg_rep, "violations": [v1, _cogc_viol("f2", 40, 25)]}, base
    )
    assert not r_sec["ok"] and any(
        x["reason"] == "symbol_metric_regression" for x in r_sec["regressions"]
    )
    r_trade = cs.evaluate_baseline_ratchet(
        {**stg_rep, "violations": [v2, _cogc_viol("f_new", 70, 20)]}, base
    )
    assert not r_trade["ok"] and any(
        x["reason"] == "new_symbol_violation" for x in r_trade["regressions"]
    )


@pytest.mark.fast
def test_ratchet_metric_regression_zero_vs_single_violation() -> None:
    cogc_v = [_cogc_viol("f1", 10, 18)]
    base_cogc = {"files": {"scripts/mod.py": {"lines": 100, "max_cogc": 18, "violations": cogc_v}}}
    rep_cogc = {"file_path": "scripts/mod.py", "lines": 120, "max_cogc": 18, "violations": cogc_v}
    res_ok = cs.evaluate_baseline_ratchet(rep_cogc, base_cogc)
    assert res_ok["ok"] is True and res_ok["regressions"] == []

    line_v = [{"rule_id": "CS-MAX-LINES", "line_number": 751, "message": "760 > 750."}]
    base_line = {"files": {"scripts/big.py": {"lines": 760, "violations": line_v}}}
    rep_line = {"file_path": "scripts/big.py", "lines": 765, "violations": line_v}
    res_fail = cs.evaluate_baseline_ratchet(rep_line, base_line)
    assert res_fail["ok"] is False and any(
        r["reason"] == "metric_regression" and r["rule_id"] == "CS-MAX-LINES"
        for r in res_fail["regressions"]
    )


@pytest.mark.fast
def test_ratchet_malformed_baseline_fail_closed() -> None:
    v20 = [_cogc_viol("f1", 10, 20)]
    rep = {"file_path": "scripts/mod.py", **_base_metrics(20), "violations": v20}
    for bad_base in (
        {"files": None},
        {"files": ["not-a-dict"]},
        {"files": {"scripts/mod.py": "not-a-dict"}},
        {"files": {"scripts/mod.py": {"violations": None, "max_cogc": "bad"}}},
        {"files": {"scripts/mod.py": {"violations": ["not-a-dict"], "max_cogc": True}}},
    ):
        res = cs.evaluate_baseline_ratchet(rep, bad_base)
        assert res["ok"] is False and len(res["regressions"]) >= 1


@pytest.mark.fast
def test_resolve_scan_dirs_and_deduplication(tmp_path: Path) -> None:
    assert cs._resolve_scan_dirs(tmp_path, "control-plane") == ("scripts", "tests")
    exp_app = ("src_app", "src", "app", "backend", "tests")
    assert cs._resolve_scan_dirs(tmp_path, "app-repo") == exp_app

    for bad_val in (None, 123, "", "/abs/path", "C:/drive", "../escape", "a\x00b", "missing_dir"):
        assert cs._valid_rel_dir(tmp_path, bad_val) is None

    (tmp_path / "backend" / "src").mkdir(parents=True)
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    (tmp_path / "backend" / "src" / "service.py").write_text(_CLEAN_HDR + "x = 1\n", "utf-8")
    (tmp_path / "backend" / "tests" / "test_svc.py").write_text("def test_s():\n    assert 1\n")
    (tmp_path / "nk_project.json").write_text(
        json.dumps({"backend_dir": "backend/src"}), encoding="utf-8"
    )
    dirs = cs._resolve_scan_dirs(tmp_path, "app-repo")
    assert dirs == ("backend/src", "backend", "backend/tests")
    assert cs._valid_rel_dir(tmp_path, "backend/src/") == "backend/src"
    reports = cs._iter_repo(tmp_path, dirs, cs.DEFAULT_POLICY, "app-repo")
    assert sorted(r["file_path"] for r in reports) == [
        "backend/src/service.py",
        "backend/tests/test_svc.py",
    ]
    base_app = cs.generate_baseline(tmp_path, profile="app-repo", scan_dirs=dirs, include_all=True)
    assert list(base_app["files"]) == ["backend/src/service.py", "backend/tests/test_svc.py"]


@pytest.mark.fast
def test_ratchet_new_file_preserves_symbol_and_line_numbers() -> None:
    src = (
        _CLEAN_HDR
        + "def fn_alpha(a, b, c, d, e, f, g, h, i):\n    return a\n\n"
        + "def fn_beta(a, b, c, d, e, f, g, h, i):\n    return b\n"
    )
    rep = cs.evaluate_file_shape("scripts/new_multi.py", src)
    rat = cs.evaluate_baseline_ratchet(rep, {"files": {}})
    assert rat["ok"] is False and len(rat["regressions"]) == 2
    assert {r["reason"] for r in rat["regressions"]} == {"new_file_violation"}
    locs = {(r["symbol_name"], r["line_number"]) for r in rat["regressions"]}
    assert locs == {("fn_alpha", 6), ("fn_beta", 9)}


@pytest.mark.fast
def test_reparse_guard_skips_policy_and_json_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pol_p = tmp_path / "nk_genome" / "configs" / "code_shape_policy.json"
    pol_p.parent.mkdir(parents=True)
    custom = {"profiles": {"control-plane": {"max_cogc": {"value": 11, "provenance": "LOCAL"}}}}
    pol_p.write_text(json.dumps(custom), encoding="utf-8")
    assert cs._is_reparse(pol_p) is False and cs._is_reparse(tmp_path / "missing.json") is False
    assert cs._read_json(pol_p, tmp_path) == custom

    monkeypatch.setattr(cs.os, "lstat", lambda _p: SimpleNamespace(st_file_attributes=0x400))
    assert cs._is_reparse(pol_p) is True
    monkeypatch.undo()

    monkeypatch.setattr(cs, "_is_reparse", lambda p: p == pol_p)
    assert cs._read_json(pol_p) is None and cs._read_json(pol_p, tmp_path) is None
    assert cs.load_code_shape_policy(policy_path=pol_p) == cs.DEFAULT_POLICY
    assert cs.load_code_shape_policy(workspace_root=tmp_path) == cs.DEFAULT_POLICY

    monkeypatch.setattr(cs, "_is_reparse", lambda p: p == pol_p.parent.parent)
    assert cs._has_reparse(pol_p, tmp_path) is True and cs._read_json(pol_p, tmp_path) is None
    monkeypatch.setattr(cs, "_is_reparse", lambda p: p == pol_p.parent)
    assert cs._read_json(pol_p) is None
    monkeypatch.setattr(cs, "_is_reparse", lambda p: p == tmp_path)
    assert cs._has_reparse(pol_p, tmp_path) is True


def _create_dir_reparse(link_path: Path, target_dir: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
        return
    link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_dir_reparse(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


def _run_isolated_tool(tool: str, *cli_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", tool, *cli_args],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )


@pytest.mark.fast
def test_project_defaults_autodiscover_and_fail_closed(tmp_path: Path) -> None:
    hub_dir = tmp_path / "hub_default"
    (hub_dir / "scripts").mkdir(parents=True)
    (hub_dir / "tests").mkdir()
    (hub_dir / "scripts" / "ok.py").write_text(_CLEAN_HDR + "x = 1\n", encoding="utf-8")
    (hub_dir / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1\n", "utf-8")
    def_bp = hub_dir / "nk_tracking" / "arch_baseline.json"
    assert cs._resolve_project_defaults(hub_dir, None, None) == ("generic", def_bp)
    (hub_dir / "nk_genome").mkdir()
    assert cs._resolve_project_defaults(hub_dir, None, None) == ("control-plane", def_bp)
    assert cs.main(["--check", "--root", str(hub_dir)]) == 0

    app_dir, outside = tmp_path / "app_bad_cfg", tmp_path / "outside_dir"
    (app_dir / "nk_tracking").mkdir(parents=True)
    outside.mkdir()
    fallback_bp = app_dir / "nk_tracking" / "arch_baseline.json"
    fallback_bp.write_text('{"files": {}}', encoding="utf-8")
    (outside / "escape.json").write_text('{"files": {}}', encoding="utf-8")
    exp_fb = ("control-plane", fallback_bp)
    reparse_dir, root_link = app_dir / "nk_tracking" / "link_dir", tmp_path / "root_link"
    _create_dir_reparse(reparse_dir, outside)
    _create_dir_reparse(root_link, app_dir)
    try:
        v_root = csm.validate_safe_rel_path(
            root_link, "nk_tracking/arch_baseline.json", cs._has_reparse
        )
        assert v_root is None
        bad_a = (None, 123, "", "../outside_dir/escape.json", "/etc/passwd", "C:/abs.json")
        bad_b = ("a\x00b", "./nk_tracking/arch_baseline.json", "nk_tracking/", "nk_tracking")
        bad_c = ("nk_tracking/missing.json", "nk_tracking/link_dir/escape.json")
        for bad_base in (*bad_a, *bad_b, *bad_c):
            cfg = {"schema_version": 1, "code_shape": {"profile": "bogus", "baseline": bad_base}}
            (app_dir / "nk_project.json").write_text(json.dumps(cfg), encoding="utf-8")
            assert cs._resolve_project_defaults(app_dir, None, None) == exp_fb
    finally:
        _remove_dir_reparse(reparse_dir)
        _remove_dir_reparse(root_link)

    def _raise_os(_path: Path, _root: Path) -> bool:
        raise OSError("lstat blocked")

    assert csm.validate_safe_rel_path(app_dir, "nk_tracking/arch_baseline.json", _raise_os) is None
    bad_cfg = '{"schema_version": 1, "code_shape": ["not-dict"]}'
    (app_dir / "nk_project.json").write_text(bad_cfg, encoding="utf-8")
    assert cs._resolve_project_defaults(app_dir, None, None) == exp_fb
    esc, full = outside / "escape.json", "app-repo-fullstack"
    assert cs._resolve_project_defaults(app_dir, "app-repo", str(esc)) == (full, esc)


def _stage_standalone_app(tmp_path: Path) -> tuple[str, Path, Path]:
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    src_cs, src_metrics = Path(cs.__file__).resolve(), Path(csm.__file__).resolve()
    assert len(src_cs.read_text(encoding="utf-8").splitlines()) < 500
    assert len(src_metrics.read_text(encoding="utf-8").splitlines()) < 500
    (tools_dir / "nk_code_shape.py").write_bytes(src_cs.read_bytes())
    (tools_dir / "nk_code_shape_metrics.py").write_bytes(src_metrics.read_bytes())
    (tmp_path / "services" / "api").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    cs_meta = {"profile": "app-repo", "baseline": "nk_tracking/code_shape_baseline.json"}
    (tmp_path / "nk_project.json").write_text(
        json.dumps({"backend_dir": "services/api", "code_shape": cs_meta}), encoding="utf-8"
    )
    api_py = tmp_path / "services" / "api" / "handler.py"
    api_py.write_text(_CLEAN_HDR + "a = 1; b = 2\n", encoding="utf-8")
    test_py = tmp_path / "tests" / "test_handler.py"
    test_py.write_text("def test_ok():\n    assert 1\n", encoding="utf-8")
    return str(tools_dir / "nk_code_shape.py"), api_py, test_py


@pytest.mark.integration
def test_standalone_tools_mirror_isolated_cli(tmp_path: Path) -> None:
    tool, api_py, _test_py = _stage_standalone_app(tmp_path)
    base_path = tmp_path / "nk_tracking" / "code_shape_baseline.json"
    gen = _run_isolated_tool(tool, "--generate-baseline", "--output", str(base_path))
    gen_prof = json.loads(base_path.read_text("utf-8"))["profile"]
    assert (gen.returncode, gen_prof) == (0, "app-repo-fullstack")
    chk = _run_isolated_tool(tool, "--check")
    chk_data = json.loads(chk.stdout)
    assert (chk.returncode, chk_data["ok"], chk_data["checked_files"]) == (0, True, 2)
    assert chk_data["grandfathered_files"] == ["services/api/handler.py"]
    api_py.write_text(_CLEAN_HDR + "a = 1; b = 2\nc = 3; d = 4\n", encoding="utf-8")
    bad_chk = _run_isolated_tool(tool, "--check")
    assert (bad_chk.returncode, json.loads(bad_chk.stdout)["ok"]) == (1, False)


@pytest.mark.integration
def test_standalone_tools_cli_overrides_and_single_file(tmp_path: Path) -> None:
    tool, _api_py, test_py = _stage_standalone_app(tmp_path)
    bp = tmp_path / "nk_tracking/code_shape_baseline.json"
    assert _run_isolated_tool(tool, "--generate-baseline", "--output", str(bp)).returncode == 0
    empty_bp = tmp_path / "nk_tracking/arch_baseline.json"
    empty_bp.write_text('{"files": {}}', encoding="utf-8")
    ovr_base = _run_isolated_tool(tool, "--check", "--baseline", str(empty_bp))
    assert (ovr_base.returncode, json.loads(ovr_base.stdout)["ok"]) == (1, False)
    ovr_prof = _run_isolated_tool(tool, "--check", "--profile", "control-plane")
    assert (ovr_prof.returncode, json.loads(ovr_prof.stdout)["checked_files"]) == (0, 1)
    sf_auto = _run_isolated_tool(tool, "--single-file", str(test_py))
    assert (sf_auto.returncode, json.loads(sf_auto.stdout)["profile"]) == (0, "app-repo-fullstack")
    sf_ovr = _run_isolated_tool(tool, "--single-file", str(test_py), "--profile", "control-plane")
    assert (sf_ovr.returncode, json.loads(sf_ovr.stdout)["profile"]) == (0, "control-plane")
    empty_bp.write_text(bp.read_text("utf-8"), encoding="utf-8")
    bp.write_text("{corrupt", encoding="utf-8")
    assert _run_isolated_tool(tool, "--check").returncode == 1


@pytest.mark.integration
def test_isolated_stdlib_import_smoke() -> None:
    scripts_dir, hub_scripts = str(_LANE_ROOT / "scripts"), str(Path(csm.__file__).parents[2])
    code = (
        f"import sys; sys.path[:0] = [{scripts_dir!r}, {hub_scripts!r}]; "
        "import _internal.nk_common.code_shape as m; assert 'pydantic' not in sys.modules; "
        "req = {'evaluate_file_shape','load_code_shape_policy','compute_cognitive_complexity',"
        "'compute_cyclomatic_complexity','compute_sloc_fmt','is_ast_declarative',"
        "'check_indent_golfing_shape','evaluate_baseline_ratchet','generate_baseline','main'}; "
        "assert req <= set(m.__all__); print('STDLIB_OK')"
    )
    cmd = [sys.executable, "-I", "-S", "-B", "-u", "-c", code]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15)
    assert proc.returncode == 0 and "STDLIB_OK" in proc.stdout
