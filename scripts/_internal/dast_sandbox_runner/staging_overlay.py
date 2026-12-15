"""Preparazione Shadow Sandbox, mirroring NVMe, overlay .staging/ e Frontend Shadow Sandbox."""

from __future__ import annotations

import json, os, shutil, tempfile, time, uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

from _internal.dast_sandbox_runner.project_profile import (
    _TRUE_LOCKFILES, _resolve_confined_nm_target, detect_project_profile,
    populate_or_verify_fe_cache, resolve_frontend_dir, verify_nm_manifest,
)
from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.isolated_test_runner import _MIRROR_DIRS, _is_reparse_entry
from _internal.nk_common.lane_leases import allocate_lane_loopback_port, register_runtime_lease, release_runtime_lease
from _internal.nk_common.nvme_base_cache import (
    _ROOT_ALLOWED_SUFFIXES, _ROOT_FILES, _is_mirror_ignored_name, _iter_mirror_subdir_names,
    _mirror_project_base, safe_rmtree, unlink_cow_target,
)
from _internal.nk_common.nvme_storage_guards import is_temp_workspace, repo_path_hash12
from _internal.nk_common.paths import is_valid_owner_cid, resolve_staging_dir, validate_lane_id
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
from _internal.nk_hook_gate.browser_loopback_state import grant_browser_loopback_session, revoke_browser_loopback_session

from . import DAST_MAX_OUTPUT_BYTES, _split_cmd_tokens, assert_no_node_modules_mutation_cmd
from .sandbox_fs import (
    ShadowSandbox, _build_sanitized_sandbox_env, _resolve_confined_sandbox_path,
    _strip_builder_holdouts_from_sandbox, _truncate_utf8_bytes,
)
from .win32_job import _run_job_isolated_subprocess

_EXCLUDED_TOP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules", ".staging", ".mypy_cache", ".ruff_cache", ".wal"})
_FE_SKIP_DIRS = frozenset({"node_modules", ".staging", ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".wal"})


def _is_blocked_reparse(entry: Path, base_resolved: Path) -> bool:
    if not _is_reparse_entry(entry):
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
        dirs[:] = [d for d in dirs if not _is_reparse_entry(Path(walk_root) / d)]
        for fname in files:
            sub = Path(walk_root) / fname
            if not _is_reparse_entry(sub) and sub.is_file():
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


def _should_ignore_sandbox_entry(cand: Path, name: str, src_path: Path, root_resolved: Path, in_trk: bool, in_heavy_dir: bool, max_heavy_bytes: int) -> bool:
    try:
        if _is_mirror_ignored_name(name, src_path, in_trk) or _is_blocked_reparse(cand, root_resolved):
            return True
        if not (in_heavy_dir or name.lower() == "data"):
            return False
        return (cand.is_file() and cand.stat().st_size > max_heavy_bytes) or (cand.is_dir() and _dir_exceeds_bytes(cand, max_heavy_bytes))
    except OSError:
        return True


def _build_sandbox_ignore_fn(root: Path, max_heavy_bytes: int) -> Callable[[str, List[str]], set[str]]:
    root_resolved, trk_root = root.resolve(), (root.resolve() / "nk_tracking").resolve()
    base_ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".git", ".venv", "venv", "node_modules", ".wal", ".mypy_cache", ".ruff_cache", "*.pem", "*.key", ".env", ".env.*")

    def _sandbox_ignore_heavy(src: str, names: List[str]) -> set[str]:
        ignored, src_path = set(base_ignore(src, names)), Path(src)
        src_res = src_path.resolve()
        in_trk, in_heavy_dir = (src_res == trk_root or trk_root in src_res.parents), ("data" in {pt.lower() for pt in src_path.parts})
        for name in names:
            if name not in ignored and _should_ignore_sandbox_entry(src_path / name, name, src_path, root_resolved, in_trk, in_heavy_dir, max_heavy_bytes):
                ignored.add(name)
        return ignored

    return _sandbox_ignore_heavy


