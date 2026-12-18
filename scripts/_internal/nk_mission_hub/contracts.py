# -*- coding: utf-8 -*-
"""Contratti DTO puri stdlib e guardie di sicurezza confinement/HMAC per NK Mission Hub (TIER_B)."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
import hashlib, math, os, re, secrets, tempfile, time
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

from _internal.nk_common.host_adapter import resolve_host_config_root
from _internal.nk_common.io import canonical_json_bytes as _canonical_json_bytes_common
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

SCHEMA_VERSION: str = "v1"
EFFORT_REGIMES: FrozenSet[str] = frozenset({"R0", "R1", "R2", "R3", "R4"})
EFFORT_LEVELS: FrozenSet[str] = frozenset({"inherit", "flash_lite", "flash", "pro"})
NODE_STATES: FrozenSet[str] = frozenset({"PENDING", "IN_PROGRESS", "VERIFIED_DONE", "FAILED", "REPLANNED"})
RECEIPT_STATUSES: FrozenSet[str] = frozenset({"IN_PROGRESS", "VERIFIED_DONE", "FAILED"})
EVENT_TYPES: FrozenSet[str] = frozenset({
    "MISSION_CREATED", "NODE_STARTED", "NODE_PROGRESS", "NODE_VERIFIED", "NODE_FAILED",
    "NODE_REPLANNED", "STALL_DETECTED", "TARGETED_REPLAN", "ESCALATE_MODEL_PRO", "BUDGET_WARN", "BUDGET_HALT",
})
ALLOWLISTED_ROLES: FrozenSet[str] = frozenset({
    "NK-Builder-Agent", "NK-Specifier-Agent", "NK-RSI-Auditor", "NK-Scribe-Agent", "Orchestrator-Direct", "teamwork",
})
WORKFLOW_LEAF_AGENTS: FrozenSet[str] = frozenset({
    "NK-Builder-Agent", "NK-Specifier-Agent", "NK-RSI-Auditor", "NK-Scribe-Agent",
})
ALLOWLISTED_SKILLS: FrozenSet[str] = frozenset({
    "NK-Orchestrator", "NK-System-Architect", "NK-Python-Async-Builder",
    "NK-Security-Auditor", "NK-Oracle-Evaluator", "NK-Scribe-Memory",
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

    max_tokens: int = 200000
    spent_tokens: int = 0
    max_waves: int = 10
    max_fanout: int = 3
    warn_ratio: float = 0.80

    def __post_init__(self) -> None:
        _req_int(self.max_tokens, "max_tokens", min_val=1)
        _req_int(self.spent_tokens, "spent_tokens", min_val=0)
        _req_int(self.max_waves, "max_waves", min_val=1)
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

    node_id: str
    title: str
    agent_role: str
    skill: str
    depends_on: Tuple[str, ...] = ()
    declared_write_set: Tuple[str, ...] = ()
    read_only: bool = False
    effort: str = "inherit"
    acceptance_criteria: Tuple[str, ...] = ()
    summary: str = ""
    lane_id: str = ""

    def __post_init__(self) -> None:
        _set(self, "node_id", _req_id(self.node_id, "node_id"))
        _req_bool(self.read_only, "read_only")
        for k in ("title", "agent_role", "skill"):
            _set(self, k, _req_str(getattr(self, k), k))
        for k in ("depends_on", "declared_write_set", "acceptance_criteria"):
            _set(self, k, _str_tuple(getattr(self, k), k))
        eff = _opt_str(self.effort, "inherit")
        if eff not in EFFORT_LEVELS:
            raise ContractValidationError(f"Invalid effort level: {eff!r}")
        _set(self, "effort", eff)
        _set(self, "summary", _opt_str(self.summary, ""))
        _set(self, "lane_id", _opt_str(self.lane_id, ""))

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "DAGNodeV1":
        m = _req_map(raw, "node")
        return cls(_req_str(m.get("node_id"), "node_id"), _req_str(m.get("title"), "title"), _req_str(m.get("agent_role"), "agent_role"), _req_str(m.get("skill"), "skill"), _str_tuple(m.get("depends_on", ()), "depends_on"), _str_tuple(m.get("declared_write_set", ()), "declared_write_set"), _req_bool(m.get("read_only", False), "read_only"), _opt_str(m.get("effort", "inherit"), "inherit"), _str_tuple(m.get("acceptance_criteria", ()), "acceptance_criteria"), _opt_str(m.get("summary", "")), _opt_str(m.get("lane_id", "")))


@dataclass(frozen=True)
class MissionBriefV1(_DictMixin):
    """Brief strutturato L0 di una missione multi-wave."""

    mission_id: str
    goal: str
    nodes: Tuple[DAGNodeV1, ...]
    effort_regime: str = "R2"
    budget: MissionBudgetV1 = field(default_factory=MissionBudgetV1)
    repo_root: str = ""
    created_at: float = field(default_factory=time.time)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _set(self, "mission_id", _req_id(self.mission_id, "mission_id"))
        _set(self, "goal", _req_str(self.goal, "goal"))
        if self.effort_regime not in EFFORT_REGIMES:
            raise ContractValidationError(f"Invalid effort_regime: {self.effort_regime!r}")
        if not self.nodes or not all(isinstance(n, DAGNodeV1) for n in self.nodes):
            raise ContractValidationError("nodes must be a non-empty tuple of DAGNodeV1")
        if not isinstance(self.budget, MissionBudgetV1):
            raise ContractValidationError("budget must be MissionBudgetV1")
        _req_float(self.created_at, "created_at")
        _set(self, "repo_root", _opt_str(self.repo_root, ""))
        _set(self, "schema_version", _req_str(self.schema_version, "schema_version"))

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

    mission_id: str
    node_id: str
    wave_idx: int
    agent_role: str
    skill: str
    lane_id: str
    read_only: bool
    declared_write_set: Tuple[str, ...]
    effort: str
    summary: str
    acceptance_criteria: Tuple[str, ...] = ()
    budget_remaining: int = 0

    def __post_init__(self) -> None:
        _req_id(self.mission_id, "mission_id")
        _req_id(self.node_id, "node_id")
        _req_int(self.wave_idx, "wave_idx", min_val=0)
        _req_bool(self.read_only, "read_only")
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

    mission_id: str
    node_id: str
    status: str
    lane_id: str = ""
    files_touched: Tuple[str, ...] = ()
    checks_passed: Tuple[str, ...] = ()
    residual_risks: Tuple[str, ...] = ()
    error_sig: str = ""
    tokens_used: int = 0
    summary: str = ""

    def __post_init__(self) -> None:
        _set(self, "mission_id", _req_id(self.mission_id, "mission_id"))
        _set(self, "node_id", _req_id(self.node_id, "node_id"))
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

    seq: int
    mission_id: str
    node_id: str
    event_type: str
    state_from: str
    state_to: str
    error_sig: str = ""
    tokens_delta: int = 0
    detail: str = ""
    ts: float = field(default_factory=time.time)
    prev_hash: str = ""
    event_hash: str = ""
    hmac_sig: str = ""

    def __post_init__(self) -> None:
        _req_int(self.seq, "seq", min_val=1)
        _req_id(self.mission_id, "mission_id")
        _req_int(self.tokens_delta, "tokens_delta", min_val=0)
        _req_float(self.ts, "ts")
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

    seq: int
    mission_id: str
    author: str
    topic: str
    message: str
    refs: Tuple[str, ...] = ()
    ts: float = field(default_factory=time.time)
    prev_hash: str = ""
    entry_hash: str = ""
    hmac_sig: str = ""

    def __post_init__(self) -> None:
        _req_int(self.seq, "seq", min_val=1)
        _req_id(self.mission_id, "mission_id")
        _req_float(self.ts, "ts")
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

    name: str
    role_description: str
    skill: str
    tools: Tuple[str, ...] = ("read_file",)
    EnableMCPTools: bool = False
    EnableSubagentTools: bool = False
    graduation_criteria: Tuple[str, ...] = ("zero_ast_violations",)
    min_successful_runs: int = 3

    def __post_init__(self) -> None:
        for k in ("name", "role_description", "skill"):
            _set(self, k, _req_str(getattr(self, k), k))
        _set(self, "tools", _str_tuple(self.tools, "tools"))
        _set(self, "graduation_criteria", _str_tuple(self.graduation_criteria, "graduation_criteria"))
        if _req_bool(self.EnableMCPTools, "EnableMCPTools") is not False or _req_bool(self.EnableSubagentTools, "EnableSubagentTools") is not False:
            raise ContractValidationError("EnableMCPTools and EnableSubagentTools must be False")
        _req_int(self.min_successful_runs, "min_successful_runs", min_val=1)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "DynamicAgentSpecV1":
        m = _req_map(raw, "dynamic_agent_spec")
        raw_tools, raw_mcp, raw_sub = _extract_dyn_spec_fields(m)
        return cls(_req_str(m.get("name"), "name"), _req_str(m.get("role_description"), "role_description"), _req_str(m.get("skill"), "skill"), _str_tuple(raw_tools, "tools"), _req_bool(raw_mcp, "EnableMCPTools"), _req_bool(raw_sub, "EnableSubagentTools"), _str_tuple(m.get("graduation_criteria", ()), "graduation_criteria"), _req_int(m.get("min_successful_runs", 3), "min_successful_runs", min_val=1))


def _extract_dyn_spec_fields(m: Mapping[str, Any]) -> Tuple[Any, Any, Any]:
    raw_tools = m.get("tools", m.get("allowed_tools", ("read_file",)))
    raw_mcp = m.get("EnableMCPTools", m.get("enable_mcp_tools", False))
    raw_sub = m.get("EnableSubagentTools", m.get("enable_subagent_tools", False))
    return raw_tools, raw_mcp, raw_sub


def is_valid_dynamic_agent_name(name: str) -> bool:
    """Verifica il formato canonico ^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{0,39}$."""
    return bool(_DYN_AGENT_RE.fullmatch(name or ""))


_WINDOWS_RESERVED_NAMES = _RESERVED_WIN_NAMES
_STRICT_MISSION_ID_RE = _SAFE_ID_RE
_FORBIDDEN_DYN_TOOLS_EXT = FORBIDDEN_DYNAMIC_TOOLS | frozenset({
    "list_resources", "read_resource", "search_web", "generate_image",
    "image-generator", "image_generator", "schedule",
})
MIN_HMAC_KEY_BYTES: int = 32
_FILE_ATTRIBUTE_REPARSE_POINT: int = 0x400


class SecurityConfinementError(ValueError):
    """Errore fail-closed su violazione confinement, reparse point, entropia o guardie NK-Dyn-*."""


def validate_strict_mission_id(mission_id: str) -> str:
    """Valida mission_id contro regex stretta, caratteri ADS/traversal e nomi riservati Win32."""
    raw = str(mission_id or "")
    if not raw or raw != raw.strip():
        raise SecurityConfinementError(f"Unsafe mission_id whitespace/empty: {mission_id!r}")
    if any(ch in raw for ch in ("/", "\\", ":", "..", "\x00")) or raw.endswith((".", " ")):
        raise SecurityConfinementError(f"Unsafe mission_id characters: {mission_id!r}")
    if raw.upper() in _WINDOWS_RESERVED_NAMES:
        raise SecurityConfinementError(f"Reserved Windows device name for mission_id: {mission_id!r}")
    if not _STRICT_MISSION_ID_RE.fullmatch(raw):
        raise SecurityConfinementError(f"mission_id must match ^[A-Za-z0-9][A-Za-z0-9_-]{{0,63}}$: {mission_id!r}")
    return raw


def is_reparse_point(path: Path) -> bool:
    """Rileva symlink o Win32 reparse point/junction (st_file_attributes & 0x400)."""
    try:
        if path.is_symlink():
            return True
        st = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def assert_no_reparse_chain(target: Path) -> None:
    """Verifica l'assenza di symlink/reparse point sul target e su ogni antenato esistente."""
    cur = Path(os.path.abspath(str(target)))
    while True:
        if is_reparse_point(cur):
            raise SecurityConfinementError(f"Reparse point or symlink forbidden: {cur}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def _is_under_dir(path: Path, base: Path) -> bool:
    try:
        return path.resolve(strict=False).is_relative_to(base.resolve(strict=False))
    except OSError:
        return False


def _validate_temp_root() -> Path:
    raw_temp = Path(tempfile.gettempdir())
    assert_no_reparse_chain(raw_temp)
    resolved_temp = raw_temp.resolve(strict=False)
    gemini_dir = Path.home().resolve(strict=False) / ".gemini"
    if any(p.lower() == ".gemini" for p in resolved_temp.parts) or _is_under_dir(resolved_temp, gemini_dir):
        raise SecurityConfinementError(f"TEMP cannot point inside .gemini: {resolved_temp}")

    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        la_res = Path(local_app).resolve(strict=False)
        if resolved_temp == la_res or _is_under_dir(resolved_temp, la_res / "nk_hub"):
            raise SecurityConfinementError(f"EX-06 violation: TEMP cannot point to LOCALAPPDATA root or nk_hub: {resolved_temp}")
    return resolved_temp


def get_confined_base_dir() -> Path:
    """Restituisce %TEMP%/nk_mission_hub verificando assenza EX-06 e reparse points."""
    temp_root = _validate_temp_root()
    base = temp_root / "nk_mission_hub"
    assert_no_reparse_chain(base)
    return base


def get_mission_hmac_key_path() -> Path:
    """Restituisce il percorso completo della chiave HMAC (rispettando il filename di NK_MISSION_HMAC_KEY_PATH)."""
    env_path = os.environ.get("NK_MISSION_HMAC_KEY_PATH", "").strip()
    key_path = Path(env_path).expanduser() if env_path else (resolve_local_appdata_dir() / "nk_hub" / ".mission_hmac.key")
    assert_no_reparse_chain(key_path)
    return key_path


def get_mission_hmac_key_dir() -> Path:
    """Restituisce directory chiave HMAC: parent di NK_MISSION_HMAC_KEY_PATH oppure %LOCALAPPDATA%/nk_hub."""
    return get_mission_hmac_key_path().parent


def validate_confined_mission_path(base_dir: Path, target: Path) -> Path:
    """Verifica confinement in %TEMP%/nk_mission_hub e assenza reparse su target e antenati."""
    assert_no_reparse_chain(target)
    resolved_base = base_dir.resolve(strict=False)
    resolved_target = target.resolve(strict=False)
    if not resolved_target.is_relative_to(resolved_base):
        raise SecurityConfinementError(f"Path escapes %TEMP%/nk_mission_hub confinement: {resolved_target}")
    return resolved_target


def _validate_key_confinement(base_dir: Path, key_path: Path) -> None:
    assert_no_reparse_chain(base_dir)
    assert_no_reparse_chain(key_path)
    if not key_path.resolve(strict=False).is_relative_to(base_dir.resolve(strict=False)):
        raise SecurityConfinementError(f"Key path escapes base_dir confinement: {key_path}")


def validate_cli_input_path(input_path: Path) -> Path:
    """Valida il percorso --input rifiutando reparse point, ~/.gemini e %LOCALAPPDATA% (fuori %TEMP%)."""
    assert_no_reparse_chain(input_path)
    resolved = input_path.resolve(strict=False)
    gemini_dir = resolve_host_config_root()
    if any(p.lower() == ".gemini" for p in resolved.parts) or _is_under_dir(resolved, gemini_dir):
        raise SecurityConfinementError(f"--input path under .gemini is forbidden: {resolved}")

    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        la_res = Path(local_app).resolve(strict=False)
        temp_res = _validate_temp_root()
        in_nk_hub_la = _is_under_dir(resolved, la_res / "nk_hub")
        in_la_outside_temp = _is_under_dir(resolved, la_res) and not _is_under_dir(resolved, temp_res)
        if in_nk_hub_la or in_la_outside_temp:
            raise SecurityConfinementError(f"EX-06: --input path under LOCALAPPDATA is forbidden: {resolved}")
    return resolved


def load_or_create_key_atomic(base_dir: Path, lock_ctx_factory: Any, *, key_path: Optional[Path] = None) -> bytes:
    """Crea o legge chiave HMAC sotto lock atomico con O_EXCL e >= 32 byte."""
    eff_key_path = key_path if key_path is not None else (base_dir / ".mission_hmac.key")
    _validate_key_confinement(base_dir, eff_key_path)
    with lock_ctx_factory(base_dir):
        _validate_key_confinement(base_dir, eff_key_path)
        base_dir.mkdir(parents=True, exist_ok=True)
        if eff_key_path.is_file():
            raw = eff_key_path.read_bytes().strip()
            if len(raw) < MIN_HMAC_KEY_BYTES:
                raise SecurityConfinementError("HMAC keyfile entropy < 32 bytes")
            return raw
        try:
            fd = os.open(str(eff_key_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
            try:
                secret_bytes = secrets.token_hex(32).encode("ascii")
                os.write(fd, secret_bytes)
                os.fsync(fd)
            finally:
                os.close(fd)
            return secret_bytes
        except FileExistsError:
            raw = eff_key_path.read_bytes().strip()
            if len(raw) < MIN_HMAC_KEY_BYTES:
                raise SecurityConfinementError("HMAC keyfile entropy < 32 bytes")
            return raw


def _is_forbidden_dyn_tool(tool_name: str) -> bool:
    low = str(tool_name or "").strip().lower()
    if not low or low in _FORBIDDEN_DYN_TOOLS_EXT:
        return True
    return any(tok in low for tok in ("mcp", "subagent", "swarm", "workflow"))


def _extract_tool_entries(key: Any, val: Any, errors: List[str]) -> List[str]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Iterable):
        errors.append(f"{key} must be a sequence of tool names")
        return []
    entries: List[str] = []
    for item in val:
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{key} contains invalid tool entry")
        else:
            entries.append(item.strip())
    return entries


def _validate_dyn_tools_and_flags(raw: Mapping[str, Any], errors: List[str]) -> None:
    collected_tools: List[str] = []
    for key, val in raw.items():
        norm_k = str(key).lower().replace("_", "")
        if norm_k in ("enablemcptools", "enablesubagenttools") and val is not False:
            errors.append(f"Privilege flag {key} must be strictly False")
        elif norm_k in ("allowedtools", "tools"):
            collected_tools.extend(_extract_tool_entries(key, val, errors))
    if not collected_tools:
        errors.append("tools/allowed_tools must be non-empty")
    for tool in collected_tools:
        if _is_forbidden_dyn_tool(tool):
            errors.append(f"Forbidden tool in DynamicAgentSpecV1: {tool!r}")


def _validate_dyn_criteria_and_runs(raw: Mapping[str, Any], errors: List[str]) -> None:
    crit = raw.get("graduation_criteria")
    if not isinstance(crit, (list, tuple)) or not [c for c in crit if isinstance(c, str) and c.strip()]:
        errors.append("graduation_criteria must contain at least one criterion")
    try:
        runs = raw.get("min_successful_runs", 3)
        if isinstance(runs, bool) or int(runs) < 1:
            errors.append("min_successful_runs must be >= 1")
    except (TypeError, ValueError, ContractValidationError):
        errors.append("min_successful_runs must be an integer >= 1")


def validate_dynamic_spec_mapping(raw: Mapping[str, Any]) -> List[str]:
    """Valida una mappa DynamicAgentSpecV1 su regex stretta, chiavi privilegio e tool vietati."""
    errors: List[str] = []
    name = str(raw.get("name") or "").strip()
    if not is_valid_dynamic_agent_name(name):
        errors.append(f"Invalid dynamic agent name {name!r}: must match ^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{{0,39}}$")
    role_desc = raw.get("role_description")
    if not isinstance(role_desc, str) or not role_desc.strip():
        errors.append("role_description must be a non-empty string")
    skill = str(raw.get("skill") or "").strip()
    if skill not in ALLOWLISTED_SKILLS:
        errors.append(f"Disallowed skill {skill!r}")
    _validate_dyn_tools_and_flags(raw, errors)
    _validate_dyn_criteria_and_runs(raw, errors)
    return errors
