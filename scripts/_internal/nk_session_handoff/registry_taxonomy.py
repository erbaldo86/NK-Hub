# -*- coding: utf-8 -*-
# [ROLE]: Domain taxonomy SSOT constants, YAML/AST metadata parsers, and shard helpers.
"""Tassonomia domini, costanti SSOT, parser YAML/AST e compattazione shard DOM-00..06."""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common import VERSION  # noqa: F401
from _internal.nk_common.catalog import collect_exported_class_names
from _internal.nk_common.host_adapter import resolve_host_global_config_dir  # noqa: F401
from _internal.nk_common.paths import resolve_scripts_dir, resolve_workspace_root
from _internal.nk_session_handoff.registry_shards import (  # noqa: F401
    MANIFEST_MAX_BYTES,
    SHARD_MAX_BYTES,
    _apply_shard_dom_meta,
    _build_dom00_json,
    _build_shard_intents,
    _collect_external_skills,
    _compact_agent_entry,
    _compact_json,
    _compact_script_entry,
    _compact_skill_entry,
    _read_disabled_plugins,
    _serialize_domain_shard,
    _shrink_slim_manifest,
    _trim_text,
    build_shards_and_slim_manifest,
)

_SCRIPT_DIR = Path(resolve_scripts_dir(__file__))
_DEFAULT_WORKSPACE_ROOT = Path(resolve_workspace_root(__file__))

