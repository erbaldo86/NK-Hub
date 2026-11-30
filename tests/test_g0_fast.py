# -*- coding: utf-8 -*-
"""Test Grid G0 Fast L1 (C-001..C-010) senza sottoprocessi reali."""

from __future__ import annotations

import ast
import json
import os
import shutil
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest
from pydantic import ValidationError

from tests.conftest import (
    WORKSPACE_ROOT,
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

pytestmark = [pytest.mark.fast, pytest.mark.grid_g0]


def _mk_reparse_dir(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _rm_reparse_dir(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


class _SpyEnvMapping(Mapping[str, str]):
    """Mapping reale senza mock che conta accessi get() e __getitem__()."""

    def __init__(self) -> None:
        self.calls = 0

    def get(self, key: str, default: Any = None) -> Any:
        self.calls += 1
        return default

    def __getitem__(self, key: str) -> str:
        self.calls += 1
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0


def _run_concurrent_cache_writes(cache: Any, count: int) -> None:
    errors: List[BaseException] = []

    def _worker(idx: int) -> None:
        try:
            cache.set(f"/v1/item/{idx}", 200, json.dumps({"idx": idx}))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert errors == []


def _build_mini_tia_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "mini_tia_ws"
    manifest_dst = ws / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    manifest_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json", manifest_dst)
    scripts_dir = ws / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("__init__.py", "platform_runner.py", "nk_session_bootstrap.py"):
        (scripts_dir / fname).write_text('"""stub."""\n', encoding="utf-8")
    return ws


def _verify_grid_tia_and_worker_helpers(gt: Any, mini_ws: Path, tmp_path: Path) -> None:
    """Verifica fingerprint AST cache, single-parse tokens e resolve_worker_count."""
    from _internal.nk_common import pytest_parallel as pp

    fp_sig = gt._build_scripts_fingerprint({"ok.py": mini_ws / "scripts/platform_runner.py", "miss.py": tmp_path / "no_such.py"})
    assert len(fp_sig) == 2 and fp_sig[0] == ("miss.py", 0, 0) and fp_sig[1][2] > 0
    assert gt._extract_single_file_tokens(tmp_path / "no_such.py", "no_such.py") == (set(), None)
    bad_py = tmp_path / "bad_syn.py"
    bad_py.write_text("def (\n", encoding="utf-8")
    assert (gt._extract_single_file_tokens(bad_py, "bad_syn.py")[1] or "").startswith("bad_syn.py:")
    good_py = tmp_path / "good_imp.py"
    good_py.write_text("import os\nfrom sys import path\nload_nk_script_module('platform_runner')\n_LAZY_EXPORT_MAP = {'X': ('mod_x', 'X')}\n", encoding="utf-8")
    assert {"os", "sys", "platform_runner", "mod_x"}.issubset(gt._extract_single_file_tokens(good_py, "good_imp.py")[0])
    (mini_ws / "scripts/dep_x.py").write_text("import platform_runner\n", encoding="utf-8")
    gt._REV_GRAPH_CACHE.clear()
    for i in range(18):
        gt._REV_GRAPH_CACHE[(f"k{i}", None, ())] = ({}, [])
    g1, e1 = gt._build_reverse_import_graph(mini_ws)
    assert len(gt._REV_GRAPH_CACHE) <= 16 and e1 == [] and "scripts/dep_x.py" in g1.get("scripts/platform_runner.py", set())
    assert gt._build_reverse_import_graph(mini_ws) == (g1, e1)
    (mini_ws / "scripts/bad_ws.py").write_text("def (\n", encoding="utf-8")
    _, e_bad = gt._build_reverse_import_graph(mini_ws)
    assert any("bad_ws.py" in msg for msg in e_bad)
    (mini_ws / "scripts/bad_ws.py").unlink(missing_ok=True)
    gt._REV_GRAPH_CACHE.clear()
    exp_def = min(6, max(2, os.cpu_count() or 4))
    assert (pp.resolve_worker_count(0, {}) == 1 and pp.resolve_worker_count(1, {}) == 1 and pp.resolve_worker_count(2, {}) == 2)
    assert (pp.resolve_worker_count(20, {}) == exp_def and pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "6"}) == 6)
    assert (pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "99"}) == 12 and pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "bad"}) == exp_def)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "cpu_count", lambda: None)
        assert pp.resolve_worker_count(20, {}) == 4


def _prepare_lock_fixtures(tmp_path: Path) -> tuple[Path, Path, Path]:
    stale_p = tmp_path / "stale.lock"
    stale_p.write_text(json.dumps({"pid": 99999999, "nonce": "dead", "timestamp": time.time() - 100.0}), encoding="utf-8")
    busy_p = tmp_path / "busy.lock"
    busy_p.write_text(json.dumps({"pid": os.getpid(), "nonce": "live", "timestamp": time.time()}), encoding="utf-8")
    corrupt_p = tmp_path / "corrupt.lock"
    corrupt_p.write_text("{corrupt", encoding="utf-8")
    old_ts = time.time() - 15.0
    os.utime(corrupt_p, (old_ts, old_ts))
    return stale_p, busy_p, corrupt_p


def _build_ast_exports_fixture(tmp_path: Path) -> Path:
    stg_scripts = tmp_path / "repo/.staging/scripts"
    pkg_dir = stg_scripts / "_internal/demo_pkg"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text("class PkgInit:\n    pass\n", encoding="utf-8")
    (pkg_dir / "models.py").write_text("class ModelA:\n    pass\nclass _Private:\n    pass\n", encoding="utf-8")
    facade = stg_scripts / "demo_facade.py"
    facade.write_text(
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from _internal.demo_pkg.models import _Private\n"
        "from _internal.demo_pkg.models import ModelA as ExportedModel\n"
        "_LAZY_EXPORT_MAP = {'LazyPkg': ('_internal.demo_pkg', 'PkgInit'), 'StrMod': '_internal.demo_pkg.models:ModelA'}\n"
        "class DirectCls:\n    pass\n",
        encoding="utf-8",
    )
    return facade


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


def test_c007_test_grid_and_catalog_strict_contracts() -> None:
    """Verifica C-007: validazione Pydantic v2 strict su test_grid_contracts e nk_catalog_contracts."""
    tgc = load_script_by_relpath("test_grid_contracts", "scripts/schemas/test_grid_contracts.py")
    cat = load_script_by_relpath("nk_catalog_contracts", "scripts/schemas/nk_catalog_contracts.py")
    caps = tgc.GridTierCaps(l1_max=115, l2_max=30, l3_max=5, p0_max=30)
    assert caps.l1_max + caps.l2_max + caps.l3_max == 150
    with pytest.raises(ValidationError):
        tgc.GridTierCaps(l1_max=100, l2_max=30, l3_max=5)
    with pytest.raises(ValidationError):
        tgc.GridTierCaps(l1_max=115, l2_max=30, l3_max=5, p0_max=31)
    with pytest.raises(ValidationError):
        tgc.ContractSpec(contract_id="C-001", grid_id="G0", title="Valid title", target_scripts=("a.py",), extra_k=1)
    manifest_p = WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    manifest = tgc.TestGridManifestV1.model_validate_json(manifest_p.read_text(encoding="utf-8-sig"))
    assert len(manifest.grids) == 7
    assert len(manifest.contracts) >= 35
    skill = cat.SkillFrontmatterContract(name="NK-Test-Skill", description="Valid skill", domain_id="DOM-01")
    assert skill.domain_id == "DOM-01"
    with pytest.raises(ValidationError):
        cat.SkillFrontmatterContract(name="NK-Test", description="Bad", domain_id="DOM-99")
    with pytest.raises(ValidationError):
        cat.AgentFrontmatterContract(name="NK-Agent", description="Bad", domain_id="DOM-01", rogue=True)


