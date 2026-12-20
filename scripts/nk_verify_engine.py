#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Facciata CLI unificata NK-Verify / TAS v7 (@domain_id: DOM-04)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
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


def _prepend_pkg(mod_name: str, stg_dir: str) -> None:
    if os.path.isdir(stg_dir) and mod_name in sys.modules:
        mod = sys.modules[mod_name]
        cur = list(getattr(mod, "__path__", ()))
        mod.__path__ = [stg_dir] + [p for p in cur if os.path.normcase(p) != os.path.normcase(stg_dir)]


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
        stg_int = os.path.join(_SCRIPT_DIR, "_internal")
        _prepend_pkg("_internal", stg_int)
        _prepend_pkg("_internal.nk_verify_engine", os.path.join(stg_int, "nk_verify_engine"))
        _prepend_pkg("_internal.ast_guard_validator", os.path.join(stg_int, "ast_guard_validator"))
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
        proc = subprocess.run(  # noqa: S603
            [git_bin, *git_args], cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15.0, shell=False, check=False,
        )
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


def _load_coverage_json(args: argparse.Namespace) -> Optional[Dict[str, Any]]:
    cov_path = getattr(args, "coverage_file", None)
    if not cov_path:
        return None
    raw = _read_json(cov_path, None)
    return raw if isinstance(raw, dict) else None


def _compact_sarif_summary(sarif_res: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("tool_statuses", "executed_tools", "unverified_tools", "sarif_verified_density", "deterministic_score_10", "critical_count", "high_count", "medium_count", "low_count")
    return {**{k: sarif_res.get(k, {} if k == "tool_statuses" else ([] if k.endswith("_tools") else 0)) for k in keys}, "truncated": bool(sarif_res.get("truncated", False)), "top_findings": list((sarif_res.get("findings") or [])[:20])}


def _emit(payload: Any, args: argparse.Namespace, filename: str) -> None:
    if args.out_dir:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / filename).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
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
    cov_json = _load_coverage_json(args)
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
    if any(s in ("CRITICAL", "HIGH", "P0", "P1") for s in sevs):
        return "FAIL"
    is_unverified = bool(sarif_res.get("truncated")) or (
        bool(sarif_res) and (not sarif_res.get("executed_tools") or float(sarif_res.get("sarif_verified_density", 0.0) or 0.0) < 0.80)
    )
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
        out.append({
            **f,
            "id": cid,
            "severity": _SARIF_SEV_TO_P.get(raw_sev, raw_sev),
            "title": str(f.get("title") or f.get("message") or ""),
            "confidence": f.get("confidence", 100),
        })
    return out


def _handle_finalize(root: Path, args: argparse.Namespace, di: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ensure_boot()
    from _internal.nk_verify_engine import CONFIDENCE_THRESHOLD
    from _internal.nk_verify_engine.blast_radius import compute_blast_radius
    from _internal.nk_verify_engine.handoff_contract import write_audit_bundle
    from _internal.nk_verify_engine.lens_panel import filter_and_score_findings
    from _internal.nk_verify_engine.prover_sandbox import summarize_prover_results
    from _internal.nk_verify_engine.sarif_normalizer import build_sarif_document, deduplicate_findings, run_deterministic_sarif_audit

    kw = {k: v for k, v in (di or {}).items() if k in ("run_sub_fn", "which_fn") and v is not None}
    files, diff_text = _resolve_changes(root, args)
    scope = files if (args.files is not None or args.base_ref) else None
    sarif_res = run_deterministic_sarif_audit(root, files=scope, **kw)
    prover_map = _to_prover_map(_read_json(args.repro_file, {}))
    user_cands = _read_json(args.candidates_file, [])
    all_cands = [*_sarif_to_candidates(sarif_res.get("findings", [])), *(user_cands if isinstance(user_cands, list) else [])]
    filtered = filter_and_score_findings(
        all_cands, _read_json(args.verdicts_file, []), prover_results=prover_map,
        memories_text=_load_memories_text(root), confidence_threshold=CONFIDENCE_THRESHOLD,
    )
    f_dict = filtered if isinstance(filtered, dict) else {}
    combined = deduplicate_findings(list(f_dict.get("verified_findings", [])))
    blast = compute_blast_radius(root, files) if files else None
    probes = _run_probes_for_cli(root, args, files, diff_text, with_pbt=False)
    metrics: Dict[str, Any] = {
        "diff_coverage_pct": probes.get("diff_coverage_pct") if probes else None,
        "diff_mutation_kill_rate": probes.get("diff_mutation_kill_rate") if probes else None,
        "blast_radius_risk": blast.get("risk_level") if blast else None,
        "sarif_verified_density": sarif_res.get("sarif_verified_density", 0.0),
        "deterministic_score_10": sarif_res.get("deterministic_score_10", 0.0),
        "executable_proof_rate": summarize_prover_results(list(prover_map.values()))["executable_proof_rate"] if prover_map else None,
        "disprover_fp_rejection_rate": f_dict.get("disprover_fp_rejection_rate", 0.0),
        "calibration_f2_score": None, "audit_score_10": f_dict.get("audit_score_10", 10.0), "findings_count": len(combined),
    }
    if args.manifest:
        from _internal.nk_verify_engine.calibration import run_calibration_suite

        metrics["calibration_f2_score"] = run_calibration_suite(Path(args.manifest), project_root=root, **kw).get("calibration_f2_score")
    verdict = _resolve_final_verdict(combined, sarif_res)
    return write_audit_bundle(root, audit_id=args.audit_id or "nk_verify_audit", sarif_doc=build_sarif_document(combined), metrics=metrics, verdict=verdict, findings=combined)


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
    for name in ("--root", "--diff-file", "--base-ref", "--requirements", "--candidates-file", "--verdicts-file", "--repro-file", "--manifest", "--audit-id", "--out-dir", "--coverage-file"):
        parser.add_argument(name, default="." if name == "--root" else None)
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


def main(
    argv: Optional[Sequence[str]] = None, *, which_fn: Any = None, run_sub_fn: Any = None, run_fn: Any = None,
) -> int:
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
