#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validatori quality_baseline ratchet, scansione canonica staging e guardie sandbox DAST 2PC."""

from __future__ import annotations

import inspect
import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.command_ledger import verify_report_payload
from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry, is_valid_sha256_hex
from _internal.nk_common.paths import strip_staging_rel_parts

from . import constants as _consts
from .constants import TwoPhaseCommitError, _assert_no_external_reparse, _is_reparse_point, _win_long_path
from .governance_auth import authorize_governance_override

_BLOCKED_SANDBOX_STATUSES = frozenset(("FAIL", "FAILED", "ERROR", "EXPLOIT_CONFIRMED", "TIMEOUT", "TIMED_OUT", "OOM", "UNMEASURED"))
_POSITIVE_SANDBOX_STATUSES = frozenset(("PASS", "PASSED", "OK", "CLEAN", "VERIFIED", "CONVERGED_OPTIMAL"))
_POSITIVE_SANDBOX_OUTCOMES = frozenset(("PASS", "PASSED", "OK", "CLEAN", "BENIGN", "SAFE", "NO_EXPLOIT"))
_VALID_SANDBOX_PROFILES = frozenset(("builder", "evaluator"))


def _is_skipped_staging_marker(name: str, depth: int) -> bool:
    """Esclude solo .gitkeep e il manifest radice .deleted_files.json (depth == 0)."""
    return name == ".gitkeep" or (depth == 0 and name == ".deleted_files.json")


def _coerce_finite_pass_rate(raw_pr: Any) -> float:
    if isinstance(raw_pr, bool) or raw_pr is None:
        raise TwoPhaseCommitError(f"Pass rate baseline non valido: {raw_pr!r}")
    pr_val = float(raw_pr)
    if not math.isfinite(pr_val):
        raise TwoPhaseCommitError(f"Pass rate baseline non finito: {raw_pr!r}")
    return pr_val


def _parse_baseline_pass_rate(candidate_metrics: Dict[str, Any], data: Dict[str, Any]) -> Optional[float]:
    for key in ("unit_tests_pass_pct", "pass_rate_pct"):
        if key in candidate_metrics:
            pr_val = _coerce_finite_pass_rate(candidate_metrics[key])
            candidate_metrics["unit_tests_pass_pct"] = pr_val
            return pr_val
    raw_root = data.get("pass_rate_pct") if data.get("pass_rate_pct") is not None else data.get("pass_rate")
    if raw_root is None:
        return None
    pr_val = _coerce_finite_pass_rate(raw_root)
    candidate_metrics["unit_tests_pass_pct"] = pr_val
    return pr_val


def _extract_dual_schema_baseline(data: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[float], int]:
    """Estrae metriche, pass rate e numero di test supportando entrambi gli schemi baseline."""
    raw_metrics = data.get("metrics", {}) if isinstance(data.get("metrics"), dict) else {}
    candidate_metrics: Dict[str, Any] = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in raw_metrics.items()}
    pass_rate = _parse_baseline_pass_rate(candidate_metrics, data)
    total_tests = 0
    if "unit_tests_total" in candidate_metrics:
        total_tests = int(candidate_metrics["unit_tests_total"])
    elif "total_golden_tests" in candidate_metrics:
        total_tests = int(candidate_metrics["total_golden_tests"])
    elif data.get("total_tests") is not None:
        total_tests = int(data["total_tests"])
        candidate_metrics["unit_tests_total"] = total_tests
    elif data.get("golden_tests_count") is not None:
        total_tests = int(data["golden_tests_count"])
        candidate_metrics["unit_tests_total"] = total_tests
    if data.get("failed_tests") is not None and "failed_tests" not in candidate_metrics:
        candidate_metrics["failed_tests"] = int(data["failed_tests"])
    return candidate_metrics, pass_rate, total_tests


