# -*- coding: utf-8 -*-
# [ROLE]: Baseline CAS mutex, governance ratchet-down auth, and threshold sync helpers.
"""CAS/mutex quality_baseline.json, autorizzazione token governance e sincronizzazione soglie."""

from __future__ import annotations

import hashlib
import hmac
import math
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.quality_baseline_manager import (
    LEAN_KERNEL_PYTEST_DURATION_CEIL,
    LOWER_IS_BETTER_KEYS,
    MAX_PYTEST_COVERAGE_DURATION_CEIL,
    MAX_PYTEST_DURATION_CEIL,
    SCHEMA_VERSION_V4_1,
    SCHEMA_VERSION_V4_2,
    SCHEMA_VERSION_V4_3,
    V4_2_PYTEST_DURATION_CEIL,
    _resolve_workspace_root_from_baseline,
    parse_schema_version_tuple,
)
from _internal.quality_baseline_manager.profile_bounds import SCHEMA_VERSION_V5_0
from _internal.quality_baseline_manager.ratchet_helpers import _RATCHET_DOWN_COVERAGE_KEYS

BASELINE_CAS_CONFLICT: str = "BASELINE_CAS_CONFLICT"


def compute_baseline_file_sha256(baseline_path: Union[str, Path]) -> str:
    """Calcola SHA-256 grezzo di quality_baseline.json o string vuota se assente."""
    target = Path(baseline_path)
    if is_reparse_entry(target) or is_reparse_entry(target.parent):
        raise OSError(f"Reparse point vietato su {target}")
    if not target.exists():
        return ""
    if not target.is_file():
        raise OSError(f"Baseline path non regolare: {target}")
    return hashlib.sha256(target.read_bytes()).hexdigest()


def baseline_mutex(baseline_path: Union[str, Path], *, wait_ms: int = 5000) -> FailClosedNamedMutex:
    """Restituisce il mutex Win32 dedicato Local\\NK_QualityBaseline_<repo12>."""
    ws_root = _resolve_workspace_root_from_baseline(str(baseline_path))
    return FailClosedNamedMutex(
        f"Local\\NK_QualityBaseline_{repo_path_hash12(ws_root)}", wait_ms=wait_ms
    )


