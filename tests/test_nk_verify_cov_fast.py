# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for nk_verify_engine runners, CLI helpers, slicer, and prover."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Dict

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_verify_engine.cli_facade_helpers import (
    _build_verify_parser,
    _compact_sarif_summary,
    _deterministic_audit_failed,
    _emit,
    _exit_code_for_mode,
    _is_app_py_rel,
    _load_reused_deterministic,
    _parse_reused_payload,
    _reconcile_tool_lists,
    _resolve_final_verdict,
    _resolve_finalize_sarif,
    _safe_density,
    _sarif_doc_to_audit,
    _sarif_to_candidates,
    _to_prover_map,
)
from _internal.nk_verify_engine.lens_diff_slicer import (
    _extract_file_label,
    _parse_hunk_counts,
    shuffle_diff_hunks,
    slice_unified_diff,
)
from _internal.nk_verify_engine.prover_sandbox import (
    _check_repro_ast_safety,
    _classify_exit_code,
    _discover_workspace_modules,
    _normalize_timeout,
    _strip_sandbox_secrets,
    execute_repro_test_in_sandbox,
    summarize_prover_results,
)
from _internal.nk_verify_engine.sarif_tool_runners import (
    _batch_target_args,
    _collect_js_check_files,
    _collect_py_files,
    _combine_statuses,
    _has_js_files,
    _has_unchecked_js_files,
    _maybe_run_js_fallback,
    _normalize_appsec_findings,
    _normalize_opengrep_findings,
    _resolve_appsec_static_status,
    _run_appsec_static_check,
    _run_cli_tool,
    _run_node_check_fallback,
    _run_npm_audit_check,
    _run_opengrep,
    _run_opengrep_and_appsec,
)

pytestmark = pytest.mark.fast


def test_sarif_tool_runners_collectors_and_batching(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src" / "b.js").write_text("const x = 1;\n", encoding="utf-8")
    (tmp_path / "src" / "c.ts").write_text("const y: number = 1;\n", encoding="utf-8")
    (tmp_path / "node_modules" / "skip.py").write_text("x = 2\n", encoding="utf-8")

    assert len(_collect_py_files(tmp_path, None)) == 1
    assert len(_collect_py_files(tmp_path, ["src/a.py", "../outside.py"])) == 1
    assert len(_collect_js_check_files(tmp_path, None)) == 1
    assert _has_unchecked_js_files(tmp_path, None) is True
    assert _has_unchecked_js_files(tmp_path, ["src/b.js"]) is False
    assert _has_js_files(tmp_path, None) is True
    assert _has_js_files(tmp_path, ["src/a.py"]) is False

    assert _batch_target_args(10, []) == [[]]
    batches = _batch_target_args(10, [f"file_{i}.py" for i in range(10)], max_chars=40)
    assert len(batches) >= 3
    assert _combine_statuses(["PASS", "FAIL"]) == "FAIL"
    assert _combine_statuses(["PASS", "TOOL_MISSING"]) == "UNVERIFIED"
    assert _combine_statuses(["PASS"]) == "PASS"


def test_sarif_tool_runners_node_fallback_and_cli_tool(tmp_path: Path) -> None:
    js_f = tmp_path / "app.js"
    js_f.write_text("const x = 1;\n", encoding="utf-8")
    diags: Dict[str, str] = {}

    st_miss, _ = _run_node_check_fallback(
        tmp_path,
        ["app.js"],
        run_sub_fn=None,
        which_fn=lambda _: None,
        timeout_sec=5.0,
        diagnostics=diags,
    )
    assert st_miss == "TOOL_MISSING"

    st_err, f_err = _run_node_check_fallback(
        tmp_path,
        ["app.js"],
        run_sub_fn=lambda *a, **k: SimpleNamespace(
            returncode=1, stdout="", stderr="app.js:4\nSyntaxError"
        ),
        which_fn=lambda _: "/bin/node",
        timeout_sec=5.0,
        diagnostics=diags,
    )
    assert st_err == "FAIL"
    assert f_err[0]["line"] == 4

    statuses = {"eslint": "TOOL_MISSING"}
    fb_f = _maybe_run_js_fallback(
        tmp_path,
        ["app.js"],
        statuses,
        {},
        run_sub_fn=lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""),
        which_fn=lambda _: "/bin/node",
        timeout_sec=5.0,
        diagnostics=diags,
    )
    assert fb_f == []
    assert statuses["node_check"] == "PASS"
    assert statuses["eslint"] == "SKIPPED"

    with pytest.raises(TypeError, match="unexpected keyword"):
        _run_cli_tool("ruff", ["ruff"], tmp_path, bad_opt=1)
    st_cli, items_cli = _run_cli_tool(
        "ruff",
        ["ruff", "check"],
        tmp_path,
        which_fn=lambda _: "/bin/ruff",
        run_sub_fn=lambda *a, **k: SimpleNamespace(
            returncode=1,
            stdout=json.dumps([{"filename": "other.py", "code": "F401", "message": "unused"}]),
            stderr="",
        ),
        batch_targets=["src/a.py"],
        allowed_rel_filter={"src/a.py"},
        diagnostics=diags,
    )
    assert st_cli == "PASS"
    assert items_cli == []


