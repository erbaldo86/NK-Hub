# -*- coding: utf-8 -*-
# [ROLE]: AST guards detecting unreferenced new public symbols and silent fail-open excepts.
"""
Guardie AST anti-bias per simboli pubblici nuovi non collegati (DEAD_NEW_CODE) e except fail-open.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation

_EXEMPT_ENTRYPOINTS = frozenset({"main", "__getattr__", "__dir__"})
_EXEMPT_BASES = frozenset(
    {"BaseModel", "Enum", "IntEnum", "StrEnum", "Flag", "IntFlag", "Exception", "BaseException"}
)
_EXEMPT_DEC_PREFIXES = ("app", "router", "hook", "cli", "pytest")
_GUARD_PKG_TOKENS = (
    "ast_guard_validator",
    "dast_sandbox_runner",
    "rsi_convergence_engine",
    "win32_2pc_engine",
    "builder_mutation_gate",
    "quality_baseline_manager",
    "nk_appsec_doctor",
)
_NEG_PRED_PREFIXES = ("_is_", "_has_", "_should_", "_dir_", "_cmd_")
_NEG_PRED_TOKENS = (
    "error",
    "fail",
    "failure",
    "conflict",
    "blocked",
    "cycle",
    "exceed",
    "ignore",
    "ro_only",
    "violation",
    "invalid",
    "missing",
    "corrupt",
    "tamper",
    "unsafe",
    "forbidden",
)
_POS_VALID_PREFIXES = ("_is_valid", "_is_safe", "_is_clean", "_is_ok")
_SKIP_WALK_DIRS = frozenset(
    {"__pycache__", ".git", ".staging", "node_modules", ".venv", "venv", "tests"}
)
_UNVERIFIED_STATUSES = frozenset({"UNVERIFIED", "PASS_WITH_UNVERIFIED", "TOOL_MISSING"})
_PROD_ROOT_TOKENS = ("scripts", "src", "src_app", "app", "backend")


def _parse_ast_safe(code: str, filename: str) -> Optional[ast.AST]:
    try:
        from _internal.ast_guard_validator.validator import parse_ast_cached

        tree, err = parse_ast_cached(code, filename=filename)
        return tree if err is None else None
    except Exception:
        try:
            return ast.parse(code, filename=filename)
        except SyntaxError:
            return None


def _norm_rel_path(
    raw_path: str,
    workspace_root: Optional[Path] = None,
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> str:
    norm = str(raw_path or "").strip().replace("\\", "/")
    for base in (
        overlay_ctx[1] if overlay_ctx else None,
        overlay_ctx[0] if overlay_ctx else None,
        workspace_root,
    ):
        if base is not None:
            bp = str(base.resolve()).replace("\\", "/").rstrip("/") + "/"
            if norm.lower().startswith(bp.lower()):
                norm = norm[len(bp) :]
                break
    parts = [p for p in norm.split("/") if p and p != "."]
    low = [p.lower() for p in parts]
    if ".staging" in low:
        tail = parts[low.index(".staging") + 1 :]
        parts = tail[2:] if len(tail) >= 2 and tail[0].lower() == "lanes" else tail
    return "/".join(parts)


def _is_non_test_prod_script(norm_rel: str) -> bool:
    low = [p.lower() for p in norm_rel.split("/") if p]
    if (
        not low
        or not low[-1].endswith(".py")
        or "tests" in low
        or low[-1].startswith("test_")
        or low[-1].endswith("_test.py")
    ):
        return False
    return any(tok in low for tok in _PROD_ROOT_TOKENS)


def _read_prod_sub_dir(root_dir: Path, sub: Path, corpus: Dict[str, str]) -> None:
    if not sub.is_dir():
        return
    for wroot, dirs, files in os.walk(sub, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_WALK_DIRS)
        for fn in sorted(files):
            if fn.endswith(".py") and not fn.startswith("test_") and not fn.endswith("_test.py"):
                fp = Path(wroot) / fn
                try:
                    corpus[fp.relative_to(root_dir).as_posix()] = fp.read_text(encoding="utf-8-sig")
                except OSError:
                    pass


def _walk_workspace_prod_corpus(root_dir: Optional[Path], corpus: Dict[str, str]) -> None:
    if root_dir is not None and root_dir.is_dir():
        for sub_name in _PROD_ROOT_TOKENS:
            _read_prod_sub_dir(root_dir, root_dir / sub_name, corpus)


def _evict_deleted_corpus_keys(
    corpus: Dict[str, str], overlay_ctx: Optional[Tuple[Path, Path, Set[str]]]
) -> None:
    if overlay_ctx is None:
        return
    del_low = {str(d).replace("\\", "/").strip("/").lower() for d in overlay_ctx[2]}
    for ck in [k for k in corpus if k.lower() in del_low]:
        corpus.pop(ck, None)


def _build_prod_corpus(
    py_items: Sequence[Tuple[Any, str, str]],
    prod_items: Optional[Iterable[Tuple[Any, ...]]],
    workspace_root: Optional[Path],
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]],
) -> Dict[str, str]:
    corpus: Dict[str, str] = {}
    _walk_workspace_prod_corpus(
        overlay_ctx[0] if overlay_ctx is not None else workspace_root, corpus
    )
    _evict_deleted_corpus_keys(corpus, overlay_ctx)
    for item in prod_items or ():
        rel = _norm_rel_path(
            item[0].as_posix() if hasattr(item[0], "as_posix") else str(item[0]),
            workspace_root,
            overlay_ctx,
        )
        if _is_non_test_prod_script(rel):
            corpus[rel] = str(item[-1])
    for py_file, _pre, code in py_items:
        rel = _norm_rel_path(
            py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file),
            workspace_root,
            overlay_ctx,
        )
        if _is_non_test_prod_script(rel):
            corpus[rel] = code
    return corpus


def _collect_str_literals(node: ast.AST) -> Set[str]:
    return {
        sub.value
        for sub in ast.walk(node)
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
    }


def _stmt_assign_targets(stmt: ast.stmt) -> Tuple[List[ast.AST], Optional[ast.AST]]:
    if isinstance(stmt, ast.Assign):
        return list(stmt.targets), stmt.value
    if isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        return [stmt.target], stmt.value
    return [], None


def _extract_lazy_refs(tree: ast.AST, is_init: bool) -> Tuple[Set[str], Set[str]]:
    lazy_strs, reexports = set(), set()
    for stmt in getattr(tree, "body", ()):
        targets, val = _stmt_assign_targets(stmt)
        if val is not None and any(
            isinstance(t, ast.Name) and t.id in ("_LAZY_EXPORT_MAP", "_LAZY_SUB_MAP", "__all__")
            for t in targets
        ):
            strs = _collect_str_literals(val)
            lazy_strs.update(strs)
            if is_init:
                reexports.update(strs)
    return lazy_strs, reexports


def _resolve_rel_import_pkg(rel: str, level: int) -> str:
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    parent_parts = parts[:-1]
    up = max(0, level - 1)
    kept = (
        parent_parts[:-up] if up and up <= len(parent_parts) else (parent_parts if up == 0 else [])
    )
    return kept[-1] if kept else ""


def _record_import_from_node(
    node: ast.ImportFrom,
    imp_mods: Set[str],
    imp_from_pairs: Set[str],
    star_mods: Set[str],
    reexports: Set[str],
    is_init: bool,
    rel: str,
) -> None:
    mod_tokens: Set[str] = set(node.module.split(".")) if node.module else set()
    if node.level > 0 and not node.module and (pkg_tok := _resolve_rel_import_pkg(rel, node.level)):
        mod_tokens.add(pkg_tok)
    for al in node.names:
        if al.name == "*":
            star_mods.update(mod_tokens)
            continue
        imp_mods.add(al.name)
        imp_from_pairs.update(f"{mt}:{al.name}" for mt in mod_tokens)
        if is_init:
            reexports.add(al.asname or al.name)


def _record_import_node(
    node: ast.AST,
    imp_mods: Set[str],
    imp_from_pairs: Set[str],
    star_mods: Set[str],
    reexports: Set[str],
    is_init: bool,
    rel: str = "",
) -> None:
    if isinstance(node, ast.Import):
        for al in node.names:
            imp_mods.update(al.name.split("."))
    elif isinstance(node, ast.ImportFrom):
        _record_import_from_node(node, imp_mods, imp_from_pairs, star_mods, reexports, is_init, rel)


def _extract_file_refs(tree: ast.AST, is_init: bool, rel: str = "") -> Dict[str, Set[str]]:
    lazy_strs, reexports = _extract_lazy_refs(tree, is_init)
    imp_mods, imp_from_pairs, star_mods, loads, attrs = set(), set(), set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            _record_import_node(
                node, imp_mods, imp_from_pairs, star_mods, reexports, is_init, rel=rel
            )
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            loads.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            attrs.add(node.attr)
    return {
        "imp_mods": imp_mods,
        "imp_from_pairs": imp_from_pairs,
        "star_mods": star_mods,
        "loads": loads,
        "attrs": attrs,
        "lazy": lazy_strs,
        "reexports": reexports,
    }


def _top_level_public_defs(tree: ast.AST) -> Dict[str, ast.stmt]:
    return {
        node.name: node
        for node in getattr(tree, "body", ())
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and not node.name.startswith("_")
    }


def _extract_file_all(tree: ast.AST) -> Set[str]:
    names: Set[str] = set()
    for stmt in getattr(tree, "body", ()):
        targets, val = _stmt_assign_targets(stmt)
        if val is not None and any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            names.update(_collect_str_literals(val))
    return names


def _has_exempt_decorator(node: ast.stmt) -> bool:
    for dec in getattr(node, "decorator_list", ()):
        fn = dec.func if isinstance(dec, ast.Call) else dec
        root = (
            fn.value.id
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name)
            else (fn.id if isinstance(fn, ast.Name) else "")
        )
        if any(root == p or root.startswith(p) for p in _EXEMPT_DEC_PREFIXES):
            return True
    return False


def _is_exempt_new_symbol(
    sym: str, node: ast.stmt, file_all: Set[str], pkg_reexports: Set[str]
) -> bool:
    if (
        sym in _EXEMPT_ENTRYPOINTS
        or sym in file_all
        or sym in pkg_reexports
        or _has_exempt_decorator(node)
    ):
        return True
    if not isinstance(node, ast.ClassDef):
        return False
    return any(
        (b.attr if isinstance(b, ast.Attribute) else getattr(b, "id", "")) in _EXEMPT_BASES
        for b in node.bases
    )


def _collect_live_seeds(
    tree: ast.AST,
    new_syms: Set[str],
    cross_used: Set[str],
    exempt_syms: Optional[Set[str]] = None,
) -> Set[str]:
    seeds = set(cross_used) | set(exempt_syms or ())
    for stmt in getattr(tree, "body", ()):
        if (
            isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and stmt.name in new_syms
        ):
            continue
        seeds.update(
            s.id
            for s in ast.walk(stmt)
            if isinstance(s, ast.Name) and isinstance(s.ctx, ast.Load) and s.id in new_syms
        )
    return seeds


def _live_intra_file_reach(
    tree: ast.AST,
    new_syms: Set[str],
    cross_used: Set[str],
    exempt_syms: Optional[Set[str]] = None,
) -> Set[str]:
    defs = _top_level_public_defs(tree)
    adj: Dict[str, Set[str]] = {
        sym: {
            s.id
            for s in ast.walk(fn)
            if isinstance(s, ast.Name)
            and isinstance(s.ctx, ast.Load)
            and s.id in new_syms
            and s.id != sym
        }
        for sym, fn in defs.items()
        if sym in new_syms
    }
    seen, stack = (
        set(),
        list(_collect_live_seeds(tree, new_syms, cross_used, exempt_syms=exempt_syms)),
    )
    while stack:
        if (cur := stack.pop()) not in seen:
            seen.add(cur)
            stack.extend(adj.get(cur, ()))
    return seen


def _mod_match_tokens(norm_rel: str, mod_stem: str) -> Set[str]:
    if mod_stem != "__init__":
        return {mod_stem}
    pkg_name = Path(norm_rel).parent.name
    return {pkg_name} if pkg_name else {"__init__"}


def _matches_lazy_module(mod_tokens: Set[str], lazy_strs: Set[str]) -> bool:
    for lz in lazy_strs:
        if lz in mod_tokens or any(lz.endswith(f".{mt}") for mt in mod_tokens):
            return True
    return False


def _refs_use_symbol(sym: str, mod_tokens: Set[str], refs: Dict[str, Set[str]]) -> bool:
    if any(f"{mt}:{sym}" in refs["imp_from_pairs"] for mt in mod_tokens):
        return True
    if not mod_tokens.isdisjoint(refs["imp_mods"]) and (
        sym in refs["attrs"] or sym in refs["loads"] or sym in refs["lazy"]
    ):
        return True
    if not mod_tokens.isdisjoint(refs["star_mods"]) and (
        sym in refs["loads"] or sym in refs["lazy"]
    ):
        return True
    return _matches_lazy_module(mod_tokens, refs["lazy"]) and (
        sym in refs["lazy"] or sym in refs["loads"] or sym in refs["attrs"]
    )


def _is_sym_cross_used(
    sym: str, norm_rel: str, mod_stem: str, ref_index: Dict[str, Dict[str, Set[str]]]
) -> bool:
    mod_tokens = _mod_match_tokens(norm_rel, mod_stem)
    return any(
        other_rel != norm_rel and _refs_use_symbol(sym, mod_tokens, refs)
        for other_rel, refs in ref_index.items()
    )


def _collect_pkg_reexports(norm_rel: str, ref_index: Dict[str, Dict[str, Set[str]]]) -> Set[str]:
    pkg_dir = norm_rel.rsplit("/", 1)[0] if "/" in norm_rel else ""
    init_rel = f"{pkg_dir}/__init__.py" if pkg_dir else "__init__.py"
    return set(ref_index.get(init_rel, {}).get("reexports", ()))


def _collect_dead_new_viols_from_defs(
    post_tree: ast.AST,
    new_defs: Dict[str, ast.stmt],
    raw_p: str,
    norm_rel: str,
    ref_index: Dict[str, Dict[str, Set[str]]],
) -> List[QualityDiffViolation]:
    file_all, mod_stem = _extract_file_all(post_tree), Path(norm_rel).stem
    pkg_reexports = _collect_pkg_reexports(norm_rel, ref_index)
    cross_used = {s for s in new_defs if _is_sym_cross_used(s, norm_rel, mod_stem, ref_index)}
    exempt_syms = {
        s for s, node in new_defs.items() if _is_exempt_new_symbol(s, node, file_all, pkg_reexports)
    }
    live_syms = _live_intra_file_reach(
        post_tree, set(new_defs), cross_used, exempt_syms=exempt_syms
    )
    return [
        QualityDiffViolation(
            rule_id="DEAD_NEW_CODE",
            file_path=raw_p,
            symbol_name=sym,
            line_number=int(node.lineno),
            severity="HIGH",
            message=f"New public symbol '{sym}' has zero non-test production callers or imports.",
        )
        for sym, node in new_defs.items()
        if sym not in live_syms and sym not in exempt_syms
    ]


def _extract_dead_new_entry(
    py_file: Any,
    pre_code: str,
    code: str,
    workspace_root: Optional[Path],
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]],
) -> Optional[Tuple[str, str, ast.AST, Dict[str, ast.stmt]]]:
    raw_p = py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file)
    norm_rel = _norm_rel_path(raw_p, workspace_root, overlay_ctx)
    if not _is_non_test_prod_script(norm_rel) or pre_code == code:
        return None
    if (post_tree := _parse_ast_safe(code, raw_p)) is None:
        return None
    pre_tree = (
        _parse_ast_safe(pre_code, raw_p)
        if pre_code.strip()
        else ast.Module(body=[], type_ignores=[])
    )
    if pre_tree is None:
        return None
    pre_syms, post_defs = _top_level_public_defs(pre_tree), _top_level_public_defs(post_tree)
    new_defs = {k: v for k, v in post_defs.items() if k not in pre_syms}
    return (raw_p, norm_rel, post_tree, new_defs) if new_defs else None


def _collect_dead_new_candidates(
    py_items: Sequence[Tuple[Any, str, str]],
    workspace_root: Optional[Path],
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]],
) -> List[Tuple[str, str, ast.Module, Dict[str, int]]]:
    return [
        entry
        for py_file, pre_code, code in py_items
        if (entry := _extract_dead_new_entry(py_file, pre_code, code, workspace_root, overlay_ctx))
        is not None
    ]


def _build_dead_new_ref_index(corpus: Dict[str, str]) -> Dict[str, Dict[str, Set[str]]]:
    return {
        rel: _extract_file_refs(t, rel.endswith("/__init__.py") or rel == "__init__.py", rel=rel)
        for rel, src in corpus.items()
        if (t := _parse_ast_safe(src, rel)) is not None
    }


def find_dead_new_code_violations(
    py_items: Sequence[Tuple[Any, str, str]],
    prod_items: Optional[Iterable[Tuple[Any, ...]]] = None,
    workspace_root: Optional[Path] = None,
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> List[QualityDiffViolation]:
    """Rileva nuovi simboli pubblici in scripts/ o src/ privi di chiamanti/import non-test
    (DEAD_NEW_CODE).
    """
    candidates = _collect_dead_new_candidates(py_items, workspace_root, overlay_ctx)
    if not candidates:
        return []
    ref_index = _build_dead_new_ref_index(
        _build_prod_corpus(py_items, prod_items, workspace_root, overlay_ctx)
    )
    return [
        v
        for raw_p, norm_rel, post_tree, new_defs in candidates
        for v in _collect_dead_new_viols_from_defs(post_tree, new_defs, raw_p, norm_rel, ref_index)
    ]


def _is_exempt_neg_pred(fn_name: str) -> bool:
    return (
        not fn_name.startswith(_POS_VALID_PREFIXES)
        and fn_name.startswith(_NEG_PRED_PREFIXES)
        and any(tok in fn_name for tok in _NEG_PRED_TOKENS)
    )


def _is_silent_passed_dict(ret_val: ast.AST) -> bool:
    if not isinstance(ret_val, ast.Dict):
        return False
    kv = {
        k.value: v
        for k, v in zip(ret_val.keys, ret_val.values)
        if isinstance(k, ast.Constant) and isinstance(k.value, str)
    }
    if not (isinstance(kv.get("passed"), ast.Constant) and kv["passed"].value is True):
        return False
    st = kv.get("status")
    return not (isinstance(st, ast.Constant) and st.value in _UNVERIFIED_STATUSES)


def _is_single_return_true(handler: ast.ExceptHandler) -> bool:
    meaningful = [
        s
        for s in handler.body
        if not isinstance(s, ast.Pass)
        and not (
            isinstance(s, ast.Expr)
            and isinstance(s.value, ast.Constant)
            and isinstance(s.value.value, str)
        )
    ]
    return (
        len(meaningful) == 1
        and isinstance(meaningful[0], ast.Return)
        and isinstance(meaningful[0].value, ast.Constant)
        and meaningful[0].value.value is True
    )


def _find_dict_fail_open_lines(handler: ast.ExceptHandler) -> List[int]:
    lines: List[int] = []
    stack: List[ast.AST] = list(handler.body)
    while stack:
        if isinstance((node := stack.pop()), (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if (
            isinstance(node, ast.Return)
            and node.value is not None
            and _is_silent_passed_dict(node.value)
        ):
            lines.append(int(node.lineno))
        stack.extend(ast.iter_child_nodes(node))
    return lines


def _scan_handler_fail_open(
    handler: ast.ExceptHandler, fn_name: str, raw_p: str, out: List[QualityDiffViolation]
) -> None:
    if _is_single_return_true(handler):
        if not _is_exempt_neg_pred(fn_name):
            out.append(
                QualityDiffViolation(
                    rule_id="QD-SILENT-FAIL-OPEN",
                    file_path=raw_p,
                    symbol_name=fn_name or None,
                    line_number=int(handler.lineno),
                    severity="HIGH",
                    message=f"Silent fail-open 'except: return True' in '{fn_name or '<module>'}'.",
                )
            )
        return
    for ln in _find_dict_fail_open_lines(handler):
        out.append(
            QualityDiffViolation(
                rule_id="QD-SILENT-FAIL-OPEN",
                file_path=raw_p,
                symbol_name=fn_name or None,
                line_number=ln,
                severity="HIGH",
                message=(
                    "Silent fail-open dict return passed=True inside except "
                    f"in '{fn_name or '<module>'}'."
                ),
            )
        )


def find_silent_fail_open_violations(
    py_items: Sequence[Tuple[Any, str, str]],
) -> List[QualityDiffViolation]:
    """Rileva except ...: return True o return {'passed': True} nei pacchetti guardia
    (QD-SILENT-FAIL-OPEN).
    """
    out: List[QualityDiffViolation] = []
    for py_file, _pre, code in py_items:
        raw_p = py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file)
        norm = raw_p.replace("\\", "/").lower()
        base = norm.rsplit("/", 1)[-1]
        if (
            "/tests/" in norm
            or base.startswith("test_")
            or base.endswith("_test.py")
            or not any(tok in norm for tok in _GUARD_PKG_TOKENS)
        ):
            continue
        if (tree := _parse_ast_safe(code, raw_p)) is None:
            continue

        def _walk(node: ast.AST, fn_name: str) -> None:
            for ch in ast.iter_child_nodes(node):
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _walk(ch, ch.name)
                elif isinstance(ch, ast.ExceptHandler):
                    _scan_handler_fail_open(ch, fn_name, raw_p, out)
                    _walk(ch, fn_name)
                else:
                    _walk(ch, fn_name)

        _walk(tree, "")
    return out


__all__ = [
    "find_dead_new_code_violations",
    "find_silent_fail_open_violations",
]
