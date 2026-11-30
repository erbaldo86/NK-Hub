"""Helper granulari, asset/internal lookup e fallback per nk_registry_indexer."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Set, Tuple

from _internal.nk_common.catalog import (
    get_skill_priority_keywords_map,
    get_skill_routing_rules,
)
from _internal.nk_registry_indexer.taxonomy import (
    DOMAIN_TAXONOMY,
    SKILL_PRIMARY_SCRIPTS,
)

_TETRALOGY_SANITIZE: Tuple[str, ...] = (
    "implementation_plan.md",
    "concept_map.md",
    "structural_tree.md",
    "repo_map.md",
)
_MODE_A_CUES: Tuple[str, ...] = (
    "allinea 1:1",
    "turno 4",
    "cold review",
    "6 gate",
    "oracolo",
    "multi-file",
    "sast",
    "e2e",
)
_INTEGRITY_INDEX_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}


def _build_dispatch_intent_result(
    indexer: Any, domains: Dict[str, Any], entry: Dict[str, Any], query: str, t0: float
) -> Dict[str, Any]:
    """Costruisce la risposta di dispatch risolvendo sub-agente nativo e script skill."""
    dom_id = entry["domain_id"]
    dom = domains.get(dom_id, {})
    primary_sk = entry["primary_agent"]
    resolved_scripts = (
        entry.get("scripts")
        or list(SKILL_PRIMARY_SCRIPTS.get(primary_sk, ()))
        or dom.get("scripts", DOMAIN_TAXONOMY.get(dom_id, {}).get("scripts", []))
    )
    scripts_list = list(resolved_scripts)
    return {
        "found": True,
        "match_type": "intent",
        "query": query,
        "domain_id": dom_id,
        "domain_name": entry["domain_name"],
        "primary_skill": primary_sk,
        "matched_skills": [primary_sk],
        "native_subagent": indexer._resolve_skill_native_subagent(primary_sk, dom_id),
        "recommended_mode": entry.get("recommended_mode", "mode_c"),
        "skills": dom.get("skills", []),
        "scripts": scripts_list,
        "result": {**entry, "scripts": scripts_list},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _match_rule_keyword(kw: str, q_lower: str, tokens_raw: Set[str]) -> bool:
    if " " in kw or "." in kw or "/" in kw or "-" in kw:
        return kw in q_lower
    if kw in tokens_raw:
        return True
    return len(kw) >= 5 and re.search(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", q_lower) is not None


def _count_rule_keyword_hits(
    kws: Tuple[str, ...],
    q_lower: str,
    tokens_raw: Set[str],
    priority_kws: Collection[str] = (),
) -> int:
    """Conta i match keyword pesando +2 le priority_keywords con word-boundary."""
    priority_set = set(priority_kws)
    return sum(
        (2 if kw in priority_set else 1)
        for kw in kws
        if _match_rule_keyword(kw, q_lower, tokens_raw)
    )


def _infer_granular_mode(primary_sk: str, q_lower: str) -> str:
    """Determina la modalita operativa raccomandata per i match granulari."""
    if primary_sk == "NK-Ideator" or (
        any(dk in q_lower for dk in ("read-only", "readonly", "stato dell'arte"))
        and not any(wk in q_lower for wk in (".staging", "refactoring", "implementa"))
    ):
        return "mode_d"
    if any(ak in q_lower for ak in _MODE_A_CUES):
        return "mode_a"
    if any(bk in q_lower for bk in ("sbfl", "ochiai", "causa radice", "rca")):
        return "mode_b"
    return "mode_c"


def _lookup_granular_skills(
    indexer: Any, domains: Dict[str, Any], q_lower: str, query: str, t0: float
) -> Optional[Dict[str, Any]]:
    """Step 4b: Regole granulari multi-skill per prompt testuali liberi o ibridi."""
    tokens_raw = set(re.findall(r"[a-z0-9_]+", q_lower))
    priority_map = get_skill_priority_keywords_map(indexer.workspace_root)
    skill_matches: List[Tuple[int, int, str, str, str, str]] = []
    for idx, (sk_name, dom_id, dom_name, subagent, kws) in enumerate(
        get_skill_routing_rules(indexer.workspace_root)
    ):
        hit_count = _count_rule_keyword_hits(
            kws, q_lower, tokens_raw, priority_kws=priority_map.get(sk_name, ())
        )
        if hit_count > 0:
            skill_matches.append((hit_count, -idx, sk_name, dom_id, dom_name, subagent))

    if not skill_matches:
        return None
    skill_matches.sort(reverse=True)
    _, _, primary_sk, dom_id, dom_name, subagent = skill_matches[0]
    matched_skills = [m[2] for m in skill_matches]
    dom = domains.get(dom_id, {})
    rec_mode = _infer_granular_mode(primary_sk, q_lower)
    return {
        "found": True,
        "match_type": "intent",
        "query": query,
        "domain_id": dom_id,
        "domain_name": dom_name,
        "primary_skill": primary_sk,
        "matched_skills": matched_skills,
        "native_subagent": subagent,
        "recommended_mode": rec_mode,
        "skills": dom.get("skills", matched_skills),
        "scripts": dom.get("scripts", []),
        "result": {
            "domain_id": dom_id,
            "domain_name": dom_name,
            "primary_agent": primary_sk,
            "matched_skills": matched_skills,
            "recommended_mode": rec_mode,
        },
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _lookup_dispatch_fallback(
    indexer: Any, domains: Dict[str, Any],
    dispatch_table: Dict[str, Dict[str, Any]], q_lower: str, query: str, t0: float,
) -> Optional[Dict[str, Any]]:
    """Step 4c: Fallback su intent_dispatch_table con sanitizzazione nomi file Pentad."""
    clean_q = q_lower
    for fname in _TETRALOGY_SANITIZE:
        clean_q = clean_q.replace(fname, " ")
    tokens = set(re.findall(r"[a-z0-9_]+", clean_q))
    best_kw = ""
    best_entry: Optional[Dict[str, Any]] = None
    for kw, entry in dispatch_table.items():
        if (kw in tokens or (len(kw) >= 4 and kw in clean_q)) and len(kw) > len(best_kw):
            best_kw = kw
            best_entry = entry
    if best_entry is None:
        return None
    return _build_dispatch_intent_result(indexer, domains, best_entry, query, t0)


def _load_integrity_files_cached(indexer: Any) -> Dict[str, Dict[str, Any]]:
    """Carica nk_tracking/internal_integrity_index.json preferendo stage_dir."""
    for base in (indexer.stage_dir, indexer.workspace_root):
        idx_p = base / "nk_tracking" / "internal_integrity_index.json"
        if not idx_p.is_file():
            continue
        try:
            st = idx_p.stat()
            ck = str(idx_p)
            cached = _INTEGRITY_INDEX_CACHE.get(ck)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                return cached[2]
            data = json.loads(idx_p.read_text(encoding="utf-8"))
            files = data.get("files", {}) if isinstance(data, dict) else {}
            if isinstance(files, dict):
                _INTEGRITY_INDEX_CACHE[ck] = (st.st_mtime_ns, st.st_size, files)
                return files
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
    return {}


def _resolve_internal_entry_domain(
    indexer: Any, scripts_index: Dict[str, Any], rel_path: str, meta: Dict[str, Any]
) -> str:
    """Risolve il domain_id per un modulo internal, schema o test."""
    kind = str(meta.get("kind", "internal"))
    if kind == "test":
        return "DOM-04"
    if kind == "schema":
        sc_key = f"schemas/{Path(rel_path).name}"
        return str(scripts_index.get(sc_key, {}).get("domain_id") or indexer._script_to_domain.get(sc_key, "DOM-01"))
    pkg = str(meta.get("package", ""))
    facade_key = f"{pkg}.py"
    if facade_key in scripts_index:
        return str(scripts_index[facade_key].get("domain_id", "DOM-03"))
    if facade_key in indexer._script_to_domain:
        return str(indexer._script_to_domain[facade_key])
    return "DOM-01" if pkg in ("nk_common", "nk_sovereign_mcp", "tensor_rsi") else "DOM-03"


def _resolve_asset_domain(rel_path: str, stem_low: str) -> str:
    """Risolve il domain_id per file in configs/, tests/ o nk_docs_and_setup/."""
    if "saturation_thresholds" in stem_low:
        return "DOM-05"
    if "test_grid" in stem_low or rel_path.startswith("tests/"):
        return "DOM-04"
    if rel_path.startswith("nk_docs_and_setup/"):
        return "DOM-05"
    return "DOM-01"


def _build_asset_lookup_hit(
    indexer: Any, domains: Dict[str, Any], dom_id: str, match_type: str,
    rel_path: str, sha_hex: str, meta: Dict[str, Any], query: str, t0: float,
) -> Dict[str, Any]:
    dom = domains.get(dom_id, {})
    primary_sk = dom.get("primary_skill", "NK-Orchestrator")
    return {
        "found": True, "match_type": match_type, "query": query,
        "path": rel_path, "sha256": sha_hex, "domain_id": dom_id,
        "domain_name": dom.get("name", ""), "primary_skill": primary_sk,
        "matched_skills": [primary_sk],
        "native_subagent": indexer._resolve_skill_native_subagent(primary_sk, dom_id),
        "skills": dom.get("skills", []), "scripts": [rel_path],
        "result": {**meta, "path": rel_path, "sha256": sha_hex, "domain_id": dom_id},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _find_best_integrity_entry(
    files_idx: Dict[str, Dict[str, Any]], q_norm: str
) -> Optional[Tuple[str, Dict[str, Any]]]:
    best: Optional[Tuple[int, str, Dict[str, Any]]] = None
    for rel_path, meta in sorted(files_idx.items()):
        if not isinstance(meta, dict):
            continue
        p_obj = Path(rel_path)
        targets = (rel_path.lower(), p_obj.name.lower(), p_obj.stem.lower())
        if q_norm not in targets:
            continue
        prio = targets.index(q_norm) * 2 + (0 if "/nk_common/" in rel_path.lower() else 1)
        if best is None or (prio, rel_path) < (best[0], best[1]):
            best = (prio, rel_path, meta)
    return (best[1], best[2]) if best is not None else None


def _find_asset_file_in_dirs(indexer: Any, q_norm: str) -> Optional[Tuple[str, Path]]:
    asset_dirs = ("nk_genome/configs", "configs", "tests", "nk_docs_and_setup")
    for base in (indexer.stage_dir, indexer.workspace_root):
        for sub_rel in asset_dirs:
            sub_dir = base / sub_rel
            if not sub_dir.is_dir():
                continue
            for fpath in sorted(sub_dir.rglob("*")):
                if not fpath.is_file() or "__pycache__" in fpath.parts:
                    continue
                rel_path = fpath.relative_to(base).as_posix()
                if q_norm in (rel_path.lower(), fpath.name.lower(), fpath.stem.lower()):
                    return rel_path, fpath
    return None


def lookup_internal_or_asset_impl(
    indexer: Any, manifest: Dict[str, Any], domains: Dict[str, Any],
    q_lower: str, query: str, t0: float,
) -> Optional[Dict[str, Any]]:
    """Step 3b: Risolve in O(1) moduli _internal, schemi, test e asset con path, dominio e sha256."""
    if not q_lower or any(ch.isspace() for ch in q_lower) or q_lower in ("__init__", "__init__.py"):
        return None
    q_norm = q_lower.replace("\\", "/").lstrip("./")
    scripts_idx = manifest.get("scripts_index", {})

    int_hit = _find_best_integrity_entry(_load_integrity_files_cached(indexer), q_norm)
    if int_hit is not None:
        rel_path, meta = int_hit
        stg_f = indexer.stage_dir / rel_path
        sha_hex = indexer._compute_sha256(stg_f) if stg_f.is_file() else str(meta.get("sha256", ""))
        dom_id = _resolve_internal_entry_domain(indexer, scripts_idx, rel_path, meta)
        return _build_asset_lookup_hit(indexer, domains, dom_id, str(meta.get("kind", "internal")), rel_path, sha_hex, meta, query, t0)

    asset_hit = _find_asset_file_in_dirs(indexer, q_norm)
    if asset_hit is not None:
        rel_path, fpath = asset_hit
        sha_hex = indexer._compute_sha256(fpath)
        dom_id = _resolve_asset_domain(rel_path, fpath.stem.lower())
        return _build_asset_lookup_hit(indexer, domains, dom_id, "asset", rel_path, sha_hex, {}, query, t0)
    return None
