# [ROLE]: Diff branch coverage calculator, pytest metric extractor, and atomic cov.json export.
"""Calcolo diff branch coverage, estrazione metriche pytest ed export atomico cov.json."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

from _internal.nk_common.io import is_reparse_entry as _is_reparse_entry
from _internal.nk_common.nvme_storage_guards import is_temp_workspace
from _internal.nk_common.paths import strip_rel_dot_prefix
from _internal.nk_common.tas_ssot_io import parse_pytest_summary

_KNOWN_COV_PREFIXES: Tuple[str, ...] = (
    "scripts/",
    "src_app/",
    "backend/src/",
    "backend/",
    "src/",
    "app/",
)


def _validate_cov_json_out_path(dst_cov: Path) -> None:
    """Valida che cov_json_out non contenga reparse point e sia un .json confinato in TEMP."""
    for anc in (dst_cov, *dst_cov.parents):
        if anc.is_symlink() or _is_reparse_entry(anc):
            raise ValueError(f"Reparse point vietato su cov_json_out: {anc}")
    if not is_temp_workspace(dst_cov.parent) or dst_cov.suffix.lower() != ".json":
        raise ValueError(f"cov_json_out deve essere un file .json confinato in TEMP: {dst_cov}")


def _atomic_export_cov_json(src_cov: Path, dst_cov: Path) -> bool:
    """Esporta atomicamente cov.json con fsync e os.replace rifiutando reparse/symlink e path fuori
    TEMP.
    """
    _validate_cov_json_out_path(dst_cov)
    if not src_cov.is_file() or _is_reparse_entry(src_cov):
        return False
    dst_cov.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cov_out_", suffix=".tmp", dir=str(dst_cov.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(src_cov.read_bytes())
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, dst_cov)
        return True
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _norm_cov_rel(raw_key: str, cov_source: Optional[str] = None) -> str:
    norm = str(raw_key or "").replace("\\", "/").strip()
    clean_src = str(cov_source or "").replace("\\", "/").strip("/")
    prefixes = (f"{clean_src}/", *_KNOWN_COV_PREFIXES) if clean_src else _KNOWN_COV_PREFIXES
    for pfx in prefixes:
        if norm.startswith(pfx):
            return norm
        pos = norm.rfind(f"/{pfx}")
        if pos >= 0:
            return norm[pos + 1 :]
    return strip_rel_dot_prefix(norm)


def _sum_branch_counts(norm_map: Dict[str, Dict[str, Any]], targets: set[str]) -> tuple[int, int]:
    num_b = cov_b = 0
    for rel in targets:
        if (entry := norm_map.get(rel)) and isinstance(summary := entry.get("summary"), dict):
            num_b += int(summary.get("num_branches", 0) or 0)
            cov_b += int(summary.get("covered_branches", 0) or 0)
    return num_b, cov_b


def _lookup_fallback_counts(
    norm_map: Dict[str, Dict[str, Any]],
    fallback_grid_files: Optional[Iterable[str]],
    cov_source: Optional[str] = None,
) -> Optional[tuple[int, int]]:
    if not fallback_grid_files:
        return None
    matched = _sum_branch_counts(
        norm_map,
        {
            _norm_cov_rel(f, cov_source=cov_source)
            for f in fallback_grid_files
            if str(f).endswith(".py")
        },
    )
    return matched if matched[0] > 0 else None


def _resolve_scoped_branch_counts(
    norm_map: Dict[str, Dict[str, Any]],
    totals: Any,
    changed_files: Sequence[str],
    fallback_grid_files: Optional[Iterable[str]],
    cov_source: Optional[str] = None,
) -> tuple[tuple[int, int], str]:
    targets = {
        _norm_cov_rel(f, cov_source=cov_source) for f in changed_files if str(f).endswith(".py")
    }
    if (matched_sum := _sum_branch_counts(norm_map, targets))[0] > 0:
        return matched_sum, "diff"
    if (
        fb_sum := _lookup_fallback_counts(norm_map, fallback_grid_files, cov_source=cov_source)
    ) is not None:
        return fb_sum, "grid"
    if not targets and isinstance(totals, dict):
        return (
            int(totals.get("num_branches", 0) or 0),
            int(totals.get("covered_branches", 0) or 0),
        ), "totals"
    return (0, 0), "diff"


def compute_diff_branch_coverage(
    cov_json_path: Path,
    changed_files: Sequence[str],
    fallback_grid_files: Optional[Iterable[str]] = None,
    *,
    cov_source: Optional[str] = None,
) -> Dict[str, Any]:
    """Calcola la branch coverage ristretta a changed_files (fallback griglia se 0 rami diff)."""
    if not cov_json_path.is_file():
        return {
            "found": False,
            "diff_branch_coverage_pct": None,
            "num_branches": 0,
            "covered_branches": 0,
            "scope": "missing",
        }
    try:
        data = json.loads(cov_json_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {
            "found": False,
            "diff_branch_coverage_pct": None,
            "num_branches": 0,
            "covered_branches": 0,
            "scope": "invalid",
        }
    files_map = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files_map, dict):
        return {
            "found": False,
            "diff_branch_coverage_pct": None,
            "num_branches": 0,
            "covered_branches": 0,
            "scope": "empty",
        }
    norm_map = {
        _norm_cov_rel(k, cov_source=cov_source): v
        for k, v in files_map.items()
        if isinstance(v, dict)
    }
    (num_b, cov_b), scope = _resolve_scoped_branch_counts(
        norm_map, data.get("totals"), changed_files, fallback_grid_files, cov_source=cov_source
    )
    pct = round((cov_b / num_b) * 100.0, 2) if num_b > 0 else None
    return {
        "found": True,
        "diff_branch_coverage_pct": pct,
        "num_branches": num_b,
        "covered_branches": cov_b,
        "scope": scope,
    }


def _parse_cov_totals(cov_json: Path) -> Optional[Dict[str, Any]]:
    try:
        tot = json.loads(cov_json.read_text(encoding="utf-8")).get("totals", {})
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(tot, dict) or not tot:
        return None
    ns, cl = float(tot.get("num_statements", 0) or 0), float(tot.get("covered_lines", 0) or 0)
    nb, cb = float(tot.get("num_branches", 0) or 0), float(tot.get("covered_branches", 0) or 0)
    sp, bp, cp = (
        tot.get("percent_statements_covered"),
        tot.get("percent_branches_covered"),
        tot.get("percent_covered"),
    )
    stmt_pct = float(sp) if sp is not None else ((cl / ns) * 100.0 if ns else 0.0)
    br_pct = float(bp) if bp is not None else ((cb / nb) * 100.0 if nb else 0.0)
    return {
        "statement_coverage_pct": round(stmt_pct, 2),
        "true_branch_coverage_pct": round(br_pct, 2),
        "combined_coverage_pct": round(float(cp if cp is not None else 0.0), 2),
    }


def _attach_diff_branch_coverage(
    cov_metrics: Dict[str, Any],
    cov_json: Path,
    changed_files: Sequence[str],
    fallback_grid_files: Optional[Iterable[str]],
    cov_source: Optional[str] = None,
) -> None:
    diff_cov = compute_diff_branch_coverage(
        cov_json, changed_files, fallback_grid_files=fallback_grid_files, cov_source=cov_source
    )
    if diff_cov.get("found") and diff_cov.get("diff_branch_coverage_pct") is not None:
        cov_metrics["diff_branch_coverage_pct"] = float(diff_cov["diff_branch_coverage_pct"])
        cov_metrics["diff_branch_coverage_scope"] = str(diff_cov.get("scope") or "diff")


def _extract_pytest_metrics(
    log_text: str,
    cov_json: Optional[Path],
    junit_xml: Optional[Path] = None,
    changed_files: Sequence[str] = (),
    fallback_grid_files: Optional[Iterable[str]] = None,
    cov_source: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        summary = parse_pytest_summary(log_text, "", junit_xml_path=junit_xml)
    except (OSError, ValueError):
        summary = parse_pytest_summary(log_text, "", junit_xml_path=None)
    metrics: Dict[str, Any] = {
        k: int(summary.get(k, 0))
        for k in ("passed", "failed", "errors", "skipped", "xfailed", "deselected")
    }
    if cov_json is not None and cov_json.is_file() and (cov_metrics := _parse_cov_totals(cov_json)):
        _attach_diff_branch_coverage(
            cov_metrics, cov_json, changed_files, fallback_grid_files, cov_source=cov_source
        )
        metrics["coverage"] = cov_metrics
    return metrics


def _maybe_export_cov_json(
    coverage: bool, cov_json: Optional[Path], cov_json_out: Optional[Path]
) -> bool:
    if not (coverage and cov_json_out is not None and cov_json is not None and cov_json.is_file()):
        return False
    return _atomic_export_cov_json(cov_json, Path(cov_json_out))


__all__ = [
    "_KNOWN_COV_PREFIXES",
    "_atomic_export_cov_json",
    "_attach_diff_branch_coverage",
    "_extract_pytest_metrics",
    "_lookup_fallback_counts",
    "_maybe_export_cov_json",
    "_norm_cov_rel",
    "_parse_cov_totals",
    "_resolve_scoped_branch_counts",
    "_sum_branch_counts",
    "_validate_cov_json_out_path",
    "compute_diff_branch_coverage",
]
