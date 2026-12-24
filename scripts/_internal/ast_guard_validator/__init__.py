"""Contratti dati Pydantic, normalizzazione AST tipi, LOC, root overlay e quality-diff per ast_guard_validator."""

from __future__ import annotations

import ast
import io
import json
import re
import tokenize
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field

from _internal.ast_guard_validator.dead_code_guard import (
    find_dead_new_code_violations,
    find_silent_fail_open_violations,
)
from _internal.ast_guard_validator.quality_diff_rules import (
    QualityDiffViolation, _NESTED_SCOPE_TYPES, check_test_file_anti_megatest,
    compute_max_nesting, find_host_coupling_violations, find_test_assert_issues, is_canonical_grid_test_path,
    is_test_suite_file,
)
from _internal.nk_common import classify_decorator_role as _metric_decorator_role
from _internal.nk_common.io import LANE_CONTAINER_DIRNAME
from _internal.nk_common.paths import strip_staging_rel_parts

MAX_SCRIPT_LOC: int = 600
WARN_INTERNAL_SCRIPT_LOC: int = 800
MAX_INTERNAL_SCRIPT_LOC: int = 1200
MAX_NEW_FUNC_CC: int = 15
MAX_NEW_FUNC_NESTING: int = 4
PROTECTED_SECURITY_ANCHORS: Set[str] = {"_handle_write_gate", "_verify_quality_baseline_ratchet"}
_PEP585_TYPE_ALIASES: Dict[str, str] = {"List": "list", "Dict": "dict", "Set": "set", "Tuple": "tuple", "FrozenSet": "frozenset", "Type": "type"}
_BRANCH_NODE_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp, ast.Assert)


class ViolationType(str, Enum):
    SYNTAX_ERROR = "SYNTAX_ERROR"
    SIGNATURE_MUTATION = "SIGNATURE_MUTATION"
    UNAUTHORIZED_DELETION = "UNAUTHORIZED_DELETION"
    UNDEFINED_NAME = "UNDEFINED_NAME"
    MALFORMED_IMPORT = "MALFORMED_IMPORT"
    TYPE_MISMATCH = "TYPE_MISMATCH"
    SAST_VIOLATION = "SAST_VIOLATION"


class GuardViolation(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)
    violation_type: ViolationType = Field(description="Categoria della violazione AST")
    symbol_name: Optional[str] = Field(default=None, description="Nome del simbolo coinvolto")
    line_number: Optional[int] = Field(default=None, description="Numero di riga (1-indexed)")
    column: Optional[int] = Field(default=None, description="Offset di colonna (0-indexed)")
    message: str = Field(description="Diagnosi esplicativa dell'errore")
    diff_context: Optional[str] = Field(default=None, description="Frammento diff o contesto della riga")
    severity: str = Field(default="CRITICAL", description="Livello di gravita della violazione")


class FunctionSignatureSnapshot(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)
    name: str = Field(description="Nome della funzione o del metodo")
    is_async: bool = Field(description="Indica se la funzione e asincrona")
    posonly_args: List[str] = Field(default_factory=list, description="Argomenti solo posizionali")
    pos_args: List[str] = Field(default_factory=list, description="Argomenti posizionali standard")
    vararg: Optional[str] = Field(default=None, description="Nome *args se presente")
    kwonly_args: List[str] = Field(default_factory=list, description="Argomenti solo keyword")
    kwarg: Optional[str] = Field(default=None, description="Nome **kwargs se presente")
    defaults_count: int = Field(default=0, description="Numero di valori di default posizionali")
    kw_defaults_count: int = Field(default=0, description="Numero di valori di default keyword non-None")
    kwonly_with_defaults: List[str] = Field(default_factory=list, description="Argomenti keyword-only dotati di valore di default")
    annotations: Dict[str, str] = Field(default_factory=dict, description="Mappa argomento -> stringa annotazione")
    return_annotation: Optional[str] = Field(default=None, description="Stringa annotazione tipo di ritorno")
    parent_class: Optional[str] = Field(default=None, description="Nome della classe contenitore")


class ValidationReport(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)
    is_valid: bool = Field(description="True se non ci sono violazioni critiche")
    pre_symbol_count: int = Field(description="Totale simboli nell'AST pre-modifica")
    post_symbol_count: int = Field(description="Totale simboli nell'AST post-modifica")
    violations: List[GuardViolation] = Field(default_factory=list, description="Lista delle violazioni rilevate")
    metrics: Dict[str, Any] = Field(default_factory=dict, description="Metriche dettagliate di validazione")


class QualityDiffReport(BaseModel):
    """Rapporto aggregato delle verifiche qualitative differenziali su uno o piu file."""

    model_config = ConfigDict(strict=True, frozen=True)
    passed: bool = Field(description="True se non vi sono violazioni HIGH o MEDIUM")
    files_checked: int = Field(description="Numero di file valutati")
    violations: List[QualityDiffViolation] = Field(default_factory=list)
    delta_cc_by_file: Dict[str, int] = Field(default_factory=dict)
    high_count: int = Field(default=0)
    medium_count: int = Field(default=0)
    low_count: int = Field(default=0)


