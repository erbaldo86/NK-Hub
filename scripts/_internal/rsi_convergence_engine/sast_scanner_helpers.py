# -*- coding: utf-8 -*-
"""Helper per audit riferimenti Markdown e raccolta overlay file in sast_scanner."""

from __future__ import annotations

import posixpath, re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from _internal.nk_common.constants import HALLUCINATED_SCRIPT_DENYLIST
from _internal.nk_common.lane_paths import is_lane_container_entry, strip_staging_rel_parts
from _internal.rsi_convergence_engine.constants import (
    EXCLUDED_SCAN_DIRS, _is_excluded_rel_path, _workspace_root, load_staging_deleted_set_impl,
    normalize_rel_for_root, resolve_effective_staging,
)
from _internal.rsi_convergence_engine.report_sanitizers import audit_sast_report_payload

_MD_LINK_RE = re.compile(r"\]\(([^\)\r\n]+)\)")
_MD_SCRIPT_RE = re.compile(r"scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)")
_MD_NEGATION_RE = re.compile(
    r"\b(?:inesistent\w*|allucinat\w*|non\s+esist\w*|denylist\w*|vietat\w*|proibit\w*|rimoss\w*|mai\s+usar\w*)\b", re.IGNORECASE,
)
_SKIP_LINK_PREFIXES = ("http://", "https://", "file://", "#", "conversation://", "mailto:")
_SPECIAL_LINK_CHARS = frozenset("*?{}^$[]\\<>")


