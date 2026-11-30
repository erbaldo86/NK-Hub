"""Helper di mirroring NVMe, filtri reparse e popolamento base per ShadowSandbox."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable, List, Optional

from _internal.nk_common.isolated_test_runner import _MIRROR_DIRS, _is_reparse_entry
from _internal.nk_common.lane_paths import is_lane_container_entry
from _internal.nk_common.nvme_mirror_helpers import (
    _ROOT_ALLOWED_SUFFIXES,
    _ROOT_FILES,
    _is_mirror_ignored_name,
    _iter_mirror_subdir_names,
    _mirror_project_base,
)
from _internal.nk_common.nvme_storage_guards import is_temp_workspace

from .sandbox_fs import ShadowSandbox, _resolve_confined_sandbox_path

_EXCLUDED_TOP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        "node_modules",
        ".staging",
        ".mypy_cache",
        ".ruff_cache",
        ".wal",
    }
)


def _is_blocked_reparse(entry: Path, base_resolved: Path) -> bool:
    """Rileva symlink esterni, NTFS junction o reparse point non confinati."""
    if not _is_reparse_entry(entry):
        return False
    if not entry.is_symlink():
        return True
    try:
        return not entry.resolve().is_relative_to(base_resolved)
    except OSError:
        return True


def _iter_safe_walk_files(dir_path: Path) -> List[Path]:
    """Elenca i file regolari in dir_path evitando symlink e junction Win32."""
    files_found: List[Path] = []
    for walk_root, dirs, files in os.walk(dir_path, followlinks=False):
        dirs[:] = [d for d in dirs if not _is_reparse_entry(Path(walk_root) / d)]
        for fname in files:
            sub = Path(walk_root) / fname
            if not _is_reparse_entry(sub) and sub.is_file():
                files_found.append(sub)
    return files_found


def _dir_exceeds_bytes(dir_path: Path, max_bytes: int) -> bool:
    """Verifica se la dimensione cumulativa dei file in dir_path supera max_bytes."""
    total = 0
    try:
        for sub in _iter_safe_walk_files(dir_path):
            total += sub.stat().st_size
            if total > max_bytes:
                return True
    except OSError:
        return True
    return False


def _should_ignore_sandbox_entry(
    cand: Path, name: str, src_path: Path, root_resolved: Path, in_trk: bool, in_heavy_dir: bool, max_heavy_bytes: int
) -> bool:
    """Decide in sicurezza se escludere cand dalla copia Shadow Sandbox."""
    try:
        if _is_mirror_ignored_name(name, src_path, in_trk) or _is_blocked_reparse(cand, root_resolved):
            return True
        if not (in_heavy_dir or name.lower() == "data"):
            return False
        return (cand.is_file() and cand.stat().st_size > max_heavy_bytes) or (
            cand.is_dir() and _dir_exceeds_bytes(cand, max_heavy_bytes)
        )
    except OSError:
        return True


def _build_sandbox_ignore_fn(
    root: Path, max_heavy_bytes: int
) -> Callable[[str, List[str]], set[str]]:
    """Costruisce ignore per copytree bloccando segreti (.env/.key/.pem/.db), reparse e data pesanti."""
    root_resolved = root.resolve()
    trk_root = (root_resolved / "nk_tracking").resolve()
    base_ignore = shutil.ignore_patterns(
        "__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".git",
        ".venv", "venv", "node_modules", ".wal", ".mypy_cache", ".ruff_cache",
        "*.pem", "*.key", ".env", ".env.*",
    )

    def _sandbox_ignore_heavy(src: str, names: List[str]) -> set[str]:
        ignored = set(base_ignore(src, names))
        src_path = Path(src)
        src_res = src_path.resolve()
        in_trk = src_res == trk_root or trk_root in src_res.parents
        in_heavy_dir = "data" in {pt.lower() for pt in src_path.parts}
        for name in names:
            if name not in ignored and _should_ignore_sandbox_entry(
                src_path / name, name, src_path, root_resolved, in_trk, in_heavy_dir, max_heavy_bytes
            ):
                ignored.add(name)
        return ignored

    return _sandbox_ignore_heavy


def _filter_safe_walk_subdirs(
    walk_p: Path, dirs: List[str], stg_resolved: Path, is_top: bool
) -> List[str]:
    """Filtra le sottodirectory sicure durante la raccolta overlay staging."""
    safe_dirs: List[str] = []
    for dname in sorted(dirs):
        if is_top and is_lane_container_entry((dname,)):
            continue
        dpath = walk_p / dname
        if _is_blocked_reparse(dpath, stg_resolved):
            raise ValueError(f"Symlink esterno o junction bloccato nell'overlay staging: {dpath}")
        if dname != "__pycache__" and not _is_reparse_entry(dpath):
            safe_dirs.append(dname)
    return safe_dirs


def _collect_safe_walk_files(
    walk_p: Path, files: List[str], stg_resolved: Path, is_top: bool
) -> List[Path]:
    """Raccoglie i file validi in una directory staging escludendo metadati e reparse."""
    out: List[Path] = []
    for fname in sorted(files):
        if is_top and is_lane_container_entry((fname,)):
            continue
        fpath = walk_p / fname
        if _is_blocked_reparse(fpath, stg_resolved):
            raise ValueError(f"Symlink esterno o junction bloccato nell'overlay staging: {fpath}")
        if not fpath.is_file() or "__pycache__" in fpath.parts or fname in (".gitkeep", ".deleted_files.json"):
            continue
        out.append(fpath)
    return out


def _collect_safe_staging_files(stg: Path, stg_resolved: Path) -> List[Path]:
    """Raccoglie i file staged bloccando reparse esterni e saltando lanes/ in legacy."""
    excl_lanes = stg_resolved.name == ".staging"
    collected: List[Path] = []
    for walk_root, dirs, files in os.walk(stg, followlinks=False):
        walk_p = Path(walk_root)
        is_top = excl_lanes and walk_p.resolve() == stg_resolved
        dirs[:] = _filter_safe_walk_subdirs(walk_p, dirs, stg_resolved, is_top)
        collected.extend(_collect_safe_walk_files(walk_p, files, stg_resolved, is_top))
    return sorted(collected, key=lambda p: p.relative_to(stg).as_posix())


def _should_copy_root_dir(item: Path, copied_dirs: set[str]) -> bool:
    """True per directory radice di progetto (es. custom_pkg) escluse cache/ambienti."""
    return (
        item.is_dir()
        and not item.name.startswith(".")
        and item.name not in _EXCLUDED_TOP_DIRS
        and item.name not in copied_dirs
    )


def _copy_allowed_root_files(
    root: Path,
    root_resolved: Path,
    sb: ShadowSandbox,
    ignore_fn: Optional[Callable[[str, List[str]], set[str]]] = None,
    copied_dirs: Optional[set[str]] = None,
) -> None:
    """Copia directory extra non escluse e file radice autorizzati nella ShadowSandbox."""
    allowed_root_names = set(_ROOT_FILES)
    allowed_root_exts = {".py", *_ROOT_ALLOWED_SUFFIXES}
    excluded_root_suffixes = (".db", ".sqlite", ".sqlite3", ".env", ".zip", ".wal", ".shm", ".pem", ".key")
    seen_dirs = copied_dirs if copied_dirs is not None else set(_MIRROR_DIRS)
    for item in root.iterdir():
        if _is_blocked_reparse(item, root_resolved):
            continue
        if _should_copy_root_dir(item, seen_dirs):
            dst_item = _resolve_confined_sandbox_path(sb.sandbox_dir, item.name)
            shutil.copytree(item, dst_item, dirs_exist_ok=True, ignore=ignore_fn)
            seen_dirs.add(item.name)
        elif (
            item.is_file()
            and not item.name.startswith((".coverage", ".env"))
            and not item.name.lower().endswith(excluded_root_suffixes)
            and (item.name in allowed_root_names or item.suffix.lower() in allowed_root_exts)
            and item.stat().st_size <= 50 * 1024 * 1024
        ):
            shutil.copy2(item, _resolve_confined_sandbox_path(sb.sandbox_dir, item.name))


def _mirror_evaluator_github_dir(
    root: Path,
    root_resolved: Path,
    sb: ShadowSandbox,
    norm_prof: str,
    max_heavy_bytes: int,
    root_ignore_fn: Optional[Callable[[str, List[str]], set[str]]],
) -> None:
    """Specchia .github/ dal root o parent root nel profilo evaluator mantenendo i controlli reparse."""
    if norm_prof != "evaluator":
        return
    src_gh = root / ".github"
    if src_gh.is_dir() and not _is_blocked_reparse(src_gh, root_resolved):
        dst_gh = _resolve_confined_sandbox_path(sb.sandbox_dir, ".github")
        shutil.copytree(src_gh, dst_gh, dirs_exist_ok=True, ignore=root_ignore_fn)
        return
    parent_root = root.parent
    if parent_root == root:
        return
    parent_gh = parent_root / ".github"
    parent_res = parent_root.resolve()
    if parent_gh.is_dir() and not _is_blocked_reparse(parent_gh, parent_res):
        dst_gh = _resolve_confined_sandbox_path(sb.sandbox_dir, ".github")
        parent_ignore = _build_sandbox_ignore_fn(parent_res, max_heavy_bytes)
        shutil.copytree(parent_gh, dst_gh, dirs_exist_ok=True, ignore=parent_ignore)


def _populate_sandbox_base(
    root: Path, root_resolved: Path, sb: ShadowSandbox, norm_prof: str,
    max_heavy_data_bytes: int, ignore_fn: Callable[[str, List[str]], set[str]],
) -> None:
    """Popola la base sandbox riusando nvme_base_cache fuori da tmp o copia diretta in tmp."""
    copied_dirs: set[str] = set()
    if not is_temp_workspace(root_resolved):
        _mirror_project_base(root_resolved, sb.sandbox_dir)
        copied_dirs = set(_iter_mirror_subdir_names(root_resolved))
        if not (sb.sandbox_dir / ".github").is_dir():
            _mirror_evaluator_github_dir(root, root_resolved, sb, norm_prof, max_heavy_data_bytes, ignore_fn)
    else:
        for dname in _MIRROR_DIRS:
            src_d = root / dname
            if not _is_blocked_reparse(src_d, root_resolved) and src_d.exists() and src_d.is_dir():
                shutil.copytree(src_d, _resolve_confined_sandbox_path(sb.sandbox_dir, dname), dirs_exist_ok=True, ignore=ignore_fn)
                copied_dirs.add(dname)
        _mirror_evaluator_github_dir(root, root_resolved, sb, norm_prof, max_heavy_data_bytes, ignore_fn)
    _copy_allowed_root_files(root, root_resolved, sb, ignore_fn=ignore_fn, copied_dirs=copied_dirs)