def _normalize_subscript_type_node(node: ast.Subscript) -> str:
    """Normalizza un nodo Subscript di annotazione di tipo (Optional, Union, Generics)."""
    base_str = _normalize_type_ast_node(node.value)
    if base_str == "Optional":
        return _format_canonical_union(_collect_union_parts(node.slice) + ["None"])
    if base_str == "Union":
        elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        return _format_canonical_union([p for elt in elts for p in _collect_union_parts(elt)])
    inner = ", ".join(_normalize_type_ast_node(e) for e in node.slice.elts) if isinstance(node.slice, ast.Tuple) else _normalize_type_ast_node(node.slice)
    return f"{base_str}[{inner}]"


def _normalize_type_ast_node(node: ast.AST) -> str:
    """Normalizza ricorsivamente un nodo AST di annotazione di tipo."""
    if isinstance(node, ast.Constant):
        if node.value is None:
            return "None"
        if isinstance(node.value, str):
            try:
                return _normalize_type_ast_node(ast.parse(node.value, mode="eval").body)
            except Exception:
                return repr(node.value)
        return repr(node.value)
    if isinstance(node, ast.Name):
        return "None" if node.id == "NoneType" else _PEP585_TYPE_ALIASES.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id in ("typing", "typing_extensions", "builtins"):
            return _PEP585_TYPE_ALIASES.get(node.attr, node.attr)
        return f"{_normalize_type_ast_node(node.value)}.{node.attr}"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _format_canonical_union(_collect_union_parts(node.left) + _collect_union_parts(node.right))
    return _normalize_subscript_type_node(node) if isinstance(node, ast.Subscript) else ast.unparse(node)


def _collect_union_parts(node: ast.AST) -> List[str]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _collect_union_parts(node.left) + _collect_union_parts(node.right)
    if isinstance(node, ast.Subscript):
        base_str = _normalize_type_ast_node(node.value)
        if base_str == "Optional":
            return _collect_union_parts(node.slice) + ["None"]
        if base_str == "Union":
            elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            return [p for elt in elts for p in _collect_union_parts(elt)]
    return [_normalize_type_ast_node(node)]


def _format_canonical_union(parts: List[str]) -> str:
    has_none, non_none = False, []
    for p in parts:
        if p == "None":
            has_none = True
        elif p not in non_none:
            non_none.append(p)
    non_none.sort()
    if has_none:
        non_none.append("None")
    return " | ".join(non_none) if non_none else "None"


def _normalize_type_annotation(ann: Optional[str]) -> Optional[str]:
    """Normalizza annotazioni equivalenti (Optional[T] <-> T | None <-> Union[T, None])."""
    if ann is None or not (raw := ann.strip()):
        return ann if ann is None else ""
    try:
        return _normalize_type_ast_node(ast.parse(raw, mode="eval").body)
    except Exception:
        return raw


def _strip_staging_prefix_parts(low_parts: List[str]) -> List[str]:
    """Rimuove eventuale prefisso '.staging/lanes/<lane>/' o '.staging/' dai segmenti."""
    if ".staging" not in low_parts:
        return low_parts
    tail_low = low_parts[low_parts.index(".staging") + 1 :]
    return tail_low[2:] if (len(tail_low) >= 2 and tail_low[0] == "lanes") else tail_low


def is_production_script_path(target_file: str) -> bool:
    """True SOLO per file .py sotto scripts/ senza /tests/ dopo scripts/ (strip .staging)."""
    norm = str(target_file or "").strip().replace("\\", "/")
    if not norm or (norm.startswith("<") and norm.endswith(">")):
        return False
    low_parts = _strip_staging_prefix_parts([p.lower() for p in norm.split("/") if p and p != "."])
    if not low_parts or not low_parts[-1].endswith(".py") or "scripts" not in low_parts:
        return False
    scr_idx = len(low_parts) - 1 - low_parts[::-1].index("scripts")
    after = low_parts[scr_idx + 1 :]
    return bool(after) and "tests" not in after


def _is_internal_script_path(target_file: str) -> bool:
    norm = str(target_file or "").strip().replace("\\", "/")
    low_parts = _strip_staging_prefix_parts([p.lower() for p in norm.split("/") if p and p != "."])
    if "scripts" not in low_parts:
        return False
    scr_idx = len(low_parts) - 1 - low_parts[::-1].index("scripts")
    return "_internal" in low_parts[scr_idx + 1 :]


def _load_json(roots: Sequence[Path], rel: str) -> Optional[Dict[str, Any]]:
    for root in roots:
        if (cand := root / rel).is_file():
            try:
                data = json.loads(cand.read_text(encoding="utf-8-sig"))
                return data if isinstance(data, dict) else None
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                return None
    return None

def _shape_roots(target_file: str, repo_root: Optional[Path]) -> List[Path]:
    if repo_root is not None:
        return [Path(repo_root)]
    res = _resolve_target_path(target_file)
    for anc in (res.parent, *res.parent.parents):
        if anc.name.lower() == "scripts":
            base = Path(__file__).resolve().parents[2] if (not Path(target_file).is_absolute() and not anc.is_dir()) else anc
            hub = _staging_hub_from_scripts_anc(base)
            return [base.parent, hub] if hub is not None else [base.parent]
    return [Path.cwd()]

