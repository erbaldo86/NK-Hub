# -*- coding: utf-8 -*-
"""Test Grid G0 Fast L1 (C-007, C-009, C-010) senza sottoprocessi reali."""

from __future__ import annotations

import ast
import json
import os
import shutil
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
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
    exp_def = min(4, max(2, os.cpu_count() or 4))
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
    """[C-009] Protegge lane attive/scadute e PID corrotti durante GC parallel dirs."""
    from _internal.nk_common.parallel_cli_ops import gc_stale_nk_parallel_dirs

    par_dir = tmp_path / "par_d3b"
    par_dir.mkdir(parents=True)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_dir))
    old_ts = time.time() - 7200.0

    cases = {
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
    assert sorted(gc_res["removed"]) == ["dead_pid_q", "inactive_lane"]
    assert {"expired_active_lane", "corrupt_pid_q"}.issubset(set(gc_res["skipped"]))
    assert ((par_dir / "expired_active_lane").is_dir(), (par_dir / "corrupt_pid_q").is_dir()) == (True, True)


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
