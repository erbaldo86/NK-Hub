# -*- coding: utf-8 -*-
# [ROLE]: Two-hop cross-file blast-radius analyzer and M3 risk scorer for NK-Verify v7.
"""Calcolo blast radius cross-file (2-hop) e rischio M3 per NK-Verify v7."""

from __future__ import annotations

import ast
import os
import re
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Sequence, Set, Tuple

_SKIP_DIRS = frozenset(
    (
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".staging",
        ".wal",
        "dist",
        "build",
        ".next",
        "coverage",
    )
)
_JS_EXTS = frozenset((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"))
_SUPPORTED_EXTS = _JS_EXTS | {".py"}
_SENSITIVE_SEGMENTS = frozenset(
    (
        "tier_classifier",
        "hook",
        "hooks",
        "nk_hook_gate",
        "2pc",
        "win32_2pc_engine",
        "lock",
        "locks",
        "governance_lock",
        "oracle_lock",
        "lock_guard",
        "sandbox",
        "prover_sandbox",
    )
)
_GENERIC = frozenset(
    (
        "get",
        "set",
        "run",
        "main",
        "init",
        "load",
        "save",
        "read",
        "write",
        "parse",
        "build",
        "check",
        "test",
        "update",
        "create",
        "delete",
        "format",
        "start",
        "stop",
        "close",
        "open",
        "reset",
        "clear",
        "copy",
        "validate",
    )
)
_JS_DEF_RE = re.compile(
    r"(?:export\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_]\w*)|(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*="
)
_JS_IMP_RE = re.compile(r"""(?:import\s+(?:[^"']+\s+from\s+)?|require\s*\(\s*)["']([^"']+)["']""")
_IDENT_RE = re.compile(r"\b([A-Za-z_]\w*)\b")


def _norm_rel(raw: str, root: Path | None = None) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    if root is not None and Path(text).is_absolute():
        try:
            return Path(text).resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            pass
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/")


def _is_test(rel: str) -> bool:
    parts = rel.lower().split("/")
    name = parts[-1]
    return (
        "tests" in parts
        or "__tests__" in parts
        or name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
    )


def _is_sensitive_path(rel: str) -> bool:
    parts = [p.lower() for p in rel.replace("\\", "/").split("/") if p]
    if not parts:
        return False
    tokens: Set[str] = set()
    for p in parts:
        stem = p.rsplit(".", 1)[0] if "." in p else p
        tokens.add(stem)
        tokens.update(tok for tok in re.split(r"[^a-z0-9]+", stem) if tok)
    return bool(tokens & _SENSITIVE_SEGMENTS) or ("tier_classifier" in rel.lower())


def _walk_sources_checked(root: Path, max_files: int = 600) -> Tuple[Dict[str, Path], bool]:
    out: Dict[str, Path] = {}
    if not root.is_dir():
        return out, False
    for dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in sorted(dns) if d not in _SKIP_DIRS]
        for fn in sorted(fns):
            fp = Path(dp) / fn
            if fp.suffix.lower() in _SUPPORTED_EXTS:
                if len(out) >= max_files:
                    return out, True
                out[fp.relative_to(root).as_posix()] = fp
    return out, False


def _extract_py_mapper(rel: str, content: str) -> Tuple[Set[str], Set[str], Set[str]]:
    from _internal.ast_repo_mapper import SymbolType
    from _internal.ast_repo_mapper.symbol_extractor import SymbolExtractor

    ext = SymbolExtractor(rel, content.splitlines(keepends=True))
    ext.visit(ast.parse(content, filename=rel))
    defs: Set[str] = set()
    imps: Set[str] = set()
    refs: Set[str] = set()
    for node in ext.graph.nodes.values():
        if node.symbol_type == SymbolType.IMPORT:
            imps.add(node.name)
            if node.id.startswith(f"{rel}:import_") and (
                mod := node.id.split(":import_", 1)[1].rsplit(".", 1)[0]
            ):
                imps.add(mod)
        elif node.symbol_type in (
            SymbolType.FUNCTION,
            SymbolType.ASYNC_FUNCTION,
            SymbolType.CLASS,
            SymbolType.METHOD,
        ):
            defs.add(node.name)
    for called in ext.scope_calls.values():
        refs.update(called)
    return defs, imps, refs | imps


def _extract_py_fallback(content: str) -> Tuple[Set[str], Set[str], Set[str]]:
    defs: Set[str] = set()
    imps: Set[str] = set()
    refs: Set[str] = set()
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return defs, imps, refs
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs.add(node.name)
        elif isinstance(node, ast.Import):
            imps.update(al.name for al in node.names)
            refs.update(al.name.split(".")[0] for al in node.names)
        elif isinstance(node, ast.ImportFrom):
            imps.update(
                ([node.module, node.module.rsplit(".", 1)[-1]] if node.module else [])
                + [al.name for al in node.names]
            )
            refs.update(al.name for al in node.names)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, (ast.Name, ast.Attribute)):
                refs.add(node.func.id if isinstance(node.func, ast.Name) else node.func.attr)
    return defs, imps, refs


