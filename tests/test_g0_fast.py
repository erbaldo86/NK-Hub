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


def test_c009_deterministic_api_cache_wal_ttl_scope_and_threads(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-009: cache SQLite WAL persistente, TTL scaduto, scope isolati e thread-safety."""
    dac = load_nk_script_module("deterministic_api_cache")
    cache = dac.DeterministicApiCache(db_path=tmp_path / "api_main.db", ttl_seconds=60.0)
    cache.set("/v1/ping", 200, '{"ok":true}', headers={"x-nk": "1"})
    hit = cache.get("/v1/ping")
    assert hit == (200, '{"ok":true}', {"x-nk": "1"})
    assert cache.health_check() is True
    assert cache.get("/v1/ping", force_refresh=True) is None
    _run_concurrent_cache_writes(cache, 4)
    assert cache.get_stats()["entries"] == 5
    assert cache.clear() == 5
    cache.close()

    exp_cache = dac.DeterministicApiCache(db_path=tmp_path / "api_exp.db", ttl_seconds=-1.0)
    exp_cache.set("/v1/stale", 200, "old")
    assert exp_cache.get("/v1/stale") is None
    exp_cache.close()

    sc1 = dac.DeterministicApiCache(scope="g0_scope_a")
    sc2 = dac.DeterministicApiCache(scope="g0_scope_b")
    sc1.set("/only_a", 200, "A")
    assert sc2.get("/only_a") is None
    assert sc1.db_path != sc2.db_path
    sc1.close()
    sc2.close()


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
        assert ok_lock.acquire(timeout_sec=0.0) is True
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


def test_c009_lane_registry_and_ast_exports_branches(tmp_path: Path) -> None:
    """Verifica C-009: lifecycle lane_registry (register/claim/refresh/release) e ast_exports."""
    from _internal.nk_common import ast_exports as ae, lane_registry as lr

    assert lr.is_valid_owner_cid("auto") is False
    assert lr.is_valid_owner_cid("default_1") is False
    assert lr.is_valid_owner_cid("cid_g0_owner") is True
    reg = lr.register_lane(tmp_path, "g0_lane", "cid_owner", claim_ttl_sec=20.0, base_repo_seq=1, declared_write_set=["tests/a.py"])
    claimed = lr.claim_lane(tmp_path, "g0_lane", "cid_child", reg["claim_secret"], parent_cid="cid_owner")
    assert claimed["claimed_by"] == "cid_child"
    assert lr.verify_lane_access(tmp_path, "g0_lane", "cid_child") == (True, "authorized_child")
    assert lr.verify_lane_access(tmp_path, "g0_lane", "cid_stranger") == (False, "foreign_cid_denied")
    assert lr.verify_lane_access(tmp_path, "bad lane!", "cid_owner") == (False, "invalid_lane_id")
    assert lr.refresh_lane_claim(tmp_path, "g0_lane", "cid_owner")["last_heartbeat_by"] == "cid_owner"
    assert lr.list_active_lanes(tmp_path, redact_owner=True)["g0_lane"]["owner_cid"] == "<redacted>"
    with pytest.raises(ValueError):
        lr.register_lane(tmp_path, "g0_lane2", "cid_owner", claim_ttl_sec=99.0, base_repo_seq=1)
    with pytest.raises(PermissionError):
        lr.register_lane(tmp_path, "g0_lane", "cid_other", base_repo_seq=1)
    assert lr.release_lane(tmp_path, "g0_lane", "cid_owner") is True

    facade = _build_ast_exports_fixture(tmp_path)
    tree = ast.parse(facade.read_text(encoding="utf-8"))
    assert ae.extract_lazy_export_map(tree) == {"LazyPkg": "_internal.demo_pkg", "StrMod": "_internal.demo_pkg.models"}
    assert ae.collect_exported_class_names(tree, facade) == ["DirectCls", "ExportedModel", "LazyPkg", "StrMod"]


def test_d3b_gc_stale_parallel_dirs_protects_active_expired_and_corrupt_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Protegge lane attive live e PID corrotti rimuovendo lane attive scadute durante GC parallel dirs."""
    from _internal.nk_common.parallel_cli_ops import gc_stale_nk_parallel_dirs

    par_dir = tmp_path / "par_d3b"
    par_dir.mkdir(parents=True)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_dir))
    old_ts = time.time() - 7200.0
    future_ts = time.time() + 3600.0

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

    gc_res = gc_stale_nk_parallel_dirs(max_age_hours=1.0)
    assert sorted(gc_res["removed"]) == ["dead_pid_q", "expired_active_lane", "inactive_lane"]
    assert {"live_active_lane", "corrupt_pid_q"}.issubset(set(gc_res["skipped"]))
    assert ((par_dir / "live_active_lane").is_dir(), (par_dir / "corrupt_pid_q").is_dir(), (par_dir / "expired_active_lane").exists()) == (True, True, False)


