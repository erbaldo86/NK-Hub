#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Deterministic RSI loop, check-gate, blind panel prepare/aggregate, and telemetry CLI.
"""
CLI deterministica RSI Loop, Check-Gate, Prepare/Aggregate Blind Panel e Telemetria SHA-256.
Modulo: scripts/rsi_loop.py (DOM-04, NK-CodeShape-v3.1).
"""

from __future__ import annotations

import argparse
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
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
from _internal.nk_common.paths import reconfigure_streams  # noqa: E402
from _internal.rsi_convergence_engine.rsi_loop_cli_helpers import (  # noqa: E402, F401
    PYTEST_FAILED_LINE_RE as _PYTEST_FAILED_LINE_RE,
    PYTEST_PASSED_LINE_RE as _PYTEST_PASSED_LINE_RE,
    RSI_PROFILE_CHOICES,
    build_sbfl_run_summary as _build_sbfl_run_summary,
    check_ecosystem_registry as _check_ecosystem_registry,
    check_locks_component as _check_locks_component,
    collect_sbfl_coverage_records as _collect_sbfl_coverage_records,
    collect_static_ast_issues as _collect_static_ast_issues,
    evaluate_default_gate_components,
    import_sbfl_runtime as _import_sbfl_runtime,
    normalize_sbfl_nodeid as _normalize_sbfl_nodeid,
    parse_junit_nodeids as _parse_junit_nodeids,
    resolve_rsi_profile,
    run_pytest_step as _run_pytest_step,
    validate_panel_receipts,
)


def run_check_gate(
    root: Path,
    *,
    lane_id: Optional[str] = None,
    strict: bool = False,
    allow_empty_measured: bool = False,
    components_override: Optional[Sequence[str]] = None,
    with_ecosystem: bool = False,
    profile: Optional[str] = None,
) -> Dict[str, Any]:
    """Valuta i gate statici G_hard con elenco componenti misurati (fail-closed se vuoto)."""
    eff_prof = resolve_rsi_profile(root, profile)
    if components_override is not None:
        measured = list(components_override)
        unmeasured: List[str] = []
        failed: List[str] = []
        details: Dict[str, Any] = {"profile": eff_prof}
    else:
        measured, unmeasured, failed, details = evaluate_default_gate_components(
            root,
            lane_id=lane_id,
            strict=strict,
            with_ecosystem=with_ecosystem,
            ast_collector=_collect_static_ast_issues,
            locks_checker=_check_locks_component,
            eco_checker=_check_ecosystem_registry,
            profile=eff_prof,
        )

    if not measured and not allow_empty_measured:
        failed.append("empty_measured_components")
    g_hard = 1 if (measured and not unmeasured and not failed) else 0
    penalty = 20.0 * len(failed) + 15.0 * len(unmeasured)
    q_v2 = round(max(0.0, 100.0 - penalty), 2) if (measured and not unmeasured) else 0.0
    passed = g_hard == 1
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "profile": eff_prof,
        "g_hard": g_hard,
        "q_v2": q_v2,
        "measured_components": measured,
        "unmeasured_components": unmeasured,
        "failed_components": failed,
        "details": details,
    }


def _apply_pytest_failure_heal(
    root: Path,
    gate: Dict[str, Any],
    loop_ctx: Dict[str, Any],
    pytest_out: Tuple[str, List[str], List[str]],
    rem_s: float,
) -> Tuple[Dict[str, Any], bool]:
    from _internal.healing_snapshot_rollback import run_ochiai_heal_step

    err_sig, fails, passed_names = pytest_out
    cov_recs = _collect_sbfl_coverage_records(
        root,
        loop_ctx["pytest_targets"],
        loop_ctx["lane_id"],
        passed_names,
        min(30.0, rem_s),
        failed_names=fails,
    )
    heal_res = run_ochiai_heal_step(
        root,
        fails,
        cov_recs,
        error_signature=err_sig,
        attempt_counts=loop_ctx["attempt_counts"],
        max_retries=loop_ctx["eff_retries"],
        snapshot_mgr=loop_ctx["mgr"],
        snapshot_id=loop_ctx["snap_id"],
    )
    gate["q_v2"] = max(0.0, round(float(gate["q_v2"]) - 25.0, 2))
    gate["passed"] = False
    gate["g_hard"] = 0
    return heal_res, bool(heal_res.get("rolled_back"))


def _evaluate_loop_stop_reason(
    gate: Dict[str, Any], py_ok: bool, q_cur: float, state: Dict[str, Any]
) -> Optional[str]:
    if gate["passed"] and py_ok:
        state["converged"] = True
        return "CONVERGED"
    if state["last_heal"] is not None and state["last_heal"].get("halted"):
        return "CIRCUIT_OPEN"
    prev_q = state["prev_q"]
    if prev_q is not None and abs(q_cur - prev_q) < 0.01:
        state["plateau_hits"] += 1
        if state["plateau_hits"] >= 2:
            return "PLATEAU"
    else:
        state["plateau_hits"] = 0
    state["prev_q"] = q_cur
    return None


