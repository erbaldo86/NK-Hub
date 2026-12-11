# -*- coding: utf-8 -*-
"""Pacchetto degli schemi Pydantic v2 e contratti Dual Ledgers L0 di NK Hub Generation 1.0.0-Generation."""

from __future__ import annotations

import hashlib
import importlib
import os
import pkgutil
import sys
import time
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple
from pydantic import BaseModel, ConfigDict, Field, JsonValue

__path__ = pkgutil.extend_path(__path__, __name__)

__nk_domain__: str = "DOM-01"
__nk_role__: str = "facade"

TaskStatus = Literal["PENDING", "IN_PROGRESS", "BLOCKED", "COMPLETED", "FAILED", "ROLLED_BACK"]
EventType = Literal["STARTED", "CHECKPOINT", "HEALING_TRIGGERED", "GATE_PASSED", "COMPLETED", "FAILED"]


def canonical_json_bytes(data: Dict[str, Any]) -> bytes:
    """Genera byte JSON UTF-8 deterministici con chiavi ordinate delegando a nk_common.io."""
    try:
        from _internal.nk_common.io import canonical_json_bytes as _canon_bytes
    except ImportError:
        from scripts._internal.nk_common.io import canonical_json_bytes as _canon_bytes
    return _canon_bytes(data)


def sha256_hex(data: bytes) -> str:
    """Calcola il digest esadecimale SHA-256 dei byte forniti."""
    return hashlib.sha256(data).hexdigest()


def _attach_optional_dag_fields(
    core_dict: Dict[str, Any], lane_id: Optional[str], declared_write_set: List[str], target_repo_root: Optional[str],
) -> Dict[str, Any]:
    """Allega i campi opzionali M4 in core_dict solo se valorizzati per retrocompatibilita hash."""
    if lane_id is not None:
        core_dict["lane_id"] = lane_id
    if declared_write_set:
        core_dict["declared_write_set"] = declared_write_set
    if target_repo_root is not None:
        core_dict["target_repo_root"] = target_repo_root
    return core_dict


class TaskDAGNode(BaseModel):
    """Nodo immutabile del grafo aciclico diretto dei task."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    task_id: str = Field(description="Identificatore univoco del task nel DAG")
    parent_ids: List[str] = Field(default_factory=list, description="Lista degli ID dei task genitori")
    action: str = Field(description="Verbo dichiarativo dell'azione")
    target_agent: str = Field(description="Agente NK assegnato al task")
    status: TaskStatus = Field(default="PENDING", description="Stato corrente del nodo")
    payload: Dict[str, JsonValue] = Field(default_factory=dict, description="Configurazione e dati del task")
    created_at: float = Field(default_factory=time.time, description="Timestamp di creazione del nodo")
    payload_hash: str = Field(description="Hash SHA-256 del payload JSON canonico")
    prev_hash: str = Field(description="Hash SHA-256 della voce precedente nel DAG")
    node_hash: str = Field(description="Hash SHA-256 dell'intero contenuto del nodo")
    lane_id: Optional[str] = Field(default=None, description="ID lane parallela assegnata")
    declared_write_set: List[str] = Field(default_factory=list, description="Percorsi relativi in scrittura dichiarati")
    target_repo_root: Optional[str] = Field(default=None, description="Root repository target multi-progetto")

    @classmethod
    def create(
        cls, task_id: str, action: str, target_agent: str, parent_ids: Sequence[str] = (),
        payload: Optional[Dict[str, Any]] = None, prev_hash: str = "0" * 64, status: TaskStatus = "PENDING",
        lane_id: Optional[str] = None, declared_write_set: Sequence[str] = (), target_repo_root: Optional[str] = None,
    ) -> TaskDAGNode:
        """Crea un nuovo nodo DAG e calcola gli hash crittografici."""
        p_dict = payload or {}
        p_hash = sha256_hex(canonical_json_bytes(p_dict))
        write_list = list(map(str, declared_write_set))
        now = time.time()
        core_dict: Dict[str, Any] = _attach_optional_dag_fields(
            {
                "task_id": task_id, "parent_ids": list(parent_ids), "action": action, "target_agent": target_agent,
                "status": status, "payload_hash": p_hash, "prev_hash": prev_hash, "created_at": now,
            },
            lane_id, write_list, target_repo_root,
        )
        n_hash = sha256_hex(canonical_json_bytes(core_dict))
        return cls(
            task_id=task_id, parent_ids=list(parent_ids), action=action, target_agent=target_agent,
            status=status, payload=p_dict, created_at=now, payload_hash=p_hash, prev_hash=prev_hash,
            node_hash=n_hash, lane_id=lane_id, declared_write_set=write_list, target_repo_root=target_repo_root,
        )

    def verify_integrity(self, expected_prev_hash: str) -> bool:
        """Verifica la catena di hash SHA-256 del nodo corrente."""
        if self.prev_hash != expected_prev_hash or sha256_hex(canonical_json_bytes(self.payload)) != self.payload_hash:
            return False
        core_dict: Dict[str, Any] = _attach_optional_dag_fields(
            {
                "task_id": self.task_id, "parent_ids": self.parent_ids, "action": self.action,
                "target_agent": self.target_agent, "status": self.status, "payload_hash": self.payload_hash,
                "prev_hash": self.prev_hash, "created_at": self.created_at,
            },
            self.lane_id, self.declared_write_set, self.target_repo_root,
        )
        return sha256_hex(canonical_json_bytes(core_dict)) == self.node_hash


class ProgressEvent(BaseModel):
    """Evento sequenziale registrato nel Progress Ledger."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    event_id: str = Field(description="Identificatore univoco dell'evento")
    task_id: str = Field(description="Identificatore del task associato")
    step_index: int = Field(ge=0, description="Indice sequenziale dello step")
    event_type: EventType = Field(description="Categoria del ciclo di vita")
    timestamp: float = Field(default_factory=time.time, description="Timestamp di emissione")
    details: Dict[str, JsonValue] = Field(default_factory=dict, description="Dettagli e metriche dell'evento")
    pid: int = Field(default_factory=os.getpid, description="PID del processo")


