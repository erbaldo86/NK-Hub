# -*- coding: utf-8 -*-
"""
Pacchetto interno QBM: costanti Schema v2/v3/v4/v4.1/v4.2, profili, resolver Grid-7, I/O baseline e
CLI.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import pkgutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from _internal.nk_common import VERSION, resolve_facade_attr
from _internal.nk_common.io import atomic_write_json, is_valid_sha256_hex
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401
from _internal.quality_baseline_manager.profile_bounds import (  # noqa: F401
    EXTERNAL_APP_TESTS_CEIL,
    EXTERNAL_APP_TESTS_FLOOR,
    LEAN_KERNEL_PYTEST_DURATION_CEIL,
    LEAN_KERNEL_TESTS_CEIL,
    LEAN_KERNEL_TESTS_FLOOR,
    MAX_MONKEYPATCH_DENSITY_CEIL,
    MAX_PYTEST_COVERAGE_DURATION_CEIL,
    PROFILE_BOUNDS,
    SCHEMA_VERSION_V4_1,
    SCHEMA_VERSION_V4_2,
    SCHEMA_VERSION_V4_3,
    V41_MIN_STATEMENT_COVERAGE_FLOOR,
    V41_MIN_TRUE_BRANCH_COVERAGE_FLOOR,
    V4_2_PYTEST_DURATION_CEIL,
    V4_2_TESTS_CEIL,
    get_profile_bounds,
    parse_schema_version_tuple,
    resolve_project_profile,
)

__path__ = pkgutil.extend_path(__path__, __name__)

_INTERNAL_PKG_DIR = Path(__file__).resolve().parent
_scripts_dir = _INTERNAL_PKG_DIR.parent.parent
_FACADE_MOD_NAMES: Tuple[str, ...] = (
    "quality_baseline_manager",
    "scripts.quality_baseline_manager",
)

BASELINE_FILENAME = "quality_baseline.json"
BASELINE_SCHEMA_VERSION = VERSION
DEFAULT_BASELINE_VERSION = BASELINE_SCHEMA_VERSION
SCHEMA_VERSION_V2 = 2
SCHEMA_VERSION_V3 = 3
SCHEMA_VERSION_V4 = 4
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
MAX_PYTEST_DURATION_CEIL = 25.0
MAX_PYTEST_FAST_DURATION_CEIL = 8.0
ALLOWED_GRID_IDS: FrozenSet[str] = frozenset({"G0_P0", "G0", "G1", "G2", "G3", "G4", "G5", "G6"})

REQUIRED_RATCHET_KEYS: Tuple[str, ...] = (
    "total_golden_tests",
    "unit_tests_total",
    "unit_tests_passed",
    "unit_tests_pass_pct",
    "pass_rate_pct",
    "failed_tests",
    "tests_skipped",
    "pytest_duration_s",
    "statement_coverage_pct",
    "true_branch_coverage_pct",
    "combined_coverage_pct",
    "sast_critical_violations",
    "monkeypatch_density",
)
SCHEMA_V2_LIVE_KEYS: Tuple[str, ...] = REQUIRED_RATCHET_KEYS + (
    "skills_audited",
    "crv_macro_phases",
)
PHANTOM_V1_METRIC_KEYS: FrozenSet[str] = frozenset(
    {
        "pass_rate_percent",
        "unit_tests_pass_rate",
        "golden_tests_68",
        "code_duplication_ratio",
        "cyclomatic_complexity_avg",
        "anti_crash_rules_enforced",
        "mutation_score_synthetic",
        "hallucination_rate",
        "token_efficiency_score",
        "prompt_compliance_score",
        "agent_alignment_score",
        "latency_budget_score",
        "synthetic_eval_pass_rate",
        "doc_drift_score",
        "vibe_latency_target_ms",
        "legacy_v1_compat_score",
        "eval_harness_score",
        "entropy_budget_score",
    }
)
RECALIBRATED_COUNT_KEYS = {"total_golden_tests", "unit_tests_total", "unit_tests_passed"}
BOUNDED_COUNT_KEYS = frozenset({"total_golden_tests", "unit_tests_total", "unit_tests_passed"})
INVENTORY_COUNT_KEYS: FrozenSet[str] = frozenset({"skills_audited"})
LOWER_IS_BETTER_KEYS = {
    "sast_critical",
    "sast_critical_violations",
    "rsi_residual_delta",
    "failed_tests",
    "tests_failed",
    "tests_skipped",
    "delta_k",
    "vulnerabilities",
    "errors",
    "harness_token_overhead_pct",
    "pytest_duration_s",
    "pytest_coverage_duration_s",
    "monkeypatch_density",
}

_LAZY_SUB_MAP: Dict[str, str] = {
    "_TESTSUITES_TIME_RE": "benchmark_runner",
    "_count_live_skills_overlay": "benchmark_runner",
    "_extract_coverage_totals": "benchmark_runner",
    "_load_deleted_rel": "benchmark_runner",
    "_collect_overlay_tests": "benchmark_runner",
    "_collect_overlay_py_scripts": "benchmark_runner",
    "_measure_live_sast_violations": "benchmark_runner",
    "_read_verified_signed_report": "benchmark_runner",
    "_build_qbm_env": "benchmark_runner",
    "_extract_junit_wall_s": "benchmark_runner",
    "_assign_qbm_pythonpath": "benchmark_runner",
    "_prepare_qbm_targets": "benchmark_runner",
    "_compute_qbm_counts": "benchmark_runner",
    "_format_qbm_live_result": "benchmark_runner",
    "measure_live_pytest_metrics": "benchmark_runner",
    "_oracle_anom": "ratchet_core",
    "_resolve_locked_target_file": "ratchet_core",
    "_check_single_oracle_entry": "ratchet_core",
    "_collect_lock_items": "ratchet_core",
    "_check_combined_lock_sha": "ratchet_core",
    "_resolve_lock_target_for_ws": "ratchet_core",
    "_is_full_hub_for_locks": "ratchet_core",
    "_read_lock_target_field": "ratchet_core",
    "_check_mandatory_extra_hub_locks": "ratchet_core",
    "_check_untracked_oracle_files": "ratchet_core",
    "_collect_missing_lock_anomalies": "ratchet_core",
    "_verify_oracle_lock_coherence": "ratchet_core",
    "_build_cli_parser": "cli",
    "_effective_with_coverage": "cli",
    "_should_measure_base_duration": "cli",
    "_accepted_measure_params": "cli",
    "_attach_path_measure_kwargs": "cli",
    "_set_opt_kw": "cli",
    "_call_measure_live": "cli",
    "_attach_live_metric_kwargs": "cli",
    "_attach_recal_opt_kwargs": "cli",
    "_inspect_fn_params": "cli",
    "_invoke_recalibrate_fn": "cli",
    "_should_include_staging": "cli",
    "_resolve_gov_token": "cli",
    "_live_recal_failed": "cli",
    "_run_recalibrate_cli": "cli",
    "_resolve_metrics_for_cli": "cli",
    "_run_update_cmd": "cli",
    "_check_cli_ratchet_auth": "cli",
    "_validate_safe_out_report_path": "cli",
    "_emit_signed_cov_report": "cli",
    "_maybe_emit_signed_cov_report": "cli",
    "_parse_qbm_cli_action": "cli",
    "_execute_qbm_check_or_update": "cli",
    "main": "cli",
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
    """Carica il baseline JSON (Schema v2/v3/v4/v4.1 o fallback v1) e ritorna None se assente."""
    try:
        with open(baseline_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("Il contenuto di quality_baseline.json deve essere un dizionario.")
        return data
    except FileNotFoundError:
        return None  # type: ignore[return-value]


def extract_baseline_metrics_v1_fallback(baseline: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae la sezione metriche supportando Schema v2/v3/v4/v4.1 e fallback v1 flat/annidato."""
    if "metrics" in baseline and isinstance(baseline["metrics"], dict):
        return dict(baseline["metrics"])
    return {
        bk: bv
        for bk, bv in baseline.items()
        if isinstance(bv, (int, float, dict))
        and not isinstance(bv, bool)
        and bk not in ("invariants", "metadata", "schema_version", "history")
    }


