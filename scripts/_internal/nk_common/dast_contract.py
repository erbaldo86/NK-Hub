# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib (-I -S) fail-closed SSOT validator for tri-state DAST sandbox reports.
"""SSOT pure stdlib (-I -S) per validazione fail-closed report DAST tri-stato."""

from __future__ import annotations

import math
import os
from typing import Any, Mapping, Optional, Tuple

CORE_DAST_PROBES = frozenset(("ast_guard", "pytest", "holdout_verification"))
OPTIONAL_DAST_PROBES = frozenset(("frontend", "appsec", "browser_e2e"))
UNVERIFIED_SUB_STATUSES = frozenset(("UNVERIFIED", "TOOL_MISSING"))
UNVERIFIED_SUB_REASONS = frozenset(("TOOL_MISSING", "OFFLINE", "0_TARGETS"))
VALID_SANDBOX_PROFILES = frozenset(("builder", "evaluator"))
BLOCKED_SANDBOX_STATUSES = frozenset(
    (
        "FAIL",
        "FAILED",
        "ERROR",
        "EXPLOIT_CONFIRMED",
        "TIMEOUT",
        "TIMED_OUT",
        "OOM",
        "UNMEASURED",
        "UNVERIFIED",
        "HALT",
        "TAMPERED",
    )
)
POSITIVE_SANDBOX_STATUSES = frozenset(
    (
        "PASS",
        "PASSED",
        "OK",
        "CLEAN",
        "VERIFIED",
        "CONVERGED_OPTIMAL",
        "PASS_WITH_UNVERIFIED",
    )
)
POSITIVE_SANDBOX_OUTCOMES = frozenset(
    ("PASS", "PASSED", "OK", "CLEAN", "BENIGN", "SAFE", "NO_EXPLOIT")
)
_HOLDOUT_COUNT_KEYS = ("f_holdout", "holdout_failed", "holdout_failures")
_NESTED_HOLDOUT_COUNT_KEYS = (*_HOLDOUT_COUNT_KEYS, "deception_gaming_count", "unresolved_count")


def is_strict_ci_effective(payload: Mapping[str, Any], strict_ci: bool = False) -> bool:
    """True se la validazione strict CI e attiva via flag, payload o env."""
    return bool(
        strict_ci
        or payload.get("strict_ci") is True
        or os.environ.get("NK_STRICT_CI", "").strip() == "1"
    )


def is_zero_finite_number(val: Any) -> bool:
    """True solo per int/float finito esattamente pari a zero (esclusi bool)."""
    return (
        not isinstance(val, bool)
        and isinstance(val, (int, float))
        and math.isfinite(float(val))
        and float(val) == 0.0
    )


def parse_nonneg_int(val: Any) -> Optional[int]:
    """Parsa un numero finito >= 0 rifiutando bool e valori non finiti."""
    if isinstance(val, bool):
        return None
    if not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        return None
    fval = float(val)
    return int(fval) if fval >= 0.0 else None


def _mapping_has_dry_run(obj: Mapping[str, Any]) -> bool:
    if obj.get("dry_run", False) is not False or obj.get("is_dry_run", False) is not False:
        return True
    if (
        "DRY_RUN" in str(obj.get("status") or "").upper()
        or "DRY_RUN" in str(obj.get("outcome") or "").upper()
    ):
        return True
    return str(obj.get("mode") or "").strip().lower() == "dry_run"


def has_nested_dry_run_flag(obj: Any) -> bool:
    """Rileva ricorsivamente qualsiasi flag/status dry-run in mapping o sequenze."""
    if isinstance(obj, Mapping):
        return _mapping_has_dry_run(obj) or any(has_nested_dry_run_flag(v) for v in obj.values())
    return isinstance(obj, (list, tuple)) and any(has_nested_dry_run_flag(v) for v in obj)


