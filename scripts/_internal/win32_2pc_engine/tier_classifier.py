# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib 4-tier (A/B/C/REDLINE) classifier, RepoRole, and verifier AST closure.
"""Classificatore 4-Tier (TIER_A/B/C/REDLINE), RepoRole (S-ADR-04) e chiusura AST transitiva (pure
stdlib -S).
"""

from __future__ import annotations

import ast
import fnmatch
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.paths import is_nk_proget_online_path
from .external_tier_rules import (  # noqa: F401
    _EXT_APP_TIER_A_EXACT,
    _EXT_APP_TIER_A_PREFIXES,
    _EXT_ROLE_MARKER_DIRS,
    _EXT_SAFE_BASENAMES,
    _EXT_TEST_SUFFIXES,
    _EXT_TIER_C_BASE_PREFIXES,
    _EXT_TIER_C_EXACT,
    _EXT_TIER_C_PREFIXES,
    _apply_ext_tsconfig_guard,
    _classify_ext_app_path,
    _ext_bypasses_tier_c,
    _is_ext_sensitive_subpath,
    _is_ext_tier_b,
    _is_safe_tsconfig_extends,
    _is_tsconfig_tier_a_safe,
)
from .tier_ast_closure import (  # noqa: F401
    _CACHE_LOCK,
    _CLOSURE_BATCH_CACHE,
    _CONTENT_AST_CACHE,
    _DYN_IMPORT_KWS,
    _DYN_PATH_SPECS,
    _FILE_AST_CACHE,
    _build_dotted_rel_candidates,
    _build_safe_path_cands,
    _build_top_filter,
    _call_name,
    _collect_top_level_str_consts,
    _collect_top_names,
    _dotted_to_rel_candidates,
    _enqueue_refs,
    _extract_call_arg_str,
    _extract_call_package_literal,
    _extract_dynamic_file_paths,
    _extract_dynamic_import,
    _extract_from_import,
    _extract_import_modules_and_paths,
    _extract_lazy_export_map_modules,
    _extract_str_ref,
    _iter_overlay_files,
    _iter_stmt_nodes,
    _parse_cached_file_refs,
    _parse_raw_file_refs,
    _resolve_dynamic_relative_target,
    _resolve_file_path_candidates,
    _resolve_overlay_file,
    _resolve_relative_import_base,
    _run_closure_bfs,
    _snapshot_dir_py_stats,
    _stats_still_match,
    _store_ast_cache_entry,
    _visit_import_node,
    _walk_ref_nodes,
    compute_verifier_ast_closure_with_status,
)