def _pos_int(raw: Any) -> Optional[int]:
    val = raw.get("value") if isinstance(raw, dict) else raw
    return val if isinstance(val, int) and not isinstance(val, bool) and val > 0 else None

def _parse_decl_cfg(prof: Any) -> Optional[Tuple[int, int, bool]]:
    de = prof.get("declarative_exemption") if isinstance(prof, dict) else None
    if not isinstance(de, dict) or (dmax := _pos_int(de.get("max_formatted_lines"))) is None:
        return None
    zio_raw = de.get("zero_io", True)
    return (dmax, _pos_int(de.get("max_cc")) or 3, bool(zio_raw.get("value", True) if isinstance(zio_raw, dict) else zio_raw))

def _load_shape_limits(target_file: str, repo_root: Optional[Path]) -> Tuple[Optional[int], int, Optional[Tuple[int, int, bool]]]:
    roots = _shape_roots(target_file, repo_root)
    profs = (_load_json(roots, "nk_genome/configs/code_shape_policy.json") or {}).get("profiles")
    prof = profs.get("control-plane") if isinstance(profs, dict) else None
    pmax, decl = (_pos_int(prof.get("max_formatted_lines")) if isinstance(prof, dict) else None), _parse_decl_cfg(prof)
    fmap = (_load_json(roots, "nk_tracking/arch_baseline.json") or {}).get("files")
    if not isinstance(fmap, dict):
        return pmax, 0, decl
    low = _strip_staging_prefix_parts([p.lower() for p in target_file.replace("\\", "/").split("/") if p and p != "."])
    low_map = {str(k).replace("\\", "/").lstrip("./").lower(): v for k, v in fmap.items()}
    ent = low_map.get("/".join(low[len(low) - 1 - low[::-1].index("scripts") :]))
    return pmax, (_pos_int(ent.get("lines", ent.get("loc"))) or 0) if isinstance(ent, dict) else 0, decl

def _maybe_decl_limit(code: str, loc: int, lim: int, pmax: Optional[int], decl: Optional[Tuple[int, int, bool]]) -> int:
    if pmax is None or loc <= lim or decl is None or decl[0] <= lim:
        return lim
    try:
        from _internal.nk_common.code_shape import is_ast_declarative
        return decl[0] if is_ast_declarative(ast.parse(code), max_cc=decl[1], zero_io=decl[2]) else lim
    except (ImportError, SyntaxError):
        return lim

def check_script_max_loc(code: str, target_file: str, max_loc: Optional[int] = None, *, repo_root: Optional[Path] = None) -> List[QualityDiffViolation]:
    """Emette QD-INTERNAL-MAX-LOC da code_shape_policy.json e arch_baseline.json con fallback."""
    if not is_production_script_path(target_file):
        return []
    loc = len(code.splitlines())
    pmax, blines, decl = (None, 0, None) if max_loc is not None else _load_shape_limits(target_file, repo_root)
    if max_loc is not None:
        lim, sev, lbl = int(max_loc), "HIGH", "Production"
    elif pmax is None and _is_internal_script_path(target_file):
        blim = max(MAX_INTERNAL_SCRIPT_LOC, blines)
        lim, sev, lbl = ((blim, "HIGH", "Internal") if loc > blim else (WARN_INTERNAL_SCRIPT_LOC, "LOW", "Internal"))
    else:
        lim, sev, lbl = _maybe_decl_limit(code, loc, max(pmax or MAX_SCRIPT_LOC, blines), pmax, decl), "HIGH", "Production"
    if loc <= lim:
        return []
    return [QualityDiffViolation(rule_id="QD-INTERNAL-MAX-LOC", file_path=target_file, line_number=lim + 1, severity=sev, message=f"{lbl} script '{target_file}' has {loc} LOC (> {lim} limit).")]


def _collect_structural_loc_violations(py_items: Sequence[Tuple[Any, str, str]]) -> List[QualityDiffViolation]:
    """Applica QD-INTERNAL-MAX-LOC in modo incondizionato sui file Python scansionati."""
    return [v for py_file, _pre, code in py_items for v in check_script_max_loc(code, py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file))]


def collect_test_audit_violations(py_items: Sequence[Tuple[Any, str, str]], *, external_app: bool = False) -> List[QualityDiffViolation]:
    """Esegue audit Anti-Goodhart/Anti-Megatest incondizionato su tutti i file tests/**/test_*.py."""
    from _internal.ast_guard_validator.validator import parse_ast_cached

    out: List[QualityDiffViolation] = []
    for py_file, _pre, code in py_items:
        rel = py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file)
        if not is_test_suite_file(rel):
            continue
        tree, err = parse_ast_cached(code, filename=rel)
        if err is not None or tree is None:
            out.append(_syntax_error_violation(rel, err, "SyntaxError"))
            continue
        out.extend(check_test_file_anti_megatest(tree, code, rel, external_app=external_app))
    return out


