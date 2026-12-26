# [ROLE]: Staging-over-production Python overlay scan root and file resolver.
"""Risoluzione fail-closed di root e file .py in modalita --overlay-staging."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.paths import (
    normalize_rel_posix,
    resolve_staging_dir,
    strip_staging_rel_parts,
)
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

_SCAN_ROOT_DIRS: Tuple[str, ...] = (
    "scripts",
    "src_app",
    "tests",
    "src",
    "app",
    "components",
    "lib",
    "pages",
    "frontend",
    "backend",
    "packages",
    "apps",
    "server",
)
_DEFAULT_ROOT_CANDIDATES: Tuple[str, ...] = _SCAN_ROOT_DIRS


def _norm_rel(rel_path: str) -> str:
    return normalize_rel_posix(rel_path, strip_trailing=True, lower_nt=True)


def is_deleted_rel_path(rel_posix: str, deleted_norm: Set[str]) -> bool:
    """True se il percorso relativo o una sua directory padre figura in .deleted_files.json."""
    key = _norm_rel(rel_posix)
    return bool(key) and (key in deleted_norm or any(key.startswith(f"{d}/") for d in deleted_norm))


def _is_dast_snapshot_root(parts: Tuple[str, ...], idx: int) -> bool:
    snap_root = Path(*parts[:idx]).resolve()
    marker = snap_root / ".nk_dast_snapshot_marker"
    return (
        snap_root.is_relative_to(Path(tempfile.gettempdir()).resolve())
        and marker.is_file()
        and not is_reparse_entry(marker)
    )


def _infer_lane_prod_root(raw_targets: Sequence[Tuple[str, bool]], lane_arg: str) -> Optional[Path]:
    for rt, _req_dir in raw_targets:
        if rt.strip() and rt.lower() != "all":
            rp = Path(rt).resolve()
            idx, _rel, det_lane = strip_staging_rel_parts(rp.parts)
            if idx > 0 and det_lane == lane_arg and not _is_dast_snapshot_root(rp.parts, idx):
                return Path(*rp.parts[:idx]).resolve()
    return None


def _resolve_base_prod_root(
    prod_root: Path,
    stage_arg: Optional[str],
    lane_arg: Optional[str],
    raw_targets: Sequence[Tuple[str, bool]],
) -> Path:
    if (
        lane_arg
        and not stage_arg
        and (inferred := _infer_lane_prod_root(raw_targets, lane_arg)) is not None
    ):
        return inferred
    return prod_root


def _resolve_explicit_overlay_roots(
    prod_root: Path,
    stage_arg: Optional[str],
    lane_arg: Optional[str],
    raw_targets: Sequence[Tuple[str, bool]] = (),
) -> Tuple[Path, Path]:
    prod_root = _resolve_base_prod_root(prod_root, stage_arg, lane_arg, raw_targets)
    stage_root, _lane = resolve_staging_dir(prod_root, lane_id=lane_arg, staging_dir=stage_arg)
    idx, _rel, _det_lane = strip_staging_rel_parts(stage_root.parts)
    if idx > 0 and not _is_dast_snapshot_root(stage_root.parts, idx):
        prod_root = Path(*stage_root.parts[:idx])
    return prod_root, stage_root


def resolve_overlay_roots(
    args: Any, scan_root: Path, raw_targets: Sequence[Tuple[str, bool]]
) -> Tuple[Path, Path]:
    """Individua (prod_root, stage_root) supportando --stage-dir e --lane-id."""
    prod_root = scan_root.resolve()
    stage_arg, lane_arg = getattr(args, "stage_dir", None), getattr(args, "lane_id", None)
    if stage_arg or lane_arg:
        return _resolve_explicit_overlay_roots(prod_root, stage_arg, lane_arg, raw_targets)
    stage_root = (prod_root / ".staging").resolve()
    if stage_root.is_dir():
        return prod_root, stage_root
    for rt, _req_dir in raw_targets:
        if rt.lower() != "all" and rt.strip():
            rp = Path(rt).resolve()
            for anc in (rp, rp.parent, rp.parent.parent):
                if (anc / ".staging").is_dir():
                    return anc, (anc / ".staging").resolve()
    return prod_root, stage_root


def load_deleted_manifest_set(stage_root: Path) -> Set[str]:
    """Carica e normalizza i path in .deleted_files.json tramite parse_deleted_files_manifest."""
    return {
        n
        for n in (
            _norm_rel(it) for it in parse_deleted_files_manifest(stage_root / ".deleted_files.json")
        )
        if n
    }


def _iter_py_entries(sub: Optional[Path]) -> List[Path]:
    if sub is None or not sub.exists():
        return []
    if sub.is_file():
        return [sub] if sub.suffix == ".py" else []
    return (
        [f for f in sorted(sub.rglob("*.py")) if "__pycache__" not in f.parts]
        if sub.is_dir()
        else []
    )


def _add_prod_py_tree(
    prod_sub: Optional[Path], prod_root: Path, deleted_norm: Set[str], overlay_map: Dict[str, Path]
) -> None:
    for f in _iter_py_entries(prod_sub):
        res = f.resolve()
        if not res.is_relative_to(prod_root):
            continue
        rel_p = res.relative_to(prod_root)
        if ".staging" not in rel_p.parts and not is_deleted_rel_path(
            rel_p.as_posix(), deleted_norm
        ):
            overlay_map[_norm_rel(rel_p.as_posix())] = f


def _add_stg_py_tree(
    stg_sub: Optional[Path], stage_root: Path, deleted_norm: Set[str], overlay_map: Dict[str, Path]
) -> None:
    excl_lanes = stage_root.name == ".staging"
    for f in _iter_py_entries(stg_sub):
        res = f.resolve()
        if not res.is_relative_to(stage_root):
            continue
        rel_p = res.relative_to(stage_root)
        if excl_lanes and is_lane_container_entry(rel_p.parts):
            continue
        rel_k = rel_p.as_posix()
        overlay_map.pop(_norm_rel(rel_k), None) if is_deleted_rel_path(
            rel_k, deleted_norm
        ) else overlay_map.__setitem__(_norm_rel(rel_k), f)


def _merge_subpath_py_overlay(
    prod_sub: Optional[Path],
    stg_sub: Optional[Path],
    prod_root: Path,
    stage_root: Path,
    deleted_norm: Set[str],
    overlay_map: Dict[str, Path],
) -> None:
    _add_prod_py_tree(prod_sub, prod_root, deleted_norm, overlay_map)
    _add_stg_py_tree(stg_sub, stage_root, deleted_norm, overlay_map)


def _collect_all_overlay(
    prod_root: Path,
    stage_root: Path,
    deleted_norm: Set[str],
    overlay_map: Dict[str, Path],
    targets_out: List[Path],
) -> None:
    for cand in _SCAN_ROOT_DIRS:
        prod_sub, stg_sub = prod_root / cand, stage_root / cand
        targets_out.extend(p for p in (prod_sub, stg_sub) if p.is_dir())
        _merge_subpath_py_overlay(
            prod_sub, stg_sub, prod_root, stage_root, deleted_norm, overlay_map
        )
    if stage_root.is_dir():
        _add_stg_py_tree(stage_root, stage_root, deleted_norm, overlay_map)


def _merge_existing_overlay_target(
    p: Path,
    p_res: Path,
    prod_root: Path,
    stage_root: Path,
    deleted_norm: Set[str],
    overlay_map: Dict[str, Path],
    targets_to_scan: List[Path],
) -> None:
    targets_to_scan.append(p)
    if p_res == stage_root:
        _collect_all_overlay(prod_root, stage_root, deleted_norm, overlay_map, targets_to_scan)
    elif stage_root.is_dir() and p_res.is_relative_to(stage_root):
        _merge_subpath_py_overlay(
            prod_root / p_res.relative_to(stage_root),
            p_res,
            prod_root,
            stage_root,
            deleted_norm,
            overlay_map,
        )
    elif p_res.is_relative_to(prod_root):
        _merge_subpath_py_overlay(
            p_res,
            stage_root / p_res.relative_to(prod_root),
            prod_root,
            stage_root,
            deleted_norm,
            overlay_map,
        )
    else:
        _add_prod_py_tree(p_res, p_res.parent, deleted_norm, overlay_map)


def _resolve_require_dir_target(
    p: Path,
    has_explicit_non_stage: bool,
    prod_root: Path,
    stage_root: Path,
    deleted_norm: Set[str],
    overlay_map: Dict[str, Path],
    targets_to_scan: List[Path],
) -> Optional[str]:
    if not p.exists():
        return f"Path does not exist: {p}"
    if not p.is_dir():
        return f"Stage directory is not a directory: {p}"
    if not has_explicit_non_stage:
        _collect_all_overlay(prod_root, stage_root, deleted_norm, overlay_map, targets_to_scan)
    return None


def _resolve_missing_overlay_target(
    p: Path,
    p_res: Path,
    prod_root: Path,
    stage_root: Path,
    deleted_norm: Set[str],
    overlay_map: Dict[str, Path],
    targets_to_scan: List[Path],
) -> Optional[str]:
    if not p_res.is_relative_to(prod_root):
        return f"Path does not exist: {p}"
    stg_only = stage_root / p_res.relative_to(prod_root)
    if not stg_only.exists():
        return f"Path does not exist: {p}"
    targets_to_scan.append(stg_only)
    _merge_subpath_py_overlay(p_res, stg_only, prod_root, stage_root, deleted_norm, overlay_map)
    return None


def _resolve_single_overlay_target(
    raw_target: str,
    require_dir: bool,
    has_explicit_non_stage: bool,
    prod_root: Path,
    stage_root: Path,
    deleted_norm: Set[str],
    overlay_map: Dict[str, Path],
    targets_to_scan: List[Path],
) -> Optional[str]:
    if not require_dir and raw_target.lower() == "all":
        _collect_all_overlay(prod_root, stage_root, deleted_norm, overlay_map, targets_to_scan)
        return None
    if not raw_target.strip():
        return "Empty target/stage-dir path provided."
    p = Path(raw_target)
    if require_dir:
        return _resolve_require_dir_target(
            p,
            has_explicit_non_stage,
            prod_root,
            stage_root,
            deleted_norm,
            overlay_map,
            targets_to_scan,
        )
    p_res = (p if p.is_absolute() else (Path.cwd() / p)).resolve()
    if not p.exists():
        return _resolve_missing_overlay_target(
            p, p_res, prod_root, stage_root, deleted_norm, overlay_map, targets_to_scan
        )
    _merge_existing_overlay_target(
        p, p_res, prod_root, stage_root, deleted_norm, overlay_map, targets_to_scan
    )
    return None


def _check_overlay_scan_roots(
    raw_targets: Sequence[Tuple[str, bool]],
    targets_to_scan: Sequence[Path],
    overlay_map: Dict[str, Path],
) -> Optional[str]:
    return (
        "NO_SCAN_ROOTS: no scannable Python or Frontend root directories found."
        if (
            any(not req and rt.lower() == "all" for rt, req in raw_targets)
            and not targets_to_scan
            and not overlay_map
        )
        else None
    )


def resolve_overlay_scan_files(
    raw_targets: List[Tuple[str, bool]], args: Any, scan_root: Path
) -> Tuple[List[Path], List[Path], Path, Path, Set[str], Optional[str]]:
    """Risolve target e lista file .py in modalita --overlay-staging fail-closed."""
    prod_root, stage_root = resolve_overlay_roots(args, scan_root, raw_targets)
    try:
        deleted_norm = load_deleted_manifest_set(stage_root)
    except ValueError as exc:
        return [], [], prod_root, stage_root, set(), str(exc)
    overlay_map: Dict[str, Path] = {}
    targets_to_scan: List[Path] = []
    has_explicit_non_stage = any(not req_dir for _, req_dir in raw_targets)
    for raw_target, require_dir in raw_targets:
        if err := _resolve_single_overlay_target(
            raw_target,
            require_dir,
            has_explicit_non_stage,
            prod_root,
            stage_root,
            deleted_norm,
            overlay_map,
            targets_to_scan,
        ):
            return [], [], prod_root, stage_root, deleted_norm, err
    if (
        no_roots_err := _check_overlay_scan_roots(raw_targets, targets_to_scan, overlay_map)
    ) is not None:
        return [], [], prod_root, stage_root, deleted_norm, no_roots_err
    return (
        sorted(dict.fromkeys(overlay_map.values())),
        targets_to_scan,
        prod_root,
        stage_root,
        deleted_norm,
        None,
    )


__all__ = [
    "is_deleted_rel_path",
    "load_deleted_manifest_set",
    "resolve_overlay_roots",
    "resolve_overlay_scan_files",
]
