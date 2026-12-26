# -*- coding: utf-8 -*-
# [ROLE]: Domain shard DOM-00..06 compaction, slim manifest builder, and external skill hygiene.
"""Compattazione shard DOM-00..06, manifesto slim e scansione plugin/skill globali."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from _internal.nk_common import VERSION

SHARD_MAX_BYTES = 4700
MANIFEST_MAX_BYTES = 3150


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _trim_text(text: Any, limit: int = 44) -> str:
    s = str(text or "").strip()
    return s if len(s) <= limit else (s[: max(0, limit - 3)].rstrip() + "...")


def _compact_skill_entry(sk_meta: Dict[str, Any], dom_name: str, mode: int = 0) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "native_subagent": sk_meta.get("native_subagent", ""),
        "thinking_level": sk_meta.get("thinking_level", "HIGH"),
        "tools": list(sk_meta.get("tools", [])),
        "sha256": sk_meta.get("sha256", ""),
    }
    sector = sk_meta.get("sector", "")
    if sector and (mode == 0 or sector != dom_name):
        out["sector"] = sector
    if sk_meta.get("enable_mcp_tools"):
        out["enable_mcp_tools"] = True
    elif mode == 0:
        out["enable_mcp_tools"] = False
    if mode == 0 or sk_meta.get("source_layer", "production") != "production":
        out["source_layer"] = sk_meta.get("source_layer", "production")
    if mode == 0:
        out["domain_id"], out["auxiliary_links"] = (
            sk_meta.get("domain_id", "DOM-02"),
            list(sk_meta.get("auxiliary_links", [])),
        )
        out["loc"], out["path"] = int(sk_meta.get("loc", 0)), sk_meta.get("path", "")
        if sk_meta.get("description"):
            out["description"] = _trim_text(sk_meta.get("description"), 44)
    return out


def _compact_script_entry(
    sc_meta: Dict[str, Any], mode: int = 0, trim_cls: bool = False
) -> Dict[str, Any]:
    classes, flags = list(sc_meta.get("classes", [])), list(sc_meta.get("cli_flags", []))
    out: Dict[str, Any] = {"sha256": sc_meta.get("sha256", "")}
    if mode < 2 or flags:
        out["cli_flags"] = flags if mode < 3 else flags[:6]
    if mode < 2:
        out["classes"] = classes[:3] if (trim_cls and classes) else classes
    elif classes and not trim_cls:
        out["classes"] = classes[:2]
    if mode == 0 or sc_meta.get("source_layer", "production") != "production":
        out["source_layer"] = sc_meta.get("source_layer", "production")
    if mode == 0:
        out["domain_id"], out["loc"] = (
            sc_meta.get("domain_id", "DOM-03"),
            int(sc_meta.get("loc", 0)),
        )
        if sc_meta.get("description"):
            out["description"] = _trim_text(sc_meta.get("description"), 36)
    return out


def _compact_agent_entry(ag_meta: Dict[str, Any], mode: int = 0) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "tools": list(ag_meta.get("tools", [])),
        "sha256": ag_meta.get("sha256", ""),
    }
    if mode == 0:
        out["domain_id"] = ag_meta.get("domain_id", "DOM-03")
    for fk in ("enable_write_tools", "enable_subagent_tools", "enable_mcp_tools"):
        if ag_meta.get(fk):
            out[fk] = True
        elif mode == 0:
            out[fk] = False
    if mode == 0 or ag_meta.get("source_layer", "production") != "production":
        out["source_layer"] = ag_meta.get("source_layer", "production")
    if mode == 0:
        out["loc"], out["path"] = int(ag_meta.get("loc", 0)), ag_meta.get("path", "")
        if ag_meta.get("description"):
            out["description"] = _trim_text(ag_meta.get("description"), 44)
    return out


def _apply_shard_dom_meta(dom_meta: Dict[str, Any], mode: int, trim_cls: bool) -> Dict[str, Any]:
    dom_obj = dict(dom_meta)
    if mode >= 1:
        dom_obj.pop("title", None)
        dom_obj.pop("description", None)
    if mode >= 3 or (mode == 2 and trim_cls):
        dom_obj["keywords"] = list(dom_obj.get("keywords", []))[:2]
    elif mode >= 2:
        dom_obj["keywords"] = list(dom_obj.get("keywords", []))[:4]
    return dom_obj


def _build_shard_intents(
    dom_intents: Dict[str, Any], dom_primary: str, mode: int
) -> Dict[str, Any]:
    if mode < 1:
        return dict(dom_intents)
    grouped: Dict[Tuple[str, str], List[str]] = {}
    for kw, val in sorted(dom_intents.items()):
        key = (
            (str(val[0]), str(val[1]))
            if isinstance(val, (list, tuple)) and len(val) >= 2
            else (dom_primary, str(val))
        )
        grouped.setdefault(key, []).append(kw)
    return {"_routes": [[sk, md, kws] for (sk, md), kws in sorted(grouped.items())]}


def _serialize_domain_shard(
    dom_id: str,
    dom_meta: Dict[str, Any],
    all_sk: Dict[str, Any],
    all_sc: Dict[str, Any],
    all_ag: Dict[str, Any],
    dom_intents: Dict[str, Any],
) -> str:
    dom_name, dom_primary = str(dom_meta.get("name", "")), str(dom_meta.get("primary_skill", ""))
    dom_sk = {k: v for k, v in all_sk.items() if v.get("domain_id") == dom_id}
    dom_sc = {k: v for k, v in all_sc.items() if v.get("domain_id") == dom_id}
    dom_ag = {k: v for k, v in all_ag.items() if v.get("domain_id") == dom_id}
    last_raw = ""
    for mode, trim_cls in (
        (0, False),
        (1, False),
        (1, True),
        (2, False),
        (2, True),
        (3, False),
        (3, True),
    ):
        payload = {
            "domain_id": dom_id,
            "domain": _apply_shard_dom_meta(dom_meta, mode, trim_cls),
            "skills_index": {k: _compact_skill_entry(v, dom_name, mode) for k, v in dom_sk.items()},
            "scripts_index": {
                k: _compact_script_entry(v, mode, trim_cls) for k, v in dom_sc.items()
            },
            "native_agents_index": {k: _compact_agent_entry(v, mode) for k, v in dom_ag.items()},
            "intent_dispatch_table": _build_shard_intents(dom_intents, dom_primary, mode),
        }
        last_raw = _compact_json(payload) + "\n"
        if len(last_raw.encode("utf-8")) <= SHARD_MAX_BYTES:
            return last_raw
    return last_raw


def _build_dom00_json(
    full_manifest: Dict[str, Any], ver: str, rel_v: str, ms_id: str, ag_idx: Dict[str, Any]
) -> str:
    docs_raw = full_manifest.get("docs_and_setup_index", {})
    c_docs = {
        k: {
            "relative_path": v.get("relative_path", f"nk_docs_and_setup/{k}"),
            "size_bytes": int(v.get("size_bytes", 0)),
            "sha256": v.get("sha256", ""),
        }
        for k, v in docs_raw.items()
    }
    base_m = [
        ".agents/AGENTS.md",
        ".agents/plugins/nk-gate/plugin.json",
        ".agents/plugins/nk-gate/hooks.json",
        ".agents/plugins/nk-gate/mcp_config.json",
    ]
    mirrors = base_m + [
        ".agents/plugins.json",
        ".agents/skills.json",
        *[
            ag_idx[a].get("path") or f".agents/plugins/nk-gate/agents/{a}.md"
            for a in sorted(ag_idx)
        ],
    ]
    d00: Dict[str, Any] = {
        "domain_id": "DOM-00",
        "name": "ROOT_BRIDGE_AND_HOOKS",
        "version": ver,
        "release_version": rel_v,
        "milestone_anchor_id": ms_id,
        "global_hygiene_profile": {"portable": True},
        "docs_and_setup_index": c_docs,
        "plugin_mirrors": mirrors,
    }
    d00_raw = _compact_json(d00)
    if len(d00_raw.encode("utf-8")) > SHARD_MAX_BYTES:
        d00["docs_and_setup_index"] = {
            k: {"relative_path": v["relative_path"], "sha256": v["sha256"]}
            for k, v in c_docs.items()
        }
        d00_raw = _compact_json(d00)
    if len(d00_raw.encode("utf-8")) > SHARD_MAX_BYTES:
        d00["plugin_mirrors"] = base_m
        d00_raw = _compact_json(d00)
    return d00_raw + "\n"


def _shrink_slim_manifest(slim: Dict[str, Any]) -> None:
    if len(_compact_json(slim).encode("utf-8")) > MANIFEST_MAX_BYTES:
        for d in slim["domains"].values():
            d.pop("shard", None)
    if len(_compact_json(slim).encode("utf-8")) > MANIFEST_MAX_BYTES:
        slim["scripts_index"] = {k: {} for k in slim["scripts_index"]}
    if len(_compact_json(slim).encode("utf-8")) > MANIFEST_MAX_BYTES:
        slim["skills_index"] = {k: {} for k in slim["skills_index"]}
    if len(_compact_json(slim).encode("utf-8")) > MANIFEST_MAX_BYTES:
        slim.pop("summary", None)
        for d in slim["domains"].values():
            d.pop("name", None)
    if (f_bytes := len(_compact_json(slim).encode("utf-8"))) > MANIFEST_MAX_BYTES:
        raise ValueError(f"Manifesto slim supera il budget {MANIFEST_MAX_BYTES} B ({f_bytes} B).")


def build_shards_and_slim_manifest(
    indexer: Any, full_manifest: Dict[str, Any]
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Costruisce il manifesto leggero (<= 3.150 B) e i 7 shard DOM-00..DOM-06 (<= 4.700 B)."""
    ver, rel_v, ms_id = (
        full_manifest.get("version", VERSION),
        full_manifest.get("release_version", VERSION),
        full_manifest.get("milestone_anchor_id", ""),
    )
    ag_idx = full_manifest.get("native_agents_index", {})
    shards_content: Dict[str, str] = {
        "DOM-00.json": _build_dom00_json(full_manifest, ver, rel_v, ms_id, ag_idx)
    }
    all_sk, all_sc, all_int = (
        full_manifest.get("skills_index", {}),
        full_manifest.get("scripts_index", {}),
        full_manifest.get("intent_dispatch_table", {}),
    )
    for dom_id, dom_meta in sorted(full_manifest.get("domains", {}).items()):
        dom_int = {
            kw: [e.get("primary_agent", ""), e.get("recommended_mode", "mode_c")]
            for kw, e in all_int.items()
            if e.get("domain_id") == dom_id
        }
        shards_content[f"{dom_id}.json"] = _serialize_domain_shard(
            dom_id, dom_meta, all_sk, all_sc, ag_idx, dom_int
        )
    deleted = indexer._load_staging_deleted_paths()
    test_names = sorted(
        {
            p.relative_to(b).as_posix()
            for b in (indexer.stage_dir / "tests", indexer.workspace_root / "tests")
            if b.is_dir()
            for p in b.rglob("test_*.py")
            if f"tests/{p.relative_to(b).as_posix()}" not in deleted
        }
    )
    d06 = {
        "domain_id": "DOM-06",
        "name": "TESTS_LOCK_CI_RELEASE",
        "version": ver,
        "release_version": rel_v,
        "milestone_anchor_id": ms_id,
        "summary": full_manifest.get("summary", {}),
        "test_suites": test_names,
        "artifacts": {
            "quality_baseline": "nk_tracking/quality_baseline.json",
            "oracle_lock": "nk_tracking/oracle_lock.json",
            "oracle_lock_holdout": "nk_tracking/oracle_lock_holdout.json",
            "governance_lock": "nk_tracking/governance_lock.json",
            "setup": "pytest.ini",
            "ci_workflow": ".github/workflows/ci.yml",
            "skill_golden_eval_set": "tests/evals/skill_golden_eval_set.json",
            "benchmark_tasks": "nk_tracking/oracle_holdout/tasks_tas_v2.json",
            "validator_charter": "nk_genome/validator/CHARTER.md",
            "validator_memories": "nk_genome/validator/memories.md",
            "calibration_manifest": (
                "nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json"
            ),
        },
    }
    shards_content["DOM-06.json"] = _compact_json(d06) + "\n"
    s_raw = full_manifest.get("summary", {})
    slim: Dict[str, Any] = {
        "version": ver,
        "generated_at": full_manifest.get("generated_at", ""),
        "shards": {f"DOM-0{i}": f"shards/DOM-0{i}.json" for i in range(7)},
        "summary": {
            "total_domains": int(s_raw.get("total_domains", 5)),
            "total_skills": int(s_raw.get("total_skills", len(all_sk))),
            "total_scripts": int(s_raw.get("total_scripts", len(all_sc))),
        },
        "domains": {
            d: {"name": m.get("name", ""), "shard": f"shards/{d}.json"}
            for d, m in sorted(full_manifest.get("domains", {}).items())
        },
        "skills_index": {
            k: {"domain_id": v.get("domain_id", "DOM-02")} for k, v in sorted(all_sk.items())
        },
        "scripts_index": {
            k: {"domain_id": v.get("domain_id", "DOM-03")} for k, v in sorted(all_sc.items())
        },
        "intent_dispatch_table": {},
        "global_hygiene_profile": {},
    }
    _shrink_slim_manifest(slim)
    return slim, shards_content