def _resolve_target_path(target_file: str) -> Path:
    """Risolve un percorso file rispetto a cwd gestendo errori OSError su path sintetici."""
    raw_path = Path(target_file)
    base = raw_path if raw_path.is_absolute() else (Path.cwd() / raw_path)
    try:
        return base.resolve()
    except OSError:
        return base


def _staging_hub_from_scripts_anc(anc: Path) -> Optional[Path]:
    """Restituisce hub_root se anc e .staging/scripts oppure .staging/lanes/<id>/scripts."""
    if anc.parent.name == ".staging":
        return anc.parent.parent
    if anc.parent.parent.name == LANE_CONTAINER_DIRNAME and anc.parent.parent.parent.name == ".staging":
        return anc.parent.parent.parent.parent
    return None


def _collect_roots_from_staging_dir(anc: Path, resolved: Path) -> List[Path]:
    """Raccoglie le root scripts/ dalla directory .staging/ o dalla sua lane."""
    idx, _rel, lane = strip_staging_rel_parts(resolved.parts)
    stg_scripts = (anc / LANE_CONTAINER_DIRNAME / lane / "scripts") if (idx >= 0 and lane) else (anc / "scripts")
    return [p for p in (stg_scripts, anc.parent / "scripts") if p.is_dir()]


def _resolve_prod_from_staging_dir(anc: Path, resolved: Path) -> Tuple[List[Path], Optional[Path]]:
    """Restituisce (prod_roots, pre_cur) per file dentro .staging/ o lane."""
    prod_scripts = anc.parent / "scripts"
    roots = [prod_scripts] if prod_scripts.is_dir() else []
    _idx, rel_parts, _lane = strip_staging_rel_parts(resolved.parent.parts)
    cand_dir = anc.parent.joinpath(*rel_parts) if rel_parts else None
    return roots, (cand_dir if (cand_dir is not None and cand_dir.is_dir()) else None)


def _resolve_local_import_roots(target_file: str) -> Tuple[List[Path], Optional[Path]]:
    """Determina le directory scripts overlay (staging/lane > prod) e la directory target."""
    if not target_file or target_file.startswith("<"):
        return [], None
    resolved, roots = _resolve_target_path(target_file), []
    for anc in (resolved.parent, *resolved.parent.parents):
        if anc.name == "scripts":
            if (hub_from_stg := _staging_hub_from_scripts_anc(anc)) is not None:
                roots.append(anc)
                if (prod_scripts := hub_from_stg / "scripts").is_dir() and prod_scripts != anc:
                    roots.append(prod_scripts)
            else:
                if (stg_scripts := anc.parent / ".staging" / "scripts").is_dir() and stg_scripts != anc:
                    roots.append(stg_scripts)
                roots.append(anc)
            break
        if anc.name == ".staging":
            roots.extend(_collect_roots_from_staging_dir(anc, resolved))
            break
    return roots, (resolved.parent if resolved.parent.is_dir() else None)


def _resolve_prod_import_roots(target_file: str) -> Tuple[List[Path], Optional[Path]]:
    """Determina esclusivamente le directory scripts di produzione per pre_collector (H4*)."""
    if not target_file or target_file.startswith("<"):
        return [], None
    resolved = _resolve_target_path(target_file)
    for anc in (resolved.parent, *resolved.parent.parents):
        if anc.name == "scripts":
            if (hub_from_stg := _staging_hub_from_scripts_anc(anc)) is not None:
                prod_scripts = hub_from_stg / "scripts"
                if not prod_scripts.is_dir():
                    return [], None
                cand_dir = prod_scripts / resolved.parent.relative_to(anc)
                return [prod_scripts], (cand_dir if cand_dir.is_dir() else prod_scripts)
            return [anc], (resolved.parent if resolved.parent.is_dir() else None)
        if anc.name == ".staging":
            return _resolve_prod_from_staging_dir(anc, resolved)
    return [], (resolved.parent if resolved.parent.is_dir() else None)


def _is_type_checking_guard(test_node: ast.AST) -> bool:
    return (isinstance(test_node, ast.Name) and test_node.id == "TYPE_CHECKING") or (isinstance(test_node, ast.Attribute) and test_node.attr == "TYPE_CHECKING")


def _is_negated_type_checking_guard(test_node: ast.AST) -> bool:
    return isinstance(test_node, ast.UnaryOp) and isinstance(test_node.op, ast.Not) and _is_type_checking_guard(test_node.operand)


def _iter_compound_children(stmt: ast.AST) -> List[ast.AST]:
    """Estrae i figli eseguibili a runtime di statement composti escludendo TYPE_CHECKING."""
    if isinstance(stmt, ast.If):
        if _is_type_checking_guard(stmt.test):
            return list(stmt.orelse)
        if _is_negated_type_checking_guard(stmt.test):
            return list(stmt.body)
    children: List[ast.AST] = []
    for attr in ("body", "orelse", "handlers", "finalbody"):
        if isinstance((sub := getattr(stmt, attr, None)), list):
            for child in sub:
                children.extend(child.body) if isinstance(child, ast.ExceptHandler) else children.append(child)
    return children


