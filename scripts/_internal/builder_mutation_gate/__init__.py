# -*- coding: utf-8 -*-
"""
Pacchetto interno builder_mutation_gate: contratti, operatori AST, target_prep, hotspot e facciata.
"""

from __future__ import annotations

import ast
import importlib
import os
import pkgutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.dast_sandbox_runner.sandbox_fs import _build_sanitized_sandbox_env
from _internal.nk_common import classify_decorator_role as _decorator_role
from _internal.nk_common.io import LANE_CONTAINER_DIRNAME
from _internal.nk_common.paths import strip_staging_rel_parts

from .ast_contracts import (
    AUGOP_FLIPS,  # noqa: F401
    BINOP_FLIPS,  # noqa: F401
    CMP_FLIPS,  # noqa: F401
    OP_ORDER,  # noqa: F401
    PATH_HINT_TOKENS,  # noqa: F401
    _BRANCH_NODES,
    _GENERIC_STEMS,  # noqa: F401
    _IGNORED_SCOPES,
    _MUTATION_APPLY_TABLE,  # noqa: F401
    _NODE_MATCH_TABLE,  # noqa: F401
    _TYPE_ALIAS_NODE,  # noqa: F401
    MutantOutcome,
    MutationGateReport,
    _apply_augassign_flip,  # noqa: F401
    _apply_binop_flip,  # noqa: F401
    _apply_bool_return_flip,  # noqa: F401
    _apply_boolop_flip,  # noqa: F401
    _apply_boundary_off_by_one,  # noqa: F401
    _apply_comparison_flip,  # noqa: F401
    _apply_return_none_flip,  # noqa: F401
    _apply_unary_not_drop,  # noqa: F401
    _build_baseline_abort_report,  # noqa: F401
    _build_final_gate_report,  # noqa: F401
    _build_missing_target_report,
    _build_syntax_error_report,
    _build_vacuous_pass_report,  # noqa: F401
    _count_outcome_stats,  # noqa: F401
    _fail_empty_report,
    _is_str_literal_expr,  # noqa: F401
    _match_augassign,  # noqa: F401
    _match_binop,  # noqa: F401
    _match_boolop,  # noqa: F401
    _match_compare,  # noqa: F401
    _match_constant,  # noqa: F401
    _match_return,  # noqa: F401
    _match_unary,  # noqa: F401
    apply_node_mutation,  # noqa: F401
    is_boundary_context,  # noqa: F401
    is_ignored_scope_node,  # noqa: F401
    is_path_div_binop,  # noqa: F401
    is_path_expr,  # noqa: F401
    iter_owned_children,  # noqa: F401
    match_operator_for_node,  # noqa: F401
    replace_unary_not_child,  # noqa: F401
)

try:
    from _internal.nk_common.nvme_base_cache import get_repo_snapshot_cache
except ImportError:
    get_repo_snapshot_cache = None  # type: ignore[assignment]

try:
    from platform_runner import safe_subprocess_run
except ImportError:
    from scripts.platform_runner import safe_subprocess_run


def _parse_ast_cached(code: str) -> Optional[ast.Module]:
    """Esegue il parsing AST sfruttando RepoSnapshotCache se disponibile."""
    if get_repo_snapshot_cache is not None:
        tree, syn_err = get_repo_snapshot_cache().parse_source_cached(code)
        return tree if (syn_err is None and isinstance(tree, ast.Module)) else None
    try:
        parsed = ast.parse(code)
    except SyntaxError:
        return None
    return parsed if isinstance(parsed, ast.Module) else None


def _unique_func_qname(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef, prefix: str, seen: Set[str]
) -> str:
    """Calcola la chiave qualificata univoca disambiguando @property/setter e omonimi."""
    base_qname, role = (f"{prefix}.{stmt.name}" if prefix else stmt.name), _decorator_role(stmt)
    qname = f"{base_qname}[{role}]" if role in ("setter", "deleter") else base_qname
    if qname in seen:
        if role and f"{base_qname}[{role}]" not in seen:
            qname = f"{base_qname}[{role}]"
        else:
            idx = 2
            while f"{qname}#{idx}" in seen:
                idx += 1
            qname = f"{qname}#{idx}"
    seen.add(qname)
    return qname


