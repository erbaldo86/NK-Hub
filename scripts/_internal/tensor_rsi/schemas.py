# -*- coding: utf-8 -*-
"""Contratti L0 Pydantic v2 strict, config loader v3 e pure helper ops per Tensor-RSI (DOM-01)."""

from __future__ import annotations

import copy, hmac, json, os, time
import math as _math
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional, Tuple, TypeVar, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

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
PhaseLiteral = Literal["NONE", "INTAKE", "DIAGNOSE", "PROPOSE", "EVALUATE", "DECIDE", "RECORDED", "ABORTED"]
StepLiteral = Literal["intake", "diagnose", "propose", "evaluate", "decide", "record", "status", "abort"]
MacroOperatorLiteral = Literal[
    "SURGICAL_LOCAL_PATCH", "DECOMPOSITION_HELPER_EXTRACT", "TEST_ORACLE_HARDENING",
    "TEST_PORTFOLIO_OPTIMIZE", "ISOLATED_SUBAGENT_SLICE", "OP_DOC_ALIGN",
]
StatisticalRegimeLiteral = Literal["COLD", "WARM_BANDIT", "CALIBRATED_VOI"]
PytestModeLiteral = Literal["FULL_ISOLATED_COV", "FAST_MARK_ISOLATED", "TARGETED_SLICE", "SKIP_READONLY", "GRID_SELECTIVE"]
DecisionVerdictLiteral = Literal[
    "ACCEPT_TIER1_DOMINANT", "ACCEPT_PARETO_STRICT", "ACCEPT_EPSILON_DIRECTIONAL", "CONVERGED_OPTIMAL",
    "REJECT_TIER0_HARD_GATE", "REJECT_TIER1_REGRESSION", "REJECT_TIER2_EPSILON_BAND",
    "REJECT_TIER2_NO_GAIN", "HALT_EPISTEMIC_CONFLICT", "HALT_VOI_EXHAUSTED", "HALT_CONTEXT_BUDGET",
]
GateNameLiteral = Literal[
    "NONE", "GATE_1_SCOPE", "GATE_2_CODE_GROUNDING", "GATE_3_BRIEF_GROUNDING",
    "GATE_4_PRESERVATION", "GATE_5_TRUTH_DAST", "GATE_6_RSI_CONVERGENCE", "ALL_PASSED",
]
RSIGateStageLiteral = Literal["RSI_GATE_1_PRE_WAVE", "RSI_GATE_2_INTRA_WAVE", "RSI_GATE_3_POST_MISSION"]
RSIV4ActionLiteral = Literal["PROCEED", "ESCALATE_PRO", "TARGETED_REPLAN", "HALT_Z3_HANDOFF", "GRADUATE_CLADE", "RECORD_REFLEXION", "ADR_AMENDMENT_REQUIRED"]
REJECT_DECISION_VERDICTS = frozenset({"REJECT_TIER0_HARD_GATE", "REJECT_TIER1_REGRESSION", "REJECT_TIER2_EPSILON_BAND", "REJECT_TIER2_NO_GAIN"})
ACCEPT_DECISION_VERDICTS = frozenset({"ACCEPT_TIER1_DOMINANT", "ACCEPT_PARETO_STRICT", "ACCEPT_EPSILON_DIRECTIONAL", "CONVERGED_OPTIMAL"})
ALLOWED_TRANSITIONS: Dict[Tuple[str, str], PhaseLiteral] = {
    ("NONE", "intake"): "INTAKE", ("INTAKE", "diagnose"): "DIAGNOSE", ("DIAGNOSE", "propose"): "PROPOSE",
    ("PROPOSE", "evaluate"): "EVALUATE", ("EVALUATE", "decide"): "DECIDE", ("DECIDE", "diagnose"): "DIAGNOSE", ("DECIDE", "record"): "RECORDED",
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
        if self.acs_zone == "Z3" and (self.max_in_context_branches != 0 or not self.halt_for_handoff):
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

_CONFIG_REL = Path("nk_genome/configs/tensor_rsi/tensor_rsi_v3.json")
_DEFAULT_V3_CONFIG: Dict[str, Any] = {
    "profiles": {
        "vibe_sprint_micro_rsi": {"profile_id": "P1", "intent_track": "CODE_TRACK", "intent_category": "MICRO_VIBE"},
        "code_rsi": {"profile_id": "P2", "intent_track": "CODE_TRACK", "intent_category": "CODE_BUILD"},
        "spec_rsi": {"profile_id": "P3", "intent_track": "DOC_TRACK", "intent_category": "SPEC_DOC"},
        "ui_ux_rsi": {"profile_id": "P4", "intent_track": "CODE_TRACK", "intent_category": "CODE_BUILD"},
        "ste100_rsi": {"profile_id": "P5", "intent_track": "DOC_TRACK", "intent_category": "SPEC_DOC"},
        "refactor_rsi": {"profile_id": "P6", "intent_track": "CODE_TRACK", "intent_category": "CODE_BUILD"},
    },
    "intent_tracks": {
        "CODE_TRACK": {"secondary_epsilon": [0.015, 0.015, 0.04, 0.02], "min_effect": 0.005, "hard_floors": {"min_kill_rate": 0.8, "min_branch_coverage": 0.82, "min_diff_branch_coverage": 0.82, "min_global_branch_coverage": 0.82}},
        "DOC_TRACK": {"secondary_epsilon": [0.01, 0.02, 0.03, 0.005], "min_effect": 0.005, "hard_floors": {"min_kill_rate": 0.0, "min_branch_coverage": 0.0, "min_diff_branch_coverage": 0.0, "min_global_branch_coverage": 0.0}},
    },
    "classified_track_weights": {
        "IMPROVEMENT": {"intent_track": "CODE_TRACK", "intent_category": "CODE_BUILD", "weights": [0.35, 0.35, 0.2, 0.1], "read_only": False},
        "OPTIMIZATION": {"intent_track": "CODE_TRACK", "intent_category": "CODE_BUILD", "weights": [0.2, 0.3, 0.4, 0.1], "read_only": False},
        "DOC_SPEC": {"intent_track": "DOC_TRACK", "intent_category": "SPEC_DOC", "weights": [0.15, 0.3, 0.15, 0.4], "read_only": False},
        "CONTROL": {"intent_track": "CODE_TRACK", "intent_category": "AUDIT_RO", "weights": [0.35, 0.35, 0.2, 0.1], "read_only": True},
    },
    "model_tiers": {
        "NEON": {"profiles": ["neon"], "tier1_token_cap": 1200, "high_capacity": True},
        "CARBON_GEN": {"profiles": ["generation", "carbon", "argon", "carbon_gen"], "tier1_token_cap": 1200, "high_capacity": True},
        "PRO": {"profiles": ["pro"], "tier1_token_cap": 1200, "high_capacity": True},
        "FLASH": {"profiles": ["flash"], "tier1_token_cap": 350, "high_capacity": False},
        "STANDARD": {"profiles": ["standard"], "tier1_token_cap": 350, "high_capacity": False},
    },
    "policy_matrix": {
        "Z0": {
            "NEON": {"max_in_context_branches": 3, "delegate_subagent_slices": False, "subagent_slice_token_cap": 1200, "max_subagent_fanout": 3, "max_rsi_iterations_code": 4, "max_rsi_iterations_micro": 2, "pytest_mode": "GRID_SELECTIVE", "recommend_compact": False, "halt_for_handoff": False},
            "CARBON_GEN": {"max_in_context_branches": 3, "delegate_subagent_slices": False, "subagent_slice_token_cap": 1200, "max_subagent_fanout": 3, "max_rsi_iterations_code": 4, "max_rsi_iterations_micro": 2, "pytest_mode": "GRID_SELECTIVE", "recommend_compact": False, "halt_for_handoff": False},
            "PRO": {"max_in_context_branches": 2, "delegate_subagent_slices": False, "subagent_slice_token_cap": 1200, "max_subagent_fanout": 2, "max_rsi_iterations_code": 3, "max_rsi_iterations_micro": 2, "pytest_mode": "GRID_SELECTIVE", "recommend_compact": False, "halt_for_handoff": False},
            "FLASH": {"max_in_context_branches": 1, "delegate_subagent_slices": True, "subagent_slice_token_cap": 350, "max_subagent_fanout": 1, "max_rsi_iterations_code": 2, "max_rsi_iterations_micro": 1, "pytest_mode": "FAST_MARK_ISOLATED", "recommend_compact": False, "halt_for_handoff": False},
            "STANDARD": {"max_in_context_branches": 2, "delegate_subagent_slices": False, "subagent_slice_token_cap": 350, "max_subagent_fanout": 1, "max_rsi_iterations_code": 2, "max_rsi_iterations_micro": 1, "pytest_mode": "FULL_ISOLATED_COV", "recommend_compact": False, "halt_for_handoff": False},
        },
        "Z1": {
            "NEON": {"max_in_context_branches": 1, "delegate_subagent_slices": True, "subagent_slice_token_cap": 1200, "max_subagent_fanout": 2, "max_rsi_iterations_code": 2, "max_rsi_iterations_micro": 1, "pytest_mode": "TARGETED_SLICE", "recommend_compact": False, "halt_for_handoff": False},
            "CARBON_GEN": {"max_in_context_branches": 1, "delegate_subagent_slices": True, "subagent_slice_token_cap": 1200, "max_subagent_fanout": 2, "max_rsi_iterations_code": 2, "max_rsi_iterations_micro": 1, "pytest_mode": "TARGETED_SLICE", "recommend_compact": False, "halt_for_handoff": False},
            "PRO": {"max_in_context_branches": 1, "delegate_subagent_slices": True, "subagent_slice_token_cap": 1200, "max_subagent_fanout": 2, "max_rsi_iterations_code": 2, "max_rsi_iterations_micro": 1, "pytest_mode": "TARGETED_SLICE", "recommend_compact": False, "halt_for_handoff": False},
            "FLASH": {"max_in_context_branches": 1, "delegate_subagent_slices": True, "subagent_slice_token_cap": 350, "max_subagent_fanout": 1, "max_rsi_iterations_code": 1, "max_rsi_iterations_micro": 1, "pytest_mode": "TARGETED_SLICE", "recommend_compact": True, "halt_for_handoff": False},
            "STANDARD": {"max_in_context_branches": 1, "delegate_subagent_slices": True, "subagent_slice_token_cap": 350, "max_subagent_fanout": 1, "max_rsi_iterations_code": 1, "max_rsi_iterations_micro": 1, "pytest_mode": "TARGETED_SLICE", "recommend_compact": True, "halt_for_handoff": False},
        },
        "Z2": {"DEFAULT": {"max_in_context_branches": 1, "delegate_subagent_slices": True, "subagent_slice_token_cap": 350, "max_subagent_fanout": 1, "max_rsi_iterations_code": 1, "max_rsi_iterations_micro": 0, "pytest_mode": "TARGETED_SLICE", "recommend_compact": True, "halt_for_handoff": False}},
        "Z3": {"DEFAULT": {"max_in_context_branches": 0, "delegate_subagent_slices": False, "subagent_slice_token_cap": 350, "max_subagent_fanout": 0, "max_rsi_iterations_code": 0, "max_rsi_iterations_micro": 0, "pytest_mode": "SKIP_READONLY", "recommend_compact": True, "halt_for_handoff": True}},
    },
    "macro_operators": [
        {"id": "O1", "name": "SURGICAL_LOCAL_PATCH", "tracks": ["CODE_TRACK"]},
        {"id": "O2", "name": "DECOMPOSITION_HELPER_EXTRACT", "tracks": ["CODE_TRACK"]},
        {"id": "O3", "name": "TEST_PORTFOLIO_OPTIMIZE", "tracks": ["CODE_TRACK"], "bandit_eligible": False, "rule_triggered": True},
        {"id": "O3H", "name": "TEST_ORACLE_HARDENING", "tracks": ["CODE_TRACK"]},
        {"id": "O4", "name": "ISOLATED_SUBAGENT_SLICE", "tracks": ["CODE_TRACK"]},
        {"id": "OD", "name": "OP_DOC_ALIGN", "tracks": ["DOC_TRACK"]},
    ],
    "gate_rules": {
        "GATE_1_SCOPE": {"order": 1, "fail_closed": True}, "GATE_2_CODE_GROUNDING": {"order": 2, "fail_closed": True},
        "GATE_3_BRIEF_GROUNDING": {"order": 3, "fail_closed": True}, "GATE_4_PRESERVATION": {"order": 4, "fail_closed": True},
        "GATE_5_TRUTH_DAST": {"order": 5, "fail_closed": True}, "GATE_6_RSI_CONVERGENCE": {"order": 6, "fail_closed": True},
    },
}

@lru_cache(maxsize=8)
def _cached_read_v3(stg_str: str, stg_mtime: int, prod_str: str, prod_mtime: int, allow_staging_overlay: bool = False) -> Dict[str, Any]:
    merged: Dict[str, Any] = copy.deepcopy(_DEFAULT_V3_CONFIG)
    for p_str in ((prod_str, stg_str) if allow_staging_overlay else (prod_str,)):
        if not p_str:
            continue
        p = Path(p_str)
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    merged.update(raw)
            except (OSError, UnicodeDecodeError, ValueError):
                pass
    return merged

def load_tensor_v3_config(workspace_root: Optional[Union[str, Path]] = None, *, allow_staging_overlay: bool = False) -> Dict[str, Any]:
    """Carica con cache mtime tensor_rsi_v3.json (solo produzione di default per sicurezza policy)."""
    if workspace_root is None:
        return copy.deepcopy(_DEFAULT_V3_CONFIG)
    root = Path(workspace_root).resolve()
    prod = root / _CONFIG_REL
    prod_m = int(prod.stat().st_mtime_ns) if prod.is_file() else -1
    if allow_staging_overlay:
        stg = root / ".staging" / _CONFIG_REL
        stg_m = int(stg.stat().st_mtime_ns) if stg.is_file() else -1
        return copy.deepcopy(_cached_read_v3(str(stg), stg_m, str(prod), prod_m, True))
    return copy.deepcopy(_cached_read_v3("", -1, str(prod), prod_m, False))

def resolve_profile_for_track(classified_track: str, workspace_root: Optional[Union[str, Path]] = None) -> str:
    """Risolve il profilo RSI coerente con profiles e classified_track_weights."""
    cfg = load_tensor_v3_config(workspace_root)
    if classified_track == "OPTIMIZATION" and "refactor_rsi" in cfg.get("profiles", {}):
        return "refactor_rsi"
    spec = cfg.get("classified_track_weights", {}).get(classified_track, {})
    target_track, target_cat = str(spec.get("intent_track", "CODE_TRACK")), str(spec.get("intent_category", "CODE_BUILD"))
    if classified_track == "DOC_SPEC" and "spec_rsi" in cfg.get("profiles", {}):
        return "spec_rsi"
    for prof_name, p_spec in cfg.get("profiles", {}).items():
        if p_spec.get("intent_track") == target_track and p_spec.get("intent_category") == target_cat and prof_name != "ui_ux_rsi":
            return str(prof_name)
    return "spec_rsi" if target_track == "DOC_TRACK" else "code_rsi"

def get_model_tier_maps(workspace_root: Optional[Union[str, Path]] = None) -> Tuple[Dict[str, str], Dict[str, int]]:
    tiers, p_map, caps = load_tensor_v3_config(workspace_root).get("model_tiers", {}), {}, {}
    for tier_name, spec in tiers.items():
        if isinstance(spec, dict):
            caps[str(tier_name)] = int(spec.get("tier1_token_cap", 1200))
            for prof in spec.get("profiles", ()):
                p_map[str(prof).strip().lower()] = str(tier_name)
    return p_map, caps

def write_new_key_exclusive(resolved: Path, secret_bytes: bytes, atomic_fn: Any, exc_cls: Any) -> bytes:
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(resolved), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, secret_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)
        return secret_bytes
    except FileExistsError:
        if not (raw := resolved.read_bytes().strip()):
            raise exc_cls(f"Chiave HMAC Tensor-RSI vuota: {resolved}")
        return raw
    except OSError as exc:
        ok, err = atomic_fn(resolved, secret_bytes, ensure_parent=True, fsync_data=True)
        if not ok:
            raise exc_cls(f"Impossibile creare chiave HMAC esterna ({resolved}): {err or exc}") from exc
        return secret_bytes

