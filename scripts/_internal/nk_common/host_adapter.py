# -*- coding: utf-8 -*-
"""Adattatore confinato per path e configurazione dell'host IDE (S-ADR-08, pure stdlib -S)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple, Union

HOST_COUPLING_PATTERNS: Tuple[str, ...] = (
    ".gemini/antigravity",
    ".gemini\\antigravity",
    "antigravity/brain",
    "antigravity\\brain",
)
_BRAIN_MARKER = ("antigravity", "brain")


def _norm_expand_dir(raw: str) -> Path:
    return Path(os.path.expandvars(raw.strip())).expanduser().resolve()


def resolve_host_home_dir() -> Path:
    """Risolve la home dell'utente per l'host IDE da USERPROFILE/HOME."""
    raw = os.environ.get("USERPROFILE") or os.environ.get("HOME") or str(Path.home())
    return _norm_expand_dir(raw)


def resolve_host_config_root() -> Path:
    """Restituisce la directory root di configurazione host (.gemini)."""
    if override := os.environ.get("NK_HOST_CONFIG_DIR", "").strip():
        return _norm_expand_dir(override)
    return (resolve_host_home_dir() / ".gemini").resolve()


def resolve_host_app_root() -> Path:
    """Restituisce la directory applicativa host (.gemini/antigravity)."""
    if override := os.environ.get("NK_HOST_APP_DIR", "").strip():
        return _norm_expand_dir(override)
    return (resolve_host_config_root() / "antigravity").resolve()


def resolve_host_brain_dir(conv_id: Optional[str] = None) -> Path:
    """Restituisce la directory brain dell'host (opzionalmente scoped a conv_id)."""
    base = (resolve_host_app_root() / "brain").resolve()
    cid = str(conv_id or "").strip()
    if not cid:
        return base
    if "/" in cid or "\\" in cid or ".." in cid:
        raise ValueError(f"conv_id non valido per host brain dir: {conv_id!r}")
    return (base / cid).resolve()


def resolve_host_mcp_dir() -> Path:
    """Restituisce la directory degli schemi MCP dell'host."""
    return (resolve_host_app_root() / "mcp").resolve()


def is_host_brain_path(path: Union[str, Path]) -> bool:
    """True se il path appartiene alla gerarchia host antigravity/brain."""
    parts = [p.lower() for p in Path(str(path or "")).parts]
    return any(parts[i : i + 2] == list(_BRAIN_MARKER) for i in range(max(0, len(parts) - 1)))
