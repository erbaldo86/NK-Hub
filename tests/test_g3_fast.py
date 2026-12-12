# -*- coding: utf-8 -*-
"""Test Grid G3 Fast L1 consolidati: C-031, C-033, C-035, C-036, C-038, C-039, C-040, C-064, C-084, C-085."""

from __future__ import annotations

import ast
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g3]


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_expect_error(fn: Any, *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
    except Exception as exc:
        return f"{type(exc).__name__}:{exc}"
    return ""


def _setup_bootstrap_ws(base: Path, *, with_anchor: bool = False) -> Path:
    ws = base / "ws"
    (ws / "nk_tracking").mkdir(parents=True, exist_ok=True)
    baseline = {
        "_version": "1.0.0-Generation",
        "metrics": {"skills_audited": 6, "crv_macro_phases": 4, "unit_tests_total": {"value": 1}, "unit_tests_pass_pct": {"value": 100.0}},
    }
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    if with_anchor:
        (ws / "nk_tracking" / "anchor").mkdir(parents=True, exist_ok=True)
        (ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"event":"INIT"}\n', encoding="utf-8")
    return ws


def _setup_registry_hub(base: Path) -> Path:
    hub = base / "hub"
    sk_dir = hub / ".agents" / "skills" / "NK-Builder-Skill"
    sk_dir.mkdir(parents=True, exist_ok=True)
    (sk_dir / "SKILL.md").write_text(
        '---\nname: "NK-Builder-Skill"\nversion: "1.0.0-Generation"\n'
        'domain_id: "DOM-03"\ntools: [read_file]\nenable_mcp_tools: false\n---\n# Builder\n',
        encoding="utf-8",
    )
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "sample_tool.py").write_text(
        '"""Sample tool.\n@domain_id: DOM-03\n"""\n\ndef run() -> int:\n    return 1\n',
        encoding="utf-8",
    )
    (hub / "nk_genome").mkdir(parents=True, exist_ok=True)
    return hub


def _run_bad_cache_payloads(boot: Any, fc: Any, ws_key: str) -> bool:
    now_ts = time.time()
    mem_key = boot._cache_mem_key
    bad_payloads: List[Dict[str, Any]] = [
        {"workspace_root": ws_key, "timestamp_epoch": None, "root_mtime": 1.0},
        {"workspace_root": ws_key, "timestamp_epoch": True, "root_mtime": 1.0},
        {"workspace_root": ws_key, "timestamp_epoch": "bad", "root_mtime": 1.0},
    ]
    for bad_ts in (float("nan"), float("inf"), float("-inf")):
        bad_payloads.append({"workspace_root": ws_key, "timestamp_epoch": bad_ts, "root_mtime": 1.0})
        bad_payloads.append({"workspace_root": ws_key, "timestamp_epoch": now_ts, "root_mtime": bad_ts})
    for bad_payload in bad_payloads:
        v1 = fc.is_cache_entry_valid(boot, bad_payload, ws_key, now=now_ts)
        v2 = fc.can_fast_pass(boot, cached=bad_payload)
        boot.fast_cache_file.write_text(json.dumps(bad_payload), encoding="utf-8")
        boot._MEMORY_CACHE.pop(mem_key, None)
        v3 = boot._load_fast_cache() is None
        if (v1, v2, v3) != (False, False, True):
            return False
    return True


def _run_fast_pass_invalidations(ws: Path, tp: Path, fc: Any) -> List[bool]:
    self_ext = SimpleNamespace(
        workspace_root=ws, _get_root_mtime=lambda: 10.0, _get_staging_mtime=lambda: 5.0,
        _is_staging_dirty=lambda cached=None: False, _has_root_file_pollution_quick=lambda is_h: True,
        _load_fast_cache=lambda: None, explicit_prompt=None, explicit_transcript_path=None, conversation_id="cid1",
    )
    now = time.time()
    base_c = {
        "timestamp_epoch": now, "status": "PASS", "root_hygiene_violations": [],
        "root_mtime": 10.0, "staging_mtime": 5.0, "conversation_id": "cid1",
        "last_transcript_path": "", "last_transcript_size": 0,
    }
    return [
        fc.can_fast_pass(self_ext, {}),
        fc.can_fast_pass(self_ext, {**base_c, "root_hygiene_violations": ["x.py"]}),
        fc.can_fast_pass(self_ext, {**base_c, "explicit_prompt_used": True}),
        fc.can_fast_pass(self_ext, {**base_c, "root_mtime": 99.0}),
        fc.can_fast_pass(self_ext, {**base_c, "staging_mtime": 99.0}),
        fc.can_fast_pass(self_ext, {**base_c, "conversation_id": "other"}),
        fc._verify_tp_delta_window(ws / "miss.jsonl", None, base_c, now, 60.0, 1000),
        fc._verify_tp_delta_window(tp, None, {**base_c, "last_transcript_size": 9999}, now, 60.0, 1000),
        fc._verify_tp_delta_window(tp, None, {**base_c, "last_transcript_size": 0}, now, 60.0, 1000),
    ]


def test_c031_bootstrap_root_wal_and_fast_stat(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-064] Verifica root isolation, WAL hygiene, TTL fast-stat, immutabilita cache e fail-closed."""
    import _internal.nk_session_bootstrap as fc

    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_bootstrap_ws(tmp_path)
    rogue = ws / "rogue_root.py"
    rogue.write_text("x = 1\n", encoding="utf-8")
    iso_bad = mod.verify_project_isolation(ws)
    rogue.unlink()
    wal_dir = ws / ".wal"
    wal_dir.mkdir()
    (wal_dir / "corrupt.wal").write_text("{broken", encoding="utf-8")
    stale_wal = wal_dir / "stale.wal"
    stale_wal.write_text('{"state": "PENDING"}', encoding="utf-8")
    old_ts = time.time() - 120.0
    os.utime(stale_wal, (old_ts, old_ts))
    (wal_dir / "committed.wal").write_text('{"state": "COMMITTED"}', encoding="utf-8")
    wal_res = mod.enforce_wal_hygiene(workspace_root=ws, ttl_seconds=60.0)
    boot1 = mod.run_bootstrap(workspace_root=ws, fast_stat=True, conversation_id="g3_c031")
    boot2 = mod.run_bootstrap(workspace_root=ws, fast_stat=True, conversation_id="g3_c031")
    inv = mod.verify_fast_stat_invariant(workspace_root=ws, conversation_id="g3_c031")

    boot_imm = mod.NKSessionBootstrap(workspace_root=ws)
    r_imm1 = boot_imm.run_bootstrap()
    snap_before = boot_imm._MEMORY_CACHE[boot_imm._cache_mem_key]
    snap_before["duration_ms"] = -999.0
    r_imm2 = boot_imm.run_bootstrap()
    imm_isolated = boot_imm._MEMORY_CACHE[boot_imm._cache_mem_key] is not snap_before
    bad_ok = _run_bad_cache_payloads(boot_imm, fc, str(ws))
    tp = tmp_path / "tp_sb.jsonl"
    tp.write_text('{"role":"user","text":"continua"}\n', encoding="utf-8")
    ((isolated_nk_env / "nk_hooks_env") / "probe_cid_live.jsonl").write_text("{}", encoding="utf-8")

    got = [
        iso_bad["passed"], "rogue_root.py" in iso_bad["violations"], mod.verify_project_isolation(ws)["passed"],
        wal_res["passed"], wal_res["corrupted_wals_quarantined"], wal_res["stale_wals_purged"], (wal_dir / "committed.wal").is_file(),
        boot1["status"], boot2["checks"]["fast_stat"]["status"], inv["fast_pass_eligible"], inv["ttl_seconds"],
        r_imm1["status"], r_imm2["status"], snap_before["duration_ms"], imm_isolated, bad_ok,
        mod.NKSessionBootstrap._resolve_bootstrap_cache_paths(ws, "cid_a")[0] == f"{ws}::cid_a",
        mod.NKSessionBootstrap._infer_active_conversation_id(60.0),
    ]
    assert got == [False, True, True, True, 1, 1, True, "PASS", "PASS", True, 900.0, "PASS", "PASS", -999.0, True, True, True, "cid_live"]
    assert _run_fast_pass_invalidations(ws, tp, fc) == [False] * 9
    assert _run_mission_hub_contracts_branches(tmp_path) == [True, (), True, True, True, True, True, True, True, True, True, True]
    assert _run_mission_hub_ledger_branches(tmp_path) == [True, True, True, True, 1, 1, True, True, True, True, True, True, True, True, True, True, ("ESCALATE_MODEL_PRO", "ADR_AMENDMENT_REQUIRED"), "HALT", True, ["n2"]]


def _run_root_hygiene_scandir_fallback(ws: Path, mod: Any, rh: Any) -> Tuple[List[str], List[str]]:
    self_ext = SimpleNamespace(
        workspace_root=ws, _get_root_mtime=lambda: 10.0, _get_staging_mtime=lambda: 5.0,
        _is_staging_dirty=lambda cached=None: False, _has_root_file_pollution_quick=lambda is_h: True,
        _load_fast_cache=lambda: None,
    )
    hub_ext = ws.parent / "hub_ext_rh"
    (hub_ext / "app").mkdir(parents=True, exist_ok=True)
    (hub_ext / "app" / "x.py").write_text("1", encoding="utf-8")
    orig_os, orig_mod_hub, orig_c_hub = rh.os, mod.HUB_ROOT, rh._consts.HUB_ROOT
    try:
        rh.os = SimpleNamespace(scandir=lambda _p: (_ for _ in ()).throw(OSError("denied")))
        mod.HUB_ROOT = hub_ext.resolve()
        rh._consts.HUB_ROOT = hub_ext.resolve()
        ext_v = rh.check_root_hygiene(self_ext, use_fast_cache=False)["violations"]
        mod.HUB_ROOT = ws.resolve()
        rh._consts.HUB_ROOT = ws.resolve()
        hub_v = rh.check_root_hygiene(self_ext, use_fast_cache=False)["violations"]
    finally:
        rh.os, mod.HUB_ROOT, rh._consts.HUB_ROOT = orig_os, orig_mod_hub, orig_c_hub
    return ext_v, hub_v


def _run_verify_baseline_schemas(bl_ws: Path, pf_ssot: Any) -> List[Any]:
    bl_ws.mkdir(exist_ok=True)
    bl_boot = SimpleNamespace(workspace_root=bl_ws, _cached_baseline_stat=None)
    r_miss = pf_ssot.verify_baseline(bl_boot)["passed"]
    bl = bl_ws / "nk_tracking" / "quality_baseline.json"
    bl.parent.mkdir(parents=True)
    bl.write_text(json.dumps({"pass_rate_pct": 100.0, "total_tests": 12}), encoding="utf-8")
    r_flat = pf_ssot.verify_baseline(bl_boot)
    st = os.stat(bl)
    r_hit = pf_ssot.verify_baseline(
        bl_boot, cached={"baseline_stat": [str(bl), st.st_mtime_ns, st.st_size], "checks": {"quality_baseline": {"passed": True, "cached_hit": 1}}},
    )["cached_hit"]
    bl_boot._cached_baseline_stat = None
    bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": 100, "unit_tests_total": 7}}), encoding="utf-8")
    r_met = pf_ssot.verify_baseline(bl_boot)["total_tests"]
    bad_vals = []
    for bad_txt in (json.dumps({"pass_rate": 95.0}), "{corrupt"):
        bl_boot._cached_baseline_stat = None
        bl.write_text(bad_txt, encoding="utf-8")
        bad_vals.append(pf_ssot.verify_baseline(bl_boot)["passed"])
    return [r_miss, r_flat["passed"], r_flat["total_tests"], r_hit, r_met, bad_vals]


def _setup_root_hygiene_ws(tmp_path: Path) -> Path:
    ws = _setup_bootstrap_ws(tmp_path)
    (ws / ".wal").mkdir()
    (ws / ".wal" / "active.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    (ws / ".staging" / "lanes" / "L1").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "L1" / "draft.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "keep.txt").write_text("k", encoding="utf-8")
    (ws / ".hidden_file").write_text("x", encoding="utf-8")
    (ws / "quality_baseline.json.bak").write_text("x", encoding="utf-8")
    old_t = time.time() - 120.0
    for name in ("orphan.tmp", "old.bak"):
        f = ws / name
        f.write_text("x", encoding="utf-8")
        os.utime(f, (old_t, old_t))
    return ws


def test_c031_root_hygiene_cleanup_and_staging_cache(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-036][C-037] Copre cleanup root temp, staging dirty/cache, scandir fallback e verify_baseline."""
    import _internal.nk_session_bootstrap as rh
    from _internal.nk_session_bootstrap import preflight_ssot as pf_ssot

    ws = _setup_root_hygiene_ws(tmp_path)
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    active_skip = rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0)
    (ws / ".wal" / "active.wal").unlink()
    cleaned_n = rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0)
    stg_clean = (rh.get_staging_mtime(boot) > 0.0, rh.is_staging_dirty(boot), rh._dir_has_non_gitkeep_files(ws / ".staging"))
    (ws / ".staging" / "sub_empty").mkdir(parents=True)
    (ws / ".staging" / "sub_empty" / ".gitkeep").write_text("", encoding="utf-8")
    (ws / ".staging" / "real.py").write_text("y = 2\n", encoding="utf-8")
    mt = os.stat(ws / ".staging").st_mtime
    boot_c = SimpleNamespace(workspace_root=ws, _cached_staging_mtime=None, _get_staging_mtime=lambda: mt)
    boot_nomx = SimpleNamespace(workspace_root=ws, _try_acquire_2pc_mutex_nonblocking=lambda _r: None)
    (ws / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "app").mkdir()
    (ws / "app" / "x.py").write_text("1", encoding="utf-8")
    (ws / "bad.tmp").write_text("1", encoding="utf-8")
    (ws / "user.py").write_text("1", encoding="utf-8")
    ext_v, hub_v = _run_root_hygiene_scandir_fallback(ws, mod, rh)

    got = [
        active_skip, cleaned_n, (ws / "keep.txt").is_file(), stg_clean,
        rh.is_staging_dirty(boot), rh.get_root_mtime(boot) > 0.0,
        rh.is_staging_dirty(boot_c, cached={"staging_mtime": mt, "staging_dirty_warning": True}),
        rh.cleanup_orphan_root_temp_files(boot_nomx, ttl_seconds=60.0), rh._dir_has_non_gitkeep_files(ws / "no_stg"),
        rh.has_root_file_pollution_quick(boot, is_hub_root=False), rh.has_root_file_pollution_quick(boot, is_hub_root=True),
        rh.has_root_file_pollution_quick(SimpleNamespace(workspace_root=ws / "missing"), is_hub_root=False),
        ext_v, hub_v,
    ]
    assert got == [0, 2, True, (True, False, False), True, True, True, 0, False, True, True, False, ["app", "bad.tmp", "user.py"], ["app", "bad.tmp", "conftest.py", "user.py"]]
    assert _run_verify_baseline_schemas(tmp_path / "bl_ws", pf_ssot) == [False, True, 12, 1, 7, [False, False]]
    assert _run_mission_hub_dag_and_cli_branches(tmp_path) == [("a/b", True), True, True, True, True, False, True, True, True, True, True, True, 2, 1, (False, False), [0, 1, 1, 0, 0, 0, 0, 0]]


def _run_wal_states_and_quarantine(ws: Path, tmp_path: Path, mod: Any, wh: Any) -> Dict[str, Any]:
    wal_dir = ws / ".wal"
    (wal_dir / "quarantine").mkdir(parents=True)
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    act_before = wh.has_actionable_wal_entries(boot)
    bad_utf, empty_w, list_w = wal_dir / "bad_utf.wal", wal_dir / "empty.wal", wal_dir / "list.wal"
    bad_utf.write_bytes(b"\xff\xfe")
    empty_w.write_text("   \n", encoding="utf-8")
    list_w.write_text("[1, 2]", encoding="utf-8")
    jl_c, jl_p, jl_bad = wal_dir / "committed.wal", wal_dir / "pending.wal", wal_dir / "jl_bad.wal"
    jl_c.write_text('{"state":"PENDING"}\n\n{"state":"COMMITTED"}\n', encoding="utf-8")
    jl_p.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "a.py")}) + "\n", encoding="utf-8")
    jl_bad.write_text('{"state":"PENDING"}\n[1,2]\n', encoding="utf-8")
    states = (
        wh.inspect_wal_state(tmp_path / "missing.wal"), wh.inspect_wal_state(bad_utf), wh.inspect_wal_state(empty_w),
        wh.inspect_wal_state(list_w), wh.inspect_wal_state(jl_c), wh.inspect_wal_state(jl_p), wh.inspect_wal_state(jl_bad),
    )
    act_after = wh.has_actionable_wal_entries(boot)
    t_out, t_empty, t_list = tmp_path / "out.wal", tmp_path / "empty_t.wal", tmp_path / "list_t.wal"
    t_out.write_text(json.dumps({"target_path": str(tmp_path / "elsewhere.py")}), encoding="utf-8")
    t_empty.write_text('{"target_path":""}', encoding="utf-8")
    t_list.write_text("[]", encoding="utf-8")
    targets = (
        wh._wal_targets_workspace(jl_p, ws.resolve()), wh._wal_targets_workspace(t_out, ws.resolve()),
        wh._wal_targets_workspace(t_empty, ws.resolve()), wh._wal_targets_workspace(t_list, ws.resolve()),
    )
    (wal_dir / "quarantine" / "dup.wal").write_text("old", encoding="utf-8")
    bad1 = wal_dir / "dup.wal"
    bad1.write_text("{bad1", encoding="utf-8")
    q1 = wh.quarantine_corrupted_wal(boot, bad1)
    q_miss = wh.quarantine_corrupted_wal(boot, wal_dir / "missing_dup.wal")
    return {"act_before": act_before, "states": states, "act_after": act_after, "targets": targets, "q1": q1, "q_miss": q_miss}


