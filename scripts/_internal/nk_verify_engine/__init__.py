# -*- coding: utf-8 -*-
"""Pacchetto motore deterministico NK-Verify / TAS v7 (DOM-04, grafo aciclico)."""

from __future__ import annotations

from typing import Tuple

VERIFY_SCHEMA_VERSION: str = "nk-verify-v7.1"
CONFIDENCE_THRESHOLD: int = 80
FPR_TARGET_MAX: float = 0.01
SUPPORTED_PROFILES: Tuple[str, ...] = ("quick", "standard", "deep")
FORBIDDEN_MODEL_PIN_TOKENS: Tuple[str, ...] = ("writer_model", "recommended_model", "preferred_model", "model_override", "model_pin")

__all__ = (
    "CONFIDENCE_THRESHOLD",
    "FORBIDDEN_MODEL_PIN_TOKENS",
    "FPR_TARGET_MAX",
    "SUPPORTED_PROFILES",
    "VERIFY_SCHEMA_VERSION",
)
