# -*- coding: utf-8 -*-
# [ROLE]: Fail-closed 7-grid Test Impact Analysis (Grid TIA) engine and NVMe grid cap auditor.
"""Motore Grid TIA (Test Impact Analysis) fail-closed a 7 griglie + audit cap NVMe."""

from __future__ import annotations

import ast
import json
import re
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from _internal.nk_common.paths import normalize_rel_posix
from schemas.test_grid_contracts import (
    CANONICAL_GRID_IDS,
    GridCapAuditReport,
    GridIdLiteral,
    GridSelectionPlan,
    RunTierLiteral,
    TestGridManifestV1,
)

_MANIFEST_REL = Path("nk_genome/configs/tensor_rsi/test_grid_manifest.json")
_DYNAMIC_CALL_NAMES = frozenset(
    {"load_nk_script_module", "load_script_by_relpath", "init_nk_facade", "import_module"}
)
_REV_GRAPH_CACHE: Dict[
    Tuple[str, Optional[str], Tuple[Tuple[str, int, int], ...]],
    Tuple[Dict[str, Set[str]], List[str]],
] = {}
_CONTRACT_TAG_RE = re.compile(r"\bC-\d{3}\b")


def _norm_rel(raw: str) -> str:
    return normalize_rel_posix(raw, strip_prefixes=("NK_Hub/",))


