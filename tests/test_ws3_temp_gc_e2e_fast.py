# -*- coding: utf-8 -*-
"""Test E2E WS-3 per Work-Conserving Fair TEMP GC, .staging/lanes fail-closed e CLI glue."""

from __future__ import annotations

import importlib
import json
import os
import time
from pathlib import Path
from typing import Any, List

import pytest

import _internal.nk_session_bootstrap.preflight as pf
from _internal.nk_common.nvme_storage_guards import repo_path_hash12

pytestmark = [pytest.mark.fast, pytest.mark.grid_g0]


def _age_item(path: Path, age_sec: float) -> None:
    ts = time.time() - age_sec
    os.utime(path, (ts, ts))


def _seed_stale_dir(path: Path, age_sec: float = 7200.0) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    marker = path / "marker.txt"
    marker.write_text("x", encoding="utf-8")
    _age_item(marker, age_sec)
    _age_item(path, age_sec)
    return path


def _seed_stale_file(path: Path, content: str, age_sec: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    _age_item(path, age_sec)
    return path


@pytest.fixture
def minheap_gc_env(tmp_path: Path) -> tuple[Path, Path, Path, str, str]:
    """Prepara fixture su disco per test min-heap nk_diagnostics, nk_hooks e nk_bootstrap."""
    fake_temp = tmp_path / "tmp_root"
    ws, lease_ws = tmp_path / "ws_main", tmp_path / "ws_lease"
    ws.mkdir()
    lease_ws.mkdir()
    active_h12 = repo_path_hash12(ws.resolve())
    lease_h12 = repo_path_hash12(lease_ws.resolve())

    diag = fake_temp / "nk_diagnostics"
    for cname in ("pytest_shard_timings.json", "pytest_iso_last.json", "dast_last_report.json", f"repo_map_cache_{active_h12}.json", f"extra_{active_h12}.json"):
        _seed_stale_file(diag / cname, "{}", 7200.0)
    for idx in range(14):
        _seed_stale_file(diag / f"dast_last_{idx:02d}.json", "{}", 7200.0 - idx * 10.0)
    for idx in range(5):
        _seed_stale_file(diag / f"repo_map_other_{idx:02d}.json", "{}", 7200.0 - idx * 10.0)

    hk, now = fake_temp / "nk_hooks", time.time()
    for name in ("l0_gate_young.json", "session_start_cache_young.json", "acs_thresholds_cache_young.json"):
        _seed_stale_file(hk / name, "{}", 48.0 * 3600.0)
    for name in ("l0_gate_old.json", "session_start_cache_old.json", "acs_thresholds_cache_old.json"):
        _seed_stale_file(hk / name, "{}", 80.0 * 3600.0)
    _seed_stale_file(hk / "browser_loopback_valid.json", json.dumps({"expires_at": now + 300.0}), 900.0)
    _seed_stale_file(hk / "browser_loopback_expired.json", json.dumps({"expires_at": now - 5.0}), 10.0)
    _seed_stale_file(hk / "browser_loopback_corrupt_old.json", "{bad", 700.0)
    _seed_stale_file(hk / "browser_loopback_corrupt_fresh.json", "{bad", 60.0)
    _seed_stale_file(hk / "orch_tree_fresh.json", "{}", 300.0)
    _seed_stale_file(hk / "orch_tree_stale.json", "{}", 2000.0)

    bt = fake_temp / "nk_bootstrap"
    _seed_stale_file(bt / f"session_bootstrap_state_{lease_h12}.json", "{}", 7200.0)
    _seed_stale_file(bt / "session_bootstrap_state_dead00001111.json", "{}", 7200.0)
    return fake_temp, ws, lease_ws, active_h12, lease_h12


@pytest.mark.fast
def test_ws3_post_gc_adaptive_stamp_and_gc_drain_cli(
    isolated_nk_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verifica stamp adattivo 60s/21600s post-GC e --preflight gc-drain end-to-end."""
    fake_temp = isolated_nk_env / "nk_sys_tmp"
    ws = isolated_nk_env / "repo"
    (ws / ".staging" / "lanes").mkdir(parents=True)
    for idx in range(4):
        _seed_stale_dir(fake_temp / f"nk_dast_stg_{idx}")
        _seed_stale_dir(fake_temp / f"nk_fe_shadow_{idx}")

    stamp_dir = isolated_nk_env / "stamp_dir"
    first = pf.maybe_run_periodic_temp_gc(ws, stamp_dir, max_age_hours=1.0, max_items=2, time_budget_sec=2.0)
    assert first is not None
    assert first["status"] == "PARTIAL_BACKLOG"
    assert first["truncated"] is True
    assert len(first["orphan_temp_removed"]) == 2
    assert len(list(fake_temp.glob("nk_dast_stg_*"))) == 3
    assert len(list(fake_temp.glob("nk_fe_shadow_*"))) == 3

    stamp = stamp_dir / pf._PERIODIC_TEMP_GC_STAMP
    stamp_payload = json.loads(stamp.read_text(encoding="utf-8"))
    assert stamp_payload["status"] == "PARTIAL_BACKLOG"
    assert stamp_payload["next_interval_sec"] == 60.0
    assert pf.maybe_run_periodic_temp_gc(ws, stamp_dir, max_age_hours=1.0, max_items=64) is None

    _age_item(stamp, 65.0)
    second = pf.maybe_run_periodic_temp_gc(ws, stamp_dir, max_age_hours=1.0, max_items=64, time_budget_sec=2.0)
    assert second["status"] == "DRAINED"
    assert second["remaining_backlog"] == 0
    assert json.loads(stamp.read_text(encoding="utf-8"))["next_interval_sec"] == 21600.0

    _seed_stale_dir(fake_temp / "nk_cprobe_1")
    _seed_stale_dir(fake_temp / "nk_r5_auth_1")
    boot_mod = importlib.import_module("nk_session_bootstrap")
    rc = boot_mod.main([
        "--preflight", "gc-drain", "--root", str(ws),
        "--max-age-hours", "1.0", "--gc-budget-sec", "5.0", "--gc-max-items", "64", "--json",
    ])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["status"] == "DRAINED"
    assert sorted(out["orphan_temp_removed"]) == ["nk_cprobe_1", "nk_r5_auth_1"]


@pytest.mark.fast
def test_ws3_streaming_minheap_and_hooks_ttls(
    minheap_gc_env: tuple[Path, Path, Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica min-heap O(K) su nk_diagnostics, TTL nk_hooks e protezione lease su nk_bootstrap."""
    fake_temp, ws, lease_ws, active_h12, lease_h12 = minheap_gc_env
    diag, hk, bt = fake_temp / "nk_diagnostics", fake_temp / "nk_hooks", fake_temp / "nk_bootstrap"

    monkeypatch.setattr(pf, "list_active_leases", lambda **_k: [{"repo_root": str(lease_ws)}])
    res = pf.gc_stale_temp_artifacts(ws, max_age_hours=1.0, diag_keep_recent=0, max_items_per_category=128, temp_root=fake_temp)

    assert res["status"] == "DRAINED"
    assert (diag / "dast_last_report.json").is_file()
    assert not (diag / f"repo_map_cache_{active_h12}.json").exists()
    assert not (diag / f"extra_{active_h12}.json").exists()
    assert len(list(diag.glob("dast_last_*.json"))) == 11
    assert not (diag / "dast_last_00.json").exists()
    assert (diag / "dast_last_13.json").is_file()
    assert len(list(diag.glob("repo_map_other_*.json"))) == 3
    assert not (diag / "repo_map_other_00.json").exists()

    assert set(res["hooks_files_removed"]) == {
        "l0_gate_old.json", "session_start_cache_old.json", "acs_thresholds_cache_old.json",
        "browser_loopback_expired.json", "browser_loopback_corrupt_old.json", "orch_tree_stale.json",
    }
    assert sorted(p.name for p in hk.iterdir()) == [
        "acs_thresholds_cache_young.json", "browser_loopback_corrupt_fresh.json", "browser_loopback_valid.json",
        "l0_gate_young.json", "orch_tree_fresh.json", "session_start_cache_young.json",
    ]
    assert sorted(p.name for p in bt.iterdir()) == [f"session_bootstrap_state_{lease_h12}.json"]
    assert res["bootstrap_files_removed"] == ["session_bootstrap_state_dead00001111.json"]


@pytest.mark.fast
def test_ws3_staging_lanes_no_future_cutoff_and_fail_closed(tmp_path: Path) -> None:
    """Verifica assenza cutoff +10^9 su .staging/lanes e comportamento fail-closed su errore registry."""
    fake_temp = tmp_path / "tmp_root"
    fake_temp.mkdir()
    ws = tmp_path / "ws_lanes"
    lanes_dir = ws / ".staging" / "lanes"

    _seed_stale_file(lanes_dir / "young_nonempty" / "work.py", "x = 1\n", 60.0)
    _age_item(lanes_dir / "young_nonempty", 60.0)
    _seed_stale_dir(lanes_dir / "old_nonempty", 7200.0)
    _seed_stale_file(lanes_dir / "empty_gitkeep" / ".gitkeep", "", 10.0)
    _seed_stale_dir(lanes_dir / "active_old", 7200.0)

    res_ok = pf.gc_stale_temp_artifacts(
        ws, max_age_hours=1.0, max_items_per_category=64,
        temp_root=fake_temp, lanes_fn=lambda *_a, **_k: {"active_old": {"owner": "c1"}},
    )

    assert sorted(res_ok["lanes_removed"]) == ["empty_gitkeep", "old_nonempty"]
    assert (lanes_dir / "young_nonempty").is_dir()
    assert (lanes_dir / "active_old").is_dir()
    assert "lanes_gc_skipped" not in res_ok

    _seed_stale_dir(lanes_dir / "old_should_survive", 7200.0)

    def _raise_reg(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("registry down")

    res_fail = pf.gc_stale_temp_artifacts(
        ws, max_age_hours=1.0, max_items_per_category=64, temp_root=fake_temp, lanes_fn=_raise_reg
    )
    assert res_fail["lanes_removed"] == []
    assert res_fail.get("lanes_gc_skipped") == "registry_unavailable"
    assert (lanes_dir / "old_should_survive").is_dir()


@pytest.mark.fast
def test_ws3_bootstrap_forwards_template_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica che --template venga inoltrato da nk_session_bootstrap a external_project_scaffolder."""
    boot_mod = importlib.import_module("nk_session_bootstrap")
    scaffolder_mod = importlib.import_module("_internal.external_project_scaffolder")
    captured: List[List[str]] = []

    def _fake_scaffolder_main(argv: List[str]) -> int:
        captured.append(list(argv))
        return 0

    monkeypatch.setattr(scaffolder_mod, "main", _fake_scaffolder_main)
    rc_fs = boot_mod.main([
        "--scaffold-external", "--name", "MyApp", "--template", "fullstack", "--dry-run", "--json",
    ])
    rc_def = boot_mod.main(["--scaffold-external", "--name", "DefApp", "--dry-run"])

    assert rc_fs == 0
    assert rc_def == 0
    assert captured[0] == ["--name", "MyApp", "--template", "fullstack", "--dry-run", "--json"]
    assert captured[1] == ["--name", "DefApp", "--template", "python", "--dry-run"]


@pytest.mark.fast
def test_ws3_diag_subdirs_active_expiry_and_cursor_rotation(tmp_path: Path) -> None:
    """Verifica rimozione ricorsiva subdir <h12>_*, scadenza active_h12 e rotazione cursore r*."""
    from _internal.nk_session_bootstrap import temp_gc_diag as tgd

    fake_temp = tmp_path / "tmp_diag"
    ws = tmp_path / "ws_cur"
    ws.mkdir()
    active_h12 = repo_path_hash12(ws.resolve())
    diag = fake_temp / "nk_diagnostics"

    sub_exp = diag / f"{active_h12}_old_run"
    _seed_stale_file(sub_exp / "nested" / "trace.json", "{}", 7200.0)
    _age_item(sub_exp / "nested", 7200.0)
    _age_item(sub_exp, 7200.0)
    _seed_stale_file(diag / f"{active_h12}_stale.log", "old", 7200.0)
    for prefix in ("a_item", "r_target", "z_recent"):
        _seed_stale_file(diag / f"{prefix}_1.log", "x", 7200.0 if prefix != "z_recent" else 60.0)

    r1 = pf.gc_stale_temp_artifacts(ws, max_age_hours=1.0, diag_keep_recent=1, max_items_per_category=1, time_budget_sec=2.0, temp_root=fake_temp, diag_cursor=0)
    assert r1["diag_cursor"] > 0
    r2 = pf.gc_stale_temp_artifacts(ws, max_age_hours=1.0, diag_keep_recent=1, max_items_per_category=1, time_budget_sec=2.0, temp_root=fake_temp, diag_cursor=r1["diag_cursor"])
    r3 = pf.gc_stale_temp_artifacts(ws, max_age_hours=1.0, diag_keep_recent=1, max_items_per_category=8, time_budget_sec=2.0, temp_root=fake_temp, diag_cursor=r2["diag_cursor"])
    all_rm = set(r1["diagnostics_removed"] + r2["diagnostics_removed"] + r3["diagnostics_removed"])
    assert f"{active_h12}_old_run" in all_rm and not sub_exp.exists()
    assert f"{active_h12}_stale.log" in all_rm and "r_target_1.log" in all_rm
    assert (diag / "z_recent_1.log").is_file()
    assert callable(tgd.gc_diagnostics_impl)


@pytest.mark.fast
def test_ws3_warm_bootstrap_light_gc_when_due(isolated_nk_env: Path) -> None:
    """Verifica GC leggero su warm path FAST_STAT solo quando lo stamp periodico e scaduto."""
    from types import SimpleNamespace
    from _internal.nk_session_bootstrap import bootstrap as bs

    fake_temp = isolated_nk_env / "nk_sys_tmp"
    ws = isolated_nk_env / "repo_warm"
    ws.mkdir(parents=True)
    stamp_dir = isolated_nk_env / "stamp_warm"
    stamp_dir.mkdir(parents=True)
    stale_dir = fake_temp / "nk_cprobe_warm1"
    _seed_stale_dir(stale_dir, 90000.0)

    bs._maybe_run_warm_temp_gc(SimpleNamespace(workspace_root=ws, temp_bootstrap_dir=stamp_dir))
    stamp = stamp_dir / pf._PERIODIC_TEMP_GC_STAMP
    assert stamp.is_file()
    assert not stale_dir.exists()

    stale_dir2 = fake_temp / "nk_cprobe_warm2"
    _seed_stale_dir(stale_dir2, 90000.0)
    bs._maybe_run_warm_temp_gc(SimpleNamespace(workspace_root=ws, temp_bootstrap_dir=stamp_dir))
    assert stale_dir2.exists()
