"""Helper di compattazione e serializzazione shard DOM-00..DOM-06."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

from _internal.nk_common.constants import VERSION

SHARD_MAX_BYTES = 4700
MANIFEST_MAX_BYTES = 3150


def _compact_json(obj: Any) -> str:
    """Serializza in JSON compatto privo di whitespace superflui."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _trim_text(text: Any, limit: int = 44) -> str:
    """Compatta stringhe descrittive lunghe mantenendo la leggibilita essenziale."""
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 3)].rstrip() + "..."


def _append_full_skill_fields(out: Dict[str, Any], sk_meta: Dict[str, Any]) -> None:
    """Aggiunge i campi descrittivi non compattati nella modalita 0 della skill."""
    out["domain_id"] = sk_meta.get("domain_id", "DOM-02")
    out["auxiliary_links"] = list(sk_meta.get("auxiliary_links", []))
    out["loc"] = int(sk_meta.get("loc", 0))
    out["path"] = sk_meta.get("path", "")
    if sk_meta.get("description"):
        out["description"] = _trim_text(sk_meta.get("description"), 44)


def _compact_skill_entry(
    sk_meta: Dict[str, Any], dom_name: str, compact_mode: int = 0
) -> Dict[str, Any]:
    """Compatta una voce skill mantenendo tutte le chiavi funzionali e governance."""
    out: Dict[str, Any] = {
        "native_subagent": sk_meta.get("native_subagent", ""),
        "thinking_level": sk_meta.get("thinking_level", "HIGH"),
        "tools": list(sk_meta.get("tools", [])),
        "sha256": sk_meta.get("sha256", ""),
    }
    sector = sk_meta.get("sector", "")
    if sector and (compact_mode == 0 or sector != dom_name):
        out["sector"] = sector
    if sk_meta.get("enable_mcp_tools"):
        out["enable_mcp_tools"] = True
    elif compact_mode == 0:
        out["enable_mcp_tools"] = False
    src_layer = sk_meta.get("source_layer", "production")
    if compact_mode == 0 or src_layer != "production":
        out["source_layer"] = src_layer
    if compact_mode == 0:
        _append_full_skill_fields(out, sk_meta)
    return out


def _compact_classes_field(out: Dict[str, Any], classes: List[str], compact_mode: int, trim_classes_only: bool) -> None:
    if compact_mode < 2:
        out["classes"] = classes[:3] if (trim_classes_only and classes) else classes
    elif classes and not trim_classes_only:
        out["classes"] = classes[:2]


def _compact_script_entry(
    sc_meta: Dict[str, Any], compact_mode: int = 0, trim_classes_only: bool = False
) -> Dict[str, Any]:
    """Compatta una voce script mantenendo chiavi funzionali AST e SHA-256."""
    classes = list(sc_meta.get("classes", []))
    cli_flags = list(sc_meta.get("cli_flags", []))
    out: Dict[str, Any] = {"sha256": sc_meta.get("sha256", "")}
    if compact_mode < 2 or cli_flags:
        out["cli_flags"] = cli_flags if compact_mode < 3 else cli_flags[:6]
    _compact_classes_field(out, classes, compact_mode, trim_classes_only)
    src_layer = sc_meta.get("source_layer", "production")
    if compact_mode == 0 or src_layer != "production":
        out["source_layer"] = src_layer
    if compact_mode == 0:
        out["domain_id"] = sc_meta.get("domain_id", "DOM-03")
        out["loc"] = int(sc_meta.get("loc", 0))
        if sc_meta.get("description"):
            out["description"] = _trim_text(sc_meta.get("description"), 36)
    return out


def _compact_agent_entry(
    ag_meta: Dict[str, Any], compact_mode: int = 0
) -> Dict[str, Any]:
    """Compatta una voce native_agent mantenendo tutte le guardie GT-14/CRIT-01."""
    out: Dict[str, Any] = {
        "tools": list(ag_meta.get("tools", [])),
        "sha256": ag_meta.get("sha256", ""),
    }
    if compact_mode == 0:
        out["domain_id"] = ag_meta.get("domain_id", "DOM-03")
    for flag_key in (
        "enable_write_tools",
        "enable_subagent_tools",
        "enable_mcp_tools",
    ):
        if ag_meta.get(flag_key):
            out[flag_key] = True
        elif compact_mode == 0:
            out[flag_key] = False
    src_layer = ag_meta.get("source_layer", "production")
    if compact_mode == 0 or src_layer != "production":
        out["source_layer"] = src_layer
    if compact_mode == 0:
        out["loc"] = int(ag_meta.get("loc", 0))
        out["path"] = ag_meta.get("path", "")
        if ag_meta.get("description"):
            out["description"] = _trim_text(ag_meta.get("description"), 44)
    return out


