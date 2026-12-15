# -*- coding: utf-8 -*-
"""Valutatore invarianti zero-exec ADR (forbid_import, forbid_path, require_file, max_loc) e CLI pure-stdlib (-I -S)."""

from __future__ import annotations

import argparse
import ast
from fnmatch import fnmatch
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.adr_engine.chain_and_prompt import (
    _is_reparse_or_link,
    _parse_supersedes,
    _read_effective_decisions,
    _safe_rel_posix,
    adr_epoch8,
    build_adr_entry_markdown,
    sanitize_adr_for_prompt,
    verify_decisions_chain,
)

_INV_TYPES = frozenset({"forbid_import", "forbid_path", "require_file", "max_loc"})
_LANE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_GLOB_TOK_RE = re.compile(r"\*\*/|\*\*|\*|\?")
_GLOB_TOK_MAP = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
_SKIP_PARTS = frozenset({"__pycache__", ".git", ".pytest_cache", ".staging", "node_modules", ".next"})
_AstCacheEntry = Tuple[Optional[ast.AST], Optional[SyntaxError]]


def _glob_match(rel_posix: str, pattern: str) -> bool:
    rel_n, pat_n = rel_posix.replace("\\", "/").strip("/"), pattern.replace("\\", "/").strip("/")
    out, pos = ["^"], 0
    for m in _GLOB_TOK_RE.finditer(pat_n):
        if m.start() > pos:
            out.append(re.escape(pat_n[pos:m.start()]))
        out.append(_GLOB_TOK_MAP[m.group(0)])
        pos = m.end()
    if pos < len(pat_n):
        out.append(re.escape(pat_n[pos:]))
    return bool(re.match("".join(out) + "$", rel_n))


def _scandir_sorted(cur_dir: Path) -> List[os.DirEntry[str]]:
    try:
        with os.scandir(cur_dir) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _is_deleted_rel(rel: str, deleted: set) -> bool:
    rl = rel.lower()
    return rl in deleted or any(rl.startswith(f"{d}/") for d in deleted)


def _should_skip_scan_entry(
    entry: os.DirEntry[str], prefix: str, skip_lanes: bool, is_staging: bool,
) -> bool:
    name = entry.name
    return (
        name in _SKIP_PARTS
        or (skip_lanes and prefix == "" and name == "lanes")
        or (is_staging and name == ".deleted_files.json")
        or _is_reparse_or_link(entry)
    )


def _enqueue_or_collect_entry(
    entry: os.DirEntry[str], prefix: str, deleted: set, skip_lanes: bool,
    stack: List[Tuple[Path, str]], files: Dict[str, Tuple[Path, Optional[str]]],
    is_staging: bool = False,
) -> None:
    if _should_skip_scan_entry(entry, prefix, skip_lanes, is_staging):
        return
    rel = f"{prefix}{entry.name}"
    if entry.is_dir(follow_symlinks=False):
        if not _is_deleted_rel(rel, deleted):
            stack.append((Path(entry.path), f"{rel}/"))
    elif entry.is_file(follow_symlinks=False) and not _is_deleted_rel(rel, deleted):
        files[rel] = (Path(entry.path), None)


def _scan_dir_into_map(
    base_dir: Path, deleted: set, files: Dict[str, Tuple[Path, Optional[str]]],
    *, skip_lanes: bool = False, is_staging: bool = False,
) -> None:
    if not base_dir.is_dir() or _is_reparse_or_link(base_dir):
        return
    stack: List[Tuple[Path, str]] = [(base_dir.resolve(), "")]
    while stack:
        cur_dir, prefix = stack.pop()
        for entry in _scandir_sorted(cur_dir):
            _enqueue_or_collect_entry(entry, prefix, deleted, skip_lanes, stack, files, is_staging=is_staging)


def _collect_repo_files(
    repo_root: Path, overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]] = None,
) -> Dict[str, Tuple[Path, Optional[str]]]:
    root = overlay_ctx[0].resolve() if overlay_ctx else Path(repo_root).resolve()
    stg = overlay_ctx[1].resolve() if overlay_ctx else None
    deleted = {n.lower() for x in (overlay_ctx[2] if overlay_ctx else ()) if (n := _safe_rel_posix(x))}
    files: Dict[str, Tuple[Path, Optional[str]]] = {}
    _scan_dir_into_map(root, deleted, files, skip_lanes=False)
    if stg is not None:
        _scan_dir_into_map(stg, deleted, files, skip_lanes=True, is_staging=True)
    return files