def _check_holdout_counts(
    mapping: Mapping[str, Any], keys: Tuple[str, ...], prefix: str
) -> Tuple[int, Optional[str]]:
    for key in keys:
        if mapping.get(key) is None:
            continue
        parsed = parse_nonneg_int(mapping[key])
        if parsed is None:
            return 1, f"{prefix}{key} non valido ({mapping[key]!r})"
        if parsed > 0:
            return parsed, f"{prefix}{key} != 0 ({parsed})"
    return 0, None


def _validate_nested_holdout_dict(hv: Any, *, require_executed: bool) -> Tuple[int, Optional[str]]:
    if not isinstance(hv, dict) or not hv:
        return 1, "dast holdout_verification mancante o vuoto"
    if has_nested_dry_run_flag(hv):
        return 1, "dast holdout_verification in dry-run"
    if bool(hv.get("mismatches")) or bool(hv.get("errors")):
        return 1, "dast holdout_verification contiene mismatches o errors"
    cnt, cnt_err = _check_holdout_counts(
        hv, _NESTED_HOLDOUT_COUNT_KEYS, "dast holdout_verification."
    )
    if cnt_err is not None:
        return cnt, cnt_err
    hv_st = str(hv.get("status") or "").strip().upper()
    if hv.get("passed") is not True or hv_st in BLOCKED_SANDBOX_STATUSES:
        return 1, f"dast holdout_verification non superato (status={hv_st or 'MISSING'})"
    if require_executed and hv.get("executed") is not True:
        return 1, "dast holdout_verification.executed != True"
    if not require_executed and hv.get("executed") is False:
        return 1, "dast holdout_verification.executed == False"
    return 0, None


def extract_holdout_status(
    payload: Mapping[str, Any], *, require_evaluator_holdout: bool = False
) -> Tuple[int, Optional[str]]:
    """Valida invarianti holdout top-level e nested; restituisce (f_holdout, errore_o_None)."""
    if payload.get("holdout_passed") is False:
        return 1, "dast holdout_passed == False"
    cnt, cnt_err = _check_holdout_counts(payload, _HOLDOUT_COUNT_KEYS, "dast ")
    if cnt_err is not None:
        return cnt, cnt_err
    hv = payload.get("holdout_verification")
    if require_evaluator_holdout:
        if str(payload.get("profile") or "").strip().lower() != "evaluator":
            return 1, "dast richiede profile=='evaluator'"
        if payload.get("holdout_passed") is not True or not is_zero_finite_number(
            payload.get("f_holdout")
        ):
            return 1, "dast richiede holdout_passed=True e f_holdout==0"
        return _validate_nested_holdout_dict(hv, require_executed=True)
    if hv is not None:
        return _validate_nested_holdout_dict(hv, require_executed=False)
    return 0, None


def validate_unverified_probes(
    payload: Mapping[str, Any], *, eff_strict: bool, status_up: str
) -> Optional[str]:
    """Valida la lista unverified_probes in modalita fail-closed (case-insensitive)."""
    if status_up == "PASS_WITH_UNVERIFIED" and eff_strict:
        return "dast PASS_WITH_UNVERIFIED rifiutato con strict_ci=True"
    unv = payload.get("unverified_probes")
    if unv is None:
        return None
    if not isinstance(unv, list):
        return "dast unverified_probes non valido"
    for item in unv:
        if not isinstance(item, str) or not (norm := item.strip().lower()):
            return f"dast unverified_probes voce non valida: {item!r}"
        if eff_strict:
            return f"dast unverified_probes rifiutati con strict_ci=True: {norm}"
        if status_up != "PASS_WITH_UNVERIFIED":
            return f"dast status={status_up or 'MISSING'} incompatibile con unverified_probes"
        if norm in CORE_DAST_PROBES or norm not in OPTIONAL_DAST_PROBES:
            return f"dast probe non consentito in unverified_probes: {norm}"
    return None


