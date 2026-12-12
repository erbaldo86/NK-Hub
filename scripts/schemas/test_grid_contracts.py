# -*- coding: utf-8 -*-
"""Contratti L0 Pydantic v2 strict per Test Grid Manifest 7-Griglie, Catalogo SSOT e Handoff v2 (1.0.0-Generation)."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Dict, List, Literal, Mapping, Optional, Tuple, TypeVar, Union
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, JsonValue, field_validator, model_validator

SCHEMA_VERSION = "1.0.0-Generation"
StrictGridCfg = ConfigDict(strict=True, frozen=True, extra="forbid", allow_inf_nan=False)
StrictCfg = StrictGridCfg

GridIdLiteral = Literal["G0", "G1", "G2", "G3", "G4", "G5", "G6"]
TestTierLiteral = Literal["L1", "L2", "L3"]
RunTierLiteral = Literal["T1", "T2", "T3"]
SelectionModeLiteral = Literal["GRID_SELECTIVE", "FULL_GRID"]
ZoneStateLiteral = Literal["GREEN", "AMBER", "RED", "CAPPED"]
DomainIdLiteral = Literal["DOM-00", "DOM-01", "DOM-02", "DOM-03", "DOM-04", "DOM-05"]
ShardDomainIdLiteral = Literal["DOM-00", "DOM-01", "DOM-02", "DOM-03", "DOM-04", "DOM-05", "DOM-06"]
ExecutionModeDefaultLiteral = Literal["mode_a", "mode_b", "mode_c", "mode_d"]
CANONICAL_GRID_IDS: Tuple[GridIdLiteral, ...] = ("G0", "G1", "G2", "G3", "G4", "G5", "G6")


def _coerce_list_to_tuple(val: Any) -> Any:
    """Converte list JSON in tuple preservando il rifiuto strict su altri tipi."""
    return tuple(val) if isinstance(val, list) else val


T = TypeVar("T")
StrictTuple = Annotated[Tuple[T, ...], BeforeValidator(_coerce_list_to_tuple)]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def _validate_safe_rel_paths(paths: Tuple[str, ...], field_name: str) -> Tuple[str, ...]:
    """Rifiuta path vuoti, assoluti o con segmenti '..' di path traversal."""
    for raw in paths:
        norm = str(raw or "").strip().replace("\\", "/")
        if not norm or norm.startswith("/") or ":" in norm:
            raise ValueError(f"{field_name} non puo contenere path vuoti o assoluti: {raw!r}")
        if ".." in PurePosixPath(norm).parts:
            raise ValueError(f"{field_name} vieta path traversal '..': {raw!r}")
    return paths


class _StrictGridBase(BaseModel):
    """Base strict frozen comune ai contratti L0."""

    model_config = StrictGridCfg


class GridTierCaps(_StrictGridBase):
    """Tetti canonici per singola griglia (cap_per_grid = 150)."""

    l1_max: int = Field(default=115, ge=1, le=150)
    l2_max: int = Field(default=30, ge=1, le=150)
    l3_max: int = Field(default=5, ge=0, le=150)
    p0_max: Optional[int] = Field(default=None, ge=1, le=30)

    @model_validator(mode="after")
    def _validate_tier_sum(self) -> GridTierCaps:
        if self.l1_max + self.l2_max + self.l3_max != 150:
            raise ValueError("La somma l1_max + l2_max + l3_max per griglia deve essere 150.")
        if self.p0_max is not None and self.p0_max > self.l1_max:
            raise ValueError("p0_max non puo superare l1_max.")
        return self


class ContractSpec(_StrictGridBase):
    """Singolo contratto verificabile C-001..C-070 associato a una griglia."""

    contract_id: str = Field(pattern=r"^C-\d{3}$")
    grid_id: GridIdLiteral
    title: str = Field(min_length=4, max_length=160)
    target_scripts: Tuple[str, ...] = Field(min_length=1)
    tier: TestTierLiteral = "L1"
    p0_pinned: bool = False

    @field_validator("target_scripts")
    @classmethod
    def _validate_target_scripts_safe(cls, v: Tuple[str, ...]) -> Tuple[str, ...]:
        return _validate_safe_rel_paths(v, "target_scripts")


class GridSpec(_StrictGridBase):
    """Definizione chiusa di una singola griglia applicativa NK_Hub."""

    grid_id: GridIdLiteral
    name: str = Field(min_length=3, max_length=80)
    cap_per_grid: int = Field(default=150, ge=150, le=150)
    tier_caps: GridTierCaps = Field(default_factory=GridTierCaps)
    script_globs: Tuple[str, ...] = Field(min_length=1)
    fast_files: Tuple[str, ...] = Field(min_length=1)
    integration_files: Tuple[str, ...] = Field(min_length=1)
    stress_files: Tuple[str, ...] = ()
    fail_closed_full_grid: bool = False


class GovernorThresholds(_StrictGridBase):
    """Soglie del Governatore a 3 Zone per griglia e limiti globali di portafoglio."""

    cap_per_grid: int = Field(default=150, ge=150, le=150)
    p0_sub_cap: int = Field(default=30, ge=1, le=30)
    green_max: int = Field(default=90, ge=35, le=149)
    amber_t4_trigger: int = Field(default=105, ge=50, le=149)
    red_audit_trigger: int = Field(default=120, ge=60, le=150)
    min_tests_per_grid: int = Field(default=5, ge=1, le=50)
    max_rho_per_contract: float = Field(default=3.0, ge=1.0, le=10.0)
    global_latency_warn_s: float = Field(default=22.4, gt=0.0, le=28.0)
    global_latency_hard_s: float = Field(default=28.0, gt=0.0, le=28.0)
    fast_latency_hard_s: float = Field(default=8.0, gt=0.0, le=28.0)
    max_redundancy_ratio: float = Field(default=0.10, ge=0.0, le=1.0)


class TestGridManifestV1(_StrictGridBase):
    """Manifesto SSOT chiuso delle 7 griglie G0..G6 e del Catalogo Contratti C-001..C-070."""

    schema_version: str = Field(default="5.0.0-GRID7")
    always_on_p0_file: Literal["tests/test_g0_p0_fast.py"] = "tests/test_g0_p0_fast.py"
    canonical_preserve_files: Tuple[str, ...] = Field(min_length=4)
    fail_closed_triggers: Tuple[str, ...] = Field(min_length=5)
    lint_exemptions: Tuple[str, ...] = ()
    governor: GovernorThresholds = Field(default_factory=GovernorThresholds)
    grids: Dict[GridIdLiteral, GridSpec]
    contracts: Tuple[ContractSpec, ...] = Field(min_length=35)

    @field_validator("fail_closed_triggers")
    @classmethod
    def _validate_triggers_safe(cls, v: Tuple[str, ...]) -> Tuple[str, ...]:
        return _validate_safe_rel_paths(v, "fail_closed_triggers")

    def validate_paths_exist(self, repo_root: Path) -> List[str]:
        """Verifica su disco l'esistenza di trigger e target_scripts non glob restituendo i mancanti."""
        root = Path(repo_root).resolve()
        missing: set[str] = {rel for rel in self.fail_closed_triggers if not (root / rel).exists()}
        for contract in self.contracts:
            for rel in contract.target_scripts:
                if "*" not in rel and not (root / rel).exists():
                    missing.add(rel)
        return sorted(missing)

    @model_validator(mode="after")
    def _validate_closed_topology(self) -> TestGridManifestV1:
        if tuple(sorted(self.grids.keys())) != CANONICAL_GRID_IDS:
            raise ValueError("Il manifesto deve definire esattamente le 7 griglie chiuse G0..G6.")
        g0 = self.grids["G0"]
        if self.always_on_p0_file not in g0.fast_files or not g0.fail_closed_full_grid:
            raise ValueError("G0 deve includere test_g0_p0_fast.py ed essere fail_closed_full_grid.")
        seen_cids = set()
        counts_per_grid: Dict[str, int] = {gid: 0 for gid in CANONICAL_GRID_IDS}
        for c in self.contracts:
            if c.contract_id in seen_cids:
                raise ValueError(f"Contratto duplicato: {c.contract_id}")
            seen_cids.add(c.contract_id)
            counts_per_grid[c.grid_id] += 1
        for gid, cnt in counts_per_grid.items():
            if cnt < self.governor.min_tests_per_grid:
                raise ValueError(f"Griglia {gid} sotto soglia minima contratti ({cnt} < {self.governor.min_tests_per_grid}).")
        return self


