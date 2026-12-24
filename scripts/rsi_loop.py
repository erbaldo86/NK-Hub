#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CLI deterministica RSI Loop, Check-Gate, Prepare/Aggregate Blind Panel e Telemetria SHA-256.
Modulo: scripts/rsi_loop.py (DOM-04, <= 450 LOC).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

__nk_domain__: str = "DOM-04"
__nk_role__: str = "engine"
__nk_facade__: str = "rsi_loop"

_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = (
    os.path.join(_GD, "scripts")
    if os.path.basename(_PD) == ".staging"
    else (
        os.path.join(os.path.dirname(os.path.dirname(_GD)), "scripts")
        if os.path.basename(_GD) == "lanes" and os.path.basename(os.path.dirname(_GD)) == ".staging"
        else _SD
    )
)
if _PROD_SD not in sys.path and os.path.isdir(_PROD_SD):
    sys.path.insert(0, _PROD_SD)

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg=None)

from _internal.nk_common import resolve_facade_workspace_root  # noqa: E402
from _internal.nk_common.paths import reconfigure_streams, resolve_staging_dir  # noqa: E402


def _collect_static_ast_issues(root: Path, lane_id: Optional[str]) -> Tuple[int, List[Dict[str, Any]]]:
    from _internal.ast_guard_validator import check_duplicate_defs, check_indent_golfing, check_script_max_loc
    from _internal.ast_guard_validator.validator import ASTGuardValidator

    targets: List[Path] = []
    skip_dirs = {"__pycache__", ".staging", ".pytest_cache"}
    if lane_id:
        stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
        if stg_dir.is_dir():
            targets.extend(sorted(p for p in stg_dir.rglob("*.py") if "__pycache__" not in p.parts))
    else:
        for base in (root / "scripts", root / ".agents" / "workflows"):
            if base.is_dir():
                targets.extend(sorted(p for p in base.rglob("*.py") if not any(sd in p.parts for sd in skip_dirs)))
    issues: List[Dict[str, Any]] = []
    for pyf in targets:
        try:
            code = pyf.read_text(encoding="utf-8-sig")
            rel = pyf.relative_to(root).as_posix()
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        viols = list(check_script_max_loc(code, rel))
        viols.extend(check_indent_golfing(code, rel))
        viols.extend(check_duplicate_defs(code, rel))
        for v in viols:
            if v.severity in ("HIGH", "MEDIUM", "CRITICAL"):
                issues.append({"rule_id": v.rule_id, "file_path": v.file_path, "line_number": v.line_number, "severity": v.severity, "message": v.message})
        for sv in ASTGuardValidator.check_sast_constructs(code, target_file=rel):
            if sv.severity in ("HIGH", "MEDIUM", "CRITICAL"):
                issues.append({"rule_id": sv.violation_type.value, "file_path": rel, "line_number": sv.line_number, "severity": sv.severity, "message": sv.message})
    return len(targets), issues


def _check_locks_component(root: Path, *, strict: bool = False) -> Tuple[bool, List[str]]:
    from _internal.nk_common import oracle_lock as ol

    lock_specs = (
        ("oracle_lock.json", root / "tests", False),
        ("governance_lock.json", root / "scripts", True),
        ("oracle_lock_holdout.json", root / "nk_tracking" / "oracle_holdout", False),
    )
    present = [(root / "nk_tracking" / nm, tgt, req_hm) for nm, tgt, req_hm in lock_specs if (root / "nk_tracking" / nm).is_file()]
    if not present:
        return False, []
    errs: List[str] = []
    if strict and len(present) < len(lock_specs):
        missing = [nm for nm, _t, _h in lock_specs if not (root / "nk_tracking" / nm).is_file()]
        errs.extend(f"lock_missing:{m}" for m in missing)
    for lp, tgt, req_hm in present:
        try:
            res = ol.verify_oracle_lock_manifest(lp, tgt, require_hmac=req_hm)
            if not res.get("passed", False):
                errs.extend(res.get("mismatches", []) or [f"{lp.name}: lock mismatch"])
        except Exception as exc:
            errs.append(f"{lp.name}: {exc}")
    return True, errs


