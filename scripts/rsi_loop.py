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

from _internal.nk_common.paths import reconfigure_streams, resolve_staging_dir  # noqa: E402


def _changed_repo_py_rels(root: Path) -> set[str]:
    try:
        proc = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True, timeout=5)
        if proc.returncode != 0:
            return set()
        return {ln[3:].strip().replace("\\", "/").split(" -> ")[-1] for ln in proc.stdout.splitlines() if ln.strip().endswith(".py")}
    except (OSError, subprocess.SubprocessError):
        return set()


def _collect_static_ast_issues(root: Path, lane_id: Optional[str]) -> Tuple[int, List[Dict[str, Any]]]:
    from _internal.ast_guard_validator import check_indent_golfing, check_script_max_loc

    targets: List[Path] = []
    if lane_id:
        stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
        if stg_dir.is_dir():
            targets.extend(sorted(stg_dir.rglob("*.py")))
    else:
        for base in (root / "scripts", root / ".agents" / "workflows"):
            if base.is_dir():
                targets.extend(sorted(base.glob("*.py")))
    dirty_py = _changed_repo_py_rels(root)
    issues: List[Dict[str, Any]] = []
    for pyf in targets:
        try:
            code = pyf.read_text(encoding="utf-8-sig")
            rel = pyf.relative_to(root).as_posix()
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        viols = list(check_script_max_loc(code, rel))
        if lane_id or rel.startswith(".agents/workflows/") or rel in dirty_py:
            viols.extend(check_indent_golfing(code, rel))
        for v in viols:
            if v.severity in ("HIGH", "MEDIUM", "CRITICAL"):
                issues.append({"rule_id": v.rule_id, "file_path": v.file_path, "line_number": v.line_number, "severity": v.severity, "message": v.message})
    return len(targets), issues


def _check_locks_component(root: Path) -> Tuple[bool, List[str]]:
    from _internal.nk_common import oracle_lock as ol

    lock_specs = (("oracle_lock.json", root / "tests"), ("governance_lock.json", root / "scripts"))
    present = [(root / "nk_tracking" / nm, tgt) for nm, tgt in lock_specs if (root / "nk_tracking" / nm).is_file()]
    if not present:
        return False, []
    errs: List[str] = []
    for lp, tgt in present:
        try:
            res = ol.verify_oracle_lock_manifest(lp, tgt, require_hmac=(lp.name == "governance_lock.json"))
            if not res.get("passed", False):
                errs.extend(res.get("mismatches", []) or [f"{lp.name}: lock mismatch"])
        except Exception as exc:
            errs.append(f"{lp.name}: {exc}")
    return True, errs


def run_check_gate(
    root: Path, *, lane_id: Optional[str] = None, strict: bool = False,
    allow_empty_measured: bool = False, components_override: Optional[Sequence[str]] = None,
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

        locks_present, lock_errs = _check_locks_component(root)
        if locks_present:
            measured.append("oracle_governance_locks")
            details["oracle_governance_locks"] = {"errors": lock_errs[:10]}
            if lock_errs:
                failed.append("oracle_governance_locks")
        elif strict:
            unmeasured.append("oracle_governance_locks")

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


def _run_pytest_step(root: Path, targets: Sequence[str], timeout_s: float) -> Tuple[bool, str, List[str]]:
    if not targets:
        return True, "", []
    cmd = [sys.executable, "-B", "-u", "-m", "pytest", *targets, "-q"]
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=max(5.0, min(timeout_s, 180.0)))
    except subprocess.TimeoutExpired:
        return False, "pytest_timeout", list(targets)
    out = f"{proc.stdout}\n{proc.stderr}".strip()
    if proc.returncode == 0:
        return True, "", []
    tail = "\n".join(out.splitlines()[-12:])
    return False, (tail or f"pytest_rc_{proc.returncode}"), list(targets)


def run_bounded_loop(
    root: Path, *, max_iters: int = 4, budget_s: float = 300.0, budget_tokens: int = 80_000,
    target_files: Sequence[str] = (), pytest_targets: Sequence[str] = (), lane_id: Optional[str] = None,
    step_fn: Optional[Any] = None,
) -> Dict[str, Any]:
    """Esegue un loop deterministico limitato (2..4 iterazioni, plateau <0.01 x2, budget, rollback SHA-256)."""
    from _internal.healing_snapshot_rollback import HealingSnapshotManager, run_ochiai_heal_step

    eff_max = max(2, min(4, int(max_iters)))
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

    for it in range(1, eff_max + 1):
        elapsed = time.monotonic() - t0
        if elapsed >= budget_s or tokens_used >= budget_tokens:
            stop_reason = "BUDGET_EXHAUSTED"
            break
        if step_fn is not None:
            step_res = step_fn(it)
            tokens_used += int(step_res.get("tokens_used", 0)) if isinstance(step_res, dict) else 0
        gate = run_check_gate(root, lane_id=lane_id)
        tokens_used += 1500
        py_ok, err_sig, fails = _run_pytest_step(root, pytest_targets, max(5.0, budget_s - (time.monotonic() - t0)))
        if not py_ok:
            last_heal = run_ochiai_heal_step(
                root, fails, [], error_signature=err_sig, attempt_counts=attempt_counts,
                max_retries=3, snapshot_mgr=mgr, snapshot_id=snap_id,
            )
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

    rolled_back = False
    if not converged and mgr is not None and snap_id is not None:
        rb = mgr.rollback(snap_id)
        rolled_back = bool(rb) and all(rb.values())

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


