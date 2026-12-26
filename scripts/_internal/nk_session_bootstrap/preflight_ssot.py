# -*- coding: utf-8 -*-
# [ROLE]: Baseline alignment, .agents overlay collection, and SSOT governance parity checks.
"""Verifiche baseline, overlay .agents e parita SSOT per preflight unificato."""

from __future__ import annotations

import copy
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common import VERSION, load_deleted_files
from _internal.nk_common.catalog import get_catalog_counts

DEFAULT_VERSION: str = VERSION
_SKILL_VERSION_RE = re.compile(r'(?m)^version:\s*["\']?([^"\'\s]+)["\']?')
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+")
_RULE_DEF_RE = re.compile(r"\[(RULE-[A-Z0-9._-]+)\]")
_RULE_REF_RE = re.compile(r"\[(RULE-[A-Z0-9._*-]+)\]")
_ROOT_BRIDGE_VERSION_RE = re.compile(
    rf"(?<![A-Za-z0-9_])`?v?`?{re.escape(VERSION)}`?(?![A-Za-z0-9_.-])"
)
_RULE_SCAN_EXTS = frozenset({".md", ".json", ".py", ".yml", ".yaml", ".txt"})
_SYNTHETIC_SKIP_MSG = "Synthetic workspace without .agents constitution."


def _stage_base(checker: Any) -> Path:
    stg = getattr(checker, "stage_dir", None)
    return stg if isinstance(stg, Path) else (checker.workspace_root / ".staging")


def resolve_overlay_file(
    workspace_root: Path, rel_path: str, stage_dir: Optional[Path] = None
) -> Optional[Path]:
    """Restituisce il percorso effettivo con priorita .staging/[lanes/<id>/]."""
    stg_base = stage_dir if stage_dir is not None else (workspace_root / ".staging")
    for cand in (stg_base / rel_path, workspace_root / rel_path):
        if cand.is_file():
            return cand
    return None


def get_expected_skills_count(workspace_root: Path, stage_dir: Optional[Path] = None) -> int:
    """Legge il conteggio atteso delle skill da nk_registry_manifest.json."""
    stg_base = stage_dir if stage_dir is not None else (workspace_root / ".staging")
    for cand in (
        stg_base / "nk_genome" / "nk_registry_manifest.json",
        workspace_root / "nk_genome" / "nk_registry_manifest.json",
    ):
        if not cand.is_file():
            continue
        try:
            mf = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(mf, dict):
            continue
        if isinstance(mf.get("skills_index"), dict) and mf["skills_index"]:
            return len(mf["skills_index"])
        summary = mf.get("summary")
        if isinstance(summary, dict) and int(summary.get("total_skills", 0)) > 0:
            return int(summary["total_skills"])
    return 6


def _coerce_finite_metric(val: Any, key: str) -> float:
    if val is None:
        raise ValueError(f"Null metric value for {key}")
    if isinstance(val, bool):
        raise ValueError(f"Boolean metric value for {key}")
    if isinstance(val, (int, float, str)):
        fv = float(val)
        if not math.isfinite(fv):
            raise ValueError(f"Non-finite metric value for {key}")
        return fv
    raise ValueError(f"Invalid metric type for {key}: {type(val).__name__}")


def _pick_metric_num(
    data: Dict[str, Any], metrics: Dict[str, Any], keys: Tuple[str, ...]
) -> Optional[float]:
    for k in keys:
        for src in (metrics, data):
            if k not in src:
                continue
            raw = src[k]
            val = raw["value"] if (isinstance(raw, dict) and "value" in raw) else raw
            return _coerce_finite_metric(val, k)
    return None


def _check_external_app_baseline(data: Dict[str, Any], metrics: Dict[str, Any]) -> Dict[str, Any]:
    tot = int(
        _pick_metric_num(
            data,
            metrics,
            (
                "unit_tests_total",
                "total_tests",
                "tests_total",
                "total_golden_tests",
                "golden_tests_count",
            ),
        )
        or 0
    )
    fail = int(_pick_metric_num(data, metrics, ("failed_tests",)) or 0)
    pct = float(
        _pick_metric_num(data, metrics, ("unit_tests_pass_pct", "pass_rate_pct", "pass_rate"))
        or 0.0
    )
    ok = tot > 0 and fail == 0 and pct >= 100.0
    details = (
        f"External app baseline aligned ({tot} tests, pass_pct={pct}%)"
        if ok
        else f"External app baseline discrepancy: total={tot}, failed={fail}, pass_pct={pct}"
    )
    return {
        "passed": ok,
        "status": "PASS" if ok else "FAIL",
        "version": data.get("_version", data.get("version", DEFAULT_VERSION)),
        "tests_total": tot,
        "failed_tests": fail,
        "pass_pct": pct,
        "external_app": True,
        "details": details,
    }