def _check_ecosystem_registry(root: Path) -> Tuple[bool, Dict[str, Any]]:
    handoff = root / "scripts" / "nk_session_handoff.py"
    if not handoff.is_file():
        return False, {"error": "nk_session_handoff.py_missing"}
    try:
        proc = subprocess.run([sys.executable, "-B", "-u", str(handoff), "--verify-registry"], cwd=str(root), capture_output=True, text=True, timeout=30)
        data = json.loads((proc.stdout or "{}").strip()) if (proc.stdout or "").strip().startswith("{") else {}
        ok = proc.returncode == 0 and bool(data.get("passed", False))
        return ok, {"status": data.get("status"), "issues": data.get("issues", []), "rc": proc.returncode}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return False, {"error": str(exc)}


def run_check_gate(
    root: Path, *, lane_id: Optional[str] = None, strict: bool = False,
    allow_empty_measured: bool = False, components_override: Optional[Sequence[str]] = None,
    with_ecosystem: bool = False,
) -> Dict[str, Any]:
    """Valuta i gate statici G_hard con elenco componenti misurati (fail-closed se vuoto)."""
    import adr_engine

    measured: List[str] = []
    unmeasured: List[str] = []
    failed: List[str] = []
    details: Dict[str, Any] = {}

    if components_override is not None:
        measured = list(components_override)
    else:
        if strict and (not (root / "DECISIONS.md").is_file() or not (root / "scripts").is_dir()):
            measured.append("workspace_root")
            failed.append("workspace_root")
            details["workspace_root"] = {"error": f"invalid_workspace_root: {root}"}
        overlay_ctx = None
        if lane_id:
            stg_dir, clean_lane = resolve_staging_dir(root, lane_id=lane_id)
            if clean_lane:
                overlay_ctx = (root, stg_dir, ())
        adr_viols = adr_engine.evaluate_adr_invariants(root, overlay_ctx=overlay_ctx)
        measured.append("adr_invariants")
        details["adr_invariants"] = {"violations": len(adr_viols), "items": adr_viols[:10]}
        if adr_viols:
            failed.append("adr_invariants")

        py_cnt, ast_issues = _collect_static_ast_issues(root, lane_id)
        if py_cnt > 0:
            measured.append("ast_guard")
            details["ast_guard"] = {"files_checked": py_cnt, "violations": len(ast_issues), "items": ast_issues[:10]}
            if ast_issues:
                failed.append("ast_guard")
        elif strict:
            unmeasured.append("ast_guard")

        locks_present, lock_errs = _check_locks_component(root, strict=strict)
        if locks_present:
            measured.append("oracle_governance_locks")
            details["oracle_governance_locks"] = {"errors": lock_errs[:10]}
            if lock_errs:
                failed.append("oracle_governance_locks")
        elif strict:
            unmeasured.append("oracle_governance_locks")

        if with_ecosystem:
            eco_ok, eco_det = _check_ecosystem_registry(root)
            measured.append("ecosystem_registry")
            details["ecosystem_registry"] = eco_det
            if not eco_ok:
                failed.append("ecosystem_registry")

    if not measured and not allow_empty_measured:
        failed.append("empty_measured_components")
    g_hard = 1 if (measured and not unmeasured and not failed) else 0
    penalty = 20.0 * len(failed) + 15.0 * len(unmeasured)
    q_v2 = round(max(0.0, 100.0 - penalty), 2) if (measured and not unmeasured) else 0.0
    passed = g_hard == 1
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "g_hard": g_hard,
        "q_v2": q_v2,
        "measured_components": measured,
        "unmeasured_components": unmeasured,
        "failed_components": failed,
        "details": details,
    }


_PYTEST_PASSED_LINE_RE = re.compile(r"^\s*([^\s]+::[^\s]+)\s+PASSED\b", re.MULTILINE)
_PYTEST_FAILED_LINE_RE = re.compile(r"^\s*FAILED\s+([^\s]+::[^\s]+)\b", re.MULTILINE)


def _parse_junit_nodeids(xml_path: Path) -> Tuple[List[str], List[str]]:
    import xml.etree.ElementTree as ET
    passed, failed = [], []
    if not xml_path.is_file():
        return passed, failed
    try:
        root_el = ET.parse(xml_path).getroot()
        for tc in root_el.iter("testcase"):
            cls, nm = tc.get("classname", ""), tc.get("name", "")
            nid = f"{cls.replace('.', '/')}::{nm}" if cls else nm
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed.append(nid)
            elif tc.find("skipped") is None:
                passed.append(nid)
    except ET.ParseError:
        pass
    return passed, failed


