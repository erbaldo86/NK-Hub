# -*- coding: utf-8 -*-
"""
Contratti IPC, S-OMEGA v1.1 (Grant, Tier, Broker, MCP, Coda) e schemi Pydantic v2 per NK Hub (Core ABI: 1.0.0-Generation).
Tutti i modelli applicano la validazione rigorosa e supportano Mode A, B, C e D.
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple, TypeVar
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator


CONTRACTS_SCHEMA_VERSION: str = "1.0.0-Generation"
ExecutionModeLiteral = Literal["mode_a", "mode_b", "mode_c", "mode_d", "verify"]
MetaPromptFSMStateLiteral = Literal["IDLE", "REFINE", "AWAIT_CONFIRM", "CONFIRMED", "BYPASSED"]
MetaPromptGateModeLiteral = Literal["CONFIRM", "ECHO", "OFF", "BYPASS", "SINGLE_GATE_MODE_D"]
ExecutionLaneLiteral = Literal["DIRECT_RO", "FAST_LOCAL", "ORCHESTRATED"]
ADRModeLiteral = Literal["ADR_NONE", "ADR_LITE", "ADR_COUNCIL"]
EffectiveTierLiteral = Literal["TIER_A", "TIER_B", "TIER_C", "TIER_REDLINE"]
UxModeLiteral = Literal["vibe", "pro"]
MissionKindLiteral = Literal["M1_NEW_APP", "M2_ADD_FEATURE", "M3_FIX_BUG", "M4_AUDIT_PRE_GO_LIVE", "M5_RESUME", "M6_EXPLAIN_RO", "UNKNOWN"]


class IntakeSignalV1(BaseModel):
    """Contratto IPC strutturato per L0-REFINE e intervista guidata Vibe Coding 1.1.0."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    schema_version: Literal["v1"] = "v1"
    mission_kind: MissionKindLiteral = "UNKNOWN"
    status: Literal["READY", "NEEDS_REFINE", "SKIPPED"] = "READY"
    data_isolation: Literal["multi_user_rbac", "multi_tenant", "single_user_local"] = "multi_user_rbac"
    questions: List[Dict[str, Any]] = Field(default_factory=list)
    answers: Dict[str, Any] = Field(default_factory=dict)
    missing_slots: List[str] = Field(default_factory=list)
    derived_invariants: List[str] = Field(default_factory=list)
    extra_scopes: List[str] = Field(default_factory=list)


class MetaPromptGateContract(BaseModel):
    """Contratto IPC per il Livello 0 del Meta-Prompt Gate."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    brief_id: str = "IB-DEFAULT"
    fsm_state: MetaPromptFSMStateLiteral = "REFINE"
    gate_mode: MetaPromptGateModeLiteral = "CONFIRM"
    enabled: bool = True
    bypassed: bool = False
    bypass_reason: Optional[str] = Field(default=None, description="Motivo deterministico del bypass L0")
    bypass_scope: Literal["NONE", "L0_GATE_ONLY", "STATE_HANDOFF_STANDBY", "EXECUTE_HANDOFF_SERIALIZE"] = "NONE"
    auto_bypass_eligible: bool = False
    standby_mode: bool = Field(default=False, description="True se il Gate L0 opera in modalita passiva STANDBY")
    conceptual_mirror: str
    optimized_meta_prompt: str
    requirements_r_ids: List[str] = Field(default_factory=list)
    voice_corrections_applied: List[str] = Field(default_factory=list)
    out_of_scope: List[str] = Field(default_factory=list)
    ambiguities: List[str] = Field(default_factory=list)
    recommended_mode: ExecutionModeLiteral = "mode_c"
    primary_agent: str = "NK-Python-Async-Builder"
    matched_skills: List[str] = Field(default_factory=list)
    native_subagent: str = "NK-Builder-Agent"
    tools_allowed: List[str] = Field(default_factory=list)
    intrinsic_protocols: List[str] = Field(default_factory=list)
    autonomous_slash_equivalence: Dict[str, bool] = Field(default_factory=dict)
    intent_hash_sha256: str = ""
    ttl_seconds: int = Field(default=1800, ge=60)
    classified_track: Optional[Literal["IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"]] = None
    intent_track: Optional[Literal["IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"]] = None
    rsi_profile: Optional[str] = None
    mission_brief_pointer: Optional[str] = None
    recommended_regime: Optional[Literal["R0", "R1", "R2", "R3", "R4"]] = None
    regime_rationale: Optional[str] = None
    quota_impact: Optional[Literal["LOW", "MEDIUM", "HIGH"]] = None
    execution_lane: Optional[ExecutionLaneLiteral] = None
    adr_mode: Optional[ADRModeLiteral] = None
    effective_tier: Optional[EffectiveTierLiteral] = None
    adr_context_passive: str = ""
    ux_mode: UxModeLiteral = "pro"
    mission_kind: Optional[MissionKindLiteral] = None
    intake: Optional[IntakeSignalV1] = None


class IPCPointerReturn(BaseModel):
    """Contratto compatto di ritorno per puntatori IPC sotto 80 token."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    status: Literal["OK", "ERROR"] = "OK"
    pointer_uri: str
    sha256: str
    crc32: int
    byte_size: int
    mime_type: str = "application/octet-stream"


