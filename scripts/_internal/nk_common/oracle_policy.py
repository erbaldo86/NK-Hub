# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib (-S) policy for nk_genome document inclusion and exclusion in oracle_lock.
"""Policy centralizzata pure-stdlib (-S) per documenti nk_genome inclusi/esclusi da oracle_lock."""

from __future__ import annotations

from pathlib import Path
from typing import FrozenSet

ORACLE_GENOME_GENERATED_EXCLUDED_LOW: FrozenSet[str] = frozenset(
    {"patch_notes.md", "repo_map.md", "skill_index.md", "nk_registry_manifest.json"}
)
ORACLE_GENOME_PENTAD_EXCLUDED_LOW: FrozenSet[str] = frozenset(
    {"concept_map.md", "idea_canvas.md", "implementation_plan.md", "structural_tree.md"}
)
ORACLE_EXCLUDED_GENOME_DOCS: FrozenSet[str] = (
    ORACLE_GENOME_GENERATED_EXCLUDED_LOW | ORACLE_GENOME_PENTAD_EXCLUDED_LOW
)
ORACLE_GENOME_EXCLUDED_LOW: FrozenSet[str] = ORACLE_EXCLUDED_GENOME_DOCS


def _normalize_genome_rel(rel_posix: str) -> str:
    clean = str(rel_posix or "").strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/").lower()


def is_genome_oracle_json_rel(rel_posix: str) -> bool:
    """True per i JSON di configurazione nk_genome protetti da oracle_lock."""
    low = _normalize_genome_rel(rel_posix)
    if not low or ".." in low.split("/"):
        return False
    return low == "nk_genome/configs/saturation_thresholds.json" or (
        low.startswith("nk_genome/configs/tensor_rsi/") and low.endswith(".json")
    )


def is_genome_oracle_md_rel(rel_posix: str) -> bool:
    """True per i file Markdown nk_genome protetti da oracle_lock (esclusi shards, generati e 4
    Pentad).
    """
    low = _normalize_genome_rel(rel_posix)
    if not (low.startswith("nk_genome/") and low.endswith(".md")):
        return False
    rel_n_low = low[10:]
    if not rel_n_low or ".." in rel_n_low.split("/"):
        return False
    if rel_n_low == "shards" or rel_n_low.startswith("shards/"):
        return False
    if (
        rel_n_low in ORACLE_EXCLUDED_GENOME_DOCS
        or Path(rel_n_low).name in ORACLE_EXCLUDED_GENOME_DOCS
    ):
        return False
    return "/" not in rel_n_low or rel_n_low.startswith("modules/")


def is_genome_oracle_locked_rel(rel_posix: str) -> bool:
    """True se rel_posix (relativo alla root repo) e coperto da oracle_lock sotto nk_genome/."""
    return is_genome_oracle_json_rel(rel_posix) or is_genome_oracle_md_rel(rel_posix)


def is_excluded_oracle_genome_key(lock_key: str) -> bool:
    """True per chiavi oracle_lock (es. ../nk_genome/<excluded>) da escludere/potare al refreeze."""
    norm = str(lock_key or "").strip().replace("\\", "/").lower()
    sub = norm[3:] if norm.startswith("../") else norm.lstrip("./")
    if not sub.startswith("nk_genome/"):
        return False
    rel_n_low = sub[10:]
    return (
        rel_n_low in ORACLE_EXCLUDED_GENOME_DOCS
        or Path(rel_n_low).name in ORACLE_EXCLUDED_GENOME_DOCS
    )


__all__ = [
    "ORACLE_EXCLUDED_GENOME_DOCS",
    "ORACLE_GENOME_EXCLUDED_LOW",
    "ORACLE_GENOME_GENERATED_EXCLUDED_LOW",
    "ORACLE_GENOME_PENTAD_EXCLUDED_LOW",
    "is_excluded_oracle_genome_key",
    "is_genome_oracle_json_rel",
    "is_genome_oracle_locked_rel",
    "is_genome_oracle_md_rel",
]
