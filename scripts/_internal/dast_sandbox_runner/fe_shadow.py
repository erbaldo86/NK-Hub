# -*- coding: utf-8 -*-
"""Shadow Sandbox Frontend con copia isolata node_modules, overlay staging, porte dedicate e lease."""

from __future__ import annotations

import json
import os  # noqa: F401
import shutil  # noqa: F401
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union  # noqa: F401

from _internal.nk_common.lane_leases import (
    allocate_lane_loopback_port,
    register_runtime_lease,
    release_runtime_lease,
)
from _internal.nk_common.lane_paths import resolve_staging_dir, validate_lane_id  # noqa: F401
from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.staging_manifest import is_reparse_entry

from .constants import DAST_MAX_OUTPUT_BYTES
from .fe_cmd_guard import (  # noqa: F401
    _MUTATING_PKG_ACTIONS,
    _PKG_VALUE_FLAGS,
    _PKG_WRAPPERS,
    _SAFE_SCRIPT_VERBS,
    _SHELL_SPLIT_RE,
    _SHELL_WRAPPERS,
    _check_exec_tail,
    _check_segment_node_mutation,
    _check_shell_wrapper,
    _collect_pkg_positionals,
    _norm_bin_name,
    _split_cmd_tokens,
    assert_no_node_modules_mutation_cmd,
)
from .fe_shadow_helpers import (  # noqa: F401
    _FE_SKIP_DIRS,
    _FE_TEST_EXTS,
    _apply_fe_staging_overlay,
    _copy_frontend_project_tree,
    _copy_node_modules_isolated,
    _count_e2e_test_files,
    _resolve_fe_overlay_args,
    _resolve_fe_staging_dir,
    detect_frontend_project,
    remove_junction_safely,
)
from .process_runner import _run_job_isolated_subprocess
from .sandbox_fs import (  # noqa: F401
    _build_sanitized_sandbox_env,
    _resolve_confined_sandbox_path,
    _truncate_utf8_bytes,
)
from .staging_overlay import _assert_staging_not_reparse, _parse_deleted_files_manifest  # noqa: F401
from .staging_overlay_mirror import _collect_safe_staging_files  # noqa: F401


def _clamp_port_bounds(port_min: int, port_max: int) -> Tuple[int, int]:
    """Ripristina l'intervallo porte predefinito quando port_min supera port_max."""
    if port_min > port_max or port_min <= 0:
        return (18000, 28999)
    return (port_min, port_max)


