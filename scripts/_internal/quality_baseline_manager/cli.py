# -*- coding: utf-8 -*-
"""Interfaccia CLI del Quality Baseline Manager (check, update, recalibrate, --duration-ceiling-s)."""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import math
import os
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from _internal.nk_common.io import atomic_write_json, compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_common.paths import resolve_staging_dir
from _internal.quality_baseline_manager import (
    CONSTITUTIONAL_GOLDEN_FLOOR,
    EXTERNAL_APP_TESTS_FLOOR,
    _facade_attr,
    _qbm_sub_attr,
    _reject_nonfinite_json_constant,
    _resolve_default_baseline_path,
    _resolve_workspace_root_from_baseline,
    load_baseline,
    resolve_effective_floors,
    resolve_project_profile,
)
from _internal.quality_baseline_manager.profile_bounds import is_fe_only_external_app


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI per il gestore del Ratchet di qualita."""
    parser = argparse.ArgumentParser(description="Gestore Ratchet Qualita NK Hub (Schema v2/v3/v4/v4.1)")
    parser.add_argument("action", nargs="?", default=None, help="Azione posizionale: check, update o recalibrate")
    parser.add_argument("pos_file", nargs="?", default=None, help="Percorso posizionale del file quality_baseline.json")
    parser.add_argument("pos_metrics", nargs="?", default=None, help="Stringa JSON delle metriche da verificare o aggiornare")
    parser.add_argument("--file", dest="file_flag", default=None, help="Percorso del file quality_baseline.json")
    parser.add_argument("--update", dest="update_json", nargs="?", const="__LIVE__", default=None, help="Aggiorna il baseline da JSON o pytest reale")
    parser.add_argument("--recalibrate", dest="recalibrate_flag", action="store_true", help="Ricalibra il baseline alla soglia attiva")
    parser.add_argument("--target-tests", dest="target_tests", type=int, default=None, help="Conteggio target opzionale per --recalibrate")
    parser.add_argument("--check-only", "--check", dest="check_only", action="store_true", help="Verifica read-only del baseline senza modificare il file")
    parser.add_argument("--duration-ceiling-s", dest="duration_ceiling_s", type=float, default=None, help="Tetto temporaneo pytest_duration_s (solo check/check-only, finito > 0.0)")
    parser.add_argument("--live", dest="live_flag", action="store_true", help="Esegue pytest reale per misurare passed e total su check o update")
    parser.add_argument("--lane-id", dest="lane_id", type=str, default=None, help="ID lane di staging isolata")
    parser.add_argument("--overlay-staging", dest="overlay_staging", action="store_true", help="Include overlay .staging/ nella misurazione --live")
    parser.add_argument("--expected-baseline-sha256", dest="expected_baseline_sha256", type=str, default=None, help="SHA-256 atteso di quality_baseline.json per CAS")
    parser.add_argument("--with-coverage", dest="with_coverage", action="store_true", help="Misura copertura statement/branch con pytest-cov durante --live")
    parser.add_argument("--no-coverage", dest="no_coverage", action="store_true", help="Disabilita la misurazione coverage automatica durante check --live")
    parser.add_argument("--from-dast-report", dest="from_dast_report", type=str, default=None, help="Report DAST firmato HMAC da riusare in single-pass")
    parser.add_argument("--cov-json", dest="cov_json", type=str, default=None, help="File JSON coverage pytest-cov combinato da riusare")
    parser.add_argument("--sast-report", dest="sast_report", type=str, default=None, help="Report SAST firmato HMAC opzionale")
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
    """LeanCore v5.1: evita doppia esecuzione base_duration quando la coverage pass misura gia il tempo."""
    _ = cmd
    return False


def _accepted_measure_params(measure_fn: Any) -> Tuple[set[str], bool]:
    try:
        params = inspect.signature(measure_fn).parameters
        return set(params.keys()), any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        return set(), False


def _attach_path_measure_kwargs(
    kw: Dict[str, Any], param_names: set[str], has_var: bool, pairs: Sequence[Tuple[str, Optional[str]]],
) -> None:
    for opt_k, opt_v in pairs:
        if opt_v and (has_var or opt_k in param_names):
            kw[opt_k] = Path(opt_v)


def _set_opt_kw(kwargs: Dict[str, Any], params: Any, accepts_kw: bool, key: str, val: Any) -> None:
    if val is not None and (accepts_kw or key in params):
        kwargs[key] = val


def _call_measure_live(
    measure_fn: Any, ws_root: Any, with_coverage: bool, lane_id: Optional[str] = None,
    *, include_staging: bool = False, measure_base_duration: bool = False,
    from_dast_report: Optional[str] = None, cov_json: Optional[str] = None, sast_report: Optional[str] = None,
) -> Dict[str, Any]:
    kw: Dict[str, Any] = {"with_coverage": with_coverage}
    param_names, has_var = _accepted_measure_params(measure_fn)
    _set_opt_kw(kw, param_names, has_var, "lane_id", lane_id)
    _set_opt_kw(kw, param_names, has_var, "include_staging", include_staging)
    _set_opt_kw(kw, param_names, has_var, "measure_base_duration", measure_base_duration)
    _attach_path_measure_kwargs(
        kw, param_names, has_var, (("from_dast_report", from_dast_report), ("cov_json", cov_json), ("sast_report", sast_report)),
    )
    return measure_fn(ws_root, **kw)


def _attach_live_metric_kwargs(
    kwargs: Dict[str, Any], params: Any, accepts_kw: bool, live_metrics: Optional[Dict[str, Any]],
) -> None:
    if isinstance(live_metrics, dict):
        for opt_k in ("pytest_duration_s", "combined_coverage_pct", "statement_coverage_pct", "true_branch_coverage_pct", "monkeypatch_density"):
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


def _safe_load_baseline_opt(b_path: str) -> Optional[dict]:
    try:
        loaded = _facade_attr("load_baseline", load_baseline)(b_path)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _is_fe_only_zero_py_live(b_path: str, metrics: Dict[str, Any], bl_obj: Optional[dict] = None) -> bool:
    if not is_fe_only_external_app(bl_obj, b_path):
        return False
    tot = int(metrics.get("unit_tests_total", metrics.get("total_golden_tests", 0)) or 0)
    fails = int(metrics.get("failed_tests", metrics.get("tests_failed", 0)) or 0)
    skips = int(metrics.get("tests_skipped", metrics.get("skipped_tests", 0)) or 0)
    return tot == 0 and fails == 0 and skips == 0


def _live_recal_failed(live_metrics: Dict[str, Any], with_coverage: bool, *, fe_only_zero_py: bool = False) -> bool:
    if fe_only_zero_py:
        return int(live_metrics.get("failed_tests", 0) or 0) > 0
    if int(live_metrics.get("failed_tests", 0)) > 0 or float(live_metrics.get("pass_rate_pct", 0.0)) < 100.0:
        return True
    return bool(with_coverage and "true_branch_coverage_pct" not in live_metrics)


def _run_recalibrate_cli(args: argparse.Namespace, b_path: str) -> int:
    measure_fn = _qbm_sub_attr("benchmark_runner", "measure_live_pytest_metrics")
    resolve_ws_fn = _facade_attr("_resolve_workspace_root_from_baseline", _resolve_workspace_root_from_baseline)
    recal_fn = _qbm_sub_attr("ratchet_core", "recalibrate_baseline")
    live_metrics: Optional[Dict[str, Any]] = None
    eff_cov = _effective_with_coverage(args, "recalibrate")
    if args.target_tests is not None:
        target_cnt = args.target_tests
    elif args.live_flag:
        live_metrics = _call_measure_live(
            measure_fn, resolve_ws_fn(b_path), eff_cov, getattr(args, "lane_id", None),
            include_staging=_should_include_staging(args, "recalibrate"),
            measure_base_duration=_should_measure_base_duration("recalibrate"),
        )
        fe_zero = (not bool(getattr(args, "with_coverage", False))) and _is_fe_only_zero_py_live(b_path, live_metrics, _safe_load_baseline_opt(b_path))
        if _live_recal_failed(live_metrics, eff_cov, fe_only_zero_py=fe_zero):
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
    measure_fn = _qbm_sub_attr("benchmark_runner", "measure_live_pytest_metrics")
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
            measure_fn, resolve_ws_fn(b_path), _effective_with_coverage(args, cmd), getattr(args, "lane_id", None),
            include_staging=_should_include_staging(args, cmd), measure_base_duration=_should_measure_base_duration(cmd),
            from_dast_report=getattr(args, "from_dast_report", None), cov_json=getattr(args, "cov_json", None),
            sast_report=getattr(args, "sast_report", None),
        ), True, 0
    print(json.dumps({"status": "ERROR", "verdict": "FAIL", "message": "Specificare --live oppure --metrics JSON: auto-confronto del baseline disabilitato."}, allow_nan=False))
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


def _check_cli_ratchet_auth(args: argparse.Namespace, cmd: str, baseline_path: Optional[str] = None) -> Optional[int]:
    if not args.allow_ratchet_down:
        return None
    if not args.reason or not str(args.reason).strip():
        print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --reason obbligatorio quando si utilizza --allow-ratchet-down."}, allow_nan=False))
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


def _validate_safe_out_report_path(raw_out: str, is_reparse_fn: Any) -> Path:
    clean = str(raw_out or "").strip()
    if not clean or "\x00" in clean or ".." in clean.replace("\\", "/").split("/"):
        raise ValueError(f"Percorso --out-report non sicuro: {raw_out!r}")
    out_p = Path(clean)
    if is_reparse_fn(out_p) or any(is_reparse_fn(anc) for anc in out_p.parents):
        raise ValueError(f"Percorso --out-report non sicuro o reparse: {out_p}")
    return out_p


def _emit_signed_cov_report(args: argparse.Namespace, b_path: str, metrics: Dict[str, Any], res: Dict[str, Any]) -> None:
    out_raw = getattr(args, "out_report", None)
    if not out_raw or not str(out_raw).strip() or "true_branch_coverage_pct" not in metrics:
        return
    from _internal.nk_common.command_ledger import sign_report_payload

    out_p = _validate_safe_out_report_path(str(out_raw), is_reparse_entry)
    ws_root = _facade_attr("_resolve_workspace_root_from_baseline", _resolve_workspace_root_from_baseline)(b_path)
    lane = getattr(args, "lane_id", None)
    stg_sha = ""
    if lane or getattr(args, "overlay_staging", False):
        stg_dir, _ = resolve_staging_dir(ws_root, lane_id=lane)
        if stg_dir.is_dir():
            stg_sha = compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=(lane is None and stg_dir.name == ".staging"))
    passed_ok = res.get("verdict") == "PASS" and int(metrics.get("failed_tests", 0)) == 0
    cov_doc: Dict[str, Any] = {
        "status": "PASS" if passed_ok else "FAIL", "passed": bool(passed_ok), "dry_run": False, "lane_id": lane or "",
        "true_branch_coverage_pct": metrics["true_branch_coverage_pct"], "statement_coverage_pct": metrics.get("statement_coverage_pct", 0.0),
        "combined_coverage_pct": metrics.get("combined_coverage_pct", metrics["true_branch_coverage_pct"]),
        "unit_tests_total": int(metrics.get("unit_tests_total", 0)), "unit_tests_passed": int(metrics.get("unit_tests_passed", 0)),
        "failed_tests": int(metrics.get("failed_tests", 0)),
    }
    write_json_fn = _facade_attr("atomic_write_json", importlib.import_module("_internal.quality_baseline_manager").atomic_write_json)
    ok, err = write_json_fn(out_p, sign_report_payload("cov", cov_doc, ws_root, stg_sha), sort_keys=False, indent=2, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(err or f"Scrittura report cov fallita: {out_p}")
    res["coverage_report_file"] = str(out_p.resolve())


def _maybe_emit_signed_cov_report(
    use_live: bool, args: argparse.Namespace, b_path: str, metrics: Dict[str, Any], res: Dict[str, Any], *, with_coverage: bool = False,
) -> Dict[str, Any]:
    if not (use_live and (with_coverage or args.with_coverage)):
        return res
    try:
        _emit_signed_cov_report(args, b_path, metrics, res)
    except (OSError, ValueError) as exc:
        return {**res, "status": "ERROR", "verdict": "FAIL", "message": f"Errore firma report coverage: {exc}"}
    return res


def _parse_qbm_cli_action(args: argparse.Namespace) -> Tuple[Optional[str], Optional[int]]:
    """Valida l'azione CLI, --check-only e i vincoli fail-closed su --duration-ceiling-s."""
    action_low = args.action.lower() if args.action else ""
    if args.action and action_low not in ("check", "update", "recalibrate"):
        print(json.dumps({"status": "ERROR", "verdict": "FAIL", "message": f"Azione CLI sconosciuta: {args.action!r}"}, allow_nan=False))
        return None, 1
    if args.check_only and (args.update_json is not None or args.recalibrate_flag or action_low in ("update", "recalibrate")):
        print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --check-only e strettamente read-only e vieta update/recalibrate."}, allow_nan=False))
        return None, 1
    cmd = "recalibrate" if (args.recalibrate_flag or action_low == "recalibrate") else ("update" if (args.update_json is not None or action_low == "update") else "check")
    dur_ceil = getattr(args, "duration_ceiling_s", None)
    if dur_ceil is not None:
        if isinstance(dur_ceil, bool) or not isinstance(dur_ceil, (int, float)) or not math.isfinite(float(dur_ceil)) or float(dur_ceil) <= 0.0:
            print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": f"--duration-ceiling-s non valido: atteso float finito > 0.0, ricevuto {dur_ceil!r}."}, allow_nan=False))
            return None, 1
        if cmd != "check":
            print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --duration-ceiling-s e consentito solo con check/--check-only ed e vietato su update/recalibrate."}, allow_nan=False))
            return None, 1
    return cmd, None


