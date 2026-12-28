"""Contratti dati Pydantic, normalizzazione AST tipi, LOC, root overlay e quality-diff per
ast_guard_validator.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field

from _internal.ast_guard_validator.code_shape_adapter import (
    _load_json,
    _load_shape_limits,
    _maybe_decl_limit,
    _parse_decl_cfg,
    _pos_int,
    _shape_roots,
    classify_loc_target,
    load_shape_limits,
    maybe_decl_limit,
)
from _internal.ast_guard_validator.dead_code_guard import (
    find_dead_new_code_violations,
    find_silent_fail_open_violations,
)
from _internal.ast_guard_validator.quality_diff_metrics import (  # noqa: F401
    MAX_NEW_FUNC_CC,
    MAX_NEW_FUNC_NESTING,
    _BRANCH_NODE_TYPES,
    _append_cc_and_nest_regressions,
    _check_added_function,
    _check_modified_function,
    _collect_new_silent_except_violations,
    _compile_segment_glob,
    _is_broad_exception_type,
    _is_negated_type_checking_guard,
    _is_noop_body,
    _is_test_path,
    _is_type_checking_guard,
    _is_wildcard_match_case,
    _iter_compound_children,
    _iter_top_level_import_from,
    _matches_allowed_pattern,
    _parse_delta_trees,
    _parse_diff_trees_or_error,
    _resolve_metric_qname,
    _resolve_rel_staged_posix,
    _single_pattern_matches,
    _strip_rel_prefix,
    _syntax_error_violation,
    check_allowed_files,
    compute_cyclomatic_complexity,
    compute_file_delta_cc,
    extract_function_metrics,
    find_silent_except_handlers,
)
from _internal.ast_guard_validator.quality_diff_rules import (
    QualityDiffViolation,
    _NESTED_SCOPE_TYPES,
    check_test_file_anti_megatest,
    compute_max_nesting,
    find_host_coupling_violations,
    find_test_assert_issues,
    is_canonical_grid_test_path,
    is_test_suite_file,
)
from _internal.nk_common.io import LANE_CONTAINER_DIRNAME
from _internal.nk_common.paths import strip_staging_rel_parts

MAX_SCRIPT_LOC: int = 600
WARN_INTERNAL_SCRIPT_LOC: int = 800
MAX_INTERNAL_SCRIPT_LOC: int = 1200
PROTECTED_SECURITY_ANCHORS: Set[str] = {"_handle_write_gate", "_verify_quality_baseline_ratchet"}
_PEP585_TYPE_ALIASES: Dict[str, str] = {
    "List": "list",
    "Dict": "dict",
    "Set": "set",
    "Tuple": "tuple",
    "FrozenSet": "frozenset",
    "Type": "type",
}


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
    diff_context: Optional[str] = Field(
        default=None, description="Frammento diff o contesto della riga"
    )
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
    kw_defaults_count: int = Field(
        default=0, description="Numero di valori di default keyword non-None"
    )
    kwonly_with_defaults: List[str] = Field(
        default_factory=list, description="Argomenti keyword-only dotati di valore di default"
    )
    annotations: Dict[str, str] = Field(
        default_factory=dict, description="Mappa argomento -> stringa annotazione"
    )
    return_annotation: Optional[str] = Field(
        default=None, description="Stringa annotazione tipo di ritorno"
    )
    parent_class: Optional[str] = Field(default=None, description="Nome della classe contenitore")


class ValidationReport(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)
    is_valid: bool = Field(description="True se non ci sono violazioni critiche")
    pre_symbol_count: int = Field(description="Totale simboli nell'AST pre-modifica")
    post_symbol_count: int = Field(description="Totale simboli nell'AST post-modifica")
    violations: List[GuardViolation] = Field(
        default_factory=list, description="Lista delle violazioni rilevate"
    )
    metrics: Dict[str, Any] = Field(
        default_factory=dict, description="Metriche dettagliate di validazione"
    )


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
    inner = (
        ", ".join(_normalize_type_ast_node(e) for e in node.slice.elts)
        if isinstance(node.slice, ast.Tuple)
        else _normalize_type_ast_node(node.slice)
    )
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
        if isinstance(node.value, ast.Name) and node.value.id in (
            "typing",
            "typing_extensions",
            "builtins",
        ):
            return _PEP585_TYPE_ALIASES.get(node.attr, node.attr)
        return f"{_normalize_type_ast_node(node.value)}.{node.attr}"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _format_canonical_union(
            _collect_union_parts(node.left) + _collect_union_parts(node.right)
        )
    return (
        _normalize_subscript_type_node(node)
        if isinstance(node, ast.Subscript)
        else ast.unparse(node)
    )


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
    return classify_loc_target(target_file)[0] == "script"


def _is_internal_script_path(target_file: str) -> bool:
    norm = str(target_file or "").strip().replace("\\", "/")
    low_parts = _strip_staging_prefix_parts([p.lower() for p in norm.split("/") if p and p != "."])
    if "scripts" not in low_parts:
        return False
    scr_idx = len(low_parts) - 1 - low_parts[::-1].index("scripts")
    return "_internal" in low_parts[scr_idx + 1 :]


def _select_loc_limit(
    kind: str, rel_key: str, code: str, loc: int, target_file: str, repo_root: Optional[Path]
) -> Tuple[int, str, str]:
    pmax, blines, decl = load_shape_limits(target_file, repo_root)
    if kind == "test":
        return (max(pmax, blines), "HIGH", "Test") if pmax else (0, "HIGH", "Test")
    if kind == "app" and pmax is None:
        return 0, "LOW", "App"
    if kind == "script" and pmax is None and "_internal" in rel_key.split("/")[1:]:
        blim = max(MAX_INTERNAL_SCRIPT_LOC, blines)
        if loc > blim:
            return blim, "HIGH", "Internal"
        return WARN_INTERNAL_SCRIPT_LOC, "LOW", "Internal"
    lim = maybe_decl_limit(code, loc, max(pmax or MAX_SCRIPT_LOC, blines), pmax, decl)
    return lim, "HIGH", ("App" if kind == "app" else "Production")


def check_script_max_loc(
    code: str,
    target_file: str,
    max_loc: Optional[int] = None,
    *,
    repo_root: Optional[Path] = None,
) -> List[QualityDiffViolation]:
    """Emette QD-INTERNAL-MAX-LOC profile-aware da code_shape_policy.json e arch_baseline.json."""
    kind, rel_key = classify_loc_target(target_file, repo_root=repo_root)
    if kind is None:
        return []
    loc = len(code.splitlines())
    if max_loc is not None:
        lim, sev, lbl = int(max_loc), "HIGH", "Production"
    else:
        lim, sev, lbl = _select_loc_limit(kind, rel_key, code, loc, target_file, repo_root)
    if lim <= 0 or loc <= lim:
        return []
    msg = f"{lbl} script '{target_file}' has {loc} LOC (> {lim} limit)."
    return [
        QualityDiffViolation(
            rule_id="QD-INTERNAL-MAX-LOC",
            file_path=target_file,
            line_number=lim + 1,
            severity=sev,
            message=msg,
        )
    ]


def _collect_structural_loc_violations(
    py_items: Sequence[Tuple[Any, str, str]],
) -> List[QualityDiffViolation]:
    """Applica QD-INTERNAL-MAX-LOC in modo incondizionato sui file Python scansionati."""
    return [
        v
        for py_file, _pre, code in py_items
        for v in check_script_max_loc(
            code, py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file)
        )
    ]


def collect_test_audit_violations(
    py_items: Sequence[Tuple[Any, str, str]], *, external_app: bool = False
) -> List[QualityDiffViolation]:
    """Esegue audit Anti-Goodhart/Anti-Megatest incondizionato su tests/**/test_*.py."""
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
    if (
        anc.parent.parent.name == LANE_CONTAINER_DIRNAME
        and anc.parent.parent.parent.name == ".staging"
    ):
        return anc.parent.parent.parent.parent
    return None


def _collect_roots_from_staging_dir(anc: Path, resolved: Path) -> List[Path]:
    """Raccoglie le root scripts/ dalla directory .staging/ o dalla sua lane."""
    idx, _rel, lane = strip_staging_rel_parts(resolved.parts)
    stg_scripts = (
        (anc / LANE_CONTAINER_DIRNAME / lane / "scripts")
        if (idx >= 0 and lane)
        else (anc / "scripts")
    )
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
                if (
                    stg_scripts := anc.parent / ".staging" / "scripts"
                ).is_dir() and stg_scripts != anc:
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


_CTRL_ONE_LINE_TYPES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.ExceptHandler,
) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())


def _is_exempt_dup_def(node: ast.AST) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    for dec in node.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "overload":
            return True
        if isinstance(dec, ast.Attribute) and dec.attr in ("overload", "setter", "deleter"):
            return True
    return False


def _collect_scope_dup_defs(
    stmts: Sequence[ast.stmt], target_file: str, cls_prefix: str, out: List[QualityDiffViolation]
) -> None:
    seen: Dict[str, int] = {}
    for st in stmts:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not _is_exempt_dup_def(st):
                qual = f"{cls_prefix}{st.name}"
                if st.name in seen:
                    out.append(
                        QualityDiffViolation(
                            rule_id="AST-DUP-DEF",
                            file_path=target_file,
                            symbol_name=qual,
                            line_number=int(st.lineno),
                            severity="HIGH",
                            message=(
                                f"Duplicate definition '{qual}' shadows earlier definition "
                                f"at line {seen[st.name]}."
                            ),
                        )
                    )
                else:
                    seen[st.name] = int(st.lineno)
            if isinstance(st, ast.ClassDef):
                _collect_scope_dup_defs(st.body, target_file, f"{cls_prefix}{st.name}.", out)


def check_duplicate_defs(
    code: str, target_file: str = "<target>", tree: Optional[ast.AST] = None
) -> List[QualityDiffViolation]:
    """Rileva AST-DUP-DEF per definizioni duplicate nello stesso scope modulo o classe."""
    from _internal.ast_guard_validator.validator import parse_ast_cached

    if not code.strip() and tree is None:
        return []
    parsed = tree
    if parsed is None:
        parsed, syn_err = parse_ast_cached(code, filename=target_file)
        if syn_err is not None or parsed is None:
            detail = getattr(syn_err, "msg", syn_err)
            return [
                QualityDiffViolation(
                    rule_id="AST-DUP-DEF",
                    file_path=target_file,
                    line_number=int(getattr(syn_err, "lineno", 1) or 1),
                    severity="HIGH",
                    message=f"SyntaxError prevents duplicate-definition check: {detail}.",
                )
            ]
    out: List[QualityDiffViolation] = []
    _collect_scope_dup_defs(getattr(parsed, "body", ()), target_file, "", out)
    return out


def _alt_suite_line(node: ast.AST, attr: str) -> int:
    sub = getattr(node, attr, None)
    if not isinstance(sub, list) or not sub:
        return 0
    el = attr == "orelse" and isinstance(node, ast.If) and len(sub) == 1
    return 0 if (el and isinstance(sub[0], ast.If)) else int(getattr(sub[0], "lineno", 0) or 0)


def _check_alt_one_line_suites(
    code: str,
    tree: ast.AST,
    target_file: str,
    seen: Set[Tuple[int, str]],
) -> List[QualityDiffViolation]:
    """Rileva suite su singola riga per rami else:/finally:."""
    lines, out = code.splitlines(), []
    for node in ast.walk(tree):
        for attr, _kw, kind in (("orelse", "else:", "else"), ("finalbody", "finally:", "finally")):
            ln = _alt_suite_line(node, attr)
            hit = 1 <= ln <= len(lines) and bool(re.match(rf"^{kind}\s*:", lines[ln - 1].lstrip()))
            if hit and (ln, "suite") not in seen:
                seen.add((ln, "suite"))
                out.append(
                    QualityDiffViolation(
                        rule_id="QD-INDENT-GOLFING",
                        file_path=target_file,
                        line_number=ln,
                        severity="MEDIUM",
                        message=f"Single-line compound suite ({kind}) is forbidden.",
                    )
                )
    return out


_GOLF_SKIP_TOKENS = frozenset(
    {tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.ENDMARKER, tokenize.DEDENT}
)


def _check_indent_token(
    tok: tokenize.TokenInfo,
    target_file: str,
    seen: Set[Tuple[int, str]],
    viols: List[QualityDiffViolation],
) -> None:
    ln = tok.start[0]
    if "\t" in tok.string and (ln, "tab") not in seen:
        seen.add((ln, "tab"))
        viols.append(
            QualityDiffViolation(
                rule_id="QD-INDENT-GOLFING",
                file_path=target_file,
                line_number=ln,
                severity="MEDIUM",
                message="Tab indentation is forbidden (use 4 spaces).",
            )
        )
    width = len(tok.string.replace("\t", "    "))
    if width % 4 != 0 and (ln, "indent") not in seen:
        seen.add((ln, "indent"))
        viols.append(
            QualityDiffViolation(
                rule_id="QD-INDENT-GOLFING",
                file_path=target_file,
                line_number=ln,
                severity="MEDIUM",
                message=f"Non-PEP8 indentation ({width} spaces, must be multiple of 4).",
            )
        )


def _check_semicolon_token(
    toks: Sequence[tokenize.TokenInfo],
    idx: int,
    target_file: str,
    seen: Set[Tuple[int, str]],
    viols: List[QualityDiffViolation],
) -> None:
    ln = toks[idx].start[0]
    for nxt in toks[idx + 1 :]:
        if nxt.start[0] != ln or nxt.type in (
            tokenize.NEWLINE,
            tokenize.NL,
            tokenize.ENDMARKER,
        ):
            break
        if nxt.type not in _GOLF_SKIP_TOKENS and (ln, "semi") not in seen:
            seen.add((ln, "semi"))
            viols.append(
                QualityDiffViolation(
                    rule_id="QD-INDENT-GOLFING",
                    file_path=target_file,
                    line_number=ln,
                    severity="MEDIUM",
                    message="Multiple statements packed with ';' on a single line.",
                )
            )
            break


def _check_ast_one_line_suites(
    code: str,
    tree: ast.AST,
    target_file: str,
    seen: Set[Tuple[int, str]],
) -> List[QualityDiffViolation]:
    viols: List[QualityDiffViolation] = []
    for node in ast.walk(tree):
        if isinstance(node, _CTRL_ONE_LINE_TYPES) and (sub := getattr(node, "body", None)):
            if (
                getattr(sub[0], "lineno", 0) == getattr(node, "lineno", -1)
                and (int(node.lineno), "suite") not in seen
            ):
                seen.add((int(node.lineno), "suite"))
                viols.append(
                    QualityDiffViolation(
                        rule_id="QD-INDENT-GOLFING",
                        file_path=target_file,
                        line_number=int(node.lineno),
                        severity="MEDIUM",
                        message=(
                            f"Single-line compound suite ({type(node).__name__}) is forbidden."
                        ),
                    )
                )
    viols.extend(_check_alt_one_line_suites(code, tree, target_file, seen))
    return viols


def check_indent_golfing(code: str, target_file: str = "<target>") -> List[QualityDiffViolation]:
    """Segnala QD-INDENT-GOLFING per tab, indent non-x4, suite su 1 riga o ';'."""
    if not code.strip():
        return []
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(code).readline))
    except (tokenize.TokenError, IndentationError) as exc:
        return [
            QualityDiffViolation(
                rule_id="QD-INDENT-GOLFING",
                file_path=target_file,
                line_number=int(getattr(exc, "lineno", 1) or 1),
                severity="MEDIUM",
                message=f"Indentation/token error prevents golfing audit: {exc}",
            )
        ]
    viols: List[QualityDiffViolation] = []
    seen: Set[Tuple[int, str]] = set()
    for idx, tok in enumerate(toks):
        if tok.type == tokenize.INDENT:
            _check_indent_token(tok, target_file, seen, viols)
        elif tok.type == tokenize.OP and tok.string == ";":
            _check_semicolon_token(toks, idx, target_file, seen, viols)
    from _internal.ast_guard_validator.validator import parse_ast_cached

    tree, _syn = parse_ast_cached(code, filename=target_file)
    if tree is not None:
        viols.extend(_check_ast_one_line_suites(code, tree, target_file, seen))
    return viols


def check_python_quality_diff(
    pre_code: str,
    post_code: str,
    target_file: str = "<target>",
    *,
    external_app: bool = False,
) -> List[QualityDiffViolation]:
    """Confronta le metriche AST pre/post applicando Anti-Megatest sui test canonici Grid-7 e
    QD-HOST-COUPLING.
    """
    if (
        pre_code == post_code
        or (res := _parse_diff_trees_or_error(pre_code, post_code, target_file))[0] is None
    ):
        return [] if pre_code == post_code else res[1]
    pre_tree, post_tree = res[0]
    is_test = _is_test_path(target_file)
    is_suite_file = is_test and is_test_suite_file(target_file)
    pre_funcs, post_funcs = (
        extract_function_metrics(pre_tree, is_test_file=is_test),
        extract_function_metrics(post_tree, is_test_file=is_test),
    )
    violations: List[QualityDiffViolation] = []
    for qname, post_m in post_funcs.items():
        violations.extend(
            _check_modified_function(
                qname, pre_funcs[qname], post_m, target_file, skip_prod_cc=is_suite_file
            )
            if qname in pre_funcs
            else _check_added_function(qname, post_m, target_file, skip_prod_cc=is_suite_file)
        )
    if is_suite_file:
        violations.extend(
            check_test_file_anti_megatest(
                post_tree,
                post_code,
                target_file,
                exemptions=(
                    "tests/test_g6_integration.py::test_skill_evals_golden_set_and_contracts",
                ),
                external_app=external_app,
            )
        )
    violations.extend(
        find_host_coupling_violations(
            pre_code, post_code, target_file, pre_tree=pre_tree, post_tree=post_tree
        )
    )
    violations.extend(check_script_max_loc(post_code, target_file))
    violations.extend(check_indent_golfing(post_code, target_file))
    violations.extend(check_duplicate_defs(post_code, target_file, tree=post_tree))
    return violations


def __getattr__(name: str) -> Any:
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