def test_sarif_tool_runners_opengrep_npm_and_appsec(tmp_path: Path) -> None:
    diags: Dict[str, str] = {}
    assert _normalize_opengrep_findings({"findings": None}, tmp_path) == ([], False)
    assert _normalize_opengrep_findings({"findings": ["bad"]}, tmp_path) == ([], True)
    assert _normalize_appsec_findings("bad", tmp_path, None) == ([], True)
    assert _resolve_appsec_static_status({"reason": "0_TARGETS"}, [], [], False, diags) == (
        "SKIPPED",
        [],
    )
    assert _resolve_appsec_static_status(
        {"status": "FAIL"}, [], [{"rule_id": "x"}], True, diags
    ) == ("PASS", [])

    bad_ae = SimpleNamespace(
        scan_appsec_directory=lambda *a, **k: "not_mapping",
        run_npm_audit_safe=lambda *a, **k: {"status": "FAIL", "high_or_critical": 2},
    )
    assert _run_appsec_static_check(bad_ae, tmp_path, None, diags) == ("UNVERIFIED", [])
    assert _run_npm_audit_check(bad_ae, tmp_path, None, lambda _: "/npm", 5.0, diags) == (
        "SKIPPED",
        [],
    )

    (tmp_path / "package.json").write_text('{"name":"x"}', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    na_st, na_f = _run_npm_audit_check(bad_ae, tmp_path, None, lambda _: "/npm", 5.0, diags)
    assert na_st == "FAIL"
    assert len(na_f) == 1

    og_st, _ = _run_opengrep(tmp_path, [], None, lambda _: None, 5.0, diags)
    assert og_st == "TOOL_MISSING"
    sts, _ = _run_opengrep_and_appsec(
        tmp_path, [], run_sub_fn=None, which_fn=lambda _: None, timeout_sec=5.0, diagnostics=diags
    )
    assert sts["opengrep"] == "TOOL_MISSING"


def test_cli_facade_helpers_verdicts_sarif_and_emit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _is_app_py_rel("scripts/mod.py") is True
    assert _is_app_py_rel("tests/test_a.py") is False
    assert _is_app_py_rel("scripts/conftest.py") is False

    summary = _compact_sarif_summary({"tool_statuses": {"ruff": "PASS"}, "findings": [{"a": 1}]})
    assert len(summary["top_findings"]) == 1

    out_dir = tmp_path / "out"
    _emit(
        {"status": "PASS", "findings": [], "sarif": {"runs": []}},
        SimpleNamespace(out_dir=str(out_dir), json=True),
        "det.json",
    )
    assert (out_dir / "det.json").is_file()
    assert json.loads(capsys.readouterr().out)["status"] == "PASS"

    assert _to_prover_map({"results": [{"id": "F1", "ok": True}]}) == {
        "F1": {"id": "F1", "ok": True}
    }
    assert _resolve_final_verdict([{"severity": "HIGH"}], {}) == "FAIL"
    assert _resolve_final_verdict([], {"truncated": True}) == "UNVERIFIED"
    assert _resolve_final_verdict(
        [{"severity": "MEDIUM"}], {"executed_tools": ["ruff"], "sarif_verified_density": 1.0}
    ) == ("PASS_WITH_WARNINGS")
    assert (
        _resolve_final_verdict([], {"executed_tools": ["ruff"], "sarif_verified_density": 1.0})
        == "PASS"
    )

    cands = _sarif_to_candidates(
        [{"rule_id": "R1", "file": "a.py", "line": 3, "severity": "CRITICAL"}]
    )
    assert cands[0]["severity"] == "P0"
    assert cands[0]["id"] == "R1@a.py:3"


def test_cli_facade_helpers_reuse_parser_and_exit_codes(tmp_path: Path) -> None:
    assert _safe_density(0.95, ["ruff"], []) == 0.95
    assert _safe_density(0.95, ["ruff"], ["mypy"]) == 0.5
    assert _reconcile_tool_lists(["ruff"], [], {"ruff": "PASS", "mypy": "TOOL_MISSING"}) == (
        ["ruff"],
        ["mypy"],
        True,
    )

    sarif_doc = {
        "runs": [
            {
                "properties": {"tool_statuses": {"ruff": "PASS"}, "executed_tools": ["ruff"]},
                "results": [
                    {
                        "ruleId": "E501",
                        "level": "error",
                        "message": {"text": "too long"},
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": {"uri": "a.py"},
                                    "region": {"startLine": 7},
                                }
                            }
                        ],
                    }
                ],
            }
        ]
    }
    assert _sarif_doc_to_audit({"runs": []})["executed_tools"] == []
    parsed_doc = _sarif_doc_to_audit(sarif_doc)
    assert parsed_doc["findings"][0]["severity"] == "HIGH"

    det_p = tmp_path / "deterministic.json"
    det_p.write_text(json.dumps(sarif_doc), encoding="utf-8")
    reused = _parse_reused_payload(det_p)
    assert len(reused["findings"]) == 1

    ns = SimpleNamespace(
        audit_id="audit_1",
        out_dir=str(tmp_path),
        reuse_deterministic="__AUTO__",
        files=None,
        base_ref=None,
    )
    assert _load_reused_deterministic("__AUTO__", tmp_path, tmp_path, ns) is not None
    assert _resolve_finalize_sarif(tmp_path, tmp_path, [], ns, {}, lambda *a, **k: {}) is not None

    with pytest.raises(ValueError, match="audit_id"):
        _load_reused_deterministic(
            "__AUTO__", tmp_path, tmp_path, SimpleNamespace(audit_id="../bad", out_dir=None)
        )

    parser = _build_verify_parser(("standard", "strict"))
    p_ns = parser.parse_args(["--finalize", "--reuse-deterministic", "--json"])
    assert p_ns.finalize is True
    assert p_ns.reuse_deterministic == "__AUTO__"
    assert _deterministic_audit_failed({"high_count": 1}) is True
    assert _exit_code_for_mode("finalize", {"handoff": {"verdict": "FAIL"}}) == 1
    assert _exit_code_for_mode("calibrate", {"metrics": {"passed_gate": True}}) == 0