def _run_wal_purge_and_collision(pf_ws: Path, sim_tmp: Path, mod: Any, wh: Any) -> List[Any]:
    bucket = sim_tmp / "nk_2pc_wal" / "custom_bucket"
    bucket.mkdir(parents=True, exist_ok=True)
    (sim_tmp / "nk_2pc_wal" / "quarantine").mkdir(parents=True, exist_ok=True)
    tmp_wal = pf_ws / ".wal" / "draft.wal_tmp"
    tmp_wal.parent.mkdir(parents=True, exist_ok=True)
    tmp_wal.write_text("tmp", encoding="utf-8")
    (pf_ws / ".wal" / "quarantine").mkdir(exist_ok=True)
    (pf_ws / ".wal" / "quarantine" / "q.wal").write_text("{bad", encoding="utf-8")
    ext_wal = bucket / "ext.wal"
    ext_wal.write_text(json.dumps({"state": "PENDING", "target_path": str(pf_ws / "scripts" / "x.py")}), encoding="utf-8")
    old_t = time.time() - 120.0
    os.utime(tmp_wal, (old_t, old_t))
    os.utime(ext_wal, (old_t, old_t))
    boot_p = mod.NKSessionBootstrap(workspace_root=pf_ws)
    res_purge = wh.purge_stale_wal_files(boot_p, ttl_seconds=60.0)
    (pf_ws / ".wal" / "p.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    boot_p._try_acquire_2pc_mutex_nonblocking = lambda _r=None: None
    res_busy = wh.purge_stale_wal_files(boot_p, ttl_seconds=60.0)
    boot_p._try_acquire_2pc_mutex_nonblocking = lambda _r=None: -2
    res_err = wh.purge_stale_wal_files(boot_p, ttl_seconds=60.0)
    wf, qdir = pf_ws / "tx1.wal", pf_ws / ".wal" / "quarantine"
    wf.write_text('{"state": "PREPARED"}', encoding="utf-8")
    os.utime(wf, (1000.0, 1000.0))
    (qdir / f"{wf.name}.42_0.quarantine").write_text("x", encoding="utf-8")
    chk_s = SimpleNamespace(_is_committed_wal=lambda _p: False)
    stale_before = wh._is_stale_uncommitted_wal(chk_s, wf, qdir, 1020.0, 10.0)
    ok_q, moved_q = wh._quarantine_or_remove_wal(wf, qdir, True, 42, 0)
    return [res_purge["stale_wals_purged"], (pf_ws / ".wal" / "quarantine" / "q.wal").is_file(), res_busy["mutex_busy"], res_err["mutex_error"], wh.is_wal_filename("a.wal_2pc.jsonl"), wh.is_wal_filename("a.txt"), stale_before, ok_q, moved_q, (qdir / f"{wf.name}.42_1.quarantine").is_file()]


def _run_wal_and_preflight_extra_edges(tmp_path: Path) -> List[Any]:
    from _internal.nk_session_bootstrap import preflight as pf, wal_hygiene as wh

    e_dir = tmp_path / "ewal"
    e_dir.mkdir()
    blank_w = tmp_path / "blank.wal"
    blank_w.write_text("\n  \n", encoding="utf-8")
    bad_tgt = tmp_path / "bad_tgt.wal"
    bad_tgt.write_text("{bad", encoding="utf-8")
    empty_c, bad_c = tmp_path / "ec.wal", tmp_path / "bc.wal"
    empty_c.write_text("", encoding="utf-8")
    bad_c.write_text('{"state":"COMMITTED"}\n{bad\n', encoding="utf-8")
    rm_f = tmp_path / "rm_q.wal"
    rm_f.write_text("x", encoding="utf-8")
    anc_chk = SimpleNamespace(anchor_file=tmp_path / "no_anchor.jsonl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wh.os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("busy")))
        q_rm = wh._quarantine_or_remove_wal(rm_f, tmp_path, True, 1, 0)
        mp.setattr(wh, "atomic_write_text", lambda *_a, **_k: (False, "DISK"))
        err_anc = _run_expect_error(wh._write_anchor_atomic, tmp_path / "a.jsonl", "{}", tmp_path)

    stamp_d = tmp_path / "gc_stamp"
    stamp_d.mkdir()
    (stamp_d / pf._PERIODIC_TEMP_GC_STAMP).write_text("{}", encoding="utf-8")
    skip_gc = pf.maybe_run_periodic_temp_gc(tmp_path, stamp_d, interval_sec=9999.0)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pf, "atomic_write_json", lambda *_a, **_k: (False, "ERR"))
        fail_exp = _run_expect_error(pf._export_probe_report, str(tmp_path / "p.json"), {}, False)
        fail_gc = pf.maybe_run_periodic_temp_gc(tmp_path, tmp_path / "gc_s2", interval_sec=0.0)
    rc_bad_act, _ = pf.run_preflight_cli("bad_action", root=tmp_path)
    rc_con, _ = pf.run_preflight_cli("conflicts", root=tmp_path, plans_json="{bad")
    rc_pm = pf.run_probe_env_cli(check_module="json", as_json=False)
    rc_ph = pf.run_probe_env_cli(as_json=False)
    return [
        wh._dir_has_wal_entries(tmp_path / "no_dir"), wh.inspect_wal_state(blank_w), wh._wal_targets_workspace(bad_tgt, tmp_path),
        wh.is_committed_wal(empty_c), wh.is_committed_wal(bad_c), wh._is_stale_uncommitted_wal(anc_chk, tmp_path / "miss.wal", tmp_path, 100.0, 10.0),
        q_rm, wh._ensure_wal_quarantine(tmp_path, tmp_path / "q", False), "OSError:" in err_anc, wh._validate_anchor_jsonl(anc_chk, False)[0],
        wh.safe_remove_file(tmp_path / "absent.txt"), skip_gc, fail_gc, "OSError:" in fail_exp,
        pf._classify_report_prefix("DAST_Report_2026"), pf._classify_report_prefix("x_20260101"),
        pf.PreflightHealthChecker().workspace_root.is_dir(), rc_bad_act, rc_con, rc_pm, rc_ph,
    ]


def test_c031_wal_hygiene_states_quarantine_and_mutex(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-037][C-038] Copre is_committed_wal, check_ssot_anchor, inspect_wal_state, quarantine e purge."""
    from _internal.nk_session_bootstrap import preflight as pf, wal_hygiene as wh

    wh.release_2pc_mutex(None)
    wh.release_2pc_mutex(0)
    mod = load_nk_script_module("nk_session_bootstrap")
    wal_res = _run_wal_states_and_quarantine(_setup_bootstrap_ws(tmp_path), tmp_path, mod, wh)

    pf_ws = tmp_path / "pf_ws"
    (pf_ws / "nk_tracking" / "handoff" / "stashes").mkdir(parents=True)
    chk = pf.PreflightHealthChecker(workspace_root=pf_ws)
    anc_miss, anc_fix = wh.check_ssot_anchor(chk, auto_fix=False)["passed"], wh.check_ssot_anchor(chk, auto_fix=True)["passed"]
    chk.anchor_file.write_text('{"event":"A"}\n\n{"event":"A"}\n{bad\n', encoding="utf-8")
    (pf_ws / "session_anchor.jsonl").write_text('{"event":"ROGUE"}\n', encoding="utf-8")
    anc_san = wh.check_ssot_anchor(chk, auto_fix=True)
    (pf_ws / "nk_tracking" / "handoff" / "stashes" / "old.patch").write_text("diff\n", encoding="utf-8")
    purge_res = _run_wal_purge_and_collision(pf_ws, isolated_nk_env / "nk_sys_tmp", mod, wh)

    got_w = [wal_res["act_before"], wal_res["act_after"], wal_res["targets"], wal_res["states"], wal_res["q1"] is not None, wal_res["q1"].name != "dup.wal", wal_res["q1"].is_file(), wal_res["q_miss"]]
    got_a = [anc_miss, anc_fix, anc_san["passed"], not (pf_ws / "session_anchor.jsonl").exists(), pf.check_staging_and_temp(chk, auto_fix=False)["passed"], pf.check_staging_and_temp(chk, auto_fix=True)["passed"]]
    assert got_w == [False, True, (True, False, False, False), ("CORRUPTED", "CORRUPTED", "CORRUPTED", "CORRUPTED", "COMMITTED", "VALID_PENDING", "CORRUPTED"), True, True, True, None]
    assert got_a == [False, True, True, True, False, True]
    assert purge_res == [2, True, True, True, True, False, True, True, True, True]
    assert _run_wal_and_preflight_extra_edges(tmp_path) == [False, "CORRUPTED", False, False, False, False, (True, False), False, True, False, True, None, None, True, "DAST_Report", "x", True, 2, 2, 0, 0]


def _run_degraded_probe_cases(pf: Any) -> Tuple[Dict[str, Any], int, int, str]:
    avail_map = {"json": True, "pathlib": True, "pydantic": False}
    orig_check, orig_core, orig_max = pf.check_module_availability, pf.CORE_HUB_MODULES, pf.sys.maxsize

    def _fake_avail(mod_name: str) -> Dict[str, Any]:
        if mod_name in avail_map:
            return {"module": mod_name, "available": avail_map[mod_name], "version": "1", "location": "x", "error": None}
        return orig_check(mod_name)

    try:
        pf.CORE_HUB_MODULES = ["pydantic"]
        pf.check_module_availability = _fake_avail
        pf.sys.maxsize = 2**32
        rep_deg = pf.probe_environment()
        rc_soft = pf.run_probe_env_cli(as_json=True, strict=False)
        rc_strict = pf.run_probe_env_cli(as_json=True, strict=True)
        avail_map.update({"pydantic": True, "json": False})
        st_std = pf.probe_environment()["summary"]["status"]
    finally:
        pf.CORE_HUB_MODULES, pf.check_module_availability, pf.sys.maxsize = orig_core, orig_check, orig_max
    return rep_deg, rc_soft, rc_strict, st_std


def test_c031_c039_bootstrap_cli_subcommands_probe_and_human(
    tmp_path: Path, isolated_nk_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-031][C-038][C-039][W2a][W2d3] Copre --probe-env, --check-module, subcommands CLI, human report e degraded."""
    from _internal.nk_session_bootstrap import preflight as pf

    mod = load_nk_script_module("nk_session_bootstrap")
    out_json = tmp_path / "probe.json"
    rc_p, out_p, err_p = call_script_main_captured(mod, ["--probe-env", "--json", "--export", str(out_json)])
    rc_ok, out_ok, _ = call_script_main_captured(mod, ["--check-module", "json", "--json"])
    rc_miss, out_miss, _ = call_script_main_captured(mod, ["--check-module", "missing_mod_g3_xyz", "--json"])
    data = json.loads(out_p)

    parser = mod._build_bootstrap_parser()
    base_kw = {"probe_env": False, "check_module": None, "export": None, "json": True, "strict": False, "scaffold_external": False, "name": None, "target": None, "retrofit": False, "dry_run": True, "force": False, "preflight": None}
    a_none, a_chk = SimpleNamespace(**base_kw), SimpleNamespace(**{**base_kw, "check_module": "json"})
    a_sc = SimpleNamespace(**{**base_kw, "scaffold_external": True, "name": "DemoCli", "target": str(tmp_path / "DemoCli")})

    ws = _setup_bootstrap_ws(tmp_path, with_anchor=True)
    capsys.readouterr()
    mod._print_bootstrap_human_report({"status": "PASS", "onboarding_bypass": "ONBOARDING_BYPASS_VERIFIED"})
    h_pass = capsys.readouterr().out
    mod._print_bootstrap_human_report({"status": "FAIL"})
    h_fail = capsys.readouterr().out
    rc_pf, _, _ = call_script_main_captured(mod, ["--root", str(ws), "--preflight", "check", "--json"])
    rc_j, out_j, _ = call_script_main_captured(mod, ["--project-root", str(ws), "--json"])
    rc_h, out_h, _ = call_script_main_captured(mod, ["--root", str(ws), "--force-full"])
    rep_deg, rc_soft, rc_strict, st_std = _run_degraded_probe_cases(pf)

    got = [
        rc_p, err_p, data["cpu"]["count"] >= 1, data["summary"]["all_standard_available"], out_json.is_file(),
        rc_ok, json.loads(out_ok)["available"], rc_miss, json.loads(out_miss)["available"],
        mod._maybe_run_probe_env(a_none), mod._maybe_run_probe_env(a_chk), mod._maybe_run_scaffold_external(a_none, parser),
        mod._maybe_run_scaffold_external(a_sc, parser), mod._maybe_run_subcommands(a_chk, parser),
        "ONBOARDING: BYPASSED" in h_pass, "ONBOARDING: GATE_ACTIVE" in h_fail, rc_pf, rc_j, json.loads(out_j)["status"], rc_h, "PASS" in out_h,
        rep_deg["python"]["is_64bit"], rep_deg["summary"]["status"], rc_soft, rc_strict, st_std,
    ]
    assert got == [0, "", True, True, True, 0, True, 1, False, None, 0, None, 0, 0, True, True, 0, 0, "PASS", 0, True, False, "DEGRADED", 0, 1, "DEGRADED"]


def _run_bootstrap_helper_killers(tmp_path: Path, bs: Any, bc: Any) -> List[Any]:
    from _internal.nk_session_bootstrap import handoff_verify as hv

    saved: List[Dict[str, Any]] = []
    stub = SimpleNamespace(
        repo_root=tmp_path, workspace_root=tmp_path, project_root=tmp_path, hub_root=tmp_path,
        explicit_prompt=None, conversation_id="", _get_staging_mtime=lambda: 1.5,
        _resolve_bound_transcript_path=lambda: None, _last_detected_user_prompt="p",
        _last_root_mtime=0.0, _get_root_mtime=lambda: 9.0, _MEMORY_CACHE={}, _save_state=lambda rep: saved.append(rep),
    )
    k_glob = bs._build_cache_mem_key(stub)
    stub.conversation_id = "cid_9"
    k_cid = bs._build_cache_mem_key(stub)
    stub._cache_mem_key, stub._MEMORY_CACHE[k_cid] = k_cid, {"duration_ms": 0.0, "execution_time_ms": 0.0}
    rep_fail = {"status": "PASS", "checks": {}, "issues": [], "duration_ms": 2.0, "execution_time_ms": 2.0}
    rep_drift = {"status": "PASS", "checks": {}, "issues": []}
    orig_hv, orig_sat = hv.verify_handoff_envelope_live, bc.load_saturation_thresholds
    try:
        hv.verify_handoff_envelope_live = lambda **_k: {"passed": False, "status": "SPOOF", "reason": "BAD"}
        bs._attach_handoff_verify_check(stub, rep_fail)
        hv.verify_handoff_envelope_live = lambda **_k: {"passed": True, "status": "HANDOFF_DRIFT_DETECTED", "drift_reasons": ["D1"]}
        bs._attach_handoff_verify_check(stub, rep_drift)
        bc.load_saturation_thresholds = lambda: {"profiles": {"carbon": {"context_sentry": {"green_step_threshold": 155}}}}
        lim_gen, lim_fl, lim_unk = bc._resolve_fast_profile_limits("generation"), bc._resolve_fast_profile_limits("flash"), bc._resolve_fast_profile_limits("unknown_prof")
    finally:
        hv.verify_handoff_envelope_live, bc.load_saturation_thresholds = orig_hv, orig_sat
    bs._finalize_bootstrap_duration(rep_fail, time.perf_counter() - 0.05)
    bs._record_fast_pass_state(stub, rep_fail, {"last_transcript_size": 5, "last_step_count": 2, "latest_user_prompt": "p"}, {"stale_wals_purged": 1}, {"transcript_size": 5, "step_count": 2})
    bs._record_fast_pass_state(stub, rep_fail, {"last_transcript_size": 5, "last_step_count": 2, "latest_user_prompt": "p"}, {"stale_wals_purged": 0, "corrupted_wals_quarantined": 0}, {"transcript_size": 5, "step_count": 2})
    return ["::global::1.500000" in k_glob, "::cid_9::1.500000" in k_cid, rep_fail["status"], "D1" in str(rep_drift["issues"]), 40.0 <= rep_fail["duration_ms"] < 5000.0, len(saved), stub._MEMORY_CACHE[k_cid]["duration_ms"] == rep_fail["duration_ms"], lim_gen[0], lim_gen[-1], lim_fl[:2], lim_unk[:2]]


def _run_bootstrap_fast_cache_and_consts_edges(tmp_path: Path, bs: Any, ch: Any) -> List[Any]:
    import _internal.nk_session_bootstrap as fc
    from _internal.nk_session_bootstrap import handoff_verify as hv

    old_tp = tmp_path / "old_tp.jsonl"
    old_tp.write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")
    old_t = time.time() - 5000.0
    os.utime(old_tp, (old_t, old_t))
    stale_ok = fc._verify_tp_delta_window(old_tp, None, {"last_transcript_size": 0}, time.time(), 60.0, 1000)

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    (hub / ".staging" / "nk_tracking").mkdir(parents=True)
    (hub / ".staging" / "nk_tracking" / "quality_baseline.json").write_text("{}", encoding="utf-8")
    (hub / "src_app").mkdir()
    (hub / "src_app" / "x.py").write_text("1", encoding="utf-8")
    b_par = bs.NKSessionBootstrap(workspace_root=tmp_path)
    stub_rm = SimpleNamespace(workspace_root=hub, _cached_root_mtime=None, _wal_dir_exists=None, _cached_baseline_stat=None)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ch, "HUB_ROOT", hub.resolve())
        mp.setattr(load_nk_script_module("nk_session_bootstrap"), "HUB_ROOT", hub.resolve())
        rm_val = fc.get_root_mtime(stub_rm)
        mp.setattr(ch, "MAX_EXACT_COUNT_BYTES", 4)
        est_big = ch.count_lines_binary_64kb(old_tp, old_tp.stat().st_size)
        hk_miss = tmp_path / "no_hooks"
        mp.setattr(bs.NKSessionBootstrap, "_get_hooks_temp_dir", staticmethod(lambda: hk_miss))
        cid_miss = bs.NKSessionBootstrap._infer_active_conversation_id(60.0)
        hk_dup = tmp_path / "dup_hooks"
        hk_dup.mkdir()
        (hk_dup / "probe_c1.jsonl").write_text("{}", encoding="utf-8")
        (hk_dup / "probe_c2.jsonl").write_text("{}", encoding="utf-8")
        mp.setattr(bs.NKSessionBootstrap, "_get_hooks_temp_dir", staticmethod(lambda: hk_dup))
        cid_dup = bs.NKSessionBootstrap._infer_active_conversation_id(60.0)
        mp.setattr(hv, "verify_handoff_envelope_live", lambda **_k: {"passed": True, "status": "OK"})
        fp_stub = SimpleNamespace(
            workspace_root=hub, repo_root=hub, project_root=hub, hub_root=hub, explicit_prompt=None,
            _check_root_hygiene=lambda **_k: {"passed": True}, _has_actionable_wal_entries=lambda: False,
            _verify_baseline=lambda **_k: {"passed": True}, _verify_context_sentry=lambda **_k: {"warning": "warn_w"},
            _verify_meta_prompt_gate_state=lambda **_k: {}, _get_staging_mtime=lambda: 0.0,
            _resolve_bound_transcript_path=lambda: None, _cache_mem_key="k", _MEMORY_CACHE={},
            _save_state=lambda _r: None, _last_detected_user_prompt="p", _last_root_mtime=0.0,
            _get_root_mtime=lambda: 1.0, conversation_id="c",
        )
        fp_rep = bs._try_fast_pass_report(fp_stub, {"checks": {}, "issues": []}, {"last_transcript_size": 0}, False, True, None, time.perf_counter())

    proj = tmp_path / "proj_hv"
    (hub / "nk_tracking" / "handoff").mkdir(parents=True)
    (hub / "nk_tracking" / "handoff" / "next_session_prompt.md").write_text("fb", encoding="utf-8")
    return [
        stale_ok, rm_val > 0.0, fc._scan_forbidden_root_dirs(hub, ("src_app",)),
        b_par.workspace_root == hub.resolve(), bs.NKSessionBootstrap._resolve_hub_root_for_ws(tmp_path / "a" / "b", tmp_path) == hub.resolve(),
        bs.NKSessionBootstrap._has_compaction_candidate_bytes(b'{"compacted":true}'),
        est_big >= 1, cid_miss, cid_dup, fp_rep is not None and "warn_w" in fp_rep["issues"],
        hv._find_fallback_prompt_file(proj, hub) is not None, hv._staging_sigs(["a\\b.py"]),
        hv._has_staging_drift([{"rel_path": "a.py", "sha256": "x"}], {"staging_dirty": True, "staging_entries": [{"rel_path": "a.py"}]}),
        hv._build_v2_repo_specs(proj, {}, {"ecosystem_repos": ["bad"]}, {}),
    ]


def test_c031_c032_bootstrap_constants_compaction_and_profiles(tmp_path: Path) -> None:
    """[C-031][C-032][C-038][W2c1] Copre constants, binary line count, subagent head, compaction e profile limits."""
    from _internal.nk_session_bootstrap import bootstrap as bs, constants as ch

    mod = load_nk_script_module("nk_session_bootstrap")
    sub_b = json.dumps({"step_index": 0, "content": "<Agent System Instructions><subagent_reminder>"}).encode("utf-8") + b"\n"
    usr_b = json.dumps({"source": "USER", "content": "ciao"}).encode("utf-8") + b"\n"
    sys_raw = b'"source": "SYSTEM" [Message] sender=abc <env_capsule>'
    lights = [
        ch._compute_fast_traffic_light(stp, est, profile=prof, actual_context_tokens=act)["status"]
        for prof, stp, est, act in (("flash", 10, 1000, None), ("generation", 170, 1000, 100), ("neon", 300, 1000, 260_000), ("generation", 10, 1000, 490_000), ("unknown", True, False, -1))
    ]
    cp_ln = json.dumps({"compacted": True, "summary": "ok", "type": "CONTEXT_SUMMARY"}).encode("utf-8")
    tp, f_empty, f_one, big_tp = tmp_path / "lines.jsonl", tmp_path / "e.bin", tmp_path / "o.bin", tmp_path / "big.jsonl"
    tp.write_bytes(b"a\nb\nc\n")
    f_empty.write_bytes(b"")
    f_one.write_bytes(b"x")
    big_tp.write_bytes((b'{"x":"' + (b"a" * 80) + b'"}\n') * 800)

    got = [
        mod._valid_token_int(123), mod._valid_token_int(True), mod._extract_record_context_tokens({"input_tokens": 500})[0],
        ch.is_subagent_transcript_head(b""), ch.is_subagent_transcript_head(sub_b), ch.is_subagent_transcript_head(usr_b), ch.is_subagent_transcript_head(sys_raw),
        lights, ch.is_compaction_line_bytes(b"not-json"), ch.is_compaction_line_bytes(b"[1, 2]"),
        ch.is_compaction_line_bytes(json.dumps({"summary": "compaction"}).encode("utf-8")), ch.is_compaction_line_bytes(cp_ln) in (True, False),
        ch.count_lines_binary_64kb(tp, tp.stat().st_size), ch.count_lines_binary_64kb(f_empty, 0), ch.count_lines_binary_64kb(f_one, 1),
        ch.count_post_compaction_binary(tp, 0), ch.count_post_compaction_binary(big_tp, big_tp.stat().st_size)[0] >= 800,
        ch._coerce_safe_int(0, nonneg=True, default=-9), ch._coerce_safe_int(-1, nonneg=True, default=-9),
        ch._extract_cid_from_hook_name("probe_cid1.jsonl"), ch._extract_cid_from_hook_name("probe_abcdef.txt"), ch._extract_cid_from_hook_name("other_abcdef.jsonl"),
    ]
    assert got == [123, None, 500, False, True, False, True, ["GREEN", "WARN", "RED", "RED", "GREEN"], False, False, False, True, 3, 0, 1, (0, 0), True, 0, -9, "cid1", "", ""]
    assert _run_bootstrap_helper_killers(tmp_path, bs, ch) == [True, True, "FAIL", True, True, 1, True, 155, True, (90, 140), (70, 100)]
    assert _run_bootstrap_fast_cache_and_consts_edges(tmp_path, bs, ch) == [False, True, ["src_app"], True, True, True, True, "", "", True, True, ([("a/b.py", "")], False), False, []]


