# -*- coding: utf-8 -*-
# [ROLE]: SARIF 2.1.0 normalizer, finding deduplicator, and M4 deterministic audit runner.
"""Normalizzatore SARIF 2.1.0, deduplica findings e metrica M4 per NK-Verify v7."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

from _internal.nk_common.io import is_reparse_entry, read_json_safe
from _internal.nk_common.nk_project_contract import resolve_profile
from _internal.nk_verify_engine import VERIFY_SCHEMA_VERSION, build_sanitized_env  # noqa: F401
from _internal.nk_verify_engine.sarif_parsers import (  # noqa: F401
    _CLI_PARSERS,
    _DET_ORIGIN,
    _FP001_LOCK_FILES,
    _FP001_RULE_ALLOW,
    _MYPY_RE,
    _PY_MANIFESTS,
    _REAL_SECRET_RULES,
    _RUFF_HIGH_RULES,
    _TSC_RE,
    _detect_py_manifest,
    _has_py_deps_manifest,
    _is_fp001_gitleaks,
    _is_test_rel,
    _loads_safe,
    _lock_files_has_sha,
    _mk,
    _norm_rel,
    _norm_sev,
    _parse_bandit,
    _parse_eslint,
    _parse_gitleaks,
    _parse_mypy,
    _parse_pip_audit,
    _parse_ruff,
    _parse_tsc,
    _pyproject_has_deps,
    _ruff_severity,
    _strip_dot_slash,
    _to_text,
)
from _internal.nk_verify_engine.sarif_scoping import (
    build_mypy_cmd,
    build_mypy_rel_filter,
    build_pip_audit_cmd,
    filter_node_check_js_files,  # noqa: F401
    is_legacy_v1_baseline,
    resolve_code_shape_baseline_path,
    select_tool_rel_filter,
    should_skip_code_shape,
)
from _internal.nk_verify_engine.sarif_tool_runners import (  # noqa: F401
    _CLI_TOOL_OPT_KEYS,
    _FI_H3_ERRORS,
    _JS_CHECK_EXTS,
    _JS_EXTS,
    _JS_UNCHECKED_EXTS,
    _LOCKFILES,
    _NODE_LINE_RE,
    _SKIP_DIRS,
    _WIN32_BATCH_MAX_CHARS,
    _batch_target_args,
    _collect_js_check_files,
    _collect_py_files,
    _combine_statuses,
    _confined_files,
    _default_run_sub,
    _exec_cli_chunk,
    _has_js_files,
    _has_node_for_fallback,
    _has_unchecked_js_files,
    _is_malformed_appsec_findings,
    _maybe_run_js_fallback,
    _normalize_appsec_findings,
    _normalize_opengrep_findings,
    _record_tool_diag,
    _resolve_appsec_static_status,
    _resolve_cli_exe,
    _run_appsec_static_check,
    _run_cli_tool,
    _run_node_check_fallback,
    _run_npm_audit_check,
    _run_opengrep,
    _run_opengrep_and_appsec,
)

_SARIF_SCHEMA_URL = "https://json.schemastore.org/sarif-2.1.0.json"
_SEV_RANK: Dict[str, int] = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}
_SEV_SARIF: Dict[str, str] = {
    "CRITICAL": "error",
    "HIGH": "error",
    "MEDIUM": "warning",
    "LOW": "note",
}
_RICH_PROPS = (
    "status",
    "evidence",
    "source",
    "sink",
    "impact",
    "confidence",
    "repro_hint",
    "origin",
    "metric",
    "symbol_name",
    "baseline",
    "current",
    "delta",
)
_STRUCT_CS_PROPS = ("metric", "symbol_name", "baseline", "current", "delta")
_NOISE_RULE_IDS = frozenset(("B404", "B603", "IMPORT-UNTYPED", "TRY004"))


def is_info_noise_finding(finding: Dict[str, Any]) -> bool:
    """Filtro condiviso tra produzione e calibrazione per noise informativo noto."""
    rid = str(finding.get("ruleId") or finding.get("rule_id") or "").upper()
    return rid in _NOISE_RULE_IDS


def _safe_line(raw: Dict[str, Any]) -> int:
    try:
        return max(0, int(raw.get("line") or raw.get("line_number") or 0))
    except (TypeError, ValueError):
        return 0


def _first_str(raw: Dict[str, Any], *keys: str, default: str = "") -> str:
    for k in keys:
        if (val := raw.get(k)) is not None and str(val).strip():
            return str(val).strip()
    return default


def _norm_dedup_entry(raw: Dict[str, Any]) -> Tuple[Tuple[str, int, str], Dict[str, Any]]:
    raw_fp = _first_str(raw, "file", "file_path").replace("\\", "/")
    fp = raw_fp if Path(raw_fp).is_absolute() else _strip_dot_slash(raw_fp)
    ln = _safe_line(raw)
    rid, msg = _first_str(raw, "rule_id", "id"), _first_str(raw, "message", "title")
    entry: Dict[str, Any] = {
        "tool": _first_str(raw, "tool", "lens", default="unknown"),
        "rule_id": rid,
        "file": fp,
        "line": ln,
        "severity": _norm_sev(_first_str(raw, "severity", default="MEDIUM")),
        "message": msg,
    }
    for k in _RICH_PROPS:
        val = (raw.get("evidence") or raw.get("prover_evidence")) if k == "evidence" else raw.get(k)
        if k in _STRUCT_CS_PROPS and k in raw:
            entry[k] = val
        elif val not in (None, ""):
            entry[k] = val
    return (fp.lower(), ln, rid if rid else msg[:80]), entry


def _prefer_entry(cand: Dict[str, Any], existing: Dict[str, Any]) -> bool:
    cr, er = _SEV_RANK[cand["severity"]], _SEV_RANK[existing["severity"]]
    if cr != er:
        return cr > er
    ce, ee = cand.get("status") == "CONFIRMED_EXEC", existing.get("status") == "CONFIRMED_EXEC"
    return ce if ce != ee else (bool(cand.get("evidence")) and not bool(existing.get("evidence")))


def _merge_rich_fields(winner: Dict[str, Any], loser: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(winner)
    for k in _RICH_PROPS:
        if out.get(k) in (None, "") and loser.get(k) not in (None, ""):
            out[k] = loser[k]
    if winner.get("origin") == _DET_ORIGIN or loser.get("origin") == _DET_ORIGIN:
        out["origin"] = _DET_ORIGIN
    if not out.get("message") and loser.get("message"):
        out["message"] = loser["message"]
    return out


def deduplicate_findings(findings: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplica findings per (norm_file.lower(), line, rule_id|msg) unendo metadati ricchi."""
    merged: Dict[Tuple[str, int, str], Dict[str, Any]] = {}
    for raw in findings:
        if not isinstance(raw, dict):
            continue
        key, entry = _norm_dedup_entry(raw)
        if key not in merged:
            merged[key] = entry
        elif _prefer_entry(entry, merged[key]):
            merged[key] = _merge_rich_fields(entry, merged[key])
        else:
            merged[key] = _merge_rich_fields(merged[key], entry)
    return list(merged.values())