def _filter_safe_walk_subdirs(walk_p: Path, dirs: List[str], stg_resolved: Path, is_top: bool) -> List[str]:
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


def _collect_safe_walk_files(walk_p: Path, files: List[str], stg_resolved: Path, is_top: bool) -> List[Path]:
    out: List[Path] = []
    for fname in sorted(files):
        if is_top and is_lane_container_entry((fname,)):
            continue
        fpath = walk_p / fname
        if _is_blocked_reparse(fpath, stg_resolved):
            raise ValueError(f"Symlink esterno o junction bloccato nell'overlay staging: {fpath}")
        if fpath.is_file() and "__pycache__" not in fpath.parts and fname not in (".gitkeep", ".deleted_files.json"):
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


def _should_copy_root_dir(item: Path, copied_dirs: set[str]) -> bool:
    return item.is_dir() and not item.name.startswith(".") and item.name not in _EXCLUDED_TOP_DIRS and item.name not in copied_dirs


def _copy_root_file_cow(src: Path, dst: Path) -> None:
    unlink_cow_target(dst)
    shutil.copy2(src, dst)


def _copy_allowed_root_files(root: Path, root_resolved: Path, sb: ShadowSandbox, ignore_fn: Optional[Callable[[str, List[str]], set[str]]] = None, copied_dirs: Optional[set[str]] = None) -> None:
    allowed_root_names, allowed_root_exts = set(_ROOT_FILES), {".py", *_ROOT_ALLOWED_SUFFIXES}
    excluded_root_suffixes = (".db", ".sqlite", ".sqlite3", ".env", ".zip", ".wal", ".shm", ".pem", ".key")
    seen_dirs = copied_dirs if copied_dirs is not None else set(_MIRROR_DIRS)
    for item in root.iterdir():
        if _is_blocked_reparse(item, root_resolved):
            continue
        if _should_copy_root_dir(item, seen_dirs):
            shutil.copytree(item, _resolve_confined_sandbox_path(sb.sandbox_dir, item.name), dirs_exist_ok=True, ignore=ignore_fn)
            seen_dirs.add(item.name)
        elif item.is_file() and not item.name.startswith((".coverage", ".env")) and not item.name.lower().endswith(excluded_root_suffixes) and (item.name in allowed_root_names or item.suffix.lower() in allowed_root_exts) and item.stat().st_size <= 50 * 1024 * 1024:
            _copy_root_file_cow(item, _resolve_confined_sandbox_path(sb.sandbox_dir, item.name))


def _mirror_evaluator_github_dir(root: Path, root_resolved: Path, sb: ShadowSandbox, norm_prof: str, max_heavy_bytes: int, root_ignore_fn: Optional[Callable[[str, List[str]], set[str]]]) -> None:
    if norm_prof != "evaluator":
        return
    src_gh = root / ".github"
    if src_gh.is_dir() and not _is_blocked_reparse(src_gh, root_resolved):
        shutil.copytree(src_gh, _resolve_confined_sandbox_path(sb.sandbox_dir, ".github"), dirs_exist_ok=True, ignore=root_ignore_fn)
        return
    if (parent_root := root.parent) == root:
        return
    parent_gh, parent_res = parent_root / ".github", parent_root.resolve()
    if parent_gh.is_dir() and not _is_blocked_reparse(parent_gh, parent_res):
        shutil.copytree(parent_gh, _resolve_confined_sandbox_path(sb.sandbox_dir, ".github"), dirs_exist_ok=True, ignore=_build_sandbox_ignore_fn(parent_res, max_heavy_bytes))


def _populate_sandbox_base(root: Path, root_resolved: Path, sb: ShadowSandbox, norm_prof: str, max_heavy_data_bytes: int, ignore_fn: Callable[[str, List[str]], set[str]]) -> None:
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
    return (root_resolved / ".staging" / "lanes" / validate_lane_id(lane_id)) if (lane_id and stg.resolve() == (root_resolved / ".staging")) else stg


