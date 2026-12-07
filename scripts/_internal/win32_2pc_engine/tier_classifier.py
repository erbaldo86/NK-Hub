# -*- coding: utf-8 -*-
"""Classificatore 4-Tier (TIER_A/B/C/REDLINE) e chiusura AST transitiva sul Security Core (pure stdlib -S)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple, Union

from .tier_ast_closure import (  # noqa: F401
    _build_dotted_rel_candidates,
    _collect_top_level_str_consts,
    _dotted_to_rel_candidates,
    _extract_call_package_literal,
    _extract_dynamic_import,
    _extract_from_import,
    _extract_import_modules,
    _extract_lazy_export_map_modules,
    _extract_str_ref,
    _iter_overlay_files,
    _resolve_dynamic_relative_target,
    _resolve_overlay_file,
    _resolve_relative_import_base,
    compute_verifier_ast_closure_with_status,
)

VERIFIER_ENTRYPOINTS: Tuple[str, ...] = (
    "scripts/nk_hook_gate.py", "scripts/nk_acs_fastguard.py", "scripts/win32_2pc_engine.py",
    "scripts/rsi_convergence_engine.py", "scripts/dast_sandbox_runner.py", "scripts/ast_guard_validator.py",
    "scripts/nk_sovereign_mcp.py", "scripts/tensor_rsi.py", "scripts/nk_compliance_checker.py",
    "scripts/quality_baseline_manager.py", "scripts/builder_mutation_gate.py",
    "scripts/platform_runner.py", "scripts/vibe_sprint_router.py", "scripts/nk_session_bootstrap.py",
    "scripts/oracle_evaluator_l3.py", "scripts/nk_transcript_tools.py", "scripts/preflight_health_check.py",
    "scripts/nk_session_handoff.py", "scripts/nk_registry_indexer.py",
    "scripts/healing_snapshot_rollback.py", "scripts/ast_repo_mapper.py", "scripts/external_project_scaffolder.py",
)

TIER_REDLINE_PREFIXES: Tuple[str, ...] = (
    "nk_tracking/oracle_holdout/",
    "tests/holdout/",
    "nk proget/online/",
    "nk_tracking/commit_train/",
    "nk_tracking/tensor_sessions/",
    ".git/",
)

TIER_REDLINE_BASENAMES: FrozenSet[str] = frozenset({
    "oracle_lock_holdout.json",
    "tests_holdout_lock.json",
    "oracle_lock.json",
    "governance_lock.json",
    "tensor_rsi_lock.json",
    "active.json",
    "canary_v1.json",
})

TIER_C_BASENAMES: FrozenSet[str] = frozenset({
    "oracle_lock.json", "oracle_lock_holdout.json", "governance_lock.json", "tensor_rsi_lock.json",
    "tests_holdout_lock.json", "active.json", "hooks.json", "mcp_config.json", "conftest.py",
})
_EXT_SAFE_BASENAMES: FrozenSet[str] = frozenset({"conftest.py", "pytest.ini"})

TIER_C_EXACT: FrozenSet[str] = frozenset({
    ".agents/agents.md", ".agents/plugins.json", ".agents/plugins/nk-gate/hooks.json",
    ".deleted_files.json", "pytest.ini", "tests/evals/skill_golden_eval_set.json",
    "scripts/__init__.py", "scripts/_internal/platform_runner_cache.py",
    "scripts/test_grid_selector.py", "scripts/test_grid_gardener.py",
    "scripts/_internal/nk_common/session_grant_store.py", "scripts/_internal/nk_common/report_signing.py",
    "scripts/_internal/nk_common/command_ledger.py", "scripts/_internal/nk_common/commit_train_crypto.py",
    "scripts/_internal/nk_common/oracle_lock.py", "scripts/_internal/nk_common/commit_train_store.py",
    "scripts/_internal/nk_common/lane_registry.py",
    "scripts/_internal/tensor_rsi/ticket_auth.py", "scripts/_internal/tensor_rsi/active_slot_io.py",
    "scripts/_internal/tensor_rsi/step_handlers.py", "scripts/_internal/tensor_rsi/oracle_bridge.py",
    *VERIFIER_ENTRYPOINTS,
})

TIER_C_PREFIXES: Tuple[str, ...] = (
    ".agents/plugins/nk-gate/", ".agents/rules/", "nk_tracking/oracle_holdout/", "nk_tracking/benchmark_suite/",
    "nk_tracking/tensor_sessions/", "nk_tracking/commit_train/", "tests/evals/", "tests/holdout/",
    "nk_genome/configs/",
    "scripts/_internal/nk_hook_gate/", "scripts/_internal/nk_acs_fastguard/",
    "scripts/_internal/win32_2pc_engine/", "scripts/_internal/nk_sovereign_mcp/",
    "scripts/_internal/rsi_convergence_engine/", "scripts/_internal/dast_sandbox_runner/",
    "scripts/_internal/ast_guard_validator/", "scripts/_internal/quality_baseline_manager/",
    "scripts/_internal/nk_transcript_tools/", "scripts/_internal/vibe_sprint_router/",
    "scripts/_internal/nk_session_bootstrap/", "scripts/_internal/oracle_evaluator_l3/",
    "scripts/_internal/builder_mutation_gate/", "scripts/_internal/tensor_rsi/",
    "scripts/_internal/nk_compliance_checker/", "scripts/schemas/",
    "scripts/_internal/nk_common/", "scripts/_internal/preflight_health_check/",
    "scripts/_internal/nk_session_handoff/", "scripts/_internal/nk_registry_indexer/",
)

_TIER_B_PREFIXES: Tuple[str, ...] = ("tests/", "scripts/", ".agents/skills/", "nk_genome/")
_TIER_A_PREFIXES: Tuple[str, ...] = (
    "nk proget/locale/", "nk_external_projects/", "docs/", "nk_docs_and_setup/",
    "nk_tracking/reports/", "nk_tracking/reports_and_briefs/", "nk_tracking/anchor/",
)
_TIER_A_EXACT: FrozenSet[str] = frozenset({"readme.md", "changelog.md", "patch_notes.md", "nk_genome/patch_notes.md"})
_EXT_APP_TIER_A_PREFIXES: Tuple[str, ...] = (
    "src/", "src_app/", "app/", "frontend/", "backend/", "tests/", "docs/",
    "deploy/", "scripts/", "static/", "assets/", "nk_genome/", ".github/",
)
_EXT_APP_TIER_A_EXACT: FrozenSet[str] = frozenset({
    "package.json", "pyproject.toml", "tsconfig.json", "requirements.txt", "requirements-dev.txt",
    "dockerfile", "pytest.ini", ".gitignore",
    "next.config.mjs", "next.config.ts", "vite.config.ts", "wrangler.toml", "wrangler.jsonc",
    "readme.md", "changelog.md", "patch_notes.md",
})


def _is_hub_repository_root(repo_root: Optional[Path]) -> bool:
    """True per NK_Hub sovrano o repo non-app; False per repo app esterne."""
    if repo_root is None:
        return True
    rp = Path(repo_root)
    parts_low = [p.lower() for p in rp.parts]
    is_proget_path = "nk_external_projects" in parts_low or (
        "nk proget" in parts_low and "locale" in parts_low
    )
    if is_proget_path:
        return False
    has_hub_marker = (
        ((rp / ".agents" / "skills").is_dir() and (rp / "scripts" / "tensor_rsi.py").is_file())
        or (rp / "tests" / "evals").is_dir()
        or (rp / "nk_tracking" / "oracle_holdout").is_dir()
    )
    if has_hub_marker:
        return True
    has_app_dir = any((rp / d).is_dir() for d in ("src_app", "src", "app", "frontend", "backend"))
    return not has_app_dir


def _normalize_clean_rel(raw_path: str) -> Tuple[str, bool]:
    """Normalizza un percorso relativo POSIX verificando assenza traversal/ADS/caratteri invalidi."""
    text = str(raw_path or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    if not text or text.startswith("/") or ":" in text or "\x00" in text:
        return text or "<empty>", False
    parts = text.split("/")
    if any(not p or p in (".", "..") or p.endswith((".", " ")) for p in parts):
        return text, False
    return "/".join(parts), True


def _has_syntax_error_in_overlay(root: Path, stg: Optional[Path], clean_rel: str) -> bool:
    if not clean_rel.lower().endswith(".py"):
        return False
    eff_fp = _resolve_overlay_file(root, stg, clean_rel)
    if eff_fp is None:
        return False
    try:
        ast.parse(eff_fp.read_text(encoding="utf-8-sig", errors="replace"), filename=clean_rel)
    except SyntaxError:
        return True
    return False


def compute_verifier_ast_closure(
    repo_root: Union[str, Path], *, staging_dir: Optional[Union[str, Path]] = None,
) -> FrozenSet[str]:
    """Traccia ricorsivamente l'unione delle chiusure AST prod + staging dai verificatori."""
    return compute_verifier_ast_closure_with_status(repo_root, VERIFIER_ENTRYPOINTS, staging_dir=staging_dir)[0]