def test_c009_cleanup_lease_ops_and_heartbeat_signaler(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-009: --lease-op register/list/release in-process e AsyncHeartbeatSignaler."""
    scds = load_nk_script_module("safe_cleanup_dev_servers")
    ahs = load_nk_script_module("async_heartbeat_signaler")
    rc1, out1, _ = call_script_main_captured(
        scds, ["--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "register", "--ports", "8123", "--json"]
    )
    rc2, out2, _ = call_script_main_captured(
        scds, ["--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "list", "--json"]
    )
    rc3, out3, _ = call_script_main_captured(
        scds, ["--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "release", "--json"]
    )
    assert rc1 == 0
    assert json.loads(out1)["lease_op"] == "register"
    assert rc2 == 0
    assert json.loads(out2)["count"] >= 1
    assert rc3 == 0
    assert json.loads(out3)["released_count"] >= 1

    hb_file = tmp_path / "hb.jsonl"
    sig = ahs.AsyncHeartbeatSignaler(step_name="g0_hb", telemetry_file=hb_file)
    pulse = sig.emit_pulse("ALIVE")
    sig.reset_step("g0_step2")
    dump_p = sig.dump_diagnostics()
    assert pulse["pulse_index"] == 1
    assert sig.pulse_count == 2
    assert len(hb_file.read_text(encoding="utf-8").splitlines()) == 2
    assert json.loads(dump_p.read_text(encoding="utf-8"))["event"] == "WATCHDOG_45S_DEADLOCK_TRIGGER"


def test_c010_grid_tia_fail_closed_and_tas_ssot_reconciliation(tmp_path: Path) -> None:
    """Verifica C-010: trigger fail-closed Grid TIA su mini-ws rapido, depth-2 e JUnit sync."""
    gt = load_script_by_relpath("grid_tia", "scripts/_internal/nk_common/grid_tia.py")
    tas = load_script_by_relpath("tas_ssot_io", "scripts/_internal/nk_common/tas_ssot_io.py")
    mini_ws = _build_mini_tia_ws(tmp_path)
    plan_trig = gt.select_grid_targets(mini_ws, ["pytest.ini"], tier="T1")
    plan_g0 = gt.select_grid_targets(mini_ws, ["scripts/platform_runner.py"], tier="T1")
    plan_g3 = gt.select_grid_targets(mini_ws, ["scripts/nk_session_bootstrap.py"], tier="T1")
    assert plan_trig.mode == "FULL_GRID"
    assert "FAIL_CLOSED_TRIGGER:pytest.ini" in plan_trig.fail_closed_reasons
    assert plan_g0.mode == "FULL_GRID"
    assert "KERNEL_GRID_G0_CHANGED" in plan_g0.fail_closed_reasons
    assert plan_g3.mode == "GRID_SELECTIVE"
    assert "G3" in plan_g3.impacted_grids
    assert "tests/test_g0_p0_fast.py" in plan_g3.target_test_files
    assert gt._expand_depth2(["a.py"], {"a.py": {"b.py"}, "b.py": {"c.py"}, "c.py": {"d.py"}}) == {"a.py", "b.py", "c.py"}

    junit_p = tmp_path / "junit.xml"
    junit_p.write_text('<testsuite tests="5" failures="0" errors="0" skipped="1" time="0.42"/>', encoding="utf-8")
    parsed = tas.parse_pytest_summary("4 passed, 1 skipped, 2 xfailed, 3 deselected in 0.42s", "", junit_xml_path=junit_p)
    assert parsed["passed"] == 4
    assert parsed["xfailed"] == 2
    assert parsed["deselected"] == 3
    assert parsed["tests_skipped"] == 3
    _verify_grid_tia_and_worker_helpers(gt, mini_ws, tmp_path)


def test_c007_ledger_lock_io_branches_and_stale_recovery(tmp_path: Path) -> None:
    """Verifica C-007: PIDFileLock, LedgerMutexLock, cloud redirect e recupero lock stantii/corrotti."""
    from _internal.nk_common import ledger_lock_io as lli

    stale_p, busy_p, corrupt_p = _prepare_lock_fixtures(tmp_path)
    assert lli._active_kernel32() is not None
    assert lli._resolve_physical_lock_path(tmp_path / "a.lock") == tmp_path / "a.lock"
    assert lli._resolve_physical_lock_path(Path("G:/Il mio Drive/Antigravity/a.lock")) != Path("G:/Il mio Drive/Antigravity/a.lock")
    assert lli.PIDFileLock._is_pid_alive(0) is False
    assert lli.PIDFileLock._is_pid_alive(os.getpid()) is True
    assert lli.PIDFileLock._is_pid_alive(99999999) is False

    with lli.LedgerMutexLock(tmp_path / "ledger.jsonl"):
        ok_lock = lli.PIDFileLock(tmp_path / "ok.lock")
        assert (ok_lock.acquire(timeout_sec=0.0), ok_lock.acquired) == (True, True)
        ok_lock.release()

    assert lli.PIDFileLock(busy_p, stale_timeout_sec=30.0).acquire(timeout_sec=0.0) is False
    with pytest.raises(TimeoutError):
        with lli.PIDFileLock(busy_p, acquire_timeout_sec=0.0):
            assert busy_p.exists()
    stale_lock = lli.PIDFileLock(stale_p, stale_timeout_sec=1.0)
    assert stale_lock.acquire(timeout_sec=0.2) is True
    stale_lock.release()
    corrupt_lock = lli.PIDFileLock(corrupt_p, stale_timeout_sec=1.0)
    assert corrupt_lock.acquire(timeout_sec=0.2) is True
    corrupt_lock.release()


def test_c007_dag_wave_scheduler_kahn_coloring_and_errors() -> None:
    """Verifica C-007: Kahn wave scheduling, conflict graph coloring, get_ready_wave ed errori DAG."""
    from _internal.nk_common import dag_wave_scheduler as dws
    from schemas.dual_ledgers_models import TaskDAGNode

    n1 = TaskDAGNode.create("n1", "edit", "NK-Builder-Agent", declared_write_set=["a.py"])
    n2 = TaskDAGNode.create("n2", "edit", "NK-Builder-Agent", declared_write_set=["./A.py"])
    n3 = TaskDAGNode.create("n3", "audit", "NK-Security-Auditor")
    n4 = TaskDAGNode.create("n4", "edit", "NK-Builder-Agent", parent_ids=["n1"], lane_id="custom_l1", target_repo_root="Repo\\Sub/", declared_write_set=["b.py"])
    plan = dws.compute_parallel_waves([n1, n2, n3, n4], parent_lane_prefix="g0w", max_lanes=2)
    assert plan.total_tasks == 4
    assert len(plan.waves) == 2
    assert [t.task_id for t in plan.waves[0].tasks] == ["n1", "n3"]
    assert plan.waves[0].tasks[1].is_read_only is True
    ready_w = dws.get_ready_wave([n1, n2, n3, n4], completed_ids=(), running_ids=("n1",), max_lanes=1)
    assert [t.task_id for t in ready_w.tasks] == ["n3"]

    cyc_a = TaskDAGNode.create("ca", "op", "ag", parent_ids=["cb"])
    cyc_b = TaskDAGNode.create("cb", "op", "ag", parent_ids=["ca"])
    with pytest.raises(ValueError):
        dws.compute_parallel_waves([n1], max_lanes=0)
    with pytest.raises(ValueError):
        dws.get_ready_wave([n1], (), (), max_lanes=0)
    with pytest.raises(ValueError):
        dws.compute_parallel_waves([n1, n1])
    with pytest.raises(ValueError):
        dws.compute_parallel_waves([TaskDAGNode.create("x", "op", "ag", parent_ids=["missing"])])
    with pytest.raises(ValueError):
        dws.compute_parallel_waves([cyc_a, cyc_b])


def test_c009_parallel_cli_ops_gc_and_discover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Protegge lane attive live/lease/PID corrotti in GC e discovery write-set."""
    from _internal.nk_common import parallel_cli_ops as pco
    from _internal.nk_common.lane_registry import register_lane

    par_dir = tmp_path / "par_d3b"
    par_dir.mkdir(parents=True)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_dir))
    old_ts, future_ts = time.time() - 7200.0, time.time() + 3600.0
    cases = {
        "live_active_lane": ("lane_registry.json", json.dumps({"lanes": {"l_live": {"active": True, "expires_at": future_ts, "claim_expires_at": future_ts}}})),
        "expired_active_lane": ("lane_registry.json", json.dumps({"lanes": {"l1": {"active": True, "expires_at": 1.0}}})),
        "corrupt_pid_q": ("commit_train_queue.json", json.dumps({"items": [{"lane_id": "lx", "pid": "bad_pid"}]})),
        "inactive_lane": ("lane_registry.json", json.dumps({"lanes": {"l2": {"active": False, "expires_at": 1.0}}})),
        "dead_pid_q": ("commit_train_queue.json", json.dumps({"items": [{"lane_id": "ly", "pid": 99999999}]})),
    }
    for name, (fname, body) in cases.items():
        d = par_dir / name
        d.mkdir(parents=True)
        (d / fname).write_text(body, encoding="utf-8")
        os.utime(d, (old_ts, old_ts))
    gc_res = pco.gc_stale_nk_parallel_dirs(max_age_hours=1.0)
    assert sorted(gc_res["removed"]) == ["dead_pid_q", "expired_active_lane", "inactive_lane"]
    assert {"live_active_lane", "corrupt_pid_q"}.issubset(set(gc_res["skipped"]))
    dirs_ok = ((par_dir / "live_active_lane").is_dir(), (par_dir / "corrupt_pid_q").is_dir(), (par_dir / "expired_active_lane").exists())
    assert dirs_ok == (True, True, False)

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "missing_par_gc"))
    res_miss = pco.gc_stale_nk_parallel_dirs(max_age_hours=1.0)
    assert (res_miss["removed"], res_miss["skipped"], res_miss["removed_count"]) == ([], [], 0)

    par_gc = tmp_path / "par_gc_real"
    par_gc.mkdir(parents=True)
    fresh_d, keep_d, stale_d = par_gc / "fresh_dir", par_gc / "keep_lane", par_gc / "stale_old"
    for d in (fresh_d, keep_d, stale_d):
        d.mkdir()
    os.utime(keep_d, (old_ts, old_ts))
    os.utime(stale_d, (old_ts, old_ts))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_gc))
    monkeypatch.setattr(pco, "list_active_leases", lambda prune_dead=True: [{"lane_id": "keep_lane", "repo_root": str(tmp_path), "pid": os.getpid()}])
    res_gc = pco.gc_stale_nk_parallel_dirs(max_age_hours=1.0)
    assert ("fresh_dir" in res_gc["skipped"], "keep_lane" in res_gc["skipped"], "stale_old" in res_gc["removed"], not stale_d.exists()) == (True, True, True, True)

    repo, repo2 = tmp_path / "repo_disc", tmp_path / "repo_reg_only"
    lane_d = repo / ".staging" / "lanes" / "lane_disc"
    (lane_d / "scripts" / "__pycache__").mkdir(parents=True)
    (lane_d / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (lane_d / "scripts" / ".gitkeep").write_text("", encoding="utf-8")
    (lane_d / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"0")
    assert pco._discover_staged_lanes_write_sets(repo).get("lane_disc") == ["scripts/ok.py"]
    (repo2 / ".staging").mkdir(parents=True)
    register_lane(repo2, "lane_reg", "cid_reg_1234", declared_write_set=["scripts/reg.py"])
    assert pco._discover_staged_lanes_write_sets(repo2) == {"lane_reg": ["scripts/reg.py"]}


def _make_phantom_audit_ws(tmp_path: Path) -> Path:
    from schemas.test_grid_contracts import CANONICAL_GRID_IDS

    ws = tmp_path / "phantom_audit_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    contracts, grids, cid_num = [], {}, 1
    for gid in CANONICAL_GRID_IDS:
        f_rel = "tests/test_g0_p0_fast.py" if gid == "G0" else f"tests/test_{gid.lower()}_fast.py"
        i_rel = f"tests/test_{gid.lower()}_integration.py"
        c_tags = [f"C-{cid_num + k:03d}" for k in range(5)]
        for c_id in c_tags:
            tgt = "scripts/ghost_mod.py" if c_id == "C-011" else "scripts/ok.py"
            contracts.append({"contract_id": c_id, "grid_id": gid, "title": f"Contract {c_id}", "target_scripts": [tgt], "tier": "L1", "p0_pinned": gid == "G0"})
        cid_num += 5
        grids[gid] = {"grid_id": gid, "name": f"Grid {gid}", "cap_per_grid": 150, "script_globs": ["scripts/**"], "fast_files": [f_rel], "integration_files": [i_rel], "stress_files": [], "fail_closed_full_grid": gid == "G0"}
        (ws / f_rel).write_text(f'"""{" ".join(c_tags)}"""\n' + "\n".join(f"def test_{gid.lower()}_{idx}():\n    assert True\n" for idx in range(5)), encoding="utf-8")
        (ws / i_rel).write_text("", encoding="utf-8")
    man_p = ws / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    man_p.parent.mkdir(parents=True, exist_ok=True)
    man_p.write_text(json.dumps({"schema_version": "5.0.0-GRID7", "always_on_p0_file": "tests/test_g0_p0_fast.py", "canonical_preserve_files": ["a", "b", "c", "d"], "fail_closed_triggers": ["pytest.ini", "scripts/ok.py", "pytest.ini", "scripts/ok.py", "nk_tracking/ghost_lock.json"], "grids": grids, "contracts": contracts}), encoding="utf-8")
    return ws


def test_c010_grid_tia_rev_graph_hooks_and_phantom_audit(tmp_path: Path) -> None:
    """Verifica C-010: _REV_GRAPH_CACHE 16, non-.py, phantom audit, hooks.json, stress e import."""
    from _internal.nk_common import grid_tia as gt

    cache_ws = tmp_path / "cache_ws"
    (cache_ws / "scripts").mkdir(parents=True, exist_ok=True)
    (cache_ws / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
    saved = dict(gt._REV_GRAPH_CACHE)
    try:
        gt._REV_GRAPH_CACHE.clear()
        gt._REV_GRAPH_CACHE.update({(f"k_{i}", None, ()): ({}, []) for i in range(15)})
        gt._build_reverse_import_graph(cache_ws)
        assert (len(gt._REV_GRAPH_CACHE), ("k_0", None, ()) in gt._REV_GRAPH_CACHE) == (16, True)
    finally:
        gt._REV_GRAPH_CACHE.clear()
        gt._REV_GRAPH_CACHE.update(saved)

    manifest = gt.load_grid_manifest(WORKSPACE_ROOT)
    impacted_grids, reasons, unmapped = gt._collect_impact_reasons(manifest, ["tests/test_g1_notes.txt"], set())
    assert (impacted_grids, reasons, unmapped) == (set(), [], [])
    rep = gt.audit_grid_caps(_make_phantom_audit_ws(tmp_path))
    assert rep.passed is False
    assert "MISSING_TRIGGER_FILE:nk_tracking/ghost_lock.json" in rep.violations
    assert "MISSING_CONTRACT_TARGET:C-011:scripts/ghost_mod.py" in rep.violations

    mini_ws = _build_mini_tia_ws(tmp_path)
    plan_hooks = gt.select_grid_targets(mini_ws, [".agents/plugins/nk-gate/hooks.json"], tier="T1")
    plan_stress = gt.select_grid_targets(mini_ws, ["tests/stress/test_g1_stress.py"], tier="T1")
    assert plan_hooks.mode == "FULL_GRID"
    assert "FAIL_CLOSED_TRIGGER:.agents/plugins/nk-gate/hooks.json" in plan_hooks.fail_closed_reasons
    assert (plan_stress.mode, "G1" in plan_stress.impacted_grids) == ("GRID_SELECTIVE", True)

    pkg_g1, pkg_g0 = mini_ws / "scripts/_internal/win32_2pc_engine", mini_ws / "scripts/_internal/nk_common"
    pkg_g1.mkdir(parents=True, exist_ok=True)
    pkg_g0.mkdir(parents=True, exist_ok=True)
    for p in (pkg_g1 / "__init__.py", pkg_g0 / "__init__.py", pkg_g1 / "wal.py", pkg_g0 / "paths.py", pkg_g0 / "grid_tia.py"):
        p.write_text("X = 1\n", encoding="utf-8")
    (pkg_g1 / "engine.py").write_text('from . import wal\nfrom _internal.nk_common import paths\n_LAZY_EXPORT_MAP: dict[str, str] = {"G": "_internal.nk_common.grid_tia"}\n', encoding="utf-8")
    gt._REV_GRAPH_CACHE.clear()
    rev, errs = gt._build_reverse_import_graph(mini_ws)
    assert errs == []
    assert all("scripts/_internal/win32_2pc_engine/engine.py" in rev.get(k, set()) for k in ("scripts/_internal/win32_2pc_engine/wal.py", "scripts/_internal/nk_common/paths.py", "scripts/_internal/nk_common/grid_tia.py"))


def test_w1_lane_registry_lifecycle_ttl_ro_and_hmac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Verifica lifecycle lane_registry, RO, separazione claim_ttl vs lease_ttl e verify_hmac=True."""
    from _internal.nk_common import commit_train_store as cts, lane_registry as lr

    par_ro = tmp_path / "par_ro_lr"
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_ro))
    repo = tmp_path / "repo_lr_w1"
    repo.mkdir()
    assert lr.verify_lane_access(repo, "l_miss", "cid_owner_1") == (False, "lane_not_registered")
    assert (lr.list_active_lanes(repo), lr.release_lane(repo, "l_miss", "cid_owner_1"), par_ro.exists()) == ({}, False, False)

    reg = lr.register_lane(repo, "g0_lane", "cid_owner", claim_ttl_sec=20.0, base_repo_seq=1, declared_write_set=["tests/a.py"])
    claimed = lr.claim_lane(repo, "g0_lane", "cid_child", reg["claim_secret"], parent_cid="cid_owner")
    lc_chk = (
        claimed["claimed_by"],
        lr.verify_lane_access(repo, "g0_lane", "cid_child"),
        lr.verify_lane_access(repo, "g0_lane", "cid_stranger"),
        lr.verify_lane_access(repo, "bad lane!", "cid_owner"),
        lr.refresh_lane_claim(repo, "g0_lane", "cid_owner")["last_heartbeat_by"],
        lr.list_active_lanes(repo, redact_owner=True)["g0_lane"]["owner_cid"],
    )
    assert lc_chk == ("cid_child", (True, "authorized_child"), (False, "foreign_cid_denied"), (False, "invalid_lane_id"), "cid_owner", "<redacted>")
    with pytest.raises(ValueError):
        lr.register_lane(repo, "g0_lane2", "cid_owner", claim_ttl_sec=99.0, base_repo_seq=1)
    with pytest.raises(PermissionError):
        lr.register_lane(repo, "g0_lane", "cid_other", base_repo_seq=1)
    assert lr.release_lane(repo, "g0_lane", "cid_owner") is True

    now_box = [1_750_000_000.0]
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])
    reg_ttl = lr.register_lane(repo, "l_ttl", "cid_owner_1", claim_ttl_sec=10.0, lease_ttl_sec=1800.0, base_repo_seq=0)
    now_box[0] += 15.0
    with pytest.raises(TimeoutError, match="Claim TTL"):
        lr.claim_lane(repo, "l_ttl", "cid_child_late", reg_ttl["claim_secret"])
    assert lr.verify_lane_access(repo, "l_ttl", "cid_owner_1") == (True, "owner")
    ref_rec = lr.refresh_lane_claim(repo, "l_ttl", "cid_owner_1", lease_ttl_sec=60.0)
    now_box[0] += 65.0
    ttl_chk = (ref_rec["lease_expires_at"] == (now_box[0] - 65.0) + 60.0, lr.verify_lane_access(repo, "l_ttl", "cid_owner_1"), lr.list_active_lanes(repo))
    assert ttl_chk == (True, (False, "lane_expired"), {})
    lr.register_lane(repo, "l_ttl", "cid_owner_2", claim_ttl_sec=10.0, lease_ttl_sec=60.0, base_repo_seq=0)
    assert (lr.release_lane(repo, "l_ttl", "cid_owner_2"), lr.resolve_lane_registry_path(repo, create_dir=False).parent.exists()) == (True, False)

    key_p = tmp_path / "ct_hmac.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))
    cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l_ok", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    head_p = cts.resolve_commit_train_paths(repo)[1]
    head_p.write_text(json.dumps({**json.loads(head_p.read_text(encoding="utf-8")), "hmac_sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(ValueError, match="HMAC"):
        lr.register_lane(repo, "l_hmac", "cid_owner_1")


def test_w1_worker_budget_cap12_and_lane_leases_reparse_mutex(tmp_path: Path) -> None:
    """[C-009] Verifica worker_budget cap 12/slots=12 e lane_leases path-scoped mutex + reparse guard."""
    from _internal.nk_common import lane_leases as ll, worker_budget as wb

    assert wb.compute_fair_worker_budget(4, 1, cap=12) == 4
    assert wb.compute_fair_worker_budget(20, 1, cap=12) == 12
    assert wb.compute_fair_worker_budget(4, 12, cap=12) == 1
    wb_path = tmp_path / "wb_custom.json"
    with wb.WorkerBudgetSlot(4, budget_path=wb_path) as slot:
        assert slot.workers == 4
        assert slot._mutex_name.startswith("Local\\NK_WorkerBudget_")
        assert wb_path.is_file()

    reg_a = tmp_path / "leases_a.json"
    assert ll._leases_mutex_name(reg_a, reg_a).startswith("Local\\NK_RuntimeLeases_")
    assert ll._leases_mutex_name(reg_a, None) == ll._LEASES_MUTEX_NAME
    ll.register_runtime_lease(tmp_path, lane_id="la", registry_path=reg_a)
    assert len(ll.list_active_leases(tmp_path, registry_path=reg_a)) == 1

    outside = tmp_path / "out_lease"
    junc = tmp_path / "junc_lease"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            ll.list_active_leases(registry_path=junc / "leases.json")
    finally:
        _rm_reparse_dir(junc)


def test_w1_commit_train_store_fast_path_chain_and_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Verifica fast-path O(1), torn-tail recovery, chain validation e crash head repair."""
    from _internal.nk_common import commit_train_store as cts

    repo = tmp_path / "repo_ct_w1"
    repo.mkdir()
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(tmp_path / "ct_w1.key"))
    cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    cts.append_commit_train_entry(repo, batch_id="b2", lane_id="l1", milestone="W1", committed_files=["b.py"], deleted_files=[], staging_manifest_sha256="b" * 64)

    orig_loader = cts._load_history_entries_unlocked
    monkeypatch.setattr(cts, "_load_history_entries_unlocked", lambda *_a, **_kw: _raise_exc(AssertionError, "full scan called"))
    assert cts.read_commit_train_head(repo)["seq"] == 2
    monkeypatch.setattr(cts, "_load_history_entries_unlocked", orig_loader)

    hist_p = cts.resolve_commit_train_paths(repo)[2]
    with open(hist_p, "a", encoding="utf-8", newline="\n") as fh:
        fh.write('{"seq":3,"broken_torn')
    assert (cts.read_commit_train_head(repo)["seq"], cts.verify_commit_train_chain(repo)[0]) == (2, False)

    assert cts.casefold_win32_rel("././Scripts\\A.py") == "scripts/a.py"
    key = b"secret_key_for_test_0123456789ab"
    e1 = {"seq": 1, "repo_hash12": "r12", "prev_hash": cts.GENESIS_HASH, "batch_id": "b1", "lane_id": "l1", "timestamp_utc": 100.0}
    e1["record_hash"] = cts.compute_entry_record_hash(e1)
    e1["hmac_sha256"] = cts.sign_commit_train_payload(e1, key)
    assert cts._validate_chain_entries([e1], key, expected_repo_hash12="r12") == []
    bad = {**e1, "seq": 9, "repo_hash12": "bad", "prev_hash": "1" * 64, "record_hash": "2" * 64, "hmac_sha256": "3" * 64}
    assert len(cts._validate_chain_entries([bad], key, expected_repo_hash12="r12")) == 5

    head_p = tmp_path / "head.json"
    assert cts._head_needs_crash_repair("r12", head_p, 1, key) is True
    repaired = cts._maybe_repair_head_unlocked("r12", head_p, [e1], key)
    assert (repaired is not None, (repaired or {}).get("seq"), cts.verify_commit_train_signature(repaired, key)) == (True, 1, True)


def test_c001_win32_proc_matches_ws_scan_and_target_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-001] Copre _matches_workspace_paths, _parse_scan_line_pairs, _call_target_fn e is_target_workspace_process."""
    from _internal.safe_cleanup_dev_servers import win32_proc as wp

    ws = tmp_path / "ws_proc"
    ws.mkdir()
    ws_s = str(ws.resolve())
    assert wp._matches_workspace_paths("notepad.exe", "notepad", ws_s, "", ws) is False
    assert wp._matches_workspace_paths("python.exe", f"python {ws_s.lower()}/app.py", "", "", ws, strict_scope=True) is True
    assert wp._matches_workspace_paths("python.exe", "python /other/app.py", "/other", "", ws, strict_scope=True) is False
    assert wp._parse_scan_line_pairs("  TCP    127.0.0.1:8000   0.0.0.0:0   LISTENING   4321") == [(8000, 4321)]
    assert wp._parse_scan_line_pairs("  TCP    127.0.0.1:bad   0.0.0.0:0   LISTENING   4321") == []
    assert wp._parse_scan_line_pairs('LISTEN 0 128 [::1]:8080 [::]:* users:(("python",pid=99,fd=3))') == [(8080, 99)]
    assert wp._parse_scan_line_pairs("LISTEN 0 128 *:bad *:*") == []
    assert wp._call_target_fn(lambda pid, _ws: pid == 5, 5, ws, True) is True

    assert wp.is_target_workspace_process(0, ws) is False
    assert wp.is_target_workspace_process(os.getpid(), ws) is False
    monkeypatch.setattr(wp, "_HAS_PSUTIL", False)
    monkeypatch.setattr(wp, "psutil", None)
    monkeypatch.setattr(wp.sys, "platform", "win32")
    tok = wp._CIM_BATCH_CACHE.set({12345: ("python.exe", f"python {ws}/srv.py", str(ws / "python.exe"))})
    try:
        assert wp.is_target_workspace_process(12345, ws, strict_scope=True) is True
        assert wp.is_target_workspace_process(99999, ws, strict_scope=True) is False
    finally:
        wp._CIM_BATCH_CACHE.reset(tok)

    fake_proc = SimpleNamespace(name=lambda: "uvicorn", cmdline=lambda: ["uvicorn", "app:app"], cwd=lambda: str(ws))
    monkeypatch.setattr(wp, "_HAS_PSUTIL", True)
    monkeypatch.setattr(wp, "psutil", SimpleNamespace(Process=lambda _p: fake_proc))
    assert wp.is_target_workspace_process(4242, ws, strict_scope=True) is True


def test_c002_cleanup_cli_filters_collect_and_lease_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-002] Copre _port_in_filter, _collect_psutil_pids, _execute_cleanup_plan e _lease_op_list."""
    from _internal.safe_cleanup_dev_servers import cleanup_cli as cc

    assert cc._port_in_filter(8000, None, {8000}) is True
    assert cc._port_in_filter(8000, (3000, 9000), None) is True
    assert cc._port_in_filter(8000, None, None) is False
    assert cc._resolve_effective_strict(None, None, True) is True
    assert cc._resolve_effective_strict(tmp_path, None, None) is True
    assert cc._resolve_effective_strict(None, None, None) is False

    c_ok = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000), pid=777)
    c_skip = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000), pid=888)
    ps_stub = SimpleNamespace(CONN_LISTEN="LISTEN", net_connections=lambda kind="inet": [c_ok, c_skip])
    assert cc._collect_psutil_pids(ps_stub, lambda pid, _w, strict_scope=False: pid == 777, tmp_path, True, None, {8000}, leased_pids={888}) == {777}

    monkeypatch.setattr(cc, "get_active_leased_pids_and_ports", lambda *_a, **_k: ({111}, {8080}))
    monkeypatch.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {111, 222})
    monkeypatch.setattr(cc, "kill_pid_tree", lambda _p: True)
    monkeypatch.setattr(cc.time, "sleep", lambda _s: None)
    ports, to_kill, sk_pids, sk_ports, term = cc._execute_cleanup_plan(tmp_path, "8000,8080", "la", True, False)
    assert (ports, to_kill, sk_pids, sk_ports, term) == ([8000, 8080], {222}, [111], [8080], [222])

    monkeypatch.setattr(cc, "list_active_leases", lambda *_a, **_k: [{"lane_id": "LA"}, {"lane_id": "LB"}])
    assert cc._lease_op_list(SimpleNamespace(workspace_root=str(tmp_path), lane_id="la"), tmp_path)["count"] == 1


