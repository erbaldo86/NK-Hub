# -*- coding: utf-8 -*-
"""Risoluzione deterministica di scripts/, workspace root, NK Proget e UTF-8."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Optional, Sequence, Tuple

from _internal.nk_common.paths_helpers import (  # noqa: F401
    _EXTERNAL_PROJECTS_CMD_RE,
    _NK_PROGET_LOCALE_CMD_RE,
    _NK_PROGET_ONLINE_CMD_RE,
    _NK_PROGET_SLICE_RE,
    _UNEXPANDED_ENV_RE,
    _append_unique_dir_cand,
    _expand_env_strict,
    _extract_project_child,
    _find_consecutive_pair,
    _has_reparse_segment,
    _is_invalid_external_raw,
    _is_online_root_match,
    _normalized_path_parts_low,
    _resolve_legacy_external_project_root,
    _resolve_proget_roots_for_path,
    _strip_win32_device_prefix,
    is_nk_proget_online_path,
    resolve_nk_proget_roots,
    resolve_workspace_root,
)


def resolve_scripts_dir(anchor_file: str) -> str:
    """Risolve il percorso della directory scripts/ a partire dal file ancora."""
    cur = Path(anchor_file or __file__).resolve()
    if cur.name == "scripts" and (cur.is_dir() or not cur.suffix):
        return str(cur)
    for anc in cur.parents:
        if anc.name == "scripts":
            return str(anc)
    return str(cur.parent if cur.suffix or cur.is_file() else cur)


def reconfigure_streams(include_stdin: bool = False) -> None:
    """Riconfigura gli stream standard in UTF-8 senza dipendenze esterne."""
    streams = (sys.stdout, sys.stderr, sys.stdin) if include_stdin else (sys.stdout, sys.stderr)
    for stream in streams:
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def normalize_rel_path(raw: str) -> str:
    """Normalizza un percorso relativo rimuovendo spazi, virgolette, ./ e / iniziali."""
    norm = str(raw or "").strip().strip("\"'").strip().replace("\\", "/")
    while norm.startswith(("./", "/")):
        norm = norm[2:] if norm.startswith("./") else norm.lstrip("/")
    return norm


def strip_rel_dot_prefix(raw: str) -> str:
    """Rimuove prefissi ./ e / iniziali preservando directory dotfile (.agents/, .github/, .staging/)."""
    s = str(raw or "").strip().replace("\\", "/")
    while s.startswith(("./", "/")):
        s = s[2:] if s.startswith("./") else s.lstrip("/")
    return s


def normalize_rel_posix(
    raw: str,
    *,
    strip_trailing: bool = False,
    lower_nt: bool = False,
    casefold: bool = False,
    strip_prefixes: Sequence[str] = (),
) -> str:
    """Normalizza un percorso relativo POSIX rimuovendo ./, / iniziali ed opzionalmente prefissi/case."""
    clean = strip_rel_dot_prefix(raw)
    for pref in strip_prefixes:
        if pref and clean.startswith(pref):
            clean = clean[len(pref) :].lstrip("/")
    if strip_trailing:
        clean = clean.strip("/")
    if casefold:
        return clean.casefold()
    if lower_nt and os.name == "nt":
        return clean.lower()
    return clean


def get_hooks_temp_dir_common(create: bool = True) -> Path:
    """Restituisce la directory temporanea per gli hook espandendo NK_HOOKS_TEMP_DIR in fail-closed."""
    env_dir = _expand_env_strict("NK_HOOKS_TEMP_DIR")
    hooks_dir = Path(env_dir) if env_dir else (Path(tempfile.gettempdir()) / "nk_hooks")
    if create:
        hooks_dir.mkdir(parents=True, exist_ok=True)
    return hooks_dir


def iter_hooks_temp_dir_candidates(
    primary_dir: Optional[Path | str] = None,
) -> Tuple[Path, ...]:
    """Restituisce in ordine deterministico le directory candidate per gli stati L0/hook."""
    out: list[Path] = []
    seen: set[str] = set()
    _append_unique_dir_cand(out, seen, primary_dir)
    _append_unique_dir_cand(out, seen, os.environ.get("NK_HOOKS_TEMP_DIR", "").strip())
    _append_unique_dir_cand(out, seen, Path(tempfile.gettempdir()) / "nk_hooks")
    try:
        from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

        _append_unique_dir_cand(out, seen, resolve_local_appdata_dir() / "nk_hub" / "hooks")
    except (ImportError, OSError):
        pass
    return tuple(out)


def is_nk_proget_locale_path(path_or_str: Path | str) -> bool:
    """Verifica se il percorso ricade sotto NK Proget/Locale/ (mai Online/)."""
    parts = _normalized_path_parts_low(path_or_str)
    if _find_consecutive_pair(parts, "nk proget", "online") >= 0:
        return False
    return _find_consecutive_pair(parts, "nk proget", "locale") >= 0


def is_external_projects_staging_path(path_or_str: Path | str) -> bool:
    """Verifica se il path appartiene a .staging/ di un progetto in Locale o NK_External_Projects."""
    parts = _normalized_path_parts_low(path_or_str)
    if _find_consecutive_pair(parts, "nk proget", "online") >= 0:
        return False
    loc_idx = _find_consecutive_pair(parts, "nk proget", "locale")
    if loc_idx >= 0:
        return (
            len(parts) > loc_idx + 3
            and parts[loc_idx + 2] != ".staging"
            and parts[loc_idx + 3] == ".staging"
        )
    if "nk_external_projects" in parts:
        idx = parts.index("nk_external_projects")
        return (
            len(parts) > idx + 2
            and parts[idx + 1] != ".staging"
            and parts[idx + 2] == ".staging"
        )
    return False


def cmd_mentions_nk_proget_online(text: str) -> bool:
    """Rileva riferimenti testuali o CLI verso NK Proget/Online, normalizzando ./ e ../."""
    norm = str(text or "").replace("\\", "/")
    if _NK_PROGET_ONLINE_CMD_RE.search(norm):
        return True
    return any(is_nk_proget_online_path(m.group(0)) for m in _NK_PROGET_SLICE_RE.finditer(norm))


def cmd_mentions_nk_proget_locale(text: str) -> bool:
    """Rileva riferimenti testuali o CLI verso NK Proget/Locale."""
    return bool(_NK_PROGET_LOCALE_CMD_RE.search(str(text or "").replace("\\", "/")))


def cmd_mentions_external_project(text: str) -> bool:
    """Rileva riferimenti testuali o CLI verso NK_External_Projects/ o NK Proget/Locale/."""
    return bool(_EXTERNAL_PROJECTS_CMD_RE.search(str(text or "").replace("\\", "/")))


def resolve_external_project_root(
    path: Path | str, *, anchor_root: Optional[Path | str] = None
) -> Optional[Path]:
    """Risolve la root del progetto esterno sotto NK Proget/Locale o NK_External_Projects.

    Restituisce None in modo fail-closed se path e vuoto, ricade in NK Proget/Online/,
    contiene marker %VAR% non espansi, attraversa reparse point o e fuori scope.
    """
    raw = _strip_win32_device_prefix(str(path or ""))
    if _is_invalid_external_raw(raw):
        return None
    norm_abs = Path(os.path.abspath(os.path.normpath(raw.replace("/", os.sep).replace("\\", os.sep))))
    resolved_p = norm_abs.resolve(strict=False)
    if is_nk_proget_online_path(norm_abs) or is_nk_proget_online_path(resolved_p):
        return None
    locale_root, online_root = _resolve_proget_roots_for_path(norm_abs, anchor_root)
    if _is_online_root_match(resolved_p, online_root):
        return None
    if locale_root is not None and (found := _extract_project_child(resolved_p, locale_root)) is not None:
        return found
    return _resolve_legacy_external_project_root(resolved_p, anchor_root)
