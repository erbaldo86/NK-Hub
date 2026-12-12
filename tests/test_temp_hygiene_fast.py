# -*- coding: utf-8 -*-
"""Test unitari anti-regressione per isolamento TEMP, WAL hygiene bounded e GC periodico."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest


def _age_path(target: Path, seconds_ago: float) -> None:
    ts = time.time() - seconds_ago
    os.utime(target, (ts, ts))


@pytest.mark.fast
def test_mutation_gate_isolates_sys_tmp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica che _run_sandbox_pytest_cmd isoli TEMP/TMP/TMPDIR, NK_HOOKS_TEMP_DIR e -k evals."""
    import _internal.builder_mutation_gate as bmg

    captured: Dict[str, Any] = {}

    def _fake_run(*, cmd: List[str], cwd: str, timeout: float, env: Dict[str, str], replace_env: bool) -> tuple[int, str, str]:
        captured.update({"cmd": cmd, "cwd": cwd, "timeout": timeout, "env": dict(env), "replace_env": replace_env})
        return 0, "", ""

    monkeypatch.setattr(bmg, "safe_subprocess_run", _fake_run)
    sb_dir, bt_dir = tmp_path / "sb", tmp_path / "bt"
    sb_dir.mkdir()
    rc, elapsed = bmg._run_sandbox_pytest_cmd(sb_dir, ["tests/test_x.py"], bt_dir, 10.0, ("-q",))
    exp_tmp, exp_hooks = str(bt_dir / "sys_tmp"), str(bt_dir / "nk_hooks_iso")
    assert (rc, 0.0 <= elapsed < 10.0, captured["replace_env"], (bt_dir / "sys_tmp").is_dir()) == (0, True, True, True)
    assert (captured["env"]["TEMP"], captured["env"]["TMP"], captured["env"]["TMPDIR"], captured["env"]["NK_HOOKS_TEMP_DIR"]) == (exp_tmp, exp_tmp, exp_tmp, exp_hooks)

    bmg._run_sandbox_pytest_cmd(sb_dir, ["tests/test_g6_integration.py"], bt_dir, 10.0, ("-q",))
    assert ("-k" in captured["cmd"], "not test_skill_evals_golden_set_and_contracts" in captured["cmd"]) == (True, True)
    (sb_dir / "tests" / "evals").mkdir(parents=True)
    bmg._run_sandbox_pytest_cmd(sb_dir, ["tests/test_g6_integration.py"], bt_dir, 10.0, ("-q",))
    assert "-k" not in captured["cmd"]