def test_lens_diff_slicer_chunks_and_shuffle() -> None:
    diff_txt = (
        'diff --git "a/dir/file one.py" "b/dir/file one.py"\n'
        "--- a/dir/file one.py\n"
        "+++ b/dir/file one.py\n"
        "@@ -1,2 +1,5 @@\n"
        " line1\n"
        "-old\n"
        "+new1\n"
        "+new2\n"
        "+new3\n"
        "+new4\n"
        "@@ -10 +13 @@\n"
        "-a\n"
        "+b\n"
    )
    assert _extract_file_label(['diff --git "a/x.py" "b/x.py"']) == "x.py"
    assert _parse_hunk_counts("not a hunk") is None
    chunks = slice_unified_diff(diff_txt, max_lines=6)
    assert len(chunks) >= 2
    assert all(c["line_count"] <= 6 for c in chunks)
    shuf1 = shuffle_diff_hunks(diff_txt, "seed_a")
    shuf2 = shuffle_diff_hunks(diff_txt, "seed_a")
    assert shuf1 == shuf2


def test_prover_sandbox_safety_and_execution(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "mymod.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
    assert "mymod" in _discover_workspace_modules(ws)
    assert _strip_sandbox_secrets(ws) is True
    assert not (ws / ".env").exists()

    assert _check_repro_ast_safety(ast.parse("from . import x")) is not None
    assert _check_repro_ast_safety(ast.parse("import subprocess")) is not None
    assert _check_repro_ast_safety(ast.parse("import math\nx = math.sqrt(4)")) is None
    assert _classify_exit_code(0, "") == ("NOT_REPRODUCED", False)
    assert _classify_exit_code(1, "AssertionError: boom") == ("CONFIRMED_EXEC", True)
    assert _classify_exit_code(1, "SyntaxError: bad") == ("PROVER_ERROR", False)
    assert _normalize_timeout("bad") > 0  # type: ignore[arg-type]


def test_prover_sandbox_runner_di_and_summary(tmp_path: Path) -> None:
    ws = tmp_path / "proj2"
    ws.mkdir()
    assert execute_repro_test_in_sandbox(ws, "")["status"] == "PROVER_ERROR"
    assert (
        execute_repro_test_in_sandbox(tmp_path / "missing", "assert True")["status"]
        == "PROVER_ERROR"
    )
    res_ok = execute_repro_test_in_sandbox(
        ws,
        "def test_repro():\n    assert 1 == 2\n",
        run_fn=lambda *a, **k: SimpleNamespace(returncode=1, stdout="AssertionError", stderr=""),
    )
    assert res_ok["confirmed"] is True
    res_to = execute_repro_test_in_sandbox(
        ws,
        "def test_repro():\n    assert 1 == 2\n",
        run_fn=lambda *a, **k: (_ for _ in ()).throw(
            subprocess.TimeoutExpired(cmd=["py"], timeout=1)
        ),
    )
    assert res_to["status"] == "PROVER_ERROR"
    summ = summarize_prover_results([res_ok, {"status": "CUSTOM"}])
    assert summ["executable_proof_rate"] == 0.5


def test_sarif_tool_runners_error_paths_and_dynamic_probes(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.dynamic_probes import (
        _is_app_python_rel,
        _strip_mirror_prefix,
        parse_diff_added_lines,
    )

    js_f = tmp_path / "app.js"
    js_f.write_text("const x = 1;\n", encoding="utf-8")
    diags: Dict[str, str] = {}

    st_w_err, _ = _run_node_check_fallback(
        tmp_path,
        ["app.js"],
        run_sub_fn=None,
        which_fn=lambda _: (_ for _ in ()).throw(OSError("no path")),
        timeout_sec=5.0,
        diagnostics=diags,
    )
    assert st_w_err == "UNVERIFIED"
    st_r_err, _ = _run_node_check_fallback(
        tmp_path,
        ["app.js"],
        run_sub_fn=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")),
        which_fn=lambda _: "/bin/node",
        timeout_sec=5.0,
        diagnostics=diags,
    )
    assert st_r_err == "UNVERIFIED"

    sts_fb = {"eslint": "TOOL_MISSING"}
    _maybe_run_js_fallback(
        tmp_path,
        ["app.js"],
        sts_fb,
        {},
        run_sub_fn=None,
        which_fn=lambda _: (_ for _ in ()).throw(OSError("boom")),
        timeout_sec=5.0,
        diagnostics=diags,
    )
    assert sts_fb["node_check"] == "UNVERIFIED"

    (tmp_path / "scripts").mkdir()
    assert (
        _run_cli_tool("mypy", ["mypy"], tmp_path, which_fn=lambda _: None, diagnostics=diags)[0]
        == "TOOL_MISSING"
    )
    assert (
        _run_cli_tool(
            "mypy",
            ["mypy"],
            tmp_path,
            which_fn=lambda _: "/bin/mypy",
            run_sub_fn=lambda *a, **k: (_ for _ in ()).throw(OSError("fail")),
            diagnostics=diags,
        )[0]
        == "UNVERIFIED"
    )

    diff = (
        'diff --git "a/dir/caf\\303\\251.py" "b/dir/caf\\303\\251.py"\n'
        '--- "a/dir/caf\\303\\251.py"\n'
        '+++ "b/dir/caf\\303\\251.py"\n'
        "@@ -1 +1,2 @@\n"
        " keep\n"
        "+added\n"
        "\\ No newline at end of file\n"
    )
    added = parse_diff_added_lines(diff)
    assert added["dir/café.py"] == [2]
    assert _strip_mirror_prefix("C:/tmp/nk_preview_123/src/a.py") == "src/a.py"
    assert _is_app_python_rel("src/a.py") is True
    assert _is_app_python_rel("tests/test_a.py") is False


def test_cli_facade_reuse_edge_schemas_and_exit_modes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _emit([{"a": 1}], SimpleNamespace(out_dir=None, json=False), "x.json")
    assert '[{"a": 1}]' in capsys.readouterr().out

    non_dict = tmp_path / "list.json"
    non_dict.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError, match="non valido"):
        _parse_reused_payload(non_dict)

    unk = tmp_path / "unk.json"
    unk.write_text('{"foo": 1}', encoding="utf-8")
    with pytest.raises(ValueError, match="non riconosciuto"):
        _parse_reused_payload(unk)

    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(
        json.dumps(
            {
                "sarif_audit": {"findings": [{"rule_id": "R1"}], "tool_statuses": {"ruff": "PASS"}},
                "dynamic_probes": {"m1": 0.9},
            }
        ),
        encoding="utf-8",
    )
    parsed_w = _parse_reused_payload(wrapped)
    assert parsed_w["dynamic_probes"]["m1"] == 0.9

    findings_only = tmp_path / "fonly.json"
    findings_only.write_text(json.dumps({"findings": [{"rule_id": "R2"}]}), encoding="utf-8")
    assert _parse_reused_payload(findings_only)["findings"][0]["origin"] == "deterministic_sarif"

    with pytest.raises(ValueError, match="assente"):
        _load_reused_deterministic(
            str(tmp_path / "nope.json"), tmp_path, tmp_path, SimpleNamespace()
        )
    assert _exit_code_for_mode("run_deterministic", {"sarif_audit": {"truncated": True}}) == 1
    assert _exit_code_for_mode("doctor", {"ok": True}) == 0
    assert _exit_code_for_mode("finalize", "non_dict") == 0


def test_sarif_parse_ruff_rc_and_json_edges(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_parsers import _parse_ruff

    assert _parse_ruff(2, "[]", tmp_path) == ("UNVERIFIED", [])
    assert _parse_ruff(-1, "", tmp_path) == ("UNVERIFIED", [])
    assert _parse_ruff(0, "", tmp_path) == ("PASS", [])
    assert _parse_ruff(0, "   \n", tmp_path) == ("PASS", [])
    assert _parse_ruff(1, "", tmp_path) == ("UNVERIFIED", [])
    assert _parse_ruff(0, "{bad json", tmp_path) == ("UNVERIFIED", [])
    assert _parse_ruff(0, '{"not": "a list"}', tmp_path) == ("UNVERIFIED", [])
    assert _parse_ruff(1, '{"not": "a list"}', tmp_path) == ("UNVERIFIED", [])


def test_sarif_parse_ruff_rows_and_s101(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_parsers import _parse_ruff

    assert _parse_ruff(0, "[]", tmp_path) == ("PASS", [])
    assert _parse_ruff(1, "[]", tmp_path) == ("UNVERIFIED", [])
    assert _parse_ruff(1, "[123]", tmp_path) == ("UNVERIFIED", [])
    s101_payload = json.dumps(
        [
            {
                "code": "S101",
                "filename": "tests/test_a.py",
                "location": {"row": 5},
                "message": "assert",
            }
        ]
    )
    assert _parse_ruff(1, s101_payload, tmp_path) == ("PASS", [])
    real_payload = json.dumps(
        [{"code": "F401", "filename": "scripts/a.py", "location": {"row": 3}, "message": "unused"}]
    )
    st, items = _parse_ruff(1, real_payload, tmp_path)
    assert st == "FAIL"
    assert len(items) == 1
    assert items[0]["rule_id"] == "F401"
