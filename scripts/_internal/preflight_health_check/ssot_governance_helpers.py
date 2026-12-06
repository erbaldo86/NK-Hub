# -*- coding: utf-8 -*-
"""Helper di supporto per allineamento baseline e governance SSOT."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.catalog import get_catalog_counts
from _internal.nk_common.thresholds import load_deleted_files
from _internal.preflight_health_check.cleanup_and_wal import DEFAULT_VERSION, VERSION

_SKILL_VERSION_RE = re.compile(r'(?m)^version:\s*["\']?([^"\'\s]+)["\']?')
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+")
_RULE_DEF_RE = re.compile(r"\[(RULE-[A-Z0-9._-]+)\]")
_RULE_REF_RE = re.compile(r"\[(RULE-[A-Z0-9._*-]+)\]")
_ROOT_BRIDGE_VERSION_RE = re.compile(
    rf"(?<![A-Za-z0-9_])`?v?`?{re.escape(VERSION)}`?(?![A-Za-z0-9_.-])"
)

_ORIG_VERSION = VERSION
_ORIG_DEFAULT_VERSION = DEFAULT_VERSION
_ORIG_GET_CATALOG_COUNTS = get_catalog_counts
_ORIG_LOAD_DELETED_FILES = load_deleted_files
_ORIG_ROOT_BRIDGE_VERSION_RE = _ROOT_BRIDGE_VERSION_RE
_ORIG_SKILL_VERSION_RE = _SKILL_VERSION_RE


def _sg_attr(name: str, local_val: Any, orig_val: Any) -> Any:
    """Risolve dinamicamente attributi eventualmente patchati su ssot_governance."""
    if local_val is not orig_val:
        return local_val
    mod = sys.modules.get(f"{__package__}.ssot_governance") if __package__ else None
    return getattr(mod, name, local_val) if mod is not None else local_val


def _pick_metric_num(data: Dict[str, Any], metrics: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[float]:
    """Estrae il primo valore numerico valido dalle chiavi candidate in metrics o root."""
    for k in keys:
        for src in (metrics, data):
            raw = src.get(k)
            val = raw.get("value") if isinstance(raw, dict) else raw
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
    return None


def _eval_external_baseline(data: Dict[str, Any]) -> Dict[str, Any]:
    """Valida quality_baseline.json di un repo app esterno supportando schema metrics e flat."""
    pick_fn = _sg_attr("_pick_metric_num", _pick_metric_num, _ORIG_PICK_METRIC_NUM)
    def_ver = _sg_attr("DEFAULT_VERSION", DEFAULT_VERSION, _ORIG_DEFAULT_VERSION)
    metrics = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
    total_v = pick_fn(data, metrics, ("unit_tests_total", "total_tests", "tests_total", "total_golden_tests", "golden_tests_count"))
    failed_v = pick_fn(data, metrics, ("failed_tests",))
    pass_v = pick_fn(data, metrics, ("unit_tests_pass_pct", "pass_rate_pct", "pass_rate"))
    tests_total = int(total_v) if total_v is not None else 0
    failed_tests = int(failed_v) if failed_v is not None else 0
    pass_pct = float(pass_v) if pass_v is not None else 0.0
    passed = tests_total > 0 and failed_tests == 0 and pass_pct >= 100.0
    return {
        "passed": passed,
        "version": data.get("_version", data.get("version", def_ver)),
        "tests_total": tests_total,
        "failed_tests": failed_tests,
        "pass_pct": pass_pct,
        "external_app": True,
        "details": (
            f"External app baseline aligned ({tests_total} tests, pass_pct={pass_pct}%)"
            if passed
            else f"External app baseline discrepancy: total={tests_total}, failed={failed_tests}, pass_pct={pass_pct}"
        ),
    }


def _is_external_app_workspace(ws: Path) -> bool:
    """True per repo app esterne con src_app/ prive di .agents/skills."""
    return (
        (ws / "src_app").is_dir()
        and not (ws / ".agents" / "skills").is_dir()
        and not (ws / ".staging" / ".agents" / "skills").is_dir()
    )


def _eval_hub_baseline(checker: Any, data: Dict[str, Any]) -> Dict[str, Any]:
    """Valida quality_baseline.json standard dell'ecosistema NK_Hub."""
    def_ver = _sg_attr("DEFAULT_VERSION", DEFAULT_VERSION, _ORIG_DEFAULT_VERSION)
    expected_skills = checker._get_expected_skills_count()
    metrics = data.get("metrics", {})
    raw_skills = metrics.get("skills_audited", 0)
    skills_audited = raw_skills.get("value", 0) if isinstance(raw_skills, dict) else raw_skills
    raw_crv = metrics.get("crv_macro_phases", 0)
    crv_phases = raw_crv.get("value", 0) if isinstance(raw_crv, dict) else raw_crv
    raw_pass = metrics.get("unit_tests_pass_pct", 100.0)
    unit_pass = raw_pass.get("value", 0.0) if isinstance(raw_pass, dict) else raw_pass

    passed = skills_audited == expected_skills and crv_phases == 4 and float(unit_pass) >= 100.0
    return {
        "passed": passed,
        "version": data.get("_version", def_ver),
        "skills_audited": skills_audited,
        "expected_skills": expected_skills,
        "crv_macro_phases": crv_phases,
        "details": (
            f"Baseline perfectly aligned ({expected_skills} canonical skills, CRV 4 Macro-Phases)"
            if passed
            else f"Discrepancy: skills={skills_audited}/{expected_skills}, crv_phases={crv_phases}/4, pass_pct={unit_pass}"
        ),
    }


