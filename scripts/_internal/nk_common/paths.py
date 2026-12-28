# -*- coding: utf-8 -*-
# [ROLE]: Deterministic resolution of workspace, scripts, staging lanes, NK Proget, and UTF-8 stdio.
"""Risoluzione deterministica di scripts/, workspace root, NK Proget, UTF-8 e lane paths."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import (
    LANE_CONTAINER_DIRNAME,
    LANE_REGISTRY_FILENAME,
    is_lane_container_entry,
    is_reparse_entry,
)

_NK_PROGET_ONLINE_CMD_RE = re.compile(
    r"(?:^|[\s\"'=/\\(])nk\s+proget[/\\]+online(?:$|[\s\"'/\\,;)\]])", re.IGNORECASE
)
_NK_PROGET_LOCALE_CMD_RE = re.compile(
    r"(?:^|[\s\"'=/\\(])(?:nk\s+proget[/\\]+locale|nk\s+progetti)(?:$|[\s\"'/\\,;)\]])",
    re.IGNORECASE,
)
_EXTERNAL_PROJECTS_CMD_RE = re.compile(
    r"(?:^|[\s\"'=/\\(])(?:nk_external_projects|nk\s+proget[/\\]+locale|nk\s+progetti)"
    r"(?:$|[\s\"'/\\,;)\]])",
    re.IGNORECASE,
)
_NK_PROGET_SLICE_RE = re.compile(r"nk\s+proget[/\\][^\"';|&\n\r,)]+", re.IGNORECASE)
_UNEXPANDED_ENV_RE = re.compile(r"%[^%\s/\\]+%")
_ORIG_MAP: dict[str, Any] = {}

LANE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_WIN32_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
RESERVED_LANE_IDS = frozenset(
    {"lanes", "legacy", "active", "default", "index", "all"} | _WIN32_DEVICE_NAMES
)
_CID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


def _paths_attr(name: str, local_val: Any) -> Any:
    """Risolve dinamicamente un simbolo eventualmente patchato su nk_common.paths."""
    orig = _ORIG_MAP.get(name)
    if orig is not None and local_val is not orig:
        return local_val
    mod = sys.modules.get(__name__)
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


def _append_unique_dir_cand(out: List[Path], seen: set[str], raw: Optional[Path | str]) -> None:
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
    s = _paths_attr("_strip_win32_device_prefix", _strip_win32_device_prefix)(
        str(path_or_str or "")
    )
    if not s:
        return []
    norm_s = os.path.normpath(s.replace("/", os.sep).replace("\\", os.sep))
    return [p.lower().rstrip(". ") for p in Path(norm_s).parts]


def _find_consecutive_pair(parts_low: Sequence[str], first: str, second: str) -> int:
    """Restituisce l'indice iniziale della coppia consecutiva (first, second) o -1."""
    for idx in range(len(parts_low) - 1):
        if parts_low[idx] == first and parts_low[idx + 1] == second:
            return idx
    return -1


def is_nk_proget_online_path(path_or_str: Path | str) -> bool:
    """Verifica se il percorso ricade sotto il mirror read-only NK Proget/Online/."""
    parts = _paths_attr("_normalized_path_parts_low", _normalized_path_parts_low)(path_or_str)
    return (
        _paths_attr("_find_consecutive_pair", _find_consecutive_pair)(parts, "nk proget", "online")
        >= 0
    )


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
        for proj_cand in (
            anc if anc.name == "NK Progetti" else (anc / "projects" / "NK Progetti"),
            anc / "NK Progetti",
        ):
            if proj_cand.is_dir():
                return proj_cand.resolve(), None
    return None, None


def _has_reparse_segment(raw_path: str) -> bool:
    """Rifiuta symlink, junction o reparse point su ogni segmento del percorso grezzo."""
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
    return None if (onl_fn(cand) or rep_fn(str(cand))) else cand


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


