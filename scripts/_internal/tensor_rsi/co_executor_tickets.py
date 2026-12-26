# [ROLE]: Tensor-RSI ticket builder, intake claim/commit, and prior/cold-warm proposal helpers.
"""Costruzione State-Ticket trsi1, claim/commit intake, proposte cold-warm e handler T0..T3."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import secrets
import time
from typing import Any, Dict, Literal, Optional, Sequence, Tuple
import uuid

from _internal.builder_mutation_gate.value_matrix import select_test_portfolio_action
from _internal.nk_common.commit_train_store import read_commit_train_head
from _internal.tensor_rsi import (
    TicketAuthError,
    canonical_json_bytes,
    commit_session_ticket,
    repo_hash12,
    resolve_tensor_state_path,
    strict_json_loads,
    tensor_named_mutex,
)
from _internal.tensor_rsi.co_executor_reports import (
    _confine_target_files,
    _normalize_lane_opt,
    _resolve_intake_baseline,
    _resolve_intake_track,
    _resolve_lane_id,
)
from _internal.tensor_rsi.materializer import (
    claim_active_session_slot,
    close_active_session,
    compute_staging_manifest_sha256,
    read_tensor_ledger_entries,
    read_verified_active_session,
    write_active_session,
)
from _internal.tensor_rsi.oracle_bridge import (
    compute_intake_halt_and_reason,
    evaluate_intake_gate_1,
    extract_conv_id_from_input,
)
from _internal.tensor_rsi.schemas import (
    DecisionVerdictLiteral,
    MacroOperatorLiteral,
    MetricSnapshot,
    PhaseLiteral,
    PolicyCell,
    REJECT_DECISION_VERDICTS,
    RSIReasoningFrame,
    TensorRSIStateTicket,
    TensorRSIStepOutput,
    allowed_operators_for_cell,
    build_policy_cell,
    select_operator_cold_warm,
    select_prior_signature,
)
from rsi_convergence_engine import RSIConvergenceEngine

_ITERATION_EPHEMERAL_KEYS = (
    "pareto_decision",
    "candidate_snapshot",
    "gate_status",
    "candidate_id",
    "cold_warm",
    "materializer_info",
    "escalated_model",
)
_EMPTY_SHA256 = "0" * 64


@dataclass(frozen=True)
class TicketTransitionSpec:
    """Specifica immutabile dei campi per generare lo State-Ticket successivo."""

    session_id: str
    step_seq: int
    iteration: int
    phase: PhaseLiteral
    cell: PolicyCell
    baseline_sha: str
    prev_tkt_sha: str
    hyp_sha: str = _EMPTY_SHA256
    op: Optional[MacroOperatorLiteral] = None
    pred_p: Optional[float] = None
    seed_dig: Optional[str] = None
    verdict: Optional[DecisionVerdictLiteral] = None
    stg_sha: Optional[str] = None
    reset_iter: bool = False


@dataclass(frozen=True)
class IntakeCommitContext:
    """Contesto immutabile per reclamare lo slot attivo e committare il ticket INTAKE."""

    root: Path
    key_path: Optional[Any]
    cell: PolicyCell
    sid: str
    norm_lane: Optional[str]
    stg_sha: str
    base_sha: str
    halted: bool
    inp: Dict[str, Any]
    baseline_snapshot: Optional[MetricSnapshot]
    g1: Any
    conv_id: Optional[str]


@dataclass(frozen=True)
class ProposeProposalContext:
    """Contesto immutabile per prior signature, portfolio action e cold-warm selection."""

    root: Path
    key_path: Optional[Any]
    prev_tkt: TensorRSIStateTicket
    state: Dict[str, Any]
    cell: PolicyCell
    inp: Dict[str, Any]
    scope_files: Sequence[Any]
    base_s: Optional[MetricSnapshot]
    hist: Sequence[Any]
    tail_h: str


def _format_adr_clade(raw_clade: str, root: Path) -> str:
    from adr_engine import format_clade_with_adr_epoch

    return format_clade_with_adr_epoch(raw_clade, root)


def _carry_field(override: Any, prev: Optional[TensorRSIStateTicket], attr: str, keep: bool) -> Any:
    if override is not None:
        return override
    return getattr(prev, attr) if (keep and prev is not None) else None


def _next_ticket(
    prev: Optional[TensorRSIStateTicket], spec: TicketTransitionSpec
) -> TensorRSIStateTicket:
    """Costruisce il prossimo State-Ticket preservando o resettando i campi di iterazione."""
    keep = prev is not None and not spec.reset_iter
    hyp_sha = (
        spec.hyp_sha
        if (prev is None or spec.hyp_sha != _EMPTY_SHA256)
        else prev.hypothesis_hash_sha256
    )
    return TensorRSIStateTicket(
        session_id=spec.session_id,
        step_seq=spec.step_seq,
        iteration=spec.iteration,
        phase=spec.phase,
        intent_track=spec.cell.intent_track,
        classified_track=spec.cell.classified_track,
        policy_cell_hash=spec.cell.policy_cell_hash,
        baseline_state_sha256=spec.baseline_sha,
        hypothesis_hash_sha256=hyp_sha,
        selected_operator=_carry_field(spec.op, prev, "selected_operator", keep),
        predicted_accept_prob=_carry_field(spec.pred_p, prev, "predicted_accept_prob", keep),
        thompson_seed_digest=_carry_field(spec.seed_dig, prev, "thompson_seed_digest", keep),
        last_verdict=_carry_field(spec.verdict, prev, "last_verdict", keep),
        staging_manifest_sha256=_carry_field(spec.stg_sha, prev, "staging_manifest_sha256", keep),
        prev_ticket_sha256=spec.prev_tkt_sha,
        issued_at=int(time.time()),
        nonce_hex=secrets.token_hex(16),
    )


def _merge_v4_meta(extra_state: Dict[str, Any], inp: Dict[str, Any]) -> Dict[str, Any]:
    for mk in ("mission_id", "wave_id"):
        if inp.get(mk):
            extra_state[mk] = str(inp[mk]).strip()
    if inp.get("record_reflexion"):
        extra_state["record_reflexion"] = True
    return extra_state


def _claim_and_commit_intake(ctx: IntakeCommitContext) -> str:
    """Reclama lo slot attivo, risolve baseline e committa lo stato iniziale INTAKE."""
    claim_active_session_slot(
        ctx.root,
        ctx.sid,
        lane_id=ctx.norm_lane,
        phase="INTAKE",
        accepted=False,
        staging_manifest_sha256=ctx.stg_sha,
        key_path=ctx.key_path,
        write_file=not ctx.halted,
        conv_id=ctx.conv_id,
    )
    try:
        base_snap = _resolve_intake_baseline(
            ctx.root,
            ctx.cell,
            ctx.inp,
            ctx.halted,
            ctx.baseline_snapshot,
            lane_id=ctx.norm_lane,
        )
        tkt_spec = TicketTransitionSpec(
            session_id=ctx.sid,
            step_seq=1,
            iteration=0,
            phase="INTAKE",
            cell=ctx.cell,
            baseline_sha=ctx.base_sha,
            prev_tkt_sha=_EMPTY_SHA256,
        )
        tkt = _next_ticket(None, tkt_spec)
        base_extra: Dict[str, Any] = {
            "policy_cell": ctx.cell.model_dump(),
            "clade_id": _format_adr_clade(str(ctx.inp.get("clade_id", "default")), ctx.root),
            "lane_id": ctx.norm_lane,
            "base_repo_seq": int(read_commit_train_head(ctx.root, verify_hmac=False).get("seq", 0)),
            "baseline_snapshot": base_snap.model_dump() if base_snap else None,
            "seen_novelty": [],
            "rsi_gate_stage": ctx.g1.stage,
            "rsi_gate_1_verdict": ctx.g1.model_dump(),
        }
        if ctx.conv_id:
            base_extra["conv_id"] = ctx.conv_id
        if ctx.inp.get("record_reflexion") is False:
            base_extra["record_reflexion"] = False
        extra_state = _merge_v4_meta(base_extra, ctx.inp)
        raw_tkt, _ = commit_session_ticket(
            ctx.root, tkt, extra_state, key_path=ctx.key_path, closed=bool(ctx.halted)
        )
        return raw_tkt
    except Exception:
        if not ctx.halted:
            close_active_session(
                ctx.root, session_id=ctx.sid, key_path=ctx.key_path, lane_id=ctx.norm_lane
            )
        raise


def handle_intake(
    root: Path,
    key_path: Optional[Any],
    inp: Dict[str, Any],
    *,
    baseline_snapshot: Optional[MetricSnapshot] = None,
) -> TensorRSIStepOutput:
    """Gestisce lo step INTAKE (T0): classifica track, verifica Gate 1 e crea ticket iniziale."""
    norm_lane = _resolve_lane_id(inp.get("lane_id"))
    conv_id = extract_conv_id_from_input(inp)
    cell = build_policy_cell(
        root,
        _resolve_intake_track(inp),  # type: ignore[arg-type]
        model_tier=inp.get("model_tier"),
        acs_zone=inp.get("acs_zone"),
        conversation_id=conv_id,
        is_micro=bool(inp.get("is_micro", False)),
        tokens_override=inp.get("tokens"),
        steps_override=inp.get("steps"),
    )
    sid = str(inp.get("session_id") or f"TRSI-{int(time.time())}-{uuid.uuid4().hex[:6]}")
    target_files = _confine_target_files(root, inp.get("target_files"))
    stg_sha = compute_staging_manifest_sha256(root, lane_id=norm_lane)
    base_sha = (
        RSIConvergenceEngine.compute_files_state_hash(target_files) if target_files else stg_sha
    )
    g1 = evaluate_intake_gate_1(root, cell, inp)
    halted, reason = compute_intake_halt_and_reason(cell, g1)
    intake_ctx = IntakeCommitContext(
        root=root,
        key_path=key_path,
        cell=cell,
        sid=sid,
        norm_lane=norm_lane,
        stg_sha=stg_sha,
        base_sha=base_sha,
        halted=halted,
        inp=inp,
        baseline_snapshot=baseline_snapshot,
        g1=g1,
        conv_id=conv_id,
    )
    raw_tkt = _claim_and_commit_intake(intake_ctx)
    summary = (
        f"Intake {reason} {cell.classified_track} "
        f"({cell.model_tier}/{cell.acs_zone}, max_iter={cell.max_rsi_iterations})."
    )
    return TensorRSIStepOutput(
        status="HALT" if halted else "OK",
        step="intake",
        phase="INTAKE",
        session_id=sid,
        step_seq=1,
        iteration=0,
        ticket=raw_tkt,
        policy_cell=cell,
        summary=summary,
    )


def handle_diagnose(
    root: Path,
    key_path: Optional[Any],
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
    inp: Dict[str, Any],
) -> TensorRSIStepOutput:
    """Gestisce step DIAGNOSE (T1): valida RSIReasoningFrame e avanza iterazione se post-reject."""
    next_iter, clean_state, reset_iter = prev_tkt.iteration, dict(state), False
    if prev_tkt.phase == "DECIDE":
        at_cap = (prev_tkt.iteration + 1) >= cell.max_rsi_iterations
        if prev_tkt.last_verdict not in REJECT_DECISION_VERDICTS or at_cap:
            raise TicketAuthError(
                "Loop DECIDE->DIAGNOSE non consentito (verdetto non REJECT_TIER* o cap raggiunto)."
            )
        next_iter, reset_iter = next_iter + 1, True
        for k in _ITERATION_EPHEMERAL_KEYS:
            clean_state.pop(k, None)
    frame = RSIReasoningFrame.model_validate(inp.get("reasoning_frame") or inp)
    hyp_hash = hashlib.sha256(canonical_json_bytes(frame.model_dump())).hexdigest()
    tkt = _next_ticket(
        prev_tkt,
        TicketTransitionSpec(
            session_id=prev_tkt.session_id,
            step_seq=prev_tkt.step_seq + 1,
            iteration=next_iter,
            phase="DIAGNOSE",
            cell=cell,
            baseline_sha=prev_tkt.baseline_state_sha256,
            prev_tkt_sha=str(state["active_ticket_sha256"]),
            hyp_sha=hyp_hash,
            reset_iter=reset_iter,
        ),
    )
    raw_tkt, _ = commit_session_ticket(
        root,
        tkt,
        {**clean_state, "reasoning_frame": frame.model_dump()},
        key_path=key_path,
        expected_ticket_sha256=str(state["active_ticket_sha256"]),
    )
    lane_id = state.get("lane_id")
    write_active_session(
        root,
        tkt.session_id,
        "DIAGNOSE",
        False,
        compute_staging_manifest_sha256(root, lane_id=lane_id),
        key_path=key_path,
        lane_id=lane_id,
        conv_id=state.get("conv_id"),
    )
    return TensorRSIStepOutput(
        status="OK",
        step="diagnose",
        phase="DIAGNOSE",
        session_id=tkt.session_id,
        step_seq=tkt.step_seq,
        iteration=tkt.iteration,
        ticket=raw_tkt,
        policy_cell=cell,
        summary=f"Diagnosi registrata ({len(frame.hypotheses)} ipotesi, iter={tkt.iteration}).",
    )


def _maybe_select_portfolio_action(
    cell: PolicyCell, base_s: Optional[MetricSnapshot], scope_files: Any, inp: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    if cell.intent_track != "CODE_TRACK" or ("grid_id" not in inp and "tests_count" not in inp):
        return None
    tests_cnt = int(inp.get("tests_count", base_s.tests_total if base_s else 0))
    contracts_cnt = int(inp.get("contracts_count", max(1, len(scope_files))))
    return select_test_portfolio_action(str(inp.get("grid_id", "G0")), tests_cnt, contracts_cnt)


def _halt_no_allowed_ops(
    root: Path,
    key_path: Optional[Any],
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
    lane_id: Optional[str],
) -> TensorRSIStepOutput:
    tkt_c = _next_ticket(
        prev_tkt,
        TicketTransitionSpec(
            session_id=prev_tkt.session_id,
            step_seq=prev_tkt.step_seq + 1,
            iteration=prev_tkt.iteration,
            phase=prev_tkt.phase,
            cell=cell,
            baseline_sha=prev_tkt.baseline_state_sha256,
            prev_tkt_sha=str(state["active_ticket_sha256"]),
        ),
    )
    commit_session_ticket(
        root,
        tkt_c,
        state,
        key_path=key_path,
        closed=True,
        expected_ticket_sha256=str(state["active_ticket_sha256"]),
    )
    close_active_session(root, session_id=prev_tkt.session_id, key_path=key_path, lane_id=lane_id)
    return TensorRSIStepOutput(
        status="HALT",
        step="propose",
        phase=prev_tkt.phase,
        session_id=prev_tkt.session_id,
        step_seq=tkt_c.step_seq,
        iteration=prev_tkt.iteration,
        policy_cell=cell,
        summary="HALT_CONTEXT_BUDGET: mutazioni bloccate da PolicyCell (Z3/AUDIT_RO).",
    )


def _propose_prior_and_cold_warm(
    ctx: ProposeProposalContext,
) -> Tuple[Any, Optional[Dict[str, Any]]]:
    """Calcola prior signature, test portfolio action e seleziona operatore cold/warm."""
    portfolio_act = _maybe_select_portfolio_action(ctx.cell, ctx.base_s, ctx.scope_files, ctx.inp)
    file_count = max(1, len(ctx.scope_files))
    prior_sig = select_prior_signature(
        sast_critical=ctx.base_s.sast_critical if ctx.base_s else 0,
        tests_failed=ctx.base_s.failed_tests if ctx.base_s else 0,
        k_mut=ctx.base_s.primary.k_mut if ctx.base_s else 1.0,
        c_branch=ctx.base_s.primary.c_branch if ctx.base_s else 1.0,
        acs_zone=ctx.cell.acs_zone,
        file_count=file_count,
        is_doc_track=(ctx.cell.intent_track == "DOC_TRACK"),
    )
    allowed_ops = allowed_operators_for_cell(
        ctx.cell, file_count=file_count, workspace_root=ctx.root
    )
    cw = select_operator_cold_warm(
        ctx.hist,
        allowed_ops,
        prior_sig=prior_sig,
        session_id=ctx.prev_tkt.session_id,
        step_seq=ctx.prev_tkt.step_seq + 1,
        iteration=ctx.prev_tkt.iteration,
        ledger_tail_hash=ctx.tail_h,
        g_hard=ctx.base_s.g_hard if ctx.base_s else 1,
        q_star=ctx.base_s.q_v2 if ctx.base_s else 0.0,
        expected_improvement_k=float(ctx.inp.get("expected_improvement_k", 5.0)),
        elapsed_s=float(ctx.inp.get("elapsed_s", 0.0)),
        max_iters=max(1, ctx.cell.max_rsi_iterations),
        key_path=ctx.key_path,
        workspace_root=ctx.root,
        include_hgm_cmp=True,
    )
    extra_st = {**ctx.state, "cold_warm": cw.model_dump()}
    if portfolio_act:
        extra_st["test_portfolio_action"] = portfolio_act
    return cw, extra_st


def handle_propose(
    root: Path,
    key_path: Optional[Any],
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
    inp: Dict[str, Any],
) -> TensorRSIStepOutput:
    """Gestisce lo step PROPOSE (T2): seleziona operatore cold/warm e committa lo stato."""
    scope_files = (state.get("reasoning_frame") or {}).get("scope_files") or ()
    lane_id = state.get("lane_id")
    allowed_ops = allowed_operators_for_cell(
        cell, file_count=max(1, len(scope_files)), workspace_root=root
    )
    if not allowed_ops:
        return _halt_no_allowed_ops(root, key_path, prev_tkt, state, cell, lane_id)
    clade_id = str(state.get("clade_id", "default"))
    hist, tail_h = read_tensor_ledger_entries(root, cell.intent_track, clade_id)
    raw_base = state.get("baseline_snapshot")
    base_s = MetricSnapshot.model_validate(raw_base) if isinstance(raw_base, dict) else None
    prop_ctx = ProposeProposalContext(
        root=root,
        key_path=key_path,
        prev_tkt=prev_tkt,
        state=state,
        cell=cell,
        inp=inp,
        scope_files=scope_files,
        base_s=base_s,
        hist=hist,
        tail_h=tail_h,
    )
    cw, extra_st = _propose_prior_and_cold_warm(prop_ctx)
    tkt = _next_ticket(
        prev_tkt,
        TicketTransitionSpec(
            session_id=prev_tkt.session_id,
            step_seq=prev_tkt.step_seq + 1,
            iteration=prev_tkt.iteration,
            phase="PROPOSE",
            cell=cell,
            baseline_sha=prev_tkt.baseline_state_sha256,
            prev_tkt_sha=str(state["active_ticket_sha256"]),
            op=cw.selected_operator,
            pred_p=cw.predicted_accept_prob,
            seed_dig=cw.thompson_seed_digest,
        ),
    )
    raw_tkt, _ = commit_session_ticket(
        root,
        tkt,
        extra_st,
        key_path=key_path,
        closed=bool(cw.voi_should_stop),
        expected_ticket_sha256=str(state["active_ticket_sha256"]),
    )
    if cw.voi_should_stop:
        close_active_session(root, session_id=tkt.session_id, key_path=key_path, lane_id=lane_id)
    prefix = "HALT_VOI_EXHAUSTED | " if cw.voi_should_stop else ""
    return TensorRSIStepOutput(
        status="HALT" if cw.voi_should_stop else "OK",
        step="propose",
        phase="PROPOSE",
        session_id=tkt.session_id,
        step_seq=tkt.step_seq,
        iteration=tkt.iteration,
        ticket=raw_tkt,
        policy_cell=cell,
        cold_warm=cw,
        summary=f"{prefix}Regime {cw.regime} (N={cw.n_samples}): operatore {cw.selected_operator}.",
    )


def _handle_abort(
    root: Path,
    key_path: Optional[Any],
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
) -> TensorRSIStepOutput:
    tkt = _next_ticket(
        prev_tkt,
        TicketTransitionSpec(
            session_id=prev_tkt.session_id,
            step_seq=prev_tkt.step_seq + 1,
            iteration=prev_tkt.iteration,
            phase="ABORTED",
            cell=cell,
            baseline_sha=prev_tkt.baseline_state_sha256,
            prev_tkt_sha=str(state["active_ticket_sha256"]),
        ),
    )
    raw_tkt, _ = commit_session_ticket(
        root,
        tkt,
        state,
        key_path=key_path,
        closed=True,
        expected_ticket_sha256=str(state["active_ticket_sha256"]),
    )
    close_active_session(
        root, session_id=prev_tkt.session_id, key_path=key_path, lane_id=state.get("lane_id")
    )
    return TensorRSIStepOutput(
        status="HALT",
        step="abort",
        phase="ABORTED",
        session_id=tkt.session_id,
        step_seq=tkt.step_seq,
        iteration=tkt.iteration,
        ticket=raw_tkt,
        policy_cell=cell,
        summary=f"Sessione {tkt.session_id} interrotta e chiusa (--step abort).",
    )


def _status_from_state_dict(sid: str, st_data: Dict[str, Any]) -> TensorRSIStepOutput:
    cell = PolicyCell.model_validate(st_data["policy_cell"])
    verdict = (st_data.get("pareto_decision") or {}).get("verdict")
    out_st: Literal["CONVERGED_OPTIMAL", "HALT", "OK"]
    if verdict == "CONVERGED_OPTIMAL":
        out_st = "CONVERGED_OPTIMAL"
    elif st_data.get("phase") == "ABORTED":
        out_st = "HALT"
    else:
        out_st = "OK"
    summary = f"Stato sessione {sid}: phase={st_data.get('phase')}, closed={st_data.get('closed')}."
    return TensorRSIStepOutput(
        status=out_st,
        step="status",
        phase=st_data.get("phase", "NONE"),
        session_id=sid,
        step_seq=int(st_data.get("active_step_seq", 0)),
        iteration=int(st_data.get("iteration", 0)),
        policy_cell=cell,
        summary=summary,
    )


def _handle_status_without_ticket(
    root: Path, key_path: Optional[Any], inp: Dict[str, Any]
) -> TensorRSIStepOutput:
    lane_id = _normalize_lane_opt(inp.get("lane_id"))
    active = read_verified_active_session(
        root, key_path=key_path, allow_expired=True, lane_id=lane_id
    )
    sid = str((active or {}).get("session_id") or inp.get("session_id") or "").strip()
    if sid:
        st_path = resolve_tensor_state_path(root, sid)
        with tensor_named_mutex(f"Local\\NK_TensorRSI_{repo_hash12(root)}"):
            if st_path.is_file():
                st_data = strict_json_loads(st_path.read_text(encoding="utf-8"))
                return _status_from_state_dict(sid, st_data)
    return TensorRSIStepOutput(
        status="HALT",
        step="status",
        phase="NONE",
        session_id=sid or "NONE",
        step_seq=0,
        iteration=0,
        policy_cell=build_policy_cell(root, "CONTROL"),
        summary="Nessuna sessione Tensor-RSI attiva in ACTIVE.json.",
    )


__all__ = [
    "IntakeCommitContext",
    "ProposeProposalContext",
    "TicketTransitionSpec",
    "_EMPTY_SHA256",
    "_ITERATION_EPHEMERAL_KEYS",
    "_carry_field",
    "_claim_and_commit_intake",
    "_format_adr_clade",
    "_halt_no_allowed_ops",
    "_handle_abort",
    "_handle_status_without_ticket",
    "_maybe_select_portfolio_action",
    "_merge_v4_meta",
    "_next_ticket",
    "_propose_prior_and_cold_warm",
    "_status_from_state_dict",
    "handle_diagnose",
    "handle_intake",
    "handle_propose",
]
