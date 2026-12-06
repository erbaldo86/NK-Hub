# -*- coding: utf-8 -*-
"""Helper pura stdlib (-S) per staging path, scope, caricamento report e claim DAST/RSI."""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.lane_paths import is_lane_container_entry
from _internal.nk_common.staging_manifest import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
from _internal.win32_2pc_engine.constants import IGNORED_STAGING_SUFFIXES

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


def _has_ancestor_reparse(path_obj: Path) -> bool:
    for anc in (path_obj, *path_obj.parents):
        if is_reparse_entry(anc):
            return True
    return False


def _is_confined_report_path(rp: Path, root: Optional[Path]) -> bool:
    try:
        cand = Path(os.path.realpath(str(rp)))
    except OSError:
        return False
    allowed_roots = [Path(os.path.realpath(tempfile.gettempdir()))]
    if root is not None:
        allowed_roots.append(Path(os.path.realpath(str(root))))
    return any(cand == base or base in cand.parents for base in allowed_roots)


def _load_report_obj(
    report: Optional[Union[str, Path, Mapping[str, Any]]], label: str, *, root: Optional[Path] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if report is None:
        return None, f"{label} report mancante"
    if isinstance(report, (str, Path)):
        rp = Path(report)
        if rp.is_symlink() or _has_ancestor_reparse(rp) or not rp.is_file():
            return None, f"{label} report assente o reparse: {rp}"
        if not _is_confined_report_path(rp, root):
            return None, f"{label} report fuori perimetro consentito: {rp}"
        try:
            obj = json.loads(rp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return None, f"{label} report JSON non valido: {exc}"
        return (obj, None) if isinstance(obj, dict) else (None, f"{label} report non e dict JSON")
    return (dict(report), None) if isinstance(report, Mapping) else (None, f"{label} report tipo non supportato")


def _is_zero_finite_number(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)) and float(val) == 0.0


def _mapping_has_dry_run(obj: Mapping[str, Any]) -> bool:
    if obj.get("dry_run") or obj.get("is_dry_run"):
        return True
    if obj.get("dry_run", False) is not False or obj.get("is_dry_run", False) is not False:
        return True
    if "DRY_RUN" in str(obj.get("status") or "").upper() or "DRY_RUN" in str(obj.get("outcome") or "").upper():
        return True
    return str(obj.get("mode") or "").strip().lower() == "dry_run"


def _has_nested_dry_run_flag(obj: Any) -> bool:
    if isinstance(obj, Mapping):
        return _mapping_has_dry_run(obj) or any(_has_nested_dry_run_flag(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_has_nested_dry_run_flag(v) for v in obj)
    return False


def _has_bad_holdout_extra_counts(dast_d: Dict[str, Any]) -> bool:
    return any(
        dast_d.get(k) is not None and not _is_zero_finite_number(dast_d[k])
        for k in ("holdout_failed", "holdout_failures")
    )


def _is_dast_holdout_bad(dast_d: Dict[str, Any]) -> bool:
    f_ho, ho_chk = dast_d.get("f_holdout"), dast_d.get("holdout_verification")
    if dast_d.get("holdout_passed") is not True or not _is_zero_finite_number(f_ho) or _has_bad_holdout_extra_counts(dast_d):
        return True
    if not isinstance(ho_chk, dict) or ho_chk.get("executed") is not True or ho_chk.get("passed") is not True:
        return True
    return bool(ho_chk.get("mismatches")) or bool(ho_chk.get("errors")) or _has_nested_dry_run_flag(ho_chk)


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


def _validate_dast_subreport_block(name: str, sub: Any) -> Optional[str]:
    if not isinstance(sub, dict) or not sub:
        return f"dast sotto-report {name} mancante o non valido"
    if _has_nested_dry_run_flag(sub):
        return f"dast sotto-report {name} in dry-run parziale"
    if sub.get("executed") is not True or sub.get("passed") is not True:
        return f"dast sotto-report {name} non eseguito o fallito"
    if name == "ast_guard" and "violations" in sub and sub["violations"] is not None:
        if isinstance(sub["violations"], bool) or not isinstance(sub["violations"], int) or sub["violations"] != 0:
            return f"dast ast_guard violations != 0 ({sub['violations']!r})"
    return None


def _check_dast_runtime_flags(dast_d: Dict[str, Any]) -> Optional[str]:
    if "sandbox_cleaned" in dast_d and dast_d.get("sandbox_cleaned") is not True:
        return "dast sandbox_cleaned != True"
    if dast_d.get("timed_out") is True or dast_d.get("memory_exceeded") is True:
        return "dast timed_out o memory_exceeded attivo"
    if "exit_code" in dast_d and dast_d["exit_code"] is not None:
        rc = dast_d["exit_code"]
        if isinstance(rc, bool) or not isinstance(rc, int) or rc != 0:
            return f"dast exit_code != 0 ({rc!r})"
    return None


def _validate_dast_subreports(dast_d: Dict[str, Any]) -> Optional[str]:
    if err := _check_dast_runtime_flags(dast_d):
        return err
    for pos_k in ("dast_passed", "success"):
        if pos_k in dast_d and dast_d[pos_k] is not True:
            return f"dast {pos_k} != True"
    for sub_k in ("ast_guard", "pytest"):
        if sub_k in dast_d:
            if sub_err := _validate_dast_subreport_block(sub_k, dast_d[sub_k]):
                return sub_err
    return None


def _validate_dast_claims(dast_d: Dict[str, Any]) -> Optional[str]:
    status_up = str(dast_d.get("status") or "").strip().upper()
    if _has_nested_dry_run_flag(dast_d) or status_up != "PASS" or dast_d.get("passed") is not True:
        return f"dast report non PASS o dry-run (status={status_up or 'MISSING'})"
    if not _has_dast_holdout_or_evaluator(dast_d):
        return "dast richiede profile=='evaluator' e holdout_verification esplicito"
    if _is_dast_holdout_bad(dast_d):
        return "dast f_holdout != 0"
    return _validate_dast_subreports(dast_d)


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


def _check_cert_tier_value(cert_tier: str, has_code_files: bool) -> Optional[str]:
    if has_code_files and cert_tier == "STATIC_PASS":
        return "rsi STATIC_PASS vietato su file di codice"
    allowed = ("CERTIFIED_PASS",) if has_code_files else ("CERTIFIED_PASS", "STATIC_PASS")
    if cert_tier not in allowed:
        return f"rsi certification_tier != CERTIFIED_PASS ({cert_tier or 'MISSING'})"
    return None


def _check_rsi_certification_fields(rsi_d: Dict[str, Any], has_code_files: bool) -> Optional[str]:
    cert_tier = str(rsi_d.get("certification_tier") or "").strip().upper()
    if (tier_err := _check_cert_tier_value(cert_tier, has_code_files)) is not None:
        return tier_err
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
