#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validazione quality_baseline.json per nk_session_bootstrap.root_hygiene."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def _find_baseline_stat(self_obj: Any) -> Tuple[Optional[Path], Any]:
    if self_obj._cached_baseline_stat is not None:
        return self_obj._cached_baseline_stat
    staging_b = self_obj.workspace_root / ".staging" / "nk_tracking" / "quality_baseline.json"
    prod_b = self_obj.workspace_root / "nk_tracking" / "quality_baseline.json"
    for cand in (staging_b, prod_b):
        try:
            b_stat = os.stat(cand)
            self_obj._cached_baseline_stat = (cand, b_stat)
            return cand, b_stat
        except OSError:
            continue
    return None, None


def _match_cached_baseline(
    cached: Optional[Dict[str, Any]], baseline_path: Path, b_stat: Any
) -> Optional[Dict[str, Any]]:
    if cached is None:
        return None
    cached_b_meta = cached.get("baseline_stat")
    cached_b_chk = cached.get("checks", {}).get("quality_baseline")
    ok = (
        isinstance(cached_b_meta, list)
        and len(cached_b_meta) == 3
        and cached_b_meta[0] == str(baseline_path)
        and int(cached_b_meta[1]) == b_stat.st_mtime_ns
        and int(cached_b_meta[2]) == b_stat.st_size
        and isinstance(cached_b_chk, dict)
    )
    if ok:
        import copy

        return copy.deepcopy(cached_b_chk)
    return None


def _extract_baseline_pct(data: Dict[str, Any], metrics: Dict[str, Any]) -> float:
    raw_pct = metrics.get("unit_tests_pass_pct")
    if isinstance(raw_pct, dict) and "value" in raw_pct:
        return float(raw_pct["value"])
    if isinstance(raw_pct, (int, float)):
        return float(raw_pct)
    for key in ("pass_rate_pct", "pass_rate"):
        if data.get(key) is not None:
            return float(data[key])
    return 0.0


def _extract_baseline_total(data: Dict[str, Any], metrics: Dict[str, Any]) -> int:
    raw_tot = metrics.get("unit_tests_total") or metrics.get("total_golden_tests")
    if isinstance(raw_tot, dict) and "value" in raw_tot:
        return int(raw_tot["value"])
    if isinstance(raw_tot, (int, float)):
        return int(raw_tot)
    return int(data.get("total_tests") or data.get("golden_tests_count") or data.get("passed_tests") or 0)


def verify_baseline(
    self_obj: Any, cached: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Verifica che quality_baseline.json esista e abbia pass rate pari a 100%."""
    baseline_path, b_stat = _find_baseline_stat(self_obj)
    if baseline_path is None or b_stat is None:
        return {"passed": False, "details": "quality_baseline.json missing."}
    if (hit := _match_cached_baseline(cached, baseline_path, b_stat)) is not None:
        return hit
    try:
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
        metrics = data.get("metrics", {}) if isinstance(data.get("metrics"), dict) else {}
        unit_pass = _extract_baseline_pct(data, metrics)
        total_tests = _extract_baseline_total(data, metrics)
        return {
            "passed": unit_pass >= 100.0,
            "unit_pass_pct": unit_pass,
            "total_tests": total_tests,
            "details": f"Baseline pass rate: {unit_pass}%",
        }
    except Exception as exc:
        return {"passed": False, "details": str(exc)}
