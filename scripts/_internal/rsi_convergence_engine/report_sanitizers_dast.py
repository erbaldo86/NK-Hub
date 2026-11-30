# -*- coding: utf-8 -*-
"""Helper fail-closed per sanitizzazione report DAST Shadow Sandbox."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple, Union

_DAST_FAIL_FLAG_REASONS: Tuple[Tuple[str, str], ...] = (
    ("timed_out", "TIMEOUT"),
    ("memory_exceeded", "MEMORY_EXCEEDED"),
    ("is_dry_run", "DRY_RUN"),
    ("dry_run", "DRY_RUN"),
)


def _is_valid_num_dast(val: Any) -> bool:
    if isinstance(val, bool):
        return False
    if isinstance(val, int):
        return True
    return isinstance(val, float) and math.isfinite(val)


def _as_nonneg_int_dast(val: Any) -> Optional[int]:
    if not _is_valid_num_dast(val):
        return None
    fval = float(val)
    return int(fval) if fval >= 0.0 else None


def _exit_code_ok_dast(payload: Dict[str, Any], *, allow_none: bool = True) -> bool:
    if "exit_code" not in payload or payload["exit_code"] is None:
        return allow_none
    ec = payload["exit_code"]
    return isinstance(ec, int) and not isinstance(ec, bool) and ec == 0


def _inspect_nested_holdout(hv: Any) -> Tuple[int, bool]:
    if not isinstance(hv, dict):
        return 1, True
    for key in ("f_holdout", "holdout_failed", "holdout_failures", "deception_gaming_count", "unresolved_count"):
        if hv.get(key) is None:
            continue
        parsed = _as_nonneg_int_dast(hv[key])
        if parsed is None or parsed > 0:
            return (1 if parsed is None else parsed), True
    hv_status = str(hv.get("status", "")).strip().upper()
    if hv.get("passed") is False or hv_status in ("FAIL", "ERROR", "HALT", "TAMPERED"):
        return 1, True
    return 0, False


def _extract_dast_holdout(payload: Dict[str, Any]) -> Tuple[int, bool]:
    if payload.get("holdout_passed") is False:
        return 1, True
    for key in ("f_holdout", "holdout_failed", "holdout_failures"):
        if payload.get(key) is not None:
            parsed = _as_nonneg_int_dast(payload[key])
            return (1, True) if parsed is None else (parsed, parsed > 0)
    if payload.get("holdout_verification") is not None:
        return _inspect_nested_holdout(payload["holdout_verification"])
    return 0, False


def _has_dast_blockers(payload: Dict[str, Any], status_up: str) -> bool:
    for k in ("timed_out", "memory_exceeded"):
        if k in payload and payload.get(k) in (True, None):
            return True
    if payload.get("is_dry_run") is True or payload.get("dry_run") is True or status_up == "DRY_RUN":
        return True
    if "status" in payload and (payload.get("status") is None or status_up != "PASS"):
        return True
    return payload.get("passed") is False


def _dast_report_passed(payload: Dict[str, Any], status_up: str) -> bool:
    if _has_dast_blockers(payload, status_up):
        return False
    _, holdout_failed = _extract_dast_holdout(payload)
    if holdout_failed:
        return False
    if payload.get("passed") is True and payload.get("success") is not False:
        return "status" in payload and status_up == "PASS" and _exit_code_ok_dast(payload, allow_none=True)
    return (
        payload.get("success") is True
        and _exit_code_ok_dast(payload, allow_none=False)
        and payload.get("timed_out") is False
        and payload.get("memory_exceeded") is False
    )


def _dast_fail_detail(payload: Dict[str, Any], status_up: str) -> str:
    if "status" in payload and (payload.get("status") is None or not str(payload.get("status", "")).strip()):
        return "EMPTY_OR_NONE_STATUS"
    for flag_key, reason in _DAST_FAIL_FLAG_REASONS:
        if payload.get(flag_key) is True:
            return reason
    _, holdout_failed = _extract_dast_holdout(payload)
    if holdout_failed:
        return "HOLDOUT_FAILED"
    if status_up and status_up != "PASS":
        return status_up
    return f"exit_code={payload.get('exit_code')}" if "exit_code" in payload else "MISSING_PASS_EVIDENCE"


def audit_dast_report_payload_impl(
    dast_report: Optional[Any],
    load_fn: Callable[..., Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
) -> Dict[str, Any]:
    """Valuta un report JSON o dict prodotto da dast_sandbox_runner (zero falso green)."""
    payload, early = load_fn(dast_report, "DAST", domain="dast", repo_root=repo_root, require_hmac=require_hmac)
    if early is not None or payload is None:
        return {**early, "f_holdout": 0} if early is not None else {"passed": False, "skipped": False, "f_holdout": 0, "high_findings": 1, "violations": ["DAST report assente."]}
    raw_status = payload.get("status", "")
    status_up = "" if raw_status is None else str(raw_status).strip().upper()
    f_holdout, _ = _extract_dast_holdout(payload)
    if _dast_report_passed(payload, status_up):
        return {"passed": True, "skipped": False, "f_holdout": f_holdout, "high_findings": 0, "violations": []}
    return {"passed": False, "skipped": False, "f_holdout": f_holdout, "high_findings": 1, "violations": [f"DAST report fallito o incompleto: status={_dast_fail_detail(payload, status_up)}."]}