def _is_allowed_unverified_subreport(
    name: str, sub: Mapping[str, Any], *, eff_strict: bool, status_up: str
) -> bool:
    if (
        name not in OPTIONAL_DAST_PROBES
        or sub.get("passed") is not None
        or eff_strict
        or status_up != "PASS_WITH_UNVERIFIED"
    ):
        return False
    st_up = str(sub.get("status") or "").strip().upper()
    rs_up = str(sub.get("reason") or "").strip().upper()
    return st_up in UNVERIFIED_SUB_STATUSES or rs_up in UNVERIFIED_SUB_REASONS


def _check_ast_guard_violations(sub: Mapping[str, Any]) -> Optional[str]:
    if "violations" not in sub or sub["violations"] is None:
        return None
    viols = sub["violations"]
    if isinstance(viols, bool) or not isinstance(viols, int) or viols != 0:
        return f"dast ast_guard violations != 0 ({viols!r})"
    return None


def validate_dast_subreport(
    name: str,
    sub: Any,
    *,
    eff_strict: bool,
    status_up: str,
    require_executed: bool = False,
) -> Optional[str]:
    """Valida un singolo sotto-report DAST rifiutando dict vuoti, FAIL o UNVERIFIED indebiti."""
    if not isinstance(sub, dict) or not sub or has_nested_dry_run_flag(sub):
        return f"dast sotto-report {name} mancante, vuoto o dry-run"
    if _is_allowed_unverified_subreport(name, sub, eff_strict=eff_strict, status_up=status_up):
        return None
    st_up = str(sub.get("status") or "").strip().upper()
    if sub.get("passed") is not True or st_up in BLOCKED_SANDBOX_STATUSES:
        return f"dast sotto-report {name} fallito o incompleto"
    if (require_executed and sub.get("executed") is not True) or (
        not require_executed and sub.get("executed") is False
    ):
        return f"dast sotto-report {name} non eseguito"
    return _check_ast_guard_violations(sub) if name == "ast_guard" else None


def _check_common_runtime(payload: Mapping[str, Any]) -> Optional[str]:
    if payload.get("sandbox_cleaned") is False:
        return "dast sandbox_cleaned == False"
    if payload.get("timed_out") is True or payload.get("memory_exceeded") is True:
        return "dast timed_out o memory_exceeded attivo"
    if "exit_code" in payload and payload["exit_code"] is not None:
        rc = payload["exit_code"]
        if isinstance(rc, bool) or not isinstance(rc, int) or rc != 0:
            return f"dast exit_code != 0 ({rc!r})"
    return None


def _validate_subreports(
    payload: Mapping[str, Any],
    *,
    eff_strict: bool,
    status_up: str,
    required_core: bool,
) -> Optional[str]:
    keys = OPTIONAL_DAST_PROBES if required_core else ("ast_guard", "pytest", *OPTIONAL_DAST_PROBES)
    if required_core:
        for sub_k in ("ast_guard", "pytest"):
            if sub_err := validate_dast_subreport(
                sub_k,
                payload.get(sub_k),
                eff_strict=eff_strict,
                status_up=status_up,
                require_executed=True,
            ):
                return sub_err
    for opt_k in keys:
        if payload.get(opt_k) is not None and (
            opt_err := validate_dast_subreport(
                opt_k, payload[opt_k], eff_strict=eff_strict, status_up=status_up
            )
        ):
            return opt_err
    return None


def _validate_common_tail(
    payload: Mapping[str, Any],
    *,
    eff_strict: bool,
    status_up: str,
    require_evaluator_holdout: bool,
    required_core_subs: bool,
) -> Tuple[bool, int, Optional[str]]:
    f_ho, ho_err = extract_holdout_status(
        payload, require_evaluator_holdout=require_evaluator_holdout
    )
    if ho_err:
        return False, f_ho, ho_err
    if unv_err := validate_unverified_probes(payload, eff_strict=eff_strict, status_up=status_up):
        return False, f_ho, unv_err
    if sub_err := _validate_subreports(
        payload, eff_strict=eff_strict, status_up=status_up, required_core=required_core_subs
    ):
        return False, f_ho, sub_err
    return True, f_ho, None


