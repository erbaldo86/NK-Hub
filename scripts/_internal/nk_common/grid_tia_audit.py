# -*- coding: utf-8 -*-
"""Helper di audit cap, contratti e verifica path per Grid TIA."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from schemas.test_grid_contracts import GridIdLiteral, TestGridManifestV1

_CONTRACT_TAG_RE = re.compile(r"\bC-\d{3}\b")


def _norm_rel(raw: str) -> str:
    clean = str(raw or "").strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    if clean.startswith("NK_Hub/"):
        clean = clean[7:]
    return clean.lstrip("/")


def _parametrize_mult(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    mult = 1
    for dec in node.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        fn = dec.func
        nm = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        if nm == "parametrize" and len(dec.args) >= 2 and isinstance(dec.args[1], (ast.List, ast.Tuple, ast.Set)):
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
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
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
    gid: GridIdLiteral, sp: Any, min_tests_per_grid: int, always_on_p0: str, active_tests: Dict[str, Path], found_cids: Set[str],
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
    if cnt > sp.cap_per_grid:
        viols.append(f"GRID_CAP_EXCEEDED:{gid}:{cnt}>{sp.cap_per_grid}")
    if cnt < min_tests_per_grid:
        viols.append(f"GRID_BELOW_MIN:{gid}:{cnt}<{min_tests_per_grid}")
    if g_l1 > sp.tier_caps.l1_max or g_l2 > sp.tier_caps.l2_max or g_l3 > sp.tier_caps.l3_max:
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
    ws_root: Path, stg_base: Path, deleted: Set[str], manifest: TestGridManifestV1,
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
