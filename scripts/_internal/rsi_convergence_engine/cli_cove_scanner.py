# -*- coding: utf-8 -*-
# [ROLE]: CLI flag Chain-of-Verification (CoVe) AST extractor and Markdown auditor.
"""Estrattore AST dei flag CLI supportati e audit CoVe su skill, agent e workflow."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.paths import strip_staging_rel_parts
from _internal.rsi_convergence_engine import (
    _collect_overlay_md_files,
    _get_cached_file_and_ast,
)

from _internal.rsi_convergence_engine.lane_telemetry_helpers import (
    build_lane_optional_kwargs,
    resolve_audit_staging_dir,
)

_IGNORED_CLI_FLAGS = frozenset({"--porcelain", "--tb=short", "--version"})


def _collect_ast_cli_flags(tree: ast.AST) -> Set[str]:
    found: Set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        val = node.value.strip()
        if not (val.startswith("--") and "*" not in val and val not in _IGNORED_CLI_FLAGS):
            continue
        tok = val.split("=", 1)[0]
        if tok not in _IGNORED_CLI_FLAGS and re.match(r"^--[a-zA-Z0-9][a-zA-Z0-9_-]*$", tok):
            found.add(tok)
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
        _merge_subpkg_py_dir(
            sub_map, Path(*script_path.parts[:stg_idx]) / "scripts" / "_internal" / script_path.stem
        )
    _merge_subpkg_py_dir(sub_map, script_path.parent / "_internal" / script_path.stem)
    if stg_idx < 0 and staging_dir is not None:
        _merge_subpkg_py_dir(
            sub_map, Path(staging_dir) / "scripts" / "_internal" / script_path.stem
        )
    return [sub_map[k] for k in sorted(sub_map)]


def extract_script_supported_flags_impl(
    script_path: Path, *, staging_dir: Optional[Path] = None
) -> Set[str]:
    """Estrae i flag CLI --flag supportati nell'AST inclusi i sottomoduli _internal/<stem>."""
    if not script_path.exists() or not script_path.is_file():
        return set()
    flags, scan_paths = (
        set(),
        [script_path, *_collect_internal_subpkg_files(script_path, staging_dir=staging_dir)],
    )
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
    content: str, match_start: int, match_end: int, *, limit_end: Optional[int] = None
) -> str:
    """Estrae gli argomenti sulla riga corrente rispettando apici e delimitatori."""
    line_start = content.rfind("\n", 0, match_start) + 1
    tail_end = _resolve_cove_line_end(content, match_end, limit_end)
    if (
        content[line_start:match_start].count("`") % 2 == 1
        and (close_tick := content.find("`", match_end, tail_end)) != -1
    ):
        tail_end = close_tick
    m_tail = re.match(r"""^['"]?[ \t]+(.*)$""", content[match_end:tail_end])
    if not m_tail:
        return ""
    sanitized = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', m_tail.group(1))
    return re.split(r"&&|\|\||[;|]", sanitized, maxsplit=1)[0]


def _resolve_script_flag_entry(
    engine: Any,
    root: Path,
    script_rel: str,
    flag_cache: Dict[str, Tuple[bool, Set[str]]],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Tuple[bool, Set[str]]:
    if script_rel not in flag_cache:
        cand_kw = build_lane_optional_kwargs(
            engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir
        )
        cand_script = engine._resolve_candidate(root, f"scripts/{script_rel}", **cand_kw)
        if not cand_script.exists():
            cand_script = engine._resolve_candidate(
                engine.workspace_root, f"scripts/{script_rel}", **cand_kw
            )
        exists = cand_script.exists() and cand_script.is_file()
        eff_stg, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
        flag_kw = build_lane_optional_kwargs(
            engine._extract_script_supported_flags, {}, staging_dir=eff_stg
        )
        flag_cache[script_rel] = (
            exists,
            engine._extract_script_supported_flags(cand_script, **flag_kw) if exists else set(),
        )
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
            top_py.update(
                p.name for p in scr_d.glob("*.py") if p.is_file() and p.name != "__init__.py"
            )
    if not top_py:
        return re.compile(
            r"scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)"
        )
    return re.compile(
        r"(?<![\w/\\])(?:scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)|("
        + "|".join(sorted(map(re.escape, top_py)))
        + r"))(?!\w)"
    )


def _inspect_md_cli_flags(
    md_file: Path,
    engine: Any,
    root: Path,
    pattern: re.Pattern[str],
    flag_cache: Dict[str, Tuple[bool, Set[str]]],
    invalid_flags: List[str],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> int:
    try:
        content = md_file.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return 0
    checked, matches = 0, list(pattern.finditer(content))
    for idx, match in enumerate(matches):
        args_tail = extract_cove_args_tail(
            content, match.start(), match.end(), limit_end=_next_match_start(matches, idx)
        )
        cited_flags = (
            re.findall(r"(?<![-\w])(--(?:\*|[a-zA-Z0-9][a-zA-Z0-9_-]*))(?:=[^\s]*)?", args_tail)
            if args_tail
            else []
        )
        if not cited_flags:
            continue
        script_rel = _extract_cove_script_rel(match, pattern)
        script_exists, supported = _resolve_script_flag_entry(
            engine, root, script_rel, flag_cache, lane_id=lane_id, staging_dir=staging_dir
        )
        for fl in cited_flags:
            checked += 1
            if not script_exists:
                invalid_flags.append(f"{md_file.name}: {script_rel} {fl} (script not found)")
            elif fl == "--*" or fl not in supported:
                invalid_flags.append(f"{md_file.name}: {script_rel} {fl}")
    return checked


def verify_cli_flags_cove_impl(
    engine: Any,
    root_dir: Optional[Path] = None,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Verifica i flag CLI su skill, agent e workflow inclusi moduli _internal e schemas."""
    root = Path(root_dir).resolve() if root_dir else engine.workspace_root
    invalid_flags, checked_invocations, flag_cache = [], 0, {}
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    has_agents_tree = (root / ".agents").is_dir() or (stg_dir / ".agents").is_dir()
    md_files = _collect_overlay_md_files(
        root,
        ".agents" if has_agents_tree else "",
        recursive=True,
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    pattern = _build_cove_script_pattern(root, stg_dir)
    for md_file in md_files:
        checked_invocations += _inspect_md_cli_flags(
            md_file,
            engine,
            root,
            pattern,
            flag_cache,
            invalid_flags,
            lane_id=lane_id,
            staging_dir=staging_dir,
        )
    return {
        "passed": not invalid_flags,
        "checked_flags_count": checked_invocations,
        "files_checked": len(md_files),
        "invalid_flags": invalid_flags,
    }


__all__ = [
    "_IGNORED_CLI_FLAGS",
    "_build_cove_script_pattern",
    "_collect_ast_cli_flags",
    "_collect_internal_subpkg_files",
    "_extract_cove_script_rel",
    "_inspect_md_cli_flags",
    "_merge_subpkg_py_dir",
    "_next_match_start",
    "_resolve_cove_line_end",
    "_resolve_script_flag_entry",
    "extract_cove_args_tail",
    "extract_script_supported_flags_impl",
    "verify_cli_flags_cove_impl",
]