def _sarif_uri(fp: str) -> str:
    return quote(str(fp or ".").replace("\\", "/"), safe="/-_.~:")


def build_sarif_document(
    findings: Sequence[Dict[str, Any]], *, tool_name: str = "nk-verify-v7"
) -> Dict[str, Any]:
    """Costruisce un documento conforme a SARIF 2.1.0."""
    rules: Dict[str, Dict[str, Any]] = {}
    rule_rank: Dict[str, int] = {}
    results: List[Dict[str, Any]] = []
    for it in deduplicate_findings(findings):
        rid, lvl = it["rule_id"] or "NK-FINDING", _SEV_SARIF.get(it["severity"], "warning")
        srank = _SEV_RANK.get(it["severity"], 2)
        if rid not in rules:
            rules[rid] = {
                "id": rid,
                "name": rid,
                "shortDescription": {"text": it["message"] or rid},
                "defaultConfiguration": {"level": lvl},
            }
            rule_rank[rid] = srank
        elif srank > rule_rank[rid]:
            rules[rid]["defaultConfiguration"]["level"] = lvl
            rule_rank[rid] = srank
        props = {
            "sourceTool": it["tool"],
            "nkSeverity": it["severity"],
            **{k: it[k] for k in _RICH_PROPS if k in it},
        }
        phys: Dict[str, Any] = {"artifactLocation": {"uri": _sarif_uri(it["file"] or ".")}}
        if int(it.get("line") or 0) > 0:
            phys["region"] = {"startLine": int(it["line"])}
        results.append(
            {
                "ruleId": rid,
                "level": lvl,
                "message": {"text": it["message"] or rid},
                "locations": [{"physicalLocation": phys}],
                "properties": props,
            }
        )
    return {
        "$schema": _SARIF_SCHEMA_URL,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": tool_name,
                        "version": VERIFY_SCHEMA_VERSION,
                        "rules": list(rules.values()),
                    }
                },
                "results": results,
            }
        ],
    }