class GridSelectionPlan(_StrictGridBase):
    """Piano deterministico prodotto da Grid TIA (T1/T2/T3)."""

    tier: RunTierLiteral
    mode: SelectionModeLiteral
    changed_files: Tuple[str, ...]
    impacted_grids: Tuple[GridIdLiteral, ...]
    target_test_files: Tuple[str, ...] = Field(min_length=1)
    fail_closed_reasons: Tuple[str, ...] = ()
    unmapped_scripts: Tuple[str, ...] = ()
    ast_parse_errors: Tuple[str, ...] = ()


class GridCapAuditReport(_StrictGridBase):
    """Esito della verifica cap <= 150/griglia, P0 <= 30, contratti e file canonici."""

    passed: bool
    total_tests: int = Field(ge=0)
    per_grid_counts: Dict[str, int]
    p0_count: int = Field(ge=0)
    contracts_total: int = Field(ge=0)
    contracts_covered: int = Field(ge=0)
    missing_contracts: Tuple[str, ...] = ()
    unauthorized_test_files: Tuple[str, ...] = ()
    violations: Tuple[str, ...] = ()


class SkillFrontmatterContract(BaseModel):
    """Contratto strict per il frontmatter YAML di .agents/skills/<Nome>/SKILL.md."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    name: str = Field(min_length=1, description="Identificatore univoco della skill")
    description: str = Field(min_length=1, description="Descrizione breve della skill")
    version: str = Field(default=SCHEMA_VERSION, description="Versione del playbook")
    domain_id: DomainIdLiteral = Field(description="Dominio SSOT di appartenenza")
    native_subagent: str = Field(default="", description="Sub-agente nativo associato alla skill")
    dashboard_node: Optional[Union[int, str]] = Field(default=None, description="Indice numerico o nome nodo nella dashboard NK-Orchestrator")
    default_mode: ExecutionModeDefaultLiteral = Field(default="mode_c", description="Modalita operativa predefinita")
    read_only: bool = Field(default=False, description="True se la skill opera solo in lettura")
    tools: List[str] = Field(default_factory=list, description="Tool dichiarati dalla skill")
    routing_keywords: List[str] = Field(default_factory=list, description="Keyword di instradamento della skill")
    priority_keywords: List[str] = Field(default_factory=list, description="Keyword ad alta priorita per disambiguazione")
    cli_scripts: List[str] = Field(default_factory=list, description="Script CLI autorizzati dalla skill")
    repo_map_budget_exempt: bool = Field(default=False, description="Esenzione dal budget standard repo_map")
    role_identity: Optional[str] = Field(default=None, description="Identita di ruolo")
    sector: Optional[str] = Field(default=None, description="Settore applicativo")
    thinking_level: Optional[str] = Field(default=None, description="Livello reasoning")
    nk_tas_audit: Optional[str] = Field(default=None, description="Tag audit TAS")

    @field_validator("dashboard_node")
    @classmethod
    def _validate_dashboard_node(cls, v: Optional[Union[int, str]]) -> Optional[Union[int, str]]:
        if v is None:
            return None
        if isinstance(v, bool):
            raise ValueError("dashboard_node non puo essere bool.")
        if isinstance(v, int):
            if v < 0:
                raise ValueError("dashboard_node intero deve essere >= 0.")
            return v
        clean = str(v).strip()
        if not clean:
            raise ValueError("dashboard_node stringa non puo essere vuoto.")
        return clean


class AgentFrontmatterContract(BaseModel):
    """Contratto strict per il frontmatter YAML Single-SSOT di .agents/plugins/nk-gate/agents/<Nome>.md."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    name: str = Field(min_length=1, description="Identificatore univoco del sub-agente")
    description: str = Field(min_length=1, description="Descrizione del sub-agente")
    version: str = Field(default=SCHEMA_VERSION, description="Versione del profilo")
    subagent: bool = Field(default=True, description="Flag di profilo sub-agente")
    mainAgent: bool = Field(default=False, description="Flag agente principale")
    domain_id: DomainIdLiteral = Field(description="Dominio SSOT di appartenenza")
    enable_write_tools: bool = Field(default=False, description="Abilita strumenti di scrittura")
    enable_subagent_tools: bool = Field(default=False, description="Abilita invocazione di sotto-agenti")
    enable_mcp_tools: bool = Field(default=False, description="Abilita strumenti MCP esterni")
    allowed_write_scopes: List[str] = Field(default_factory=list, description="Perimetri autorizzati per scritture")
    tools: List[str] = Field(default_factory=list, description="Elenco tool consentiti al sub-agente")
    nk_tas_audit: Optional[str] = Field(default=None, description="Tag audit TAS")
    patch_version: Optional[int] = Field(default=None, ge=0, description="Patch")
    nk_tas_date: Optional[str] = Field(default=None, description="Data audit TAS")


