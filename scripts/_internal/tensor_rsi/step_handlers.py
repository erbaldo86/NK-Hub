# -*- coding: utf-8 -*-
"""Handler FSM T0..T7 separati con supporto multi-lane e claim atomico slot (BS-04)."""

from __future__ import annotations

import hashlib, secrets, time, uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple
from _internal.nk_common.commit_train_store import read_commit_train_head
from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.rsi_convergence_engine.lane_audit_helpers import verify_external_report_hmac
from _internal.tensor_rsi.cold_warm_bandit import NoveltyGate, check_conservation_invariants, select_operator_cold_warm, select_prior_signature, select_test_portfolio_action
from _internal.tensor_rsi.config_loader import resolve_profile_for_track
from _internal.tensor_rsi.gate_mapper import append_tensor_ledger_entry, claim_active_session_slot, close_active_session, map_gates, read_tensor_ledger_entries, write_active_session  # noqa: F401
from _internal.tensor_rsi.materializer import commit_accepted_candidate, compute_staging_manifest_sha256, materialize_and_evaluate  # noqa: F401
from _internal.tensor_rsi.oracle_bridge import append_v1_telemetry_projection, evaluate_ecosystem_ro
from _internal.tensor_rsi.pareto_gate import evaluate_pareto_decision
from _internal.tensor_rsi.policy_tensor import allowed_operators_for_cell, build_policy_cell
from _internal.tensor_rsi.rsi_v4_gates import compute_intake_halt_and_reason, compute_next_stall_count, evaluate_intake_gate_1, evaluate_intra_wave_gate_2, evaluate_rsi_gate_3_post_mission, extract_conv_id_from_input, record_reflexion_lazy, should_record_reflexion_v4
from _internal.tensor_rsi.schemas import (
    DecisionVerdictLiteral, MacroOperatorLiteral, MetricSnapshot, ParetoDecisionResult,
    PhaseLiteral, PolicyCell, REJECT_DECISION_VERDICTS, RSIReasoningFrame,
    TensorRSIStateTicket, TensorRSIStepOutput,
)
from _internal.tensor_rsi.ticket_auth import TicketAuthError, canonical_json_bytes, commit_session_ticket, strict_json_loads
from _internal.vibe_sprint_router.intent_track_classifier import classify_intent_track
from rsi_convergence_engine import RSIConvergenceEngine

_VALID_TRACKS = ("IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC")
_ITERATION_EPHEMERAL_KEYS = ("pareto_decision", "candidate_snapshot", "gate_status", "candidate_id", "cold_warm", "materializer_info", "escalated_model")

def _next_ticket(
    prev: Optional[TensorRSIStateTicket], *, session_id: str, step_seq: int, iteration: int,
    phase: PhaseLiteral, cell: PolicyCell, baseline_sha: str, prev_tkt_sha: str,
    hyp_sha: str = "0" * 64, op: Optional[MacroOperatorLiteral] = None,
    pred_p: Optional[float] = None, seed_dig: Optional[str] = None,
    verdict: Optional[DecisionVerdictLiteral] = None, stg_sha: Optional[str] = None, reset_iter: bool = False,
) -> TensorRSIStateTicket:
    keep = prev is not None and not reset_iter
    return TensorRSIStateTicket(
        session_id=session_id, step_seq=step_seq, iteration=iteration, phase=phase,
        intent_track=cell.intent_track, classified_track=cell.classified_track, policy_cell_hash=cell.policy_cell_hash,
        baseline_state_sha256=baseline_sha, hypothesis_hash_sha256=hyp_sha if prev is None or hyp_sha != "0" * 64 else prev.hypothesis_hash_sha256,
        selected_operator=op if op is not None else (prev.selected_operator if keep else None),
        predicted_accept_prob=pred_p if pred_p is not None else (prev.predicted_accept_prob if keep else None),
        thompson_seed_digest=seed_dig if seed_dig is not None else (prev.thompson_seed_digest if keep else None),
        last_verdict=verdict if verdict is not None else (prev.last_verdict if keep else None),
        staging_manifest_sha256=stg_sha if stg_sha is not None else (prev.staging_manifest_sha256 if keep else None),
        prev_ticket_sha256=prev_tkt_sha, issued_at=int(time.time()), nonce_hex=secrets.token_hex(16),
    )