def _strip_docstring_stmts(body: Sequence[ast.stmt]) -> List[ast.stmt]:
    items = list(body)
    if (
        items
        and isinstance(items[0], ast.Expr)
        and isinstance(items[0].value, ast.Constant)
        and isinstance(items[0].value.value, str)
    ):
        return items[1:]
    return items


def _iter_top_and_class_funcs(tree: ast.AST) -> List[Tuple[str, ast.AST]]:
    found, seen = [], set()

    def _visit(body: Sequence[ast.stmt], prefix: str) -> None:
        for stmt in body:
            if isinstance(stmt, ast.ClassDef):
                _visit(stmt.body, f"{prefix}.{stmt.name}" if prefix else stmt.name)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append((_unique_func_qname(stmt, prefix, seen), stmt))

    if isinstance(tree, ast.Module):
        _visit(tree.body, "")
    return found


def _calc_if_nesting(stmt: ast.If, depth: int) -> int:
    best, cur = depth + 1, stmt
    while cur is not None:
        best = max(best, _calc_block_nesting(cur.body, depth + 1))
        if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If):
            cur = cur.orelse[0]
            continue
        if cur.orelse:
            best = max(best, _calc_block_nesting(cur.orelse, depth + 1))
        break
    return best


def _calc_try_or_match_nesting(stmt: ast.stmt, depth: int) -> Optional[int]:
    sname = type(stmt).__name__
    if sname in ("Try", "TryStar"):
        subs = [
            getattr(stmt, "body", ()),
            *(h.body for h in getattr(stmt, "handlers", ())),
            getattr(stmt, "orelse", ()),
            getattr(stmt, "finalbody", ()),
        ]
        return max((_calc_block_nesting(b, depth + 1) for b in subs if b), default=depth + 1)
    if sname == "Match":
        return max(
            (_calc_block_nesting(c.body, depth + 1) for c in getattr(stmt, "cases", ())),
            default=depth + 1,
        )
    return None


def _calc_stmt_nesting(stmt: ast.stmt, depth: int) -> int:
    if isinstance(stmt, _IGNORED_SCOPES):
        return depth
    if isinstance(stmt, ast.If):
        return _calc_if_nesting(stmt, depth)
    if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
        best = _calc_block_nesting(stmt.body, depth + 1)
        return max(best, _calc_block_nesting(stmt.orelse, depth + 1)) if stmt.orelse else best
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return _calc_block_nesting(stmt.body, depth + 1)
    return special if (special := _calc_try_or_match_nesting(stmt, depth)) is not None else depth


def _calc_block_nesting(stmts: Sequence[ast.stmt], depth: int) -> int:
    return max((_calc_stmt_nesting(st, depth) for st in stmts), default=depth)


def _calc_cc_and_loc(fn_node: ast.AST) -> Tuple[int, int]:
    cc, loc, stack = 1, 0, list(reversed(_strip_docstring_stmts(getattr(fn_node, "body", []))))
    while stack:
        node = stack.pop()
        if isinstance(node, _IGNORED_SCOPES):
            continue
        if isinstance(node, ast.stmt):
            loc += 1
        if isinstance(node, _BRANCH_NODES) or type(node).__name__ == "match_case":
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
        stack.extend(reversed(list(ast.iter_child_nodes(node))))
    return cc, loc


def _rank_hotspot_nodes(tree: ast.AST) -> List[Tuple[str, ast.AST]]:
    ranked: List[Tuple[int, int, str, ast.AST]] = []
    for qname, fn_node in _iter_top_and_class_funcs(tree):
        cc, loc = _calc_cc_and_loc(fn_node)
        if cc < 4 and loc < 40:
            continue
        nest = _calc_block_nesting(_strip_docstring_stmts(getattr(fn_node, "body", [])), 0)
        ranked.append((-(cc * max(1, nest)), int(getattr(fn_node, "lineno", 1)), qname, fn_node))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(qname, fn_node) for _neg_s, _ln, qname, fn_node in ranked]


