# [ROLE]: Zero-Mock branch tests for catalog_ast_exports and pytest_lpt_planner.
"""Zero-Mock unit and branch tests for catalog_ast_exports and pytest_lpt_planner."""

from __future__ import annotations

import ast
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> None:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_scripts_path()

from _internal.nk_common import catalog_ast_exports as cae
from _internal.nk_common import pytest_lpt_planner as lpt


def test_iter_module_level_statements_blocks_and_type_checking() -> None:
    src = (
        "from typing import TYPE_CHECKING\n"
        "import typing\n"
        "if TYPE_CHECKING:\n"
        "    X = 1\n"
        "if typing.TYPE_CHECKING:\n"
        "    Y = 2\n"
        "if True:\n"
        "    A = 1\n"
        "else:\n"
        "    B = 2\n"
        "try:\n"
        "    C = 3\n"
        "except Exception:\n"
        "    D = 4\n"
        "finally:\n"
        "    E = 5\n"
        "with ctx():\n"
        "    F = 6\n"
    )
    stmts = cae._iter_module_level_statements(ast.parse(src))
    assigned = {
        t.id
        for s in stmts
        if isinstance(s, ast.Assign)
        for t in s.targets
        if isinstance(t, ast.Name)
    }
    assert assigned == {"A", "B", "C", "D", "E", "F"}


def test_extract_lazy_export_specs_and_groupings() -> None:
    src = (
        "_LAZY_EXPORT_MAP = {\n"
        "    'Alpha': '_internal.mod_a',\n"
        "    'Beta': '_internal.mod_a:OrigBeta',\n"
        "    'Gamma': '_internal.mod_b:',\n"
        "    'EmptyMod': ':OnlySym',\n"
        "    'BlankVal': '   ',\n"
        "    '  ': '_internal.ignored',\n"
        "    123: '_internal.non_str_key',\n"
        "    'PairOk': ('_internal.mod_b', 'OrigPair'),\n"
        "    'PairBlankSym': ['_internal.mod_b', '  '],\n"
        "    'PairBlankMod': ('  ', 'Orig'),\n"
        "    'PairBadLen': ('_internal.mod_b',),\n"
        "    'PairBadType': ('_internal.mod_b', 42),\n"
        "}\n"
        "if True:\n"
        "    _LAZY_EXPORT_MAP: dict[str, str] = {'Delta': '_internal.mod_c:D'}\n"
        "_LAZY_EXPORT_MAP = None\n"
    )
    tree = ast.parse(src)
    specs = cae.extract_lazy_export_specs(tree)
    assert specs == {
        "Alpha": ("_internal.mod_a", "Alpha"),
        "Beta": ("_internal.mod_a", "OrigBeta"),
        "Gamma": ("_internal.mod_b", "Gamma"),
        "PairOk": ("_internal.mod_b", "OrigPair"),
        "PairBlankSym": ("_internal.mod_b", "PairBlankSym"),
        "Delta": ("_internal.mod_c", "D"),
    }
    assert cae.extract_lazy_export_map(tree)["Beta"] == "_internal.mod_a"
    assert cae.group_lazy_exports_by_module(tree)["_internal.mod_a"] == {"Alpha", "OrigBeta"}
    assert ("OrigPair", "PairOk") in cae.group_lazy_export_pairs_by_module(tree)["_internal.mod_b"]


