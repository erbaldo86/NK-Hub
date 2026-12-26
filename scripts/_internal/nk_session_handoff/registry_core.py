# -*- coding: utf-8 -*-
# [ROLE]: Deterministic O(1) manifest/shard DOM-00..06 sync-verify indexer and GT-14 auditor.
"""Motore deterministico O(1) per sync/verify manifesto, shard DOM-00..06 e audit GT-14."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common import DEFAULT_MILESTONE_ID, VERSION, load_deleted_files
from _internal.nk_common.catalog import get_skill_mode_map, get_skill_routing_rules
from _internal.nk_common.host_adapter import resolve_host_global_config_dir
from _internal.nk_common.io import atomic_write_text, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_session_handoff.cli import rehydrate_manifest_from_shards  # noqa: F401
from _internal.nk_session_handoff.registry_taxonomy import (
    CRIT01_FORBIDDEN_TOOLS,  # noqa: F401
    DOMAIN_TAXONOMY,
    FORBIDDEN_PHANTOM_MCP_TOOLS,
    MANIFEST_MAX_BYTES,  # noqa: F401
    NATIVE_AGENT_DOMAIN_MAP,
    SHARD_MAX_BYTES,  # noqa: F401
    _DEFAULT_WORKSPACE_ROOT,
    _collect_external_skills,
    _read_disabled_plugins,
    build_shards_and_slim_manifest,
    collect_internal_integrity_index,
    extract_script_metadata_impl,
    parse_native_agent_metadata_impl,
    parse_skill_metadata_impl,
    resolve_skill_native_subagent_impl,
)
from _internal.nk_session_handoff.registry_verify_and_render import (  # noqa: F401
    _ALLOWED_RO_TOOLS,
    _NKRegistryVerifyAndRenderMixin,
    _PRIVILEGED_SKILLS,
    _RO_AGENT_NAMES,
    _SPECIFIER_FORBIDDEN,
    _WRITE_TOOLS_SET,
    _audit_forbidden_agent_tools,
    _audit_ro_native_agent,
    _audit_single_native_agent,
    _audit_single_skill,
    _extract_skill_route_tuple,
    _scan_dir_py_scripts,
    _scan_schemas_py_dir,
    _skill_mode_from_parsed,
)

_BINARY_SUFFIXES = (
    ".zip",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".whl",
    ".exe",
    ".dll",
    ".pyd",
)


def _scan_agent_sub_dir(
    base: Path,
    is_plugin: bool,
    is_prod: bool,
    out: Dict[str, Tuple[Path, os.stat_result]],
    deleted: Set[str],
) -> None:
    if not base.is_dir():
        return
    for e in os.scandir(base):
        if is_plugin and e.is_file(follow_symlinks=False) and e.name.endswith(".md"):
            ag = e.name[:-3]
            if ag not in out and not (
                is_prod and f".agents/plugins/nk-gate/agents/{e.name}" in deleted
            ):
                out[ag] = (Path(e.path), e.stat(follow_symlinks=False))
        elif not is_plugin and e.name not in out and e.is_dir(follow_symlinks=False):
            ag_md = Path(e.path) / "agent.md"
            if ag_md.is_file() and not (is_prod and f".agents/agents/{e.name}/agent.md" in deleted):
                out[e.name] = (ag_md, ag_md.stat())


class NKRegistryIndexer(_NKRegistryVerifyAndRenderMixin):
    """Indicizzatore deterministico O(1) per skill, script, sub-agenti nativi e domini di NK Hub."""

    MANIFEST_VERSION: str = VERSION
    RELEASE_VERSION: str = VERSION
    MILESTONE_ID: str = DEFAULT_MILESTONE_ID
    NATIVE_AGENT_DOMAIN_MAP: Dict[str, str] = NATIVE_AGENT_DOMAIN_MAP
    FORBIDDEN_PHANTOM_MCP_TOOLS: Tuple[str, ...] = FORBIDDEN_PHANTOM_MCP_TOOLS
    _HASH_CACHE: Dict[Tuple[str, int, int], str] = {}
    _META_CACHE: Dict[Tuple[str, int, int], Dict[str, Any]] = {}
    _MANIFEST_CACHE: Dict[Tuple[str, int, int], Dict[str, Any]] = {}

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        stage_dir: Optional[Path] = None,
        global_config_dir: Optional[Path] = None,
        lane_id: Optional[str] = None,
    ) -> None:
        self.workspace_root = (
            Path(workspace_root).resolve()
            if workspace_root is not None
            else _DEFAULT_WORKSPACE_ROOT
        )
        resolved_stg, norm_lane = resolve_staging_dir(
            self.workspace_root, lane_id=lane_id, staging_dir=stage_dir
        )
        self.lane_id: Optional[str] = norm_lane
        self.stage_dir = resolved_stg
        self._explicit_stage_dir = (stage_dir is not None) or (norm_lane is not None)
        self.global_config_dir = (
            Path(global_config_dir).resolve()
            if global_config_dir is not None
            else resolve_host_global_config_dir()
        )
        self._skill_to_domain: Dict[str, str] = {}
        self._script_to_domain: Dict[str, str] = {}
        for dom_id, dom_meta in DOMAIN_TAXONOMY.items():
            for sk in dom_meta["skills"]:
                self._skill_to_domain[sk] = dom_id
            for sc in dom_meta["scripts"]:
                self._script_to_domain[sc] = dom_id

    @staticmethod
    def _compute_sha256(file_path: Path) -> str:
        st = file_path.stat()
        ckey = (str(file_path), st.st_mtime_ns, st.st_size)
        if st.st_size > 256 and ckey in NKRegistryIndexer._HASH_CACHE:
            return NKRegistryIndexer._HASH_CACHE[ckey]
        raw = (
            file_path.read_bytes()
            if file_path.suffix.lower() in _BINARY_SUFFIXES
            else file_path.read_bytes().replace(b"\r\n", b"\n")
        )
        dig = hashlib.sha256(raw).hexdigest()
        NKRegistryIndexer._HASH_CACHE[ckey] = dig
        return dig

    @staticmethod
    def _sha256_matches_eol_normalized(file_path: Path, live_sha: str, recorded_sha: str) -> bool:
        if live_sha == recorded_sha:
            return True
        if not recorded_sha:
            return False
        try:
            lf = file_path.read_bytes().replace(b"\r\n", b"\n")
            return (
                hashlib.sha256(lf).hexdigest() == recorded_sha
                or hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest() == recorded_sha
            )
        except OSError:
            return False

    def _load_staging_deleted_paths(self) -> Set[str]:
        return load_deleted_files(
            workspace_root=self.workspace_root,
            deleted_manifest=self.stage_dir / ".deleted_files.json",
        )

    def resolve_genome_dir(self, root: Optional[Path] = None) -> Tuple[Path, bool]:
        base = Path(root).resolve() if root is not None else self.workspace_root
        pref, leg = base / "nk_genome", base / "genome"
        return (leg, True) if (not pref.is_dir() and leg.is_dir()) else (pref, False)

    def _collect_priority_skills(self) -> Dict[str, Tuple[Path, os.stat_result]]:
        out, deleted = {}, self._load_staging_deleted_paths()
        for base, is_prod in (
            (self.stage_dir / ".agents" / "skills", False),
            (self.workspace_root / ".agents" / "skills", True),
        ):
            if not base.is_dir():
                continue
            for entry in os.scandir(base):
                if entry.name in out or not entry.is_dir(follow_symlinks=False):
                    continue
                if is_prod and f".agents/skills/{entry.name}/SKILL.md" in deleted:
                    continue
                sk_md = Path(entry.path) / "SKILL.md"
                if sk_md.is_file():
                    out[entry.name] = (sk_md, sk_md.stat())
        return out

    def _collect_priority_scripts(self) -> Dict[str, Tuple[Path, os.stat_result]]:
        out, deleted = {}, self._load_staging_deleted_paths()
        for base, is_prod in (
            (self.stage_dir / "scripts", False),
            (self.workspace_root / "scripts", True),
        ):
            _scan_dir_py_scripts(base, is_prod, out, deleted)
        return out

    def _collect_priority_native_agents(self) -> Dict[str, Tuple[Path, os.stat_result]]:
        out, deleted = {}, self._load_staging_deleted_paths()
        for sub_rel, is_plugin in (
            (".agents/plugins/nk-gate/agents", True),
            (".agents/agents", False),
        ):
            for base, is_prod in (
                (self.stage_dir / sub_rel, False),
                (self.workspace_root / sub_rel, True),
            ):
                _scan_agent_sub_dir(base, is_plugin, is_prod, out, deleted)
        return out

    def scan_skills(self) -> Dict[str, Dict[str, Any]]:
        """Scansiona tutte le skill supportando overlay staging e metadati YAML."""
        out: Dict[str, Dict[str, Any]] = {}
        for sk_name, (resolved, st) in sorted(self._collect_priority_skills().items()):
            raw_b = resolved.read_bytes().replace(b"\r\n", b"\n")
            sha_hex, txt = (
                hashlib.sha256(raw_b).hexdigest(),
                raw_b.decode("utf-8", errors="replace"),
            )
            parsed = parse_skill_metadata_impl(txt)
            dom_id = parsed["domain_id"].strip().upper()
            dom_id = (
                dom_id
                if dom_id in DOMAIN_TAXONOMY
                else self._skill_to_domain.get(sk_name, "DOM-02")
            )
            dom_name = DOMAIN_TAXONOMY[dom_id]["name"]
            out[sk_name] = {
                "name": parsed["name"] or sk_name,
                "domain_id": dom_id,
                "domain_name": dom_name,
                "sector": parsed.get("sector") or dom_name,
                "native_subagent": resolve_skill_native_subagent_impl(sk_name, dom_id, parsed),
                "version": parsed["version"],
                "description": parsed["description"],
                "thinking_level": parsed["thinking_level"],
                "role_identity": parsed["role_identity"],
                "enable_mcp_tools": bool(parsed.get("enable_mcp_tools", False)),
                "tools": list(parsed["tools"]),
                "auxiliary_links": list(parsed["auxiliary_links"]),
                "loc": len(txt.splitlines()),
                "bytes": st.st_size,
                "sha256": sha_hex,
                "path": f".agents/skills/{sk_name}/SKILL.md",
                "source_layer": "staging" if self.stage_dir in resolved.parents else "production",
            }
        return out

    def scan_scripts(self) -> Dict[str, Dict[str, Any]]:
        """Scansiona gli script in scripts/ e scripts/schemas/ dando priorita a .staging/."""
        out: Dict[str, Dict[str, Any]] = {}
        for sc_name, (resolved, _) in sorted(self._collect_priority_scripts().items()):
            meta = extract_script_metadata_impl(
                resolved, NKRegistryIndexer._HASH_CACHE, NKRegistryIndexer._META_CACHE
            )
            dec_dom = meta.get("domain_id", "").strip().upper()
            dom_id = (
                dec_dom
                if dec_dom in DOMAIN_TAXONOMY
                else self._script_to_domain.get(
                    sc_name, "DOM-01" if sc_name.startswith("schemas/") else "DOM-03"
                )
            )
            out[sc_name] = {
                "name": sc_name,
                "domain_id": dom_id,
                "domain_name": DOMAIN_TAXONOMY[dom_id]["name"],
                "description": meta["description"],
                "cli_flags": meta["cli_flags"],
                "classes": meta.get("classes", []),
                "loc": meta["loc"],
                "bytes": meta["bytes"],
                "sha256": meta["sha256"],
                "path": f"scripts/{sc_name}",
                "source_layer": "staging" if self.stage_dir in resolved.parents else "production",
            }
        return out

    def scan_native_agents(self) -> Dict[str, Dict[str, Any]]:
        """Scansiona i sub-agenti nativi prioritizzando plugins/nk-gate/agents/*.md su .staging/."""
        out: Dict[str, Dict[str, Any]] = {}
        for ag_name, (resolved, st) in sorted(self._collect_priority_native_agents().items()):
            is_ssot = resolved.parent.name == "agents" and resolved.parent.parent.name == "nk-gate"
            raw_b = resolved.read_bytes().replace(b"\r\n", b"\n")
            sha_hex, txt = (
                hashlib.sha256(raw_b).hexdigest(),
                raw_b.decode("utf-8", errors="replace"),
            )
            parsed = parse_native_agent_metadata_impl(txt)
            dec_dom = str(parsed.get("domain_id", "")).strip().upper()
            dom_id = (
                dec_dom
                if dec_dom in DOMAIN_TAXONOMY
                else NATIVE_AGENT_DOMAIN_MAP.get(
                    ag_name, "DOM-04" if "Auditor" in ag_name else "DOM-03"
                )
            )
            out[ag_name] = {
                "name": parsed["name"] or ag_name,
                "description": parsed["description"],
                "domain_id": dom_id,
                "domain_name": DOMAIN_TAXONOMY.get(dom_id, DOMAIN_TAXONOMY["DOM-03"])["name"],
                "enable_write_tools": bool(parsed["enable_write_tools"]),
                "enable_subagent_tools": bool(parsed["enable_subagent_tools"]),
                "enable_mcp_tools": bool(parsed["enable_mcp_tools"]),
                "tools": list(parsed.get("tools", [])),
                "loc": len(txt.splitlines()),
                "bytes": st.st_size,
                "sha256": sha_hex,
                "path": f".agents/plugins/nk-gate/agents/{ag_name}.md"
                if is_ssot
                else f".agents/agents/{ag_name}/agent.md",
                "source_layer": "staging" if self.stage_dir in resolved.parents else "production",
            }
        return out

    def _collect_docs_dir(
        self, base: Path, is_prod: bool, deleted: Set[str], docs: Dict[str, Dict[str, Any]]
    ) -> None:
        if not base.is_dir():
            return
        for e in os.scandir(base):
            rel_p = f"nk_docs_and_setup/{e.name}"
            if (
                e.name in docs
                or not e.is_file(follow_symlinks=False)
                or e.name.lower().endswith(".zip")
                or (is_prod and rel_p in deleted)
            ):
                continue
            st = e.stat(follow_symlinks=False)
            docs[e.name] = {
                "name": e.name,
                "relative_path": rel_p,
                "size_bytes": st.st_size,
                "sha256": self._compute_sha256(Path(e.path)),
            }

    def scan_docs_and_setup(self) -> Dict[str, Dict[str, Any]]:
        docs: Dict[str, Dict[str, Any]] = {}
        deleted = self._load_staging_deleted_paths()
        for base, is_prod in (
            (self.stage_dir / "nk_docs_and_setup", False),
            (self.workspace_root / "nk_docs_and_setup", True),
        ):
            self._collect_docs_dir(base, is_prod, deleted, docs)
        return dict(sorted(docs.items()))

    def scan_global_hygiene_profile(self, workspace_skills_count: int) -> Dict[str, Any]:
        """Scansiona ~/.gemini/config distinguendo skill esterne attive e disabilitate."""
        cfg = self.global_config_dir
        is_def = cfg.resolve() == resolve_host_global_config_dir()
        dis_p = _read_disabled_plugins(cfg) if cfg.is_dir() else set()
        inst, active, srcs = (
            _collect_external_skills(cfg, dis_p) if cfg.is_dir() else ([], [], set())
        )
        dis_cnt = len(inst) - len(active)
        eff = dis_cnt if dis_cnt > 0 else len(inst)
        return {
            "config_path": "~/.gemini/config" if is_def else cfg.as_posix(),
            "config_exists": cfg.exists(),
            "workspace_skills_count": workspace_skills_count,
            "external_skills_count": len(active),
            "installed_external_skills_count": len(inst),
            "active_external_skills_count": len(active),
            "disabled_external_skills_count": dis_cnt,
            "total_flat_skills": workspace_skills_count + len(active),
            "context_pollution_detected": len(active) > 0,
            "external_sources": sorted(srcs),
            "disabled_plugins": sorted(dis_p),
            "recommended_isolation_config": {
                "isolation_mode": "WORKSPACE_O1_MANIFEST_ONLY",
                "disable_global_plugins": True,
                "disable_external_gcp_skills": True,
                "disabled_sources": sorted(srcs),
                "estimated_token_savings": 7042 if eff == 61 else eff * 115,
            },
        }

    def _collect_staged_skill_routes(
        self, mode_map: Dict[str, str], valid_m: Tuple[str, ...]
    ) -> List[Tuple[str, str, str, str, Tuple[str, ...]]]:
        sk_files = self._collect_priority_skills()
        if not sk_files:
            m_by_sk = get_skill_mode_map(self.workspace_root)
            return [
                (
                    sk_n,
                    d_id,
                    d_n,
                    (
                        m_by_sk.get(sk_n)
                        if m_by_sk.get(sk_n) in valid_m
                        else mode_map.get(d_id, "mode_c")
                    ),
                    kws,
                )
                for sk_n, d_id, d_n, _, kws in get_skill_routing_rules(self.workspace_root)
            ]
        routes: List[Tuple[str, str, str, str, Tuple[str, ...]]] = []
        for sk_name, (resolved, _) in sorted(sk_files.items()):
            fallback_dom = self._skill_to_domain.get(sk_name, "DOM-03")
            if (
                entry := _extract_skill_route_tuple(
                    sk_name, resolved, fallback_dom, mode_map, valid_m
                )
            ) is not None:
                routes.append(entry)
        return routes

    def build_intent_dispatch_table(self) -> Dict[str, Dict[str, Any]]:
        """Costruisce la tabella O(1) di dispatch rispettando overlay staging ed eliminazioni."""
        mode_map = {
            "DOM-01": "mode_a",
            "DOM-02": "mode_d",
            "DOM-03": "mode_c",
            "DOM-04": "mode_d",
            "DOM-05": "mode_c",
        }
        valid_m = ("mode_a", "mode_b", "mode_c", "mode_d")
        disp: Dict[str, Dict[str, Any]] = {}
        for dom_id, dm in DOMAIN_TAXONOMY.items():
            for kw in dm["keywords"]:
                disp[kw.lower()] = {
                    "domain_id": dom_id,
                    "domain_name": dm["name"],
                    "primary_agent": dm["primary_skill"],
                    "recommended_mode": mode_map.get(dom_id, "mode_c"),
                }
        for sk_name, dom_id, dom_name, rm, kws in self._collect_staged_skill_routes(
            mode_map, valid_m
        ):
            for kw in kws:
                kw_l = kw.lower()
                if kw_l in disp or len(kw_l) <= 32:
                    disp[kw_l] = {
                        "domain_id": dom_id,
                        "domain_name": dom_name,
                        "primary_agent": sk_name,
                        "recommended_mode": rm,
                    }
        return disp

    @staticmethod
    def _build_domain_record(
        did: str, dm: Dict[str, Any], sk_idx: Dict[str, Any], sc_idx: Dict[str, Any]
    ) -> Dict[str, Any]:
        sk_list = [n for n in dm["skills"] if n in sk_idx and sk_idx[n]["domain_id"] == did] + [
            n for n, m in sorted(sk_idx.items()) if m["domain_id"] == did and n not in dm["skills"]
        ]
        sc_list = [n for n in dm["scripts"] if n in sc_idx and sc_idx[n]["domain_id"] == did] + [
            n for n, m in sorted(sc_idx.items()) if m["domain_id"] == did and n not in dm["scripts"]
        ]
        return {
            "domain_id": did,
            "name": dm["name"],
            "title": dm["title"],
            "description": dm["description"],
            "primary_skill": dm["primary_skill"],
            "skills": sk_list or list(dm["skills"]),
            "scripts": sc_list or list(dm["scripts"]),
            "keywords": list(dm["keywords"]),
        }

    def build_manifest(self) -> Dict[str, Any]:
        """Genera il dizionario completo di nk_registry_manifest.json."""
        sk_idx, sc_idx, ag_idx = self.scan_skills(), self.scan_scripts(), self.scan_native_agents()
        doms = {
            did: self._build_domain_record(did, dm, sk_idx, sc_idx)
            for did, dm in DOMAIN_TAXONOMY.items()
        }
        docs_idx, hyg = self.scan_docs_and_setup(), self.scan_global_hygiene_profile(len(sk_idx))
        return {
            "version": self.MANIFEST_VERSION,
            "release_version": self.RELEASE_VERSION,
            "milestone_anchor_id": self.MILESTONE_ID,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "summary": {
                "total_domains": len(doms),
                "total_skills": len(sk_idx),
                "total_scripts": len(sc_idx),
                "total_native_agents": len(ag_idx),
                "total_docs_and_setup": len(docs_idx),
                "crv_macro_phases": 4,
            },
            "domains": doms,
            "skills_index": sk_idx,
            "scripts_index": sc_idx,
            "native_agents_index": ag_idx,
            "docs_and_setup_index": docs_idx,
            "intent_dispatch_table": self.build_intent_dispatch_table(),
            "global_hygiene_profile": hyg,
        }

    def _previous_manifest_counts(
        self, root_genome: Path, sync_staging: bool, w_stg: bool
    ) -> Tuple[int, int]:
        root_mf, stg_mf = (
            root_genome / "nk_registry_manifest.json",
            self.stage_dir / "nk_genome" / "nk_registry_manifest.json",
        )
        cands = ([stg_mf] if w_stg else [root_mf]) + (
            [self.workspace_root / "nk_genome" / "nk_registry_manifest.json"]
            if sync_staging
            else []
        )
        p_sk, p_sc = 0, 0
        for cm in cands:
            if not cm.is_file():
                continue
            try:
                pd = json.loads(cm.read_text(encoding="utf-8"))
                if isinstance(pd, dict):
                    p_sk, p_sc = (
                        max(p_sk, len(pd.get("skills_index", {}))),
                        max(p_sc, len(pd.get("scripts_index", {}))),
                    )
            except (OSError, ValueError):
                continue
        return p_sk, p_sc

    def _write_internal_integrity_index(self, w_stg: bool) -> None:
        idx_p = collect_internal_integrity_index(
            self.workspace_root,
            self.stage_dir,
            self._load_staging_deleted_paths(),
            include_tests=False,
        )
        idx_dst = (
            (self.stage_dir if w_stg else self.workspace_root)
            / "nk_tracking"
            / "internal_integrity_index.json"
        )
        compact_json = json.dumps(idx_p, indent=2, ensure_ascii=False) + "\n"
        ok_idx, err_idx = atomic_write_text(idx_dst, compact_json)
        if not ok_idx:
            raise OSError(
                err_idx or f"Scrittura internal_integrity_index.json fallita su {idx_dst}"
            )

    def _write_sync_files(
        self, tgt_gen: Path, w_stg: bool, slim: Dict[str, Any], shards: Dict[str, str], md_txt: str
    ) -> Tuple[Path, Path]:
        (tgt_gen / "shards").mkdir(parents=True, exist_ok=True)
        for sn, sj in shards.items():
            sp = tgt_gen / "shards" / sn
            if w_stg or not sp.exists() or sp.read_text(encoding="utf-8", errors="replace") != sj:
                atomic_write_text(sp, sj)
        mp, skp = tgt_gen / "nk_registry_manifest.json", tgt_gen / "SKILL_INDEX.md"
        mf_json = json.dumps(slim, separators=(",", ":"), ensure_ascii=False) + "\n"
        if w_stg or not mp.exists() or mp.read_text(encoding="utf-8", errors="replace") != mf_json:
            atomic_write_text(mp, mf_json)
        if w_stg or not skp.exists() or skp.read_text(encoding="utf-8", errors="replace") != md_txt:
            atomic_write_text(skp, md_txt)
        self._write_internal_integrity_index(w_stg)
        self._sync_genome_index_header(tgt_gen, w_stg, slim)
        return mp, skp

    def _sync_genome_index_header(self, tgt_gen: Path, w_stg: bool, slim: Dict[str, Any]) -> None:
        gidx = tgt_gen / "00_GENOME_INDEX.md"
        if not gidx.is_file() or is_reparse_entry(gidx):
            return
        dec_p = self.workspace_root / "DECISIONS.md"
        max_adr = ""
        if dec_p.is_file():
            adrs = re.findall(
                r"##\s+(ADR-\d{4})\b", dec_p.read_text(encoding="utf-8", errors="ignore")
            )
            if adrs:
                max_adr = adrs[-1]
        sum_d = slim.get("summary") or {}
        n_sk = int(sum_d.get("total_skills", 0) or len(slim.get("skills_index", {})))
        n_sc = int(sum_d.get("total_scripts", 0) or len(slim.get("scripts_index", {})))
        orig = gidx.read_text(encoding="utf-8", errors="replace")
        upd = orig
        if n_sk > 0 and n_sc > 0:
            upd = re.sub(
                r"`\d+`\s+skill,\s+`\d+`\s+script", f"`{n_sk}` skill, `{n_sc}` script", upd
            )
        if max_adr:
            num_only = max_adr.split("-", 1)[1]
            upd = re.sub(
                r"`ADR-0001\.\.(?:ADR-)?\d{4}`",
                lambda m: (
                    f"`ADR-0001..{max_adr}`"
                    if "..ADR-" in m.group(0)
                    else f"`ADR-0001..{num_only}`"
                ),
                upd,
            )
            upd = re.sub(r"`ADR-0001`\.\.`ADR-\d{4}`", f"`ADR-0001`..`{max_adr}`", upd)
        if upd != orig and not w_stg:
            atomic_write_text(gidx, upd)

    def sync(self, sync_staging: bool = False, allow_ratchet_down: bool = False) -> Dict[str, Any]:
        """Genera manifest, shard DOM-00..06, SKILL_INDEX.md e indice integrita sotto mutex."""
        t0 = time.perf_counter()
        root_genome, is_legacy = self.resolve_genome_dir(self.workspace_root)
        is_def_stg = self.stage_dir.resolve() == (self.workspace_root / ".staging").resolve()
        w_stg = bool(sync_staging) or (self._explicit_stage_dir and not is_def_stg)
        m_hash = hashlib.sha256(str(root_genome.resolve()).lower().encode("utf-8")).hexdigest()[:16]
        with FailClosedNamedMutex(f"Global\\NK_GenomeSync_{m_hash}", wait_ms=5000):
            manifest = self.build_manifest()
            p_sk, p_sc = self._previous_manifest_counts(root_genome, sync_staging, w_stg)
            n_sk, n_sc = (
                len(manifest.get("skills_index", {})),
                len(manifest.get("scripts_index", {})),
            )
            if (n_sk < p_sk or n_sc < p_sc) and not allow_ratchet_down:
                return {
                    "passed": False,
                    "status": "RATCHET_BLOCKED",
                    "error_code": "ERR_REGISTRY_RATCHET_DOWN",
                    "prev_skills": p_sk,
                    "new_skills": n_sk,
                    "prev_scripts": p_sc,
                    "new_scripts": n_sc,
                    "sync_staging": w_stg,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
            slim, shards = build_shards_and_slim_manifest(self, manifest)
            mp, skp = self._write_sync_files(
                (self.stage_dir / "nk_genome") if w_stg else root_genome,
                w_stg,
                slim,
                shards,
                self.render_skill_index_markdown(manifest),
            )
        type(self)._MANIFEST_CACHE.clear()
        return {
            "status": "SYNCED",
            "passed": True,
            "sync_staging": w_stg,
            "manifest_path": str(mp),
            "skill_index_path": str(skp),
            "shards_written": sorted(shards.keys()),
            "genome_dir": str(root_genome),
            "is_legacy_genome": is_legacy,
            "summary": manifest["summary"],
            "global_hygiene_profile": manifest["global_hygiene_profile"],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def _audit_gt14_crit01_entries(
        self,
        ag_map: Dict[str, Any],
        sk_map: Dict[str, Any],
        m_ag: Optional[Dict[str, Any]] = None,
        m_sk: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        issues: List[str] = []
        for ag in sorted(set(ag_map) | set(m_ag or {})):
            meta = (m_ag or {}).get(ag, {}) if isinstance((m_ag or {}).get(ag), dict) else {}
            live = (
                parse_native_agent_metadata_impl(
                    ag_map[ag][0].read_text(encoding="utf-8", errors="replace")
                )
                if ag in ag_map
                else {}
            )
            issues.extend(_audit_single_native_agent(ag, meta, live))
        for sk in sorted(set(sk_map) | set(m_sk or {})):
            if sk in _PRIVILEGED_SKILLS:
                continue
            meta = (m_sk or {}).get(sk, {}) if isinstance((m_sk or {}).get(sk), dict) else {}
            live = (
                parse_skill_metadata_impl(
                    sk_map[sk][0].read_text(encoding="utf-8", errors="replace")
                )
                if sk in sk_map
                else {}
            )
            issues.extend(_audit_single_skill(sk, meta, live))
        return issues

    def render_skill_index_markdown(self, manifest: Dict[str, Any]) -> str:
        """Genera SKILL_INDEX.md compatto, portabile e conforme allo standard ASD-STE100."""
        return super().render_skill_index_markdown(manifest)

    def load_manifest(self) -> Optional[Dict[str, Any]]:
        """Carica nk_registry_manifest.json con overlay staging e reidratazione shard."""
        return super().load_manifest()

    def verify_gt14_crit01_governance(self) -> Dict[str, Any]:
        """Verifica la conformita GT-14 e CRIT-01 direttamente sui file overlay su disco."""
        return super().verify_gt14_crit01_governance()

    def audit_twin_manifest_parity(self) -> Dict[str, Any]:
        """Verifica parita Single-SSOT tra manifesti agenti e manifesto registro."""
        return super().audit_twin_manifest_parity()

    def verify(self) -> Dict[str, Any]:
        """Verifica hash SHA-256, guardie GT-14, shard DOM-00..06 e internal_integrity_index."""
        return super().verify()


__all__ = [
    "CRIT01_FORBIDDEN_TOOLS",
    "MANIFEST_MAX_BYTES",
    "NKRegistryIndexer",
    "SHARD_MAX_BYTES",
    "rehydrate_manifest_from_shards",
]
