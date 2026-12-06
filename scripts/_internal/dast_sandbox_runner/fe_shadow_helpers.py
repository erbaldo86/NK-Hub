# -*- coding: utf-8 -*-
"""Helper di filesystem, rilevamento progetto, copia isolata e overlay staging per fe_shadow."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.staging_manifest import is_reparse_entry

from .sandbox_fs import _resolve_confined_sandbox_path
from .staging_overlay import _assert_staging_not_reparse, _parse_deleted_files_manifest
from .staging_overlay_mirror import _collect_safe_staging_files

_FE_TEST_EXTS = frozenset((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"))
_FE_SKIP_DIRS = frozenset({
    "node_modules", ".staging", ".git", ".venv", "venv",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".wal",
})


def remove_junction_safely(junction_path: Path) -> bool:
    """Scollega una junction NTFS o symlink senza cancellare i file della directory target."""
    if not (junction_path.exists() or junction_path.is_symlink() or is_reparse_entry(junction_path)):
        return True
    if not (is_reparse_entry(junction_path) or junction_path.is_symlink()):
        raise ValueError(f"Rifiuto remove_junction_safely su directory reale non reparse: {junction_path}")
    try:
        os.rmdir(junction_path)
    except OSError:
        os.unlink(junction_path)
    return not (junction_path.exists() or is_reparse_entry(junction_path))


def _count_e2e_test_files(project_dir: Path) -> Tuple[bool, int]:
    """Conta i file di test E2E presenti in e2e/ o playwright/ evitando reparse point."""
    has_e2e = False
    count = 0
    for dname in ("e2e", "playwright"):
        sub = project_dir / dname
        if not sub.is_dir() or is_reparse_entry(sub):
            continue
        has_e2e = True
        for w_root, dirs, files in os.walk(sub, followlinks=False):
            w_p = Path(w_root)
            dirs[:] = [d for d in dirs if not is_reparse_entry(w_p / d)]
            for fn in files:
                fp = w_p / fn
                if not is_reparse_entry(fp) and fp.suffix.lower() in _FE_TEST_EXTS:
                    count += 1
    return has_e2e, count


def detect_frontend_project(project_dir: Path) -> Dict[str, Any]:
    """Rileva progetto Frontend Node/TS-JS ed eventuali cartelle e2e vuote."""
    pkg_file = project_dir / "package.json"
    pkg_present = pkg_file.is_file() and not is_reparse_entry(pkg_file)
    scripts: Dict[str, str] = {}
    if pkg_present:
        try:
            loaded = json.loads(pkg_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict) and isinstance(loaded.get("scripts"), dict):
                scripts = {str(k): str(v) for k, v in loaded["scripts"].items()}
        except (OSError, ValueError):
            pkg_present = False
    has_e2e, e2e_count = _count_e2e_test_files(project_dir)
    return {
        "is_frontend": pkg_present, "package_json_present": pkg_present, "scripts": scripts,
        "has_e2e_dir": has_e2e, "e2e_test_files_count": e2e_count, "empty_e2e_dir": has_e2e and e2e_count == 0,
    }


def _copy_frontend_project_tree(src_root: Path, dst_root: Path) -> None:
    """Copia configurazione e sorgenti FE nella shadow_dir escludendo node_modules, .staging e reparse."""
    if not src_root.is_dir() or is_reparse_entry(src_root):
        return
    src_res, dst_res = src_root.resolve(), dst_root.resolve()
    for walk_root, dirs, files in os.walk(src_res, followlinks=False):
        w_p = Path(walk_root)
        dirs[:] = [
            d for d in sorted(dirs)
            if d not in _FE_SKIP_DIRS and not is_reparse_entry(w_p / d)
            and (w_p / d).resolve() != dst_res and dst_res not in (w_p / d).resolve().parents
        ]
        rel_dir = w_p.relative_to(src_res)
        for fname in sorted(files):
            if fname.endswith((".pyc", ".pyo")):
                continue
            src_f = w_p / fname
            if is_reparse_entry(src_f) or not src_f.is_file():
                continue
            dst_f = dst_root / rel_dir / fname
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)


def _copy_node_modules_isolated(src_nm: Path, dst_nm: Path) -> None:
    """Copia node_modules nella shadow_dir in modo isolato saltando symlink e junction."""
    for walk_root, dirs, files in os.walk(src_nm, followlinks=False):
        w_p = Path(walk_root)
        dirs[:] = [d for d in sorted(dirs) if not is_reparse_entry(w_p / d)]
        rel_dir = w_p.relative_to(src_nm)
        for fname in sorted(files):
            src_f = w_p / fname
            if is_reparse_entry(src_f) or not src_f.is_file():
                continue
            dst_f = dst_nm / rel_dir / fname
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)


def _resolve_fe_staging_dir(
    repo_root: Path, lane_id: str, overlay_staging: bool, staging_dir: Optional[Path],
) -> Optional[Path]:
    """Risolve la cartella staging o lane da applicare in overlay sulla shadow FE."""
    is_default_lane = lane_id in ("fe_default", "fe_cli")
    if staging_dir is not None:
        eff_lane = None if is_default_lane else lane_id
        return resolve_staging_dir(repo_root, lane_id=eff_lane, staging_dir=staging_dir)[0]
    if not is_default_lane:
        lane_stg = repo_root / ".staging" / "lanes" / lane_id
        if lane_stg.is_dir() or is_reparse_entry(lane_stg):
            return lane_stg
    if overlay_staging:
        return repo_root / ".staging"
    return None


def _apply_fe_staging_overlay(shadow_dir: Path, eff_stg: Optional[Path]) -> None:
    """Sovrascrive nella shadow_dir i file staged/lane ed elimina eventuali tombstone."""
    if eff_stg is None:
        return
    _assert_staging_not_reparse(eff_stg)
    if not (eff_stg.exists() and eff_stg.is_dir()):
        return
    stg_res, sb_res = eff_stg.resolve(), shadow_dir.resolve()
    for stg_file in _collect_safe_staging_files(eff_stg, stg_res):
        rel = stg_file.relative_to(eff_stg)
        if any(part in _FE_SKIP_DIRS for part in rel.parts):
            continue
        dst_file = _resolve_confined_sandbox_path(shadow_dir, rel)
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stg_file, dst_file)
    del_manifest = eff_stg / ".deleted_files.json"
    if del_manifest.is_file():
        for rel_del in _parse_deleted_files_manifest(del_manifest):
            cand = _resolve_confined_sandbox_path(shadow_dir, rel_del)
            if cand.is_relative_to(sb_res) and cand.is_file():
                cand.unlink(missing_ok=True)


def _resolve_fe_overlay_args(
    repo_root: Union[str, Path],
    overlay_staging: bool,
    lane_id: Optional[str],
    staging_dir: Optional[Union[str, Path]],
) -> Tuple[Path, Optional[Path], bool]:
    """Risolve root repository, node_modules host e flag overlay per FE shadow CLI."""
    root = Path(repo_root).resolve()
    host_nm = (root / "node_modules") if (root / "node_modules").is_dir() else None
    use_overlay = bool(overlay_staging or lane_id or staging_dir)
    return root, host_nm, use_overlay
