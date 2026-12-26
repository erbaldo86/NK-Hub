# -*- coding: utf-8 -*-
"""Zero-Mock branch coverage tests for dast_sandbox_runner snapshot, holdout, overlay, and fs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.dast_sandbox_runner.holdout_assets import (
    _check_oracle_holdout_assets,
    _check_overlay_and_tombstones,
    _check_required_holdout_assets,
    _has_reparse_under,
    _is_external_app_repo,
    _is_full_hub_repo,
    _is_governance_code_path,
    _is_protected_holdout_path,
    _is_regular_test_path,
    _validate_suite_dir,
)
from _internal.dast_sandbox_runner.holdout_ast_guard import (
    _eval_const_node,
    _is_empty_const_seq,
    compare_test_file_anti_weakening,
)
from _internal.dast_sandbox_runner.holdout_verify import (
    _build_lock_policy_factory,
    _check_single_locked_entry,
    _load_and_compare_lock_pair,
    _resolve_lock_rel_target,
    _verify_prod_extra_lock,
    verify_sandbox_holdouts,
)
from _internal.dast_sandbox_runner.sandbox_fs import (
    ShadowSandbox,
    _is_sandbox_cycle_dir,
    _resolve_confined_sandbox_path,
    _should_copy_child_pkg,
    _truncate_utf8_bytes,
    _validate_sandbox_id,
    build_playwright_c6_launch_config,
    configure_playwright_c6_context,
    copy_script_package_context,
    is_loopback_pinned_url,
)
from _internal.dast_sandbox_runner.staging_overlay import (
    FrontendShadowSandbox,
    evaluate_frontend_test_suite,
    prepare_staging_overlay,
)
from _internal.dast_sandbox_runner.staging_snapshot import (
    _apply_fe_staging_overlay,
    _assert_staging_not_reparse,
    _build_fe_test_cmd,
    _clamp_port_bounds,
    _collect_safe_staging_files,
    _copy_frontend_project_tree,
    _dir_exceeds_bytes,
    _parse_deleted_files_manifest,
    _resolve_fe_overlay_args,
    _resolve_fe_staging_dir,
    _resolve_lane_staging_dir,
    allocate_dast_port,
    detect_frontend_project,
    nvme_staging_snapshot_ctx,
    remove_junction_safely,
    resolve_dast_lane_report_path,
)
from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256

pytestmark = pytest.mark.fast


def test_staging_snapshot_walk_limits_and_tombstones(tmp_path: Path) -> None:
    stg = tmp_path / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "lanes" / "lane1" / "scripts").mkdir(parents=True)
    (stg / "__pycache__").mkdir()
    (stg / "scripts" / "a.py").write_text("x = 123456\n", encoding="utf-8")
    (stg / "lanes" / "lane1" / "scripts" / "b.py").write_text("y = 1\n", encoding="utf-8")
    (stg / ".gitkeep").write_text("", encoding="utf-8")
    (stg / "__pycache__" / "a.pyc").write_bytes(b"pyc")

    assert _dir_exceeds_bytes(stg, 2) is True
    assert _dir_exceeds_bytes(stg, 100000) is False
    files = _collect_safe_staging_files(stg, stg.resolve())
    assert files == [stg / "scripts" / "a.py"]

    assert _parse_deleted_files_manifest(stg / ".deleted_files.json") == []
    dm = stg / ".deleted_files.json"
    dm.write_text(json.dumps(["scripts/old.py"]), encoding="utf-8")
    assert _parse_deleted_files_manifest(dm) == ["scripts/old.py"]
    dm.write_text(json.dumps(["  "]), encoding="utf-8")
    with pytest.raises(ValueError, match="non vuota"):
        _parse_deleted_files_manifest(dm)

    assert _resolve_lane_staging_dir(tmp_path.resolve(), stg, "lane1") == (
        tmp_path.resolve() / ".staging" / "lanes" / "lane1"
    )
    with pytest.raises(ValueError, match="junction"):
        _assert_staging_not_reparse(stg, reparse_check=lambda _: True)


def test_staging_snapshot_nvme_ctx_ports_and_fe_helpers(tmp_path: Path) -> None:
    stg = tmp_path / ".staging"
    (stg / "src").mkdir(parents=True)
    (stg / "src" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps(["src/drop.ts"]), encoding="utf-8")

    with nvme_staging_snapshot_ctx(stg, "lane_snap") as snap_stg:
        assert (snap_stg / "src" / "app.ts").is_file()
        assert (snap_stg / ".deleted_files.json").is_file()
    assert not snap_stg.exists()

    with nvme_staging_snapshot_ctx(tmp_path / "absent_stg", None) as no_snap:
        assert no_snap == tmp_path / "absent_stg"

    assert remove_junction_safely(tmp_path / "no_such_junc") is True
    with pytest.raises(ValueError, match="non reparse"):
        remove_junction_safely(stg)

    port = allocate_dast_port("lane_p", repo_root=tmp_path)
    assert 1024 <= port <= 65535
    rep_p = resolve_dast_lane_report_path(tmp_path, "lane_p", repo_root=tmp_path)
    assert "lane_p" in rep_p.name
    assert _clamp_port_bounds(100, 50) == (18000, 28999)
    assert _clamp_port_bounds(19000, 19500) == (19000, 19500)


def test_staging_snapshot_fe_tree_overlay_and_cmd(tmp_path: Path) -> None:
    repo = tmp_path / "fe_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "package.json").write_text(
        json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8"
    )
    (repo / "src" / "old.ts").write_text("old", encoding="utf-8")
    (repo / "src" / "drop.ts").write_text("drop", encoding="utf-8")
    (repo / "node_modules" / "pkg" / "x.js").write_text("nm", encoding="utf-8")

    stg = repo / ".staging"
    (stg / "src").mkdir(parents=True)
    (stg / "src" / "new.ts").write_text("new", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps(["src/drop.ts"]), encoding="utf-8")

    det = detect_frontend_project(repo)
    assert det["is_frontend"] is True

    shadow = tmp_path / "shadow"
    shadow.mkdir()
    _copy_frontend_project_tree(repo, shadow)
    _apply_fe_staging_overlay(shadow, stg)
    assert (shadow / "src" / "new.ts").is_file()
    assert not (shadow / "src" / "drop.ts").exists()
    assert not (shadow / "node_modules").exists()

    assert _resolve_fe_staging_dir(repo, "fe_default", True, None) == stg
    assert _resolve_fe_staging_dir(repo, "fe_default", False, None) is None
    assert (
        _resolve_fe_overlay_args(repo, False, "lane1", None)[1] == (repo / "node_modules").resolve()
    )
    assert _build_fe_test_cmd({"fe_scripts": {"test": "vitest"}}, None) == [
        "npm",
        "test",
        "--",
        "--run",
    ]
    assert _build_fe_test_cmd(
        {"fe_scripts": {"test": "jest"}, "package_manager": "pnpm"}, None
    ) == [
        "pnpm",
        "test",
    ]
    assert _build_fe_test_cmd({"fe_scripts": {}}, None) == []


def test_holdout_assets_validation_and_oracle_compare(tmp_path: Path) -> None:
    prod = tmp_path / "prod"
    sb = tmp_path / "sb"
    (prod / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (sb / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (sb / "nk_tracking" / "benchmark_suite").mkdir(parents=True)
    (sb / "tests" / "evals").mkdir(parents=True)

    assert len(_validate_suite_dir(tmp_path / "no_suite", has_oh=False)) == 1
    assert _validate_suite_dir(tmp_path / "no_suite", has_oh=True) == []
    assert len(_validate_suite_dir(sb / "nk_tracking" / "benchmark_suite", has_oh=False)) == 1
    (sb / "nk_tracking" / "benchmark_suite" / "bad.json").write_text("{bad", encoding="utf-8")
    assert len(_validate_suite_dir(sb / "nk_tracking" / "benchmark_suite", has_oh=True)) == 1

    (sb / "nk_tracking" / "oracle_lock.json").write_text('{"bad": 1}', encoding="utf-8")
    (sb / "tests" / "evals" / "skill_golden_eval_set.json").write_text("{bad", encoding="utf-8")
    req_errs = _check_required_holdout_assets(sb)
    assert len(req_errs) >= 3

    (prod / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"k": 1}', encoding="utf-8")
    (prod / "nk_tracking" / "oracle_holdout" / "b.json").write_text('{"k": 2}', encoding="utf-8")
    (sb / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"k": 9}', encoding="utf-8")
    (sb / "nk_tracking" / "oracle_holdout" / "extra.json").write_text("{}", encoding="utf-8")
    oh_errs = _check_oracle_holdout_assets(prod, sb)
    assert any("alterato" in e for e in oh_errs)
    assert any("mancante" in e for e in oh_errs)
    assert any("non autorizzato" in e for e in oh_errs)


def test_holdout_assets_paths_reparse_and_tombstones(tmp_path: Path) -> None:
    ov_errs = _check_overlay_and_tombstones(
        {"tests/evals/x.json", "scripts/ok.py"},
        ["nk_tracking/oracle_lock.json", "scripts/del.py"],
    )
    assert len(ov_errs) == 2
    assert _is_protected_holdout_path("tests/conftest.py", False) is True
    assert _is_protected_holdout_path("tests/test_a.py", True) is True
    assert _is_regular_test_path("tests/test_ok.py") is True
    assert _is_regular_test_path("tests/holdout/test_h.py") is False
    assert _is_governance_code_path("scripts/foo.py") is True
    assert _is_governance_code_path("pytest.ini") is True
    assert _has_reparse_under(tmp_path, Path("a/b"), reparse_check=lambda p: p.name == "b") is True
    assert _has_reparse_under(tmp_path, Path("a/b"), reparse_check=lambda _: False) is False
    assert _is_full_hub_repo(tmp_path) is False
    assert _is_external_app_repo(tmp_path) is False


def test_holdout_ast_guard_const_eval_helpers() -> None:
    import ast

    assert _eval_const_node(ast.parse("{'a': 1}", mode="eval").body) == (True, {"a": 1})
    assert _eval_const_node(ast.parse("len([1, 2])", mode="eval").body) == (True, 2)
    assert _eval_const_node(ast.parse("{1, 2}", mode="eval").body) == (True, {1, 2})
    assert _eval_const_node(ast.parse("7 // 2", mode="eval").body) == (True, 3)
    assert _eval_const_node(ast.parse("1 < 2", mode="eval").body) == (True, True)
    assert _is_empty_const_seq(ast.parse("range(5, 2)", mode="eval").body) is True
    assert _is_empty_const_seq(ast.parse("range(0)", mode="eval").body) is True
    assert _is_empty_const_seq(ast.parse("set()", mode="eval").body) is True


def test_holdout_ast_guard_anti_weakening_and_waiver() -> None:
    prod_code = (
        "import pytest\n"
        "def _check(v):\n"
        "    assert v == 1\n"
        "def test_pinned(x):\n"
        "    assert x == 1\n"
        "    assert x > 0\n"
    )
    sb_bad = (
        "import pytest\n"
        "pytestmark = pytest.mark.skip(reason='no')\n"
        "@pytest.mark.parametrize('x', [])\n"
        "def test_other(x):\n"
        "    pass\n"
    )
    viols = compare_test_file_anti_weakening(prod_code, sb_bad, "tests/test_g0_p0_fast.py")
    assert any("skip_or_xfail_added" in v for v in viols)
    assert any("deleted_test" in v for v in viols)
    assert any("empty_test_body" in v for v in viols)
    assert any("helper_weakened" in v for v in viols)

    waived_sb = (
        "import pytest\n"
        "def _check(v):\n"
        "    assert v == 1\n"
        "# nk-assert-reduction: ADR-001\n"
        "def test_pinned(x):\n"
        "    assert x == 1\n"
    )
    dec = "## ADR-001: Keep single assert\n- status: ACCEPTED\n"
    assert (
        compare_test_file_anti_weakening(
            prod_code, waived_sb, "tests/test_ok.py", decisions_text=dec
        )
        == []
    )


def test_holdout_verify_targets_locks_and_policies(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    sb = tmp_path / "sb"
    (root / "nk_tracking").mkdir(parents=True)
    (sb / "nk_tracking").mkdir(parents=True)
    (root / "tests").mkdir(parents=True)
    (sb / "tests").mkdir(parents=True)
    t_f = root / "tests" / "test_one.py"
    t_f.write_text("def test_a():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    (sb / "tests" / "test_one.py").write_text(t_f.read_text(encoding="utf-8"), encoding="utf-8")

    assert _resolve_lock_rel_target("oracle_lock.json", str(root / "tests"), root, sb) == Path(
        "tests"
    )
    assert _resolve_lock_rel_target("oracle_lock.json", "x/oracle_holdout", root, sb) == Path(
        "nk_tracking/oracle_holdout"
    )
    assert _resolve_lock_rel_target("oracle_lock.json", None, root, sb) == Path("tests")

    sha = compute_lf_sha256(t_f)
    comb = compute_combined_sha256({"test_one.py": sha})
    extra_data = {"files": {"test_one.py": sha}, "combined_sha256": comb, "mode": "sha256"}
    p_lk = root / "nk_tracking" / "custom_lock.json"
    s_lk = sb / "nk_tracking" / "custom_lock.json"
    p_lk.write_text(json.dumps(extra_data), encoding="utf-8")
    s_lk.write_text(json.dumps({**extra_data, "mode": "tampered"}), encoding="utf-8")
    _, pair_errs = _load_and_compare_lock_pair("custom_lock.json", p_lk, s_lk)
    assert any("alterato" in e for e in pair_errs)
    assert (
        _verify_prod_extra_lock("custom_lock.json", p_lk, root, extra_data, Path("tests")) is None
    )
    assert (
        _verify_prod_extra_lock("custom_lock.json", p_lk, root, {"files": {}}, Path("."))
        is not None
    )

    _, _, mm_del = _check_single_locked_entry(
        sb, sb.resolve(), "test_one.py", sha, set(), {"tests/test_one.py"}
    )
    assert mm_del == ["deleted_locked:tests/test_one.py"]

    pol_f = _build_lock_policy_factory(root, sb, allow_governance_overlay=True)
    assert pol_f("oracle_lock_holdout.json")("a") == ["overlaid_locked_holdout:a"]
    assert pol_f("governance_lock.json")("scripts/x.py") == []

    bad_prof = verify_sandbox_holdouts(root, sb, "builder", [], [])
    assert bad_prof["passed"] is False


def test_staging_overlay_and_frontend_sandbox_di(tmp_path: Path) -> None:
    repo = tmp_path / "app_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (repo / "nk_tracking" / "oracle_holdout" / "h.json").write_text("{}", encoding="utf-8")
    (repo / "src" / "main.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "package.json").write_text(
        json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8"
    )
    stg = repo / ".staging"
    (stg / "src").mkdir(parents=True)
    (stg / "src" / "staged.py").write_text("Y = 2\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps(["src/main.py"]), encoding="utf-8")

    with ShadowSandbox() as sb:
        ov, dels, stripped = prepare_staging_overlay(repo, stg, sb, "builder")
        assert "src/staged.py" in ov
        assert "src/main.py" in dels
        assert len(stripped) >= 1

    (repo / "e2e").mkdir()
    empty_e2e = evaluate_frontend_test_suite(
        repo,
        {},
        5.0,
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""),
        use_external_cache=False,
    )
    assert empty_e2e["passed"] is False
    (repo / "e2e" / "app.spec.ts").write_text("test('ok', () => {});\n", encoding="utf-8")
    bad_mut = evaluate_frontend_test_suite(
        repo,
        {},
        5.0,
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""),
        cmd_override=["npm", "install"],
        use_external_cache=False,
    )
    assert bad_mut["exit_code"] == 2
    ok_fe = evaluate_frontend_test_suite(
        repo,
        {},
        5.0,
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="ok", stderr=""),
        use_external_cache=False,
    )
    assert ok_fe["passed"] is True

    with FrontendShadowSandbox(repo, lane_id="fe_test_cov", overlay_staging=True) as fsb:
        out = fsb.run_command(
            ["npm", "test"],
            run_sub_fn=lambda *a, **k: SimpleNamespace(returncode=0, stdout="pass", stderr=""),
        )
        assert out.returncode == 0


def test_sandbox_fs_confinement_copy_pkg_and_c6_routes(tmp_path: Path) -> None:
    assert _truncate_utf8_bytes("abcdef", 0) == ""
    assert _truncate_utf8_bytes("éééé", 4)
    with pytest.raises(ValueError, match="sandbox_id"):
        _validate_sandbox_id("../bad")

    pkg_dir = tmp_path / "mypkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    entry = pkg_dir / "run.py"
    entry.write_text("print('hi')\n", encoding="utf-8")

    with ShadowSandbox() as sb:
        with pytest.raises(ValueError, match="vuoto"):
            _resolve_confined_sandbox_path(sb.sandbox_dir, "")
        with pytest.raises(ValueError, match="assoluto"):
            _resolve_confined_sandbox_path(sb.sandbox_dir, "C:/Windows/win.ini")
        with pytest.raises(ValueError, match="traversal"):
            _resolve_confined_sandbox_path(sb.sandbox_dir, "a/../b")
        rel_entry, py_roots = copy_script_package_context(sb, entry)
        assert rel_entry == "mypkg/run.py"
        assert len(py_roots) == 2
        assert _is_sandbox_cycle_dir(sb.sandbox_dir, sb.sandbox_dir.resolve()) is True
        assert _should_copy_child_pkg(tmp_path / "nope") is False


def test_sandbox_fs_playwright_c6_routes() -> None:
    cfg = build_playwright_c6_launch_config(19876)
    assert cfg["allowed_origin"] == "http://127.0.0.1:19876"
    with pytest.raises(ValueError, match="non valido"):
        build_playwright_c6_launch_config(9222)
    assert is_loopback_pinned_url("http://127.0.0.1:19876/api", 19876) is True
    assert is_loopback_pinned_url("http://user@127.0.0.1:19876/", 19876) is False

    events: List[str] = []

    class _FakeCtx:
        def route(self, _pat: str, handler: Any) -> None:
            handler(
                SimpleNamespace(
                    request=SimpleNamespace(url="http://127.0.0.1:19876/ok"),
                    continue_=lambda: events.append("cont"),
                    abort=lambda r: events.append(f"abort:{r}"),
                )
            )
            handler(
                SimpleNamespace(
                    request=SimpleNamespace(url="https://evil.example/"),
                    continue_=lambda: events.append("cont"),
                    abort=lambda r: events.append(f"abort:{r}"),
                )
            )

        def route_web_socket(self, _pat: str, handler: Any) -> None:
            handler(
                SimpleNamespace(
                    url="ws://127.0.0.1:19876/ws",
                    connect_to_server=lambda: events.append("ws_ok"),
                    close=lambda: events.append("ws_close"),
                )
            )
            handler(
                SimpleNamespace(
                    url="ws://evil.example/ws",
                    connect_to_server=lambda: events.append("ws_ok"),
                    close=lambda: events.append("ws_close"),
                )
            )

    configure_playwright_c6_context(_FakeCtx(), 19876)
    assert events == ["cont", "abort:blockedbyclient", "ws_ok", "ws_close"]


def test_holdout_ast_guard_control_flow_swallow_and_const_truthy() -> None:
    prod = (
        "def test_flow(x):\n"
        "    if x:\n"
        "        assert x > 0\n"
        "    else:\n"
        "        assert x <= 0\n"
        "    for i in [1, 2]:\n"
        "        assert i > 0\n"
    )
    sb_weak = (
        "def test_flow(x):\n"
        "    if False:\n"
        "        assert x > 0\n"
        "    while False:\n"
        "        assert x > 0\n"
        "    for i in []:\n"
        "        assert i > 0\n"
        "    try:\n"
        "        assert x > 0\n"
        "    except AssertionError:\n"
        "        pass\n"
        "    match x:\n"
        "        case 1:\n"
        "            assert isinstance(1, (int, str))\n"
        "        case _:\n"
        "            assert bool(1 if x else 2)\n"
        "    with ctx():\n"
        "        return\n"
    )
    viols = compare_test_file_anti_weakening(prod, sb_weak, "tests/test_flow.py")
    assert any("tautological_assert" in v for v in viols)
    assert any("assert_reduction" in v for v in viols)
    assert any(
        "syntax_error_prod" in v for v in compare_test_file_anti_weakening("def (:", "x=1", "a.py")
    )
    assert any(
        "syntax_error_sb" in v for v in compare_test_file_anti_weakening("x=1", "def (:", "a.py")
    )


def test_holdout_assets_missing_corrupt_and_external_app(tmp_path: Path) -> None:
    empty_sb = tmp_path / "empty_sb"
    empty_sb.mkdir()
    errs_miss = _check_required_holdout_assets(empty_sb)
    assert any("oracle_lock.json" in e for e in errs_miss)
    assert any("skill_golden_eval_set.json" in e for e in errs_miss)

    (empty_sb / "nk_tracking").mkdir()
    (empty_sb / "nk_tracking" / "oracle_lock.json").write_text("{corrupt", encoding="utf-8")
    assert any("JSON corrotto" in e for e in _check_required_holdout_assets(empty_sb))

    ext_app = tmp_path / "ext_app"
    ext_app.mkdir()
    (ext_app / "nk_project.json").write_text(json.dumps({"project_name": "ext"}), encoding="utf-8")
    (ext_app / "nk_tracking").mkdir()
    (ext_app / "nk_tracking" / "oracle_lock.json").write_text(
        json.dumps({"files": {}}), encoding="utf-8"
    )
    assert _is_external_app_repo(ext_app) is True
    assert _check_required_holdout_assets(ext_app) == []

    prod_empty = tmp_path / "prod_empty"
    sb_empty = tmp_path / "sb_empty"
    (prod_empty / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (sb_empty / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    empty_errs = _check_oracle_holdout_assets(prod_empty, sb_empty)
    assert any("vuota in produzione" in e for e in empty_errs)
    assert any("vuota in sandbox" in e for e in empty_errs)
    assert any(
        "mancante in sandbox" in e
        for e in _check_oracle_holdout_assets(prod_empty, tmp_path / "no_sb")
    )
