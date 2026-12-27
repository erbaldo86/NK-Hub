# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib scoped tool-selection and filter helpers for NK-Verify SARIF normalizer.
"""Helper deterministici pure-stdlib per scoping pip-audit, mypy, code_shape e node --check."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, FrozenSet, List, Mapping, Optional, Sequence

from _internal.nk_common.io import is_reparse_entry, read_json_safe

CODESHAPE_SCHEMA_VERSION = "nk-code-shape-v3.1"
DEFAULT_BASELINE_REL = "nk_tracking/arch_baseline.json"
_LEGACY_V1_POLICY = "NK-DeepModule-v1"
_DEP_LOCK_EXACT: FrozenSet[str] = frozenset(
    ("setup.py", "poetry.lock", "uv.lock", "pdm.lock", "pipfile.lock")
)
_ASSET_BUILDER_RELS: tuple[str, ...] = (
    "scripts/build_assets.py",
    "scripts/build_platform_assets.py",
)


def is_requirements_manifest(path: Path) -> bool:
    """True se il file e un manifest requirements*.txt."""
    name = path.name.lower()
    return name.startswith("requirements") and name.endswith(".txt")


def build_pip_audit_cmd(
    root: Path,
    confined: Optional[Sequence[Path]],
    *,
    has_root_manifest_fn: Callable[[Path], bool],
    pyproject_has_deps_fn: Callable[[Path], bool],
) -> Optional[List[str]]:
    """Costruisce il comando pip-audit confinato ai soli manifest Python nel perimetro files."""
    if confined is None:
        return ["pip-audit", "--format", "json"] if has_root_manifest_fn(root) else None
    req_files = [p for p in confined if is_requirements_manifest(p)]
    if req_files:
        r_args = [arg for p in req_files for arg in ("-r", str(p))]
        return ["pip-audit", *r_args, "--format", "json"]
    has_dep_manifest = any(
        (name := p.name.lower()) in _DEP_LOCK_EXACT
        or (name == "pyproject.toml" and pyproject_has_deps_fn(p))
        for p in confined
    )
    return ["pip-audit", "--format", "json"] if has_dep_manifest else None


def build_mypy_cmd(root: Path, files: Optional[Sequence[str]], has_py: bool) -> Optional[List[str]]:
    """Costruisce il comando mypy aggiungendo --follow-imports=silent quando files e confinato."""
    if not has_py:
        return None
    cmd = ["mypy", "--no-error-summary", "--show-column-numbers"]
    if (root / "scripts").is_dir():
        cmd.append("--explicit-package-bases")
    if files is not None:
        cmd.append("--follow-imports=silent")
    return cmd


def build_mypy_rel_filter(
    root: Path,
    files: Optional[Sequence[str]],
    confined_fn: Callable[[Path, Sequence[str]], List[Path]],
    norm_rel_fn: Callable[[str, Path], str],
) -> Optional[set[str]]:
    """Restituisce il set di path relativi ammessi per mypy ogni volta che files e non-None."""
    if files is None:
        return None
    return {norm_rel_fn(str(p), root).lower() for p in confined_fn(root, files)}


def select_tool_rel_filter(
    tool: str,
    gl_filter: Optional[set[str]],
    mypy_filter: Optional[set[str]],
) -> Optional[set[str]]:
    """Seleziona il filtro allowed_rel_filter corretto per ciascuno scanner CLI."""
    if tool == "gitleaks":
        return gl_filter
    if tool == "mypy":
        return mypy_filter
    return None


def _has_reparse_in_chain(path: Path, root: Path) -> bool:
    cur = Path(os.path.abspath(str(path)))
    stop = Path(os.path.abspath(str(root)))
    while cur != stop:
        if is_reparse_entry(cur):
            return True
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return is_reparse_entry(stop)


def normalize_safe_baseline_rel(raw: Any) -> Optional[str]:
    """Valida e normalizza un path relativo sicuro per code_shape.baseline (no traversal)."""
    if not isinstance(raw, str):
        return None
    clean = raw.strip().replace("\\", "/")
    if not clean or clean.startswith("/") or clean.endswith("/"):
        return None
    if ":" in clean or "\x00" in clean:
        return None
    parts = clean.split("/")
    if any(part in ("", ".", "..") or part.endswith((".", " ")) for part in parts):
        return None
    return "/".join(parts)


def read_code_shape_project_config(root: Path) -> dict[str, Any]:
    """Legge la sezione code_shape da root/nk_project.json senza seguire reparse point."""
    proj_fp = root / "nk_project.json"
    if _has_reparse_in_chain(proj_fp, root):
        return {}
    data = read_json_safe(proj_fp, require_dict=True, reparse_check=is_reparse_entry)
    if not isinstance(data, dict):
        return {}
    cs_cfg = data.get("code_shape")
    return dict(cs_cfg) if isinstance(cs_cfg, Mapping) else {}


def is_v31_app_project(root: Path) -> bool:
    """True se nk_project.json dichiara code_shape.schema_version == nk-code-shape-v3.1."""
    cs_cfg = read_code_shape_project_config(root)
    return str(cs_cfg.get("schema_version") or "") == CODESHAPE_SCHEMA_VERSION


def is_legacy_v1_baseline(base: Mapping[str, Any]) -> bool:
    """True se la baseline usa lo schema legacy NK-DeepModule-v1 (non v3.1)."""
    return (
        str(base.get("policy") or "") == _LEGACY_V1_POLICY
        and str(base.get("schema_version") or "") != CODESHAPE_SCHEMA_VERSION
    )


def resolve_code_shape_baseline_path(
    root: Path, *, project_cfg: Optional[Mapping[str, Any]] = None
) -> Optional[Path]:
    """Risolve code_shape.baseline da nk_project.json con guard anti-traversal e anti-reparse."""
    cs_cfg = project_cfg if project_cfg is not None else read_code_shape_project_config(root)
    raw_bl = cs_cfg.get("baseline")
    if raw_bl is None or (isinstance(raw_bl, str) and not raw_bl.strip()):
        default_bp = root / "nk_tracking" / "arch_baseline.json"
        return None if _has_reparse_in_chain(default_bp, root) else default_bp
    safe_rel = normalize_safe_baseline_rel(raw_bl)
    if safe_rel is None:
        return None
    cand = root.joinpath(*safe_rel.split("/"))
    try:
        if _has_reparse_in_chain(cand, root):
            return None
        if not cand.resolve().is_relative_to(root.resolve()):
            return None
    except (OSError, ValueError):
        return None
    return cand


def should_skip_code_shape(root: Path, prof: str, base: Mapping[str, Any]) -> bool:
    """Salta _run_code_shape_guard solo per app-repo legacy v1 o con policy assente."""
    if prof != "app-repo":
        return False
    proj_fp = root / "nk_project.json"
    pol_fp = root / "nk_genome" / "configs" / "code_shape_policy.json"
    if _has_reparse_in_chain(proj_fp, root) or _has_reparse_in_chain(pol_fp, root):
        return False
    if is_v31_app_project(root):
        return False
    return is_legacy_v1_baseline(base) or not pol_fp.is_file()


def has_asset_bundle_builder(root: Path) -> bool:
    """True se il repo usa build_assets.py o build_platform_assets.py per assemblare bundle JS."""
    return any(
        not is_reparse_entry(root / rel) and (root / rel).is_file() for rel in _ASSET_BUILDER_RELS
    )


def is_bundle_part_js(
    jf: Path,
    root: Path,
    has_builder: bool,
    norm_rel_fn: Callable[[str, Path], str],
) -> bool:
    """True se jf e un frammento *_part.js sotto assets/modules/ con asset builder attivo."""
    if not has_builder:
        return False
    rel = norm_rel_fn(str(jf), root).lower()
    return rel.endswith("_part.js") and "/assets/modules/" in f"/{rel}"


def filter_node_check_js_files(
    root: Path,
    js_files: Sequence[Path],
    norm_rel_fn: Callable[[str, Path], str],
) -> List[Path]:
    """Filtra i frammenti *_part.js sotto assets/modules/ prima di invocare node --check."""
    has_builder = has_asset_bundle_builder(root)
    return [jf for jf in js_files if not is_bundle_part_js(jf, root, has_builder, norm_rel_fn)]


__all__ = [
    "CODESHAPE_SCHEMA_VERSION",
    "DEFAULT_BASELINE_REL",
    "build_mypy_cmd",
    "build_mypy_rel_filter",
    "build_pip_audit_cmd",
    "filter_node_check_js_files",
    "has_asset_bundle_builder",
    "is_bundle_part_js",
    "is_legacy_v1_baseline",
    "is_requirements_manifest",
    "is_v31_app_project",
    "normalize_safe_baseline_rel",
    "read_code_shape_project_config",
    "resolve_code_shape_baseline_path",
    "select_tool_rel_filter",
    "should_skip_code_shape",
]