def _classify_ext_app_path(low: str) -> str:
    if low == ".agents" or low.startswith(".agents/"):
        return "TIER_C"
    if low == "nk_tracking/quality_baseline.json":
        return "TIER_B"
    if low.startswith(_EXT_APP_TIER_A_PREFIXES) or low in _EXT_APP_TIER_A_EXACT or (low.startswith("nk_tracking/") and low.endswith(".md")):
        return "TIER_A"
    return "TIER_C"


def _ext_bypasses_tier_c(low: str, base: str, is_hub: bool) -> bool:
    return not is_hub and base in _EXT_SAFE_BASENAMES and low in _EXT_SAFE_BASENAMES


def _matches_tier_c_table(low: str, base: str, is_hub: bool) -> bool:
    return (
        (low in TIER_C_EXACT and (is_hub or low not in _EXT_SAFE_BASENAMES))
        or (base in TIER_C_BASENAMES and (is_hub or base not in _EXT_SAFE_BASENAMES))
        or low.startswith(TIER_C_PREFIXES)
    )


def _is_tier_c_match(low: str, base: str, in_closure: bool, has_syntax_err: bool, *, is_hub: bool = True) -> bool:
    if has_syntax_err or in_closure:
        return True
    if _ext_bypasses_tier_c(low, base, is_hub):
        return False
    return _matches_tier_c_table(low, base, is_hub)