def _assert_staging_not_reparse(stg: Path, *, reparse_check: Optional[Callable[[Path], bool]] = None) -> None:
    rep_fn = reparse_check or _is_reparse_entry
    if stg.is_symlink() or rep_fn(stg):
        raise ValueError(f"Symlink o junction vietato sulla directory .staging: {stg}")


def _apply_deleted_tombstones(eff_stg: Path, sb: ShadowSandbox, sb_root_resolved: Path) -> List[str]:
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


def prepare_staging_overlay(root: Path, stg: Path, sb: ShadowSandbox, norm_prof: str, *, lane_id: Optional[str] = None, reparse_check: Optional[Callable[[Path], bool]] = None) -> Tuple[List[str], List[str], List[str]]:
    """Popola la ShadowSandbox con allowlist _MIRROR_DIRS/extra, .staging/[lanes/<id>/] e tombstones."""
    max_heavy_data_bytes, root_resolved = 5 * 1024 * 1024, root.resolve()
    eff_stg, ignore_fn = _resolve_lane_staging_dir(root_resolved, stg, lane_id), _build_sandbox_ignore_fn(root_resolved, 5 * 1024 * 1024)
    overlay_files, deleted_applied, stripped_holdouts = [], [], []
    _populate_sandbox_base(root, root_resolved, sb, norm_prof, max_heavy_data_bytes, ignore_fn)
    _assert_staging_not_reparse(eff_stg, reparse_check=reparse_check)
    if eff_stg.exists() and eff_stg.is_dir():
        for stg_file in _collect_safe_staging_files(eff_stg, eff_stg.resolve()):
            rel = stg_file.relative_to(eff_stg)
            if rel.parts and rel.parts[0].lower() == "data":
                try:
                    if stg_file.stat().st_size > max_heavy_data_bytes:
                        continue
                except OSError:
                    continue
            dst_file = _resolve_confined_sandbox_path(sb.sandbox_dir, rel)
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            unlink_cow_target(dst_file)
            shutil.copy2(stg_file, dst_file)
            overlay_files.append(rel.as_posix())
        deleted_applied = _apply_deleted_tombstones(eff_stg, sb, sb.sandbox_dir.resolve())
    if norm_prof == "builder":
        stripped_holdouts = _strip_builder_holdouts_from_sandbox(sb.sandbox_dir)
    return overlay_files, deleted_applied, stripped_holdouts


def allocate_dast_port(lane_id: Optional[str], repo_root: Optional[Path | str] = None, *, lease_id: Optional[str] = None) -> int:
    return allocate_lane_loopback_port(f"dast-{validate_lane_id(lane_id)}" if lane_id else "dast-legacy", repo_root=repo_root, lease_id=lease_id)


def resolve_dast_lane_report_path(diag_dir: Path, lane_id: Optional[str], repo_root: Optional[Path | str] = None) -> Path:
    repo_part = f"_{repo_path_hash12(repo_root)}" if repo_root is not None else ""
    lane_part = f"_{validate_lane_id(lane_id)}" if lane_id else ""
    return diag_dir / f"dast_last_report{repo_part}{lane_part}.json"


