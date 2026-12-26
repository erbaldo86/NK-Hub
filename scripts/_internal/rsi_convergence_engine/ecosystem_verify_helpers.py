# [ROLE]: Signal extraction, governance fields, signing, and gate helpers for ecosystem verify.
"""Helper functions supporting ecosystem verification signals, governance fields, and signing."""

from __future__ import annotations

import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.command_ledger import (
    resolve_report_signing_hmac_key_path,
    sign_report_payload,
)
from _internal.nk_common.io import (
    compute_staging_manifest_sha256,
    is_lane_container_entry,
    safe_finite_float,
)
from _internal.nk_common.lane_leases import (
    is_active_2pc_dot_tmp,
    resolve_epistemic_conflict_paths,
)
from _internal.rsi_convergence_engine import resolve_effective_staging
from _internal.rsi_convergence_engine.blind_verifier_panel import audit_blind_panel_report_payload
from _internal.rsi_convergence_engine.eco_audits import (
    audit_builder_ecosystem_gates_ext as _audit_builder_ecosystem_gates,
    audit_gt14_governance_impl as _audit_gt14_governance,
    report_is_dry_run_impl as _report_is_dry_run,
)
from _internal.rsi_convergence_engine.profiles import (
    RSIProfileRegistry,
    build_lane_optional_kwargs,
    compute_fitness_v2,
    instantiate_with_lane,
    resolve_audit_staging_dir,
    verify_ste100_compliance,
)
from _internal.rsi_convergence_engine.report_sanitizers import audit_sast_report_payload