def _resolve_oracle_lock_candidate_paths(raw_path: Path) -> List[Path]:
    resolved = raw_path.resolve()
    candidates = [resolved]
    idx, rel_parts, _lane = strip_staging_rel_parts(resolved.parts)
    if idx >= 0 and rel_parts:
        base_root = Path(*resolved.parts[:idx]) if idx > 0 else Path(".")
        candidates.append((base_root.joinpath(*rel_parts)).resolve())
    return candidates


def _assert_oracle_lock_coherent(verify_lock_fn: Any, raw_paths: Sequence[Optional[Path]]) -> None:
    seen: Set[Path] = set()
    for raw_p in raw_paths:
        if raw_p is None:
            continue
        for cand in _resolve_oracle_lock_candidate_paths(raw_p):
            if cand in seen:
                continue
            seen.add(cand)
            if (lock_anomalies := verify_lock_fn(str(cand))):
                raise TwoPhaseCommitError(f"Regressione rilevata nel quality_baseline: {lock_anomalies}")


def _verify_dict_baseline_ratchet(dst_bl: Dict[str, Any], stg_bl: Optional[Union[str, Path, Dict[str, Any]]], verify_lock_fn: Any) -> Dict[str, Any]:
    cand_metrics, pass_rate, total_tests = _extract_dual_schema_baseline(dst_bl)
    if not cand_metrics or pass_rate is None:
        raise TwoPhaseCommitError("Metriche assenti o invalide nel quality_baseline.")
    if pass_rate < 100.0:
        raise TwoPhaseCommitError(f"Pass rate inferiore al 100.0% nel quality_baseline: {pass_rate}%")
    dict_paths: List[Optional[Path]] = [Path(stg_bl) if isinstance(stg_bl, (str, Path)) else None]
    for meta_obj in (dst_bl, stg_bl if isinstance(stg_bl, dict) else None):
        if isinstance(meta_obj, dict) and isinstance((ws_raw := meta_obj.get("workspace_root") or meta_obj.get("repo_root")), str) and ws_raw.strip():
            dict_paths.append(Path(ws_raw.strip()) / "nk_tracking" / "quality_baseline.json")
    _assert_oracle_lock_coherent(verify_lock_fn, dict_paths)
    return {"verdict": "PASS", "pass_rate_pct": pass_rate, "total_tests": total_tests, "metrics": cand_metrics}


def _prepare_preloaded_for_stg_v3(dst_data: Dict[str, Any], stg_data: Dict[str, Any], stg_pass: float) -> Dict[str, Any]:
    stg_sv, dst_sv = stg_data.get("schema_version"), dst_data.get("schema_version")
    if isinstance(stg_sv, int) and not isinstance(stg_sv, bool) and stg_sv >= 3 and stg_pass >= 100.0:
        cur_dst_sv = dst_sv if isinstance(dst_sv, int) and not isinstance(dst_sv, bool) else 2
        if stg_sv > cur_dst_sv:
            return {**dst_data, "schema_version": stg_sv}
    return dst_data


def _run_dual_staging_compliance_check(
    dst_path: Path, dst_data: Dict[str, Any], stg_data: Dict[str, Any], stg_metrics: Dict[str, Any],
    stg_pass: float, allow_ratchet_down: bool, eval_fn: Any,
) -> None:
    if not (isinstance(dst_data.get("metrics"), dict) and dst_data.get("metrics")):
        return
    eff_preloaded = _prepare_preloaded_for_stg_v3(dst_data, stg_data, stg_pass)
    eval_kwargs: Dict[str, Any] = {"preloaded_baseline": eff_preloaded}
    if allow_ratchet_down or "allow_ratchet_down" in inspect.signature(eval_fn).parameters:
        eval_kwargs["allow_ratchet_down"] = bool(allow_ratchet_down)
    res_bl, _ = eval_fn(str(dst_path), stg_metrics, **eval_kwargs)
    if res_bl.get("verdict") != "PASS":
        raise TwoPhaseCommitError(f"Regressione rilevata nel quality_baseline di staging: {res_bl.get('regressions')}")


