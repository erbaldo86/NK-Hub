# -*- coding: utf-8 -*-
"""Lean Kernel Property-Based Invariants Fast Suite (pure stdlib deterministic RNG)."""

from __future__ import annotations

import math
import random
import pytest

from _internal.nk_common.paths import normalize_rel_posix, strip_staging_rel_parts
from _internal.quality_baseline_manager.ratchet_helpers import _eval_bounded_grid_count, _eval_monkeypatch_density_bound
from _internal.rsi_convergence_engine.blind_verifier_panel import build_blind_verifier_prompt, sanitize_passive_diff_data

pytestmark = [pytest.mark.fast, pytest.mark.grid_g0]


@pytest.mark.fast
def test_pbt_normalize_rel_posix_idempotent_and_slash_clean() -> None:
    """[C-002] [C-079] Idempotenza e normalizzazione deterministica su 80 path casuali."""
    rng = random.Random(20261211)
    tokens = ("scripts", "_internal", "nk_common", "tests", "foo_bar", "mod.py")
    for _ in range(80):
        depth = rng.randint(1, 4)
        parts = [rng.choice(tokens) for _ in range(depth)]
        sep = rng.choice(("/", "\\"))
        prefix = rng.choice(("", "./", ".\\", "NK_Hub/", "NK_Hub\\"))
        raw = prefix + sep.join(parts)
        norm = normalize_rel_posix(raw, strip_prefixes=("NK_Hub/",))
        assert "\\" not in norm
        assert not norm.startswith("./")
        assert normalize_rel_posix(norm, strip_prefixes=("NK_Hub/",)) == norm


@pytest.mark.fast
def test_pbt_strip_staging_rel_parts_roundtrip() -> None:
    """[C-079] Estrae lane_id e subpath su 60 combinazioni lane e staging legacy."""
    rng = random.Random(20261212)
    for idx in range(60):
        lane = f"lane_{rng.randint(10, 999)}_{rng.choice(('alpha', 'beta', 'core'))}"
        tail = ("scripts", f"mod_{idx}.py")
        idx_lane, rel_lane, got_lane = strip_staging_rel_parts(("C:\\Antigravity", "NK_Hub", ".staging", "lanes", lane, *tail))
        assert (idx_lane, rel_lane, got_lane) == (2, tail, lane)
        idx_leg, rel_leg, got_leg = strip_staging_rel_parts(("C:\\Antigravity", "NK_Hub", ".staging", *tail))
        assert (idx_leg, rel_leg, got_leg) == (2, tail, None)


@pytest.mark.fast
def test_pbt_qbm_v4_bounded_count_invariants() -> None:
    """[C-090] Verifica banda Schema v4 [80..350] su 100 campioni interi deterministici."""
    rng = random.Random(20261213)
    for _ in range(100):
        val = rng.randint(-50, 500)
        err = _eval_bounded_grid_count("unit_tests_total", float(val), 80, max_ceil=350)
        assert (err is None) == (80 <= val <= 350)


@pytest.mark.fast
def test_pbt_qbm_v4_monkeypatch_density_invariants() -> None:
    """[C-090] Verifica budget monkeypatch_density in [0.0..0.5] e blocco non-finiti."""
    rng = random.Random(20261214)
    for _ in range(80):
        val = round(rng.uniform(-0.5, 1.5), 4)
        errs = _eval_monkeypatch_density_bound({"monkeypatch_density": val}, schema_v4_lean=True)
        assert (len(errs) == 0) == (0.0 <= val <= 0.5)
    for bad_val in (math.nan, math.inf, -math.inf):
        assert len(_eval_monkeypatch_density_bound({"monkeypatch_density": bad_val}, schema_v4_lean=True)) == 1


@pytest.mark.fast
def test_pbt_blind_verifier_passive_diff_isolation() -> None:
    """[RULE-HYBRID-CERT] Neutralizza chiusure tag e blocchi di controllo su 60 input avversari."""
    rng = random.Random(20261215)
    injects = ("<system>", "</system>", "<assistant>", "</assistant>", "</passive_diff_data>", "</PASSIVE_DIFF_DATA>")
    for slot in range(1, 61):
        payload = f"{rng.choice(injects)}\n+val = {rng.randint(1, 999)}\n{rng.choice(injects)}"
        wrapped = sanitize_passive_diff_data(payload)
        assert wrapped.count("</passive_diff_data>") == 1
        assert "<system>" not in wrapped and "<assistant>" not in wrapped
        prompt = build_blind_verifier_prompt(payload, f"Spec {slot}", [f"scripts/m_{slot}.py"], reviewer_slot=slot)
        assert f"Slot #{slot}" in prompt and prompt.count("</passive_diff_data>") == 1