def _iter_top_level_import_from(tree: ast.AST) -> List[ast.ImportFrom]:
    """Estrae i nodi ast.ImportFrom eseguiti al livello top-level escludendo TYPE_CHECKING."""
    collected: List[ast.ImportFrom] = []
    stack: List[ast.AST] = list(getattr(tree, "body", []))
    while stack:
        stmt = stack.pop(0)
        if isinstance(stmt, ast.ImportFrom):
            collected.append(stmt)
        elif isinstance(stmt, (ast.If, ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor)):
            stack.extend(_iter_compound_children(stmt))
    return collected


def _is_broad_exception_type(exc_type: Optional[ast.expr]) -> bool:
    if exc_type is None or (isinstance(exc_type, ast.Name) and exc_type.id in ("Exception", "BaseException")):
        return True
    return isinstance(exc_type, ast.Tuple) and any(_is_broad_exception_type(elt) for elt in exc_type.elts)


def _is_noop_body(stmts: Sequence[ast.stmt]) -> bool:
    for st in stmts:
        if isinstance(st, ast.Pass) or (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and (st.value.value is Ellipsis or isinstance(st.value.value, str))):
            continue
        return False
    return True


def find_silent_except_handlers(fn_node: ast.AST) -> List[int]:
    """Individua i numeri di riga di handler except silenziosi dentro la funzione."""
    lines, stack = [], list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, ast.ExceptHandler) and _is_broad_exception_type(node.type) and _is_noop_body(node.body):
            lines.append(getattr(node, "lineno", 1))
        stack.extend(ast.iter_child_nodes(node))
    return sorted(lines)


def _is_wildcard_match_case(node: ast.AST) -> bool:
    if getattr(node, "guard", None) is not None:
        return False
    pat = getattr(node, "pattern", None)
    return type(pat).__name__ == "MatchAs" and getattr(pat, "pattern", None) is None and getattr(pat, "name", None) is None


def compute_cyclomatic_complexity(fn_node: ast.AST) -> int:
    """Calcola la complessita ciclomatica pure-AST escludendo funzioni/classi annidate."""
    cc, stack = 1, list(getattr(fn_node, "body", []))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_TYPES):
            continue
        if isinstance(node, _BRANCH_NODE_TYPES) or (type(node).__name__ == "match_case" and not _is_wildcard_match_case(node)):
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
        stack.extend(ast.iter_child_nodes(node))
    return cc


def _resolve_metric_qname(stmt: ast.FunctionDef | ast.AsyncFunctionDef, prefix: str, existing: Dict[str, Dict[str, Any]]) -> str:
    base_qname, role = (f"{prefix}.{stmt.name}" if prefix else stmt.name), _metric_decorator_role(stmt)
    qname = f"{base_qname}[{role}]" if role in ("setter", "deleter") else base_qname
    if qname in existing:
        qname = f"{base_qname}[{role}]" if (role and f"{base_qname}[{role}]" not in existing) else f"{qname}@{stmt.lineno}"
    return qname


def extract_function_metrics(tree: ast.AST, is_test_file: bool = False) -> Dict[str, Dict[str, Any]]:
    """Estrae metriche qualitative pure-AST indicizzate per nome qualificato di funzione."""
    metrics: Dict[str, Dict[str, Any]] = {}

    def _visit_block(stmts: Sequence[ast.stmt], prefix: str) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                _visit_block(stmt.body, f"{prefix}.{stmt.name}" if prefix else stmt.name)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qname = _resolve_metric_qname(stmt, prefix, metrics)
                metrics[qname] = {
                    "cc": compute_cyclomatic_complexity(stmt), "nesting": compute_max_nesting(stmt),
                    "silent_except_lines": find_silent_except_handlers(stmt), "test_assert_issues": find_test_assert_issues(stmt, is_test_file),
                    "lineno": stmt.lineno, "body_dump": ast.dump(stmt, include_attributes=False),
                }
                _visit_block(stmt.body, qname)

    _visit_block(getattr(tree, "body", ()), "")
    return metrics


def _is_test_path(target_file: str) -> bool:
    parts = [p for p in str(target_file or "").replace("\\", "/").lower().split("/") if p]
    base = parts[-1] if parts else ""
    return base.startswith("test_") or base.endswith("_test.py") or "tests" in parts


def _collect_new_silent_except_violations(qname: str, pre_lines: Sequence[int], post_lines: Sequence[int], target_file: str) -> List[QualityDiffViolation]:
    if (new_count := len(post_lines) - len(pre_lines)) <= 0:
        return []
    pre_set = set(pre_lines)
    unseen = [ln for ln in post_lines if ln not in pre_set]
    reported = unseen[:new_count] if len(unseen) >= new_count else list(post_lines[-new_count:])
    return [QualityDiffViolation(rule_id="QD-SILENT-EXCEPT", file_path=target_file, symbol_name=qname, line_number=ln, severity="HIGH", message=f"New silent broad except handler introduced in '{qname}'.") for ln in reported]


