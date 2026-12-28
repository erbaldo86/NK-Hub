# -*- coding: utf-8 -*-
"""Tests for .githooks/pre_commit_gate.py (path safety, staged blobs, renames, modes)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_GATE_PATH = _REPO_ROOT / ".githooks" / "pre_commit_gate.py"
_CLEAN_MODULE = (
    "# [ROLE]: Clean sample module for pre-commit gate tests.\n"
    '"""Clean sample module."""\n\n'
    "\n"
    "def add(left: int, right: int) -> int:\n"
    '    """Return sum of two integers."""\n'
    "    return left + right\n\n\n"
    '__all__ = ["add"]\n'
)
_GOLFED_MODULE = (
    "# [ROLE]: Golfed sample module for pre-commit gate tests.\n"
    '"""Golfed sample module."""\n\n'
    "\n"
    "def bad(val: int) -> int:\n"
    "    a = val + 1; b = a + 2; return b\n\n\n"
    '__all__ = ["bad"]\n'
)
_DEEP_NESTING_MODULE = (
    "# [ROLE]: Deep nesting sample module for code_shape tests.\n"
    '"""Deep nesting module that passes Ruff but fails CS-MAX-NESTING."""\n\n'
    "\n"
    "def deep(flag_a: bool, flag_b: bool, flag_c: bool, flag_d: bool, flag_e: bool) -> int:\n"
    '    """Exceed max nesting depth of 4."""\n'
    "    if flag_a:\n"
    "        if flag_b:\n"
    "            if flag_c:\n"
    "                if flag_d:\n"
    "                    if flag_e:\n"
    "                        return 1\n"
    "    return 0\n\n\n"
    '__all__ = ["deep"]\n'
)


def _load_gate_module(path: Path = _GATE_PATH, name: str = "pre_commit_gate_mod") -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_git(repo: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        check=True,
    )


def _init_gate_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _run_git(repo, "init")
    _run_git(repo, "config", "user.name", "Test User")
    _run_git(repo, "config", "user.email", "test@example.com")
    _run_git(repo, "config", "core.autocrlf", "false")
    hooks_dir = repo / ".githooks"
    hooks_dir.mkdir()
    shutil.copy2(_GATE_PATH, hooks_dir / "pre_commit_gate.py")
    shutil.copy2(_REPO_ROOT / "ruff.toml", repo / "ruff.toml")
    preset_dst = repo / "nk_genome" / "configs" / "presets" / "ruff_nk_v3.toml"
    preset_dst.parent.mkdir(parents=True)
    shutil.copy2(_REPO_ROOT / "nk_genome" / "configs" / "presets" / "ruff_nk_v3.toml", preset_dst)
    policy_dst = repo / "nk_genome" / "configs" / "code_shape_policy.json"
    shutil.copy2(_REPO_ROOT / "nk_genome" / "configs" / "code_shape_policy.json", policy_dst)
    baseline_dst = repo / "nk_tracking" / "arch_baseline.json"
    baseline_dst.parent.mkdir(parents=True)
    baseline_payload = {"schema_version": "nk-code-shape-v3.1", "profile": "control-plane"}
    baseline_payload["files"] = {}
    baseline_dst.write_text(json.dumps(baseline_payload), encoding="utf-8", newline="\n")
    cs_dir = repo / "scripts" / "_internal" / "nk_common"
    cs_dir.mkdir(parents=True)
    shutil.copy2(_REPO_ROOT / "scripts" / "_internal" / "nk_common" / "code_shape.py", cs_dir)
    shutil.copy2(
        _REPO_ROOT / "scripts" / "_internal" / "nk_common" / "code_shape_metrics.py", cs_dir
    )
    return repo


def _run_gate_cli(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-B", str(repo / ".githooks" / "pre_commit_gate.py")],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _fake_stat(mode: int, attrs: int = 0) -> Any:
    return SimpleNamespace(st_mode=mode, st_file_attributes=attrs)


@pytest.mark.fast
@pytest.mark.parametrize(
    "raw_path",
    [
        "",
        "-flag",
        "--check.py",
        "./--check.py",
        "..\\x.py",
        "scripts/../x.py",
        "/abs.py",
        "a:ads.py",
        "a\x00b.py",
    ],
)
def test_validate_staged_path_rejects_unsafe_inputs(tmp_path: Path, raw_path: str) -> None:
    gate = _load_gate_module()
    with pytest.raises(ValueError):
        gate._validate_staged_path(raw_path, tmp_path)


@pytest.mark.fast
def test_validate_staged_path_rejects_non_regular_and_missing(tmp_path: Path) -> None:
    gate = _load_gate_module()
    folder = tmp_path / "pkg"
    folder.mkdir()
    with pytest.raises(ValueError):
        gate._validate_staged_path("pkg", tmp_path)
    with pytest.raises(ValueError):
        gate._validate_staged_path("missing.py", tmp_path)


@pytest.mark.fast
def test_validate_staged_path_rejects_ancestor_reparse_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _load_gate_module()
    target = tmp_path / "scripts" / "mod.py"
    target.parent.mkdir(parents=True)
    target.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    real_lstat = os.lstat
    blocked = os.path.normcase(os.path.abspath(str(target.parent)))

    def fake_lstat(path: Any) -> Any:
        if os.path.normcase(os.path.abspath(str(path))) == blocked:
            return _fake_stat(stat.S_IFDIR, attrs=0x400)
        return real_lstat(path)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="Reparse point"):
        gate._validate_staged_path("scripts/mod.py", tmp_path)


@pytest.mark.fast
def test_validate_staged_path_rejects_resolved_outside_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _load_gate_module()
    repo = tmp_path / "repo"
    target = repo / "scripts" / "mod.py"
    target.parent.mkdir(parents=True)
    target.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    outside = tmp_path / "outside.py"
    outside.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    real_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        if self == target:
            return outside
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    with pytest.raises(ValueError, match="escapes repository root"):
        gate._validate_staged_path("scripts/mod.py", repo)


@pytest.mark.fast
def test_validate_repo_file_rejects_ancestor_reparse_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _load_gate_module()
    cfg = tmp_path / "nk_genome" / "configs" / "code_shape_policy.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{}", encoding="utf-8", newline="\n")
    real_lstat = os.lstat
    blocked = os.path.normcase(os.path.abspath(str(cfg.parent)))

    def fake_lstat(path: Any) -> Any:
        if os.path.normcase(os.path.abspath(str(path))) == blocked:
            return _fake_stat(stat.S_IFDIR, attrs=0x400)
        return real_lstat(path)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="Reparse point"):
        gate._validate_repo_file(tmp_path, "nk_genome/configs/code_shape_policy.json")


@pytest.mark.fast
def test_shape_prefix_match_is_case_insensitive() -> None:
    gate = _load_gate_module()
    assert gate._in_shape_scope("Scripts/foo.py") is True
    assert gate._in_shape_scope("TESTS/bar.py") is True
    assert gate._in_shape_scope("scripts/a.py") is True
    assert gate._in_shape_scope("tests/b.py") is True
    assert gate._in_shape_scope(".githooks/pre_commit_gate.py") is True
    assert gate._in_shape_scope(".agents/workflows/nk_wave_dispatch.py") is True
    assert gate._in_shape_scope("cabina.py") is True
    assert gate._in_shape_scope("cabina_sub/x.py") is False
    assert gate._in_shape_scope("other.py") is False
    assert gate._in_shape_scope("docs/a.py") is False
    assert gate._in_shape_scope("myscripts/a.py") is False


@pytest.mark.fast
def test_build_safe_path_excludes_empty_dot_and_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _load_gate_module()
    repo = tmp_path / "repo"
    repo.mkdir()
    safe_dir = tmp_path / "bin"
    safe_dir.mkdir()
    raw = os.pathsep.join(["", ".", str(repo), f"{repo}{os.sep}", str(safe_dir)])
    monkeypatch.setenv("PATH", raw)
    assert gate._build_safe_path(repo) == str(safe_dir)


@pytest.mark.fast
def test_resolve_git_bin_fails_closed_when_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _load_gate_module()
    monkeypatch.setattr(shutil, "which", lambda _name, path=None: None)
    with pytest.raises(RuntimeError, match="git executable not found"):
        gate._resolve_git_bin(tmp_path)


@pytest.mark.fast
def test_main_returns_zero_when_no_staged_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks_dir = tmp_path / ".githooks"
    hooks_dir.mkdir()
    gate_copy = hooks_dir / "pre_commit_gate.py"
    shutil.copy2(_GATE_PATH, gate_copy)
    gate = _load_gate_module(gate_copy, name="pre_commit_gate_empty")

    def fake_run(cmd: Any, **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert "--diff-filter=ACMR" in cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert gate.main() == 0


@pytest.mark.fast
def test_main_fails_closed_when_ruff_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks_dir = tmp_path / ".githooks"
    hooks_dir.mkdir()
    gate_copy = hooks_dir / "pre_commit_gate.py"
    shutil.copy2(_GATE_PATH, gate_copy)
    (tmp_path / "ruff.toml").write_text("", encoding="utf-8", newline="\n")
    mod = tmp_path / "sample.py"
    mod.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    gate = _load_gate_module(gate_copy, name="pre_commit_gate_no_ruff")

    monkeypatch.setattr(
        gate,
        "_resolve_binary",
        lambda name, _root: "git" if name == "git" else None,
    )

    def fake_run(cmd: Any, **_kwargs: Any) -> Any:
        if cmd[1:3] == ["diff", "--cached"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=b"sample.py\x00", stderr=b"")
        if cmd[1:3] == ["ls-files", "--stage"]:
            entry = b"100644 deadbeef 0\tsample.py\x00"
            return subprocess.CompletedProcess(cmd, 0, stdout=entry, stderr=b"")
        if cmd[1] == "show":
            return subprocess.CompletedProcess(cmd, 0, stdout=_CLEAN_MODULE.encode(), stderr=b"")
        raise FileNotFoundError("ruff not found")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert gate.main() == 1


@pytest.mark.fast
@pytest.mark.parametrize(
    "entry",
    [
        b"120000 deadbeef 0\tsample.py\x00",
        b"160000 deadbeef 0\tsample.py\x00",
        b"100644 deadbeef 1\tsample.py\x00",
    ],
)
def test_verify_staged_modes_rejects_bad_mode_or_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: bytes
) -> None:
    gate = _load_gate_module()
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=entry, stderr=b""),
    )
    with pytest.raises(ValueError):
        gate._verify_staged_modes(tmp_path, "git", ["sample.py"])


@pytest.mark.integration
def test_repo_clean_staged_py_passes(tmp_path: Path) -> None:
    repo = _init_gate_repo(tmp_path)
    target = repo / "scripts" / "clean_mod.py"
    target.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    _run_git(repo, "add", "scripts/clean_mod.py")
    proc = _run_gate_cli(repo)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.integration
def test_repo_rename_with_golfing_fails(tmp_path: Path) -> None:
    repo = _init_gate_repo(tmp_path)
    lines = [
        "# [ROLE]: Rename fixture module.",
        '"""Rename fixture module."""',
        "",
        "",
        "def compute(base: int) -> int:",
        '    """Compute deterministic value."""',
        "    step_one = base + 1",
        "    step_two = step_one + 1",
        "    step_three = step_two + 1",
        "    step_four = step_three + 1",
        "    step_five = step_four + 1",
        "    step_six = step_five + 1",
        "    return step_six",
        "",
        "",
        '__all__ = ["compute"]',
        "",
    ]
    orig = repo / "scripts" / "orig.py"
    orig.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    _run_git(repo, "add", "scripts/orig.py")
    _run_git(repo, "commit", "-m", "init")
    _run_git(repo, "mv", "scripts/orig.py", "scripts/moved.py")
    moved = repo / "scripts" / "moved.py"
    lines[12] = "    a = step_six + 1; return a"
    moved.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    _run_git(repo, "add", "scripts/moved.py")
    status = _run_git(repo, "diff", "--cached", "--name-status").stdout.decode("utf-8")
    assert status.startswith("R"), f"Expected rename status, got {status!r}"
    proc = _run_gate_cli(repo)
    assert proc.returncode == 1
    assert "moved.py" in proc.stderr


@pytest.mark.integration
def test_repo_partial_staging_bypass_blocked_ruff(tmp_path: Path) -> None:
    repo = _init_gate_repo(tmp_path)
    target = repo / "scripts" / "partial.py"
    target.write_text(_GOLFED_MODULE, encoding="utf-8", newline="\n")
    _run_git(repo, "add", "scripts/partial.py")
    target.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    proc = _run_gate_cli(repo)
    assert proc.returncode == 1
    assert "partial.py" in proc.stderr


@pytest.mark.integration
def test_repo_partial_staging_bypass_blocked_code_shape(tmp_path: Path) -> None:
    repo = _init_gate_repo(tmp_path)
    target = repo / "scripts" / "deep_mod.py"
    target.write_text(_DEEP_NESTING_MODULE, encoding="utf-8", newline="\n")
    _run_git(repo, "add", "scripts/deep_mod.py")
    target.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    proc = _run_gate_cli(repo)
    assert proc.returncode == 1
    assert "CS-MAX-NESTING" in proc.stderr


@pytest.mark.integration
def test_repo_staged_symlink_mode_120000_rejected(tmp_path: Path) -> None:
    repo = _init_gate_repo(tmp_path)
    link_path = repo / "scripts" / "fake_link.py"
    link_path.write_text(_CLEAN_MODULE, encoding="utf-8", newline="\n")
    hash_proc = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=repo,
        input=b"clean_mod.py",
        capture_output=True,
        check=True,
    )
    sha = hash_proc.stdout.decode("utf-8").strip()
    _run_git(repo, "update-index", "--add", "--cacheinfo", f"120000,{sha},scripts/fake_link.py")
    proc = _run_gate_cli(repo)
    assert proc.returncode == 1
    assert "120000" in proc.stderr


@pytest.mark.integration
def test_repo_staged_crlf_blob_blocked_and_ps1_allowed(tmp_path: Path) -> None:
    repo = _init_gate_repo(tmp_path)
    note = repo / "notes.md"
    note.write_bytes(b"line1\r\nline2\r\n")
    _run_git(repo, "add", "notes.md")
    note.write_bytes(b"line1\nline2\n")
    proc = _run_gate_cli(repo)
    assert proc.returncode == 1
    assert "CRLF" in proc.stderr
    assert "notes.md" in proc.stderr

    _run_git(repo, "reset", "HEAD", "--", "notes.md")
    ps1 = repo / "helper.ps1"
    ps1.write_bytes(b"Write-Output 'ok'\r\n")
    _run_git(repo, "add", "helper.ps1")
    proc_ps1 = _run_gate_cli(repo)
    assert proc_ps1.returncode == 0, proc_ps1.stderr
