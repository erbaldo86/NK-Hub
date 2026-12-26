# -*- coding: utf-8 -*-
"""Domain suite: Tensor RSI decoupled intent_classifier, ACS SSOT loader, and PolicyCell."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.tensor_rsi import co_executor, intent_classifier, schemas

_VECTORS = json.loads(
    (Path(__file__).resolve().parent / "vectors" / "intent_cases.json").read_text(encoding="utf-8")
)


@pytest.mark.fast
@pytest.mark.parametrize("case", _VECTORS)
def test_intent_classifier_vectors(case: dict) -> None:
    track = intent_classifier.classify_intent_track(case["prompt"])
    cat = intent_classifier.resolve_intent_category(track)
    assert track == case["track"]
    assert cat == case["category"]


@pytest.mark.fast
def test_intent_category_micro_override() -> None:
    assert intent_classifier.resolve_intent_category("IMPROVEMENT", is_micro=True) == "MICRO_VIBE"
    assert intent_classifier.resolve_intent_category("CONTROL", is_micro=True) == "AUDIT_RO"


@pytest.mark.fast
def test_load_ssot_acs_reads_hub_thresholds() -> None:
    cfg = schemas._load_ssot_acs(HUB_ROOT)
    for key in ("z1_tokens", "z2_tokens", "z3_tokens", "vel_delta", "fallback_steps"):
        assert key in cfg
    assert cfg["z1_tokens"] > 0 and cfg["fallback_steps"]["z1"] > 0


@pytest.mark.fast
def test_build_policy_cell_deterministic() -> None:
    cell_a = schemas.build_policy_cell(
        HUB_ROOT, "OPTIMIZATION", tokens_override=50_000, steps_override=5
    )
    cell_b = schemas.build_policy_cell(
        HUB_ROOT, "OPTIMIZATION", tokens_override=50_000, steps_override=5
    )
    assert cell_a == cell_b
    assert cell_a.intent == "CODE_BUILD"
    assert cell_a.acs_zone == "Z0"


@pytest.mark.fast
def test_co_executor_imports_cleanly_without_vibe_router() -> None:
    assert co_executor.classify_intent_track("fix bug in parser") == "IMPROVEMENT"
    assert "vibe_sprint_router" not in sys.modules
