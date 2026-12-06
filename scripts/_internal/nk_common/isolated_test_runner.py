# -*- coding: utf-8 -*-
"""Runner isolato NVMe per esecuzione pytest detached anti-crash Win32."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.io import atomic_write_json  # noqa: F401
from _internal.nk_common.isolated_test_env import (  # noqa: F401
    WIN32_CREATE_NEW_PROCESS_GROUP,
    WIN32_CREATE_NO_WINDOW,
    WIN32_DETACHED_FLAGS,
    _assemble_detached_pytest_result,
    _build_single_pytest_cmd,
    _extract_pytest_metrics,
    _kill_detached_tree,
    _prepare_detached_env,
    _resolve_junit_flag_path,
    _write_scoped_diag_report,
    win32_detached_flags,
)
from _internal.nk_common.lane_paths import is_lane_container_entry, resolve_staging_dir
from _internal.nk_common.nvme_base_cache import (  # noqa: F401
    clone_nvme_base_to_mirror, sync_nvme_base_cache,
)
from _internal.nk_common.nvme_mirror_helpers import (  # noqa: F401
    _apply_staging_overlay_to_mirror, _build_mirror_ignore, _is_mirror_ignored_name,
    _is_mirror_root_file, _is_safe_local_dir, _is_sibling_projects_parent,
    _iter_mirror_subdir_names, _load_deleted_set, _MIRROR_DIRS, _MIRROR_EXCLUDED_SUFFIXES,
    _mirror_project_base, _resolve_mirror_targets, _ROOT_ALLOWED_SUFFIXES, _ROOT_FILES,
    _sync_staging_tests_for_pytest, safe_rmtree,
)
from _internal.nk_common.nvme_storage_guards import (  # noqa: F401
    FailClosedNamedMutex, is_cloud_mount_path, is_temp_workspace,
)
from _internal.nk_common.paths import (  # noqa: F401
    is_nk_proget_locale_path, normalize_rel_path,
)
from _internal.nk_common.pytest_parallel import (  # noqa: F401
    resolve_coverage_source, run_parallel_pytest_shards, should_use_parallel_shards,
)
from _internal.nk_common.staging_manifest import is_reparse_entry as _is_reparse_entry
from _internal.nk_common.tas_ssot_io import (  # noqa: F401
    parse_deleted_files_manifest, parse_pytest_summary,
)
from _internal.nk_common.win32_mutex import repo_path_hash12

__all__ = [
    "WIN32_CREATE_NEW_PROCESS_GROUP", "WIN32_CREATE_NO_WINDOW", "WIN32_DETACHED_FLAGS",
    "_MIRROR_DIRS", "_ROOT_FILES", "_ROOT_ALLOWED_SUFFIXES", "_MIRROR_EXCLUDED_SUFFIXES",
    "_is_safe_local_dir", "_is_mirror_ignored_name", "_build_mirror_ignore",
    "_apply_staging_overlay_to_mirror", "_sync_staging_tests_for_pytest",
    "_iter_mirror_subdir_names", "_is_sibling_projects_parent", "_is_mirror_root_file",
    "_mirror_project_base", "_load_deleted_set", "_resolve_mirror_targets",
    "win32_detached_flags", "is_temp_workspace", "safe_rmtree",
    "mirror_workspace_to_nvme", "run_detached_pytest",
]


def _collect_staged_py_rel_paths(
    ws_root: Path, staging_dir: Optional[Path], lane_id: Optional[str],
) -> List[str]:
    """Raccoglie i percorsi relativi .py in staging/lane per diff_branch_coverage."""
    stg_src, norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=staging_dir) if (lane_id is not None or staging_dir is not None) else ((ws_root / ".staging").resolve(), None)
    if not (stg_src.is_dir() and not _is_reparse_entry(stg_src)):
        return []
    excl_lanes = norm_lane is None and stg_src.name == ".staging"
    out: List[str] = []
    for fp in sorted(stg_src.rglob("*.py")):
        if not fp.is_file() or "__pycache__" in fp.parts or _is_reparse_entry(fp):
            continue
        rel = fp.relative_to(stg_src)
        if excl_lanes and is_lane_container_entry(rel.parts):
            continue
        out.append(rel.as_posix())
    return out


def _copy_staging_to_mirror(
    mirror_dir: Path, ws_root: Path, staging_dir: Optional[Path], apply_overlay: bool, lane_id: Optional[str]
) -> None:
    """Copia o sovrappone .staging/ (o lane) nel mirror NVMe."""
    stg_src, norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=staging_dir) if (lane_id is not None or staging_dir is not None) else ((ws_root / ".staging").resolve(), None)
    excl_lanes = norm_lane is None and stg_src.name == ".staging"
    if not (stg_src.exists() and not _is_reparse_entry(stg_src) and stg_src.is_dir()):
        return
    stg_res = stg_src.resolve()
    if apply_overlay:
        _apply_staging_overlay_to_mirror(mirror_dir, stg_res, ws_root, exclude_lanes=excl_lanes)
    else:
        shutil.copytree(stg_res, mirror_dir / ".staging", ignore=_build_mirror_ignore(ws_root, exclude_lanes=excl_lanes, stg_dir=stg_res), dirs_exist_ok=True)


def _mirror_sibling_projects(
    mirror_root: Path, ws_root: Path, apply_overlay: bool, overlay_siblings: bool
) -> None:
    """Clona i progetti fratelli sicuri dentro mirror_root se applicabile."""
    if not _is_sibling_projects_parent(ws_root.parent):
        return
    for sib in ws_root.parent.iterdir():
        if sib != ws_root and not sib.name.startswith(".") and _is_safe_local_dir(sib, ws_root.parent):
            sib_dst = mirror_root / sib.name
            _mirror_project_base(sib, sib_dst)
            sib_stg = sib / ".staging"
            if apply_overlay and overlay_siblings and _is_safe_local_dir(sib_stg, sib):
                _apply_staging_overlay_to_mirror(sib_dst, sib_stg.resolve(), sib, exclude_lanes=True)


def _populate_mirror_workspace(
    mirror_root: Path, mirror_dir: Path, ws_root: Path, staging_dir: Optional[Path],
    apply_overlay: bool, mirror_siblings: bool, overlay_siblings: bool, lane_id: Optional[str],
) -> None:
    _mirror_project_base(ws_root, mirror_dir)
    _copy_staging_to_mirror(mirror_dir, ws_root, staging_dir, apply_overlay, lane_id)
    if mirror_siblings:
        _mirror_sibling_projects(mirror_root, ws_root, apply_overlay, overlay_siblings)


def mirror_workspace_to_nvme(
    workspace_root: Path,
    staging_dir: Optional[Path] = None,
    prefix: str = "nk_pytest_iso_",
    apply_overlay: bool = False,
    mirror_siblings: bool = False,
    overlay_siblings: bool = False,
    *,
    lane_id: Optional[str] = None,
) -> Path:
    """Crea una copia isolata del workspace su NVMe in TEMP restituendo mirror_dir."""
    ws_root = Path(workspace_root).resolve()
    mirror_root = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    mirror_dir = mirror_root / (ws_root.name or "NK_Hub")
    try:
        _populate_mirror_workspace(mirror_root, mirror_dir, ws_root, staging_dir, apply_overlay, mirror_siblings, overlay_siblings, lane_id)
    except Exception:
        safe_rmtree(mirror_root)
        raise
    return mirror_dir


def _run_single_detached_proc(
    cmd: List[str], mirror_dir: Path, env: Dict[str, str], log_file: Path, timeout_sec: float
) -> Tuple[int, bool, float, str]:
    """Esegue un singolo processo pytest detached nel mirror NVMe con gestione timeout."""
    timed_out, rc = False, 1
    t0, deadline = time.perf_counter(), time.perf_counter() + max(0.05, float(timeout_sec))
    with open(log_file, "w", encoding="utf-8", errors="replace") as log_fh:
        proc = subprocess.Popen(
            cmd,
            cwd=str(mirror_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            creationflags=win32_detached_flags(),
            shell=False,
        )
        while (polled := proc.poll()) is None:
            if time.perf_counter() >= deadline:
                timed_out, rc = True, -1
                _kill_detached_tree(proc.pid)
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except (OSError, subprocess.SubprocessError, ValueError):
                    rc = -1
                break
            time.sleep(0.05)
        else:
            rc = int(polled)
    return (
        rc,
        timed_out,
        round(time.perf_counter() - t0, 3),
        (log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""),
    )


def _prepare_detached_mirror(
    ws_root: Path, staging_dir: Optional[Path], apply_overlay: bool, lane_id: Optional[str], skip_mirror: bool
) -> Tuple[Path, Path]:
    """Prepara mirror_dir e mirror_root validando skip_mirror esclusivamente in TEMP."""
    if skip_mirror:
        if is_cloud_mount_path(ws_root) or not is_temp_workspace(ws_root):
            raise ValueError(f"[RULE-WIN32-ISOLATED-PYTEST] skip_mirror consentito solo in workspace TEMP locale: {ws_root}")
        return ws_root, Path(tempfile.mkdtemp(prefix="nk_pytest_run_")).resolve()
    mirror_dir = mirror_workspace_to_nvme(ws_root, staging_dir=staging_dir, apply_overlay=apply_overlay, lane_id=lane_id)
    if not apply_overlay and (mirror_dir / ".staging").is_dir():
        _sync_staging_tests_for_pytest(mirror_dir, ws_root)
    return mirror_dir, mirror_dir.parent


def run_detached_pytest(
    workspace_root: Path,
    targets: Sequence[str] = ("tests",),
    extra_args: Sequence[str] = ("-q", "--tb=short"),
    timeout_sec: float = 180.0,
    coverage: bool = False,
    apply_overlay: bool = False,
    staging_dir: Optional[Path] = None,
    log_dir: Optional[Path] = None,
    keep_mirror: bool = False,
    *,
    lane_id: Optional[str] = None,
    skip_mirror: bool = False,
) -> Dict[str, Any]:
    """Esegue pytest in mirror NVMe su TEMP con sharding parallelo o fallback single-process."""
    eff_timeout_sec = float(timeout_sec)
    ws_root = Path(workspace_root).resolve()
    mirror_dir, mirror_root = _prepare_detached_mirror(ws_root, staging_dir, apply_overlay, lane_id, skip_mirror)
    run_id, repo_hash = uuid.uuid4().hex[:10], repo_path_hash12(ws_root)
    diag_dir = Path(log_dir).resolve() if log_dir is not None else (Path(tempfile.gettempdir()) / "nk_diagnostics")
    diag_dir.mkdir(parents=True, exist_ok=True)
    lane_sfx = f"_{lane_id}" if lane_id else ""
    log_file, status_file = diag_dir / f"pytest_iso_{run_id}.log", diag_dir / f"pytest_iso_{run_id}_status.json"
    repo_last_file = diag_dir / f"pytest_iso_last_{repo_hash}{lane_sfx}.json"
    last_file: Optional[Path] = None if lane_id else (diag_dir / "pytest_iso_last.json")
    basetemp = mirror_root / "basetemp"
    basetemp.mkdir(parents=True, exist_ok=True)
    norm_targets = _resolve_mirror_targets(mirror_dir, ws_root, targets)
    cov_json: Optional[Path] = (mirror_root / "cov.json") if coverage else None
    junit_flags, junit_xml_path = _resolve_junit_flag_path(extra_args, mirror_root / f"junit_{run_id}.xml")
    env = _prepare_detached_env(mirror_dir, apply_overlay)
    parallel_files = should_use_parallel_shards(norm_targets, extra_args, mirror_dir, env)
    changed_py = _collect_staged_py_rel_paths(ws_root, staging_dir, lane_id) if coverage else []
    timed_out, rc, duration_s, mirror_cleaned, log_text = False, 1, 0.0, False, ""
    parsed: Dict[str, Any] = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    try:
        if parallel_files:
            par = run_parallel_pytest_shards(
                mirror_dir=mirror_dir, mirror_root=mirror_root, test_files=parallel_files, base_env=env,
                extra_args=extra_args, timeout_sec=eff_timeout_sec, coverage=coverage, cov_json=cov_json,
                junit_xml_path=junit_xml_path, log_file=log_file, kill_tree_fn=_kill_detached_tree,
                detached_flags=win32_detached_flags(),
            )
            rc, timed_out, duration_s, log_text = int(par["rc"]), bool(par["timed_out"]), float(par["duration_s"]), str(par["log_text"])
        else:
            s_tmp, s_hooks = mirror_root / "single_tmp", mirror_root / "single_hooks"
            single_basetemp = s_tmp / "basetemp"
            single_basetemp.mkdir(parents=True, exist_ok=True)
            s_hooks.mkdir(parents=True, exist_ok=True)
            single_env = {**env, "TEMP": str(s_tmp), "TMP": str(s_tmp), "TMPDIR": str(s_tmp), "NK_HOOKS_TEMP_DIR": str(s_hooks)}
            cmd = _build_single_pytest_cmd(norm_targets, single_basetemp, junit_flags, extra_args, coverage, cov_json, mirror_root, mirror_dir, single_env)
            rc, timed_out, duration_s, log_text = _run_single_detached_proc(cmd, mirror_dir, single_env, log_file, eff_timeout_sec)
        parsed = _extract_pytest_metrics(log_text, cov_json, junit_xml=junit_xml_path, changed_files=changed_py, fallback_grid_files=parallel_files or norm_targets)
    finally:
        if skip_mirror or not keep_mirror:
            mirror_cleaned = safe_rmtree(mirror_root)
    return _assemble_detached_pytest_result(
        run_id, rc, timed_out, duration_s, parsed, norm_targets, mirror_dir,
        mirror_cleaned, log_file, status_file, repo_last_file, last_file, repo_hash, log_text,
    )
