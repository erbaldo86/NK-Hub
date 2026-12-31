# [ROLE] Fast tests for multi-layout scan discovery and scan_dirs overrides in code_shape.
"""Zero-mock tests for OPT-07 multi-layout control-plane discovery and _iter_repo guards."""

from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path

import pytest

_HUB_ROOT = Path(__file__).resolve().parent.parent
if str(_HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_HUB_ROOT / "scripts"))

from _internal.nk_common import code_shape as cs

_CLEAN_HDR = '# [ROLE] Sample clean module.\n"""Docstring."""\n\n__all__ = ["x"]\n\n'


def _write_py(path: Path, body: str = "x = 1\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_CLEAN_HDR + body, encoding="utf-8", newline="\n")
    return path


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


@pytest.mark.fast
def test_control_plane_fallback_empty_and_hub_root(tmp_path: Path) -> None:
    assert cs._resolve_scan_dirs(tmp_path, "control-plane") == ("scripts", "tests")
    (tmp_path / "notes.txt").write_text("hi\n", encoding="utf-8")
    _write_py(tmp_path / "other.py")
    assert cs._resolve_scan_dirs(tmp_path, "control-plane") == ("scripts", "tests")
    assert cs._resolve_scan_dirs(_HUB_ROOT, "control-plane") == (
        "scripts",
        "tests",
        ".githooks/pre_commit_gate.py",
        ".agents/workflows/nk_wave_dispatch.py",
    )


@pytest.mark.fast
def test_control_plane_autodiscovers_src_tests_and_sorted_build_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_py(tmp_path / "src" / "pkg" / "mod.py")
    _write_py(tmp_path / "tests" / "test_mod.py", "def test_ok():\n    assert 1\n")
    _write_py(tmp_path / "build_z.py")
    _write_py(tmp_path / "build_a.py")
    _write_py(tmp_path / "other.py")
    reparse_build = _write_py(tmp_path / "build_link.py")
    (tmp_path / "build_dir.py").mkdir()

    real_is_reparse = cs._is_reparse
    monkeypatch.setattr(cs, "_is_reparse", lambda p: Path(p) == reparse_build or real_is_reparse(p))
    dirs = cs._resolve_scan_dirs(tmp_path, "control-plane")
    assert dirs == ("src", "tests", "build_a.py", "build_z.py")

    reps = cs._iter_repo(tmp_path, dirs, cs.DEFAULT_POLICY, "control-plane")
    assert [r["file_path"] for r in reps] == [
        "src/pkg/mod.py",
        "tests/test_mod.py",
        "build_a.py",
        "build_z.py",
    ]

    (tmp_path / "scripts").mkdir()
    assert cs._resolve_scan_dirs(tmp_path, "control-plane") == ("scripts", "src", "tests")


@pytest.mark.fast
def test_control_plane_autodiscovers_mcp_app_and_cabina_core(tmp_path: Path) -> None:
    _write_py(tmp_path / "cabina_core" / "engine.py")
    _write_py(tmp_path / "mcp_app" / "server.py")
    assert cs._resolve_scan_dirs(tmp_path, "control-plane") == ("mcp_app", "cabina_core")

    _write_py(tmp_path / "tests" / "test_core.py", "def test_ok():\n    assert 1\n")
    _write_py(tmp_path / "src" / "common.py")
    assert cs._resolve_scan_dirs(tmp_path, "control-plane") == (
        "src",
        "mcp_app",
        "cabina_core",
        "tests",
    )

    _write_py(tmp_path / "scripts" / "cli.py")
    assert cs._resolve_scan_dirs(tmp_path, "control-plane") == (
        "scripts",
        "src",
        "mcp_app",
        "cabina_core",
        "tests",
    )


@pytest.mark.fast
def test_control_plane_discovers_and_catches_cabina_githooks_and_workflows(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    golfed = "def bad(x: int) -> int:\n    a = x + 1; return a\n"
    _write_py(tmp_path / "cabina_core" / "engine.py")
    _write_py(tmp_path / "tests" / "test_engine.py", "def test_ok():\n    assert 1\n")
    _write_py(tmp_path / "cabina_cli.py", golfed)
    _write_py(tmp_path / ".githooks" / "pre_commit_gate.py", golfed)
    _write_py(tmp_path / ".agents" / "workflows" / "nk_wave_dispatch.py", golfed)
    dirs = cs._resolve_scan_dirs(tmp_path, "control-plane")
    assert dirs == (
        "cabina_core",
        "tests",
        "cabina_cli.py",
        ".githooks/pre_commit_gate.py",
        ".agents/workflows/nk_wave_dispatch.py",
    )
    assert (
        cs.main(["--check", "--root", str(tmp_path), "--profile", "control-plane", "--json"]) == 1
    )
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["checked_files"] == 5
    flagged = {r["file_path"] for r in out["regressions"]}
    assert flagged == {
        "cabina_cli.py",
        ".githooks/pre_commit_gate.py",
        ".agents/workflows/nk_wave_dispatch.py",
    }


@pytest.mark.fast
def test_scan_dirs_override_dedup_and_rejects_invalid_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    _write_py(root / "custom_pkg" / "mod.py")
    _write_py(root / "sub" / "entry.py")
    _write_py(root / "root_tool.py")
    reparse_file = _write_py(root / "reparse_tool.py")
    _write_py(root / "src" / "ignored.py")
    _write_py(root / "build_ignored.py")
    (root / "notes.txt").write_text("not python\n", encoding="utf-8")
    (root / "fake_dir.py").mkdir()
    _write_py(outside / "escape.py")
    reparse_dir = root / "link_dir"
    _create_dir_reparse(reparse_dir, outside)

    try:
        real_is_reparse = cs._is_reparse
        monkeypatch.setattr(
            cs, "_is_reparse", lambda p: Path(p) == reparse_file or real_is_reparse(p)
        )
        raw_entries = [
            "../outside/escape.py",
            "../outside",
            "/abs/path.py",
            "C:/abs/path.py",
            "root_tool.py:stream",
            "custom_pkg:ads",
            "root\x00.py",
            "./root_tool.py",
            "root_tool.py/",
            "missing_dir",
            "missing.py",
            "notes.txt",
            "fake_dir.py",
            "link_dir/escape.py",
            "link_dir",
            "reparse_tool.py",
            123,
            None,
            ["custom_pkg"],
            {},
            "custom_pkg/",
            "sub\\entry.py",
            "root_tool.py",
            "custom_pkg",
            "root_tool.py",
        ]
        cfg = {"code_shape": {"scan_dirs": raw_entries}}
        (root / "nk_project.json").write_text(json.dumps(cfg), encoding="utf-8")
        assert cs._resolve_scan_dirs(root, "control-plane") == (
            "custom_pkg",
            "sub/entry.py",
            "root_tool.py",
        )

        for bad_scan in ("custom_pkg", {"dir": "custom_pkg"}, 42, None, [], ["../outside"]):
            cfg = {"code_shape": {"scan_dirs": bad_scan}}
            (root / "nk_project.json").write_text(json.dumps(cfg), encoding="utf-8")
            assert cs._resolve_scan_dirs(root, "control-plane") == ("src", "build_ignored.py")

        cfg = {"code_shape": {"scan_dirs": ["root_tool.py"]}}
        (root / "nk_project.json").write_text(json.dumps(cfg), encoding="utf-8")
        assert cs._resolve_scan_dirs(root, "app-repo") == ("src",)
    finally:
        _remove_dir_reparse(reparse_dir)


@pytest.mark.fast
def test_iter_repo_single_file_dedup_and_reparse_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    _write_py(root / "pkg" / "alpha.py")
    _write_py(root / "pkg" / "nested" / "beta.py")
    _write_py(root / "standalone.py")
    _write_py(root / "pkg" / ".venv" / "skip.py")
    _write_py(root / "pkg" / "__pycache__" / "skip.py")
    (root / "notes.txt").write_text("txt\n", encoding="utf-8")
    _write_py(root / "UPPER.PY")
    reparse_single = _write_py(root / "reparse_single.py")
    reparse_inner = _write_py(root / "pkg" / "reparse_inner.py")
    _write_py(outside / "escape.py")
    _write_py(outside / "dir_mod.py")
    inner_link = root / "pkg" / "link_sub"
    direct_link = root / "link_root"
    _create_dir_reparse(inner_link, outside)
    _create_dir_reparse(direct_link, outside)

    try:
        real_is_reparse = cs._is_reparse
        blocked = {reparse_single, reparse_inner}
        monkeypatch.setattr(cs, "_is_reparse", lambda p: Path(p) in blocked or real_is_reparse(p))
        dirs = (
            "pkg",
            "pkg/alpha.py",
            "standalone.py",
            "pkg/alpha.py",
            "notes.txt",
            "UPPER.PY",
            "reparse_single.py",
            "link_root",
            "../outside/escape.py",
            "../outside",
            "missing.py",
        )
        reps = cs._iter_repo(root, dirs, cs.DEFAULT_POLICY, "control-plane")
        assert [r["file_path"] for r in reps] == [
            "pkg/alpha.py",
            "pkg/nested/beta.py",
            "standalone.py",
        ]
    finally:
        _remove_dir_reparse(inner_link)
        _remove_dir_reparse(direct_link)


@pytest.mark.fast
def test_cli_check_multilayout_and_override(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    _write_py(tmp_path / "src" / "app_mod.py")
    _write_py(tmp_path / "tests" / "test_app.py", "def test_ok():\n    assert 1\n")
    _write_py(tmp_path / "build_pkg.py")
    cli_args = ["--check", "--root", str(tmp_path), "--profile", "control-plane", "--json"]
    assert cs.main(cli_args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["checked_files"] == 3

    cfg = {"code_shape": {"scan_dirs": ["build_pkg.py", "src"]}}
    (tmp_path / "nk_project.json").write_text(json.dumps(cfg), encoding="utf-8")
    cli_args = ["--check", "--root", str(tmp_path), "--profile", "control-plane", "--json"]
    assert cs.main(cli_args) == 0
    ovr = json.loads(capsys.readouterr().out)
    assert ovr["ok"] is True and ovr["checked_files"] == 2


@pytest.mark.fast
def test_reparse_scripts_dir_still_discovers_build_files(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    ext_scripts = tmp_path / "ext_scripts"
    _write_py(ext_scripts / "ext.py")
    _write_py(root / "build_ok.py")
    scripts_link = root / "scripts"
    _create_dir_reparse(scripts_link, ext_scripts)
    try:
        dirs = cs._resolve_scan_dirs(root, "control-plane")
        assert dirs == ("build_ok.py",)
        reps = cs._iter_repo(root, dirs, cs.DEFAULT_POLICY, "control-plane")
        assert [r["file_path"] for r in reps] == ["build_ok.py"]
    finally:
        _remove_dir_reparse(scripts_link)


@pytest.mark.fast
def test_iter_repo_blocks_traversal_before_walk_and_skips_upper_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    _write_py(outside / "escape.py")
    _write_py(root / "pkg" / "ok.py")
    _write_py(root / "pkg" / ".VENV" / "skip1.py")
    _write_py(root / "pkg" / ".STAGING" / "skip2.py")
    _write_py(root / "pkg" / "__PYCACHE__" / "skip3.py")

    walked: list[Path] = []
    real_walk = cs._walk_py

    def _spy_walk(base: Path) -> list[Path]:
        walked.append(base)
        return real_walk(base)

    monkeypatch.setattr(cs, "_walk_py", _spy_walk)
    assert cs._iter_repo(root, ("../outside",), cs.DEFAULT_POLICY, "control-plane") == []
    assert walked == []

    reps = cs._iter_repo(root, ("pkg",), cs.DEFAULT_POLICY, "control-plane")
    assert [r["file_path"] for r in reps] == ["pkg/ok.py"]
    assert walked == [root / "pkg"]


def _parse_code_shape() -> tuple[str, ast.Module]:
    cs_path = Path(cs.__file__)
    src = cs_path.read_text("utf-8")
    return src, ast.parse(src, filename=str(cs_path))


def _import_from_names(stmts: list[ast.stmt]) -> list[str]:
    return [a.name for n in stmts if isinstance(n, ast.ImportFrom) for a in n.names]


@pytest.mark.fast
def test_code_shape_line_budget_and_literal_all() -> None:
    src, tree = _parse_code_shape()
    assert len(src.splitlines()) < 500
    all_nodes = [
        n.value
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets)
    ]
    assert len(all_nodes) == 1
    node = all_nodes[0]
    assert isinstance(node, ast.List)
    items = [elt.value for elt in node.elts if isinstance(elt, ast.Constant)]
    assert len(items) == 16
    assert len(items) == len(node.elts)
    assert all(isinstance(x, str) for x in items)


@pytest.mark.fast
def test_code_shape_explicit_imports_no_star() -> None:
    _, tree = _parse_code_shape()
    in_hub_ifs = [
        n
        for n in tree.body
        if isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "_IN_HUB"
    ]
    assert len(in_hub_ifs) == 1
    hub_names = _import_from_names(in_hub_ifs[0].body)
    standalone_names = _import_from_names(in_hub_ifs[0].orelse)
    assert "*" not in hub_names
    assert "*" not in standalone_names
    assert set(hub_names) == set(standalone_names)
    assert len(set(hub_names)) == 16


@pytest.mark.fast
def test_evaluate_baseline_ratchet_case_sensitive_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs.os, "name", "posix")
    v = {"rule_id": "CS-COGC", "symbol_name": "f", "line_number": 1, "message": "cogc 16 > 15."}
    rep = {"file_path": "scripts/Mod.py", "lines": 10, "max_cogc": 16, "violations": [v]}
    base_exact = {"files": {"scripts/Mod.py": {"lines": 10, "max_cogc": 16, "violations": [v]}}}
    assert cs.evaluate_baseline_ratchet(rep, base_exact)["ok"] is True

    base_lower = {"files": {"scripts/mod.py": {"lines": 10, "max_cogc": 16, "violations": [v]}}}
    res_miss = cs.evaluate_baseline_ratchet(rep, base_lower)
    assert res_miss["ok"] is False and len(res_miss["regressions"]) == 1

    monkeypatch.setattr(cs.os, "name", "nt")
    assert cs.evaluate_baseline_ratchet(rep, base_lower)["ok"] is True