_ORIG_MAP.update(
    {
        "resolve_workspace_root": resolve_workspace_root,
        "_expand_env_strict": _expand_env_strict,
        "_strip_win32_device_prefix": _strip_win32_device_prefix,
        "_normalized_path_parts_low": _normalized_path_parts_low,
        "_find_consecutive_pair": _find_consecutive_pair,
        "is_nk_proget_online_path": is_nk_proget_online_path,
        "resolve_nk_proget_roots": resolve_nk_proget_roots,
        "_has_reparse_segment": _has_reparse_segment,
        "_extract_project_child": _extract_project_child,
    }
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
    for stream in (
        (sys.stdout, sys.stderr, sys.stdin) if include_stdin else (sys.stdout, sys.stderr)
    ):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError, RuntimeError):
                pass


def normalize_rel_path(raw: str) -> str:
    """Normalizza un percorso relativo rimuovendo spazi, virgolette, ./ e / iniziali."""
    norm = str(raw or "").strip().strip("\"'").strip().replace("\\", "/")
    while norm.startswith(("./", "/")):
        norm = norm[2:] if norm.startswith("./") else norm.lstrip("/")
    return norm


def paths_overlap(path_a: str, path_b: str) -> bool:
    """True se due percorsi relativi si sovrappongono lungo un confine di segmento (SSOT)."""
    a = str(path_a or "").strip().replace("\\", "/").rstrip("/").casefold()
    b = str(path_b or "").strip().replace("\\", "/").rstrip("/").casefold()
    return a == b or (bool(a and b) and (a.startswith(b + "/") or b.startswith(a + "/")))


def strip_rel_dot_prefix(raw: str) -> str:
    """
    Rimuove prefissi ./ e / iniziali preservando directory dotfile (.agents/, .github/, .staging/).
    """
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
    """
    Normalizza un percorso relativo POSIX rimuovendo ./, / iniziali ed opzionalmente prefissi/case.
    """
    clean = strip_rel_dot_prefix(raw)
    for pref in strip_prefixes:
        if pref and clean.startswith(pref):
            clean = clean[len(pref) :].lstrip("/")
    if strip_trailing:
        clean = clean.strip("/")
    if casefold:
        return clean.casefold()
    return clean.lower() if (lower_nt and os.name == "nt") else clean


def get_hooks_temp_dir_common(create: bool = True) -> Path:
    """Restituisce la directory temporanea per gli hook espandendo
    NK_HOOKS_TEMP_DIR in fail-closed.
    """
    env_dir = _expand_env_strict("NK_HOOKS_TEMP_DIR")
    hooks_dir = Path(env_dir) if env_dir else (Path(tempfile.gettempdir()) / "nk_hooks")
    if create:
        hooks_dir.mkdir(parents=True, exist_ok=True)
    return hooks_dir


def iter_hooks_temp_dir_candidates(primary_dir: Optional[Path | str] = None) -> Tuple[Path, ...]:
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
    """Verifica se il percorso ricade sotto NK Proget/Locale/ o NK Progetti/ (mai Online/)."""
    parts = _normalized_path_parts_low(path_or_str)
    if _find_consecutive_pair(parts, "nk proget", "online") >= 0:
        return False
    return _find_consecutive_pair(parts, "nk proget", "locale") >= 0 or "nk progetti" in parts


def is_external_projects_staging_path(path_or_str: Path | str) -> bool:
    """Verifica se il path appartiene a .staging/ di un progetto in Locale, NK Progetti o
    NK_External_Projects.
    """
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
    if "nk progetti" in parts:
        idx = parts.index("nk progetti")
        return (
            len(parts) > idx + 2 and parts[idx + 1] != ".staging" and parts[idx + 2] == ".staging"
        )
    if "nk_external_projects" in parts:
        idx = parts.index("nk_external_projects")
        return (
            len(parts) > idx + 2 and parts[idx + 1] != ".staging" and parts[idx + 2] == ".staging"
        )
    return False


def cmd_mentions_nk_proget_online(text: str) -> bool:
    """Rileva riferimenti testuali o CLI verso NK Proget/Online, normalizzando ./ e ../."""
    norm = str(text or "").replace("\\", "/")
    return bool(_NK_PROGET_ONLINE_CMD_RE.search(norm)) or any(
        is_nk_proget_online_path(m.group(0)) for m in _NK_PROGET_SLICE_RE.finditer(norm)
    )


