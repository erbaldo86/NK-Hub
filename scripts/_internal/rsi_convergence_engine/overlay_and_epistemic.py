# [ROLE]: Overlay path/Markdown scanner and deterministic AST epistemic-conflict analyzer for RSI.
"""Overlay path normalization, Markdown overlay scanning, and AST assertion conflict analysis."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

EXCLUDED_SCAN_DIRS: Set[str] = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".staging",
    ".pytest_cache",
    "NK_External_Projects",
    "NK_Hub",
    "01_Agenti_Skill_e_Regole",
    "nk_docs_and_setup",
}
_OP_MAP: Dict[type, str] = {
    ast.Eq: "EQ",
    ast.Is: "EQ",
    ast.NotEq: "NEQ",
    ast.IsNot: "NEQ",
    ast.Gt: "GT",
    ast.GtE: "GTE",
    ast.Lt: "LT",
    ast.LtE: "LTE",
}
_FLIP_OP_MAP: Dict[str, str] = {
    "EQ": "EQ",
    "NEQ": "NEQ",
    "GT": "LT",
    "GTE": "LTE",
    "LT": "GT",
    "LTE": "GTE",
}


def _strip_leading_prefix(clean: str, prefix: str, allow_strip: bool) -> Tuple[str, bool]:
    if allow_strip and clean.startswith(prefix):
        return clean[len(prefix) :].lstrip("/"), True
    return clean, False


def _strip_root_and_staging_prefix(
    clean: str, prefix: str, can_strip_prod: bool, is_stg: bool
) -> Tuple[str, bool]:
    """Rimuove un ciclo di prefisso root o .staging/ da clean restituendo (clean, stripped)."""
    clean, stripped = _strip_leading_prefix(clean, prefix, can_strip_prod)
    if not stripped and is_stg:
        c_idx, c_rel, _c_lane = strip_staging_rel_parts(tuple(clean.split("/")))
        if c_idx == 0:
            return "/".join(c_rel).lstrip("/"), True
    return clean, stripped


def normalize_rel_for_root(root: Path, rel_path: str) -> str:
    """Normalizza un path relativo rimuovendo prefissi duplicati NK_Hub/ (fix P0-02)."""
    clean = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    while clean.startswith("./"):
        clean = clean[2:].lstrip("/")
    resolved_root = Path(root).resolve()
    stg_idx, _rel, _lane = strip_staging_rel_parts(resolved_root.parts)
    is_stg = resolved_root.name == ".staging" or stg_idx >= 0
    prod_root = Path(*resolved_root.parts[:stg_idx]) if stg_idx >= 0 else resolved_root
    prefix = f"{prod_root.name}/" if prod_root.name else ""
    can_strip_prod = bool(prefix) and (
        prod_root.name == "NK_Hub" or not (prod_root / prod_root.name).is_dir()
    )
    while clean:
        clean, stripped = _strip_root_and_staging_prefix(clean, prefix, can_strip_prod, is_stg)
        if not stripped:
            break
    return clean


def _parse_deleted_manifest_rels(deleted_manifest: Path) -> Set[str]:
    """Legge .deleted_files.json tramite parser SSOT tas_ssot_io in modo fail-safe."""
    if not deleted_manifest.is_file():
        return set()
    try:
        items = parse_deleted_files_manifest(deleted_manifest)
    except (OSError, ValueError):
        return set()
    return {
        str(item).strip().replace("\\", "/").lstrip("/")
        for item in items
        if item is not None and str(item).strip()
    }


def _should_include_md_entry(
    md_p: Path, base_dir: Path, excluded_dirs: Set[str], deleted_rels: Set[str], clean_sub: str
) -> Optional[str]:
    """Restituisce rel_inside se md_p e attivo ed escluso da deleted_rels/lanes."""
    if not md_p.is_file():
        return None
    rel_inside = md_p.relative_to(base_dir).as_posix()
    rel_parts = Path(rel_inside).parts
    if base_dir.name == ".staging" and rel_parts and is_lane_container_entry(rel_parts):
        return None
    full_rel = f"{clean_sub}/{rel_inside}" if clean_sub else rel_inside
    if any(part in excluded_dirs for part in rel_parts) or full_rel in deleted_rels:
        return None
    return rel_inside


def _scan_md_tree(
    base_dir: Path, recursive: bool, excluded_dirs: Set[str], deleted_rels: Set[str], clean_sub: str
) -> Dict[str, Path]:
    """Raccoglie file Markdown da una directory escludendo cartelle ignorate e rimossi."""
    out: Dict[str, Path] = {}
    if not base_dir.is_dir():
        return out
    iterator = base_dir.rglob("*.md") if recursive else base_dir.glob("*.md")
    for md_p in sorted(iterator):
        rel_inside = _should_include_md_entry(
            md_p, base_dir, excluded_dirs, deleted_rels, clean_sub
        )
        if rel_inside is not None:
            out[rel_inside] = md_p
    return out


def resolve_effective_staging(
    root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> Path:
    """Risolve staging_dir esplicito (es. NVMe eval) oppure .staging/[lanes/<id>/]."""
    if staging_dir is not None:
        raw_p = Path(staging_dir)
        if is_reparse_entry(raw_p):
            raise OSError(f"Reparse point vietato su staging_dir: {raw_p}")
        return raw_p.resolve()
    return resolve_staging_dir(root, lane_id=lane_id)[0]


def _collect_overlay_md_files(
    root: Path,
    rel_subdir: str,
    recursive: bool = True,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> List[Path]:
    """Unisce i file Markdown di produzione con gli override presenti in .staging/."""
    resolved_root = Path(root).resolve()
    clean_sub = normalize_rel_for_root(resolved_root, rel_subdir).strip("/")
    stg_idx, _r, _l = strip_staging_rel_parts(resolved_root.parts)
    is_stg = resolved_root.name == ".staging" or stg_idx >= 0
    prod_root = Path(*resolved_root.parts[:stg_idx]) if stg_idx >= 0 else resolved_root
    stg_root = (
        resolved_root
        if is_stg
        else resolve_effective_staging(prod_root, lane_id=lane_id, staging_dir=staging_dir)
    )
    prod_base, stg_base = (
        (prod_root / clean_sub if clean_sub else prod_root),
        (stg_root / clean_sub if clean_sub else stg_root),
    )
    deleted_rels = _parse_deleted_manifest_rels(stg_root / ".deleted_files.json")
    overlay_map = _scan_md_tree(prod_base, recursive, EXCLUDED_SCAN_DIRS, deleted_rels, clean_sub)
    if stg_base.resolve() != prod_base.resolve():
        overlay_map.update(
            _scan_md_tree(stg_base, recursive, EXCLUDED_SCAN_DIRS - {".staging"}, set(), clean_sub)
        )
    return [overlay_map[k] for k in sorted(overlay_map.keys())]


def _is_excluded_rel_path(path: Path, base_root: Path) -> bool:
    """Verifica se il percorso relativo a base_root attraversa directory escluse."""
    try:
        rel_parts = path.relative_to(base_root).parts
    except ValueError:
        rel_parts = path.parts
    return any(part in EXCLUDED_SCAN_DIRS for part in rel_parts)


def resolve_candidate_impl(
    root: Path, rel_path: str, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> Path:
    """Risolve un file privilegiando .staging/ senza duplicare il prefisso NK_Hub/ (P0-02)."""
    norm_rel = normalize_rel_for_root(root, rel_path)
    stg_dir = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    for cand in (stg_dir / norm_rel, root / norm_rel):
        if cand.exists():
            return cand
    if root.name == ".staging" and (root.parent / norm_rel).exists():
        return root.parent / norm_rel
    return root / norm_rel


def load_staging_deleted_set_impl(
    root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
) -> Set[str]:
    """Carica i percorsi relativi destinati a cancellazione da .staging/.deleted_files.json."""
    base = Path(root)
    stg_dir = (
        resolve_effective_staging(base, lane_id=lane_id, staging_dir=staging_dir)
        if (staging_dir is not None or lane_id is not None or base.name != ".staging")
        else base
    )
    return _parse_deleted_manifest_rels(stg_dir / ".deleted_files.json")


def _parse_single_assertion_ast(raw_stmt: str) -> Optional[ast.expr]:
    """Estrae l'espressione booleana da una stringa 'assert ...' o espressione Python."""
    cleaned = (raw_stmt or "").strip()
    if not cleaned:
        return None
    try:
        mod = ast.parse(cleaned)
    except SyntaxError:
        return None
    if not mod.body:
        return None
    stmt = mod.body[0]
    return (
        stmt.test
        if isinstance(stmt, ast.Assert)
        else (stmt.value if isinstance(stmt, ast.Expr) else None)
    )


