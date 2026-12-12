#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Motore Dual-Track ADR + RSI pure-stdlib (-I -S) per NK Hub (Core ABI: 1.0.0-Generation).
Modulo: scripts/adr_engine.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
from fnmatch import fnmatch
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

__nk_domain__: str = "DOM-01"
__nk_role__: str = "engine"
__nk_facade__: str = "adr_engine"

_CLI_FLAGS: Tuple[str, ...] = (
    "--verify", "--check-invariants", "--epoch", "--sanitize", "--append",
    "--root", "--lane-id", "--id", "--title", "--status", "--decision",
    "--supersedes", "--invariant", "--json",
)
GENESIS_SHA256: str = "0" * 64
_ADR_HEADER_RE = re.compile(r"^##\s+(ADR-\d{4}):\s+(.+?)\s*$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_INV_TYPES = frozenset({"forbid_import", "forbid_path", "require_file", "max_loc"})
_TAG_OR_COMMENT_RE = re.compile(r"<!--|-->|</?[A-Za-z][^>]*>")
_TAG_BLOCK_START = 0xE0000
_TAG_BLOCK_END = 0xE007F
_SKIP_PARTS = frozenset({"__pycache__", ".git", ".pytest_cache", ".staging", "node_modules", ".next"})
_META_KEYS = ("status", "date", "supersedes", "invariants", "prev_event_sha256", "event_sha256")
_AstCacheEntry = Tuple[Optional[ast.AST], Optional[SyntaxError]]


def _norm_eol(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def _safe_rel_posix(raw: Any) -> Optional[str]:
    clean = str(raw or "").strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return None
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") or p.endswith((".", " ")) for p in parts):
        return None
    return "/".join(parts)


def compute_adr_event_sha256(
    adr_id: str, title: str, status: str, date: str, supersedes: Sequence[str],
    invariants: Sequence[Mapping[str, Any]], prev_event_sha256: str, body: str,
) -> str:
    """Calcola lo SHA-256 canonico 64-hex dell'evento ADR."""
    payload = {
        "adr_id": str(adr_id).strip(), "title": str(title).strip(), "status": str(status).strip().upper(),
        "date": str(date).strip(), "supersedes": list(supersedes), "invariants": [dict(i) for i in invariants],
        "prev_event_sha256": str(prev_event_sha256).strip().lower(), "body": _norm_eol(body).strip(),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _parse_supersedes(raw: str) -> List[str]:
    txt = (raw or "").strip()
    if not txt or txt.lower() in ("none", "null", "[]"):
        return []
    return [tok.strip().upper() for tok in txt.split(",") if tok.strip()]


def _parse_meta_fields(lines: List[str], idx: int, adr_id: str) -> Tuple[Dict[str, str], int]:
    meta: Dict[str, str] = {}
    j = idx
    while j < len(lines) and not _ADR_HEADER_RE.match(lines[j]):
        s = lines[j].strip()
        if s.startswith("- ") and ":" in s[2:]:
            k, v = s[2:].split(":", 1)
            key = k.strip().lower()
            if key in _META_KEYS:
                meta[key] = v.strip()
                j += 1
                continue
        if not s and not meta:
            j += 1
            continue
        break
    missing = [k for k in _META_KEYS if k not in meta]
    if missing:
        raise ValueError(f"Metadati ADR mancanti in {adr_id}: {missing}")
    return meta, j


def _parse_single_section(lines: List[str], header_idx: int) -> Tuple[Dict[str, Any], int]:
    m = _ADR_HEADER_RE.match(lines[header_idx])
    assert m is not None
    adr_id, title = m.group(1), m.group(2).strip()
    meta, body_start = _parse_meta_fields(lines, header_idx + 1, adr_id)
    j = body_start
    while j < len(lines) and not _ADR_HEADER_RE.match(lines[j]):
        j += 1
    try:
        invs = json.loads(meta["invariants"])
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON invariants invalido in {adr_id}: {exc}") from exc
    if not isinstance(invs, list) or not all(isinstance(x, dict) for x in invs):
        raise ValueError(f"invariants deve essere una lista di oggetti in {adr_id}")
    body = "\n".join(lines[body_start:j]).strip()
    entry = {
        "adr_id": adr_id, "title": title, "status": meta["status"].strip().upper(),
        "date": meta["date"].strip(), "supersedes_list": _parse_supersedes(meta["supersedes"]),
        "invariants": invs, "prev_event_sha256": meta["prev_event_sha256"].strip().lower(),
        "event_sha256": meta["event_sha256"].strip().lower(), "body": body,
        "start_line": header_idx + 1, "raw_section": "\n".join(lines[header_idx:j]).strip(),
    }
    return entry, j


def parse_decisions_md(text: str) -> List[Dict[str, Any]]:
    """Analizza le sezioni ADR-NNNN da DECISIONS.md fallendo su metadati corrotti."""
    lines = _norm_eol(text).split("\n")
    entries: List[Dict[str, Any]] = []
    i = 0
    while i < len(lines):
        if _ADR_HEADER_RE.match(lines[i]):
            entry, i = _parse_single_section(lines, i)
            entries.append(entry)
        else:
            i += 1
    return entries


def verify_decisions_chain(text: str) -> Dict[str, Any]:
    """Verifica ID sequenziali ADR-NNNN, prev_event_sha256 e event_sha256."""
    norm = _norm_eol(text).strip()
    if not norm:
        return {"valid": True, "count": 0, "head_sha256": GENESIS_SHA256, "epoch8": GENESIS_SHA256[:8], "errors": [], "entries": []}
    try:
        entries = parse_decisions_md(norm)
    except ValueError as exc:
        return {"valid": False, "count": 0, "head_sha256": GENESIS_SHA256, "epoch8": GENESIS_SHA256[:8], "errors": [str(exc)], "entries": []}
    errors: List[str] = []
    prev_sha = GENESIS_SHA256
    for idx, ent in enumerate(entries, start=1):
        exp_id = f"ADR-{idx:04d}"
        if ent["adr_id"] != exp_id:
            errors.append(f"Sequenza ADR non valida: atteso {exp_id}, trovato {ent['adr_id']}")
        if not _HEX64_RE.fullmatch(ent["prev_event_sha256"]) or ent["prev_event_sha256"] != prev_sha:
            errors.append(f"prev_event_sha256 non valido in {ent['adr_id']}")
        recomp = compute_adr_event_sha256(
            ent["adr_id"], ent["title"], ent["status"], ent["date"],
            ent["supersedes_list"], ent["invariants"], ent["prev_event_sha256"], ent["body"],
        )
        if not _HEX64_RE.fullmatch(ent["event_sha256"]) or ent["event_sha256"] != recomp:
            errors.append(f"event_sha256 tamper/mismatch in {ent['adr_id']}")
        prev_sha = ent["event_sha256"]
    return {
        "valid": len(errors) == 0, "count": len(entries), "head_sha256": prev_sha,
        "epoch8": prev_sha[:8], "errors": errors, "entries": entries,
    }


def _prefix_append_only_ok(prod_text: str, staged_text: str) -> bool:
    prod_prefix = _norm_eol(prod_text).rstrip()
    if not prod_prefix:
        return True
    stg_norm = _norm_eol(staged_text)
    return stg_norm.startswith(prod_prefix) and (len(stg_norm) == len(prod_prefix) or stg_norm[len(prod_prefix)] == "\n")


def _new_entries_touch_invariants(prod_entries: Sequence[Dict[str, Any]], new_entries: Sequence[Dict[str, Any]]) -> bool:
    inv_ids = {e["adr_id"] for e in prod_entries if e["invariants"]}
    if any(bool(e["invariants"]) for e in new_entries):
        return True
    return any(sid in inv_ids for e in new_entries for sid in e["supersedes_list"])


def verify_append_only_transition(prod_text: str, staged_text: str) -> Dict[str, Any]:
    """Verifica transizione append-only immutabile e classificazione anti-bypass A8 (I11/I12)."""
    stg_res, prod_res = verify_decisions_chain(staged_text), verify_decisions_chain(prod_text)
    errors = list(stg_res["errors"]) + ([f"prod:{e}" for e in prod_res["errors"]] if not prod_res["valid"] else [])
    append_only = _prefix_append_only_ok(prod_text, staged_text)
    if not append_only:
        errors.append("Prefisso append-only di DECISIONS.md modificato o troncato")
    new_entries = stg_res["entries"][len(prod_res["entries"]):] if append_only else []
    touches_inv = _new_entries_touch_invariants(prod_res["entries"], new_entries)
    valid = (len(errors) == 0) and stg_res["valid"]
    tier_a_ok = bool(valid and append_only and len(new_entries) >= 1 and not touches_inv)
    return {
        "valid": valid, "append_only": append_only, "new_count": len(new_entries),
        "touches_invariants": touches_inv, "tier_a_eligible": tier_a_ok,
        "head_sha256": stg_res["head_sha256"], "errors": errors,
    }


def _read_effective_decisions(repo_root: Path, overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]] = None) -> Tuple[Optional[str], str]:
    if overlay_ctx is not None:
        prod_root, stage_root, deleted_norm = overlay_ctx
        if "decisions.md" in {str(x).lower().lstrip("/") for x in deleted_norm}:
            return None, "DECISIONS.md"
        stg_f = stage_root / "DECISIONS.md"
        if stg_f.is_file():
            return stg_f.read_text(encoding="utf-8-sig", errors="replace"), "DECISIONS.md"
        prod_f = prod_root / "DECISIONS.md"
        return (prod_f.read_text(encoding="utf-8-sig", errors="replace"), "DECISIONS.md") if prod_f.is_file() else (None, "DECISIONS.md")
    dec_f = Path(repo_root) / "DECISIONS.md"
    return (dec_f.read_text(encoding="utf-8-sig", errors="replace"), "DECISIONS.md") if dec_f.is_file() else (None, "DECISIONS.md")


def adr_epoch8(repo_root: Union[str, Path], decisions_text: Optional[str] = None) -> str:
    """Restituisce i primi 8 char hex dello head event_sha256 (o 00000000)."""
    text = decisions_text if decisions_text is not None else (_read_effective_decisions(Path(repo_root))[0] or "")
    res = verify_decisions_chain(text)
    return str(res["epoch8"]) if res["valid"] and res["count"] > 0 else GENESIS_SHA256[:8]


def format_clade_with_adr_epoch(clade_id: str, repo_root: Union[str, Path]) -> str:
    """Appende @adr_epoch8 al clade_id solo quando DECISIONS.md esiste in repo_root."""
    base = str(clade_id or "default").strip() or "default"
    if not (Path(repo_root) / "DECISIONS.md").is_file() or re.search(r"@[0-9a-f]{8}$", base):
        return base
    return f"{base}@{adr_epoch8(repo_root)}"


def build_adr_entry_markdown(
    existing_text: str, *, title: str, decision: str, status: str = "ACCEPTED",
    supersedes: Sequence[str] = (), invariants: Sequence[Mapping[str, Any]] = (),
    date: Optional[str] = None, adr_id: Optional[str] = None,
) -> Tuple[str, str]:
    """Costruisce un nuovo blocco ADR hash-chained a partire da existing_text."""
    chain = verify_decisions_chain(existing_text)
    if not chain["valid"]:
        raise ValueError(f"Catena ADR esistente invalida: {chain['errors']}")
    next_id = adr_id or f"ADR-{chain['count'] + 1:04d}"
    eff_date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sup_list = [s.strip().upper() for s in supersedes if str(s).strip()]
    inv_list = [dict(i) for i in invariants]
    prev_sha = chain["head_sha256"]
    ev_sha = compute_adr_event_sha256(next_id, title, status, eff_date, sup_list, inv_list, prev_sha, decision)
    sup_txt = ", ".join(sup_list) if sup_list else "none"
    inv_txt = json.dumps(inv_list, ensure_ascii=False, separators=(",", ":"))
    section = (
        f"## {next_id}: {title.strip()}\n"
        f"- status: {status.strip().upper()}\n"
        f"- date: {eff_date}\n"
        f"- supersedes: {sup_txt}\n"
        f"- invariants: {inv_txt}\n"
        f"- prev_event_sha256: {prev_sha}\n"
        f"- event_sha256: {ev_sha}\n\n"
        f"{_norm_eol(decision).strip()}\n"
    )
    return section, ev_sha


def _glob_match(rel_posix: str, pattern: str) -> bool:
    norm_r, norm_p = rel_posix.strip("/"), pattern.strip("/")
    if norm_p.endswith("/**"):
        return norm_r.startswith(norm_p[:-3] + "/")
    if "/**/" in norm_p:
        return fnmatch(norm_r, norm_p) or fnmatch(norm_r, norm_p.replace("/**/", "/"))
    return fnmatch(norm_r, norm_p)


def _scandir_sorted(cur_dir: Path) -> List[os.DirEntry[str]]:
    try:
        with os.scandir(cur_dir) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _enqueue_or_collect_entry(
    entry: os.DirEntry[str], prefix: str, deleted: set, skip_lanes: bool,
    stack: List[Tuple[Path, str]], files: Dict[str, Tuple[Path, Optional[str]]],
) -> None:
    name = entry.name
    if name in _SKIP_PARTS or (skip_lanes and name == "lanes") or entry.is_symlink():
        return
    rel = f"{prefix}{name}"
    if entry.is_dir(follow_symlinks=False):
        stack.append((Path(entry.path), f"{rel}/"))
    elif entry.is_file(follow_symlinks=False) and rel.lower() not in deleted:
        files[rel] = (Path(entry.path), None)


def _scan_dir_into_map(base_dir: Path, deleted: set, files: Dict[str, Tuple[Path, Optional[str]]], *, skip_lanes: bool = False) -> None:
    if not base_dir.is_dir():
        return
    stack: List[Tuple[Path, str]] = [(base_dir.resolve(), "")]
    while stack:
        cur_dir, prefix = stack.pop()
        for entry in _scandir_sorted(cur_dir):
            _enqueue_or_collect_entry(entry, prefix, deleted, skip_lanes, stack, files)


def _collect_repo_files(
    repo_root: Path, overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]] = None,
) -> Dict[str, Tuple[Path, Optional[str]]]:
    root = overlay_ctx[0].resolve() if overlay_ctx else Path(repo_root).resolve()
    stg = overlay_ctx[1].resolve() if overlay_ctx else None
    deleted = {str(x).lower().lstrip("/") for x in (overlay_ctx[2] if overlay_ctx else ())}
    files: Dict[str, Tuple[Path, Optional[str]]] = {}
    _scan_dir_into_map(root, deleted, files, skip_lanes=False)
    if stg is not None:
        _scan_dir_into_map(stg, deleted, files, skip_lanes=True)
    return files