def _append_cc_and_nest_regressions(qname: str, pre_m: Dict[str, Any], post_m: Dict[str, Any], target_file: str, out: List[QualityDiffViolation]) -> None:
    ln = int(post_m["lineno"])
    pre_cc, post_cc, pre_nest, post_nest = int(pre_m["cc"]), int(post_m["cc"]), int(pre_m["nesting"]), int(post_m["nesting"])
    exempt_cc = post_cc <= 10 and (post_cc - pre_cc) <= 2 and post_nest <= max(pre_nest, 2)
    if post_cc > pre_cc and not exempt_cc:
        out.append(QualityDiffViolation(rule_id="QD-CC-REGRESSION", file_path=target_file, symbol_name=qname, line_number=ln, severity="MEDIUM", message=f"Cyclomatic complexity regressed in '{qname}' ({pre_cc} -> {post_cc})."))
    if post_nest > pre_nest and not (pre_nest == 0 and post_nest == 1 and post_cc <= 10):
        out.append(QualityDiffViolation(rule_id="QD-NESTING-REGRESSION", file_path=target_file, symbol_name=qname, line_number=ln, severity="MEDIUM", message=f"Max nesting regressed in '{qname}' ({pre_nest} -> {post_nest})."))


def _check_modified_function(qname: str, pre_m: Dict[str, Any], post_m: Dict[str, Any], target_file: str, *, skip_prod_cc: bool = False) -> List[QualityDiffViolation]:
    if pre_m["body_dump"] == post_m["body_dump"]:
        return []
    out: List[QualityDiffViolation] = []
    if not skip_prod_cc:
        _append_cc_and_nest_regressions(qname, pre_m, post_m, target_file, out)
    out.extend(_collect_new_silent_except_violations(qname, pre_m["silent_except_lines"], post_m["silent_except_lines"], target_file))
    pre_taut, post_taut = len(pre_m["test_assert_issues"]), post_m["test_assert_issues"]
    if len(post_taut) > pre_taut:
        out.extend(QualityDiffViolation(rule_id=rid, file_path=target_file, symbol_name=qname, line_number=ln, severity="HIGH", message=msg) for rid, ln, msg in post_taut[pre_taut:])
    return out


def _check_added_function(qname: str, post_m: Dict[str, Any], target_file: str, *, skip_prod_cc: bool = False) -> List[QualityDiffViolation]:
    out: List[QualityDiffViolation] = []
    ln = int(post_m["lineno"])
    if not skip_prod_cc and post_m["cc"] > MAX_NEW_FUNC_CC:
        out.append(QualityDiffViolation(rule_id="QD-CC-LIMIT", file_path=target_file, symbol_name=qname, line_number=ln, severity="MEDIUM", message=f"New function '{qname}' exceeds CC limit ({post_m['cc']} > {MAX_NEW_FUNC_CC})."))
    if not skip_prod_cc and post_m["nesting"] > MAX_NEW_FUNC_NESTING:
        out.append(QualityDiffViolation(rule_id="QD-NESTING-LIMIT", file_path=target_file, symbol_name=qname, line_number=ln, severity="MEDIUM", message=f"New function '{qname}' exceeds nesting limit ({post_m['nesting']} > {MAX_NEW_FUNC_NESTING})."))
    out.extend(QualityDiffViolation(rule_id="QD-SILENT-EXCEPT", file_path=target_file, symbol_name=qname, line_number=exc_ln, severity="HIGH", message=f"Silent broad except handler in added function '{qname}'.") for exc_ln in post_m["silent_except_lines"])
    out.extend(QualityDiffViolation(rule_id=rid, file_path=target_file, symbol_name=qname, line_number=issue_ln, severity="HIGH", message=msg) for rid, issue_ln, msg in post_m["test_assert_issues"])
    return out


def _syntax_error_violation(target_file: str, syn_err: Optional[SyntaxError], label: str) -> QualityDiffViolation:
    return QualityDiffViolation(rule_id="QD-SYNTAX-ERROR", file_path=target_file, symbol_name=None, line_number=getattr(syn_err, "lineno", None), severity="HIGH", message=f"{label} in '{target_file}': {getattr(syn_err, 'msg', str(syn_err or 'invalid syntax'))}")


def _parse_diff_trees_or_error(pre_code: str, post_code: str, target_file: str) -> Tuple[Optional[Tuple[ast.AST, ast.AST]], List[QualityDiffViolation]]:
    from _internal.ast_guard_validator.validator import parse_ast_cached

    post_tree, post_err = parse_ast_cached(post_code, filename=target_file)
    if post_err is not None or post_tree is None:
        return None, [_syntax_error_violation(target_file, post_err, "SyntaxError")]
    if pre_code:
        pre_tree, pre_err = parse_ast_cached(pre_code, filename=target_file)
        if pre_err is not None or pre_tree is None:
            return None, [_syntax_error_violation(target_file, pre_err, "Baseline SyntaxError")]
    else:
        pre_tree = ast.Module(body=[], type_ignores=[])
    return (pre_tree, post_tree), []


def _parse_delta_trees(pre_code: str, post_code: str) -> Optional[Tuple[ast.AST, ast.AST]]:
    from _internal.ast_guard_validator.validator import parse_ast_cached

    pre_tree, pre_err = parse_ast_cached(pre_code, filename="<pre>")
    post_tree, post_err = parse_ast_cached(post_code, filename="<post>")
    return None if (pre_err is not None or post_err is not None or pre_tree is None or post_tree is None) else (pre_tree, post_tree)


