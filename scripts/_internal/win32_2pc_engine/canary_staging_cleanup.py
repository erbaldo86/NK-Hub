# -*- coding: utf-8 -*-
# [ROLE]: Staging JSON validator, promoted staging cleanup, and production bytecode purge helpers.
"""Validazione JSON di staging, pulizia post-promozione e purge bytecode per win32_2pc_engine."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_lane_container_entry

from . import constants as _consts
from .constants import _is_reparse_point, _unlink_with_retry, _win_long_path


def validate_staging_json_files(
    staging_dir: Union[str, Path], staging_files: Optional[List[Path]] = None
) -> Tuple[bool, List[str]]:
    """Valida sintassi JSON (incluso utf-8-sig) e assenza di U+FFFD nei file .json di staging."""
    if staging_files is not None:
        candidates = staging_files
    else:
        stg_root = Path(staging_dir).resolve()
        excl_lanes = stg_root.name == ".staging"
        candidates = [
            p
            for p in stg_root.rglob("*.json")
            if p.is_file()
            and "__pycache__" not in p.parts
            and p.suffix.lower() not in _consts.IGNORED_STAGING_SUFFIXES
            and not (excl_lanes and is_lane_container_entry(p.relative_to(stg_root).parts))
        ]
    errors: List[str] = []
    for fpath in candidates:
        if fpath.suffix.lower() != ".json":
            continue
        try:
            text = _win_long_path(fpath).read_bytes().decode("utf-8-sig")
        except UnicodeDecodeError as ude:
            errors.append(f"{fpath.name}: codifica UTF-8 invalida ({ude})")
            continue
        except Exception as exc:
            errors.append(f"{fpath.name}: errore lettura file ({exc})")
            continue
        if "\ufffd" in text:
            errors.append(f"{fpath.name}: rilevato carattere di sostituzione U+FFFD vietato")
        try:
            json.loads(text)
        except Exception as exc:
            errors.append(f"{fpath.name}: sintassi JSON invalida ({exc})")
    return len(errors) == 0, errors


def _rmdir_empty_staging_dirs(staging_dir: Path, excl_lanes: bool) -> None:
    for d in sorted(
        (
            d
            for d in staging_dir.rglob("*")
            if d.is_dir()
            and not (excl_lanes and is_lane_container_entry(d.relative_to(staging_dir).parts))
        ),
        key=lambda p: len(p.parts),
        reverse=True,
    ):
        try:
            if d.exists() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass


def _unlink_promoted_targets(promoted_files: List[Path], deleted_manifest: Optional[Path]) -> None:
    for target in (*promoted_files, *((deleted_manifest,) if deleted_manifest is not None else ())):
        try:
            if target.exists() and target.name != ".gitkeep":
                _unlink_with_retry(target)
        except OSError:
            pass


def _purge_residual_staging_files(staging_dir: Path, excl_lanes: bool) -> None:
    for res_file in list(staging_dir.rglob("*")):
        try:
            if excl_lanes and is_lane_container_entry(res_file.relative_to(staging_dir).parts):
                continue
            if (
                res_file.is_file()
                and res_file.name != ".gitkeep"
                and (
                    "__pycache__" in res_file.parts
                    or res_file.suffix.lower() in _consts.IGNORED_STAGING_SUFFIXES
                )
            ):
                _unlink_with_retry(res_file)
        except OSError:
            pass


def _sync_staging_gitkeep(staging_dir: Path, is_lane_dir: bool) -> None:
    gitkeep = staging_dir / ".gitkeep"
    try:
        if is_lane_dir:
            if gitkeep.exists():
                _unlink_with_retry(gitkeep)
            if staging_dir.is_dir() and not any(staging_dir.iterdir()):
                staging_dir.rmdir()
        elif not gitkeep.exists():
            staging_dir.mkdir(parents=True, exist_ok=True)
            gitkeep.write_text("", encoding="utf-8")
    except OSError:
        pass


def _cleanup_promoted_staging(
    staging_dir: Path, promoted_files: List[Path], deleted_manifest: Optional[Path] = None
) -> None:
    """Rimuove i file promossi da .staging/ (preservando lanes/ in legacy) e ripristina .gitkeep."""
    excl_lanes = Path(staging_dir).name == ".staging"
    is_lane_dir = (
        staging_dir.parent.name == LANE_CONTAINER_DIRNAME
        and staging_dir.parent.parent.name == ".staging"
    )
    _unlink_promoted_targets(promoted_files, deleted_manifest)
    _purge_residual_staging_files(staging_dir, excl_lanes)
    _rmdir_empty_staging_dirs(staging_dir, excl_lanes)
    _sync_staging_gitkeep(staging_dir, is_lane_dir)


def _remove_pycache_dirs(pycache_dirs: List[Path], *, sleep_fn: Any = None) -> None:
    do_sleep = sleep_fn or time.sleep
    for pc_dir in sorted(pycache_dirs, key=lambda p: len(p.parts), reverse=True):
        for attempt in range(_consts.RETRY_ATTEMPTS_IO):
            pc_lp = _win_long_path(pc_dir)
            if not pc_lp.exists():
                break
            shutil.rmtree(pc_lp, ignore_errors=True)
            if pc_lp.exists() and attempt + 1 < _consts.RETRY_ATTEMPTS_IO:
                do_sleep(_consts.RETRY_DELAY_SEC_IO)


def _collect_touched_pycache_dirs(root: Path, touched_rel_paths: Sequence[str]) -> List[Path]:
    dirs, seen = [], set()
    for rel in touched_rel_paths:
        norm = str(rel).replace("\\", "/").strip().lstrip("/")
        if (
            norm.lower().endswith(".py")
            and (pc_dir := (root / norm).parent / "__pycache__") not in seen
            and pc_dir.is_dir()
            and not _is_reparse_point(pc_dir)
        ):
            seen.add(pc_dir)
            dirs.append(pc_dir)
    return dirs


def _purge_dir_bytecode(base_dir: Path) -> None:
    base_lp = _win_long_path(base_dir)
    if not base_lp.exists() or not base_lp.is_dir() or _is_reparse_point(base_dir):
        return
    pycache_dirs: List[Path] = []
    for item in list(base_dir.rglob("*")):
        try:
            if _is_reparse_point(item):
                continue
            if item.is_file() and item.suffix.lower() in (".pyc", ".pyo"):
                _unlink_with_retry(item)
            elif item.is_dir() and item.name == "__pycache__":
                pycache_dirs.append(item)
        except OSError:
            pass
    _remove_pycache_dirs(pycache_dirs)


def _purge_production_bytecode(
    root: Path, touched_rel_paths: Optional[Sequence[str]] = None
) -> None:
    """
    Rimuove bytecode .pyc/.pyo in directory Python note, limitando la scansione ai moduli toccati.
    """
    if touched_rel_paths is not None:
        _remove_pycache_dirs(_collect_touched_pycache_dirs(root, touched_rel_paths))
        return
    for rel_dir in ("scripts", "tests", "src", "src_app", "app", "backend"):
        _purge_dir_bytecode(root / rel_dir)


__all__ = [
    "_cleanup_promoted_staging",
    "_collect_touched_pycache_dirs",
    "_purge_dir_bytecode",
    "_purge_production_bytecode",
    "_purge_residual_staging_files",
    "_remove_pycache_dirs",
    "_rmdir_empty_staging_dirs",
    "_sync_staging_gitkeep",
    "_unlink_promoted_targets",
    "validate_staging_json_files",
]