FaultCandidate = Tuple[str, float]


class OchiaiDiagnosticPayload(BaseModel):
    """Payload diagnostico ad alta densita garantito sotto la soglia di 80 token."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", allow_inf_nan=False)

    top_fault: str = Field(description="Identificativo dell'istruzione con massima sospettosita Ochiai")
    ochiai_score: float = Field(ge=0.0, le=1.0)
    spectrum_tuple: Tuple[int, int, int, int] = Field(description="(n_ef, n_ep, n_nf, n_np)")
    top_candidates: List[FaultCandidate] = Field(description="Lista di (statement, score)", max_length=5)
    flaky_filtered_count: int = Field(ge=0, default=0)

    @field_validator("spectrum_tuple", mode="before")
    @classmethod
    def _coerce_spectrum_tuple(cls, val: Any) -> Any:
        """Converte list JSON in tuple preservando la validazione strict sugli elementi."""
        return tuple(val) if isinstance(val, list) else val

    @field_validator("top_candidates", mode="before")
    @classmethod
    def _coerce_top_candidates(cls, val: Any) -> Any:
        """Converte coppie list JSON in tuple preservando la validazione strict sugli elementi."""
        if not isinstance(val, list):
            return val
        return [tuple(item) if isinstance(item, list) else item for item in val]

    def to_compact_json(self) -> str:
        """Restituisce la rappresentazione JSON compatta escapata (< 80 token)."""
        payload_dict: Dict[str, Any] = {
            "flt": self.top_fault,
            "och": round(self.ochiai_score, 4),
            "spec": list(self.spectrum_tuple[:4]),
            "top": [[stmt, round(score, 4)] for stmt, score in self.top_candidates],
            "flk": self.flaky_filtered_count,
        }
        return json.dumps(payload_dict, separators=(",", ":"), ensure_ascii=False)

    def estimate_token_count(self) -> int:
        """Stima il conteggio dei token sulla base della lunghezza in caratteri."""
        return math.ceil(len(self.to_compact_json()) / 3.2)


class TwoPhaseCommitPrepare(BaseModel):
    """Contratto della Fase 1 (Prepare) per il motore transazionale 2PC."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    transaction_id: str
    target_path: str
    staging_path: str
    expected_sha256: str
    crc32: int
    timeout_ms: int = 5000
    timestamp_utc: float


class TwoPhaseCommitVerdict(BaseModel):
    """Contratto della Fase 2 (Commit o Abort) per il motore transazionale 2PC."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    transaction_id: str
    verdict: Literal["COMMIT", "ABORT"]
    reason: Optional[str] = None
    committed_path: Optional[str] = None
    execution_time_ms: float = 0.0


class RoutingIntentContract(BaseModel):
    """Contratto di classificazione del routing per Mode A, B, C e D."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    recommended_mode: Literal["mode_a", "mode_b", "mode_c", "mode_d", "verify"] = "mode_c"
    is_discovery: bool = False
    read_only: bool = False
    primary_agent: str = "NK-Python-Async-Builder"
    classified_track: Optional[Literal["IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"]] = None
    intent_track: Optional[Literal["IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"]] = None
    rsi_profile: Optional[str] = None
    recommended_regime: Optional[Literal["R0", "R1", "R2", "R3", "R4"]] = None
    regime_rationale: Optional[str] = None
    quota_impact: Optional[Literal["LOW", "MEDIUM", "HIGH"]] = None
    execution_lane: Optional[ExecutionLaneLiteral] = None
    adr_mode: Optional[ADRModeLiteral] = None
    effective_tier: Optional[EffectiveTierLiteral] = None
    adr_context_passive: str = ""