def _verify_quality_baseline_ratchet(
    dst_bl: Union[str, Path, Dict[str, Any]], stg_bl: Optional[Union[str, Path, Dict[str, Any]]] = None, allow_ratchet_down: bool = False,
) -> Dict[str, Any]:
    """Verifica il rispetto del ratchet quality_baseline.json con supporto Dual-Schema v2/v3."""
    from quality_baseline_manager import _evaluate_baseline_compliance, _verify_oracle_lock_coherence

    if isinstance(dst_bl, dict):
        return _verify_dict_baseline_ratchet(dst_bl, stg_bl, _verify_oracle_lock_coherence)
    dst_path, stg_path = Path(dst_bl), (Path(stg_bl) if isinstance(stg_bl, (str, Path)) else None)
    if stg_path is not None and stg_path.exists() and dst_path.exists() and stg_path.resolve() != dst_path.resolve():
        dst_data = json.loads(dst_path.read_text(encoding="utf-8-sig"))
        stg_data = stg_bl if isinstance(stg_bl, dict) else json.loads(stg_path.read_text(encoding="utf-8-sig"))
        _, dst_pass, _ = _extract_dual_schema_baseline(dst_data)
        stg_metrics, stg_pass, stg_tot = _extract_dual_schema_baseline(stg_data)
        if not stg_metrics:
            raise TwoPhaseCommitError(f"Metriche assenti o invalide nel quality_baseline di staging: {stg_path}")
        if stg_pass is None or not math.isfinite(stg_pass):
            raise TwoPhaseCommitError(f"Pass rate assente o non valido nel quality_baseline di staging: {stg_path}")
        if stg_pass < 100.0:
            raise TwoPhaseCommitError(f"Pass rate di staging inferiore al 100.0%: {stg_pass}%")
        if dst_pass is not None and stg_pass < dst_pass:
            raise TwoPhaseCommitError(f"Regressione pass rate nel quality_baseline: {dst_pass}% -> {stg_pass}%")
        _run_dual_staging_compliance_check(dst_path, dst_data, stg_data, stg_metrics, stg_pass, allow_ratchet_down, _evaluate_baseline_compliance)
        _assert_oracle_lock_coherent(_verify_oracle_lock_coherence, [dst_path, stg_path])
        return {"verdict": "PASS", "pass_rate_pct": stg_pass, "total_tests": stg_tot, "metrics": stg_metrics}
    active_bl = dst_path if dst_path.exists() else (stg_path if stg_path is not None else dst_path)
    cand_metrics, pass_rate, total_tests = _extract_dual_schema_baseline(json.loads(active_bl.read_text(encoding="utf-8-sig")))
    if not cand_metrics:
        raise TwoPhaseCommitError(f"Metriche assenti o invalide nel quality_baseline: {active_bl}")
    if pass_rate is None or not math.isfinite(pass_rate):
        raise TwoPhaseCommitError(f"Pass rate assente o non valido nel quality_baseline: {active_bl}")
    if pass_rate < 100.0:
        raise TwoPhaseCommitError(f"Regressione rilevata nel quality_baseline ({active_bl}): pass_rate={pass_rate}%")
    _assert_oracle_lock_coherent(_verify_oracle_lock_coherence, [active_bl, dst_path, stg_path])
    return {"verdict": "PASS", "pass_rate_pct": pass_rate, "total_tests": total_tests, "metrics": cand_metrics}


def _validate_entry_name(name: str) -> None:
    if "\x00" in name or ":" in name:
        raise TwoPhaseCommitError(f"Alternate Data Stream (ADS) o ':' vietato in staging: {name!r}")
    if name != name.rstrip(". "):
        raise TwoPhaseCommitError(f"Componente percorso Win32 con punto o spazio finale vietato in staging: {name!r}")


