# -*- coding: utf-8 -*-
# [ROLE]: RSI profile resolution, scan-dir discovery, and parallel CodeShape runner helpers.
"""Profile resolution and target discovery helpers for scripts/rsi_loop.py."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import pickle
import stat
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.paths import resolve_staging_dir

RSI_PROFILE_CHOICES: Tuple[str, ...] = (
    "auto",
    "control-plane",
    "app-repo-fullstack",
    "generic",
    "app-repo",
    "orchestration",
    "docs-asset",
)
_PROFILE_CANONICAL_MAP: Dict[str, str] = {
    "control-plane": "control-plane",
    "app-repo-fullstack": "app-repo-fullstack",
    "app-repo": "app-repo-fullstack",
    "generic": "generic",
    "orchestration": "generic",
    "docs-asset": "generic",
}
_SKIP_SCAN_DIRS = frozenset(
    {"__pycache__", ".staging", ".pytest_cache", ".git", "node_modules", ".next", ".venv", "venv"}
)
_POOL_FALLBACK_ERRORS = (
    OSError,
    PermissionError,
    RuntimeError,
    ValueError,
    EOFError,
    ImportError,
    ModuleNotFoundError,
    AttributeError,
    pickle.PickleError,
)


def _is_reparse_unsafe(path: Path) -> bool:
    try:
        st = os.lstat(path)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0
    except OSError:
        return True


def _is_reparse_safe(path: Path) -> bool:
    return _is_reparse_unsafe(path)


def _read_json_dict_safe(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file() or _is_reparse_safe(path):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _normalize_profile_token(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    return _PROFILE_CANONICAL_MAP.get(raw.strip().lower())


def _entry_matches_root(ent: Any, root: Path, norm_root: str) -> bool:
    if not isinstance(ent, dict):
        return False
    ent_path = str(ent.get("path") or ent.get("abs_path") or "").strip()
    if ent_path:
        try:
            if os.path.normcase(str(Path(ent_path).resolve())) == norm_root:
                return True
        except OSError:
            pass
    ent_name = str(ent.get("name") or ent.get("id") or "").strip().casefold()
    return bool(ent_name and ent_name == root.name.casefold())


def _profile_from_index_doc(
    doc: Optional[Dict[str, Any]], root: Path, norm_root: str
) -> Optional[str]:
    raw_entries = (
        (doc or {}).get("repos") or (doc or {}).get("projects") or (doc or {}).get("entries")
    )
    items: List[Any] = (
        list(raw_entries.values())
        if isinstance(raw_entries, dict)
        else (raw_entries if isinstance(raw_entries, list) else [])
    )
    for ent in items:
        if _entry_matches_root(ent, root, norm_root):
            prof = _normalize_profile_token(ent.get("profile"))
            if prof is not None:
                return prof
    return None


def _lookup_ecosystem_index_profile(root: Path) -> Optional[str]:
    env_idx = os.environ.get("NK_ECOSYSTEM_INDEX_PATH", "").strip()
    candidates = [
        *([] if not env_idx else [Path(env_idx)]),
        root / "ECOSYSTEM_INDEX.json",
        root.parent / "index" / "ECOSYSTEM_INDEX.json",
        root.parent.parent / "index" / "ECOSYSTEM_INDEX.json",
        root.parent.parent.parent / "index" / "ECOSYSTEM_INDEX.json",
    ]
    norm_root = os.path.normcase(str(root.resolve()))
    for idx_path in candidates:
        prof = _profile_from_index_doc(_read_json_dict_safe(idx_path), root, norm_root)
        if prof is not None:
            return prof
    return None


def _profile_from_project_cfg(root: Path) -> Optional[str]:
    proj_cfg = _read_json_dict_safe(root / "nk_project.json")
    if proj_cfg is None:
        return None
    cs_cfg = proj_cfg.get("code_shape")
    if isinstance(cs_cfg, dict) and (p := _normalize_profile_token(cs_cfg.get("profile"))):
        return p
    return _normalize_profile_token(proj_cfg.get("profile"))


def resolve_rsi_profile(root: Path, requested_profile: Optional[str] = None) -> str:
    """Risolve il profilo canonico RSI (decoupled from governance_tier)."""
    if requested_profile is not None:
        clean = str(requested_profile).strip().lower()
        if clean and clean != "auto":
            norm = _normalize_profile_token(clean)
            if norm is None:
                raise ValueError(f"Profilo RSI non valido: {requested_profile!r}")
            return norm
    return (
        _profile_from_project_cfg(root) or _lookup_ecosystem_index_profile(root) or "control-plane"
    )


def _code_shape_profile_for_rsi(root: Path, canonical_profile: str) -> str:
    proj_cfg = _read_json_dict_safe(root / "nk_project.json")
    if proj_cfg is not None and isinstance(proj_cfg.get("code_shape"), dict):
        raw_cs = str(proj_cfg["code_shape"].get("profile") or "").strip().lower()
        if raw_cs in ("control-plane", "app-repo"):
            return raw_cs
    return "app-repo" if canonical_profile == "app-repo-fullstack" else "control-plane"


def _is_valid_rel_parts(raw_rel: Any) -> Optional[List[str]]:
    if not isinstance(raw_rel, str):
        return None
    clean = raw_rel.strip().replace("\\", "/")
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return None
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") or p.endswith((".", " ")) for p in parts):
        return None
    return parts


def _safe_scan_rel_path(base_root: Path, raw_rel: Any) -> Optional[Path]:
    parts = _is_valid_rel_parts(raw_rel)
    if parts is None:
        return None
    cur = base_root
    for part in parts:
        cur = cur / part
        if cur.exists() and _is_reparse_safe(cur):
            return None
    try:
        inside = cur.resolve().is_relative_to(base_root.resolve())
    except (OSError, ValueError):
        return None
    return cur if (inside and cur.exists()) else None


def _load_project_scan_dirs(root: Path, base_root: Path) -> List[Path]:
    proj_cfg = _read_json_dict_safe(root / "nk_project.json")
    if proj_cfg is None or not isinstance(proj_cfg.get("code_shape"), dict):
        return []
    raw_dirs = proj_cfg["code_shape"].get("scan_dirs")
    if not isinstance(raw_dirs, list):
        return []
    out: List[Path] = []
    seen: set[str] = set()
    for item in raw_dirs:
        cand = _safe_scan_rel_path(base_root, item)
        if cand is None:
            continue
        key = os.path.normcase(str(cand))
        if key not in seen:
            seen.add(key)
            out.append(cand)
    return out


def _iter_base_py_files(base: Path, exclude_top_tests: bool) -> List[Path]:
    if base.is_file() and base.suffix == ".py" and not _is_reparse_safe(base):
        return [base]
    if not base.is_dir() or _is_reparse_safe(base):
        return []
    if exclude_top_tests and base.name.lower() == "tests":
        return []
    out: List[Path] = []
    for p in sorted(base.rglob("*.py")):
        rp = p.relative_to(base).parts
        if _SKIP_SCAN_DIRS.isdisjoint(rp) and not (
            exclude_top_tests and rp and rp[0].lower() == "tests"
        ):
            out.append(p)
    return out


def _collect_py_under(bases: Sequence[Path], *, exclude_top_tests: bool = False) -> List[Path]:
    targets: List[Path] = []
    seen: set[str] = set()
    for base in bases:
        for p in _iter_base_py_files(base, exclude_top_tests):
            key = os.path.normcase(str(p))
            if key not in seen:
                seen.add(key)
                targets.append(p)
    return targets


def _default_scan_roots_for_profile(
    root: Path, canonical_profile: str, *, include_tests: bool
) -> List[Path]:
    if canonical_profile == "app-repo-fullstack":
        names = (
            ("src_app", "src", "app", "backend", "scripts", "backend/tests", "tests")
            if include_tests
            else ("src_app", "src", "app", "backend", "scripts", ".agents/workflows")
        )
    elif canonical_profile == "generic":
        names = (
            ("scripts", "src", "cabina_core", "mcp_app", "tests")
            if include_tests
            else ("scripts", "src", "cabina_core", "mcp_app", ".agents/workflows")
        )
    else:
        names = ("scripts", "tests") if include_tests else ("scripts", ".agents/workflows")
    return [root / nm for nm in names if (root / nm).is_dir()]


def _discover_static_ast_targets(
    root: Path, lane_id: Optional[str], *, profile: Optional[str] = None
) -> List[Path]:
    if lane_id:
        targets: List[Path] = []
        stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
        if stg_dir.is_dir():
            for p in sorted(stg_dir.rglob("*.py")):
                rel_parts = p.relative_to(stg_dir).parts
                if "__pycache__" not in p.parts and (
                    not rel_parts or rel_parts[0].lower() != "tests"
                ):
                    targets.append(p)
        return targets
    configured = _load_project_scan_dirs(root, root)
    if configured:
        return _collect_py_under(configured, exclude_top_tests=True)
    eff_prof = resolve_rsi_profile(root, profile)
    bases = _default_scan_roots_for_profile(root, eff_prof, include_tests=False)
    return _collect_py_under(bases, exclude_top_tests=True)


def _discover_code_shape_targets(
    root: Path, lane_id: Optional[str], *, profile: Optional[str] = None
) -> Tuple[List[Path], Path]:
    if lane_id:
        targets: List[Path] = []
        stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
        if stg_dir.is_dir():
            configured_stg = _load_project_scan_dirs(root, stg_dir)
            if configured_stg:
                return _collect_py_under(configured_stg, exclude_top_tests=False), stg_dir
            for p in sorted(stg_dir.rglob("*.py")):
                rel_parts = p.relative_to(stg_dir).parts
                if (
                    "__pycache__" not in rel_parts
                    and rel_parts
                    and rel_parts[0].lower() in ("scripts", "tests")
                ):
                    targets.append(p)
        return targets, stg_dir
    configured = _load_project_scan_dirs(root, root)
    if configured:
        return _collect_py_under(configured, exclude_top_tests=False), root
    eff_prof = resolve_rsi_profile(root, profile)
    bases = _default_scan_roots_for_profile(root, eff_prof, include_tests=True)
    return _collect_py_under(bases, exclude_top_tests=False), root


def _eval_code_shape_chunk(payload: Tuple[Any, ...]) -> List[Dict[str, Any]]:
    if len(payload) >= 4:
        scripts_dir, pol, batch, cs_profile = payload[0], payload[1], payload[2], str(payload[3])
    else:
        scripts_dir, pol, batch = payload[0], payload[1], payload[2]
        cs_profile = "control-plane"
    if scripts_dir and scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from _internal.nk_common import code_shape as cs

    reports: List[Dict[str, Any]] = []
    for rel, raw_b in batch:
        try:
            raw_src = raw_b.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            reports.append({"error_rel": rel, "error_msg": str(exc)})
            continue
        rep = cs.evaluate_file_shape(rel, raw_src, policy=pol, profile=cs_profile)
        rep["bytes"] = len(raw_b)
        reports.append(rep)
    return reports


def _run_code_shape_reports(
    root: Path,
    payloads: List[Tuple[str, bytes]],
    pol: Dict[str, Any],
    *,
    cs_profile: str = "control-plane",
) -> List[Dict[str, Any]]:
    _ = root
    scripts_dir = str(Path(__file__).resolve().parents[2])
    if len(payloads) >= 64:
        workers = min(6, max(2, os.cpu_count() or 2))
        chunks = [payloads[idx::workers] for idx in range(workers)]
        tasks: List[Tuple[Any, ...]] = [
            (scripts_dir, pol, chunk, cs_profile) for chunk in chunks if chunk
        ]
        try:
            with ProcessPoolExecutor(max_workers=len(tasks)) as pool:
                return [item for part in pool.map(_eval_code_shape_chunk, tasks) for item in part]
        except _POOL_FALLBACK_ERRORS:
            pass
    single_task: Tuple[Any, ...] = (
        (scripts_dir, pol, payloads)
        if cs_profile == "control-plane"
        else (scripts_dir, pol, payloads, cs_profile)
    )
    return _eval_code_shape_chunk(single_task)


__all__ = [
    "RSI_PROFILE_CHOICES",
    "_PROFILE_CANONICAL_MAP",
    "_SKIP_SCAN_DIRS",
    "_POOL_FALLBACK_ERRORS",
    "_code_shape_profile_for_rsi",
    "_collect_py_under",
    "_default_scan_roots_for_profile",
    "_discover_code_shape_targets",
    "_discover_static_ast_targets",
    "_entry_matches_root",
    "_eval_code_shape_chunk",
    "_is_reparse_safe",
    "_is_valid_rel_parts",
    "_iter_base_py_files",
    "_load_project_scan_dirs",
    "_lookup_ecosystem_index_profile",
    "_normalize_profile_token",
    "_profile_from_index_doc",
    "_profile_from_project_cfg",
    "_read_json_dict_safe",
    "_run_code_shape_reports",
    "_safe_scan_rel_path",
    "resolve_rsi_profile",
]
