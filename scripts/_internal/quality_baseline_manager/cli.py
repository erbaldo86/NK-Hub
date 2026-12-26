# -*- coding: utf-8 -*-
# [ROLE]: Quality Baseline Manager CLI (check, update, recalibrate, duration-ceiling flags).
"""
Interfaccia CLI del Quality Baseline Manager (check, update, recalibrate, --duration-ceiling-s).
"""

from __future__ import annotations

import argparse
import json
import math
from typing import Any, Dict, Optional, Tuple

from _internal.quality_baseline_manager import (
    CONSTITUTIONAL_GOLDEN_FLOOR,
    EXTERNAL_APP_TESTS_FLOOR,
    _facade_attr,
    _qbm_sub_attr,
    _reject_nonfinite_json_constant,
    _resolve_workspace_root_from_baseline,
    load_baseline,
    resolve_effective_floors,
    resolve_project_profile,
)
from _internal.quality_baseline_manager.profile_bounds import is_fe_only_external_app
from _internal.quality_baseline_manager.cli_helpers import (  # noqa: F401
    _accepted_measure_params,
    _attach_live_metric_kwargs,
    _attach_path_measure_kwargs,
    _attach_recal_opt_kwargs,
    _build_cli_parser,
    _effective_with_coverage,
    _emit_signed_cov_report,
    _inspect_fn_params,
    _invoke_recalibrate_fn,
    _is_fe_only_zero_py_live,
    _live_recal_failed,
    _maybe_emit_signed_cov_report,
    _resolve_cli_baseline_path,
    _resolve_gov_token,
    _safe_load_baseline_opt,
    _set_opt_kw,
    _should_include_staging,
    _should_measure_base_duration,
    _validate_safe_out_report_path,
)


def _call_measure_live(
    measure_fn: Any,
    ws_root: Any,
    with_coverage: bool,
    lane_id: Optional[str] = None,
    *,
    include_staging: bool = False,
    measure_base_duration: bool = False,
    from_dast_report: Optional[str] = None,
    cov_json: Optional[str] = None,
    sast_report: Optional[str] = None,
) -> Dict[str, Any]:
    kw: Dict[str, Any] = {"with_coverage": with_coverage}
    param_names, has_var = _accepted_measure_params(measure_fn)
    _set_opt_kw(kw, param_names, has_var, "lane_id", lane_id)
    _set_opt_kw(kw, param_names, has_var, "include_staging", include_staging)
    _set_opt_kw(kw, param_names, has_var, "measure_base_duration", measure_base_duration)
    _attach_path_measure_kwargs(
        kw,
        param_names,
        has_var,
        (
            ("from_dast_report", from_dast_report),
            ("cov_json", cov_json),
            ("sast_report", sast_report),
        ),
    )
    return measure_fn(ws_root, **kw)


