# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for ast_repo_mapper, platform_runner, scaffolder, and healing."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.ast_repo_mapper import EdgeType, SymbolGraph, SymbolNode, SymbolType
from _internal.ast_repo_mapper.polyglot_extractor import PolyglotExtractor
from _internal.ast_repo_mapper.ranking_and_slicing import (
    PersonalizedPageRank,
    compact_sig_for_ste100_impl,
    link_cross_file_calls_impl,
    link_cross_module_edges_impl,
    render_expanded_module_impl,
    render_inline_compact_module_impl,
    render_two_tier_map_impl,
)
from _internal.external_project_scaffolder import (
    ExternalProjectScaffolder,
    _merge_code_shape_payload,
    _normalize_data_isolation,
    _normalize_ux_mode,
)
from _internal.healing_snapshot_rollback import (
    HealingSnapshotManager,
    _handle_rollback_cli,
    _is_safe_restore_target,
    _validate_snapshot_id,
    run_ochiai_heal_step,
)
from _internal.platform_runner import (
    _build_cli_parser,
    _build_shell_command_target,
    _build_subprocess_env,
    _collect_staged_changed_grid,
    _decode_stream_output,
    _normalize_python_command,
    _prepare_argv_no_shell,
    _resolve_grid_isolated_targets,
    _tokenize_command_no_shell,
    _validate_argv_safety,
    run_grid_selector_cli,
)
from _internal.platform_runner.evidence_cache import (
    _invoke_detached_pytest,
    _is_preview_temp_mirror,
    _maybe_add_backend_pythonpath,
    _resolve_default_pytest_targets,
    _resolve_preview_and_cov_opts,
    _resolve_runner_cache_ctx,
    is_holdout_target,
    run_pytest_isolated_with_cache,
)

pytestmark = pytest.mark.fast


def test_polyglot_extractor_ts_css_html_sql_and_prisma() -> None:
    ts_src = (
        "/* block\ncomment */\n"
        "export interface User extends Base {\n  id: string;\n}\n"
        "export type ID = string;\n"
        "export enum Role { Admin, Guest }\n"
        "export class AuthService extends BaseSvc {\n"
        "  public async login(user: string): Promise<void> {\n"
        "    return helper(user);\n"
        "  }\n"
        "}\n"
        "export const render = (u: User) => <UserCard />;\n"
        "function helper(x: string) { return x; }\n"
    )
    ts_nodes = PolyglotExtractor.extract_symbols("web/auth.tsx", ts_src)
    ts_names = {n.name for n in ts_nodes}
    assert {"User", "ID", "Role", "AuthService", "login", "render", "helper"} <= ts_names

    edges, scope_calls = PolyglotExtractor.extract_call_edges("web/auth.tsx", ts_src, ts_nodes)
    assert any(e.target_id.endswith(":helper") for e in edges)
    assert "UserCard" in scope_calls["web/auth.tsx:render"]
    assert PolyglotExtractor.extract_call_edges("web/style.css", ".a {}") == ([], {})
    assert PolyglotExtractor.extract_symbols("README.md", "# hi") == []


def test_polyglot_extractor_css_html_sql_and_prisma() -> None:
    css_n = PolyglotExtractor.extract_symbols("a.css", ".btn { color: red; }\n#hdr {}\n")
    html_n = PolyglotExtractor.extract_symbols("a.html", '<div id="main"></div>')
    sql_n = PolyglotExtractor.extract_symbols(
        "s.sql",
        "CREATE TABLE IF NOT EXISTS public.users (id INT);\nCREATE INDEX idx_u ON users(id);\n",
    )
    prisma_n = PolyglotExtractor.extract_symbols(
        "schema.prisma", "model User {\n  id Int @id\n}\nenum Status {\n  OK\n}\n"
    )
    assert {n.name for n in css_n} == {".btn", "#hdr"}
    assert [n.name for n in html_n] == ["#main"]
    assert {n.name for n in sql_n} == {"users", "idx_u"}
    assert {n.name for n in prisma_n} == {"User", "Status"}