def _resolve_lane_id(raw: Any) -> Optional[str]:
    return validate_lane_id(str(raw)) if (raw is not None and str(raw).strip()) else None

def _confine_target_files(root: Path, raw_files: Any) -> List[Path]:
    root_res, confined = root.resolve(), []
    for rel in (raw_files or ()):
        rel_str = str(rel or "").strip()
        if not rel_str or Path(rel_str).is_absolute():
            raise TicketAuthError(f"target_files fuori confine workspace: {rel!r}")
        cand = root_res / rel_str
        if cand.is_symlink() or not cand.resolve().is_relative_to(root_res):
            raise TicketAuthError(f"target_files traversal o symlink vietato: {rel!r}")
        confined.append(cand.resolve())
    return confined

def _verify_strict_external_reports(root: Path, inp: Dict[str, Any]) -> None:
    if inp.get("test_report") is not None:
        raise TicketAuthError("TIER_B_STRICT_BLOCKED: test_report iniettato vietato in modalita tier_b_strict.")
    for domain, raw_rep in (("dast", inp.get("dast_report")), ("sast", inp.get("sast_report")), ("mut", inp.get("mutation_report")), ("cov", inp.get("coverage_report"))):
        if raw_rep is None:
            continue
        from_file = isinstance(raw_rep, (str, Path))
        if from_file:
            rp = Path(raw_rep)
            if is_reparse_entry(rp) or not rp.is_file():
                raise TicketAuthError(f"TIER_B_STRICT_HMAC_ERROR: report {domain} assente o reparse: {rp}")
            try:
                payload = strict_json_loads(rp.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                raise TicketAuthError(f"TIER_B_STRICT_HMAC_ERROR: report {domain} illeggibile: {exc}") from exc
        else:
            payload = raw_rep
        if not isinstance(payload, dict):
            raise TicketAuthError(f"TIER_B_STRICT_HMAC_ERROR: report {domain} deve essere dict JSON.")
        if err := verify_external_report_hmac(domain, payload, root, from_file=from_file, require_hmac=True, require_hmac_in_memory=True):
            raise TicketAuthError(f"TIER_B_STRICT_HMAC_ERROR: {err}")

def _build_eval_ro_kwargs(
    root: Path, cell: PolicyCell, inp: Dict[str, Any], lane_id: Optional[str], staging_dir: Optional[Path], tier_b_strict: bool,
) -> Dict[str, Any]:
    ro_kw: Dict[str, Any] = {
        "profile": resolve_profile_for_track(cell.classified_track, root), "intent_track": cell.intent_track,
        "run_pytest": bool(inp.get("run_pytest", False)), "strict_verify": bool(tier_b_strict or inp.get("strict_verify", False)),
        "benchmark_suite": inp.get("benchmark_suite"), "sast_report": inp.get("sast_report"),
        "test_report": None if tier_b_strict else inp.get("test_report"),
        "dast_report": inp.get("dast_report"), "mutation_report": inp.get("mutation_report"), "coverage_report": inp.get("coverage_report"),
        "allowed_files": inp.get("allowed_files"),
        "loc_delta": (int(inp["loc_delta"]) if inp.get("loc_delta") is not None else -1),
        "assert_count": (int(inp["assert_count"]) if inp.get("assert_count") is not None else -1),
        "doc_link_count": (int(inp["doc_link_count"]) if inp.get("doc_link_count") is not None else -1),
        "lane_id": lane_id, "staging_dir": staging_dir,
    }
    if inp.get("with_coverage"):
        ro_kw["with_coverage"] = True
    if tier_b_strict:
        _verify_strict_external_reports(root, inp)
        ro_kw["allow_injected_test_report"] = False
    return ro_kw

def _eval_ro_from_input(root: Path, cell: PolicyCell, inp: Dict[str, Any], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, tier_b_strict: bool = False) -> Tuple[MetricSnapshot, bool]:
    snap, raw_res = evaluate_ecosystem_ro(root, **_build_eval_ro_kwargs(root, cell, inp, lane_id, staging_dir, bool(tier_b_strict)))
    ast_ok = snap.sast_critical == 0 and snap.contract_violations == 0 and snap.invalid_json == 0 and snap.mojibake == 0
    if isinstance(raw_res, dict) and isinstance(raw_res.get("checks"), dict):
        qd_chk = raw_res["checks"].get("quality_diff_and_frontend") or {}
        if isinstance(qd_chk, dict) and qd_chk.get("passed") is False:
            ast_ok = False
    return snap, ast_ok

def _resolve_intake_track(inp: Dict[str, Any]) -> str:
    if "classified_track" in inp and inp["classified_track"] is not None:
        track = str(inp["classified_track"]).strip()
        if track not in _VALID_TRACKS:
            raise TicketAuthError(f"classified_track non valido: {track!r}")
        return track
    return classify_intent_track(str(inp.get("prompt", "Miglioramento codice staging")))

def _resolve_intake_baseline(root: Path, cell: PolicyCell, inp: Dict[str, Any], halted: bool, baseline_snapshot: Optional[MetricSnapshot], lane_id: Optional[str] = None) -> Optional[MetricSnapshot]:
    if baseline_snapshot is not None:
        return baseline_snapshot if isinstance(baseline_snapshot, MetricSnapshot) else MetricSnapshot.model_validate(baseline_snapshot)
    return None if halted else _eval_ro_from_input(root, cell, inp, lane_id=lane_id)[0]

def _merge_v4_meta(extra_state: Dict[str, Any], inp: Dict[str, Any]) -> Dict[str, Any]:
    for mk in ("mission_id", "wave_id"):
        if inp.get(mk):
            extra_state[mk] = str(inp[mk]).strip()
    if inp.get("record_reflexion"):
        extra_state["record_reflexion"] = True
    return extra_state

def _claim_and_commit_intake(
    root: Path, key_path: Optional[Any], cell: PolicyCell, sid: str, norm_lane: Optional[str],
    stg_sha: str, base_sha: str, halted: bool, inp: Dict[str, Any], baseline_snapshot: Optional[MetricSnapshot],
    *, g1: Any, conv_id: Optional[str],
) -> Dict[str, Any]:
    claim_active_session_slot(
        root, sid, lane_id=norm_lane, phase="INTAKE", accepted=False,
        staging_manifest_sha256=stg_sha, key_path=key_path, write_file=not halted, conv_id=conv_id,
    )
    try:
        base_snap = _resolve_intake_baseline(root, cell, inp, halted, baseline_snapshot, lane_id=norm_lane)
        tkt = _next_ticket(None, session_id=sid, step_seq=1, iteration=0, phase="INTAKE", cell=cell, baseline_sha=base_sha, prev_tkt_sha="0" * 64)
        extra_state = _merge_v4_meta({
            "policy_cell": cell.model_dump(), "clade_id": str(inp.get("clade_id", "default")),
            "lane_id": norm_lane, "base_repo_seq": int(read_commit_train_head(root, verify_hmac=False).get("seq", 0)),
            "baseline_snapshot": base_snap.model_dump() if base_snap else None, "seen_novelty": [],
            "rsi_gate_stage": g1.stage, "rsi_gate_1_verdict": g1.model_dump(),
            **({"conv_id": conv_id} if conv_id else {}),
            **({"record_reflexion": False} if inp.get("record_reflexion") is False else {}),
        }, inp)
        raw_tkt, _ = commit_session_ticket(root, tkt, extra_state, key_path=key_path, closed=bool(halted))
        return raw_tkt
    except Exception:
        if not halted:
            close_active_session(root, session_id=sid, key_path=key_path, lane_id=norm_lane)
        raise

def handle_intake(root: Path, key_path: Optional[Any], inp: Dict[str, Any], *, baseline_snapshot: Optional[MetricSnapshot] = None) -> TensorRSIStepOutput:
    norm_lane = _resolve_lane_id(inp.get("lane_id"))
    conv_id = extract_conv_id_from_input(inp)
    cell = build_policy_cell(root, _resolve_intake_track(inp), model_tier=inp.get("model_tier"), acs_zone=inp.get("acs_zone"), conversation_id=conv_id, is_micro=bool(inp.get("is_micro", False)), tokens_override=inp.get("tokens"), steps_override=inp.get("steps"))  # type: ignore[arg-type]
    sid = str(inp.get("session_id") or f"TRSI-{int(time.time())}-{uuid.uuid4().hex[:6]}")
    target_files = _confine_target_files(root, inp.get("target_files"))
    stg_sha = compute_staging_manifest_sha256(root, lane_id=norm_lane)
    base_sha = RSIConvergenceEngine.compute_files_state_hash(target_files) if target_files else stg_sha
    g1 = evaluate_intake_gate_1(root, cell, inp)
    halted, reason = compute_intake_halt_and_reason(cell, g1)
    raw_tkt = _claim_and_commit_intake(root, key_path, cell, sid, norm_lane, stg_sha, base_sha, halted, inp, baseline_snapshot, g1=g1, conv_id=conv_id)
    return TensorRSIStepOutput(status="HALT" if halted else "OK", step="intake", phase="INTAKE", session_id=sid, step_seq=1, iteration=0, ticket=raw_tkt, policy_cell=cell, summary=f"Intake {reason} {cell.classified_track} ({cell.model_tier}/{cell.acs_zone}, max_iter={cell.max_rsi_iterations}).")

def handle_diagnose(root: Path, key_path: Optional[Any], prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell, inp: Dict[str, Any]) -> TensorRSIStepOutput:
    next_iter, clean_state, reset_iter = prev_tkt.iteration, dict(state), False
    if prev_tkt.phase == "DECIDE":
        if prev_tkt.last_verdict not in REJECT_DECISION_VERDICTS or (prev_tkt.iteration + 1) >= cell.max_rsi_iterations:
            raise TicketAuthError("Loop DECIDE->DIAGNOSE non consentito (verdetto non REJECT_TIER* o cap iterazioni raggiunto).")
        next_iter, reset_iter = next_iter + 1, True
        for k in _ITERATION_EPHEMERAL_KEYS:
            clean_state.pop(k, None)
    frame = RSIReasoningFrame.model_validate(inp.get("reasoning_frame") or inp)
    hyp_hash = hashlib.sha256(canonical_json_bytes(frame.model_dump())).hexdigest()
    tkt = _next_ticket(prev_tkt, session_id=prev_tkt.session_id, step_seq=prev_tkt.step_seq + 1, iteration=next_iter, phase="DIAGNOSE", cell=cell, baseline_sha=prev_tkt.baseline_state_sha256, prev_tkt_sha=str(state["active_ticket_sha256"]), hyp_sha=hyp_hash, reset_iter=reset_iter)
    raw_tkt, _ = commit_session_ticket(root, tkt, {**clean_state, "reasoning_frame": frame.model_dump()}, key_path=key_path, expected_ticket_sha256=str(state["active_ticket_sha256"]))
    lane_id = state.get("lane_id")
    write_active_session(root, tkt.session_id, "DIAGNOSE", False, compute_staging_manifest_sha256(root, lane_id=lane_id), key_path=key_path, lane_id=lane_id, conv_id=state.get("conv_id"))
    return TensorRSIStepOutput(status="OK", step="diagnose", phase="DIAGNOSE", session_id=tkt.session_id, step_seq=tkt.step_seq, iteration=tkt.iteration, ticket=raw_tkt, policy_cell=cell, summary=f"Diagnosi registrata ({len(frame.hypotheses)} ipotesi, iter={tkt.iteration}).")

def _maybe_select_portfolio_action(
    cell: PolicyCell, base_s: Optional[MetricSnapshot], scope_files: Any, inp: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    if cell.intent_track != "CODE_TRACK" or ("grid_id" not in inp and "tests_count" not in inp):
        return None
    return select_test_portfolio_action(
        str(inp.get("grid_id", "G0")), int(inp.get("tests_count", base_s.tests_total if base_s else 0)), int(inp.get("contracts_count", max(1, len(scope_files)))),
    )

def _halt_no_allowed_ops(
    root: Path, key_path: Optional[Any], prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell, lane_id: Optional[str],
) -> TensorRSIStepOutput:
    tkt_c = _next_ticket(prev_tkt, session_id=prev_tkt.session_id, step_seq=prev_tkt.step_seq + 1, iteration=prev_tkt.iteration, phase=prev_tkt.phase, cell=cell, baseline_sha=prev_tkt.baseline_state_sha256, prev_tkt_sha=str(state["active_ticket_sha256"]))
    commit_session_ticket(root, tkt_c, state, key_path=key_path, closed=True, expected_ticket_sha256=str(state["active_ticket_sha256"]))
    close_active_session(root, session_id=prev_tkt.session_id, key_path=key_path, lane_id=lane_id)
    return TensorRSIStepOutput(status="HALT", step="propose", phase=prev_tkt.phase, session_id=prev_tkt.session_id, step_seq=tkt_c.step_seq, iteration=prev_tkt.iteration, policy_cell=cell, summary="HALT_CONTEXT_BUDGET: mutazioni bloccate da PolicyCell (Z3/AUDIT_RO).")

def _propose_prior_and_cold_warm(
    root: Path, key_path: Optional[Any], prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell, inp: Dict[str, Any],
    scope_files: Sequence[Any], base_s: Optional[MetricSnapshot], hist: Sequence[Any], tail_h: str,
) -> Tuple[Any, Optional[Dict[str, Any]]]:
    portfolio_act = _maybe_select_portfolio_action(cell, base_s, scope_files, inp)
    prior_sig = select_prior_signature(
        sast_critical=base_s.sast_critical if base_s else 0, tests_failed=base_s.failed_tests if base_s else 0,
        k_mut=base_s.primary.k_mut if base_s else 1.0, c_branch=base_s.primary.c_branch if base_s else 1.0,
        acs_zone=cell.acs_zone, file_count=max(1, len(scope_files)), is_doc_track=(cell.intent_track == "DOC_TRACK"),
    )
    allowed_ops = allowed_operators_for_cell(cell, file_count=max(1, len(scope_files)), workspace_root=root)
    cw = select_operator_cold_warm(
        hist, allowed_ops, prior_sig=prior_sig, session_id=prev_tkt.session_id, step_seq=prev_tkt.step_seq + 1,
        iteration=prev_tkt.iteration, ledger_tail_hash=tail_h, g_hard=base_s.g_hard if base_s else 1,
        q_star=base_s.q_v2 if base_s else 0.0, expected_improvement_k=float(inp.get("expected_improvement_k", 5.0)),
        elapsed_s=float(inp.get("elapsed_s", 0.0)), max_iters=max(1, cell.max_rsi_iterations), key_path=key_path, workspace_root=root, include_hgm_cmp=True,
    )
    extra_st = {**state, "cold_warm": cw.model_dump(), **({"test_portfolio_action": portfolio_act} if portfolio_act else {})}
    return cw, extra_st

def handle_propose(root: Path, key_path: Optional[Any], prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell, inp: Dict[str, Any]) -> TensorRSIStepOutput:
    scope_files = (state.get("reasoning_frame") or {}).get("scope_files") or ()
    lane_id = state.get("lane_id")
    allowed_ops = allowed_operators_for_cell(cell, file_count=max(1, len(scope_files)), workspace_root=root)
    if not allowed_ops:
        return _halt_no_allowed_ops(root, key_path, prev_tkt, state, cell, lane_id)
    hist, tail_h = read_tensor_ledger_entries(root, cell.intent_track, str(state.get("clade_id", "default")))
    base_s = MetricSnapshot.model_validate(state["baseline_snapshot"]) if isinstance(state.get("baseline_snapshot"), dict) else None
    cw, extra_st = _propose_prior_and_cold_warm(root, key_path, prev_tkt, state, cell, inp, scope_files, base_s, hist, tail_h)
    tkt = _next_ticket(prev_tkt, session_id=prev_tkt.session_id, step_seq=prev_tkt.step_seq + 1, iteration=prev_tkt.iteration, phase="PROPOSE", cell=cell, baseline_sha=prev_tkt.baseline_state_sha256, prev_tkt_sha=str(state["active_ticket_sha256"]), op=cw.selected_operator, pred_p=cw.predicted_accept_prob, seed_dig=cw.thompson_seed_digest)
    raw_tkt, _ = commit_session_ticket(root, tkt, extra_st, key_path=key_path, closed=bool(cw.voi_should_stop), expected_ticket_sha256=str(state["active_ticket_sha256"]))
    if cw.voi_should_stop:
        close_active_session(root, session_id=tkt.session_id, key_path=key_path, lane_id=lane_id)
    prefix = "HALT_VOI_EXHAUSTED | " if cw.voi_should_stop else ""
    return TensorRSIStepOutput(status="HALT" if cw.voi_should_stop else "OK", step="propose", phase="PROPOSE", session_id=tkt.session_id, step_seq=tkt.step_seq, iteration=tkt.iteration, ticket=raw_tkt, policy_cell=cell, cold_warm=cw, summary=f"{prefix}Regime {cw.regime} (N={cw.n_samples}): operatore {cw.selected_operator}.")

def _resolve_eval_tier_b_strict(tier_b_strict: bool, inp: Dict[str, Any], candidate_snapshot: Optional[MetricSnapshot]) -> bool:
    eff_strict = bool(tier_b_strict or inp.get("tier_b_strict", False))
    if eff_strict and candidate_snapshot is not None:
        raise TicketAuthError("TIER_B_STRICT_BLOCKED: candidate_snapshot iniettato vietato in modalita tier_b_strict.")
    return eff_strict

def _assert_decide_tier_b_strict(tier_b_strict: bool, inp: Dict[str, Any], state: Dict[str, Any]) -> bool:
    eff_strict = bool(tier_b_strict or inp.get("tier_b_strict", False) or state.get("tier_b_strict", False))
    if eff_strict and not state.get("tier_b_strict"):
        raise TicketAuthError("TIER_B_STRICT_REQUIRED: handle_evaluate deve essere eseguito con tier_b_strict=True.")
    return eff_strict

def _eval_step_status(g2_passed: bool) -> Literal["OK", "HALT"]:
    return "OK" if g2_passed else "HALT"


def _apply_gate2_block(pareto: ParetoDecisionResult, state: Dict[str, Any]) -> ParetoDecisionResult:
    g2_raw = state.get("rsi_gate_2_verdict")
    if isinstance(g2_raw, dict) and g2_raw.get("passed") is False:
        return ParetoDecisionResult(verdict="REJECT_TIER0_HARD_GATE", accepted=False, tier_stopped_at=0, directional_projection=0.0, min_effect=pareto.min_effect, delta_secondary=pareto.delta_secondary, band_violations=("RSI_GATE_2_BLOCKED",), rationale=f"Gate 2 Intra-Wave bloccato ({g2_raw.get('action', 'TARGETED_REPLAN')})")
    return pareto


def handle_evaluate(root: Path, key_path: Optional[Any], prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell, inp: Dict[str, Any], *, candidate_snapshot: Optional[MetricSnapshot] = None, tier_b_strict: bool = False) -> TensorRSIStepOutput:
    eff_strict = _resolve_eval_tier_b_strict(tier_b_strict, inp, candidate_snapshot)
    seen_nov = list(state.get("seen_novelty") or [])
    if isinstance(files_map := inp.get("files_map"), dict) and files_map:
        is_nov, fp = NoveltyGate(seen_nov).is_novel({str(k): str(v) for k, v in files_map.items()})
        if not is_nov:
            raise TicketAuthError(f"Patch duplicata scartata da NoveltyGate ({fp[:12]}).")
        seen_nov.append(fp)
    cand_id, lane_id = str(inp.get("candidate_id") or "").strip() or None, state.get("lane_id")
    def _do_eval(staging_dir: Optional[Path] = None) -> Tuple[MetricSnapshot, bool]:
        if candidate_snapshot is not None:
            s_obj = candidate_snapshot if isinstance(candidate_snapshot, MetricSnapshot) else MetricSnapshot.model_validate(candidate_snapshot)
            return s_obj, (s_obj.sast_critical == 0 and s_obj.contract_violations == 0)
        return _eval_ro_from_input(root, cell, inp, lane_id=lane_id, staging_dir=staging_dir, tier_b_strict=eff_strict)
    (snap, ast_ok), stg_sha, mat_info = materialize_and_evaluate(root, prev_tkt.session_id, cand_id, _do_eval, lane_id=lane_id)
    frame = RSIReasoningFrame.model_validate(state["reasoning_frame"]) if state.get("reasoning_frame") else None
    gates = map_gates(snap, reasoning_frame=frame, ast_ok=ast_ok, workspace_root=root)
    g2, esc_model = evaluate_intra_wave_gate_2(root, state, inp, snap.sast_critical)
    tkt = _next_ticket(prev_tkt, session_id=prev_tkt.session_id, step_seq=prev_tkt.step_seq + 1, iteration=prev_tkt.iteration, phase="EVALUATE", cell=cell, baseline_sha=prev_tkt.baseline_state_sha256, prev_tkt_sha=str(state["active_ticket_sha256"]), stg_sha=stg_sha)
    next_st = {**state, "seen_novelty": seen_nov, "candidate_id": cand_id, "ast_ok": ast_ok, "tier_b_strict": eff_strict, "candidate_snapshot": snap.model_dump(), "gate_status": gates.model_dump(), "materializer_info": mat_info, "rsi_gate_stage": g2.stage, "rsi_gate_2_verdict": g2.model_dump(), **({"escalated_model": esc_model} if esc_model else {})}
    raw_tkt, _ = commit_session_ticket(root, tkt, next_st, key_path=key_path, expected_ticket_sha256=str(state["active_ticket_sha256"]))
    return TensorRSIStepOutput(status=_eval_step_status(g2.passed), step="evaluate", phase="EVALUATE", session_id=tkt.session_id, step_seq=tkt.step_seq, iteration=tkt.iteration, ticket=raw_tkt, policy_cell=cell, gate_status=gates, summary=f"Evaluate g_hard={snap.g_hard}, q_v2={snap.q_v2}, gate={gates.last_cold_review_gate}.")

def _is_strict_verified(accepted: bool, eff_strict: bool) -> bool:
    return bool(accepted and eff_strict)

def _can_reduce_in_decide(eff_strict: bool, inp: Dict[str, Any]) -> bool:
    return (not eff_strict) and bool(inp.get("approved_reduction", False))

def handle_decide(root: Path, key_path: Optional[Any], prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell, inp: Dict[str, Any], toctou_fn: Any, commit_fn: Any, *, tier_b_strict: bool = False) -> TensorRSIStepOutput:
    eff_strict = _assert_decide_tier_b_strict(tier_b_strict, inp, state)
    raw_base = state.get("baseline_snapshot")
    if not isinstance(raw_base, dict):
        raise TicketAuthError("MISSING_BASELINE_SNAPSHOT: baseline_snapshot assente nello stato sessione.")
    cand, base, lane_id = MetricSnapshot.model_validate(state["candidate_snapshot"]), MetricSnapshot.model_validate(raw_base), state.get("lane_id")
    stg_sha = toctou_fn(root, prev_tkt, state)
    base_c = {"tests_total": base.tests_total, "assert_count": base.assert_count, "doc_link_count": base.doc_link_count, "skill_count": base.skill_count}
    curr_c = {"tests_total": cand.tests_total, "assert_count": cand.assert_count, "doc_link_count": cand.doc_link_count, "skill_count": cand.skill_count}
    cons_ok, dropped = check_conservation_invariants(base_c, curr_c, approved_reduction=_can_reduce_in_decide(eff_strict, inp))
    pareto = _apply_gate2_block(evaluate_pareto_decision(base, cand, cell.classified_track, workspace_root=root), state)
    if not cons_ok and pareto.accepted:
        pareto = ParetoDecisionResult(verdict="REJECT_TIER0_HARD_GATE", accepted=False, tier_stopped_at=0, directional_projection=0.0, min_effect=pareto.min_effect, delta_secondary=pareto.delta_secondary, band_violations=dropped, rationale=f"Violazione conservazione: {dropped}")
    if pareto.accepted and state.get("candidate_id"):
        stg_sha = commit_fn(root, prev_tkt, state, stg_sha)
    frame = RSIReasoningFrame.model_validate(state["reasoning_frame"]) if state.get("reasoning_frame") else None
    gates = map_gates(cand, reasoning_frame=frame, pareto=pareto, conservation_ok=cons_ok, tier1_ok=(pareto.verdict != "REJECT_TIER1_REGRESSION"), ast_ok=state.get("ast_ok"), workspace_root=root)
    next_stall = compute_next_stall_count(state, pareto.accepted)
    tkt = _next_ticket(prev_tkt, session_id=prev_tkt.session_id, step_seq=prev_tkt.step_seq + 1, iteration=prev_tkt.iteration, phase="DECIDE", cell=cell, baseline_sha=prev_tkt.baseline_state_sha256, prev_tkt_sha=str(state["active_ticket_sha256"]), verdict=pareto.verdict, stg_sha=stg_sha)
    raw_tkt, _ = commit_session_ticket(root, tkt, {**state, "pareto_decision": pareto.model_dump(), "gate_status": gates.model_dump(), "stall_count": next_stall}, key_path=key_path, expected_ticket_sha256=str(state["active_ticket_sha256"]))
    write_active_session(root, prev_tkt.session_id, "DECIDE", pareto.accepted, stg_sha, key_path=key_path, lane_id=lane_id, strict_verified=_is_strict_verified(pareto.accepted, eff_strict), conv_id=state.get("conv_id"))
    out_status = "HALT" if pareto.verdict == "HALT_EPISTEMIC_CONFLICT" else ("CONVERGED_OPTIMAL" if pareto.verdict == "CONVERGED_OPTIMAL" else ("OK" if pareto.accepted else "REJECT"))
    return TensorRSIStepOutput(status=out_status, step="decide", phase="DECIDE", session_id=tkt.session_id, step_seq=tkt.step_seq, iteration=tkt.iteration, ticket=raw_tkt, policy_cell=cell, pareto_decision=pareto, gate_status=gates, summary=pareto.rationale)

def _finalize_v4_record_hooks(root: Path, prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell, pareto: ParetoDecisionResult) -> Dict[str, Any]:
    hist, _ = read_tensor_ledger_entries(root, cell.intent_track, str(state.get("clade_id", "default")))
    g3 = evaluate_rsi_gate_3_post_mission([*hist, {"accepted": pareto.accepted}], accepted=pareto.accepted, workspace_root=root)
    next_state = {**state, "rsi_gate_stage": g3.stage, "clade_cmp_score": g3.cmp_score}
    if should_record_reflexion_v4(root, state, pareto.accepted):
        rx = record_reflexion_lazy(root, session_id=prev_tkt.session_id, verdict=pareto.verdict, rationale=pareto.rationale, operator=str(prev_tkt.selected_operator or ""), clade_id=str(state.get("clade_id", "default")), mission_id=(str(state["mission_id"]) if state.get("mission_id") else None), workspace_root=root)
        next_state["reflexion_note"] = f"{rx.get('domain')}:recorded={rx.get('recorded')}"[:240]
    return next_state

def handle_record(root: Path, key_path: Optional[Any], prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], cell: PolicyCell) -> TensorRSIStepOutput:
    raw_base = state.get("baseline_snapshot")
    if not isinstance(raw_base, dict):
        raise TicketAuthError("MISSING_BASELINE_SNAPSHOT: baseline_snapshot assente nello stato sessione.")
    pareto = ParetoDecisionResult.model_validate(state["pareto_decision"])
    cand, base = MetricSnapshot.model_validate(state["candidate_snapshot"]), MetricSnapshot.model_validate(raw_base)
    rec_state = _finalize_v4_record_hooks(root, prev_tkt, state, cell, pareto)
    tkt = _next_ticket(prev_tkt, session_id=prev_tkt.session_id, step_seq=prev_tkt.step_seq + 1, iteration=prev_tkt.iteration, phase="RECORDED", cell=cell, baseline_sha=prev_tkt.baseline_state_sha256, prev_tkt_sha=str(state["active_ticket_sha256"]), verdict=pareto.verdict)
    raw_tkt, _ = commit_session_ticket(root, tkt, rec_state, key_path=key_path, closed=True, expected_ticket_sha256=str(state["active_ticket_sha256"]))
    append_tensor_ledger_entry(root, rec_state, prev_tkt, cell, pareto, cand, base)
    append_v1_telemetry_projection(root, cand, prev_tkt, cell, pareto)
    close_active_session(root, session_id=prev_tkt.session_id, key_path=key_path, lane_id=state.get("lane_id"))
    return TensorRSIStepOutput(status="CONVERGED_OPTIMAL" if pareto.verdict == "CONVERGED_OPTIMAL" else "OK", step="record", phase="RECORDED", session_id=tkt.session_id, step_seq=tkt.step_seq, iteration=tkt.iteration, ticket=raw_tkt, policy_cell=cell, pareto_decision=pareto, summary=f"Record salvato in ledger/telemetria ({pareto.verdict}).")
