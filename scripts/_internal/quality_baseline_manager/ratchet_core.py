# [ROLE]: Quality baseline ratchet evaluator, CAS baseline mutex, oracle_lock coherence, and recalibration.
"""Valutazione conformita Ratchet Schema v2/v3/v4, CAS baseline mutex, oracle_lock, check read-only e ricalibrazione."""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from _internal.nk_common import NK_MANDATORY_HUB_LOCKS
from _internal.nk_common.io import is_reparse_entry, is_valid_sha256_hex
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest
from _internal.quality_baseline_manager import (
    CONSTITUTIONAL_GOLDEN_FLOOR, DEFAULT_BASELINE_VERSION, EXTERNAL_APP_TESTS_FLOOR, LEAN_KERNEL_PYTEST_DURATION_CEIL,
    LOWER_IS_BETTER_KEYS, MAX_PYTEST_COVERAGE_DURATION_CEIL, MAX_PYTEST_DURATION_CEIL, PHANTOM_V1_METRIC_KEYS,
    SCHEMA_VERSION_V2, SCHEMA_VERSION_V4_1, SCHEMA_VERSION_V4_2, SCHEMA_VERSION_V4_3, V4_2_PYTEST_DURATION_CEIL, _atomic_write_baseline,
    _facade_attr, _resolve_workspace_root_from_baseline, create_default_baseline, extract_baseline_metrics_v1_fallback,
    find_non_finite_metric_keys, get_profile_bounds, load_baseline, parse_schema_version_tuple,
    resolve_effective_floors, resolve_project_profile,
)
from .profile_bounds import SCHEMA_VERSION_V5_0, is_fe_only_external_app
from .ratchet_helpers import (  # noqa: F401
    _DIRECTION_SPECS, _RATCHET_DOWN_COVERAGE_KEYS, _allows_authorized_ratchet_down, _build_and_apply_recalibration,
    _check_test_floor_and_rate, _check_zero_fail_and_skip, _collect_missing_required_metrics,
    _compare_metric_regressions, _eval_bounded_grid_count, _eval_per_grid_bounds, _eval_ratchet_or_bounded_grid,
    _eval_single_regression, _gate_fail, _is_key_applicable, _metric_bound, _mirror_pass_rate_aliases,
    _ratchet_allows_coverage_key, _ratchet_allows_test_count_key, _required_keys_for_eval,
    _sanitize_and_expand_metrics, _validate_legitimate_update_gate,
)

BASELINE_CAS_CONFLICT: str = "BASELINE_CAS_CONFLICT"
_is_hex_sha256 = is_valid_sha256_hex
_MANDATORY_SUB_LOCK_TARGETS: Dict[str, Tuple[str, ...]] = {
    "oracle_lock_holdout.json": ("nk_tracking", "oracle_holdout"),
    "governance_lock.json": ("scripts",),
}


def _oracle_anom(baseline_val: Any, current_val: Any, message: str, field: Optional[str] = None) -> Dict[str, Any]:
    anom: Dict[str, Any] = {"metric": "oracle_lock_integrity", "baseline_value": baseline_val, "current_value": current_val, "direction": "higher_is_better", "message": message}
    if field is not None:
        anom["field"] = field
    return anom


def _resolve_locked_target_file(ws_root: Path, lock_target: Optional[Path], rel_entry: str) -> Optional[Path]:
    """Risolve il path fisico bloccato sul disco di produzione senza fallback verso .staging/."""
    cands = ([(lock_target / rel_entry).resolve()] if lock_target is not None else []) + [(ws_root / "tests" / rel_entry).resolve(), (ws_root / rel_entry).resolve()]
    return next((cand for cand in cands if (cand == ws_root or ws_root in cand.parents) and cand.is_file()), None)


def _check_single_oracle_entry(ws_root: Path, lock_target: Optional[Path], rel_entry: str, expected_sha: Any, raw_files: Any, raw_locked: Any, cur_effective_map: Dict[str, str]) -> Optional[Dict[str, Any]]:
    target_file = _resolve_locked_target_file(ws_root, lock_target, rel_entry)
    if target_file is None:
        return _oracle_anom("PRESENT", "MISSING", f"File registrato in oracle_lock.json mancante su disco: {rel_entry}")
    in_files_dict = isinstance(raw_files, dict) and rel_entry in raw_files
    in_locked_dict = isinstance(raw_locked, dict) and rel_entry in raw_locked
    if expected_sha is None and not in_files_dict and not in_locked_dict:
        return _oracle_anom("VALID_64HEX_SHA256", "MISSING_DIGEST", f"Voce oracle_lock.json priva di digest SHA-256 per {rel_entry}")
    if not _is_hex_sha256(expected_sha):
        return _oracle_anom("VALID_64HEX_SHA256", repr(expected_sha), f"Digest SHA-256 non valido in oracle_lock.json per {rel_entry}")
    lf_bytes = target_file.read_bytes().replace(b"\r\n", b"\n")
    lf_sha, crlf_sha = hashlib.sha256(lf_bytes).hexdigest(), hashlib.sha256(lf_bytes.replace(b"\n", b"\r\n")).hexdigest()
    if str(expected_sha).lower() not in (lf_sha, crlf_sha):
        return _oracle_anom(str(expected_sha).lower(), lf_sha, f"Mismatch SHA-256 in oracle_lock.json per {rel_entry}")
    if in_files_dict:
        cur_effective_map[rel_entry] = str(expected_sha)
    return None


