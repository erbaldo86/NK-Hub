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
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.io import atomic_write_bytes, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex

_LOCKFILE_ORDER: Tuple[str, ...] = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "package.json")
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


def _has_python_project(project_dir: Path) -> bool:
    for marker in ("pyproject.toml", "requirements.txt", "pytest.ini"):
        cand = project_dir / marker
        if cand.is_file() and not is_reparse_entry(cand):
            return True
    tests_d = project_dir / "tests"
    if tests_d.is_dir() and not is_reparse_entry(tests_d):
        return True
    scripts_d = project_dir / "scripts"
    return scripts_d.is_dir() and not is_reparse_entry(scripts_d) and any(scripts_d.glob("*.py"))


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
    """Autodetect puro Python/Frontend senza file manifest proprietari."""
    root = Path(project_dir)
    has_py = _has_python_project(root)
    pkg = _parse_pkg_json(root / "package.json")
    has_fe = pkg is not None
    fe_scripts: Dict[str, str] = {}
    if pkg and isinstance(pkg.get("scripts"), dict):
        fe_scripts = {str(k): str(v) for k, v in pkg["scripts"].items()}
    lock_rel = detect_lockfile_rel(root) if has_fe else ""
    has_e2e, e2e_count = _count_e2e_files(root)
    return {
        "has_python": has_py,
        "has_frontend": has_fe,
        "is_dual": bool(has_py and has_fe),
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


def resolve_fe_cache_root(cache_root: Optional[Path] = None) -> Path:
    """Risolve la cache esterna FE (%LOCALAPPDATA%/nk_fe_cache o NK_FE_CACHE_DIR), mai in nk_hub."""
    if cache_root is not None:
        return _assert_not_vault_and_no_reparse(Path(cache_root))
    override = os.environ.get("NK_FE_CACHE_DIR", "").strip()
    if override:
        return _assert_not_vault_and_no_reparse(Path(override))
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    return _assert_not_vault_and_no_reparse(base / "nk_fe_cache")


def compute_lockfile_sha32(project_dir: Path) -> str:
    """Calcola sha32 deterministico sul primo lockfile/package.json valido trovato."""
    lock_rel = detect_lockfile_rel(Path(project_dir))
    if not lock_rel:
        return ""
    data = (Path(project_dir) / lock_rel).read_bytes()
    return hashlib.sha256(f"{lock_rel}\n".encode("utf-8") + data).hexdigest()[:32]


def _hash_single_file(fpath: Path) -> str:
    h = hashlib.sha256()
    with fpath.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_nm_manifest_sha256(nm_dir: Path) -> str:
    """Calcola l'impronta SHA-256 deterministica dei file in node_modules senza seguire reparse."""
    nm_path = Path(nm_dir)
    if is_reparse_entry(nm_path) or not nm_path.is_dir():
        raise OSError(f"node_modules mancante o reparse point: {nm_path}")
    records: List[str] = []
    for walk_root, dirs, files in os.walk(nm_path, followlinks=False):
        wp = Path(walk_root)
        dirs[:] = sorted(d for d in dirs if not is_reparse_entry(wp / d))
        for fn in sorted(files):
            fp = wp / fn
            if is_reparse_entry(fp) or not fp.is_file():
                raise OSError(f"Reparse point o entry non valida in node_modules: {fp}")
            rel = fp.relative_to(nm_path).as_posix()
            records.append(f"{rel}:{fp.stat().st_size}:{_hash_single_file(fp)}")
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
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout_sec, shell=False)


def _install_cold_node_modules(
    project_dir: Path, entry_dir: Path, lock_rel: str, run_fn: Any, timeout_sec: float,
) -> Optional[str]:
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
        cmd = ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", f"--userconfig={empty_rc}"]
        proc = run_fn(cmd, cwd=build_p, env=env, timeout_sec=timeout_sec)
        built_nm = build_p / "node_modules"
        if int(getattr(proc, "returncode", 1)) != 0 or not built_nm.is_dir():
            return f"npm_ci_failed_rc_{getattr(proc, 'returncode', 1)}"
        shutil.move(str(built_nm), str(entry_dir / "node_modules"))
    return None


def populate_or_verify_fe_cache(
    project_dir: Path, *, run_sub_fn: Any = None, timeout_sec: float = 120.0, cache_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Popola o verifica la cache isolata node_modules sotto %LOCALAPPDATA%/nk_fe_cache/<sha32>/."""
    proj = Path(project_dir)
    lock_rel = detect_lockfile_rel(proj)
    sha32 = compute_lockfile_sha32(proj)
    if not sha32 or not lock_rel:
        return {"ready": False, "cache_hit": False, "reason": "no_lockfile"}
    eff_root = resolve_fe_cache_root(cache_root=cache_root)
    entry_dir = eff_root / sha32
    run_fn = run_sub_fn or _default_run_sub
    with FailClosedNamedMutex(f"Local\\NK_NmCache_{sha32}", wait_ms=5000):
        ok, _ = verify_nm_manifest(entry_dir)
        if ok:
            digest = (entry_dir / ".nm_manifest.sha256").read_text(encoding="ascii").strip()
            return {"ready": True, "cache_hit": True, "sha32": sha32, "node_modules_dir": str(entry_dir / "node_modules"), "manifest_sha256": digest}
        if (err := _install_cold_node_modules(proj, entry_dir, lock_rel, run_fn, timeout_sec)) is not None:
            return {"ready": False, "cache_hit": False, "sha32": sha32, "reason": err}
        digest = write_and_verify_nm_manifest(entry_dir)
        return {"ready": True, "cache_hit": False, "sha32": sha32, "node_modules_dir": str(entry_dir / "node_modules"), "manifest_sha256": digest}