def _run_recalibrate_cli(args: argparse.Namespace, b_path: str) -> int:
    measure_fn = _qbm_sub_attr("benchmark_runner", "measure_live_pytest_metrics")
    resolve_ws_fn = _facade_attr(
        "_resolve_workspace_root_from_baseline", _resolve_workspace_root_from_baseline
    )
    recal_fn = _qbm_sub_attr("ratchet_core", "recalibrate_baseline")
    live_metrics: Optional[Dict[str, Any]] = None
    eff_cov = _effective_with_coverage(args, "recalibrate")
    if args.target_tests is not None:
        target_cnt = args.target_tests
    elif args.live_flag:
        live_metrics = _call_measure_live(
            measure_fn,
            resolve_ws_fn(b_path),
            eff_cov,
            getattr(args, "lane_id", None),
            include_staging=_should_include_staging(args, "recalibrate"),
            measure_base_duration=_should_measure_base_duration("recalibrate"),
        )
        fe_zero = (not bool(getattr(args, "with_coverage", False))) and _is_fe_only_zero_py_live(
            b_path, live_metrics, _safe_load_baseline_opt(b_path)
        )
        if _live_recal_failed(live_metrics, eff_cov, fe_only_zero_py=fe_zero):
            passed_cnt = live_metrics.get("unit_tests_passed")
            total_cnt = live_metrics.get("unit_tests_total")
            res = {
                "status": "REJECTED",
                "verdict": "FAIL",
                "message": (
                    f"Ricalibrazione --live rifiutata: pytest ha fallito "
                    f"({passed_cnt}/{total_cnt})."
                ),
                "live_metrics": live_metrics,
                "regressions": [],
            }
            print(json.dumps(res, indent=2, allow_nan=False))
            return 1
        target_cnt = int(live_metrics["unit_tests_passed"])
    else:
        target_cnt = CONSTITUTIONAL_GOLDEN_FLOOR
    res = _invoke_recalibrate_fn(
        recal_fn,
        b_path,
        target_cnt,
        bool(args.allow_ratchet_down),
        live_metrics,
        reason=args.reason,
        governance_token=_resolve_gov_token(args),
    )
    if live_metrics is not None:
        res["live_metrics"] = live_metrics
    if args.reason and str(args.reason).strip():
        res["ratchet_reason"] = str(args.reason).strip()
    print(json.dumps(res, indent=2, allow_nan=False))
    return 0 if res.get("verdict") == "PASS" else 1


def _resolve_metrics_for_cli(
    args: argparse.Namespace, cmd: str, b_path: str
) -> Tuple[Optional[Dict[str, Any]], bool, int]:
    measure_fn = _qbm_sub_attr("benchmark_runner", "measure_live_pytest_metrics")
    resolve_ws_fn = _facade_attr(
        "_resolve_workspace_root_from_baseline", _resolve_workspace_root_from_baseline
    )
    explicit_upd = (
        args.update_json
        if (args.update_json is not None and args.update_json != "__LIVE__")
        else None
    )
    raw_metrics = explicit_upd or args.metrics_json or args.pos_metrics
    use_live = bool(args.live_flag or (cmd == "update" and raw_metrics is None))
    if raw_metrics is not None:
        try:
            return (
                json.loads(raw_metrics, parse_constant=_reject_nonfinite_json_constant),
                use_live,
                0,
            )
        except (json.JSONDecodeError, ValueError) as exc:
            print(
                json.dumps(
                    {
                        "status": "ERROR",
                        "verdict": "FAIL",
                        "message": f"JSON metriche non valido: {exc}",
                    },
                    allow_nan=False,
                )
            )
            return None, use_live, 1
    if use_live:
        return (
            _call_measure_live(
                measure_fn,
                resolve_ws_fn(b_path),
                _effective_with_coverage(args, cmd),
                getattr(args, "lane_id", None),
                include_staging=_should_include_staging(args, cmd),
                measure_base_duration=_should_measure_base_duration(cmd),
                from_dast_report=getattr(args, "from_dast_report", None),
                cov_json=getattr(args, "cov_json", None),
                sast_report=getattr(args, "sast_report", None),
            ),
            True,
            0,
        )
    print(
        json.dumps(
            {
                "status": "ERROR",
                "verdict": "FAIL",
                "message": (
                    "Specificare --live oppure --metrics JSON: auto-confronto del baseline "
                    "disabilitato."
                ),
            },
            allow_nan=False,
        )
    )
    return None, False, 1


def _run_update_cmd(args: argparse.Namespace, b_path: str, metrics: dict) -> dict:
    upd_fn = _qbm_sub_attr("ratchet_core", "update_baseline_metrics")
    u_params, has_var = _inspect_fn_params(upd_fn)
    upd_kw: Dict[str, Any] = {"allow_ratchet_down": bool(args.allow_ratchet_down)}
    if args.reason:
        _set_opt_kw(upd_kw, u_params, has_var, "reason", str(args.reason).strip())
    _set_opt_kw(upd_kw, u_params, has_var, "governance_token", _resolve_gov_token(args))
    _set_opt_kw(upd_kw, u_params, has_var, "require_governance_auth", True)
    if exp_sha := getattr(args, "expected_baseline_sha256", None):
        _set_opt_kw(upd_kw, u_params, has_var, "expected_baseline_sha256", str(exp_sha).strip())
    return upd_fn(b_path, metrics, **upd_kw)