def _collect_lock_items(lock_data: Dict[str, Any]) -> List[Tuple[str, Any]]:
    items: List[Tuple[str, Any]] = []
    for key in ("locked_files", "files"):
        if isinstance(raw := lock_data.get(key), dict):
            items.extend((str(k), v) for k, v in raw.items())
        elif isinstance(raw, list):
            items.extend((str(item), None) for item in raw)
    return items


def _check_combined_lock_sha(lock_data: Dict[str, Any], raw_files: Any, cur_effective_map: Dict[str, str], had_file_issue: bool) -> Optional[Dict[str, Any]]:
    if not (isinstance(raw_files, dict) and len(raw_files) > 0 and not had_file_issue):
        return None
    saved = lock_data.get("combined_sha256")
    if not isinstance(saved, str) or not _is_hex_sha256(saved):
        return _oracle_anom("VALID_64HEX_SHA256", repr(saved), "Campo combined_sha256 mancante o non valido in oracle_lock.json", field="combined_sha256")
    if len(cur_effective_map) != len(raw_files):
        return _oracle_anom(len(raw_files), len(cur_effective_map), "Copertura mappa SHA-256 incompleta in oracle_lock.json", field="combined_sha256")
    computed = hashlib.sha256(json.dumps(cur_effective_map, sort_keys=True).encode("utf-8")).hexdigest()
    return _oracle_anom(saved.lower(), computed, "Mismatch combined_sha256 in oracle_lock.json") if computed != saved.lower() else None


def _resolve_lock_target_for_ws(lock_name: str, ws_root: Path, raw_target: Any, default_sub: Optional[Path] = None) -> Optional[Path]:
    """Risolve la directory target del lock entro ws_root tollerando mirror cross-path."""
    if isinstance(raw_target, str) and raw_target.strip():
        cand_lt = (raw_p if (raw_p := Path(raw_target.strip())).is_absolute() else (ws_root / "nk_tracking" / raw_p)).resolve()
        if (cand_lt == ws_root or ws_root in cand_lt.parents) and cand_lt.exists():
            return cand_lt
        raw_low = raw_target.replace("\\", "/").rstrip("/").lower()
        for suf in ("nk_tracking/oracle_holdout", "nk_genome/configs/tensor_rsi", "scripts/_internal/tensor_rsi", "tests", "scripts"):
            if (raw_low.endswith(f"/{suf}") or raw_low == suf) and (cand_mirror := (ws_root / suf).resolve()).exists():
                return cand_mirror
    sub_parts = _MANDATORY_SUB_LOCK_TARGETS.get(lock_name)
    return ws_root.joinpath(*sub_parts).resolve() if sub_parts is not None else default_sub


def _is_full_hub_for_locks(ws_root: Path) -> bool:
    """Riconosce il repo Hub completo per verificare tutti gli NK_MANDATORY_HUB_LOCKS."""
    return (ws_root / ".agents" / "skills").is_dir() and (ws_root / "nk_genome").is_dir() and (ws_root / "scripts" / "tensor_rsi.py").is_file()