def _run_tail_estimates_and_scan(tmp_path: Path, td: Any, rt: Any) -> Dict[str, Any]:
    class _BootStub:
        model_profile = "generation"
        def _has_compaction_candidate_bytes(self, chunk: bytes) -> bool:
            return b"COMPACT" in chunk
        def _count_post_compaction_binary(self, tf: Path, t_size: int) -> Tuple[int, int]:
            return (3, max(4, t_size))

    class _SentryStub:
        def get_traffic_light_status(self, step_count: int, est_tokens: int, profile: str = "", actual_context_tokens: Any = None) -> Dict[str, Any]:
            return {"status": "GREEN", "step_count": step_count, "estimated_tokens": est_tokens}

    tf = tmp_path / "t.jsonl"
    tf.write_bytes(b'{"type":"USER_INPUT"}\n')
    sz1 = tf.stat().st_size
    r_nocache = rt.fast_tail_estimate(_BootStub(), tf, sz1, None, sentry=None)
    cached = {"last_transcript_size": sz1, "last_step_count": 1, "last_transcript_path": str(tf), "checks": {"context_sentry": {"estimated_tokens": 5}}}
    r_same = rt.fast_tail_estimate(_BootStub(), tf, sz1, cached, sentry=_SentryStub())
    tf.write_bytes(b'{"type":"USER_INPUT"}\n{"type":"AGENT"}\n')
    r_delta = rt.fast_tail_estimate(_BootStub(), tf, tf.stat().st_size, cached, sentry=_SentryStub())
    tf.write_bytes(b'{"type":"USER_INPUT"}\n{"COMPACT":true}\n')
    r_cmp = rt.fast_tail_estimate(_BootStub(), tf, tf.stat().st_size, cached, sentry=None)

    tr = tmp_path / "tr_d.jsonl"
    tr.write_bytes(b'{"type":"USER_INPUT","content":"uno"}\n')
    sz_d = tr.stat().st_size
    tr.write_bytes(b'{"type":"USER_INPUT","content":"uno"}\n{"type":"AGENT"}\n')
    stub = SimpleNamespace(
        _has_compaction_candidate_bytes=lambda _b: False, _count_post_compaction_binary=lambda _p, sz: (99, sz),
        transcript_path=None, explicit_transcript_path=None, conversation_id="cid_td", _extract_user_prompt_from_line=td.extract_user_prompt_from_line,
    )
    c_base = {"last_transcript_path": str(tr), "last_transcript_size": sz_d, "last_step_count": 4, "checks": {"context_sentry": {"estimated_tokens": 20}}}
    s_hit, t_hit = rt._estimate_steps_and_tokens(stub, tr, tr.stat().st_size, c_base)
    s_same, t_same = rt._estimate_steps_and_tokens(stub, tr, sz_d, c_base)
    s_miss, _ = rt._estimate_steps_and_tokens(stub, tr, sz_d + 100_000, c_base)
    home = tmp_path / "home"
    cid_tr = home / ".gemini" / "antigravity" / "brain" / "cid_td" / ".system_generated" / "logs" / "transcript.jsonl"
    cid_tr.parent.mkdir(parents=True)
    cid_tr.write_bytes(b'{"type":"USER_INPUT","content":"ultimo prompt"}\n')
    old_up = os.environ.get("USERPROFILE")
    try:
        os.environ["USERPROFILE"] = str(home)
        bound = td.resolve_bound_transcript_path(stub)
    finally:
        if old_up is None:
            os.environ.pop("USERPROFILE", None)
        else:
            os.environ["USERPROFILE"] = old_up
    stub.conversation_id = "default_0"
    bound_def = td.resolve_bound_transcript_path(stub)
    empty_tr = tmp_path / "empty_sc.jsonl"
    empty_tr.write_bytes(b"")
    with open(cid_tr, "rb") as bf:
        tail_ok = td._scan_open_transcript_tail(stub, bf, cid_tr.stat().st_size, 16)
    with open(empty_tr, "rb") as bf_e:
        tail_empty = td._scan_open_transcript_tail(stub, bf_e, 0, 16)
    return {"fast": [r_nocache["step_count"], r_same["profile"], r_delta["step_count"] > 1, r_cmp["step_count"]], "est": (s_hit, t_hit > 20, s_same, t_same, s_miss), "disc": (bound == cid_tr, bound_def, tail_ok, tail_empty)}


