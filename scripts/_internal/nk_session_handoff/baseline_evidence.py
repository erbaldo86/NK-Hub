# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib quality_baseline.json metric parsers and live pytest artifact readers.
"""Parser metriche quality_baseline.json e lettori artefatti pytest live per nk_session_handoff."""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.nvme_storage_guards import repo_path_hash12

_METRIC_TEST_KEYS = ("unit_tests_total", "total_golden_tests", "tests_total", "tests_passed")
_FLAT_TEST_KEYS = (
    "total_tests",
    "golden_tests_count",
    "unit_tests_total",
    "tests_total",
    "passed_tests",
    "tests_passed",
)


def is_finite_number(val: Any) -> bool:
    """Restituisce True se val e un intero/float finito (esclusi booleani)."""
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def extract_pass_rate_from_baseline(metrics: Dict[str, Any], data: Dict[str, Any]) -> float:
    """Estrae unit_tests_pass_pct o pass_rate da un dizionario baseline."""
    rp = metrics.get("unit_tests_pass_pct")
    if isinstance(rp, dict):
        pv = rp.get("value")
    elif is_finite_number(rp):
        pv = rp
    else:
        pv = next(
            (data[k] for k in ("pass_rate_pct", "pass_rate") if data.get(k) is not None), 100.0
        )
    return float(pv) if is_finite_number(pv) else 100.0


def extract_baseline_pair(data: Dict[str, Any]) -> Tuple[Optional[int], float]:
    """Estrae (tests_count, pass_rate_pct) da un dizionario quality_baseline.json."""
    if not data:
        return None, 100.0
    metrics = data.get("metrics", {}) if isinstance(data.get("metrics"), dict) else {}
    tot_v: Any = next(
        (
            (rt.get("value") if isinstance(rt, dict) else rt)
            for k in _METRIC_TEST_KEYS
            if (rt := metrics.get(k)) is not None
        ),
        None,
    )
    if tot_v is None:
        tot_v = next((data.get(k) for k in _FLAT_TEST_KEYS if data.get(k) is not None), None)
    tot_i = int(tot_v) if (is_finite_number(tot_v) and int(tot_v) >= 0) else None
    return tot_i, extract_pass_rate_from_baseline(metrics, data)


def is_nonbool_int(val: Any) -> bool:
    """Restituisce True solo per interi stretti (esclusi booleani)."""
    return isinstance(val, int) and not isinstance(val, bool)


def build_pytest_artifact_candidates(
    repo_res: Path, sess_dir: Optional[Path]
) -> Tuple[List[Path], Set[Path]]:
    """Costruisce la lista ordinata di candidati artefatto pytest live e il set condiviso."""
    cands: List[Path] = (
        [
            sess_dir / n
            for n in ("pytest_iso_last.json", "pytest_result.json", "live_pytest_result.json")
        ]
        if sess_dir is not None
        else []
    )
    diag_env = os.environ.get("NK_DIAGNOSTICS_DIR", "").strip()
    diag_dir = Path(diag_env) if diag_env else (Path(tempfile.gettempdir()) / "nk_diagnostics")
    diag_repo_last = diag_dir / f"pytest_iso_last_{repo_path_hash12(repo_res)}.json"
    diag_last = diag_dir / "pytest_iso_last.json"
    cands.extend(
        [
            repo_res / "nk_tracking" / "diagnostics" / "pytest_iso_last.json",
            diag_repo_last,
            diag_last,
        ]
    )
    return cands, {diag_repo_last, diag_last}


def extract_passing_pytest_count(data: Any, repo_name: str) -> Optional[int]:
    """Estrae il conteggio test passati da un artefatto pytest JSON valido e verde."""
    if not isinstance(data, dict):
        return None
    if data.get("mirror_dir") and Path(str(data["mirror_dir"])).name != repo_name:
        return None
    rc, passed = data.get("exit_code"), data.get("passed")
    ok = (
        is_nonbool_int(rc)
        and rc == 0
        and is_nonbool_int(passed)
        and passed > 0
        and data.get("failed", 0) == 0
        and data.get("errors", 0) == 0
        and data.get("success") is True
    )
    return int(passed) if ok else None


def try_read_live_pytest_artifact(
    cand: Path, is_diag_shared: bool, sess_start_ns: int, repo_name: str
) -> Optional[int]:
    """Legge un singolo artefatto pytest live rispettando il filtro mtime di sessione."""
    try:
        if not cand.is_file():
            return None
        if is_diag_shared and (sess_start_ns <= 0 or cand.stat().st_mtime_ns < sess_start_ns):
            return None
        return extract_passing_pytest_count(json.loads(cand.read_text(encoding="utf-8")), repo_name)
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        return None


def read_disk_baseline_fallback(repo_res: Path) -> Optional[Tuple[int, float]]:
    """Legge quality_baseline.json da .staging/ o produzione come fallback non verificato."""
    for b_cand in (
        repo_res / ".staging" / "nk_tracking" / "quality_baseline.json",
        repo_res / "nk_tracking" / "quality_baseline.json",
    ):
        try:
            if not b_cand.is_file():
                continue
            b_data = json.loads(b_cand.read_text(encoding="utf-8"))
            if isinstance(b_data, dict):
                tot_i, pass_f = extract_baseline_pair(b_data)
                if tot_i is not None:
                    return tot_i, pass_f
        except (OSError, UnicodeDecodeError, ValueError, TypeError, OverflowError):
            continue
    return None


__all__ = [
    "build_pytest_artifact_candidates",
    "extract_baseline_pair",
    "extract_pass_rate_from_baseline",
    "extract_passing_pytest_count",
    "is_finite_number",
    "is_nonbool_int",
    "read_disk_baseline_fallback",
    "try_read_live_pytest_artifact",
]
