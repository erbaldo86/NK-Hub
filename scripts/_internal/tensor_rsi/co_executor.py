# [ROLE]: Tensor-RSI co-executor facade, decide/evaluate/record handlers, and CLI dispatcher.
"""Co-esecutore FSM T0..T7, handler T0..T7, ledger Tensor-RSI e slot ACTIVE/lane."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional, Sequence, Tuple, Union

from _internal.nk_common.paths import reconfigure_streams, resolve_workspace_root
from _internal.tensor_rsi import (
    TicketAuthError,
    commit_session_ticket,
    evaluate_pareto_decision,
    load_verified_session_state,
)
from _internal.tensor_rsi.co_executor_reports import (
    _UNTRUSTED_SNAPSHOT_KEYS,
    _VALID_TRACKS,
    _apply_gate2_block,
    _assert_decide_tier_b_strict,
    _assert_no_untrusted_snapshots,
    _build_eval_ro_kwargs,
    _can_reduce_in_decide,
    _commit_candidate_fail_closed,
    _confine_target_files,
    _decide_output_status,
    _eval_ro_from_input,
    _eval_step_status,
    _finalize_v4_record_hooks,
    _is_strict_verified,
    _load_cli_input,
    _merge_lane_input,
    _normalize_lane_opt,
    _resolve_eval_tier_b_strict,
    _resolve_intake_baseline,
    _resolve_intake_track,
    _resolve_lane_id,
    _verify_decide_staging_toctou,
    _verify_strict_external_reports,
)
from _internal.tensor_rsi.co_executor_tickets import (
    _ITERATION_EPHEMERAL_KEYS,
    IntakeCommitContext,
    ProposeProposalContext,
    TicketTransitionSpec,
    _claim_and_commit_intake,
    _format_adr_clade,
    _halt_no_allowed_ops,
    _handle_abort,
    _handle_status_without_ticket,
    _maybe_select_portfolio_action,
    _merge_v4_meta,
    _next_ticket,
    _propose_prior_and_cold_warm,
    handle_diagnose,
    handle_intake,
    handle_propose,
)
from _internal.tensor_rsi.intent_classifier import classify_intent_track
from _internal.tensor_rsi.materializer import (
    append_tensor_ledger_entry,
    close_active_session,
    map_gates,
    materialize_and_evaluate,
    write_active_session,
)
from _internal.tensor_rsi.oracle_bridge import (
    append_v1_telemetry_projection,
    compute_next_stall_count,
    evaluate_intra_wave_gate_2,
)
from _internal.tensor_rsi.schemas import (
    ALLOWED_TRANSITIONS,
    MetricSnapshot,
    NoveltyGate,
    ParetoDecisionResult,
    PolicyCell,
    RSIReasoningFrame,
    StepLiteral,
    TensorRSIStateTicket,
    TensorRSIStepOutput,
    check_conservation_invariants,
)

_DEFAULT_WORKSPACE_ROOT = Path(resolve_workspace_root(__file__))
_STEP_CHOICES: Tuple[str, ...] = (
    "intake",
    "diagnose",
    "propose",
    "evaluate",
    "decide",
    "record",
    "status",
    "abort",
    "lane-register",
    "lane-claim",
    "lane-authorize-child",
    "lane-release",
    "lane-list",
)


def handle_evaluate(
    root: Path,
    key_path: Optional[Any],
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
    inp: Dict[str, Any],
    *,
    candidate_snapshot: Optional[MetricSnapshot] = None,
    tier_b_strict: bool = False,
) -> TensorRSIStepOutput:
    """Gestisce lo step EVALUATE (T3): novelty gate, materializzazione, map_gates e Gate 2."""
    eff_strict = _resolve_eval_tier_b_strict(tier_b_strict, inp, candidate_snapshot)
    seen_nov = list(state.get("seen_novelty") or [])
    files_map = inp.get("files_map")
    if isinstance(files_map, dict) and files_map:
        is_nov, fp = NoveltyGate(seen_nov).is_novel({str(k): str(v) for k, v in files_map.items()})
        if not is_nov:
            raise TicketAuthError(f"Patch duplicata scartata da NoveltyGate ({fp[:12]}).")
        seen_nov.append(fp)
    cand_id = str(inp.get("candidate_id") or "").strip() or None
    lane_id = state.get("lane_id")

    def _do_eval(staging_dir: Optional[Path] = None) -> Tuple[MetricSnapshot, bool]:
        if candidate_snapshot is not None:
            s_obj = (
                candidate_snapshot
                if isinstance(candidate_snapshot, MetricSnapshot)
                else MetricSnapshot.model_validate(candidate_snapshot)
            )
            return s_obj, (s_obj.sast_critical == 0 and s_obj.contract_violations == 0)
        return _eval_ro_from_input(
            root, cell, inp, lane_id=lane_id, staging_dir=staging_dir, tier_b_strict=eff_strict
        )

    (snap, ast_ok), stg_sha, mat_info = materialize_and_evaluate(
        root, prev_tkt.session_id, cand_id, _do_eval, lane_id=lane_id
    )
    frame = (
        RSIReasoningFrame.model_validate(state["reasoning_frame"])
        if state.get("reasoning_frame")
        else None
    )
    gates = map_gates(snap, reasoning_frame=frame, ast_ok=ast_ok, workspace_root=root)
    g2, esc_model = evaluate_intra_wave_gate_2(root, state, inp, snap.sast_critical)
    tkt = _next_ticket(
        prev_tkt,
        TicketTransitionSpec(
            session_id=prev_tkt.session_id,
            step_seq=prev_tkt.step_seq + 1,
            iteration=prev_tkt.iteration,
            phase="EVALUATE",
            cell=cell,
            baseline_sha=prev_tkt.baseline_state_sha256,
            prev_tkt_sha=str(state["active_ticket_sha256"]),
            stg_sha=stg_sha,
        ),
    )
    next_st = {
        **state,
        "seen_novelty": seen_nov,
        "candidate_id": cand_id,
        "ast_ok": ast_ok,
        "tier_b_strict": eff_strict,
        "candidate_snapshot": snap.model_dump(),
        "gate_status": gates.model_dump(),
        "materializer_info": mat_info,
        "rsi_gate_stage": g2.stage,
        "rsi_gate_2_verdict": g2.model_dump(),
    }
    if esc_model:
        next_st["escalated_model"] = esc_model
    raw_tkt, _ = commit_session_ticket(
        root,
        tkt,
        next_st,
        key_path=key_path,
        expected_ticket_sha256=str(state["active_ticket_sha256"]),
    )
    return TensorRSIStepOutput(
        status=_eval_step_status(g2.passed),
        step="evaluate",
        phase="EVALUATE",
        session_id=tkt.session_id,
        step_seq=tkt.step_seq,
        iteration=tkt.iteration,
        ticket=raw_tkt,
        policy_cell=cell,
        gate_status=gates,
        summary=(
            f"Evaluate g_hard={snap.g_hard}, q_v2={snap.q_v2}, gate={gates.last_cold_review_gate}."
        ),
    )


def handle_decide(
    root: Path,
    key_path: Optional[Any],
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
    inp: Dict[str, Any],
    toctou_fn: Any,
    commit_fn: Any,
    *,
    tier_b_strict: bool = False,
) -> TensorRSIStepOutput:
    """Gestisce lo step DECIDE (T4): verifica TOCTOU, conservazione, Pareto e aggiorna slot."""
    eff_strict = _assert_decide_tier_b_strict(tier_b_strict, inp, state)
    raw_base = state.get("baseline_snapshot")
    if not isinstance(raw_base, dict):
        raise TicketAuthError(
            "MISSING_BASELINE_SNAPSHOT: baseline_snapshot assente nello stato sessione."
        )
    cand = MetricSnapshot.model_validate(state["candidate_snapshot"])
    base = MetricSnapshot.model_validate(raw_base)
    lane_id = state.get("lane_id")
    stg_sha = toctou_fn(root, prev_tkt, state)
    base_c = {
        "tests_total": base.tests_total,
        "assert_count": base.assert_count,
        "doc_link_count": base.doc_link_count,
        "skill_count": base.skill_count,
    }
    curr_c = {
        "tests_total": cand.tests_total,
        "assert_count": cand.assert_count,
        "doc_link_count": cand.doc_link_count,
        "skill_count": cand.skill_count,
    }
    cons_ok, dropped = check_conservation_invariants(
        base_c, curr_c, approved_reduction=_can_reduce_in_decide(eff_strict, inp)
    )
    raw_pareto = evaluate_pareto_decision(
        base, cand, cell.classified_track, workspace_root=root, lane_id=lane_id
    )
    pareto = _apply_gate2_block(raw_pareto, state)
    if not cons_ok and pareto.accepted:
        pareto = ParetoDecisionResult(
            verdict="REJECT_TIER0_HARD_GATE",
            accepted=False,
            tier_stopped_at=0,
            directional_projection=0.0,
            min_effect=pareto.min_effect,
            delta_secondary=pareto.delta_secondary,
            band_violations=dropped,
            rationale=f"Violazione conservazione: {dropped}",
        )
    if pareto.accepted and state.get("candidate_id"):
        stg_sha = commit_fn(root, prev_tkt, state, stg_sha)
    frame = (
        RSIReasoningFrame.model_validate(state["reasoning_frame"])
        if state.get("reasoning_frame")
        else None
    )
    gates = map_gates(
        cand,
        reasoning_frame=frame,
        pareto=pareto,
        conservation_ok=cons_ok,
        tier1_ok=(pareto.verdict != "REJECT_TIER1_REGRESSION"),
        ast_ok=state.get("ast_ok"),
        workspace_root=root,
    )
    next_stall = compute_next_stall_count(state, pareto.accepted)
    tkt = _next_ticket(
        prev_tkt,
        TicketTransitionSpec(
            session_id=prev_tkt.session_id,
            step_seq=prev_tkt.step_seq + 1,
            iteration=prev_tkt.iteration,
            phase="DECIDE",
            cell=cell,
            baseline_sha=prev_tkt.baseline_state_sha256,
            prev_tkt_sha=str(state["active_ticket_sha256"]),
            verdict=pareto.verdict,
            stg_sha=stg_sha,
        ),
    )
    decide_state = {
        **state,
        "pareto_decision": pareto.model_dump(),
        "gate_status": gates.model_dump(),
        "stall_count": next_stall,
    }
    raw_tkt, _ = commit_session_ticket(
        root,
        tkt,
        decide_state,
        key_path=key_path,
        expected_ticket_sha256=str(state["active_ticket_sha256"]),
    )
    write_active_session(
        root,
        prev_tkt.session_id,
        "DECIDE",
        pareto.accepted,
        stg_sha,
        key_path=key_path,
        lane_id=lane_id,
        strict_verified=_is_strict_verified(pareto.accepted, eff_strict),
        conv_id=state.get("conv_id"),
    )
    out_status = _decide_output_status(pareto.verdict, pareto.accepted)
    return TensorRSIStepOutput(
        status=out_status,
        step="decide",
        phase="DECIDE",
        session_id=tkt.session_id,
        step_seq=tkt.step_seq,
        iteration=tkt.iteration,
        ticket=raw_tkt,
        policy_cell=cell,
        pareto_decision=pareto,
        gate_status=gates,
        summary=pareto.rationale,
    )


def handle_record(
    root: Path,
    key_path: Optional[Any],
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
) -> TensorRSIStepOutput:
    """Gestisce lo step RECORD (T5): chiude sessione e salva ledger/telemetria."""
    raw_base = state.get("baseline_snapshot")
    if not isinstance(raw_base, dict):
        raise TicketAuthError(
            "MISSING_BASELINE_SNAPSHOT: baseline_snapshot assente nello stato sessione."
        )
    pareto = ParetoDecisionResult.model_validate(state["pareto_decision"])
    cand = MetricSnapshot.model_validate(state["candidate_snapshot"])
    base = MetricSnapshot.model_validate(raw_base)
    rec_state = _finalize_v4_record_hooks(root, prev_tkt, state, cell, pareto)
    tkt = _next_ticket(
        prev_tkt,
        TicketTransitionSpec(
            session_id=prev_tkt.session_id,
            step_seq=prev_tkt.step_seq + 1,
            iteration=prev_tkt.iteration,
            phase="RECORDED",
            cell=cell,
            baseline_sha=prev_tkt.baseline_state_sha256,
            prev_tkt_sha=str(state["active_ticket_sha256"]),
            verdict=pareto.verdict,
        ),
    )
    raw_tkt, tmp_st = commit_session_ticket(
        root,
        tkt,
        rec_state,
        key_path=key_path,
        closed=False,
        expected_ticket_sha256=str(state["active_ticket_sha256"]),
    )
    append_tensor_ledger_entry(root, rec_state, prev_tkt, cell, pareto, cand, base)
    append_v1_telemetry_projection(root, cand, prev_tkt, cell, pareto)
    close_active_session(
        root, session_id=prev_tkt.session_id, key_path=key_path, lane_id=state.get("lane_id")
    )
    raw_tkt, _ = commit_session_ticket(
        root,
        tkt,
        rec_state,
        key_path=key_path,
        closed=True,
        expected_ticket_sha256=str(tmp_st["active_ticket_sha256"]),
    )
    out_st = "CONVERGED_OPTIMAL" if pareto.verdict == "CONVERGED_OPTIMAL" else "OK"
    return TensorRSIStepOutput(
        status=out_st,
        step="record",
        phase="RECORDED",
        session_id=tkt.session_id,
        step_seq=tkt.step_seq,
        iteration=tkt.iteration,
        ticket=raw_tkt,
        policy_cell=cell,
        pareto_decision=pareto,
        summary=f"Record salvato in ledger/telemetria ({pareto.verdict}).",
    )


class TensorRSICoExecutor:
    """Orchestratore co-esecutivo DOM-01 per FSM T0..T7 con State-Ticket trsi1."""

    def __init__(
        self,
        workspace_root: Optional[Union[str, Path]] = None,
        key_path: Optional[Union[str, Path]] = None,
        lane_id: Optional[str] = None,
    ) -> None:
        self.workspace_root = (
            Path(workspace_root).resolve() if workspace_root else _DEFAULT_WORKSPACE_ROOT
        )
        self.key_path = key_path
        self.lane_id = _normalize_lane_opt(lane_id)

    def _assert_ticket_lane(self, state: Dict[str, Any]) -> None:
        if self.lane_id is not None and state.get("lane_id") != self.lane_id:
            raise TicketAuthError(
                f"LANE_TICKET_MISMATCH: ticket lane={state.get('lane_id')!r} != {self.lane_id!r}"
            )

    def _dispatch_simple_step(
        self,
        step: StepLiteral,
        t_obj: TensorRSIStateTicket,
        state: Dict[str, Any],
        cell: PolicyCell,
        inp: Dict[str, Any],
        candidate_snapshot: Optional[MetricSnapshot],
    ) -> TensorRSIStepOutput:
        if step == "evaluate":
            return handle_evaluate(
                self.workspace_root,
                self.key_path,
                t_obj,
                state,
                cell,
                inp,
                candidate_snapshot=candidate_snapshot,
            )
        if step == "decide":
            return handle_decide(
                self.workspace_root,
                self.key_path,
                t_obj,
                state,
                cell,
                inp,
                _verify_decide_staging_toctou,
                _commit_candidate_fail_closed,
            )
        if step == "record":
            return handle_record(self.workspace_root, self.key_path, t_obj, state, cell)
        fn = handle_diagnose if step == "diagnose" else handle_propose
        return fn(self.workspace_root, self.key_path, t_obj, state, cell, inp)

    def _execute_ticket_step(
        self,
        step: StepLiteral,
        ticket: Optional[str],
        inp: Dict[str, Any],
        candidate_snapshot: Optional[MetricSnapshot],
    ) -> TensorRSIStepOutput:
        if step == "status" and not str(ticket or "").strip():
            return _handle_status_without_ticket(self.workspace_root, self.key_path, inp)
        t_obj, state = load_verified_session_state(
            ticket,
            self.workspace_root,
            key_path=self.key_path,
            allow_closed=(step == "status"),
            allow_expired_if_closed=(step == "status"),
        )
        self._assert_ticket_lane(state)
        cell = PolicyCell.model_validate(state["policy_cell"])
        if step == "status":
            verdict = (state.get("pareto_decision") or {}).get("verdict")
            st = (
                "CONVERGED_OPTIMAL"
                if verdict == "CONVERGED_OPTIMAL"
                else ("HALT" if t_obj.phase == "ABORTED" else "OK")
            )
            return TensorRSIStepOutput(
                status=st,
                step="status",
                phase=t_obj.phase,
                session_id=t_obj.session_id,
                step_seq=t_obj.step_seq,
                iteration=t_obj.iteration,
                ticket=ticket,
                policy_cell=cell,
                summary=(
                    f"Stato sessione {t_obj.session_id}: phase={t_obj.phase}, seq={t_obj.step_seq}."
                ),
            )
        if step == "abort":
            return _handle_abort(self.workspace_root, self.key_path, t_obj, state, cell)
        if (t_obj.phase, step) not in ALLOWED_TRANSITIONS:
            raise TicketAuthError(f"Transizione FSM vietata: {t_obj.phase} --{step}--> ?")
        return self._dispatch_simple_step(step, t_obj, state, cell, inp, candidate_snapshot)

    def execute_step(
        self,
        step: StepLiteral,
        *,
        ticket: Optional[str] = None,
        input_data: Optional[Dict[str, Any]] = None,
        baseline_snapshot: Optional[MetricSnapshot] = None,
        candidate_snapshot: Optional[MetricSnapshot] = None,
    ) -> TensorRSIStepOutput:
        eff_inp = _merge_lane_input(input_data or {}, self.lane_id)
        _assert_no_untrusted_snapshots(eff_inp)
        if step == "intake":
            return handle_intake(
                self.workspace_root, self.key_path, eff_inp, baseline_snapshot=baseline_snapshot
            )
        return self._execute_ticket_step(step, ticket, eff_inp, candidate_snapshot)


def _run_lane_cli_step(args: argparse.Namespace) -> int:
    from _internal.nk_common.lane_leases import run_tensor_lane_step

    try:
        eff_root = Path(args.root).resolve() if args.root else _DEFAULT_WORKSPACE_ROOT
        inp = _load_cli_input(args.input)
        need_stdin = (
            args.step == "lane-claim"
            and not bool(inp.get("refresh"))
            and not inp.get("claim_secret")
            and not inp.get("claim_token")
        )
        raw_stdin = (
            sys.stdin.read().strip()
            if (need_stdin and sys.stdin is not None and not sys.stdin.isatty())
            else ""
        )
        res = run_tensor_lane_step(
            args.step, eff_root, getattr(args, "lane_id", None), inp, stdin_secret=raw_stdin or None
        )
        msg = f"[OK] step={args.step} lane_id={res.get('lane_id', res.get('count', '-'))}"
        print(json.dumps(res, indent=2, ensure_ascii=False) if args.json else msg)
        return 0
    except (TicketAuthError, ValueError, PermissionError, TimeoutError, OSError) as exc:
        err_payload = {"status": "ERROR", "step": args.step, "error": str(exc)}
        out_s = json.dumps(err_payload, ensure_ascii=False) if args.json else f"[ERROR] {exc}"
        print(out_s, file=sys.stdout if args.json else sys.stderr)
        return 2


def run_tensor_cli(
    argv: Optional[Sequence[str]] = None, parser: Optional[argparse.ArgumentParser] = None
) -> int:
    """Dispatcher CLI fail-closed per scripts/tensor_rsi.py."""
    reconfigure_streams()
    if parser is None:
        parser = argparse.ArgumentParser(description="Tensor-RSI Control Plane DOM-01")
        for opt, kw in (
            ("--step", {"required": True, "choices": _STEP_CHOICES}),
            ("--ticket", {"default": None}),
            ("--input", {"default": None}),
            ("--root", {"default": None}),
            ("--lane-id", {"default": None}),
            ("--json", {"action": "store_true"}),
        ):
            parser.add_argument(opt, **kw)
    args = parser.parse_args(argv)
    if args.step.startswith("lane-"):
        return _run_lane_cli_step(args)
    try:
        executor = TensorRSICoExecutor(
            workspace_root=args.root, lane_id=getattr(args, "lane_id", None)
        )
        out = executor.execute_step(
            args.step, ticket=args.ticket, input_data=_load_cli_input(args.input)
        )
        line = (
            f"[{out.status}] step={out.step} phase={out.phase} seq={out.step_seq} | {out.summary}"
        )
        print(out.model_dump_json(indent=2) if args.json else line)
        return 0
    except (TicketAuthError, ValueError, OSError) as exc:
        err_payload = {"status": "ERROR", "step": args.step, "error": str(exc)}
        out_s = json.dumps(err_payload, ensure_ascii=False) if args.json else f"[ERROR] {exc}"
        print(out_s, file=sys.stdout if args.json else sys.stderr)
        return 2


__all__ = [
    "IntakeCommitContext",
    "ProposeProposalContext",
    "TensorRSICoExecutor",
    "TicketAuthError",
    "TicketTransitionSpec",
    "_DEFAULT_WORKSPACE_ROOT",
    "_ITERATION_EPHEMERAL_KEYS",
    "_STEP_CHOICES",
    "_UNTRUSTED_SNAPSHOT_KEYS",
    "_VALID_TRACKS",
    "_apply_gate2_block",
    "_assert_decide_tier_b_strict",
    "_assert_no_untrusted_snapshots",
    "_build_eval_ro_kwargs",
    "_can_reduce_in_decide",
    "_claim_and_commit_intake",
    "_commit_candidate_fail_closed",
    "_confine_target_files",
    "_decide_output_status",
    "_eval_ro_from_input",
    "_eval_step_status",
    "_finalize_v4_record_hooks",
    "_format_adr_clade",
    "_halt_no_allowed_ops",
    "_handle_abort",
    "_handle_status_without_ticket",
    "_is_strict_verified",
    "_load_cli_input",
    "_maybe_select_portfolio_action",
    "_merge_lane_input",
    "_merge_v4_meta",
    "_next_ticket",
    "_normalize_lane_opt",
    "_propose_prior_and_cold_warm",
    "_resolve_eval_tier_b_strict",
    "_resolve_intake_baseline",
    "_resolve_intake_track",
    "_resolve_lane_id",
    "_run_lane_cli_step",
    "_verify_decide_staging_toctou",
    "_verify_strict_external_reports",
    "classify_intent_track",
    "handle_decide",
    "handle_diagnose",
    "handle_evaluate",
    "handle_intake",
    "handle_propose",
    "handle_record",
    "run_tensor_cli",
]
