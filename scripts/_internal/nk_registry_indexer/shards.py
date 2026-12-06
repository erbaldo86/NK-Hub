"""Costruzione compatta e reidratazione O(1) degli shard DOM-00..DOM-06."""

from __future__ import annotations

from typing import Any, Dict, Tuple

from _internal.nk_common.constants import VERSION
from _internal.nk_registry_indexer.shards_helpers import (
    MANIFEST_MAX_BYTES,
    SHARD_MAX_BYTES,
    _append_full_skill_fields,  # noqa: F401
    _build_dom00_shard,
    _collect_test_suite_names,
    _compact_agent_entry,
    _compact_classes_field,  # noqa: F401
    _compact_json,
    _compact_script_entry,
    _compact_skill_entry,
    _pack_intents_grouped,
    _trim_text,  # noqa: F401
)


def _build_domain_shard_payload(
    dom_id: str,
    dom_meta: Dict[str, Any],
    dom_skills: Dict[str, Dict[str, Any]],
    dom_scripts: Dict[str, Dict[str, Any]],
    dom_agents: Dict[str, Dict[str, Any]],
    dom_intents: Dict[str, Any],
    mode: int,
    trim_classes_only: bool = False,
) -> Dict[str, Any]:
    """Costruisce il dizionario dello shard di dominio al livello di compattazione mode."""
    dom_name = str(dom_meta.get("name", ""))
    dom_primary = str(dom_meta.get("primary_skill", ""))
    dom_obj = dict(dom_meta)
    if mode >= 1:
        dom_obj.pop("title", None)
        dom_obj.pop("description", None)
    if mode >= 3 or (mode == 2 and trim_classes_only):
        dom_obj["keywords"] = list(dom_obj.get("keywords", []))[:2]
    elif mode >= 2:
        dom_obj["keywords"] = list(dom_obj.get("keywords", []))[:4]

    intents_payload = (
        _pack_intents_grouped(dom_intents, dom_primary)
        if mode >= 1
        else dict(dom_intents)
    )
    return {
        "domain_id": dom_id,
        "domain": dom_obj,
        "skills_index": {
            k: _compact_skill_entry(v, dom_name=dom_name, compact_mode=mode)
            for k, v in dom_skills.items()
        },
        "scripts_index": {
            k: _compact_script_entry(v, compact_mode=mode, trim_classes_only=trim_classes_only)
            for k, v in dom_scripts.items()
        },
        "native_agents_index": {
            k: _compact_agent_entry(v, compact_mode=mode)
            for k, v in dom_agents.items()
        },
        "intent_dispatch_table": intents_payload,
    }


def _serialize_domain_shard_with_cap(
    dom_id: str,
    dom_meta: Dict[str, Any],
    dom_skills: Dict[str, Dict[str, Any]],
    dom_scripts: Dict[str, Dict[str, Any]],
    dom_agents: Dict[str, Dict[str, Any]],
    dom_intents: Dict[str, Any],
    max_bytes: int = SHARD_MAX_BYTES,
) -> str:
    """Serializza lo shard DOM-01..DOM-05 garantendo dimensione compatta entro il budget."""
    last_raw = ""
    for mode, trim_cls in ((0, False), (1, False), (1, True), (2, False), (2, True), (3, False), (3, True)):
        payload = _build_domain_shard_payload(
            dom_id=dom_id,
            dom_meta=dom_meta,
            dom_skills=dom_skills,
            dom_scripts=dom_scripts,
            dom_agents=dom_agents,
            dom_intents=dom_intents,
            mode=mode,
            trim_classes_only=trim_cls,
        )
        last_raw = _compact_json(payload) + "\n"
        if len(last_raw.encode("utf-8")) <= max_bytes:
            return last_raw
    return last_raw


def _build_dom06_shard(indexer: Any, full_manifest: Dict[str, Any]) -> str:
    """Serializza lo shard DOM-06 (Suite Test, Lock e Artefatti CI/Release)."""
    dom06_payload: Dict[str, Any] = {
        "domain_id": "DOM-06",
        "name": "TESTS_LOCK_CI_RELEASE",
        "version": full_manifest.get("version", VERSION),
        "release_version": full_manifest.get("release_version", VERSION),
        "milestone_anchor_id": full_manifest.get("milestone_anchor_id", ""),
        "summary": full_manifest.get("summary", {}),
        "test_suites": _collect_test_suite_names(indexer),
        "artifacts": {
            "quality_baseline": "nk_tracking/quality_baseline.json",
            "oracle_lock": "nk_tracking/oracle_lock.json",
            "oracle_lock_holdout": "nk_tracking/oracle_lock_holdout.json",
            "governance_lock": "nk_tracking/governance_lock.json",
            "tensor_rsi_lock": "nk_tracking/tensor_rsi_lock.json",
            "setup": "pytest.ini",
            "ci_workflow": ".github/workflows/ci.yml",
            "skill_golden_eval_set": "tests/evals/skill_golden_eval_set.json",
            "benchmark_tasks": "nk_tracking/oracle_holdout/tasks_tas_v2.json",
        },
    }
    return _compact_json(dom06_payload) + "\n"