def test_parallel_cli_ops_gc_missing_reparse_fresh_and_staged_discover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Copre GC su dir mancante/fresca e discovery write-set staged lanes."""
    from _internal.nk_common.parallel_cli_ops import _discover_staged_lanes_write_sets, gc_stale_nk_parallel_dirs

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "missing_par_gc"))
    res_miss = gc_stale_nk_parallel_dirs(max_age_hours=1.0)
    assert (res_miss["removed"], res_miss["skipped"], res_miss["removed_count"]) == ([], [], 0)

    par_gc = tmp_path / "par_gc_real"
    par_gc.mkdir(parents=True)
    fresh_d = par_gc / "fresh_dir"
    fresh_d.mkdir()
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_gc))
    res_fresh = gc_stale_nk_parallel_dirs(max_age_hours=1.0)
    assert ("fresh_dir" in res_fresh["skipped"], res_fresh["removed_count"], fresh_d.is_dir()) == (True, 0, True)

    repo = tmp_path / "repo_disc"
    lane_d = repo / ".staging" / "lanes" / "lane_disc"
    (lane_d / "scripts" / "__pycache__").mkdir(parents=True)
    (lane_d / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (lane_d / "scripts" / ".gitkeep").write_text("", encoding="utf-8")
    (lane_d / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"0")
    ws_map = _discover_staged_lanes_write_sets(repo)
    assert ws_map.get("lane_disc") == ["scripts/ok.py"]


def test_parallel_cli_ops_active_lease_gc_and_registered_discover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Copre GC skip lease attiva backdated e discover lane registrata senza .staging/lanes."""
    from _internal.nk_common import parallel_cli_ops as pco
    from _internal.nk_common.lane_registry import register_lane

    par_dir = tmp_path / "par_active"
    keep_d, stale_d = par_dir / "keep_lane", par_dir / "stale_old"
    keep_d.mkdir(parents=True)
    stale_d.mkdir(parents=True)
    old_ts = time.time() - 7200.0
    os.utime(keep_d, (old_ts, old_ts))
    os.utime(stale_d, (old_ts, old_ts))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_dir))
    monkeypatch.setattr(
        pco, "list_active_leases",
        lambda prune_dead=True: [{"lane_id": "keep_lane", "repo_root": str(tmp_path), "pid": os.getpid()}],
    )
    res = pco.gc_stale_nk_parallel_dirs(max_age_hours=1.0)
    repo2 = tmp_path / "repo_reg_only"
    (repo2 / ".staging").mkdir(parents=True)
    register_lane(repo2, "lane_reg", "cid_reg_1234", declared_write_set=["scripts/reg.py"])
    ws2 = pco._discover_staged_lanes_write_sets(repo2)
    assert (
        "stale_old" in res["removed"], "keep_lane" in res["skipped"],
        keep_d.is_dir(), not stale_d.exists(), ws2 == {"lane_reg": ["scripts/reg.py"]},
        pco._is_queue_item_active("not_a_dict", set()),
        pco._is_queue_item_active({"pid": 1}, {1}),
        pco._is_queue_item_active({"pid": 0}, {0}),
    ) == (True, True, True, True, True, False, True, False)