def snapshot_overlay_staging_to_nvme(stg: Path, norm_lane: Optional[str]) -> Tuple[Path, Optional[Path]]:
    _assert_staging_not_reparse(stg)
    if not (stg.exists() and stg.is_dir()):
        return stg, None
    snap_root = Path(tempfile.mkdtemp(prefix="nk_dast_stg_")).resolve()
    (snap_root / ".nk_dast_snapshot_marker").write_text("dast_nvme_snapshot\n", encoding="utf-8")
    snap_stg = (snap_root / ".staging" / "lanes" / norm_lane) if norm_lane else (snap_root / ".staging")
    snap_stg.mkdir(parents=True, exist_ok=True)
    try:
        for stg_file in _collect_safe_staging_files(stg, stg.resolve()):
            dst_file = snap_stg / stg_file.relative_to(stg)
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
    if not (junction_path.exists() or junction_path.is_symlink() or is_reparse_entry(junction_path)):
        return True
    if not (is_reparse_entry(junction_path) or junction_path.is_symlink()):
        raise ValueError(f"Rifiuto remove_junction_safely su directory reale non reparse: {junction_path}")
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
        dirs[:] = [d for d in sorted(dirs) if d not in _FE_SKIP_DIRS and not is_reparse_entry(w_p / d) and (w_p / d).resolve() != dst_res and dst_res not in (w_p / d).resolve().parents]
        rel_dir = w_p.relative_to(src_res)
        for fname in sorted(files):
            if not fname.endswith((".pyc", ".pyo")) and not is_reparse_entry(src_f := w_p / fname) and src_f.is_file():
                dst_f = dst_root / rel_dir / fname
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_f, dst_f)


def _copy_nm_tree(cur_src: Path, cur_dst: Path, src_res: Path, active: frozenset[Path]) -> None:
    cur_real = cur_src.resolve(strict=True)
    next_active = active | {cur_real}
    for walk_root, dirs, files in os.walk(cur_src, followlinks=False):
        w_p, w_real = Path(walk_root), Path(walk_root).resolve(strict=True)
        rel_dir, keep_dirs = w_p.relative_to(cur_src), []
        for d in sorted(dirs):
            if not is_reparse_entry(src_d := w_p / d):
                keep_dirs.append(d)
            elif (tgt_d := _resolve_confined_nm_target(src_d, src_res)).is_dir() and tgt_d not in next_active and tgt_d != w_real and not (tgt_d in w_real.parents and tgt_d.is_relative_to(cur_real)):
                _copy_nm_tree(tgt_d, cur_dst / rel_dir / d, src_res, next_active)
        dirs[:] = keep_dirs
        for fname in sorted(files):
            eff_f = _resolve_confined_nm_target(src_f, src_res) if is_reparse_entry(src_f := w_p / fname) else src_f
            if eff_f.is_file():
                (dst_f := cur_dst / rel_dir / fname).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(eff_f, dst_f)


def _copy_node_modules_isolated(src_nm: Path, dst_nm: Path) -> None:
    if is_reparse_entry(src_nm):
        raise OSError(f"Reparse point vietato su node_modules: {src_nm}")
    _copy_nm_tree(src_nm, dst_nm, src_nm.resolve(strict=True), frozenset())


def _resolve_fe_staging_dir(repo_root: Path, lane_id: str, overlay_staging: bool, staging_dir: Optional[Path]) -> Optional[Path]:
    is_default_lane = lane_id in ("fe_default", "fe_cli")
    if staging_dir is not None:
        return resolve_staging_dir(repo_root, lane_id=None if is_default_lane else lane_id, staging_dir=staging_dir)[0]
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


def _resolve_fe_overlay_args(repo_root: Union[str, Path], overlay_staging: bool, lane_id: Optional[str], staging_dir: Optional[Union[str, Path]]) -> Tuple[Path, Optional[Path], bool]:
    root = Path(repo_root).resolve()
    fe_sub = resolve_frontend_dir(root) or root
    nm_cand = root / "node_modules"
    if not nm_cand.is_dir() and (fe_sub / "node_modules").is_dir():
        nm_cand = fe_sub / "node_modules"
    return root, (nm_cand if nm_cand.is_dir() else None), bool(overlay_staging or lane_id or staging_dir)


def _clamp_port_bounds(port_min: int, port_max: int) -> Tuple[int, int]:
    return (18000, 28999) if (port_min > port_max or port_min <= 0) else (port_min, port_max)


def _copy_verified_host_node_modules(host_nm: Path, dst_nm: Path) -> None:
    if is_reparse_entry(host_nm):
        raise ValueError(f"Reparse point vietato su host_node_modules: {host_nm}")
    _copy_node_modules_isolated(host_nm, dst_nm)


