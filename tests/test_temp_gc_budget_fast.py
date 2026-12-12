# -*- coding: utf-8 -*-
"""Test Zero-Mock sul budget temporale e item-cap del GC %TEMP% in preflight."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace
import pytest

import _internal.nk_session_bootstrap.preflight as pf


def _make_old_dir(path: Path, age_sec: float = 7200.0) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "marker.tmp").write_text("x", encoding="utf-8")
    old_ts = time.time() - age_sec
    os.utime(path, (old_ts, old_ts))
    return path


def _make_old_file(path: Path, age_sec: float = 7200.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    old_ts = time.time() - age_sec
    os.utime(path, (old_ts, old_ts))
    return path


@pytest.mark.fast
def test_budget_helpers_deadline_and_exhaustion() -> None:
    """Verifica helper di scadenza e contatore budget del GC."""
    assert pf._compute_deadline(None) is None
    before = time.perf_counter()
    dl = pf._compute_deadline(0.0)
    assert dl is not None and dl >= before + 0.009

    assert pf._budget_exhausted(0, 2, None) is False
    assert pf._budget_exhausted(1, 2, None) is False
    assert pf._budget_exhausted(2, 2, None) is True
    assert pf._budget_exhausted(3, 2, None) is True
    assert pf._budget_exhausted(0, None, time.perf_counter() - 1.0) is True
    assert pf._budget_exhausted(0, None, time.perf_counter() + 10.0) is False

    entry_match = SimpleNamespace(name="nk_g1_fast_vtpl_abc")
    entry_other = SimpleNamespace(name="other_dir")
    assert pf._should_skip_prefix_entry(entry_match, "nk_g1_fast_vtpl_", set()) is False
    assert pf._should_skip_prefix_entry(entry_other, "nk_g1_fast_vtpl_", set()) is True
    assert pf._should_skip_prefix_entry(entry_match, "nk_g1_fast_vtpl_", {"nk_g1_fast_vtpl_abc"}) is True


@pytest.mark.fast
def test_gc_dir_prefixes_enforces_max_items_and_deadline_on_disk(tmp_path: Path) -> None:
    """_gc_dir_prefixes deve fermarsi su max_items e deadline senza cancellare oltre il limite."""
    dirs = [_make_old_dir(tmp_path / f"nk_g1_fast_vtpl_{i}") for i in range(4)]
    cutoff = time.time() - 60.0

    removed = pf._gc_dir_prefixes(tmp_path, cutoff, prefix="nk_g1_fast_vtpl_", max_items=2)
    assert len(removed) == 2
    remaining = [d for d in dirs if d.exists()]
    assert len(remaining) == 2

    expired_removed = pf._gc_dir_prefixes(
        tmp_path, cutoff, prefix="nk_g1_fast_vtpl_", max_items=10, deadline=time.perf_counter() - 1.0
    )
    assert expired_removed == []
    assert len([d for d in remaining if d.exists()]) == 2


@pytest.mark.fast
def test_unlink_stale_diags_honors_deadline(tmp_path: Path) -> None:
    """_unlink_stale_diags non rimuove file oltre la scadenza deadline."""
    cutoff = time.time() - 60.0
    diag_files = [_make_old_file(tmp_path / "nk_diagnostics" / f"old_{i}.json") for i in range(2)]
    cands = [(0.0, f.name, f) for f in diag_files]
    assert pf._unlink_stale_diags(cands, cutoff, time.perf_counter() - 1.0) == []
    assert sum(1 for f in diag_files if f.exists()) == 2
    unlinked = pf._unlink_stale_diags(cands, cutoff, time.perf_counter() + 10.0)
    assert len(unlinked) == 2
    assert sum(1 for f in diag_files if f.exists()) == 0


def _seed_gc_fixture(tmp_path: Path, count: int = 4, age_sec: float = 7200.0) -> tuple[Path, Path]:
    fake_temp = tmp_path / "temp_root"
    fake_temp.mkdir()
    ws = tmp_path / "repo"
    (ws / ".staging" / "lanes").mkdir(parents=True)
    (ws / "nk_tracking" / "manifests").mkdir(parents=True)
    for i in range(count):
        _make_old_dir(fake_temp / f"nk_2pc_journal_{i}", age_sec=age_sec)
        _make_old_dir(fake_temp / f"nk_sandbox_{i}", age_sec=age_sec)
        _make_old_dir(fake_temp / f"nk_g1_fast_vtpl_{i}", age_sec=age_sec)
        _make_old_dir(fake_temp / "nk_tensor_rsi" / f"old_lane_{i}", age_sec=age_sec)
        _make_old_file(fake_temp / "nk_diagnostics" / f"diag_{i}.json", age_sec=age_sec)
    return fake_temp, ws


@pytest.mark.fast
def test_gc_stale_temp_artifacts_caps_on_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """gc_stale_temp_artifacts applica max_items_per_category direttamente su disco."""
    fake_temp, ws = _seed_gc_fixture(tmp_path)
    monkeypatch.setattr(pf.tempfile, "gettempdir", lambda: str(fake_temp))

    res = pf.gc_stale_temp_artifacts(
        ws, max_age_hours=1.0, diag_keep_recent=0, max_items_per_category=2, time_budget_sec=5.0
    )
    assert len(res["journals_removed"]) == 2
    assert len(list(fake_temp.glob("nk_2pc_journal_*"))) == 2
    assert len(res["sandboxes_removed"]) == 2
    assert len(list(fake_temp.glob("nk_sandbox_*"))) == 2
    assert len(res["orphan_temp_removed"]) == 2
    assert len(list(fake_temp.glob("nk_g1_fast_vtpl_*"))) == 2
    assert len(list((fake_temp / "nk_tensor_rsi").iterdir())) == 4
    assert len(res["diagnostics_removed"]) == 4


@pytest.mark.fast
def test_periodic_temp_gc_and_staging_hygiene_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """maybe_run_periodic_temp_gc e check_staging_and_temp rispettano budget e rate-limit."""
    fake_temp, ws = _seed_gc_fixture(tmp_path, count=2, age_sec=90000.0)
    monkeypatch.setattr(pf.tempfile, "gettempdir", lambda: str(fake_temp))

    stamp_dir = tmp_path / "boot_stamp"
    periodic = pf.maybe_run_periodic_temp_gc(ws, stamp_dir, max_age_hours=1.0, max_items=1, time_budget_sec=0.25)
    assert periodic is not None
    assert (stamp_dir / pf._PERIODIC_TEMP_GC_STAMP).is_file()
    assert len(periodic["orphan_temp_removed"]) == 1
    assert len(list(fake_temp.glob("nk_g1_fast_vtpl_*"))) == 1
    assert pf.maybe_run_periodic_temp_gc(ws, stamp_dir, max_age_hours=1.0, max_items=1, time_budget_sec=0.25) is None

    checker = pf.PreflightHealthChecker(workspace_root=ws)
    stg = pf.check_staging_and_temp(checker, auto_fix=True)
    assert stg["passed"] is True
    assert isinstance(stg["temp_gc"], dict)
    assert stg["temp_gc"]["total_removed"] >= 1