def _scan_py_ast_guard(
    rel: str, code: str, root: Path, validator_cls: Any, goodhart_fn: Any
) -> List[Dict[str, Any]]:
    items = [
        _mk(
            "ast_guard",
            v.violation_type.value,
            rel,
            int(v.line_number or 0),
            v.severity,
            v.message,
            root,
        )
        for v in validator_cls.check_sast_constructs(code, target_file=rel)
    ]
    if not (rel.lower().startswith("tests/") or Path(rel).name.lower().startswith("test_")):
        return items
    try:
        tree = ast.parse(code, filename=rel)
    except SyntaxError:
        return items
    items.extend(
        _mk(
            "ast_guard",
            a.get("rule_id") or "GOODHART",
            rel,
            int(a.get("line_number") or 0),
            a.get("severity") or "MEDIUM",
            a.get("message") or "",
            root,
        )
        for a in goodhart_fn(tree, filename=rel, rel_path=rel, source_code=code)
    )
    return items


def _resolve_ruff_config_path(root: Path) -> Optional[Path]:
    rel = Path("nk_genome/configs/presets/ruff_nk_v3.toml")
    cands = [root / "ruff.toml", *(b / rel for b in Path(__file__).resolve().parents[3:])]
    return next((p for p in cands if not is_reparse_entry(p) and p.is_file()), None)


def _build_ruff_cmd(root: Path, ruff_excl: str) -> List[str]:
    cfg = _resolve_ruff_config_path(root)
    cfg_args = ["--config", str(cfg)] if cfg else []
    return [
        "ruff",
        "check",
        "--output-format",
        "json",
        *cfg_args,
        "--extend-select",
        "F821,S102,S301,S307,S501,S602,S608",
        "--exclude",
        ruff_excl,
    ]


def _resolve_code_shape_profile(root: Path) -> str:
    return resolve_profile(root, reparse_fn=is_reparse_entry)


def _load_code_shape_baseline(root: Path) -> Dict[str, Any]:
    bp = resolve_code_shape_baseline_path(root)
    if bp is None:
        return {}
    return read_json_safe(bp, require_dict=True, reparse_check=is_reparse_entry) or {}