def _attach_cached_node_modules(shadow_dir: Path, fe_cache_root: Optional[Path]) -> None:
    fe_dir = resolve_frontend_dir(shadow_dir) or shadow_dir
    res = populate_or_verify_fe_cache(fe_dir, cache_root=fe_cache_root)
    if not res.get("ready"):
        return
    nm_src = Path(str(res["node_modules_dir"]))
    ok_pre, err_pre = verify_nm_manifest(nm_src.parent)
    if not ok_pre:
        raise ValueError(f"Integrita cache FE pre-attach fallita: {err_pre}")
    _copy_node_modules_isolated(nm_src, fe_dir / "node_modules")
    ok_post, err_post = verify_nm_manifest(nm_src.parent)
    if not ok_post:
        raise ValueError(f"Integrita cache FE post-attach fallita: {err_post}")


class FrontendShadowSandbox:
    """Sandbox isolata per suite frontend con porte dedicate, lease e cache esterna node_modules."""

    def __init__(
        self, repo_root: Union[str, Path], *, lane_id: str = "fe_default", conversation_id: str = "",
        host_node_modules: Optional[Path] = None, lease_registry_path: Optional[Path] = None,
        overlay_staging: bool = False, staging_dir: Optional[Union[str, Path]] = None,
        use_external_cache: bool = False, fe_cache_root: Optional[Path] = None,
        reparse_check: Optional[Callable[[Path], bool]] = None,
    ) -> None:
        self.repo_root, self.lane_id, self.conversation_id = Path(repo_root).resolve(), validate_lane_id(lane_id), conversation_id
        self.host_node_modules = Path(host_node_modules).resolve() if host_node_modules else None
        self.lease_registry_path, self.overlay_staging = lease_registry_path, bool(overlay_staging)
        self.staging_dir = Path(staging_dir).resolve() if staging_dir else None
        self.use_external_cache = bool(use_external_cache)
        self.fe_cache_root = Path(fe_cache_root).resolve() if fe_cache_root else None
        self._reparse_check: Callable[[Path], bool] = reparse_check or is_reparse_entry
        self.shadow_dir: Optional[Path] = None
        self.fe_port, self.be_port, self.lease_id, self._port_lease_ids = 0, 0, "", []

    def _release_temp_port_leases(self) -> None:
        while self._port_lease_ids:
            release_runtime_lease(self._port_lease_ids.pop(), registry_path=self.lease_registry_path)

    def _cleanup_resources(self) -> None:
        try:
            if self.shadow_dir is not None:
                safe_rmtree(self.shadow_dir)
        finally:
            try:
                self._release_temp_port_leases()
            finally:
                try:
                    if self.lease_id:
                        release_runtime_lease(self.lease_id, registry_path=self.lease_registry_path)
                finally:
                    if is_valid_owner_cid(self.conversation_id):
                        revoke_browser_loopback_session(self.repo_root, self.conversation_id)

    def _alloc_port_tracked(self, suffix: str, *, port_min: int = 18000, port_max: int = 28999) -> int:
        port_min, port_max = _clamp_port_bounds(port_min, port_max)
        tmp_lid = f"fe_tmp_{self.lane_id}_{suffix}_{uuid.uuid4().hex[:8]}"
        self._port_lease_ids.append(tmp_lid)
        return allocate_lane_loopback_port(f"{self.lane_id}_{suffix}", port_min=port_min, port_max=port_max, repo_root=self.repo_root, lease_id=tmp_lid, registry_path=self.lease_registry_path)

    def _attach_isolated_node_modules(self) -> None:
        if self.shadow_dir is None:
            return
        fe_dir = resolve_frontend_dir(self.shadow_dir) or self.shadow_dir
        if self.host_node_modules is not None and self.host_node_modules.is_dir():
            _copy_verified_host_node_modules(self.host_node_modules, fe_dir / "node_modules")
        elif self.use_external_cache:
            _attach_cached_node_modules(self.shadow_dir, self.fe_cache_root)

    def __enter__(self) -> FrontendShadowSandbox:
        self.shadow_dir = Path(tempfile.mkdtemp(prefix=f"nk_fe_shadow_{self.lane_id}_")).resolve()
        try:
            self.fe_port, self.be_port = self._alloc_port_tracked("fe"), self._alloc_port_tracked("be")
            if self.be_port == self.fe_port:
                lo, hi = (self.fe_port + 1, 28999) if self.fe_port < 28999 else (18000, 28998)
                self.be_port = self._alloc_port_tracked("be2", port_min=lo, port_max=hi)
            self.lease_id = str(register_runtime_lease(self.repo_root, lane_id=self.lane_id, conversation_id=self.conversation_id, ports=(self.fe_port, self.be_port), registry_path=self.lease_registry_path)["lease_id"])
            self._release_temp_port_leases()
            if is_valid_owner_cid(self.conversation_id):
                grant_browser_loopback_session(self.repo_root, self.conversation_id, ports=(self.fe_port, self.be_port), lease_id=self.lease_id)
            _copy_frontend_project_tree(self.repo_root, self.shadow_dir)
            _apply_fe_staging_overlay(self.shadow_dir, _resolve_fe_staging_dir(self.repo_root, self.lane_id, self.overlay_staging, self.staging_dir))
            self._attach_isolated_node_modules()
            return self
        except Exception:
            self._cleanup_resources()
            raise

    def run_command(self, cmd: Sequence[str], *, env: Optional[Dict[str, str]] = None, timeout_sec: float = 60.0, run_sub_fn: Any = None) -> Any:
        if self.shadow_dir is None:
            raise RuntimeError("FrontendShadowSandbox non attivo")
        assert_no_node_modules_mutation_cmd(cmd)
        run_env = _build_sanitized_sandbox_env(env)
        run_env["PORT"], run_env["API_PORT"] = str(self.fe_port), str(self.be_port)
        fe_cwd = resolve_frontend_dir(self.shadow_dir) or self.shadow_dir
        return (run_sub_fn or _run_job_isolated_subprocess)(list(cmd), cwd=fe_cwd, env=run_env, timeout_sec=timeout_sec)

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self._cleanup_resources()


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
    return ["npm", "test", "--", "--run"] if _is_vitest_runner(info, fe_scripts) else ["npm", "test"]


