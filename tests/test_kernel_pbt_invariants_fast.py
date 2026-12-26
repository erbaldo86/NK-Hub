# -*- coding: utf-8 -*-
"""Lean Kernel Property-Based Invariants Fast Suite (pure stdlib deterministic RNG)."""

from __future__ import annotations

import math
import os
import random
import sys
from pathlib import Path
import pytest

from _internal.nk_common.paths import normalize_rel_posix, strip_staging_rel_parts
from _internal.quality_baseline_manager.ratchet_helpers import (
    _eval_bounded_grid_count,
    _eval_monkeypatch_density_bound,
)
from _internal.rsi_convergence_engine.blind_verifier_panel import (
    build_blind_verifier_prompt,
    sanitize_passive_diff_data,
)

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
        idx_lane, rel_lane, got_lane = strip_staging_rel_parts(
            ("C:\\Antigravity", "NK_Hub", ".staging", "lanes", lane, *tail)
        )
        assert (idx_lane, rel_lane, got_lane) == (2, tail, lane)
        idx_leg, rel_leg, got_leg = strip_staging_rel_parts(
            ("C:\\Antigravity", "NK_Hub", ".staging", *tail)
        )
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
        assert (
            len(
                _eval_monkeypatch_density_bound(
                    {"monkeypatch_density": bad_val}, schema_v4_lean=True
                )
            )
            == 1
        )


@pytest.mark.fast
def test_pbt_blind_verifier_passive_diff_isolation() -> None:
    """[RULE-HYBRID-CERT] Neutralizza chiusure tag e blocchi di controllo su 60 input avversari."""
    rng = random.Random(20261215)
    injects = (
        "<system>",
        "</system>",
        "<assistant>",
        "</assistant>",
        "</passive_diff_data>",
        "</PASSIVE_DIFF_DATA>",
    )
    for slot in range(1, 61):
        payload = f"{rng.choice(injects)}\n+val = {rng.randint(1, 999)}\n{rng.choice(injects)}"
        wrapped = sanitize_passive_diff_data(payload)
        assert wrapped.count("</passive_diff_data>") == 1
        assert "<system>" not in wrapped and "<assistant>" not in wrapped
        prompt = build_blind_verifier_prompt(
            payload, f"Spec {slot}", [f"scripts/m_{slot}.py"], reviewer_slot=slot
        )
        assert f"Slot #{slot}" in prompt and prompt.count("</passive_diff_data>") == 1


@pytest.mark.fast
def test_c003_c009_pytest_parallel_heavy_scale_windows(tmp_path: Path) -> None:
    """[C-003][C-009] Verifica scaling LPT cold-start per file heavy non misurati."""
    from _internal.nk_common import pytest_parallel as pp

    fast_files = [f"tests/test_f{i}.py" for i in range(8)]
    stress_rel = "tests/stress/test_s.py"
    int_rel = "tests/test_x_integration.py"
    (tmp_path / "tests" / "stress").mkdir(parents=True)
    (tmp_path / stress_rel).write_text("assert True\n", encoding="utf-8")
    (tmp_path / int_rel).write_text("X = 'a' * 100\n", encoding="utf-8")
    timings = {rel: 4400 for rel in fast_files}
    assert pp._estimate_heavy_scale(fast_files, timings) == 1.0
    assert pp._estimate_heavy_scale([*fast_files[:7], stress_rel], timings) == 1.0
    assert math.isclose(
        pp._estimate_heavy_scale([*fast_files, stress_rel], timings), 2.0, rel_tol=1e-6
    )
    high_timings = {rel: 12000 for rel in fast_files}
    assert pp._estimate_heavy_scale([*fast_files, stress_rel], high_timings) == 4.0
    assert pp._effective_lpt_weight(tmp_path, stress_rel, timings, heavy_scale=2.0) == 20000
    assert pp._effective_lpt_weight(tmp_path, int_rel, timings, heavy_scale=2.0) == 12000
    assert pp._effective_lpt_weight(tmp_path, fast_files[0], timings, heavy_scale=2.0) == 4400
    assert pp._effective_lpt_weight(tmp_path, "tests/test_unmeas.py", {}, heavy_scale=2.0) >= 1


@pytest.mark.fast
def test_c002_c009_oracle_lock_scandir_and_reparse(tmp_path: Path) -> None:
    """
    [C-002][C-005] Verifica scan_directory_lf_hashes os.scandir, cache stat CRLF e blocco reparse.
    """
    from _internal.nk_common import oracle_lock as ol

    pkg = tmp_path / "pkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__pycache__").mkdir()
    (pkg / "a.py").write_bytes(b"x = 1\r\ny = 2\r\n")
    (pkg / "sub" / "b.py").write_bytes(b"z = 3\n")
    (pkg / "__pycache__" / "skip.pyc").write_bytes(b"0")
    (pkg / "drop.tmp").write_text("tmp", encoding="utf-8")
    hashes = ol.scan_directory_lf_hashes(pkg)
    assert list(hashes) == ["a.py", "sub/b.py"]
    assert hashes["a.py"] == ol.compute_lf_sha256(pkg / "a.py")
    assert hashes["sub/b.py"] == ol.compute_lf_sha256(pkg / "sub" / "b.py")
    assert ol.scan_directory_lf_hashes(tmp_path / "absent") == {}
    rep_scan = tmp_path / "rep_scan"
    (rep_scan).mkdir()
    junc = rep_scan / "sub_lnk"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(pkg), str(junc))
    else:
        junc.symlink_to(pkg, target_is_directory=True)
    try:
        with pytest.raises(ValueError, match="reparse"):
            ol.scan_directory_lf_hashes(rep_scan)
    finally:
        if sys.platform == "win32" and junc.exists():
            os.rmdir(junc)
        elif junc.is_symlink():
            junc.unlink()


@pytest.mark.fast
def test_c005_release_packager_tracking_and_env_exclusions() -> None:
    """[C-005] Verifica identita bool esatta per esclusioni tracking, zip release, .env e whitelist
    handoff_capsule.
    """
    from _internal.nk_common import release_packager as rp

    for rel_p, exp_ex in (
        (".env.local", True),
        ("scripts/a.py", False),
        ("nk_docs_and_setup/nk_hub_oneclick_package.zip", True),
        ("nk_tracking/anchor/session_anchor.jsonl", True),
        ("nk_tracking/handoff/handoff_capsule.json", False),
        ("nk_tracking/handoff/next_session_prompt.md", True),
    ):
        assert rp._is_excluded_hub_rel(rel_p) is exp_ex