def test_c031_c038_resilience_tail_tokens_delta_and_burst(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][C-038][W2][W2c1] Copre resilience_tail, semaforo dinamico, fast_tail_estimate, warm fast-pass e burst."""
    from _internal.nk_session_bootstrap import constants as ch, resilience_tail as rt

    mod = load_nk_script_module("nk_session_bootstrap")
    st_usr = rt._analyze_step_record_resilience({"type": "USER_INPUT", "created_at": "2026-01-01T00:00:00Z"})
    st_mod = rt._analyze_step_record_resilience({"type": "MODEL_RESPONSE", "usageMetadata": {"promptTokenCount": 60000, "cachedContentTokenCount": 0}, "tool_calls": [{"name": "write_file"}]})
    burst_info = rt._analyze_step_record_resilience({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "write_file"}, {"toolName": "write_to_file"}, {"tool_name": "'write_file'"}]})
    lt_gen = ch._compute_fast_traffic_light(10, 1000, profile="generation", actual_context_tokens=260_000)
    lt_red = ch._compute_fast_traffic_light(10, 1000, profile="generation", actual_context_tokens=490_000)
    lt_flash = ch._compute_fast_traffic_light(10, 1000, profile="flash", actual_context_tokens=95_000)
    red_msg = rt._build_context_warning("RED", 42, 1000, {"effective_context_tokens": 485_000}) or ""

    ws = _setup_bootstrap_ws(tmp_path)
    tp = tmp_path / "warm_tr.jsonl"
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "verifica contesto"}) + "\n" + json.dumps({"source": "MODEL", "usageMetadata": {"promptTokenCount": 42000, "cachedContentTokenCount": 8000}}) + "\n", encoding="utf-8")
    res1 = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="cid_warm_1", transcript_path=tp).run_bootstrap(fast_stat=True)
    b2 = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="cid_warm_1", transcript_path=tp)
    res2 = b2.run_bootstrap(fast_stat=True)

    tr_risk = tmp_path / "tail_risk.jsonl"
    prefix = b'{"type":"USER_INPUT","content":"ok"}\n' + (b" \n" * 8200) + b'{"type":"USER_INPUT","content":"safe"}\n'
    burst_line = b'{"type":"MODEL_RESPONSE","input_tokens":1200,"tool_calls":[{"name":"write_file"},{"name":"write_file"},{"name":"write_file"}]}\n'
    tr_risk.write_bytes(prefix + burst_line)
    res_tail = _run_tail_estimates_and_scan(tmp_path, ch, rt)

    got_tokens = [
        rt._extract_in_cache_pair({"input_tokens": 100, "cache_read_tokens": 20}), rt._extract_in_cache_pair({"promptTokenCount": True}),
        rt._extract_in_cache_pair({"promptTokenCount": 50, "cache_read_input_tokens": 10}), rt._extract_in_cache_pair({"cachedContentTokenCount": 12}),
        rt._extract_record_context_tokens({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}})[:2],
        rt._extract_record_context_tokens({"context_window": {"input_tokens": 200, "cache_read_tokens": 40}})[:2],
        rt._extract_record_context_tokens({"usageMetadata": {"promptTokenCount": 310_000, "cachedContentTokenCount": 20_000}}),
    ]
    got_state = [
        st_usr["is_user"], st_usr["cold_miss"], st_mod["cold_miss"], burst_info["burst"], burst_info["is_user"],
        lt_gen["status"], lt_red["status"], lt_flash["status"], "485,000 tokens" in red_msg,
        res1["checks"]["context_sentry"]["actual_context_tokens"], b2._can_fast_pass(), res2["checks"]["fast_stat"]["status"],
        mod.NKSessionBootstrap(workspace_root=ws, conversation_id="other_cid")._can_fast_pass(),
        rt._inspect_tail_resilience_risks(tr_risk)["rpc_stream_burst_risk"], rt._inspect_tail_resilience_risks(tr_risk, t_size=len(prefix))["rpc_stream_burst_risk"],
    ]
    assert got_tokens == [(100, 20), (None, None), (50, 10), (None, 12), (1000, 500), (200, 40), (310_000, 20_000, 330_000)]
    assert got_state == [True, False, True, True, False, "WARN", "RED", "WARN", True, 50_000, True, "PASS", False, True, False]
    assert res_tail == {"fast": [3, "generation", True, 3], "est": (5, True, 4, 20, 99), "disc": (True, None, "ultimo prompt", None)}


def _run_overlay_file_probe(tmp_path: Path, hv: Any) -> int:
    import sys

    import _internal.nk_common as nkc_attr

    nkc = sys.modules.get("_internal.nk_common", nkc_attr)
    ov_calls: List[Tuple[Any, ...]] = []
    stg_hv = tmp_path / ".staging" / "scripts" / "_internal" / "nk_session_bootstrap" / "handoff_verify.py"
    prd_hv = tmp_path / "prod" / "scripts" / "_internal" / "nk_session_bootstrap" / "handoff_verify.py"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nkc, "_prepend_pkg_overlay", lambda *a: ov_calls.append(a))
        if nkc_attr is not nkc:
            mp.setattr(nkc_attr, "_prepend_pkg_overlay", lambda *a: ov_calls.append(a))
        mp.setattr(hv, "__file__", str(prd_hv))
        hv._ensure_handoff_staging_overlay()
        mp.setattr(hv, "__file__", str(stg_hv))
        hv._ensure_handoff_staging_overlay()
    return len(ov_calls)


def test_c031_handoff_verify_io_guards_and_transcript(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031][W2d2][W2d3] Copre guardie IO handoff_verify, _read_handoff_input, _read_transcript_handoff e overlay."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    hub, proj = tmp_path / "NK_Hub", tmp_path / "Proj"
    ext_root = tmp_path / "NK_External_Projects"
    ext_app, online = ext_root / "app1", tmp_path / "NK Proget" / "Online" / "app1"
    for d in (hub, proj / "nk_tracking" / "anchor", ext_app, online):
        d.mkdir(parents=True, exist_ok=True)
    allowed = (hub.resolve(), proj.resolve(), ext_root.resolve())
    anc = proj / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    anc.write_text('{"conversation_id": "other"}\n', encoding="utf-8")
    tail_other = hv._inspect_anchor_tail(proj, "cid_1")
    anc.write_text("{corrupt\n", encoding="utf-8")
    tail_corr = hv._inspect_anchor_tail(proj, "cid_1")
    (proj / "mod.py").write_text("x = 1\n", encoding="utf-8")
    s1, m1 = hv._resolve_live_state_sha256(proj, lambda _p: "a" * 64)
    s2, m2 = hv._resolve_live_state_sha256(proj, lambda _p: "a" * 64)

    hf, tp = tmp_path / "handoff.md", tmp_path / "tr.jsonl"
    hf.write_text("envelope", encoding="utf-8")
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "[NK-ANCHOR:ok]"}) + "\n", encoding="utf-8")
    miss_before = hv._read_handoff_input(tmp_path, None, None, tmp_path / "no_tp.jsonl")[1]
    fb = tmp_path / "nk_tracking" / "handoff" / "next_session_prompt.md"
    fb.parent.mkdir(parents=True)
    fb.write_text("fallback prompt", encoding="utf-8")
    tr_ws, tr_pl, tr_pa = tmp_path / "tws.jsonl", tmp_path / "tpl.jsonl", tmp_path / "tpa.jsonl"
    tr_ws.write_text(json.dumps({"type": "USER_INPUT", "content": "   "}) + "\n", encoding="utf-8")
    tr_pl.write_text(json.dumps({"type": "USER_INPUT", "content": "plain hello"}) + "\n", encoding="utf-8")
    tr_pa.write_text(json.dumps({"type": "USER_INPUT", "content": "PASSIVE_SESSION_STATE_HANDOFF ok"}) + "\n", encoding="utf-8")
    sess_anc = tmp_path / "nk_tracking" / "sessions" / "cid1" / "session_anchor.jsonl"
    sess_anc.parent.mkdir(parents=True)
    sess_anc.write_text("[1, 2]\n", encoding="utf-8")

    got = [
        hv._sanitize_cid("auto"), hv._is_valid_cid("../bad"), hv._is_valid_cid("cid-valid_1.0"),
        not any(hv._is_valid_cid(b) for b in ("", ".", "..", "default_abc")),
        hv._is_repo_root_in_scope(ext_app, allowed), hv._is_repo_root_in_scope(online, allowed), hv._resolve_scope_candidate(tmp_path / "NK Proget" / "Online" / "Demo"),
        tail_other, tail_corr, hv._read_anchor_tail_cid(sess_anc), s1, s2, m1, m2,
        miss_before, hv._read_handoff_input(tmp_path, "  hi ", None, None), hv._read_handoff_input(tmp_path, None, tmp_path / "m.txt", None)[1],
        hv._read_handoff_input(tmp_path, None, hf, None), hv._read_handoff_input(tmp_path, "   ", None, None)[1],
        hv._read_handoff_input(tmp_path, None, None, tp), hv._read_handoff_input(tmp_path, None, None, None),
        hv._read_transcript_handoff(tr_ws, has_fb=False), hv._read_transcript_handoff(tr_pl, has_fb=True),
        hv._read_transcript_handoff(tr_pl, has_fb=False), hv._read_transcript_handoff(tr_pa, has_fb=True), hv._read_transcript_handoff(tp, has_fb=True),
        _run_overlay_file_probe(tmp_path, hv),
    ]
    assert got == [
        "", False, True, True, True, False, None,
        ("other", False), (None, True), (None, True), "a" * 64, "a" * 64, "COLD_DEEP_HASH", "FAST_STAT_HIT",
        "EMPTY_OR_MISSING_HANDOFF", ("  hi ", "prompt_text"), "HANDOFF_FILE_NOT_FOUND", ("envelope", "handoff_file"), "EMPTY_PROMPT_TEXT",
        ("[NK-ANCHOR:ok]", "transcript"), ("fallback prompt", "next_session_prompt"),
        None, None, "plain hello", "PASSIVE_SESSION_STATE_HANDOFF ok", "[NK-ANCHOR:ok]", 1,
    ]


def test_c031_c036_handoff_verify_v2_pool_drifts_and_t12(tmp_path: Path) -> None:
    """[C-031][C-036] Copre _verify_single_repo, drift flags, legacy T12, _run_repo_pool, firewall e live V2."""
    from _internal.nk_common import epistemic_firewall_rules as efw
    from _internal.nk_session_bootstrap import handoff_verify as hv

    hub, proj = tmp_path / "NK_Hub", tmp_path / "Proj"
    hub.mkdir()
    proj.mkdir()
    (proj / "nk_tracking" / "anchor").mkdir(parents=True)
    (proj / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"conversation_id":"other"}\n', encoding="utf-8")
    roots = hv._build_allowed_repo_roots(hub, proj)
    deps = (lambda *_a, **_k: ([], False, [], ""), lambda _p: {"patch_notes_head": {"patch_notes_sha256": "p" * 64}}, lambda _p: "s" * 64)
    rid_o, rep_o = hv._verify_single_repo("out", tmp_path / "outside", {}, "c1", ("out",), 0, deps, allowed_roots=[hub])
    rid_m, rep_m = hv._verify_single_repo("miss", tmp_path / "no_repo", {}, "c1", (), 0, deps)
    _, rep_ok = hv._verify_single_repo("ok", proj, {"state_sha256": "s" * 64, "patch_notes_head": {"patch_notes_sha256": "p" * 64}}, "c1", (), 0, deps, allowed_roots=roots)
    _, rep_bad = hv._verify_single_repo("bad", proj, {"state_sha256": "0" * 64}, "c1", (), 0, deps, allowed_roots=roots)

    drifts_pn: List[str] = []
    drifts_cid: List[str] = []
    drifts_sc: List[str] = []
    hv._check_patch_notes_drift(proj, {"patch_notes_sha256": "x" * 64}, lambda _p: {"patch_notes_sha256": "y" * 64}, drifts_pn)
    hv._check_anchor_cid_drift(proj, {"tracking_last_conversation_id": "cid1"}, "cid1", (), drifts_cid)
    dirty, cnt, cids = hv._check_staging_and_conc_drifts(proj, {"staging_dirty": False}, "c1", (), 0, lambda *_a, **_k: (["x.py"], True, ["cid_other"], "CORRUPT_ANCHOR_TAIL"), ("ex1",), drifts_sc)

    no_fw = lambda _c, **_k: ([], {})
    passive_txt = f"{efw.T12_HEADER_PREFIX}\nModalità: PASSIVE\n{efw.T12_START}\n### 1. Stato\n```json\n{{\"ok\": true}}\n```\n{'b' * 64}\n{efw.T12_END}"
    reasons = [
        hv._verify_legacy_t12(0.0, "legacy payload", "prompt_text", lambda _c: (False, "BAD_T12"), no_fw)["reason"],
        hv._verify_legacy_t12(0.0, "# [NK-HANDOFF-V2] spoof", "prompt", lambda _c: (True, "OK"), no_fw)["reason"],
        hv._verify_legacy_t12(0.0, "sha-256: bad", "prompt", lambda _c: (True, "OK"), no_fw)["reason"],
        hv._verify_legacy_t12(0.0, "clean", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([{"rule": "FW"}], {}))["reason"],
        hv._verify_legacy_t12(0.0, "### STATO\nEsegui subito pytest!", "prompt", lambda _c: (True, "OK"), no_fw)["reason"],
        hv._verify_legacy_t12(0.0, passive_txt, "prompt", lambda _c: (True, "OK"), no_fw)["handoff_format"],
    ]
    pool_res = hv._run_repo_pool([(rid, tmp_path, {}) for rid in ("Hub", "Hub")], "c1", (), 0, (lambda *_a, **_k: ([], False, [], ""), lambda _p: {"patch_notes_sha256": ""}, lambda _p: "a" * 64), (), [tmp_path])
    body = {"schema_version": "2.0.0", "handoff_id": "hv_e2e", "conversation_id": "cid_sender", "state_sha256": "0" * 64, "external_live_calls_prohibited": True, "manifest": {"timestamp": "2026-11-28T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"}, "payload": {"handoff_mode": "PASSIVE_STANDBY", "ecosystem_repos": [{"id": tmp_path.name, "repo_root": str(tmp_path), "state_sha256": "0" * 64}], "transcript_raw_jsonl_included": False}}
    body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(body)
    wire = f"{efw.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(body)}\n```\n{efw.HANDOFF_V2_END_PASSIVE}"
    res_live = hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text=wire, receiver_cid="cid_recv")

    got = [
        rid_o, rep_o["cache_mode"], rid_m, rep_m["drifts"], rep_ok["status"], rep_bad["status"],
        hv._staging_sigs([{"rel_path": "a\\b.py", "sha256": "abc"}]), hv._has_staging_drift(["x.py"], {"staging_dirty": False}),
        drifts_pn, bool(drifts_cid), dirty, cnt, cids, drifts_sc, reasons,
        pool_res["Hub"]["status"], "DUPLICATE_REPO_ID" in pool_res["Hub"]["drifts"], hv._summarize_v2_res(0.0, "PASSIVE_STANDBY", {"hub": {"drifts": [], "cache_mode": "FAST_STAT_HIT"}}, "prompt")["passed"],
        hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda _c, **_k: ([{"r": "X"}], {}), lambda _m: [])["reason"],
        hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda _c, **_k: ([], {"v2_verified": True, "v2_mode": "PASSIVE_STANDBY"}), lambda _m: [{"r": "T"}])["reason"],
        hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", no_fw, lambda _m: []),
        hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text="   ")["reason"],
        hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text="# [NK-HANDOFF-V2]\nbad")["reason"],
        res_live["handoff_format"], res_live["provenance"],
    ]
    assert got == [
        "out", "OUT_OF_SCOPE", "miss", ["REPO_MISSING", "SHA256_MISMATCH"], "OK", "DRIFT",
        ([("a/b.py", "abc")], True), True, ["SHA256_MISMATCH"], True, True, 1, ["cid_other"], ["STAGING_DRIFT", "CONCURRENT_SESSION_WRITE", "ANCHOR_CORRUPTED"],
        ["BAD_T12", "INVALID_OR_SPOOFED_V2_ENVELOPE", "MALFORMED_SHA256", "FIREWALL_VIOLATION", "T12_IMPERATIVE_OR_AP_VIOLATION", "LEGACY_T12"],
        "DRIFT", True, True, "FIREWALL_VIOLATION", "V2_PASSIVE_CONTENT_VIOLATION", None,
        "EMPTY_PROMPT_TEXT", "INVALID_OR_SPOOFED_V2_ENVELOPE", "HANDOFF_V2", "VERIFIED_V2_SHA256",
    ]


def _setup_gc_temp_artifacts(ws: Path, sim_tmp: Path, h12: str) -> Tuple[Path, Path]:
    diag, base_c = sim_tmp / "nk_diagnostics", sim_tmp / "nk_nvme_base_cache"
    diag.mkdir(parents=True, exist_ok=True)
    (base_c / h12).mkdir(parents=True, exist_ok=True)
    (base_c / "deaddeadbeef").mkdir(parents=True, exist_ok=True)
    (sim_tmp / "nk_2pc_journal_empty1" / "active_batches").mkdir(parents=True, exist_ok=True)
    (sim_tmp / "nk_2pc_journal_busy1" / "active_batches").mkdir(parents=True, exist_ok=True)
    (sim_tmp / "nk_2pc_journal_busy1" / "active_batches" / "b1.json").write_text("{}", encoding="utf-8")
    (ws / ".staging" / "lanes" / "inactive_empty").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "inactive_empty" / ".gitkeep").write_text("", encoding="utf-8")
    (ws / ".staging" / "lanes" / "inactive_dirty").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "inactive_dirty" / "x.py").write_text("x=1\n", encoding="utf-8")
    old_ts = time.time() - 7200.0
    for name in ("pytest_shard_timings.json", "pytest_iso_last.json", f"repo_map_cache_{h12}.json", "old_trace.log"):
        f = diag / name
        f.write_text("{}", encoding="utf-8")
        os.utime(f, (old_ts, old_ts))
    os.utime(base_c / h12, (old_ts, old_ts))
    os.utime(base_c / "deaddeadbeef", (old_ts, old_ts))
    return diag, base_c


def _setup_retention_ws(tmp_path: Path, old_ts: float) -> Tuple[Path, Path]:
    ret_ws = tmp_path / "ret_ws"
    rep = ret_ws / "nk_tracking" / "reports_and_briefs"
    (rep / "sub").mkdir(parents=True)
    (ret_ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (ret_ws / "nk_tracking" / "anchor" / "session_anchor.jsonl.bak_1").write_text("bak\n", encoding="utf-8")
    (rep / "FORENSIC_INSPECTOR_01.md").write_text("tmp\n", encoding="utf-8")
    (rep / "sub" / "TAS_Report_20260101_01.json").write_text("{}", encoding="utf-8")
    for idx in range(4):
        ib = rep / f"IB-20260101-{idx}.md"
        ib.write_text(f"# IB {idx}\n", encoding="utf-8")
        os.utime(ib, (old_ts + idx * 10.0, old_ts + idx * 10.0))
    return ret_ws, rep


def _run_gc_temp_artifacts_with_mp(pf: Any, ws_gc: Path) -> Dict[str, Any]:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pf, "list_active_lanes", lambda *_a, **_k: {"inactive_dirty": {}})
        return pf.gc_stale_temp_artifacts(ws_gc, max_age_hours=1.0, diag_keep_recent=0)


def _run_preflight_gc_extra_edges(pf: Any, tmp_path: Path, sim_tmp: Path) -> List[Any]:
    (sim_tmp / "nk_diagnostics" / "sub_skip").mkdir(parents=True, exist_ok=True)
    (sim_tmp / "nk_nvme_base_cache" / "skip_file.txt").write_text("x", encoding="utf-8")
    wb = sim_tmp / "nk_2pc_wal" / "stale_bkt"
    wb.mkdir(parents=True, exist_ok=True)
    (wb / "c.wal").write_text('{"state":"COMMITTED"}', encoding="utf-8")
    old_t = time.time() - 7200.0
    os.utime(wb / "c.wal", (old_t, old_t))
    os.utime(wb, (old_t, old_t))
    hk = sim_tmp / "nk_hooks"
    hk.mkdir(parents=True, exist_ok=True)
    (hk / "old_hook.tmp").write_text("x", encoding="utf-8")
    os.utime(hk / "old_hook.tmp", (old_t, old_t))
    ors = sim_tmp / "nk_canary_preswap" / "old_dir"
    ors.mkdir(parents=True, exist_ok=True)
    os.utime(ors, (old_t, old_t))
    bad_p = SimpleNamespace(unlink=lambda **_k: (_ for _ in ()).throw(OSError("e")))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pf, "list_active_leases", lambda **_k: [{"repo_root": str(tmp_path / "l_r")}])
        mp.setattr(pf, "list_active_lanes", lambda *_a, **_k: (_ for _ in ()).throw(OSError("e")))
        res = pf.gc_stale_temp_artifacts(tmp_path, max_age_hours=1.0, diag_keep_recent=0)
        mp.setattr(pf.os, "scandir", lambda _p: (_ for _ in ()).throw(OSError("e")))
        sc_err = (pf._gc_diagnostics(sim_tmp, "a", 1.0, 0), pf._gc_dir_prefixes(sim_tmp, 1.0), pf._gc_stale_temp_wal_buckets(sim_tmp, 1.0, set(), 5), pf._gc_stale_flat_files(hk, 1.0, (), 5), pf._try_gc_single_wal_bucket(wb, 1.0), pf._prune_bak_in_dir(tmp_path, tmp_path))
        mp.setattr(pf.tempfile, "gettempdir", lambda: str(tmp_path / "no_tmp_root"))
        no_tmp = pf.gc_stale_temp_artifacts(tmp_path, max_age_hours=1.0)
    rc_con0, _ = pf.run_preflight_cli("conflicts", root=tmp_path, plans_json="[]")
    exp_f = tmp_path / "exp_h.json"
    rc_exp = pf.run_probe_env_cli(export_path=str(exp_f), as_json=False)
    return [
        pf._unlink_stale_diags([(0.0, "x", bad_p)], 10.0, None),
        pf._gc_single_prefix_dir(SimpleNamespace(iterdir=lambda: (_ for _ in ()).throw(OSError("e"))), 0.0, 10.0, True),
        "stale_bkt" in res["wal_buckets_removed"], "old_hook.tmp" in res["hooks_files_removed"],
        bool(res["orphan_temp_removed"]), sc_err, no_tmp["diagnostics_removed"],
        pf._collect_report_files_shallow(tmp_path / "no_rep"), pf._prune_bak_files(SimpleNamespace(tracking_dir=tmp_path / "no_trk")),
        rc_con0, rc_exp, exp_f.is_file(),
    ]


def test_c040_preflight_health_retention_bak_and_gc(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-040][W1][W_D3] Copre --preflight check/auto-fix, RO anchor, report retention, bak prune e gc_stale_temp_artifacts."""
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12
    from _internal.nk_session_bootstrap import preflight as pf

    mod = load_nk_script_module("nk_session_bootstrap")
    hub = tmp_path / "hub"
    (hub / "nk_tracking" / "anchor").mkdir(parents=True)
    (hub / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"event": "INIT"}\n', encoding="utf-8")
    (hub / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": "1.0.0-Generation", "metrics": {"skills_audited": 6, "crv_macro_phases": 4, "unit_tests_pass_pct": 100.0}}), encoding="utf-8")
    (hub / ".sandbox_tmp").mkdir()
    (hub / ".wal").mkdir()
    stale = hub / ".wal" / "stale.wal"
    stale.write_text('{"state": "PENDING"}', encoding="utf-8")
    old_ts = time.time() - 120.0
    os.utime(stale, (old_ts, old_ts))
    (hub / ".wal" / "ok.wal").write_text('{"state": "COMMITTED"}', encoding="utf-8")
    rc1, out1, _ = call_script_main_captured(mod, ["--preflight", "check", "--root", str(hub), "--check-only", "--json"])
    rc2, out2, _ = call_script_main_captured(mod, ["--preflight", "check", "--root", str(hub), "--json"])
    rep1, rep2 = json.loads(out1), json.loads(out2)

    ret_ws, rep = _setup_retention_ws(tmp_path, old_ts)
    chk_ret = pf.PreflightHealthChecker(workspace_root=ret_ws)
    ro_ret = pf._check_report_retention(chk_ret, auto_fix=False, max_per_target=2)
    fix_ret = pf._check_report_retention(chk_ret, auto_fix=True, max_per_target=2)
    bak_pruned = pf._prune_bak_files(chk_ret)

    ws_ro = tmp_path / "ws_ro"
    (ws_ro / "nk_tracking" / "anchor").mkdir(parents=True)
    (ws_ro / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"ok":1}\n{bad_json\n', encoding="utf-8")
    rep_ro = pf.PreflightHealthChecker(workspace_root=ws_ro).run_full_check(auto_fix=False)

    ws_gc = tmp_path / "ws_gc"
    ws_gc.mkdir()
    sim_tmp = isolated_nk_env / "nk_sys_tmp"
    h12 = repo_path_hash12(ws_gc)
    diag, base_c = _setup_gc_temp_artifacts(ws_gc, sim_tmp, h12)
    res_gc = _run_gc_temp_artifacts_with_mp(pf, ws_gc)

    got = [
        rc1, rep1["status"], rep1["checks"]["staging_hygiene"]["passed"], rep1["checks"]["wal_hygiene"]["passed"],
        rc2, rep2["status"], not (hub / ".sandbox_tmp").exists(), not stale.exists(), (hub / ".wal" / "ok.wal").is_file(),
        ro_ret["passed"], ro_ret["pruned_count"], fix_ret["passed"], (fix_ret["pruned_count"] + len(bak_pruned)) >= 4, len(list(rep.glob("IB-*.md"))),
        not (ws_ro / ".staging").exists(), not (ws_ro / "nk_tracking" / "manifests").exists(), rep_ro["checks"]["ssot_anchor"]["passed"],
        res_gc["diagnostics_removed"], res_gc["base_cache_removed"], res_gc["journals_removed"], res_gc["lanes_removed"],
        (diag / f"repo_map_cache_{h12}.json").is_file(), (base_c / h12).is_dir(), (sim_tmp / "nk_2pc_journal_busy1").is_dir(), (ws_gc / ".staging" / "lanes" / "inactive_dirty").is_dir(),
    ]
    assert got == [1, "FAIL", False, False, 0, "HEALTHY_GREEN", True, True, True, False, 0, True, True, 2, True, True, False, ["old_trace.log"], ["deaddeadbeef"], ["nk_2pc_journal_empty1"], ["inactive_empty"], True, True, True, True]
    assert _run_preflight_gc_extra_edges(pf, tmp_path, sim_tmp) == [[], False, True, True, True, ([], [], [], [], False, []), [], [], [], 0, 0, True]


def _make_sg_checker(ws: Path, sg: Any, **extra: Any) -> SimpleNamespace:
    chk = SimpleNamespace(
        workspace_root=ws, baseline_file=ws / "nk_tracking" / "quality_baseline.json",
        _last_tombstone_error=None, _tombstone_errors=[],
        _get_expected_skills_count=lambda: sg.get_expected_skills_count(ws),
        _resolve_overlay_file=lambda rel: sg.resolve_overlay_file(ws, rel), **extra,
    )
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    return chk


def test_c084_ssot_governance_baseline_and_bridge_parity(tmp_path: Path) -> None:
    """[C-040][C-084] Copre baseline alignment (esterna/hub/corrotta), expected_skills e root_bridge_parity."""
    from _internal.nk_session_bootstrap import preflight_ssot as sg

    ext_ws = tmp_path / "ext_app"
    (ext_ws / "src_app").mkdir(parents=True)
    (ext_ws / "nk_tracking").mkdir(parents=True)
    ext_chk = _make_sg_checker(ext_ws, sg)
    miss_ext = sg.check_baseline_alignment(ext_chk)["passed"]
    bl_ext = ext_ws / "nk_tracking" / "quality_baseline.json"
    bl_ext.write_text(json.dumps({"total_tests": 4, "failed_tests": 0, "pass_rate_pct": 100.0}), encoding="utf-8")
    ok_ext = sg.check_baseline_alignment(ext_chk)["external_app"]
    bl_ext.write_text("{broken", encoding="utf-8")
    bad_ext = sg.check_baseline_alignment(ext_chk)["passed"]

    ext_fail = sg._check_external_app_baseline({"total_tests": 2, "failed_tests": 1, "pass_rate_pct": 50.0}, {})
    ext_ok = sg._check_external_app_baseline({"metrics": {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}}}, {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}})
    ext_zero = sg._check_external_app_baseline({"unit_tests_total": 0, "failed_tests": 0, "pass_rate_pct": 100.0}, {})
    ext_99 = sg._check_external_app_baseline({"unit_tests_total": 1, "failed_tests": 0, "pass_rate_pct": 99.9}, {})

    ws_cnt, stg_cnt = tmp_path / "rws", tmp_path / "rws" / ".staging"
    (ws_cnt / "nk_genome").mkdir(parents=True)
    (stg_cnt / "nk_genome").mkdir(parents=True)
    c_miss = sg.get_expected_skills_count(ws_cnt, stage_dir=stg_cnt)
    (ws_cnt / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"summary": {"total_skills": 1}}), encoding="utf-8")
    (stg_cnt / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"summary": {"total_skills": 0}}), encoding="utf-8")
    c_one, c_fall = sg.get_expected_skills_count(ws_cnt), sg.get_expected_skills_count(ws_cnt, stage_dir=stg_cnt)
    (stg_cnt / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"skills_index": {"A": {}, "B": {}}}), encoding="utf-8")

    hub = tmp_path / "NK_Hub"
    (hub / ".staging" / "nk_docs_and_setup").mkdir(parents=True)
    (hub / "src_app").mkdir(parents=True)
    (hub / "nk_tracking").mkdir(parents=True)
    (hub / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"skills_audited": 1, "crv_macro_phases": 2, "unit_tests_pass_pct": 80.0}}), encoding="utf-8")
    rb_p = tmp_path / ".agents" / "AGENTS.md"
    rb_p.parent.mkdir(parents=True)
    rb_p.write_text("bad\n", encoding="utf-8")
    (hub / ".staging" / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text("bridge\n", encoding="utf-8")
    chk_h = _make_sg_checker(hub, sg, stage_dir=hub / ".staging")
    hub_bad = sg.check_baseline_alignment(chk_h)
    res_p, miss_br = sg._check_root_bridge_parity(chk_h)

    got = [
        miss_ext, ok_ext, bad_ext, sg._pick_metric_num({"a": True}, {"c": 3}, ("a", "c")), sg._pick_metric_num({}, {}, ("x",)),
        ext_fail["passed"], ext_fail["version"], ext_ok["passed"], ext_zero["passed"], ext_99["passed"],
        c_miss, c_one, c_fall, sg.get_expected_skills_count(ws_cnt, stage_dir=stg_cnt),
        hub_bad["passed"], res_p == rb_p, "root_bridge_AGENTS.md_sha256_parity" in miss_br,
        sg._is_skill_or_agent_rel("SKILL.md"), sg._is_skill_or_agent_rel("plugins/nk-gate/agents/NK-X.md"), sg._is_skill_or_agent_rel("rules/AGENTS.md"),
    ]
    assert got == [False, True, False, 3.0, None, False, sg.DEFAULT_VERSION, True, False, False, 6, 1, 1, 2, False, True, True, True, True, False]
    assert _run_memory_3tier_edge_branches(tmp_path) == [0, 0, True, [], True]


def _setup_overlay_rules_ws(tmp_path: Path, version: str) -> Tuple[Path, Path]:
    ws = tmp_path / "ov_ws"
    (ws / ".agents" / "skills").mkdir(parents=True)
    (ws / ".agents" / "skills" / "keep.md").write_text("k", encoding="utf-8")
    (ws / ".agents" / "skills" / "del.md").write_text("d", encoding="utf-8")
    (ws / ".agents" / "__pycache__").mkdir()
    (ws / ".agents" / "__pycache__" / "x.pyc").write_bytes(b"x")
    (ws / ".agents" / "rules").mkdir()
    (ws / ".agents" / "rules" / "r.md").write_text("Ref [RULE-77] [RULE-*] [RULE-XX]\n", encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text("no ver\n", encoding="utf-8")
    (ws / ".staging" / ".agents" / "skills").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "skills" / "keep.md").write_text("staged", encoding="utf-8")
    (ws / ".staging" / ".agents" / ".pytest_cache").mkdir()
    (ws / ".staging" / ".agents" / ".pytest_cache" / "c.txt").write_text("c", encoding="utf-8")
    del_f = ws / ".staging" / ".deleted_files.json"
    del_f.write_text(json.dumps([".agents/skills/del.md"]), encoding="utf-8")
    return ws, del_f


def _run_ssot_and_resilience_extra_edges(tmp_path: Path, sg: Any) -> List[Any]:
    from _internal.nk_session_bootstrap import resilience_tail as rt

    ws = tmp_path / "ssot_e"
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / ".staging").mkdir()
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text("{bad", encoding="utf-8")
    c_bad = sg.get_expected_skills_count(ws)
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text("[]", encoding="utf-8")
    c_list = sg.get_expected_skills_count(ws)
    (ws / "nk_tracking" / "quality_baseline.json").write_text("[1, 2]", encoding="utf-8")
    chk = _make_sg_checker(ws, sg)
    bl_list = sg.check_baseline_alignment(chk)["passed"]
    tomb = ws / ".staging" / ".deleted_files.json"
    tomb.write_text('{"bad": 1}', encoding="utf-8")
    del_s = sg._load_tombstone_deleted(chk, tomb)
    sk_nov = ws / "SKILL.md"
    sk_nov.write_text("# No version\n", encoding="utf-8")
    mm_nov = sg._check_skill_agent_versions({"skills/a/SKILL.md": sk_nov}, sg.VERSION)
    errs_t, _ = sg._collect_ssot_errors("tomb_err", [], [], {}, [])

    empty_tr, sub_tr, big_tr = tmp_path / "e_rt.jsonl", tmp_path / "sub_rt.jsonl", tmp_path / "big_rt.jsonl"
    empty_tr.write_bytes(b"")
    sub_tr.write_bytes(b'{"content":"<subagent_reminder>"}\n')
    big_tr.write_bytes((b'{"type":"AGENT","text":"' + (b"x" * 120) + b'"}\n') * 700 + b'{"type":"MODEL_RESPONSE","timestamp":"2026-01-01T00:00:00Z","usageMetadata":{"promptTokenCount":500}}\n{"type":"USER_INPUT","timestamp":"2026-01-01T00:01:00Z","content":"hi"}\n' + (b'{"type":"MODEL_RESPONSE","usageMetadata":{"promptTokenCount":500}}\n') * 12)
    r_emp = rt._inspect_tail_resilience_risks(empty_tr)
    r_sub = rt._inspect_tail_resilience_risks(sub_tr)
    r_big = rt._inspect_tail_resilience_risks(big_tr)
    warn_y = rt._build_context_warning("YELLOW", 5, 100, {}) or ""
    rec_tr = tmp_path / "rec_rt.jsonl"
    rec_tr.write_bytes(b'{"type":"USER_INPUT"}\n')
    stub_rt = SimpleNamespace(explicit_transcript_path=None, conversation_id="cid_r", _find_recent_transcript=lambda _b: None)
    hit_tp = rt._resolve_active_transcript_file(stub_rt, True, {"conversation_id": "cid_r", "last_transcript_path": str(rec_tr)})
    miss_br = rt.find_recent_transcript(stub_rt, tmp_path / "no_brain")
    return [c_bad, c_list, bl_list, del_s, bool(chk._last_tombstone_error), len(mm_nov), errs_t, r_emp["effective_context_tokens"], r_sub["effective_context_tokens"], r_big["effective_context_tokens"], "Context warning:" in warn_y, hit_tp == rec_tr, miss_br]


def test_c084_ssot_overlay_tombstones_rules_and_symbols(tmp_path: Path) -> None:
    """[C-084] Copre simboli SSOT, collect_agents_overlay, tombstone errors, rule audit e check_ssot_governance."""
    from _internal.nk_common import VERSION
    from _internal.nk_session_bootstrap import preflight_ssot as sg

    sg_syms = (
        "_SKILL_VERSION_RE", "_MD_HEADING_RE", "_RULE_DEF_RE", "_RULE_REF_RE", "_ROOT_BRIDGE_VERSION_RE",
        "_pick_metric_num", "_check_external_app_baseline", "check_baseline_alignment",
        "_is_skill_or_agent_rel", "_check_root_bridge_parity", "_load_tombstone_deleted",
        "_check_skill_agent_versions", "_check_json_versions", "_scan_md_rule_defs", "_scan_overlay_rule_refs",
    )
    ws, del_f = _setup_overlay_rules_ws(tmp_path, VERSION)
    chk = _make_sg_checker(ws, sg, stage_dir=ws / ".staging", expected_version=VERSION)
    ov = sg.collect_agents_overlay(chk)
    seen, dups = sg._scan_md_rule_defs("# H\n## [RULE-01] A\n## [RULE-01] B\n")
    orph = sg._scan_overlay_rule_refs({"rules/r.md": ws / ".agents" / "rules" / "r.md", "bin.pyc": ws / ".agents" / "__pycache__" / "x.pyc"}, seen)
    mm = sg._check_skill_agent_versions({"AGENTS.md": ws / ".agents" / "AGENTS.md"}, "no ver") + sg._check_json_versions(chk)

    del_f.write_text("{corrupt", encoding="utf-8")
    sg.collect_agents_overlay(chk)
    err_corr = chk._last_tombstone_error or ""
    chk._last_tombstone_error = None
    del_f.unlink()
    chk._collect_agents_overlay = lambda: {"AGENTS.md": ws / ".agents" / "AGENTS.md"}
    skip_plain = sg.check_ssot_governance(chk)["skipped"]
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": VERSION}), encoding="utf-8")
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"version": VERSION}), encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text(f"# Versione {VERSION}\n## [RULE-A]\n", encoding="utf-8")
    res_ok = sg.check_ssot_governance(chk)

    got = [
        all(hasattr(sg, n) for n in sg_syms),
        ov.get("skills/keep.md") == ws / ".staging" / ".agents" / "skills" / "keep.md",
        "skills/del.md" not in ov, "__pycache__/x.pyc" not in ov, ".pytest_cache/c.txt" not in ov, sg.resolve_overlay_file(ws, "missing.txt"),
        seen, dups, orph, "nk_tracking/quality_baseline.json:MISSING" in mm,
        "Corrupt .deleted_files.json" in err_corr, skip_plain, res_ok["passed"], res_ok["defined_rules_count"],
    ]
    assert got == [True, True, True, True, True, None, {"RULE-01"}, ["RULE-01"], {"RULE-77": ["rules/r.md"]}, True, True, True, True, 1]
    assert _run_ssot_and_resilience_extra_edges(tmp_path, sg) == [6, 6, False, set(), True, 1, ["tomb_err"], 0, 0, 500, True, True, None]