def _parametrize_mult(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    mult = 1
    for dec in node.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        fn = dec.func
        nm = (
            fn.attr
            if isinstance(fn, ast.Attribute)
            else (fn.id if isinstance(fn, ast.Name) else "")
        )
        if (
            nm == "parametrize"
            and len(dec.args) >= 2
            and isinstance(dec.args[1], (ast.List, ast.Tuple, ast.Set))
        ):
            mult *= max(1, len(dec.args[1].elts))
    return mult


def _count_def_tests_ast(py_file: Path) -> Tuple[int, Set[str]]:
    """Conta i test effettivi (incl. parametrize) e i contratti C-XXX taggati via AST."""
    txt = py_file.read_text(encoding="utf-8-sig", errors="replace")
    cids = set(_CONTRACT_TAG_RE.findall(txt))
    tree = ast.parse(txt)
    cnt = sum(
        _parametrize_mult(node)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    )
    return cnt, cids


def _load_deleted_set(stg_base: Path) -> Set[str]:
    del_p = stg_base / ".deleted_files.json"
    if not del_p.is_file():
        return set()
    raw_d = json.loads(del_p.read_text(encoding="utf-8-sig"))
    items = raw_d.get("deleted_files", []) if isinstance(raw_d, dict) else raw_d
    return {_norm_rel(str(x)) for x in items}


def _collect_active_tests(ws_root: Path, stg_base: Path, deleted: Set[str]) -> Dict[str, Path]:
    active_tests: Dict[str, Path] = {}
    for base_d in (ws_root / "tests", stg_base / "tests"):
        if not base_d.is_dir():
            continue
        root_ref = stg_base if base_d.parent == stg_base else ws_root
        for p in sorted(base_d.rglob("test_*.py")):
            if "__pycache__" in p.parts:
                continue
            rel = p.relative_to(root_ref).as_posix()
            if rel not in deleted or base_d.parent == stg_base:
                active_tests[rel] = p
    return active_tests


def _audit_single_grid(
    gid: GridIdLiteral,
    sp: Any,
    min_tests_per_grid: int,
    always_on_p0: str,
    active_tests: Dict[str, Path],
    found_cids: Set[str],
) -> Tuple[int, int, List[str]]:
    cnt = p0_cnt = g_l1 = g_l2 = g_l3 = 0
    for rel in (*sp.fast_files, *sp.integration_files, *sp.stress_files):
        if (fp := active_tests.get(rel)) is None:
            continue
        n, cids = _count_def_tests_ast(fp)
        found_cids.update(cids)
        cnt += n
        p0_cnt = n if rel == always_on_p0 else p0_cnt
        if rel in sp.fast_files:
            g_l1 += n
        elif rel in sp.integration_files:
            g_l2 += n
        else:
            g_l3 += n
    viols: List[str] = []
    cap = getattr(sp, "cap_per_grid", None)
    if cap is not None and cnt > cap:
        viols.append(f"GRID_CAP_EXCEEDED:{gid}:{cnt}>{cap}")
    if cnt < min_tests_per_grid:
        viols.append(f"GRID_BELOW_MIN:{gid}:{cnt}<{min_tests_per_grid}")
    tcaps = getattr(sp, "tier_caps", None)
    if tcaps is not None and (g_l1 > tcaps.l1_max or g_l2 > tcaps.l2_max or g_l3 > tcaps.l3_max):
        viols.append(f"GRID_TIER_CAP_EXCEEDED:{gid}:({g_l1},{g_l2},{g_l3})")
    return cnt, p0_cnt, viols


def _effective_file_exists(ws_root: Path, stg_base: Path, deleted: Set[str], rel_path: str) -> bool:
    norm = _norm_rel(rel_path)
    if not norm:
        return False
    if stg_base.is_dir() and (stg_base / norm).is_file():
        return True
    return norm not in deleted and (ws_root / norm).is_file()


def _audit_manifest_paths(
    ws_root: Path,
    stg_base: Path,
    deleted: Set[str],
    manifest: TestGridManifestV1,
) -> List[str]:
    """Verifica l'esistenza su disco di fail_closed_triggers e contracts[*].target_scripts."""
    viols: List[str] = []
    for trig in manifest.fail_closed_triggers:
        norm_t = _norm_rel(trig)
        if not _effective_file_exists(ws_root, stg_base, deleted, norm_t):
            viols.append(f"MISSING_TRIGGER_FILE:{norm_t}")
    for contract in manifest.contracts:
        for target in contract.target_scripts:
            norm_s = _norm_rel(target)
            if not _effective_file_exists(ws_root, stg_base, deleted, norm_s):
                viols.append(f"MISSING_CONTRACT_TARGET:{contract.contract_id}:{norm_s}")
    return viols


def load_grid_manifest(ws_root: Path, *, lane_id: Optional[str] = None) -> TestGridManifestV1:
    """Carica il manifesto Grid-7 preferendo lane/staging se presente."""
    cands: List[Path] = []
    if lane_id:
        cands.append(ws_root / ".staging" / "lanes" / lane_id / _MANIFEST_REL)
    cands.extend([ws_root / ".staging" / _MANIFEST_REL, ws_root / _MANIFEST_REL])
    for cand in cands:
        if cand.is_file():
            return TestGridManifestV1.model_validate_json(cand.read_text(encoding="utf-8-sig"))
    raise FileNotFoundError(f"Manifesto Grid-7 assente: {ws_root / _MANIFEST_REL}")


def _glob_matches(rel_path: str, pattern: str) -> bool:
    norm_r, norm_p = _norm_rel(rel_path), _norm_rel(pattern)
    if norm_p.endswith("/**"):
        pref = norm_p[:-3] + "/"
        return norm_r.startswith(pref)
    return fnmatch(norm_r, norm_p)


def map_script_to_grid(rel_path: str, manifest: TestGridManifestV1) -> Optional[GridIdLiteral]:
    """Mappa deterministicamente uno script a una delle 7 griglie G0..G6."""
    norm_r = _norm_rel(rel_path)
    for gid in CANONICAL_GRID_IDS:
        spec = manifest.grids[gid]
        if any(_glob_matches(norm_r, pat) for pat in spec.script_globs):
            return gid
    return None


def _extract_call_str_deps(node: ast.Call) -> Set[str]:
    fn = node.func
    name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
    if name not in _DYNAMIC_CALL_NAMES:
        return set()
    return {
        a.value for a in node.args[:2] if isinstance(a, ast.Constant) and isinstance(a.value, str)
    }


def _is_lazy_export_map_node(node: ast.Assign | ast.AnnAssign) -> bool:
    if isinstance(node, ast.AnnAssign):
        return isinstance(node.target, ast.Name) and node.target.id == "_LAZY_EXPORT_MAP"
    return any(isinstance(t, ast.Name) and t.id == "_LAZY_EXPORT_MAP" for t in node.targets)


def _collect_top_str_constants(tree: ast.AST) -> Dict[str, str]:
    """Raccoglie le costanti stringa top-level per risolvere gli alias in _LAZY_EXPORT_MAP."""
    consts: Dict[str, str] = {}
    for stmt in getattr(tree, "body", ()):
        val = getattr(stmt, "value", None)
        if not (isinstance(val, ast.Constant) and isinstance(val.value, str)):
            continue
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            consts[stmt.target.id] = val.value
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Name):
                    consts[t.id] = val.value
    return consts


