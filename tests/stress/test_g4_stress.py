# -*- coding: utf-8 -*-
"""Suite Stress Grid-G4 (C-050) per esecuzione reale ShadowSandbox con overlay staging."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import load_nk_script_module

pytestmark = [pytest.mark.stress, pytest.mark.grid_g4]


def _make_c050_mini_workspace(tmp_path: Path) -> Path:
    """Costruisce un mini-workspace sintetico per ShadowSandbox < 3s."""
    ws = tmp_path / "mini_dast_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (ws / "tests" / "test_calc.py").write_text(
        "from scripts.calc import add\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    stg = ws / ".staging" / "lanes" / "g4_dast" / "scripts"
    stg.mkdir(parents=True)
    (stg / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return (a + b) * 1\n", encoding="utf-8"
    )
    return ws


def test_c050_dast_shadow_sandbox_real_overlay_execution(
    isolated_nk_env: Path, tmp_path: Path
) -> None:
    """C-050: Verifica esecuzione reale ShadowSandbox su mini-workspace con overlay staging."""
    dast_mod = load_nk_script_module("dast_sandbox_runner")
    ws = _make_c050_mini_workspace(tmp_path)
    res = dast_mod.run_staging_shadow_verification(
        ws,
        timeout_sec=20.0,
        run_pytest=True,
        run_ast_guard=False,
        profile="builder",
        lane_id="g4_dast",
    )
    assert res["status"] == "PASS"
    assert res["passed"] is True
    assert res["sandbox_cleaned"] is True
    assert res["overlay_files_count"] >= 1
    assert res["pytest"]["passed"] is True
    assert res["pytest"]["tests_passed"] == 1
    assert res["duration_sec"] < 18.0