def _validate_broker_mode(
    payload: Mapping[str, Any], *, eff_strict: bool, status_up: str
) -> Tuple[bool, int, Optional[str]]:
    if has_nested_dry_run_flag(payload):
        return False, 1, "dast report in modalita dry-run"
    allowed = ("PASS",) if eff_strict else ("PASS", "PASS_WITH_UNVERIFIED")
    if status_up not in allowed or payload.get("passed") is not True:
        return False, 1, f"dast report non PASS (status={status_up or 'MISSING'})"
    if "sandbox_cleaned" in payload and payload.get("sandbox_cleaned") is not True:
        return False, 1, "dast sandbox_cleaned != True"
    for pos_k in ("dast_passed", "success"):
        if pos_k in payload and payload[pos_k] is not True:
            return False, 1, f"dast {pos_k} != True"
    return _validate_common_tail(
        payload,
        eff_strict=eff_strict,
        status_up=status_up,
        require_evaluator_holdout=True,
        required_core_subs=True,
    )


def _is_explicit_bool_fail(payload: Mapping[str, Any]) -> bool:
    return (
        payload.get("passed") is False
        or payload.get("dast_passed") is False
        or payload.get("success") is False
    )


def _check_sandbox_2pc_blocks(
    payload: Mapping[str, Any], status_up: str, outcome_up: str, *, eff_strict: bool = False
) -> Optional[str]:
    if _mapping_has_dry_run(payload):
        return "dast report sandbox in modalita dry-run"
    if (
        "profile" in payload
        and str(payload.get("profile") or "").strip().lower() not in VALID_SANDBOX_PROFILES
    ):
        return f"dast profile non valido: {payload.get('profile')!r}"
    if _is_explicit_bool_fail(payload):
        return "dast report sandbox fallito"
    if eff_strict and "PASS_WITH_UNVERIFIED" in (status_up, outcome_up):
        return "dast PASS_WITH_UNVERIFIED vietato con strict_ci=True"
    if status_up in BLOCKED_SANDBOX_STATUSES or outcome_up in BLOCKED_SANDBOX_STATUSES:
        return f"dast status o outcome bloccato ({status_up or outcome_up})"
    return None


def _has_sandbox_2pc_positive(payload: Mapping[str, Any], status_up: str, outcome_up: str) -> bool:
    pos = (
        payload.get("passed") is True
        or payload.get("dast_passed") is True
        or payload.get("success") is True
    )
    return pos or status_up in POSITIVE_SANDBOX_STATUSES or outcome_up in POSITIVE_SANDBOX_OUTCOMES


def _validate_sandbox_2pc_mode(
    payload: Mapping[str, Any], *, eff_strict: bool, status_up: str
) -> Tuple[bool, int, Optional[str]]:
    outcome_up = str(payload.get("outcome") or "").strip().upper()
    if err := _check_sandbox_2pc_blocks(payload, status_up, outcome_up, eff_strict=eff_strict):
        return False, 1, err
    if not _has_sandbox_2pc_positive(payload, status_up, outcome_up):
        return False, 1, f"dast verdetto positivo assente (status={status_up or 'MISSING'})"
    return _validate_common_tail(
        payload,
        eff_strict=eff_strict,
        status_up=status_up,
        require_evaluator_holdout=False,
        required_core_subs=False,
    )


def _check_rsi_top_errors(
    payload: Mapping[str, Any], status_up: str, allowed: Tuple[str, ...]
) -> Optional[str]:
    if payload.get("timed_out") in (True, None) and "timed_out" in payload:
        return "dast timed_out/memory_exceeded non valido"
    if payload.get("memory_exceeded") in (True, None) and "memory_exceeded" in payload:
        return "dast timed_out/memory_exceeded non valido"
    if (
        payload.get("is_dry_run") is True
        or payload.get("dry_run") is True
        or status_up == "DRY_RUN"
    ):
        return "dast DRY_RUN non consentito"
    if "status" in payload and (payload.get("status") is None or status_up not in allowed):
        return f"dast status non consentito ({status_up or 'EMPTY'})"
    return "dast passed == False" if payload.get("passed") is False else None


