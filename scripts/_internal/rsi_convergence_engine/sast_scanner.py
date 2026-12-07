# -*- coding: utf-8 -*-
"""Scansione SAST/Mojibake/JSON in Overlay, grounding report TAS e verifica flag CLI CoVe."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.lane_paths import is_lane_container_entry, resolve_staging_dir, strip_staging_rel_parts  # noqa: F401
from _internal.rsi_convergence_engine.constants import (
    _collect_overlay_md_files, _get_cached_file_and_ast, get_ast_guard_validator,
    get_report_grounding_validator,
    load_staging_deleted_set_impl,  # noqa: F401
    normalize_rel_for_root,  # noqa: F401
    resolve_effective_staging,  # noqa: F401
)
from _internal.rsi_convergence_engine.lane_audit_helpers import build_lane_optional_kwargs, resolve_audit_staging_dir
from _internal.rsi_convergence_engine.report_sanitizers import audit_sast_report_payload  # noqa: F401
from _internal.rsi_convergence_engine.sast_scanner_helpers import (
    _MD_LINK_RE,  # noqa: F401
    _MD_NEGATION_RE,  # noqa: F401
    _MD_SCRIPT_RE,  # noqa: F401
    _SKIP_LINK_PREFIXES,  # noqa: F401
    _SPECIAL_LINK_CHARS,  # noqa: F401
    _audit_external_sast_report,  # noqa: F401
    _check_markdown_links,  # noqa: F401
    _check_markdown_scripts,  # noqa: F401
    _collect_deleted_and_overlay_files,
    _collect_overlay_scan_files,  # noqa: F401
    _collect_prod_overlay_files,  # noqa: F401
    _collect_stg_overlay_entries,  # noqa: F401
    _is_valid_md_link_target,  # noqa: F401
    _normalize_deleted_rel_set,  # noqa: F401
    _should_skip_overlay_prod,  # noqa: F401
    _strip_fenced_code,  # noqa: F401
    audit_markdown_doc_references,  # noqa: F401
)

_IGNORED_CLI_FLAGS = frozenset({"--porcelain", "--tb=short", "--version"})


def scan_sast_and_mojibake_impl(
    engine: Any, root: Path, sast_report: Optional[Path | str] = None,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona .staging/ e produzione (codice, JSON e doc) per SAST, syntax e U+FFFD."""
    sast_count, sast_issues = _audit_external_sast_report(sast_report)
    mojibake_files, invalid_json_files, agv_cls, agv_checked = [], [], None, False
    unique_files = _collect_deleted_and_overlay_files(engine, root, lane_id, staging_dir)
    for fpath in unique_files:
        try:
            rel_label = fpath.relative_to(root.resolve()).as_posix()
        except ValueError:
            rel_label = fpath.name
        suffix_low = fpath.suffix.lower()
        try:
            text, _cached_ast = _get_cached_file_and_ast(fpath)
        except OSError as exc:
            if suffix_low == ".py":
                sast_count += 1
                sast_issues.append(f"{rel_label}: errore lettura file ({exc})")
            else:
                invalid_json_files.append(f"{rel_label}: errore lettura file ({exc})")
            continue
        if "\ufffd" in text:
            mojibake_files.append(rel_label)
        if suffix_low == ".json":
            try:
                json.loads(text)
            except (json.JSONDecodeError, ValueError) as exc:
                invalid_json_files.append(f"{rel_label}: {exc}")
        elif suffix_low == ".py":
            if not agv_checked:
                agv_cls = get_ast_guard_validator()
                agv_checked = True
            if agv_cls is None:
                sast_count += 1
                sast_issues.append(f"{rel_label}: ASTGuardValidator non disponibile (fail-closed)")
                continue
            try:
                v_list = agv_cls.check_sast_constructs(text, target_file=fpath.as_posix())
            except TypeError:
                v_list = agv_cls.check_sast_constructs(text)
            if v_list:
                sast_count += len(v_list)
                sast_issues.extend(f"{rel_label}: {v.message}" for v in v_list[:3])
    return {
        "passed": sast_count == 0 and not mojibake_files and not invalid_json_files,
        "sast_critical": sast_count, "sast_issues": sast_issues,
        "mojibake_count": len(mojibake_files), "mojibake_files": mojibake_files,
        "invalid_json_count": len(invalid_json_files), "invalid_json_files": invalid_json_files,
        "scanned_files": unique_files,
    }