@pytest.mark.fast
def test_canary_preswap_isolates_hooks_and_temp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica isolamento TEMP e NK_HOOKS_TEMP_DIR nei canary preswap e pulizia probe_tmp."""
    from _internal.win32_2pc_engine import canary_preswap as cp
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    monkeypatch.setenv("ROGUE_VAR", "drop")
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct"))
    scratch = tmp_path / "scratch_c"
    iso_env = cp._build_isolated_canary_env(cp._LIVE_CANARY_ENV_KEYS, scratch)
    assert (iso_env["TEMP"], iso_env["TMP"], iso_env["TMPDIR"]) == (str(scratch), str(scratch), str(scratch))
    assert (iso_env["NK_HOOKS_TEMP_DIR"], (scratch / "hooks").is_dir(), "ROGUE_VAR" not in iso_env) == (str(scratch / "hooks"), True, True)
    assert iso_env.get("NK_COMMIT_TRAIN_DIR") == str(tmp_path / "ct")

    seen_envs: List[Dict[str, str]] = []

    def _fake_subproc(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_envs.append(dict(kwargs["env"]))
        rc = 1 if len(seen_envs) > 1 else 0
        return subprocess.CompletedProcess(cmd, rc, stdout=('{"ok": true}' if rc == 0 else "boom"), stderr="")

    monkeypatch.setattr(cp.subprocess, "run", _fake_subproc)
    cp._run_canary_probe(tmp_path, "print(1)", cp._CANARY_ENV_KEYS)
    assert Path(seen_envs[0]["NK_HOOKS_TEMP_DIR"]).parent == Path(seen_envs[0]["TEMP"])
    assert not Path(seen_envs[0]["TEMP"]).exists()
    with pytest.raises(TwoPhaseCommitError, match="Canary Pre-Swap"):
        cp._run_canary_probe(tmp_path, "print(1)", cp._CANARY_ENV_KEYS)


@pytest.mark.fast
def test_wal_manager_no_empty_mkdir_and_recover_prunes_bucket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica create=False su read/purge, custom_wal_dir e pruning bucket vuoti dopo recover()."""
    from _internal.win32_2pc_engine import WriteAheadLogManager, _prune_empty_temp_wal_bucket, repo_wal_bucket_hash

    sim_tmp = tmp_path / "sim_wal_tmp"
    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    repo = tmp_path / "repo_r"
    repo.mkdir()
    mgr = WriteAheadLogManager(repo_root=repo)
    missing_f = repo / "a.txt"
    assert not mgr.get_wal_path(missing_f, "tx0", create=False).parent.exists()
    mgr.update_wal_state(missing_f, "tx0", "COMMITTED")
    mgr.purge_wal(missing_f, "tx0")
    temp_wal_root = sim_tmp / "nk_2pc_wal"
    bucket = temp_wal_root / repo_wal_bucket_hash(repo)
    assert not bucket.exists()

    custom_mgr = WriteAheadLogManager(wal_dir=tmp_path / "custom_w", repo_root=repo)
    custom_mgr.get_wal_path(missing_f, "txc", create=False)
    assert (tmp_path / "custom_w").is_dir()

    outside_empty = tmp_path / "outside_empty"
    outside_empty.mkdir()
    assert (_prune_empty_temp_wal_bucket(temp_wal_root, temp_wal_root), _prune_empty_temp_wal_bucket(tmp_path, temp_wal_root), _prune_empty_temp_wal_bucket(outside_empty, temp_wal_root), outside_empty.is_dir()) == (False, False, False, True)
    stg = repo / ".staging" / "a.txt"
    stg.parent.mkdir(parents=True)
    stg.write_bytes(b"abc")
    w_path = mgr.write_wal("tx1", missing_f, stg, "0" * 64, 0, state="ABORTED")
    assert _prune_empty_temp_wal_bucket(bucket, temp_wal_root) is False and bucket.is_dir()
    mgr.recover(repo)
    assert not bucket.exists()

    w2 = mgr.write_wal("tx2", missing_f, stg, "0" * 64, 0, state="PREPARED")
    mgr.update_wal_state(missing_f, "tx2", "COMMITTED")
    assert json.loads(w2.read_text(encoding="utf-8"))["state"] == "COMMITTED"
    mgr.purge_wal(missing_f, "tx2")
    assert (w2.exists(), bucket.exists()) == (False, False)
    empty_b = temp_wal_root / "empty_manual"
    empty_b.mkdir(parents=True)
    assert (_prune_empty_temp_wal_bucket(empty_b, temp_wal_root), empty_b.exists()) == (True, False)


