# -*- coding: utf-8 -*-
"""Classificatore 4-Tier (TIER_A/B/C/REDLINE), RepoRole (S-ADR-04) e chiusura AST transitiva (pure stdlib -S)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
import threading
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.paths import is_nk_proget_online_path

_FILE_AST_CACHE: Dict[Tuple[str, int, int], Tuple[Tuple[str, ...], Tuple[str, ...], bool]] = {}
_CONTENT_AST_CACHE: Dict[Tuple[str, str], Tuple[Tuple[str, ...], Tuple[str, ...], bool]] = {}
_CLOSURE_BATCH_CACHE: Dict[Tuple[str, str], Tuple[Tuple[Tuple[str, int, int], ...], Tuple[Tuple[str, int, int], ...], FrozenSet[str], Tuple[str, ...]]] = {}
_CACHE_LOCK = threading.Lock()

VERIFIER_ENTRYPOINTS: Tuple[str, ...] = (
    "scripts/nk_hook_gate.py", "scripts/win32_2pc_engine.py", "scripts/rsi_convergence_engine.py",
    "scripts/dast_sandbox_runner.py", "scripts/ast_guard_validator.py", "scripts/nk_sovereign_mcp.py",
    "scripts/tensor_rsi.py", "scripts/quality_baseline_manager.py", "scripts/builder_mutation_gate.py",
    "scripts/platform_runner.py", "scripts/vibe_sprint_router.py", "scripts/nk_session_bootstrap.py",
    "scripts/nk_transcript_tools.py", "scripts/nk_session_handoff.py", "scripts/adr_engine.py",
)
TIER_REDLINE_PREFIXES: Tuple[str, ...] = ("nk_tracking/oracle_holdout/", "tests/holdout/", "nk proget/online/", "nk_tracking/commit_train/", "nk_tracking/tensor_sessions/", ".git/")
TIER_REDLINE_BASENAMES: FrozenSet[str] = frozenset({"oracle_lock_holdout.json", "tests_holdout_lock.json", "oracle_lock.json", "governance_lock.json", "tensor_rsi_lock.json", "active.json", "canary_v1.json"})
TIER_C_BASENAMES: FrozenSet[str] = frozenset({"oracle_lock.json", "oracle_lock_holdout.json", "governance_lock.json", "tensor_rsi_lock.json", "tests_holdout_lock.json", "active.json", "hooks.json", "mcp_config.json", "conftest.py"})
_EXT_SAFE_BASENAMES: FrozenSet[str] = frozenset({"active.json"})
TIER_C_EXACT: FrozenSet[str] = frozenset({
    ".agents/agents.md", ".agents/plugins.json", ".agents/plugins/nk-gate/hooks.json", ".deleted_files.json", "pytest.ini",
    "tests/evals/skill_golden_eval_set.json", "scripts/__init__.py", "scripts/_boot.py", "scripts/_internal/platform_runner_cache.py",
    "scripts/_internal/nk_common/session_grant_store.py", "scripts/_internal/nk_common/report_signing.py", "scripts/_internal/nk_common/command_ledger.py",
    "scripts/_internal/nk_common/commit_train_crypto.py", "scripts/_internal/nk_common/oracle_lock.py", "scripts/_internal/nk_common/commit_train_store.py",
    "scripts/_internal/nk_common/lane_registry.py", "scripts/_internal/tensor_rsi/ticket_auth.py", "scripts/_internal/tensor_rsi/active_slot_io.py",
    "scripts/_internal/tensor_rsi/step_handlers.py", "scripts/_internal/tensor_rsi/oracle_bridge.py", *VERIFIER_ENTRYPOINTS,
})
TIER_C_PREFIXES: Tuple[str, ...] = (
    ".agents/plugins/nk-gate/", ".agents/rules/", "nk_tracking/oracle_holdout/", "nk_tracking/benchmark_suite/", "nk_tracking/tensor_sessions/",
    "nk_tracking/commit_train/", "tests/evals/", "tests/holdout/", "nk_genome/configs/", "scripts/_internal/nk_hook_gate/",
    "scripts/_internal/win32_2pc_engine/", "scripts/_internal/nk_sovereign_mcp/", "scripts/_internal/rsi_convergence_engine/",
    "scripts/_internal/dast_sandbox_runner/", "scripts/_internal/ast_guard_validator/", "scripts/_internal/quality_baseline_manager/",
    "scripts/_internal/nk_transcript_tools/", "scripts/_internal/vibe_sprint_router/", "scripts/_internal/nk_session_bootstrap/",
    "scripts/_internal/builder_mutation_gate/", "scripts/_internal/tensor_rsi/", "scripts/schemas/", "scripts/_internal/nk_common/", "scripts/_internal/nk_session_handoff/",
)
_TIER_B_PREFIXES: Tuple[str, ...] = ("tests/", "scripts/", ".agents/skills/", "nk_genome/")
_TIER_A_PREFIXES: Tuple[str, ...] = ("nk proget/locale/", "nk_external_projects/", "docs/", "nk_docs_and_setup/", "nk_tracking/reports/", "nk_tracking/reports_and_briefs/", "nk_tracking/anchor/")
_TIER_A_EXACT: FrozenSet[str] = frozenset({"readme.md", "changelog.md", "patch_notes.md", "nk_genome/patch_notes.md"})
_EXT_APP_TIER_A_PREFIXES: Tuple[str, ...] = ("src/", "src_app/", "app/", "components/", "lib/", "pages/", "public/", "docs/", "frontend/", "backend/", "static/", "assets/")
_EXT_APP_TIER_A_EXACT: FrozenSet[str] = frozenset({"active.json", "tsconfig.json", "readme.md", "changelog.md", "patch_notes.md", ".gitignore"})
_EXT_TIER_C_PREFIXES: Tuple[str, ...] = (".agents/", "scripts/", "prisma/", ".github/", "deploy/")
_EXT_TIER_C_EXACT: FrozenSet[str] = frozenset({"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "conftest.py", "pytest.ini", "pyproject.toml", "dockerfile", ".npmrc", ".yarnrc", ".env"})
_EXT_TIER_C_BASE_PREFIXES: Tuple[str, ...] = ("requirements", "dockerfile", "docker-compose", "wrangler.", ".yarnrc", ".env")
_EXT_TEST_SUFFIXES: Tuple[str, ...] = (".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.ts", ".spec.tsx", ".spec.js", ".spec.jsx")


def _resolve_overlay_file(root: Path, stg: Optional[Path], rel_posix: str) -> Optional[Path]:
    if stg is not None and (stg_cand := stg / rel_posix).is_file():
        return stg_cand
    prod_cand = root / rel_posix
    return prod_cand if prod_cand.is_file() else None


def _iter_overlay_files(root: Path, stg: Optional[Path], rel_posix: str) -> List[Path]:
    prod_cand = root / rel_posix
    out: List[Path] = [prod_cand] if prod_cand.is_file() else []
    if stg is not None and (stg_cand := stg / rel_posix).is_file() and stg_cand != prod_cand:
        out.append(stg_cand)
    return out


def _collect_top_names(base: Optional[Path]) -> FrozenSet[str]:
    if base is None or not base.is_dir():
        return frozenset()
    try:
        with os.scandir(base) as it:
            return frozenset(ent.name[:-3] if ent.name.endswith(".py") else ent.name for ent in it)
    except OSError:
        return frozenset()


def _build_top_filter(root: Path, stg: Optional[Path]) -> Dict[str, FrozenSet[str]]:
    return {
        "scripts/": _collect_top_names(root / "scripts") | _collect_top_names(stg / "scripts" if stg else None),
        "": _collect_top_names(root) | _collect_top_names(stg),
    }


def _build_dotted_rel_candidates(base: str, parts: List[str]) -> List[str]:
    cands: List[str] = ["scripts/__init__.py"] if base == "scripts/" else []
    cands.extend(f"{base}{'/'.join(parts[:idx])}/__init__.py" for idx in range(1, len(parts)))
    stem = f"{base}{'/'.join(parts)}"
    cands.extend((f"{stem}.py", f"{stem}/__init__.py"))
    return cands


def _dotted_to_rel_candidates(
    root: Path, stg: Optional[Path], dotted: str,
    cache: Optional[Dict[str, bool]] = None, top_filter: Optional[Dict[str, FrozenSet[str]]] = None,
) -> List[str]:
    clean = str(dotted or "").strip(".")
    if not clean:
        return []
    parts = [p for p in clean.split(".") if p]
    raw_prefs: Tuple[str, ...] = ("scripts/", "") if parts[0] != "scripts" else ("",)
    bases = raw_prefs if top_filter is None else tuple(b for b in raw_prefs if parts[0] in top_filter.get(b, ()))
    found: List[str] = []
    for base in bases:
        for rel in _build_dotted_rel_candidates(base, parts):
            if rel in found:
                continue
            exists = (_resolve_overlay_file(root, stg, rel) is not None) if cache is None else cache.setdefault(rel, _resolve_overlay_file(root, stg, rel) is not None)
            if exists:
                found.append(rel)
    return found


def _resolve_relative_import_base(cur_rel: str, level: int) -> Optional[str]:
    parts = cur_rel.split("/")
    if parts and parts[0] == "scripts":
        parts = parts[1:]
    pkg_parts, ascend = parts[:-1], max(0, level - 1)
    return None if ascend > len(pkg_parts) else ".".join(pkg_parts[: len(pkg_parts) - ascend])


def _extract_from_import(cur_rel: str, node: ast.ImportFrom) -> List[str]:
    base = _resolve_relative_import_base(cur_rel, node.level) if node.level > 0 else ""
    if base is None:
        return []
    mod_name = ".".join(p for p in (base, node.module or "") if p)
    out: List[str] = [mod_name] if mod_name else []
    for alias in node.names:
        if alias.name and alias.name != "*":
            out.append(f"{mod_name}.{alias.name}" if mod_name else alias.name)
    return out


def _collect_top_level_str_consts(tree: ast.AST) -> Dict[str, str]:
    consts: Dict[str, str] = {}
    for stmt in getattr(tree, "body", ()):
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                consts[stmt.targets[0].id] = stmt.value.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                consts[stmt.target.id] = stmt.value.value
    return consts


def _extract_str_ref(node: ast.AST, str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return str_consts.get(node.id) if (str_consts and isinstance(node, ast.Name)) else None


def _extract_call_arg_str(node: ast.Call, pos_idx: int, kw_names: Tuple[str, ...], str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    if len(node.args) > pos_idx and (val := _extract_str_ref(node.args[pos_idx], str_consts)) is not None:
        return val
    for kw in node.keywords:
        if kw.arg in kw_names and (val := _extract_str_ref(kw.value, str_consts)) is not None:
            return val
    return None


def _extract_call_package_literal(node: ast.Call, str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    raw_pkg = _extract_call_arg_str(node, 1, ("package",), str_consts)
    return raw_pkg.strip(".") if raw_pkg is not None else None


def _resolve_dynamic_relative_target(raw_mod: str, node: ast.Call, cur_rel: str, str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    if not raw_mod.startswith("."):
        return raw_mod
    level = len(raw_mod) - len(raw_mod.lstrip("."))
    tail, pkg_lit = raw_mod[level:], _extract_call_package_literal(node, str_consts)
    if pkg_lit is None:
        base = _resolve_relative_import_base(cur_rel, level)
    else:
        pkg_parts, ascend = [p for p in pkg_lit.split(".") if p], max(0, level - 1)
        base = None if ascend > len(pkg_parts) else ".".join(pkg_parts[: len(pkg_parts) - ascend])
    return None if base is None else (".".join(p for p in (base, tail) if p) or None)


def _call_name(node: ast.Call) -> str:
    return node.func.id if isinstance(node.func, ast.Name) else (node.func.attr if isinstance(node.func, ast.Attribute) else "")


def _extract_dynamic_import(node: ast.Call, cur_rel: str = "", str_consts: Optional[Dict[str, str]] = None) -> Optional[str]:
    cname = _call_name(node)
    if cname in ("import_module", "__import__", "run_module"):
        kw_n = ("mod_name",) if cname == "run_module" else ("name",)
        if (raw_m := _extract_call_arg_str(node, 0, kw_n, str_consts)) is not None:
            return _resolve_dynamic_relative_target(raw_m, node, cur_rel, str_consts)
    elif cname == "spec_from_file_location":
        if (raw_m := _extract_call_arg_str(node, 0, ("name",), str_consts)) and "." in raw_m:
            return raw_m.strip(".")
    return None


def _extract_dynamic_file_paths(node: ast.Call, str_consts: Optional[Dict[str, str]] = None) -> List[str]:
    spec = {"run_path": (0, ("path_name",)), "spec_from_file_location": (1, ("location",))}.get(_call_name(node))
    return [raw_p] if (spec and (raw_p := _extract_call_arg_str(node, spec[0], spec[1], str_consts))) else []


def _extract_lazy_export_map_modules(tree: ast.AST) -> List[str]:
    str_consts = _collect_top_level_str_consts(tree)
    mods: List[str] = []
    for stmt in getattr(tree, "body", ()):
        val_node: Optional[ast.expr] = None
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_LAZY_EXPORT_MAP" for t in stmt.targets):
            val_node = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "_LAZY_EXPORT_MAP":
            val_node = stmt.value
        if not isinstance(val_node, ast.Dict):
            continue
        for entry_val in val_node.values:
            target = entry_val.elts[0] if isinstance(entry_val, (ast.Tuple, ast.List)) and entry_val.elts else entry_val
            if (mod_s := _extract_str_ref(target, str_consts)) and mod_s.strip():
                mods.append(mod_s.strip())
    return mods


def _extract_import_modules_and_paths(cur_rel: str, tree: ast.AST) -> Tuple[List[str], List[str]]:
    str_consts, modules, file_paths = _collect_top_level_str_consts(tree), _extract_lazy_export_map_modules(tree), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names if alias.name)
        elif isinstance(node, ast.ImportFrom):
            modules.extend(_extract_from_import(cur_rel, node))
        elif isinstance(node, ast.Call):
            if (dyn := _extract_dynamic_import(node, cur_rel, str_consts)):
                modules.append(dyn)
            file_paths.extend(_extract_dynamic_file_paths(node, str_consts))
    return modules, file_paths


def _extract_import_modules(cur_rel: str, tree: ast.AST) -> List[str]:
    return _extract_import_modules_and_paths(cur_rel, tree)[0]


def _build_safe_path_cands(cur_rel: str, raw_path: str) -> List[str]:
    clean = str(raw_path or "").replace("\\", "/").strip()
    while clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return []
    cur_parent = Path(cur_rel).parent.as_posix()
    raw_cands = [clean, f"scripts/{clean}"] + ([f"{cur_parent}/{clean}"] if cur_parent and cur_parent != "." else [])
    out: List[str] = []
    for cand in raw_cands:
        parts = [p for p in cand.split("/") if p and p != "."]
        if parts and ".." not in parts:
            out.append("/".join(parts))
    return out


def _resolve_file_path_candidates(root: Path, stg: Optional[Path], cur_rel: str, raw_path: str) -> List[str]:
    return list(dict.fromkeys(n for n in _build_safe_path_cands(cur_rel, raw_path) if _resolve_overlay_file(root, stg, n) is not None))


def _store_ast_cache_entry(key: Any, ckey: Tuple[str, str], res: Tuple[Tuple[str, ...], Tuple[str, ...], bool]) -> None:
    with _CACHE_LOCK:
        if len(_CONTENT_AST_CACHE) >= 512:
            _CONTENT_AST_CACHE.clear()
        _CONTENT_AST_CACHE[ckey] = res
        if key is not None:
            if len(_FILE_AST_CACHE) >= 512:
                _FILE_AST_CACHE.clear()
            _FILE_AST_CACHE[key] = res


def _parse_cached_file_refs(fp: Path, cur: str) -> Tuple[Tuple[str, ...], Tuple[str, ...], bool]:
    try:
        st = fp.stat()
        key: Optional[Tuple[str, int, int]] = (str(fp), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        key = None
    with _CACHE_LOCK:
        if key is not None and (hit := _FILE_AST_CACHE.get(key)) is not None:
            return hit
    raw_bytes = fp.read_bytes()
    ckey = (cur, hashlib.sha256(raw_bytes).hexdigest())
    with _CACHE_LOCK:
        if (chit := _CONTENT_AST_CACHE.get(ckey)) is not None:
            if key is not None and len(_FILE_AST_CACHE) < 512:
                _FILE_AST_CACHE[key] = chit
            return chit
    try:
        tree = ast.parse(raw_bytes.decode("utf-8-sig", errors="replace"), filename=cur)
        mods, fpaths = _extract_import_modules_and_paths(cur, tree)
        res: Tuple[Tuple[str, ...], Tuple[str, ...], bool] = (tuple(mods), tuple(fpaths), False)
    except SyntaxError:
        res = ((), (), True)
    _store_ast_cache_entry(key, ckey, res)
    return res


def _snapshot_dir_py_stats(base_dir: Optional[Path]) -> Tuple[Tuple[str, int, int], ...]:
    if base_dir is None or not base_dir.is_dir():
        return ()
    out: List[Tuple[str, int, int]] = []
    for fp in sorted(base_dir.rglob("*.py")):
        try:
            st = fp.stat()
            out.append((str(fp), int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            out.append((str(fp), -1, -1))
    return tuple(out)


def _stats_still_match(stats: Tuple[Tuple[str, int, int], ...]) -> bool:
    for fp_s, mtime_ns, size in stats:
        try:
            st = Path(fp_s).stat()
            if int(st.st_mtime_ns) != mtime_ns or int(st.st_size) != size:
                return False
        except OSError:
            return False
    return True


def _enqueue_refs(
    root: Path, stg: Optional[Path], fp: Path, cur: str, visited: Dict[str, str], queue: Deque[str],
    syn_errors: List[str], seen_mods: Set[str], exist_cache: Dict[str, bool], top_filter: Optional[Dict[str, FrozenSet[str]]] = None,
) -> None:
    mods, fpaths, had_syn = _parse_cached_file_refs(fp, cur)
    if had_syn and cur not in syn_errors:
        syn_errors.append(cur)
    for mod_name in mods:
        if mod_name not in seen_mods:
            seen_mods.add(mod_name)
            queue.extend(c for c in _dotted_to_rel_candidates(root, stg, mod_name, exist_cache, top_filter) if c.lower() not in visited)
    for raw_fp in fpaths:
        queue.extend(c for c in _resolve_file_path_candidates(root, stg, cur, raw_fp) if c.lower() not in visited)


def _run_closure_bfs(root: Path, stg: Optional[Path], entrypoints: Sequence[str]) -> Tuple[FrozenSet[str], Tuple[str, ...], Tuple[Tuple[str, int, int], ...]]:
    queue: Deque[str] = deque(ep for ep in entrypoints if _resolve_overlay_file(root, stg, ep) is not None)
    visited, seen_mods, exist_cache, top_filter = {}, set(), {}, _build_top_filter(root, stg)
    dep_stats, syn_errors = [], []
    while queue:
        cur = queue.popleft()
        files = _iter_overlay_files(root, stg, cur)
        if cur.lower() in visited or not files:
            continue
        visited[cur.lower()] = cur
        for fp in files:
            if fp.exists():
                dep_stats.append((str(fp), int(fp.stat().st_mtime_ns), int(fp.stat().st_size)))
            _enqueue_refs(root, stg, fp, cur, visited, queue, syn_errors, seen_mods, exist_cache, top_filter)
    return frozenset(visited.values()), tuple(syn_errors), tuple(dep_stats)


def compute_verifier_ast_closure_with_status(
    repo_root: Union[str, Path], entrypoints: Sequence[str], *, staging_dir: Optional[Union[str, Path]] = None,
) -> Tuple[FrozenSet[str], List[str]]:
    """Calcola la chiusura AST BFS con deque, cache batch e tracking SyntaxError fail-closed."""
    root = Path(repo_root).resolve()
    stg = Path(staging_dir).resolve() if staging_dir is not None else None
    batch_key, stg_snap = (str(root), str(stg) if stg is not None else ""), _snapshot_dir_py_stats(stg)
    with _CACHE_LOCK:
        cached = _CLOSURE_BATCH_CACHE.get(batch_key)
    if cached is not None and cached[0] == stg_snap and _stats_still_match(cached[1]):
        return cached[2], list(cached[3])
    closure_res, syn_tup, dep_stats = _run_closure_bfs(root, stg, entrypoints)
    with _CACHE_LOCK:
        if len(_CLOSURE_BATCH_CACHE) >= 16:
            _CLOSURE_BATCH_CACHE.clear()
        _CLOSURE_BATCH_CACHE[batch_key] = (stg_snap, dep_stats, closure_res, syn_tup)
    return closure_res, list(syn_tup)


def _has_reparse_in_root(rp: Path) -> bool:
    cur = rp
    while True:
        if is_reparse_entry(cur):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def _is_explicit_ext_root(rp: Path, real_rp: Path) -> bool:
    return any("nk_external_projects" in (pl := [p.lower() for p in c.parts]) or ("nk proget" in pl and "locale" in pl) for c in (rp, real_rp))


def _has_hub_markers(real_rp: Path) -> bool:
    return ((real_rp / ".agents" / "skills").is_dir() and (real_rp / "scripts" / "tensor_rsi.py").is_file()) or (real_rp / "nk_tracking" / "oracle_holdout").is_dir() or (real_rp / "tests" / "evals").is_dir()


def classify_repo_role(repo_root: Optional[Path] = None) -> str:
    """Classifica il ruolo repository con precedence ONLINE_READONLY > HUB_SOVEREIGN > EXTERNAL_APP via realpath."""
    self_real = Path(os.path.realpath(__file__))
    if is_nk_proget_online_path(self_real):
        return "ONLINE_READONLY"
    if repo_root is None:
        return "HUB_SOVEREIGN"
    rp = Path(repo_root)
    real_rp = Path(os.path.realpath(str(rp)))
    if _has_reparse_in_root(rp) or is_nk_proget_online_path(rp) or is_nk_proget_online_path(real_rp):
        return "ONLINE_READONLY"
    if _is_explicit_ext_root(rp, real_rp):
        return "EXTERNAL_APP"
    if _has_hub_markers(real_rp):
        return "HUB_SOVEREIGN"
    return "EXTERNAL_APP" if any((real_rp / d).is_dir() for d in ("src_app", "src", "app", "frontend", "backend")) else "HUB_SOVEREIGN"


def _is_hub_repository_root(repo_root: Optional[Path]) -> bool:
    """True per NK_Hub sovrano/Online/non-app; False per repo app esterne."""
    return classify_repo_role(repo_root) != "EXTERNAL_APP"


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
    if not clean_rel.lower().endswith(".py") or (eff_fp := _resolve_overlay_file(root, stg, clean_rel)) is None:
        return False
    try:
        ast.parse(eff_fp.read_text(encoding="utf-8-sig", errors="replace"), filename=clean_rel)
        return False
    except SyntaxError:
        return True


def compute_verifier_ast_closure(repo_root: Union[str, Path], *, staging_dir: Optional[Union[str, Path]] = None) -> FrozenSet[str]:
    """Traccia ricorsivamente l'unione delle chiusure AST prod + staging dai verificatori."""
    return compute_verifier_ast_closure_with_status(repo_root, VERIFIER_ENTRYPOINTS, staging_dir=staging_dir)[0]


