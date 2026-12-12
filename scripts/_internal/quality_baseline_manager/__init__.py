# -*- coding: utf-8 -*-
"""Pacchetto interno QBM: costanti Schema v2/v3/v4, resolver Grid-7, I/O baseline e CLI."""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import math
import os
import pkgutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from _internal.nk_common import VERSION, resolve_facade_attr
from _internal.nk_common.io import atomic_write_json, is_valid_sha256_hex
from _internal.nk_common.paths import strip_staging_rel_parts
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

__path__ = pkgutil.extend_path(__path__, __name__)

_INTERNAL_PKG_DIR = Path(__file__).resolve().parent
_scripts_dir = _INTERNAL_PKG_DIR.parent.parent
_FACADE_MOD_NAMES: Tuple[str, ...] = ("quality_baseline_manager", "scripts.quality_baseline_manager")

BASELINE_FILENAME = "quality_baseline.json"
BASELINE_SCHEMA_VERSION = VERSION
DEFAULT_BASELINE_VERSION = BASELINE_SCHEMA_VERSION
SCHEMA_VERSION_V2 = 2
SCHEMA_VERSION_V3 = 3
SCHEMA_VERSION_V4 = 4
LEAN_KERNEL_TESTS_FLOOR = 80
LEAN_KERNEL_TESTS_CEIL = 350
LEAN_KERNEL_PYTEST_DURATION_CEIL = 25.0
MAX_MONKEYPATCH_DENSITY_CEIL = 0.5
MIN_GOLDEN_TESTS_FLOOR = 93
CONSTITUTIONAL_GOLDEN_FLOOR = MIN_GOLDEN_TESTS_FLOOR
MIN_COMBINED_COVERAGE_FLOOR = 85.0
MIN_TRUE_BRANCH_COVERAGE_FLOOR = 75.0
GRID_GOLDEN_FLOOR = 35
GRID_COMBINED_COVERAGE_FLOOR = 55.0
GRID_TRUE_BRANCH_COVERAGE_FLOOR = 45.0
MAX_TESTS_PER_GRID = 150
MAX_P0_TESTS = 30
MAX_TOTAL_TESTS_CEIL = 1050
MAX_PYTEST_DURATION_CEIL = 28.0
MAX_PYTEST_COVERAGE_DURATION_CEIL: float = 60.0
MAX_PYTEST_FAST_DURATION_CEIL = 8.0
ALLOWED_GRID_IDS: FrozenSet[str] = frozenset({"G0_P0", "G0", "G1", "G2", "G3", "G4", "G5", "G6"})

REQUIRED_RATCHET_KEYS: Tuple[str, ...] = (
    "total_golden_tests", "unit_tests_total", "unit_tests_passed", "unit_tests_pass_pct",
    "pass_rate_pct", "failed_tests", "tests_skipped", "pytest_duration_s",
    "statement_coverage_pct", "true_branch_coverage_pct", "combined_coverage_pct", "sast_critical_violations",
)
SCHEMA_V2_LIVE_KEYS: Tuple[str, ...] = REQUIRED_RATCHET_KEYS + ("skills_audited", "crv_macro_phases")
PHANTOM_V1_METRIC_KEYS: FrozenSet[str] = frozenset({
    "pass_rate_percent", "unit_tests_pass_rate", "golden_tests_68", "code_duplication_ratio",
    "cyclomatic_complexity_avg", "anti_crash_rules_enforced", "mutation_score_synthetic", "hallucination_rate",
    "token_efficiency_score", "prompt_compliance_score", "agent_alignment_score", "latency_budget_score",
    "synthetic_eval_pass_rate", "doc_drift_score", "vibe_latency_target_ms", "legacy_v1_compat_score",
    "eval_harness_score", "entropy_budget_score",
})
RECALIBRATED_COUNT_KEYS = {"total_golden_tests", "unit_tests_total", "unit_tests_passed"}
BOUNDED_COUNT_KEYS = frozenset({"total_golden_tests", "unit_tests_total", "unit_tests_passed"})
INVENTORY_COUNT_KEYS: FrozenSet[str] = frozenset({"skills_audited"})
LOWER_IS_BETTER_KEYS = {
    "sast_critical", "sast_critical_violations", "rsi_residual_delta", "failed_tests",
    "tests_failed", "tests_skipped", "delta_k", "vulnerabilities", "errors",
    "harness_token_overhead_pct", "pytest_duration_s", "pytest_coverage_duration_s",
    "monkeypatch_density",
}