_ACTIVE_PROFILE_CTX: ContextVar[Optional[str]] = ContextVar("_ACTIVE_PROFILE_CTX", default=None)


def _step_bounded_iteration(
    root: Path,
    it: int,
    loop_ctx: Dict[str, Any],
    state: Dict[str, Any],
) -> Optional[str]:
    elapsed = time.monotonic() - loop_ctx["t0"]
    if elapsed >= loop_ctx["budget_s"] or state["tokens_used"] >= loop_ctx["budget_tokens"]:
        return "BUDGET_EXHAUSTED"
    step_fn = loop_ctx["step_fn"]
    if step_fn is not None:
        step_res = step_fn(it)
        if isinstance(step_res, dict):
            state["tokens_used"] += int(step_res.get("tokens_used", 0))
    gate = run_check_gate(
        root,
        lane_id=loop_ctx["lane_id"],
        strict=loop_ctx["strict"],
        profile=loop_ctx.get("profile") or _ACTIVE_PROFILE_CTX.get(),
    )
    rem_s = max(5.0, loop_ctx["budget_s"] - (time.monotonic() - loop_ctx["t0"]))
    py_ok, err_sig, fails, passed_names = _run_pytest_step(root, loop_ctx["pytest_targets"], rem_s)
    if not py_ok:
        heal_res, did_rb = _apply_pytest_failure_heal(
            root, gate, loop_ctx, (err_sig, fails, passed_names), rem_s
        )
        state["last_heal"] = heal_res
        state["rolled_back"] = state["rolled_back"] or did_rb
    q_cur = float(gate["q_v2"])
    state["history"].append(
        {
            "iteration": it,
            "g_hard": gate["g_hard"],
            "q_v2": q_cur,
            "passed": gate["passed"],
            "pytest_ok": py_ok,
        }
    )
    return _evaluate_loop_stop_reason(gate, py_ok, q_cur, state)


def run_bounded_loop(
    root: Path,
    *,
    max_iters: int = 4,
    budget_s: float = 300.0,
    budget_tokens: int = 80_000,
    target_files: Sequence[str] = (),
    pytest_targets: Sequence[str] = (),
    lane_id: Optional[str] = None,
    step_fn: Optional[Any] = None,
    max_retries: Optional[int] = None,
    strict: bool = False,
) -> Dict[str, Any]:
    """Esegue un loop deterministico limitato (2..4 iterazioni, plateau <0.01 x2, budget,
    rollback SHA-256).
    """
    from _internal.healing_snapshot_rollback import HealingSnapshotManager

    profile = _ACTIVE_PROFILE_CTX.get()

    eff_max = max(2, min(4, int(max_iters)))
    eff_retries = (
        int(max_retries)
        if max_retries is not None
        else (min(2, max(1, eff_max - 2)) if eff_max >= 3 else 1)
    )
    t0 = time.monotonic()
    mgr = HealingSnapshotManager(repo_root=root, lane_id=lane_id) if target_files else None
    snap_paths = [Path(f) if Path(f).is_absolute() else (root / f) for f in target_files]
    snap_id = mgr.create_snapshot(snap_paths) if (mgr is not None and snap_paths) else None

    loop_ctx: Dict[str, Any] = {
        "t0": t0,
        "budget_s": budget_s,
        "budget_tokens": budget_tokens,
        "pytest_targets": pytest_targets,
        "lane_id": lane_id,
        "step_fn": step_fn,
        "eff_retries": eff_retries,
        "strict": strict,
        "profile": profile,
        "mgr": mgr,
        "snap_id": snap_id,
        "attempt_counts": {},
    }
    state: Dict[str, Any] = {
        "history": [],
        "prev_q": None,
        "plateau_hits": 0,
        "tokens_used": 0,
        "converged": False,
        "last_heal": None,
        "rolled_back": False,
    }
    stop_reason = "MAX_ITERS"

    try:
        for it in range(1, eff_max + 1):
            reason = _step_bounded_iteration(root, it, loop_ctx, state)
            if reason is not None:
                stop_reason = reason
                break
    finally:
        if (
            not state["converged"]
            and not state["rolled_back"]
            and mgr is not None
            and snap_id is not None
        ):
            rb = mgr.rollback(snap_id)
            state["rolled_back"] = bool(rb) and all(rb.values())
        if mgr is not None and snap_id is not None:
            mgr.cleanup(snap_id)

    return {
        "passed": state["converged"],
        "status": "CONVERGED" if state["converged"] else stop_reason,
        "stop_reason": stop_reason,
        "iterations": len(state["history"]),
        "tokens_used": state["tokens_used"],
        "elapsed_s": round(time.monotonic() - t0, 3),
        "snapshot_id": snap_id,
        "rolled_back": state["rolled_back"],
        "heal": state["last_heal"],
        "history": state["history"],
    }