class FrontendShadowSandbox:
    """Sandbox isolata per suite frontend con porte dedicate, lease e copia isolata node_modules."""

    def __init__(
        self, repo_root: Union[str, Path], *, lane_id: str = "fe_default",
        conversation_id: str = "", host_node_modules: Optional[Path] = None,
        lease_registry_path: Optional[Path] = None,
        overlay_staging: bool = False,
        staging_dir: Optional[Union[str, Path]] = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.lane_id = validate_lane_id(lane_id)
        self.conversation_id = conversation_id
        self.host_node_modules = Path(host_node_modules).resolve() if host_node_modules else None
        self.lease_registry_path = lease_registry_path
        self.overlay_staging = bool(overlay_staging)
        self.staging_dir = Path(staging_dir).resolve() if staging_dir else None
        self.shadow_dir: Optional[Path] = None
        self.junction_path: Optional[Path] = None
        self.fe_port: int = 0
        self.be_port: int = 0
        self.lease_id: str = ""
        self._port_lease_ids: List[str] = []

    def _release_temp_port_leases(self) -> None:
        while self._port_lease_ids:
            lid = self._port_lease_ids.pop()
            release_runtime_lease(lid, registry_path=self.lease_registry_path)

    def _cleanup_resources(self) -> None:
        try:
            if self.junction_path is not None and (self.junction_path.exists() or is_reparse_entry(self.junction_path)):
                remove_junction_safely(self.junction_path)
        finally:
            try:
                if self.shadow_dir is not None:
                    safe_rmtree(self.shadow_dir)
            finally:
                try:
                    self._release_temp_port_leases()
                finally:
                    if self.lease_id:
                        release_runtime_lease(self.lease_id, registry_path=self.lease_registry_path)

    def _alloc_port_tracked(self, suffix: str, *, port_min: int = 18000, port_max: int = 28999) -> int:
        port_min, port_max = _clamp_port_bounds(port_min, port_max)
        tmp_lid = f"fe_tmp_{self.lane_id}_{suffix}_{uuid.uuid4().hex[:8]}"
        self._port_lease_ids.append(tmp_lid)
        return allocate_lane_loopback_port(
            f"{self.lane_id}_{suffix}", port_min=port_min, port_max=port_max,
            repo_root=self.repo_root, lease_id=tmp_lid, registry_path=self.lease_registry_path,
        )

    def _attach_node_modules_junction(self) -> None:
        """Popola una copia isolata di node_modules senza junction RW verso la produzione."""
        if self.shadow_dir is None or self.host_node_modules is None or not self.host_node_modules.is_dir():
            return
        if is_reparse_entry(self.host_node_modules):
            raise ValueError(f"Reparse point vietato su host_node_modules: {self.host_node_modules}")
        dst_nm = self.shadow_dir / "node_modules"
        _copy_node_modules_isolated(self.host_node_modules, dst_nm)
        self.junction_path = None

    def __enter__(self) -> FrontendShadowSandbox:
        self.shadow_dir = Path(tempfile.mkdtemp(prefix=f"nk_fe_shadow_{self.lane_id}_")).resolve()
        try:
            self.fe_port = self._alloc_port_tracked("fe")
            self.be_port = self._alloc_port_tracked("be")
            if self.be_port == self.fe_port:
                lo, hi = (self.fe_port + 1, 28999) if self.fe_port < 28999 else (18000, 28998)
                self.be_port = self._alloc_port_tracked("be2", port_min=lo, port_max=hi)
            lease = register_runtime_lease(
                self.repo_root, lane_id=self.lane_id, conversation_id=self.conversation_id,
                ports=(self.fe_port, self.be_port), registry_path=self.lease_registry_path,
            )
            self.lease_id = str(lease["lease_id"])
            self._release_temp_port_leases()
            _copy_frontend_project_tree(self.repo_root, self.shadow_dir)
            eff_stg = _resolve_fe_staging_dir(self.repo_root, self.lane_id, self.overlay_staging, self.staging_dir)
            _apply_fe_staging_overlay(self.shadow_dir, eff_stg)
            self._attach_node_modules_junction()
            return self
        except Exception:
            self._cleanup_resources()
            raise

    def run_command(
        self, cmd: Sequence[str], *, env: Optional[Dict[str, str]] = None,
        timeout_sec: float = 60.0, run_sub_fn: Any = None,
    ) -> Any:
        """Esegue un comando test frontend con env sanitizzato e blocco mutazione node_modules."""
        if self.shadow_dir is None:
            raise RuntimeError("FrontendShadowSandbox non attivo")
        assert_no_node_modules_mutation_cmd(cmd)
        run_env = _build_sanitized_sandbox_env(env)
        run_env["PORT"], run_env["API_PORT"] = str(self.fe_port), str(self.be_port)
        fn = run_sub_fn or _run_job_isolated_subprocess
        return fn(list(cmd), cwd=self.shadow_dir, env=run_env, timeout_sec=timeout_sec)

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self._cleanup_resources()


def evaluate_frontend_test_suite(
    sb_dir: Path, env: Dict[str, str], timeout_sec: float, run_sub_fn: Any,
    *, lane_id: Optional[str] = None, cmd_override: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Esegue e valuta una suite test TS/JS in Shadow Sandbox senza falsi verdi."""
    info = detect_frontend_project(sb_dir)
    if info["empty_e2e_dir"]:
        return {"executed": True, "passed": False, "exit_code": 5, "runner": "frontend", "error": "Cartella e2e/ o playwright/ vuota (anti-false-green gate)", "stdout": "", "stderr": ""}
    cmd = list(cmd_override) if cmd_override is not None else (["npm", "test", "--", "--run"] if "test" in info["scripts"] else [])
    if not cmd:
        return {"executed": True, "passed": False, "exit_code": 5, "runner": "frontend", "error": "Nessuno script test configurato in package.json", "stdout": "", "stderr": ""}
    try:
        assert_no_node_modules_mutation_cmd(cmd)
    except ValueError as exc:
        return {"executed": True, "passed": False, "exit_code": 2, "runner": "frontend", "error": str(exc), "stdout": "", "stderr": str(exc)}
    eff_fe_lane = f"fe-{validate_lane_id(lane_id)}" if lane_id else "fe-legacy"
    fe_lease_id = f"fe_eval_{eff_fe_lane}_{uuid.uuid4().hex[:8]}"
    fe_env = dict(env)
    try:
        fe_env["NK_FE_PORT"] = str(allocate_lane_loopback_port(eff_fe_lane, lease_id=fe_lease_id))
        t0 = time.perf_counter()
        proc = run_sub_fn(cmd, cwd=sb_dir, env=fe_env, timeout_sec=timeout_sec)
        return {
            "executed": True, "passed": proc.returncode == 0, "exit_code": proc.returncode, "runner": "frontend",
            "duration_s": round(time.perf_counter() - t0, 3),
            "stdout": _truncate_utf8_bytes(proc.stdout or "", DAST_MAX_OUTPUT_BYTES),
            "stderr": _truncate_utf8_bytes(proc.stderr or "", DAST_MAX_OUTPUT_BYTES),
        }
    finally:
        release_runtime_lease(fe_lease_id)


def run_fe_shadow_cli_command(
    repo_root: Union[str, Path], fe_cmd: str, lane_id: Optional[str] = None,
    *, timeout_sec: float = 60.0, as_json: bool = False,
    overlay_staging: bool = False, staging_dir: Optional[Union[str, Path]] = None,
) -> int:
    """Esegue un comando test FE dentro FrontendShadowSandbox con overlay staging e cleanup garantito."""
    root, host_nm, use_overlay = _resolve_fe_overlay_args(repo_root, overlay_staging, lane_id, staging_dir)
    eff_lane = validate_lane_id(lane_id) if lane_id else "fe_cli"
    try:
        assert_no_node_modules_mutation_cmd(fe_cmd)
        cmd_toks = _split_cmd_tokens(fe_cmd)
        if not cmd_toks:
            raise ValueError("Comando --fe-cmd vuoto")
    except ValueError as exc:
        payload = {"status": "FAIL", "passed": False, "exit_code": 2, "lane_id": eff_lane, "error": str(exc)}
        print(json.dumps(payload, indent=2, ensure_ascii=False) if as_json else f"[FE-SHADOW] FAIL: {exc}")
        return 2
    with FrontendShadowSandbox(
        root, lane_id=eff_lane, host_node_modules=host_nm,
        overlay_staging=use_overlay, staging_dir=staging_dir,
    ) as sb:
        proc = sb.run_command(cmd_toks, timeout_sec=timeout_sec)
        rc = 0 if proc.returncode == 0 else (int(proc.returncode) or 1)
        payload = {
            "status": "PASS" if rc == 0 else "FAIL", "passed": rc == 0, "exit_code": rc,
            "lane_id": sb.lane_id, "fe_port": sb.fe_port, "be_port": sb.be_port,
            "stdout": _truncate_utf8_bytes(proc.stdout or "", DAST_MAX_OUTPUT_BYTES),
            "stderr": _truncate_utf8_bytes(proc.stderr or "", DAST_MAX_OUTPUT_BYTES),
        }
    print(json.dumps(payload, indent=2, ensure_ascii=False) if as_json else f"[FE-SHADOW] {payload['status']} | Exit: {rc}")
    return rc
