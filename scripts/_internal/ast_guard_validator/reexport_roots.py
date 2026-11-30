# -*- coding: utf-8 -*-
"""Risoluzione directory import overlay (staging/lane > prod) e AST import top-level."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import List, Optional, Tuple

from _internal.nk_common.lane_paths import LANE_CONTAINER_DIRNAME, strip_staging_rel_parts


def _resolve_target_path(target_file: str) -> Path:
    """Risolve un percorso file rispetto a cwd gestendo errori OSError su path sintetici."""
    raw_path = Path(target_file)
    base = raw_path if raw_path.is_absolute() else (Path.cwd() / raw_path)
    try:
        return base.resolve()
    except OSError:
        return base


def _staging_hub_from_scripts_anc(anc: Path) -> Optional[Path]:
    """Restituisce hub_root se anc e .staging/scripts oppure .staging/lanes/<id>/scripts."""
    if anc.parent.name == ".staging":
        return anc.parent.parent
    if anc.parent.parent.name == LANE_CONTAINER_DIRNAME and anc.parent.parent.parent.name == ".staging":
        return anc.parent.parent.parent.parent
    return None


def _collect_roots_from_staging_dir(anc: Path, resolved: Path) -> List[Path]:
    """Raccoglie le root scripts/ dalla directory .staging/ o dalla sua lane."""
    idx, _rel, lane = strip_staging_rel_parts(resolved.parts)
    stg_scripts = (anc / LANE_CONTAINER_DIRNAME / lane / "scripts") if (idx >= 0 and lane) else (anc / "scripts")
    prod_scripts = anc.parent / "scripts"
    roots: List[Path] = []
    if stg_scripts.is_dir():
        roots.append(stg_scripts)
    if prod_scripts.is_dir():
        roots.append(prod_scripts)
    return roots


def _resolve_prod_from_staging_dir(anc: Path, resolved: Path) -> Tuple[List[Path], Optional[Path]]:
    """Restituisce (prod_roots, pre_cur) per file dentro .staging/ o lane."""
    prod_scripts = anc.parent / "scripts"
    roots = [prod_scripts] if prod_scripts.is_dir() else []
    _idx, rel_parts, _lane = strip_staging_rel_parts(resolved.parent.parts)
    cand_dir = anc.parent.joinpath(*rel_parts) if rel_parts else None
    pre_cur = cand_dir if (cand_dir is not None and cand_dir.is_dir()) else None
    return roots, pre_cur


def _resolve_local_import_roots(
    target_file: str,
) -> Tuple[List[Path], Optional[Path]]:
    """Determina le directory scripts overlay (staging/lane > prod) e la directory target."""
    if not target_file or target_file.startswith("<"):
        return [], None
    resolved = _resolve_target_path(target_file)
    roots: List[Path] = []
    for anc in (resolved.parent, *resolved.parent.parents):
        if anc.name == "scripts":
            hub_from_stg = _staging_hub_from_scripts_anc(anc)
            if hub_from_stg is not None:
                roots.append(anc)
                prod_scripts = hub_from_stg / "scripts"
                if prod_scripts.is_dir() and prod_scripts != anc:
                    roots.append(prod_scripts)
            else:
                stg_scripts = anc.parent / ".staging" / "scripts"
                if stg_scripts.is_dir() and stg_scripts != anc:
                    roots.append(stg_scripts)
                roots.append(anc)
            break
        if anc.name == ".staging":
            roots.extend(_collect_roots_from_staging_dir(anc, resolved))
            break
    cur_dir = resolved.parent if resolved.parent.is_dir() else None
    return roots, cur_dir


def _resolve_prod_import_roots(
    target_file: str,
) -> Tuple[List[Path], Optional[Path]]:
    """Determina esclusivamente le directory scripts di produzione per pre_collector (H4*)."""
    if not target_file or target_file.startswith("<"):
        return [], None
    resolved = _resolve_target_path(target_file)
    for anc in (resolved.parent, *resolved.parent.parents):
        if anc.name == "scripts":
            hub_from_stg = _staging_hub_from_scripts_anc(anc)
            if hub_from_stg is not None:
                prod_scripts = hub_from_stg / "scripts"
                if not prod_scripts.is_dir():
                    return [], None
                cand_dir = prod_scripts / resolved.parent.relative_to(anc)
                return [prod_scripts], (cand_dir if cand_dir.is_dir() else prod_scripts)
            cur_dir = resolved.parent if resolved.parent.is_dir() else None
            return [anc], cur_dir
        if anc.name == ".staging":
            return _resolve_prod_from_staging_dir(anc, resolved)
    cur_dir = resolved.parent if resolved.parent.is_dir() else None
    return [], cur_dir


def _is_type_checking_guard(test_node: ast.AST) -> bool:
    """Restituisce True se il test corrisponde a TYPE_CHECKING o typing.TYPE_CHECKING."""
    if isinstance(test_node, ast.Name):
        return test_node.id == "TYPE_CHECKING"
    if isinstance(test_node, ast.Attribute):
        return test_node.attr == "TYPE_CHECKING"
    return False


def _is_negated_type_checking_guard(test_node: ast.AST) -> bool:
    """Restituisce True per guardie 'if not TYPE_CHECKING:'."""
    return (
        isinstance(test_node, ast.UnaryOp)
        and isinstance(test_node.op, ast.Not)
        and _is_type_checking_guard(test_node.operand)
    )


def _iter_compound_children(stmt: ast.AST) -> List[ast.AST]:
    """Estrae i figli eseguibili a runtime di statement composti escludendo TYPE_CHECKING."""
    if isinstance(stmt, ast.If):
        if _is_type_checking_guard(stmt.test):
            return list(stmt.orelse)
        if _is_negated_type_checking_guard(stmt.test):
            return list(stmt.body)
    children: List[ast.AST] = []
    for attr in ("body", "orelse", "handlers", "finalbody"):
        sub = getattr(stmt, attr, None)
        if isinstance(sub, list):
            for child in sub:
                if isinstance(child, ast.ExceptHandler):
                    children.extend(child.body)
                else:
                    children.append(child)
    return children


def _iter_top_level_import_from(tree: ast.AST) -> List[ast.ImportFrom]:
    """Estrae i nodi ast.ImportFrom eseguiti al livello top-level escludendo TYPE_CHECKING."""
    collected: List[ast.ImportFrom] = []
    stack: List[ast.AST] = list(getattr(tree, "body", []))
    while stack:
        stmt = stack.pop(0)
        if isinstance(stmt, ast.ImportFrom):
            collected.append(stmt)
        elif isinstance(
            stmt, (ast.If, ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor)
        ):
            stack.extend(_iter_compound_children(stmt))
    return collected
