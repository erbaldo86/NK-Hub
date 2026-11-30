"""Preparazione Shadow Sandbox da root e overlay .staging/ per verifica E2E."""

from __future__ import annotations

from contextlib import contextmanager
import json
import shutil
import tempfile
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

from _internal.nk_common.isolated_test_runner import _MIRROR_DIRS, _is_reparse_entry  # noqa: F401
from _internal.nk_common.lane_leases import allocate_lane_loopback_port
from _internal.nk_common.lane_paths import is_lane_container_entry, validate_lane_id  # noqa: F401
from _internal.nk_common.nvme_mirror_helpers import (  # noqa: F401
    _ROOT_ALLOWED_SUFFIXES,
    _ROOT_FILES,
    _iter_mirror_subdir_names,
    _mirror_project_base,
    safe_rmtree,
)
from _internal.nk_common.nvme_storage_guards import is_temp_workspace  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
from _internal.nk_common.win32_mutex import repo_path_hash12

from .sandbox_fs import (
    ShadowSandbox,
    _resolve_confined_sandbox_path,
    _strip_builder_holdouts_from_sandbox,
)
from .staging_overlay_mirror import (
    _EXCLUDED_TOP_DIRS,  # noqa: F401
    _build_sandbox_ignore_fn,
    _collect_safe_staging_files,
    _collect_safe_walk_files,  # noqa: F401
    _copy_allowed_root_files,  # noqa: F401
    _dir_exceeds_bytes,  # noqa: F401
    _filter_safe_walk_subdirs,  # noqa: F401
    _is_blocked_reparse,  # noqa: F401
    _iter_safe_walk_files,  # noqa: F401
    _mirror_evaluator_github_dir,  # noqa: F401
    _populate_sandbox_base,
    _should_copy_root_dir,  # noqa: F401
)


def _parse_deleted_files_manifest(del_manifest: Path) -> List[str]:
    """Valida in modo fail-closed .deleted_files.json riusando il parser SSOT."""
    if not del_manifest.exists():
        return []
    validated = parse_deleted_files_manifest(del_manifest)
    raw = json.loads(del_manifest.read_text(encoding="utf-8-sig"))
    raw_items = raw["deleted_files"] if isinstance(raw, dict) else raw
    if any(not str(item).strip() for item in raw_items):
        raise ValueError(
            "Elemento non valido in .deleted_files.json: attesa stringa non vuota."
        )
    return validated


def _resolve_lane_staging_dir(root_resolved: Path, stg: Path, lane_id: Optional[str]) -> Path:
    if lane_id and stg.resolve() == (root_resolved / ".staging"):
        return root_resolved / ".staging" / "lanes" / validate_lane_id(lane_id)
    return stg


def _assert_staging_not_reparse(stg: Path) -> None:
    if stg.is_symlink() or _is_reparse_entry(stg):
        raise ValueError(f"Symlink o junction vietato sulla directory .staging: {stg}")


def _apply_deleted_tombstones(eff_stg: Path, sb: ShadowSandbox, sb_root_resolved: Path) -> List[str]:
    deleted_applied: List[str] = []
    del_manifest = eff_stg / ".deleted_files.json"
    if not (del_manifest.exists() and del_manifest.is_file()):
        return deleted_applied
    for rel_del in _parse_deleted_files_manifest(del_manifest):
        cand_del = _resolve_confined_sandbox_path(sb.sandbox_dir, rel_del)
        if cand_del.is_relative_to(sb_root_resolved) and cand_del.exists() and cand_del.is_file():
            cand_del.unlink(missing_ok=True)
            deleted_applied.append(rel_del)
    return deleted_applied