class RSIDefectVector(BaseModel):
    """Vettore dei difetti allineato a rsi_convergence_engine."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    sast_critical: int = Field(default=0, ge=0)
    tests_failed: int = Field(default=0, ge=0)
    tests_passed: int = Field(default=0, ge=0)
    tests_total: int = Field(default=0, ge=0)
    contract_violations: int = Field(default=0, ge=0)
    high_findings: int = Field(default=0, ge=0)
    medium_findings: int = Field(default=0, ge=0)
    low_findings: int = Field(default=0, ge=0)
    doc_drift: int = Field(default=0, ge=0)
    poc_confirmed_exploits: int = Field(default=0, ge=0)
    semantic_drift_findings: int = Field(default=0, ge=0)
    hallucinated_refs: int = Field(default=0, ge=0)
    deception_gaming_count: int = Field(default=0, ge=0)
    measured_components: List[str] = Field(default_factory=list)
    unmeasured_components: List[str] = Field(default_factory=list)

    def effective_totals(self) -> Tuple[int, int]:
        """Restituisce la coppia (tests_passed, tests_total) normalizzata senza default sintetici."""
        if self.tests_total > 0:
            return self.tests_passed, self.tests_total
        computed_total = self.tests_passed + self.tests_failed
        if computed_total > 0:
            return self.tests_passed, computed_total
        return 0, 0


class RSIIterationRecord(BaseModel):
    """Singolo record crittografico di iterazione per il ledger RSI."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    session_id: str = "RSI-DEFAULT"
    iteration: int = Field(ge=0)
    mode: str = "mode_a"
    defects: RSIDefectVector = Field(default_factory=RSIDefectVector)
    delta_k: int = Field(default=0, ge=0)
    fitness_q: float = Field(default=100.0, ge=0.0, le=100.0)
    q_v2: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    g_hard: Optional[int] = Field(default=None, ge=0, le=1)
    delta_hard: Optional[int] = Field(default=None, ge=0)
    certification_tier: Optional[str] = None
    state_hash: str = ""
    verdict: str = "CONVERGED_OPTIMAL"
    rolled_back: bool = False
    prev_hash: str = "0" * 64
    record_hash: str = ""
    timestamp: float = Field(default_factory=time.time)

    @field_validator("defects", mode="before")
    @classmethod
    def _validate_defects(cls, val: Any) -> Any:
        if isinstance(val, RSIDefectVector):
            return val
        if isinstance(val, dict):
            return RSIDefectVector(**val)
        if hasattr(val, "model_dump") and type(val).__name__ == "RSIDefectVector":
            return RSIDefectVector(**val.model_dump())
        return val

    def to_hash_payload(self) -> Dict[str, Any]:
        """Restituisce il dizionario canonico escludendo i campi opzionali None per l'hash chain."""
        return self.model_dump(exclude_none=True)


