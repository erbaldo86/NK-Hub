# -*- coding: utf-8 -*-
"""Shadow Sandbox Frontend con copia isolata node_modules, porte dedicate e lease."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.lane_leases import (
    allocate_lane_loopback_port,
    register_runtime_lease,
    release_runtime_lease,
)
from _internal.nk_common.lane_paths import validate_lane_id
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
from .process_runner import _run_job_isolated_subprocess
from .sandbox_fs import _build_sanitized_sandbox_env, _truncate_utf8_bytes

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


class FrontendShadowSandbox:
    """Sandbox isolata per suite frontend con porte dedicate, lease e copia isolata node_modules."""

    def __init__(
        self, repo_root: Union[str, Path], *, lane_id: str = "fe_default",
        conversation_id: str = "", host_node_modules: Optional[Path] = None,
        lease_registry_path: Optional[Path] = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.lane_id = validate_lane_id(lane_id)
        self.conversation_id = conversation_id
        self.host_node_modules = Path(host_node_modules).resolve() if host_node_modules else None
        self.lease_registry_path = lease_registry_path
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
        if port_min > port_max:
            port_min, port_max = 18000, 28999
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
) -> int:
    """Esegue un comando test FE dentro FrontendShadowSandbox con cleanup garantito."""
    root = Path(repo_root).resolve()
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
    host_nm = (root / "node_modules") if (root / "node_modules").is_dir() else None
    with FrontendShadowSandbox(root, lane_id=eff_lane, host_node_modules=host_nm) as sb:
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
