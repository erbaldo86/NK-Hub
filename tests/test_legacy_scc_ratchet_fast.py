# [ROLE]: Anti-regression AST ratchet gate for scripts/ top-level and legacy lazy import SCCs.
"""Enforces zero top-level import cycles and freezes the 15 legacy intra-package lazy SCCs."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = HUB_ROOT / "scripts"

pytestmark = pytest.mark.fast

# Frozen baseline of the 15 pre-existing intra-package lazy SCCs in scripts/.
# Monotonic ratchet: len(all_sccs) may only shrink, and no new module may enter an SCC.
FROZEN_LEGACY_SCCS: Tuple[FrozenSet[str], ...] = (
    frozenset(
        {
            "_internal.adr_engine.cli",
            "_internal.adr_engine.invariants",
        }
    ),
    frozenset(
        {
            "_internal.ast_guard_validator",
            "_internal.ast_guard_validator.dead_code_guard",
            "_internal.ast_guard_validator.quality_diff_metrics",
            "_internal.ast_guard_validator.sast_call_checks",
            "_internal.ast_guard_validator.sast_checker",
            "_internal.ast_guard_validator.scope_checker",
            "_internal.ast_guard_validator.signature_collector",
            "_internal.ast_guard_validator.validator",
        }
    ),
    frozenset(
        {
            "_internal.ast_guard_validator.anti_goodhart_rules",
            "_internal.ast_guard_validator.quality_diff_rules",
        }
    ),
    frozenset(
        {
            "_internal.ast_repo_mapper",
            "_internal.ast_repo_mapper.generator",
            "_internal.ast_repo_mapper.polyglot_extractor",
            "_internal.ast_repo_mapper.ranking_and_slicing",
            "_internal.ast_repo_mapper.symbol_extractor",
        }
    ),
    frozenset(
        {
            "_internal.dast_sandbox_runner",
            "_internal.dast_sandbox_runner.e2e_and_audit",
            "_internal.dast_sandbox_runner.e2e_probe_runners",
            "_internal.dast_sandbox_runner.e2e_pytest_helpers",
            "_internal.dast_sandbox_runner.e2e_pytest_metrics",
            "_internal.dast_sandbox_runner.e2e_report_cache",
            "_internal.dast_sandbox_runner.playwright_c6_runner",
            "_internal.dast_sandbox_runner.sandbox_fs",
            "_internal.dast_sandbox_runner.staging_overlay",
            "_internal.dast_sandbox_runner.staging_snapshot",
            "_internal.dast_sandbox_runner.win32_job",
        }
    ),
    frozenset(
        {
            "_internal.nk_common.command_ledger",
            "_internal.nk_common.commit_train_store",
            "_internal.nk_common.governance_seal",
            "_internal.nk_common.lane_cli_steps",
            "_internal.nk_common.lane_leases",
            "_internal.nk_common.lane_registry",
            "_internal.nk_common.night_queue_store",
            "_internal.nk_common.nvme_base_cache",
            "_internal.nk_common.orch_tree_reader",
            "_internal.nk_common.report_signing",
            "_internal.nk_common.session_grant_crypto",
            "_internal.nk_common.session_grant_store",
            "_internal.nk_common.session_grant_z2",
            "_internal.nk_common.tas_ssot_io",
        }
    ),
    frozenset(
        {
            "_internal.nk_hook_gate",
            "_internal.nk_hook_gate.constants",
            "_internal.nk_hook_gate.core_context",
            "_internal.nk_hook_gate.shell_backtick_parens",
            "_internal.nk_hook_gate.shell_ps_posix",
            "_internal.nk_hook_gate.shell_tokenize",
        }
    ),
    frozenset(
        {
            "_internal.nk_hook_gate.ast_inline_call_targets",
            "_internal.nk_hook_gate.ast_inline_escape",
            "_internal.nk_hook_gate.ast_inline_guard",
            "_internal.nk_hook_gate.ast_inline_tempfile",
            "_internal.nk_hook_gate.mcp_sovereign_helpers",
            "_internal.nk_hook_gate.orch_tree_state",
            "_internal.nk_hook_gate.path_redirection_rules",
            "_internal.nk_hook_gate.path_safety",
            "_internal.nk_hook_gate.shell_parser",
            "_internal.nk_hook_gate.shell_redaction",
            "_internal.nk_hook_gate.shell_ro_search_mask",
            "_internal.nk_hook_gate.shell_write_detector",
            "_internal.nk_hook_gate.target_classifier",
            "_internal.nk_hook_gate.target_protected_rules",
            "_internal.nk_hook_gate.target_staging_rules",
            "_internal.nk_hook_gate.turbo_env_dump_guard",
            "_internal.nk_hook_gate.turbo_policy_guard",
            "_internal.nk_hook_gate.turbo_ro_external_rules",
            "_internal.nk_hook_gate.write_gate",
            "_internal.nk_hook_gate.write_gate_inputs",
            "_internal.nk_hook_gate.write_gate_shell_guards",
            "_internal.nk_hook_gate.write_gate_targets",
        }
    ),
    frozenset(
        {
            "_internal.nk_session_bootstrap.constants",
            "_internal.nk_session_bootstrap.resilience_tail",
            "_internal.nk_session_bootstrap.transcript_discovery",
        }
    ),
    frozenset(
        {
            "_internal.nk_session_handoff",
            "_internal.nk_session_handoff.anchor_io",
            "_internal.nk_session_handoff.constants",
            "_internal.nk_session_handoff.ecosystem_discovery",
            "_internal.nk_session_handoff.ecosystem_scanner",
            "_internal.nk_session_handoff.handoff_engine",
            "_internal.nk_session_handoff.handoff_isolation",
            "_internal.nk_session_handoff.session_retention",
            "_internal.nk_session_handoff.session_state",
            "_internal.nk_session_handoff.turn_milestone",
        }
    ),
    frozenset(
        {
            "_internal.nk_session_handoff.cli",
            "_internal.nk_session_handoff.cli_commands",
            "_internal.nk_session_handoff.cli_helpers",
            "_internal.nk_session_handoff.cli_parser_and_modes",
            "_internal.nk_session_handoff.registry_core",
            "_internal.nk_session_handoff.registry_verify_and_render",
        }
    ),
    frozenset(
        {
            "_internal.rsi_convergence_engine",
            "_internal.rsi_convergence_engine.profiles",
            "_internal.rsi_convergence_engine.report_sanitizers",
        }
    ),
    frozenset(
        {
            "_internal.rsi_convergence_engine.eco_audits",
            "_internal.rsi_convergence_engine.ecosystem_verify",
            "_internal.rsi_convergence_engine.ecosystem_verify_helpers",
            "_internal.rsi_convergence_engine.engine",
            "_internal.rsi_convergence_engine.gt14_bundle_builder",
            "_internal.rsi_convergence_engine.gt14_probes",
            "_internal.rsi_convergence_engine.loop_and_cove",
            "_internal.rsi_convergence_engine.rsi_cli",
            "_internal.rsi_convergence_engine.vibe_check_runner",
        }
    ),
    frozenset(
        {
            "_internal.win32_2pc_engine.commit_train_orchestrator",
            "_internal.win32_2pc_engine.promoter",
            "_internal.win32_2pc_engine.sublane_consolidator",
        }
    ),
    frozenset(
        {
            "_internal.win32_2pc_engine.journal",
            "_internal.win32_2pc_engine.lock_refreeze",
            "_internal.win32_2pc_engine.tensor_session_guard",
        }
    ),
)

FROZEN_LEGACY_SCC_COUNT = len(FROZEN_LEGACY_SCCS)
_DEFERRED_SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


@dataclass
class _WalkContext:
    cur_mod: str
    cur_fp: Path
    mod_to_file: Dict[str, Path]
    top_level_only: bool
    edges: Set[str] = field(default_factory=set)


@dataclass
class _TarjanState:
    next_index: int = 0
    stack: List[str] = field(default_factory=list)
    on_stack: Set[str] = field(default_factory=set)
    indices: Dict[str, int] = field(default_factory=dict)
    lowlink: Dict[str, int] = field(default_factory=dict)
    sccs: List[FrozenSet[str]] = field(default_factory=list)


def _discover_modules(scripts_dir: Path) -> Dict[str, Path]:
    mod_to_file: Dict[str, Path] = {}
    for fp in sorted(scripts_dir.rglob("*.py")):
        rel = fp.relative_to(scripts_dir).as_posix()
        if rel == "__init__.py" or "__pycache__" in fp.parts:
            continue
        if rel.endswith("/__init__.py"):
            mod = rel[:-12].replace("/", ".")
        else:
            mod = rel[:-3].replace("/", ".")
        mod_to_file[mod] = fp
    return mod_to_file


def _is_type_checking_guard(test_node: ast.expr) -> bool:
    if isinstance(test_node, ast.Name):
        return test_node.id == "TYPE_CHECKING"
    if isinstance(test_node, ast.Attribute):
        return test_node.attr == "TYPE_CHECKING"
    return False


def _strip_scripts_prefix(name: str) -> str:
    if name == "scripts":
        return ""
    if name.startswith("scripts."):
        return name[8:]
    return name


def _resolve_nearest_module(name: str, mod_to_file: Dict[str, Path]) -> Optional[str]:
    if not name:
        return None
    parts = name.split(".")
    for idx in range(len(parts), 0, -1):
        cand = ".".join(parts[:idx])
        if cand in mod_to_file:
            return cand
    return None


def _resolve_import_node(node: ast.Import, mod_to_file: Dict[str, Path]) -> List[str]:
    found: List[str] = []
    for alias in node.names:
        norm = _strip_scripts_prefix(alias.name)
        target = _resolve_nearest_module(norm, mod_to_file)
        if target is not None:
            found.append(target)
    return found


def _compute_import_from_base(cur_mod: str, cur_fp: Path, node: ast.ImportFrom) -> Optional[str]:
    base = node.module or ""
    if node.level == 0:
        return _strip_scripts_prefix(base)
    cur_parts = cur_mod.split(".")
    pkg_parts = cur_parts if cur_fp.name == "__init__.py" else cur_parts[:-1]
    up = node.level - 1
    if up > len(pkg_parts):
        return None
    prefix = pkg_parts[: len(pkg_parts) - up]
    if not base:
        return ".".join(prefix)
    return ".".join(prefix + base.split("."))


def _resolve_import_from_node(
    node: ast.ImportFrom,
    ctx: _WalkContext,
) -> List[str]:
    full = _compute_import_from_base(ctx.cur_mod, ctx.cur_fp, node)
    if full is None:
        return []
    found: List[str] = []
    has_star = False
    for alias in node.names:
        if alias.name == "*":
            has_star = True
            continue
        cand = f"{full}.{alias.name}" if full else alias.name
        if cand in ctx.mod_to_file:
            found.append(cand)
    if full in ctx.mod_to_file and (not found or has_star):
        found.append(full)
    elif not found and full:
        nearest = _resolve_nearest_module(full, ctx.mod_to_file)
        if nearest is not None:
            found.append(nearest)
    return found


def _walk_imports(node: ast.AST, ctx: _WalkContext) -> None:
    if isinstance(node, ast.If) and _is_type_checking_guard(node.test):
        for stmt in node.orelse:
            _walk_imports(stmt, ctx)
        return
    if ctx.top_level_only and isinstance(node, _DEFERRED_SCOPE_NODES):
        return
    if isinstance(node, ast.Import):
        targets = _resolve_import_node(node, ctx.mod_to_file)
        ctx.edges.update(m for m in targets if m != ctx.cur_mod)
        return
    if isinstance(node, ast.ImportFrom):
        targets = _resolve_import_from_node(node, ctx)
        ctx.edges.update(m for m in targets if m != ctx.cur_mod)
        return
    for child in ast.iter_child_nodes(node):
        _walk_imports(child, ctx)


def _build_import_graphs(
    scripts_dir: Path,
) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]]]:
    mod_to_file = _discover_modules(scripts_dir)
    top_graph: Dict[str, Set[str]] = {}
    all_graph: Dict[str, Set[str]] = {}
    for mod, fp in sorted(mod_to_file.items()):
        tree = ast.parse(fp.read_text(encoding="utf-8-sig"), filename=str(fp))
        top_ctx = _WalkContext(mod, fp, mod_to_file, top_level_only=True)
        all_ctx = _WalkContext(mod, fp, mod_to_file, top_level_only=False)
        _walk_imports(tree, top_ctx)
        _walk_imports(tree, all_ctx)
        top_graph[mod] = top_ctx.edges
        all_graph[mod] = all_ctx.edges
    return top_graph, all_graph


def _pop_scc(root: str, state: _TarjanState) -> FrozenSet[str]:
    members: List[str] = []
    while True:
        item = state.stack.pop()
        state.on_stack.remove(item)
        members.append(item)
        if item == root:
            return frozenset(members)


def _strongconnect(node: str, graph: Dict[str, Set[str]], state: _TarjanState) -> None:
    state.indices[node] = state.next_index
    state.lowlink[node] = state.next_index
    state.next_index += 1
    state.stack.append(node)
    state.on_stack.add(node)
    for target in sorted(graph.get(node, ())):
        if target not in state.indices:
            _strongconnect(target, graph, state)
            state.lowlink[node] = min(state.lowlink[node], state.lowlink[target])
        elif target in state.on_stack:
            state.lowlink[node] = min(state.lowlink[node], state.indices[target])
    if state.lowlink[node] == state.indices[node]:
        comp = _pop_scc(node, state)
        if len(comp) > 1:
            state.sccs.append(comp)


def _find_sccs(graph: Dict[str, Set[str]]) -> List[FrozenSet[str]]:
    state = _TarjanState()
    for node in sorted(graph):
        if node not in state.indices:
            _strongconnect(node, graph, state)
    return sorted(state.sccs, key=lambda comp: sorted(comp))


def _internal_pkg(mod: str) -> Optional[str]:
    parts = mod.split(".")
    if len(parts) >= 2 and parts[0] == "_internal":
        return f"{parts[0]}.{parts[1]}"
    return None


def _format_scc(comp: FrozenSet[str]) -> str:
    return ", ".join(sorted(comp))


def test_legacy_scc_baseline_and_ratchet() -> None:
    """Verify zero top-level cycles, zero cross-package SCCs, and monotonic legacy ratchet."""
    top_graph, all_graph = _build_import_graphs(SCRIPTS_DIR)
    top_sccs = _find_sccs(top_graph)
    all_sccs = _find_sccs(all_graph)

    assert top_sccs == [], "Top-level import cycle(s) forbidden:\n" + "\n".join(
        _format_scc(c) for c in top_sccs
    )
    assert len(all_sccs) <= FROZEN_LEGACY_SCC_COUNT, (
        f"Legacy SCC count regressed: {len(all_sccs)} > {FROZEN_LEGACY_SCC_COUNT}"
    )

    cross_pkg: List[str] = []
    unfrozen: List[str] = []
    for comp in all_sccs:
        pkgs = sorted({p for mod in comp if (p := _internal_pkg(mod)) is not None})
        if len(pkgs) > 1:
            cross_pkg.append(f"{pkgs}: {_format_scc(comp)}")
        if not any(comp <= frozen for frozen in FROZEN_LEGACY_SCCS):
            unfrozen.append(_format_scc(comp))

    assert cross_pkg == [], "Cross-package _internal SCC(s) forbidden:\n" + "\n".join(cross_pkg)
    assert unfrozen == [], "New or expanded import SCC(s) detected:\n" + "\n".join(unfrozen)


def test_scc_detector_handles_type_checking_relative_and_abs_imports(tmp_path: Path) -> None:
    """Self-test AST resolver across TYPE_CHECKING, ast.Import, abs ImportFrom, and rel imports."""
    scripts_dir = tmp_path / "scripts"
    pkg_dir = scripts_dir / "_internal" / "sample_pkg"
    pkg_dir.mkdir(parents=True)
    (scripts_dir / "__init__.py").write_text("", encoding="utf-8")
    (scripts_dir / "_internal" / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")

    # Top-level cycle via ast.Import and scripts.-prefixed absolute ImportFrom.
    (scripts_dir / "alpha.py").write_text("import beta\n", encoding="utf-8")
    (scripts_dir / "beta.py").write_text(
        "from scripts.alpha import __name__\n",
        encoding="utf-8",
    )
    # TYPE_CHECKING-only cycle must be excluded from both graphs.
    (scripts_dir / "tc_one.py").write_text(
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import tc_two\n",
        encoding="utf-8",
    )
    (scripts_dir / "tc_two.py").write_text(
        "import typing\nif typing.TYPE_CHECKING:\n    import tc_one\n",
        encoding="utf-8",
    )
    # Function-local relative cycle must appear in all_graph only, never top_graph.
    (pkg_dir / "rel_a.py").write_text(
        "def load():\n    from . import rel_b\n    return rel_b\n",
        encoding="utf-8",
    )
    (pkg_dir / "rel_b.py").write_text(
        "def load():\n    from .rel_a import load as fn\n    return fn\n",
        encoding="utf-8",
    )

    top_graph, all_graph = _build_import_graphs(scripts_dir)
    top_sccs = _find_sccs(top_graph)
    all_sccs = _find_sccs(all_graph)

    assert top_sccs == [frozenset({"alpha", "beta"})]
    assert all_sccs == [
        frozenset({"_internal.sample_pkg.rel_a", "_internal.sample_pkg.rel_b"}),
        frozenset({"alpha", "beta"}),
    ]
