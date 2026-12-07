# -*- coding: utf-8 -*-
"""Audit Markdown, GT-14/CRIT-01, twin parity, quality-diff AST, frontend e dry-run."""

from __future__ import annotations

import hashlib, json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.constants import VERSION
from _internal.nk_common.lane_paths import is_lane_container_entry, resolve_staging_dir, strip_staging_rel_parts  # noqa: F401
from _internal.rsi_convergence_engine.constants import (
    _collect_overlay_md_files, _scripts_dir, _workspace_root, load_staging_deleted_set_impl, resolve_effective_staging,  # noqa: F401
)
from _internal.rsi_convergence_engine.eco_audits_helpers import (
    FRONTEND_SUFFIXES,  # noqa: F401
    _SKIP_PROD_FE_PARTS,  # noqa: F401
    _SKIP_STG_PARTS,  # noqa: F401
    _collect_staged_entry_if_active,  # noqa: F401
    _collect_staged_quality_violations,
    _load_agv_symbol,
    _make_import_fail_violation,
    _normalize_allowed_patterns,
    _resolve_stg_and_deleted,
    _scan_prod_frontend,
    _scan_staged_entry,  # noqa: F401
    classify_quality_violations,
    inspect_frontend_file,  # noqa: F401
    inspect_python_quality_staged,  # noqa: F401
)
from _internal.rsi_convergence_engine.lane_audit_helpers import (
    build_lane_optional_kwargs, collect_lane_script_dirs, instantiate_with_lane,
    load_indexer_cls_from_dirs, resolve_audit_staging_dir, wrap_resolve_candidate,
)
from _internal.rsi_convergence_engine.profiles import verify_ste100_compliance
from _internal.rsi_convergence_engine.sast_scanner import audit_markdown_doc_references

_VERSION_MARKERS: Tuple[str, ...] = ("v1.", VERSION, "v3.", "v4.", "v5.", "v6.", "[RULE-STE100]")


def _read_unique_md_bytes(md_file: Path, has_skills_hub: bool, state: Dict[str, Any]) -> Optional[bytes]:
    raw_bytes = md_file.read_bytes()
    if has_skills_hub:
        return raw_bytes
    md_sha = hashlib.sha256(raw_bytes).hexdigest()
    if md_sha in state["seen_hashes"]:
        return None
    state["seen_hashes"].add(md_sha)
    return raw_bytes


def _logical_md_rel(md_file: Path, root: Path) -> str:
    try:
        rel_md = md_file.relative_to(root).as_posix()
    except ValueError:
        return md_file.name
    stg_idx, rel_after, _lane = strip_staging_rel_parts(Path(rel_md).parts)
    return "/".join(rel_after) if stg_idx == 0 else rel_md


def _should_check_ste100(md_file: Path, content: str, logical_rel: str, canonical_profile: str, has_skills_hub: bool) -> bool:
    if has_skills_hub:
        if canonical_profile == "ste100_rsi" or md_file.name == "PATCH_NOTES.md" or logical_rel.startswith((".agents/agents/", ".agents/plugins/nk-gate/agents/", "nk_genome/")):
            return True
        return logical_rel.startswith(".agents/skills/") and any(m in content for m in _VERSION_MARKERS)
    if canonical_profile in ("ste100_rsi", "spec_rsi") or ".agents" in md_file.parts or md_file.name in ("SKILL.md", "PATCH_NOTES.md"):
        return True
    return any(m in content for m in (".agents", "SKILL.md", "[RULE-STE100]"))


def _is_active_audit_doc(md_name: str, logical_rel: str, is_skill: bool, is_agent: bool, has_skills_hub: bool) -> bool:
    if md_name in ("PATCH_NOTES.md", "repo_map.md", "SKILL_INDEX.md"):
        return False
    return (is_skill or is_agent or logical_rel.startswith("nk_genome/")) if has_skills_hub else logical_rel.startswith((".agents/", "nk_genome/"))


def _is_agent_manifest_md(md_file: Path, logical_rel: str) -> bool:
    return (
        logical_rel.startswith(".agents/plugins/nk-gate/agents/")
        or (logical_rel.startswith(".agents/agents/") and md_file.name == "agent.md")
    )


