# -*- coding: utf-8 -*-
"""Domain suite: RSI Convergence Engine, GT-14 probes (with_coverage=True) & Blind Verifier Panel."""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.rsi_convergence_engine import blind_verifier_panel, gt14_probes


@pytest.mark.fast
def test_gt14_dast_overlay_passes_with_coverage_true(tmp_path: Path) -> None:
    seen: dict = {}

    class _FakeDast:
        @staticmethod
        def run_staging_shadow_verification(**kwargs):
            seen.update(kwargs)
            return {"passed": True, "pytest": {"tests_passed": 1, "tests_failed": 0, "tests_skipped": 0, "tests_total": 1}}

    res, rep = gt14_probes._exec_dast_overlay_uncached(tmp_path, tmp_path, lambda *_a, **_kw: _FakeDast, None, True)
    assert res["passed"] is True
    assert seen.get("with_coverage") is True
    assert rep is None or isinstance(rep, dict)


@pytest.mark.fast
def test_blind_verifier_panel_imports_and_measure_monkeypatch() -> None:
    assert callable(blind_verifier_panel.measure_monkeypatch_density)
    assert inspect.ismodule(blind_verifier_panel)
    out = blind_verifier_panel.measure_monkeypatch_density(Path(__file__).resolve().parent)
    assert "monkeypatch_density" in out
