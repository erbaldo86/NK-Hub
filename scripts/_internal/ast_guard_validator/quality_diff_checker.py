# -*- coding: utf-8 -*-
"""Analizzatore differenziale qualitativo pure-AST e guardia di perimetro file (--allowed-files)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from _internal.ast_guard_validator.quality_diff_metrics import (
    MAX_NEW_FUNC_CC,  # noqa: F401
    MAX_NEW_FUNC_NESTING,  # noqa: F401
    _append_cc_and_nest_regressions,  # noqa: F401
    _check_added_function,
    _check_modified_function,
    _collect_new_silent_except_violations,  # noqa: F401
    _is_test_path,
    _parse_delta_trees,
    _parse_diff_trees_or_error,
    _syntax_error_violation,  # noqa: F401
)
from _internal.ast_guard_validator.quality_diff_rules import (
    QualityDiffViolation,
    extract_function_metrics,
)
from _internal.ast_guard_validator.structural_loc_rules import check_script_max_loc
from _internal.ast_guard_validator.test_anti_megatest_rules import (
    check_test_file_anti_megatest,
    is_canonical_grid_test_path,
)
from _internal.ast_guard_validator.validator_helpers import parse_ast_cached  # noqa: F401


class QualityDiffReport(BaseModel):
    """Rapporto aggregato delle verifiche qualitative differenziali su uno o piu file."""

    model_config = ConfigDict(strict=True, frozen=True)

    passed: bool = Field(description="True se non vi sono violazioni HIGH o MEDIUM")
    files_checked: int = Field(description="Numero di file valutati")
    violations: List[QualityDiffViolation] = Field(default_factory=list)
    delta_cc_by_file: Dict[str, int] = Field(default_factory=dict)
    high_count: int = Field(default=0)
    medium_count: int = Field(default=0)
    low_count: int = Field(default=0)


def check_python_quality_diff(
    pre_code: str, post_code: str, target_file: str = "<target>"
) -> List[QualityDiffViolation]:
    """Confronta le metriche AST pre/post applicando Anti-Megatest sui test canonici Grid-7."""
    if pre_code == post_code:
        return []
    trees, syn_violations = _parse_diff_trees_or_error(pre_code, post_code, target_file)
    if trees is None:
        return syn_violations
    pre_tree, post_tree = trees

    is_test = _is_test_path(target_file)
    is_canon_grid = is_test and is_canonical_grid_test_path(target_file)
    pre_funcs = extract_function_metrics(pre_tree, is_test_file=is_test)
    post_funcs = extract_function_metrics(post_tree, is_test_file=is_test)

    violations: List[QualityDiffViolation] = []
    for qname, post_m in post_funcs.items():
        if qname in pre_funcs:
            violations.extend(
                _check_modified_function(qname, pre_funcs[qname], post_m, target_file, skip_prod_cc=is_canon_grid)
            )
        else:
            violations.extend(_check_added_function(qname, post_m, target_file, skip_prod_cc=is_canon_grid))
    if is_canon_grid:
        violations.extend(
            check_test_file_anti_megatest(
                post_tree,
                post_code,
                target_file,
                exemptions=("tests/test_g6_integration.py::test_skill_evals_golden_set_and_contracts",),
            )
        )
    violations.extend(check_script_max_loc(post_code, target_file))
    return violations


def compute_file_delta_cc(pre_code: str, post_code: str) -> int:
    """Restituisce la somma netta delta_cc sulle funzioni modificate rispetto al baseline."""
    if pre_code == post_code or not pre_code:
        return 0
    trees = _parse_delta_trees(pre_code, post_code)
    if trees is None:
        return 0
    pre_funcs = extract_function_metrics(trees[0])
    post_funcs = extract_function_metrics(trees[1])
    delta = 0
    for qname, post_m in post_funcs.items():
        if qname in pre_funcs and pre_funcs[qname]["body_dump"] != post_m["body_dump"]:
            delta += int(post_m["cc"]) - int(pre_funcs[qname]["cc"])
    return delta


def _compile_segment_glob(norm_pat: str) -> re.Pattern[str]:
    """Compila un glob segment-aware dove * = [^/]*, ** = .* e ? = [^/]."""
    parts: List[str] = ["^"]
    i = 0
    n = len(norm_pat)
    while i < n:
        if norm_pat.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif norm_pat.startswith("**", i):
            parts.append(".*")
            i += 2
        elif norm_pat[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif norm_pat[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(norm_pat[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _strip_rel_prefix(raw: str) -> str:
    """Rimuove spazi e prefissi './' o '/' preservando directory puntate come '.agents/'."""
    clean = raw.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


def _single_pattern_matches(norm_rel: str, pat: str) -> bool:
    """Verifica un singolo pattern normalizzato contro norm_rel con semantica segment-aware."""
    norm_pat = _strip_rel_prefix(pat)
    if not norm_pat:
        return False
    if norm_pat.endswith("/"):
        if "*" in norm_pat or "?" in norm_pat:
            return bool(_compile_segment_glob(norm_pat + "**").match(norm_rel))
        return norm_rel.startswith(norm_pat)
    if norm_rel == norm_pat:
        return True
    return bool(_compile_segment_glob(norm_pat).match(norm_rel))


def _matches_allowed_pattern(rel_posix: str, patterns: Sequence[str]) -> bool:
    """Verifica se rel_posix corrisponde a uno dei pattern consentiti dal brief."""
    norm_rel = _strip_rel_prefix(rel_posix)
    return any(_single_pattern_matches(norm_rel, pat) for pat in patterns)


def _resolve_rel_staged_posix(fpath: Path, base: Path) -> Optional[str]:
    """Risolve il percorso relativo POSIX sotto stage_dir, restituendo None su escape."""
    try:
        return fpath.resolve().relative_to(base).as_posix()
    except (ValueError, OSError):
        return None


def check_allowed_files(
    staged_files: Sequence[Path],
    stage_dir: Path,
    allowed_patterns: Sequence[str],
) -> List[QualityDiffViolation]:
    """Segnala i file in staging fuori dal perimetro --allowed-files o fuori stage_dir."""
    clean_patterns = [p.strip() for p in allowed_patterns if p.strip()]
    if not clean_patterns:
        return []
    violations: List[QualityDiffViolation] = []
    base = stage_dir.resolve()
    for fpath in staged_files:
        if fpath.name == ".gitkeep" or "__pycache__" in fpath.parts:
            continue
        rel_posix = _resolve_rel_staged_posix(fpath, base)
        if rel_posix is None:
            violations.append(
                QualityDiffViolation(
                    rule_id="QD-SCOPE-CREEP",
                    file_path=fpath.as_posix(),
                    severity="HIGH",
                    message=(
                        f"Staged file '{fpath.as_posix()}' escapes stage directory '{base.as_posix()}'."
                    ),
                )
            )
            continue
        if not _matches_allowed_pattern(rel_posix, clean_patterns):
            violations.append(
                QualityDiffViolation(
                    rule_id="QD-SCOPE-CREEP",
                    file_path=rel_posix,
                    severity="HIGH",
                    message=(
                        f"Staged file '{rel_posix}' is outside --allowed-files perimeter."
                    ),
                )
            )
    return violations
