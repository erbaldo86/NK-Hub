# -*- coding: utf-8 -*-
"""Pacchetto motore deterministico NK-Verify / TAS v7 (DOM-04, grafo aciclico)."""

from __future__ import annotations

import os
from typing import Dict, Mapping, Optional, Tuple

VERIFY_SCHEMA_VERSION: str = "nk-verify-v7.1"
CONFIDENCE_THRESHOLD: int = 80
FPR_TARGET_MAX: float = 0.01
SUPPORTED_PROFILES: Tuple[str, ...] = ("quick", "standard", "deep")
FORBIDDEN_MODEL_PIN_TOKENS: Tuple[str, ...] = (
    "writer_model",
    "recommended_model",
    "preferred_model",
    "model_override",
    "model_pin",
)

_PROFILE_ENV_KEYS = frozenset(
    ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH")
)
_SAFE_ENV_ALLOWLIST = frozenset(
    (
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TERM",
        "TZ",
        "NO_COLOR",
        "OS",
        "SYSTEMDRIVE",
        "HOMEDRIVE",
        "HOMEPATH",
    )
)


def build_sanitized_env(
    base_env: Optional[Mapping[str, str]] = None, *, strip_profile_dirs: bool = False
) -> Dict[str, str]:
    """Costruisce un ambiente allowlist rimuovendo segreti e preservando sole variabili sicure."""
    source = os.environ if base_env is None else base_env
    drop = _PROFILE_ENV_KEYS if strip_profile_dirs else frozenset()
    sanitized = {
        str(k): str(v)
        for k, v in source.items()
        if (uk := str(k).upper()) in _SAFE_ENV_ALLOWLIST and uk not in drop
    }
    sanitized["PYTHONDONTWRITEBYTECODE"] = "1"
    sanitized.setdefault("PYTHONUTF8", "1")
    return sanitized


__all__ = (
    "CONFIDENCE_THRESHOLD",
    "FORBIDDEN_MODEL_PIN_TOKENS",
    "FPR_TARGET_MAX",
    "SUPPORTED_PROFILES",
    "VERIFY_SCHEMA_VERSION",
    "build_sanitized_env",
)
