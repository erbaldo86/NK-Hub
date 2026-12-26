# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for frontend_diff_scanner and quality_diff_metrics."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.ast_guard_validator.frontend_diff_scanner import (
    _collect_frontend_diff_violations,
    _resolve_frontend_pre_code,
    _strip_comments_preserve_lines,
    _try_consume_regex_literal,
    _walk_fe_files,
    collect_overlay_frontend_files,
    scan_frontend_code,
    scan_frontend_directory,
)
from _internal.ast_guard_validator.quality_diff_metrics import (
    _check_added_function,
    _check_modified_function,
    _compile_segment_glob,
    _iter_top_level_import_from,
    _parse_diff_trees_or_error,
    check_allowed_files,
    compute_cyclomatic_complexity,
    compute_file_delta_cc,
    extract_function_metrics,
    find_silent_except_handlers,
)

pytestmark = pytest.mark.fast


def test_frontend_lexer_comments_strings_and_regex() -> None:
    js_src = (
        "const s1 = 'a\\'b//not_comment';\n"
        'const s2 = "/*not_block*/";\n'
        "const s3 = `tpl`;\n"
        "/* multi\nline */\n"
        "const n = 42.5;\n"
        "const r1 = return /[a-z\\/]+/gi;\n"
        "const div = (a + b) / 2;\n"
        "// trailing line comment"
    )
    cleaned = _strip_comments_preserve_lines(js_src, is_css=False)
    assert "not_comment" in cleaned
    assert "/*not_block*/" in cleaned
    assert "trailing line comment" not in cleaned
    assert "/[a-z\\/]+/gi" in cleaned
    assert cleaned.count("\n") == js_src.count("\n")

    assert _try_consume_regex_literal("/abc\n/", 0) is None
    assert _try_consume_regex_literal("/abc\\\n/", 0) is None
    assert _try_consume_regex_literal("/unterminated", 0) is None
    assert _try_consume_regex_literal("/[a/b]/g", 0) == ("/[a/b]/g", 8)


def test_frontend_scan_js_ts_css_and_differential() -> None:
    assert scan_frontend_code("x = 1", "notes.txt") == []
    ts_code = (
        "// @ts-ignore\n"
        "el.innerHTML = data;\n"
        "const f = new Function('return 1');\n"
        "const v = x as any;\n"
        "const color = '#ff00aa';\n"
        "/* trailing */"
    )
    ts_viols = scan_frontend_code(ts_code, "app/page.tsx")
    ts_ids = {v.rule_id for v in ts_viols}
    assert "FE-TS-BYPASS" in ts_ids
    assert "FE-XSS-SINK" in ts_ids
    assert "FE-DYNAMIC-EXEC" in ts_ids
    assert "FE-INLINE-HEX" in ts_ids

    css_code = (
        ":root { --brand: #112233; }\n"
        ".bad { background: url('javascript:alert(1)'); color: #abcdef; }\n"
    )
    css_viols = scan_frontend_code(css_code, "app/style.css")
    assert {v.rule_id for v in css_viols} == {"FE-CSS-UNSAFE-URL", "FE-INLINE-HEX"}

    pre_ts = "const keep = x as any;\nconst old = 1;\n"
    post_ts = "const keep = x as any;\nconst repl = y as any;\nconst ins = '#123456';\n"
    assert scan_frontend_code(pre_ts, "a.ts", pre_code=pre_ts) == []
    assert len(scan_frontend_code(post_ts, "a.ts", pre_code="")) >= 2
    diff_v = scan_frontend_code(post_ts, "a.ts", pre_code=pre_ts)
    assert {v.rule_id for v in diff_v} == {"FE-TS-BYPASS", "FE-INLINE-HEX"}