_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "PIDFileLock": ("_internal.nk_common.ledger_runtime", "PIDFileLock"),
    "TaskLedger": ("_internal.nk_common.ledger_runtime", "TaskLedger"),
    "ProgressLedger": ("_internal.nk_common.ledger_runtime", "ProgressLedger"),
    "_kernel32": ("_internal.nk_common.ledger_runtime", "_kernel32"),
    "PROCESS_QUERY_LIMITED_INFORMATION": ("_internal.nk_common.ledger_runtime", "PROCESS_QUERY_LIMITED_INFORMATION"),
    "STILL_ACTIVE": ("_internal.nk_common.ledger_runtime", "STILL_ACTIVE"),
    "ERROR_ACCESS_DENIED": ("_internal.nk_common.ledger_runtime", "ERROR_ACCESS_DENIED"),
    "INVALID_HANDLE_VALUE": ("_internal.nk_common.ledger_runtime", "INVALID_HANDLE_VALUE"),
}


def _ensure_scripts_overlay_paths() -> None:
    """Assicura che .staging/scripts e scripts/ siano visibili con pkgutil.extend_path."""
    scripts_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    parent_dir = os.path.dirname(scripts_dir)
    prod_scripts = os.path.join(os.path.dirname(parent_dir), "scripts") if os.path.basename(parent_dir) == ".staging" else scripts_dir
    for cand_str in (prod_scripts, scripts_dir):
        if os.path.isdir(cand_str) and cand_str not in sys.path:
            sys.path.insert(0, cand_str)
    internal_pkg = sys.modules.get("_internal")
    if internal_pkg is not None and hasattr(internal_pkg, "__path__"):
        internal_pkg.__path__ = pkgutil.extend_path(internal_pkg.__path__, "_internal")


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli runtime da _internal.nk_common.ledger_runtime."""
    target = _LAZY_EXPORT_MAP.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    _ensure_scripts_overlay_paths()
    mod_name, attr_name = target
    val = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = val
    return val


def __dir__() -> List[str]:
    """Espone i simboli pubblici inclusi gli export lazy."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


