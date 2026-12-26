# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib EXTERNAL_APP path classification rules for 4-tier 2PC tier_classifier.
"""Regole e classificatore path esterni (EXTERNAL_APP) per tier_classifier (pure stdlib -S)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, FrozenSet, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook

_EXT_SAFE_BASENAMES: FrozenSet[str] = frozenset({"active.json"})
_EXT_APP_TIER_A_PREFIXES: Tuple[str, ...] = (
    "src/",
    "src_app/",
    "app/",
    "components/",
    "lib/",
    "pages/",
    "public/",
    "docs/",
    "frontend/",
    "backend/",
    "static/",
    "assets/",
    "packages/",
    "apps/",
    "web/",
    "client/",
    "server/",
    "shared/",
    "styles/",
    "hooks/",
    "types/",
    "utils/",
)
_EXT_APP_TIER_A_EXACT: FrozenSet[str] = frozenset(
    {
        "active.json",
        "tsconfig.json",
        "readme.md",
        "changelog.md",
        "patch_notes.md",
        ".gitignore",
    }
)
_EXT_TIER_C_PREFIXES: Tuple[str, ...] = (
    ".agents/",
    "scripts/",
    "prisma/",
    ".github/",
    "deploy/",
    "migrations/",
)
_EXT_TIER_C_EXACT: FrozenSet[str] = frozenset(
    {
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lockb",
        "conftest.py",
        "pytest.ini",
        "pyproject.toml",
        "ruff.toml",
        "dockerfile",
        ".npmrc",
        ".yarnrc",
        ".env",
        "nk_project.json",
        "alembic.ini",
        "nk_tracking/arch_baseline.json",
        "arch_baseline.json",
    }
)
_EXT_TIER_C_BASE_PREFIXES: Tuple[str, ...] = (
    "requirements",
    "dockerfile",
    "docker-compose",
    "wrangler.",
    ".yarnrc",
    ".env",
    ".eslintrc",
    ".babelrc",
    "rbac.",
    "security.",
)
_EXT_TEST_SUFFIXES: Tuple[str, ...] = (
    ".test.ts",
    ".test.tsx",
    ".test.js",
    ".test.jsx",
    ".spec.ts",
    ".spec.tsx",
    ".spec.js",
    ".spec.jsx",
)
_EXT_ROLE_MARKER_DIRS: Tuple[str, ...] = (
    "src_app",
    "src",
    "app",
    "frontend",
    "backend",
    "packages",
    "apps",
)


def _resolve_ext_overlay_file(root: Path, stg: Optional[Path], rel_posix: str) -> Optional[Path]:
    """Risolve un file nell'overlay staging -> produzione."""
    if stg is not None and (stg_cand := stg / rel_posix).is_file():
        return stg_cand
    prod_cand = root / rel_posix
    return prod_cand if prod_cand.is_file() else None


_EXT_SENSITIVE_DIR_SEGS: Tuple[str, ...] = (
    "/prisma/",
    "/migrations/",
    "/deploy/",
    "/.github/",
    "/.agents/",
    "/auth/",
    "/security/",
    "/rbac/",
    "/middleware/",
)


def _is_ext_sensitive_subpath(low: str, base: str) -> bool:
    """Restituisce True se il path esterno tocca superfici sensibili TIER_C."""
    wrapped = f"/{low}"
    return (
        low in _EXT_TIER_C_EXACT
        or base in _EXT_TIER_C_EXACT
        or low.startswith(_EXT_TIER_C_PREFIXES)
        or base.startswith(_EXT_TIER_C_BASE_PREFIXES)
        or ".config." in base
        or any(seg in wrapped for seg in _EXT_SENSITIVE_DIR_SEGS)
        or base.startswith(("middleware.", "proxy."))
    )


def _is_ext_tier_b(low: str, base: str) -> bool:
    """Restituisce True se il path esterno appartiene alla superficie test/baseline TIER_B."""
    return (
        low in ("nk_tracking/quality_baseline.json", ".coveragerc")
        or (
            (low.startswith("tests/") or "/tests/" in f"/{low}")
            and low.endswith(".py")
            and base != "conftest.py"
        )
        or low.endswith(_EXT_TEST_SUFFIXES)
    )


def _classify_ext_app_path(low: str) -> str:
    """Classifica un percorso relativo normalizzato per repo EXTERNAL_APP."""
    base = low.rsplit("/", 1)[-1]
    if _is_ext_sensitive_subpath(low, base):
        return "TIER_C"
    if _is_ext_tier_b(low, base):
        return "TIER_B"
    if (
        low.startswith(_EXT_APP_TIER_A_PREFIXES)
        or low in _EXT_APP_TIER_A_EXACT
        or (low.startswith("nk_tracking/") and low.endswith(".md"))
    ):
        return "TIER_A"
    return "TIER_C"


def _is_safe_tsconfig_item(raw: Any) -> bool:
    if not isinstance(raw, str) or not (s := raw.strip()):
        return False
    if s.startswith(("/", "\\")) or ":" in s or "\x00" in s:
        return False
    parts = [p for p in s.replace("\\", "/").split("/") if p]
    return bool(parts) and ".." not in parts


def _is_safe_tsconfig_extends(ext_val: Any) -> bool:
    """Verifica che tsconfig.extends non contenga path traversal o escape."""
    items = (
        [ext_val]
        if isinstance(ext_val, str)
        else (list(ext_val) if isinstance(ext_val, list) else None)
    )
    return items is not None and all(_is_safe_tsconfig_item(r) for r in items)


def _is_tsconfig_tier_a_safe(root: Path, stg: Optional[Path], clean_rel: str) -> bool:
    """Verifica che tsconfig.json non introduca compilerOptions.plugins o extends non sicuri."""
    if (eff_fp := _resolve_ext_overlay_file(root, stg, clean_rel)) is None or is_reparse_entry(
        eff_fp
    ):
        return False
    try:
        data = json.loads(
            eff_fp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    if isinstance(co := data.get("compilerOptions"), dict) and co.get("plugins"):
        return False
    return True if "extends" not in data else _is_safe_tsconfig_extends(data["extends"])


def _ext_bypasses_tier_c(low: str, base: str, is_hub: bool) -> bool:
    """Permette a file sicuri esterni (es. active.json) di non essere forzati in TIER_C."""
    return not is_hub and base in _EXT_SAFE_BASENAMES and low in _EXT_SAFE_BASENAMES


def _apply_ext_tsconfig_guard(
    root: Path, stg: Optional[Path], clean_rel: str, is_safe: bool, tier: str, is_hub: bool
) -> str:
    """Promuove tsconfig*.json esterno a TIER_C se non supera il controllo statico sicuro."""
    base = clean_rel.lower().rsplit("/", 1)[-1]
    is_ts_cfg = base == "tsconfig.json" or (base.startswith("tsconfig.") and base.endswith(".json"))
    if (
        not is_hub
        and is_safe
        and is_ts_cfg
        and tier == "TIER_A"
        and not _is_tsconfig_tier_a_safe(root, stg, clean_rel)
    ):
        return "TIER_C"
    return tier


__all__: list[str] = []