class RegistryManifestContract(BaseModel):
    """Contratto strict allineato a nk_genome/nk_registry_manifest.json."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    version: str = Field(default=SCHEMA_VERSION, min_length=1)
    generated_at: str = Field(min_length=1)
    shards: Dict[str, str] = Field(default_factory=dict)
    summary: Dict[str, int] = Field(default_factory=dict)
    domains: Dict[str, Dict[str, JsonValue]] = Field(default_factory=dict)
    skills_index: Dict[str, Dict[str, JsonValue]] = Field(default_factory=dict)
    scripts_index: Dict[str, Dict[str, JsonValue]] = Field(default_factory=dict)
    intent_dispatch_table: Dict[str, JsonValue] = Field(default_factory=dict)
    global_hygiene_profile: Dict[str, JsonValue] = Field(default_factory=dict)


class DomainShardContract(BaseModel):
    """Contratto strict allineato agli shard nk_genome/shards/DOM-00..06.json."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    domain_id: ShardDomainIdLiteral
    domain: Optional[Dict[str, JsonValue]] = None
    skills_index: Dict[str, Dict[str, JsonValue]] = Field(default_factory=dict)
    native_agents_index: Dict[str, Dict[str, JsonValue]] = Field(default_factory=dict)
    scripts_index: Dict[str, Dict[str, JsonValue]] = Field(default_factory=dict)
    intent_dispatch_table: Dict[str, JsonValue] = Field(default_factory=dict)
    name: Optional[str] = None
    version: Optional[str] = None
    release_version: Optional[str] = None
    milestone_anchor_id: Optional[str] = None
    global_hygiene_profile: Optional[Dict[str, JsonValue]] = None
    docs_and_setup_index: Optional[Dict[str, JsonValue]] = None
    plugin_mirrors: Optional[List[str]] = None
    summary: Optional[Dict[str, int]] = None
    test_suites: Optional[List[str]] = None
    artifacts: Optional[Dict[str, str]] = None

    @model_validator(mode="after")
    def _validate_shard_shape(self) -> DomainShardContract:
        if self.domain_id == "DOM-00":
            if self.docs_and_setup_index is None or self.plugin_mirrors is None:
                raise ValueError("DOM-00 richiede docs_and_setup_index e plugin_mirrors.")
        elif self.domain_id == "DOM-06":
            if self.test_suites is None or self.artifacts is None:
                raise ValueError("DOM-06 richiede test_suites e artifacts.")
        elif not self.domain:
            raise ValueError(f"{self.domain_id} richiede l'oggetto domain.")
        return self


