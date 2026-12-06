# -*- coding: utf-8 -*-
"""Controllo allineamento baseline e governance SSOT per preflight_health_check."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from _internal.nk_common.catalog import get_catalog_counts  # noqa: F401
from _internal.nk_common.paths import normalize_rel_path
from _internal.nk_common.thresholds import load_deleted_files  # noqa: F401
from _internal.preflight_health_check.cleanup_and_wal import DEFAULT_VERSION, VERSION  # noqa: F401
from _internal.preflight_health_check.ssot_governance_helpers import (  # noqa: F401
    _MD_HEADING_RE,
    _ROOT_BRIDGE_VERSION_RE,
    _RULE_DEF_RE,
    _RULE_REF_RE,
    _SKILL_VERSION_RE,
    _check_root_bridge_parity,
    _collect_ssot_rule_audit,
    _collect_ssot_version_mismatches,
    _eval_external_baseline,
    _eval_hub_baseline,
    _is_external_app_workspace,
    _is_skill_or_agent_rel,
    _load_tombstone_deleted_set,
    _pick_metric_num,
    _resolve_root_bridge_doc,
)


def get_expected_skills_count(workspace_root: Path) -> int:
    """Legge il conteggio atteso delle skill da nk_registry_manifest.json."""
    candidates = (
        workspace_root / ".staging" / "nk_genome" / "nk_registry_manifest.json",
        workspace_root / "nk_genome" / "nk_registry_manifest.json",
    )
    for cand in candidates:
        if cand.exists() and cand.is_file():
            try:
                manifest = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(manifest, dict):
                    skills_idx = manifest.get("skills_index")
                    if isinstance(skills_idx, dict) and len(skills_idx) > 0:
                        return len(skills_idx)
                    summary = manifest.get("summary")
                    if isinstance(summary, dict) and int(summary.get("total_skills", 0)) > 0:
                        return int(summary["total_skills"])
            except Exception:
                pass
    return 11


def check_baseline_alignment(checker: Any) -> Dict[str, Any]:
    """Verifica che quality_baseline.json sia valido e allineato al manifesto."""
    ws = Path(checker.workspace_root)
    staged_baseline = ws / ".staging" / "nk_tracking" / "quality_baseline.json"
    target_baseline = staged_baseline if staged_baseline.exists() else checker.baseline_file
    if not target_baseline.exists():
        return {"passed": False, "details": "quality_baseline.json not found"}

    try:
        with open(target_baseline, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"passed": False, "details": "quality_baseline.json root is not a dict"}

        return _eval_external_baseline(data) if _is_external_app_workspace(ws) else _eval_hub_baseline(checker, data)
    except Exception as e:
        return {"passed": False, "details": f"Corrupted quality_baseline.json: {e}"}


def normalize_tombstone_rel(raw_item: str) -> str:
    """Normalizza un percorso relativo di tombstone tramite nk_common.paths."""
    return normalize_rel_path(raw_item)


def collect_agents_overlay(checker: Any) -> Dict[str, Path]:
    """Costruisce la mappa virtuale overlay (.staging/ > prod) sotto .agents/."""
    checker._last_tombstone_error = None
    checker._tombstone_errors = []
    tombstone_file = checker.workspace_root / ".staging" / ".deleted_files.json"
    deleted_rel: Set[str] = _load_tombstone_deleted_set(checker, tombstone_file)

    overlay: Dict[str, Path] = {}
    ignored_parts = {"__pycache__", ".pytest_cache", ".wal"}

    prod_agents = checker.workspace_root / ".agents"
    if prod_agents.is_dir():
        for p in prod_agents.rglob("*"):
            if not p.is_file() or any(part in ignored_parts for part in p.parts):
                continue
            rel = p.relative_to(prod_agents).as_posix()
            if f".agents/{rel}" not in deleted_rel:
                overlay[rel] = p

    staged_agents = checker.workspace_root / ".staging" / ".agents"
    if staged_agents.is_dir():
        for p in staged_agents.rglob("*"):
            if not p.is_file() or any(part in ignored_parts for part in p.parts):
                continue
            rel = p.relative_to(staged_agents).as_posix()
            overlay[rel] = p

    return overlay


def resolve_overlay_file(workspace_root: Path, rel_path: str) -> Optional[Path]:
    """Restituisce il percorso effettivo con priorita .staging/."""
    staged = workspace_root / ".staging" / rel_path
    if staged.exists() and staged.is_file():
        return staged
    prod = workspace_root / rel_path
    if prod.exists() and prod.is_file():
        return prod
    return None


def check_ssot_governance(checker: Any) -> Dict[str, Any]:
    """Verifica parita versioni SSOT, Root Bridge padre e integrita [RULE-*]."""
    agents_overlay = checker._collect_agents_overlay()
    tombstone_err = checker._last_tombstone_error
    if "AGENTS.md" not in agents_overlay:
        if tombstone_err:
            return {"passed": False, "skipped": False, "tombstone_error": tombstone_err, "details": tombstone_err}
        return {"passed": True, "skipped": True, "details": "Synthetic workspace without .agents constitution."}

    agents_text = agents_overlay["AGENTS.md"].read_text(encoding="utf-8", errors="replace")
    has_skills_or_agents = any(_is_skill_or_agent_rel(k) for k in agents_overlay)
    has_constitution_markers = any(
        tok in agents_text
        for tok in ("RULE-", "Generation", "NK Hub Generation", "Carbon", "Nexus Keystone", "Regolamento", "Versione")
    )
    if not has_constitution_markers and not has_skills_or_agents:
        if tombstone_err:
            return {"passed": False, "skipped": False, "tombstone_error": tombstone_err, "details": tombstone_err}
        return {"passed": True, "skipped": True, "details": "Synthetic workspace without .agents constitution."}

    version_mismatches = _collect_ssot_version_mismatches(checker, agents_overlay, agents_text)

    rb_path: Optional[Path] = None
    root_bridge_missing: List[str] = []
    if checker.workspace_root.name == "NK_Hub" and (checker.workspace_root.parent / ".agents").is_dir():
        staged_rb = checker.workspace_root.parent / ".staging" / ".agents" / "AGENTS.md"
        prod_rb = checker.workspace_root.parent / ".agents" / "AGENTS.md"
        rb_path = staged_rb if staged_rb.exists() else (prod_rb if prod_rb.exists() else None)
        if rb_path is not None:
            _check_root_bridge_parity(checker, rb_path, root_bridge_missing)

    seen_rules, duplicate_rule_ids, orphan_rule_refs = _collect_ssot_rule_audit(agents_text, agents_overlay)

    errors: List[str] = []
    if tombstone_err:
        errors.append(tombstone_err)
    if version_mismatches:
        errors.append(f"Version parity mismatch: {version_mismatches}")
    if duplicate_rule_ids:
        errors.append(f"Duplicate AGENTS.md rule IDs: {duplicate_rule_ids}")
    if orphan_rule_refs:
        errors.append(f"Orphan [RULE-*] references: {sorted(orphan_rule_refs)}")

    root_bridge_advisory = (
        f"External parent Root Bridge pending manual sync: missing {root_bridge_missing}"
        if root_bridge_missing
        else None
    )
    if root_bridge_advisory:
        errors.append(root_bridge_advisory)
    passed = len(errors) == 0
    return {
        "passed": passed,
        "skipped": False,
        "expected_version": VERSION,
        "version_mismatches": version_mismatches,
        "tombstone_error": tombstone_err,
        "root_bridge_checked": rb_path is not None,
        "root_bridge_path": str(rb_path) if rb_path is not None else None,
        "root_bridge_synced": len(root_bridge_missing) == 0,
        "root_bridge_missing": root_bridge_missing,
        "root_bridge_advisory": root_bridge_advisory,
        "defined_rules_count": len(seen_rules),
        "duplicate_rule_ids": duplicate_rule_ids,
        "orphan_rule_refs": orphan_rule_refs,
        "details": "SSOT governance parity verified." if passed else "; ".join(errors),
    }
