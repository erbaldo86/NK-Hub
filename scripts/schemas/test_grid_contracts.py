# -*- coding: utf-8 -*-
"""Contratti L0 Pydantic v2 strict per Test Grid Manifest 7-Griglie e Governor v4."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Dict, List, Literal, Optional, Tuple
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

StrictGridCfg = ConfigDict(strict=True, frozen=True, extra="forbid", allow_inf_nan=False)

GridIdLiteral = Literal["G0", "G1", "G2", "G3", "G4", "G5", "G6"]
TestTierLiteral = Literal["L1", "L2", "L3"]
RunTierLiteral = Literal["T1", "T2", "T3"]
SelectionModeLiteral = Literal["GRID_SELECTIVE", "FULL_GRID"]
ZoneStateLiteral = Literal["GREEN", "AMBER", "RED", "CAPPED"]

CANONICAL_GRID_IDS: Tuple[GridIdLiteral, ...] = ("G0", "G1", "G2", "G3", "G4", "G5", "G6")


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
    """Base strict frozen comune ai contratti della topologia Test Grid."""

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
        missing: set[str] = set()
        for rel in self.fail_closed_triggers:
            if not (root / rel).exists():
                missing.add(rel)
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