class ManifestTopologyV1(BaseModel):
    """Topologia operativa nel manifesto handoff v1."""

    model_config = StrictCfg
    pattern: Literal["HUB_AND_SPOKE_2_TIER", "SWARM_PARALLEL", "RATCHET_RSI", "TEAMWORK_POD"]
    critic_role: str = "NK-Orchestrator"
    worker_role: str = "[0] NK-System-Architect"


class ManifestPentadPathsV1(BaseModel):
    """Percorsi canonici della Pentad Sovrana nel manifesto handoff v1."""

    model_config = StrictCfg
    concept_map: str = "nk_genome/concept_map.md"
    structural_tree: str = "nk_genome/structural_tree.md"
    implementation_plan: str = "nk_genome/implementation_plan.md"
    repo_map: str = "nk_genome/repo_map.md"
    modules_dir: str = "nk_genome/modules"


class ManifestRSIStateV1(BaseModel):
    """Stato di convergenza RSI nel manifesto handoff v1."""

    model_config = StrictCfg
    iteration: int = Field(ge=0)
    delta_k: Union[int, float] = Field(ge=0)
    fitness_q: float = Field(ge=0.0, le=100.0)
    status: Literal["CONVERGED_OPTIMAL", "REFINING", "ROLLED_BACK", "ABORTED_OSCILLATION"]


class ManifestCriticStateV1(BaseModel):
    """Stato FSM e cold-review gate del critico nel manifesto handoff v1."""

    model_config = StrictCfg
    fsm_state: str
    correction_attempts: int = Field(ge=0, le=4)
    last_cold_review_gate: Literal[
        "NONE", "GATE_1_SCOPE", "GATE_2_CODE_GROUNDING", "GATE_3_BRIEF_GROUNDING",
        "GATE_4_PRESERVATION", "GATE_5_TRUTH_DAST", "GATE_6_RSI_CONVERGENCE", "ALL_PASSED",
    ] = "NONE"