def prepare_staging_overlay(
    root: Path,
    stg: Path,
    sb: ShadowSandbox,
    norm_prof: str,
    *,
    lane_id: Optional[str] = None,
) -> Tuple[List[str], List[str], List[str]]:
    """Popola la ShadowSandbox con allowlist _MIRROR_DIRS/extra, .staging/[lanes/<id>/] e tombstones."""
    max_heavy_data_bytes = 5 * 1024 * 1024
    root_resolved = root.resolve()
    eff_stg = _resolve_lane_staging_dir(root_resolved, stg, lane_id)
    ignore_fn = _build_sandbox_ignore_fn(root_resolved, max_heavy_data_bytes)
    overlay_files, deleted_applied, stripped_holdouts = [], [], []
    sb_root_resolved = sb.sandbox_dir.resolve()

    _populate_sandbox_base(root, root_resolved, sb, norm_prof, max_heavy_data_bytes, ignore_fn)
    _assert_staging_not_reparse(eff_stg)

    if eff_stg.exists() and eff_stg.is_dir():
        stg_resolved = eff_stg.resolve()
        for stg_file in _collect_safe_staging_files(eff_stg, stg_resolved):
            rel = stg_file.relative_to(eff_stg)
            if rel.parts and rel.parts[0].lower() == "data":
                try:
                    if stg_file.stat().st_size > max_heavy_data_bytes:
                        continue
                except OSError:
                    continue
            dst_file = _resolve_confined_sandbox_path(sb.sandbox_dir, rel)
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stg_file, dst_file)
            overlay_files.append(rel.as_posix())
        deleted_applied = _apply_deleted_tombstones(eff_stg, sb, sb_root_resolved)

    if norm_prof == "builder":
        stripped_holdouts = _strip_builder_holdouts_from_sandbox(sb.sandbox_dir)

    return overlay_files, deleted_applied, stripped_holdouts


def allocate_dast_port(
    lane_id: Optional[str],
    repo_root: Optional[Path | str] = None,
    *,
    lease_id: Optional[str] = None,
) -> int:
    """Alloca una porta loopback libera dedicata alla lane DAST."""
    lease_key = f"dast-{validate_lane_id(lane_id)}" if lane_id else "dast-legacy"
    return allocate_lane_loopback_port(lease_key, repo_root=repo_root, lease_id=lease_id)


def resolve_dast_lane_report_path(
    diag_dir: Path,
    lane_id: Optional[str],
    repo_root: Optional[Path | str] = None,
) -> Path:
    """Risolve il percorso report DAST isolato per repo_root e lane nella diag_dir."""
    repo_part = f"_{repo_path_hash12(repo_root)}" if repo_root is not None else ""
    lane_part = f"_{validate_lane_id(lane_id)}" if lane_id else ""
    return diag_dir / f"dast_last_report{repo_part}{lane_part}.json"


def snapshot_overlay_staging_to_nvme(
    stg: Path, norm_lane: Optional[str]
) -> Tuple[Path, Optional[Path]]:
    """Crea uno snapshot NVMe isolato di .staging/[lanes/<id>/] con marker anti-override."""
    _assert_staging_not_reparse(stg)
    if not (stg.exists() and stg.is_dir()):
        return stg, None
    snap_root = Path(tempfile.mkdtemp(prefix="nk_dast_stg_")).resolve()
    (snap_root / ".nk_dast_snapshot_marker").write_text(
        "dast_nvme_snapshot\n", encoding="utf-8"
    )
    snap_stg = (
        (snap_root / ".staging" / "lanes" / norm_lane)
        if norm_lane
        else (snap_root / ".staging")
    )
    snap_stg.mkdir(parents=True, exist_ok=True)
    try:
        stg_resolved = stg.resolve()
        for stg_file in _collect_safe_staging_files(stg, stg_resolved):
            rel = stg_file.relative_to(stg)
            dst_file = snap_stg / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stg_file, dst_file)
        del_m = stg / ".deleted_files.json"
        if del_m.exists() and del_m.is_file() and not _is_reparse_entry(del_m):
            shutil.copy2(del_m, snap_stg / ".deleted_files.json")
    except Exception:
        safe_rmtree(snap_root)
        raise
    return snap_stg, snap_root


def cleanup_nvme_staging_snapshot(snap_root: Optional[Path]) -> None:
    """Rimuove in sicurezza la radice dello snapshot NVMe DAST."""
    if snap_root is not None:
        safe_rmtree(snap_root)


@contextmanager
def nvme_staging_snapshot_ctx(
    stg: Path, norm_lane: Optional[str]
) -> Iterator[Path]:
    """Context manager per snapshot NVMe temporaneo dell'overlay staging."""
    snap_stg, snap_root = snapshot_overlay_staging_to_nvme(stg, norm_lane)
    try:
        yield snap_stg
    finally:
        cleanup_nvme_staging_snapshot(snap_root)