def test_c010_grid_tia_rev_graph_cache_boundary_16(tmp_path: Path) -> None:
    """Verifica C-010: _REV_GRAPH_CACHE con 15 sentinelle accetta una nuova voce senza eviction."""
    from _internal.nk_common import grid_tia as gt

    (tmp_path / "scripts").mkdir(parents=True, exist_ok=True)
    (tmp_path / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
    saved = dict(gt._REV_GRAPH_CACHE)
    try:
        gt._REV_GRAPH_CACHE.clear()
        gt._REV_GRAPH_CACHE.update({(f"k_{i}", None, ()): ({}, []) for i in range(15)})
        gt._build_reverse_import_graph(tmp_path)
        assert len(gt._REV_GRAPH_CACHE) == 16
        assert ("k_0", None, ()) in gt._REV_GRAPH_CACHE
    finally:
        gt._REV_GRAPH_CACHE.clear()
        gt._REV_GRAPH_CACHE.update(saved)


def test_c010_grid_tia_non_py_test_path_does_not_impact_grid() -> None:
    """Verifica C-010: path tests/test_g* non .py non impatta griglie ne genera effetti spuri."""
    from _internal.nk_common import grid_tia as gt

    manifest = gt.load_grid_manifest(WORKSPACE_ROOT)
    impacted_grids, reasons, unmapped = gt._collect_impact_reasons(
        manifest, ["tests/test_g1_notes.txt"], set()
    )
    assert "G1" not in impacted_grids
    assert impacted_grids == set()
    assert reasons == []
    assert unmapped == []


def test_c009_resolve_worker_count_single_file_skips_env_lookup() -> None:
    """Verifica C-009: resolve_worker_count(1, spy) ritorna 1 senza accedere a env."""
    from _internal.nk_common import pytest_parallel as pp

    spy = _SpyEnvMapping()
    assert pp.resolve_worker_count(1, spy) == 1
    assert spy.calls == 0


def test_c009_detect_async_pytest_needed_ini_and_files(tmp_path: Path) -> None:
    """Verifica C-009: detect_async_pytest_needed distingue config/test sync vs coroutine marker."""
    from _internal.nk_common import pytest_parallel as pp

    m_asy = "async" + "io"
    m_any = "any" + "io"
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

    (ws_sync / "coro_test.py").write_text(
        f"import pytest\n@pytest.mark.{m_asy}\nasync def test_a() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    assert pp.detect_async_pytest_needed(ws_sync, ["coro_test.py"]) is True

    abs_any = tmp_path / "abs_coro_test.py"
    abs_any.write_text(f"import pytest\npytestmark = pytest.mark.{m_any}\n", encoding="utf-8")
    assert pp.detect_async_pytest_needed(ws_sync, [str(abs_any)]) is True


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


def test_c010_grid_tia_hooks_stress_relative_and_annassign(tmp_path: Path) -> None:
    """Verifica C-010: hooks.json -> FULL_GRID, stress -> G1, import relativi, from pkg import submod e AnnAssign."""
    from _internal.nk_common import grid_tia as gt

    mini_ws = _build_mini_tia_ws(tmp_path)
    plan_hooks = gt.select_grid_targets(mini_ws, [".agents/plugins/nk-gate/hooks.json"], tier="T1")
    plan_stress = gt.select_grid_targets(mini_ws, ["tests/stress/test_g1_stress.py"], tier="T1")
    assert plan_hooks.mode == "FULL_GRID"
    assert "FAIL_CLOSED_TRIGGER:.agents/plugins/nk-gate/hooks.json" in plan_hooks.fail_closed_reasons
    assert (plan_stress.mode, "G1" in plan_stress.impacted_grids) == ("GRID_SELECTIVE", True)

    pkg_g1 = mini_ws / "scripts/_internal/win32_2pc_engine"
    pkg_g0 = mini_ws / "scripts/_internal/nk_common"
    pkg_g1.mkdir(parents=True, exist_ok=True)
    pkg_g0.mkdir(parents=True, exist_ok=True)
    for p in (pkg_g1 / "__init__.py", pkg_g0 / "__init__.py", pkg_g1 / "wal.py", pkg_g0 / "paths.py", pkg_g0 / "grid_tia.py"):
        p.write_text("X = 1\n", encoding="utf-8")
    (pkg_g1 / "engine.py").write_text('from . import wal\nfrom _internal.nk_common import paths\n_LAZY_EXPORT_MAP: dict[str, str] = {"G": "_internal.nk_common.grid_tia"}\n', encoding="utf-8")
    gt._REV_GRAPH_CACHE.clear()
    rev, errs = gt._build_reverse_import_graph(mini_ws)
    assert errs == []
    assert "scripts/_internal/win32_2pc_engine/engine.py" in rev.get("scripts/_internal/win32_2pc_engine/wal.py", set())
    assert "scripts/_internal/win32_2pc_engine/engine.py" in rev.get("scripts/_internal/nk_common/paths.py", set())
    assert "scripts/_internal/win32_2pc_engine/engine.py" in rev.get("scripts/_internal/nk_common/grid_tia.py", set())


def test_c010_audit_grid_caps_detects_phantom_paths(tmp_path: Path) -> None:
    """Verifica C-010: audit_grid_caps rileva trigger e target_scripts fantasma assenti su disco."""
    from _internal.nk_common import grid_tia as gt

    ws = _make_phantom_audit_ws(tmp_path)
    rep = gt.audit_grid_caps(ws)
    assert rep.passed is False
    assert "MISSING_TRIGGER_FILE:nk_tracking/ghost_lock.json" in rep.violations
    assert "MISSING_CONTRACT_TARGET:C-011:scripts/ghost_mod.py" in rep.violations


def test_w1_lane_registry_ttl_ro_and_verify_hmac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Verifica lane_registry RO no-mkdir, TTL expiry enforcement, cleanup dir e verify_hmac=True."""
    from _internal.nk_common import commit_train_store as cts, lane_registry as lr

    par_ro = tmp_path / "par_ro_lr"
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_ro))
    repo = tmp_path / "repo_lr_w1"
    repo.mkdir()
    assert lr.verify_lane_access(repo, "l_miss", "cid_owner_1") == (False, "lane_not_registered")
    assert lr.list_active_lanes(repo) == {}
    assert lr.release_lane(repo, "l_miss", "cid_owner_1") is False
    assert not par_ro.exists()

    now_box = [1_750_000_000.0]
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])
    lr.register_lane(repo, "l_ttl", "cid_owner_1", claim_ttl_sec=10.0, base_repo_seq=0)
    now_box[0] += 15.0
    assert lr.verify_lane_access(repo, "l_ttl", "cid_owner_1") == (False, "lane_expired")
    assert lr.list_active_lanes(repo) == {}
    lr.register_lane(repo, "l_ttl", "cid_owner_2", claim_ttl_sec=10.0, base_repo_seq=0)
    assert lr.release_lane(repo, "l_ttl", "cid_owner_2") is True
    assert not lr.resolve_lane_registry_path(repo, create_dir=False).parent.exists()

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


def test_w1_commit_train_store_fast_path_and_torn_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-009] Verifica fast-path O(1) read_commit_train_head e torn-tail recovery vs verify_commit_train_chain."""
    from _internal.nk_common import commit_train_store as cts

    repo = tmp_path / "repo_ct_w1"
    repo.mkdir()
    key_p = tmp_path / "ct_w1.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))
    cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    cts.append_commit_train_entry(repo, batch_id="b2", lane_id="l1", milestone="W1", committed_files=["b.py"], deleted_files=[], staging_manifest_sha256="b" * 64)

    orig_loader = cts._load_history_entries_unlocked
    monkeypatch.setattr(cts, "_load_history_entries_unlocked", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("full scan called")))
    assert cts.read_commit_train_head(repo)["seq"] == 2
    monkeypatch.setattr(cts, "_load_history_entries_unlocked", orig_loader)

    hist_p = cts.resolve_commit_train_paths(repo)[2]
    with open(hist_p, "a", encoding="utf-8", newline="\n") as fh:
        fh.write('{"seq":3,"broken_torn')
    assert cts.read_commit_train_head(repo)["seq"] == 2
    ok_chain, _, _ = cts.verify_commit_train_chain(repo)
    assert ok_chain is False


def test_c001_win32_proc_parse_ports_and_subpath(tmp_path: Path) -> None:
    """[C-001] Copre parse_ports_arg, _is_subpath_str e controllo Online readonly."""
    from _internal.safe_cleanup_dev_servers import win32_proc as wp

    assert wp.parse_ports_arg(None) == list(wp.TARGET_PORTS)
    assert wp.parse_ports_arg("8000, 99999, 8000, abc, 3001") == [8000, 3001]
    assert wp.parse_ports_arg([5000, 0, 5000, 7000]) == [5000, 7000]
    assert wp.parse_ports_arg("invalid") == list(wp.TARGET_PORTS)
    assert wp._is_subpath_str("c:\\ws\\sub", "c:\\ws\\") is True
    assert wp._is_subpath_str("c:\\ws_other", "c:\\ws") is False
    assert wp._is_subpath_str("", "c:\\ws") is False
    assert wp._process_targets_readonly_online("g:\\nk proget\\online\\app", "", "") is True
    assert wp._matches_any_norm_root("g:\\nk proget\\online\\app", "", "", ["g:\\nk proget\\online"]) is False
    assert wp._matches_any_norm_root("c:\\ws\\app", "", "", ["c:\\ws"]) is True


def test_c001_win32_proc_matches_ws_and_scan_lines(tmp_path: Path) -> None:
    """[C-001] Copre _matches_workspace_paths, _parse_scan_line_pairs e _call_target_fn."""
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


def test_c001_win32_proc_is_target_ws_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-001] Copre is_target_workspace_process su PID invalido, CIM cache e psutil."""
    from _internal.safe_cleanup_dev_servers import win32_proc as wp

    ws = tmp_path / "ws_t"
    ws.mkdir()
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


def test_c001_win32_proc_scan_netstat_and_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-001] Copre _filter_candidate_pids e _scan_netstat_listening_pids senza sottoprocessi."""
    from _internal.safe_cleanup_dev_servers import win32_proc as wp

    ws = tmp_path / "ws_net"
    ws.mkdir()
    monkeypatch.setattr(wp, "_HAS_PSUTIL", False)
    monkeypatch.setattr(wp, "psutil", None)
    monkeypatch.setattr(wp.sys, "platform", "win32")
    monkeypatch.setattr(wp, "_query_win32_cim_processes", lambda pids: {p: ("python.exe", f"python {str(ws).lower()}/s.py", "") for p in pids})
    out_text = "  TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 5555\n  TCP 127.0.0.1:9001 0.0.0.0:0 LISTENING 6666\n"
    monkeypatch.setattr(wp.subprocess, "check_output", lambda *_a, **_k: out_text)
    found = wp._scan_netstat_listening_pids(port_set={8000}, workspace_root=ws, strict_scope=True)
    assert found == {5555}
    assert wp._filter_candidate_pids(set(), ws, True, wp.sys) == set()
    monkeypatch.setattr(wp.subprocess, "check_output", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert wp._scan_netstat_listening_pids(port_range=(8000, 8090), workspace_root=ws) == set()


def test_c002_cleanup_cli_port_filters_and_psutil_collect(tmp_path: Path) -> None:
    """[C-002] Copre _port_in_filter, _should_collect_psutil_conn, _collect_psutil_pids e strict."""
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
    assert cc._should_collect_psutil_conn(c_ok, ps_stub, os.getpid(), set(), set(), None, {8000}) == 777
    assert cc._should_collect_psutil_conn(c_skip, ps_stub, os.getpid(), {888}, set(), None, {8000}) is None
    pids = cc._collect_psutil_pids(ps_stub, lambda pid, _w, strict_scope=False: pid == 777, tmp_path, True, None, {8000}, leased_pids={888})
    assert pids == {777}


def test_c002_cleanup_cli_run_and_kill_pid_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-002] Copre run_cleanup JSON, kill_pid_tree su Win32/POSIX stub e main CLI dry-run."""
    from _internal.safe_cleanup_dev_servers import cleanup_cli as cc

    assert cc.kill_pid_tree(0) is False
    assert cc.kill_pid_tree(os.getpid()) is False
    monkeypatch.setattr(cc.sys, "platform", "win32")
    monkeypatch.setattr(cc.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
    assert cc.kill_pid_tree(999991) is True

    monkeypatch.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {999991})
    rc = cc.main(["--workspace-root", str(tmp_path), "--ports", "8000", "--dry-run", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["detected_pids"] == [999991]
    assert payload["terminated_pids"] == []

    cc._print_cleanup_text([8000], {999991}, [999991], False)
    assert "TERMINATO" in capsys.readouterr().out


def test_c002_cleanup_cli_lease_filters_and_strict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002] Copre _execute_cleanup_plan con lease attive e _lease_op_list filtrato."""
    from _internal.safe_cleanup_dev_servers import cleanup_cli as cc

    monkeypatch.setattr(cc, "get_active_leased_pids_and_ports", lambda *_a, **_k: ({111}, {8080}))
    monkeypatch.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {111, 222})
    monkeypatch.setattr(cc, "kill_pid_tree", lambda _p: True)
    monkeypatch.setattr(cc.time, "sleep", lambda _s: None)
    ports, to_kill, sk_pids, sk_ports, term = cc._execute_cleanup_plan(tmp_path, "8000,8080", "la", True, False)
    assert ports == [8000, 8080]
    assert to_kill == {222}
    assert sk_pids == [111]
    assert sk_ports == [8080]
    assert term == [222]

    monkeypatch.setattr(cc, "list_active_leases", lambda *_a, **_k: [{"lane_id": "LA"}, {"lane_id": "LB"}])
    listed = cc._lease_op_list(SimpleNamespace(workspace_root=str(tmp_path), lane_id="la"), tmp_path)
    assert listed["count"] == 1