class NKHandoffManifestV1(BaseModel):
    """Manifesto handoff canonico allineato 1:1 a handoff_anchor_schema.md."""

    model_config = StrictCfg
    manifest_version: str = Field(default="1.0.0-Generation", pattern=r"^(?:1\.0\.0-Generation|[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9._-]+)?)$")
    handoff_type: Literal["COMPACT_CHECKPOINT", "SESSION_HANDOFF", "PASSIVE_STATE_HANDOFF", "RSI_CONVERGENCE_CHECKPOINT"]
    timestamp: str
    source_conversation_id: str
    topology: ManifestTopologyV1
    active_mode: Literal["MODE_A_SOVEREIGN", "MODE_B_FAST_TRACK", "MODE_C_VIBE_SPRINT", "MODE_D_DISCOVERY"]
    milestone_anchor_id: str
    pentad_paths: ManifestPentadPathsV1
    rsi_state: ManifestRSIStateV1
    critic_state: ManifestCriticStateV1


class StagingEntryV2(BaseModel):
    """Singolo artefatto rilevato in .staging/ con attribuzione di ownership."""

    model_config = StrictCfg
    rel_path: str
    sha256: Sha256Hex
    size_bytes: int = Field(ge=0)
    mtime_ns: int = Field(ge=0)
    ownership: Literal["OWN_SESSION", "EXTERNAL_CONCURRENT"]


class StagingFileDiffV2(BaseModel):
    """Diff di continuazione per un file staged con guardia fail-closed su scrittura concorrente."""

    model_config = StrictCfg
    repo_id: str
    rel_path: str
    sha256: Sha256Hex
    ownership: Literal["OWN_SESSION", "EXTERNAL_CONCURRENT"]
    action_policy: Literal["INCLUDE_FOR_CONTINUATION", "DO_NOT_TOUCH_OR_PROMOTE"]
    diff_patch: Optional[str] = None

    @model_validator(mode="after")
    def _enforce_external_ownership_policy(self) -> StagingFileDiffV2:
        if self.ownership == "EXTERNAL_CONCURRENT":
            if self.diff_patch is not None:
                raise ValueError("EXTERNAL_CONCURRENT staging diff requires diff_patch is None")
            if self.action_policy != "DO_NOT_TOUCH_OR_PROMOTE":
                raise ValueError("EXTERNAL_CONCURRENT staging diff requires action_policy == 'DO_NOT_TOUCH_OR_PROMOTE'")
        return self


class PatchNotesHeadV2(BaseModel):
    """Estratto verificato dell'intestazione piu recente di PATCH_NOTES.md."""

    model_config = StrictCfg
    present_on_disk: bool
    rel_path: Optional[str] = None
    patch_notes_sha256: Optional[Sha256Hex] = None
    first_section_title: str = ""
    first_section_excerpt: str = Field(default="", max_length=1500)


class RepoSnapshotV2(BaseModel):
    """Snapshot verificato di un repository nell'ecosistema NK."""

    model_config = StrictCfg
    repo_id: str
    repo_root: str
    is_external: bool
    state_sha256: Sha256Hex
    oracle_lock_status: Literal["PRESENT", "ABSENT_ON_DISK"]
    oracle_lock_sha256: Optional[Sha256Hex] = None
    staging_dirty: bool
    staging_entries: StrictTuple[StagingEntryV2] = ()
    concurrent_writer_detected: bool = False
    concurrent_writer_cids: StrictTuple[str] = ()
    anchor_tail_warning: Optional[str] = None
    tracking_drift_detected: bool = False
    tracking_last_conversation_id: Optional[str] = None
    tests_baseline_count: int = Field(ge=0)
    tests_verified_in_session: bool = False
    verification_source: Literal["LIVE_PYTEST_ARTIFACT", "DISK_BASELINE_UNVERIFIED_IN_SESSION", "FALLBACK_UNVERIFIED"]
    patch_notes_head: PatchNotesHeadV2
    action_policy_hint: Literal["SAFE", "DO_NOT_TOUCH_OR_PROMOTE"] = "SAFE"

    @model_validator(mode="after")
    def _validate_snapshot_invariants(self) -> RepoSnapshotV2:
        if self.oracle_lock_status == "PRESENT" and self.oracle_lock_sha256 is None:
            raise ValueError("oracle_lock_sha256 is required when oracle_lock_status == 'PRESENT'")
        if self.staging_dirty != (len(self.staging_entries) > 0):
            raise ValueError("staging_dirty must match len(staging_entries) > 0")
        return self


