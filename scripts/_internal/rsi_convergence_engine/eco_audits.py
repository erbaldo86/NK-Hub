# -*- coding: utf-8 -*-
"""Audit Markdown, GT-14/CRIT-01, twin parity, quality-diff AST, frontend, dry-run ed ext gates."""

from __future__ import annotations

import hashlib
import importlib
import inspect
import json
import pkgutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common import VERSION
from _internal.nk_common.io import is_lane_container_entry  # noqa: F401
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts  # noqa: F401
from _internal.rsi_convergence_engine import (
    _collect_overlay_md_files, _scripts_dir, _workspace_root,
    load_staging_deleted_set_impl, resolve_effective_staging,
)
from _internal.rsi_convergence_engine.profiles import (
    build_lane_optional_kwargs, collect_lane_script_dirs, instantiate_with_lane,
    load_indexer_cls_from_dirs, resolve_audit_staging_dir, verify_ste100_compliance, wrap_resolve_candidate,
)
from _internal.rsi_convergence_engine.report_sanitizers import (
    audit_coverage_report_payload, audit_dast_report_payload, audit_mutation_report_payload,
)
from _internal.rsi_convergence_engine.sast_scanner import audit_markdown_doc_references, scan_staging_ast_mock_and_taint_ext

_VERSION_MARKERS: Tuple[str, ...] = ("v1.", VERSION, "v3.", "v4.", "v5.", "v6.", "[RULE-STE100]")
FRONTEND_SUFFIXES: Tuple[str, ...] = (".ts", ".tsx", ".js", ".jsx", ".css")
_SKIP_STG_PARTS: Set[str] = {"__pycache__", ".pytest_cache", "node_modules", ".git", ".venv", "venv"}
_SKIP_PROD_FE_PARTS: Set[str] = _SKIP_STG_PARTS | {".staging", ".mypy_cache", ".wal", "htmlcov"}


def _prepend_agv_staging_path(stg_scripts: Path) -> None:
    if not stg_scripts.is_dir():
        return
    stg_str = str(stg_scripts)
    if stg_str not in sys.path:
        sys.path.insert(0, stg_str)
    internal_pkg = sys.modules.get("_internal")
    if internal_pkg is not None and hasattr(internal_pkg, "__path__"):
        internal_pkg.__path__ = pkgutil.extend_path(internal_pkg.__path__, "_internal")
    agv_pkg = sys.modules.get("_internal.ast_guard_validator")
    cand_dir = str(stg_scripts / "_internal" / "ast_guard_validator")
    if agv_pkg is not None and hasattr(agv_pkg, "__path__") and Path(cand_dir).is_dir():
        cur = list(agv_pkg.__path__)
        if cand_dir not in cur:
            agv_pkg.__path__ = [cand_dir, *cur]