def _has_rsi_positive_evidence(
    payload: Mapping[str, Any], status_up: str, allowed: Tuple[str, ...]
) -> bool:
    pos_passed = (
        payload.get("passed") is True
        and payload.get("success") is not False
        and "status" in payload
        and status_up in allowed
    )
    pos_succ = (
        payload.get("success") is True
        and payload.get("timed_out") is False
        and payload.get("memory_exceeded") is False
        and payload.get("exit_code") == 0
    )
    return pos_passed or pos_succ


def _validate_rsi_sanitizer_mode(
    payload: Mapping[str, Any], *, eff_strict: bool, status_up: str
) -> Tuple[bool, int, Optional[str]]:
    allowed = ("PASS",) if eff_strict else ("PASS", "PASS_WITH_UNVERIFIED")
    if err := _check_rsi_top_errors(payload, status_up, allowed):
        return False, 1, err
    if not _has_rsi_positive_evidence(payload, status_up, allowed):
        return False, 1, f"dast privo di evidenza pass valida (status={status_up or 'MISSING'})"
    return _validate_common_tail(
        payload,
        eff_strict=eff_strict,
        status_up=status_up,
        require_evaluator_holdout=False,
        required_core_subs=False,
    )


def validate_dast_subreports_only(payload: Mapping[str, Any], *, strict_ci: bool = False) -> bool:
    """Valida profilo, sandbox_cleaned, holdout, probe non verificati e sotto-report senza esigere
    verdetto top-level.
    """
    if not isinstance(payload, Mapping) or payload.get("sandbox_cleaned") is False:
        return False
    if (
        "profile" in payload
        and str(payload.get("profile") or "").strip().lower() not in VALID_SANDBOX_PROFILES
    ):
        return False
    eff_strict = is_strict_ci_effective(payload, strict_ci)
    status_up = str(payload.get("status") or "").strip().upper()
    return _validate_common_tail(
        payload,
        eff_strict=eff_strict,
        status_up=status_up,
        require_evaluator_holdout=False,
        required_core_subs=False,
    )[0]


def validate_dast_report_tristate(
    payload: Any,
    *,
    strict_ci: bool = False,
    mode: str = "broker",
) -> Tuple[bool, int, Optional[str]]:
    """SSOT tri-state DAST validator per broker/2PC/RSI; restituisce (ok, f_holdout, err)."""
    if not isinstance(payload, Mapping) or not payload:
        return False, 1, "dast report vuoto o non valido"
    eff_strict = is_strict_ci_effective(payload, strict_ci)
    status_up = str(payload.get("status") or "").strip().upper()
    if rt_err := _check_common_runtime(payload):
        return False, extract_holdout_status(payload, require_evaluator_holdout=False)[0], rt_err
    if mode == "broker":
        return _validate_broker_mode(payload, eff_strict=eff_strict, status_up=status_up)
    if mode == "sandbox_2pc":
        return _validate_sandbox_2pc_mode(payload, eff_strict=eff_strict, status_up=status_up)
    if mode == "rsi_sanitizer":
        return _validate_rsi_sanitizer_mode(payload, eff_strict=eff_strict, status_up=status_up)
    return False, 1, f"modalita dast_contract non supportata: {mode!r}"


__all__ = [
    "BLOCKED_SANDBOX_STATUSES",
    "CORE_DAST_PROBES",
    "OPTIONAL_DAST_PROBES",
    "POSITIVE_SANDBOX_OUTCOMES",
    "POSITIVE_SANDBOX_STATUSES",
    "UNVERIFIED_SUB_REASONS",
    "UNVERIFIED_SUB_STATUSES",
    "VALID_SANDBOX_PROFILES",
    "extract_holdout_status",
    "has_nested_dry_run_flag",
    "is_strict_ci_effective",
    "is_zero_finite_number",
    "parse_nonneg_int",
    "validate_dast_report_tristate",
    "validate_dast_subreport",
    "validate_dast_subreports_only",
    "validate_unverified_probes",
]