def check_state_cas(state_path: Path, step_seq: int, sid: str, expected_sha: Optional[str], strict_loads: Any, exc_cls: Any) -> None:
    if expected_sha is not None:
        if not state_path.is_file():
            raise exc_cls(f"TICKET_CAS_CONFLICT: stato assente per {sid}.")
        cur = strict_loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(cur, dict) or not hmac.compare_digest(str(cur.get("active_ticket_sha256", "")), str(expected_sha)):
            raise exc_cls("TICKET_CAS_CONFLICT: stato sessione modificato concorrentemente.")
    elif step_seq == 1 and state_path.is_file():
        cur = strict_loads(state_path.read_text(encoding="utf-8"))
        if isinstance(cur, dict) and not cur.get("closed"):
            raise exc_cls(f"ACTIVE_SESSION_CONFLICT: sessione {sid!r} gia attiva.")

def validate_session_record(state_path: Path, ticket: Any, raw_sha: str, allow_closed: bool, allow_exp_closed: bool, eff_now: int, strict_loads: Any, exc_cls: Any) -> Dict[str, Any]:
    if not state_path.is_file():
        raise exc_cls(f"Stato sessione assente per {ticket.session_id}.")
    state = strict_loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or (state.get("closed") and not allow_closed):
        raise exc_cls("Sessione Tensor-RSI chiusa o stato corrotto.")
    if allow_exp_closed and (eff_now - ticket.issued_at > ticket.ttl_seconds) and not state.get("closed"):
        raise exc_cls("State-Ticket fuori finestra temporale (TTL).")
    if int(state.get("active_step_seq", -1)) != ticket.step_seq or not hmac.compare_digest(str(state.get("active_ticket_sha256", "")), raw_sha):
        raise exc_cls("TICKET_REPLAY_DETECTED: step_seq o ticket_sha256 non attivo.")
    if state.get("baseline_state_sha256") != ticket.baseline_state_sha256 or state.get("policy_cell_hash") != ticket.policy_cell_hash:
        raise exc_cls("Baseline SHA-256 o PolicyCell alterati tra i turni.")
    return state