def _resolve_lazy_dep_token(v: ast.AST, str_consts: Optional[Mapping[str, str]]) -> Optional[str]:
    cand = v.elts[0] if (isinstance(v, ast.Tuple) and v.elts) else v
    if isinstance(cand, ast.Constant) and isinstance(cand.value, str):
        return cand.value
    if isinstance(cand, ast.Name) and str_consts and cand.id in str_consts:
        return str_consts[cand.id]
    return None


def _extract_lazy_map_deps(
    node: ast.Assign | ast.AnnAssign, str_consts: Optional[Mapping[str, str]] = None
) -> Set[str]:
    if not _is_lazy_export_map_node(node) or not isinstance(node.value, ast.Dict):
        return set()
    return {
        tok
        for v in node.value.values
        if (tok := _resolve_lazy_dep_token(v, str_consts)) is not None
    }


def _extract_import_from_tokens(node: ast.ImportFrom, rel: str) -> Set[str]:
    out: Set[str] = set()
    if node.level > 0:
        sub_rel = rel[8:] if rel.startswith("scripts/") else rel
        pkg_parts = Path(sub_rel).parent.parts
        up = node.level - 1
        if up > len(pkg_parts):
            return out
        base_parts = pkg_parts[: len(pkg_parts) - up] if up else pkg_parts
        mod_parts = tuple(p for p in (node.module or "").split(".") if p)
        base_mod = ".".join(base_parts + mod_parts).casefold()
    else:
        if not node.module:
            return out
        base_mod = node.module.casefold()
    if base_mod:
        out.add(base_mod)
    for alias in node.names:
        if alias.name == "*":
            continue
        out.add(f"{base_mod}.{alias.name}".casefold() if base_mod else alias.name.casefold())
    return out


def _build_cf_rel_map(scripts_rels: Collection[str] | Mapping[str, str]) -> Mapping[str, str]:
    return (
        scripts_rels
        if isinstance(scripts_rels, Mapping)
        else {r.casefold(): r for r in scripts_rels}
    )


def _resolve_mod_token_to_rel(
    token: str, scripts_rels: Collection[str] | Mapping[str, str]
) -> Set[str]:
    norm = str(token or "").replace("\\", "/").strip().lstrip("./").casefold()
    if not norm:
        return set()
    cf_map = _build_cf_rel_map(scripts_rels)
    if norm.endswith(".py"):
        cand = norm if norm.startswith("scripts/") else f"scripts/{norm}"
        return {cf_map[cand]} if cand in cf_map else set()
    mod = norm[8:] if norm.startswith("scripts.") else norm
    mod_path = mod.replace(".", "/")
    cands = {
        f"scripts/{mod_path}.py",
        f"scripts/{mod_path}/__init__.py",
        f"scripts/_internal/{mod_path}.py",
    }
    return {cf_map[c] for c in cands if c in cf_map}


def _iter_scripts_py(base_dir: Path, root_ref: Path) -> Dict[str, Path]:
    if not base_dir.is_dir():
        return {}
    return {
        p.relative_to(root_ref).as_posix(): p
        for p in sorted(base_dir.rglob("*.py"))
        if "__pycache__" not in p.parts
    }