def _run_pytest_step(root: Path, targets: Sequence[str], timeout_s: float) -> Tuple[bool, str, List[str], List[str]]:
    if not targets:
        return True, "", [], []
    import tempfile
    fd, tmp_xml_str = tempfile.mkstemp(prefix="nk_rsi_junit_", suffix=".xml")
    os.close(fd)
    tmp_xml = Path(tmp_xml_str)
    cmd = [sys.executable, "-B", "-u", "-m", "pytest", *targets, "-q", "--tb=short", f"--junitxml={tmp_xml}"]
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=max(5.0, min(timeout_s, 180.0)))
        out = f"{proc.stdout}\n{proc.stderr}".strip()
        xml_passed, xml_failed = _parse_junit_nodeids(tmp_xml)
    except subprocess.TimeoutExpired:
        return False, "pytest_timeout", list(targets), []
    finally:
        try:
            tmp_xml.unlink(missing_ok=True)
        except OSError:
            pass
    passed_names = xml_passed or _PYTEST_PASSED_LINE_RE.findall(out)
    if proc.returncode == 0:
        return True, "", [], passed_names
    fail_nodeids = xml_failed or _PYTEST_FAILED_LINE_RE.findall(out) or list(targets)
    fail_lines = [ln.strip() for ln in out.splitlines() if ln.lstrip().startswith(("FAILED ", "ERROR ", "E   "))]
    raw_sig = "\n".join(fail_lines[:12]) if fail_lines else "\n".join(out.splitlines()[-12:])
    norm_sig = re.sub(r"\bin\s+\d+(?:\.\d+)?s\b", "in <T>s", raw_sig)
    return False, (norm_sig or f"pytest_rc_{proc.returncode}"), fail_nodeids, passed_names


def _import_sbfl_runtime() -> Tuple[Any, Any, Any]:
    try:
        from platform_runner import safe_subprocess_run
    except ImportError:
        from scripts.platform_runner import safe_subprocess_run
    from _internal.sbfl_pytest_bridge import PytestRunSummary
    from _internal.sbfl_pytest_bridge.bridge_core import SBFLPytestBridge

    return safe_subprocess_run, SBFLPytestBridge, PytestRunSummary


def _normalize_sbfl_nodeid(root: Path, raw_id: str) -> str:
    clean = str(raw_id or "").strip()
    if "::" not in clean:
        return clean
    head, tail = clean.split("::", 1)
    if head.endswith(".py"):
        return clean
    parts = [p for p in head.replace("\\", "/").split("/") if p]
    for idx in range(len(parts), 0, -1):
        mod_rel = "/".join(parts[:idx]) + ".py"
        if (root / mod_rel).is_file():
            cls_segs = "::".join([*parts[idx:], tail])
            return f"{mod_rel}::{cls_segs}"
    return clean


def _build_sbfl_run_summary(
    targets: Sequence[str], passed_names: Sequence[str], summary_cls: Any,
    *, failed_names: Sequence[str] = (), root: Optional[Path] = None,
) -> Any:
    norm = (lambda s: _normalize_sbfl_nodeid(root, s)) if root is not None else (lambda s: str(s or "").strip())
    passed_list = list(dict.fromkeys(norm(n) for n in passed_names if str(n or "").strip()))
    passed_set = set(passed_list)
    fail_src = failed_names if failed_names else targets
    failed_list = list(dict.fromkeys(nid for t in fail_src if str(t or "").strip() and (nid := norm(t)) not in passed_set))
    return summary_cls(
        total_tests=len(passed_list) + len(failed_list),
        passed_count=len(passed_list),
        failed_count=len(failed_list),
        error_count=0,
        exit_code=1,
        duration_sec=0.0,
        failed_test_names=failed_list,
        passed_test_names=passed_list,
    )


def _collect_sbfl_coverage_records(
    root: Path, targets: Sequence[str], lane_id: Optional[str], passed_names: Sequence[str],
    timeout_s: float, failed_names: Sequence[str] = (),
) -> List[Any]:
    if not targets:
        return []
    safe_subprocess_run, SBFLPytestBridge, PytestRunSummary = _import_sbfl_runtime()
    try:
        bridge = SBFLPytestBridge(cwd=root, lane_id=lane_id)
        summary = _build_sbfl_run_summary(targets, passed_names, PytestRunSummary, failed_names=failed_names, root=root)
        _counts, recs = bridge._collect_run_coverage(root, safe_subprocess_run, summary, None, min(30.0, timeout_s))
        return list(recs or ())
    except (OSError, RuntimeError, ValueError, TimeoutError):
        return []