def _filter_by_domain(items: Dict[str, Dict[str, Any]], dom_id: str) -> Dict[str, Dict[str, Any]]:
    """Filtra una mappa di entita appartenenti al dominio dom_id."""
    return {k: v for k, v in items.items() if v.get("domain_id") == dom_id}


def _manifest_utf8_bytes(slim_manifest: Dict[str, Any]) -> int:
    """Restituisce la dimensione UTF-8 del manifesto compatto serializzato."""
    return len(_compact_json(slim_manifest).encode("utf-8"))


def _trim_slim_manifest_accessories(slim_manifest: Dict[str, Any]) -> None:
    """Riduce solo i campi accessori non obbligatori preservando intent_dispatch_table e global_hygiene_profile."""
    if _manifest_utf8_bytes(slim_manifest) <= MANIFEST_MAX_BYTES:
        return
    for d_info in slim_manifest["domains"].values():
        d_info.pop("shard", None)
    if _manifest_utf8_bytes(slim_manifest) <= MANIFEST_MAX_BYTES:
        return
    slim_manifest["scripts_index"] = {k: {} for k in slim_manifest["scripts_index"]}
    if _manifest_utf8_bytes(slim_manifest) <= MANIFEST_MAX_BYTES:
        return
    slim_manifest["skills_index"] = {k: {} for k in slim_manifest["skills_index"]}
    if _manifest_utf8_bytes(slim_manifest) <= MANIFEST_MAX_BYTES:
        return
    slim_manifest.pop("summary", None)
    for d_info in slim_manifest["domains"].values():
        d_info.pop("name", None)


def _build_slim_manifest(
    full_manifest: Dict[str, Any],
    shards_map: Dict[str, str],
    all_skills: Dict[str, Any],
    all_scripts: Dict[str, Any],
) -> Dict[str, Any]:
    """Costruisce il dizionario slim_manifest sotto MANIFEST_MAX_BYTES con igiene neutrale."""
    summary_raw = full_manifest.get("summary", {})
    slim_manifest: Dict[str, Any] = {
        "version": full_manifest.get("version", VERSION),
        "generated_at": full_manifest.get("generated_at", ""),
        "shards": shards_map,
        "summary": {
            "total_domains": int(summary_raw.get("total_domains", 5)),
            "total_skills": int(summary_raw.get("total_skills", len(all_skills))),
            "total_scripts": int(summary_raw.get("total_scripts", len(all_scripts))),
        },
        "domains": {
            dom_id: {"name": dom_meta.get("name", ""), "shard": f"shards/{dom_id}.json"}
            for dom_id, dom_meta in sorted(full_manifest.get("domains", {}).items())
        },
        "skills_index": {
            sk_name: {"domain_id": sk_meta.get("domain_id", "DOM-02")}
            for sk_name, sk_meta in sorted(all_skills.items())
        },
        "scripts_index": {
            sc_name: {"domain_id": sc_meta.get("domain_id", "DOM-03")}
            for sc_name, sc_meta in sorted(all_scripts.items())
        },
        "intent_dispatch_table": {},
        "global_hygiene_profile": {},
    }
    _trim_slim_manifest_accessories(slim_manifest)
    final_bytes = _manifest_utf8_bytes(slim_manifest)
    if final_bytes > MANIFEST_MAX_BYTES:
        raise ValueError(
            f"Manifesto slim supera il budget {MANIFEST_MAX_BYTES} B ({final_bytes} B) anche con sole chiavi obbligatorie."
        )
    return slim_manifest


def build_shards_and_slim_manifest(
    indexer: Any, full_manifest: Dict[str, Any]
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Costruisce il manifesto leggero (<= 3.150 B) e i 7 shard DOM-00..DOM-06 (<= 4.700 B)."""
    shards_map = {f"DOM-0{i}": f"shards/DOM-0{i}.json" for i in range(7)}
    shards_content: Dict[str, str] = {"DOM-00.json": _build_dom00_shard(full_manifest)}

    native_agents = full_manifest.get("native_agents_index", {})
    all_skills = full_manifest.get("skills_index", {})
    all_scripts = full_manifest.get("scripts_index", {})
    all_intents = full_manifest.get("intent_dispatch_table", {})

    for dom_id, dom_meta in sorted(full_manifest.get("domains", {}).items()):
        dom_intents = {
            kw: [entry.get("primary_agent", ""), entry.get("recommended_mode", "mode_c")]
            for kw, entry in all_intents.items()
            if entry.get("domain_id") == dom_id
        }
        shards_content[f"{dom_id}.json"] = _serialize_domain_shard_with_cap(
            dom_id=dom_id,
            dom_meta=dom_meta,
            dom_skills=_filter_by_domain(all_skills, dom_id),
            dom_scripts=_filter_by_domain(all_scripts, dom_id),
            dom_agents=_filter_by_domain(native_agents, dom_id),
            dom_intents=dom_intents,
        )

    shards_content["DOM-06.json"] = _build_dom06_shard(indexer, full_manifest)
    slim_manifest = _build_slim_manifest(full_manifest, shards_map, all_skills, all_scripts)
    return slim_manifest, shards_content


from _internal.nk_registry_indexer.shards_rehydrate import (
    rehydrate_manifest_from_shards,  # noqa: E402,F401
)