def _normalize_baseline_entry(k: str, v: Any) -> Any:
    return (
        v
        if isinstance(v, dict)
        else {
            "value": v,
            "direction": "lower_is_better" if k in LOWER_IS_BETTER_KEYS else "higher_is_better",
        }
    )


def create_default_baseline(project_name: str, metrics: dict) -> dict:
    """Crea la struttura Schema v2 di quality_baseline.json al primo commit."""
    now_iso = datetime.now().isoformat()
    filtered = {
        k: v
        for k, v in metrics.items()
        if k not in PHANTOM_V1_METRIC_KEYS
        and k not in ("grid_mode", "per_grid_counts", "project_profile", "base_duration_source")
    }
    doc: Dict[str, Any] = {
        "_version": DEFAULT_BASELINE_VERSION,
        "schema_version": SCHEMA_VERSION_V2,
        "project": project_name,
        "baseline_date": now_iso,
        "last_updated": now_iso,
        "metrics": {k: _normalize_baseline_entry(k, v) for k, v in filtered.items()},
        "ratchet_rule": "no_metric_may_worsen",
        "history": [{"timestamp": now_iso, "metrics": filtered}],
    }
    if isinstance(metrics.get("project_profile"), str) and metrics["project_profile"].strip():
        doc["project_profile"] = metrics["project_profile"].strip().lower()
    return doc