def _collect_overlay_scripts(ws_root: Path, lane_id: Optional[str] = None) -> Dict[str, Path]:
    stg_base = (ws_root / ".staging" / "lanes" / lane_id) if lane_id else (ws_root / ".staging")
    deleted = _load_deleted_set(stg_base)
    out = {
        k: v for k, v in _iter_scripts_py(ws_root / "scripts", ws_root).items() if k not in deleted
    }
    out.update(_iter_scripts_py(stg_base / "scripts", stg_base))
    return out


def _build_scripts_fingerprint(files_map: Dict[str, Path]) -> Tuple[Tuple[str, int, int], ...]:
    """Calcola il fingerprint stat (mtime_ns, size) per caching AST del grafo import."""
    entries: List[Tuple[str, int, int]] = []
    for rel, fp in sorted(files_map.items()):
        try:
            st = fp.stat()
            entries.append((rel, int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            entries.append((rel, 0, 0))
    return tuple(entries)


def _extract_single_file_tokens(fp: Path, rel: str) -> Tuple[Set[str], Optional[str]]:
    """Esegue un singolo ast.parse estraendo import statici, relativi e loader dinamici."""
    try:
        src = fp.read_text(encoding="utf-8-sig", errors="replace")
        tree = ast.parse(src)
    except OSError:
        return set(), None
    except SyntaxError as exc:
        return set(), f"{rel}: {exc}"
    str_consts = _collect_top_str_constants(tree)
    tokens: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tokens.update(alias.name.casefold() for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            tokens.update(_extract_import_from_tokens(node, rel))
        elif isinstance(node, ast.Call):
            tokens.update(_extract_call_str_deps(node))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            tokens.update(_extract_lazy_map_deps(node, str_consts=str_consts))
    return tokens, None


def _build_reverse_import_graph(
    ws_root: Path, lane_id: Optional[str] = None
) -> Tuple[Dict[str, Set[str]], List[str]]:
    """Costruisce grafo inverso import AST + loader dinamici con cache stat e single-parse."""
    files_map = _collect_overlay_scripts(ws_root, lane_id=lane_id)
    cache_key = (str(Path(ws_root).resolve()), lane_id, _build_scripts_fingerprint(files_map))
    if (cached := _REV_GRAPH_CACHE.get(cache_key)) is not None:
        return {k: set(v) for k, v in cached[0].items()}, list(cached[1])
    all_rels_cf = {r.casefold(): r for r in files_map.keys()}
    rev_graph: Dict[str, Set[str]] = {}
    parse_errors: List[str] = []
    for rel, fp in files_map.items():
        tokens, parse_err = _extract_single_file_tokens(fp, rel)
        if parse_err is not None:
            parse_errors.append(parse_err)
            continue
        for tok in tokens:
            for dep_rel in _resolve_mod_token_to_rel(tok, all_rels_cf):
                rev_graph.setdefault(dep_rel, set()).add(rel)
    while len(_REV_GRAPH_CACHE) >= 16:
        _REV_GRAPH_CACHE.pop(next(iter(_REV_GRAPH_CACHE)))
    _REV_GRAPH_CACHE[cache_key] = ({k: set(v) for k, v in rev_graph.items()}, list(parse_errors))
    return rev_graph, parse_errors


def _expand_depth2(seeds: Sequence[str], rev_graph: Dict[str, Set[str]]) -> Set[str]:
    visited: Set[str] = set(seeds)
    frontier: Set[str] = set(seeds)
    for _depth in range(2):
        nxt: Set[str] = set()
        for node in frontier:
            nxt.update(rev_graph.get(node, ()))
        nxt -= visited
        visited.update(nxt)
        frontier = nxt
        if not frontier:
            break
    return visited


def _collect_all_grid_files(
    manifest: TestGridManifestV1, *, tier: RunTierLiteral, include_stress: bool
) -> List[str]:
    files: List[str] = [manifest.always_on_p0_file]
    for gid in CANONICAL_GRID_IDS:
        spec = manifest.grids[gid]
        files.extend(spec.fast_files)
        if tier in ("T1", "T3"):
            files.extend(spec.integration_files)
        if tier == "T3" and include_stress:
            files.extend(spec.stress_files)
    return list(dict.fromkeys(files))


def _build_test_file_to_grids(manifest: TestGridManifestV1) -> Dict[str, Set[GridIdLiteral]]:
    mapping: Dict[str, Set[GridIdLiteral]] = {}
    for gid in CANONICAL_GRID_IDS:
        spec = manifest.grids[gid]
        for tf in (*spec.fast_files, *spec.integration_files, *spec.stress_files):
            mapping.setdefault(_norm_rel(tf), set()).add(gid)
    return mapping


def _collect_test_file_grids(
    ch: str,
    test_to_grids: Dict[str, Set[GridIdLiteral]],
    impacted_grids: Set[GridIdLiteral],
) -> None:
    if ch in test_to_grids:
        impacted_grids.update(test_to_grids[ch])
    if ch.startswith(("tests/test_g", "tests/stress/test_g")) and ch.endswith(".py"):
        if gid_m := re.search(r"test_(g[0-6])", ch):
            impacted_grids.add(gid_m.group(1).upper())  # type: ignore[arg-type]


def _collect_impact_reasons(
    manifest: TestGridManifestV1,
    norm_changed: Sequence[str],
    expanded_py: Set[str],
) -> Tuple[Set[GridIdLiteral], List[str], List[str]]:
    reasons: List[str] = []
    unmapped: List[str] = []
    impacted_grids: Set[GridIdLiteral] = set()
    triggers = {_norm_rel(t) for t in manifest.fail_closed_triggers}
    test_to_grids = _build_test_file_to_grids(manifest)
    for ch in norm_changed:
        if ch in triggers:
            reasons.append(f"FAIL_CLOSED_TRIGGER:{ch}")
        else:
            _collect_test_file_grids(ch, test_to_grids, impacted_grids)
    for py_f in sorted(expanded_py):
        gid = map_script_to_grid(py_f, manifest)
        if gid is None:
            unmapped.append(py_f)
            reasons.append(f"UNMAPPED_SCRIPT:{py_f}")
        else:
            impacted_grids.add(gid)
            if manifest.grids[gid].fail_closed_full_grid:
                reasons.append(f"KERNEL_GRID_{gid}_CHANGED")
    return impacted_grids, reasons, unmapped


def _select_grid_files_for_tier(
    manifest: TestGridManifestV1, tier: RunTierLiteral, eff_grids: Sequence[GridIdLiteral]
) -> Tuple[str, ...]:
    sel: List[str] = [manifest.always_on_p0_file]
    if tier == "T2":
        for gid in CANONICAL_GRID_IDS:
            sel.extend(manifest.grids[gid].fast_files)
    for gid in eff_grids:
        sel.extend(manifest.grids[gid].fast_files)
        sel.extend(manifest.grids[gid].integration_files)
    return tuple(dict.fromkeys(sel))


def select_grid_targets(
    ws_root: Path,
    changed_files: Sequence[str],
    *,
    tier: RunTierLiteral = "T1",
    lane_id: Optional[str] = None,
    include_stress: bool = False,
) -> GridSelectionPlan:
    """Seleziona i file test per T1/T2/T3 garantendo P0 always-on e fallback
    fail-closed FULL_GRID.
    """
    manifest = load_grid_manifest(ws_root, lane_id=lane_id)
    norm_changed = tuple(dict.fromkeys(_norm_rel(f) for f in changed_files if _norm_rel(f)))
    rev_graph, parse_errors = _build_reverse_import_graph(ws_root, lane_id=lane_id)
    changed_py = [f for f in norm_changed if f.startswith("scripts/") and f.endswith(".py")]
    impacted_grids, reasons, unmapped = _collect_impact_reasons(
        manifest, norm_changed, _expand_depth2(changed_py, rev_graph)
    )
    if tier == "T3":
        reasons.append("TIER_T3_CERTIFICATION")
    if parse_errors:
        reasons.append("AST_PARSE_ERROR_FAIL_CLOSED")
    if len(impacted_grids) >= 4:
        reasons.append("MULTI_GRID_FANOUT_GE_4")
    if not norm_changed and tier == "T1":
        reasons.append("NO_CHANGED_FILES_FULL_GRID")
    if reasons:
        targets = _collect_all_grid_files(manifest, tier="T3", include_stress=include_stress)
        return GridSelectionPlan(
            tier=tier,
            mode="FULL_GRID",
            changed_files=norm_changed,
            impacted_grids=CANONICAL_GRID_IDS,
            target_test_files=tuple(targets),
            fail_closed_reasons=tuple(dict.fromkeys(reasons)),
            unmapped_scripts=tuple(unmapped),
            ast_parse_errors=tuple(parse_errors),
        )
    eff_grids = tuple(g for g in CANONICAL_GRID_IDS if g in impacted_grids)
    return GridSelectionPlan(
        tier=tier,
        mode="GRID_SELECTIVE",
        changed_files=norm_changed,
        impacted_grids=eff_grids or ("G0",),
        target_test_files=_select_grid_files_for_tier(manifest, tier, eff_grids),
        fail_closed_reasons=(),
        unmapped_scripts=(),
        ast_parse_errors=(),
    )


def audit_grid_caps(ws_root: Path, *, lane_id: Optional[str] = None) -> GridCapAuditReport:
    """
    Verifica file canonici, esistenza path, cap <= 150/griglia, P0 <= 30, min >= 5 e 100% contratti.
    """
    manifest = load_grid_manifest(ws_root, lane_id=lane_id)
    stg_base = (ws_root / ".staging" / "lanes" / lane_id) if lane_id else (ws_root / ".staging")
    deleted = _load_deleted_set(stg_base)
    active_tests = _collect_active_tests(ws_root, stg_base, deleted)
    allowed_files = {
        rel
        for gid in CANONICAL_GRID_IDS
        for sp in (manifest.grids[gid],)
        for rel in (*sp.fast_files, *sp.integration_files, *sp.stress_files)
    }
    unauthorized = sorted(f for f in active_tests if f not in allowed_files)
    violations: List[str] = [f"UNAUTHORIZED_TEST_FILE:{u}" for u in unauthorized]
    violations.extend(_audit_manifest_paths(ws_root, stg_base, deleted, manifest))
    per_grid: Dict[str, int] = {}
    found_cids: Set[str] = set()
    p0_cnt = total = 0
    for gid in CANONICAL_GRID_IDS:
        g_cnt, g_p0, g_viols = _audit_single_grid(
            gid,
            manifest.grids[gid],
            manifest.governor.min_tests_per_grid,
            manifest.always_on_p0_file,
            active_tests,
            found_cids,
        )
        per_grid[gid] = g_cnt
        total += g_cnt
        p0_cnt = g_p0 or p0_cnt
        violations.extend(g_viols)
    if p0_cnt > manifest.governor.p0_sub_cap:
        violations.append(f"P0_SUBCAP_EXCEEDED:{p0_cnt}>{manifest.governor.p0_sub_cap}")
    expected_cids = {c.contract_id for c in manifest.contracts}
    missing_cids = sorted(expected_cids - found_cids)
    violations.extend(f"MISSING_CONTRACT:{mc}" for mc in missing_cids)
    return GridCapAuditReport(
        passed=(not violations),
        total_tests=total,
        per_grid_counts=per_grid,
        p0_count=p0_cnt,
        contracts_total=len(expected_cids),
        contracts_covered=len(expected_cids - set(missing_cids)),
        missing_contracts=tuple(missing_cids),
        unauthorized_test_files=tuple(unauthorized),
        violations=tuple(violations),
    )


__all__ = [
    "audit_grid_caps",
    "load_grid_manifest",
    "map_script_to_grid",
    "select_grid_targets",
]