@pytest.mark.fast
def test_wal_hygiene_bounded_scan_and_empty_bucket_prune(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica limite bucket/tempo di _collect_temp_bucket_wals e pruning di bucket vuoti."""
    from _internal.nk_session_bootstrap.bootstrap import NKSessionBootstrap
    from _internal.nk_session_bootstrap import wal_hygiene as wh
    from _internal.nk_common.transcript_guards import wal_bucket_hash

    sim_tmp, ws = tmp_path / "sim_hyg_tmp", tmp_path / "ws_hyg"
    wal_root = sim_tmp / "nk_2pc_wal"
    for d in (ws / ".agents", ws / "scripts", ws / "nk_tracking", wal_root / "quarantine", wal_root / "ext_b", wal_root / "empty_stale", wal_root / "empty_fresh"):
        d.mkdir(parents=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text('{"metrics":{"unit_tests_pass_pct":{"value":100.0}}}', encoding="utf-8")
    (wal_root / "stray.txt").write_text("x", encoding="utf-8")
    (wal_root / "ext_b" / "ignore.txt").write_text("x", encoding="utf-8")
    (wal_root / "ext_b" / "b.wal").write_text(json.dumps({"state": "COMMITTED", "target_path": str(ws / "scripts" / "b.py")}), encoding="utf-8")
    _age_path(wal_root / "empty_stale", 180.0)

    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    discovered: List[tuple[Path, float]] = []
    assert wh._collect_temp_bucket_wals(tmp_path / "no_wal_dir", ws.resolve(), set(), discovered) == 0
    assert wh._collect_temp_bucket_wals(wal_root, ws.resolve(), set(), discovered, max_buckets=10, max_seconds=1.0) == 3
    assert (len(discovered), not (wal_root / "empty_stale").exists(), (wal_root / "empty_fresh").exists()) == (1, True, True)
    assert (wh._try_prune_empty_bucket(str(wal_root / "empty_fresh"), time.time() - 5.0, time.time(), 60.0), wh._try_prune_empty_bucket(str(wal_root / "ext_b"), 0.0, time.time(), 0.0)) == (False, False)
    assert wh._entry_is_reparse_fast(SimpleNamespace(stat=lambda **_k: (_ for _ in ()).throw(OSError("bad")))) is True

    for idx in range(25):
        (wal_root / f"cap_{idx:03d}").mkdir(exist_ok=True)
    assert wh._collect_temp_bucket_wals(wal_root, ws.resolve(), set(), [], max_buckets=10, max_seconds=1.0) == 10

    ws_bucket = wal_root / wal_bucket_hash(ws.resolve())
    ws_bucket.mkdir(parents=True)
    fresh_wal = ws_bucket / "fresh.tx0.wal"
    fresh_wal.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "a.py")}), encoding="utf-8")
    boot = NKSessionBootstrap(workspace_root=ws)
    boot._cached_root_mtime = 123.0
    assert wh.purge_stale_wal_files(boot, ttl_seconds=60.0)["stale_wals_purged"] == 0 and boot._cached_root_mtime == 123.0

    _age_path(fresh_wal, 180.0)
    assert wh.purge_stale_wal_files(boot, ttl_seconds=60.0)["stale_wals_purged"] == 1 and boot._cached_root_mtime is None
    ws_bucket.mkdir(parents=True)
    stale_wal, stale_tmp = ws_bucket / "x.tx1.wal", ws_bucket / "x.wal_tmp"
    stale_wal.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "a.py")}), encoding="utf-8")
    stale_tmp.write_text("{}", encoding="utf-8")
    _age_path(stale_wal, 180.0)
    _age_path(stale_tmp, 180.0)
    res = wh.purge_stale_wal_files(boot, ttl_seconds=60.0)
    assert (res["stale_wals_purged"], stale_wal.exists(), stale_tmp.exists(), ws_bucket.exists()) == (2, False, False, False)


@pytest.mark.fast
def test_gc_stale_temp_artifacts_extended_categories_and_protections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica pulizia estesa di nk_2pc_wal, nk_hooks, nk_bootstrap e orphan dirs con protezioni attive."""
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12
    from _internal.nk_session_bootstrap import preflight as pf

    sim_tmp, ws = tmp_path / "sim_gc_ext", tmp_path / "ws_ext"
    ws.mkdir()
    h12 = repo_path_hash12(ws.resolve())
    live_tgt = ws / "live.txt"
    live_tgt.write_text("ok", encoding="utf-8")

    b_empty, b_comm, b_live = sim_tmp / "nk_2pc_wal" / "aaaa1111bbbb", sim_tmp / "nk_2pc_wal" / "cccc2222dddd", sim_tmp / "nk_2pc_wal" / "eeee3333ffff"
    hk, bt = sim_tmp / "nk_hooks", sim_tmp / "nk_bootstrap"
    vtpl, trsi_old, can_old = sim_tmp / "nk_g1_fast_vtpl_999", sim_tmp / "nk_tensor_rsi" / "deadbeef0000", sim_tmp / "nk_canary_preswap" / "golden_1"
    for d in (b_empty, b_comm, b_live, hk, bt, vtpl, trsi_old, can_old):
        d.mkdir(parents=True)
    (b_comm / "a.wal").write_text(json.dumps({"state": "COMMITTED", "target_path": str(live_tgt)}), encoding="utf-8")
    (b_live / "b.wal").write_text(json.dumps({"state": "PREPARED", "target_path": str(live_tgt)}), encoding="utf-8")
    (hk / "hard_denies_default_1.jsonl").write_text("x", encoding="utf-8")
    (hk / "l0_gate_cid1.json").write_text("{}", encoding="utf-8")
    (bt / "session_bootstrap_state_deaddeadbeef.json").write_text("{}", encoding="utf-8")
    (bt / f"session_bootstrap_state_{h12}.json").write_text("{}", encoding="utf-8")
    for item in (b_empty, b_comm, b_comm / "a.wal", b_live, b_live / "b.wal", hk / "hard_denies_default_1.jsonl", hk / "l0_gate_cid1.json", bt / "session_bootstrap_state_deaddeadbeef.json", bt / f"session_bootstrap_state_{h12}.json", vtpl, trsi_old, can_old):
        _age_path(item, 7200.0)

    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    res = pf.gc_stale_temp_artifacts(ws, max_age_hours=1.0, diag_keep_recent=0)
    assert (set(res["wal_buckets_removed"]), res["hooks_files_removed"], res["bootstrap_files_removed"]) == ({"aaaa1111bbbb", "cccc2222dddd"}, ["hard_denies_default_1.jsonl"], ["session_bootstrap_state_deaddeadbeef.json"])
    assert (b_live.is_dir(), (hk / "l0_gate_cid1.json").is_file(), (bt / f"session_bootstrap_state_{h12}.json").is_file(), vtpl.exists(), trsi_old.exists(), can_old.exists()) == (True, True, True, False, False, False)


@pytest.mark.fast
def test_gc_wal_safety_guards_and_caps(tmp_path: Path) -> None:
    """Verifica guardie _is_orphan_wal_file_safe_to_gc, _try_gc_single_wal_bucket e limiti max_items."""
    from _internal.nk_session_bootstrap import preflight as pf

    sim_tmp, live_tgt = tmp_path / "sim_guards", tmp_path / "live.txt"
    live_tgt.write_text("ok", encoding="utf-8")
    now = time.time()
    cutoff = now - 3600.0
    gdir = tmp_path / "wals"
    gdir.mkdir()
    fresh_w, bad_w, list_w, prep_live, prep_empty, comm_w, cfs_w, abrt_w, prep_gone = (
        gdir / "fresh.wal", gdir / "bad.wal", gdir / "list.wal", gdir / "pl.wal", gdir / "pe.wal",
        gdir / "c.wal", gdir / "cfs.wal", gdir / "ab.wal", gdir / "pg.wal",
    )
    fresh_w.write_text(json.dumps({"state": "COMMITTED"}), encoding="utf-8")
    bad_w.write_text("{bad", encoding="utf-8")
    list_w.write_text("[]", encoding="utf-8")
    prep_live.write_text(json.dumps({"state": "PREPARED", "target_path": str(live_tgt)}), encoding="utf-8")
    prep_empty.write_text(json.dumps({"state": "PREPARED", "target_path": ""}), encoding="utf-8")
    comm_w.write_text(json.dumps({"state": "COMMITTED"}), encoding="utf-8")
    cfs_w.write_text(json.dumps({"state": "COMMITTED_FS"}), encoding="utf-8")
    abrt_w.write_text(json.dumps({"state": "ABORTED"}), encoding="utf-8")
    prep_gone.write_text(json.dumps({"state": "PREPARED", "target_path": str(tmp_path / "missing.txt")}), encoding="utf-8")
    for wf in (bad_w, list_w, prep_live, prep_empty, comm_w, cfs_w, abrt_w, prep_gone):
        _age_path(wf, 7200.0)

    assert [pf._is_orphan_wal_file_safe_to_gc(wf, cutoff) for wf in (fresh_w, bad_w, list_w, prep_live, prep_empty)] == [False] * 5
    assert [pf._is_orphan_wal_file_safe_to_gc(wf, cutoff) for wf in (comm_w, cfs_w, abrt_w, prep_gone)] == [True] * 4

    w_root = sim_tmp / "nk_2pc_wal"
    for name in ("quarantine", "prot_b", "nonwal_b", "ok1_b", "ok2_b"):
        (w_root / name).mkdir(parents=True)
    (w_root / "nonwal_b" / "note.txt").write_text("keep", encoding="utf-8")
    for name in ("quarantine", "prot_b", "nonwal_b", "ok1_b", "ok2_b"):
        _age_path(w_root / name, 7200.0)
    assert pf._try_gc_single_wal_bucket(w_root / "nonwal_b", cutoff) is False and (w_root / "nonwal_b").is_dir()
    removed = pf._gc_stale_temp_wal_buckets(sim_tmp, cutoff, {"prot_b"}, max_items=1)
    assert (len(removed), removed[0] in {"ok1_b", "ok2_b"}, (w_root / "quarantine").is_dir(), (w_root / "prot_b").is_dir()) == (1, True, True, True)

    for d_name in ("nk_g1_fast_vtpl_1", "nk_g1_tc_tpl_1", "nk_g1_tc_tpl_2", "nk_g1_tc_tpl_3"):
        od = sim_tmp / d_name
        od.mkdir(parents=True)
        _age_path(od, 7200.0)
    assert len(pf._gc_extra_orphan_temp_dirs(sim_tmp, cutoff, set(), max_items=2)) == 2


@pytest.mark.fast
def test_periodic_temp_gc_rate_limit_and_bootstrap_cold_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica rate-limit 6h, esecuzione a stamp scaduto e aggancio solo su cold bootstrap."""
    from _internal.nk_session_bootstrap.bootstrap import NKSessionBootstrap
    from _internal.nk_session_bootstrap import preflight as pf

    sim_tmp, ws = tmp_path / "sim_p_gc", tmp_path / "ws_p_gc"
    for d in (ws / ".agents", ws / "scripts", ws / "nk_tracking", sim_tmp / "nk_g1_fast_vtpl_old"):
        d.mkdir(parents=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text('{"metrics":{"unit_tests_pass_pct":{"value":100.0}}}', encoding="utf-8")
    _age_path(sim_tmp / "nk_g1_fast_vtpl_old", 90000.0)

    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    boot = NKSessionBootstrap(workspace_root=ws)
    stamp = sim_tmp / "nk_bootstrap" / ".temp_gc_last_run.json"
    cold = boot.run_bootstrap(fast_stat=False, prompt="cold prompt")
    assert (cold["status"], cold["context_mode"], boot.explicit_prompt, stamp.is_file(), (sim_tmp / "nk_g1_fast_vtpl_old").exists()) == ("PASS", "CLI_STANDALONE", "cold prompt", True, False)
    assert pf.maybe_run_periodic_temp_gc(ws, boot.temp_bootstrap_dir) is None
    stamp.unlink()
    warm = boot.run_bootstrap(fast_stat=True)
    cold2 = boot.run_bootstrap(fast_stat=False)
    assert (warm["status"], "fast_stat" in warm["checks"], "fast_stat" not in cold2["checks"], warm["duration_ms"] < 30.0, stamp.is_file()) == ("PASS", True, True, True, True)
    active = NKSessionBootstrap(workspace_root=ws, conversation_id="cid-active").run_bootstrap(fast_stat=False)
    assert active["context_mode"] == "ACTIVE_SESSION"
    stamp.write_text('{"ts": 0}', encoding="utf-8")
    _age_path(stamp, 25000.0)
    expired_res = pf.maybe_run_periodic_temp_gc(ws, boot.temp_bootstrap_dir)
    assert isinstance(expired_res, dict) and "total_removed" in expired_res
