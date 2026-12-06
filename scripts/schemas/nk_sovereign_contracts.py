# -*- coding: utf-8 -*-
"""Contratti Pydantic v2 strict per S-OMEGA v1.1 (Grant, Tier, Broker, MCP e Coda)."""

from __future__ import annotations

from typing import Annotated, Any, Dict, Literal, Optional, Tuple, TypeVar
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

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
    allowed_tier: Literal["TIER_B_ONLY", "TIER_ALL"] = "TIER_ALL"
    issued_at: float = Field(gt=0.0)
    ttl_sec: int = Field(default=28800, ge=1, le=43200)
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

    schema_version: Literal["v1"] = "v1"
    queue_id: str = Field(min_length=1, max_length=64)
    conv_id: _ConvIdStr
    active_wave: str = Field(default="W1", max_length=32)
    status: Literal["IDLE", "RUNNING", "PAUSED_TIER_C", "PAUSED_COMPACT", "COMPLETED", "FAILED", "REVOKED"] = "IDLE"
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


class AutonomousQueueEnvelopeV1(AutonomousQueueStateV1):
    """Envelope persistito active_queue.json con binding repo_hash12, retry e HMAC."""

    model_config = _STRICT_CFG

    repo_hash12: str = Field(pattern=r"^[0-9a-f]{12}$")
    lane_retries: Dict[str, Annotated[int, Field(ge=0)]] = Field(default_factory=dict)
    pause_reason: str = ""
    queue_hmac: _Sha256Hex