class RequirementClauseV2(BaseModel):
    """Singolo requisito tracciabile R1..Rn per continuazione attiva."""

    model_config = StrictCfg
    req_id: str = Field(pattern=r"^R[1-9]\d*$")
    text: str = Field(min_length=1, max_length=600)
    status: Literal["PENDING", "IN_PROGRESS", "BLOCKED", "VERIFIED_DONE"]


class PassiveStandbyPayloadV2(BaseModel):
    """Payload handoff passivo in sola lettura (STANDBY)."""

    model_config = StrictCfg
    handoff_mode: Literal["PASSIVE_STANDBY"] = "PASSIVE_STANDBY"
    ecosystem_repos: StrictTuple[RepoSnapshotV2] = Field(min_length=1)
    transcript_raw_jsonl_included: Literal[False] = False
    ignored_non_nk_dirs: StrictTuple[str] = ()


class ActiveContinuationPayloadV2(BaseModel):
    """Payload handoff per continuazione attiva ancorata a un Intent Brief."""

    model_config = StrictCfg
    handoff_mode: Literal["ACTIVE_CONTINUATION"] = "ACTIVE_CONTINUATION"
    active_brief_id: str = Field(pattern=r"^IB-\d{8}-[A-Z0-9]{6}$")
    target_repo_ids: StrictTuple[str] = Field(min_length=1)
    ecosystem_repos: StrictTuple[RepoSnapshotV2] = Field(min_length=1)
    requirements: StrictTuple[RequirementClauseV2] = Field(min_length=1)
    staging_diffs: StrictTuple[StagingFileDiffV2] = ()
    failed_reasoning_included: Literal[False] = False


HandoffPayloadV2 = Annotated[Union[PassiveStandbyPayloadV2, ActiveContinuationPayloadV2], Field(discriminator="handoff_mode")]


class NKHandoffEnvelopeV2(BaseModel):
    """Envelope sovrano v2 con retro-compatibilita verso session_handoff_latest.json."""

    model_config = StrictCfg
    schema_version: Literal["2.0.0"] = "2.0.0"
    handoff_id: str
    manifest: NKHandoffManifestV1
    payload: HandoffPayloadV2
    pii_redacted_count: int = Field(default=0, ge=0)
    external_live_calls_prohibited: Literal[True] = True
    canonical_bootstrap_cmd: str
    envelope_sha256: Sha256Hex
    version: str = "1.0.0-Generation"
    milestone: str = ""
    conversation_id: str = ""
    steps: int = Field(default=0, ge=0)
    steps_tail_window: int = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0)
    actual_tokens: int = Field(default=0, ge=0)
    estimated_tokens: int = Field(default=0, ge=0)
    turn: int = Field(default=0, ge=0)
    turn_phase: Literal["TURN_1", "TURN_2", "TURN_3", "TURN_4", "TURN_5", "IDLE_CHECKPOINT"] = "IDLE_CHECKPOINT"
    handoff_template: str = "HANDOFF_V2"
    standby_mode: bool = True
    baseline_tests: int = Field(default=0, ge=0)
    baseline_pass_rate_pct: float = Field(default=100.0, ge=0.0, le=100.0)
    prompt_lint: Dict[str, Any] = Field(default_factory=dict)
    state_sha256: Sha256Hex
    staging_state_sha256: Optional[str] = None
    dirty_files: bool = False
    project_root: str = ""
    project_dirty_files: bool = False
    stash_patch: Optional[str] = None
    unverified_claims: StrictTuple[str] = ()
    intent_brief_path: Optional[str] = None
    intent_brief_sha256: Optional[str] = None
    pending_actions: StrictTuple[str] = ()
    last_summary: str = ""
    last_failed_checks: StrictTuple[str] = ()


def compute_envelope_sha256(data: Mapping[str, Any]) -> str:
    """Calcola lo SHA-256 canonico dell'envelope escludendo la chiave envelope_sha256."""
    canonical = {k: v for k, v in data.items() if k != "envelope_sha256"}
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def verify_envelope_v2_dict(data: Mapping[str, Any]) -> NKHandoffEnvelopeV2:
    """Valida in strict mode il dizionario envelope v2 e verifica envelope_sha256."""
    envelope = NKHandoffEnvelopeV2.model_validate(dict(data))
    expected_sha = compute_envelope_sha256(envelope.model_dump(mode="json", exclude_unset=True))
    if not hmac.compare_digest(envelope.envelope_sha256, expected_sha):
        raise ValueError(f"envelope_sha256 mismatch: expected {expected_sha}, got {envelope.envelope_sha256}")
    return envelope
