"""Scansione script scripts/ e sub-agenti nativi .agents/agents/."""

from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.ast_exports import collect_exported_class_names
from _internal.nk_common.constants import VERSION
from _internal.nk_registry_indexer.taxonomy import _EXCLUDED_SUBPROCESS_FLAGS

_WRITE_CAPABLE_AGENT_TOOLS: Set[str] = {
    "write_file",
    "edit_file",
    "run_command",
    "write_to_file",
    "replace_file_content",
}
_SUBAGENT_CAPABLE_AGENT_TOOLS: Set[str] = {"invoke_subagent", "define_subagent"}
_CANONICAL_AGENT_STR_KEYS: Set[str] = {"name", "description", "domain_id"}
_CANONICAL_AGENT_BOOL_KEYS: Set[str] = {
    "enable_write_tools",
    "enable_subagent_tools",
    "enable_mcp_tools",
}
_CLI_FLAG_RE = re.compile(r"^--[a-zA-Z0-9][a-zA-Z0-9_-]*$")


def _collect_add_argument_flags(tree: ast.AST) -> Tuple[bool, Set[str]]:
    """Estrae i flag --* dalle chiamate AST add_argument(...) nel modulo."""
    found = False
    flags: Set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func_name = (
            node.func.attr if isinstance(node.func, ast.Attribute)
            else (node.func.id if isinstance(node.func, ast.Name) else "")
        )
        if func_name != "add_argument":
            continue
        found = True
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                val = arg.value.strip()
                if val.startswith("--") and val not in _EXCLUDED_SUBPROCESS_FLAGS and _CLI_FLAG_RE.match(val):
                    flags.add(val)
    return found, flags


def _collect_internal_script_paths(script_path: Path) -> List[Path]:
    """Risolve i moduli _internal/<stem>/*.py dando priorita all'overlay rispetto a produzione."""
    if script_path.parent.name != "scripts":
        return []
    by_name: Dict[str, Path] = {}
    candidates = [script_path.parent / "_internal" / script_path.stem]
    if script_path.parent.parent.name == ".staging":
        candidates.append(script_path.parent.parent.parent / "scripts" / "_internal" / script_path.stem)
    elif script_path.parent.parent.parent.name == "lanes":
        candidates.append(script_path.parent.parent.parent.parent.parent / "scripts" / "_internal" / script_path.stem)
    for pkg_dir in candidates:
        if pkg_dir.is_dir():
            for ep in sorted(pkg_dir.glob("*.py")):
                by_name.setdefault(ep.name, ep)
    return [by_name[k] for k in sorted(by_name)]