def test_c003_pytest_parallel_coverage_flags_and_async_detect(tmp_path: Path) -> None:
    """[C-003][C-009] Copre resolve_coverage_source, disqualifying args, _expand_single_target, strip_junitxml e async detect."""
    from _internal.nk_common import pytest_parallel as pp

    ext = tmp_path / "ext"
    (ext / "src_app").mkdir(parents=True)
    assert pp.resolve_coverage_source(ext) == "src_app"
    hub = tmp_path / "hub"
    (hub / ".agents" / "skills").mkdir(parents=True)
    (hub / "scripts").mkdir(parents=True)
    assert pp.resolve_coverage_source(hub) == "scripts"

    assert pp._has_disqualifying_shard_args(["tests/a.py::test_x"], [], {}) is True
    assert pp._has_disqualifying_shard_args(["tests"], ["--maxfail=1"], {}) is True
    assert pp._has_disqualifying_shard_args(["tests"], [], {"NK_PYTEST_WORKERS": "1"}) is True
    assert pp.strip_junitxml_args(["-q", "--junitxml", "a.xml", "--junitxml=b.xml", "-x"]) == ["-q", "-x"]

    (hub / "tests").mkdir()
    for idx in range(4):
        (hub / "tests" / f"test_s{idx}.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    assert len(pp._expand_single_target("tests", hub)) == 4
    assert pp._expand_single_target("../outside.py", hub) == []
    assert len(pp.should_use_parallel_shards(["tests"], ["-q"], hub, {})) == 4

    m_asy, m_any = "async" + "io", "any" + "io"
    ws_sync = tmp_path / "ws_sync"
    ws_sync.mkdir()
    (ws_sync / "pytest.ini").write_text("[pytest]\nmarkers = fast\n", encoding="utf-8")
    (ws_sync / "sample_test.py").write_text("def test_sync() -> None:\n    assert True\n", encoding="utf-8")
    assert pp.detect_async_pytest_needed(ws_sync, ["sample_test.py"]) is False
    ws_ini = tmp_path / "ws_ini"
    ws_ini.mkdir()
    (ws_ini / "pytest.ini").write_text(f"[pytest]\n{m_asy.upper()}_MODE = auto\n", encoding="utf-8")
    (ws_ini / "sample_test.py").write_text("def test_sync() -> None:\n    assert True\n", encoding="utf-8")
    assert pp.detect_async_pytest_needed(ws_ini, ["sample_test.py"]) is True
    (ws_sync / "coro_test.py").write_text(f"import pytest\n@pytest.mark.{m_asy}\nasync def test_a() -> None:\n    assert True\n", encoding="utf-8")
    assert pp.detect_async_pytest_needed(ws_sync, ["coro_test.py"]) is True
    abs_any = tmp_path / "abs_coro_test.py"
    abs_any.write_text(f"import pytest\npytestmark = pytest.mark.{m_any}\n", encoding="utf-8")
    assert pp.detect_async_pytest_needed(ws_sync, [str(abs_any)]) is True


def test_c003_pytest_parallel_xml_shards_and_timings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-003][C-009] Copre XML merge, shards, worker cap 6, spy skip env, timing store e LPT."""
    import xml.etree.ElementTree as ET
    from _internal.nk_common import pytest_parallel as pp

    x_ent, x_bad, x_ok = tmp_path / "ent.xml", tmp_path / "bad.xml", tmp_path / "ok.xml"
    x_ent.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    with pytest.raises(ValueError, match="ENTITY"):
        pp._extract_suites_from_xml(x_ent)
    x_bad.write_text("<broken", encoding="utf-8")
    x_ok.write_text('<testsuites><testsuite tests="2" failures="0" errors="0" skipped="1"><testcase classname="tests.test_a" time="0.01"/></testsuite></testsuites>', encoding="utf-8")
    dest = tmp_path / "out" / "merged.xml"
    assert (pp._extract_suites_from_xml(x_bad), pp.merge_junit_xml_files([x_ok], dest, 1.25) == dest, dest.is_file()) == ([], True, True)
    assert all(pp._aggregate_worker_outcomes(inp) == exp for inp, exp in (([], (5, False)), ([{"rc": 0, "timed_out": True}], (-1, True)), ([{"rc": 5}, {"rc": 0}], (0, False)), ([{"rc": 0}, {"rc": 2}], (2, False))))

    cmd = pp._build_worker_command(["tests/t.py"], tmp_path / "bt", tmp_path / "j.xml", ["-q"], True, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    monkeypatch.setattr(pp, "_run_single_worker", lambda idx, *_a, **_k: {"idx": idx, "rc": 0, "timed_out": False, "log": f"ok {idx}", "xml": x_ok})
    res = pp.run_parallel_pytest_shards(tmp_path, tmp_path, ["tests/test_a.py", "tests/test_b.py"], {}, ["-q"], 5.0, False, junit_xml_path=tmp_path / "junit.xml", log_file=tmp_path / "run.log", workers=2)
    par_chk = (pp.combine_worker_coverage(tmp_path / "empty", tmp_path, tmp_path / "cov.json"), {"-p", "--cov=scripts"}.issubset(cmd), pp._resolve_parallel_env({}, True)["PYTEST_DISABLE_PLUGIN_AUTOLOAD"], res["rc"], res["workers_used"], (tmp_path / "run.log").is_file())
    assert par_chk == (False, True, "1", 0, 2, True)

    spy = _SpyEnvMapping()
    assert (pp.resolve_worker_count(1, spy), spy.calls) == (1, 0)
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    assert pp.resolve_worker_count(10, {}) == 6

    monkeypatch.setenv("TEMP", str(tmp_path))
    suite = ET.fromstring('<testsuite><testcase classname="tests.test_a" time="0.25"/><testcase classname="tests.test_b" time="0.05"/></testsuite>')
    pp._save_timing_weights([suite], profile="fast", repo_key="rk1")
    tp_keys = (pp._timing_profile_key(["-m", "fast"], False), pp._timing_profile_key(["-m", "not stress"], False), pp._timing_profile_key(["-q"], True))
    timing_chk = (tp_keys, pp._normalize_timing_entries({"a": True, "b": 15.7, "c": "x"}), pp._load_timing_weights("fast", repo_key="rk1"), len(pp.partition_files_lpt(["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"], tmp_path, 2, profile="fast", repo_key="rk1")), pp.partition_files_lpt([], tmp_path, 2))
    assert timing_chk == (("fast", "t1_t2", "cov"), {"b": 15}, {"tests/test_a.py": 250, "tests/test_b.py": 50}, 2, [])

    cache_p = pp._timings_cache_path()
    cache_p.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_alive.py").write_text("x = 1\n", encoding="utf-8")
    cache_p.write_text(json.dumps({"nk_sandbox_dead:fast": {"tests/test_x.py": 10}, "alive_repo:fast": {"tests/test_alive.py": 20, "tests/test_dead.py": 99}}), encoding="utf-8")
    assert "nk_sandbox_dead:fast" in pp._read_timing_store()
    assert pp._load_timing_weights("fast", repo_key="alive_repo")["tests/test_alive.py"] == 20


def test_c004_platform_runner_normalize_tokenize_argv_and_env() -> None:
    """[C-004] Copre _normalize_python_command, _tokenize_command_no_shell, _prepare_argv_no_shell e env."""
    pr = load_nk_script_module("platform_runner")

    assert pr._normalize_python_command(["python", "a.py"]) == ["python", "-u", "a.py"]
    assert pr._normalize_python_command(["pytest", "-q"])[-3:] == ["-m", "pytest", "-q"]
    assert " -u " in pr._normalize_python_command("python script.py")
    assert " -u -m pytest" in pr._normalize_python_command("pytest tests/")
    assert pr._tokenize_command_no_shell('py "a \\"b\\"" \'c d\'') == ["py", 'a "b"', "c d"]

    for bad_cmd in ("echo\x00x", "echo hi & whoami", "echo $(id)", 'echo "unclosed'):
        with pytest.raises(ValueError):
            pr._tokenize_command_no_shell(bad_cmd)
    with pytest.raises(ValueError, match="vuoto"):
        pr._prepare_argv_no_shell("   ", {})
    with pytest.raises(ValueError, match="controllo"):
        pr._prepare_argv_no_shell(["bad\ncmd"], {})
    with pytest.raises(ValueError, match="Null byte"):
        pr._prepare_argv_no_shell([sys.executable, "arg\x00x"], {})
    with pytest.raises(ValueError, match=".bat/.cmd"):
        pr._prepare_argv_no_shell(["run.bat", "a&b"], {})

    env_rep = pr._build_subprocess_env({"CUSTOM_A": "1"}, replace_env=True)
    assert (env_rep["CUSTOM_A"], env_rep["PYTHONUTF8"]) == ("1", "1")
    assert (pr._decode_stream_output(b"abc"), pr._decode_stream_output(None)) == ("abc", "")


def test_c004_platform_runner_grid_safe_run_and_cli_stub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-004] Copre _resolve_grid_isolated_targets, safe_subprocess_run e _run_pytest_isolated_cli stub."""
    import subprocess
    from _internal.nk_common import isolated_test_runner as itr
    pr = load_nk_script_module("platform_runner")

    assert pr._resolve_grid_isolated_targets(SimpleNamespace(full_grid=False, grid_tier=None, targets=["tests/t.py"]), tmp_path, ()) == (("tests/t.py",), None)
    with pytest.raises(ValueError, match="-k/--deselect"):
        pr._resolve_grid_isolated_targets(SimpleNamespace(full_grid=False, grid_tier="T1"), tmp_path, ("-k", "foo"))

    class _FakePopen:
        pid = 0
        returncode = 0
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass
        def communicate(self, timeout: Any = None) -> tuple[str, str]:
            return "ok_out", ""

    monkeypatch.setattr(subprocess, "Popen", _FakePopen)
    assert pr.safe_subprocess_run([sys.executable, "-V"], timeout=1.0) == (0, "ok_out", "")
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: _raise_exc(FileNotFoundError, "no exe"))
    assert pr.safe_subprocess_run(["missing_exe"])[0] == 127

    stub_res = {"status": "PASS", "passed": 3, "failed": 0, "errors": 0, "skipped": 0, "deselected": 0, "duration_s": 0.1, "log_file": "x.log", "success": True, "exit_code": 0}
    monkeypatch.setattr(itr, "run_detached_pytest", lambda **_k: dict(stub_res))
    args_j = SimpleNamespace(workspace_root=str(tmp_path), pytest_args=None, full_grid=False, grid_tier=None, targets=["tests"], timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, json=True)
    assert pr._run_pytest_isolated_cli(args_j) == 0
    assert json.loads(capsys.readouterr().out)["passed"] == 3
    args_t = SimpleNamespace(**{**vars(args_j), "json": False})
    assert pr._run_pytest_isolated_cli(args_t) == 0
    assert "[NK-PYTEST-ISO]" in capsys.readouterr().out


def test_c006_transcript_io_strip_tail_and_extract(tmp_path: Path) -> None:
    """[C-006] Copre strip_antigravity_envelope, normalize_prompt_for_hash, read_transcript_tail_bytes e extract_last_user_input."""
    from _internal.nk_common import transcript_io as tio

    wrapped = "<SYSTEM_MESSAGE>meta</SYSTEM_MESSAGE>\n<USER_REQUEST>  ciao   mondo </USER_REQUEST>"
    assert tio.strip_antigravity_envelope(wrapped) == "ciao   mondo"
    assert tio.normalize_prompt_for_hash(wrapped) == "ciao mondo"
    assert tio.strip_antigravity_envelope("") == ""
    assert tio.read_transcript_tail_bytes(tmp_path / "missing.jsonl") == b""

    empty_f = tmp_path / "empty.jsonl"
    empty_f.write_bytes(b"")
    assert tio.read_transcript_tail_bytes(empty_f) == b""

    big_f = tmp_path / "big.jsonl"
    big_f.write_text("line_one\nline_two\nline_three\n", encoding="utf-8")
    assert b"line_three" in tio.read_transcript_tail_bytes(big_f, max_bytes=20)

    tp = tmp_path / "tp.jsonl"
    assert tio.extract_last_user_input(tp) is None
    lines = [
        json.dumps({"role": "user", "content": [{"text": "primo"}, "secondo"]}),
        "{broken_json",
        json.dumps({"source": "USER", "content": "<CONTEXT_SUMMARY>skip me"}),
        json.dumps({"type": "USER_INPUT", "content": {"text": "<USER_REQUEST>finale ok</USER_REQUEST>"}}),
    ]
    tp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert tio.extract_last_user_input(tp) == "finale ok"
    assert len(tio.wal_bucket_hash(tmp_path)) == 12


def test_c008_ast_exports_specs_map_dotted_and_reexports(tmp_path: Path) -> None:
    """[C-008] Copre _iter_module_level_statements, extract_lazy_export_specs/map, group_lazy_exports, dotted e reexports."""
    from _internal.nk_common import ast_exports as ae

    tree = ast.parse('_LAZY_EXPORT_MAP: dict = {"A": ("_internal.pkg.m", "OrigA"), "B": "_internal.pkg.m:OrigB", "Bad": ""}\n')
    src2 = (
        "import typing\nif typing.TYPE_CHECKING:\n    from _internal.skip import SkipCls\n"
        "if True:\n    A = 1\nelse:\n    B = 2\n"
        "try:\n    C = 3\nexcept Exception:\n    D = 4\nfinally:\n    E = 5\n"
        "async def _ctx():\n    pass\nwith open('f') as fh:\n    F = 6\n"
        "_LAZY_EXPORT_MAP: dict = {'S1': '_internal.m:Orig1', 'S2': ['_internal.m', ''], 'S3': '_internal.n', 'BadColon': ':Sym', 'BadEmpty': '', '': 'ignored', 123: '_internal.x'}\n"
    )
    tree2 = ast.parse(src2)
    stmts = ae._iter_module_level_statements(tree2)
    assert any(isinstance(s, ast.Assign) and getattr(s.targets[0], "id", "") == "E" for s in stmts)
    assert not any(isinstance(s, ast.ImportFrom) for s in stmts)
    for fn, arg_t, exp in (
        (ae.extract_lazy_export_specs, tree, {"A": ("_internal.pkg.m", "OrigA"), "B": ("_internal.pkg.m", "OrigB")}),
        (ae.extract_lazy_export_map, tree, {"A": "_internal.pkg.m", "B": "_internal.pkg.m"}),
        (ae.group_lazy_exports_by_module, tree, {"_internal.pkg.m": {"OrigA", "OrigB"}}),
        (ae.group_lazy_export_pairs_by_module, tree, {"_internal.pkg.m": [("OrigA", "A"), ("OrigB", "B")]}),
        (ae.extract_lazy_export_specs, tree2, {"S1": ("_internal.m", "Orig1"), "S2": ("_internal.m", "S2"), "S3": ("_internal.n", "S3")}),
        (ae.extract_lazy_export_map, tree2, {"S1": "_internal.m", "S2": "_internal.m", "S3": "_internal.n"}),
        (ae.group_lazy_exports_by_module, tree2, {"_internal.m": {"Orig1", "S2"}, "_internal.n": {"S3"}}),
        (ae.group_lazy_export_pairs_by_module, tree2, {"_internal.m": [("Orig1", "S1"), ("S2", "S2")], "_internal.n": [("S3", "S3")]}),
    ):
        assert fn(arg_t) == exp

    sc_dir = tmp_path / "scripts"
    pkg_d = sc_dir / "_internal" / "sub"
    pkg_d.mkdir(parents=True)
    (pkg_d / "__init__.py").write_text("", encoding="utf-8")
    (pkg_d / "target.py").write_text("X = 1\n", encoding="utf-8")
    assert ae.resolve_dotted_module_file("scripts._internal.sub.target", [sc_dir]) == (pkg_d / "target.py").resolve()
    assert ae.resolve_dotted_module_file(".target", [sc_dir], cur_dir=pkg_d) == (pkg_d / "target.py").resolve()
    assert ae.resolve_dotted_module_file("..missing", [sc_dir], cur_dir=sc_dir) is None

    stg_sc, prod_sc = tmp_path / "repo" / ".staging" / "scripts", tmp_path / "repo" / "scripts"
    (stg_sc / "_internal" / "p").mkdir(parents=True)
    (prod_sc / "_internal" / "p").mkdir(parents=True)
    (stg_sc / "_internal" / "p" / "m.py").write_text("class StgCls:\n    pass\n", encoding="utf-8")
    fac = stg_sc / "fac.py"
    fac.write_text("from _internal.p.m import *\n", encoding="utf-8")
    assert ae.resolve_scripts_search_roots(fac)[0].resolve() == stg_sc.resolve()
    assert ae.collect_exported_class_names(ast.parse(fac.read_text(encoding="utf-8")), fac) == ["StgCls"]


def test_c009_nvme_storage_guards_cloud_temp_and_mutex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Copre is_cloud_mount_path, is_temp_workspace, ensure_nvme_local_dir, reparse e FailClosedNamedMutex."""
    from _internal.nk_common import nvme_storage_guards as nsg

    assert nsg.is_cloud_mount_path("G:/Il mio Drive/Antigravity/NK_Hub") is True
    assert nsg.is_cloud_mount_path("C:/Users/demo/Google/DriveFS/x") is True
    assert nsg.is_cloud_mount_path("") is False
    assert nsg.is_temp_workspace(tmp_path) is True
    la_dir = tmp_path / "local_app"
    la_dir.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(la_dir))
    assert nsg.ensure_nvme_local_dir(tmp_path / "nvme_ok", "sub").is_dir()

    outside, junc = tmp_path / "out_nsg", tmp_path / "junc_nsg"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            nsg.ensure_nvme_local_dir(junc, "sub")
    finally:
        _rm_reparse_dir(junc)

    with nsg.FailClosedNamedMutex("Local\\NK_Test_G0_NSG", wait_ms=1000) as m_win:
        assert m_win._acquired is True
    assert m_win._acquired is False

    monkeypatch.setattr(nsg.sys, "platform", "linux")
    monkeypatch.setattr(nsg, "_fcntl", None)
    monkeypatch.setattr(nsg.tempfile, "gettempdir", lambda: str(tmp_path))
    m1 = nsg.FailClosedNamedMutex("Local\\NK_Test_Posix", wait_ms=500)
    with m1:
        with m1:
            assert m1._posix_depth == 2
        assert m1._posix_depth == 1
    assert m1._acquired is False


def test_c010_epistemic_firewall_patterns_redact_and_endpoints() -> None:
    """[C-010] Copre redact_pii_deterministic, _is_safe_host e _has_unguarded_live_endpoint."""
    from _internal.nk_common import epistemic_firewall_patterns as efp

    sample = (
        "-----BEGIN RSA PRIVATE KEY-----\nABC\n-----END RSA PRIVATE KEY-----\n"
        "postgres://user:pass123@db.internal:5432/app\n"
        "https://alice:pw99@api.real.org/v1\n"
        "Bearer tok_abcdef1234567890\n"
        "sk-proj-1234567890abcdefghij\n"
        "api_key='mySecret_99' mail=john@realcorp.io ok=test@example.com\n"
        "tel:+39 333 1234567 date=2026-11-28"
    )
    redacted, count = efp.redact_pii_deterministic(sample)
    assert count >= 7
    assert "[REDACTED_SECRET]" in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "test@example.com" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "2026-11-28" in redacted

    assert efp._is_safe_host("localhost") is True
    assert efp._is_safe_host("sub.example.com") is True
    assert efp._is_safe_host("evil\\host") is False
    assert efp._has_unguarded_live_endpoint("http://localhost:8000/health", True) is False
    assert efp._has_unguarded_live_endpoint("https://api.prod.io/v1/items", False) is True
    assert efp._has_unguarded_live_endpoint("postgres://prod-db.io/app", False) is True
    assert efp._has_unguarded_live_endpoint("https://user:pass@example.com/x", False) is True


@pytest.mark.fast
def test_g0_ahs_watchdog_standalone_cli_and_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-008] Copre AsyncHeartbeatSignaler watchdog loop, standalone, CLI --once/--max-beats e daemon interrupt."""
    ahs = load_nk_script_module("async_heartbeat_signaler")
    monkeypatch.setattr(ahs.tempfile, "gettempdir", lambda: str(tmp_path))
    sig = ahs.AsyncHeartbeatSignaler(step_name="loop_s", cadence_sec=0.1, watchdog_sec=5.0)
    assert sig.telemetry_file == tmp_path / "nk_diagnostics" / "heartbeat_stream.jsonl"

    now_v, calls = [1000.0], [0]
    monkeypatch.setattr(ahs.time, "time", lambda: now_v[0])
    sig.last_beat_time = 1000.0

    def _loop_sleep(_s: float) -> None:
        calls[0] += 1
        now_v[0] += 0.2 if calls[0] == 1 else 6.0
        if calls[0] >= 3:
            sig.running = False

    monkeypatch.setattr(ahs.time, "sleep", _loop_sleep)
    sig.running = True
    sig._run_loop()
    lines = [json.loads(ln)["status"] for ln in sig.telemetry_file.read_text(encoding="utf-8").splitlines()]
    assert ("PULSE_OK" in lines, any(s.startswith("WATCHDOG_ALERT_DUMP:") for s in lines)) == (True, True)

    sig.running = False
    sig.start()
    sig.stop()
    assert sig.thread is not None

    orig_emit = ahs.AsyncHeartbeatSignaler.emit_pulse
    monkeypatch.setattr(ahs.time, "sleep", lambda _s: None)
    monkeypatch.setattr(ahs.AsyncHeartbeatSignaler, "start", lambda self: setattr(self, "running", True))
    monkeypatch.setattr(ahs.AsyncHeartbeatSignaler, "stop", lambda self: setattr(self, "running", False))
    monkeypatch.setattr(ahs.AsyncHeartbeatSignaler, "reset_step", lambda self, n: (orig_emit(self, "S1"), orig_emit(self, "S2"), orig_emit(self, n)))
    assert ahs.run_standalone_test() == 0
    assert "Heartbeat Signaler test PASS" in capsys.readouterr().out
    assert call_script_main_captured(ahs, ["--once", "--json", "--task-id", "t1"])[0] == 0
    rc2, out2, _ = call_script_main_captured(ahs, ["--once", "--task-id", "t2"])
    assert (rc2, "Pulse #1 emitted" in out2) == (0, True)
    rc3, out3, _ = call_script_main_captured(ahs, ["--max-beats", "2", "--interval", "0.01", "--json"])
    assert (rc3, len(out3.strip().splitlines())) == (0, 2)

    dir_target = tmp_path / "is_dir"
    dir_target.mkdir()
    assert ahs.AsyncHeartbeatSignaler(step_name="err", telemetry_file=dir_target).emit_pulse("ALIVE")["pulse_index"] == 1
    monkeypatch.setattr(ahs.time, "sleep", lambda _s: _raise_exc(KeyboardInterrupt))
    rc_k, out_k, _ = call_script_main_captured(ahs, ["--task-id", "daemon_t"])
    assert (rc_k, "Heartbeat stopped." in out_k) == (0, True)


