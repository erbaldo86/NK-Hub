# -*- coding: utf-8 -*-
"""Contratti DTO puri stdlib e validazione canonica per NK Mission Hub (TIER_B)."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
import hashlib, math, re, time
from typing import Any, Dict, FrozenSet, Iterable, Mapping, Tuple

from _internal.nk_common.staging_manifest import canonical_json_bytes as _canonical_json_bytes_common

SCHEMA_VERSION: str = "v1"
EFFORT_REGIMES: FrozenSet[str] = frozenset({"R0", "R1", "R2", "R3", "R4"})
EFFORT_LEVELS: FrozenSet[str] = frozenset({"inherit", "flash", "pro"})
NODE_STATES: FrozenSet[str] = frozenset({"PENDING", "IN_PROGRESS", "VERIFIED_DONE", "FAILED", "REPLANNED"})
RECEIPT_STATUSES: FrozenSet[str] = frozenset({"IN_PROGRESS", "VERIFIED_DONE", "FAILED"})
EVENT_TYPES: FrozenSet[str] = frozenset({
    "MISSION_CREATED", "NODE_STARTED", "NODE_PROGRESS", "NODE_VERIFIED", "NODE_FAILED",
    "NODE_REPLANNED", "STALL_DETECTED", "TARGETED_REPLAN", "ESCALATE_MODEL_PRO", "BUDGET_WARN", "BUDGET_HALT",
})
ALLOWLISTED_ROLES: FrozenSet[str] = frozenset({
    "NK-Builder-Agent", "NK-Specifier-Agent", "NK-Arch-Specifier",
    "NK-Security-DAST-Auditor", "NK-RSI-Auditor", "NK-Scribe-Agent", "Orchestrator-Direct", "teamwork",
})
WORKFLOW_LEAF_AGENTS: FrozenSet[str] = frozenset({
    "NK-Builder-Agent", "NK-Specifier-Agent", "NK-Arch-Specifier", "NK-Security-DAST-Auditor", "NK-RSI-Auditor", "NK-Scribe-Agent",
})
ALLOWLISTED_SKILLS: FrozenSet[str] = frozenset({
    "NK-Orchestrator", "NK-Ideator", "NK-System-Architect", "NK-Python-Async-Builder",
    "NK-Delta-Architect", "NK-Security-Auditor", "NK-Oracle-Evaluator",
    "NK-Dynamic-Sandbox-StressTester", "NK-Bug-Diagnostic-Engine", "NK-Scribe-Memory", "NK-Agent-Instruction-Forge",
})
FORBIDDEN_DYNAMIC_TOOLS: FrozenSet[str] = frozenset({
    "invoke_subagent", "define_subagent", "swarm", "call_mcp_tool", "mcp", "run_workflow",
})
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_DYN_AGENT_RE = re.compile(r"^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
_RESERVED_WIN_NAMES: FrozenSet[str] = frozenset({
    "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10)),
})
MAX_CAPSULE_SUMMARY_CHARS: int = 1799


class ContractValidationError(ValueError):
    """Errore deterministico di validazione sui contratti NK Mission Hub."""


def canonical_json_bytes(data: Any) -> bytes:
    """Serializza dati in JSON UTF-8 canonico deterministico fail-closed (allow_nan=False)."""
    return _canonical_json_bytes_common(data)


def canonical_json_str(data: Any) -> str:
    """Serializza dati in stringa JSON canonica deterministica."""
    return canonical_json_bytes(data).decode("utf-8")


def sha256_hex(data: bytes) -> str:
    """Calcola digest SHA-256 esadecimale."""
    return hashlib.sha256(data).hexdigest()


def _serialize_val(val: Any) -> Any:
    if isinstance(val, tuple):
        return [_serialize_val(x) for x in val]
    return val.to_dict() if hasattr(val, "to_dict") else val


class _DictMixin:
    def to_dict(self) -> Dict[str, Any]:
        return {f.name: _serialize_val(getattr(self, f.name)) for f in fields(self)}  # type: ignore[arg-type]


def _set(obj: Any, name: str, val: Any) -> None:
    object.__setattr__(obj, name, val)


def _req_str(val: Any, name: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ContractValidationError(f"{name} must be a non-empty string")
    return val.strip()


def _req_id(val: Any, name: str) -> str:
    text = _req_str(val, name)
    if any(ch in text for ch in (":", "..", "/", "\\", "\x00")) or text.upper() in _RESERVED_WIN_NAMES or not _SAFE_ID_RE.match(text):
        raise ContractValidationError(f"{name} has invalid identifier syntax: {text!r}")
    return text


def _opt_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    if not isinstance(val, str):
        raise ContractValidationError(f"Expected string, got {type(val).__name__}")
    return val.strip()


def _req_bool(val: Any, name: str) -> bool:
    if not isinstance(val, bool):
        raise ContractValidationError(f"{name} must be a bool")
    return val


def _req_int(val: Any, name: str, *, min_val: int = 0) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < min_val:
        raise ContractValidationError(f"{name} must be an int >= {min_val}")
    return val


def _req_float(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise ContractValidationError(f"{name} must be a finite float")
    return float(val)


def _str_tuple(raw: Any, name: str) -> Tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Iterable):
        raise ContractValidationError(f"{name} must be a sequence of strings")
    return tuple(s for s in (_req_str_item(item, name) for item in raw) if s)


def _req_str_item(item: Any, name: str) -> str:
    if not isinstance(item, str):
        raise ContractValidationError(f"{name} items must be strings")
    return item.strip()


def _req_map(raw: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise ContractValidationError(f"{name} must be a JSON object")
    return raw


@dataclass(frozen=True)
class MissionBudgetV1(_DictMixin):
    """Budget di esecuzione e limiti di fanout della missione."""

    max_tokens: int = 200000; spent_tokens: int = 0; max_waves: int = 10; max_fanout: int = 3; warn_ratio: float = 0.80

    def __post_init__(self) -> None:
        _req_int(self.max_tokens, "max_tokens", min_val=1); _req_int(self.spent_tokens, "spent_tokens", min_val=0); _req_int(self.max_waves, "max_waves", min_val=1)
        if _req_int(self.max_fanout, "max_fanout", min_val=1) > 3:
            raise ContractValidationError("max_fanout must be <= 3")
        if not (0.0 < _req_float(self.warn_ratio, "warn_ratio") < 1.0):
            raise ContractValidationError("warn_ratio must be in (0, 1)")

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "MissionBudgetV1":
        m = _req_map(raw, "budget")
        return cls(_req_int(m.get("max_tokens", 200000), "max_tokens", min_val=1), _req_int(m.get("spent_tokens", 0), "spent_tokens", min_val=0), _req_int(m.get("max_waves", 10), "max_waves", min_val=1), _req_int(m.get("max_fanout", 3), "max_fanout", min_val=1), _req_float(m.get("warn_ratio", 0.80), "warn_ratio"))


@dataclass(frozen=True)
class DAGNodeV1(_DictMixin):
    """Nodo del grafo aciclico della missione."""

    node_id: str; title: str; agent_role: str; skill: str
    depends_on: Tuple[str, ...] = (); declared_write_set: Tuple[str, ...] = ()
    read_only: bool = False; effort: str = "inherit"; acceptance_criteria: Tuple[str, ...] = (); summary: str = ""; lane_id: str = ""

    def __post_init__(self) -> None:
        _set(self, "node_id", _req_id(self.node_id, "node_id")); _req_bool(self.read_only, "read_only")
        for k in ("title", "agent_role", "skill"):
            _set(self, k, _req_str(getattr(self, k), k))
        for k in ("depends_on", "declared_write_set", "acceptance_criteria"):
            _set(self, k, _str_tuple(getattr(self, k), k))
        eff = _opt_str(self.effort, "inherit")
        if eff not in EFFORT_LEVELS:
            raise ContractValidationError(f"Invalid effort level: {eff!r}")
        _set(self, "effort", eff); _set(self, "summary", _opt_str(self.summary, "")); _set(self, "lane_id", _opt_str(self.lane_id, ""))

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "DAGNodeV1":
        m = _req_map(raw, "node")
        return cls(_req_str(m.get("node_id"), "node_id"), _req_str(m.get("title"), "title"), _req_str(m.get("agent_role"), "agent_role"), _req_str(m.get("skill"), "skill"), _str_tuple(m.get("depends_on", ()), "depends_on"), _str_tuple(m.get("declared_write_set", ()), "declared_write_set"), _req_bool(m.get("read_only", False), "read_only"), _opt_str(m.get("effort", "inherit"), "inherit"), _str_tuple(m.get("acceptance_criteria", ()), "acceptance_criteria"), _opt_str(m.get("summary", "")), _opt_str(m.get("lane_id", "")))


@dataclass(frozen=True)
class MissionBriefV1(_DictMixin):
    """Brief strutturato L0 di una missione multi-wave."""

    mission_id: str; goal: str; nodes: Tuple[DAGNodeV1, ...]; effort_regime: str = "R2"
    budget: MissionBudgetV1 = field(default_factory=MissionBudgetV1)
    repo_root: str = ""; created_at: float = field(default_factory=time.time); schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _set(self, "mission_id", _req_id(self.mission_id, "mission_id")); _set(self, "goal", _req_str(self.goal, "goal"))
        if self.effort_regime not in EFFORT_REGIMES:
            raise ContractValidationError(f"Invalid effort_regime: {self.effort_regime!r}")
        if not self.nodes or not all(isinstance(n, DAGNodeV1) for n in self.nodes):
            raise ContractValidationError("nodes must be a non-empty tuple of DAGNodeV1")
        if not isinstance(self.budget, MissionBudgetV1):
            raise ContractValidationError("budget must be MissionBudgetV1")
        _req_float(self.created_at, "created_at"); _set(self, "repo_root", _opt_str(self.repo_root, "")); _set(self, "schema_version", _req_str(self.schema_version, "schema_version"))

    def to_canonical_json(self) -> str:
        return canonical_json_str(self.to_dict())

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "MissionBriefV1":
        m = _req_map(raw, "mission_brief")
        raw_nodes = m.get("nodes")
        if not isinstance(raw_nodes, (list, tuple)) or not raw_nodes:
            raise ContractValidationError("nodes must be a non-empty list")
        return cls(
            _req_str(m.get("mission_id"), "mission_id"), _req_str(m.get("goal"), "goal"), tuple(DAGNodeV1.from_dict(item) for item in raw_nodes),
            _req_str(m.get("effort_regime", "R2"), "effort_regime"),
            MissionBudgetV1.from_dict(m["budget"]) if "budget" in m else MissionBudgetV1(), _opt_str(m.get("repo_root", "")),
            _req_float(m.get("created_at", time.time()), "created_at"), _req_str(m.get("schema_version", SCHEMA_VERSION), "schema_version"),
        )


@dataclass(frozen=True)
class TaskCapsuleV1(_DictMixin):
    """Capsula operativa isolata a singola skill (< 1800 char summary)."""

    mission_id: str; node_id: str; wave_idx: int; agent_role: str; skill: str; lane_id: str
    read_only: bool; declared_write_set: Tuple[str, ...]; effort: str; summary: str
    acceptance_criteria: Tuple[str, ...] = (); budget_remaining: int = 0

    def __post_init__(self) -> None:
        _req_id(self.mission_id, "mission_id"); _req_id(self.node_id, "node_id")
        _req_int(self.wave_idx, "wave_idx", min_val=0); _req_bool(self.read_only, "read_only")
        for k in ("agent_role", "skill", "lane_id"):
            _req_str(getattr(self, k), k)
        if self.effort not in EFFORT_LEVELS:
            raise ContractValidationError(f"Invalid effort: {self.effort!r}")
        if not isinstance(self.summary, str) or len(self.summary) > MAX_CAPSULE_SUMMARY_CHARS:
            raise ContractValidationError("TaskCapsuleV1 summary must be < 1800 chars")
        _req_int(self.budget_remaining, "budget_remaining", min_val=0)


@dataclass(frozen=True)
class WorkerReceiptV1(_DictMixin):
    """Ricevuta strutturata restituita da un leaf agent al termine di un nodo."""

    mission_id: str; node_id: str; status: str; lane_id: str = ""
    files_touched: Tuple[str, ...] = (); checks_passed: Tuple[str, ...] = ()
    residual_risks: Tuple[str, ...] = (); error_sig: str = ""; tokens_used: int = 0; summary: str = ""

    def __post_init__(self) -> None:
        _set(self, "mission_id", _req_id(self.mission_id, "mission_id")); _set(self, "node_id", _req_id(self.node_id, "node_id"))
        if self.status not in RECEIPT_STATUSES:
            raise ContractValidationError(f"Invalid receipt status: {self.status!r}")
        _req_int(self.tokens_used, "tokens_used", min_val=0)
        if len(self.summary) > MAX_CAPSULE_SUMMARY_CHARS:
            raise ContractValidationError("WorkerReceiptV1 summary must be < 1800 chars")

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "WorkerReceiptV1":
        m = _req_map(raw, "worker_receipt")
        return cls(_req_str(m.get("mission_id"), "mission_id"), _req_str(m.get("node_id"), "node_id"), _req_str(m.get("status"), "status"), _opt_str(m.get("lane_id", "")), _str_tuple(m.get("files_touched", ()), "files_touched"), _str_tuple(m.get("checks_passed", ()), "checks_passed"), _str_tuple(m.get("residual_risks", ()), "residual_risks"), _opt_str(m.get("error_sig", "")), _req_int(m.get("tokens_used", 0), "tokens_used", min_val=0), _opt_str(m.get("summary", "")))


@dataclass(frozen=True)
class ProgressEventV1(_DictMixin):
    """Evento immutabile hash-chained e firmato HMAC del Dual-Ledger."""

    seq: int; mission_id: str; node_id: str; event_type: str; state_from: str; state_to: str
    error_sig: str = ""; tokens_delta: int = 0; detail: str = ""
    ts: float = field(default_factory=time.time); prev_hash: str = ""; event_hash: str = ""; hmac_sig: str = ""

    def __post_init__(self) -> None:
        _req_int(self.seq, "seq", min_val=1); _req_id(self.mission_id, "mission_id")
        _req_int(self.tokens_delta, "tokens_delta", min_val=0); _req_float(self.ts, "ts")
        if self.event_type not in EVENT_TYPES or self.state_to not in NODE_STATES:
            raise ContractValidationError("Invalid event_type or state_to")
        if self.state_from and self.state_from not in NODE_STATES:
            raise ContractValidationError(f"Invalid state_from: {self.state_from!r}")

    def core_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.to_dict().items() if k not in ("event_hash", "hmac_sig")}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ProgressEventV1":
        m = _req_map(raw, "progress_event")
        return cls(
            _req_int(m.get("seq"), "seq", min_val=1), _req_str(m.get("mission_id"), "mission_id"), _opt_str(m.get("node_id", "")),
            _req_str(m.get("event_type"), "event_type"), _opt_str(m.get("state_from", "")), _req_str(m.get("state_to"), "state_to"),
            _opt_str(m.get("error_sig", "")), _req_int(m.get("tokens_delta", 0), "tokens_delta", min_val=0), _opt_str(m.get("detail", "")),
            _req_float(m.get("ts"), "ts"), _opt_str(m.get("prev_hash", "")), _opt_str(m.get("event_hash", "")), _opt_str(m.get("hmac_sig", "")),
        )


@dataclass(frozen=True)
class BlackboardEntryV1(_DictMixin):
    """Nota strutturata pub/sub hash-chained sulla Mission Blackboard."""

    seq: int; mission_id: str; author: str; topic: str; message: str
    refs: Tuple[str, ...] = (); ts: float = field(default_factory=time.time)
    prev_hash: str = ""; entry_hash: str = ""; hmac_sig: str = ""

    def __post_init__(self) -> None:
        _req_int(self.seq, "seq", min_val=1); _req_id(self.mission_id, "mission_id"); _req_float(self.ts, "ts")
        for k in ("author", "topic", "message"):
            _req_str(getattr(self, k), k)

    def core_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.to_dict().items() if k not in ("entry_hash", "hmac_sig")}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "BlackboardEntryV1":
        m = _req_map(raw, "blackboard_entry")
        return cls(
            _req_int(m.get("seq"), "seq", min_val=1), _req_str(m.get("mission_id"), "mission_id"), _req_str(m.get("author"), "author"),
            _req_str(m.get("topic"), "topic"), _req_str(m.get("message"), "message"), _str_tuple(m.get("refs", ()), "refs"),
            _req_float(m.get("ts"), "ts"), _opt_str(m.get("prev_hash", "")), _opt_str(m.get("entry_hash", "")), _opt_str(m.get("hmac_sig", "")),
        )


@dataclass(frozen=True)
class DynamicAgentSpecV1(_DictMixin):
    """Specifica governata di agente dinamico temporaneo NK-Dyn-*."""

    name: str; role_description: str; skill: str; tools: Tuple[str, ...] = ("read_file",)
    EnableMCPTools: bool = False; EnableSubagentTools: bool = False
    graduation_criteria: Tuple[str, ...] = ("zero_ast_violations",); min_successful_runs: int = 3

    def __post_init__(self) -> None:
        for k in ("name", "role_description", "skill"):
            _set(self, k, _req_str(getattr(self, k), k))
        _set(self, "tools", _str_tuple(self.tools, "tools")); _set(self, "graduation_criteria", _str_tuple(self.graduation_criteria, "graduation_criteria"))
        if _req_bool(self.EnableMCPTools, "EnableMCPTools") is not False or _req_bool(self.EnableSubagentTools, "EnableSubagentTools") is not False:
            raise ContractValidationError("EnableMCPTools and EnableSubagentTools must be False")
        _req_int(self.min_successful_runs, "min_successful_runs", min_val=1)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "DynamicAgentSpecV1":
        m = _req_map(raw, "dynamic_agent_spec")
        return cls(_req_str(m.get("name"), "name"), _req_str(m.get("role_description"), "role_description"), _req_str(m.get("skill"), "skill"), _str_tuple(m.get("tools", ("read_file",)), "tools"), _req_bool(m.get("EnableMCPTools", False), "EnableMCPTools"), _req_bool(m.get("EnableSubagentTools", False), "EnableSubagentTools"), _str_tuple(m.get("graduation_criteria", ()), "graduation_criteria"), _req_int(m.get("min_successful_runs", 3), "min_successful_runs", min_val=1))


def is_valid_dynamic_agent_name(name: str) -> bool:
    """Verifica il formato canonico ^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{0,39}$."""
    return bool(_DYN_AGENT_RE.fullmatch(name or ""))
