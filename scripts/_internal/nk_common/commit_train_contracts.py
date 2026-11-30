# -*- coding: utf-8 -*-
"""Contratti Pydantic v2 strict per Commit Train, OCC, Re-Gate e Audit Chain."""

from __future__ import annotations

from typing import List

from pydantic import BaseModel, ConfigDict, Field


class CommitTrainOutcomeV1(BaseModel):
    """Esito finale dell'orchestrazione Commit Train 2PC per una lane."""

    model_config = ConfigDict(strict=True, extra="forbid")

    passed: bool
    status: str = Field(min_length=2)
    lane_id: str = Field(min_length=1, max_length=64)
    batch_id: str = ""
    committed_seq: int = Field(default=0, ge=0)
    rebase_attempts: int = Field(default=0, ge=0)
    priority_barrier_used: bool = False
    committed_files: List[str] = Field(default_factory=list)
    deleted_files: List[str] = Field(default_factory=list)
    message: str = ""