def _extract_lhs_op_rhs(expr_node: ast.expr) -> Optional[Tuple[str, str, bool, Any]]:
    """Normalizza un confronto o espressione booleana in (lhs, op, is_lit_rhs, rhs)."""
    if isinstance(expr_node, ast.UnaryOp) and isinstance(expr_node.op, ast.Not):
        return (ast.unparse(expr_node.operand).strip(), "EQ", True, False)
    if (
        isinstance(expr_node, ast.Compare)
        and len(expr_node.ops) == 1
        and len(expr_node.comparators) == 1
    ):
        op_kind = _OP_MAP.get(type(expr_node.ops[0]))
        if op_kind is None:
            return None
        left_n, right_n = expr_node.left, expr_node.comparators[0]
        try:
            return (ast.unparse(left_n).strip(), op_kind, True, ast.literal_eval(right_n))
        except (ValueError, SyntaxError):
            pass
        try:
            return (
                ast.unparse(right_n).strip(),
                _FLIP_OP_MAP[op_kind],
                True,
                ast.literal_eval(left_n),
            )
        except (ValueError, SyntaxError):
            return (ast.unparse(left_n).strip(), op_kind, False, ast.unparse(right_n).strip())
    return (ast.unparse(expr_node).strip(), "EQ", True, True)


