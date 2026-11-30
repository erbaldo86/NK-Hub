# -*- coding: utf-8 -*-
"""Verificatori crittografici delle prove in RAM per TokenBroker (pure stdlib -S)."""

from __future__ import annotations

import hmac
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.lane_paths import is_lane_container_entry
from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_common.lane_registry_io import _resolve_existing_registry_path
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest
from _internal.nk_common.report_signing import verify_report_payload
from _internal.nk_common.staging_manifest import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
from _internal.win32_2pc_engine.constants import IGNORED_STAGING_SUFFIXES, TwoPhaseCommitError
from _internal.win32_2pc_engine.guards_ratchet import _verify_quality_baseline_ratchet
from _internal.win32_2pc_engine.mutex import Win32NamedMutex
from _internal.win32_2pc_engine.tensor_session_guard import (
    _assert_slot_lane_match, _assert_slot_repo_hash_match, _read_active_regular_text,
    _strict_loads_active_json, _verify_active_hmac_and_ttl, resolve_slot_mutex_for_2pc, resolve_slot_path_for_2pc,
)

_CODE_FILE_SUFFIXES = frozenset((".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".ps1", ".sh"))


def _collect_staged_rel_paths(stg_dir: Path, excl_lanes: bool) -> List[str]:
    rels: List[str] = []
    for fp in sorted(stg_dir.rglob("*")):
        if not fp.is_file() or "__pycache__" in fp.parts:
            continue
        rel = fp.relative_to(stg_dir)
        if (excl_lanes and is_lane_container_entry(rel.parts)) or rel.as_posix() in (".gitkeep", ".deleted_files.json") or fp.suffix.lower() in IGNORED_STAGING_SUFFIXES:
            continue
        rels.append(rel.as_posix())
    del_man = stg_dir / ".deleted_files.json"
    if is_reparse_entry(del_man):
        raise ValueError(f"Reparse point vietato su .deleted_files.json: {del_man}")
    if del_man.is_file():
        rels.extend(parse_deleted_files_manifest(del_man))
    return rels


def _norm_rel_scope_str(raw: Any) -> Tuple[str, bool]:
    s = str(raw or "").replace("\\", "/").strip()
    while "//" in s:
        s = s.replace("//", "/")
    while s.startswith("./"):
        s = s[2:]
    if not s or s.startswith("/") or s == ".":
        return "", False
    parts = [p for p in s.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return "", False
    norm = "/".join(parts).lower()
    return (norm + "/" if s.endswith("/") else norm), True


def _scope_covers_all_paths(scope_prefixes: Sequence[str], rel_paths: Sequence[str]) -> Optional[str]:
    norm_scopes = [sp for raw_sp in scope_prefixes for sp, ok in (_norm_rel_scope_str(raw_sp),) if ok]
    if not norm_scopes:
        return "scope_prefixes vuoto o non valido"
    for rp in rel_paths:
        rp_low, rp_ok = _norm_rel_scope_str(rp)
        if not rp_ok:
            return f"percorso staging non valido per scope_prefixes: {rp}"
        rp_clean = rp_low.rstrip("/")
        if not any(rp_clean == sp.rstrip("/") or rp_clean.startswith(sp if sp.endswith("/") else f"{sp}/") for sp in norm_scopes):
            return f"percorso staging fuori scope_prefixes grant: {rp}"
    return None


def _load_report_obj(report: Optional[Union[str, Path, Mapping[str, Any]]], label: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if report is None:
        return None, f"{label} report mancante"
    if isinstance(report, (str, Path)):
        rp = Path(report)
        if rp.is_symlink() or is_reparse_entry(rp) or is_reparse_entry(rp.parent) or not rp.is_file():
            return None, f"{label} report assente o reparse: {rp}"
        try:
            obj = json.loads(rp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return None, f"{label} report JSON non valido: {exc}"
        return (obj, None) if isinstance(obj, dict) else (None, f"{label} report non e dict JSON")
    return (dict(report), None) if isinstance(report, Mapping) else (None, f"{label} report tipo non supportato")


def _is_dast_holdout_bad(dast_d: Dict[str, Any]) -> bool:
    f_ho, ho_chk = dast_d.get("f_holdout"), dast_d.get("holdout_verification")
    if dast_d.get("holdout_passed") is not True:
        return True
    if isinstance(f_ho, bool) or not isinstance(f_ho, (int, float)) or not math.isfinite(float(f_ho)) or float(f_ho) != 0.0:
        return True
    return not isinstance(ho_chk, dict) or ho_chk.get("executed") is not True or ho_chk.get("passed") is not True


def _has_dast_holdout_or_evaluator(dast_d: Dict[str, Any]) -> bool:
    prof_low = str(dast_d.get("profile") or "").strip().lower()
    ho_chk = dast_d.get("holdout_verification")
    return (
        prof_low == "evaluator"
        and dast_d.get("holdout_passed") is True
        and isinstance(ho_chk, dict)
        and ho_chk.get("executed") is True
        and ho_chk.get("passed") is True
    )


def _validate_dast_claims(dast_d: Dict[str, Any]) -> Optional[str]:
    status_up = str(dast_d.get("status") or "").strip().upper()
    if dast_d.get("dry_run") or dast_d.get("is_dry_run") or status_up != "PASS" or dast_d.get("passed") is not True:
        return f"dast report non PASS o dry-run (status={status_up or 'MISSING'})"
    if not _has_dast_holdout_or_evaluator(dast_d):
        return "dast richiede profile=='evaluator' e holdout_verification esplicito"
    return "dast f_holdout != 0" if _is_dast_holdout_bad(dast_d) else None


def _verify_dast_proof(
    root: Path, stg_sha: str, dast_report: Optional[Union[str, Path, Mapping[str, Any]]],
    report_key_path: Optional[Union[str, Path]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    dast_d, load_err = _load_report_obj(dast_report, "dast")
    if load_err or dast_d is None:
        return None, load_err or "dast report mancante"
    ok, reason = verify_report_payload("dast", dast_d, root, stg_sha, key_path=report_key_path)
    if not ok:
        return None, f"dast hmac non valido: {reason}"
    if claim_err := _validate_dast_claims(dast_d):
        return None, claim_err
    return dast_d, None


def _has_code_files(rel_paths: Sequence[str]) -> bool:
    return any(Path(str(rp)).suffix.lower() in _CODE_FILE_SUFFIXES for rp in rel_paths)


def _check_rsi_conflict_and_penalty(rsi_d: Dict[str, Any]) -> Optional[str]:
    if rsi_d.get("epistemic_conflict") is True:
        return "rsi epistemic_conflict attivo"
    unm_comp = rsi_d.get("unmeasured_components")
    if unm_comp is not None and (not isinstance(unm_comp, (list, tuple)) or len(unm_comp) > 0):
        return "rsi unmeasured_components non vuoto"
    gp = rsi_d.get("gaming_penalty", 0)
    if isinstance(gp, bool) or not isinstance(gp, (int, float)) or not math.isfinite(float(gp)) or float(gp) != 0.0:
        return f"rsi gaming_penalty != 0 ({gp!r})"
    return None


def _check_rsi_certification_fields(rsi_d: Dict[str, Any], has_code_files: bool) -> Optional[str]:
    cert_tier = str(rsi_d.get("certification_tier") or "").strip().upper()
    if has_code_files and cert_tier == "STATIC_PASS":
        return "rsi STATIC_PASS vietato su file di codice"
    if cert_tier != "CERTIFIED_PASS":
        return f"rsi certification_tier != CERTIFIED_PASS ({cert_tier or 'MISSING'})"
    rsi_status = str(rsi_d.get("status") or rsi_d.get("final_status") or "").strip().upper()
    if rsi_status != "CONVERGED_OPTIMAL":
        return f"rsi status != CONVERGED_OPTIMAL ({rsi_status or 'MISSING'})"
    return _check_rsi_conflict_and_penalty(rsi_d)


def _check_rsi_scores(rsi_d: Dict[str, Any]) -> Optional[str]:
    g_hard, q_v2 = rsi_d.get("g_hard"), rsi_d.get("q_v2")
    if isinstance(g_hard, bool) or g_hard != 1:
        return f"rsi g_hard != 1 ({g_hard!r})"
    if isinstance(q_v2, bool) or not isinstance(q_v2, (int, float)) or not math.isfinite(float(q_v2)) or float(q_v2) < 100.0 - 1e-9:
        return f"rsi q_v2 < 100.0 ({q_v2!r})"
    return None


def _verify_rsi_proof(
    root: Path, stg_sha: str, rsi_report: Optional[Union[str, Path, Mapping[str, Any]]],
    report_key_path: Optional[Union[str, Path]], *, has_code_files: bool = True,
) -> Optional[str]:
    rsi_d, load_err = _load_report_obj(rsi_report, "rsi")
    if load_err or rsi_d is None:
        return load_err or "rsi report mancante"
    ok, reason = verify_report_payload("rsi", rsi_d, root, stg_sha, key_path=report_key_path)
    if not ok:
        return f"rsi hmac non valido: {reason}"
    if rsi_d.get("dry_run") or rsi_d.get("passed") is not True:
        return "rsi report dry-run o non passed"
    unm = rsi_d.get("unmeasured_reasons")
    if unm is not None and (not isinstance(unm, (list, tuple)) or len(unm) > 0):
        return f"rsi unmeasured_reasons non vuoto: {unm!r}"
    return _check_rsi_certification_fields(rsi_d, has_code_files) or _check_rsi_scores(rsi_d)


def _verify_slot_proof(root: Path, norm_lane: Optional[str], stg_sha: str, conv_id: Optional[str] = None) -> Optional[str]:
    slot_p = resolve_slot_path_for_2pc(root, lane_id=norm_lane)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=norm_lane), timeout_ms=5000, is_path=False):
        try:
            raw_txt = _read_active_regular_text(slot_p)
            if raw_txt is None:
                return f"slot Tensor-RSI assente: {slot_p.name}"
            payload = _strict_loads_active_json(raw_txt, slot_p)
            _verify_active_hmac_and_ttl(payload)
            _assert_slot_lane_match(payload, norm_lane)
            _assert_slot_repo_hash_match(payload, root)
        except TwoPhaseCommitError as exc:
            return str(exc)
        slot_cid = str(payload.get("conv_id") or payload.get("conversation_id") or payload.get("owner_cid") or "").strip()
        if slot_cid and conv_id and not hmac.compare_digest(slot_cid, str(conv_id).strip()):
            return f"slot Tensor-RSI conv_id mismatch: {slot_cid!r}"
        if payload.get("accepted") is not True or payload.get("strict_verified") is not True:
            return "slot Tensor-RSI non approvato o privo di strict_verified=True"
        if not hmac.compare_digest(str(payload.get("staging_manifest_sha256") or "").strip().lower(), stg_sha.lower()):
            return "slot Tensor-RSI staging_manifest_sha256 mismatch"
    return None


def _verify_lane_ownership_if_needed(root: Path, norm_lane: Optional[str], conv_id: str) -> Optional[str]:
    if norm_lane is None:
        return None
    try:
        ok, code = verify_lane_access(root, norm_lane, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        return f"lane_access_denied:{exc}"
    if ok:
        return None
    if code == "lane_not_registered" and _resolve_existing_registry_path(root) is None:
        return None
    return f"lane_access_denied:{code}"


def _verify_baseline_and_gov_lock(root: Path, stg_dir: Path) -> Optional[str]:
    dst_bl, stg_bl = root / "nk_tracking" / "quality_baseline.json", stg_dir / "nk_tracking" / "quality_baseline.json"
    if is_reparse_entry(dst_bl) or is_reparse_entry(stg_bl):
        return "reparse point vietato su quality_baseline.json"
    if dst_bl.exists() or stg_bl.exists():
        try:
            _verify_quality_baseline_ratchet(dst_bl, stg_bl, allow_ratchet_down=False)
        except TwoPhaseCommitError as exc:
            return f"baseline ratchet fallito: {exc}"
    gov_lock = root / "nk_tracking" / "governance_lock.json"
    if is_reparse_entry(gov_lock.parent) or is_reparse_entry(gov_lock) or is_reparse_entry(root / "scripts"):
        return "reparse point vietato su governance_lock.json"
    if gov_lock.is_file():
        res = verify_oracle_lock_manifest(gov_lock, root / "scripts")
        if not res.get("passed"):
            return f"governance_lock.json corrotto o non allineato: {res.get('mismatches', ())[:3]}"
    return None