def _run_code_shape_guard(
    root: Path, py_items: Sequence[Tuple[Path, str, str]]
) -> List[Dict[str, Any]]:
    base = _load_code_shape_baseline(root)
    prof = _resolve_code_shape_profile(root)
    if should_skip_code_shape(root, prof, base):
        return []
    if prof == "app-repo-fullstack" and is_legacy_v1_baseline(base):
        base = {}
    from _internal.nk_common import code_shape as cs

    pol, reports, lmap, out = cs.load_code_shape_policy(workspace_root=root), [], {}, []
    for fp, _, code in py_items:
        rel = _norm_rel(str(fp), root)
        try:
            raw_b = fp.read_bytes()
            raw_sz, raw_src = len(raw_b), raw_b.decode("utf-8-sig", errors="replace")
        except OSError:
            raw_sz, raw_src = len(code.encode("utf-8")), code
        rep = cs.evaluate_file_shape(rel, raw_src, policy=pol, profile=prof)
        reports.append({**rep, "bytes": raw_sz})
        kfp = cs.STAGING_PREFIX_RE.sub("", rel)
        for v in rep["violations"]:
            rid, ln = v["rule_id"], int(v.get("line_number") or 1)
            lmap.setdefault((kfp, rid, str(v.get("symbol_name") or "")), ln)
            lmap.setdefault((kfp, rid, ""), ln)
    for r in cs.evaluate_baseline_ratchet(reports, base, policy=pol)["regressions"]:
        fp, rid, sym = r["file_path"], r["rule_id"], str(r.get("symbol_name") or "")
        ln = int(r.get("line_number") or 0) or lmap.get((fp, rid, sym), lmap.get((fp, rid, ""), 1))
        finding = _mk("ast_guard", rid, fp, ln, "HIGH", r["message"], root)
        finding.update({k: r.get(k) for k in _STRUCT_CS_PROPS})
        out.append(finding)
    return out


def _run_ast_guard(root: Path, py_files: List[Path]) -> Tuple[str, List[Dict[str, Any]]]:
    if not py_files:
        return "SKIPPED", []
    try:
        from _internal.ast_guard_validator.anti_goodhart_rules import (
            collect_anti_goodhart_violations,
        )
        from _internal.ast_guard_validator.dead_code_guard import find_silent_fail_open_violations
        from _internal.ast_guard_validator.validator import ASTGuardValidator
    except ImportError:
        return "UNVERIFIED", []
    findings: List[Dict[str, Any]] = []
    py_items: List[Tuple[Path, str, str]] = []
    for fp in py_files:
        try:
            code = fp.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        rel = _norm_rel(str(fp), root)
        py_items.append((fp, "", code))
        findings.extend(
            _scan_py_ast_guard(rel, code, root, ASTGuardValidator, collect_anti_goodhart_violations)
        )
    findings.extend(
        _mk(
            "ast_guard",
            s.rule_id,
            s.file_path,
            int(s.line_number or 0),
            s.severity,
            s.message,
            root,
        )
        for s in find_silent_fail_open_violations(py_items)
    )
    findings.extend(_run_code_shape_guard(root, py_items))
    return ("PASS" if not findings else "FAIL"), findings


def _build_py_linter_cmds(
    root: Path,
    files: Optional[Sequence[str]],
    py_files: List[Path],
    confined: Optional[List[Path]],
) -> Dict[str, Optional[List[str]]]:
    has_py = bool(py_files)
    all_targets = (root, *py_files)
    has_stg_tgt = any(".staging" in p.as_posix().lower() for p in all_targets)
    has_tst_tgt = any(
        "tests/" in p.as_posix().lower() or p.name.lower().startswith("test_") for p in all_targets
    )
    ruff_excl = (
        ".git,.venv,venv,node_modules,__pycache__,dist,build,.next"
        if has_stg_tgt
        else ".git,.venv,venv,node_modules,.staging,__pycache__,dist,build,.next"
    )
    bandit_excl = ",".join(
        p
        for p in ("tests", ".venv", ".staging", "node_modules", "venv", ".git")
        if not ((p == ".staging" and has_stg_tgt) or (p == "tests" and has_tst_tgt))
    )
    return {
        "ruff": _build_ruff_cmd(root, ruff_excl) if has_py else None,
        "mypy": build_mypy_cmd(root, files, has_py),
        "bandit": ["bandit", "-r", "-x", bandit_excl, "-s", "B101", "-f", "json", "-q"]
        if has_py
        else None,
        "pip-audit": build_pip_audit_cmd(
            root,
            confined,
            has_root_manifest_fn=_has_py_deps_manifest,
            pyproject_has_deps_fn=_pyproject_has_deps,
        ),
    }