def cmd_mentions_nk_proget_locale(text: str) -> bool:
    """Rileva riferimenti testuali o CLI verso NK Proget/Locale."""
    return bool(_NK_PROGET_LOCALE_CMD_RE.search(str(text or "").replace("\\", "/")))


def cmd_mentions_external_project(text: str) -> bool:
    """Rileva riferimenti testuali o CLI verso NK_External_Projects/ o NK Proget/Locale/."""
    return bool(_EXTERNAL_PROJECTS_CMD_RE.search(str(text or "").replace("\\", "/")))


def resolve_external_project_root(
    path: Path | str, *, anchor_root: Optional[Path | str] = None
) -> Optional[Path]:
    """Risolve la root del progetto esterno sotto NK Proget/Locale o NK_External_Projects in
    fail-closed.
    """
    raw = _strip_win32_device_prefix(str(path or ""))
    if _is_invalid_external_raw(raw):
        return None
    norm_abs = Path(
        os.path.abspath(os.path.normpath(raw.replace("/", os.sep).replace("\\", os.sep)))
    )
    resolved_p = norm_abs.resolve(strict=False)
    if is_nk_proget_online_path(norm_abs) or is_nk_proget_online_path(resolved_p):
        return None
    locale_root, online_root = _resolve_proget_roots_for_path(norm_abs, anchor_root)
    if _is_online_root_match(resolved_p, online_root):
        return None
    if (
        locale_root is not None
        and (found := _extract_project_child(resolved_p, locale_root)) is not None
    ):
        return found
    return _resolve_legacy_external_project_root(resolved_p, anchor_root)


def validate_lane_id(raw: Optional[str]) -> str:
    """Valida e normalizza un lane_id rifiutando nomi riservati e device Win32."""
    if not isinstance(raw, str):
        raise ValueError(f"lane_id non valido: atteso str, ricevuto {type(raw).__name__}")
    clean = raw.strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean or "\x00" in clean:
        raise ValueError(f"lane_id non valido: {raw!r}")
    low = clean.lower()
    if not LANE_ID_RE.fullmatch(low) or low in RESERVED_LANE_IDS:
        raise ValueError(f"lane_id non conforme o riservato: {raw!r}")
    return low


def extract_lane_plan_id_from_rel_parts(rel_parts: Sequence[str]) -> Optional[str]:
    """Restituisce il lane_id se rel_parts punta a nk_genome/plans/<lane_id>.md valido."""
    if len(rel_parts) != 3:
        return None
    p0, p1, p2 = str(rel_parts[0]).lower(), str(rel_parts[1]).lower(), str(rel_parts[2])
    if p0 != "nk_genome" or p1 != "plans" or not p2.lower().endswith(".md"):
        return None
    try:
        return validate_lane_id(Path(p2).stem)
    except ValueError:
        return None


def is_valid_lane_plan_rel_parts(rel_parts: Sequence[str]) -> bool:
    """True se rel_parts indica un piano di lane nk_genome/plans/<lane_id>.md valido."""
    return extract_lane_plan_id_from_rel_parts(rel_parts) is not None


def strip_staging_rel_parts(parts: Sequence[str]) -> Tuple[int, Tuple[str, ...], Optional[str]]:
    """Estrae (idx_staging, rel_parts_puliti, lane_id_opzionale) da un percorso scomposto."""
    for idx, part in enumerate(parts):
        if str(part).lower() == ".staging":
            tail = tuple(str(p) for p in parts[idx + 1 :])
            if len(tail) >= 2 and tail[0].lower() == LANE_CONTAINER_DIRNAME:
                return idx, tail[2:], tail[1]
            return idx, tail, None
    return -1, tuple(str(p) for p in parts), None


