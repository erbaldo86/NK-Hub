# -*- coding: utf-8 -*-
"""Calcolo deterministico diff_branch_coverage_pct da cov.json per file modificati o griglia impattata."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence

from _internal.nk_common.paths import strip_rel_dot_prefix


def _norm_cov_rel(raw_key: str) -> str:
    norm = str(raw_key or "").replace("\\", "/").strip()
    idx = norm.rfind("scripts/")
    return norm[idx:] if idx >= 0 else strip_rel_dot_prefix(norm)


def _lookup_fallback_counts(
    norm_map: Dict[str, Dict[str, Any]], fallback_grid_files: Optional[Iterable[str]],
) -> Optional[tuple[int, int]]:
    if not fallback_grid_files:
        return None
    fb_targets = {_norm_cov_rel(f) for f in fallback_grid_files if str(f).endswith(".py")}
    matched = _sum_branch_counts(norm_map, fb_targets)
    return matched if matched[0] > 0 else None


def _resolve_scoped_branch_counts(
    norm_map: Dict[str, Dict[str, Any]], totals: Any, changed_files: Sequence[str], fallback_grid_files: Optional[Iterable[str]],
) -> tuple[tuple[int, int], str]:
    targets = {_norm_cov_rel(f) for f in changed_files if str(f).endswith(".py")}
    matched_sum = _sum_branch_counts(norm_map, targets)
    if matched_sum[0] > 0:
        return matched_sum, "diff"
    if (fb_sum := _lookup_fallback_counts(norm_map, fallback_grid_files)) is not None:
        return fb_sum, "grid"
    if not targets and isinstance(totals, dict):
        return (int(totals.get("num_branches", 0) or 0), int(totals.get("covered_branches", 0) or 0)), "totals"
    return (0, 0), "diff"


def compute_diff_branch_coverage(
    cov_json_path: Path,
    changed_files: Sequence[str],
    fallback_grid_files: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Calcola la branch coverage ristretta a changed_files (fallback griglia se 0 rami diff)."""
    if not cov_json_path.is_file():
        return {"found": False, "diff_branch_coverage_pct": None, "num_branches": 0, "covered_branches": 0, "scope": "missing"}
    try:
        data = json.loads(cov_json_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {"found": False, "diff_branch_coverage_pct": None, "num_branches": 0, "covered_branches": 0, "scope": "invalid"}

    files_map = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files_map, dict):
        return {"found": False, "diff_branch_coverage_pct": None, "num_branches": 0, "covered_branches": 0, "scope": "empty"}

    norm_map = {_norm_cov_rel(k): v for k, v in files_map.items() if isinstance(v, dict)}
    (num_b, cov_b), scope = _resolve_scoped_branch_counts(norm_map, data.get("totals"), changed_files, fallback_grid_files)
    pct = round((cov_b / num_b) * 100.0, 2) if num_b > 0 else None
    return {"found": True, "diff_branch_coverage_pct": pct, "num_branches": num_b, "covered_branches": cov_b, "scope": scope}


def _sum_branch_counts(norm_map: Dict[str, Dict[str, Any]], targets: set[str]) -> tuple[int, int]:
    num_b, cov_b = 0, 0
    for rel in targets:
        entry = norm_map.get(rel)
        if not entry:
            continue
        summary = entry.get("summary")
        if isinstance(summary, dict):
            num_b += int(summary.get("num_branches", 0) or 0)
            cov_b += int(summary.get("covered_branches", 0) or 0)
    return num_b, cov_b