def _read_disabled_plugins(cfg: Path) -> Set[str]:
    """Legge i plugin disabilitati da config.json e dai plugin.json locali."""
    dis_p: Set[str] = set()
    cp = cfg / "config.json"
    if cp.is_file():
        try:
            c_data = json.loads(cp.read_text(encoding="utf-8"))
            plugins = c_data.get("plugins") if isinstance(c_data, dict) else None
            if isinstance(plugins, dict):
                dis_p.update(
                    k
                    for k, v in plugins.items()
                    if isinstance(v, dict) and v.get("enabled") is False
                )
        except (OSError, ValueError):
            pass
    for pj in cfg.glob("plugins/*/plugin.json"):
        try:
            pm = json.loads(pj.read_text(encoding="utf-8"))
            if isinstance(pm, dict) and pm.get("disabled") is True:
                dis_p.add(pj.parent.name)
        except (OSError, ValueError):
            pass
    return dis_p


def _collect_external_skills(cfg: Path, dis_p: Set[str]) -> Tuple[List[str], List[str], Set[str]]:
    """Raccoglie le skill esterne installate e attive sotto la directory config globale."""
    inst, active, srcs = [], [], set()
    globs = (
        list(cfg.glob("skills/*/SKILL.md"))
        + list(cfg.glob("plugins/*/skills/*/SKILL.md"))
        + list(cfg.glob("plugins/*/skills/SKILL.md"))
    )
    seen: Set[str] = set()
    for sk in sorted(globs):
        rel = sk.relative_to(cfg).as_posix()
        if rel in seen:
            continue
        seen.add(rel)
        inst.append(rel)
        pts = rel.split("/")
        if len(pts) >= 2:
            srcs.add(f"{pts[0]}/{pts[1]}" if pts[0] == "plugins" else pts[0])
            if not (pts[0] == "plugins" and pts[1] in dis_p):
                active.append(rel)
    return inst, active, srcs


__all__ = [
    "MANIFEST_MAX_BYTES",
    "SHARD_MAX_BYTES",
    "_apply_shard_dom_meta",
    "_build_dom00_json",
    "_build_shard_intents",
    "_collect_external_skills",
    "_compact_agent_entry",
    "_compact_json",
    "_compact_script_entry",
    "_compact_skill_entry",
    "_read_disabled_plugins",
    "_serialize_domain_shard",
    "_shrink_slim_manifest",
    "_trim_text",
    "build_shards_and_slim_manifest",
]