def _audit_single_markdown_file(
    md_file: Path, root: Path, resolve_fn: Any, canonical_profile: str, deleted_rel: Set[str], has_skills_hub: bool, state: Dict[str, Any],
) -> None:
    """Ispeziona un singolo file Markdown per STE100, link relativi e script citati."""
    raw_bytes = _read_unique_md_bytes(md_file, has_skills_hub, state)
    if raw_bytes is None:
        return
    logical_rel = _logical_md_rel(md_file, root)
    content = raw_bytes.decode("utf-8", errors="replace")
    is_skill = logical_rel.startswith(".agents/skills/")
    is_agent = logical_rel.startswith((".agents/agents/", ".agents/plugins/nk-gate/agents/"))
    if is_skill and md_file.name == "SKILL.md":
        state["skills"] += 1
    if _is_agent_manifest_md(md_file, logical_rel):
        state["agents"] += 1
    if _should_check_ste100(md_file, content, logical_rel, canonical_profile, has_skills_hub):
        ste_res = verify_ste100_compliance(content)
        if not ste_res["passed"]:
            viols = ste_res["violations"][:2] if has_skills_hub else ste_res["violations"]
            state["ste100"].extend(f"{logical_rel}: {v}" for v in viols)
    active_doc = _is_active_audit_doc(md_file.name, logical_rel, is_skill, is_agent, has_skills_hub)
    b_links, p_scripts = audit_markdown_doc_references(md_file, content, root, resolve_fn, deleted_rel=deleted_rel, check_scripts=active_doc)
    state["broken"].extend(b_links)
    state["phantom"].extend(p_scripts)