def select_hotspot_functions(post_code: str) -> List[str]:
    """Restituisce i nomi qualificati delle funzioni hotspot ordinate per priorita."""
    post_tree = _parse_ast_cached(post_code)
    return [qname for qname, _fn in _rank_hotspot_nodes(post_tree)] if post_tree is not None else []


def _strip_workspace_prefixes(raw: str, workspace_root: Path) -> str:
    cleaned = raw[2:] if raw.startswith("./") else raw
    ws_name = workspace_root.resolve().name
    prefixes = ([f"{ws_name}/"] if ws_name else []) + (["NK_Hub/"] if ws_name != "NK_Hub" else [])
    for prefix in prefixes:
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    idx, rel_parts, _lane = strip_staging_rel_parts(Path(cleaned.lstrip("/")).parts)
    if idx == 0:
        return "/".join(rel_parts)
    return (cleaned[len(".staging/") :] if cleaned.startswith(".staging/") else cleaned).lstrip("/")


def _check_ads_and_drive(raw_clean: str, orig: str) -> None:
    has_drive = (
        os.name == "nt" and len(raw_clean) >= 2 and raw_clean[0].isalpha() and raw_clean[1] == ":"
    )
    if ":" in (raw_clean[2:] if has_drive else raw_clean):
        raise ValueError(f"NTFS ADS or invalid colon in target path: {orig!r}")
    if has_drive and (len(raw_clean) < 3 or raw_clean[2] not in ("/", "\\")):
        raise ValueError(f"Drive-relative target path forbidden: {orig!r}")


def _validate_raw_target_path(target_rel_path: str) -> str:
    raw_clean = str(target_rel_path).strip()
    if not raw_clean or "\x00" in raw_clean:
        raise ValueError(f"Target path empty or contains null byte: {target_rel_path!r}")
    if raw_clean.startswith(("\\\\", "//")):
        raise ValueError(f"UNC target path forbidden: {target_rel_path!r}")
    _check_ads_and_drive(raw_clean, target_rel_path)
    slash = raw_clean.replace("\\", "/")
    if ".." in [seg for seg in slash.split("/") if seg] or ".." in Path(raw_clean).parts:
        raise ValueError(f"Path traversal '..' forbidden: {target_rel_path!r}")
    return slash


def _ensure_confined_stripped_path(
    workspace_root: Path, ws_res: Path, rel_raw: str, target_rel_path: str
) -> str:
    stripped = _strip_workspace_prefixes(rel_raw, workspace_root)
    if not stripped or stripped == ".staging":
        raise ValueError(f"Invalid normalized target path: {target_rel_path!r}")
    norm_res = (ws_res / stripped).resolve()
    if norm_res == ws_res or not norm_res.is_relative_to(ws_res):
        raise ValueError(f"Normalized target escapes workspace root: {target_rel_path!r}")
    return stripped


def _normalize_target_rel_path(workspace_root: Path, target_rel_path: str) -> str:
    slash, ws_res = _validate_raw_target_path(target_rel_path), workspace_root.resolve()
    cand = Path(slash)
    cand_res = cand.resolve() if cand.is_absolute() else (ws_res / cand).resolve()
    if cand_res == ws_res or not cand_res.is_relative_to(ws_res):
        raise ValueError(f"Target path escapes workspace root: {target_rel_path!r}")
    return _ensure_confined_stripped_path(
        workspace_root,
        ws_res,
        cand_res.relative_to(ws_res).as_posix() if cand.is_absolute() else slash,
        target_rel_path,
    )


def _normalize_explicit_staged_abs(
    ws_root: Path, stg_dir: Path, cand: Path
) -> Tuple[bool, Optional[str]]:
    res_cand = cand.resolve()
    if res_cand.is_relative_to(stg_dir.resolve()):
        return True, None
    try:
        return False, res_cand.relative_to(ws_root.resolve()).as_posix()
    except ValueError:
        return (".staging" in cand.parts), None


