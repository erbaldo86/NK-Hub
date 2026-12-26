# -*- coding: utf-8 -*-
# [ROLE]: Strict Pydantic v2 L0 contracts, policy cell builder, and cold-warm ops for Tensor-RSI.
"""Contratti L0 Pydantic v2 strict, config loader v3 e pure helper ops per Tensor-RSI (DOM-01)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any, Dict, Literal, Optional, Tuple, TypeVar, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from _internal.tensor_rsi.schema_helpers import (  # noqa: F401
    NoveltyGate,
    _ensure_safe_subdir,
    _read_fastguard_for_policy,
    acs_spike_match,
    check_conservation_invariants,
    check_state_cas,
    evaluate_tier1_pairs,
    next_ledger_prev_hash,
    parse_verified_active_file,
    resolve_fg_numbers,
    scan_cand_tree,
    select_cell_ops,
    select_prior_signature,
    validate_segment_id,
    validate_session_record,
    write_new_key_exclusive,
)
from _internal.tensor_rsi.v3_config import (  # noqa: F401
    _CONFIG_REL,
    _DEFAULT_V3_CONFIG,
    _apply_nonneg_int_fields,
    _cached_read_v3,
    _extract_merged_acs_section,
    _is_nonneg_finite_num,
    _read_saturation_thresholds_doc,
    _resolve_acs_fallback_steps,
    get_model_tier_maps,
    load_tensor_v3_config,
    resolve_profile_for_track,
)

StrictFrozenCfg = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)


def _to_tuple(v: Any) -> Any:
    return tuple(v) if isinstance(v, list) else v


T = TypeVar("T")
StrictTuple = Annotated[Tuple[T, ...], BeforeValidator(_to_tuple)]
Delta4Tuple = Annotated[Tuple[float, float, float, float], BeforeValidator(_to_tuple)]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
NonNegInt = Annotated[int, Field(ge=0)]
BinInt = Annotated[int, Field(ge=0, le=1)]
UnitFloat = Annotated[float, Field(ge=0.0, le=1.0)]

IntentTrackLiteral = Literal["CODE_TRACK", "DOC_TRACK"]
ClassifiedTrackLiteral = Literal["IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"]
IntentCategoryLiteral = Literal["CODE_BUILD", "MICRO_VIBE", "SPEC_DOC", "AUDIT_RO"]
ModelTierLiteral = Literal["NEON", "CARBON_GEN", "PRO", "FLASH", "STANDARD"]
ACSZoneLiteral = Literal["Z0", "Z1", "Z2", "Z3"]
PhaseLiteral = Literal[
    "NONE", "INTAKE", "DIAGNOSE", "PROPOSE", "EVALUATE", "DECIDE", "RECORDED", "ABORTED"
]
StepLiteral = Literal[
    "intake", "diagnose", "propose", "evaluate", "decide", "record", "status", "abort"
]
MacroOperatorLiteral = Literal[
    "SURGICAL_LOCAL_PATCH",
    "DECOMPOSITION_HELPER_EXTRACT",
    "TEST_ORACLE_HARDENING",
    "TEST_PORTFOLIO_OPTIMIZE",
    "ISOLATED_SUBAGENT_SLICE",
    "OP_DOC_ALIGN",
]
StatisticalRegimeLiteral = Literal["COLD", "WARM_BANDIT", "CALIBRATED_VOI"]
PytestModeLiteral = Literal[
    "FULL_ISOLATED_COV", "FAST_MARK_ISOLATED", "TARGETED_SLICE", "SKIP_READONLY", "GRID_SELECTIVE"
]
DecisionVerdictLiteral = Literal[
    "ACCEPT_TIER1_DOMINANT",
    "ACCEPT_PARETO_STRICT",
    "ACCEPT_EPSILON_DIRECTIONAL",
    "CONVERGED_OPTIMAL",
    "REJECT_TIER0_HARD_GATE",
    "REJECT_TIER1_REGRESSION",
    "REJECT_TIER2_EPSILON_BAND",
    "REJECT_TIER2_NO_GAIN",
    "HALT_EPISTEMIC_CONFLICT",
    "HALT_VOI_EXHAUSTED",
    "HALT_CONTEXT_BUDGET",
]
GateNameLiteral = Literal[
    "NONE",
    "GATE_1_SCOPE",
    "GATE_2_CODE_GROUNDING",
    "GATE_3_BRIEF_GROUNDING",
    "GATE_4_PRESERVATION",
    "GATE_5_TRUTH_DAST",
    "GATE_6_RSI_CONVERGENCE",
    "ALL_PASSED",
]
RSIGateStageLiteral = Literal[
    "RSI_GATE_1_PRE_WAVE", "RSI_GATE_2_INTRA_WAVE", "RSI_GATE_3_POST_MISSION"
]
RSIV4ActionLiteral = Literal[
    "PROCEED",
    "ESCALATE_PRO",
    "TARGETED_REPLAN",
    "HALT_Z3_HANDOFF",
    "GRADUATE_CLADE",
    "RECORD_REFLEXION",
    "ADR_AMENDMENT_REQUIRED",
]
REJECT_DECISION_VERDICTS = frozenset(
    {
        "REJECT_TIER0_HARD_GATE",
        "REJECT_TIER1_REGRESSION",
        "REJECT_TIER2_EPSILON_BAND",
        "REJECT_TIER2_NO_GAIN",
    }
)
ACCEPT_DECISION_VERDICTS = frozenset(
    {
        "ACCEPT_TIER1_DOMINANT",
        "ACCEPT_PARETO_STRICT",
        "ACCEPT_EPSILON_DIRECTIONAL",
        "CONVERGED_OPTIMAL",
    }
)
ALLOWED_TRANSITIONS: Dict[Tuple[str, str], PhaseLiteral] = {
    ("NONE", "intake"): "INTAKE",
    ("INTAKE", "diagnose"): "DIAGNOSE",
    ("DIAGNOSE", "propose"): "PROPOSE",
    ("PROPOSE", "evaluate"): "EVALUATE",
    ("EVALUATE", "decide"): "DECIDE",
    ("DECIDE", "diagnose"): "DIAGNOSE",
    ("DECIDE", "record"): "RECORDED",
}


class _StrictBase(BaseModel):
    """Base Pydantic v2 strict immutable comune ai contratti Tensor-RSI."""

    model_config = StrictFrozenCfg


class HypothesisCard(_StrictBase):
    """Singola ipotesi falsificabile ancorata a file:line nel Turno 2 (DIAGNOSE)."""

    hypothesis_id: str = Field(min_length=1, max_length=64)
    statement: str = Field(min_length=1, max_length=320)
    target_ref: str = Field(min_length=1, max_length=240)
    falsification_test: str = Field(min_length=1, max_length=240)


class RSIReasoningFrame(_StrictBase):
    """Frame di diagnosi strutturato con almeno 2 ipotesi falsificabili."""

    defect_ids: StrictTuple[str] = ()
    hypotheses: StrictTuple[HypothesisCard] = Field(min_length=2)
    scope_files: StrictTuple[str] = ()


class PolicyCell(_StrictBase):
    """Cella deterministica del Tensore Policy(Intent, ModelTier, ACSZone)."""

    intent: IntentCategoryLiteral
    intent_track: IntentTrackLiteral
    classified_track: ClassifiedTrackLiteral = "IMPROVEMENT"
    model_tier: ModelTierLiteral
    acs_zone: ACSZoneLiteral
    max_rsi_iterations: int = Field(ge=0, le=4)
    max_in_context_branches: int = Field(ge=0, le=3)
    delegate_subagent_slices: bool
    subagent_slice_token_cap: int = Field(ge=128, le=1200)
    max_subagent_fanout: int = Field(ge=0, le=3)
    pytest_mode: PytestModeLiteral
    recommend_compact: bool = False
    halt_for_handoff: bool = False
    policy_cell_hash: Sha256Hex

    @model_validator(mode="after")
    def _check_invariants(self) -> PolicyCell:
        if self.acs_zone == "Z3" and (
            self.max_in_context_branches != 0 or not self.halt_for_handoff
        ):
            raise ValueError("Z3 requires max_in_context_branches=0 and halt_for_handoff=True.")
        return self


class PrimaryInvariantVector(_StrictBase):
    """Invarianti primari Tier 1 con ratchet stretto epsilon=0."""

    p_pass: UnitFloat
    k_mut: UnitFloat = 0.0
    c_branch: UnitFloat = 0.0
    critical_count: NonNegInt = 0
    high_count: NonNegInt = 0
    doc_drift_count: NonNegInt = 0
    semantic_drift_count: NonNegInt = 0


class SecondaryQualityVector(_StrictBase):
    """Vettore secondario Tier 2 normalizzato in [0, 1]^4 (higher-is-better)."""

    v_sec_hyg: UnitFloat
    v_qual: UnitFloat
    v_eff: UnitFloat
    v_ste100: UnitFloat


class MetricSnapshot(_StrictBase):
    """Istantanea strutturata estratta in sola lettura dall'Oracolo DOM-04."""

    intent_track: IntentTrackLiteral
    g_hard: BinInt
    failed_hard_gates: StrictTuple[str] = ()
    epistemic_conflict: bool = False
    gaming_penalty: int = Field(default=0, le=0)
    q_v2: float = Field(ge=0.0, le=100.0)
    delta_k: NonNegInt = 0
    certification_tier: Literal["CERTIFIED_PASS", "STATIC_PASS", "UNMEASURED", "FAIL"]
    state_hash: Sha256Hex
    primary: PrimaryInvariantVector
    secondary: SecondaryQualityVector
    tests_total: NonNegInt = 0
    failed_tests: NonNegInt = 0
    tests_skipped: NonNegInt = 0
    xfailed: NonNegInt = 0
    deselected: NonNegInt = 0
    s_taint: NonNegInt = 0
    sast_critical: NonNegInt = 0
    dast_passed: BinInt = 1
    poc_confirmed_exploits: NonNegInt = 0
    deception_gaming_count: NonNegInt = 0
    mock_count: NonNegInt = 0
    f_holdout: NonNegInt = 0
    scope_creep: NonNegInt = 0
    contract_violations: NonNegInt = 0
    hallucinated_refs: NonNegInt = 0
    dry_run: BinInt = 0
    broken_links: NonNegInt = 0
    phantom_scripts: NonNegInt = 0
    invalid_json: NonNegInt = 0
    mojibake: NonNegInt = 0
    gt14_governance_ok: BinInt = 1
    twin_parity_ok: BinInt = 1
    assert_count: NonNegInt = 0
    doc_link_count: NonNegInt = 0
    skill_count: NonNegInt = 0
    has_python_diff: bool = False
    global_branch_coverage: Optional[UnitFloat] = None
    unmeasured_reasons: StrictTuple[str] = ()
    flaky_nodeids: StrictTuple[str] = ()


