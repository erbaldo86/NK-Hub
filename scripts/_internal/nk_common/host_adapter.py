# -*- coding: utf-8 -*-
# [ROLE]: Confined pure-stdlib IDE host path, transcript, and config adapter (S-ADR-08).
"""Adattatore confinato per path e configurazione dell'host IDE (S-ADR-08, pure stdlib -S)."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional, Tuple, Union

HOST_COUPLING_PATTERNS: Tuple[str, ...] = (
    ".gemini/antigravity",
    ".gemini\\antigravity",
    "antigravity/brain",
    "antigravity\\brain",
)
HOST_TRANSCRIPT_FILENAME: str = "transcript.jsonl"
HOST_TRANSCRIPT_FULL_FILENAME: str = "transcript_full.jsonl"
HOST_COMPACTION_PREFIXES: Tuple[str, ...] = ("<CONTEXT_SUMMARY>", "# Resuming from a compaction")
HOST_SKIP_INTERVIEW_MARKER: str = "[skip-interview]"
_BRAIN_MARKER = ("antigravity", "brain")


def _norm_expand_dir(raw: str) -> Path:
    return Path(os.path.expandvars(raw.strip())).expanduser().resolve()


def _win32_shell_profile_dir() -> str:
    """
    Risolve CSIDL_PROFILE via shell32 su Windows quando USERPROFILE/HOME mancano (es. canary -I -S).
    """
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(260)
        if (
            sys.platform == "win32"
            and ctypes.WinDLL("shell32", use_last_error=True).SHGetFolderPathW(
                None, 0x0028, None, 0, buf
            )
            == 0
        ):
            return buf.value.strip()
    except (OSError, AttributeError, ValueError):
        pass
    return ""


def _fallback_host_home_str() -> str:
    """Fallback deterministico per Path.home() in ambienti isolati senza USERPROFILE/HOME."""
    try:
        return str(Path.home())
    except RuntimeError:
        return _win32_shell_profile_dir() or str(
            Path(tempfile.gettempdir()) / "__nk_isolated_home__"
        )


def resolve_host_home_dir() -> Path:
    """Risolve la home dell'utente per l'host IDE da USERPROFILE/HOME."""
    raw = os.environ.get("USERPROFILE") or os.environ.get("HOME") or _fallback_host_home_str()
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


_INVALID_CONV_ID_TOKENS = ("/", "\\", "..", ":", "\x00")


def _validate_host_brain_conv_id(base: Path, conv_id: Any, cid: str) -> Path:
    """Valida e risolve conv_id confinato sotto la directory brain base."""
    if cid in (".", "..") or any(tok in cid for tok in _INVALID_CONV_ID_TOKENS):
        raise ValueError(f"conv_id non valido per host brain dir: {conv_id!r}")
    resolved = (base / cid).resolve()
    if resolved == base or not resolved.is_relative_to(base):
        raise ValueError(f"conv_id fuori da host brain dir: {conv_id!r}")
    return resolved


def resolve_host_brain_dir(conv_id: Optional[str] = None) -> Path:
    """Restituisce la directory brain dell'host (opzionalmente scoped a conv_id)."""
    base = (resolve_host_app_root() / "brain").resolve()
    cid = str(conv_id or "").strip()
    return _validate_host_brain_conv_id(base, conv_id, cid) if cid else base


def resolve_host_mcp_dir() -> Path:
    """Restituisce la directory degli schemi MCP dell'host."""
    return (resolve_host_app_root() / "mcp").resolve()


def resolve_host_global_config_dir() -> Path:
    """Restituisce la directory config globale dell'host (.gemini/config)."""
    if override := os.environ.get("NK_HOST_GLOBAL_CONFIG_DIR", "").strip():
        return _norm_expand_dir(override)
    return (resolve_host_config_root() / "config").resolve()


def resolve_host_teamwork_dir() -> Path:
    """Restituisce la directory teamwork scratch dell'host
    (.gemini/antigravity/scratch/teamwork).
    """
    if override := os.environ.get("NK_HOST_TEAMWORK_DIR", "").strip():
        return _norm_expand_dir(override)
    return (resolve_host_app_root() / "scratch" / "teamwork").resolve()


def resolve_host_transcript_path(conv_id: str, *, prefer_full: bool = False) -> Path:
    """
    Risolve il percorso del transcript per conv_id scegliendo transcript_full.jsonl se preferito e
    presente.
    """
    clean_cid = str(conv_id or "").strip()
    if not clean_cid:
        raise ValueError("conv_id non valido per host transcript path: ''")
    logs_dir = resolve_host_brain_dir(clean_cid) / ".system_generated" / "logs"
    std_path = logs_dir / HOST_TRANSCRIPT_FILENAME
    if prefer_full:
        full_path = logs_dir / HOST_TRANSCRIPT_FULL_FILENAME
        if full_path.is_file():
            return full_path
    return std_path


def extract_termination_reason(payload: Mapping[str, Any], default: str = "NO_TOOL_CALL") -> str:
    """Estrae terminationReason / termination_reason normalizzato in maiuscolo."""
    raw = (
        payload.get("terminationReason")
        if "terminationReason" in payload
        else payload.get("termination_reason", default)
    )
    return str(raw or default).strip().upper() or default


def is_host_brain_path(path: Union[str, Path]) -> bool:
    """True se il path appartiene alla gerarchia host antigravity/brain."""
    parts = [p.lower() for p in Path(str(path or "")).parts]
    return any(parts[i : i + 2] == list(_BRAIN_MARKER) for i in range(max(0, len(parts) - 1)))


__all__ = [
    "HOST_COMPACTION_PREFIXES",
    "HOST_COUPLING_PATTERNS",
    "HOST_SKIP_INTERVIEW_MARKER",
    "HOST_TRANSCRIPT_FILENAME",
    "HOST_TRANSCRIPT_FULL_FILENAME",
    "extract_termination_reason",
    "is_host_brain_path",
    "resolve_host_app_root",
    "resolve_host_brain_dir",
    "resolve_host_config_root",
    "resolve_host_global_config_dir",
    "resolve_host_home_dir",
    "resolve_host_mcp_dir",
    "resolve_host_teamwork_dir",
    "resolve_host_transcript_path",
]