def _is_explicit_staged_target(ws_root: Path, stg_dir: Path, target_rel_path: str) -> bool:
    raw = str(target_rel_path).replace("\\", "/").strip()
    raw = raw[2:] if raw.startswith("./") else raw
    cand = Path(raw)
    if cand.is_absolute():
        matched, norm_rel = _normalize_explicit_staged_abs(ws_root, stg_dir, cand)
        if norm_rel is None:
            return matched
        raw = norm_rel
    idx, rel_parts, _lane = strip_staging_rel_parts(Path(raw).parts)
    if idx >= 0 and rel_parts:
        return True
    ws_name = ws_root.resolve().name
    staged_prefixes = [".staging/", "NK_Hub/.staging/"] + (
        [f"{ws_name}/.staging/"] if ws_name else []
    )
    return (
        any(raw.startswith(pref) for pref in staged_prefixes)
        or f".staging/{LANE_CONTAINER_DIRNAME}/" in raw
    )


def _read_text_via_cache(file_path: Path) -> str:
    return (
        get_repo_snapshot_cache().get_text(file_path)
        if get_repo_snapshot_cache is not None
        else file_path.read_text(encoding="utf-8-sig", errors="replace")
    )


def _read_optional_text(file_path: Path) -> Optional[str]:
    return _read_text_via_cache(file_path) if file_path.is_file() else None


def _check_source_syntax(post_code: str) -> Optional[SyntaxError]:
    if get_repo_snapshot_cache is not None:
        return get_repo_snapshot_cache().parse_source_cached(post_code)[1]
    try:
        ast.parse(post_code)
        return None
    except SyntaxError as exc:
        return exc


def _load_pre_and_post_source(
    ws_root: Path,
    stg_dir: Path,
    rel_target: str,
    require_staged: bool = False,
    *,
    overlay_staging: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    pre_code = _read_optional_text(ws_root / rel_target)
    if not overlay_staging and not require_staged:
        return pre_code, pre_code
    post_code = _read_optional_text(stg_dir / rel_target)
    return pre_code, (pre_code if (post_code is None and not require_staged) else post_code)


def _prepare_target_source(
    ws_root: Path,
    stg_dir: Path,
    target_rel_path: str,
    min_kill_rate: float,
    t0: float,
    *,
    require_staged: bool = False,
    overlay_staging: bool = True,
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[MutationGateReport]]:
    try:
        rel_target = _normalize_target_rel_path(ws_root, target_rel_path)
    except ValueError as exc:
        return (
            None,
            None,
            None,
            _fail_empty_report(
                str(target_rel_path),
                min_kill_rate,
                round(time.perf_counter() - t0, 4),
                f"Invalid target path: {exc}",
            ),
        )
    staged_req = bool(require_staged) or _is_explicit_staged_target(
        ws_root, stg_dir, target_rel_path
    )
    pre_code, post_code = _load_pre_and_post_source(
        ws_root, stg_dir, rel_target, require_staged=staged_req, overlay_staging=overlay_staging
    )
    if post_code is None:
        return (
            None,
            None,
            None,
            _build_missing_target_report(ws_root, rel_target, staged_req, min_kill_rate, t0),
        )
    if (syn_err := _check_source_syntax(post_code)) is not None:
        return None, None, None, _build_syntax_error_report(rel_target, syn_err, min_kill_rate, t0)
    return rel_target, pre_code, post_code, None


def _run_sandbox_pytest_cmd(
    sandbox_dir: Path,
    test_targets: Sequence[str],
    basetemp_dir: Path,
    timeout_sec: float,
    flags: Sequence[str],
) -> Tuple[int, float]:
    targets = [str(t).strip() for t in test_targets if str(t).strip()]
    hooks_iso, sys_tmp = basetemp_dir / "nk_hooks_iso", basetemp_dir / "sys_tmp"
    pytest_bt = sys_tmp / "pytest_bt"
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "pytest",
        *targets,
        *flags,
        "--no-header",
        "-p",
        "no:cacheprovider",
        f"--basetemp={pytest_bt.as_posix()}",
    ]
    if not (sandbox_dir / "tests" / "evals").is_dir() and any(
        t.replace("\\", "/").endswith("test_g6_integration.py") for t in targets
    ):
        cmd.extend(["-k", "not test_skill_evals_golden_set_and_contracts"])
    hooks_iso.mkdir(parents=True, exist_ok=True)
    sys_tmp.mkdir(parents=True, exist_ok=True)
    env = _build_sanitized_sandbox_env(
        {
            "PYTHONPATH": str(sandbox_dir),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "NK_HOOKS_TEMP_DIR": str(hooks_iso),
            "TEMP": str(sys_tmp),
            "TMP": str(sys_tmp),
            "TMPDIR": str(sys_tmp),
        }
    )
    t0 = time.perf_counter()
    rc, _, _ = safe_subprocess_run(
        cmd=cmd, cwd=str(sandbox_dir), timeout=timeout_sec, env=env, replace_env=True
    )
    return rc, round(time.perf_counter() - t0, 4)