_ORIG_MAP: Dict[str, Any] = {
    "is_active_2pc_dot_tmp": is_active_2pc_dot_tmp,
    "resolve_report_signing_hmac_key_path": resolve_report_signing_hmac_key_path,
    "sign_report_payload": sign_report_payload,
    "compute_staging_manifest_sha256": compute_staging_manifest_sha256,
    "_report_is_dry_run": _report_is_dry_run,
    "_audit_builder_ecosystem_gates": _audit_builder_ecosystem_gates,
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


def _as_finite_float(val: Any) -> Optional[float]:
    parsed = safe_finite_float(val, default=float("nan"))
    return None if parsed != parsed else parsed


def extract_bench_signals_ext(
    bench_chk: Any, cov_chk: Any = None
) -> Tuple[Optional[float], int, int, int]:
    """Estrae (c_branch_diff, skipped, xfailed, deselected) dai check test e coverage."""
    b_d = bench_chk if isinstance(bench_chk, dict) else {}
    c_d = cov_chk if (isinstance(cov_chk, dict) and cov_chk.get("passed", False)) else {}
    cov_vals = (
        _as_finite_float(src.get(k))
        for k in ("diff_branch_coverage_pct", "true_branch_coverage_pct", "branch_coverage_pct")
        for src in (b_d, c_d)
    )
    cov_num = next((v for v in cov_vals if v is not None), None)
    return (
        ((cov_num / 100.0) if cov_num is not None else None),
        int(b_d.get("tests_skipped", 0)),
        int(b_d.get("xfailed_count", 0)),
        int(b_d.get("deselected_count", 0)),
    )


def _allowed_has_py(allowed_files: Optional[Union[str, Sequence[str]]]) -> bool:
    items = (
        [p.strip() for p in allowed_files.split(",")]
        if isinstance(allowed_files, str)
        else [str(p).strip() for p in (allowed_files or ())]
    )
    return any(p.lower().endswith(".py") for p in items if p)


def _is_active_staged_py_file(p: Path, stg_root: Path, is_base_stg: bool) -> bool:
    return (
        p.suffix == ".py"
        and "__pycache__" not in p.parts
        and not (is_base_stg and is_lane_container_entry(p.relative_to(stg_root).parts))
    )


def _has_staged_python_files(
    root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> bool:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    is_base_stg = lane_id is None and staging_dir is None and stg_root.name == ".staging"
    return stg_root.is_dir() and any(
        _is_active_staged_py_file(p, stg_root, is_base_stg) for p in stg_root.rglob("*.py")
    )


def has_python_diff_signal_ext(
    root: Path,
    canonical_profile: str,
    mut_chk: Any,
    diff_aware: bool = False,
    allowed_files: Optional[Union[str, Sequence[str]]] = None,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> bool:
    """Valuta segnali Python diff preservando il comportamento legacy con diff_aware=False."""
    stg_has_py = _has_staged_python_files(root, lane_id=lane_id, staging_dir=staging_dir)
    if diff_aware:
        return bool(stg_has_py or isinstance(mut_chk, dict) or _allowed_has_py(allowed_files))
    is_ext_app = (
        any((root / d).is_dir() for d in ("src_app", "src", "app"))
        and not (root / ".agents" / "skills").is_dir()
    )
    return bool(
        stg_has_py
        or isinstance(mut_chk, dict)
        or (
            canonical_profile not in ("ste100_rsi", "spec_rsi")
            and not is_ext_app
            and (root / "scripts").is_dir()
        )
    )


def _has_active_epistemic_conflict(
    root: Path, q_v2_res: Dict[str, Any], lane_id: Optional[str] = None
) -> bool:
    if bool(q_v2_res.get("epistemic_conflict", False)):
        return True
    for rep in resolve_epistemic_conflict_paths(root, lane_id=lane_id):
        if not rep.is_file():
            continue
        try:
            data = json.loads(rep.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError):
            return True
        if (
            isinstance(data, dict)
            and str(data.get("status", "")).strip().upper() == "HALT_EPISTEMIC_CONFLICT"
        ):
            return True
    return False


def _resolve_blind_panel_gov_fields(bp_chk: Any) -> Tuple[bool, bool, str]:
    """Estrae stato attivo, verificato e label governance dal check blind_verifier_panel."""
    if not isinstance(bp_chk, dict) or bp_chk.get("skipped", False):
        return False, False, "UNVERIFIED"
    bp_verified = bool(bp_chk.get("passed", False))
    bp_status = "VERIFIED" if bp_verified else str(bp_chk.get("blind_panel_status") or "FAIL")
    return True, bp_verified, bp_status


def _chk_gate_ok(chk: Any) -> int:
    """Restituisce 1 se il check e assente o passed=True, altrimenti 0."""
    return 1 if (not isinstance(chk, dict) or bool(chk.get("passed", True))) else 0


def _build_verify_governance_fields(
    root: Path,
    defects: Any,
    q_v2_res: Dict[str, Any],
    checks: Dict[str, Any],
    *,
    lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    suite_chk, dast_chk = checks.get("benchmark_suite"), checks.get("dast_report")
    twin_chk, gt14_chk = checks.get("twin_manifest_parity"), checks.get("gt14_crit01_governance")
    bp_active, bp_verified, bp_status = _resolve_blind_panel_gov_fields(
        checks.get("blind_verifier_panel")
    )
    mismatches = twin_chk.get("mismatches", []) if isinstance(twin_chk, dict) else []
    out: Dict[str, Any] = {
        "failed_hard_gates": list(q_v2_res.get("failed_hard_gates", [])),
        "unmeasured_reasons": list(q_v2_res.get("unmeasured_reasons", [])),
        "epistemic_conflict": _has_active_epistemic_conflict(root, q_v2_res, lane_id=lane_id),
        "dast_high_findings": int(dast_chk.get("high_findings", 0))
        if isinstance(dast_chk, dict)
        else 0,
        "twin_mismatches_count": len(mismatches) if isinstance(mismatches, list) else 0,
        "contract_violations_count": int(defects.contract_violations),
        "gt14_governance_ok": _chk_gate_ok(gt14_chk),
        "twin_parity_ok": _chk_gate_ok(twin_chk),
        "blind_panel_status": bp_status,
        "blind_panel_verified": bp_verified,
    }
    if bp_active:
        out["blind_panel_passed"] = 1 if bp_verified else 0
    if isinstance(suite_chk, dict) and suite_chk.get("duration_s") is not None:
        out["duration_s"] = suite_chk["duration_s"]
    return out


def _collect_overlay_rule_names(engine: Any, root: Path, cand_kw: Dict[str, Any]) -> List[str]:
    """Raccoglie i nomi file .md delle regole .agents/rules/ in Overlay Union."""
    stg_dir, _ = _ev_attr("resolve_audit_staging_dir", resolve_audit_staging_dir)(
        root, lane_id=cand_kw.get("lane_id"), staging_dir=cand_kw.get("staging_dir")
    )
    del_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(
        engine._load_staging_deleted_set,
        {},
        lane_id=cand_kw.get("lane_id"),
        staging_dir=cand_kw.get("staging_dir"),
    )
    deleted_rel = (
        engine._load_staging_deleted_set(root, **del_kw)
        if hasattr(engine, "_load_staging_deleted_set")
        else set()
    )
    rule_names: Set[str] = set()
    for base_d, is_prod in (
        (stg_dir / ".agents" / "rules", False),
        (root / ".agents" / "rules", True),
    ):
        if not base_d.is_dir():
            continue
        for md_f in sorted(base_d.glob("*.md")):
            if not (is_prod and f".agents/rules/{md_f.name}" in deleted_rel):
                rule_names.add(md_f.name)
    return sorted(rule_names)


def _resolve_agents_rule_files(engine: Any, root: Path, cand_kw: Dict[str, Any]) -> List[Path]:
    """Risolve i path effettivi delle regole AGENTS e Root Bridge."""
    cands = [
        engine._resolve_candidate(root, f".agents/rules/{name}", **cand_kw)
        for name in _ev_attr("_collect_overlay_rule_names", _collect_overlay_rule_names)(
            engine, root, cand_kw
        )
    ]
    if root.name == "NK_Hub":
        cands.append(root.parent / ".agents" / "AGENTS.md")
    return [p for p in cands if p.exists()]


def _scan_dirty_orphans(root: Path) -> List[str]:
    """Scansiona *.tmp/*.bak orfani esentando solo i dot-tmp 2PC < 15s con lease/write-set vivo."""
    probe_fn, dirty_orphans = _ev_attr("is_active_2pc_dot_tmp", is_active_2pc_dot_tmp), []
    scan_dirs = [
        d for d in (root, root / "nk_genome", root / "scripts", root / ".agents") if d.is_dir()
    ]
    for scan_d, pat in ((d, p) for d in scan_dirs for p in ("*.tmp", "*.bak")):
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
    sast_report: Optional[Path | str],
    checks: Dict[str, Any],
    unmeasured_components: List[str],
    violations: List[str],
    sast_mojibake: Dict[str, Any],
    *,
    repo_root: Optional[Path] = None,
    strict_verify: bool = False,
) -> None:
    """Valuta un report SAST esterno e aggiorna checks/violations."""
    if sast_report is None:
        return
    kw = _ev_attr("_build_sast_report_kwargs", _build_sast_report_kwargs)(repo_root, strict_verify)
    sast_fn = _ev_attr("audit_sast_report_payload", audit_sast_report_payload)
    sast_rep_chk = sast_fn(sast_report, **kw) if kw else sast_fn(sast_report)
    checks["sast_report"] = sast_rep_chk
    if sast_rep_chk.get("passed", False):
        return
    unmeasured_components.append("sast_report")
    sast_mojibake["sast_critical"] = max(
        int(sast_mojibake["sast_critical"]), int(sast_rep_chk.get("sast_critical", 1))
    )
    for sv in sast_rep_chk.get("violations", []):
        if sv not in violations:
            violations.append(sv)


def _call_scan_sast_compat(
    engine: Any,
    root: Path,
    sast_report: Optional[Path | str],
    lane_id: Optional[str],
    staging_dir: Optional[Path],
) -> Dict[str, Any]:
    """Invoca engine._scan_sast_and_mojibake passando lane_id/staging_dir se supportati."""
    kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(
        engine._scan_sast_and_mojibake,
        {"sast_report": sast_report},
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    return engine._scan_sast_and_mojibake(root, **kw)


def _resolve_ecosystem_status_and_pass(
    unmeasured_components: List[str],
    violations: List[str],
    delta_k: int,
    fitness_q: float,
    checks: Dict[str, Any],
    q_v2_res: Dict[str, Any],
    measured_components: Optional[List[str]] = None,
) -> Tuple[str, bool]:
    """Determina stato finale e booleano passed da G6 legacy e Q_v2."""
    if measured_components is not None and not measured_components:
        if "empty_measured_components" not in violations:
            violations.append("empty_measured_components")
        return "FAIL", False
    if unmeasured_components:
        return "UNMEASURED", False
    if (
        violations
        or delta_k != 0
        or fitness_q < 100.0
        or not bool(checks["workspace_clean_hygiene"]["passed"])
    ):
        return "REFINING", False
    if (
        int(q_v2_res["g_hard"]) == 1
        and float(q_v2_res.get("q_v2", 0.0)) >= 100.0 - 1e-9
        and q_v2_res["certification_tier"] in ("CERTIFIED_PASS", "STATIC_PASS")
    ):
        return "CONVERGED_OPTIMAL", True
    return (
        ("UNMEASURED", False)
        if q_v2_res["certification_tier"] == "UNMEASURED"
        else ("REFINING", False)
    )


def _resolve_canonical_profile(profile: str, strict_profile: bool) -> str:
    """Risolve il nome canonico del profilo RSI."""
    reg = _ev_attr("RSIProfileRegistry", RSIProfileRegistry)
    return (reg.get_strict(profile) if strict_profile else reg.get(profile)).name


def _build_builder_gate_kwargs(
    lane_id: Optional[str], staging_dir: Optional[Path], strict_verify: bool
) -> Dict[str, Any]:
    """Costruisce i kwargs opzionali per _audit_builder_ecosystem_gates."""
    gate_fn = _ev_attr("_audit_builder_ecosystem_gates", _audit_builder_ecosystem_gates)
    builder_kw = _ev_attr("build_lane_optional_kwargs", build_lane_optional_kwargs)(
        gate_fn, {}, lane_id=lane_id, staging_dir=staging_dir
    )
    if strict_verify:
        try:
            bg_params = inspect.signature(gate_fn).parameters
            if "strict_verify" in bg_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in bg_params.values()
            ):
                builder_kw["strict_verify"] = True
        except (TypeError, ValueError):
            pass
    return builder_kw


def _compute_overlay_staging_sha(
    root: Path, lane_id: Optional[str], staging_dir: Optional[Path]
) -> str:
    """Calcola SHA-256 deterministico del manifest staging overlay."""
    try:
        stg_p, norm_l = _ev_attr("resolve_audit_staging_dir", resolve_audit_staging_dir)(
            root, lane_id=lane_id, staging_dir=staging_dir
        )
        if not stg_p.is_dir():
            return ""
        return _ev_attr("compute_staging_manifest_sha256", compute_staging_manifest_sha256)(
            stg_p, reject_symlinks=True, exclude_lanes=(norm_l is None and stg_p.name == ".staging")
        )
    except (OSError, ValueError):
        return ""


def _attach_rsi_report_signature(
    out: Dict[str, Any],
    root: Path,
    *,
    strict_verify: bool,
    lane_id: Optional[str],
    staging_dir: Optional[Path],
    hmac_key_path: Optional[Union[str, Path]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Applica firma HMAC al payload RSI rispettando --strict-verify."""
    eff_env = env if env is not None else os.environ
    env_key = bool(str(eff_env.get("NK_REPORT_SIGNING_HMAC_KEY_PATH", "")).strip())
    req_hmac = str(eff_env.get("NK_REQUIRE_RSI_REPORT_HMAC", "")).strip() == "1"
    try:
        key_fn = _ev_attr(
            "resolve_report_signing_hmac_key_path", resolve_report_signing_hmac_key_path
        )
        key_p = key_fn(hmac_key_path) if hmac_key_path is not None else key_fn()
        key_exists = key_p.is_file()
    except (OSError, ValueError):
        key_exists = False
    if not (key_exists or env_key):
        if strict_verify and req_hmac:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append(
                "Chiave HMAC report_signing assente per --strict-verify."
            )
        return out
    stg_sha = _ev_attr("_compute_overlay_staging_sha", _compute_overlay_staging_sha)(
        root, lane_id, staging_dir
    )
    try:
        return _ev_attr("sign_report_payload", sign_report_payload)("rsi", out, root, stg_sha)
    except (OSError, ValueError) as exc:
        if strict_verify:
            out["passed"], out["status"] = False, "FAIL"
            out.setdefault("violations", []).append(f"Firma HMAC RSI fallita (fail-closed): {exc}")
        return out


def _resolve_eval_root_and_flag(
    engine: Any, root_dir: Optional[Union[Path, bool]], run_pytest: bool
) -> Tuple[bool, Path]:
    """Risolve flag pytest e workspace root compatibile con invocazione legacy bool."""
    if isinstance(root_dir, bool):
        return (bool(root_dir or run_pytest), engine.workspace_root)
    return (
        bool(run_pytest),
        Path(root_dir).resolve() if root_dir is not None else engine.workspace_root,
    )


def _handle_missing_blind_panel(
    root: Path,
    strict_verify: bool,
    require_blind_panel: bool,
    checks: Dict[str, Any],
    violations: List[str],
    measured_components: List[str],
) -> None:
    """Gestisce il caso blind_panel_report is None in base a require_blind_panel."""
    if not require_blind_panel:
        checks["blind_verifier_panel"] = audit_blind_panel_report_payload(
            None, repo_root=root, require_hmac=strict_verify
        )
        return
    bp_chk: Dict[str, Any] = {
        "passed": False,
        "skipped": False,
        "panel_verdict": "FAIL",
        "blind_panel_status": "MISSING_REQUIRED",
        "blind_panel_verified": False,
        "high_findings": 1,
        "violations": ["Blind verifier panel obbligatorio mancante (require_blind_panel=True)."],
    }
    checks["blind_verifier_panel"] = bp_chk
    measured_components.append("blind_verifier_panel")
    violations.extend(v for v in bp_chk["violations"] if v not in violations)


def _record_blind_panel_violations(bp_chk: Dict[str, Any], violations: List[str]) -> None:
    """Appende le eventuali violazioni del blind panel evitando duplicati."""
    if not bp_chk.get("passed", False):
        violations.extend(bv for bv in bp_chk.get("violations", []) if bv not in violations)


def _run_gt14_governance_audit(
    root: Path,
    measured_components: List[str],
    violations: List[str],
    *,
    lane_id: Optional[str],
    staging_dir: Optional[Path],
    registry_indexer_cls: Optional[Any],
) -> Tuple[List[str], Dict[str, Any]]:
    if registry_indexer_cls is not None:
        idx_inst = instantiate_with_lane(
            registry_indexer_cls, root, lane_id=lane_id, staging_dir=staging_dir
        )
        gt14_chk = idx_inst.verify_gt14_crit01_governance()
        gt14_issues = list(gt14_chk.get("issues", []))
        violations.extend(gt14_issues)
        measured_components.append("gt14_crit01_governance")
        return gt14_issues, gt14_chk
    return _audit_gt14_governance(
        root,
        measured_components,
        violations,
        **build_lane_optional_kwargs(
            _audit_gt14_governance, {}, lane_id=lane_id, staging_dir=staging_dir
        ),
    )


def _audit_intake_and_density_gate(
    root: Path,
    intake_trace: bool,
    intake_spec: Optional[Union[str, Path]],
    checks: Dict[str, Any],
    violations: List[str],
    measured_components: List[str],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> None:
    if not intake_trace and intake_spec is None:
        return
    from _internal.rsi_convergence_engine.intake_trace import (
        audit_intake_traceability,
        audit_overlay_monkeypatch_density,
    )

    stg_p, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    eff_stg = stg_p if stg_p.is_dir() else None
    tr_chk = audit_intake_traceability(
        root, staging_dir=eff_stg, intake_spec_path=intake_spec, require_spec=True
    )
    dn_chk = audit_overlay_monkeypatch_density(root, staging_dir=eff_stg)
    checks["intake_trace"], checks["monkeypatch_density"] = tr_chk, dn_chk
    measured_components.extend(("intake_trace", "monkeypatch_density"))
    for chk in (tr_chk, dn_chk):
        if not chk.get("passed", False):
            violations.extend(v for v in chk.get("violations", []) if v not in violations)


_ORIG_MAP.update(
    {
        "_collect_overlay_rule_names": _collect_overlay_rule_names,
        "_resolve_agents_rule_files": _resolve_agents_rule_files,
        "_build_sast_report_kwargs": _build_sast_report_kwargs,
        "_apply_external_sast_report": _apply_external_sast_report,
        "_call_scan_sast_compat": _call_scan_sast_compat,
        "_compute_overlay_staging_sha": _compute_overlay_staging_sha,
    }
)

__all__ = [
    "_ORIG_MAP",
    "_allowed_has_py",
    "_apply_external_sast_report",
    "_as_finite_float",
    "_attach_rsi_report_signature",
    "_audit_intake_and_density_gate",
    "_build_builder_gate_kwargs",
    "_build_sast_report_kwargs",
    "_build_verify_governance_fields",
    "_call_scan_sast_compat",
    "_chk_gate_ok",
    "_collect_overlay_rule_names",
    "_compute_overlay_staging_sha",
    "_ev_attr",
    "_handle_missing_blind_panel",
    "_has_active_epistemic_conflict",
    "_has_staged_python_files",
    "_is_active_staged_py_file",
    "_record_blind_panel_violations",
    "_resolve_agents_rule_files",
    "_resolve_blind_panel_gov_fields",
    "_resolve_canonical_profile",
    "_resolve_ecosystem_status_and_pass",
    "_resolve_eval_root_and_flag",
    "_run_gt14_governance_audit",
    "_scan_dirty_orphans",
    "extract_bench_signals_ext",
    "has_python_diff_signal_ext",
]
