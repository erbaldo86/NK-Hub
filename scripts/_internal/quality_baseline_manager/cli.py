# -*- coding: utf-8 -*-
"""Interfaccia CLI per check read-only, update CAS e recalibrate Schema v2/v3."""

from __future__ import annotations

import argparse
import inspect
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from _internal.quality_baseline_manager.benchmark_runner import measure_live_pytest_metrics
from _internal.quality_baseline_manager.constants import (
    CONSTITUTIONAL_GOLDEN_FLOOR,
    _facade_attr,
    _resolve_default_baseline_path,
    _resolve_workspace_root_from_baseline,
)
from _internal.quality_baseline_manager.ratchet_core import (
    _authorize_ratchet_down_governance,
    _validate_legitimate_update_gate,
    check_baseline_compliance,
    recalibrate_baseline,
    update_baseline_metrics,
)


def _reject_nonfinite_json_constant(token: str) -> Any:
    raise ValueError(f"Costante JSON non finita rifiutata: {token}")


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI per il gestore del Ratchet di qualita."""
    parser = argparse.ArgumentParser(description="Gestore Ratchet Qualita NK Hub Generation (Schema v2/v3)")
    parser.add_argument("action", nargs="?", default=None, help="Azione posizionale: check, update o recalibrate")
    parser.add_argument("pos_file", nargs="?", default=None, help="Percorso posizionale del file quality_baseline.json")
    parser.add_argument("pos_metrics", nargs="?", default=None, help="Stringa JSON delle metriche da verificare o aggiornare")
    parser.add_argument("--file", dest="file_flag", default=None, help="Percorso del file quality_baseline.json")
    parser.add_argument("--update", dest="update_json", nargs="?", const="__LIVE__", default=None, help="Aggiorna il baseline da JSON o pytest reale")
    parser.add_argument("--recalibrate", dest="recalibrate_flag", action="store_true", help="Ricalibra il baseline alla soglia attiva")
    parser.add_argument("--target-tests", dest="target_tests", type=int, default=None, help="Conteggio target opzionale per --recalibrate")
    parser.add_argument("--check-only", "--check", dest="check_only", action="store_true", help="Verifica read-only del baseline senza modificare il file")
    parser.add_argument("--live", dest="live_flag", action="store_true", help="Esegue pytest reale per misurare passed e total su check o update")
    parser.add_argument("--lane-id", dest="lane_id", type=str, default=None, help="ID lane di staging isolata")
    parser.add_argument("--overlay-staging", dest="overlay_staging", action="store_true", help="Include overlay .staging/ nella misurazione --live")
    parser.add_argument("--expected-baseline-sha256", dest="expected_baseline_sha256", type=str, default=None, help="SHA-256 atteso di quality_baseline.json per CAS")
    parser.add_argument("--with-coverage", dest="with_coverage", action="store_true", help="Misura copertura statement/branch con pytest-cov durante --live")
    parser.add_argument("--no-coverage", dest="no_coverage", action="store_true", help="Disabilita la misurazione coverage automatica durante check --live")
    parser.add_argument("--out-report", dest="out_report", type=str, default=None, help="Percorso JSON opzionale su cui salvare il report cov firmato HMAC")
    parser.add_argument("--allow-ratchet-down", dest="allow_ratchet_down", action="store_true", help="Consente riduzione controllata mantenendo floor costituzionali")
    parser.add_argument("--reason", dest="reason", type=str, default=None, help="Motivazione audit obbligatoria quando --allow-ratchet-down e attivo")
    parser.add_argument("--governance-token", dest="governance_token", type=str, default=None, help="Token HMAC governance richiesto con --allow-ratchet-down")
    parser.add_argument("--metrics", dest="metrics_json", default=None, help="Stringa JSON delle metriche da confrontare con il baseline")
    parser.add_argument("--json", action="store_true", help="Stampa il risultato in formato JSON")
    return parser


def _effective_with_coverage(args: argparse.Namespace, cmd: str) -> bool:
    """Abilita coverage di default su check --live salvo opt-out esplicito --no-coverage."""
    if getattr(args, "no_coverage", False):
        return False
    if getattr(args, "with_coverage", False):
        return True
    return cmd == "check" and bool(getattr(args, "live_flag", False))


def _should_measure_base_duration(cmd: str) -> bool:
    """Abilita la misura della durata base reale senza coverage su update e recalibrate."""
    return cmd in ("update", "recalibrate")


def _accepted_measure_params(measure_fn: Any) -> Tuple[set[str], bool]:
    try:
        params = inspect.signature(measure_fn).parameters
        has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        return set(params.keys()), has_var
    except (TypeError, ValueError):
        return set(), False


def _call_measure_live(
    measure_fn: Any,
    ws_root: Any,
    with_coverage: bool,
    lane_id: Optional[str] = None,
    *,
    include_staging: bool = False,
    measure_base_duration: bool = False,
) -> Dict[str, Any]:
    kw: Dict[str, Any] = {"with_coverage": with_coverage}
    param_names, has_var = _accepted_measure_params(measure_fn)
    if lane_id is not None and ("lane_id" in param_names or has_var):
        kw["lane_id"] = lane_id
    if "include_staging" in param_names or has_var:
        kw["include_staging"] = include_staging
    if "measure_base_duration" in param_names or has_var:
        kw["measure_base_duration"] = measure_base_duration
    return measure_fn(ws_root, **kw)


def _set_opt_kw(
    kwargs: Dict[str, Any], params: Any, accepts_kw: bool, key: str, val: Any,
) -> None:
    if val is not None and (accepts_kw or key in params):
        kwargs[key] = val


def _attach_live_metric_kwargs(
    kwargs: Dict[str, Any], params: Any, accepts_kw: bool, live_metrics: Optional[Dict[str, Any]],
) -> None:
    if not isinstance(live_metrics, dict):
        return
    for opt_k in ("pytest_duration_s", "combined_coverage_pct", "statement_coverage_pct", "true_branch_coverage_pct"):
        _set_opt_kw(kwargs, params, accepts_kw, opt_k, live_metrics.get(opt_k))


def _attach_recal_opt_kwargs(
    kwargs: Dict[str, Any], params: Any, accepts_kw: bool, live_metrics: Optional[Dict[str, Any]],
    reason: Optional[str], governance_token: Optional[str] = None,
) -> None:
    if reason:
        _set_opt_kw(kwargs, params, accepts_kw, "reason", reason)
    if governance_token:
        _set_opt_kw(kwargs, params, accepts_kw, "governance_token", governance_token)
    _set_opt_kw(kwargs, params, accepts_kw, "require_governance_auth", True)
    _attach_live_metric_kwargs(kwargs, params, accepts_kw, live_metrics)


def _inspect_fn_params(fn: Any) -> Tuple[Any, bool]:
    try:
        params = inspect.signature(fn).parameters
        return params, any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        return {}, False


def _invoke_recalibrate_fn(
    recal_fn: Any, baseline_path: str, target_cnt: int, allow_ratchet_down: bool,
    live_metrics: Optional[Dict[str, Any]], reason: Optional[str] = None, governance_token: Optional[str] = None,
) -> Dict[str, Any]:
    params, accepts_kw = _inspect_fn_params(recal_fn)
    kwargs: Dict[str, Any] = {}
    _set_opt_kw(kwargs, params, accepts_kw, "allow_ratchet_down", allow_ratchet_down)
    _attach_recal_opt_kwargs(kwargs, params, accepts_kw, live_metrics, reason, governance_token)
    return recal_fn(baseline_path, target_cnt, **kwargs)


def _should_include_staging(args: argparse.Namespace, cmd: str) -> bool:
    _ = cmd
    return bool(getattr(args, "lane_id", None) or getattr(args, "overlay_staging", False))


def _resolve_gov_token(args: argparse.Namespace) -> Optional[str]:
    tok = getattr(args, "governance_token", None) or os.environ.get("NK_GOVERNANCE_TOKEN")
    return str(tok).strip() if tok else None


def _live_recal_failed(live_metrics: Dict[str, Any], with_coverage: bool) -> bool:
    if int(live_metrics.get("failed_tests", 0)) > 0:
        return True
    if float(live_metrics.get("pass_rate_pct", 0.0)) < 100.0:
        return True
    return bool(with_coverage and "true_branch_coverage_pct" not in live_metrics)


def _run_recalibrate_cli(args: argparse.Namespace, b_path: str) -> int:
    measure_fn = _facade_attr("measure_live_pytest_metrics", measure_live_pytest_metrics)
    resolve_ws_fn = _facade_attr("_resolve_workspace_root_from_baseline", _resolve_workspace_root_from_baseline)
    recal_fn = _facade_attr("recalibrate_baseline", recalibrate_baseline)
    live_metrics: Optional[Dict[str, Any]] = None
    eff_cov = _effective_with_coverage(args, "recalibrate")
    if args.target_tests is not None:
        target_cnt = args.target_tests
    elif args.live_flag:
        live_metrics = _call_measure_live(
            measure_fn, resolve_ws_fn(b_path), eff_cov,
            getattr(args, "lane_id", None), include_staging=_should_include_staging(args, "recalibrate"),
            measure_base_duration=_should_measure_base_duration("recalibrate"),
        )
        if _live_recal_failed(live_metrics, eff_cov):
            res = {"status": "REJECTED", "verdict": "FAIL", "message": f"Ricalibrazione --live rifiutata: pytest ha fallito ({live_metrics.get('unit_tests_passed')}/{live_metrics.get('unit_tests_total')}).", "live_metrics": live_metrics, "regressions": []}
            print(json.dumps(res, indent=2, allow_nan=False))
            return 1
        target_cnt = int(live_metrics["unit_tests_passed"])
    else:
        target_cnt = CONSTITUTIONAL_GOLDEN_FLOOR
    res = _invoke_recalibrate_fn(recal_fn, b_path, target_cnt, bool(args.allow_ratchet_down), live_metrics, reason=args.reason, governance_token=_resolve_gov_token(args))
    if live_metrics is not None:
        res["live_metrics"] = live_metrics
    if args.reason and str(args.reason).strip():
        res["ratchet_reason"] = str(args.reason).strip()
    print(json.dumps(res, indent=2, allow_nan=False))
    return 0 if res.get("verdict") == "PASS" else 1


def _resolve_metrics_for_cli(args: argparse.Namespace, cmd: str, b_path: str) -> Tuple[Optional[Dict[str, Any]], bool, int]:
    measure_fn = _facade_attr("measure_live_pytest_metrics", measure_live_pytest_metrics)
    resolve_ws_fn = _facade_attr("_resolve_workspace_root_from_baseline", _resolve_workspace_root_from_baseline)
    explicit_upd = args.update_json if (args.update_json is not None and args.update_json != "__LIVE__") else None
    raw_metrics = explicit_upd or args.metrics_json or args.pos_metrics
    use_live = bool(args.live_flag or (cmd == "update" and raw_metrics is None))
    if raw_metrics is not None:
        try:
            return json.loads(raw_metrics, parse_constant=_reject_nonfinite_json_constant), use_live, 0
        except (json.JSONDecodeError, ValueError) as exc:
            print(json.dumps({"status": "ERROR", "verdict": "FAIL", "message": f"JSON metriche non valido: {exc}"}, allow_nan=False))
            return None, use_live, 1
    if use_live:
        return _call_measure_live(
            measure_fn, resolve_ws_fn(b_path), _effective_with_coverage(args, cmd),
            getattr(args, "lane_id", None), include_staging=_should_include_staging(args, cmd),
            measure_base_duration=_should_measure_base_duration(cmd),
        ), True, 0
    print(json.dumps({"status": "ERROR", "verdict": "FAIL", "message": "Specificare --live oppure --metrics JSON: auto-confronto del baseline disabilitato."}, allow_nan=False))
    return None, False, 1


def _run_update_cmd(args: argparse.Namespace, b_path: str, metrics: dict) -> dict:
    upd_fn = _facade_attr("update_baseline_metrics", update_baseline_metrics)
    u_params, has_var = _inspect_fn_params(upd_fn)
    upd_kw: Dict[str, Any] = {"allow_ratchet_down": bool(args.allow_ratchet_down)}
    if args.reason:
        _set_opt_kw(upd_kw, u_params, has_var, "reason", str(args.reason).strip())
    _set_opt_kw(upd_kw, u_params, has_var, "governance_token", _resolve_gov_token(args))
    _set_opt_kw(upd_kw, u_params, has_var, "require_governance_auth", True)
    exp_sha = getattr(args, "expected_baseline_sha256", None)
    if exp_sha:
        _set_opt_kw(upd_kw, u_params, has_var, "expected_baseline_sha256", str(exp_sha).strip())
    return upd_fn(b_path, metrics, **upd_kw)


def _check_cli_ratchet_auth(args: argparse.Namespace, cmd: str) -> Optional[int]:
    if not args.allow_ratchet_down:
        return None
    if not args.reason or not str(args.reason).strip():
        print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --reason obbligatorio quando si utilizza --allow-ratchet-down."}, allow_nan=False))
        return 1
    tok = _resolve_gov_token(args)
    if (auth_err := _authorize_ratchet_down_governance(True, args.reason, tok, True, consume_nonce=(cmd == "check"))) is not None:
        print(json.dumps(auth_err, indent=2, allow_nan=False))
        return 1
    return None


def _validate_safe_out_report_path(raw_out: str, is_reparse_fn: Any) -> Path:
    clean = str(raw_out or "").strip()
    if not clean or "\x00" in clean or ".." in clean.replace("\\", "/").split("/"):
        raise ValueError(f"Percorso --out-report non sicuro: {raw_out!r}")
    out_p = Path(clean)
    if is_reparse_fn(out_p) or any(is_reparse_fn(anc) for anc in out_p.parents):
        raise ValueError(f"Percorso --out-report non sicuro o reparse: {out_p}")
    return out_p


def _emit_signed_cov_report(
    args: argparse.Namespace, b_path: str, metrics: Dict[str, Any], res: Dict[str, Any],
) -> None:
    out_raw = getattr(args, "out_report", None)
    if not out_raw or not str(out_raw).strip() or "true_branch_coverage_pct" not in metrics:
        return
    from _internal.nk_common.io import atomic_write_json
    from _internal.nk_common.lane_paths import resolve_staging_dir
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256, is_reparse_entry

    out_p = _validate_safe_out_report_path(str(out_raw), is_reparse_entry)
    ws_root = _facade_attr("_resolve_workspace_root_from_baseline", _resolve_workspace_root_from_baseline)(b_path)
    lane = getattr(args, "lane_id", None)
    stg_sha = ""
    if lane or getattr(args, "overlay_staging", False):
        stg_dir, _ = resolve_staging_dir(ws_root, lane_id=lane)
        if stg_dir.is_dir():
            excl = lane is None and stg_dir.name == ".staging"
            stg_sha = compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=excl)
    passed_ok = res.get("verdict") == "PASS" and int(metrics.get("failed_tests", 0)) == 0
    cov_doc: Dict[str, Any] = {
        "status": "PASS" if passed_ok else "FAIL",
        "passed": bool(passed_ok),
        "dry_run": False,
        "lane_id": lane or "",
        "true_branch_coverage_pct": metrics["true_branch_coverage_pct"],
        "statement_coverage_pct": metrics.get("statement_coverage_pct", 0.0),
        "combined_coverage_pct": metrics.get("combined_coverage_pct", metrics["true_branch_coverage_pct"]),
        "unit_tests_total": int(metrics.get("unit_tests_total", 0)),
        "unit_tests_passed": int(metrics.get("unit_tests_passed", 0)),
        "failed_tests": int(metrics.get("failed_tests", 0)),
    }
    signed_cov = sign_report_payload("cov", cov_doc, ws_root, stg_sha)
    ok, err = atomic_write_json(out_p, signed_cov, sort_keys=False, indent=2, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(err or f"Scrittura report cov fallita: {out_p}")
    res["coverage_report_file"] = str(out_p.resolve())


def _maybe_emit_signed_cov_report(
    use_live: bool, args: argparse.Namespace, b_path: str, metrics: Dict[str, Any], res: Dict[str, Any],
    *, with_coverage: bool = False,
) -> Dict[str, Any]:
    if not (use_live and (with_coverage or args.with_coverage)):
        return res
    try:
        _emit_signed_cov_report(args, b_path, metrics, res)
    except (OSError, ValueError) as exc:
        return {**res, "status": "ERROR", "verdict": "FAIL", "message": f"Errore firma report coverage: {exc}"}
    return res


def main() -> int:
    """Gestisce l'interfaccia CLI del Quality Baseline Manager."""
    args = _build_cli_parser().parse_args()
    action_low = args.action.lower() if args.action else ""
    if args.action and action_low not in ("check", "update", "recalibrate"):
        print(json.dumps({"status": "ERROR", "verdict": "FAIL", "message": f"Azione CLI sconosciuta: {args.action!r}"}, allow_nan=False))
        return 1
    if args.check_only and (args.update_json is not None or args.recalibrate_flag or action_low in ("update", "recalibrate")):
        print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --check-only e strettamente read-only e vieta update/recalibrate."}, allow_nan=False))
        return 1
    cmd = "recalibrate" if (args.recalibrate_flag or action_low == "recalibrate") else ("update" if (args.update_json is not None or action_low == "update") else "check")
    if (auth_rc := _check_cli_ratchet_auth(args, cmd)) is not None:
        return auth_rc
    b_path = args.file_flag or args.pos_file or _facade_attr("_resolve_default_baseline_path", _resolve_default_baseline_path)()
    if cmd == "recalibrate":
        return _run_recalibrate_cli(args, b_path)

    metrics, use_live, err_rc = _resolve_metrics_for_cli(args, cmd, b_path)
    if err_rc != 0 or metrics is None:
        return 1

    eff_cov = _effective_with_coverage(args, cmd)
    if use_live and eff_cov and "true_branch_coverage_pct" not in metrics:
        res: Dict[str, Any] = {"status": "ERROR" if cmd == "check" else "REJECTED", "verdict": "FAIL", "message": "Coverage JSON mancante o illeggibile in modalita --with-coverage.", "regressions": [{"metric": "true_branch_coverage_pct", "message": "Coverage JSON mancante o illeggibile in modalita --with-coverage."}], "details": "Coverage JSON mancante o illeggibile in modalita --with-coverage.", "live_metrics": metrics}
    elif cmd == "update":
        res = _run_update_cmd(args, b_path, metrics)
    else:
        res = _facade_attr("check_baseline_compliance", check_baseline_compliance)(b_path, metrics, allow_ratchet_down=bool(args.allow_ratchet_down))
        if use_live and res.get("verdict") == "PASS":
            from _internal.quality_baseline_manager.constants import resolve_effective_floors
            eff_floor, _, _, _ = resolve_effective_floors(b_path, metrics)
            gate_err = _validate_legitimate_update_gate(metrics, min_floor=eff_floor)
            if gate_err is not None:
                res = {"status": "SUCCESS", "verdict": "FAIL", "regressions": gate_err.get("regressions", []), "details": gate_err.get("message", "Live pytest gate failed."), "live_metrics": metrics}
            else:
                res["live_metrics"] = metrics
    res = _maybe_emit_signed_cov_report(use_live, args, b_path, metrics, res, with_coverage=eff_cov)
    if args.reason and str(args.reason).strip():
        res["ratchet_reason"] = str(args.reason).strip()
    print(json.dumps(res, indent=2, allow_nan=False))
    return 1 if (res.get("verdict") == "FAIL" or res.get("status") in ("ERROR", "REJECTED")) else 0
