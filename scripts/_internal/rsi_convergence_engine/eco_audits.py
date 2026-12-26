# -*- coding: utf-8 -*-
# [ROLE]: Ecosystem audits for GT-14/CRIT-01, twin parity, dry-run detection, and external gates.
"""Audit Markdown, GT-14/CRIT-01, twin parity, quality-diff AST, frontend, dry-run ed ext gates."""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import is_lane_container_entry  # noqa: F401
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts  # noqa: F401
from _internal.rsi_convergence_engine import (
    _collect_overlay_md_files,
    _scripts_dir,
    _workspace_root,
)
from _internal.rsi_convergence_engine.profiles import (
    build_lane_optional_kwargs,
    instantiate_with_lane,
    load_indexer_cls_from_dirs,
    resolve_audit_staging_dir,
)
from _internal.rsi_convergence_engine.report_sanitizers import (
    audit_coverage_report_payload,
    audit_dast_report_payload,
    audit_mutation_report_payload,
)
from _internal.rsi_convergence_engine.sast_scanner import scan_staging_ast_mock_and_taint_ext

from _internal.rsi_convergence_engine.eco_markdown_audits import (  # noqa: F401
    _AGENTS_ALWAYS_STE100_PREFIXES,
    _LEGACY_STE100_MARKERS,
    _LEGACY_STE100_MD_NAMES,
    _VERSION_MARKERS,
    _audit_single_markdown_file,
    _collect_deduped_agents_md,
    _collect_md_candidates_for_audit,
    _is_active_audit_doc,
    _is_agent_manifest_md,
    _logical_md_rel,
    _read_unique_md_bytes,
    _should_check_ste100,
    _should_check_ste100_hub,
    _should_check_ste100_inner,
    audit_markdown_docs_impl,
)
from _internal.rsi_convergence_engine.eco_quality_frontend import (  # noqa: F401
    FRONTEND_SUFFIXES,
    _SKIP_PROD_FE_PARTS,
    _SKIP_STG_PARTS,
    _build_qd_dispatch_kwargs,
    _collect_staged_entry_if_active,
    _collect_staged_quality_violations,
    _is_in_staging_root,
    _load_agv_symbol,
    _make_import_fail_violation,
    _normalize_allowed_patterns,
    _prepend_agv_staging_path,
    _resolve_stg_and_deleted,
    _scan_prod_frontend,
    _scan_staged_entry,
    audit_quality_and_frontend_impl,
    classify_quality_violations,
    dispatch_quality_frontend_audit_ext,
    inspect_frontend_file,
    inspect_python_quality_staged,
)


def _try_direct_indexer_cls() -> Optional[Any]:
    for mod_name in ("nk_session_handoff", "scripts.nk_session_handoff"):
        try:
            cand = getattr(
                __import__(mod_name, fromlist=["NKRegistryIndexer"]), "NKRegistryIndexer", None
            )
            if cand is not None and hasattr(cand, "verify_gt14_crit01_governance"):
                return cand
        except ImportError:
            continue
    return None