def extract_lane_id_from_path(path: Union[str, Path]) -> Optional[str]:
    """Restituisce il lane_id se path risiede sotto .staging/lanes/<id>/..., altrimenti None."""
    try:
        parts = Path(path).parts
    except (TypeError, ValueError):
        return None
    idx, _rel, raw_lane = strip_staging_rel_parts(parts)
    return (raw_lane.strip() or None) if (idx >= 0 and raw_lane is not None) else None


def assert_safe_staging_ancestors(legacy_stg: Path, target_stg: Path, *, uses_lane: bool) -> None:
    """Rifiuta symlink, junction o reparse point sulla gerarchia di staging."""
    if is_reparse_entry(legacy_stg):
        raise OSError(f"Reparse point vietato su .staging: {legacy_stg}")
    if uses_lane and is_reparse_entry(lanes_dir := legacy_stg / LANE_CONTAINER_DIRNAME):
        raise OSError(f"Reparse point vietato su .staging/lanes: {lanes_dir}")
    if target_stg != legacy_stg and is_reparse_entry(target_stg):
        raise OSError(f"Reparse point vietato sulla directory lane: {target_stg}")


def _has_reparse_in_chain(root_dir: Path, target_dir: Path) -> bool:
    """True se target_dir o un antenato fino a root_dir contiene un reparse point."""
    cur = target_dir
    while True:
        if is_reparse_entry(cur):
            return True
        if cur == root_dir or cur.parent == cur:
            break
        cur = cur.parent
    return False


def _resolve_explicit_staging_candidate(
    root: Path, raw_legacy: Path, staging_dir: Union[str, Path]
) -> Tuple[Path, Optional[str]]:
    raw_stg = Path(staging_dir)
    lex_stg = Path(os.path.normpath(str(raw_stg if raw_stg.is_absolute() else (root / raw_stg))))
    if (
        is_reparse_entry(raw_legacy)
        or is_reparse_entry(lex_stg)
        or is_reparse_entry(lex_stg.parent)
    ):
        raise OSError(f"Reparse point vietato su staging_dir: {lex_stg}")
    if lex_stg.is_relative_to(root) and _has_reparse_in_chain(root, lex_stg):
        raise OSError(f"Reparse point vietato nella gerarchia staging_dir: {lex_stg}")
    raw_lanes = raw_legacy / LANE_CONTAINER_DIRNAME
    if is_reparse_entry(raw_lanes):
        raise OSError(f"Reparse point vietato su .staging/lanes: {raw_lanes}")
    stg_res, lanes_root = lex_stg.resolve(), raw_lanes.resolve()
    if stg_res == lanes_root:
        raise ValueError("Directory contenitore .staging/lanes non utilizzabile direttamente.")
    if stg_res.is_relative_to(lanes_root):
        rel = stg_res.relative_to(lanes_root)
        if len(rel.parts) != 1:
            raise ValueError(f"Percorso lane non valido in staging_dir: {stg_res}")
        return stg_res, validate_lane_id(rel.parts[0])
    return stg_res, None


def resolve_staging_dir(
    repo_root: Union[str, Path],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Union[str, Path]] = None,
) -> Tuple[Path, Optional[str]]:
    """Risolve (resolved_staging_dir, normalized_lane_id) rifiutando conflitti e reparse."""
    root = Path(repo_root).resolve()
    raw_legacy = root / ".staging"
    if is_reparse_entry(raw_legacy):
        raise OSError(f"Reparse point vietato su .staging: {raw_legacy}")
    norm_lane = validate_lane_id(lane_id) if lane_id is not None else None
    has_stg_arg = staging_dir is not None and bool(str(staging_dir).strip())
    if has_stg_arg:
        stg_res, detected_lane = _resolve_explicit_staging_candidate(root, raw_legacy, staging_dir)  # type: ignore[arg-type]
        legacy_stg = raw_legacy.resolve()
        if norm_lane is not None:
            raw_lane_dir = raw_legacy / LANE_CONTAINER_DIRNAME / norm_lane
            assert_safe_staging_ancestors(raw_legacy, raw_lane_dir, uses_lane=True)
            if stg_res != raw_lane_dir.resolve():
                raise ValueError(
                    f"Conflitto tra --lane-id ({norm_lane!r}) e --staging-dir ({stg_res})"
                )
        else:
            norm_lane = detected_lane
        target_stg = stg_res
    elif norm_lane is not None:
        raw_lane_dir = raw_legacy / LANE_CONTAINER_DIRNAME / norm_lane
        assert_safe_staging_ancestors(raw_legacy, raw_lane_dir, uses_lane=True)
        legacy_stg, target_stg = raw_legacy.resolve(), raw_lane_dir.resolve()
    else:
        legacy_stg = target_stg = raw_legacy.resolve()
    assert_safe_staging_ancestors(legacy_stg, target_stg, uses_lane=(norm_lane is not None))
    return target_stg, norm_lane