def test_ranking_and_slicing_ppr_and_compact_render(tmp_path: Path) -> None:
    graph = SymbolGraph()
    nodes = [
        SymbolNode(
            id="scripts/a.py:Imp",
            name="b_fn",
            symbol_type=SymbolType.IMPORT,
            module_path="scripts/a.py",
            line_start=1,
            line_end=1,
        ),
        SymbolNode(
            id="scripts/a.py:ClsA",
            name="ClsA",
            symbol_type=SymbolType.CLASS,
            module_path="scripts/a.py",
            line_start=2,
            line_end=10,
            signature="class ClsA:",
        ),
        SymbolNode(
            id="scripts/a.py:ClsA.m1",
            name="m1",
            symbol_type=SymbolType.METHOD,
            module_path="scripts/a.py",
            parent_id="scripts/a.py:ClsA",
            line_start=3,
            line_end=5,
            signature="def m1(self) -> int:",
        ),
        SymbolNode(
            id="scripts/b.py:b_fn",
            name="b_fn",
            symbol_type=SymbolType.FUNCTION,
            module_path="scripts/b.py",
            line_start=1,
            line_end=3,
            signature="def b_fn(a, b, c, d, e, f, g, h):",
        ),
    ]
    for nd in nodes:
        graph.add_node(nd)
    link_cross_module_edges_impl(graph)
    link_cross_file_calls_impl(graph, {"scripts/a.py:ClsA.m1": {"b_fn"}})
    assert any(e.edge_type == EdgeType.CALL for e in graph.edges)

    pr = PersonalizedPageRank.compute(graph, target_symbol_ids={"scripts/a.py:ClsA"})
    assert pr.converged is True
    assert "scripts/b.py:b_fn" in pr.scores

    long_sig = "def fn(" + ", ".join(f"arg_{i}: int = {i}" for i in range(15)) + ") -> dict:"
    assert "..." in compact_sig_for_ste100_impl(long_sig, max_words=10)
    assert "ClsA" in render_expanded_module_impl("scripts/a.py", nodes[:3])
    assert "ClsA" in render_inline_compact_module_impl("scripts/a.py", nodes[:3])

    rendered, tok = render_two_tier_map_impl(tmp_path, graph, pr.scores, {"scripts/a.py:ClsA"}, 60)
    assert "# REPO-MAP" in rendered
    assert tok <= 60


def test_platform_runner_command_tokenization_and_validation() -> None:
    assert _normalize_python_command(["python", "a.py"]) == ["python", "-u", "a.py"]
    assert _normalize_python_command(["pytest", "tests"])[:3] == [sys.executable, "-u", "-m"]
    assert "-u -m pytest" in str(_normalize_python_command("pytest tests"))
    assert "python -u a.py" == _normalize_python_command("python a.py")

    assert _tokenize_command_no_shell('python -c "a \\"b\\" c" \'x y\'') == [
        "python",
        "-c",
        'a "b" c',
        "x y",
    ]
    with pytest.raises(ValueError, match="Metacarattere"):
        _tokenize_command_no_shell("echo a | grep b")
    with pytest.raises(ValueError, match="Sostituzione"):
        _tokenize_command_no_shell("echo $(whoami)")
    with pytest.raises(ValueError, match="non bilanciate"):
        _tokenize_command_no_shell('echo "unclosed')
    with pytest.raises(ValueError, match="Null byte"):
        _validate_argv_safety(["python", "bad\x00arg"])
    with pytest.raises(ValueError, match="Metacaratteri"):
        _validate_argv_safety(["run.bat", "a&b"])


