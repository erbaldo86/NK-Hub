# -*- coding: utf-8 -*-
"""Cache base NVMe in sola lettura con clone locale indipendente (zero os.link)."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence, Tuple

from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.staging_manifest import is_reparse_entry, is_reparse_stat
from _internal.nk_common.win32_mutex import repo_path_hash12

_RACY_MTIME_WINDOW_NS = 2_000_000_000


def _ensure_writable_file(path: Path) -> None:
    try:
        if path.exists():
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _mark_readonly_file(path: Path) -> None:
    try:
        if path.exists():
            os.chmod(path, stat.S_IREAD)
    except OSError:
        pass


def _entry_safe_lstat(entry: os.DirEntry[str]) -> Optional[os.stat_result]:
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    return None if is_reparse_stat(st) else st


def _walk_subdir_index(
    sub_root: Path,
    proj_root: Path,
    ignore_fn: Callable[[str, list[str]], set[str]],
    index: Dict[str, Tuple[Path, int, int]],
) -> None:
    """Scansiona una sottocartella workspace con os.scandir iterativo senza seguire reparse point."""
    stack = [str(sub_root)]
    while stack:
        cur_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = list(it)
        except OSError:
            continue
        ignored = ignore_fn(cur_dir, [e.name for e in entries])
        for entry in entries:
            if entry.name in ignored or (st := _entry_safe_lstat(entry)) is None:
                continue
            if stat.S_ISDIR(st.st_mode):
                stack.append(entry.path)
            elif stat.S_ISREG(st.st_mode):
                src_f = Path(entry.path)
                index[src_f.relative_to(proj_root).as_posix()] = (src_f, int(st.st_mtime_ns), int(st.st_size))


def _scan_root_entries(
    proj_root: Path,
    root_file_filter: Callable[[Path], bool],
    index: Dict[str, Tuple[Path, int, int]],
) -> None:
    try:
        with os.scandir(proj_root) as it:
            entries = list(it)
    except OSError:
        return
    for entry in entries:
        if (st := _entry_safe_lstat(entry)) is not None and stat.S_ISREG(st.st_mode) and root_file_filter(p := Path(entry.path)):
            index[entry.name] = (p, int(st.st_mtime_ns), int(st.st_size))


def _collect_source_index(
    proj_root: Path,
    subdir_names: Sequence[str],
    ignore_fn: Callable[[str, list[str]], set[str]],
    root_file_filter: Callable[[Path], bool],
    is_safe_dir_fn: Callable[[Path, Path], bool],
) -> Dict[str, Tuple[Path, int, int]]:
    """Indicizza i file sorgente (rel_posix -> (src_path, mtime_ns, size))."""
    index: Dict[str, Tuple[Path, int, int]] = {}
    for rel_dir in subdir_names:
        sub_root = proj_root / rel_dir
        if is_safe_dir_fn(sub_root, proj_root):
            _walk_subdir_index(sub_root, proj_root, ignore_fn, index)
    _scan_root_entries(proj_root, root_file_filter, index)
    return index


def _prune_stale_base_files(base_dir: Path, keep_rels: Dict[str, Tuple[Path, int, int]]) -> None:
    """Rimuove dalla cache base NVMe i file non piu presenti senza seguire reparse point."""
    dirs_to_check: list[Path] = []
    stack: list[Path] = [base_dir]
    while stack:
        cur_p = stack.pop()
        if cur_p != base_dir:
            dirs_to_check.append(cur_p)
        try:
            with os.scandir(cur_p) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            if is_reparse_entry(entry) or (st := _entry_safe_lstat(entry)) is None:
                continue
            epath = Path(entry.path)
            if stat.S_ISDIR(st.st_mode):
                stack.append(epath)
            elif stat.S_ISREG(st.st_mode) and epath.relative_to(base_dir).as_posix() not in keep_rels:
                _ensure_writable_file(epath)
                epath.unlink(missing_ok=True)
    for dpath in reversed(dirs_to_check):
        try:
            with os.scandir(dpath) as it:
                if next(it, None) is None:
                    dpath.rmdir()
        except OSError:
            pass


def _is_cached_file_fresh(src_f: Path, dst_f: Path, src_mt: int, src_sz: int) -> bool:
    """Verifica mtime/size della cache NVMe con guardia racy-mtime (<2s) sui byte."""
    dst_st = dst_f.stat(follow_symlinks=False)
    if int(dst_st.st_mtime_ns) != src_mt or int(dst_st.st_size) != src_sz:
        return False
    if abs(time.time_ns() - src_mt) < _RACY_MTIME_WINDOW_NS:
        return src_f.read_bytes() == dst_f.read_bytes()
    return True


def _sync_single_base_file(base_dir: Path, rel_k: str, meta: Tuple[Path, int, int]) -> None:
    """Sincronizza un singolo file nella base cache NVMe lasciandolo read-only."""
    src_f, src_mt, src_sz = meta
    dst_f = base_dir / rel_k
    if dst_f.is_file():
        try:
            if _is_cached_file_fresh(src_f, dst_f, src_mt, src_sz):
                return
        except OSError:
            pass
        _ensure_writable_file(dst_f)
    dst_f.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_f, dst_f)
    _mark_readonly_file(dst_f)


def _resolve_safe_base_cache_dirs(cache_root: Optional[Path], h12: str) -> Tuple[Path, Path, Path, Path]:
    """Risolve e verifica reparse point su path lessicali e canonici della cache NVMe."""
    raw_root = cache_root if cache_root is not None else (Path(tempfile.gettempdir()) / "nk_nvme_base_cache")
    raw_dir = raw_root / h12
    if is_reparse_entry(raw_root) or is_reparse_entry(raw_dir):
        raise OSError(f"Reparse point vietato nella base cache NVMe: {raw_dir}")
    res_root = raw_root.resolve()
    return raw_root, raw_dir, res_root, res_root / h12


def _assert_safe_cache_paths(raw_root: Path, raw_dir: Path, base_root: Path, base_dir: Path) -> None:
    if any(is_reparse_entry(p) for p in (raw_root, raw_dir, base_root, base_dir)):
        raise OSError(f"Reparse point vietato nella base cache NVMe: {base_dir}")


def sync_nvme_base_cache(
    proj_root: Path,
    subdir_names: Sequence[str],
    ignore_fn: Callable[[str, list[str]], set[str]],
    root_file_filter: Callable[[Path], bool],
    is_safe_dir_fn: Callable[[Path, Path], bool],
    *,
    cache_root: Optional[Path] = None,
) -> Path:
    """Sincronizza in modo incrementale la base cache NVMe marcando i file read-only."""
    resolved = Path(proj_root).resolve()
    h12 = repo_path_hash12(resolved)
    raw_root, raw_dir, base_root, base_dir = _resolve_safe_base_cache_dirs(cache_root, h12)
    with FailClosedNamedMutex(f"Local\\NK_NvmeBaseCache_{h12}", wait_ms=20000):
        _assert_safe_cache_paths(raw_root, raw_dir, base_root, base_dir)
        src_index = _collect_source_index(
            resolved, subdir_names, ignore_fn, root_file_filter, is_safe_dir_fn
        )
        base_dir.mkdir(parents=True, exist_ok=True)
        _prune_stale_base_files(base_dir, src_index)
        for rel_k, meta in src_index.items():
            _sync_single_base_file(base_dir, rel_k, meta)
    return base_dir


def _assert_safe_mirror_dir(m_path: Path) -> None:
    if is_reparse_entry(m_path) or is_reparse_entry(m_path.parent):
        raise OSError(f"Reparse point vietato su mirror_dir: {m_path}")


def clone_nvme_base_to_mirror(
    base_cache_dir: Path,
    mirror_dir: Path,
    *,
    repo_root_hint: Optional[Path] = None,
) -> None:
    """Clona da cache base NVMe a mirror_dir tramite copia file indipendente scrivibile."""
    m_path = Path(mirror_dir)
    _assert_safe_mirror_dir(m_path)
    h12 = repo_path_hash12(repo_root_hint) if repo_root_hint is not None else base_cache_dir.name
    with FailClosedNamedMutex(f"Local\\NK_NvmeBaseCache_{h12}", wait_ms=20000):
        _assert_safe_mirror_dir(m_path)
        shutil.copytree(
            base_cache_dir,
            m_path,
            copy_function=shutil.copyfile,
            dirs_exist_ok=True,
        )
