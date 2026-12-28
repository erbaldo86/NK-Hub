# [ROLE]: Reparse-safe rmtree and CoW unlink filesystem primitives for NVMe workspaces.
"""Primitive filesystem NVMe per unlink CoW su file RO e safe_rmtree senza seguire reparse point."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import sys
import time
from pathlib import Path
from typing import Any, Dict, Union

from _internal.nk_common.io import is_reparse_entry as _is_reparse_entry

_logger = logging.getLogger(__name__)


def _chmod_file(path: Path, mode: int) -> None:
    try:
        if path.exists():
            os.chmod(path, mode)
    except OSError:
        pass


def unlink_cow_target(path: Path) -> None:
    """Rimuove un file o hardlink CoW anche se RO su Windows NTFS prima di copy2/delete."""
    if not (path.exists() or path.is_symlink()):
        return
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        _chmod_file(path, stat.S_IWRITE | stat.S_IREAD)
        path.unlink(missing_ok=True)


def _handle_rm_readonly(func: Any, path: str, _exc: Any) -> None:
    """Rimuove il bit sola lettura su Windows durante la pulizia."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError as exc:
        _logger.debug("Impossibile rimuovere percorso bloccato %s: %s", path, exc)


def _unlink_reparse_only(path: Path) -> bool:
    """Rimuove esclusivamente una junction NTFS o symlink senza scendere nella target."""
    if not (_is_reparse_entry(path) or path.is_symlink()):
        return False
    try:
        os.rmdir(path)
    except OSError:
        os.unlink(path)
    return True


def _win32_long_rmdir_path(target_dir: Path) -> Union[Path, str]:
    if sys.platform != "win32":
        return target_dir
    s = os.path.abspath(str(target_dir))
    if s.startswith("\\\\?\\"):
        return s
    return ("\\\\?\\UNC\\" + s[2:]) if s.startswith("\\\\") else ("\\\\?\\" + s)


def _prepare_rmtree_target(target_dir: Path) -> bool:
    """Scollega eventuali junction/reparse point; True se target_dir e gia assente o scollegata."""
    if not (target_dir.exists() or target_dir.is_symlink() or _is_reparse_entry(target_dir)):
        return True
    if _unlink_reparse_only(target_dir):
        return not target_dir.exists()
    walk_root = _win32_long_rmdir_path(target_dir)
    for w_root, dirs, files in os.walk(walk_root, topdown=True, followlinks=False):
        w_p = Path(w_root)
        dirs[:] = [d for d in dirs if not _unlink_reparse_only(w_p / d)]
        for fn in files:
            _unlink_reparse_only(w_p / fn)
    return False


def safe_rmtree(target_dir: Path) -> bool:
    """Elimina ricorsivamente una cartella scollegando prima eventuali junction/reparse point (Win32
    \\\\?\\).
    """
    if _prepare_rmtree_target(target_dir):
        return True
    kw: Dict[str, Any] = (
        {"onexc": _handle_rm_readonly}
        if sys.version_info >= (3, 12)
        else {"onerror": _handle_rm_readonly}
    )
    rm_target = _win32_long_rmdir_path(target_dir)
    for attempt in range(5):
        try:
            shutil.rmtree(rm_target, **kw)
            return True
        except OSError:
            time.sleep(0.04 * (attempt + 1))
    return not target_dir.exists()


__all__ = [
    "_chmod_file",
    "_handle_rm_readonly",
    "_prepare_rmtree_target",
    "_unlink_reparse_only",
    "_win32_long_rmdir_path",
    "safe_rmtree",
    "unlink_cow_target",
]