_LAZY_SUB_MAP: Dict[str, str] = {
    "_TESTSUITES_TIME_RE": "benchmark_runner", "_count_live_skills_overlay": "benchmark_runner",
    "_extract_coverage_totals": "benchmark_runner", "_load_deleted_rel": "benchmark_runner",
    "_collect_overlay_tests": "benchmark_runner", "_collect_overlay_py_scripts": "benchmark_runner",
    "_measure_live_sast_violations": "benchmark_runner", "_read_verified_signed_report": "benchmark_runner",
    "_build_qbm_env": "benchmark_runner", "_extract_junit_wall_s": "benchmark_runner",
    "_assign_qbm_pythonpath": "benchmark_runner", "_prepare_qbm_targets": "benchmark_runner",
    "_compute_qbm_counts": "benchmark_runner", "_format_qbm_live_result": "benchmark_runner",
    "measure_live_pytest_metrics": "benchmark_runner",
    "_oracle_anom": "ratchet_core", "_resolve_locked_target_file": "ratchet_core",
    "_check_single_oracle_entry": "ratchet_core", "_collect_lock_items": "ratchet_core",
    "_check_combined_lock_sha": "ratchet_core", "_resolve_lock_target_for_ws": "ratchet_core",
    "_is_full_hub_for_locks": "ratchet_core", "_read_lock_target_field": "ratchet_core",
    "_check_mandatory_extra_hub_locks": "ratchet_core", "_check_untracked_oracle_files": "ratchet_core",
    "_collect_missing_lock_anomalies": "ratchet_core", "_verify_oracle_lock_coherence": "ratchet_core",
}