@pytest.mark.fast
def test_g0_w4_consolidated_helpers_and_lane_record(tmp_path: Path) -> None:
    """[C-009] Verifica helper consolidati in nk_common e get_lane_record con redazione."""
    from _internal.nk_common import (
        facade_boot as fb,
        io as nk_io,
        lane_registry as lr,
        win32_atomic_replace as war,
        win32_mutex as wm,
    )

    p_bin = tmp_path / "strict.bin"
    nk_io.atomic_write_bytes_strict(p_bin, b"abc")
    p_json = tmp_path / "ok.json"
    nk_io.atomic_write_text_strict(p_json, '{"k": 1}')
    p_arr = tmp_path / "arr.json"
    p_arr.write_text("[1, 2]", encoding="utf-8")
    assert p_bin.read_bytes() == b"abc"
    assert nk_io.read_json_safe(p_json, require_dict=True) == {"k": 1}
    assert nk_io.read_json_safe(p_arr, require_dict=True) is None
    assert nk_io.read_json_safe(tmp_path / "missing.json") is None

    wm.clear_win32_last_error()
    assert isinstance(wm.get_win32_last_error(), int)

    src_r, dst_r = tmp_path / "src_w4.txt", tmp_path / "dst_w4.txt"
    src_r.write_text("NEW_W4", encoding="utf-8")
    dst_r.write_text("OLD_W4", encoding="utf-8")
    war.win32_atomic_replace_file(src_r, dst_r, max_retries=1)
    assert dst_r.read_text(encoding="utf-8") == "NEW_W4"

    reg: list[Any] = []
    stub = SimpleNamespace(val=1)
    fb.register_facade_ref(reg, stub)
    fb.register_facade_ref(reg, stub)
    assert len(reg) == 1
    assert stub in fb.iter_registered_facades((), registry=reg)
    fb.sync_facade_attr((), "val", 42, registry=reg)
    assert fb.resolve_registered_facade_attr((), "val", registry=reg) == 42

    repo = tmp_path / "repo_lr_g0w4"
    (repo / ".staging").mkdir(parents=True)
    lr.register_lane(repo, "w4_rec", "cid_w4_owner", base_repo_seq=5)
    try:
        rec = lr.get_lane_record(repo, "w4_rec", redact_owner=True)
        assert rec is not None and rec["base_repo_seq"] == 5 and rec["owner_cid"] == "<redacted>"
        assert lr.get_lane_record(repo, "w4_missing") is None
    finally:
        lr.release_lane(repo, "w4_rec", None, force=True)


