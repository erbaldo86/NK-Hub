# -*- coding: utf-8 -*-
"""Suite Fast Grid-G1 W3B: sub-report guards frontend/appsec in guards_ratchet.py."""

from __future__ import annotations

import pytest

from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation  # noqa: F401
from _internal.win32_2pc_engine import guards_ratchet as gr_mod

pytestmark = [pytest.mark.fast, pytest.mark.grid_g1]


def test_w3b_guards_reject_failed_frontend_and_appsec_subreports() -> None:
    """Verifica che frontend/appsec falliti o malformati blocchino 2PC fail-closed."""
    base_ok = {"status": "PASS", "passed": True, "profile": "evaluator", "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}
    assert gr_mod._has_sub_report_failure({**base_ok, "frontend": {"executed": True, "passed": True}, "appsec": {"executed": True, "passed": True}}) is False
    assert gr_mod._has_sub_report_failure({**base_ok, "frontend": {"executed": True, "passed": False}}) is True
    assert gr_mod._has_sub_report_failure({**base_ok, "appsec": {"executed": True, "passed": False}}) is True
    assert gr_mod._has_sub_report_failure({**base_ok, "frontend": {"executed": True}}) is True
    assert gr_mod._has_sub_report_failure({**base_ok, "appsec": "invalid"}) is True
    with pytest.raises(gr_mod.TwoPhaseCommitError, match="fallito"):
        gr_mod._assert_sandbox_report_payload_valid({**base_ok, "appsec": {"executed": True, "passed": False}})
    with pytest.raises(gr_mod.TwoPhaseCommitError, match="fallito"):
        gr_mod._assert_sandbox_report_payload_valid({**base_ok, "frontend": {"executed": True, "passed": False}})