def test_c003_pytest_parallel_coverage_source_and_flags(tmp_path: Path) -> None:
    """[C-003] Copre resolve_coverage_source, disqualifying args, _expand_single_target e strip_junitxml."""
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


def test_c003_pytest_parallel_timing_store_and_lpt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-003] Copre _timing_profile_key, _load_timing_weights con repo_key, _save_timing_weights e LPT."""
    from _internal.nk_common import pytest_parallel as pp
    import xml.etree.ElementTree as ET

    monkeypatch.setenv("TEMP", str(tmp_path))
    assert pp._timing_profile_key(["-m", "fast"], False) == "fast"
    assert pp._timing_profile_key(["-m", "not stress"], False) == "t1_t2"
    assert pp._timing_profile_key(["-q"], True) == "cov"
    assert pp._normalize_timing_entries({"a": True, "b": 15.7, "c": "x"}) == {"b": 15}

    suite = ET.fromstring('<testsuite><testcase classname="tests.test_a" time="0.25"/><testcase classname="tests.test_b" time="0.05"/></testsuite>')
    pp._save_timing_weights([suite], profile="fast", repo_key="rk1")
    weights = pp._load_timing_weights("fast", repo_key="rk1")
    assert weights == {"tests/test_a.py": 250, "tests/test_b.py": 50}

    shards = pp.partition_files_lpt(["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"], tmp_path, 2, profile="fast", repo_key="rk1")
    assert len(shards) == 2
    assert pp.partition_files_lpt([], tmp_path, 2) == []


def test_c003_pytest_parallel_xml_merge_and_outcomes(tmp_path: Path) -> None:
    """[C-003] Copre _extract_suites_from_xml, merge_junit_xml_files, _aggregate_worker_outcomes e log."""
    from _internal.nk_common import pytest_parallel as pp

    x_ent = tmp_path / "ent.xml"
    x_ent.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    with pytest.raises(ValueError, match="ENTITY"):
        pp._extract_suites_from_xml(x_ent)

    x_bad = tmp_path / "bad.xml"
    x_bad.write_text("<broken", encoding="utf-8")
    assert pp._extract_suites_from_xml(x_bad) == []

    x_ok = tmp_path / "ok.xml"
    x_ok.write_text('<testsuites><testsuite tests="2" failures="0" errors="0" skipped="1"/></testsuites>', encoding="utf-8")
    dest = tmp_path / "out" / "merged.xml"
    assert pp.merge_junit_xml_files([x_ok], dest, 1.25) == dest
    assert dest.is_file()
    assert pp._aggregate_worker_outcomes([]) == (5, False)
    assert pp._aggregate_worker_outcomes([{"rc": 0, "timed_out": True}]) == (-1, True)
    assert pp._aggregate_worker_outcomes([{"rc": 5}, {"rc": 0}]) == (0, False)
    assert pp._aggregate_worker_outcomes([{"rc": 0}, {"rc": 2}]) == (2, False)


def test_c003_pytest_parallel_combine_cov_cmd_and_shards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-003] Copre combine_worker_coverage, _build_worker_command e run_parallel_pytest_shards in-process."""
    from _internal.nk_common import pytest_parallel as pp

    assert pp.combine_worker_coverage(tmp_path / "empty", tmp_path, tmp_path / "cov.json") is False
    cmd = pp._build_worker_command(["tests/t.py"], tmp_path / "bt", tmp_path / "j.xml", ["-q"], True, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    assert "-p" in cmd and "--cov=scripts" in cmd
    assert pp._resolve_parallel_env({}, True)["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"

    x1 = tmp_path / "w1.xml"
    x1.write_text('<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="tests.test_a" time="0.01"/></testsuite>', encoding="utf-8")
    monkeypatch.setattr(pp, "_run_single_worker", lambda idx, *_a, **_k: {"idx": idx, "rc": 0, "timed_out": False, "log": f"ok {idx}", "xml": x1})
    res = pp.run_parallel_pytest_shards(
        tmp_path, tmp_path, ["tests/test_a.py", "tests/test_b.py"], {}, ["-q"], 5.0,
        False, junit_xml_path=tmp_path / "junit.xml", log_file=tmp_path / "run.log", workers=2,
    )
    assert res["rc"] == 0 and res["workers_used"] == 2 and (tmp_path / "run.log").is_file()


def test_c003_pytest_parallel_prune_and_workers_cap6(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-003] Copre W3 resolve_worker_count cap 6 e pruning chiavi nk_sandbox_/file morti in timing store."""
    from _internal.nk_common import pytest_parallel as pp

    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    assert pp.resolve_worker_count(10, {}) == 6
    monkeypatch.setenv("TEMP", str(tmp_path))
    cache_p = pp._timings_cache_path()
    cache_p.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_alive.py").write_text("x = 1\n", encoding="utf-8")
    cache_p.write_text(json.dumps({
        "nk_sandbox_dead:fast": {"tests/test_x.py": 10},
        "alive_repo:fast": {"tests/test_alive.py": 20, "tests/test_dead.py": 99},
    }), encoding="utf-8")
    assert "nk_sandbox_dead:fast" in pp._read_timing_store()
    assert pp._load_timing_weights("fast", repo_key="alive_repo")["tests/test_alive.py"] == 20


def test_c004_platform_runner_normalize_and_tokenize() -> None:
    """[C-004] Copre _normalize_python_command e _tokenize_command_no_shell."""
    pr = load_nk_script_module("platform_runner")

    assert pr._normalize_python_command(["python", "a.py"]) == ["python", "-u", "a.py"]
    assert pr._normalize_python_command(["pytest", "-q"])[-3:] == ["-m", "pytest", "-q"]
    assert " -u " in pr._normalize_python_command("python script.py")
    assert " -u -m pytest" in pr._normalize_python_command("pytest tests/")
    assert pr._tokenize_command_no_shell('py "a \\"b\\"" \'c d\'') == ["py", 'a "b"', "c d"]

    for bad_cmd in ("echo\x00x", "echo hi & whoami", "echo $(id)", 'echo "unclosed'):
        with pytest.raises(ValueError):
            pr._tokenize_command_no_shell(bad_cmd)


def test_c004_platform_runner_prepare_argv_and_env() -> None:
    """[C-004] Copre _prepare_argv_no_shell, _decode_stream_output e _build_subprocess_env."""
    pr = load_nk_script_module("platform_runner")

    with pytest.raises(ValueError, match="vuoto"):
        pr._prepare_argv_no_shell("   ", {})
    with pytest.raises(ValueError, match="controllo"):
        pr._prepare_argv_no_shell(["bad\ncmd"], {})
    with pytest.raises(ValueError, match="Null byte"):
        pr._prepare_argv_no_shell([sys.executable, "arg\x00x"], {})
    with pytest.raises(ValueError, match=".bat/.cmd"):
        pr._prepare_argv_no_shell(["run.bat", "a&b"], {})

    env_rep = pr._build_subprocess_env({"CUSTOM_A": "1"}, replace_env=True)
    assert env_rep["CUSTOM_A"] == "1" and env_rep["PYTHONUTF8"] == "1"
    assert pr._decode_stream_output(b"abc") == "abc"
    assert pr._decode_stream_output(None) == ""


def test_c004_platform_runner_grid_targets_and_safe_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-004] Copre _resolve_grid_isolated_targets e safe_subprocess_run con Popen finto."""
    import subprocess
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
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: (_ for _ in ()).throw(FileNotFoundError("no exe")))
    assert pr.safe_subprocess_run(["missing_exe"])[0] == 127


def test_c004_platform_runner_cli_isolated_stub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-004] Copre _run_pytest_isolated_cli JSON e testo senza sottoprocessi reali."""
    from _internal.nk_common import isolated_test_runner as itr
    pr = load_nk_script_module("platform_runner")

    stub_res = {"status": "PASS", "passed": 3, "failed": 0, "errors": 0, "skipped": 0, "deselected": 0, "duration_s": 0.1, "log_file": "x.log", "success": True, "exit_code": 0}
    monkeypatch.setattr(itr, "run_detached_pytest", lambda **_k: dict(stub_res))
    args_j = SimpleNamespace(workspace_root=str(tmp_path), pytest_args=None, full_grid=False, grid_tier=None, targets=["tests"], timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, json=True)
    assert pr._run_pytest_isolated_cli(args_j) == 0
    assert json.loads(capsys.readouterr().out)["passed"] == 3

    args_t = SimpleNamespace(**{**vars(args_j), "json": False})
    assert pr._run_pytest_isolated_cli(args_t) == 0
    assert "[NK-PYTEST-ISO]" in capsys.readouterr().out


def test_c005_gt14_envelope_digest_and_budget_trim(tmp_path: Path) -> None:
    """[C-005] Copre build_gt14_exec_digest, _derive_certification_tier e _trim_metrics_to_budget."""
    from _internal.nk_common import gt14_envelope as ge

    assert ge._derive_certification_tier("PASS", 1, None) == "CERTIFIED_PASS"
    assert ge._derive_certification_tier("FAIL", 0, None) == "FAIL"
    assert ge._derive_certification_tier("PASS", 1, "custom") == "CUSTOM"
    assert ge.default_gt14_pointer_uri("pack.json", tmp_path).endswith("/pack.json")

    huge_metrics = {f"k_{i}": "x" * 120 for i in range(12)}
    huge_metrics["nested"] = {"a": 1}
    dig = ge.build_gt14_exec_digest(
        "PASS", 1, huge_metrics, ["finding " + ("y" * 100) for _ in range(5)], max_tokens=110,
    )
    assert dig["passed"] is True
    assert dig["findings_truncated"] >= 2
    assert dig.get("metrics_truncated") is True


def test_c006_transcript_io_strip_and_tail_bytes(tmp_path: Path) -> None:
    """[C-006] Copre strip_antigravity_envelope, normalize_prompt_for_hash e read_transcript_tail_bytes."""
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
    tail = tio.read_transcript_tail_bytes(big_f, max_bytes=20)
    assert b"line_three" in tail


def test_c006_transcript_io_extract_last_user_input(tmp_path: Path) -> None:
    """[C-006] Copre extract_last_user_input su list/dict/str, compaction skip e malformed JSON."""
    from _internal.nk_common import transcript_io as tio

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


def test_c007_ledger_runtime_integrity_tamper_error(tmp_path: Path) -> None:
    """[C-007] Copre rilevamento tampering su reload TaskLedger."""
    from _internal.nk_common import ledger_runtime as lr

    tl_path = tmp_path / "tamper_ledger.jsonl"
    tl = lr.TaskLedger(tl_path)
    tl.add_task("t1", "build", "NK-Builder-Agent")
    rec = json.loads(tl_path.read_text(encoding="utf-8").strip())
    rec["action"] = "tampered"
    tl_path.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity violation"):
        lr.TaskLedger(tl_path)


def test_c008_ast_exports_specs_and_dotted_resolve(tmp_path: Path) -> None:
    """[C-008] Copre extract_lazy_export_specs, group_lazy_exports e resolve_dotted_module_file."""
    from _internal.nk_common import ast_exports as ae

    tree = ast.parse(
        '_LAZY_EXPORT_MAP: dict = {"A": ("_internal.pkg.m", "OrigA"), "B": "_internal.pkg.m:OrigB", "Bad": ""}\n'
    )
    assert ae.extract_lazy_export_specs(tree) == {"A": ("_internal.pkg.m", "OrigA"), "B": ("_internal.pkg.m", "OrigB")}
    assert ae.group_lazy_exports_by_module(tree) == {"_internal.pkg.m": {"OrigA", "OrigB"}}
    assert ae.group_lazy_export_pairs_by_module(tree) == {"_internal.pkg.m": [("OrigA", "A"), ("OrigB", "B")]}

    sc_dir = tmp_path / "scripts"
    pkg_d = sc_dir / "_internal" / "sub"
    pkg_d.mkdir(parents=True)
    (pkg_d / "__init__.py").write_text("", encoding="utf-8")
    (pkg_d / "target.py").write_text("X = 1\n", encoding="utf-8")
    assert ae.resolve_dotted_module_file("scripts._internal.sub.target", [sc_dir]) == (pkg_d / "target.py").resolve()
    assert ae.resolve_dotted_module_file(".target", [sc_dir], cur_dir=pkg_d) == (pkg_d / "target.py").resolve()
    assert ae.resolve_dotted_module_file("..missing", [sc_dir], cur_dir=sc_dir) is None


def test_c008_ast_exports_search_roots_and_reexports(tmp_path: Path) -> None:
    """[C-008] Copre resolve_scripts_search_roots con staging e collect_exported_class_names star import."""
    from _internal.nk_common import ast_exports as ae

    stg_sc = tmp_path / "repo" / ".staging" / "scripts"
    prod_sc = tmp_path / "repo" / "scripts"
    (stg_sc / "_internal" / "p").mkdir(parents=True)
    (prod_sc / "_internal" / "p").mkdir(parents=True)
    (stg_sc / "_internal" / "p" / "m.py").write_text("class StgCls:\n    pass\n", encoding="utf-8")
    fac = stg_sc / "fac.py"
    fac.write_text("from _internal.p.m import *\n", encoding="utf-8")
    roots = ae.resolve_scripts_search_roots(fac)
    assert roots[0].resolve() == stg_sc.resolve()
    assert ae.collect_exported_class_names(ast.parse(fac.read_text(encoding="utf-8")), fac) == ["StgCls"]


def test_c009_nvme_storage_guards_cloud_and_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-009] Copre is_cloud_mount_path, is_temp_workspace, ensure_nvme_local_dir e reparse guard."""
    from _internal.nk_common import nvme_storage_guards as nsg

    assert nsg.is_cloud_mount_path("G:/Il mio Drive/Antigravity/NK_Hub") is True
    assert nsg.is_cloud_mount_path("C:/Users/demo/Google/DriveFS/x") is True
    assert nsg.is_cloud_mount_path("") is False
    assert nsg.is_temp_workspace(tmp_path) is True
    la_dir = tmp_path / "local_app"
    la_dir.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(la_dir))
    assert nsg.ensure_nvme_local_dir(tmp_path / "nvme_ok", "sub").is_dir()

    outside = tmp_path / "out_nsg"
    junc = tmp_path / "junc_nsg"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            nsg.ensure_nvme_local_dir(junc, "sub")
    finally:
        _rm_reparse_dir(junc)