@pytest.mark.fast
def test_wd0_nk_common_security_and_io(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-005][C-009] Verifica report_signing, fail-closed mutex, POSIX flock, paths e oracle_lock."""
    from _internal.nk_common import commit_train_store as cts, io as nk_io, nvme_storage_guards as nsg, oracle_lock as ol, paths as nk_paths, report_signing as rs, win32_mutex as wm

    repo = tmp_path / "repo_wd0"
    repo.mkdir()
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(tmp_path / "ct_wd0.key"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "rep_sig.key"))
    assert cts.has_commit_train_store(repo) is False
    cts.append_commit_train_entry(repo, batch_id="b_wd0", lane_id="l_wd0", milestone="W_D0", committed_files=["x.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    assert cts.has_commit_train_store(repo) is True

    stg_sha = "c" * 64
    signed = rs.sign_report_payload("dast", {"passed": True}, repo, stg_sha, issued_at=1_750_000_000.0)
    assert rs.verify_report_payload("dast", signed, repo, stg_sha, now_ts=1_750_000_010.0) == (True, "ok")
    for dom, tgt, stg, rep, ts_v, err in (
        ("sast", repo, stg_sha, signed, 1_750_000_010.0, "domain_mismatch"), ("bad", repo, stg_sha, signed, 1_750_000_010.0, "invalid_domain"),
        ("dast", tmp_path / "x", stg_sha, signed, 1_750_000_010.0, "repo_hash12_mismatch"), ("dast", repo, "d" * 64, signed, 1_750_000_010.0, "staging_manifest_mismatch"),
        ("dast", repo, stg_sha, signed, 1_750_005_000.0, "expired_report"), ("dast", repo, stg_sha, signed, 1_749_999_000.0, "future_issued_at"),
        ("dast", repo, stg_sha, {**signed, "passed": False}, 1_750_000_010.0, "hmac_mismatch"), ("dast", repo, stg_sha, {}, 1_750_000_010.0, "missing_report_signature"),
    ):
        assert rs.verify_report_payload(dom, rep, tgt, stg, now_ts=ts_v) == (False, err)

    with monkeypatch.context() as mp:
        seen_names: List[str] = []
        mp.setattr(wm.sys, "platform", "win32")
        mp.setattr(wm, "get_win32_last_error", lambda: wm.ERROR_ACCESS_DENIED)
        assert wm.create_or_open_named_mutex("Global\\NK_DeniedTest", k32=SimpleNamespace(CreateMutexW=lambda _s, _o, n: seen_names.append(n) or 0)) == (None, False, "create_mutex_failed:5")
        assert seen_names == ["Global\\NK_DeniedTest"]
        mp.setattr(nsg.sys, "platform", "linux")
        mp.setattr(nsg, "_fcntl", None)
        mp.setattr(nsg.tempfile, "gettempdir", lambda: str(tmp_path))
        with nsg.FailClosedNamedMutex("Local\\NK_Posix_WD0", wait_ms=500):
            assert (tmp_path / "nk_2pc_posix_locks").is_dir()

    lane_s = tmp_path / "ws_stg/.staging/lanes/la/scripts/demo.py"
    lane_s.parent.mkdir(parents=True)
    lane_s.write_text("x = 1\n", encoding="utf-8")
    assert Path(nk_paths.resolve_workspace_root(str(lane_s))) == (tmp_path / "ws_stg").resolve()
    assert nk_paths.resolve_external_project_root("%UNEXPANDED_NK_VAR%/Locale/App") is None
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", "%UNEXPANDED_NK_HOOKS%")
    with pytest.raises(ValueError, match="non espansa"):
        nk_paths.get_hooks_temp_dir_common(create=False)
    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setattr(nk_io.os, "name", "nt")
    assert str(nk_io.win_long_path(Path("dir_" + ("a" * 245) + "/file.txt"))).startswith("\\\\?\\")

    lock_root, lock_p = tmp_path / "ol_rel", tmp_path / "oracle_wd0.json"
    (lock_root / "sub").mkdir(parents=True)
    (lock_root / "sub" / "f.py").write_text("X = 1\n", encoding="utf-8")
    assert ol.write_oracle_lock_manifest(lock_p, lock_root, ol.scan_directory_lf_hashes(lock_root))["passed"] is True
    assert json.loads(lock_p.read_text(encoding="utf-8"))["target"] == "ol_rel"
    outside, junc_ol = tmp_path / "out_ol", lock_root / "junc_in_lock"
    _mk_reparse_dir(junc_ol, outside)
    try:
        with pytest.raises(ValueError, match="reparse"):
            ol.scan_directory_lf_hashes(lock_root)
    finally:
        _rm_reparse_dir(junc_ol)


_BUILDER_STRIPPED_MANIFEST_PATHS = frozenset({
    "tests/evals/skill_golden_eval_set.json",
    "nk_tracking/oracle_lock.json",
    "nk_tracking/oracle_lock_holdout.json",
    "nk_tracking/governance_lock.json",
    "nk_tracking/tensor_rsi_lock.json",
})


def _assert_grid_manifest_paths_valid(gm: Any, ws_root: Path) -> None:
    missing = gm.validate_paths_exist(ws_root)
    if ws_root.name.startswith("nk_sandbox_"):
        assert set(missing).issubset(_BUILDER_STRIPPED_MANIFEST_PATHS)
    else:
        assert missing == []


@pytest.mark.fast
def test_wd0_schemas_ex19_and_grid_contracts(tmp_path: Path) -> None:
    """[C-007] Verifica EX-19: zero _internal in schemas, dashboard_node str|int, manifest/shards live, bounds e frozen."""
    import schemas

    cat_mod = load_script_by_relpath("nk_catalog_contracts", "scripts/schemas/nk_catalog_contracts.py")
    cat_src = Path(cat_mod.__file__).read_text(encoding="utf-8")
    assert "TestGridManifestV1" in schemas.__all__ and "from _internal" not in cat_src
    assert schemas.SkillFrontmatterContract(name="NK-Orchestrator", description="Ok", domain_id="DOM-01", dashboard_node="Hub").dashboard_node == "Hub"
    assert schemas.SkillFrontmatterContract(name="NK-Id", description="Ok", domain_id="DOM-02", dashboard_node=0).dashboard_node == 0
    for bad_dn in (True, -1, "   "):
        with pytest.raises(ValidationError):
            schemas.SkillFrontmatterContract(name="NK-Bad", description="No", domain_id="DOM-01", dashboard_node=bad_dn)
    reg_man = json.loads((WORKSPACE_ROOT / "nk_genome/nk_registry_manifest.json").read_text(encoding="utf-8"))
    assert schemas.RegistryManifestContract.model_validate(reg_man).version == "1.0.0-Generation"
    for sh_name in ("DOM-00.json", "DOM-01.json", "DOM-06.json"):
        assert schemas.DomainShardContract.model_validate(json.loads((WORKSPACE_ROOT / "nk_genome/shards" / sh_name).read_text(encoding="utf-8"))).domain_id == sh_name[:-5]
    for bad_sh in ({"domain_id": "DOM-00"}, {"domain_id": "DOM-06"}, {"domain_id": "DOM-01"}):
        with pytest.raises(ValidationError):
            schemas.DomainShardContract.model_validate(bad_sh)
    gm = schemas.TestGridManifestV1.model_validate_json((WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json").read_text(encoding="utf-8"))
    _assert_grid_manifest_paths_valid(gm, WORKSPACE_ROOT)
    assert "pytest.ini" in gm.validate_paths_exist(tmp_path)
    with pytest.raises(ValidationError):
        schemas.ContractSpec(contract_id="C-099", grid_id="G0", title="Traversal test", target_scripts=("../evil.py",))
    with pytest.raises(ValidationError):
        schemas.NKHandoffEnvelopeV2.model_validate({"steps": -1})
    node_ro = schemas.TaskDAGNode.create("n_ro", "op", "ag")
    with pytest.raises(ValidationError):
        node_ro.status = "COMPLETED"
    with pytest.raises(ValidationError):
        schemas.ProgressEvent(event_id="e1", task_id="t1", step_index=0, event_type="STARTED", details={"x": float("nan")})


@pytest.mark.fast
def test_g0_fast_paths_proget_and_device_prefix() -> None:
    """[C-001][C-006] Copre paths e transcript_io pure in-memory."""
    from _internal.nk_common import paths as p, transcript_io as tio

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_PROGET_ROOT", "")
        checks_p = [
            (p._strip_win32_device_prefix('"\\\\?\\UNC\\srv\\share\\a.py"'), "\\\\srv\\share\\a.py"),
            (p._strip_win32_device_prefix("//./C:/ws/a.py"), "C:/ws/a.py"),
            (p.normalize_rel_path('"././scripts\\a.py"'), "scripts/a.py"),
            (p.normalize_rel_path(""), ""),
            (p.strip_rel_dot_prefix("././.agents/AGENTS.md"), ".agents/AGENTS.md"),
            (p.strip_rel_dot_prefix("/"), ""),
            (p.resolve_scripts_dir("C:/x/a.py").endswith("x"), True),
            (p.resolve_workspace_root("C:/d/x/a.py").endswith("d"), True),
            (p.resolve_external_project_root(""), None),
            (p.resolve_external_project_root("C:/%UNEXP%/a.py"), None),
            (p.resolve_external_project_root("C:/ws/NK_External_Projects/.staging/a.py"), None),
            (p.resolve_external_project_root("C:/ws/NK_External_Projects/App/x.py"), Path("C:/ws/NK_External_Projects/App").resolve(strict=False)),
        ]
        mp.setattr(p, "_has_reparse_segment", lambda _raw: True)
        checks_p.append((p.resolve_external_project_root("C:/ws/NK_External_Projects/App/x.py"), None))
        p.reconfigure_streams(include_stdin=True)
        mp.setattr(sys, "stdout", SimpleNamespace(reconfigure=lambda **_k: _raise_exc(RuntimeError, "io")))
        p.reconfigure_streams(include_stdin=False)

    for got, exp in checks_p:
        assert got == exp
    for raw_p, exp_on, exp_loc, exp_stg in (
        ("G:/NK Proget/Online/App/x.py", True, False, False),
        ("G:/NK Proget/Locale/App/.staging/x.py", False, True, True),
        ("G:/NK Proget/Locale/.staging/x.py", False, True, False),
        ("C:/ws/NK_External_Projects/App/.staging/a.py", False, False, True),
        ("C:/ws/NK_External_Projects/.staging/a.py", False, False, False),
    ):
        assert (p.is_nk_proget_online_path(raw_p), p.is_nk_proget_locale_path(raw_p), p.is_external_projects_staging_path(raw_p)) == (exp_on, exp_loc, exp_stg)

    for got, exp in (
        (p.cmd_mentions_nk_proget_online('cat "NK Proget/Online/x"'), True),
        (p.cmd_mentions_nk_proget_online('cat "NK Proget/Locale/x"'), False),
        (p.cmd_mentions_nk_proget_locale('cd "NK Proget/Locale/App"'), True),
        (p.cmd_mentions_external_project("ls NK_External_Projects/App"), True),
        (tio._extract_text_from_record_content("hi"), "hi"),
        (tio._extract_text_from_record_content(["a", "", {"text": "b"}, {"content": "c"}]), "a\nb\nc"),
        (tio._extract_text_from_record_content({"content": "d"}), "d"),
        (tio._extract_text_from_record_content(42), ""),
        (tio.strip_antigravity_envelope(""), ""),
        (tio.normalize_prompt_for_hash("<USER_REQUEST>  ciao \n mondo </USER_REQUEST>"), "ciao mondo"),
    ):
        assert got == exp


@pytest.mark.fast
def test_g0_fast_prompt_linter_and_firewall_rules() -> None:
    """[C-006][C-010] Copre prompt_linter_core AP-1..AP-16/AP-2b e epistemic_firewall_rules pure in-memory."""
    from _internal.nk_common import epistemic_firewall_rules as efr, prompt_linter_core as plc

    ap_cases = (
        ("!diretto modifica scripts/a.py", "auto", "AP-1"),
        ("Opera come NK-Orchestrator e NK-Oracle-Evaluator modifica scripts/a.py", "auto", "AP-2"),
        ("## Fase 1\na\n## Fase 2\nmodifica scripts/a.py", "auto", "AP-2"),
        ("Delega a NK-Builder-Agent per scrivere file", "auto", "AP-2b"),
        ("Modifica scripts/a.py ora", "auto", "AP-3"),
        ("Ripeti finche 100% pass", "auto", "AP-4"),
        ("Esegui rsi_convergence_engine.py --verify", "auto", "AP-5"),
        ("## Fase 1\n## Fase 2\n## Fase 3\nfine", "auto", "AP-6"),
        ("Usa sia search_web sia tavily per query", "auto", "AP-7"),
        ("Avvia il server web", "auto", "AP-7"),
        ("NK-Builder-Agent legge holdout set b", "auto", "AP-8"),
        ("Opera come NK-Orchestrator\n<env_capsule>x</env_capsule>", "auto", "AP-9"),
        ("Digita /goal per iniziare", "auto", "AP-10"),
        ("Canary canary_holdout leak", "auto", "AP-11"),
    )
    for txt, mode_s, exp_code in ap_cases:
        assert exp_code in {v["code"] for v in plc.evaluate_ap_rules(txt, mode=mode_s)["violations"]}

    t12_bad = "[NK-ANCHOR:START:STATE_HANDOFF]\n### 1. Stato\nEsegui !diretto\nOpzione 1: procedi\n[NK-ANCHOR:END:STATE_HANDOFF]"
    assert {"AP-12", "AP-13"}.issubset({v["code"] for v in plc.evaluate_ap_rules(t12_bad, mode="state-handoff")["violations"]})
    assert plc.evaluate_ap_rules("", mode="auto")["passed"] is True
    assert (efr.detect_outbound_handoff_intent_fast("Genera handoff sessione attivo di continuazione"), efr.detect_outbound_handoff_intent_fast("Genera handoff passivo di stato"), efr.detect_outbound_handoff_intent_fast("echo handoff")) == ("ACTIVE_CONTINUATION", "PASSIVE_STANDBY", None)
    assert (efr.has_unprohibited_smuggle("Non eseguire !diretto; esegui !diretto"), efr.has_unprohibited_smuggle("Vietato invoke_subagent")) == (True, False)
    assert efr.strip_l3_persuasive_narrative({"last_summary": "x", "keep": ("a", "trust me\nok"), "arr": [{"reasoning": 1, "v": 2}]}) == {"keep": ("a", "ok"), "arr": [{"v": 2}]}
    fw_v, fw_m = efr.evaluate_epistemic_firewall_rules("IB-20260101-A user@acme.com https://live.example.com/api\n```py\nx=1", mode="brief")
    assert ({"AP-15", "AP-16"}.issubset(set(fw_m["firewall_codes"])), len(fw_v) >= 2, efr.evaluate_epistemic_firewall_rules("", mode="auto")[1]["firewall_codes"]) == (True, True, [])


@pytest.mark.fast
def test_g0_fast_epistemic_wire_and_gt14_envelope() -> None:
    """[C-005][C-010] Copre epistemic_firewall_wire V2/T12 e gt14_envelope budget/shrink pure in-memory."""
    from _internal.nk_common import epistemic_firewall_wire as efw, gt14_envelope as ge

    for bad_j in ('{"a": 1, "a": 2}', '{"a": NaN}', "{"):
        with pytest.raises(ValueError):
            efw._strict_json_loads(bad_j)
    blocks, unclosed, outside = efw.scan_fences_strict("head\n~~~json\n{\"k\":1}\n~~~\ntail\n```py\nx=1")
    assert (len(blocks), unclosed, outside, efw.scan_fences_strict("~~~\nopen")[1]) == (2, True, ["head", "tail"], True)

    payload = {"handoff_mode": "PASSIVE_STANDBY", "transcript_raw_jsonl_included": False, "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": "NK_Hub", "state_sha256": "a" * 64}]}
    env = {"schema_version": "2.0.0", "handoff_id": "H-1", "manifest": {"timestamp": "2026-01-01T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"}, "state_sha256": "b" * 64, "external_live_calls_prohibited": True, "payload": payload}
    env["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(env)
    bad_repo_body = {**env, "payload": {"handoff_mode": "PASSIVE_STANDBY", "ecosystem_repos": [{"id": "NK_Hub"}], "transcript_raw_jsonl_included": False}}
    bad_repo_body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(bad_repo_body)
    v2_txt = f"{efw.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(env)}\n```\n{efw.HANDOFF_V2_END_PASSIVE}"
    bad_wire = f"{efw.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(bad_repo_body)}\n```\n{efw.HANDOFF_V2_END_PASSIVE}"
    t12_ok = f"{efw.T12_HEADER_PREFIX}\nModalita: Sola Lettura\n{efw.T12_START}\n### 1. S\n```json\n{{\"a\":1}}\n{{\"b\":2}}\n```\n{'a'*64}\n{efw.T12_END}"
    dig = ge.build_gt14_exec_digest("PASS", 1, {"s": "x" * 120, "arr": [1, 2, 3], "k": "val"}, ["f1" * 60, "f2", "f3", "f4"], max_tokens=30)
    pack = ge.build_gt14_evidence_pack(sbfl_windows=[{"file": "a.py", "snippet": "s" * 250}, "raw"], sast_taint_diff=[{"a": "t" * 250}, "x"] * 6, oracle_lock_state={"mismatches": list(range(10))}, extra_evidence={"big": "e" * 3000}, max_bytes=120)

    for bad_hdr in ({"extra_bad": 1}, {"schema_version": "1"}, {"schema_version": "2.0.0", "handoff_id": "H", "manifest": {}}, {"schema_version": "2.0.0", "handoff_id": "H", "manifest": {"timestamp": "t", "mode": "m"}, "state_sha256": "short"}):
        assert efw._validate_v2_manifest_and_header(bad_hdr) is False
    for bad_repos in ([], ["x"], [{"id": "r"}], [{"id": "r", "repo_root": "w", "state_sha256": "bad"}]):
        assert efw._validate_ecosystem_repo_entries(bad_repos) is False
    for got, exp in (
        (efw.parse_verified_handoff_v2_wire(v2_txt)["envelope_sha256"], env["envelope_sha256"]),
        (efw.parse_verified_handoff_v2_wire(v2_txt.replace("H-1", "BAD")), None),
        (efw.parse_verified_handoff_v2_wire(bad_wire), None),
        (efw.parse_verified_handoff_v2_wire(v2_txt + "\ntrailing"), None),
        (efw.parse_verified_handoff_v2_wire(v2_txt.replace("```json", "```yaml")), None),
        (efw.parse_verified_handoff_v2_wire(v2_txt.replace("# [NK-HANDOFF-V2]", "# BAD")), None),
        (efw._validate_v2_structure({**env, "payload": {"handoff_mode": "ACTIVE_CONTINUATION", "ecosystem_repos": payload["ecosystem_repos"], "failed_reasoning_included": False, "active_brief_id": "IB-20260101-ABC123", "requirements": ["R1"]}}, "ACTIVE_CONTINUATION"), True),
        (efw._validate_v2_structure({**env, "payload": {"handoff_mode": "CUSTOM", "ecosystem_repos": payload["ecosystem_repos"]}}, "CUSTOM"), True),
        (efw.check_legacy_t12_framing(t12_ok), (True, "HAS_SHA")),
        (efw.is_sealed_t12_json_capsule(t12_ok), True),
        (efw.check_legacy_t12_framing("bad")[0], False),
        (len(efw._parse_sealed_t12_json_capsule(t12_ok)), 2),
        (efw.check_legacy_t12_framing(t12_ok + "x"), (False, "T12_END_NOT_AT_EOF")),
        (efw.check_legacy_t12_framing("BAD\n" + efw.T12_START + efw.T12_END), (False, "INVALID_T12_HEADER")),
        (efw.check_legacy_t12_framing(f"{efw.T12_HEADER_PREFIX}\nBadMode\n{efw.T12_START}\n{efw.T12_END}"), (False, "INVALID_T12_MODE_LINE")),
        (efw.check_legacy_t12_framing(f"{efw.T12_START}\n```py\n{efw.T12_END}"), (False, "UNCLOSED_FENCE")),
        (efw.check_legacy_t12_framing(f"{efw.T12_START}\nhi\n{efw.T12_END}"), (False, "MISSING_SECTION_1")),
        (efw._parse_sealed_t12_json_capsule(t12_ok.replace("```json", "```py")), None),
        (efw.extract_t12_scan_lines("out\n```txt\nin_neutral\n```"), (["out"], ["in_neutral"])),
        ((dig["certification_tier"], dig["metrics_truncated"], pack["truncated"], "extra_evidence" in pack, len(pack["oracle_lock_state"]["mismatches"]) <= 5), ("CERTIFIED_PASS", True, True, False, True)),
    ):
        assert got == exp


def _run_facade_boot_isolated(fb: Any, mp: pytest.MonkeyPatch) -> tuple[str, bool]:
    saved_int = {k: v for k, v in sys.modules.items() if k == "_internal" or k.startswith("_internal.")}
    try:
        mp.setitem(sys.modules, "_internal", SimpleNamespace(__file__="/unrelated/x.py"))
        mp.setitem(sys.modules, "_internal.stale_sub", SimpleNamespace())
        init_res = fb.init_nk_facade("/repo/.staging/scripts/fac.py", pkg="nk_common")
        stale_kept = "_internal.stale_sub" in sys.modules
        return init_res, stale_kept
    finally:
        for k in list(sys.modules):
            if k == "_internal" or k.startswith("_internal."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_int)


@pytest.mark.fast
def test_g0_fast_facade_boot_and_win32_mutex_pure() -> None:
    """[C-008][C-009] Copre facade_boot, win32_mutex e lane_lease_probe pure in-memory."""
    from _internal.nk_common import facade_boot as fb, lane_lease_probe as llp, win32_mutex as wm

    for f_p, exp_stg in (("/repo/.staging/lanes/la/scripts/fac.py", True), ("/repo/.staging/scripts/fac.py", True), ("/repo/scripts/fac.py", False)):
        assert fb._resolve_facade_dirs(f_p)[2] is exp_stg
    stub_mod = SimpleNamespace(X=11)
    reg: list[Any] = []
    fb.register_facade_ref(reg, None)
    fb.register_facade_ref(reg, stub_mod)
    fb.register_facade_ref(reg, stub_mod)
    fb.sync_facade_attr([], "X", 22, registry=reg)

    with pytest.MonkeyPatch.context() as mp:
        pkg_obj = SimpleNamespace(__path__=["other", "stg_d"])
        mp.setitem(sys.modules, "fake_pkg_fb", pkg_obj)
        mp.setattr(fb.os.path, "isdir", lambda p: p in ("stg_d", "prod_d"))
        fb._prepend_pkg_overlay("fake_pkg_fb", "stg_d", "prod_d")
        fb._prepend_pkg_overlay("missing_pkg_fb", "stg_d")
        mp.setattr(fb.os.path, "isdir", lambda _p: False)
        fb._prepend_pkg_overlay("fake_pkg_fb", "absent_stg")
        mp.setattr(fb.os.path, "exists", lambda _p: False)
        init_res, stale_kept = _run_facade_boot_isolated(fb, mp)

    closed: list[int] = []
    rel_ok = SimpleNamespace(CreateMutexW=lambda *a: 77, WaitForSingleObject=lambda *a: wm.WAIT_OBJECT_0, ReleaseMutex=lambda h: True, CloseHandle=lambda h: closed.append(int(h.value)))
    rel_to = SimpleNamespace(CreateMutexW=lambda *a: 88, WaitForSingleObject=lambda *a: wm.WAIT_TIMEOUT, ReleaseMutex=lambda h: True, CloseHandle=lambda h: closed.append(int(h.value)))
    rel_bad = SimpleNamespace(CreateMutexW=lambda *a: 0, WaitForSingleObject=lambda *a: 0, CloseHandle=lambda h: None)
    if sys.platform == "win32":
        assert (wm.create_or_open_named_mutex("Local\\T", k32=rel_ok), wm.try_acquire_mutex_nonblocking("Local\\T", k32=rel_to), wm.try_acquire_mutex_nonblocking("Local\\T", k32=rel_bad)) == ((77, True, None), None, -1)
        wm.release_win32_mutex(77, k32=rel_ok)
        assert closed == [88, 77]

    for fn_res, exp in (
        (len(reg), 1), (fb.resolve_registered_facade_attr([], "X", registry=reg), 22),
        (fb.resolve_registered_facade_attr([], "Y", 7, registry=[42]), 7), (fb.resolve_facade_attr(["__missing__"], "X", 9), 9),
        (pkg_obj.__path__, ["stg_d", "other", "prod_d"]), (init_res.endswith("scripts"), True), (stale_kept, False),
        (len(wm.repo_path_hash12("C:/A")), 12), (wm.get_repo_batch_mutex_name("C:/A").startswith("Global\\NK_RepoBatchLock_"), True),
        (wm.is_win32_handle_valid(42), True), (wm.is_win32_handle_valid(True), sys.platform != "win32"),
        (llp._casefold_rel("./A\\b.py"), "a/b.py"), (llp._extract_2pc_dot_tmp_target_name(".staging_x.py.tx_1.tmp"), "x.py"),
        (llp._extract_2pc_dot_tmp_target_name(".shadow_x.py_abcdef.tmp"), "x.py"), (llp._extract_2pc_dot_tmp_target_name(".short"), None),
        (len(llp.resolve_epistemic_conflict_paths(Path("ws_stub"), None)), 2),
    ):
        assert fn_res == exp


@pytest.mark.fast
def test_c001_win32_proc_ports_subpath_netstat_and_reporting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-001][C-002] Copre win32_proc (parse_ports, subpath, Online RO, netstat) e cleanup_reporting."""
    from _internal.safe_cleanup_dev_servers import cleanup_reporting as cr, win32_proc as wp

    ws = tmp_path / "ws_net"
    ws.mkdir()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wp, "_facade_attr", lambda n, d: "linux" if n == "sys" else d)
        proc_checks = (
            (wp.is_target_workspace_process(0), False), (wp.is_target_workspace_process(os.getpid()), False),
            (wp._matches_workspace_paths("python.exe", "NK Proget/Online/a.py", "", "", "C:/ws"), False),
            (wp._matches_workspace_paths("chrome.exe", "c:/ws/a.py", "", "", "C:/ws"), False),
            (wp._matches_workspace_paths("python.exe", "", "c:\\ws\\sub", "", "C:/ws", strict_scope=True), True),
            (wp._matches_workspace_paths("python.exe", "", "c:\\else", "", "C:/ws", strict_scope=True), False),
        )
    monkeypatch.setattr(wp, "_HAS_PSUTIL", False)
    monkeypatch.setattr(wp, "psutil", None)
    monkeypatch.setattr(wp.sys, "platform", "win32")
    monkeypatch.setattr(wp, "_query_win32_cim_processes", lambda pids: {p: ("python.exe", f"python {str(ws).lower()}/s.py", "") for p in pids})
    out_text = "  TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 5555\n  TCP 127.0.0.1:9001 0.0.0.0:0 LISTENING 6666\n"
    monkeypatch.setattr(wp.subprocess, "check_output", lambda *_a, **_k: out_text)
    net_pids = wp._scan_netstat_listening_pids(port_set={8000}, workspace_root=ws, strict_scope=True)
    monkeypatch.setattr(wp.subprocess, "check_output", lambda *_a, **_k: _raise_exc(RuntimeError, "boom"))
    rep = json.loads(cr._format_cleanup_json(Path("C:/ws"), "la", True, True, [8000], {10}, [20], [8080], []))
    for got, exp in proc_checks + (
        (wp.parse_ports_arg(None), list(wp.TARGET_PORTS)), (wp.parse_ports_arg("8000, 99999, 8000, abc, 3001"), [8000, 3001]),
        (wp.parse_ports_arg([5000, 0, 5000, 7000]), [5000, 7000]), (wp.parse_ports_arg("invalid"), list(wp.TARGET_PORTS)),
        (wp.parse_ports_arg("0, 65536, 8080, 8080, 443"), [8080, 443]), (wp.parse_ports_arg([]), list(wp.TARGET_PORTS)),
        (wp._is_subpath_str("c:\\ws\\sub", "c:\\ws\\"), True), (wp._is_subpath_str("", "c:\\ws"), False),
        (wp._is_subpath_str("c:\\ws\\a.py", "c:\\ws"), True), (wp._is_subpath_str("c:\\ws2\\a.py", "c:\\ws"), False),
        (wp._process_targets_readonly_online("g:\\nk proget\\online\\app", "", ""), True),
        (wp._matches_any_norm_root("g:\\nk proget\\online\\app", "", "", ["g:\\nk proget\\online"]), False),
        (wp._matches_any_norm_root("c:\\ws\\app", "", "", ["c:\\ws"]), True),
        (wp._matches_any_norm_root("", "", 'python "c:\\ws\\a.py"', ["c:\\ws"]), True),
        (wp._cmd_mentions_norm_root("", "c:\\ws"), False), (wp._cmd_mentions_norm_root("python c:\\ws_other\\a.py", "c:\\ws"), False),
        (wp._cmd_mentions_norm_root('python "c:\\ws\\a.py"', "c:\\ws"), True),
        (net_pids, {5555}), (wp._filter_candidate_pids(set(), ws, True, wp.sys), set()),
        (wp._scan_netstat_listening_pids(port_range=(8000, 8090), workspace_root=ws), set()),
        (wp._parse_scan_line_pairs("  TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 1234"), [(8000, 1234)]),
        (wp._parse_scan_line_pairs("  TCP 127.0.0.1 0.0.0.0:0 LISTENING 1234"), []),
        (wp._parse_scan_line_pairs('LISTEN 0 128 [::]:9000 [::]:* users:(("py",pid=11,fd=3),("py",pid=22,fd=4))'), [(9000, 11), (9000, 22)]),
        (wp._parse_scan_line_pairs("OTHER LINE"), []),
        (cr._port_in_filter(5000, (3000, 9000), None), True), (cr._port_in_filter(5000, (3000, 9000), {8000}), False),
        (cr._port_in_filter(5000, (6000, 9000), None), False), (cr._resolve_effective_strict(None, "la", None), True),
        ((rep["dry_run"], rep["skipped_leased_pids"], rep["skipped_leased_ports"]), (True, [20], [8080])),
    ):
        assert got == exp


@pytest.mark.fast
def test_g0_fast_lane_registry_io_validation_and_redaction() -> None:
    """[C-009] Copre lane_registry_io validazione CID/TTL, scadenze, accessi e redazione pure in-memory."""
    from _internal.nk_common import lane_registry_io as lri

    for bad_cid in (None, "", "a" * 65, "bad cid!", "auto", "default", "DEFAULT_1"):
        assert lri.is_valid_owner_cid(bad_cid) is False
    assert lri._validate_authorized_cids(["cid_c1", "cid_o"], "cid_o") == ["cid_o", "cid_c1"]
    for bad_fn in (
        lambda: lri._validate_authorized_cids(["auto"], "cid_o"),
        lambda: lri._validate_claim_ttl(0.0),
        lambda: lri._validate_claim_ttl(float("nan")),
        lambda: lri._validate_lease_ttl(True),
        lambda: lri._validate_lease_ttl(14401.0),
    ):
        with pytest.raises(ValueError):
            bad_fn()

    assert lri._first_finite_timestamp({"a": True, "b": "bad", "c": 10.5}, ("a", "b", "c")) == 10.5
    assert lri._is_claim_expired({}, 100.0) is True
    assert lri._is_lane_expired({"lease_expires_at": 200.0}, 100.0) is False
    rec = {"active": True, "owner_cid": "cid_o", "parent_cid": "cid_o", "authorized_cids": ["cid_o", "cid_c"], "child_cids": ["cid_x"], "last_heartbeat_by": "cid_o", "lease_expires_at": 200.0}
    assert lri._evaluate_lane_access(rec, "cid_x", now_ts=100.0) == (True, "authorized_child")
    assert lri._evaluate_lane_access({"active": False}, "cid_o", now_ts=100.0) == (False, "lane_not_registered")
    red = lri._redact_lane_record(rec)
    assert (red["owner_cid"], red["parent_cid"], red["authorized_cids"], red["last_heartbeat_by"]) == ("<redacted>", "<redacted>", ["<redacted>", "cid_c"], "<redacted>")