def _build_gitleaks_spec(
    root: Path,
    confined: Optional[List[Path]],
) -> Tuple[Optional[List[str]], Optional[set[str]]]:
    if confined is None:
        return [
            "gitleaks",
            "detect",
            "--no-git",
            "--source",
            ".",
            "--report-format",
            "json",
            "--report-path",
            "-",
        ], None
    allowed_set = {_norm_rel(str(p), root).lower() for p in confined}
    if not confined:
        return None, allowed_set
    gl_src = str(confined[0]) if len(confined) == 1 else "."
    cmd = [
        "gitleaks",
        "detect",
        "--no-git",
        "--source",
        gl_src,
        "--report-format",
        "json",
        "--report-path",
        "-",
    ]
    return cmd, (None if len(confined) == 1 else allowed_set)


def _build_gl_and_js_cmds(
    root: Path,
    files: Optional[Sequence[str]],
    confined: Optional[List[Path]],
) -> Tuple[Dict[str, Optional[List[str]]], List[str], Optional[set[str]]]:
    gl_cmd, gl_filter = _build_gitleaks_spec(root, confined)
    js_tgts = (
        [str(p) for p in confined if p.suffix.lower() in _JS_EXTS]
        if confined is not None
        else ["."]
    )
    has_eslint = _has_js_files(root, files) and (confined is None or bool(js_tgts))
    cmds: Dict[str, Optional[List[str]]] = {
        "gitleaks": gl_cmd,
        "eslint": ["eslint", "-f", "json"] if has_eslint else None,
        "tsc": ["tsc", "--noEmit"] if (root / "tsconfig.json").is_file() else None,
    }
    return cmds, js_tgts, gl_filter


def _build_cli_specs(
    root: Path, files: Optional[Sequence[str]], py_files: List[Path]
) -> Tuple[Dict[str, Optional[List[str]]], Dict[str, List[str]], Optional[set[str]]]:
    confined = _confined_files(root, files) if files is not None else None
    py_cmds = _build_py_linter_cmds(root, files, py_files, confined)
    extra_cmds, js_tgts, gl_filter = _build_gl_and_js_cmds(root, files, confined)
    specs: Dict[str, Optional[List[str]]] = {
        "ruff": py_cmds["ruff"],
        "mypy": py_cmds["mypy"],
        "bandit": py_cmds["bandit"],
        "gitleaks": extra_cmds["gitleaks"],
        "pip-audit": py_cmds["pip-audit"],
        "eslint": extra_cmds["eslint"],
        "tsc": extra_cmds["tsc"],
    }
    py_tgts = [str(f) for f in py_files] if py_files else []
    batches: Dict[str, List[str]] = (
        {t: py_tgts for t in ("ruff", "mypy", "bandit")} if py_files else {}
    )
    if specs["eslint"] is not None:
        batches["eslint"] = js_tgts
    return specs, batches, gl_filter


def _compute_score(deduped: Sequence[Dict[str, Any]]) -> Tuple[float, Dict[str, int]]:
    counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for f in deduped:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    pen = (
        counts["CRITICAL"] * 2.5
        + counts["HIGH"] * 1.5
        + counts["MEDIUM"] * 0.5
        + counts["LOW"] * 0.1
    )
    return round(max(0.0, min(10.0, 10.0 - pen)), 2), counts


def _missing_root_result() -> Dict[str, Any]:
    return {
        "tool_statuses": {},
        "tool_diagnostics": {},
        "executed_tools": [],
        "unverified_tools": ["root_missing"],
        "failed_tools": [],
        "skipped_tools": [],
        "sarif_verified_density": 0.0,
        "critical_count": 0,
        "high_count": 0,
        "medium_count": 0,
        "low_count": 0,
        "findings": [],
        "sarif": build_sarif_document([]),
        "deterministic_score_10": 0.0,
        "truncated": False,
        "scope_coverage": "UNVERIFIED",
    }