def _collect_deduped_agents_md(root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> List[Path]:
    plugin_agents = _collect_overlay_md_files(root, ".agents/plugins/nk-gate/agents", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
    seen_ssot = {p.stem for p in plugin_agents}
    legacy_agents = [
        p for p in _collect_overlay_md_files(root, ".agents/agents", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
        if not (p.name == "agent.md" and p.parent.name in seen_ssot)
    ]
    return [*plugin_agents, *legacy_agents]


def _collect_md_candidates_for_audit(
    root: Path, resolve_fn: Any, has_skills_hub: bool, lane_id: Optional[str], staging_dir: Optional[Path],
) -> List[Path]:
    if not has_skills_hub:
        return _collect_overlay_md_files(root, "", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
    md_candidates = _collect_overlay_md_files(root, ".agents/skills", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
    md_candidates.extend(_collect_deduped_agents_md(root, lane_id, staging_dir))
    md_candidates.extend(_collect_overlay_md_files(root, "nk_genome", recursive=True, lane_id=lane_id, staging_dir=staging_dir))
    for doc_rel in ("nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/README.md"):
        cand = resolve_fn(root, doc_rel)
        if cand.is_file():
            md_candidates.append(cand)
    return md_candidates


def audit_markdown_docs_impl(
    engine: Any, root: Path, canonical_profile: str, verified_files: List[Path], violations: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Audit dei documenti Markdown (STE100, link relativi e script mancanti/vietati)."""
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    has_skills_hub = (root / ".agents" / "skills").is_dir() or (stg_dir / ".agents" / "skills").is_dir()
    deleted_rel = engine._load_staging_deleted_set(root, **build_lane_optional_kwargs(engine._load_staging_deleted_set, {}, lane_id=lane_id, staging_dir=staging_dir))
    resolve_fn = wrap_resolve_candidate(engine._resolve_candidate, lane_id=lane_id, staging_dir=staging_dir)
    seen_paths: Set[Path] = set()
    state: Dict[str, Any] = {"skills": 0, "agents": 0, "broken": [], "phantom": [], "ste100": [], "seen_hashes": set()}
    for md_file in _collect_md_candidates_for_audit(root, resolve_fn, has_skills_hub, lane_id, staging_dir):
        if not md_file.is_file():
            continue
        res_p = md_file.resolve()
        if res_p in seen_paths:
            continue
        seen_paths.add(res_p)
        verified_files.append(res_p)
        _audit_single_markdown_file(md_file, root, resolve_fn, canonical_profile, deleted_rel, has_skills_hub, state)
    if state["broken"]:
        violations.append(f"Link ausiliari interrotti: {state['broken']}")
    if state["phantom"]:
        violations.extend(state["phantom"])
    return {
        "passed": not state["broken"] and not state["phantom"], "skills_verified": state["skills"], "agents_verified": state["agents"],
        "broken_links": state["broken"], "phantom_scripts": state["phantom"], "ste100_warnings": state["ste100"], "ste100_issues": [],
    }


def _try_direct_indexer_cls() -> Optional[Any]:
    for mod_name in ("nk_registry_indexer", "scripts.nk_registry_indexer"):
        try:
            cand = getattr(__import__(mod_name, fromlist=["NKRegistryIndexer"]), "NKRegistryIndexer", None)
            if cand is not None and hasattr(cand, "verify_gt14_crit01_governance"):
                return cand
        except ImportError:
            continue
    return None


def _load_nk_registry_indexer_cls(root: Path, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Optional[Any]:
    """Carica la classe canonica NKRegistryIndexer da _internal/scripts o lane/staging locale."""
    direct = _try_direct_indexer_cls() if (lane_id is None and staging_dir is None) else None
    if direct is not None:
        return direct
    return load_indexer_cls_from_dirs(collect_lane_script_dirs(root, _scripts_dir, _workspace_root, lane_id=lane_id, staging_dir=staging_dir))


def audit_gt14_governance_impl(
    root: Path, measured_components: List[str], violations: List[str], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Tuple[List[str], Dict[str, Any]]:
    """Verifica governance GT-14 / CRIT-01 tramite NKRegistryIndexer."""
    has_agents = (
        _collect_overlay_md_files(root, ".agents/plugins/nk-gate/agents", True, lane_id=lane_id, staging_dir=staging_dir)
        or _collect_overlay_md_files(root, ".agents/agents", True, lane_id=lane_id, staging_dir=staging_dir)
        or _collect_overlay_md_files(root, ".agents/skills", True, lane_id=lane_id, staging_dir=staging_dir)
    )
    if not has_agents:
        return [], {"passed": True, "skipped": True, "reason": "no_agents_or_skills_md_files", "agents_checked": 0, "skills_checked": 0, "issues": []}
    try:
        nri_cls = _load_nk_registry_indexer_cls(root, **build_lane_optional_kwargs(_load_nk_registry_indexer_cls, {}, lane_id=lane_id, staging_dir=staging_dir))
        if nri_cls is None:
            msg = "NKRegistryIndexer non disponibile per audit GT-14/CRIT-01."
            violations.append(msg)
            return [msg], {"passed": False, "skipped": False, "reason": "registry_indexer_unavailable", "issues": [msg]}
        gt14_res = instantiate_with_lane(nri_cls, root, lane_id=lane_id, staging_dir=staging_dir).verify_gt14_crit01_governance()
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
    indexer: Any, agent_name: str, src_p: Path, manifest: Optional[Dict[str, Any]], mismatches: List[str], local_viols: List[str],
) -> None:
    """Verifica SHA-256 tra manifesto Single-SSOT in plugins/nk-gate/agents/ e manifesto."""
    if not manifest or "native_agents_index" not in manifest:
        return
    m_agents = manifest.get("native_agents_index", {})
    if agent_name not in m_agents:
        mismatches.append(agent_name)
        local_viols.append(f"Agente Single-SSOT mancante dal manifesto: {agent_name}")
        return
    rec_sha = str(m_agents[agent_name].get("sha256", ""))
    if not indexer._sha256_matches_eol_normalized(src_p, indexer._compute_sha256(src_p), rec_sha):
        mismatches.append(agent_name)
        local_viols.append(f"Drift manifesto Single-SSOT per {agent_name}: eseguire nk_registry_indexer.py --sync")


def _audit_single_agent_parity(
    indexer: Any, agent_name: str, src_p: Path, manifest: Optional[Dict[str, Any]],
    deleted_rel: Set[str], mismatches: List[str], local_viols: List[str],
) -> None:
    rel_twin = f".agents/plugins/nk-gate/agents/{agent_name}.md"
    if src_p.parent.name == "agents" and src_p.parent.parent.name == "nk-gate":
        if rel_twin in deleted_rel or not src_p.is_file():
            mismatches.append(agent_name)
            local_viols.append(f"Manifesto Single-SSOT mancante o eliminato: {rel_twin}")
        else:
            _check_ssot_manifest_parity(indexer, agent_name, src_p, manifest, mismatches, local_viols)
        return
    stg_twin = indexer.stage_dir / rel_twin
    twin_p = stg_twin if stg_twin.is_file() else (indexer.workspace_root / rel_twin)
    if rel_twin in deleted_rel or not twin_p.is_file():
        mismatches.append(agent_name)
        local_viols.append(f"Manifesto gemello mancante o eliminato: {rel_twin}")
    elif not indexer._sha256_matches_eol_normalized(twin_p, indexer._compute_sha256(twin_p), indexer._compute_sha256(src_p)):
        mismatches.append(agent_name)
        local_viols.append(f"Drift manifesto gemello per {agent_name}: eseguire nk_registry_indexer.py --sync")


def _fallback_twin_parity(indexer: Any) -> Dict[str, Any]:
    agent_map, deleted_rel = indexer._collect_priority_native_agents(), indexer._load_staging_deleted_paths()
    manifest = indexer.load_manifest() if hasattr(indexer, "load_manifest") else None
    mismatches, local_viols = [], []
    for agent_name in sorted(agent_map.keys()):
        src_p, _ = agent_map[agent_name]
        _audit_single_agent_parity(indexer, agent_name, src_p, manifest, deleted_rel, mismatches, local_viols)
    return {"passed": not mismatches, "skipped": False, "checked_agents": len(agent_map), "mismatches": mismatches, "violations": local_viols}


def audit_twin_manifest_parity_impl(root: Path, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Audit Single-SSOT plugins/nk-gate/agents/*.md contro il manifesto e fallback twin parity legacy."""
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    twins_ok = any(d.is_dir() for d in (stg_dir / ".agents" / "plugins" / "nk-gate" / "agents", root / ".agents" / "plugins" / "nk-gate" / "agents"))
    if not twins_ok:
        return {"passed": True, "skipped": True, "checked_agents": 0, "mismatches": [], "violations": []}
    nri_cls = _load_nk_registry_indexer_cls(root, **build_lane_optional_kwargs(_load_nk_registry_indexer_cls, {}, lane_id=lane_id, staging_dir=staging_dir))
    if nri_cls is None:
        return {"passed": False, "skipped": False, "checked_agents": 0, "mismatches": ["registry_indexer_unavailable"], "violations": ["Impossibile caricare nk_registry_indexer per audit twin parity."]}
    indexer = instantiate_with_lane(nri_cls, root, lane_id=lane_id, staging_dir=staging_dir)
    return dict(indexer.audit_twin_manifest_parity()) if hasattr(indexer, "audit_twin_manifest_parity") else _fallback_twin_parity(indexer)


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
    if not isinstance(payload, dict):
        return False
    status_val = str(payload.get("status", "")).upper()
    return bool(payload.get("is_dry_run") or payload.get("dry_run") or "DRY_RUN" in status_val)


def audit_quality_and_frontend_impl(
    root: Path, allowed_files: Optional[Union[str, Sequence[str]]] = None, scan_prod_frontend: bool = False,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona .staging/ (e prod frontend se richiesto) con Quality-Diff AST e --allowed-files."""
    stg_root, excl_lanes, deleted_rels = _resolve_stg_and_deleted(root, lane_id, staging_dir)
    patterns = _normalize_allowed_patterns(allowed_files)
    if not stg_root.is_dir() and not scan_prod_frontend and not patterns:
        return {"passed": True, "skipped": True, "files_checked": 0, "semantic_drift_findings": 0, "high_findings": 0, "medium_findings": 0, "low_findings": 0, "violations": []}
    files_checked, staged_rels, scope_files, viols = _collect_staged_quality_violations(root, stg_root, exclude_lanes=excl_lanes, lane_id=lane_id, staging_dir=staging_dir)
    if scan_prod_frontend:
        files_checked += _scan_prod_frontend(root, staged_rels, deleted_rels, viols, lane_id=lane_id, staging_dir=staging_dir)
    if patterns:
        allowed_fn = _load_agv_symbol(root, "quality_diff_checker", "check_allowed_files", lane_id=lane_id, staging_dir=staging_dir)
        if allowed_fn is None:
            viols.append(_make_import_fail_violation("QD-IMPORT-FAIL", ".staging", "quality_diff_checker.check_allowed_files"))
        elif stg_root.is_dir():
            viols.extend(list(allowed_fn(scope_files, stg_root, patterns)))
    b = classify_quality_violations(viols)
    return {"passed": not b["messages"], "skipped": False, "files_checked": files_checked, "semantic_drift_findings": b["semantic_drift_findings"], "high_findings": b["high_findings"], "medium_findings": b["medium_findings"], "low_findings": b["low_findings"], "violations": b["messages"]}