def run_prepare_panel(root: Path, *, lane_id: Optional[str] = None, spec_summary: str = "Verify Wave/Task diff.", base_ref: Optional[str] = None) -> Dict[str, Any]:
    """Prepara snapshot diff sanificato e prompt k=2 per BlindVerifierPanel nativo (.agents/workflows/rsi.md)."""
    from _internal.rsi_convergence_engine.blind_verifier_panel import build_blind_verifier_prompt, build_diff_snapshot_for_panel

    diff_txt, changed, snap_meta = build_diff_snapshot_for_panel(root, lane_id=lane_id, git_base_ref=base_ref)
    prompts = [build_blind_verifier_prompt(diff_txt, spec_summary, changed, reviewer_slot=slot) for slot in (1, 2)]
    diff_sha = hashlib.sha256(diff_txt.encode("utf-8")).hexdigest()
    return {
        "passed": True,
        "status": "READY_FOR_PANEL",
        "quorum_required": 2,
        "agent_type": "NK-RSI-Auditor",
        "read_only": True,
        "diff_sha256": diff_sha,
        "changed_files": changed,
        "staging_manifest_sha256": snap_meta.get("staging_manifest_sha256", ""),
        "reviewers": [{"slot": 1, "agent": "NK-RSI-Auditor", "prompt": prompts[0]}, {"slot": 2, "agent": "NK-RSI-Auditor", "prompt": prompts[1]}],
    }


def run_aggregate_panel(root: Path, receipt_paths: Sequence[str], *, require_hmac: bool = False) -> Dict[str, Any]:
    """Valida e aggrega le ricevute JSON del BlindVerifierPanel (fail-closed sotto quorum k=2)."""
    from _internal.rsi_convergence_engine.blind_verifier_panel import aggregate_panel_verdicts
    from _internal.rsi_convergence_engine.profiles import verify_external_report_hmac

    verdicts: List[Dict[str, Any]] = []
    hmac_errors: List[str] = []
    for rp in receipt_paths:
        p = Path(rp)
        payload = json.loads(p.read_text(encoding="utf-8-sig"))
        if require_hmac:
            hk = verify_external_report_hmac(payload, repo_root=root, domain="blind_panel")
            if not hk.get("passed", False):
                hmac_errors.append(f"{p.name}: {hk.get('reason', 'hmac_invalid')}")
        verdicts.append(payload)
    agg = aggregate_panel_verdicts(verdicts, min_quorum=2)
    passed = agg["panel_verdict"] == "PASS" and not hmac_errors
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "hmac_errors": hmac_errors,
        **agg,
    }


def run_record_telemetry(root: Path, *, verdict: str, q_v2: float = 100.0, g_hard: int = 1, summary: str = "") -> Dict[str, Any]:
    """Registra in modo atomico un record firmato SHA-256 nella telemetria RSI."""
    from _internal.rsi_convergence_engine import RSIDefectVector, RSIIterationRecord
    from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine

    eng = RSIConvergenceEngine(workspace_root=root)
    defects = RSIDefectVector(measured_components=["rsi_loop"])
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
    return {"passed": True, "status": "RECORDED", "record_hash": signed.record_hash, "telemetry_path": str(eng.telemetry_path)}


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="NK Hub Deterministic RSI Loop CLI (DOM-04)")
    for flg in ("--check-gate", "--prepare-panel", "--aggregate-panel", "--record", "--strict", "--require-hmac", "--json"):
        p.add_argument(flg, action="store_true")
    p.add_argument("--mode", choices=("gate", "loop"), default="gate")
    p.add_argument("--root", default=".")
    p.add_argument("--lane-id", default=None)
    p.add_argument("--max-iters", type=int, default=4)
    p.add_argument("--budget-s", type=float, default=300.0)
    p.add_argument("--budget-tokens", type=int, default=80_000)
    p.add_argument("--target-files", nargs="*", default=[])
    p.add_argument("--pytest-targets", nargs="*", default=[])
    p.add_argument("--spec-summary", default="Verify Wave/Task diff.")
    p.add_argument("--output", default=None)
    p.add_argument("--receipts", nargs="*", default=[])
    p.add_argument("--verdict", default="PASS")
    p.add_argument("--q-v2", type=float, default=100.0)
    p.add_argument("--g-hard", type=int, default=1)
    p.add_argument("--summary", default="")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    reconfigure_streams()
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    root = Path(args.root).resolve()
    if not root.is_dir():
        out = {"passed": False, "error": f"root_not_directory: {root}"}
        print(json.dumps(out, indent=2 if args.json else None))
        return 2
    if args.prepare_panel:
        res = run_prepare_panel(root, lane_id=args.lane_id, spec_summary=args.spec_summary)
        if args.output:
            Path(args.output).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    elif args.aggregate_panel:
        res = run_aggregate_panel(root, args.receipts, require_hmac=args.require_hmac)
    elif args.record:
        res = run_record_telemetry(root, verdict=args.verdict, q_v2=args.q_v2, g_hard=args.g_hard, summary=args.summary)
    elif args.mode == "loop":
        res = run_bounded_loop(
            root, max_iters=args.max_iters, budget_s=args.budget_s, budget_tokens=args.budget_tokens,
            target_files=args.target_files, pytest_targets=args.pytest_targets, lane_id=args.lane_id,
        )
    else:
        res = run_check_gate(root, lane_id=args.lane_id, strict=args.strict)
    print(json.dumps(res, indent=2 if args.json else None, ensure_ascii=False))
    return 0 if res.get("passed", False) else 2


if __name__ == "__main__":
    raise SystemExit(main())
