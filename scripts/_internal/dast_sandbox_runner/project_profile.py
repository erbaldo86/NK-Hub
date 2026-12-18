# -*- coding: utf-8 -*-
"""Autodetect profilo progetto polyglot (Python/FE) e cache esterna isolata node_modules (A7)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import atomic_write_bytes, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.project_layout import resolve_windows_cmd_executable

_TRUE_LOCKFILES: Tuple[str, ...] = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")
_LOCKFILE_ORDER: Tuple[str, ...] = (*_TRUE_LOCKFILES, "package.json")
_PM_BY_LOCK: Dict[str, str] = {
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "package-lock.json": "npm",
    "package.json": "npm",
}
_FE_FRAMEWORKS: Tuple[str, ...] = ("next", "react", "vite", "vitest", "jest", "playwright", "typescript")
_FE_TEST_EXTS = frozenset((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"))
_SAFE_CACHE_ID_CHARS = frozenset("0123456789abcdef")


def _count_e2e_files(project_dir: Path) -> Tuple[bool, int]:
    has_e2e, count = False, 0
    for dname in ("e2e", "playwright"):
        sub = project_dir / dname
        if not sub.is_dir() or is_reparse_entry(sub):
            continue
        has_e2e = True
        for w_root, dirs, files in os.walk(sub, followlinks=False):
            w_p = Path(w_root)
            dirs[:] = [d for d in dirs if not is_reparse_entry(w_p / d)]
            count += sum(1 for fn in files if not is_reparse_entry(fp := w_p / fn) and fp.suffix.lower() in _FE_TEST_EXTS)
    return has_e2e, count


def _has_py_marker_dir(base_dir: Path) -> bool:
    for marker in ("pyproject.toml", "requirements.txt", "pytest.ini"):
        cand = base_dir / marker
        if cand.is_file() and not is_reparse_entry(cand):
            return True
    tests_d = base_dir / "tests"
    if tests_d.is_dir() and not is_reparse_entry(tests_d) and any(tests_d.rglob("*.py")):
        return True
    scripts_d = base_dir / "scripts"
    return scripts_d.is_dir() and not is_reparse_entry(scripts_d) and any(scripts_d.glob("*.py"))


def _has_python_project(project_dir: Path) -> bool:
    if _has_py_marker_dir(project_dir):
        return True
    backend_d = project_dir / "backend"
    if backend_d.is_dir() and not is_reparse_entry(backend_d):
        if _has_py_marker_dir(backend_d):
            return True
        bsrc = backend_d / "src"
        if bsrc.is_dir() and not is_reparse_entry(bsrc) and any(bsrc.rglob("*.py")):
            return True
    return False


def _has_valid_pkg_json(cand: Path) -> bool:
    pkg_p = cand / "package.json"
    return cand.is_dir() and not is_reparse_entry(cand) and pkg_p.is_file() and not is_reparse_entry(pkg_p)


def _resolve_nk_project_frontend_dir(proj: Path) -> Optional[Path]:
    nk_proj = proj / "nk_project.json"
    if not nk_proj.is_file() or is_reparse_entry(nk_proj):
        return None
    try:
        data = json.loads(nk_proj.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(raw_fe := data.get("frontend_dir"), str):
        return None
    clean = raw_fe.strip().replace("\\", "/")
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return None
    if clean == ".":
        return proj if _has_valid_pkg_json(proj) else None
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    cand, proj_res = proj, proj.resolve()
    for part in parts:
        cand = cand / part
        if is_reparse_entry(cand):
            return None
    try:
        if not cand.resolve().is_relative_to(proj_res):
            return None
    except OSError:
        return None
    return cand if _has_valid_pkg_json(cand) else None


def resolve_frontend_dir(project_dir: Path) -> Optional[Path]:
    """Risolve la directory frontend valida (nk_project.json -> root -> frontend/web/client -> apps/*)."""
    proj = Path(project_dir)
    if not proj.is_dir() or is_reparse_entry(proj):
        return None
    if (cfg_fe := _resolve_nk_project_frontend_dir(proj)) is not None:
        return cfg_fe
    if _has_valid_pkg_json(proj):
        return proj
    for sub_name in ("frontend", "web", "client"):
        if _has_valid_pkg_json(cand := proj / sub_name):
            return cand
    apps_d = proj / "apps"
    if apps_d.is_dir() and not is_reparse_entry(apps_d):
        for sub in sorted(apps_d.iterdir(), key=lambda p: p.name):
            if _has_valid_pkg_json(sub):
                return sub
    return None


def _parse_pkg_json(pkg_file: Path) -> Optional[Dict[str, Any]]:
    if not pkg_file.is_file() or is_reparse_entry(pkg_file):
        return None
    try:
        loaded = json.loads(pkg_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _extract_fe_frameworks(pkg: Dict[str, Any]) -> List[str]:
    merged: Dict[str, Any] = {}
    for sec in ("dependencies", "devDependencies"):
        part = pkg.get(sec)
        if isinstance(part, dict):
            merged.update(part)
    return [fw for fw in _FE_FRAMEWORKS if fw in merged]


def detect_lockfile_rel(project_dir: Path) -> str:
    """Restituisce il path relativo del lockfile/manifest FE prioritario non-reparse."""
    for name in _LOCKFILE_ORDER:
        cand = project_dir / name
        if cand.is_file() and not is_reparse_entry(cand):
            return name
    return ""


def detect_project_profile(project_dir: Path) -> Dict[str, Any]:
    """Autodetect polyglot Python/Frontend (con supporto monorepo/nk_project.json)."""
    root = Path(project_dir)
    has_py = _has_python_project(root)
    fe_dir = resolve_frontend_dir(root)
    pkg = _parse_pkg_json(fe_dir / "package.json") if fe_dir is not None else None
    has_fe = pkg is not None
    fe_scripts: Dict[str, str] = {}
    if pkg and isinstance(pkg.get("scripts"), dict):
        fe_scripts = {str(k): str(v) for k, v in pkg["scripts"].items()}
    lock_rel = detect_lockfile_rel(fe_dir) if (has_fe and fe_dir is not None) else ""
    has_e2e, e2e_count = _count_e2e_files(fe_dir if fe_dir is not None else root)
    if not has_e2e and fe_dir is not None and fe_dir != root:
        has_e2e, e2e_count = _count_e2e_files(root)
    fe_rel = ("." if fe_dir == root else fe_dir.relative_to(root).as_posix()) if fe_dir is not None else None
    return {
        "has_python": has_py,
        "has_frontend": has_fe,
        "is_dual": bool(has_py and has_fe),
        "frontend_dir": fe_rel,
        "package_manager": _PM_BY_LOCK.get(lock_rel, ""),
        "lockfile_rel": lock_rel,
        "fe_scripts": fe_scripts,
        "fe_frameworks": _extract_fe_frameworks(pkg) if pkg else [],
        "has_e2e_dir": has_e2e,
        "e2e_test_files_count": e2e_count,
        "empty_e2e_dir": bool(has_e2e and e2e_count == 0),
    }


def _assert_not_vault_and_no_reparse(cand: Path) -> Path:
    for anc in (cand, *cand.parents):
        if is_reparse_entry(anc):
            raise OSError(f"Reparse point vietato su FE cache path: {anc}")
    res = cand.resolve()
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        vault = (Path(local_app) / "nk_hub").resolve()
        if res == vault or vault in res.parents:
            raise ValueError(f"FE cache vietata dentro vault nk_hub: {res}")
    if "nk_hub" in {p.lower() for p in res.parts}:
        raise ValueError(f"FE cache vietata dentro directory nk_hub: {res}")
    return res


def _default_fe_cache_base(
    *, os_name: Optional[str] = None, env: Optional[Mapping[str, str]] = None, appdata_fn: Any = None,
) -> Path:
    eff_os = os.name if os_name is None else os_name
    eff_env = os.environ if env is None else env
    if eff_os != "nt":
        try:
            if appdata_fn is None:
                from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir as _rla

                return Path(_rla())
            return Path(appdata_fn())
        except OSError:
            pass
    return Path(eff_env.get("LOCALAPPDATA") or tempfile.gettempdir())


def resolve_fe_cache_root(
    cache_root: Optional[Path] = None, *, os_name: Optional[str] = None, env: Optional[Mapping[str, str]] = None, appdata_fn: Any = None,
) -> Path:
    """Risolve la cache esterna FE (%LOCALAPPDATA%/nk_fe_cache o NK_FE_CACHE_DIR), mai in nk_hub."""
    if cache_root is not None:
        return _assert_not_vault_and_no_reparse(Path(cache_root))
    eff_env = os.environ if env is None else env
    override = (eff_env.get("NK_FE_CACHE_DIR") or "").strip()
    if override:
        return _assert_not_vault_and_no_reparse(Path(override))
    return _assert_not_vault_and_no_reparse(_default_fe_cache_base(os_name=os_name, env=eff_env, appdata_fn=appdata_fn) / "nk_fe_cache")


def compute_lockfile_sha32(project_dir: Path) -> str:
    """Calcola sha32 deterministico sul primo lockfile/package.json valido trovato."""
    proj = Path(project_dir)
    eff_dir = resolve_frontend_dir(proj) or proj
    lock_rel = detect_lockfile_rel(eff_dir)
    if not lock_rel:
        return ""
    data = (eff_dir / lock_rel).read_bytes()
    return hashlib.sha256(f"{lock_rel}\n".encode("utf-8") + data).hexdigest()[:32]


def _hash_single_file(fpath: Path) -> str:
    h = hashlib.sha256()
    with fpath.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _resolve_confined_nm_target(entry: Path, nm_root_res: Path) -> Path:
    try:
        target = entry.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise OSError(f"Reparse point escape o rotto in node_modules: {entry}") from exc
    if not target.is_relative_to(nm_root_res):
        raise OSError(f"Reparse point escape o rotto in node_modules: {entry}")
    return target


def compute_nm_manifest_sha256(nm_dir: Path) -> str:
    """Calcola l'impronta SHA-256 deterministica dei file in node_modules con reparse confinati."""
    nm_path = Path(nm_dir)
    if is_reparse_entry(nm_path) or not nm_path.is_dir():
        raise OSError(f"node_modules mancante o reparse point: {nm_path}")
    nm_root_res = nm_path.resolve()
    records: List[str] = []
    for walk_root, dirs, files in os.walk(nm_path, followlinks=False):
        wp = Path(walk_root)
        real_dirs: List[str] = []
        for d in sorted(dirs):
            dp = wp / d
            if is_reparse_entry(dp):
                tgt = _resolve_confined_nm_target(dp, nm_root_res)
                rel = dp.relative_to(nm_path).as_posix()
                records.append(f"SYMLINK_DIR:{rel}->{tgt.relative_to(nm_root_res).as_posix()}")
            else:
                real_dirs.append(d)
        dirs[:] = real_dirs
        for fn in sorted(files):
            fp = wp / fn
            rel = fp.relative_to(nm_path).as_posix()
            if is_reparse_entry(fp):
                tgt = _resolve_confined_nm_target(fp, nm_root_res)
                records.append(f"SYMLINK_FILE:{rel}->{tgt.relative_to(nm_root_res).as_posix()}")
            elif fp.is_file():
                records.append(f"{rel}:{fp.stat().st_size}:{_hash_single_file(fp)}")
            else:
                raise OSError(f"Entry non valida in node_modules: {fp}")
    return hashlib.sha256("\n".join(records).encode("utf-8")).hexdigest()


def write_and_verify_nm_manifest(cache_entry_dir: Path) -> str:
    """Scrive atomicamente .nm_manifest.sha256 accanto a node_modules e lo verifica."""
    entry = Path(cache_entry_dir)
    digest = compute_nm_manifest_sha256(entry / "node_modules")
    manifest_p = entry / ".nm_manifest.sha256"
    ok, err = atomic_write_bytes(manifest_p, (digest + "\n").encode("ascii"), ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura .nm_manifest.sha256 fallita: {err}")
    valid, reason = verify_nm_manifest(entry)
    if not valid:
        raise OSError(f"Verifica post-scrittura .nm_manifest.sha256 fallita: {reason}")
    return digest


def verify_nm_manifest(cache_entry_dir: Path) -> Tuple[bool, str]:
    """Verifica fail-closed .nm_manifest.sha256 contro node_modules."""
    entry = Path(cache_entry_dir)
    nm_dir, manifest_p = entry / "node_modules", entry / ".nm_manifest.sha256"
    if is_reparse_entry(entry) or is_reparse_entry(manifest_p) or not manifest_p.is_file():
        return False, "manifest_missing_or_reparse"
    recorded = manifest_p.read_text(encoding="ascii", errors="replace").strip().lower()
    if len(recorded) != 64 or not set(recorded).issubset(_SAFE_CACHE_ID_CHARS):
        return False, "manifest_malformed"
    try:
        actual = compute_nm_manifest_sha256(nm_dir)
    except OSError as exc:
        return False, str(exc)
    return (True, "ok") if actual == recorded else (False, "manifest_mismatch")


def _default_run_sub(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
    eff_cmd = resolve_windows_cmd_executable(cmd)
    return subprocess.run(eff_cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout_sec, shell=False)


def _install_cold_node_modules(
    project_dir: Path, entry_dir: Path, lock_rel: str, run_fn: Any, timeout_sec: float,
) -> Optional[str]:
    if lock_rel not in _TRUE_LOCKFILES:
        return "no_lockfile"
    if entry_dir.exists():
        shutil.rmtree(entry_dir, ignore_errors=False)
    entry_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nk_fe_install_") as build_tmp:
        build_p = Path(build_tmp)
        for fname in ("package.json", lock_rel):
            src_f = project_dir / fname
            if fname and src_f.is_file():
                shutil.copy2(src_f, build_p / fname)
        empty_rc = build_p / ".empty_npmrc"
        empty_rc.write_text("", encoding="ascii")
        env = {**os.environ, "NPM_CONFIG_IGNORE_SCRIPTS": "true"}
        pm = _PM_BY_LOCK.get(lock_rel, "npm")
        if pm == "pnpm":
            cmd, fail_pfx = ["pnpm", "install", "--frozen-lockfile", "--ignore-scripts"], "pnpm_install_failed_rc"
        elif pm == "yarn":
            cmd, fail_pfx = ["yarn", "install", "--frozen-lockfile", "--ignore-scripts"], "yarn_install_failed_rc"
        else:
            empty_rc = build_p / ".empty_npmrc"
            empty_rc.write_text("", encoding="ascii")
            cmd, fail_pfx = ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", f"--userconfig={empty_rc}"], "npm_ci_failed_rc"
        try:
            proc = run_fn(cmd, cwd=build_p, env=env, timeout_sec=timeout_sec)
        except FileNotFoundError:
            return f"{pm}_tool_missing"
        built_nm = build_p / "node_modules"
        if int(getattr(proc, "returncode", 1)) != 0 or not built_nm.is_dir():
            return f"{fail_pfx}_{getattr(proc, 'returncode', 1)}"
        shutil.move(str(built_nm), str(entry_dir / "node_modules"))
    return None


def populate_or_verify_fe_cache(
    project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 120.0, cache_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Popola o verifica la cache isolata node_modules sotto %LOCALAPPDATA%/nk_fe_cache/<sha32>/."""
    proj = Path(project_dir)
    eff_dir = resolve_frontend_dir(proj) or proj
    lock_rel = detect_lockfile_rel(eff_dir)
    sha32 = compute_lockfile_sha32(eff_dir)
    if not sha32 or lock_rel not in _TRUE_LOCKFILES:
        return {"ready": False, "cache_hit": False, "reason": "no_lockfile"}
    eff_root = resolve_fe_cache_root(cache_root=cache_root)
    entry_dir = eff_root / sha32
    run_fn = run_sub_fn or _default_run_sub
    with FailClosedNamedMutex(f"Local\\NK_NmCache_{sha32}", wait_ms=5000):
        ok, _ = verify_nm_manifest(entry_dir)
        if ok:
            digest = (entry_dir / ".nm_manifest.sha256").read_text(encoding="ascii").strip()
            return {"ready": True, "cache_hit": True, "sha32": sha32, "node_modules_dir": str(entry_dir / "node_modules"), "manifest_sha256": digest}
        if (err := _install_cold_node_modules(eff_dir, entry_dir, lock_rel, run_fn, timeout_sec)) is not None:
            return {"ready": False, "cache_hit": False, "sha32": sha32, "reason": err}
        digest = write_and_verify_nm_manifest(entry_dir)
        return {"ready": True, "cache_hit": False, "sha32": sha32, "node_modules_dir": str(entry_dir / "node_modules"), "manifest_sha256": digest}