def test_frontend_directory_and_overlay_collection(tmp_path: Path) -> None:
    prod = tmp_path / "repo"
    stage = prod / ".staging"
    (prod / "web").mkdir(parents=True)
    (prod / "node_modules" / "pkg").mkdir(parents=True)
    (stage / "web").mkdir(parents=True)
    (stage / "lanes" / "lane1" / "web").mkdir(parents=True)

    prod_f = prod / "web" / "app.ts"
    prod_f.write_text("const a = 1 as any;\n", encoding="utf-8")
    del_f = prod / "web" / "deleted.ts"
    del_f.write_text("const d = 1 as any;\n", encoding="utf-8")
    (prod / "node_modules" / "pkg" / "vend.ts").write_text("eval('x');\n", encoding="utf-8")
    stg_f = stage / "web" / "app.ts"
    stg_f.write_text("const a = 1 as any;\nconst b = '#123456';\n", encoding="utf-8")
    (stage / "lanes" / "lane1" / "web" / "ign.ts").write_text("eval('x');\n", encoding="utf-8")

    assert scan_frontend_directory(tmp_path / "missing") == []
    assert scan_frontend_directory(prod / "node_modules" / "pkg") == []
    assert len(scan_frontend_directory(stg_f, pre_root=prod / "web")) == 1
    assert _resolve_frontend_pre_code(stg_f, stage, None) == "const a = 1 as any;\n"
    assert _resolve_frontend_pre_code(prod_f, prod, None) is None
    assert _walk_fe_files(tmp_path / "absent", {".ts"}, set()) == []
    assert _walk_fe_files(prod_f, {".css"}, set()) == []

    ov_files = collect_overlay_frontend_files(
        [prod / "web", stage / "web", tmp_path / "outside.ts"],
        prod,
        stage,
        {"web/deleted.ts"},
        [".ts"],
        ["node_modules"],
    )
    assert ov_files == [stg_f]
    ov_viols = _collect_frontend_diff_violations([prod / "web"], (prod, stage, {"web/deleted.ts"}))
    assert [v.rule_id for v in ov_viols] == ["FE-INLINE-HEX"]
    no_ov = _collect_frontend_diff_violations([prod / "web"], None)
    assert len(no_ov) >= 2


def test_quality_diff_imports_silent_except_and_cc() -> None:
    imp_src = (
        "import typing\n"
        "if TYPE_CHECKING:\n"
        "    from pkg import type_only\n"
        "else:\n"
        "    from pkg import runtime_else\n"
        "if not typing.TYPE_CHECKING:\n"
        "    from pkg import runtime_not_tc\n"
        "try:\n"
        "    from pkg import runtime_try\n"
        "except ImportError:\n"
        "    from pkg import runtime_except\n"
    )
    imps = _iter_top_level_import_from(ast.parse(imp_src))
    names = [n.names[0].name for n in imps]
    assert "type_only" not in names
    assert "runtime_else" in names
    assert "runtime_not_tc" in names
    assert "runtime_except" in names

    fn_src = (
        "def sample(xs, flag):\n"
        "    try:\n"
        "        res = [x for x in xs if x > 0]\n"
        "    except (ValueError, Exception):\n"
        "        ...\n"
        "    try:\n"
        "        ok = flag and bool(res)\n"
        "    except:\n"
        "        'doc_noop'\n"
        "        pass\n"
        "    try:\n"
        "        k = 1\n"
        "    except Exception:\n"
        "        k = 2\n"
        "    match k:\n"
        "        case 1:\n"
        "            return 1\n"
        "        case _:\n"
        "            return 0\n"
        "    def inner():\n"
        "        try:\n"
        "            pass\n"
        "        except:\n"
        "            pass\n"
    )
    fn_node = ast.parse(fn_src).body[0]
    silent = find_silent_except_handlers(fn_node)
    assert len(silent) == 2
    assert compute_cyclomatic_complexity(fn_node) == 8


