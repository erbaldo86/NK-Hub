# -*- coding: utf-8 -*-
"""Helper di supporto per verifica ecosistema Guardia G6 e firma report RSI."""

from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.lane_lease_probe import is_active_2pc_dot_tmp
from _internal.nk_common.report_signing import resolve_report_signing_hmac_key_path, sign_report_payload
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256
from _internal.rsi_convergence_engine.constants import RSIDefectVector
from _internal.rsi_convergence_engine.eco_audits import report_is_dry_run_impl as _report_is_dry_run
from _internal.rsi_convergence_engine.ecosystem_gates_ext import (
    audit_builder_ecosystem_gates_ext as _audit_builder_ecosystem_gates,
    build_q_v2_kwargs_ext,
)
from _internal.rsi_convergence_engine.lane_audit_helpers import build_lane_optional_kwargs, resolve_audit_staging_dir
from _internal.rsi_convergence_engine.profiles import RSIProfileRegistry, compute_fitness_v2, verify_ste100_compliance
from _internal.rsi_convergence_engine.vibe_report_helpers import audit_sast_report_payload

_ORIG_MAP = {
    "is_active_2pc_dot_tmp": is_active_2pc_dot_tmp,
    "resolve_report_signing_hmac_key_path": resolve_report_signing_hmac_key_path,
    "sign_report_payload": sign_report_payload,
    "compute_staging_manifest_sha256": compute_staging_manifest_sha256,
    "_report_is_dry_run": _report_is_dry_run,
    "_audit_builder_ecosystem_gates": _audit_builder_ecosystem_gates,
    "build_q_v2_kwargs_ext": build_q_v2_kwargs_ext,
    "build_lane_optional_kwargs": build_lane_optional_kwargs,
    "resolve_audit_staging_dir": resolve_audit_staging_dir,
    "RSIProfileRegistry": RSIProfileRegistry,
    "compute_fitness_v2": compute_fitness_v2,
    "verify_ste100_compliance": verify_ste100_compliance,
    "audit_sast_report_payload": audit_sast_report_payload,
}


def _ev_attr(name: str, local_val: Any) -> Any:
    """Risolve dinamicamente simboli patchati su ecosystem_verify senza import circolare."""
    orig = _ORIG_MAP.get(name)
    if orig is not None and local_val is not orig:
        return local_val
    mod = sys.modules.get(f"{__package__}.ecosystem_verify") if __package__ else None
    return getattr(mod, name, local_val) if mod is not None else local_val


def _collect_overlay_rule_names(engine: Any, root: Path, cand_kw: Dict[str, Any]) -> List[str]:
    """Raccoglie i nomi file .md delle regole .agents/rules/ in Overlay Union."""
    res_stg = _ev_attr("resolve_audit_staging_dir", resolve_audit_staging_dir)
    bld_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)
    stg_dir, _ = res_stg(root, lane_id=cand_kw.get("lane_id"), staging_dir=cand_kw.get("staging_dir"))
    del_kw = bld_kw(engine._load_staging_deleted_set, {}, lane_id=cand_kw.get("lane_id"), staging_dir=cand_kw.get("staging_dir"))
    deleted_rel = engine._load_staging_deleted_set(root, **del_kw) if hasattr(engine, "_load_staging_deleted_set") else set()
    rule_names: Set[str] = set()
    for base_d, is_prod in ((stg_dir / ".agents" / "rules", False), (root / ".agents" / "rules", True)):
        if not base_d.is_dir():
            continue
        for md_f in sorted(base_d.glob("*.md")):
            if not (is_prod and f".agents/rules/{md_f.name}" in deleted_rel):
                rule_names.add(md_f.name)
    return sorted(rule_names)


def _resolve_agents_rule_files(engine: Any, root: Path, cand_kw: Dict[str, Any]) -> List[Path]:
    """Risolve i path effettivi delle regole AGENTS e Root Bridge."""
    collect_fn = _ev_attr("_collect_overlay_rule_names", _collect_overlay_rule_names)
    cands = [engine._resolve_candidate(root, f".agents/rules/{name}", **cand_kw) for name in collect_fn(engine, root, cand_kw)]
    cands.append(engine._resolve_candidate(root, ".agents/plugins/nk-gate/rules/AGENTS.md", **cand_kw))
    if root.name == "NK_Hub":
        cands.append(root.parent / ".agents" / "AGENTS.md")
    return [p for p in cands if p.exists()]


