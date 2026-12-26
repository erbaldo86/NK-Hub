# [ROLE]: Pure-stdlib project layout, frontend directory, and Windows executable resolver.
"""
Resolver pure-stdlib per layout di progetto (Hub, python, node-ts, fullstack) ed eseguibili Windows.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook

_VALID_TEMPLATES: Tuple[str, ...] = ("python", "node-ts", "fullstack")
_HUB_MARKER_DIRS: Tuple[str, ...] = (".agents/skills", "nk_tracking/oracle_holdout", "tests/evals")
_EXT_APP_DIRS: Tuple[str, ...] = (
    "src_app",
    "src",
    "app",
    "backend",
    "frontend",
    "web",
    "client",
    "packages",
    "apps",
)
_BACKEND_CANDIDATES: Tuple[str, ...] = ("backend/src", "backend", "src_app", "src", "app")
_FRONTEND_CANDIDATES: Tuple[str, ...] = ("frontend", "web", "client")
_AST_BASE_DIRS: Tuple[str, ...] = ("scripts", "src_app", "src", "app", "backend", "tests")
_WALK_SKIP_DIRS = frozenset({"__pycache__", ".git", ".venv", "venv", "node_modules"})


def _safe_rel_subdir(root: Path, raw_val: Any, *, allow_dot: bool = False) -> Optional[str]:
    """Valida e normalizza un percorso relativo privo di traversal o reparse point."""
    if not isinstance(raw_val, str):
        return None
    clean = raw_val.strip().replace("\\", "/")
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return None
    if clean == ".":
        return "." if allow_dot else None
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    cur, root_res = root, root.resolve()
    for part in parts:
        cur = cur / part
        if is_reparse_entry(cur):
            return None
    try:
        if cur.exists() and not cur.resolve().is_relative_to(root_res):
            return None
    except OSError:
        return None
    return "/".join(parts)


def _has_nonempty_py(d: Path) -> bool:
    """True se d e una directory non-reparse contenente almeno un file .py (escluso __pycache__)."""
    if not d.is_dir() or is_reparse_entry(d):
        return False
    visited = 0
    for cur_root, dirs, files in os.walk(d, followlinks=False):
        cur_p = Path(cur_root)
        dirs[:] = [n for n in dirs if n not in _WALK_SKIP_DIRS and not is_reparse_entry(cur_p / n)]
        for fn in files:
            if fn.endswith(".py") and not is_reparse_entry(cur_p / fn):
                return True
        visited += 1
        if visited >= 2000:
            break
    return False


def _overlay_roots(root: Path, eff_stg: Optional[Path]) -> Tuple[Path, ...]:
    return (eff_stg, root) if eff_stg is not None else (root,)


def _is_overlay_dir(root: Path, eff_stg: Optional[Path], rel: str) -> bool:
    parts = () if rel == "." else tuple(p for p in rel.split("/") if p)
    for base in _overlay_roots(root, eff_stg):
        cur, ok = base, True
        for part in parts:
            cur = cur / part
            if is_reparse_entry(cur):
                ok = False
                break
        if ok and cur.is_dir() and not is_reparse_entry(cur):
            return True
    return False


def _is_overlay_file(root: Path, eff_stg: Optional[Path], rel: str) -> bool:
    for base in _overlay_roots(root, eff_stg):
        cand = base / rel
        if cand.is_file() and not is_reparse_entry(cand):
            return True
    return False


def _rel_has_py(root: Path, eff_stg: Optional[Path], rel: str) -> bool:
    return any(_has_nonempty_py(base / rel) for base in _overlay_roots(root, eff_stg))


def _load_nk_project_cfg(root: Path, eff_stg: Optional[Path]) -> Tuple[Dict[str, Any], bool]:
    exists = False
    for base in _overlay_roots(root, eff_stg):
        cfg_p = base / "nk_project.json"
        if cfg_p.is_file() and not is_reparse_entry(cfg_p):
            exists = True
            try:
                parsed = json.loads(
                    cfg_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook
                )
                return (parsed if isinstance(parsed, dict) else {}), True
            except (OSError, ValueError, UnicodeDecodeError):
                return {}, True
    return {}, exists


def _resolve_backend_dir(
    root: Path, eff_stg: Optional[Path], cfg: Dict[str, Any], template: Optional[str]
) -> Optional[str]:
    cfg_be = _safe_rel_subdir(root, cfg.get("backend_dir"))
    if cfg_be is not None and _is_overlay_dir(root, eff_stg, cfg_be):
        return cfg_be
    if template == "node-ts" or ("backend_dir" in cfg and cfg.get("backend_dir") is None):
        return None
    for cand in _BACKEND_CANDIDATES:
        if _rel_has_py(root, eff_stg, cand):
            return cand
    fb_cands = (
        ("backend/src", "backend", "src_app")
        if _is_overlay_file(root, eff_stg, "package.json")
        else _BACKEND_CANDIDATES
    )
    return next((c for c in fb_cands if _is_overlay_dir(root, eff_stg, c)), None)


def _collect_overlay_apps_names(root: Path, eff_stg: Optional[Path]) -> List[str]:
    names: set[str] = set()
    for base in _overlay_roots(root, eff_stg):
        ad = base / "apps"
        if not ad.is_dir() or is_reparse_entry(ad):
            continue
        try:
            entries = list(ad.iterdir())
        except OSError:
            continue
        names.update(p.name for p in entries if p.is_dir() and not is_reparse_entry(p))
    return sorted(names)


def _resolve_frontend_dir(
    root: Path, eff_stg: Optional[Path], cfg: Dict[str, Any]
) -> Optional[str]:
    if (cfg_fe := _safe_rel_subdir(root, cfg.get("frontend_dir"), allow_dot=True)) is not None:
        pkg_rel = "package.json" if cfg_fe == "." else f"{cfg_fe}/package.json"
        if _is_overlay_dir(root, eff_stg, cfg_fe) and _is_overlay_file(root, eff_stg, pkg_rel):
            return cfg_fe
    if _is_overlay_file(root, eff_stg, "package.json"):
        return "."
    for cand in _FRONTEND_CANDIDATES:
        if _is_overlay_dir(root, eff_stg, cand) and _is_overlay_file(
            root, eff_stg, f"{cand}/package.json"
        ):
            return cand
    apps_names = _collect_overlay_apps_names(root, eff_stg)
    for app_n in apps_names:
        if _is_overlay_file(root, eff_stg, f"apps/{app_n}/package.json"):
            return f"apps/{app_n}"
    return None


def _resolve_python_tests_dir(
    root: Path, eff_stg: Optional[Path], is_hub: bool, backend_dir: Optional[str]
) -> Optional[str]:
    if is_hub:
        return "tests" if _is_overlay_dir(root, eff_stg, "tests") else None
    cands: List[str] = (
        ["backend/tests", "tests"]
        if (backend_dir and backend_dir.startswith("backend"))
        else ["tests", "backend/tests"]
    )
    if backend_dir:
        par = Path(backend_dir).parent.as_posix()
        if par not in (".", "") and (nested := f"{par}/tests") not in cands:
            cands.append(nested)
    return next((c for c in cands if _rel_has_py(root, eff_stg, c)), None)


def resolve_project_layout(
    project_root: Union[str, Path], *, staging_dir: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Rileva layout di Hub o app esterna (python, node-ts, fullstack) combinando root e staging."""
    root = Path(project_root)
    eff_stg = Path(staging_dir) if staging_dir is not None else None
    if eff_stg is not None and (not eff_stg.is_dir() or is_reparse_entry(eff_stg)):
        eff_stg = None
    cfg, has_nk_proj = _load_nk_project_cfg(root, eff_stg)
    is_hub = any(_is_overlay_dir(root, eff_stg, d) for d in _HUB_MARKER_DIRS) or _is_overlay_file(
        root, eff_stg, "scripts/tensor_rsi.py"
    )
    is_ext = (not is_hub) and (
        has_nk_proj
        or _is_overlay_file(root, eff_stg, "package.json")
        or any(_is_overlay_dir(root, eff_stg, d) for d in _EXT_APP_DIRS)
    )
    raw_tpl = cfg.get("template")
    template = raw_tpl if isinstance(raw_tpl, str) and raw_tpl in _VALID_TEMPLATES else None
    backend_dir = None if is_hub else _resolve_backend_dir(root, eff_stg, cfg, template)
    frontend_dir = None if is_hub else _resolve_frontend_dir(root, eff_stg, cfg)
    py_tests_dir = _resolve_python_tests_dir(root, eff_stg, is_hub, backend_dir)
    if is_hub:
        ast_dirs: Tuple[str, ...] = ("scripts", "tests")
    else:
        found_dirs = [d for d in _AST_BASE_DIRS if _is_overlay_dir(root, eff_stg, d)]
        if (
            backend_dir
            and (be_top := backend_dir.split("/")[0]) not in found_dirs
            and _is_overlay_dir(root, eff_stg, be_top)
        ):
            found_dirs.append(be_top)
        ast_dirs = tuple(found_dirs)
    return {
        "is_hub": is_hub,
        "is_external_app": is_ext,
        "template": template,
        "backend_dir": backend_dir,
        "frontend_dir": frontend_dir,
        "python_tests_dir": py_tests_dir,
        "has_python_tests": py_tests_dir is not None,
        "has_python_backend": bool(backend_dir) or is_hub,
        "has_frontend": frontend_dir is not None,
        "ast_py_scan_dirs": ast_dirs,
    }


