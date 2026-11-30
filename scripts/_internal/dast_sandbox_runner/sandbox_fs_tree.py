"""Helper di copia package Python confinata per ShadowSandbox."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional, Tuple

if TYPE_CHECKING:
    from .sandbox_fs import ShadowSandbox

from _internal.nk_common.isolated_test_runner import _is_reparse_entry

_SKIP_TREE_DIRS = frozenset({
    "__pycache__", ".git", ".venv", "venv", "node_modules",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".staging", ".wal",
})


def _is_sandbox_cycle_dir(
    cand: Path, sb_res: Optional[Path] = None, temp_res: Optional[Path] = None
) -> bool:
    """Esclude directory sandbox, TEMP di sistema o antenati/discendenti ciclici."""
    if cand.name.startswith("nk_sandbox_"):
        return True
    t_res = temp_res if temp_res is not None else Path(tempfile.gettempdir()).resolve()
    try:
        d_res = cand.resolve()
    except OSError:
        return True
    if d_res == t_res:
        return True
    if sb_res is None:
        return False
    return d_res == sb_res or d_res in sb_res.parents or sb_res in d_res.parents


def _copy_tree_to_sandbox(
    sb: ShadowSandbox,
    src_dir: Path,
    dst_rel_dir: str,
    overwrite: bool = True,
    max_files: int = 2000,
) -> int:
    """Copia un albero package dentro la sandbox saltando cache e reparse point esterni."""
    from .sandbox_fs import _resolve_confined_sandbox_path

    src_resolved, sb_res, temp_res = src_dir.resolve(), sb.sandbox_dir.resolve(), Path(tempfile.gettempdir()).resolve()
    if _is_sandbox_cycle_dir(src_resolved, sb_res, temp_res):
        return 0
    copied = 0
    for walk_root, dirs, files in os.walk(src_resolved, followlinks=False):
        root_p = Path(walk_root)
        dirs[:] = [
            d for d in sorted(dirs)
            if d not in _SKIP_TREE_DIRS
            and not _is_reparse_entry(root_p / d)
            and not _is_sandbox_cycle_dir(root_p / d, sb_res, temp_res)
        ]
        rel_dir = root_p.relative_to(src_resolved)
        for fname in sorted(files):
            if fname.endswith((".pyc", ".pyo")):
                continue
            fpath = root_p / fname
            if _is_reparse_entry(fpath) or not fpath.is_file():
                continue
            dst = _resolve_confined_sandbox_path(sb.sandbox_dir, (Path(dst_rel_dir) / rel_dir / fname).as_posix())
            if not overwrite and dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fpath, dst)
            copied += 1
            if copied >= max_files:
                return copied
    return copied


def _find_enclosing_package_root(script_dir: Path) -> Optional[Path]:
    """Risale le directory con __init__.py per individuare la radice del pacchetto Python."""
    pkg_root: Optional[Path] = None
    cur = script_dir.resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    while cur != cur.parent and cur != temp_root and (cur / "__init__.py").is_file():
        pkg_root = cur
        cur = cur.parent
    return pkg_root


def _should_copy_child_pkg(sub: Path, sb_res: Optional[Path] = None) -> bool:
    """Determina se una sottodirectory contiene un pacchetto Python o moduli importabili."""
    if not sub.is_dir() or sub.name.startswith(".") or sub.name in _SKIP_TREE_DIRS:
        return False
    if sub.name in ("tests", "nk_tracking", "data") or _is_reparse_entry(sub) or _is_sandbox_cycle_dir(sub, sb_res):
        return False
    if (sub / "nk_tracking").exists() or (sub / ".staging").exists():
        return False
    if (sub / "__init__.py").is_file() or sub.name in ("_internal", "schemas", "scripts", "src", "src_app", "app"):
        return True
    return any(True for _ in sub.rglob("*.py"))


def _copy_flat_script_siblings(
    sb: ShadowSandbox, script_dir: Path, script_res: Path, overwrite: bool
) -> None:
    """Copia fino a 50 moduli Python fratelli non reparse dalla directory dello script."""
    from .sandbox_fs import _resolve_confined_sandbox_path

    sibling_py = [
        p for p in sorted(script_dir.glob("*.py"))
        if p.is_file() and p.resolve() != script_res and not _is_reparse_entry(p)
    ]
    if len(sibling_py) > 50:
        return
    for sib in sibling_py:
        sib_dst = _resolve_confined_sandbox_path(sb.sandbox_dir, sib.name)
        if overwrite or not sib_dst.exists():
            sb.copy_file(sib)


def copy_script_package_context(
    sb: ShadowSandbox,
    src_script: Path,
    overwrite: bool = True,
) -> Tuple[str, List[str]]:
    """Copia uno script con l'intero albero package nella sandbox e restituisce (rel_entry, py_roots)."""
    from .sandbox_fs import _resolve_confined_sandbox_path

    script_res = src_script.resolve()
    script_dir, sb_res, temp_res = script_res.parent, sb.sandbox_dir.resolve(), Path(tempfile.gettempdir()).resolve()
    pkg_root = _find_enclosing_package_root(script_dir)
    if pkg_root is not None and not _is_sandbox_cycle_dir(pkg_root, sb_res, temp_res):
        _copy_tree_to_sandbox(sb, pkg_root, pkg_root.name, overwrite=overwrite)
        target_rel = script_res.relative_to(pkg_root.parent).as_posix()
        return target_rel, [str(sb.sandbox_dir), str((sb.sandbox_dir / target_rel).parent)]

    target_dst = _resolve_confined_sandbox_path(sb.sandbox_dir, script_res.name)
    if overwrite or not target_dst.exists():
        sb.copy_file(script_res)
    if script_dir != temp_res:
        _copy_flat_script_siblings(sb, script_dir, script_res, overwrite)
        for sub in sorted(script_dir.iterdir()):
            if _should_copy_child_pkg(sub, sb_res):
                _copy_tree_to_sandbox(sb, sub, sub.name, overwrite=overwrite)
    return script_res.name, [str(sb.sandbox_dir)]
