# -*- coding: utf-8 -*-
# [ROLE]: Versioned pure-stdlib Git pre-commit gate (Ruff + NK-CodeShape-v3.1).
"""Fail-closed Git pre-commit quality gate for staged Python blobs (pure stdlib)."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Sequence

_CODE_SHAPE_REL = "scripts/_internal/nk_common/code_shape.py"
_BASELINE_REL = "nk_tracking/arch_baseline.json"
_POLICY_REL = "nk_genome/configs/code_shape_policy.json"
_RUFF_CONFIG_REL = "ruff.toml"
_SHAPE_PREFIXES = ("scripts/", "tests/", ".githooks/", ".agents/workflows/")
_CRLF_EXEMPT_SUFFIXES = frozenset(
    {
        ".ps1",
        ".bat",
        ".cmd",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".pdf",
        ".zip",
        ".whl",
        ".pyc",
        ".exe",
        ".dll",
        ".sqlite",
        ".db",
        ".bin",
        ".gz",
        ".tar",
        ".webp",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".svgz",
        ".pyz",
    }
)
_ALLOWED_INDEX_MODES = frozenset({"100644", "100755"})
_SUBPROCESS_TIMEOUT_S = 120


def _is_reparse_point(st: os.stat_result) -> bool:
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    attrs = int(getattr(st, "st_file_attributes", 0))
    return stat.S_ISLNK(st.st_mode) or bool(attrs & reparse_flag)


def _check_no_reparse_to_root(candidate: Path, repo_root: Path) -> os.stat_result:
    abs_root = Path(os.path.abspath(str(repo_root)))
    abs_cand = Path(os.path.abspath(str(candidate)))
    norm_root = os.path.normcase(str(abs_root))
    cur = abs_cand
    leaf_stat: os.stat_result | None = None
    while True:
        try:
            st = os.lstat(cur)
        except OSError as exc:
            raise ValueError(f"Cannot lstat path component {cur}: {exc}") from exc
        if _is_reparse_point(st):
            raise ValueError(f"Reparse point or symlink rejected: {cur}")
        if leaf_stat is None:
            leaf_stat = st
        if os.path.normcase(str(cur)) == norm_root:
            break
        parent = cur.parent
        if parent == cur:
            raise ValueError(f"Path escapes repository root: {candidate}")
        cur = parent
    return leaf_stat


def _validate_repo_file(repo_root: Path, rel_posix: str) -> Path:
    candidate = repo_root / Path(*rel_posix.split("/"))
    st = _check_no_reparse_to_root(candidate, repo_root)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Required repo file is not a regular file: {rel_posix}")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(repo_root.resolve(strict=True)):
        raise ValueError(f"Required repo file escapes repository root: {rel_posix}")
    return resolved


def _normalize_staged_rel(raw: str) -> tuple[str, list[str]]:
    if not raw or "\x00" in raw or raw.startswith("-"):
        raise ValueError(f"Unsafe staged path rejected: {raw!r}")
    norm = raw.replace("\\", "/")
    if norm.startswith("/") or ":" in norm or ".." in norm.split("/"):
        raise ValueError(f"Staged path escapes repository root: {raw!r}")
    rel_parts = [part for part in norm.split("/") if part not in ("", ".")]
    rel_posix = "/".join(rel_parts)
    if not rel_parts or rel_posix.startswith("-"):
        raise ValueError(f"Unsafe normalized staged path rejected: {raw!r}")
    return rel_posix, rel_parts


def _validate_staged_path(raw: str, repo_root: Path) -> str:
    rel_posix, rel_parts = _normalize_staged_rel(raw)
    candidate = repo_root / Path(*rel_parts)
    st = _check_no_reparse_to_root(candidate, repo_root)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Staged path is not a regular non-symlink file: {rel_posix}")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(repo_root.resolve(strict=True)):
        raise ValueError(f"Resolved staged path escapes repository root: {rel_posix}")
    return rel_posix


def _build_safe_path(repo_root: Path) -> str:
    norm_root = os.path.normcase(os.path.abspath(str(repo_root)))
    raw_path = os.environ.get("PATH", "")
    kept: list[str] = []
    for entry in raw_path.split(os.pathsep):
        stripped = entry.strip(' "')
        if not stripped or stripped == ".":
            continue
        if os.path.normcase(os.path.abspath(stripped)) == norm_root:
            continue
        kept.append(entry)
    return os.pathsep.join(kept)


def _resolve_binary(name: str, repo_root: Path) -> str | None:
    safe_path = _build_safe_path(repo_root)
    if not safe_path:
        return None
    return shutil.which(name, path=safe_path)


def _resolve_git_bin(repo_root: Path) -> str:
    git_bin = _resolve_binary("git", repo_root)
    if not git_bin:
        raise RuntimeError("git executable not found in safe PATH.")
    return git_bin


def _resolve_ruff_cmd(repo_root: Path) -> list[str]:
    ruff_bin = _resolve_binary("ruff", repo_root)
    if ruff_bin:
        return [ruff_bin]
    if importlib.util.find_spec("ruff") is None:
        raise RuntimeError("ruff executable or module not found.")
    return [sys.executable, "-P", "-m", "ruff"]


def _in_shape_scope(rel_posix: str) -> bool:
    low = rel_posix.lower()
    if low.startswith(_SHAPE_PREFIXES):
        return True
    return "/" not in low and low.startswith("cabina") and low.endswith(".py")


def _is_crlf_checked_path(rel_posix: str) -> bool:
    return Path(rel_posix).suffix.lower() not in _CRLF_EXEMPT_SUFFIXES


def _check_blob_lf(rel_posix: str, blob: bytes) -> None:
    if not _is_crlf_checked_path(rel_posix) or b"\x00" in blob[:8192]:
        return
    if b"\r\n" in blob:
        raise ValueError(f"CRLF line endings rejected in staged index blob: {rel_posix}")


def _collect_staged_files(repo_root: Path, git_bin: str) -> list[str]:
    cmd = [git_bin, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"]
    proc = subprocess.run(
        cmd,
        cwd=repo_root,
        capture_output=True,
        check=False,
        timeout=_SUBPROCESS_TIMEOUT_S,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git diff --cached failed (rc={proc.returncode}): {err}")
    staged: list[str] = []
    for chunk in proc.stdout.split(b"\x00"):
        if not chunk:
            continue
        raw_path = chunk.decode("utf-8", errors="strict")
        staged.append(_validate_staged_path(raw_path, repo_root))
    return list(dict.fromkeys(staged))


def _parse_stage_entry(chunk: bytes) -> str:
    text = chunk.decode("utf-8", errors="strict")
    meta, sep, raw_path = text.partition("\t")
    if not sep:
        raise RuntimeError(f"Malformed git ls-files --stage entry: {text!r}")
    parts = meta.split()
    if len(parts) != 3:
        raise RuntimeError(f"Malformed git index metadata: {meta!r}")
    mode, _, stage_num = parts
    if mode not in _ALLOWED_INDEX_MODES:
        raise ValueError(f"Unsafe staged git mode {mode!r} for {raw_path!r}")
    if stage_num != "0":
        raise ValueError(f"Unmerged git index stage {stage_num!r} for {raw_path!r}")
    return raw_path


def _verify_staged_modes(repo_root: Path, git_bin: str, py_files: Sequence[str]) -> None:
    cmd = [git_bin, "ls-files", "--stage", "-z", "--", *py_files]
    proc = subprocess.run(
        cmd,
        cwd=repo_root,
        capture_output=True,
        check=False,
        timeout=_SUBPROCESS_TIMEOUT_S,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git ls-files --stage failed (rc={proc.returncode}): {err}")
    seen: set[str] = set()
    for chunk in proc.stdout.split(b"\x00"):
        if chunk:
            seen.add(_parse_stage_entry(chunk))
    missing = [rel for rel in py_files if rel not in seen]
    if missing:
        raise RuntimeError(f"Missing staged index entry for: {', '.join(missing)}")


def _read_staged_blob(repo_root: Path, git_bin: str, rel: str) -> bytes:
    proc = subprocess.run(
        [git_bin, "show", f":{rel}"],
        cwd=repo_root,
        capture_output=True,
        check=False,
        timeout=_SUBPROCESS_TIMEOUT_S,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git show :{rel} failed (rc={proc.returncode}): {err}")
    return proc.stdout


def _inspect_staged_blobs(
    repo_root: Path, git_bin: str, staged_files: Sequence[str]
) -> dict[str, bytes]:
    py_blobs: dict[str, bytes] = {}
    for rel in staged_files:
        is_py = rel.lower().endswith(".py")
        if not is_py and not _is_crlf_checked_path(rel):
            continue
        blob = _read_staged_blob(repo_root, git_bin, rel)
        _check_blob_lf(rel, blob)
        if is_py:
            py_blobs[rel] = blob
    return py_blobs


def _materialize_staged_blobs(py_blobs: dict[str, bytes], work_dir: Path) -> None:
    work_resolved = work_dir.resolve(strict=True)
    for rel, content in py_blobs.items():
        dest = work_dir / Path(*rel.split("/"))
        if not dest.resolve(strict=False).is_relative_to(work_resolved):
            raise ValueError(f"Materialized path escapes temp dir: {rel}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)


def _run_step(label: str, cmd: Sequence[str], cwd: Path) -> int:
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=_SUBPROCESS_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"[pre-commit] {label} failed to execute: {exc}\n")
        return 1
    if proc.returncode != 0:
        sys.stderr.write(f"[pre-commit] {label} failed (rc={proc.returncode}).\n")
        if proc.stdout:
            sys.stderr.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        return 1
    return 0


def _run_ruff_gates(repo_root: Path, work_dir: Path, py_files: Sequence[str]) -> int:
    try:
        ruff_cfg = _validate_repo_file(repo_root, _RUFF_CONFIG_REL)
        ruff_cmd = _resolve_ruff_cmd(repo_root)
    except (RuntimeError, ValueError) as exc:
        sys.stderr.write(f"[pre-commit] {exc}\n")
        return 1
    check_cmd = [*ruff_cmd, "check", "--config", str(ruff_cfg), "--", *py_files]
    if _run_step("ruff check", check_cmd, work_dir) != 0:
        return 1
    fmt_cmd = [*ruff_cmd, "format", "--check", "--config", str(ruff_cfg), "--", *py_files]
    return _run_step("ruff format --check", fmt_cmd, work_dir)


def _run_code_shape_gates(repo_root: Path, work_dir: Path, py_files: Sequence[str]) -> int:
    scoped = [rel for rel in py_files if _in_shape_scope(rel)]
    if not scoped:
        return 0
    try:
        code_shape_path = _validate_repo_file(repo_root, _CODE_SHAPE_REL)
        baseline_path = _validate_repo_file(repo_root, _BASELINE_REL)
        policy_path = _validate_repo_file(repo_root, _POLICY_REL)
    except ValueError as exc:
        sys.stderr.write(f"[pre-commit] {exc}\n")
        return 1
    work_root = work_dir.resolve(strict=True)
    for rel in scoped:
        cmd = [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(code_shape_path),
            f"--single-file={rel}",
            f"--baseline={baseline_path}",
            f"--policy={policy_path}",
            f"--root={work_root}",
            "--profile=control-plane",
        ]
        if _run_step(f"code_shape ({rel})", cmd, work_root) != 0:
            return 1
    return 0


def main() -> int:
    """Validate staged index blobs (LF, Ruff, and NK-CodeShape-v3.1)."""
    repo_root = Path(__file__).resolve().parents[1]
    try:
        git_bin = _resolve_git_bin(repo_root)
        staged_files = _collect_staged_files(repo_root, git_bin)
        if not staged_files:
            return 0
        _verify_staged_modes(repo_root, git_bin, staged_files)
        py_blobs = _inspect_staged_blobs(repo_root, git_bin, staged_files)
    except (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError, ValueError) as exc:
        sys.stderr.write(f"[pre-commit] {exc}\n")
        return 1
    if not py_blobs:
        return 0
    py_files = list(py_blobs)
    with tempfile.TemporaryDirectory(prefix="nk_precommit_") as tmp_dir:
        work_dir = Path(tmp_dir).resolve(strict=True)
        try:
            _materialize_staged_blobs(py_blobs, work_dir)
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"[pre-commit] {exc}\n")
            return 1
        if _run_ruff_gates(repo_root, work_dir, py_files) != 0:
            return 1
        return _run_code_shape_gates(repo_root, work_dir, py_files)


__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