def __getattr__(name: str) -> Any:
    if sub_name := _LAZY_SUB_MAP.get(name):
        return getattr(importlib.import_module(f"{__name__}.{sub_name}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _qbm_sub_attr(sub_name: str, attr_name: str) -> Any:
    sub_mod = importlib.import_module(f"{__name__}.{sub_name}")
    return _facade_attr(attr_name, getattr(sub_mod, attr_name))


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.facade_boot.resolve_facade_attr."""
    return resolve_facade_attr(_FACADE_MOD_NAMES, attr_name, default)


def load_baseline(baseline_path: str) -> dict:
    """Carica il baseline JSON (Schema v2/v3/v4 o fallback v1) e restituisce None se assente."""
    try:
        with open(baseline_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("Il contenuto di quality_baseline.json deve essere un dizionario.")
        return data
    except FileNotFoundError:
        return None  # type: ignore[return-value]


def extract_baseline_metrics_v1_fallback(baseline: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae la sezione metriche supportando Schema v2/v3/v4 e fallback v1 flat/annidato."""
    if "metrics" in baseline and isinstance(baseline["metrics"], dict):
        return dict(baseline["metrics"])
    return {
        bk: bv for bk, bv in baseline.items()
        if isinstance(bv, (int, float, dict)) and not isinstance(bv, bool)
        and bk not in ("invariants", "metadata", "schema_version", "history")
    }


def _normalize_baseline_entry(k: str, v: Any) -> Any:
    return v if isinstance(v, dict) else {"value": v, "direction": "lower_is_better" if k in LOWER_IS_BETTER_KEYS else "higher_is_better"}


def create_default_baseline(project_name: str, metrics: dict) -> dict:
    """Crea la struttura Schema v2 di quality_baseline.json al primo commit."""
    now_iso = datetime.now().isoformat()
    filtered = {k: v for k, v in metrics.items() if k not in PHANTOM_V1_METRIC_KEYS and k not in ("grid_mode", "per_grid_counts")}
    return {
        "_version": DEFAULT_BASELINE_VERSION, "schema_version": SCHEMA_VERSION_V2,
        "project": project_name, "baseline_date": now_iso, "last_updated": now_iso,
        "metrics": {k: _normalize_baseline_entry(k, v) for k, v in filtered.items()},
        "ratchet_rule": "no_metric_may_worsen", "history": [{"timestamp": now_iso, "metrics": filtered}],
    }


def _atomic_write_baseline(baseline_path: str, data: dict) -> None:
    """Scrive atomicamente quality_baseline.json tramite nk_common.io.atomic_write_json rifiutando NaN/Inf."""
    json.dumps(data, indent=2, ensure_ascii=True, allow_nan=False)
    abs_path = os.path.abspath(baseline_path)
    ok, err_msg = _facade_attr("atomic_write_json", atomic_write_json)(abs_path, data, indent=2, ensure_ascii=True)
    if not ok:
        raise PermissionError(f"Impossibile scrivere atomicamente {abs_path}: {err_msg}")


def _extract_numeric_metric(metrics: dict, *keys: str) -> Optional[float]:
    """Estrae il primo valore numerico finito disponibile per una lista di chiavi sinonime."""
    for key in keys:
        if key in metrics:
            raw = metrics[key]
            val = raw.get("value") if isinstance(raw, dict) else raw
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                fval = float(val)
                return fval if math.isfinite(fval) else None
    return None


def find_non_finite_metric_keys(metrics: Any, prefix: str = "") -> List[str]:
    """Scansiona ricorsivamente il payload metriche rilevando float NaN o Infinity."""
    bad: List[str] = []
    if not isinstance(metrics, dict):
        return bad
    for k, v in metrics.items():
        key_path = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            bad.extend(find_non_finite_metric_keys(v, prefix=key_path))
        elif isinstance(v, (list, tuple)):
            for idx, item in enumerate(v):
                if isinstance(item, dict):
                    bad.extend(find_non_finite_metric_keys(item, prefix=f"{key_path}[{idx}]"))
                elif isinstance(item, float) and not math.isfinite(item):
                    bad.append(f"{key_path}[{idx}]")
        elif isinstance(v, float) and not math.isfinite(v):
            bad.append(key_path)
    return bad


def _strip_staging_base(path_obj: Path) -> Optional[Path]:
    """Restituisce la root sopra .staging/[lanes/<id>/] se presente nel percorso."""
    idx, _rel, _lane = strip_staging_rel_parts(path_obj.parts)
    return (Path(*path_obj.parts[:idx]) if idx > 0 else Path(".")).resolve() if idx >= 0 else None


def _resolve_workspace_root_from_baseline(baseline_path: str) -> Path:
    """Risolve la root del workspace partendo dal percorso di quality_baseline.json."""
    b_file = Path(baseline_path).resolve()
    if (stripped := _strip_staging_base(b_file)) is not None:
        return stripped
    return b_file.parent.parent if b_file.parent.name == "nk_tracking" else b_file.parent


def _is_grid_workspace_active(ws_root: Path, current_metrics: Optional[Dict[str, Any]] = None) -> bool:
    """Attiva i floor Grid-7 solo su workspace con test_g0_p0_fast.py e test_grid_manifest.json su disco."""
    _ = current_metrics
    has_p0 = (ws_root / "tests" / "test_g0_p0_fast.py").is_file() or (ws_root / ".staging" / "tests" / "test_g0_p0_fast.py").is_file()
    has_mf = (ws_root / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").is_file() or (ws_root / ".staging" / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").is_file()
    return bool(has_p0 and has_mf)


def resolve_effective_floors(baseline_path: Optional[str] = None, current_metrics: Optional[Dict[str, Any]] = None) -> Tuple[int, float, float, bool]:
    """Restituisce (min_tests, min_combined_cov, min_branch_cov, is_grid_mode) senza spoof caller."""
    grid_on = _is_grid_workspace_active(_resolve_workspace_root_from_baseline(baseline_path), current_metrics) if baseline_path else False
    if grid_on:
        return GRID_GOLDEN_FLOOR, GRID_COMBINED_COVERAGE_FLOOR, GRID_TRUE_BRANCH_COVERAGE_FLOOR, True
    return MIN_GOLDEN_TESTS_FLOOR, MIN_COMBINED_COVERAGE_FLOOR, MIN_TRUE_BRANCH_COVERAGE_FLOOR, False


def _resolve_default_baseline_path() -> str:
    """Risolve il percorso predefinito di quality_baseline.json nel workspace."""
    s_dir = Path(_facade_attr("_scripts_dir", _scripts_dir)).resolve()
    root_dir = _strip_staging_base(s_dir) or s_dir.parent
    staging_cand = root_dir / ".staging" / "nk_tracking" / BASELINE_FILENAME
    return str(staging_cand if staging_cand.exists() else (root_dir / "nk_tracking" / BASELINE_FILENAME))


_is_hex_sha256 = is_valid_sha256_hex


def _reject_nonfinite_json_constant(token: str) -> Any:
    raise ValueError(f"Costante JSON non finita rifiutata: {token}")


def _resolve_lean_kernel_duration_ceil(schema_v4_lean: bool) -> float:
    """Restituisce il tetto durata non-coverage attivo per Lean Kernel Schema v4 o v2/v3."""
    return LEAN_KERNEL_PYTEST_DURATION_CEIL if schema_v4_lean else MAX_PYTEST_DURATION_CEIL


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI per il gestore del Ratchet di qualita."""
    parser = argparse.ArgumentParser(description="Gestore Ratchet Qualita NK Hub (Schema v2/v3/v4)")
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
    """Abilita la misura della durata base reale senza coverage su update e recalibrate."""
    return cmd in ("update", "recalibrate")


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


def _set_opt_kw(kwargs: Dict[str, Any], params: Any, accepts_kw: bool, key: str, val: Any) -> None:
    if val is not None and (accepts_kw or key in params):
        kwargs[key] = val


def _attach_live_metric_kwargs(
    kwargs: Dict[str, Any], params: Any, accepts_kw: bool, live_metrics: Optional[Dict[str, Any]],
) -> None:
    if isinstance(live_metrics, dict):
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


def _check_cli_ratchet_auth(args: argparse.Namespace, cmd: str) -> Optional[int]:
    if not args.allow_ratchet_down:
        return None
    if not args.reason or not str(args.reason).strip():
        print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --reason obbligatorio quando si utilizza --allow-ratchet-down."}, allow_nan=False))
        return 1
    auth_fn = _qbm_sub_attr("ratchet_core", "_authorize_ratchet_down_governance")
    if (auth_err := auth_fn(True, args.reason, _resolve_gov_token(args), True, consume_nonce=(cmd == "check"))) is not None:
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
    from _internal.nk_common.io import compute_staging_manifest_sha256, is_reparse_entry
    from _internal.nk_common.paths import resolve_staging_dir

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
    ok, err = atomic_write_json(out_p, sign_report_payload("cov", cov_doc, ws_root, stg_sha), sort_keys=False, indent=2, reparse_check=is_reparse_entry)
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
    """Valida l'azione CLI e verifica il blocco read-only di --check-only."""
    action_low = args.action.lower() if args.action else ""
    if args.action and action_low not in ("check", "update", "recalibrate"):
        print(json.dumps({"status": "ERROR", "verdict": "FAIL", "message": f"Azione CLI sconosciuta: {args.action!r}"}, allow_nan=False))
        return None, 1
    if args.check_only and (args.update_json is not None or args.recalibrate_flag or action_low in ("update", "recalibrate")):
        print(json.dumps({"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --check-only e strettamente read-only e vieta update/recalibrate."}, allow_nan=False))
        return None, 1
    cmd = "recalibrate" if (args.recalibrate_flag or action_low == "recalibrate") else ("update" if (args.update_json is not None or action_low == "update") else "check")
    return cmd, None


def _execute_qbm_check_or_update(
    args: argparse.Namespace, cmd: str, b_path: str, metrics: Dict[str, Any], use_live: bool, eff_cov: bool,
) -> Dict[str, Any]:
    """Esegue il ramo check o update con gate live coverage e floors."""
    if use_live and eff_cov and "true_branch_coverage_pct" not in metrics:
        msg = "Coverage JSON mancante o illeggibile in modalita --with-coverage."
        return {"status": "ERROR" if cmd == "check" else "REJECTED", "verdict": "FAIL", "message": msg, "regressions": [{"metric": "true_branch_coverage_pct", "message": msg}], "details": msg, "live_metrics": metrics}
    if cmd == "update":
        return _run_update_cmd(args, b_path, metrics)
    res = _qbm_sub_attr("ratchet_core", "check_baseline_compliance")(b_path, metrics, allow_ratchet_down=bool(args.allow_ratchet_down))
    if use_live and res.get("verdict") == "PASS":
        eff_floor, _, _, _ = resolve_effective_floors(b_path, metrics)
        gate_err = _qbm_sub_attr("ratchet_core", "_validate_legitimate_update_gate")(metrics, min_floor=eff_floor)
        if gate_err is not None:
            return {"status": "SUCCESS", "verdict": "FAIL", "regressions": gate_err.get("regressions", []), "details": gate_err.get("message", "Live pytest gate failed."), "live_metrics": metrics}
        res["live_metrics"] = metrics
    return res


def main() -> int:
    """Gestisce l'interfaccia CLI del Quality Baseline Manager."""
    args = _build_cli_parser().parse_args()
    cmd, err_action = _parse_qbm_cli_action(args)
    if err_action is not None or cmd is None:
        return 1
    if (auth_rc := _check_cli_ratchet_auth(args, cmd)) is not None:
        return auth_rc
    b_path = args.file_flag or args.pos_file or _facade_attr("_resolve_default_baseline_path", _resolve_default_baseline_path)()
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