def _classify_dir_entry(entry: os.DirEntry[str], entry_path: Path, real_root: Path) -> Tuple[bool, bool]:
    try:
        is_rep = entry.is_symlink() or (getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & _consts.FILE_ATTRIBUTE_REPARSE_POINT) != 0
    except OSError:
        is_rep = _is_reparse_point(entry_path)
    if is_rep:
        real_target = Path(os.path.realpath(str(entry_path)))
        if real_target != real_root and real_root not in real_target.parents:
            raise TwoPhaseCommitError(f"Junction o reparse point in staging punta fuori da root: {entry_path} -> {real_target}")
    try:
        return entry.is_dir(follow_symlinks=False), entry.is_file(follow_symlinks=False)
    except OSError:
        return entry_path.is_dir(), entry_path.is_file()


def _scan_staging_canonical(staging_dir: Path, real_root: Path, subdirs: Optional[List[str]] = None) -> List[Path]:
    """Scansiona staging bloccando ADS, punti/spazi finali, junction esterne e ignorando lanes/ in legacy."""
    _assert_no_external_reparse(staging_dir, real_root)
    allowed_top_subdirs, excl_lanes, collected = (set(subdirs) if subdirs else None), (Path(staging_dir).name == ".staging"), []

    def _walk_dir(curr_dir: Path, depth: int) -> None:
        raw_dir = str(curr_dir)
        scan_path = ("\\\\?\\" + str(curr_dir.resolve())) if (os.name == "nt" and not raw_dir.startswith("\\\\?\\")) else raw_dir
        try:
            with os.scandir(scan_path) as it:
                entries = sorted(list(it), key=lambda e: e.name)
        except OSError:
            with os.scandir(raw_dir) as it:
                entries = sorted(list(it), key=lambda e: e.name)
        for entry in entries:
            name = entry.name
            if name in (".", "..", ".git", "__pycache__") or (depth == 0 and excl_lanes and is_lane_container_entry((name,))):
                continue
            _validate_entry_name(name)
            entry_path = curr_dir / name
            is_dir, is_file = _classify_dir_entry(entry, entry_path, real_root)
            if is_dir:
                if not (depth == 0 and allowed_top_subdirs is not None and name not in allowed_top_subdirs):
                    _walk_dir(entry_path, depth + 1)
            elif is_file and not _is_skipped_staging_marker(name, depth) and Path(name).suffix.lower() not in _consts.IGNORED_STAGING_SUFFIXES:
                collected.append(entry_path)

    _walk_dir(staging_dir, 0)
    return collected


def _has_nested_holdout_failure(payload: Dict[str, Any]) -> bool:
    ho = payload.get("holdout_verification")
    if ho is None:
        return False
    if not isinstance(ho, dict) or ho.get("passed") is False or bool(ho.get("mismatches")) or bool(ho.get("errors")):
        return True
    return ho.get("executed") is True and ho.get("passed") is not True


def _has_holdout_failure(payload: Dict[str, Any]) -> bool:
    if payload.get("holdout_passed") is False or _has_nested_holdout_failure(payload):
        return True
    for key in ("f_holdout", "holdout_failed", "holdout_failures"):
        val = payload.get(key)
        if val is None:
            continue
        if isinstance(val, bool):
            if val:
                return True
            continue
        try:
            num = float(val)
        except (TypeError, ValueError):
            return True
        if not math.isfinite(num) or num != 0.0:
            return True
    return False


def _has_sub_report_failure(payload: Dict[str, Any]) -> bool:
    if _has_holdout_failure(payload) or payload.get("sandbox_cleaned") is False:
        return True
    if "profile" in payload and str(payload.get("profile") or "").strip().lower() not in _VALID_SANDBOX_PROFILES:
        return True
    for key in ("ast_guard", "pytest", "frontend", "appsec"):
        sub = payload.get(key)
        if sub is None:
            continue
        if not isinstance(sub, dict) or sub.get("passed") is False or (sub.get("executed") is True and sub.get("passed") is not True):
            return True
    return False


def _has_sandbox_failure_flag(payload: Dict[str, Any], status_val: str, outcome_val: str) -> bool:
    if payload.get("passed") is False or payload.get("dast_passed") is False or payload.get("success") is False:
        return True
    if _has_sub_report_failure(payload) or payload.get("timed_out") is True or payload.get("memory_exceeded") is True:
        return True
    rc = payload.get("exit_code")
    if isinstance(rc, int) and not isinstance(rc, bool) and rc != 0:
        return True
    return status_val in _BLOCKED_SANDBOX_STATUSES or outcome_val in _BLOCKED_SANDBOX_STATUSES


