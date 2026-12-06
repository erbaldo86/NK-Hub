# -*- coding: utf-8 -*-
"""
Contratti Pydantic v2 strict (compile-time, zero _internal) per il Catalogo SSOT (1.0.0-Generation).
Valida i frontmatter di SKILL.md, .agents/plugins/nk-gate/agents/<Nome>.md (o legacy agent.md) e gli artefatti compilati.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional, Union
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

SCHEMA_VERSION = "1.0.0-Generation"

DomainIdLiteral = Literal["DOM-00", "DOM-01", "DOM-02", "DOM-03", "DOM-04", "DOM-05"]
ShardDomainIdLiteral = Literal["DOM-00", "DOM-01", "DOM-02", "DOM-03", "DOM-04", "DOM-05", "DOM-06"]
ExecutionModeDefaultLiteral = Literal["mode_a", "mode_b", "mode_c", "mode_d"]


class SkillFrontmatterContract(BaseModel):
    """Contratto strict per il frontmatter YAML di .agents/skills/<Nome>/SKILL.md."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    name: str = Field(min_length=1, description="Identificatore univoco della skill")
    description: str = Field(min_length=1, description="Descrizione breve della skill")
    version: str = Field(default=SCHEMA_VERSION, description="Versione del playbook")
    domain_id: DomainIdLiteral = Field(description="Dominio SSOT di appartenenza")
    native_subagent: str = Field(
        default="", description="Sub-agente nativo associato alla skill"
    )
    dashboard_node: Optional[Union[int, str]] = Field(
        default=None, description="Indice numerico o nome nodo nella dashboard NK-Orchestrator"
    )
    default_mode: ExecutionModeDefaultLiteral = Field(
        default="mode_c", description="Modalita operativa predefinita"
    )
    read_only: bool = Field(
        default=False, description="True se la skill opera solo in lettura"
    )
    tools: List[str] = Field(
        default_factory=list, description="Tool dichiarati dalla skill"
    )
    routing_keywords: List[str] = Field(
        default_factory=list, description="Keyword di instradamento della skill"
    )
    priority_keywords: List[str] = Field(
        default_factory=list,
        description="Keyword ad alta priorita per disambiguazione",
    )
    cli_scripts: List[str] = Field(
        default_factory=list, description="Script CLI autorizzati dalla skill"
    )
    repo_map_budget_exempt: bool = Field(
        default=False, description="Esenzione dal budget standard repo_map"
    )
    role_identity: Optional[str] = Field(default=None, description="Identita di ruolo")
    sector: Optional[str] = Field(default=None, description="Settore applicativo")
    thinking_level: Optional[str] = Field(default=None, description="Livello reasoning")
    nk_tas_audit: Optional[str] = Field(default=None, description="Tag audit TAS")

    @field_validator("dashboard_node")
    @classmethod
    def _validate_dashboard_node(
        cls, v: Optional[Union[int, str]]
    ) -> Optional[Union[int, str]]:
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
    """Contratto strict per il frontmatter YAML Single-SSOT di .agents/plugins/nk-gate/agents/<Nome>.md (fallback legacy agent.md)."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    name: str = Field(min_length=1, description="Identificatore univoco del sub-agente")
    description: str = Field(min_length=1, description="Descrizione del sub-agente")
    version: str = Field(default=SCHEMA_VERSION, description="Versione del profilo")
    subagent: bool = Field(default=True, description="Flag di profilo sub-agente")
    mainAgent: bool = Field(default=False, description="Flag agente principale")
    domain_id: DomainIdLiteral = Field(description="Dominio SSOT di appartenenza")
    enable_write_tools: bool = Field(
        default=False, description="Abilita strumenti di scrittura"
    )
    enable_subagent_tools: bool = Field(
        default=False, description="Abilita invocazione di sotto-agenti"
    )
    enable_mcp_tools: bool = Field(
        default=False, description="Abilita strumenti MCP esterni"
    )
    allowed_write_scopes: List[str] = Field(
        default_factory=list, description="Perimetri autorizzati per scritture"
    )
    tools: List[str] = Field(
        default_factory=list, description="Elenco tool consentiti al sub-agente"
    )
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
