# [ROLE]: Tensor-RSI strict external report verification, RO eval, and gate/TOCTOU helpers.
"""Verifica report esterni strict HMAC, valutazione RO DOM-04, gate Tier-B/G2, TOCTOU e hook v4."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.paths import validate_lane_id
from _internal.rsi_convergence_engine.profiles import verify_external_report_hmac
from _internal.tensor_rsi import (
    TicketAuthError,
    evaluate_rsi_gate_3_post_mission,
    strict_json_loads,
)
from _internal.tensor_rsi.intent_classifier import classify_intent_track
from _internal.tensor_rsi.materializer import (
    commit_accepted_candidate,
    compute_staging_manifest_sha256,
    read_tensor_ledger_entries,
)
from _internal.tensor_rsi.oracle_bridge import (
    evaluate_ecosystem_ro,
    record_reflexion_lazy,
    should_record_reflexion_v4,
)
from _internal.tensor_rsi.schemas import (
    DecisionVerdictLiteral,
    MetricSnapshot,
    ParetoDecisionResult,
    PolicyCell,
    TensorRSIStateTicket,
    resolve_profile_for_track,
)

_UNTRUSTED_SNAPSHOT_KEYS = ("baseline_snapshot", "candidate_snapshot")
_VALID_TRACKS = ("IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC")
_EXTERNAL_REPORT_DOMAINS: Tuple[Tuple[str, str], ...] = (
    ("dast", "dast_report"),
    ("sast", "sast_report"),
    ("mut", "mutation_report"),
    ("cov", "coverage_report"),
)


def _resolve_lane_id(raw: Any) -> Optional[str]:
    if raw is not None and str(raw).strip():
        return validate_lane_id(str(raw))
    return None


def _normalize_lane_opt(lane_id: Optional[str]) -> Optional[str]:
    if lane_id is None or not str(lane_id).strip():
        return None
    return validate_lane_id(lane_id)


def _merge_lane_input(inp: Dict[str, Any], lane_id: Optional[str]) -> Dict[str, Any]:
    if lane_id is not None and "lane_id" not in inp:
        return {**inp, "lane_id": lane_id}
    return inp


def _assert_no_untrusted_snapshots(inp: Dict[str, Any]) -> None:
    if any(k in inp for k in _UNTRUSTED_SNAPSHOT_KEYS):
        raise TicketAuthError(
            "ORACLE_BYPASS_BLOCKED: baseline_snapshot/candidate_snapshot vietati nel payload JSON."
        )


def _confine_target_files(root: Path, raw_files: Any) -> List[Path]:
    root_res = root.resolve()
    confined: List[Path] = []
    for rel in raw_files or ():
        rel_str = str(rel or "").strip()
        if not rel_str or Path(rel_str).is_absolute():
            raise TicketAuthError(f"target_files fuori confine workspace: {rel!r}")
        cand = root_res / rel_str
        if cand.is_symlink() or not cand.resolve().is_relative_to(root_res):
            raise TicketAuthError(f"target_files traversal o symlink vietato: {rel!r}")
        confined.append(cand.resolve())
    return confined


def _resolve_intake_track(inp: Dict[str, Any]) -> str:
    if "classified_track" in inp and inp["classified_track"] is not None:
        track = str(inp["classified_track"]).strip()
        if track not in _VALID_TRACKS:
            raise TicketAuthError(f"classified_track non valido: {track!r}")
        return track
    return classify_intent_track(str(inp.get("prompt", "Miglioramento codice staging")))


def _load_cli_input(raw_input: Optional[str]) -> Dict[str, Any]:
    if not raw_input:
        return {}
    s = str(raw_input).strip()
    raw_txt = s if s.startswith("{") else Path(s).read_text(encoding="utf-8-sig")
    parsed = strict_json_loads(raw_txt)
    if not isinstance(parsed, dict):
        raise ValueError("--input deve rappresentare un oggetto JSON.")
    _assert_no_untrusted_snapshots(parsed)
    return parsed


def _load_single_external_report_payload(domain: str, raw_rep: Any) -> Tuple[Dict[str, Any], bool]:
    from_file = isinstance(raw_rep, (str, Path))
    if from_file:
        rp = Path(raw_rep)
        if is_reparse_entry(rp) or not rp.is_file():
            raise TicketAuthError(
                f"TIER_B_STRICT_HMAC_ERROR: report {domain} assente o reparse: {rp}"
            )
        try:
            payload = strict_json_loads(rp.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise TicketAuthError(
                f"TIER_B_STRICT_HMAC_ERROR: report {domain} illeggibile: {exc}"
            ) from exc
    else:
        payload = raw_rep
    if not isinstance(payload, dict):
        raise TicketAuthError(f"TIER_B_STRICT_HMAC_ERROR: report {domain} deve essere dict JSON.")
    return payload, from_file


def _verify_strict_external_reports(root: Path, inp: Dict[str, Any]) -> None:
    """Verifica firma HMAC fail-closed di tutti i report esterni in modalita tier_b_strict."""
    if inp.get("test_report") is not None:
        raise TicketAuthError(
            "TIER_B_STRICT_BLOCKED: test_report iniettato vietato in modalita tier_b_strict."
        )
    for domain, field_key in _EXTERNAL_REPORT_DOMAINS:
        raw_rep = inp.get(field_key)
        if raw_rep is None:
            continue
        payload, from_file = _load_single_external_report_payload(domain, raw_rep)
        err = verify_external_report_hmac(
            domain,
            payload,
            root,
            from_file=from_file,
            require_hmac=True,
            require_hmac_in_memory=True,
        )
        if err:
            raise TicketAuthError(f"TIER_B_STRICT_HMAC_ERROR: {err}")


def _build_eval_ro_kwargs(
    root: Path,
    cell: PolicyCell,
    inp: Dict[str, Any],
    lane_id: Optional[str],
    staging_dir: Optional[Path],
    tier_b_strict: bool,
) -> Dict[str, Any]:
    ro_kw: Dict[str, Any] = {
        "profile": resolve_profile_for_track(cell.classified_track, root),
        "intent_track": cell.intent_track,
        "run_pytest": bool(inp.get("run_pytest", False)),
        "strict_verify": bool(tier_b_strict or inp.get("strict_verify", False)),
        "benchmark_suite": inp.get("benchmark_suite"),
        "sast_report": inp.get("sast_report"),
        "test_report": None if tier_b_strict else inp.get("test_report"),
        "dast_report": inp.get("dast_report"),
        "mutation_report": inp.get("mutation_report"),
        "coverage_report": inp.get("coverage_report"),
        "allowed_files": inp.get("allowed_files"),
        "loc_delta": (int(inp["loc_delta"]) if inp.get("loc_delta") is not None else -1),
        "assert_count": (int(inp["assert_count"]) if inp.get("assert_count") is not None else -1),
        "doc_link_count": (
            int(inp["doc_link_count"]) if inp.get("doc_link_count") is not None else -1
        ),
        "lane_id": lane_id,
        "staging_dir": staging_dir,
    }
    if inp.get("with_coverage"):
        ro_kw["with_coverage"] = True
    if tier_b_strict:
        _verify_strict_external_reports(root, inp)
        ro_kw["allow_injected_test_report"] = False
    return ro_kw


def _eval_ro_from_input(
    root: Path,
    cell: PolicyCell,
    inp: Dict[str, Any],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    tier_b_strict: bool = False,
) -> Tuple[MetricSnapshot, bool]:
    ro_kw = _build_eval_ro_kwargs(root, cell, inp, lane_id, staging_dir, bool(tier_b_strict))
    snap, raw_res = evaluate_ecosystem_ro(root, **ro_kw)
    ast_ok = (
        snap.sast_critical == 0
        and snap.contract_violations == 0
        and snap.invalid_json == 0
        and snap.mojibake == 0
    )
    if isinstance(raw_res, dict) and isinstance(raw_res.get("checks"), dict):
        qd_chk = raw_res["checks"].get("quality_diff_and_frontend") or {}
        if isinstance(qd_chk, dict) and qd_chk.get("passed") is False:
            ast_ok = False
    return snap, ast_ok


def _resolve_intake_baseline(
    root: Path,
    cell: PolicyCell,
    inp: Dict[str, Any],
    halted: bool,
    baseline_snapshot: Optional[MetricSnapshot],
    lane_id: Optional[str] = None,
) -> Optional[MetricSnapshot]:
    if baseline_snapshot is not None:
        return (
            baseline_snapshot
            if isinstance(baseline_snapshot, MetricSnapshot)
            else MetricSnapshot.model_validate(baseline_snapshot)
        )
    return None if halted else _eval_ro_from_input(root, cell, inp, lane_id=lane_id)[0]


def _resolve_eval_tier_b_strict(
    tier_b_strict: bool, inp: Dict[str, Any], candidate_snapshot: Optional[MetricSnapshot]
) -> bool:
    eff_strict = bool(tier_b_strict or inp.get("tier_b_strict", False))
    if eff_strict and candidate_snapshot is not None:
        raise TicketAuthError(
            "TIER_B_STRICT_BLOCKED: candidate_snapshot iniettato vietato in modalita tier_b_strict."
        )
    return eff_strict


def _assert_decide_tier_b_strict(
    tier_b_strict: bool, inp: Dict[str, Any], state: Dict[str, Any]
) -> bool:
    eff_strict = bool(
        tier_b_strict or inp.get("tier_b_strict", False) or state.get("tier_b_strict", False)
    )
    if eff_strict and not state.get("tier_b_strict"):
        raise TicketAuthError(
            "TIER_B_STRICT_REQUIRED: handle_evaluate deve essere eseguito con tier_b_strict=True."
        )
    return eff_strict


def _eval_step_status(g2_passed: bool) -> Literal["OK", "HALT"]:
    return "OK" if g2_passed else "HALT"


def _apply_gate2_block(pareto: ParetoDecisionResult, state: Dict[str, Any]) -> ParetoDecisionResult:
    g2_raw = state.get("rsi_gate_2_verdict")
    if isinstance(g2_raw, dict) and g2_raw.get("passed") is False:
        action = g2_raw.get("action", "TARGETED_REPLAN")
        return ParetoDecisionResult(
            verdict="REJECT_TIER0_HARD_GATE",
            accepted=False,
            tier_stopped_at=0,
            directional_projection=0.0,
            min_effect=pareto.min_effect,
            delta_secondary=pareto.delta_secondary,
            band_violations=("RSI_GATE_2_BLOCKED",),
            rationale=f"Gate 2 Intra-Wave bloccato ({action})",
        )
    return pareto


def _is_strict_verified(accepted: bool, eff_strict: bool) -> bool:
    return bool(accepted and eff_strict)


def _can_reduce_in_decide(eff_strict: bool, inp: Dict[str, Any]) -> bool:
    return (not eff_strict) and bool(inp.get("approved_reduction", False))


def _decide_output_status(
    verdict: DecisionVerdictLiteral, accepted: bool
) -> Literal["HALT", "CONVERGED_OPTIMAL", "OK", "REJECT"]:
    if verdict == "HALT_EPISTEMIC_CONFLICT":
        return "HALT"
    if verdict == "CONVERGED_OPTIMAL":
        return "CONVERGED_OPTIMAL"
    return "OK" if accepted else "REJECT"


def _verify_decide_staging_toctou(
    root: Path, prev_tkt: TensorRSIStateTicket, state: Dict[str, Any]
) -> str:
    """Verifica integrita pre-decide di staging/lane anche in presenza di candidate_id."""
    lane_id = state.get("lane_id")
    stg_sha = compute_staging_manifest_sha256(root, lane_id=lane_id)
    mat_info = (
        state.get("materializer_info") if isinstance(state.get("materializer_info"), dict) else {}
    )
    cand_id = str(state.get("candidate_id") or "").strip()
    if cand_id:
        pre_sha = str(mat_info.get("pre_staging_sha256") or "")
        if not pre_sha or stg_sha != pre_sha:
            raise TicketAuthError(
                "TOCTOU_STAGING_MISMATCH: .staging/ modificata dopo evaluate (candidato)."
            )
        return pre_sha
    if prev_tkt.staging_manifest_sha256 and stg_sha != prev_tkt.staging_manifest_sha256:
        raise TicketAuthError("TOCTOU_STAGING_MISMATCH: .staging/ modificata dopo evaluate.")
    return stg_sha


def _commit_candidate_fail_closed(
    root: Path, prev_tkt: TensorRSIStateTicket, state: Dict[str, Any], expected_pre_sha: str
) -> str:
    """Commit candidato in staging/lane convertendo mismatch/errori I/O in TicketAuthError."""
    cand_id = str(state.get("candidate_id") or "").strip()
    try:
        return commit_accepted_candidate(
            root,
            prev_tkt.session_id,
            cand_id,
            str(prev_tkt.staging_manifest_sha256 or ""),
            pre_staging_sha256=expected_pre_sha,
            lane_id=state.get("lane_id"),
        )
    except (ValueError, OSError, FileNotFoundError) as exc:
        raise TicketAuthError(
            f"TOCTOU_STAGING_MISMATCH: commit candidato bloccato ({exc})."
        ) from exc


def _finalize_v4_record_hooks(
    root: Path,
    prev_tkt: TensorRSIStateTicket,
    state: Dict[str, Any],
    cell: PolicyCell,
    pareto: ParetoDecisionResult,
) -> Dict[str, Any]:
    clade = str(state.get("clade_id", "default"))
    hist, _ = read_tensor_ledger_entries(root, cell.intent_track, clade)
    raw_reward = 0.6 + 0.4 * math.tanh(10.0 * pareto.directional_projection)
    cur_reward = round(max(0.0, min(1.0, raw_reward)), 6) if pareto.accepted else 0.0
    g3 = evaluate_rsi_gate_3_post_mission(
        [*hist, {"accepted": pareto.accepted, "reward": cur_reward}],
        accepted=pareto.accepted,
        workspace_root=root,
    )
    next_state = {**state, "rsi_gate_stage": g3.stage, "clade_cmp_score": g3.cmp_score}
    if should_record_reflexion_v4(root, state, pareto.accepted):
        mission_id = str(state["mission_id"]) if state.get("mission_id") else None
        rx = record_reflexion_lazy(
            root,
            session_id=prev_tkt.session_id,
            verdict=pareto.verdict,
            rationale=pareto.rationale,
            operator=str(prev_tkt.selected_operator or ""),
            clade_id=clade,
            mission_id=mission_id,
            workspace_root=root,
        )
        next_state["reflexion_note"] = f"{rx.get('domain')}:recorded={rx.get('recorded')}"[:240]
    return next_state


__all__ = [
    "_EXTERNAL_REPORT_DOMAINS",
    "_UNTRUSTED_SNAPSHOT_KEYS",
    "_VALID_TRACKS",
    "_apply_gate2_block",
    "_assert_decide_tier_b_strict",
    "_assert_no_untrusted_snapshots",
    "_build_eval_ro_kwargs",
    "_can_reduce_in_decide",
    "_commit_candidate_fail_closed",
    "_confine_target_files",
    "_decide_output_status",
    "_eval_ro_from_input",
    "_eval_step_status",
    "_finalize_v4_record_hooks",
    "_is_strict_verified",
    "_load_cli_input",
    "_load_single_external_report_payload",
    "_merge_lane_input",
    "_normalize_lane_opt",
    "_resolve_eval_tier_b_strict",
    "_resolve_intake_baseline",
    "_resolve_intake_track",
    "_resolve_lane_id",
    "_verify_decide_staging_toctou",
    "_verify_strict_external_reports",
]
