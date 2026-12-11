# -*- coding: utf-8 -*-
"""Test unitari L1 per esclusioni DECISIONS.md in eco_audits.py (W3a / G5)."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast, pytest.mark.grid_g5]


def test_w3a_g5_eco_audits_ste100_and_decisions_exclusion(tmp_path: Path) -> None:
    """Verifica rami _should_check_ste100 e _is_active_audit_doc su DECISIONS.md (C-092)."""
    ea = importlib.import_module("_internal.rsi_convergence_engine.eco_audits")
    assert ea._should_check_ste100(tmp_path / "DECISIONS.md", "[RULE-STE100]", "DECISIONS.md", "ste100_rsi", True) is False
    assert ea._should_check_ste100(tmp_path / "note.md", "plain", "note.md", "other", True) is False
    assert ea._should_check_ste100(tmp_path / "PATCH_NOTES.md", "plain", "PATCH_NOTES.md", "other", True) is False
    assert ea._should_check_ste100(tmp_path / "note.md", "plain", "note.md", "other", False) is False
    assert ea._should_check_ste100(tmp_path / "SKILL.md", "plain", "SKILL.md", "other", False) is True
    assert ea._should_check_ste100(tmp_path / ".agents/skills/x/README.md", "plain", ".agents/skills/x/README.md", "other", True) is False
    assert ea._should_check_ste100(tmp_path / ".agents/skills/x/SKILL.md", "1.0.0-Generation", ".agents/skills/x/SKILL.md", "other", True) is True
    assert ea._is_active_audit_doc("DECISIONS.md", "DECISIONS.md", False, False, True) is False