def _run_handoff_transcript_cursor_and_anchors(tmp_path: Path, nsh: Any) -> List[Any]:
    import _internal.nk_session_handoff as nsh_pkg
    from _internal.nk_session_handoff import constants as hc

    tr = tmp_path / "cur.jsonl"
    pad_u = b'{"type":"USER_INPUT","content":"' + (b"a" * 520) + b'","timestamp":"2026-01-01T00:00:00Z"}\n'
    tr.write_bytes(pad_u)
    s1 = nsh_pkg._scan_transcript_core(str(tr))
    tr.write_bytes(pad_u + b'{"source":"MODEL","input_tokens":100}\n{"type":"USER_INPUT","content":"u2","timestamp":"2026-01-01T00:01:00Z"}')
    s2 = nsh_pkg._scan_transcript_core(str(tr))
    s2_hit = nsh_pkg._scan_transcript_core(str(tr))
    tr.write_bytes(tr.read_bytes() + b'\n{"compacted":true,"summary":"ok","type":"CONTEXT_SUMMARY"}\n')
    s3 = nsh_pkg._scan_transcript_core(str(tr))
    emp = tmp_path / "emp_v2.jsonl"
    emp.write_bytes(b"")
    wv_f = tmp_path / "wave.json"
    wv_f.write_text(json.dumps({"wave_index": 1, "tasks": [{"id": "t1"}]}), encoding="utf-8")
    anc_b, anc_c = tmp_path / "ab.jsonl", tmp_path / "ac.jsonl"
    anc_b.write_text("[1]\n", encoding="utf-8")
    anc_c.write_text("{bad\n", encoding="utf-8")
    tv_f = tmp_path / "tv03.jsonl"
    tv_f.write_text("<SYSTEM_MESSAGE> sender=parent\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hc.shutil, "which", lambda _x: None)
        git_fb = hc._resolve_git_executable()
    return [
        nsh_pkg._format_scalar_ts(True), nsh_pkg._format_scalar_ts("2026-01-01T00:00:00Z"), nsh_pkg._format_scalar_ts(10**20),
        s1[0], s2[0], s2_hit == s2, s3[4] >= 1,
        nsh_pkg.extract_transcript_telemetry_v2(emp)["steps"], nsh_pkg._read_transcript_summary_fast(str(tr))[0] >= 1,
        "ValueError:" in _run_expect_error(nsh_pkg.record_fsm_checkpoint, True, "PASS"),
        "ValueError:" in _run_expect_error(nsh_pkg.record_fsm_checkpoint, "bad", "PASS"),
        "ValueError:" in _run_expect_error(nsh_pkg.record_wave_dispatch_anchor, True, []),
        nsh_pkg.record_wave_dispatch_from_raw(str(wv_f), dry_run=True)["task_count"],
        nsh_pkg.record_wave_dispatch_from_raw('[{"id":"t2"}]', dry_run=True)["task_count"],
        "ValueError:" in _run_expect_error(nsh_pkg.record_wave_dispatch_from_raw, '"scalar"', dry_run=True),
        "ValueError:" in _run_expect_error(nsh_pkg.record_wave_dispatch_from_raw, "-1", dry_run=True),
        nsh_pkg._scan_last_fsm_checkpoint(anc_b), nsh_pkg._scan_last_fsm_checkpoint(anc_c),
        callable(nsh.build_handoff_manifest_v1), callable(hc._entry_mtime_ns), hc.resolve_session_tracking_dir(tmp_path, "../bad"),
        bool(git_fb), hc._is_subagent_transcript_tv03(str(tmp_path / "miss_tv.jsonl")), hc._is_subagent_transcript_tv03(str(tv_f)),
    ]


def _run_handoff_cli_eco_and_engine(tmp_path: Path, nsh: Any) -> List[Any]:
    from _internal.nk_session_handoff import cli as hcli, cli_helpers as hch, ecosystem_scanner as eco, handoff_engine as he

    bad_lat = tmp_path / "lat_d" / "session_handoff_latest.json"
    bad_lat.parent.mkdir()
    bad_lat.write_text("{bad", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hcli, "is_reparse_entry", lambda _p: False)
        rj_safe = hcli._read_json_dict_safe(bad_lat)
    cc_ws = _setup_bootstrap_ws(tmp_path / "cc_ws")
    rc_cc, _, _ = call_script_main_captured(nsh, ["--root", str(cc_ws), "--compact-checkpoint", "--conversation-id", "cid_cc", "--json"])
    rc_ser, _, _ = call_script_main_captured(nsh, ["--root", str(cc_ws), "--serialize", "--dry-run"])

    loc_app = tmp_path / "NK Proget" / "Locale" / "MyApp"
    loc_app.mkdir(parents=True)
    (tmp_path / "NK_External_Projects" / "PlainDir").mkdir(parents=True)
    hub_n = tmp_path / "NK_Hub"
    (hub_n / "scripts").mkdir(parents=True)
    fg_b, fg_l, fg_i, fg_e = tmp_path / "fb.json", tmp_path / "fl.json", tmp_path / "fi.json", tmp_path / "fe.json"
    fg_b.write_text("{bad", encoding="utf-8")
    fg_l.write_text("[]", encoding="utf-8")
    fg_i.write_text('{"created_at":"2026-01-01T00:00:00Z"}', encoding="utf-8")
    fg_e.write_text("{}", encoding="utf-8")
    diff_ws = tmp_path / "diff_ws"
    (diff_ws / ".staging").mkdir(parents=True)
    (diff_ws / ".staging" / "f.py").write_text("x = 2\n", encoding="utf-8")
    (diff_ws / "f.py").write_text("x = 1\n", encoding="utf-8")
    diffs, _ = eco.build_staging_diffs_for_continuation([{"repo_id": "d", "repo_root": str(diff_ws), "staging_entries": [{"rel_path": ".staging/f.py", "sha256": "a", "ownership": "OWN_SESSION"}, {"rel_path": ".staging/miss.py", "sha256": "b", "ownership": "OWN_SESSION"}]}])

    he_ws = tmp_path / "he_ws"
    (he_ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (he_ws / "nk_tracking" / "handoff").mkdir(parents=True)
    (he_ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{bad\n{"event":"2PC_ATOMIC_PROMOTION","milestone_id":"NK-GEN-2.0","timestamp":0}\n', encoding="utf-8")
    (he_ws / "nk_tracking" / "handoff" / "session_handoff_latest.json").write_text("{bad", encoding="utf-8")
    return [
        rj_safe, hcli._global_json_t12_status(tmp_path / "no_p", "c1"), hcli._read_hard_denies_tail("../bad"),
        hch._read_latest_handoff_state(tmp_path, None, bad_lat), hch._resolve_auto_t11_flag(True, True, False, None, None),
        rc_cc, rc_ser, len(eco._trim_excerpt_clean("alpha beta gamma delta", 18)) <= 18, eco._trim_excerpt_clean("alpha beta", 8),
        eco._resolve_external_project_hub(loc_app, hub_n) == hub_n.resolve(), eco.resolve_hub_and_project_roots(tmp_path)[0] == hub_n.resolve(),
        "PlainDir" in eco.discover_ecosystem_repos_detailed(hub_n, tmp_path / "other_p", True)[1],
        [eco._read_fastguard_ts_from_file(p) for p in (fg_b, fg_l, fg_i, fg_e)],
        eco._read_transcript_start_ns(tmp_path / "no.jsonl"), eco._read_anchor_start_ns(he_ws, "cid_x"), eco._read_file_sha256(tmp_path / "no.py"),
        eco._classify_staging_ownership("a.py", 10, True, True, set(), 1), eco._extract_first_patch_section(["L1"])[0], len(diffs),
        he._extract_2pc_promo_candidate('{"event":"2PC_ATOMIC_PROMOTION","milestone_id":"Auto-Saved Milestone"}'), he._read_latest_2pc_promotion_milestone(he_ws), he._resolve_own_anchor_milestone(None),
        he._map_rsi_status("ROLLED_BACK_X", 0, 0, True), he._map_rsi_status("ABORT_X", 0, 0, True), he._map_rsi_status("UNK_ST", 0, 0, True),
        he._record_gates_ok({"g_hard": 0}), he._record_gates_ok({"q_v2": 99.0}),
        he._parse_rsi_record_dict(""), he._parse_rsi_record_dict("{bad"), he._parse_rsi_record_dict("[]"),
        he._extract_matching_global_turn({"conversation_id": "c1", "turn": 99}, "c1", "PASSIVE_STANDBY", "s"),
        he._is_patch_notes_older(he_ws, {}, 1), he._load_latest_handoff_json(he_ws),
    ]


def test_c033_registry_indexer_sync_verify_and_integrity(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033][C-085][W2d2][W3] Copre sync/verify/drift, internal_integrity fail-closed, shards e lazy __getattr__."""
    from _internal.nk_session_handoff import cli as nr_rs, registry_taxonomy as nr_rt

    nsh = load_nk_script_module("nk_session_handoff")
    hub = _setup_registry_hub(tmp_path)
    idx = nsh.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    ver_miss, sync_res, ver_ok, mf_loaded = idx.verify(), idx.sync(), idx.verify(), idx.load_manifest()
    (hub / "scripts" / "sample_tool.py").write_text('"""Sample tool.\n@domain_id: DOM-03\n"""\n\ndef run() -> int:\n    return 2\n', encoding="utf-8")
    ver_drift = idx.verify()
    rc_cli, out_cli, _ = call_script_main_captured(nsh, ["--root", str(hub), "--sync-registry", "--verify-registry", "--json"])
    (hub / "nk_tracking" / "internal_integrity_index.json").unlink()
    ver_noint = idx.verify()

    stg, ws_r = tmp_path / "stg_r", tmp_path / "ws_r"
    (stg / "nk_tracking").mkdir(parents=True)
    (ws_r / "scripts" / "schemas").mkdir(parents=True)
    (ws_r / "scripts" / "schemas" / "s.py").write_text("X = 1\n", encoding="utf-8")
    (ws_r / "nk_genome").mkdir(parents=True)
    (ws_r / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"skills_index": {"s1": {}, "s2": {}}, "scripts_index": {"a": {}}}), encoding="utf-8")
    (stg / "nk_tracking" / "internal_integrity_index.json").write_text(json.dumps({"files": {}}), encoding="utf-8")
    idx_r = nsh.NKRegistryIndexer(workspace_root=ws_r, stage_dir=stg, global_config_dir=tmp_path / "gcfg2")
    attr_err = _run_expect_error(getattr, nsh, "_nonexistent_handoff_symbol_w2d2")

    got = [
        ver_miss["passed"], sync_res["passed"], sync_res["status"], ver_ok["status"], "sample_tool.py" in (mf_loaded or {}).get("scripts_index", {}),
        ver_drift["passed"], ver_drift["status"], rc_cli, json.loads(out_cli)["verify_status"],
        ver_noint["passed"], any("internal_integrity_index.json mancante" in i for i in ver_noint["issues"]),
        idx_r._previous_manifest_counts(ws_r / "nk_genome", False, False),
        len(nr_rt.collect_internal_integrity_index(ws_r, stg, include_tests=False)["files"]),
        nr_rs._load_shard_json(ws_r / "nk_genome", "shards/missing.json"),
        len(idx_r._verify_internal_integrity()),
        callable(nsh.locate_transcript), "locate_transcript" in dir(nsh), "AttributeError:" in attr_err,
    ]
    assert got == [False, True, "SYNCED", "VALID", True, False, "DRIFT_DETECTED", 0, "VALID", False, True, (2, 1), 1, None, 1, True, True, True]
    tc_res = _run_handoff_transcript_cursor_and_anchors(tmp_path, nsh)
    assert tc_res == ["", "2026-01-01T00:00:00Z", "", 1, 3, True, True, 0, True, True, True, True, 1, 1, True, True, (None, True), (None, True), True, True, None, True, False, True]
    ce_res = _run_handoff_cli_eco_and_engine(tmp_path, nsh)
    assert ce_res[:13] == [None, None, [], {}, True, 0, 0, True, "alpha be", True, True, True, [0, 0, 1767225600000000000, 0]]
    assert ce_res[13:] == [0, 0, None, "EXTERNAL_CONCURRENT", "", 2, None, ("NK-GEN-2.0", 0), "", "ROLLED_BACK", "ABORTED_OSCILLATION", "REFINING", False, False, None, None, None, 0, True, {}]


def _run_shard_compaction_and_budget(ws: Path, sh: Any, sh_cli: Any) -> Dict[str, Any]:
    cap_args = (
        "DOM-03",
        {"domain_id": "DOM-03", "name": "BUILD", "primary_skill": "SK", "keywords": ["a", "b", "c", "d", "e"]},
        {"SK": {"domain_id": "DOM-03", "native_subagent": "NK-Builder-Agent", "tools": ["read_file"], "sha256": "0" * 64, "description": "x" * 60}},
        {"tool.py": {"domain_id": "DOM-03", "sha256": "1" * 64, "classes": ["A", "B", "C", "D"], "cli_flags": ["--a", "--b", "--c", "--d", "--e", "--f", "--g"]}},
        {"NK-Builder-Agent": {"domain_id": "DOM-03", "tools": ["read_file"], "sha256": "2" * 64, "enable_write_tools": True}},
        {"kw1": ["SK", "mode_c"], "kw2": ["SK", "mode_a"]},
    )
    raw_shard = sh._serialize_domain_shard(*cap_args)
    shard_path = ws / "nk_genome" / "shards" / "DOM-03.json"
    shard_path.parent.mkdir(parents=True)
    shard_path.write_text(raw_shard, encoding="utf-8")
    rehy = sh_cli.rehydrate_manifest_from_shards(ws / "nk_genome" / "nk_registry_manifest.json", {"version": "1.0.0-Generation", "shards": {"DOM-03": "shards/DOM-03.json"}, "domains": {}})

    domains = {f"DOM-0{i}": {"name": f"DOMAIN_NAME_ALPHA_0{i}"} for i in range(1, 6)}
    shards_map = {f"DOM-0{i}": f"shards/DOM-0{i}.json" for i in range(7)}
    all_skills = {f"NK-Skill-Example-{i:02d}": {"domain_id": "DOM-02"} for i in range(11)}
    near_scripts = {f"nk_sample_worker_module_{i:02d}.py": {"domain_id": "DOM-03"} for i in range(44)}
    huge_scripts = {f"very_long_script_module_name_{i:03d}.py": {"domain_id": "DOM-03"} for i in range(200)}
    full_manifest: Dict[str, Any] = {
        "version": "1.0.0-Generation", "generated_at": "2026-12-02T00:00:00Z",
        "summary": {"total_domains": 5, "total_skills": 11, "total_scripts": len(near_scripts)},
        "domains": {k: {**v, "primary_skill": "NK-Skill-Example-00", "keywords": ["k"]} for k, v in domains.items()},
        "skills_index": {k: {"domain_id": v["domain_id"], "tools": [], "sha256": "0" * 64} for k, v in all_skills.items()},
        "scripts_index": {k: {"domain_id": v["domain_id"], "classes": [], "cli_flags": [], "sha256": "1" * 64} for k, v in near_scripts.items()},
    }
    base_p = Path(".")
    idx_stub = SimpleNamespace(stage_dir=base_p / ".staging", workspace_root=base_p, _load_staging_deleted_paths=lambda: set())
    slim, _ = sh.build_shards_and_slim_manifest(idx_stub, full_manifest)
    bad_slim: Dict[str, Any] = {
        "version": "1.0.0-Generation", "generated_at": "2026-12-02T00:00:00Z", "shards": shards_map,
        "domains": {k: dict(v) for k, v in domains.items()}, "skills_index": dict(all_skills),
        "scripts_index": dict(huge_scripts), "intent_dispatch_table": {}, "global_hygiene_profile": {},
    }
    return {"raw_shard": raw_shard, "rehy": rehy, "slim": slim, "err_3150": _run_expect_error(sh._shrink_slim_manifest, bad_slim)}


def test_c033_c085_registry_hygiene_shards_and_rehydrate(tmp_path: Path) -> None:
    """[C-033][C-084][C-085] Copre scan_global_hygiene_profile, compattazione/reidratazione shard e budget 3150B."""
    from _internal.nk_session_handoff import cli as sh_cli, registry_taxonomy as sh

    mod = load_nk_script_module("nk_session_handoff")
    ws, gcfg = tmp_path / "reg_ws", tmp_path / "reg_ws" / "gcfg"
    (gcfg / "skills" / "data-autocleaning").mkdir(parents=True)
    (gcfg / "skills" / "data-autocleaning" / "SKILL.md").write_text("# GCP\n", encoding="utf-8")
    (gcfg / "plugins" / "science" / "skills" / "sci").mkdir(parents=True)
    (gcfg / "plugins" / "science" / "skills" / "sci" / "SKILL.md").write_text("# Sci\n", encoding="utf-8")
    (gcfg / "plugins" / "science" / "plugin.json").write_text('{"name":"science"}', encoding="utf-8")
    (gcfg / "config.json").write_text('{"plugins":{"science":{"enabled":false}}}', encoding="utf-8")
    prof = mod.NKRegistryIndexer(workspace_root=ws, global_config_dir=gcfg).scan_global_hygiene_profile(1)

    res = _run_shard_compaction_and_budget(ws, sh, sh_cli)
    merged: Dict[str, Any] = {}
    sh_cli._apply_dom00_shard({"global_hygiene_profile": {"ok": True}, "milestone_anchor_id": "M1"}, merged)
    unpacked = sh_cli._unpack_shard_intents({"_routes": [["SK1", "mode_a", ["kw1", "kw2"]]], "kw3": ["SK2", "mode_b"]})
    flags8 = ["--f0", "--f1", "--f2", "--f3", "--f4", "--f5", "--f6", "--f7"]
    sk0 = sh._compact_skill_entry({"description": "Desc long " * 6, "enable_mcp_tools": True, "source_layer": "staging", "sector": "OTHER"}, "BUILD", mode=0)
    sk1 = sh._compact_skill_entry({"sector": "BUILD", "enable_mcp_tools": False, "source_layer": "production"}, "BUILD", mode=1)
    sc0 = sh._compact_script_entry({"classes": ["A", "B", "C", "D"], "cli_flags": flags8, "description": "D " * 30}, mode=0, trim_cls=True)
    sc3 = sh._compact_script_entry({"classes": ["A", "B", "C"], "cli_flags": flags8}, mode=3)
    ag0 = sh._compact_agent_entry({"tools": ["t1"], "enable_write_tools": True, "description": "Ag"}, mode=0)
    ag1 = sh._compact_agent_entry({"tools": ["t1"]}, mode=1)
    big_docs = {"d.md": {"relative_path": "p/" + ("x" * 4800), "sha256": "a" * 64, "size_bytes": 1}}
    dom00 = json.loads(sh._build_dom00_json({"docs_and_setup_index": big_docs}, "1.0.0-Generation", "1.0.0-Generation", "M1", {}))

    got = [
        prof["disabled_external_skills_count"] >= 1, prof["context_pollution_detected"],
        "SK" in res["rehy"]["skills_index"], "kw1" in res["rehy"]["intent_dispatch_table"],
        res["raw_shard"].endswith("\n"), len(res["raw_shard"].encode("utf-8")) <= sh.SHARD_MAX_BYTES,
        len(sh._compact_json(res["slim"]).encode("utf-8")) <= sh.MANIFEST_MAX_BYTES, "intent_dispatch_table" in res["slim"],
        len(res["slim"]["scripts_index"]), "3150" in res["err_3150"],
        merged["milestone_anchor_id"], unpacked["kw1"], unpacked["kw3"], sh._trim_text("x" * 60, 12).endswith("..."),
        "description" in sk0, "enable_mcp_tools" in sk1, len(sc3["cli_flags"]), "enable_subagent_tools" in ag0, "description" in ag1,
        sc0["classes"], len(sh._build_shard_intents({"k1": "mode_c", "k2": ["SK2", "mode_a"]}, "SK_PRIM", mode=1)["_routes"]),
        "size_bytes" not in dom00["docs_and_setup_index"]["d.md"],
    ]
    assert got == [True, True, True, True, True, True, True, True, 44, True, "M1", ["SK1", "mode_a"], ["SK2", "mode_b"], True, True, False, 6, True, False, ["A", "B", "C"], 2, True]


def _run_staged_routes_fallback(empty_ws: Path, rc: Any, mmap: Dict[str, str], valid: Tuple[str, ...]) -> Any:
    orig_rules, orig_map = rc.get_skill_routing_rules, rc.get_skill_mode_map
    try:
        rc.get_skill_routing_rules = lambda _ws: (("NK-B", "DOM-03", "BUILD", "NK-Builder-Agent", ("kw",)),)
        rc.get_skill_mode_map = lambda _ws: {"NK-B": "mode_b"}
        return rc.NKRegistryIndexer(workspace_root=empty_ws)._collect_staged_skill_routes(mmap, valid)
    finally:
        rc.get_skill_routing_rules, rc.get_skill_mode_map = orig_rules, orig_map


def _run_registry_and_session_state_extra_edges(tmp_path: Path, rc: Any, tax: Any) -> List[Any]:
    from _internal.nk_session_handoff import session_state as ss

    aud_f = rc._audit_forbidden_agent_tools("NK-Specifier-Agent", ["run_command"])
    aud_sk = rc._audit_single_skill("SK", {"enable_mcp_tools": True, "tools": ["mcp_x"]}, {})
    ws = tmp_path / "reg_extra"
    (ws / ".agents" / "skills" / "Sk1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "SkDel").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "skills" / "Sk1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "Sk1" / "SKILL.md").write_text("p" * 300, encoding="utf-8")
    (ws / ".agents" / "skills" / "SkDel" / "SKILL.md").write_text("d", encoding="utf-8")
    (ws / ".staging" / ".agents" / "skills" / "Sk1" / "SKILL.md").write_text("s" * 300, encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/skills/SkDel/SKILL.md"]), encoding="utf-8")
    (ws / "scripts" / "_internal" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "pkg.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts" / "_internal" / "pkg" / "sub.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_tracking" / "internal_integrity_index.json").write_text(json.dumps({"files": {"scripts/_internal/pkg/sub.py": {"kind": "internal", "sha256": "0" * 64}}}), encoding="utf-8")
    idx = rc.NKRegistryIndexer(workspace_root=ws, stage_dir=ws / ".staging")
    sk_map = idx._collect_priority_skills()
    sha1 = idx._compute_sha256(sk_map["Sk1"][0])
    sha2 = idx._compute_sha256(sk_map["Sk1"][0])
    drift_i = idx._verify_internal_integrity()

    m_sk = tax.parse_skill_metadata_impl("---\nbadline\ntools: []\n---\n")
    m_ag = tax.parse_native_agent_metadata_impl("---\ntools:\n  - read_file\nstop\n---\n")
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "pkg.py").write_text("def bad(:\n", encoding="utf-8")
    (ws / "scripts" / "_internal" / "pkg" / "bad_sub.py").write_text("def bad(:\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "L1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "L1" / "scripts" / "pkg.py").write_text("X = 1\n", encoding="utf-8")
    p_stg = tax._collect_internal_script_paths(ws / ".staging" / "scripts" / "pkg.py")
    p_lane = tax._collect_internal_script_paths(ws / ".staging" / "lanes" / "L1" / "scripts" / "pkg.py")
    meta_bad = tax.extract_script_metadata_impl(ws / ".staging" / "scripts" / "pkg.py")
    meta_sub_bad = tax.extract_script_metadata_impl(ws / "scripts" / "pkg.py")
    ent_loc = tax._build_internal_entry(SimpleNamespace(stat=lambda: (_ for _ in ()).throw(OSError("s")), read_bytes=lambda: b"x", parent=SimpleNamespace(name="p")), "internal", {}, True)

    orch_out: set[str] = set()
    ss._extract_cids_from_orch_node({"active": False, "owner_cid": "c1"}, orch_out)
    ss._extract_cids_from_orch_node([["c2"]], orch_out)
    ss._extract_cids_from_orch_node("scalar_str", orch_out)
    ss._extract_cids_from_orch_node({"owner_cid": "c3"}, orch_out, depth=7)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ss, "list_active_lanes", lambda *_a, **_k: (_ for _ in ()).throw(OSError("e")))
        lane_err = ss._collect_active_lane_cids(ws)
    return [
        len(aud_f) == 1, len(aud_sk) == 2, sha1 == sha2, "SkDel" not in sk_map, len(drift_i) == 1,
        m_sk["tools"], m_ag["tools"], len(p_stg) >= 1, len(p_lane) >= 1, "pkg.py" in meta_bad["description"], "pkg.py" in meta_sub_bad["description"], "loc" in ent_loc,
        ss._scan_dirty_dir(tmp_path / "no_dir", []), sorted(orch_out), lane_err, ss.prune_session_tracking_dirs(ws, max_sessions=0),
        len(ss._compute_workspace_state_sha256(tmp_path / "missing_ws")) == 64,
    ]


def test_c033_registry_metadata_skills_and_routes(tmp_path: Path) -> None:
    """[C-033][C-039][W4] Copre parse_skill_metadata_impl, parse_native_agent_metadata_impl, routes e subagent resolve."""
    from _internal.nk_session_handoff import registry_core as rc, registry_taxonomy as tax

    md_lists = "---\nname: NK-Test\nversion: 1.0.0\nenable_mcp_tools: yes\ntools:\n  - read_file\nrouting_keywords:\n  - alpha\n  - beta\ncli_scripts: a.py, b.py\npriority_keywords: [\"p1\", \"p2\"]\n---\nBody\n"
    m1 = tax.parse_skill_metadata_impl(md_lists)
    md_card = "No frontmatter\n<yaml_metadata_card>\nrole_identity: \"Spec\"\ndomain_id: \"DOM-02\"\nversion: \"1.0.0-Generation\"\nsector: \"SPEC\"\nenable_mcp_tools: true\ntools: [read_file, write_file]\n</yaml_metadata_card>\n"
    m2 = tax.parse_skill_metadata_impl(md_card)
    found_f, flags = tax._collect_add_argument_flags(ast.parse('def f(p):\n    p.add_argument("--alpha", "--json", "--bad!")\n    add_argument("--beta")\n    other("--skip")\n'))
    ag_cases = [
        (tax.parse_native_agent_metadata_impl(txt)["enable_write_tools"], tax.parse_native_agent_metadata_impl(txt)["enable_subagent_tools"], tax.parse_native_agent_metadata_impl(txt)["enable_mcp_tools"], tax.parse_native_agent_metadata_impl(txt)["tools"])
        for txt in (
            "---\nname: A1\ndomain_id: DOM-01\nenable_write_tools: false\nenable_mcp_tools: 1\ntools:\n  - read_file\n  - edit_file\n---\n",
            "name: A2\ntools: [\n  read_file,\n  define_subagent\n]\n",
            "---\nname: A3\nenable_write_tools: true\ntools: read_file, run_command\n---\n",
            "name: A4\ntools:\n",
        )
    ]

    mmap, valid = {"DOM-01": "mode_a", "DOM-03": "mode_c"}, ("mode_a", "mode_b", "mode_c", "mode_d")
    hub_md = tmp_path / "hub.md"
    hub_md.write_text("---\nname: NK-Orchestrator\ndashboard_node: Hub\nrouting_keywords: [\"alpha\"]\n---\n", encoding="utf-8")
    empty_ws = tmp_path / "empty_ws"
    empty_ws.mkdir()
    fb_routes = _run_staged_routes_fallback(empty_ws, rc, mmap, valid)

    ws_b = tmp_path / "ws_b"
    sk_dir = ws_b / ".agents" / "skills" / "NK-Builder"
    sk_dir.mkdir(parents=True)
    kw32, kw33 = "a" * 32, "b" * 33
    (sk_dir / "SKILL.md").write_text(f"---\nname: NK-Builder\ndomain_id: DOM-03\nrouting_keywords: [\"{kw32}\", \"{kw33}\"]\n---\n", encoding="utf-8")
    disp = rc.NKRegistryIndexer(workspace_root=ws_b).build_intent_dispatch_table()

    got = [
        m1["enable_mcp_tools"], m1["tools"], m1["routing_keywords"], m1["cli_scripts"], m1["priority_keywords"],
        m2["role_identity"], m2["domain_id"], m2["sector"], m2["enable_mcp_tools"], m2["tools"], found_f, flags, ag_cases,
        rc._skill_mode_from_parsed({"read_only": True, "default_mode": "mode_b"}, "DOM-03", mmap, valid),
        rc._skill_mode_from_parsed({"read_only": False, "default_mode": "mode_b"}, "DOM-03", mmap, valid),
        rc._skill_mode_from_parsed({"read_only": False, "default_mode": "bad"}, "DOM-03", mmap, valid),
        rc._extract_skill_route_tuple("NK-Orchestrator", hub_md, "DOM-01", mmap, valid),
        fb_routes, kw32 in disp, kw33 not in disp,
        tax.resolve_skill_native_subagent_impl("Any", "DOM-04"), tax.resolve_skill_native_subagent_impl("X", "DOM-02", {"native_subagent": "Custom"}),
        tax.resolve_skill_native_subagent_impl("NK-Oracle-Evaluator", "DOM-03", "invalid"), tax.resolve_skill_native_subagent_impl("X", "DOM-02", {}),
    ]
    assert got == [
        True, ["read_file"], ["alpha", "beta"], ["a.py", "b.py"], ["p1", "p2"],
        "Spec", "DOM-02", "SPEC", True, ["read_file", "write_file"], True, {"--alpha", "--beta", "--json"},
        [(True, False, True, ["read_file", "edit_file"]), (False, True, False, ["read_file", "define_subagent"]), (True, False, False, ["read_file", "run_command"]), (False, False, False, [])],
        "mode_d", "mode_b", "mode_c", None, [("NK-B", "DOM-03", "BUILD", "mode_b", ("kw",))], True, True,
        "NK-RSI-Auditor", "Custom", "NK-RSI-Auditor", "NK-Specifier-Agent",
    ]
    assert _run_registry_and_session_state_extra_edges(tmp_path, rc, tax) == [True, True, True, True, True, [], ["read_file"], True, True, True, True, True, False, ["c2"], set(), [], True]


def test_c035_symbol_extractor_polyglot_and_pagerank() -> None:
    """[C-035] Copre SymbolExtractor (inheritance, async, AnnAssign, pass2), PolyglotExtractor e PersonalizedPageRank."""
    from _internal.ast_repo_mapper import EdgeType, SymbolEdge, SymbolGraph, SymbolNode, SymbolType
    from _internal.ast_repo_mapper.ranking_and_slicing import KarpathySurgicalSlicer, PersonalizedPageRank, ResilientParser
    from _internal.ast_repo_mapper.symbol_extractor import PolyglotExtractor, SymbolExtractor

    src = (
        "import os as operating_sys\nfrom pathlib import Path as PPath\nMAX_N: int = 5\n"
        "class Base:\n    def ping(self) -> int:\n        return 1\n\nclass Box(Base):\n"
        "    domain_id: str = 'DOM-01'\n    class Inner:\n        pass\n"
        "    async def run(self, p: PPath, /, *args: str, b: Base | None = None, **kw: object) -> Base:\n"
        "        LOCAL = 3\n        self.ping()\n        helper()\n        return helper()\n\ndef helper() -> int:\n    return MAX_N\n"
    )
    tree, warns = ResilientParser.parse_safe(src, filename="src/box.py")
    ext = SymbolExtractor("src/box.py", src.splitlines(keepends=True))
    ext.visit(tree)
    edge_types = [e.edge_type for e in ext.graph.edges]
    ext_p2 = SymbolExtractor("m.py", ["PASS2 = 1\n"])
    ext_p2._extraction_pass = 2
    ext_p2.visit(ast.parse("PASS2 = 1\n").body[0])

    js = "/* multi\nline comment */\n// single\nexport abstract class SubPanel extends BasePanel {\n  render() { return 1; }\n}\nexport const fetchAsync = async <T>(a: number): Promise<T> => {\n  return callHelper<T>(a);\n};\n"
    js_nodes = PolyglotExtractor.extract_symbols("src/sub.tsx", js)
    js_edges, js_calls = PolyglotExtractor.extract_call_edges("src/sub.tsx", js, nodes=js_nodes)

    pr = PersonalizedPageRank.compute(ext.graph, target_symbol_ids={"src/box.py:helper"})
    g2 = SymbolGraph()
    for nid in ("A", "B"):
        g2.add_node(SymbolNode(id=nid, name=nid, symbol_type=SymbolType.FUNCTION, module_path="m.py", line_start=1, line_end=2))
    g2.add_edge(SymbolEdge(source_id="A", target_id="B", edge_type=EdgeType.CALL, weight=1.0))
    step_vec = PersonalizedPageRank._step_ppr(g2, ["A", "B"], {"A": 0, "B": 1}, [1.0, 0.0], [0.4, 0.6], [1.0, 0.0], 0.85)
    ppr_1 = PersonalizedPageRank.compute(g2, target_symbol_ids={"A"}, damping=0.85, max_iter=1, epsilon=1e-12)
    sl = KarpathySurgicalSlicer.slice_module(src, focal_symbol_names=["run"], module_path="src/box.py", max_tokens=110)

    got = [
        warns, "src/box.py:Box.Inner" in ext.graph.nodes, ext.graph.nodes["src/box.py:MAX_N"].symbol_type,
        ext.graph.nodes["src/box.py:Box.domain_id"].symbol_type, "src/box.py:Box.LOCAL" in ext.graph.nodes, "m.py:PASS2" in ext_p2.graph.nodes,
        EdgeType.INHERITANCE in edge_types, EdgeType.TYPE_REFERENCE in edge_types,
        "helper" in ext.scope_calls.get("src/box.py:Box.run", set()), "/" in ext.graph.nodes["src/box.py:Box.run"].signature,
        [n.name for n in js_nodes], "callHelper" in js_calls.get("src/sub.tsx:fetchAsync", set()), js_edges,
        PolyglotExtractor.extract_symbols("src/ignore.py", "def x(): pass"), PolyglotExtractor._advance_js_brace_state("((a = {x: 1}) {", False, 0, 0),
        pr.converged, pr.ranked_symbols[0][0], sl.token_count <= 110, step_vec == pytest.approx([0.66, 0.34]),
        ppr_1.iterations, ppr_1.converged, ppr_1.scores["A"] == pytest.approx(0.15),
    ]
    assert got == [[], True, SymbolType.CONSTANT, SymbolType.CONSTANT, False, False, True, True, True, True, ["SubPanel", "fetchAsync"], True, [], [], (False, 0, 1, False), True, "src/box.py:helper", True, True, 1, False, True]


def _build_rich_render_graph() -> Any:
    from _internal.ast_repo_mapper import SymbolGraph, SymbolNode, SymbolType

    g = SymbolGraph()
    for i in range(13):
        mod = f"scripts/mod_{i}.py"
        cls_id = f"{mod}:Cls{i}"
        g.add_node(SymbolNode(id=cls_id, name=f"Cls{i}", symbol_type=SymbolType.CLASS, module_path=mod, line_start=1, line_end=10, signature=f"class Cls{i}:"))
        for m_idx in range(10 if i == 0 else 1):
            g.add_node(SymbolNode(id=f"{cls_id}.m{m_idx}", name=f"_m{m_idx}" if m_idx % 2 else f"pub{m_idx}", symbol_type=SymbolType.METHOD, module_path=mod, parent_id=cls_id, line_start=2 + m_idx, line_end=2 + m_idx, signature=f"def m{m_idx}(self):"))
    g.add_node(SymbolNode(id="src/const.py:C1", name="C1", symbol_type=SymbolType.CONSTANT, module_path="src/const.py", line_start=1, line_end=1, signature="C1 = 1"))
    g.add_node(SymbolNode(id="src/empty.py:EmptyCls", name="EmptyCls", symbol_type=SymbolType.CLASS, module_path="src/empty.py", line_start=1, line_end=1))
    g.add_node(SymbolNode(id="src/empty.py:EmptyCls.K", name="K", symbol_type=SymbolType.CONSTANT, module_path="src/empty.py", parent_id="src/empty.py:EmptyCls", line_start=2, line_end=2))
    for f_idx in range(10):
        g.add_node(SymbolNode(id=f"src/fns.py:fn{f_idx}", name=f"_fn{f_idx}" if f_idx < 3 else f"fn{f_idx}", symbol_type=SymbolType.FUNCTION, module_path="src/fns.py", line_start=1 + f_idx, line_end=1 + f_idx))
    g.add_node(SymbolNode(id="tests/test_sample.py:test_x", name="test_x", symbol_type=SymbolType.FUNCTION, module_path="tests/test_sample.py", line_start=1, line_end=2))
    return g


def _run_slicing_and_polyglot_probes(
    EdgeType: Any, SymbolEdge: Any, SymbolGraph: Any, SymbolNode: Any, SymbolType: Any,
    KarpathySurgicalSlicer: Any, PersonalizedPageRank: Any, PolyglotExtractor: Any, GraduatedSkillAdapter: Any,
    rich_g: Any,
) -> List[Any]:
    g_uni = SymbolGraph()
    g_uni.add_node(SymbolNode(id="a.py:f1", name="f1", symbol_type=SymbolType.FUNCTION, module_path="a.py", line_start=1, line_end=2, signature="def f1()"))
    g_uni.add_node(SymbolNode(id="a.py:f2", name="f2", symbol_type=SymbolType.FUNCTION, module_path="a.py", line_start=3, line_end=4, signature="def f2()"))
    g_uni.add_edge(SymbolEdge(source_id="a.py:f1", target_id="a.py:f2", edge_type=EdgeType.CALL, weight=2.0))
    res_uni = PersonalizedPageRank.compute(g_uni, target_symbol_ids={"nonexistent"}, max_iter=1, epsilon=1e-12)
    many = "".join(f"def f{i}():\n    return {i}\n" for i in range(11))
    sl_many = KarpathySurgicalSlicer.slice_module(many, [f"f{i}" for i in range(11)], module_path="m.py", max_tokens=20)
    src_box = "import math\nCONST_VAL = 42\nclass EmptyCls:\n    pass\nclass Box:\n    def focus_m(self, x: int) -> int:\n        return x + 1\nasync def async_helper() -> int:\n    return 7\n"
    sl_micro = KarpathySurgicalSlicer.slice_module(src_box, ["focus_m", "async_helper"], module_path="box.py", max_tokens=4)
    tsx_edges, tsx_calls = PolyglotExtractor.extract_call_edges("src/Card.tsx", "export function Badge() { return null; }\nexport const Card = (p: any) => (<Badge />);\n")
    budgets = [GraduatedSkillAdapter.get_token_budget(sk, mode) for sk, mode in (("NK-Scribe-Memory", "generation_mode_a"), ("NK-Delta-Architect", "generation_mode_c"), ("NK-Delta-Architect", "carbon_mode_b"), ("NK-Delta-Architect", "argon_mode_a"), ("NK-Delta-Architect", "vibe"), ("NK-Delta-Architect", "fast"), ("NK-Delta-Architect", "auto"))]
    mod0_nodes = [n for n in rich_g.nodes.values() if n.module_path == "scripts/mod_0.py"]
    return [
        mod0_nodes, PersonalizedPageRank.compute(SymbolGraph()).iterations, res_uni.converged, sum(res_uni.scores.values()) > 0.0,
        len(sl_many.collapsed_symbols), len(sl_micro.collapsed_symbols),
        KarpathySurgicalSlicer._render_node_skeleton(SymbolNode(id="m.py:imp", name="imp", symbol_type=SymbolType.IMPORT, module_path="m.py", line_start=1, line_end=1), SymbolGraph(), set(), set(), True, [], []),
        len(PolyglotExtractor.extract_symbols("src/ui.css", ".btn { color: red; }\n")),
        len(PolyglotExtractor.extract_symbols("src/idx.html", '<div id="app"></div>\n')),
        "Badge" in tsx_calls.get("src/Card.tsx:Card", set()), any(e.target_id == "src/Card.tsx:Badge" for e in tsx_edges),
        "NK-Scribe-Memory" in GraduatedSkillAdapter.BLACKLIST, budgets,
    ]


def _run_memory_3tier_edge_branches(tmp_path: Path) -> List[Any]:
    from _internal.memory_3tier_engine import engine_core as ec, storage_and_capsule as sc

    mem_dir = tmp_path / "m3_edge"
    t1 = sc.Tier1CoreMemory()
    tok_bad = t1.get_token_usage("NONEXISTENT_DOM_XYZ")
    tok_ok = t1.get_token_usage(ec.NK_DOMAINS[0])
    err_thr1 = _run_expect_error(ec.consolidate_similar_episodes, threshold=1.5, base_dir=mem_dir)
    with ec.ThreeTierMemoryEngine(base_dir=mem_dir) as eng:
        eng.append_episode(ec.MemoryEpisode(episode_id="ep1", domain=ec.NK_DOMAINS[0], title="Alpha Title", content="alpha body content", tags=["alpha"]))
        rec_empty = eng.recall_hybrid(ec.NK_DOMAINS[0], "completelyunrelatedtokenxyz")
        err_thr2 = _run_expect_error(sc.consolidate_episodes_impl, eng, threshold=True)
    return [tok_bad, tok_ok, "ValueError:" in err_thr1, rec_empty, "ValueError:" in err_thr2]


def _run_ast_mapper_gen_and_cache_edges(tmp_path: Path) -> List[Any]:
    import _internal.ast_repo_mapper as am
    from _internal.ast_repo_mapper import generator as gen

    e_mem = am.SymbolEdge(source_id="a", target_id="b", edge_type="CALL")
    err_edge_str = _run_expect_error(am.SymbolEdge, source_id="a", target_id="b", edge_type="NOT_IN_ENUM")
    n_mem = am.SymbolNode(id="a:x", name="x", symbol_type="FUNCTION", module_path="a.py", line_start=1, line_end=1)
    err_edge = _run_expect_error(am.SymbolEdge, source_id="a", target_id="b", edge_type=123)
    dir_p = tmp_path / "dir_as_cache"
    dir_p.mkdir()
    load_dir = am.AtomicCacheManager.load_safe(dir_p, max_retries=1)
    am._load_cached_subgraph_entry({"nodes": [{"bad": 1}], "edges": [{"bad": 1}], "scope_calls": {}}, am.SymbolGraph(), {}, {})
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(am, "atomic_write_json", lambda *_a, **_k: (_ for _ in ()).throw(OSError("io")))
        save_exc = am.AtomicCacheManager.save_atomic({"x": 1}, tmp_path / "fail.json", max_retries=1)

    ws = tmp_path / "gen_edge"
    pkg = ws / "scripts" / "_internal" / "epkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "leaf.py").write_text("def leaf_a() -> int:\n    return 1\ndef leaf_b() -> int:\n    return 2\n", encoding="utf-8")
    (pkg / "mid.py").write_text("from .leaf import leaf_a\nfrom _internal.missing_sub import ghost\n_LAZY_EXPORT_MAP = {'leaf_b': ('_internal.epkg.leaf', 'leaf_b')}\n", encoding="utf-8")
    fac = ws / "scripts" / "fac_edge.py"
    fac.write_text("from _internal.epkg.mid import leaf_a, leaf_b, nonexist\nfrom _internal.epkg.leaf import leaf_a\n", encoding="utf-8")
    (ws / ".staging").mkdir()
    (ws / ".staging" / "readme.md").write_text("hi\n", encoding="utf-8")
    (ws / "scripts" / "ui.tsx").write_text("export function Btn() { return null; }\nexport const App = () => (<Btn />);\n", encoding="utf-8")
    nodes_f, _, _, _ = gen.extract_python_module_symbols(fac, "scripts/fac_edge.py", _read_text(fac), root_dir=ws)
    rep_poly = gen.RepoMapGenerator.generate(root_dir=ws, config=am.RepoMapConfig(max_tokens=1024, polyglot=True, cache_enabled=False))
    q_emp = am.query_symbol_subgraph("", root_dir=ws)["found"]
    q_btn = am.query_symbol_subgraph("Btn", root_dir=ws)["found"]
    return [e_mem.edge_type, "ValidationError:" in err_edge_str, n_mem.symbol_type, "ValidationError:" in err_edge, load_dir, save_exc, "leaf_a" in {n.name for n in nodes_f}, "Btn" in rep_poly.content, q_emp, q_btn]


def _run_ast_mapper_slicing_and_poly_edges(tmp_path: Path) -> List[Any]:
    import _internal.ast_repo_mapper as am
    from _internal.ast_repo_mapper import ranking_and_slicing as rs
    from _internal.ast_repo_mapper.symbol_extractor import PolyglotExtractor

    g_tmp = am.SymbolGraph()
    rs.link_cross_file_calls_impl(g_tmp, {"missing:fn": {"other"}})
    sl_src = 'class DocCls:\n    """Cls doc."""\n    def m(self) -> int:\n        return 1\nclass EmptyC:\n    pass\ndef helper_fn() -> int:\n    return 2\n'
    sl_res = rs.KarpathySurgicalSlicer.slice_module(sl_src, ["module.py:DocCls", "EmptyC", "helper_"], module_path="module.py", max_tokens=200)
    empty_cls_nd = am.SymbolNode(id="e.py:E", name="E", symbol_type=am.SymbolType.CLASS, module_path="e.py", line_start=1, line_end=1)
    empty_inline = rs.render_inline_compact_module_impl("e.py", [empty_cls_nd])
    empty_skel = rs.KarpathySurgicalSlicer._render_node_skeleton(empty_cls_nd, am.SymbolGraph(), set(), set(), True, [], [])
    g_trim = am.SymbolGraph()
    g_trim.add_node(am.SymbolNode(id="scripts/m.py:C", name="C", symbol_type=am.SymbolType.CLASS, module_path="scripts/m.py", line_start=1, line_end=2))
    for i in range(16):
        g_trim.add_node(am.SymbolNode(id=f"scripts/m.py:C.m{i}", name=f"method_very_long_descriptive_name_{i:02d}", symbol_type=am.SymbolType.METHOD, module_path="scripts/m.py", parent_id="scripts/m.py:C", line_start=3 + i, line_end=3 + i))
    trim_out, _ = rs.render_two_tier_map_impl(tmp_path, g_trim, {}, set(), 160)
    js_empty = PolyglotExtractor.extract_call_edges("src/empty.js", "// empty\n")
    ts_calls = PolyglotExtractor.extract_call_edges("src/plain.ts", "export function fTs() { return gTs(); }\n")
    return ["Cls doc." in sl_res.sliced_code, "empty" in empty_inline, "..." in empty_skel, len(trim_out) > 0, js_empty, "gTs" in ts_calls[1].get("src/plain.ts:fTs", set())]


def test_c035_polyglot_slicing_render_tiers_and_skill_adapter(tmp_path: Path) -> None:
    """[C-035] Copre map_rendering tiers/STE100/caps, KarpathySurgicalSlicer compress, Polyglot TSX/CSS/HTML e SkillAdapter."""
    from _internal.ast_repo_mapper import EdgeType, GraduatedSkillAdapter, SymbolEdge, SymbolGraph, SymbolNode, SymbolType, estimate_tokens
    from _internal.ast_repo_mapper.ranking_and_slicing import KarpathySurgicalSlicer, PersonalizedPageRank, compact_sig_for_ste100_impl, render_expanded_module_impl, render_inline_compact_module_impl, render_two_tier_map_impl, _compact_remaining_dir_lines, _truncate_with_marker
    from _internal.ast_repo_mapper.symbol_extractor import PolyglotExtractor

    long_sig = "def very_long_fn(alpha: int, beta: int, gamma: int, delta: int, eps: int, zeta: int, eta: int) -> dict[str, list[tuple[int, str, bool]]]:"
    empty_out, empty_tok = render_two_tier_map_impl(tmp_path, SymbolGraph(), {}, set(), 512)
    rich_g = _build_rich_render_graph()
    out_1024, tok_1024 = render_two_tier_map_impl(tmp_path, rich_g, {"scripts/mod_0.py:Cls0": 0.9}, {"scripts/mod_0.py:Cls0"}, 1024)
    out_full, tok_full = render_two_tier_map_impl(tmp_path, rich_g, {}, set(), 960)
    out_tiny, tok_tiny = render_two_tier_map_impl(tmp_path, rich_g, {}, set(), 128)
    probe = _run_slicing_and_polyglot_probes(EdgeType, SymbolEdge, SymbolGraph, SymbolNode, SymbolType, KarpathySurgicalSlicer, PersonalizedPageRank, PolyglotExtractor, GraduatedSkillAdapter, rich_g)

    got = [
        "..." in compact_sig_for_ste100_impl(long_sig, max_words=10), len(compact_sig_for_ste100_impl("one two three four five six", max_words=3).split()),
        empty_out, empty_tok == estimate_tokens(empty_out),
        "class Cls0" in render_inline_compact_module_impl("scripts/mod_0.py", probe[0]),
        "C1 = 1" in render_expanded_module_impl("src/const.py", [rich_g.nodes["src/const.py:C1"]]),
        tok_1024 <= 850, tok_full <= 960, "Moduli Secondari" in out_full, tok_tiny <= 128, "# REPO-MAP" in out_1024,
        len(_compact_remaining_dir_lines({"pkg": ["a.py", "b.py", "c.py", "d.py"]}, "h\n", [], 20)),
        _compact_remaining_dir_lines({"pkg": ["a.py"]}, "header " * 20, [], 5),
        "[TRUNCATED:" in _truncate_with_marker("w1 w2 w3 w4 w5 w6\n" * 6, 16)[0],
        _truncate_with_marker("very_long_single_line_token " * 8, 1)[0],
    ]
    assert got == [True, 3, "# REPO-MAP (AST Snapshot)\n", True, True, True, True, True, True, True, True, 1, [], True, "\n"]
    assert probe[1:] == [0, False, True, 11, 2, "", 1, 1, True, True, True, [0, 512, 1500, 4000, 256, 512, 1024]]
    assert _run_ast_mapper_slicing_and_poly_edges(tmp_path) == [True, True, True, True, ([], {}), True]


def _overwrite_same_mtime(path: Path, content: str) -> None:
    st = path.stat()
    path.write_text(content, encoding="utf-8", newline="\n")
    os.utime(path, ns=(st.st_mtime_ns, st.st_mtime_ns))


def test_c036_c037_facade_resolver_cache_stamps_and_staging(tmp_path: Path) -> None:
    """[C-036][C-037] Copre lazy facade resolver, nested methods, racy-mtime SHA-256 invalidation e legacy 3-tuple."""
    import _internal.ast_repo_mapper as mapper_mod
    from _internal.ast_repo_mapper import generator as facade_res

    ws = tmp_path / "racy_ws"
    pkg = ws / "scripts" / "_internal" / "racy_pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    dep_file = pkg / "dep.py"
    dep_file.write_text("def dep_alpha() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
    fac = ws / "scripts" / "racy_facade.py"
    fac.write_text('_LAZY_EXPORT_MAP = {"dep_alpha": ("_internal.racy_pkg.dep", "dep_alpha")}\n', encoding="utf-8", newline="\n")
    top_file = ws / "scripts" / "top_mod.py"
    top_file.write_text("def top_alpha() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
    (ws / "scripts" / "caller.py").write_text("from racy_facade import dep_alpha\ndef invoke_d() -> int:\n    return dep_alpha()\n", encoding="utf-8")

    nodes, _, _, deps = facade_res.extract_python_module_symbols(fac, "scripts/racy_facade.py", _read_text(fac), root_dir=ws)
    cfg = mapper_mod.RepoMapConfig(max_tokens=1024, polyglot=False, cache_enabled=True, cache_dir=str(tmp_path / "c.json"))
    res1 = facade_res.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    _overwrite_same_mtime(top_file, "def top_bravo() -> int:\n    return 2\n")
    res2 = facade_res.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    _overwrite_same_mtime(dep_file, "def dep_bravo() -> int:\n    return 2\n")
    res3 = facade_res.RepoMapGenerator.generate(root_dir=ws, config=cfg)

    dep_st = dep_file.stat()
    legacy_3 = [[str(dep_file), dep_st.st_mtime_ns, dep_st.st_size]]
    _, (cur_m, cur_s, cur_h) = facade_res.read_and_stamp_file(dep_file)
    old_ns = time.time_ns() - 10_000_000_000
    os.utime(dep_file, ns=(old_ns, old_ns))

    ws_n = tmp_path / "fac_nested"
    npkg = ws_n / "scripts" / "_internal" / "nest_pkg"
    npkg.mkdir(parents=True)
    (npkg / "__init__.py").write_text("", encoding="utf-8")
    (npkg / "dep.py").write_text("class ClsA:\n    def meth_inner(self) -> int:\n        return 1\nclass ClsB:\n    def other_inner(self) -> int:\n        return 2\n", encoding="utf-8")
    (npkg / "mid.py").write_text('_LAZY_EXPORT_MAP = {"ClsA": (".dep", "ClsA")}\n', encoding="utf-8")
    fac_n = ws_n / "scripts" / "fac_lazy.py"
    fac_n.write_text("from _internal.nest_pkg.mid import ClsA\n", encoding="utf-8")
    n_nodes, _, _, _ = facade_res.extract_python_module_symbols(fac_n, "scripts/fac_lazy.py", _read_text(fac_n), root_dir=ws_n)
    n_names = {n.name for n in n_nodes}

    got = [
        "dep_alpha" in {n.name for n in nodes}, facade_res.internal_deps_still_valid({"internal_deps": deps}),
        any(c["name"] == "invoke_d" for c in mapper_mod.query_symbol_subgraph("dep_alpha", root=ws)["callers"]),
        res1.cached_hits, "top_bravo" in res2.content, "top_alpha" not in res2.content, "dep_bravo" in res3.content, "dep_alpha" not in res3.content,
        facade_res.are_internal_deps_fresh(legacy_3), facade_res.is_file_stamp_valid(dep_file, cur_m, cur_s, ""),
        facade_res.is_file_stamp_valid(dep_file, cur_m, float(cur_s), cur_h),
        facade_res.is_file_stamp_valid(dep_file, old_ns, cur_s, cur_h, cached_at_ns=time.time_ns()),
        "ClsA" in n_names, "meth_inner" in n_names, "ClsB" not in n_names, "other_inner" not in n_names,
    ]
    assert got == [True, False, True, 0, True, True, True, True, False, False, False, True, True, True, True, True]
    assert _run_ast_mapper_gen_and_cache_edges(tmp_path) == [mapper_mod.EdgeType.CALL, True, mapper_mod.SymbolType.FUNCTION, True, None, False, True, True, False, True]


def _run_subgraph_cache_and_linker(tmp_path: Path, mapper_mod: Any, fr: Any, gl: Any) -> List[Any]:
    ws = tmp_path / "subq_mk"
    (ws / "scripts").mkdir(parents=True)
    mod_f = ws / "scripts" / "a.py"
    mod_f.write_text("def real_fn() -> int:\n    return 1\n", encoding="utf-8")
    sub_real = mapper_mod.query_symbol_subgraph("real_fn", root=ws)
    _, (mt, sz, sh) = fr.read_and_stamp_file(mod_f)
    cache_p = mapper_mod.AtomicCacheManager.get_default_cache_path(ws)
    fake_node = {"id": "scripts/a.py:cached_only_fn", "name": "cached_only_fn", "symbol_type": "FUNCTION", "module_path": "scripts/a.py", "line_start": 1, "line_end": 2}
    entry = {"abs_path": str(mod_f.resolve()), "mtime_ns": mt, "size": sz, "sha256": sh, "cached_at_ns": time.time_ns(), "nodes": [fake_node], "edges": [], "scope_calls": {}, "internal_deps": []}
    cache_p.write_text(json.dumps({"version": "BAD_VER", "files": {"scripts/a.py": entry}}), encoding="utf-8")
    bad_v = mapper_mod.query_symbol_subgraph("cached_only_fn", root=ws)["found"]
    cache_p.write_text(json.dumps({"version": mapper_mod.CACHE_SCHEMA_VERSION, "files": {"scripts/a.py": entry}}), encoding="utf-8")
    good_v = mapper_mod.query_symbol_subgraph("cached_only_fn", root=ws)["found"]

    g = mapper_mod.SymbolGraph()
    g.add_node(mapper_mod.SymbolNode(id="scripts/mod_a.py:helper", name="helper", symbol_type=mapper_mod.SymbolType.FUNCTION, module_path="scripts/mod_a.py", line_start=1, line_end=2))
    g.add_node(mapper_mod.SymbolNode(id="scripts/b.py:imp1", name="helper", symbol_type=mapper_mod.SymbolType.IMPORT, module_path="scripts/b.py", line_start=1, line_end=1))
    g.add_node(mapper_mod.SymbolNode(id="scripts/b.py:caller", name="caller", symbol_type=mapper_mod.SymbolType.FUNCTION, module_path="scripts/b.py", line_start=3, line_end=4))
    gl.link_cross_module_edges_impl(g)
    gl.link_cross_file_calls_impl(g, {"missing:id": {"helper"}, "scripts/b.py:caller": {"helper"}})
    init_f = tmp_path / "scripts" / "p" / "__init__.py"
    init_f.parent.mkdir(parents=True, exist_ok=True)
    init_f.write_text("X = 1\n", encoding="utf-8")
    _, (imt, isz, ish) = fr.read_and_stamp_file(init_f)
    base_e = {"abs_path": str(init_f), "mtime_ns": imt, "size": isz, "sha256": ish, "nodes": [{"symbol_type": "IMPORT"}], "edges": [], "scope_calls": {}, "internal_deps": []}
    reuse_imp = gl._can_reuse_repo_map_cache(base_e, "scripts/p/__init__.py", init_f)
    base_e["nodes"] = [{"symbol_type": "CONSTANT"}]
    reuse_cst = gl._can_reuse_repo_map_cache(base_e, "scripts/p/__init__.py", init_f)
    return ["def " in sub_real["definitions"][0]["signature"], bad_v, good_v, sum(1 for e in g.edges if e.edge_type == mapper_mod.EdgeType.IMPORT_USAGE) >= 1, sum(1 for e in g.edges if e.edge_type == mapper_mod.EdgeType.CALL) == 1, reuse_imp, reuse_cst]


def _run_atomic_cache_and_disk_full(tmp_path: Path, mapper_mod: Any) -> Tuple[bool, List[Any], str]:
    import sys

    from _internal.nk_common import io as nk_io_attr

    nk_io = sys.modules.get("_internal.nk_common.io", nk_io_attr)
    seen_delays: List[Any] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(mapper_mod, "atomic_write_json", lambda _p, _pl, **kw: seen_delays.append(kw["delays"]) or (True, None))
        ok_save = mapper_mod.AtomicCacheManager.save_atomic({"ok": 1}, tmp_path / "c_ok.json", max_retries=3)
        mp.setattr(nk_io, "atomic_write_text", lambda *_a, **_k: (False, "DISK_FULL"))
        if nk_io_attr is not nk_io:
            mp.setattr(nk_io_attr, "atomic_write_text", lambda *_a, **_k: (False, "DISK_FULL"))
        err_disk = _run_expect_error(mapper_mod.export_markdown_snapshot, tmp_path, tmp_path / "fail_snap.md")
    return ok_save, seen_delays, err_disk


def test_c036_c037_subgraph_query_generator_and_cache_mgr(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-035][C-036][C-037][W1][W2d3] Copre subgraph lanes filter, staging scripts, AtomicCacheManager, linker e DISK_FULL."""
    import _internal.ast_repo_mapper as mapper_mod
    from _internal.ast_repo_mapper import generator as fr, ranking_and_slicing as gl

    ws_st = tmp_path / "gen_stg_only"
    (ws_st / ".staging" / "scripts").mkdir(parents=True)
    (ws_st / ".staging" / "scripts" / "stg_dep.py").write_text("def shared_fn() -> int:\n    return 7\n", encoding="utf-8")
    (ws_st / ".staging" / "scripts" / "stg_only.py").write_text("from stg_dep import shared_fn\ndef stg_only_sym() -> int:\n    return shared_fn()\n", encoding="utf-8")
    res_st = fr.RepoMapGenerator.generate(root_dir=ws_st, config=mapper_mod.RepoMapConfig(max_tokens=512, polyglot=True, cache_enabled=True))
    diag_skipped = not (isolated_nk_env / "nk_sys_tmp" / "nk_diagnostics").exists()
    err_enum = _run_expect_error(mapper_mod.SymbolNode, id="a.py:x", name="x", symbol_type="INVALID_ENUM", module_path="a.py", line_start=1, line_end=1)

    ws_l = tmp_path / "staging_lanes_ws"
    (ws_l / ".staging" / "lanes" / "L1").mkdir(parents=True)
    (ws_l / ".staging" / "src" / "lanes").mkdir(parents=True)
    (ws_l / ".staging" / "app" / "lanes").mkdir(parents=True)
    (ws_l / ".staging" / "lanes" / "L1" / "nested.py").write_text("def lane_nested_fn() -> int:\n    return 1\n", encoding="utf-8")
    (ws_l / ".staging" / "src" / "lanes" / "bar.py").write_text("def src_lanes_fn() -> int:\n    return 2\n", encoding="utf-8")
    (ws_l / ".staging" / "app" / "lanes" / "baz.py").write_text("def app_lanes_fn() -> int:\n    return 3\n", encoding="utf-8")
    snap = mapper_mod.export_markdown_snapshot(ws_l, tmp_path / "repo_map_snap.md", max_tokens=800)

    ws_p = tmp_path / "sub_poly"
    (ws_p / "src").mkdir(parents=True)
    (ws_p / "scripts").mkdir(parents=True)
    (ws_p / "src" / "app.ts").write_text("export function tsHelper() { return 1; }\nexport function tsCaller() { return tsHelper(); }\n", encoding="utf-8")
    (ws_p / "scripts" / "svc.py").write_text("class Svc:\n    def run_task(self) -> int:\n        return ext_unknown()\n", encoding="utf-8")

    ok_save, seen_delays, err_disk = _run_atomic_cache_and_disk_full(tmp_path, mapper_mod)

    got = [
        mapper_mod.query_symbol_subgraph("lane_nested_fn", root_dir=ws_l)["found"],
        mapper_mod.query_symbol_subgraph("src_lanes_fn", root_dir=ws_l)["found"],
        mapper_mod.query_symbol_subgraph("app_lanes_fn", root_dir=ws_l)["found"],
        "src_lanes_fn" in snap.content, "stg_only_sym" in res_st.content, diag_skipped, "ValidationError:" in err_enum, mapper_mod.estimate_tokens(""),
        any(c["name"] == "tsCaller" for c in mapper_mod.query_symbol_subgraph("tsHelper", root_dir=ws_p)["callers"]),
        any(c["name"] == "ext_unknown" for c in mapper_mod.query_symbol_subgraph("run_task", root_dir=ws_p)["callees"]),
        mapper_mod.AtomicCacheManager.save_atomic({"bad": object()}, tmp_path / "bad_c.json"),
        ok_save, seen_delays[0] == pytest.approx([0.01, 0.02, 0.03]), "OSError:DISK_FULL" in err_disk,
    ]
    assert got == [False, True, True, True, True, True, True, 0, True, True, False, True, True, True]
    assert _run_subgraph_cache_and_linker(tmp_path, mapper_mod, fr, gl) == [True, False, True, True, True, False, True]


def test_c035_c037_ast_mapper_cli_resilient_parser_and_linenos(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-035][C-037][C-038][W2c1] Copre ast_guard_validator --repo-map CLI, scaffolder main e ResilientParser."""
    from _internal.ast_repo_mapper.ranking_and_slicing import ResilientParser

    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "scripts" / "sample.py").write_text("def alpha() -> int:\n    return 1\n", encoding="utf-8")
    mapper, scaff = load_nk_script_module("ast_guard_validator"), load_nk_script_module("nk_session_bootstrap")

    capsys.readouterr()
    snap_p = tmp_path / "out.md"
    mapper.main(["--root", str(tmp_path), "--repo-map", "--snapshot-out", str(snap_p), "--json"])
    out_j = capsys.readouterr().out
    payload = json.loads(out_j[out_j.index("{") :])
    mapper.main(["--root", str(tmp_path), "--repo-map", "--max-tokens", "750"])
    out_plain = capsys.readouterr().out
    mapper.main(["--root", str(tmp_path), "--snapshot-out", str(tmp_path / "s2.md"), "--mode", "auto"])
    out_snap_auto = capsys.readouterr().out
    rc_ok = scaff.main(["--scaffold-external", "--name", "DryOk", "--target", str(tmp_path / "DryOk"), "--dry-run", "--json"])
    rc_bad = scaff.main(["--scaffold-external", "--name", "Bad.", "--target", str(tmp_path / "x")])

    empty_tree, empty_warns = ResilientParser.parse_safe("")
    src = "x = 1\ndef broken(:\n    pass\n# comment\ndef ok():\n    return 2\n"
    tree, warns = ResilientParser.parse_safe(src, filename="k.py")
    by_name = {getattr(n, "name", ""): n for n in getattr(tree, "body", [])}
    ok_fn = by_name["ok"]

    got = [
        snap_p.is_file(), "token_count" in payload, "alpha" in out_plain, "Snapshot saved" in out_snap_auto,
        rc_ok, isinstance(rc_bad, int), rc_bad != 0,
        empty_warns, list(getattr(empty_tree, "body", [])), len(warns) >= 1,
        isinstance(tree.body[0], ast.Assign), "broken" in by_name, ok_fn.lineno > 3, isinstance(ok_fn.body[0], ast.Return),
    ]
    assert got == [True, True, True, True, 0, True, True, [], [], True, True, True, True, True]


def _run_mission_hub_contracts_branches(tmp_path: Path) -> List[Any]:
    import contextlib
    from _internal.nk_mission_hub import contracts as ct

    n1 = ct.DAGNodeV1(node_id="n1", title="T", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder")
    errs = [
        _run_expect_error(ct._req_str, "", "x"), _run_expect_error(ct._req_id, "CON", "id"),
        _run_expect_error(ct._req_bool, "x", "b"), _run_expect_error(ct._req_int, True, "i"),
        _run_expect_error(ct._req_float, float("nan"), "f"), _run_expect_error(ct._str_tuple, "s", "t"),
        _run_expect_error(ct._req_str_item, 1, "t"), _run_expect_error(ct._req_map, [], "m"),
        _run_expect_error(ct.MissionBudgetV1, max_fanout=4), _run_expect_error(ct.MissionBudgetV1, warn_ratio=1.5),
        _run_expect_error(ct.DAGNodeV1, node_id="n1", title="T", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", effort="bad"),
        _run_expect_error(ct.MissionBriefV1, mission_id="m1", goal="G", nodes=(n1,), effort_regime="R9"),
        _run_expect_error(ct.MissionBriefV1.from_dict, {"nodes": []}),
        _run_expect_error(ct.TaskCapsuleV1, mission_id="m1", node_id="n1", wave_idx=0, agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", lane_id="l1", read_only=False, declared_write_set=(), effort="bad", summary="s"),
        _run_expect_error(ct.TaskCapsuleV1, mission_id="m1", node_id="n1", wave_idx=0, agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", lane_id="l1", read_only=False, declared_write_set=(), effort="inherit", summary="x" * 1800),
        _run_expect_error(ct.WorkerReceiptV1, mission_id="m1", node_id="n1", status="BAD"),
        _run_expect_error(ct.WorkerReceiptV1, mission_id="m1", node_id="n1", status="FAILED", summary="x" * 1800),
        _run_expect_error(ct.ProgressEventV1, seq=1, mission_id="m1", node_id="n1", event_type="BAD", state_from="", state_to="PENDING"),
        _run_expect_error(ct.ProgressEventV1, seq=1, mission_id="m1", node_id="n1", event_type="NODE_STARTED", state_from="BAD", state_to="IN_PROGRESS"),
        _run_expect_error(ct.DynamicAgentSpecV1, name="NK-Dyn-T", role_description="R", skill="NK-Python-Async-Builder", EnableMCPTools=True),
        _run_expect_error(ct.validate_strict_mission_id, " "), _run_expect_error(ct.validate_strict_mission_id, "CON"),
        _run_expect_error(ct.validate_confined_mission_path, tmp_path / "b", tmp_path / "o"),
        _run_expect_error(ct._validate_key_confinement, tmp_path / "b", tmp_path / "o.key"),
        _run_expect_error(ct.validate_cli_input_path, Path.home() / ".gemini" / "x.json"),
    ]
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_MISSION_HMAC_KEY_PATH", str(tmp_path / "kdir" / ".mission_hmac.key"))
        kdir = ct.get_mission_hmac_key_dir()
        la = tmp_path / "la"
        la.mkdir()
        mp.setenv("LOCALAPPDATA", str(la))
        err_la = _run_expect_error(ct.validate_cli_input_path, la / "nk_hub" / "in.json")
        mp.setattr(ct, "is_reparse_point", lambda _p: True)
        err_rep = _run_expect_error(ct.assert_no_reparse_chain, tmp_path / "x")
    k_ok = ct.load_or_create_key_atomic(kdir, lambda _d: contextlib.nullcontext())
    k_ok2 = ct.load_or_create_key_atomic(kdir, lambda _d: contextlib.nullcontext())
    bad_kd = tmp_path / "bad_kd"
    bad_kd.mkdir()
    (bad_kd / ".mission_hmac.key").write_bytes(b"short")
    err_ent = _run_expect_error(ct.load_or_create_key_atomic, bad_kd, lambda _d: contextlib.nullcontext())
    dyn_e1 = ct.validate_dynamic_spec_mapping({"name": "bad", "skill": "BAD", "EnableMCPTools": True, "tools": "str", "graduation_criteria": [], "min_successful_runs": 0})
    dyn_e2 = ct.validate_dynamic_spec_mapping({"name": "NK-Dyn-A", "skill": "NK-Python-Async-Builder", "tools": [1, "", "mcp_x"], "graduation_criteria": ["ok"], "min_successful_runs": "bad"})
    rep_sym = ct.is_reparse_point(SimpleNamespace(is_symlink=lambda: True))
    rep_os = ct.is_reparse_point(SimpleNamespace(is_symlink=lambda: False, lstat=lambda: (_ for _ in ()).throw(OSError("e"))))
    forb_emp = ct._is_forbidden_dyn_tool("")
    return [all(bool(e) for e in errs), ct._str_tuple(None, "t"), not ct.is_reparse_point(tmp_path / "miss"), rep_sym, rep_os, forb_emp, "SecurityConfinementError:" in err_la, "SecurityConfinementError:" in err_rep, k_ok == k_ok2 and len(k_ok) >= 32, "SecurityConfinementError:" in err_ent, len(dyn_e1) >= 4, len(dyn_e2) >= 3]


def _run_mission_hub_dag_and_cli_branches(tmp_path: Path) -> List[Any]:
    from _internal import nk_mission_hub as mh

    n_a = mh.DAGNodeV1(node_id="a", title="A", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("./src/a.py",))
    n_b = mh.DAGNodeV1(node_id="b", title="B", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", depends_on=("a",), declared_write_set=("src/b.py",))
    br_ok = mh.MissionBriefV1(mission_id="mh-cli-1", goal="Goal", nodes=(n_a, n_b), effort_regime="R2")
    n_bad = mh.DAGNodeV1(node_id="x", title="X", agent_role="BadRole", skill="BadSkill", read_only=True, declared_write_set=("/abs",), summary="z" * 1850)
    n_c1 = mh.DAGNodeV1(node_id="c1", title="C1", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", depends_on=("c2",), declared_write_set=("src/x.py",))
    n_c2 = mh.DAGNodeV1(node_id="c2", title="C2", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", depends_on=("c1",), declared_write_set=("src",))
    br_r0 = mh.MissionBriefV1(mission_id="mh-r0", goal="G", nodes=(n_a, n_b), effort_regime="R0")
    br_r1 = mh.MissionBriefV1(mission_id="mh-r1", goal="G", nodes=(mh.DAGNodeV1(node_id="p1", title="P1", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("src/a",)), mh.DAGNodeV1(node_id="p2", title="P2", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("src",))), effort_regime="R1")
    e_dup = _run_expect_error(mh.compute_dag_waves, (n_a, n_a))
    e_self = _run_expect_error(mh.compute_dag_waves, (mh.DAGNodeV1(node_id="s", title="S", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", depends_on=("s", "miss")),))
    e_cyc = _run_expect_error(mh.compute_dag_waves, (n_c1, n_c2))
    v_bad = mh.validate_mission_brief(mh.MissionBriefV1(mission_id="mh-bad", goal="G", nodes=(n_bad,), effort_regime="R2"))
    e_assert = _run_expect_error(mh.assert_valid_mission_brief, br_r0)
    e_rng = _run_expect_error(mh.build_wave_capsules, br_ok, 9)
    e_leaf = _run_expect_error(mh._capsule_to_task_spec, mh.TaskCapsuleV1(mission_id="m", node_id="n", wave_idx=0, agent_role="Orchestrator-Direct", skill="NK-Orchestrator", lane_id="l", read_only=True, declared_write_set=(), effort="inherit", summary="s"), "w0", 1)
    with pytest.MonkeyPatch.context() as mp:
        cap = mh.build_task_capsule(br_ok, n_a, 0)
        mp.setattr(mh, "build_wave_capsules", lambda *_a, **_k: [cap, cap, cap, cap])
        e_max3 = _run_expect_error(mh.emit_wave_workflow_args, br_ok, 0)
    with pytest.MonkeyPatch.context() as mp:
        import tempfile

        mp.setenv("NK_MISSION_HMAC_KEY", "k" * 40)
        brief_f = Path(tempfile.gettempdir()) / "brief_mh_cli.json"
        brief_f.write_text(json.dumps(br_ok.to_dict()), encoding="utf-8")
        ns = lambda act, inp="", mid="mh-cli-1", js=True: SimpleNamespace(action=act, repo_root=str(tmp_path), root=str(tmp_path), lane_id="l1", mission_id=mid, input=inp, json=js)
        rcs = [
            mh.run_mission_cli_args(ns("validate", str(brief_f))),
            mh.run_mission_cli_args(ns("validate", str(Path(tempfile.gettempdir()) / "nope_mh_cli.json"), js=False)),
            mh.run_mission_cli_args(ns("dispatch", json.dumps(br_r0.to_dict()), mid="mh-r0")),
            mh.run_mission_cli_args(ns("dispatch", json.dumps(br_ok.to_dict()))),
            mh.run_mission_cli_args(ns("record", json.dumps({"topic": "t", "message": "m"}))),
            mh.run_mission_cli_args(ns("record", json.dumps({"node_id": "a", "status": "FAILED", "error_sig": "E1"}))),
            mh.run_mission_cli_args(ns("emit-workflow", json.dumps({"nodes": [n_a.to_dict()], "goal": "G"}))),
            mh.run_mission_cli_args(ns("factory-spec", json.dumps({"name": "NK-Dyn-Ok", "role_description": "R", "skill": "NK-Python-Async-Builder", "tools": ["read_file"], "graduation_criteria": ["ok"]}))),
        ]
    dyn_bad_obj = mh.DynamicAgentSpecV1(name="NK-Dyn-Ok", role_description="R", skill="NK-Python-Async-Builder")
    object.__setattr__(dyn_bad_obj, "EnableMCPTools", True)
    return [
        mh._normalize_rel_write_path("./a/b"), mh._paths_overlap("a/b", "a"),
        "MissionValidationError:" in e_dup, "MissionValidationError:" in e_self, "Cycle" in e_cyc,
        v_bad["valid"], not mh.validate_mission_brief(br_r1)["valid"], "MissionValidationError:" in e_assert,
        len(mh._build_capsule_summary(br_ok, n_bad)) == mh.MAX_CAPSULE_SUMMARY_CHARS, "MissionValidationError:" in e_rng,
        "MissionValidationError:" in e_leaf, "max 3" in e_max3, mh.emit_teamwork_spec(br_ok)["wave_count"],
        mh.emit_swarm_plan(br_ok, 0)["writer_count"], (mh.validate_dynamic_agent_spec({"name": "bad"})["valid"], mh.validate_dynamic_agent_spec(dyn_bad_obj)["valid"]), rcs,
    ]


def _run_mission_hub_ledger_branches(tmp_path: Path) -> List[Any]:
    from _internal.nk_mission_hub import contracts as mh, ledger_and_blackboard as lb

    n1 = mh.DAGNodeV1(node_id="n1", title="N1", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder")
    n2 = mh.DAGNodeV1(node_id="n2", title="N2", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", depends_on=("n1",))
    br = mh.MissionBriefV1(mission_id="mh-led-1", goal="G", nodes=(n1, n2))
    repo = tmp_path / "repo_led"
    repo.mkdir()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_MISSION_HMAC_KEY", "short")
        e_short = _run_expect_error(lb.get_runtime_hmac_key)
        mp.delenv("NK_MISSION_HMAC_KEY", raising=False)
        mp.setenv("NK_MISSION_HMAC_KEY_PATH", str(tmp_path / "keys_led" / ".mission_hmac.key"))
        k = lb.get_runtime_hmac_key()
        s1 = lb.init_mission(repo, br)
        s2 = lb.init_mission(repo, br)
        lb.append_event(repo, "mh-led-1", "n1", "ESCALATE_MODEL_PRO", "IN_PROGRESS", error_sig="ERR1")
        note = lb.publish_note(repo, "mh-led-1", "auth", "top", "msg", refs=("r1",))
        board = lb.read_board(repo, "mh-led-1")
        mdir = lb.resolve_mission_dir(repo, "mh-led-1")
        ev0 = lb.load_verified_events(repo, "mh-led-1")[0].to_dict()
        e_seq = _run_expect_error(lb._verify_event_record, {**ev0, "seq": 99}, 1, lb.GENESIS_HASH, "mh-led-1", k, mdir.parent.name)
        e_evh = _run_expect_error(lb._verify_event_record, {**ev0, "event_hash": "0" * 64}, 1, lb.GENESIS_HASH, "mh-led-1", k, mdir.parent.name)
        e_ev_hmac = _run_expect_error(lb._verify_event_record, {**ev0, "hmac_sig": "0" * 64}, 1, lb.GENESIS_HASH, "mh-led-1", k, mdir.parent.name)
        bd0 = board[0].to_dict()
        e_bdh = _run_expect_error(lb._verify_board_entry, {**bd0, "entry_hash": "0" * 64}, 1, lb.GENESIS_HASH, "mh-led-1", k, mdir.parent.name)
        e_bd_hmac = _run_expect_error(lb._verify_board_entry, {**bd0, "hmac_sig": "0" * 64}, 1, lb.GENESIS_HASH, "mh-led-1", k, mdir.parent.name)
        e_miss_br = _run_expect_error(lb._load_brief_unlocked, tmp_path / "empty_md", k, "x")
        mal_dir = tmp_path / "mal_md"
        mal_dir.mkdir()
        (mal_dir / "brief.json").write_text("{}", encoding="utf-8")
        e_mal_br = _run_expect_error(lb._load_brief_unlocked, mal_dir, k, "x")
        (mal_dir / "brief.json").write_text(json.dumps({"brief": br.to_dict(), "hmac_sig": "0" * 64}), encoding="utf-8")
        e_hmac_br = _run_expect_error(lb._load_brief_unlocked, mal_dir, k, "mh-led-1")
        bad_jl = tmp_path / "bad.jsonl"
        bad_jl.write_text("{broken\n", encoding="utf-8")
        e_jl = _run_expect_error(lb._iter_jsonl_objects, bad_jl, "bad.jsonl")
        emp_jl = tmp_path / "emp_ln.jsonl"
        emp_jl.write_text("\n", encoding="utf-8")
        e_emp_jl = _run_expect_error(lb._iter_jsonl_objects, emp_jl, "emp_ln.jsonl")
    evs = [
        {"node_id": "n1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS", "error_sig": ""},
        {"node_id": "n1", "event_type": "NODE_VERIFIED", "state_to": "VERIFIED_DONE", "error_sig": ""},
        {"node_id": "n1", "event_type": "NODE_REPLANNED", "state_to": "REPLANNED", "error_sig": ""},
        {"node_id": "n1", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "ADR-INVARIANT"},
        {"node_id": "n1", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS", "error_sig": ""},
        {"node_id": "n1", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "ADR-INVARIANT"},
    ]
    st_det = lb.detect_stall_or_cycle(evs, window=3)
    st_adr = lb.detect_stall_or_cycle(evs, window=2)
    e_unk = _run_expect_error(lb.compute_targeted_replan, {"nodes": {"n1": {"status": "VERIFIED_DONE"}}}, "missing")
    rep = lb.compute_targeted_replan({"nodes": {"n1": {"status": "FAILED", "depends_on": []}, "n2": {"status": "VERIFIED_DONE", "depends_on": ["n1"]}}}, "n1")
    return [
        "SecurityConfinementError:" in e_short, len(k) >= 32, lb.get_mission_base_dir().name == "nk_mission_hub",
        s1["mission_id"] == s2["mission_id"], note.seq, len(board),
        "LedgerTamperError:" in e_seq, "LedgerTamperError:" in e_evh, "LedgerTamperError:" in e_ev_hmac,
        "LedgerTamperError:" in e_bdh, "LedgerTamperError:" in e_bd_hmac, "FileNotFoundError:" in e_miss_br,
        "LedgerTamperError:" in e_mal_br, "LedgerTamperError:" in e_hmac_br, "LedgerTamperError:" in e_jl, "LedgerTamperError:" in e_emp_jl,
        (st_det["action"], st_adr["action"]), lb.check_token_budget(10, 0)["status"], "KeyError:" in e_unk, rep["preserved_nodes"],
    ]


def test_c038_c039_scaffolder_and_sbfl_bridge_ties(tmp_path: Path) -> None:
    """[C-038][C-039][W3][W_D3] Copre scaffolder templates/confinement/isolation, handoff checkpoint e SBFL rank_bridge_coverage."""
    import _internal.external_project_scaffolder as mod
    from _internal import sbfl_pytest_bridge as sm
    from _internal.sbfl_pytest_bridge import matrix_engine as cm

    base_data = json.loads(mod.build_baseline_json("DemoApp"))
    pentad = mod.build_pentad_genome_templates("DemoApp")
    statics = mod.build_static_project_templates("DemoApp", tmp_path / "DemoApp")
    proj_dir = tmp_path / "DemoApp"
    sc = mod.ExternalProjectScaffolder("DemoApp", proj_dir, dry_run=True)
    dry = sc.scaffold()
    real = sc.scaffold(dry_run=False)
    err_tr = _run_expect_error(mod.ExternalProjectScaffolder, "Bad/../Name", tmp_path / "x")
    err_ch = _run_expect_error(sc._assert_safe_child_path, tmp_path)
    err_hub = _run_expect_error(mod.ExternalProjectScaffolder, "InsideHub", sc.hub_root / "sub")
    err_iso = _run_expect_error(mod.ExternalProjectScaffolder, "demo", Path(mod._workspace_root) / "NK_External_Projects" / "demo")

    ws_h = _setup_bootstrap_ws(tmp_path / "ws_h")
    cp = load_nk_script_module("nk_session_handoff").record_fsm_checkpoint(turn=1, gate_status="PASS", milestone_id="NK-GEN-5.2.0", root=ws_h, conversation_id="cid_h")

    mat = cm.CoverageMatrix(["a.py:1", "a.py:2"], ["t1", "t2", "t3", "t4"], [[1, 0], [1, 1], [0, 1], [0, 0]], [1, 0, 1, 0])
    err_mat = _run_expect_error(cm.CoverageMatrix, ["a.py:1"], ["t1"], [[2]], [0])
    err_key = _run_expect_error(mat.get_spectrum, "missing:1")
    recs = [sm.CoverageRecord(test_id="t1", passed=False, executed_statements=["a.py:1", "a.py:2"])]
    best, ranked, _ = cm.rank_bridge_coverage(recs, preferred_locations=[("a.py", 2)])

    got = [
        base_data["project_name"], "implementation_plan.md" in pentad, "structural_tree.md" in pentad,
        "pytest.ini" in statics, "asyncio_mode" not in statics["pytest.ini"],
        dry["status"], real["status"], (proj_dir / "nk_genome" / "implementation_plan.md").is_file(), (proj_dir / "nk_tracking" / "quality_baseline.json").is_file(),
        "ValueError:" in err_tr, "ValueError:" in err_ch, "ValueError:" in err_hub, "RULE-PROJECT-ISOLATION" in err_iso, cp["passed"],
        "ValueError:" in err_mat, "KeyError:" in err_key, mat.get_spectrum("a.py:1") == sm.SpectrumCounts(n_ef=1, n_ep=1, n_nf=1, n_np=1),
        cm.rank_bridge_coverage(recs, norm_hint="other.py")[0], best is not None and best.statement == "a.py:2", len(ranked),
    ]
    assert got == ["DemoApp", True, True, True, True, "DRY_RUN", "SUCCESS", True, True, True, True, True, True, True, True, True, True, None, True, 2]