def _has_valid_pkg_json(cand: Path) -> bool:
    pkg_p = cand / "package.json"
    return (
        cand.is_dir()
        and not is_reparse_entry(cand)
        and pkg_p.is_file()
        and not is_reparse_entry(pkg_p)
    )


def _resolve_nk_project_frontend_dir(proj: Path) -> Optional[Path]:
    nk_proj = proj / "nk_project.json"
    if not nk_proj.is_file() or is_reparse_entry(nk_proj):
        return None
    try:
        data = json.loads(nk_proj.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    rel = _safe_rel_subdir(proj, data.get("frontend_dir"), allow_dot=True)
    if rel is None:
        return None
    cand = proj if rel == "." else proj.joinpath(*rel.split("/"))
    return cand if _has_valid_pkg_json(cand) else None


def _find_apps_frontend_dir(apps_d: Path) -> Optional[Path]:
    if not apps_d.is_dir() or is_reparse_entry(apps_d):
        return None
    try:
        children = sorted(apps_d.iterdir(), key=lambda p: p.name)
    except OSError:
        return None
    return next((sub for sub in children if _has_valid_pkg_json(sub)), None)


def resolve_frontend_dir(project_dir: Path) -> Optional[Path]:
    """
    Risolve la directory frontend valida (nk_project.json -> root -> frontend/web/client -> apps/*).
    """
    proj = Path(project_dir)
    if not proj.is_dir() or is_reparse_entry(proj):
        return None
    if (cfg_fe := _resolve_nk_project_frontend_dir(proj)) is not None:
        return cfg_fe
    if _has_valid_pkg_json(proj):
        return proj
    for sub_name in _FRONTEND_CANDIDATES:
        if _has_valid_pkg_json(cand := proj / sub_name):
            return cand
    return _find_apps_frontend_dir(proj / "apps")


def resolve_windows_cmd_executable(cmd: Sequence[str]) -> List[str]:
    """Risolve cmd[0] tramite shutil.which su Windows quando e un nome comando non path."""
    out = list(cmd)
    if os.name == "nt" and out:
        exe = str(out[0])
        if exe and not Path(exe).is_absolute() and "/" not in exe and "\\" not in exe:
            if resolved := shutil.which(exe):
                out[0] = resolved
    return out


__all__ = [
    "resolve_frontend_dir",
    "resolve_project_layout",
    "resolve_windows_cmd_executable",
]