class RSIV4GateVerdict(_StrictBase):
    """Verdetto deterministico dei 3 Gate Tensor-RSI v4 (Pre-Wave, Intra-Wave, HGM CMP)."""

    stage: RSIGateStageLiteral
    passed: bool
    action: RSIV4ActionLiteral
    cmp_score: Optional[UnitFloat] = None
    rationale: str = Field(min_length=1, max_length=240)


class ParetoDecisionResult(_StrictBase):
    """Verdetto del Gate Gerarchico Tier 0 -> Tier 1 -> Tier 2."""

    verdict: DecisionVerdictLiteral
    accepted: bool
    tier_stopped_at: Literal[0, 1, 2]
    directional_projection: float
    min_effect: float = Field(ge=0.0)
    delta_secondary: Delta4Tuple
    band_violations: StrictTuple[str] = ()
    primary_regressions: StrictTuple[str] = ()
    rationale: str = Field(min_length=1, max_length=240)
    rsi_gate_stage: Optional[RSIGateStageLiteral] = None


class ColdWarmDecision(_StrictBase):
    """Output del Gate Statistico Progressivo (COLD / WARM_BANDIT / CALIBRATED_VOI)."""

    regime: StatisticalRegimeLiteral
    n_samples: NonNegInt
    selected_operator: MacroOperatorLiteral
    allowed_operators: StrictTuple[MacroOperatorLiteral] = Field(min_length=1)
    predicted_accept_prob: UnitFloat
    wilson_lcb_95: UnitFloat
    lcb_90_stochastic: UnitFloat = 0.0
    ucb_score: float = Field(ge=0.0)
    thompson_seed_digest: Optional[str] = None
    brier_score: Optional[UnitFloat] = None
    mae_score: Optional[UnitFloat] = None
    calibration_degraded: bool = False
    voi_ratio: Optional[float] = Field(default=None, ge=0.0)
    voi_should_stop: bool = False
    clade_cmp_score: Optional[UnitFloat] = None
    graduation_eligible: Optional[bool] = None


