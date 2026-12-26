# [ROLE]: Safe staging file walk, NVMe snapshot, tombstones, port allocation, and FE helpers.
"""Utility di walk staging sicuro, snapshot NVMe, tombstone, porte DAST e helper frontend."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.lane_leases import allocate_lane_loopback_port
from _internal.nk_common.nvme_base_cache import safe_rmtree, unlink_cow_target
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import resolve_staging_dir, validate_lane_id
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

from .project_profile import detect_project_profile, resolve_frontend_dir
from .sandbox_fs import ShadowSandbox, _resolve_confined_sandbox_path

_FE_SKIP_DIRS = frozenset(
    {
        "node_modules",
        ".staging",
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".wal",
    }
)


def _is_blocked_reparse(entry: Path, base_resolved: Path) -> bool:
    if not is_reparse_entry(entry):
        return False
    if not entry.is_symlink():
        return True
    try:
        return not entry.resolve().is_relative_to(base_resolved)
    except OSError:
        return True


def _iter_safe_walk_files(dir_path: Path) -> List[Path]:
    files_found: List[Path] = []
    for walk_root, dirs, files in os.walk(dir_path, followlinks=False):
        dirs[:] = [d for d in dirs if not is_reparse_entry(Path(walk_root) / d)]
        for fname in files:
            sub = Path(walk_root) / fname
            if not is_reparse_entry(sub) and sub.is_file():
                files_found.append(sub)
    return files_found


def _dir_exceeds_bytes(dir_path: Path, max_bytes: int) -> bool:
    total = 0
    try:
        for sub in _iter_safe_walk_files(dir_path):
            total += sub.stat().st_size
            if total > max_bytes:
                return True
    except OSError:
        return True
    return False


def _filter_safe_walk_subdirs(
    walk_p: Path, dirs: List[str], stg_resolved: Path, is_top: bool
) -> List[str]:
    safe_dirs: List[str] = []
    for dname in sorted(dirs):
        if is_top and is_lane_container_entry((dname,)):
            continue
        dpath = walk_p / dname
        if _is_blocked_reparse(dpath, stg_resolved):
            raise ValueError(f"Symlink esterno o junction bloccato nell'overlay staging: {dpath}")
        if dname != "__pycache__" and not is_reparse_entry(dpath):
            safe_dirs.append(dname)
    return safe_dirs


def _collect_safe_walk_files(
    walk_p: Path, files: List[str], stg_resolved: Path, is_top: bool
) -> List[Path]:
    out: List[Path] = []
    for fname in sorted(files):
        if is_top and is_lane_container_entry((fname,)):
            continue
        fpath = walk_p / fname
        if _is_blocked_reparse(fpath, stg_resolved):
            raise ValueError(f"Symlink esterno o junction bloccato nell'overlay staging: {fpath}")
        if (
            fpath.is_file()
            and "__pycache__" not in fpath.parts
            and fname not in (".gitkeep", ".deleted_files.json")
        ):
            out.append(fpath)
    return out


def _collect_safe_staging_files(stg: Path, stg_resolved: Path) -> List[Path]:
    excl_lanes, collected = (stg_resolved.name == ".staging"), []
    for walk_root, dirs, files in os.walk(stg, followlinks=False):
        walk_p = Path(walk_root)
        is_top = excl_lanes and walk_p.resolve() == stg_resolved
        dirs[:] = _filter_safe_walk_subdirs(walk_p, dirs, stg_resolved, is_top)
        collected.extend(_collect_safe_walk_files(walk_p, files, stg_resolved, is_top))
    return sorted(collected, key=lambda p: p.relative_to(stg).as_posix())


def _parse_deleted_files_manifest(del_manifest: Path) -> List[str]:
    if not del_manifest.exists():
        return []
    validated = parse_deleted_files_manifest(del_manifest)
    raw = json.loads(del_manifest.read_text(encoding="utf-8-sig"))
    raw_items = raw["deleted_files"] if isinstance(raw, dict) else raw
    if any(not str(item).strip() for item in raw_items):
        raise ValueError("Elemento non valido in .deleted_files.json: attesa stringa non vuota.")
    return validated


def _resolve_lane_staging_dir(root_resolved: Path, stg: Path, lane_id: Optional[str]) -> Path:
    return (
        (root_resolved / ".staging" / "lanes" / validate_lane_id(lane_id))
        if (lane_id and stg.resolve() == (root_resolved / ".staging"))
        else stg
    )


def _assert_staging_not_reparse(
    stg: Path, *, reparse_check: Optional[Callable[[Path], bool]] = None
) -> None:
    rep_fn = reparse_check or is_reparse_entry
    if stg.is_symlink() or rep_fn(stg):
        raise ValueError(f"Symlink o junction vietato sulla directory .staging: {stg}")


def _apply_deleted_tombstones(
    eff_stg: Path, sb: ShadowSandbox, sb_root_resolved: Path
) -> List[str]:
    deleted_applied: List[str] = []
    del_manifest = eff_stg / ".deleted_files.json"
    if not (del_manifest.exists() and del_manifest.is_file()):
        return deleted_applied
    for rel_del in _parse_deleted_files_manifest(del_manifest):
        cand_del = _resolve_confined_sandbox_path(sb.sandbox_dir, rel_del)
        if cand_del.is_relative_to(sb_root_resolved) and cand_del.exists() and cand_del.is_file():
            unlink_cow_target(cand_del)
            deleted_applied.append(rel_del)
    return deleted_applied


def allocate_dast_port(
    lane_id: Optional[str],
    repo_root: Optional[Path | str] = None,
    *,
    lease_id: Optional[str] = None,
) -> int:
    return allocate_lane_loopback_port(
        f"dast-{validate_lane_id(lane_id)}" if lane_id else "dast-legacy",
        repo_root=repo_root,
        lease_id=lease_id,
    )


def resolve_dast_lane_report_path(
    diag_dir: Path, lane_id: Optional[str], repo_root: Optional[Path | str] = None
) -> Path:
    repo_part = f"_{repo_path_hash12(repo_root)}" if repo_root is not None else ""
    lane_part = f"_{validate_lane_id(lane_id)}" if lane_id else ""
    return diag_dir / f"dast_last_report{repo_part}{lane_part}.json"


def snapshot_overlay_staging_to_nvme(
    stg: Path, norm_lane: Optional[str]
) -> Tuple[Path, Optional[Path]]:
    _assert_staging_not_reparse(stg)
    if not (stg.exists() and stg.is_dir()):
        return stg, None
    snap_root = Path(tempfile.mkdtemp(prefix="nk_dast_stg_")).resolve()
    (snap_root / ".nk_dast_snapshot_marker").write_text("dast_nvme_snapshot\n", encoding="utf-8")
    snap_stg = (
        (snap_root / ".staging" / "lanes" / norm_lane) if norm_lane else (snap_root / ".staging")
    )
    snap_stg.mkdir(parents=True, exist_ok=True)
    try:
        for stg_file in _collect_safe_staging_files(stg, stg.resolve()):
            dst_file = snap_stg / stg_file.relative_to(stg)
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stg_file, dst_file)
        del_m = stg / ".deleted_files.json"
        if del_m.exists() and del_m.is_file() and not is_reparse_entry(del_m):
            shutil.copy2(del_m, snap_stg / ".deleted_files.json")
    except Exception:
        safe_rmtree(snap_root)
        raise
    return snap_stg, snap_root


def cleanup_nvme_staging_snapshot(snap_root: Optional[Path]) -> None:
    if snap_root is not None:
        safe_rmtree(snap_root)


@contextmanager
def nvme_staging_snapshot_ctx(stg: Path, norm_lane: Optional[str]) -> Iterator[Path]:
    snap_stg, snap_root = snapshot_overlay_staging_to_nvme(stg, norm_lane)
    try:
        yield snap_stg
    finally:
        cleanup_nvme_staging_snapshot(snap_root)


def remove_junction_safely(junction_path: Path) -> bool:
    """Scollega una junction NTFS o symlink senza cancellare i file della directory target."""
    if not (
        junction_path.exists() or junction_path.is_symlink() or is_reparse_entry(junction_path)
    ):
        return True
    if not (is_reparse_entry(junction_path) or junction_path.is_symlink()):
        raise ValueError(
            f"Rifiuto remove_junction_safely su directory reale non reparse: {junction_path}"
        )
    try:
        os.rmdir(junction_path)
    except OSError:
        os.unlink(junction_path)
    return not (junction_path.exists() or is_reparse_entry(junction_path))


def detect_frontend_project(project_dir: Path) -> Dict[str, Any]:
    """Rileva progetto Frontend Node/TS-JS ed eventuali cartelle e2e vuote."""
    prof = detect_project_profile(project_dir)
    pkg_present = bool(prof["has_frontend"])
    return {
        "is_frontend": pkg_present,
        "package_json_present": pkg_present,
        "scripts": dict(prof["fe_scripts"]),
        "has_e2e_dir": bool(prof["has_e2e_dir"]),
        "e2e_test_files_count": int(prof["e2e_test_files_count"]),
        "empty_e2e_dir": bool(prof["empty_e2e_dir"]),
    }


def _copy_frontend_project_tree(src_root: Path, dst_root: Path) -> None:
    if not src_root.is_dir() or is_reparse_entry(src_root):
        return
    src_res, dst_res = src_root.resolve(), dst_root.resolve()
    for walk_root, dirs, files in os.walk(src_res, followlinks=False):
        w_p = Path(walk_root)
        dirs[:] = [
            d
            for d in sorted(dirs)
            if d not in _FE_SKIP_DIRS
            and not is_reparse_entry(w_p / d)
            and (w_p / d).resolve() != dst_res
            and dst_res not in (w_p / d).resolve().parents
        ]
        rel_dir = w_p.relative_to(src_res)
        for fname in sorted(files):
            if (
                not fname.endswith((".pyc", ".pyo"))
                and not is_reparse_entry(src_f := w_p / fname)
                and src_f.is_file()
            ):
                dst_f = dst_root / rel_dir / fname
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_f, dst_f)


def _resolve_fe_staging_dir(
    repo_root: Path, lane_id: str, overlay_staging: bool, staging_dir: Optional[Path]
) -> Optional[Path]:
    is_default_lane = lane_id in ("fe_default", "fe_cli")
    if staging_dir is not None:
        return resolve_staging_dir(
            repo_root, lane_id=None if is_default_lane else lane_id, staging_dir=staging_dir
        )[0]
    if not is_default_lane:
        lane_stg = repo_root / ".staging" / "lanes" / lane_id
        if lane_stg.is_dir() or is_reparse_entry(lane_stg):
            return lane_stg
    return (repo_root / ".staging") if overlay_staging else None


def _apply_fe_staging_overlay(shadow_dir: Path, eff_stg: Optional[Path]) -> None:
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
    root = Path(repo_root).resolve()
    fe_sub = resolve_frontend_dir(root) or root
    nm_cand = root / "node_modules"
    if not nm_cand.is_dir() and (fe_sub / "node_modules").is_dir():
        nm_cand = fe_sub / "node_modules"
    return (
        root,
        (nm_cand if nm_cand.is_dir() else None),
        bool(overlay_staging or lane_id or staging_dir),
    )


def _clamp_port_bounds(port_min: int, port_max: int) -> Tuple[int, int]:
    return (18000, 28999) if (port_min > port_max or port_min <= 0) else (port_min, port_max)


def _is_vitest_runner(info: Dict[str, Any], fe_scripts: Dict[str, Any]) -> bool:
    test_script = str(fe_scripts.get("test") or "").lower()
    return ("vitest" in info.get("fe_frameworks", ())) or ("vitest" in test_script)


def _build_fe_test_cmd(info: Dict[str, Any], cmd_override: Optional[Sequence[str]]) -> List[str]:
    if cmd_override is not None:
        return list(cmd_override)
    fe_scripts = info.get("fe_scripts") or {}
    if "test" not in fe_scripts:
        return []
    pm = str(info.get("package_manager") or "npm")
    if pm in ("pnpm", "yarn"):
        return [pm, "test"]
    return (
        ["npm", "test", "--", "--run"] if _is_vitest_runner(info, fe_scripts) else ["npm", "test"]
    )


__all__ = [
    "_FE_SKIP_DIRS",
    "_apply_deleted_tombstones",
    "_apply_fe_staging_overlay",
    "_assert_staging_not_reparse",
    "_build_fe_test_cmd",
    "_clamp_port_bounds",
    "_collect_safe_staging_files",
    "_collect_safe_walk_files",
    "_copy_frontend_project_tree",
    "_dir_exceeds_bytes",
    "_filter_safe_walk_subdirs",
    "_is_blocked_reparse",
    "_is_vitest_runner",
    "_iter_safe_walk_files",
    "_parse_deleted_files_manifest",
    "_resolve_fe_overlay_args",
    "_resolve_fe_staging_dir",
    "_resolve_lane_staging_dir",
    "allocate_dast_port",
    "cleanup_nvme_staging_snapshot",
    "detect_frontend_project",
    "nvme_staging_snapshot_ctx",
    "remove_junction_safely",
    "resolve_dast_lane_report_path",
    "snapshot_overlay_staging_to_nvme",
]
