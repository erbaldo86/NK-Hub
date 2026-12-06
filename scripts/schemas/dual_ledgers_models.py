# -*- coding: utf-8 -*-
"""
Contratti L0 puri per i Dual Ledgers di NK Hub Generation 1.0.0-Generation.
Contiene solo DTO Pydantic v2 strict e funzioni di hashing deterministiche (zero I/O, zero Win32).
"""

from __future__ import annotations

import hashlib
import os
import time
from typing import Any, Dict, List, Literal, Optional, Sequence
from pydantic import BaseModel, ConfigDict, Field, JsonValue

TaskStatus = Literal[
    "PENDING",
    "IN_PROGRESS",
    "BLOCKED",
    "COMPLETED",
    "FAILED",
    "ROLLED_BACK",
]
EventType = Literal[
    "STARTED",
    "CHECKPOINT",
    "HEALING_TRIGGERED",
    "GATE_PASSED",
    "COMPLETED",
    "FAILED",
]


def canonical_json_bytes(data: Dict[str, Any]) -> bytes:
    """Genera byte JSON UTF-8 deterministici con chiavi ordinate delegando a staging_manifest."""
    try:
        from _internal.nk_common.staging_manifest import canonical_json_bytes as _canon_bytes
    except ImportError:
        from scripts._internal.nk_common.staging_manifest import canonical_json_bytes as _canon_bytes

    return _canon_bytes(data)


def sha256_hex(data: bytes) -> str:
    """Calcola il digest esadecimale SHA-256 dei byte forniti."""
    return hashlib.sha256(data).hexdigest()


def _attach_optional_dag_fields(
    core_dict: Dict[str, Any],
    lane_id: Optional[str],
    declared_write_set: List[str],
    target_repo_root: Optional[str],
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
    parent_ids: List[str] = Field(
        default_factory=list,
        description="Lista degli ID dei task genitori",
    )
    action: str = Field(description="Verbo dichiarativo dell'azione")
    target_agent: str = Field(description="Agente NK assegnato al task")
    status: TaskStatus = Field(default="PENDING", description="Stato corrente del nodo")
    payload: Dict[str, JsonValue] = Field(
        default_factory=dict,
        description="Configurazione e dati del task",
    )
    created_at: float = Field(
        default_factory=time.time,
        description="Timestamp di creazione del nodo",
    )
    payload_hash: str = Field(description="Hash SHA-256 del payload JSON canonico")
    prev_hash: str = Field(description="Hash SHA-256 della voce precedente nel DAG")
    node_hash: str = Field(description="Hash SHA-256 dell'intero contenuto del nodo")
    lane_id: Optional[str] = Field(default=None, description="ID lane parallela assegnata")
    declared_write_set: List[str] = Field(
        default_factory=list,
        description="Percorsi relativi in scrittura dichiarati",
    )
    target_repo_root: Optional[str] = Field(default=None, description="Root repository target multi-progetto")

    @classmethod
    def create(
        cls,
        task_id: str,
        action: str,
        target_agent: str,
        parent_ids: Sequence[str] = (),
        payload: Optional[Dict[str, Any]] = None,
        prev_hash: str = "0" * 64,
        status: TaskStatus = "PENDING",
        lane_id: Optional[str] = None,
        declared_write_set: Sequence[str] = (),
        target_repo_root: Optional[str] = None,
    ) -> TaskDAGNode:
        """Crea un nuovo nodo DAG e calcola gli hash crittografici."""
        p_dict = payload or {}
        p_bytes = canonical_json_bytes(p_dict)
        p_hash = sha256_hex(p_bytes)
        write_list = list(map(str, declared_write_set))

        now = time.time()
        core_dict: Dict[str, Any] = _attach_optional_dag_fields(
            {
                "task_id": task_id,
                "parent_ids": list(parent_ids),
                "action": action,
                "target_agent": target_agent,
                "status": status,
                "payload_hash": p_hash,
                "prev_hash": prev_hash,
                "created_at": now,
            },
            lane_id,
            write_list,
            target_repo_root,
        )
        n_hash = sha256_hex(canonical_json_bytes(core_dict))

        return cls(
            task_id=task_id,
            parent_ids=list(parent_ids),
            action=action,
            target_agent=target_agent,
            status=status,
            payload=p_dict,
            created_at=now,
            payload_hash=p_hash,
            prev_hash=prev_hash,
            node_hash=n_hash,
            lane_id=lane_id,
            declared_write_set=write_list,
            target_repo_root=target_repo_root,
        )

    def verify_integrity(self, expected_prev_hash: str) -> bool:
        """Verifica la catena di hash SHA-256 del nodo corrente."""
        if self.prev_hash != expected_prev_hash:
            return False
        if sha256_hex(canonical_json_bytes(self.payload)) != self.payload_hash:
            return False
        core_dict: Dict[str, Any] = _attach_optional_dag_fields(
            {
                "task_id": self.task_id,
                "parent_ids": self.parent_ids,
                "action": self.action,
                "target_agent": self.target_agent,
                "status": self.status,
                "payload_hash": self.payload_hash,
                "prev_hash": self.prev_hash,
                "created_at": self.created_at,
            },
            self.lane_id,
            self.declared_write_set,
            self.target_repo_root,
        )
        return sha256_hex(canonical_json_bytes(core_dict)) == self.node_hash


class ProgressEvent(BaseModel):
    """Evento sequenziale registrato nel Progress Ledger."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    event_id: str = Field(description="Identificatore univoco dell'evento")
    task_id: str = Field(description="Identificatore del task associato")
    step_index: int = Field(ge=0, description="Indice sequenziale dello step")
    event_type: EventType = Field(description="Categoria del ciclo di vita")
    timestamp: float = Field(
        default_factory=time.time,
        description="Timestamp di emissione",
    )
    details: Dict[str, JsonValue] = Field(
        default_factory=dict,
        description="Dettagli e metriche dell'evento",
    )
    pid: int = Field(default_factory=os.getpid, description="PID del processo")