def _extract_js(content: str) -> Tuple[Set[str], Set[str], Set[str]]:
    defs = {
        m.group(1) or m.group(2) for m in _JS_DEF_RE.finditer(content) if m.group(1) or m.group(2)
    }
    return defs, {m.group(1) for m in _JS_IMP_RE.finditer(content)}, set(_IDENT_RE.findall(content))


def _index_owners(
    files: Sequence[str], defs_m: Dict[str, Set[str]]
) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]]]:
    sym_owners: Dict[str, Set[str]] = {}
    stem_owners: Dict[str, Set[str]] = {}
    for fp in files:
        if (stem := Path(fp).stem) and stem != "__init__":
            stem_owners.setdefault(stem, set()).add(fp)
        for sym in defs_m.get(fp, ()):
            if len(sym) >= 3 and sym not in _GENERIC:
                sym_owners.setdefault(sym, set()).add(fp)
    return sym_owners, stem_owners


def _imp_to_stem(imp: str) -> str:
    clean = imp.replace("\\", "/").rstrip("/")
    tail = clean.rsplit("/", 1)[-1]
    if "." in tail:
        base, ext = tail.rsplit(".", 1)
        if f".{ext.lower()}" in _SUPPORTED_EXTS:
            return base
        return ext
    return tail


def _add_caller_edges(
    caller: str,
    imps: Set[str],
    refs: Set[str],
    stem_owners: Dict[str, Set[str]],
    sym_owners: Dict[str, Set[str]],
    rev: Dict[str, Set[str]],
) -> None:
    for imp in imps:
        mod_stem = _imp_to_stem(imp)
        if not mod_stem or mod_stem.lower() in ("py", "js", "ts", "jsx", "tsx", "mjs", "cjs"):
            continue
        for tgt in stem_owners.get(mod_stem, ()):
            if tgt != caller:
                rev[tgt].add(caller)
    for sym in refs:
        owners = sym_owners.get(sym)
        if not owners or len(owners) > 3:
            continue
        for tgt in owners:
            if tgt != caller:
                rev[tgt].add(caller)


def _build_reverse_edges(
    files: Sequence[str],
    defs_m: Dict[str, Set[str]],
    imps_m: Dict[str, Set[str]],
    refs_m: Dict[str, Set[str]],
) -> Dict[str, Set[str]]:
    sym_owners, stem_owners = _index_owners(files, defs_m)
    rev: Dict[str, Set[str]] = {fp: set() for fp in files}
    for caller in files:
        _add_caller_edges(
            caller,
            imps_m.get(caller, set()),
            refs_m.get(caller, set()),
            stem_owners,
            sym_owners,
            rev,
        )
    return rev


def _classify_risk(impacted_count: int, sensitive: Sequence[str]) -> str:
    if impacted_count >= 8 or sensitive:
        return "CRITICAL"
    if impacted_count >= 4:
        return "HIGH"
    return "MEDIUM" if impacted_count >= 1 else "LOW"


def _extract_file_entry(
    rel: str, fp: Path, use_mapper: bool
) -> Tuple[Set[str], Set[str], Set[str], bool]:
    content = fp.read_text(encoding="utf-8-sig", errors="replace")
    if fp.suffix.lower() != ".py":
        d, i, r = _extract_js(content)
        return d, i, r, False
    if use_mapper:
        try:
            d, i, r = _extract_py_mapper(rel, content)
            return d, i, r, True
        except (SyntaxError, ValueError, ImportError, TypeError, AttributeError, RecursionError):
            pass
    d, i, r = _extract_py_fallback(content)
    return d, i, r, False