def _run_ast_guard_safe(
    root: Path, py_files: List[Path], diagnostics: Dict[str, str]
) -> Tuple[str, List[Dict[str, Any]]]:
    try:
        return _run_ast_guard(root, py_files)
    except _FI_H3_ERRORS as exc:
        _record_tool_diag(diagnostics, "ast_guard", f"{type(exc).__name__}: {exc}")
        return "UNVERIFIED", []


def run_deterministic_sarif_audit(
    project_root: Path,
    *,
    files: Optional[Sequence[str]] = None,
    run_sub_fn: Any = None,
    which_fn: Any = None,
    timeout_sec: float = 45.0,
    policy_pack: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Esegue scanner deterministici, normalizza in SARIF 2.1.0 e calcola M4."""
    root = Path(project_root)
    if not root.is_dir():
        return _missing_root_result()
    eff_to, py_files = min(max(1.0, float(timeout_sec)), 90.0), _collect_py_files(root, files)
    truncated = len(py_files) > 2000
    py_files = py_files[:2000] if truncated else py_files
    diagnostics: Dict[str, str] = {}
    statuses, raw_findings = _run_opengrep_and_appsec(
        root,
        files,
        run_sub_fn=run_sub_fn,
        which_fn=which_fn,
        timeout_sec=eff_to,
        diagnostics=diagnostics,
    )
    statuses["ast_guard"], ag_findings = _run_ast_guard_safe(root, py_files, diagnostics)
    raw_findings.extend(ag_findings)
    specs, batches, gl_filter = _build_cli_specs(root, files, py_files)
    mypy_filter = build_mypy_rel_filter(root, files, _confined_files, _norm_rel)
    for tool, cmd in specs.items():
        if cmd is None:
            statuses[tool] = "SKIPPED"
            continue
        rel_flt = select_tool_rel_filter(tool, gl_filter, mypy_filter)
        statuses[tool], tf = _run_cli_tool(
            tool,
            cmd,
            root,
            run_sub_fn=run_sub_fn,
            which_fn=which_fn,
            timeout_sec=eff_to,
            diagnostics=diagnostics,
            batch_targets=batches.get(tool),
            allowed_rel_filter=rel_flt,
        )
        raw_findings.extend(tf)
    raw_findings.extend(
        _maybe_run_js_fallback(
            root,
            files,
            statuses,
            policy_pack,
            run_sub_fn=run_sub_fn,
            which_fn=which_fn,
            timeout_sec=eff_to,
            diagnostics=diagnostics,
        )
    )
    deduped = deduplicate_findings(raw_findings)
    score, counts = _compute_score(deduped)
    executed = sorted(t for t, s in statuses.items() if s in ("PASS", "FAIL"))
    unverified = sorted(t for t, s in statuses.items() if s in ("UNVERIFIED", "TOOL_MISSING"))
    denom = len(executed) + len(unverified)
    return {
        "tool_statuses": statuses,
        "tool_diagnostics": diagnostics,
        "executed_tools": executed,
        "unverified_tools": unverified,
        "failed_tools": sorted(t for t, s in statuses.items() if s == "FAIL"),
        "skipped_tools": sorted(t for t, s in statuses.items() if s == "SKIPPED"),
        "sarif_verified_density": round(len(executed) / denom, 4) if denom > 0 else 0.0,
        "critical_count": counts["CRITICAL"],
        "high_count": counts["HIGH"],
        "medium_count": counts["MEDIUM"],
        "low_count": counts["LOW"],
        "findings": deduped,
        "sarif": build_sarif_document(deduped),
        "deterministic_score_10": score,
        "truncated": truncated,
        "scope_coverage": "UNVERIFIED" if truncated else "COMPLETE",
    }


__all__ = [
    "build_sanitized_env",
    "build_sarif_document",
    "deduplicate_findings",
    "filter_node_check_js_files",
    "is_info_noise_finding",
    "run_deterministic_sarif_audit",
]