def _check_cli_ratchet_auth(
    args: argparse.Namespace, cmd: str, baseline_path: Optional[str] = None
) -> Optional[int]:
    if not args.allow_ratchet_down:
        return None
    if not args.reason or not str(args.reason).strip():
        print(
            json.dumps(
                {
                    "status": "REJECTED",
                    "verdict": "FAIL",
                    "message": (
                        "Errore: --reason obbligatorio quando si utilizza --allow-ratchet-down."
                    ),
                },
                allow_nan=False,
            )
        )
        return 1
    auth_fn = _qbm_sub_attr("ratchet_core", "_authorize_ratchet_down_governance")
    a_params, has_var = _inspect_fn_params(auth_fn)
    a_kw: Dict[str, Any] = {"consume_nonce": (cmd == "check")}
    if baseline_path:
        _set_opt_kw(a_kw, a_params, has_var, "baseline_path", baseline_path)
    if (auth_err := auth_fn(True, args.reason, _resolve_gov_token(args), True, **a_kw)) is not None:
        print(json.dumps(auth_err, indent=2, allow_nan=False))
        return 1
    return None


def _parse_qbm_cli_action(args: argparse.Namespace) -> Tuple[Optional[str], Optional[int]]:
    """Valida l'azione CLI, --check-only e i vincoli fail-closed su --duration-ceiling-s."""
    action_low = args.action.lower() if args.action else ""
    if args.action and action_low not in ("check", "update", "recalibrate"):
        print(
            json.dumps(
                {
                    "status": "ERROR",
                    "verdict": "FAIL",
                    "message": f"Azione CLI sconosciuta: {args.action!r}",
                },
                allow_nan=False,
            )
        )
        return None, 1
    if args.check_only and (
        args.update_json is not None
        or args.recalibrate_flag
        or action_low in ("update", "recalibrate")
    ):
        print(
            json.dumps(
                {
                    "status": "REJECTED",
                    "verdict": "FAIL",
                    "message": (
                        "Errore: --check-only e strettamente read-only e vieta update/recalibrate."
                    ),
                },
                allow_nan=False,
            )
        )
        return None, 1
    cmd = (
        "recalibrate"
        if (args.recalibrate_flag or action_low == "recalibrate")
        else ("update" if (args.update_json is not None or action_low == "update") else "check")
    )
    dur_ceil = getattr(args, "duration_ceiling_s", None)
    if dur_ceil is not None:
        if (
            isinstance(dur_ceil, bool)
            or not isinstance(dur_ceil, (int, float))
            or not math.isfinite(float(dur_ceil))
            or float(dur_ceil) <= 0.0
        ):
            print(
                json.dumps(
                    {
                        "status": "REJECTED",
                        "verdict": "FAIL",
                        "message": (
                            f"--duration-ceiling-s non valido: atteso float finito > 0.0, "
                            f"ricevuto {dur_ceil!r}."
                        ),
                    },
                    allow_nan=False,
                )
            )
            return None, 1
        if cmd != "check":
            print(
                json.dumps(
                    {
                        "status": "REJECTED",
                        "verdict": "FAIL",
                        "message": (
                            "Errore: --duration-ceiling-s e consentito solo con check/"
                            "--check-only ed e vietato su update/recalibrate."
                        ),
                    },
                    allow_nan=False,
                )
            )
            return None, 1
    return cmd, None