def _atomic_write_baseline(baseline_path: str, data: dict) -> None:
    """Scrive atomicamente quality_baseline.json tramite nk_common.io.atomic_write_json rifiutando
    NaN/Inf.
    """
    json.dumps(data, indent=2, ensure_ascii=True, allow_nan=False)
    abs_path = os.path.abspath(baseline_path)
    ok, err_msg = _facade_attr("atomic_write_json", atomic_write_json)(
        abs_path, data, indent=2, ensure_ascii=True
    )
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


def _staging_roots_for_grid(ws_root: Path, lane_id: Optional[str]) -> Tuple[Path, ...]:
    roots: List[Path] = []
    if lane_id:
        roots.append(resolve_staging_dir(ws_root, lane_id=lane_id)[0])
    roots.append(ws_root / ".staging")
    roots.append(ws_root)
    return tuple(dict.fromkeys(roots))


def _is_grid_workspace_active(
    ws_root: Path,
    current_metrics: Optional[Dict[str, Any]] = None,
    *,
    lane_id: Optional[str] = None,
) -> bool:
    """Attiva i floor Grid-7 solo su workspace con test_g0_p0_fast.py e test_grid_manifest.json su
    disco.
    """
    _ = current_metrics
    roots = _staging_roots_for_grid(ws_root, lane_id)
    has_p0 = any((r / "tests" / "test_g0_p0_fast.py").is_file() for r in roots)
    has_mf = any(
        (r / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").is_file()
        for r in roots
    )
    return bool(has_p0 and has_mf)


def _extract_lane_from_path(path_str: Optional[str]) -> Optional[str]:
    if not path_str:
        return None
    idx, _rel, parsed_lane = strip_staging_rel_parts(Path(path_str).resolve().parts)
    return parsed_lane if (idx >= 0 and parsed_lane) else None


def resolve_effective_floors(
    baseline_path: Optional[str] = None, current_metrics: Optional[Dict[str, Any]] = None
) -> Tuple[int, float, float, bool]:
    """Restituisce (min_tests, min_combined_cov, min_branch_cov, is_grid_mode) senza spoof."""
    lane_id = _extract_lane_from_path(baseline_path)
    grid_on = (
        _is_grid_workspace_active(
            _resolve_workspace_root_from_baseline(baseline_path), current_metrics, lane_id=lane_id
        )
        if baseline_path
        else False
    )
    if grid_on:
        return (
            GRID_GOLDEN_FLOOR,
            GRID_COMBINED_COVERAGE_FLOOR,
            GRID_TRUE_BRANCH_COVERAGE_FLOOR,
            True,
        )
    return (
        MIN_GOLDEN_TESTS_FLOOR,
        MIN_COMBINED_COVERAGE_FLOOR,
        MIN_TRUE_BRANCH_COVERAGE_FLOOR,
        False,
    )


def _resolve_lane_baseline_cand(root_dir: Path, eff_lane: Optional[str]) -> Optional[Path]:
    if not eff_lane:
        return None
    lane_cand = (
        resolve_staging_dir(root_dir, lane_id=eff_lane)[0] / "nk_tracking" / BASELINE_FILENAME
    )
    return lane_cand if lane_cand.exists() else None


def _resolve_default_baseline_path(lane_id: Optional[str] = None) -> str:
    """Risolve il percorso predefinito di quality_baseline.json rispettando .staging/lanes/<id>/."""
    s_dir = Path(_facade_attr("_scripts_dir", _scripts_dir)).resolve()
    root_dir = _strip_staging_base(s_dir) or s_dir.parent
    eff_lane = lane_id or _extract_lane_from_path(str(s_dir))
    lane_cand = _resolve_lane_baseline_cand(root_dir, eff_lane)
    if lane_cand is not None:
        return str(lane_cand)
    staging_cand = root_dir / ".staging" / "nk_tracking" / BASELINE_FILENAME
    return str(
        staging_cand if staging_cand.exists() else (root_dir / "nk_tracking" / BASELINE_FILENAME)
    )


_is_hex_sha256 = is_valid_sha256_hex


def _reject_nonfinite_json_constant(token: str) -> Any:
    raise ValueError(f"Costante JSON non finita rifiutata: {token}")