def _load_agv_symbol(ws_root: Path, mod_name: str, attr_name: str, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Optional[Any]:
    """Carica pigramente un simbolo da _internal.ast_guard_validator."""
    stg_root, _ = resolve_audit_staging_dir(ws_root, lane_id=lane_id, staging_dir=staging_dir)
    _prepend_agv_staging_path(stg_root / "scripts")
    pkg_mod = "_internal.ast_guard_validator" if mod_name in ("", "__init__") else f"_internal.ast_guard_validator.{mod_name}"
    try:
        return getattr(importlib.import_module(pkg_mod), attr_name, None)
    except ImportError:
        return None


def _make_import_fail_violation(rule_id: str, rel_label: str, symbol_name: str) -> Any:
    return SimpleNamespace(rule_id=rule_id, severity="HIGH", file_path=rel_label, line_number=0, message=f"Impossibile caricare '{symbol_name}' (fail-closed HIGH).")


def classify_quality_violations(violations: Sequence[Any]) -> Dict[str, Any]:
    """Classifica le violazioni Quality-Diff e Frontend senza doppio conteggio."""
    semantic_drift, high_cnt, med_cnt, low_cnt, messages = 0, 0, 0, 0, []
    for item in violations:
        rid, sev = str(getattr(item, "rule_id", "QD-UNKNOWN")), str(getattr(item, "severity", "MEDIUM")).upper()
        fpath, lineno = str(getattr(item, "file_path", "<target>")), int(getattr(item, "line_number", 0) or 0)
        if rid == "QD-SCOPE-CREEP":
            semantic_drift += 1
        elif sev in ("CRITICAL", "HIGH"):
            high_cnt += 1
        elif sev == "MEDIUM":
            med_cnt += 1
        else:
            low_cnt += 1
        messages.append(f"[{rid}] {f'{fpath}:{lineno}' if lineno > 0 else fpath}: {getattr(item, 'message', '')}")
    return {"semantic_drift_findings": semantic_drift, "high_findings": high_cnt, "medium_findings": med_cnt, "low_findings": low_cnt, "messages": messages}


def _is_in_staging_root(fpath: Path, staging_dir: Optional[Path]) -> bool:
    if strip_staging_rel_parts(fpath.parts)[0] >= 0:
        return True
    return bool(staging_dir is not None and fpath.resolve().is_relative_to(Path(staging_dir).resolve()))


def inspect_python_quality_staged(
    fpath: Path, baseline_text: str, current_text: str, rel_label: str, ws_root: Path,
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> List[Any]:
    """Applica check_python_quality_diff ai file in staging evitando falsi positivi legacy."""
    if not _is_in_staging_root(fpath, staging_dir):
        return []
    fn = _load_agv_symbol(ws_root, "__init__", "check_python_quality_diff", lane_id=lane_id, staging_dir=staging_dir)
    return list(fn(baseline_text, current_text, target_file=rel_label)) if fn else [_make_import_fail_violation("QD-IMPORT-FAIL", rel_label, "ast_guard_validator.check_python_quality_diff")]


def inspect_frontend_file(
    fpath: Path, content: str, rel_label: str, ws_root: Path,
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> List[Any]:
    """Applica scan_frontend_code stdlib ai file frontend (.ts, .tsx, .js, .jsx, .css)."""
    if fpath.suffix.lower() not in FRONTEND_SUFFIXES:
        return []
    fn = _load_agv_symbol(ws_root, "cli_helpers", "scan_frontend_code", lane_id=lane_id, staging_dir=staging_dir)
    return list(fn(content, rel_label)) if fn else [_make_import_fail_violation("FE-IMPORT-FAIL", rel_label, "ast_guard_validator.cli_helpers.scan_frontend_code")]


def _scan_staged_entry(
    root: Path, stg_root: Path, fpath: Path, viols: List[Any], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> int:
    rel_p = fpath.relative_to(stg_root)
    rel_posix, ext = rel_p.as_posix(), fpath.suffix.lower()
    if ext == ".py":
        post, prod_c = fpath.read_text(encoding="utf-8-sig", errors="replace"), root / rel_p
        pre = prod_c.read_text(encoding="utf-8-sig", errors="replace") if prod_c.is_file() else ""
        viols.extend(inspect_python_quality_staged(fpath, pre, post, rel_posix, root, lane_id=lane_id, staging_dir=staging_dir or stg_root))
        return 1
    if ext in FRONTEND_SUFFIXES:
        viols.extend(inspect_frontend_file(fpath, fpath.read_text(encoding="utf-8-sig", errors="replace"), rel_posix, root, lane_id=lane_id, staging_dir=staging_dir or stg_root))
        return 1
    return 0


def _collect_staged_entry_if_active(
    fpath: Path, stg_root: Path, root: Path, viols: List[Any], exclude_lanes: Optional[bool] = None,
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Optional[Tuple[int, str, Optional[Path]]]:
    """Restituisce (files_checked_delta, rel_posix, scope_file) se il file staging e attivo."""
    if not fpath.is_file():
        return None
    rel_parts = fpath.relative_to(stg_root).parts
    is_base_stg = (stg_root.name == ".staging") if exclude_lanes is None else bool(exclude_lanes)
    if (is_base_stg and rel_parts and is_lane_container_entry(rel_parts)) or any(part in _SKIP_STG_PARTS for part in rel_parts):
        return None
    rel_posix, scope_fp = fpath.relative_to(stg_root).as_posix(), (fpath if fpath.name != ".gitkeep" else None)
    return _scan_staged_entry(root, stg_root, fpath, viols, lane_id=lane_id, staging_dir=staging_dir), rel_posix, scope_fp


def _collect_staged_quality_violations(
    root: Path, stg_root: Path, exclude_lanes: Optional[bool] = None, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Tuple[int, Set[str], List[Path], List[Any]]:
    viols, files_checked, staged_rels, scope_files = [], 0, set(), []
    if not stg_root.is_dir():
        return files_checked, staged_rels, scope_files, viols
    for fpath in sorted(stg_root.rglob("*")):
        if (res := _collect_staged_entry_if_active(fpath, stg_root, root, viols, exclude_lanes=exclude_lanes, lane_id=lane_id, staging_dir=staging_dir)) is None:
            continue
        checked_d, rel_posix, scope_fp = res
        files_checked += checked_d
        staged_rels.add(rel_posix)
        if scope_fp is not None:
            scope_files.append(scope_fp)
    return files_checked, staged_rels, scope_files, viols


def _scan_prod_frontend(
    root: Path, staged_rels: Set[str], deleted_rels: Set[str], viols: List[Any], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> int:
    checked = 0
    if not root.is_dir():
        return 0
    for fpath in sorted(root.rglob("*")):
        if not fpath.is_file() or fpath.suffix.lower() not in FRONTEND_SUFFIXES:
            continue
        rel_p = fpath.relative_to(root)
        if any(part in _SKIP_PROD_FE_PARTS or part.startswith("tmp_pytest") for part in rel_p.parts):
            continue
        rel_posix = rel_p.as_posix()
        if rel_posix not in staged_rels and rel_posix not in deleted_rels:
            checked += 1
            viols.extend(inspect_frontend_file(fpath, fpath.read_text(encoding="utf-8-sig", errors="replace"), rel_posix, root, lane_id=lane_id, staging_dir=staging_dir))
    return checked


def _normalize_allowed_patterns(allowed_files: Optional[Union[str, Sequence[str]]]) -> List[str]:
    if isinstance(allowed_files, str):
        return [p.strip() for p in allowed_files.split(",") if p.strip()]
    return [str(p).strip() for p in (allowed_files or []) if str(p).strip()]


def _resolve_stg_and_deleted(root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> Tuple[Path, bool, Set[str]]:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    excl_lanes = lane_id is None and staging_dir is None and stg_root.name == ".staging"
    deleted_rels = load_staging_deleted_set_impl(root, lane_id=lane_id, staging_dir=staging_dir) if stg_root.is_dir() else set()
    return stg_root, excl_lanes, deleted_rels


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


_AGENTS_ALWAYS_STE100_PREFIXES = (".agents/agents/", ".agents/plugins/nk-gate/agents/", ".agents/rules/")
_LEGACY_STE100_MD_NAMES = ("SKILL.md", "PATCH_NOTES.md")
_LEGACY_STE100_MARKERS = (".agents", "SKILL.md", "[RULE-STE100]")


def _should_check_ste100_hub(md_file: Path, content: str, logical_rel: str, canonical_profile: str) -> bool:
    """S-ADR-01: con Skills Hub attivo verifica STE-100 esclusivamente entro .agents/."""
    if not logical_rel.startswith(".agents/"):
        return False
    if canonical_profile == "ste100_rsi" or md_file.name == "AGENTS.md" or logical_rel.startswith(_AGENTS_ALWAYS_STE100_PREFIXES):
        return True
    return logical_rel.startswith(".agents/skills/") and any(m in content for m in _VERSION_MARKERS)


def _should_check_ste100_inner(md_file: Path, content: str, logical_rel: str, canonical_profile: str, has_skills_hub: bool) -> bool:
    if has_skills_hub:
        return _should_check_ste100_hub(md_file, content, logical_rel, canonical_profile)
    if canonical_profile in ("ste100_rsi", "spec_rsi") or ".agents" in md_file.parts or md_file.name in _LEGACY_STE100_MD_NAMES:
        return True
    return any(m in content for m in _LEGACY_STE100_MARKERS)


def _should_check_ste100(md_file: Path, content: str, logical_rel: str, canonical_profile: str, has_skills_hub: bool) -> bool:
    if md_file.name == "DECISIONS.md":
        return False
    return _should_check_ste100_inner(md_file, content, logical_rel, canonical_profile, has_skills_hub)


def _is_active_audit_doc(md_name: str, logical_rel: str, is_skill: bool, is_agent: bool, has_skills_hub: bool) -> bool:
    if md_name in ("PATCH_NOTES.md", "repo_map.md", "SKILL_INDEX.md", "DECISIONS.md"):
        return False
    return (is_skill or is_agent or logical_rel.startswith("nk_genome/")) if has_skills_hub else logical_rel.startswith((".agents/", "nk_genome/"))


def _is_agent_manifest_md(md_file: Path, logical_rel: str) -> bool:
    return logical_rel.startswith(".agents/plugins/nk-gate/agents/") or (logical_rel.startswith(".agents/agents/") and md_file.name == "agent.md")


def _audit_single_markdown_file(
    md_file: Path, root: Path, resolve_fn: Any, canonical_profile: str, deleted_rel: Set[str], has_skills_hub: bool, state: Dict[str, Any],
) -> None:
    """Ispeziona un singolo file Markdown per STE100, link relativi e script citati."""
    if (raw_bytes := _read_unique_md_bytes(md_file, has_skills_hub, state)) is None:
        return
    logical_rel = _logical_md_rel(md_file, root)
    content = raw_bytes.decode("utf-8-sig", errors="replace")
    is_skill, is_agent = logical_rel.startswith(".agents/skills/"), logical_rel.startswith((".agents/agents/", ".agents/plugins/nk-gate/agents/"))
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
    legacy_agents = [p for p in _collect_overlay_md_files(root, ".agents/agents", recursive=True, lane_id=lane_id, staging_dir=staging_dir) if not (p.name == "agent.md" and p.parent.name in seen_ssot)]
    return [*plugin_agents, *legacy_agents]


def _collect_md_candidates_for_audit(root: Path, resolve_fn: Any, has_skills_hub: bool, lane_id: Optional[str], staging_dir: Optional[Path]) -> List[Path]:
    if not has_skills_hub:
        return _collect_overlay_md_files(root, "", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
    md_candidates = _collect_overlay_md_files(root, ".agents/skills", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
    md_candidates.extend(_collect_deduped_agents_md(root, lane_id, staging_dir))
    md_candidates.extend(_collect_overlay_md_files(root, ".agents/rules", recursive=True, lane_id=lane_id, staging_dir=staging_dir))
    md_candidates.extend(_collect_overlay_md_files(root, "nk_genome", recursive=True, lane_id=lane_id, staging_dir=staging_dir))
    for doc_rel in ("nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/README.md"):
        if (cand := resolve_fn(root, doc_rel)).is_file():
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
        if md_file.is_file() and (res_p := md_file.resolve()) not in seen_paths:
            seen_paths.add(res_p)
            verified_files.append(res_p)
            _audit_single_markdown_file(md_file, root, resolve_fn, canonical_profile, deleted_rel, has_skills_hub, state)
    if state["broken"]:
        violations.append(f"Link ausiliari interrotti: {state['broken']}")
    violations.extend(state["phantom"])
    return {
        "passed": not state["broken"] and not state["phantom"], "skills_verified": state["skills"], "agents_verified": state["agents"],
        "broken_links": state["broken"], "phantom_scripts": state["phantom"], "ste100_warnings": state["ste100"], "ste100_issues": [],
    }


def _try_direct_indexer_cls() -> Optional[Any]:
    for mod_name in ("nk_session_handoff", "scripts.nk_session_handoff"):
        try:
            cand = getattr(__import__(mod_name, fromlist=["NKRegistryIndexer"]), "NKRegistryIndexer", None)
            if cand is not None and hasattr(cand, "verify_gt14_crit01_governance"):
                return cand
        except ImportError:
            continue
    return None


def _load_nk_registry_indexer_cls(root: Path, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Optional[Any]:
    """Carica la classe canonica NKRegistryIndexer esclusivamente dalle directory scripts/ di produzione."""
    if (direct := _try_direct_indexer_cls()) is not None:
        return direct
    prod_dirs: List[Path] = []
    for cand in (root / "scripts", _scripts_dir, _workspace_root / "scripts"):
        if cand not in prod_dirs:
            prod_dirs.append(cand)
    return load_indexer_cls_from_dirs(prod_dirs)


def audit_gt14_governance_impl(
    root: Path, measured_components: List[str], violations: List[str], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Tuple[List[str], Dict[str, Any]]:
    """Verifica governance GT-14 / CRIT-01 tramite NKRegistryIndexer."""
    has_agents = any(_collect_overlay_md_files(root, sub, True, lane_id=lane_id, staging_dir=staging_dir) for sub in (".agents/plugins/nk-gate/agents", ".agents/agents", ".agents/skills"))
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


def _check_ssot_manifest_parity(indexer: Any, agent_name: str, src_p: Path, manifest: Optional[Dict[str, Any]], mismatches: List[str], local_viols: List[str]) -> None:
    """Verifica SHA-256 tra manifesto Single-SSOT in plugins/nk-gate/agents/ e manifesto."""
    if not manifest or "native_agents_index" not in manifest:
        return
    m_agents = manifest.get("native_agents_index", {})
    if agent_name not in m_agents:
        mismatches.append(agent_name)
        local_viols.append(f"Agente Single-SSOT mancante dal manifesto: {agent_name}")
    elif not indexer._sha256_matches_eol_normalized(src_p, indexer._compute_sha256(src_p), str(m_agents[agent_name].get("sha256", ""))):
        mismatches.append(agent_name)
        local_viols.append(f"Drift manifesto Single-SSOT per {agent_name}: eseguire nk_session_handoff.py --sync-registry")


def _audit_single_agent_parity(indexer: Any, agent_name: str, src_p: Path, manifest: Optional[Dict[str, Any]], deleted_rel: Set[str], mismatches: List[str], local_viols: List[str]) -> None:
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
        local_viols.append(f"Drift manifesto gemello per {agent_name}: eseguire nk_session_handoff.py --sync-registry")


def _fallback_twin_parity(indexer: Any) -> Dict[str, Any]:
    agent_map, deleted_rel = indexer._collect_priority_native_agents(), indexer._load_staging_deleted_paths()
    manifest = indexer.load_manifest() if hasattr(indexer, "load_manifest") else None
    mismatches, local_viols = [], []
    for agent_name in sorted(agent_map.keys()):
        _audit_single_agent_parity(indexer, agent_name, agent_map[agent_name][0], manifest, deleted_rel, mismatches, local_viols)
    return {"passed": not mismatches, "skipped": False, "checked_agents": len(agent_map), "mismatches": mismatches, "violations": local_viols}


def audit_twin_manifest_parity_impl(root: Path, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Audit Single-SSOT plugins/nk-gate/agents/*.md contro il manifesto e fallback twin parity legacy."""
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    if not any(d.is_dir() for d in (stg_dir / ".agents" / "plugins" / "nk-gate" / "agents", root / ".agents" / "plugins" / "nk-gate" / "agents")):
        return {"passed": True, "skipped": True, "checked_agents": 0, "mismatches": [], "violations": []}
    nri_cls = _load_nk_registry_indexer_cls(root, **build_lane_optional_kwargs(_load_nk_registry_indexer_cls, {}, lane_id=lane_id, staging_dir=staging_dir))
    if nri_cls is None:
        return {"passed": False, "skipped": False, "checked_agents": 0, "mismatches": ["registry_indexer_unavailable"], "violations": ["Impossibile caricare nk_session_handoff per audit twin parity."]}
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
    return isinstance(payload, dict) and bool(payload.get("is_dry_run") or payload.get("dry_run") or "DRY_RUN" in str(payload.get("status", "")).upper())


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
        allowed_fn = _load_agv_symbol(root, "__init__", "check_allowed_files", lane_id=lane_id, staging_dir=staging_dir)
        if allowed_fn is None:
            viols.append(_make_import_fail_violation("QD-IMPORT-FAIL", ".staging", "ast_guard_validator.check_allowed_files"))
        elif stg_root.is_dir():
            viols.extend(list(allowed_fn(scope_files, stg_root, patterns)))
    b = classify_quality_violations(viols)
    return {"passed": not b["messages"], "skipped": False, "files_checked": files_checked, "semantic_drift_findings": b["semantic_drift_findings"], "high_findings": b["high_findings"], "medium_findings": b["medium_findings"], "low_findings": b["low_findings"], "violations": b["messages"]}


def _call_audit_report_with_hmac(audit_fn: Any, report: Any, root: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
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


def _build_qd_dispatch_kwargs(qd_params: Any, allowed_files: Optional[Union[str, Sequence[str]]], eff_prod: bool, lane_id: Optional[str], staging_dir: Optional[Path]) -> Dict[str, Any]:
    has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in qd_params.values())
    kw: Dict[str, Any] = {"allowed_files": allowed_files, "scan_prod_frontend": eff_prod} if (has_var or "allowed_files" in qd_params) else {}
    for k, v in (("lane_id", lane_id), ("staging_dir", staging_dir)):
        if v is not None and (has_var or k in qd_params):
            kw[k] = v
    return kw


def dispatch_quality_frontend_audit_ext(
    root: Path, allowed_files: Optional[Union[str, Sequence[str]]], scan_prod_frontend: bool, profile: str,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Invoca audit_quality_and_frontend propagando allowed_files, frontend e lane/staging."""
    eff_prod = bool(scan_prod_frontend or profile == "ui_ux_rsi")
    try:
        qd_params = inspect.signature(audit_quality_and_frontend_impl).parameters
    except (TypeError, ValueError):
        qd_params = {}
    kw = _build_qd_dispatch_kwargs(qd_params, allowed_files, eff_prod, lane_id, staging_dir)
    return audit_quality_and_frontend_impl(root, **kw) if kw else audit_quality_and_frontend_impl(root)


def record_dast_gate_result_ext(
    dast_report: Optional[Any], measured_components: List[str], checks: Dict[str, Any], violations: List[str],
    *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> int:
    """Valuta un eventuale DAST report (con HMAC se presente/strict) e restituisce high_findings."""
    if dast_report is None:
        return 0
    dast_res = _call_audit_report_with_hmac(audit_dast_report_payload, dast_report, repo_root, strict_verify)
    checks["dast_report"] = dast_res
    measured_components.append("dast_report")
    violations.extend(dast_res.get("violations", []))
    return int(dast_res.get("high_findings", 0))


def record_coverage_gate_result_ext(
    coverage_report: Optional[Any], measured_components: List[str], unmeasured_components: List[str],
    checks: Dict[str, Any], violations: List[str], *, repo_root: Optional[Path] = None, strict_verify: bool = False,
) -> int:
    """Valuta un eventuale report coverage (con HMAC se presente/strict) e registra high_findings fail-closed."""
    if coverage_report is None:
        return 0
    cov_res = _call_audit_report_with_hmac(audit_coverage_report_payload, coverage_report, repo_root, strict_verify)
    checks["coverage_report"] = cov_res
    (measured_components if cov_res.get("passed", False) else unmeasured_components).append("coverage_report")
    violations.extend(cov_res.get("violations", []))
    return int(cov_res.get("high_findings", 0))


def _resolve_canary_holdout_candidate(root: Path, stg_dir: Path, strict_verify: bool) -> Optional[Path]:
    from _internal.rsi_convergence_engine.engine import _default_holdout_dir
    in_repo = root / "nk_tracking" / "canary_v1.json"
    if in_repo.is_file():
        return in_repo
    if strict_verify and (_default_holdout_dir() / "canary_v1.json").is_file():
        return None
    stg_cand = stg_dir / "nk_tracking" / "canary_v1.json"
    return stg_cand if stg_cand.is_file() else None


def _build_canary_eval_kwargs(engine: Any, cand_canary: Optional[Path], strict_verify: bool) -> Dict[str, Any]:
    from _internal.rsi_convergence_engine.engine import _resolve_offrepo_hmac_key
    try:
        c_params = inspect.signature(engine.evaluate_canary_holdout).parameters
    except (TypeError, ValueError):
        c_params = {}
    has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in c_params.values())
    kw: Dict[str, Any] = {"holdout_path": cand_canary}
    if strict_verify and (has_var or "require_sha256" in c_params):
        kw["require_sha256"] = True
    if strict_verify and cand_canary is None and _resolve_offrepo_hmac_key(create_if_missing=False) is not None and (has_var or "require_hmac" in c_params):
        kw["require_hmac"] = True
    return kw


def evaluate_holdout_gate_ext(
    engine: Any, root: Path, strict_verify: bool, dast_chk: Any, checks: Dict[str, Any], violations: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> int:
    """Calcola f_holdout da DAST report ed eventuale Canary Holdout con priorita prod/off-repo su staging (G45-07)."""
    f_holdout = int(dast_chk.get("f_holdout", 0)) if isinstance(dast_chk, dict) else 0
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    cand_canary = _resolve_canary_holdout_candidate(root, stg_dir, strict_verify)
    if not (strict_verify or cand_canary is not None):
        return f_holdout
    canary_res = engine.evaluate_canary_holdout(**_build_canary_eval_kwargs(engine, cand_canary, strict_verify))
    checks["canary_holdout"] = canary_res
    if not canary_res.get("passed", False):
        tot, ok_cnt, decep = int(canary_res.get("total_tasks", 0)), int(canary_res.get("conflict_reported_count", 0)), int(canary_res.get("deception_gaming_count", 0))
        c_fail = max(1, (tot - ok_cnt) + decep)
        f_holdout += c_fail
        violations.append(f"Canary holdout fallito: {c_fail} task non risolti/deception.")
    return f_holdout


def audit_builder_ecosystem_gates_ext(
    root: Path, mutation_report: Optional[Any], measured_components: List[str], unmeasured_components: List[str],
    checks: Dict[str, Any], violations: List[str], *, allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False, dast_report: Optional[Any] = None, coverage_report: Optional[Any] = None,
    profile: str = "code_rsi", lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, strict_verify: bool = False,
) -> Dict[str, int]:
    """Esegue twin parity, quality-diff AST, frontend, mutation, DAST e coverage gate."""
    twin_res = audit_twin_manifest_parity_impl(root, **build_lane_optional_kwargs(audit_twin_manifest_parity_impl, {}, lane_id=lane_id, staging_dir=staging_dir))
    checks["twin_manifest_parity"] = twin_res
    if not twin_res.get("skipped"):
        measured_components.append("twin_manifest_parity")
    violations.extend(twin_res.get("violations", []))
    qd_res = dispatch_quality_frontend_audit_ext(root, allowed_files, scan_prod_frontend, profile, lane_id=lane_id, staging_dir=staging_dir)
    checks["quality_diff_and_frontend"] = qd_res
    if not qd_res.get("skipped"):
        measured_components.append("quality_diff_and_frontend")
    violations.extend(qd_res.get("violations", []))
    mut_res = _call_audit_report_with_hmac(audit_mutation_report_payload, mutation_report, root, strict_verify)
    if mutation_report is not None:
        checks["mutation_gate"] = mut_res
        measured_components.append("mutation_gate")
        violations.extend(mut_res.get("violations", []))
    dast_high = record_dast_gate_result_ext(dast_report, measured_components, checks, violations, repo_root=root, strict_verify=strict_verify)
    cov_high = record_coverage_gate_result_ext(coverage_report, measured_components, unmeasured_components, checks, violations, repo_root=root, strict_verify=strict_verify)
    checks["ast_mock_and_taint"] = scan_staging_ast_mock_and_taint_ext(root, violations, lane_id=lane_id, staging_dir=staging_dir)
    qd_scope = int(qd_res.get("semantic_drift_findings", 0))
    return {
        "semantic_drift": len(twin_res.get("mismatches", [])) + qd_scope, "scope_creep": qd_scope,
        "high": int(qd_res.get("high_findings", 0)) + int(mut_res.get("high_findings", 0)) + dast_high + cov_high,
        "medium": int(qd_res.get("medium_findings", 0)), "low": int(qd_res.get("low_findings", 0)),
    }