def is_skipped_lane_root_entry(base_dir: Path, rel_parts: Sequence[str]) -> bool:
    """True se rel_parts punta a lanes/ sotto .staging/ root."""
    return base_dir.name == ".staging" and bool(rel_parts) and is_lane_container_entry(rel_parts)


def is_valid_lane_subpath_no_reparse(cand_res: Path, staging_root: Path) -> bool:
    """Valida path dentro .staging/ rifiutando lanes/registry.json, bare lanes/ e reparse."""
    if is_reparse_entry(staging_root):
        return False
    if cand_res == staging_root:
        return True
    try:
        rel_parts = cand_res.relative_to(staging_root).parts
    except ValueError:
        return False
    if rel_parts and rel_parts[0].lower() == LANE_CONTAINER_DIRNAME:
        if len(rel_parts) < 3 or rel_parts[1].lower() == LANE_REGISTRY_FILENAME:
            return False
        try:
            validate_lane_id(rel_parts[1])
        except ValueError:
            return False
    return not _has_reparse_in_chain(staging_root, cand_res)


def is_unsafe_lane_staged_token(tok: str) -> bool:
    """Rileva token .staging/lanes/ malformati, registry.json o senza file figlio."""
    norm = str(tok or "").strip().strip("\"'").replace("\\", "/").lower()
    if ".staging/" not in norm:
        return False
    parts = [p for p in norm.split(".staging/", 1)[1].strip("/").split("/") if p]
    if not parts or parts[0] != LANE_CONTAINER_DIRNAME:
        return False
    if len(parts) < 3 or parts[1] == LANE_REGISTRY_FILENAME:
        return True
    try:
        validate_lane_id(parts[1])
    except ValueError:
        return True
    return False


def is_valid_owner_cid(cid: Optional[str]) -> bool:
    """Valida un conversation_id escludendo sentinelle default, default_* e auto (SEC-F1)."""
    if not isinstance(cid, str):
        return False
    clean = cid.strip()
    if not (1 <= len(clean) <= 64) or any(ch not in _CID_CHARS for ch in clean):
        return False
    low = clean.lower()
    return low not in ("auto", "default") and not low.startswith("default_")


__all__ = [
    "LANE_ID_RE",
    "RESERVED_LANE_IDS",
    "assert_safe_staging_ancestors",
    "cmd_mentions_external_project",
    "cmd_mentions_nk_proget_locale",
    "cmd_mentions_nk_proget_online",
    "extract_lane_id_from_path",
    "extract_lane_plan_id_from_rel_parts",
    "get_hooks_temp_dir_common",
    "is_external_projects_staging_path",
    "is_lane_container_entry",
    "is_nk_proget_locale_path",
    "is_nk_proget_online_path",
    "is_skipped_lane_root_entry",
    "is_unsafe_lane_staged_token",
    "is_valid_lane_plan_rel_parts",
    "is_valid_lane_subpath_no_reparse",
    "is_valid_owner_cid",
    "iter_hooks_temp_dir_candidates",
    "normalize_rel_path",
    "normalize_rel_posix",
    "paths_overlap",
    "reconfigure_streams",
    "resolve_external_project_root",
    "resolve_nk_proget_roots",
    "resolve_scripts_dir",
    "resolve_staging_dir",
    "resolve_workspace_root",
    "strip_rel_dot_prefix",
    "strip_staging_rel_parts",
    "validate_lane_id",
]