def test_resolve_dotted_module_file_valid_and_relative(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "scripts"
    pkg_dir = scripts_dir / "_internal" / "pkg"
    sub_dir = pkg_dir / "sub"
    sub_dir.mkdir(parents=True)
    init_f = pkg_dir / "__init__.py"
    init_f.write_text("", encoding="utf-8")
    mod_a = pkg_dir / "mod_a.py"
    mod_a.write_text("class A: pass\n", encoding="utf-8")
    leaf = sub_dir / "leaf.py"
    leaf.write_text("class L: pass\n", encoding="utf-8")
    roots = [scripts_dir]

    assert cae.resolve_dotted_module_file("_internal.pkg.mod_a", roots) == mod_a.resolve()
    assert cae.resolve_dotted_module_file("scripts._internal.pkg.mod_a", roots) == mod_a.resolve()
    assert cae.resolve_dotted_module_file("_internal.pkg", roots) == init_f.resolve()
    assert cae.resolve_dotted_module_file(".leaf", roots, cur_dir=sub_dir) == leaf.resolve()
    assert cae.resolve_dotted_module_file("..mod_a", roots, cur_dir=sub_dir) == mod_a.resolve()
    assert (
        cae.resolve_dotted_module_file("", roots, cur_dir=sub_dir, level=1, alias_name="leaf")
        == leaf.resolve()
    )


def test_resolve_dotted_module_file_invalid_returns_none(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "scripts"
    sub_dir = scripts_dir / "_internal" / "pkg" / "sub"
    sub_dir.mkdir(parents=True)
    roots = [scripts_dir]

    assert (
        cae.resolve_dotted_module_file("", roots, cur_dir=sub_dir, level=1, alias_name="*") is None
    )
    assert cae.resolve_dotted_module_file(".leaf", roots, cur_dir=None) is None
    assert cae.resolve_dotted_module_file(".leaf", roots, cur_dir=tmp_path) is None
    assert cae.resolve_dotted_module_file(".....too_high", roots, cur_dir=sub_dir) is None
    assert cae.resolve_dotted_module_file("", roots) is None
    assert cae.resolve_dotted_module_file("...", roots) is None
    assert cae.resolve_dotted_module_file("_internal.missing", roots) is None


def test_resolve_scripts_search_roots_overlay_order(tmp_path: Path) -> None:
    prod_scripts = tmp_path / "scripts"
    stg_scripts = tmp_path / ".staging" / "scripts"
    stg_other = tmp_path / ".staging" / "docs"
    outside = tmp_path / "external"
    for d in (prod_scripts / "_internal", stg_scripts / "_internal", stg_other, outside):
        d.mkdir(parents=True)

    assert cae.resolve_scripts_search_roots(prod_scripts / "_internal" / "x.py") == [
        stg_scripts,
        prod_scripts,
    ]
    assert cae.resolve_scripts_search_roots(stg_scripts / "_internal" / "x.py") == [
        stg_scripts,
        prod_scripts,
    ]
    assert cae.resolve_scripts_search_roots(stg_other / "note.py") == [stg_scripts, prod_scripts]
    assert cae.resolve_scripts_search_roots(outside / "standalone.py") == [outside]


def test_collect_exported_class_names_imports_star_lazy_and_cycles(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "scripts"
    pkg_dir = scripts_dir / "_internal" / "demo"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "base.py").write_text(
        "class BaseCls:\n    pass\nclass _PrivateCls:\n    pass\nclass ExtraCls:\n    pass\n",
        encoding="utf-8",
    )
    (pkg_dir / "broken.py").write_text("class Broken(:\n", encoding="utf-8")
    (pkg_dir / "cyc_a.py").write_text(
        "from _internal.demo.cyc_b import CycB\nclass CycA:\n    pass\n", encoding="utf-8"
    )
    (pkg_dir / "cyc_b.py").write_text(
        "from _internal.demo.cyc_a import CycA\nclass CycB:\n    pass\n", encoding="utf-8"
    )
    (pkg_dir / "rel_sub.py").write_text("class RelCls:\n    pass\n", encoding="utf-8")
    facade = pkg_dir / "facade.py"
    facade_src = (
        "from os import path\n"
        "from _internal.demo.base import *\n"
        "from _internal.demo.base import BaseCls as RenamedBase\n"
        "from _internal.demo.broken import Nope\n"
        "from _internal.demo.cyc_a import CycA\n"
        "from . import rel_sub\n"
        "_LAZY_EXPORT_MAP = {\n"
        "    'LazyRel': '.rel_sub:RelCls',\n"
        "    'LazyMissing': '_internal.demo.no_such:X',\n"
        "    'LazyExt': 'json:JSONDecoder',\n"
        "    'BaseCls': '_internal.demo.base:BaseCls',\n"
        "}\n"
        "class DirectCls:\n"
        "    pass\n"
    )
    facade.write_text(facade_src, encoding="utf-8")
    tree = ast.parse(facade_src)
    memo: dict[Path, set[str]] = {}

    first = cae.collect_exported_class_names(tree, facade, _memo=memo)
    expected = {"DirectCls", "BaseCls", "ExtraCls", "RenamedBase", "CycA", "LazyRel"}
    assert expected.issubset(set(first))
    assert "_PrivateCls" not in first
    assert "LazyExt" not in first
    assert set(cae.collect_exported_class_names(tree, facade, _memo=memo)) == set(first)
    assert set(cae.collect_exported_class_names(tree, facade)) == set(first)


@pytest.mark.parametrize(
    ("extra_args", "coverage", "expected"),
    [
        (["-m", "fast"], True, "cov"),
        (["-m", "not stress"], False, "t1_t2"),
        (["-m", "fast"], False, "fast"),
        (["-m", "not fast"], False, "full"),
        (["-m", "fast or integration"], False, "integration"),
        (["-m", "stress"], False, "stress"),
        ([], False, "full"),
    ],
)
def test_lpt_timing_profile_key(extra_args: list[str], coverage: bool, expected: str) -> None:
    assert lpt._timing_profile_key(extra_args, coverage=coverage) == expected


def test_lpt_temp_env_and_normalize_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    assert lpt._pick_temp_dir_env() == str(tmp_path)
    assert lpt._timings_cache_path() == tmp_path / "nk_diagnostics" / "pytest_shard_timings.json"
    norm = lpt._normalize_timing_entries(
        {"a": 12.9, "b": 0, "c": -5, "d": True, "e": False, "f": "nope"}
    )
    assert norm == {"a": 12, "b": 1, "c": 1}


def test_lpt_timing_store_fallbacks_and_corrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    assert lpt._read_timing_store() == {}
    cache_p = lpt._timings_cache_path()
    cache_p.parent.mkdir(parents=True, exist_ok=True)
    cache_p.write_text("{bad json", encoding="utf-8")
    assert lpt._read_timing_store() == {}
    cache_p.write_text("[1, 2, 3]", encoding="utf-8")
    assert lpt._read_timing_store() == {}

    store_data = {
        "repo1:fast": {"tests/test_a.py": 500},
        "repo1:fast:nodes": {"tests/test_a.py::test_one": 400},
        "cov": {"tests/test_b.py": 900},
        "tests/test_legacy.py": 300,
    }
    cache_p.write_text(json.dumps(store_data), encoding="utf-8")
    assert lpt._load_timing_weights("cov", repo_key="repo1") == {"tests/test_a.py": 500}
    assert lpt._load_timing_weights("cov", repo_key="other_repo") == {"tests/test_b.py": 900}
    assert lpt._load_timing_weights("cov", repo_key=None) == {"tests/test_b.py": 900}
    assert lpt._load_timing_weights("default", repo_key=None) == {"tests/test_legacy.py": 300}
    assert lpt._load_timing_weights("stress", repo_key="other_repo") == {}
    assert lpt._load_node_timings("cov", repo_key="repo1") == {"tests/test_a.py::test_one": 400}


def test_lpt_junit_classname_and_testcase_helpers() -> None:
    assert lpt._classname_to_rel_path("tests.sub.test_mod.TestCls") == "tests/sub/test_mod.py"
    assert lpt._classname_to_rel_path("pkg.test_mod") is None
    assert lpt._classname_to_rel_path("tests.helper") is None

    tc_cls = ET.Element(
        "testcase", {"classname": "tests.test_x.TestG", "name": "test_m[1]", "time": "0.5"}
    )
    assert lpt._node_id_from_testcase(tc_cls, "tests/test_x.py") == "tests/test_x.py::TestG"
    assert lpt._testcase_seconds(tc_cls) == 0.5

    tc_fn = ET.Element(
        "testcase", {"classname": "tests.test_x", "name": "test_fn[a]", "time": "bad"}
    )
    assert lpt._node_id_from_testcase(tc_fn, "tests/test_x.py") == "tests/test_x.py::test_fn"
    assert lpt._testcase_seconds(tc_fn) == 0.0

    tc_empty = ET.Element("testcase", {"classname": "tests.test_x", "name": "", "time": "-2"})
    assert lpt._node_id_from_testcase(tc_empty, "tests/test_x.py") == ""
    assert lpt._testcase_seconds(tc_empty) == 0.0


def test_lpt_extract_xml_validation(tmp_path: Path) -> None:
    xml_bad = tmp_path / "bad.xml"
    xml_bad.write_text("<not_closed", encoding="utf-8")
    xml_other = tmp_path / "other.xml"
    xml_other.write_text("<root/>", encoding="utf-8")
    xml_ent = tmp_path / "ent.xml"
    xml_ent.write_text("<!DOCTYPE x [<!ENTITY a 'b'>]><testsuite/>", encoding="utf-8")

    with pytest.raises(ValueError, match="ENTITY"):
        lpt._extract_suites_from_xml(xml_ent)
    assert lpt._extract_suites_from_xml(xml_bad) == []
    assert lpt._extract_suites_from_xml(xml_other) == []
    assert (
        lpt.merge_junit_xml_files([xml_bad, tmp_path / "missing.xml"], tmp_path / "m.xml", 1.0)
        is None
    )


def test_lpt_merge_junit_and_save_timings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    xml1 = tmp_path / "w1.xml"
    xml1.write_text(
        '<testsuite tests="2" failures="bad" errors="0" skipped="1">'
        '<testcase classname="tests.test_alpha" name="test_one[p]" time="1.2"/>'
        '<testcase classname="tests.test_alpha.TestGrp" name="test_two" time="0.8"/>'
        "</testsuite>",
        encoding="utf-8",
    )
    xml2 = tmp_path / "w2.xml"
    xml2.write_text(
        '<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="tests.test_beta" name="test_b" time="0.4"/>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    cache_p = lpt._timings_cache_path()
    cache_p.parent.mkdir(parents=True, exist_ok=True)
    cache_p.write_text(
        json.dumps(
            {
                "tests/stale.py": 100,
                "nk_sandbox_1:fast": {"tests/x.py": 10},
                "prodrepo:fast": {"tests/dead.py": 99, "tests/test_alpha.py": 10},
                "prodrepo:fast:nodes": {"tests/dead.py::test_d": 50},
            }
        ),
        encoding="utf-8",
    )
    dest = tmp_path / "out" / "merged.xml"
    merged = lpt.merge_junit_xml_files(
        [xml1, xml2],
        dest,
        2.5,
        record_timings=True,
        profile="fast",
        repo_key="prodrepo",
        active_files=["tests/test_alpha.py", "tests/test_beta.py"],
    )
    assert merged == dest
    saved = json.loads(cache_p.read_text(encoding="utf-8"))
    assert "tests/stale.py" not in saved
    assert "nk_sandbox_1:fast" not in saved
    assert saved["prodrepo:fast"] == {"tests/test_alpha.py": 2000, "tests/test_beta.py": 400}
    assert saved["prodrepo:fast:nodes"]["tests/test_alpha.py::test_one"] == 1200
    lpt._save_timing_weights(lpt._extract_suites_from_xml(xml1), "fast", repo_key="nk_sandbox_9")
    assert "nk_sandbox_9:fast" not in json.loads(cache_p.read_text(encoding="utf-8"))


def test_lpt_partition_files_cold_and_ast_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_big_integration.py").write_text("def test_h1(): pass\n", encoding="utf-8")
    (tests_dir / "test_small_fast.py").write_text("def test_s1(): pass\n", encoding="utf-8")
    broken_f = tests_dir / "test_broken_stress.py"
    broken_f.write_text("def test_bad(:\n", encoding="utf-8")

    assert lpt.partition_files_lpt([], tmp_path, 2) == []
    assert lpt.partition_targets_lpt([], tmp_path, 2) == []
    assert lpt._file_weight(tmp_path, "tests/missing.py") == 1
    assert lpt._extract_top_level_test_nodes(broken_f) == []
    assert lpt._extract_top_level_test_nodes(tmp_path / "missing.py") == []

    cold = lpt.partition_files_lpt(
        ["tests/test_big_integration.py", "tests/test_small_fast.py"],
        tmp_path,
        2,
        profile="fast",
        repo_key="r_cold",
    )
    assert len(cold) == 2
    assert lpt.strip_junitxml_args(
        ["-q", "--junitxml=a.xml", "--junitxml", "b.xml", "-k", "x"]
    ) == [
        "-q",
        "-k",
        "x",
    ]


def test_lpt_partition_targets_warm_expansion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_big_integration.py").write_text(
        "def test_h1(): pass\ndef test_h2(): pass\nclass TestH3:\n    def test_m(self): pass\n",
        encoding="utf-8",
    )
    (tests_dir / "test_many_fast.py").write_text(
        "".join(f"def test_case_{i}(): pass\n" for i in range(8)), encoding="utf-8"
    )
    (tests_dir / "test_small_fast.py").write_text("def test_s1(): pass\n", encoding="utf-8")
    (tests_dir / "test_broken_stress.py").write_text("def test_bad(:\n", encoding="utf-8")
    measured = {f"tests/test_m{i}.py": 4400 for i in range(8)}
    measured["tests/test_many_fast.py"] = 18000
    measured["tests/test_small_fast.py"] = 500
    for i in range(8):
        (tests_dir / f"test_m{i}.py").write_text("def test_ok(): pass\n", encoding="utf-8")

    cache_p = lpt._timings_cache_path()
    cache_p.parent.mkdir(parents=True, exist_ok=True)
    cache_p.write_text(
        json.dumps(
            {
                "r_warm:fast": measured,
                "r_warm:fast:nodes": {
                    "tests/test_many_fast.py::test_case_0": 6000,
                    "tests/test_many_fast.py::test_case_1": 5000,
                },
            }
        ),
        encoding="utf-8",
    )
    all_files = [*measured.keys(), "tests/test_big_integration.py", "tests/test_broken_stress.py"]
    shards = lpt.partition_targets_lpt(all_files, tmp_path, 3, profile="fast", repo_key="r_warm")
    flat = [t for shard in shards for t in shard]
    assert any(t.startswith("tests/test_many_fast.py::test_case_") for t in flat)
    assert any(t.startswith("tests/test_big_integration.py::") for t in flat)
    assert "tests/test_broken_stress.py" in flat


def test_lpt_heavy_scale_and_node_pack_helpers(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_big_integration.py").write_text("x = 1\n" * 100, encoding="utf-8")
    measured = {f"tests/test_m{i}.py": 4400 for i in range(8)}
    all_files = [*measured.keys(), "tests/test_big_integration.py", "tests/test_broken_stress.py"]

    assert lpt._estimate_heavy_scale(all_files, measured) > 1.0
    assert (
        lpt._effective_lpt_weight(
            tmp_path, "tests/test_broken_stress.py", measured, heavy_scale=2.0
        )
        == 20000
    )
    assert (
        lpt._effective_lpt_weight(
            tmp_path, "tests/test_big_integration.py", measured, heavy_scale=2.0
        )
        >= 12000
    )
    assert lpt._expand_partition_item(
        "tests/test_many_fast.py", 20000, tmp_path, 1, 5000, True
    ) == [(20000, ["tests/test_many_fast.py"])]
    rr = lpt._pack_nodes_lpt(
        "tests/test_many_fast.py", ["test_a", "test_b", "test_c"], 9000, 2, None
    )
    assert len(rr) == 2
