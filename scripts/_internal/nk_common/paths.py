# -*- coding: utf-8 -*-
"""Risoluzione deterministica di scripts/, workspace root, NK Proget e UTF-8."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

_NK_PROGET_ONLINE_CMD_RE = re.compile(
    r"(?:^|[\s\"'=/\\(])nk\s+proget[/\\]+online(?:$|[\s\"'/\\,;)\]])",
    re.IGNORECASE,
)
_NK_PROGET_LOCALE_CMD_RE = re.compile(
    r"(?:^|[\s\"'=/\\(])nk\s+proget[/\\]+locale(?:$|[\s\"'/\\,;)\]])",
    re.IGNORECASE,
)
_EXTERNAL_PROJECTS_CMD_RE = re.compile(
    r"(?:^|[\s\"'=/\\(])(?:nk_external_projects|nk\s+proget[/\\]+locale)(?:$|[\s\"'/\\,;)\]])",
    re.IGNORECASE,
)
_NK_PROGET_SLICE_RE = re.compile(
    r"nk\s+proget[/\\][^\"';|&\n\r,)]+",
    re.IGNORECASE,
)
_UNEXPANDED_ENV_RE = re.compile(r"%[^%\s/\\]+%")


def resolve_scripts_dir(anchor_file: str) -> str:
    """Risolve il percorso della directory scripts/ a partire dal file ancora."""
    cur = Path(anchor_file or __file__).resolve()
    if cur.name == "scripts" and (cur.is_dir() or not cur.suffix):
        return str(cur)
    for anc in cur.parents:
        if anc.name == "scripts":
            return str(anc)
    return str(cur.parent if cur.suffix or cur.is_file() else cur)


def resolve_workspace_root(anchor_file: str) -> str:
    """Risolve la radice del workspace valutando .staging prima di scripts/ e _internal/."""
    cur = Path(anchor_file or __file__).resolve()
    ancestors = (cur, *cur.parents)
    for cand in ancestors:
        if cand.name == ".staging":
            return str(cand.parent)
    for cand in ancestors:
        if cand.name == "scripts":
            return str(cand.parent)
    return str(cur.parent.parent if cur.parent != cur else cur)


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


def _expand_env_strict(var_name: str) -> str:
    raw_env = os.environ.get(var_name, "").strip()
    if not raw_env:
        return ""
    expanded = os.path.expandvars(raw_env)
    if _UNEXPANDED_ENV_RE.search(expanded):
        raise ValueError(f"Variabile ambiente non espansa in {var_name}: {expanded!r}")
    return expanded


def get_hooks_temp_dir_common(create: bool = True) -> Path:
    """Restituisce la directory temporanea per gli hook espandendo NK_HOOKS_TEMP_DIR in fail-closed."""
    env_dir = _expand_env_strict("NK_HOOKS_TEMP_DIR")
    hooks_dir = Path(env_dir) if env_dir else (Path(tempfile.gettempdir()) / "nk_hooks")
    if create:
        hooks_dir.mkdir(parents=True, exist_ok=True)
    return hooks_dir


def _append_unique_dir_cand(
    out: List[Path], seen: set[str], raw: Optional[Path | str]
) -> None:
    """Aggiunge un candidato directory normalizzato evitando duplicati case-insensitive."""
    raw_s = str(raw or "").strip()
    if not raw_s:
        return
    try:
        cand = Path(raw_s).expanduser().resolve()
    except OSError:
        cand = Path(raw_s)
    key = os.path.normcase(str(cand))
    if key not in seen:
        seen.add(key)
        out.append(cand)


def iter_hooks_temp_dir_candidates(
    primary_dir: Optional[Path | str] = None,
) -> Tuple[Path, ...]:
    """Restituisce in ordine deterministico le directory candidate per gli stati L0/hook."""
    out: List[Path] = []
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


def _strip_win32_device_prefix(raw: str) -> str:
    """Rimuove virgolette esterne e prefissi Win32 UNC/device da un percorso grezzo."""
    s = raw.strip().strip("\"'").strip()
    if s.startswith(("\\\\?\\UNC\\", "//?/UNC/")):
        return "\\\\" + s[8:]
    if s.startswith(("\\\\?\\", "//?/", "\\\\.\\", "//./")):
        return s[4:]
    return s


def _normalized_path_parts_low(path_or_str: Path | str) -> List[str]:
    """Restituisce i segmenti normalizzati in minuscolo di un percorso FS."""
    s = _strip_win32_device_prefix(str(path_or_str or ""))
    if not s:
        return []
    norm_s = os.path.normpath(s.replace("/", os.sep).replace("\\", os.sep))
    return [p.lower().rstrip(". ") for p in Path(norm_s).parts]


def _find_consecutive_pair(parts_low: Sequence[str], first: str, second: str) -> int:
    """Restituisce l'indice iniziale della coppia consecutiva (first, second) o -1."""
    limit = len(parts_low) - 1
    for idx in range(limit):
        if parts_low[idx] == first and parts_low[idx + 1] == second:
            return idx
    return -1