def _read_lock_target_field(lk_path: Path) -> Any:
    """Legge in modo fail-safe il campo opzionale target da un file lock JSON."""
    try:
        raw_obj = json.loads(lk_path.read_text(encoding="utf-8-sig"))
        return raw_obj.get("target") if isinstance(raw_obj, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _check_mandatory_extra_hub_locks(ws_root: Path) -> List[Dict[str, Any]]:
    """Verifica i manifest aggiuntivi in NK_MANDATORY_HUB_LOCKS tramite verify_oracle_lock_manifest."""
    anoms: List[Dict[str, Any]] = []
    for lock_name in NK_MANDATORY_HUB_LOCKS:
        if lock_name == "oracle_lock.json":
            continue
        lk_path = ws_root / "nk_tracking" / lock_name
        if not lk_path.is_file():
            anoms.append(_oracle_anom("PRESENT", "MISSING", f"File {lock_name} obbligatorio mancante.", field=lock_name))
            continue
        eff_target = _resolve_lock_target_for_ws(lock_name, ws_root, _read_lock_target_field(lk_path), default_sub=ws_root) or ws_root
        if not (res := verify_oracle_lock_manifest(lk_path, eff_target, require_hmac=(lock_name == "governance_lock.json"))).get("passed"):
            mism = "; ".join(str(x) for x in (res.get("mismatches") or [])[:5])
            anoms.append(_oracle_anom("VERIFIED", str(res.get("status") or "FAIL"), f"Integrita {lock_name} fallita: {mism}", field=lock_name))
    return anoms


def _check_untracked_oracle_files(lock_file: Path, lock_data: Dict[str, Any], ws_root: Path, lock_target: Optional[Path]) -> List[Dict[str, Any]]:
    """Rileva file non tracciati (added:) o escape nel target di oracle_lock.json (saltato in mode=pinned_subset)."""
    if str(lock_data.get("mode") or "").strip().lower() == "pinned_subset":
        return []
    raw_files = lock_data.get("files")
    if not isinstance(raw_files, dict) or not raw_files:
        return []
    eff_target = lock_target or ((ws_root / "tests") if (ws_root / "tests").is_dir() else ws_root)
    mf_res = verify_oracle_lock_manifest(lock_file, eff_target)
    if mf_res.get("passed"):
        return []
    mism = [str(x) for x in (mf_res.get("mismatches") or []) if str(x).startswith(("added:", "escaped:"))]
    return [_oracle_anom("NO_UNTRACKED_FILES", mism[0], f"File non tracciati o escape in oracle_lock.json: {', '.join(mism[:5])}")] if mism else []


def _collect_missing_lock_anomalies(ws_root: Path, b_file: Path, require_lock: Optional[bool], is_full_hub: bool) -> List[Dict[str, Any]]:
    """Segnala l'assenza di oracle_lock.json e dei lock Hub obbligatori se applicabile."""
    _ = b_file
    must_exist = require_lock if require_lock is not None else (((ws_root / ".agents" / "AGENTS.md").is_file() or (ws_root / ".agents" / "skills").is_dir()) and (ws_root / "tests").is_dir())
    anoms = [_oracle_anom("PRESENT", "MISSING", "File oracle_lock.json mancante nel workspace sovrano.")] if must_exist else []
    return anoms + (_check_mandatory_extra_hub_locks(ws_root) if is_full_hub else [])


def _verify_oracle_lock_coherence(baseline_path: str, require_lock: Optional[bool] = None) -> list:
    """Verifica fail-closed esistenza fisica, digest SHA-256, added files e lock obbligatori Hub."""
    b_file = Path(baseline_path).resolve()
    ws_root = _resolve_workspace_root_from_baseline(baseline_path) if b_file.parent.name == "nk_tracking" else b_file.parent
    is_full_hub = _is_full_hub_for_locks(ws_root)
    lock_file = next((c for c in (ws_root / "nk_tracking" / "oracle_lock.json", b_file.parent / "oracle_lock.json") if c.is_file()), None)
    if lock_file is None:
        return _collect_missing_lock_anomalies(ws_root, b_file, require_lock, is_full_hub)
    try:
        if not isinstance(lock_data := json.loads(lock_file.read_text(encoding="utf-8-sig")), dict):
            return [_oracle_anom("VALID_DICT", "INVALID_ROOT", "Il file oracle_lock.json non contiene un dizionario valido.")]
        if not (locked_items := _collect_lock_items(lock_data)):
            return [_oracle_anom("NON_EMPTY_LOCK", "EMPTY", "Il file oracle_lock.json non contiene file protetti.")]
        lock_target = _resolve_lock_target_for_ws("oracle_lock.json", ws_root, lock_data.get("target"))
        cur_effective_map: Dict[str, str] = {}
        anomalies = [a for rel_e, exp_s in locked_items if (a := _check_single_oracle_entry(ws_root, lock_target, rel_e, exp_s, lock_data.get("files"), lock_data.get("locked_files"), cur_effective_map)) is not None]
        if (comb_anom := _check_combined_lock_sha(lock_data, lock_data.get("files"), cur_effective_map, bool(anomalies))) is not None:
            anomalies.append(comb_anom)
        if not anomalies:
            anomalies.extend(_check_untracked_oracle_files(lock_file, lock_data, ws_root, lock_target))
        if is_full_hub:
            anomalies.extend(_check_mandatory_extra_hub_locks(ws_root))
        return anomalies
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return [_oracle_anom("VALID_JSON", f"ERROR: {exc}", f"Errore lettura o validazione oracle_lock.json: {exc}")]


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
    return FailClosedNamedMutex(f"Local\\NK_QualityBaseline_{repo_path_hash12(ws_root)}", wait_ms=wait_ms)


def check_baseline_cas(
    baseline_path: Union[str, Path], expected_baseline_sha256: Optional[str],
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Verifica Compare-And-Swap su quality_baseline.json prima di aggiornare in produzione."""
    actual_sha = compute_baseline_file_sha256(baseline_path)
    if expected_baseline_sha256 is None:
        return True, actual_sha, None
    exp_clean = str(expected_baseline_sha256).strip().lower()
    if actual_sha and exp_clean and hmac.compare_digest(actual_sha.lower(), exp_clean):
        return True, actual_sha, None
    msg = f"{BASELINE_CAS_CONFLICT}: quality_baseline.json modificato concorrentemente (atteso={exp_clean or '<empty>'}, attuale={actual_sha or '<missing>'})."
    err_payload: Dict[str, Any] = {
        "status": "REJECTED", "verdict": "FAIL", "error_code": BASELINE_CAS_CONFLICT,
        "expected_baseline_sha256": exp_clean, "actual_baseline_sha256": actual_sha, "message": msg,
        "regressions": [{"metric": "__baseline_cas__", "baseline_value": exp_clean, "current_value": actual_sha, "error_code": BASELINE_CAS_CONFLICT, "message": msg}],
    }
    return False, actual_sha, err_payload


def _authorize_ratchet_down_governance(
    allow_ratchet_down: bool, reason: Optional[str], governance_token: Optional[str],
    require_governance_auth: bool, *, consume_nonce: bool = True, baseline_path: Optional[str] = None,
) -> Optional[dict]:
    """Verifica token HMAC governance su ratchet-down quando richiesto da CLI o parametro."""
    if not allow_ratchet_down or (not require_governance_auth and governance_token is None):
        return None
    eff_tok = os.environ.get("NK_GOVERNANCE_TOKEN") if governance_token is None else governance_token
    if not str(eff_tok or "").strip():
        return {"status": "REJECTED", "verdict": "FAIL", "message": "Errore: --governance-token obbligatorio quando si utilizza --allow-ratchet-down.", "regressions": []}
    try:
        from _internal.nk_common.governance_token import GovernanceTokenError, verify_governance_token
    except ImportError:
        from scripts._internal.nk_common.governance_token import GovernanceTokenError, verify_governance_token  # type: ignore[no-redef]
    eff_root: Optional[Path] = None
    if baseline_path:
        bl_p = Path(baseline_path).resolve()
        eff_root = bl_p.parent.parent if bl_p.parent.name == "nk_tracking" else bl_p.parent
    try:
        verify_governance_token(eff_tok, reason, consume_nonce=consume_nonce, repo_root=eff_root)
    except GovernanceTokenError as exc:
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Governance token non valido per ratchet-down: {exc}", "regressions": []}
    return None


def _build_non_finite_compliance_err(bad_nf: List[str]) -> Tuple[dict, None]:
    return (
        {
            "status": "ERROR", "verdict": "FAIL", "message": f"Metriche non finite (NaN/Inf) rifiutate: {', '.join(bad_nf)}.",
            "regressions": [{"metric": bad_nf[0], "baseline_value": "FINITE", "current_value": "NON_FINITE", "error_code": "NON_FINITE_METRIC", "message": f"Metrica {bad_nf[0]} non finita (NaN/Inf)."}],
        },
        None,
    )


def _load_baseline_safe(
    load_fn: Callable[[str], Optional[dict]], baseline_path: str, preloaded_baseline: Optional[dict],
) -> Tuple[Optional[dict], Optional[dict]]:
    if preloaded_baseline is not None:
        return preloaded_baseline, None
    try:
        return load_fn(baseline_path), None
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        return None, {"status": "ERROR", "verdict": "FAIL", "message": f"Errore lettura baseline in {baseline_path}: {exc}", "regressions": [{"metric": "__corrupted_baseline__", "message": f"Baseline JSON corrotto: {exc}"}]}


def _resolve_compliance_floors(
    baseline: dict, baseline_path: str, effective_metrics: Dict[str, Any],
) -> Tuple[str, Any, int, float, float, float, bool, bool]:
    raw_sv = baseline.get("schema_version", 0)
    sv_tuple = parse_schema_version_tuple(raw_sv, (0, 0))
    profile = resolve_project_profile(baseline, baseline_path, metrics=effective_metrics)
    p_bounds = get_profile_bounds(profile, raw_sv)
    if sv_tuple >= (5, 0):
        return profile, raw_sv, 1, 0.0, 0.0, 0.0, False, False
    if profile == "external_app":
        tests_floor = 0 if is_fe_only_external_app(baseline, baseline_path) else EXTERNAL_APP_TESTS_FLOOR
        return profile, raw_sv, tests_floor, 0.0, 0.0, 0.0, False, False
    min_t, min_c, min_b, grid_on = resolve_effective_floors(baseline_path, effective_metrics)
    min_stmt = p_bounds["statement_coverage_floor"] if sv_tuple >= (4, 1) else 0.0
    if sv_tuple >= (4, 1):
        min_b = max(min_b, p_bounds["branch_coverage_floor"])
    return profile, raw_sv, min_t, min_c, min_b, min_stmt, grid_on, bool(p_bounds["monkeypatch_density_mandatory"])


def _evaluate_baseline_compliance(
    baseline_path: str, current_metrics: dict, project_name: str = "NK_Project",
    preloaded_baseline: Optional[dict] = None, allow_ratchet_down: bool = False, read_only: bool = False,
    *, duration_ceiling_s: Optional[float] = None,
) -> Tuple[dict, Optional[dict]]:
    load_fn = _facade_attr("load_baseline", load_baseline)
    write_fn = _facade_attr("_atomic_write_baseline", _atomic_write_baseline)
    lock_fn = _facade_attr("_verify_oracle_lock_coherence", _verify_oracle_lock_coherence)
    if duration_ceiling_s is not None and (isinstance(duration_ceiling_s, bool) or not isinstance(duration_ceiling_s, (int, float)) or not math.isfinite(float(duration_ceiling_s)) or float(duration_ceiling_s) <= 0.0):
        return ({"status": "REJECTED", "verdict": "FAIL", "message": f"duration_ceiling_s non valido: {duration_ceiling_s!r}", "regressions": [{"metric": "pytest_duration_s", "message": "duration_ceiling_s non valido"}]}, None)
    if bad_nf := find_non_finite_metric_keys(current_metrics):
        return _build_non_finite_compliance_err(bad_nf)
    baseline, load_err = _load_baseline_safe(load_fn, baseline_path, preloaded_baseline)
    if load_err is not None:
        return load_err, None
    effective_metrics = _sanitize_and_expand_metrics(current_metrics)
    if baseline is None:
        if read_only:
            return ({"status": "MISSING", "verdict": "FAIL", "message": f"Baseline assente in {baseline_path} (modalita check read-only).", "regressions": [{"metric": "__missing_baseline__", "message": f"Baseline non trovato: {baseline_path}"}]}, None)
        new_baseline = create_default_baseline(project_name, effective_metrics)
        if resolve_project_profile(None, baseline_path, metrics=current_metrics if isinstance(current_metrics, dict) else None) == "external_app":
            new_baseline["project_profile"] = "external_app"
        write_fn(baseline_path, new_baseline)
        return ({"status": "INITIALIZED", "verdict": "PASS", "message": f"Nuovo baseline di qualita inizializzato in {baseline_path}", "regressions": []}, new_baseline)
    if "metrics" in baseline and not isinstance(baseline.get("metrics"), dict):
        return ({"status": "ERROR", "verdict": "FAIL", "message": "Sezione metrics non valida nel file baseline.", "regressions": [{"metric": "metrics", "message": "Formato metrics non valido"}]}, baseline)
    profile, raw_sv, min_t, min_c, min_b, min_stmt, grid_on, mp_mand = _resolve_compliance_floors(baseline, baseline_path, effective_metrics)
    sv_tuple = parse_schema_version_tuple(raw_sv, (0, 0))
    is_v5 = sv_tuple >= (5, 0)
    is_v3, is_v4 = (sv_tuple >= (3, 0) and not is_v5), (sv_tuple >= (4, 0) and not is_v5)
    baseline_metrics = extract_baseline_metrics_v1_fallback(baseline)
    cov_dur_raw = _metric_bound(effective_metrics.get("pytest_coverage_duration_s"), "value", effective_metrics.get("pytest_coverage_duration_s"))
    cov_only_pass = (
        isinstance(current_metrics, dict)
        and current_metrics.get("base_duration_source") == "coverage_pass"
        and current_metrics.get("pytest_duration_s") is None
        and isinstance(cov_dur_raw, (int, float))
        and not isinstance(cov_dur_raw, bool)
        and math.isfinite(float(cov_dur_raw))
    )
    regressions = _compare_metric_regressions(
        baseline_metrics, effective_metrics, allow_ratchet_down,
        grid_mode=grid_on, min_tests_floor=min_t, min_comb_floor=min_c, min_branch_floor=min_b,
        allow_coverage_jitter=bool(read_only), schema_v3_bounded=is_v3, schema_v4_lean=(is_v4 and profile == "hub_lean"),
        profile=profile, schema_version=raw_sv, min_stmt_floor=min_stmt, monkeypatch_mandatory=mp_mand,
        duration_ceiling_s=float(duration_ceiling_s) if duration_ceiling_s is not None else None,
        baseline_os=baseline.get("baseline_os"), cov_only_pass=cov_only_pass,
    )
    regressions.extend(lock_fn(baseline_path))
    verdict = "FAIL" if regressions else "PASS"
    details_str = "; ".join(r.get("message", "") for r in regressions) if regressions else "Baseline e oracle_lock coerenti."
    return ({"status": "SUCCESS", "verdict": verdict, "baseline_date": baseline.get("baseline_date"), "metrics_checked": len([k for k in effective_metrics if k in baseline_metrics]), "regressions": regressions, "details": details_str}, baseline)


def _check_baseline_compliance_ro(
    baseline_path: str, current_metrics: dict, project_name: str, allow_ratchet_down: bool, *, duration_ceiling_s: Optional[float] = None,
) -> dict:
    eval_fn = _facade_attr("_evaluate_baseline_compliance", _evaluate_baseline_compliance)
    try:
        params = inspect.signature(eval_fn).parameters
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        has_ro = "read_only" in params or has_kw
        has_dur = "duration_ceiling_s" in params or has_kw
    except (TypeError, ValueError):
        has_ro, has_dur = False, False
    kw: Dict[str, Any] = {"project_name": project_name, "allow_ratchet_down": allow_ratchet_down}
    if has_ro:
        kw["read_only"] = True
    if duration_ceiling_s is not None and has_dur:
        kw["duration_ceiling_s"] = duration_ceiling_s
    compliance, _ = eval_fn(baseline_path, current_metrics, **kw)
    return compliance


def check_baseline_compliance(
    baseline_path: str, current_metrics: dict, project_name: str = "NK_Project", allow_ratchet_down: bool = False,
    *, duration_ceiling_s: Optional[float] = None,
) -> dict:
    """Verifica rigorosamente read-only che nessuna metrica corrente sia regredita."""
    return _check_baseline_compliance_ro(baseline_path, current_metrics, project_name, allow_ratchet_down, duration_ceiling_s=duration_ceiling_s)


def _sync_recalibrated_threshold_min(
    entry: Dict[str, Any], metric_key: str, raw_val: Any, min_comb_floor: float, min_branch_floor: float,
) -> None:
    """Aggiorna threshold_min su allow_ratchet_down per evitare fail al check successivo."""
    if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool) or not math.isfinite(float(raw_val)):
        return
    if "threshold_min" not in entry or metric_key not in _RATCHET_DOWN_COVERAGE_KEYS:
        return
    floor = min_branch_floor if metric_key in ("true_branch_coverage_pct", "branch_coverage_pct") else min_comb_floor
    entry["threshold_min"] = round(max(floor, float(raw_val) - 1.0), 2)


def _ratchet_up_threshold_min(entry: Dict[str, Any], metric_key: str, raw_val: Any) -> None:
    """Innalza monotonicamente threshold_min su --update positivo senza abbassarlo."""
    if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool) or not math.isfinite(float(raw_val)):
        return
    if metric_key in LOWER_IS_BETTER_KEYS or "threshold_min" not in entry:
        return
    old_t = entry.get("threshold_min")
    if isinstance(old_t, (int, float)) and not isinstance(old_t, bool) and math.isfinite(float(old_t)) and float(raw_val) > float(old_t):
        entry["threshold_min"] = float(raw_val) if isinstance(raw_val, float) else int(raw_val)


def _target_v4_duration_ceil(schema_version: Any) -> float:
    return V4_2_PYTEST_DURATION_CEIL if parse_schema_version_tuple(schema_version, (4, 0)) >= (4, 2) else LEAN_KERNEL_PYTEST_DURATION_CEIL


def _is_default_or_unset_v4_cap(cur_t: float, ceil: float) -> bool:
    return cur_t <= 0.0 or (ceil == V4_2_PYTEST_DURATION_CEIL and math.isclose(cur_t, LEAN_KERNEL_PYTEST_DURATION_CEIL, abs_tol=1e-9))


def _clamp_v4_duration_max(cur_t: float, *, schema_version: Any = 4) -> float:
    ceil = _target_v4_duration_ceil(schema_version)
    return ceil if _is_default_or_unset_v4_cap(cur_t, ceil) else min(cur_t, ceil)


def _read_finite_threshold_max(entry: Dict[str, Any]) -> float:
    raw_t = entry.get("threshold_max")
    return float(raw_t) if isinstance(raw_t, (int, float)) and not isinstance(raw_t, bool) and math.isfinite(float(raw_t)) else 0.0


def _sync_duration_threshold_max(entry: Dict[str, Any], metric_key: str, *, schema_v4_lean: bool = False, schema_version: Any = 4) -> None:
    """Imposta e preserva threshold_max >= 60.0 su coverage e budget pytest_duration_s (25.0s / 60.0s v4.2)."""
    if metric_key == "pytest_coverage_duration_s":
        entry["threshold_max"] = max(_read_finite_threshold_max(entry), MAX_PYTEST_COVERAGE_DURATION_CEIL)
    elif metric_key == "pytest_duration_s" and "threshold_max" in entry:
        cur_t = _read_finite_threshold_max(entry)
        entry["threshold_max"] = _clamp_v4_duration_max(cur_t, schema_version=schema_version) if schema_v4_lean else max(cur_t, MAX_PYTEST_DURATION_CEIL)


def _write_v2_metric_entry(
    baseline: dict, metrics_section: dict, k: str, raw_v: Any, allow_ratchet_down: bool, min_comb_floor: float, min_branch_floor: float,
    *, schema_v4_lean: bool = False, schema_version: Any = 4,
) -> None:
    v = raw_v.get("value") if isinstance(raw_v, dict) else raw_v
    if k in baseline and not isinstance(baseline[k], dict):
        baseline[k] = v
    if isinstance(metrics_section.get(k), dict):
        metrics_section[k]["value"] = v
        if allow_ratchet_down:
            _sync_recalibrated_threshold_min(metrics_section[k], k, v, min_comb_floor, min_branch_floor)
        else:
            _ratchet_up_threshold_min(metrics_section[k], k, v)
    else:
        metrics_section[k] = {"value": v, "direction": "lower_is_better" if k in LOWER_IS_BETTER_KEYS else "higher_is_better"}
    _sync_duration_threshold_max(metrics_section[k], k, schema_v4_lean=schema_v4_lean, schema_version=schema_version)


def _resolve_write_schema_version(sv_tuple: Tuple[int, int]) -> Union[int, str]:
    if sv_tuple >= (5, 0):
        return SCHEMA_VERSION_V5_0
    if sv_tuple >= (4, 3):
        return SCHEMA_VERSION_V4_3
    if sv_tuple >= (4, 2):
        return SCHEMA_VERSION_V4_2
    return SCHEMA_VERSION_V4_1 if sv_tuple >= (4, 1) else sv_tuple[0]


def _apply_v2_baseline_write(
    baseline_path: str, baseline: dict, new_metrics: dict, reason: Optional[str], write_fn: Any,
    *, allow_ratchet_down: bool = False, min_comb_floor: float = 85.0, min_branch_floor: float = 75.0,
) -> dict:
    clean_metrics = {
        k: v for k, v in new_metrics.items()
        if k not in ("__recalibrate_authorized__", "_recalibrated", "mutation_active", "grid_mode", "per_grid_counts", "project_profile", "base_duration_source") and k not in PHANTOM_V1_METRIC_KEYS
    }
    now_iso = datetime.now().isoformat()
    sv_tuple = parse_schema_version_tuple(baseline.get("schema_version"), (SCHEMA_VERSION_V2, 0))
    if sv_tuple < (SCHEMA_VERSION_V2, 0):
        sv_tuple = (SCHEMA_VERSION_V2, 0)
    is_v4 = (sv_tuple >= (4, 0)) and (resolve_project_profile(baseline, baseline_path) == "hub_lean")
    eff_sv = _resolve_write_schema_version(sv_tuple)
    baseline["_version"] = DEFAULT_BASELINE_VERSION
    baseline["schema_version"] = eff_sv
    baseline["last_updated"] = now_iso
    baseline.pop("_recalibrated", None)
    if (bds := new_metrics.get("base_duration_source")) is not None:
        baseline["base_duration_source"] = str(bds)
    metrics_section = baseline.setdefault("metrics", {})
    if isinstance(metrics_section, dict):
        metrics_section.pop("base_duration_source", None)
        for p_key in [k for k in metrics_section if k in PHANTOM_V1_METRIC_KEYS]:
            metrics_section.pop(p_key, None)
        for k, raw_v in clean_metrics.items():
            _write_v2_metric_entry(baseline, metrics_section, k, raw_v, allow_ratchet_down, min_comb_floor, min_branch_floor, schema_v4_lean=is_v4, schema_version=eff_sv)
    hist_entry: Dict[str, Any] = {"timestamp": now_iso, "metrics": clean_metrics}
    if (bds_h := new_metrics.get("base_duration_source")) is not None:
        hist_entry["base_duration_source"] = str(bds_h)
    if reason:
        hist_entry["reason"] = str(reason).strip()
    baseline.setdefault("history", []).append(hist_entry)
    write_fn(baseline_path, baseline)
    return {"status": "UPDATED", "verdict": "PASS", "message": f"Quality Baseline Schema v{eff_sv} aggiornato in {baseline_path}", "regressions": []}


def _run_locked_baseline_update(
    baseline_path: str, new_metrics: dict, allow_ratchet_down: bool, reason: Optional[str],
    expected_baseline_sha256: Optional[str], write_fn: Any, eval_fn: Any,
) -> dict:
    with baseline_mutex(baseline_path):
        cas_ok, _cur_sha, cas_err = check_baseline_cas(baseline_path, expected_baseline_sha256)
        if not cas_ok and cas_err is not None:
            return cas_err
        compliance, baseline = eval_fn(baseline_path, new_metrics, allow_ratchet_down=allow_ratchet_down)
        if compliance.get("status") == "INITIALIZED":
            return compliance
        if compliance.get("verdict") == "FAIL" or compliance.get("status") == "ERROR":
            return {"status": "REJECTED", "verdict": "FAIL", "message": compliance.get("message", "Aggiornamento rifiutato per violazione Ratchet."), "regressions": compliance.get("regressions", [])}
        if baseline is None:
            return compliance
        _prof, _sv, _mt, min_c, min_b, _ms, _gr, _mp = _resolve_compliance_floors(baseline, baseline_path, _sanitize_and_expand_metrics(new_metrics))
        return _apply_v2_baseline_write(
            baseline_path, baseline, new_metrics, reason, write_fn,
            allow_ratchet_down=allow_ratchet_down, min_comb_floor=min_c, min_branch_floor=min_b,
        )


def _resolve_update_min_floor(load_fn: Any, baseline_path: str, new_metrics: Any) -> int:
    try:
        bl_obj = load_fn(baseline_path)
    except (OSError, ValueError, json.JSONDecodeError):
        bl_obj = None
    prof = resolve_project_profile(bl_obj if isinstance(bl_obj, dict) else None, baseline_path, metrics=new_metrics if isinstance(new_metrics, dict) else None)
    if prof == "external_app":
        return 0 if is_fe_only_external_app(bl_obj if isinstance(bl_obj, dict) else None, baseline_path) else EXTERNAL_APP_TESTS_FLOOR
    return resolve_effective_floors(baseline_path, new_metrics if isinstance(new_metrics, dict) else None)[0]


def update_baseline_metrics(
    baseline_path: str, new_metrics: dict, allow_ratchet_down: bool = False, reason: Optional[str] = None,
    *, expected_baseline_sha256: Optional[str] = None, governance_token: Optional[str] = None,
    require_governance_auth: bool = False, governance_already_authorized: bool = False,
) -> dict:
    """Verifica floor dinamico (legacy 93 / Grid-7 35 / v4.1 120..500 / v4.2 120..1050 / v4.3 120..100000 / external_app 1..100000), CAS SHA-256 e Ratchet."""
    load_fn = _facade_attr("load_baseline", load_baseline)
    write_fn = _facade_attr("_atomic_write_baseline", _atomic_write_baseline)
    eval_fn = _facade_attr("_evaluate_baseline_compliance", _evaluate_baseline_compliance)
    if not governance_already_authorized and (
        auth_err := _authorize_ratchet_down_governance(allow_ratchet_down, reason, governance_token, require_governance_auth, baseline_path=baseline_path)
    ) is not None:
        return auth_err
    min_floor = _resolve_update_min_floor(load_fn, baseline_path, new_metrics)
    gate_err = _validate_legitimate_update_gate(new_metrics, min_floor=min_floor)
    if gate_err is not None:
        try:
            load_fn(baseline_path)
        except (json.JSONDecodeError, ValueError, OSError) as exc:
            return {"status": "REJECTED", "verdict": "FAIL", "message": f"Errore lettura baseline in {baseline_path}: {exc}", "regressions": [{"metric": "__corrupted_baseline__", "message": f"Baseline JSON corrotto: {exc}"}]}
        return gate_err
    return _run_locked_baseline_update(
        baseline_path, new_metrics, allow_ratchet_down, reason, expected_baseline_sha256, write_fn, eval_fn,
    )


def recalibrate_baseline(
    baseline_path: str, target_golden_tests: int = CONSTITUTIONAL_GOLDEN_FLOOR, allow_ratchet_down: bool = False,
    *, pytest_duration_s: Optional[float] = None, combined_coverage_pct: Optional[float] = None,
    statement_coverage_pct: Optional[float] = None, true_branch_coverage_pct: Optional[float] = None,
    monkeypatch_density: Optional[float] = None, reason: Optional[str] = None,
    governance_token: Optional[str] = None, require_governance_auth: bool = False,
) -> dict:
    """Ricalibra il baseline rispettando floor dinamici (legacy 93 / Grid-7 35) e allow_ratchet_down."""
    if (auth_err := _authorize_ratchet_down_governance(allow_ratchet_down, reason, governance_token, require_governance_auth, baseline_path=baseline_path)) is not None:
        return auth_err
    min_floor = _resolve_update_min_floor(_facade_attr("load_baseline", load_baseline), baseline_path, None)
    if target_golden_tests < min_floor:
        return {"status": "REJECTED", "verdict": "FAIL", "message": f"Soglia {target_golden_tests} inferiore al minimo costituzionale ({min_floor}).", "regressions": []}
    return _build_and_apply_recalibration(
        baseline_path, target_golden_tests, allow_ratchet_down, pytest_duration_s, combined_coverage_pct,
        statement_coverage_pct=statement_coverage_pct, true_branch_coverage_pct=true_branch_coverage_pct,
        monkeypatch_density=monkeypatch_density, reason=reason, update_fn=update_baseline_metrics,
        governance_token=governance_token, require_governance_auth=False, governance_already_authorized=True,
    )


__all__ = [
    "BASELINE_CAS_CONFLICT",
    "baseline_mutex",
    "check_baseline_cas",
    "check_baseline_compliance",
    "compute_baseline_file_sha256",
    "recalibrate_baseline",
    "update_baseline_metrics",
]
