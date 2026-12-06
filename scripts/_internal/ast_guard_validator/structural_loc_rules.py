# -*- coding: utf-8 -*-
"""Regola strutturale non opt-in QD-INTERNAL-MAX-LOC per script Python di produzione."""

from __future__ import annotations

from typing import Any, List, Sequence, Tuple

from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation

MAX_SCRIPT_LOC: int = 350


def _strip_staging_prefix_parts(low_parts: List[str]) -> List[str]:
    """Rimuove eventuale prefisso '.staging/lanes/<lane>/' o '.staging/' dai segmenti."""
    if ".staging" not in low_parts:
        return low_parts
    tail_low = low_parts[low_parts.index(".staging") + 1 :]
    if len(tail_low) >= 2 and tail_low[0] == "lanes":
        return tail_low[2:]
    return tail_low


def is_production_script_path(target_file: str) -> bool:
    """True SOLO per file .py sotto scripts/ senza /tests/ dopo scripts/ (strip .staging)."""
    norm = str(target_file or "").strip().replace("\\", "/")
    if not norm or (norm.startswith("<") and norm.endswith(">")):
        return False
    low_parts = _strip_staging_prefix_parts(
        [p.lower() for p in norm.split("/") if p and p != "."]
    )
    if not low_parts or not low_parts[-1].endswith(".py") or "scripts" not in low_parts:
        return False
    scr_idx = len(low_parts) - 1 - low_parts[::-1].index("scripts")
    after = low_parts[scr_idx + 1 :]
    return bool(after) and "tests" not in after


def check_script_max_loc(
    code: str,
    target_file: str,
    max_loc: int = MAX_SCRIPT_LOC,
) -> List[QualityDiffViolation]:
    """Emette QD-INTERNAL-MAX-LOC (HIGH) se uno script di produzione supera max_loc righe."""
    if not is_production_script_path(target_file):
        return []
    loc = len(code.splitlines())
    if loc <= max_loc:
        return []
    return [
        QualityDiffViolation(
            rule_id="QD-INTERNAL-MAX-LOC",
            file_path=target_file,
            line_number=max_loc + 1,
            severity="HIGH",
            message=(
                f"Production script '{target_file}' has {loc} LOC "
                f"(> {max_loc} limit). Split into focused helper modules."
            ),
        )
    ]


def _collect_structural_loc_violations(
    py_items: Sequence[Tuple[Any, str, str]],
) -> List[QualityDiffViolation]:
    """Applica QD-INTERNAL-MAX-LOC in modo incondizionato sui file Python scansionati."""
    violations: List[QualityDiffViolation] = []
    for py_file, _qd_pre, code in py_items:
        fpath = py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file)
        violations.extend(check_script_max_loc(code, fpath))
    return violations