def test_platform_runner_argv_env_shell_and_grid_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _prepare_argv_no_shell([sys.executable, "-V"], {})[0] == sys.executable
    with pytest.raises(ValueError, match="vuoto"):
        _prepare_argv_no_shell("", {})
    assert _decode_stream_output(b"hello") == "hello"
    assert _decode_stream_output(None) == ""
    env_rep = _build_subprocess_env({"FOO": "1"}, replace_env=True)
    assert env_rep["FOO"] == "1"
    assert env_rep["PYTHONUTF8"] == "1"
    assert _build_shell_command_target(["echo", "hi"]).startswith("echo")
    with pytest.raises(ValueError, match="controllo"):
        _build_shell_command_target("echo\nbad")

    parsed = _build_cli_parser().parse_args(["--pytest-isolated", "--grid-tier", "T1", "--json"])
    assert parsed.pytest_isolated is True
    assert parsed.grid_tier == "T1"


def test_platform_runner_grid_isolated_targets_and_selector_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "ext_ws"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_g0_p0_fast.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    assert _collect_staged_changed_grid(ws, None) == ["scripts/m.py"]

    tgts, plan = _resolve_grid_isolated_targets(
        SimpleNamespace(
            external_app=False,
            full_grid=False,
            grid_tier="T1",
            changed=["tests/test_g0_p0_fast.py"],
        ),
        ws,
        (),
    )
    assert tgts == ("tests/test_g0_p0_fast.py",)
    assert plan is not None
    with pytest.raises(ValueError, match="-k"):
        _resolve_grid_isolated_targets(SimpleNamespace(grid_tier="T1"), ws, ("-k", "foo"))
    rc_ext = run_grid_selector_cli(
        SimpleNamespace(workspace_root=str(ws), external_app=True, json=True), ws
    )
    assert rc_ext == 0
    assert json.loads(capsys.readouterr().out)["external_app"] is True


def test_platform_runner_evidence_cache_and_holdout_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(tmp_path / "ev_cache"))
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(tmp_path / "ex06"))
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    ws = tmp_path / "nk_preview_demo"
    (ws / "backend" / "tests").mkdir(parents=True)
    (ws / "tests" / "holdout").mkdir(parents=True)
    (ws / "tests" / "holdout" / "test_secret.py").write_text("x = 1\n", encoding="utf-8")

    assert _is_preview_temp_mirror(ws) is True
    assert is_holdout_target(["tests/holdout"], ws_root=ws) is True
    assert is_holdout_target(["tests"], ws_root=ws) is True
    assert _maybe_add_backend_pythonpath(ws, ("backend/tests",), ()) == (
        "-o",
        "pythonpath=backend",
    )
    assert _resolve_default_pytest_targets(("tests",), ws) == ("tests",)
    _, skip_m, force_nc = _resolve_preview_and_cov_opts(
        SimpleNamespace(cov_json_out=None, skip_mirror=False), ws, False, None
    )
    assert skip_m is True
    assert force_nc is True

    calls: List[Dict[str, Any]] = []

    def _stub_run(
        workspace_root: Path,
        targets: Any,
        extra_args: Any,
        timeout_sec: float,
        coverage: bool,
        apply_overlay: bool,
        lane_id: Any,
        skip_mirror: bool = False,
    ) -> Dict[str, Any]:
        calls.append({"targets": targets, "skip_mirror": skip_mirror})
        return {"exit_code": 0, "success": True}

    res = _invoke_detached_pytest(
        _stub_run,
        {
            "workspace_root": ws,
            "targets": ("tests",),
            "extra_args": (),
            "timeout_sec": 10.0,
            "coverage": False,
            "apply_overlay": False,
            "lane_id": None,
        },
        cov_json_out=tmp_path / "c.json",
        skip_mirror=True,
    )
    assert res["success"] is True
    assert calls[0]["skip_mirror"] is True

    plain_ws = tmp_path / "plain_ws"
    (plain_ws / "tests").mkdir(parents=True)
    test_a = plain_ws / "tests" / "test_a.py"
    test_a.write_text("assert 1 == 1\n", encoding="utf-8")
    old_ts = time.time() - 60.0
    os.utime(test_a, (old_ts, old_ts))
    ns_cache = SimpleNamespace(
        timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=True
    )
    no_c, _, _, key = _resolve_runner_cache_ctx(
        ns_cache, plain_ws, ("tests/test_a.py",), (), False, False, None
    )
    assert no_c is False
    assert len(key) > 10
    r1 = run_pytest_isolated_with_cache(ns_cache, plain_ws, ("tests/test_a.py",), (), _stub_run)
    r2 = run_pytest_isolated_with_cache(ns_cache, plain_ws, ("tests/test_a.py",), (), _stub_run)
    assert r1["success"] is True
    assert r2["cache_hit"] is True


