#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Facciata CLI unificata NK-Verify / TAS v7 (@domain_id: DOM-04)."""
from __future__ import annotations
import argparse, json, math, os, re, shutil, subprocess, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
for _cand_dir in (_PROD_SCRIPTS_DIR, _SCRIPT_DIR):
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
__nk_domain__: str = "DOM-04"
__nk_role__: str = "verify_engine"
__nk_facade__: str = "nk_verify_engine"
_BOOTED = False
_DOCTOR_TOOLS = ("opengrep", "ruff", "mypy", "bandit", "gitleaks", "pip-audit", "eslint", "tsc", "npm")
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/~^-]{0,127}$")
_SARIF_SEV_TO_P: Dict[str, str] = {"CRITICAL": "P0", "HIGH": "P1", "MEDIUM": "P2", "LOW": "P3"}
_PREVIEW_MIRROR_RE = re.compile(r"^(?:.*/)?(?:ap_preview_|nk_ap_preview_|nk_preview_)[^/]+/(.+)$", re.I)
_SARIF_LVL_TO_SEV: Dict[str, str] = {"error": "HIGH", "warning": "MEDIUM", "note": "LOW", "none": "LOW"}
_NON_APP_DIRS = frozenset(("tests", ".staging", ".venv", "venv", "__pycache__"))
_DET_ORIGIN = "deterministic_sarif"
def _prepend_pkg(mod_name: str, stg_dir: str, prod_dir: str = "") -> None:
    if mod_name not in sys.modules:
        if not os.path.isdir(stg_dir):
            return
        __import__(mod_name)
    mod = sys.modules[mod_name]
    cur, out = list(getattr(mod, "__path__", ())), []
    for cand in (stg_dir, *cur, prod_dir):
        if cand and os.path.isdir(cand) and not any(os.path.normcase(cand) == os.path.normcase(x) for x in out):
            out.append(cand)
    mod.__path__ = out
def _ensure_boot() -> None:
    global _BOOTED
    if _BOOTED:
        return
    if _SCRIPT_DIR in sys.path:
        sys.path.remove(_SCRIPT_DIR)
    sys.path.insert(0, _SCRIPT_DIR)
    try:
        from _boot import boot_facade
        boot_facade(__file__, pkg=None)
    except ImportError:
        pass
    if _SCRIPT_DIR != _PROD_SCRIPTS_DIR:
        si, pi = os.path.join(_SCRIPT_DIR, "_internal"), os.path.join(_PROD_SCRIPTS_DIR, "_internal")
        _prepend_pkg("_internal", si, pi)
        for sub in ("nk_verify_engine", "ast_guard_validator"):
            _prepend_pkg(f"_internal.{sub}", os.path.join(si, sub), os.path.join(pi, sub))
    _BOOTED = True
def _read_text(path_str: Optional[str]) -> str:
    p = Path(path_str) if path_str else None
    return p.read_text(encoding="utf-8-sig", errors="replace") if (p is not None and p.is_file()) else ""
def _read_json(path_str: Optional[str], default: Any) -> Any:
    raw = _read_text(path_str)
    return json.loads(raw) if raw.strip() else default
def _load_memories_text(root: Path) -> str:
    for base in (root, Path(_PROD_SCRIPTS_DIR).parent):
        cand = base / "nk_genome" / "validator" / "memories.md"
        if cand.is_file():
            return cand.read_text(encoding="utf-8-sig", errors="replace")
    return ""
def _git_out(root: Path, git_args: Sequence[str]) -> str:
    if not (git_bin := shutil.which("git")):
        return ""
    try:
        proc = subprocess.run([git_bin, *git_args], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15.0, shell=False, check=False)  # noqa: S603
        return proc.stdout if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""