def _build_py_map(repo_root: Path, files_map: Dict[str, Tuple[Path, Optional[str]]], py_items: Optional[Sequence[Tuple[Path, str, str]]]) -> Dict[str, str]:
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


def _find_forbidden_import_in_tree(tree: ast.AST, mod_name: str) -> Optional[int]:
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        if any(n == mod_name or n.startswith(f"{mod_name}.") for n in names):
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


def _check_max_loc(adr_id: str, inv: Mapping[str, Any], py_texts: Dict[str, str]) -> List[Dict[str, Any]]:
    if (bounds := _parse_max_loc_bounds(inv)) is None:
        return [_inv_err(adr_id, "max_loc invalido")]
    scope_g, limit = bounds
    return [_inv_err(adr_id, f"limite max_loc={limit} superato ({loc})", file_path=rel, line=loc) for rel, code in sorted(py_texts.items()) if _glob_match(rel, scope_g) and (loc := len(code.splitlines())) > limit]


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
    return _check_max_loc(adr_id, inv, py_texts)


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


def sanitize_adr_for_prompt(text: str) -> str:
    """5-layer Stored Prompt Injection shield su contenuti ADR (Cf/Tags, NFKC, html x2, tag/comment, envelope)."""
    stripped = "".join(
        ch for ch in (text or "")
        if unicodedata.category(ch) != "Cf" and not (_TAG_BLOCK_START <= ord(ch) <= _TAG_BLOCK_END)
    )
    norm = unicodedata.normalize("NFKC", stripped)
    unescaped = html.unescape(html.unescape(norm))
    neutral = _TAG_OR_COMMENT_RE.sub(lambda m: m.group(0).replace("<", "[LT]").replace(">", "[GT]"), unescaped)
    digest = hashlib.sha256(neutral.encode("utf-8")).hexdigest()
    return f'<adr_passive_data sha256="{digest}" untrusted_data="true">\n{neutral}\n</adr_passive_data>'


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
    p.add_argument("--verify", action="store_true", help="Verifica hash-chain DECISIONS.md")
    p.add_argument("--check-invariants", action="store_true", help="Valuta i 4 invarianti G_hard ADR")
    p.add_argument("--epoch", action="store_true", help="Restituisce adr_epoch8 corrente")
    p.add_argument("--sanitize", action="store_true", help="Restituisce DECISIONS.md sanitizzato a 5 layer")
    p.add_argument("--append", action="store_true", help="Genera una sezione ADR hash-chained (non scrive prod)")
    p.add_argument("--root", type=str, default="NK_Hub", help="Radice repository")
    p.add_argument("--lane-id", type=str, default=None, help="Lane staging opzionale")
    p.add_argument("--id", dest="adr_id", type=str, default=None, help="ID ADR esplicito")
    p.add_argument("--title", type=str, default="", help="Titolo ADR")
    p.add_argument("--status", type=str, default="ACCEPTED", help="Stato ADR")
    p.add_argument("--decision", type=str, default="", help="Corpo decisione ADR")
    p.add_argument("--supersedes", type=str, default="", help="Lista separata da virgole ADR superseded")
    p.add_argument("--invariant", action="append", default=[], help="Invariante JSON (ripetibile)")
    p.add_argument("--json", action="store_true", help="Output JSON")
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


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entrypoint CLI pure-stdlib per Dual-Track ADR Engine."""
    args = _build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    overlay_ctx = (root, root / ".staging" / "lanes" / args.lane_id, ()) if args.lane_id else None
    try:
        payload, rc = _dispatch_cli(args, root, overlay_ctx)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        payload, rc = {"passed": False, "error": str(exc)}, 2
    print(json.dumps(payload, indent=2, ensure_ascii=False) if args.json else json.dumps(payload, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