def _is_git_redline(low: str) -> bool:
    return low == ".git" or "/.git/" in low or low.endswith("/.git")


def _is_tier_redline(low: str, base: str) -> bool:
    return (
        _is_git_redline(low)
        or low.startswith(("nk_tracking/commit_train/", "nk_tracking/tensor_sessions/"))
        or low.startswith(TIER_REDLINE_PREFIXES)
        or base in TIER_REDLINE_BASENAMES
    )


def _is_hub_tier_a(low: str) -> bool:
    return low.startswith(_TIER_A_PREFIXES) or low in _TIER_A_EXACT or (low.startswith("nk_tracking/") and low.endswith(".md"))


def _classify_single_path(
    clean_rel: str, is_safe: bool, closure_low: Set[str], *, is_hub: bool = True, has_syntax_err: bool = False,
) -> Tuple[str, bool]:
    if not is_safe:
        return "TIER_REDLINE", False
    low = clean_rel.lower()
    base, in_closure = low.rsplit("/", 1)[-1], low in closure_low
    if _is_tier_redline(low, base):
        return "TIER_REDLINE", in_closure
    if _is_tier_c_match(low, base, in_closure, has_syntax_err, is_hub=is_hub):
        return "TIER_C", in_closure
    if not is_hub:
        return _classify_ext_app_path(low), False
    if low in _TIER_A_EXACT:
        return "TIER_A", False
    if low in ("nk_tracking/quality_baseline.json", "nk_tracking/internal_integrity_index.json") or low.startswith(_TIER_B_PREFIXES):
        return "TIER_B", False
    return ("TIER_A", False) if _is_hub_tier_a(low) else ("TIER_C", False)