def _resolve_changes(root: Path, args: argparse.Namespace) -> Tuple[List[str], str]:
    files = list(args.files or [])
    ref = str(args.base_ref).strip() if args.base_ref else ""
    if ref and not _GIT_REF_RE.match(ref):
        raise ValueError(f"base_ref non valido: {args.base_ref!r}")
    if not files and ref:
        tracked = _git_out(root, ("-c", "core.quotepath=false", "diff", "--name-only", "--diff-filter=d", ref, "--"))
        untracked = _git_out(root, ("-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"))
        seen: set[str] = set()
        for ln in (*tracked.splitlines(), *untracked.splitlines()):
            clean = ln.strip()
            if clean and clean not in seen:
                seen.add(clean)
                files.append(clean)
    diff_text = _read_text(args.diff_file) if args.diff_file else ""
    if not diff_text and ref:
        diff_text = _git_out(root, ("-c", "core.quotepath=false", "diff", "--no-ext-diff", "--no-textconv", ref, "--"))
    return files, diff_text
def _norm_cov_rel(raw: str, root: Optional[Path]) -> str:
    s = str(raw or "").replace("\\", "/").strip()
    if root is not None:
        pfx = root.resolve().as_posix().rstrip("/") + "/"
        if s.lower().startswith(pfx.lower()):
            s = s[len(pfx):]
    if m := _PREVIEW_MIRROR_RE.match(s):
        s = m.group(1)
    while s.startswith("./"):
        s = s[2:]
    return s.lstrip("/")