def _is_ext_sensitive_subpath(low: str, base: str) -> bool:
    return low in _EXT_TIER_C_EXACT or low.startswith(_EXT_TIER_C_PREFIXES) or base.startswith(_EXT_TIER_C_BASE_PREFIXES) or ".config." in base or "/auth/" in f"/{low}" or base.startswith(("middleware.", "proxy."))

def _is_ext_tier_b(low: str, base: str) -> bool:
    return low in ("nk_tracking/quality_baseline.json", ".coveragerc") or (low.startswith("tests/") and low.endswith(".py") and base != "conftest.py") or low.endswith(_EXT_TEST_SUFFIXES)


def _classify_ext_app_path(low: str) -> str:
    base = low.rsplit("/", 1)[-1]
    if _is_ext_sensitive_subpath(low, base):
        return "TIER_C"
    if _is_ext_tier_b(low, base):
        return "TIER_B"
    return "TIER_A" if (low.startswith(_EXT_APP_TIER_A_PREFIXES) or low in _EXT_APP_TIER_A_EXACT or (low.startswith("nk_tracking/") and low.endswith(".md"))) else "TIER_C"

def _is_safe_tsconfig_extends(ext_val: Any) -> bool:
    items = [ext_val] if isinstance(ext_val, str) else (list(ext_val) if isinstance(ext_val, list) else None)
    if items is None:
        return False
    return all(isinstance(r, str) and (s := r.strip()) and not s.startswith(("..", "/", "\\")) and ":" not in s and "\x00" not in s for r in items)