def _execute_qbm_check_or_update(
    args: argparse.Namespace, cmd: str, b_path: str, metrics: Dict[str, Any], use_live: bool, eff_cov: bool,
) -> Dict[str, Any]:
    """Esegue il ramo check o update con gate live coverage, --duration-ceiling-s e floors."""
    bl_opt = _safe_load_baseline_opt(b_path) if use_live else None
    fe_zero = use_live and _is_fe_only_zero_py_live(b_path, metrics, bl_opt)
    if use_live and eff_cov and "true_branch_coverage_pct" not in metrics and not (fe_zero and not bool(getattr(args, "with_coverage", False))):
        msg = "Coverage JSON mancante o illeggibile in modalita --with-coverage."
        return {"status": "ERROR" if cmd == "check" else "REJECTED", "verdict": "FAIL", "message": msg, "regressions": [{"metric": "true_branch_coverage_pct", "message": msg}], "details": msg, "live_metrics": metrics}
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
        prof = resolve_project_profile(bl_obj if isinstance(bl_obj, dict) else None, b_path, metrics=metrics)
        eff_floor = (0 if is_fe_only_external_app(bl_obj, b_path) else EXTERNAL_APP_TESTS_FLOOR) if prof == "external_app" else resolve_effective_floors(b_path, metrics)[0]
        gate_err = _qbm_sub_attr("ratchet_core", "_validate_legitimate_update_gate")(metrics, min_floor=eff_floor)
        if gate_err is not None:
            return {"status": "SUCCESS", "verdict": "FAIL", "regressions": gate_err.get("regressions", []), "details": gate_err.get("message", "Live pytest gate failed."), "live_metrics": metrics}
        res["live_metrics"] = metrics
    return res


def _resolve_cli_baseline_path(args: argparse.Namespace) -> str:
    if args.file_flag or args.pos_file:
        return str(args.file_flag or args.pos_file)
    fn = _facade_attr("_resolve_default_baseline_path", _resolve_default_baseline_path)
    params, has_var = _inspect_fn_params(fn)
    lane_id = getattr(args, "lane_id", None)
    if lane_id and (has_var or "lane_id" in params):
        return str(fn(lane_id=lane_id))
    return str(fn())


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