class RSISessionReport(BaseModel):
    """Rapporto finale di convergenza RSI con supporto esplicito a mode_d."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    session_id: str
    mode: str = "mode_a"
    max_iterations: int = Field(default=4, ge=0)
    iterations_used: int = Field(default=0, ge=0)
    converged: bool = True
    final_status: str = "CONVERGED_OPTIMAL"
    initial_delta: int = Field(default=0, ge=0)
    final_delta: int = Field(default=0, ge=0)
    initial_fitness_q: float = Field(default=100.0, ge=0.0, le=100.0)
    final_fitness_q: float = Field(default=100.0, ge=0.0, le=100.0)
    final_q_v2: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    final_g_hard: Optional[int] = Field(default=None, ge=0, le=1)
    rollbacks_count: int = Field(default=0, ge=0)
    cycle_detected: bool = False
    visited_hashes: List[str] = Field(default_factory=list)
    history: List[RSIIterationRecord] = Field(default_factory=list)

    @field_validator("history", mode="before")
    @classmethod
    def _validate_history(cls, val: Any) -> Any:
        if not isinstance(val, list):
            return val
        coerced: List[Any] = []
        for item in val:
            if isinstance(item, RSIIterationRecord):
                coerced.append(item)
            elif isinstance(item, dict):
                coerced.append(RSIIterationRecord(**item))
            elif hasattr(item, "model_dump") and type(item).__name__ == "RSIIterationRecord":
                coerced.append(RSIIterationRecord(**item.model_dump()))
            else:
                coerced.append(item)
        return coerced


_STRICT_CFG = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)


def _coerce_list_to_tuple(val: Any) -> Any:
    """Converte list JSON in tuple preservando il rifiuto strict su altri tipi."""
    return tuple(val) if isinstance(val, list) else val


_T = TypeVar("_T")
_StrictTuple = Annotated[Tuple[_T, ...], BeforeValidator(_coerce_list_to_tuple)]
_Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_ConvIdStr = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$")]
_GrantIdStr = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class SessionAuthGrantV1(BaseModel):
    """Contratto firmato HMAC per grant di sessione Tier B/All."""

    model_config = _STRICT_CFG

    version: Literal["v1"] = "v1"
    grant_id: _GrantIdStr
    conv_id: _ConvIdStr
    repo_hash12: str = Field(pattern=r"^[0-9a-f]{12}$")
    user_prompt_sha256: _Sha256Hex
    plan_sha256: _Sha256Hex
    scope_prefixes: _StrictTuple[str] = Field(min_length=1)
    allowed_tier: Literal["TIER_B_ONLY", "TIER_B_AUTO_EXT", "TIER_B_OVERNIGHT", "TIER_ALL"] = "TIER_ALL"
    issued_at: float = Field(gt=0.0)
    ttl_sec: int = Field(default=28800, ge=1, le=50400)
    expires_at: float = Field(gt=0.0)
    max_promotions: int = Field(default=100, ge=1, le=100)
    l0_brief_id: Optional[str] = Field(default=None, pattern=r"^IB-[0-9]{8}-[A-F0-9]{6}$")
    hmac_sha256: _Sha256Hex

    @field_validator("conv_id")
    @classmethod
    def _reject_default_conv_id(cls, val: str) -> str:
        if val.lower().startswith("default_"):
            raise ValueError("conv_id 'default_*' non consentito in SessionAuthGrantV1")
        return val

    @model_validator(mode="after")
    def _validate_expiry_window(self) -> "SessionAuthGrantV1":
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at deve essere strettamente maggiore di issued_at")
        return self


class TierClassificationResultV1(BaseModel):
    """Risultato deterministico del classificatore 4-Tier (A/B/C/REDLINE) con chiusura AST."""

    model_config = _STRICT_CFG

    schema_version: Literal["v1"] = "v1"
    effective_tier: Literal["TIER_A", "TIER_B", "TIER_C", "TIER_REDLINE"]
    target_paths: _StrictTuple[str] = Field(default_factory=tuple)
    tier_redline_paths: _StrictTuple[str] = Field(default_factory=tuple)
    tier_c_paths: _StrictTuple[str] = Field(default_factory=tuple)
    tier_b_paths: _StrictTuple[str] = Field(default_factory=tuple)
    tier_a_paths: _StrictTuple[str] = Field(default_factory=tuple)
    reverse_closure_hits: _StrictTuple[str] = Field(default_factory=tuple)
    requires_human_approval: bool = False
    broker_eligible: bool = False
    reason: str = ""


class BrokerPromotionRequestV1(BaseModel):
    """Richiesta tipizzata al Sovereign Token Broker per promozione autonoma."""

    model_config = _STRICT_CFG

    schema_version: Literal["v1"] = "v1"
    conv_id: _ConvIdStr
    grant_id: _GrantIdStr
    lane_id: str = Field(min_length=1, max_length=64)
    batch_id: str = Field(default="", max_length=128)
    target_paths: _StrictTuple[str] = Field(min_length=1)
    staging_manifest_sha256: _Sha256Hex
    tier_result: Optional[TierClassificationResultV1] = None
    requested_at: float = Field(gt=0.0)


class ReportSignatureV1(BaseModel):
    """Firma HMAC-SHA256 domain-separated allegata ai report e alle ricevute MCP."""

    model_config = _STRICT_CFG

    version: Literal["v1"] = "v1"
    domain: str = Field(min_length=1)
    repo_hash12: str = Field(pattern=r"^[0-9a-f]{12}$")
    staging_manifest_sha256: str = ""
    issued_at: float = Field(gt=0.0)
    hmac_sha256: _Sha256Hex


class SovereignMCPReceiptV1(BaseModel):
    """Ricevuta deterministica restituita dai tool nk-sovereign-mcp."""

    model_config = _STRICT_CFG

    schema_version: Literal["v1"] = "v1"
    tool_name: str = Field(min_length=1, max_length=64)
    status: Literal["OK", "DENIED", "BLOCKED", "ERROR"]
    conv_id: str = Field(min_length=1, max_length=64)
    lane_id: str = ""
    tier: Literal["TIER_A", "TIER_B", "TIER_C", "TIER_REDLINE"] = "TIER_A"
    exit_code: int = 0
    reason: str = "ok"
    ledger_seq: int = Field(default=0, ge=0)
    ledger_record_hash: str = ""
    staging_manifest_sha256: str = ""
    details: Dict[str, Any] = Field(default_factory=dict)
    timestamp_utc: float = Field(gt=0.0)
    report_signature: Optional[ReportSignatureV1] = None


class AutonomousQueueStateV1(BaseModel):
    """Stato della coda autonoma di esecuzione wave e consumo promozioni."""

    model_config = _STRICT_CFG

    schema_version: Literal["v1", "v2"] = "v1"
    queue_id: str = Field(min_length=1, max_length=64)
    conv_id: _ConvIdStr
    active_wave: str = Field(default="W1", max_length=32)
    status: Literal[
        "IDLE", "RUNNING", "PAUSED_TIER_C", "PAUSED_COMPACT", "PAUSED_LS_UNREACHABLE", "COMPLETED", "FAILED", "REVOKED", "STOPPED"
    ] = "IDLE"
    pending_lanes: _StrictTuple[str] = Field(default_factory=tuple)
    completed_lanes: _StrictTuple[str] = Field(default_factory=tuple)
    failed_lanes: _StrictTuple[str] = Field(default_factory=tuple)
    used_promotions: int = Field(default=0, ge=0, le=100)
    max_promotions: int = Field(default=100, ge=1, le=100)
    updated_at: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _validate_promotion_quota(self) -> "AutonomousQueueStateV1":
        if self.used_promotions > self.max_promotions:
            raise ValueError("used_promotions non puo superare max_promotions")
        return self


class QueuedJobV2(BaseModel):
    """Singolo job tipizzato per coda autonoma Night-Shift V2."""

    model_config = _STRICT_CFG

    job_id: str = Field(min_length=1, max_length=64)
    lane_id: str = Field(min_length=1, max_length=64)
    prompt: str = ""
    repo_root: str = ""
    target_branch: str = ""
    job_timeout_s: int = Field(default=900, ge=30, le=3600)
    max_retries: int = Field(default=2, ge=0, le=5)
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED", "PAUSED_TIER_C", "SKIPPED"] = "PENDING"
    worker_cid: str = ""
    tier: str = ""
    summary: str = ""


class AutonomousQueueStateV2(AutonomousQueueStateV1):
    """Stato coda autonoma V2 con lista job tipizzata, timeout e cap spawn."""

    model_config = _STRICT_CFG

    schema_version: Literal["v1", "v2"] = "v2"
    mode: Literal["A", "B", "AUTO"] = "AUTO"
    branch: str = ""
    job_timeout_s: int = Field(default=900, ge=30, le=3600)
    spawn_count: int = Field(default=0, ge=0, le=10)
    max_spawns_per_batch: int = Field(default=10, ge=1, le=10)
    jobs: _StrictTuple[QueuedJobV2] = Field(default_factory=tuple)


class AutonomousQueueEnvelopeV1(AutonomousQueueStateV1):
    """Envelope persistito active_queue.json con binding repo_hash12, retry e HMAC."""

    model_config = _STRICT_CFG

    repo_hash12: str = Field(pattern=r"^[0-9a-f]{12}$")
    lane_retries: Dict[str, Annotated[int, Field(ge=0)]] = Field(default_factory=dict)
    pause_reason: str = ""
    queue_hmac: _Sha256Hex


if not __package__:
    _hc_dir = str(Path(__file__).resolve().parent)
    if _hc_dir not in sys.path:
        sys.path.insert(0, _hc_dir)
    from test_grid_contracts import (  # type: ignore[import-not-found,no-redef]
        ActiveContinuationPayloadV2, HandoffPayloadV2, ManifestCriticStateV1,
        ManifestPentadPathsV1, ManifestRSIStateV1, ManifestTopologyV1,
        NKHandoffEnvelopeV2, NKHandoffManifestV1, PassiveStandbyPayloadV2,
        PatchNotesHeadV2, RepoSnapshotV2, RequirementClauseV2, Sha256Hex,
        StagingEntryV2, StagingFileDiffV2, StrictCfg, StrictTuple,
        compute_envelope_sha256, verify_envelope_v2_dict,
    )
else:
    from .test_grid_contracts import (
        ActiveContinuationPayloadV2, HandoffPayloadV2, ManifestCriticStateV1,
        ManifestPentadPathsV1, ManifestRSIStateV1, ManifestTopologyV1,
        NKHandoffEnvelopeV2, NKHandoffManifestV1, PassiveStandbyPayloadV2,
        PatchNotesHeadV2, RepoSnapshotV2, RequirementClauseV2, Sha256Hex,
        StagingEntryV2, StagingFileDiffV2, StrictCfg, StrictTuple,
        compute_envelope_sha256, verify_envelope_v2_dict,
    )