def _has_positive_sandbox_verdict(payload: Dict[str, Any], status_val: str, outcome_val: str) -> bool:
    if payload.get("passed") is True or payload.get("dast_passed") is True or payload.get("success") is True:
        return True
    return status_val in _POSITIVE_SANDBOX_STATUSES or outcome_val in _POSITIVE_SANDBOX_OUTCOMES


def _assert_sandbox_report_payload_valid(payload: Dict[str, Any]) -> None:
    if not isinstance(payload, dict) or not payload:
        raise TwoPhaseCommitError("Report sandbox vuoto o non valido: atteso dizionario JSON non vuoto.")
    status_val, outcome_val = str(payload.get("status", "") or "").strip().upper(), str(payload.get("outcome", "") or "").strip().upper()
    if payload.get("is_dry_run") or payload.get("dry_run") or "DRY_RUN" in status_val or "DRY_RUN" in outcome_val:
        raise TwoPhaseCommitError("Promozione bloccata: report sandbox in modalita dry-run non certificabile.")
    if _has_sandbox_failure_flag(payload, status_val, outcome_val) or not _has_positive_sandbox_verdict(payload, status_val, outcome_val):
        raise TwoPhaseCommitError(f"Promozione bloccata: report sandbox fallito o privo di verdetto positivo (status={status_val or 'MISSING'}).")


def _verify_report_hmac_envelope(
    payload: Dict[str, Any], repo_root: Optional[Path], staging_manifest_sha256: Optional[str], *, require_manifest_sha: bool = False,
) -> None:
    eff_root = repo_root if repo_root is not None else Path(str(payload.get("repo_root") or "."))
    ok, reason = verify_report_payload("dast", payload, eff_root, staging_manifest_sha256)
    if not ok:
        raise TwoPhaseCommitError(f"Promozione bloccata: firma HMAC report sandbox non valida ({reason}).")
    if require_manifest_sha:
        sig_meta = payload.get("report_signature")
        sig_stg = str(sig_meta.get("staging_manifest_sha256") or "").strip().lower() if isinstance(sig_meta, dict) else ""
        if not is_valid_sha256_hex(sig_stg):
            raise TwoPhaseCommitError("Promozione bloccata: report sandbox privo di binding staging_manifest_sha256 valido.")


def _load_sandbox_report_payload(report: Union[Path, str, Dict[str, Any]]) -> Tuple[bool, Dict[str, Any]]:
    if not isinstance(report, (str, Path)):
        if not isinstance(report, dict):
            raise TwoPhaseCommitError("Report sandbox non valido: atteso dizionario JSON.")
        return False, report
    report_path = Path(report)
    if report_path.is_symlink() or is_reparse_entry(report_path) or is_reparse_entry(report_path.parent):
        raise TwoPhaseCommitError(f"Reparse point vietato su report sandbox: {report_path}")
    if not report_path.is_file():
        raise TwoPhaseCommitError(f"Report sandbox assente: {report_path}")
    loaded = json.loads(_win_long_path(report_path).read_text(encoding="utf-8-sig"))
    if not isinstance(loaded, dict):
        raise TwoPhaseCommitError("Report sandbox non valido: atteso dizionario JSON.")
    return True, loaded


def _must_verify_sandbox_sig(from_file: bool, payload: Dict[str, Any], require_signature: Optional[bool]) -> bool:
    return (require_signature is not False) if from_file else (require_signature is True or "report_signature" in payload)