def run_bounded_loop(
    root: Path, *, max_iters: int = 4, budget_s: float = 300.0, budget_tokens: int = 80_000,
    target_files: Sequence[str] = (), pytest_targets: Sequence[str] = (), lane_id: Optional[str] = None,
    step_fn: Optional[Any] = None, max_retries: Optional[int] = None, strict: bool = False,
) -> Dict[str, Any]:
    """Esegue un loop deterministico limitato (2..4 iterazioni, plateau <0.01 x2, budget, rollback SHA-256)."""
    from _internal.healing_snapshot_rollback import HealingSnapshotManager, run_ochiai_heal_step

    eff_max = max(2, min(4, int(max_iters)))
    eff_retries = int(max_retries) if max_retries is not None else (min(2, max(1, eff_max - 2)) if eff_max >= 3 else 1)
    t0 = time.monotonic()
    mgr = HealingSnapshotManager(repo_root=root, lane_id=lane_id) if target_files else None
    snap_paths = [Path(f) if Path(f).is_absolute() else (root / f) for f in target_files]
    snap_id = mgr.create_snapshot(snap_paths) if (mgr is not None and snap_paths) else None

    history: List[Dict[str, Any]] = []
    attempt_counts: Dict[str, int] = {}
    prev_q: Optional[float] = None
    plateau_hits = 0
    tokens_used = 0
    stop_reason = "MAX_ITERS"
    converged = False
    last_heal: Optional[Dict[str, Any]] = None
    rolled_back = False

    try:
        for it in range(1, eff_max + 1):
            elapsed = time.monotonic() - t0
            if elapsed >= budget_s or tokens_used >= budget_tokens:
                stop_reason = "BUDGET_EXHAUSTED"
                break
            if step_fn is not None:
                step_res = step_fn(it)
                tokens_used += int(step_res.get("tokens_used", 0)) if isinstance(step_res, dict) else 0
            gate = run_check_gate(root, lane_id=lane_id, strict=strict)
            rem_s = max(5.0, budget_s - (time.monotonic() - t0))
            py_ok, err_sig, fails, passed_names = _run_pytest_step(root, pytest_targets, rem_s)
            if not py_ok:
                cov_recs = _collect_sbfl_coverage_records(root, pytest_targets, lane_id, passed_names, min(30.0, rem_s), failed_names=fails)
                last_heal = run_ochiai_heal_step(
                    root, fails, cov_recs, error_signature=err_sig, attempt_counts=attempt_counts,
                    max_retries=eff_retries, snapshot_mgr=mgr, snapshot_id=snap_id,
                )
                if last_heal.get("rolled_back"):
                    rolled_back = True
                gate["q_v2"] = max(0.0, round(float(gate["q_v2"]) - 25.0, 2))
                gate["passed"] = False
                gate["g_hard"] = 0
            q_cur = float(gate["q_v2"])
            history.append({"iteration": it, "g_hard": gate["g_hard"], "q_v2": q_cur, "passed": gate["passed"], "pytest_ok": py_ok})
            if gate["passed"] and py_ok:
                converged = True
                stop_reason = "CONVERGED"
                break
            if last_heal is not None and last_heal.get("halted"):
                stop_reason = "CIRCUIT_OPEN"
                break
            if prev_q is not None and abs(q_cur - prev_q) < 0.01:
                plateau_hits += 1
                if plateau_hits >= 2:
                    stop_reason = "PLATEAU"
                    break
            else:
                plateau_hits = 0
            prev_q = q_cur
    finally:
        if not converged and not rolled_back and mgr is not None and snap_id is not None:
            rb = mgr.rollback(snap_id)
            rolled_back = bool(rb) and all(rb.values())
        if mgr is not None and snap_id is not None:
            mgr.cleanup(snap_id)

    return {
        "passed": converged,
        "status": "CONVERGED" if converged else stop_reason,
        "stop_reason": stop_reason,
        "iterations": len(history),
        "tokens_used": tokens_used,
        "elapsed_s": round(time.monotonic() - t0, 3),
        "snapshot_id": snap_id,
        "rolled_back": rolled_back,
        "heal": last_heal,
        "history": history,
    }