def run_prepare_panel(
    root: Path,
    *,
    lane_id: Optional[str] = None,
    spec_summary: str = "Verify Wave/Task diff.",
    base_ref: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Prepara snapshot diff sanificato e prompt k=2 per BlindVerifierPanel nativo
    (.agents/workflows/rsi.md).
    """
    from _internal.rsi_convergence_engine.blind_verifier_panel import run_blind_panel_prepare_cli

    prep = run_blind_panel_prepare_cli(
        spec_summary=spec_summary,
        reviewers=2,
        min_quorum=2,
        workspace_root=root,
        lane_id=lane_id,
        staging_manifest_sha256=staging_manifest_sha256,
        auto_diff=True,
        git_base_ref=base_ref,
    )
    reviewers = [
        {"slot": p["reviewer_slot"], "agent": "NK-RSI-Auditor", "prompt": p["prompt"]}
        for p in prep["prompts"]
    ]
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
    root: Path,
    receipt_paths: Sequence[str],
    *,
    require_hmac: bool = False,
    expected_staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Valida e aggrega le ricevute JSON del BlindVerifierPanel (fail-closed sotto quorum k=2)."""
    from _internal.rsi_convergence_engine.blind_verifier_panel import aggregate_panel_verdicts

    verdicts, hmac_errors = validate_panel_receipts(
        root,
        receipt_paths,
        require_hmac=require_hmac,
        expected_staging_manifest_sha256=expected_staging_manifest_sha256,
    )
    agg = aggregate_panel_verdicts(verdicts, min_quorum=2)
    passed = agg["panel_verdict"] == "PASS" and not hmac_errors
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "hmac_errors": hmac_errors,
        **agg,
    }


def run_record_telemetry(
    root: Path,
    *,
    verdict: str,
    q_v2: float = 100.0,
    g_hard: int = 1,
    summary: str = "",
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
    return {
        "passed": verdict == "PASS",
        "status": "RECORDED",
        "verdict": verdict,
        "g_hard": int(g_hard),
        "q_v2": float(q_v2),
        "record_hash": signed.record_hash,
        "telemetry_path": str(eng.telemetry_path),
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="NK Hub Deterministic RSI Loop CLI (DOM-04)")
    for flg in (
        "--check-gate",
        "--prepare-panel",
        "--aggregate-panel",
        "--record",
        "--strict",
        "--no-strict",
        "--with-ecosystem",
        "--require-hmac",
        "--json",
    ):
        p.add_argument(flg, action="store_true")
    p.add_argument("--mode", choices=("gate", "loop"), default="gate")
    p.add_argument("--profile", choices=RSI_PROFILE_CHOICES, default="auto")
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
    root = (
        Path(args.root).resolve()
        if args.root
        else Path(resolve_facade_workspace_root(__file__)).resolve()
    )
    strict_eff = not bool(args.no_strict)
    if not root.is_dir():
        out = {"passed": False, "error": f"root_not_directory: {root}"}
        print(json.dumps(out, indent=2 if args.json else None))
        return 2
    if args.prepare_panel:
        res = run_prepare_panel(
            root,
            lane_id=args.lane_id,
            spec_summary=args.spec_summary,
            base_ref=args.base_ref,
            staging_manifest_sha256=args.staging_manifest_sha256,
        )
        if args.output:
            Path(args.output).write_text(
                json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8"
            )
    elif args.aggregate_panel:
        res = run_aggregate_panel(
            root,
            args.receipts,
            require_hmac=args.require_hmac,
            expected_staging_manifest_sha256=args.staging_manifest_sha256,
        )
    elif args.record:
        gate = run_check_gate(
            root,
            lane_id=args.lane_id,
            strict=strict_eff,
            with_ecosystem=args.with_ecosystem,
            profile=args.profile,
        )
        res = run_record_telemetry(
            root,
            verdict=("PASS" if gate["passed"] else "FAIL"),
            q_v2=float(gate["q_v2"]),
            g_hard=int(gate["g_hard"]),
            summary=args.summary,
            measured_components=gate["measured_components"],
        )
    elif args.mode == "loop":
        tok = _ACTIVE_PROFILE_CTX.set(args.profile)
        try:
            res = run_bounded_loop(
                root,
                max_iters=args.max_iters,
                budget_s=args.budget_s,
                budget_tokens=args.budget_tokens,
                target_files=args.target_files,
                pytest_targets=args.pytest_targets,
                lane_id=args.lane_id,
                strict=strict_eff,
            )
        finally:
            _ACTIVE_PROFILE_CTX.reset(tok)
    else:
        res = run_check_gate(
            root,
            lane_id=args.lane_id,
            strict=strict_eff,
            with_ecosystem=args.with_ecosystem,
            profile=args.profile,
        )
    print(json.dumps(res, indent=2 if args.json else None, ensure_ascii=False))
    return 0 if res.get("passed", False) else 2


__all__ = [
    "RSI_PROFILE_CHOICES",
    "evaluate_default_gate_components",
    "main",
    "resolve_rsi_profile",
    "run_aggregate_panel",
    "run_bounded_loop",
    "run_check_gate",
    "run_prepare_panel",
    "run_record_telemetry",
    "validate_panel_receipts",
]


if __name__ == "__main__":
    raise SystemExit(main())