def _eval_hub_baseline_alignment(
    checker: Any, data: Dict[str, Any], metrics: Dict[str, Any]
) -> Dict[str, Any]:
    raw_sv = str(data.get("schema_version") or "").strip()
    pass_raw = _pick_metric_num(data, metrics, ("unit_tests_pass_pct",))
    exp_skills = checker._get_expected_skills_count()
    skills_a = int(_pick_metric_num(data, metrics, ("skills_audited",)) or 0)
    crv = int(_pick_metric_num(data, metrics, ("crv_macro_phases",)) or 0)
    if raw_sv.startswith("5"):
        pass_pct = float(pass_raw) if pass_raw is not None else 0.0
        ok = pass_raw is not None and pass_pct >= 100.0
        details = f"Baseline Schema v{raw_sv} aligned (pass_pct={pass_pct}%)"
    else:
        pass_pct = float(pass_raw if pass_raw is not None else 100.0)
        ok = skills_a == exp_skills and crv == 4 and pass_pct >= 100.0
        details = (
            f"Baseline perfectly aligned ({exp_skills} canonical skills, CRV 4 Macro-Phases)"
            if ok
            else (
                f"Discrepancy: skills={skills_a}/{exp_skills}, "
                f"crv_phases={crv}/4, pass_pct={pass_pct}"
            )
        )
    return {
        "passed": ok,
        "status": "PASS" if ok else "FAIL",
        "version": data.get("_version", DEFAULT_VERSION),
        "skills_audited": skills_a,
        "expected_skills": exp_skills,
        "crv_macro_phases": crv,
        "details": details,
    }


def check_baseline_alignment(checker: Any) -> Dict[str, Any]:
    """
    Verifica che quality_baseline.json sia valido e allineato al manifesto senza mai sovrascriverlo.
    """
    ws = Path(checker.workspace_root)
    stg_bl = _stage_base(checker) / "nk_tracking" / "quality_baseline.json"
    target = stg_bl if stg_bl.exists() else checker.baseline_file
    if not target.exists():
        return {"passed": False, "status": "MISSING", "details": "quality_baseline.json not found"}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {
                "passed": False,
                "status": "CORRUPTED",
                "details": "quality_baseline.json root is not a dict",
            }
        raw_metrics = data.get("metrics")
        if raw_metrics is not None and not isinstance(raw_metrics, dict):
            return {
                "passed": False,
                "status": "CORRUPTED",
                "details": "quality_baseline.json metrics is not a dict",
            }
        metrics = raw_metrics or {}
        has_agents = (ws / ".agents" / "skills").is_dir() or (
            _stage_base(checker) / ".agents" / "skills"
        ).is_dir()
        if (ws / "src_app").is_dir() and not has_agents:
            return _check_external_app_baseline(data, metrics)
        return _eval_hub_baseline_alignment(checker, data, metrics)
    except (OSError, UnicodeDecodeError, ValueError, TypeError, OverflowError) as exc:
        return {
            "passed": False,
            "status": "CORRUPTED",
            "details": f"Corrupted quality_baseline.json: {exc}",
        }


def _load_tombstone_deleted(checker: Any, tombstone_file: Path) -> Set[str]:
    if not tombstone_file.is_file():
        return set()
    try:
        raw_del = json.loads(tombstone_file.read_text(encoding="utf-8-sig"))
        items = (
            raw_del
            if isinstance(raw_del, list)
            else (raw_del.get("deleted_files") if isinstance(raw_del, dict) else None)
        )
        if not isinstance(items, list) or any(not isinstance(x, str) for x in items):
            err = f"Invalid .deleted_files.json schema in {tombstone_file}"
            checker._last_tombstone_error, checker._tombstone_errors = err, [err]
            return set()
        return load_deleted_files(deleted_manifest=tombstone_file)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        err = f"Corrupt .deleted_files.json in {tombstone_file}: {exc}"
        checker._last_tombstone_error, checker._tombstone_errors = err, [err]
        return set()