def run_prepare_panel(
    root: Path, *, lane_id: Optional[str] = None, spec_summary: str = "Verify Wave/Task diff.",
    base_ref: Optional[str] = None, staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Prepara snapshot diff sanificato e prompt k=2 per BlindVerifierPanel nativo (.agents/workflows/rsi.md)."""
    from _internal.rsi_convergence_engine.blind_verifier_panel import run_blind_panel_prepare_cli

    prep = run_blind_panel_prepare_cli(
        spec_summary=spec_summary, reviewers=2, min_quorum=2, workspace_root=root, lane_id=lane_id,
        staging_manifest_sha256=staging_manifest_sha256, auto_diff=True, git_base_ref=base_ref,
    )
    reviewers = [{"slot": p["reviewer_slot"], "agent": "NK-RSI-Auditor", "prompt": p["prompt"]} for p in prep["prompts"]]
    return {
        "passed": True,
        "status": "READY_FOR_PANEL",
        "quorum_required": 2,
        "agent_type": "NK-RSI-Auditor",
        "read_only": True,
        "diff_sha256": prep["diff_sha256"],
        "diff_bytes": prep["diff_bytes"],
        "diff_truncated": prep["diff_truncated"],
        "diff_source": prep["diff_source"],
        "changed_files": prep["changed_files"],
        "staging_manifest_sha256": prep["staging_manifest_sha256"],
        "reviewers": reviewers,
    }


def run_aggregate_panel(
    root: Path, receipt_paths: Sequence[str], *, require_hmac: bool = False,
    expected_staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Valida e aggrega le ricevute JSON del BlindVerifierPanel (fail-closed sotto quorum k=2)."""
    from _internal.rsi_convergence_engine.blind_verifier_panel import aggregate_panel_verdicts
    from _internal.rsi_convergence_engine.profiles import verify_external_report_hmac

    verdicts: List[Dict[str, Any]] = []
    hmac_errors: List[str] = []
    seen_paths: set[str] = set()
    seen_slots: set[Any] = set()
    seen_ids: set[str] = set()
    exp_sha = str(expected_staging_manifest_sha256 or "").strip().lower()
    seen_shas: set[str] = set()
    missing_sha_cnt = 0
    for rp in receipt_paths:
        p = Path(rp).resolve()
        pk = os.path.normcase(str(p))
        if pk in seen_paths:
            hmac_errors.append(f"{p.name}: ricevuta duplicata nel panel")
            continue
        seen_paths.add(pk)
        try:
            payload = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            hmac_errors.append(f"{p.name}: JSON non valido ({exc})")
            continue
        if not isinstance(payload, dict):
            hmac_errors.append(f"{p.name}: payload JSON non dict")
            continue
        if "reviewer_slot" in payload:
            slot = payload.get("reviewer_slot")
            if slot in seen_slots:
                hmac_errors.append(f"{p.name}: reviewer_slot duplicato ({slot!r})")
            seen_slots.add(slot)
        if rid := str(payload.get("reviewer_id") or "").strip():
            if rid in seen_ids:
                hmac_errors.append(f"{p.name}: reviewer_id duplicato ({rid!r})")
            seen_ids.add(rid)
        if rsha := str(payload.get("staging_manifest_sha256") or "").strip().lower():
            seen_shas.add(rsha)
        else:
            missing_sha_cnt += 1
        if (err := verify_external_report_hmac("blind_panel", payload, root, from_file=True, require_hmac=require_hmac)) is not None:
            hmac_errors.append(f"{p.name}: {err}")
        verdicts.append(payload)
    if exp_sha and (not seen_shas or seen_shas != {exp_sha} or missing_sha_cnt > 0):
        hmac_errors.append(f"staging_manifest_sha256 mismatch (atteso {exp_sha}, trovati {sorted(seen_shas)}, assenti={missing_sha_cnt})")
    elif seen_shas and missing_sha_cnt > 0:
        hmac_errors.append(f"staging_manifest_sha256 assente in {missing_sha_cnt} ricevute")
    elif len(seen_shas) > 1:
        hmac_errors.append(f"staging_manifest_sha256 incoerente tra ricevute: {sorted(seen_shas)}")
    agg = aggregate_panel_verdicts(verdicts, min_quorum=2)
    passed = agg["panel_verdict"] == "PASS" and not hmac_errors
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "hmac_errors": hmac_errors,
        **agg,
    }