def _build_py_map(
    repo_root: Path, files_map: Dict[str, Tuple[Path, Optional[str]]],
    py_items: Optional[Sequence[Tuple[Path, str, str]]],
) -> Dict[str, str]:
    py_texts: Dict[str, str] = {}
    if py_items is not None:
        root_res = Path(repo_root).resolve()
        for py_path, _pre, code in py_items:
            p_res = Path(py_path).resolve()
            rel = p_res.relative_to(root_res).as_posix() if p_res.is_relative_to(root_res) else p_res.name
            if rel.startswith(".staging/lanes/"):
                parts = rel.split("/", 3)
                rel = parts[3] if len(parts) == 4 else rel
            elif rel.startswith(".staging/"):
                rel = rel[len(".staging/"):]
            py_texts[rel] = code
    for rel, (fp, _) in files_map.items():
        if rel.endswith(".py") and rel not in py_texts:
            py_texts[rel] = fp.read_text(encoding="utf-8-sig", errors="replace")
    return py_texts


def _inv_err(adr_id: str, msg: str, *, file_path: str = "DECISIONS.md", line: int = 1) -> Dict[str, Any]:
    return {"rule_id": "ADR-INVARIANT", "file_path": file_path, "line_number": line, "severity": "HIGH", "message": f"{adr_id}: {msg}"}


def _parse_py_entry(code: str, rel: str, ast_cache: Optional[Dict[str, _AstCacheEntry]] = None) -> _AstCacheEntry:
    if ast_cache is not None and rel in ast_cache:
        return ast_cache[rel]
    try:
        res: _AstCacheEntry = (ast.parse(code, filename=rel), None)
    except SyntaxError as exc:
        res = (None, exc)
    if ast_cache is not None:
        ast_cache[rel] = res
    return res


def _extract_call_import_targets(node: ast.Call) -> List[str]:
    fn = node.func
    is_imp = (isinstance(fn, ast.Name) and fn.id in ("__import__", "import_module")) or (isinstance(fn, ast.Attribute) and fn.attr == "import_module")
    if not is_imp:
        return []
    arg0 = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "name"), None)
    return [arg0.value.strip()] if (isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value.strip()) else []


def _find_forbidden_import_in_tree(tree: ast.AST, mod_name: str) -> Optional[int]:
    for node in ast.walk(tree):
        names: List[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            names = ([base] if base else []) + [f"{base}.{a.name}" if base else a.name for a in node.names]
        elif isinstance(node, ast.Call):
            names = _extract_call_import_targets(node)
        if any(fnmatch(n, mod_name) or n.startswith(f"{mod_name}.") for n in names if n):
            return int(getattr(node, "lineno", 1))
    return None


def _find_forbidden_import_line(code: str, rel: str, mod_name: str) -> Optional[int]:
    tree, _syn = _parse_py_entry(code, rel)
    return _find_forbidden_import_in_tree(tree, mod_name) if tree is not None else None


def _check_single_forbid_import(
    adr_id: str, mod_name: str, rel: str, code: str, ast_cache: Optional[Dict[str, _AstCacheEntry]],
) -> Optional[Dict[str, Any]]:
    tree, syn_err = _parse_py_entry(code, rel, ast_cache)
    if syn_err is not None:
        return _inv_err(adr_id, f"SyntaxError impedisce verifica forbid_import '{mod_name}': {syn_err.msg}", file_path=rel, line=int(getattr(syn_err, "lineno", None) or 1))
    if tree is not None and (ln := _find_forbidden_import_in_tree(tree, mod_name)) is not None:
        return _inv_err(adr_id, f"vieta import '{mod_name}'", file_path=rel, line=ln)
    return None


def _check_forbid_import(
    adr_id: str, inv: Mapping[str, Any], py_texts: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]] = None,
) -> List[Dict[str, Any]]:
    mod_name, scope_glob = str(inv.get("module") or "").strip(), _safe_rel_posix(inv.get("scope_glob") or "scripts/**")
    if not mod_name or scope_glob is None:
        return [_inv_err(adr_id, "forbid_import invalido")]
    return [
        err for rel, code in sorted(py_texts.items())
        if _glob_match(rel, scope_glob)
        and (err := _check_single_forbid_import(adr_id, mod_name, rel, code, ast_cache)) is not None
    ]


