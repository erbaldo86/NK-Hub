# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib scoped tool-selection and filter helpers for NK-Verify SARIF normalizer.
"""Helper deterministici pure-stdlib per scoping pip-audit, mypy, code_shape e node --check."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, FrozenSet, List, Mapping, Optional, Sequence

from _internal.nk_common.io import is_reparse_entry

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


def should_skip_code_shape(root: Path, prof: str, base: Mapping[str, Any]) -> bool:
    """Salta _run_code_shape_guard per app-repo con NK-DeepModule-v1 o policy assente."""
    if prof != "app-repo":
        return False
    pol_fp = root / "nk_genome" / "configs" / "code_shape_policy.json"
    return str(base.get("policy") or "") == "NK-DeepModule-v1" or not pol_fp.is_file()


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
    "build_mypy_cmd",
    "build_mypy_rel_filter",
    "build_pip_audit_cmd",
    "filter_node_check_js_files",
    "has_asset_bundle_builder",
    "is_bundle_part_js",
    "is_requirements_manifest",
    "select_tool_rel_filter",
    "should_skip_code_shape",
]