def test_scaffolder_merge_code_shape_and_healing_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _normalize_ux_mode("PRO") == "pro"
    with pytest.raises(ValueError, match="ux_mode"):
        _normalize_ux_mode("invalid")
    with pytest.raises(ValueError, match="data_isolation"):
        _normalize_data_isolation("invalid_iso")

    merged = _merge_code_shape_payload('{"name": "app"}', '{"code_shape": {"max_cc": 15}}')
    assert merged is not None
    assert json.loads(merged)["code_shape"]["max_cc"] == 15
    assert _merge_code_shape_payload("{bad", '{"code_shape": {}}') is None
    assert _merge_code_shape_payload('{"code_shape": {"x": 1}}', '{"code_shape": {"y": 2}}') is None

    proj_dir = tmp_path / "ext_app_demo"
    proj_dir.mkdir()
    (proj_dir / "nk_project.json").write_text('{"name": "ext_app_demo"}\n', encoding="utf-8")
    sc = ExternalProjectScaffolder("ext_app_demo", proj_dir, retrofit=True, dry_run=False)
    res_ret = sc.retrofit()
    assert res_ret["status"] == "SUCCESS"
    assert "code_shape" in json.loads((proj_dir / "nk_project.json").read_text(encoding="utf-8"))


def test_healing_snapshot_rollback_and_ochiai_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(ValueError, match="Invalid snapshot ID"):
        _validate_snapshot_id("../escape")
    target_f = tmp_path / "repo_h" / "mod.py"
    target_f.parent.mkdir()
    target_f.write_text("v = 1\n", encoding="utf-8")
    assert _is_safe_restore_target(target_f, target_f.parent) is True
    assert _is_safe_restore_target(tmp_path / "outside.py", target_f.parent) is False

    mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", repo_root=target_f.parent)
    sid = mgr.create_snapshot([target_f])
    target_f.write_text("v = 999\n", encoding="utf-8")
    counts: Dict[str, int] = {}
    heal_res = run_ochiai_heal_step(
        target_f.parent,
        ["tests/t.py::test_a"],
        [{"passed": False, "executed_statements": ["mod.py:1"]}],
        error_signature="AssertionError",
        attempt_counts=counts,
        max_retries=1,
        snapshot_mgr=mgr,
        snapshot_id=sid,
    )
    assert heal_res["status"] == "DIAGNOSED"
    heal_halt = run_ochiai_heal_step(
        target_f.parent,
        ["tests/t.py::test_a"],
        [{"passed": False, "executed_statements": ["mod.py:1"]}],
        error_signature="AssertionError",
        attempt_counts=counts,
        max_retries=1,
        snapshot_mgr=mgr,
        snapshot_id=sid,
    )
    assert heal_halt["halted"] is True
    assert heal_halt["rolled_back"] is True
    assert target_f.read_text(encoding="utf-8") == "v = 1\n"
    assert _handle_rollback_cli(mgr, "unknown_snap_id") == 1
    assert "SNAPSHOT-ROLLBACK-FAILED" in capsys.readouterr().out
    mgr.cleanup()
