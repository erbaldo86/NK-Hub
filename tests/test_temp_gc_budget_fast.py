# -*- coding: utf-8 -*-
"""Test Zero-Mock sul budget temporale e item-cap del GC %TEMP% in preflight."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
import pytest

import _internal.nk_session_bootstrap.preflight as pf

pytestmark = [pytest.mark.fast, pytest.mark.grid_g0]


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
    assert (
        pf._should_skip_prefix_entry(entry_match, "nk_g1_fast_vtpl_", {"nk_g1_fast_vtpl_abc"})
        is True
    )


@pytest.mark.fast
def test_gc_dir_prefixes_enforces_max_items_and_deadline_on_disk(tmp_path: Path) -> None:
    """_gc_dir_prefixes deve fermarsi su max_items e deadline senza cancellare oltre il limite."""
    for i in range(4):
        _make_old_dir(tmp_path / f"nk_g1_fast_vtpl_{i}")
    cutoff = time.time() - 60.0

    removed = pf._gc_dir_prefixes(tmp_path, cutoff, prefix="nk_g1_fast_vtpl_", max_items=2)
    assert len(removed) == 2
    assert len(list(tmp_path.glob("nk_g1_fast_vtpl_*"))) == 2

    expired_removed = pf._gc_dir_prefixes(
        tmp_path,
        cutoff,
        prefix="nk_g1_fast_vtpl_",
        max_items=10,
        deadline=time.perf_counter() - 1.0,
    )
    assert expired_removed == []
    assert len(list(tmp_path.glob("nk_g1_fast_vtpl_*"))) == 2


@pytest.mark.fast
def test_unlink_stale_diags_honors_deadline(tmp_path: Path) -> None:
    """_unlink_stale_diags non rimuove file oltre la scadenza deadline."""
    cutoff = time.time() - 60.0
    diag_dir = tmp_path / "nk_diagnostics"
    diag_files = [_make_old_file(diag_dir / f"old_{i}.json") for i in range(2)]
    cands = [(0.0, f.name, f) for f in diag_files]
    assert pf._unlink_stale_diags(cands, cutoff, time.perf_counter() - 1.0) == []
    assert len(list(diag_dir.glob("old_*.json"))) == 2
    unlinked = pf._unlink_stale_diags(cands, cutoff, time.perf_counter() + 10.0)
    assert len(unlinked) == 2
    assert len(list(diag_dir.glob("old_*.json"))) == 0


def _seed_gc_fixture(
    fake_temp: Path, ws: Path, count: int = 4, age_sec: float = 7200.0
) -> tuple[Path, Path]:
    fake_temp.mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / "lanes").mkdir(parents=True, exist_ok=True)
    (ws / "nk_tracking" / "manifests").mkdir(parents=True, exist_ok=True)
    for i in range(count):
        _make_old_dir(fake_temp / f"nk_2pc_journal_{i}", age_sec=age_sec)
        _make_old_dir(fake_temp / f"nk_sandbox_{i}", age_sec=age_sec)
        _make_old_dir(fake_temp / f"nk_g1_fast_vtpl_{i}", age_sec=age_sec)
        _make_old_dir(fake_temp / "nk_tensor_rsi" / f"old_lane_{i}", age_sec=age_sec)
        _make_old_file(fake_temp / "nk_diagnostics" / f"diag_{i}.json", age_sec=age_sec)
    return fake_temp, ws


@pytest.mark.fast
def test_gc_stale_temp_artifacts_caps_on_disk(tmp_path: Path) -> None:
    """gc_stale_temp_artifacts applica fair slicing e max_items_per_category su disco."""
    fake_temp, ws = _seed_gc_fixture(tmp_path / "temp_root", tmp_path / "repo")

    res = pf.gc_stale_temp_artifacts(
        ws,
        max_age_hours=1.0,
        diag_keep_recent=0,
        max_items_per_category=2,
        time_budget_sec=5.0,
        temp_root=fake_temp,
    )
    assert res["status"] == "PARTIAL_BACKLOG"
    assert res["truncated"] is True
    assert res["remaining_backlog"] >= 1
    assert len(res["journals_removed"]) == 2
    assert len(list(fake_temp.glob("nk_2pc_journal_*"))) == 2
    assert len(res["sandboxes_removed"]) == 2
    assert len(list(fake_temp.glob("nk_sandbox_*"))) == 2
    assert len(res["orphan_temp_removed"]) == 2
    assert len(list(fake_temp.glob("nk_g1_fast_vtpl_*"))) == 3
    assert len(list((fake_temp / "nk_tensor_rsi").iterdir())) == 3
    assert len(res["diagnostics_removed"]) == 2

    drain = pf.gc_stale_temp_artifacts(
        ws,
        max_age_hours=1.0,
        diag_keep_recent=0,
        max_items_per_category=16,
        time_budget_sec=5.0,
        temp_root=fake_temp,
    )
    assert drain["status"] == "DRAINED"
    assert drain["truncated"] is False
    assert drain["remaining_backlog"] == 0


@pytest.mark.fast
def test_periodic_temp_gc_and_staging_hygiene_budget(isolated_nk_env: Path) -> None:
    """maybe_run_periodic_temp_gc e check_staging_and_temp rispettano budget, stamp e rate-limit."""
    fake_temp, ws = _seed_gc_fixture(
        isolated_nk_env / "nk_sys_tmp", isolated_nk_env / "repo", count=2, age_sec=90000.0
    )

    stamp_dir = isolated_nk_env / "boot_stamp"
    periodic = pf.maybe_run_periodic_temp_gc(
        ws, stamp_dir, max_age_hours=1.0, max_items=1, time_budget_sec=0.40
    )
    assert periodic is not None
    assert periodic["status"] == "PARTIAL_BACKLOG"
    assert periodic["truncated"] is True
    assert periodic["remaining_backlog"] >= 1
    stamp_path = stamp_dir / pf._PERIODIC_TEMP_GC_STAMP
    assert stamp_path.is_file()
    stamp_data = json.loads(stamp_path.read_text(encoding="utf-8"))
    assert stamp_data["status"] == "PARTIAL_BACKLOG"
    assert stamp_data["next_interval_sec"] == 60.0
    assert len(periodic["orphan_temp_removed"]) == 1
    assert len(list(fake_temp.glob("nk_g1_fast_vtpl_*"))) == 1
    assert (
        pf.maybe_run_periodic_temp_gc(
            ws, stamp_dir, max_age_hours=1.0, max_items=1, time_budget_sec=0.40
        )
        is None
    )

    checker = pf.PreflightHealthChecker(workspace_root=ws)
    stg = pf.check_staging_and_temp(checker, auto_fix=True)
    assert stg["passed"] is True
    assert isinstance(stg["temp_gc"], dict)
    assert stg["temp_gc"]["total_removed"] >= 1