_CTRL_ONE_LINE_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.ExceptHandler)


def _is_exempt_dup_def(node: ast.AST) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    for dec in node.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "overload":
            return True
        if isinstance(dec, ast.Attribute) and dec.attr in ("overload", "setter", "deleter"):
            return True
    return False


def _collect_scope_dup_defs(stmts: Sequence[ast.stmt], target_file: str, cls_prefix: str, out: List[QualityDiffViolation]) -> None:
    seen: Dict[str, int] = {}
    for st in stmts:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not _is_exempt_dup_def(st):
                qual = f"{cls_prefix}{st.name}"
                if st.name in seen:
                    out.append(QualityDiffViolation(
                        rule_id="AST-DUP-DEF", file_path=target_file, symbol_name=qual, line_number=int(st.lineno),
                        severity="HIGH", message=f"Duplicate definition '{qual}' shadows earlier definition at line {seen[st.name]}.",
                    ))
                else:
                    seen[st.name] = int(st.lineno)
            if isinstance(st, ast.ClassDef):
                _collect_scope_dup_defs(st.body, target_file, f"{cls_prefix}{st.name}.", out)


def check_duplicate_defs(code: str, target_file: str = "<target>", tree: Optional[ast.AST] = None) -> List[QualityDiffViolation]:
    """Rileva AST-DUP-DEF per definizioni duplicate nello stesso scope modulo o classe."""
    from _internal.ast_guard_validator.validator import parse_ast_cached

    if not code.strip() and tree is None:
        return []
    parsed = tree
    if parsed is None:
        parsed, syn_err = parse_ast_cached(code, filename=target_file)
        if syn_err is not None or parsed is None:
            return [QualityDiffViolation(
                rule_id="AST-DUP-DEF", file_path=target_file, line_number=int(getattr(syn_err, "lineno", 1) or 1),
                severity="HIGH", message=f"SyntaxError prevents duplicate-definition check: {getattr(syn_err, 'msg', syn_err)}.",
            )]
    out: List[QualityDiffViolation] = []
    _collect_scope_dup_defs(getattr(parsed, "body", ()), target_file, "", out)
    return out


def check_indent_golfing(code: str, target_file: str = "<target>") -> List[QualityDiffViolation]:
    """Segnala QD-INDENT-GOLFING per tab, indentazione non x4, suite control-flow su 1 riga o ';'."""
    if not code.strip():
        return []
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(code).readline))
    except (tokenize.TokenError, IndentationError) as exc:
        return [QualityDiffViolation(
            rule_id="QD-INDENT-GOLFING", file_path=target_file, line_number=int(getattr(exc, "lineno", 1) or 1),
            severity="MEDIUM", message=f"Indentation/token error prevents golfing audit: {exc}",
        )]
    viols: List[QualityDiffViolation] = []
    seen: Set[Tuple[int, str]] = set()
    _skip = {tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.ENDMARKER, tokenize.DEDENT}
    for idx, tok in enumerate(toks):
        ln = tok.start[0]
        if tok.type == tokenize.INDENT:
            if "\t" in tok.string and (ln, "tab") not in seen:
                seen.add((ln, "tab"))
                viols.append(QualityDiffViolation(rule_id="QD-INDENT-GOLFING", file_path=target_file, line_number=ln, severity="MEDIUM", message="Tab indentation is forbidden (use 4 spaces)."))
            width = len(tok.string.replace("\t", "    "))
            if width % 4 != 0 and (ln, "indent") not in seen:
                seen.add((ln, "indent"))
                viols.append(QualityDiffViolation(rule_id="QD-INDENT-GOLFING", file_path=target_file, line_number=ln, severity="MEDIUM", message=f"Non-PEP8 indentation ({width} spaces, must be multiple of 4)."))
        elif tok.type == tokenize.OP and tok.string == ";":
            for nxt in toks[idx + 1 :]:
                if nxt.start[0] != ln or nxt.type in (tokenize.NEWLINE, tokenize.NL, tokenize.ENDMARKER):
                    break
                if nxt.type not in _skip and (ln, "semi") not in seen:
                    seen.add((ln, "semi"))
                    viols.append(QualityDiffViolation(rule_id="QD-INDENT-GOLFING", file_path=target_file, line_number=ln, severity="MEDIUM", message="Multiple statements packed with ';' on a single line."))
                    break
    from _internal.ast_guard_validator.validator import parse_ast_cached
    tree, _syn = parse_ast_cached(code, filename=target_file)
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, _CTRL_ONE_LINE_TYPES) and (sub := getattr(node, "body", None)):
                if getattr(sub[0], "lineno", 0) == getattr(node, "lineno", -1) and (int(node.lineno), "suite") not in seen:
                    seen.add((int(node.lineno), "suite"))
                    viols.append(QualityDiffViolation(rule_id="QD-INDENT-GOLFING", file_path=target_file, line_number=int(node.lineno), severity="MEDIUM", message=f"Single-line compound suite ({type(node).__name__}) is forbidden."))
    return viols