def collect_agents_overlay(checker: Any) -> Dict[str, Path]:
    """Costruisce la mappa virtuale overlay (.staging/ > prod) sotto .agents/."""
    checker._last_tombstone_error = None
    checker._tombstone_errors = []
    stg_base = _stage_base(checker)
    deleted_rel = _load_tombstone_deleted(checker, stg_base / ".deleted_files.json")
    overlay: Dict[str, Path] = {}
    ignored = {"__pycache__", ".pytest_cache", ".wal"}
    for base, is_prod in (
        (checker.workspace_root / ".agents", True),
        (stg_base / ".agents", False),
    ):
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or any(pt in ignored for pt in p.parts):
                continue
            rel = p.relative_to(base).as_posix()
            if is_prod and f".agents/{rel}" in deleted_rel:
                continue
            overlay[rel] = p
    return overlay


def _is_skill_or_agent_rel(rel_k: str) -> bool:
    return (
        rel_k.endswith(("/SKILL.md", "/agent.md"))
        or rel_k in ("SKILL.md", "agent.md")
        or (rel_k.startswith("plugins/nk-gate/agents/") and rel_k.endswith(".md"))
    )


def _check_skill_agent_versions(overlay: Dict[str, Path], agents_txt: str) -> List[str]:
    mismatches: List[str] = (
        [] if VERSION in agents_txt else [f".agents/AGENTS.md: missing {VERSION}"]
    )
    for rel_k in sorted(overlay):
        if not _is_skill_or_agent_rel(rel_k):
            continue
        txt = overlay[rel_k].read_text(encoding="utf-8", errors="replace")
        m_ver = _SKILL_VERSION_RE.search(txt)
        if m_ver:
            if m_ver.group(1) != VERSION:
                mismatches.append(f".agents/{rel_k}: {m_ver.group(1)} != {VERSION}")
        elif VERSION not in txt:
            mismatches.append(f".agents/{rel_k}: missing {VERSION}")
    return mismatches


def _check_json_versions(checker: Any) -> List[str]:
    mismatches: List[str] = []
    for rel_j, key_n in (
        ("nk_tracking/quality_baseline.json", "_version"),
        ("nk_genome/nk_registry_manifest.json", "version"),
    ):
        jp = checker._resolve_overlay_file(rel_j)
        if jp is None:
            mismatches.append(f"{rel_j}:MISSING")
            continue
        try:
            jv = json.loads(jp.read_text(encoding="utf-8")).get(key_n)
            if jv != VERSION:
                mismatches.append(f"{rel_j}:{key_n}={jv}")
        except (OSError, ValueError, TypeError) as exc:
            mismatches.append(f"{rel_j}:invalid({exc})")
    return mismatches