def check_baseline_cas(
    baseline_path: Union[str, Path],
    expected_baseline_sha256: Optional[str],
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Verifica Compare-And-Swap su quality_baseline.json prima di aggiornare in produzione."""
    actual_sha = compute_baseline_file_sha256(baseline_path)
    if expected_baseline_sha256 is None:
        return True, actual_sha, None
    exp_clean = str(expected_baseline_sha256).strip().lower()
    if actual_sha and exp_clean and hmac.compare_digest(actual_sha.lower(), exp_clean):
        return True, actual_sha, None
    msg = (
        f"{BASELINE_CAS_CONFLICT}: quality_baseline.json modificato concorrentemente "
        f"(atteso={exp_clean or '<empty>'}, attuale={actual_sha or '<missing>'})."
    )
    err_payload: Dict[str, Any] = {
        "status": "REJECTED",
        "verdict": "FAIL",
        "error_code": BASELINE_CAS_CONFLICT,
        "expected_baseline_sha256": exp_clean,
        "actual_baseline_sha256": actual_sha,
        "message": msg,
        "regressions": [
            {
                "metric": "__baseline_cas__",
                "baseline_value": exp_clean,
                "current_value": actual_sha,
                "error_code": BASELINE_CAS_CONFLICT,
                "message": msg,
            }
        ],
    }
    return False, actual_sha, err_payload


def _authorize_ratchet_down_governance(
    allow_ratchet_down: bool,
    reason: Optional[str],
    governance_token: Optional[str],
    require_governance_auth: bool,
    *,
    consume_nonce: bool = True,
    baseline_path: Optional[str] = None,
) -> Optional[dict]:
    """Verifica token HMAC governance su ratchet-down quando richiesto da CLI o parametro."""
    if not allow_ratchet_down or (not require_governance_auth and governance_token is None):
        return None
    eff_tok = (
        os.environ.get("NK_GOVERNANCE_TOKEN") if governance_token is None else governance_token
    )
    if not str(eff_tok or "").strip():
        return {
            "status": "REJECTED",
            "verdict": "FAIL",
            "message": (
                "Errore: --governance-token obbligatorio quando si utilizza --allow-ratchet-down."
            ),
            "regressions": [],
        }
    try:
        from _internal.nk_common.governance_token import (
            GovernanceTokenError,
            verify_governance_token,
        )
    except ImportError:
        from scripts._internal.nk_common.governance_token import (
            GovernanceTokenError,
            verify_governance_token,
        )  # type: ignore[no-redef]
    eff_root: Optional[Path] = None
    if baseline_path:
        bl_p = Path(baseline_path).resolve()
        eff_root = bl_p.parent.parent if bl_p.parent.name == "nk_tracking" else bl_p.parent
    try:
        verify_governance_token(eff_tok, reason, consume_nonce=consume_nonce, repo_root=eff_root)
    except GovernanceTokenError as exc:
        return {
            "status": "REJECTED",
            "verdict": "FAIL",
            "message": f"Governance token non valido per ratchet-down: {exc}",
            "regressions": [],
        }
    return None


def _sync_recalibrated_threshold_min(
    entry: Dict[str, Any],
    metric_key: str,
    raw_val: Any,
    min_comb_floor: float,
    min_branch_floor: float,
) -> None:
    """Aggiorna threshold_min su allow_ratchet_down per evitare fail al check successivo."""
    if (
        not isinstance(raw_val, (int, float))
        or isinstance(raw_val, bool)
        or not math.isfinite(float(raw_val))
    ):
        return
    if "threshold_min" not in entry or metric_key not in _RATCHET_DOWN_COVERAGE_KEYS:
        return
    floor = (
        min_branch_floor
        if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct")
        else min_comb_floor
    )
    entry["threshold_min"] = round(max(floor, float(raw_val) - 1.0), 2)


def _ratchet_up_threshold_min(entry: Dict[str, Any], metric_key: str, raw_val: Any) -> None:
    """Innalza monotonicamente threshold_min su --update positivo senza abbassarlo."""
    if (
        not isinstance(raw_val, (int, float))
        or isinstance(raw_val, bool)
        or not math.isfinite(float(raw_val))
    ):
        return
    if metric_key in LOWER_IS_BETTER_KEYS or "threshold_min" not in entry:
        return
    old_t = entry.get("threshold_min")
    if (
        isinstance(old_t, (int, float))
        and not isinstance(old_t, bool)
        and math.isfinite(float(old_t))
        and float(raw_val) > float(old_t)
    ):
        entry["threshold_min"] = float(raw_val) if isinstance(raw_val, float) else int(raw_val)


def _target_v4_duration_ceil(schema_version: Any) -> float:
    return (
        V4_2_PYTEST_DURATION_CEIL
        if parse_schema_version_tuple(schema_version, (4, 0)) >= (4, 2)
        else LEAN_KERNEL_PYTEST_DURATION_CEIL
    )


def _is_default_or_unset_v4_cap(cur_t: float, ceil: float) -> bool:
    return cur_t <= 0.0 or (
        ceil == V4_2_PYTEST_DURATION_CEIL
        and math.isclose(cur_t, LEAN_KERNEL_PYTEST_DURATION_CEIL, abs_tol=1e-9)
    )


def _clamp_v4_duration_max(cur_t: float, *, schema_version: Any = 4) -> float:
    ceil = _target_v4_duration_ceil(schema_version)
    return ceil if _is_default_or_unset_v4_cap(cur_t, ceil) else min(cur_t, ceil)


def _read_finite_threshold_max(entry: Dict[str, Any]) -> float:
    raw_t = entry.get("threshold_max")
    return (
        float(raw_t)
        if isinstance(raw_t, (int, float))
        and not isinstance(raw_t, bool)
        and math.isfinite(float(raw_t))
        else 0.0
    )


def _sync_duration_threshold_max(
    entry: Dict[str, Any], metric_key: str, *, schema_v4_lean: bool = False, schema_version: Any = 4
) -> None:
    """
    Imposta e preserva threshold_max >= 60.0 su coverage e budget pytest_duration_s (25.0s / 60.0s
    v4.2).
    """
    if metric_key == "pytest_coverage_duration_s":
        entry["threshold_max"] = max(
            _read_finite_threshold_max(entry), MAX_PYTEST_COVERAGE_DURATION_CEIL
        )
    elif metric_key == "pytest_duration_s" and "threshold_max" in entry:
        cur_t = _read_finite_threshold_max(entry)
        entry["threshold_max"] = (
            _clamp_v4_duration_max(cur_t, schema_version=schema_version)
            if schema_v4_lean
            else max(cur_t, MAX_PYTEST_DURATION_CEIL)
        )


def _resolve_write_schema_version(sv_tuple: Tuple[int, int]) -> Union[int, str]:
    if sv_tuple >= (5, 0):
        return SCHEMA_VERSION_V5_0
    if sv_tuple >= (4, 3):
        return SCHEMA_VERSION_V4_3
    if sv_tuple >= (4, 2):
        return SCHEMA_VERSION_V4_2
    return SCHEMA_VERSION_V4_1 if sv_tuple >= (4, 1) else sv_tuple[0]


__all__ = [
    "BASELINE_CAS_CONFLICT",
    "_authorize_ratchet_down_governance",
    "_clamp_v4_duration_max",
    "_is_default_or_unset_v4_cap",
    "_ratchet_up_threshold_min",
    "_read_finite_threshold_max",
    "_resolve_write_schema_version",
    "_sync_duration_threshold_max",
    "_sync_recalibrated_threshold_min",
    "_target_v4_duration_ceil",
    "baseline_mutex",
    "check_baseline_cas",
    "compute_baseline_file_sha256",
]