def audit_tas_reports_impl(
    engine: Any, root: Path, verified_files: List[Path], violations: List[str], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Verifica Grounding dei report TAS (tas_certification_report*.md)."""
    hallucinated_refs_count, tas_grounding_reports = 0, []
    verify_report_grounding = get_report_grounding_validator()
    if verify_report_grounding is None:
        violations.append("verify_report_grounding non disponibile (fail-closed)")
        return 1, {"passed": False, "reports_checked": 0, "hallucinated_refs": 1, "details": [], "error": "report_grounding_validator_unavailable"}
    tas_deleted = engine._load_staging_deleted_set(root, **build_lane_optional_kwargs(engine._load_staging_deleted_set, {}, lane_id=lane_id, staging_dir=staging_dir))
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    tas_map: Dict[str, Path] = {}
    for is_stg, rep_dir in ((False, root / "nk_tracking" / "reports_and_briefs"), (True, stg_dir / "nk_tracking" / "reports_and_briefs")):
        if not rep_dir.is_dir():
            continue
        for t_pat in ("tas_certification_report*.md", "TAS_Report_*.md"):
            for rep_p in sorted(rep_dir.glob(t_pat)):
                if rep_p.is_file() and (is_stg or rep_p.relative_to(root).as_posix() not in tas_deleted):
                    tas_map[rep_p.name] = rep_p
    gr_kw = build_lane_optional_kwargs(verify_report_grounding, {}, lane_id=lane_id)
    for rep_name, rep_path in sorted(tas_map.items()):
        verified_files.append(rep_path)
        g_res = verify_report_grounding(rep_path, **gr_kw)
        tas_grounding_reports.append(g_res)
        h_list = g_res.get("hallucinated_scripts", [])
        if h_list:
            hallucinated_refs_count += len(h_list)
            violations.append(f"{rep_name}: script allucinati rilevati da verify_report_grounding: {h_list}")
    return hallucinated_refs_count, {"passed": hallucinated_refs_count == 0, "reports_checked": len(tas_grounding_reports), "hallucinated_refs": hallucinated_refs_count, "details": tas_grounding_reports}


def _collect_ast_cli_flags(tree: ast.AST) -> Set[str]:
    found: Set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        val = node.value.strip()
        if not val.startswith("--") or "*" in val or val in _IGNORED_CLI_FLAGS:
            continue
        flag_token = val.split("=", 1)[0]
        if flag_token not in _IGNORED_CLI_FLAGS and re.match(r"^--[a-zA-Z0-9][a-zA-Z0-9_-]*$", flag_token):
            found.add(flag_token)
    return found


def _merge_subpkg_py_dir(sub_map: Dict[str, Path], sub_dir: Path) -> None:
    if sub_dir.is_dir():
        for py_f in sorted(sub_dir.glob("*.py")):
            sub_map[py_f.name] = py_f


def _collect_internal_subpkg_files(
    script_path: Path, *, staging_dir: Optional[Path] = None
) -> List[Path]:
    """Raccoglie i moduli _internal/<stem>/*.py unendo produzione e overlay .staging/."""
    if script_path.parent.name != "scripts":
        return []
    sub_map: Dict[str, Path] = {}
    stg_idx, _r, _l = strip_staging_rel_parts(script_path.parts)
    if stg_idx >= 0:
        _merge_subpkg_py_dir(sub_map, Path(*script_path.parts[:stg_idx]) / "scripts" / "_internal" / script_path.stem)
    _merge_subpkg_py_dir(sub_map, script_path.parent / "_internal" / script_path.stem)
    if stg_idx < 0 and staging_dir is not None:
        _merge_subpkg_py_dir(sub_map, Path(staging_dir) / "scripts" / "_internal" / script_path.stem)
    return [sub_map[k] for k in sorted(sub_map)]


def extract_script_supported_flags_impl(
    script_path: Path, *, staging_dir: Optional[Path] = None
) -> Set[str]:
    """Estrae i flag CLI --flag supportati nell'AST inclusi i sottomoduli _internal/<stem>."""
    if not script_path.exists() or not script_path.is_file():
        return set()
    flags, scan_paths = set(), [script_path, *_collect_internal_subpkg_files(script_path, staging_dir=staging_dir)]
    for cand_p in scan_paths:
        try:
            source_text, tree = _get_cached_file_and_ast(cand_p)
        except OSError:
            continue
        if tree is None:
            continue
        if any(tok in source_text for tok in ("argparse", "ArgumentParser", "sys.argv")):
            flags.add("--help")
        flags.update(_collect_ast_cli_flags(tree))
    return flags


def _resolve_cove_line_end(content: str, match_end: int, limit_end: Optional[int]) -> int:
    line_end = content.find("\n", match_end)
    bound = len(content) if line_end == -1 else line_end
    return min(bound, limit_end) if limit_end is not None else bound


def extract_cove_args_tail(
    content: str, match_start: int, match_end: int, *, limit_end: Optional[int] = None,
) -> str:
    """Estrae gli argomenti sulla riga corrente rispettando apici e delimitatori."""
    line_start = content.rfind("\n", 0, match_start) + 1
    tail_end = _resolve_cove_line_end(content, match_end, limit_end)
    if content[line_start:match_start].count("`") % 2 == 1:
        close_tick = content.find("`", match_end, tail_end)
        if close_tick != -1:
            tail_end = close_tick
    m_tail = re.match(r"""^['"]?[ \t]+(.*)$""", content[match_end:tail_end])
    if not m_tail:
        return ""
    sanitized = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', m_tail.group(1))
    return re.split(r"&&|\|\||[;|]", sanitized, maxsplit=1)[0]


def _resolve_script_flag_entry(
    engine: Any, root: Path, script_rel: str, flag_cache: Dict[str, Tuple[bool, Set[str]]], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Tuple[bool, Set[str]]:
    if script_rel not in flag_cache:
        cand_kw = build_lane_optional_kwargs(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
        cand_script = engine._resolve_candidate(root, f"scripts/{script_rel}", **cand_kw)
        if not cand_script.exists():
            cand_script = engine._resolve_candidate(engine.workspace_root, f"scripts/{script_rel}", **cand_kw)
        exists = cand_script.exists() and cand_script.is_file()
        eff_stg, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
        flag_kw = build_lane_optional_kwargs(engine._extract_script_supported_flags, {}, staging_dir=eff_stg)
        flag_cache[script_rel] = (exists, engine._extract_script_supported_flags(cand_script, **flag_kw) if exists else set())
    return flag_cache[script_rel]


def _next_match_start(matches: List[re.Match[str]], idx: int) -> Optional[int]:
    return matches[idx + 1].start() if idx + 1 < len(matches) else None


def _extract_cove_script_rel(match: re.Match[str], pattern: re.Pattern[str]) -> str:
    raw_rel = match.group(1) if pattern.groups < 2 else (match.group(1) or match.group(2) or "")
    return raw_rel.replace("\\", "/")


def _build_cove_script_pattern(root: Path, stg_dir: Path) -> re.Pattern[str]:
    top_py: Set[str] = set()
    for scr_d in (root / "scripts", stg_dir / "scripts"):
        if scr_d.is_dir():
            top_py.update(p.name for p in scr_d.glob("*.py") if p.is_file() and p.name != "__init__.py")
    if not top_py:
        return re.compile(r"scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)")
    bare_alt = "|".join(sorted(map(re.escape, top_py)))
    return re.compile(r"(?<![\w/\\])(?:scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)|(" + bare_alt + r"))(?!\w)")


def _inspect_md_cli_flags(
    md_file: Path, engine: Any, root: Path, pattern: re.Pattern[str], flag_cache: Dict[str, Tuple[bool, Set[str]]], invalid_flags: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> int:
    try:
        content = md_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    checked, matches = 0, list(pattern.finditer(content))
    for idx, match in enumerate(matches):
        args_tail = extract_cove_args_tail(content, match.start(), match.end(), limit_end=_next_match_start(matches, idx))
        cited_flags = re.findall(r"(?<![-\w])(--(?:\*|[a-zA-Z0-9][a-zA-Z0-9_-]*))(?:=[^\s]*)?", args_tail) if args_tail else []
        if not cited_flags:
            continue
        script_rel = _extract_cove_script_rel(match, pattern)
        script_exists, supported = _resolve_script_flag_entry(engine, root, script_rel, flag_cache, lane_id=lane_id, staging_dir=staging_dir)
        for fl in cited_flags:
            checked += 1
            if not script_exists:
                invalid_flags.append(f"{md_file.name}: {script_rel} {fl} (script not found)")
            elif fl == "--*" or fl not in supported:
                invalid_flags.append(f"{md_file.name}: {script_rel} {fl}")
    return checked


def verify_cli_flags_cove_impl(engine: Any, root_dir: Optional[Path] = None, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Verifica i flag CLI su skill, agent e workflow inclusi moduli _internal e schemas."""
    root = Path(root_dir).resolve() if root_dir else engine.workspace_root
    invalid_flags, checked_invocations, flag_cache = [], 0, {}
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    has_agents_tree = (root / ".agents").is_dir() or (stg_dir / ".agents").is_dir()
    md_files = _collect_overlay_md_files(root, ".agents" if has_agents_tree else "", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
    pattern = _build_cove_script_pattern(root, stg_dir)
    for md_file in md_files:
        checked_invocations += _inspect_md_cli_flags(md_file, engine, root, pattern, flag_cache, invalid_flags, lane_id=lane_id, staging_dir=staging_dir)
    return {"passed": not invalid_flags, "checked_flags_count": checked_invocations, "files_checked": len(md_files), "invalid_flags": invalid_flags}