def _run_pytest_fail_fast(
    sandbox_dir: Path, test_targets: Sequence[str], basetemp_dir: Path, timeout_sec: float
) -> Tuple[int, float]:
    return _run_sandbox_pytest_cmd(
        sandbox_dir, test_targets, basetemp_dir, timeout_sec, ("-x", "-q")
    )


_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "MutantSpec": ("_internal.builder_mutation_gate.audit_mode", "MutantSpec"),
    "SharedBaseNVMeWorkerPool": (
        "_internal.builder_mutation_gate.audit_mode",
        "SharedBaseNVMeWorkerPool",
    ),
    "find_touched_functions": (
        "_internal.builder_mutation_gate.audit_mode",
        "find_touched_functions",
    ),
    "generate_audit_mutants": (
        "_internal.builder_mutation_gate.audit_mode",
        "generate_audit_mutants",
    ),
    "generate_differential_mutants": (
        "_internal.builder_mutation_gate.audit_mode",
        "generate_differential_mutants",
    ),
    "run_full_module_audit": (
        "_internal.builder_mutation_gate.audit_mode",
        "run_full_module_audit",
    ),
    "run_multi_module_audit": (
        "_internal.builder_mutation_gate.audit_mode",
        "run_multi_module_audit",
    ),
    "_has_pkg_submod_ref": (
        "_internal.builder_mutation_gate.value_matrix",
        "_has_pkg_submod_ref",
    ),
    "_has_stem_ref": ("_internal.builder_mutation_gate.value_matrix", "_has_stem_ref"),
    "_pick_direct_pool": ("_internal.builder_mutation_gate.value_matrix", "_pick_direct_pool"),
    "merge_diff_aware_candidates": (
        "_internal.builder_mutation_gate.value_matrix",
        "merge_diff_aware_candidates",
    ),
    "order_diff_aware_tests": (
        "_internal.builder_mutation_gate.value_matrix",
        "order_diff_aware_tests",
    ),
    "run_mutation_gate": ("_internal.builder_mutation_gate.value_matrix", "run_mutation_gate"),
    "select_diff_aware_tests": (
        "_internal.builder_mutation_gate.value_matrix",
        "select_diff_aware_tests",
    ),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_EXPORT_MAP:
        mod_name, attr_name = _LAZY_EXPORT_MAP[name]
        val = getattr(importlib.import_module(mod_name), attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


__all__ = [
    "MutantOutcome",
    "MutantSpec",
    "MutationGateReport",
    "SharedBaseNVMeWorkerPool",
    "find_touched_functions",
    "generate_audit_mutants",
    "generate_differential_mutants",
    "merge_diff_aware_candidates",
    "order_diff_aware_tests",
    "run_full_module_audit",
    "run_multi_module_audit",
    "run_mutation_gate",
    "select_diff_aware_tests",
    "select_hotspot_functions",
]