VERIFIER_ENTRYPOINTS: Tuple[str, ...] = (
    "scripts/nk_hook_gate.py",
    "scripts/win32_2pc_engine.py",
    "scripts/ast_guard_validator.py",
    "scripts/adr_engine.py",
    "scripts/rsi_loop.py",
    "scripts/dast_sandbox_runner.py",
    "scripts/tensor_rsi.py",
    "scripts/nk_session_handoff.py",
    "scripts/nk_session_bootstrap.py",
    "scripts/builder_mutation_gate.py",
    "scripts/quality_baseline_manager.py",
    "scripts/nk_night_queue.py",
    "scripts/nk_janitor.py",
    "scripts/nk_appsec_doctor.py",
    "scripts/nk_verify_engine.py",
    "scripts/nk_worker_fence.py",
)
TIER_REDLINE_PREFIXES: Tuple[str, ...] = (
    "nk_tracking/oracle_holdout/",
    "tests/holdout/",
    "nk proget/online/",
    "nk_tracking/commit_train/",
    "nk_tracking/tensor_sessions/",
    ".git/",
)
TIER_REDLINE_BASENAMES: FrozenSet[str] = frozenset(
    {
        "oracle_lock_holdout.json",
        "tests_holdout_lock.json",
        "oracle_lock.json",
        "governance_lock.json",
        "tensor_rsi_lock.json",
        "active.json",
        "canary_v1.json",
    }
)
TIER_C_BASENAMES: FrozenSet[str] = frozenset(
    {
        "oracle_lock.json",
        "oracle_lock_holdout.json",
        "governance_lock.json",
        "tensor_rsi_lock.json",
        "tests_holdout_lock.json",
        "active.json",
        "hooks.json",
        "mcp_config.json",
        "conftest.py",
    }
)
TIER_C_EXACT: FrozenSet[str] = frozenset(
    {
        ".agents/agents.md",
        ".agents/plugins.json",
        ".agents/skills.json",
        ".agents/plugins/nk-gate/hooks.json",
        "nk_tracking/arch_baseline.json",
        "pytest.ini",
        "ruff.toml",
        "tests/evals/skill_golden_eval_set.json",
        "scripts/__init__.py",
        "scripts/_boot.py",
        "scripts/_hook_inline_helpers.py",
        "scripts/_internal/nk_common/session_grant_store.py",
        "scripts/_internal/nk_common/command_ledger.py",
        "scripts/_internal/nk_common/oracle_lock.py",
        "scripts/_internal/nk_common/commit_train_store.py",
        "scripts/_internal/nk_common/lane_registry.py",
        "scripts/_internal/tensor_rsi/oracle_bridge.py",
        *VERIFIER_ENTRYPOINTS,
    }
)
TIER_C_PREFIXES: Tuple[str, ...] = (
    ".agents/plugins/nk-gate/",
    ".agents/rules/",
    ".agents/skills/",
    ".agents/workflows/",
    ".github/workflows/",
    "nk_tracking/oracle_holdout/",
    "nk_tracking/benchmark_suite/",
    "nk_tracking/tensor_sessions/",
    "nk_tracking/commit_train/",
    "tests/evals/",
    "tests/holdout/",
    "nk_genome/configs/",
    "scripts/_internal/nk_hook_gate/",
    "scripts/_internal/win32_2pc_engine/",
    "scripts/_internal/dast_sandbox_runner/",
    "scripts/_internal/ast_guard_validator/",
    "scripts/_internal/tensor_rsi/",
    "scripts/schemas/",
    "scripts/_internal/nk_common/",
    "scripts/_internal/builder_mutation_gate/",
    "scripts/_internal/nk_session_handoff/",
    "scripts/_internal/nk_session_bootstrap/",
    "scripts/_internal/quality_baseline_manager/",
    "scripts/_internal/nk_night_queue/",
    "scripts/_internal/nk_janitor/",
    "scripts/_internal/nk_verify_engine/",
    "nk_genome/validator/",
    "nk_tracking/reports_and_briefs/audits/",
)
_TIER_B_PREFIXES: Tuple[str, ...] = ("tests/", "scripts/", "nk_genome/")
_TIER_A_PREFIXES: Tuple[str, ...] = (
    "nk proget/locale/",
    "nk_external_projects/",
    "docs/",
    "nk_docs_and_setup/",
    "nk_tracking/reports/",
    "nk_tracking/reports_and_briefs/",
    "nk_tracking/anchor/",
)
_TIER_A_EXACT: FrozenSet[str] = frozenset(
    {"readme.md", "changelog.md", "patch_notes.md", "nk_genome/patch_notes.md"}
)


def _has_reparse_in_root(rp: Path) -> bool:
    cur = Path(os.path.abspath(str(rp)))
    while True:
        if is_reparse_entry(cur):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def _is_explicit_ext_root(rp: Path, real_rp: Path) -> bool:
    return any(
        "nk_external_projects" in (pl := [p.lower() for p in c.parts])
        or ("nk proget" in pl and "locale" in pl)
        for c in (rp, real_rp)
    )


def _has_hub_markers(real_rp: Path) -> bool:
    return (
        (
            (real_rp / ".agents" / "skills").is_dir()
            and (real_rp / "scripts" / "tensor_rsi.py").is_file()
        )
        or (real_rp / "nk_tracking" / "oracle_holdout").is_dir()
        or (real_rp / "tests" / "evals").is_dir()
    )