DOMAIN_TAXONOMY: Dict[str, Dict[str, Any]] = {
    "DOM-01": {
        "domain_id": "DOM-01",
        "name": "GOV_AND_ROUTING",
        "title": "Governance, Routing & Transactional Commit",
        "description": (
            "Governa il bootstrap, il routing Mode A/B/C/D, Dual-Track ADR, il commit atomico "
            "2PC e i contratti IPC."
        ),
        "primary_skill": "NK-Orchestrator",
        "skills": ["NK-Orchestrator"],
        "scripts": [
            "adr_engine.py",
            "nk_session_bootstrap.py",
            "win32_2pc_engine.py",
            "nk_hook_gate.py",
            "nk_night_queue.py",
            "tensor_rsi.py",
            "schemas/nk_ipc_contracts.py",
            "schemas/test_grid_contracts.py",
        ],
        "keywords": [
            "governance",
            "routing",
            "router",
            "bootstrap",
            "2pc",
            "commit",
            "handoff",
            "session",
            "swarm",
            "plan",
            "index",
            "registry",
            "manifest",
            "orchestra",
            "schemas",
            "ledgers",
            "hook",
            "hooks",
            "tier_classifier",
            "3-tier",
            "s-omega",
            "mcp",
            "token_broker",
            "adr",
            "avvia nk hub",
            "avvia hub",
            "avvia nk",
            "avvia generation",
            "start hub",
            "start nk",
            "hub",
            "dashboard",
        ],
    },
    "DOM-02": {
        "domain_id": "DOM-02",
        "name": "IDEATION_AND_ARCH",
        "title": "Ideation, Discovery & System Architecture",
        "description": (
            "Gestisce discovery analitica Mode D, ideazione L0 SCAMPER, architettura UI/UX, "
            "backend e ADR."
        ),
        "primary_skill": "NK-System-Architect",
        "skills": ["NK-System-Architect"],
        "scripts": [],
        "keywords": [
            "discovery",
            "benchmark",
            "ricerca",
            "esplora",
            "censimento",
            "mappatura",
            "ideazione",
            "scamper",
            "probe",
        ],
    },
    "DOM-03": {
        "domain_id": "DOM-03",
        "name": "BUILD_AND_HEAL",
        "title": "Async Building, Surgical Refactor, Forge & Fast-Healing",
        "description": (
            "Costruisce codice Python/TS asincrono in staging, refactoring chirurgico e "
            "istruzioni STE-100."
        ),
        "primary_skill": "NK-Python-Async-Builder",
        "skills": ["NK-Python-Async-Builder"],
        "scripts": ["builder_mutation_gate.py", "platform_runner.py"],
        "keywords": [
            "build",
            "builder",
            "implementa",
            "sviluppa",
            "codice",
            "async",
            "pydantic",
            "delta",
            "refactor",
            "modifica",
            "heal",
            "healing",
            "rollback",
            "snapshot",
            "cache",
            "sqlite",
            "runner",
            "cleanup",
            "heartbeat",
        ],
    },
    "DOM-04": {
        "domain_id": "DOM-04",
        "name": "AUDIT_DAST_AND_RCA",
        "title": "Security Audit, AppSec, DAST Sandbox, SBFL RCA & RSI Convergence",
        "description": (
            "Esegue audit SAST/AppSec/DAST in sola lettura, diagnosi SBFL Ochiai e convergenza "
            "Tensor-RSI."
        ),
        "primary_skill": "NK-Security-Auditor",
        "skills": ["NK-Security-Auditor", "NK-Oracle-Evaluator"],
        "scripts": [
            "ast_guard_validator.py",
            "dast_sandbox_runner.py",
            "rsi_loop.py",
            "rsi_convergence_engine.py",
            "nk_transcript_tools.py",
            "nk_appsec_doctor.py",
            "nk_verify_engine.py",
        ],
        "keywords": [
            "audit",
            "security",
            "sicurezza",
            "sast",
            "dast",
            "appsec",
            "sandbox",
            "stress",
            "oracle",
            "valuta",
            "bug",
            "diagnosi",
            "rca",
            "sbfl",
            "ochiai",
            "rsi",
            "convergenza",
            "ast_guard",
            "exploit",
            "vulnerabilita",
            "test_grid",
            "grid-7",
            "gardener",
            "tia",
        ],
    },
    "DOM-05": {
        "domain_id": "DOM-05",
        "name": "MEMORY_TELEMETRY_AND_DOCS",
        "title": "3-Tier Memory, Runtime Telemetry, Hygiene & Documentation",
        "description": (
            "Gestisce memoria episodica 3-Tier, sentinelle di contesto, igiene preflight e "
            "documentazione SSOT."
        ),
        "primary_skill": "NK-Scribe-Memory",
        "skills": ["NK-Scribe-Memory"],
        "scripts": ["nk_session_handoff.py", "nk_janitor.py", "quality_baseline_manager.py"],
        "keywords": [
            "memory",
            "memoria",
            "episodic",
            "recall",
            "telemetry",
            "telemetria",
            "hud",
            "sentinel",
            "sentinella",
            "inning",
            "compliance",
            "sentry",
            "context",
            "preflight",
            "health",
            "baseline",
            "ratchet",
            "scribe",
            "documentazione",
            "changelog",
            "repo_map",
            "genoma",
            "genome",
            "indice",
            "structural_tree",
            "00_genome_index",
        ],
    },
}

NATIVE_AGENT_DOMAIN_MAP: Dict[str, str] = {
    "NK-Specifier-Agent": "DOM-02",
    "NK-Builder-Agent": "DOM-03",
    "NK-RSI-Auditor": "DOM-04",
    "NK-Scribe-Agent": "DOM-05",
}
SKILL_PRIMARY_SCRIPTS: Dict[str, Tuple[str, ...]] = {
    "NK-Security-Auditor": (
        "ast_guard_validator.py",
        "dast_sandbox_runner.py",
        "nk_verify_engine.py",
    ),
    "NK-Oracle-Evaluator": (
        "rsi_convergence_engine.py",
        "nk_transcript_tools.py",
        "builder_mutation_gate.py",
        "platform_runner.py",
    ),
}
FORBIDDEN_PHANTOM_MCP_TOOLS: Tuple[str, ...] = ("call_mcp_tool", "list_resources", "read_resource")
CRIT01_FORBIDDEN_TOOLS: Tuple[str, ...] = (
    "search_web",
    "generate_image",
    "invoke_subagent",
    "define_subagent",
    "schedule",
    *FORBIDDEN_PHANTOM_MCP_TOOLS,
)
_EXCLUDED_SUBPROCESS_FLAGS: Set[str] = {
    "--porcelain",
    "--tb=short",
    "--version",
    "--quiet",
    "--short",
}

