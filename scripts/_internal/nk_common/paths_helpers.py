# -*- coding: utf-8 -*-
"""Helper puri stdlib (-S safe) per risoluzione path NK Proget, reparse e workspace."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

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
_ORIG_MAP: dict[str, Any] = {}


def _paths_attr(name: str, local_val: Any) -> Any:
    """Risolve dinamicamente un simbolo eventualmente patchato su nk_common.paths."""
    orig = _ORIG_MAP.get(name)
    if orig is not None and local_val is not orig:
        return local_val
    mod = sys.modules.get(f"{__package__}.paths") if __package__ else None
    return getattr(mod, name, local_val) if mod is not None else local_val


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


def _expand_env_strict(var_name: str) -> str:
    """Espande una variabile ambiente fallendo se restano marker %VAR% non espansi."""
    raw_env = os.environ.get(var_name, "").strip()
    if not raw_env:
        return ""
    expanded = os.path.expandvars(raw_env)
    if _UNEXPANDED_ENV_RE.search(expanded):
        raise ValueError(f"Variabile ambiente non espansa in {var_name}: {expanded!r}")
    return expanded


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
    strip_fn = _paths_attr("_strip_win32_device_prefix", _strip_win32_device_prefix)
    s = strip_fn(str(path_or_str or ""))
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
    parts = _paths_attr("_normalized_path_parts_low", _normalized_path_parts_low)(path_or_str)
    return _paths_attr("_find_consecutive_pair", _find_consecutive_pair)(parts, "nk proget", "online") >= 0


def resolve_nk_proget_roots(anchor_root: Path | str) -> Tuple[Optional[Path], Optional[Path]]:
    """Risolve (locale_root, online_root) da NK_PROGET_ROOT o entro due livelli padre."""
    env_proget = _paths_attr("_expand_env_strict", _expand_env_strict)("NK_PROGET_ROOT")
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
    rep_fn = _paths_attr("_has_reparse_segment", _has_reparse_segment)
    onl_fn = _paths_attr("is_nk_proget_online_path", is_nk_proget_online_path)
    if rep_fn(str(base_root)) or not resolved_p.is_relative_to(base_root):
        return None
    rel = resolved_p.relative_to(base_root)
    if not rel.parts or rel.parts[0].lower() in (".", "..", ".staging"):
        return None
    cand = (base_root / rel.parts[0]).resolve(strict=False)
    if onl_fn(cand) or rep_fn(str(cand)):
        return None
    return cand


def _resolve_legacy_external_project_root(
    resolved_p: Path, anchor_root: Optional[Path | str]
) -> Optional[Path]:
    """Risolve un progetto sotto NK_External_Projects/<proj> senza reparse point."""
    ext_fn = _paths_attr("_extract_project_child", _extract_project_child)
    onl_fn = _paths_attr("is_nk_proget_online_path", is_nk_proget_online_path)
    rep_fn = _paths_attr("_has_reparse_segment", _has_reparse_segment)
    if anchor_root is not None:
        anc_res = Path(anchor_root).resolve()
        for anc in (anc_res, anc_res.parent):
            base = (anc / "NK_External_Projects").resolve(strict=False)
            if (found := ext_fn(resolved_p, base)) is not None:
                return found
        return None
    parts_low = [p.lower().rstrip(". ") for p in resolved_p.parts]
    if "nk_external_projects" not in parts_low:
        return None
    idx = parts_low.index("nk_external_projects")
    if len(resolved_p.parts) <= idx + 1 or parts_low[idx + 1] in (".", "..", ".staging"):
        return None
    cand = Path(*resolved_p.parts[: idx + 2]).resolve(strict=False)
    return None if (onl_fn(cand) or rep_fn(str(cand))) else cand


def _is_online_root_match(resolved_p: Path, online_root: Optional[Path]) -> bool:
    """True se il path risolto ricade sotto online_root o se online_root ha reparse."""
    if online_root is None:
        return False
    if _paths_attr("_has_reparse_segment", _has_reparse_segment)(str(online_root)):
        return True
    return resolved_p == online_root or resolved_p.is_relative_to(online_root)


def _resolve_proget_roots_for_path(
    norm_abs: Path, anchor_root: Optional[Path | str]
) -> Tuple[Optional[Path], Optional[Path]]:
    """Risolve le radici Locale/Online per un path assoluto normalizzato."""
    eff_anchor = anchor_root
    if eff_anchor is None:
        ws_fn = _paths_attr("resolve_workspace_root", resolve_workspace_root)
        eff_anchor = next(
            (anc for anc in (norm_abs, *norm_abs.parents) if anc.name.lower() == "nk proget"),
            Path(ws_fn(__file__)),
        )
    return _paths_attr("resolve_nk_proget_roots", resolve_nk_proget_roots)(eff_anchor)


def _is_invalid_external_raw(raw: str) -> bool:
    """True se il path grezzo viola i controlli fail-closed su env, Online o reparse."""
    onl_fn = _paths_attr("is_nk_proget_online_path", is_nk_proget_online_path)
    rep_fn = _paths_attr("_has_reparse_segment", _has_reparse_segment)
    return (
        not raw
        or "\x00" in raw
        or bool(_UNEXPANDED_ENV_RE.search(raw))
        or onl_fn(raw)
        or rep_fn(raw)
    )


_ORIG_MAP.update({
    "resolve_workspace_root": resolve_workspace_root,
    "_expand_env_strict": _expand_env_strict,
    "_strip_win32_device_prefix": _strip_win32_device_prefix,
    "_normalized_path_parts_low": _normalized_path_parts_low,
    "_find_consecutive_pair": _find_consecutive_pair,
    "is_nk_proget_online_path": is_nk_proget_online_path,
    "resolve_nk_proget_roots": resolve_nk_proget_roots,
    "_has_reparse_segment": _has_reparse_segment,
    "_extract_project_child": _extract_project_child,
})