def extract_script_metadata_impl(script_path: Path, hash_cache: Optional[Dict[Tuple[str, int, int], str]] = None, meta_cache: Optional[Dict[Tuple[str, int, int], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Estrae docstring, @domain_id, flag CLI add_argument, LOC e SHA-256 da uno script."""
    _hcache = hash_cache if hash_cache is not None else {}
    _mcache = meta_cache if meta_cache is not None else {}
    st = script_path.stat()
    cache_key = (str(script_path), st.st_mtime_ns, st.st_size)
    if st.st_size > 256 and cache_key in _mcache and "classes" in _mcache[cache_key]:
        return _mcache[cache_key]

    raw_bytes = script_path.read_bytes().replace(b"\r\n", b"\n")
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    _hcache[cache_key] = sha256_hex

    source = raw_bytes.decode("utf-8", errors="replace")
    loc = len(source.splitlines())
    byte_size = st.st_size
    description = f"Modulo operativo {script_path.name}."
    domain_id = ""
    flags: Set[str] = set()
    classes: List[str] = []

    try:
        tree = ast.parse(source, filename=script_path.name)
        classes = collect_exported_class_names(tree, script_path)
        doc = ast.get_docstring(tree)
        if doc:
            dom_match = re.search(r"@?domain_id\s*:\s*(DOM-0[1-5])", doc, re.IGNORECASE)
            if dom_match:
                domain_id = dom_match.group(1).upper()
            for doc_line in doc.splitlines():
                cleaned = doc_line.strip()
                if cleaned and not cleaned.lower().startswith(("modulo:", "@domain_id", "domain_id:")):
                    description = cleaned
                    break

        has_add_argument, facade_flags = _collect_add_argument_flags(tree)
        flags.update(facade_flags)
        if not has_add_argument:
            extra_trees: List[ast.AST] = [tree]
            for ep in _collect_internal_script_paths(script_path):
                try:
                    sub_tree = ast.parse(ep.read_text(encoding="utf-8", errors="replace"), filename=ep.name)
                    extra_trees.append(sub_tree)
                    sub_has, sub_flags = _collect_add_argument_flags(sub_tree)
                    if sub_has:
                        has_add_argument = True
                        flags.update(sub_flags)
                except Exception:
                    pass
            if not has_add_argument:
                for sub_t in extra_trees:
                    for node in ast.walk(sub_t):
                        if isinstance(node, ast.Constant) and isinstance(node.value, str):
                            val = node.value.strip()
                            if val.startswith("--") and val not in _EXCLUDED_SUBPROCESS_FLAGS and _CLI_FLAG_RE.match(val):
                                flags.add(val)
    except Exception:
        pass

    if not domain_id:
        nk_dom_match = re.search(r"__nk_domain__(?:\s*:\s*str)?\s*=\s*[\"'](DOM-0[1-5])[\"']", source[:1200], re.IGNORECASE)
        if nk_dom_match:
            domain_id = nk_dom_match.group(1).upper()
    if not domain_id:
        header_match = re.search(r"@?domain_id\s*:\s*(DOM-0[1-5])", source[:600], re.IGNORECASE)
        if header_match:
            domain_id = header_match.group(1).upper()

    res = {
        "description": description,
        "domain_id": domain_id,
        "cli_flags": sorted(flags),
        "classes": classes,
        "loc": loc,
        "bytes": byte_size,
        "sha256": sha256_hex,
    }
    _mcache[cache_key] = res
    return res


def parse_native_agent_metadata_impl(content: str) -> Dict[str, Any]:
    """Estrae frontmatter nativo, permessi derivati da tools e chiavi canoniche da agent.md."""
    meta: Dict[str, Any] = {
        "name": "",
        "description": "",
        "domain_id": "",
        "enable_write_tools": False,
        "enable_subagent_tools": False,
        "enable_mcp_tools": False,
        "tools": [],
    }

    fm_match = re.match(
        r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", content, re.DOTALL
    )
    block_to_parse = fm_match.group(1) if fm_match else content[:800]
    collecting_tools = False
    parsed_tools: List[str] = []

    for line in block_to_parse.splitlines():
        stripped_ln = line.strip()
        if collecting_tools:
            if stripped_ln.startswith("-"):
                item = stripped_ln.lstrip("-").strip().strip('"').strip("'")
                if item:
                    parsed_tools.append(item)
                continue
            collecting_tools = False
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = k.strip()
        raw_val = v.strip()
        val = raw_val.strip('"').strip("'")
        if key in _CANONICAL_AGENT_STR_KEYS:
            meta[key] = val
        elif key in _CANONICAL_AGENT_BOOL_KEYS:
            meta[key] = val.lower() in ("true", "1", "yes")
        elif key == "tools":
            if not raw_val:
                collecting_tools = True
            else:
                inner = raw_val[1:-1] if (raw_val.startswith("[") and raw_val.endswith("]")) else raw_val
                if not raw_val.startswith("[") or raw_val.endswith("]"):
                    parsed_tools.extend(
                        t.strip().strip('"').strip("'")
                        for t in inner.split(",")
                        if t.strip().strip('"').strip("'")
                    )

    if not parsed_tools:
        fm_tools_m = re.search(
            r"(?ms)^\s*tools\s*:\s*\[([^\]]*)\]", block_to_parse
        )
        if fm_tools_m:
            parsed_tools = [
                t.strip().strip('"').strip("'")
                for t in fm_tools_m.group(1).split(",")
                if t.strip().strip('"').strip("'")
            ]
    if parsed_tools:
        meta["tools"] = parsed_tools

    explicit_write = bool(meta["enable_write_tools"]) or bool(
        re.search(r"(?m)^\s*enable_write_tools\s*:\s*true\b", block_to_parse, re.IGNORECASE)
    )
    has_write_tool = any(t in _WRITE_CAPABLE_AGENT_TOOLS for t in parsed_tools)
    meta["enable_write_tools"] = bool(has_write_tool or explicit_write)
    if any(t in _SUBAGENT_CAPABLE_AGENT_TOOLS for t in parsed_tools):
        meta["enable_subagent_tools"] = True
    return meta


def _collect_scope_py_files(
    sub_rel: str, stage_dir: Path, workspace_root: Path, deleted: Set[str]
) -> Dict[str, Path]:
    found: Dict[str, Path] = {}
    for base_root, is_prod in ((stage_dir, False), (workspace_root, True)):
        sub_dir = base_root / sub_rel
        if not sub_dir.is_dir():
            continue
        for py_f in sorted(sub_dir.rglob("*.py")):
            rel = py_f.relative_to(base_root).as_posix()
            if rel not in found and not (is_prod and rel in deleted):
                found[rel] = py_f
    return found


def _build_integrity_entry(
    py_f: Path,
    kind: str,
    hash_cache: Optional[Dict[Tuple[str, int, int], str]],
    include_loc: bool,
) -> Dict[str, Any]:
    sha_hex: Optional[str] = None
    ckey: Optional[Tuple[str, int, int]] = None
    if hash_cache is not None:
        try:
            st = py_f.stat()
            ckey = (str(py_f), st.st_mtime_ns, st.st_size)
            if st.st_size > 256 and not include_loc:
                sha_hex = hash_cache.get(ckey)
        except OSError:
            ckey = None
    raw = None if sha_hex is not None else py_f.read_bytes().replace(b"\r\n", b"\n")
    if sha_hex is None and raw is not None:
        sha_hex = hashlib.sha256(raw).hexdigest()
        if hash_cache is not None and ckey is not None:
            hash_cache[ckey] = sha_hex
    item: Dict[str, Any] = {"kind": kind, "package": py_f.parent.name, "sha256": sha_hex}
    if include_loc:
        raw_b = raw if raw is not None else py_f.read_bytes().replace(b"\r\n", b"\n")
        item["loc"] = len(raw_b.decode("utf-8", errors="replace").splitlines())
    return item


def collect_internal_integrity_index(
    workspace_root: Path,
    stage_dir: Path,
    deleted_paths: Optional[Set[str]] = None,
    *,
    hash_cache: Optional[Dict[Tuple[str, int, int], str]] = None,
    include_tests: bool = True,
    include_loc: bool = True,
) -> Dict[str, Any]:
    """Indicizza SHA-256 e package per scripts/_internal/**/*.py, schemas/*.py e (opz.) tests/**/*.py."""
    deleted = deleted_paths or set()
    entries: Dict[str, Dict[str, Any]] = {}
    scopes: Tuple[Tuple[str, str], ...] = (
        (("scripts/_internal", "internal"), ("scripts/schemas", "schema"), ("tests", "test"))
        if include_tests
        else (("scripts/_internal", "internal"), ("scripts/schemas", "schema"))
    )
    for sub_rel, kind in scopes:
        found = _collect_scope_py_files(sub_rel, stage_dir, workspace_root, deleted)
        for rel, py_f in sorted(found.items()):
            entries[rel] = _build_integrity_entry(py_f, kind, hash_cache, include_loc)
    return {"schema_version": VERSION, "total_files": len(entries), "files": entries}