def test_c009_nvme_storage_guards_mutex_and_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-009] Copre FailClosedNamedMutex su Win32 e branch POSIX simulato."""
    from _internal.nk_common import nvme_storage_guards as nsg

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


def test_c009_commit_train_store_chain_and_head_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-009] Copre _validate_chain_entries, _head_needs_crash_repair e _maybe_repair_head_unlocked."""
    from _internal.nk_common import commit_train_store as cts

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
    assert repaired is not None and repaired["seq"] == 1
    assert cts.verify_commit_train_signature(repaired, key) is True


def test_c010_epistemic_firewall_patterns_redact_pii() -> None:
    """[C-010] Copre redact_pii_deterministic su PEM, DSN, Bearer, secret prefix, kv, email e phone."""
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


def test_c010_epistemic_firewall_patterns_live_endpoints() -> None:
    """[C-010] Copre _is_safe_host e _has_unguarded_live_endpoint su host sicuri e live."""
    from _internal.nk_common import epistemic_firewall_patterns as efp

    assert efp._is_safe_host("localhost") is True
    assert efp._is_safe_host("sub.example.com") is True
    assert efp._is_safe_host("evil\\host") is False
    assert efp._has_unguarded_live_endpoint("http://localhost:8000/health", True) is False
    assert efp._has_unguarded_live_endpoint("https://api.prod.io/v1/items", False) is True
    assert efp._has_unguarded_live_endpoint("postgres://prod-db.io/app", False) is True
    assert efp._has_unguarded_live_endpoint("https://user:pass@example.com/x", False) is True