def _parse_max_loc_bounds(inv: Mapping[str, Any]) -> Optional[Tuple[str, int]]:
    scope_g = _safe_rel_posix(inv.get("scope_glob") or inv.get("glob") or "scripts/**/*.py")
    raw_limit = inv["limit"] if "limit" in inv else inv.get("max", 600)
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError):
        return None
    return (scope_g, limit) if (scope_g is not None and limit >= 1) else None


def _check_max_loc(
    adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]], py_texts: Dict[str, str],
) -> List[Dict[str, Any]]:
    if (bounds := _parse_max_loc_bounds(inv)) is None:
        return [_inv_err(adr_id, "max_loc invalido")]
    scope_g, limit = bounds
    return [
        _inv_err(adr_id, f"limite max_loc={limit} superato ({loc})", file_path=rel, line=loc)
        for rel in sorted(set(py_texts) | set(files_map))
        if _glob_match(rel, scope_g)
        and (loc := len((py_texts[rel] if rel in py_texts else files_map[rel][0].read_text(encoding="utf-8-sig", errors="replace")).splitlines())) > limit
    ]


def _check_forbid_path(adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]]) -> List[Dict[str, Any]]:
    if (pat := _safe_rel_posix(inv.get("pattern"))) is None:
        return [_inv_err(adr_id, "forbid_path non confinato")]
    return [_inv_err(adr_id, f"vieta path '{pat}'", file_path=rel) for rel in sorted(files_map) if _glob_match(rel, pat)]


def _check_require_file(adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]]) -> List[Dict[str, Any]]:
    if (req := _safe_rel_posix(inv.get("path"))) is None:
        return [_inv_err(adr_id, "require_file non confinato")]
    return [] if req in files_map else [_inv_err(adr_id, f"richiede file '{req}'", file_path=req)]


def _check_single_invariant(
    adr_id: str, inv: Mapping[str, Any], files_map: Dict[str, Tuple[Path, Optional[str]]],
    py_texts: Dict[str, str], ast_cache: Optional[Dict[str, _AstCacheEntry]] = None,
) -> List[Dict[str, Any]]:
    itype = str(inv.get("type") or "").strip()
    if itype not in _INV_TYPES:
        return [_inv_err(adr_id, f"invariante non supportato '{itype}'")]
    if itype == "forbid_import":
        return _check_forbid_import(adr_id, inv, py_texts, ast_cache)
    if itype == "forbid_path":
        return _check_forbid_path(adr_id, inv, files_map)
    if itype == "require_file":
        return _check_require_file(adr_id, inv, files_map)
    return _check_max_loc(adr_id, inv, files_map, py_texts)


def evaluate_adr_invariants(
    repo_root: Union[str, Path], *, py_items: Optional[Sequence[Tuple[Path, str, str]]] = None,
    overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]] = None,
) -> List[Dict[str, Any]]:
    """Valuta i 4 invarianti zero-exec su tutti gli ADR ACCEPTED non superseded in Single-Pass AST."""
    dec_text, dec_rel = _read_effective_decisions(Path(repo_root), overlay_ctx=overlay_ctx)
    if dec_text is None:
        return []
    chain = verify_decisions_chain(dec_text)
    if not chain["valid"]:
        return [{"rule_id": "ADR-CHAIN-INVALID", "file_path": dec_rel, "line_number": 1, "severity": "HIGH", "message": err} for err in chain["errors"]]
    superseded = {sid for e in chain["entries"] if e["status"] == "ACCEPTED" for sid in e["supersedes_list"]}
    active = [e for e in chain["entries"] if e["status"] == "ACCEPTED" and e["adr_id"] not in superseded and e["invariants"]]
    if not active:
        return []
    files_map = _collect_repo_files(Path(repo_root), overlay_ctx=overlay_ctx)
    py_texts = _build_py_map(Path(repo_root), files_map, py_items)
    ast_cache: Dict[str, _AstCacheEntry] = {}
    out: List[Dict[str, Any]] = []
    for ent in active:
        for inv in ent["invariants"]:
            out.extend(_check_single_invariant(ent["adr_id"], inv, files_map, py_texts, ast_cache))
    return out