def _has_valid_nk_project_json(real_rp: Path) -> bool:
    cfg = real_rp / "nk_project.json"
    if is_reparse_entry(cfg) or not cfg.is_file():
        return False
    try:
        return isinstance(
            json.loads(cfg.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook),
            dict,
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return False


def classify_repo_role(repo_root: Optional[Path] = None) -> str:
    """
    Classifica il ruolo repository con precedence ONLINE_READONLY > HUB_SOVEREIGN > EXTERNAL_APP via
    realpath.
    """
    self_real = Path(os.path.realpath(__file__))
    if is_nk_proget_online_path(self_real):
        return "ONLINE_READONLY"
    if repo_root is None:
        return "HUB_SOVEREIGN"
    rp = Path(repo_root)
    real_rp = Path(os.path.realpath(str(rp)))
    if (
        _has_reparse_in_root(rp)
        or is_nk_proget_online_path(rp)
        or is_nk_proget_online_path(real_rp)
    ):
        return "ONLINE_READONLY"
    if _has_hub_markers(real_rp):
        return "HUB_SOVEREIGN"
    if _is_explicit_ext_root(rp, real_rp):
        return "EXTERNAL_APP"
    if _has_valid_nk_project_json(real_rp):
        return "EXTERNAL_APP"
    return (
        "EXTERNAL_APP"
        if any((real_rp / d).is_dir() for d in _EXT_ROLE_MARKER_DIRS)
        else "HUB_SOVEREIGN"
    )


_WIN_SHORT_SEG_RE = re.compile(r"~[0-9]+(?:\.[A-Za-z0-9_~]{0,3})?$")


def _normalize_clean_rel(raw_path: str) -> Tuple[str, bool]:
    """
    Normalizza un percorso relativo POSIX verificando assenza traversal/ADS/8.3/caratteri invalidi.
    """
    text = str(raw_path or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    if not text or text.startswith("/") or ":" in text or "\x00" in text:
        return text or "<empty>", False
    parts = text.split("/")
    if any(
        not p or p in (".", "..") or p.endswith((".", " ")) or _WIN_SHORT_SEG_RE.search(p)
        for p in parts
    ):
        return text, False
    return "/".join(parts), True


def _has_syntax_error_in_overlay(root: Path, stg: Optional[Path], clean_rel: str) -> bool:
    if (
        not clean_rel.lower().endswith(".py")
        or (eff_fp := _resolve_overlay_file(root, stg, clean_rel)) is None
    ):
        return False
    try:
        ast.parse(eff_fp.read_text(encoding="utf-8-sig", errors="replace"), filename=clean_rel)
        return False
    except SyntaxError:
        return True


def compute_verifier_ast_closure(
    repo_root: Union[str, Path], *, staging_dir: Optional[Union[str, Path]] = None
) -> FrozenSet[str]:
    """Traccia ricorsivamente l'unione delle chiusure AST prod + staging dai verificatori."""
    return compute_verifier_ast_closure_with_status(
        repo_root, VERIFIER_ENTRYPOINTS, staging_dir=staging_dir
    )[0]


def _matches_tier_c_table(low: str, base: str, is_hub: bool) -> bool:
    return (
        (low in TIER_C_EXACT and (is_hub or low not in _EXT_SAFE_BASENAMES))
        or (base in TIER_C_BASENAMES and (is_hub or base not in _EXT_SAFE_BASENAMES))
        or low.startswith(TIER_C_PREFIXES)
    )


def _is_tier_c_match(
    low: str, base: str, in_closure: bool, has_syntax_err: bool, *, is_hub: bool = True
) -> bool:
    return (
        True
        if (has_syntax_err or in_closure)
        else (
            False
            if _ext_bypasses_tier_c(low, base, is_hub)
            else _matches_tier_c_table(low, base, is_hub)
        )
    )


def _is_git_redline(low: str) -> bool:
    return low == ".git" or "/.git/" in low or low.endswith("/.git")


def _is_tier_redline(low: str, base: str, *, is_hub: bool = True) -> bool:
    base_rl = base in TIER_REDLINE_BASENAMES and (is_hub or low != "active.json")
    return (
        _is_git_redline(low)
        or low.startswith(("nk_tracking/commit_train/", "nk_tracking/tensor_sessions/"))
        or low.startswith(TIER_REDLINE_PREFIXES)
        or base_rl
    )


def _is_hub_tier_a(low: str) -> bool:
    return (
        low.startswith(_TIER_A_PREFIXES)
        or low in _TIER_A_EXACT
        or (low.startswith("nk_tracking/") and low.endswith(".md"))
    )


def _resolve_adr_scripts_dir(root: Path, stg: Optional[Path] = None) -> Optional[Path]:
    """Risolve la directory scripts/ fidata contenente adr_engine.py (HUB_SOVEREIGN non-reparse ->
    engine fallback).
    """
    _ = stg
    hub_engine = Path(__file__).resolve().parents[2]
    cands: List[Path] = []
    root_scripts = root / "scripts"
    real_rp = Path(os.path.realpath(str(root)))
    if (
        real_rp == hub_engine.parent.resolve()
        and not _has_reparse_in_root(root)
        and not _has_reparse_in_root(root_scripts)
        and not is_reparse_entry(root_scripts / "adr_engine.py")
    ):
        cands.append(root_scripts)
    if not _has_reparse_in_root(hub_engine) and not is_reparse_entry(hub_engine / "adr_engine.py"):
        cands.append(hub_engine)
    return next((c for c in cands if (c / "adr_engine.py").is_file()), None)


def _inv_touches_tcb(inv: Mapping[str, Any]) -> bool:
    itype = str(inv.get("type") or "").strip()
    if itype in ("max_loc", "forbid_import", "max_package_loc", "forbid_import_cycle") and not (
        inv.get("scope_glob") or inv.get("glob")
    ):
        return True
    if itype == "forbid_layer_dep" and not (
        inv.get("from_glob") or inv.get("scope_glob") or inv.get("glob")
    ):
        return True
    tcb_targets = tuple(p.lower() for p in (*VERIFIER_ENTRYPOINTS, *TIER_C_EXACT))
    tcb_prefixes = tuple(p.lower() for p in TIER_C_PREFIXES)
    for key in ("path", "pattern", "scope_glob", "glob", "from_glob"):
        raw = str(inv.get(key) or "").strip().lower().replace("\\", "/")
        while raw.startswith("./"):
            raw = raw[2:]
        raw = raw.lstrip("/")
        if not raw:
            continue
        if raw.startswith(("**", "scripts/*.py", "scripts/**/*.py", "scripts/**")):
            return True
        if any(
            ep.startswith(raw.rstrip("*?")) or raw.startswith(ep) or fnmatch.fnmatchcase(ep, raw)
            for ep in tcb_targets
        ):
            return True
        if any(c in raw for c in "*?") and raw.startswith(
            ("scripts/_internal/", ".agents/", "nk_genome/", "nk_tracking/")
        ):
            return True
        if any(
            raw.startswith(pfx)
            or pfx.startswith(raw.rstrip("*?"))
            or fnmatch.fnmatchcase(pfx + "x.py", raw)
            for pfx in tcb_prefixes
        ):
            return True
    return False


def _classify_decisions_md_tier(root: Path, stg: Optional[Path]) -> str:
    """Anti-Bypass A8 (I11/I12): TIER_B solo per append validi con invarianti su file non-TCB, mai
    TIER_A, else TIER_C.
    """
    if (
        stg is None
        or not (stg_dec := stg / "DECISIONS.md").is_file()
        or (s_dir := _resolve_adr_scripts_dir(root, stg)) is None
    ):
        return "TIER_C"
    s_str = str(s_dir)
    added = s_str not in sys.path
    if added:
        sys.path.insert(0, s_str)
    try:
        import importlib

        mod = importlib.import_module("adr_engine")
        mod_file = getattr(mod, "__file__", None)
        if not mod_file or Path(mod_file).resolve().parent != s_dir.resolve():
            return "TIER_C"
    finally:
        if added and s_str in sys.path:
            sys.path.remove(s_str)
    prod_dec = root / "DECISIONS.md"
    prod_txt = (
        prod_dec.read_text(encoding="utf-8-sig", errors="replace") if prod_dec.is_file() else ""
    )
    res = mod.verify_append_only_transition(
        prod_txt, stg_dec.read_text(encoding="utf-8-sig", errors="replace")
    )
    if not res.get("valid") or not res.get("append_only"):
        return "TIER_C"
    new_entries = res.get("new_entries") or []
    if not new_entries or any(not e.get("invariants") for e in new_entries):
        return "TIER_C"
    if res.get("touches_invariants") and any(e.get("supersedes_list") for e in new_entries):
        return "TIER_C"
    if any(_inv_touches_tcb(inv) for e in new_entries for inv in (e.get("invariants") or ())):
        return "TIER_C"
    return "TIER_B"


def _classify_single_path(
    clean_rel: str,
    is_safe: bool,
    closure_low: Set[str],
    *,
    is_hub: bool = True,
    has_syntax_err: bool = False,
) -> Tuple[str, bool]:
    if not is_safe:
        return "TIER_REDLINE", False
    low = clean_rel.lower()
    base, in_closure = low.rsplit("/", 1)[-1], low in closure_low
    if _is_tier_redline(low, base, is_hub=is_hub):
        return "TIER_REDLINE", in_closure
    if _is_tier_c_match(low, base, in_closure, has_syntax_err, is_hub=is_hub):
        return "TIER_C", in_closure
    if not is_hub:
        return _classify_ext_app_path(low), False
    if low in _TIER_A_EXACT:
        return "TIER_A", False
    if low in (
        "nk_tracking/quality_baseline.json",
        "nk_tracking/internal_integrity_index.json",
    ) or low.startswith(_TIER_B_PREFIXES):
        return "TIER_B", False
    return ("TIER_A", False) if _is_hub_tier_a(low) else ("TIER_C", False)


def _classify_staging_item(
    root: Path, stg: Optional[Path], raw: str, closure_low: Set[str], is_hub: bool
) -> Tuple[str, str, bool]:
    clean_rel, is_safe = _normalize_clean_rel(raw)
    if is_safe and clean_rel.lower() == "decisions.md":
        return clean_rel, _classify_decisions_md_tier(root, stg), False
    syn_err = is_safe and _has_syntax_error_in_overlay(root, stg, clean_rel)
    tier, hit_closure = _classify_single_path(
        clean_rel, is_safe, closure_low, is_hub=is_hub, has_syntax_err=syn_err
    )
    return (
        clean_rel,
        _apply_ext_tsconfig_guard(root, stg, clean_rel, is_safe, tier, is_hub),
        hit_closure,
    )


def _compute_tier_summary(
    tier_redline: List[str], tier_c: List[str], tier_b: List[str], has_closure_syn_err: bool = False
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
    root: Path,
    stg: Optional[Path],
    rel_paths: Sequence[str],
    closure_low: Set[str],
    is_hub: bool,
    has_syn_err: bool,
) -> Tuple[List[str], List[str], List[str], List[str], List[str], List[str]]:
    targets: List[str] = []
    tier_redline: List[str] = []
    tier_c: List[str] = []
    tier_b: List[str] = []
    tier_a: List[str] = []
    closure_hits: List[str] = []
    buckets = {"TIER_REDLINE": tier_redline, "TIER_C": tier_c, "TIER_B": tier_b, "TIER_A": tier_a}
    for raw in rel_paths:
        clean_rel, tier, hit_closure = _classify_staging_item(root, stg, raw, closure_low, is_hub)
        tier = "TIER_C" if (has_syn_err and tier != "TIER_REDLINE") else tier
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
        if is_safe and (
            clean_rel.lower().startswith("scripts/")
            or not _is_tier_redline(clean_rel.lower(), clean_rel.lower().rsplit("/", 1)[-1])
        ):
            return False
    return True


def classify_staging_tier(
    repo_root: Union[str, Path],
    rel_paths: Sequence[str],
    *,
    staging_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Classifica i target staging in TIER_A/TIER_B/TIER_C/TIER_REDLINE con RepoRole (S-ADR-04) e
    chiusura AST.
    """
    raw_root = Path(repo_root)
    raw_stg = Path(staging_dir) if staging_dir is not None else None
    pre_reparse = _has_reparse_in_root(raw_root) or (
        raw_stg is not None and _has_reparse_in_root(raw_stg)
    )
    if pre_reparse:
        clean_t = [_normalize_clean_rel(r)[0] for r in rel_paths]
        return {
            "schema_version": "v1",
            "repo_role": "ONLINE_READONLY",
            "effective_tier": "TIER_REDLINE",
            "target_paths": clean_t,
            "tier_redline_paths": clean_t,
            "tier_c_paths": [],
            "tier_b_paths": [],
            "tier_a_paths": [],
            "reverse_closure_hits": [],
            "requires_human_approval": True,
            "broker_eligible": False,
            "reason": "tier_redline_reparse_entry",
        }
    root, stg = raw_root.resolve(), (raw_stg.resolve() if raw_stg is not None else None)
    repo_role = classify_repo_role(root)
    if repo_role == "ONLINE_READONLY":
        clean_t = [_normalize_clean_rel(r)[0] for r in rel_paths]
        return {
            "schema_version": "v1",
            "repo_role": repo_role,
            "effective_tier": "TIER_REDLINE",
            "target_paths": clean_t,
            "tier_redline_paths": clean_t,
            "tier_c_paths": [],
            "tier_b_paths": [],
            "tier_a_paths": [],
            "reverse_closure_hits": [],
            "requires_human_approval": True,
            "broker_eligible": False,
            "reason": "tier_redline_online_readonly",
        }
    closure_set, syn_errors = (
        (frozenset(), [])
        if _all_paths_pure_redline(rel_paths)
        else compute_verifier_ast_closure_with_status(root, VERIFIER_ENTRYPOINTS, staging_dir=stg)
    )
    targets, tier_redline, tier_c, tier_b, tier_a, closure_hits = _classify_batch_items(
        root,
        stg,
        rel_paths,
        {p.lower() for p in closure_set},
        repo_role == "HUB_SOVEREIGN",
        bool(syn_errors),
    )
    eff_tier, req_human, broker_ok, reason = _compute_tier_summary(
        tier_redline, tier_c, tier_b, has_closure_syn_err=bool(syn_errors)
    )
    return {
        "schema_version": "v1",
        "repo_role": repo_role,
        "effective_tier": eff_tier,
        "target_paths": targets,
        "tier_redline_paths": tier_redline,
        "tier_c_paths": tier_c,
        "tier_b_paths": tier_b,
        "tier_a_paths": tier_a,
        "reverse_closure_hits": closure_hits,
        "requires_human_approval": req_human,
        "broker_eligible": broker_ok,
        "reason": reason,
    }


__all__ = [
    "TIER_C_BASENAMES",
    "TIER_C_EXACT",
    "TIER_C_PREFIXES",
    "TIER_REDLINE_BASENAMES",
    "TIER_REDLINE_PREFIXES",
    "VERIFIER_ENTRYPOINTS",
    "classify_repo_role",
    "classify_staging_tier",
    "compute_verifier_ast_closure",
    "compute_verifier_ast_closure_with_status",
]
