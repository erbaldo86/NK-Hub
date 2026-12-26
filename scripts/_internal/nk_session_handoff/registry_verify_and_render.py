# -*- coding: utf-8 -*-
# [ROLE]: Registry GT-14/CRIT-01 audit helpers, SKILL_INDEX renderer, and verify mixin.
"""Helper di audit GT-14/CRIT-01, rendering SKILL_INDEX.md e verifica registro O(1)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_session_handoff.cli import rehydrate_manifest_from_shards
from _internal.nk_session_handoff.registry_taxonomy import (
    CRIT01_FORBIDDEN_TOOLS,
    DOMAIN_TAXONOMY,
    SHARD_MAX_BYTES,
    collect_internal_integrity_index,
    parse_skill_metadata_impl,
    resolve_skill_native_subagent_impl,
)

_RO_AGENT_NAMES = frozenset({"NK-RSI-Auditor", "NK-Arch-Specifier", "NK-Security-DAST-Auditor"})
_ALLOWED_RO_TOOLS = frozenset(
    {
        "read_file",
        "grep_search",
        "find_by_name",
        "list_dir",
        "view_file_outline",
        "view_code_item",
        "send_message",
    }
)
_WRITE_TOOLS_SET = frozenset(
    {"write_file", "edit_file", "run_command", "write_to_file", "replace_file_content"}
)
_SPECIFIER_FORBIDDEN = frozenset({"run_command", "manage_task", "search_web", "generate_image"})
_PRIVILEGED_SKILLS = frozenset({"NK-Master-Hub", "NK-Session-Controller", "NK-Orchestrator"})


def _scan_schemas_py_dir(
    schemas_dir: Path, is_prod: bool, out: Dict[str, Tuple[Path, os.stat_result]], deleted: Set[str]
) -> None:
    for se in os.scandir(schemas_dir):
        sc_k = f"schemas/{se.name}"
        if (
            not se.is_file(follow_symlinks=False)
            or not se.name.endswith(".py")
            or se.name == "__init__.py"
        ):
            continue
        if sc_k not in out and not (is_prod and f"scripts/{sc_k}" in deleted):
            out[sc_k] = (Path(se.path), se.stat(follow_symlinks=False))


def _scan_dir_py_scripts(
    base: Path, is_prod: bool, out: Dict[str, Tuple[Path, os.stat_result]], deleted: Set[str]
) -> None:
    if not base.is_dir():
        return
    for entry in os.scandir(base):
        if (
            entry.is_file(follow_symlinks=False)
            and entry.name.endswith(".py")
            and entry.name != "__init__.py"
        ):
            if entry.name not in out and not (is_prod and f"scripts/{entry.name}" in deleted):
                out[entry.name] = (Path(entry.path), entry.stat(follow_symlinks=False))
        elif entry.is_dir(follow_symlinks=False) and entry.name == "schemas":
            _scan_schemas_py_dir(Path(entry.path), is_prod, out, deleted)


def _audit_ro_native_agent(
    ag: str, meta: Dict[str, Any], live: Dict[str, Any], tools: List[str]
) -> List[str]:
    issues: List[str] = []
    if (
        meta.get("enable_write_tools")
        or live.get("enable_write_tools")
        or any(t in _WRITE_TOOLS_SET for t in tools)
    ):
        issues.append(
            f"Violazione GT-14: enable_write_tools attivo sull'Auditor / nodo read-only {ag}"
        )
    if bad := sorted(t for t in tools if t not in _ALLOWED_RO_TOOLS):
        issues.append(f"Violazione GT-14: tool non permessi {bad} sul nodo read-only '{ag}'.")
    return issues


def _audit_forbidden_agent_tools(ag: str, tools: List[str]) -> List[str]:
    issues: List[str] = []
    if ag == "NK-Specifier-Agent" and (
        bad_s := sorted(t for t in tools if t in _SPECIFIER_FORBIDDEN)
    ):
        issues.append(f"Violazione GT-14: tool vietati {bad_s} sul Sub-Agente '{ag}'.")
    if ph := sorted(t for t in tools if t in CRIT01_FORBIDDEN_TOOLS or str(t).startswith("mcp_")):
        issues.append(
            f"Violazione CRIT-01 / Runtime 2.0: "
            f"tool MCP fantasma o vietati {ph} sul Sub-Agente '{ag}'."
        )
    return issues


def _audit_single_native_agent(ag: str, meta: Dict[str, Any], live: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    tools = list(live.get("tools", [])) if "tools" in live else list(meta.get("tools", []))
    if (
        meta.get("enable_subagent_tools")
        or live.get("enable_subagent_tools")
        or any(t in ("invoke_subagent", "define_subagent") for t in tools)
    ):
        issues.append(
            f"Violazione RULE-01 (2-Tier): enable_subagent_tools attivo sul Sub-Agente '{ag}'."
        )
    if meta.get("enable_mcp_tools") or live.get("enable_mcp_tools"):
        issues.append(f"Violazione CRIT-01: enable_mcp_tools attivo sul Sub-Agente '{ag}'.")
    if ag in _RO_AGENT_NAMES or "auditor" in ag.lower():
        issues.extend(_audit_ro_native_agent(ag, meta, live, tools))
    issues.extend(_audit_forbidden_agent_tools(ag, tools))
    return issues


def _audit_single_skill(sk: str, meta: Dict[str, Any], live: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    if meta.get("enable_mcp_tools") or live.get("enable_mcp_tools"):
        issues.append(f"Violazione CRIT-01: enable_mcp_tools attivo sulla Skill '{sk}'.")
    sk_t = list(live.get("tools", [])) if "tools" in live else list(meta.get("tools", []))
    if ph := sorted(t for t in sk_t if t in CRIT01_FORBIDDEN_TOOLS or str(t).startswith("mcp_")):
        issues.append(f"Violazione CRIT-01 / Runtime 2.0: tool vietati {ph} sulla Skill '{sk}'.")
    return issues


def _skill_mode_from_parsed(
    parsed: Dict[str, Any], dom_id: str, mode_map: Dict[str, str], valid_m: Tuple[str, ...]
) -> str:
    if bool(parsed.get("read_only", False)):
        return "mode_d"
    raw_mode = str(parsed.get("default_mode", "") or "").strip().lower()
    return raw_mode if raw_mode in valid_m else mode_map.get(dom_id, "mode_c")


def _extract_skill_route_tuple(
    sk_name: str,
    resolved: Path,
    fallback_dom: str,
    mode_map: Dict[str, str],
    valid_m: Tuple[str, ...],
) -> Optional[Tuple[str, str, str, str, Tuple[str, ...]]]:
    parsed = parse_skill_metadata_impl(resolved.read_text(encoding="utf-8-sig", errors="replace"))
    if str(parsed.get("dashboard_node") or "") == "Hub":
        return None
    dom_id = str(parsed.get("domain_id") or "").strip().upper()
    dom_id = dom_id if dom_id in DOMAIN_TAXONOMY else fallback_dom
    dom_name = str(parsed.get("sector") or DOMAIN_TAXONOMY[dom_id]["name"])
    kws = tuple(
        dict.fromkeys(
            str(k).strip().lower()
            for k in (*parsed.get("priority_keywords", ()), *parsed.get("routing_keywords", ()))
            if str(k).strip()
        )
    )
    if not kws:
        return None
    return (
        sk_name,
        dom_id,
        dom_name,
        _skill_mode_from_parsed(parsed, dom_id, mode_map, valid_m),
        kws,
    )


class _NKRegistryVerifyAndRenderMixin:
    """Mixin di rendering SKILL_INDEX.md, caricamento manifesto e verifica integrita O(1)."""

    def render_skill_index_markdown(self: Any, manifest: Dict[str, Any]) -> str:
        """Genera SKILL_INDEX.md compatto, portabile e conforme allo standard ASD-STE100."""
        s = manifest["summary"]
        summary_line = (
            f"Manifesto `{manifest['version']}` con `{s['total_domains']}` domini (`7` shard), "
            f"`{s['total_skills']}` skill e `{s['total_scripts']}` script."
        )
        lines = [
            "---",
            'title: "NK Genome: Skill Index O(1)"',
            f'version: "{manifest["version"]}"',
            f'release_version: "{manifest.get("release_version", self.RELEASE_VERSION)}"',
            'rsi_profile: "ste100_rsi"',
            "---",
            "",
            "# Indice Skill O(1) (`SKILL_INDEX.md`)",
            "",
            summary_line,
            "",
            "## 1. Domini Funzionali (`DOM-01..DOM-05`)",
            "",
            "| ID | Nome | Skill Primaria | Skill | Script | Shard |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for did, di in sorted(manifest["domains"].items()):
            lines.append(
                f"| {did} | {di['name']} | {di['primary_skill']} | "
                f"{len(di['skills'])} | {len(di['scripts'])} | `shards/{did}.json` |"
            )
        lines.extend(
            [
                "",
                "## 2. Skill Canoniche",
                "",
                "| Skill | Dominio | Sub-Agente | Livello | SHA-256 |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for sk_n, sk_m in sorted(manifest["skills_index"].items()):
            sub_ag = sk_m.get("native_subagent") or resolve_skill_native_subagent_impl(
                sk_n, sk_m.get("domain_id", "DOM-02")
            )
            lines.append(
                f"| {sk_n} | {sk_m['domain_id']} | {sub_ag} | "
                f"{sk_m['thinking_level']} | {sk_m['sha256'][:8]} |"
            )
        lines.extend(
            [
                "",
                "## 3. Script, Igiene e Lookup",
                "",
                "Profilo igiene globale: isolamento workspace O(1) portabile attivo.",
                "Dettagli CLI e SHA script risiedono in `shards/DOM-00.json`..`DOM-06.json`.",
                "Usa `nk_session_handoff.py --verify-registry` per controllo O(1).",
                "",
            ]
        )
        return "\n".join(lines)

    def load_manifest(self: Any) -> Optional[Dict[str, Any]]:
        """Carica nk_registry_manifest.json con overlay staging e reidratazione shard."""
        for cand in (
            self.stage_dir / "nk_genome" / "nk_registry_manifest.json",
            self.workspace_root / "nk_genome" / "nk_registry_manifest.json",
            self.workspace_root / "genome" / "nk_registry_manifest.json",
        ):
            if not cand.is_file():
                continue
            try:
                st = cand.stat()
                ck = (str(cand), st.st_mtime_ns, st.st_size)
                if ck in type(self)._MANIFEST_CACHE:
                    return type(self)._MANIFEST_CACHE[ck]
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    if "shards" in data:
                        data = rehydrate_manifest_from_shards(cand, data)
                    type(self)._MANIFEST_CACHE[ck] = data
                    return data
            except (OSError, ValueError):
                continue
        return None

    def verify_gt14_crit01_governance(self: Any) -> Dict[str, Any]:
        """Verifica la conformita GT-14 e CRIT-01 direttamente sui file overlay su disco."""
        ag_m, sk_m = self._collect_priority_native_agents(), self._collect_priority_skills()
        issues = self._audit_gt14_crit01_entries(ag_m, sk_m)
        return {
            "passed": not issues,
            "agents_checked": len(ag_m),
            "skills_checked": len(sk_m),
            "issues": issues,
        }

    def audit_twin_manifest_parity(self: Any) -> Dict[str, Any]:
        """Verifica parita Single-SSOT tra manifesti agenti e manifesto registro."""
        ag_m, del_rel, manifest = (
            self._collect_priority_native_agents(),
            self._load_staging_deleted_paths(),
            self.load_manifest(),
        )
        m_ag = manifest.get("native_agents_index", {}) if isinstance(manifest, dict) else {}
        mismatches, viols = [], []
        for ag, (src_p, _) in sorted(ag_m.items()):
            rel_t = f".agents/plugins/nk-gate/agents/{ag}.md"
            if src_p.parent.name == "agents" and src_p.parent.parent.name == "nk-gate":
                if rel_t in del_rel or not src_p.is_file():
                    mismatches.append(ag)
                    viols.append(f"Manifesto Single-SSOT mancante o eliminato: {rel_t}")
                elif m_ag and (
                    ag not in m_ag
                    or not self._sha256_matches_eol_normalized(
                        src_p, self._compute_sha256(src_p), str(m_ag[ag].get("sha256", ""))
                    )
                ):
                    mismatches.append(ag)
                    viols.append(
                        f"Drift manifesto Single-SSOT per {ag}: "
                        "eseguire nk_session_handoff.py --sync-registry"
                    )
        return {
            "passed": not mismatches,
            "skipped": False,
            "checked_agents": len(ag_m),
            "mismatches": mismatches,
            "violations": viols,
        }

    def _verify_entry_hashes(
        self: Any,
        kind_plural: str,
        kind_sg: str,
        live_map: Dict[str, Tuple[Path, os.stat_result]],
        mf_map: Dict[str, Any],
        *,
        expected_is_mf: bool = False,
    ) -> List[str]:
        if set(live_map) != set(mf_map):
            exp, got = (
                (len(mf_map), len(live_map)) if expected_is_mf else (len(live_map), len(mf_map))
            )
            return [f"Conteggio o nomi {kind_plural} disallineati: atteso {exp}, trovato {got}"]
        return [
            f"Drift SHA-256 rilevato su{kind_sg}: {k}"
            for k, (rp, _) in live_map.items()
            if not self._sha256_matches_eol_normalized(
                rp, self._compute_sha256(rp), mf_map[k].get("sha256", "")
            )
        ]

    def _verify_shards_budget(self: Any, g_dir: Path) -> List[str]:
        issues: List[str] = []
        s_dir = (
            (self.stage_dir / "nk_genome" / "shards")
            if (self.stage_dir / "nk_genome" / "nk_registry_manifest.json").is_file()
            else (g_dir / "shards")
        )
        if not s_dir.is_dir():
            return issues
        if not (s_dir / "DOM-00.json").is_file():
            issues.append("Shard obbligatorio DOM-00.json mancante.")
        issues.extend(
            f"Shard {sp.name} supera il limite {SHARD_MAX_BYTES}B."
            for sp in sorted(s_dir.glob("DOM-*.json"))
            if sp.stat().st_size > SHARD_MAX_BYTES
        )
        return issues

    def _verify_internal_integrity(self: Any) -> List[str]:
        stg_idx = self.stage_dir / "nk_tracking" / "internal_integrity_index.json"
        idx_p = (
            stg_idx
            if stg_idx.is_file()
            else (self.workspace_root / "nk_tracking" / "internal_integrity_index.json")
        )
        if not idx_p.is_file():
            return ["Indice obbligatorio nk_tracking/internal_integrity_index.json mancante."]
        raw_rec = json.loads(idx_p.read_text(encoding="utf-8")).get("files", {})
        rec_f = {
            k: v
            for k, v in raw_rec.items()
            if isinstance(v, dict) and v.get("kind") in ("internal", "schema")
        }
        raw_live = collect_internal_integrity_index(
            self.workspace_root,
            self.stage_dir,
            self._load_staging_deleted_paths(),
            hash_cache=type(self)._HASH_CACHE,
            include_tests=False,
            include_loc=False,
        ).get("files", {})
        live_f = {
            k: v
            for k, v in raw_live.items()
            if isinstance(v, dict) and v.get("kind") in ("internal", "schema")
        }
        issues: List[str] = []
        if miss := sorted(set(live_f) - set(rec_f)):
            issues.append(
                f"Moduli internal/schema mancanti da internal_integrity_index.json "
                f"({len(miss)}): {miss[:10]}"
            )
        if ext := sorted(set(rec_f) - set(live_f)):
            issues.append(
                f"Moduli internal/schema obsoleti in internal_integrity_index.json "
                f"({len(ext)}): {ext[:10]}"
            )
        if dr := sorted(
            k
            for k in (set(live_f) & set(rec_f))
            if live_f[k].get("sha256") != rec_f[k].get("sha256")
        ):
            issues.append(f"Drift SHA-256 in internal_integrity_index.json ({len(dr)}): {dr[:10]}")
        return issues

    def _verify_shards_and_integrity(self: Any, g_dir: Path) -> List[str]:
        return self._verify_shards_budget(g_dir) + self._verify_internal_integrity()

    def verify(self: Any) -> Dict[str, Any]:
        """Verifica hash SHA-256, guardie GT-14, shard DOM-00..06 e internal_integrity_index."""
        t0 = time.perf_counter()
        mf, (g_dir, is_leg) = self.load_manifest(), self.resolve_genome_dir(self.workspace_root)
        if mf is None:
            return {
                "status": "MISSING_MANIFEST",
                "passed": False,
                "genome_dir": str(g_dir),
                "is_legacy_genome": is_leg,
                "unindexed_files": [],
                "issues": ["nk_registry_manifest.json non trovato in staging o root."],
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        issues = [
            f"Chiave obbligatoria mancante nel manifesto: {k}"
            for k in (
                "version",
                "domains",
                "skills_index",
                "scripts_index",
                "intent_dispatch_table",
                "global_hygiene_profile",
            )
            if k not in mf
        ]
        doms = mf.get("domains", {})
        issues.extend(
            f"Dominio tassonomico mancante: {d}"
            for d in ("DOM-01", "DOM-02", "DOM-03", "DOM-04", "DOM-05")
            if d not in doms
        )
        sk_map, m_sk = self._collect_priority_skills(), mf.get("skills_index", {})
        sc_map, m_sc = self._collect_priority_scripts(), mf.get("scripts_index", {})
        ag_map, m_ag = self._collect_priority_native_agents(), mf.get("native_agents_index", {})
        issues.extend(self._verify_entry_hashes("skill", "lla skill", sk_map, m_sk))
        issues.extend(self._verify_entry_hashes("script", "llo script", sc_map, m_sc))
        if "native_agents_index" in mf:
            issues.extend(
                self._verify_entry_hashes(
                    "native agents", "l sub-agente nativo", ag_map, m_ag, expected_is_mf=True
                )
            )
        issues.extend(self._audit_gt14_crit01_entries(ag_map, sk_map, m_ag, m_sk))
        issues.extend(self._verify_shards_and_integrity(g_dir))
        passed = not issues
        return {
            "status": "VALID" if passed else "DRIFT_DETECTED",
            "passed": passed,
            "genome_dir": str(g_dir),
            "is_legacy_genome": is_leg,
            "total_domains": len(doms),
            "total_skills": len(m_sk),
            "total_scripts": len(m_sc),
            "total_native_agents": len(m_ag),
            "unindexed_files": sorted(set(sc_map) - set(m_sc)),
            "issues": issues,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }


__all__ = [
    "_ALLOWED_RO_TOOLS",
    "_NKRegistryVerifyAndRenderMixin",
    "_PRIVILEGED_SKILLS",
    "_RO_AGENT_NAMES",
    "_SPECIFIER_FORBIDDEN",
    "_WRITE_TOOLS_SET",
    "_audit_forbidden_agent_tools",
    "_audit_ro_native_agent",
    "_audit_single_native_agent",
    "_audit_single_skill",
    "_extract_skill_route_tuple",
    "_scan_dir_py_scripts",
    "_scan_schemas_py_dir",
    "_skill_mode_from_parsed",
]