def _strip_fenced_code(text: str) -> str:
    """Rimuove i blocchi di codice recintati per evitare falsi positivi sui link."""
    out_lines: List[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out_lines.append("")
            continue
        out_lines.append("" if in_fence else line)
    return "\n".join(out_lines)


def _is_valid_md_link_target(
    link_path: str, resolved_md: Path, resolved_root: Path, logical_dir: str,
    resolve_candidate_fn: Callable[[Path, str], Path], del_set: Set[str],
) -> bool:
    norm_link = link_path.replace("\\", "/")
    cand_rel = posixpath.normpath(f"{logical_dir}/{norm_link}") if logical_dir else posixpath.normpath(norm_link)
    cand_rel = normalize_rel_for_root(resolved_root, cand_rel)
    if (resolved_md.parent / link_path).exists() and (cand_rel.startswith("..") or cand_rel not in del_set):
        return True
    if not cand_rel.startswith("..") and cand_rel not in del_set and resolve_candidate_fn(resolved_root, cand_rel).exists():
        return True
    root_rel = normalize_rel_for_root(resolved_root, norm_link)
    return bool(root_rel) and root_rel not in del_set and resolve_candidate_fn(resolved_root, root_rel).exists()


def _check_markdown_links(
    prose_only: str, resolved_md: Path, resolved_root: Path, logical_rel: str,
    logical_dir: str, resolve_candidate_fn: Callable[[Path, str], Path], del_set: Set[str],
) -> List[str]:
    """Verifica tutti i link relativi presenti nel documento Markdown."""
    broken: List[str] = []
    for match in _MD_LINK_RE.finditer(prose_only):
        raw_inner = match.group(1).strip()
        if not raw_inner or raw_inner.startswith(_SKIP_LINK_PREFIXES):
            continue
        link_raw = re.split(r'\s+["\']', raw_inner, maxsplit=1)[0].strip()
        link_path = link_raw.split("#", 1)[0].strip().strip("<>")
        if not link_path or any(ch in _SPECIAL_LINK_CHARS for ch in link_path):
            continue
        if not _is_valid_md_link_target(link_path, resolved_md, resolved_root, logical_dir, resolve_candidate_fn, del_set):
            broken.append(f"{logical_rel} -> {raw_inner}")
    return broken


def _check_markdown_scripts(
    content: str, resolved_root: Path, logical_rel: str,
    resolve_candidate_fn: Callable[[Path, str], Path], del_set: Set[str],
) -> List[str]:
    """Verifica gli script referenziati e i nomi vietati in un documento Markdown."""
    phantom, seen = [], set()
    hub_root = _workspace_root() if callable(_workspace_root) else _workspace_root
    for line in content.splitlines():
        if _MD_NEGATION_RE.search(line):
            continue
        for m_sc in _MD_SCRIPT_RE.finditer(line):
            rel_sc = f"scripts/{m_sc.group(1).replace(chr(92), '/')}"
            if rel_sc in seen:
                continue
            is_hub_ref = line[: m_sc.start()].lower().endswith(("nk_hub/", "nk_hub\\"))
            is_missing = (not (hub_root / rel_sc).exists() and not (hub_root / ".staging" / rel_sc).exists()) if is_hub_ref else (rel_sc in del_set or not resolve_candidate_fn(resolved_root, rel_sc).exists())
            if is_missing:
                seen.add(rel_sc)
                phantom.append(f"{logical_rel}: script mancante '{rel_sc}'")
        for h_sc in HALLUCINATED_SCRIPT_DENYLIST:
            if h_sc not in seen and re.search(rf"\b{re.escape(h_sc)}\b", line, re.IGNORECASE):
                seen.add(h_sc)
                phantom.append(f"{logical_rel}: script vietato '{h_sc}'")
    return phantom


def _normalize_deleted_rel_set(items: Any) -> Set[str]:
    return {re.sub(r"^(?:\./)+", "", str(item).strip().replace("\\", "/")).lstrip("/") for item in (items or ()) if str(item).strip()}


def audit_markdown_doc_references(
    md_file: Path, content: str, root: Path, resolve_candidate_fn: Callable[[Path, str], Path],
    deleted_rel: Optional[Set[str]] = None, check_scripts: bool = True,
) -> Tuple[List[str], List[str]]:
    """Verifica link relativi rotti e script mancanti o vietati nei documenti attivi."""
    del_set = _normalize_deleted_rel_set(deleted_rel)
    resolved_root, resolved_md = Path(root).resolve(), Path(md_file).resolve()
    try:
        rel_md = resolved_md.relative_to(resolved_root).as_posix()
    except ValueError:
        rel_md = resolved_md.name
    stg_idx, rel_after, _lane = strip_staging_rel_parts(Path(rel_md).parts)
    logical_rel = "/".join(rel_after) if stg_idx == 0 else rel_md
    logical_dir = posixpath.dirname(logical_rel)
    broken_links = _check_markdown_links(_strip_fenced_code(content), resolved_md, resolved_root, logical_rel, logical_dir, resolve_candidate_fn, del_set)
    phantom_scripts = _check_markdown_scripts(content, resolved_root, logical_rel, resolve_candidate_fn, del_set) if check_scripts else []
    return broken_links, phantom_scripts


def _should_skip_overlay_prod(p: Path, root: Path, is_hub_root: bool, idx: int, staging_excluded: Set[str]) -> bool:
    rel_parts = p.relative_to(root).parts
    if ".staging" in rel_parts:
        return True
    if is_hub_root and idx > 0:
        return _is_excluded_rel_path(p, root)
    return (not is_hub_root) and any(part in staging_excluded for part in rel_parts)


def _collect_prod_overlay_files(root: Path, deleted_rel: Set[str], staging_excluded: Set[str], overlay_map: Dict[str, Path]) -> None:
    is_hub_root = root.resolve() == _workspace_root.resolve()
    sub_dirs = [root / s for s in ("scripts", "tests", ".agents", "nk_genome", "nk_tracking") if (root / s).is_dir()]
    base_dirs = ([root] + sub_dirs) if is_hub_root else [root]
    for idx, base in enumerate(base_dirs):
        iterator = base.iterdir() if (is_hub_root and idx == 0) else base.rglob("*")
        for p in iterator:
            if not p.is_file() or p.suffix not in (".py", ".md", ".json"):
                continue
            if _should_skip_overlay_prod(p, root, is_hub_root, idx, staging_excluded):
                continue
            rel_k = p.relative_to(root).as_posix()
            if rel_k not in deleted_rel:
                overlay_map[rel_k] = p


def _collect_stg_overlay_entries(stg_root: Path, staging_excluded: Set[str], overlay_map: Dict[str, Path], exclude_lanes: Optional[bool] = None) -> None:
    """Raccoglie i file .py/.md/.json da staging_dir o lane escludendo lanes/ in legacy."""
    if not stg_root.is_dir():
        return
    is_base_stg = (stg_root.name == ".staging") if exclude_lanes is None else bool(exclude_lanes)
    for p in stg_root.rglob("*"):
        if not p.is_file() or p.suffix not in (".py", ".md", ".json"):
            continue
        rel_parts = p.relative_to(stg_root).parts
        if (is_base_stg and rel_parts and is_lane_container_entry(rel_parts)) or any(part in staging_excluded for part in rel_parts):
            continue
        overlay_map[p.relative_to(stg_root).as_posix()] = p


def _collect_overlay_scan_files(root: Path, deleted_rel: Set[str], lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> List[Path]:
    """Raccoglie i file .py, .md e .json attivi in overlay .staging/ > produzione."""
    staging_excluded, overlay_map = EXCLUDED_SCAN_DIRS - {".staging"}, {}
    _collect_prod_overlay_files(root, deleted_rel, staging_excluded, overlay_map)
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    _collect_stg_overlay_entries(stg_root, staging_excluded, overlay_map, exclude_lanes=(lane_id is None and staging_dir is None and stg_root.name == ".staging"))
    return sorted({p.resolve() for p in overlay_map.values()})


def _audit_external_sast_report(sast_report: Optional[Path | str]) -> Tuple[int, List[str]]:
    if sast_report is None:
        return 0, []
    rep_chk = audit_sast_report_payload(sast_report)
    sast_count = int(rep_chk.get("sast_critical", 0)) + int(rep_chk.get("sast_taint", 0))
    return (max(1, sast_count), list(rep_chk.get("violations", []))) if not rep_chk.get("passed", False) else (sast_count, [])


def _collect_deleted_and_overlay_files(engine: Any, root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> List[Path]:
    raw_del = load_staging_deleted_set_impl(root, lane_id=lane_id, staging_dir=staging_dir) if (lane_id is not None or staging_dir is not None) else engine._load_staging_deleted_set(root)
    return _collect_overlay_scan_files(root, _normalize_deleted_rel_set(raw_del), lane_id=lane_id, staging_dir=staging_dir)