def _pack_intents_grouped(dom_intents: Dict[str, Any], dom_primary: str) -> Dict[str, Any]:
    """Raggruppa senza perdite le coppie [skill, mode] in _routes compatti."""
    grouped: Dict[Tuple[str, str], List[str]] = {}
    for kw, val in sorted(dom_intents.items()):
        if isinstance(val, (list, tuple)) and len(val) >= 2:
            key = (str(val[0]), str(val[1]))
        else:
            key = (dom_primary, str(val))
        grouped.setdefault(key, []).append(kw)
    return {
        "_routes": [[sk, md, kws] for (sk, md), kws in sorted(grouped.items())]
    }


def _collect_test_suite_names(indexer: Any) -> List[str]:
    """Raccoglie l'elenco ordinato delle suite pytest in tests/ escludendo i file ritirati."""
    names = set()
    deleted_paths = (
        indexer._load_staging_deleted_paths()
        if hasattr(indexer, "_load_staging_deleted_paths")
        else set()
    )
    for base in (indexer.stage_dir / "tests", indexer.workspace_root / "tests"):
        if base.is_dir():
            for p in base.rglob("test_*.py"):
                rel_name = p.relative_to(base).as_posix()
                if f"tests/{rel_name}" not in deleted_paths:
                    names.add(rel_name)
    return sorted(names)


def _build_dom00_shard(full_manifest: Dict[str, Any]) -> str:
    """Serializza lo shard DOM-00 (Root Bridge, Igiene neutrale e Documenti)."""
    docs_raw = full_manifest.get("docs_and_setup_index", {})
    compact_docs = {
        k: {
            "relative_path": v.get("relative_path", f"nk_docs_and_setup/{k}"),
            "size_bytes": int(v.get("size_bytes", 0)),
            "sha256": v.get("sha256", ""),
        }
        for k, v in docs_raw.items()
    }
    base_mirrors = [
        ".agents/AGENTS.md",
        ".agents/plugins/nk-gate/plugin.json",
        ".agents/plugins/nk-gate/hooks.json",
        ".agents/plugins/nk-gate/mcp_config.json",
    ]
    agents_idx = full_manifest.get("native_agents_index", {})
    agent_names = sorted(agents_idx.keys())
    extra_mirrors = [
        ".agents/plugins.json",
        ".agents/skills.json",
        *[
            agents_idx[ag].get("path") or f".agents/plugins/nk-gate/agents/{ag}.md"
            for ag in agent_names
        ],
    ]
    dom00_payload: Dict[str, Any] = {
        "domain_id": "DOM-00",
        "name": "ROOT_BRIDGE_AND_HOOKS",
        "version": full_manifest.get("version", VERSION),
        "release_version": full_manifest.get("release_version", VERSION),
        "milestone_anchor_id": full_manifest.get("milestone_anchor_id", ""),
        "global_hygiene_profile": {"portable": True},
        "docs_and_setup_index": compact_docs,
        "plugin_mirrors": base_mirrors + extra_mirrors,
    }
    dom00_raw = _compact_json(dom00_payload)
    if len(dom00_raw.encode("utf-8")) > SHARD_MAX_BYTES:
        dom00_payload["docs_and_setup_index"] = {
            k: {"relative_path": v["relative_path"], "sha256": v["sha256"]}
            for k, v in compact_docs.items()
        }
        dom00_raw = _compact_json(dom00_payload)
    if len(dom00_raw.encode("utf-8")) > SHARD_MAX_BYTES:
        dom00_payload["plugin_mirrors"] = base_mirrors
        dom00_raw = _compact_json(dom00_payload)
    return dom00_raw + "\n"