def _is_app_py_rel(rel: str) -> bool:
    low = rel.replace("\\", "/").lower()
    parts = [p for p in low.split("/") if p]
    name = parts[-1] if parts else ""
    return low.endswith(".py") and not (any(p in _NON_APP_DIRS for p in parts[:-1]) or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py")
def _filter_app_cov_files(raw: Any, root: Optional[Path]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get("files"), dict):
        return {**raw, "files": {k_n: v for k, v in raw["files"].items() if _is_app_py_rel(k_n := _norm_cov_rel(str(k), root))}}
    return raw
def _load_coverage_json(args: argparse.Namespace, root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    cov_path = getattr(args, "coverage_file", None)
    return _filter_app_cov_files(_read_json(cov_path, None), root) if cov_path else None
def _compact_sarif_summary(sarif_res: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("tool_statuses", "executed_tools", "unverified_tools", "sarif_verified_density", "deterministic_score_10", "critical_count", "high_count", "medium_count", "low_count")
    return {**{k: sarif_res.get(k, {} if k == "tool_statuses" else ([] if k.endswith("_tools") else 0)) for k in keys}, "truncated": bool(sarif_res.get("truncated", False)), "top_findings": list((sarif_res.get("findings") or [])[:20])}
def _emit(payload: Any, args: argparse.Namespace, filename: str) -> None:
    if isinstance(payload, dict) and "sarif" in payload and "findings" in payload:
        payload = {k: v for k, v in payload.items() if k != "sarif"}
    if args.out_dir:
        out_path = Path(args.out_dir) / filename
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        if isinstance(payload, dict):
            print(json.dumps({"status": payload.get("status") or payload.get("verdict") or "OK", "out_file": str(out_path), "findings_count": payload.get("findings_count", len(payload.get("findings") or []))}, ensure_ascii=False))
            return
    print(json.dumps(payload, indent=2 if args.json else None, ensure_ascii=False))
def _handle_doctor(_args: argparse.Namespace, di: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine import VERIFY_SCHEMA_VERSION
    which_fn = (di or {}).get("which_fn")
    finder = which_fn or shutil.which
    og_path: Optional[str] = None
    if which_fn is not None:
        og_path = which_fn("opengrep")
    else:
        try:
            from _internal.ast_guard_validator import appsec_engine as ae
            og_path = ae._resolve_opengrep_bin() if callable(getattr(ae, "_resolve_opengrep_bin", None)) else None
        except ImportError:
            og_path = None
    tools = {name: {"available": bool(hit := (og_path if name == "opengrep" else finder(name))), "path": hit} for name in _DOCTOR_TOOLS}
    avail = sum(1 for v in tools.values() if v["available"])
    total = len(tools)
    status = "PASS" if avail == total else ("PARTIAL" if avail > 0 else "UNVERIFIED")
    return {"schema_version": VERIFY_SCHEMA_VERSION, "status": status, "available_count": avail, "total_count": total, "tools": tools}
def _run_probes_for_cli(root: Path, args: argparse.Namespace, files: Sequence[str], diff_text: str, *, with_pbt: bool) -> Optional[Dict[str, Any]]:
    cov_json = _load_coverage_json(args, root)
    if not (args.with_mutation or with_pbt or cov_json is not None):
        return None
    from _internal.nk_verify_engine.dynamic_probes import run_dynamic_probes
    return run_dynamic_probes(root, changed_files=files, diff_text=diff_text, coverage_json=cov_json, with_mutation=bool(args.with_mutation), with_pbt=with_pbt, test_targets=tuple(getattr(args, "test_targets", None) or ()))
def _handle_deterministic(root: Path, args: argparse.Namespace, di: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine.blast_radius import compute_blast_radius
    from _internal.nk_verify_engine.sarif_normalizer import run_deterministic_sarif_audit
    kw = {k: v for k, v in (di or {}).items() if k in ("run_sub_fn", "which_fn") and v is not None}
    files, diff_text = _resolve_changes(root, args)
    scope = files if (args.files is not None or args.base_ref) else None
    out: Dict[str, Any] = {"sarif_audit": run_deterministic_sarif_audit(root, files=scope, **kw), "blast_radius": compute_blast_radius(root, files) if files else None}
    if (probes := _run_probes_for_cli(root, args, files, diff_text, with_pbt=bool(args.with_pbt))) is not None:
        out["dynamic_probes"] = probes
    return out
def _handle_prepare_capsule(root: Path, args: argparse.Namespace, di: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine.blast_radius import compute_blast_radius
    from _internal.nk_verify_engine.lens_panel import prepare_lens_prompts
    from _internal.nk_verify_engine.sarif_normalizer import run_deterministic_sarif_audit
    kw = {k: v for k, v in (di or {}).items() if k in ("run_sub_fn", "which_fn") and v is not None}
    files, diff_text = _resolve_changes(root, args)
    scope = files if (args.files is not None or args.base_ref) else None
    sarif_res = run_deterministic_sarif_audit(root, files=scope, **kw)
    blast = compute_blast_radius(root, files)
    probes = _run_probes_for_cli(root, args, files, diff_text, with_pbt=bool(args.with_pbt or args.profile != "quick"))
    lenses = prepare_lens_prompts(diff_text, files, profile=args.profile, requirements=_read_text(args.requirements), blast_radius=blast, sarif_summary=_compact_sarif_summary(sarif_res))
    return {"profile": args.profile, "changed_files": files, "sarif_audit": sarif_res, "blast_radius": blast, "dynamic_probes": probes, "lenses": lenses}
def _handle_prepare_lenses(root: Path, args: argparse.Namespace) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine.blast_radius import compute_blast_radius
    from _internal.nk_verify_engine.lens_panel import prepare_lens_prompts
    files, diff_text = _resolve_changes(root, args)
    return prepare_lens_prompts(diff_text, files, profile=args.profile, requirements=_read_text(args.requirements), blast_radius=compute_blast_radius(root, files) if files else None)
def _handle_prepare_disprover(root: Path, args: argparse.Namespace) -> str:
    _ensure_boot()
    from _internal.nk_verify_engine.lens_panel import prepare_disprover_prompt
    _files, diff_text = _resolve_changes(root, args)
    return prepare_disprover_prompt(_read_json(args.candidates_file, []), diff_text, memories_text=_load_memories_text(root))
def _handle_run_prover(root: Path, args: argparse.Namespace, di: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine.prover_sandbox import execute_repro_test_in_sandbox, summarize_prover_results
    run_fn = (di or {}).get("run_fn")
    is_json = str(args.repro_file or "").lower().endswith(".json")
    raw = _read_json(args.repro_file, None) if is_json else None
    if is_json:
        if isinstance(raw, list):
            tests = raw
        elif isinstance(raw, dict) and (isinstance(raw.get("results"), list) or "code" in raw):
            tests = raw["results"] if isinstance(raw.get("results"), list) else [raw]
        elif isinstance(raw, dict):
            raise ValueError("repro JSON dict must contain 'code' or list 'results'")
        else:
            tests = []
    else:
        tests = [{"id": "repro_0", "code": _read_text(args.repro_file)}] if args.repro_file else []
    results = []
    for entry in tests:
        res = execute_repro_test_in_sandbox(root, entry.get("code", "") if isinstance(entry, dict) else str(entry), timeout_sec=15.0, run_fn=run_fn)
        if isinstance(res, dict) and isinstance(entry, dict) and "id" in entry:
            res.setdefault("id", entry["id"])
        results.append(res)
    return {"results": results, "summary": summarize_prover_results(results)}
def _to_prover_map(prover_raw: Any) -> Dict[str, Any]:
    items = prover_raw["results"] if isinstance(prover_raw, dict) and "results" in prover_raw else prover_raw
    if isinstance(items, list):
        return {str(k): it for it in items if isinstance(it, dict) and (k := it.get("id") or it.get("finding_id"))}
    return items if isinstance(items, dict) else {}
def _resolve_final_verdict(combined: Sequence[Any], sarif_res: Dict[str, Any]) -> str:
    sevs = [str(f.get("severity", "")).upper() for f in combined if isinstance(f, dict)]
    if any(s in ("CRITICAL", "HIGH", "P0", "P1") for s in sevs) or int(sarif_res.get("critical_count", 0) or 0) > 0 or int(sarif_res.get("high_count", 0) or 0) > 0:
        return "FAIL"
    is_unverified = bool(sarif_res.get("truncated")) or (bool(sarif_res) and (not sarif_res.get("executed_tools") or float(sarif_res.get("sarif_verified_density", 0.0) or 0.0) < 0.80))
    if is_unverified:
        return "UNVERIFIED"
    if any(s in ("MEDIUM", "P2") for s in sevs):
        return "PASS_WITH_WARNINGS"
    return "PASS"
def _sarif_to_candidates(raw_findings: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for f in raw_findings:
        if not isinstance(f, dict):
            continue
        raw_sev = str(f.get("severity", "MEDIUM")).upper()
        rid = str(f.get("rule_id") or "")
        fl, ln = str(f.get("file") or ""), f.get("line")
        cid = str(f.get("id") or (f"{rid}@{fl}:{ln}" if (rid and fl) else rid))
        out.append({**f, "id": cid, "severity": _SARIF_SEV_TO_P.get(raw_sev, raw_sev), "title": str(f.get("title") or f.get("message") or ""), "confidence": f.get("confidence", 100), "origin": _DET_ORIGIN})
    return out
def _extract_sarif_loc(res: Dict[str, Any]) -> Tuple[str, int]:
    locs = res.get("locations") if isinstance(res.get("locations"), list) else []
    phys = (locs[0].get("physicalLocation") or {}) if (locs and isinstance(locs[0], dict)) else {}
    return str((phys.get("artifactLocation") or {}).get("uri") or ""), int((phys.get("region") or {}).get("startLine") or 0)
def _sarif_res_to_finding(res: Dict[str, Any]) -> Dict[str, Any]:
    props = res.get("properties") if isinstance(res.get("properties"), dict) else {}
    uri, ln = _extract_sarif_loc(res)
    sev = str(props.get("nkSeverity") or _SARIF_LVL_TO_SEV.get(str(res.get("level") or "").lower(), "MEDIUM")).upper()
    return {"tool": str(props.get("sourceTool") or "reused_sarif"), "rule_id": str(res.get("ruleId") or "SARIF"), "file": uri, "line": ln, "severity": sev, "message": str((res.get("message") or {}).get("text") or ""), "origin": _DET_ORIGIN}
def _clean_tool_list(val: Any) -> List[str]:
    return [t.strip() for t in val if isinstance(t, str) and t.strip()] if isinstance(val, list) else []
def _safe_density(raw_d: Any, exec_t: Sequence[str], unv_t: Sequence[str]) -> float:
    denom = len(exec_t) + len(unv_t)
    if not exec_t:
        return 0.0
    if not unv_t and isinstance(raw_d, (int, float)) and not isinstance(raw_d, bool) and math.isfinite(float(raw_d)) and 0.0 <= float(raw_d) <= 1.0:
        return float(raw_d)
    return round(len(exec_t) / denom, 4) if denom > 0 else 0.0
def _reconcile_tool_lists(exec_t: Sequence[str], unv_t: Sequence[str], tool_statuses: Any) -> Tuple[List[str], List[str], bool]:
    ts = {str(k).strip(): str(v).strip().upper() for k, v in tool_statuses.items() if str(k).strip()} if isinstance(tool_statuses, dict) else {}
    if not ts: return sorted(set(exec_t)), sorted(set(unv_t)), False
    merged_unv = sorted(set(unv_t) | {k for k, v in ts.items() if v not in ("PASS", "FAIL", "SKIPPED")})
    return sorted({k for k, v in ts.items() if v in ("PASS", "FAIL")} - set(merged_unv)), merged_unv, True
def _sarif_doc_to_audit(doc: Dict[str, Any]) -> Dict[str, Any]:
    runs = [r for r in (doc.get("runs") or ()) if isinstance(r, dict)]
    if not runs: return {"executed_tools": [], "tool_statuses": {}, "unverified_tools": [], "sarif_verified_density": 0.0, "truncated": False, "findings": []}
    findings = [_sarif_res_to_finding(res) for run in runs for res in (run.get("results") or ()) if isinstance(res, dict)]
    props = runs[0].get("properties") if isinstance(runs[0].get("properties"), dict) else {}
    st_map = {str(k): str(v) for k, v in (props.get("tool_statuses") or {}).items()} if isinstance(props.get("tool_statuses"), dict) else {}
    has_et = isinstance(props.get("executed_tools"), list)
    base_et = _clean_tool_list(props["executed_tools"]) if has_et else []
    exec_t, unv_t, had_ts = _reconcile_tool_lists(base_et, _clean_tool_list(props.get("unverified_tools")), st_map)
    return {"executed_tools": exec_t, "tool_statuses": st_map, "unverified_tools": unv_t, "sarif_verified_density": _safe_density(None if (had_ts or not has_et) else props.get("sarif_verified_density"), exec_t, unv_t), "truncated": bool(props.get("truncated", False)), "findings": findings}
def _stamp_det_origin(audit: Dict[str, Any]) -> Dict[str, Any]:
    raw_f = audit.get("findings") if isinstance(audit.get("findings"), list) else []
    exec_t, unv_t, had_ts = _reconcile_tool_lists(_clean_tool_list(audit.get("executed_tools")), _clean_tool_list(audit.get("unverified_tools")), audit.get("tool_statuses"))
    out = {**audit, "findings": [{**f, "origin": _DET_ORIGIN} for f in raw_f if isinstance(f, dict)]}
    if exec_t or unv_t or "sarif_verified_density" in audit or had_ts:
        out["sarif_verified_density"] = _safe_density(None if had_ts else audit.get("sarif_verified_density"), exec_t, unv_t)
        if "executed_tools" in audit or had_ts:
            out["executed_tools"] = exec_t
        if "unverified_tools" in audit or had_ts:
            out["unverified_tools"] = unv_t
    return out
def _parse_reused_payload(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    if not isinstance(data, dict):
        raise ValueError(f"reuse-deterministic JSON non valido: {path}")
    if isinstance(data.get("sarif_audit"), dict):
        out = _stamp_det_origin(data["sarif_audit"])
        if isinstance(data.get("dynamic_probes"), dict):
            out["dynamic_probes"] = dict(data["dynamic_probes"])
        return out
    if isinstance(data.get("runs"), list):
        return _sarif_doc_to_audit(data)
    if isinstance(data.get("findings"), list):
        return _stamp_det_origin(data)
    raise ValueError(f"reuse-deterministic schema non riconosciuto: {path}")
def _is_safe_reused_file(path: Path, is_reparse_fn: Any) -> bool:
    return path.is_file() and not any(is_reparse_fn(a) for a in (path, *path.parents))
def _load_reused_deterministic(raw_arg: Optional[str], root: Path, audit_root: Path, args: argparse.Namespace) -> Optional[Dict[str, Any]]:
    _ = root
    if raw_arg is None:
        return None
    from _internal.nk_common.io import is_reparse_entry
    if raw_arg == "__AUTO__":
        aid = str(args.audit_id or "nk_verify_audit")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", aid) or ".." in aid: raise ValueError(f"audit_id non valido: {aid!r}")
        cands = [Path(args.out_dir) / "deterministic.json"] if args.out_dir else []
        cands.append(audit_root / "nk_tracking" / "reports_and_briefs" / "audits" / aid / "audit_sarif.json")
        hit = next((p for p in cands if _is_safe_reused_file(p, is_reparse_entry)), None)
        return _parse_reused_payload(hit) if hit is not None else None
    rp = Path(raw_arg)
    if not _is_safe_reused_file(rp, is_reparse_entry):
        raise ValueError(f"reuse-deterministic file assente o reparse: {rp}")
    return _parse_reused_payload(rp)
def _resolve_finalize_sarif(root: Path, audit_root: Path, files: Sequence[str], args: argparse.Namespace, kw: Dict[str, Any], audit_fn: Any) -> Dict[str, Any]:
    reused = _load_reused_deterministic(getattr(args, "reuse_deterministic", None), root, audit_root, args)
    return reused if reused is not None else audit_fn(root, files=(files if (args.files is not None or args.base_ref) else None), **kw)
def _handle_finalize(root: Path, args: argparse.Namespace, di: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine import CONFIDENCE_THRESHOLD
    from _internal.nk_verify_engine.blast_radius import compute_blast_radius
    from _internal.nk_verify_engine.handoff_contract import write_audit_bundle
    from _internal.nk_verify_engine.lens_panel import filter_and_score_findings
    from _internal.nk_verify_engine.prover_sandbox import summarize_prover_results
    from _internal.nk_verify_engine.sarif_normalizer import build_sarif_document, deduplicate_findings, run_deterministic_sarif_audit
    kw = {k: v for k, v in (di or {}).items() if k in ("run_sub_fn", "which_fn") and v is not None}
    audit_root = Path(args.audit_root) if getattr(args, "audit_root", None) else root
    files, diff_text = _resolve_changes(root, args)
    sarif_res = _resolve_finalize_sarif(root, audit_root, files, args, kw, run_deterministic_sarif_audit)
    prover_map = _to_prover_map(_read_json(args.repro_file, {}))
    user_cands = _read_json(args.candidates_file, [])
    all_cands = [*_sarif_to_candidates(sarif_res.get("findings", [])), *(user_cands if isinstance(user_cands, list) else [])]
    filtered = filter_and_score_findings(all_cands, _read_json(args.verdicts_file, []), prover_results=prover_map, memories_text=_load_memories_text(root), confidence_threshold=CONFIDENCE_THRESHOLD)
    f_dict = filtered if isinstance(filtered, dict) else {}
    combined = deduplicate_findings(list(f_dict.get("verified_findings", [])))
    blast = compute_blast_radius(root, files) if files else None
    cached_probes = sarif_res.get("dynamic_probes") if isinstance(sarif_res.get("dynamic_probes"), dict) else None
    probes = cached_probes if cached_probes is not None else _run_probes_for_cli(root, args, files, diff_text, with_pbt=False)
    metrics: Dict[str, Any] = {
        "diff_coverage_pct": probes.get("diff_coverage_pct") if probes else None, "diff_mutation_kill_rate": probes.get("diff_mutation_kill_rate") if probes else None,
        "blast_radius_risk": blast.get("risk_level") if blast else None, "sarif_verified_density": sarif_res.get("sarif_verified_density", 0.0),
        "deterministic_score_10": sarif_res.get("deterministic_score_10", 0.0), "executable_proof_rate": summarize_prover_results(list(prover_map.values()))["executable_proof_rate"] if prover_map else None,
        "disprover_fp_rejection_rate": f_dict.get("disprover_fp_rejection_rate", 0.0), "calibration_f2_score": None, "audit_score_10": f_dict.get("audit_score_10", 10.0), "findings_count": len(combined),
        "executed_tools": list(sarif_res.get("executed_tools") or []), "tool_statuses": dict(sarif_res.get("tool_statuses") or {}),
    }
    if args.manifest:
        from _internal.nk_verify_engine.calibration import run_calibration_suite
        metrics["calibration_f2_score"] = run_calibration_suite(Path(args.manifest), project_root=root, **kw).get("calibration_f2_score")
    verdict = _resolve_final_verdict(combined, sarif_res)
    return write_audit_bundle(audit_root, audit_id=args.audit_id or "nk_verify_audit", sarif_doc=build_sarif_document(combined), metrics=metrics, verdict=verdict, findings=combined)
def _handle_calibrate(root: Path, args: argparse.Namespace, di: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine.calibration import run_calibration_suite
    if not args.manifest:
        raise ValueError("--manifest is required for --calibrate")
    kw = {k: v for k, v in (di or {}).items() if k in ("run_sub_fn", "which_fn") and v is not None}
    return run_calibration_suite(Path(args.manifest), project_root=root, **kw)
def _build_parser() -> argparse.ArgumentParser:
    _ensure_boot()
    from _internal.nk_verify_engine import SUPPORTED_PROFILES
    parser = argparse.ArgumentParser(description="NK-Verify / TAS v7 deterministic engine (DOM-04)")
    mode = parser.add_mutually_exclusive_group()
    for flag in ("--doctor", "--prepare-capsule", "--run-deterministic", "--prepare-lenses", "--prepare-disprover", "--run-prover", "--finalize", "--calibrate"):
        mode.add_argument(flag, action="store_true")
    parser.add_argument("--profile", choices=SUPPORTED_PROFILES, default="standard")
    for name in ("--root", "--audit-root", "--diff-file", "--base-ref", "--requirements", "--candidates-file", "--verdicts-file", "--repro-file", "--manifest", "--audit-id", "--out-dir", "--coverage-file"):
        parser.add_argument(name, default="." if name == "--root" else None)
    parser.add_argument("--reuse-deterministic", nargs="?", const="__AUTO__", default=None)
    parser.add_argument("--files", nargs="*", default=None)
    parser.add_argument("--test-targets", nargs="*", default=None)
    for flag in ("--with-mutation", "--with-pbt", "--json"):
        parser.add_argument(flag, action="store_true")
    return parser
def _exit_code_for_mode(attr: str, payload: Any) -> int:
    if not isinstance(payload, dict):
        return 0
    if attr == "finalize":
        handoff = payload.get("handoff")
        return 1 if (isinstance(handoff, dict) and str(handoff.get("verdict", "")).upper() in ("FAIL", "UNVERIFIED")) else 0
    if attr == "run_deterministic":
        sarif = payload.get("sarif_audit")
        if not isinstance(sarif, dict):
            return 0
        return 1 if (int(sarif.get("critical_count", 0) or 0) > 0 or int(sarif.get("high_count", 0) or 0) > 0 or bool(sarif.get("truncated")) or sarif.get("scope_coverage") == "UNVERIFIED" or (bool(sarif) and not sarif.get("executed_tools"))) else 0
    if attr == "calibrate":
        metrics = payload.get("metrics")
        return 0 if (isinstance(metrics, dict) and bool(metrics.get("passed_gate", False))) else 1
    return 0
def main(argv: Optional[Sequence[str]] = None, *, which_fn: Any = None, run_sub_fn: Any = None, run_fn: Any = None) -> int:
    args = _build_parser().parse_args(argv)
    root, di = Path(args.root).resolve(), {"which_fn": which_fn, "run_sub_fn": run_sub_fn, "run_fn": run_fn}
    handlers = (
        ("doctor", lambda a: _handle_doctor(a, di), "doctor.json"),
        ("prepare_capsule", lambda a: _handle_prepare_capsule(root, a, di), "capsule.json"),
        ("run_deterministic", lambda a: _handle_deterministic(root, a, di), "deterministic.json"),
        ("prepare_lenses", lambda a: _handle_prepare_lenses(root, a), "lenses.json"),
        ("prepare_disprover", lambda a: _handle_prepare_disprover(root, a), "disprover.json"),
        ("run_prover", lambda a: _handle_run_prover(root, a, di), "prover.json"),
        ("finalize", lambda a: _handle_finalize(root, a, di), "finalize.json"),
        ("calibrate", lambda a: _handle_calibrate(root, a, di), "calibrate.json"),
    )
    for attr, fn, fname in handlers:
        if getattr(args, attr):
            payload = fn(args)
            _emit(payload, args, fname)
            return _exit_code_for_mode(attr, payload)
    _emit(_handle_doctor(args, di), args, "doctor.json")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