from .nk_ipc_contracts import (  # noqa: E402
    AutonomousQueueEnvelopeV1, AutonomousQueueStateV1, BrokerPromotionRequestV1, ExecutionModeLiteral,
    FaultCandidate, GoalFailureManifest, IPCPointerReturn, MetaPromptFSMStateLiteral, MetaPromptGateContract,
    MetaPromptGateModeLiteral, MicroUIHUDState, OchiaiDiagnosticPayload, ReportSignatureV1, RootCauseAnalysis,
    RoutingIntentContract, RSIDefectVector, RSIIterationRecord, RSISessionReport, SessionAuthGrantV1,
    SovereignMCPReceiptV1, StagingSnapshot, TierClassificationResultV1, TwoPhaseCommitPrepare, TwoPhaseCommitVerdict,
)
from . import test_grid_contracts as _tgc_mod  # noqa: E402
from .test_grid_contracts import (  # noqa: E402
    CANONICAL_GRID_IDS, ActiveContinuationPayloadV2, AgentFrontmatterContract, ContractSpec, DomainShardContract,
    GovernorThresholds, GridCapAuditReport, GridIdLiteral, GridSelectionPlan, GridSpec, GridTierCaps, HandoffPayloadV2,
    ManifestCriticStateV1, ManifestPentadPathsV1, ManifestRSIStateV1, ManifestTopologyV1, NKHandoffEnvelopeV2,
    NKHandoffManifestV1, PassiveStandbyPayloadV2, PatchNotesHeadV2, RegistryManifestContract, RepoSnapshotV2,
    RequirementClauseV2, RunTierLiteral, SelectionModeLiteral, SkillFrontmatterContract, StagingEntryV2,
    StagingFileDiffV2, TestGridManifestV1, TestTierLiteral, ZoneStateLiteral, compute_envelope_sha256,
    verify_envelope_v2_dict,
)

dual_ledgers = sys.modules[__name__]
handoff_contracts = _tgc_mod
sys.modules.setdefault(f"{__name__}.dual_ledgers", sys.modules[__name__])
sys.modules.setdefault("schemas.dual_ledgers", sys.modules[__name__])
sys.modules.setdefault("scripts.schemas.dual_ledgers", sys.modules[__name__])
sys.modules.setdefault(f"{__name__}.handoff_contracts", _tgc_mod)
sys.modules.setdefault("schemas.handoff_contracts", _tgc_mod)
sys.modules.setdefault("scripts.schemas.handoff_contracts", _tgc_mod)

__all__ = [
    "ActiveContinuationPayloadV2", "AgentFrontmatterContract", "AutonomousQueueEnvelopeV1",
    "AutonomousQueueStateV1", "BrokerPromotionRequestV1", "CANONICAL_GRID_IDS", "ContractSpec",
    "DomainShardContract", "EventType", "ExecutionModeLiteral", "FaultCandidate", "GoalFailureManifest",
    "GovernorThresholds", "GridCapAuditReport", "GridIdLiteral", "GridSelectionPlan", "GridSpec", "GridTierCaps",
    "HandoffPayloadV2", "IPCPointerReturn", "ManifestCriticStateV1", "ManifestPentadPathsV1",
    "ManifestRSIStateV1", "ManifestTopologyV1", "MetaPromptFSMStateLiteral", "MetaPromptGateContract",
    "MetaPromptGateModeLiteral", "MicroUIHUDState", "NKHandoffEnvelopeV2", "NKHandoffManifestV1",
    "OchiaiDiagnosticPayload", "PIDFileLock", "PassiveStandbyPayloadV2", "PatchNotesHeadV2", "ProgressEvent",
    "ProgressLedger", "RegistryManifestContract", "RepoSnapshotV2", "ReportSignatureV1", "RequirementClauseV2",
    "RootCauseAnalysis", "RoutingIntentContract", "RSIDefectVector", "RSIIterationRecord", "RSISessionReport",
    "RunTierLiteral", "SelectionModeLiteral", "SessionAuthGrantV1", "SkillFrontmatterContract",
    "SovereignMCPReceiptV1", "StagingEntryV2", "StagingFileDiffV2", "StagingSnapshot", "TaskDAGNode",
    "TaskLedger", "TaskStatus", "TestGridManifestV1", "TestTierLiteral", "TierClassificationResultV1",
    "TwoPhaseCommitPrepare", "TwoPhaseCommitVerdict", "ZoneStateLiteral", "canonical_json_bytes",
    "compute_envelope_sha256", "sha256_hex", "verify_envelope_v2_dict",
]