def is_nk_proget_online_path(path_or_str: Path | str) -> bool:
    """Verifica se il percorso ricade sotto il mirror read-only NK Proget/Online/."""
    parts = _normalized_path_parts_low(path_or_str)
    return _find_consecutive_pair(parts, "nk proget", "online") >= 0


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


def resolve_nk_proget_roots(anchor_root: Path | str) -> Tuple[Optional[Path], Optional[Path]]:
    """Risolve (locale_root, online_root) da NK_PROGET_ROOT o entro due livelli padre."""
    env_proget = _expand_env_strict("NK_PROGET_ROOT")
    if env_proget:
        base = Path(env_proget).resolve()
        return (base / "Locale").resolve(), (base / "Online").resolve()
    cur = Path(anchor_root).resolve()
    for anc in (cur, cur.parent, cur.parent.parent):
        cand = anc if anc.name == "NK Proget" else (anc / "NK Proget")
        if cand.is_dir():
            return (cand / "Locale").resolve(), (cand / "Online").resolve()
    return None, None


def _has_reparse_segment(raw_path: str) -> bool:
    """Rifiuta symlink, junction o reparse point su ogni segmento del percorso grezzo."""
    from _internal.nk_common.staging_manifest import is_reparse_entry

    raw_p = Path(raw_path)
    parts = raw_p.parts
    if not parts:
        return True
    cur = Path(parts[0]) if raw_p.is_absolute() else Path.cwd()
    anc_check = (cur,) if raw_p.is_absolute() else (cur, *cur.parents)
    if any(is_reparse_entry(a) for a in anc_check):
        return True
    for part in parts[1 if raw_p.is_absolute() else 0 :]:
        if part in ("", "."):
            continue
        cur = cur.parent if part == ".." else (cur / part)
        if is_reparse_entry(cur):
            return True
    norm_abs = Path(os.path.abspath(str(raw_p)))
    return any(is_reparse_entry(anc) for anc in (norm_abs, *norm_abs.parents))


def _extract_project_child(resolved_p: Path, base_root: Path) -> Optional[Path]:
    """Estrae la directory progetto immediata sotto base_root escludendo Online e reparse."""
    if _has_reparse_segment(str(base_root)) or not resolved_p.is_relative_to(base_root):
        return None
    rel = resolved_p.relative_to(base_root)
    if not rel.parts or rel.parts[0].lower() in (".", "..", ".staging"):
        return None
    cand = (base_root / rel.parts[0]).resolve(strict=False)
    if is_nk_proget_online_path(cand) or _has_reparse_segment(str(cand)):
        return None
    return cand


def _resolve_legacy_external_project_root(
    resolved_p: Path, anchor_root: Optional[Path | str]
) -> Optional[Path]:
    """Risolve un progetto sotto NK_External_Projects/<proj> senza reparse point."""
    if anchor_root is not None:
        anc_res = Path(anchor_root).resolve()
        for anc in (anc_res, anc_res.parent):
            base = (anc / "NK_External_Projects").resolve(strict=False)
            if (found := _extract_project_child(resolved_p, base)) is not None:
                return found
        return None
    parts_low = [p.lower().rstrip(". ") for p in resolved_p.parts]
    if "nk_external_projects" not in parts_low:
        return None
    idx = parts_low.index("nk_external_projects")
    if len(resolved_p.parts) <= idx + 1 or parts_low[idx + 1] in (".", "..", ".staging"):
        return None
    cand = Path(*resolved_p.parts[: idx + 2]).resolve(strict=False)
    return None if (is_nk_proget_online_path(cand) or _has_reparse_segment(str(cand))) else cand


def _is_online_root_match(resolved_p: Path, online_root: Optional[Path]) -> bool:
    if online_root is None:
        return False
    if _has_reparse_segment(str(online_root)):
        return True
    return resolved_p == online_root or resolved_p.is_relative_to(online_root)


def _resolve_proget_roots_for_path(
    norm_abs: Path, anchor_root: Optional[Path | str]
) -> Tuple[Optional[Path], Optional[Path]]:
    eff_anchor = anchor_root
    if eff_anchor is None:
        eff_anchor = next(
            (anc for anc in (norm_abs, *norm_abs.parents) if anc.name.lower() == "nk proget"),
            Path(resolve_workspace_root(__file__)),
        )
    return resolve_nk_proget_roots(eff_anchor)


def _is_invalid_external_raw(raw: str) -> bool:
    return (
        not raw
        or "\x00" in raw
        or bool(_UNEXPANDED_ENV_RE.search(raw))
        or is_nk_proget_online_path(raw)
        or _has_reparse_segment(raw)
    )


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