_CLI_FLAG_RE = re.compile(r"^--[a-zA-Z0-9][a-zA-Z0-9_-]*$")
_WRITE_CAPABLE_AGENT_TOOLS = {
    "write_file",
    "edit_file",
    "run_command",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "apply_patch",
    "delete_file",
    "bash",
    "powershell",
}
_SUBAGENT_CAPABLE_AGENT_TOOLS = {"invoke_subagent", "define_subagent"}
_SKILL_STR_KEYS = (
    "name",
    "description",
    "version",
    "thinking_level",
    "nk_tas_audit",
    "domain_id",
    "sector",
    "role_identity",
    "native_subagent",
    "dashboard_node",
    "default_mode",
)
_SKILL_BOOL_KEYS = ("enable_mcp_tools", "read_only", "repo_map_budget_exempt")
_SKILL_LIST_KEYS = ("tools", "routing_keywords", "priority_keywords", "cli_scripts")
_DOMAIN_DOC_RE = re.compile(r"@?domain_id\s*:\s*(DOM-0[1-5])", re.IGNORECASE)
_DOMAIN_ATTR_RE = re.compile(
    r"__nk_domain__(?:\s*:\s*str)?\s*=\s*[\"'](DOM-0[1-5])[\"']", re.IGNORECASE
)


def _parse_inline_list(raw_val: str) -> List[str]:
    if raw_val.startswith("[") and raw_val.endswith("]"):
        try:
            parsed = json.loads(raw_val)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except (ValueError, TypeError):
            pass
        raw_val = raw_val[1:-1]
    return [
        t.strip().strip('"').strip("'")
        for t in raw_val.split(",")
        if t.strip().strip('"').strip("'")
    ]


def _parse_yaml_frontmatter_lines(fm_body: str, meta: Dict[str, Any]) -> None:
    coll: Optional[str] = None
    for ln in fm_body.splitlines():
        s = ln.strip()
        if coll is not None:
            item = s.lstrip("-").strip().strip('"').strip("'") if s.startswith("-") else ""
            if item:
                meta[coll].append(item)
                continue
            coll = None
        if ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        key, raw_v = k.strip(), v.strip()
        val = raw_v.strip('"').strip("'")
        if key in _SKILL_STR_KEYS:
            meta[key] = val
        elif key in _SKILL_BOOL_KEYS:
            meta[key] = val.lower() in ("true", "1", "yes")
        elif key in _SKILL_LIST_KEYS:
            if not raw_v:
                coll = key
            else:
                meta[key] = _parse_inline_list(raw_v)


def _apply_yaml_card_metadata(card_body: str, meta: Dict[str, Any]) -> None:
    for ck in ("role_identity", "domain_id", "sector"):
        if not meta[ck] and (m := re.search(rf'{ck}:\s*"?([^"\r\n]+)"?', card_body)):
            meta[ck] = m.group(1).strip()
    if re.search(r"(?m)^\s*enable_mcp_tools\s*:\s*true\b", card_body, re.IGNORECASE):
        meta["enable_mcp_tools"] = True
    if not meta["tools"] and (tm := re.search(r"tools:\s*\[([^\]]*)\]", card_body)):
        meta["tools"] = _parse_inline_list(f"[{tm.group(1)}]")