def test_c010_epistemic_firewall_wire_fences_and_v2() -> None:
    """[C-010] Copre scan_fences_strict e parse_verified_handoff_v2_wire PASSIVE/ACTIVE."""
    from _internal.nk_common import epistemic_firewall_wire as efw

    blocks, unclosed, outside = efw.scan_fences_strict("intro\n```json\n{\"a\":1}\n```\nout")
    assert (len(blocks), unclosed, outside) == (1, False, ["intro", "out"])
    _, unclosed_tilde, _ = efw.scan_fences_strict("~~~\nopen")
    assert unclosed_tilde is True

    body = {
        "schema_version": "2.0.0", "handoff_id": "h1", "state_sha256": "a" * 64,
        "external_live_calls_prohibited": True,
        "manifest": {"timestamp": "2026-11-28T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"},
        "payload": {"handoff_mode": "PASSIVE_STANDBY", "ecosystem_repos": [{"id": "NK_Hub"}], "transcript_raw_jsonl_included": False},
    }
    body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(body)
    wire = f"{efw.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(body)}\n```\n{efw.HANDOFF_V2_END_PASSIVE}"
    assert efw.parse_verified_handoff_v2_wire(wire) is not None
    assert efw.parse_verified_handoff_v2_wire(wire.replace('"h1"', '"h2"')) is None