def _bfs_callers(
    rev: Dict[str, Set[str]], norm_changed: Sequence[str], max_depth: int
) -> Tuple[Set[str], Set[str]]:
    direct: Set[str] = set()
    transitive: Set[str] = set()
    visited: Set[str] = set(norm_changed)
    queue: deque[Tuple[str, int]] = deque((f, 0) for f in norm_changed)
    while queue:
        cur, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for caller in sorted(rev.get(cur, ())):
            if caller in visited or _is_test(caller):
                continue
            visited.add(caller)
            (direct if depth == 0 else transitive).add(caller)
            queue.append((caller, depth + 1))
    return direct, transitive


def _collect_graph_maps(
    file_map: Dict[str, Path], use_mapper: bool
) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]], Dict[str, Set[str]], bool]:
    defs_m: Dict[str, Set[str]] = {}
    imps_m: Dict[str, Set[str]] = {}
    refs_m: Dict[str, Set[str]] = {}
    used_mapper = False
    for rel, fp in file_map.items():
        try:
            d, i, r, um = _extract_file_entry(rel, fp, use_mapper)
            defs_m[rel], imps_m[rel], refs_m[rel] = d, i, r
            used_mapper = used_mapper or um
        except OSError:
            continue
    return defs_m, imps_m, refs_m, used_mapper


def _test_matches_stem(test_path: str, stem_low: str) -> bool:
    tname = Path(test_path).name.lower()
    tstem = tname.rsplit(".", 1)[0]
    if tstem in (f"test_{stem_low}", f"{stem_low}_test", f"{stem_low}.test", f"{stem_low}.spec"):
        return True
    toks = set(re.split(r"[^a-z0-9]+", tstem))
    return stem_low in toks or (len(stem_low) >= 5 and f"_{stem_low}_" in f"_{tstem}_")


def _find_related_tests(
    all_files: Sequence[str], focus: Set[str], touched: Sequence[str], refs_m: Dict[str, Set[str]]
) -> List[str]:
    stems = {Path(f).stem.lower() for f in focus if Path(f).stem and Path(f).stem != "__init__"}
    sym_flt = {s for s in touched if len(s) >= 4 and s not in _GENERIC}
    return sorted(
        {
            fp
            for fp in all_files
            if _is_test(fp)
            and (
                any(_test_matches_stem(fp, st) for st in stems)
                or bool(refs_m.get(fp, set()) & sym_flt)
            )
        }
    )


def _mapper_available() -> bool:
    try:
        import _internal.ast_repo_mapper.symbol_extractor  # noqa: F401

        return True
    except ImportError:
        return False


def compute_blast_radius(
    project_root: Path, changed_files: Sequence[str], *, max_depth: int = 2
) -> Dict[str, Any]:
    """Calcola simboli toccati, chiamanti 1/2-hop, test correlati e rischio M3."""
    root = Path(project_root)
    norm_raw = sorted({_norm_rel(f, root) for f in changed_files if _norm_rel(f, root)})
    eff_depth = max(1, int(max_depth))
    file_map, truncated = _walk_sources_checked(root)
    case_map = {k.lower(): k for k in file_map} if os.name == "nt" else {}
    norm_changed = [case_map.get(f.lower(), f) for f in norm_raw] if case_map else norm_raw
    use_mapper = _mapper_available()
    defs_m, imps_m, refs_m, used_mapper = _collect_graph_maps(file_map, use_mapper)
    direct, transitive = _bfs_callers(
        _build_reverse_edges(list(file_map), defs_m, imps_m, refs_m), norm_changed, eff_depth
    )
    touched = sorted({s for f in norm_changed for s in defs_m.get(f, ())})
    impacted = sorted(direct | transitive)
    sensitive = sorted({f for f in (*norm_changed, *impacted) if _is_sensitive_path(f)})
    return {
        "changed_files": norm_changed,
        "touched_symbols": touched,
        "direct_callers": sorted(direct),
        "transitive_callers": sorted(transitive),
        "impacted_callers": impacted,
        "related_tests": _find_related_tests(
            list(file_map), set(norm_changed) | set(impacted), touched, refs_m
        ),
        "sensitive_touches": sensitive,
        "risk_level": _classify_risk(len(impacted), sensitive),
        "max_depth": eff_depth,
        "truncated": truncated,
        "graph_engine": "symbol_extractor" if used_mapper else "ast_fallback",
    }


__all__ = [
    "compute_blast_radius",
]