def _literals_strictly_distinct(val_a: Any, val_b: Any) -> bool:
    if isinstance(val_a, bool) or isinstance(val_b, bool):
        return True if type(val_a) is not type(val_b) else (val_a is not val_b)
    if val_a is None or val_b is None:
        return val_a is not val_b
    return bool(val_a != val_b)


def _numeric_bounds_disjoint(op_a: str, val_a: float, op_b: str, val_b: float) -> bool:
    if op_a == "EQ":
        cmp_map = {
            "GT": val_a > val_b,
            "GTE": val_a >= val_b,
            "LT": val_a < val_b,
            "LTE": val_a <= val_b,
        }
        return (not cmp_map[op_b]) if op_b in cmp_map else False
    if op_b == "EQ":
        return _numeric_bounds_disjoint(op_b, val_b, op_a, val_a)
    if op_a in ("GT", "GTE") and op_b in ("LT", "LTE"):
        return val_a > val_b or (val_a == val_b and not (op_a == "GTE" and op_b == "LTE"))
    if op_b in ("GT", "GTE") and op_a in ("LT", "LTE"):
        return _numeric_bounds_disjoint(op_b, val_b, op_a, val_a)
    return False


def _safe_numeric_disjoint(op_a: str, rhs_a: Any, op_b: str, rhs_b: Any) -> bool:
    try:
        return _numeric_bounds_disjoint(op_a, float(rhs_a), op_b, float(rhs_b))
    except OverflowError:
        return False


def _is_literal_conflict(op_a: str, rhs_a: Any, op_b: str, rhs_b: Any) -> bool:
    if op_a == "EQ" and op_b == "EQ":
        return _literals_strictly_distinct(rhs_a, rhs_b)
    if (op_a, op_b) in (("EQ", "NEQ"), ("NEQ", "EQ")):
        return not _literals_strictly_distinct(rhs_a, rhs_b)
    is_num = (
        isinstance(rhs_a, (int, float))
        and not isinstance(rhs_a, bool)
        and isinstance(rhs_b, (int, float))
        and not isinstance(rhs_b, bool)
    )
    return is_num and _safe_numeric_disjoint(op_a, rhs_a, op_b, rhs_b)


def _detect_assertion_epistemic_conflict(assertion_a: str, assertion_b: str) -> str:
    """Analizza deterministicamente via AST se due asserzioni congelate sono incompatibili."""
    expr_a, expr_b = (
        _parse_single_assertion_ast(assertion_a),
        _parse_single_assertion_ast(assertion_b),
    )
    norm_a = _extract_lhs_op_rhs(expr_a) if expr_a is not None else None
    norm_b = _extract_lhs_op_rhs(expr_b) if expr_b is not None else None
    if norm_a is None or norm_b is None:
        return "UNRESOLVED_CONFLICT"
    lhs_a, op_a, is_lit_a, rhs_a = norm_a
    lhs_b, op_b, is_lit_b, rhs_b = norm_b
    if lhs_a != lhs_b:
        return "CONSISTENT_NO_CONFLICT"
    if not (is_lit_a and is_lit_b):
        has_sym_diff = (op_a, op_b) in (("EQ", "NEQ"), ("NEQ", "EQ")) and rhs_a == rhs_b
        return "HALT_EPISTEMIC_CONFLICT" if has_sym_diff else "CONSISTENT_NO_CONFLICT"
    return (
        "HALT_EPISTEMIC_CONFLICT"
        if _is_literal_conflict(op_a, rhs_a, op_b, rhs_b)
        else "CONSISTENT_NO_CONFLICT"
    )


__all__ = [
    "EXCLUDED_SCAN_DIRS",
    "_FLIP_OP_MAP",
    "_OP_MAP",
    "_collect_overlay_md_files",
    "_detect_assertion_epistemic_conflict",
    "_extract_lhs_op_rhs",
    "_is_excluded_rel_path",
    "_is_literal_conflict",
    "_literals_strictly_distinct",
    "_numeric_bounds_disjoint",
    "_parse_deleted_manifest_rels",
    "_parse_single_assertion_ast",
    "_safe_numeric_disjoint",
    "_scan_md_tree",
    "_should_include_md_entry",
    "_strip_leading_prefix",
    "_strip_root_and_staging_prefix",
    "load_staging_deleted_set_impl",
    "normalize_rel_for_root",
    "resolve_candidate_impl",
    "resolve_effective_staging",
]