def parse_skill_metadata_impl(content: str) -> Dict[str, Any]:
    """Estrae frontmatter YAML, yaml_metadata_card e auxiliary_links da SKILL.md."""
    meta: Dict[str, Any] = {
        "name": "",
        "description": "",
        "version": "1.0.0-Generation",
        "thinking_level": "HIGH",
        "nk_tas_audit": "CRV-4.0-Universal",
        "domain_id": "",
        "sector": "",
        "role_identity": "",
        "native_subagent": "",
        "dashboard_node": "",
        "default_mode": "mode_c",
        "read_only": False,
        "repo_map_budget_exempt": False,
        "enable_mcp_tools": False,
        "tools": [],
        "routing_keywords": [],
        "priority_keywords": [],
        "cli_scripts": [],
        "auxiliary_links": [],
    }
    if fm_m := re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", content, re.DOTALL):
        _parse_yaml_frontmatter_lines(fm_m.group(1), meta)
        if not meta["tools"] and (
            tm := re.search(r"(?ms)^\s*tools\s*:\s*\[([^\]]*)\]", fm_m.group(1))
        ):
            meta["tools"] = _parse_inline_list(f"[{tm.group(1)}]")
    if cm := re.search(r"<yaml_metadata_card>(.*?)</yaml_metadata_card>", content, re.DOTALL):
        _apply_yaml_card_metadata(cm.group(1), meta)
    meta["auxiliary_links"] = sorted(
        {
            m.group(1).strip()
            for m in re.finditer(r"\]\(((?:resources|references)/[^\)]+)\)", content)
        }
    )
    return meta


def _parse_agent_yaml_lines(block: str, meta: Dict[str, Any]) -> None:
    coll = False
    for ln in block.splitlines():
        s = ln.strip()
        if coll:
            item = s.lstrip("-").strip().strip('"').strip("'") if s.startswith("-") else ""
            if item:
                meta["tools"].append(item)
                continue
            coll = False
        if ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        key, raw_v = k.strip(), v.strip()
        val = raw_v.strip('"').strip("'")
        if key in ("name", "description", "domain_id"):
            meta[key] = val
        elif key in ("enable_write_tools", "enable_subagent_tools", "enable_mcp_tools"):
            meta[key] = val.lower() in ("true", "1", "yes")
        elif key == "tools":
            if not raw_v:
                coll = True
            elif not raw_v.startswith("[") or raw_v.endswith("]"):
                meta["tools"].extend(_parse_inline_list(raw_v))