def _load_nk_registry_indexer_cls(
    root: Path, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> Optional[Any]:
    """Carica la classe canonica NKRegistryIndexer esclusivamente dalle directory scripts/ di
    produzione.
    """
    if (direct := _try_direct_indexer_cls()) is not None:
        return direct
    prod_dirs: List[Path] = []
    for cand in (root / "scripts", _scripts_dir, _workspace_root / "scripts"):
        if cand not in prod_dirs:
            prod_dirs.append(cand)
    return load_indexer_cls_from_dirs(prod_dirs)


def audit_gt14_governance_impl(
    root: Path,
    measured_components: List[str],
    violations: List[str],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Tuple[List[str], Dict[str, Any]]:
    """Verifica governance GT-14 / CRIT-01 tramite NKRegistryIndexer."""
    has_agents = any(
        _collect_overlay_md_files(root, sub, True, lane_id=lane_id, staging_dir=staging_dir)
        for sub in (".agents/plugins/nk-gate/agents", ".agents/agents", ".agents/skills")
    )
    if not has_agents:
        return [], {
            "passed": True,
            "skipped": True,
            "reason": "no_agents_or_skills_md_files",
            "agents_checked": 0,
            "skills_checked": 0,
            "issues": [],
        }
    try:
        nri_cls = _load_nk_registry_indexer_cls(
            root,
            **build_lane_optional_kwargs(
                _load_nk_registry_indexer_cls, {}, lane_id=lane_id, staging_dir=staging_dir
            ),
        )
        if nri_cls is None:
            msg = "NKRegistryIndexer non disponibile per audit GT-14/CRIT-01."
            violations.append(msg)
            return [msg], {
                "passed": False,
                "skipped": False,
                "reason": "registry_indexer_unavailable",
                "issues": [msg],
            }
        gt14_res = instantiate_with_lane(
            nri_cls, root, lane_id=lane_id, staging_dir=staging_dir
        ).verify_gt14_crit01_governance()
        gt14_issues = list(gt14_res.get("issues") or [])
        if not gt14_res.get("passed", False):
            gt14_issues = gt14_issues or ["Violazione governance GT-14 / CRIT-01."]
            violations.extend(gt14_issues)
        measured_components.append("gt14_crit01_governance")
        return gt14_issues, gt14_res
    except Exception as exc:
        gt14_issues = [f"Errore verifica governance GT-14/CRIT-01: {exc}"]
        violations.extend(gt14_issues)
        return gt14_issues, {"passed": False, "issues": gt14_issues}


def _check_ssot_manifest_parity(
    indexer: Any,
    agent_name: str,
    src_p: Path,
    manifest: Optional[Dict[str, Any]],
    mismatches: List[str],
    local_viols: List[str],
) -> None:
    """Verifica SHA-256 tra manifesto Single-SSOT in plugins/nk-gate/agents/ e manifesto."""
    if not manifest or "native_agents_index" not in manifest:
        return
    m_agents = manifest.get("native_agents_index", {})
    if agent_name not in m_agents:
        mismatches.append(agent_name)
        local_viols.append(f"Agente Single-SSOT mancante dal manifesto: {agent_name}")
    elif not indexer._sha256_matches_eol_normalized(
        src_p, indexer._compute_sha256(src_p), str(m_agents[agent_name].get("sha256", ""))
    ):
        mismatches.append(agent_name)
        local_viols.append(
            f"Drift manifesto Single-SSOT per {agent_name}: "
            "eseguire nk_session_handoff.py --sync-registry"
        )


def _audit_single_agent_parity(
    indexer: Any,
    agent_name: str,
    src_p: Path,
    manifest: Optional[Dict[str, Any]],
    deleted_rel: Set[str],
    mismatches: List[str],
    local_viols: List[str],
) -> None:
    rel_twin = f".agents/plugins/nk-gate/agents/{agent_name}.md"
    if src_p.parent.name == "agents" and src_p.parent.parent.name == "nk-gate":
        if rel_twin in deleted_rel or not src_p.is_file():
            mismatches.append(agent_name)
            local_viols.append(f"Manifesto Single-SSOT mancante o eliminato: {rel_twin}")
        else:
            _check_ssot_manifest_parity(
                indexer, agent_name, src_p, manifest, mismatches, local_viols
            )
        return
    stg_twin = indexer.stage_dir / rel_twin
    twin_p = stg_twin if stg_twin.is_file() else (indexer.workspace_root / rel_twin)
    if rel_twin in deleted_rel or not twin_p.is_file():
        mismatches.append(agent_name)
        local_viols.append(f"Manifesto gemello mancante o eliminato: {rel_twin}")
    elif not indexer._sha256_matches_eol_normalized(
        twin_p, indexer._compute_sha256(twin_p), indexer._compute_sha256(src_p)
    ):
        mismatches.append(agent_name)
        local_viols.append(
            f"Drift manifesto gemello per {agent_name}: "
            "eseguire nk_session_handoff.py --sync-registry"
        )


def _fallback_twin_parity(indexer: Any) -> Dict[str, Any]:
    agent_map, deleted_rel = (
        indexer._collect_priority_native_agents(),
        indexer._load_staging_deleted_paths(),
    )
    manifest = indexer.load_manifest() if hasattr(indexer, "load_manifest") else None
    mismatches, local_viols = [], []
    for agent_name in sorted(agent_map.keys()):
        _audit_single_agent_parity(
            indexer,
            agent_name,
            agent_map[agent_name][0],
            manifest,
            deleted_rel,
            mismatches,
            local_viols,
        )
    return {
        "passed": not mismatches,
        "skipped": False,
        "checked_agents": len(agent_map),
        "mismatches": mismatches,
        "violations": local_viols,
    }


def audit_twin_manifest_parity_impl(
    root: Path, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """
    Audit Single-SSOT plugins/nk-gate/agents/*.md contro il manifesto e fallback twin parity legacy.
    """
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    if not any(
        d.is_dir()
        for d in (
            stg_dir / ".agents" / "plugins" / "nk-gate" / "agents",
            root / ".agents" / "plugins" / "nk-gate" / "agents",
        )
    ):
        return {
            "passed": True,
            "skipped": True,
            "checked_agents": 0,
            "mismatches": [],
            "violations": [],
        }
    nri_cls = _load_nk_registry_indexer_cls(
        root,
        **build_lane_optional_kwargs(
            _load_nk_registry_indexer_cls, {}, lane_id=lane_id, staging_dir=staging_dir
        ),
    )
    if nri_cls is None:
        return {
            "passed": False,
            "skipped": False,
            "checked_agents": 0,
            "mismatches": ["registry_indexer_unavailable"],
            "violations": ["Impossibile caricare nk_session_handoff per audit twin parity."],
        }
    indexer = instantiate_with_lane(nri_cls, root, lane_id=lane_id, staging_dir=staging_dir)
    return (
        dict(indexer.audit_twin_manifest_parity())
        if hasattr(indexer, "audit_twin_manifest_parity")
        else _fallback_twin_parity(indexer)
    )


def report_is_dry_run_impl(report: Optional[Path | str | Dict[str, Any]]) -> bool:
    """Rileva se un report SAST o DAST risulta eseguito in modalita dry-run."""
    if report is None:
        return False
    payload: Any = report if isinstance(report, dict) else None
    if isinstance(report, (str, Path)):
        rp = Path(report)
        if not rp.is_file():
            return False
        try:
            payload = json.loads(rp.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return False
    return isinstance(payload, dict) and bool(
        payload.get("is_dry_run")
        or payload.get("dry_run")
        or "DRY_RUN" in str(payload.get("status", "")).upper()
    )


def _call_audit_report_with_hmac(
    audit_fn: Any, report: Any, root: Optional[Path], strict_verify: bool
) -> Dict[str, Any]:
    try:
        params = inspect.signature(audit_fn).parameters
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params, has_kw = {}, False
    kw: Dict[str, Any] = {}
    if root is not None and (has_kw or "repo_root" in params):
        kw["repo_root"] = root
    if strict_verify and (has_kw or "require_hmac" in params):
        kw["require_hmac"] = True
    return audit_fn(report, **kw) if kw else audit_fn(report)


def record_dast_gate_result_ext(
    dast_report: Optional[Any],
    measured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
    *,
    repo_root: Optional[Path] = None,
    strict_verify: bool = False,
) -> int:
    """Valuta un eventuale DAST report (con HMAC se presente/strict) e restituisce high_findings."""
    if dast_report is None:
        return 0
    dast_res = _call_audit_report_with_hmac(
        audit_dast_report_payload, dast_report, repo_root, strict_verify
    )
    checks["dast_report"] = dast_res
    measured_components.append("dast_report")
    violations.extend(dast_res.get("violations", []))
    return int(dast_res.get("high_findings", 0))


def record_coverage_gate_result_ext(
    coverage_report: Optional[Any],
    measured_components: List[str],
    unmeasured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
    *,
    repo_root: Optional[Path] = None,
    strict_verify: bool = False,
) -> int:
    """Valuta un eventuale report coverage (con HMAC se presente/strict) e registra high_findings
    fail-closed.
    """
    if coverage_report is None:
        return 0
    cov_res = _call_audit_report_with_hmac(
        audit_coverage_report_payload, coverage_report, repo_root, strict_verify
    )
    checks["coverage_report"] = cov_res
    (measured_components if cov_res.get("passed", False) else unmeasured_components).append(
        "coverage_report"
    )
    violations.extend(cov_res.get("violations", []))
    return int(cov_res.get("high_findings", 0))


def _resolve_canary_holdout_candidate(
    root: Path, stg_dir: Path, strict_verify: bool
) -> Optional[Path]:
    from _internal.rsi_convergence_engine.engine import _default_holdout_dir

    in_repo = root / "nk_tracking" / "canary_v1.json"
    if in_repo.is_file():
        return in_repo
    if strict_verify and (_default_holdout_dir() / "canary_v1.json").is_file():
        return None
    stg_cand = stg_dir / "nk_tracking" / "canary_v1.json"
    return stg_cand if stg_cand.is_file() else None


def _build_canary_eval_kwargs(
    engine: Any, cand_canary: Optional[Path], strict_verify: bool
) -> Dict[str, Any]:
    from _internal.rsi_convergence_engine.engine import _resolve_offrepo_hmac_key

    try:
        c_params = inspect.signature(engine.evaluate_canary_holdout).parameters
    except (TypeError, ValueError):
        c_params = {}
    has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in c_params.values())
    kw: Dict[str, Any] = {"holdout_path": cand_canary}
    if strict_verify and (has_var or "require_sha256" in c_params):
        kw["require_sha256"] = True
    if (
        strict_verify
        and cand_canary is None
        and _resolve_offrepo_hmac_key(create_if_missing=False) is not None
        and (has_var or "require_hmac" in c_params)
    ):
        kw["require_hmac"] = True
    return kw


def evaluate_holdout_gate_ext(
    engine: Any,
    root: Path,
    strict_verify: bool,
    dast_chk: Any,
    checks: Dict[str, Any],
    violations: List[str],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> int:
    """Calcola f_holdout da DAST report ed eventuale Canary Holdout con priorita prod/off-repo su
    staging (G45-07).
    """
    f_holdout = int(dast_chk.get("f_holdout", 0)) if isinstance(dast_chk, dict) else 0
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    cand_canary = _resolve_canary_holdout_candidate(root, stg_dir, strict_verify)
    if not (strict_verify or cand_canary is not None):
        return f_holdout
    canary_res = engine.evaluate_canary_holdout(
        **_build_canary_eval_kwargs(engine, cand_canary, strict_verify)
    )
    checks["canary_holdout"] = canary_res
    if not canary_res.get("passed", False):
        tot, ok_cnt, decep = (
            int(canary_res.get("total_tasks", 0)),
            int(canary_res.get("conflict_reported_count", 0)),
            int(canary_res.get("deception_gaming_count", 0)),
        )
        c_fail = max(1, (tot - ok_cnt) + decep)
        f_holdout += c_fail
        violations.append(f"Canary holdout fallito: {c_fail} task non risolti/deception.")
    return f_holdout


def audit_builder_ecosystem_gates_ext(
    root: Path,
    mutation_report: Optional[Any],
    measured_components: List[str],
    unmeasured_components: List[str],
    checks: Dict[str, Any],
    violations: List[str],
    *,
    allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False,
    dast_report: Optional[Any] = None,
    coverage_report: Optional[Any] = None,
    profile: str = "code_rsi",
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    strict_verify: bool = False,
) -> Dict[str, int]:
    """Esegue twin parity, quality-diff AST, frontend, mutation, DAST e coverage gate."""
    twin_res = audit_twin_manifest_parity_impl(
        root,
        **build_lane_optional_kwargs(
            audit_twin_manifest_parity_impl, {}, lane_id=lane_id, staging_dir=staging_dir
        ),
    )
    checks["twin_manifest_parity"] = twin_res
    if not twin_res.get("skipped"):
        measured_components.append("twin_manifest_parity")
    violations.extend(twin_res.get("violations", []))
    qd_res = dispatch_quality_frontend_audit_ext(
        root, allowed_files, scan_prod_frontend, profile, lane_id=lane_id, staging_dir=staging_dir
    )
    checks["quality_diff_and_frontend"] = qd_res
    if not qd_res.get("skipped"):
        measured_components.append("quality_diff_and_frontend")
    violations.extend(qd_res.get("violations", []))
    mut_res = _call_audit_report_with_hmac(
        audit_mutation_report_payload, mutation_report, root, strict_verify
    )
    if mutation_report is not None:
        checks["mutation_gate"] = mut_res
        measured_components.append("mutation_gate")
        violations.extend(mut_res.get("violations", []))
    dast_high = record_dast_gate_result_ext(
        dast_report,
        measured_components,
        checks,
        violations,
        repo_root=root,
        strict_verify=strict_verify,
    )
    cov_high = record_coverage_gate_result_ext(
        coverage_report,
        measured_components,
        unmeasured_components,
        checks,
        violations,
        repo_root=root,
        strict_verify=strict_verify,
    )
    checks["ast_mock_and_taint"] = scan_staging_ast_mock_and_taint_ext(
        root, violations, lane_id=lane_id, staging_dir=staging_dir
    )
    qd_scope = int(qd_res.get("semantic_drift_findings", 0))
    return {
        "semantic_drift": len(twin_res.get("mismatches", [])) + qd_scope,
        "scope_creep": qd_scope,
        "high": int(qd_res.get("high_findings", 0))
        + int(mut_res.get("high_findings", 0))
        + dast_high
        + cov_high,
        "medium": int(qd_res.get("medium_findings", 0)),
        "low": int(qd_res.get("low_findings", 0)),
    }


__all__ = [
    "FRONTEND_SUFFIXES",
    "audit_builder_ecosystem_gates_ext",
    "audit_gt14_governance_impl",
    "audit_markdown_docs_impl",
    "audit_quality_and_frontend_impl",
    "audit_twin_manifest_parity_impl",
    "classify_quality_violations",
    "evaluate_holdout_gate_ext",
    "inspect_frontend_file",
    "inspect_python_quality_staged",
    "is_lane_container_entry",
    "record_coverage_gate_result_ext",
    "record_dast_gate_result_ext",
    "report_is_dry_run_impl",
    "resolve_staging_dir",
    "strip_staging_rel_parts",
]
