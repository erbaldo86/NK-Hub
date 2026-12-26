# -*- coding: utf-8 -*-
"""Test L3 di stress per Griglia G5 (C-060)."""

from __future__ import annotations

from pathlib import Path

import pytest

from _internal.builder_mutation_gate.audit_mode import run_full_module_audit

pytestmark = [pytest.mark.stress, pytest.mark.grid_g5]


def test_c060_shared_base_nvme_worker_pool_budget(tmp_path: Path) -> None:
    """C-060: Verifica audit parallelo SharedBaseNVMeWorkerPool sotto budget ridotto."""
    ws = tmp_path / "ws_pool"
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "mini_mod.py").write_text(
        "def classify(x: int, flag: bool) -> int:\n"
        "    if x > 0 and flag:\n"
        "        return x + 2\n"
        "    if x < 0:\n"
        "        return x - 2\n"
        "    return 0\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_mini_mod.py").write_text(
        "from scripts.mini_mod import classify\n"
        "def test_classify_all() -> None:\n"
        "    got = (\n"
        "        classify(3, True),\n"
        "        classify(3, False),\n"
        "        classify(-3, False),\n"
        "        classify(0, True),\n"
        "    )\n"
        "    assert got == (5, 0, -5, 0)\n",
        encoding="utf-8",
    )

    rep = run_full_module_audit(
        ws,
        "scripts/mini_mod.py",
        ["tests/test_mini_mod.py"],
        max_audit_mutants=3,
        audit_workers=2,
        min_kill_rate=0.66,
        per_mutant_timeout=10.0,
        total_budget_sec=20.0,
    )
    assert rep.baseline_passed is True and rep.passed is True
    assert rep.mutants_total >= 3 and rep.kill_rate >= 0.66
    assert rep.elapsed_sec < 20.0