def _execute_qbm_check_or_update(
    args: argparse.Namespace,
    cmd: str,
    b_path: str,
    metrics: Dict[str, Any],
    use_live: bool,
    eff_cov: bool,
) -> Dict[str, Any]:
    """Esegue il ramo check o update con gate live coverage, --duration-ceiling-s e floors."""
    bl_opt = _safe_load_baseline_opt(b_path) if use_live else None
    fe_zero = use_live and _is_fe_only_zero_py_live(b_path, metrics, bl_opt)
    if (
        use_live
        and eff_cov
        and "true_branch_coverage_pct" not in metrics
        and not (fe_zero and not bool(getattr(args, "with_coverage", False)))
    ):
        msg = "Coverage JSON mancante o illeggibile in modalita --with-coverage."
        return {
            "status": "ERROR" if cmd == "check" else "REJECTED",
            "verdict": "FAIL",
            "message": msg,
            "regressions": [{"metric": "true_branch_coverage_pct", "message": msg}],
            "details": msg,
            "live_metrics": metrics,
        }
    if cmd == "update":
        return _run_update_cmd(args, b_path, metrics)
    check_fn = _qbm_sub_attr("ratchet_core", "check_baseline_compliance")
    c_params, has_var = _inspect_fn_params(check_fn)
    chk_kw: Dict[str, Any] = {"allow_ratchet_down": bool(args.allow_ratchet_down)}
    dur_ceil = getattr(args, "duration_ceiling_s", None)
    if dur_ceil is not None and (has_var or "duration_ceiling_s" in c_params):
        chk_kw["duration_ceiling_s"] = float(dur_ceil)
    res = check_fn(b_path, metrics, **chk_kw)
    if use_live and res.get("verdict") == "PASS":
        bl_obj = bl_opt if bl_opt is not None else load_baseline(b_path)
        prof = resolve_project_profile(
            bl_obj if isinstance(bl_obj, dict) else None, b_path, metrics=metrics
        )
        eff_floor = (
            (0 if is_fe_only_external_app(bl_obj, b_path) else EXTERNAL_APP_TESTS_FLOOR)
            if prof == "external_app"
            else resolve_effective_floors(b_path, metrics)[0]
        )
        gate_err = _qbm_sub_attr("ratchet_core", "_validate_legitimate_update_gate")(
            metrics, min_floor=eff_floor
        )
        if gate_err is not None:
            return {
                "status": "SUCCESS",
                "verdict": "FAIL",
                "regressions": gate_err.get("regressions", []),
                "details": gate_err.get("message", "Live pytest gate failed."),
                "live_metrics": metrics,
            }
        res["live_metrics"] = metrics
    return res


def main() -> int:
    """Gestisce l'interfaccia CLI del Quality Baseline Manager."""
    args = _build_cli_parser().parse_args()
    cmd, err_action = _parse_qbm_cli_action(args)
    if err_action is not None or cmd is None:
        return 1
    b_path = _resolve_cli_baseline_path(args)
    if (auth_rc := _check_cli_ratchet_auth(args, cmd, b_path)) is not None:
        return auth_rc
    if cmd == "recalibrate":
        return _run_recalibrate_cli(args, b_path)
    metrics, use_live, err_rc = _resolve_metrics_for_cli(args, cmd, b_path)
    if err_rc != 0 or metrics is None:
        return 1
    eff_cov = _effective_with_coverage(args, cmd)
    res = _execute_qbm_check_or_update(args, cmd, b_path, metrics, use_live, eff_cov)
    res = _maybe_emit_signed_cov_report(use_live, args, b_path, metrics, res, with_coverage=eff_cov)
    if args.reason and str(args.reason).strip():
        res["ratchet_reason"] = str(args.reason).strip()
    print(json.dumps(res, indent=2, allow_nan=False))
    return 1 if (res.get("verdict") == "FAIL" or res.get("status") in ("ERROR", "REJECTED")) else 0


__all__ = [
    "main",
]