def _check_root_bridge_parity(checker: Any) -> Tuple[Optional[Path], List[str]]:
    if (
        checker.workspace_root.name != "NK_Hub"
        or not (checker.workspace_root.parent / ".agents").is_dir()
    ):
        return None, []
    rb_cand = checker.workspace_root.parent / ".agents" / "AGENTS.md"
    if not rb_cand.is_file():
        return None, []
    rb_path = rb_cand
    counts = get_catalog_counts(checker.workspace_root)
    rb_txt = rb_path.read_text(encoding="utf-8", errors="replace")
    checks = (
        (VERSION, _ROOT_BRIDGE_VERSION_RE),
        (
            f"{counts['skills']} skill",
            re.compile(rf"(?<!\w)`?{counts['skills']}`?\s+`?skill`?(?!\w)"),
        ),
        (
            f"{counts['agents']} sub-agenti",
            re.compile(rf"(?<!\w)`?{counts['agents']}`?\s+`?sub-agenti`?(?!\w)"),
        ),
        (
            f"{counts['dashboard_nodes']} nodi",
            re.compile(rf"(?<!\w)`?{counts['dashboard_nodes']}`?\s+`?nodi`?(?!\w)"),
        ),
    )
    rb_missing = [tok for tok, pat in checks if not pat.search(rb_txt)]
    doc_p = checker._resolve_overlay_file("nk_docs_and_setup/root_bridge_AGENTS.md")
    if doc_p is not None:
        rb_sha = hashlib.sha256(rb_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        doc_sha = hashlib.sha256(doc_p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if rb_sha != doc_sha:
            rb_missing.append("root_bridge_AGENTS.md_sha256_parity")
    return rb_path, rb_missing


def _scan_md_rule_defs(agents_txt: str) -> Tuple[Set[str], List[str]]:
    seen_rules: Set[str] = set()
    dup_rules: List[str] = []
    for ln in agents_txt.splitlines():
        if not _MD_HEADING_RE.match(ln):
            continue
        for rid in _RULE_DEF_RE.findall(ln):
            if rid in seen_rules and rid not in dup_rules:
                dup_rules.append(rid)
            seen_rules.add(rid)
    return seen_rules, dup_rules


def _scan_overlay_rule_refs(overlay: Dict[str, Path], seen_rules: Set[str]) -> Dict[str, List[str]]:
    orphan_refs: Dict[str, List[str]] = {}
    placeholders = {"RULE-XX", "RULE-X", "RULE-NN"}
    for rel_k, fp in sorted(overlay.items()):
        if fp.suffix.lower() not in _RULE_SCAN_EXTS:
            continue
        for m_ref in _RULE_REF_RE.finditer(fp.read_text(encoding="utf-8", errors="ignore")):
            rid = m_ref.group(1)
            if "*" in rid or rid in placeholders or rid in seen_rules:
                continue
            bucket = orphan_refs.setdefault(rid, [])
            if rel_k not in bucket:
                bucket.append(rel_k)
    return orphan_refs


def _collect_ssot_errors(
    tomb_err: Optional[str],
    mismatches: List[str],
    dup_rules: List[str],
    orphan_refs: Dict[str, List[str]],
    rb_missing: List[str],
) -> Tuple[List[str], Optional[str]]:
    errors: List[str] = []
    if tomb_err:
        errors.append(tomb_err)
    if mismatches:
        errors.append(f"Version parity mismatch: {mismatches}")
    if dup_rules:
        errors.append(f"Duplicate AGENTS.md rule IDs: {dup_rules}")
    if orphan_refs:
        errors.append(f"Orphan [RULE-*] references: {sorted(orphan_refs)}")
    rb_adv = (
        f"External parent Root Bridge pending manual sync: missing {rb_missing}"
        if rb_missing
        else None
    )
    if rb_adv:
        errors.append(rb_adv)
    return errors, rb_adv


def check_ssot_governance(checker: Any) -> Dict[str, Any]:
    """Verifica parita versioni SSOT, Root Bridge padre e integrita [RULE-*]."""
    overlay = checker._collect_agents_overlay()
    tomb_err = checker._last_tombstone_error
    if "AGENTS.md" not in overlay:
        return (
            {"passed": False, "skipped": False, "tombstone_error": tomb_err, "details": tomb_err}
            if tomb_err
            else {"passed": True, "skipped": True, "details": _SYNTHETIC_SKIP_MSG}
        )
    agents_txt = overlay["AGENTS.md"].read_text(encoding="utf-8", errors="replace")
    has_tokens = any(
        t in agents_txt
        for t in (
            "RULE-",
            "Generation",
            "NK Hub Generation",
            "Carbon",
            "Nexus Keystone",
            "Regolamento",
            "Versione",
        )
    )
    if not (any(_is_skill_or_agent_rel(k) for k in overlay) or has_tokens):
        return (
            {"passed": False, "skipped": False, "tombstone_error": tomb_err, "details": tomb_err}
            if tomb_err
            else {"passed": True, "skipped": True, "details": _SYNTHETIC_SKIP_MSG}
        )
    mismatches = _check_skill_agent_versions(overlay, agents_txt) + _check_json_versions(checker)
    rb_path, rb_missing = _check_root_bridge_parity(checker)
    seen_rules, dup_rules = _scan_md_rule_defs(agents_txt)
    orphan_refs = _scan_overlay_rule_refs(overlay, seen_rules)
    errors, rb_adv = _collect_ssot_errors(tomb_err, mismatches, dup_rules, orphan_refs, rb_missing)
    return {
        "passed": not errors,
        "skipped": False,
        "expected_version": VERSION,
        "version_mismatches": mismatches,
        "tombstone_error": tomb_err,
        "root_bridge_checked": rb_path is not None,
        "root_bridge_path": str(rb_path) if rb_path is not None else None,
        "root_bridge_synced": not rb_missing,
        "root_bridge_missing": rb_missing,
        "root_bridge_advisory": rb_adv,
        "defined_rules_count": len(seen_rules),
        "duplicate_rule_ids": dup_rules,
        "orphan_rule_refs": orphan_refs,
        "details": "SSOT governance parity verified." if not errors else "; ".join(errors),
    }


def _find_baseline_stat(self_obj: Any) -> Tuple[Optional[Path], Any]:
    if self_obj._cached_baseline_stat is not None:
        return self_obj._cached_baseline_stat
    staging_b = self_obj.workspace_root / ".staging" / "nk_tracking" / "quality_baseline.json"
    prod_b = self_obj.workspace_root / "nk_tracking" / "quality_baseline.json"
    for cand in (staging_b, prod_b):
        try:
            b_stat = os.stat(cand)
            self_obj._cached_baseline_stat = (cand, b_stat)
            return cand, b_stat
        except OSError:
            continue
    return None, None


def _match_cached_baseline(
    cached: Optional[Dict[str, Any]], baseline_path: Path, b_stat: Any
) -> Optional[Dict[str, Any]]:
    if cached is None:
        return None
    cached_b_meta = cached.get("baseline_stat")
    cached_b_chk = cached.get("checks", {}).get("quality_baseline")
    ok = (
        isinstance(cached_b_meta, list)
        and len(cached_b_meta) == 3
        and cached_b_meta[0] == str(baseline_path)
        and int(cached_b_meta[1]) == b_stat.st_mtime_ns
        and int(cached_b_meta[2]) == b_stat.st_size
        and isinstance(cached_b_chk, dict)
    )
    return copy.deepcopy(cached_b_chk) if ok else None


def _extract_baseline_pct(data: Dict[str, Any], metrics: Dict[str, Any]) -> float:
    picked = _pick_metric_num(data, metrics, ("unit_tests_pass_pct", "pass_rate_pct", "pass_rate"))
    return 0.0 if picked is None else picked


def _extract_baseline_total(data: Dict[str, Any], metrics: Dict[str, Any]) -> int:
    picked = _pick_metric_num(
        data,
        metrics,
        (
            "unit_tests_total",
            "total_golden_tests",
            "total_tests",
            "golden_tests_count",
            "passed_tests",
        ),
    )
    return 0 if picked is None else int(picked)


def verify_baseline(self_obj: Any, cached: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Verifica che quality_baseline.json esista e abbia pass rate pari a 100% senza mai
    sovrascriverlo.
    """
    baseline_path, b_stat = _find_baseline_stat(self_obj)
    if baseline_path is None or b_stat is None:
        return {"passed": False, "status": "MISSING", "details": "quality_baseline.json missing."}
    if (hit := _match_cached_baseline(cached, baseline_path, b_stat)) is not None:
        return hit
    try:
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {
                "passed": False,
                "status": "CORRUPTED",
                "details": "Corrupted quality_baseline.json: root is not a dict",
            }
        raw_metrics = data.get("metrics")
        if raw_metrics is not None and not isinstance(raw_metrics, dict):
            return {
                "passed": False,
                "status": "CORRUPTED",
                "details": "Corrupted quality_baseline.json: metrics is not a dict",
            }
        metrics = raw_metrics or {}
        unit_pass = _extract_baseline_pct(data, metrics)
        total_tests = _extract_baseline_total(data, metrics)
        ok = unit_pass >= 100.0
        return {
            "passed": ok,
            "status": "PASS" if ok else "FAIL",
            "unit_pass_pct": unit_pass,
            "total_tests": total_tests,
            "details": f"Baseline pass rate: {unit_pass}%",
        }
    except (OSError, UnicodeDecodeError, ValueError, TypeError, OverflowError) as exc:
        return {
            "passed": False,
            "status": "CORRUPTED",
            "details": f"Corrupted quality_baseline.json: {exc}",
        }


STANDARD_MODULES_TO_PROBE: List[str] = [
    "sqlite3",
    "json",
    "csv",
    "re",
    "asyncio",
    "pathlib",
    "typing",
]
THIRD_PARTY_MODULES_TO_PROBE: List[str] = [
    "fastapi",
    "pydantic",
    "pytest",
    "pytest-cov",
    "pytest-asyncio",
    "uvicorn",
    "httpx",
    "psutil",
    "pywin32",
    "sqlalchemy",
]
CORE_HUB_MODULES: List[str] = ["pydantic", "psutil", "pytest", "pytest-cov", "pytest-asyncio"]
OPTIONAL_APP_MODULES: List[str] = ["fastapi", "uvicorn", "httpx", "pywin32", "sqlalchemy"]
_IMPORT_ALIAS_MAP: Dict[str, str] = {
    "pywin32": "win32api",
    "pytest-cov": "pytest_cov",
    "pytest-asyncio": "pytest_asyncio",
}


def _resolve_module_version(cleaned_name: str, target_import: str) -> Optional[str]:
    mod_ver: Optional[str] = None
    try:
        return importlib.metadata.version(cleaned_name)
    except importlib.metadata.PackageNotFoundError as exc:
        _ = exc
    try:
        mod = sys.modules.get(target_import) or importlib.import_module(target_import)
        if (ver_attr := getattr(mod, "__version__", None)) is not None:
            return str(ver_attr)
    except (ImportError, AttributeError, OSError, ValueError) as exc:
        _ = exc
    if cleaned_name in getattr(sys, "stdlib_module_names", set()):
        return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    return mod_ver


def check_module_availability(module_name: str) -> Dict[str, Any]:
    """Verifica la disponibilita, la versione e il percorso di un modulo Python."""
    cleaned = module_name.strip()
    result: Dict[str, Any] = {
        "module": cleaned,
        "available": False,
        "version": None,
        "location": None,
        "error": None,
    }
    target_import = _IMPORT_ALIAS_MAP.get(cleaned.lower(), cleaned)
    try:
        spec = importlib.util.find_spec(target_import)
    except Exception as exc:
        result["error"] = str(exc)
        return result
    if spec is None:
        try:
            result.update(
                {
                    "available": True,
                    "version": importlib.metadata.version(cleaned),
                    "location": "site-packages (package metadata)",
                }
            )
        except importlib.metadata.PackageNotFoundError as exc:
            result["error"] = str(exc)
        return result
    result["available"] = True
    result["location"] = getattr(spec, "origin", None) or "built-in / namespace"
    result["version"] = _resolve_module_version(cleaned, target_import)
    return result


def _append_section_lines(lines: List[str], title: str, mapping: Dict[str, Any]) -> None:
    lines.extend(("-" * 80, title))
    for name, info in mapping.items():
        status = "[AVAILABLE]" if info["available"] else "[MISSING]"
        ver = f"v{info['version']}" if info["version"] else ""
        lines.append(f"  {status:12} {name:15} {ver}")


def format_human_readable(data: Dict[str, Any]) -> str:
    """Formatta i risultati della sonda in un rapporto testuale leggibile."""
    lines: List[str] = [
        "=" * 80,
        "NK HUB GENERATION: ENVIRONMENT CAPABILITY PROBE (1.0.0-Generation)",
        "=" * 80,
        f"Timestamp:   {data.get('timestamp')}",
        f"Python:      {data['python']['version'].split()[0]} ({data['python']['implementation']})",
        f"Executable:  {data['python']['executable']}",
        f"OS:          {data['os']['system']} {data['os']['release']}",
    ]
    for title, mapping in (
        ("[STANDARD LIBRARY MODULES]", data.get("standard_modules", {})),
        ("[CORE HUB MODULES]", data.get("core_hub_modules", {})),
        ("[OPTIONAL APP MODULES]", data.get("optional_app_modules", {})),
    ):
        _append_section_lines(lines, title, mapping)
    summary = data["summary"]
    avail_count = summary["available_count"]
    total_probed = summary["total_probed"]
    lines.extend(
        [
            "=" * 80,
            f"STATUS: {summary['status']} | Available: {avail_count}/{total_probed}",
            "=" * 80,
        ]
    )
    return "\n".join(lines)


__all__ = [
    "CORE_HUB_MODULES",
    "DEFAULT_VERSION",
    "OPTIONAL_APP_MODULES",
    "STANDARD_MODULES_TO_PROBE",
    "THIRD_PARTY_MODULES_TO_PROBE",
    "check_baseline_alignment",
    "check_module_availability",
    "check_ssot_governance",
    "collect_agents_overlay",
    "format_human_readable",
    "get_expected_skills_count",
    "resolve_overlay_file",
    "verify_baseline",
]