def _parse_cli_invariants(raw_invs: Sequence[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for raw in raw_invs:
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("--invariant deve essere un oggetto JSON.")
        out.append(obj)
    return out


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="NK Hub Dual-Track ADR Engine CLI")
    for flg in ("--verify", "--check-invariants", "--epoch", "--sanitize", "--append", "--json"):
        p.add_argument(flg, action="store_true")
    for flg, kw in (("--root", {"default": "."}), ("--lane-id", {"default": None}), ("--id", {"dest": "adr_id", "default": None}), ("--title", {"default": ""}), ("--status", {"default": "ACCEPTED"}), ("--decision", {"default": ""}), ("--supersedes", {"default": ""}), ("--invariant", {"action": "append", "default": []})):
        p.add_argument(flg, **kw)
    return p


def _dispatch_cli(args: argparse.Namespace, root: Path, overlay_ctx: Any) -> Tuple[Dict[str, Any], int]:
    dec_text, _ = _read_effective_decisions(root, overlay_ctx=overlay_ctx)
    if args.epoch:
        res_ep = adr_epoch8(root, decisions_text=dec_text or "")
        return {"passed": True, "epoch8": res_ep, "has_decisions": dec_text is not None}, 0
    if args.sanitize:
        return {"passed": True, "sanitized": sanitize_adr_for_prompt(dec_text or "")}, 0
    if args.append:
        invs = _parse_cli_invariants(args.invariant)
        sec, sha = build_adr_entry_markdown(dec_text or "", title=args.title or "Decision", decision=args.decision or "Accepted.", status=args.status, supersedes=_parse_supersedes(args.supersedes), invariants=invs, adr_id=args.adr_id)
        return {"passed": True, "event_sha256": sha, "markdown": sec}, 0
    chain = verify_decisions_chain(dec_text or "")
    viols = evaluate_adr_invariants(root, overlay_ctx=overlay_ctx) if args.check_invariants else []
    passed = bool(chain["valid"]) and (len(viols) == 0)
    return {"passed": passed, "chain_valid": chain["valid"], "count": chain["count"], "epoch8": chain["epoch8"], "errors": chain["errors"], "violations": viols}, (0 if passed else 2)


def _validate_adr_lane_id(raw_lane: str) -> str:
    clean = str(raw_lane or "").strip()
    if not clean or ".." in clean or "/" in clean or "\\" in clean or ":" in clean or not _LANE_ID_RE.fullmatch(clean):
        raise ValueError(f"lane_id non valido: {raw_lane!r}")
    return clean


def _load_lane_deleted(lane_dir: Path) -> Tuple[str, ...]:
    tomb = lane_dir / ".deleted_files.json"
    if not tomb.exists():
        return ()
    if _is_reparse_or_link(tomb) or not tomb.is_file():
        raise ValueError(f"Manifest .deleted_files.json non valido: {tomb}")
    raw = json.loads(tomb.read_text(encoding="utf-8-sig"))
    items = raw if isinstance(raw, list) else (raw.get("deleted_files") if isinstance(raw, dict) and isinstance(raw.get("deleted_files"), list) else None)
    if items is None or not all(isinstance(x, str) for x in items):
        raise ValueError("Formato .deleted_files.json non valido")
    return tuple(n for x in items if (n := _safe_rel_posix(x)))


def _run_cli_main(args: Any) -> Tuple[Dict[str, Any], int]:
    """Valida root/lane_id ed esegue il dispatch CLI ADR catturando errori di I/O o schema."""
    root = Path(args.root).resolve()
    if not root.exists() or not root.is_dir():
        return {"passed": False, "error": f"root_not_directory: {root}"}, 2
    try:
        overlay_ctx = None
        if args.lane_id is not None:
            lane_dir = root / ".staging" / "lanes" / _validate_adr_lane_id(args.lane_id)
            overlay_ctx = (root, lane_dir, _load_lane_deleted(lane_dir))
        return _dispatch_cli(args, root, overlay_ctx)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        return {"passed": False, "error": str(exc)}, 2


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entrypoint CLI pure-stdlib per Dual-Track ADR Engine."""
    args = _build_parser().parse_args(argv)
    payload, rc = _run_cli_main(args)
    print(json.dumps(payload, indent=(2 if args.json else None), ensure_ascii=False))
    return rc
