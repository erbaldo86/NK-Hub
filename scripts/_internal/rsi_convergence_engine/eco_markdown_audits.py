# [ROLE]: Markdown STE-100 compliance and broken-reference audit helpers for RSI.
"""Markdown STE-100 compliance, skill/agent discovery, and doc reference auditing."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common import VERSION
from _internal.nk_common.paths import strip_staging_rel_parts
from _internal.rsi_convergence_engine import _collect_overlay_md_files
from _internal.rsi_convergence_engine.profiles import (
    build_lane_optional_kwargs,
    resolve_audit_staging_dir,
    verify_ste100_compliance,
    wrap_resolve_candidate,
)
from _internal.rsi_convergence_engine.sast_scanner import audit_markdown_doc_references

_VERSION_MARKERS: Tuple[str, ...] = ("v1.", VERSION, "v3.", "v4.", "v5.", "v6.", "[RULE-STE100]")
_AGENTS_ALWAYS_STE100_PREFIXES = (
    ".agents/agents/",
    ".agents/plugins/nk-gate/agents/",
    ".agents/rules/",
)
_LEGACY_STE100_MD_NAMES = ("SKILL.md", "PATCH_NOTES.md")
_LEGACY_STE100_MARKERS = (".agents", "SKILL.md", "[RULE-STE100]")


def _read_unique_md_bytes(
    md_file: Path, has_skills_hub: bool, state: Dict[str, Any]
) -> Optional[bytes]:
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


def _should_check_ste100_hub(
    md_file: Path, content: str, logical_rel: str, canonical_profile: str
) -> bool:
    """S-ADR-01: con Skills Hub attivo verifica STE-100 esclusivamente entro .agents/."""
    if not logical_rel.startswith(".agents/"):
        return False
    if (
        canonical_profile == "ste100_rsi"
        or md_file.name == "AGENTS.md"
        or logical_rel.startswith(_AGENTS_ALWAYS_STE100_PREFIXES)
    ):
        return True
    return logical_rel.startswith(".agents/skills/") and any(m in content for m in _VERSION_MARKERS)


def _should_check_ste100_inner(
    md_file: Path, content: str, logical_rel: str, canonical_profile: str, has_skills_hub: bool
) -> bool:
    if has_skills_hub:
        return _should_check_ste100_hub(md_file, content, logical_rel, canonical_profile)
    if (
        canonical_profile in ("ste100_rsi", "spec_rsi")
        or ".agents" in md_file.parts
        or md_file.name in _LEGACY_STE100_MD_NAMES
    ):
        return True
    return any(m in content for m in _LEGACY_STE100_MARKERS)


def _should_check_ste100(
    md_file: Path, content: str, logical_rel: str, canonical_profile: str, has_skills_hub: bool
) -> bool:
    if md_file.name == "DECISIONS.md":
        return False
    return _should_check_ste100_inner(
        md_file, content, logical_rel, canonical_profile, has_skills_hub
    )


def _is_active_audit_doc(
    md_name: str, logical_rel: str, is_skill: bool, is_agent: bool, has_skills_hub: bool
) -> bool:
    if md_name in ("PATCH_NOTES.md", "repo_map.md", "SKILL_INDEX.md", "DECISIONS.md"):
        return False
    return (
        (is_skill or is_agent or logical_rel.startswith("nk_genome/"))
        if has_skills_hub
        else logical_rel.startswith((".agents/", "nk_genome/"))
    )


def _is_agent_manifest_md(md_file: Path, logical_rel: str) -> bool:
    return logical_rel.startswith(".agents/plugins/nk-gate/agents/") or (
        logical_rel.startswith(".agents/agents/") and md_file.name == "agent.md"
    )


def _audit_single_markdown_file(
    md_file: Path,
    root: Path,
    resolve_fn: Any,
    canonical_profile: str,
    deleted_rel: Set[str],
    has_skills_hub: bool,
    state: Dict[str, Any],
) -> None:
    """Ispeziona un singolo file Markdown per STE100, link relativi e script citati."""
    if (raw_bytes := _read_unique_md_bytes(md_file, has_skills_hub, state)) is None:
        return
    logical_rel = _logical_md_rel(md_file, root)
    content = raw_bytes.decode("utf-8-sig", errors="replace")
    is_skill, is_agent = (
        logical_rel.startswith(".agents/skills/"),
        logical_rel.startswith((".agents/agents/", ".agents/plugins/nk-gate/agents/")),
    )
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
    b_links, p_scripts = audit_markdown_doc_references(
        md_file, content, root, resolve_fn, deleted_rel=deleted_rel, check_scripts=active_doc
    )
    state["broken"].extend(b_links)
    state["phantom"].extend(p_scripts)


def _collect_deduped_agents_md(
    root: Path, lane_id: Optional[str], staging_dir: Optional[Path]
) -> List[Path]:
    plugin_agents = _collect_overlay_md_files(
        root,
        ".agents/plugins/nk-gate/agents",
        recursive=True,
        lane_id=lane_id,
        staging_dir=staging_dir,
    )
    seen_ssot = {p.stem for p in plugin_agents}
    legacy_agents = [
        p
        for p in _collect_overlay_md_files(
            root, ".agents/agents", recursive=True, lane_id=lane_id, staging_dir=staging_dir
        )
        if not (p.name == "agent.md" and p.parent.name in seen_ssot)
    ]
    return [*plugin_agents, *legacy_agents]


def _collect_md_candidates_for_audit(
    root: Path,
    resolve_fn: Any,
    has_skills_hub: bool,
    lane_id: Optional[str],
    staging_dir: Optional[Path],
) -> List[Path]:
    if not has_skills_hub:
        return _collect_overlay_md_files(
            root, "", recursive=True, lane_id=lane_id, staging_dir=staging_dir
        )
    md_candidates = _collect_overlay_md_files(
        root, ".agents/skills", recursive=True, lane_id=lane_id, staging_dir=staging_dir
    )
    md_candidates.extend(_collect_deduped_agents_md(root, lane_id, staging_dir))
    md_candidates.extend(
        _collect_overlay_md_files(
            root, ".agents/rules", recursive=True, lane_id=lane_id, staging_dir=staging_dir
        )
    )
    md_candidates.extend(
        _collect_overlay_md_files(
            root, "nk_genome", recursive=True, lane_id=lane_id, staging_dir=staging_dir
        )
    )
    for doc_rel in ("nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/README.md"):
        if (cand := resolve_fn(root, doc_rel)).is_file():
            md_candidates.append(cand)
    return md_candidates


def audit_markdown_docs_impl(
    engine: Any,
    root: Path,
    canonical_profile: str,
    verified_files: List[Path],
    violations: List[str],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Audit dei documenti Markdown (STE100, link relativi e script mancanti/vietati)."""
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    has_skills_hub = (root / ".agents" / "skills").is_dir() or (
        stg_dir / ".agents" / "skills"
    ).is_dir()
    deleted_rel = engine._load_staging_deleted_set(
        root,
        **build_lane_optional_kwargs(
            engine._load_staging_deleted_set, {}, lane_id=lane_id, staging_dir=staging_dir
        ),
    )
    resolve_fn = wrap_resolve_candidate(
        engine._resolve_candidate, lane_id=lane_id, staging_dir=staging_dir
    )
    seen_paths: Set[Path] = set()
    state: Dict[str, Any] = {
        "skills": 0,
        "agents": 0,
        "broken": [],
        "phantom": [],
        "ste100": [],
        "seen_hashes": set(),
    }
    for md_file in _collect_md_candidates_for_audit(
        root, resolve_fn, has_skills_hub, lane_id, staging_dir
    ):
        if md_file.is_file() and (res_p := md_file.resolve()) not in seen_paths:
            seen_paths.add(res_p)
            verified_files.append(res_p)
            _audit_single_markdown_file(
                md_file, root, resolve_fn, canonical_profile, deleted_rel, has_skills_hub, state
            )
    if state["broken"]:
        violations.append(f"Link ausiliari interrotti: {state['broken']}")
    violations.extend(state["phantom"])
    return {
        "passed": not state["broken"] and not state["phantom"],
        "skills_verified": state["skills"],
        "agents_verified": state["agents"],
        "broken_links": state["broken"],
        "phantom_scripts": state["phantom"],
        "ste100_warnings": state["ste100"],
        "ste100_issues": [],
    }


__all__ = [
    "_AGENTS_ALWAYS_STE100_PREFIXES",
    "_LEGACY_STE100_MARKERS",
    "_LEGACY_STE100_MD_NAMES",
    "_VERSION_MARKERS",
    "_audit_single_markdown_file",
    "_collect_deduped_agents_md",
    "_collect_md_candidates_for_audit",
    "_is_active_audit_doc",
    "_is_agent_manifest_md",
    "_logical_md_rel",
    "_read_unique_md_bytes",
    "_should_check_ste100",
    "_should_check_ste100_hub",
    "_should_check_ste100_inner",
    "audit_markdown_docs_impl",
]