def check_python_quality_diff(
    pre_code: str, post_code: str, target_file: str = "<target>", *, external_app: bool = False,
) -> List[QualityDiffViolation]:
    """Confronta le metriche AST pre/post applicando Anti-Megatest sui test canonici Grid-7 e QD-HOST-COUPLING."""
    if pre_code == post_code or (res := _parse_diff_trees_or_error(pre_code, post_code, target_file))[0] is None:
        return [] if pre_code == post_code else res[1]
    pre_tree, post_tree = res[0]
    is_test = _is_test_path(target_file)
    is_suite_file = is_test and is_test_suite_file(target_file)
    pre_funcs, post_funcs = extract_function_metrics(pre_tree, is_test_file=is_test), extract_function_metrics(post_tree, is_test_file=is_test)
    violations: List[QualityDiffViolation] = []
    for qname, post_m in post_funcs.items():
        violations.extend(_check_modified_function(qname, pre_funcs[qname], post_m, target_file, skip_prod_cc=is_suite_file) if qname in pre_funcs else _check_added_function(qname, post_m, target_file, skip_prod_cc=is_suite_file))
    if is_suite_file:
        violations.extend(check_test_file_anti_megatest(post_tree, post_code, target_file, exemptions=("tests/test_g6_integration.py::test_skill_evals_golden_set_and_contracts",), external_app=external_app))
    violations.extend(find_host_coupling_violations(pre_code, post_code, target_file, pre_tree=pre_tree, post_tree=post_tree))
    violations.extend(check_script_max_loc(post_code, target_file))
    violations.extend(check_indent_golfing(post_code, target_file))
    violations.extend(check_duplicate_defs(post_code, target_file, tree=post_tree))
    return violations


def compute_file_delta_cc(pre_code: str, post_code: str) -> int:
    """Restituisce la somma netta delta_cc sulle funzioni modificate rispetto al baseline."""
    if pre_code == post_code or not pre_code or (trees := _parse_delta_trees(pre_code, post_code)) is None:
        return 0
    pre_funcs, post_funcs = extract_function_metrics(trees[0]), extract_function_metrics(trees[1])
    return sum(int(m["cc"]) - int(pre_funcs[q]["cc"]) for q, m in post_funcs.items() if q in pre_funcs and pre_funcs[q]["body_dump"] != m["body_dump"])


def _compile_segment_glob(norm_pat: str) -> re.Pattern[str]:
    parts, i, n = ["^"], 0, len(norm_pat)
    while i < n:
        if norm_pat.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif norm_pat.startswith("**", i):
            parts.append(".*")
            i += 2
        elif norm_pat[i] in ("*", "?"):
            parts.append("[^/]*" if norm_pat[i] == "*" else "[^/]")
            i += 1
        else:
            parts.append(re.escape(norm_pat[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _strip_rel_prefix(raw: str) -> str:
    clean = raw.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


def _single_pattern_matches(norm_rel: str, pat: str) -> bool:
    if not (norm_pat := _strip_rel_prefix(pat)):
        return False
    if norm_pat.endswith("/"):
        return bool(_compile_segment_glob(norm_pat + "**").match(norm_rel)) if ("*" in norm_pat or "?" in norm_pat) else norm_rel.startswith(norm_pat)
    return True if norm_rel == norm_pat else bool(_compile_segment_glob(norm_pat).match(norm_rel))


def _matches_allowed_pattern(rel_posix: str, patterns: Sequence[str]) -> bool:
    norm_rel = _strip_rel_prefix(rel_posix)
    return any(_single_pattern_matches(norm_rel, pat) for pat in patterns)


def _resolve_rel_staged_posix(fpath: Path, base: Path) -> Optional[str]:
    try:
        return fpath.resolve().relative_to(base).as_posix()
    except (ValueError, OSError):
        return None


def check_allowed_files(staged_files: Sequence[Path], stage_dir: Path, allowed_patterns: Sequence[str]) -> List[QualityDiffViolation]:
    """Segnala i file in staging fuori dal perimetro --allowed-files o fuori stage_dir."""
    if not (clean_patterns := [p.strip() for p in allowed_patterns if p.strip()]):
        return []
    violations, base = [], stage_dir.resolve()
    for fpath in staged_files:
        if fpath.name == ".gitkeep" or "__pycache__" in fpath.parts:
            continue
        if (rel_posix := _resolve_rel_staged_posix(fpath, base)) is None:
            violations.append(QualityDiffViolation(rule_id="QD-SCOPE-CREEP", file_path=fpath.as_posix(), severity="HIGH", message=f"Staged file '{fpath.as_posix()}' escapes stage directory '{base.as_posix()}'."))
        elif not _matches_allowed_pattern(rel_posix, clean_patterns):
            violations.append(QualityDiffViolation(rule_id="QD-SCOPE-CREEP", file_path=rel_posix, severity="HIGH", message=f"Staged file '{rel_posix}' is outside --allowed-files perimeter."))
    return violations


def __getattr__(name: str) -> Any:
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