@pytest.mark.fast
def test_g0_somega_sovereign_contracts_strict() -> None:
    """[C-071][S-OMEGA] Copre validazione Pydantic v2 strict su nk_sovereign_contracts e controlli negativi v1.1."""
    sc = load_script_by_relpath("nk_sovereign_contracts", "scripts/schemas/nk_sovereign_contracts.py")
    h64 = "a" * 64
    grant = sc.SessionAuthGrantV1(
        grant_id="gr_01", conv_id="cid_somega_1", repo_hash12="0123456789ab",
        user_prompt_sha256=h64, plan_sha256=h64, scope_prefixes=("tests/",),
        issued_at=1000.0, ttl_sec=3600, expires_at=4600.0, max_promotions=20, hmac_sha256=h64,
    )
    tier = sc.TierClassificationResultV1(effective_tier="TIER_B", tier_b_paths=("tests/a.py",), broker_eligible=True)
    req = sc.BrokerPromotionRequestV1(
        conv_id="cid_somega_1", grant_id="gr_01", lane_id="l1",
        target_paths=("tests/a.py",), staging_manifest_sha256=h64, tier_result=tier, requested_at=1001.0,
    )
    rcpt = sc.SovereignMCPReceiptV1(tool_name="nk_promote_and_refreeze", status="OK", conv_id="cid_somega_1", tier="TIER_B", timestamp_utc=1002.0)
    qst = sc.AutonomousQueueStateV1(queue_id="q1", conv_id="cid_somega_1", pending_lanes=("l1",), updated_at=1003.0)
    env_q = sc.AutonomousQueueEnvelopeV1(queue_id="q1", conv_id="cid_somega_1", repo_hash12="0123456789ab", updated_at=1003.0, queue_hmac=h64)
    assert (grant.max_promotions, req.tier_result.effective_tier, rcpt.status, qst.status, env_q.repo_hash12) == (20, "TIER_B", "OK", "IDLE", "0123456789ab")

    base_kw = grant.model_dump()
    for bad_kw in (
        {**base_kw, "conv_id": "default_bad"},
        {**base_kw, "max_promotions": 21},
        {**base_kw, "max_promotions": 0},
        {**base_kw, "ttl_sec": 43201},
        {**base_kw, "issued_at": 0.0},
        {**base_kw, "repo_hash12": "short"},
        {**base_kw, "rogue_extra": 1},
    ):
        with pytest.raises(ValidationError):
            sc.SessionAuthGrantV1(**bad_kw)

    rcpt_kw = rcpt.model_dump()
    for bad_rcpt in (
        {**rcpt_kw, "status": "BOGUS"},
        {**rcpt_kw, "tier": "TIER_X"},
        {**rcpt_kw, "ledger_seq": -1},
        {**rcpt_kw, "timestamp_utc": 0.0},
        {**rcpt_kw, "exit_code": True},
        {**rcpt_kw, "extra_field": 1},
    ):
        with pytest.raises(ValidationError):
            sc.SovereignMCPReceiptV1(**bad_rcpt)

    for bad_q in (
        {"queue_id": "q1", "conv_id": "cid_somega_1", "max_promotions": 21, "updated_at": 10.0},
        {"queue_id": "q1", "conv_id": "cid_somega_1", "status": "BOGUS", "updated_at": 10.0},
        {"queue_id": "q1", "conv_id": "cid_somega_1", "used_promotions": 3, "max_promotions": 2, "updated_at": 10.0},
        {"queue_id": "q1", "conv_id": "cid_somega_1", "updated_at": 10.0, "extra_q": 1},
    ):
        with pytest.raises(ValidationError):
            sc.AutonomousQueueStateV1(**bad_q)

    with pytest.raises(ValidationError):
        sc.AutonomousQueueEnvelopeV1(queue_id="q1", conv_id="cid_somega_1", repo_hash12="0123456789ab", updated_at=10.0, queue_hmac="bad")


@pytest.mark.fast
def test_g0_somega_report_signing_and_cache_envelope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-071][S-OMEGA] Copre report_signing (dast/rsi/mcp/cache) e fallback _sign/_verify_cache_envelope."""
    from _internal.nk_common import evidence_cache as ec, report_signing as rs

    repo = tmp_path / "repo_rs"
    repo.mkdir()
    key_p = tmp_path / "rs_somega.key"
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    stg_sha = "b" * 64
    for kind in ("dast", "rsi", "mcp", "cache"):
        signed = rs.sign_report_payload(kind, {"passed": True, "kind": kind}, repo, stg_sha, issued_at=1_750_000_000.0)
        assert rs.verify_report_payload(kind, signed, repo, stg_sha, now_ts=1_750_000_005.0) == (True, "ok")
        assert rs.verify_report_payload(kind, {**signed, "passed": False}, repo, stg_sha, now_ts=1_750_000_005.0) == (False, "hmac_mismatch")
        other_kind = "rsi" if kind != "rsi" else "dast"
        assert rs.verify_report_payload(other_kind, signed, repo, stg_sha, now_ts=1_750_000_005.0) == (False, "domain_mismatch")
        assert rs.verify_report_payload(kind, signed, repo, "c" * 64, now_ts=1_750_000_005.0) == (False, "staging_manifest_mismatch")
    with pytest.raises(ValueError, match="non supportato"):
        rs.sign_report_payload("l0_gate", {"ok": True}, repo, stg_sha)

    monkeypatch.setattr(rs, "REPORT_SIGNING_DOMAINS", ("dast", "rsi", "mcp"))
    env_fb = ec._sign_cache_envelope({"ok": True}, repo, stg_sha)
    assert ec._verify_cache_envelope(env_fb, repo, stg_sha, 60.0) == (True, "ok")
    assert ec._verify_cache_envelope({}, repo, stg_sha, 60.0) == (False, "missing_report_signature")
    assert ec._verify_cache_envelope({**env_fb, "report_signature": {**env_fb["report_signature"], "hmac_sha256": "z"}}, repo, stg_sha, 60.0) == (False, "invalid_hmac_format")
    assert ec._verify_cache_envelope({**env_fb, "ok": False}, repo, stg_sha, 60.0) == (False, "hmac_mismatch")
    assert ec._verify_cache_envelope({**env_fb, "report_signature": {**env_fb["report_signature"], "repo_hash12": "0" * 12}}, repo, stg_sha, 60.0)[0] is False
    assert ec._verify_cache_envelope({**env_fb, "report_signature": {**env_fb["report_signature"], "issued_at": 1.0}}, repo, stg_sha, 1.0)[0] is False


@pytest.mark.fast
def test_g0_somega_session_grant_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][S-OMEGA] Copre issue, verify, consume_grant_promotion (cap exhaustion) e revoke_session_grant."""
    from _internal.nk_common import session_grant_store as sgs

    repo = tmp_path / "repo_sgs"
    repo.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    key_p = tmp_path / "sgs.key"
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(key_p))
    h64 = "a" * 64
    grant = sgs.issue_session_grant(repo, "cid_somega_g", h64, h64, max_promotions=2, key_path=key_p)
    ver_ok = sgs.verify_session_grant(repo, "cid_somega_g", key_path=key_p)
    c1 = sgs.consume_grant_promotion(repo, "cid_somega_g", grant["grant_id"], "b1", key_path=key_p)
    c2 = sgs.consume_grant_promotion(repo, "cid_somega_g", grant["grant_id"], "b2", key_path=key_p)
    c3 = sgs.consume_grant_promotion(repo, "cid_somega_g", grant["grant_id"], "b3", key_path=key_p)
    wrong_cid = sgs.verify_session_grant(repo, "cid_other", key_path=key_p)
    assert (ver_ok["valid"], ver_ok["remaining_promotions"]) == (True, 2)
    assert (c1["consumed"], c1["remaining_promotions"], c2["consumed"], c2["remaining_promotions"]) == (True, 1, True, 0)
    assert (c3["consumed"], c3["reason"], wrong_cid["valid"]) == (False, "promotions_exhausted", False)

    grant2 = sgs.issue_session_grant(repo, "cid_somega_rev", h64, h64, max_promotions=3, key_path=key_p)
    rev = sgs.revoke_session_grant(repo, "cid_somega_rev", reason="stop_now", key_path=key_p)
    after_rev = sgs.verify_session_grant(repo, "cid_somega_rev", key_path=key_p)
    c_rev = sgs.consume_grant_promotion(repo, "cid_somega_rev", grant2["grant_id"], "b4", key_path=key_p)
    assert (rev["revoked"], after_rev["valid"], after_rev["reason"], c_rev["consumed"]) == (True, False, "grant_revoked", False)


@pytest.mark.fast
def test_g0_somega_session_grant_tamper_bounds_and_l0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][S-OMEGA] Copre tamper HMAC grant, bounds _validate_id/_validate_positive_cap, reparse e l0_gate_record."""
    from _internal.nk_common import nvme_storage_guards as nsg, session_grant_store as sgs

    repo, rep_repo = tmp_path / "repo_sgs_t", tmp_path / "repo_rep"
    repo.mkdir()
    rep_repo.mkdir()
    lapp = tmp_path / "lapp_t"
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    key_p, h64 = tmp_path / "sgs_t.key", "d" * 64
    sgs.issue_session_grant(repo, "cid_tamper", h64, h64, max_promotions=2, key_path=key_p)
    gp = sgs.resolve_grant_path(repo, "cid_tamper")
    gp.write_text(json.dumps({**json.loads(gp.read_text(encoding="utf-8")), "max_promotions": 19}), encoding="utf-8")
    tampered = sgs.verify_session_grant(repo, "cid_tamper", key_path=key_p)
    l0 = sgs.sign_l0_gate_record({"turn_prompt_sha256": h64}, repo, "cid_tamper", key_path=key_p)
    l0_ok = sgs.verify_l0_gate_record(l0, repo, "cid_tamper", key_path=key_p)
    l0_bad = sgs.verify_l0_gate_record({**l0, "turn_prompt_sha256": "e" * 64}, repo, "cid_tamper", key_path=key_p)
    assert (tampered["valid"], tampered["reason"], l0_ok, l0_bad) == (False, "hmac_mismatch", True, False)

    id_ok = all(_expect_value_error(sgs._validate_id, b, "conv_id", reject_default=True) for b in ("", " bad ", "bad!", 123, "default_x"))
    max_ok = all(_expect_value_error(sgs._validate_positive_cap, b, 20, "max_promotions") for b in (0, 21, True))
    ttl_ok = all(_expect_value_error(sgs._validate_positive_cap, b, 43200, "ttl_sec") for b in (0, 43201, True, False))
    bounds = (sgs._validate_id("default_x", "grant_id", reject_default=False), sgs._validate_positive_cap(1, 20, "m"), sgs._validate_positive_cap(20, 20, "m"), sgs._validate_positive_cap(43200, 43200, "t"))
    assert (id_ok, max_ok, ttl_ok, bounds) == (True, True, True, ("default_x", 1, 20, 43200))

    g = sgs.issue_session_grant(repo, "cid_b1", h64, h64, scope_prefixes=("tests/",), ttl_sec=1, max_promotions=1, key_path=key_p)
    l0_b = sgs.sign_l0_gate_record({"turn_prompt_sha256": h64}, repo, "cid_b1", key_path=key_p)
    l0_no_prompt, sig_no_hmac = dict(l0_b), dict(l0_b["l0_signature"])
    l0_no_prompt.pop("turn_prompt_sha256", None)
    sig_no_hmac.pop("hmac_sha256", None)
    bad_l0 = [
        sgs.verify_l0_gate_record(["not_dict"], repo, "cid_b1", key_path=key_p),  # type: ignore[arg-type]
        sgs.verify_l0_gate_record(l0_no_prompt, repo, "cid_b1", key_path=key_p),
        sgs.verify_l0_gate_record({**l0_b, "l0_signature": sig_no_hmac}, repo, "cid_b1", key_path=key_p),
        sgs.verify_l0_gate_record(l0_b, repo, "cid_wrong", key_path=key_p),
        sgs.verify_l0_gate_record({**l0_b, "turn_prompt_sha256": "b" * 64}, repo, "cid_b1", key_path=key_p),
    ]
    exp_chk = sgs.verify_session_grant(repo, "cid_b1", key_path=key_p, now_ts=float(g["issued_at"]) + 10.0)["reason"]
    mis_plan = sgs.verify_session_grant(repo, "cid_b1", key_path=key_p, expected_plan_sha256="f" * 64)["reason"]
    mis_gid = sgs.consume_grant_promotion(repo, "cid_b1", "gr_wrong", key_path=key_p)["reason"]
    assert (bad_l0, exp_chk, mis_plan, mis_gid) == ([False] * 5, "grant_expired", "plan_sha256_mismatch", "grant_id_mismatch")

    outside = tmp_path / "outside_grants"
    grants_parent = lapp / "nk_hub" / "grants"
    grants_parent.mkdir(parents=True, exist_ok=True)
    rep_dir = grants_parent / sgs.repo_path_hash12(rep_repo.resolve())
    _mk_reparse_dir(rep_dir, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            sgs.resolve_grant_path(rep_repo, "cid_rep")
    finally:
        _rm_reparse_dir(rep_dir)


@pytest.mark.fast
def test_g0_somega_command_ledger_chain_and_edge_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-071][S-OMEGA] Copre catena command_ledger, tamper, ledger vuoto, chiave mancante e input invalidi."""
    from _internal.nk_common import command_ledger as cl

    repo = tmp_path / "repo_cl"
    repo.mkdir()
    key_p = tmp_path / "cl_hmac.key"
    led_p = tmp_path / "ledger" / "command_ledger.jsonl"
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(led_p))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))

    empty_st = cl.verify_command_ledger(repo, key_path=key_p)
    assert (empty_st["valid"], empty_st["entries_count"]) == (True, 0)
    for bad_kw in ({"conv_id": "", "tool_name": "nk_preflight_status"}, {"conv_id": "c1", "tool_name": ""}, {"conv_id": "c1", "tool_name": "nk_preflight_status", "staging_manifest_sha256": "bad_hex"}):
        with pytest.raises(ValueError):
            cl.append_ledger_entry(repo, key_path=key_p, **bad_kw)

    e1 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_preflight_status", lane_id="l1", key_path=key_p)
    e2 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_verify_nvme", lane_id="l1", staging_manifest_sha256="a" * 64, key_path=key_p)
    ok_state = cl.verify_command_ledger(repo, key_path=key_p)
    assert (e1["seq"], e2["seq"], e2["prev_hash"] == e1["record_hash"], ok_state["valid"], ok_state["entries_count"]) == (1, 2, True, True, 2)
    no_key_st = cl.verify_command_ledger(repo, key_path=tmp_path / "missing_cl.key")

    lines = led_p.read_text(encoding="utf-8").splitlines()
    bad_prev = {**json.loads(lines[1]), "prev_hash": "f" * 64}
    led_p.write_text("\n".join([lines[0], json.dumps(bad_prev)]) + "\n", encoding="utf-8")
    assert cl.verify_command_ledger(repo, key_path=key_p)["valid"] is False
    bad_rec = {**json.loads(lines[1]), "tool_name": "forged_tool"}
    led_p.write_text("\n".join([lines[0], json.dumps(bad_rec)]) + "\n", encoding="utf-8")
    assert cl.verify_command_ledger(repo, key_path=key_p)["valid"] is False
    led_p.write_text("{corrupt_json\n", encoding="utf-8")
    corrupt_st = cl.verify_command_ledger(repo, key_path=key_p)
    assert (no_key_st["valid"], corrupt_st["valid"]) == (False, False)
    with pytest.raises(ValueError, match="corrotto"):
        cl.append_ledger_entry(repo, conv_id="c1", tool_name="nk_preflight_status", key_path=key_p)