def validate_sandbox_report_not_dry_run(
    report: Union[Path, str, Dict[str, Any]], *, repo_root: Optional[Path] = None,
    staging_manifest_sha256: Optional[str] = None, require_signature: Optional[bool] = None,
) -> None:
    """Blocca 2PC se il report sandbox e dry-run, fallito, su reparse point o con HMAC/manifest non validi."""
    from_file, payload = _load_sandbox_report_payload(report)
    _assert_sandbox_report_payload_valid(payload)
    if _must_verify_sandbox_sig(from_file, payload, require_signature):
        _verify_report_hmac_envelope(payload, repo_root, staging_manifest_sha256, require_manifest_sha=(require_signature is True))


def _call_dry_run_validator(dry_run_fn: Any, target: Any, repo_root: Optional[Path], staging_manifest_sha256: Optional[str], require_signature: Optional[bool] = None) -> None:
    try:
        params = inspect.signature(dry_run_fn).parameters
    except (TypeError, ValueError):
        params = {}
    kw = {k: v for k, v in (("repo_root", repo_root), ("staging_manifest_sha256", staging_manifest_sha256), ("require_signature", require_signature)) if v is not None and k in params}
    dry_run_fn(target, **kw)


def _validate_sandbox_evidence_in_batch(
    sandbox_report: Optional[Union[str, Path, Dict[str, Any]]], staging_files: List[Path], staging_dir: Path, *,
    repo_root: Optional[Path] = None, staging_manifest_sha256: Optional[str] = None, require_signature: Optional[bool] = None,
) -> None:
    dry_run_fn = _consts._get_facade_attr("validate_sandbox_report_not_dry_run", validate_sandbox_report_not_dry_run)
    if sandbox_report is not None:
        _call_dry_run_validator(dry_run_fn, sandbox_report, repo_root, staging_manifest_sha256, require_signature)
    for stg_file in staging_files:
        rel_pos, fname = stg_file.relative_to(staging_dir).as_posix().lower(), stg_file.name.lower()
        if rel_pos.startswith("nk_tracking/") and fname.endswith(".json") and (fname.startswith("dast_report") or fname.startswith("sandbox_report")):
            _call_dry_run_validator(dry_run_fn, stg_file, repo_root, staging_manifest_sha256, require_signature)


def _enforce_batch_baseline_ratchet(
    root: Path, staging_dir: Path, staging_files: List[Path], verify_baseline: bool,
    allow_governance_override: bool, governance_override_reason: Optional[str], overridden_paths: List[str],
    governance_token: Optional[str] = None, staging_manifest_sha256: Optional[str] = None,
) -> None:
    stg_bl = staging_dir / "nk_tracking" / "quality_baseline.json"
    if not verify_baseline and not (stg_bl.is_file() and any(f.resolve() == stg_bl.resolve() for f in staging_files)):
        return
    dst_bl = root / "nk_tracking" / "quality_baseline.json"
    if not dst_bl.exists() and not stg_bl.exists():
        raise TwoPhaseCommitError(f"File quality_baseline.json mancante sia in produzione ({dst_bl}) sia in staging ({stg_bl}).")
    ratchet_fn = _consts._get_facade_attr("_verify_quality_baseline_ratchet", _verify_quality_baseline_ratchet)
    try:
        if not allow_governance_override:
            ratchet_fn(dst_bl, stg_bl, allow_ratchet_down=False)
            return
        try:
            ratchet_fn(dst_bl, stg_bl, allow_ratchet_down=False)
        except TwoPhaseCommitError:
            auth_fn = _consts._get_facade_attr("authorize_governance_override", authorize_governance_override)
            auth_kw = {"staging_manifest_sha256": staging_manifest_sha256} if (staging_manifest_sha256 is not None and "staging_manifest_sha256" in inspect.signature(auth_fn).parameters) else {}
            auth_fn(governance_override_reason, governance_token, "nk_tracking/quality_baseline.json", **auth_kw)
            ratchet_fn(dst_bl, stg_bl, allow_ratchet_down=True)
            overridden_paths.append("ratchet_down:nk_tracking/quality_baseline.json")
    except TwoPhaseCommitError:
        raise
    except Exception as exc:
        raise TwoPhaseCommitError(f"Errore durante la verifica del baseline: {exc}") from exc