def run_record_telemetry(
    root: Path, *, verdict: str, q_v2: float = 100.0, g_hard: int = 1, summary: str = "",
    measured_components: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Registra in modo atomico un record firmato SHA-256 nella telemetria RSI."""
    from _internal.rsi_convergence_engine import RSIDefectVector, RSIIterationRecord
    from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine

    eng = RSIConvergenceEngine(workspace_root=root)
    defects = RSIDefectVector(measured_components=list(measured_components or ["rsi_loop"]))
    state_hash = hashlib.sha256(f"{root}:{verdict}:{summary}".encode("utf-8")).hexdigest()
    rec = RSIIterationRecord(
        session_id=f"RSI-{int(time.time())}",
        iteration=1,
        mode="mode_b",
        defects=defects,
        delta_k=0 if verdict == "PASS" else 1,
        fitness_q=float(q_v2),
        state_hash=state_hash,
        verdict=verdict,
        rolled_back=False,
        q_v2=float(q_v2),
        g_hard=int(g_hard),
        delta_hard=0 if int(g_hard) == 1 else 1,
        certification_tier="STATIC_PASS" if verdict == "PASS" else "REFINING",
    )
    signed = eng.append_telemetry_record(rec)
    return {"passed": verdict == "PASS", "status": "RECORDED", "verdict": verdict, "g_hard": int(g_hard), "q_v2": float(q_v2), "record_hash": signed.record_hash, "telemetry_path": str(eng.telemetry_path)}


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="NK Hub Deterministic RSI Loop CLI (DOM-04)")
    for flg in ("--check-gate", "--prepare-panel", "--aggregate-panel", "--record", "--strict", "--no-strict", "--with-ecosystem", "--require-hmac", "--json"):
        p.add_argument(flg, action="store_true")
    p.add_argument("--mode", choices=("gate", "loop"), default="gate")
    p.add_argument("--root", default=None)
    p.add_argument("--lane-id", default=None)
    p.add_argument("--max-iters", type=int, default=4)
    p.add_argument("--budget-s", type=float, default=300.0)
    p.add_argument("--budget-tokens", type=int, default=80_000)
    p.add_argument("--target-files", nargs="*", default=[])
    p.add_argument("--pytest-targets", nargs="*", default=[])
    p.add_argument("--spec-summary", default="Verify Wave/Task diff.")
    p.add_argument("--base-ref", default=None)
    p.add_argument("--staging-manifest-sha256", default=None)
    p.add_argument("--output", default=None)
    p.add_argument("--receipts", nargs="*", default=[])
    p.add_argument("--summary", default="")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    reconfigure_streams()
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    root = Path(args.root).resolve() if args.root else Path(resolve_facade_workspace_root(__file__)).resolve()
    strict_eff = not bool(args.no_strict)
    if not root.is_dir():
        out = {"passed": False, "error": f"root_not_directory: {root}"}
        print(json.dumps(out, indent=2 if args.json else None))
        return 2
    if args.prepare_panel:
        res = run_prepare_panel(
            root, lane_id=args.lane_id, spec_summary=args.spec_summary,
            base_ref=args.base_ref, staging_manifest_sha256=args.staging_manifest_sha256,
        )
        if args.output:
            Path(args.output).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    elif args.aggregate_panel:
        res = run_aggregate_panel(
            root, args.receipts, require_hmac=args.require_hmac,
            expected_staging_manifest_sha256=args.staging_manifest_sha256,
        )
    elif args.record:
        gate = run_check_gate(root, lane_id=args.lane_id, strict=strict_eff, with_ecosystem=args.with_ecosystem)
        res = run_record_telemetry(
            root, verdict=("PASS" if gate["passed"] else "FAIL"),
            q_v2=float(gate["q_v2"]), g_hard=int(gate["g_hard"]),
            summary=args.summary, measured_components=gate["measured_components"],
        )
    elif args.mode == "loop":
        res = run_bounded_loop(
            root, max_iters=args.max_iters, budget_s=args.budget_s, budget_tokens=args.budget_tokens,
            target_files=args.target_files, pytest_targets=args.pytest_targets, lane_id=args.lane_id, strict=strict_eff,
        )
    else:
        res = run_check_gate(root, lane_id=args.lane_id, strict=strict_eff, with_ecosystem=args.with_ecosystem)
    print(json.dumps(res, indent=2 if args.json else None, ensure_ascii=False))
    return 0 if res.get("passed", False) else 2


if __name__ == "__main__":
    raise SystemExit(main())