def test_c010_epistemic_firewall_wire_t12_and_capsule() -> None:
    """[C-010] Copre check_legacy_t12_framing, is_sealed_t12_json_capsule e extract_t12_scan_lines."""
    from _internal.nk_common import epistemic_firewall_wire as efw

    ok_t12 = (
        f"{efw.T12_HEADER_PREFIX}\nModalità: PASSIVE\n{efw.T12_START}\n### 1. Stato\n"
        f"```json\n{{\"ok\": true}}\n```\n{'b' * 64}\n{efw.T12_END}"
    )
    assert efw.check_legacy_t12_framing(ok_t12) == (True, "HAS_SHA")
    assert efw.is_sealed_t12_json_capsule(ok_t12) is True
    strict_ln, neutral_ln = efw.extract_t12_scan_lines(ok_t12)
    assert any("### 1. Stato" in s for s in strict_ln) and neutral_ln == []
    assert efw.check_legacy_t12_framing("bad")[0] is False


@pytest.mark.fast
def test_g0_ahs_loop_watchdog_and_start_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-008] Copre AsyncHeartbeatSignaler default telemetry, start/stop e _run_loop watchdog."""
    ahs = load_nk_script_module("async_heartbeat_signaler")
    monkeypatch.setattr(ahs.tempfile, "gettempdir", lambda: str(tmp_path))
    sig = ahs.AsyncHeartbeatSignaler(step_name="loop_s", cadence_sec=0.1, watchdog_sec=5.0)
    assert sig.telemetry_file == tmp_path / "nk_diagnostics" / "heartbeat_stream.jsonl"

    now_v = [1000.0]
    calls = [0]
    monkeypatch.setattr(ahs.time, "time", lambda: now_v[0])
    sig.last_beat_time = 1000.0

    def _fake_sleep(_s: float) -> None:
        calls[0] += 1
        now_v[0] += 0.2 if calls[0] == 1 else 6.0
        if calls[0] >= 3:
            sig.running = False

    monkeypatch.setattr(ahs.time, "sleep", _fake_sleep)
    sig.running = True
    sig._run_loop()
    lines = [json.loads(ln)["status"] for ln in sig.telemetry_file.read_text(encoding="utf-8").splitlines()]
    assert "PULSE_OK" in lines and any(s.startswith("WATCHDOG_ALERT_DUMP:") for s in lines)

    sig.running = True
    sig.start()
    sig.running = False
    sig.start()
    sig.stop()
    assert sig.thread is not None


@pytest.mark.fast
def test_g0_ahs_run_standalone_test_and_cli_once_beats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-008] Copre AsyncHeartbeatSignaler run_standalone_test e CLI --test/--once/--max-beats."""
    ahs = load_nk_script_module("async_heartbeat_signaler")
    monkeypatch.setattr(ahs.tempfile, "gettempdir", lambda: str(tmp_path))
    orig_emit = ahs.AsyncHeartbeatSignaler.emit_pulse

    def _fake_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr(ahs.time, "sleep", _fake_sleep)
    monkeypatch.setattr(ahs.AsyncHeartbeatSignaler, "start", lambda self: setattr(self, "running", True))
    monkeypatch.setattr(ahs.AsyncHeartbeatSignaler, "stop", lambda self: setattr(self, "running", False))
    monkeypatch.setattr(
        ahs.AsyncHeartbeatSignaler,
        "reset_step",
        lambda self, name: (orig_emit(self, "S1"), orig_emit(self, "S2"), orig_emit(self, name)),
    )
    assert ahs.run_standalone_test() == 0
    assert "Heartbeat Signaler test PASS" in capsys.readouterr().out

    assert call_script_main_captured(ahs, ["--once", "--json", "--task-id", "t1"])[0] == 0
    rc2, out2, _ = call_script_main_captured(ahs, ["--once", "--task-id", "t2"])
    assert rc2 == 0 and "Pulse #1 emitted" in out2
    rc3, out3, _ = call_script_main_captured(ahs, ["--max-beats", "2", "--interval", "0.01", "--json"])
    assert rc3 == 0 and len(out3.strip().splitlines()) == 2


@pytest.mark.fast
def test_g0_ahs_cli_daemon_keyboard_interrupt_and_write_err(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-008] Copre emit_pulse su errore I/O e main() daemon interrotto da KeyboardInterrupt."""
    ahs = load_nk_script_module("async_heartbeat_signaler")
    monkeypatch.setattr(ahs.tempfile, "gettempdir", lambda: str(tmp_path))
    dir_target = tmp_path / "is_dir"
    dir_target.mkdir()
    sig = ahs.AsyncHeartbeatSignaler(step_name="err", telemetry_file=dir_target)
    assert sig.emit_pulse("ALIVE")["pulse_index"] == 1

    monkeypatch.setattr(ahs.AsyncHeartbeatSignaler, "start", lambda self: setattr(self, "running", True))
    monkeypatch.setattr(ahs.time, "sleep", lambda _s: (_ for _ in ()).throw(KeyboardInterrupt()))
    rc, out, _ = call_script_main_captured(ahs, ["--task-id", "daemon_t"])
    assert rc == 0 and "Heartbeat stopped." in out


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