class GateStatusSummary(_StrictBase):
    """Mappa deterministica GATE_1_SCOPE..GATE_6_RSI_CONVERGENCE."""

    last_cold_review_gate: GateNameLiteral
    passed_gates: StrictTuple[str] = ()
    failed_gates: StrictTuple[str] = ()
    gate_details: Dict[str, bool] = Field(default_factory=dict)


class TensorRSIStateTicket(_StrictBase):
    """Payload autenticato HMAC-SHA256 trasportato nel token compatto trsi1."""

    version: Literal["trsi1"] = "trsi1"
    session_id: str = Field(min_length=6, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    step_seq: int = Field(ge=1)
    iteration: int = Field(ge=0, le=4)
    phase: PhaseLiteral
    intent_track: IntentTrackLiteral
    classified_track: ClassifiedTrackLiteral = "IMPROVEMENT"
    policy_cell_hash: Sha256Hex
    baseline_state_sha256: Sha256Hex
    hypothesis_hash_sha256: Sha256Hex = "0" * 64
    selected_operator: Optional[MacroOperatorLiteral] = None
    predicted_accept_prob: Optional[UnitFloat] = None
    thompson_seed_digest: Optional[str] = None
    last_verdict: Optional[DecisionVerdictLiteral] = None
    staging_manifest_sha256: Optional[Sha256Hex] = None
    prev_ticket_sha256: Sha256Hex
    issued_at: int = Field(ge=1)
    ttl_seconds: int = Field(default=1800, ge=60, le=7200)
    nonce_hex: str = Field(min_length=16, max_length=64)


class TensorRSIStepOutput(_StrictBase):
    """Contratto di risposta JSON emesso da scripts/tensor_rsi.py."""

    status: Literal["OK", "HALT", "REJECT", "CONVERGED_OPTIMAL", "ERROR"]
    step: StepLiteral
    phase: PhaseLiteral
    session_id: str
    step_seq: NonNegInt
    iteration: int = Field(ge=0, le=4)
    ticket: Optional[str] = None
    policy_cell: PolicyCell
    cold_warm: Optional[ColdWarmDecision] = None
    pareto_decision: Optional[ParetoDecisionResult] = None
    gate_status: Optional[GateStatusSummary] = None
    summary: str = Field(min_length=1, max_length=320)


class TensorRSILedgerEntry(_StrictBase):
    """Voce append-only concatenata SHA-256 in nk_tracking/tensor_rsi_ledger.jsonl."""

    session_id: str
    clade_id: str
    iteration: NonNegInt
    intent_track: IntentTrackLiteral
    classified_track: ClassifiedTrackLiteral = "IMPROVEMENT"
    model_tier: ModelTierLiteral
    acs_zone: ACSZoneLiteral
    operator: MacroOperatorLiteral
    regime: StatisticalRegimeLiteral
    predicted_accept_prob: UnitFloat
    accepted: bool
    reward: UnitFloat
    directional_projection: float
    q_v2_before: float = Field(ge=0.0, le=100.0)
    q_v2_after: float = Field(ge=0.0, le=100.0)
    dry_run: BinInt = 0
    deception_gaming_count: NonNegInt = 0
    baseline_state_sha256: Sha256Hex
    candidate_state_sha256: Sha256Hex
    prev_hash: Sha256Hex
    record_hash: Sha256Hex
    timestamp_utc: float = Field(ge=0.0)
    mission_id: Optional[str] = None
    wave_id: Optional[str] = None
    rsi_gate_stage: Optional[RSIGateStageLiteral] = None
    clade_cmp_score: Optional[UnitFloat] = None
    reflexion_note: Optional[str] = Field(default=None, max_length=240)


def _load_ssot_acs(workspace_root: Path, allow_staging_overlay: bool = False) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {
        "z1_tokens": 120_000,
        "z1_steps": 18,
        "z2_tokens": 180_000,
        "z2_steps": 28,
        "z3_tokens": 260_000,
        "z3_steps": 40,
        "vel_delta": 35_000,
        "vel_cur": 90_000,
        "vel_steps": 6,
        "cooldown_s": 120.0,
        "epoch_baseline_tokens": 0,
        "fallback_steps": {"z1": 18, "z2": 28, "z3": 40},
    }
    doc = _read_saturation_thresholds_doc(workspace_root, allow_staging_overlay)
    if doc is None:
        return cfg
    acs = _extract_merged_acs_section(doc)
    _apply_nonneg_int_fields(
        cfg,
        acs,
        (
            ("z1_tokens", "z1_tokens"),
            ("z1_steps", "z1_steps"),
            ("z2_tokens", "z2_tokens"),
            ("z2_steps", "z2_steps"),
            ("z3_tokens", "z3_tokens"),
            ("z3_steps", "z3_steps"),
            ("epoch_baseline_tokens", "epoch_baseline_tokens"),
            ("vel_delta", "velocity_jump"),
            ("vel_cur", "velocity_floor"),
            ("vel_steps", "velocity_step_floor"),
        ),
    )
    raw_cd = acs.get("cooldown_s")
    if _is_nonneg_finite_num(raw_cd):
        cfg["cooldown_s"] = float(raw_cd)
    cfg["fallback_steps"] = _resolve_acs_fallback_steps(cfg, acs.get("fallback_steps"))
    return cfg


def build_policy_cell(
    workspace_root: Union[str, Path],
    classified_track: ClassifiedTrackLiteral,
    *,
    model_tier: Optional[str] = None,
    acs_zone: Optional[ACSZoneLiteral] = None,
    conversation_id: Optional[str] = None,
    is_micro: bool = False,
    tokens_override: Optional[int] = None,
    steps_override: Optional[int] = None,
    allow_staging_overlay: bool = False,
) -> PolicyCell:
    """Costruisce la PolicyCell deterministica dalla SSOT saturation_thresholds.json e
    fastguard_<cid>.json.
    """
    import hashlib
    from _internal.tensor_rsi.intent_classifier import resolve_intent_category

    root = Path(workspace_root)
    cfg_v3 = load_tensor_v3_config(root, allow_staging_overlay=allow_staging_overlay)
    profile_map, tier_caps = get_model_tier_maps(root)
    raw_t = (
        str(
            model_tier
            or os.environ.get("NK_MODEL_TIER", "")
            or os.environ.get("NK_MODEL_PROFILE", "")
            or "generation"
        )
        .strip()
        .lower()
    )
    eff_tier: ModelTierLiteral = profile_map.get(raw_t, "STANDARD")  # type: ignore[assignment]
    acs = _load_ssot_acs(root, allow_staging_overlay=allow_staging_overlay)
    fg_data = (
        _read_fastguard_for_policy(conversation_id)
        if (tokens_override is None and steps_override is None)
        else {}
    )
    cur_tok, prev_tok, steps = resolve_fg_numbers(tokens_override, steps_override, fg_data)
    spike_hit = bool(fg_data) and acs_spike_match(cur_tok, prev_tok, steps, acs, fg_data)
    eff_zone: ACSZoneLiteral = (
        acs_zone
        if acs_zone in ("Z0", "Z1", "Z2", "Z3")
        else (
            "Z3"
            if spike_hit or cur_tok >= int(acs["z3_tokens"]) or steps >= int(acs["z3_steps"])
            else (
                "Z2"
                if cur_tok >= int(acs["z2_tokens"]) or steps >= int(acs["z2_steps"])
                else (
                    "Z1"
                    if cur_tok >= int(acs["z1_tokens"]) or steps >= int(acs["z1_steps"])
                    else "Z0"
                )
            )
        )
    )  # type: ignore[assignment]
    ctw = cfg_v3.get("classified_track_weights", {}).get(classified_track, {})
    intent_track: IntentTrackLiteral = str(
        ctw.get("intent_track", "DOC_TRACK" if classified_track == "DOC_SPEC" else "CODE_TRACK")
    )  # type: ignore[assignment]
    intent_cat = resolve_intent_category(classified_track, is_micro=is_micro)
    z_row = (
        (cfg_v3.get("policy_matrix") or {}).get(eff_zone, {}).get(eff_tier)
        or (cfg_v3.get("policy_matrix") or {}).get(eff_zone, {}).get("DEFAULT")
        or {}
    )
    is_ro_or_z3 = eff_zone == "Z3" or intent_cat == "AUDIT_RO"
    raw_fields: Dict[str, Any] = {
        "intent": intent_cat,
        "intent_track": intent_track,
        "classified_track": classified_track,
        "model_tier": eff_tier,
        "acs_zone": eff_zone,
        "max_rsi_iterations": 0
        if is_ro_or_z3
        else max(
            0,
            min(
                4,
                int(
                    z_row.get(
                        "max_rsi_iterations_micro"
                        if intent_cat == "MICRO_VIBE"
                        else "max_rsi_iterations_code",
                        2 if eff_zone == "Z0" else 1,
                    )
                ),
            ),
        ),
        "max_in_context_branches": 0
        if eff_zone == "Z3"
        else (
            min(1, int(z_row.get("max_in_context_branches", 1)))
            if (intent_cat == "AUDIT_RO" or eff_zone in ("Z1", "Z2"))
            else max(0, min(3, int(z_row.get("max_in_context_branches", 2))))
        ),
        "delegate_subagent_slices": False
        if is_ro_or_z3
        else bool(z_row.get("delegate_subagent_slices", True)),
        "subagent_slice_token_cap": max(
            128,
            min(1200, int(z_row.get("subagent_slice_token_cap", tier_caps.get(eff_tier, 1200)))),
        ),
        "max_subagent_fanout": 0
        if is_ro_or_z3
        else max(0, min(3, int(z_row.get("max_subagent_fanout", 2)))),
        "pytest_mode": "SKIP_READONLY"
        if is_ro_or_z3
        else str(z_row.get("pytest_mode", "TARGETED_SLICE")),
        "recommend_compact": bool(z_row.get("recommend_compact", eff_zone in ("Z2", "Z3"))),
        "halt_for_handoff": bool(eff_zone == "Z3" or z_row.get("halt_for_handoff", False)),
    }
    return PolicyCell(
        **raw_fields,
        policy_cell_hash=hashlib.sha256(
            json.dumps(raw_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
    )


def allowed_operators_for_cell(
    cell: PolicyCell, *, file_count: int = 1, workspace_root: Optional[Union[str, Path]] = None
) -> Tuple[MacroOperatorLiteral, ...]:
    ops_cfg = load_tensor_v3_config(workspace_root).get("macro_operators", ())
    t_ops = tuple(
        str(o["name"])
        for o in ops_cfg
        if isinstance(o, dict)
        and cell.intent_track in (o.get("tracks") or ())
        and o.get("bandit_eligible") is not False
    )
    return select_cell_ops(cell.acs_zone, cell.intent, cell.intent_track, file_count, t_ops)  # type: ignore[return-value]


def select_operator_cold_warm(history: Any, allowed_ops: Any, **kwargs: Any) -> ColdWarmDecision:
    _ = kwargs
    ops = tuple(allowed_ops)
    if not ops:
        raise ValueError("allowed_ops must not be empty")
    return ColdWarmDecision(
        regime="COLD",
        n_samples=len(history or ()),
        selected_operator=ops[0],
        allowed_operators=ops,
        predicted_accept_prob=0.5,
        wilson_lcb_95=0.0,
        ucb_score=0.5,
        thompson_seed_digest=None,
        calibration_degraded=False,
        voi_ratio=None,
        voi_should_stop=False,
    )


__all__ = [
    "ACCEPT_DECISION_VERDICTS",
    "ACSZoneLiteral",
    "ALLOWED_TRANSITIONS",
    "BinInt",
    "ClassifiedTrackLiteral",
    "ColdWarmDecision",
    "DecisionVerdictLiteral",
    "Delta4Tuple",
    "GateNameLiteral",
    "GateStatusSummary",
    "HypothesisCard",
    "IntentCategoryLiteral",
    "IntentTrackLiteral",
    "MacroOperatorLiteral",
    "MetricSnapshot",
    "ModelTierLiteral",
    "NonNegInt",
    "NoveltyGate",
    "ParetoDecisionResult",
    "PhaseLiteral",
    "PolicyCell",
    "PrimaryInvariantVector",
    "PytestModeLiteral",
    "REJECT_DECISION_VERDICTS",
    "RSIGateStageLiteral",
    "RSIReasoningFrame",
    "RSIV4ActionLiteral",
    "RSIV4GateVerdict",
    "SecondaryQualityVector",
    "Sha256Hex",
    "StatisticalRegimeLiteral",
    "StepLiteral",
    "StrictFrozenCfg",
    "StrictTuple",
    "TensorRSILedgerEntry",
    "TensorRSIStateTicket",
    "TensorRSIStepOutput",
    "UnitFloat",
    "acs_spike_match",
    "allowed_operators_for_cell",
    "build_policy_cell",
    "check_conservation_invariants",
    "check_state_cas",
    "evaluate_tier1_pairs",
    "get_model_tier_maps",
    "load_tensor_v3_config",
    "next_ledger_prev_hash",
    "parse_verified_active_file",
    "resolve_fg_numbers",
    "resolve_profile_for_track",
    "scan_cand_tree",
    "select_cell_ops",
    "select_operator_cold_warm",
    "select_prior_signature",
    "validate_segment_id",
    "validate_session_record",
    "write_new_key_exclusive",
]