def parse_verified_active_file(active_path: Path, key_path: Any, allow_expired: bool, verify_fn: Any, unlink_fn: Any, strict_loads: Any, exc_cls: Any) -> Optional[Dict[str, Any]]:
    try:
        payload = strict_loads(active_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise exc_cls(f"ACTIVE_SESSION_CONFLICT: ACTIVE.json illeggibile o corrotto ({exc}).") from exc
    if not isinstance(payload, dict):
        raise exc_cls("ACTIVE_SESSION_CONFLICT: ACTIVE.json deve contenere un oggetto JSON.")
    verify_fn(payload, key_path)
    if not allow_expired and int(time.time()) > int(payload["expires_at"]) and payload.get("accepted") is False:
        unlink_fn(active_path, raise_on_error=False)
        return None
    return payload

def next_ledger_prev_hash(ledger_p: Path, read_last_fn: Any, exc_cls: Any) -> str:
    if not (ledger_p.is_file() and ledger_p.stat().st_size > 0):
        return "0" * 64
    last = read_last_fn(ledger_p)
    if not isinstance(last, dict) or not str(last.get("record_hash", "")).strip():
        raise exc_cls("LEDGER_CHAIN_CORRUPT: coda tensor_rsi_ledger.jsonl invalida.")
    return str(last["record_hash"])

def validate_segment_id(session_id: str, candidate_id: str, id_re: Any) -> Tuple[str, str]:
    c_sid, c_cid = str(session_id or "").strip(), str(candidate_id or "").strip()
    for seg in (c_sid, c_cid):
        if seg in ("", ".", "..") or seg.endswith(".") or ".." in seg or not id_re.fullmatch(seg):
            raise ValueError(f"Identificativo session/candidate non valido: {session_id!r}/{candidate_id!r}")
    return c_sid, c_cid

def _ensure_safe_subdir(sub: Path, dn: str, reparse_fn: Any) -> bool:
    if reparse_fn(sub):
        raise ValueError(f"Sottodirectory candidato symlink/reparse vietata: {sub}")
    return dn != "__pycache__"

def scan_cand_tree(cand_dir: Path, ignored_suffixes: Tuple[str, ...], reparse_fn: Any, val_rel_fn: Any) -> Dict[str, bytes]:
    payloads: Dict[str, bytes] = {}
    for dp, dns, fns in os.walk(cand_dir, followlinks=False):
        dp_p = Path(dp)
        if "__pycache__" in dp_p.parts:
            dns[:] = []
            continue
        dns[:] = [dn for dn in sorted(dns) if _ensure_safe_subdir(dp_p / dn, dn, reparse_fn)]
        for fn in sorted(fns):
            fp = dp_p / fn
            if reparse_fn(fp):
                raise ValueError(f"File candidato symlink/reparse vietato: {fp}")
            if fp.suffix.lower() not in ignored_suffixes:
                payloads[val_rel_fn(fp.relative_to(cand_dir).as_posix())] = fp.read_bytes()
    return payloads

def acs_spike_match(cur_tok: int, prev_tok: int, steps: int, acs: Dict[str, Any], fg_data: Dict[str, Any]) -> bool:
    epoch, z3_pre, z3_post = int(fg_data.get("compaction_epoch", 0)), int(fg_data.get("z3_pre_epoch", -1)), int(fg_data.get("z3_post_epoch", -1))
    if (z3_pre >= 0 and z3_pre == epoch) or (z3_post >= 0 and z3_post == epoch):
        return True
    last_vel, direct_vel = max(0, int(fg_data.get("last_velocity_delta", 0))), (max(0, cur_tok - prev_tok) if prev_tok > 0 else 0)
    jump = int(acs.get("velocity_jump", acs.get("vel_delta", 60_000)))
    v_floor = int(acs.get("velocity_floor", acs.get("vel_cur", 375_000)))
    s_floor = int(acs.get("velocity_step_floor", acs.get("vel_steps", 185)))
    return (cur_tok >= v_floor or steps >= s_floor) and (last_vel >= jump or direct_vel >= jump)

def resolve_fg_numbers(tok_ov: Optional[int], stp_ov: Optional[int], fg_data: Dict[str, Any]) -> Tuple[int, int, int]:
    cur_tok = max(0, int(tok_ov if tok_ov is not None else fg_data.get("last_actual_tokens", 0)))
    prev_tok = int(fg_data.get("prev_actual_tokens", 0)) if tok_ov is None else 0
    steps = max(0, int(stp_ov if stp_ov is not None else (fg_data.get("steps") or fg_data.get("fallback_steps", 0))))
    return cur_tok, prev_tok, steps

def select_cell_ops(zone: str, intent: str, track: str, file_count: int, track_ops: Tuple[str, ...]) -> Tuple[str, ...]:
    if zone == "Z3" or intent == "AUDIT_RO":
        return ()
    if track == "DOC_TRACK":
        return ("OP_DOC_ALIGN",) if (not track_ops or "OP_DOC_ALIGN" in track_ops) else ()
    if zone in ("Z1", "Z2") or file_count >= 3:
        preferred = ("ISOLATED_SUBAGENT_SLICE", "SURGICAL_LOCAL_PATCH", "TEST_PORTFOLIO_OPTIMIZE")
        return tuple(o for o in preferred if not track_ops or o in track_ops)
    return track_ops or ("SURGICAL_LOCAL_PATCH", "DECOMPOSITION_HELPER_EXTRACT", "TEST_PORTFOLIO_OPTIMIZE", "ISOLATED_SUBAGENT_SLICE")

def evaluate_tier1_pairs(base_pairs: Tuple[Tuple[str, float], ...], curr_pairs: Tuple[Tuple[str, float], ...]) -> Tuple[List[str], bool]:
    regressions, improved = [], False
    for (name, b_val), (_, c_val) in zip(base_pairs, curr_pairs):
        if not (_math.isfinite(b_val) and _math.isfinite(c_val)):
            regressions.append(f"{name}:non_finite")
        elif c_val + 1e-12 < b_val:
            regressions.append(f"{name}:{b_val:.4f}->{c_val:.4f}")
        elif c_val > b_val + 1e-12:
            improved = True
    return regressions, improved


class NoveltyGate:
    """Filtro hash strutturale AST per evitare iterazioni duplicate in RSI."""

    def __init__(self, initial_hashes: Optional[Any] = None) -> None:
        self._seen: set[str] = set(initial_hashes or ())

    def fingerprint(self, files_map: Dict[str, str]) -> str:
        import ast, hashlib

        parts = []
        for k, txt in sorted(files_map.items()):
            try:
                digest = hashlib.sha256(ast.dump(ast.parse(txt), include_attributes=False).encode("utf-8")).hexdigest() if (k.endswith(".py") or not k) else hashlib.sha256(txt.replace("\r\n", "\n").encode("utf-8")).hexdigest()
            except SyntaxError:
                digest = hashlib.sha256(txt.replace("\r\n", "\n").encode("utf-8")).hexdigest()
            parts.append(f"{k}:{digest}")
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

    def is_novel(self, files_map: Dict[str, str], *, register: bool = True) -> Tuple[bool, str]:
        fp = self.fingerprint(files_map)
        if fp in self._seen:
            return False, fp
        if register:
            self._seen.add(fp)
        return True, fp


def _load_ssot_acs(workspace_root: Path, allow_staging_overlay: bool = False) -> Dict[str, Any]:
    import math
    cfg: Dict[str, Any] = {
        "z1_tokens": 120_000, "z1_steps": 18,
        "z2_tokens": 180_000, "z2_steps": 28,
        "z3_tokens": 260_000, "z3_steps": 40,
        "vel_delta": 35_000, "vel_cur": 90_000, "vel_steps": 6,
        "cooldown_s": 120.0, "epoch_baseline_tokens": 0,
        "fallback_steps": {"z1": 18, "z2": 28, "z3": 40},
    }
    rels = ((".staging", "nk_genome", "configs", "saturation_thresholds.json"), ("nk_genome", "configs", "saturation_thresholds.json")) if allow_staging_overlay else (("nk_genome", "configs", "saturation_thresholds.json"),)
    doc: Optional[Dict[str, Any]] = None
    for rel in rels:
        cand = Path(workspace_root).joinpath(*rel)
        if cand.is_file():
            try:
                parsed = json.loads(cand.read_text(encoding="utf-8-sig"))
                if isinstance(parsed, dict):
                    doc = parsed
                    break
            except (OSError, ValueError):
                continue
    if doc is None:
        return cfg
    prof = (os.environ.get("NK_MODEL_PROFILE") or "generation").strip().lower() or "generation"
    aliases = doc.get("profile_aliases") if isinstance(doc.get("profile_aliases"), dict) else {}
    eff_prof = str(aliases.get(prof, prof)).strip().lower()
    profiles = doc.get("profiles") if isinstance(doc.get("profiles"), dict) else {}
    prof_entry = profiles.get(prof) or profiles.get(eff_prof)
    acs = dict(doc.get("autonomous_context_shield") or {}) if isinstance(doc.get("autonomous_context_shield"), dict) else {}
    if isinstance(prof_entry, dict) and isinstance(prof_entry.get("autonomous_context_shield"), dict):
        acs.update(prof_entry["autonomous_context_shield"])
    for key in ("z1_tokens", "z1_steps", "z2_tokens", "z2_steps", "z3_tokens", "z3_steps", "epoch_baseline_tokens"):
        v = acs.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and v >= 0:
            cfg[key] = int(v)
    for dst_k, src_k in (("vel_delta", "velocity_jump"), ("vel_cur", "velocity_floor"), ("vel_steps", "velocity_step_floor")):
        v = acs.get(src_k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and v >= 0:
            cfg[dst_k] = int(v)
    raw_cd = acs.get("cooldown_s")
    if isinstance(raw_cd, (int, float)) and not isinstance(raw_cd, bool) and math.isfinite(float(raw_cd)) and raw_cd >= 0:
        cfg["cooldown_s"] = float(raw_cd)
    raw_fb = acs.get("fallback_steps")
    if isinstance(raw_fb, dict):
        cfg["fallback_steps"] = {k: int(raw_fb.get(k, cfg[f"{k}_steps"])) for k in ("z1", "z2", "z3")}
    else:
        cfg["fallback_steps"] = {"z1": cfg["z1_steps"], "z2": cfg["z2_steps"], "z3": cfg["z3_steps"]}
    return cfg


def _read_fastguard_for_policy(conversation_id: Optional[str]) -> Dict[str, Any]:
    from _internal.nk_common.io import is_reparse_entry
    from _internal.nk_common.paths import get_hooks_temp_dir_common

    raw_cid = str(conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not raw_cid or len(raw_cid) > 64 or not all(ch.isalnum() or ch in "_-" for ch in raw_cid):
        return {}
    fg_p = get_hooks_temp_dir_common(create=False) / f"fastguard_{raw_cid}.json"
    if not fg_p.is_file() or is_reparse_entry(fg_p):
        return {}
    try:
        parsed = json.loads(fg_p.read_text(encoding="utf-8-sig"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def build_policy_cell(
    workspace_root: Union[str, Path], classified_track: ClassifiedTrackLiteral, *,
    model_tier: Optional[str] = None, acs_zone: Optional[ACSZoneLiteral] = None,
    conversation_id: Optional[str] = None, is_micro: bool = False,
    tokens_override: Optional[int] = None, steps_override: Optional[int] = None, allow_staging_overlay: bool = False,
) -> PolicyCell:
    """Costruisce la PolicyCell deterministica dalla SSOT saturation_thresholds.json e fastguard_<cid>.json."""
    import hashlib
    from _internal.tensor_rsi.intent_classifier import resolve_intent_category

    root = Path(workspace_root)
    cfg_v3 = load_tensor_v3_config(root, allow_staging_overlay=allow_staging_overlay)
    profile_map, tier_caps = get_model_tier_maps(root)
    raw_t = str(model_tier or os.environ.get("NK_MODEL_TIER", "") or os.environ.get("NK_MODEL_PROFILE", "") or "generation").strip().lower()
    eff_tier: ModelTierLiteral = profile_map.get(raw_t, "STANDARD")  # type: ignore[assignment]
    acs = _load_ssot_acs(root, allow_staging_overlay=allow_staging_overlay)
    fg_data = _read_fastguard_for_policy(conversation_id) if (tokens_override is None and steps_override is None) else {}
    cur_tok, prev_tok, steps = resolve_fg_numbers(tokens_override, steps_override, fg_data)
    spike_hit = bool(fg_data) and acs_spike_match(cur_tok, prev_tok, steps, acs, fg_data)
    eff_zone: ACSZoneLiteral = acs_zone if acs_zone in ("Z0", "Z1", "Z2", "Z3") else ("Z3" if spike_hit or cur_tok >= int(acs["z3_tokens"]) or steps >= int(acs["z3_steps"]) else ("Z2" if cur_tok >= int(acs["z2_tokens"]) or steps >= int(acs["z2_steps"]) else ("Z1" if cur_tok >= int(acs["z1_tokens"]) or steps >= int(acs["z1_steps"]) else "Z0")))  # type: ignore[assignment]
    ctw = cfg_v3.get("classified_track_weights", {}).get(classified_track, {})
    intent_track: IntentTrackLiteral = str(ctw.get("intent_track", "DOC_TRACK" if classified_track == "DOC_SPEC" else "CODE_TRACK"))  # type: ignore[assignment]
    intent_cat = resolve_intent_category(classified_track, is_micro=is_micro)
    z_row = (cfg_v3.get("policy_matrix") or {}).get(eff_zone, {}).get(eff_tier) or (cfg_v3.get("policy_matrix") or {}).get(eff_zone, {}).get("DEFAULT") or {}
    is_ro_or_z3 = eff_zone == "Z3" or intent_cat == "AUDIT_RO"
    raw_fields: Dict[str, Any] = {
        "intent": intent_cat, "intent_track": intent_track, "classified_track": classified_track,
        "model_tier": eff_tier, "acs_zone": eff_zone,
        "max_rsi_iterations": 0 if is_ro_or_z3 else max(0, min(4, int(z_row.get("max_rsi_iterations_micro" if intent_cat == "MICRO_VIBE" else "max_rsi_iterations_code", 2 if eff_zone == "Z0" else 1)))),
        "max_in_context_branches": 0 if eff_zone == "Z3" else (min(1, int(z_row.get("max_in_context_branches", 1))) if (intent_cat == "AUDIT_RO" or eff_zone in ("Z1", "Z2")) else max(0, min(3, int(z_row.get("max_in_context_branches", 2))))),
        "delegate_subagent_slices": False if is_ro_or_z3 else bool(z_row.get("delegate_subagent_slices", True)),
        "subagent_slice_token_cap": max(128, min(1200, int(z_row.get("subagent_slice_token_cap", tier_caps.get(eff_tier, 1200))))),
        "max_subagent_fanout": 0 if is_ro_or_z3 else max(0, min(3, int(z_row.get("max_subagent_fanout", 2)))),
        "pytest_mode": "SKIP_READONLY" if is_ro_or_z3 else str(z_row.get("pytest_mode", "TARGETED_SLICE")),
        "recommend_compact": bool(z_row.get("recommend_compact", eff_zone in ("Z2", "Z3"))),
        "halt_for_handoff": bool(eff_zone == "Z3" or z_row.get("halt_for_handoff", False)),
    }
    return PolicyCell(**raw_fields, policy_cell_hash=hashlib.sha256(json.dumps(raw_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest())


def allowed_operators_for_cell(cell: PolicyCell, *, file_count: int = 1, workspace_root: Optional[Union[str, Path]] = None) -> Tuple[MacroOperatorLiteral, ...]:
    ops_cfg = load_tensor_v3_config(workspace_root).get("macro_operators", ())
    t_ops = tuple(str(o["name"]) for o in ops_cfg if isinstance(o, dict) and cell.intent_track in (o.get("tracks") or ()) and o.get("bandit_eligible") is not False)
    return select_cell_ops(cell.acs_zone, cell.intent, cell.intent_track, file_count, t_ops)  # type: ignore[return-value]


def select_prior_signature(*, sast_critical: int = 0, tests_failed: int = 0, cc_or_loc_issue: bool = False, k_mut: float = 1.0, c_branch: float = 1.0, acs_zone: ACSZoneLiteral = "Z0", file_count: int = 1, is_doc_track: bool = False) -> str:
    if is_doc_track:
        return "doc_track"
    if acs_zone in ("Z1", "Z2") or file_count >= 3:
        return "high_context_or_multifile"
    if sast_critical > 0 or tests_failed > 0:
        return "sast_or_test_local"
    return "complexity_or_loc" if cc_or_loc_issue else ("coverage_or_mutation" if (k_mut < 0.85 or c_branch < 0.82) else "sast_or_test_local")


def select_operator_cold_warm(history: Any, allowed_ops: Any, **kwargs: Any) -> ColdWarmDecision:
    _ = kwargs
    ops = tuple(allowed_ops)
    if not ops:
        raise ValueError("allowed_ops must not be empty")
    return ColdWarmDecision(
        regime="COLD", n_samples=len(history or ()), selected_operator=ops[0],
        allowed_operators=ops, predicted_accept_prob=0.5, wilson_lcb_95=0.0, ucb_score=0.5,
        thompson_seed_digest=None, calibration_degraded=False, voi_ratio=None, voi_should_stop=False,
    )


def check_conservation_invariants(base_counts: Dict[str, int], curr_counts: Dict[str, int], *, approved_reduction: bool = False) -> Tuple[bool, Tuple[str, ...]]:
    if approved_reduction:
        return True, ()
    comp_ok = "contracts_covered" in curr_counts and int(curr_counts.get("contracts_covered", 0)) >= int(base_counts.get("contracts_covered", 0)) and int(curr_counts.get("tests_total", 0)) >= 35
    keys: Tuple[str, ...] = ("doc_link_count", "skill_count") if comp_ok else ("tests_total", "assert_count", "doc_link_count", "skill_count")
    dropped = [f"{k}:{base_counts.get(k, 0)}->{curr_counts.get(k, 0)}" for k in keys if int(curr_counts.get(k, 0)) < int(base_counts.get(k, 0))]
    return (not dropped), tuple(dropped)