def _is_tsconfig_tier_a_safe(root: Path, stg: Optional[Path], clean_rel: str) -> bool:
    if (eff_fp := _resolve_overlay_file(root, stg, clean_rel)) is None or is_reparse_entry(eff_fp):
        return False
    try:
        data = json.loads(eff_fp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    if isinstance(co := data.get("compilerOptions"), dict) and co.get("plugins"):
        return False
    return True if "extends" not in data else _is_safe_tsconfig_extends(data["extends"])

def _ext_bypasses_tier_c(low: str, base: str, is_hub: bool) -> bool:
    return not is_hub and base in _EXT_SAFE_BASENAMES and low in _EXT_SAFE_BASENAMES

def _matches_tier_c_table(low: str, base: str, is_hub: bool) -> bool:
    return (low in TIER_C_EXACT and (is_hub or low not in _EXT_SAFE_BASENAMES)) or (base in TIER_C_BASENAMES and (is_hub or base not in _EXT_SAFE_BASENAMES)) or low.startswith(TIER_C_PREFIXES)

def _is_tier_c_match(low: str, base: str, in_closure: bool, has_syntax_err: bool, *, is_hub: bool = True) -> bool:
    return True if (has_syntax_err or in_closure) else (False if _ext_bypasses_tier_c(low, base, is_hub) else _matches_tier_c_table(low, base, is_hub))

def _is_git_redline(low: str) -> bool:
    return low == ".git" or "/.git/" in low or low.endswith("/.git")

def _is_tier_redline(low: str, base: str, *, is_hub: bool = True) -> bool:
    base_rl = base in TIER_REDLINE_BASENAMES and (is_hub or low != "active.json")
    return _is_git_redline(low) or low.startswith(("nk_tracking/commit_train/", "nk_tracking/tensor_sessions/")) or low.startswith(TIER_REDLINE_PREFIXES) or base_rl

def _is_hub_tier_a(low: str) -> bool:
    return low.startswith(_TIER_A_PREFIXES) or low in _TIER_A_EXACT or (low.startswith("nk_tracking/") and low.endswith(".md"))

def _resolve_adr_scripts_dir(root: Path, stg: Optional[Path]) -> Optional[Path]:
    """Risolve la directory scripts/ contenente adr_engine.py (staging -> root -> engine fallback)."""
    cands = (stg / "scripts" if stg is not None else None, root / "scripts", Path(__file__).resolve().parents[2])
    return next((c for c in cands if c is not None and (c / "adr_engine.py").is_file()), None)

def _classify_decisions_md_tier(root: Path, stg: Optional[Path]) -> str:
    """Anti-Bypass A8 (I11/I12): TIER_A solo per append ADR informativi (zero invarianti), else TIER_C."""
    if stg is None or not (stg_dec := stg / "DECISIONS.md").is_file() or (s_dir := _resolve_adr_scripts_dir(root, stg)) is None:
        return "TIER_C"
    if str(s_dir) not in sys.path:
        sys.path.insert(0, str(s_dir))
    import importlib
    mod = importlib.import_module("adr_engine")
    prod_dec = root / "DECISIONS.md"
    prod_txt = prod_dec.read_text(encoding="utf-8-sig", errors="replace") if prod_dec.is_file() else ""
    res = mod.verify_append_only_transition(prod_txt, stg_dec.read_text(encoding="utf-8-sig", errors="replace"))
    return "TIER_A" if res.get("tier_a_eligible") else "TIER_C"

def _classify_single_path(clean_rel: str, is_safe: bool, closure_low: Set[str], *, is_hub: bool = True, has_syntax_err: bool = False) -> Tuple[str, bool]:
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
    if low in ("nk_tracking/quality_baseline.json", "nk_tracking/internal_integrity_index.json") or low.startswith(_TIER_B_PREFIXES):
        return "TIER_B", False
    return ("TIER_A", False) if _is_hub_tier_a(low) else ("TIER_C", False)

def _apply_ext_tsconfig_guard(root: Path, stg: Optional[Path], clean_rel: str, is_safe: bool, tier: str, is_hub: bool) -> str:
    if not is_hub and is_safe and clean_rel.lower() == "tsconfig.json" and tier == "TIER_A" and not _is_tsconfig_tier_a_safe(root, stg, clean_rel):
        return "TIER_C"
    return tier


def _classify_staging_item(root: Path, stg: Optional[Path], raw: str, closure_low: Set[str], is_hub: bool) -> Tuple[str, str, bool]:
    clean_rel, is_safe = _normalize_clean_rel(raw)
    if is_safe and clean_rel.lower() == "decisions.md":
        return clean_rel, _classify_decisions_md_tier(root, stg), False
    syn_err = is_safe and _has_syntax_error_in_overlay(root, stg, clean_rel)
    tier, hit_closure = _classify_single_path(clean_rel, is_safe, closure_low, is_hub=is_hub, has_syntax_err=syn_err)
    return clean_rel, _apply_ext_tsconfig_guard(root, stg, clean_rel, is_safe, tier, is_hub), hit_closure

def _compute_tier_summary(tier_redline: List[str], tier_c: List[str], tier_b: List[str], has_closure_syn_err: bool = False) -> Tuple[str, bool, bool, str]:
    if tier_redline:
        return "TIER_REDLINE", True, False, "tier_redline_immutable_boundary"
    if has_closure_syn_err:
        return "TIER_C", True, False, "tier_c_verifier_closure_syntax_error"
    if tier_c:
        return "TIER_C", False, True, "tier_c_autonomous_9_proofs"
    if tier_b:
        return "TIER_B", False, True, "tier_b_gate_rsi_eligible"
    return "TIER_A", False, True, "tier_a_autonomous"

def _classify_batch_items(root: Path, stg: Optional[Path], rel_paths: Sequence[str], closure_low: Set[str], is_hub: bool, has_syn_err: bool) -> Tuple[List[str], List[str], List[str], List[str], List[str], List[str]]:
    targets, tier_redline, tier_c, tier_b, tier_a, closure_hits = [], [], [], [], [], []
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
        if is_safe and (clean_rel.lower().startswith("scripts/") or not _is_tier_redline(clean_rel.lower(), clean_rel.lower().rsplit("/", 1)[-1])):
            return False
    return True

def classify_staging_tier(repo_root: Union[str, Path], rel_paths: Sequence[str], *, staging_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Classifica i target staging in TIER_A/TIER_B/TIER_C/TIER_REDLINE con RepoRole (S-ADR-04) e chiusura AST."""
    root, stg = Path(repo_root).resolve(), (Path(staging_dir).resolve() if staging_dir is not None else None)
    repo_role = classify_repo_role(root)
    if repo_role == "ONLINE_READONLY":
        clean_t = [_normalize_clean_rel(r)[0] for r in rel_paths]
        return {"schema_version": "v1", "repo_role": repo_role, "effective_tier": "TIER_REDLINE", "target_paths": clean_t, "tier_redline_paths": clean_t, "tier_c_paths": [], "tier_b_paths": [], "tier_a_paths": [], "reverse_closure_hits": [], "requires_human_approval": True, "broker_eligible": False, "reason": "tier_redline_online_readonly"}
    closure_set, syn_errors = (frozenset(), []) if _all_paths_pure_redline(rel_paths) else compute_verifier_ast_closure_with_status(root, VERIFIER_ENTRYPOINTS, staging_dir=stg)
    targets, tier_redline, tier_c, tier_b, tier_a, closure_hits = _classify_batch_items(root, stg, rel_paths, {p.lower() for p in closure_set}, repo_role == "HUB_SOVEREIGN", bool(syn_errors))
    eff_tier, req_human, broker_ok, reason = _compute_tier_summary(tier_redline, tier_c, tier_b, has_closure_syn_err=bool(syn_errors))
    return {"schema_version": "v1", "repo_role": repo_role, "effective_tier": eff_tier, "target_paths": targets, "tier_redline_paths": tier_redline, "tier_c_paths": tier_c, "tier_b_paths": tier_b, "tier_a_paths": tier_a, "reverse_closure_hits": closure_hits, "requires_human_approval": req_human, "broker_eligible": broker_ok, "reason": reason}