def _classify_staging_item(
    root: Path, stg: Optional[Path], raw: str, closure_low: Set[str], is_hub: bool,
) -> Tuple[str, str, bool]:
    clean_rel, is_safe = _normalize_clean_rel(raw)
    syn_err = is_safe and _has_syntax_error_in_overlay(root, stg, clean_rel)
    tier, hit_closure = _classify_single_path(clean_rel, is_safe, closure_low, is_hub=is_hub, has_syntax_err=syn_err)
    return clean_rel, tier, hit_closure


def _compute_tier_summary(
    tier_redline: List[str], tier_c: List[str], tier_b: List[str], has_closure_syn_err: bool = False,
) -> Tuple[str, bool, bool, str]:
    if tier_redline:
        return "TIER_REDLINE", True, False, "tier_redline_immutable_boundary"
    if has_closure_syn_err:
        return "TIER_C", True, False, "tier_c_verifier_closure_syntax_error"
    if tier_c:
        return "TIER_C", False, True, "tier_c_autonomous_9_proofs"
    if tier_b:
        return "TIER_B", False, True, "tier_b_gate_rsi_eligible"
    return "TIER_A", False, True, "tier_a_autonomous"


def _classify_batch_items(
    root: Path, stg: Optional[Path], rel_paths: Sequence[str], closure_low: Set[str],
    is_hub: bool, has_syn_err: bool,
) -> Tuple[List[str], List[str], List[str], List[str], List[str], List[str]]:
    targets, tier_redline, tier_c, tier_b, tier_a, closure_hits = [], [], [], [], [], []
    buckets = {"TIER_REDLINE": tier_redline, "TIER_C": tier_c, "TIER_B": tier_b, "TIER_A": tier_a}
    for raw in rel_paths:
        clean_rel, tier, hit_closure = _classify_staging_item(root, stg, raw, closure_low, is_hub)
        if has_syn_err and tier != "TIER_REDLINE":
            tier = "TIER_C"
        targets.append(clean_rel)
        if hit_closure:
            closure_hits.append(clean_rel)
        buckets[tier].append(clean_rel)
    return targets, tier_redline, tier_c, tier_b, tier_a, closure_hits


def _all_paths_pure_redline(rel_paths: Sequence[str]) -> bool:
    if not rel_paths:
        return False
    for raw in rel_paths:
        clean_rel, is_safe = _normalize_clean_rel(raw)
        if not is_safe:
            continue
        low = clean_rel.lower()
        if low.startswith("scripts/") or not _is_tier_redline(low, low.rsplit("/", 1)[-1]):
            return False
    return True


def classify_staging_tier(
    repo_root: Union[str, Path],
    rel_paths: Sequence[str],
    *,
    staging_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Classifica i target staging in TIER_A/TIER_B/TIER_C/TIER_REDLINE con chiusura AST sul Security Core."""
    root = Path(repo_root).resolve()
    stg = Path(staging_dir).resolve() if staging_dir is not None else None
    if _all_paths_pure_redline(rel_paths):
        closure_set, syn_errors = frozenset(), []
    else:
        closure_set, syn_errors = compute_verifier_ast_closure_with_status(root, VERIFIER_ENTRYPOINTS, staging_dir=stg)
    targets, tier_redline, tier_c, tier_b, tier_a, closure_hits = _classify_batch_items(
        root, stg, rel_paths, {p.lower() for p in closure_set}, _is_hub_repository_root(root), bool(syn_errors),
    )
    eff_tier, req_human, broker_ok, reason = _compute_tier_summary(
        tier_redline, tier_c, tier_b, has_closure_syn_err=bool(syn_errors),
    )
    return {
        "schema_version": "v1", "effective_tier": eff_tier, "target_paths": targets,
        "tier_redline_paths": tier_redline, "tier_c_paths": tier_c, "tier_b_paths": tier_b, "tier_a_paths": tier_a,
        "reverse_closure_hits": closure_hits, "requires_human_approval": req_human,
        "broker_eligible": broker_ok, "reason": reason,
    }