def evaluate_frontend_test_suite(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any,
    *, lane_id: Optional[str] = None, cmd_override: Optional[Sequence[str]] = None,
    use_external_cache: bool = True, fe_cache_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue e valuta una suite test TS/JS in Shadow Sandbox senza falsi verdi."""
    fe_dir = resolve_frontend_dir(sb_dir) or sb_dir
    info = detect_project_profile(sb_dir)
    if info["empty_e2e_dir"]:
        return {"executed": True, "passed": False, "exit_code": 5, "runner": "frontend", "error": "Cartella e2e/ o playwright/ vuota (anti-false-green gate)", "stdout": "", "stderr": ""}
    if not (cmd := _build_fe_test_cmd(info, cmd_override)):
        return {"executed": True, "passed": False, "exit_code": 5, "runner": "frontend", "error": "Nessuno script test configurato in package.json", "stdout": "", "stderr": ""}
    try:
        assert_no_node_modules_mutation_cmd(cmd)
    except ValueError as exc:
        return {"executed": True, "passed": False, "exit_code": 2, "runner": "frontend", "error": str(exc), "stdout": "", "stderr": str(exc)}
    if use_external_cache and not (fe_dir / "node_modules").exists():
        _attach_cached_node_modules(fe_dir, fe_cache_root)
    if run_sub_fn is _run_job_isolated_subprocess:
        if shutil.which(cmd[0]) is None:
            return {"executed": False, "passed": None, "status": "TOOL_MISSING", "exit_code": 127, "runner": "frontend", "reason": f"pm_missing:{cmd[0]}", "error": f"Package manager mancante: {cmd[0]}", "stdout": "", "stderr": ""}
        if not (fe_dir / "node_modules").exists() and (fe_dir / "package.json").is_file() and not any((fe_dir / lf).is_file() for lf in _TRUE_LOCKFILES):
            return {"executed": False, "passed": None, "status": "UNVERIFIED", "exit_code": 0, "runner": "frontend", "reason": "fe_deps_not_installed", "stdout": "", "stderr": ""}
    eff_fe_lane = f"fe-{validate_lane_id(lane_id)}" if lane_id else "fe-legacy"
    fe_lease_id, fe_env = f"fe_eval_{eff_fe_lane}_{uuid.uuid4().hex[:8]}", dict(env)
    try:
        fe_env["NK_FE_PORT"] = str(allocate_lane_loopback_port(eff_fe_lane, lease_id=fe_lease_id))
        t0 = time.perf_counter()
        proc = run_sub_fn(cmd, cwd=fe_dir, env=fe_env, timeout_sec=timeout_sec)
        return {
            "executed": True, "passed": proc.returncode == 0, "exit_code": proc.returncode, "runner": "frontend",
            "duration_s": round(time.perf_counter() - t0, 3), "stdout": _truncate_utf8_bytes(proc.stdout or "", DAST_MAX_OUTPUT_BYTES),
            "stderr": _truncate_utf8_bytes(proc.stderr or "", DAST_MAX_OUTPUT_BYTES),
        }
    finally:
        release_runtime_lease(fe_lease_id)


def run_fe_shadow_cli_command(
    repo_root: Union[str, Path], fe_cmd: str, lane_id: Optional[str] = None,
    *, timeout_sec: float = 60.0, as_json: bool = False, overlay_staging: bool = False,
    staging_dir: Optional[Union[str, Path]] = None, use_external_cache: bool = True,
) -> int:
    """Esegue un comando test FE dentro FrontendShadowSandbox con overlay staging e cleanup garantito."""
    root, host_nm, use_overlay = _resolve_fe_overlay_args(repo_root, overlay_staging, lane_id, staging_dir)
    eff_lane = validate_lane_id(lane_id) if lane_id else "fe_cli"
    try:
        assert_no_node_modules_mutation_cmd(fe_cmd)
        if not (cmd_toks := _split_cmd_tokens(fe_cmd)):
            raise ValueError("Comando --fe-cmd vuoto")
    except ValueError as exc:
        payload = {"status": "FAIL", "passed": False, "exit_code": 2, "lane_id": eff_lane, "error": str(exc)}
        print(json.dumps(payload, indent=2, ensure_ascii=False) if as_json else f"[FE-SHADOW] FAIL: {exc}")
        return 2
    eff_ext_cache = bool(use_external_cache and host_nm is None)
    with FrontendShadowSandbox(root, lane_id=eff_lane, host_node_modules=host_nm, overlay_staging=use_overlay, staging_dir=staging_dir, use_external_cache=eff_ext_cache) as sb:
        proc = sb.run_command(cmd_toks, timeout_sec=timeout_sec)
        rc = 0 if proc.returncode == 0 else (int(proc.returncode) or 1)
        payload = {"status": "PASS" if rc == 0 else "FAIL", "passed": rc == 0, "exit_code": rc, "lane_id": sb.lane_id, "fe_port": sb.fe_port, "be_port": sb.be_port, "stdout": _truncate_utf8_bytes(proc.stdout or "", DAST_MAX_OUTPUT_BYTES), "stderr": _truncate_utf8_bytes(proc.stderr or "", DAST_MAX_OUTPUT_BYTES)}
    print(json.dumps(payload, indent=2, ensure_ascii=False) if as_json else f"[FE-SHADOW] {payload['status']} | Exit: {rc}")
    return rc