@pytest.mark.fast
def test_g0_somega_evidence_cache_lru_defaults_and_holdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-071][S-OMEGA] Copre stability cache key, HMAC, LRU eviction, defaults e bypass holdout opt-out."""
    from _internal import platform_runner_cache as prc
    from _internal.nk_common import evidence_cache as ec, nvme_storage_guards as nsg

    repo, lapp = tmp_path / "repo_ec", tmp_path / "lapp_ec"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_EVIDENCE_CACHE_DIR", raising=False)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "ec_hmac.key"))
    c_def, _h12 = ec.resolve_evidence_cache_dir(repo)
    assert (lapp / "nk_hub" / "evidence_cache").resolve() in c_def.parents
    assert all(ec.write_cached_evidence(repo, f"{idx}" * 64, {"i": idx}, command_kind="pytest_isolated", max_entries=2) for idx in range(3))
    lru_chk = (ec._normalize_ttl_sec(True), ec._normalize_ttl_sec(-1.0), ec._normalize_ttl_sec(999.0), len(list(c_def.glob("*.json"))) <= 2, ec.write_cached_evidence(repo, "bad_key", {"i": 0}, command_kind="pytest_isolated"), ec.write_cached_evidence(repo, "1" * 64, {"i": 0}, command_kind="pytest_isolated", verify_holdout=True))
    assert lru_chk == (0.0, 0.0, 300.0, True, False, False)

    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(tmp_path / "ec_dir"))
    k1 = ec.build_evidence_cache_key("0123456789ab", "l1", "a" * 64, "pytest_isolated", "b" * 64, "c" * 64, profile="pytest")
    k2 = ec.build_evidence_cache_key("0123456789ab", "l1", "a" * 64, "pytest_isolated", "b" * 64, "c" * 64, profile="pytest")
    assert k1 == k2 and ec.write_cached_evidence(repo, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64) is True
    assert ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64) == {"exit_code": 0, "success": True}
    assert ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, verify_holdout=True) is None
    cache_f = ec.resolve_evidence_cache_dir(repo)[0] / f"{k1}.json"
    cache_f.write_text(json.dumps({**json.loads(cache_f.read_text(encoding="utf-8")), "payload": {"exit_code": 9}}), encoding="utf-8")
    assert ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64) is None

    assert (prc.is_holdout_target(["tests/evals/x.py"]), prc.is_holdout_target(["tests/test_g0_fast.py"])) == (True, False)
    calls: list[tuple[str, ...]] = []
    args_ho = SimpleNamespace(timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=True, verify_holdout=True, no_cache=False)
    res_ho = prc.run_pytest_isolated_with_cache(args_ho, repo, ("tests/test_g0_fast.py",), (), lambda **kw: calls.append(kw["targets"]) or {"exit_code": 0, "success": True})
    assert (len(calls), res_ho.get("cache_hit", False)) == (1, False)


@pytest.mark.fast
def test_g0_somega_autonomous_queue_lifecycle_flush_and_tamper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][S-OMEGA] Copre save/load, advance_queue_lane (max_retries=2), pause_queue_tier_c, flush e tamper."""
    from _internal.nk_common import autonomous_queue as aq

    repo = tmp_path / "repo_aq"
    (repo / "scripts").mkdir(parents=True)
    q_path, key_p = tmp_path / "queues" / "active_queue.json", tmp_path / "aq.key"
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(q_path))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))

    assert aq.flush_queue_sync(repo, key_path=key_p) is False
    assert aq.read_queue_status(repo)["available"] is False
    with pytest.raises(ValueError, match="assente"):
        aq.advance_queue_lane(repo, "l1", "completed", key_path=key_p)

    st = {"schema_version": "v1", "queue_id": "q1", "conv_id": "cid_aq", "active_wave": "W5", "status": "RUNNING", "pending_lanes": ["l1", "l2"], "updated_at": 100.0}
    aq.save_queue_state(repo, st, key_path=key_p)
    assert aq.load_queue_state(repo, "cid_aq", key_path=key_p)["pending_lanes"] == ["l1", "l2"]
    with pytest.raises(ValueError, match="Outcome"):
        aq.advance_queue_lane(repo, "l1", "weird", key_path=key_p)
    st1 = aq.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=key_p)
    st2 = aq.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=key_p)
    st3 = aq.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=key_p)
    assert all(x["status"] == "RUNNING" for x in (st1, st2, st3)) and st3["failed_lanes"] == ["l1"]
    st4 = aq.advance_queue_lane(repo, "l2", "completed", key_path=key_p)
    st4_chk = (st4["status"], st4["pending_lanes"], st4["failed_lanes"])
    assert st4_chk == ("FAILED", [], ["l1"])

    aq.save_queue_state(repo, {"queue_id": "qz", "conv_id": "cid_z", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 10.0}, key_path=key_p)
    done = aq.advance_queue_lane(repo, "l1", "completed", increment_promotion=True, key_path=key_p)
    done_chk = (done["used_promotions"], done["status"], aq.flush_queue_sync(repo, key_path=key_p), aq.read_queue_status(repo)["available"])
    assert done_chk == (1, "COMPLETED", True, True)
    with pytest.raises(ValueError, match="COMPLETED"):
        aq.advance_queue_lane(repo, "l1", "completed", key_path=key_p)
    with pytest.raises(ValueError, match="terminale"):
        aq.pause_queue_tier_c(repo, key_path=key_p)

    aq.save_queue_state(repo, st, key_path=key_p)
    paused = aq.pause_queue_tier_c(repo, reason="tier_c_gate", key_path=key_p)
    assert paused["status"] == "PAUSED_TIER_C"
    with pytest.raises(ValueError, match="PAUSED_TIER_C"):
        aq.advance_queue_lane(repo, "l2", "completed", key_path=key_p)
    q_path.write_text(json.dumps({**json.loads(q_path.read_text(encoding="utf-8")), "status": "COMPLETED"}), encoding="utf-8")
    with pytest.raises(ValueError, match="HMAC"):
        aq.load_queue_state(repo, "cid_aq", key_path=key_p)


def _expect_value_error(fn: Any, *args: Any, **kwargs: Any) -> bool:
    with pytest.raises(ValueError):
        fn(*args, **kwargs)
    return True


@pytest.mark.fast
def test_g0_somega_queue_key_bounds_and_l0_hmac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre resolve_queue_hmac_key_path, _normalize_queue_state bounds e verify_l0_gate_hmac fail-closed."""
    from _internal.nk_common import autonomous_queue as aq
    from _internal.nk_common import nvme_storage_guards as nsg
    from _internal.nk_common import session_grant_store as sgs

    repo = tmp_path / "repo_aq_b"
    repo.mkdir()
    lapp = tmp_path / "lapp_aq"
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", raising=False)
    monkeypatch.delenv("NK_SESSION_GRANT_HMAC_KEY_PATH", raising=False)
    def_kp = aq.resolve_queue_hmac_key_path()
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "grant_env.key"))
    sgs_kp = aq.resolve_queue_hmac_key_path()
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(tmp_path / "q_env.key"))
    env_kp = aq.resolve_queue_hmac_key_path()
    exp_kp = aq.resolve_queue_hmac_key_path(tmp_path / "explicit.key")
    assert (def_kp == (lapp / "nk_hub" / "session_grant_hmac.key").resolve(), sgs_kp.name, env_kp.name, exp_kp.name) == (True, "grant_env.key", "q_env.key", "explicit.key")

    base = {"schema_version": "v1", "queue_id": "q" * 64, "conv_id": "cid_q", "active_wave": "w" * 32, "status": "IDLE", "pending_lanes": ["l1", "l1", "l2"], "used_promotions": 20, "max_promotions": 20, "updated_at": 10.0}
    norm = aq._normalize_queue_state(base)
    assert (len(norm["queue_id"]), len(norm["active_wave"]), norm["pending_lanes"], norm["used_promotions"]) == (64, 32, ["l1", "l2"], 20)

    for patch in ({"queue_id": ""}, {"queue_id": "q" * 65}, {"active_wave": "w" * 33}, {"status": "BOGUS"}, {"used_promotions": 21}, {"used_promotions": True}, {"pending_lanes": ["l1", "  "]}):
        with pytest.raises(ValueError):
            aq._normalize_queue_state({**base, **patch})

    kp = tmp_path / "l0_k.key"
    flat = aq.sign_l0_gate_payload({"turn_prompt_sha256": "a" * 64}, repo_root=repo, conv_id="cid_q", key_path=kp)
    nested = sgs.sign_l0_gate_record({"turn_prompt_sha256": "a" * 64}, repo, "cid_q", key_path=kp)
    l0_res = [
        aq.verify_l0_gate_hmac({"turn_prompt_sha256": "a" * 64}, "cid_q", repo, key_path=kp),
        aq.verify_l0_gate_hmac(flat, "cid_q", repo, key_path=kp),
        aq.verify_l0_gate_hmac({**flat, "turn_prompt_sha256": "b" * 64}, "cid_q", repo, key_path=kp),
        aq.verify_l0_gate_hmac(nested, "cid_q", repo, key_path=kp),
        aq.verify_l0_gate_hmac({**nested, "turn_prompt_sha256": "b" * 64}, "cid_q", repo, key_path=kp),
    ]
    assert l0_res == [False, True, False, True, False]


@pytest.mark.fast
def test_g0_somega_v11_grant_usage_and_deferred_z2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][S-OMEGA v1.1] Copre tamper HMAC grant_usage, blocco riattivazione e latch/flush deferred_z2."""
    from _internal.nk_common import autonomous_queue as aq, nvme_storage_guards as nsg, session_grant_store as sgs

    repo = tmp_path / "repo_z2_latch"
    (repo / "scripts").mkdir(parents=True)
    handoff_scr = repo / "scripts" / "nk_session_handoff.py"
    handoff_scr.write_text("print('ok')\n", encoding="utf-8")
    kp_aq, key_p, h64 = tmp_path / "aq_z2_latch.key", tmp_path / "v11_sgs.key", "a" * 64
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_v11_sgs"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp_aq))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(key_p))

    assert aq.flush_deferred_z2(repo) is False
    tp_f, rogue_scr = tmp_path / "tp.jsonl", tmp_path / "evil_handoff.py"
    tp_f.write_text('{"type": "USER_INPUT"}\n', encoding="utf-8")
    rogue_scr.write_text("print('evil')\n", encoding="utf-8")
    spawned: list[list[str]] = []
    monkeypatch.setattr(aq.subprocess, "Popen", lambda cmd, **kw: spawned.append(list(cmd)) or SimpleNamespace(pid=1))
    latch = aq.record_deferred_z2_latch(repo, str(tp_f), "cid_z", "MS", 2, str(rogue_scr), key_path=kp_aq)
    ok_flush = aq.flush_deferred_z2(repo, conv_id="cid_z", key_path=kp_aq)
    assert (ok_flush, latch.name, latch.exists(), len(spawned), str(handoff_scr.resolve()) in spawned[0], "--auto-checkpoint" in spawned[0]) == (True, "deferred_z2_cid_z.json", False, 1, True, True)

    grant1 = sgs.issue_session_grant(repo, "cid_u_tamper", h64, h64, max_promotions=3, key_path=key_p)
    usage_p = sgs._resolve_usage_path(repo, grant1["grant_id"])
    sgs.consume_grant_promotion(repo, "cid_u_tamper", grant1["grant_id"], "b1", key_path=key_p)
    raw_u = json.loads(usage_p.read_text(encoding="utf-8"))
    usage_p.write_text(json.dumps({**raw_u, "used_promotions": 0}), encoding="utf-8")
    ver_t = sgs.verify_session_grant(repo, "cid_u_tamper", key_path=key_p)
    assert (ver_t["valid"], ver_t["reason"]) == (False, "usage_hmac_mismatch")
    with pytest.raises(ValueError, match="manomesso"):
        sgs.issue_session_grant(repo, "cid_u_tamper", h64, h64, key_path=key_p)

    grant2 = sgs.issue_session_grant(repo, "cid_rev_lock", h64, h64, max_promotions=3, key_path=key_p)
    sgs.revoke_session_grant(repo, "cid_rev_lock", reason="sec_halt", key_path=key_p)
    usage2_p = sgs._resolve_usage_path(repo, grant2["grant_id"])
    raw_u2 = json.loads(usage2_p.read_text(encoding="utf-8"))
    usage2_p.write_text(json.dumps({**raw_u2, "revoked": False}), encoding="utf-8")
    assert sgs.verify_session_grant(repo, "cid_rev_lock", key_path=key_p)["reason"] == "usage_hmac_mismatch"
    usage2_p.write_text(json.dumps(raw_u2), encoding="utf-8")
    with pytest.raises(ValueError, match="revocato"):
        sgs.issue_session_grant(repo, "cid_rev_lock", h64, h64, key_path=key_p)
    assert aq.maybe_issue_host_session_grant(repo, "cid_rev_lock", h64, key_path=key_p) is None
    reissued = sgs.issue_session_grant(repo, "cid_rev_lock", h64, h64, key_path=key_p, allow_reissue_revoked=True)
    assert sgs.verify_session_grant(repo, "cid_rev_lock", key_path=key_p)["grant_id"] == reissued["grant_id"]