def _audit_agents_md_budget(
    engine: Any, root: Path, verified_files: List[Path],
    measured_components: List[str], checks: Dict[str, Any], violations: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> None:
    """Verifica il budget byte e la conformita STE100 di AGENTS.md."""
    bld_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)
    rules_fn = _ev_attr("_resolve_agents_rule_files", _resolve_agents_rule_files)
    ste_fn = _ev_attr("verify_ste100_compliance", verify_ste100_compliance)
    cand_kw = bld_kw(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
    agents_md = engine._resolve_candidate(root, ".agents/AGENTS.md", **cand_kw)
    if not agents_md.exists():
        return
    rule_files = rules_fn(engine, root, cand_kw)
    verified_files.extend([agents_md, *rule_files])
    measured_components.insert(0, "agents_md")
    agents_bytes = agents_md.stat().st_size
    crash_bytes = sum(p.stat().st_size for p in rule_files)
    combined_bytes = agents_bytes + crash_bytes
    budget_ok = agents_bytes < 24000 and combined_bytes < 26000
    if not budget_ok:
        violations.append(f"AGENTS.md supera il limite di 24000 byte ({agents_bytes} B, combinato {combined_bytes} B).")
    agents_text = agents_md.read_text(encoding="utf-8", errors="replace")
    ste_res = ste_fn(agents_text)
    agents_ste_warnings = list(ste_res["violations"][:5]) if "[RULE-STE100]" in agents_text and not ste_res["passed"] else []
    checks["agents_md"] = {"passed": budget_ok, "agents_bytes": agents_bytes, "combined_bytes": combined_bytes, "ste100_passed": ste_res["passed"], "ste100_warnings": agents_ste_warnings}


def _scan_dirty_orphans(root: Path) -> List[str]:
    """Scansiona *.tmp/*.bak orfani esentando solo i dot-tmp 2PC < 15s con lease/write-set vivo."""
    probe_fn = _ev_attr("is_active_2pc_dot_tmp", is_active_2pc_dot_tmp)
    dirty_orphans: List[str] = []
    for scan_d in (root, root / "nk_genome", root / "scripts", root / ".agents"):
        if not scan_d.is_dir():
            continue
        for pat in ("*.tmp", "*.bak"):
            for fpath in sorted(scan_d.glob(pat)):
                if probe_fn(fpath, root):
                    continue
                rel_orph = str(fpath.relative_to(root)).replace("\\", "/")
                if rel_orph not in dirty_orphans:
                    dirty_orphans.append(rel_orph)
    return dirty_orphans


def _build_sast_report_kwargs(repo_root: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    """Costruisce i kwargs compatibili per audit_sast_report_payload."""
    sast_fn = _ev_attr("audit_sast_report_payload", audit_sast_report_payload)
    try:
        s_params = inspect.signature(sast_fn).parameters
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in s_params.values())
    except (TypeError, ValueError):
        s_params, has_kw = {}, False
    kw: Dict[str, Any] = {}
    if repo_root is not None and (has_kw or "repo_root" in s_params):
        kw["repo_root"] = repo_root
    if strict_verify and (has_kw or "require_hmac" in s_params):
        kw["require_hmac"] = True
    return kw


def _apply_external_sast_report(
    sast_report: Optional[Path | str], checks: Dict[str, Any], unmeasured_components: List[str],
    violations: List[str], sast_mojibake: Dict[str, Any],
    *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> None:
    """Valuta un report SAST esterno e aggiorna checks/violations."""
    if sast_report is None:
        return
    kw_fn = _ev_attr("_build_sast_report_kwargs", _build_sast_report_kwargs)
    sast_fn = _ev_attr("audit_sast_report_payload", audit_sast_report_payload)
    kw = kw_fn(repo_root, strict_verify)
    sast_rep_chk = sast_fn(sast_report, **kw) if kw else sast_fn(sast_report)
    checks["sast_report"] = sast_rep_chk
    if sast_rep_chk.get("passed", False):
        return
    unmeasured_components.append("sast_report")
    sast_mojibake["sast_critical"] = max(int(sast_mojibake["sast_critical"]), int(sast_rep_chk.get("sast_critical", 1)))
    for sv in sast_rep_chk.get("violations", []):
        if sv not in violations:
            violations.append(sv)


def _call_scan_sast_compat(
    engine: Any, root: Path, sast_report: Optional[Path | str], lane_id: Optional[str], staging_dir: Optional[Path],
) -> Dict[str, Any]:
    """Invoca engine._scan_sast_and_mojibake passando lane_id/staging_dir se supportati."""
    bld_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)
    kw = bld_kw(
        engine._scan_sast_and_mojibake, {"sast_report": sast_report}, lane_id=lane_id, staging_dir=staging_dir
    )
    return engine._scan_sast_and_mojibake(root, **kw)


def _audit_sast_and_telemetry(
    engine: Any, root: Path, sast_report: Optional[Path | str], dast_report: Optional[Path | str],
    test_report: Optional[Dict[str, Any]], verified_files: List[Path], unmeasured_components: List[str],
    checks: Dict[str, Any], violations: List[str],
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, strict_verify: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    """Audita catena telemetrica, SAST/mojibake e flag dry-run dei report."""
    bld_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)
    scan_fn = _ev_attr("_call_scan_sast_compat", _call_scan_sast_compat)
    apply_fn = _ev_attr("_apply_external_sast_report", _apply_external_sast_report)
    dry_fn = _ev_attr("_report_is_dry_run", _report_is_dry_run)
    cand_kw = bld_kw(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
    telemetry_file = engine._resolve_candidate(root, "nk_tracking/rsi_telemetry.jsonl", **cand_kw)
    if telemetry_file.exists():
        verified_files.append(telemetry_file)
    chain_ok, chain_count, chain_msg = engine.verify_telemetry_chain(telemetry_file)
    if not chain_ok:
        violations.append(chain_msg)
    checks["telemetry_chain"] = {"passed": chain_ok, "records_verified": chain_count, "details": chain_msg}

    sast_mojibake = scan_fn(engine, root, sast_report, lane_id, staging_dir)
    verified_files.extend(sast_mojibake.pop("scanned_files", []))
    apply_fn(sast_report, checks, unmeasured_components, violations, sast_mojibake, repo_root=root, strict_verify=strict_verify)
    checks["sast_and_mojibake"] = sast_mojibake

    if dry_fn(sast_report) or dry_fn(dast_report) or dry_fn(test_report):
        unmeasured_components.append("UNMEASURED_DRY_RUN")
        violations.append("Report sandbox eseguito in modalita dry-run non certificabile.")
    for issue in sast_mojibake["sast_issues"]:
        if issue not in violations:
            violations.append(issue)
    violations.extend(f"{fname}: rilevato carattere di sostituzione U+FFFD vietato." for fname in sast_mojibake["mojibake_files"])
    violations.extend(f"JSON invalido: {jerr}" for jerr in sast_mojibake["invalid_json_files"])
    return chain_ok, sast_mojibake


def _compute_ecosystem_q_v2(
    root: Path, canonical_profile: str, defects: RSIDefectVector,
    checks: Dict[str, Any], unmeasured_components: List[str], ste100_warnings: List[str],
    *, strict_verify: bool = False, strict_unmeasured_gate: bool = False,
    diff_aware: bool = False, allowed_files: Optional[Union[str, Sequence[str]]] = None,
    f_holdout: int = 0, scope_creep_override: Optional[int] = None,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Calcola Q_v2(S_k) per l'ecosistema utilizzando build_q_v2_kwargs_ext."""
    bld_q2 = _ev_attr("build_q_v2_kwargs_ext", build_q_v2_kwargs_ext)
    fit_v2 = _ev_attr("compute_fitness_v2", compute_fitness_v2)
    kw = bld_q2(
        root, canonical_profile, defects, checks, unmeasured_components, ste100_warnings,
        strict_verify, strict_unmeasured_gate, diff_aware, allowed_files, f_holdout, scope_creep_override,
        lane_id=lane_id, staging_dir=staging_dir,
    )
    return fit_v2(defects, **kw)


def _resolve_ecosystem_status_and_pass(
    unmeasured_components: List[str], violations: List[str], delta_k: int,
    fitness_q: float, checks: Dict[str, Any], q_v2_res: Dict[str, Any],
) -> Tuple[str, bool]:
    """Determina stato finale e booleano passed da G6 legacy e Q_v2."""
    if unmeasured_components:
        return "UNMEASURED", False
    legacy_ok = (not violations) and delta_k == 0 and fitness_q >= 100.0 and bool(checks["workspace_clean_hygiene"]["passed"])
    if not legacy_ok:
        return "REFINING", False
    if int(q_v2_res["g_hard"]) == 1 and float(q_v2_res.get("q_v2", 0.0)) >= 100.0 - 1e-9 and q_v2_res["certification_tier"] in ("CERTIFIED_PASS", "STATIC_PASS"):
        return "CONVERGED_OPTIMAL", True
    if q_v2_res["certification_tier"] == "UNMEASURED":
        return "UNMEASURED", False
    return "REFINING", False


def _resolve_canonical_profile(profile: str, strict_profile: bool) -> str:
    """Risolve il nome canonico del profilo RSI."""
    reg = _ev_attr("RSIProfileRegistry", RSIProfileRegistry)
    return (reg.get_strict(profile) if strict_profile else reg.get(profile)).name


def _build_builder_gate_kwargs(lane_id: Optional[str], staging_dir: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    """Costruisce i kwargs opzionali per _audit_builder_ecosystem_gates."""
    bld_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)
    gate_fn = _ev_attr("_audit_builder_ecosystem_gates", _audit_builder_ecosystem_gates)
    builder_kw = bld_kw(gate_fn, {}, lane_id=lane_id, staging_dir=staging_dir)
    if strict_verify:
        try:
            bg_params = inspect.signature(gate_fn).parameters
            if "strict_verify" in bg_params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in bg_params.values()):
                builder_kw["strict_verify"] = True
        except (TypeError, ValueError):
            pass
    return builder_kw


def _compute_overlay_staging_sha(root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> str:
    """Calcola SHA-256 deterministico del manifest staging overlay."""
    res_stg = _ev_attr("resolve_audit_staging_dir", resolve_audit_staging_dir)
    sha_fn = _ev_attr("compute_staging_manifest_sha256", compute_staging_manifest_sha256)
    try:
        stg_p, norm_l = res_stg(root, lane_id=lane_id, staging_dir=staging_dir)
        if not stg_p.is_dir():
            return ""
        excl = norm_l is None and stg_p.name == ".staging"
        return sha_fn(stg_p, reject_symlinks=True, exclude_lanes=excl)
    except (OSError, ValueError):
        return ""


def _attach_rsi_report_signature(
    out: Dict[str, Any], root: Path, *, strict_verify: bool, lane_id: Optional[str], staging_dir: Optional[Path],
) -> Dict[str, Any]:
    """Applica firma HMAC al payload RSI rispettando --strict-verify."""
    key_fn = _ev_attr("resolve_report_signing_hmac_key_path", resolve_report_signing_hmac_key_path)
    sha_fn = _ev_attr("_compute_overlay_staging_sha", _compute_overlay_staging_sha)
    sign_fn = _ev_attr("sign_report_payload", sign_report_payload)
    env_key = bool(os.environ.get("NK_REPORT_SIGNING_HMAC_KEY_PATH", "").strip())
    req_hmac = os.environ.get("NK_REQUIRE_RSI_REPORT_HMAC", "").strip() == "1"
    try:
        key_exists = key_fn().is_file()
    except (OSError, ValueError):
        key_exists = False
    if not (key_exists or env_key):
        if strict_verify and req_hmac:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append("Chiave HMAC report_signing assente per --strict-verify.")
        return out
    stg_sha = sha_fn(root, lane_id, staging_dir)
    try:
        return sign_fn("rsi", out, root, stg_sha)
    except (OSError, ValueError) as exc:
        if strict_verify:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append(f"Firma HMAC RSI fallita (fail-closed): {exc}")
        return out


_ORIG_MAP.update({
    "_collect_overlay_rule_names": _collect_overlay_rule_names,
    "_resolve_agents_rule_files": _resolve_agents_rule_files,
    "_build_sast_report_kwargs": _build_sast_report_kwargs,
    "_apply_external_sast_report": _apply_external_sast_report,
    "_call_scan_sast_compat": _call_scan_sast_compat,
    "_compute_overlay_staging_sha": _compute_overlay_staging_sha,
})