def test_quality_diff_extract_metrics_regressions_and_added() -> None:
    cls_src = (
        "class Box:\n"
        "    @property\n"
        "    def val(self):\n"
        "        return 1\n"
        "    @val.setter\n"
        "    def val(self, v):\n"
        "        self._v = v\n"
        "def dup():\n    return 1\n"
        "def dup():\n    return 2\n"
    )
    metrics = extract_function_metrics(ast.parse(cls_src))
    assert "Box.val" in metrics
    assert "Box.val[setter]" in metrics
    assert any(k.startswith("dup@") for k in metrics)

    pre_m = {
        "cc": 9,
        "nesting": 1,
        "silent_except_lines": [5],
        "test_assert_issues": [],
        "lineno": 1,
        "body_dump": "pre",
    }
    post_m = {
        "cc": 13,
        "nesting": 3,
        "silent_except_lines": [5, 10],
        "test_assert_issues": [("QD-TAUTOLOGICAL-ASSERT", 12, "taut")],
        "lineno": 1,
        "body_dump": "post",
    }
    assert _check_modified_function("fn", pre_m, pre_m, "a.py") == []
    mod_v = _check_modified_function("test_fn", pre_m, post_m, "tests/test_a.py")
    assert {v.rule_id for v in mod_v} == {
        "QD-CC-REGRESSION",
        "QD-NESTING-REGRESSION",
        "QD-SILENT-EXCEPT",
        "QD-TAUTOLOGICAL-ASSERT",
    }

    big_added = {
        "cc": 20,
        "nesting": 6,
        "silent_except_lines": [4],
        "test_assert_issues": [("QD-ZERO-ASSERT-TEST", 1, "zero")],
        "lineno": 1,
    }
    add_v = _check_added_function("test_big", big_added, "tests/test_a.py")
    assert {v.rule_id for v in add_v} == {
        "QD-CC-LIMIT",
        "QD-NESTING-LIMIT",
        "QD-SILENT-EXCEPT",
        "QD-ZERO-ASSERT-TEST",
    }


def test_quality_diff_trees_and_delta_cc() -> None:
    trees_bad_post, errs_post = _parse_diff_trees_or_error("", "def x(:", "bad.py")
    assert trees_bad_post is None
    assert errs_post[0].rule_id == "QD-SYNTAX-ERROR"
    trees_bad_pre, errs_pre = _parse_diff_trees_or_error("def x(:", "x = 1", "bad.py")
    assert trees_bad_pre is None
    assert "Baseline" in errs_pre[0].message
    trees_ok, errs_ok = _parse_diff_trees_or_error("", "x = 1", "ok.py")
    assert trees_ok is not None
    assert errs_ok == []

    pre_c = "def f(x):\n    return x\n"
    post_c = "def f(x):\n    if x:\n        return x\n    return 0\n"
    assert compute_file_delta_cc(pre_c, pre_c) == 0
    assert compute_file_delta_cc("def bad(:", post_c) == 0
    assert compute_file_delta_cc(pre_c, post_c) == 1


def test_quality_diff_globs_and_allowed_files(tmp_path: Path) -> None:
    assert _compile_segment_glob("a/**/b?.py").match("a/x/y/b1.py") is not None
    assert _compile_segment_glob("a/*.py").match("a/sub/f.py") is None

    stage = tmp_path / ".staging"
    (stage / "pkg").mkdir(parents=True)
    ok_f = stage / "pkg" / "mod.py"
    ok_f.write_text("x = 1\n", encoding="utf-8")
    keep_f = stage / ".gitkeep"
    keep_f.write_text("", encoding="utf-8")
    bad_f = stage / "other" / "evil.py"
    bad_f.parent.mkdir()
    bad_f.write_text("x = 1\n", encoding="utf-8")
    esc_f = tmp_path / "escape.py"
    esc_f.write_text("x = 1\n", encoding="utf-8")

    assert check_allowed_files([ok_f], stage, ["  "]) == []
    viols = check_allowed_files(
        [ok_f, keep_f, bad_f, esc_f], stage, ["./pkg/", "glob_*/", "exact.py", ""]
    )
    assert len(viols) == 2
    assert all(v.rule_id == "QD-SCOPE-CREEP" for v in viols)