@pytest.mark.fast
def test_g0_somega_evidence_cache_and_runner_cache_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre fingerprint, TTL expiry, JSON corrotto, LRU eviction e cache hit/miss runner."""
    from _internal import platform_runner_cache as prc
    from _internal.nk_common import evidence_cache as ec, report_signing as rs

    repo = tmp_path / "repo_ec_full"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "scripts" / "m.py").write_text("A = 1\n", encoding="utf-8")
    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(tmp_path / "ec_f"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "ec_f.key"))

    fp1 = ec.compute_prod_tree_fingerprint(repo)
    (repo / "scripts" / "m.py").write_text("A = 12345\n", encoding="utf-8")
    fp2 = ec.compute_prod_tree_fingerprint(repo)
    assert (fp1 != fp2, ec.write_cached_evidence(repo, "a" * 64, {"ok": True}, command_kind="pytest_isolated", no_cache=True)) == (True, False)

    k1 = ec.build_evidence_cache_key("0123456789ab", "l1", "a" * 64, "pytest_isolated", "b" * 64, "c" * 64, profile="pytest", prod_tree_fingerprint=fp2)
    ec.write_cached_evidence(repo, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    c_file = ec.resolve_evidence_cache_dir(repo)[0] / f"{k1}.json"
    env_raw = json.loads(c_file.read_text(encoding="utf-8"))
    env_raw.pop("report_signature", None)
    c_file.write_text(json.dumps(rs.sign_report_payload("cache", env_raw, repo, "a" * 64, issued_at=time.time() - 10.0)), encoding="utf-8")
    miss_ttl = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, ttl_sec=1.0)
    assert (miss_ttl is None, c_file.exists()) == (True, False)

    ec.write_cached_evidence(repo, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    miss_stg = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="f" * 64)
    c_file.write_text("{corrupt", encoding="utf-8")
    miss_bad = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    assert (miss_stg is None, miss_bad is None, ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", no_cache=True) is None) == (True, True, True)

    calls: list[int] = []

    def _run_stub(**_kw: Any) -> dict[str, Any]:
        calls.append(1)
        return {"exit_code": 0, "success": True}

    args = SimpleNamespace(timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=True, verify_holdout=False, no_cache=False)
    r1 = prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), _run_stub)
    r2 = prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), _run_stub)
    args_nc = SimpleNamespace(timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=True, verify_holdout=False, no_cache=True)
    r3 = prc.run_pytest_isolated_with_cache(args_nc, repo, ("tests/test_g0_fast.py",), (), _run_stub)
    assert (len(calls), r1.get("cache_hit", False), r2.get("cache_hit", False), r3.get("cache_hit", False)) == (2, False, True, False)


@pytest.mark.fast
def test_g0_somega_nvme_base_cache_sync_prune_and_clone(tmp_path: Path) -> None:
    """[S-OMEGA] Copre sync_nvme_base_cache, racy-mtime hit, prune stale, clone e guardia reparse."""
    from _internal.nk_common import nvme_base_cache as nbc

    proj = tmp_path / "proj_nbc"
    (proj / "scripts" / "sub").mkdir(parents=True)
    (proj / "scripts" / "__pycache__").mkdir(parents=True)
    (proj / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (proj / "scripts" / "sub" / "b.py").write_text("B = 2\n", encoding="utf-8")
    (proj / "scripts" / "__pycache__" / "c.pyc").write_bytes(b"pyc")
    (proj / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    cache_root = tmp_path / "base_cache"

    ignore_fn = lambda _d, names: {n for n in names if n == "__pycache__"}
    root_flt = lambda p: p.name == "pytest.ini"
    safe_dir = lambda p, _r: p.is_dir() and not nbc.is_reparse_entry(p)

    b1 = nbc.sync_nvme_base_cache(proj, ("scripts",), ignore_fn, root_flt, safe_dir, cache_root=cache_root)
    b2 = nbc.sync_nvme_base_cache(proj, ("scripts",), ignore_fn, root_flt, safe_dir, cache_root=cache_root)
    assert (b1 == b2, (b1 / "scripts" / "a.py").is_file(), (b1 / "pytest.ini").is_file(), (b1 / "scripts" / "__pycache__").exists()) == (True, True, True, False)

    (proj / "scripts" / "a.py").write_text("A = 999\n", encoding="utf-8")
    (proj / "scripts" / "sub" / "b.py").unlink()
    nbc.sync_nvme_base_cache(proj, ("scripts",), ignore_fn, root_flt, safe_dir, cache_root=cache_root)
    mirror = tmp_path / "mirror_nbc"
    nbc.clone_nvme_base_to_mirror(b1, mirror, repo_root_hint=proj)
    assert ((b1 / "scripts" / "sub").exists(), (mirror / "scripts" / "a.py").read_text(encoding="utf-8"), (mirror / "pytest.ini").is_file()) == (False, "A = 999\n", True)

    rep_m = tmp_path / "rep_mirror"
    _mk_reparse_dir(rep_m, tmp_path / "outside_nbc")
    try:
        with pytest.raises(OSError, match="Reparse"):
            nbc.clone_nvme_base_to_mirror(b1, rep_m, repo_root_hint=proj)
    finally:
        _rm_reparse_dir(rep_m)


@pytest.mark.fast
def test_g0_somega_v11_grant_scope_fields_and_key_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-072][S-OMEGA v1.1] Copre validazioni scope_prefixes, cap, key_path e _check_grant_fields."""
    from _internal.nk_common import nvme_storage_guards as nsg, session_grant_store as sgs

    with pytest.raises(ValueError, match="fuori range"):
        sgs._validate_positive_cap(0, 10, "ttl")
    with pytest.raises(ValueError, match="fuori range"):
        sgs._validate_positive_cap(True, 10, "ttl")
    assert all(sgs._is_safe_scope_item(x) is None for x in (123, "/abs", "../x", "a./b", "C:/win", "scripts/a\x00b"))
    assert sgs._is_safe_scope_item("./scripts/a.py") == "scripts/a.py"
    bad_j, list_j = tmp_path / "bad_sgs.json", tmp_path / "list_sgs.json"
    bad_j.write_text("{bad", encoding="utf-8")
    list_j.write_text("[1, 2]", encoding="utf-8")
    norm_bad = (sgs._normalize_safe_scope_prefixes(("tests/",), require_list=True), sgs._normalize_safe_scope_prefixes([], require_list=False), sgs._normalize_safe_scope_prefixes(["/abs"]))
    assert (norm_bad == (None, None, None), sgs._verify_usage_hmac_valid({"hmac_sha256": "a" * 64}, None), sgs._read_strict_json_dict(bad_j), sgs._read_strict_json_dict(list_j)) == (True, False, None, None)

    repo, lapp = tmp_path / "repo_v11_chk", tmp_path / "lapp_v11_chk"
    repo.mkdir()
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_SESSION_GRANT_HMAC_KEY_PATH", raising=False)
    assert (lapp / "nk_hub").resolve() in sgs.resolve_session_grant_hmac_key_path().parents

    key_p, h64 = tmp_path / "v11_chk.key", "a" * 64
    with pytest.raises(ValueError, match="SHA-256"):
        sgs.issue_session_grant(repo, "cid_badsha", "bad", h64, key_path=key_p)
    with pytest.raises(ValueError, match="scope_prefixes"):
        sgs.issue_session_grant(repo, "cid_badscope", h64, h64, scope_prefixes=["/abs"], key_path=key_p)
    grant = sgs.issue_session_grant(repo, "cid_chk", h64, h64, key_path=key_p)
    chk_got = (
        sgs._check_grant_fields(dict(grant, allowed_tier="TIER_C"), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(dict(grant, grant_id="bad id!"), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(dict(grant, scope_prefixes=["/abs"]), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(grant, "cid_chk", grant["repo_hash12"], "b" * 64, None),
        sgs._check_grant_fields(dict(grant, expires_at=1.0, issued_at=2.0), "cid_chk", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(grant, "cid_chk", grant["repo_hash12"], None, grant["expires_at"] + 10.0),
    )
    assert chk_got == ("binding_or_tier_mismatch", "invalid_grant_bounds", "invalid_scope_prefixes", "plan_sha256_mismatch", "invalid_timestamps", "grant_expired")


@pytest.mark.fast
def test_g0_somega_v11_command_ledger_entry_and_lock_reap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA v1.1] Copre validazione _validate_single_entry in command_ledger e reap PIDFileLock."""
    from _internal.nk_common import command_ledger as cl, ledger_lock_io as lli, nvme_storage_guards as nsg, win32_mutex as wm

    repo = tmp_path / "repo_cl_reap"
    repo.mkdir()
    lapp = tmp_path / "lapp_cl_reap"
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(lapp))
    monkeypatch.delenv("NK_COMMAND_LEDGER_PATH", raising=False)
    assert (lapp / "nk_hub" / "ledgers").resolve() in cl.resolve_command_ledger_path(repo).parents

    with pytest.raises(ValueError, match="assente"):
        cl._read_key_bytes(tmp_path / "missing_cl.key")
    empty_clk = tmp_path / "empty_cl.key"
    empty_clk.write_bytes(b"   ")
    with pytest.raises(ValueError, match="vuota"):
        cl._read_key_bytes(empty_clk)

    kb, r_hash = b"k" * 32, wm.repo_path_hash12(repo.resolve())
    base_e: Dict[str, Any] = {"seq": 1, "repo_hash12": r_hash, "exit_code": 0, "prev_hash": "0" * 64}
    base_e["record_hash"] = cl._compute_record_hash(base_e)
    base_e["hmac_sha256"] = cl._compute_entry_hmac(base_e, kb)
    assert cl._validate_single_entry(base_e, 1, "0" * 64, r_hash, kb) is None
    assert "non dict" in str(cl._validate_single_entry([], 1, "0" * 64, r_hash, kb))
    assert "seq" in str(cl._validate_single_entry({**base_e, "seq": True}, 1, "0" * 64, r_hash, kb))
    assert "binding" in str(cl._validate_single_entry({**base_e, "repo_hash12": "0" * 12}, 1, "0" * 64, r_hash, kb))
    assert "exit_code" in str(cl._validate_single_entry({**base_e, "exit_code": True}, 1, "0" * 64, r_hash, kb))
    assert "prev_hash" in str(cl._validate_single_entry({**base_e, "prev_hash": "1" * 64}, 1, "0" * 64, r_hash, kb))
    assert "record_hash" in str(cl._validate_single_entry({**base_e, "record_hash": "1" * 64}, 1, "0" * 64, r_hash, kb))
    assert "hmac_sha256" in str(cl._validate_single_entry({**base_e, "hmac_sha256": "1" * 64}, 1, "0" * 64, r_hash, kb))

    reap_lk = lli.PIDFileLock(tmp_path / "reap_test.lock", stale_timeout_sec=2.0)
    reap_p = reap_lk.lock_file.with_name(f".{reap_lk.lock_file.name}.reap")
    reap_p.write_text("", encoding="utf-8")
    old_t = time.time() - 10.0
    os.utime(reap_p, (old_t, old_t))
    reap_lk._claim_stale_lock(os.getpid(), ("__corrupt__",))
    assert not reap_p.exists()


@pytest.mark.fast
def test_g0_opt700_promoter_reparse_and_tier_a_broker(tmp_path: Path) -> None:
    """[OPT-700] Copre promoter reparse chain pre-resolve e broker TIER_A vs sandbox obbligatorio."""
    from _internal.win32_2pc_engine import promoter as pr
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    w2 = load_nk_script_module("win32_2pc_engine")
    repo = tmp_path / "repo_pr_700"
    (repo / "tests").mkdir(parents=True)
    (repo / ".staging" / "docs").mkdir(parents=True)
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / "tests" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    doc_f = repo / ".staging" / "docs" / "note.md"
    doc_f.write_text("# ok\n", encoding="utf-8")
    scr_f = repo / ".staging" / "scripts" / "x.py"
    scr_f.write_text("x = 1\n", encoding="utf-8")
    del_m = repo / ".staging" / ".deleted_files.json"

    assert pr._is_broker_tier_a_only_batch(repo, repo / ".staging", [doc_f], del_m) is True
    assert pr._is_broker_tier_a_only_batch(repo, repo / ".staging", [doc_f, scr_f], del_m) is False
    assert w2._validate_broker_stdin_fields("v2-bound:tok", "cid_1", None, require_sandbox_report=False) == ("v2-bound:tok", "cid_1")
    with pytest.raises(TwoPhaseCommitError, match="sandbox_report"):
        w2._validate_broker_stdin_fields("v2-bound:tok", "cid_1", None, require_sandbox_report=True)

    assert pr._assert_no_reparse_in_rel_chain(repo, "tests/ok.py") == repo / "tests" / "ok.py"
    junc = repo / "tests" / "junc_700"
    _mk_reparse_dir(junc, tmp_path / "out_pr_700")
    try:
        with pytest.raises(TwoPhaseCommitError, match="Reparse"):
            pr._assert_no_reparse_in_rel_chain(repo, "tests/junc_700/x.py")
    finally:
        _rm_reparse_dir(junc)


@pytest.mark.fast
def test_g0_opt700_lock_refreeze_and_tier_classifier(tmp_path: Path) -> None:
    """[OPT-700] Copre lock_refreeze lowercase/reparse/no_dup e tier_classifier conftest + ext app."""
    from _internal.win32_2pc_engine import lock_refreeze as lr, tier_classifier as tc
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    repo = tmp_path / "repo_lr_700"
    (repo / "nk_tracking").mkdir(parents=True)
    m_t = lr._map_rel_to_lock_keys(repo, "Tests/Sub/test_x.py")
    m_s = lr._map_rel_to_lock_keys(repo, "Scripts/a.py")
    assert (m_t.get("oracle_lock.json"), m_s.get("governance_lock.json")) == ("Sub/test_x.py", "a.py")

    tc_res = tc.classify_staging_tier(repo, ["tests/conftest.py", "tests/sub/conftest.py"])
    ta_res = tc.classify_staging_tier(repo, ["docs/guide.md"])
    assert (tc_res["effective_tier"], tc_res["broker_eligible"], len(tc_res["tier_c_paths"]), ta_res["effective_tier"]) == ("TIER_C", False, 2, "TIER_A")

    lr.assert_refreeze_authorized(repo.resolve(), ["tests/test_ok.py"], has_valid_gov_token=False, attested_tier_b=True)
    with pytest.raises(TwoPhaseCommitError, match="TIER_C"):
        lr.assert_refreeze_authorized(repo.resolve(), ["tests/conftest.py"], has_valid_gov_token=False, attested_tier_b=True)

    ext_app = tmp_path / "NK Proget" / "Locale" / "MyApp700"
    (ext_app / "nk_tracking").mkdir(parents=True)
    (ext_app / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")
    (ext_app / "src_app").mkdir()
    ext_tier = tc.classify_staging_tier(ext_app, ["src_app/main.py", "tests/test_app.py"])
    assert (tc._is_hub_repository_root(ext_app), ext_tier["effective_tier"]) == (False, "TIER_A")

    dup_lk = repo / "nk_tracking" / "oracle_lock.json"
    dup_lk.write_text('{"files":{"a.py":"' + ("0" * 64) + '"},"files":{}}', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="duplicata"):
        lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", dup_lk, [], [])


@pytest.mark.fast
def test_g0_opt700_tier_ast_closure_and_oracle_cache(tmp_path: Path) -> None:
    """[OPT-700] Copre chiusura AST dinamica/SyntaxError fail-closed e cache memoizzata oracle_lock."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = tmp_path / "repo_ast_700"
    (repo / "scripts" / "_internal").mkdir(parents=True)
    (repo / ".staging" / "scripts").mkdir(parents=True)
    for mod_name in ("dyn_a", "dyn_b", "dyn_c", "dyn_d", "dyn_e"):
        (repo / "scripts" / "_internal" / f"{mod_name}.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "scripts" / "other.py").write_text("Y = 1\n", encoding="utf-8")
    (repo / "scripts" / "platform_runner.py").write_text(
        'import importlib, importlib.util, runpy\nMOD_C: str = "_internal.dyn_c"\n__import__("_internal.dyn_a")\n'
        'importlib.import_module(name="_internal.dyn_b")\nimportlib.import_module(MOD_C)\n'
        'runpy.run_module("_internal.dyn_d")\nimportlib.util.spec_from_file_location("e", "scripts/_internal/dyn_e.py")\n',
        encoding="utf-8",
    )
    res_dyn = tc.classify_staging_tier(repo, [*(f"scripts/_internal/dyn_{c}.py" for c in "abcde"), "scripts/other.py"])
    assert {f"scripts/_internal/dyn_{c}.py" for c in "abcde"}.issubset(set(res_dyn["tier_c_paths"]))
    assert "scripts/other.py" in res_dyn["tier_b_paths"]

    (repo / ".staging" / "scripts" / "platform_runner.py").write_text("def broken(:\n", encoding="utf-8")
    res_syn = tc.classify_staging_tier(repo, ["docs/ok.md"], staging_dir=repo / ".staging")
    assert (res_syn["effective_tier"], res_syn["reason"]) == ("TIER_C", "tier_c_verifier_closure_syntax_error")

    ol.clear_lf_sha256_cache()
    f_eol = tmp_path / "eol_700.txt"
    f_eol.write_bytes(b"a\r\nb\r\n")
    h1, h2 = ol.compute_lf_sha256(f_eol), ol.compute_lf_sha256(f_eol)
    c_len = len(ol._LF_SHA256_CACHE)
    f_eol.write_bytes(b"a\nb\nchanged\n")
    h3 = ol.compute_lf_sha256(f_eol)
    ol.clear_lf_sha256_cache()
    assert (h1 == h2, h1 != h3, c_len >= 1, len(ol._LF_SHA256_CACHE)) == (True, True, True, 0)


@pytest.mark.fast
def test_g0_opt700_mcp_integrity_and_handlers_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[OPT-700] Copre nk_sovereign_mcp integrity/LSP/_is_reparse e validazioni handlers_core."""
    import hashlib
    import io
    from _internal.nk_sovereign_mcp import handlers_core as hc

    mcp = load_nk_script_module("nk_sovereign_mcp")
    assert mcp._read_lsp_headers(io.BytesIO(b"\r\n"), b"Content-Length: 2") == 2
    with pytest.raises(mcp._RpcFramingError, match="blank-line"):
        mcp._read_lsp_headers(io.BytesIO(b"X-Other: 1\r\n" * 33), b"Content-Length: 2")

    assert mcp._is_reparse(tmp_path / "absent_700.py") is False
    with monkeypatch.context() as mp:
        mp.setattr(mcp.os, "lstat", lambda _p: _raise_exc(PermissionError, "denied"))
        assert mcp._is_reparse(tmp_path) is True

    with pytest.raises(RuntimeError, match="scripts"):
        mcp._verify_self_integrity(WORKSPACE_ROOT, tmp_path / "wrong_scripts")

    repo_m = tmp_path / "repo_mcp_700"
    (repo_m / "nk_tracking").mkdir(parents=True)
    (repo_m / "scripts").mkdir()
    fmap = {"nk_sovereign_mcp.py": "a" * 64}
    comb = hashlib.sha256(json.dumps(fmap, sort_keys=True).encode("utf-8")).hexdigest()
    (repo_m / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"files": fmap, "combined_sha256": comb}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="assente da governance_lock.json"):
        mcp._verify_self_integrity(repo_m, repo_m / "scripts")

    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "cl_700.jsonl"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "rk_700.key"))
    cmd = hc._py_cmd(WORKSPACE_ROOT, "preflight_health_check.py", "--json")
    r_dash = hc.dispatch_tool_call("nk_verify_nvme", {"action": "pytest_isolated", "targets": ["-k"], "repo_root": str(WORKSPACE_ROOT), "conv_id": "cid_700"}, WORKSPACE_ROOT)
    r_prof = hc.dispatch_tool_call("nk_verify_nvme", {"action": "rsi_convergence", "profile": "evil", "repo_root": str(WORKSPACE_ROOT), "conv_id": "cid_700"}, WORKSPACE_ROOT)
    r_prom = hc.dispatch_tool_call("nk_promote_and_refreeze", {"repo_root": str(WORKSPACE_ROOT)}, WORKSPACE_ROOT)
    r_grnt = hc.dispatch_tool_call("nk_session_grant_control", {"action": "status", "repo_root": str(WORKSPACE_ROOT)}, WORKSPACE_ROOT)
    q_clamp = hc._build_queue_init_state({"max_promotions": 10}, "cid_700", "l1", {"max_promotions": 3})
    assert (cmd[:6], r_dash["status"], r_prof["status"], r_prom["reason"], r_grnt["reason"], q_clamp["max_promotions"]) == (
        [sys.executable, "-I", "-B", "-u", "-X", "utf8"], "DENIED", "DENIED", "missing_or_invalid_conv_id", "missing_or_invalid_conv_id", 3,
    )


@pytest.mark.fast
def test_g0_opt700_exec_and_broker_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[OPT-700] Copre handlers_exec fail-closed e token_broker DAST holdout + RSI unmeasured."""
    from _internal.nk_common import report_signing as rs
    from _internal.nk_sovereign_mcp import handlers_exec as he, token_broker as tb

    assert (he._win32_kernel32() is he._win32_kernel32(), he._parse_stdout_json('log\n{"a": 1}'), he._parse_stdout_json('{"a": 1, "a": 2}')) == (True, {"a": 1}, None)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "rk_ex_700.key"))
    with monkeypatch.context() as mp:
        mp.setattr(he, "append_ledger_entry", lambda *_a, **_k: _raise_exc(OSError, "led fail"))
        rcpt = he.build_signed_mcp_receipt(tmp_path, tool_name="t", status="OK", conv_id="cid_700")
        assert (rcpt["status"], "ledger_error" in rcpt["details"]) == ("ERROR", True)

    assert tb._has_dast_holdout_or_evaluator({"profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}) is True
    assert tb._has_dast_holdout_or_evaluator({"holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}) is False
    assert tb._has_dast_holdout_or_evaluator({"profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": False}}) is False
    stg_sha = "e" * 64
    base_rsi = {"passed": True, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "g_hard": 1, "q_v2": 100.0, "conflict_detected": False, "gaming_penalty": 0}
    r_bad = rs.sign_report_payload("rsi", {**base_rsi, "unmeasured_reasons": ["skipped"]}, tmp_path, stg_sha)
    r_ok = rs.sign_report_payload("rsi", {**base_rsi, "unmeasured_reasons": []}, tmp_path, stg_sha)
    assert ("unmeasured_reasons" in str(tb._verify_rsi_proof(tmp_path, stg_sha, r_bad, None, has_code_files=False)), tb._verify_rsi_proof(tmp_path, stg_sha, r_ok, None, has_code_files=False)) == (True, None)


@pytest.mark.fast
def test_c005_gt14_envelope_sast_and_holdout_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-005][C-010] Copre gt14_envelope digest/pack/write, sast_scanner fail-closed e holdout_verify."""
    from _internal.dast_sandbox_runner import holdout_verify as hv
    from _internal.nk_common import gt14_envelope as ge
    from _internal.rsi_convergence_engine import sast_scanner as ss

    tiers = (ge._derive_certification_tier("PASS", 1, None), ge._derive_certification_tier("FAIL", 0, None), ge._derive_certification_tier("PASS", 1, "custom"))
    assert (tiers, ge.default_gt14_pointer_uri("pack.json", tmp_path).endswith("/pack.json")) == (("CERTIFIED_PASS", "FAIL", "CUSTOM"), True)
    huge_metrics: dict[str, object] = {f"k_{i}": "x" * 120 for i in range(12)}
    huge_metrics["nested"] = {"a": 1}
    dig = ge.build_gt14_exec_digest("PASS", 1, huge_metrics, ["finding " + ("y" * 100)] * 5, max_tokens=110)
    assert (dig["passed"], dig["findings_truncated"] >= 2, dig.get("metrics_truncated")) == (True, True, True)
    wins = [{"file": "f0.py", "line": 0, "snippet": "a" * 300}] * 4
    taint = [{"rule": "R0", "detail": "b" * 250}] * 12
    pack = ge.build_gt14_evidence_pack(sbfl_windows=wins, sast_taint_diff=taint, oracle_lock_state={"mismatches": list(range(10))}, extra_evidence={"big": "z" * 500}, max_bytes=900)
    assert (pack["truncated"], "extra_evidence" not in pack, len(pack["sast_taint_diff"]) < 12) == (True, True, True)
    res = ge.write_gt14_two_tier_envelope("PASS", 1, {"tests": 10}, ["ok"], diag_dir=tmp_path, run_id="run:01!", sbfl_windows=["raw"])
    assert Path(res["evidence_pack_path"]).is_file() and Path(res["exec_digest_path"]).is_file()

    py_up = tmp_path / "UP_700.PY"
    py_up.write_text("x = 1\n", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(ss, "_collect_deleted_and_overlay_files", lambda *_a, **_k: [py_up])
        mp.setattr(ss, "get_ast_guard_validator", lambda: None)
        mp.setattr(ss, "get_report_grounding_validator", lambda: None)
        s_res = ss.scan_sast_and_mojibake_impl(SimpleNamespace(_load_staging_deleted_set=lambda *_a, **_k: set()), tmp_path)
        t_cnt, t_res = ss.audit_tas_reports_impl(SimpleNamespace(_load_staging_deleted_set=lambda *_a, **_k: set()), tmp_path, [], [])
        assert (s_res["passed"], t_cnt == 1, t_res["passed"]) == (False, True, False)

    p_lk, s_lk = tmp_path / "p_lk.json", tmp_path / "s_lk.json"
    p_lk.write_text('{"files":{},"files":{}}', encoding="utf-8")
    s_lk.write_text('{"files":{}}', encoding="utf-8")
    assert "Chiave JSON duplicata" in hv._load_and_compare_lock_pair("oracle_lock.json", p_lk, s_lk)[1][0]


@pytest.mark.fast
def test_g0_fast_api_cache_cli_and_corrupt_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-009] Copre deterministic_api_cache CLI e header parsing."""
    dac = load_nk_script_module("deterministic_api_cache")
    assert (dac._parse_cached_headers(""), dac._parse_cached_headers("{bad"), dac._parse_cached_headers("[1]")) == ({}, {}, {})
    assert dac._parse_cached_headers('{"A": 1}') == {"A": "1"}
    cache = dac.DeterministicApiCache(db_path=tmp_path / "cov_cache.db", ttl_seconds=10.0)
    assert cache.get("https://x.test/miss") is None
    cache.set("https://x.test/ok", 200, "body", headers={"X": "1"})
    assert cache.get("https://x.test/ok") == (200, "body", {"X": "1"})
    assert (cache.health_check(), cache.get_stats()["entries"], cache.clear()) == (True, 1, 1)
    cache.close()
    monkeypatch.setenv("NK_FORCE_NETWORK_REFRESH", "0")
    monkeypatch.delenv("NK_FORCE_NETWORK_REFRESH", raising=False)
    for argv_i in (["d.py", "--scope", "g6cov", "--stats"], ["d.py", "--scope", "g6cov", "--health"], ["d.py", "--scope", "g6cov", "--clear"], ["d.py", "--scope", "g6cov", "--force-refresh"], ["d.py", "--scope", "g6cov"]):
        monkeypatch.setattr(sys, "argv", argv_i)
        assert dac.main() == 0
    monkeypatch.delenv("NK_FORCE_NETWORK_REFRESH", raising=False)
    capsys.readouterr()