def _is_skill_or_agent_rel(rel_k: str) -> bool:
    """True per SKILL.md, legacy agent.md o Single-SSOT plugins/nk-gate/agents/*.md."""
    return (
        rel_k.endswith(("/SKILL.md", "/agent.md"))
        or rel_k in ("SKILL.md", "agent.md")
        or (rel_k.startswith("plugins/nk-gate/agents/") and rel_k.endswith(".md"))
    )


def _resolve_root_bridge_doc(checker: Any) -> Optional[Path]:
    """Risolve nk_docs_and_setup/root_bridge_AGENTS.md con priorita stage_dir/staging."""
    rel = "nk_docs_and_setup/root_bridge_AGENTS.md"
    stg_dir = getattr(checker, "stage_dir", None)
    if isinstance(stg_dir, Path):
        cand = stg_dir / rel
        if cand.is_file():
            return cand
    return checker._resolve_overlay_file(rel)


def _check_root_bridge_parity(
    checker: Any, rb_path: Path, root_bridge_missing: List[str]
) -> None:
    """Verifica token catalogo e parita SHA-256 EOL-normalized del Root Bridge."""
    cat_fn = _sg_attr("get_catalog_counts", get_catalog_counts, _ORIG_GET_CATALOG_COUNTS)
    ver = _sg_attr("VERSION", VERSION, _ORIG_VERSION)
    rb_ver_re = _sg_attr("_ROOT_BRIDGE_VERSION_RE", _ROOT_BRIDGE_VERSION_RE, _ORIG_ROOT_BRIDGE_VERSION_RE)
    doc_fn = _sg_attr("_resolve_root_bridge_doc", _resolve_root_bridge_doc, _ORIG_RESOLVE_ROOT_BRIDGE_DOC)
    counts = cat_fn(checker.workspace_root)
    rb_txt = rb_path.read_text(encoding="utf-8", errors="replace")
    bridge_checks = (
        (ver, rb_ver_re),
        (f"{counts['skills']} skill", re.compile(rf"(?<!\w)`?{counts['skills']}`?\s+`?skill`?(?!\w)")),
        (f"{counts['agents']} sub-agenti", re.compile(rf"(?<!\w)`?{counts['agents']}`?\s+`?sub-agenti`?(?!\w)")),
        (f"{counts['dashboard_nodes']} nodi", re.compile(rf"(?<!\w)`?{counts['dashboard_nodes']}`?\s+`?nodi`?(?!\w)")),
    )
    for req_tok, req_pat in bridge_checks:
        if not req_pat.search(rb_txt):
            root_bridge_missing.append(req_tok)
    doc_path = doc_fn(checker)
    if doc_path is not None and doc_path.is_file():
        rb_sha = hashlib.sha256(rb_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        doc_sha = hashlib.sha256(doc_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if rb_sha != doc_sha:
            root_bridge_missing.append("root_bridge_AGENTS.md_sha256_parity")


def _load_tombstone_deleted_set(checker: Any, tombstone_file: Path) -> Set[str]:
    """Carica e valida .staging/.deleted_files.json tracciando gli errori su checker."""
    if not (tombstone_file.exists() and tombstone_file.is_file()):
        return set()
    load_fn = _sg_attr("load_deleted_files", load_deleted_files, _ORIG_LOAD_DELETED_FILES)
    try:
        raw_deleted = json.loads(tombstone_file.read_text(encoding="utf-8-sig"))
        if not isinstance(raw_deleted, (list, dict)) or (
            isinstance(raw_deleted, dict) and not isinstance(raw_deleted.get("deleted_files"), list)
        ):
            err_msg = (
                f"Invalid .deleted_files.json schema in {tombstone_file}: "
                "expected list or {'deleted_files': [...]}"
            )
            checker._last_tombstone_error = err_msg
            checker._tombstone_errors.append(err_msg)
            return set()
        raw_items = raw_deleted if isinstance(raw_deleted, list) else raw_deleted["deleted_files"]
        for item in raw_items:
            if not isinstance(item, str):
                err_msg = (
                    f"Invalid non-string tombstone entry in {tombstone_file}: "
                    f"{type(item).__name__}"
                )
                checker._last_tombstone_error = err_msg
                checker._tombstone_errors.append(err_msg)
        return load_fn(deleted_manifest=tombstone_file)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        err_msg = f"Corrupt .deleted_files.json in {tombstone_file}: {exc}"
        checker._last_tombstone_error = err_msg
        checker._tombstone_errors.append(err_msg)
        return set()


def _collect_ssot_version_mismatches(
    checker: Any, agents_overlay: Dict[str, Path], agents_text: str
) -> List[str]:
    """Raccoglie eventuali mismatch di versione su AGENTS.md, skill, baseline e manifest."""
    ver = _sg_attr("VERSION", VERSION, _ORIG_VERSION)
    is_sa_fn = _sg_attr("_is_skill_or_agent_rel", _is_skill_or_agent_rel, _ORIG_IS_SKILL_OR_AGENT_REL)
    skill_ver_re = _sg_attr("_SKILL_VERSION_RE", _SKILL_VERSION_RE, _ORIG_SKILL_VERSION_RE)
    version_mismatches: List[str] = []
    if ver not in agents_text:
        version_mismatches.append(f".agents/AGENTS.md: missing {ver}")

    for rel_k in sorted(agents_overlay):
        if not is_sa_fn(rel_k):
            continue
        txt = agents_overlay[rel_k].read_text(encoding="utf-8", errors="replace")
        m_ver = skill_ver_re.search(txt)
        if m_ver:
            if m_ver.group(1) != ver:
                version_mismatches.append(f".agents/{rel_k}: {m_ver.group(1)} != {ver}")
        elif ver not in txt:
            version_mismatches.append(f".agents/{rel_k}: missing {ver}")

    for rel_json, key_name in (
        ("nk_tracking/quality_baseline.json", "_version"),
        ("nk_genome/nk_registry_manifest.json", "version"),
    ):
        j_path = checker._resolve_overlay_file(rel_json)
        if j_path is None:
            version_mismatches.append(f"{rel_json}:MISSING")
            continue
        try:
            j_ver = json.loads(j_path.read_text(encoding="utf-8")).get(key_name)
            if j_ver != ver:
                version_mismatches.append(f"{rel_json}:{key_name}={j_ver}")
        except Exception as exc:
            version_mismatches.append(f"{rel_json}:invalid({exc})")
    return version_mismatches


def _collect_ssot_rule_audit(
    agents_text: str, agents_overlay: Dict[str, Path]
) -> Tuple[Set[str], List[str], Dict[str, List[str]]]:
    """Estrae definizioni [RULE-*], duplicati e riferimenti orfani nell'overlay."""
    defined_seq: List[str] = []
    for line in agents_text.splitlines():
        if _MD_HEADING_RE.match(line):
            defined_seq.extend(_RULE_DEF_RE.findall(line))

    seen_rules: Set[str] = set()
    duplicate_rule_ids: List[str] = []
    for rid in defined_seq:
        if rid in seen_rules and rid not in duplicate_rule_ids:
            duplicate_rule_ids.append(rid)
        seen_rules.add(rid)

    orphan_rule_refs: Dict[str, List[str]] = {}
    for rel_k, fpath in sorted(agents_overlay.items()):
        if fpath.suffix.lower() not in {".md", ".json", ".py", ".yml", ".yaml", ".txt"}:
            continue
        txt = fpath.read_text(encoding="utf-8", errors="ignore")
        for m_ref in _RULE_REF_RE.finditer(txt):
            rid = m_ref.group(1)
            if "*" in rid or rid in ("RULE-XX", "RULE-X", "RULE-NN"):
                continue
            if rid not in seen_rules:
                locs = orphan_rule_refs.setdefault(rid, [])
                if rel_k not in locs:
                    locs.append(rel_k)
    return seen_rules, duplicate_rule_ids, orphan_rule_refs


_ORIG_PICK_METRIC_NUM = _pick_metric_num
_ORIG_IS_SKILL_OR_AGENT_REL = _is_skill_or_agent_rel
_ORIG_RESOLVE_ROOT_BRIDGE_DOC = _resolve_root_bridge_doc