def parse_native_agent_metadata_impl(content: str) -> Dict[str, Any]:
    """Estrae frontmatter nativo e permessi tools da un manifesto sub-agente."""
    meta: Dict[str, Any] = {
        "name": "",
        "description": "",
        "domain_id": "",
        "enable_write_tools": False,
        "enable_subagent_tools": False,
        "enable_mcp_tools": False,
        "tools": [],
    }
    if not (fm_m := re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", content, re.DOTALL)):
        return meta
    block = fm_m.group(1)
    _parse_agent_yaml_lines(block, meta)
    if not meta["tools"] and (tm := re.search(r"(?ms)^\s*tools\s*:\s*\[([^\]]*)\]", block)):
        meta["tools"] = _parse_inline_list(f"[{tm.group(1)}]")
    meta["enable_write_tools"] = bool(
        meta["enable_write_tools"] or any(t in _WRITE_CAPABLE_AGENT_TOOLS for t in meta["tools"])
    )
    if any(t in _SUBAGENT_CAPABLE_AGENT_TOOLS for t in meta["tools"]):
        meta["enable_subagent_tools"] = True
    return meta


def _collect_add_argument_flags(tree: ast.AST) -> Tuple[bool, Set[str]]:
    found, flags = False, set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = (
            node.func.attr
            if isinstance(node.func, ast.Attribute)
            else (node.func.id if isinstance(node.func, ast.Name) else "")
        )
        if fn != "add_argument":
            continue
        found = True
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                val = arg.value.strip()
                if (
                    val.startswith("--")
                    and val not in _EXCLUDED_SUBPROCESS_FLAGS
                    and _CLI_FLAG_RE.match(val)
                ):
                    flags.add(val)
    return found, flags


def _has_dynamic_add_argument(tree: ast.AST) -> bool:
    """True se tree invoca add_argument passando un'espressione dinamica (loop/tabella)."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = (
            node.func.attr
            if isinstance(node.func, ast.Attribute)
            else (node.func.id if isinstance(node.func, ast.Name) else "")
        )
        if fn != "add_argument" or not node.args:
            continue
        first_arg = node.args[0]
        if not isinstance(first_arg, ast.Constant) or not isinstance(first_arg.value, str):
            return True
    return False


def _collect_internal_script_paths(script_path: Path) -> List[Path]:
    if script_path.parent.name != "scripts":
        return []
    by_name: Dict[str, Path] = {}
    cands = [script_path.parent / "_internal" / script_path.stem]
    if script_path.parent.parent.name == ".staging":
        cands.append(script_path.parent.parent.parent / "scripts" / "_internal" / script_path.stem)
    elif script_path.parent.parent.parent.name == "lanes":
        cands.append(
            script_path.parent.parent.parent.parent.parent
            / "scripts"
            / "_internal"
            / script_path.stem
        )
    for pkg_dir in cands:
        if pkg_dir.is_dir():
            for ep in sorted(pkg_dir.glob("*.py")):
                by_name.setdefault(ep.name, ep)
    return [by_name[k] for k in sorted(by_name)]


def _collect_string_cli_flags(trees: List[ast.AST]) -> Set[str]:
    out: Set[str] = set()
    for st_node in trees:
        for node in ast.walk(st_node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                v = node.value.strip()
                if (
                    v.startswith("--")
                    and v not in _EXCLUDED_SUBPROCESS_FLAGS
                    and _CLI_FLAG_RE.match(v)
                ):
                    out.add(v)
    return out


def _collect_internal_script_flags(tree: ast.AST, script_path: Path) -> Set[str]:
    trees, has_aa, flags = [tree], False, set()
    for ep in _collect_internal_script_paths(script_path):
        try:
            sub_t = ast.parse(ep.read_text(encoding="utf-8", errors="replace"), filename=ep.name)
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        trees.append(sub_t)
        sub_has, sub_f = _collect_add_argument_flags(sub_t)
        has_aa = has_aa or sub_has
        flags.update(sub_f)
        if sub_has and _has_dynamic_add_argument(sub_t):
            flags.update(_collect_string_cli_flags([sub_t]))
    if not has_aa:
        flags.update(_collect_string_cli_flags(trees))
    return flags


def _extract_script_ast_info(
    tree: ast.AST, script_path: Path
) -> Tuple[str, str, Set[str], List[str]]:
    desc, dom_id = f"Modulo operativo {script_path.name}.", ""
    classes = collect_exported_class_names(tree, script_path)
    if isinstance(tree, (ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef, ast.Module)) and (
        doc := ast.get_docstring(tree)
    ):
        if dm := _DOMAIN_DOC_RE.search(doc):
            dom_id = dm.group(1).upper()
        for dl in doc.splitlines():
            if (cl := dl.strip()) and not cl.lower().startswith(
                ("modulo:", "@domain_id", "domain_id:")
            ):
                desc = cl
                break
    has_aa, flags = _collect_add_argument_flags(tree)
    if has_aa and _has_dynamic_add_argument(tree):
        flags.update(_collect_string_cli_flags([tree]))
    elif not has_aa:
        flags.update(_collect_internal_script_flags(tree, script_path))
    return desc, dom_id, flags, classes


def extract_script_metadata_impl(
    script_path: Path,
    hash_cache: Optional[Dict[Tuple[str, int, int], str]] = None,
    meta_cache: Optional[Dict[Tuple[str, int, int], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Estrae docstring, @domain_id, flag CLI add_argument, LOC e SHA-256 da uno script."""
    _hcache = hash_cache if hash_cache is not None else {}
    _mcache = meta_cache if meta_cache is not None else {}
    st = script_path.stat()
    ckey = (str(script_path), st.st_mtime_ns, st.st_size)
    if st.st_size > 256 and ckey in _mcache and "classes" in _mcache[ckey]:
        return _mcache[ckey]
    raw_bytes = script_path.read_bytes().replace(b"\r\n", b"\n")
    _hcache[ckey] = hashlib.sha256(raw_bytes).hexdigest()
    source = raw_bytes.decode("utf-8", errors="replace")
    desc, dom_id, flags, classes = f"Modulo operativo {script_path.name}.", "", set(), []  # type: str, str, Set[str], List[str]
    try:
        tree = ast.parse(source, filename=script_path.name)
        desc, dom_id, flags, classes = _extract_script_ast_info(tree, script_path)
    except (SyntaxError, ValueError):
        pass
    if not dom_id:
        if m := _DOMAIN_ATTR_RE.search(source[:1200]) or _DOMAIN_DOC_RE.search(source[:600]):
            dom_id = m.group(1).upper()
    res = {
        "description": desc,
        "domain_id": dom_id,
        "cli_flags": sorted(flags),
        "classes": classes,
        "loc": len(source.splitlines()),
        "bytes": st.st_size,
        "sha256": _hcache[ckey],
    }
    _mcache[ckey] = res
    return res


def _collect_scope_py_files(
    workspace_root: Path, stage_dir: Path, sub_rel: str, deleted: Set[str]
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


def _build_internal_entry(
    py_f: Path, kind: str, hash_cache: Optional[Dict[Tuple[str, int, int], str]], include_loc: bool
) -> Dict[str, Any]:
    sha_hex, ckey, raw = None, None, None
    if hash_cache is not None:
        try:
            st = py_f.stat()
            ckey = (str(py_f), st.st_mtime_ns, st.st_size)
            if st.st_size > 256 and not include_loc:
                sha_hex = hash_cache.get(ckey)
        except OSError:
            ckey = None
    if sha_hex is None:
        raw = py_f.read_bytes().replace(b"\r\n", b"\n")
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
    """
    Indicizza SHA-256 e package per scripts/_internal/**/*.py, schemas/*.py e (opz.) tests/**/*.py.
    """
    deleted = deleted_paths or set()
    scopes: Tuple[Tuple[str, str], ...] = (
        (("scripts/_internal", "internal"), ("scripts/schemas", "schema"), ("tests", "test"))
        if include_tests
        else (("scripts/_internal", "internal"), ("scripts/schemas", "schema"))
    )
    entries: Dict[str, Dict[str, Any]] = {}
    for sub_rel, kind in scopes:
        for rel, py_f in sorted(
            _collect_scope_py_files(workspace_root, stage_dir, sub_rel, deleted).items()
        ):
            entries[rel] = _build_internal_entry(py_f, kind, hash_cache, include_loc)
    return {"schema_version": "1.0.0-Generation", "total_files": len(entries), "files": entries}


def resolve_skill_native_subagent_impl(
    sk_name: str, dom_id: str, skill_meta: Optional[Dict[str, Any]] = None
) -> str:
    """Risolve il sub-agente nativo dal frontmatter skill o dal dominio di fallback."""
    if isinstance(skill_meta, dict) and str(skill_meta.get("native_subagent") or "").strip():
        return str(skill_meta["native_subagent"]).strip()
    if sk_name == "NK-Oracle-Evaluator":
        return "NK-RSI-Auditor"
    return {
        "DOM-01": "Orchestrator-Direct",
        "DOM-02": "NK-Specifier-Agent",
        "DOM-03": "NK-Builder-Agent",
        "DOM-04": "NK-RSI-Auditor",
        "DOM-05": "NK-Scribe-Agent",
    }.get(dom_id, "NK-Builder-Agent")


__all__ = [
    "CRIT01_FORBIDDEN_TOOLS",
    "DOMAIN_TAXONOMY",
    "FORBIDDEN_PHANTOM_MCP_TOOLS",
    "MANIFEST_MAX_BYTES",
    "NATIVE_AGENT_DOMAIN_MAP",
    "SHARD_MAX_BYTES",
    "SKILL_PRIMARY_SCRIPTS",
    "VERSION",
    "build_shards_and_slim_manifest",
    "collect_internal_integrity_index",
    "extract_script_metadata_impl",
    "parse_native_agent_metadata_impl",
    "parse_skill_metadata_impl",
    "resolve_host_global_config_dir",
    "resolve_skill_native_subagent_impl",
]
